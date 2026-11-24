"""Replay proposals on a scratch engine before they are offered (manager, 2026-11-24).

A beginner pressed Apply on a proposal and got "invalid (1 errors)": the agent
had offered a change it never tried. The engine has no general dry-run
(requirements.eval only covers parameter overrides), so this module starts a
private engine on a free port with its own ANVIL_DATA, loads a copy of the
user's project, and applies each proposal to a fresh copy of it:

- every call must succeed;
- every study the proposal puts or patches must pass study.validate;
- hard geometry requirements must not newly fail.

A proposal that fails is dropped with the engine's own error text; one that
passes carries dry_run: "ok". The scratch engine never shares the user's data
directory: the engine autosaves to $ANVIL_DATA/session, which would clobber the
user's session. Only materials.db (tens of kB) and the mechanisms folder are
copied/linked in. Without a materials database the replay would invent errors
(unresolved properties), so it is skipped and proposals say dry_run: "not_run".
"""

from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

from .client import EngineClient, EngineError
from .jsonpatch import apply_patch


def _data_dir() -> Path:
    d = os.environ.get("ANVIL_DATA")
    if d:
        return Path(d)
    return Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share") / "anvil"


def _engine_bin() -> Path | None:
    env = os.environ.get("ANVIL_ENGINE_BIN")
    if env and Path(env).exists():
        return Path(env)
    here = Path(__file__).resolve()
    for root in here.parents:
        cand = root / "engine" / ".venv" / "bin" / "anvil-engine"
        if cand.exists():
            return cand
    found = shutil.which("anvil-engine")
    return Path(found) if found else None


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


# Manager condition (2026-11-24): a new engine per answer must never add an uncapped
# process. 700M covers start + project load + validate (measured, see the test);
# the engine's own budget is small because nothing here solves.
CAP_MB = 700
BUDGET = "256M"
MAX_LIFE_S = 300
# Calls that would solve, sweep or write files are never replayed.
NEVER = ("solve", "sweep", "export", "save")


def _die_with_parent() -> None:
    """Child side of Popen: SIGKILL this process when the agent process dies.

    PR_SET_PDEATHSIG survives execve, so it holds for systemd-run's exec of the
    engine. It fires when the creating THREAD exits; the dry run keeps that thread
    alive for the engine's whole life (it waits inside scratch_engine).
    """
    import ctypes
    import signal

    libc = ctypes.CDLL("libc.so.6", use_errno=True)
    libc.prctl(1, signal.SIGKILL)  # PR_SET_PDEATHSIG


@contextmanager
def scratch_engine(cap_mb: int = CAP_MB) -> Iterator[str]:
    """A private, capped, short-lived engine for replaying proposals; yields its URL."""
    eng = _engine_bin()
    src = _data_dir()
    if eng is None:
        raise EngineError("no anvil-engine binary for the dry run", kind="transport")
    if not (src / "materials.db").exists():
        raise EngineError(f"no materials.db in {src}", kind="transport")
    # A SIGKILLed agent cannot run its finally: sweep data dirs left by earlier runs.
    for old in Path(tempfile.gettempdir()).glob("anvil-dryrun-*"):
        try:
            if time.time() - old.stat().st_mtime > 600:
                shutil.rmtree(old, ignore_errors=True)
        except OSError:
            pass
    data = Path(tempfile.mkdtemp(prefix="anvil-dryrun-"))
    shutil.copy2(src / "materials.db", data / "materials.db")
    if (src / "mechanisms").is_dir():
        (data / "mechanisms").symlink_to(src / "mechanisms", target_is_directory=True)
    for name in ("workshop.json",):
        if (src / name).exists():
            shutil.copy2(src / name, data / name)
    if not shutil.which("systemd-run"):
        shutil.rmtree(data, ignore_errors=True)
        raise EngineError("no systemd-run: the dry-run engine cannot be capped, so it is not "
                          "started", kind="transport")
    port = _free_port()
    cmd = ["systemd-run", "--user", "--scope", "-q", "-p", f"MemoryMax={cap_mb}M",
           "-p", "MemorySwapMax=0", "-p", f"RuntimeMaxSec={MAX_LIFE_S}", "--",
           str(eng), "serve", "--port", str(port)]
    env = {**os.environ, "ANVIL_DATA": str(data), "ANVIL_MEM_BUDGET": BUDGET}
    proc = subprocess.Popen(cmd, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                            start_new_session=True, cwd=str(eng.parents[2]),
                            preexec_fn=_die_with_parent)
    try:
        for _ in range(120):
            try:
                with socket.create_connection(("127.0.0.1", port), timeout=0.3):
                    break
            except OSError:
                if proc.poll() is not None:
                    raise EngineError(f"dry-run engine exited {proc.returncode}",
                                      kind="transport") from None
                time.sleep(0.25)
        else:
            raise EngineError("dry-run engine did not start in 30 s", kind="transport")
        yield f"ws://127.0.0.1:{port}"
    finally:
        try:
            os.killpg(proc.pid, 15)
        except (ProcessLookupError, PermissionError):
            pass
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            os.killpg(proc.pid, 9)
        shutil.rmtree(data, ignore_errors=True)


