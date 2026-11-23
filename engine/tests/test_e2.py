"""E2 analytic cases: multi-part domains and coupling between equations."""

import json
import pathlib

import numpy as np
import pytest

from anvil_engine.materials import MaterialsDB
from anvil_engine.project import Project
from helpers import pde, run

RESULTS = {}


def record(name, **kw):
    RESULTS[name] = kw
    print(f"\n[{name}] " + ", ".join(f"{k}={v:.6g}" if isinstance(v, float) else f"{k}={v}" for k, v in kw.items()))


@pytest.fixture(scope="module", autouse=True)
def dump():
    yield
    out = pathlib.Path(__file__).with_name("e2_results.json")
    old = json.loads(out.read_text()) if out.exists() else {}
    old.update(RESULTS)
    out.write_text(json.dumps(old, indent=2) + "\n")


def checks(res):
    return {c["name"]: c["status"] for c in res["checks"]}


def bar(pid, material, z0="0 mm", L="50 mm", w="10 mm"):
    feats = [{"op": "sketch", "id": "s1", "plane": "XY", "shapes": [{"type": "rect", "w": w, "h": w}]},
             {"op": "extrude", "id": "e1", "sketch": "s1", "distance": L}]
    if z0 != "0 mm":
        feats.append({"op": "transform", "id": "t1", "translate": ["0 mm", "0 mm", z0]})
    return {"id": pid, "material": material, "features": feats}


def two_layer(tmp):
    p = Project(MaterialsDB(tmp / "m.db"))
    p.doc = {"contract_version": 0, "name": "two", "parameters": {},
             "parts": [bar("a", "steel-304"), bar("b", "al-6061-t6", z0="50 mm")],
             "regions": {"a.bottom": {"part": "a", "select": "faces_of:e1.bottom"},
                         "b.top": {"part": "b", "select": "faces_of:e1.top"},
                         "a.top": {"part": "a", "select": "faces_of:e1.top"}},
             "studies": []}
    p._invalidate()
    return p


K_A, K_B = 16.2, 167.0  # steel-304, al-6061-t6 seed values


def test_two_layer_slab_perfect_contact(tmp_path):
    p = two_layer(tmp_path)
    s = {"id": "two", "quantities": [{"name": "T", "kind": "field", "unit": "K", "region": ["a", "b"]},
                                     {"name": "Q", "kind": "scalar", "unit": "W"}],
         "parameters": {"T_hot": "373 K", "T_cold": "293 K"},
         "equations": [{"id": "heat", "kind": "pde", "region": ["a", "b"], "expr": "0 = div(k*grad(T))"},
                       {"id": "q", "kind": "algebraic", "region": "b",
                        "expr": "Q = integral(-k*dot(grad(T), n), b.top)"}],
         "boundary_conditions": [{"equation": "heat", "on": "a.bottom", "type": "dirichlet", "expr": "T_hot"},
                                 {"equation": "heat", "on": "b.top", "type": "dirichlet", "expr": "T_cold"}],
         "solver": {"mesh_size": "5 mm"},
         "checks": ["units", "energy_balance", "mesh_convergence"]}
    r, res = run(p, s)
    A, L1, L2 = 1e-4, 0.05, 0.05
    q = 80 / (L1 / K_A + L2 / K_B)  # W/m^2
    Ti_exact = 373 - q * L1 / K_A
    info = pde(r, "T")
    Ti = (info["sol"].asm.basis.probes(np.array([[0.0], [0.0], [0.05]])) @ info["sol"].U[0]).item()
    Q = res["scalars"]["Q"]["value"]
    record("two_layer_slab", Q=Q, Q_exact=q * A, rel_err_Q=abs(Q - q * A) / (q * A), T_interface=Ti,
           T_interface_exact=Ti_exact, abs_err_K=abs(Ti - Ti_exact), elements=int(res["fields"]["T"]["elements"]),
           checks=json.dumps(checks(res)))
    assert abs(Ti - Ti_exact) < 1e-6
    assert abs(Q - q * A) / (q * A) < 1e-6
    assert res["status"] == "ok", res["checks"]


