"""Validation, scope, algebraic/ODE solvers and the field blob format."""

import json
import math
import struct

import numpy as np

from helpers import box_project, run
from anvil_engine.study import StudyRun


def errs(p, study):
    v = StudyRun(p, study).validate()
    return v, [e["message"] for e in v["errors"]]


HEAT = {"id": "h", "quantities": [{"name": "T", "kind": "field", "unit": "K", "region": "bar"}],
        "parameters": {"T1": "300 K"},
        "equations": [{"id": "heat", "kind": "pde", "region": "bar", "expr": "0 = div(k*grad(T))"}],
        "boundary_conditions": [{"equation": "heat", "on": "bar.bottom", "type": "dirichlet", "expr": "T1"}]}


def test_dimension_mismatch_is_a_validate_error(tmp_path):
    p = box_project(tmp_path)
    s = json.loads(json.dumps(HEAT))
    s["equations"][0]["expr"] = "rho*dt(T) = div(k*grad(T))"
    s["time"] = {"end": "1 s", "steps": 2}
    v, m = errs(p, s)
    assert not v["valid"] and any("dimension mismatch" in x for x in m), m


def test_unresolved_symbol_named(tmp_path):
    p = box_project(tmp_path)
    s = json.loads(json.dumps(HEAT))
    s["equations"][0]["expr"] = "0 = div(kappa*grad(T))"
    v, m = errs(p, s)
    assert any("'kappa'" in x for x in m), m


def test_nonlinear_scope(tmp_path):
    p = box_project(tmp_path)
    s = json.loads(json.dumps(HEAT))
    s["equations"][0]["expr"] = "0 = div(k*T*grad(T)/T1)"  # k(T): Newton, supported
    assert StudyRun(p, s).validate()["valid"]
    s["equations"][0]["expr"] = "0 = T/T1*div(k*grad(T))"  # state factor outside div: refused
    v = StudyRun(p, s).validate()
    assert any(e["kind"] == "not_supported" and "outside div" in e["message"] for e in v["errors"]), v


def test_flux_bc_dimension_checked(tmp_path):
    p = box_project(tmp_path)
    s = json.loads(json.dumps(HEAT))
    s["boundary_conditions"].append({"equation": "heat", "on": "bar.top", "type": "flux", "expr": "T1"})
    v, m = errs(p, s)
    assert any("flux has dimension" in x for x in m), m


def test_empty_region_fails_validate(tmp_path):
    p = box_project(tmp_path)
    p.doc["regions"]["gone"] = {"part": "bar", "select": "faces_of:zz9"}
    s = json.loads(json.dumps(HEAT))
    s["boundary_conditions"][0]["on"] = "gone"
    v, m = errs(p, s)
    assert any("no faces" in x for x in m), m


def test_underdetermined_reported(tmp_path):
    p = box_project(tmp_path)
    s = json.loads(json.dumps(HEAT))
    s["quantities"].append({"name": "Q", "kind": "scalar", "unit": "W"})
    v, m = errs(p, s)
    assert any("'Q' is not determined" in x for x in m), m


def test_algebraic_nonlinear_system(tmp_path):
    p = box_project(tmp_path)
    s = {"id": "alg", "quantities": [{"name": "a", "kind": "scalar", "unit": "m"},
                                     {"name": "b", "kind": "scalar", "unit": "m", "guess": "1 m"}],
         "parameters": {"S": "2 m**2", "D": "1 m"},
         "equations": [{"id": "e1", "kind": "algebraic", "expr": "a*b = S"},
                       {"id": "e2", "kind": "algebraic", "expr": "b - a = D"}],
         "checks": ["units", "energy_balance"]}
    r, res = run(p, s)
    a, b = res["scalars"]["a"]["value"], res["scalars"]["b"]["value"]
    assert abs(a * b - 2) < 1e-9 and abs(b - a - 1) < 1e-9
    assert {c["name"]: c["status"] for c in res["checks"]}["energy_balance"] == "not_run"


