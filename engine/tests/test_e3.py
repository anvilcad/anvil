"""E3 analytic cases: eigenproblems."""

import json
import math
import pathlib

import numpy as np
import pytest

from helpers import box_project, run

RESULTS = {}


def record(name, **kw):
    RESULTS[name] = kw
    print(f"\n[{name}] " + ", ".join(f"{k}={v:.6g}" if isinstance(v, float) else f"{k}={v}" for k, v in kw.items()))


@pytest.fixture(scope="module", autouse=True)
def dump():
    yield
    out = pathlib.Path(__file__).with_name("e3_results.json")
    old = json.loads(out.read_text()) if out.exists() else {}
    old.update(RESULTS)
    out.write_text(json.dumps(old, indent=2) + "\n")


E, NU, RHO = 193e9, 0.29, 8000.0  # steel-304 seed values
ELASTIC = "0 = div(E*nu/((1+nu)*(1-2*nu))*tr(sym_grad(u))*I + E/(1+nu)*sym_grad(u)) + rho*lam*u"


def test_cantilever_modes(tmp_path):
    p = box_project(tmp_path)
    s = {"id": "modal", "quantities": [{"name": "u", "kind": "field", "unit": "m", "region": "bar", "shape": "vector"},
                                       {"name": "lam", "kind": "scalar", "unit": "1/s**2"},
                                       {"name": "f", "kind": "scalar", "unit": "Hz"}],
         "equations": [{"id": "modes", "kind": "eigen", "region": "bar", "expr": ELASTIC, "eigenvalue": "lam", "modes": 6},
                       {"id": "freq", "kind": "algebraic", "expr": "f = sqrt(lam)/(2*pi)"}],
         "boundary_conditions": [{"equation": "modes", "on": "bar.bottom", "type": "dirichlet", "expr": "0"}],
         "solver": {"mesh_size": "4 mm", "order": 2},
         "checks": ["units", "mesh_convergence"]}
    r, res = run(p, s)
    L, b = 0.1, 0.01
    I_, A = b ** 4 / 12, b * b
    eb = [(bl ** 2) * math.sqrt(E * I_ / (RHO * A * L ** 4)) / (2 * math.pi) for bl in (1.87510, 4.69409)]
    f = res["scalars"]["f"]["modes"]
    part = res["fields"]["u"]["participation"]
    record("cantilever_modes_P2", f_modes=json.dumps([round(x, 2) for x in f]), f1_EB=eb[0], f2_EB=eb[1],
           rel_err_f1=(f[0] - eb[0]) / eb[0], rel_err_f1b=(f[1] - eb[0]) / eb[0],
           participation_mode1=json.dumps({k: round(v, 4) for k, v in part[0].items()}),
           elements=res["fields"]["u"]["elements"], dofs=res["fields"]["u"]["dofs"],
           method=res["resources"]["method"],
           checks=json.dumps({c["name"]: c["status"] for c in res["checks"]}))
    assert res["fields"]["u"]["axis"] == "modes" and res["fields"]["u"]["modes"] == [1, 2, 3, 4, 5, 6]
    # square section: the first bending mode appears twice (x and y), within ~2% of Euler-Bernoulli
    assert abs(f[0] - eb[0]) / eb[0] < 0.03 and abs(f[1] - eb[0]) / eb[0] < 0.03
    # first bending mode moves ~61% of the mass (Euler-Bernoulli 0.613). Modes 1 and 2 are a
    # degenerate pair (square section), so the solver returns an arbitrary rotation of the x and
    # y shapes: the fraction is split between x and y, and their sum is the physical number
    for m in (0, 1):
        assert abs(part[m]["x"] + part[m]["y"] - 0.613) < 0.03, part[m]
    assert abs(part[0]["x"] + part[1]["x"] - 0.613) < 0.03
    assert res["scalars"]["lam"]["value"] == res["scalars"]["lam"]["modes"][0]


def test_free_free_axial_modes_scalar(tmp_path):
    """Scalar Neumann eigenproblem on a slender bar: lam_n = (n pi / L)^2 E/rho, the first is ~0 (rigid)."""
    p = box_project(tmp_path, w="5 mm", h="5 mm", L="100 mm")
    s = {"id": "axial", "quantities": [{"name": "w", "kind": "field", "unit": "m", "region": "bar"},
                                       {"name": "lam", "kind": "scalar", "unit": "1/s**2"}],
         "equations": [{"id": "ax", "kind": "eigen", "region": "bar", "expr": "0 = div(E*grad(w)) + rho*lam*w",
                        "eigenvalue": "lam", "modes": 4}],
         "solver": {"mesh_size": "2.5 mm", "order": 2}}
    r, res = run(p, s)
    lam = res["scalars"]["lam"]["modes"]
    c2 = E / RHO
    exact = [(n * math.pi / 0.1) ** 2 * c2 for n in (1, 2, 3)]
    errs = [abs(lam[n] - exact[n - 1]) / exact[n - 1] for n in (1, 2, 3)]
    record("free_free_axial", lam0=lam[0], rel_errs=json.dumps([round(e, 6) for e in errs]),
           f1_Hz=math.sqrt(lam[1]) / (2 * math.pi), f1_exact_Hz=math.sqrt(exact[0]) / (2 * math.pi))
    assert abs(lam[0]) < 1e-6 * exact[0]
    assert max(errs) < 1e-3


