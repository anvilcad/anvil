"""Command-line interface for anvil: a thin JSON-RPC client of the engine.

Subcommands mirror CONTRACT.md section 6 one to one (`anvil study validate ID`
calls `study.validate {id}`); they are generated from methods.METHODS.

stdout carries only the result (indented JSON, or compact raw JSON with
--json). Progress, notifications and errors go to stderr.

Exit codes: 0 success, 1 the engine (or claude) reported an error or the
connection failed, 2 usage error.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any, NoReturn

from . import __version__
from .client import EngineClient, EngineError
from .methods import BY_NAME, METHODS, Arg, Method
from .summarize import summarize


class _UsageError(Exception):
    pass


class _ArgumentParser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:
        raise _UsageError(message)


def _parse_json_arg(text: str, name: str) -> Any:
    if text == "-":
        text = sys.stdin.read()
    elif text.startswith("@"):
        text = Path(text[1:]).read_text()
    elif not text.lstrip().startswith(("{", "[")) and Path(text).is_file():
        text = Path(text).read_text()
    try:
        return json.loads(text)
    except json.JSONDecodeError as exc:
        raise _UsageError(f"{name}: not valid JSON ({exc})") from exc


def _parse_any(text: str) -> Any:
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        return text


# Parameters that name a file or directory on this machine. The engine runs in its own
# cwd (an ownbox install: ~/.local/share/ownbox/tools/anvil/engine), so a relative path
# must become absolute HERE, against the user's cwd. A trial user's
# `project save --path design/x.anvil.json` landed inside the install (2026-11-25).
PATH_KEYS = {"path", "file", "spec_file", "project", "dir", "directory", "out", "output",
             "dest", "destination", "mechanism_file", "source_file"}


def absolutize_paths(params: Any, cwd: Path | None = None) -> Any:
    """Top-level relative paths under a PATH_KEYS key made absolute. Top level only:
    nested ones can be relative on purpose (a link's source.file is relative to the
    project file, contract section 40)."""
    if not isinstance(params, dict):
        return params
    base = cwd or Path.cwd()
    out = dict(params)
    for k, v in params.items():
        if k in PATH_KEYS and isinstance(v, str) and v and not _is_url(v):
            p = Path(v).expanduser()
            out[k] = str(p if p.is_absolute() else (base / p).resolve())
    return out


def _is_url(v: str) -> bool:
    return "://" in v[:16]


def render_ops(ref: dict[str, Any], op: str | None) -> str:
    ops = ref.get("ops") or {}
    if not op:
        w = max((len(k) for k in ops), default=4)
        lines = ["Feature ops (anvil feature ops OP for fields and an example):", ""]
        lines += [f"  {k:<{w}}  {v.get('doc', '')}" for k, v in sorted(ops.items())]
        return "\n".join(lines)
    if op not in ops:
        raise _UsageError(f"no feature op {op!r}; ops: {', '.join(sorted(ops))}")
    o = ops[op]
    lines = [f"{op}: {o.get('doc', '')}", "", "Fields:"]
    rows = []
    for name, f in (o.get("fields") or {}).items():
        kind = f.get("kind", "")
        if f.get("values"):
            kind += " (" + " | ".join(map(str, f["values"])) + ")"
        req = "required" if f.get("required") else (f"default {json.dumps(f['default'])}"
                                                    if "default" in f else "optional")
        rows.append((name, kind, req, f.get("doc", "")))
    w1 = max((len(r[0]) for r in rows), default=4)
    w2 = max((len(r[1]) for r in rows), default=4)
    w3 = max((len(r[2]) for r in rows), default=4)
    lines += [f"  {a:<{w1}}  {b:<{w2}}  {c:<{w3}}  {d}".rstrip() for a, b, c, d in rows]
    for group in o.get("one_of") or []:
        lines.append(f"  exactly one of: {', '.join(group)}")
    gen = ref.get("generic_fields") or []
    if gen:
        lines.append(f"  every op also takes: {', '.join(gen)}")
    if o.get("example") is not None:
        lines += ["", "Example (anvil feature add PART '<json>'):",
                  "  " + json.dumps(o["example"])]
    if ref.get("kinds"):
        lines += ["", "Field kinds and units:", str(ref["kinds"])]
    return "\n".join(lines)


def _feature_ops(args: argparse.Namespace) -> int:
    try:
        with EngineClient(args.url) as client:
            ref = client.call("engine.feature_ops") or {}
    except EngineError as exc:
        print(f"anvil: feature ops: {exc}", file=sys.stderr)
        return 1
    if args.json:
        print(json.dumps(ref if not args.op else (ref.get("ops") or {}).get(args.op)))
        return 0
    try:
        print(render_ops(ref, args.op))
    except _UsageError as exc:
        print(f"anvil: error: {exc}", file=sys.stderr)
        return 2
    return 0


def _ids_of_interest(params: dict[str, Any]) -> set[str]:
    """The study ids a command acts on, so it prints only their progress. An empty set
    (a command about no study) prints none: a sentinel id nothing matches."""
    ids = {str(params[k]) for k in ("id", "study") if isinstance(params.get(k), str)}
    st = params.get("study")
    if isinstance(st, dict) and st.get("id"):
        ids.add(str(st["id"]))
    return ids or {"\0none"}


def _engine_lifecycle(args: argparse.Namespace, log: Any) -> int:
    from . import services
    from .desktop import DesktopError, check_owner, owner, repo_root, resolve_ports

    root = repo_root()
    if args.lifecycle == "status":
        recs = services.records()
        if args.json:
            print(json.dumps({"started": recs, "warnings": services.shared_sessions(recs)}))
            return 0
        for r in recs:
            print(f"{r['kind']:<6} port {r['port']:<6} pid {r['pid']:<8} "
                  f"{'running' if r['alive'] else 'GONE (stale record)'}  data {r.get('data')}")
        if not recs:
            print("no engines or services started by anvil")
        for port in (7878, 7879):
            pid, paths = owner(port)
            if pid:
                print(f"port {port}: process {pid} ({paths[0] if paths else '?'})")
        for w in services.shared_sessions(recs):
            print(f"WARNING: {w}")
        return 0
    try:
        port, _ = resolve_ports(args.port, None)
    except DesktopError as exc:
        print(f"anvil: engine: {exc}", file=sys.stderr)
        return 2
    if args.lifecycle == "stop":
        log(f"anvil engine: {services.stop('engine', port)}")
        return 0
    eng_bin = root / "engine" / ".venv" / "bin" / "anvil-engine"
    if not eng_bin.exists():
        print(f"anvil: engine: {eng_bin} missing", file=sys.stderr)
        return 1
    env = {}
    data = Path(args.data).expanduser().resolve() if args.data else services.data_dir()
    data.mkdir(parents=True, exist_ok=True)
    env["ANVIL_DATA"] = str(data)
    # One autosave directory per engine (engine ed82bc5, ANVIL_SESSION_DIR): several
    # engines share materials and mechanisms without overwriting each other's session.
    session = data / "sessions" / str(port)
    session.mkdir(parents=True, exist_ok=True)
    env["ANVIL_SESSION_DIR"] = str(session)
    try:
        if services._port_open(port):  # noqa: SLF001 - a clear message beats "in use"
            if not getattr(args, "attach_any", False):
                check_owner(port, "engine", root)
            print(f"anvil: engine: an engine already runs on {port}", file=sys.stderr)
            return 1
        rec = services.start("engine", [str(eng_bin), "serve", "--port", str(port)], port,
                             root=root, log=session / "engine.log", env=env,
                             cwd=root / "engine",
                             on_wait=lambda el: log(f"anvil engine: starting on {port}: "
                                                    f"{el:.0f} s (usually ~2 s warm)"))
    except (services.ServiceError, DesktopError) as exc:
        print(f"anvil: engine: {exc}", file=sys.stderr)
        return 1
    if args.json:
        print(json.dumps(rec))
    else:
        print(f"engine on ws://127.0.0.1:{port} (pid {rec['pid']}, log {rec['log']}); "
              f"stop with: anvil engine stop --port {port}")
    for w in services.shared_sessions(services.records()):
        print(f"WARNING: {w}", file=sys.stderr)
    return 0


def _study_document(arg: str) -> dict[str, Any] | None:
    """A study document given where an id is expected: inline JSON, @file, -, or a file.
    None means the argument is an id (exo-trial F1: a document got "no study '{...}'")."""
    text = None
    if arg.lstrip().startswith("{"):
        text = arg
    elif arg == "-":
        text = sys.stdin.read()
    elif arg.startswith("@"):
        text = Path(arg[1:]).expanduser().read_text()
    elif arg.endswith(".json") and Path(arg).expanduser().is_file():
        text = Path(arg).expanduser().read_text()
    if text is None:
        return None
    try:
        doc = json.loads(text)
    except json.JSONDecodeError as exc:
        raise SystemExit(f"anvil: error: the study document is not valid JSON: {exc}") from None
    if isinstance(doc, dict) and isinstance(doc.get("study"), dict):
        doc = doc["study"]
    if not isinstance(doc, dict):
        raise SystemExit("anvil: error: a study document must be a JSON object")
    return doc


def _validate_document(args: argparse.Namespace, doc: dict[str, Any], given: str = "") -> int:
    """Validate a document without storing it. Needs an engine that takes study.validate
    {study}; an older one gets a precise next step instead of storing behind the user's back."""
    from .lint import with_lint

    try:
        with EngineClient(args.url) as client:
            result = client.call("study.validate", {"study": doc})
    except EngineError as exc:
        # An engine without study.validate {study}: TypeError wording before M17, the
        # parameter check's "takes: id (got: study)" after it (trial2 #1, 2026-11-26).
        if exc.code == -32602 or any(w in str(exc) for w in ("unexpected keyword", "missing",
                                                              "takes:")):
            sid = doc.get("id", "ID")
            src = given if given.endswith(".json") else "FILE.json"
            print("anvil: study validate: this engine checks stored studies only. Store it, "
                  f"then validate it:\n  anvil study put {src}\n  anvil study validate "
                  f"{sid}", file=sys.stderr)
            return 2
        print(f"anvil: study validate: {exc}", file=sys.stderr)
        return 1
    result = with_lint(result, doc)
    if args.json:
        print(json.dumps(result))
    else:
        print(json.dumps(result, indent=2))
    errs = (result or {}).get("errors") if isinstance(result, dict) else None
    return 1 if errs else 0


