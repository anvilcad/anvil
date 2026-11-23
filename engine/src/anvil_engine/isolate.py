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
import traceback

from .expr import StudyError


def _vmsize() -> int:
    with open("/proc/self/status") as f:
        for line in f:
            if line.startswith("VmSize:"):
                return int(line.split()[1]) * 1024
    return 0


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


def _child(conn, payload, study, budget):
    try:
        project = _rebuild(payload)
        _preload()
        lim = _vmsize() + budget
        resource.setrlimit(resource.RLIMIT_AS, (lim, lim))
        from .study import StudyRun

        run = StudyRun(project, study)
        res = run.solve(lambda f, m: conn.send(("progress", f, m)))
        conn.send(("ok", res, run.blobs, run.sections))
    except StudyError as e:
        conn.send(("err", e.to_dict()))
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


def solve_in_child(project, study: dict, progress, lock=None):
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
    proc = ctx.Process(target=_child, args=(tx, payload, study, LS.budget()), daemon=True)
    proc.start()
    tx.close()
    try:
        while True:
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
                    raise exc
            elif not proc.is_alive():
                break
    finally:
        rx.close()
    proc.join(5)
    code = proc.exitcode
    if code is not None and code < 0:
        # killed by a signal: under RLIMIT_AS that is the memory cap (or the OOM killer)
        raise StudyError(f"the solve process was killed by signal {-code}, most likely at the memory cap "
                         f"({LS.budget() / 2**30:.2f} GiB budget). Use a coarser mesh_size.", "budget")
    raise StudyError(f"the solve process exited with code {code} without a result", "internal")