def test_ode_decay_with_algebraic_output(tmp_path):
    p = box_project(tmp_path)
    s = {"id": "ode", "quantities": [{"name": "mass", "kind": "scalar", "unit": "kg", "initial": "2 kg"},
                                     {"name": "m_out", "kind": "scalar", "unit": "kg/s"}],
         "parameters": {"tau": "10 s"},
         "equations": [{"id": "d", "kind": "ode", "expr": "dt(mass) = -mass/tau"},
                       {"id": "o", "kind": "algebraic", "expr": "m_out = mass/tau"}],
         "time": {"end": "30 s", "steps": 30}}
    r, res = run(p, s)
    x = res["scalars"]["mass"]
    assert abs(x["value"] - 2 * math.exp(-3)) < 1e-6
    assert len(x["series"]["values"]) == 31
    assert abs(res["scalars"]["m_out"]["value"] - 0.2 * math.exp(-3)) < 1e-7


def test_display_unit_and_blob_layout(tmp_path):
    p = box_project(tmp_path)
    s = json.loads(json.dumps(HEAT))
    s["boundary_conditions"].append({"equation": "heat", "on": "bar.top", "type": "dirichlet", "expr": "400 K"})
    s["outputs"] = [{"quantity": "T", "viz": "heatmap", "display_unit": "degC"}]
    s["solver"] = {"mesh_size": "5 mm"}
    r, res = run(p, s)
    f = res["fields"]["T"]
    assert f["unit"] == "degC" and abs(f["range"][0] - 26.85) < 1e-6 and abs(f["range"][1] - 126.85) < 1e-6
    blob = r.blobs["T"]
    (jl,) = struct.unpack("<I", blob[:4])
    assert (4 + jl) % 4 == 0
    hdr = json.loads(blob[4:4 + jl])
    nv, nt, ns, nc = hdr["vertex_count"], hdr["triangle_count"], hdr["time_steps"], hdr["components"]
    o = 4 + jl
    pos = np.frombuffer(blob, "<f4", nv * 3, o); o += nv * 12
    tri = np.frombuffer(blob, "<u4", nt * 3, o); o += nt * 12
    val = np.frombuffer(blob, "<f4", ns * nv * nc, o); o += ns * nv * nc * 4
    assert o == len(blob) and tri.max() == nv - 1 and nc == 1
    # values follow the linear profile in degC
    z = pos.reshape(-1, 3)[:, 2]
    assert np.allclose(val, 26.85 + 100 * z / 0.1, atol=1e-3)


def test_geometry_functions_stay_parametric(tmp_path):
    p = box_project(tmp_path)
    s = {"id": "geo", "quantities": [{"name": "m", "kind": "scalar", "unit": "g"},
                                     {"name": "A_end", "kind": "scalar", "unit": "mm**2"},
                                     {"name": "P_end", "kind": "scalar", "unit": "mm"}],
         "equations": [{"id": "mass", "kind": "algebraic", "region": "bar", "expr": "m = rho*volume(bar)"},
                       {"id": "a", "kind": "algebraic", "expr": "A_end = area(bar.top)"},
                       {"id": "l", "kind": "algebraic", "expr": "P_end = length(bar.top)"}]}
    r, res = run(p, s)
    assert abs(res["scalars"]["m"]["value"] - 8000 * 1e-5 * 1000) < 1e-6  # 80 g
    assert abs(res["scalars"]["A_end"]["value"] - 100) < 1e-9
    assert abs(res["scalars"]["P_end"]["value"] - 40) < 1e-9
    p.param_set("L", "50 mm")
    r, res = run(p, s)
    assert abs(res["scalars"]["m"]["value"] - 40) < 1e-6


def test_near_uniform_steady_field_converges(tmp_path):
    """Copper bar, fixed 300 K base, weak convection: T spans ~0.1 K; must not false-fail."""
    p = box_project(tmp_path, material="copper-c110")
    s = {"id": "u", "quantities": [{"name": "T", "kind": "field", "unit": "K", "region": "bar"}],
         "parameters": {"T0": "300 K", "T_inf": "290 K"},
         "constants": [{"name": "h", "value": "5 W/(m**2*K)", "source": "test input"}],
         "equations": [{"id": "heat", "kind": "pde", "region": "bar", "expr": "0 = div(k*grad(T))"}],
         "boundary_conditions": [{"equation": "heat", "on": "bar.bottom", "type": "dirichlet", "expr": "T0"},
                                 {"equation": "heat", "on": "bar.sides", "type": "flux", "expr": "h*(T_inf - T)"}],
         "solver": {"mesh_size": "5 mm"}, "checks": ["mesh_convergence"]}
    r, res = run(p, s)
    lo, hi = res["fields"]["T"]["range"]
    assert hi - lo < 1.0
    c = next(x for x in res["checks"] if x["name"] == "mesh_convergence")
    # 6 mK change on a ~0.1 K spread: warn is honest (the small gradient is only
    # resolved to a few %), fail would be the false alarm this guards against
    assert c["status"] in ("pass", "warn"), c
    assert "nearly uniform" in c["detail"]


