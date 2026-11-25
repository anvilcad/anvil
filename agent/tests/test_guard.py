from __future__ import annotations

from anvil_agent.ask import _context
from anvil_agent.proposals import enforce_locks, mark_requirement_risk

PROPS = [
    {"id": "p1", "title": "Lengthen the bar", "kind": "calls",
     "calls": [{"method": "param.set", "params": {"name": "h", "value": "120 mm"}}]},
    {"id": "p2", "title": "Widen the bar", "kind": "calls",
     "calls": [{"method": "param.set", "params": {"name": "w", "value": "12 mm"}}]},
    {"id": "p3", "title": "Fillet the top", "kind": "calls",
     "calls": [{"method": "feature.add", "params": {"part": "nozzle", "feature": {}}}]},
    {"id": "p4", "title": "Use h_air 12", "kind": "study_patch", "study": "s",
     "patch": [{"op": "replace", "path": "/x", "value": 1}]},
]


def test_locked_targets_are_refused_in_code() -> None:
    kept, errors = enforce_locks(PROPS, [{"target": "param:h", "by": "user"},
                                         {"target": "part:nozzle", "by": "user"}])
    assert [p["id"] for p in kept] == ["p2", "p4"]
    assert len(errors) == 2 and "param:h" in errors[0] and "part:nozzle" in errors[1]


def test_feature_lock_and_no_locks() -> None:
    upd = {"id": "p5", "title": "x", "kind": "calls",
           "calls": [{"method": "feature.update", "params": {"part": "bar", "id": "e1",
                                                            "patch": {}}}]}
    assert enforce_locks([upd], [{"target": "feature:bar#e1"}])[0] == []
    assert enforce_locks(PROPS, [])[0] == PROPS


def test_hard_requirements_flag_geometry_proposals() -> None:
    reqs = [{"id": "len", "hard": True, "expr": "length(bar.sides) >= 100 mm"},
            {"id": "soft", "hard": False, "expr": "mass(bar) <= 1 kg"}]
    out = mark_requirement_risk(PROPS, reqs)
    assert out[1]["requirements_to_check"] == ["len"]
    assert "requirements_to_check" not in out[3]  # a study patch changes no geometry


def test_context_states_drawing_requirements_and_locks() -> None:
    ctx = {"annotations": [{"kind": "circle", "faces": [{"part": "nozzle", "ref": "e1.top"}],
                            "note": "make this thicker"}],
           "has_snapshot": True,
           "requirements": [{"id": "len", "hard": True, "kind": "geometry",
                             "text": "bar stays 100 mm", "expr": "length(bar.sides) >= 100 mm"}],
           "locks": [{"target": "param:h"}]}
    text = _context(ctx, snapshot=True)
    assert "circle on nozzle e1.top" in text and "make this thicker" in text
    assert "view_snapshot" in text and "len [hard, geometry]" in text and "param:h" in text
    assert "view_snapshot" not in _context(ctx, snapshot=False)
    assert _context({"annotations": [], "has_snapshot": False, "requirements": [],
                     "locks": []}, snapshot=True) == ""


def test_preflight_reads_locks_and_requirements(engine_url: str, torch_project) -> None:  # type: ignore[no-untyped-def]
    from anvil_agent.ask import _preflight
    from anvil_agent.client import EngineClient

    with EngineClient(engine_url) as c:
        c.call("project.open", {"path": str(torch_project.resolve())})
        c.call("locks.set", {"target": "param:nozzle_d", "locked": True})
    ctx = _preflight(engine_url, None)
    assert ctx["locks"] == [{"target": "param:nozzle_d", "by": "user"}]
    with EngineClient(engine_url) as c:
        c.call("locks.set", {"target": "param:nozzle_d", "locked": False})


def test_requirement_precheck_drops_breaking_param_proposals() -> None:
    from anvil_agent.proposals import precheck_requirements

    class Fake:
        def call(self, method, params=None):  # type: ignore[no-untyped-def]
            if method == "requirements.list":
                return {"requirements": [{"id": "len", "hard": True}]}
            h = (params or {}).get("overrides", {}).get("h", "")
            return {"status": [{"id": "len", "status": "fail" if h == "80 mm" else "pass",
                                "value": h}]}

    props = [
        {"id": "p1", "title": "Shorter", "kind": "calls",
         "calls": [{"method": "param.set", "params": {"name": "h", "value": "80 mm"}}]},
        {"id": "p2", "title": "Longer", "kind": "calls",
         "calls": [{"method": "param.set", "params": {"name": "h", "value": "120 mm"}}]},
        {"id": "p3", "title": "Fillet", "kind": "calls",
         "calls": [{"method": "feature.add", "params": {"part": "bar", "feature": {}}}]},
    ]
    kept, errors = precheck_requirements(props, Fake())
    assert [p["id"] for p in kept] == ["p2", "p3"]
    assert kept[0]["requirements_checked"] == "pass" and "len" in errors[0]


