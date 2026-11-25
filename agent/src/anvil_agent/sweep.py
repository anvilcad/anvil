"""One-at-a-time sensitivity sweeps over a study, client-side.

`anvil sweep STUDY --param h_flame=35:150 --param T_flame=1700:2250:3`

The study is copied into scratch ids (`<study>~sweep-<k>`), one per variant;
each is put, solved and read, then deleted. The user's study is never
modified. Variant 0 is the baseline; every other variant changes exactly one
parameter, so each output's swing can be attributed to one input. Not a full
grid: interactions between parameters are not explored, so the min-max of
an output is NOT a joint worst case, and the summary text says so.

What can be swept: study `parameters` and study `constants` (scratch copies
of the study), and project parameters (what-if solves of the study itself,
contract section 29: nothing is committed, the user's geometry is untouched).
"""

from __future__ import annotations

import copy
import re
import time
from collections.abc import Callable
from typing import Any

from .client import EngineClient, EngineError

_QTY = re.compile(r"^\s*([-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?)\s*(.*?)\s*$")


# Each variant is a full solve (the torch is ~35 s and up to ~1 GiB, a fine 3D
# mesh far more), and the team runs one heavy job at a time on a 15 GiB box.
MAX_VARIANTS = 9


class SweepError(Exception):
    pass


def _split(q: Any) -> tuple[float, str]:
    # {value, unit} and {value, source} are valid study parameters, and the value may be
    # text: {"value": "20.0", "source": ...} failed here (exo-trial F7).
    if isinstance(q, dict) and "value" in q:
        v, u = _split(q["value"])
        return v, u or str(q.get("unit") or "")
    if isinstance(q, (int, float)):
        return float(q), ""
    m = _QTY.match(str(q))
    if not m:
        raise SweepError(f"cannot read a number from {q!r}")
    return float(m.group(1)), m.group(2)


def _same(a: Any, b: Any) -> bool:
    try:
        va, ua = _split(a)
        vb, ub = _split(b)
        return ua == ub and abs(va - vb) <= 1e-12 * max(abs(va), abs(vb), 1.0)
    except Exception:  # noqa: BLE001 - not a quantity: compare as text
        return str(a).strip() == str(b).strip()


def parse_spec(spec: str) -> tuple[str, str | None]:
    """NAME=low:high[:n], or a bare NAME / NAME=:n that uses the input's own `range`."""
    if "=" not in spec:
        return spec.strip(), None
    name, rng = spec.split("=", 1)
    return name.strip(), rng.strip()


def _range_of(study: dict[str, Any], name: str) -> list[Any] | None:
    """The `range: [low, high]` an estimated constant or parameter declares, if any."""
    for c in study.get("constants") or []:
        if c.get("name") == name and isinstance(c.get("range"), list):
            return list(c["range"])
    p = (study.get("parameters") or {}).get(name)
    if isinstance(p, dict) and isinstance(p.get("range"), list):
        return list(p["range"])
    return None


def values_for(rng: str, current: Any) -> list[Any]:
    """'35:150', '35 W/(m**2*K):150 W/(m**2*K):3' -> values in the current value's form."""
    parts = rng.split(":")
    if len(parts) not in (2, 3):
        raise SweepError(f"range {rng!r} is not low:high[:n]")
    n = int(parts[2]) if len(parts) == 3 else 2
    if n < 2:
        raise SweepError("n must be at least 2")
    lo, lo_u = _split(parts[0])
    hi, hi_u = _split(parts[1])
    _, cur_u = _split(current)
    unit = lo_u or hi_u or cur_u
    if (lo_u and hi_u and lo_u != hi_u):
        raise SweepError(f"low and high have different units in {rng!r}")
    vals = [lo + (hi - lo) * i / (n - 1) for i in range(n)]
    if isinstance(current, dict):
        return [{"value": v, "unit": unit or current.get("unit", "1")} for v in vals]
    return [f"{v:.6g} {unit}".strip() for v in vals]


def _get(study: dict[str, Any], name: str) -> Any:
    if name in (study.get("parameters") or {}):
        return study["parameters"][name]
    for c in study.get("constants") or []:
        if c.get("name") == name:
            return c.get("value")
    return None


