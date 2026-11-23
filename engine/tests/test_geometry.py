"""Face/edge refs, sketch profiles, boolean tools."""

from anvil_engine.geometry import build_all, build_part, pick_edge, tessellate
from anvil_engine.units import quantity


def plate(L="30 mm"):
    return {"id": "p", "features": [
        {"op": "sketch", "id": "s1", "shapes": [{"type": "rect", "w": L, "h": "20 mm"}]},
        {"op": "extrude", "id": "e1", "sketch": "s1", "distance": "10 mm"},
        {"op": "hole", "id": "h1", "on": "e1.top", "d": "6 mm", "through": True}]}


def test_edge_refs_and_pick():
    b = build_part(plate(), {}, {})
    t = tessellate(b)
    assert len(t["edge_ids"]) == len(t["edges"]) // 6 and max(t["edge_ids"]) == len(b.shape.edges()) - 1
    info = [pick_edge(b, i) for i in range(len(b.shape.edges()))]
    refs = [x["ref"] for x in info]
    assert len(set(refs)) == len(refs), refs  # unique
    top_bore = [x for x in info if set(x["faces"]) == {"e1.top", "h1.wall"}]
    assert len(top_bore) == 1 and top_bore[0]["curve"] == "circle"
    assert abs(top_bore[0]["circle"]["radius"] - 0.003) < 1e-9
    lines = [x for x in info if x["curve"] == "line"]
    assert lines and all(abs(sum(c * c for c in x["line"]["dir"]) - 1) < 1e-9 for x in lines)


def test_fillet_by_edge_ref_survives_rebuild():
    part = plate()
    b = build_part(part, {}, {})
    ref = next(pick_edge(b, i)["ref"] for i in range(len(b.shape.edges()))
               if set(pick_edge(b, i)["faces"]) == {"e1.top", "h1.wall"})
    part["features"].append({"op": "fillet", "id": "f1", "edges": [ref], "r": "1 mm"})
    for L in ("30 mm", "40 mm"):
        part["features"][0]["shapes"][0]["w"] = L
        b2 = build_part(part, {}, {})
        assert not b2.errors, b2.errors
        assert any(r.startswith("f1") for r in b2.refs)


def test_boolean_tool_consumed_by():
    doc = {"parts": [
        {"id": "tool", "features": [{"op": "sketch", "id": "s1", "shapes": [{"type": "circle", "r": "3 mm"}]},
                                    {"op": "extrude", "id": "e1", "sketch": "s1", "distance": "40 mm"}]},
        {"id": "body", "features": plate()["features"][:2] + [{"op": "boolean", "id": "b1", "tool": "tool", "mode": "cut"}]}]}
    built = build_all(doc, {})
    assert built["tool"].consumed_by == "body#b1"
    assert tessellate(built["tool"])["consumed_by"] == "body#b1"
    assert built["body"].consumed_by is None