def build_params(method: Method, ns: argparse.Namespace) -> dict[str, Any]:
    if method.open_params:
        raw = getattr(ns, "params", None)
        return _parse_json_arg(raw, "params") if raw else {}
    params: dict[str, Any] = {}
    for a in method.args:
        val = getattr(ns, a.name, None)
        if val is None and a.kind == "bool" and a.required:
            val = False  # a required bool is sent explicitly: absent flag means false
        if val is None:
            continue
        if a.kind == "json":
            val = _parse_json_arg(val, a.name)
        elif a.kind == "any":
            val = _parse_any(val)
        elif a.kind == "int":
            val = int(val)
        params[a.name] = val
    return params


class _VersionAction(argparse.Action):
    def __call__(self, parser: argparse.ArgumentParser, ns: argparse.Namespace,
                 values: Any, option_string: str | None = None) -> None:
        from .client import engine_url
        from .version import default_agent_url, report

        # --url may come before --version; anything after it is not parsed yet.
        print(report(engine_url(getattr(ns, "url", None)), default_agent_url()))
        parser.exit()


def _add_arg(p: argparse.ArgumentParser, a: Arg) -> None:
    kw: dict[str, Any] = {"help": a.help or None}
    if a.kind == "bool":
        p.add_argument(f"--{a.name.replace('_', '-')}", dest=a.name, action="store_true",
                       default=None, **kw)
        return
    if a.kind == "int":
        kw["type"] = int
    if a.required:
        p.add_argument(a.name, **kw)
    else:
        p.add_argument(f"--{a.name.replace('_', '-')}", dest=a.name, **kw)


def _common(defaults: bool) -> _ArgumentParser:
    # Global flags are accepted before or after the subcommand. On subparsers the
    # default is SUPPRESS so a flag given before the subcommand is not reset.
    p = _ArgumentParser(add_help=False)
    d: dict[str, Any] = {} if defaults else {"default": argparse.SUPPRESS}
    p.add_argument("--url", help="engine URL (default $ANVIL_ENGINE_URL or ws://127.0.0.1:7878)",
                   **({"default": None} if defaults else d))
    p.add_argument("--json", action="store_true", help="print the raw result as compact JSON", **d)
    p.add_argument("-v", "--verbose", action="store_true", help="print every notification", **d)
    p.add_argument("-q", "--quiet", action="store_true", help="suppress progress output", **d)
    return p


