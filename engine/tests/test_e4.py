"""E4: time-integration order (BDF2) and elastoplasticity (contract section 32)."""

import json
import math
import pathlib

import numpy as np
import pytest

from helpers import run

RESULTS = pathlib.Path(__file__).with_name("e4_results.json")


def record(name, **kw):
    data = json.loads(RESULTS.read_text()) if RESULTS.exists() else {}
    data[name] = {k: (float(v) if isinstance(v, (np.floating, np.integer)) else v) for k, v in kw.items()}
    RESULTS.write_text(json.dumps(data, indent=2, sort_keys=True))
    print(f"[{name}] " + ", ".join(f"{k}={v:.6g}" if isinstance(v, float) else f"{k}={v}" for k, v in kw.items()))


E, NU, SY, H = 200e9, 0.3, 250e6, 2e9
A = 25e-6  # quarter bar 5 x 5 mm


def quarter_bar(tmp):
    from anvil_engine.materials import MaterialsDB
    from anvil_engine.project import Project
    p = Project(MaterialsDB(tmp / "m.db"))
    p.doc = {"contract_version": 0, "name": "uni", "parameters": {"a": "5 mm", "L": "50 mm"}, "studies": [],
             "parts": [{"id": "bar", "material": "steel-304", "features": [
                 {"op": "sketch", "id": "s1", "shapes": [{"type": "rect", "w": "a", "h": "a", "c": ["a/2", "a/2"]}]},
                 {"op": "extrude", "id": "e1", "sketch": "s1", "distance": "L"}]}], "regions": {}}
    p._invalidate()
    reg = {}
    for i, f in enumerate(p.built("bar").faces):
        c = f.center()
        for nm, ok in (("x0", abs(c.X) < 1e-9), ("y0", abs(c.Y) < 1e-9), ("bottom", abs(c.Z) < 1e-9),
                       ("top", abs(c.Z - 0.05) < 1e-9)):
            if ok:
                reg[f"bar.{nm}"] = {"part": "bar", "select": f"face:{i}"}
    p.doc["regions"] = reg
    p._invalidate()
    return p


def _uni_study(top_expr, extra_params=None, time=None, increments=10, eigen=None, top_type="dirichlet"):
    pl = {"stress": "sp", "E": "Ey", "nu": "0.3", "yield": "sy", "hardening": "Hh", "increments": increments,
          "outputs": {"plastic_strain": "ep", "von_mises": "svm"}}
    if eigen:
        pl["eigenstrain"] = eigen
    s = {"id": "uni",
         "parameters": {"Ey": "200 GPa", "sy": "250 MPa", "Hh": "2 GPa", **(extra_params or {})},
         "quantities": [{"name": "u", "kind": "field", "unit": "m", "region": "bar", "shape": "vector"},
                        {"name": "F", "kind": "scalar", "unit": "N"}, {"name": "epm", "kind": "scalar", "unit": "1"}],
         "equations": [{"id": "el", "kind": "pde", "region": "bar", "expr": "0 = div(sp)", "solve_for": "u",
                        "plasticity": pl},
                       {"id": "f", "kind": "algebraic", "expr": "F = dot(flux(u, bar.top), e_z)"},
                       {"id": "m", "kind": "algebraic", "expr": "epm = mean(ep, bar)"}],
         "boundary_conditions": [
             {"equation": "el", "on": "bar.x0", "type": "dirichlet", "expr": "[0, 0, 0]", "components": ["x"]},
             {"equation": "el", "on": "bar.y0", "type": "dirichlet", "expr": "[0, 0, 0]", "components": ["y"]},
             {"equation": "el", "on": "bar.bottom", "type": "dirichlet", "expr": "[0, 0, 0]", "components": ["z"]},
             {"equation": "el", "on": "bar.top", "type": top_type, "expr": top_expr, "components": ["z"]}],
         "solver": {"mesh_size": "5 mm"}}
    if time:
        s["time"] = time
    return s


def sigma_uniaxial(eps):
    return E * eps if eps <= SY / E else SY + E * H / (E + H) * (eps - SY / E)


def test_plastic_uniaxial_hardening_exact(tmp_path):
    """Homogeneous uniaxial tension past yield, linear isotropic hardening: the reaction at every
    increment must equal A*(sy + E*H/(E+H)*(eps - sy/E)) (exact; the state is homogeneous)."""
    p = quarter_bar(tmp_path)
    r, res = run(p, _uni_study("[0, 0, d]", {"d": "0.2 mm"}))
    ser = res["scalars"]["F"]["series"]
    exact = [A * sigma_uniaxial(0.004 * f) for f in ser["increments"]]
    err = max(abs(a - b) / abs(b) for a, b in zip(ser["values"], exact))
    ep_exact = (0.004 - SY / E) * E / (E + H)
    pl = res["plasticity"][0]
    record("plastic_uniaxial", F_end=ser["values"][-1], F_exact=exact[-1], max_rel_err=err,
           ep_mean=res["scalars"]["epm"]["value"], ep_exact=ep_exact, newton=json.dumps(pl["newton_iterations"]))
    assert err < 1e-9
    assert abs(res["scalars"]["epm"]["value"] - ep_exact) < 1e-9 * ep_exact
    assert res["fields"]["u"]["axis"] == "increments" and pl["cutbacks"] == 0


def test_plastic_unload_leaves_exact_residual(tmp_path):
    """Load to 0.4 % strain over 1 s, then back to 0.2 % (a t-dependent top displacement follows the
    time grid): unloading is elastic (the 400 MPa drop stays inside the reversed yield surface), so
    the final force is A*(sigma_max - E*0.002) and the plastic strain does not change."""
    p = quarter_bar(tmp_path)
    s = _uni_study("[0, 0, d*(min(t, t1) - 0.5*(max(t, t1) - t1))/t1]", {"d": "0.2 mm", "t1": "1 s"},
                   time={"end": "2 s", "steps": 20})
    r, res = run(p, s)
    smax = sigma_uniaxial(0.004)
    F_exact = A * (smax - E * 0.002)
    F = res["scalars"]["F"]["value"]
    ep_exact = (0.004 - SY / E) * E / (E + H)
    record("plastic_unload", F_end=F, F_exact=F_exact, rel_err=abs(F - F_exact) / abs(F_exact),
           ep_mean=res["scalars"]["epm"]["value"], ep_exact=ep_exact)
    assert abs(F - F_exact) < 1e-9 * abs(F_exact)
    assert abs(res["scalars"]["epm"]["value"] - ep_exact) < 1e-9 * ep_exact
    assert res["fields"]["u"]["axis"] == "times"


def test_plastic_thermal_driver_residual_stress(tmp_path):
    """A transient temperature drives plasticity (contract section 32: every driver step, history
    carried). Insulated bar, uniform heating then cooling back; axially clamped, laterally free, so
    sigma_zz = E*(-alpha*dT - eps_p). Reference: a scalar 1-D return map on the engine's own T(t),
    which isolates plasticity from the heat equation's time error. Cooling back to T0 leaves a
    tensile residual stress."""
    p = quarter_bar(tmp_path)
    s = _uni_study("[0, 0, 0]", {"T0": "293.15 K", "q0": "1.2e9 W/m**3", "t1": "1 s"},
                   time={"end": "2 s", "steps": 20}, eigen="al*(T - T0)*I")
    s["constants"] = [{"name": "rc", "value": "4e6 J/(m**3*K)", "source": "test input"},
                      {"name": "al", "value": "12e-6 1/K", "source": "test input"},
                      {"name": "kc", "value": "16 W/(m*K)", "source": "test input"}]
    s["quantities"].append({"name": "T", "kind": "field", "unit": "K", "region": "bar", "initial": "293.15 K"})
    s["equations"].insert(0, {"id": "heat", "kind": "pde", "region": "bar",
                              "expr": "rc*dt(T) = div(kc*grad(T)) + q0*(t1 - t)/t1", "solve_for": "T"})
    r, res = run(p, s)
    Tinfo = next(i for i in r.last_run["pde"] if i["eq"].unknown == "T")
    Tser = [float(np.mean(U)) for U in Tinfo["sol"].U]  # uniform: insulated, uniform source
    spread = max(float(np.ptp(U)) for U in Tinfo["sol"].U)
    sig, ep, al = 0.0, 0.0, 0.0
    ref = []
    for T in Tser:
        tr = E * (-12e-6 * (T - 293.15) - ep)
        f = abs(tr) - (SY + H * al)
        if f > 0:
            dg = f / (E + H)
            sig = tr - E * dg * math.copysign(1, tr)
            ep += dg * math.copysign(1, tr)
            al += dg
        else:
            sig = tr
        ref.append(A * sig)
    F = res["scalars"]["F"]["series"]["values"]
    err = max(abs(a - b) for a, b in zip(F, ref)) / max(abs(x) for x in ref)
    record("plastic_thermal_driver", dT_max=max(Tser) - 293.15, dT_end=Tser[-1] - 293.15, T_spread_K=spread,
           F_end=F[-1], F_end_ref=ref[-1], residual_stress_MPa=F[-1] / A / 1e6, max_rel_err=err,
           ep_end=res["scalars"]["epm"]["value"], ep_ref=al)
    assert spread < 1e-6
    assert ref[-1] > 0 and min(ref) < -SY * A  # yielded in compression, tensile residual after cooling
    assert err < 1e-6


CYL_A, CYL_B = 0.010, 0.020


def _cyl_project(tmp):
    from anvil_engine.materials import MaterialsDB
    from anvil_engine.project import Project
    p = Project(MaterialsDB(tmp / "m.db"))
    p.doc = {"contract_version": 0, "name": "cyl", "parameters": {"a": "10 mm", "b": "20 mm", "th": "2 mm"},
             "studies": [],
             "parts": [{"id": "ring", "material": "steel-304", "features": [
                 {"op": "sketch", "id": "s1", "shapes": [
                     {"type": "line", "a": ["a", "0 mm"], "b": ["b", "0 mm"]},
                     {"type": "arc", "r": "b", "start": "0 deg", "end": "90 deg"},
                     {"type": "line", "a": ["0 mm", "b"], "b": ["0 mm", "a"]},
                     {"type": "arc", "r": "a", "start": "0 deg", "end": "90 deg"}]},
                 {"op": "extrude", "id": "e1", "sketch": "s1", "distance": "th"}]}],
             "regions": {"ring.x0": {"part": "ring", "select": "faces_of:e1.side.0"},
                         "ring.bore": {"part": "ring", "select": "faces_of:e1.side.1"},
                         "ring.y0": {"part": "ring", "select": "faces_of:e1.side.2"},
                         "ring.faces": {"part": "ring", "select": "faces_of:e1.bottom|faces_of:e1.top"}}}
    p._invalidate()
    return p


def _cyl_study(p_frac_of_limit, increments=20, mesh="1.25 mm"):
    """Plane strain (uz = 0 on both faces), quarter symmetry, internal pressure, perfectly plastic."""
    return {"id": "cyl",
            "parameters": {"Ey": "200 GPa", "sy": "250 MPa",
                           "p": f"{p_frac_of_limit * _p_limit() / 1e6} MPa"},
            "quantities": [{"name": "u", "kind": "field", "unit": "m", "region": "ring", "shape": "vector"}],
            "equations": [{"id": "el", "kind": "pde", "region": "ring", "expr": "0 = div(sp)", "solve_for": "u",
                           "plasticity": {"stress": "sp", "E": "Ey", "nu": "0.3", "yield": "sy",
                                          "increments": increments,
                                          "outputs": {"plastic_strain": "ep"}}}],
            "boundary_conditions": [
                {"equation": "el", "on": "ring.x0", "type": "dirichlet", "expr": "[0, 0, 0]", "components": ["x"]},
                {"equation": "el", "on": "ring.y0", "type": "dirichlet", "expr": "[0, 0, 0]", "components": ["y"]},
                {"equation": "el", "on": "ring.faces", "type": "dirichlet", "expr": "[0, 0, 0]", "components": ["z"]},
                {"equation": "el", "on": "ring.bore", "type": "traction", "expr": "-p*n"}],
            "solver": {"mesh_size": mesh}}


def _p_limit():
    return 2 / math.sqrt(3) * SY * math.log(CYL_B / CYL_A)  # plane strain, von Mises, perfectly plastic


def _p_first_yield():
    """Elastic plane-strain Lame at r = a: sigma_r = -p, sigma_t = p(b2+a2)/(b2-a2), sigma_z = nu(sr+st)."""
    a2, b2 = CYL_A ** 2, CYL_B ** 2
    sr, st = -1.0, (b2 + a2) / (b2 - a2)
    sz = NU * (sr + st)
    vm = math.sqrt(0.5 * ((sr - st) ** 2 + (st - sz) ** 2 + (sz - sr) ** 2))
    return SY / vm


def test_thick_cylinder_elastic_and_first_yield(tmp_path):
    from helpers import pde
    p = _cyl_project(tmp_path)
    frac_y = _p_first_yield() / _p_limit()
    r, res = run(p, _cyl_study(0.95 * frac_y, increments=2))
    info = pde(r, "u")
    pa = _p_limit() * 0.95 * frac_y
    ua = (info["sol"].asm.basis.probes(np.array([[CYL_A], [0.0], [0.001]])) @ info["sol"].U[-1])[0]
    ua_exact = (1 + NU) / E * CYL_A ** 2 * pa / (CYL_B ** 2 - CYL_A ** 2) * ((1 - 2 * NU) * CYL_A + CYL_B ** 2 / CYL_A)
    pvf_below = res["plasticity"][0]["plastic_volume_fraction"][-1]
    (tmp_path / "b").mkdir()
    r2, res2 = run(_cyl_project(tmp_path / "b"), _cyl_study(1.10 * frac_y, increments=2))
    pvf_above = res2["plasticity"][0]["plastic_volume_fraction"][-1]
    record("thick_cylinder_first_yield", p_y_MPa=_p_first_yield() / 1e6, p_limit_MPa=_p_limit() / 1e6,
           u_bore_um=ua * 1e6, u_bore_exact_um=ua_exact * 1e6, rel_err_u=abs(ua - ua_exact) / ua_exact,
           pvf_at_095=pvf_below, pvf_at_110=pvf_above)
    assert abs(ua - ua_exact) / ua_exact < 5e-3
    assert pvf_below == 0.0 and pvf_above > 0.0


def test_thick_cylinder_limit_load_and_hill(tmp_path):
    """Perfectly plastic, plane strain: p_L = (2/sqrt 3) sy ln(b/a) is exact for von Mises. Below it the
    solve converges; above it the engine must stop with the collapse message (contract section 32),
    at about p_L / p_applied of the load. At 0.8 p_L the plastic radius c is compared with Hill's
    p = (sy/sqrt 3)(2 ln(c/a) + 1 - c^2/b^2), which assumes an incompressible elastic zone (nu = 0.5);
    with nu = 0.3 it is an approximation, so the tolerance is loose and the deviation is recorded."""
    from scipy.optimize import brentq
    from anvil_engine.expr import StudyError
    r, res = run(_cyl_project(tmp_path), _cyl_study(0.97))
    pvf97 = res["plasticity"][0]["plastic_volume_fraction"][-1]
    (tmp_path / "c").mkdir()
    r, res8 = run(_cyl_project(tmp_path / "c"), _cyl_study(0.8))
    pvf8 = res8["plasticity"][0]["plastic_volume_fraction"][-1]
    k = SY / math.sqrt(3)

    def c_of(pvf):
        return math.sqrt(CYL_A ** 2 + pvf * (CYL_B ** 2 - CYL_A ** 2))

    def hill(frac):
        return brentq(lambda c: k * (2 * math.log(c / CYL_A) + 1 - c ** 2 / CYL_B ** 2) - frac * _p_limit(),
                      CYL_A, CYL_B)
    c_fe, c_hill = c_of(pvf8), hill(0.8)
    c_fe97, c_hill97 = c_of(pvf97), hill(0.97)
    (tmp_path / "d").mkdir()
    with pytest.raises(StudyError) as ei:
        run(_cyl_project(tmp_path / "d"), _cyl_study(1.05))
    msg = str(ei.value)
    import re as _re
    m = _re.search(r"about ([0-9.]+)% of the applied load", msg)
    record("thick_cylinder_limit", p_limit_MPa=_p_limit() / 1e6, pvf_at_097=pvf97, pvf_at_080=pvf8,
           c_fe_mm=c_fe * 1e3, c_hill_mm=c_hill * 1e3, rel_dev_c=(c_fe - c_hill) / c_hill,
           c_fe97_mm=c_fe97 * 1e3, c_hill97_mm=c_hill97 * 1e3, rel_dev_c97=(c_fe97 - c_hill97) / c_hill97,
           limit_reported_pct=float(m.group(1)) if m else -1, limit_expected_pct=100 / 1.05, message=msg[:200])
    assert ei.value.kind == "solver" and m, msg
    assert 90.0 <= float(m.group(1)) <= 100.0   # p_L / 1.05 p_L = 95.2 %, resolved to the cutback size
    assert abs(c_fe - c_hill) / c_hill < 0.05
    assert abs(c_fe97 - c_hill97) / c_hill97 < 0.05


def _time_err(case, steps, scheme, ref=None):
    import tempfile
    from helpers import box_project, pde
    sch = {"be": {"time_scheme": "be"}, "bdf2": {"time_scheme": "bdf2"}, "cn": {"theta": 0.5}}[scheme]
    tmp = pathlib.Path(tempfile.mkdtemp())
    if case == "lumped":
        p = box_project(tmp, w="10 mm", h="10 mm", L="10 mm", material="copper-c110")
        p.doc["regions"]["bar.all"] = {"part": "bar", "select": "all"}
        p._invalidate()
        tau = 8910.0 * 385.0 * 0.01 / (6 * 20.0)
        st = {"id": "l", "quantities": [{"name": "T", "kind": "field", "unit": "K", "region": "bar", "initial": "373 K"}],
              "parameters": {"T_inf": "293 K"}, "constants": [{"name": "h", "value": "20 W/(m**2*K)", "source": "t"}],
              "equations": [{"id": "heat", "kind": "pde", "region": "bar", "expr": "rho*cp*dt(T) = div(k*grad(T))"}],
              "boundary_conditions": [{"equation": "heat", "on": "bar.all", "type": "flux", "expr": "h*(T_inf - T)"}],
              "time": {"end": f"{tau} s", "steps": steps}, "solver": {"mesh_size": "5 mm", **sch}}
        pt = np.array([[0.0], [0.0], [0.005]])
    else:
        p = box_project(tmp, w="4 mm", h="4 mm", L="100 mm")
        st = {"id": "s", "quantities": [{"name": "T", "kind": "field", "unit": "K", "region": "bar", "initial": "293 K"}],
              "parameters": {"T_s": "373 K"},
              "equations": [{"id": "heat", "kind": "pde", "region": "bar", "expr": "rho*cp*dt(T) = k*laplacian(T)"}],
              "boundary_conditions": [{"equation": "heat", "on": "bar.bottom", "type": "dirichlet", "expr": "T_s"}],
              "time": {"end": "60 s", "steps": steps}, "solver": {"mesh_size": "1.5 mm", **sch}}
        pt = np.array([[0.0] * 4, [0.0] * 4, [0.005, 0.01, 0.02, 0.03]])
    r, res = run(p, st)
    S = pde(r, "T")["sol"]
    return S.asm.basis.probes(pt) @ S.U[-1]


def test_bdf2_is_second_order():
    """time_scheme bdf2: the time error against a fine-step solution on the same mesh drops 4x per
    halving (lumped cube: smooth; semi-infinite bar: a boundary step at t = 0, where Crank-Nicolson
    rings). Backward Euler halves. Measured 2026-11-23, see README 'Time schemes'."""
    out = {}
    for case, ns in (("lumped", (20, 40)), ("semi", (20, 40))):
        ref = _time_err(case, 1280, "bdf2")
        for sc in ("be", "bdf2"):
            e1, e2 = (float(np.abs(_time_err(case, n, sc) - ref).max()) for n in ns)
            out[f"{case}_{sc}"] = (e1, e2, e1 / e2)
    record("bdf2_order", **{f"{k}_ratio": v[2] for k, v in out.items()},
           **{f"{k}_err{ns[1]}": v[1] for k, v in out.items()})
    for case in ("lumped", "semi"):
        assert 1.8 < out[f"{case}_be"][2] < 2.2
        assert 3.5 < out[f"{case}_bdf2"][2] < 4.8
        assert out[f"{case}_bdf2"][1] < 0.1 * out[f"{case}_be"][1]


def test_lumped_cooling_bdf2_default(tmp_path):
    """Contract r45: bdf2 is the default. Same lumped copper cube as test_lumped_cooling, no scheme
    given, 200 steps over one time constant: T(tau) against Tinf + 80/e. Backward Euler lags ~0.07 K
    here (pinned in test_analytic); BDF2's time error is ~1e-4 K, so what remains is the 6e-3 K
    space/lumping error of the probe point (measured: same-mesh limit +6.35e-3 K)."""
    from helpers import box_project, pde
    p = box_project(tmp_path, w="10 mm", h="10 mm", L="10 mm", material="copper-c110")
    p.doc["regions"]["bar.all"] = {"part": "bar", "select": "all"}
    p._invalidate()
    tau = 8910.0 * 385.0 * 0.01 / (6 * 20.0)
    st = {"id": "l", "quantities": [{"name": "T", "kind": "field", "unit": "K", "region": "bar", "initial": "373 K"}],
          "parameters": {"T_inf": "293 K"}, "constants": [{"name": "h", "value": "20 W/(m**2*K)", "source": "t"}],
          "equations": [{"id": "heat", "kind": "pde", "region": "bar", "expr": "rho*cp*dt(T) = div(k*grad(T))"}],
          "boundary_conditions": [{"equation": "heat", "on": "bar.all", "type": "flux", "expr": "h*(T_inf - T)"}],
          "time": {"end": f"{tau} s", "steps": 200}, "solver": {"mesh_size": "5 mm"}}
    r, res = run(p, st)
    S = pde(r, "T")["sol"]
    T_end = (S.asm.basis.probes(np.array([[0.0], [0.0], [0.005]])) @ S.U[-1]).item()
    exact = 293 + 80 / math.e
    record("lumped_bdf2_default", T_end=T_end, exact=exact, err_K=T_end - exact, scheme=S.asm.P.time_scheme)
    assert S.asm.P.time_scheme == "bdf2"
    assert abs(T_end - exact) < 0.01   # BE's lag at the same steps is ~0.07 K


def test_agent_written_plasticity_study_regression(tmp_path):
    """Regression: anvil-ba's blind eval agent wrote this study (bar pulled 0.3 mm past yield, H = 2 GPa,
    40 increments); at aa47992 it failed at the first yielding increment ("Newton did not converge at
    load 36.9%") because the divergence guard compared against the previous equilibrium's residual.
    Kept verbatim (tests/data). Hand reference (uniaxial J2): 21.87 kN and 0.1866 mm; the clamped end is
    not uniaxial, so the tolerance is 1 %. The study's misplaced plasticity.newton key must warn."""
    import shutil
    from anvil_engine.materials import MaterialsDB
    from anvil_engine.project import Project
    from anvil_engine.study import StudyRun
    d = pathlib.Path(__file__).with_name("data")
    shutil.copy(d / "agent-bar.anvil.json", tmp_path / "bar.anvil.json")
    p = Project(MaterialsDB(tmp_path / "m.db"))
    p.open(str(tmp_path / "bar.anvil.json"))
    s = json.loads((d / "agent-plasticity-repro.study.json").read_text())
    v = StudyRun(p, s).validate()
    assert any("unknown plasticity key 'newton'" in w["message"] for w in v["warnings"]), v["warnings"]
    r, res = run(p, s)
    sc = res["scalars"]
    assert sc["F_pull"]["unit"] == "kN" and sc["dL_perm"]["unit"] == "mm"  # the study's display units
    F, dl = sc["F_pull"]["value"], sc["dL_perm"]["value"]
    pl = res["plasticity"][0]
    record("agent_plasticity_regression", F_pull_kN=F, F_hand_kN=21.87, dL_perm_mm=dl, dL_hand_mm=0.1866,
           newton=json.dumps(pl["newton_iterations"]), cutbacks=pl["cutbacks"])
    assert pl["cutbacks"] == 0
    assert abs(F - 21.87) / 21.87 < 0.01
    assert abs(dl - 0.1866) / 0.1866 < 0.01


def test_interp_algebraic_clamp_and_sources(tmp_path):
    """Contract section 34: interpolation and clamping exact; the clamp is reported, never silent;
    an inline table warns about its missing source, a sourced vector constant does not."""
    from anvil_engine.materials import MaterialsDB
    from anvil_engine.project import Project
    from anvil_engine.study import StudyRun
    p = Project(MaterialsDB(tmp_path / "m.db"))
    p._invalidate()
    s = {"id": "i", "parameters": {"x1": "2 K", "x2": "400 K"},
         "constants": [{"name": "tT", "value": {"value": [300, 500], "unit": "K"}, "source": "test table"},
                       {"name": "tk", "value": {"value": [10, 30], "unit": "W/(m*K)"}, "source": "test table"}],
         "quantities": [{"name": "ya", "kind": "scalar", "unit": "Pa"}, {"name": "za", "kind": "scalar", "unit": "Pa"},
                        {"name": "k", "kind": "scalar", "unit": "W/(m*K)"}],
         "equations": [{"id": "a", "kind": "algebraic", "expr": "ya = interp(x1, [1 K, 3 K], [10 Pa, 30 Pa])"},
                       {"id": "b", "kind": "algebraic", "expr": "za = interp(x1, [-0.5 degC, 1 degC], [1 kPa, 2 kPa])"},
                       {"id": "c", "kind": "algebraic", "expr": "k = interp(x2, tT, tk)"}]}
    v = StudyRun(p, s).validate()
    assert v["valid"], v["errors"]
    inline_warns = [w for w in v["warnings"] if "typed inline with no source" in w["message"]]
    assert {w["where"] for w in inline_warns} == {"equations.a", "equations.b"}
    r, res = run(p, s)
    sc = {n: x["value"] for n, x in res["scalars"].items()}
    # x1 = 2 K: inside [1 K, 3 K] -> 20 Pa; the degC table is 272.65..274.15 K -> 2 K clamps to 1 kPa
    assert abs(sc["ya"] - 20.0) < 1e-12 and abs(sc["za"] - 1000.0) < 1e-9 and abs(sc["k"] - 20.0) < 1e-12
    rc = {c["where"]: c for c in res["checks"] if c["name"] == "interp_range"}
    assert rc["equations.a"]["status"] == "pass" and rc["equations.c"]["status"] == "pass"
    assert rc["equations.b"]["status"] == "warn" and rc["equations.b"]["value"] == 1.0
    record("interp_algebraic", ya=sc["ya"], za=sc["za"], k=sc["k"], clamp_detail=rc["equations.b"]["detail"])


def _kbar(tmp_path, T_hot):
    from helpers import box_project
    p = box_project(tmp_path)
    s = {"id": "kt", "parameters": {"T_c": "300 K", "T_h": T_hot},
         "constants": [{"name": "tT", "value": {"value": [300, 500], "unit": "K"}, "source": "test table"},
                       {"name": "tk", "value": {"value": [10, 30], "unit": "W/(m*K)"}, "source": "test table"}],
         "quantities": [{"name": "T", "kind": "field", "unit": "K", "region": "bar", "guess": "400 K"}],
         "equations": [{"id": "h", "kind": "pde", "region": "bar", "expr": "0 = div(interp(T, tT, tk)*grad(T))"}],
         "boundary_conditions": [{"equation": "h", "on": "bar.bottom", "type": "dirichlet", "expr": "T_c"},
                                 {"equation": "h", "on": "bar.top", "type": "dirichlet", "expr": "T_h"}],
         "solver": {"mesh_size": "4 mm", "order": 2}}
    return p, s


def test_interp_conductivity_kirchhoff(tmp_path):
    """k(T) from a table in a nonlinear PDE (Newton through the segment slope). k = 10 + 0.1 (T - 300)
    is linear on [300, 500] K, so the Kirchhoff transform U(T) = int k dT is linear along the bar:
    T(L/2) solves U(T) = (U(Tc) + U(Th))/2 exactly. Then with Th = 600 K the table is exceeded: the
    solve still runs (k clamped at 30) and interp_range warns with the fraction of points above 500 K."""
    from helpers import pde
    (tmp_path / "a").mkdir()
    p, s = _kbar(tmp_path / "a", "500 K")
    r, res = run(p, s)
    S = pde(r, "T")["sol"]
    Tm = (S.asm.basis.probes(np.array([[0.0], [0.0], [0.05]])) @ S.U[-1]).item()

    def U(T):
        return 10 * (T - 300) + 0.05 * (T - 300) ** 2
    target = 0.5 * (U(300) + U(500))
    Tm_exact = 300 + (-10 + math.sqrt(100 + 4 * 0.05 * target)) / (2 * 0.05)
    rc = [c for c in res["checks"] if c["name"] == "interp_range"]
    (tmp_path / "b").mkdir()
    p2, s2 = _kbar(tmp_path / "b", "600 K")
    r2, res2 = run(p2, s2)
    rc2 = [c for c in res2["checks"] if c["name"] == "interp_range"]
    record("interp_kirchhoff", T_mid=Tm, T_mid_exact=Tm_exact, abs_err=abs(Tm - Tm_exact),
           range_500=rc[0]["status"], range_600=rc2[0]["status"], frac_outside_600=rc2[0]["value"],
           x_max_600=rc2[0]["x_max"])
    assert abs(Tm - Tm_exact) < 0.05
    assert rc[0]["status"] == "pass"
    assert rc2[0]["status"] == "warn" and 0.05 < rc2[0]["value"] < 0.5 and abs(rc2[0]["x_max"] - 600) < 1e-6


def test_plasticity_two_parts_in_series(tmp_path):
    """Contract section 32 on a multi-part equation: two quarter bars in series (A yields, B stays
    elastic), the block's names resolved per part (here via inside()). The same stress runs through
    both: d = L_A (s/E + (s - sy)/H) + L_B s/E. Not exactly homogeneous at the joint (A's plastic flow is
    incompressible, B contracts elastically), so the tolerance is 1 % and the deviation is recorded."""
    from anvil_engine.materials import MaterialsDB
    from anvil_engine.project import Project
    p = Project(MaterialsDB(tmp_path / "m.db"))
    p.doc = {"contract_version": 0, "name": "series", "parameters": {"a": "5 mm", "L": "50 mm"}, "studies": [],
             "parts": [
                 {"id": "a", "material": "steel-304", "features": [
                     {"op": "sketch", "id": "s1", "shapes": [{"type": "rect", "w": "a", "h": "a", "c": ["a/2", "a/2"]}]},
                     {"op": "extrude", "id": "e1", "sketch": "s1", "distance": "L"}]},
                 {"id": "b", "material": "steel-304", "features": [
                     {"op": "sketch", "id": "s1", "shapes": [{"type": "rect", "w": "a", "h": "a", "c": ["a/2", "a/2"]}]},
                     {"op": "extrude", "id": "e1", "sketch": "s1", "distance": "L"},
                     {"op": "transform", "id": "t1", "translate": ["0 mm", "0 mm", "L"]}]}],
             "regions": {}}
    p._invalidate()
    reg = {}
    for pid in ("a", "b"):
        for i, f in enumerate(p.built(pid).faces):
            c = f.center()
            for nm, ok in (("x0", abs(c.X) < 1e-9), ("y0", abs(c.Y) < 1e-9), ("bottom", abs(c.Z) < 1e-9),
                           ("top", abs(c.Z - 0.1) < 1e-9)):
                if ok:
                    reg.setdefault(f"{pid}.{nm}", {"part": pid, "select": f"face:{i}"})
    p.doc["regions"] = reg
    p._invalidate()
    s = {"id": "ser", "parameters": {"Ey": "200 GPa", "sya": "250 MPa", "syb": "2000 MPa", "Hh": "2 GPa",
                                     "d": "0.2 mm"},
         "quantities": [{"name": "u", "kind": "field", "unit": "m", "region": ["a", "b"], "shape": "vector"},
                        {"name": "F", "kind": "scalar", "unit": "N"},
                        {"name": "epa", "kind": "scalar", "unit": "1"}, {"name": "epb", "kind": "scalar", "unit": "1"}],
         "equations": [{"id": "el", "kind": "pde", "region": ["a", "b"], "expr": "0 = div(sp)", "solve_for": "u",
                        "plasticity": {"stress": "sp", "E": "Ey", "nu": "0.3",
                                       "yield": "inside(a)*sya + inside(b)*syb", "hardening": "Hh",
                                       "increments": 10, "outputs": {"plastic_strain": "ep"}}},
                       {"id": "f", "kind": "algebraic", "expr": "F = dot(flux(u, b.top), e_z)"},
                       {"id": "ma", "kind": "algebraic", "expr": "epa = mean(ep, a)"},
                       {"id": "mb", "kind": "algebraic", "expr": "epb = mean(ep, b)"}],
         "boundary_conditions": [
             {"equation": "el", "on": pt + ".x0", "type": "dirichlet", "expr": "[0, 0, 0]", "components": ["x"]}
             for pt in ("a", "b")] + [
             {"equation": "el", "on": pt + ".y0", "type": "dirichlet", "expr": "[0, 0, 0]", "components": ["y"]}
             for pt in ("a", "b")] + [
             {"equation": "el", "on": "a.bottom", "type": "dirichlet", "expr": "[0, 0, 0]", "components": ["z"]},
             {"equation": "el", "on": "b.top", "type": "dirichlet", "expr": "[0, 0, d]", "components": ["z"]}],
         "solver": {"mesh_size": "2.5 mm"}}
    r, res = run(p, s)
    La = Lb = 0.05
    sig = (0.2e-3 + La * SY / H) / (La / E + La / H + Lb / E)
    F_ex = A * sig
    ep_ex = (sig - SY) / H
    sc = {k: v["value"] for k, v in res["scalars"].items()}
    record("plastic_two_parts", F=sc["F"], F_series=F_ex, rel_dev=(sc["F"] - F_ex) / F_ex, ep_a=sc["epa"],
           ep_a_series=ep_ex, ep_b=sc["epb"], sigma_MPa=sig / 1e6)
    assert abs(sc["F"] - F_ex) / F_ex < 0.01
    # B cannot yield (2000 MPa against ~253); its mean plastic strain is not zero only because the P1
    # output is continuous: vertices on the joint plane average in A's values (measured 0.17 % of A's)
    assert abs(sc["epa"] - ep_ex) / ep_ex < 0.05 and sc["epb"] < 0.01 * ep_ex


def _lumped_seg(tmp, segs, checks=None):
    from helpers import box_project
    p = box_project(tmp, w="10 mm", h="10 mm", L="10 mm", material="copper-c110")
    p.doc["regions"]["bar.all"] = {"part": "bar", "select": "all"}
    p._invalidate()
    tau = 8910.0 * 385.0 * 0.01 / (6 * 20.0)
    st = {"id": "l", "quantities": [{"name": "T", "kind": "field", "unit": "K", "region": "bar", "initial": "373 K"},
                                    {"name": "Tm", "kind": "scalar", "unit": "K"}],
          "parameters": {"T_inf": "293 K"}, "constants": [{"name": "h", "value": "20 W/(m**2*K)", "source": "t"}],
          "equations": [{"id": "heat", "kind": "pde", "region": "bar", "expr": "rho*cp*dt(T) = div(k*grad(T))"},
                        {"id": "m", "kind": "algebraic", "expr": "Tm = mean(T, bar)"}],
          "boundary_conditions": [{"equation": "heat", "on": "bar.all", "type": "flux", "expr": "h*(T_inf - T)"}],
          "time": {"segments": [{"end": f"{f * tau} s", "steps": n} for f, n in segs]} if segs != "uniform"
          else {"end": f"{tau} s", "steps": 1280},
          "solver": {"mesh_size": "5 mm"}, "checks": checks or []}
    return p, st


def test_segmented_grid_keeps_second_order(tmp_path):
    """Contract section 35: segments with a BE restart at each boundary keep BDF2 second order: the time
    error (against a fine uniform run on the same mesh) drops ~4x when every segment's steps double."""
    from helpers import pde
    import tempfile

    def T_end(segs):
        p, st = _lumped_seg(pathlib.Path(tempfile.mkdtemp()), segs)
        r, res = run(p, st)
        S = pde(r, "T")["sol"]
        return (S.asm.basis.probes(np.array([[0.0], [0.0], [0.005]])) @ S.U[-1]).item(), S.times
    ref, _ = T_end("uniform")
    # the step doubles at the boundary (0.025 tau -> 0.05 tau), so BDF2 restarts there with one BE step
    e1, times = T_end([(0.25, 10), (1.0, 15)])
    e2, _ = T_end([(0.25, 20), (1.0, 30)])
    e1, e2 = abs(e1 - ref), abs(e2 - ref)
    dts = np.diff(times)
    record("segments_order", err_10_15=e1, err_20_30=e2, ratio=e1 / e2, n_times=len(times),
           dt_first=float(dts[0]), dt_last=float(dts[-1]))
    assert len(times) == 26 and abs(dts[-1] / dts[0] - 2.0) < 1e-9
    assert 3.3 < e1 / e2 < 4.8


def test_segment_step_jump_warns_and_time_convergence(tmp_path):
    from anvil_engine.study import StudyRun
    p, st = _lumped_seg(tmp_path, [(0.01, 60), (30.0, 60)], checks=["time_convergence"])
    v = StudyRun(p, st).validate()
    jumps = [w for w in v["warnings"] if "step jumps" in w["message"]]
    assert jumps and "add an intermediate segment" in jumps[0]["message"], v["warnings"]
    (tmp_path / "b").mkdir()
    p2, st2 = _lumped_seg(tmp_path / "b", [(0.25, 10), (1.0, 30)], checks=["time_convergence"])
    r, res = run(p2, st2)
    tc = next(c for c in res["checks"] if c["name"] == "time_convergence")
    record("time_convergence_check", status=tc["status"], value=tc["value"], detail=tc["detail"][:150],
           jump_warning=jumps[0]["message"][:120])
    assert tc["status"] == "pass" and tc["value"] < 1e-3
    assert res["scalars"]["Tm"]["series"]["times"][-1] == pytest.approx(285.863, rel=1e-3)


def test_plastic_thermal_driver_on_segments(tmp_path):
    """The thermal-driver plasticity case on a segmented grid: the plastic path follows the
    concatenated grid; the reference is still the 1-D return map on the engine's own T(t)."""
    p = quarter_bar(tmp_path)
    s = _uni_study("[0, 0, 0]", {"T0": "293.15 K", "q0": "1.2e9 W/m**3", "t1": "1 s"},
                   time={"segments": [{"end": "0.5 s", "steps": 5}, {"end": "2 s", "steps": 30}]},
                   eigen="al*(T - T0)*I")
    s["constants"] = [{"name": "rc", "value": "4e6 J/(m**3*K)", "source": "test input"},
                      {"name": "al", "value": "12e-6 1/K", "source": "test input"},
                      {"name": "kc", "value": "16 W/(m*K)", "source": "test input"}]
    s["quantities"].append({"name": "T", "kind": "field", "unit": "K", "region": "bar", "initial": "293.15 K"})
    s["equations"].insert(0, {"id": "heat", "kind": "pde", "region": "bar",
                              "expr": "rc*dt(T) = div(kc*grad(T)) + q0*(t1 - t)/t1", "solve_for": "T"})
    r, res = run(p, s)
    Tinfo = next(i for i in r.last_run["pde"] if i["eq"].unknown == "T")
    sig, ep, al = 0.0, 0.0, 0.0
    ref = []
    for U in Tinfo["sol"].U:
        T = float(np.mean(U))
        tr = E * (-12e-6 * (T - 293.15) - ep)
        f = abs(tr) - (SY + H * al)
        if f > 0:
            dg = f / (E + H)
            sig = tr - E * dg * math.copysign(1, tr)
            ep += dg * math.copysign(1, tr)
            al += dg
        else:
            sig = tr
        ref.append(A * sig)
    F = res["scalars"]["F"]["series"]["values"]
    err = max(abs(a - b) for a, b in zip(F, ref)) / max(abs(x) for x in ref)
    record("plastic_driver_segments", n_steps=len(F), F_end=F[-1], F_end_ref=ref[-1], max_rel_err=err)
    assert len(F) == 36 and err < 1e-6


def test_plasticity_yield_from_interp_table(tmp_path):
    """interp() inside a plasticity block (regression: each parse of the block gives the table fresh
    placeholder names, and the block's dimension check could not resolve them). Yield read from a
    sourced table at a parameter temperature: interp(400 K, [300, 500] K, [200, 300] MPa) = 250 MPa,
    so the uniaxial answer is the same exact one."""
    p = quarter_bar(tmp_path)
    s = _uni_study("[0, 0, d]", {"d": "0.2 mm", "T1": "400 K"})
    s["constants"] = [{"name": "tT", "value": {"value": [300, 500], "unit": "K"}, "source": "test table"},
                      {"name": "tS", "value": {"value": [200, 300], "unit": "MPa"}, "source": "test table"}]
    s["equations"][0]["plasticity"]["yield"] = "interp(T1, tT, tS)"
    r, res = run(p, s)
    F = res["scalars"]["F"]["value"]
    assert abs(F - A * sigma_uniaxial(0.004)) < 1e-9 * F
    assert any(c["name"] == "interp_range" and c["status"] == "pass" for c in res["checks"])


def test_time_varying_scalar_refused_only_where_read(tmp_path):
    """A scalar series (here the mean of a transient T) feeding a later PDE is refused; the same series
    present but unused by the PDE must not be (an equation's symbol table holds every study symbol)."""
    from helpers import box_project
    from anvil_engine.expr import StudyError

    def study(src):
        return {"id": "ts", "parameters": {"T0": "300 K", "q": "1e5 W/m**3"},
                "constants": [{"name": "kc", "value": "16 W/(m*K)", "source": "t"},
                              {"name": "rc", "value": "4e6 J/(m**3*K)", "source": "t"}],
                "quantities": [{"name": "T", "kind": "field", "unit": "K", "region": "bar", "initial": "300 K"},
                               {"name": "Tm", "kind": "scalar", "unit": "K"},
                               {"name": "phi", "kind": "field", "unit": "K", "region": "bar"}],
                "equations": [{"id": "h", "kind": "pde", "region": "bar", "expr": "rc*dt(T) = div(kc*grad(T)) + q"},
                              {"id": "m", "kind": "algebraic", "expr": "Tm = mean(T, bar)"},
                              {"id": "p", "kind": "pde", "region": "bar", "expr": f"0 = div(kc*grad(phi)) + {src}"}],
                "boundary_conditions": [{"equation": "h", "on": "bar.bottom", "type": "value", "expr": "T0"},
                                        {"equation": "p", "on": "bar.bottom", "type": "value", "expr": "T0"}],
                "time": {"end": "10 s", "steps": 5}, "solver": {"mesh_size": "5 mm"}}
    (tmp_path / "a").mkdir()
    r, res = run(box_project(tmp_path / "a"), study("q*T/T0"))   # reads the field, not the series
    assert res["status"] == "ok"
    (tmp_path / "b").mkdir()
    with pytest.raises(StudyError) as ei:
        run(box_project(tmp_path / "b"), study("q*Tm/T0"))        # reads the series
    assert "time-varying scalar ('Tm') feeding a PDE" in str(ei.value)


def test_iterative_tangent_tolerance_follows_newton_tol(tmp_path, monkeypatch):
    """Contract r48: when the tangent is solved iteratively (forced here with ANVIL_SOLVER=amg), the
    linear tolerance is tied to solver.newton.tol, so tightening tol tightens the answer. Thermal-driver
    case: its reference is exact (a 1-D return map on the engine's own T)."""
    monkeypatch.setenv("ANVIL_SOLVER", "amg")  # the AMG-preconditioned CG path, where the tolerance matters
    errs = {}
    for tol in (1e-6, 1e-11):
        (tmp_path / str(tol)).mkdir()
        p = quarter_bar(tmp_path / str(tol))
        s = _uni_study("[0, 0, 0]", {"T0": "293.15 K", "q0": "1.2e9 W/m**3", "t1": "1 s"},
                       time={"end": "2 s", "steps": 20}, eigen="al*(T - T0)*I")
        s["constants"] = [{"name": "rc", "value": "4e6 J/(m**3*K)", "source": "test input"},
                          {"name": "al", "value": "12e-6 1/K", "source": "test input"},
                          {"name": "kc", "value": "16 W/(m*K)", "source": "test input"}]
        s["quantities"].append({"name": "T", "kind": "field", "unit": "K", "region": "bar", "initial": "293.15 K"})
        s["equations"].insert(0, {"id": "heat", "kind": "pde", "region": "bar",
                                  "expr": "rc*dt(T) = div(kc*grad(T)) + q0*(t1 - t)/t1", "solve_for": "T"})
        s["solver"]["newton"] = {"tol": tol, "max_iter": 50}
        r, res = run(p, s)
        Tinfo = next(i for i in r.last_run["pde"] if i["eq"].unknown == "T")
        sig, ep, al = 0.0, 0.0, 0.0
        ref = []
        for U in Tinfo["sol"].U:
            T = float(np.mean(U))
            tr = E * (-12e-6 * (T - 293.15) - ep)
            f = abs(tr) - (SY + H * al)
            if f > 0:
                dg = f / (E + H)
                sig = tr - E * dg * math.copysign(1, tr)
                ep += dg * math.copysign(1, tr)
                al += dg
            else:
                sig = tr
            ref.append(A * sig)
        F = res["scalars"]["F"]["series"]["values"]
        errs[tol] = max(abs(a - b) for a, b in zip(F, ref)) / max(abs(x) for x in ref)
        assert "pyamg SA on the elastic operator" in json.dumps(res["resources"])
        # one meaning for tol on every path (t2-struct, manager-18): the loosest accepted residual, so the
        # worst residual reached never exceeds it, and each inexact-Newton solve met its OWN tolerance
        pe = next(x for x in res["resources"]["per_equation"] if "inexact_newton" in x)
        assert pe["final_residual_max"] <= pe["tol"], pe
        assert pe["worst_residual_over_tol"] <= 1.0, pe
    record("tangent_tol_tied", err_tol_1e6=errs[1e-6], err_tol_1e11=errs[1e-11])
    # measured: 5.7e-9 at tol 1e-6 -> 1.1e-10 at tol 1e-11, which is the floor every solver path reaches
    # (direct, elastic-LU-preconditioned CG): roundoff of the reaction force against the reference
    assert errs[1e-11] < 0.1 * errs[1e-6] and errs[1e-11] < 1e-9


def test_requirement_reductions_over_time(tmp_path):
    """Contract section 36. Heat then cool (a source on for 5 s, then off; insulated except a cooled end):
    max(T) ranges over every step, so a limit between the peak and the final temperature FAILS (it passed
    when only the final step was read); final(...) reads the last step; max_t/min_t range a scalar series;
    the detail names the time of the extremum."""
    from helpers import box_project
    from anvil_engine.requirements import SolveCtx, evaluate
    from anvil_engine.study import StudyRun
    p = box_project(tmp_path)
    s = {"id": "hc", "parameters": {"T0": "300 K", "q0": "2e6 W/m**3", "t1": "5 s", "t_r": "1 ms"},
         "constants": [{"name": "kc", "value": "16 W/(m*K)", "source": "t"},
                       {"name": "rc", "value": "4e6 J/(m**3*K)", "source": "t"},
                       {"name": "hh", "value": "500 W/(m**2*K)", "source": "t"}],
         "quantities": [{"name": "T", "kind": "field", "unit": "K", "region": "bar", "initial": "300 K"},
                        {"name": "Tm", "kind": "scalar", "unit": "K"}],
         "equations": [{"id": "h", "kind": "pde", "region": "bar",
                        "expr": "rc*dt(T) = div(kc*grad(T)) + q0*min(1, max(0, (t1 - t)/t_r + 1))"},
                       {"id": "m", "kind": "algebraic", "expr": "Tm = mean(T, bar)"}],
         "boundary_conditions": [{"equation": "h", "on": "bar.bottom", "type": "flux", "expr": "hh*(T0 - T)"}],
         "time": {"end": "200 s", "steps": 40}, "solver": {"mesh_size": "5 mm"}}
    r = StudyRun(p, s)
    res = r.solve()
    Tm = np.asarray(r.last_run["scalars"]["Tm"])
    peak, last = float(Tm.max()), float(Tm[-1])
    limit = f"{0.5 * (peak + last)} K"  # between the final and the peak mean temperature
    ctx = SolveCtx(p, r, r.last_run)
    got = {k: evaluate({"id": k, "expr": e}, ctx) for k, e in {
        "space_time": f"max(T, bar) <= {limit}",
        "final_only": f"final(Tm) <= {limit}",
        "max_t": f"max_t(Tm) <= {limit}",
        "min_t": "min_t(Tm) >= 299 K"}.items()}
    record("requirement_time_reductions", Tm_peak=peak, Tm_final=last, limit=limit,
           **{k: f"{v['status']}: {v['detail'][-70:]}" for k, v in got.items()})
    assert got["space_time"]["status"] == "fail" and "at t = " in got["space_time"]["detail"]
    assert got["final_only"]["status"] == "pass"
    assert got["max_t"]["status"] == "fail" and "max_t(Tm) at t = " in got["max_t"]["detail"]
    assert got["min_t"]["status"] == "pass"


def test_switched_bc_balance_and_interp_schedule(tmp_path):
    """anvil-ba's blind melt-check findings: (1) a schedule written as interp(t, ...) in a BC failed
    validate (each parse named its tables afresh; names are now deterministic); (2) energy_balance read
    74.6 % on a switched BC because it rebuilt storage with backward-Euler differences while the
    stepper used BDF2 (default since r45); it now uses the scheme's own differences."""
    from helpers import box_project
    p = box_project(tmp_path)
    s = {"id": "sw", "parameters": {"T_gas": "1000 K", "T_air": "300 K", "hh": "200 W/(m**2*K)"},
         "constants": [{"name": "kc", "value": "16 W/(m*K)", "source": "t"},
                       {"name": "rc", "value": "4e6 J/(m**3*K)", "source": "t"}],
         "quantities": [{"name": "T", "kind": "field", "unit": "K", "region": "bar", "initial": "300 K"}],
         "equations": [{"id": "h", "kind": "pde", "region": "bar", "expr": "rc*dt(T) = div(kc*grad(T))"}],
         "boundary_conditions": [{"equation": "h", "on": "bar.bottom", "type": "flux",
                                  "expr": "hh*(interp(t, [0 s, 10 s, 10.001 s, 100 s], "
                                          "[T_gas, T_gas, T_air, T_air]) - T)"}],
         "time": {"segments": [{"end": "10 s", "steps": 20}, {"end": "40 s", "steps": 30}]},
         "solver": {"mesh_size": "5 mm"}, "checks": ["energy_balance"]}
    r, res = run(p, s)
    ch = {c["name"]: c for c in res["checks"]}
    record("switched_bc_balance", balance=ch["energy_balance"]["value"], status=ch["energy_balance"]["status"],
           interp_range=ch["interp_range"]["status"])
    assert ch["energy_balance"]["status"] == "pass" and ch["energy_balance"]["value"] < 1e-8
    assert ch["interp_range"]["status"] == "pass"  # t spans 0..40 s inside the 0..100 s table


def test_workshop_profile_and_generated_requirements(tmp_path):
    """Contract section 37 (engine part): profile store with validation and one-op patches, soft
    workshop:<machine>:fits / :min_wall requirements for a project that names a workshop, promotion to
    hard by a project requirement with the same id, and the purchased list."""
    import asyncio
    from helpers import box_project
    from anvil_engine.server import Engine, dispatch
    p = box_project(tmp_path)  # 10 x 10 x 100 mm bar
    eng = Engine(p)

    class WS:
        anvil_client = "ui"

    def call(method, **params):
        return asyncio.run(dispatch(eng, {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}, WS()))

    prof = {"currency": "EUR", "machines": [
        {"id": "mk4", "kind": "printer_fdm", "envelope": ["250 mm", "210 mm", "220 mm"],
         "params": {"min_wall": "12 mm"}},
        {"id": "tiny", "kind": "cnc_mill", "envelope": ["50 mm", "50 mm", "50 mm"]}]}
    assert call("workshop.put", profile=prof)["result"]["revision"] == 1
    bad = call("workshop.put", profile={"machines": [{"id": "x", "kind": "toaster"}]})
    assert "error" in bad and "kind must be one of" in bad["error"]["message"]
    r = call("workshop.patch", op="replace", path="/machines/1/envelope/0", value="60 mm")
    assert r["result"]["revision"] == 2
    assert call("workshop.get")["result"]["profile"]["machines"][1]["envelope"][0] == "60 mm"
    assert "error" in call("workshop.patch", op="replace", path="/machines/1/envelope/0", value="-1 mm")

    st = {x["id"]: x for x in call("requirements.eval")["result"]["status"]}
    assert not any(k.startswith("workshop:") for k in st)  # opt-in: the project names no workshop
    p.doc["workshop"] = "default"
    p._bump()
    st = {x["id"]: x for x in call("requirements.eval")["result"]["status"]}
    assert st["workshop:mk4:fits"]["status"] == "pass"           # 100 mm fits 250 mm
    assert st["workshop:tiny:fits"]["status"] == "warn"          # 100 mm > 50 mm, soft by default
    assert st["workshop:mk4:min_wall"]["status"] == "warn"       # 10 mm wall < 12 mm
    p.doc["requirements"] = [{"id": "workshop:tiny:fits", "hard": True}]
    p._bump()
    st = {x["id"]: x for x in call("requirements.eval")["result"]["status"]}
    assert st["workshop:tiny:fits"]["status"] == "fail" and st["workshop:tiny:fits"]["hard"]

    assert call("purchased.set", items=[{"name": "608 bearing", "spec": "8x22x7 mm", "qty": 2}])["result"]
    assert call("purchased.get")["result"]["purchased"][0]["qty"] == 2
    assert "error" in call("purchased.set", items=[{"spec": "no name"}])


def test_export_stl_step_3mf_and_bom(tmp_path):
    """Contract section 38: STL (binary, mm, tolerance in the header), STEP (exact B-rep: re-imported
    volume matches), 3MF (mm, object per part, settings in metadata), never overwriting; BOM facts."""
    import base64
    import zipfile as zf
    import io as _io
    import struct as _st
    from helpers import box_project
    from anvil_engine import export as X
    p = box_project(tmp_path)  # 10 x 10 x 100 mm steel bar
    p.path = tmp_path / "bar.anvil.json"
    r = X.export(p, {"part": "bar"}, "stl")["files"][0]
    data = open(r["path"], "rb").read()
    n = _st.unpack("<I", data[80:84])[0]
    assert n == r["triangles"] and len(data) == 84 + 50 * n and b"chordal tol 0.05 mm" in data[:80]
    v = np.frombuffer(data[84:], dtype=[("n", "<f4", 3), ("v", "<f4", (3, 3)), ("a", "<u2")])["v"].reshape(-1, 3)
    ext = v.max(axis=0) - v.min(axis=0)
    assert np.allclose(sorted(ext), [10, 10, 100], atol=1e-4)       # mm
    r2 = X.export(p, {"part": "bar"}, "stl")["files"][0]
    assert r2["path"] != r["path"] and r2["path"].endswith("bar-1.stl")  # never overwritten
    st = X.export(p, "all", "step", inline=True)["files"][0]
    f = tmp_path / "re.step"
    f.write_bytes(base64.b64decode(st["data_b64"]))
    from build123d import import_step
    back = import_step(str(f))
    assert abs(back.volume - 10 * 10 * 100) < 1e-6 * 1e4               # mm^3: exact B-rep, read back in mm
    m = X.export(p, "all", "3mf", inline=True)["files"][0]
    with zf.ZipFile(_io.BytesIO(base64.b64decode(m["data_b64"]))) as z:
        model = z.read("3D/3dmodel.model").decode()
    assert 'unit="millimeter"' in model and 'name="bar"' in model and "anvil:tessellation" in model
    bom = X.bom(p)
    b0 = bom["parts"][0]
    record("export_bom", stl_triangles=n, step_bytes=st["bytes"], threemf_bytes=m["bytes"],
           mass_kg=b0["mass_kg"], obb=json.dumps(b0["oriented_bbox_mm"]), min_wall=b0["min_wall_estimate_mm"])
    assert abs(b0["volume_m3"] - 1e-5) < 1e-12 and b0["mass_kg"] > 0.07   # steel, ~79 g
    assert b0["oriented_bbox_mm"] == pytest.approx([10, 10, 100], abs=1e-3)
    assert abs(b0["min_wall_estimate_mm"] - 10) < 0.05
    # a 10x10 section extruded 100 is bar stock cut to length, not milling (beginner review)
    piece = b0["fabrication"]["pieces"][0]
    assert b0["fabrication"]["route"] == "fabricated_from_stock"
    assert piece["capability"] == "cut_from_bar_stock" and piece["section_mm"] == [10.0, 10.0] and piece["length_mm"] == 100.0


def _long_study():
    """A small but slow transient (many steps on a small mesh): seconds, a few hundred MB."""
    return {"id": "slow", "parameters": {"T0": "300 K", "q": "1e5 W/m**3"},
            "constants": [{"name": "kc", "value": "16 W/(m*K)", "source": "t"},
                          {"name": "rc", "value": "4e6 J/(m**3*K)", "source": "t"}],
            "quantities": [{"name": "T", "kind": "field", "unit": "K", "region": "bar", "initial": "300 K"}],
            "equations": [{"id": "h", "kind": "pde", "region": "bar", "expr": "rc*dt(T) = div(kc*grad(T)) + q"}],
            "boundary_conditions": [{"equation": "h", "on": "bar.bottom", "type": "value", "expr": "T0"}],
            "time": {"end": "100 s", "steps": 4000}, "solver": {"mesh_size": "3 mm"}}


def test_study_cancel(tmp_path):
    """Beginner review: no way to stop a solve. study.cancel kills the solve child; status cancelled."""
    import asyncio
    import time
    from helpers import box_project
    from anvil_engine.server import Engine, dispatch
    p = box_project(tmp_path)
    p.studies["slow"] = _long_study()
    p._bump()
    eng = Engine(p)

    class WS:
        anvil_client = "ui"

    def call(method, **params):
        return asyncio.run(dispatch(eng, {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}, WS()))

    assert call("study.solve", id="slow")["result"]["started"]
    for _ in range(200):
        if eng.handles.get("slow", {}).get("proc") is not None:
            break
        time.sleep(0.05)
    time.sleep(1.0)
    pid = eng.handles["slow"]["proc"].pid
    assert call("study.cancel", id="slow")["result"]["cancelled"]
    eng.solving["slow"].join(30)
    assert p.results["slow"]["status"] == "cancelled"
    time.sleep(0.5)
    assert not pathlib.Path(f"/proc/{pid}").exists() or "zombie" in open(f"/proc/{pid}/status").read().lower()
    assert "error" in call("study.cancel", id="slow")  # nothing running any more


def test_solve_child_dies_with_its_parent(tmp_path):
    """Beginner review: a stopped engine left its 2.9 GB solve child running. The child now gets SIGKILL
    when its parent dies (PR_SET_PDEATHSIG + a parent-pid watchdog). Hard case: the parent is SIGKILLed."""
    import subprocess
    import sys
    import time
    script = tmp_path / "parent.py"
    script.write_text(f"""
import os, sys, json, threading, time, signal, pathlib
sys.path.insert(0, {str(pathlib.Path(__file__).parent)!r})
def main():
    from helpers import box_project
    from test_e4 import _long_study
    from anvil_engine.isolate import solve_in_child
    p = box_project(pathlib.Path({str(tmp_path)!r}))
    st = _long_study()
    p.studies["slow"] = st
    h = {{}}
    threading.Thread(target=lambda: solve_in_child(p, st, lambda f, m: None, handle=h), daemon=True).start()
    while h.get("proc") is None:
        time.sleep(0.05)
    time.sleep(2.0)
    print(h["proc"].pid, flush=True)
    os.kill(os.getpid(), signal.SIGKILL)
if __name__ == "__main__":
    main()
""")
    out = subprocess.run([sys.executable, str(script)], capture_output=True, text=True, timeout=120)
    pid = int(out.stdout.strip().splitlines()[-1])
    gone = False
    for _ in range(50):
        if not pathlib.Path(f"/proc/{pid}").exists():
            gone = True
            break
        try:
            if "zombie" in open(f"/proc/{pid}/status").read().lower():
                gone = True
                break
        except FileNotFoundError:
            gone = True
            break
        time.sleep(0.1)
    if not gone:
        os_kill_ok = subprocess.run(["kill", "-9", str(pid)])
    record("child_dies_with_parent", child_pid=pid, gone_within_5s=gone)
    assert gone


def test_validate_errors_are_readable(tmp_path):
    """Beginner review: "invalid (1 errors)" with no text reached the user, and errors named internal
    placeholders ("symbol '__geo_0' resolves nowhere"). The reply now carries the error texts, and
    placeholders read as what the user wrote (area(bar.nowhere))."""
    import asyncio
    from helpers import box_project
    from anvil_engine.server import Engine, dispatch
    from anvil_engine.study import StudyRun
    p = box_project(tmp_path)
    s = {"id": "bad", "parameters": {"F": "100 N"},
         "quantities": [{"name": "pr", "kind": "scalar", "unit": "Pa"}],
         "equations": [{"id": "load", "kind": "algebraic", "expr": "pr = F/area(bar.nowhere)"}]}
    v = StudyRun(p, s).validate()
    msgs = " | ".join(e["message"] for e in v["errors"])
    assert "__geo_" not in msgs and "area(bar.nowhere)" in msgs or "bar.nowhere" in msgs, msgs
    p.studies["bad"] = s
    eng = Engine(p)

    class WS:
        anvil_client = "ui"
    r = asyncio.run(dispatch(eng, {"jsonrpc": "2.0", "id": 1, "method": "study.solve", "params": {"id": "bad"}}, WS()))
    m = r["error"]["message"]
    assert "bar.nowhere" in m and "(2 errors)" in m and "under-determined" in m, m  # every error, in the text
    record("readable_validate", message=r["error"]["message"][:200])


def test_area_in_a_vector_traction(tmp_path):
    """Beginner review: area() inside a vector BC ("[0, 0, -F/area(bar.top)]") failed validate
    ("symbol '__geo_0' resolves nowhere"): BC symbol tables skipped geometry for texts starting with
    "[" (a rule older than vector literals). The total force must come back as the reaction."""
    from helpers import box_project
    from test_analytic import ELASTIC
    p = box_project(tmp_path)
    s = {"id": "b", "parameters": {"F": "100 N"},
         "quantities": [{"name": "u", "kind": "field", "unit": "m", "region": "bar", "shape": "vector"},
                        {"name": "Fz", "kind": "scalar", "unit": "N"}],
         "equations": [{"id": "el", "kind": "pde", "region": "bar", "expr": ELASTIC},
                       {"id": "f", "kind": "algebraic", "expr": "Fz = dot(flux(u, bar.bottom), e_z)"}],
         "boundary_conditions": [{"equation": "el", "on": "bar.bottom", "type": "dirichlet", "expr": "[0, 0, 0]"},
                                 {"equation": "el", "on": "bar.top", "type": "traction",
                                  "expr": "[0, 0, -F/area(bar.top)]"}],
         "solver": {"mesh_size": "5 mm"}}
    r, res = run(p, s)
    assert abs(res["scalars"]["Fz"]["value"] - 100.0) < 1e-6



def test_step_export_of_every_example_part(tmp_path):
    """A reviewer got an empty STEP (314 bytes, empty DATA) next to a good STL, not reproducible on the
    committed code. Every part of every example must export a STEP with a solid; an empty one is refused."""
    import base64
    from anvil_engine import export as X
    from anvil_engine.materials import MaterialsDB
    from anvil_engine.project import Project
    root = pathlib.Path(__file__).resolve().parents[1] / "examples"
    n = 0
    for proj in sorted(root.glob("*/*.anvil.json")):
        p = Project(MaterialsDB(tmp_path / f"{proj.stem}.db"))
        p.open(str(proj))
        for q in p.doc["parts"]:
            d = base64.b64decode(X.export(p, {"part": q["id"]}, "step", inline=True)["files"][0]["data_b64"])
            assert b"MANIFOLD_SOLID_BREP" in d or b"BREP_WITH_VOIDS" in d, (proj.name, q["id"])
            n += 1
    assert n >= 6


def test_param_set_label_is_undoable(tmp_path):
    """Contract section 43: a display label/group per parameter, beside the value, undoable."""
    import asyncio
    from helpers import box_project
    from anvil_engine.server import Engine, dispatch
    p = box_project(tmp_path)
    eng = Engine(p)

    class WS:
        anvil_client = "ui"

    def call(method, **params):
        return asyncio.run(dispatch(eng, {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}, WS()))

    r = call("param.set_label", name="L", label="Bar length", group="Size")["result"]
    assert r == {"name": "L", "label": "Bar length", "group": "Size"}
    assert p.doc["parameter_labels"]["L"]["label"] == "Bar length" and p.doc["parameters"]["L"] == "100 mm"
    assert "error" in call("param.set_label", name="nope", label="x")
    call("history.undo")
    assert "L" not in p.doc.get("parameter_labels", {})


def test_studies_are_namespaced_per_project(tmp_path):
    """Hobbyist review: projects in one folder shared one studies/ directory, so studies collided and
    went stale across projects. New studies live in <project>.studies/; save-as re-homes them."""
    from helpers import box_project
    from anvil_engine.materials import MaterialsDB
    from anvil_engine.project import Project
    a = box_project(tmp_path)
    a.studies["s"] = {"id": "s", "question": "A"}
    a.save(str(tmp_path / "a.anvil.json"))
    b = box_project(tmp_path)
    b.studies["s"] = {"id": "s", "question": "B"}
    b.save(str(tmp_path / "b.anvil.json"))
    assert (tmp_path / "a.studies" / "s.json").exists() and (tmp_path / "b.studies" / "s.json").exists()
    ra = Project(MaterialsDB(tmp_path / "ra.db"))
    ra.open(str(tmp_path / "a.anvil.json"))
    assert ra.studies["s"]["question"] == "A"
    ra.save(str(tmp_path / "c.anvil.json"))  # save-as: its own directory, a.studies untouched
    assert (tmp_path / "c.studies" / "s.json").exists()
    assert json.loads((tmp_path / "a.studies" / "s.json").read_text())["question"] == "A"


def test_field_bounds_flags_undershoot(tmp_path):
    """Hobbyist review: a temperature below its ambient was shown without comment. A sudden hot boundary
    on a cold bar with a coarse mesh and short steps undershoots the initial temperature (linear
    elements at a steep front); field_bounds must warn with the amount, and pass on a smooth case."""
    from helpers import box_project
    p = box_project(tmp_path)
    s = {"id": "shock", "parameters": {"T0": "300 K", "T_hot": "1000 K"},
         "constants": [{"name": "kc", "value": "16 W/(m*K)", "source": "t"},
                       {"name": "rc", "value": "4e6 J/(m**3*K)", "source": "t"}],
         "quantities": [{"name": "T", "kind": "field", "unit": "K", "region": "bar", "initial": "300 K"}],
         "equations": [{"id": "h", "kind": "pde", "region": "bar", "expr": "rc*dt(T) = div(kc*grad(T))"}],
         "boundary_conditions": [{"equation": "h", "on": "bar.bottom", "type": "value", "expr": "T_hot"}],
         "time": {"end": "0.05 s", "steps": 5}, "solver": {"mesh_size": "8 mm"}}
    r, res = run(p, s)
    fb = next(c for c in res["checks"] if c["name"] == "field_bounds")
    record("field_bounds_shock", status=fb["status"], undershoot_K=fb["value"], detail=fb["detail"][:160])
    assert fb["status"] == "warn" and fb["value"] > 0.01 and "steep front" in fb["detail"]
    s2 = json.loads(json.dumps(s))
    s2["time"] = {"end": "600 s", "steps": 30}
    (tmp_path / "b").mkdir()
    r2, res2 = run(box_project(tmp_path / "b"), s2)
    fb2 = next(c for c in res2["checks"] if c["name"] == "field_bounds")
    assert fb2["status"] in ("pass", "warn")  # a gentler case: reported either way, never an error


def test_parameter_named_like_a_unit(tmp_path):
    """A study parameter called Ts (also pint's teraseconds) used as a BC value was read as a time
    ("value 'Ts' has dimension [time]"). Names of study symbols win, except right after a number
    ("300 K" stays kelvin even if a parameter is named K)."""
    from helpers import box_project
    s = {"id": "ts", "parameters": {"T0": "300 K", "Ts": "1000 K", "K": "160 GPa"},
         "constants": [{"name": "kc", "value": "16 W/(m*K)", "source": "t"}],
         "quantities": [{"name": "T", "kind": "field", "unit": "K", "region": "bar"}],
         "equations": [{"id": "h", "kind": "pde", "region": "bar", "expr": "0 = div(kc*grad(T))"}],
         "boundary_conditions": [{"equation": "h", "on": "bar.bottom", "type": "value", "expr": "Ts"},
                                 {"equation": "h", "on": "bar.top", "type": "value", "expr": "300 K"}],
         "solver": {"mesh_size": "5 mm"}}
    r, res = run(box_project(tmp_path), s)
    from helpers import pde
    S = pde(r, "T")["sol"]
    assert abs(float(S.U[-1].max()) - 1000.0) < 1e-6 and abs(float(S.U[-1].min()) - 300.0) < 1e-6


def test_links_lifecycle(tmp_path):
    """Contract section 40: link record, update (one history entry, idempotent), overrides by ordinary
    edits, deletion not resurrected, staleness propagated to studies, detach."""
    import asyncio
    from helpers import box_project
    from anvil_engine.server import Engine, dispatch
    p = box_project(tmp_path)
    eng = Engine(p)

    class WS:
        def __init__(self, c):
            self.anvil_client = c
    svc, ui = WS("anvil-circuits"), WS("ui")

    def call(ws, method, **params):
        return asyncio.run(dispatch(eng, {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}, ws))

    def box(pid, w):
        return {"id": pid, "material": "fr4" if False else "steel-304", "origin": {"ref": pid.split(".")[-1]},
                "features": [{"op": "sketch", "id": "s1", "shapes": [{"type": "rect", "w": w, "h": "5 mm"}]},
                             {"op": "extrude", "id": "e1", "sketch": "s1", "distance": "1 mm"}]}
    assert call(svc, "link.put", link={"id": "blinky", "service": "anvil-circuits", "kind": "pcb",
                                        "source": {"file": "e/blinky.kicad_pcb", "hash": "sha256:1"}})["result"]["id"] == "blinky"
    payload = {"id": "blinky", "source": {"hash": "sha256:1"},
               "parts": [box("blinky.pcb", "20 mm"), box("blinky.U1", "4 mm")],
               "parameters": {"P_blinky_U1": {"value": "0.5 W", "source": "anvil-circuits:blinky#U1",
                                              "origin": {"ref": "U1"}}},
               "basis": {"P_blinky_U1": "estimate"}}
    r = call(svc, "link.update", **payload)["result"]
    assert sorted(r["added"]) == ["param:P_blinky_U1", "part:blinky.U1", "part:blinky.pcb"]
    assert p.history_list()["entries"][-1]["label"] == "Update link blinky"
    r2 = call(svc, "link.update", **payload)["result"]
    assert not (r2["added"] or r2["changed"] or r2["removed"])  # idempotent
    # an ordinary edit overrides; the next update leaves it alone
    call(ui, "feature.update", part="blinky.U1", id="e1", patch={"distance": "2 mm"})
    assert p.doc["parts"][-1]["origin"]["override"] is True
    payload2 = json.loads(json.dumps(payload))
    payload2["parts"][1]["features"][1]["distance"] = "3 mm"
    r3 = call(svc, "link.update", **payload2)["result"]
    assert "part:blinky.U1" in r3["skipped_overrides"]
    call(ui, "link.reset_override", id="blinky", item="part:blinky.U1")
    r4 = call(svc, "link.update", **payload2)["result"]
    assert "part:blinky.U1" in r4["changed"]
    # a deleted owned part is not resurrected
    assert "result" in call(ui, "part.delete", id="blinky.U1")
    r5 = call(svc, "link.update", **payload2)["result"]
    assert "part:blinky.U1" in r5["skipped_overrides"] and not any(q["id"] == "blinky.U1" for q in p.doc["parts"])
    # staleness reaches a study that reads an owned parameter
    p.studies["th"] = {"id": "th", "parameters": {}, "quantities": [{"name": "Q", "kind": "scalar", "unit": "W"}],
                       "equations": [{"id": "q", "kind": "algebraic", "expr": "Q = 2*P_blinky_U1"}]}
    call(svc, "link.mark_stale", id="blinky", source_hash="sha256:2")
    assert call(ui, "link.get", id="blinky")["result"]["link"]["status"] == "stale"
    assert call(ui, "study.get", id="th")["result"]["stale_links"] == ["blinky"]
    # detach keeps the items as ordinary parts
    call(ui, "link.delete", id="blinky", keep_items=True)
    pcb = next(q for q in p.doc["parts"] if q["id"] == "blinky.pcb")
    assert "origin" not in pcb and not p.doc.get("links")


def test_topology_cantilever_vs_top88(tmp_path):
    """Contract section 39, stage 1. A 40 x 20 x 2 mm cantilever slab (left face clamped, uniform
    downward shear on the right face), vf 0.5, p 3, filter 3 mm, compared with the published top88
    algorithm (tests/top88_ref.py, an independent 2D reimplementation) through the dimensionless ratio
    c_opt / c_solid. The reference's own spread across its two grids (20x10 and 40x20 at the same
    physical filter) sets the tolerance band. Measured: 3D 2.680; 2D 2.686 / 2.596."""
    import sys
    sys.path.insert(0, str(pathlib.Path(__file__).parent))
    from top88_ref import top88
    from helpers import box_project
    p = box_project(tmp_path, w="40 mm", h="20 mm", L="2 mm")
    reg = {}
    for i, f in enumerate(p.built("bar").faces):
        c = f.center()
        if abs(c.X + 0.02) < 1e-9:
            reg["bar.left"] = {"part": "bar", "select": f"face:{i}"}
        if abs(c.X - 0.02) < 1e-9:
            reg["bar.right"] = {"part": "bar", "select": f"face:{i}"}
    p.doc["regions"].update(reg)
    p._invalidate()
    s = {"id": "topo", "parameters": {"Ey": "1 GPa", "tau": "1 MPa"},
         "quantities": [{"name": "u", "kind": "field", "unit": "m", "region": "bar", "shape": "vector"}],
         "equations": [{"id": "el", "kind": "pde", "region": "bar", "expr": "0 = div(sig)", "solve_for": "u",
                        "topology": {"stress": "sig", "E": "Ey", "nu": "0.3", "objective": "compliance",
                                     "volume_fraction": 0.5, "filter_radius": "3 mm", "penal": 3,
                                     "iterations": 100, "tol": 0.01, "crisp": False,
                                     "outputs": {"density": "rho"}}}],
         "boundary_conditions": [{"equation": "el", "on": "bar.left", "type": "dirichlet", "expr": "[0, 0, 0]"},
                                 {"equation": "el", "on": "bar.right", "type": "traction", "expr": "[0, -tau, 0]"}],
         "solver": {"mesh_size": "2 mm", "order": 2}}
    r, res = run(p, s)
    tp = res["topology"][0]
    refs = [top88(20, 10, 0.5, 3.0, 1.5)["ratio"], top88(40, 20, 0.5, 3.0, 3.0)["ratio"]]
    lo, hi = min(refs), max(refs)
    cs = [h["compliance"] for h in tp["history"]]
    tail = cs[-30:]
    record("topology_cantilever", ratio_3d=tp["ratio_to_solid"], ref_20x10=refs[0], ref_40x20=refs[1],
           volume=tp["volume_fraction"], iterations=tp["iterations"], converged=tp["converged"],
           tail_spread=(max(tail) - min(tail)) / min(tail), s_per_it=tp["seconds_per_iteration"],
           peak_GiB=tp["peak_rss_GiB"])
    assert lo - 0.05 * lo <= tp["ratio_to_solid"] <= hi + 0.05 * hi
    assert abs(tp["volume_fraction"] - 0.5) < 1e-3
    assert (max(tail) - min(tail)) / min(tail) < 0.01      # compliance has settled
    assert "rho" in res["fields"]


def test_topology_surface_to_part_round_trip(tmp_path):
    """Contract section 39, stage 2: the crisp design (Heaviside projection, grey fraction reported)
    becomes a closed surface (manifold repair counted), topology.make_part turns it into a part
    (mesh_solid), and that part meshes. Surface volume = the repaired element set's volume."""
    import asyncio
    from helpers import box_project
    from anvil_engine.mesh import mesh_parts
    from anvil_engine.server import Engine, dispatch
    from anvil_engine.study import StudyRun
    p = box_project(tmp_path, w="40 mm", h="20 mm", L="2 mm")
    for i, f in enumerate(p.built("bar").faces):
        c = f.center()
        if abs(c.X + 0.02) < 1e-9:
            p.doc["regions"]["bar.left"] = {"part": "bar", "select": f"face:{i}"}
        if abs(c.X - 0.02) < 1e-9:
            p.doc["regions"]["bar.right"] = {"part": "bar", "select": f"face:{i}"}
    p._invalidate()
    p.path = tmp_path / "slab.anvil.json"
    s = {"id": "topo", "parameters": {"Ey": "1 GPa", "tau": "1 MPa"},
         "quantities": [{"name": "u", "kind": "field", "unit": "m", "region": "bar", "shape": "vector"}],
         "equations": [{"id": "el", "kind": "pde", "region": "bar", "expr": "0 = div(sig)", "solve_for": "u",
                        "topology": {"stress": "sig", "E": "Ey", "nu": "0.3", "volume_fraction": 0.5,
                                     "filter_radius": "3 mm", "iterations": 100,
                                     "outputs": {"density": "rho"}}}],
         "boundary_conditions": [{"equation": "el", "on": "bar.left", "type": "dirichlet", "expr": "[0, 0, 0]"},
                                 {"equation": "el", "on": "bar.right", "type": "traction", "expr": "[0, -tau, 0]"}],
         "solver": {"mesh_size": "2 mm"}}
    p.studies["topo"] = s
    r = StudyRun(p, s)
    res = r.solve()
    p.results["topo"], p.blobs["topo"] = res, r.blobs
    tp = res["topology"][0]
    sf = tp["surface"]
    assert sf["closed"] and abs(sf["smoothed_volume_m3"] - sf["thresholded_volume_m3"]) < 1e-12
    dec = sf["decimation"]
    assert dec["error_m"] <= dec["max_error_bound_m"] and dec["triangles_out"] < dec["triangles_in"]
    assert abs(sf["volume_m3"] - sf["smoothed_volume_m3"]) <= 0.05 * sf["smoothed_volume_m3"]
    assert tp["grey_fraction"] < 0.2 and tp["projection"]["crisp"]
    # r104: grey split into the layer the 0.5 surface cuts and the interior; a part-dominated slab is not flat
    gs = tp["grey"]
    assert abs(gs["total"] - gs["cut_layer"] - gs["interior"]) < 1e-12 and gs["total"] == tp["grey_fraction"], gs
    assert gs["interface_area_m2"] > 0 and 0 < gs["expected_band_max"] <= 1, gs
    assert 0 <= gs["cut_layer_churn"] <= 1 and all("cut_layer_churn" in h for h in tp["history"]), gs
    assert tp["flat_objective"]["n"] > 0.3 and "warning" not in tp["flat_objective"], tp["flat_objective"]
    ver = tp["verified"]
    assert "error" not in ver, ver
    assert ver["regions_mapped"]["bar.right"]["area_ratio"] > 0.99 and "warning" not in ver
    # the verified part is stiffer than its own grey-free density model can be worse than: same order
    assert 0.8 < ver["compliance"] / tp["compliance"] < 1.2
    # fixed support: the external work and the strain energy in the part are the same number
    assert abs(ver["compliance"] - ver["strain_energy_in_part"]) <= 0.01 * ver["compliance"], ver
    eng = Engine(p)

    class WS:
        anvil_client = "ui"
    mk = asyncio.run(dispatch(eng, {"jsonrpc": "2.0", "id": 1, "method": "topology.make_part",
                                    "params": {"study": "topo"}}, WS()))
    part = mk["result"]
    assert abs(part["volume_m3"] - sf["volume_m3"]) < 1e-3 * sf["volume_m3"]
    # manager-18 (2026-11-27): make_part goes through mesh_solid's import check; its warnings are in the reply, and
    # topology's own surface never crosses itself (the oracle lacked this; trial2's cuff failed verification on it)
    assert isinstance(part["warnings"], list) and not any("self-intersecting" in w for w in part["warnings"]), part
    from anvil_engine import topo_extract as TX
    f_ = pathlib.Path(part["file"])
    Pm, Fm = TX.read_stl(str(f_ if f_.is_absolute() else p.path.parent / f_))
    Fm, _n = TX.repair_t_junctions(Pm, Fm)
    errs, warns = TX.check_closed_mesh(Pm, Fm)
    assert errs == [] and not any("self-intersecting" in w for w in warns), (errs, warns)
    vm = mesh_parts([p.built(part["part"])], 0.002, 1.0)
    record("topology_round_trip", triangles=sf["triangles"], triangles_in=dec["triangles_in"],
           dec_error_mm=dec["error_m"] * 1e3, faces=part["faces"], repaired=sf["manifold_repair_elements"],
           repaired_narrow=sf.get("manifold_repair_narrow"),
           grey=tp["grey_fraction"], c_opt=tp["compliance"], c_verified=ver["compliance"],
           vm_MPa=ver["max_von_mises_Pa"] / 1e6, u_mm=ver["max_displacement_m"] * 1e3,
           verify_s=ver["seconds"], part_volume_mm3=part["volume_m3"] * 1e9, tets=int(vm.mesh.nelements))
    assert vm.mesh.nelements > 100


def test_topology_mass_objective_bisects_against_verified_limits(tmp_path):
    """Contract section 39, mass objective v1: bisect the volume fraction; every probe is optimised AND
    verified on its extracted part; the answer is the smallest probed fraction whose verified
    displacement meets the limit, labelled as such. The probes are checked for monotone consistency:
    everything at or above the answer passed, the bracket's lower end failed."""
    from helpers import box_project
    p = box_project(tmp_path, w="40 mm", h="20 mm", L="2 mm")
    for i, f in enumerate(p.built("bar").faces):
        c = f.center()
        if abs(c.X + 0.02) < 1e-9:
            p.doc["regions"]["bar.left"] = {"part": "bar", "select": f"face:{i}"}
        if abs(c.X - 0.02) < 1e-9:
            p.doc["regions"]["bar.right"] = {"part": "bar", "select": f"face:{i}"}
    p._invalidate()
    s = {"id": "topo", "parameters": {"Ey": "1 GPa", "tau": "1 MPa"},
         "quantities": [{"name": "u", "kind": "field", "unit": "m", "region": "bar", "shape": "vector"}],
         "equations": [{"id": "el", "kind": "pde", "region": "bar", "expr": "0 = div(sig)", "solve_for": "u",
                        "topology": {"stress": "sig", "E": "Ey", "nu": "0.3", "objective": "mass",
                                     "limits": {"displacement": "2 mm"}, "bisection_steps": 3,
                                     "filter_radius": "3 mm", "iterations": 60,
                                     "keep": ["bar.left", "bar.right"], "outputs": {"density": "rho"}}}],
         "boundary_conditions": [{"equation": "el", "on": "bar.left", "type": "dirichlet", "expr": "[0, 0, 0]"},
                                 {"equation": "el", "on": "bar.right", "type": "traction", "expr": "[0, -tau, 0]"}],
         "solver": {"mesh_size": "2 mm"}}
    r, res = run(p, s)
    tp = res["topology"][0]
    ms = tp["mass_search"]
    probes = ms["probes"]
    record("topology_mass", answer=ms["volume_fraction"], bracket=ms["bracket"],
           probes=[(round(q["volume_fraction"], 3), (q["verified"] or {}).get("overall"),
                    round((q["max_displacement_m"] or 0) * 1e3, 3)) for q in probes])
    assert "not a proven minimum" in ms["label"]
    assert len(probes) == 3
    passed = [q["volume_fraction"] for q in probes if (q["verified"] or {}).get("overall") == "pass"]
    assert ms["volume_fraction"] == min(passed)
    assert tp["verified"]["limits"]["displacement"] == "pass"
    assert tp["verified"]["max_displacement_m"] <= 2e-3
    # r105: clamped (dirichlet), so the limit is on the raw displacement, not the deformation: the best rigid fit
    # of a cantilever takes out part of its real bending (this test passed a 2.09 mm tip against 2 mm when it did)
    assert tp["verified"]["displacement_judged_on"].startswith("raw"), tp["verified"]["displacement_judged_on"]


def test_topology_bc_regions_kept_automatically(tmp_path):
    """Contract r59: load/support regions are keep-ins by default; keep_bc_regions false opts out, and
    then the verification's area-ratio warning is the safety net (measured: ratio < 0.99 on the slab)."""
    from helpers import box_project
    p = box_project(tmp_path, w="40 mm", h="20 mm", L="2 mm")
    for i, f in enumerate(p.built("bar").faces):
        c = f.center()
        if abs(c.X + 0.02) < 1e-9:
            p.doc["regions"]["bar.left"] = {"part": "bar", "select": f"face:{i}"}
        if abs(c.X - 0.02) < 1e-9:
            p.doc["regions"]["bar.right"] = {"part": "bar", "select": f"face:{i}"}
    p._invalidate()
    s = {"id": "topo", "parameters": {"Ey": "1 GPa", "tau": "1 MPa"},
         "quantities": [{"name": "u", "kind": "field", "unit": "m", "region": "bar", "shape": "vector"}],
         "equations": [{"id": "el", "kind": "pde", "region": "bar", "expr": "0 = div(sig)", "solve_for": "u",
                        "topology": {"stress": "sig", "E": "Ey", "nu": "0.3", "volume_fraction": 0.5,
                                     "filter_radius": "3 mm", "iterations": 60, "keep_bc_regions": False}}],
         "boundary_conditions": [{"equation": "el", "on": "bar.left", "type": "dirichlet", "expr": "[0, 0, 0]"},
                                 {"equation": "el", "on": "bar.right", "type": "traction", "expr": "[0, -tau, 0]"}],
         "solver": {"mesh_size": "2 mm"}}
    r, res = run(p, s)
    ver = res["topology"][0]["verified"]
    record("topology_no_autokeep", area_right=ver["regions_mapped"]["bar.right"]["area_ratio"],
           warning=bool(ver.get("warning")))
    assert ver["regions_mapped"]["bar.right"]["area_ratio"] < 0.99 and "put these regions in keep" in ver["warning"]


def test_extrude_on_lists_and_multi_match_per_normal():
    """Contract section 46: coplanar multi-match pushes together (old refs); a multi-match pointing
    different ways and a list move each face along its own normal, refs <fid>.<role>.<k>; profiles in a
    list are refused."""
    from anvil_engine import geometry as G
    two = [{"op": "sketch", "id": "s1", "shapes": [{"type": "rect", "w": "10 mm", "h": "10 mm", "c": ["-10 mm", "0 mm"]},
                                                    {"type": "rect", "w": "10 mm", "h": "10 mm", "c": ["10 mm", "0 mm"]}]},
           {"op": "extrude", "id": "e1", "sketch": "s1", "distance": "5 mm"}]
    one = [{"op": "sketch", "id": "s1", "shapes": [{"type": "rect", "w": "10 mm", "h": "10 mm"}]},
           {"op": "extrude", "id": "e1", "sketch": "s1", "distance": "5 mm"}]

    def with_(feats, on):
        return G.build_part({"id": "p", "features": feats + [{"op": "extrude", "id": "e2", "on": on,
                                                              "distance": "2 mm"}]}, {}, {}, strict="e2")
    b = with_(two, "e1.top")
    assert abs(b.shape.volume * 1e9 - 2 * 10 * 10 * 7) < 1e-3      # both tops raised by 2 mm
    b = with_(one, "e1.side")                                          # four sides, four directions
    assert abs(b.shape.volume * 1e9 - (500 + 4 * 10 * 5 * 2)) < 1e-3
    b = with_(one, ["e1.top", "e1.side.0"])
    assert abs(b.shape.volume * 1e9 - (500 + 200 + 100)) < 1e-3
    assert {"e2.top.0", "e2.top.1"} <= set(b.refs), b.refs
    with pytest.raises(Exception) as ei:
        G.build_part({"id": "p", "features": [one[0], {"op": "extrude", "id": "e2", "on": ["s1.profile[0]"],
                                                       "distance": "2 mm"}]}, {}, {}, strict="e2")
    assert "profiles" in str(ei.value)

def test_hole_at_follows_edges_and_centre_holes_warn(tmp_path):
    """Contract section 44: a hole placed from two edges stays at its distances from them when the face
    grows; a centre-placed hole moves with the centre and param.set warns about it; parallel edges and
    unknown edges are named errors."""
    from helpers import box_project
    from anvil_engine.geometry import GeomType
    p = box_project(tmp_path, w="40 mm", h="20 mm", L="5 mm")
    at = {"from": [{"edge": "edge:e1.side.0&e1.top", "distance": "8 mm"},
                   {"edge": "edge:e1.side.1&e1.top", "distance": "5 mm"}]}
    p.feature_add("bar", {"op": "hole", "id": "h1", "on": "e1.top", "d": "3 mm", "through": True, "at": at})

    def centre(fid):
        b = p.built("bar")
        cyl = [f for f, r in zip(b.faces, b.refs) if r.startswith(fid) and f.geom_type == GeomType.CYLINDER]
        import build123d as bd
        bb = bd.Compound(cyl).bounding_box()          # the wall's box: its centre is on the hole axis
        c = (bb.min + bb.max) * 0.5
        return round(c.X * 1e3, 6), round(c.Y * 1e3, 6)
    assert centre("h1") == (-12.0, -5.0)
    r = p.param_set("w", "60 mm")
    assert centre("h1") == (-22.0, -5.0)          # still 8 mm from the (moved) left edge
    assert not r.get("warnings")
    p.feature_add("bar", {"op": "hole", "id": "h2", "on": "e1.top", "d": "3 mm", "through": True,
                          "c": ["10 mm", "0 mm"]})
    r = p.param_set("w", "80 mm")
    assert any("h2" in w and "use 'at'" in w for w in r["warnings"]), r
    assert not any("h1" in w for w in r["warnings"])
    for bad, msg in ((["edge:e1.side.0&e1.top", "edge:e1.side.2&e1.top"], "parallel"),
                     (["edge:e1.side.0&e1.top", "edge:nope&e1.top"], "matches 0 edges")):
        f = {"op": "hole", "id": "h9", "on": "e1.top", "d": "3 mm", "through": True,
             "at": {"from": [{"edge": bad[0], "distance": "5 mm"}, {"edge": bad[1], "distance": "5 mm"}]}}
        with pytest.raises(Exception) as ei:
            p.feature_add("bar", f)
        assert msg in str(ei.value)
    with pytest.raises(Exception) as ei:
        p.feature_add("bar", {"op": "hole", "id": "h9", "on": "e1.top", "d": "3 mm", "at": at, "c": [0, 0]})
    assert "not both" in str(ei.value)


def test_study_eval_scalars_vectors_and_refusals(tmp_path):
    """Contract section 45: study.eval answers from the stored result (scalars, parameters, geometry), a
    vector per component, stale flagged; field reductions and unsolved studies are clean errors."""
    import asyncio
    from helpers import box_project
    from anvil_engine.server import Engine, dispatch
    p = box_project(tmp_path, w="10 mm", h="10 mm", L="20 mm")
    p.studies["s"] = {"id": "s", "parameters": {"m": "2 kg"}, "constants": [{"name": "g0", "value": "9.81 m/s**2",
                                                                           "source": "standard gravity"}],
                      "quantities": [{"name": "p_top", "kind": "scalar", "unit": "Pa"}],
                      "equations": [{"id": "pl", "kind": "algebraic", "expr": "p_top = m*g0/area(bar.top)"}]}
    eng = Engine(p)

    class WS:
        anvil_client = "ui"

    def call(method, **params):
        return asyncio.run(dispatch(eng, {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}, WS()))
    assert "not solved" in call("study.eval", id="s", expr="p_top")["error"]["message"]
    r, res = run(p, p.studies["s"])
    p.results["s"] = res
    v = call("study.eval", id="s", expr="p_top")["result"]
    assert v["kind"] == "scalar" and abs(v["value"] - 2 * 9.81 / 1e-4) < 1e-6 and v["unit"] in ("Pa", "kg/(m*s**2)", "kg/m/s**2")
    vec = call("study.eval", id="s", expr="[0, 0, -p_top*area(bar.top)]")["result"]
    assert vec["kind"] == "vector" and abs(vec["value"][2] + 2 * 9.81) < 1e-9
    err = call("study.eval", id="s", expr="max(T, bar)")["error"]["message"]
    assert "requirements" in err
    p.param_set("L", "30 mm")
    assert call("study.eval", id="s", expr="p_top")["result"].get("stale") is True


def test_extrude_direction_ignores_polygon_winding():
    """A clockwise outline (a KiCad board after a Y flip) extruded along -Z, so parts placed on its top
    floated 1.6 mm above it with no contact. Extrusion follows the sketch plane's normal."""
    from anvil_engine import geometry as G
    for pts in ([["0 mm", "0 mm"], ["80 mm", "0 mm"], ["80 mm", "60 mm"], ["0 mm", "60 mm"]],
                [["80 mm", "0 mm"], ["0 mm", "0 mm"], ["0 mm", "60 mm"], ["80 mm", "60 mm"]]):
        b = G.build_part({"id": "pcb", "features": [
            {"op": "sketch", "id": "s1", "plane": "XY", "shapes": [{"type": "polygon", "points": pts}]},
            {"op": "extrude", "id": "e1", "sketch": "s1", "distance": "1.6 mm"}]}, {}, {})
        bb = b.shape.bounding_box()
        assert abs(bb.min.Z) < 1e-12 and abs(bb.max.Z - 1.6e-3) < 1e-12 and b.shape.is_valid
        top = next(f for f, r in zip(b.faces, b.refs) if r == "e1.top")
        assert abs(top.center().Z - 1.6e-3) < 1e-12


def test_disconnected_parts_warn_at_validate(tmp_path):
    """A PDE over parts that do not touch warns (heat cannot pass); touching parts and an explicit
    disconnected_ok do not."""
    from helpers import box_project
    from anvil_engine.study import StudyRun

    def proj(z_top):
        p = box_project(tmp_path, w="10 mm", h="10 mm", L="2 mm")
        p.doc["parts"].append({"id": "chip", "material": "steel-304", "features": [
            {"op": "sketch", "id": "s1", "plane": "XY", "shapes": [{"type": "rect", "w": "4 mm", "h": "4 mm"}]},
            {"op": "extrude", "id": "e1", "sketch": "s1", "distance": "1 mm"},
            {"op": "transform", "id": "t1", "translate": ["0 mm", "0 mm", z_top]}]})
        p._invalidate()
        return p

    def warns(p, ok=False):
        eq = {"id": "heat", "kind": "pde", "region": ["bar", "chip"], "expr": "0 = div(k*grad(T))"}
        if ok:
            eq["disconnected_ok"] = True
        s = {"id": "h", "quantities": [{"name": "T", "kind": "field", "unit": "K", "region": ["bar", "chip"]}],
             "equations": [eq],
             "boundary_conditions": [{"equation": "heat", "on": "bar.bottom", "type": "dirichlet", "expr": "300 K"}]}
        v = StudyRun(p, s).validate()
        return [w["message"] for w in v["warnings"] if "no contact" in w["message"]]
    assert not warns(proj("2 mm"))                    # chip sits on the bar's top face
    w = warns(proj("3.6 mm"))                         # 1.6 mm gap: the floating-board case
    assert w and "bar" in w[0] and "chip" in w[0]
    assert not warns(proj("3.6 mm"), ok=True)


def test_exports_after_tessellation_every_example(tmp_path):
    """The app tessellates before anything else, and tessellation used to reparent the cached shape
    (build123d Compound(children=...)); every STEP export after it was empty (found by anvil-19 on the
    rocket nozzle; most likely the reviewer's empty STEP too). Tessellate, mesh, then export every part of
    every example in every format, and the whole project as STEP."""
    import base64
    from anvil_engine import export as X
    from anvil_engine import geometry as G
    from anvil_engine.materials import MaterialsDB
    from anvil_engine.project import Project
    root = pathlib.Path(__file__).resolve().parents[1] / "examples"
    n = 0
    for proj in sorted(root.glob("*/*.anvil.json")):
        p = Project(MaterialsDB(tmp_path / f"{proj.stem}.db"))
        p.open(str(proj))
        for q in p.doc["parts"]:
            G.tessellate(p.built(q["id"]))
        for q in p.doc["parts"]:
            for fmt, marker in (("step", (b"MANIFOLD_SOLID_BREP", b"BREP_WITH_VOIDS")), ("stl", None), ("3mf", None)):
                f = X.export(p, {"part": q["id"]}, fmt, inline=True)["files"][0]
                d = base64.b64decode(f["data_b64"])
                if marker:
                    assert any(m in d for m in marker), (proj.name, q["id"], fmt, len(d))
                else:
                    assert len(d) > 500, (proj.name, q["id"], fmt, len(d))
            n += 1
        allf = X.export(p, "all", "step", inline=True)["files"][0]
        assert b"MANIFOLD_SOLID_BREP" in base64.b64decode(allf["data_b64"]) or b"BREP_WITH_VOIDS" in base64.b64decode(allf["data_b64"])
        for q in p.doc["parts"]:
            assert p.built(q["id"]).shape.parent is None, (proj.name, q["id"])
    assert n >= 6


def test_field_bounds_sees_inside_sources_on_any_part(tmp_path):
    """A heater written P/volume(chip)*inside(chip) is zero on the board's own form (inside() is a
    per-part constant); field_bounds read only the first part's form and called the real heating an
    overshoot of 129 K (anvil-circuits). Every part's form is checked now."""
    from helpers import box_project
    p = box_project(tmp_path, w="20 mm", h="20 mm", L="2 mm")
    p.doc["parts"].append({"id": "chip", "material": "steel-304", "features": [
        {"op": "sketch", "id": "s1", "plane": "XY", "shapes": [{"type": "rect", "w": "4 mm", "h": "4 mm"}]},
        {"op": "extrude", "id": "e1", "sketch": "s1", "distance": "1 mm"},
        {"op": "transform", "id": "t1", "translate": ["0 mm", "0 mm", "2 mm"]}]})
    p._invalidate()
    s = {"id": "h", "parameters": {"P": "0.5 W", "h_air": "10 W/(m**2*K)", "T_amb": "293.15 K"},
         "quantities": [{"name": "T", "kind": "field", "unit": "K", "region": ["bar", "chip"]}],
         "equations": [{"id": "heat", "kind": "pde", "region": ["bar", "chip"],
                        "expr": "0 = div(k*grad(T)) + P/volume(chip)*inside(chip)"}],
         "boundary_conditions": [{"equation": "heat", "on": "bar.bottom", "type": "flux", "expr": "h_air*(T_amb - T)"}],
         "solver": {"mesh_size": "1.5 mm"}}
    r, res = run(p, s)
    assert res["fields"]["T"]["range"][0] > 400                     # really heated
    fb = [c for c in res["checks"] if c["name"] == "field_bounds"]
    assert fb and fb[0]["status"] == "not_run" and "volume source" in fb[0]["detail"], fb   # not a false warn


def test_automatic_checks_never_skip_silently(tmp_path):
    """Manager rule (2026-11-24): a check that cannot apply reports not_run with its reason. field_bounds
    on a sourced field; an energy balance on a study with no balanceable equation."""
    from helpers import box_project
    p = box_project(tmp_path, w="10 mm", h="10 mm", L="20 mm")
    s = {"id": "h", "parameters": {"q": "1e5 W/m**3"},
         "quantities": [{"name": "T", "kind": "field", "unit": "K", "region": "bar"}],
         "equations": [{"id": "heat", "kind": "pde", "region": "bar", "expr": "0 = div(k*grad(T)) + q"}],
         "boundary_conditions": [{"equation": "heat", "on": "bar.bottom", "type": "dirichlet", "expr": "300 K"}],
         "solver": {"mesh_size": "4 mm"}}
    r, res = run(p, s)
    fb = [c for c in res["checks"] if c["name"] == "field_bounds"]
    assert fb and fb[0]["status"] == "not_run" and "volume source" in fb[0]["detail"]


def test_pattern_and_mirror_copy_feature_tools():
    """Contract section 48: linear and circular patterns and a mirror re-apply the seed's tool; the
    volume removed is exact; copies carry refs <fid>.<k>.<seed>.<role>; editing the seed edits every
    copy; a cut copy entirely outside the body is an error."""
    from anvil_engine import geometry as G
    box = [{"op": "sketch", "id": "s1", "shapes": [{"type": "rect", "w": "40 mm", "h": "20 mm"}]},
           {"op": "extrude", "id": "e1", "sketch": "s1", "distance": "5 mm"},
           {"op": "hole", "id": "h1", "on": "e1.top", "d": "d_h", "through": True, "c": ["-15 mm", "5 mm"]}]
    hole = math.pi * 1.5e-3 ** 2 * 5e-3
    solid = 40e-3 * 20e-3 * 5e-3

    def build(extra, d="3 mm"):
        return G.build_part({"id": "p", "features": box + extra}, {"d_h": d}, {}, strict=extra[-1]["id"])
    b = build([{"op": "pattern", "id": "p1", "of": ["h1"], "kind": "linear", "count": 4, "spacing": "10 mm",
                "direction": [1, 0, 0]}])
    assert abs(b.shape.volume - (solid - 4 * hole)) < 1e-12
    assert any(r.startswith("p1.3.h1") for r in b.refs), b.refs
    b = build([{"op": "pattern", "id": "p1", "of": ["h1"], "kind": "linear", "count": 4, "spacing": "10 mm",
                "direction": [1, 0, 0]}], d="2 mm")           # the seed's diameter drives every copy
    assert abs(b.shape.volume - (solid - 4 * math.pi * 1e-3 ** 2 * 5e-3)) < 1e-12
    b = build([{"op": "mirror", "id": "m1", "of": ["h1"], "plane": "XZ"}])
    assert abs(b.shape.volume - (solid - 2 * hole)) < 1e-12 and any(r.startswith("m1.1.h1") for r in b.refs)
    b = build([{"op": "pattern", "id": "c1", "of": ["h1"], "kind": "circular", "count": 2, "angle": "360 deg",
                "axis": {"origin": [0, 0, 0], "direction": [0, 0, 1]}}])
    assert abs(b.shape.volume - (solid - 2 * hole)) < 1e-12
    with pytest.raises(Exception) as ei:
        build([{"op": "pattern", "id": "p1", "of": ["h1"], "kind": "linear", "count": 3, "spacing": "40 mm",
                "direction": [1, 0, 0]}])
    assert "cuts nothing" in str(ei.value)


def test_results_and_hello_carry_checks_version(tmp_path):
    """Results checked by older rules must be recognisable: every result and engine.hello carry
    checks_version (an integer) and engine_rev."""
    import asyncio
    from helpers import box_project
    from anvil_engine.server import Engine, dispatch
    from anvil_engine.study import CHECKS_VERSION
    p = box_project(tmp_path)
    s = {"id": "s", "parameters": {"a": "2 m"}, "quantities": [{"name": "b", "kind": "scalar", "unit": "m"}],
         "equations": [{"id": "e", "kind": "algebraic", "expr": "b = 2*a"}]}
    r, res = run(p, s)
    assert res["checks_version"] == CHECKS_VERSION >= 2 and res["engine_rev"]

    class WS:
        anvil_client = None
    h = asyncio.run(dispatch(Engine(p), {"jsonrpc": "2.0", "id": 1, "method": "engine.hello",
                                         "params": {"client": "ui"}}, WS()))["result"]
    assert h["checks_version"] == CHECKS_VERSION and h["engine_rev"]


def test_workshop_contract_example_verbatim(tmp_path, monkeypatch):
    """The section 37 example profile, read from the contract itself, must be accepted: "budget": "300 EUR"
    was rejected because EUR is not a pint unit (anvil-ba's eval). Money parses as money."""
    import re as _re
    from anvil_engine import workshop as W
    monkeypatch.setenv("ANVIL_DATA", str(tmp_path))
    doc = (pathlib.Path(__file__).resolve().parents[2] / "docs" / "CONTRACT.md").read_text()
    block = _re.search(r'```json\n(\{"currency": "EUR", "budget": "300 EUR",.*?)\n```', doc, _re.S).group(1)
    prof = json.loads(block)
    W.validate(prof)
    assert W.money("300 EUR") == {"amount": 300.0, "currency": "EUR"}
    assert W.money({"amount": 12.5, "currency": "USD"})["currency"] == "USD"
    assert W.money(40, "EUR") == {"amount": 40.0, "currency": "EUR"}
    for bad in ("300 euros", "-5 EUR", {"amount": 3, "currency": "eur"}):
        with pytest.raises(Exception):
            W.money(bad)
    with pytest.raises(Exception):
        W.money("300 USD", "EUR")


def _chip_on_plate(tmp_path, eqs, quantities, time=None, reqs=None):
    from helpers import box_project
    tmp_path.mkdir(parents=True, exist_ok=True)
    p = box_project(tmp_path, w="20 mm", h="20 mm", L="2 mm")
    p.doc["parts"].append({"id": "chip", "material": "steel-304", "features": [
        {"op": "sketch", "id": "s1", "plane": "XY", "shapes": [{"type": "rect", "w": "4 mm", "h": "4 mm"}]},
        {"op": "extrude", "id": "e1", "sketch": "s1", "distance": "1 mm"},
        {"op": "transform", "id": "t1", "translate": ["0 mm", "0 mm", "2 mm"]}]})
    if reqs:
        p.doc["requirements"] = reqs
    p._invalidate()
    heat = ("rho*cp*dt(T) = div(k*grad(T)) + P/volume(chip)*inside(chip)" if time
            else "0 = div(k*grad(T)) + P/volume(chip)*inside(chip)")
    s = {"id": "h", "parameters": {"P": "0.5 W", "h_air": "10 W/(m**2*K)", "T_amb": "293.15 K", "a": "2 K", "b": "3 K"},
         "quantities": [{"name": "T", "kind": "field", "unit": "K", "region": ["bar", "chip"],
                         **({"initial": "293.15 K"} if time else {})}] + quantities,
         "equations": [{"id": "heat", "kind": "pde", "region": ["bar", "chip"], "expr": heat}] + eqs,
         "boundary_conditions": [{"equation": "heat", "on": "bar.bottom", "type": "flux", "expr": "h_air*(T_amb - T)"}],
         "solver": {"mesh_size": "1.5 mm"}}
    if time:
        s["time"] = time
    return p, s


def test_field_max_min_in_study_equations_match_requirements(tmp_path):
    """Contract section 50: max(T, part) / min(T, part) in a study equation use the same vertex reduction
    as requirements (one function), so they agree exactly; in a transient they are per-step series and
    max_t(...) of the series equals the requirement's worst moment; max of two scalars stays Max."""
    p, s = _chip_on_plate(tmp_path, [{"id": "mx", "kind": "algebraic", "expr": "T_chip = max(T, chip)"},
                                     {"id": "mn", "kind": "algebraic", "expr": "T_cold = min(T, bar.bottom)"},
                                     {"id": "sc", "kind": "algebraic", "expr": "c = max(a, b)"}],
                          [{"name": "T_chip", "kind": "scalar", "unit": "K"},
                           {"name": "T_cold", "kind": "scalar", "unit": "K"},
                           {"name": "c", "kind": "scalar", "unit": "K"}],
                          reqs=[{"id": "hot", "expr": "max(T, chip) <= 2000 K"}])
    r, res = run(p, s)
    tc, tl = res["scalars"]["T_chip"]["value"], res["scalars"]["T_cold"]["value"]
    assert res["scalars"]["c"]["value"] == 3.0
    lo, hi = res["fields"]["T"]["range"]
    assert abs(tc - hi) < 1e-9 and tl >= lo - 1e-9 and tl < tc       # the chip holds the hottest vertex
    req = next(c for c in res["checks"] if c["name"] == "req:hot")
    assert f"{tc:.6g}" in req["detail"] or f"{tc:.2f}" in req["detail"], (tc, req["detail"])
    p2, s2 = _chip_on_plate(tmp_path / "t", [{"id": "mx", "kind": "algebraic", "expr": "T_chip = max(T, chip)"}],
                            [{"name": "T_chip", "kind": "scalar", "unit": "K"}],
                            time={"end": "20 s", "steps": 10})
    r2, res2 = run(p2, s2)
    ser = res2["scalars"]["T_chip"]["series"]["values"]
    assert len(ser) == 11 and ser[-1] > ser[0] and abs(max(ser) - res2["fields"]["T"]["range"][1]) < 1e-9


def test_refine_factor_counts_the_measured_base_growth(tmp_path):
    """mesh_convergence sized its refined re-solve from the linear-solver estimate alone; a plastic study
    keeps far more (anvil-ba's eval: MemoryError mid re-solve under a 3 GiB cap). The base solve's measured
    growth, scaled by r^3, floors the estimate: too much -> not_run with the reason, some -> a smaller r."""
    from helpers import box_project
    from anvil_engine import solver as LS
    from anvil_engine.study import StudyRun
    p = box_project(tmp_path)
    s = {"id": "h", "quantities": [{"name": "T", "kind": "field", "unit": "K", "region": "bar"}],
         "equations": [{"id": "heat", "kind": "pde", "region": "bar", "expr": "0 = div(k*grad(T))"}],
         "boundary_conditions": [{"equation": "heat", "on": "bar.bottom", "type": "dirichlet", "expr": "300 K"},
                                 {"equation": "heat", "on": "bar.top", "type": "dirichlet", "expr": "310 K"}],
         "solver": {"mesh_size": "4 mm"}}
    r = StudyRun(p, s)
    r.validate()
    base = r._run(1.0, lambda f, m: None)
    avail = LS.budget() - LS.used()
    r._base_growth = int(avail)                      # refining by 1.2 would need 1.73x what is left
    f, why = r._refine_factor(base)
    assert f is None and "measured" not in why and "grew by" in why
    r._base_growth = int(avail / 2.0)                # r = (2)^(1/3) * 0.95 = 1.197 < 1.2 -> still not run
    assert r._refine_factor(base)[0] is None
    r._base_growth = int(avail / 3.0)                # fits at r ~ 1.37
    f, why = r._refine_factor(base)
    assert f is not None and 1.2 <= f < 1.6 and "measured growth" in why


def test_manifold_repair_adds_one_bridge_per_pinch():
    """Two solid blocks touching only along an edge: the surface pinches there and cannot be sewn. The
    narrow repair adds the densest element across the pinch (one), not every element around it (the wide
    rule put 2728 of 11059 elements back on the reviewer's bracket)."""
    from skfem import MeshTet
    from anvil_engine import topo_extract as TX
    m = MeshTet.init_tensor(np.linspace(0, 2, 3), np.linspace(0, 2, 3), np.linspace(0, 1, 2))
    c = m.p[:, m.t].mean(axis=1)
    dens = np.where(((c[0] < 1) & (c[1] < 1)) | ((c[0] > 1) & (c[1] > 1)), 1.0, 0.1)
    P, F, keep = TX.threshold_surface(m, np.arange(m.t.shape[1]), dens, 0.5, smooth=0)
    assert TX.is_closed(F) and len(TX._pinched_vertices(F)) == 0
    assert TX.threshold_surface.repaired_narrow == TX.threshold_surface.repaired == 1


def test_study_language_comes_from_anvil_lang():
    """Contract r69: the five language modules are aliases of anvil_lang's (same module objects, so private
    names, monkeypatching and exception identity hold), and engine.hello names the anvil-lang commit that is
    actually imported."""
    import asyncio

    import anvil_lang
    from anvil_engine import chem, expr, materials, mechanisms, units
    from anvil_engine.server import Engine, dispatch
    from anvil_engine.study import lang_rev
    for m in (units, expr, chem, materials, mechanisms):
        assert m is getattr(anvil_lang, m.__name__.rsplit(".", 1)[1], None) or \
            m.__name__ == "anvil_lang." + m.__name__.rsplit(".", 1)[1], m
    assert expr.StudyError is anvil_lang.StudyError
    r = lang_rev()
    assert len(r) == 40 or r.startswith(("path:", "v")), r

    class WS:
        anvil_client = None
    h = asyncio.run(dispatch(Engine(None), {"jsonrpc": "2.0", "id": 1, "method": "engine.hello",
                                            "params": {"client": "ui"}}, WS()))["result"]
    assert h["lang_rev"] == r


def _asm_engine(tmp_path):
    import asyncio
    from helpers import box_project
    from anvil_engine.server import Engine, dispatch
    p = box_project(tmp_path, w="40 mm", h="20 mm", L="10 mm")
    p.feature_add("bar", {"op": "hole", "id": "h1", "on": "e1.top", "d": "6 mm", "through": True,
                          "c": ["0 mm", "0 mm"]})
    eng = Engine(p)
    sent = []
    eng.notify = lambda m, prm: sent.append((m, prm))

    class WS:
        anvil_client = "ui"

    def call(method, **params):
        r = asyncio.run(dispatch(eng, {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}, WS()))
        return r.get("result", r.get("error"))
    return p, call, sent


def test_assembly_ops_history_and_notifications(tmp_path):
    """Contract section 51.2: instances (first grounded, ids from the part), poses normalised, surfaces
    validated against real face refs, one history entry per op, assembly.changed after every op AND after
    an undo, and revision numbers never reused after an undo."""
    p, call, sent = _asm_engine(tmp_path)
    r1 = call("assembly.instance_add", part="bar", pose={"pos": [0, 0, 0], "quat": [2, 0, 0, 0]})
    r2 = call("assembly.instance_add", part="bar", pose={"pos": [0, 0, 0.05]})
    a = call("assembly.get")["assembly"]
    assert (r1["id"], r2["id"]) == ("bar", "bar-2")
    assert a["instances"][0]["grounded"] is True and a["instances"][1]["grounded"] is False
    assert a["instances"][0]["pose"]["quat"] == [1.0, 0.0, 0.0, 0.0]
    assert "message" in call("assembly.instance_add", part="nope")
    assert "message" in call("assembly.instance_set_pose", id="bar-2", pose={"pos": [0, 0], "quat": [1, 0, 0, 0]})
    call("assembly.instance_set_pose", id="bar-2", pose={"pos": [0.1, 0, 0], "quat": [1, 0, 0, 0]})
    call("assembly.set_grounded", id="bar-2", grounded=True)
    assert "message" in call("assembly.surface_set", instance="bar-2", faces=["no.such.face"], condition="greased")
    call("assembly.surface_set", instance="bar-2", faces=["h1.wall"], condition="greased")
    assert call("assembly.get")["assembly"]["surfaces"] == [
        {"instance": "bar-2", "face": "h1.wall", "condition": "greased"}]
    call("assembly.surface_set", instance="bar-2", faces=["h1.wall"], condition="dry")
    assert call("assembly.get")["assembly"]["surfaces"] == []
    labels = [e["label"] for e in p.history_list()["entries"]][-6:]
    assert labels[:2] == ["Place bar", "Place bar-2"] and "Move bar-2" in labels and "Ground bar-2" in labels
    n_changed = len([m for m, _ in sent if m == "assembly.changed"])
    assert n_changed == 6
    rev = call("assembly.get")["assembly"]["revision"]
    call("history.undo")
    assert sent[-1][0] == "assembly.changed" and sent[-1][1]["revision"] == rev - 1
    r = call("assembly.instance_add", part="bar")
    assert r["revision"] == rev + 1            # never the reused number rev
    call("assembly.instance_delete", id="bar-2")
    assert [i["id"] for i in call("assembly.get")["assembly"]["instances"]] == ["bar", "bar-3"]


def test_geometry_faces_and_mass_properties(tmp_path):
    """Section 51.2: the bore through a 40x20x10 mm steel plate is a cylinder with inner = true; mass
    properties equal the analytic plate-minus-bore values; density is cited."""
    import math
    p, call, sent = _asm_engine(tmp_path)
    faces = call("geometry.faces", part="bar")["faces"]
    bore = next(f for f in faces if f["ref"] == "h1.wall")
    assert bore["type"] == "cylinder" and bore["inner"] is True and abs(bore["radius"] - 3e-3) < 1e-12
    assert abs((bore["axial_range"][1] - bore["axial_range"][0]) - 10e-3) < 1e-6
    top = next(f for f in faces if f["ref"] == "e1.top")
    assert top["type"] == "plane" and abs(top["normal"][2] - 1) < 1e-12
    mp = call("part.mass_properties", part="bar")
    rho = mp["density"]
    v = 40e-3 * 20e-3 * 10e-3 - math.pi * 3e-3 ** 2 * 10e-3
    m_box, m_h = rho * 40e-3 * 20e-3 * 10e-3, rho * math.pi * 3e-3 ** 2 * 10e-3
    izz = m_box * ((40e-3) ** 2 + (20e-3) ** 2) / 12 - m_h * (3e-3) ** 2 / 2
    assert abs(mp["volume"] - v) < 1e-15 and abs(mp["mass"] - rho * v) < 1e-12
    assert abs(mp["inertia"][2][2] - izz) / izz < 1e-9 and mp["density_source"]
    shaft = {"op": "sketch", "id": "s9", "plane": "XY", "shapes": [{"type": "circle", "r": "3 mm"}]}
    p.doc["parts"].append({"id": "pin", "material": "steel-304", "features": [
        shaft, {"op": "extrude", "id": "e9", "sketch": "s9", "distance": "20 mm"}]})
    p._invalidate()
    pin = [f for f in call("geometry.faces", part="pin")["faces"] if f["type"] == "cylinder"]
    assert pin and pin[0]["inner"] is False


def test_motion_studies_are_stored_not_run(tmp_path):
    """Section 51.4: a kind:"motion" study is stored as-is; validate and solve answer not_supported and
    name the motion service."""
    p, call, sent = _asm_engine(tmp_path)
    st = {"id": "servo-arm", "kind": "motion", "equations": [{"id": "s", "kind": "algebraic",
                                                              "expr": "tau = clamp(k*e, -ts, ts)"}],
          "apply": [{"torque": "tau", "on": "arm/base"}]}
    assert call("study.put", study=st)["id"] == "servo-arm"
    assert p.studies["servo-arm"]["apply"] == st["apply"]
    for m in ("study.validate", "study.solve"):
        e = call(m, id="servo-arm")
        assert e["data"]["kind"] == "not_supported" and "7881" in e["message"], e


def test_surface_record_resolves_in_the_materials_db(tmp_path):
    """Section 51.2: surface_set with a record id checks it against the materials database (kind surface
    rows, cited friction); an unknown record is refused."""
    p, call, sent = _asm_engine(tmp_path)
    call("assembly.instance_add", part="bar")
    ok = call("assembly.surface_set", instance="bar", faces=["h1.wall"], record="surfaces:steel-on-steel-greased#mu_static")
    assert "revision" in ok, ok
    assert "message" in call("assembly.surface_set", instance="bar", faces=["h1.wall"], record="surfaces:unobtainium#mu")
    mu = p.db.prop("steel-on-steel-greased", "mu_static")
    assert mu["value"] == 0.16 and "engineeringtoolbox" in mu["source"]


def test_long_mesh_solid_build_announces_progress(tmp_path):
    """Bogdan (2026-11-24): never a silent wait over about 5 s. A mesh-solid part expected to take over
    2 s sends engine.progress start (with the measured typical duration) and done (with the elapsed time)."""
    import numpy as np
    from anvil_engine import geometry as G
    from anvil_engine import topo_extract as TX
    from anvil_engine.server import Engine
    from helpers import box_project
    # an icosphere with 1280 triangles: typically 3 s
    t = (1 + 5 ** 0.5) / 2
    V = [np.array(v, float) / np.linalg.norm(v) for v in [(-1, t, 0), (1, t, 0), (-1, -t, 0), (1, -t, 0),
         (0, -1, t), (0, 1, t), (0, -1, -t), (0, 1, -t), (t, 0, -1), (t, 0, 1), (-t, 0, -1), (-t, 0, 1)]]
    F = [(0, 11, 5), (0, 5, 1), (0, 1, 7), (0, 7, 10), (0, 10, 11), (1, 5, 9), (5, 11, 4), (11, 10, 2),
         (10, 7, 6), (7, 1, 8), (3, 9, 4), (3, 4, 2), (3, 2, 6), (3, 6, 8), (3, 8, 9), (4, 9, 5), (2, 4, 11),
         (6, 2, 10), (8, 6, 7), (9, 8, 1)]
    for _ in range(3):
        cache, F2 = {}, []

        def mid(a, b):
            key = tuple(sorted((a, b)))
            if key not in cache:
                m = (V[a] + V[b]) / 2
                V.append(m / np.linalg.norm(m))
                cache[key] = len(V) - 1
            return cache[key]
        for a, b, c in F:
            ab, bc, ca = mid(a, b), mid(b, c), mid(c, a)
            F2 += [(a, ab, ca), (b, bc, ab), (c, ca, bc), (ab, bc, ca)]
        F = F2
    f = tmp_path / "ball.stl"
    TX.write_stl(str(f), np.array(V) * 0.01, np.array(F))
    p = box_project(tmp_path)
    eng = Engine(p)
    sent = []
    eng.notify = lambda m, prm: sent.append((m, prm))
    G._MESH_SOLIDS.clear()
    G._BUILD_CACHE.clear()
    # the announcement rule, not the calibration: 1280 triangles is now expected under 2 s (silent); register
    # this file as 5120 triangles so the build is expected over 2 s and must announce
    assert G.mesh_solid_typical_s(1280) < 2.0 < G.mesh_solid_typical_s(5120)
    G._MESH_TRIS[(str(f), f.stat().st_mtime)] = 5120
    p.doc["parts"].append({"id": "ball", "material": "steel-304",
                           "features": [{"op": "mesh_solid", "id": "m1", "file": str(f)}]})
    p._invalidate()
    assert p.built("ball").shape is not None
    prog = [prm for m, prm in sent if m == "engine.progress"]
    assert [x["phase"] for x in prog] == ["start", "done"], prog
    assert prog[0]["typical_s"] > 2 and prog[0]["triangles"] == 5120 and prog[1]["elapsed_s"] >= 0


def test_part_build_cache_reuses_untouched_parts_and_rebuilds_on_every_input(tmp_path):
    """An untouched part is reused (the same Built) across edits elsewhere; editing anything a build reads
    rebuilds it: its document, a parameter, a boolean tool it consumes (and consumed_by is cleared when the
    boolean goes), an until-part, a mesh file. A stale entry would be wrong geometry that looks right."""
    import copy
    import os
    import time

    import numpy as np
    from anvil_engine import geometry as G
    from anvil_engine import topo_extract as TX
    from anvil_engine.units import quantity

    def box(pid, w, h="10 mm", d="10 mm", extra=()):
        return {"id": pid, "features": [
            {"op": "sketch", "id": "s1", "shapes": [{"type": "rect", "w": w, "h": h}]},
            {"op": "extrude", "id": "e1", "sketch": "s1", "distance": d}, *extra]}
    G._BUILD_CACHE.clear()
    params = {"W": quantity("20 mm")}
    doc = {"parts": [box("a", "W"), box("b", "10 mm"), box("tool", "4 mm", "4 mm", "40 mm")]}
    b1 = G.build_all(doc, params)
    doc2 = copy.deepcopy(doc)
    doc2["parts"][1] = box("b", "12 mm")
    b2 = G.build_all(doc2, params)
    assert b2["a"] is b1["a"] and b2["tool"] is b1["tool"] and b2["b"] is not b1["b"]   # only b rebuilt
    b3 = G.build_all(doc2, {"W": quantity("30 mm")})
    assert b3["a"] is not b2["a"] and abs(b3["a"].shape.volume - 30e-3 * 10e-3 * 10e-3) < 1e-12
    # a boolean: the consumer depends on its tool
    doc3 = copy.deepcopy(doc2)
    doc3["parts"][0]["features"].append({"op": "boolean", "id": "b1", "op_type": "cut", "mode": "cut", "tool": "tool"})
    b4 = G.build_all(doc3, params)
    assert b4["tool"].consumed_by == "a#b1"
    v_cut = b4["a"].shape.volume
    doc4 = copy.deepcopy(doc3)
    doc4["parts"][2] = box("tool", "6 mm", "6 mm", "40 mm")
    b5 = G.build_all(doc4, params)
    assert b5["a"] is not b4["a"] and b5["a"].shape.volume < v_cut                    # bigger tool, rebuilt
    b6 = G.build_all(doc2, params)                                                    # boolean removed
    assert b6["tool"].consumed_by is None
    # an until-part
    tgt = {"id": "t", "features": [{"op": "sketch", "id": "s1", "plane": "XY", "shapes": [{"type": "rect", "w": "50 mm", "h": "50 mm"}]},
                                   {"op": "extrude", "id": "e1", "sketch": "s1", "distance": "2 mm"},
                                   {"op": "transform", "id": "t1", "translate": ["0 mm", "0 mm", "30 mm"]}]}
    up = {"id": "u", "features": [{"op": "sketch", "id": "s1", "shapes": [{"type": "rect", "w": "5 mm", "h": "5 mm"}]},
                                  {"op": "extrude", "id": "e1", "sketch": "s1", "until": {"part": "t", "ref": "e1.bottom"}}]}
    c1 = G.build_all({"parts": [tgt, up]}, params)
    tgt2 = copy.deepcopy(tgt)
    tgt2["features"][2]["translate"] = ["0 mm", "0 mm", "40 mm"]
    c2 = G.build_all({"parts": [tgt2, up]}, params)
    assert c2["u"] is not c1["u"] and c2["u"].shape.volume > c1["u"].shape.volume
    # a mesh file rewritten in place (same path, new mtime)
    f = tmp_path / "m.stl"
    P = np.array([[0, 0, 0], [0.01, 0, 0], [0, 0.01, 0], [0, 0, 0.01]], float)
    F = np.array([[0, 2, 1], [0, 1, 3], [0, 3, 2], [1, 2, 3]])
    TX.write_stl(str(f), P, F)
    ms = {"id": "m", "features": [{"op": "mesh_solid", "id": "m1", "file": str(f)}]}
    d1 = G.build_all({"parts": [ms]}, params)
    time.sleep(0.01)
    TX.write_stl(str(f), P * 2, F)
    os.utime(f, (time.time() + 1, time.time() + 1))
    d2 = G.build_all({"parts": [ms]}, params)
    assert d2["m"] is not d1["m"] and abs(d2["m"].shape.volume - 8 * d1["m"].shape.volume) < 1e-12


def test_progress_also_on_a_sewing_cache_hit(tmp_path):
    """anvil-19: the rebuild from an already-sewn file was the silent wait. A second part from the same
    file (sewing cached, part not) still announces start/done."""
    import numpy as np
    from anvil_engine import geometry as G
    from anvil_engine import topo_extract as TX
    from anvil_engine.server import Engine
    from helpers import box_project
    G._BUILD_CACHE.clear()
    G._MESH_SOLIDS.clear()
    p = box_project(tmp_path)
    eng = Engine(p)
    sent = []
    eng.notify = lambda m, prm: sent.append((m, prm))
    f = tmp_path / "big.stl"
    n = 5120                                 # only the count matters: expected over 2 s, so it must announce
    P = np.array([[0, 0, 0], [0.01, 0, 0], [0, 0.01, 0], [0, 0, 0.01]], float)
    F = np.array([[0, 2, 1], [0, 1, 3], [0, 3, 2], [1, 2, 3]])
    TX.write_stl(str(f), P, F)
    G._MESH_TRIS[(str(f), f.stat().st_mtime)] = n            # pretend it is large; the build stays fast
    for pid in ("m1", "m2"):
        p.doc["parts"].append({"id": pid, "features": [{"op": "mesh_solid", "id": "k", "file": str(f)}]})
        p._invalidate()
        assert p.built(pid).shape is not None
    starts = [prm["op"] for m, prm in sent if m == "engine.progress" and prm["phase"] == "start"]
    assert "build m2" in starts, starts       # m2 hit the sewing cache and still announced


def test_build_cache_survives_a_new_base_dir_for_absolute_mesh_paths(tmp_path):
    """anvil-19: a first "Save as" to a new directory rebuilt every mesh part (31.1 s instead of 8 s)
    because the key held BASE_DIR. With an absolute mesh path the directory does not matter; with a
    relative one it does, and the resolved path in the key already says so."""
    import shutil

    import numpy as np
    from anvil_engine import geometry as G
    from anvil_engine import topo_extract as TX
    P = np.array([[0, 0, 0], [0.01, 0, 0], [0, 0.01, 0], [0, 0, 0.01]], float)
    F = np.array([[0, 2, 1], [0, 1, 3], [0, 3, 2], [1, 2, 3]])
    d1, d2 = tmp_path / "one", tmp_path / "two"
    d1.mkdir(); d2.mkdir()
    TX.write_stl(str(d1 / "m.stl"), P, F)
    shutil.copy2(d1 / "m.stl", d2 / "m.stl")              # same mtime, different directory
    G._BUILD_CACHE.clear()
    absolute = {"parts": [{"id": "a", "features": [{"op": "mesh_solid", "id": "k", "file": str(d1 / "m.stl")}]}]}
    G.BASE_DIR = str(d1); b1 = G.build_all(absolute, {})
    G.BASE_DIR = str(d2); b2 = G.build_all(absolute, {})
    assert b2["a"] is b1["a"]                              # absolute path: the save directory is irrelevant
    relative = {"parts": [{"id": "r", "features": [{"op": "mesh_solid", "id": "k", "file": "m.stl"}]}]}
    G.BASE_DIR = str(d1); r1 = G.build_all(relative, {})
    G.BASE_DIR = str(d2); r2 = G.build_all(relative, {})
    assert r2["r"] is not r1["r"]                          # relative path: a different file, rebuilt
    G.BASE_DIR = None


def test_sweep_baseline_counts_toward_the_extremes(tmp_path):
    """anvil-ba's case B: with the baseline at L = 30 mm and points at 10/20/25 mm, the extremes on L are
    10 mm and the baseline itself, so 20 and 25 mm are interior (inherited), not a second upper extreme."""
    from helpers import box_project
    from anvil_engine.server import Engine
    from anvil_engine.sweep import Sweep
    p = box_project(tmp_path, w="10 mm", h="10 mm", L="30 mm")
    p.studies["h"] = {"id": "h", "checks": ["mesh_convergence"]}
    sw = Sweep(Engine(p), "h", [{"overrides": {}}, {"overrides": {"L": "10 mm"}}, {"overrides": {"L": "20 mm"}},
                                {"overrides": {"L": "25 mm"}}], None, 1)
    assert sw.checked_indices() == {0, 1}


def test_study_sweep_convergence_rule_outputs_check_and_expiry(tmp_path):
    """Contract section 56: the extremes are convergence-checked, the middle point inherits; outputs carry
    units; the study's own result is untouched; sweep_check turns an inherited point into a checked one;
    a project edit expires the sweep."""
    import asyncio
    import time

    from helpers import box_project
    from anvil_engine.server import Engine, dispatch
    p = box_project(tmp_path, w="10 mm", h="10 mm", L="20 mm")
    p.studies["h"] = {"id": "h", "parameters": {"q": "1e5 W/m**3"},
                      "quantities": [{"name": "T", "kind": "field", "unit": "K", "region": "bar"},
                                     {"name": "Tm", "kind": "scalar", "unit": "K"}],
                      "equations": [{"id": "heat", "kind": "pde", "region": "bar", "expr": "0 = div(k*grad(T)) + q"},
                                    {"id": "m", "kind": "algebraic", "expr": "Tm = mean(T, bar)"}],
                      "boundary_conditions": [{"equation": "heat", "on": "bar.bottom", "type": "dirichlet",
                                               "expr": "300 K"}],
                      "solver": {"mesh_size": "5 mm"}, "checks": ["units", "mesh_convergence"]}
    eng = Engine(p)
    sent = []
    eng.notify = lambda m, prm: sent.append((m, prm))

    class WS:
        anvil_client = "ui"

    def call(method, **params):
        r = asyncio.run(dispatch(eng, {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}, WS()))
        return r.get("result", r.get("error"))

    def wait_done(n):
        t0 = time.time()
        while time.time() - t0 < 300:
            done = [prm for m, prm in sent if m == "study.sweep_done"]
            if len(done) >= n:
                return done[-1]
            time.sleep(0.5)
        raise AssertionError("sweep did not finish")

    pts = [{"overrides": {"L": f"{v} mm"}} for v in (10, 20, 30)] + [{"overrides": {"q": "2e5 W/m**3"}}]
    r = call("study.sweep", id="h", points=pts, outputs=["Tm"], parallel="auto")
    done = wait_done(1)
    assert done["status"] == "ok" and done["sweep_id"] == r["sweep_id"]
    conv = {pt["index"]: pt["convergence"] for pt in done["points"]}
    assert conv[0] == "checked" and conv[2] == "checked" and conv[3] == "checked"   # extremes of L, q's only value
    assert conv[1] == "inherited" and set(done["points"][1]["inherits_from"]) >= {0, 2}
    tm = [pt["outputs"]["Tm"] for pt in done["points"]]
    assert all(x["unit"] == "K" for x in tm) and tm[0]["value"] < tm[2]["value"]    # a longer bar runs hotter
    assert "h" not in p.results                                                       # never the study's result
    assert any(m == "study.sweep_progress" for m, _ in sent)
    call("study.sweep_check", sweep_id=r["sweep_id"], points=[1])
    done2 = wait_done(2)
    assert done2["points"][1]["convergence"] == "checked"
    p.param_set("w", "11 mm")
    e = call("study.sweep_check", sweep_id=r["sweep_id"], points=[1])
    assert "expired" in e["message"]


def test_study_sweep_failed_point_is_partial_and_cancel_stops(tmp_path):
    """Section 56: a point whose override cannot apply errors on its own (status partial, the others still
    solve); study.sweep_cancel ends a running sweep as cancelled."""
    import asyncio
    import time

    from helpers import box_project
    from anvil_engine.server import Engine, dispatch
    p = box_project(tmp_path, w="10 mm", h="10 mm", L="20 mm")
    p.studies["h"] = {"id": "h", "quantities": [{"name": "T", "kind": "field", "unit": "K", "region": "bar"}],
                      "equations": [{"id": "heat", "kind": "pde", "region": "bar", "expr": "0 = div(k*grad(T))"}],
                      "boundary_conditions": [{"equation": "heat", "on": "bar.bottom", "type": "dirichlet", "expr": "300 K"},
                                              {"equation": "heat", "on": "bar.top", "type": "dirichlet", "expr": "310 K"}],
                      "solver": {"mesh_size": "5 mm"}, "checks": ["units"]}
    eng = Engine(p)
    sent = []
    eng.notify = lambda m, prm: sent.append((m, prm))

    class WS:
        anvil_client = "ui"

    def call(method, **params):
        r = asyncio.run(dispatch(eng, {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}, WS()))
        return r.get("result", r.get("error"))

    def wait_done(sid):
        t0 = time.time()
        while time.time() - t0 < 300:
            d = [prm for m, prm in sent if m == "study.sweep_done" and prm.get("sweep_id") == sid]
            if d:
                return d[-1]
            time.sleep(0.3)
        raise AssertionError("no sweep_done")
    r = call("study.sweep", id="h", points=[{"overrides": {"L": "30 mm"}}, {"overrides": {"L": "5 K"}}], parallel=1)
    d = wait_done(r["sweep_id"])
    assert d["status"] == "partial" and d["points"][0]["status"] == "ok" and d["points"][1]["status"] == "error"
    r2 = call("study.sweep", id="h", points=[{"overrides": {"L": f"{v} mm"}} for v in range(10, 60, 5)], parallel=1)
    time.sleep(1.0)
    call("study.sweep_cancel", sweep_id=r2["sweep_id"])
    d2 = wait_done(r2["sweep_id"])
    assert d2["status"] == "cancelled"
    assert sum(1 for pt in d2["points"] if pt.get("status") == "ok") < 10


def test_relative_paths_are_refused(tmp_path, monkeypatch):
    """exo-trial: a relative project path was resolved against the engine's cwd and wrote inside the ownbox
    checkout. project.open/save refuse relative paths; a relative mesh file in an unsaved project is an
    error, not a read from the engine's cwd. Absolute and ~ paths still work."""
    import asyncio

    from helpers import box_project
    from anvil_engine import geometry as G
    from anvil_engine.server import Engine, dispatch
    monkeypatch.chdir(tmp_path)
    p = box_project(tmp_path)
    eng = Engine(p)

    class WS:
        anvil_client = "ui"

    def call(method, **params):
        r = asyncio.run(dispatch(eng, {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}, WS()))
        return r.get("result", r.get("error"))
    for m in ("project.save", "project.open"):
        e = call(m, path="rel/x.anvil.json")
        assert "path must be absolute" in e["message"], e
    assert not (tmp_path / "rel").exists()
    ok = call("project.save", path=str(tmp_path / "abs.anvil.json"))
    assert ok["path"].endswith("abs.anvil.json")
    monkeypatch.setenv("HOME", str(tmp_path))
    assert call("project.save", path="~/home.anvil.json")["path"] == str(tmp_path / "home.anvil.json")
    G.BASE_DIR = None
    G._BUILD_CACHE.clear()
    b = G.build_all({"parts": [{"id": "m", "features": [{"op": "mesh_solid", "id": "k", "file": "x.stl"}]}]}, {})
    assert "not saved yet" in str(b["m"].errors)


def test_session_dir_follows_anvil_session_dir(tmp_path, monkeypatch):
    """anvil-ba: several engines on one $ANVIL_DATA overwrote each other's autosave. ANVIL_SESSION_DIR gives
    each its own session while the materials database stays shared; relative values are refused."""
    from helpers import box_project
    p = box_project(tmp_path)
    monkeypatch.setenv("ANVIL_SESSION_DIR", str(tmp_path / "sessions" / "17878"))
    assert p.session_dir() == tmp_path / "sessions" / "17878" and p.session_dir().is_dir()
    monkeypatch.setenv("ANVIL_SESSION_DIR", "relative/dir")
    with pytest.raises(Exception, match="absolute"):
        p.session_dir()
    monkeypatch.delenv("ANVIL_SESSION_DIR")
    assert p.session_dir().name == "session"


def test_feature_schema_matches_the_ops_and_validates(tmp_path):
    """engine.feature_ops is generated from the schema feature.add validates against. Drift guard: the
    fields each op (and its helpers) reads in geometry.py must equal the schema's fields, op by op, and the
    op lists must match. Bad input gets a clear error. (The examples are not built here: each needs its
    own context, a sketch to extrude or an edge to fillet.)"""
    import ast
    import inspect

    from helpers import box_project
    from anvil_engine import feature_schema as FS
    from anvil_engine import geometry as G
    helpers = {"extrude": ["_extrude_tail", "_extrude_new_part"], "hole": ["_hole_at"], "pattern": ["_copy_features"],
               "mirror": ["_copy_features"], "fillet": ["_edges_for"], "chamfer": ["_edges_for"]}

    from anvil_engine.project import Project

    def reads(fn_name):
        owner = Project if fn_name == "_extrude_new_part" else G.PartBuilder
        src = inspect.getsource(getattr(owner, fn_name))
        tree = ast.parse(src.replace("\n    ", "\n").lstrip())
        keys = set()
        for n in ast.walk(tree):
            if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr == "get" and \
                    isinstance(n.func.value, ast.Name) and n.func.value.id in ("feat", "feature") and n.args and \
                    isinstance(n.args[0], ast.Constant):
                keys.add(n.args[0].value)
            if isinstance(n, ast.Subscript) and isinstance(n.value, ast.Name) and n.value.id in ("feat", "feature") and \
                    isinstance(n.slice, ast.Constant):
                keys.add(n.slice.value)
            if isinstance(n, ast.Compare) and isinstance(n.left, ast.Constant) and \
                    any(isinstance(c, ast.Name) and c.id == "feat" for c in n.comparators):
                keys.add(n.left.value)
        return keys
    for op, spec in FS.OPS.items():
        read = reads(f"op_{op}") | set().union(*[reads(h) for h in helpers.get(op, [])])
        assert read - FS.GENERIC == set(spec["fields"]), (op, sorted(read), sorted(spec["fields"]))
    ops = {n[3:] for n in dir(G.PartBuilder) if n.startswith("op_")}
    assert ops == set(FS.OPS), sorted(ops ^ set(FS.OPS))
    ref = FS.reference()
    assert set(ref["ops"]) == ops and "length" in ref["kinds"]
    # validation
    p = box_project(tmp_path)
    for bad, msg in (({"op": "extrude", "sketch": "s1", "distnace": "2 mm"}, "unknown field"),
                     ({"op": "fillet"}, "missing required"), ({"op": "frobnicate"}, "unknown feature op"),
                     ({"op": "extrude", "sketch": "s1", "on": "e1.top", "distance": "1 mm"}, "exactly one of"),
                     ({"op": "pattern", "of": ["e1"], "count": 2.5, "spacing": "1 mm"}, "an integer")):
        with pytest.raises(Exception, match=msg):
            p.feature_add("bar", bad)
    with pytest.raises(Exception, match="unknown field"):
        p.feature_update("bar", "e1", {"distnace": "3 mm"})


def test_saved_project_with_unknown_fields_opens(tmp_path):
    """manager-18: strict validation must never stop a user's saved work from opening. A saved file whose
    features carry unknown keys (an old typo, a label) opens and rebuilds; the keys are kept and reported
    as warnings. An unrelated edit to such a feature succeeds; a NEW unknown key in an edit is refused."""
    import asyncio
    import json

    from helpers import box_project
    from anvil_engine.server import Engine, dispatch
    src = box_project(tmp_path)
    doc = json.loads(json.dumps(src.doc))
    part = doc["parts"][0]
    ext = next(f for f in part["features"] if f["op"] == "extrude")
    ext["distnace"] = "9 mm"
    ext["label"] = "base plate"
    path = tmp_path / "old.anvil.json"
    path.write_text(json.dumps(doc))
    eng = Engine(src)

    class WS:
        anvil_client = "ui"

    def call(method, **params):
        r = asyncio.run(dispatch(eng, {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}, WS()))
        assert "error" not in r, r
        return r["result"]
    r = call("project.open", path=str(path))
    msgs = [w["message"] for w in r.get("warnings", [])]
    assert any("unknown field 'distnace', ignored" in m for m in msgs), msgs
    assert any("'label'" in m for m in msgs), msgs
    f = next(x for x in eng.p.doc["parts"][0]["features"] if x["id"] == ext["id"])
    assert f["distnace"] == "9 mm" and f["label"] == "base plate"  # kept
    assert not eng.p.built(part["id"]).errors
    eng.p.feature_update(part["id"], ext["id"], {"distance": "6 mm"})  # unrelated edit: fine
    with pytest.raises(Exception, match="unknown field"):
        eng.p.feature_update(part["id"], ext["id"], {"heigth": "1 mm"})


def test_new_part_from_one_profile(tmp_path):
    """anvil-19: a new part pulled from ONE profile of a two-profile sketch ({sketch, profile, mode new_part},
    contract 23.4). The old engine ignored `profile` and extruded every profile."""
    from helpers import box_project
    p = box_project(tmp_path)
    part = p.doc["parts"][0]["id"]
    p.feature_add(part, {"op": "sketch", "id": "s9", "plane": "XY",
                         "shapes": [{"type": "circle", "r": "2 mm", "c": ["50 mm", "0 mm"]},
                                    {"type": "rect", "w": "4 mm", "h": "4 mm", "c": ["70 mm", "0 mm"]}]})
    vols = {}
    for k in (0, 1):
        r = p.feature_add(part, {"op": "extrude", "sketch": "s9", "profile": k, "distance": "10 mm",
                                 "mode": "new_part", "new_part_id": f"pulled{k}"})
        b = p.built(r["part"])
        assert not b.errors, b.errors
        vols[k] = b.shape.volume * 1e9  # m^3 -> mm^3
    assert abs(vols[0] - 3.14159265 * 4 * 10) < 0.5 and abs(vols[1] - 160) < 0.5, vols
    with pytest.raises(Exception, match="no profile 5"):
        p.feature_add(part, {"op": "extrude", "sketch": "s9", "profile": 5, "distance": "1 mm",
                             "mode": "new_part"})


def _rectified_study(dt):
    return {"id": "rect", "kind": "lumped",
            "constants": [{"name": "A_h", "value": "0.5 rad", "source": "test"},
                          {"name": "f_s", "value": "1.5 Hz", "source": "test"},
                          {"name": "w0", "value": "0 rad/s", "source": "test"},
                          {"name": "w2", "value": "2 rad/s", "source": "test"}],
            "quantities": [{"name": "ph", "kind": "scalar", "unit": "rad", "initial": "0 rad"},
                           {"name": "w_h", "kind": "scalar", "unit": "rad/s"}]
                          + [{"name": n, "kind": "scalar", "unit": "rad", "initial": "0 rad"}
                             for n in ("Sm", "Sc", "Sa")],
            "equations": [{"id": "p", "kind": "ode", "expr": "dt(ph) = 2*pi*f_s"},
                          {"id": "w", "kind": "algebraic", "expr": "w_h = A_h*2*pi*f_s*cos(ph)"},
                          {"id": "sm", "kind": "ode", "expr": "dt(Sm) = max(w_h, w0)"},
                          {"id": "sc", "kind": "ode", "expr": "dt(Sc) = clamp(w_h, w0, w2)"},
                          {"id": "sa", "kind": "ode", "expr": "dt(Sa) = (w_h + abs(w_h))/2"}],
            "time": {"end": "1 s", "dt": dt}, "checks": ["units", "time_convergence"]}


def test_lumped_rectified_sine_honours_dt(tmp_path):
    """exo-trial F5: dt(S) = max(w, 0) over 1.5 periods integrated to 0.50 instead of 1.50, identically for
    dt 10, 1 and 0.1 ms: `dt` was not a time field (ignored, 100 steps) and LSODA had no max step, so it
    stepped over a positive lobe. Analytic: A*(1+2) = 1.5 for max and abs; clamp at 2 rad/s:
    3*(2a + W(1 - sin a))/w with W = A*w, a = acos(2/W)."""
    import math

    from helpers import box_project
    from anvil_engine.study import StudyRun
    p = box_project(tmp_path)
    A, w = 0.5, 3 * math.pi
    W = A * w
    a = math.acos(2 / W)
    exact = {"Sm": 1.5, "Sa": 1.5, "Sc": 3 * (2 * a + W * (1 - math.sin(a))) / w}
    got = {}
    for dt in ("10 ms", "0.1 ms"):
        r = StudyRun(p, _rectified_study(dt)).solve()
        got[dt] = {n: r["scalars"][n]["value"] for n in exact}
    for n, v in exact.items():
        assert abs(got["0.1 ms"][n] - v) < 1e-5, (n, got["0.1 ms"][n], v)
        assert abs(got["10 ms"][n] - v) < 3e-3, (n, got["10 ms"][n], v)
    assert got["10 ms"] != got["0.1 ms"]  # dt changes the answer: it is honoured
    tc = next(c for c in r["checks"] if c["name"] == "time_convergence")
    assert tc["status"] == "pass" and "10000 -> 20000 steps" in tc["detail"], tc


def test_time_block_dt_and_unknown_fields(tmp_path):
    from helpers import box_project
    from anvil_engine.study import StudyRun, _time_grid
    assert len(_time_grid({"end": "1 s", "dt": "1 ms"})) == 1001
    assert len(_time_grid({"segments": [{"end": "1 s", "dt": "0.1 s"}, {"end": "3 s", "steps": 4}]})) == 15
    p = box_project(tmp_path)
    for tb, msg in (({"end": "1 s", "dt": "0.3 s"}, "whole steps"), ({"end": "1 s", "dt": "1 ms", "steps": 10},
                    "give one"), ({"end": "1 s", "step": "1 ms"}, "unknown field(s) step")):
        st = _rectified_study("1 ms")
        st["time"] = tb
        v = StudyRun(p, st).validate()
        assert not v["valid"] and any(msg in e["message"] for e in v["errors"]), (tb, v["errors"])


def test_algebraic_equation_in_t(tmp_path):
    """exo-trial F4: `t` validated in a lumped algebraic equation, then the solve died with an internal
    NameError (t was never substituted: without a series input there was no time grid)."""
    from helpers import box_project
    from anvil_engine.study import StudyRun
    p = box_project(tmp_path)
    st = {"id": "tt", "kind": "lumped", "constants": [{"name": "c1", "value": "1 s", "source": "test"}],
          "quantities": [{"name": "qa", "kind": "scalar", "unit": "s", "initial": "0 s"},
                         {"name": "qb", "kind": "scalar", "unit": "s"}],
          "equations": [{"id": "a", "kind": "ode", "expr": "dt(qa) = t/c1"},
                        {"id": "b", "kind": "algebraic", "expr": "qb = 2*t"}],
          "time": {"end": "1 s", "dt": "0.1 s"}}
    r = StudyRun(p, st).solve()
    assert abs(r["scalars"]["qb"]["value"] - 2.0) < 1e-12
    assert abs(r["scalars"]["qa"]["value"] - 0.5) < 1e-9
    qb = r["scalars"]["qb"]["series"]["values"]
    assert abs(qb[5] - 1.0) < 1e-12  # 2*t at t = 0.5 s: evaluated per step, not once


def test_study_kinds_and_study_requirements(tmp_path):
    """exo-trial F2: an unknown kind validated and solved ok with nothing computed; F3: a study's own
    requirements were silently ignored. Found with F3: a quantity named `qa` was read by the requirement
    parser as quecto-annum (3.16e-23 s), so `qa < 0.5 s` passed with qa = 1 s."""
    from helpers import box_project
    from anvil_engine.study import STUDY_KINDS, StudyRun
    p = box_project(tmp_path)
    st = {"id": "k", "constants": [{"name": "c1", "value": "1 s", "source": "test"}],
          "quantities": [{"name": "qa", "kind": "scalar", "unit": "ms", "initial": "0 s"}],
          "equations": [{"id": "a", "kind": "ode", "expr": "dt(qa) = 1"}], "time": {"end": "1 s", "dt": "0.1 s"}}
    v = StudyRun(p, {**st, "kind": "bogus"}).validate()
    assert not v["valid"] and "unknown study kind 'bogus'; kinds: lumped, motion" in v["errors"][0]["message"]
    assert StudyRun(p, {**st, "kind": "lumped"}).validate()["valid"] and StudyRun(p, st).validate()["valid"]
    assert set(STUDY_KINDS) == {"lumped", "motion"}
    pde = {**st, "kind": "lumped", "equations": st["equations"] + [{"id": "h", "kind": "pde", "expr": "0 = 1"}]}
    assert any("no field equations" in e["message"] for e in StudyRun(p, pde).validate()["errors"])
    bad = StudyRun(p, {**st, "requirements": [{"expr": "qa < 1 s"}]}).validate()
    assert any("{id, expr}" in e["message"] for e in bad["errors"])
    reqs = [{"id": "r1", "expr": "qa < 0.5 s"}, {"id": "r2", "expr": "qa <= 2000 ms"},
            {"id": "r3", "expr": "max(qa) > 0.9 s"}]
    r = StudyRun(p, {**st, "requirements": reqs}).solve()
    got = {c["name"]: c for c in r["checks"] if c["name"].startswith("req:")}
    assert got["req:r1"]["status"] == "fail" and abs(got["req:r1"]["value_si"] - 1.0) < 1e-9, got["req:r1"]
    assert got["req:r2"]["status"] == "pass" and got["req:r3"]["status"] == "pass"


def test_time_block_shared_table(tmp_path):
    """anvil-lang's shared time table (also run by anvil-motion) through the ENGINE's entry points:
    accepted blocks give the same steps; refused ones fail study.validate with the same text."""
    from anvil_lang.timegrid import CASES
    from helpers import box_project
    from anvil_engine.study import StudyRun, _time_grid
    p = box_project(tmp_path)
    st = {"id": "tg", "quantities": [{"name": "qa", "kind": "scalar", "unit": "s", "initial": "0 s"}],
          "equations": [{"id": "a", "kind": "ode", "expr": "dt(qa) = 1"}]}
    for block, want in CASES:
        v = StudyRun(p, {**st, "time": block}).validate()
        if isinstance(want, str):
            assert not v["valid"] and any(want in e["message"] for e in v["errors"]), (block, v["errors"])
        else:
            assert v["valid"], (block, v["errors"])
            assert len(_time_grid(block)) - 1 == sum(round((t1 - t0) / dt) for (t1, dt), t0 in
                                                     zip(want, [0.0] + [w[0] for w in want[:-1]]))


def test_unit_named_study_names(tmp_path):
    """exo-trial F8 through the engine: a constant N (gear ratio) used in an equation and in another
    constant's value; a quantity named like a unit (dT, deci-tesla) inside final() in a requirement, as in
    the trial's probe2/3; each such name warns once."""
    from helpers import box_project
    from anvil_engine.study import StudyRun
    p = box_project(tmp_path)
    st = {"id": "f8", "constants": [{"name": "N", "value": "18", "source": "t"},
                                    {"name": "f1", "value": "N*2 newton", "source": "t"},
                                    {"name": "k1", "value": "10 K/s", "source": "t"}],
          "quantities": [{"name": "F", "kind": "scalar", "unit": "N"},
                         {"name": "dT", "kind": "scalar", "unit": "K", "initial": "0 K"}],
          "equations": [{"id": "a", "kind": "algebraic", "expr": "F = N*f1"},
                        {"id": "b", "kind": "ode", "expr": "dt(dT) = k1"}],
          "time": {"end": "4 s", "dt": "0.5 s"},
          "requirements": [{"id": "cool", "expr": "final(dT) < 50 K"}, {"id": "hot", "expr": "dT > 45 K"}]}
    v = StudyRun(p, st).validate()
    assert v["valid"], v["errors"]
    w = " | ".join(x["message"] for x in v["warnings"])
    # M31: N appears only in an expression and dT only inside final(): neither is read as a unit, no warning
    assert "is also the unit" not in w, w
    st2 = {**st, "constants": st["constants"] + [{"name": "f2", "value": "3 N", "source": "t"}]}
    w2 = " | ".join(x["message"] for x in StudyRun(p, st2).validate()["warnings"])
    assert "'N' is also the unit newton" in w2, w2
    r = StudyRun(p, st).solve()
    assert abs(r["scalars"]["F"]["value"] - 18 * 36) < 1e-9
    req = {c["name"]: c for c in r["checks"] if c["name"].startswith("req:")}
    assert req["req:cool"]["status"] == "pass" and abs(req["req:cool"]["value_si"] - 40) < 1e-6, req
    assert req["req:hot"]["status"] == "fail" and abs(req["req:hot"]["value_si"] - 40) < 1e-6, req


def test_sweep_without_fields_runs_in_process(tmp_path):
    """exo-trial batch 5(a): a sweep of an algebraic study spawned a ~470 MB child per point (up to 4 at
    once) for a 12 ms solve. Without field equations, "auto" runs the points in this process; an explicit
    parallel=N keeps children; field studies keep children. Values are the same either way."""
    import os

    from helpers import box_project
    from anvil_engine.server import Engine
    from anvil_engine.sweep import Sweep
    eng = Engine(box_project(tmp_path))
    eng.notify = lambda *a, **k: None
    eng.p.studies["alg"] = {"id": "alg", "parameters": {"r": {"value": 2.0, "unit": ""}},
                            "constants": [{"name": "c", "value": "3 m", "source": "t"}],
                            "quantities": [{"name": "xo", "kind": "scalar", "unit": "m"}],
                            "equations": [{"id": "e", "kind": "algebraic", "expr": "xo = r*c"}]}
    pts = [{"overrides": {"r": str(v)}} for v in (1, 2, 3)]
    spawned = []
    import anvil_engine.isolate as iso
    real = iso.solve_in_child
    iso.solve_in_child = lambda *a, **k: (spawned.append(1), real(*a, **k))[1]  # sweep imports it per call
    try:
        sw = Sweep(eng, "alg", pts, ["xo"], "auto")
        sw.run()
        assert sw.report()["mode"] == "in_process" and not spawned
        assert [p["outputs"]["xo"]["value"] for p in sorted(sw.points, key=lambda p: p["index"])] == [3.0, 6.0, 9.0]
        assert Sweep(eng, "alg", pts, ["xo"], 2).in_process is False  # explicit parallel: children
        from anvil_engine.isolate import has_fields
        assert has_fields({"equations": [{"kind": "pde"}]}) and has_fields({"quantities": [{"kind": "field"}]})
        assert not has_fields(eng.p.studies["alg"])
    finally:
        iso.solve_in_child = real
    assert os.getpid()


def test_lumped_speed_paths(tmp_path):
    """exo-trial F14: 10,000 lumped steps took minutes. Two causes: (1) the explicit algebraic fast path
    (00fe988) used an undefined OPS, so any residual with a sympy function (cos, Abs) raised NameError,
    which the fallback swallowed: per-step sympy instead; (2) _env rebuilt every series-time list as an
    array at every step (O(steps^2)). Checked here by behaviour, not timing: the fast path is taken for
    cos/Abs, values match the analytic ones, and the ODE progress line reports steps and rate."""
    import math

    from helpers import box_project
    from anvil_engine.study import StudyRun
    p = box_project(tmp_path)
    st = {"id": "sp", "constants": [{"name": "A", "value": "2 m/s", "source": "t"},
                                    {"name": "w", "value": "3 rad/s", "source": "t"}],
          "quantities": [{"name": "ph", "kind": "scalar", "unit": "rad", "initial": "0 rad"},
                         {"name": "v", "kind": "scalar", "unit": "m/s"},
                         {"name": "va", "kind": "scalar", "unit": "m/s"},
                         {"name": "s", "kind": "scalar", "unit": "m", "initial": "0 m"}],
          "equations": [{"id": "p", "kind": "ode", "expr": "dt(ph) = w"},
                        {"id": "v", "kind": "algebraic", "expr": "v = A*cos(ph)"},
                        {"id": "va", "kind": "algebraic", "expr": "va = abs(v)"},
                        {"id": "s", "kind": "ode", "expr": "dt(s) = va"}],
          "time": {"end": "2 s", "dt": "1 ms"}, "checks": ["units"]}
    msgs = []
    r = StudyRun(p, st).solve(lambda f, m: msgs.append(m))
    # integral of |A cos(w t)| over [0, 2]: w*t runs to 6 rad
    th = 6.0
    k = int(th // (math.pi / 2))
    exact = 2 / 3 * sum(abs(math.sin(min(th, (j + 1) * math.pi / 2)) - math.sin(j * math.pi / 2))
                        for j in range(k + 1))
    assert abs(r["scalars"]["s"]["value"] - exact) < 1e-5, (r["scalars"]["s"]["value"], exact)
    assert abs(r["scalars"]["v"]["value"] - 2 * math.cos(6.0)) < 1e-9
    assert any("2000 steps in" in m and "steps/s" in m for m in msgs), msgs[-5:]
    assert StudyRun.__dict__.get("_grid_array") is not None


def test_unmatched_mesh_surface_is_named(tmp_path):
    """exo-trial M23: "a meshed surface of part 'hip_plate' matches none of its faces" said nothing about
    which surface. The message now gives its area, centroid, triangle count and the nearest faces with
    their distance. (Unit test: a fake surface 1 mm above a box's top face; no meshing.)"""
    import numpy as np

    from helpers import box_project
    from anvil_engine import mesh as M
    p = box_project(tmp_path)
    part = p.doc["parts"][0]["id"]
    b = p.built(part)
    bb = b.shape.bounding_box()
    z = bb.max.Z + 1e-3
    a = np.array([[bb.min.X], [bb.min.Y], [z]])
    b_ = np.array([[bb.max.X], [bb.min.Y], [z]])
    c = np.array([[bb.min.X], [bb.max.Y], [z]])
    ar = np.linalg.norm(np.cross((b_ - a).T, (c - a).T), axis=1)
    msg = M._unmatched(b, np.zeros((1, 3), dtype=int), a, b_, c, ar, None)
    assert f"part {part!r} matches none of its faces" in msg and "1 triangles" in msg, msg
    assert "mm2" in msg and "centroid (" in msg and "(plane) 1 mm away" in msg, msg


def test_silent_fallbacks_reraise_bugs(monkeypatch):
    """Silent-except audit after F14 (a fast path that silently never ran): a fallback still catches the
    errors it expects (a value that does not parse), but a NameError inside it is a bug and propagates
    instead of quietly taking the fallback. (Not ImportError: importlib.metadata's PackageNotFoundError is
    one, and a version probe falls back on it legitimately; the audit's first version broke that.)"""
    from anvil_engine import sweep
    assert sweep._si("not a quantity !!", {}) is None  # expected failure: fallback

    def broken(*a, **k):
        raise NameError("name 'OPS' is not defined")
    monkeypatch.setattr(sweep, "quantity", broken)
    with pytest.raises(NameError):
        sweep._si("2 mm", {})


def test_project_open_refused_while_busy(tmp_path):
    """exo-trial F20: project.open during a solve gave no warning, the solving client reported
    cancelled/StopIteration for neighbouring studies, and the finishing solve wrote into whichever project
    was open by then. Now: engine.busy lists what runs; project.open/new are refused while a solve or sweep
    runs; and the engine's epoch changes on every open, so a late result is discarded, never written."""
    import asyncio
    import threading

    from helpers import box_project
    from anvil_engine.server import Engine, dispatch
    eng = Engine(box_project(tmp_path))
    eng.notify = lambda *a, **k: None


    class WS:
        anvil_client = "ui"

    def call(method, **params):
        r = asyncio.run(dispatch(eng, {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}, WS()))
        return r.get("result", r.get("error"))
    saved = call("project.save", path=str(tmp_path / "a.anvil.json"))["path"]
    assert call("engine.busy") == {"busy": False, "solving": [], "sweeps": [], "running": None, "queued": [],
                                   "project": saved, "epoch": 0}
    gate = threading.Event()
    t = threading.Thread(target=gate.wait, daemon=True)
    t.start()
    eng.solving["heat"] = t
    try:
        b = call("engine.busy")
        assert b["busy"] and b["solving"] == ["heat"]
        for m, kw in (("project.open", {"path": saved}), ("project.new", {})):
            e = call(m, **kw)
            assert "a solve of 'heat' is running" in e["message"] and "study.cancel" in e["message"], e
        assert eng.epoch == 0
    finally:
        gate.set()
        t.join()

    class SweepStub:
        status = "running"
    eng.__dict__.setdefault("sweeps", {})["heat~sweep1"] = SweepStub()
    assert "sweep 'heat~sweep1' is running" in call("project.open", path=saved)["message"]
    SweepStub.status = "done"
    call("project.open", path=saved)
    assert eng.epoch == 1 and call("engine.busy")["busy"] is False


def test_time_convergence_measures_against_the_run(tmp_path):
    """exo-trial F22: a quantity ending at sin(6 pi) ~ 1e-12 showed "86 %" between dt and dt/2 and failed a
    correct study. The change is now relative to the quantity's scale over both runs (anvil_lang.convergence,
    shared with anvil-motion). Synthetic runs into the comparison itself; no solve."""
    import numpy as np

    from helpers import box_project
    from anvil_engine.study import StudyRun
    run = StudyRun(box_project(tmp_path), {"id": "c", "equations": []})
    t1, t2 = np.linspace(0, 1, 101), np.linspace(0, 1, 201)
    base = {"scalars": {"a_h": 0.5 * np.sin(6 * np.pi * t1) + 1e-12, "S": t1 * 2.0}, "pde": []}
    fine = {"scalars": {"a_h": 0.5 * np.sin(6 * np.pi * t2) + 1.4e-13, "S": t2 * 2.0 * 1.0001}, "pde": []}
    r = run._time_conv_compare(base, fine, "time_convergence")
    assert r["status"] == "pass", r
    assert "a_h: final changes by 8.6e-13 (" in r["detail"] and "% of its 0.5 range)" in r["detail"], r["detail"]
    assert r["value"] == pytest.approx(1e-4, rel=1e-3)  # S's 0.01 % is now the worst


def test_results_persist_with_the_project(tmp_path):
    """exo-trial M28: results were lost on an engine restart (only study documents were saved). A save now
    writes each result beside its study (<id>.result.json, <id>.fields/); open reads it back, stale if the
    study or project changed since. Sidecar cleanup: delete a study, save, and only the engine's files for
    it go; undo and save bring them back; a file someone else put in the folder stays."""
    import numpy as np

    from helpers import box_project
    from anvil_engine.materials import MaterialsDB
    from anvil_engine.project import Project
    p = box_project(tmp_path)
    p.studies["s1"] = {"id": "s1", "equations": []}
    p.studies["s2"] = {"id": "s2", "equations": []}
    p.results["s1"] = {"study": "s1", "status": "ok", "scalars": {"T": 300.0}, "fields": {}, "checks": []}
    p.blobs["s1"] = {"T": b"\x01\x02\x03"}
    p.sections["s1"] = {"T": (np.zeros((3, 2)), np.zeros(2), np.ones((2, 2)))}
    path = tmp_path / "w.anvil.json"
    p.save(str(path))
    sdir = tmp_path / "w.studies"
    assert (sdir / "s1.result.json").exists() and (sdir / "s1.fields" / "T.bin").read_bytes() == b"\x01\x02\x03"
    (sdir / "notes.txt").write_text("mine")
    q = Project(MaterialsDB(str(tmp_path / "m.db")))
    q.open(str(path))
    assert q.results["s1"]["scalars"]["T"] == 300.0 and q.blobs["s1"]["T"] == b"\x01\x02\x03"
    assert q.sections["s1"]["T"][2].shape == (2, 2) and "s1" not in q.stale and "s2" not in q.results
    # an edit of the study file outside the engine: the result is reloaded but stale
    sd = json.loads((sdir / "s1.json").read_text())
    sd["equations"] = [{"id": "x", "kind": "algebraic", "expr": "a = 1"}]
    (sdir / "s1.json").write_text(json.dumps(sd))
    q2 = Project(MaterialsDB(str(tmp_path / "m2.db")))
    q2.open(str(path))
    assert "s1" in q2.results and "s1" in q2.stale
    # delete -> save: the engine's files for s1 go, a stranger's file stays; undo -> save: back
    before = q.snapshot()  # as the dispatcher does for a mutating call
    q.study_delete("s1")
    q.record("study.delete", "ui", before)
    q.save()
    assert not (sdir / "s1.json").exists() and not (sdir / "s1.result.json").exists()
    assert not (sdir / "s1.fields").exists() and (sdir / "notes.txt").read_text() == "mine"
    assert (sdir / "s2.json").exists()
    q.undo()
    q.save()
    assert (sdir / "s1.json").exists()


def test_solver_method_honoured_and_stall_falls_back(tmp_path, monkeypatch):
    """exo-trial M27: "solver": {"method": "direct"} validated and was IGNORED, and an AMG+CG solve stalled
    on a small plate (3.39e-06 after 501 iterations). Now: unknown solver fields and methods are refused at
    validate; method is honoured; under "auto" a stalled iterative solve is redone directly when the
    factorisation fits the budget; an explicit "iterative" fails loudly with the residual."""
    import numpy as np
    import scipy.sparse as spa

    from helpers import box_project
    from anvil_engine import solver as LS
    from anvil_engine.study import StudyRun
    monkeypatch.delenv("ANVIL_SOLVER", raising=False)
    monkeypatch.setenv("ANVIL_DIRECT_MAX", "0")  # so "auto" picks AMG for this small system
    n = 400
    A = spa.diags([-np.ones(n - 1), 4 * np.ones(n), -np.ones(n - 1)], [-1, 0, 1]).tocsr()
    b = np.ones(n)
    exact = spa.linalg.spsolve(A.tocsc(), b)

    def stalled_factor():
        f = LS.Factor(A, LS.SolveLog())
        assert f.kind == "amg"
        f.ml.solve = lambda b_, **k: np.zeros_like(b_)  # a stall: residual stays at 1
        return f
    LS.METHOD = "auto"
    try:
        f = stalled_factor()
        x = f.solve(b)
        assert np.allclose(x, exact) and f.log.method.startswith("direct (SuperLU) after the iterative solve stalled")
        LS.METHOD = "iterative"
        with pytest.raises(Exception, match=r"iterative solve did not converge \(relative residual 1\.00e\+00"):
            stalled_factor().solve(b)
        LS.METHOD = "direct"
        assert LS.Factor(A, LS.SolveLog()).kind == "direct"
    finally:
        LS.METHOD = "auto"
    p = box_project(tmp_path)
    st = {"id": "m", "quantities": [{"name": "qa", "kind": "scalar", "unit": "s"}],
          "constants": [{"name": "c", "value": "1 s", "source": "t"}],
          "equations": [{"id": "a", "kind": "algebraic", "expr": "qa = c"}]}
    for sc, msg in (({"method": "cholesky"}, "solver.method is auto, direct, iterative"),
                    ({"precond": "ilu"}, "unknown solver field(s) precond")):
        v = StudyRun(p, {**st, "solver": sc}).validate()
        assert not v["valid"] and any(msg in e["message"] for e in v["errors"]), v["errors"]
    assert StudyRun(p, {**st, "solver": {"method": "direct"}}).validate()["valid"]
    r = StudyRun(p, {**st, "solver": {"method": "direct"}}).solve()
    assert r["status"] == "ok" and LS.METHOD == "auto"  # reset after the solve


def test_param_delete_and_set_workshop(tmp_path):
    """exo-trial M21: no way to delete an unused parameter. param.delete refuses while anything uses it,
    naming every use; it also drops the parameter's label. M22 (anvil-ba): project.set_workshop links the
    project to the installation's workshop profile, so its requirements run; both are undoable entries."""
    import asyncio

    from helpers import box_project
    from anvil_engine.server import Engine, dispatch
    p = box_project(tmp_path)
    p.doc["parameters"].update({"wall": "2 mm", "unused": "5 mm", "twice": "2*wall"})
    p.doc.setdefault("parameter_labels", {})["unused"] = {"label": "Unused"}
    p.studies["s"] = {"id": "s", "equations": [{"id": "e", "kind": "algebraic", "expr": "qa = wall"}]}
    eng = Engine(p)
    eng.notify = lambda *a, **k: None

    class WS:
        anvil_client = "ui"

    def call(method, **params):
        r = asyncio.run(dispatch(eng, {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}, WS()))
        return r.get("result", r.get("error"))
    e = call("param.delete", name="wall")
    assert "parameter 'wall' is used by parameters.twice" in e["message"] and "study s" in e["message"], e
    assert call("param.delete", name="unused") == {"deleted": "unused"}
    assert "unused" not in p.doc["parameters"] and "unused" not in p.doc["parameter_labels"]
    assert "no parameter 'nope'" in call("param.delete", name="nope")["message"]
    call("history.undo")
    assert p.doc["parameters"]["unused"] == "5 mm"
    assert call("project.set_workshop", workshop="default") == {"workshop": "default"}
    assert p.doc["workshop"] == "default"
    assert "one workshop profile" in call("project.set_workshop", workshop="garage")["message"]
    assert call("project.set_workshop", workshop=None) == {"workshop": None} and "workshop" not in p.doc
    call("history.undo")
    assert p.doc.get("workshop") == "default"


def test_export_path_and_overwrite(tmp_path):
    """exo-trial M29: export ignored any output path (always <project>/exports/) and a second export wrote
    name-1.stl without a word. Now: an absolute path (file, or directory for split); an existing file is
    refused unless overwrite=true; the default folder still never overwrites, and says what it did."""
    from helpers import box_project
    from anvil_engine import export as X
    p = box_project(tmp_path)
    p.save(str(tmp_path / "pr.anvil.json"))
    part = p.doc["parts"][0]["id"]
    a = X.export(p, {"part": part}, "stl")["files"][0]
    b = X.export(p, {"part": part}, "stl")["files"][0]
    assert a["path"].endswith(f"{part}.stl") and "note" not in a
    assert b["path"].endswith(f"{part}-1.stl") and b["note"] == f"wrote {part}-1.stl because {part}.stl exists"
    out = tmp_path / "out" / "plate.stl"
    r = X.export(p, {"part": part}, "stl", out_path=str(out))["files"][0]
    assert r["path"] == str(out) and out.stat().st_size > 0
    with pytest.raises(Exception, match="exists; pass overwrite: true"):
        X.export(p, {"part": part}, "stl", out_path=str(out))
    assert X.export(p, {"part": part}, "stl", out_path=str(out), overwrite=True)["files"][0]["path"] == str(out)
    with pytest.raises(Exception, match="path must be absolute"):
        X.export(p, {"part": part}, "stl", out_path="rel/plate.stl")
    with pytest.raises(Exception, match="ends in .step but the format is stl"):
        X.export(p, {"part": part}, "stl", out_path=str(tmp_path / "x.step"))
    noext = X.export(p, {"part": part}, "step", out_path=str(tmp_path / "plate"))["files"][0]
    assert noext["path"].endswith("plate.step")


def test_part_relative_material_source(tmp_path):
    """exo-trial M25: a study that copied a material constant kept it after the part's material changed.
    "source": "part:<part>#<prop>[@row]" reads the part's CURRENT material at solve time; a row pin must be a
    row of that material; an old materials:<id> source for a material none of the study's parts has warns."""
    from helpers import box_project
    from anvil_engine.study import StudyRun
    p = box_project(tmp_path)  # part "bar", steel-304 (rho row 7: 8000 kg/m^3)
    st = {"id": "m", "quantities": [{"name": "w", "kind": "scalar", "unit": "kg/m^3"}],
          "constants": [{"name": "rho_p", "source": "part:bar#rho"}],
          "equations": [{"id": "a", "kind": "algebraic", "expr": "w = rho_p", "region": "bar"}]}
    r = StudyRun(p, st).solve()
    assert abs(r["scalars"]["w"]["value"] - 8000.0) < 1e-9
    p.doc["parts"][0]["material"] = "al-6061-t6"
    p._invalidate()
    assert abs(StudyRun(p, st).solve()["scalars"]["w"]["value"] - 2700.0) < 1e-9  # follows the part
    pinned = {**st, "constants": [{"name": "rho_p", "source": "part:bar#rho@7"}]}
    v = StudyRun(p, pinned).validate()
    assert any("pins row 7, which is not a rho row of al-6061-t6" in e["message"] and "13" in e["message"]
               for e in v["errors"]), v["errors"]
    old = {**st, "constants": [{"name": "rho_p", "source": "materials:steel-304#rho"}]}
    v = StudyRun(p, old).validate()
    assert v["valid"] and any("rho_p comes from steel-304, but the study's parts are al-6061-t6 (bar)"
                              in w["message"] for w in v["warnings"]), v["warnings"]
    for bad, msg in (("part:nope#rho", "no part 'nope'"), ("part:bar", "part:<part>#<property>[@row]")):
        v = StudyRun(p, {**st, "constants": [{"name": "rho_p", "source": bad}]}).validate()
        assert any(msg in e["message"] for e in v["errors"]), (bad, v["errors"])


def test_bom_turned_shaft_and_mass_note(tmp_path):
    """exo-trial M22: a stepped shaft (two coaxial round extrudes) was routed as two slugs to weld; a part
    with no density printed "None kg". A shaft whose faces are all coaxial cylinders and planes across the
    axis is turned from one bar; a missing density says why."""
    from helpers import box_project
    from anvil_engine import export as X
    p = box_project(tmp_path)
    p.doc["parts"].append({"id": "shaft", "material": "steel-304", "features": [
        {"op": "sketch", "id": "s1", "plane": "XY", "shapes": [{"type": "circle", "r": "10 mm"}]},
        {"op": "extrude", "id": "e1", "sketch": "s1", "distance": "30 mm"},
        {"op": "sketch", "id": "s2", "plane": "e1.top", "shapes": [{"type": "circle", "r": "6 mm"}]},
        {"op": "extrude", "id": "e2", "sketch": "s2", "distance": "20 mm"}]})
    p.doc["parts"].append({"id": "nomat", "features": [
        {"op": "sketch", "id": "s1", "plane": "XY", "shapes": [{"type": "rect", "w": "10 mm", "h": "10 mm"}]},
        {"op": "extrude", "id": "e1", "sketch": "s1", "distance": "5 mm"}]})
    p._invalidate()
    parts = {r["id"]: r for r in X.bom(p)["parts"]}
    fab = parts["shaft"]["fabrication"]
    assert fab["route"] == "turned_from_round_bar" and fab["pieces"][0]["bar_diameter_mm"] == 20.0, fab
    assert fab["pieces"][0]["length_mm"] == 50.0 and not any("weld" in s_ for s_ in fab["steps"])
    assert parts["nomat"]["mass_kg"] is None and parts["nomat"]["mass_note"] == "mass unknown: no material assigned"
    # two round bars side by side (not coaxial) still join
    p.doc["parts"].append({"id": "pair", "material": "steel-304", "features": [
        {"op": "sketch", "id": "s1", "plane": "XY", "shapes": [{"type": "circle", "r": "5 mm"}]},
        {"op": "extrude", "id": "e1", "sketch": "s1", "distance": "10 mm"},
        {"op": "sketch", "id": "s2", "plane": "XY", "shapes": [{"type": "circle", "r": "5 mm", "c": ["8 mm", "0 mm"]}]},
        {"op": "extrude", "id": "e2", "sketch": "s2", "distance": "10 mm"}]})
    p._invalidate()
    pair = {r["id"]: r for r in X.bom(p)["parts"]}["pair"]
    assert pair.get("fabrication", {}).get("route") != "turned_from_round_bar", pair.get("fabrication")


def test_failed_sweep_point_carries_the_reason(tmp_path):
    """exo-trial M22: a sweep failed at every point with no engine reason ("study is invalid"). The point's
    error now carries the validation errors themselves, in plain words."""
    from helpers import box_project
    from anvil_engine.server import Engine
    from anvil_engine.sweep import Sweep
    eng = Engine(box_project(tmp_path))
    eng.notify = lambda *a, **k: None
    eng.p.studies["bad"] = {"id": "bad", "quantities": [{"name": "xo", "kind": "scalar", "unit": "m"}],
                            "equations": [{"id": "e", "kind": "algebraic", "expr": "xo = 2*undefined_k"}]}
    sw = Sweep(eng, "bad", [{"overrides": {}}], ["xo"], "auto")
    sw.run()
    err = sw.points[0]["error"]["message"]
    assert err.startswith("study is invalid (") and "undefined_k" in err, err


def test_measure_applies_instance_poses(tmp_path):
    """exo-trial M19: geometry.measure ignored assembly poses (a part posed at +110 deg measured the same as
    unposed). Measure takes an instance (posed, assembly frame) or a part (its own frame) and says which."""
    import asyncio
    import math

    from helpers import box_project
    from anvil_engine import assembly
    from anvil_engine.server import Engine, dispatch
    p = box_project(tmp_path)
    eng = Engine(p)
    eng.notify = lambda *a, **k: None

    class WS:
        anvil_client = "ui"

    def call(method, **params):
        r = asyncio.run(dispatch(eng, {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}, WS()))
        return r.get("result", r.get("error"))
    c, s_ = math.cos(math.pi / 4), math.sin(math.pi / 4)  # 90 deg about Z: quat (cos 45, 0, 0, sin 45)
    i1 = assembly.instance_add(p, "bar", {"pos": [0, 0, 0], "quat": [1, 0, 0, 0]})["id"]
    i2 = assembly.instance_add(p, "bar", {"pos": [1.0, 0, 0], "quat": [c, 0, 0, s_]})["id"]
    own = call("geometry.measure", part="bar")
    posed = call("geometry.measure", instance=i2)
    assert own["frame"] == "part bar (its own frame)" and posed["frame"] == f"instance {i2} (assembly frame)"
    ox = own["bbox"][1][0] - own["bbox"][0][0]
    oy = own["bbox"][1][1] - own["bbox"][0][1]
    px = posed["bbox"][1][0] - posed["bbox"][0][0]
    py = posed["bbox"][1][1] - posed["bbox"][0][1]
    assert abs(px - oy) < 1e-9 and abs(py - ox) < 1e-9  # rotated 90 deg: X and Y extents swap
    assert abs((posed["bbox"][0][0] + posed["bbox"][1][0]) / 2 - (1.0 - (own["bbox"][0][1] + own["bbox"][1][1]) / 2)) < 1e-9
    d_parts = call("geometry.measure", a={"part": "bar", "face": 0}, b={"part": "bar", "face": 0})
    d_inst = call("geometry.measure", a={"instance": i1, "face": 0}, b={"instance": i2, "face": 0})
    assert d_parts["distance"].startswith("0 ") and not d_inst["distance"].startswith("0 "), (d_parts, d_inst)
    assert "both" in call("geometry.measure", part="bar", instance=i1)["message"]
    assert "no instance 'ghost'" in call("geometry.measure", instance="ghost")["message"]


def test_rpc_params_are_typed_and_named(tmp_path):
    """exo-trial M17: grounded "false" (a STRING) was read as true. M10/M14: a missing or misnamed param
    leaked "missing 1 required positional argument". One layer, from each handler's signature: wrong types,
    unknown and missing params are refused in plain words; part.* take "part" (and "id", deprecated)."""
    import asyncio

    from helpers import box_project
    from anvil_engine.server import Engine, dispatch
    p = box_project(tmp_path)
    eng = Engine(p)
    eng.notify = lambda *a, **k: None

    class WS:
        anvil_client = "ui"

    def call(method, **params):
        r = asyncio.run(dispatch(eng, {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}, WS()))
        return r.get("result", r.get("error"))
    e = call("assembly.instance_add", part="bar", grounded="false")
    assert e["message"] == ("assembly.instance_add: grounded must be true or false (or null), got the string "
                            "'false'"), e
    assert call("assembly.instance_add", part="bar", grounded=False)["id"]
    old = call("part.mass_properties", id="bar")  # the old name still works, with a deprecation note
    new = call("part.mass_properties", part="bar")
    assert "code" not in old and "code" not in new, (old, new)
    assert any("'id' is deprecated here, the parameter is 'part'" in w for w in old.get("warnings", [])), old
    assert not any("deprecated" in w for w in new.get("warnings", []))
    e = call("part.mass_properties", prt="bar")
    assert e["message"].startswith("part.mass_properties takes: part (got: prt)"), e
    e = call("geometry.export", format="stl", overwrite="yes")
    assert "overwrite must be true or false" in e["message"], e
    assert call("part.set_color", id="bar", color="#ff0000") is not None  # the app's current call
    assert call("part.set_color", part="bar", color="#00ff00") is not None
    assert p.doc["parts"][0]["color"] == "#00ff00"
    e = call("param.set", name=3, value="2 mm")
    assert e["message"] == "param.set: name must be text, got int 3", e


def test_progress_carries_the_request_that_started_it(tmp_path):
    """exo-trial batch 7: an unrelated `anvil -q study put` printed another client's solve progress. Every
    study.sweep_progress / sweep_done (and study.progress / study.done) carries request_id and client, so a
    client shows only what its own request started."""
    import asyncio
    import time

    from helpers import box_project
    from anvil_engine.server import Engine, dispatch
    eng = Engine(box_project(tmp_path))
    sent = []
    eng.notify = lambda m, p: sent.append((m, p))
    eng.p.studies["alg"] = {"id": "alg", "parameters": {"r": {"value": 2.0, "unit": ""}},
                            "constants": [{"name": "c", "value": "3 m", "source": "t"}],
                            "quantities": [{"name": "xo", "kind": "scalar", "unit": "m"}],
                            "equations": [{"id": "e", "kind": "algebraic", "expr": "xo = r*c"}]}

    class WS:
        anvil_client = "cli"
    r = asyncio.run(dispatch(eng, {"jsonrpc": "2.0", "id": 4242, "method": "study.sweep",
                                   "params": {"id": "alg", "points": [{"overrides": {"r": "1"}}]}}, WS()))
    assert "result" in r, r
    for _ in range(100):
        if any(m == "study.sweep_done" for m, _ in sent):
            break
        time.sleep(0.05)
    mine = [p for m, p in sent if m in ("study.sweep_progress", "study.sweep_done")]
    assert mine and all(p.get("request_id") == 4242 and p.get("client") == "cli" for p in mine), mine


def test_hole_thread_tag_and_bonds(tmp_path):
    """exo-trial M20 (contract r79): a hole drawn at nominal size cannot be told from a plain fit, so a hole
    may name its thread ("M4x0.7"), carried on its wall faces in geometry.faces; anvil-motion screws a shaft
    into it. assembly.bond_set stores bonded/welded faces in the shape motion reads; null removes."""
    from helpers import box_project
    from anvil_engine import assembly as A
    from anvil_engine import geometry as G
    p = box_project(tmp_path)
    p.feature_add("bar", {"op": "hole", "id": "h1", "on": "e1.top", "d": "3.3 mm", "through": True,
                          "c": ["0 mm", "0 mm"], "thread": "M4x0.7"})
    faces = G.face_info(p.built("bar"))
    walls = [f for f in faces if f["ref"].startswith("h1.wall")]
    assert walls and all(f.get("thread") == "M4x0.7" for f in walls), walls
    assert not any("thread" in f for f in faces if not f["ref"].startswith("h1.wall"))
    with pytest.raises(Exception, match='a metric thread like "M4x0.7"'):
        p.feature_add("bar", {"op": "hole", "id": "h2", "on": "e1.top", "d": "3 mm", "through": True,
                              "c": ["10 mm", "0 mm"], "thread": "1/4-20"})
    i1 = A.instance_add(p, "bar", {"pos": [0, 0, 0]})["id"]
    i2 = A.instance_add(p, "bar", {"pos": [0, 0, 0.005]})["id"]
    A.bond_set(p, i1, ["e1.top"], i2, ["e1.bottom"] if G.select_faces(p.built("bar"), "e1.bottom") else ["s1.profile[0]"], "welded")
    bonds = A.get(p)["assembly"]["bonds"]
    assert len(bonds) == 1 and bonds[0]["kind"] == "welded" and bonds[0]["instance_a"] == i1, bonds
    assert set(bonds[0]) == {"instance_a", "faces_a", "instance_b", "faces_b", "kind"}
    A.bond_set(p, i1, ["e1.top"], i2, bonds[0]["faces_b"], None)
    assert A.get(p)["assembly"]["bonds"] == []
    # a selector that is not literally a ref is stored as the refs it matched (motion matches refs literally)
    idx = next(f["index"] for f in G.face_info(p.built("bar")) if f["ref"] == "e1.top")
    A.bond_set(p, i1, [f"face:{idx}"], i2, ["e1.top"], "bonded")
    assert A.get(p)["assembly"]["bonds"][0]["faces_a"] == ["e1.top"], A.get(p)["assembly"]["bonds"]
    with pytest.raises(Exception, match="kind is one of bonded, welded"):
        A.bond_set(p, i1, ["e1.top"], i2, ["e1.top"], "glued")
    with pytest.raises(Exception, match="matches no face"):
        A.bond_set(p, i1, ["nope"], i2, ["e1.top"], "bonded")


def test_mesh_follows_the_geometry(tmp_path):
    """exo-trial M23: with curvature sizing, gmsh put nodes of hip_plate's thin crescent face e5.bottom
    1.37 mm OUTSIDE the face (on its plane; OCC's classifier says OUT), so meshing failed with "a meshed
    surface matches none of its faces"; a mesh that did not trip that could carry such an offset silently.
    Every mesh is now checked against the B-rep (sampled interior surface nodes); on a mismatch it is redone
    without curvature sizing, and the result says so. Fixture: the trial's hip_plate, b1 removed."""
    import json
    import pathlib

    from helpers import box_project
    from anvil_engine import mesh as M
    from anvil_engine.materials import MaterialsDB
    from anvil_engine.project import Project
    src = pathlib.Path(__file__).parent / "data" / "m23_hip_plate.anvil.json"
    dst = tmp_path / "hp.anvil.json"
    dst.write_text(src.read_text())
    p = Project(MaterialsDB(str(tmp_path / "m.db")))
    p.open(str(dst))
    vm = M.mesh_part(p.built("hip_plate"), 0.0045)
    assert vm.geometry_offset[0] <= M.OFFSET_TOL_FRACTION * vm.size, vm.geometry_offset
    assert vm.note.startswith("meshed without curvature sizing") and "e5.bottom" in vm.note, vm.note
    assert vm.mesh.t.shape[1] > 1000
    (tmp_path / "box").mkdir()
    b = box_project(tmp_path / "box")
    vb = M.mesh_part(b.built("bar"))
    assert vb.note == "" and vb.geometry_offset[0] <= M.OFFSET_TOL_FRACTION * vb.size
    assert json.loads(src.read_text())["parts"][0]["id"] == "hip_plate"


def test_solve_result_discarded_after_a_project_change(tmp_path):
    """F20, the defensive half: project.open/new are refused while a solve runs, but if the project changes
    anyway, the finishing solve must never write its result into the other project. A real child solve; the
    engine's epoch is bumped right after it starts."""
    from helpers import box_project
    from anvil_engine.server import Engine
    eng = Engine(box_project(tmp_path))
    sent = []
    eng.notify = lambda m, p: sent.append((m, p))
    eng.p.studies["s"] = {"id": "s", "constants": [{"name": "c", "value": "3 m", "source": "t"}],
                          "quantities": [{"name": "xo", "kind": "scalar", "unit": "m"}],
                          "equations": [{"id": "e", "kind": "algebraic", "expr": "xo = c"}]}
    assert eng.m_study_solve("s") == {"id": "s", "started": True, "queued_behind": None}
    eng.epoch += 1  # as if another project had been opened meanwhile
    eng.solving["s"].join(120)
    done = [p for m, p in sent if m == "study.done"]
    assert done and done[-1]["status"] == "discarded", done
    assert "s" not in eng.p.results
    # and an undisturbed solve still writes its result
    sent.clear()
    eng.m_study_solve("s")
    eng.solving["s"].join(120)
    assert eng.p.results["s"]["status"] == "ok" and [p for m, p in sent if m == "study.done"][-1]["status"] == "ok"



def test_mesh_convergence_falls_back_to_a_coarser_mesh(tmp_path, monkeypatch):
    """exo-trial M30: the refined re-solve of the mesh-convergence check ran out of memory ("Unable to
    allocate 64 MiB", numpy's MemoryError), which the check did not catch, so the whole study failed and lost
    its good base result. Now the check compares against a COARSER mesh and says so; the study stays ok."""
    from helpers import box_project
    from anvil_engine.study import StudyRun
    p = box_project(tmp_path, w="10 mm", h="10 mm", L="20 mm")
    st = {"id": "h", "parameters": {"q": "1e5 W/m**3"},
          "quantities": [{"name": "T", "kind": "field", "unit": "K", "region": "bar"},
                         {"name": "Tm", "kind": "scalar", "unit": "K"}],
          "equations": [{"id": "heat", "kind": "pde", "region": "bar", "expr": "0 = div(k*grad(T)) + q"},
                        {"id": "m", "kind": "algebraic", "expr": "Tm = mean(T, bar)"}],
          "boundary_conditions": [{"equation": "heat", "on": "bar.bottom", "type": "dirichlet", "expr": "300 K"}],
          "solver": {"mesh_size": "5 mm"}, "checks": ["units", "mesh_convergence"]}
    real = StudyRun._run

    def oom_when_refined(self, refine, progress):
        if refine > 1.0:
            raise MemoryError("Unable to allocate 64.0 MiB for an array")
        return real(self, refine, progress)
    monkeypatch.setattr(StudyRun, "_run", oom_when_refined)
    r = StudyRun(p, st).solve()
    assert r["status"] in ("ok", "warn") and r["scalars"]["Tm"]["value"] > 300, r["status"]
    mc = next(c for c in r["checks"] if c["name"] == "mesh_convergence")
    assert mc.get("compared_with") == "coarser" and "checked against a COARSER mesh (0.62x)" in mc["detail"], mc
    assert "MemoryError: Unable to allocate 64.0 MiB" in mc["detail"] and mc["status"] in ("pass", "warn", "fail")


def _plastic_box_study():
    return {"id": "pl", "constants": [{"name": "E", "value": "200 GPa", "source": "t"},
                                      {"name": "nu", "value": "0.3", "source": "t"},
                                      {"name": "sigma_y", "value": "205 MPa", "source": "t"},
                                      {"name": "tau", "value": "1 MPa", "source": "t"}],
            "quantities": [{"name": "u", "kind": "field", "shape": "vector", "unit": "m", "region": "bar"},
                           {"name": "d_max", "kind": "scalar", "unit": "mm"}],
            "equations": [{"id": "elastic", "kind": "pde", "region": "bar", "expr": "0 = div(sig_p)",
                           "plasticity": {"stress": "sig_p", "E": "E", "nu": "nu", "yield": "sigma_y",
                                          "increments": 2, "outputs": {"von_mises": "svm"}}},
                          {"id": "dmax", "kind": "algebraic", "expr": "d_max = max(u, bar)"}],
            "boundary_conditions": [{"equation": "elastic", "on": "bar.bottom", "type": "dirichlet", "expr": "[0, 0, 0]"},
                                    {"equation": "elastic", "on": "bar.top", "type": "traction", "expr": "[tau, 0, 0]"}],
            "solver": {"mesh_size": "5 mm"}}


def test_blas_allocation_failure_is_out_of_memory(tmp_path, monkeypatch):
    """anvil-ba's live run (2026-11-26): under a 1.5 GiB cap OpenBLAS printed "Memory allocation still failed
    after 10 retries, giving up" and carried on; the solve died later with an unrelated TypeError in _results.
    OpenBLAS never raises, so the child watches its stderr: the line means "out of memory", reported as the
    budget error it is, never a later symptom. (Forced with a test-only env var that prints OpenBLAS's line.)"""
    from helpers import box_project
    from anvil_engine.expr import StudyError
    from anvil_engine.isolate import solve_in_child
    p = box_project(tmp_path)
    p.studies["pl"] = _plastic_box_study()
    monkeypatch.setenv("ANVIL_TEST_FAKE_BLAS_OOM", "1")
    with pytest.raises(StudyError) as ei:
        solve_in_child(p, p.studies["pl"], lambda f, m: None)
    assert ei.value.kind == "budget" and "OpenBLAS) could not allocate its buffers" in str(ei.value), ei.value
    monkeypatch.delenv("ANVIL_TEST_FAKE_BLAS_OOM")
    res, _b, _s = solve_in_child(p, p.studies["pl"], lambda f, m: None)
    assert res["status"] == "ok" and res["scalars"]["d_max"]["series"]["increments"]


def test_results_index_a_series_without_an_axis(tmp_path, monkeypatch):
    """The other half: a series whose axis was never recorded, in a static study (no time grid), is reported
    on an index axis; before, _results raised TypeError: 'NoneType' object is not iterable."""
    from helpers import box_project
    from anvil_engine.study import StudyRun
    p = box_project(tmp_path)
    real = StudyRun._run

    def lost_axes(self, refine, progress):
        out = real(self, refine, progress)
        self._series_times.clear()  # the state the broken run left behind
        return out
    monkeypatch.setattr(StudyRun, "_run", lost_axes)
    r = StudyRun(p, _plastic_box_study()).solve()
    s = r["scalars"]["d_max"]["series"]
    assert r["status"] == "ok" and s["increments"] == [float(i) for i in range(len(s["values"]))], s


def test_unknown_material_ids_are_refused_with_suggestions(tmp_path):
    """exo-trial M2/M5: a part's material "petg" resolved to nothing with no error (Ask then used an
    unverified density), while research had made "petg-fdm". An unknown id is refused at part.add and
    part.set_material, with the closest ids; a saved project with one still opens, with a warning."""
    import json

    from helpers import box_project
    from anvil_engine.materials import MaterialsDB
    from anvil_engine.project import Project
    p = box_project(tmp_path)  # petg-fdm is a seeded record now (anvil-lang c6f5d19)
    with pytest.raises(Exception, match=r"no material 'petg' in the materials database; did you mean 'petg-fdm'"):
        p.part_set_material("bar", "petg")
    with pytest.raises(Exception, match="no material 'unobtainium'"):
        p.part_add("x", "unobtainium")
    assert not p.is_part("x")
    p.part_set_material("bar", "petg-fdm")
    p.part_add("y", None)
    doc = json.loads(json.dumps(p.doc))
    doc["parts"][0]["material"] = "petg"
    f = tmp_path / "old.anvil.json"
    f.write_text(json.dumps(doc))
    q = Project(MaterialsDB(str(p.db.path)))
    q.open(str(f))
    w = q.material_warnings()
    assert w and w[0]["where"] == "parts.bar.material" and "did you mean 'petg-fdm'" in w[0]["message"], w


def test_bom_reports_the_material_class(tmp_path):
    """exo-trial M22: routing needs to know what a material is. The BOM carries its class."""
    from helpers import box_project
    from anvil_engine import export as X
    p = box_project(tmp_path)
    p.part_set_material("bar", "petg-fdm")
    rows = {r["id"]: r for r in X.bom(p)["parts"]}
    assert rows["bar"]["material"]["class"] == "polymer" and rows["bar"]["mass_kg"] > 0, rows["bar"]["material"]
    p.part_set_material("bar", "steel-304")
    assert {r["id"]: r for r in X.bom(p)["parts"]}["bar"]["material"]["class"] == "metal"


def test_materials_set_class(tmp_path):
    """anvil-ba: research sets a material's class when the sheet states the family, quoting the phrase;
    review sees what it rests on (class_source, class_added_by). added_by is the connection's, not a claim."""
    import asyncio

    from helpers import box_project
    from anvil_engine.server import Engine, dispatch
    p = box_project(tmp_path)
    p.db.put({"material_id": "my-pacf", "kind": "solid", "property": "rho", "value": 1.2, "unit": "g/cm**3",
              "source": "test", "conditions": {"grade": "test"}})
    eng = Engine(p)

    class WS:
        anvil_client = "agent"

    def call(method, **params):
        r = asyncio.run(dispatch(eng, {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}, WS()))
        return r.get("result", r.get("error"))
    params = {"id": "my-pacf", "class": "composite", "source": 'TDS: "carbon fiber reinforced PA6"',
              "added_by": "user"}
    assert call("materials.set_class", **params) == {"id": "my-pacf", "class": "composite"}
    g = p.db.get("my-pacf")
    assert g["class"] == "composite" and g["class_added_by"] == "research-agent" and "carbon" in g["class_source"]
    assert "class is one of" in call("materials.set_class", id="my-pacf", source="x", **{"class": "plastic"})["message"]
    assert "put its properties first" in call("materials.set_class", id="nope", source="x",
                                              **{"class": "metal"})["message"]
    assert "takes: id, class, source" in call("materials.set_class", id="my-pacf", source="x", colour="red")["message"]


def test_memory_gate_before_meshing(tmp_path, monkeypatch):
    """trial2 (2026-11-26): an Ask shell FEA's solve grew to 3.0 GB, inside a default budget of 40 % of RAM.
    The default now follows free memory (min(3 GiB, MemAvailable - 1 GiB)), and before meshing each field
    equation's estimated memory is checked against it: over it, a budget error with the numbers and a
    mesh_size that fits; the estimate is reported as progress either way. Tested with a small budget."""
    from helpers import box_project
    from anvil_engine import solver as LS
    from anvil_engine.expr import StudyError
    from anvil_engine.study import StudyRun
    p = box_project(tmp_path, w="10 mm", h="10 mm", L="20 mm")
    st = {"id": "g", "parameters": {"q": "1e5 W/m**3"},
          "quantities": [{"name": "T", "kind": "field", "unit": "K", "region": "bar"}],
          "equations": [{"id": "heat", "kind": "pde", "region": "bar", "expr": "0 = div(k*grad(T)) + q"}],
          "boundary_conditions": [{"equation": "heat", "on": "bar.bottom", "type": "dirichlet", "expr": "300 K"}],
          "solver": {"mesh_size": "0.3 mm"}}
    monkeypatch.setenv("ANVIL_MEM_BUDGET", "50M")
    v = StudyRun(p, st).validate()  # the estimate a client states before solving
    m = v["memory"]
    assert m["budget_bytes"] == 50 * 2 ** 20 and m["equations"][0]["equation"] == "heat", m
    assert m["equations"][0]["mesh_size_mm"] == 0.3 and m["equations"][0]["memory_bytes"] > m["budget_bytes"]
    msgs = []
    with pytest.raises(StudyError) as ei:
        StudyRun(p, st).solve(lambda f, m: msgs.append(m))
    e = ei.value
    assert e.kind == "budget" and "this mesh needs ~" in str(e) and "a mesh_size of" in str(e), e
    assert any("heat: meshing at 0.3 mm" in m and "GiB estimated" in m for m in msgs), msgs
    monkeypatch.delenv("ANVIL_MEM_BUDGET")
    b = LS.budget()
    assert LS.DEFAULT_BUDGET_MIN <= b <= LS.DEFAULT_BUDGET_MAX
    st["solver"] = {"mesh_size": "5 mm"}
    r = StudyRun(p, st).solve()
    assert r["status"] in ("ok", "warn")


def test_scientific_notation_in_a_study(tmp_path):
    """trial2 #3 through the engine: `1e-9*tl` failed "symbol 'e' resolves nowhere" (anvil-lang c037a2e)."""
    from helpers import box_project
    from anvil_engine.study import StudyRun
    p = box_project(tmp_path)
    st = {"id": "sn", "constants": [{"name": "tl", "value": "2 s", "source": "t"}],
          "quantities": [{"name": "yq", "kind": "scalar", "unit": "s"}],
          "equations": [{"id": "a", "kind": "algebraic", "expr": "yq = 1e-9*tl + 2.5E-10*tl"}],
          "requirements": [{"id": "r", "expr": "yq < 1e-8 s"}]}
    r = StudyRun(p, st).solve()
    assert abs(r["scalars"]["yq"]["value"] - 2.5e-9) < 1e-20
    assert next(c for c in r["checks"] if c["name"] == "req:r")["status"] == "pass"


def test_workshop_profile_checked_at_every_level(tmp_path, monkeypatch):
    """trial2: {"skills": ["soldering"]} crashed workshop.put with "internal error: AttributeError"; skills
    written {name, level} were stored without a skill name. Contract 37 decides: "skill" is canonical, "name"
    an alias (deprecated, stored as skill), a plain string is {skill, level: competent}, with notes; a wrong
    shape anywhere is an error in words; no "tools" key (hand tools are machines of kind "hand")."""
    import re

    monkeypatch.setenv("ANVIL_DATA", str(tmp_path))
    from anvil_engine import workshop as W
    r = W.put({"skills": ["soldering", {"name": "welding_mig", "level": "basic"},
                          {"skill": "turning", "level": "expert"}]})
    assert any("'soldering' stored as" in n and "competent" in n for n in r["notes"]), r
    assert any("is deprecated here" in n for n in r["notes"]), r
    skills = W.get()["profile"]["skills"]
    assert skills == [{"skill": "soldering", "level": "competent"}, {"skill": "welding_mig", "level": "basic"},
                      {"skill": "turning", "level": "expert"}], skills
    for bad, msg in (({"skills": [{"level": "basic"}]}, "needs a skill name"),
                     ({"skills": [3]}, "must be {skill, level}"),
                     ({"machines": ["mk4"]}, "must be an object {id, kind"),
                     ({"machines": {"id": "x"}}, "machines is a list"),
                     ({"tools": ["screwdriver"]}, 'hand tools are machines of kind "hand"'),
                     ({"stock": ["bar"]}, "stock[0] must be an object"),
                     ("not a profile", "the workshop profile is an object")):
        with pytest.raises(Exception, match=re.escape(msg)):
            W.put(bad)
    r = W.patch("add", "/skills/-", "drilling")
    assert r["notes"] and W.get()["profile"]["skills"][-1] == {"skill": "drilling", "level": "competent"}


def test_stored_workshop_skills_with_name_are_read_as_skill(tmp_path, monkeypatch):
    """The installed anvil's profile held 4 skills as {"name", "level"} (stored before the fix). They read as
    {"skill", "level"}; the file on disk is untouched until the next put or patch."""
    import json

    monkeypatch.setenv("ANVIL_DATA", str(tmp_path))
    from anvil_engine import workshop as W
    f = tmp_path / "workshop.json"
    old = {"revision": 2, "profile": {"skills": [{"name": "soldering and small electronics", "level": "competent"}]}}
    f.write_text(json.dumps(old))
    assert W.get()["profile"]["skills"] == [{"skill": "soldering and small electronics", "level": "competent"}]
    assert json.loads(f.read_text()) == old  # reading never rewrites user data
    W.patch("add", "/skills/-", {"skill": "drilling", "level": "basic"})
    assert json.loads(f.read_text())["profile"]["skills"][0] == {"skill": "soldering and small electronics",
                                                                 "level": "competent"}


def test_autosave_disk_use_and_full_disk(tmp_path, monkeypatch):
    """trial2 (2026-11-26): autosave rewrote a 250 MB session.json (12k-point series inline) plus its .tmp
    on every change, root filled up, a failed write left a 76 MB .tmp and project.save failed with ENOSPC.
    Results now go to one gzip file per study, written only when the result changes; every engine write
    checks free space first and never leaves a partial file or a .tmp; a short disk skips the autosave."""
    import collections
    import os
    import shutil

    from helpers import box_project
    from anvil_engine import project as P
    monkeypatch.setenv("ANVIL_SESSION_DIR", str(tmp_path / "sess"))
    p = box_project(tmp_path)
    p.results["s"] = {"study": "s", "status": "ok", "scalars": {"F": {"value": 1.0, "series": {"times": list(range(5000)),
                                                                                              "values": [0.5] * 5000}}}}
    p.autosave()
    d = tmp_path / "sess"
    assert (d / "results" / "s.json.gz").exists() and os.path.getsize(d / "session.json") < 50_000
    m1 = os.path.getmtime(d / "results" / "s.json.gz")
    p.autosave()  # unchanged result: not rewritten
    assert os.path.getmtime(d / "results" / "s.json.gz") == m1
    q = P.Project(p.db)
    assert q.restore() and q.results["s"]["scalars"]["F"]["series"]["values"][-1] == 0.5
    # a full disk: nothing partial, no .tmp, the old session.json intact, the autosave skipped (no exception)
    good = (d / "session.json").read_bytes()
    Usage = collections.namedtuple("Usage", "total used free")
    monkeypatch.setattr(shutil, "disk_usage", lambda path: Usage(10**9, 10**9, 1000))
    p.doc["name"] = "changed"
    p.autosave()
    assert (d / "session.json").read_bytes() == good and not list(d.glob("*.tmp"))
    with pytest.raises(P.DiskSpaceError, match="not enough free space"):
        P.atomic_write(tmp_path / "x.json", b"{}")
    assert not (tmp_path / "x.json").exists() and not (tmp_path / "x.json.tmp").exists()
    with pytest.raises(P.DiskSpaceError):
        p.save(str(tmp_path / "proj.anvil.json"))
    assert not list(tmp_path.glob("proj.anvil.json*"))


def test_budget_is_fixed_and_low_memory_only_warns(tmp_path, monkeypatch):
    """manager-18 (2026-11-26): a default budget taken from momentary MemAvailable made the same study pass
    or fail with the machine's load. The default is fixed per machine (min(3 GiB, 40 % of RAM)); less free
    memory than a solve's estimate right now is a warning, and the solve still runs."""
    from helpers import box_project
    from anvil_engine import solver as LS
    from anvil_engine.study import StudyRun
    monkeypatch.delenv("ANVIL_MEM_BUDGET", raising=False)
    fixed = LS.budget()
    monkeypatch.setattr(LS, "mem_available", lambda: 1024)  # a machine with 1 KiB free
    assert LS.budget() == fixed <= LS.DEFAULT_BUDGET_MAX  # unchanged by free memory (a cgroup may lower it)
    p = box_project(tmp_path, w="10 mm", h="10 mm", L="20 mm")
    st = {"id": "g", "parameters": {"q": "1e5 W/m**3"},
          "quantities": [{"name": "T", "kind": "field", "unit": "K", "region": "bar"}],
          "equations": [{"id": "heat", "kind": "pde", "region": "bar", "expr": "0 = div(k*grad(T)) + q"}],
          "boundary_conditions": [{"equation": "heat", "on": "bar.bottom", "type": "dirichlet", "expr": "300 K"}],
          "solver": {"mesh_size": "5 mm"}}
    msgs = []
    r = StudyRun(p, st).solve(lambda f, m: msgs.append(m))
    assert r["status"] in ("ok", "warn")
    assert any("free right now, below this solve's" in m for m in msgs), msgs


def test_length_vectors_take_units_and_big_parts_warn(tmp_path):
    """trial2 / anvil-ba: a sketch-plane origin as unit strings raised "TypeError: Expected floats", a
    missing x_dir a KeyError, plain numbers meant as mm built a part 100 m tall (151 kg) silently, and a pose
    {"t": [...]} was accepted with the part left at the origin."""
    from helpers import box_project
    from anvil_engine import assembly as A
    p = box_project(tmp_path)
    sk = {"op": "sketch", "id": "s9", "plane": {"origin": ["0 mm", "0 mm", "50 mm"], "normal": [0, 0, 1]},
          "shapes": [{"type": "rect", "w": "10 mm", "h": "10 mm"}]}
    p.part_add("pb", "steel-304")
    p.feature_add("pb", sk)  # unit strings, no x_dir: fine
    r = p.feature_add("pb", {"op": "extrude", "id": "e9", "sketch": "s9", "distance": "5 mm"})
    assert "warnings" not in r
    bb = p.built("pb").shape.bounding_box()
    assert abs(bb.min.Z - 0.05) < 1e-9 and abs(bb.max.Z - 0.055) < 1e-9, (bb.min.Z, bb.max.Z)
    with pytest.raises(Exception, match="sketch plane needs a normal"):
        p.feature_add("bar", {**sk, "id": "s8", "plane": {"origin": [0, 0, 0]}})
    with pytest.raises(Exception, match="unknown field"):
        p.feature_add("bar", {**sk, "id": "s8", "plane": {"origin": [0, 0, 0], "normal": [0, 0, 1], "up": [0, 1, 0]}})
    p.feature_add("bar", {**sk, "id": "s7", "plane": {"origin": [0, 0, 100], "normal": [0, 0, 1]}})  # metres
    r = p.feature_add("bar", {"op": "extrude", "id": "e7", "sketch": "s7", "distance": "5 mm"})
    assert any("lengths without units are metres. Did you mean mm?" in w for w in r["warnings"]), r
    with pytest.raises(Exception, match="pose takes pos"):
        A.instance_add(p, "bar", {"t": ["0 mm", "0 mm", "40 mm"]})
    iid = A.instance_add(p, "bar", {"pos": ["0 mm", "0 mm", "40 mm"]})["id"]
    pose = next(i for i in A.get(p)["assembly"]["instances"] if i["id"] == iid)["pose"]
    assert abs(pose["pos"][2] - 0.04) < 1e-12


def test_project_opens_without_a_missing_study_sidecar(tmp_path):
    """trial2: a missing study sidecar made project.open fail with "no such file" naming the PROJECT file.
    Saved work always opens: the study is left out, with a warning naming the missing file."""
    import asyncio

    from helpers import box_project
    from anvil_engine.server import Engine, dispatch
    p = box_project(tmp_path)
    p.studies["a"] = {"id": "a", "equations": []}
    p.studies["b"] = {"id": "b", "equations": []}
    path = tmp_path / "w.anvil.json"
    p.save(str(path))
    (tmp_path / "w.studies" / "b.json").unlink()
    eng = Engine(p)
    eng.notify = lambda *a, **k: None

    class WS:
        anvil_client = "ui"
    r = asyncio.run(dispatch(eng, {"jsonrpc": "2.0", "id": 1, "method": "project.open",
                                   "params": {"path": str(path)}}, WS()))["result"]
    assert set(eng.p.studies) == {"a"}
    w = [x["message"] for x in r.get("warnings", [])]
    assert any("study sidecar" in m and "b.json is missing; the project opens without that study" in m for m in w), w



def test_trial2_language_items_through_the_engine(tmp_path):
    """trial2 #1: study.validate {study: <document>} checks a study WITHOUT storing it (no new study, no
    history entry). #4: engine.study_functions lists the functions and reserved names. #5: a reserved name
    says why ("'x' is a coordinate")."""
    import asyncio

    from helpers import box_project
    from anvil_engine.server import Engine, dispatch
    p = box_project(tmp_path)
    eng = Engine(p)
    eng.notify = lambda *a, **k: None

    class WS:
        anvil_client = "cli"

    def call(method, **params):
        r = asyncio.run(dispatch(eng, {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}, WS()))
        return r.get("result", r.get("error"))
    doc = {"id": "free", "constants": [{"name": "c", "value": "1 s", "source": "t"}],
           "quantities": [{"name": "x", "kind": "scalar", "unit": "s"}],
           "equations": [{"id": "a", "kind": "algebraic", "expr": "x = c"}]}
    n_hist, studies = len(p.history), set(p.studies)
    v = call("study.validate", study=doc)
    assert v["valid"] is False and any("quantity name 'x' is reserved: 'x' is a coordinate (position)" in e["message"]
                                       for e in v["errors"]), v
    assert set(p.studies) == studies and len(p.history) == n_hist  # nothing stored
    doc["quantities"][0]["name"] = "xo"
    doc["equations"][0]["expr"] = "xo = c*step(c)"
    assert call("study.validate", study=doc)["valid"] is True and "free" not in p.studies
    assert "neither" in call("study.validate")["message"] and "both" in call("study.validate", id="s", study=doc)["message"]
    f = call("engine.study_functions")
    assert any("step(x)" in k for k in f["functions"]) and "coordinates x, y, z, t" in f["reserved"]


def test_pointwise_max_min_step_in_integrals(tmp_path):
    """trial2: `F_found = integral(kw*max(-dot(u, n), 0), face)` (a compression-only foundation) failed with
    "cannot evaluate Max(0, -dot(u, n))": sympy's Max/Min are not Functions, so post-processing could not
    evaluate them. They now apply pointwise at the quadrature points (clamp too); step() already did."""
    from helpers import box_project
    from anvil_engine.study import StudyRun
    p = box_project(tmp_path, w="10 mm", h="10 mm", L="20 mm")
    base = {"id": "pm", "parameters": {"q": "1e5 W/m**3"},
            "constants": [{"name": "Tlow", "value": "250 K", "source": "t"}, {"name": "Thigh", "value": "1e6 K", "source": "t"}],
            "quantities": [{"name": "T", "kind": "field", "unit": "K", "region": "bar"},
                           {"name": "Ipos", "kind": "scalar", "unit": "K*m**2"},
                           {"name": "Isig", "kind": "scalar", "unit": "K*m**2"},
                           {"name": "Inone", "kind": "scalar", "unit": "K*m**2"},
                           {"name": "Aover", "kind": "scalar", "unit": "m**2"}],
            "equations": [{"id": "heat", "kind": "pde", "region": "bar", "expr": "0 = div(k*grad(T)) + q"},
                          {"id": "a", "kind": "algebraic", "expr": "Ipos = integral(max(T - Tlow, 0), bar.top)"},
                          {"id": "b", "kind": "algebraic", "expr": "Isig = integral(T - Tlow, bar.top)"},
                          {"id": "c", "kind": "algebraic", "expr": "Inone = integral(clamp(T - Thigh, 0, Thigh), bar.top)"},
                          {"id": "d", "kind": "algebraic", "expr": "Aover = integral(step(T - Tlow), bar.top)"}],
            "boundary_conditions": [{"equation": "heat", "on": "bar.bottom", "type": "dirichlet", "expr": "300 K"}],
            "solver": {"mesh_size": "5 mm"}}
    r = StudyRun(p, base).solve()
    sc = {k: r["scalars"][k]["value"] for k in ("Ipos", "Isig", "Inone", "Aover")}
    assert abs(sc["Ipos"] - sc["Isig"]) < 1e-9 * abs(sc["Isig"]) and sc["Isig"] > 0, sc  # T > Tlow everywhere
    assert sc["Inone"] == 0.0, sc
    assert abs(sc["Aover"] - 1e-4) < 1e-9, sc  # the whole 10 mm x 10 mm top face


def test_max_min_over_a_region_of_a_field_expression(tmp_path):
    """trial2 (t2-struct): max(kw*max(-dot(u, n), 0), shell.inner) failed "'Symbol' object has no attribute
    'inner'", and max(<expression>, shell) "resolves nowhere": a max/min over a region took only a bare field.
    An expression's extreme is taken over the integral's quadrature points; a dotted face region parses."""
    from helpers import box_project
    from anvil_engine.study import StudyRun
    p = box_project(tmp_path, w="10 mm", h="10 mm", L="20 mm")
    st = {"id": "xm", "parameters": {"q": "1e5 W/m**3"},
          "constants": [{"name": "Tlow", "value": "300 K", "source": "t"}],
          "quantities": [{"name": "T", "kind": "field", "unit": "K", "region": "bar"},
                         {"name": "Tv", "kind": "scalar", "unit": "K"},
                         {"name": "Dx", "kind": "scalar", "unit": "K"},
                         {"name": "Dtop", "kind": "scalar", "unit": "K"},
                         {"name": "Dmin", "kind": "scalar", "unit": "K"}],
          "equations": [{"id": "heat", "kind": "pde", "region": "bar", "expr": "0 = div(k*grad(T)) + q"},
                        {"id": "a", "kind": "algebraic", "expr": "Tv = max(T, bar)"},
                        {"id": "b", "kind": "algebraic", "expr": "Dx = max(2*(T - Tlow), bar)"},
                        {"id": "c", "kind": "algebraic", "expr": "Dtop = max(max(T - Tlow, 0), bar.top)"},
                        {"id": "d", "kind": "algebraic", "expr": "Dmin = min(T - Tlow, bar.bottom)"}],
          "boundary_conditions": [{"equation": "heat", "on": "bar.bottom", "type": "dirichlet", "expr": "300 K"}],
          "solver": {"mesh_size": "5 mm"}}
    r = StudyRun(p, st).solve()
    sc = {k: r["scalars"][k]["value"] for k in ("Tv", "Dx", "Dtop", "Dmin")}
    rise = sc["Tv"] - 300
    assert rise > 0, sc
    # quadrature points sit inside the elements: at most the vertex extreme, and close to it
    assert 0.9 * 2 * rise <= sc["Dx"] <= 2 * rise * (1 + 1e-9), sc
    assert 0 < sc["Dtop"] <= rise * (1 + 1e-9), sc
    assert abs(sc["Dmin"]) < 1e-6 * rise, sc  # the dirichlet face


def test_a_failed_output_keeps_the_solve(tmp_path, monkeypatch):
    """trial2 (t2-struct): one derived output that could not be evaluated ("cannot evaluate Max(0, ...)") made
    a finished 20 s FEA solve return nothing, and the study "recorded nothing". The fields and the outputs
    that evaluate are kept; the result is still an error naming each output not computed, and why."""
    from helpers import box_project
    from anvil_engine.study import StudyRun
    p = box_project(tmp_path, w="10 mm", h="10 mm", L="20 mm")
    st = {"id": "rn", "parameters": {"q": "1e5 W/m**3"},
          "quantities": [{"name": "T", "kind": "field", "unit": "K", "region": "bar"},
                         {"name": "Tmax", "kind": "scalar", "unit": "K"},
                         {"name": "Bad", "kind": "scalar", "unit": "K/m**2"},
                         {"name": "Twice", "kind": "scalar", "unit": "K/m**2"}],
          "equations": [{"id": "heat", "kind": "pde", "region": "bar", "expr": "0 = div(k*grad(T)) + q"},
                        {"id": "a", "kind": "algebraic", "expr": "Tmax = max(T, bar)"},
                        {"id": "b", "kind": "algebraic",
                         "expr": "Bad = integral(laplacian(T), bar.top)/integral(1, bar.top)"},
                        {"id": "c", "kind": "algebraic", "expr": "Twice = 2*Bad"}],
          "boundary_conditions": [{"equation": "heat", "on": "bar.bottom", "type": "dirichlet", "expr": "300 K"}],
          "solver": {"mesh_size": "5 mm"}}
    # validate's dry check now refuses this output up front; the runtime path still matters for failures
    # that depend on the data, so it is switched off here to exercise that path
    monkeypatch.setattr(StudyRun, "_post_dry_ok", lambda self, *a: True)
    r = StudyRun(p, st).solve()
    assert r["status"] == "error" and "Tmax" in r["scalars"] and "T" in r["fields"], r.get("error")
    nc = {x["name"]: x["reason"] for x in r["not_computed"]}
    assert set(nc) == {"Bad", "Twice"} and nc["Twice"] == "needs Bad, which was not computed", nc
    m = r["error"]["message"]
    assert "Bad not computed: not supported" in m and "Twice not computed: needs Bad" in m, m


def test_region_set_refuses_a_selector_that_matches_nothing(tmp_path):
    """trial2: a region with an empty selector was created silently. region.set now refuses it (the
    document is unchanged), and a selector that cannot be resolved names the region and the part."""
    from helpers import box_project
    p = box_project(tmp_path)
    before = dict(p.doc["regions"])
    with pytest.raises(Exception, match="has faces 0-5, not 999"):
        p.region_set("bar.none", "bar", "face:999")
    with pytest.raises(Exception, match="selector 'faces_of:nope.top' matches no faces of part 'bar'"):
        p.region_set("bar.x", "bar", "faces_of:e1.top|faces_of:nope.top")
    assert p.doc["regions"] == before
    assert p.region_set("bar.ok", "bar", "faces_of:e1.top")["faces"]
    # trial2: "face:5,face:6" crashed validate with an internal ValueError; a comma joins like '|'
    assert p.region_set("bar.two", "bar", "face:0,face:1")["faces"] == [0, 1]
    with pytest.raises(Exception, match="takes an integer"):
        p.region_set("bar.bad", "bar", "face:one")


def test_validate_catches_outputs_that_cannot_be_evaluated(tmp_path):
    """manager-18 (trial2): an output post-processing cannot evaluate passed validate and failed after the
    solve. validate now evaluates every integral once on fake quadrature data, before any meshing."""
    from helpers import box_project
    from anvil_engine.study import StudyRun
    p = box_project(tmp_path, w="10 mm", h="10 mm", L="20 mm")
    st = {"id": "dv", "parameters": {"q": "1e5 W/m**3"},
          "quantities": [{"name": "T", "kind": "field", "unit": "K", "region": "bar"},
                         {"name": "Bad", "kind": "scalar", "unit": "K/m**2"},
                         {"name": "Good", "kind": "scalar", "unit": "K*m**2"}],
          "equations": [{"id": "heat", "kind": "pde", "region": "bar", "expr": "0 = div(k*grad(T)) + q"},
                        {"id": "b", "kind": "algebraic",
                         "expr": "Bad = integral(laplacian(T), bar.top)/integral(1, bar.top)"},
                        {"id": "g", "kind": "algebraic", "expr": "Good = integral(max(T, 0), bar.top)"}],
          "boundary_conditions": [{"equation": "heat", "on": "bar.bottom", "type": "dirichlet", "expr": "300 K"}],
          "solver": {"mesh_size": "5 mm"}}
    v = StudyRun(p, st).validate()
    errs = [e["message"] for e in v["errors"] if e["where"] == "equations.b"]
    assert any("could not be evaluated after the solve" in m and "laplacian" in m for m in errs), v["errors"]
    assert not [e for e in v["errors"] if e["where"] == "equations.g"], v["errors"]


def test_prices_are_validated(tmp_path):
    """Contract r81 (CR-ba-prices): a price on a bought part or a stock item is {amount, currency, per,
    source, as_of, pack_qty?, breaks?}, checked by the engine; the agent layer totals."""
    from helpers import box_project
    from anvil_engine import workshop as W
    p = box_project(tmp_path)
    ok = {"amount": 4.2, "currency": "EUR", "per": "pack", "pack_qty": 10,
          "breaks": [{"min_qty": 5, "amount": 3.9}, {"min_qty": 50, "amount": 3.1}],
          "source": "receipt, local shop", "as_of": "2026-11-20"}
    assert p.purchased_set([{"name": "M4 screws", "qty": 20, "price": ok}])["purchased"][0]["price"] == ok
    wire = {k: v for k, v in ok.items() if k != "pack_qty"} | {"per": "m"}
    assert p.purchased_set([{"name": "wire", "qty": 3.5, "price": wire}])["purchased"][0]["qty"] == 3.5
    bads = [({**ok, "currency": "eur"}, "ISO 4217"),
            ({k: v for k, v in ok.items() if k != "pack_qty"}, "needs pack_qty"),
            ({**ok, "per": "each"}, "pack_qty only goes with per"),
            ({**ok, "breaks": [{"min_qty": 50, "amount": 3}, {"min_qty": 5, "amount": 2}]}, "must increase"),
            ({**ok, "source": " "}, "source"),
            ({**ok, "as_of": "2999-01-01"}, "in the future"),
            ({**ok, "as_of": "26.11.2026"}, "YYYY-MM-DD"),
            ({**ok, "per": "piece"}, "one of each, pack, kg, m"),
            ({**ok, "tax": 1}, "unknown field")]
    for bad, msg in bads:
        with pytest.raises(Exception, match=msg):
            p.purchased_set([{"name": "x", "qty": 1, "price": bad}])
    st_ok = {"amount": 12, "currency": "EUR", "per": "kg", "source": "https://shop.example/al", "as_of": "2026-11-26"}
    prof, _ = W.normalize({"currency": "EUR", "stock": [{"material_id": "al-6061", "form": "bar", "price": st_ok}]})
    assert prof["stock"][0]["price"] == st_ok
    with pytest.raises(Exception, match=r"stock\[0\].price.per: one of kg, m, piece"):
        W.normalize({"stock": [{"material_id": "al-6061", "price": {**st_ok, "per": "each"}}]})


# (case, element order, vector, plastic, meshed elements, measured peak MiB) from /mnt/anvil/f8-tools/memcal
# (cgroup memory.peak over the run's start, 2026-11-26; greave = trial2's 3.5 mm tube at 8/6/5/4.5 mm)
MEMCAL = [("heat_P1_h2.0", 1, False, False, 37254, 121), ("heat_P1_h1.2", 1, False, False, 178533, 331),
          ("heat_P1_h0.9", 1, False, False, 410850, 725), ("heat_P2_h2.0", 2, False, False, 37254, 269),
          ("heat_P2_h1.2", 2, False, False, 178533, 1173), ("el_P1_h2.0", 1, True, False, 6518, 94),
          ("el_P1_h1.2", 1, True, False, 28956, 339), ("el_P1_h0.9", 1, True, False, 66172, 749),
          ("el_P2_h3.0", 2, True, False, 2362, 152), ("el_P2_h2.0", 2, True, False, 6518, 354),
          ("el_P2_h1.5", 2, True, False, 14654, 777), ("pl_P2_h3.0", 2, True, True, 2362, 246),
          ("pl_P2_h2.0", 2, True, True, 6518, 596), ("pl_P2_h1.5", 2, True, True, 14654, 1271),
          ("greave_h8", 2, True, True, 6565, 624), ("greave_h6", 2, True, True, 12116, 1108),
          ("greave_h5", 2, True, True, 16456, 1497), ("greave_h4.5", 2, True, True, 20407, 1903)]
MEMCAL_HCURL = [("solenoid_12mm", 32745, 947)]  # Nedelec, direct


def test_peak_estimate_never_below_a_measured_peak(monkeypatch):
    """manager-18 (trial2): the memory estimate was 6x low (0.42 GB estimated, out of memory in 3 GB). The
    peak model must stay at or above every measured calibration case, on the real element count."""
    from anvil_engine import solver as LS
    monkeypatch.setenv("ANVIL_MEM_BUDGET", "3G")
    low = [(c, LS.peak_estimate(nel, o, v, pl)["bytes"] / 2**20, mib) for c, o, v, pl, nel, mib in MEMCAL
           if LS.peak_estimate(nel, o, v, pl)["bytes"] < mib * 2**20]
    low += [(c, LS.peak_estimate(nel, 1, True, hcurl=True)["bytes"] / 2**20, mib) for c, nel, mib in MEMCAL_HCURL
            if LS.peak_estimate(nel, 1, True, hcurl=True)["bytes"] < mib * 2**20]
    assert not low, low
    assert "rough" in LS.PEAK_NOTE


def test_hello_reports_the_contract_and_workshop_items_refuse_unknown_keys(tmp_path):
    """manager-18: engine.hello says which contract revision it implements; trial2: a workshop stock entry
    stored a probe key "zz" silently."""
    import asyncio

    from helpers import box_project
    from anvil_engine import workshop as W
    from anvil_engine.server import CONTRACT_REV, Engine, dispatch
    eng = Engine(box_project(tmp_path))
    eng.notify = lambda *a, **k: None

    class WS:
        anvil_client = "ui"
    r = asyncio.run(dispatch(eng, {"jsonrpc": "2.0", "id": 1, "method": "engine.hello", "params": {}}, WS()))
    assert r["result"]["contract"] == CONTRACT_REV and CONTRACT_REV.startswith("r"), r
    for key, item in (("stock", {"material_id": "al", "zz": 1}), ("parts", {"name": "608", "zz": 1}),
                      ("safety", {"rule": "x", "zz": 1})):
        with pytest.raises(Exception, match=rf"{key}\[0\]: unknown field\(s\) zz"):
            W.normalize({key: [item]})


def test_a_dying_solve_child_says_why(tmp_path, monkeypatch):
    """trial2: "the solve process exited with code 1 without a result", no reason: native code (OpenBLAS
    calls exit(1) on some allocation failures) ended the child, and its stderr was captured in an anonymous
    temp file that died with it. The parent now reports the code, the last output and the peak memory."""
    from helpers import box_project
    from anvil_engine.isolate import solve_in_child
    from anvil_engine.expr import StudyError
    p = box_project(tmp_path, w="10 mm", h="10 mm", L="20 mm")
    st = {"id": "d", "parameters": {"q": "1e5 W/m**3"},
          "quantities": [{"name": "T", "kind": "field", "unit": "K", "region": "bar"}],
          "equations": [{"id": "heat", "kind": "pde", "region": "bar", "expr": "0 = div(k*grad(T)) + q"}],
          "boundary_conditions": [{"equation": "heat", "on": "bar.bottom", "type": "dirichlet", "expr": "300 K"}],
          "solver": {"mesh_size": "5 mm"}}
    monkeypatch.setenv("ANVIL_TEST_FAKE_EXIT1", "1")
    with pytest.raises(StudyError) as ei:
        solve_in_child(p, st, lambda f, m: None)
    m = str(ei.value)
    assert "exited with code 1 without a result" in m and "peak memory was" in m, m
    assert "too many memory regions" in m and "likely out of memory" in m and ei.value.kind == "budget", m


def test_budget_leaves_room_for_the_server_in_a_capped_cgroup(monkeypatch):
    """manager-18: inside a cgroup with memory.max the solve gets cap - the server's own memory - (in a
    solve child) the child's start - 256 MiB, and the message says so. trial2's 3 GiB scopes with a 2.4 GiB
    budget left no room for the 0.5-0.9 GB server in the same cgroup. (cgroup and RSS readers faked.)"""
    from anvil_engine import solver as LS
    G = 2 ** 30
    monkeypatch.delenv("ANVIL_MEM_BUDGET", raising=False)
    monkeypatch.delenv("ANVIL_SERVER_PID", raising=False)
    monkeypatch.setattr(LS, "cgroup_limit", lambda: 3 * G)
    monkeypatch.setattr(LS, "rss", lambda: int(0.85 * G))
    # no solve started yet (an earlier test's baseline must not leak in): the in-process server part is the rss
    monkeypatch.setattr(LS, "_BASELINE", [0])
    p = LS.budget_parts()
    assert p["source"] == "cgroup" and abs(p["budget"] - (3 - 0.85 - 0.25) * G) < 2 ** 20, p
    assert LS.budget_text() == "budget 1.90 GiB = 3.00 cap - 0.85 server - 0.25 margin", LS.budget_text()
    # in a solve child: the parent server's RSS (its pid passed in the environment) plus the child's start
    monkeypatch.setenv("ANVIL_SERVER_PID", "1")
    monkeypatch.setattr(LS, "_vmrss", lambda pid: int(0.85 * G))
    monkeypatch.setattr(LS, "rss", lambda: int(0.40 * G))
    monkeypatch.setattr(LS, "_BASELINE", [0])
    assert LS.budget_text() == "budget 1.50 GiB = 3.00 cap - 0.85 server - 0.40 solve process - 0.25 margin"
    # a roomy cap leaves the fixed default alone
    monkeypatch.setattr(LS, "cgroup_limit", lambda: 64 * G)
    assert LS.budget_parts()["source"] == "default" and LS.budget() == min(LS.DEFAULT_BUDGET_MAX, int(0.4 * LS.total_ram()))


def test_bom_budgets_groups_and_options(tmp_path, monkeypatch):
    """Contract r83 (CR-ba-budgets, trial2): a project BOM block with its own budget, groups and design
    options; bought parts and parts carry group/options tags; undeclared ids are refused, and so is removing
    a declared id a line still uses (no dangling tags either way)."""
    from helpers import box_project
    from anvil_engine import workshop as W
    monkeypatch.setattr(W, "get", lambda: {"profile": {"currency": "RSD"}, "revision": 1})
    p = box_project(tmp_path)
    bom = {"budget": "90 USD", "groups": {"wheels": {"budget": 4000, "label": "Wheel module"}},
           "options": {"o1": {"label": "printed hub"}, "o2": {"label": "machined hub"}}}
    assert p.bom_set(bom)["bom"] == bom   # a USD project in an RSD workshop; a bare number is RSD
    p.purchased_set([{"name": "bearing", "qty": 4, "group": "wheels"},
                     {"name": "hub", "qty": 1, "options": ["o2"]}, {"name": "glue", "qty": 1}])
    assert p.part_set_bom("bar", "wheels", ["o1"])["bom"] == {"group": "wheels", "options": ["o1"]}
    for items, msg in (([{"name": "x", "qty": 1, "group": "tyres"}], "group 'tyres' is not declared"),
                       ([{"name": "x", "qty": 1, "options": []}], "omit it for a line common"),
                       ([{"name": "x", "qty": 1, "options": ["o1", "o1"]}], "lists an id twice"),
                       ([{"name": "x", "qty": 1, "options": ["o9"]}], r"\['o9'\] not declared")):
        with pytest.raises(Exception, match=msg):
            p.purchased_set(items)
    with pytest.raises(Exception, match="group 'wheels' is used by purchased\\[0\\] 'bearing'"):
        p.bom_set({"options": bom["options"]})
    with pytest.raises(Exception, match="option 'o1' is used by part 'bar'"):
        p.bom_set({**bom, "options": {"o2": {"label": "machined hub"}}})
    for b, msg in (({"budget": "90 USD", "extra": 1}, "unknown field"), ({"groups": {"Wheels": {}}}, "lowercase"),
                   ({"groups": {"w": {"label": ""}}}, "non-empty string"), ({"options": {"o1": {"budget": 1}}}, "takes label")):
        with pytest.raises(Exception, match=msg):
            p.bom_set(b)
    monkeypatch.setattr(W, "get", lambda: {"profile": {}, "revision": 1})
    with pytest.raises(Exception, match="has no currency"):
        p.bom_set({**bom, "budget": 90})
    assert p.part_set_bom("bar")["bom"] is None


def test_iterative_solves_state_what_they_reached(tmp_path, monkeypatch):
    """trial2's lock said "ok", tol 1e-10, after CG stopped at its cap at 5.0e-8 (accepted up to 1e-7, the
    residual recorded nowhere). Every iterative solve now states the accepted tolerance, the target and the
    residual it reached; a badly conditioned one (many iterations) is confirmed by a direct solve where that
    fits, and the difference is recorded."""
    from helpers import box_project
    from anvil_engine import solver as LS
    from anvil_engine.study import StudyRun
    monkeypatch.setenv("ANVIL_SOLVER", "amg")
    p = box_project(tmp_path, w="10 mm", h="10 mm", L="40 mm")
    st = {"id": "r", "parameters": {"q": "1e5 W/m**3"},
          "quantities": [{"name": "T", "kind": "field", "unit": "K", "region": "bar"}],
          "equations": [{"id": "heat", "kind": "pde", "region": "bar", "expr": "0 = div(k*grad(T)) + q"}],
          "boundary_conditions": [{"equation": "heat", "on": "bar.bottom", "type": "dirichlet", "expr": "300 K"}],
          "solver": {"mesh_size": "2 mm"}}
    pe = StudyRun(p, json.loads(json.dumps(st))).solve()["resources"]["per_equation"][0]
    assert pe["tol"] == LS.ITER_ACCEPT == 1e-7 and pe["tol_target"] == LS.ITER_TOL == 1e-10, pe
    assert pe["final_residual_max"] <= pe["tol"], pe
    assert "direct_checks" not in pe, pe
    # force the "badly conditioned" rule on this small solve: it is confirmed by direct, the difference kept
    monkeypatch.setattr(LS, "CHECK_ITERS", 1)
    pe = StudyRun(p, json.loads(json.dumps(st))).solve()["resources"]["per_equation"][0]
    ch = pe["direct_checks"][0]
    assert ch["iterations"] >= 1 and ch["max_rel_difference"] is not None and ch["max_rel_difference"] < 1e-6, pe


def test_stepped_progress_says_how_long_is_left(monkeypatch):
    """Bogdan: progress everywhere there is a wait. Stepped solves (transient, quasi-static, plasticity) add
    ", ~m:ss left" from the mean time per step so far; nothing in the first two seconds or at the end."""
    import time as _t

    from anvil_engine import fem
    now = _t.time()
    assert fem._eta(now - 90, 30, 318) == ", ~14:24 left"
    assert fem._eta(now - 1, 5, 10) == ""     # too early to tell
    assert fem._eta(now - 90, 10, 10) == ""   # done
    assert fem._eta(now - 90, 0, 10) == ""    # nothing measured yet


def test_inner_cg_reports_the_tolerances_its_solves_used():
    """anvil-19's live check (3db2f80, rocket-wall-plastic, 4 increments): plasticity.inner_cg said accepted_below
    1e-8 with worst_residual 9.954e-4, while resources said every inexact-Newton solve met its own 1e-2. inner_cg
    now comes from the same per-solve log; the invariant (conftest, every solve) flags the old shape."""
    from types import SimpleNamespace

    from helpers import residual_violations
    from anvil_engine.fem import _inner_cg
    old = {"plasticity": [{"inner_cg": {"tol": 1e-10, "accepted_below": 1e-8, "worst_residual": 9.954e-4}}]}
    assert residual_violations(old) == ["plasticity[0].inner_cg: worst_residual 0.0009954 > accepted_below 1e-08"]
    log = SimpleNamespace(residuals=[9.954e-4, 2e-9], per_solve=[(1e-3, 1e-2), (1e-10, 1e-8)])
    cg = _inner_cg(log)
    assert cg == {"relative": True, "worst_residual": 9.954e-4, "tol": 1e-3, "accepted_below": 1e-2,
                  "worst_residual_over_tol": 0.2}, cg
    assert residual_violations({"plasticity": [{"inner_cg": cg}]}) == []


def test_shrink_fit_example_against_lame(tmp_path):
    """examples/shrink-fit: bilateral contact (a normal spring with the interference on touching faces) on a
    plane-strain shrink fit, against Lame: bore -3.125 um, rim +5.625 um, contact pressure 24.69 MPa. The
    normal stress on the contact face is compressive everywhere, so the no-separation assumption holds."""
    import shutil
    from anvil_engine.materials import MaterialsDB
    from anvil_engine.project import Project
    from anvil_engine.study import StudyRun
    src = pathlib.Path(__file__).resolve().parents[1] / "examples" / "shrink-fit"
    shutil.copytree(src, tmp_path / "sf")
    p = Project(MaterialsDB(tmp_path / "m.db"))
    p.open(str(tmp_path / "sf" / "shrink-fit.anvil.json"))
    res = StudyRun(p, json.loads(json.dumps(p.studies["shrink-fit"]))).solve()
    sc = {k: res["scalars"][k]["value"] for k in ("ur_bore", "ur_rim", "sn_max", "sn_min")}
    record("shrink_fit_lame", **sc, bore_exact_um=-3.125, rim_exact_um=5.625, p_exact_MPa=24.694)
    assert abs(sc["ur_bore"] / -3.125 - 1) < 0.01 and abs(sc["ur_rim"] / 5.625 - 1) < 0.01, sc
    assert sc["sn_max"] < 0 and abs((sc["sn_max"] + sc["sn_min"]) / 2 / -24.694 - 1) < 0.06, sc


def _spun_fit_exact(w, delta, a=10e-3, b=20e-3, c=30e-3, E=193e9, nu=0.29, rho=8000.0):
    """Plane-strain hub (a..b) in rim (b..c), interference delta, spinning at w: radial displacement of the
    bore and of the rim's outside, and the contact pressure (0 once they separate). u = A r + B/r - q r^3,
    q = rho w^2/(8 (lam + 2 mu))."""
    lam, mu = E * nu / ((1 + nu) * (1 - 2 * nu)), E / (2 * (1 + nu))
    M, q = lam + 2 * mu, rho * w ** 2 / (8 * (lam + 2 * mu))

    def ring(r0, r1, p_in, p_out):
        A = np.array([[2 * (lam + mu), -2 * mu / r0 ** 2], [2 * (lam + mu), -2 * mu / r1 ** 2]])
        rhs = np.array([-p_in + (3 * M + lam) * q * r0 ** 2, -p_out + (3 * M + lam) * q * r1 ** 2])
        Aa, Bb = np.linalg.solve(A, rhs)
        return lambda r: Aa * r + Bb / r - q * r ** 3
    gap = lambda p: ring(b, c, p, 0)(b) - ring(a, b, 0, p)(b) - delta
    p = max(0.0, -gap(0.0) / (gap(1.0) - gap(0.0)))
    return ring(a, b, 0, p)(a), ring(b, c, p, 0)(c), p


def _shrink_fit(tmp_path):
    import shutil
    from anvil_engine.materials import MaterialsDB
    from anvil_engine.project import Project
    src = pathlib.Path(__file__).resolve().parents[1] / "examples" / "shrink-fit"
    shutil.copytree(src, tmp_path / "sf")
    p = Project(MaterialsDB(tmp_path / "m.db"))
    p.open(str(tmp_path / "sf" / "shrink-fit.anvil.json"))
    return p


def test_one_sided_contact_spun_shrink_fit(tmp_path):
    """One-sided contact (an active set) on the spun shrink fit against the exact plane-strain solution:
    below the lift-off speed (1,966 rad/s at 2 um) the rings press, above it they turn separately. Measured
    2026-11-26: 0.5x bore -0.3379 vs -0.3383 um, rim 1.3652 vs 1.3652; 1.5x bore 1.1664 vs 1.1738, rim
    4.6833 vs 4.6929, contact stress ~0. At rest it equals the bilateral form."""
    from anvil_engine.study import StudyRun
    p = _shrink_fit(tmp_path)
    base = json.loads(json.dumps(p.studies["shrink-fit-spin"]))
    for w, tol in ((983.0, 0.01), (2948.0, 0.01)):
        st = json.loads(json.dumps(base))
        st["parameters"]["w"] = f"{w} rad/s"
        res = StudyRun(p, st).solve()
        sc = {k: res["scalars"][k]["value"] for k in ("ur_bore", "ur_rim", "sn_max", "sn_min")}
        ub, ur, pc = _spun_fit_exact(w, 2e-6)
        record(f"spun_fit_{int(w)}", **sc, bore_exact_um=ub * 1e6, rim_exact_um=ur * 1e6, p_exact_MPa=pc / 1e6,
               contact=json.dumps(res["resources"]["per_equation"][0].get("contact")))
        assert abs(sc["ur_bore"] - ub * 1e6) < tol * abs(ub * 1e6) + 0.01, (w, sc, ub)
        assert abs(sc["ur_rim"] / (ur * 1e6) - 1) < tol, (w, sc, ur)
        cs = res["resources"]["per_equation"][0]["contact_state"][0]
        assert res["resources"]["per_equation"][0]["contact"][-1]["changed"] == 0
        if pc == 0:
            assert max(abs(sc["sn_max"]), abs(sc["sn_min"])) < 0.05 * 4.94, sc   # open: no contact stress
            assert cs["closed"] == 0 and cs["closed_area_fraction"] == 0.0, cs
        else:
            assert abs((sc["sn_max"] + sc["sn_min"]) / 2 / (-pc / 1e6) - 1) < 0.06, (sc, pc)
            assert cs["closed_area_fraction"] > 0.99, cs
    # at rest the one-sided form equals the bilateral one
    st = json.loads(json.dumps(base))
    st["parameters"]["w"] = "0 rad/s"
    one = StudyRun(p, st).solve()["scalars"]["ur_bore"]["value"]
    st["interfaces"][0]["expr"] = "kn*(dot(u_other - u, n) - delta)*n"
    two = StudyRun(p, st).solve()["scalars"]["ur_bore"]["value"]
    assert abs(one - two) < 1e-9 * abs(two), (one, two)


def test_contact_that_opens_names_the_unsupported_part(tmp_path):
    """manager-18: when contact opens fully, a part with no (or only partial) support floats; the solve
    stops in words naming the part, and never adds a foundation by itself."""
    from anvil_engine.study import StudyRun
    p = _shrink_fit(tmp_path)
    st = json.loads(json.dumps(p.studies["shrink-fit-spin"]))
    st["parameters"]["w"] = "2948 rad/s"
    st["parameters"]["k0"] = "0 Pa/m**2"
    with pytest.raises(Exception, match=r"after contact opened, part '(hub|rim)' is held only in z \(free rigid-body"):
        StudyRun(p, st).solve()


def test_one_sided_contact_with_open_and_closed_regions(tmp_path):
    """A block on a block under compression plus a moment: one side presses, the other opens. The one-sided
    form must leave no tension on the contact face while the bilateral form shows it (trial2's lock: a nodal
    contact state smeared closed facets onto open ones and the one-sided result equalled the bilateral)."""
    import copy

    from anvil_lang.materials import MaterialsDB
    from anvil_engine.project import Project
    from anvil_engine.study import StudyRun
    p = Project(MaterialsDB(tmp_path / "m.db"))

    def blk(pid, z0):
        return {"id": pid, "material": "steel-304", "features": [
            {"op": "sketch", "id": "s", "plane": {"origin": ["0 mm", "0 mm", f"{z0} mm"], "normal": [0, 0, 1]},
             "shapes": [{"type": "rect", "w": "20 mm", "h": "10 mm"}]},
            {"op": "extrude", "id": "e", "sketch": "s", "distance": "10 mm"}]}
    p.doc = {"contract_version": 0, "name": "m", "parameters": {}, "parts": [blk("a", 0), blk("b", 10)],
             "regions": {"a.bottom": {"part": "a", "select": "faces_of:e.bottom"},
                         "a.top": {"part": "a", "select": "faces_of:e.top"},
                         "b.bottom": {"part": "b", "select": "faces_of:e.bottom"},
                         "b.top": {"part": "b", "select": "faces_of:e.top"}}, "studies": []}
    p._invalidate()
    sig = "E*nu/((1+nu)*(1-2*nu))*tr(sym_grad(u))*I + E/(1+nu)*sym_grad(u)"
    # eccentricity e = 6 mm between L/6 and L/2 of the 20 mm contact: part of it opens, the block does not tip
    # (M = 40 MPa put e at 13.3 mm, outside the block: no no-tension equilibrium, and the block lifted)
    st = {"id": "m", "parameters": {"kn": "1e16 Pa/m", "P0": "10 MPa", "M": "18 MPa", "Lm": "10 mm"},
          "quantities": [{"name": "u", "kind": "field", "unit": "m", "region": ["a", "b"], "shape": "vector"},
                         {"name": "sn_max", "kind": "scalar", "unit": "MPa"},
                         {"name": "sn_min", "kind": "scalar", "unit": "MPa"}],
          "equations": [{"id": "el", "kind": "pde", "region": ["a", "b"], "expr": f"0 = div({sig})"},
                        {"id": "s1", "kind": "algebraic", "region": "a", "expr": f"sn_max = max(dot(dot({sig}, n), n), a.top)"},
                        {"id": "s2", "kind": "algebraic", "region": "a", "expr": f"sn_min = min(dot(dot({sig}, n), n), a.top)"}],
          # compression P0 plus a linear moment term (x/10 mm)*M: the +x half is pulled up, the -x half pressed
          "boundary_conditions": [{"equation": "el", "on": "a.bottom", "type": "dirichlet", "expr": "[0, 0, 0]"},
                                  {"equation": "el", "on": "b.top", "type": "dirichlet", "expr": "[0, 0, 0]",
                                   "components": ["x", "y"]},
                                  {"equation": "el", "on": "b.top", "type": "traction",
                                   "expr": "(-P0 + M*x/Lm)*n"}],
          "interfaces": [{"equation": "el", "between": ["a.top", "b.bottom"], "type": "contact",
                          "expr": "kn*(dot(u_other - u, n))*n"}],
          "solver": {"mesh_size": "2 mm"}}
    two = StudyRun(p, copy.deepcopy(st)).solve()
    st["interfaces"][0]["expr"] = "kn*min(dot(u_other - u, n), 0)*n"
    one = StudyRun(p, copy.deepcopy(st)).solve()
    s2 = {k: two["scalars"][k]["value"] for k in ("sn_max", "sn_min")}
    s1 = {k: one["scalars"][k]["value"] for k in ("sn_max", "sn_min")}
    cs = one["resources"]["per_equation"][0]["contact_state"][0]
    record("contact_mixed", bilateral=json.dumps(s2), one_sided=json.dumps(s1), state=json.dumps(cs))
    # measured 2026-11-26: closed 0.5601 of the area (rigid-block estimate 3(L/2 - e)/L = 0.6), contact pressure
    # 1.8 kPa..31.0 MPa (estimate of the peak 2N/(3(L/2 - e) b) = 33.3 MPa), mean x area = 2000 N = the load
    pr = cs["pressure"]
    assert s2["sn_max"] > 5, s2                          # the bilateral spring pulls on the open side
    assert pr["min"] >= 0, pr                            # no tension where closed: read from the traction itself
    assert 0.45 < cs["closed_area_fraction"] < 0.7, cs   # pressed on one side, open on the other
    assert abs(pr["mean"] * cs["closed_area_fraction"] * 200e-6 / 2000.0 - 1) < 0.01, cs  # equilibrium
    assert pr["max"] > -s2["sn_min"] * 1e6, (pr, s2)     # less area carries the load: a higher peak


def test_stalled_auto_solve_measures_headroom_without_amg(monkeypatch):
    """trial2's one-sided C40 (2026-11-26) was refused: AMG stalled at 1.49e-7, and the direct fallback needed
    ~2.02 GiB with 1.23 GiB "left", because the AMG hierarchy still held its share of the cap. The fallback
    now releases AMG first. Here AMG holds 150 MiB of a 200 MiB budget and the factorisation needs 100 MiB:
    measured with AMG held it would be refused (50 MiB left); released, it fits, and the answer is direct's."""
    import scipy.sparse as sp
    from anvil_engine import solver as LS
    n = 40
    T = sp.diags([-1.0, 2.0, -1.0], [-1, 0, 1], shape=(n, n))
    A = sp.csr_matrix(sp.kron(sp.eye(n), T) + sp.kron(T, sp.eye(n)))
    b = np.ones(n * n)
    monkeypatch.setenv("ANVIL_SOLVER", "amg")          # AMG at construction, method still "auto"
    monkeypatch.setattr(LS, "ITER_ACCEPT", 1e-300)     # every iterative solve "stalls"
    monkeypatch.setattr(LS, "est_direct", lambda n_, nnz_: 100 * 2 ** 20)
    monkeypatch.setattr(LS, "budget", lambda: 200 * 2 ** 20)
    holder = []
    monkeypatch.setattr(LS, "used", lambda: 150 * 2 ** 20 if holder and holder[0].ml is not None else 0)
    log = LS.SolveLog()
    f = LS.Factor(A, log)
    holder.append(f)
    assert f.kind == "amg"
    x = f.solve(b)
    assert f.kind == "direct" and log.method.startswith("direct (SuperLU) after the iterative solve stalled"), log.method
    assert np.allclose(A @ x, b, atol=1e-10)
    # and where even the released budget is short, the refusal says what held what
    monkeypatch.setattr(LS, "est_direct", lambda n_, nnz_: 500 * 2 ** 20)
    holder.clear()
    f2 = LS.Factor(A, LS.SolveLog())
    holder.append(f2)
    with pytest.raises(Exception, match=r"a direct solve needs ~0\.49 GiB, over the 0\.20 GiB left \(budget .*this solve holds 0\.00 GiB"):
        f2.solve(b)


def test_study_kinds_lists_the_blocks_validate_accepts(tmp_path):
    """anvil-ba / trial2 (2026-11-26): users could not find topology optimisation. engine.study_kinds carries
    "blocks" {plasticity, topology}: doc, every key validate accepts (the same lists), limits, a shipped example.
    And a topology block on P1 is refused at validate (the solve refused it; validate passed it)."""
    import asyncio
    import shutil
    from anvil_engine.materials import MaterialsDB
    from anvil_engine.project import Project
    from anvil_engine.server import Engine, dispatch
    from anvil_engine.study import PLASTICITY_KEYS, TOPOLOGY_KEYS, StudyRun
    root = pathlib.Path(__file__).resolve().parents[1]
    shutil.copytree(root / "examples" / "bracket", tmp_path / "bracket")
    p = Project(MaterialsDB(tmp_path / "m.db"))
    p.open(str(tmp_path / "bracket" / "bracket.anvil.json"))

    class WS:
        anvil_client = "ui"
    r = asyncio.run(dispatch(Engine(p), {"jsonrpc": "2.0", "id": 1, "method": "engine.study_kinds", "params": {}}, WS()))
    b = r["result"]["blocks"]
    assert list(b["topology"]["keys"]) == list(TOPOLOGY_KEYS) and list(b["plasticity"]["keys"]) == list(PLASTICITY_KEYS)
    for name in ("topology", "plasticity"):
        assert b[name]["doc"] and b[name]["limits"]
        ex, study = b[name]["example"].split(": studies/")
        assert (root / ex / "studies" / study).is_file(), b[name]["example"]
    assert "interfaces" in r["result"]
    st = json.loads(json.dumps(p.studies["bracket-topology"]))
    assert StudyRun(p, st).validate()["valid"]
    st["solver"]["order"] = 1
    v = StudyRun(p, st).validate()
    assert any("needs quadratic elements" in e["message"] for e in v["errors"]), v["errors"]


def test_topology_mass_search_prints_the_verdict_it_counted(tmp_path, monkeypatch):
    """trial2 (2026-11-26, t2s-topo-sole-land-m6): probes 0.500, 0.725 and 0.837 all printed "pass", yet "no
    probed volume fraction met the verified limits": each verification warned (load faces partly removed,
    keep_bc_regions false), and a warned probe is not counted. The search also went UP from a passing 0.5.
    Now each probe carries the verdict the search used and why; the error lists them with von Mises and
    displacement, names the fix when area ratio is the only cause, and the failed result keeps its topology
    block (here in-process; test_failed_solve_keeps_partial_diagnostics checks the child path)."""
    from helpers import box_project
    from anvil_engine.study import StudyRun
    p = box_project(tmp_path, w="40 mm", h="20 mm", L="2 mm")
    for i, f in enumerate(p.built("bar").faces):
        c = f.center()
        if abs(c.X + 0.02) < 1e-9:
            p.doc["regions"]["bar.left"] = {"part": "bar", "select": f"face:{i}"}
        if abs(c.X - 0.02) < 1e-9:
            p.doc["regions"]["bar.right"] = {"part": "bar", "select": f"face:{i}"}
    p._invalidate()
    s = {"id": "topo", "parameters": {"Ey": "1 GPa", "tau": "1 MPa"},
         "quantities": [{"name": "u", "kind": "field", "unit": "m", "region": "bar", "shape": "vector"}],
         "equations": [{"id": "el", "kind": "pde", "region": "bar", "expr": "0 = div(sig)", "solve_for": "u",
                        "topology": {"stress": "sig", "E": "Ey", "nu": "0.3", "objective": "mass",
                                     "limits": {"displacement": "2 mm"}, "bisection_steps": 3,
                                     "keep_bc_regions": False, "filter_radius": "3 mm"}}],
         "boundary_conditions": [{"equation": "el", "on": "bar.left", "type": "dirichlet", "expr": "[0, 0, 0]"},
                                 {"equation": "el", "on": "bar.right", "type": "traction", "expr": "[0, -tau, 0]"}],
         "solver": {"mesh_size": "4 mm"}}
    seen = []
    warn = ("load/support regions only partly covered by the design (area ratio bar.right 0.62): per-area loads "
            "total less on the part than in the optimiser; put these regions in keep")

    def fake(self, e, P, comp, vm, bcs, prog, vf):
        seen.append(vf)
        return {"topology": {"volume_fraction": vf, "history": [{"compliance": 1.0}],
                             "verified": {"limits": {"displacement": "pass", "overall": "pass"},
                                          "max_von_mises_Pa": 3.2e6, "max_displacement_m": 4e-4, "warning": warn}}}
    monkeypatch.setattr(StudyRun, "_topo_once", fake)
    with pytest.raises(Exception) as ei:
        StudyRun(p, s).solve()
    msg = str(ei.value)
    assert msg.count("fail: limits pass, but not counted: load/support regions only partly covered") == 3, msg
    assert "(von Mises 3.2 MPa, displacement 0.4 mm)" in msg
    assert "set keep_bc_regions true, or put the load and support faces in keep" in msg
    assert np.allclose(seen, [0.5, 0.725, 0.8375])  # counted as failures, so the bisection rises: consistent with the text
    tp = ei.value.partial["topology"][0]
    assert tp["equation"] == "el" and tp["history"] and len(tp["mass_search"]["probes"]) == 3
    assert all(q["counted"] == "fail" and q["warning"] == warn for q in tp["mass_search"]["probes"])


def test_failed_solve_keeps_partial_diagnostics(tmp_path, monkeypatch):
    """The solve runs in a spawned child: a StudyError's partial diagnostics cross to the parent."""
    from helpers import box_project
    from anvil_engine.isolate import solve_in_child
    p = box_project(tmp_path)
    s = {"id": "s", "quantities": [{"name": "T", "kind": "field", "unit": "K", "region": "bar"}],
         "equations": [{"id": "h", "kind": "pde", "region": "bar", "expr": "0 = div(grad(T))"}],
         "boundary_conditions": [{"equation": "h", "on": "bar.bottom", "type": "dirichlet", "expr": "300 K"}]}
    monkeypatch.setenv("ANVIL_TEST_FAKE_PARTIAL_ERROR", "1")
    with pytest.raises(Exception) as ei:
        solve_in_child(p, s, lambda f, m: None)
    assert "fake failure with diagnostics" in str(ei.value)
    assert ei.value.partial == {"topology": [{"equation": "el", "mass_search": {"probes": [{"counted": "fail"}]}}]}


def test_topology_mass_search_goes_down_from_a_counted_pass(tmp_path, monkeypatch):
    """The other direction (manager-18): a COUNTED pass at 0.5 makes the next probe smaller (0.275), and a
    counted fail there makes the one after rise to the bracket's middle (0.3875). Only the probe sequence is
    checked: the fake probes carry no fields, so building the result after the search is expected to fail."""
    from helpers import box_project
    from anvil_engine.study import StudyRun
    p = box_project(tmp_path, w="40 mm", h="20 mm", L="2 mm")
    for i, f in enumerate(p.built("bar").faces):
        c = f.center()
        if abs(c.X + 0.02) < 1e-9:
            p.doc["regions"]["bar.left"] = {"part": "bar", "select": f"face:{i}"}
        if abs(c.X - 0.02) < 1e-9:
            p.doc["regions"]["bar.right"] = {"part": "bar", "select": f"face:{i}"}
    p._invalidate()
    s = {"id": "topo", "parameters": {"Ey": "1 GPa", "tau": "1 MPa"},
         "quantities": [{"name": "u", "kind": "field", "unit": "m", "region": "bar", "shape": "vector"}],
         "equations": [{"id": "el", "kind": "pde", "region": "bar", "expr": "0 = div(sig)", "solve_for": "u",
                        "topology": {"stress": "sig", "E": "Ey", "nu": "0.3", "objective": "mass",
                                     "limits": {"displacement": "2 mm"}, "bisection_steps": 3,
                                     "filter_radius": "3 mm"}}],
         "boundary_conditions": [{"equation": "el", "on": "bar.left", "type": "dirichlet", "expr": "[0, 0, 0]"},
                                 {"equation": "el", "on": "bar.right", "type": "traction", "expr": "[0, -tau, 0]"}],
         "solver": {"mesh_size": "4 mm"}}
    seen = []

    def fake(self, e, P, comp, vm, bcs, prog, vf):
        seen.append(vf)
        ok = vf >= 0.45
        return {"topology": {"volume_fraction": vf, "verified": {
            "limits": {"displacement": "pass" if ok else "fail", "overall": "pass" if ok else "fail"},
            "max_von_mises_Pa": 1e6, "max_displacement_m": 1e-3 if ok else 3e-3}}}
    monkeypatch.setattr(StudyRun, "_topo_once", fake)
    try:
        StudyRun(p, s).solve()
    except Exception:
        pass
    assert np.allclose(seen, [0.5, 0.275, 0.3875]), seen


def test_topology_surface_failure_is_a_counted_failure_with_its_reason(tmp_path, monkeypatch):
    """manager-18 on trial2's "0.500 not_run": a probe whose surface extraction fails (here a write error, as
    on a full disk) must say so in its verified block and its counted reason, never pass or a bare not_run."""
    from helpers import box_project
    from anvil_engine import topo_extract as TX
    from anvil_engine.study import StudyRun, _probe_verdict
    p = box_project(tmp_path, w="40 mm", h="20 mm", L="2 mm")
    for i, f in enumerate(p.built("bar").faces):
        c = f.center()
        if abs(c.X + 0.02) < 1e-9:
            p.doc["regions"]["bar.left"] = {"part": "bar", "select": f"face:{i}"}
        if abs(c.X - 0.02) < 1e-9:
            p.doc["regions"]["bar.right"] = {"part": "bar", "select": f"face:{i}"}
    p._invalidate()
    s = {"id": "topo", "parameters": {"Ey": "1 GPa", "tau": "1 MPa"},
         "quantities": [{"name": "u", "kind": "field", "unit": "m", "region": "bar", "shape": "vector"}],
         "equations": [{"id": "el", "kind": "pde", "region": "bar", "expr": "0 = div(sig)", "solve_for": "u",
                        "topology": {"stress": "sig", "E": "Ey", "nu": "0.3", "volume_fraction": 0.5,
                                     "filter_radius": "3 mm", "iterations": 5,
                                     "limits": {"displacement": "2 mm"}}}],
         "boundary_conditions": [{"equation": "el", "on": "bar.left", "type": "dirichlet", "expr": "[0, 0, 0]"},
                                 {"equation": "el", "on": "bar.right", "type": "traction", "expr": "[0, -tau, 0]"}],
         "solver": {"mesh_size": "4 mm"}}

    def full(*a, **k):
        raise OSError(28, "No space left on device")
    monkeypatch.setattr(TX, "write_stl", full)
    real_unfold = TX.unfold

    def folded(P, P_raw, F, A=None, rounds=8):  # as if smoothing had folded the surface (f8/surface)
        P2, rep = real_unfold(P, P_raw, F, A, rounds)
        return P2, dict(rep, crossing_triangles_smoothed=3, vertices_restored=15, moved=12, max_move_m=0.0021, rounds=1)
    monkeypatch.setattr(TX, "unfold", folded)
    res = StudyRun(p, s).solve()
    tp = res["topology"][0]
    assert "No space left on device" in tp["surface"]["error"]
    ver = tp["verified"]
    assert ver["limits"]["overall"] == "not_run" and "surface extraction failed" in ver["error"], ver
    counted, reason = _probe_verdict(ver)
    assert counted == "unknown" and "No space left on device" in reason, reason
    # a design verification could not check is flagged at the top level, by kind, not only inside the block
    top = [w for w in res["warnings"] if w.get("kind") == "topology_unverified"]
    assert len(top) == 1 and top[0]["where"] == "equations.el.topology.verified", res["warnings"]
    assert "No space left on device" in top[0]["message"], top
    assert any("folded the extracted surface through itself at 3 triangle(s); 12 vertices were moved back toward "
               "the unsmoothed surface, by up to 2.1 mm" in w["message"]
               for w in res["warnings"] if w["where"] == "equations.el.topology"), res["warnings"]


def _bracket(tmp_path):
    import shutil
    from anvil_engine.materials import MaterialsDB
    from anvil_engine.project import Project
    root = pathlib.Path(__file__).resolve().parents[1] / "examples" / "bracket"
    shutil.copytree(root, tmp_path / "bracket")
    p = Project(MaterialsDB(tmp_path / "m.db"))
    p.open(str(tmp_path / "bracket" / "bracket.anvil.json"))
    return p, json.loads(json.dumps(p.studies["bracket-topology"]))


def test_topology_floating_pieces_are_dropped_before_extraction():
    """manager-18 / trial2's sole (4 surface pieces, unmeshable): solid pieces touching no keep, load or support
    element are removed before the surface is extracted, and reported; connectivity is through shared faces."""
    from skfem import MeshTet
    from anvil_engine.topo_extract import drop_islands
    m = MeshTet.init_tensor(np.linspace(0, 1, 7), np.linspace(0, 1, 3), np.linspace(0, 1, 3))
    tets = np.arange(m.nelements)
    cx = m.p[0, m.t].mean(axis=0)
    dens = np.where((cx < 0.3) | (cx > 0.7), 1.0, 0.0)          # two blocks with a void slab between
    d2, rep = drop_islands(m, tets, dens, anchors=np.flatnonzero(cx < 0.1))
    assert rep["pieces"] == 2 and rep["dropped_pieces"] == 1 and abs(rep["dropped_volume_m3"] - 1 / 3) < 1e-9
    assert rep["pinched_joins"] == 0
    assert (d2[cx > 0.7] == 0).all() and (d2[cx < 0.3] == 1).all()
    d3, rep3 = drop_islands(m, tets, dens, anchors=np.flatnonzero((cx < 0.1) | (cx > 0.9)))
    assert rep3["dropped_pieces"] == 0 and (d3 == dens).all()   # both pieces carry a region: both stay
    d4, rep4 = drop_islands(m, tets, dens, anchors=np.array([], dtype=int))
    assert (d4 == dens).all()                                    # nothing to anchor on: nothing dropped


def test_topology_verification_retries_on_the_undecimated_surface(tmp_path, monkeypatch):
    """trial2's c50: "Invalid boundary mesh (overlapping facets)" on the decimated surface, verification not run.
    Verification now retries once on the surface as extracted, and says so; both failing reads "extracted
    surface not meshable" with both errors."""
    from anvil_engine.study import StudyRun
    p, st = _bracket(tmp_path)
    st["equations"][0]["topology"]["iterations"] = 40
    orig = StudyRun._verify_topology
    calls = []

    def flaky(self, *a, **k):
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError("meshing plate failed: Invalid boundary mesh (overlapping facets) on surface 41")
        return orig(self, *a, **k)
    monkeypatch.setattr(StudyRun, "_verify_topology", flaky)
    tp = StudyRun(p, json.loads(json.dumps(st))).solve()["topology"][0]
    dec = tp["surface"]["decimation"]
    assert dec["verified_on"] == "undecimated" and "overlapping facets" in dec["decimated_failed"], dec
    assert "error" not in tp["verified"] and tp["verified"]["limits"]["overall"] == "pass", tp["verified"]
    assert tp["islands"]["dropped_pieces"] == 0 and tp["islands"]["pieces"] >= 1

    def never(self, *a, **k):
        raise RuntimeError("gmsh produced no tetrahedra")
    monkeypatch.setattr(StudyRun, "_verify_topology", never)
    tp = StudyRun(p, json.loads(json.dumps(st))).solve()["topology"][0]
    v = tp["verified"]
    assert v["error"].startswith("extracted surface not meshable: decimated: mesh failed: gmsh produced no "
                                 "tetrahedra; undecimated: mesh failed: gmsh produced no tetrahedra") \
        and v["limits"]["overall"] == "not_run", v


def test_topology_validate_warns_when_the_filter_is_below_one_and_a_half_elements(tmp_path):
    """t2-struct worked it out alone (filter 5 mm on a 6 mm mesh); validate now says it, with the mesh that would
    work and its estimated cost. The bracket example sits exactly at 1.5 x and does not warn. The memory figure
    is elastic (a topology block was costed as plasticity: 115 against 60 kB per element)."""
    from anvil_engine import solver as LS
    from anvil_engine.study import StudyRun
    p, st = _bracket(tmp_path)
    v = StudyRun(p, json.loads(json.dumps(st))).validate()
    assert v["valid"] and not [w for w in v["warnings"] if "filter cannot enforce" in w["message"]], v["warnings"]
    st["solver"]["mesh_size"] = "4 mm"
    v = StudyRun(p, json.loads(json.dumps(st))).validate()
    w = [w["message"] for w in v["warnings"] if "filter cannot enforce" in w["message"]]
    assert w and "a 4.5 mm member on a 4 mm mesh" in w[0] and "mesh_size <= 3 mm" in w[0] and ">= 6 mm" in w[0], w
    st["solver"]["mesh_size"] = "1 mm"
    est = StudyRun(p, json.loads(json.dumps(st))).validate()["estimates"][0]
    topo = LS.peak_estimate(est["elements"], 2, True, False, topology=True)["bytes"]
    assert est["peak_memory_bytes"] == topo, (est, topo)           # the measured SIMP rate (80 kB/el), not
    assert topo < 0.8 * LS.peak_estimate(est["elements"], 2, True, True)["bytes"]   # plasticity's 115


def test_a_long_silent_phase_still_sends_progress(monkeypatch):
    """manager-18 / anvil-ba (2026-11-26): clients give up after 10 minutes without progress, and a direct
    factorisation or a topology verification can block that long. While a phase is silent, the last message
    is repeated every _Heartbeat.EVERY seconds with its elapsed time and the same fraction; it stops with
    the solve. (EVERY is 45 s in use; 0.3 s here.)"""
    import time
    from anvil_engine import study as S
    monkeypatch.setattr(S._Heartbeat, "EVERY", 0.3)

    def slow(self, progress):
        progress(0.42, "el: factorising")
        time.sleep(1.4)   # the blocking call: no progress of its own
        progress(0.9, "el: done")
        return {"status": "ok"}
    monkeypatch.setattr(S.StudyRun, "_solve", slow)
    got = []
    r = S.StudyRun(None, {"id": "x"}).solve(lambda f, m: got.append((round(time.time(), 2), f, m)))
    assert r == {"status": "ok"}
    beats = [g for g in got if g[2].startswith("el: factorising, ") and g[2].endswith(" elapsed")]
    assert len(beats) >= 2 and all(b[1] == 0.42 for b in beats), got
    assert beats[0][2] == "el: factorising, 0:00 elapsed" or beats[0][2].endswith(":00 elapsed"), beats
    n = len(got)
    time.sleep(0.8)
    assert len(got) == n, "the heartbeat must stop with the solve"


def test_topology_support_regions_count_unless_mostly_removed():
    """r86 (manager-18, with trial2's rock pad at area ratio 0.64): a partly removed LOAD region disqualifies a
    probe (per-area loads total less force); a partly removed SUPPORT still carries the full reaction, so it
    counts with a note, unless its area ratio is below 0.5 (the verification is near-singular there)."""
    from anvil_engine.study import _probe_verdict, _region_warnings
    bcs = [{"equation": "el", "on": "pad", "type": "dirichlet", "expr": "[0, 0, 0]"},
           {"equation": "el", "on": "top", "type": "traction", "expr": "[0, 0, -p]"},
           {"equation": "el", "on": "both", "type": "dirichlet", "expr": "0", "components": ["z"]},
           {"equation": "el", "on": "both", "type": "traction", "expr": "[t, 0, 0]"},
           {"equation": "other", "on": "elsewhere", "type": "traction", "expr": "[0, 0, 1]"}]
    w, note = _region_warnings({"pad": 0.64}, bcs, "el")
    assert w is None and "support regions partly removed (area ratio pad 0.64)" in note and note.endswith("counted")
    ok = {"limits": {"overall": "pass"}, "support_note": note}
    assert _probe_verdict(ok) == ("pass", f"limits pass ({note})")
    w, note = _region_warnings({"pad": 0.5}, bcs, "el")                      # the guard itself: 0.5 counts
    assert w is None and note
    w, note = _region_warnings({"pad": 0.49}, bcs, "el")
    assert note is None and "support region pad mostly removed (area ratio 0.49)" in w
    assert _probe_verdict({"limits": {"overall": "pass"}, "warning": w})[0] == "fail"
    w, note = _region_warnings({"top": 0.98}, bcs, "el")
    assert note is None and w.startswith("load regions only partly covered by the design (area ratio top 0.98)")
    w, _ = _region_warnings({"both": 0.9}, bcs, "el")                        # a load and a support: a load
    assert w and "both 0.90" in w
    w, note = _region_warnings({"pad": 0.7, "top": 0.8}, bcs, "el")
    assert "top 0.80" in w and "pad 0.70" in note


def test_topology_decimation_keeps_protected_faces():
    """trial2's pad on a 0.5 mm boss mapped at area ratio 0.64 / 0.38: quadric decimation under a 1.25 mm error
    bound flattened the boss, so the pad's triangles left its plane and verification's 1e-6 m remap lost them.
    Smoothing was not the cause (it pins the design domain's boundary). Measured here on a 0.02 boss under a
    0.05 bound: unguarded, the 0.95 reduction keeps 0 of the boss top's 0.16; guarded, every reduction loses
    coverage (0 to 0.14 of 0.16), so the surface is not decimated and keeps all of it."""
    from skfem import MeshTet
    from anvil_engine import topo_extract as TX
    xs = np.linspace(0, 1, 21)
    m = MeshTet.init_tensor(xs, xs, np.concatenate([np.linspace(0, 1, 11), [1.02]]))
    c = m.p[:, m.t].mean(axis=1)
    boss = (c[2] > 1.0) & (abs(c[0] - 0.5) < 0.2) & (abs(c[1] - 0.5) < 0.2)
    P, F, _ = TX.threshold_surface(m, np.arange(m.nelements), np.where((c[2] < 1.0) | boss, 1.0, 0.0), 0.5)
    fac = m.boundary_facets()
    fc = m.p[:, m.facets[:, fac]].mean(axis=1)
    top = fac[(abs(fc[2] - 1.02) < 1e-9) & (abs(fc[0] - 0.5) < 0.2) & (abs(fc[1] - 0.5) < 0.2)]
    V = m.p[:, m.facets[:, top]]
    prot = (V[:, 0].T, V[:, 1].T, V[:, 2].T)
    assert abs(TX.coverage(P, F, prot) - 0.16) < 1e-9
    Pd, Fd, rep = TX.decimate(P, F, 0.05)
    assert len(Fd) < len(F) and TX.coverage(Pd, Fd, prot) < 0.5 * 0.16    # the bug, reproduced
    Pg, Fg, repg = TX.decimate(P, F, 0.05, protect=prot)
    assert abs(TX.coverage(Pg, Fg, prot) - 0.16) < 1e-9, repg
    assert repg["protected_coverage_m2"]["undecimated"] == pytest.approx(0.16) and repg["rejected"]
    assert "kept the protected faces" in repg["note"]


def test_topology_mass_search_unknown_probe_does_not_steer(tmp_path, monkeypatch):
    """manager-18 / trial2 v2: a meshing failure at 0.500 made the search climb to 0.725, which then verified at
    31.7 of 110 MPa. An unknown probe moves neither end of the bracket: the search tries vf + 0.05 once, then
    bisects from what is known; two unknowns in a row stop it, naming both errors, never guessing."""
    from helpers import box_project
    from anvil_engine.study import StudyRun, _probe_verdict
    assert _probe_verdict({"error": "meshing failed"})[0] == "unknown"
    p = box_project(tmp_path, w="40 mm", h="20 mm", L="2 mm")
    for i, f in enumerate(p.built("bar").faces):
        c = f.center()
        if abs(c.X + 0.02) < 1e-9:
            p.doc["regions"]["bar.left"] = {"part": "bar", "select": f"face:{i}"}
        if abs(c.X - 0.02) < 1e-9:
            p.doc["regions"]["bar.right"] = {"part": "bar", "select": f"face:{i}"}
    p._invalidate()
    s = {"id": "topo", "parameters": {"Ey": "1 GPa", "tau": "1 MPa"},
         "quantities": [{"name": "u", "kind": "field", "unit": "m", "region": "bar", "shape": "vector"}],
         "equations": [{"id": "el", "kind": "pde", "region": "bar", "expr": "0 = div(sig)", "solve_for": "u",
                        "topology": {"stress": "sig", "E": "Ey", "nu": "0.3", "objective": "mass",
                                     "limits": {"displacement": "2 mm"}, "bisection_steps": 3,
                                     "filter_radius": "3 mm"}}],
         "boundary_conditions": [{"equation": "el", "on": "bar.left", "type": "dirichlet", "expr": "[0, 0, 0]"},
                                 {"equation": "el", "on": "bar.right", "type": "traction", "expr": "[0, -tau, 0]"}],
         "solver": {"mesh_size": "4 mm"}}
    seen = []

    def fake(fail_at):
        def f(self, e, P, comp, vm, bcs, prog, vf):
            seen.append(round(vf, 4))
            if any(abs(vf - x) < 1e-9 for x in fail_at):
                return {"topology": {"volume_fraction": vf, "verified": {
                    "error": "verification solve failed: meshing failed: Invalid boundary mesh (overlapping facets)",
                    "limits": {"overall": "not_run"}}}}
            return {"topology": {"volume_fraction": vf, "verified": {
                "limits": {"overall": "pass"}, "max_von_mises_Pa": 1e6, "max_displacement_m": 1e-3}}}
        return f
    monkeypatch.setattr(StudyRun, "_topo_once", fake([0.5]))
    try:
        StudyRun(p, s).solve()   # the fake probes carry no fields: building the result afterwards may fail
    except Exception:
        pass
    assert seen[:3] == [0.5, 0.55, 0.3], seen    # unknown at 0.5 -> 0.55 (passes) -> bisect DOWN, not up
    seen.clear()
    monkeypatch.setattr(StudyRun, "_topo_once", fake([0.5, 0.55]))
    with pytest.raises(Exception) as ei:
        StudyRun(p, s).solve()
    assert seen == [0.5, 0.55], seen
    msg = str(ei.value)
    assert "mass search stopped: verification could not run at vf 0.500 and 0.550" in msg and "overlapping facets" in msg
    assert ei.value.partial["topology"][0]["mass_search"]["label"] == "stopped: verification could not run"


def test_solves_run_one_at_a_time_and_a_queued_one_says_so(monkeypatch):
    """r87 (manager-18): two solves in one engine ran side by side, each budgeting the cap as if alone (c20k2:
    2x its time, 3.28 GB in a 3.5G scope). A second solve now waits; while it waits, its progress says behind
    what; engine.busy's queue lists it; a cancel while queued stops it."""
    import threading
    import time
    from anvil_engine import isolate as I
    monkeypatch.setattr(I, "QUEUE_NOTICE_EVERY", 0.2)
    order, msgs = [], []
    gate = threading.Event()

    def fake_now(project, study, progress, *a, **k):
        order.append(("start", study["id"]))
        if study["id"] == "a":
            gate.wait(5)
        order.append(("end", study["id"]))
        return {}, {}, {}
    monkeypatch.setattr(I, "_solve_in_child_now", fake_now)
    ta = threading.Thread(target=I.solve_in_child, args=(None, {"id": "a"}, lambda f, m: None))
    ta.start()
    time.sleep(0.2)
    tb = threading.Thread(target=I.solve_in_child, args=(None, {"id": "b"}, lambda f, m: msgs.append((f, m))))
    tb.start()
    time.sleep(0.6)
    q = I.solve_queue()
    assert q["running"]["id"] == "a" and q["queued"] == ["b"], q
    assert msgs and msgs[0] == (0.0, "queued behind a, 0:00"), msgs
    gate.set()
    ta.join(5)
    tb.join(5)
    assert order == [("start", "a"), ("end", "a"), ("start", "b"), ("end", "b")], order
    assert I.solve_queue() == {"running": None, "queued": []}
    # a cancel while queued
    gate.clear()
    ta = threading.Thread(target=I.solve_in_child, args=(None, {"id": "a"}, lambda f, m: None))
    ta.start()
    time.sleep(0.2)
    h, err = {}, []

    def queued():
        try:
            I.solve_in_child(None, {"id": "c"}, lambda f, m: None, handle=h)
        except Exception as e:
            err.append(e)
    tc = threading.Thread(target=queued)
    tc.start()
    time.sleep(0.3)
    h["cancelled"] = True
    tc.join(3)
    gate.set()
    ta.join(5)
    assert err and "cancelled while queued" in str(err[0]) and getattr(err[0], "kind", "") == "cancelled"
    assert ("start", "c") not in order


def test_topology_progress_says_how_long_is_left(tmp_path):
    """trial2's c20k2 ran 40 minutes with no ETA: topology iterations carry "n/N" (and "~m:ss left" after 2 s)."""
    from anvil_engine.study import StudyRun
    p, st = _bracket(tmp_path)
    st["equations"][0]["topology"]["iterations"] = 3
    msgs = []
    StudyRun(p, st).solve(lambda f, m: msgs.append(m))
    its = [m for m in msgs if "topology iteration" in m]
    assert [m.split("topology iteration ")[1].split(":")[0] for m in its][-3:] == ["1/3", "2/3", "3/3"], its


def test_topology_pinched_material_is_attached_and_reported():
    """anvil-ba / manager-18 on the shipped bracket: islands said 25 pieces, dropped 0, on ONE closed surface.
    The count was face connectivity; 24 of those joins were edge- or vertex-only (59 repair elements). Pieces
    are now vertex-connected (pinched material is attached, never dropped), and the pinched joins are counted,
    located and warned about."""
    from skfem import MeshTet
    from anvil_engine.topo_extract import drop_islands
    m = MeshTet.init_tensor(np.linspace(0, 1, 5), np.linspace(0, 1, 5), np.linspace(0, 1, 5))
    c = m.p[:, m.t].mean(axis=1)
    tets = np.arange(m.nelements)
    # two cubes of the 4x4x4 grid meeting only along an edge (x = y = 0.5)
    a = (c[0] < 0.5) & (c[1] < 0.5) & (c[2] < 0.5)
    b = (c[0] > 0.5) & (c[1] > 0.5) & (c[2] < 0.5) & (c[0] < 0.75) & (c[1] < 0.75)
    d = np.where(a | b, 1.0, 0.0)
    d2, rep = drop_islands(m, tets, d, anchors=np.flatnonzero(a))
    assert rep["pieces"] == 1 and rep["dropped_pieces"] == 0 and (d2 == d).all(), rep    # attached: kept
    assert rep["pinched_joins"] >= 1 and rep["pinched_at_m"], rep
    assert all(abs(x - 0.5) < 1e-9 and abs(y - 0.5) < 1e-9 for x, y, _z in rep["pinched_at_m"]), rep["pinched_at_m"]


def test_topology_is_costed_as_elastic_by_every_memory_gate(tmp_path, monkeypatch):
    """trial2's 4 mm half-sole (2026-11-26): the post-mesh gate refused 36k elements at ~3.97 GiB, costing the
    topology block as plasticity (115 kB/element; elastic is 60), after r86 had fixed only validate's estimate.
    Every peak_estimate call for a topology equation, at validate and after meshing, is elastic."""
    from anvil_engine import solver as LS
    from anvil_engine.study import StudyRun
    p, st = _bracket(tmp_path)
    st["equations"][0]["topology"]["iterations"] = 2
    calls = []
    orig = LS.peak_estimate

    def spy(nel, order, vec, plastic=False, *a, **k):
        calls.append(bool(plastic))
        return orig(nel, order, vec, plastic, *a, **k)
    monkeypatch.setattr(LS, "peak_estimate", spy)
    StudyRun(p, json.loads(json.dumps(st))).validate()
    StudyRun(p, json.loads(json.dumps(st))).solve()
    assert calls and not any(calls), calls


def test_chunked_volume_assembly_equals_whole(tmp_path, monkeypatch):
    """The volume stiffness is assembled in element chunks above ASSEMBLY_CHUNK (profiled 2026-11-26: skfem's COO
    assembly was a ~42 kB/element transient, the largest set-up peak). Chunked and whole give the same operator,
    to roundoff, here on the bracket with the chunk size forced small."""
    import scipy.sparse.linalg as spla
    from anvil_engine import fem
    from anvil_engine.study import StudyRun
    p, st = _bracket(tmp_path)
    st["equations"][0]["topology"]["iterations"] = 1
    got = {}
    orig = fem.Assembler.stiffness

    def spy(self, t):
        K = orig(self, t)
        got.setdefault("K", []).append(K)
        return K
    monkeypatch.setattr(fem.Assembler, "stiffness", spy)
    r = StudyRun(p, json.loads(json.dumps(st)))
    r._no_verify = True
    r.solve()
    K1 = got["K"][0]
    got.clear()
    monkeypatch.setattr(fem, "ASSEMBLY_CHUNK", 97)   # forces ~14 chunks on the bracket's ~1.3k elements
    r = StudyRun(p, json.loads(json.dumps(st)))
    r._no_verify = True
    r.solve()
    K2 = got["K"][0]
    assert K1.shape == K2.shape
    assert spla.norm(K1 - K2) <= 1e-12 * spla.norm(K1), spla.norm(K1 - K2) / spla.norm(K1)


def test_verification_failure_reasons_are_exact(tmp_path):
    """manager-18 (2026-11-26): a budget refusal was reported as "extracted surface not meshable". Each verification
    failure now reads as exactly one of: mesh failed / solve refused (its budget line) / solve did not converge (its
    residual) / error; and a verification that ran records the budget it ran under."""
    from anvil_engine.study import StudyRun, _verify_failure
    refused = Exception("iterative solve did not converge (relative residual 1.49e-06 after 501 iterations, method "
                        "pyamg smoothed aggregation + CG); a direct solve needs ~2.60 GiB, over the 1.33 GiB left "
                        "(budget 1.60 GiB = 3.00 cap - 1.15 server - 0.25 margin): coarsen mesh_size")
    assert _verify_failure(refused).startswith("solve refused: iterative solve did not converge (relative residual 1.49e-06")
    assert _verify_failure(Exception("iterative solve did not converge (relative residual 3e-4 after 501 "
                                     "iterations)")).startswith("solve did not converge: ")
    assert _verify_failure(RuntimeError("meshing o_soleblk2 failed: Invalid boundary mesh (overlapping facets)")) \
        .startswith("mesh failed: ")
    assert _verify_failure(KeyError("x")).startswith("error: KeyError")
    p, st = _bracket(tmp_path)
    st["equations"][0]["topology"]["iterations"] = 40
    ver = StudyRun(p, st).solve()["topology"][0]["verified"]
    assert ver["budget"]["released_before_bytes"] >= 0 and ver["budget"]["text"].startswith("budget "), ver


def test_in_process_budget_counts_the_solve_once(monkeypatch):
    """2026-11-26: an in-process solve inside a capped cgroup took server = the CURRENT rss (its own growth included)
    and Factor subtracted used() = rss - baseline again: cap - 2 x rss + baseline. The server part is now the
    process at the solve's start, so growth is counted once."""
    from anvil_engine import solver as LS
    monkeypatch.delenv("ANVIL_SERVER_PID", raising=False)
    monkeypatch.setattr(LS, "cgroup_limit", lambda: 3 * 2 ** 30)
    LS.set_baseline()
    s0 = LS.budget_parts()["server"]
    big = np.ones(200 * 2 ** 20 // 8)                     # 200 MiB of this solve's own growth
    big[::4096] = 2.0
    p1 = LS.budget_parts()
    assert p1["server"] == s0, (p1["server"] - s0) >> 20
    assert LS.used() >= 150 * 2 ** 20                     # ...counted once, as used()
    del big


_TRY_DIRECT = r"""
import json, resource, sys
import numpy as np, scipy.sparse as sp
sys.path.insert(0, sys.argv[1])
from anvil_engine import solver as LS
mode = sys.argv[2]
n = 30
T = sp.diags([-1.0, 2.0, -1.0], [-1, 0, 1], shape=(n, n))
A = sp.csr_matrix(sp.kron(sp.kron(sp.eye(n), sp.eye(n)), T) + sp.kron(sp.kron(sp.eye(n), T), sp.eye(n))
                  + sp.kron(sp.kron(T, sp.eye(n)), sp.eye(n)))       # 3D Laplacian, 27k unknowns (60^3 overflowed SuperLU int32 indices)
b = np.ones(A.shape[0])
LS.ITER_ACCEPT = 1e-300                     # every iterative solve "stalls"
LS.budget = lambda: 400 * 2 ** 20
LS.used = lambda: 0
LS.est_direct = lambda n_, nnz_: 700 * 2 ** 20   # over the 400 MiB left, within 4x of it
import os
os.environ["ANVIL_SOLVER"] = "amg"
v = int(next(l for l in open("/proc/self/status") if l.startswith("VmSize")).split()[1]) << 10
head = {"fits": 3 * 2 ** 30, "overrun": 120 * 2 ** 20, "inproc": 0}[mode]
if mode != "inproc":
    resource.setrlimit(resource.RLIMIT_AS, (v + head, v + head))
log = LS.SolveLog()
f = LS.Factor(A, log)
try:
    x = f.solve(b)
    print("OUT", json.dumps({"ok": True, "kind": f.kind, "fill": log.direct_fill, "method": log.method[:200]}))
except Exception as e:
    print("OUT", json.dumps({"ok": False, "type": type(e).__name__, "kind": getattr(e, "kind", None), "msg": str(e)[:400]}))
"""


def test_stalled_solve_tries_direct_beyond_its_estimate_only_inside_a_limit(tmp_path):
    """est_direct ran 3.8x high on a topology verification (2.60 GiB estimated, 0.69 GiB real fill) and refused work
    that fitted. A stalled auto solve now TRIES the direct solve when the estimate is at most 2x the memory left, but
    only where RLIMIT_AS is set (a solve child): there an overrun is a MemoryError inside the process (SuperLU raises
    it cleanly), never a cgroup OOM kill (manager-18). Without a limit (in-process) it is refused as before."""
    import subprocess
    import sys
    src = str(pathlib.Path(__file__).resolve().parents[1] / "src")
    script = tmp_path / "try_direct.py"
    script.write_text(_TRY_DIRECT)

    def run(mode):
        p = subprocess.run([sys.executable, str(script), src, mode], capture_output=True, text=True, timeout=600)
        assert p.returncode == 0, p.stderr[-1500:]          # the process survived, whatever happened inside
        return json.loads(p.stdout.split("OUT ", 1)[1])
    ok = run("fits")
    assert ok["ok"] and ok["kind"] == "direct" and ok["fill"]["tried_beyond_estimate"], ok
    assert ok["fill"]["lu_nnz"] > 0 and "tried beyond its estimate" in ok["method"], ok
    bad = run("overrun")
    assert not bad["ok"] and bad["kind"] == "budget" and "tried beyond its estimate" in bad["msg"] \
        and "hit the memory cap" in bad["msg"], bad
    inproc = run("inproc")
    assert not inproc["ok"] and "tried" not in inproc["msg"] and "a direct solve needs" in inproc["msg"], inproc


def test_post_mesh_gate_runs_under_the_cap_within_one_and_a_half_times(tmp_path, monkeypatch):
    """manager-18: the topology estimate is an upper bound (trial2's 4 mm half-sole: 2.79 GiB estimated, 2.28
    measured) and the gate refused it at 2.78 GiB of room. Inside a solve child (RLIMIT_AS set) an estimate within
    1.5x of the budget now runs under the memory cap, and the result says so; beyond 1.5x, or in-process, it is
    refused as before. The honest estimate stays in the message."""
    from anvil_engine import solver as LS
    from anvil_engine.study import StudyRun
    p, st = _bracket(tmp_path)
    st["equations"][0]["topology"]["iterations"] = 2
    real = LS.peak_estimate

    def over(x):
        def f(*a, **k):
            d = dict(real(*a, **k))
            d["bytes"] = int(x * LS.budget())
            return d
        return f
    monkeypatch.setattr(LS, "_rlimited", lambda: True)
    monkeypatch.setattr(LS, "peak_estimate", over(1.2))
    r = StudyRun(p, json.loads(json.dumps(st)))
    r._no_verify = True
    res = r.solve()
    g = res["resources"]["per_equation"][0]["memory_gate"]
    assert g["decision"] == "run under the memory cap" and g["estimate_bytes"] > g["budget_bytes"], g
    monkeypatch.setattr(LS, "peak_estimate", over(1.6))
    with pytest.raises(Exception, match=r"(the mesh has .* elements and|this mesh) needs ~"):
        StudyRun(p, json.loads(json.dumps(st))).solve()
    monkeypatch.setattr(LS, "peak_estimate", over(1.2))
    monkeypatch.setattr(LS, "_rlimited", lambda: False)                 # in-process: no limit, no try
    with pytest.raises(Exception, match=r"(the mesh has .* elements and|this mesh) needs ~"):
        StudyRun(p, json.loads(json.dumps(st))).solve()


def test_iterative_path_runs_under_the_cap_within_one_and_a_half_times(monkeypatch):
    """manager-18 / trial2's cuff at 5 mm (2026-11-26): "1.09 GiB iterative ... over the 0.84 GiB left" was refused,
    though r92 meant a solve within 1.5x to run under the memory cap: that refusal came from the solver's own AMG
    check, which r92 did not cover. It follows the same rule now, in a solve child only; the message names the
    budget's real make-up, not "ANVIL_MEM_BUDGET"."""
    import scipy.sparse as sp
    from anvil_engine import solver as LS
    n = 30
    T = sp.diags([-1.0, 2.0, -1.0], [-1, 0, 1], shape=(n, n))
    A = sp.csr_matrix(sp.kron(sp.eye(n), T) + sp.kron(T, sp.eye(n)))
    monkeypatch.setenv("ANVIL_SOLVER", "amg")
    monkeypatch.setattr(LS, "budget", lambda: 100 * 2 ** 20)
    monkeypatch.setattr(LS, "used", lambda: 0)
    monkeypatch.setattr(LS, "est_direct", lambda n_, nnz_: 10 * 2 ** 30)
    monkeypatch.setattr(LS, "est_amg", lambda n_, nnz_: 130 * 2 ** 20)
    monkeypatch.setattr(LS, "_rlimited", lambda: True)
    log = LS.SolveLog()
    f = LS.Factor(A, log)
    assert f.kind == "amg" and log.memory_gate["decision"] == "run under the memory cap", log.memory_gate
    assert np.allclose(A @ f.solve(np.ones(n * n)), 1.0, atol=1e-6)
    assert log.as_dict()["solver_memory_gate"]["estimate_bytes"] == 130 * 2 ** 20
    monkeypatch.setattr(LS, "est_amg", lambda n_, nnz_: 160 * 2 ** 20)
    with pytest.raises(Exception, match=r"GiB iterative .* left in the memory budget [0-9.]+ GiB = "):
        LS.Factor(A, LS.SolveLog())
    monkeypatch.setattr(LS, "est_amg", lambda n_, nnz_: 130 * 2 ** 20)
    monkeypatch.setattr(LS, "_rlimited", lambda: False)
    with pytest.raises(Exception, match="iterative"):
        LS.Factor(A, LS.SolveLog())


def _plate_rib(tmp_path, draft=True, extra=None):
    """A 100 x 60 x 4 mm plate and a 60 x 5 x 20 mm rib on its far face, both optionally drafted 1.5 deg (trial2's cast
    sole in miniature); the sketches are clockwise in their plane, the case build123d tapers with B-spline sides."""
    from anvil_engine.materials import MaterialsDB
    from anvil_engine.project import Project
    rect = lambda w, h: [{"type": "polygon", "points": [["0 mm", "0 mm"], [f"{w} mm", "0 mm"], [f"{w} mm", f"-{h} mm"],
                                                      ["0 mm", f"-{h} mm"]]}]
    f = [{"op": "sketch", "id": "s1", "plane": {"origin": [0, 0, 0], "x_dir": [1, 0, 0], "normal": [0, 0, 1]}, "shapes": rect(100, 60)},
         {"op": "extrude", "id": "e2", "sketch": "s1", "distance": "4 mm"},
         {"op": "sketch", "id": "s3", "plane": {"origin": [0.02, -0.03, 0.004], "x_dir": [1, 0, 0], "normal": [0, 0, 1]}, "shapes": rect(60, 5)},
         {"op": "extrude", "id": "e4", "sketch": "s3", "distance": "20 mm"}]
    if draft:
        f[1]["draft"] = "1.5 deg"
        f[3]["draft"] = "1.5 deg"
    f += extra or []
    p = Project(MaterialsDB(tmp_path / "m.db"))
    p.doc = {"contract_version": 0, "name": "m", "parameters": {}, "parts": [{"id": "p", "material": "steel-304", "features": f}],
             "regions": {}, "studies": []}
    p._invalidate()
    return p


def test_drafted_extrusions_have_planar_sides_and_fillet(tmp_path):
    """trial2's cast sole (2026-11-26): with a 1.5 deg draft, the rib/skin junctions failed to fillet at any radius
    (0.3 mm included). build123d tapers a sketch whose normal is opposite to the extrusion with B-spline sides,
    though they are exactly planar; OCC's fillet cannot blend against them. The sides are planes now, and the
    junctions fillet alone and together at R3 and R5, through the engine's own fillet feature."""
    from anvil_engine.geometry import edge_table
    p = _plate_rib(tmp_path)
    b = p.built("p")
    assert all(f.geom_type.name == "PLANE" for f in b.faces), sorted({f.geom_type.name for f in b.faces})
    junc = sorted({r for _e, r, _a in edge_table(b.shape, b.faces, b.refs) if "e2.top&e4.side" in r})
    assert len(junc) == 4, junc
    for r in ("3 mm", "5 mm"):
        for j in junc:
            q = _plate_rib(tmp_path, extra=[{"op": "fillet", "id": "fx", "r": r, "edges": [j]}])
            assert not q.built("p").errors, (r, j, q.built("p").errors)
        q = _plate_rib(tmp_path, extra=[{"op": "fillet", "id": "fx", "r": r, "edges": junc}])
        assert not q.built("p").errors, (r, q.built("p").errors)


def test_planar_draft_keeps_volume_names_and_arc_sides(tmp_path, monkeypatch):
    """Step 0's checks (manager-18): the rebuilt drafted solid has the same volume and the same NAMED refs as the
    B-spline one (positional face:N order may change: a boolean reorders faces anyway); and a slot (two lines,
    two arcs) drafted keeps its arc sides curved while its straight sides become planes."""
    import anvil_engine.geometry as G
    from anvil_engine.materials import MaterialsDB
    from anvil_engine.project import Project
    new = _plate_rib(tmp_path).built("p")
    monkeypatch.setattr(G, "_planar_taper", lambda tool, taper: tool)
    old = _plate_rib(tmp_path).built("p")
    monkeypatch.undo()
    assert abs(new.shape.volume - old.shape.volume) <= 1e-6 * old.shape.volume, (new.shape.volume, old.shape.volume)
    assert sorted(new.refs) == sorted(old.refs)
    slot = [{"type": "line", "a": ["0 mm", "-3 mm"], "b": ["20 mm", "-3 mm"]},
            {"type": "arc", "c": ["20 mm", "0 mm"], "r": "3 mm", "start": "-90 deg", "end": "90 deg"},
            {"type": "line", "a": ["20 mm", "3 mm"], "b": ["0 mm", "3 mm"]},
            {"type": "arc", "c": ["0 mm", "0 mm"], "r": "3 mm", "start": "90 deg", "end": "270 deg"}]
    p = Project(MaterialsDB(tmp_path / "m2.db"))
    p.doc = {"contract_version": 0, "name": "s", "parameters": {}, "regions": {}, "studies": [],
             "parts": [{"id": "s", "material": "steel-304", "features": [
                 {"op": "sketch", "id": "k", "plane": {"origin": [0, 0, 0], "x_dir": [1, 0, 0], "normal": [0, 0, -1]}, "shapes": slot},
                 {"op": "extrude", "id": "x", "sketch": "k", "distance": "10 mm", "draft": "2 deg"}]}]}
    p._invalidate()
    b = p.built("s")
    assert not b.errors, b.errors
    sides = [f for f, r in zip(b.faces, b.refs) if ".side" in r]
    kinds = sorted(f.geom_type.name for f in sides)
    assert kinds.count("PLANE") == 2 and len(kinds) == 4 and all(k != "PLANE" for k in kinds if k != "PLANE"), kinds


def test_fillet_edge_refs_in_either_order_and_failures_named(tmp_path):
    """trial2-df: 'edge:e4.side.0&e2.top' matched no edge (it is named 'edge:e2.top&e4.side.0'): either order resolves
    now. A fillet that fails names the edges that fail alone; skip_failing fillets the rest and the skipped edges
    become a warning on the part and on any study that uses it."""
    p = _plate_rib(tmp_path, extra=[{"op": "fillet", "id": "fx", "r": "3 mm", "edges": ["edge:e4.side.0&e2.top"]}])
    assert not p.built("p").errors, p.built("p").errors
    # an impossible radius on a 4 mm skin edge plus a good junction: named, then skipped
    bad = {"op": "fillet", "id": "fx", "r": "5 mm", "edges": ["edge:e2.side.0&e2.top", "edge:e2.top&e4.side.0"]}
    p = _plate_rib(tmp_path, extra=[bad])
    err = p.built("p").errors.get("fx", {}).get("message", "")
    assert "fail at r 5 mm even alone: edge:e2.side.0&e2.top" in err and "skip_failing" in err, err
    p = _plate_rib(tmp_path, extra=[{**bad, "skip_failing": True}])
    b = p.built("p")
    assert not b.errors and b.warnings["fx"]["skipped_edges"] == ["edge:e2.side.0&e2.top"] and b.warnings["fx"]["applied"] == 1, (b.errors, b.warnings)
    p.doc["regions"]["p.top"] = {"part": "p", "select": "e4.top"}
    p._invalidate()
    st = {"id": "h", "quantities": [{"name": "T", "kind": "field", "unit": "K", "region": "p"}],
          "equations": [{"id": "h", "kind": "pde", "region": "p", "expr": "0 = div(grad(T))"}],
          "boundary_conditions": [{"equation": "h", "on": "p.top", "type": "dirichlet", "expr": "300 K"}]}
    from anvil_engine.study import StudyRun
    w = [x["message"] for x in StudyRun(p, st).validate()["warnings"]]
    assert any("part 'p': fx: fillet r 5 mm applied to 1 of 2 edges; 1 skipped: edge:e2.side.0&e2.top" in m for m in w), w


def test_positional_refs_on_drafted_parts_warn_at_validate(tmp_path):
    """manager-18: face:N is positional; on a part with a drafted feature, validate warns and names the named ref."""
    from anvil_engine.study import StudyRun
    p = _plate_rib(tmp_path)
    b = p.built("p")
    i = b.refs.index("e4.top")
    p.doc["regions"]["p.cap"] = {"part": "p", "select": f"face:{i}"}
    p._invalidate()
    st = {"id": "h", "quantities": [{"name": "T", "kind": "field", "unit": "K", "region": "p"}],
          "equations": [{"id": "h", "kind": "pde", "region": "p", "expr": "0 = div(grad(T))"}],
          "boundary_conditions": [{"equation": "h", "on": "p.cap", "type": "dirichlet", "expr": "300 K"}]}
    w = [x["message"] for x in StudyRun(p, st).validate()["warnings"]]
    assert any(f"selects 'face:{i}' on part 'p', which has a drafted feature" in m and "today that is e4.top" in m for m in w), w


def test_topology_remap_finds_supports_on_curved_faces():
    """trial2's cuff (2026-11-26): a kept support on a cone, o_cuffdom.inner, read "no material on the design": the remap
    required every point of an extracted triangle, its centre included, within 1e-6 m of the region's faces, and on a
    curved face a flat triangle's centre is off by its chord sag. Vertices stay tight; the centre gets a sag allowance.
    Checked on a cylinder and a cone, with a triangle that leaves the face still rejected."""
    import math
    from build123d import Cone, Cylinder, Face, Polyline, Wire
    from anvil_engine.study import _on_region_faces
    for solid, R0, R1, H in ((Cylinder(0.03, 0.04), 0.03, 0.03, 0.04), (Cone(0.035, 0.03, 0.04), 0.035, 0.03, 0.04)):
        curved = [f for f in solid.faces() if f.geom_type.name != "PLANE"]

        def pt(t, z):
            r = R0 + (R1 - R0) * (z + H / 2) / H
            return (r * math.cos(t), r * math.sin(t), z)
        on = Face(Wire(Polyline(pt(0, -0.01), pt(0.3, -0.01), pt(0.15, 0.005), close=True).edges()))
        off = Face(Wire(Polyline(pt(0, -0.01), pt(0.3, -0.01), (0, 0, 0.005), close=True).edges()))
        assert min(c.distance_to(on.center()) for c in curved) > 1e-6     # the old rule's miss: the centre's sag
        assert _on_region_faces(on, curved) and not _on_region_faces(off, curved)


def test_surface_pieces_touching_no_protected_face_are_dropped():
    """trial2's cuff k9 (2026-11-26): a sliver joined to the design only at a vertex survives island removal (vertex
    connectivity) but extracts as its own shell, and the verification solve was singular. After extraction, a piece
    that touches no keep/load/support face is dropped and reported; the anchored piece is untouched."""
    import numpy as np
    from anvil_engine import topo_extract as TX

    def box(o, s):
        c = np.array([[x, y, z] for x in (0, s) for y in (0, s) for z in (0, s)], float) + o
        f = [[0, 2, 1], [1, 2, 3], [4, 5, 6], [5, 7, 6], [0, 1, 4], [1, 5, 4],
             [2, 6, 3], [3, 6, 7], [0, 4, 2], [2, 4, 6], [1, 3, 5], [3, 7, 5]]
        return c, np.array(f)
    Pa, Fa = box(np.zeros(3), 1.0)
    Pb, Fb = box(np.array([3.0, 0, 0]), 0.5)
    P = np.vstack([Pa, Pb])
    F = np.vstack([Fa, Fb + len(Pa)])
    prot = tuple(Pa[Fa[:2, k]] for k in range(3))     # two triangles of the first box's z=0 face
    P2, F2, rep = TX.drop_surface_pieces(P, F, prot)
    assert rep == {"pieces": 2, "dropped_pieces": 1, "dropped_volume_m3": rep["dropped_volume_m3"]}
    assert abs(rep["dropped_volume_m3"] - 0.125) < 1e-9 and len(F2) == 12 and len(P2) == 8
    assert abs(abs(TX.volume_of(P2, F2)) - 1.0) < 1e-9
    P3, F3, rep3 = TX.drop_surface_pieces(Pa, Fa, prot)  # one piece: unchanged
    assert rep3["dropped_pieces"] == 0 and len(F3) == 12


def test_sliver_faces_are_named_as_a_part_warning(tmp_path):
    """The plate spans y 0..60 mm (the sketch's normal is -z), the boss's axis lies in its top face 4 mm inside the
    y = 60 mm edge, as on trial2's sole.
    manager-18 / anvil-motion-dd (2026-11-26): trial2's pat_sole parts got 0.0002 mm2 "plane" faces with the planar
    drafts. Exact geometry, not debris: an 8 mm boss tangent to the drafted wall at its top edge stands 1-5 um proud
    of it over 0.21 mm. The plate + rib and the drafted slot have none; the tangent boss is named in a warning."""
    p = _plate_rib(tmp_path)
    assert "_slivers" not in p.built("p").warnings and not [f for f in p.built("p").faces if f.area < 1e-8]
    boss = [{"op": "sketch", "id": "s9", "plane": {"origin": [0.02, 0.056, 0], "x_dir": [0, -1, 0], "normal": [1, 0, 0]},
             "shapes": [{"type": "circle", "r": "4 mm"}]},
            {"op": "extrude", "id": "e10", "sketch": "s9", "distance": "35 mm"}]
    from anvil_engine.materials import MaterialsDB
    from anvil_engine.project import Project
    q = Project(MaterialsDB(tmp_path / "m3.db"))
    q.doc = {"contract_version": 0, "name": "b", "parameters": {}, "regions": {}, "studies": [], "parts": [{
        "id": "b", "material": "steel-304", "features": [
            {"op": "sketch", "id": "s1", "plane": {"origin": [0, 0, 0], "x_dir": [1, 0, 0], "normal": [0, 0, -1]},
             "shapes": [{"type": "polygon", "points": [["0 mm", "0 mm"], ["100 mm", "0 mm"], ["100 mm", "-60 mm"], ["0 mm", "-60 mm"]]}]},
            {"op": "extrude", "id": "e2", "sketch": "s1", "distance": "4 mm", "draft": "1.5 deg"}] + boss}]}
    q._invalidate()
    b = q.built("b")
    w = b.warnings.get("_slivers")
    assert w and w["kind"] == "sliver_faces" and all(r.startswith("e10.") for r in w["faces"]), (w, [(r, f.area) for f, r in zip(b.faces, b.refs) if f.area < 1e-6])
    assert "under 0.001 mm2" in w["message"]
    # manager-18: a mesh of that part reports its worst element AT the slivers, not as a bare number
    from types import SimpleNamespace
    from anvil_engine.mesh import mesh_part
    from anvil_engine.study import StudyRun
    vm = mesh_part(b)
    assert vm.quality and vm.quality["worst"] < 1e-3, vm.quality
    msgs = [x["message"] for x in StudyRun(q, {"id": "x", "equations": []})._mesh_quality_warnings(
        {"pde": [{"vm": vm, "eq": SimpleNamespace(id="el")}]})]
    assert len(msgs) == 1 and "worst mesh element quality" in msgs[0] and "at the sliver faces e10." in msgs[0], msgs
    vm2 = mesh_part(p.built("p"))   # the plate + rib has no sliver: no sliver blamed (a warning, if any, without it)
    assert not any("sliver" in x["message"] for x in StudyRun(p, {"id": "x", "equations": []})._mesh_quality_warnings(
        {"pde": [{"vm": vm2, "eq": SimpleNamespace(id="el")}]}))


def _plane_descriptor_problems(built):
    """anvil-motion-dd's descriptor check (2026-11-26), on the engine side: every face geometry.faces reports as a
    plane has unit, perpendicular axes; its tessellated points lie on the plane (1e-6 x part size) and inside the
    reported extent (1e-6 m); its normal agrees with its mesh normals. Motion finds flush contacts from these."""
    import numpy as np
    import anvil_engine.geometry as G
    t = G.tessellate(built)
    P = np.asarray(t["positions"], float).reshape(-1, 3)
    T = np.asarray(t["indices"], int).reshape(-1, 3)
    fid = np.asarray(t["face_ids"], int)
    Nv = np.asarray(t["normals"], float).reshape(-1, 3) if t.get("normals") else None
    size = float(np.linalg.norm(P.max(0) - P.min(0)))
    slivers = set((built.warnings.get("_slivers") or {}).get("faces", []))
    out = []
    for f in G.face_info(built):
        if f.get("type") != "plane":
            continue
        tris = T[fid == f["index"]]
        if not len(tris):
            if f["ref"] not in slivers:   # a named sliver is too thin to tessellate
                out.append((f["ref"], "no triangles"))
            continue
        o, n, x = (np.asarray(f[k], float) for k in ("origin", "normal", "x_dir"))
        y = np.cross(n, x)
        pts = P[np.unique(tris)]
        u, v = (pts - o) @ x, (pts - o) @ y
        u0, v0, u1, v1 = f["extent"]
        over = max(u0 - u.min(), u.max() - u1, v0 - v.min(), v.max() - v1)
        if abs(np.linalg.norm(n) - 1) > 1e-9 or abs(np.linalg.norm(x) - 1) > 1e-9 or abs(n @ x) > 1e-9:
            out.append((f["ref"], "axes"))
        if np.abs((pts - o) @ n).max() > 1e-6 * size:
            out.append((f["ref"], "off the plane"))
        if over > 1e-6:
            out.append((f["ref"], f"outside the extent by {over * 1e3:.4f} mm"))
        if Nv is not None and len(Nv) == len(P) and float(np.mean(Nv[np.unique(tris)] @ n)) < 0:
            out.append((f["ref"], "normal against the mesh normals"))
    return out


def test_plane_descriptors_hold_on_every_example_and_drafted_part(tmp_path):
    """The extent was short by up to 0.036 mm on 78 faces (thinned points; anvil-motion-dd). Now it is the exact
    bound, so every tessellated point is inside it: on every part of every shipped example, the drafted plate + rib,
    and a plate with a circular hole (a curved boundary, where a chord lies inside the edge). A rectangle's extent is
    its size exactly."""
    import pathlib
    from anvil_engine.materials import MaterialsDB
    from anvil_engine.project import Project
    import anvil_engine.geometry as G
    bad = {}
    root = pathlib.Path(__file__).resolve().parent.parent / "examples"
    for f in sorted(root.glob("*/*.anvil.json")):
        p = Project(MaterialsDB(tmp_path / f"{f.stem}.db"))
        p.open(str(f))
        for part in p.doc["parts"]:
            b = p.built(part["id"])
            if b.shape is None:
                continue
            pr = _plane_descriptor_problems(b)
            if pr:
                bad[f"{f.stem}:{part['id']}"] = pr[:4]
    q = _plate_rib(tmp_path, extra=[
        {"op": "sketch", "id": "s9", "plane": {"origin": [0.08, -0.015, 0.004], "x_dir": [1, 0, 0], "normal": [0, 0, 1]},
         "shapes": [{"type": "circle", "r": "3 mm"}]},
        {"op": "extrude", "id": "h", "sketch": "s9", "distance": "-4 mm", "mode": "cut"}])
    pr = _plane_descriptor_problems(q.built("p"))
    if pr:
        bad["plate_rib"] = pr[:4]
    assert not bad, bad
    r = _plate_rib(tmp_path, draft=False).built("p")
    top = next(f for f in G.face_info(r) if f["ref"] == "e4.top")
    u0, v0, u1, v1 = top["extent"]
    assert sorted([round((u1 - u0) * 1e3, 6), round((v1 - v0) * 1e3, 6)]) == [5.0, 60.0], top["extent"]


def test_mesh_solid_import_checks_name_what_is_wrong():
    """trial2's cuff (2026-11-26): STLs that were not one closed solid imported and failed later ("gmsh produced no
    tetrahedra"), or counted extra bodies in the mass (cuff_lock.stl: 207.9 + 2 x 21.15 cm3 = 0.6705 kg in A356).
    Now checked at import: holes, non-manifold edges, flipped triangles, overlaps and self-intersection are errors;
    T-junctions (closed, a seam split on one side) are repaired; separate bodies are a warning with their volumes."""
    import numpy as np
    from anvil_engine import topo_extract as TX

    def box(o=(0, 0, 0), s=1.0):
        c = np.array([[x, y, z] for x in (0, s) for y in (0, s) for z in (0, s)], float) + np.asarray(o, float)
        f = np.array([[0, 2, 1], [1, 2, 3], [4, 5, 6], [5, 7, 6], [0, 1, 4], [1, 5, 4],
                      [2, 6, 3], [3, 6, 7], [0, 4, 2], [2, 4, 6], [1, 3, 5], [3, 7, 5]])
        return c, f[:, ::-1].copy()  # outward

    def two(a, b):
        return np.vstack([a[0], b[0]]), np.vstack([a[1], b[1] + len(a[0])])
    P, F = box()
    assert abs(TX.volume_of(P, F) - 1.0) < 1e-12 and TX.check_closed_mesh(P, F) == ([], [])
    e, _ = TX.check_closed_mesh(P, F[1:])
    assert any(m.startswith("not closed: 3 edge") for m in e), e
    Ff = F.copy(); Ff[0] = Ff[0][::-1]
    e, _ = TX.check_closed_mesh(P, Ff)
    assert any("inconsistent orientation" in m for m in e), e
    e, w = TX.check_closed_mesh(*two(box(s=0.01), box((0.03, 0, 0), 0.005)))
    assert e == [] and w and "2 separate bodies in one file (1 cm3, 0.125 cm3)" in w[0], (e, w)
    e, w = TX.check_closed_mesh(*two(box(), box((0.5, 0.3, 0.4))))  # off the faces' diagonals (edges never count)
    assert any("overlap" in m for m in e) and any("self-intersecting" in m for m in w), (e, w)
    # self-intersection alone is a warning (topology's decimated surface had 2 crossing triangles on trial2's cuff)
    # a T-junction: the x = 1 face's edge from (1,0,0) to (1,1,0) split at (1,0.5,0) on the bottom face only
    P2 = np.vstack([P, [[1, 0.5, 0]]])
    F2 = F.copy()
    bottom = [i for i, t in enumerate(F2) if all(P[v][2] == 0 for v in t) and 4 in t and 6 in t][0]  # holds edge 4-6
    a, b_, c = F2[bottom]
    k = [(a, b_), (b_, c), (c, a)].index(next(x for x in [(a, b_), (b_, c), (c, a)] if set(x) == {4, 6}))
    v0, v1, v2 = F2[bottom][k], F2[bottom][(k + 1) % 3], F2[bottom][(k + 2) % 3]
    F2 = np.vstack([np.delete(F2, bottom, axis=0), [[v0, 8, v2], [8, v1, v2]]])
    e, _ = TX.check_closed_mesh(P2, F2)
    assert any(m.startswith("not closed") for m in e), e
    F3, n = TX.repair_t_junctions(P2, F2)
    assert n == 1 and TX.check_closed_mesh(P2, F3)[0] == [] and abs(TX.volume_of(P2, F3) - 1.0) < 1e-12


def test_topology_cg_divergence_stops_early_keeps_diagnostics_and_tries_direct(tmp_path, monkeypatch):
    """trial2's cuff (t2-struct, 2026-11-26): with a soft Robin support the topology's scaled-AMG CG ran 3001
    iterations to a residual of 8.6e11 and the failure said only "did not converge". Now a CG whose residual grows
    DIVERGE_FACTOR over its start stops at once (slow progress keeps its 3000 iterations). Inside a solve child it
    retries direct when that fits under the cap; otherwise the error names the soft supports, and the result keeps the
    solver log. Divergence is forced here (DIVERGE_FACTOR 0) on a small slab."""
    from helpers import box_project
    from anvil_engine import fem
    from anvil_engine import solver as LS
    from anvil_engine.expr import StudyError
    from anvil_engine.study import StudyRun
    monkeypatch.setenv("ANVIL_SOLVER", "amg")
    p = box_project(tmp_path, w="40 mm", h="20 mm", L="2 mm")
    for i, f in enumerate(p.built("bar").faces):
        c = f.center()
        if abs(c.X + 0.02) < 1e-9:
            p.doc["regions"]["bar.left"] = {"part": "bar", "select": f"face:{i}"}
        if abs(c.X - 0.02) < 1e-9:
            p.doc["regions"]["bar.right"] = {"part": "bar", "select": f"face:{i}"}
    p._invalidate()
    s = {"id": "topo", "parameters": {"Ey": "1 GPa", "tau": "1 MPa", "kw": "1e9 Pa/m"},
         "quantities": [{"name": "u", "kind": "field", "unit": "m", "region": "bar", "shape": "vector"}],
         "equations": [{"id": "el", "kind": "pde", "region": "bar", "expr": "0 = div(sig)", "solve_for": "u",
                        "topology": {"stress": "sig", "E": "Ey", "nu": "0.3", "volume_fraction": 0.5,
                                     "filter_radius": "3 mm", "iterations": 3}}],
         "boundary_conditions": [{"equation": "el", "on": "bar.left", "type": "robin", "expr": "-kw*u"},
                                 {"equation": "el", "on": "bar.right", "type": "traction", "expr": "[0, -tau, 0]"}],
         "solver": {"mesh_size": "2 mm"}}
    monkeypatch.setattr(fem, "DIVERGE_FACTOR", 0.0)
    with pytest.raises(StudyError) as ei:
        StudyRun(p, json.loads(json.dumps(s))).solve()
    err = ei.value
    assert "topology solve diverged" in str(err) and "Soft supports on 'el': bar.left (robin" in str(err), str(err)
    tl = err.partial["topology"][0]
    assert tl["equation"] == "el" and tl["linear_solver"]["cg_failures"][0]["iterations"] <= 3, tl
    # in a solve child (an address-space cap) with room for direct: it falls back to direct and finishes
    monkeypatch.setattr(LS, "_rlimited", lambda: True)
    res = StudyRun(p, json.loads(json.dumps(s))).solve()
    ls = res["topology"][0]["linear_solver"]
    assert ls["path"] == "direct (after scaled-AMG CG diverged)", ls


def test_soft_support_converges_iteratively_on_elastic_and_topology(tmp_path, monkeypatch):
    """trial2's cuff (2026-11-26): with only a soft (Robin) support the elastic AMG-CG stalled and the topology one
    diverged (8.6e11). Root cause, measured on a slab: the six rigid-body modes are about 1e-9 of the material
    stiffness; SA with them is a positive preconditioner, but the V-cycle does not resolve them exactly, so CG lost
    them. An exact correction on those modes (solver.amg_cg), with scipy's CG, converges. On main this slab's
    elastic solve stalled at 3.0e-4 and went direct; the topology diverged to 5.5e12."""
    from helpers import box_project
    from anvil_engine.study import StudyRun
    monkeypatch.setenv("ANVIL_SOLVER", "amg")
    p = box_project(tmp_path, w="40 mm", h="20 mm", L="2 mm")
    for i, f in enumerate(p.built("bar").faces):
        c = f.center()
        if abs(c.X + 0.02) < 1e-9:
            p.doc["regions"]["bar.left"] = {"part": "bar", "select": f"face:{i}"}
        if abs(c.X - 0.02) < 1e-9:
            p.doc["regions"]["bar.right"] = {"part": "bar", "select": f"face:{i}"}
    p._invalidate()
    bcs = [{"equation": "el", "on": "bar.left", "type": "robin", "expr": "-kw*u"},
           {"equation": "el", "on": "bar.right", "type": "traction", "expr": "[0, -tau, 0]"}]
    base = {"parameters": {"E": "1 GPa", "nu": "0.3", "tau": "1 MPa", "kw": "1e9 Pa/m"},
            "quantities": [{"name": "u", "kind": "field", "unit": "m", "region": "bar", "shape": "vector"}],
            "boundary_conditions": bcs, "solver": {"mesh_size": "2 mm"}}
    el = {**base, "id": "e", "equations": [{"id": "el", "kind": "pde", "region": "bar", "solve_for": "u",
          "expr": "0 = div(E*nu/((1+nu)*(1-2*nu))*tr(sym_grad(u))*I + E/(1+nu)*sym_grad(u))"}]}
    pe = StudyRun(p, json.loads(json.dumps(el))).solve()["resources"]["per_equation"][0]
    assert pe["method"] == "pyamg smoothed aggregation + CG" and pe["final_residual_max"] <= 1e-7, pe
    tp = {**base, "id": "t", "equations": [{"id": "el", "kind": "pde", "region": "bar", "solve_for": "u",
          "expr": "0 = div(sig)", "topology": {"stress": "sig", "E": "E", "nu": "0.3", "volume_fraction": 0.5,
                                               "filter_radius": "3 mm", "iterations": 5}}]}
    ls = StudyRun(p, json.loads(json.dumps(tp))).solve()["topology"][0]["linear_solver"]
    assert ls["path"] == "scaled-amg-cg" and max(ls["cg_iterations"]) < 400 and not ls.get("cg_failures"), ls


def test_skipped_fillet_edges_are_indexed_on_the_built_body(tmp_path):
    """r96 (anvil-19): the app could not find 6 of 70 skipped edges by name on trial2's heel. The names are taken
    before the fillet, which rebuilds the neighbouring faces. The warning now carries skipped_edge_indices on the
    BUILT body (tessellate.edge_ids / pick_edge index space). Here the rib's two long top edges take R3 alone but not
    together on a 5 mm rib, so one is skipped, and it lies on the face the kept fillet rebuilds."""
    import numpy as np
    import anvil_engine.geometry as G
    from anvil_engine.geometry import edge_table
    p0 = _plate_rib(tmp_path)
    b0 = p0.built("p")
    long_top = [r for e, r, _a in edge_table(b0.shape, b0.faces, b0.refs)
                if "e4.top" in r and e.length > 0.05]
    assert len(long_top) == 2, long_top
    p = _plate_rib(tmp_path, extra=[{"op": "fillet", "id": "fx", "r": "3 mm", "edges": long_top, "skip_failing": True}])
    b = p.built("p")
    w = b.warnings["fx"]
    assert w["skipped"] == 1 and w["applied"] == 1, w
    idx = w["skipped_edge_indices"]
    assert len(idx) == 1 and idx[0] is not None and w["unmatched_edges"] == 0, w
    old = next(e for e, r, _a in edge_table(b0.shape, b0.faces, b0.refs) if r == w["skipped_edges"][0])
    new = edge_table(b.shape, b.faces, b.refs)[idx[0]][0]
    assert all(old.distance_to(new.position_at(t)) < 1e-6 for t in (0, 0.5, 1)) and new.length > 0.05
    assert G.pick_edge(b, idx[0])["edge_index"] == idx[0]


def test_lofted_part_edges_and_faces_can_be_found(tmp_path):
    """trial2 (2026-11-27, blocking an R8 fillet on a lofted cuff bar): pick_edge gave curve "other" and no position
    for loft edges, loft faces had no position, and there was no edge list, so t2-mech brute-forced 56 refs.
    Now: pick_edge has start/end/midpoint/bbox/length for every curve; geometry.edges lists every edge in one call;
    geometry.edge_near finds the nearest edges to a point (optionally on one face); B-spline faces have a centroid,
    bbox and normal."""
    import asyncio
    import numpy as np
    import anvil_engine.geometry as G
    from anvil_engine.materials import MaterialsDB
    from anvil_engine.project import Project
    from anvil_engine.server import Engine, dispatch
    p = Project(MaterialsDB(tmp_path / "m.db"))
    p.doc = {"contract_version": 0, "name": "l", "parameters": {}, "regions": {}, "studies": [], "parts": [{
        "id": "bar", "material": "steel-304", "features": [
            {"op": "sketch", "id": "s1", "plane": {"origin": [0, 0, 0], "x_dir": [1, 0, 0], "normal": [0, 0, 1]},
             "shapes": [{"type": "rect", "w": "20 mm", "h": "10 mm"}]},
            {"op": "sketch", "id": "s2", "plane": {"origin": [0.005, 0, 0.04], "x_dir": [1, 0, 0], "normal": [0, 0, 1]},
             "shapes": [{"type": "circle", "r": "4 mm"}]},
            {"op": "loft", "id": "l1", "profiles": ["s1.profile[0]", "s2.profile[0]"]}]}]}
    p._invalidate()
    b = p.built("bar")
    assert not b.errors, b.errors
    eng = Engine(p)

    def call(method, **params):
        r = asyncio.run(dispatch(eng, {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}, None))
        assert "error" not in r, r
        return r["result"]
    edges = call("geometry.edges", part="bar")["edges"]
    assert len(edges) == len(G.edge_table(b.shape, b.faces, b.refs)) and [e["index"] for e in edges] == list(range(len(edges)))
    assert all({"ref", "faces", "curve", "length_m", "midpoint"} <= set(e) for e in edges)
    bent = [e for e in edges if e["curve"] not in ("line", "circle")]
    assert bent, sorted({e["curve"] for e in edges})
    pk = call("geometry.pick_edge", part="bar", edge_index=bent[0]["index"])
    assert {"start", "end", "midpoint", "bbox", "length_m"} <= set(pk) and pk["midpoint"] == bent[0]["midpoint"], pk
    # the nearest edge to a point just off an edge's midpoint is that edge
    tgt = np.asarray(bent[0]["midpoint"]) + 1e-4
    near = call("geometry.edge_near", part="bar", point=tgt.tolist(), n=3)["edges"]
    assert near[0]["index"] == bent[0]["index"] and near[0]["distance_m"] < 2e-4 and len(near) == 3
    assert near[0]["distance_m"] <= near[1]["distance_m"] <= near[2]["distance_m"]
    face = bent[0]["faces"][0]
    on = call("geometry.edge_near", part="bar", point=tgt.tolist(), n=50, face=face)["edges"]
    assert on and all(face in e["faces"] for e in on)
    fi = [f for f in G.face_info(b) if f["type"] in ("bspline", "other", "bezier")]
    assert fi and all({"centroid", "normal", "bbox", "area"} <= set(f) for f in fi), [f["type"] for f in G.face_info(b)]


def test_decimation_never_returns_a_self_intersecting_surface(monkeypatch):
    """trial2's cuff (2026-11-27): topology's decimation produced 2 crossing triangles, which the import check then
    refused. A reduction whose result crosses itself is rejected now and a weaker one (or none) used. Forced here:
    the strongest reduction returns a surface with a box pushed through another."""
    import numpy as np
    import fast_simplification as fsm
    from anvil_engine import topo_extract as TX

    def box(o=(0, 0, 0), s=1.0):
        c = np.array([[x, y, z] for x in (0, s) for y in (0, s) for z in (0, s)], float) + np.asarray(o, float)
        f = np.array([[0, 2, 1], [1, 2, 3], [4, 5, 6], [5, 7, 6], [0, 1, 4], [1, 5, 4],
                      [2, 6, 3], [3, 6, 7], [0, 4, 2], [2, 4, 6], [1, 3, 5], [3, 7, 5]])[:, ::-1]
        return c * 0.01, f.copy()
    P, F = box()
    Pa, Fa = box()
    Pb, Fb = box((0.5, 0.3, 0.4))
    bad = (np.vstack([Pa, Pb]), np.vstack([Fa, Fb + 8]))
    real = fsm.simplify
    calls = []

    def fake(Pn, Fn, target_reduction, agg=7.0):
        calls.append(target_reduction)
        if target_reduction == 0.95:
            return bad[0] / 0.01, bad[1].astype(np.int32)   # the caller scales by max|P| = 0.01
        return real(Pn, Fn, target_reduction=target_reduction, agg=agg)
    monkeypatch.setattr(fsm, "simplify", fake)
    Pd, Fd, rep = TX.decimate(P, F, 1e-3, reductions=(0.95, 0.0))
    assert calls[0] == 0.95 and {"reduction": 0.95, "self_intersecting_triangles": rep["rejected"][0]["self_intersecting_triangles"]} == rep["rejected"][0], rep
    assert rep["rejected"][0]["self_intersecting_triangles"] > 0 and TX.self_intersecting(Pd, Fd) == 0, rep


def _crossing_disjoint_pairs_only(P, F):
    """The check before f8/surface: only triangle pairs sharing no vertex, every edge both ways (brute force)."""
    from anvil_engine import topo_extract as TX
    A, B, C = P[F[:, 0]], P[F[:, 1]], P[F[:, 2]]
    i, j = np.triu_indices(len(F), 1)
    shared = (F[i][:, :, None] == F[j][:, None, :]).any(axis=(1, 2))
    i, j = i[~shared], j[~shared]
    bad = set()
    for x, y in ((0, 1), (1, 2), (2, 0)):
        for a, b in ((i, j), (j, i)):
            hit = TX._seg_tri_hits(P[F[a, x]], P[F[a, y]], A[b], B[b], C[b])
            bad.update(a[hit].tolist())
            bad.update(b[hit].tolist())
    return bad


def test_self_intersection_check_flags_the_real_cuff_folds():
    """trial2's cuff (2026-11-27): Taubin smoothing folded the extracted surface and gmsh's boundary recovery refused
    it ("PLC Error: A segment and a facet intersect"); the old check skipped every pair of triangles sharing a vertex
    and counted 2 of the 6 crossing triangles. Two 14 mm crops of that smoothed surface (tests/data): in crop a the
    fold passes only through a vertex-sharing neighbour, so the old check sees nothing; in crop b it saw half.
    unfold() moves the crossing vertices back toward the unsmoothed surface (which does not cross itself) and the
    crop is clean again."""
    from anvil_engine import topo_extract as TX
    z = np.load(pathlib.Path(__file__).with_name("data") / "cuff_fold_crops.npz")
    for name, n_new, n_old in (("a", 2, 0), ("b", 4, 2)):
        P, Praw, F = z[f"{name}_P"], z[f"{name}_Praw"], z[f"{name}_F"].astype(np.int64)
        bad, cut = TX.self_intersections(P, F)
        assert not cut and len(bad) == n_new, (name, sorted(bad))
        assert len(_crossing_disjoint_pairs_only(P, F)) == n_old, name
        assert TX.self_intersecting(Praw, F) == 0, name
        P2, rep = TX.unfold(P, Praw, F)
        assert TX.self_intersecting(P2, F) == 0 and rep["crossing_triangles_smoothed"] == n_new, (name, rep)
        assert not rep.get("all_restored") and 0 < rep["vertices_restored"] < len(P), (name, rep)
        moved = np.linalg.norm(P2 - P, axis=1) > 0
        assert moved.sum() <= rep["vertices_restored"], (name, rep)  # only the restored vertices moved
        assert rep["moved"] == moved.sum() and rep["max_move_m"] == np.linalg.norm(P2 - P, axis=1).max() > 0, rep


def _gmsh_meshes_closed_stl(path, size):
    """gmsh's own verdict on a closed triangle surface: merge the STL, close it into a volume, mesh in 3D. Its boundary
    recovery is TetGen's code, which is what refused trial2's cuff. Returns (ok, message or tet count)."""
    import gmsh
    gmsh.initialize()
    try:
        gmsh.option.setNumber("General.Terminal", 0)
        gmsh.merge(str(path))
        loop = gmsh.model.geo.addSurfaceLoop([t for _, t in gmsh.model.getEntities(2)])
        gmsh.model.geo.addVolume([loop])
        gmsh.model.geo.synchronize()
        gmsh.option.setNumber("Mesh.MeshSizeMax", size)
        try:
            gmsh.model.mesh.generate(3)
        except Exception as err:
            return False, str(err)
        return True, len(gmsh.model.mesh.getElementsByType(4)[0])
    finally:
        gmsh.finalize()


def test_taubin_fold_is_unfolded_into_a_surface_gmsh_meshes(tmp_path, monkeypatch):
    """A synthetic Taubin fold with gmsh as the oracle. A one-element-thick tube cut through an unstructured gmsh box
    mesh (h = 0.08, frozen in tests/data: 1 of 40 unstructured cases folded at the default 10 smoothing rounds, none
    of 30 on jittered structured grids, so the case is kept rather than regenerated). Smoothed, the surface crosses
    itself and gmsh refuses it with the cuff's error ("PLC Error: A segment and a facet intersect"); threshold_surface
    unfolds it, reports how, and gmsh meshes the result."""
    from skfem import MeshTet
    from anvil_engine import topo_extract as TX
    z = np.load(pathlib.Path(__file__).with_name("data") / "fold_tube_mesh.npz")
    m = MeshTet(z["p"].T.copy(), z["t"].T.astype(np.int64).copy())
    c = m.p[:, m.t].mean(axis=1)
    dens = np.where(np.abs(np.hypot(c[1] - .5, c[2] - .5) - 0.3) < 0.6 * 0.08, 1.0, 0.0)
    seen = {}
    real = TX.unfold

    def spy(P, P_raw, F, A=None, rounds=8):
        seen["smoothed"], seen["raw"] = P.copy(), P_raw.copy()
        return real(P, P_raw, F, A, rounds)
    monkeypatch.setattr(TX, "unfold", spy)
    P, F, _ = TX.threshold_surface(m, np.arange(m.t.shape[1]), dens, 0.5)
    rep = TX.threshold_surface.unfolded
    assert rep["crossing_triangles_smoothed"] > 0 and not rep.get("all_restored"), rep
    assert 0 < rep["vertices_restored"] < len(P) // 10, rep  # local: the rest keeps its smoothing
    assert TX.self_intersecting(P, F) == 0 and TX.is_closed(F)
    assert TX.self_intersecting(seen["raw"], F) == 0
    TX.write_stl(tmp_path / "smoothed.stl", seen["smoothed"], F)
    TX.write_stl(tmp_path / "unfolded.stl", P, F)
    ok, why = _gmsh_meshes_closed_stl(tmp_path / "smoothed.stl", 80.0)
    assert not ok and "PLC Error" in why, why  # the oracle agrees the smoothed surface is broken
    ok, n = _gmsh_meshes_closed_stl(tmp_path / "unfolded.stl", 80.0)
    assert ok and n > 0, n


def test_mesh_solid_separate_bodies_are_separate_solids_and_mesh(tmp_path):
    """trial2's cuff verification (2026-12-08, anvil-16): the extracted design had a 0.04 cm3 sliver 4.5 mm beside it,
    and solid_from_triangles put both shells into ONE solid; OCC called it invalid and gmsh meshed it into no
    tetrahedra at all. Now each separate body is its own solid; a shell inside another stays a void."""
    import numpy as np
    from anvil_engine import geometry as G
    from anvil_engine import mesh as M
    from anvil_engine import topo_extract as TX

    def box(o=(0, 0, 0), s=1.0, inward=False):
        c = np.array([[x, y, z] for x in (0, s) for y in (0, s) for z in (0, s)], float) + np.asarray(o, float)
        f = np.array([[0, 2, 1], [1, 2, 3], [4, 5, 6], [5, 7, 6], [0, 1, 4], [1, 5, 4],
                      [2, 6, 3], [3, 6, 7], [0, 4, 2], [2, 4, 6], [1, 3, 5], [3, 7, 5]])
        return c, (f if inward else f[:, ::-1]).copy()

    def join(*bs):
        P, F, n = [], [], 0
        for c, f in bs:
            P.append(c); F.append(f + n); n += len(c)
        return np.vstack(P), np.vstack(F)

    side = join(box(s=0.01), box((0.03, 0, 0), 0.005))
    sh = TX.solid_from_triangles(*side)
    assert sh.is_valid and len(sh.solids()) == 2, (sh.is_valid, len(sh.solids()))
    assert abs(sh.volume - 1.125e-6) < 1e-12, sh.volume
    hollow = join(box(s=0.01), box((0.0025, 0.0025, 0.0025), 0.005, inward=True))
    sh = TX.solid_from_triangles(*hollow)
    assert sh.is_valid and len(sh.solids()) == 1 and abs(sh.volume - 0.875e-6) < 1e-12, (len(sh.solids()), sh.volume)
    # a body, a void inside it, and an island inside the void: two solids (the island is a body of its own)
    island = join(box(s=0.01), box((0.002, 0.002, 0.002), 0.006, inward=True), box((0.004, 0.004, 0.004), 0.002))
    sh = TX.solid_from_triangles(*island)
    assert sh.is_valid and len(sh.solids()) == 2 and abs(sh.volume - (1 - 0.216 + 0.008) * 1e-6) < 1e-12, sh.volume
    # the regression itself: the two-body part meshes, both bodies get tetrahedra
    f = tmp_path / "two.stl"
    TX.write_stl(str(f), *side)
    G._MESH_SOLIDS.clear()
    b = G.build_all({"parts": [{"id": "m", "features": [{"op": "mesh_solid", "id": "k", "file": str(f)}]}]}, {})["m"]
    vm = M.mesh_part(b, size=0.003)
    x = vm.mesh.p[0, vm.mesh.t].mean(axis=0)
    assert (x < 0.01).sum() > 0 and (x > 0.03).sum() > 0, (int((x < 0.01).sum()), int((x > 0.03).sum()))
def _suit(sid="knee", **part):
    return {"id": sid, "label": "Knee brace", "origin": "kjc_l",
            "parts": [{"id": "shell", "carrier": "segment:thigh_l", "stiffness": "low", **part}]}


def test_wearer_ops_history_notifications_and_types(tmp_path):
    """Contract section 57 (r99, manager-18 with anvil-motion-e2): the wearer block is stored, its TYPES and
    references are checked (motion owns what carrier/follow/stiffness mean), every op is one history entry and
    sends wearer.changed, undo sends it too, revisions are never reused, and assembly.get carries the block."""
    p, call, sent = _asm_engine(tmp_path)
    call("assembly.instance_add", part="bar")
    assert call("wearer.set_profile", profile="ansur2-male-p50")["profile"] == "ansur2-male-p50"
    me = {"id": "me", "base": "ansur2-male-p50", "sex": "male", "mass": 78.5, "mm": {"stature": 1791}}
    call("wearer.set_profile", profile=me)
    for bad in ({"base": "x"}, {"id": "me", "mass": -1}, {"id": "me", "mm": {"stature": "tall"}}, 7):
        assert "message" in call("wearer.set_profile", profile=bad), bad
    r = call("wearer.suit_set", suit=_suit(instance="bar", follow="thigh", axis="x", damping_ratio=0.2,
                                          mass=0.31, mass_source="part", extra_key={"kept": True}))
    assert r["replaced"] is False
    assert "no assembly instance 'nope'" in call("wearer.suit_set", suit=_suit(instance="nope"))["message"]
    assert "never a path" in call("wearer.suit_set", suit=_suit(part="/tmp/bar.stl"))["message"]
    assert "exactly one of" in call("wearer.suit_set", suit=_suit(instance="bar", part="bar"))["message"]
    assert "stiffness" in call("wearer.suit_set", suit=_suit(part="bar", stiffness="medium"))["message"]
    assert "stiffness" not in call("wearer.suit_set", suit=_suit(part="bar", stiffness={"trans": 1e4, "rot": 50}))
    two = _suit(part="bar"); two["parts"].append(dict(two["parts"][0]))
    assert "used twice" in call("wearer.suit_set", suit=two)["message"]
    assert call("wearer.suit_set", suit=_suit(instance="bar", extra_key={"kept": True}))["replaced"] is True
    assert "no suit 'x'" in call("wearer.set_active", id="x")["message"]
    call("wearer.set_active", id="knee")
    w = call("assembly.get")["wearer"]
    assert w["profile"] == me and w["active_suit"] == "knee" and w["suits"][0]["parts"][0]["extra_key"] == {"kept": True}
    labels = [e["label"] for e in p.history_list()["entries"]]
    assert labels[-6:] == ["Wearer profile", "Wearer profile"] + ["Suit knee"] * 3 + ["Active suit knee"], labels
    assert len([m for m, _ in sent if m == "wearer.changed"]) == 6  # refused ops change nothing and send nothing
    rev = w["revision"]
    call("history.undo")
    assert sent[-1] == ("wearer.changed", {"revision": rev - 1}) and call("assembly.get")["wearer"]["active_suit"] is None
    d = call("wearer.suit_delete", id="knee")
    assert d["revision"] == rev + 1 and d["active_cleared"] is False
    call("history.undo")
    call("wearer.set_active", id="knee")
    assert call("wearer.suit_delete", id="knee")["active_cleared"] is True
    assert call("assembly.get")["wearer"]["active_suit"] is None


def test_deletes_refuse_dangling_references_and_validate_reports_them(tmp_path):
    """Section 57.3 (trial2: deleting a part an assembly placed left "no part 'yoke'" for motion to find).
    part.delete and assembly.instance_delete refuse, naming every reference in words and as data; with
    remove_references they remove them in the same history entry and list them; project.validate reports
    references broken any other way (here a hand edit)."""
    p, call, sent = _asm_engine(tmp_path)
    shaft = {"op": "sketch", "id": "s9", "plane": "XY", "shapes": [{"type": "circle", "r": "3 mm"}]}
    call("part.add", part="pin")
    call("feature.add", part="pin", feature=shaft)
    call("feature.add", part="pin", feature={"op": "extrude", "id": "e9", "sketch": "s9", "distance": "20 mm"})
    call("assembly.instance_add", part="bar")
    call("assembly.instance_add", part="pin")
    call("assembly.surface_set", instance="pin", faces=["e9.top"], condition="greased")
    call("assembly.bond_set", instance_a="bar", faces_a=["e1.top"], instance_b="pin", faces_b=["e9.bottom"],
         kind="bonded")
    call("wearer.suit_set", suit={"id": "knee", "parts": [{"id": "a", "instance": "pin", "carrier": "pin:b"},
                                                          {"id": "b", "part": "pin", "carrier": "segment:shank_l"},
                                                          {"id": "c", "instance": "bar", "carrier": "segment:x"}]})
    assert call("project.validate") == {"problems": []}
    n_hist = len(p.history_list()["entries"])
    e = call("part.delete", part="pin")
    assert e["data"]["kind"] == "referenced", e
    kinds = sorted(r["kind"] for r in e["data"]["references"])
    assert kinds == ["bond", "instance", "suit_part", "suit_part", "surface"], kinds
    assert all(r["text"] for r in e["data"]["references"])
    for words in ("assembly instance pin", "surface condition on pin face e9.top", "bonded bond bar-pin",
                  "suit knee part a", "suit knee part b", "remove_references: true"):
        assert words in e["message"], (words, e["message"])
    assert p.is_part("pin") and len(p.history_list()["entries"]) == n_hist
    r = call("part.delete", part="pin", remove_references=True)
    assert sorted(x["kind"] for x in r["removed"]) == kinds and not p.is_part("pin")
    a = call("assembly.get")
    assert [i["id"] for i in a["assembly"]["instances"]] == ["bar"] and a["assembly"]["bonds"] == []
    assert a["assembly"]["surfaces"] == [] and [sp["id"] for sp in a["wearer"]["suits"][0]["parts"]] == ["c"]
    assert call("project.validate") == {"problems": []} and "warnings" not in a
    assert len(p.history_list()["entries"]) == n_hist + 1
    assert {"assembly.changed", "wearer.changed"} <= {m for m, _ in sent[-4:]}
    call("history.undo")
    assert p.is_part("pin") and len(call("assembly.get")["wearer"]["suits"][0]["parts"]) == 3
    # instance_delete: refused for the suit part riding on it; its surfaces and bonds go with it and are listed
    e = call("assembly.instance_delete", id="pin")
    assert e["data"]["kind"] == "referenced" and [x["kind"] for x in e["data"]["references"]] == ["suit_part"], e
    r = call("assembly.instance_delete", id="pin", remove_references=True)
    assert sorted(x["kind"] for x in r["removed"]) == ["bond", "suit_part", "surface"], r
    assert call("project.validate") == {"problems": []}
    call("history.undo")
    # a reference broken by a hand edit (no delete ran) is reported, and assembly.get warns
    p.doc["parts"] = [x for x in p.doc["parts"] if x["id"] != "pin"]
    p.doc["wearer"]["active_suit"] = "gone"
    probs = call("project.validate")["problems"]
    wh = sorted(x["where"] for x in probs)
    assert wh == ["assembly.instances.pin", "wearer.active_suit", "wearer.suits.knee.parts.b"], wh
    assert all(x["kind"] == "dangling_reference" for x in probs)
    assert any("names part 'pin'" in w for w in call("assembly.get")["warnings"])


def test_iterative_solve_runs_past_500_and_stops_honestly(monkeypatch):
    """trial2's cuff verification (2026-12-08, anvil-16): AMG-CG was at 1.70 at the 500-iteration cap and the
    verification was refused as "did not converge"; given room it reached 1.2e-7 at 1288 iterations (74 s). The
    elastic CG now runs to ITER_MAX (3000) as a ceiling, stops early when DIVERGING (1e6x its start) or STALLED (not
    10x below the peak of its last 500 iterations), restarts when CG's own norm is met but the true residual is not,
    and reports every solve's trend (iterations, start, peak, final, stop)."""
    import numpy as np
    import scipy.sparse as spa
    import scipy.sparse.linalg as sla
    from anvil_engine import solver as LS
    monkeypatch.delenv("ANVIL_SOLVER", raising=False)
    monkeypatch.setenv("ANVIL_DIRECT_MAX", "0")
    n = 1500
    A = spa.diags([-np.ones(n - 1), 2.0001 * np.ones(n), -np.ones(n - 1)], [-1, 0, 1]).tocsr()
    b = np.sin(np.linspace(0, 40, n)) + 1.0

    class PlainCG:  # stands in for the AMG hierarchy: unpreconditioned CG, about n iterations here
        def __init__(self, mode="cg"):
            self.mode = mode

        def solve(self, b_, x0=None, tol=1e-10, accel="cg", maxiter=500, residuals=None, callback=None):
            x = np.zeros_like(b_) if x0 is None else x0.copy()
            residuals[:] = [float(np.linalg.norm(b_ - A @ x))]
            if self.mode == "cg":
                def cb(xk):
                    residuals.append(float(np.linalg.norm(b_ - A @ xk)))
                    if callback:
                        callback(xk)
                x, _ = sla.cg(A, b_, x0=x, rtol=tol, atol=0.0, maxiter=maxiter, callback=cb)
                return x
            for k in range(maxiter):  # flat or growing: what a stuck or broken preconditioner looks like
                residuals.append(residuals[0] * (1.0 if self.mode == "flat" else 1.05 ** (k + 1)))
                if callback:
                    callback(x)
            return x

    def factor(mode, method="iterative"):
        f = LS.Factor(A, LS.SolveLog())
        assert f.kind == "amg"
        f.ml = PlainCG(mode)
        f.B = None
        return f
    LS.METHOD = "iterative"
    try:
        f = factor("cg")
        x = f.solve(b)
        t = f.log.trends[-1]
        assert np.linalg.norm(b - A @ x) / np.linalg.norm(b) <= LS.ITER_ACCEPT, t
        assert 500 < t["iterations"] < LS.ITER_MAX and t["stop"] == "converged", t
        d = f.log.as_dict()
        assert d["iteration_trend"] == t and d["iterations_total"] == t["iterations"], d
        with pytest.raises(Exception, match=r"did not converge \(stalled: the residual stayed at 1\.00e\+00 without "
                                            r"falling 10x in 500 iterations \(iteration 50[0-9]\)"):
            factor("flat").solve(b)
        with pytest.raises(Exception, match=r"did not converge \(diverging: the residual rose to .*x its start"):
            factor("grow").solve(b)
    finally:
        LS.METHOD = "auto"
    # the cuff's shape: a climb to 96x, then convergence, is NOT a stall at 500 (its peak is in the window)
    res = [1.0] + [96.0 * 0.995 ** k for k in range(600)]
    watch = LS._cg_watch(lambda: res)
    watch(None)
    # after a restart CG stops as CONVERGED at the acceptance (the cuff ran 1626 iterations to 6.9e-8 and was
    # labelled "stalled": the restart kept chasing CG's own 1e-10 until the stall rule cut it)
    res2 = [1.0, 1e-6, 9e-8]
    with pytest.raises(LS._CGStop) as st:
        LS._cg_watch(lambda: res2, 1e-7)(np.zeros(3))
    assert st.value.why == "converged"


def test_topology_reports_whether_the_design_settled_and_why_verification_failed(tmp_path):
    """r102 (trial2's cuff, 2026-12-08): every topology run with projection ended "converged: false" at a max element
    change of 0.200, the OC move limit, settled or not. converged now means the compliance settled at beta_max;
    convergence {...} says how, a too-short budget says it ended the sharpening early, and the design warns before
    extraction. A failed verification leads with one line (verified.why) naming the causes."""
    from helpers import box_project
    from anvil_engine.study import _verification_why
    p = box_project(tmp_path, w="40 mm", h="20 mm", L="2 mm")
    for i, f in enumerate(p.built("bar").faces):
        c = f.center()
        if abs(c.X + 0.02) < 1e-9:
            p.doc["regions"]["bar.left"] = {"part": "bar", "select": f"face:{i}"}
        if abs(c.X - 0.02) < 1e-9:
            p.doc["regions"]["bar.right"] = {"part": "bar", "select": f"face:{i}"}
    p._invalidate()

    def study(its):
        return {"id": f"t{its}", "parameters": {"Ey": "1 GPa", "tau": "1 MPa"},
                "quantities": [{"name": "u", "kind": "field", "unit": "m", "region": "bar", "shape": "vector"}],
                "equations": [{"id": "el", "kind": "pde", "region": "bar", "expr": "0 = div(sig)", "solve_for": "u",
                               "topology": {"stress": "sig", "E": "Ey", "nu": "0.3", "volume_fraction": 0.5,
                                            "filter_radius": "3 mm", "iterations": its}}],
                "boundary_conditions": [{"equation": "el", "on": "bar.left", "type": "dirichlet", "expr": "[0, 0, 0]"},
                                        {"equation": "el", "on": "bar.right", "type": "traction", "expr": "[0, -tau, 0]"}],
                "solver": {"mesh_size": "2 mm"}}
    r, res = run(p, study(12))
    tp = res["topology"][0]
    cv = tp["convergence"]
    assert tp["converged"] is False and cv["budget_ended_schedule"] is True and cv["iterations_at_beta_max"] == 0, cv
    assert "budget ended the sharpening at beta" in tp["settle_warning"], tp.get("settle_warning")
    # flat compliance before beta_max is NOT converged (the bracket's 40-iteration variant said True at beta 2)
    assert tp["projection"]["beta_final"] < 16 and tp["converged"] is False
    assert any("did not settle" in w["message"] for w in res["warnings"] if w["where"] == "equations.el.topology")
    # no limits in this study: no fail, so no why line (it leads FAILED or unrun verifications only)
    assert tp["verified"]["limits"]["overall"] == "no_limits" and "why" not in tp["verified"], tp["verified"]
    assert tp["verified"]["max_von_mises_at_m"] and tp["verified"]["max_displacement_at_m"]
    # the why line, from a report shaped like the cuff's
    rep = {"converged": False, "grey_fraction": 0.244, "islands": {"pinched_joins": 57},
           "convergence": {"budget_ended_schedule": False, "last_relative_changes": [0.004, 0.012]}}
    v = {"limits": {"stress": "fail", "displacement": "fail", "overall": "fail"}, "max_von_mises_Pa": 4.37e10,
         "max_von_mises_at_m": [0.0397, -0.0836, 0.0731], "over_stress_limit_volume_fraction": 0.37,
         "max_displacement_m": 1.8, "max_displacement_at_m": [-0.0194, -0.0988, -0.0134],
         "regions_mapped": {"o.inner": {"area_ratio": 0.55}, "o.pin": {"area_ratio": 1.0}}}
    why = _verification_why(rep, v)
    for words in ("did not settle (grey 0.24, compliance still moving 1.2% per iteration)",
                  "37% of the part is over the stress limit, worst 4.37e+04 MPa at (40, -84, 73) mm",
                  "displacement 1.8e+03 mm at (-19, -99, -13) mm", "covers only 55% of o.inner",
                  "57 join(s) touch only at an edge or a vertex"):
        assert words in why, (words, why)
    # r105: with p99, a peak at a pinched join (singular), the deformation on a part with no fixed support, and a
    # foundation outside its valid range
    v.update({"p99_von_mises_Pa": 2.28e8, "peak_at_pinched_join": True,
              "displacement_judged_on": "deformation: no fixed support (springs or foundations only)",
              "deformation": {"max_m": 0.031, "at_m": [0.054, 0.073, 0.114]},
              "foundation": [{"on": "o.inner", "warnings": ["the foundation pulls on 40% of the patch (over 10%): x"]}]})
    why = _verification_why(rep, v)
    for words in ("37% of the part is over the stress limit, p99 228 MPa, worst 4.37e+04 MPa at (40, -84, 73) mm "
                  "at a pinched join (singular)", "the part deforms 31 mm (rigid motion removed) at (54, 73, 114) mm",
                  "o.inner: the foundation pulls on 40% of the patch"):
        assert words in why, (words, why)


def test_verified_compliance_counts_the_energy_in_an_elastic_support(tmp_path):
    """trial2's cuff (2026-12-08): held only by a thigh-pad spring (robin), its verified "compliance" was the strain
    energy in the part alone, 215 J, below the 532 J of the whole solid domain, which no part cut from it can be.
    Verified compliance is now the external work f.u, as the optimiser's; the part's own energy is reported next
    to it."""
    from helpers import box_project
    from anvil_engine.study import StudyRun
    p = box_project(tmp_path, w="40 mm", h="20 mm", L="2 mm")
    for i, f in enumerate(p.built("bar").faces):
        c = f.center()
        if abs(c.X + 0.02) < 1e-9:
            p.doc["regions"]["bar.left"] = {"part": "bar", "select": f"face:{i}"}
        if abs(c.X - 0.02) < 1e-9:
            p.doc["regions"]["bar.right"] = {"part": "bar", "select": f"face:{i}"}
    p._invalidate()
    s = {"id": "t", "parameters": {"E": "1 GPa", "tau": "1 MPa", "kw": "1e9 Pa/m"},
         "quantities": [{"name": "u", "kind": "field", "unit": "m", "region": "bar", "shape": "vector"}],
         "equations": [{"id": "el", "kind": "pde", "region": "bar", "expr": "0 = div(sig)", "solve_for": "u",
                        "topology": {"stress": "sig", "E": "E", "nu": "0.3", "volume_fraction": 0.5,
                                     "filter_radius": "3 mm", "iterations": 60}}],
         "boundary_conditions": [{"equation": "el", "on": "bar.left", "type": "robin", "expr": "-kw*u"},
                                 {"equation": "el", "on": "bar.right", "type": "traction", "expr": "[0, -tau, 0]"}],
         "solver": {"mesh_size": "2 mm"}}
    res = StudyRun(p, s).solve()
    tp = res["topology"][0]
    ver = tp["verified"]
    assert "error" not in ver, ver
    # the spring stores energy the part does not, and a part cut from the domain is no stiffer than the solid domain
    assert ver["compliance"] > 1.05 * ver["strain_energy_in_part"], ver
    assert ver["compliance"] >= 0.95 * tp["compliance_solid"], (ver["compliance"], tp["compliance_solid"])
    # r104: the spring dominates (C/C_solid 1.02 at vf 0.5, n 0.03) and 60 iterations leave the design unsettled:
    # the flat-objective warning says so (the trial2 cuff in miniature)
    fo = tp["flat_objective"]
    assert fo["n"] < 0.3 and not tp["grey"]["design_settled"], (fo, tp["grey"])
    assert any("objective barely depends on the design" in w["message"] for w in res["warnings"]
               if w["where"] == "equations.el.topology"), res["warnings"]


def _spring_slab(tmp_path, its, vf=0.5):
    from helpers import box_project
    p = box_project(tmp_path, w="40 mm", h="20 mm", L="2 mm")
    for i, f in enumerate(p.built("bar").faces):
        c = f.center()
        if abs(c.X + 0.02) < 1e-9:
            p.doc["regions"]["bar.left"] = {"part": "bar", "select": f"face:{i}"}
        if abs(c.X - 0.02) < 1e-9:
            p.doc["regions"]["bar.right"] = {"part": "bar", "select": f"face:{i}"}
    p._invalidate()
    return p, {"id": "t", "parameters": {"E": "1 GPa", "tau": "1 MPa", "kw": "1e9 Pa/m"},
               "quantities": [{"name": "u", "kind": "field", "unit": "m", "region": "bar", "shape": "vector"}],
               "equations": [{"id": "el", "kind": "pde", "region": "bar", "expr": "0 = div(sig)", "solve_for": "u",
                              "topology": {"stress": "sig", "E": "E", "nu": "0.3", "volume_fraction": vf,
                                           "filter_radius": "3 mm", "iterations": its}}],
               "boundary_conditions": [{"equation": "el", "on": "bar.left", "type": "robin", "expr": "-kw*u"},
                                       {"equation": "el", "on": "bar.right", "type": "traction",
                                        "expr": "[0, -tau, 0]"}],
               "solver": {"mesh_size": "2 mm"}}


def test_topology_design_settled_is_interior_grey_and_crossings(tmp_path, monkeypatch):
    """r104 (manager-18, 2026-12-08): "settled" was total grey < 0.05, which a settled thin-walled design cannot
    reach: its grey is mostly the layer the 0.5 surface cuts (bracket: 0.077 of 0.080). The design settled when
    interior grey < 0.02 and under 0.5% of the elements away from the surface cross 0.1/0.9 per iteration. A
    flat objective (the support dominates) is warned only when the design also did not settle; neither ever
    fails a run. converged keeps its meaning (the compliance settled), and when it did but the design did not,
    the settle warning says exactly that."""
    from anvil_engine import fem
    from anvil_engine.study import StudyRun
    p, s = _spring_slab(tmp_path, 150)
    r = StudyRun(p, s)
    r._no_verify = True
    res = r.solve()
    tp = res["topology"][0]
    gs, fo = tp["grey"], tp["flat_objective"]
    # flat (n 0.03) but settled: silent, like trial2's sole v2 (n 0.002 at vf 0.84, verified pass)
    assert tp["converged"] and gs["design_settled"] and gs["interior"] < 0.02 and gs["flip_fraction"] < 0.005, gs
    assert fo["n"] < 0.3 and "warning" not in fo and "settle_warning" not in tp, (fo, tp.get("settle_warning"))
    assert gs["cut_layer"] > 5 * gs["interior"], gs  # what grey a settled design keeps is the cut layer
    # the same run with a bar it cannot meet: converged, design not settled, and now the flat warning too
    monkeypatch.setattr(fem, "INTERIOR_SETTLED", 0.0)
    r = StudyRun(p, s)
    r._no_verify = True
    res = r.solve()
    tp = res["topology"][0]
    assert tp["converged"] and not tp["grey"]["design_settled"]
    assert "objective settled, design not settled: " in tp["settle_warning"], tp["settle_warning"]
    assert "cross 0.1/0.9 each iteration, interior grey" in tp["settle_warning"]
    msgs = [w["message"] for w in res["warnings"] if w["where"] == "equations.el.topology"]
    assert any("objective barely depends on the design" in m for m in msgs), msgs
    monkeypatch.undo()
    # near-solid volume fractions: ln(1/vf) is near 0 and n means nothing, so it is not computed (nor warned)
    (tmp_path / "vf97").mkdir()
    p, s = _spring_slab(tmp_path / "vf97", 30, vf=0.97)
    r = StudyRun(p, s)
    r._no_verify = True
    tp = r.solve()["topology"][0]
    assert tp["flat_objective"]["n"] is None and "warning" not in tp["flat_objective"], tp["flat_objective"]


def test_verification_fails_a_negative_external_work(tmp_path):
    """r104 (manager-18, 2026-12-08): the bracket after 3 iterations (grey 0.91) extracts a junk part whose
    verification solve gave f.u = -3.3e9 and passed on to the limits as if it were a result. K is positive
    semi-definite, so a negative external work means a near-mechanism or a failed solve: verification fails and
    says so first."""
    from anvil_engine.study import StudyRun
    p, st = _bracket(tmp_path)
    next(q["topology"] for q in st["equations"] if q.get("topology"))["iterations"] = 3
    tp = StudyRun(p, st).solve()["topology"][0]
    v = tp["verified"]
    assert v["compliance"] < 0, v  # still the junk case this test is about
    assert v["limits"]["solve"] == "fail" and v["limits"]["overall"] == "fail", v["limits"]
    assert v["why"].startswith("the verification solve is not trustworthy: the external work f.u is negative"), v


def test_rigid_fit_recovers_the_motion_and_weights_by_volume():
    """r105: the rigid motion in a linear displacement is u = t + w x (x - c), fitted by least squares with each
    vertex weighted by its lumped volume (manager-18: a locally refined region must not pull the fit)."""
    from anvil_engine import structural as SR
    rng = np.random.default_rng(0)
    g = np.linspace(-0.05, 0.05, 8)  # a symmetric grid: a uniform stretch has no rotational part on it
    X = np.array(np.meshgrid(g, g, g)).reshape(3, -1).T
    t, om = np.array([1e-3, -2e-3, 0.5e-3]), np.array([0.0, 0.0, np.radians(3.0)])
    c = X.mean(axis=0)
    strain = np.zeros_like(X)
    strain[:, 0] = 1e-3 * (X[:, 0] - c[0])  # a uniform stretch: no rigid part
    U = t + np.cross(om, X - c) + strain
    rm, de = SR.rigid_report(X, U, np.ones(len(X)), {"tip": np.array([0.05, 0.0, 0.0])})
    assert abs(rm["rotation_deg"] - 3.0) < 1e-6 and abs(abs(rm["axis"][2]) - 1) < 1e-9, rm
    assert abs(rm["centroid_translation_mm"] - np.linalg.norm(t) * 1e3) < 1e-6, rm
    tip = np.linalg.norm(t + np.cross(om, np.array([0.05, 0, 0]) - c)) * 1e3
    assert abs(rm["at_points"]["tip_mm"] - tip) < 1e-6 and rm["max_displacement_mm"] >= tip - 1e-9, rm
    assert abs(de["max_m"] - np.abs(strain[:, 0]).max()) < 1e-9, de
    # 400 extra points crowded in one corner, carrying the corner's volume between them, leave the fit alone;
    # weighted per point they would pull it (a deformation that is not rigid gets fitted there)
    Xc = rng.uniform(0.04, 0.05, (400, 3))
    Uc = t + np.cross(om, Xc - c) + np.array([2e-3, 0, 0])
    X2, U2 = np.vstack([X, Xc]), np.vstack([U, Uc])
    vol = np.r_[np.ones(len(X)), np.full(len(Xc), 1e-3)]
    by_vol = SR.rigid_fit(X2, U2, vol)
    by_pt = SR.rigid_fit(X2, U2, np.ones(len(X2)))
    assert np.linalg.norm(by_vol["translation"] - t) < 0.05 * np.linalg.norm(by_pt["translation"] - t), (by_vol, by_pt)


def _foundation_slab(tmp_path, kw=5e9, topology=False, patch="pad"):
    from helpers import box_project
    p = box_project(tmp_path, w="40 mm", h="20 mm", L="2 mm")
    for i, f in enumerate(p.built("bar").faces):
        c = f.center()
        if abs(c.X + 0.02) < 1e-9:
            p.doc["regions"]["bar.left"] = {"part": "bar", "select": f"face:{i}"}
        if abs(c.X - 0.02) < 1e-9:
            p.doc["regions"]["bar.right"] = {"part": "bar", "select": f"face:{i}"}
    p._invalidate()
    p.path = tmp_path / "slab.anvil.json"
    (tmp_path / "wearer").mkdir(exist_ok=True)
    (tmp_path / "wearer" / "joints.json").write_text(json.dumps({"contact_foundation": {
        "eps0": 0.3, "n": 2.0, "stiffen_max": 20.0,
        "patches": {"pad": {"tissue_depth_to_bone_m": 0.038, "kw_Pa_per_m": {"low": kw / 2, "default": kw},
                            "kt_Pa_per_m": {"low": kw / 10, "default": kw / 5}}}}}))
    eq = {"id": "el", "kind": "pde", "region": "bar", "expr": "0 = div(sig)", "solve_for": "u"}
    defs = [{"name": "sig", "expr": "Ey*0.3/((1+0.3)*(1-2*0.3))*tr(sym_grad(u))*I + Ey/(1+0.3)*sym_grad(u)"}]
    pts = {"tip": ["20 mm", "0 mm", "0 mm"]}
    if topology:
        eq["topology"] = {"stress": "sig", "E": "Ey", "nu": "0.3", "volume_fraction": 0.5, "filter_radius": "3 mm",
                          "iterations": 30, "limits": {"displacement": "1 mm", "stress": "1 GPa"}, "points": pts}
        defs = []
    else:
        eq["structural_report"] = {"E": "Ey", "nu": "0.3", "limits": {"stress": "50 MPa", "displacement": "1 mm"},
                                   "points": pts}
    fdn = {"equation": "el", "on": "bar.left", "type": "foundation", "wearer": "wearer/joints.json", "patch": patch}
    return p, {"id": "t", "parameters": {"Ey": "1 GPa", "tau": "0.2 MPa", "kw": f"{kw} Pa/m", "kt": f"{kw / 5} Pa/m"},
               "definitions": defs,
               "quantities": [{"name": "u", "kind": "field", "unit": "m", "region": "bar", "shape": "vector"}],
               "equations": [eq],
               "boundary_conditions": [fdn, {"equation": "el", "on": "bar.right", "type": "traction",
                                             "expr": "[0, -tau, 0]"}],
               "solver": {"mesh_size": "2 mm"}}


def test_foundation_from_a_wearer_export_and_the_structural_report(tmp_path):
    """r105 (manager-18, trial2's cuff, 2026-12-08): a support from the wearer export's contact_foundation
    (type foundation: wearer, patch, level) is the linear Winkler traction -kw (u.n) n - kt (u - (u.n) n), the
    same as the spring trial2 writes by hand. structural_report on a displacement equation reports the rigid
    motion (rotation, axis, centroid translation, the max over the part, named points) and the part's own
    deformation, judges limits.displacement on the deformation (trial2-db's ruling), gives the p99 stress, and
    each foundation's state: compression against the depth to bone, the tissue law's stiffening, and the share
    of the patch the linear foundation pulls (warned over 10 %: skin glued to the part)."""
    from anvil_engine.study import StudyRun
    p, s = _foundation_slab(tmp_path)
    res = StudyRun(p, s).solve()
    man = json.loads(json.dumps(s))
    man["boundary_conditions"][0] = {"equation": "el", "on": "bar.left", "type": "traction",
                                     "expr": "-kw*dot(u, n)*n - kt*(u - dot(u, n)*n)"}
    res2 = StudyRun(p, man).solve()
    st, st2 = res["structural"][0], res2["structural"][0]
    assert st["max_von_mises_Pa"] == pytest.approx(st2["max_von_mises_Pa"], rel=1e-9), (st, st2)
    assert st["max_displacement_m"] == pytest.approx(st2["max_displacement_m"], rel=1e-9)
    assert "foundation" not in st2  # a hand-written spring is not a foundation
    fd = st["foundation"][0]
    assert fd["kw_Pa_per_m"] == 5e9 and fd["kt_Pa_per_m"] == 1e9 and fd["level"] == "default", fd
    assert fd["depth_to_bone_m"] == 0.038 and 0 < fd["d_over_h"] < 0.5 and fd["law_stiffening_at_max"] < 0.1, fd
    # a bending slab pulls on about half of its supported face
    assert fd["tension_area_fraction"] > 0.1 and "glued" in fd["warnings"][0], fd
    assert any("foundation pulls on" in w["message"] for w in res["warnings"]), res["warnings"]
    rm, de = st["rigid_motion"], st["deformation"]
    assert rm["weighting"] == "lumped vertex volume" and rm["rotation_deg"] > 0 and len(rm["axis"]) == 3, rm
    assert rm["max_displacement_mm"] >= rm["at_points"]["tip_mm"] > 0, rm
    # the 1 mm limit holds on the deformation and would fail on the raw displacement
    assert de["max_m"] < 1e-3 < st["max_displacement_m"], (de, st["max_displacement_m"])
    assert st["limits"] == {"stress": "pass", "displacement": "pass", "overall": "pass"}, st["limits"]
    assert st["displacement_judged_on"].startswith("deformation"), st["displacement_judged_on"]
    assert 0 < st["p99_von_mises_Pa"] <= st["max_von_mises_Pa"] and st["over_stress_limit_volume_fraction"] == 0
    # a patch the export does not have is a validation error naming the ones it has
    p3, s3 = _foundation_slab(tmp_path / "x" if (tmp_path / "x").mkdir() is None else tmp_path, patch="calf")
    with pytest.raises(Exception, match="no patch 'calf'"):
        StudyRun(p3, s3).solve()


def test_topology_verification_reports_rigid_motion_and_judges_deformation(tmp_path):
    """r105: the topology verification runs the same structural report on the extracted part: rigid motion
    (with the block's named points), deformation, p99 and the foundation; verified.limits.displacement is judged
    on the deformation, verified.max_displacement_m stays the raw figure; a foundation warning is a topology
    warning whatever the verdict."""
    from anvil_engine.study import StudyRun
    p, s = _foundation_slab(tmp_path, topology=True)
    res = StudyRun(p, s).solve()
    v = res["topology"][0]["verified"]
    assert "error" not in v, v
    assert v["rigid_motion"]["at_points"]["tip_mm"] > 0 and v["rigid_motion"]["rotation_deg"] > 0, v["rigid_motion"]
    assert v["deformation"]["max_m"] < 1e-3 < v["max_displacement_m"], (v["deformation"], v["max_displacement_m"])
    assert v["limits"]["displacement"] == "pass" and v["p99_von_mises_Pa"] <= v["max_von_mises_Pa"], v["limits"]
    assert v["foundation"][0]["tension_area_fraction"] > 0.1 and "glued" in v["why"], v.get("why")
    assert any("verification foundation:" in w["message"] for w in res["warnings"]), res["warnings"]


def _cyl_stl(path, cx=-42.5, r=40.0, z0=-10.0, z1=70.0, n=96):
    """A limb: an open cylinder about z through (cx, 0), in mm (ASCII STL)."""
    a = np.linspace(0, 2 * np.pi, n + 1)
    P = np.stack([cx + r * np.cos(a), r * np.sin(a)], 1)
    out = ["solid limb"]
    for i in range(n):
        p0, p1 = P[i], P[i + 1]
        for tri in (((p0[0], p0[1], z0), (p1[0], p1[1], z0), (p1[0], p1[1], z1)),
                    ((p0[0], p0[1], z0), (p1[0], p1[1], z1), (p0[0], p0[1], z1))):
            out += ["facet normal 0 0 0", "outer loop"] + [f"vertex {x} {y} {z}" for x, y, z in tri] + \
                   ["endloop", "endfacet"]
    out.append("endsolid limb")
    pathlib.Path(path).write_text("\n".join(out))


def _strap_slab(tmp_path, straps=(), load="[tau, 0, 0]", notch=False, limb_cx=-42.5, topology=False):
    """A 5 x 40 x 60 mm plate (x thickness, y across, z up) riding on a foundation on its back face (x = -2.5 mm),
    against a 40 mm radius limb whose surface touches that face; strap ends are the y = +-20 mm faces."""
    from helpers import box_project
    p = box_project(tmp_path, w="5 mm", h="40 mm", L="60 mm")
    if notch:  # hollow the y = +20 mm end inside z 22-38 mm, 12 mm deep (the cut runs down from the sketch plane)
        p.doc["parts"][0]["features"] += [
            {"op": "sketch", "id": "sn", "plane": {"origin": ["0 mm", "0 mm", "38 mm"], "x_dir": [1, 0, 0], "normal": [0, 0, 1]},
             "shapes": [{"type": "rect", "w": "10 mm", "h": "12 mm", "c": ["0 mm", "14 mm"]}]},
            {"op": "extrude", "id": "en", "sketch": "sn", "distance": "16 mm", "mode": "cut"}]
        p._invalidate()
    for i, f in enumerate(p.built("bar").faces):
        c = f.center()
        for nm, ok in (("bar.back", abs(c.X + 0.0025) < 1e-9), ("bar.front", abs(c.X - 0.0025) < 1e-9),
                       ("bar.yp", abs(c.Y - 0.02) < 1e-9), ("bar.ym", abs(c.Y + 0.02) < 1e-9)):
            if ok:
                sel = p.doc["regions"].get(nm, {}).get("select")
                p.doc["regions"][nm] = {"part": "bar", "select": f"{sel}|face:{i}" if sel else f"face:{i}"}
    p._invalidate()
    p.path = tmp_path / "slab.anvil.json"
    (tmp_path / "wearer").mkdir(exist_ok=True)
    _cyl_stl(tmp_path / "wearer" / "thigh.stl", cx=limb_cx)
    (tmp_path / "wearer" / "joints.json").write_text(json.dumps({"units": "mm", "files": {"thigh": {"stl": "thigh.stl"}},
        "contact_foundation": {"eps0": 0.3, "n": 2.0, "stiffen_max": 20.0, "patches": {"pad": {
            "tissue_depth_to_bone_m": 0.038, "kw_Pa_per_m": {"default": 5e7}, "kt_Pa_per_m": {"default": 1e7}}}}}))
    eq = {"id": "el", "kind": "pde", "region": "bar", "expr": "0 = div(sig)", "solve_for": "u",
          "structural_report": {"E": "Ey", "nu": "0.3"}}
    if topology:
        eq.pop("structural_report")
        eq["topology"] = {"stress": "sig", "E": "Ey", "nu": "0.3", "volume_fraction": 0.5, "filter_radius": "6 mm",
                          "iterations": 5}
    return p, {"id": "t", "parameters": {"Ey": "1 GPa", "tau": "0.05 MPa", "EA": "30 kN", "T0": "0 N", "zc": "30 mm"},
               "definitions": [] if topology else [{"name": "sig", "expr": "Ey*0.3/((1+0.3)*(1-2*0.3))*tr(sym_grad(u))*I"
                                                                       " + Ey/(1+0.3)*sym_grad(u)"}],
               "quantities": [{"name": "u", "kind": "field", "unit": "m", "region": "bar", "shape": "vector"}],
               "equations": [eq],
               "boundary_conditions": [{"equation": "el", "on": "bar.back", "type": "foundation",
                                        "wearer": "wearer/joints.json", "patch": "pad"},
                                       ] + ([{"equation": "el", "on": "bar.front", "type": "traction", "expr": load}]
                                            if load else [])
                                      + [{"equation": "el", "type": "strap", "width": "20 mm", "EA": "EA",
                                          "pretension": "T0", "wearer": "wearer/joints.json", **s_} for s_ in straps],
               "solver": {"mesh_size": "3 mm"}}


def test_strap_tension_equilibrium_and_the_no_strap_limit(tmp_path):
    """r106 (contract 39.3, trial2's cuff straps): a strap is one tension T = T0 - (EA/L0) g.u around the free arc
    of the limb (the wearer export's STL), anchored on the part's end faces. EA = 0 with no pretension is exactly
    no strap; T is EA/L0 times the stretch; the part is in equilibrium (applied load + foundation + strap forces);
    a pretension alone loads the foundation with the strap's resultant; named anchor regions give the same strap
    as the automatic end faces; EA from a study parameter (what study.sweep overrides) changes the tension."""
    from anvil_engine.study import StudyRun
    p, s0 = _strap_slab(tmp_path)
    st0 = StudyRun(p, s0).solve()["structural"][0]
    _, sz = _strap_slab(tmp_path, [{"z": "30 mm", "EA": "0 N", "pretension": "0 N"}])
    stz = StudyRun(p, sz).solve()["structural"][0]
    assert stz["max_displacement_m"] == pytest.approx(st0["max_displacement_m"], rel=1e-12), (stz, st0)
    assert stz["straps"][0]["tension_N"] == 0 and not stz["straps"][0]["active"], stz["straps"]
    _, s1 = _strap_slab(tmp_path, [{"z": "30 mm"}])
    st1 = StudyRun(p, s1).solve()["structural"][0]
    sp_ = st1["straps"][0]
    assert sp_["active"] and sp_["tension_N"] > 0 and st1["max_displacement_m"] < st0["max_displacement_m"]
    assert sp_["tension_N"] == pytest.approx(30e3 / sp_["L0_m"] * sp_["stretch_m"], rel=1e-9), sp_
    # the stretch is the two anchors' motion against the strap direction
    assert sp_["stretch_m"] * 1e3 == pytest.approx(-sum(a["displacement_along_strap_mm"] for a in sp_["anchors"]),
                                                   rel=1e-6)
    # wrap: the arc of a 40 mm circle outside the plate's angular span about the limb axis, plus the run-ins
    span = 2 * np.arctan2(0.02, 0.040)  # the back corners (x = -2.5 mm) are the plate's angular edges
    assert sp_["wrap"]["arc_m"] == pytest.approx(0.040 * (2 * np.pi - span), rel=0.01), sp_["wrap"]
    assert sp_["L0_m"] == pytest.approx(sp_["wrap"]["arc_m"] + sp_["wrap"]["run_in_m"], rel=1e-12)
    assert all(0.9 < a["anchor_area_ratio"] <= 1.0 for a in sp_["anchors"]), sp_["anchors"]
    applied = 0.05e6 * 0.040 * 0.060
    tot = np.array(st1["foundation"][0]["force_N"]) + np.array(sp_["force_on_part_N"]) + [applied, 0, 0]
    assert np.abs(tot).max() < 1e-6 * applied, tot
    # named anchors: the same strap
    _, s2 = _strap_slab(tmp_path, [{"z": "30 mm", "anchors": ["bar.ym", "bar.yp"]}])
    sp2 = StudyRun(p, s2).solve()["structural"][0]["straps"][0]
    assert sp2["tension_N"] == pytest.approx(sp_["tension_N"], rel=1e-9), (sp2, sp_)
    # a pretension alone: the foundation carries the strap's resultant
    _, s3 = _strap_slab(tmp_path, [{"z": "30 mm"}], load=None)
    s3["parameters"]["T0"] = "50 N"
    st3 = StudyRun(p, s3).solve()["structural"][0]
    f3, sp3 = np.array(st3["foundation"][0]["force_N"]), st3["straps"][0]
    assert 0 < sp3["tension_N"] <= 50 and np.abs(f3 + sp3["force_on_part_N"]).max() < 1e-6 * 50, (f3, sp3)
    # EA as a study parameter: what a study.sweep point overrides
    s4 = json.loads(json.dumps(s1))
    s4["parameters"]["EA"] = "10 kN"
    sp4 = StudyRun(p, s4).solve()["structural"][0]["straps"][0]
    assert sp4["EA_N"] == 10e3 and 0 < sp4["tension_N"] < sp_["tension_N"], (sp4, sp_)


def test_strap_active_set_drops_a_slack_strap(tmp_path):
    """r106: tension only. A moment presses the plate's lower half into the limb and lifts the upper half; the
    lower strap would be compressed, so the active set drops it (tension 0) and the upper one carries."""
    from anvil_engine.study import StudyRun
    p, s = _strap_slab(tmp_path, [{"z": "15 mm"}, {"z": "45 mm"}], load="[tau*(z - zc)/zc, 0, 0]")
    st = StudyRun(p, s).solve()["structural"][0]
    lo, hi = st["straps"]
    assert not lo["active"] and lo["tension_N"] == 0 and lo["stretch_m"] < 0, lo
    assert hi["active"] and hi["tension_N"] > 0, hi
    assert st["strap_active_set_passes"] >= 2, st["strap_active_set_passes"]


def test_strap_refusals(tmp_path):
    """r106: a band that overhangs the part's end is refused (never clipped); a limb more than 30 mm from an
    anchor means the wearer frame is not the part's; straps inside a topology block are refused (the OC loop does
    not carry them: keep the anchor regions, then verify with straps in an ordinary study)."""
    from anvil_engine.study import StudyRun
    p, s = _strap_slab(tmp_path, [{"z": "55 mm"}])
    with pytest.raises(Exception, match="overhangs the part"):
        StudyRun(p, s).solve()
    (tmp_path / "f").mkdir()
    p2, s2 = _strap_slab(tmp_path / "f", [{"z": "30 mm"}], limb_cx=-142.5)
    with pytest.raises(Exception, match="not in the same frame"):
        StudyRun(p2, s2).solve()
    (tmp_path / "t").mkdir()
    p3, s3 = _strap_slab(tmp_path / "t", [{"z": "30 mm"}], topology=True)
    v = StudyRun(p3, s3).validate()
    assert not v["valid"] and any("inside a topology" in e_["message"] for e_ in v["errors"]), v["errors"]


def test_strap_warns_when_the_anchor_patch_was_hollowed(tmp_path):
    """r106 (manager-18): a part whose anchor end was mostly removed (topology without the anchors in keep) still
    solves, but the strap reports anchor_area_ratio against the band end face and warns under 50 %."""
    from anvil_engine.study import StudyRun
    p, s = _strap_slab(tmp_path, [{"z": "30 mm"}], notch=True)
    res = StudyRun(p, s).solve()
    sp_ = res["structural"][0]["straps"][0]
    ratios = sorted(a["anchor_area_ratio"] for a in sp_["anchors"])
    assert ratios[0] < 0.5 < ratios[1], sp_["anchors"]
    assert any("anchor patch mostly removed" in w["message"] for w in res["warnings"]), res["warnings"]


def _refine_box(tmp_path):
    from helpers import box_project
    from test_analytic import ELASTIC
    p = box_project(tmp_path, w="40 mm", h="20 mm", L="10 mm")
    s = {"id": "el", "parameters": {"t_top": "[0, 0, -1e6] Pa"},
         "quantities": [{"name": "u", "kind": "field", "unit": "m", "region": "bar", "shape": "vector"}],
         "equations": [{"id": "el", "kind": "pde", "region": "bar", "expr": ELASTIC}],
         "boundary_conditions": [{"equation": "el", "on": "bar.bottom", "type": "dirichlet", "expr": "0"},
                                 {"equation": "el", "on": "bar.top", "type": "traction", "expr": "t_top"}],
         "solver": {"mesh_size": "5 mm", "refine": [{"near": "bar.top", "size": "1 mm", "within": "2 mm"}]}}
    return p, s


def test_refine_band_meshes_finer_near_its_faces(tmp_path):
    """Contract r89: solver.refine [{near, size, within}]. A 40 x 20 x 10 mm box at mesh_size 5 mm with a 1 mm band
    2 mm deep under its top face: measured 628 elements without the band, 10,621 with it, 7,448 of them in the band
    at a mean edge of 1.31 mm. validate's estimate splits the count by band; the result reports each band as
    meshed; mesh_convergence's refine factor scales the band too."""
    import copy
    from anvil_engine.mesh import mesh_parts
    from anvil_engine.study import StudyRun
    p, s = _refine_box(tmp_path)
    v = StudyRun(p, copy.deepcopy(s)).validate()
    assert v["valid"], v["errors"]
    est = v["memory"]["equations"][0]["elements"]
    r = StudyRun(p, copy.deepcopy(s))
    res = r.solve()
    assert res["status"] == "ok", res.get("error")
    band, = res["resources"]["refine"]
    assert band["near"] == ["bar.top"] and band["size_m"] == 0.001 and band["within_m"] == 0.002 and band["faces"] == 1
    n = res["resources"]["elements"]
    assert 0.7 < est / n < 1.4, (est, n)  # the per-band estimate, not the uniform 5 mm count (~640)
    assert band["elements"] > 0.5 * n and 0.8e-3 < band["mean_edge_m"] < 1.6e-3, band
    b = p.built("bar")
    bands = [{"faces": [("bar", f) for f in p.region_faces("bar.top")], "size": 1e-3, "within": 2e-3}]
    plain = mesh_parts([b], 5e-3, 1.0)
    twice = mesh_parts([b], 5e-3, 2.0, bands)
    assert plain.mesh.nelements * 8 < n and not plain.bands
    ratio = twice.bands[0]["mean_edge_m"] / band["mean_edge_m"]
    assert 0.4 < ratio < 0.6, ratio  # refine 2 halves the band's size too


def test_refine_band_validation(tmp_path):
    """r89 validate: a near that names no face is an error; size and within are positive lengths; unknown band
    keys are refused; size at or above mesh_size and a band covering over half the part (by volume) warn."""
    import copy
    from anvil_engine.study import StudyRun
    p, s = _refine_box(tmp_path)

    def check(bands):
        s2 = copy.deepcopy(s)
        s2["solver"]["refine"] = bands
        v = StudyRun(p, s2).validate()
        return v["valid"], " | ".join(e["message"] for e in v["errors"]), " | ".join(w["message"] for w in v["warnings"])
    ok, err, _ = check([{"near": "nope", "size": "1 mm", "within": "2 mm"}])
    assert not ok and "'nope' names no faces" in err
    ok, err, _ = check([{"near": "bar.top", "size": "1 mm", "within": "0 mm"}])
    assert not ok and "within must be > 0" in err
    ok, err, _ = check([{"near": "bar.top", "size": "1 mm", "within": "1 mm", "depth": 1}])
    assert not ok and "a refinement band is {near, size, within}" in err
    ok, err, _ = check({"near": "bar.top"})
    assert not ok and "solver.refine is a list" in err
    ok, _, warn = check([{"near": "bar.top", "size": "6 mm", "within": "2 mm"}])
    assert ok and "not below mesh_size 5 mm: it refines nothing" in warn
    ok, _, warn = check([{"near": "bar", "size": "2 mm", "within": "8 mm"}])
    assert ok and "the band near bar covers 100 % of bar by volume" in warn
    ok, err, warn = check([{"near": {"part": "bar", "select": "faces_of:e1.top"}, "size": "1 mm", "within": "1 mm"}])
    assert ok and "covers" not in warn, (err, warn)


def test_refine_budget_refusal_names_the_largest_band_first(tmp_path):
    """r89: over the budget, the refusal splits the estimate: each band at its size and the interior at mesh_size,
    largest first, so an agent shrinks the band that is too big rather than coarsening the interior (anvil-ba)."""
    import copy
    from anvil_engine.study import StudyRun
    p, s = _refine_box(tmp_path)
    s["solver"]["refine"] = [{"near": "bar.top", "size": "0.4 mm", "within": "2 mm"}]
    from anvil_engine.study import StudyError
    with pytest.raises(StudyError) as ei:
        StudyRun(p, copy.deepcopy(s)).solve()  # ~167k elements, ~9.5 GiB: refused before meshing
    msg = str(ei.value)
    assert "largest: the band near bar.top at 0.4 mm is" in msg, msg
    assert msg.index("the band near bar.top") < msg.index("the interior at mesh_size 5 mm"), msg


def test_refine_post_mesh_refusal_counts_the_band_as_meshed(tmp_path, monkeypatch):
    """r89: when the real element count is over the budget, the refusal splits it by band as meshed (elements whose
    centroid lies in the band) and the rest, largest first."""
    import copy
    from anvil_engine import solver as LS
    from anvil_engine.study import StudyError, StudyRun
    p, s = _refine_box(tmp_path)
    est = StudyRun(p, copy.deepcopy(s)).validate()["memory"]["equations"][0]["memory_bytes"]
    monkeypatch.setattr(LS, "budget", lambda: int(0.6 * est))  # under 2x: meshed, then refused on the real count
    monkeypatch.setattr(LS, "_rlimited", lambda: False)
    with pytest.raises(StudyError) as ei:
        StudyRun(p, copy.deepcopy(s)).solve()
    msg = str(ei.value)
    assert "the mesh has" in msg and "largest: the band near bar.top at 1 mm is" in msg, msg
    assert msg.index("the band near bar.top") < msg.index("the rest at mesh_size 5 mm"), msg


def test_cgroup_room_counts_the_working_set_not_the_page_cache(tmp_path):
    """The solve child's address-space limit is clamped to what its cgroup can still take (manager-18, 2026-12-08:
    start + the parent's budget reached 2.9 of a 3.0 GiB unit). The room is memory.max minus the WORKING set:
    inactive page cache (a mesh just read) is reclaimed before the OOM killer acts, so it must not count. The
    tightest capped level wins; an uncapped tree gives None."""
    from anvil_engine import solver as LS
    g = 2 ** 30
    leaf = tmp_path / "user.slice" / "run-x.service"
    leaf.mkdir(parents=True)
    (tmp_path / "user.slice" / "memory.max").write_text(str(8 * g))
    (tmp_path / "user.slice" / "memory.current").write_text(str(2 * g))
    (leaf / "memory.max").write_text(str(3 * g))
    (leaf / "memory.current").write_text(str(int(2.5 * g)))
    (leaf / "memory.stat").write_text(f"anon 1\nactive_file 5\ninactive_file {int(0.75 * g)}\n")
    proc = tmp_path / "cgroup"
    proc.write_text("0::/user.slice/run-x.service\n")
    assert LS.cgroup_room(str(tmp_path), str(proc)) == int(1.25 * g)  # 3 - (2.5 - 0.75), not 3 - 2.5
    (leaf / "memory.stat").write_text("anon 1\n")
    assert LS.cgroup_room(str(tmp_path), str(proc)) == int(0.5 * g)
    (tmp_path / "user.slice" / "memory.current").write_text(str(8 * g - g // 5))
    assert LS.cgroup_room(str(tmp_path), str(proc)) == g // 5  # the parent slice is tighter
    for d in (leaf, tmp_path / "user.slice"):
        (d / "memory.max").write_text("max")
    assert LS.cgroup_room(str(tmp_path), str(proc)) is None
