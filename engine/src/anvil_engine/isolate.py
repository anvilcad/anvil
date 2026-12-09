"""Run a study solve in a child process under a hard memory cap (contract 23.1).

The child is started with "spawn", not fork: a fork of the threaded server
(or of a test process) inherits locks held by other threads (BLAS pools,
sqlite, logging) and deadlocked at 0% CPU on a futex. A spawned child
rebuilds the project from its document instead.

The child gets RLIMIT_AS = its address-space size at fork + the memory
budget, so a solve that outgrows the estimate is killed (or sees
MemoryError) instead of pushing the machine into swap. The parent stays
responsive and reports the failure as kind 'budget'.
"""

from __future__ import annotations

import multiprocessing as mp
import os
import resource
import threading
import time
import traceback

from .expr import StudyError

_THREAD_VARS = ("OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "MKL_NUM_THREADS")
_env_lock = threading.Lock()


def solve_threads() -> int:
    """BLAS/OpenMP threads for one solve child. Unpinned children on a shared
    box oversubscribe: a 22.7k-dof SuperLU factor took 7 s alone but >300 s with
    two 12-thread solves at once. Measured (README, Threads): 2 threads is best
    or within 6% of best alone, 2 or 3 parallel and under load; 4 only wins
    alone. Default max(1, cpu_count // 6), 2 on a 12-thread box."""
    v = os.environ.get("ANVIL_SOLVE_THREADS")
    if v:
        return max(1, int(v))
    return max(1, (os.cpu_count() or 1) // 6)


def _blas_threads() -> int | None:
    """What the loaded BLAS actually uses (threadpoolctl), not what was asked for."""
    try:
        from threadpoolctl import threadpool_info

        n = [i["num_threads"] for i in threadpool_info() if i.get("user_api") == "blas"]
        return max(n) if n else None
    except Exception:
        return None


def _vmsize() -> int:
    with open("/proc/self/status") as f:
        for line in f:
            if line.startswith("VmSize:"):
                return int(line.split()[1]) * 1024
    return 0


def _oom_first():
    """If the cgroup's OOM killer acts anyway, it takes this solve child, never the engine server: an unprivileged
    process may raise its own oom_score_adj."""
    try:
        with open("/proc/self/oom_score_adj", "w") as f:
            f.write("1000")
    except OSError:
        pass


def _preload():
    """Map every native library a solve may load *before* the cap: under
    RLIMIT_AS a lazily imported libgmsh fails with 'failed to map segment'."""
    import gmsh  # noqa: F401
    import pyamg  # noqa: F401
    import scipy.sparse.linalg  # noqa: F401
    import skfem  # noqa: F401
    import build123d  # noqa: F401
    from . import fem, mesh, post, study  # noqa: F401


def _rebuild(payload):
    from .materials import MaterialsDB
    from .project import Project

    p = Project(MaterialsDB(payload["db_path"]))
    p.doc = payload["doc"]
    p.studies = payload["studies"]
    p.path = payload["path"]
    p._invalidate(mark_stale=False)
    return p


def _die_with_parent(parent: int):
    """The solve child must not outlive the engine (a stopped engine left a 2.9 GB orphan): ask the
    kernel for SIGKILL when the parent goes (Linux prctl PR_SET_PDEATHSIG), and watch the parent pid
    in a thread for the window before that and for platforms without prctl."""
    import signal
    import threading
    import time

    try:
        import ctypes

        ctypes.CDLL("libc.so.6", use_errno=True).prctl(1, int(signal.SIGKILL))  # PR_SET_PDEATHSIG = 1
    except Exception:
        pass
    if os.getppid() != parent:
        os._exit(1)

    def watch():
        while True:
            if os.getppid() != parent:
                os._exit(1)
            time.sleep(1.0)

    threading.Thread(target=watch, daemon=True, name="parent-watchdog").start()


BLAS_OOM = b"Memory allocation still failed"  # OpenBLAS prints this and carries on: it never raises


class _Stderr:
    """Capture fd 2 for the solve and echo it back to the log afterwards. OpenBLAS reports a failed buffer
    allocation only by printing; the computation then continues in a broken state (anvil-ba's live run,
    2026-11-26: beginner-bracket died later with an unrelated TypeError). Seeing the line is the only signal."""

    def __init__(self, path: str | None = None):
        # a NAMED file the parent owns: if native code ends the process (OpenBLAS calls exit(1) on some
        # allocation failures), the parent still reads what was printed (trial2: "exited with code 1 without
        # a result", no reason, because an anonymous temp file died with the child)
        self.path = path

    def __enter__(self):
        import tempfile as _tf

        self.f = open(self.path, "w+b") if self.path else _tf.TemporaryFile()
        self.saved = os.dup(2)
        os.dup2(self.f.fileno(), 2)
        return self

    def text(self) -> bytes:
        os.dup2(self.saved, 2)
        self.f.seek(0)
        out = self.f.read()
        if out:
            os.write(2, out)  # the log keeps everything it would have had
        return out

    def __exit__(self, *exc):
        try:
            os.dup2(self.saved, 2)
            os.close(self.saved)
        finally:
            self.f.close()
        return False


def _blas_oom(budget) -> dict:
    return {"kind": "budget", "message": f"out of memory: the linear algebra library (OpenBLAS) could not allocate "
                                         f"its buffers under the {budget / 2**30:.2f} GiB budget, so nothing computed "
                                         "after that can be trusted; raise the budget or use a coarser mesh_size"}


def _child(conn, payload, study, budget, parent=None, errpath=None):
    if parent:
        _die_with_parent(parent)
    cap = _Stderr(errpath)
    try:
        project = _rebuild(payload)
        _preload()
        # RLIMIT_AS bounds what the child can MAP, the cgroup what is RESIDENT. The parent's budget leaves out this
        # child's own start (its libraries), so start + budget could pass memory.max and draw a cgroup OOM kill
        # instead of a MemoryError (manager-18, 2026-12-08; probe in a 3 GiB unit with a 0.9 GiB server: a clean
        # MemoryError at 2.9 of 3.0 GiB, 0.1-0.17 GiB to spare). Measured here, after the imports: the address
        # space may grow by no more than what the cgroup can still take, less the margin
        from . import solver as LS

        room = LS.cgroup_room()
        eff = int(budget) if room is None else int(max(min(budget, room - LS.CGROUP_MARGIN), 64 * 2 ** 20))
        lim = _vmsize() + eff
        resource.setrlimit(resource.RLIMIT_AS, (lim, lim))
        _oom_first()
        from .study import StudyRun

        run = StudyRun(project, study)
        with cap:
            try:
                if os.environ.get("ANVIL_TEST_FAKE_BLAS_OOM"):  # tests only: OpenBLAS's line, as it prints it
                    os.write(2, b"OpenBLAS error: Memory allocation still failed after 10 retries, giving up.\n")
                if os.environ.get("ANVIL_TEST_FAKE_EXIT1"):  # tests only: native code ending the process
                    os.write(2, b"OpenBLAS : Program is Terminated. Because you tried to allocate too many "
                                b"memory regions.\n")
                    os._exit(1)
                if os.environ.get("ANVIL_TEST_FAKE_PARTIAL_ERROR"):  # tests only: a failure that keeps diagnostics
                    err = StudyError("fake failure with diagnostics", "solver")
                    err.partial = {"topology": [{"equation": "el", "mass_search": {"probes": [{"counted": "fail"}]}}]}
                    raise err
                res = run.solve(lambda f, m: conn.send(("progress", f, m)))
            except Exception:
                if BLAS_OOM in cap.text():
                    conn.send(("err", _blas_oom(budget)))  # the cause, not what it broke later
                    return
                raise
            if BLAS_OOM in cap.text():
                conn.send(("err", _blas_oom(budget)))
                return
        res.setdefault("resources", {})["solve_threads"] = _blas_threads()
        res["resources"]["solve_limit"] = {"budget_bytes": int(budget), "cgroup_room_bytes": room,
                                           "address_space_growth_bytes": eff}
        conn.send(("ok", res, run.blobs, run.sections))
    except StudyError as e:
        d = e.to_dict()
        if getattr(e, "partial", None):
            d["partial"] = e.partial  # diagnostics a failed solve keeps (a topology search's probes)
        conn.send(("err", d))
    except MemoryError:
        conn.send(("err", {"kind": "budget", "message": "the solve hit the memory cap (RLIMIT_AS = budget) "
                                                         "and was stopped; use a coarser mesh_size"}))
    except BaseException as e:  # noqa: BLE001  report everything; the parent decides
        try:
            conn.send(("err", {"kind": "internal", "message": f"{type(e).__name__}: {e}",
                               "trace": traceback.format_exc()[-2000:]}))
        except Exception:
            pass
    finally:
        conn.close()
        os._exit(0)


def solve_in_process(project, study: dict, lock=None, overrides: dict | None = None) -> dict:
    """A what-if solve on a private copy of the project, in this process: for studies without field
    equations, where a spawned child (~470 MB of interpreter and libraries, measured) costs far more than
    the solve itself (milliseconds). Same copy and overrides as solve_in_child; no memory cap of its own."""
    import copy

    from .study import StudyRun

    if lock is not None:
        with lock:
            payload = {"doc": copy.deepcopy(project.doc), "studies": copy.deepcopy(project.studies),
                       "path": project.path, "db_path": str(project.db.path)}
    else:
        payload = {"doc": copy.deepcopy(project.doc), "studies": copy.deepcopy(project.studies),
                   "path": project.path, "db_path": str(project.db.path)}
    if overrides:
        payload["doc"].setdefault("parameters", {}).update(copy.deepcopy(overrides))
    return StudyRun(_rebuild(payload), study).solve()


def has_fields(study: dict | None) -> bool:
    """Field (FEM) work: a pde or eigen equation, or a field quantity."""
    st = study or {}
    return any(isinstance(e, dict) and e.get("kind") in ("pde", "eigen") for e in st.get("equations", []) or []) \
        or any(isinstance(q, dict) and q.get("kind") == "field" for q in st.get("quantities", []) or [])


# One solve child at a time per engine (r87; manager-18, 2026-11-26). Each child budgets the cap minus the server
# minus its own start, so two at once could together exceed the scope; t2-struct's c20k2 ran beside a second
# study for 2x its time and a 3.28 GB peak in a 3.5G scope. A second solve waits here, saying so.
_SOLVE_LOCK = threading.Lock()
_QUEUE_LOCK = threading.Lock()
_QUEUE: list[str] = []          # study ids waiting, in order
_RUNNING: dict = {}             # {"id": ..., "since": time}
QUEUE_NOTICE_EVERY = 45.0


def solve_queue() -> dict:
    """{running: {id, seconds} | None, queued: [ids]}: for engine.busy and anvil study status."""
    with _QUEUE_LOCK:
        run = dict(_RUNNING)
        q = list(_QUEUE)
    return {"running": {"id": run["id"], "seconds": round(time.time() - run["since"], 1)} if run else None,
            "queued": q}


def solve_in_child(project, study: dict, progress, lock=None, overrides: dict | None = None,
                   handle: dict | None = None, budget: float | None = None):
    """(results, blobs, sections) or raises StudyError (kind budget on a kill). Waits its turn: one solve child
    per engine; while queued, study.progress says behind what and for how long, and a cancel takes effect."""
    sid = str((study or {}).get("id", "study"))
    with _QUEUE_LOCK:
        _QUEUE.append(sid)
    t0, last = time.time(), None
    try:
        got = _SOLVE_LOCK.acquire(blocking=False)
        if not got:  # say so at once, then every QUEUE_NOTICE_EVERY seconds
            progress(0.0, f"queued behind {_RUNNING.get('id', 'another solve')}, 0:00")
            last = time.time()
        while not got and not _SOLVE_LOCK.acquire(timeout=1.0):
            if handle is not None and handle.get("cancelled"):
                raise StudyError("the solve was cancelled while queued", "cancelled")
            now = time.time()
            if last is None or now - last >= QUEUE_NOTICE_EVERY:
                el = int(now - t0)
                ahead = _RUNNING.get("id", "another solve")
                progress(0.0, f"queued behind {ahead}, {el // 60}:{el % 60:02d}")
                last = now
    finally:
        with _QUEUE_LOCK:
            _QUEUE.remove(sid)
    try:
        with _QUEUE_LOCK:
            _RUNNING.update(id=sid, since=time.time())
        return _solve_in_child_now(project, study, progress, lock, overrides, handle, budget)
    finally:
        with _QUEUE_LOCK:
            _RUNNING.clear()
        _SOLVE_LOCK.release()


def _solve_in_child_now(project, study: dict, progress, lock=None, overrides: dict | None = None,
                        handle: dict | None = None, budget: float | None = None):
    """(results, blobs, sections) or raises StudyError (kind budget on a kill)."""
    from . import solver as LS

    import copy

    ctx = mp.get_context("spawn")
    rx, tx = ctx.Pipe(duplex=False)
    if lock is not None:
        with lock:  # a consistent copy of the document
            payload = {"doc": copy.deepcopy(project.doc), "studies": copy.deepcopy(project.studies),
                       "path": project.path, "db_path": str(project.db.path)}
    else:
        payload = {"doc": copy.deepcopy(project.doc), "studies": copy.deepcopy(project.studies),
                   "path": project.path, "db_path": str(project.db.path)}
    if overrides:
        # what-if (contract section 29): the child rebuilds geometry from this copy only
        payload["doc"].setdefault("parameters", {}).update(copy.deepcopy(overrides))
    # a sweep running N children in parallel passes budget/N: each child must not think it owns it all
    import tempfile as _tf

    bud = int(budget) if budget else LS.budget()
    fd, errpath = _tf.mkstemp(prefix="anvil-solve-", suffix=".stderr")
    os.close(fd)
    proc = ctx.Process(target=_child, args=(tx, payload, study, bud, os.getpid(), errpath), daemon=True)
    # the spawned child reads these when its BLAS loads; the parent's BLAS is
    # already loaded, so the temporary change does not pin the parent
    n = str(solve_threads())
    with _env_lock:
        old = {k: os.environ.get(k) for k in _THREAD_VARS + ("ANVIL_SERVER_PID",)}
        os.environ.update({k: n for k in _THREAD_VARS})
        # the child sizes its budget to what the cgroup leaves after this server (solver.budget_parts)
        os.environ.setdefault("ANVIL_SERVER_PID", str(os.getpid()))
        try:
            proc.start()
        finally:
            for k, v in old.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v
    if handle is not None:
        handle["proc"] = proc  # study.cancel kills it
    tx.close()
    peak = [0]
    try:
        while True:
            peak[0] = max(peak[0], _hwm(proc.pid))
            if rx.poll(0.5):
                try:
                    msg = rx.recv()
                except EOFError:
                    break
                if msg[0] == "progress":
                    progress(msg[1], msg[2])
                elif msg[0] == "ok":
                    proc.join(10)
                    return msg[1], msg[2], msg[3]
                else:
                    proc.join(10)
                    err = msg[1]
                    exc = StudyError(err.get("message", "solve failed"), err.get("kind", "internal"), err.get("where"))
                    exc.trace = err.get("trace")  # internal errors: the child's traceback, for the log
                    exc.partial = err.get("partial")
                    raise exc
            elif not proc.is_alive():
                break
    finally:
        rx.close()
        tail = _tail(errpath)
        try:
            os.unlink(errpath)
        except OSError:
            pass
    proc.join(5)
    code = proc.exitcode
    if handle is not None and handle.get("cancelled"):
        raise StudyError("the solve was cancelled", "cancelled")
    raise _death(code, tail, peak[0], bud)


def _hwm(pid) -> int:
    """The process's peak resident memory so far (VmHWM), 0 once it is gone."""
    try:
        with open(f"/proc/{pid}/status") as f:
            for line in f:
                if line.startswith("VmHWM:"):
                    return int(line.split()[1]) * 1024
    except (OSError, ValueError, IndexError):
        pass
    return 0


def _tail(path, n: int = 6) -> list[str]:
    try:
        with open(path, "rb") as f:
            f.seek(0, 2)
            f.seek(max(0, f.tell() - 8192))
            lines = f.read().decode(errors="replace").splitlines()
    except OSError:
        return []
    return [ln.strip()[:300] for ln in lines if ln.strip()][-n:]


_OOM_WORDS = ("memory", "alloc", "Cannot allocate", "bad_alloc", "MemoryError")


def _death(code, tail: list[str], peak: int, budget: int) -> StudyError:
    """A solve child that ended without a result: say how, what it printed last, its peak against the budget,
    and whether that looks like memory (manager-18: never just "without a result")."""
    import signal as _sig

    if code is not None and code < 0:
        try:
            how = f"was killed by signal {-code} ({_sig.Signals(-code).name})"
        except ValueError:
            how = f"was killed by signal {-code}"
    else:
        how = f"exited with code {code}"
    oom = (peak >= 0.85 * budget) or any(w.lower() in ln.lower() for ln in tail for w in _OOM_WORDS) \
        or (code is not None and code == -9)
    msg = (f"the solve process {how} without a result; its peak memory was {peak / 2**30:.2f} GiB of the "
           f"{budget / 2**30:.2f} GiB budget")
    if oom:
        msg += "; likely out of memory: use a coarser mesh_size or raise ANVIL_MEM_BUDGET"
    if tail:
        msg += "; its last output: " + " | ".join(tail[-3:])
    return StudyError(msg, "budget" if oom else "internal")
