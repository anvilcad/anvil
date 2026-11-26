"""`anvil study result` for a person: series summarized, and `--output EXPR` picks values.

trial2 (2026-11-26): an impact study's result printed 12,000 points per scalar
and the answer they wanted was the peak force; they wrote a script to take
max(|F|). The default view now gives, per series: points, initial, final, max
and min with the time (or increment) of each. `--output max(F_shin)` prints just
that, and `--series` (or --json) keeps the full arrays.

The MCP server does not use this: what the ask agent sees is measured by the
eval, and changing it is a prompt-level change.
"""

from __future__ import annotations

import math
import re
from typing import Any

FUNCS = ("initial", "final", "max", "min", "maxabs", "mean", "max_t", "min_t")
# FUNC(NAME) takes everything up to the LAST parenthesis: motion series are named
# like "omega(arm~block)", so max(omega(arm~block)) must work.
_EXPR = re.compile(r"^\s*(?:(\w+)\s*\((.+)\)|([\w.~]+))\s*$")


class OutputError(ValueError):
    pass


def _axis(series: dict[str, Any]) -> tuple[str, list[float]]:
    for key in ("times", "increments", "index"):
        if isinstance(series.get(key), list):
            return key, series[key]
    return "index", list(range(len(series.get("values") or [])))


def _stats(entry: dict[str, Any]) -> dict[str, Any] | None:
    s = entry.get("series")
    if not isinstance(s, dict):
        return None
    vals = [float(v) for v in s.get("values") or []]
    if not vals:
        return None
    key, ax = _axis(s)
    at = "t" if key == "times" else ("increment" if key == "increments" else "index")
    i_max = max(range(len(vals)), key=vals.__getitem__)
    i_min = min(range(len(vals)), key=vals.__getitem__)
    i_abs = max(range(len(vals)), key=lambda i: abs(vals[i]))
    t = (lambda i: ax[i] if i < len(ax) else i)
    return {"points": len(vals), "axis": key, "initial": vals[0], "final": vals[-1],
            "max": vals[i_max], f"{at}_max": t(i_max), "min": vals[i_min], f"{at}_min": t(i_min),
            "maxabs": abs(vals[i_abs]), f"{at}_maxabs": t(i_abs),
            "mean": math.fsum(vals) / len(vals)}


def summarize_result(result: dict[str, Any]) -> dict[str, Any]:
    """The result with every series replaced by its statistics."""
    scalars = result.get("scalars")
    if not isinstance(scalars, dict):
        return result
    out = {}
    for name, entry in scalars.items():
        st = _stats(entry) if isinstance(entry, dict) else None
        if st is None:
            out[name] = entry
            continue
        out[name] = {k: v for k, v in entry.items() if k != "series"} | {"series": st}
    note = ("series summarized: points, initial, final, max/min with their time; "
            "--series or --json for the full arrays, --output 'max(NAME)' for one value")
    return {**result, "scalars": out, "note": note}


def evaluate(expr: str, result: dict[str, Any]) -> dict[str, Any]:
    scalars = result.get("scalars") or {}
    if expr.strip() in scalars:  # a whole name, e.g. omega(arm~block): its final value
        expr_name = expr.strip()
        return evaluate(f"final({expr_name})", result) | {"expr": expr}
    m = _EXPR.match(expr)
    if not m:
        raise OutputError(f"--output {expr!r}: write NAME or FUNC(NAME), FUNC one of "
                          f"{', '.join(FUNCS)}")
    func, name = (m.group(1), m.group(2).strip()) if m.group(1) else ("final", m.group(3))
    if func not in FUNCS:
        raise OutputError(f"--output {expr!r}: no function {func!r}; use one of {', '.join(FUNCS)}")
    if name not in scalars:
        raise OutputError(f"--output {expr!r}: no output {name!r}; this result has "
                          f"{', '.join(sorted(scalars)) or 'no scalar outputs'}")
    entry = scalars[name]
    unit = entry.get("unit", "")
    st = _stats(entry)
    if st is None:
        if func in ("final", "initial", "max", "min", "mean"):
            return {"expr": expr, "value": entry.get("value"), "unit": unit}
        if func == "maxabs":
            return {"expr": expr, "value": abs(float(entry.get("value") or 0)), "unit": unit}
        raise OutputError(f"--output {expr!r}: {name} has one value, not a series, so it has no "
                          "time of a maximum")
    at = next(k for k in st if k.endswith("_max")).removesuffix("_max")
    axis_unit = "s" if at == "t" else ""
    if func in ("max_t", "min_t"):
        return {"expr": expr, "value": st[f"{at}_{func[:3]}"], "unit": axis_unit}
    out = {"expr": expr, "value": st[func], "unit": unit}
    if func in ("max", "min", "maxabs"):
        out[at] = st[f"{at}_{func}"]
    return out


def line(r: dict[str, Any]) -> str:
    at = next((k for k in ("t", "increment", "index") if k in r), None)
    unit = f" {r['unit']}" if r.get("unit") else ""
    tail = f" at {at} = {r[at]:g}{' s' if at == 't' else ''}" if at else ""
    v = r["value"]
    val = f"{v:.6g}" if isinstance(v, (int, float)) else str(v)
    return f"{r['expr']} = {val}{unit}{tail}"
