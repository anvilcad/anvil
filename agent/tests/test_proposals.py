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


def test_unverified_constants_get_a_research_proposal() -> None:
    from anvil_agent.proposals import ensure_research

    study = {"constants": [
        {"name": "M_b", "source": "materials:species:C4H10,n-butane#M"},
        {"name": "R_u", "value": "8.314 J/(mol*K)", "source": "CODATA / SI definition (exact)"},
        {"name": "Psat_p", "value": "836 kPa", "source": "from memory, unverified: NIST"},
        {"name": "h_flame", "value": "100 W/(m**2*K)", "source": "assumed, Incropera Table 1.1"},
        {"name": "k_x", "value": "1 W/(m*K)", "source": "https://example.org/table"},
        {"name": "T_fill", "value": "293.15 K", "source": "user question: fill at 20 degC"},
    ]}
    props = ensure_research([], [study])
    assert len(props) == 1 and props[0]["kind"] == "research"
    assert "Psat_p" in props[0]["title"] and "h_flame" in props[0]["title"]
    for name in ("R_u", "M_b", "T_fill"):
        assert name not in props[0]["title"]
    assert "k_x" in props[0]["title"]  # a typed URL the DB does not cite is not trusted
    covered = [{"id": "p1", "title": "Research Psat_p, h_flame, k_x", "why": "",
                "kind": "research", "question": "Psat_p, h_flame"}]
    assert ensure_research(covered, [study]) == covered


def test_typed_url_is_not_trusted_unless_the_db_cites_it() -> None:
    from anvil_agent.proposals import unverified_constants

    st = {"constants": [
        {"name": "a", "value": "1 kPa", "source": "https://webbook.nist.gov/x (from memory)"},
        {"name": "b", "value": "2 kPa", "source": "https://www.cited.org/page/ table 3"},
    ]}
    names = [c["name"] for c in unverified_constants([st], {"cited.org/page"})]
    assert names == ["a"]


def test_gaps_and_advise_proposals_parse() -> None:
    from anvil_agent.proposals import from_ask, gaps_from

    t = ('ANSWER: it does not fit the printer.\n```json\n{"gaps": [{"need": "build volume over '
         '300 mm", "why": "bar is 300 mm long", "severity": "high"}], "proposals": [{"title": '
         '"Find a way to make it", "kind": "advise", "need": "print or machine a 300 mm bar"}]}\n```')
    assert gaps_from(t)[0]["need"].startswith("build volume")
    text, props, errors = from_ask(t)
    assert not errors and props[0]["kind"] == "advise" and "anvil advise" in text
    assert from_ask('ANSWER: x\n```json\n{"gaps": [{"need": "n"}]}\n```')[1] == []