def _set(study: dict[str, Any], name: str, value: Any) -> None:
    if name in (study.get("parameters") or {}):
        study["parameters"][name] = value
        return
    for c in study.get("constants") or []:
        if c.get("name") == name:
            c["value"] = value
            src = str(c.get("source") or "")
            c["source"] = f"sweep variant of: {src}" if src else "sweep variant"
            return
    raise SweepError(f"{name} is not a parameter or constant of the study")


def _outputs(result: dict[str, Any], wanted: list[str] | None) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    for k, v in (result.get("scalars") or {}).items():
        if isinstance(v, dict) and isinstance(v.get("value"), (int, float)):
            out[k] = {"value": float(v["value"]), "unit": v.get("unit", "")}
    for k, f in (result.get("fields") or {}).items():
        rng = f.get("range") if isinstance(f, dict) else None
        if isinstance(rng, list) and len(rng) == 2:
            out[f"max({k})"] = {"value": float(rng[1]), "unit": f.get("unit", "")}
    if wanted:
        missing = [w for w in wanted if w not in out]
        if missing and not out:
            return {}
        out = {w: out[w] for w in wanted if w in out}
    return out


def sweep(client: EngineClient, study_id: str, specs: list[str], *,
          outputs: list[str] | None = None, keep: bool = False,
          on_point: Callable[[dict[str, Any]], None] | None = None,
          on_start: Callable[[dict[str, Any]], None] | None = None,
          workers: int | None = None) -> dict[str, Any]:
    got = client.call("study.get", {"id": study_id})
    base = got["study"] if isinstance(got, dict) and "study" in got else got
    plan: list[tuple[str | None, Any]] = [(None, None)]
    params: list[dict[str, Any]] = []
    for spec in specs:
        name, rng = parse_spec(spec)
        current = _get(base, name)
        project = False
        if current is None:
            proj = (client.call("project.get").get("document") or {}).get("parameters") or {}
            if name not in proj:
                raise SweepError(f"{name} is not a parameter or constant of study {study_id} "
                                 "or of the project")
            current, project = proj[name], True
            if rng is None or rng.startswith(":"):
                raise SweepError(f"{name} is a project parameter: give NAME=low:high")
        if rng is None or rng.startswith(":"):
            declared = _range_of(base, name)
            if declared is None or len(declared) != 2:
                raise SweepError(f"{name} has no range in the study; give NAME=low:high or add "
                                 f'"range": [low, high] to it')
            n = rng[1:] if rng else ""
            rng = f"{declared[0]}:{declared[1]}" + (f":{n}" if n else "")
        vals = values_for(rng, current)
        # A value equal to the current one is the baseline solve again: skip it (the live
        # lighter-flange run spent 2 of 5 solves re-solving the baseline this way).
        vals = [v for v in vals if not _same(v, current)]
        params.append({"name": name, "baseline": current, "values": vals, "project": project})
        plan += [((f"project:{name}" if project else name), v) for v in vals]

    if len(plan) > MAX_VARIANTS:
        raise SweepError(f"{len(plan)} solves requested; the cap is {MAX_VARIANTS} (baseline "
                         "included). Sweep fewer inputs or fewer points; each solve can be heavy.")
    if engine_sweeps(client):
        rep_ = _engine_sweep(client, study_id, plan, outputs, on_point, on_start,
                             _default_parallel(base, workers))
        rep_["params"] = params
        rep_["summary"] = summarize(rep_["points"])
        return rep_
    points: list[dict[str, Any]] = []
    made: list[str] = []
    t0 = time.monotonic()
    try:
        for k, (pname, value) in enumerate(plan):
            what_if = pname is not None and pname.startswith("project:")
            label = pname.split(":", 1)[1] if what_if and pname else pname
            point: dict[str, Any] = {"k": k, "param": label, "value": value, "n": len(plan)}
            if on_start:
                # The total is known: solve k+1 of n, with an ETA from the average so far.
                done = time.monotonic() - t0
                on_start({"k": k, "n": len(plan), "param": label, "value": value,
                          "elapsed_s": round(done),
                          "eta_s": round(done / k * (len(plan) - k)) if k else None})
            ts = time.monotonic()
            overrides: dict[str, Any] | None = None
            if what_if:
                target, overrides = study_id, {str(label): value}
                point["what_if"] = True
            else:
                st = copy.deepcopy(base)
                st["id"] = f"{study_id}~sweep-{k}"
                st["question"] = f"[sweep of {study_id}] " + str(base.get("question", ""))
                if pname is not None:
                    _set(st, pname, value)
                client.call("study.put", {"study": st})
                made.append(st["id"])
                target = st["id"]
            try:
                res = client.solve(target, overrides)
                point["status"] = res.get("status")
                point["failed_checks"] = [c["name"] for c in res.get("checks") or []
                                          if c.get("status") == "fail"]
                point["outputs"] = _outputs(res, outputs)
            except EngineError as exc:
                point["status"] = "error"
                point["error"] = str(exc)
                point["outputs"] = {}
            point["solve_s"] = round(time.monotonic() - ts, 1)
            points.append(point)
            if on_point:
                on_point(point)
    finally:
        if not keep:
            for sid in made:
                try:
                    client.call("study.delete", {"id": sid})
                except EngineError:
                    pass
    return {"study": study_id, "params": params, "points": points,
            "summary": summarize(points), "kept": made if keep else []}