def test_boolean_faces_keep_refs_and_survive_rebuild():
    """Union a tool onto a body, push/pull a face that came from the tool, rebuild after a param change."""
    from anvil_engine.project import Project
    from anvil_engine.materials import MaterialsDB
    import tempfile, pathlib
    p = Project(MaterialsDB(pathlib.Path(tempfile.mkdtemp()) / "m.db"))
    p.doc = {"contract_version": 0, "name": "b", "parameters": {"boss_d": "6 mm"}, "regions": {}, "studies": [],
             "parts": [
                 {"id": "boss", "features": [
                     {"op": "sketch", "id": "s1", "shapes": [{"type": "circle", "r": "boss_d/2"}]},
                     {"op": "extrude", "id": "e1", "sketch": "s1", "distance": "20 mm"}]},
                 {"id": "body", "features": [
                     {"op": "sketch", "id": "s1", "shapes": [{"type": "rect", "w": "30 mm", "h": "20 mm"}]},
                     {"op": "extrude", "id": "e1", "sketch": "s1", "distance": "10 mm"},
                     {"op": "boolean", "id": "b1", "tool": "boss", "mode": "union"}]}]}
    p._invalidate()
    b = p.built("body")
    refs = set(b.refs)
    assert "b1.boss.e1.top" in refs and "b1.boss.e1.side.0" in refs and "e1.bottom" in refs, refs
    assert "b1" not in refs
    from anvil_engine.geometry import pick
    i = b.refs.index("b1.boss.e1.top")
    assert pick(b, i, {})["frame"]["normal"][2] > 0.99  # a planar face: usable as a sketch plane
    p.feature_add("body", {"op": "extrude", "on": "b1.boss.e1.top", "distance": "5 mm"})
    p.feature_add("body", {"op": "sketch", "plane": "e1.top", "shapes": [{"type": "circle", "c": ["10 mm", "0 mm"], "r": "2 mm"}]})
    for d in ("6 mm", "8 mm"):
        p.param_set("boss_d", d)
        b = p.built("body")
        assert not b.errors, b.errors
        assert abs(b.shape.bounding_box().max.Z - 0.025) < 1e-9  # pulled 5 mm above the 20 mm boss


def test_feature_preview_commits_nothing():
    from anvil_engine.project import Project
    from anvil_engine.materials import MaterialsDB
    from anvil_engine.geometry import GeometryError, tessellate
    import tempfile, pathlib, pytest, json
    p = Project(MaterialsDB(pathlib.Path(tempfile.mkdtemp()) / "m.db"))
    p.doc = {"contract_version": 0, "name": "pv", "parameters": {}, "regions": {}, "studies": [], "parts": [plate()]}
    p._invalidate()
    before, rev = json.dumps(p.doc, sort_keys=True), p.revision
    b = p.feature_preview("p", {"op": "fillet", "edges": "edges_of:e1.top", "r": "1 mm"})
    assert any(r.startswith("f1") for r in b.refs)
    b2 = p.feature_preview("p", {"distance": "20 mm"}, replace="e1")
    assert abs(b2.shape.bounding_box().max.Z - 0.02) < 1e-9
    with pytest.raises(GeometryError):
        p.feature_preview("p", {"op": "fillet", "edges": "edges_of:e1.top", "r": "50 mm"})
    assert json.dumps(p.doc, sort_keys=True) == before and p.revision == rev and not p.history


def test_revolve_about_sketch_line_and_edge_ref():
    import math
    # half-section profile beside a separate axis stroke (line[4] on the Y axis)
    sk = {"op": "sketch", "id": "s1", "plane": "XY", "shapes": [
        {"type": "line", "a": ["5 mm", "0 mm"], "b": ["10 mm", "0 mm"]},
        {"type": "line", "a": ["10 mm", "0 mm"], "b": ["10 mm", "20 mm"]},
        {"type": "line", "a": ["10 mm", "20 mm"], "b": ["5 mm", "20 mm"]},
        {"type": "line", "a": ["5 mm", "20 mm"], "b": ["5 mm", "0 mm"]},
        {"type": "line", "a": ["0 mm", "-5 mm"], "b": ["0 mm", "30 mm"]}]}
    part = {"id": "tube", "features": [sk, {"op": "revolve", "id": "r1", "sketch": "s1", "axis": "s1.line[4]"}]}
    b = build_part(part, {}, {})
    assert not b.errors, b.errors
    exact = math.pi * (0.010 ** 2 - 0.005 ** 2) * 0.020
    assert abs(b.shape.volume - exact) / exact < 1e-6
    # revolve a profile about an edge of an existing body
    plate_part = plate()
    pb = build_part(plate_part, {}, {})
    eref = next(pick_edge(pb, i)["ref"] for i in range(len(pb.shape.edges()))
                if pick_edge(pb, i)["curve"] == "line" and set(pick_edge(pb, i)["faces"]) == {"e1.bottom", "e1.side.0"})
    plate_part["features"] += [{"op": "sketch", "id": "s9", "plane": "XZ", "shapes": [
        {"type": "rect", "c": ["0 mm", "-5 mm"], "w": "4 mm", "h": "4 mm"}]},
        {"op": "revolve", "id": "r9", "sketch": "s9", "axis": eref, "angle": "90 deg", "mode": "add"}]
    b2 = build_part(plate_part, {}, {})
    assert "r9" not in b2.errors, b2.errors


