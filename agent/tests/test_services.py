"""Pid-file service lifecycle: start, stop only what was started, refuse a reused pid."""
from __future__ import annotations

import json
import socket
import sys

import pytest

from anvil_agent import services as S


def _port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


SERVER = "import socket,sys,time\ns=socket.socket();s.bind(('127.0.0.1',int(sys.argv[1])));" \
         "s.listen();time.sleep(300)"


def test_start_stop_and_stale(tmp_path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))
    port = _port()
    rec = S.start("engine", [sys.executable, "-c", SERVER, str(port)], port, root=tmp_path,
                  log=tmp_path / "e.log", timeout=20)
    assert S._port_open(port) and S.records()[0]["alive"]
    with pytest.raises(S.ServiceError, match="already runs"):
        S.start("engine", [sys.executable, "-c", SERVER, str(port)], port, root=tmp_path,
                log=tmp_path / "e.log", timeout=5)
    assert "stopped engine" in S.stop("engine", port)
    assert not S._port_open(port) and S.records() == []
    assert "no engine" in S.stop("engine", port)
    assert rec["pid"] > 0


def test_reused_pid_is_never_stopped(tmp_path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    """A record whose pid now runs a different command is stale: removed, nothing killed."""
    import subprocess
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))
    other = subprocess.Popen(["sleep", "30"])
    try:
        f = S.run_dir() / "engine-1.json"
        f.write_text(json.dumps({"pid": other.pid, "pgid": other.pid, "port": 1,
                                 "kind": "engine", "cmd": ["anvil-engine", "serve"]}))
        assert "already gone" in S.stop("engine", 1)
        assert other.poll() is None          # the unrelated process is untouched
    finally:
        other.kill()
        other.wait()


def test_shared_session_warning() -> None:
    recs = [{"kind": "engine", "alive": True, "port": 1, "data": "/d"},
            {"kind": "engine", "alive": True, "port": 2, "data": "/d"},
            {"kind": "engine", "alive": True, "port": 3, "data": "/d",
             "session_dir": "/d/sessions/3"}]
    w = S.shared_sessions(recs)
    assert len(w) == 1 and "1, 2" in w[0]
