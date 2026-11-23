"""Solver vs analytic solutions. Every case goes through the generic study
pipeline from equation text; nothing here calls a physics-specific path.

Run with -s to see the error table; numbers are also written to
tests/analytic_results.json for the README.
"""

import json
import math
import pathlib

import numpy as np
import pytest
from scipy.special import erf

from helpers import box_project, pde, run

RESULTS = {}


def record(name, **kw):
    RESULTS[name] = kw
    print(f"\n[{name}] " + ", ".join(f"{k}={v:.6g}" if isinstance(v, float) else f"{k}={v}" for k, v in kw.items()))


@pytest.fixture(scope="session", autouse=True)
def dump():
    yield
    out = pathlib.Path(__file__).with_name("analytic_results.json")
    out.write_text(json.dumps(RESULTS, indent=2) + "\n")


def checks(res):
    return {c["name"]: c["status"] for c in res["checks"]}


# steel-304 seed values (k, rho, cp, E, nu) as resolved from the materials DB
K304, RHO304, CP304, E304, NU304 = 16.2, 8000.0, 477.0, 193e9, 0.29


def test_slab_steady_dirichlet(tmp_path):
    p = box_project(tmp_path)
    study = {
        "id": "slab",
        "quantities": [{"name": "T", "kind": "field", "unit": "K", "region": "bar"},
                       {"name": "Q", "kind": "scalar", "unit": "W"}],
        "parameters": {"T_hot": "373 K", "T_cold": "293 K"},
        "equations": [{"id": "heat", "kind": "pde", "region": "bar", "expr": "0 = div(k*grad(T))"},
                      {"id": "q", "kind": "algebraic", "region": "bar",
                       "expr": "Q = integral(-k*dot(grad(T), n), bar.top)"}],
        "boundary_conditions": [{"equation": "heat", "on": "bar.bottom", "type": "dirichlet", "expr": "T_hot"},
                                {"equation": "heat", "on": "bar.top", "type": "dirichlet", "expr": "T_cold"}],
        "solver": {"mesh_size": "5 mm"},
        "checks": ["units", "energy_balance", "mesh_convergence"],
    }
    r, res = run(p, study)
    exact = K304 * 1e-4 * 80 / 0.1
    Q = res["scalars"]["Q"]["value"]
    mid = (pde(r, "T")["sol"].asm.basis.probes(np.array([[0.0], [0.0], [0.05]])) @ pde(r, "T")["sol"].U[0]).item()
    record("slab_steady_dirichlet", Q=Q, Q_exact=exact, rel_err_Q=abs(Q - exact) / exact,
           T_mid=mid, T_mid_exact=333.0, elements=res["fields"]["T"]["elements"])
    assert abs(Q - exact) / exact < 1e-6
    assert abs(mid - 333.0) < 1e-6
    assert res["status"] == "ok", res["checks"]


def test_slab_robin(tmp_path):
    """Fixed base, convection on the far end, insulated sides: 1D series resistance."""
    p = box_project(tmp_path)
    h, Tb, Tinf, L, A = 50.0, 373.0, 293.0, 0.1, 1e-4
    study = {
        "id": "robin",
        "quantities": [{"name": "T", "kind": "field", "unit": "K", "region": "bar"}],
        "parameters": {"T_b": "373 K", "T_inf": "293 K"},
        "constants": [{"name": "h", "value": "50 W/(m**2*K)", "source": "test input"}],
        "equations": [{"id": "heat", "kind": "pde", "region": "bar", "expr": "0 = div(k*grad(T))"}],
        "boundary_conditions": [{"equation": "heat", "on": "bar.bottom", "type": "dirichlet", "expr": "T_b"},
                                {"equation": "heat", "on": "bar.top", "type": "flux", "expr": "h*(T_inf - T)"}],
        "solver": {"mesh_size": "5 mm"},
        "checks": ["units", "energy_balance", "mesh_convergence"],
    }
    r, res = run(p, study)
    q = (Tb - Tinf) / (L / K304 + 1 / h)
    T_tip_exact = Tinf + q / h
    info = pde(r, "T")
    T_tip = (info["sol"].asm.basis.probes(np.array([[0.0], [0.0], [L]])) @ info["sol"].U[0]).item()
    record("slab_robin", T_tip=T_tip, T_tip_exact=T_tip_exact, abs_err_K=abs(T_tip - T_tip_exact),
           balance=next(c["value"] for c in res["checks"] if c["name"] == "energy_balance"))
    assert abs(T_tip - T_tip_exact) < 1e-6
    assert checks(res)["energy_balance"] == "pass"