def _build_parser() -> argparse.ArgumentParser:
    parser = _ArgumentParser(prog="anvil", description="Drive the anvil engine.",
                             parents=[_common(True)])
    parser.add_argument("--version", action=_VersionAction, nargs=0,
                        help="version, the install's git revision, and whether the engine and "
                             "agent service it would use run the same code")
    leaf = [_common(False)]
    sub = parser.add_subparsers(dest="group", required=True, parser_class=_ArgumentParser)

    groups: dict[str, argparse._SubParsersAction[Any]] = {}
    for m in METHODS:
        if m.group not in groups:
            gp = sub.add_parser(m.group, help=f"{m.group}.* methods")
            groups[m.group] = gp.add_subparsers(dest="verb", required=True,
                                                parser_class=_ArgumentParser)
        vp = groups[m.group].add_parser(
            m.verb.replace("_", "-"), help=m.help, description=m.help, parents=leaf,
            epilog=m.doc or None,
            formatter_class=argparse.RawDescriptionHelpFormatter if m.doc else argparse.HelpFormatter)
        vp.set_defaults(method=m.name)
        if m.open_params:
            vp.add_argument("params", nargs="?", help="params as JSON, @file, or - for stdin")
        for a in m.args:
            _add_arg(vp, a)
        if m.name == "study.solve":
            vp.add_argument("--no-wait", action="store_true",
                            help="return the study.solve reply instead of waiting for the result")
        if m.name in ("study.result", "study.solve"):
            # trial2: an impact result printed 12,000 points per scalar; they wanted the peak.
            vp.add_argument("--output", action="append", metavar="EXPR",
                            help="print one value: NAME, or FUNC(NAME) with FUNC one of initial, "
                                 "final, max, min, maxabs, mean, max_t, min_t (repeatable), "
                                 "e.g. --output 'max(F_shin)'")
            if m.name == "study.result":
                vp.add_argument("--wait", action="store_true",
                                help="if a newer run of the study is solving or queued, wait for it "
                                     "and show its result (without --wait the previous result is "
                                     "shown, marked as such)")
            vp.add_argument("--series", action="store_true",
                            help="print every series point (default: a summary per series)")

    # Headless engines for users (exo-trial: 3 agents, one engine each, no Electron).
    for verb, hlp in (("start", "start a headless engine on a port, recorded by pid file"),
                      ("stop", "stop an engine that `anvil engine start` started (only that)"),
                      ("status", "engines anvil started, and who holds the default ports")):
        ep_ = groups["engine"].add_parser(verb, help=hlp, description=hlp, parents=leaf)
        ep_.set_defaults(lifecycle=verb)
        if verb != "status":
            ep_.add_argument("--port", type=int, default=None,
                             help="default: $ANVIL_ENGINE_PORT, else 7878")
        if verb == "start":
            ep_.add_argument("--data", default=None, metavar="DIR",
                             help="data directory (materials, mechanisms); default: the shared "
                                  "one. Each engine autosaves to its own sessions/<port> inside "
                                  "it, so several engines can share it")
            ep_.add_argument("--attach-any", action="store_true", help=argparse.SUPPRESS)

    # The feature-op reference, rendered from the engine's own validation schema
    # (engine.feature_ops) so it cannot drift (exo-trial: users learned the format
    # from Ask's proposal JSON).
    fo = groups["feature"].add_parser(
        "ops", parents=leaf, help="the feature ops: fields, units and an example for each",
        description="List the feature ops, or show one op's fields, units and an example. "
                    "Read live from the engine, so it matches what feature add accepts.")
    fo.add_argument("op", nargs="?", help="one op, e.g. extrude")
    fo.set_defaults(feature_ops=True)

    st_ = groups["study"].add_parser(
        "status", parents=leaf, help="the solves and sweeps running on the engine now",
        description="The solves and sweeps running on the engine now (engine.busy). A solve the "
                    "client stopped waiting for is still listed here while it runs.")
    st_.set_defaults(method="engine.busy")

    lp_ = groups["part"].add_parser(
        "list", parents=leaf, help="the project's parts: id, material, mass, volume, faces, source",
        description="Every part in the open project (or in --project, opened first): id, name, "
                    "material, mass and volume (from geometry.bom), B-rep face count (from "
                    "geometry.tessellate) and source: native (built from features), mesh_solid "
                    "(from an STL file), or topology (extracted from a topology study).")
    lp_.add_argument("--project", help="project file to open first (replaces what the engine has open)")
    lp_.set_defaults(part_list=True)
    pe_ = groups["part"].add_parser(
        "edges", parents=leaf, help="a part's edges: ref, faces, curve, length, midpoint (mm)",
        description="A part's edges, to find the ref a fillet needs (geometry.edges), in mm. With "
                    "--near X,Y,Z the nearest ones first, with their distance (geometry.edge_near); "
                    "--face REF keeps only edges bordering that face.",
        epilog="usage, with your part's id and a face ref from the list:\n  anvil part edges PART\n"
               "  anvil part edges PART --near 14,0,15 --face FACE\n"
               "  (--near is in mm; add m for metres: --near 0.014,0,0.015m)\n"
               "then fillet one by its ref:\n"
               "  anvil feature add PART '{\"op\":\"fillet\",\"id\":\"f1\",\"edges\":[\"REF\"],\"r\":\"2 mm\"}'",
        formatter_class=argparse.RawDescriptionHelpFormatter)
    pe_.add_argument("part")
    pe_.add_argument("--near", metavar="X,Y,Z", help="a point, in mm (or end with m for metres)")
    pe_.add_argument("--face", help="only edges bordering this face ref")
    pe_.add_argument("-n", type=int, default=5, help="with --near: how many (default 5)")
    pe_.set_defaults(part_edges=True)

    ml_ = groups["materials"].add_parser(
        "list", parents=leaf, help="every material in the database: id, name, kind, rows",
        description="Every material in the engine's database (materials.search with no query): "
                    "id, name, kind (solid, fluid, ...) and how many property rows it has.")
    ml_.set_defaults(materials_list=True)

    kp = groups["study"].add_parser(
        "kinds", parents=leaf, help="the study kinds, each with what it is for and an example",
        description="The study kinds the engine knows (engine.study_kinds), each with an example, "
                    "and how parts in contact are coupled (interfaces). A motion study's example "
                    "is the one `anvil motion --help` runs end to end.",
        epilog=KINDS_HELP, formatter_class=argparse.RawDescriptionHelpFormatter)
    kp.set_defaults(study_kinds=True)

    fp = groups["study"].add_parser(
        "functions", parents=leaf, help="the functions study expressions may use, and reserved names",
        description="The functions study expressions may use, the names you cannot give a quantity, "
                    "and how to write units (engine.study_functions). trial2: Max, heaviside and pos "
                    "failed with no list of what exists.")
    fp.set_defaults(study_functions=True)

    pp = groups["study"].add_parser(
        "patch", parents=leaf,
        help="apply an RFC 6902 patch (e.g. a research proposal) to a study and put it back")
    pp.add_argument("id")
    pp.add_argument("patch", help="patch JSON: ops list, or an object with a 'patch' key")
    pp.add_argument("--dry-run", action="store_true", help="print the patched study, do not put")
    pp.set_defaults(method="study.patch")

    cp = sub.add_parser("call", help="call any method by name with JSON params", parents=leaf)
    cp.add_argument("method_name", metavar="METHOD")
    cp.add_argument("params", nargs="?", help="params as JSON, @file, or - for stdin")

    sub.add_parser("mcp", help="run the MCP server on stdio (for claude -p and other agents)", parents=leaf)

    ap = sub.add_parser("ask", help="answer a question by writing and solving a study with claude -p", parents=leaf)
    ap.add_argument("question")
    ap.add_argument("--project", help="project file to open first")
    ap.add_argument("--model", default=None, help="claude model (default $ANVIL_CLAUDE_MODEL or claude-opus-5-5)")
    ap.add_argument("--max-turns", type=int, default=60)
    ap.add_argument("--transcript", help="write the raw stream-json transcript here")
    ap.add_argument("--audience", choices=("plain", "engineer"), default=None,
                    help="plain: wording for a non-engineer; numbers unchanged")
    ap.add_argument("--hide-study", action="append", default=[], metavar="ID",
                    help="make a study invisible to the agent (e.g. a reference it is measured "
                         "against); repeatable")

    rp = sub.add_parser("research", help="research material properties into the DB with claude -p", parents=leaf)
    rp.add_argument("question", help="a material or a question")
    rp.add_argument("--model", default=None)
    rp.add_argument("--max-turns", type=int, default=60)
    rp.add_argument("--transcript")
    rp.add_argument("--study", help="study id to propose substitutes/model changes for")

    bp = sub.add_parser("bom", parents=leaf,
                        help="bill of materials matched against the workshop profile "
                             "(have/short/buy), with costs where prices are given",
                        epilog=BOM_HELP, formatter_class=argparse.RawDescriptionHelpFormatter)
    bp.add_argument("--option", metavar="ID",
                    help="total the common lines and this design option's (r83); without it, "
                         "each declared option is totalled side by side")
    bp.add_argument("--rate", action="append", metavar="FROM:TO=RATE@DATE",
                    help="an exchange rate with its date, e.g. USD:EUR=0.92@2026-11-26; "
                         "without one, totals stay per currency (repeatable)")

    swp = sub.add_parser("sweep", parents=leaf,
                         help="sensitivity sweep of a study: one input at a time, or a grid of "
                              "every combination (--grid)")
    swp.add_argument("study")
    swp.add_argument("--param", action="append", required=True, metavar="NAME=low:high[:n]",
                     help="study parameter or constant to vary; repeatable")
    swp.add_argument("--output", action="append", metavar="NAME",
                     help="output to report (scalar name, or max(FIELD)); default all. For a "
                          "transient study, max/min run over its time grid (time.dt)")
    swp.add_argument("--keep", action="store_true", help="keep the scratch studies")
    swp.add_argument("--grid", action="store_true",
                     help="every combination of two or more --param axes (a joint range; a "
                          "2-D table for two axes) instead of one input at a time")
    swp.add_argument("--workers", type=int, default=None, metavar="N",
                     help="points solved at once (default: the engine picks from free memory)")

    ep = sub.add_parser("eval", parents=leaf,
                        help="run the ask eval suite blind against private engines and score it")
    ep.add_argument("--only", nargs="*", metavar="ID", help="run only these case ids")
    ep.add_argument("--repeat", type=int, default=1,
                    help="run each case N times and report a pass rate per case")
    ep.add_argument("--jobs", type=int, default=1,
                    help="cases in parallel, one engine each (default 1: team memory rule)")
    ep.add_argument("--model", default=None)
    ep.add_argument("--engine-cap-mb", type=int, default=3072,
                    help="cgroup memory cap per private engine, swap off (default 3072; 0 = none)")
    ep.add_argument("--out", help="report directory (default agent/eval/reports)")
    ep.add_argument("--contract", choices=("agent", "full"), default="agent",
                    help="API reference in the agent's prompt: the agents' copy (default) "
                         "or the full file (measurement)")
    ep.add_argument("--rev", "--engine-rev", dest="engine_rev", default="HEAD",
                    help="measure the agent, engine, prompt and cases at this git revision "
                         "(default HEAD; uncommitted changes are not measured); '' for the "
                         "working tree as is")

    dp = sub.add_parser("desktop", parents=leaf,
                        help="start engine + agent service if needed, run the app, stop them after")
    dp.add_argument("--vd", default=None, metavar="NAME",
                    help="run the app in this use-computer virtual desktop (default: the current "
                         "display, or the 'anvil' virtual desktop when there is none)")
    dp.add_argument("--dry-run", action="store_true", help="print what would start, start nothing")
    dp.add_argument("--attach-any", action="store_true",
                    help="attach to an engine/agent service on the ports even if it is not "
                         "this install's (default: refuse)")
    dp.add_argument("--engine-port", type=int, default=None,
                    help="default: $ANVIL_ENGINE_PORT, else 7878")
    dp.add_argument("--agent-port", type=int, default=None,
                    help="default: $ANVIL_AGENT_PORT, else 7879")

    adp = sub.add_parser("advise", parents=leaf,
                         help="tool-gap advisor: cheapest credible way to get a missing capability")
    adp.add_argument("need")
    adp.add_argument("--context", help="extra context, e.g. the part or project")
    adp.add_argument("--model", default=None)
    adp.add_argument("--max-turns", type=int, default=80)
    adp.add_argument("--transcript")

    xp = sub.add_parser("examples", parents=leaf,
                        help="the worked examples anvil ships: list, show a study, open a copy",
                        description="The worked examples anvil ships (engine/examples). "
                                    "`open` copies one into a directory of yours and opens the "
                                    "copy; the installed files are never changed.",
                        epilog=EXAMPLES_HELP, formatter_class=argparse.RawDescriptionHelpFormatter)
    xp.add_argument("action", nargs="?", choices=["list", "show", "open"], default="list")
    xp.add_argument("name", nargs="?", help="an example's name (for show and open)")
    xp.add_argument("--study", help="show: which study, when the example has several")
    xp.add_argument("--to", metavar="DIR", default=str(Path.home() / "anvil-examples"),
                    help="open: where the copy goes (default ~/anvil-examples)")
    xp.add_argument("--force", action="store_true",
                    help="open even if the engine's project has unsaved changes (they are lost)")

    from .motion_cli import add_parser as add_motion

    add_motion(sub, leaf)

    sp = sub.add_parser("serve", help="run the agent service for the UI (agent.ask over WebSocket)", parents=leaf)
    sp.add_argument("--host", default="127.0.0.1")
    sp.add_argument("--port", type=int, default=7879)
    return parser


