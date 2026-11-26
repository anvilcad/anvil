"""A solve is waited for while it progresses, not for a fixed time (trial2, 2026-11-26: a 10-minute
wait dropped a topology solve estimated at 18 min, and the run was lost when the engine was stopped)."""
from __future__ import annotations

import asyncio
import json
import threading
from collections.abc import Iterator

import pytest
from websockets.asyncio.server import serve

from anvil_agent.client import EngineClient, EngineError


def _fake_engine(progress_for: float) -> Iterator[str]:
    """study.solve replies 'started', then study.progress every 0.1 s for `progress_for` seconds,
    then study.done; progress_for < 0 means it goes silent after starting."""
    loop = asyncio.new_event_loop()
    ready = threading.Event()
    box: dict = {}

    async def handler(ws) -> None:  # type: ignore[no-untyped-def]
        async for raw in ws:
            msg = json.loads(raw)
            m, mid = msg.get("method"), msg.get("id")
            if m == "study.solve":
                await ws.send(json.dumps({"jsonrpc": "2.0", "id": mid,
                                          "result": {"id": "s", "started": True}}))
                if progress_for < 0:
                    continue
                t = 0.0
                while t < progress_for:
                    await asyncio.sleep(0.1)
                    t += 0.1
                    await ws.send(json.dumps({"jsonrpc": "2.0", "method": "study.progress",
                                              "params": {"id": "s", "fraction": t / progress_for}}))
                await ws.send(json.dumps({"jsonrpc": "2.0", "method": "study.done",
                                          "params": {"id": "s", "status": "ok"}}))
            else:
                await ws.send(json.dumps({"jsonrpc": "2.0", "id": mid,
                                          "result": {"status": "ok", "id": "s"}}))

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


@pytest.fixture()
def slow_engine() -> Iterator[str]:
    yield from _fake_engine(2.0)


@pytest.fixture()
def silent_engine() -> Iterator[str]:
    yield from _fake_engine(-1)


def test_a_progressing_solve_is_waited_for_past_any_fixed_time(slow_engine, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    monkeypatch.setenv("ANVIL_SOLVE_STALL_S", "0.5")
    # the client's own timeout (1 s) is shorter than the job (2 s): only the stall may end it
    with EngineClient(slow_engine, client_name=None, timeout=1.0) as c:
        assert c.solve("s")["status"] == "ok"


def test_a_silent_solve_says_it_may_still_be_running(silent_engine, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    monkeypatch.setenv("ANVIL_SOLVE_STALL_S", "0.4")
    with EngineClient(silent_engine, client_name=None, timeout=1.0) as c:
        with pytest.raises(EngineError) as e:
            c.solve("s")
    msg = str(e.value)
    assert e.value.kind == "stalled"
    assert "may still be running on the engine" in msg and "anvil study status" in msg
    assert "anvil study result s" in msg and "Do not stop the engine" in msg