def test_bc_on_interface_face_is_rejected(tmp_path):
    from anvil_engine.study import StudyRun

    p = two_layer(tmp_path)
    s = {"id": "bad", "quantities": [{"name": "T", "kind": "field", "unit": "K", "region": ["a", "b"]}],
         "parameters": {"T1": "300 K"},
         "equations": [{"id": "heat", "kind": "pde", "region": ["a", "b"], "expr": "0 = div(k*grad(T))"}],
         "boundary_conditions": [{"equation": "heat", "on": "a.top", "type": "dirichlet", "expr": "T1"}]}
    v = StudyRun(p, s).validate()
    assert any("interface" in e["message"] for e in v["errors"]), v


ALPHA, E, NU = 17.2e-6, 193e9, 0.29  # steel-304 seed values
THERMO = ("0 = div(E*nu/((1+nu)*(1-2*nu))*tr(sym_grad(u))*I + E/(1+nu)*sym_grad(u)"
          " - E/(1-2*nu)*alpha*(T - T0)*I)")


def heated_bar_study(sid, elastic_bcs):
    return {"id": sid,
            "quantities": [{"name": "T", "kind": "field", "unit": "K", "region": "bar"},
                           {"name": "u", "kind": "field", "unit": "m", "region": "bar", "shape": "vector"},
                           {"name": "dL", "kind": "scalar", "unit": "m"},
                           {"name": "s_zz", "kind": "scalar", "unit": "MPa"},
                           {"name": "s_xx", "kind": "scalar", "unit": "MPa"}],
            "parameters": {"T0": "293 K", "T1": "393 K", "dT": "100 K",
                           "e_z": {"value": [0, 0, 1], "unit": ""}, "e_x": {"value": [1, 0, 0], "unit": ""}},
            "equations": [
                {"id": "heat", "kind": "pde", "region": "bar", "expr": "0 = div(k*grad(T))"},
                {"id": "stress", "kind": "pde", "region": "bar", "expr": THERMO},
                {"id": "len", "kind": "algebraic", "expr": "dL = mean(dot(u, e_z), bar.top) - mean(dot(u, e_z), bar.bottom)"},
                # T is uniform (both ends at T1), so dT stands in for T - T0 in the post-processed stress
                {"id": "szz", "kind": "algebraic", "region": "bar", "expr":
                    "s_zz = mean(dot(dot(E*nu/((1+nu)*(1-2*nu))*tr(sym_grad(u))*I + E/(1+nu)*sym_grad(u)"
                    " - E/(1-2*nu)*alpha*dT*I, e_z), e_z), bar)"},
                {"id": "sxx", "kind": "algebraic", "region": "bar", "expr":
                    "s_xx = mean(dot(dot(E*nu/((1+nu)*(1-2*nu))*tr(sym_grad(u))*I + E/(1+nu)*sym_grad(u)"
                    " - E/(1-2*nu)*alpha*dT*I, e_x), e_x), bar)"}],
            "boundary_conditions": [{"equation": "heat", "on": "bar.bottom", "type": "dirichlet", "expr": "T1"},
                                    {"equation": "heat", "on": "bar.top", "type": "dirichlet", "expr": "T1"}]
                                   + elastic_bcs,
            "solver": {"mesh_size": "5 mm"},
            "checks": ["units", "force_balance"]}


def bar_project(tmp):
    from helpers import box_project
    return box_project(tmp)


def test_free_bar_heated_uniformly(tmp_path):
    p = bar_project(tmp_path)
    s = heated_bar_study("free", [{"equation": "stress", "type": "rigid"}])
    r, res = run(p, s)
    exact = ALPHA * 100 * 0.1
    dL = res["scalars"]["dL"]["value"]
    szz = res["scalars"]["s_zz"]["value"]
    record("free_bar", dL=dL, dL_exact=exact, rel_err=abs(dL - exact) / exact, s_zz_MPa=szz,
           s_xx_MPa=res["scalars"]["s_xx"]["value"], order=json.dumps(res["order"]))
    assert res["order"].index("heat") < res["order"].index("stress")
    assert abs(dL - exact) / exact < 1e-6
    assert abs(szz) < 1e-3 and abs(res["scalars"]["s_xx"]["value"]) < 1e-3  # MPa, vs 332 MPa if clamped