def test_section_cut_of_linear_field(tmp_path):
    from anvil_engine.section import section_blob
    p = box_project(tmp_path)
    s = json.loads(json.dumps(HEAT))
    s["boundary_conditions"].append({"equation": "heat", "on": "bar.top", "type": "dirichlet", "expr": "400 K"})
    s["solver"] = {"mesh_size": "5 mm"}
    r, res = run(p, s)
    pp, tt, vv = r.sections["T"]
    blob = section_blob(pp, tt, vv, [0, 0, 0.03], [0, 0, 1])
    (jl,) = struct.unpack("<I", blob[:4])
    hdr = json.loads(blob[4:4 + jl])
    o = 4 + jl
    nv, nt = hdr["vertex_count"], hdr["triangle_count"]
    pos = np.frombuffer(blob, "<f4", nv * 3, o).reshape(-1, 3); o += nv * 12
    o += nt * 12
    val = np.frombuffer(blob, "<f4", nv, o)
    assert nt > 0 and np.allclose(pos[:, 2], 0.03, atol=1e-6)
    assert np.allclose(val, 330.0, atol=1e-3)  # linear 300 -> 400 K over 100 mm
    # the cut covers the 10x10 mm cross-section
    tri = np.frombuffer(blob, "<u4", nt * 3, 4 + jl + nv * 12).reshape(-1, 3)
    a = 0.5 * np.linalg.norm(np.cross(pos[tri[:, 1]] - pos[tri[:, 0]], pos[tri[:, 2]] - pos[tri[:, 0]]), axis=1).sum()
    assert abs(a - 1e-4) < 1e-9


def test_mean_and_mesh_measure_on_curved_face(tmp_path):
    """A uniform field on a meshed circle: mean() is exact, integral(1) is the polygon area."""
    from anvil_engine.project import Project
    from anvil_engine.materials import MaterialsDB
    p = Project(MaterialsDB(tmp_path / "m.db"))
    p.doc = {"contract_version": 0, "name": "c", "parameters": {}, "parts": [{"id": "rod", "material": "brass-c360",
             "features": [{"op": "sketch", "id": "s1", "shapes": [{"type": "circle", "r": "4 mm"}]},
                          {"op": "extrude", "id": "e1", "sketch": "s1", "distance": "10 mm"}]}],
             "regions": {"rod.end": {"part": "rod", "select": "faces_of:e1.top"},
                         "rod.base": {"part": "rod", "select": "faces_of:e1.bottom"}}, "studies": []}
    p._invalidate()
    s = {"id": "m", "quantities": [{"name": "T", "kind": "field", "unit": "K", "region": "rod", "initial": "293.15 K"},
                                   {"name": "T_mean", "kind": "scalar", "unit": "K"},
                                   {"name": "A_mesh", "kind": "scalar", "unit": "m**2"},
                                   {"name": "A_brep", "kind": "scalar", "unit": "m**2"}],
         "equations": [{"id": "heat", "kind": "pde", "region": "rod", "expr": "rho*cp*dt(T) = div(k*grad(T))"},
                       {"id": "a", "kind": "algebraic", "region": "rod", "expr": "T_mean = mean(T, rod.end)"},
                       {"id": "b", "kind": "algebraic", "expr": "A_mesh = integral(1, rod.end)"},
                       {"id": "c", "kind": "algebraic", "expr": "A_brep = area(rod.end)"}],
         "time": {"end": "1 s", "steps": 2}}
    r, res = run(p, s)
    sc = res["scalars"]
    assert abs(sc["T_mean"]["value"] - 293.15) < 1e-6
    ratio = sc["A_mesh"]["value"] / sc["A_brep"]["value"]
    assert 0.95 < ratio < 1.0  # polygon inscribed in the circle
    assert abs(sc["A_brep"]["value"] - math.pi * 0.004 ** 2) < 1e-12


