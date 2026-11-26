"""Agent service: lets the UI's Ask box run `anvil ask` / `anvil research`.

JSON-RPC 2.0 over WebSocket, default ws://127.0.0.1:7879 (the engine is 7878).
It is a separate process from the engine on purpose: the engine stays free of
claude, subprocesses and LLM failure modes, and the agent layer stays a client.

Methods:
  agent.ask      {question, project?, model?, snapshot?: bool, where?: {...}, audience?: plain|engineer}  -> {run_id}
                 where (contract 41): {workspace, stage?, selection?, link?}
                 snapshot: true points the agent at the stored annotations snapshot
  agent.research {question, study?, model?}    -> {run_id}
  agent.sweep    {study, params: ["NAME=low:high[:n]"], outputs?} -> {run_id}
                 progress events {type: "sweep_point", k, param, value, status, outputs};
                 final {type: "sweep", study, params, points, summary}
  agent.advise   {need, context?, where?, model?} -> {run_id}   tool-gap advisor (contract 37)
  agent.explain  {study, audience?, model?}    -> {run_id}   2-sentence plain summary
  agent.cancel   {run_id}                      -> {cancelled: bool}
  agent.runs     {}                            -> [{run_id, kind, question, state, rejected?}]
  agent.reject   {run_id, id}                  -> {ok}  log that the user rejected proposal id
Notifications (to the client that started the run):
  agent.progress {run_id, event}   event as in ask.py: init|text|tool_call|tool_result|error
  agent.done     {run_id, final}   final: {type:"final", text, is_error, ...} or {type:"error"}
"""

from __future__ import annotations

import asyncio
import itertools
import json
import subprocess
from collections.abc import Callable
from typing import Any

from websockets.asyncio.server import ServerConnection
from websockets.asyncio.server import serve as ws_serve

from .ask import AskError, ask, research
from .client import EngineError