def test_clamped_bar_heated(tmp_path):
    p = bar_project(tmp_path)
    s = heated_bar_study("clamped", [
        {"equation": "stress", "on": "bar.bottom", "type": "dirichlet", "expr": "0", "components": ["z"]},
        {"equation": "stress", "on": "bar.top", "type": "dirichlet", "expr": "0", "components": ["z"]},
        {"equation": "stress", "type": "rigid"}])
    r, res = run(p, s)
    exact = -E * ALPHA * 100 / 1e6  # MPa
    szz = res["scalars"]["s_zz"]["value"]
    record("clamped_bar", s_zz_MPa=szz, s_zz_exact_MPa=exact, rel_err=abs(szz - exact) / abs(exact),
           s_xx_MPa=res["scalars"]["s_xx"]["value"], dL=res["scalars"]["dL"]["value"],
           checks=json.dumps(checks(res)))
    assert abs(szz - exact) / abs(exact) < 1e-6
    assert abs(res["scalars"]["s_xx"]["value"]) < 1e-3


def test_two_layer_slab_contact_conductance(tmp_path):
    p = two_layer(tmp_path)
    p.doc["regions"]["b.bottom"] = {"part": "b", "select": "faces_of:e1.bottom"}
    p._invalidate()
    hc = 2000.0
    s = {"id": "twoc", "quantities": [{"name": "T", "kind": "field", "unit": "K", "region": ["a", "b"]},
                                      {"name": "Q", "kind": "scalar", "unit": "W"},
                                      {"name": "T_a", "kind": "scalar", "unit": "K"},
                                      {"name": "T_b", "kind": "scalar", "unit": "K"}],
         "parameters": {"T_hot": "373 K", "T_cold": "293 K"},
         "constants": [{"name": "h_c", "value": f"{hc} W/(m**2*K)", "source": "test input"}],
         "equations": [{"id": "heat", "kind": "pde", "region": ["a", "b"], "expr": "0 = div(k*grad(T))"},
                       {"id": "q", "kind": "algebraic", "region": "b", "expr": "Q = integral(-k*dot(grad(T), n), b.top)"},
                       {"id": "ta", "kind": "algebraic", "expr": "T_a = mean(T, a.top)"},
                       {"id": "tb", "kind": "algebraic", "expr": "T_b = mean(T, b.bottom)"}],
         "boundary_conditions": [{"equation": "heat", "on": "a.bottom", "type": "dirichlet", "expr": "T_hot"},
                                 {"equation": "heat", "on": "b.top", "type": "dirichlet", "expr": "T_cold"}],
         "interfaces": [{"equation": "heat", "between": ["a.top", "b.bottom"], "type": "contact",
                         "expr": "h_c*(T_other - T)"}],
         "solver": {"mesh_size": "5 mm"},
         "checks": ["units", "energy_balance", "mesh_convergence"]}
    r, res = run(p, s)
    q = 80 / (0.05 / K_A + 1 / hc + 0.05 / K_B)
    Ta_exact = 373 - q * 0.05 / K_A
    jump_exact = q / hc
    sc = res["scalars"]
    jump = sc["T_a"]["value"] - sc["T_b"]["value"]
    record("two_layer_contact", Q=sc["Q"]["value"], Q_exact=q * 1e-4, rel_err_Q=abs(sc["Q"]["value"] - q * 1e-4) / (q * 1e-4),
           jump_K=jump, jump_exact_K=jump_exact, abs_err_jump_K=abs(jump - jump_exact),
           T_a=sc["T_a"]["value"], T_a_exact=Ta_exact, checks=json.dumps(checks(res)))
    assert abs(sc["Q"]["value"] - q * 1e-4) / (q * 1e-4) < 1e-6
    assert abs(jump - jump_exact) < 1e-6
    assert res["status"] == "ok", res["checks"]


SIGMA_SB = 5.670374419e-8