@pytest.mark.parametrize("relax", [1.0, "aitken"])
def test_self_heating_conductor_picard(tmp_path, relax):
    """sigma_e(T) = sigma0/(1 + a (T - T0)) with Joule heating: a two-way loop.
    Reference: the 1D BVP (constant current density J) by scipy solve_bvp."""
    from scipy.integrate import solve_bvp
    p = box_project(tmp_path)
    s0, a, k, T0, V0, L = 1.4e6, 4e-3, 16.2, 300.0, 0.1, 0.1
    s = {"id": "wire", "quantities": [
            {"name": "V", "kind": "field", "unit": "V", "region": "bar"},
            {"name": "T", "kind": "field", "unit": "K", "region": "bar", "guess": "300 K"},
            {"name": "I_in", "kind": "scalar", "unit": "A"}],
         "parameters": {"V0": "0.1 V", "T0": "300 K"},
         "constants": [{"name": "s0", "value": "1.4e6 S/m", "source": "test input"},
                       {"name": "a_T", "value": "4e-3 1/K", "source": "test input"},
                       {"name": "kw", "value": "16.2 W/(m*K)", "source": "test input"}],
         "definitions": [{"name": "se", "expr": "s0/(1 + a_T*(T - T0))"}],
         "equations": [{"id": "current", "kind": "pde", "region": "bar", "expr": "0 = div(se*grad(V))", "solve_for": "V"},
                       {"id": "heat", "kind": "pde", "region": "bar", "expr": "0 = div(kw*grad(T)) + se*dot(grad(V), grad(V))",
                        "solve_for": "T"},
                       {"id": "i", "kind": "algebraic", "expr": "I_in = flux(V, bar.bottom)"}],
         "boundary_conditions": [{"equation": "current", "on": "bar.bottom", "type": "dirichlet", "expr": "V0"},
                                 {"equation": "current", "on": "bar.top", "type": "dirichlet", "expr": "0"},
                                 {"equation": "heat", "on": "bar.bottom", "type": "dirichlet", "expr": "T0"},
                                 {"equation": "heat", "on": "bar.top", "type": "dirichlet", "expr": "T0"}],
         "solver": {"mesh_size": "2 mm", "order": 2, "picard": {"tol": 1e-9, "relax": relax}}}
    r, res = run(p, s)
    from helpers import pde
    # reference in dimensionless form: the raw states (V ~ 0.1, J ~ 1e6) are too
    # far apart in scale for solve_bvp's tolerance
    dT = s0 * V0 ** 2 / k

    def sig(th):
        return 1 / (1 + a * dT * th)

    def f(xi, y):  # y = [v, theta, dtheta/dxi, j]
        v, th, g, j = y
        return np.vstack([-j / sig(th), g, -j ** 2 / sig(th), 0 * j])

    def bc(ya, yb):
        return np.array([ya[0] - 1, yb[0], ya[1], yb[1]])
    xi = np.linspace(0, 1, 101)
    y0 = np.vstack([1 - xi, 0.1 * xi * (1 - xi), 0.1 * (1 - 2 * xi), np.ones_like(xi)])
    ref = solve_bvp(f, bc, xi, y0, tol=1e-10, max_nodes=200000)
    assert ref.success
    Tmid_ref = float(T0 + dT * ref.sol(0.5)[1])
    I_ref = float(ref.sol(0)[3] * s0 * V0 / L) * 1e-4
    info = pde(r, "T")
    Tmid = (info["sol"].asm.basis.probes(np.array([[0.0], [0.0], [L / 2]])) @ info["sol"].U[-1]).item()
    I = res["scalars"]["I_in"]["value"]
    cp = res["coupling"][0]
    record(f"self_heating_picard_{relax}", T_mid=Tmid, T_mid_ref=Tmid_ref, abs_err_K=abs(Tmid - Tmid_ref),
           rise_K=Tmid_ref - T0, I=I, I_ref=I_ref, rel_err_I=abs(I - I_ref) / I_ref,
           iterations=cp["iterations"], residuals=json.dumps(cp["residuals"][:8]))
    assert abs(Tmid - Tmid_ref) < 0.05 and abs(I - I_ref) / I_ref < 1e-4
    assert set(cp["loop"]) == {"current", "heat"}


def test_picard_nonconvergence_is_an_error(tmp_path):
    from anvil_engine.expr import StudyError
    p = box_project(tmp_path)
    s = {"id": "bad", "quantities": [{"name": "V", "kind": "field", "unit": "V", "region": "bar"},
                                     {"name": "T", "kind": "field", "unit": "K", "region": "bar", "guess": "300 K"}],
         "parameters": {"V0": "0.1 V", "T0": "300 K", "dT1": "1 K"},
         "constants": [{"name": "s0", "value": "1.4e6 S/m", "source": "t"}, {"name": "kw", "value": "16.2 W/(m*K)", "source": "t"}],
         "equations": [{"id": "c", "kind": "pde", "region": "bar", "expr": "0 = div(s0/(1 + (T - T0)/dT1)*grad(V))", "solve_for": "V"},
                       {"id": "h", "kind": "pde", "region": "bar", "expr": "0 = div(kw*grad(T)) + s0*dot(grad(V), grad(V))", "solve_for": "T"}],
         "boundary_conditions": [{"equation": "c", "on": "bar.bottom", "type": "dirichlet", "expr": "V0"},
                                 {"equation": "c", "on": "bar.top", "type": "dirichlet", "expr": "0"},
                                 {"equation": "h", "on": "bar.bottom", "type": "dirichlet", "expr": "T0"},
                                 {"equation": "h", "on": "bar.top", "type": "dirichlet", "expr": "T0"}],
         "solver": {"mesh_size": "5 mm", "picard": {"tol": 1e-12, "max_iter": 3}}}
    with pytest.raises(StudyError) as ei:
        run(p, s)
    assert ei.value.kind == "solver" and "did not converge" in str(ei.value)


