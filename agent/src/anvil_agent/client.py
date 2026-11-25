"""JSON-RPC 2.0 over WebSocket client for the anvil engine (CONTRACT.md section 6)."""

from __future__ import annotations

import json
import os
import time
from collections.abc import Callable
from typing import Any

from websockets.exceptions import WebSocketException
from websockets.sync.client import ClientConnection, connect

DEFAULT_URL = "ws://127.0.0.1:7878"

Notify = Callable[[str, dict[str, Any]], None]


class EngineError(Exception):
    """A JSON-RPC error from the engine, or a transport failure (kind='transport')."""

    def __init__(self, message: str, *, code: int = 0, kind: str = "internal", data: Any = None):
        super().__init__(message)
        self.code = code
        self.kind = kind
        self.data = data

    def to_json(self) -> dict[str, Any]:
        return {"code": self.code, "message": str(self), "kind": self.kind, "data": self.data}


def engine_url(explicit: str | None = None) -> str:
    return explicit or os.environ.get("ANVIL_ENGINE_URL") or DEFAULT_URL


class EngineClient:
    """One WebSocket connection. Notifications that arrive while waiting go to `on_notify`."""

    def __init__(self, url: str | None = None, *, on_notify: Notify | None = None,
                 timeout: float = 600.0, client_name: str | None = "cli",
                 hello: str = "engine.hello") -> None:
        self.url = engine_url(url)
        self.hello = hello  # anvil-circuits answers circuits.hello on the same protocol
        # engine.hello names the edit source in the engine's history (section 15).
        self.client_name = client_name
        self.on_notify = on_notify
        self.timeout = timeout
        self._ws: ClientConnection | None = None
        self._next_id = 1
        self.backlog: list[tuple[str, dict[str, Any]]] = []
        # Ids of the requests this client sent: progress notifications carry the request_id
        # that started the work, so a client can show only its own (exo-trial batch 7).
        self.sent_ids: set[int] = set()

    def __enter__(self) -> EngineClient:
        self.connect()
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def connect(self) -> None:
        if self._ws is not None:
            return
        try:
            # Field blobs come back base64 in one message; the default 1 MiB cap is too small.
            # websockets >= 17 wants connect() entered as a context manager.
            self._ws = connect(self.url, max_size=512 * 1024 * 1024, open_timeout=5).__enter__()
        except (OSError, WebSocketException, TimeoutError) as exc:
            raise EngineError(
                f"cannot reach the engine at {self.url}: {exc}", kind="transport"
            ) from exc
        if self.client_name:
            try:
                self.call(self.hello, {"client": self.client_name})
            except EngineError as exc:
                # An engine older than contract r13 has no engine.hello; edits then
                # just carry no source. Anything else is a real failure.
                unknown = exc.code == -32601 or "not found" in str(exc).lower()
                if not unknown:
                    raise

    def close(self) -> None:
        if self._ws is not None:
            self._ws.__exit__(None, None, None)
            self._ws = None

    def _recv(self, timeout: float | None) -> dict[str, Any]:
        assert self._ws is not None
        try:
            raw = self._ws.recv(timeout=timeout)
        except TimeoutError:
            raise
        except WebSocketException as exc:
            self._ws = None
            raise EngineError(f"engine connection lost: {exc}", kind="transport") from exc
        msg = json.loads(raw)
        if not isinstance(msg, dict):
            raise EngineError(f"engine sent a non-object message: {raw!r:.200}", kind="transport")
        return msg

    def _dispatch(self, msg: dict[str, Any]) -> None:
        method = msg.get("method", "")
        params = msg.get("params") or {}
        self.backlog.append((method, params))
        if self.on_notify:
            self.on_notify(method, params)

    def call(self, method: str, params: dict[str, Any] | None = None) -> Any:
        self.connect()
        assert self._ws is not None
        req_id = self._next_id
        self._next_id += 1
        self.sent_ids.add(req_id)
        self._ws.send(json.dumps(
            {"jsonrpc": "2.0", "id": req_id, "method": method, "params": params or {}}
        ))
        deadline = time.monotonic() + self.timeout
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise EngineError(f"{method}: no reply in {self.timeout:.0f} s", kind="transport")
            try:
                msg = self._recv(remaining)
            except TimeoutError:
                continue
            if "id" not in msg or msg.get("id") is None:
                self._dispatch(msg)
                continue
            if msg["id"] != req_id:
                continue
            if "error" in msg:
                err = msg["error"] or {}
                data = err.get("data")
                kind = data.get("kind", "internal") if isinstance(data, dict) else "internal"
                raise EngineError(
                    err.get("message", "engine error"), code=err.get("code", 0), kind=kind, data=data
                )
            return msg.get("result")

    def wait_for(self, method: str, match: Callable[[dict[str, Any]], bool],
                 timeout: float | None = None) -> dict[str, Any]:
        """Block until a notification `method` whose params satisfy `match` arrives."""
        for m, p in self.backlog:
            if m == method and match(p):
                return p
        self.connect()
        deadline = time.monotonic() + (timeout or self.timeout)
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise EngineError(f"no {method} notification in time", kind="transport")
            try:
                msg = self._recv(remaining)
            except TimeoutError:
                continue
            if msg.get("id") is not None:
                continue
            self._dispatch(msg)
            if msg.get("method") == method and match(msg.get("params") or {}):
                return msg.get("params") or {}

    def solve(self, study_id: str, overrides: dict[str, Any] | None = None) -> dict[str, Any]:
        """study.solve, wait for study.done, return study.result (CONTRACT.md section 10).

        study.solve replies at start ({id, started: true}). A reply that already
        carries a final status is still trusted, so an engine that answers at the
        end does not hang us. With `overrides` (section 29) it is a what-if solve:
        nothing is committed, and the result lives under the reply's result_id.
        """
        self.backlog.clear()
        params: dict[str, Any] = {"id": study_id}
        if overrides:
            params["overrides"] = overrides
        reply = self.call("study.solve", params)
        rid = reply.get("result_id", study_id) if isinstance(reply, dict) else study_id
        status = reply.get("status") if isinstance(reply, dict) else None
        if status in (None, "running", "queued", "started"):
            done = self.wait_for("study.done", lambda p: p.get("id") == rid)
            if done.get("status") == "discarded":
                raise EngineError("the what-if result was discarded: the project changed "
                                  "while it was solving", kind="solver")
        return self.call("study.result", {"id": rid})
