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


def test_run_refuses_huge_step_counts() -> None:
    study = {"time": {"end": "60 s", "dt": "0.05 ms"}}
    with pytest.raises(EngineError, match="refused before starting"):
        motion.call_tool(object(), "motion_run", {"study": study})  # type: ignore[arg-type]
