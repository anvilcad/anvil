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
        {"id": "bracket", "material": {"id": "al-6061-t6"}, "mass": 0.05,
         "obb": {"size": [100, 20, 10]},
         "features": [{"id": "e1", "capability": "milling_2_5d"},
                      {"id": "r1", "capability": "turning"}]},
        {"id": "plate", "material": {"id": "steel-304"}, "mass": 1.2, "obb": {"size": [200, 200, 5]},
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
