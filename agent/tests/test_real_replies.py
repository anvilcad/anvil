"""Every consumer of engine and motiond replies, run on REAL recorded replies.

bom.py read `mass` and `obb` for months while the engine sent `mass_kg` and
`oriented_bbox_mm`; its tests fed it hand-written replies with the same wrong keys,
and the first trial saw "None kg" (manager-18, 2026-11-26). These tests use replies
recorded from a real engine and motiond by dev/record_fixtures.py (rerun it after an
engine or motiond change; tests/fixtures/replies/_recorded.json names the revisions).
Each test asserts the consumer extracted real values, not merely that it did not crash.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

F = Path(__file__).parent / "fixtures" / "replies"


def reply(name: str) -> Any:
    return json.loads((F / f"{name}.json").read_text())


def test_bom_reads_mass_size_class_and_wall() -> None:
    from anvil_agent.bom import match
    from anvil_agent.costs import totals

    rep = match(reply("geometry.bom"), reply("workshop.get")["profile"])
    r = rep["parts"][0]
    assert r["part"] == "nozzle" and r["material"] == "copper-c110"
    assert r["material_class"] == "metal"
    assert r["mass_kg"] and r["mass_kg"] > 0.1
    assert len(r["stock_needed_mm"]) == 3 and min(r["stock_needed_mm"]) > 2
    assert r["min_wall_estimate"] and r["min_wall_estimate"] > 0
    c = totals(rep, reply("workshop.get")["profile"])
    # the recorded workshop prices copper bar at 14 EUR/kg: the nozzle's material, by mass
    assert r["cost"]["amount"] == round(r["mass_kg"] * 14.0, 2) and c["by_currency"]["EUR"]


def test_project_summary_names_parts_params_regions_studies() -> None:
    from anvil_agent.context_summary import summarise

    text = summarise(reply("project.get"), {"copper-c110": {}}, "the nozzle wall")
    for want in ("parts: nozzle (copper-c110", "r_t = 10 mm", "nozzle.hot", "rocket-perf",
                 "rocket-wall", "as of revision"):
        assert want in text, want


def test_sweep_points_carry_outputs_and_convergence() -> None:
    from anvil_agent.sweep import _point_outputs

    done = reply("study.sweep_done")
    assert done["status"] and len(done["points"]) == 2
    for p in done["points"]:
        assert p["status"] == "ok" and p.get("convergence") in ("checked", "inherited",
                                                                 "unverified")
        out = _point_outputs(p["outputs"])
        assert out["F"]["unit"] == "N" and out["F"]["value"] > 100


def test_study_result_summary_and_output_expressions() -> None:
    from anvil_agent.result_view import evaluate, summarize_result

    fea = reply("study.result.fea")
    assert fea["status"] == "ok" and {"T", "u"} <= set(fea["fields"])
    s = summarize_result(fea)["scalars"]["T_hot"]["series"]
    assert s["points"] > 2 and s["axis"] == "times" and s["max"] > s["initial"]
    m = evaluate("max(T_hot)", fea)
    assert m["unit"] == "K" and m["value"] > 293 and m["t"] > 0
    assert evaluate("F", reply("study.result.lumped"))["unit"] == "N"


def test_eval_scorer_reads_numbers_from_results() -> None:
    from anvil_agent.evaluate import _numbers

    tags = {t for _, _, t in _numbers([reply("study.result.lumped"), reply("study.result.fea")])}
    assert {"rocket-perf.F", "rocket-perf.Isp", "rocket-wall.T_hot[max]",
            "rocket-wall.T.max", "rocket-wall.u.max"} <= tags   # series AND field ranges


def test_tessellation_summary_counts() -> None:
    from anvil_agent.summarize import summarize

    t = summarize("geometry.tessellate", reply("geometry.tessellate"))
    assert t["vertex_count"] > 0 and t["triangle_count"] > 0


def test_motion_run_result_series_and_cli_view() -> None:
    from anvil_agent.motion import trim_result
    from anvil_agent.motion_cli import _as_study_result

    res = reply("run.result")
    assert res["status"] == "ok"
    tr = trim_result(res)
    assert {"theta", "tau", "angle(arm~block)"} <= set(tr["series"])
    assert all(isinstance(s.get("final"), float) for s in tr["series"].values())
    assert {"theta", "omega(arm~block)"} <= set(_as_study_result(res)["scalars"])


def test_seat_replies_have_what_the_tools_read() -> None:
    seat = reply("seats.list")[0]
    # mcp_server._assembly_seat and `anvil motion seats` read these
    assert {"id", "kind", "description", "a", "b", "moving", "other", "limits"} <= set(seat)
    assert seat["id"] == "arm~block"
    s = reply("seat.suggest")["suggestions"][0]
    assert {"pose", "description", "kind", "onto"} <= set(s) and set(s["pose"]) == {"pos", "quat"}
    assert "arm touches stop" in reply("seat.clearance")["summary"]


def test_research_checks_read_material_rows() -> None:
    from anvil_agent.research_checks import check

    got = reply("materials.get.all_rows")
    rows = [{**e, "property": p} for p, v in got["properties"].items()
            for e in (v if isinstance(v, list) else [v])]
    assert rows and all("conditions" in r and "source" in r for r in rows)
    grades = {(r["conditions"] or {}).get("grade") for r in rows} - {None}
    assert grades, "the TPU record's rows name their grade"
    other = {**rows[0], "conditions": {"grade": "Some Other Grade"}, "value": 1.0}
    assert check(other, rows) and "another grade" in str(check(other, rows))


def test_engine_hello_and_kinds_and_feature_ops() -> None:
    from anvil_agent.cli import render_ops

    assert reply("engine.hello")["engine_rev"]
    kinds = reply("engine.study_kinds")["kinds"]
    assert kinds["lumped"].get("example") and "motion" in kinds
    assert "extrude" in render_ops(reply("engine.feature_ops"), None)
    assert "distance" in render_ops(reply("engine.feature_ops"), "extrude")


# Maps keyed by user data (a region's name, a parameter's): their keys are names, not schema.
_NAMED = ("regions", "parameters", "scalars", "fields", "properties", "kinds", "functions")


def _paths(v: Any, p: str = "") -> set[str]:
    out: set[str] = set()
    if isinstance(v, dict):
        for k, x in v.items():
            key = "*" if p.rsplit(".", 1)[-1] in _NAMED else k
            out |= {f"{p}.{key}"} | _paths(x, f"{p}.{key}")
    elif isinstance(v, list):
        for x in v[:3]:
            out |= _paths(x, f"{p}[]")
    return out


@pytest.mark.parametrize("method,params", [
    ("project.get", {}), ("study.list", {}), ("materials.search", {"q": "steel"}),
    ("requirements.list", {}), ("region.list", {}), ("locks.list", {}),
    ("annotations.list", {})])
def test_mock_engine_sends_no_key_the_real_engine_does_not(engine_url: str, method: str,
                                                           params: dict[str, Any]) -> None:
    """The mock engine is hand-written: a key only it sends would let a consumer pass here
    and fail on a real engine (the bom bug's shape). Its keys must be the real ones."""
    from anvil_agent.client import EngineClient

    with EngineClient(engine_url, client_name="cli") as c:
        mock = c.call(method, params)
    extra = _paths(mock) - _paths(reply(method))
    assert not extra, f"{method}: the mock sends keys the real engine does not: {sorted(extra)}"


def test_explain_offers_series_extremes_from_a_real_result() -> None:
    from anvil_agent.explain import values

    names = {n for n, _, _ in values(reply("study.result.fea"))}
    assert {"T_hot", "T_hot (max)", "T_hot (end)", "vm_hot (max)"} <= names


def test_circuits_sheet_board_spice_views() -> None:
    from anvil_agent.circuits import _trim_spice, trim_board, trim_sheet

    sheet = trim_sheet(reply("circuits.view.sheet"))
    a1 = next(x for x in sheet["symbols"] if x["id"] == "A1")
    assert {"num", "name", "net"} <= set(a1["pins"][0]) and any(p["net"] for p in a1["pins"])
    board = trim_board(reply("circuits.view.board"))
    assert board["unit"] == "mm" and board["footprints"] and board["nets"]
    sp = _trim_spice(reply("circuits.spice.result"))
    assert sp["status"] and sp["power"]["balance"]["ok"] in (True, False, None)
    v = next(iter(sp["vectors"].values()))
    assert {"min", "max", "final", "points"} <= set(v)


def test_circuits_sim_and_power_shapes() -> None:
    st = reply("circuits.sim.script")
    assert {"passed", "serial", "leds", "t_sim", "state"} <= set(st)
    pt = reply("circuits.power.table")
    comps = pt["components"]
    # anvil-circuits 2026-11-25: P_W may be null ("not estimated"). The agent passes the
    # table through and never sums it; anything that does must skip None.
    assert any(c.get("P_W") is None for c in comps.values()), "the heater has a null P_W"
    assert sum(c["P_W"] for c in comps.values() if c.get("P_W") is not None) >= 0
    assert {"parts", "wires", "exists"} <= set(reply("circuits.wiring.get"))


def test_hellos_report_contract_revisions_ask_compares() -> None:
    from anvil_agent.contract_status import reported_revisions

    rep = reported_revisions(reply("engine.hello"), reply("motion.hello"), reply("circuits.hello"))
    assert rep["engine"] and rep["engine"] >= 82 and rep["motion"] and rep["motion"] >= 82
    assert rep["circuits"] and rep["circuits"] >= 53


def test_costs_on_a_real_priced_bom() -> None:
    from anvil_agent.bom import match
    from anvil_agent.costs import totals

    profile = reply("workshop.get")["profile"]
    rep = match(reply("geometry.bom.priced"), profile)
    c = totals(rep, profile)
    bearing = next(p for p in rep["purchased"] if p["name"] == "608 bearing")
    assert bearing["cost"]["amount"] == 4.8                    # 4 x the 4+ break price, 1.20
    nozzle = rep["parts"][0]
    assert nozzle["cost"]["how"].endswith("kg in the part")    # material only, by mass
    assert set(c["by_currency"]) == {"EUR", "USD"}
    assert c["budget"]["compared"] is False                    # USD and no dated rate


def test_a_real_topology_result_reads_as_verified() -> None:
    """examples/bracket bracket-topology at the recorded engine (r86): nothing dropped, verified on
    the decimated surface, so the only topology line is the verification itself."""
    from anvil_agent.solver_view import topology_lines

    r = reply("study.result.topology")
    t = r["topology"][0]
    assert t["islands"]["dropped_pieces"] == 0 and t["surface"]["decimation"]["verified_on"] == "decimated"
    got = topology_lines(r)
    assert len(got) == 1, got
    assert got[0].startswith("topology (el): verified on the extracted part: limits pass "
                             "(displacement pass, stress pass); von Mises 35.5 MPa, displacement 0.0191 mm")