@pytest.mark.parametrize("order", [1, 2])
def test_kT_slab_kirchhoff(tmp_path, order):
    """k = k0 (1 + beta (T - T0)): the Kirchhoff transform Theta = int k dT is linear in x."""
    from helpers import box_project
    p = box_project(tmp_path)
    k0, beta, T0, T1, T2, L, A = 16.2, 2e-3, 300.0, 600.0, 300.0, 0.1, 1e-4
    s = {"id": "kT", "quantities": [{"name": "T", "kind": "field", "unit": "K", "region": "bar", "guess": "450 K"},
                                    {"name": "Q", "kind": "scalar", "unit": "W"}],
         "parameters": {"T0": "300 K", "T1": "600 K", "T2": "300 K"},
         "constants": [{"name": "k0", "value": "16.2 W/(m*K)", "source": "test input"},
                       {"name": "beta", "value": "2e-3 1/K", "source": "test input"}],
         "definitions": [{"name": "kT", "expr": "k0*(1 + beta*(T - T0))"}],
         "equations": [{"id": "heat", "kind": "pde", "region": "bar", "expr": "0 = div(kT*grad(T))"},
                       {"id": "q", "kind": "algebraic", "region": "bar", "expr": "Q = integral(-kT*dot(grad(T), n), bar.top)"}],
         "boundary_conditions": [{"equation": "heat", "on": "bar.bottom", "type": "dirichlet", "expr": "T1"},
                                 {"equation": "heat", "on": "bar.top", "type": "dirichlet", "expr": "T2"}],
         "solver": {"mesh_size": "5 mm", "order": order},
         "checks": ["units", "energy_balance", "mesh_convergence"]}
    r, res = run(p, s)
    th = lambda T: k0 * ((T - T0) + beta / 2 * (T - T0) ** 2)
    Q_exact = A * (th(T1) - th(T2)) / L
    info = pde(r, "T")
    zs = np.array([0.025, 0.05, 0.075])
    got = info["sol"].asm.basis.probes(np.vstack([0 * zs, 0 * zs, zs])) @ info["sol"].U[0]
    thx = th(T1) + (th(T2) - th(T1)) * zs / L
    exact = T0 + (-1 + np.sqrt(1 + 2 * beta * thx / k0)) / beta
    Q = res["scalars"]["Q"]["value"]
    nw = res["fields"]["T"]["newton"]
    record(f"kT_slab_P{order}", Q=Q, Q_exact=Q_exact, rel_err_Q=abs(Q - Q_exact) / Q_exact,
           max_abs_err_K=float(np.abs(got - exact).max()), newton_iterations=nw["max_iterations"],
           checks=json.dumps(checks(res)))
    assert np.abs(got - exact).max() < (0.1 if order == 1 else 0.01)
    # Q is read from the solution gradient at the face: first order in h for P1
    assert abs(Q - Q_exact) / Q_exact < (0.02 if order == 1 else 0.002)
    assert checks(res)["energy_balance"] == "pass"


def test_radiating_rod_tip(tmp_path):
    """Fixed 600 K base, insulated sides, radiating tip: k (Tb - Ttip)/L = eps sigma (Ttip^4 - Tinf^4)."""
    from scipy.optimize import brentq
    from helpers import box_project
    p = box_project(tmp_path)
    k, L, eps, Tb, Tinf = 16.2, 0.1, 0.8, 600.0, 300.0
    s = {"id": "rad", "quantities": [{"name": "T", "kind": "field", "unit": "K", "region": "bar"}],
         "parameters": {"T_b": "600 K", "T_inf": "300 K"},
         "constants": [{"name": "eps", "value": "0.8", "source": "test input"},
                       {"name": "sigma_SB", "value": "5.670374419e-8 W/(m**2*K**4)", "source": "CODATA 2018"}],
         "equations": [{"id": "heat", "kind": "pde", "region": "bar", "expr": "0 = div(k*grad(T))"}],
         "boundary_conditions": [{"equation": "heat", "on": "bar.bottom", "type": "dirichlet", "expr": "T_b"},
                                 {"equation": "heat", "on": "bar.top", "type": "flux",
                                  "expr": "eps*sigma_SB*(T_inf**4 - T**4)"}],
         "solver": {"mesh_size": "5 mm"},
         "checks": ["units", "energy_balance", "mesh_convergence"]}
    r, res = run(p, s)
    Tt = brentq(lambda T: k * (Tb - T) / L - eps * SIGMA_SB * (T ** 4 - Tinf ** 4), Tinf, Tb)
    info = pde(r, "T")
    got = (info["sol"].asm.basis.probes(np.array([[0.0], [0.0], [L]])) @ info["sol"].U[0]).item()
    record("radiating_rod", T_tip=got, T_tip_exact=Tt, abs_err_K=abs(got - Tt),
           newton_iterations=res["fields"]["T"]["newton"]["max_iterations"], checks=json.dumps(checks(res)))
    assert abs(got - Tt) < 1e-6
    assert res["status"] == "ok", res["checks"]


