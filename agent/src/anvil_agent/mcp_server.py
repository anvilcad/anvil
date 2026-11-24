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
import os
import sys
from typing import Any

from . import __version__
from .client import EngineClient, EngineError
from .methods import BY_TOOL, METHODS, Method, json_schema
from .lint import with_lint
from .summarize import summarize

_FULL = {"geometry.tessellate", "study.field", "study.section"}


def tool_list() -> list[dict[str, Any]]:
    tools = []
    for m in METHODS:
        if not m.mcp:
            continue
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
    tools.append({
        "name": "mechanism_fetch",
        "description": "Research sessions only. Download a published combustion mechanism from "
                       "its URL (raw file: Cantera YAML, or Chemkin with thermo_url/"
                       "transport_url), store it in the engine with mechanisms.put, and return "
                       "its name, sha256 and species/reaction counts. Give the source "
                       "(paper or project), the citation, and the licence terms the source "
                       "states ('unknown' if it states none).",
        "inputSchema": {"type": "object", "required": ["name", "url", "source"],
                        "additionalProperties": False, "properties": {
            "name": {"type": "string"}, "url": {"type": "string"},
            "source": {"type": "string"}, "citation": {"type": "string"},
            "licence": {"type": "string"}, "thermo_url": {"type": "string"},
            "transport_url": {"type": "string"}}}})
    tools.append({
        "name": "study_run",
        "description": "Agent-layer tool, ONE call for the usual loop: study.put, then "
                       "study.validate, then (if valid and solve is true) study.solve. Returns "
                       "{stage: 'validate', validation} with every error when the study is not "
                       "valid (fix it and call study_run again), or {stage: 'solved', "
                       "validation, result} with the results and checks. Use study_put / "
                       "study_validate / study_solve separately only for unusual steps.",
        "inputSchema": {"type": "object",
                        "properties": {"study": {"type": "object"},
                                       "solve": {"type": "boolean", "default": True}},
                        "required": ["study"]}})
    tools.append({
        "name": "proposal_check",
        "description": "Agent-layer tool: try proposals on a scratch copy of the project before "
                       "offering them. Takes {proposals: [...]} in the final-answer format; "
                       "returns which pass (every call succeeds, every touched study validates, "
                       "no hard requirement newly fails) and the engine's errors for the rest. "
                       "Fix and re-check anything that fails: a failing proposal is dropped "
                       "from your answer.",
        "inputSchema": {"type": "object", "properties": {"proposals": {"type": "array"}},
                        "required": ["proposals"]}})
    tools.append({
        "name": "bom",
        "description": "Agent-layer tool: the project's bill of materials matched against the "
                       "user's workshop: per part, stock have/short/buy, which machines can make "
                       "each feature, and gaps; purchased parts vs parts on hand.",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False}})
    tools.append({
        "name": "view_snapshot",
        "description": "Agent-layer tool: the viewport image the user attached, with their "
                       "annotations drawn on it. Use it to see WHERE they pointed; use "
                       "annotations_list for the exact faces and refs, which are authoritative.",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False}})
    tools.append({
        "name": "study_sweep",
        "description": "Agent-layer tool (not an engine method): one-at-a-time sensitivity sweep. "
                       "Solves the baseline plus each listed parameter/constant at each value "
                       "(one engine sweep request where the engine has study.sweep, else "
                       "scratch copies) and returns per-output min/max and which input "
                       "dominates. Use it when an assumed value dominates a headline number, to "
                       "report a range instead of a point. Points marked 'not "
                       "convergence-checked' (inherited) must NOT be quoted as an answer until "
                       "study_sweep_check has re-run them with the checks; otherwise say they "
                       "are not convergence-checked.",
        "inputSchema": {"type": "object", "required": ["id", "params"], "properties": {
            "id": {"type": "string"},
            "params": {"type": "array", "items": {"type": "string"},
                       "description": "NAME=low:high[:n], e.g. 'h_flame=35:150' (unit of the "
                                      "current value) or 'T_flame=1700 K:2250 K:3'"},
            "outputs": {"type": "array", "items": {"type": "string"},
                        "description": "scalar names or max(FIELD); default all"}},
            "additionalProperties": False}})
    return tools


_STUDY_ARG = {"study.get", "study.result", "study.field", "study.validate", "study.solve",
              "study.delete", "study.patch"}


