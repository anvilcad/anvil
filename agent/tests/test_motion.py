from __future__ import annotations

import json

import pytest

from anvil_agent import motion
from anvil_agent.client import EngineError


def test_trim_result_keeps_extremes_and_shares_time() -> None:
    t = [i * 0.001 for i in range(1000)]
    res = {"status": "ok", "checks": [{"name": "energy_balance", "status": "pass",
                                       "detail": "residual 0.005 %"}],
           "series": {"bz": {"unit": "m", "t": t, "v": [0.0151 + 0.645 * (i == 418)
                                                         for i in range(1000)]},
                      "ang": {"unit": "rad", "t": t, "v": [-i / 1000 for i in range(1000)]}}}
    out = motion.trim_result(res)
    bz = out["series"]["bz"]
    assert bz["max"] == pytest.approx(0.6601) and bz["t_max"] == pytest.approx(0.418)
    assert len(bz["v"]) == motion.POINTS and len(out["t"]) == motion.POINTS
    assert "t" not in bz and out["checks"][0]["detail"] == "residual 0.005 %"
    assert len(json.dumps(out)) < 5000


def test_spec_studies_are_stripped(tmp_path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    spec = tmp_path / "s.json"
    spec.write_text(json.dumps({"name": "a", "instances": [], "studies": [{"id": "answer"}]}))
    monkeypatch.setenv("ANVIL_MOTION_SPEC", str(spec))
    seen = {}

    class C:
        def call(self, m, p=None):  # type: ignore[no-untyped-def]
            seen["doc"] = json.loads(open(p["spec_file"]).read())
            return {"revision": 1}

    motion.load_assembly(C(), "ws://x")  # type: ignore[arg-type]
    assert "studies" not in seen["doc"] and seen["doc"]["name"] == "a"


# motiond's own refusal, word for word (anvil-motion run.py, VALUES_BUDGET; installed d00959c)
MOTIOND_REFUSAL = ("this run would hold 512 MB of series (4800001 steps x 13 values), over its 400 MB "
                   "budget: use a larger dt, a shorter end, or fewer quantities")


class FakeMotiond:
    """run.start -> a run id; motion.done when waited for; run.result -> `result`."""

    def __init__(self, result: dict) -> None:
        self.result, self.calls, self.waited = result, [], {}

    def call(self, m, p=None, timeout=None):  # type: ignore[no-untyped-def]
        self.calls.append(m)
        if m == "run.start":
            self.start_timeout = timeout
        return {"run_id": "r1"} if m == "run.start" else self.result

    def wait_for(self, method, match, **kw):  # type: ignore[no-untyped-def]
        self.waited = {"method": method, **kw}
        return {"run_id": "r1", "status": self.result.get("status")}


def test_a_long_run_is_not_refused_client_side() -> None:
    """anvil-motion-dd / manager-18: the 400,000-step guard refused a valid 100 s run at 0.25 ms
    (400,001 steps); motiond judges memory itself now."""
    c = FakeMotiond({"status": "ok", "series": {}})
    out = motion.call_tool(c, "motion_run", {"study": {"time": {"end": "100 s", "dt": "0.25 ms"}}})  # type: ignore[arg-type]
    assert c.calls == ["run.start", "run.result"] and out["status"] == "ok"
    # waited on progress, not on a wall clock: no timeout, a stall rule
    assert c.waited["method"] == "motion.done" and "timeout" not in c.waited and c.waited["stall"] > 0
    # run.start waits out motiond's collision decomposition (bounded at 180 s there)
    assert c.start_timeout > 180


def test_motionds_refusal_reaches_ask_word_for_word() -> None:
    c = FakeMotiond({"status": "error", "error": {"message": MOTIOND_REFUSAL, "kind": "validation"},
                     "series": {}})
    out = motion.call_tool(c, "motion_run", {"study": {"time": {"end": "1200 s", "dt": "0.25 ms"}}})  # type: ignore[arg-type]
    assert out["status"] == "error" and out["error"]["message"] == MOTIOND_REFUSAL


def test_clearance_tool_passes_through_and_degrades() -> None:
    class C:
        def __init__(self, known: bool) -> None:
            self.known = known

        def call(self, m, p=None):  # type: ignore[no-untyped-def]
            assert m == "seat.clearance"
            if not self.known:
                raise EngineError("method not found: seat.clearance", code=-32601)
            return {"min": {"mm": 15.0}, "summary": "arm touches roof at 6.10 deg", "seen": p}

    r = motion.call_tool(C(True), "motion_clearance", {"seat": "arm~roof", "to": "120 deg"})  # type: ignore[arg-type]
    assert r["seen"] == {"seat": "arm~roof", "to": "120 deg"} and "6.10 deg" in r["summary"]
    with pytest.raises(EngineError, match="no clearance sweep yet"):
        motion.call_tool(C(False), "motion_clearance", {"seat": "a~b"})  # type: ignore[arg-type]


def test_the_cli_prints_motionds_refusal_and_fails(capsys) -> None:  # type: ignore[no-untyped-def]
    import argparse

    from anvil_agent.motion_cli import _print_result

    args = argparse.Namespace(output=None, series=False, json=False)
    rc = _print_result(args, {"run_id": "r1", "status": "error", "series": {},
                              "error": {"message": MOTIOND_REFUSAL, "kind": "validation"}})
    assert rc == 1
    assert capsys.readouterr().err.strip().endswith(f"anvil motion: run r1 failed: {MOTIOND_REFUSAL}")
