"""Dry-run proposals on a scratch engine (needs the real engine binary; skipped without it)."""
from __future__ import annotations

import os
import shutil
import socket
import subprocess
import tempfile
import time
from pathlib import Path

import pytest

from anvil_agent.client import EngineClient
from anvil_agent.dryrun import _engine_bin, check

BAR = Path(__file__).resolve().parents[1] / "eval" / "projects" / "bar.anvil.json"


@pytest.fixture()
def live(monkeypatch):  # type: ignore[no-untyped-def]
    eng = _engine_bin()
    if eng is None:
        pytest.skip("no engine binary")
    base = Path("/mnt/anvil/cache") if Path("/mnt/anvil/cache").is_dir() else None
    data = Path(tempfile.mkdtemp(prefix="anvil-dr-test-", dir=base))
    src = Path(os.environ.get("ANVIL_DATA") or Path.home() / ".local/share/anvil")
    if (src / "materials.db").exists():
        shutil.copy2(src / "materials.db", data / "materials.db")
    monkeypatch.setenv("ANVIL_DATA", str(data))
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    p = subprocess.Popen([str(eng), "serve", "--port", str(port)], cwd=str(eng.parents[2]),
                         env={**os.environ, "ANVIL_DATA": str(data)},
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         start_new_session=True)
    for _ in range(120):
        try:
            socket.create_connection(("127.0.0.1", port), timeout=0.3).close()
            break
        except OSError:
            time.sleep(0.25)
    url = f"ws://127.0.0.1:{port}"
    with EngineClient(url) as c:
        c.call("project.open", {"path": str(BAR)})
        if not (data / "materials.db").exists():
            pytest.skip("engine made no materials.db")
        yield c
    os.killpg(p.pid, 15)
    p.wait(timeout=10)
    shutil.rmtree(data, ignore_errors=True)


def test_good_proposal_passes_bad_ones_are_dropped(live) -> None:  # type: ignore[no-untyped-def]
    doc = live.call("project.get")
    doc = doc.get("project", doc)
    name = next(iter(doc.get("parameters") or {"h": 0}))
    good = {"title": "good", "kind": "calls",
            "calls": [{"method": "param.set", "params": {"name": name, "value": "120 mm"}}]}
    bad_call = {"title": "bad call", "kind": "calls",
                "calls": [{"method": "region.set", "params": {"name": "x.y", "part": "nope",
                                                             "select": "faces_of:e1.top"}}]}
    bad_study = {"title": "bad study", "kind": "calls",
                 "calls": [{"method": "study.put", "params": {"study": {
                     "id": "s-bad", "quantities": [], "equations": [
                         {"kind": "pde", "expr": "laplacian(T) = 0", "region": "geo_0"}]}}}]}
    t0 = time.monotonic()
    kept, errors = check([good, bad_call, bad_study], live)
    print(f"dry run {time.monotonic() - t0:.1f} s")
    assert [p["title"] for p in kept] == ["good"] and kept[0]["dry_run"] == "ok", errors
    print("\n".join(errors))
    assert len(errors) == 2 and all("tried on a copy" in e for e in errors)
    after = live.call("project.get")
    assert after.get("project", after).get("parameters") == doc.get("parameters")  # untouched
