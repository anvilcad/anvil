from __future__ import annotations

from anvil_agent.bom import covers, match, size_mm

PROFILE = {"machines": [{"id": "mk4", "kind": "printer_fdm"}, {"id": "mill", "kind": "cnc_mill"}],
           "stock": [{"material_id": "al-6061-t6", "form": "bar", "size": "25 mm x 25 mm x 1 m",
                      "qty": 1}],
           "parts": [{"name": "608 bearing", "qty": 2}]}


def test_size_and_cover() -> None:
    assert size_mm("20 mm x 2 cm x 1 m") == [20.0, 20.0, 1000.0]
    assert covers([25, 25, 1000], [10, 20, 100])          # any orientation
    assert not covers([25, 25, 1000], [24, 10, 100])      # 24 + 2 mm allowance > 25


def test_match_stock_capabilities_and_purchased() -> None:
    facts = {"parts": [
        {"id": "bracket", "material": {"id": "al-6061-t6"}, "mass_kg": 0.05,
         "oriented_bbox_mm": [100, 20, 10],
         "features": [{"id": "e1", "capability": "milling_2_5d"},
                      {"id": "r1", "capability": "turning"}]},
        {"id": "plate", "material": {"id": "steel-304"}, "mass_kg": 1.2, "oriented_bbox_mm": [200, 200, 5],
         "features": []}],
        "purchased": [{"name": "608 Bearing", "qty": 4}, {"name": "M3 screw", "qty": 8}]}
    rep = match(facts, PROFILE)
    by = {r["part"]: r for r in rep["parts"]}
    assert by["bracket"]["stock"] == "have" and by["plate"]["stock"] == "buy"
    caps = {c["capability"]: c["machines"] for c in by["bracket"]["capabilities"]}
    assert "mill" not in caps["milling_2_5d"] and "cnc_mill" in caps["milling_2_5d"]
    assert caps["turning"] == [] and any("turning" in g["need"] for g in rep["gaps"])
    st = {b["name"]: b["status"] for b in rep["purchased"]}
    assert st == {"608 Bearing": "short", "M3 screw": "buy"}


def test_material_class_routes_and_filters_machines() -> None:
    facts = {"parts": [
        {"id": "steel-plate", "material": {"id": "steel-304", "class": "metal"},
         "oriented_bbox_mm": [50, 50, 5], "features": [{"id": "p1", "capability": "pocket"}]},
        {"id": "clip", "material": {"id": "petg-fdm", "class": "polymer"},
         "oriented_bbox_mm": [30, 10, 5], "features": [{"id": "p1", "capability": "pocket"}]},
        {"id": "own", "material": {"id": "my-alloy"}, "oriented_bbox_mm": [10, 10, 10],
         "features": [{"id": "p1", "capability": "pocket"}]}]}
    printer_only = {"machines": [{"id": "mk4", "kind": "printer_fdm"}]}
    rep = match(facts, printer_only)
    by = {r["part"]: r for r in rep["parts"]}
    # A printer cannot pocket a steel part: that is a gap, and it says why.
    assert by["steel-plate"]["capabilities"][0]["machines"] == []
    gap = next(g for g in rep["gaps"] if "steel-plate" in g["need"])
    assert gap["why"] == "pocket needs printer_fdm, which cannot work steel-304 (metal)"
    assert by["steel-plate"]["make"]["route"] is None
    assert by["clip"]["make"] == {"route": "print", "machines": ["printer_fdm"]}
    assert by["clip"]["capabilities"][0]["machines"] == ["printer_fdm"]
    # No class: not filtered, and the route says the class is unknown.
    assert by["own"]["material_class"] is None
    assert by["own"]["capabilities"][0]["machines"] == ["printer_fdm"]
    assert by["own"]["make"]["why"] == "material class unknown"
    both = {"machines": [{"id": "mk4", "kind": "printer_fdm"}, {"id": "m", "kind": "cnc_mill"}]}
    by = {r["part"]: r for r in match(facts, both)["parts"]}
    assert by["steel-plate"]["make"] == {"route": "machine", "machines": ["cnc_mill"]}
    assert by["clip"]["make"]["route"] == "print"


def test_plain_extrusion_prints_in_plastic_only() -> None:
    facts = {"parts": [
        {"id": "clip", "material": {"id": "petg-fdm", "class": "polymer"}, "oriented_bbox_mm": [9, 9, 9],
         "features": [{"id": "e1", "capability": "cut_from_bar_stock"}]},
        {"id": "plate", "material": {"id": "steel-304", "class": "metal"}, "oriented_bbox_mm": [9, 9, 9],
         "features": [{"id": "e1", "capability": "cut_from_bar_stock"}]}]}
    rep = match(facts, {"machines": [{"id": "mk4", "kind": "printer_fdm"}]})
    assert [g["need"] for g in rep["gaps"]] == ["cut_from_bar_stock for plate/e1"]


def test_reads_the_engines_own_bom_keys() -> None:
    """The engine's real geometry.bom part (captured 2026-11-26 from 5e7b0df): before the fix,
    mass and size came back empty and the 1 m bar below never matched."""
    part = {"id": "bracket", "material": {"id": "al-6061-t6", "class": "metal"},
            "mass_kg": 0.0675, "bbox_mm": [100.0, 25.0, 10.0],
            "oriented_bbox_mm": [10.0, 25.0, 100.0], "min_wall_estimate_mm": 10.0,
            "features": [{"id": "e1", "capability": "cut_from_bar_stock"}]}
    shop = {"machines": [{"id": "saw", "kind": "hand"}],
            "stock": [{"material_id": "al-6061-t6", "size": "30 mm x 15 mm x 1 m", "qty": 1}]}
    r = match({"parts": [part]}, shop)["parts"][0]
    assert r["mass_kg"] == 0.0675 and r["min_wall_estimate"] == 10.0
    assert r["stock_needed_mm"] == [102.0, 27.0, 12.0] and r["stock"] == "have"