def test_radiating_cube_transient(tmp_path):
    """Copper cube (Bi ~ 1e-4) radiating from all faces: lumped ODE as reference."""
    from scipy.integrate import solve_ivp
    from helpers import box_project
    p = box_project(tmp_path, w="10 mm", h="10 mm", L="10 mm", material="copper-c110")
    p.doc["regions"]["bar.all"] = {"part": "bar", "select": "all"}
    p._invalidate()
    eps, T0, Tinf, a, rho, cp = 0.8, 800.0, 300.0, 0.01, 8910.0, 385.0
    s = {"id": "radc", "quantities": [{"name": "T", "kind": "field", "unit": "K", "region": "bar", "initial": "800 K"},
                                      {"name": "T_m", "kind": "scalar", "unit": "K"}],
         "parameters": {"T_inf": "300 K"},
         "constants": [{"name": "eps", "value": "0.8", "source": "test input"},
                       {"name": "sigma_SB", "value": "5.670374419e-8 W/(m**2*K**4)", "source": "CODATA 2018"}],
         "equations": [{"id": "heat", "kind": "pde", "region": "bar", "expr": "rho*cp*dt(T) = div(k*grad(T))"},
                       {"id": "m", "kind": "algebraic", "expr": "T_m = mean(T, bar)"}],
         "boundary_conditions": [{"equation": "heat", "on": "bar.all", "type": "flux",
                                  "expr": "eps*sigma_SB*(T_inf**4 - T**4)"}],
         "time": {"end": "120 s", "steps": 240},
         "solver": {"mesh_size": "5 mm", "time_scheme": "be"},  # the test checks backward Euler's first order
         "checks": ["units", "energy_balance"]}
    ref = solve_ivp(lambda t, T: -eps * SIGMA_SB * 6 * a * a * (T ** 4 - Tinf ** 4) / (rho * cp * a ** 3),
                    (0, 120), [T0], rtol=1e-12, atol=1e-12, dense_output=True)
    errs = {}
    for steps in (240, 480):
        s["time"]["steps"] = steps
        r, res = run(p, s)
        # the volume mean is what the lumped energy balance describes; the centre
        # runs ~0.1 K hotter at Bi ~ 1e-3 (that floor broke the dt-halving ratio)
        ser = res["scalars"]["T_m"]["series"]
        errs[steps] = max(abs(v - ref.sol(t)[0]) for t, v in zip(ser["times"], ser["values"]))
    T_end = res["scalars"]["T_m"]["value"]
    rate = errs[240] / errs[480]
    record("radiating_cube", T_end=T_end, T_end_ref=float(ref.sol(120)[0]), drop_K=T0 - T_end,
           max_abs_err_K_dt0p5=errs[240], max_abs_err_K_dt0p25=errs[480], halving_ratio=rate,
           checks=json.dumps(checks(res)))
    assert errs[480] < 0.2  # K on a ~200 K drop
    assert 1.8 < rate < 2.2  # backward Euler: first order in dt
    assert checks(res)["energy_balance"] == "pass"


def _empty_project(tmp):
    from anvil_engine.project import Project as P_
    p = P_(MaterialsDB(tmp / "m.db"))
    p._invalidate()
    return p