class Server:
    def __init__(self, url: str | None) -> None:
        # Studies this session may not see (comma list), e.g. a reference study
        # the agent is being measured against. Enforced here, not by prompt.
        self.hidden = {x for x in os.environ.get("ANVIL_MCP_HIDE_STUDIES", "").split(",") if x}
        self.progress: list[str] = []
        # Research sessions: materials.put only with a source URL fetched in this
        # session (ledger written by ask.py from claude's WebFetch calls).
        self.ledger = os.environ.get("ANVIL_MCP_FETCH_LEDGER") or None
        self.client = EngineClient(url, on_notify=self._notify, client_name="agent")
        # anvil-circuits tools are listed only when circuitsd answers now, so the model
        # never sees tools it cannot use (it then says it cannot act on circuits yet).
        from . import circuits

        self.circuits = circuits.available() and \
            os.environ.get("ANVIL_MCP_NO_CIRCUITS") != "1"
        self._cc: EngineClient | None = None
        from . import motion

        self.motion = motion.available() and os.environ.get("ANVIL_MCP_NO_MOTION") != "1"
        self._mc: EngineClient | None = None

    def _notify(self, method: str, params: dict[str, Any]) -> None:
        if method == "study.progress":
            self.progress.append(f"{params.get('fraction', '')} {params.get('message', '')}")

    def _study(self, sid: Any) -> dict[str, Any] | None:
        try:
            got = self.client.call("study.get", {"id": sid})
        except EngineError:
            return None
        return got.get("study", got) if isinstance(got, dict) else None

    def _circuit_tools(self) -> list[dict[str, Any]]:
        from .circuits import TOOLS

        return TOOLS

    def _study_run(self, args: dict[str, Any]) -> dict[str, Any]:
        """put -> validate -> solve through the ordinary handlers, so every guard and
        summary they apply still applies (turn reduction B: 3 round trips -> 1)."""
        st = args.get("study") or {}
        put = self.call_tool("study_put", {"study": st})
        if put.get("isError"):
            return put
        sid = st.get("id")
        val = self.call_tool("study_validate", {"id": sid})
        vtext = val["content"][0]["text"]
        try:
            vobj = json.loads(vtext)
        except json.JSONDecodeError:
            vobj = {"raw": vtext}
        invalid = val.get("isError") or (isinstance(vobj, dict) and (
            vobj.get("valid") is False or vobj.get("ok") is False or vobj.get("errors")))
        if invalid or args.get("solve", True) is False:
            return _text({"stage": "validate", "validation": vobj}, error=bool(invalid))
        res = self.call_tool("study_solve", {"id": sid})
        rtext = res["content"][0]["text"]
        try:
            robj = json.loads(rtext)
        except json.JSONDecodeError:
            robj = {"raw": rtext}
        return _text({"stage": "solved", "validation": vobj, "result": robj},
                     error=bool(res.get("isError")))

    def call_tool(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        if name == "study_run":
            return self._study_run(dict(arguments or {}))
        if name.startswith("motion_"):
            from . import motion

            if not self.motion:
                return _text({"error": {"kind": "not_supported", "message":
                                        "anvil-motion is not running"}}, error=True)
            try:
                if name != "motion_guide" and self._mc is None:
                    self._mc = motion.client()
                    self._mc.connect()
                    # One motiond session per connection, starting empty: load the
                    # assembly from this agent's own engine (or the eval's spec file).
                    motion.load_assembly(self._mc, self.client.url)
                return _text(motion.call_tool(self._mc, name, dict(arguments or {})))
            except EngineError as exc:
                return _text({"error": exc.to_json()}, error=True)
        if name.startswith("circuits_"):
            from . import circuits

            if not self.circuits:
                return _text({"error": {"kind": "not_supported", "message":
                                        "anvil-circuits is not running"}}, error=True)
            try:
                if self._cc is None:
                    self._cc = circuits.client()
                    self._cc.connect()
                    # circuitsd sessions start with no project (one session per
                    # connection): open the user's, resolved by the ask layer.
                    proj = os.environ.get("ANVIL_CIRCUITS_PROJECT")
                    if proj and name != "circuits_project_open":
                        self._cc.call("project.open", {"path": proj})
                return _text(circuits.call_tool(self._cc, name, dict(arguments or {})))
            except EngineError as exc:
                return _text({"error": exc.to_json()}, error=True)
        if name == "study_sweep":
            return self._sweep(arguments or {})
        if name == "view_snapshot":
            return self._snapshot()
        if name == "proposal_check":
            from .dryrun import check
            from .proposals import normalize

            props, perr = normalize(arguments.get("proposals") or [])
            kept, errs = check(props, self.client)
            return _text({"ok": [p.get("title") for p in kept if p.get("dry_run") == "ok"],
                          "not_run": [p.get("title") for p in kept
                                      if p.get("dry_run") == "not_run"],
                          "failed": perr + errs}, error=bool(perr or errs))
        if name == "bom":
            from .bom import match

            try:
                facts = self.client.call("geometry.bom")
                shop = self.client.call("workshop.get")
            except EngineError as exc:
                return _text({"error": exc.to_json()}, error=True)
            return _text(match(facts or {}, (shop or {}).get("profile")))
        if name == "mechanism_fetch":
            if self.ledger is None:
                return _text({"error": "mechanism_fetch is for research sessions"}, error=True)
            from .desktop import repo_root
            from .mechanisms import MechanismError, fetch_and_store

            try:
                return _text(fetch_and_store(self.client, repo_root(), **(arguments or {})))
            except (MechanismError, EngineError, TypeError) as exc:
                return _text({"error": str(exc)}, error=True)
        m: Method | None = BY_TOOL.get(name)
        if m is None or not m.mcp:
            return _text({"error": f"unknown tool {name}"}, error=True)
        args = dict(arguments or {})
        full = bool(args.pop("full", False))
        if m.name == "materials.put" and self.ledger is not None:
            refusal = self._unfetched_source(args)
            if refusal:
                return _text({"error": {"kind": "validation", "message": refusal}}, error=True)
        if m.name == "region.set":
            refusal = self._region_guard(args)
            if refusal:
                return _text({"error": {"kind": "locked", "message": refusal}}, error=True)
        if self.hidden and self._touches_hidden(m.name, args):
            return _text({"error": {"kind": "validation", "message":
                                    "that study id is not available in this session"}}, error=True)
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
        return _text(self._filter(m.name, out) if self.hidden else out)

    def _snapshot(self) -> dict[str, Any]:
        try:
            got = self.client.call("annotations.list")
        except EngineError as exc:
            return _text({"error": exc.to_json()}, error=True)
        snap = (got or {}).get("snapshot") if isinstance(got, dict) else None
        if not isinstance(snap, dict) or not snap.get("data_b64"):
            return _text({"snapshot": None, "note": "the user attached no viewport image"})
        n = len((got or {}).get("items") or [])
        return {"content": [
            {"type": "image", "data": snap["data_b64"], "mimeType": snap.get("mime", "image/png")},
            {"type": "text", "text": f"viewport {snap.get('width')}x{snap.get('height')}, "
                                     f"{n} annotation(s) drawn; refs in annotations_list"}],
            "isError": False}

    def _sweep(self, args: dict[str, Any]) -> dict[str, Any]:
        from .sweep import SweepError, sweep

        if self.hidden and args.get("id") in self.hidden:
            return _text({"error": {"kind": "validation", "message":
                                    "that study id is not available in this session"}}, error=True)
        try:
            rep = sweep(self.client, str(args.get("id")), list(args.get("params") or []),
                        outputs=args.get("outputs") or None)
        except (SweepError, EngineError) as exc:
            return _text({"error": str(exc)}, error=True)
        return _text({"summary": rep["summary"],
                      "points": [{k: p.get(k) for k in ("param", "value", "status",
                                                        "failed_checks", "outputs")}
                                 for p in rep["points"]]})

    def _unfetched_source(self, args: dict[str, Any]) -> str | None:
        from .sources import first_url, ledger_has

        rec = args.get("record") or {}
        url = first_url(str(rec.get("source", "")))
        if url is None:
            return ("research rows need the URL of the page you read the value on; "
                    "put the property in not_found if you have none")
        if not ledger_has(self.ledger, url):
            return (f"{url} was not fetched in this session. Open it with WebFetch and read "
                    "the value off the page first; a search snippet or memory is not a source")
        return None

    def _region_guard(self, args: dict[str, Any]) -> str | None:
        """An agent may NAME any face with a NEW region name (contract r57, section 42).

        Naming is metadata, recorded in history and undoable. Redefining an existing
        region or naming faces on a locked part is refused, so the agent falls back
        to a proposal.
        """
        name, part = args.get("name"), args.get("part")
        try:
            existing = {r.get("name") for r in
                        (self.client.call("region.list") or {}).get("regions") or []}
            locks = (self.client.call("locks.list") or {}).get("locks") or []
        except EngineError as exc:
            return f"cannot check the region against existing regions and locks: {exc}"
        if f"part:{part}" in {str(lk.get("target")) for lk in locks}:
            return f"part {part} is locked; propose the region instead"
        if name in existing:
            return (f"region {name!r} already exists; redefining it changes the user's model. "
                    "Use another name, or propose the change (calls proposal)")
        return None

    def _touches_hidden(self, method: str, args: dict[str, Any]) -> bool:
        if method in _STUDY_ARG and args.get("id") in self.hidden:
            return True
        if method == "study.put" and isinstance(args.get("study"), dict):
            return args["study"].get("id") in self.hidden
        return method == "ui.show_result" and args.get("study") in self.hidden

    def _filter(self, method: str, out: Any) -> Any:
        if method == "study.list" and isinstance(out, dict):
            return {**out, "studies": [x for x in out.get("studies", [])
                                       if x.get("id") not in self.hidden]}
        if method in ("project.get", "project.open", "project.new") and isinstance(out, dict):
            doc = dict(out.get("document") or {})
            doc["studies"] = [x for x in doc.get("studies", []) if x not in self.hidden]
            return {**out, "document": doc,
                    "stale_studies": [x for x in out.get("stale_studies", [])
                                      if x not in self.hidden]}
        return out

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
            from .motion import TOOLS as MOTION_TOOLS

            result = {"tools": tool_list() + (self._circuit_tools() if self.circuits else [])
                      + (MOTION_TOOLS if self.motion else [])}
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