def test_build_order_and_cycles():
    tool_after = {"parts": [
        {"id": "body", "features": plate()["features"][:2] + [{"op": "boolean", "id": "b1", "tool": "pin", "mode": "cut"}]},
        {"id": "pin", "features": [{"op": "sketch", "id": "s1", "shapes": [{"type": "circle", "r": "2 mm"}]},
                                   {"op": "extrude", "id": "e1", "sketch": "s1", "distance": "30 mm"}]}]}
    built = build_all(tool_after, {})
    assert not built["body"].errors and built["pin"].consumed_by == "body#b1"
    cyc = {"parts": [
        {"id": "a", "features": plate()["features"][:2] + [{"op": "boolean", "id": "ba", "tool": "b", "mode": "union"}]},
        {"id": "b", "features": plate()["features"][:2] + [{"op": "boolean", "id": "bb", "tool": "a", "mode": "union"}]}]}
    built = build_all(cyc, {})
    msgs = [e["message"] for p_ in built.values() for e in p_.errors.values()]
    assert any("cycle" in m and "a" in m and "b" in m for m in msgs), msgs


def test_cross_part_measure():
    from anvil_engine.geometry import measure_pair, resolve_entity
    doc = {"parts": [plate(), {"id": "q", "features": plate()["features"][:2] + [
        {"op": "transform", "id": "t1", "translate": ["0 mm", "0 mm", "25 mm"]}]}]}
    doc["parts"][1]["id"] = "q"
    built = build_all(doc, {})
    m = measure_pair(resolve_entity(built["p"], face="e1.top"), resolve_entity(built["q"], face="e1.bottom"))
    assert m["distance"] == "0.015 m" and m["angle"] == "0 deg"


def _plate_with(extra):
    part = plate()
    part["features"] = part["features"][:2] + extra  # 30 x 20 x 10 mm block, no hole
    return build_part(part, {}, {})


def test_extrude_options():
    import math
    sk = {"op": "sketch", "id": "s2", "plane": "e1.top", "shapes": [{"type": "rect", "w": "4 mm", "h": "4 mm"}]}
    b = _plate_with([sk, {"op": "extrude", "id": "c1", "sketch": "s2", "distance": "3 mm", "mode": "cut"}])
    assert not b.errors and abs(b.shape.volume - (6e-6 - 16e-6 * 3e-3 / 1e-3 * 1e-3)) < 1e-12  # 3 mm deep pocket
    b = _plate_with([sk, {"op": "extrude", "id": "c1", "sketch": "s2", "distance": "-3 mm", "mode": "cut"}])
    assert "c1" in b.errors
    b = _plate_with([sk, {"op": "extrude", "id": "c1", "sketch": "s2", "through_all": True, "mode": "cut"}])
    assert not b.errors and abs(b.shape.volume - (6e-6 - 16e-6 * 10e-3)) < 1e-12
    b = _plate_with([sk, {"op": "extrude", "id": "u1", "sketch": "s2", "until": "e1.bottom", "mode": "cut"}])
    assert not b.errors and abs(b.shape.volume - (6e-6 - 16e-6 * 10e-3)) < 1e-12
    b = _plate_with([sk, {"op": "extrude", "id": "x1", "sketch": "s2", "distance": "6 mm", "direction": "symmetric"}])
    assert abs(b.shape.bounding_box().max.Z - 0.013) < 1e-9  # 3 mm above the top, the rest inside
    b = _plate_with([sk, {"op": "extrude", "id": "x1", "sketch": "s2", "distance": "5 mm", "direction": "both", "distance2": "12 mm"}])
    assert abs(b.shape.bounding_box().max.Z - 0.015) < 1e-9 and abs(b.shape.bounding_box().min.Z + 0.002) < 1e-9
    b = _plate_with([sk, {"op": "extrude", "id": "d1", "sketch": "s2", "distance": "5 mm", "draft": "10 deg"}])
    top = [f for f, r in zip(b.faces, b.refs) if r == "d1.top"]
    side = 4e-3 - 2 * 5e-3 * math.tan(math.radians(10))
    assert top and abs(top[0].area - side ** 2) < 1e-10


