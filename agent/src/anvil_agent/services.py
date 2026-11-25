"""Start, stop and inspect local anvil services (engine, agent service), by pid file.

exo-trial reports (2026-11-25): users run several headless engines, and
closing `anvil desktop` left its engine and agent service running. Both
need the same thing: a service started here is recorded in a pid file per
kind and port, and a stop only ever stops what such a file names, after
checking that the live process still runs the recorded command (a reused
pid is refused). Nothing is ever stopped by port, name or pattern.

Pid files: $XDG_STATE_HOME/anvil/run/<kind>-<port>.json
    {pid, pgid, port, kind, root, cmd, data, session_dir, started}
"""

from __future__ import annotations

import json
import os
import signal
import subprocess
import time
from pathlib import Path
from typing import Any


class ServiceError(Exception):
    pass


def run_dir() -> Path:
    base = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local" / "state")
    d = base / "anvil" / "run"
    d.mkdir(parents=True, exist_ok=True)
    return d


def data_dir() -> Path:
    d = os.environ.get("ANVIL_DATA")
    return Path(d) if d else Path(os.environ.get("XDG_DATA_HOME") or
                                  Path.home() / ".local" / "share") / "anvil"


def _file(kind: str, port: int) -> Path:
    return run_dir() / f"{kind}-{port}.json"


def _cmdline(pid: int) -> list[str]:
    try:
        raw = Path(f"/proc/{pid}/cmdline").read_bytes()
    except OSError:
        return []
    return [a.decode(errors="ignore") for a in raw.split(b"\0") if a]


def _alive(rec: dict[str, Any]) -> bool:
    """The recorded process is alive AND still runs the recorded command."""
    cmd = _cmdline(int(rec.get("pid", 0)))
    return bool(cmd) and cmd[: len(rec.get("cmd") or [])] == rec.get("cmd")


def _port_open(port: int) -> bool:
    import socket

    with socket.socket() as s:
        s.settimeout(0.3)
        return s.connect_ex(("127.0.0.1", port)) == 0


def start(kind: str, cmd: list[str], port: int, *, root: Path, log: Path,
          env: dict[str, str] | None = None, cwd: Path | None = None,
          timeout: float = 120.0, on_wait: Any = None) -> dict[str, Any]:
    """Start a service in its own session, record it, wait until it listens."""
    rec_path = _file(kind, port)
    if rec_path.exists():
        old = json.loads(rec_path.read_text())
        if _alive(old):
            raise ServiceError(f"an anvil {kind} started by anvil already runs on {port} "
                               f"(pid {old['pid']}); stop it first")
        rec_path.unlink()  # stale: the process is gone
    if _port_open(port):
        raise ServiceError(f"port {port} is already in use")
    full_env = {**os.environ, **(env or {})}
    log.parent.mkdir(parents=True, exist_ok=True)
    proc = subprocess.Popen(cmd, env=full_env, cwd=str(cwd) if cwd else None,
                            stdout=open(log, "ab"), stderr=subprocess.STDOUT,  # noqa: SIM115
                            start_new_session=True)
    rec = {"pid": proc.pid, "pgid": proc.pid, "port": port, "kind": kind,
           "root": str(root), "cmd": _cmdline(proc.pid) or cmd, "log": str(log),
           "data": full_env.get("ANVIL_DATA", str(data_dir())),
           "session_dir": full_env.get("ANVIL_SESSION_DIR"), "started": time.time()}
    rec_path.write_text(json.dumps(rec, indent=1))
    t0 = time.monotonic()
    deadline = t0 + timeout
    said = t0
    while time.monotonic() < deadline:
        if on_wait and time.monotonic() - said >= 5:  # never silent past 5 s
            said = time.monotonic()
            on_wait(said - t0)
        if proc.poll() is not None:
            rec_path.unlink(missing_ok=True)
            raise ServiceError(f"{kind} exited with {proc.returncode} before listening on "
                               f"{port}; log: {log}")
        if _port_open(port):
            rec["cmd"] = _cmdline(proc.pid) or rec["cmd"]
            rec_path.write_text(json.dumps(rec, indent=1))
            return rec
        time.sleep(0.3)
    stop(kind, port)
    raise ServiceError(f"{kind} did not listen on {port} within {timeout:.0f} s; log: {log}")


def stop(kind: str, port: int, timeout: float = 10.0) -> str:
    """Stop the service a pid file names. Returns what happened, in words."""
    rec_path = _file(kind, port)
    if not rec_path.exists():
        return f"no {kind} started by anvil on {port}"
    rec = json.loads(rec_path.read_text())
    if not _alive(rec):
        rec_path.unlink(missing_ok=True)
        return f"{kind} on {port} was already gone (stale record removed)"
    try:
        os.killpg(int(rec["pgid"]), signal.SIGTERM)
    except ProcessLookupError:
        pass
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline and _alive(rec):
        time.sleep(0.2)
    if _alive(rec):
        try:
            os.killpg(int(rec["pgid"]), signal.SIGKILL)
        except ProcessLookupError:
            pass
    # The process can stop running its command a moment before its listening socket is
    # gone; a caller restarting on the same port must not race it (seen in the suite).
    end = time.monotonic() + 5
    while time.monotonic() < end and _port_open(port):
        time.sleep(0.1)
    rec_path.unlink(missing_ok=True)
    return f"stopped {kind} on {port} (pid {rec['pid']})"


def records() -> list[dict[str, Any]]:
    out = []
    for f in sorted(run_dir().glob("*.json")):
        try:
            rec = json.loads(f.read_text())
        except (OSError, json.JSONDecodeError):
            continue
        rec["alive"] = _alive(rec)
        out.append(rec)
    return out


def shared_sessions(recs: list[dict[str, Any]]) -> list[str]:
    """Warnings for live engines that would autosave into the same session directory."""
    seen: dict[str, list[int]] = {}
    for r in recs:
        if r.get("kind") == "engine" and r.get("alive"):
            key = r.get("session_dir") or str(Path(r.get("data", "")) / "session")
            seen.setdefault(key, []).append(int(r["port"]))
    return [f"engines on ports {', '.join(map(str, ps))} share the session directory {d}: "
            "their autosaves overwrite each other; give each its own --data"
            for d, ps in seen.items() if len(ps) > 1]