def part_source(part: dict[str, Any]) -> str:
    """native | mesh_solid | topology: a part made only of a mesh_solid feature is a mesh; one
    with origin.topology came out of a topology study (server.py topology.make_part)."""
    ops = [f.get("op") for f in part.get("features") or [] if isinstance(f, dict)]
    if ops and all(o == "mesh_solid" for o in ops):
        return "topology" if (part.get("origin") or {}).get("topology") else "mesh_solid"
    return "native"


def part_rows(doc: dict[str, Any], bom: dict[str, Any] | None,
              faces: dict[str, int | None]) -> list[dict[str, Any]]:
    by_id = {b.get("id"): b for b in (bom or {}).get("parts") or [] if isinstance(b, dict)}
    rows = []
    for p in doc.get("parts") or []:
        b = by_id.get(p.get("id")) or {}
        mat = b.get("material")
        rows.append({
            "id": p.get("id"), "name": b.get("name") or p.get("name") or p.get("id"),
            "material": (mat.get("id") if isinstance(mat, dict) else mat) or p.get("material"),
            "mass_kg": b.get("mass_kg"), "volume_m3": b.get("volume_m3"),
            "faces": faces.get(p.get("id")), "source": part_source(p)})
    return rows


def part_table(rows: list[dict[str, Any]]) -> str:
    if not rows:
        return "no parts"
    def num(v: Any, scale: float, unit: str) -> str:
        return f"{v * scale:.4g} {unit}" if isinstance(v, (int, float)) else "-"
    cols = [("id", "id"), ("name", "name"), ("material", "material"), ("mass", "mass"),
            ("volume", "volume"), ("faces", "faces"), ("source", "source")]
    text = [{"id": str(r["id"]), "name": str(r["name"]), "material": str(r["material"] or "-"),
             "mass": num(r["mass_kg"], 1e3, "g"), "volume": num(r["volume_m3"], 1e6, "cm^3"),
             "faces": "-" if r["faces"] is None else str(r["faces"]), "source": r["source"]} for r in rows]
    w = {k: max(len(h), *(len(t[k]) for t in text)) for k, h in cols}
    lines = ["  ".join(h.ljust(w[k]) for k, h in cols)]
    lines += ["  ".join(t[k].ljust(w[k]) for k, _ in cols) for t in text]
    return "\n".join(ln.rstrip() for ln in lines)


def _part_list(args: argparse.Namespace) -> int:
    """trial2 (t2-struct, 2026-11-26): there was no way to list parts; ids were read from the
    project JSON. Composed client-side: the engine has no part.list."""
    try:
        with EngineClient(args.url, client_name="cli") as c:
            if args.project:
                c.call("project.open", {"path": str(Path(args.project).resolve())})
                print(f"anvil: opened {args.project} in the engine", file=sys.stderr)
            doc = (c.call("project.get") or {}).get("document") or {}
            try:
                bom = c.call("geometry.bom")
            except EngineError as exc:   # a part that does not build must not hide the list
                bom = None
                print(f"anvil: no masses or volumes: geometry.bom failed: {exc}", file=sys.stderr)
            faces: dict[str, int | None] = {}
            for p in doc.get("parts") or []:
                try:
                    t = c.call("geometry.tessellate", {"part": p["id"]})
                    faces[p["id"]] = len(set(t.get("face_ids") or []))
                except EngineError:
                    faces[p["id"]] = None
    except EngineError as exc:
        _print_error("part.list", exc, args)
        return 1
    rows = part_rows(doc, bom, faces)
    print(json.dumps(rows, indent=1) if args.json else part_table(rows))
    return 0


def parse_point(text: str) -> list[float]:
    """"12,0,40" (mm) or "0.012,0,0.04m" (metres) -> metres."""
    t = text.strip().replace(" ", "")
    scale = 1e-3
    if t.endswith("mm"):
        t = t[:-2]
    elif t.endswith("m"):
        t, scale = t[:-1], 1.0
    vals = [float(v) for v in t.split(",")]
    if len(vals) != 3:
        raise ValueError(f"--near wants X,Y,Z, got {text!r}")
    return [v * scale for v in vals]


def edges_table(edges: list[dict[str, Any]], near: bool) -> str:
    if not edges:
        return "no edges"
    def mm(v: Any) -> str:
        if not isinstance(v, (int, float)):
            return "-"
        return "0" if abs(v) < 1e-9 else f"{v * 1e3:.4g}"   # float noise (9.8e-16 m) reads as 0
    rows = [{"#": str(e.get("index", "")), "ref": str(e.get("ref", "")),
             "faces": " & ".join(map(str, e.get("faces") or [])), "curve": str(e.get("curve", "")),
             "length": mm(e.get("length_m")),
             "midpoint": ",".join(mm(v) for v in e.get("midpoint") or []) or "-",
             **({"distance": mm(e.get("distance_m"))} if near else {})} for e in edges]
    cols = list(rows[0])
    head = {"length": "length mm", "midpoint": "midpoint mm", "distance": "distance mm"}
    w = {c: max(len(head.get(c, c)), *(len(r[c]) for r in rows)) for c in cols}
    out = ["  ".join(head.get(c, c).ljust(w[c]) for c in cols)]
    out += ["  ".join(r[c].ljust(w[c]) for c in cols) for r in rows]
    return "\n".join(ln.rstrip() for ln in out)


def _part_edges(args: argparse.Namespace) -> int:
    """trial2 (2026-11-27): on a lofted part nobody could find an edge to fillet."""
    try:
        point = parse_point(args.near) if args.near else None
    except ValueError as exc:
        print(f"anvil: {exc}", file=sys.stderr)
        return 2
    try:
        with EngineClient(args.url, client_name="cli") as c:
            if point is not None:
                p: dict[str, Any] = {"part": args.part, "point": point, "n": args.n}
                if args.face:
                    p["face"] = args.face
                edges = (c.call("geometry.edge_near", p) or {}).get("edges") or []
            else:
                edges = (c.call("geometry.edges", {"part": args.part}) or {}).get("edges") or []
                if args.face:
                    edges = [e for e in edges if args.face in (e.get("faces") or [])]
    except EngineError as exc:
        if exc.code == -32601 or "not found" in str(exc).lower() and "method" in str(exc).lower():
            print("anvil: this engine has no edge listing yet (geometry.edges, contract r96); "
                  "run `ownbox update anvil`", file=sys.stderr)
            return 1
        _print_error("part.edges", exc, args)
        return 1
    print(json.dumps(edges, indent=1) if args.json else edges_table(edges, point is not None))
    return 0