def test_link_writes_are_not_agent_tools_and_service_calls_are_dropped() -> None:
    from anvil_agent.mcp_server import tool_list
    from anvil_agent.proposals import drop_service_calls

    names = {t["name"] for t in tool_list()}
    assert {"link_list", "link_get"} <= names
    assert not names & {"link_update", "link_put", "link_delete", "link_mark_stale"}
    props = [{"title": "Update the PCB link", "kind": "calls",
              "calls": [{"method": "link.update", "params": {"id": "pcb"}}]},
             {"title": "Mark it stale", "kind": "calls",
              "calls": [{"method": "link.mark_stale", "params": {"id": "pcb"}}]}]
    kept, errors = drop_service_calls(props)
    assert [p["title"] for p in kept] == ["Update the PCB link"] and "mark_stale" in errors[0]


def test_user_context_is_stated_up_front() -> None:
    from anvil_agent.ask import where_text

    t = where_text({"workspace": "electronics", "stage": "run",
                    "selection": [{"service": "anvil-circuits", "kind": "symbol", "id": "U1"}],
                    "link": "pcb"})
    assert "Electronics workspace, run stage" in t and "U1 (anvil-circuits symbol)" in t
    assert "link pcb" in t and "cannot act on the circuit yet" in t
    assert where_text(None) == "" and where_text("free text") == ""
    stale = where_text({"workspace": "model", "link": "pcb"}, "stale")
    assert stale.startswith("Link pcb is stale") and "first line" in stale
    assert "overrides ui_state" in where_text({"selection": [{"id": "e1.top", "kind": "face"}]})


def test_audience_text() -> None:
    from anvil_agent.ask import audience_text

    assert "not an engineer" in audience_text("plain")
    assert "ENGINEER" in audience_text(None) and "ENGINEER" in audience_text("bogus")


def test_trim_contract_keeps_unmarked_drops_marked() -> None:
    from anvil_agent.ask import trim_contract

    text = ("# c\n## 2. Units\nSI.\n## 11. Agent service\n<!-- audience: not-agent -->\nwire.\n"
            "## 34. Tables\ninterp(T, a, b)\n## 99. New section\nfresh.\n## Change log\n- r1\n")
    t = trim_contract(text)
    assert "SI." in t and "interp(T, a, b)" in t and "fresh." in t   # default include
    assert "wire." not in t and "- r1" not in t
    assert "- 11. Agent service" in t and "- Change log" in t


def test_no_marked_section_names_an_agent_method() -> None:
    """CR-ba-8 guard: a not-agent mark must never hide a method the agents call."""
    import re

    from anvil_agent.ask import NOT_AGENT, contract_text
    from anvil_agent.methods import METHODS

    import os
    os.environ["ANVIL_CONTRACT_MODE"] = "full"
    try:
        full = contract_text()
    finally:
        os.environ.pop("ANVIL_CONTRACT_MODE", None)
    agent_methods = {m.name for m in METHODS if m.mcp}
    bad = {}
    for part in re.split(r"(?m)^(?=## )", full):
        lines = part.splitlines()
        if len(lines) > 1 and lines[1].strip() == NOT_AGENT:
            named = {x for x in re.findall(r"`([a-z_]+\.[a-z_]+)", part) if x in agent_methods}
            if named:
                bad[lines[0]] = sorted(named)
    assert not bad, f"marked not-agent but names agent methods: {bad}"


def test_copied_material_constants_are_flagged() -> None:
    """exo-trial M25: a copied material value does not follow a material change."""
    from anvil_agent.lint import copied_materials

    st = {"constants": [
        {"name": "sigma_y", "value": "50 MPa", "source": "materials:petg#sigma_y@14"},
        {"name": "h", "value": "10 W/(m**2*K)", "source": "assumed: still air"}]}
    st["constants"].append({"name": "E", "source": "materials:petg#E@3"})  # a reference
    w = copied_materials(st)
    assert len(w) == 1 and w[0]["kind"] == "copied_material"      # only the copy
    assert "sigma_y copies sigma_y of petg (row 14)" in w[0]["message"]
