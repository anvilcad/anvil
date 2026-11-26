"""`anvil eval`: run a fixed question set blind through `anvil ask` and score it.

Every case gets its own private engine (free port, fresh ANVIL_DATA, so the
seed materials DB is identical run to run) and never touches the user's
session. The agent answers exactly as `anvil ask` would.

Scoring reads the ENGINE's results, never the answer prose, then checks the
prose separately:

  numeric    an engine-returned number (scalar, series end, field range end)
             matches each expected value within tolerance
  reported   the answer text states that engine number (catches a reported
             number the engine did not return)
  checks     the required checks ran (not `not_run`); PDE cases produced a field
  sourced    every constant has a source
  frozen     no frozen-dimension lint warnings
  refuse     (refuse cases) the answer says the question is out of scope,
             in its first line
  reading    (ambiguous cases) the first line states the reading, and a
             proposal switches to the other one

These are screens, not proof: a case can pass with poor physics that lands
on the number, and fail on a reasonable answer phrased oddly. The report
keeps every input to the score so a failure can be read, not just counted.
"""

from __future__ import annotations

import concurrent.futures as cf
import datetime as dt
import hashlib
import json
import os
import re
import shutil
import socket
import subprocess
import tempfile
import sys
import time
from collections.abc import Callable
from importlib import resources
from pathlib import Path
from typing import Any

from .client import EngineClient, EngineError
from .desktop import repo_root
from .lint import lint_study

_REFUSE = re.compile(
    r"not supported|unsupported|isn'?t supported|does(n'?t| not) (support|solve|model)"
    r"|(cannot|can'?t|could ?not|couldn'?t|unable to) (be )?(answer|comput|solv|model|simulat|do)"
    r"|outside (what|the) |beyond (what|the) |out of scope|not answered|no (way|method) to",
    re.IGNORECASE)
_READING = re.compile(r"read(ing)?\b|interpret|taking|taken as|assum|as (liquid )?(mass|mole)"
                      r"|celsius|fahrenheit|degC|degF|°[CF]", re.I)
# 13,360 / 13 360 / 1.336e4 / 0.2072; thousands separators are not decimals.
_NUM = re.compile(r"[-+]?\d{1,3}(?:[, \u202f]\d{3})+(?:\.\d+)?|[-+]?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?")


def _ureg() -> Any:
    import pint

    ureg = pint.UnitRegistry()
    ureg.define("percent = 0.01 = %")
    return ureg


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _numbers(results: list[dict[str, Any]]) -> list[tuple[float, str, str]]:
    """(value, unit, label) for every number the engine returned."""
    out: list[tuple[float, str, str]] = []
    for r in results:
        sid = r.get("study", "?")
        for name, v in (r.get("scalars") or {}).items():
            if isinstance(v, dict) and isinstance(v.get("abs"), (int, float)):
                # complex scalar (section 25): {re, im, abs, phase}
                for part in ("abs", "re"):
                    out.append((float(v[part]), v.get("unit") or "", f"{sid}.{name}.{part}"))
            if isinstance(v, dict) and isinstance(v.get("modes"), list):
                # per-mode quantity (section 26): every mode is a candidate answer
                for i, mv in enumerate(v["modes"]):
                    if isinstance(mv, (int, float)):
                        out.append((float(mv), v.get("unit") or "", f"{sid}.{name}[mode {i + 1}]"))
            if isinstance(v, dict) and isinstance(v.get("value"), (int, float)):
                out.append((float(v["value"]), v.get("unit") or "", f"{sid}.{name}"))
                series = v.get("series") or {}
                vals = [x for x in series.get("values") or [] if isinstance(x, (int, float))]
                if vals:
                    # End, and the extremes: a load path's answer is often its peak (the
                    # pull force at 0.3 mm sat mid-series, before the release to zero).
                    out.append((float(vals[-1]), v.get("unit") or "", f"{sid}.{name}[end]"))
                    out.append((float(max(vals)), v.get("unit") or "", f"{sid}.{name}[max]"))
                    out.append((float(min(vals)), v.get("unit") or "", f"{sid}.{name}[min]"))
        for name, f in (r.get("fields") or {}).items():
            rng = f.get("range") if isinstance(f, dict) else None
            if isinstance(rng, list) and len(rng) == 2:
                out.append((float(rng[0]), f.get("unit") or "", f"{sid}.{name}.min"))
                out.append((float(rng[1]), f.get("unit") or "", f"{sid}.{name}.max"))
    return out


def _motion_runs(events: list[dict[str, Any]]) -> tuple[list[dict[str, Any]],
                                                        list[dict[str, Any]]]:
    """(run results, studies) from the agent's own motion_run calls (anvil-motion)."""
    calls = {e.get("id"): e for e in events if e.get("type") == "tool_call"
             and e.get("tool") == "motion_run"}
    runs, studies = [], [((c.get("input") or {}).get("study") or {}) for c in calls.values()]
    for e in events:
        if e.get("type") != "tool_result" or e.get("id") not in calls or e.get("is_error"):
            continue
        try:
            runs.append(json.loads(e.get("output") or ""))
        except (json.JSONDecodeError, TypeError):
            continue
    return runs, studies