def _materials_list(args: argparse.Namespace) -> int:
    try:
        with EngineClient(args.url, client_name="cli") as c:
            got = c.call("materials.search", {"q": ""})
    except EngineError as exc:
        _print_error("materials.list", exc, args)
        return 1
    rows = (got or {}).get("results") or []
    if args.json:
        print(json.dumps(rows, indent=1))
        return 0
    if not rows:
        print("no materials")
        return 0
    w = max(len(str(r.get("id"))) for r in rows)
    wn = max(len(str(r.get("name"))) for r in rows)
    for r in rows:
        print(f"{str(r.get('id')).ljust(w)}  {str(r.get('name')).ljust(wn)}  {r.get('kind', '-')}  "
              f"{r.get('properties', '?')} rows")
    return 0


def _study_kinds(args: argparse.Namespace) -> int:
    """trial2: `study_kinds` gave lumped a full example and motion none."""
    from .motion_cli import example_study

    try:
        with EngineClient(args.url) as client:
            got = client.call("engine.study_kinds")
    except EngineError as exc:
        _print_error("engine.study_kinds", exc, args)
        return 1
    kinds = got.get("kinds") if isinstance(got, dict) else None
    if isinstance(kinds, dict) and isinstance(kinds.get("motion"), dict) \
            and not kinds["motion"].get("example"):
        kinds["motion"] = {**kinds["motion"], "example": example_study(),
                           "how": "joints come from geometry; `anvil motion --help` walks "
                                  "the whole flow, and `anvil motion run` runs it"}
    if args.json:
        print(json.dumps(got))
        return 0
    for name, k in (kinds or {}).items():
        print(f"== {name}\n{k.get('doc', '')}")
        if k.get("how"):
            print(k["how"])
        if k.get("example"):
            print("example:\n" + json.dumps(k["example"], indent=1))
        print()
    _print_blocks(got.get("blocks") if isinstance(got, dict) else None)
    _print_interfaces(got.get("interfaces") if isinstance(got, dict) else None)
    if isinstance(got, dict) and got.get("note"):
        print(got["note"])
    return 0


def _print_blocks(engine_blocks: Any) -> None:
    """Blocks are not study kinds, so `kinds` never showed them (trial2 concluded anvil cannot do
    topology optimisation). The engine's own "blocks" key when it has one (f8/topo-example:
    {doc, <name>: {doc, keys, limits, example}}), else the contract's examples."""
    if isinstance(engine_blocks, dict) and any(isinstance(v, dict) for v in engine_blocks.values()):
        print("== blocks on an elasticity equation (added to its pde, not a study kind)")
        if isinstance(engine_blocks.get("doc"), str):
            print(engine_blocks["doc"])
        for name, b in engine_blocks.items():
            if not isinstance(b, dict):
                continue
            print(f"  {name}: {b.get('doc', '')}")
            for k, d in (b.get("keys") or {}).items():
                print(f"      {k}: {d}")
            for lim in b.get("limits") or []:
                print(f"      limit: {lim}")
            if b.get("example"):
                print(f"      example: {b['example']}")
        print()
        return
    from .capabilities import blocks

    items = blocks()
    if not items:
        return
    print("== blocks on an elasticity equation (added to its pde, not a study kind)")
    for c in items:
        print(f"  {c['name']}: {c['title']}" + (f". {c['doc']}" if c.get("doc") else ""))
    print()


def _print_interfaces(i: Any) -> None:
    """engine.study_kinds' sibling "interfaces" key (anvil-f8's contact work): how two touching
    parts are coupled, in the engine's own words (trial2: interfaces were documented nowhere)."""
    if not isinstance(i, dict):
        return
    print("== interfaces (coupling two touching parts)")
    if i.get("doc"):
        print(i["doc"])
    for name, f in (i.get("forms") or {}).items():
        print(f"  {name}: {f.get('expr', '')}")
        if f.get("doc"):
            print(f"      {f['doc']}")
    for key, label in (("kn", "kn"), ("sign", "sign"), ("sign_check", "sign check"),
                       ("support", "support")):
        if i.get(key):
            print(f"{label}: {i[key]}")
    for lim in i.get("limits") or []:   # anvil-f8's f8/contact 43fc7a9: what does not work yet
        print(f"limit: {lim}")
    for ex in i.get("examples") or []:
        print(f"example: {ex}")
    print()


def _study_functions(args: argparse.Namespace) -> int:
    try:
        with EngineClient(args.url) as client:
            got = client.call("engine.study_functions")
    except EngineError as exc:
        if exc.code == -32601 or "not found" in str(exc):
            print("anvil: study functions: this engine is older than the function list "
                  "(engine.study_functions); `anvil --version` shows which you run",
                  file=sys.stderr)
            return 1
        _print_error("engine.study_functions", exc, args)
        return 1
    if args.json:
        print(json.dumps(got))
        return 0
    fns = got.get("functions") or {}
    width = min(max((len(k) for k in fns), default=0), 44)
    print("Functions:")
    for sig, what in fns.items():
        print(f"  {sig:<{width}}  {what}" if len(sig) <= width else f"  {sig}\n  {'':<{width}}  {what}")
    if got.get("reserved"):
        print(f"\nReserved names (not for quantities): {got['reserved']}")
    if got.get("units_in_equations"):
        print(f"\nUnits inside equations: {got['units_in_equations']}")
    return 0


# trial2 (2026-11-26): a fractional quantity priced per kg or per m was not documented.
# The example below runs as printed in tests (dev/run_help_example.py anvil_agent.cli:BOM_HELP).
BOM_HELP = """\
Prices: a bought part (anvil purchased set / purchased.set) or a workshop stock item may
carry a price {amount, currency, per, pack_qty?, breaks?, source, as_of}. per is each,
pack (with pack_qty), kg or m; for kg and m the part's qty is in that unit and may be a
fraction (0.35 kg of filament, 2.5 m of wire). source is a URL or a text such as
"receipt, local shop"; as_of is the date the price was read.

A complete worked example (it starts a new project; your workshop is not touched):

  anvil project new --name bom-demo
  anvil part add plate --material al-6061-t6
  anvil feature add plate '{"op":"sketch","id":"s1","plane":"XY",
      "shapes":[{"type":"rect","w":"100 mm","h":"50 mm"}]}'
  anvil feature add plate '{"op":"extrude","id":"e1","sketch":"s1","distance":"6 mm"}'
  # the project's own budget, groups with budgets, and two design options
  anvil call project.set_bom '{"bom": {"budget": "30 EUR",
      "groups": {"print": {"budget": "10 EUR", "label": "Printed parts"},
                 "wiring": {"label": "Wiring"}},
      "options": {"pla": {"label": "PLA"}, "petg": {"label": "PETG"}}}}'
  # lines with no options are common to every option
  anvil call purchased.set '{"items": [
      {"name": "PETG filament", "spec": "1.75 mm", "qty": 0.35, "group": "print",
       "options": ["petg"], "price": {"amount": 22, "currency": "EUR", "per": "kg",
                 "source": "https://shop.example/petg", "as_of": "2026-11-26"}},
      {"name": "PLA filament", "spec": "1.75 mm", "qty": 0.35, "group": "print",
       "options": ["pla"], "price": {"amount": 20, "currency": "EUR", "per": "kg",
                 "source": "https://shop.example/pla", "as_of": "2026-11-26"}},
      {"name": "silicone wire", "spec": "22 AWG", "qty": 2.5, "group": "wiring",
       "price": {"amount": 0.8, "currency": "EUR", "per": "m",
                 "source": "receipt, local shop", "as_of": "2026-11-26"}},
      {"name": "M3x10 screw", "qty": 12,
       "price": {"amount": 3.5, "currency": "EUR", "per": "pack", "pack_qty": 50,
                 "source": "https://shop.example/m3", "as_of": "2026-11-26"}},
      {"name": "USB cable", "qty": 1, "group": "wiring",
       "price": {"amount": 4, "currency": "USD", "per": "each",
                 "source": "https://shop.example/usb", "as_of": "2026-11-26"}}]}'
  anvil bom
  #   7.70 EUR (0.35 kg x 22;
  #   2.00 EUR (2.5 m x 0.8;
  #   3.50 EUR (1 pack(s) of 50;
  #   common to every option: 5.50 EUR, 4.00 USD
  #   option pla (PLA): 12.50 EUR, 4.00 USD
  #   option petg (PETG): 13.20 EUR, 4.00 USD
  #   budget from the project
  #  (the USD cable keeps the options from being held against the EUR budget until a
  #   dated rate is given)
  anvil bom --rate USD:EUR=0.92@2026-11-26
  #   common to every option: 5.50 EUR, 4.00 USD = 9.18 EUR at the given rate(s)
  #   option petg (PETG): 13.20 EUR, 4.00 USD = 16.88 EUR at the given rate(s)
  #   group wiring (Wiring): 2.00 EUR, 4.00 USD = 5.68 EUR at the given rate(s)
  #  (each option against the project's 30 EUR; the sum of both options' lines is no
  #   design, so it is shown but never held against a budget)
  anvil bom --option petg
  #   group print (Printed parts): 7.70 EUR
  #   budget 10.00 EUR: 2.30 left
  #  (with no priced aluminium stock in the workshop, the plate's material is listed
  #   unpriced and the totals are "at least"; priced stock would add it)

Group and option ids: 1 to 32 characters, lowercase letters, digits, "_" and "-",
starting with a letter or digit ([a-z0-9][a-z0-9_-]{0,31}); labels are free text. A line
may name one group and several options; a line with no options is common to all.

Totals are per currency; a budget is compared only when every line is in its currency
or converted with a dated rate: anvil bom --rate USD:EUR=0.92@2026-11-26. A made
part costs its material only (mass x per-kg price of matched stock); machine time is
not costed.
"""