NOT_CHECKED = "(not convergence-checked)"


def _default_parallel(study: dict[str, Any], workers: int | None) -> int | str:
    """The caller's workers, else "auto" for a field study and 1 for a purely algebraic one.
    An exo-trial sweep of an algebraic study spawned 4 workers of ~470 MB each for 12 ms
    solves (2026-11-25); until the engine runs those in-process, ask for one at a time."""
    if workers:
        return workers
    field = any(str(e.get("kind")) == "pde" for e in study.get("equations") or []
                if isinstance(e, dict))
    return "auto" if field else 1


def engine_sweeps(client: EngineClient) -> bool:
    """Does this engine run sweeps itself (contract 56, study.sweep)?"""
    try:
        info = client.call("engine.info") or {}
    except EngineError:
        return False
    return "study.sweep" in (info.get("methods") or [])


def _point_outputs(raw: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Section 56 outputs -> the {name: {value, unit}} shape summarize() reads. A series
    gives its final value under its name, and its extremes as max(name) / min(name)."""
    out: dict[str, dict[str, Any]] = {}
    for name, o in (raw or {}).items():
        if not isinstance(o, dict):
            continue
        unit = o.get("unit", "")
        if isinstance(o.get("value"), (int, float)):
            out[name] = {"value": float(o["value"]), "unit": unit}
            continue
        # min over time is usually the initial state (20 C): only on request (see caller).
        for key, label in (("final", name), ("max", f"max({name})"), ("min", f"min({name})")):
            if isinstance(o.get(key), (int, float)):
                out[label] = {"value": float(o[key]), "unit": unit}
        if isinstance(o.get("t_max"), (int, float)) and f"max({name})" in out:
            out[f"max({name})"]["t"] = o["t_max"]
    return out


def _engine_sweep(client: EngineClient, study_id: str, plan: list[tuple[str | None, Any]],
                  outputs: list[str] | None,
                  on_point: Callable[[dict[str, Any]], None] | None,
                  on_start: Callable[[dict[str, Any]], None] | None,
                  workers: int | str | None = None) -> dict[str, Any]:
    """One study.sweep request (contract 56): the engine checks convergence at the baseline,
    the extremes and requirement limits, and runs points in parallel within its budget."""
    reqs = []
    for pname, value in plan:
        name = pname.split(":", 1)[1] if pname and pname.startswith("project:") else pname
        reqs.append({"overrides": {} if name is None else {name: value}})
    t0 = time.monotonic()
    prev = client.on_notify

    def progress(method: str, params: dict[str, Any]) -> None:
        if method == "study.sweep_progress" and on_start:
            pt = params.get("point") or {}
            k = int(pt.get("index", params.get("done", 0)))
            ov = pt.get("overrides") or {}
            name, value = (next(iter(ov.items())) if ov else (None, None))
            done = int(params.get("done", 0))
            el = time.monotonic() - t0
            on_start({"k": k, "n": len(reqs), "param": name, "value": value,
                      "elapsed_s": round(el), "running": params.get("running"),
                      "eta_s": round(el / done * (len(reqs) - done)) if done else None})
        if prev:
            prev(method, params)

    client.on_notify = progress
    try:
        sid = (client.call("study.sweep", {"id": study_id, "points": reqs,
                                           **({"outputs": outputs} if outputs else {}),
                                           "parallel": workers or "auto"}) or {}).get("sweep_id")
        done = client.wait_for("study.sweep_done", lambda p: p.get("sweep_id") == sid)
    finally:
        client.on_notify = prev
    points: list[dict[str, Any]] = []
    for raw in done.get("points") or []:
        idx = int(raw.get("index", len(points)))
        pname, value = plan[idx] if idx < len(plan) else (None, None)
        label = pname.split(":", 1)[1] if pname and pname.startswith("project:") else pname
        conv = raw.get("convergence", "checked")
        point = {"k": idx, "param": label, "value": value, "n": len(plan),
                 "status": "ok" if raw.get("status") == "ok" else "error",
                 "error": raw.get("error"),
                 "failed_checks": [c["name"] for c in raw.get("checks") or []
                                   if c.get("status") == "fail"],
                 "outputs": {k: v for k, v in _point_outputs(raw.get("outputs") or {}).items()
                             if not k.startswith("min(") or k in (outputs or [])},
                 "convergence": conv, "inherits_from": raw.get("inherits_from")}
        if pname and pname.startswith("project:"):
            point["what_if"] = True
        if conv != "checked":
            # Contract 56 rule 5, in code: an unchecked point never reads as checked.
            point["note"] = NOT_CHECKED + (" (unverified: a neighbour failed its check)"
                                           if conv == "unverified" else
                                           "; run study_sweep_check on it before quoting it")
        points.append(point)
        if on_point:
            on_point(point)
    points.sort(key=lambda p: p["k"])
    return {"study": study_id, "points": points, "sweep_id": sid,
            "status": done.get("status"), "engine_sweep": True,
            "workers": done.get("workers"), "per_point_peak": done.get("per_point_peak"),
            "convergence": {"checked": [p["k"] for p in points if p["convergence"] == "checked"],
                            "inherited": [p["k"] for p in points
                                          if p["convergence"] == "inherited"],
                            "unverified": [p["k"] for p in points
                                           if p["convergence"] == "unverified"]}}


def summarize(points: list[dict[str, Any]]) -> list[dict[str, Any]]:
    base = next((p for p in points if p["param"] is None), None)
    if base is None:
        return []
    rows = []
    for name, b in (base.get("outputs") or {}).items():
        vals = [p["outputs"][name]["value"] for p in points if name in (p.get("outputs") or {})]
        swings: dict[str, float] = {}
        for p in points:
            if p["param"] is None or name not in (p.get("outputs") or {}):
                continue
            v = p["outputs"][name]["value"]
            lo, hi = swings.get(p["param"] + ".lo", v), swings.get(p["param"] + ".hi", v)
            swings[p["param"] + ".lo"], swings[p["param"] + ".hi"] = min(lo, v, b["value"]), \
                max(hi, v, b["value"])
        per = {k[:-3]: swings[k[:-3] + ".hi"] - swings[k[:-3] + ".lo"]
               for k in swings if k.endswith(".lo")}
        dom = max(per, key=lambda k: per[k]) if per and max(per.values()) > 0 else None
        rows.append({"output": name, "unit": b["unit"], "baseline": b["value"],
                     "min": min(vals), "max": max(vals), "swing_by_param": per,
                     "dominant": dom,
                     "text": f"{name} {min(vals):.4g}–{max(vals):.4g} {b['unit']}"
                             + (f", dominated by {dom}" if dom and len(per) > 1 else
                                " (insensitive to the swept inputs)" if dom is None else "")
                             # Not a joint range: never let this read as a worst case.
                             + ("; one-at-a-time, combined extremes not explored"
                                if len(per) > 1 else "")})
    return rows


MAX_GRID = 25


def _axis(client: EngineClient, base: dict[str, Any], study_id: str, spec: str
          ) -> dict[str, Any]:
    """One grid axis: its name, current value, values (the current one kept: a grid needs
    the full product), and whether it is a project parameter (a what-if override)."""
    name, rng = parse_spec(spec)
    current, project = _get(base, name), False
    if current is None:
        proj = (client.call("project.get").get("document") or {}).get("parameters") or {}
        if name not in proj:
            raise SweepError(f"{name} is not a parameter or constant of study {study_id} "
                             "or of the project")
        current, project = proj[name], True
    if rng is None or rng.startswith(":"):
        declared = _range_of(base, name)
        if project or declared is None or len(declared) != 2:
            raise SweepError(f"{name}: give NAME=low:high[:n]")
        n = rng[1:] if rng else ""
        rng = f"{declared[0]}:{declared[1]}" + (f":{n}" if n else "")
    return {"name": name, "baseline": current, "values": values_for(rng, current),
            "project": project}


def grid_sweep(client: EngineClient, study_id: str, specs: list[str], *,
               outputs: list[str] | None = None, workers: int | None = None,
               on_point: Callable[[dict[str, Any]], None] | None = None,
               on_start: Callable[[dict[str, Any]], None] | None = None) -> dict[str, Any]:
    """Every combination of two or more axes (exo-trial batch 5). Unlike one-at-a-time,
    combined extremes are explored, so the reported range is a joint one."""
    import itertools

    if len(specs) < 2:
        raise SweepError("a grid needs two or more --param axes; use the default mode for one")
    got = client.call("study.get", {"id": study_id})
    base = got["study"] if isinstance(got, dict) and "study" in got else got
    axes = [_axis(client, base, study_id, s) for s in specs]
    combos = [dict(zip([a["name"] for a in axes], vals))
              for vals in itertools.product(*[a["values"] for a in axes])]
    combos = [c for c in combos if not all(_same(c[a["name"]], a["baseline"]) for a in axes)]
    plan: list[dict[str, Any]] = [{}, *combos]
    if len(plan) > MAX_GRID:
        raise SweepError(f"{len(plan)} solves (baseline included); the grid cap is {MAX_GRID}. "
                         "Use fewer values per axis (NAME=low:high:3).")
    project_axes = {a["name"] for a in axes if a["project"]}
    t0 = time.monotonic()
    raw_points: list[dict[str, Any]] = []
    meta: dict[str, Any] = {}
    if engine_sweeps(client):
        prev = client.on_notify

        def progress(method: str, params: dict[str, Any]) -> None:
            if method == "study.sweep_progress" and on_start:
                done = int(params.get("done", 0))
                el = time.monotonic() - t0
                on_start({"k": int((params.get("point") or {}).get("index", done)),
                          "n": len(plan), "param": None, "value": None,
                          "elapsed_s": round(el), "running": params.get("running"),
                          "eta_s": round(el / done * (len(plan) - done)) if done else None})
            if prev:
                prev(method, params)

        client.on_notify = progress
        try:
            sid = (client.call("study.sweep", {
                "id": study_id, "points": [{"overrides": o} for o in plan],
                **({"outputs": outputs} if outputs else {}),
                "parallel": _default_parallel(base, workers)}) or {}).get("sweep_id")
            done_ = client.wait_for("study.sweep_done", lambda p: p.get("sweep_id") == sid)
        finally:
            client.on_notify = prev
        meta = {"sweep_id": sid, "status": done_.get("status"), "engine_sweep": True,
                "workers": done_.get("workers"), "per_point_peak": done_.get("per_point_peak")}
        for r in done_.get("points") or []:
            raw_points.append({"k": int(r.get("index", len(raw_points))),
                               "status": "ok" if r.get("status") == "ok" else "error",
                               "error": r.get("error"),
                               "convergence": r.get("convergence", "checked"),
                               "outputs": {k: v for k, v in
                                           _point_outputs(r.get("outputs") or {}).items()
                                           if not k.startswith("min(") or k in (outputs or [])}})
    else:
        made: list[str] = []
        try:
            for k, combo in enumerate(plan):
                if on_start:
                    el = time.monotonic() - t0
                    on_start({"k": k, "n": len(plan), "param": None, "value": None,
                              "elapsed_s": round(el),
                              "eta_s": round(el / k * (len(plan) - k)) if k else None})
                st = copy.deepcopy(base)
                st["id"] = f"{study_id}~grid-{k}"
                for name, v in combo.items():
                    if name not in project_axes:
                        _set(st, name, v)
                over = {n: v for n, v in combo.items() if n in project_axes} or None
                client.call("study.put", {"study": st})
                made.append(st["id"])
                try:
                    res = client.solve(st["id"], over)
                    raw_points.append({"k": k, "status": res.get("status"),
                                       "convergence": "checked",
                                       "outputs": _outputs(res, outputs)})
                except EngineError as exc:
                    raw_points.append({"k": k, "status": "error", "error": str(exc),
                                       "outputs": {}})
        finally:
            for sid_ in made:
                try:
                    client.call("study.delete", {"id": sid_})
                except EngineError:
                    pass
    points = []
    for rp in sorted(raw_points, key=lambda p: p["k"]):
        combo = plan[rp["k"]] if rp["k"] < len(plan) else {}
        values = {a["name"]: combo.get(a["name"], a["baseline"]) for a in axes}
        pt = {**rp, "values": values, "n": len(plan)}
        if rp.get("convergence", "checked") != "checked":
            pt["note"] = NOT_CHECKED
        points.append(pt)
        if on_point:
            on_point(pt)
    return {"study": study_id, "mode": "grid", "axes": axes, "points": points,
            "summary": grid_summary(axes, points), **meta}


def grid_summary(axes: list[dict[str, Any]], points: list[dict[str, Any]]
                 ) -> list[dict[str, Any]]:
    """Per output: the joint range over the grid, and for two axes a 2-D table."""
    names = sorted({k for p in points for k in (p.get("outputs") or {})})
    rows = []
    for name in names:
        vals = [(p["values"], p["outputs"][name]) for p in points if name in p.get("outputs", {})]
        if not vals:
            continue
        nums = [v["value"] for _, v in vals]
        unit = vals[0][1].get("unit", "")
        lo = min(vals, key=lambda x: x[1]["value"])
        hi = max(vals, key=lambda x: x[1]["value"])
        fmt = lambda d: ", ".join(f"{k}={v}" for k, v in d.items())  # noqa: E731
        row: dict[str, Any] = {
            "output": name, "unit": unit, "min": min(nums), "max": max(nums),
            "text": f"{name} {min(nums):.4g}–{max(nums):.4g} {unit} over the grid (a joint "
                    f"range: combined extremes included); lowest at {fmt(lo[0])}, highest at "
                    f"{fmt(hi[0])}"}
        if len(axes) == 2:
            a, b = axes[0]["name"], axes[1]["name"]
            av = list(dict.fromkeys(str(v[a]) for v, _ in vals))
            bv = list(dict.fromkeys(str(v[b]) for v, _ in vals))
            cell = {(str(v[a]), str(v[b])): o["value"] for v, o in vals}
            row["table"] = {"rows": a, "cols": b, "row_values": av, "col_values": bv,
                            "cells": [[cell.get((x, y)) for y in bv] for x in av]}
        rows.append(row)
    return rows


def render_table(row: dict[str, Any]) -> str:
    t = row.get("table")
    if not t:
        return ""
    w = max([len(str(x)) for x in t["row_values"]] + [len(t["rows"])]) + 1
    cw = max([len(str(y)) for y in t["col_values"]] + [10])
    head = f"{t['rows'] + ' \\\\ ' + t['cols']:<{w + 4}}" + "".join(
        f"{y:>{cw + 2}}" for y in t["col_values"])
    lines = [f"{row['output']} [{row['unit']}]", head]
    for x, cells in zip(t["row_values"], t["cells"]):
        lines.append(f"{x:<{w + 4}}" + "".join(
            f"{(f'{c:.4g}' if isinstance(c, (int, float)) else '-'):>{cw + 2}}" for c in cells))
    return "\n".join(lines)
