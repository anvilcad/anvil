"""study.sweep: the engine runs a parameter sweep as one request (contract section 56, CR-33).

Points of a study with field equations are isolated solve children (as what-ifs), up to `workers` at a time,
each with budget/workers. A study without them runs its points in this process, one after another: a point
takes milliseconds and a child ~470 MB (exo-trial batch 5(a)); an explicit parallel=N still uses children.
The convergence rule (shared with motion's sweeps, section 54):
  1. checked: the baseline (no overrides), each swept parameter's two extremes, the points nearest each
     requirement's limit (or both points of a flip), and any point named in sweep_check;
  2. other points skip mesh/time convergence and are "inherited" from the checked ones;
  3. a failed check re-runs its axis neighbours with the check, else marks them "unverified";
  4. requirements, units and the energy balance run everywhere.
A sweep never replaces the study's own result.
"""

from __future__ import annotations

import copy
import itertools
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor

from .expr import StudyError
from .units import quantity

CONV_CHECKS = ("mesh_convergence", "time_convergence")
EXPIRY_S = 1800.0
_ids = itertools.count(1)


def _si(v, params):
    try:
        q = quantity(v, params)
        return float(q.to_base_units().magnitude)
    except NameError:
        raise  # a bug, never a fallback (silent-except audit, F14)
    except Exception:
        return None


def summarise(res: dict, outputs: list[str] | None) -> dict:
    """{name: {value, unit}} for scalars; series get initial/final/max/min/t_max/t_min."""
    out = {}
    for n, e in (res.get("scalars") or {}).items():
        if outputs and n not in outputs:
            continue
        ser = (e.get("series") or {}) if isinstance(e, dict) else {}
        vals, ts = ser.get("values"), ser.get("times") or ser.get("increments")
        if vals and ts and len(vals) > 1 and all(isinstance(v, (int, float)) for v in vals):
            k_max = max(range(len(vals)), key=lambda k: vals[k])
            k_min = min(range(len(vals)), key=lambda k: vals[k])
            out[n] = {"unit": e.get("unit"), "initial": vals[0], "final": vals[-1], "max": vals[k_max],
                      "min": vals[k_min], "t_max": ts[k_max], "t_min": ts[k_min]}
        else:
            out[n] = {"value": e.get("value") if isinstance(e, dict) else e,
                      "unit": e.get("unit") if isinstance(e, dict) else None}
    return out


