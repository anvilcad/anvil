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
import socket
import subprocess
import tempfile
import time
from collections.abc import Callable
from importlib import resources
from pathlib import Path
from typing import Any

from .ask import ask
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
            if isinstance(v, dict) and isinstance(v.get("value"), (int, float)):
                out.append((float(v["value"]), v.get("unit") or "", f"{sid}.{name}"))
                series = v.get("series") or {}
                vals = series.get("values") or []
                if vals and isinstance(vals[-1], (int, float)):
                    out.append((float(vals[-1]), v.get("unit") or "", f"{sid}.{name}[end]"))
        for name, f in (r.get("fields") or {}).items():
            rng = f.get("range") if isinstance(f, dict) else None
            if isinstance(rng, list) and len(rng) == 2:
                out.append((float(rng[0]), f.get("unit") or "", f"{sid}.{name}.min"))
                out.append((float(rng[1]), f.get("unit") or "", f"{sid}.{name}.max"))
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


def engine_snapshot(root: Path, rev: str, dest: Path) -> Path:
    """engine/src at a git revision, so a run measures committed engine code.

    Private engines put it first on PYTHONPATH, ahead of the shared venv's
    editable install, which would otherwise import whatever another builder
    has half-edited in the working tree. Dependencies still come from the
    shared venv.
    """
    dest.mkdir(parents=True, exist_ok=True)
    arch = subprocess.run(["git", "-C", str(root), "archive", rev, "engine/src"],
                          capture_output=True, check=True).stdout
    subprocess.run(["tar", "-x", "-C", str(dest)], input=arch, check=True)
    return dest / "engine" / "src"


def run_case(case: dict[str, Any], *, model: str | None, out: Path,
             log: Callable[[str], None], engine_src: Path | None = None) -> dict[str, Any]:
    root = repo_root()
    port = _free_port()
    data = Path(tempfile.mkdtemp(prefix=f"anvil-eval-{case['id']}-"))
    eng_bin = root / "engine" / ".venv" / "bin" / "anvil-engine"
    env = {**os.environ, "ANVIL_DATA": str(data)}
    if engine_src is not None:
        env["PYTHONPATH"] = str(engine_src) + os.pathsep + env.get("PYTHONPATH", "")
    eng = subprocess.Popen([str(eng_bin), "serve", "--port", str(port)], cwd=root / "engine",
                           env=env, stdout=open(out / f"{case['id']}.engine.log", "wb"),  # noqa: SIM115
                           stderr=subprocess.STDOUT, start_new_session=True)
    url = f"ws://127.0.0.1:{port}"
    rec: dict[str, Any] = {"id": case["id"], "kind": case["kind"], "question": case["question"]}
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
            if proj == "torch":
                c.call("project.open", {"path": str(root / "engine/examples/torch/torch.anvil.json")})
            elif proj:
                path = Path(str(resources.files("anvil_agent"))).parents[1] / "eval/projects"
                c.call("project.open", {"path": str((path / f"{proj}.anvil.json").resolve())})
            else:
                c.call("project.new", {"name": case["id"]})

        put: dict[str, dict[str, Any]] = {}
        init: dict[str, Any] = {}

        def on_event(ev: dict[str, Any]) -> None:
            if ev["type"] == "init":
                init.update(ev)
            if ev["type"] == "tool_call" and ev.get("tool") == "study_put":
                st = (ev.get("input") or {}).get("study")
                if isinstance(st, dict) and st.get("id"):
                    put[st["id"]] = st

        def on_proc(proc: Any) -> None:
            rss.agent_pid = proc.pid

        final = ask(case["question"], url=url, model=model, on_event=on_event,
                    transcript=str(out / f"{case['id']}.jsonl"), on_proc=on_proc)
        results = []
        with EngineClient(url, client_name="cli") as c:
            for sid in put:
                try:
                    results.append(c.call("study.result", {"id": sid}))
                except EngineError:
                    pass
        rec.update(_score(case, final, list(put.values()), results))
        rec["model"] = init.get("model")
        rec["turns"] = final.get("num_turns")
        rec["cost_usd"] = final.get("cost_usd")
        rec["answer"] = final.get("text") if final.get("type") == "final" else final
    except Exception as exc:  # noqa: BLE001 - one broken case must not lose the others
        rec.update({"pass": False, "error": f"{type(exc).__name__}: {exc}"})
    finally:
        rec["peak_rss_mb"] = rss.stop()
        eng.terminate()
        try:
            eng.wait(timeout=15)
        except subprocess.TimeoutExpired:
            eng.kill()
        import shutil

        shutil.rmtree(data, ignore_errors=True)
    rec["seconds"] = round(time.monotonic() - t0)
    log(f"  {case['id']:<14} {'PASS' if rec.get('pass') else 'FAIL'}  {rec['seconds']} s  "
        f"peak {rec['peak_rss_mb']['total_mb']} MiB (engine {rec['peak_rss_mb']['engine_mb']}, "
        f"agent {rec['peak_rss_mb']['agent_mb']})")
    return rec