def test_lumped_cooling(tmp_path):
    """Copper cube cooling by convection on all faces (Bi ~ 3e-4): T = Tinf + (T0-Tinf) exp(-t/tau)."""
    p = box_project(tmp_path, w="10 mm", h="10 mm", L="10 mm", material="copper-c110")
    p.doc["regions"]["bar.all"] = {"part": "bar", "select": "all"}
    p._invalidate()
    h, a = 20.0, 0.01
    rho, cp = 8910.0, 385.0
    tau = rho * cp * a / (6 * h)  # V/A = a/6
    t_end = tau  # one time constant: T - Tinf drops to 1/e
    study = {
        "id": "lumped",
        "quantities": [{"name": "T", "kind": "field", "unit": "K", "region": "bar", "initial": "373 K"},
                       {"name": "E_th", "kind": "scalar", "unit": "J"}],
        "parameters": {"T_inf": "293 K"},
        "constants": [{"name": "h", "value": "20 W/(m**2*K)", "source": "test input"}],
        "equations": [{"id": "heat", "kind": "pde", "region": "bar", "expr": "rho*cp*dt(T) = div(k*grad(T))"},
                      {"id": "e", "kind": "algebraic", "region": "bar",
                       "expr": "E_th = integral(rho*cp*(T - T_inf), bar)"}],
        "boundary_conditions": [{"equation": "heat", "on": "bar.all", "type": "flux", "expr": "h*(T_inf - T)"}],
        "time": {"end": f"{t_end} s", "steps": 200},
        "solver": {"mesh_size": "5 mm", "time_scheme": "be"},  # this test measures backward Euler's own lag
        "checks": ["units", "energy_balance", "mesh_convergence"],
    }
    r, res = run(p, study)
    info = pde(r, "T")
    S = info["sol"]
    Pr = S.asm.basis.probes(np.array([[0.0], [0.0], [0.005]]))
    errs = []
    for t, U in zip(S.times, S.U):
        exact = 293 + 80 * math.exp(-t / tau)
        errs.append(abs((Pr @ U).item() - exact))
    T_end = (Pr @ S.U[-1]).item()
    exact_end = 293 + 80 / math.e
    # backward Euler with dt = tau/200 has a known first-order lag; report it rather than hide it
    be_end = 293 + 80 * (1 / (1 + 1 / 200)) ** 200
    record("lumped_cooling", tau_s=tau, T_end=T_end, T_end_exact=exact_end, abs_err_K=abs(T_end - exact_end),
           max_abs_err_K=max(errs), backward_euler_exact_K=be_end, err_vs_BE_K=abs(T_end - be_end),
           balance=next(c["value"] for c in res["checks"] if c["name"] == "energy_balance"),
           E_th_end=res["scalars"]["E_th"]["value"])
    assert abs(T_end - exact_end) < 0.15  # time-discretisation bound, ~0.07 K expected
    assert abs(T_end - be_end) < 0.01
    assert checks(res)["energy_balance"] == "pass"
    # near-uniform field (Bi ~ 3e-4): the convergence check must not false-fail it
    assert checks(res)["mesh_convergence"] == "pass", res["checks"]


