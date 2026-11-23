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