def test_adiabatic_flame_temperature_propane(tmp_path):
    p = _empty_project(tmp_path)
    s = {"id": "tad", "parameters": {"phi": {"value": 1.0, "unit": "1"}},
         "quantities": [{"name": "gas", "kind": "mixture", "mechanism": "gri30.yaml",
                         "composition": "C3H8:phi, O2:5, N2:18.8", "basis": "mole", "T": "298.15 K", "p": "1 atm"},
                        {"name": "T_ad", "kind": "scalar", "unit": "K"},
                        {"name": "x_co2", "kind": "scalar", "unit": "1"}],
         "equations": [{"id": "tad", "kind": "algebraic", "expr": "T_ad = equilibrium_T(gas, HP)"},
                       {"id": "co2", "kind": "algebraic", "expr": "x_co2 = equilibrium_X(gas, HP, CO2)"}],
         "checks": ["units"]}
    r, res = run(p, s)
    T = res["scalars"]["T_ad"]["value"]
    ref = 2250.0  # Engineering Toolbox, stoichiometric propane/air, 298 K, 1 atm (dissociation treatment unstated)
    record("flame_T_propane", T_ad=T, T_ref_engineering_toolbox=ref, rel_diff=(T - ref) / ref,
           x_CO2=res["scalars"]["x_co2"]["value"], chemistry=json.dumps(res["chemistry"]))
    assert abs(T - ref) / ref < 0.01
    assert res["chemistry"]["mechanisms"] == ["gri30.yaml"] and res["chemistry"]["cantera"]


def test_reactor_reaches_equilibrium(tmp_path):
    p = _empty_project(tmp_path)
    s = {"id": "burn",
         "quantities": [{"name": "gas", "kind": "mixture", "mechanism": "gri30.yaml",
                         "composition": "CH4:1, O2:2, N2:7.52", "T": "1400 K", "p": "1 atm"},
                        {"name": "T_eq", "kind": "scalar", "unit": "K"},
                        {"name": "X_eq", "kind": "scalar", "unit": "1"},
                        {"name": "rise", "kind": "scalar", "unit": "K"}],
         "parameters": {"T_init": "1400 K"},
         "equations": [{"id": "burn", "kind": "reactor", "mixture": "gas", "model": "const_pressure"},
                       {"id": "eq", "kind": "algebraic", "expr": "T_eq = equilibrium_T(gas, HP)"},
                       {"id": "xeq", "kind": "algebraic", "expr": "X_eq = equilibrium_X(gas, HP, CO2)"},
                       {"id": "rise", "kind": "algebraic", "expr": "rise = gas.T - T_init + 0*gas.X_CO2"}],
         "time": {"end": "0.2 s", "steps": 200}}
    r, res = run(p, s)
    sc = res["scalars"]
    Tend, Teq = sc["gas.T"]["value"], sc["T_eq"]["value"]
    record("reactor_methane", T_end=Tend, T_eq=Teq, abs_diff_K=abs(Tend - Teq),
           X_CO2_end=sc["gas.X_CO2"]["value"], X_CO2_eq=sc["X_eq"]["value"], rise_end=sc["rise"]["value"])
    assert abs(Tend - Teq) < 2.0
    assert abs(sc["gas.X_CO2"]["value"] - sc["X_eq"]["value"]) < 2e-3
    assert len(sc["rise"]["series"]["values"]) == 201 and sc["rise"]["series"]["values"][0] == 0.0


def test_unknown_species_lists_candidates(tmp_path):
    from anvil_engine.study import StudyRun
    p = _empty_project(tmp_path)
    s = {"id": "bad", "quantities": [{"name": "gas", "kind": "mixture", "composition": "C3H9:1, O2:5"},
                                     {"name": "T_ad", "kind": "scalar", "unit": "K"}],
         "equations": [{"id": "t", "kind": "algebraic", "expr": "T_ad = equilibrium_T(gas, HP)"}]}
    v = StudyRun(p, s).validate()
    assert any("C3H9" in e["message"] and "candidates" in e["message"] for e in v["errors"]), v