def test_semi_infinite(tmp_path):
    """Long bar, sudden temperature on one end: T = Ts + (T0-Ts) erfc-form."""
    p = box_project(tmp_path, w="4 mm", h="4 mm", L="100 mm")
    alpha = K304 / (RHO304 * CP304)
    t_end = 60.0
    study = {
        "id": "semi",
        "quantities": [{"name": "T", "kind": "field", "unit": "K", "region": "bar", "initial": "293 K"}],
        "parameters": {"T_s": "373 K"},
        "equations": [{"id": "heat", "kind": "pde", "region": "bar", "expr": "rho*cp*dt(T) = k*laplacian(T)"}],
        "boundary_conditions": [{"equation": "heat", "on": "bar.bottom", "type": "dirichlet", "expr": "T_s"}],
        "time": {"end": "60 s", "steps": 240},
        "solver": {"mesh_size": "1.5 mm"},
        "checks": ["units", "energy_balance"],
    }
    r, res = run(p, study)
    info = pde(r, "T")
    S = info["sol"]
    zs = np.array([0.005, 0.01, 0.02, 0.03])
    pts = np.vstack([np.zeros_like(zs), np.zeros_like(zs), zs])
    got = S.asm.basis.probes(pts) @ S.U[-1]
    exact = 373 + (293 - 373) * erf(zs / (2 * math.sqrt(alpha * t_end)))
    err = np.abs(got - exact)
    record("semi_infinite", alpha=alpha, max_abs_err_K=float(err.max()), rel_err_of_rise=float((err / (exact - 293)).max()),
           at_mm=str((zs * 1000).tolist()), got=str(np.round(got, 3).tolist()), exact=str(np.round(exact, 3).tolist()),
           elements=int(res["fields"]["T"]["elements"]),
           balance=float(next(c["value"] for c in res["checks"] if c["name"] == "energy_balance")),
           flux_gap=float(next(c["flux_gap"] for c in res["checks"] if c["name"] == "energy_balance")))
    assert err.max() < 0.8  # K, out of an 80 K step
    assert checks(res)["energy_balance"] in ("pass", "warn")


ELASTIC = "0 = div(E*nu/((1+nu)*(1-2*nu))*tr(sym_grad(u))*I + E/(1+nu)*sym_grad(u))"


@pytest.mark.parametrize("order", [1, 2])
def test_cantilever(tmp_path, order):
    """10x10x100 mm steel beam, fixed base, transverse 100 N on the free end (uniform shear traction)."""
    p = box_project(tmp_path)
    P, L, b = 100.0, 0.1, 0.01
    I = b ** 4 / 12
    A = b * b
    G = E304 / (2 * (1 + NU304))
    d_eb = P * L ** 3 / (3 * E304 * I)
    d_tim = d_eb + P * L / ((5 / 6) * G * A)
    study = {
        "id": f"cantilever-p{order}",
        "quantities": [{"name": "u", "kind": "field", "unit": "m", "region": "bar", "shape": "vector"},
                       {"name": "delta", "kind": "scalar", "unit": "m"}],
        "parameters": {"t_tip": "[-1e6, 0, 0] Pa", "e_x": {"value": [1, 0, 0], "unit": ""}, "A_tip": "1e-4 m**2"},
        "equations": [{"id": "elastic", "kind": "pde", "region": "bar", "expr": ELASTIC},
                      {"id": "tip", "kind": "algebraic", "region": "bar",
                       "expr": "delta = -integral(dot(u, e_x), bar.top) / A_tip"}],
        "boundary_conditions": [{"equation": "elastic", "on": "bar.bottom", "type": "dirichlet", "expr": "0"},
                                {"equation": "elastic", "on": "bar.top", "type": "traction", "expr": "t_tip"}],
        "solver": {"mesh_size": "5 mm", "order": order},
        "checks": ["units", "force_balance", "mesh_convergence"],
    }
    r, res = run(p, study)
    d = res["scalars"]["delta"]["value"]
    record(f"cantilever_P{order}", delta=d, euler_bernoulli=d_eb, timoshenko=d_tim,
           rel_err_vs_timoshenko=(d - d_tim) / d_tim, rel_err_vs_EB=(d - d_eb) / d_eb,
           elements=int(res["fields"]["u"]["elements"]), dofs=int(res["fields"]["u"]["dofs"]),
           checks=json.dumps(checks(res)),
           convergence=float(next(c["value"] for c in res["checks"] if c["name"] == "mesh_convergence")),
           balance=float(next(c["value"] for c in res["checks"] if c["name"] == "force_balance")),
           flux_gap=float(next(c["flux_gap"] for c in res["checks"] if c["name"] == "force_balance")))
    if order == 2:
        assert abs(d - d_tim) / d_tim < 0.03
        assert checks(res)["force_balance"] in ("pass", "warn")
    else:
        # P1 tets lock in bending; the convergence check must not call that converged
        assert d < d_tim
        assert checks(res)["mesh_convergence"] in ("warn", "fail")
