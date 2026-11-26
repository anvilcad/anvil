"""`anvil motion` (trial2 t2-mech: no way to make an assembly move from the CLI)."""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

from anvil_agent.cli import _build_parser as build_parser
from anvil_agent.motion_cli import GUIDE, _as_study_result, example_study
from anvil_agent.result_view import evaluate


def test_example_study_is_the_guides_and_valid_json() -> None:
    st = example_study()
    assert st["kind"] == "motion" and st["apply"] == [{"torque": "tau", "on": "arm~block"}]
    # The pitfalls the guide warns about, kept true in its own example:
    exprs = " ".join(e["expr"] for e in st["equations"])
    assert " deg" not in exprs and " s)" not in exprs          # no units inside expressions
    assert not {q["name"] for q in st["quantities"]} & {"x", "y", "z", "t", "n", "I"}
    assert all(c.get("source") for c in st["constants"])


def test_guide_says_joints_come_from_geometry() -> None:
    assert "Joints come from GEOMETRY" in GUIDE and "There is no joint or hinge command" in GUIDE


def test_motion_result_reads_like_a_study_result() -> None:
    res = {"status": "ok", "t": [0.0, 0.5, 1.0],
           "series": {"theta": {"unit": "rad", "t": [0.0, 0.5, 1.0], "v": [0.0, 1.0, 1.57]},
                      "omega(arm~block)": {"unit": "rad/s", "values": [0.0, 2.0, 0.0]},
                      "label": {"unit": "", "v": ["a", "b", "c"]}}}
    st = _as_study_result(res)
    assert set(st["scalars"]) == {"theta", "omega(arm~block)"}   # non-numeric series skipped
    assert evaluate("final(theta)", st)["value"] == 1.57
    m = evaluate("max(omega(arm~block))", st)
    assert m["value"] == 2.0 and m["t"] == 0.5                    # shared time base


def test_motion_args_parse() -> None:
    p = build_parser()
    a = p.parse_args(["motion", "suggest", "arm", "--onto", "block", "--apply", "0"])
    assert (a.group, a.motion_cmd, a.instance, a.onto, a.apply) == ("motion", "suggest", "arm",
                                                                     "block", 0)
    a = p.parse_args(["motion", "run", "swing.json", "--output", "max(theta)", "--no-wait"])
    assert a.output == ["max(theta)"] and a.no_wait
    a = p.parse_args(["motion", "clearance", "arm~block", "--from", "0 deg", "--to", "90 deg"])
    assert (a.from_, a.to) == ("0 deg", "90 deg")


@pytest.mark.skipif(not (os.environ.get("ANVIL_LIVE_URL") and os.environ.get("ANVIL_LIVE_MOTION_URL")),
                    reason="ANVIL_LIVE_URL and ANVIL_LIVE_MOTION_URL not set")
def test_guide_runs_verbatim(tmp_path: Path) -> None:
    """Every command in `anvil motion --help`, exactly as printed, against a live engine and
    motiond (it creates a new project there: use private ones)."""
    env = {**os.environ, "ANVIL_ENGINE_URL": os.environ["ANVIL_LIVE_URL"],
           "ANVIL_MOTION_URL": os.environ["ANVIL_LIVE_MOTION_URL"],
           "PATH": f"{Path(sys.executable).parent}{os.pathsep}{os.environ['PATH']}"}
    script = Path(__file__).parents[1] / "dev" / "run_help_example.py"
    r = subprocess.run([sys.executable, str(script), "anvil_agent.motion_cli:GUIDE"],
                       cwd=tmp_path, env=env,
                       capture_output=True, text=True, timeout=600, check=False)
    assert r.returncode == 0 and "ALL OK" in r.stdout, r.stdout[-2000:]