def _print_costs(rep: dict[str, Any]) -> None:
    c = rep.get("costs") or {}
    for p in rep.get("purchased") or []:
        cost = p.get("cost")
        tail = (f"{cost['amount']:.2f} {cost['currency']} ({cost['how']}; {cost['source']}, "
                f"{cost['as_of']})" if cost else "no price")
        print(f"bought {p.get('name')!s:<24} need {p.get('qty', 1)!s:>4}  have "
              f"{p.get('on_hand', 0)!s:>4}  {p.get('status'):<5}  {tail}")
    print("\ncosts: " + c.get("scope", "")
          + (f"; option {c['option']} (common lines + {c['option']})" if c.get("option") else ""))
    if c.get("every_option_together"):
        print("  every option's lines together (options are alternatives: see each option "
              "below, or --option ID):")
    if c.get("converted"):
        cv = c["converted"]
        print(f"  all in {cv['currency']} at the given rate(s): total {cv['total']:.2f}, "
              f"still to spend {cv['to_spend']:.2f}")
    for cur, t in (c.get("by_currency") or {}).items():
        print(f"  {cur}: total {t['total']:.2f}, still to spend {t['to_spend']:.2f}"
              f"{' (at least)' if c.get('at_least') else ''}")
    if c.get("unpriced"):
        print("  unpriced: " + "; ".join(c["unpriced"]))
    def money_line(by: dict[str, Any], at_least: bool, conv: dict[str, Any] | None = None) -> str:
        if not by:
            return "nothing priced"
        text = ", ".join(f"{t['total']:.2f} {cur}" for cur, t in by.items())
        if conv:
            text += f" = {conv['total']:.2f} {conv['currency']} at the given rate(s)"
        return text + (" (at least)" if at_least else "")

    def budget_line(b: dict[str, Any] | None) -> str:
        if not b:
            return ""
        if not b.get("compared"):
            return f"; budget {b['amount']:.2f} {b['currency']}: not compared, {b['why']}"
        side = "left" if b["left"] >= 0 else "over budget"
        return f"; budget {b['amount']:.2f} {b['currency']}: {abs(b['left']):.2f} {side}"

    for gid, g in (c.get("groups") or {}).items():
        print(f"  group {gid}{' (' + g['label'] + ')' if g.get('label') else ''}: "
              f"{money_line(g['by_currency'], g['at_least'], g.get('converted'))}"
              f"{budget_line(g.get('budget'))}")
    if c.get("options"):
        print(f"  common to every option: "
              f"{money_line(c['common']['by_currency'], False, c['common'].get('converted'))}")
        for oid, o in c["options"].items():
            print(f"  option {oid}{' (' + o['label'] + ')' if o.get('label') else ''}: "
                  f"{money_line(o['by_currency'], o['at_least'], o.get('converted'))}"
                  f"{budget_line(o.get('budget'))}")
    if c.get("budget_from") and (c.get("groups") or c.get("options")
                                 or c.get("budget_from") == "project"):
        print(f"  budget from the {c['budget_from']}")   # only when a bom block makes it a choice
    b = c.get("budget")
    if b and b.get("compared"):
        side = "left" if b["left"] >= 0 else "over budget"
        print(f"  budget {b['amount']:.2f} {b['currency']}: {abs(b['left']):.2f} {side}"
              f"{' (at most: some lines are unpriced)' if c.get('at_least') else ''}")
        for r in b.get("rates") or []:
            print(f"    rate {r['from']}->{r['to']} {r['rate']} as of {r['as_of']}")
    elif b:
        print(f"  budget {b['amount']:.2f} {b['currency']}: not compared, {b['why']}")


KINDS_HELP = """\
Contact between parts is not a study kind: it is an interface on a field equation
(thermal contact conductance, or elastic contact that holds or may separate). The
engine documents the forms, the penalty stiffness kn, the sign check and support;
`anvil study kinds` prints them, and the shrink-fit example uses both forms.

A complete worked example (reading only; nothing is solved):

  anvil study kinds
  #   == interfaces (coupling two touching parts)
  #   one-sided: kn*min(dot(u_other - u, n) - delta, 0)*n
  #   kn: kn is a penalty stiffness
  anvil examples
  #   shrink-fit
  anvil examples show shrink-fit --study shrink-fit-spin
  #   "id": "shrink-fit-spin",
"""

EXAMPLES_HELP = """\
`open` replaces the engine's open project with the copy; it refuses if that project has
unsaved changes, unless --force.

A complete worked example:

  anvil examples
  #   eddy-disc  braking torque of a rotating disc under a magnet pole
  anvil examples show eddy-disc
  #   "id": "eddy-disc-torque",
  # open replaces the engine's project: save yours first (open refuses otherwise)
  anvil project save --path my-work.anvil.json
  anvil examples open eddy-disc --to my-examples
  #   opened a copy of eddy-disc
  anvil study list
  #   eddy-disc-torque

Ask can read the examples too ("compare my study with the eddy-disc example").
"""


def _examples(args: argparse.Namespace) -> int:
    from .examples import (ExampleError, copy_to, example_study, expected_short, list_examples,
                           unsaved_changes)

    try:
        if args.action == "list":
            items = list_examples()
            if args.json:
                print(json.dumps(items))
            else:
                w = max((len(e["name"]) for e in items), default=0)
                notes = []
                for e in items:
                    summ = e["summary"] if len(e["summary"]) <= 100 else e["summary"][:97].rstrip() + "..."
                    print(f"{e['name']:<{w}}  {summ}")
                    for st in e["studies"]:
                        # the cost next to the id, where it is seen; the question shortened
                        # (`anvil examples show` has it whole)
                        cost = expected_short(st.get("expected"))
                        q = str(st.get("question") or "")
                        q = q if len(q) <= 90 else q[:87].rstrip() + "..."
                        print(f"{'':<{w}}    {st['id']}" + (f" [{cost}]" if cost else "")
                              + (f": {q}" if q else ""))
                        if (st.get("expected") or {}).get("note"):
                            notes.append(f"* {st['id']}: {st['expected']['note']}")
                for n in notes:
                    print(n)
            return 0
        if not args.name:
            print(f"anvil: examples {args.action}: name an example (anvil examples lists them)",
                  file=sys.stderr)
            return 2
        if args.action == "show":
            got = example_study(args.name, args.study)
            print(json.dumps(got if args.json else got["study"], indent=None if args.json else 2))
            return 0
        with EngineClient(args.url) as client:
            if unsaved_changes(client.call("project.get") or {}) and not args.force:
                print("anvil: examples open: the engine's open project has unsaved changes; "
                      "save it (anvil project save) or pass --force to drop them",
                      file=sys.stderr)
                return 1
            dest = copy_to(args.name, Path(args.to).expanduser().resolve())
            client.call("project.open", {"path": str(dest / f"{args.name}.anvil.json")})
        print(f"opened a copy of {args.name} at {dest} (the installed example is unchanged)")
        return 0
    except ExampleError as exc:
        print(f"anvil: examples: {exc}", file=sys.stderr)
        return 2
    except EngineError as exc:
        _print_error("examples open", exc, args)
        return 1