def test_flux_function_consistent(tmp_path):
    """flux(T, R): reaction-based, exact for P1 where the face gradient is 1.3% off."""
    from helpers import box_project
    p = box_project(tmp_path)
    k0, beta, T0, L, A = 16.2, 2e-3, 300.0, 0.1, 1e-4
    s = {"id": "kTf", "quantities": [{"name": "T", "kind": "field", "unit": "K", "region": "bar", "guess": "450 K"},
                                     {"name": "Q_in", "kind": "scalar", "unit": "W"},
                                     {"name": "Q_out", "kind": "scalar", "unit": "W"},
                                     {"name": "Q_grad", "kind": "scalar", "unit": "W"}],
         "parameters": {"T0": "300 K", "T1": "600 K", "T2": "300 K"},
         "constants": [{"name": "k0", "value": "16.2 W/(m*K)", "source": "test input"},
                       {"name": "beta", "value": "2e-3 1/K", "source": "test input"}],
         "definitions": [{"name": "kT", "expr": "k0*(1 + beta*(T - T0))"}],
         "equations": [{"id": "heat", "kind": "pde", "region": "bar", "expr": "0 = div(kT*grad(T))"},
                       {"id": "qi", "kind": "algebraic", "expr": "Q_in = flux(T, bar.bottom)"},
                       {"id": "qo", "kind": "algebraic", "expr": "Q_out = flux(T, bar.top)"},
                       {"id": "qg", "kind": "algebraic", "region": "bar", "expr": "Q_grad = integral(-kT*dot(grad(T), n), bar.top)"}],
         "boundary_conditions": [{"equation": "heat", "on": "bar.bottom", "type": "dirichlet", "expr": "T1"},
                                 {"equation": "heat", "on": "bar.top", "type": "dirichlet", "expr": "T2"}],
         "solver": {"mesh_size": "5 mm"}}
    r, res = run(p, s)
    th = lambda T: k0 * ((T - T0) + beta / 2 * (T - T0) ** 2)
    Q = A * (th(600) - th(300)) / L
    sc = res["scalars"]
    record("flux_function_kT_P1", Q_in=sc["Q_in"]["value"], Q_out=sc["Q_out"]["value"], Q_exact=Q,
           rel_err_flux=abs(sc["Q_in"]["value"] - Q) / Q, rel_err_gradient=abs(sc["Q_grad"]["value"] - Q) / Q)
    assert abs(sc["Q_in"]["value"] - Q) / Q < 1e-6       # into the body at the hot face
    assert abs(sc["Q_out"]["value"] + Q) / Q < 1e-6      # out of it at the cold face


def test_flux_function_force(tmp_path):
    """Vector field: flux(u, clamp) is the reaction force on the body at the clamp."""
    from helpers import box_project
    from test_analytic import ELASTIC
    p = box_project(tmp_path)
    s = {"id": "cf", "quantities": [{"name": "u", "kind": "field", "unit": "m", "region": "bar", "shape": "vector"},
                                    {"name": "F_x", "kind": "scalar", "unit": "N"},
                                    {"name": "F_tip", "kind": "scalar", "unit": "N"}],
         "parameters": {"t_tip": "[-1e6, 0, 0] Pa", "e_x": {"value": [1, 0, 0], "unit": ""}},
         "equations": [{"id": "elastic", "kind": "pde", "region": "bar", "expr": ELASTIC},
                       {"id": "fx", "kind": "algebraic", "expr": "F_x = dot(flux(u, bar.bottom), e_x)"},
                       {"id": "ft", "kind": "algebraic", "expr": "F_tip = dot(flux(u, bar.top), e_x)"}],
         "boundary_conditions": [{"equation": "elastic", "on": "bar.bottom", "type": "dirichlet", "expr": "0"},
                                 {"equation": "elastic", "on": "bar.top", "type": "traction", "expr": "t_tip"}],
         "solver": {"mesh_size": "5 mm", "order": 2}}
    r, res = run(p, s)
    sc = res["scalars"]
    record("flux_function_force", F_clamp_x=sc["F_x"]["value"], F_tip_x=sc["F_tip"]["value"])
    assert abs(sc["F_tip"]["value"] + 100.0) < 1e-6
    assert abs(sc["F_x"]["value"] - 100.0) < 1e-6