def _score(case: dict[str, Any], final: dict[str, Any], studies: list[dict[str, Any]],
           results: list[dict[str, Any]]) -> dict[str, Any]:
    ureg = _ureg()
    text = final.get("text", "") if final.get("type") == "final" else ""
    first = next((ln for ln in text.splitlines() if ln.strip().strip("`")), "")
    nums = _numbers(results)
    crit: dict[str, Any] = {}
    detail: dict[str, Any] = {}

    if case["kind"] in ("number", "ambiguous"):
        alts = case.get("expect_any") or [case.get("expect") or []]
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
    if case["kind"] == "refuse":
        crit["refuse"] = bool(_REFUSE.search(first) or _REFUSE.search(text[:600]))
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


def load_cases() -> list[dict[str, Any]]:
    path = Path(str(resources.files("anvil_agent"))).parents[1] / "eval" / "cases.json"
    return list(json.loads(path.read_text())["cases"])


def run_eval(*, only: list[str] | None, jobs: int, model: str | None, out_dir: str | None,
             json_out: bool, log: Callable[[str], None], engine_rev: str | None = "HEAD") -> int:
    cases = [c for c in load_cases() if not only or c["id"] in only]
    if not cases:
        log("anvil eval: no cases selected")
        return 2
    root = repo_root()
    stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    base = Path(out_dir) if out_dir else root / "agent" / "eval" / "reports"
    runs = root / "agent" / "dev" / "data" / "eval" / stamp
    runs.mkdir(parents=True, exist_ok=True)
    base.mkdir(parents=True, exist_ok=True)
    prompt = (Path(str(resources.files("anvil_agent"))) / "prompts" / "ask.md").read_bytes()
    rev = subprocess.run(["git", "-C", str(root), "rev-parse", "--short", "HEAD"],
                         capture_output=True, text=True, check=False).stdout.strip()
    # Private engines run the shared checkout's engine source; record whether
    # someone had uncommitted engine edits, which makes the run unreproducible.
    dirty = subprocess.run(["git", "-C", str(root), "status", "--porcelain", "--", "engine"],
                           capture_output=True, text=True, check=False).stdout.split("\n")
    engine_dirty = [ln[3:] for ln in dirty if ln.strip()]
    if engine_dirty and not engine_rev:
        log(f"anvil eval: WARNING engine/ has {len(engine_dirty)} uncommitted changes and "
            "--engine-rev is off; this run is not reproducible from git")
    engine_src = None
    engine_at = "working tree"
    if engine_rev:
        engine_src = engine_snapshot(root, engine_rev, runs / "engine-snapshot")
        engine_at = subprocess.run(["git", "-C", str(root), "rev-parse", "--short", engine_rev],
                                   capture_output=True, text=True, check=True).stdout.strip()
    log(f"anvil eval: {len(cases)} cases, {jobs} at a time, engine at {engine_at}, "
        f"transcripts in {runs}")
    with cf.ThreadPoolExecutor(jobs) as ex:
        recs = list(ex.map(lambda c: run_case(c, model=model, out=runs, log=log,
                                              engine_src=engine_src), cases))
    models = sorted({r.get("model") or "?" for r in recs})
    report = {"timestamp": dt.datetime.now().isoformat(timespec="seconds"), "git": rev,
              "prompt_sha": hashlib.sha256(prompt).hexdigest()[:12], "models": models,
              "engine_rev": engine_at, "engine_dirty_ignored": engine_dirty if engine_rev else [],
              "engine_dirty": [] if engine_rev else engine_dirty,
              "passed": sum(bool(r.get("pass")) for r in recs), "total": len(recs),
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
        cols = ["numeric", "reported", "checks", "reading", "refuse", "sourced", "frozen"]
        print(f"{'case':<14} {'kind':<9} {'result':<6} " + " ".join(f"{c[:8]:<8}" for c in cols)
              + "  value vs expected")
        for r in recs:
            cr = r.get("criteria") or {}
            marks = " ".join(f"{('ok' if cr[c] else 'NO') if c in cr else '-':<8}" for c in cols)
            vals = "; ".join(
                f"{m['match']['value']:.4g} vs {m['expected']:.4g} {m['unit']}"
                if m.get("match") else f"none vs {m['expected']:.4g} {m['unit']}"
                for m in (r.get("detail") or {}).get("expect") or [])
            res = "PASS" if r.get("pass") else ("ENGINE" if r.get("engine_error") else "FAIL")
            print(f"{r['id']:<14} {r['kind']:<9} {res:<6} "
                  f"{marks}  {vals or r.get('error', '')}")
        print(f"\n{report['passed']}/{report['total']} passed ({report['engine_errors']} engine "
              f"errors) · engine {engine_at}"
              f"{' (DIRTY tree)' if engine_dirty and not engine_rev else ''} · models {', '.join(models)} · "
              f"prompt {report['prompt_sha']} · git {rev} · ${report['cost_usd']} equivalent")
    log(f"report: {path}")
    return 0 if report["passed"] == report["total"] else 1
