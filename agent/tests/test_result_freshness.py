"""`study result` during a re-run says the result is the previous run's (trial2, t2-struct 2026-11-26:
a poll during a re-run got the old failed result back at once and logged it as the new outcome)."""
from __future__ import annotations

import asyncio
import json
import threading
from collections.abc import Iterator

import pytest
from websockets.asyncio.server import serve

from anvil_agent.client import EngineClient, result_now


def _engine(busy: dict, finish_after: float | None = None) -> Iterator[str]:
    """engine.busy replies `busy`; study.result gives the OLD result until the run finishes. With
    finish_after, the run sends progress, then study.done, and the result becomes the NEW one."""
    loop = asyncio.new_event_loop()
    ready = threading.Event()
    box: dict = {"done": False}

    async def handler(ws) -> None:  # type: ignore[no-untyped-def]
        async def finish() -> None:
            t = 0.0
            while t < (finish_after or 0):
                await asyncio.sleep(0.1)
                t += 0.1
                await ws.send(json.dumps({"jsonrpc": "2.0", "method": "study.progress",
                                          "params": {"id": "s", "fraction": 0.5}}))
            box["done"] = True
            await ws.send(json.dumps({"jsonrpc": "2.0", "method": "study.done",
                                      "params": {"id": "s", "status": "ok"}}))

        started = False
        async for raw in ws:
            msg = json.loads(raw)
            m, mid = msg.get("method"), msg.get("id")
            if m == "engine.busy":
                r = {"busy": False, "solving": [], "sweeps": [], "running": None, "queued": []} \
                    if box["done"] else busy
                if finish_after is not None and not started:
                    started = True
                    asyncio.ensure_future(finish())
            elif m == "study.result":
                r = {"study": "s", "status": "ok" if box["done"] else "error",
                     "scalars": {"run": {"value": "new" if box["done"] else "old"}}}
            else:
                r = {}
            await ws.send(json.dumps({"jsonrpc": "2.0", "id": mid, "result": r}))

    async def main() -> None:
        async with serve(handler, "127.0.0.1", 0) as srv:
            box["port"] = srv.sockets[0].getsockname()[1]
            box["stop"] = asyncio.get_running_loop().create_future()
            ready.set()
            await box["stop"]

    th = threading.Thread(target=lambda: loop.run_until_complete(main()), daemon=True)
    th.start()
    ready.wait(5)
    yield f"ws://127.0.0.1:{box['port']}"
    loop.call_soon_threadsafe(box["stop"].set_result, None)
    th.join(5)


QUEUED = {"busy": True, "solving": ["s", "t"], "sweeps": [], "running": {"id": "t", "seconds": 3.0},
          "queued": ["s"]}
RUNNING = {"busy": True, "solving": ["s"], "sweeps": [], "running": {"id": "s", "seconds": 65.0},
           "queued": []}
IDLE = {"busy": False, "solving": [], "sweeps": [], "running": None, "queued": []}


@pytest.fixture()
def queued_engine() -> Iterator[str]:
    yield from _engine(QUEUED)


@pytest.fixture()
def running_engine() -> Iterator[str]:
    yield from _engine(RUNNING)


@pytest.fixture()
def idle_engine() -> Iterator[str]:
    yield from _engine(IDLE)


@pytest.fixture()
def finishing_engine() -> Iterator[str]:
    yield from _engine(RUNNING, finish_after=0.5)


def test_a_queued_rerun_marks_the_old_result(queued_engine) -> None:  # type: ignore[no-untyped-def]
    with EngineClient(queued_engine, client_name=None) as c:
        r = result_now(c, "s")
    assert next(iter(r)) == "newer_run"                      # first, so it is read before the rest
    assert r["newer_run"]["state"] == "queued" and r["newer_run"]["started"] is None
    assert "PREVIOUS run's result" in r["newer_run"]["note"]
    assert r["scalars"]["run"]["value"] == "old"


def test_a_running_rerun_says_when_it_started(running_engine) -> None:  # type: ignore[no-untyped-def]
    with EngineClient(running_engine, client_name=None) as c:
        r = result_now(c, "s")
    nr = r["newer_run"]
    assert nr["state"] == "solving" and len(nr["started"]) == 8     # HH:MM:SS
    assert nr["note"].startswith(f"a newer run of 's' is solving (started {nr['started']})")


def test_no_rerun_no_mark(idle_engine) -> None:  # type: ignore[no-untyped-def]
    with EngineClient(idle_engine, client_name=None) as c:
        assert "newer_run" not in result_now(c, "s")


def test_wait_returns_the_new_runs_result(finishing_engine) -> None:  # type: ignore[no-untyped-def]
    with EngineClient(finishing_engine, client_name=None, timeout=5) as c:
        r = result_now(c, "s", wait=True)
    assert "newer_run" not in r and r["scalars"]["run"]["value"] == "new"
