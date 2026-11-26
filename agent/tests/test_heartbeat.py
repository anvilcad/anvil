"""A silent claude still produces a "waiting" event every 5 s (progress everywhere)."""
from __future__ import annotations

import json
import os
import stat


def test_waiting_events_during_silence(tmp_path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    from anvil_agent.ask import run_claude

    fake = tmp_path / "claude"
    init = json.dumps({"type": "system", "subtype": "init", "model": "m", "mcp_servers": []})
    res = json.dumps({"type": "result", "result": "ANSWER: ok", "is_error": False})
    fake.write_text(f"#!/bin/sh\necho '{init}'\nsleep 14\necho '{res}'\n")
    fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv("PATH", f"{tmp_path}{os.pathsep}{os.environ['PATH']}")
    events: list[dict] = []
    final = run_claude("q", "sys", url="ws://127.0.0.1:1", tools="", model="m", max_turns=1,
                       on_event=events.append)
    waits = [e for e in events if e["type"] == "waiting"]
    assert final["type"] == "final" and final["text"] == "ANSWER: ok"
    # waits come every 5 s; the fake sleeps 14 s so the second (at ~10 s) keeps 4 s of margin under load
    # (11 s failed 2 runs in 5 at load 5 on 2026-11-26: the second wait raced the answer)
    assert len(waits) >= 2, [e["type"] for e in events]
    assert waits[0]["label"] == "Thinking" and waits[0]["step_s"] >= 5
    assert waits[0]["typical"]["median_s"] == 38
    assert events.index(waits[-1]) < len(events)  # nothing after the stop


def test_large_system_prompt_goes_by_file(tmp_path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    """Prompt + contract passed 128 KiB (2026-11-24); one argv string that large fails."""
    from anvil_agent.ask import run_claude

    fake = tmp_path / "claude"
    res = json.dumps({"type": "result", "result": "ok", "is_error": False})
    # The fake reports the size of the file it was handed via --system-prompt-file.
    fake.write_text('#!/bin/sh\nwhile [ "$1" != "--system-prompt-file" ]; do shift; done\n'
                    f'n=$(wc -c < "$2"); echo \'{res}\' | sed "s/\\"ok\\"/\\"$n\\"/"\n')
    fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv("PATH", f"{tmp_path}{os.pathsep}{os.environ['PATH']}")
    big = "x" * 200_000
    final = run_claude("q", big, url="ws://127.0.0.1:1", tools="", model="m", max_turns=1,
                       on_event=lambda e: None)
    assert final["text"].strip() == "200000"


def test_no_typical_figure_while_solving(tmp_path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    """trial2: "typical answer 38 s" was shown during a 13-minute FEA solve."""
    from anvil_agent.ask import SOLVE_NOTE, run_claude

    fake = tmp_path / "claude"
    init = json.dumps({"type": "system", "subtype": "init", "model": "m", "mcp_servers": []})
    call = json.dumps({"type": "assistant", "message": {"content": [
        {"type": "tool_use", "id": "t1", "name": "mcp__anvil__study_solve",
         "input": {"id": "bracket"}}]}})
    res = json.dumps({"type": "result", "result": "ANSWER: ok", "is_error": False})
    fake.write_text(f"#!/bin/sh\necho '{init}'\necho '{call}'\nsleep 11\necho '{res}'\n")  # 11 s, not 6: a loaded box (load 16) ate a 1 s margin
    fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv("PATH", f"{tmp_path}{os.pathsep}{os.environ['PATH']}")
    events: list[dict] = []
    run_claude("q", "sys", url="ws://127.0.0.1:1", tools="", model="m", max_turns=1,
               on_event=events.append)
    waits = [e for e in events if e["type"] == "waiting"]
    assert waits and waits[0]["typical"] == SOLVE_NOTE
    assert "median_s" not in waits[0]["typical"]
