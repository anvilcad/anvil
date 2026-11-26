from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from anvil_agent import version as V


def _repo(tmp: Path) -> Path:
    def git(*a: str) -> None:
        subprocess.run(["git", "-C", str(tmp), *a], check=True, capture_output=True)

    git("init", "-q")
    git("config", "user.email", "t@example.org")
    git("config", "user.name", "t")
    for comp in ("engine", "agent", "app"):
        (tmp / comp / "src").mkdir(parents=True)
        (tmp / comp / "src" / "x.py").write_text("1\n")
    git("add", ".")
    git("commit", "-qm", "one")
    return tmp


def test_component_rev_ignores_other_components(tmp_path: Path) -> None:
    root = _repo(tmp_path)
    eng = V.component_rev(root, "engine")
    (root / "app" / "src" / "x.py").write_text("2\n")
    subprocess.run(["git", "-C", str(root), "commit", "-qam", "app only"], check=True)
    assert V.component_rev(root, "engine") == eng      # an app commit is not an engine change
    (root / "engine" / "src" / "x.py").write_text("3\n")
    assert V.component_rev(root, "engine") == eng + "+dirty"


def test_report_same_different_and_down(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = _repo(tmp_path)
    monkeypatch.setattr(V, "_root", lambda: root)
    eng, agent = V.component_rev(root, "engine"), V.component_rev(root, "agent")
    replies = {"ws://e": {"engine_rev": eng}, "ws://a": {"agent_rev": "0000000"}}
    monkeypatch.setattr(V, "_hello", lambda url, method: replies.get(url))
    out = V.report("ws://e", "ws://a")
    assert out.splitlines()[0].startswith(f"anvil {V.__version__} (")
    assert f"engine at ws://e: same code (engine {eng})" in out
    assert f"it runs agent 0000000, this install has {agent}" in out
    assert "not reachable" in V.report("ws://nobody", "ws://a")
    monkeypatch.setattr(V, "_hello", lambda url, method: {"ok": True})
    assert "too old to report its revision" in V.report("ws://e", "ws://a")


def test_no_checkout(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(V, "_root", lambda: None)
    assert "revision unknown" in V.report("ws://e", "ws://a")