def _doc(got: Any) -> tuple[dict[str, Any], str | None]:
    """project.get -> (document, path). The reply wraps it: {document, path, ...}."""
    if isinstance(got, dict):
        for k in ("document", "project"):
            if isinstance(got.get(k), dict):
                return got[k], got.get("path")
        return got, None
    return {}, None


def _errors(v: Any) -> list[str]:
    if not isinstance(v, dict):
        return []
    if v.get("ok") is True or v.get("status") in ("ok", "valid"):
        return []
    errs = v.get("errors") or []
    return [str(e.get("message") or e) if isinstance(e, dict) else str(e) for e in errs] or \
        ([str(v.get("status"))] if v.get("status") not in (None, "ok", "valid") else [])


def replay(c: EngineClient, path: Path, prop: dict[str, Any],
           studies: dict[str, dict[str, Any]], hard: set[str]) -> list[str]:
    """Apply one proposal to a fresh copy of the project. Returns the problems found."""
    c.call("project.open", {"path": str(path)})
    touched: set[str] = set()
    problems: list[str] = []
    if prop.get("kind") == "calls":
        for i, call in enumerate(prop.get("calls") or []):
            m, params = str(call.get("method")), call.get("params") or {}
            if any(w in m for w in NEVER):
                continue  # never solved/written here; the studies are validated below
            try:
                c.call(m, params)
            except EngineError as exc:
                problems.append(f"call {i + 1} {m} failed: {exc}")
                return problems
            if m == "study.put":
                sid = (params.get("study") or {}).get("id")
                if sid:
                    touched.add(sid)
    elif prop.get("kind") == "study_patch":
        sid = prop.get("study")
        base = studies.get(str(sid))
        if base is None:
            return [f"study {sid} does not exist"]
        try:
            new = apply_patch(json.loads(json.dumps(base)), prop.get("patch") or [])
            c.call("study.put", {"study": new})
        except (EngineError, ValueError, KeyError, IndexError, TypeError) as exc:
            return [f"patch does not apply: {exc}"]
        touched.add(str(sid))
    for sid in sorted(touched):
        try:
            v = c.call("study.validate", {"id": sid})
        except EngineError as exc:
            problems.append(f"study {sid} does not validate: {exc}")
            continue
        errs = _errors(v)
        if errs:
            problems.append(f"study {sid} is invalid ({len(errs)} error(s)): " + "; ".join(errs[:3]))
    if hard:
        try:
            ev = c.call("requirements.eval") or {}
            broken = [s.get("id") for s in ev.get("status") or []
                      if s.get("status") == "fail" and s.get("id") in hard]
            if broken:
                problems.append("breaks hard requirement(s) " + ", ".join(map(str, broken)))
        except EngineError:
            pass
    return problems


def check(props: list[dict[str, Any]], live: EngineClient
          ) -> tuple[list[dict[str, Any]], list[str]]:
    """Dry-run every model-changing proposal. Returns (kept, errors)."""
    todo = [p for p in props if p.get("kind") in ("calls", "study_patch")]
    if not todo:
        return props, []
    try:
        doc, proj_path = _doc(live.call("project.get"))
        studies = {}
        for s in (live.call("study.list") or {}).get("studies") or []:
            sid = s.get("id") if isinstance(s, dict) else s
            try:
                got = live.call("study.get", {"id": sid})
                studies[str(sid)] = got.get("study", got) if isinstance(got, dict) else got
            except EngineError:
                pass
        reqs = (live.call("requirements.list") or {}).get("requirements") or []
        before = live.call("requirements.eval") or {}
    except EngineError as exc:
        return [{**p, "dry_run": "not_run"} if p in todo else p for p in props], \
            [f"dry run not run: {exc}"]
    already = {s.get("id") for s in before.get("status") or [] if s.get("status") == "fail"}
    hard = {r.get("id") for r in reqs if r.get("hard")} - already
    # project.get lists studies by id; project.open would read ids as file names.
    doc = {**doc, "studies": list(studies.values())}
    # Beside the user's project when it has one, so relative paths (imported meshes)
    # resolve the same way; a hidden name, removed afterwards.
    where = Path(proj_path).parent if proj_path and os.access(Path(proj_path).parent, os.W_OK) \
        else None
    tmp = Path(tempfile.mkdtemp(prefix=".anvil-dryrun-", dir=where))
    path = tmp / "dryrun.anvil.json"
    path.write_text(json.dumps(doc))
    kept, errors = [], []
    try:
        with scratch_engine() as url, EngineClient(url, client_name="cli") as c:
            for p in props:
                if p not in todo:
                    kept.append(p)
                    continue
                problems = replay(c, path, p, studies, hard)
                if problems:
                    errors.append(f"dropped proposal {p.get('title')!r}: it was tried on a copy "
                                  "of the project and " + "; ".join(problems))
                else:
                    kept.append({**p, "dry_run": "ok"})
    except EngineError as exc:
        return [{**p, "dry_run": "not_run"} if p in todo else p for p in props], \
            [f"dry run not run: {exc}"]
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return kept, errors
