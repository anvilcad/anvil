"""A long-lived client survives being idle (2026-11-26: with websockets' default max_queue of 16,
a connection left idle while the engine broadcast another client's progress stopped reading,
missed its keepalive pongs and was killed about 40 s later; the next call raised a raw
ConnectionClosedError that the MCP server's EngineError handler did not catch)."""
from __future__ import annotations

import asyncio
import json
import os
import threading
import time
from collections.abc import Iterator

import pytest
from websockets.asyncio.server import serve

from anvil_agent.client import EngineClient


def _engine(drop_after_first: bool = False, flood: int = 0) -> Iterator[str]:
    loop = asyncio.new_event_loop()
    ready = threading.Event()
    box: dict = {"n": 0}

    async def handler(ws) -> None:  # type: ignore[no-untyped-def]
        async for raw in ws:
            msg = json.loads(raw)
            box["n"] += 1
            await ws.send(json.dumps({"jsonrpc": "2.0", "id": msg["id"], "result": {"n": box["n"]}}))
            for i in range(flood):
                await ws.send(json.dumps({"jsonrpc": "2.0", "method": "study.progress",
                                          "params": {"id": "other", "fraction": i / max(flood, 1)}}))
            if drop_after_first and box["n"] == 1:
                await ws.close()
                return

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
def dropping_engine() -> Iterator[str]:
    yield from _engine(drop_after_first=True)


@pytest.fixture()
def flooding_engine() -> Iterator[str]:
    yield from _engine(flood=40)


def test_a_connection_dropped_while_idle_reconnects(dropping_engine) -> None:  # type: ignore[no-untyped-def]
    with EngineClient(dropping_engine, client_name=None, timeout=5) as c:
        assert c.call("a") == {"n": 1}
        time.sleep(0.3)                     # the engine has closed it meanwhile
        assert c.call("b") == {"n": 2}      # nothing of "b" was sent before: reconnected, sent once


@pytest.mark.skipif(not os.environ.get("ANVIL_SLOW_TESTS"), reason="50 s: set ANVIL_SLOW_TESTS=1")
def test_idle_through_a_broadcast_flood(flooding_engine) -> None:  # type: ignore[no-untyped-def]
    with EngineClient(flooding_engine, client_name=None, timeout=10) as c:
        c.call("flood")
        time.sleep(50)                      # past websockets' 20 s ping + 20 s timeout
        assert c.call("again")["n"] == 2
