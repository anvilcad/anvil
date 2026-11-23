"""MCP server (stdio) exposing every engine method as a tool.

Hand-rolled rather than built on the `mcp` SDK: the stdio protocol needed here
is four methods (initialize, tools/list, tools/call, ping) of newline-delimited
JSON-RPC, while the SDK pulls in starlette, uvicorn and pydantic and renamed its
main API between 1.x and 2.x. A thin client should not carry that.

Tool names are the contract method with '.' replaced by '_' (study.validate ->
study_validate). Engine errors come back as isError results carrying the
JSON-RPC error data, because the agent needs the validation detail to fix the
study.
"""

from __future__ import annotations

import json
import sys
from typing import Any

from . import __version__
from .client import EngineClient, EngineError
from .methods import BY_TOOL, METHODS, Method, json_schema
from .lint import with_lint
from .summarize import summarize

_FULL = {"geometry.tessellate", "study.field"}


def tool_list() -> list[dict[str, Any]]:
    tools = []
    for m in METHODS:
        schema = json_schema(m)
        desc = f"anvil engine `{m.name}`: {m.help}."
        if m.name == "study.solve":
            desc += (" Blocks until the solve finishes and returns the results document"
                     " (status, scalars, fields, checks) plus the progress messages.")
        if m.name in _FULL:
            props = dict(schema.get("properties", {}))  # type: ignore[call-overload]
            props["full"] = {"type": "boolean",
                             "description": "return raw arrays/blob (large); default summary"}
            schema = {**schema, "properties": props}
            desc += " Returns a summary unless full=true."
        tools.append({"name": m.tool_name, "description": desc, "inputSchema": schema})
    return tools


class Server:
    def __init__(self, url: str | None) -> None:
        self.progress: list[str] = []
        self.client = EngineClient(url, on_notify=self._notify, client_name="agent")

    def _notify(self, method: str, params: dict[str, Any]) -> None:
        if method == "study.progress":
            self.progress.append(f"{params.get('fraction', '')} {params.get('message', '')}")

    def _study(self, sid: Any) -> dict[str, Any] | None:
        try:
            got = self.client.call("study.get", {"id": sid})
        except EngineError:
            return None
        return got.get("study", got) if isinstance(got, dict) else None

    def call_tool(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        m: Method | None = BY_TOOL.get(name)
        if m is None:
            return _text({"error": f"unknown tool {name}"}, error=True)
        args = dict(arguments or {})
        full = bool(args.pop("full", False))
        try:
            if m.name == "study.solve":
                self.progress = []
                result = self.client.solve(args["id"])
                out: Any = {"result": result, "progress": self.progress[-40:]}
            else:
                result = self.client.call(m.name, args)
                if m.name == "study.validate":
                    result = with_lint(result, self._study(args.get("id")))
                out = result if full else summarize(m.name, result)
        except EngineError as exc:
            if exc.kind == "transport":
                self.client.close()
            return _text({"error": exc.to_json()}, error=True)
        except KeyError as exc:
            return _text({"error": f"missing argument {exc}"}, error=True)
        return _text(out)

    def handle(self, msg: dict[str, Any]) -> dict[str, Any] | None:
        method = msg.get("method")
        mid = msg.get("id")
        params = msg.get("params") or {}
        if mid is None:
            return None  # notification (notifications/initialized, cancelled, ...)
        if method == "initialize":
            result: Any = {
                "protocolVersion": params.get("protocolVersion", "2025-06-18"),
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {"name": "anvil", "version": __version__},
                "instructions": "Tools drive the anvil engine (CONTRACT.md section 6).",
            }
        elif method == "tools/list":
            result = {"tools": tool_list()}
        elif method == "tools/call":
            result = self.call_tool(params.get("name", ""), params.get("arguments") or {})
        elif method == "ping":
            result = {}
        else:
            return {"jsonrpc": "2.0", "id": mid,
                    "error": {"code": -32601, "message": f"method not found: {method}"}}
        return {"jsonrpc": "2.0", "id": mid, "result": result}


def _text(obj: Any, *, error: bool = False) -> dict[str, Any]:
    return {"content": [{"type": "text", "text": json.dumps(obj, indent=1, ensure_ascii=False)}],
            "isError": error}


def serve_stdio(url: str | None) -> int:
    server = Server(url)
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except json.JSONDecodeError:
            reply: dict[str, Any] | None = {
                "jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "parse error"}}
        else:
            reply = server.handle(msg) if isinstance(msg, dict) else None
        if reply is not None:
            sys.stdout.write(json.dumps(reply) + "\n")
            sys.stdout.flush()
    server.client.close()
    return 0
