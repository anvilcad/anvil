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