def _print_error(method: str, exc: EngineError, args: argparse.Namespace) -> None:
    """The message always; details only when they say more than the kind.

    trial2 (t2-mech, 2026-11-26) drove the CLI from Python reading stdout and saw only
    {"kind": "geometry"}: the message went to stderr and stdout stayed empty. With --json
    the error is now JSON on stdout too, so a script gets the message with the kind.
    """
    print(f"anvil: {method}: {exc.kind} error: {exc}", file=sys.stderr)
    data = exc.data
    extra = data if not (isinstance(data, dict) and set(data) <= {"kind"}) else None
    if extra is not None:
        print(json.dumps(extra, indent=2), file=sys.stderr)
    if getattr(args, "json", False):
        err: dict[str, Any] = {"method": method, "kind": exc.kind, "message": str(exc)}
        if extra is not None:
            err["data"] = extra
        print(json.dumps({"error": err}))


def _surface(result: Any) -> None:
    """Every warning and note an engine reply carries, as a line on stderr.

    trial2 (t2-act, 2026-11-26): project.open's "study sidecar ... is missing" warning
    was in the reply but at the end of a JSON dump led by the whole document, so the
    open looked silent. The JSON keeps them; stderr says them in words.
    """
    if not isinstance(result, dict):
        return
    for key, word in (("warnings", "warning"), ("notes", "note")):
        for w in result.get(key) or []:
            if isinstance(w, dict):
                where = w.get("where")
                text = w.get("message") or w.get("text") or json.dumps(w)
                print(f"anvil: {word}: {where + ': ' if where else ''}{text}", file=sys.stderr)
            else:
                print(f"anvil: {word}: {w}", file=sys.stderr)


def busy_text(b: dict[str, Any]) -> str:
    """`anvil study status` in words. From r87 (f8/topo-v2) solves run one at a time per engine:
    "running" is the one solving and "queued" the rest; an older engine lists only "solving"."""
    out = []
    run = b.get("running")
    if isinstance(run, dict) and run.get("id"):
        sec = run.get("seconds")
        since = f" for {int(sec) // 60}:{int(sec) % 60:02d}" if isinstance(sec, (int, float)) else ""
        out.append(f"running: {run['id']}{since}")
        if b.get("queued"):
            queued = [q for q in b["queued"] if q != run["id"]]
            if queued:
                out.append("queued: " + ", ".join(map(str, queued)))
    elif b.get("solving"):
        out.append("solving: " + ", ".join(map(str, b["solving"])))
    if b.get("sweeps"):
        out.append("sweeps: " + ", ".join(map(str, b["sweeps"])))
    if not out:
        out.append("nothing running")
    if b.get("project"):
        out.append(f"project: {b['project']}")
    return "\n".join(out)


def _emit(result: Any, method: str, raw: bool) -> None:
    if raw:
        print(json.dumps(result, separators=(",", ":")))
    else:
        print(json.dumps(summarize(method, result), indent=2, ensure_ascii=False))