def test_multi_row_property_warns_and_pins(tmp_path):
    p = box_project(tmp_path)
    db = p.db
    db.put({"material_id": "steel-304", "property": "k", "value": 21.5, "unit": "W/(m*K)",
            "conditions": {"T": "500 K"}, "source": "test row", "added_by": "user"})
    rows = db.prop_rows("steel-304", "k")
    assert len(rows) == 2
    v = StudyRun(p, json.loads(json.dumps(HEAT))).validate()
    w = [x["message"] for x in v["warnings"] if "steel-304#k has 2 rows" in x["message"]]
    assert w and "used row" in w[0], v["warnings"]
    seed = next(r for r in rows if r["added_by"] == "seed")
    s = json.loads(json.dumps(HEAT))
    s["equations"][0]["expr"] = "0 = div(k_pin*grad(T))"
    s["constants"] = [{"name": "k_pin", "source": f"materials:steel-304#k@{seed['row_id']}"}]
    run_ = StudyRun(p, s)
    v = run_.validate()
    assert v["valid"] and run_.base["k_pin"].value == 16.2
    assert db.get("steel-304", all_rows=True)["properties"]["k"][0]["row_id"] == rows[0]["row_id"]


def test_study_conditions_pick_the_matching_row(tmp_path):
    p = box_project(tmp_path)
    p.db.put({"material_id": "steel-304", "property": "k", "value": 21.5, "unit": "W/(m*K)",
              "conditions": {"T": "500 K"}, "source": "test row", "added_by": "user"})
    s = json.loads(json.dumps(HEAT))
    s["conditions"] = {"T": "300 K"}  # nearer the seed row (293 K) than the 500 K row
    r = StudyRun(p, s)
    assert r.validate()["valid"]
    assert r.eqs[0].symtab["k"].value == 16.2
    s["conditions"] = {"T": "480 K"}
    r = StudyRun(p, s)
    r.validate()
    assert r.eqs[0].symtab["k"].value == 21.5


def test_declared_range(tmp_path):
    p = box_project(tmp_path)
    s = json.loads(json.dumps(HEAT))
    s["constants"] = [{"name": "h", "value": "30 W/(m**2*K)", "source": "estimate", "range": ["5 W/(m**2*K)", "25 W/(m**2*K)"]}]
    v = StudyRun(p, s).validate()
    assert v["valid"] and any("outside its declared range" in w["message"] for w in v["warnings"])
    s["constants"][0]["range"] = ["5 K", "25 K"]
    v = StudyRun(p, s).validate()
    assert any("range bound" in e["message"] for e in v["errors"])


def test_annotations_and_color(tmp_path):
    import base64, struct, zlib
    p = box_project(tmp_path)
    assert p.part_set_color("bar", "#FF8800")["color"] == "#ff8800"
    assert p.doc["parts"][0]["color"] == "#ff8800"
    p.part_set_color("bar", None)
    assert "color" not in p.doc["parts"][0]
    def png(w, h):
        def chunk(t, d):
            return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xffffffff)
        raw = b"".join(b"\x00" + b"\x00\x00\x00" * w for _ in range(h))
        return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
                + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))
    r = p.annotations_set([{"id": "a1", "kind": "circle", "points": [[0, 0, 0.1]], "note": "hot here"}],
                          base64.b64encode(png(4, 3)).decode())
    assert r == {"count": 1, "snapshot": True}
    assert p.annotations["snapshot"]["width"] == 4 and p.annotations["snapshot"]["height"] == 3
    import pytest
    from anvil_engine.expr import StudyError
    with pytest.raises(StudyError):
        p.annotations_set([{"kind": "blob", "points": []}])
    p.annotations_clear()
    assert p.annotations == {"items": [], "snapshot": None}