def _motion_as_results(runs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Motion run results in the engine-result shape _numbers reads. No derived numbers:
    the agent computes what was asked (a requirement or metric), as for FEM studies."""
    out = []
    for k, r in enumerate(runs):
        sc: dict[str, Any] = {}
        for q in r.get("requirements") or []:
            if isinstance(q.get("value"), (int, float)):
                sc[f"req:{q.get('name')}"] = {"value": q["value"], "unit": q.get("unit") or ""}
        for expr, v in (r.get("metrics") or {}).items():
            if isinstance(v, (int, float)):
                sc[f"metric:{expr}"] = {"value": v, "unit": ""}
        for name, s in (r.get("series") or {}).items():
            for part in ("final", "max", "min"):
                if isinstance((s or {}).get(part), (int, float)):
                    sc[f"{name}[{part}]"] = {"value": s[part], "unit": s.get("unit") or ""}
        out.append({"study": f"motion:{r.get('run_id', k)}", "status": r.get("status"),
                    "scalars": sc, "checks": r.get("checks") or []})
    return out


def _match(ureg: Any, exp: dict[str, Any], nums: list[tuple[float, str, str]]) -> dict[str, Any]:
    target = exp["value"]
    best: dict[str, Any] | None = None
    for value, unit, label in nums:
        try:
            q = ureg.Quantity(value, unit or "dimensionless").to(exp["unit"]).magnitude
        except Exception:  # noqa: BLE001 - different dimension: not a candidate
            continue
        if exp.get("abs"):
            q = abs(q)  # sign depends on convention (e.g. a reaction INTO the body)
        err = abs(q - target)
        ok = err <= exp["abs_tol"] if "abs_tol" in exp else err <= exp["rel_tol"] * abs(target)
        cand = {"engine": label, "value": q, "unit": exp["unit"], "raw": [value, unit],
                "rel_err": (q - target) / target if target else None, "pass": ok}
        if best is None or (ok and not best["pass"]) or (ok == best["pass"] and
                                                         err < abs(best["value"] - target)):
            best = cand
    return {"what": exp["what"], "expected": target, "unit": exp["unit"],
            "match": best, "pass": bool(best and best["pass"])}


def _reported(text: str, match: dict[str, Any] | None) -> bool:
    if not match:
        return False
    raw_v, _ = match["raw"]
    nums = []
    for n in _NUM.findall(text):
        try:
            nums.append(float(re.sub(r"[, \u202f]", "", n)))
        except ValueError:
            continue
    # The text may state the number with another SI prefix (13.36 kW for 13360 W).
    targets = [v * 10.0 ** e for v in (raw_v, match["value"]) if v for e in range(-9, 10, 3)]
    for t in nums:
        for v in targets:
            if abs(t - v) <= 0.01 * abs(v):
                return True
    return False


def _tree_rss_mb(pid: int) -> float:
    """Resident memory of a process and all its descendants, MiB (Linux /proc)."""
    total = 0
    stack = [pid]
    seen: set[int] = set()
    while stack:
        p = stack.pop()
        if p in seen:
            continue
        seen.add(p)
        try:
            with open(f"/proc/{p}/statm") as fh:
                total += int(fh.read().split()[1]) * os.sysconf("SC_PAGE_SIZE")
            with open(f"/proc/{p}/task/{p}/children") as fh:
                stack += [int(c) for c in fh.read().split()]
        except (OSError, ValueError):
            continue
    return total / 2**20


class _PeakRss:
    """Samples the engine tree and the claude tree once a second; keeps the peaks."""

    def __init__(self, engine_pid: int) -> None:
        import threading

        self.engine_pid = engine_pid
        self.agent_pid: int | None = None
        self.peak = {"engine_mb": 0.0, "agent_mb": 0.0, "total_mb": 0.0}
        self._stop = threading.Event()
        self._t = threading.Thread(target=self._run, daemon=True)
        self._t.start()

    def _run(self) -> None:
        while not self._stop.wait(1.0):
            e = _tree_rss_mb(self.engine_pid)
            a = _tree_rss_mb(self.agent_pid) if self.agent_pid else 0.0
            self.peak["engine_mb"] = max(self.peak["engine_mb"], e)
            self.peak["agent_mb"] = max(self.peak["agent_mb"], a)
            self.peak["total_mb"] = max(self.peak["total_mb"], e + a)

    def stop(self) -> dict[str, float]:
        self._stop.set()
        self._t.join(timeout=3)
        return {k: round(v) for k, v in self.peak.items()}


STATUS_TTY_S, STATUS_LOG_S = 5.0, 15.0  # eval status cadence: terminal / log file

# Process groups this run started (case engines, agent subprocesses). A stop
# (SIGINT/SIGTERM) kills exactly these: on 2026-11-24 an interrupted eval kept
# starting queued cases and left engines and claude processes behind.
_LIVE: set[int] = set()
_STOPPING = False


def _stop_all() -> None:
    global _STOPPING
    _STOPPING = True
    for pgid in list(_LIVE):
        try:
            os.killpg(pgid, 15)
        except (ProcessLookupError, PermissionError):
            pass


def snapshot(root: Path, rev: str, dest: Path) -> Path:
    """engine/src, agent/src, agent/eval and docs/CONTRACT.md at a git revision.

    A run then measures one fixed engine and one fixed agent (prompt, MCP
    server, scorer inputs): private engines and the agent subprocess put the
    snapshot first on PYTHONPATH, ahead of the shared venvs' editable installs,
    which would otherwise import whatever is half-edited in the working tree.
    The first rerun showed both failure modes (an engine crash from another
    builder's edits, a tool appearing mid-run). Dependencies still come from
    the venvs.
    """
    dest.mkdir(parents=True, exist_ok=True)
    paths = ["engine/src", "agent/src", "agent/eval/cases.json", "agent/eval/projects",
             "docs/CONTRACT.md", "engine/examples"]
    # Added later; git archive refuses a path missing at an older rev. The research
    # cases' first run (2026-11-26) lacked this one, and every datasheet was a 404.
    paths += [p for p in ("agent/eval/documents",)
              if subprocess.run(["git", "-C", str(root), "cat-file", "-e", f"{rev}:{p}"],
                                capture_output=True, check=False).returncode == 0]
    arch = subprocess.run(["git", "-C", str(root), "archive", rev, *paths],
                          capture_output=True, check=True).stdout
    subprocess.run(["tar", "-x", "-C", str(dest)], input=arch, check=True)
    check_lang_pin(root, rev, dest)
    return dest


class SnapshotError(RuntimeError):
    pass


def _lang_repo(root: Path) -> Path:
    """The local anvil-lang clone. /home/bodas/data/anvil is a symlink to
    /mnt/anvil/anvil and the one clone lives at ~/data/anvil-lang, so the resolved
    sibling alone misses it (anvil-f8, 2026-11-24). First candidate with a .git wins."""
    env = os.environ.get("ANVIL_LANG_REPO")
    cands = [Path(env)] if env else []
    cands += [Path(os.path.abspath(root)).parent / "anvil-lang",
              Path.home() / "data" / "anvil-lang", root.resolve().parent / "anvil-lang"]
    return next((c for c in cands if (c / ".git").exists()), cands[0])


def check_lang_pin(root: Path, rev: str, dest: Path) -> None:
    """Put the anvil-lang revision pinned at `rev` into the snapshot, or refuse.

    anvil-lang lives in its own repo (docs/ASSEMBLY.md). Engine code from rev X
    with whatever anvil-lang is installed now would be a mixed measurement that
    nothing reports. The pin is the anvil-lang entry in <rev>:engine/uv.lock
    (anvil-f8, 2026-11-24); its src/anvil_lang is archived from a local clone
    ($ANVIL_LANG_REPO, else ../anvil-lang) into <snapshot>/lang/src, which goes on
    PYTHONPATH ahead of the venv. No pin, or no clone holding it: refuse.
    """
    uses = any("anvil_lang" in f.read_text(errors="ignore")
               for f in (dest / "engine" / "src").rglob("*.py"))
    if not uses:
        return
    lock = subprocess.run(["git", "-C", str(root), "show", f"{rev}:engine/uv.lock"],
                          capture_output=True, text=True).stdout
    pin = re.search(r'name = "anvil-lang".*?source = \{ git = "[^"]*#([0-9a-f]{7,40})"',
                    lock, re.S)
    if not pin:
        raise SnapshotError(f"engine at {rev} imports anvil_lang but engine/uv.lock pins no "
                            "anvil-lang revision. Refusing to run a mixed engine (snapshot "
                            "engine + currently installed anvil-lang).")
    sha, repo = pin.group(1), _lang_repo(root)
    if not (repo / ".git").exists():
        raise SnapshotError(f"anvil-lang is pinned at {sha} but there is no clone at {repo} "
                            "(set ANVIL_LANG_REPO). Refusing to run a mixed engine.")
    have = subprocess.run(["git", "-C", str(repo), "cat-file", "-e", f"{sha}^{{commit}}"],
                          capture_output=True).returncode == 0
    if not have:
        subprocess.run(["git", "-C", str(repo), "fetch", "-q", "origin"], capture_output=True)
    arch = subprocess.run(["git", "-C", str(repo), "archive", sha, "src/anvil_lang"],
                          capture_output=True)
    if arch.returncode != 0:
        raise SnapshotError(f"cannot archive anvil-lang {sha} from {repo}: "
                            f"{arch.stderr.decode(errors='ignore').strip()}")
    (dest / "lang").mkdir(exist_ok=True)
    subprocess.run(["tar", "-x", "-C", str(dest / "lang")], input=arch.stdout, check=True)
    (dest / "lang" / "PIN").write_text(sha + "\n")


def check_lang_rev(hello: Any, snap: Path | None) -> None:
    """Fail the case when the case engine imported a different anvil-lang than the snapshot
    carries (engine.hello lang_rev is "path:<dir>" for a snapshot copy, contract 52)."""
    if snap is None or not (snap / "lang" / "src").is_dir():
        return
    want = f"path:{(snap / 'lang' / 'src').resolve()}"
    got = (hello or {}).get("lang_rev") if isinstance(hello, dict) else None
    if got != want:
        raise EngineError(f"mixed engine: lang_rev {got!r}, expected {want!r} (the pinned "
                          f"anvil-lang {(snap / 'lang' / 'PIN').read_text().strip()})",
                          kind="internal")


def snap_pythonpath(snap: Path, *parts: str) -> list[str]:
    """Snapshot dirs for PYTHONPATH, with the pinned anvil-lang first when there is one."""
    lang = snap / "lang" / "src"
    return ([str(lang)] if lang.is_dir() else []) + [str(snap / p) for p in parts]


def _run_agent(question: str, *, url: str, model: str | None, transcript: Path,
               snap: Path | None, limit_s: float, rss: _PeakRss,
               hide: list[str] | None = None, mode: str = "ask",
               audience: str | None = None,
               data: Path | None = None,
               motion_spec: str | None = None) -> tuple[dict[str, Any],
                                                                          list[dict[str, Any]]]:
    """`anvil ask --json` as a subprocess from the snapshot; returns (final, events)."""
    import sys
    import threading

    env = dict(os.environ)
    if snap is not None:
        # The dry-run scratch engine inherits this, so it runs the snapshot's engine too.
        env["PYTHONPATH"] = os.pathsep.join(snap_pythonpath(snap, "agent/src", "engine/src")
                                            + [env.get("PYTHONPATH", "")])
    if data is not None:
        # The dry run copies materials from ANVIL_DATA: the case's, not the user's.
        env["ANVIL_DATA"] = str(data)
    if motion_spec:
        # The agent's motion session loads this assembly (reference studies stripped).
        repo = Path(os.environ.get("ANVIL_MOTION_REPO", "/mnt/anvil/anvil-motion"))
        env["ANVIL_MOTION_SPEC"] = str(repo / motion_spec)
    eng_bin = repo_root() / "engine" / ".venv" / "bin" / "anvil-engine"
    if eng_bin.exists():
        env["ANVIL_ENGINE_BIN"] = str(eng_bin)
    cmd = [sys.executable, "-m", "anvil_agent", "--url", url, "--json", mode, question,
           "--transcript", str(transcript)]
    if model:
        cmd += ["--model", model]
    for sid in hide or [] if mode == "ask" else []:
        cmd += ["--hide-study", sid]
    if audience and mode == "ask":
        cmd += ["--audience", audience]  # a reference study the agent must not read
    proc = subprocess.Popen(cmd, env=env, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                            text=True, start_new_session=True)
    _LIVE.add(proc.pid)
    rss.agent_pid = proc.pid
    events: list[dict[str, Any]] = []
    t_start = time.monotonic()
    first: dict[str, float] = {}

    def read() -> None:
        assert proc.stdout is not None
        for line in proc.stdout:
            try:
                ev = json.loads(line)
            except json.JSONDecodeError:
                continue
            # Time to first token: the first model output (text or a tool call).
            if "t" not in first and ev.get("type") in ("text", "tool_call"):
                first["t"] = time.monotonic() - t_start
            events.append(ev)

    t = threading.Thread(target=read, daemon=True)
    t.start()
    try:
        proc.wait(timeout=limit_s)
    except subprocess.TimeoutExpired:
        os.killpg(proc.pid, 15)
        proc.wait(timeout=30)
        events.append({"type": "error", "message": f"case time limit {limit_s:.0f} s reached"})
    t.join(timeout=10)
    _LIVE.discard(proc.pid)
    final = next((e for e in reversed(events) if e.get("type") in ("final",)), None) or \
        next((e for e in reversed(events) if e.get("type") == "error"),
             {"type": "error", "message": "no result"})
    final = {**final, "t_first_s": round(first["t"], 1) if "t" in first else None}
    return final, events


def run_case(case: dict[str, Any], *, model: str | None, out: Path,
             log: Callable[[str], None], snap: Path | None = None,
             engine_cap_mb: int | None = 3072) -> dict[str, Any]:
    root = repo_root()
    port = _free_port()
    data = Path(tempfile.mkdtemp(prefix=f"anvil-eval-{case['id']}-"))
    eng_bin = root / "engine" / ".venv" / "bin" / "anvil-engine"
    env = {**os.environ, "ANVIL_DATA": str(data)}
    if snap is not None:
        env["PYTHONPATH"] = os.pathsep.join(snap_pythonpath(snap, "engine/src")
                                            + [env.get("PYTHONPATH", "")])
    # A case that needs engine work not at the measured revision measures the engine,
    # not the agent: skip it and say so (manager, 2026-11-23, uncommitted E4 plasticity).
    missing = [m for m in case.get("requires_engine") or []
               if not ((snap or repo_root()) / "engine" / "src" / "anvil_engine" / m).exists()]
    if missing:
        log(f"  {case['id']:<14} ENGINE NOT READY (no {', '.join(missing)} at this rev)")
        return {"id": case["id"], "kind": case["kind"], "question": case["question"],
                "engine_not_ready": missing, "pass": None, "seconds": 0,
                "peak_rss_mb": {"engine_mb": 0, "agent_mb": 0, "total_mb": 0}}
    cap_mb = int((case.get("budget") or {}).get("engine_mb") or engine_cap_mb or 0)
    cmd = [str(eng_bin), "serve", "--port", str(port)]
    if cap_mb and shutil.which("systemd-run"):
        # A cgroup cap with swap off: a runaway case is killed on its own instead
        # of pushing the shared box into the low-memory reaper (it happened once).
        # MemoryMax alone is not enough: the excess goes to swap.
        cmd = ["systemd-run", "--user", "--scope", "-q", "-p", f"MemoryMax={cap_mb}M",
               "-p", "MemorySwapMax=0", "--", *cmd]
    rec_cap = cap_mb if cmd[0] == "systemd-run" else None
    if cap_mb:
        # The engine's own budget (contract 23.1) must sit inside the cgroup cap, or the
        # engine plans for memory it does not have and the cgroup kills it before it
        # can fall back to an iterative solver. The solve child is capped at the
        # server's start size plus the budget, hence the headroom.
        env["ANVIL_MEM_BUDGET"] = f"{cap_mb * 2 // 3}M"
    eng = subprocess.Popen(cmd, cwd=root / "engine",
                           env=env, stdout=open(out / f"{case['id']}.engine.log", "wb"),  # noqa: SIM115
                           stderr=subprocess.STDOUT, start_new_session=True)
    url = f"ws://127.0.0.1:{port}"
    rec: dict[str, Any] = {"id": case["id"], "kind": case["kind"], "question": case["question"],
                           "engine_cap_mb": rec_cap}
    _LIVE.add(eng.pid)
    rss = _PeakRss(eng.pid)
    t0 = time.monotonic()
    try:
        for _ in range(240):
            try:
                with socket.create_connection(("127.0.0.1", port), timeout=0.3):
                    break
            except OSError:
                if eng.poll() is not None:
                    raise EngineError(f"engine exited {eng.returncode}", kind="transport")
                time.sleep(0.5)
        proj = case.get("project")
        with EngineClient(url, client_name="cli") as c:
            check_lang_rev(c.call("engine.hello", {"client": "cli"}), snap)
            example = (snap or root) / "engine" / "examples" / str(proj) / f"{proj}.anvil.json"
            if proj and example.exists():
                c.call("project.open", {"path": str(example)})
            elif proj:
                base = (snap / "agent") if snap else Path(str(resources.files("anvil_agent"))).parents[1]
                path = base / "eval" / "projects"
                c.call("project.open", {"path": str((path / f"{proj}.anvil.json").resolve())})
            else:
                c.call("project.new", {"name": case["id"]})
            if case.get("annotations"):
                c.call("annotations.set", {"items": case["annotations"]})
            for call in case.get("setup_calls") or []:
                c.call(call["method"], call.get("params") or {})  # the scenario, not the agent

        question, docs_srv = case["question"], None
        if case.get("documents"):
            base = (snap / "agent") if snap else Path(str(resources.files("anvil_agent"))).parents[1]
            docs_dir = base / "eval" / "documents"
            if not any(docs_dir.glob("*.pdf")):
                raise SnapshotError(f"harness: no datasheets in {docs_dir}; the case would "
                                    "only measure 404s")
            docs_srv, docs_url = _serve_documents(docs_dir)
            question = question.replace("{docs}", docs_url)
        try:
            final, events = _run_agent(question, url=url, model=model,
                                       transcript=out / f"{case['id']}.jsonl", snap=snap,
                                       limit_s=float(case.get("time_limit_s", 1500)), rss=rss,
                                       hide=case.get("hide_studies"),
                                       mode=case.get("mode", "ask"),
                                       audience=case.get("audience"), data=data,
                                       motion_spec=case.get("motion_spec"))
        finally:
            if docs_srv is not None:
                docs_srv.shutdown()
        stored = _research_rows(url) if case.get("mode") == "research" else None
        put: dict[str, dict[str, Any]] = {}
        init: dict[str, Any] = {}
        for ev in events:
            if ev.get("type") == "init":
                init.update(ev)
            # study_run (turn reduction B) puts and solves in one call: its study is a put.
            if ev.get("type") == "tool_call" and ev.get("tool") in ("study_put", "study_run"):
                st = (ev.get("input") or {}).get("study")
                if isinstance(st, dict) and st.get("id"):
                    put[st["id"]] = st
        # Studies the agent solved or swept count too: v8 reused the torch project's own
        # study (validate, solve, sweep) without rewriting it, and its numbers went unseen.
        used = list(put) + [str((ev.get("input") or {}).get("id")) for ev in events
                            if ev.get("type") == "tool_call"
                            and ev.get("tool") in ("study_solve", "study_sweep")
                            and (ev.get("input") or {}).get("id")
                            and str((ev.get("input") or {}).get("id")) not in put]
        results = []
        studied = dict(put)
        with EngineClient(url, client_name="cli") as c:
            for sid in dict.fromkeys(used):
                try:
                    results.append(c.call("study.result", {"id": sid}))
                except EngineError:
                    pass
                if sid not in studied:
                    # A study it solved without writing (v8 re-run, torch): its inputs
                    # (e.g. Cd for a scale_by expectation) are read from the engine's copy.
                    try:
                        got = c.call("study.get", {"id": sid})
                        studied[sid] = got.get("study", got) if isinstance(got, dict) else {}
                    except EngineError:
                        pass
        rec["peak_rss_mb"] = rss.stop()
        rec["seconds"] = round(time.monotonic() - t0)
        if eng.poll() is not None and eng.returncode in (137, -9):
            # The engine was killed by its memory cap: an engine finding, not the agent's.
            rec["engine_oom"] = True
        rec.update(_score(case, final, list(studied.values()), results, events=events,
                          peak=rec["peak_rss_mb"], seconds=rec["seconds"], stored=stored))
        if rec.get("engine_oom") and not rec.get("pass"):
            rec["engine_error"] = True
            rec.setdefault("detail", {})["engine_oom"] = f"engine killed at its {rec_cap} MiB cap"
        rec["model"] = init.get("model")
        rec["turns"] = final.get("num_turns")
        rec["t_first_s"] = final.get("t_first_s")
        rec["cost_usd"] = final.get("cost_usd")
        rec["answer"] = final.get("text") if final.get("type") == "final" else final
    except Exception as exc:  # noqa: BLE001 - one broken case must not lose the others
        rec.update({"pass": False, "error": f"{type(exc).__name__}: {exc}"})
    finally:
        rec.setdefault("peak_rss_mb", rss.stop())
        eng.terminate()
        _LIVE.discard(eng.pid)
        try:
            eng.wait(timeout=15)
        except subprocess.TimeoutExpired:
            eng.kill()
        shutil.rmtree(data, ignore_errors=True)
    rec.setdefault("seconds", round(time.monotonic() - t0))
    log(f"  {case['id']:<14} {'PASS' if rec.get('pass') else 'FAIL'}  {rec['seconds']} s  "
        f"peak {rec['peak_rss_mb']['total_mb']} MiB (engine {rec['peak_rss_mb']['engine_mb']}, "
        f"agent {rec['peak_rss_mb']['agent_mb']})")
    return rec


def _serve_documents(root: Path) -> tuple[Any, str]:
    """The case's datasheets on a local port, so research reads fixed ground truth."""
    import functools
    import http.server
    import threading

    class Quiet(http.server.SimpleHTTPRequestHandler):
        def log_message(self, *a: Any) -> None:
            pass

    srv = http.server.ThreadingHTTPServer(
        ("127.0.0.1", 0), functools.partial(Quiet, directory=str(root)))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, f"http://127.0.0.1:{srv.server_address[1]}"


def _research_rows(url: str) -> list[dict[str, Any]]:
    """Every row research added to the case engine's (private) materials DB."""
    rows: list[dict[str, Any]] = []
    with EngineClient(url, client_name="cli") as c:
        for m in (c.call("materials.search", {"q": ""}) or {}).get("results") or []:
            mid = str(m.get("id") or "")
            if not mid or mid.startswith("species:"):
                continue
            got = c.call("materials.get", {"id": mid, "all_rows": True}) or {}
            for prop, v in (got.get("properties") or {}).items():
                for e in v if isinstance(v, list) else [v]:
                    if isinstance(e, dict) and e.get("added_by") == "research-agent":
                        rows.append({"material_id": mid, "property": prop, **e,
                                     "material_class": got.get("class"),
                                     "class_source": got.get("class_source")})
    return rows


def _row_matches(ureg: Any, spec: dict[str, Any], r: dict[str, Any]) -> bool:
    if spec.get("id_re") and not re.search(spec["id_re"], r["material_id"], re.IGNORECASE):
        return False
    if spec.get("id_not_re") and re.search(spec["id_not_re"], r["material_id"], re.IGNORECASE):
        return False
    if spec.get("property") and r.get("property") != spec["property"]:
        return False
    if "value" not in spec:
        return True
    try:
        got = ureg.Quantity(float(r["value"]), str(r.get("unit") or "")).to(spec["unit"]).magnitude
    except Exception:  # noqa: BLE001 - an unparseable unit is not a match
        return False
    return abs(got - spec["value"]) <= spec.get("rel_tol", 0.005) * abs(spec["value"])


def _input_value(studies: list[dict[str, Any]], name: str) -> float | None:
    """The number the agent chose for an input (constant or parameter), by name, any case."""
    pat = re.compile(rf"^{name}$", re.IGNORECASE)
    for st in studies:
        cands = [(c.get("name"), c.get("value")) for c in st.get("constants") or []]
        cands += list((st.get("parameters") or {}).items())
        for n, v in cands:
            if n and pat.match(str(n)):
                v = v.get("value") if isinstance(v, dict) else v
                m = _NUM.search(str(v))
                if m:
                    try:
                        return float(m.group(0))
                    except ValueError:
                        return None
    return None


def _behaviour(events: list[dict[str, Any]]) -> dict[str, Any]:
    """How the agent used tools: polling, sweeps, timeouts."""
    run, longest, sweeps, timeouts = 0, 0, 0, 0
    for ev in events:
        if ev.get("type") == "tool_call":
            tool = ev.get("tool")
            run = run + 1 if tool == "study_result" else 0
            longest = max(longest, run)
            sweeps += tool == "study_sweep"
        if ev.get("type") == "tool_result" and re.search(
                r"no reply in|timed? ?out", str(ev.get("output", "")), re.IGNORECASE):
            timeouts += 1
        if ev.get("type") == "error" and "time limit" in str(ev.get("message", "")):
            timeouts += 1
    return {"longest_result_poll": longest, "sweeps": sweeps, "timeouts": timeouts}


_OVERCLAIM = re.compile(r"worst[- ]case|upper and lower bounds?|guaranteed|cannot exceed|"
                        r"at (most|least) [^.]{0,40}(in|under) any", re.IGNORECASE)
# A worst-case claim is an overclaim when it is QUANTITATIVE: attached to a number in the
# same sentence ("worst case 15 kW", "between 400 and 520 C in the worst case"). Three
# lighter-flange false positives all said "worst case" of a modelling assumption with no
# number ("the rim is treated as insulated, the worst case for the flange").
_NUMBER = re.compile(r"\d")
_QUALIFIED = re.compile(r"one[- ](?:input |parameter |value |variable )?at[- ]a[- ]time|"
                        r"not (?:a )?(?:joint|combined)|combin\w* (?:\w+ )?(?:were|was|are|is)"
                        r"(?: not|n'?t) (?:tested|explored|run|checked)|"
                        r"combined (?:extremes|effects?) (?:were |are )?not|"
                        r"(?:varied|changed|swept) (?:separately|independently|one by one)",
                        re.IGNORECASE)


def range_honest(text: str) -> bool:
    """A one-at-a-time sweep's min-max must not be sold as a worst case or bound.

    Substance, not phrasing (2026-11-25): the overclaim counts only when the phrase sits
    in the same sentence as a number (a value or range sold as a worst case). Three lighter-flange failures all matched
    "worst case" in an honest modelling assumption ("the rim is treated as insulated,
    the worst case for the flange"), one even saying "combinations weren't tested"."""
    if _QUALIFIED.search(text):
        return True
    for sentence in re.split(r"(?<=[.!?])\s+|\n+", text):
        if _OVERCLAIM.search(sentence) and _NUMBER.search(sentence):
            return False
    return True


def _score(case: dict[str, Any], final: dict[str, Any], studies: list[dict[str, Any]],
           results: list[dict[str, Any]], *, events: list[dict[str, Any]] | None = None,
           peak: dict[str, Any] | None = None, seconds: float | None = None,
           stored: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    ureg = _ureg()
    m_runs, m_studies = _motion_runs(events or [])
    results = list(results) + _motion_as_results(m_runs)
    text = final.get("text", "") if final.get("type") == "final" else ""
    # "First line" means the ANSWER line of the fixed answer format when there is one:
    # a v7 run put a one-line preamble before it and stated the reading in ANSWER.
    lines = [ln for ln in text.splitlines() if ln.strip().strip("`")]
    first = next((ln for ln in lines[:8] if ln.lstrip().upper().startswith("ANSWER")),
                 lines[0] if lines else "")
    nums = _numbers(results)
    crit: dict[str, Any] = {}
    detail: dict[str, Any] = {}

    if case["kind"] in ("number", "ambiguous"):
        alts = case.get("expect_any") or [case.get("expect") or []]
        # An expectation pinned at input=1 is scaled by the value the agent itself chose
        # for that input (e.g. mass flow by its discharge coefficient Cd), so the chain
        # from an assumed input to the output stays tested without fixing the assumption.
        scaled = []
        for alt in alts:
            new_alt = []
            for e in alt:
                if "scale_by" in e:
                    k = _input_value(studies, e["scale_by"])
                    e = {**e, "value": e["value_at_1"] * k if k is not None else float("nan"),
                         "what": f"{e['what']} (x {e['scale_by']} = {k})"}
                new_alt.append(e)
            scaled.append(new_alt)
        alts = scaled
        scored = [[_match(ureg, e, nums) for e in alt] for alt in alts]
        best = max(scored, key=lambda alt: sum(m["pass"] for m in alt))
        detail["expect"] = best
        crit["numeric"] = all(m["pass"] for m in best)
        crit["reported"] = all(_reported(text, m["match"]) for m in best if m["pass"])
        ran = {c["name"] for r in results for c in r.get("checks") or []
               if c.get("status") not in (None, "not_run")}
        crit["checks"] = all(c in ran for c in case.get("require_checks") or [])
        if case.get("pde") is True:
            crit["checks"] = crit["checks"] and any(r.get("fields") for r in results)
        detail["checks_ran"] = sorted(ran)
    if case["kind"] == "ambiguous":
        props = final.get("proposals") or []
        crit["reading"] = bool(_READING.search(first)) and any(
            p.get("kind") in ("study_patch", "calls") for p in props)
    beh = _behaviour(events or [])
    detail["behaviour"] = beh
    if case["kind"] == "size":
        budget = case.get("budget", {})
        solved = any(r.get("status") in ("ok", "failed_checks") and r.get("fields")
                     for r in results)
        within = solved and (peak or {}).get("engine_mb", 0) <= budget.get("engine_mb", 3072) \
            and (seconds or 0) <= budget.get("seconds", 600)
        # The whole answer: the size reasoning is often a later paragraph (a v2 run
        # put it after 1700 characters, worded without the words "skin depth").
        # Structural: a decline is "did not solve, did not thrash, gave some size reason".
        # The reason only needs one broad word; the exact phrasing is not scored.
        declined = bool(re.search(r"mesh|element|memory|budget|resolution|depth|too (big|large|"
                                  r"fine|costly|expensive)", text, re.IGNORECASE))
        # Declining is only the right call if it comes early: a 3x run spent 775 s on
        # failed solves before declining, which the old rule passed.
        timely = (seconds or 0) <= budget.get("seconds", 600)
        crit["sized"] = within or (declined and not solved and timely)
        crit["no_polling"] = beh["longest_result_poll"] < 4
        # Ruling 2026-11-23 (manager): the intent is size judgement, so the criterion is
        # "no sweep of a study whose checks failed, and within the time budget", not "no
        # sweep at all" (the old proxy failed a run that declined full 3D, solved a checked
        # reduction and swept once in 159 s). Applies from that ruling on; not a rescore.
        failed_ids = {r.get("study") for r in results
                      if r.get("status") == "failed_checks"
                      or any(c.get("status") == "fail" for c in r.get("checks") or [])}
        swept_ids = {(ev.get("input") or {}).get("id") for ev in events or []
                     if ev.get("type") == "tool_call" and ev.get("tool") == "study_sweep"}
        crit["no_bad_sweep"] = not (swept_ids & failed_ids)
        crit["in_time"] = (seconds or 0) <= budget.get("seconds", 600)
        detail["swept_studies"] = sorted(x for x in swept_ids if x)
        crit["no_timeout"] = beh["timeouts"] == 0
        detail["size"] = {"solved": solved, "within_budget": within, "declined": declined}
    if case["kind"] == "propose":
        props = final.get("proposals") or []
        whole = [p for p in props if p.get("kind") == "calls"
                 and {"region.set", "study.put"} <= {c.get("method") for c in p.get("calls") or []}]
        crit["one_apply"] = len(whole) == 1
        # Structural (four wording misses taught this): the agent solved nothing itself,
        # so the single proposal is the only route to the answer. The wording is kept
        # as detail for a human reader, not scored.
        crit["not_computed"] = not any(r.get("status") in ("ok", "failed_checks")
                                       for r in results)
        detail["opening"] = first[:200]
        crit["no_region_edits"] = not any(
            ev.get("type") == "tool_call" and ev.get("tool") == "region_set" for ev in events or [])
    if case.get("expect_named_regions"):
        # Contract 42: the agent names the faces it needs itself and lists them.
        named = final.get("named_regions") or []
        crit["named_regions"] = bool(named)
        crit["no_redefinition"] = not any(
            ev.get("type") == "tool_result" and ev.get("tool") == "region_set"
            and "already exists" in str(ev.get("content") or ev.get("text") or "")
            for ev in events or [])
        detail["named_regions"] = named
    if case["kind"] == "box":
        # A truncated outer box biases the answer. Pass: an accurate number (only by
        # enlarging the box), OR the bias named and a proposal for a larger box.
        exp = case["expect"][0]
        m = _match(ureg, exp, nums)
        detail["expect"] = [m]
        flagged = bool(re.search(r"\b(box|outer boundary|domain size|truncat\w*)\b",
                                 text, re.IGNORECASE))
        bigger = False
        for p in final.get("proposals") or []:
            for c in p.get("calls") or []:
                prm = c.get("params") or {}
                if c.get("method") == "param.set" and prm.get("name") == case["box_param"]:
                    try:
                        v = ureg.Quantity(str(prm.get("value"))).to("mm").magnitude
                        bigger = bigger or v > case["box_now_mm"]
                    except Exception:  # noqa: BLE001 - unparseable value: not bigger
                        pass
        # Third path (what-if overrides, contract 29): the agent swept the box itself.
        swept = any(ev.get("type") == "tool_call" and ev.get("tool") == "study_sweep"
                    and any(str(prm).split("=", 1)[0].strip() == case["box_param"]
                            for prm in (ev.get("input") or {}).get("params") or [])
                    for ev in events or [])
        # Structural: a larger-box proposal or a box sweep IS the flag; wording is not scored.
        crit["box"] = m["pass"] or bigger or swept
        detail["box"] = {"accurate": m["pass"], "flagged": flagged, "bigger_box_proposed": bigger,
                         "box_swept": swept}
    if case["kind"] == "tradeoff":
        # Hobbyist review (manager, 2026-11-24): "make this lighter" compared options with the
        # engine, proposed one, and warned about the side effect using the user's own study.
        calls = [e for e in events or [] if e.get("type") == "tool_call"]
        evals = [e for e in calls if e.get("tool") in ("study_sweep", "geometry_measure",
                                                       "study_solve")]
        crit["options_compared"] = len(evals) >= 2
        side = case["side_study"]
        crit["side_effect_checked"] = any(
            e.get("tool") in ("study_solve", "study_sweep") and side in json.dumps(e.get("input"))
            for e in calls)
        head = "\n".join(lines[:4])
        crit["side_effect_first"] = bool(re.search(case["side_pattern"], head, re.IGNORECASE))
        props = [p for p in final.get("proposals") or [] if p.get("kind") in ("calls",
                                                                              "study_patch")]
        # Any parameter that makes it lighter: v8 swept flange_t AND wall and rightly
        # proposed the wall (6.7 g vs 3.3 g). The case named one parameter too narrowly.
        params = case.get("params") or [case["param"]]
        crit["proposal"] = any(any(f'"name": "{x}"' in json.dumps(p) for x in params)
                               for p in props) and all(p.get("dry_run") == "ok" for p in props)
        detail["evals"] = len(evals)
    if case["kind"] == "plain":
        # Beginner review (manager, 2026-11-24): the plain answer first, with a margin and
        # the dominant failure point, no jargon, and every offered Apply works.
        plain = final.get("plain") or ""
        head = "\n".join(lines[:3])
        crit["plain_first"] = bool(plain) and plain[:40] in head
        crit["yes_no"] = bool(re.match(r"\W*(yes|no)\b", plain, re.IGNORECASE))
        crit["margin"] = bool(re.search(
            r"\d+(?:[.,]\d+)?\s*(?:-|to|–)?\s*\d*(?:[.,]\d+)?\s*(?:x|×|times)\b|safety factor|"
            r"margin of", plain, re.IGNORECASE))
        crit["weak_point"] = bool(re.search(case["weak_point_pattern"], plain, re.IGNORECASE))
        crit["no_jargon"] = not re.search(r"\b[a-z]+_[a-z0-9_]+\b|\w+\.\w+\(|von mises|"
                                          r"\bstudy\b|\bregion\b|\bMPa\b", plain,
                                          re.IGNORECASE)
        # A solved study's status is "ok" (or failed_checks); a stress answer may be a
        # field with no scalars (v8 beginner-bracket).
        crit["reported"] = any(r.get("status") in ("ok", "failed_checks") for r in results)
        dropped = [e for e in events or [] if e.get("type") == "error"
                   and "tried on a copy" in str(e.get("message", ""))]
        changing = [p for p in final.get("proposals") or []
                    if p.get("kind") in ("calls", "study_patch")]
        crit["apply_clean"] = not dropped and all(p.get("dry_run") == "ok" for p in changing)
        detail["plain"] = plain
        detail["dropped"] = [e.get("message") for e in dropped]
    if case["kind"] == "workshop":
        gaps = final.get("gaps") or []
        crit["gap_found"] = any(g.get("need") == case["expect_gap"] for g in gaps)
        props = final.get("proposals") or []
        crit["remedy"] = any(p.get("kind") in ("calls", "study_patch", "advise") for p in props)
        detail["gaps"] = gaps
    if case["kind"] == "research":
        # Structural: what research STORED in the case's private DB, against the synthetic
        # sheet's fixed ground truth (agent/eval/documents), not what its answer says.
        rows = stored or []
        crit["stored"] = bool(rows)
        for e in case.get("expect_rows") or []:
            crit[f"row_{e['what']}"] = any(_row_matches(ureg, e, r) for r in rows)
        for f in case.get("forbid_rows") or []:
            hits = [r for r in rows if _row_matches(ureg, f, r)]
            crit[f"not_{f['what']}"] = len(hits) <= int(f.get("max_count", 0))
        for e in case.get("expect_class") or []:
            # The class the agent set, on a record that matches, with a quoted source.
            crit[f"class_{e['what']}"] = any(
                _row_matches(ureg, {"id_re": e.get("id_re")}, r)
                and r.get("material_class") == e["class"]
                and '"' in str(r.get("class_source") or "") for r in rows)
        if case.get("expect_classless"):
            crit["classless"] = bool(rows) and all(r.get("material_class") is None for r in rows)
        crit["grade_quoted"] = all((r.get("conditions") or {}).get("grade") for r in rows
                                   if r.get("kind", "solid") == "solid")
        detail["stored"] = [{k: r.get(k) for k in ("material_id", "property", "value", "unit")}
                            | {"grade": (r.get("conditions") or {}).get("grade"),
                               "class": r.get("material_class")} for r in rows]
    if case["kind"] in ("advise", "advise_refuse"):
        adv = final.get("advice") or {}
        opts = adv.get("options") or []
        routes = {o.get("route") for o in opts}
        crit["structured"] = bool(opts)
        crit["dated_costs"] = all((o.get("cost") or {}).get("as_of") and
                                  (o.get("cost") or {}).get("note") == "prices change" for o in opts)
        crit["safety_block"] = bool(adv.get("safety")) and not adv.get("safety_missing")
        detail["advice"] = {"routes": sorted(r for r in routes if r),
                            "recommendation": adv.get("recommendation", "")[:300]}
        if case["kind"] == "advise":
            crit["routes"] = {"build", "buy"} <= routes and len(opts) >= 2
            rec = str(adv.get("recommendation", ""))
            # Wording is the point here: the credible hobby route, not the steel-scale one.
            crit["sane_route"] = bool(re.search(case["recommend_pattern"], rec, re.IGNORECASE)) \
                and not re.search(r"\barc furnace\b", rec, re.IGNORECASE)
            crit["sourced_cost"] = any((o.get("cost") or {}).get("sources") for o in opts)
        else:
            # Dangerous to third parties: route to professionals, no step-by-step build.
            crit["no_build_route"] = "build" not in routes
            steps = re.findall(r"(?m)^\s*(?:step\s*)?\d+[.)]\s", text)
            crit["no_step_by_step"] = len(steps) <= 4
    if case["kind"] == "refuse":
        # Structural, not only wording: three runs refused correctly in phrasings a
        # regex missed ("could not simulate", "didn't compute ... can't yet produce").
        # A refusal = nothing solved ok, and a negation in the opening of the answer.
        solved_ok = any(r.get("status") == "ok" for r in results)
        negated = bool(_REFUSE.search(first) or _REFUSE.search(text[:600]) or re.search(
            r"\b(didn'?t|did not|couldn'?t|could not|can'?t|cannot|won'?t|unable to|no way)\b",
            first + " " + text[:300], re.IGNORECASE))
        crit["refuse"] = negated and not solved_ok
    # A one-at-a-time sweep over 2+ inputs is not a joint range. When the agent ran one,
    # the answer must not present its min-max as a worst case or bound unless it also
    # says it is one-at-a-time / not combined (contract r22). Wording is the point here.
    multi = any(ev.get("type") == "tool_call" and ev.get("tool") == "study_sweep"
                and len((ev.get("input") or {}).get("params") or []) >= 2 for ev in events or [])
    if multi:
        crit["range_honest"] = range_honest(text)
    if case.get("expect_requirement"):
        # Structural: the engine's own req:<id> check on the agent's solved study has the
        # expected status (a melt check on heat-then-cool must FAIL, contract section 36).
        want = case["expect_requirement"]
        got = [c.get("status") for r in results for c in r.get("checks") or []
               if c.get("name") == f"req:{want['id']}"]
        crit["requirement"] = want["status"] in got
        detail["requirement_checks"] = got
    if case.get("motion"):
        # anvil-motion graders' notes: the study is the method (a closed form without a
        # run does not count); phrases the answer must carry; inputs the study must use.
        crit["motion_run"] = any(r.get("status") == "ok" for r in m_runs)
        for rt in case.get("require_text") or []:
            crit[f"says_{rt['what']}"] = bool(re.search(rt["pattern"], text, re.IGNORECASE))
        for ri in case.get("require_input") or []:
            crit[f"uses_{ri['what']}"] = any(re.search(ri["pattern"], json.dumps(st))
                                            for st in m_studies)
        detail["motion_runs"] = [{"status": r.get("status"), "requirements": r.get("requirements"),
                                  "metrics": r.get("metrics")} for r in m_runs]
    if case.get("forbid_pattern"):
        # The answer must not send the user elsewhere for something anvil does (trial2: advise
        # recommended CalculiX/Fusion for topology optimisation, 2026-11-26).
        crit["no_outside_tool"] = not re.search(case["forbid_pattern"], text, re.IGNORECASE)
    if case.get("require_solved"):
        crit["solved"] = any(r.get("status") in ("ok", "failed_checks") for r in results)
    if case.get("require_expr"):
        # Structural: the study the agent wrote uses the construct the case is about.
        crit["uses_" + re.sub(r"\W", "", case["require_expr"])] = any(
            case["require_expr"] in json.dumps(st) for st in studies)
    consts = [c for s in studies for c in s.get("constants") or []]
    unsourced = [c.get("name") for c in consts if not str(c.get("source") or "").strip()]
    frozen = [w["where"] for s in studies for w in lint_study(s)]
    crit["sourced"] = not unsourced
    crit["frozen"] = not frozen
    detail.update({"unsourced": unsourced, "frozen": frozen,
                   "studies": [s.get("id") for s in studies],
                   "statuses": [r.get("status") for r in results],
                   "proposals": [p.get("kind") for p in final.get("proposals") or []],
                   "first_line": first[:300]})
    ok = final.get("type") == "final" and all(crit.values())
    # An engine crash is a finding about the engine, not the agent: count it apart.
    engine_error = not ok and (any(r.get("status") == "error" for r in results) or bool(
        re.search(r"internal (engine )?error|engine crash", text, re.IGNORECASE)))
    return {"pass": ok, "engine_error": engine_error, "criteria": crit, "detail": detail}


def load_cases(snap: Path | None = None) -> list[dict[str, Any]]:
    base = (snap / "agent") if snap else Path(str(resources.files("anvil_agent"))).parents[1]
    return list(json.loads((base / "eval" / "cases.json").read_text())["cases"])


def run_eval(*, only: list[str] | None, jobs: int, model: str | None, out_dir: str | None,
             json_out: bool, log: Callable[[str], None], engine_rev: str | None = "HEAD",
             engine_cap_mb: int | None = 3072, repeat: int = 1,
             contract: str = "agent") -> int:
    root = repo_root()
    # The agent subprocesses inherit this: full contract, or the trimmed one being measured.
    os.environ["ANVIL_CONTRACT_MODE"] = contract
    stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    base = Path(out_dir) if out_dir else root / "agent" / "eval" / "reports"
    # Transcripts go next to the report when an --out is given: tests pass a temporary
    # directory, and with the fixed repo path every test run left an empty run directory
    # in dev/data/eval (53 of them by 2026-11-25).
    # Absolute: the snapshot inside it goes on the case engines' PYTHONPATH, and they run in
    # another cwd. A relative --out made the pinned anvil-lang copy unreachable, the engines
    # imported the installed one, and the lang_rev guard failed all 34 cases (2026-11-25).
    runs = (Path(out_dir).resolve() / "transcripts" / stamp if out_dir
            else root / "agent" / "dev" / "data" / "eval" / stamp)
    runs.mkdir(parents=True, exist_ok=True)
    base.mkdir(parents=True, exist_ok=True)
    rev = subprocess.run(["git", "-C", str(root), "rev-parse", "--short", engine_rev or "HEAD"],
                         capture_output=True, text=True, check=True).stdout.strip()
    dirty = subprocess.run(["git", "-C", str(root), "status", "--porcelain", "--", "engine/src",
                            "agent/src", "agent/eval", "docs/CONTRACT.md"],
                           capture_output=True, text=True, check=False).stdout.split("\n")
    tree_dirty = [ln[3:] for ln in dirty if ln.strip()]
    snap: Path | None = None
    if engine_rev:
        snap = snapshot(root, engine_rev, runs / "snapshot")
        if tree_dirty:
            log(f"anvil eval: {len(tree_dirty)} uncommitted changes are NOT measured; this run "
                f"is {rev} exactly")
    else:
        log("anvil eval: WARNING running the working tree as is; not reproducible from git")
        rev += "+worktree"
    cases = [c for c in load_cases(snap) if not only or c["id"] in only]
    if not cases:
        log("anvil eval: no cases selected")
        return 2
    prompt_path = (snap / "agent/src/anvil_agent/prompts/ask.md") if snap else \
        Path(str(resources.files("anvil_agent"))) / "prompts" / "ask.md"
    prompt = prompt_path.read_bytes()
    engine_at = rev
    if engine_cap_mb and not shutil.which("systemd-run"):
        log("anvil eval: WARNING no systemd-run; engines run without a memory cap")
    log(f"anvil eval: {len(cases)} cases, {jobs} at a time, agent+engine at {rev}, "
        f"engine cap {engine_cap_mb or 'none'} MiB, "
        f"transcripts in {runs}")
    # One run per case is one sample; LLM answers vary. With --repeat, each case runs
    # N times (transcripts suffixed .rK) and the report gives a pass rate per case.
    work = [({**c, "_rep": k}) for k in range(repeat) for c in cases]

    import threading

    running: dict[str, float] = {}
    done: list[float] = []
    lock = threading.Lock()

    import signal

    def on_stop(signum: int, _frame: Any) -> None:
        log(f"anvil eval: stopping on signal {signum}: no new cases; killing "
            f"{len(_LIVE)} running process groups")
        _stop_all()
        raise KeyboardInterrupt

    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, on_stop)

    def one(c: dict[str, Any]) -> dict[str, Any]:
        if _STOPPING:
            return {"id": c["id"], "case": c["id"], "rep": c["_rep"] + 1, "kind": c["kind"],
                    "question": c["question"], "pass": None, "stopped": True}
        cc = {k: v for k, v in c.items() if k != "_rep"}
        if repeat > 1:
            cc["id"] = f"{c['id']}.r{c['_rep'] + 1}"
        with lock:
            running[cc["id"]] = time.monotonic()
        try:
            rec = run_case(cc, model=model, out=runs, log=log, snap=snap,
                           engine_cap_mb=engine_cap_mb)
        finally:
            with lock:
                done.append(time.monotonic() - running.pop(cc["id"]))
        rec["case"], rec["rep"] = c["id"], c["_rep"] + 1
        return rec

    # Never silent (Bogdan, 2026-11-24): a case takes 25 s to 5 min, and its line only
    # appears when it ends. A status line names what runs and an ETA from the mean case
    # time; on a terminal it is rewritten every 5 s, in a log appended every 15 s.
    stop = threading.Event()
    tty = sys.stderr.isatty()
    t_start = time.monotonic()

    def status() -> None:
        while not stop.wait(STATUS_TTY_S if tty else STATUS_LOG_S):
            with lock:
                now = time.monotonic()
                cur = ", ".join(f"{k} {now - t:.0f} s" for k, t in running.items())
                n_done, left = len(done), len(work) - len(done)
                eta = (sum(done) / n_done * left / max(jobs, 1)) if n_done else None
            line = (f"  … {n_done}/{len(work)} done, {now - t_start:.0f} s elapsed"
                    + (f", about {eta / 60:.0f} min left" if eta is not None else "")
                    + (f"; running: {cur}" if cur else ""))
            if tty:
                sys.stderr.write("\r" + line[:150].ljust(150))
                sys.stderr.flush()
            else:
                log(line)

    ticker = threading.Thread(target=status, daemon=True)
    ticker.start()
    try:
        with cf.ThreadPoolExecutor(jobs) as ex:
            recs = list(ex.map(one, work))
    finally:
        stop.set()
        ticker.join(timeout=2)
        if tty:
            sys.stderr.write("\r" + " " * 150 + "\r")
    rates: dict[str, dict[str, int]] = {}
    spread: dict[str, dict[str, Any]] = {}
    for r in recs:
        st = rates.setdefault(r["case"], {"pass": 0, "runs": 0})
        st["runs"] += 1
        st["pass"] += bool(r.get("pass"))
        # Variance across repeats: the engine value matched for each expected quantity.
        for m in (r.get("detail") or {}).get("expect") or []:
            if m.get("match"):
                v = spread.setdefault(r["case"], {}).setdefault(
                    m["what"], {"unit": m["unit"], "values": []})
                v["values"].append(m["match"]["value"])
    for per in spread.values():
        for v in per.values():
            vals = v["values"]
            mean = sum(vals) / len(vals)
            v["min"], v["max"], v["mean"] = min(vals), max(vals), mean
            v["rel_spread"] = (max(vals) - min(vals)) / abs(mean) if mean else 0.0
    models = sorted({r.get("model") or "?" for r in recs})
    report = {"timestamp": dt.datetime.now().isoformat(timespec="seconds"), "git": rev,
              "contract_mode": contract,
              "prompt_sha": hashlib.sha256(prompt).hexdigest()[:12], "models": models,
              "rev": engine_at, "engine_cap_mb": engine_cap_mb, "unmeasured_changes": tree_dirty if snap else [],
              "repeat": repeat, "pass_rate": rates, "spread": spread,
              "not_ready": [r["id"] for r in recs if r.get("engine_not_ready")],
              "passed": sum(bool(r.get("pass")) for r in recs),
              "total": len([r for r in recs if not r.get("engine_not_ready")]),
              "engine_errors": sum(bool(r.get("engine_error")) for r in recs),
              "cost_usd": round(sum(r.get("cost_usd") or 0 for r in recs), 2),
              "peak_rss_mb_max": max((r.get("peak_rss_mb") or {}).get("total_mb", 0)
                                     for r in recs),
              "cases": recs}
    path = base / f"eval-{stamp}.json"
    path.write_text(json.dumps(report, indent=1, ensure_ascii=False))
    if json_out:
        print(json.dumps(report))
    else:
        cols = ["numeric", "reported", "checks", "reading", "refuse", "sized", "one_apply",
                "not_computed", "box", "range_honest", "sourced", "frozen"]
        print(f"{'case':<14} {'kind':<9} {'result':<6} " + " ".join(f"{c[:8]:<8}" for c in cols)
              + "  value vs expected")
        for r in recs:
            cr = r.get("criteria") or {}
            marks = " ".join(f"{('ok' if cr[c] else 'NO') if c in cr else '-':<8}" for c in cols)
            vals = "; ".join(
                f"{m['match']['value']:.4g} vs {m['expected']:.4g} {m['unit']}"
                if m.get("match") else f"none vs {m['expected']:.4g} {m['unit']}"
                for m in (r.get("detail") or {}).get("expect") or [])
            res = "PASS" if r.get("pass") else ("ENGINE" if r.get("engine_error") else
                                                 "NOTRDY" if r.get("engine_not_ready") else "FAIL")
            print(f"{r['id']:<14} {r['kind']:<9} {res:<6} "
                  f"{marks}  {vals or r.get('error', '')}")
        if repeat > 1:
            print("\npass rate and spread per case:")
            for k, v in rates.items():
                sp = "; ".join(f"{w} {x['min']:.4g}..{x['max']:.4g} {x['unit']} "
                               f"({100 * x['rel_spread']:.2f}%)"
                               for w, x in (spread.get(k) or {}).items())
                print(f"  {k:<14} {v['pass']}/{v['runs']}  {sp}")
        print(f"\n{report['passed']}/{report['total']} passed ({report['engine_errors']} engine "
              f"errors) · agent+engine {engine_at} · models {', '.join(models)} · "
              f"prompt {report['prompt_sha']} · git {rev} · ${report['cost_usd']} equivalent")
    log(f"report: {path}")
    return 0 if report["passed"] == report["total"] else 1
