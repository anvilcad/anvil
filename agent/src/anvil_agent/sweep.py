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
    if isinstance(q, dict) and isinstance(q.get("value"), (int, float)):
        return float(q["value"]), str(q.get("unit") or "")
    if isinstance(q, (int, float)):
        return float(q), ""
    m = _QTY.match(str(q))
    if not m:
        raise SweepError(f"cannot read a number from {q!r}")
    return float(m.group(1)), m.group(2)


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
          on_start: Callable[[dict[str, Any]], None] | None = None) -> dict[str, Any]:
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
        params.append({"name": name, "baseline": current, "values": vals, "project": project})
        plan += [((f"project:{name}" if project else name), v) for v in vals]

    if len(plan) > MAX_VARIANTS:
        raise SweepError(f"{len(plan)} solves requested; the cap is {MAX_VARIANTS} (baseline "
                         "included). Sweep fewer inputs or fewer points; each solve can be heavy.")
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