def test_requirements_geometry_and_performance(tmp_path):
    p = box_project(tmp_path)
    p.requirements_put({"id": "light", "text": "bar under 100 g", "expr": "mass(bar) <= 100 g", "kind": "geometry"})
    p.requirements_put({"id": "long", "expr": "length(bar.top) >= 50 mm", "kind": "geometry", "hard": False})
    p.requirements_put({"id": "cool", "expr": "max(T, bar) <= 90 degC", "kind": "performance"})
    p.requirements_put({"id": "note", "text": "keep it machinable", "kind": "geometry"})
    st = {x["id"]: x for x in p.requirements_eval()["status"]}
    assert st["light"]["status"] == "pass" and abs(st["light"]["value_si"] - 0.08) < 1e-9
    assert st["light"]["value"] == "80 g", st["light"]["value"]   # 8000 kg/m3 * 1e-5 m3
    assert st["long"]["status"] == "warn"  # 40 mm perimeter, soft
    assert st["cool"]["status"] == "not_run" and st["note"]["status"] == "guidance"
    s = json.loads(json.dumps(HEAT))
    s["boundary_conditions"].append({"equation": "heat", "on": "bar.top", "type": "dirichlet", "expr": "400 K"})
    s["solver"] = {"mesh_size": "5 mm"}
    r, res = run(p, s)
    c = {x["name"]: x for x in res["checks"]}
    assert c["req:cool"]["status"] == "fail"  # 400 K = 126.85 C > 90 C, hard
    assert res["status"] == "failed_checks"
    p.results["h"] = res
    st = {x["id"]: x for x in p.requirements_eval()["status"]}
    assert st["cool"]["status"] == "fail"


def test_locks_refuse_agent_edits_only(tmp_path):
    import asyncio
    from anvil_engine.server import Engine, dispatch
    p = box_project(tmp_path)
    p.doc["parameters"]["L"] = "100 mm"
    eng = Engine(p)

    class WS:
        def __init__(self, client):
            self.anvil_client = client

    def call(ws, method, **params):
        return asyncio.run(dispatch(eng, {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}, ws))

    ui, agent = WS("ui"), WS("agent")
    assert "result" in call(ui, "locks.set", target="param:L", locked=True)
    r = call(agent, "param.set", name="L", value="80 mm")
    assert r["error"]["data"]["kind"] == "locked", r
    assert "result" in call(ui, "param.set", name="L", value="90 mm")
    assert call(agent, "locks.set", target="param:L", locked=False)["error"]["data"]["kind"] == "locked"
    call(ui, "locks.set", target="part:bar", locked=True)
    r = call(agent, "feature.update", part="bar", id="e1", patch={"distance": "50 mm"})
    assert r["error"]["data"]["kind"] == "locked"
    assert "result" in call(WS("ui"), "feature.update", part="bar", id="e1", patch={"distance": "50 mm"})


def test_inline_vector_literals(tmp_path):
    """r31: [a, b, c] with expression components; e_x/e_y/e_z predefined."""
    from test_analytic import ELASTIC
    p = box_project(tmp_path)
    s = {"id": "v", "quantities": [{"name": "u", "kind": "field", "unit": "m", "region": "bar", "shape": "vector"},
                                   {"name": "F_x", "kind": "scalar", "unit": "N"},
                                   {"name": "c", "kind": "scalar", "unit": "Pa"}],
         "parameters": {"p": "1e6 Pa"},
         "equations": [{"id": "el", "kind": "pde", "region": "bar", "expr": ELASTIC},
                       {"id": "f", "kind": "algebraic", "expr": "F_x = dot(flux(u, bar.bottom), e_x)"},
                       {"id": "c", "kind": "algebraic", "expr": "c = dot([p, 2*p, 0], e_y)"}],
         "boundary_conditions": [{"equation": "el", "on": "bar.bottom", "type": "dirichlet", "expr": "[0, 0, 0]"},
                                 {"equation": "el", "on": "bar.top", "type": "traction", "expr": "[-p, 0, 0]"}],
         "solver": {"mesh_size": "5 mm", "order": 2}}
    r, res = run(p, s)
    assert abs(res["scalars"]["F_x"]["value"] - 100.0) < 1e-6
    assert abs(res["scalars"]["c"]["value"] - 2e6) < 1e-6
    bad = json.loads(json.dumps(s))
    bad["parameters"]["L0"] = "1 m"
    bad["boundary_conditions"][1]["expr"] = "[-p, 0, L0]"
    v = StudyRun(p, bad).validate()
    assert any("different dimensions" in e["message"] for e in v["errors"]), v