def _joule_transient(tmp_path, steps, extra_eqs=None):
    tmp_path.mkdir(parents=True, exist_ok=True)
    p = box_project(tmp_path)
    s = {"id": "tl", "quantities": [{"name": "V", "kind": "field", "unit": "V", "region": "bar"},
                                    {"name": "T", "kind": "field", "unit": "K", "region": "bar", "initial": "300 K"}],
         "parameters": {"V0": "0.1 V", "T0": "300 K"},
         "constants": [{"name": "s0", "value": "1.4e6 S/m", "source": "test input"},
                       {"name": "a_T", "value": "4e-3 1/K", "source": "test input"},
                       {"name": "kw", "value": "16.2 W/(m*K)", "source": "test input"},
                       {"name": "rc", "value": "4e6 J/(m**3*K)", "source": "test input"}],
         "definitions": [{"name": "se", "expr": "s0/(1 + a_T*(T - T0))"}],
         "equations": [{"id": "c", "kind": "pde", "region": "bar", "expr": "0 = div(se*grad(V))", "solve_for": "V"},
                       {"id": "h", "kind": "pde", "region": "bar",
                        "expr": "rc*dt(T) = div(kw*grad(T)) + se*dot(grad(V), grad(V))", "solve_for": "T"}]
                      + (extra_eqs or []),
         "boundary_conditions": [{"equation": "c", "on": "bar.bottom", "type": "dirichlet", "expr": "V0"},
                                 {"equation": "c", "on": "bar.top", "type": "dirichlet", "expr": "0"},
                                 {"equation": "h", "on": "bar.bottom", "type": "dirichlet", "expr": "T0"},
                                 {"equation": "h", "on": "bar.top", "type": "dirichlet", "expr": "T0"}],
         "time": {"end": "600 s", "steps": steps},
         "solver": {"mesh_size": "2.5 mm", "order": 2, "picard": {"tol": 1e-9},
                    "time_scheme": "be"}}  # the test checks backward Euler's first-order halving
    return p, s