class Service:
    def __init__(self, engine_url: str | None, log: Callable[[str], None]) -> None:
        self.engine_url = engine_url
        self.log = log
        self.runs: dict[str, dict[str, Any]] = {}
        self._ids = itertools.count(1)

    async def start(self, ws: ServerConnection, kind: str, p: dict[str, Any]) -> dict[str, Any]:
        question = p.get("question")
        if not isinstance(question, str) or not question.strip():
            raise ValueError("question is required")
        run_id = f"run-{next(self._ids)}"
        run: dict[str, Any] = {"run_id": run_id, "kind": kind, "question": question,
                               "state": "running", "proc": None}
        self.runs[run_id] = run
        loop = asyncio.get_running_loop()

        def send(method: str, params: dict[str, Any]) -> None:
            msg = json.dumps({"jsonrpc": "2.0", "method": method, "params": params})
            asyncio.run_coroutine_threadsafe(_safe_send(ws, msg), loop)

        def on_event(ev: dict[str, Any]) -> None:
            if ev.get("type") not in ("final",):
                send("agent.progress", {"run_id": run_id, "event": ev})

        def on_proc(proc: subprocess.Popen[str]) -> None:
            run["proc"] = proc

        def work() -> dict[str, Any]:
            try:
                if kind == "ask":
                    return ask(question, url=self.engine_url, project=p.get("project"),
                               model=p.get("model"), on_event=on_event, on_proc=on_proc,
                               snapshot=bool(p.get("snapshot")),
                               where=p.get("where") if isinstance(p.get("where"), dict)
                               else None, audience=p.get("audience"))
                if kind == "explain":
                    from .ask import explain

                    return explain(str(p["study"]), url=self.engine_url,
                                   audience=p.get("audience"), model=p.get("model"),
                                   on_event=on_event, on_proc=on_proc)
                if kind == "advise":
                    from .ask import advise

                    ctx_text = p.get("context") if isinstance(p.get("context"), str) else None
                    return advise(question, url=self.engine_url, context=ctx_text,
                                  where=p.get("where") if isinstance(p.get("where"), dict)
                                  else None,
                                  audience=p.get("audience"),
                                  model=p.get("model"), on_event=on_event, on_proc=on_proc)
                return research(question, url=self.engine_url, study=p.get("study"),
                                model=p.get("model"), on_event=on_event, on_proc=on_proc)
            except (EngineError, AskError) as exc:
                return {"type": "error", "message": str(exc)}

        async def runner() -> None:
            final = await asyncio.to_thread(work)
            if run["state"] == "cancelled":
                final = {"type": "error", "message": "cancelled"}
            else:
                run["state"] = "error" if final.get("type") != "final" or final.get("is_error") \
                    else "done"
            self.log(f"{run_id} {run['state']}")
            await _safe_send(ws, json.dumps({"jsonrpc": "2.0", "method": "agent.done",
                                             "params": {"run_id": run_id, "final": final}}))

        loop.create_task(runner())
        self.log(f"{run_id} {kind}: {question[:80]}")
        return {"run_id": run_id}

    async def start_sweep(self, ws: ServerConnection, p: dict[str, Any]) -> dict[str, Any]:
        from .client import EngineClient
        from .sweep import SweepError, sweep

        if not p.get("study") or not p.get("params"):
            raise ValueError("study and params are required")
        run_id = f"run-{next(self._ids)}"
        run: dict[str, Any] = {"run_id": run_id, "kind": "sweep", "question": p["study"],
                               "state": "running", "proc": None}
        self.runs[run_id] = run
        loop = asyncio.get_running_loop()

        def on_point(pt: dict[str, Any]) -> None:
            msg = json.dumps({"jsonrpc": "2.0", "method": "agent.progress",
                              "params": {"run_id": run_id,
                                         "event": {"type": "sweep_point", **pt}}})
            asyncio.run_coroutine_threadsafe(_safe_send(ws, msg), loop)

        def work() -> dict[str, Any]:
            try:
                with EngineClient(self.engine_url, client_name="agent") as c:
                    rep = sweep(c, p["study"], list(p["params"]), outputs=p.get("outputs"),
                                on_point=on_point,
                                on_start=lambda st: on_point({"type": "sweep_start", **st}))
                return {"type": "sweep", **rep}
            except (SweepError, EngineError) as exc:
                return {"type": "error", "message": str(exc)}

        async def runner() -> None:
            final = await asyncio.to_thread(work)
            run["state"] = "done" if final["type"] == "sweep" else "error"
            self.log(f"{run_id} sweep {run['state']}")
            await _safe_send(ws, json.dumps({"jsonrpc": "2.0", "method": "agent.done",
                                             "params": {"run_id": run_id, "final": final}}))

        loop.create_task(runner())
        return {"run_id": run_id}

    def cancel(self, run_id: str) -> dict[str, Any]:
        run = self.runs.get(run_id)
        if not run or run["state"] != "running" or run["proc"] is None:
            return {"cancelled": False}
        run["state"] = "cancelled"
        run["proc"].terminate()
        return {"cancelled": True}

    async def handle(self, ws: ServerConnection) -> None:
        async for raw in ws:
            try:
                msg = json.loads(raw)
                method, p, mid = msg.get("method"), msg.get("params") or {}, msg.get("id")
            except (json.JSONDecodeError, AttributeError):
                await ws.send(json.dumps({"jsonrpc": "2.0", "id": None,
                                          "error": {"code": -32700, "message": "parse error"}}))
                continue
            try:
                if method == "agent.hello":
                    # What code this service runs: `anvil --version` compares it with the
                    # install (trial2: a service left running across an update).
                    from . import __version__
                    from .version import agent_rev

                    result: Any = {"ok": True, "version": __version__, "agent_rev": agent_rev()}
                elif method == "agent.ask":
                    result = await self.start(ws, "ask", p)
                elif method == "agent.research":
                    result = await self.start(ws, "research", p)
                elif method == "agent.explain":
                    if not p.get("study"):
                        raise ValueError("agent.explain needs study")
                    result = await self.start(ws, "explain", {**p, "question": p["study"]})
                elif method == "agent.advise":
                    if not p.get("question") and p.get("need"):
                        p = {**p, "question": p["need"]}
                    result = await self.start(ws, "advise", p)
                elif method == "agent.sweep":
                    result = await self.start_sweep(ws, p)
                elif method == "agent.cancel":
                    result = self.cancel(str(p.get("run_id")))
                elif method == "agent.reject":
                    run = self.runs.get(str(p.get("run_id")))
                    if run is None:
                        raise ValueError(f"no run {p.get('run_id')!r}")
                    run.setdefault("rejected", []).append(str(p.get("id")))
                    self.log(f"{run['run_id']} proposal {p.get('id')} rejected")
                    result = {"ok": True}
                elif method == "agent.runs":
                    result = [{k: v for k, v in r.items() if k != "proc"}
                              for r in self.runs.values()]
                else:
                    raise LookupError(f"method not found: {method}")
                reply: dict[str, Any] = {"jsonrpc": "2.0", "id": mid, "result": result}
            except LookupError as exc:
                reply = {"jsonrpc": "2.0", "id": mid,
                         "error": {"code": -32601, "message": str(exc)}}
            except ValueError as exc:
                reply = {"jsonrpc": "2.0", "id": mid, "error": {
                    "code": -32602, "message": str(exc), "data": {"kind": "validation"}}}
            if mid is not None:
                await ws.send(json.dumps(reply))


async def _safe_send(ws: ServerConnection, msg: str) -> None:
    try:
        await ws.send(msg)
    except Exception:  # noqa: BLE001 - the UI closing its socket must not kill the run
        pass


def serve(host: str, port: int, *, engine_url: str | None, log: Callable[[str], None]) -> int:
    svc = Service(engine_url, log)

    async def main() -> None:
        async with ws_serve(svc.handle, host, port):
            log(f"anvil agent service on ws://{host}:{port}")
            await asyncio.Future()

    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
    return 0
