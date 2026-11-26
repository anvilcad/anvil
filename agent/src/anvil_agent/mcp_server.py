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
import subprocess
import sys
from pathlib import Path
from typing import Any

from . import __version__
from .client import EngineClient, EngineError
from .methods import BY_TOOL, METHODS, Method, json_schema
from .lint import with_lint
from .summarize import summarize

_FULL = {"geometry.tessellate", "study.field", "study.section"}


def _json_or(v: Any) -> Any:
    if isinstance(v, str) and v.strip()[:1] in ("{", "["):
        try:
            return json.loads(v)
        except json.JSONDecodeError:
            return v
    return v


SEAT_WORDS = {"hinge": "turns about one axis (a hinge)",
              "cylindrical": "turns about and slides along one axis",
              "slider": "slides along one axis", "ball": "swivels in every direction (a ball joint)",
              "fixed": "is held fast (no motion)"}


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
        "name": "document_fetch",
        "description": "Research sessions only. Read a PDF (a datasheet, a standard, a paper) "
                       "that WebFetch cannot: returns the text per page, each with a `cite` "
                       "URL ending #page=N. Cite rows from it as '<cite> (Table 2, X-Y)'. "
                       "Long documents: read page 1 first, then ask for the pages you need "
                       "(pages: '3-5,8'). A site that refuses (403, 429) is a block: find "
                       "the document elsewhere or put the property in not_found.",
        "inputSchema": {"type": "object", "required": ["url"], "additionalProperties": False,
                        "properties": {"url": {"type": "string"},
                                       "pages": {"type": "string"}}}})
    # trial2 (2026-11-26): asked to compare with the shipped eddy-disc example, Ask guessed study
    # ids in the user's project and answered "could not be found". Examples are read here,
    # without opening anything.
    tools.append({
        "name": "examples",
        "description": "Agent-layer tool: the worked examples anvil ships (eddy-disc, rocket, "
                       "torch, ...): name, one-line summary, and each study's id and question. "
                       "Use it when the user mentions an example, or to find a worked model of "
                       "the same physics. They are NOT in the user's project: read one with "
                       "example_study.",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False}})
    tools.append({
        "name": "example_study",
        "description": "Agent-layer tool: one shipped example's study document (read-only) and its "
                       "README, e.g. to compare the user's study with it. Nothing is opened or "
                       "changed; the user runs `anvil examples open NAME` to get a copy.",
        "inputSchema": {"type": "object", "required": ["example"], "additionalProperties": False,
                        "properties": {"example": {"type": "string"},
                                       "study": {"type": "string"}}}})
    tools.append({
        "name": "params_set",
        "description": "Agent-layer tool, ONE call for many parameters: {params: {name: value | "
                       "{value, label?, group?}}}. Each is param.set (and param.set_label when a "
                       "label is given) through the ordinary handlers, so locks still apply. "
                       "Use it instead of one param_set + param_set_label per parameter.",
        "inputSchema": {"type": "object", "properties": {"params": {"type": "object"}},
                        "required": ["params"]}})
    tools.append({
        "name": "features_add",
        "description": "Agent-layer tool, ONE call for several features of one part, in order: "
                       "{part, features: [feature objects]}. Stops at the first refusal and "
                       "says which feature and why. Use it instead of one feature_add each.",
        "inputSchema": {"type": "object", "properties": {"part": {"type": "string"},
                                                          "features": {"type": "array"}},
                        "required": ["part", "features"]}})
    tools.append({
        "name": "assembly_seat",
        "description": "Agent-layer tool: put a placed instance INTO a seat (a pin into a bore, "
                       "a shaft into a bearing). {instance, onto?: other instance}. anvil-motion "
                       "finds how it fits, best first, no pose needed; the pose is committed as "
                       "one undoable edit and the recognised seats come back in plain words "
                       "(tell the user what moves and how). Nothing moves if it fits nowhere. "
                       "Place the part first (assembly_instance_add; ground the first part).",
        "inputSchema": {"type": "object", "properties": {"instance": {"type": "string"},
                                                          "onto": {"type": "string"},
                                                          "pose": {"type": "object"}},
                        "required": ["instance"]}})
    tools.append({
        "name": "study_run",
        "description": "Agent-layer tool, ONE call for the usual loop: study.put, then "
                       "study.validate, then (if valid and solve is true) study.solve. Returns "
                       "{stage: 'validate', validation} with every error when the study is not "
                       "valid (fix it and call study_run again), or {stage: 'solved', "
                       "validation, result} with the results and checks. Use study_put / "
                       "study_validate / study_solve separately only for unusual steps. An "
                       "elasticity pde may carry a plasticity or a topology block (see "
                       "study_put).",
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
                        "description": "scalar names or max(FIELD); default all"},
            "grid": {"type": "boolean", "description": "every combination of 2+ params (a "
                     "joint range, combined extremes included) instead of one at a time"},
            "workers": {"type": "integer", "description": "points at once; default auto"}},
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
        self._motion_rev: Any = None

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

    def _params_set(self, args: dict[str, Any]) -> dict[str, Any]:
        done, errors = [], []
        for pname, spec in (_json_or(args.get("params")) or {}).items():
            val = spec.get("value") if isinstance(spec, dict) else spec
            r = self.call_tool("param_set", {"name": pname, "value": val})
            if r.get("isError"):
                errors.append({"param": pname, "error": r["content"][0]["text"][:300]})
                continue
            if isinstance(spec, dict) and spec.get("label"):
                lab = {"name": pname, "label": spec["label"],
                       **({"group": spec["group"]} if spec.get("group") else {})}
                lr = self.call_tool("param_set_label", lab)
                if lr.get("isError"):
                    errors.append({"param": pname, "label_error": lr["content"][0]["text"][:300]})
            done.append(pname)
        return _text({"set": done, "errors": errors}, error=bool(errors))

    def _features_add(self, args: dict[str, Any]) -> dict[str, Any]:
        added: list[Any] = []
        for i, feat in enumerate(_json_or(args.get("features")) or []):
            r = self.call_tool("feature_add", {"part": args.get("part"), "feature": _json_or(feat)})
            if r.get("isError"):
                return _text({"added": added, "failed_at": i,
                              "feature": feat, "error": r["content"][0]["text"][:600]},
                             error=True)
            try:
                added.append(json.loads(r["content"][0]["text"]).get("id"))
            except (json.JSONDecodeError, AttributeError):
                added.append(None)
        return _text({"added": added})

    def _motion_session(self) -> None:
        """One motiond session per connection, starting empty: load the assembly from this
        agent's own engine (or the eval's spec file), and RE-load it whenever the engine's
        assembly revision moved: seats.list serves what was loaded, and right after a seat
        was committed it returned [] (live test, 2026-11-25)."""
        from . import motion

        if self._mc is None:
            self._mc = motion.client()
            self._mc.connect()
            self._motion_rev = None
        rev = None
        if not os.environ.get("ANVIL_MOTION_SPEC"):
            try:
                rev = (self.client.call("assembly.get") or {}).get("revision")
            except EngineError:
                rev = None
        if self._motion_rev is None or rev != self._motion_rev:
            motion.load_assembly(self._mc, self.client.url)
            self._motion_rev = rev if rev is not None else "spec"

    def _rev_arg(self) -> dict[str, Any]:
        """motion compares revisions numerically: pass one only when it is a number."""
        return {"revision": self._motion_rev} if isinstance(self._motion_rev, int) else {}

    def _assembly_seat(self, args: dict[str, Any]) -> dict[str, Any]:
        """Seat a placed instance (exo-trial M1: Ask could not place parts).

        anvil-motion's seat.suggest finds every way the part fits in or on the others,
        best first, with no guessed pose; the best one (or the one onto the named part)
        is committed in the engine as one undoable edit. With a pose and an older motiond,
        place.preview snaps that pose instead. The result lists the seats in plain words."""
        inst, onto, pose = args.get("instance"), args.get("onto"), _json_or(args.get("pose"))
        if not self.motion:
            return _text({"error": "anvil-motion is not running: seats cannot be recognised"},
                         error=True)
        try:
            self._motion_session()
            assert self._mc is not None
            target, how = None, ""
            try:
                sg = self._mc.call("seat.suggest", {"instance": inst,
                                                    **({"onto": onto} if onto else {}),
                                                    **self._rev_arg()}) or {}
                options = sg.get("suggestions") or []
                if not options:
                    return _text({"seated": False, "moved": False,
                                  "plain": sg.get("why") or sg.get("reason") or
                                  f"{inst} fits in or on nothing here; nothing moved."})
                best = options[0]
                target, how = best.get("pose"), str(best.get("description") or "")
                alternatives = [o.get("description") for o in options[1:4]]
            except EngineError as exc:
                if exc.code != -32601 and "not found" not in str(exc).lower():
                    raise
                if not pose:
                    return _text({"error": "this anvil-motion has no seat.suggest; give a rough "
                                           "pose near the seat"}, error=True)
                pv = self._mc.call("place.preview", {"instance": inst, "pose": pose,
                                                     **self._rev_arg()}) or {}
                target, alternatives = pv.get("snapped_pose"), []
                if not target:
                    return _text({"seated": False, "moved": False,
                                  "plain": f"No seat recognised for {inst} near that pose; "
                                           "nothing moved."})
            self.client.call("assembly.instance_set_pose", {"id": inst, "pose": target})
            self._motion_session()          # the revision moved: re-read before listing
            seats = [st for st in (self._mc.call("seats.list") or [])
                     # by the record's fields, never by parsing the id (contract r78)
                     if inst in (st.get("a"), st.get("b"), st.get("moving"), st.get("other"))]
        except EngineError as exc:
            return _text({"error": exc.to_json()}, error=True)
        words = [str(st.get("description")) for st in seats if st.get("description")] or \
            [f"{inst} {SEAT_WORDS.get(str(st.get('kind')), st.get('kind'))}" for st in seats]
        return _text({"seated": bool(seats), "moved": True, "pose": target,
                      "how": how, "seats": seats, "alternatives": alternatives,
                      "plain": "; ".join(words) or how or "moved, but no seat recognised"})

    def call_tool(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        if name == "params_set":
            return self._params_set(dict(arguments or {}))
        if name == "features_add":
            return self._features_add(dict(arguments or {}))
        if name == "assembly_seat":
            return self._assembly_seat(dict(arguments or {}))
        if name == "study_run":
            return self._study_run(dict(arguments or {}))
        if name.startswith("motion_"):
            from . import motion

            if not self.motion:
                return _text({"error": {"kind": "not_supported", "message":
                                        "anvil-motion is not running"}}, error=True)
            try:
                if name != "motion_guide":
                    self._motion_session()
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
        if name in ("examples", "example_study"):
            from .examples import ExampleError, example_study, list_examples

            a = arguments or {}
            try:
                return _text(list_examples() if name == "examples"
                             else example_study(str(a.get("example", "")), a.get("study")))
            except ExampleError as exc:
                return _text({"error": str(exc)}, error=True)
        if name == "document_fetch":
            if self.ledger is None:
                return _text({"error": "document_fetch is for research sessions"}, error=True)
            from .documents import DocumentError, read
            from .sources import norm

            a = arguments or {}
            try:
                res = read(str(a.get("url", "")), pages=a.get("pages"),
                           scratch=Path(self.ledger).parent / "documents")
            except (DocumentError, ValueError, subprocess.TimeoutExpired) as exc:
                return _text({"error": str(exc)}, error=True)
            # Read means fetched: rows may cite it (sources.ledger_has).
            with open(self.ledger, "a") as fh:
                fh.write(norm(res["url"]) + "\n")
            return _text(res)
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
        # Typed args arrive mistyped too: a model sent grounded as the string "false",
        # which the engine read as true (exo-trial M17). Coerce by the declared kind.
        for arg in m.args:
            v = args.get(arg.name)
            if arg.kind == "bool" and isinstance(v, str) and v.strip().lower() in (
                    "true", "false", "yes", "no", "1", "0"):
                args[arg.name] = v.strip().lower() in ("true", "yes", "1")
            elif arg.kind == "int" and isinstance(v, str) and v.strip().lstrip("-").isdigit():
                args[arg.name] = int(v)
            elif arg.kind == "json":
                args[arg.name] = _json_or(v)
        if m.open_params:
            # A model sometimes sends a nested object as a JSON string ({"a": "{\"part\": ...}"});
            # the engine then fails with a Python error (exo-trial, geometry.measure x2).
            args = {k: _json_or(v) for k, v in args.items()}
        if m.name == "materials.put" and self.ledger is not None:
            refusal = self._unfetched_source(args) or self._research_check(args)
            if refusal:
                return _text({"error": {"kind": "validation", "message": refusal}}, error=True)
        if m.name == "materials.set_class":
            # The class decides BOM routing (printer vs machining); only research, which
            # read the document, may set it, from the document's own words (manager,
            # 2026-11-26). anvil-f8 confirms or corrects it on review.
            refusal = ("materials.set_class is for research sessions" if self.ledger is None
                       else self._unfetched_source(args | {"record": {"source": args.get("source")}}))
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
                out: Any = {"result": _with_solver(result), "progress": self.progress[-40:]}
            else:
                if m.name == "study.result":
                    from .client import result_now

                    # marked when a newer run is solving or queued (trial2); no wait here: a new
                    # tool argument changes Ask's tools, which the v10 eval measures
                    result = _with_solver(result_now(self.client, args["id"]))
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
        from .sweep import SweepError, grid_sweep, sweep

        if self.hidden and args.get("id") in self.hidden:
            return _text({"error": {"kind": "validation", "message":
                                    "that study id is not available in this session"}}, error=True)
        try:
            if args.get("grid"):
                rep = grid_sweep(self.client, str(args.get("id")),
                                 list(args.get("params") or []),
                                 outputs=args.get("outputs") or None,
                                 workers=args.get("workers"))
            else:
                rep = sweep(self.client, str(args.get("id")), list(args.get("params") or []),
                            outputs=args.get("outputs") or None, workers=args.get("workers"))
        except (SweepError, EngineError) as exc:
            return _text({"error": str(exc)}, error=True)
        # The convergence state and its note MUST reach the model (contract 56 rule 5): an
        # earlier version dropped them here, so an inherited point looked like a checked one.
        keep = ("k", "param", "value", "values", "status", "failed_checks", "outputs",
                "convergence", "note", "error")
        out: dict[str, Any] = {
            "summary": rep["summary"], "sweep_id": rep.get("sweep_id"),
            "convergence": rep.get("convergence"),
            "points": [{k: p[k] for k in keep if k in p} for p in rep["points"]]}
        failed = [p for p in rep["points"] if p.get("status") not in ("ok", "failed_checks")]
        if rep["points"] and len(failed) == len(rep["points"]):
            # exo-trial batch 9: Ask said only "the sweep failed". The engine's own reason
            # per point is what the user needs, so it is put in front.
            out["all_failed"] = True
            out["reasons"] = sorted({str(p.get("error") or "no reason given") for p in failed})
            out["say"] = (f"All {len(failed)} sweep points failed. Tell the user why, in the "
                          "engine's words: " + "; ".join(out["reasons"][:3]))
        return _text(out)

    def _unfetched_source(self, args: dict[str, Any]) -> str | None:
        from .sources import first_url, ledger_has

        rec = args.get("record") or {}
        url = first_url(str(rec.get("source", "")))
        if url is None:
            return ("research rows need the URL of the page you read the value on; "
                    "put the property in not_found if you have none")
        if not ledger_has(self.ledger, url):
            return (f"{url} was not fetched in this session. Open it with WebFetch and read "
                    "the value off the page first (a PDF: document_fetch); a search snippet or "
                    "memory is not a source")
        return None

    def _research_check(self, args: dict[str, Any]) -> str | None:
        from .research_checks import check

        rec = args.get("record") or {}
        try:
            got = self.client.call("materials.get", {"id": rec.get("material_id"),
                                                     "all_rows": True}) or {}
        except EngineError:
            got = {}  # a new material: nothing to be consistent with yet
        rows = [{**e, "property": prop}
                for prop, v in (got.get("properties") or {}).items()
                for e in (v if isinstance(v, list) else [v]) if isinstance(e, dict)]
        return check(rec, rows)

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


def _with_solver(result: Any) -> Any:
    """Each equation's convergence in words (engine 05d8d9a's fields), so Ask can say whether a
    solve was checked: "solver": ["stress: ... final residual 1.0e-10 (accepted below 1.0e-07 ...)"]."""
    if isinstance(result, dict):
        from .solver_view import lines

        got = lines(result)
        if got:
            return {**result, "solver": got}
    return result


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
