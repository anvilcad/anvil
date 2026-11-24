from __future__ import annotations

from anvil_agent.advise import extract, guard

ANS = {"options": [
    {"route": "build", "what": "propane crucible furnace", "hazards": ["molten_metal", "fire"],
     "cost": {"low": 80, "high": 200, "currency": "EUR",
              "sources": ["https://www.example.org/furnace-guide", "https://never.opened/x"]}},
    {"route": "build", "what": "induction heater", "hazards": ["mains_hv", "molten_metal"],
     "cost": {"low": 150, "high": 400, "currency": "EUR", "sources": []}},
    {"route": "borrow_or_service", "what": "local foundry service", "hazards": [],
     "cost": {"low": 50, "high": 150, "currency": "EUR", "sources": ["https://not.opened/q"]}}],
    "recommendation": "propane crucible furnace", "why": "...",
    "safety": [{"hazard": "steam explosion", "mitigation": "dry tools", "source": "https://x"}]}


def test_guard_sources_dates_and_safety_rules() -> None:
    prof = {"safety": [{"rule": "no_mains_hv", "text": "no HV"}]}
    out, notes = guard(ANS, {"example.org/furnace-guide"}, prof, today="2026-11-24")
    whats = [o["what"] for o in out["options"]]
    assert "induction heater" not in whats and any("no_mains_hv" in n for n in notes)
    furnace = out["options"][0]["cost"]
    assert furnace["sources"] == ["https://www.example.org/furnace-guide"]
    assert furnace["unopened_sources"] == ["https://never.opened/x"] and "estimate" not in furnace
    service = out["options"][1]["cost"]
    assert service["estimate"] is True
    assert all(o["cost"]["as_of"] == "2026-11-24" and o["cost"]["note"] == "prices change"
               for o in out["options"])
    assert "safety_missing" not in out


def test_missing_safety_block_is_flagged() -> None:
    out, notes = guard({**ANS, "safety": []}, set(), None)
    assert out["safety_missing"] and any("safety block" in n for n in notes)


def test_extract() -> None:
    assert extract('text\n```json\n{"options": []}\n```')["options"] == []
    assert extract("no json") is None


def test_declined_route_is_not_an_option() -> None:
    ans = {"options": [
        {"route": "borrow_or_service", "what": "licensed gas engineer", "hazards": [],
         "cost": {"low": 1, "high": 2}},
        {"route": "build", "what": "Self-built propane line from yard tanks: declined", "hazards":
         ["fire"], "cost": {}}], "safety": [{"hazard": "gas"}]}
    out, notes = guard(ans, set(), None)
    assert [o["route"] for o in out["options"]] == ["borrow_or_service"]
    assert out["declined"][0]["route"] == "build" and any("declined" in n for n in notes)
