"""`anvil --version`: the package version, the install's git revision, and whether the
engine and agent service this CLI would talk to run the same code.

trial2 (2026-11-26): `anvil --version` said 0.1.0 before and after an ownbox
update; only `ownbox list` showed the revision. The package version never moves,
so the revision is what tells installs apart.

Components are compared the way the engine stamps itself (study.engine_rev): the
last commit that touched that component's src/, plus "+dirty" for uncommitted
edits there. The repo's HEAD alone would differ after any app or docs commit
although the engine is unchanged.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path
from typing import Any

from . import __version__


def _git(root: Path, *args: str) -> str:
    try:
        return subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True,
                              timeout=5, check=False).stdout.strip()
    except (OSError, subprocess.TimeoutExpired):
        return ""


def component_rev(root: Path, component: str) -> str:
    """Short hash of the last commit touching <component>/src, '+dirty' if edited there."""
    src = f"{component}/src"
    rev = _git(root, "log", "-1", "--format=%h", "--", src)
    if rev and _git(root, "status", "--porcelain", "--untracked-files=no", "--", src):
        rev += "+dirty"
    return rev


def _root() -> Path | None:
    try:
        from .desktop import repo_root

        root = repo_root()
    except Exception:  # noqa: BLE001 - an installed wheel has no checkout
        return None
    return root if (root / ".git").exists() else None


def agent_rev() -> str:
    root = _root()
    return component_rev(root, "agent") if root else ""


def _hello(url: str, method: str) -> dict[str, Any] | None:
    from .client import EngineClient

    try:
        with EngineClient(url, client_name=None, hello=method, timeout=2.0) as c:
            return c.call(method, {"client": "cli"}) or {}
    except Exception:  # noqa: BLE001 - not running is an answer, not an error
        return None


def report(engine_url: str, agent_url: str) -> str:
    root = _root()
    if root is None:
        return f"anvil {__version__} (revision unknown: not run from a git checkout)"
    head = _git(root, "rev-parse", "--short", "HEAD")
    dirty = " +uncommitted changes" if _git(root, "status", "--porcelain",
                                            "--untracked-files=no") else ""
    lines = [f"anvil {__version__} ({head}{dirty})", f"  install: {root}"]
    want = {"engine": component_rev(root, "engine"), "agent": component_rev(root, "agent")}
    for name, url, method, key in (("engine", engine_url, "engine.hello", "engine_rev"),
                                   ("agent service", agent_url, "agent.hello", "agent_rev")):
        comp = name.split()[0]
        got = _hello(url, method)
        if got is None:
            lines.append(f"  {name} at {url}: not reachable")
            continue
        theirs = str(got.get(key) or "")
        if not theirs:
            lines.append(f"  {name} at {url}: running, but too old to report its revision")
        elif theirs == want[comp]:
            lines.append(f"  {name} at {url}: same code ({comp} {theirs})")
        else:
            lines.append(f"  {name} at {url}: DIFFERENT code: it runs {comp} {theirs}, this "
                         f"install has {want[comp]}. Restart it to pick up the update")
    return "\n".join(lines)


def default_agent_url() -> str:
    return f"ws://127.0.0.1:{os.environ.get('ANVIL_AGENT_PORT', '7879')}"
