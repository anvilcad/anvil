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


SOLVE_STALL_S = 600.0


def solve_stall_s() -> float:
    """How long a solve may go without any progress before the client stops waiting (not a
    cap on the solve: the engine keeps running). ANVIL_SOLVE_STALL_S overrides."""
    try:
        return float(os.environ.get("ANVIL_SOLVE_STALL_S", SOLVE_STALL_S))
    except ValueError:
        return SOLVE_STALL_S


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
            # max_queue=None: with the default 16, a connection left idle while the engine
            # broadcasts (another client's solve progress) stops reading once 16 messages wait,
            # so keepalive pongs go unread and websockets kills it ("keepalive ping timeout")
            # about 40 s later; the next call then failed (reproduced 2026-11-26, 40 broadcasts,
            # 50 s idle). Unread notifications are small; they wait in memory until read.
            self._ws = connect(self.url, max_size=512 * 1024 * 1024, open_timeout=5,
                               max_queue=None).__enter__()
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

    def call(self, method: str, params: dict[str, Any] | None = None,
             timeout: float | None = None) -> Any:
        self.connect()
        assert self._ws is not None
        req_id = self._next_id
        self._next_id += 1
        self.sent_ids.add(req_id)
        frame = json.dumps({"jsonrpc": "2.0", "id": req_id, "method": method, "params": params or {}})
        try:
            self._ws.send(frame)
        except WebSocketException:
            # the connection died while idle: nothing of this request was sent, so reconnecting
            # once and sending it is safe (a request already sent is never re-sent)
            self._ws = None
            self.connect()
            assert self._ws is not None
            try:
                self._ws.send(frame)
            except WebSocketException as exc:
                self._ws = None
                raise EngineError(f"engine connection lost: {exc}", kind="transport") from exc
        limit = timeout or self.timeout
        deadline = time.monotonic() + limit
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise EngineError(f"{method}: no reply in {limit:.0f} s", kind="transport")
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
                 timeout: float | None = None,
                 alive: Callable[[str, dict[str, Any]], bool] | None = None,
                 stall: float | None = None) -> dict[str, Any]:
        """Block until a notification `method` whose params satisfy `match` arrives.

        With `stall`, the wait has no wall-clock cap: it gives up only after `stall` seconds
        in which no notification satisfied `alive` (trial2, 2026-11-26: a fixed 10-minute wait
        dropped a topology solve the engine itself estimated at 18 minutes, and the caller then
        stopped the engine and lost the run). `timeout` still caps the whole wait if given.
        """
        for m, p in self.backlog:
            if m == method and match(p):
                return p
        self.connect()
        t0 = time.monotonic()
        if timeout:
            cap = t0 + timeout
        elif stall:
            cap = float("inf")        # only the stall ends a progressing wait
        else:
            cap = t0 + self.timeout
        last_alive = t0
        while True:
            now = time.monotonic()
            deadline = min(cap, last_alive + stall) if stall else cap
            remaining = deadline - now
            if remaining <= 0:
                if stall and now - last_alive >= stall:
                    raise EngineError(f"no progress for {stall / 60:.0f} min while waiting for "
                                      f"{method}", kind="stalled")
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
            if alive and alive(str(msg.get("method")), msg.get("params") or {}):
                last_alive = time.monotonic()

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
            def alive(m: str, p: dict[str, Any]) -> bool:
                return (m == "study.progress" and p.get("id") == rid) or m == "engine.progress"

            try:
                done = self.wait_for("study.done", lambda p: p.get("id") == rid, alive=alive,
                                     stall=solve_stall_s())
            except EngineError as exc:
                if exc.kind != "stalled":
                    raise
                # Say plainly the job may be alive, so nobody stops a running engine (trial2).
                raise EngineError(
                    f"{exc}. The solve of {rid!r} may still be running on the engine: check with "
                    f"`anvil study status`, and fetch the result with `anvil study result {rid}` "
                    "when it is done. Do not stop the engine. (ANVIL_SOLVE_STALL_S sets this "
                    "wait.)", kind="stalled") from exc
            if done.get("status") == "discarded":
                raise EngineError("the what-if result was discarded: the project changed "
                                  "while it was solving", kind="solver")
        return self.call("study.result", {"id": rid})


def newer_run(client: EngineClient, study_id: str) -> dict[str, Any] | None:
    """Is a newer run of this study solving or queued right now (engine.busy)? Then the stored
    result the engine serves is the PREVIOUS run's (trial2, t2-struct 2026-11-26: a poll during a
    re-run got the old failed result and logged it as the new one). The engine records no run id
    or finish time on a result, so this is what can be said: the state, and when it started."""
    try:
        b = client.call("engine.busy")
    except EngineError:
        return None
    if not isinstance(b, dict):
        return None
    run = b.get("running") if isinstance(b.get("running"), dict) else None
    if run and run.get("id") == study_id:
        sec = run.get("seconds")
        started = (time.strftime("%H:%M:%S", time.localtime(time.time() - sec))
                   if isinstance(sec, (int, float)) else None)
        state = "solving"
    elif study_id in (b.get("queued") or []):
        state, started = "queued", None
    elif study_id in (b.get("solving") or []):
        state, started = "solving", None   # an engine without the r90 queue
    else:
        return None
    note = (f"a newer run of {study_id!r} is {state}"
            + (f" (started {started})" if started else "")
            + "; this is the PREVIOUS run's result. Wait for it with `anvil study result "
            + f"{study_id} --wait`.")
    return {"state": state, "started": started, "note": note}


def result_now(client: EngineClient, study_id: str, wait: bool = False) -> dict[str, Any]:
    """study.result, marked when a newer run is solving or queued; with wait, waits for that run
    (study.done reaches every client) and returns its result instead."""
    nr = newer_run(client, study_id)
    if nr and wait:
        def alive(m: str, p: dict[str, Any]) -> bool:
            return (m == "study.progress" and p.get("id") == study_id) or m == "engine.progress"

        client.wait_for("study.done", lambda p: p.get("id") == study_id, alive=alive,
                        stall=solve_stall_s())
        nr = None
    res = client.call("study.result", {"id": study_id})
    if nr and isinstance(res, dict):
        res = {"newer_run": nr, **res}
    return res