def test_sweep_and_loft():
    import math
    part = {"id": "s", "features": [
        {"op": "sketch", "id": "s1", "plane": "XY", "shapes": [{"type": "circle", "r": "2 mm"}]},
        {"op": "sketch", "id": "p1", "plane": "XZ", "shapes": [{"type": "line", "a": ["0 mm", "0 mm"], "b": ["0 mm", "30 mm"]}]},
        {"op": "sweep", "id": "w1", "profile": "s1.profile[0]", "path": "p1"}]}
    b = build_part(part, {}, {})
    assert not b.errors, b.errors
    assert abs(b.shape.volume - math.pi * 0.002 ** 2 * 0.03) < 1e-12
    assert {"w1.start", "w1.end"} <= set(b.refs) and any(r.startswith("w1.side") for r in b.refs)
    loft = {"id": "l", "features": [
        {"op": "sketch", "id": "a", "plane": "XY", "shapes": [{"type": "rect", "w": "10 mm", "h": "10 mm"}]},
        {"op": "sketch", "id": "b", "plane": {"origin": [0, 0, 0.02], "x_dir": [1, 0, 0], "normal": [0, 0, 1]},
         "shapes": [{"type": "rect", "w": "4 mm", "h": "4 mm"}]},
        {"op": "loft", "id": "l1", "profiles": ["a.profile[0]", "b.profile[0]"], "ruled": True}]}
    b = build_part(loft, {}, {})
    assert not b.errors, b.errors
    exact = 0.02 / 3 * (1e-4 + 1.6e-5 + math.sqrt(1e-4 * 1.6e-5))  # frustum
    assert abs(b.shape.volume - exact) / exact < 1e-9
    assert {"l1.start", "l1.end"} <= set(b.refs) and sum(r.startswith("l1.side.") for r in b.refs) == 4


def test_new_part_naming_and_preview():
    from anvil_engine.project import Project
    from anvil_engine.materials import MaterialsDB
    import tempfile, pathlib
    p = Project(MaterialsDB(pathlib.Path(tempfile.mkdtemp()) / "m.db"))
    p.doc = {"contract_version": 0, "name": "np", "parameters": {}, "regions": {}, "studies": [], "parts": [plate()]}
    p._invalidate()
    p.feature_add("p", {"op": "sketch", "id": "s2", "plane": "e1.top", "shapes": [{"type": "rect", "w": "4 mm", "h": "4 mm"}]})
    pv = p.feature_preview("p", {"op": "extrude", "sketch": "s2", "distance": "5 mm", "mode": "new_part"})
    assert pv.part == "p-s2" and abs(pv.shape.volume - 8e-8) < 1e-15 and not p.is_part("p-s2")
    a = p.feature_add("p", {"op": "extrude", "sketch": "s2", "distance": "5 mm", "mode": "new_part"})
    b = p.feature_add("p", {"op": "extrude", "sketch": "s2", "distance": "7 mm", "mode": "new_part"})
    assert a["part"] == "p-s2" and b["part"] == "p-s2-2"
    assert abs(p.built("p-s2-2").shape.bounding_box().max.Z - 0.017) < 1e-9
