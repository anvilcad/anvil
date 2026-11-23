from __future__ import annotations

from anvil_agent.lint import lint_study, with_lint


def test_frozen_dimensions_are_flagged() -> None:
    s = {"constants": [
        {"name": "V", "value": "1474 mm**3", "source": "geometry_measure nozzle"},
        {"name": "A", "value": {"value": 754, "unit": "mm^2"}, "source": "geometry.measure"},
        {"name": "L", "value": "30 mm"},
        {"name": "d", "value": "4 mm", "source": "materials:valve#d"},
        {"name": "h", "value": "100 W/(m**2*K)", "source": "assumed, Incropera Table 1.1"},
        {"name": "x", "value": "2 m", "source": "ISO 1234 table 2"},
    ]}
    names = [w["where"] for w in lint_study(s)]
    assert names == ["constant V", "constant A", "constant L"]


def test_with_lint_appends_to_engine_warnings() -> None:
    reply = {"id": "s", "valid": True, "errors": [], "warnings": [{"where": "x"}]}
    out = with_lint(reply, {"constants": [{"name": "V", "value": "1 m**3"}]})
    assert out["valid"] is True and len(out["warnings"]) == 2
    assert out["warnings"][1]["kind"] == "frozen_dimension"
