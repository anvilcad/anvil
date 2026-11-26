"""Shipped examples are discoverable (trial2: Ask said the eddy-disc example "could not be found")."""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from anvil_agent.examples import (ExampleError, copy_to, example_study, list_examples,
                                  unsaved_changes)


def test_lists_every_shipped_example_with_a_summary() -> None:
    names = {e["name"]: e for e in list_examples()}
    assert {"eddy-disc", "rocket", "torch"} <= set(names)
    eddy = names["eddy-disc"]
    assert eddy["summary"] == "braking torque of a rotating disc under a magnet pole"
    assert [s["id"] for s in eddy["studies"]] == ["eddy-disc-torque"]
    assert all(e["summary"] for e in names.values())        # no README: the study's question


def test_example_study_reads_without_opening() -> None:
    got = example_study("eddy-disc")
    assert got["study"]["id"] == "eddy-disc-torque" and "readme" in got
    with pytest.raises(ExampleError, match="has studies"):
        example_study("rocket")                               # several: name one
    assert example_study("rocket", "rocket-perf")["study"]["id"] == "rocket-perf"
    with pytest.raises(ExampleError, match="the examples are: .*eddy-disc"):
        example_study("eddy")


def test_copy_never_overwrites(tmp_path: Path) -> None:
    a = copy_to("eddy-disc", tmp_path)
    b = copy_to("eddy-disc", tmp_path)
    assert a.name == "eddy-disc" and b.name == "eddy-disc-2"
    assert (b / "eddy-disc.anvil.json").is_file() and (b / "studies").is_dir()


def test_unsaved_changes() -> None:
    assert not unsaved_changes({"document": {"parts": []}, "revision": 3, "saved_revision": None})
    assert unsaved_changes({"document": {"parts": [{"id": "p"}]}, "revision": 3,
                            "saved_revision": 2})
    assert not unsaved_changes({"document": {"parts": [{"id": "p"}]}, "revision": 3,
                                "saved_revision": 3})


def test_ask_tools(engine_url: str) -> None:
    msgs = [{"jsonrpc": "2.0", "id": 1, "method": "tools/call",
             "params": {"name": "examples", "arguments": {}}},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/call",
             "params": {"name": "example_study", "arguments": {"example": "eddy-disc"}}}]
    p = subprocess.run([sys.executable, "-m", "anvil_agent", "--url", engine_url, "mcp"],
                       input="".join(json.dumps(m) + "\n" for m in msgs), capture_output=True,
                       text=True, timeout=60, check=False)
    r = {x["id"]: x["result"] for x in map(json.loads, p.stdout.splitlines())}
    listed = json.loads(r[1]["content"][0]["text"])
    assert any(e["name"] == "eddy-disc" for e in listed)
    assert json.loads(r[2]["content"][0]["text"])["study"]["id"] == "eddy-disc-torque"


def test_examples_help_runs_verbatim(tmp_path: Path) -> None:
    """`anvil examples --help`'s worked example as printed (opt-in: it saves and replaces the
    project of ANVIL_LIVE_URL's engine, so point it at a private one)."""
    if not os.environ.get("ANVIL_LIVE_URL"):
        pytest.skip("ANVIL_LIVE_URL not set")
    env = {**os.environ, "ANVIL_ENGINE_URL": os.environ["ANVIL_LIVE_URL"],
           "PATH": f"{Path(sys.executable).parent}{os.pathsep}{os.environ['PATH']}"}
    script = Path(__file__).parents[1] / "dev" / "run_help_example.py"
    r = subprocess.run([sys.executable, str(script), "anvil_agent.cli:EXAMPLES_HELP"],
                       cwd=tmp_path, env=env, capture_output=True, text=True, timeout=600,
                       check=False)
    assert r.returncode == 0 and "ALL OK" in r.stdout, r.stdout[-2000:]


def test_expected_cost_text() -> None:
    from anvil_agent.examples import expected_text

    assert expected_text(None) == "" and expected_text({"peak_mib": 400}) == ""
    assert expected_text({"wall_s": 12.4, "peak_mib": 480, "measured_at": "05d8d9a"}) == \
        "about 12 s, peak 480 MiB (measured at 05d8d9a)"
    assert expected_text({"wall_s": 1080}) == "about 18 min"
    assert expected_text({"wall_s": 1778.9, "peak_mib": 2146, "measured_at": "73003cf",
                          "note": "peak derived: 1645 MiB over the solve's start + 501 MiB"}) == \
        ("about 30 min, peak 2146 MiB (measured at 73003cf); peak derived: 1645 MiB over the "
         "solve's start + 501 MiB")


def test_expected_short_for_the_list() -> None:
    from anvil_agent.examples import expected_short

    assert expected_short({"wall_s": 0.5, "peak_mib": 483}) == "<1 s, 483 MiB"   # not "0 s"
    assert expected_short({"wall_s": 1778.9, "peak_mib": 2146, "note": "derived"}) == "30 min, 2146 MiB*"
    assert expected_short(None) == ""


def test_every_shipped_study_states_its_cost() -> None:
    """anvil-f8 measured them all (3bb7a1f); a new example without a cost fails here."""
    missing = [s["id"] for e in list_examples() for s in e["studies"]
               if not (s.get("expected") or {}).get("wall_s")]
    assert not missing, f"studies without an expected cost: {missing}"
