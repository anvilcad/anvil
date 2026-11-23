from __future__ import annotations

import json

from anvil_agent.proposals import from_ask, from_research

ANSWER = """ANSWER: x
STUDY: s (status: ok)

```json
{"proposals": [
 {"title": "Fix body.wall", "why": "empty after shell", "kind": "calls",
  "calls": [{"method": "region.set", "params": {"name": "body.wall", "part": "body",
             "select": "faces_of:sh1"}}]},
 {"title": "bad", "kind": "calls", "calls": [{"method": "region_set"}]},
 {"title": "Research h", "kind": "research", "question": "flame film coefficient"}
]}
```"""


def test_from_ask_extracts_validates_and_renders() -> None:
    text, props, errors = from_ask(ANSWER)
    assert [p["id"] for p in props] == ["p1", "p2"]
    assert [p["kind"] for p in props] == ["calls", "research"]
    assert len(errors) == 1 and "region_set" in errors[0]
    assert "```json" not in text and "PROPOSAL p1: Fix body.wall" in text
    assert text.startswith("ANSWER: x")


def test_from_ask_without_block_is_unchanged() -> None:
    assert from_ask("ANSWER: y") == ("ANSWER: y", [], [])


def test_from_research_maps_patch() -> None:
    obj = {"rows": [{"source": "https://webbook.nist.gov/x (table)"}],
           "proposal": {"summary": "Use an 80/20 mix", "study_id": "torch",
                        "substitutes": [{"for": "butane", "use": "isobutane/propane"}],
                        "patch": [{"op": "replace", "path": "/a", "value": 1}]}}
    props, errors = from_research(obj)
    assert not errors and props[0]["kind"] == "study_patch"
    assert props[0]["study"] == "torch" and props[0]["sources"] == ["https://webbook.nist.gov/x"]
    json.dumps(props)