def _joule_reference(t_end=600.0, n=401):
    """Independent 1D method of lines: the current is uniform along the bar, j = V0/int(dz/sigma(T)),
    so only T needs a grid; BDF in time at rtol 1e-10."""
    from scipy.integrate import solve_ivp
    L, V0, T0, s0, a, k, rc = 0.1, 0.1, 300.0, 1.4e6, 4e-3, 16.2, 4e6
    z = np.linspace(0, L, n)
    h = z[1] - z[0]

    def rhs(t, Ti):
        T = np.concatenate([[T0], Ti, [T0]])
        sig = s0 / (1 + a * (T - T0))
        j = V0 / np.trapezoid(1 / sig, z)
        lap = (T[2:] - 2 * T[1:-1] + T[:-2]) / h ** 2
        return (k * lap + j ** 2 / sig[1:-1]) / rc
    sol = solve_ivp(rhs, (0, t_end), np.full(n - 2, T0), method="BDF", rtol=1e-10, atol=1e-8)
    assert sol.success
    return float(sol.y[(n - 2) // 2, -1])


def test_transient_picard_joule_heating(tmp_path):
    """Within-step Picard through a transient loop (contract section 25): nonlinear transient heat
    (backward Euler + Newton) <-> quasi-static current with sigma(T). Against an independent 1D
    method-of-lines reference; backward Euler is first order, so the error must halve with dt."""
    from helpers import pde
    ref = _joule_reference()
    errs, out = {}, {}
    for steps in (15, 30):
        p, s = _joule_transient(tmp_path / str(steps), steps)
        r, res = run(p, s)
        info = pde(r, "T")
        Tmid = (info["sol"].asm.basis.probes(np.array([[0.0], [0.0], [0.05]])) @ info["sol"].U[-1]).item()
        cp = res["coupling"][0]
        errs[steps] = Tmid - ref
        out[steps] = (Tmid, cp["mean_iterations"], cp["max_iterations"], cp["step0_iterations"])
        assert cp["transient"] and set(cp["loop"]) == {"c", "h"} and len(cp["iterations_per_step"]) == steps
    record("transient_picard_joule", T_mid_ref=ref, rise_ref=ref - 300.0,
           T_mid_15=out[15][0], err_15=errs[15], T_mid_30=out[30][0], err_30=errs[30],
           err_ratio=errs[15] / errs[30], mean_iter_30=out[30][1], max_iter_30=out[30][2], step0_iter=out[30][3])
    # measured at 30/60 steps: errors -0.758/-0.379 K (ratio 2.001), 0.44% of the 85.5 K rise at 60 steps
    assert abs(errs[30]) < 0.015 * (ref - 300.0)
    assert 1.6 < errs[15] / errs[30] < 2.4            # first order in time: the error halves


def test_transient_loop_with_algebraic_member_is_refused(tmp_path):
    from anvil_engine.study import StudyRun
    p, s = _joule_transient(tmp_path, 4, [{"id": "q", "kind": "algebraic", "expr": "Tm = mean(T, bar)"}])
    s["quantities"].append({"name": "Tm", "kind": "scalar", "unit": "K"})
    s["definitions"][0]["expr"] = "s0/(1 + a_T*(Tm - T0))"
    v = StudyRun(p, s).validate()
    assert any(e["kind"] == "not_supported" and "inside a loop through transient PDEs" in e["message"]
               for e in v["errors"]), v["errors"]


def test_skin_depth_complex(tmp_path):
    """Time-harmonic diffusion into a copper bar driven at one end:
    A(z) = A0 exp(-(1+j) z/delta), delta = sqrt(2/(omega mu0 sigma))."""
    p = box_project(tmp_path, material="copper-c110")
    s = {"id": "skin", "quantities": [{"name": "A", "kind": "field", "unit": "V*s/m", "region": "bar", "complex": True},
                                      {"name": "A_tip", "kind": "scalar", "unit": "V*s/m"}],
         "parameters": {"A0": "1 V*s/m", "omega": "314.159265358979 1/s"},
         "constants": [{"name": "mu0", "value": "1.25663706212e-6 H/m", "source": "CODATA 2018"},
                       {"name": "sig", "value": "5.8e7 S/m", "source": "test input (copper, order of magnitude)"}],
         "equations": [{"id": "eddy", "kind": "pde", "region": "bar", "expr": "0 = div(grad(A))/mu0 - j*omega*sig*A"},
                       {"id": "tip", "kind": "algebraic", "expr": "A_tip = mean(A, bar.top)"}],
         "boundary_conditions": [{"equation": "eddy", "on": "bar.bottom", "type": "dirichlet", "expr": "A0"}],
         "solver": {"mesh_size": "2 mm", "order": 2}}
    r, res = run(p, s)
    from helpers import pde
    delta = math.sqrt(2 / (314.159265358979 * 1.25663706212e-6 * 5.8e7))
    info = pde(r, "A")
    zs = np.array([delta, 2 * delta])
    got = info["sol"].asm.basis.probes(np.vstack([0 * zs, 0 * zs, zs])) @ info["sol"].U[0]
    exact = np.exp(-(1 + 1j) * zs / delta)
    record("skin_depth", delta_mm=delta * 1e3, abs_at_delta=float(abs(got[0])), exact_abs=float(abs(exact[0])),
           phase_at_delta=float(np.angle(got[0])), exact_phase=-1.0,
           max_abs_err=float(np.abs(got - exact).max()),
           fields=json.dumps(sorted(res["fields"])), A_tip=json.dumps(res["scalars"]["A_tip"]))
    assert set(res["fields"]) == {"A.re", "A.im", "A.abs"}
    assert np.abs(got - exact).max() < 0.01
    assert {"re", "im", "abs", "phase"} <= set(res["scalars"]["A_tip"])


def _solenoid(tmp_path, box="140 mm", h="12 mm"):
    import shutil
    from anvil_engine.materials import MaterialsDB
    from anvil_engine.project import Project
    from anvil_engine.study import StudyRun
    src = pathlib.Path(__file__).resolve().parents[1] / "examples" / "solenoid"
    dst = tmp_path / "solenoid"
    shutil.copytree(src, dst)
    p = Project(MaterialsDB(tmp_path / "m.db"))
    p.open(str(dst / "solenoid.anvil.json"))
    if box != "80 mm":
        p.param_set("box_w", box); p.param_set("box_h", "260 mm"); p.param_set("z0", "80 mm")
    sd = json.loads(json.dumps(p.studies["solenoid-b"]))
    sd["solver"]["mesh_size"] = h
    r = StudyRun(p, sd)
    return r, r.solve()


def test_solenoid_b_field(tmp_path):
    """Magnetostatic A-formulation (Nedelec), 1000 A-turns over 100 mm: B averaged over the core vs
    the exact current-loop (Biot-Savart) volume mean 11.427 mT; the box truncation is the main error."""
    r, res = _solenoid(tmp_path)
    B = res["scalars"]["B_core"]["value"]
    exact = 11.427258246295269
    ch = {c["name"]: c for c in res["checks"]}
    record("solenoid_B", B_core_mT=B, exact_mT=exact, rel_err=(B - exact) / exact, box="140 mm", mesh="12 mm",
           dofs=res["resources"]["dofs"], gauge=ch["energy_balance"]["detail"][:120])
    assert abs(B - exact) / exact < 0.03
    assert ch["energy_balance"]["status"] == "pass"


def test_curl_independent_of_gauge(tmp_path, monkeypatch):
    vals = []
    for g in ("1e-8", "1e-12"):
        monkeypatch.setenv("ANVIL_GAUGE_FACTOR", g)
        r, res = _solenoid(tmp_path / g, box="80 mm", h="12 mm")
        vals.append(res["scalars"]["B_core"]["value"])
    record("solenoid_gauge", B_eps_1e8=vals[0], B_eps_1e12=vals[1], rel_diff=abs(vals[0] - vals[1]) / vals[0])
    assert abs(vals[0] - vals[1]) / vals[0] < 1e-6


def test_species_only_file_is_a_validate_error(tmp_path):
    from anvil_engine.study import StudyRun
    from anvil_engine.project import Project
    from anvil_engine.materials import MaterialsDB
    p = Project(MaterialsDB(tmp_path / "m.db"))
    p._invalidate()
    s = {"id": "x", "quantities": [{"name": "gas", "kind": "mixture", "mechanism": "nasa_gas.yaml",
                                    "composition": "CH4:1, O2:2"}, {"name": "T_ad", "kind": "scalar", "unit": "K"}],
         "equations": [{"id": "t", "kind": "algebraic", "expr": "T_ad = equilibrium_T(gas, HP)"}]}
    v = StudyRun(p, s).validate()
    assert any(e["kind"] == "validation" and "species thermo only" in e["message"] for e in v["errors"]), v


def test_eddy_current_cylinder_bessel(tmp_path):
    """Long conducting cylinder in an axial AC field (H(curl) + complex):
    H_z(r) = H_air J0(k r)/J0(k a), k^2 = -j omega mu0 sigma, delta = 5 mm = a/2.
    Mesh trend of Bm/B0 vs exact 0.6187-0.3569j: 5 mm 0.6278-0.3928j, 3.5 mm 0.6266-0.3855j,
    2.5 mm 0.6236-0.3717j (lowest-order Nedelec, first order). The rod runs the full box height,
    the lateral walls carry the uniform-field potential (B0/2)[-y, x, 0] and top/bottom are
    natural (n x H = 0, exact for a purely axial H): an axially invariant problem."""
    from scipy.special import jv
    from anvil_engine.materials import MaterialsDB
    from anvil_engine.project import Project
    mu0, f, a, delta = 1.25663706212e-6, 1000.0, 0.010, 0.005
    w = 2 * math.pi * f
    sig = 2 / (w * mu0 * delta ** 2)
    p = Project(MaterialsDB(tmp_path / "m.db"))
    p.doc = {"contract_version": 0, "name": "eddy", "parameters": {"a": "10 mm", "box": "40 mm"}, "studies": [],
             "parts": [
                 {"id": "rod", "material": "copper-c110", "features": [
                     {"op": "sketch", "id": "s1", "shapes": [{"type": "circle", "r": "a"}]},
                     {"op": "extrude", "id": "e1", "sketch": "s1", "distance": "box"}]},
                 {"id": "air", "material": "air", "features": [
                     {"op": "sketch", "id": "s1", "shapes": [{"type": "rect", "w": "box", "h": "box"}]},
                     {"op": "extrude", "id": "e1", "sketch": "s1", "distance": "box"},
                     {"op": "boolean", "id": "b1", "tool": "rod", "mode": "cut"}]}],
             "regions": {"air.walls": {"part": "air", "select": "faces_of:e1.side"}}}
    p._invalidate()
    s = {"id": "eddy",
         "parameters": {"B0": "1 T", "omega": f"{w} 1/s"},
         "constants": [{"name": "mu0", "value": "1.25663706212e-6 H/m", "source": "CODATA 2018"},
                       {"name": "sig", "value": f"{sig} S/m", "source": "test input (delta = 5 mm at 1 kHz)"}],
         "quantities": [{"name": "A", "kind": "field", "unit": "T*m", "region": ["air", "rod"], "space": "hcurl"},
                        {"name": "Bm", "kind": "scalar", "unit": "T"}],
         "equations": [{"id": "eddy", "kind": "pde", "region": ["air", "rod"],
                        "expr": "0 = curl(curl(A)/mu0) + j*omega*sig*inside(rod)*A"},
                       {"id": "bm", "kind": "algebraic", "expr": "Bm = mean(dot(curl(A), e_z), rod)"}],
         "boundary_conditions": [{"equation": "eddy", "on": "air.walls", "type": "tangential",
                                  "expr": "[-B0*y/2, B0*x/2, 0]"}],
         # Joule power needs conj(), which the grammar does not have yet: only B is compared
         "solver": {"mesh_size": "2.5 mm"}}
    r, res = run(p, s)
    k = np.sqrt(-1j * w * mu0 * sig)
    fr = 2 / (k * a) * jv(1, k * a) / jv(0, k * a)  # rod mean / air field, Bessel solution
    # A fixed on the walls fixes the FLUX through the box (loop integral of A), not the wall
    # field: the air (uniform H_z) carries what the rod screens, Phi = B0 * box^2.
    L = 0.040
    exact = fr * L ** 2 / (L ** 2 - math.pi * a ** 2 * (1 - fr))
    bm = res["scalars"]["Bm"]
    got = complex(bm["re"], bm["im"])
    err = abs(got - exact) / abs(exact)
    record("eddy_cylinder", Bm=json.dumps([round(got.real, 5), round(got.imag, 5)]),
           exact=json.dumps([round(exact.real, 5), round(exact.imag, 5)]), rel_err=err,
           abs_ratio=abs(got) / abs(exact), phase_err_rad=float(np.angle(got) - np.angle(exact)),
           dofs=res["resources"]["dofs"], gauge=[c["detail"][:90] for c in res["checks"]] if res["checks"] else "")
    assert err < 0.03


def test_flux_of_hcurl_field_is_not_supported(tmp_path):
    from anvil_engine.materials import MaterialsDB
    from anvil_engine.project import Project
    from anvil_engine.study import StudyRun
    p = box_project(tmp_path)
    s = {"id": "f", "constants": [{"name": "mu0", "value": "1.25663706212e-6 H/m", "source": "CODATA"}],
         "quantities": [{"name": "A", "kind": "field", "unit": "T*m", "region": "bar", "space": "hcurl"},
                        {"name": "q", "kind": "scalar", "unit": "A"}],
         "equations": [{"id": "m", "kind": "pde", "region": "bar", "expr": "curl(curl(A)/mu0) = [0 A/m**2, 0 A/m**2, 1 A/m**2]"},
                       {"id": "qq", "kind": "algebraic", "expr": "q = flux(A, bar.top)"}]}
    v = StudyRun(p, s).validate()
    assert any(e["kind"] == "not_supported" and "H(curl)" in e["message"] for e in v["errors"]), v["errors"]


def test_equilibrium_gamma_M_cp_ideal_gas_identity(tmp_path):
    """Frozen gamma, molar mass and cp at the equilibrium composition of CH4/O2 (stoichiometric,
    20 bar). Not a Cantera re-run: the ideal-gas identity gamma = cp/(cp - R/M) is evaluated in the
    study grammar, so a wrong unit on M (g/mol) or cp (molar basis) fails it."""
    from anvil_engine.materials import MaterialsDB
    from anvil_engine.project import Project
    p = Project(MaterialsDB(tmp_path / "m.db"))
    p._invalidate()
    s = {"id": "props",
         "constants": [{"name": "Ru", "value": "8.314462618 J/(mol*K)", "source": "CODATA 2018"}],
         "quantities": [{"name": "gas", "kind": "mixture", "mechanism": "gri30.yaml",
                         "composition": "CH4:1, O2:2", "T": "298.15 K", "p": "20 bar"},
                        {"name": "Tc", "kind": "scalar", "unit": "K"},
                        {"name": "g", "kind": "scalar", "unit": "1"},
                        {"name": "M", "kind": "scalar", "unit": "g/mol"},
                        {"name": "cp", "kind": "scalar", "unit": "J/(kg*K)"},
                        {"name": "g_ideal", "kind": "scalar", "unit": "1"}],
         "equations": [{"id": "tc", "kind": "algebraic", "expr": "Tc = equilibrium_T(gas, HP)"},
                       {"id": "g", "kind": "algebraic", "expr": "g = equilibrium_gamma(gas, HP)"},
                       {"id": "m", "kind": "algebraic", "expr": "M = equilibrium_M(gas, HP)"},
                       {"id": "cp", "kind": "algebraic", "expr": "cp = equilibrium_cp(gas, HP)"},
                       {"id": "gi", "kind": "algebraic", "expr": "g_ideal = cp/(cp - Ru/M)"}],
         "checks": ["units"]}
    r, res = run(p, s)
    sc = {k: v["value"] for k, v in res["scalars"].items()}
    record("equilibrium_gamma_M_cp", Tc_K=sc["Tc"], gamma=sc["g"], M_g_per_mol=sc["M"], cp=sc["cp"],
           gamma_identity=sc["g_ideal"])
    assert abs(sc["g"] - sc["g_ideal"]) < 1e-6 * sc["g"]
    assert 15 < sc["M"] < 30 and 1.05 < sc["g"] < 1.35  # sanity range for hot CH4/O2 products
    assert all(c["status"] == "pass" for c in res["checks"])


def _rocket(tmp_path):
    import shutil
    from anvil_engine.materials import MaterialsDB
    from anvil_engine.project import Project
    src = pathlib.Path(__file__).resolve().parents[1] / "examples" / "rocket"
    shutil.copytree(src, tmp_path / "rocket")
    p = Project(MaterialsDB(tmp_path / "m.db"))
    p.open(str(tmp_path / "rocket" / "rocket.anvil.json"))
    return p


def test_rocket_performance_vs_cantera_expansion(tmp_path):
    """Quasi-1D frozen-gamma nozzle (examples/rocket, rocket-perf) against Cantera's own isentropic
    expansion from the same chamber equilibrium to the same exit pressure: frozen composition with
    temperature-dependent cp (the model's assumption without constant gamma), and shifting
    equilibrium (an upper bound). Not the same calculation: Cantera integrates h(s, p) directly."""
    import math as m
    from anvil_engine import chem  # noqa: F401  (imports ruamel before cantera)
    import cantera as ct
    p = _rocket(tmp_path)
    r, res = run(p, p.studies["rocket-perf"])
    sc = {k: v["value"] for k, v in res["scalars"].items()}
    pe = sc["pe"] * 1e5
    out = {}
    for shifting in (False, True):
        g = ct.Solution("gri30.yaml")
        g.TPX = 298.15, 20e5, "CH4:1, O2:1.7046"
        g.equilibrate("HP")
        h0, s0 = g.enthalpy_mass, g.entropy_mass
        g.SP = s0, pe
        if shifting:
            g.equilibrate("SP")
        out[shifting] = (g.T, m.sqrt(2 * (h0 - g.enthalpy_mass)))
    ve_fr, ve_sh = out[False][1], out[True][1]
    record("rocket_perf", Tc=sc["Tc"], gamma=sc["g"], Me=sc["Me"], pe_bar=sc["pe"], ve=sc["ve"],
           ve_cantera_frozen=ve_fr, ve_cantera_shifting=ve_sh, rel_vs_frozen=(sc["ve"] - ve_fr) / ve_fr,
           Te=sc["Te"], Te_cantera_frozen=out[False][0], F_N=sc["F"], Isp_s=sc["Isp"], mdot=sc["mdot"])
    assert sc["Me"] > 1  # the supersonic root of the area-Mach relation
    assert abs(sc["ve"] - ve_fr) / ve_fr < 0.015
    assert sc["ve"] < ve_sh


def test_equilibrium_transport_Pr_identity(tmp_path):
    """equilibrium_mu/k/Pr (contract section 30): Pr = mu*cp/k evaluated in the study grammar
    must equal equilibrium_Pr, so a unit slip on mu or k fails."""
    from anvil_engine.materials import MaterialsDB
    from anvil_engine.project import Project
    p = Project(MaterialsDB(tmp_path / "m.db"))
    p._invalidate()
    s = {"id": "tr",
         "quantities": [{"name": "gas", "kind": "mixture", "mechanism": "gri30.yaml",
                         "composition": "CH4:1, O2:1.7046", "T": "298.15 K", "p": "20 bar"},
                        {"name": "mu_g", "kind": "scalar", "unit": "Pa*s"},
                        {"name": "k_g", "kind": "scalar", "unit": "W/(m*K)"},
                        {"name": "Pr_g", "kind": "scalar", "unit": "1"},
                        {"name": "Pr_id", "kind": "scalar", "unit": "1"}],
         "equations": [{"id": "mu", "kind": "algebraic", "expr": "mu_g = equilibrium_mu(gas, HP)"},
                       {"id": "k", "kind": "algebraic", "expr": "k_g = equilibrium_k(gas, HP)"},
                       {"id": "pr", "kind": "algebraic", "expr": "Pr_g = equilibrium_Pr(gas, HP)"},
                       {"id": "pi", "kind": "algebraic", "expr": "Pr_id = mu_g*equilibrium_cp(gas, HP)/k_g"}],
         "checks": ["units"]}
    r, res = run(p, s)
    sc = {k: v["value"] for k, v in res["scalars"].items()}
    record("equilibrium_transport", mu=sc["mu_g"], k=sc["k_g"], Pr=sc["Pr_g"], Pr_identity=sc["Pr_id"])
    assert abs(sc["Pr_g"] - sc["Pr_id"]) < 1e-9 * sc["Pr_g"]
    assert 5e-5 < sc["mu_g"] < 2e-4 and 0.5 < sc["Pr_g"] < 0.9  # hot combustion gas, sanity range


def test_transport_without_data_is_a_validate_error(tmp_path):
    """airNASA9.yaml is a bundled gas phase without transport data."""
    from anvil_engine.materials import MaterialsDB
    from anvil_engine.project import Project
    from anvil_engine.study import StudyRun
    p = Project(MaterialsDB(tmp_path / "m.db"))
    p._invalidate()
    s = {"id": "x", "quantities": [{"name": "gas", "kind": "mixture", "mechanism": "airNASA9.yaml",
                                    "composition": "O2:1, N2:3.76", "T": "300 K", "p": "1 atm"},
                                   {"name": "mu_g", "kind": "scalar", "unit": "Pa*s"}],
         "equations": [{"id": "m", "kind": "algebraic", "expr": "mu_g = equilibrium_mu(gas, HP)"}]}
    v = StudyRun(p, s).validate()
    assert any("no transport data" in e["message"] for e in v["errors"]), v["errors"]


def test_geometry_expressions_take_math_functions():
    from anvil_engine.geometry import _len
    from anvil_engine.units import quantity as q
    P = {"r_t": q("10 mm"), "a": q("3 mm"), "b": q("4 mm"), "ang": q("30 deg")}
    assert abs(_len("r_t*sqrt(8)", P) - 0.028284271247461902) < 1e-15
    assert abs(_len("sqrt(a**2 + b**2)", P) - 0.005) < 1e-15
    assert abs(_len("max(a, b, 3.5 mm)", P) - 0.004) < 1e-15
    assert abs(_len("r_t*sin(ang)", P) - 0.005) < 1e-12
    assert abs(_len("2*pi*r_t", P) - 0.06283185307179587) < 1e-15
    assert abs(q("atan2(b, a)", P).to("radian").magnitude - 0.9272952180016122) < 1e-15


def test_user_mechanisms_lifecycle(tmp_path):
    """Contract section 28 (CR-19). Fixture: the text of Cantera's h2o2.yaml stored under a user
    name, so a study on it must reproduce the bundled file's answer exactly."""
    import asyncio
    import hashlib
    from anvil_engine import chem  # noqa: F401  (imports ruamel before cantera)
    from anvil_engine.materials import MaterialsDB
    from anvil_engine.project import Project
    from anvil_engine.server import Engine, dispatch
    from anvil_engine.study import StudyRun
    import cantera as ct
    data = pathlib.Path(ct.__file__).parent / "data"
    h2o2 = (data / "h2o2.yaml").read_text()
    p = Project(MaterialsDB(tmp_path / "m.db"))
    p._invalidate()
    eng = Engine(p)

    class WS:
        def __init__(self, client):
            self.anvil_client = client

    def call(ws, method, **params):
        return asyncio.run(dispatch(eng, {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}, ws))

    ui, agent = WS("ui"), WS("agent")
    r = call(agent, "mechanisms.put", name="h2-test", yaml=h2o2, source="test fixture: Cantera h2o2.yaml",
             added_by="user")  # the claim is overridden by the connection
    assert "result" in r, r
    r = r["result"]
    assert r["sha256"] == hashlib.sha256(h2o2.encode()).hexdigest()
    assert (r["species_count"], r["reaction_count"], r["licence"]) == (10, 29, "unknown")
    got = call(ui, "mechanisms.get", name="h2-test")["result"]
    assert got["added_by"] == "research-agent" and got["yaml"] == h2o2 and not got["bundled"]
    lst = {m["name"]: m for m in call(ui, "mechanisms.list")["result"]["mechanisms"]}
    assert lst["h2-test"]["bundled"] is False and lst["gri30"]["bundled"] is True
    assert "nasa_gas" not in lst  # species-only bundled files are not offered as gas mechanisms

    def study(mech):
        return {"id": f"s-{mech}", "quantities": [
            {"name": "gas", "kind": "mixture", "mechanism": mech, "composition": "H2:2, O2:1", "T": "300 K", "p": "1 atm"},
            {"name": "Tad", "kind": "scalar", "unit": "K"}],
            "equations": [{"id": "t", "kind": "algebraic", "expr": "Tad = equilibrium_T(gas, HP)"}]}
    _, mine = run(p, study("h2-test"))
    _, ref = run(p, study("h2o2.yaml"))
    assert mine["scalars"]["Tad"]["value"] == ref["scalars"]["Tad"]["value"]
    mf = mine["chemistry"]["mechanism_files"][0]
    assert mf["sha256"] == r["sha256"] and mf["source"].startswith("test fixture") and mf["licence"] == "unknown"
    assert ref["chemistry"]["mechanism_files"][0]["bundled"] is True
    record("user_mechanism", Tad_user=mine["scalars"]["Tad"]["value"], Tad_bundled=ref["scalars"]["Tad"]["value"])

    def refused(**kw):
        e = call(ui, "mechanisms.put", **kw)
        assert "error" in e, e
        return e["error"]["message"]
    assert "source" in refused(name="x", yaml=h2o2, source=" ")
    assert "bundled" in refused(name="gri30", yaml=h2o2, source="s")
    assert "cap" in refused(name="big", yaml="#" * (21 * 1024 * 1024), source="s")
    assert "refused" in refused(name="thermo-only", yaml=(data / "nasa_gas.yaml").read_text(), source="s")
    from anvil_engine import mechanisms
    assert not any(f.name.startswith(".put-") for f in mechanisms.mech_dir().iterdir())  # refused puts leave nothing

    # >500 species: a reactor run warns (species count raised in the stored metadata; no 500-species fixture)
    meta_f = mechanisms.mech_dir() / "h2-test.json"
    meta = json.loads(meta_f.read_text())
    meta["species_count"] = 600
    meta_f.write_text(json.dumps(meta))
    s = study("h2-test")
    s["equations"] = [{"id": "burn", "kind": "reactor", "mixture": "gas", "model": "const_pressure"},
                      {"id": "t", "kind": "algebraic", "expr": "Tad = gas.T"}]
    s["time"] = {"end": "1 ms", "steps": 2}
    v = StudyRun(p, s).validate()
    assert any("600 species" in w["message"] and "slow" in w["message"] for w in v["warnings"]), v["warnings"]

    # delete: refused while a study uses it, then allowed; afterwards the name no longer resolves
    p.studies["uses"] = study("h2-test")
    e = call(ui, "mechanisms.delete", name="h2-test")
    assert "error" in e and "used by studies" in e["error"]["message"]
    del p.studies["uses"]
    assert call(ui, "mechanisms.delete", name="h2-test")["result"]["deleted"]
    assert "error" in call(ui, "mechanisms.delete", name="gri30")
    v = StudyRun(p, study("h2-test")).validate()
    assert any("neither a stored user mechanism" in x["message"] for x in v["errors"]), v["errors"]


def test_eddy_disc_torque_against_smythe(tmp_path):
    """examples/eddy-disc: a thin copper disc under one circular pole at low speed. The electric potential
    phi carries the currents' return paths; the torque is checked against Smythe 1942 eq. 22 (SI form in the
    example's README). Measured: 1.053 / 1.036 / 1.025 at 2.5 / 1.5 / 1.0 mm (first order in h, step() cuts
    the pole edge); without phi (no return paths) it would be 2.12x."""
    import shutil
    from anvil_engine.materials import MaterialsDB
    from anvil_engine.project import Project
    from anvil_engine.study import StudyRun
    src = pathlib.Path(__file__).resolve().parents[1] / "examples" / "eddy-disc"
    dst = tmp_path / "eddy-disc"
    shutil.copytree(src, dst)
    p = Project(MaterialsDB(tmp_path / "m.db"))
    p.open(str(dst / "eddy-disc.anvil.json"))
    sd = json.loads(json.dumps(p.studies["eddy-disc-torque"]))
    res = StudyRun(p, sd).solve()
    T = res["scalars"]["T_brake"]["value"]
    sig, b, B0, a, c, w, A = 5.8e7, 2e-3, 0.5, 15e-3, 60e-3, 1.0, 0.1
    smythe = math.pi / 2 * sig * b * B0 ** 2 * a ** 2 * c ** 2 * w * (1 - A ** 2 * a ** 2 / (A ** 2 - c ** 2) ** 2)
    record("eddy_disc_smythe", T_Nm=T, smythe_Nm=smythe, ratio=T / smythe, mesh="1.5 mm",
           elements=res["resources"]["elements"])
    assert 1.0 < T / smythe < 1.06, (T, smythe)
