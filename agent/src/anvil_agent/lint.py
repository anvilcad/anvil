"""Agent-side lint of study documents, added to study.validate replies.

These are warnings the engine does not raise because they are about how a
study is authored, not whether it is solvable.

frozen_dimension: a constant with a length/area/volume unit whose value came
from measuring the geometry (or has no source). Such a constant silently goes
stale when a parameter changes, which defeats parametric modelling
(contract r12). Dimensions belong in project parameters or in
volume(region) / area(region) / length(edge_region).
"""

from __future__ import annotations

import re
from typing import Any

_LENGTH = r"(?:[kcmµu]?m|nm|in|ft|inch|meter|metre|millimeter|millimetre)"
_GEOM_UNIT = re.compile(
    rf"^\s*[-+0-9.eE]+\s*({_LENGTH})\s*(?:(?:\*\*|\^)?\s*([123]))?\s*$")
_GEOM_SOURCE = re.compile(r"geometry|measure|tessellat|pick|bbox|cad|model", re.I)


def _geom_power(value: Any) -> int | None:
    if isinstance(value, dict):
        value = f"{value.get('value')} {value.get('unit', '')}"
    if not isinstance(value, str):
        return None
    m = _GEOM_UNIT.match(value.replace("·", "*"))
    if not m:
        return None
    return int(m.group(2) or 1)


def lint_study(study: dict[str, Any]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for c in study.get("constants") or []:
        power = _geom_power(c.get("value"))
        if power is None:
            continue
        src = str(c.get("source") or "")
        if src.startswith("materials:"):
            continue
        if not src or _GEOM_SOURCE.search(src):
            what = {1: "length", 2: "area", 3: "volume"}[power]
            fn = {1: "length(edge_region) or a project parameter",
                  2: "area(region)", 3: "volume(region)"}[power]
            out.append({
                "where": f"constant {c.get('name')}",
                "kind": "frozen_dimension",
                "message": f"{what} {c.get('value')!r} is a fixed number taken from the geometry; "
                           "it will not follow parameter changes",
                "hint": f"express it with {fn} instead of a constant",
                "source": "agent lint",
            })
    return out


_MAT_SRC = re.compile(r"^materials:([^#\s]+)#([^@\s]+)(@\S+)?")


def copied_materials(study: dict[str, Any]) -> list[dict[str, Any]]:
    """A constant whose value was copied from the materials database stays that value when
    the part's material changes (exo-trial M25: studies kept PETG's yield after a switch to
    6061, and the safety factors compared against the wrong limit)."""
    out = []
    for c in study.get("constants") or []:
        m = _MAT_SRC.match(str(c.get("source") or ""))
        # No value = a reference, resolved at solve time (engine symbols.lookup_source):
        # that is the right way to pin a row. Only a value plus the citation is a copy.
        if not m or c.get("value") in (None, ""):
            continue
        mat, prop, row = m.group(1), m.group(2), m.group(3)
        out.append({
            "where": f"constant {c.get('name')}",
            "kind": "copied_material",
            "message": f"{c.get('name')} copies {prop} of {mat}"
                       + (f" (row {row[1:]})" if row else "")
                       + "; if the part's material changes, this value will not follow",
            "hint": "drop the value and keep the source: a constant with no value and source "
                    f"materials:{mat}#{prop}{row or ''} is looked up at solve time instead of "
                    "copied; better, use the material's own symbol so it follows the part",
            "source": "agent lint",
        })
    return out


def with_lint(validate_reply: Any, study: dict[str, Any] | None) -> Any:
    if not isinstance(validate_reply, dict) or not study:
        return validate_reply
    extra = lint_study(study) + copied_materials(study)
    if extra:
        validate_reply = {**validate_reply,
                          "warnings": list(validate_reply.get("warnings") or []) + extra}
    return validate_reply