def _study_patch(args: argparse.Namespace) -> int:
    from .jsonpatch import PatchError, apply_patch

    try:
        patch = _parse_json_arg(args.patch, "patch")
    except (_UsageError, OSError) as exc:
        print(f"anvil: error: {exc}", file=sys.stderr)
        return 2
    if isinstance(patch, dict):
        patch = (patch.get("proposal") or patch).get("patch")
    if not isinstance(patch, list):
        print("anvil: error: no patch ops found", file=sys.stderr)
        return 2
    try:
        with EngineClient(args.url) as client:
            got = client.call("study.get", {"id": args.id})
            # The engine replies {study: <doc>}; patches are relative to the doc.
            study = got["study"] if isinstance(got, dict) and "study" in got else got
            new = apply_patch(study, patch)
            if new.get("id") != args.id:
                print("anvil: error: the patch changes the study id", file=sys.stderr)
                return 1
            if not args.dry_run:
                client.call("study.put", {"study": new})
    except PatchError as exc:
        print(f"anvil: study patch: {exc} (study unchanged)", file=sys.stderr)
        return 1
    except EngineError as exc:
        print(f"anvil: study patch: {exc.kind} error: {exc}", file=sys.stderr)
        return 1
    _emit(new, "study.get", args.json)
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = _build_parser()
    try:
        args = parser.parse_args(argv)
    except _UsageError as exc:
        print(f"anvil: error: {exc}", file=sys.stderr)
        return 2

    def log(message: str) -> None:
        # --json means machine-readable: progress lines are off (on stderr, but agent shells
        # often merge the streams; exo-trial M24). -v brings them back.
        if not args.quiet and not (getattr(args, "json", False)
                                   and not getattr(args, "verbose", False)):
            print(message, file=sys.stderr, flush=True)

    # The engine broadcasts progress to every client (the app needs it). A command prints
    # only progress for what it asked about; other clients' shows with -v, marked as such
    # (exo-trial batch 7: a `study put` showed someone else's solve).
    mine: set[str] = set()

    sent: set[int] = set()   # filled with the client's sent request ids once connected

    def foreign(method: str, params: dict[str, Any]) -> bool:
        if not method.startswith(("study.progress", "study.done", "study.sweep_")):
            return False
        if "request_id" in params:            # engines with request ids: exact
            return params.get("request_id") not in sent
        return bool(mine) and str(params.get("id", "")) not in mine  # older: by study id

    def on_notify(method: str, params: dict[str, Any]) -> None:
        if foreign(method, params):
            if args.verbose:
                log(f"<- (another client) {method} {params.get('id', '')}: "
                    f"{params.get('message', params.get('status', ''))}")
            return
        if method == "study.progress":
            frac = params.get("fraction")
            pct = f"{100 * frac:5.1f}%" if isinstance(frac, (int, float)) else "     "
            log(f"[{pct}] {params.get('id', '')}: {params.get('message', '')}")
        elif method == "study.done":
            log(f"[done ] {params.get('id', '')}: {params.get('status', '')}")
        elif args.verbose:
            log(f"<- {method} {json.dumps(params)}")

    if args.group == "examples":
        return _examples(args)
    if args.group == "motion":
        from .motion_cli import main as motion_main

        return motion_main(args)
    if args.group == "mcp":
        from .mcp_server import serve_stdio

        return serve_stdio(args.url)
    if args.group in ("ask", "research"):
        from .ask import run_ask, run_research

        if args.group == "ask":
            return run_ask(args.question, url=args.url, project=args.project, model=args.model,
                           max_turns=args.max_turns, transcript=args.transcript,
                           json_out=args.json, log=log, hide_studies=args.hide_study,
                           audience=args.audience)
        return run_research(args.question, url=args.url, model=args.model,
                            max_turns=args.max_turns, transcript=args.transcript,
                            study=args.study, json_out=args.json, log=log)
    if args.group == "bom":
        from .bom import match
        from .costs import CostError, parse_rate, totals

        try:
            rates = [parse_rate(r) for r in args.rate or []]
            with EngineClient(args.url) as client:
                if args.option:
                    # Design options are contract r83: an older engine has none to choose.
                    from .contract_status import revision

                    try:
                        hello = client.call("engine.hello", {"client": "cli"}) or {}
                    except EngineError:
                        hello = {}  # an engine without engine.hello is older still
                    rev = revision(hello.get("contract"))
                    if rev is None or rev < 83:
                        print("anvil: bom: --option needs design options (contract r83), not in "
                              f"your installed engine ({'r' + str(rev) if rev else 'older'}); "
                              "update anvil to use them", file=sys.stderr)
                        return 2
                profile = (client.call("workshop.get") or {}).get("profile")
                rep = match(client.call("geometry.bom") or {}, profile)
                doc = (client.call("project.get") or {}).get("document") or {}
            # r83: the project's bom block and part tags live in the project document
            # (geometry.bom carries the purchased items' tags only).
            tags = {str(p.get("id")): p.get("bom") or {} for p in doc.get("parts") or []}
            rep["costs"] = totals(rep, profile, rates, project_bom=doc.get("bom"),
                                  part_tags=tags, option=args.option)
        except CostError as exc:
            print(f"anvil: bom: {exc}", file=sys.stderr)
            return 2
        except EngineError as exc:
            print(f"anvil: bom: {exc}", file=sys.stderr)
            return 1
        if args.json:
            print(json.dumps(rep))
        else:
            for r in rep["parts"]:
                caps = ", ".join(f"{c['capability']}->{'/'.join(c['machines']) or 'NONE'}"
                                 for c in r["capabilities"])
                print(f"{r['part']:<16} {r['material'] or '?':<14} {r['mass_kg']!s:>10} kg  "
                      f"stock {r['stock']:<5} need {'x'.join(str(d) for d in r['stock_needed_mm'])} "
                      f"mm  {caps}")
            _print_costs(rep)
            for b in rep["purchased"]:
                print(f"bought: {b.get('name')} x{b.get('qty', 1)}: {b['status']} "
                      f"(on hand {b['on_hand']})")
            for g in rep["gaps"]:
                print(f"GAP: {g['need']}: {g['why']}")
        return 0
    if args.group == "sweep":
        from .sweep import SweepError, sweep

        def point(p: dict[str, Any]) -> None:
            outs = ", ".join(f"{k}={v['value']:.4g}" for k, v in (p.get("outputs") or {}).items())
            what = "baseline" if p["param"] is None else f"{p['param']}={p['value']}"
            log(f"[{p['k']}] {what}: {p.get('status')} {outs}")

        def start(st: dict[str, Any]) -> None:
            what = "baseline" if st["param"] is None else f"{st['param']}={st['value']}"
            eta = f", about {st['eta_s']} s left" if st.get("eta_s") is not None else ""
            log(f"solve {st['k'] + 1}/{st['n']}: {what} ({st['elapsed_s']} s so far{eta})")

        import time as _time

        shown = {"t": 0.0}

        def progress(method: str, params: dict[str, Any]) -> None:
            # Inside one solve: the engine's own fraction, at most every 5 s.
            if method == "study.progress" and _time.monotonic() - shown["t"] >= 5:
                shown["t"] = _time.monotonic()
                frac = params.get("fraction")
                pct = f"{100 * float(frac):.0f}%" if isinstance(frac, (int, float)) else ""
                log(f"    {pct} {params.get('message', '')}".rstrip())

        try:
            with EngineClient(args.url, on_notify=progress) as client:
                if args.grid:
                    from .sweep import grid_sweep

                    rep = grid_sweep(client, args.study, args.param, outputs=args.output,
                                     workers=args.workers, on_start=start)
                else:
                    rep = sweep(client, args.study, args.param, outputs=args.output,
                                keep=args.keep, on_point=point, on_start=start,
                                workers=args.workers)
        except (SweepError, EngineError) as exc:
            print(f"anvil: sweep: {exc}", file=sys.stderr)
            return 1
        if args.json:
            print(json.dumps(rep))
        else:
            from .sweep import render_table

            for row in rep["summary"]:
                print(row["text"])
                for prm, sw in sorted((row.get("swing_by_param") or {}).items(),
                                      key=lambda x: -x[1]):
                    print(f"    {prm:<16} swing {sw:.4g} {row['unit']}")
                if row.get("table"):
                    print(render_table(row))
            unchecked = [p for p in rep["points"] if p.get("note")]
            if unchecked:
                print(f"{len(unchecked)} point(s) not convergence-checked (inherited from the "
                      "checked ones); check one before relying on it alone")
        bad = [p for p in rep["points"] if p.get("status") not in ("ok",)]
        if bad:
            log(f"anvil: sweep: {len(bad)} of {len(rep['points'])} variants not ok: "
                + ", ".join(f"[{p['k']}] {p.get('status')}" for p in bad))
        return 0
    if args.group == "eval":
        from .evaluate import run_eval

        return run_eval(only=args.only, jobs=args.jobs, model=args.model, out_dir=args.out,
                        json_out=args.json, log=log, engine_rev=args.engine_rev or None,
                        engine_cap_mb=args.engine_cap_mb or None, repeat=args.repeat,
                        contract=args.contract)
    if args.group == "part" and getattr(args, "part_list", False):
        return _part_list(args)
    if args.group == "part" and getattr(args, "part_edges", False):
        return _part_edges(args)
    if args.group == "materials" and getattr(args, "materials_list", False):
        return _materials_list(args)
    if args.group == "study" and getattr(args, "study_kinds", False):
        return _study_kinds(args)
    if args.group == "study" and getattr(args, "study_functions", False):
        return _study_functions(args)
    if args.group == "feature" and getattr(args, "feature_ops", False):
        return _feature_ops(args)
    if args.group == "engine" and getattr(args, "lifecycle", None):
        return _engine_lifecycle(args, log)
    if args.group == "desktop":
        from .desktop import DesktopError, resolve_ports, run as run_desktop

        try:
            ep, ap = resolve_ports(args.engine_port, args.agent_port)
            return run_desktop(vd=args.vd, dry_run=args.dry_run, log=log,
                               engine_port=ep, agent_port=ap, attach_any=args.attach_any)
        except DesktopError as exc:
            print(f"anvil: desktop: {exc}", file=sys.stderr)
            return 1
    if args.group == "advise":
        from .ask import run_advise

        return run_advise(args.need, url=args.url, model=args.model, max_turns=args.max_turns,
                          transcript=args.transcript, context=args.context, json_out=args.json,
                          log=log)
    if args.group == "serve":
        from .service import serve

        return serve(args.host, args.port, engine_url=args.url, log=log)

    if getattr(args, "method", None) == "study.patch":
        return _study_patch(args)

    try:
        if args.group == "call":
            method_name = args.method_name
            params = _parse_json_arg(args.params, "params") if args.params else {}
        else:
            method_name = args.method
            params = build_params(BY_NAME[method_name], args)
        params = absolutize_paths(params)
        mine.update(_ids_of_interest(params))
    except (_UsageError, OSError) as exc:
        print(f"anvil: error: {exc}", file=sys.stderr)
        return 2

    if method_name == "study.validate" and args.group != "call":
        doc = _study_document(str(params.get("id", "")))
        if doc is not None:
            return _validate_document(args, doc, str(params.get("id", "")))

    try:
        with EngineClient(args.url, on_notify=on_notify) as client:
            sent = client.sent_ids  # noqa: F841 - read by foreign() through the closure
            if method_name == "study.solve" and not getattr(args, "no_wait", False):
                from .client import solve_stall_s

                log(f"anvil: waiting while the solve progresses; it gives up only after "
                    f"{solve_stall_s() / 60:.0f} min with no progress, and the solve keeps running "
                    "(ANVIL_SOLVE_STALL_S changes it)")
                result = client.solve(params["id"])
                method_name = "study.result"
            elif method_name == "study.result":
                from .client import result_now

                result = result_now(client, params["id"], wait=getattr(args, "wait", False))
                nr = result.get("newer_run") if isinstance(result, dict) else None
                if nr:   # up front, before any of the result (trial2: an old result read as new)
                    print(f"anvil: NOTE: {nr['note']}", file=sys.stderr)
            else:
                result = client.call(method_name, params)
                if method_name == "study.validate":
                    from .lint import with_lint

                    got = client.call("study.get", {"id": params["id"]})
                    result = with_lint(result, got.get("study", got))
    except EngineError as exc:
        _print_error(method_name, exc, args)
        return 1
    if method_name == "study.result" and isinstance(result, dict) and \
            (getattr(args, "output", None) or not (args.json or getattr(args, "series", False))):
        from .result_view import OutputError, evaluate, line, summarize_result

        if getattr(args, "output", None):
            try:
                picked = [evaluate(e, result) for e in args.output]
            except OutputError as exc:
                print(f"anvil: {exc}", file=sys.stderr)
                return 2
            print(json.dumps(picked) if args.json else "\n".join(map(line, picked)))
        else:
            print(json.dumps(summarize_result(result), indent=2, ensure_ascii=False))
    elif method_name == "engine.busy" and isinstance(result, dict) and not args.json:
        print(busy_text(result))
    else:
        _emit(result, method_name, args.json)
    _surface(result)
    if method_name == "study.result" and isinstance(result, dict):
        if not args.json:
            # engine 05d8d9a: how each equation converged, one line each (full fields in --json)
            from .solver_view import lines as solver_lines

            for ln in solver_lines(result):
                print(f"anvil: solver: {ln}", file=sys.stderr)
        if result.get("status") not in (None, "ok"):
            log(f"anvil: study status is {result.get('status')!r}; see checks")
    return 0