class Sweep:
    def __init__(self, engine, sid: str, points: list[dict], outputs, parallel):
        self.e, self.sid, self.outputs = engine, sid, outputs
        self.points = [{"index": k, "overrides": dict(p.get("overrides") or {})} for k, p in enumerate(points)]
        self.id = f"{sid}~sweep{next(_ids)}"
        self.parallel = parallel
        self.revision = engine.p.revision
        self.started = time.time()
        self.handles: dict[int, dict] = {}
        self.cancelled = False
        self.lock = threading.Lock()
        self.status = "running"
        self.per_point_peak = None
        self.workers = 1
        # exo-trial batch 5(a): a study without field equations runs its points here, one after another (a
        # point takes milliseconds; each child costs ~470 MB). An explicit parallel=N is honoured as children.
        from .isolate import has_fields

        self.in_process = parallel == "auto" and not has_fields(engine.p.studies.get(sid))
        from .server import _origin

        self.origin = _origin()  # who started it: stamped on every progress notification (batch 7)

    # ---------------------------------------------------------------- planning
    def _split(self, ov: dict) -> tuple[dict, dict]:
        """(project overrides, study overrides): study parameters and constants are set in a study copy."""
        st = self.e.p.studies[self.sid]
        names = set((st.get("parameters") or {})) | {c.get("name") for c in st.get("constants") or []}
        return ({k: v for k, v in ov.items() if k not in names}, {k: v for k, v in ov.items() if k in names})

    def _study_for(self, sov: dict, with_conv: bool) -> dict:
        st = copy.deepcopy(self.e.p.studies[self.sid])
        for k, v in sov.items():
            if k in (st.get("parameters") or {}):
                st["parameters"][k] = v
            for c in st.get("constants") or []:
                if c.get("name") == k:
                    c["value"] = v
                    c["source"] = (c.get("source") or "") + " (sweep override)"
        if not with_conv:
            st["checks"] = [c for c in (st.get("checks") or []) if c not in CONV_CHECKS]
        return st

    def checked_indices(self) -> set[int]:
        """Rule 1 before any result: the baseline and each swept parameter's two extremes."""
        params = self.e.p.param_quantities()
        baselines = [p["index"] for p in self.points if not p["overrides"]]
        out = set(baselines)
        names = {n for p in self.points for n in p["overrides"]}
        st = self.e.p.studies[self.sid]
        current = {**{k: v for k, v in (st.get("parameters") or {}).items()},
                   **{c.get("name"): c.get("value") for c in st.get("constants") or [] if "value" in c},
                   **dict(self.e.p.doc.get("parameters") or {})}
        for n in names:
            vals = [(_si(p["overrides"][n], params), p["index"]) for p in self.points if n in p["overrides"]]
            # the baseline sits on every axis at the parameter's current value: it counts toward the extremes,
            # so a point just inside it is interior, not a second "extreme" (anvil-ba's case B)
            if baselines and n in current:
                vals += [(_si(current[n], params), b) for b in baselines]
            vals = [(v, i) for v, i in vals if v is not None]
            if vals:
                lo, hi = min(v for v, _ in vals), max(v for v, _ in vals)
                out |= {i for v, i in vals if v in (lo, hi)}
        return out

    # ---------------------------------------------------------------- running
    def _run_point(self, idx: int, with_conv: bool, budget: float | None) -> None:
        from .isolate import solve_in_child

        p = self.points[idx]
        pov, sov = self._split(p["overrides"])
        h: dict = {}
        self.handles[idx] = h
        try:
            if pov:
                self.e.p.check_overrides(pov)
            if self.in_process:
                from .isolate import solve_in_process

                res = solve_in_process(self.e.p, self._study_for(sov, with_conv), lock=self.e.p.lock,
                                       overrides=pov or None)
            else:
                res, _b, _s = solve_in_child(self.e.p, self._study_for(sov, with_conv), lambda f, m: None,
                                             lock=self.e.p.lock, overrides=pov or None, handle=h, budget=budget)
            p.update(status="ok", checks=res.get("checks", []), requirements=[
                c for c in res.get("checks", []) if str(c.get("name", "")).startswith("req:")],
                outputs=summarise(res, self.outputs),
                peak=(res.get("resources") or {}).get("peak_rss"))
            conv = [c for c in res.get("checks", []) if c.get("name") in CONV_CHECKS]
            if with_conv:
                p["convergence"] = "checked"
                p["convergence_failed"] = any(c.get("status") == "fail" for c in conv)
        except StudyError as err:
            p.update(status="cancelled" if err.kind == "cancelled" else "error", error=err.to_dict())
        except Exception as err:  # a point never takes the sweep down
            p.update(status="error", error={"kind": "internal", "message": f"{type(err).__name__}: {err}"})
        finally:
            self.handles.pop(idx, None)
            with self.lock:
                done = sum(1 for q in self.points if "status" in q)
            self.e.notify("study.sweep_progress", {"sweep_id": self.id, "done": done, "total": len(self.points),
                                                   "running": len(self.handles),
                                                   "point": {"index": idx, "overrides": p["overrides"]},
                                                   **self.origin})

    def _plan_workers(self) -> int:
        """Rule: min(points, floor(min(budget, available - headroom) / per-point peak), cores / threads)."""
        from . import solver as LS
        from .isolate import solve_threads

        if isinstance(self.parallel, int) and self.parallel >= 1:
            return self.parallel
        peak = self.per_point_peak or 1.0 * 2 ** 30
        avail = None
        try:
            with open("/proc/meminfo") as fh:
                for line in fh:
                    if line.startswith("MemAvailable:"):
                        avail = int(line.split()[1]) * 1024
        except OSError:
            pass
        room = LS.budget() if avail is None else min(LS.budget(), avail - 0.5 * 2 ** 30)
        by_mem = max(1, int(room // peak))
        by_cpu = max(1, (os.cpu_count() or 2) // max(1, solve_threads()))
        return max(1, min(len(self.points), by_mem, by_cpu))

    def run(self) -> None:
        from . import solver as LS

        checked = self.checked_indices()
        order = sorted(range(len(self.points)), key=lambda i: (i not in checked, i))
        if self.in_process:
            self.workers = 1
            for i in order:
                if self.cancelled:
                    break
                self._run_point(i, i in checked, None)
            self._finish_rule(checked, None)
            self._done()
            return
        # the first checked point alone: its measured peak sizes the workers for the rest
        first = order[0]
        self._run_point(first, first in checked, None)
        self.per_point_peak = self.points[first].get("peak")
        self.workers = self._plan_workers()
        budget = int(LS.budget() // self.workers)  # the child uses it as an integer byte count (setrlimit)
        rest = order[1:]
        with ThreadPoolExecutor(max_workers=self.workers) as ex:
            list(ex.map(lambda i: None if self.cancelled else self._run_point(i, i in checked, budget), rest))
        self._finish_rule(checked, budget)
        self._done()

    def _neighbours(self, idx: int) -> set[int]:
        """Points differing from idx in exactly one swept parameter, nearest on each side of that axis."""
        params = self.e.p.param_quantities()
        base = self.points[idx]["overrides"]
        out = set()
        for n in base:
            same_else = [p for p in self.points if p["index"] != idx and
                         {k: v for k, v in p["overrides"].items() if k != n} ==
                         {k: v for k, v in base.items() if k != n} and n in p["overrides"]]
            v0 = _si(base[n], params)
            below = [(v0 - _si(p["overrides"][n], params), p["index"]) for p in same_else
                     if _si(p["overrides"][n], params) is not None and _si(p["overrides"][n], params) < v0]
            above = [(_si(p["overrides"][n], params) - v0, p["index"]) for p in same_else
                     if _si(p["overrides"][n], params) is not None and _si(p["overrides"][n], params) > v0]
            out |= {min(below)[1]} if below else set()
            out |= {min(above)[1]} if above else set()
        return out

    def _finish_rule(self, checked: set[int], budget) -> None:
        # rule 1, requirement limits: where a requirement's status flips between axis neighbours, check both
        flips = set()
        for p in self.points:
            if p.get("status") != "ok":
                continue
            for q_idx in self._neighbours(p["index"]):
                q = self.points[q_idx]
                if q.get("status") != "ok":
                    continue
                a = {c["name"]: c.get("status") for c in p.get("requirements", [])}
                b = {c["name"]: c.get("status") for c in q.get("requirements", [])}
                if any(a.get(k) != b.get(k) for k in set(a) & set(b)):
                    flips |= {p["index"], q_idx}
        # rule 3: a failed check re-runs its axis neighbours with the check
        failed = {p["index"] for p in self.points if p.get("convergence_failed")}
        again = {i for f in failed for i in self._neighbours(f)} | flips
        again -= {p["index"] for p in self.points if p.get("convergence") == "checked"}
        for i in sorted(again):
            if self.cancelled:
                break
            self._run_point(i, True, budget)
            if self.points[i].get("status") != "ok" and i in {n for f in failed for n in self._neighbours(f)}:
                self.points[i]["convergence"] = "unverified"
        done_checked = [p["index"] for p in self.points if p.get("convergence") == "checked"]
        bad_near = {n for f in failed for n in self._neighbours(f)}
        for p in self.points:
            if "convergence" not in p and p.get("status") == "ok":
                if p["index"] in bad_near:
                    p["convergence"] = "unverified"
                else:
                    p["convergence"] = "inherited"
                    p["inherits_from"] = done_checked

    def _done(self) -> None:
        sts = [p.get("status") for p in self.points]
        self.status = ("cancelled" if self.cancelled else "ok" if all(s == "ok" for s in sts) else "partial")
        self.e.notify("study.sweep_done", {**self.report(), **self.origin})

    def report(self) -> dict:
        keep = ("index", "overrides", "status", "error", "checks", "requirements", "convergence", "inherits_from",
                "outputs")
        return {"sweep_id": self.id, "study": self.sid, "status": self.status, "workers": self.workers,
                "mode": "in_process" if self.in_process else "children",
                "per_point_peak": self.per_point_peak,
                "points": [{k: p[k] for k in keep if k in p} for p in self.points]}

    def expired(self) -> bool:
        return self.e.p.revision != self.revision or time.time() - self.started > EXPIRY_S

    def cancel(self) -> None:
        self.cancelled = True
        for h in list(self.handles.values()):
            h["cancelled"] = True
            proc = h.get("proc")
            if proc is not None and proc.is_alive():
                proc.kill()

    def check(self, indices: list[int]) -> None:
        from . import solver as LS

        for i in indices:
            if not 0 <= i < len(self.points):
                raise StudyError(f"sweep point {i} does not exist", "validation")
        for i in indices:
            self._run_point(i, True, LS.budget())
            if self.points[i].get("status") == "ok":
                self.points[i]["convergence"] = "checked"
                self.points[i].pop("inherits_from", None)
        self._done()