def test_what_if_solve_commits_nothing(tmp_path):
    """Contract section 29: study.solve with overrides, scratch result ids, nothing committed."""
    import asyncio
    import time
    from anvil_engine.server import Engine, dispatch
    p = box_project(tmp_path)
    p.doc["parameters"]["L"] = "100 mm"
    p.doc["requirements"] = [
        {"id": "small", "kind": "geometry", "expr": "volume(bar) <= 6 cm**3"},
        {"id": "dT", "kind": "performance", "expr": "dT <= 60 K"}]
    p.studies["h"] = {"id": "h",
                      "parameters": {"T0": "300 K"},
                      "constants": [{"name": "kc", "value": "10 W/(m*K)", "source": "test"},
                                    {"name": "q", "value": "1e4 W/m**2", "source": "test"}],
                      "quantities": [{"name": "T", "kind": "field", "unit": "K", "region": "bar"},
                                     {"name": "dT", "kind": "scalar", "unit": "K"},
                                     {"name": "V", "kind": "scalar", "unit": "mm**3"}],
                      "equations": [{"id": "c", "kind": "pde", "region": "bar", "expr": "0 = div(kc*grad(T))"},
                                    {"id": "d", "kind": "algebraic", "expr": "dT = mean(T, bar.top) - T0"},
                                    {"id": "v", "kind": "algebraic", "expr": "V = volume(bar)"}],
                      "boundary_conditions": [{"equation": "c", "on": "bar.bottom", "type": "value", "expr": "T0"},
                                              {"equation": "c", "on": "bar.top", "type": "flux", "expr": "q"}],
                      "solver": {"mesh_size": "4 mm"}}
    p._bump()
    eng = Engine(p)

    class WS:
        def __init__(self, client):
            self.anvil_client = client

    def call(ws, method, **params):
        return asyncio.run(dispatch(eng, {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}, ws))

    ui, agent = WS("ui"), WS("agent")
    call(ui, "locks.set", target="param:L", locked=True)
    rev = p.revision
    doc_before = json.dumps(p.doc, sort_keys=True)

    r = call(agent, "study.solve", id="h", overrides={"L": "50 mm"})
    assert "result" in r, r
    r = r["result"]  # locks do not apply
    rid = r["result_id"]
    assert rid == "h~whatif-1" and r["what_if"] and r["overridden_locks"] == ["L"]
    eng.solving[rid].join(300)
    res = call(ui, "study.result", id=rid)["result"]
    assert res["what_if"] and res["overrides"] == {"L": "50 mm"} and res["overridden_locks"] == ["L"]
    dT, V = res["scalars"]["dT"]["value"], res["scalars"]["V"]["value"]
    assert abs(dT - 50.0) < 0.5, dT  # q*L/k with L = 50 mm: the child rebuilt the geometry
    assert abs(V - 5000.0) < 1e-6, V

    # nothing committed
    assert p.revision == rev and json.dumps(p.doc, sort_keys=True) == doc_before
    assert "h" not in p.results and "h" not in p.stale
    p.autosave(blobs=True)
    sess = json.loads((p.session_dir() / "session.json").read_text())
    # session.json lists the per-study result files now (trial2 autosave fix): no what-if among them
    assert not any("~whatif-" in k for k in sess.get("results_files", sess.get("results", [])))
    assert not any("~whatif-" in f.name for f in (p.session_dir() / "blobs").iterdir())

    # a hypothetical solve never satisfies a real performance requirement
    st = {x["id"]: x for x in call(ui, "requirements.eval")["result"]["status"]}
    assert st["dT"]["status"] == "not_run" and st["small"]["status"] == "fail"  # 10 cm3 > 6 cm3
    ev = call(ui, "requirements.eval", overrides={"L": "50 mm"})["result"]
    st = {x["id"]: x for x in ev["status"]}
    assert ev["what_if"] and st["small"]["status"] == "pass" and st["dT"]["status"] == "not_run"
    assert p.doc["parameters"]["L"] == "100 mm"

    # refused overrides
    e = call(ui, "study.solve", id="h", overrides={"nope": "1 mm"})["error"]
    assert e["data"]["kind"] == "validation" and "not a project parameter" in e["message"]
    e = call(ui, "study.solve", id="h", overrides={"L": "3 kg"})["error"]
    assert e["data"]["kind"] == "validation" and "dimension" in e["message"]

    # any change to the project drops scratch results
    assert rid in p.results
    call(ui, "param.set", name="w", value="12 mm")
    assert rid not in p.results and rid not in p.blobs
