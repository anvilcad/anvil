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
