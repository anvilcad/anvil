"""`anvil ask` and `anvil research`: claude -p sessions driving the engine through MCP.

claude runs keyless (the logged-in CLI, no API key), with:
- the anvil MCP server as its only MCP server (--strict-mcp-config),
- no built-in tools for ask (--tools ""): no shell, no file writes, so it cannot
  hand-edit a result; research additionally gets WebSearch and WebFetch,
- no user/project settings or CLAUDE.md (--setting-sources "", neutral cwd), so
  the house rules of whoever runs it do not leak into the engine's author.

Its stream-json output is turned into progress events:
  {"type": "text"|"tool_call"|"tool_result"|"final"|"error", ...}
which the CLI prints and the agent service forwards to the UI.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable
from importlib import resources
from pathlib import Path
from typing import Any

from .client import EngineClient, EngineError, engine_url

Event = dict[str, Any]
DEFAULT_MODEL = "claude-opus-5-5"
OnEvent = Callable[[Event], None]


class AskError(Exception):
    pass


def contract_text() -> str:
    explicit = os.environ.get("ANVIL_CONTRACT")
    if explicit:
        text = Path(explicit).read_text()
    else:
        for parent in Path(__file__).resolve().parents:
            cand = parent / "docs" / "CONTRACT.md"
            if cand.is_file():
                text = cand.read_text()
                break
        else:
            raise AskError("cannot find docs/CONTRACT.md; set ANVIL_CONTRACT")
    # CR-ba-8 (r73): agents get the contract minus the change log and the sections their
    # owners marked not-agent. "full" keeps everything (measurement, debugging).
    return text if os.environ.get("ANVIL_CONTRACT_MODE") == "full" else trim_contract(text)


def annotated_contract(url: str | None) -> str:
    """The agents' copy, with a warning under every section not available here
    (contract_status: not shipped, partly shipped, or newer than a connected service)."""
    from .contract_status import annotate, reported_revisions

    hellos: dict[str, Any] = {}
    try:
        with EngineClient(url, client_name=None, timeout=5) as c:
            hellos["engine_hello"] = c.call("engine.hello", {"client": "agent"})
    except EngineError:
        pass
    from . import circuits as CI
    from . import motion as MO

    for key, mod, method in (("motion_hello", MO, "motion.hello"),
                             ("circuits_hello", CI, "circuits.hello")):
        if mod.available():
            try:
                with mod.client() as c:
                    hellos[key] = c.call(method)
            except EngineError:
                pass
    return annotate(contract_text(), reported_revisions(**hellos))


NOT_AGENT = "<!-- audience: not-agent -->"


def trim_contract(text: str) -> str:
    """The agents' copy (contract preamble, CR-ba-8): drop the change log and every section
    whose first line under the heading is the not-agent marker; list each by heading so the
    model knows it exists. Default include: an unmarked section always stays."""
    parts = re.split(r"(?m)^(?=## )", text)
    kept, index = [], []
    for part in parts:
        lines = part.splitlines()
        head = lines[0] if lines else ""
        marked = len(lines) > 1 and lines[1].strip() == NOT_AGENT
        if head.startswith("## Change log") or (head.startswith("## ") and marked):
            index.append(f"- {head.removeprefix('## ')}")
            continue
        kept.append(part)
    return "".join(kept).rstrip() + ("\n\n## Not included here (history and other components' "
                                    "internals)\n" + "\n".join(index) + "\n" if index else "")


def prompt(name: str) -> str:
    return resources.files("anvil_agent").joinpath("prompts", name).read_text()


def mcp_config(url: str | None, hide_studies: list[str] | None = None,
               fetch_ledger: str | None = None, extra_env: dict[str, str] | None = None) -> str:
    env = {"ANVIL_ENGINE_URL": engine_url(url), **(extra_env or {})}
    if fetch_ledger:
        env["ANVIL_MCP_FETCH_LEDGER"] = fetch_ledger
    if hide_studies:
        env["ANVIL_MCP_HIDE_STUDIES"] = ",".join(hide_studies)
    return json.dumps({"mcpServers": {"anvil": {
        "type": "stdio",
        "command": sys.executable,
        "args": ["-m", "anvil_agent", "mcp"],
        "env": env,
    }}})


def _short(obj: Any, n: int = 300) -> str:
    s = obj if isinstance(obj, str) else json.dumps(obj, ensure_ascii=False)
    return s if len(s) <= n else s[: n - 3] + "..."


# Measured typical durations (s) for the "waiting" heartbeat when no total is knowable:
# median and 90th percentile of the v8b eval (2026-11-24, 31 cases, eval-v8b report).
TYPICAL = {"ask": {"median_s": 38, "p90_s": 221, "source": "v8b eval, 29 ask cases"},
           "advise": {"median_s": 84, "p90_s": 106, "source": "v8b eval, 2 advise cases"}}
HEARTBEAT_S = 5.0
# trial2 (2026-11-26): a heartbeat quoted "typical answer 38 s" during an FEA ask that took
# 13+ minutes. The median is over all eval questions, most of them without a mesh, so it
# says nothing about a solve. While one of these runs, no typical figure is sent; the note
# says what the time depends on. (Scaling by the engine's element estimate needs a measured
# seconds-per-element per solve type first: HANDOFF, v10 list.)
SOLVE_TOOLS = {"study_solve", "study_run", "study_sweep", "mesh_convergence", "motion_run"}
SOLVE_NOTE = {"note": "a solve's time depends on its mesh and time steps; no typical figure"}


def run_claude(user_prompt: str, system_prompt: str, *, url: str | None, tools: str,
               model: str | None, max_turns: int, on_event: OnEvent,
               transcript: str | None = None,
               on_proc: Callable[[subprocess.Popen[str]], None] | None = None,
               hide_studies: list[str] | None = None,
               require_fetched_sources: bool = False,
               mcp_env: dict[str, str] | None = None,
               typical: dict[str, Any] | None = None) -> Event:
    claude = shutil.which("claude")
    if claude is None:
        raise AskError("claude CLI not found on PATH")
    allowed = ["mcp__anvil"] + [t for t in tools.split(",") if t]
    cmd = [claude, "-p", user_prompt,
           "--output-format", "stream-json", "--verbose",
           # A file, not an argument: Linux caps one argv string at 128 KiB (MAX_ARG_STRLEN),
           # and prompt + CONTRACT.md passed it on 2026-11-24 (137.7 KB): every ask failed
           # with "Argument list too long" before claude started.
           "--system-prompt-file", "__SYSFILE__",
           "--mcp-config", "__MCP__", "--strict-mcp-config",
           "--tools", tools,
           "--allowedTools", *allowed,
           "--setting-sources", "",
           "--no-session-persistence",
           "--max-turns", str(max_turns)]
    # Pinned rather than left to claude's own default, so runs are comparable and
    # the model is a choice (contract section 23.5). Every report records the
    # model the init event actually names.
    cmd += ["--model", model or os.environ.get("ANVIL_CLAUDE_MODEL") or DEFAULT_MODEL]
    final: Event = {"type": "error", "message": "claude produced no result"}
    # Never silent for more than HEARTBEAT_S (Bogdan, 2026-11-24: progress "everywhere where
    # there is a wait"): a "waiting" event names the current step, the elapsed time and the
    # measured typical duration, since an agent run has no knowable total.
    import threading

    lock = threading.Lock()
    clock: dict[str, Any] = {"t0": time.monotonic(), "last": time.monotonic(),
                             "label": "Starting claude",
                             "beat": 0.0}
    deliver = on_event

    def _timed(ev: Event) -> None:
        with lock:
            clock["last"] = time.monotonic()
            if ev["type"] == "tool_call":
                clock["label"] = ev.get("label") or ev.get("tool") or "Working"
                clock["solving"] = str(ev.get("tool") or "") in SOLVE_TOOLS
            elif ev["type"] in ("tool_result", "text", "init"):
                clock["label"] = "Thinking"
                clock["solving"] = False
            deliver(ev)

    on_event = _timed  # every event below goes through the lock and resets the clock
    stop = threading.Event()

    def heartbeat() -> None:
        while not stop.wait(1.0):
            now = time.monotonic()
            with lock:
                if now - clock["last"] < HEARTBEAT_S or now - clock["beat"] < HEARTBEAT_S:
                    continue
                clock["beat"] = now
                deliver({"type": "waiting", "label": clock["label"],
                         "step_s": round(now - clock["last"]),
                         "elapsed_s": round(now - clock["t0"]),
                         "typical": SOLVE_NOTE if clock.get("solving")
                         else (typical or TYPICAL["ask"])})
    tlog = open(transcript, "w") if transcript else None  # noqa: SIM115
    # A neutral cwd: no project CLAUDE.md, nothing to read or write by accident.
    with tempfile.TemporaryDirectory(prefix="anvil-ask-") as cwd:
        ledger = str(Path(cwd) / ".fetched") if require_fetched_sources else None
        if ledger:
            Path(ledger).write_text("")
        cmd[cmd.index("__MCP__")] = mcp_config(url, hide_studies, ledger, mcp_env)
        sysfile = Path(cwd) / ".system-prompt.md"
        sysfile.write_text(system_prompt)
        cmd[cmd.index("__SYSFILE__")] = str(sysfile)
        proc = subprocess.Popen(cmd, cwd=cwd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, text=True, bufsize=1)
        assert proc.stdout is not None
        if on_proc:
            on_proc(proc)
        beat = threading.Thread(target=heartbeat, daemon=True)
        beat.start()
        names: dict[str, str] = {}
        for line in proc.stdout:
            if tlog:
                tlog.write(line)
                tlog.flush()
            try:
                ev = json.loads(line)
            except json.JSONDecodeError:
                continue
            et = ev.get("type")
            if et == "system" and ev.get("subtype") == "init":
                servers = ev.get("mcp_servers") or []
                bad = [s for s in servers if s.get("status") != "connected"]
                on_event({"type": "init", "model": ev.get("model"),
                          "mcp_servers": servers})
                if bad:
                    on_event({"type": "error", "message": f"MCP server not connected: {bad}"})
            elif et == "assistant":
                for block in (ev.get("message") or {}).get("content") or []:
                    if block.get("type") == "text" and block.get("text", "").strip():
                        on_event({"type": "text", "text": block["text"]})
                    elif block.get("type") == "tool_use":
                        names[block.get("id", "")] = block.get("name", "")
                        fetch_url = (block.get("input") or {}).get("url")
                        if ledger and block.get("name") == "WebFetch" and fetch_url:
                            from .sources import norm

                            with open(ledger, "a") as fh:
                                fh.write(norm(str(fetch_url)) + "\n")
                        from .labels import label

                        tname = block.get("name", "").removeprefix("mcp__anvil__")
                        on_event({"type": "tool_call", "id": block.get("id", ""),
                                  "tool": tname, "input": block.get("input"),
                                  "label": label(tname, block.get("input"))})
            elif et == "user":
                content = (ev.get("message") or {}).get("content")
                for block in content if isinstance(content, list) else []:
                    if block.get("type") != "tool_result":
                        continue
                    body = block.get("content")
                    if isinstance(body, list):
                        body = "".join(b.get("text", "") for b in body if isinstance(b, dict))
                    on_event({"type": "tool_result", "id": block.get("tool_use_id", ""),
                              "tool": names.get(block.get("tool_use_id", ""), "")
                              .removeprefix("mcp__anvil__"),
                              "is_error": bool(block.get("is_error")),
                              "output": body})
            elif et == "result":
                final = {"type": "final", "text": ev.get("result", ""),
                         "is_error": bool(ev.get("is_error")), "subtype": ev.get("subtype"),
                         "num_turns": ev.get("num_turns"),
                         "duration_ms": ev.get("duration_ms"),
                         "cost_usd": ev.get("total_cost_usd")}
        stop.set()
        beat.join(timeout=2)
        proc.wait()
        err = proc.stderr.read() if proc.stderr else ""
    if tlog:
        tlog.close()
    if proc.returncode != 0 and final.get("type") != "final":
        final = {"type": "error", "message": f"claude exited {proc.returncode}: {err[-2000:]}"}
    on_event(final)
    return final


def _console(json_out: bool, log: Callable[[str], None]) -> OnEvent:
    def on_event(ev: Event) -> None:
        if json_out:
            print(json.dumps(ev, ensure_ascii=False), flush=True)
            return
        t = ev["type"]
        if t == "init":
            names = [f"{s.get('name')}:{s.get('status')}" for s in ev.get("mcp_servers", [])]
            log(f"· claude {ev.get('model')} · mcp {', '.join(names)}")
        elif t == "text":
            log(f"· {ev['text'].strip()}")
        elif t == "tool_call":
            log(f"→ {ev['tool']} {_short(ev.get('input'), 200)}")
        elif t == "tool_result":
            mark = "✗" if ev["is_error"] else "←"
            log(f"  {mark} {_short(ev.get('output') or '', 300)}")
        elif t == "waiting":
            ty = ev.get("typical") or {}
            ref = (f"typical answer {ty['median_s']} s, 90% within {ty.get('p90_s')} s"
                   if "median_s" in ty else ty.get("note", "no typical figure"))
            log(f"  … {ev.get('label')}: {ev.get('step_s')} s in this step, "
                f"{ev.get('elapsed_s')} s in all ({ref})")
        elif t == "error":
            log(f"! {ev['message']}")
        elif t == "source_audit":
            for r in ev["rows"]:
                mark = "ok  " if r["fetched"] else "UNVERIFIED"
                log(f"source {mark} {r['material_id']}#{r['property']}: {r['source_url']}")
            for u in ev.get("text_unopened") or []:
                log(f"cited in the answer but never opened this session: {u}")
    return on_event


def _optional(c: EngineClient, method: str, params: dict[str, Any] | None = None) -> Any:
    """A call an older engine may not have yet: None instead of an error."""
    try:
        return c.call(method, params) if params is not None else c.call(method)
    except EngineError as exc:
        if exc.code == -32601 or "not found" in str(exc).lower():
            return None
        raise


def _preflight(url: str | None, project: str | None) -> dict[str, Any]:
    """Open the project if asked; return what the user put around the question."""
    with EngineClient(url, client_name="agent") as c:
        if project:
            # Absolute against the user's cwd, always: the engine's cwd is elsewhere.
            c.call("project.open", {"path": str(Path(project).expanduser().resolve())})
        doc = (c.call("project.get") or {}).get("document") or {}
        ann = _optional(c, "annotations.list") or {}
        reqs = _optional(c, "requirements.list")
        locks = _optional(c, "locks.list")
        shop = _optional(c, "workshop.get")
    if isinstance(reqs, dict):
        reqs = reqs.get("requirements") or []
    if isinstance(locks, dict):
        locks = locks.get("locks") or []
    return {"annotations": ann.get("items") or [], "has_snapshot": bool(ann.get("snapshot")),
            "requirements": reqs or doc.get("requirements") or [],
            "locks": locks or doc.get("locks") or [],
            "workshop": (shop or {}).get("profile") if isinstance(shop, dict) else None}


def circuits_project(url: str | None, where: Any) -> str | None:
    """The user's anvil-circuits project for this ask (circuitsd sessions start empty).

    where.link (contract 41) names the link; otherwise the project's only
    anvil-circuits link. Its source.file is relative to the anvil project file
    (contract 40); the KiCad project is the .kicad_pro beside it.
    """
    from pathlib import Path

    try:
        with EngineClient(url, client_name="agent") as c:
            got = c.call("project.get") or {}
    except EngineError:
        return None
    doc, ppath = got.get("document") or {}, got.get("path")
    links = [lk for lk in doc.get("links") or [] if lk.get("service") == "anvil-circuits"]
    want = where.get("link") if isinstance(where, dict) else None
    pick = [lk for lk in links if lk.get("id") == want] if want else links
    if len(pick) != 1 or not ppath:
        return None
    src = (pick[0].get("source") or {}).get("file")
    if not src:
        return None
    f = (Path(ppath).parent / src).resolve()
    for cand in ([f] if f.suffix == ".kicad_pro" else []) + [f.with_suffix(".kicad_pro")] + \
            sorted(f.parent.glob("*.kicad_pro")):
        if cand.exists():
            return str(cand)
    return None


def _link_status(url: str | None, where: Any) -> str | None:
    if not isinstance(where, dict) or not where.get("link"):
        return None
    try:
        with EngineClient(url, client_name="agent") as c:
            got = _optional(c, "link.get", {"id": where["link"]})
    except EngineError:
        return None
    link = (got or {}).get("link") if isinstance(got, dict) else None
    return str(link.get("status")) if isinstance(link, dict) and link.get("status") else None


def where_text(uc: Any, link_status: str | None = None) -> str:
    """Where the user is (contract 41 `where`) as an up-front note; "" when absent.

    A stale or broken link comes first, and a selection here overrides ui.state.
    """
    if not isinstance(uc, dict) or not uc:
        return ""
    ws = uc.get("workspace") or "model"
    parts = [f"The user is in the {ws.capitalize()} workspace"]
    if uc.get("stage"):
        parts[0] += f", {uc['stage']} stage"
    sel = [f"{x.get('label') or x.get('id')} ({x.get('service', 'engine')} {x.get('kind', '')})"
           for x in uc.get("selection") or [] if isinstance(x, dict)]
    if sel:
        parts.append("with " + ", ".join(sel) + " selected (this is what they saw when asking; "
                     "it overrides ui_state)")
    if uc.get("link"):
        parts.append(f"working on link {uc['link']} (check link_get for its status; never update "
                     "it yourself, propose link.update)")
    out = " ".join(parts) + "."
    if uc.get("link") and link_status in ("stale", "broken"):
        out = (f"Link {uc['link']} is {link_status}: say so in the first line of your answer; "
               "answer on the current state with that caveat.\n" + out)
    if ws == "electronics":
        out += (" Electronics questions go to the anvil-circuits tools; if none are available in "
                "this session, say you cannot act on the circuit yet rather than guessing.")
    return out


def _context(ctx: dict[str, Any], snapshot: bool) -> str:
    """What the user drew, required and locked, stated up front (room-studio style).

    The model should not have to discover by tool call that the user pointed
    at something.
    """
    lines = []
    for a in ctx["annotations"]:
        faces = ", ".join(f"{f.get('part')} {f.get('ref')}" for f in a.get("faces") or [])
        lines.append(f"- {a.get('kind')} on {faces or 'no face'}"
                     + (f': "{a.get("note")}"' if a.get("note") else ""))
    out = []
    if lines:
        out.append("The user drew on the model (annotations_list has the exact refs; the "
                   "faces named here are what they mean by 'this' or 'here'):\n" + "\n".join(lines))
    if snapshot and ctx["has_snapshot"]:
        out.append("They attached a viewport image with the drawing: look at it with "
                   "view_snapshot before acting.")
    if ctx["requirements"]:
        out.append("Project requirements (hard ones must hold after any change you propose):\n"
                   + "\n".join(f"- {r.get('id')} [{'hard' if r.get('hard') else 'soft'}, "
                                f"{r.get('kind')}]: {r.get('text')}"
                                + (f" ({r.get('expr')})" if r.get("expr") else "")
                                for r in ctx["requirements"]))
    shop = ctx.get("workshop")
    if shop:
        ms = "; ".join(f"{m.get('id')} ({m.get('kind')}, envelope {'x'.join(m.get('envelope') or [])}"
                       + (f", {m.get('params')}" if m.get("params") else "") + ")"
                       for m in shop.get("machines") or [])
        st = "; ".join(f"{x.get('qty')} x {x.get('material_id')} {x.get('form')} {x.get('size')}"
                       for x in shop.get("stock") or [])
        sf = "; ".join(str(x.get("text") or x.get("rule")) for x in shop.get("safety") or [])
        out.append("The user's workshop (contract section 37): design for it.\n"
                   f"- machines: {ms or 'none listed'}\n- stock on hand: {st or 'none listed'}\n"
                   f"- budget: {shop.get('budget', 'not stated')}\n"
                   f"- safety rules (never propose a process that breaks one): {sf or 'none'}")
    if ctx["locks"]:
        out.append("Locked by the user (never change these, not even in a proposal): "
                   + ", ".join(str(lk.get("target")) for lk in ctx["locks"]))
    return "\n\n".join(out)


AUDIENCE = {
    "plain": ("Audience: PLAIN (contract 43). The user is not an engineer. Start with the PLAIN "
              "line in everyday words; when they ask how to make it, give the make list in shop "
              "language. Keep parameter names, region ids, expressions and method names out of "
              "the prose: they go in the lines after PLAIN, which the app folds under details. "
              "Numbers and checks are exactly as for an engineer; only the wording changes."),
    "engineer": "Audience: ENGINEER (contract 43). Still start with the PLAIN line.",
}


def audience_text(audience: str | None) -> str:
    return AUDIENCE.get(str(audience or "engineer"), AUDIENCE["engineer"])


def ask(question: str, *, url: str | None = None, project: str | None = None,
        model: str | None = None, max_turns: int = 60, transcript: str | None = None,
        on_event: OnEvent, on_proc: Callable[[Any], None] | None = None,
        hide_studies: list[str] | None = None, snapshot: bool = False,
        where: dict[str, Any] | None = None, audience: str | None = None) -> Event:
    ctx = _preflight(url, project)
    ctx["url"] = url
    from .context_summary import build as project_summary

    try:
        with EngineClient(url, client_name="agent") as c:
            summary = project_summary(c, question, set(hide_studies or []))
    except EngineError:
        summary = ""
    extra = "\n\n".join(x for x in (audience_text(audience),
                                     where_text(where, _link_status(url, where)),
                                     summary, _context(ctx, snapshot)) if x)
    if extra:
        question = f"{question}\n\n---\n{extra}"
    system = prompt("ask.md").replace("{contract}", annotated_contract(url))
    from . import circuits as CI

    cproj = circuits_project(url, where) if CI.available() else None
    if cproj:
        question += (f"\n\nThe user's circuit project ({cproj}) is open in your anvil-circuits "
                     "session; the circuits_* tools work on it.")

    put: dict[str, dict[str, Any]] = {}
    naming: dict[str, dict[str, Any]] = {}
    named: list[dict[str, Any]] = []

    solving: dict[str, str] = {}
    last_solved: list[str] = []

    def tee(ev: Event) -> None:
        # C (turn reduction): remember the last successful solve that is not a what-if,
        # so the app shows it once at the end instead of the agent spending a turn on it.
        if ev["type"] == "tool_call" and ev.get("tool") in ("study_solve", "study_run"):
            inp = ev.get("input") or {}
            sid = inp.get("id") or (inp.get("study") or {}).get("id")
            if sid and not inp.get("overrides") and inp.get("solve", True) is not False:
                solving[str(ev.get("id"))] = str(sid)
        if ev["type"] == "tool_result" and str(ev.get("id")) in solving:
            sid = solving.pop(str(ev.get("id")))
            out = str(ev.get("output") or "")
            if not ev.get("is_error") and ('"status": "ok"' in out
                                            or '"status": "failed_checks"' in out):
                last_solved.append(sid)
        # Regions the agent named itself (contract 42) are listed in the answer, in code.
        if ev["type"] == "tool_call" and ev.get("tool") == "region_set":
            naming[str(ev.get("id"))] = dict(ev.get("input") or {})
        if ev["type"] == "tool_result" and ev.get("tool") == "region_set" \
                and not ev.get("is_error") and str(ev.get("id")) in naming:
            a = naming.pop(str(ev.get("id")))
            named.append({"name": a.get("name"), "part": a.get("part"),
                          "select": a.get("select")})
        if ev["type"] == "tool_call" and ev.get("tool") == "study_put":
            st = (ev.get("input") or {}).get("study")
            if isinstance(st, dict) and st.get("id"):
                put[st["id"]] = st  # last version of each study it wrote
        if ev["type"] == "final":
            from .proposals import gaps_from, make_from, plain_from

            declared = gaps_from(ev.get("text", ""))  # before the JSON block is stripped
            ev["plain"] = plain_from(ev.get("text", ""))
            ev["make"] = make_from(ev.get("text", ""))
            _attach_proposals(ev, kind="ask", on_event=on_event)
            ev["gaps"] = _gaps(declared, list(put), url)
            _ensure_research(ev, list(put.values()), url)
            _guard(ev, ctx, on_event)
            ev["named_regions"] = named
            if last_solved:
                try:
                    with EngineClient(url, client_name="agent") as c:
                        c.call("ui.show_result", {"study": last_solved[-1]})
                    ev["shown_study"] = last_solved[-1]
                except EngineError:
                    pass
            missing = [str(r["name"]) for r in named if str(r["name"]) not in ev.get("text", "")]
            if missing:
                ev["text"] = ev.get("text", "").rstrip() + (
                    f"\n(I named these faces so the study could run: {', '.join(missing)}. "
                    "Undo removes them.)")
        on_event(ev)

    return run_claude(question, system, url=url, tools="", model=model, max_turns=max_turns,
                      on_event=tee, transcript=transcript, on_proc=on_proc,
                      hide_studies=hide_studies,
                      mcp_env={"ANVIL_CIRCUITS_PROJECT": cproj} if cproj else None)


def _gaps(declared: list[dict[str, Any]], study_ids: list[str],
          url: str | None) -> list[dict[str, Any]]:
    """Capability gaps (contract 37): the model's declared ones plus, checked in code, every
    workshop requirement the engine reports as failing or warning on the studies it solved."""
    gaps = [{"need": str(g.get("need")), "why": str(g.get("why", "")),
             "severity": str(g.get("severity", "medium")), "from": "agent"} for g in declared]
    try:
        with EngineClient(url, client_name="agent") as c:
            for sid in study_ids:
                try:
                    res = c.call("study.result", {"id": sid})
                except EngineError:
                    continue
                for chk in (res or {}).get("checks") or []:
                    name = str(chk.get("name", ""))
                    if name.startswith("req:workshop:") and chk.get("status") in ("fail", "warn"):
                        gaps.append({"need": name.removeprefix("req:"),
                                     "why": str(chk.get("detail", "")),
                                     "severity": "high" if chk["status"] == "fail" else "low",
                                     "from": "engine", "study": sid})
            # Geometry requirements (e.g. workshop:<m>:fits) hold even when the agent solved
            # nothing: ask the engine directly.
            ev = _optional(c, "requirements.eval") or {}
            seen = {g["need"] for g in gaps}
            for st in (ev.get("status") or []) if isinstance(ev, dict) else []:
                rid = str(st.get("id", ""))
                if rid.startswith("workshop:") and st.get("status") in ("fail", "warn") \
                        and rid not in seen:
                    gaps.append({"need": rid, "why": str(st.get("detail", st.get("value", ""))),
                                 "severity": "high" if st["status"] == "fail" else "low",
                                 "from": "engine"})
    except EngineError:
        pass
    return gaps


def _guard(final: Event, ctx: dict[str, Any], on_event: OnEvent) -> None:
    """Locks are enforced on proposals in code; hard requirements are flagged."""
    from . import proposals as P

    kept, errors = P.enforce_locks(final.get("proposals") or [], ctx["locks"])
    kept, more = P.drop_service_calls(kept)
    errors += more
    kept = P.mark_requirement_risk(kept, ctx["requirements"])
    if any(r.get("hard") for r in ctx["requirements"]):
        try:
            with EngineClient(ctx.get("url"), client_name="agent") as c:
                kept, more = P.precheck_requirements(kept, c)
            errors += more
        except EngineError:
            pass  # no pre-check possible: the flags stay
    if any(p.get("kind") in ("calls", "study_patch") for p in kept):
        # Never offer an Apply that fails (manager, beginner review 2026-11-24).
        from .dryrun import check

        try:
            with EngineClient(ctx.get("url"), client_name="agent") as c:
                kept, more = check(kept, c)
            errors += more
        except EngineError as exc:
            errors.append(f"dry run not run: {exc}")
    for e in errors:
        on_event({"type": "error", "message": e})
    final["proposals"] = kept
    if errors:
        final["text"] = final.get("text", "").rstrip() + "\n" + "\n".join(
            f"(refused by the agent layer: {e})" for e in errors)


def _ensure_research(final: Event, studies: list[dict[str, Any]], url: str | None) -> None:
    from . import proposals as P
    from .sources import db_source_urls

    try:
        with EngineClient(url, client_name="agent") as c:
            trusted = db_source_urls(c)
    except EngineError:
        trusted = set()  # cannot check: then no URL is trusted
    before = len(final.get("proposals") or [])
    final["proposals"] = P.ensure_research(final.get("proposals") or [], studies, trusted)
    if len(final["proposals"]) > before:
        final["text"] = final.get("text", "").rstrip() + "\n" + P.render(final["proposals"][-1:])


def _attach_proposals(final: Event, *, kind: str, on_event: OnEvent) -> None:
    from . import proposals as P

    if kind == "ask":
        final["text"], props, errors = P.from_ask(final.get("text", ""))
    else:
        obj = extract_json_block(final.get("text", ""))
        props, errors = P.from_research(obj)
        if isinstance(obj, dict):
            final["research"] = {"rows": obj.get("rows") or [],
                                 "not_found": obj.get("not_found") or []}
    final["proposals"] = props
    for e in errors:
        on_event({"type": "error", "message": f"dropped a malformed proposal: {e}"})


def research(question: str, *, url: str | None = None, model: str | None = None,
             max_turns: int = 60, transcript: str | None = None, study: str | None = None,
             on_event: OnEvent, on_proc: Callable[[Any], None] | None = None) -> Event:
    with EngineClient(url, client_name="agent") as c:
        c.call("materials.search", {"q": ""})
    q = question
    if study:
        q += (f"\n\nAlso propose substitute materials and/or a changed physical model for study "
              f"`{study}` (read it with study_get) as a proposal; do not modify it.")
    audit = SourceAudit()

    def tee(ev: Event) -> None:
        audit.see(ev)
        if ev["type"] == "final":
            on_event(audit.event(ev.get("text", "")))
            _attach_proposals(ev, kind="research", on_event=on_event)
        on_event(ev)

    final = run_claude(q, prompt("research.md"), url=url, tools="WebSearch,WebFetch",
                       model=model, max_turns=max_turns, on_event=tee,
                       transcript=transcript, on_proc=on_proc, require_fetched_sources=True)
    aud = audit.event(final.get("text", ""))
    final["source_audit"] = aud["rows"]
    final["text_unopened"] = aud["text_unopened"]
    return final


class SourceAudit:
    """Did the agent actually open the page it cites? Checked from its own tool calls.

    A row whose source URL was never fetched in the session (only seen in a search
    snippet, or remembered) is flagged. This is a screen for fabricated citations,
    not proof the value is on the page.
    """

    def __init__(self) -> None:
        self.fetched: set[str] = set()
        self.rows: list[dict[str, Any]] = []
        self._calls: dict[str, dict[str, Any]] = {}

    @staticmethod
    def _norm(u: str) -> str:
        return u.split("#")[0].rstrip("/").removeprefix("https://").removeprefix("http://") \
            .removeprefix("www.")

    def see(self, ev: Event) -> None:
        if ev["type"] == "tool_call":
            inp = ev.get("input") or {}
            if ev["tool"] == "WebFetch" and inp.get("url"):
                self.fetched.add(self._norm(inp["url"]))
            if ev["tool"] == "materials_put":
                self._calls[ev.get("id", "")] = inp.get("record") or {}
        elif ev["type"] == "tool_result" and ev.get("id") in self._calls:
            rec = self._calls.pop(ev["id"])
            if ev.get("is_error"):
                return
            m = re.search(r"https?://\S+", str(rec.get("source", "")))
            url = m.group(0).rstrip(").,;") if m else None
            self.rows.append({"material_id": rec.get("material_id"),
                              "property": rec.get("property"), "source_url": url,
                              "fetched": url is not None and self._norm(url) in self.fetched})

    def text_urls(self, text: str) -> list[dict[str, Any]]:
        """URLs cited in the answer text, each marked opened or not in this session.

        Rows are guarded at write time; prose is not, so it is audited here (a
        2026-11-23 run listed two search results it never opened as sources).
        """
        out = []
        for u in sorted(set(re.findall(r"https?://[^\s)\]\"'>]+", text or ""))):
            u = u.rstrip(").,;]")
            n = self._norm(u)
            ok = any(n == f or f.startswith(n) or n.startswith(f) for f in self.fetched)
            out.append({"url": u, "fetched": ok})
        return out

    def event(self, text: str = "") -> Event:
        urls = self.text_urls(text)
        return {"type": "source_audit", "rows": self.rows,
                "unverified": [r for r in self.rows if not r["fetched"]],
                "text_urls": urls, "text_unopened": [x["url"] for x in urls if not x["fetched"]]}


def advise(need: str, *, url: str | None = None, context: str | None = None,
           where: dict[str, Any] | None = None, audience: str | None = None,
           model: str | None = None, max_turns: int = 80, transcript: str | None = None,
           on_event: OnEvent, on_proc: Callable[[Any], None] | None = None) -> Event:
    """The tool-gap advisor (contract 37): web tools + anvil MCP, guarded in code."""
    from .advise import extract, guard

    fetched: set[str] = set()
    with EngineClient(url, client_name="agent") as c:
        shop = _optional(c, "workshop.get")
    profile = shop.get("profile") if isinstance(shop, dict) else None

    def tee(ev: Event) -> None:
        if ev["type"] == "tool_call" and ev.get("tool") == "WebFetch":
            u = str((ev.get("input") or {}).get("url", ""))
            if u:
                fetched.add(u.split("#")[0].strip().rstrip("/").removeprefix("https://")
                            .removeprefix("http://").removeprefix("www."))
        if ev["type"] == "final":
            ans = extract(ev.get("text", ""))
            if ans is not None:
                ans, notes = guard(ans, fetched, profile)
                ev["advice"] = ans
                for n in notes:
                    on_event({"type": "error", "message": n})
            else:
                on_event({"type": "error", "message": "advisor gave no structured options"})
        on_event(ev)

    # `context` is free text (section 37); `where` is the user's location (section 41).
    q = "\n\n".join(x for x in (need, f"Context: {context}" if context else "",
                                 where_text(where, _link_status(url, where)),
                                 audience_text(audience) if audience == "plain" else "") if x)
    from .capabilities import index

    # trial2: advise recommended CalculiX/Fusion for topology optimisation, which anvil has
    system = prompt("advise.md").replace("{capabilities}", index())
    return run_claude(q, system, url=url, tools="WebSearch,WebFetch", model=model,
                      max_turns=max_turns, on_event=tee, transcript=transcript, on_proc=on_proc,
                      typical=TYPICAL["advise"])


def extract_json_block(text: str) -> Any:
    blocks = re.findall(r"```json\s*(.*?)```", text, re.DOTALL)
    for b in reversed(blocks):
        try:
            return json.loads(b)
        except json.JSONDecodeError:
            continue
    return None


def _finish(final: Event, json_out: bool) -> int:
    if final["type"] != "final":
        return 1
    if not json_out:
        print(final["text"])
        cost = final.get("cost_usd")
        print(f"[{final.get('num_turns')} turns, {final.get('duration_ms', 0) / 1000:.0f} s"
              + (f", ${cost:.2f} equivalent" if cost else "") + "]", file=sys.stderr)
    return 1 if final.get("is_error") else 0


def run_ask(question: str, *, url: str | None, project: str | None, model: str | None,
            max_turns: int, transcript: str | None, json_out: bool,
            log: Callable[[str], None], hide_studies: list[str] | None = None,
            audience: str | None = None) -> int:
    try:
        final = ask(question, url=url, project=project, model=model, max_turns=max_turns,
                    transcript=transcript, on_event=_console(json_out, log),
                    hide_studies=hide_studies, audience=audience)
    except (EngineError, AskError) as exc:
        print(f"anvil: ask: {exc}", file=sys.stderr)
        return 1
    return _finish(final, json_out)


def explain(study_id: str, *, url: str | None = None, audience: str | None = None,
            model: str | None = None, on_event: OnEvent,
            on_proc: Callable[[Any], None] | None = None) -> Event:
    """A plain summary of a solved study; numbers are screened against its results."""
    from .explain import PROMPT, build_prompt, unmatched, values

    with EngineClient(url, client_name="agent") as c:
        st = c.call("study.get", {"id": study_id})
        res = c.call("study.result", {"id": study_id})
    study = st.get("study", st) if isinstance(st, dict) else {}
    vals = values(res or {})

    def tee(ev: Event) -> None:
        if ev["type"] == "final":
            bad = unmatched(ev.get("text", ""), vals)
            ev["plain"] = ev.get("text", "").strip()
            ev["unmatched_numbers"] = bad
            if bad:
                on_event({"type": "error", "message": "numbers not found in the results: "
                          + ", ".join(bad)})
        on_event(ev)

    return run_claude(build_prompt(study, res or {}, audience), PROMPT, url=url, tools="",
                      model=model, max_turns=2, on_event=tee, on_proc=on_proc)


def run_advise(need: str, *, url: str | None, model: str | None, max_turns: int,
               transcript: str | None, context: str | None, json_out: bool,
               log: Callable[[str], None]) -> int:
    try:
        final = advise(need, url=url, context=context, model=model, max_turns=max_turns,
                       transcript=transcript, on_event=_console(json_out, log))
    except (EngineError, AskError) as exc:
        print(f"anvil: advise: {exc}", file=sys.stderr)
        return 1
    return _finish(final, json_out)


def run_research(question: str, *, url: str | None, model: str | None, max_turns: int,
                 transcript: str | None, study: str | None, json_out: bool,
                 log: Callable[[str], None]) -> int:
    try:
        final = research(question, url=url, model=model, max_turns=max_turns,
                         transcript=transcript, study=study, on_event=_console(json_out, log))
    except (EngineError, AskError) as exc:
        print(f"anvil: research: {exc}", file=sys.stderr)
        return 1
    return _finish(final, json_out)
