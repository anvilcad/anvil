"""The open project, summarised into the ask's opening context (turn reduction A).

63 eval asks opened with project_get, then region_list, then materials_get,
one model round trip each (about 3.2 s of model time per turn). The same
facts go into the context up front, read in code. Manager conditions
(2026-11-24): at most 6 KB; a "summary as of revision N" line so a stale read
shows; on a big project, material rows only for the parts the question names.
project_get and the other read tools stay available.
"""

from __future__ import annotations

import re
from typing import Any

MAX_BYTES = 6 * 1024
BIG_PROJECT_PARTS = 4
_UNVERIFIED = re.compile(r"from memory|not checked|unverified|assumed", re.IGNORECASE)


def _fmt(v: Any) -> str:
    if isinstance(v, float):
        return f"{v:.4g}"
    return str(v)


def _material_lines(mat: dict[str, Any]) -> list[str]:
    rows = []
    for prop, r in (mat.get("properties") or {}).items():
        if not isinstance(r, dict):
            continue
        cond = ", ".join(f"{k} {v}" for k, v in (r.get("conditions") or {}).items())
        flag = " (unverified source)" if _UNVERIFIED.search(str(r.get("source", ""))) else ""
        rows.append(f"    {prop} = {_fmt(r.get('value'))} {r.get('unit', '')}"
                    + (f" at {cond}" if cond else "")
                    + f"  [materials:{mat.get('id')}#{prop}@{r.get('row_id')}]{flag}")
    return rows


def summarise(got: dict[str, Any], materials: dict[str, dict[str, Any]],
              question: str, hidden: set[str] | None = None) -> str:
    """project.get reply + materials.get replies (by id) -> the summary text."""
    doc = got.get("document") or {}
    rev = got.get("revision")
    parts = doc.get("parts") or []
    stale = set(got.get("stale_studies") or [])
    out = [(f"Project summary as of revision {rev} (read before you started; call "
            "project_get if you change the model or need more):"),
           f"- name: {doc.get('name')}"]
    params = doc.get("parameters") or {}
    if params:
        out.append("- parameters: " + "; ".join(
            f"{n} = {v.get('value') if isinstance(v, dict) else v}"
            + (f" ({v['label']})" if isinstance(v, dict) and v.get("label") else "")
            for n, v in params.items()))
    if parts:
        out.append("- parts: " + "; ".join(
            f"{p.get('id')} ({p.get('material') or 'no material'}, "
            f"{len(p.get('features') or [])} features)" for p in parts))
    regions = doc.get("regions") or {}
    out.append("- regions: " + ("; ".join(
        f"{n} = {r.get('select')} on {r.get('part')}" for n, r in regions.items())
        if regions else "none named yet (name the faces you need: region_set, new names)"))
    # Studies hidden from this session (eval reference studies) are never named here.
    studies = [sid for s in doc.get("studies") or []
               if (sid := s if isinstance(s, str) else s.get("id")) not in (hidden or set())]
    if studies:
        out.append("- studies: " + ", ".join(f"{s}{' (stale)' if s in stale else ''}"
                                            for s in studies))
    # Material rows: all parts on a small project; on a big one only the parts the
    # question names (by part id or material id/name).
    q = question.lower()
    big = len(parts) > BIG_PROJECT_PARTS
    named = [p for p in parts if str(p.get("id", "")).lower() in q
             or str(p.get("material", "")).lower() in q
             or str((materials.get(str(p.get("material"))) or {}).get("name", "")).lower() in q]
    for_mats = named if big else parts
    seen: set[str] = set()
    mat_lines: list[str] = []
    for p in for_mats:
        mid = str(p.get("material") or "")
        if not mid or mid in seen or mid not in materials:
            continue
        seen.add(mid)
        m = materials[mid]
        mat_lines.append(f"  {mid} ({m.get('name', '')}):")
        mat_lines += _material_lines(m)
    if mat_lines:
        out.append("- material rows (cite them as given):")
        out += mat_lines
    elif big:
        out.append("- material rows: not listed for a project this size; the question names "
                   "no part. Use materials_get.")
    text = "\n".join(out)
    if len(text.encode()) > MAX_BYTES:
        cut = text.encode()[:MAX_BYTES - 120].decode(errors="ignore")
        text = cut.rsplit("\n", 1)[0] + "\n- (summary cut at 6 KB; use project_get, " \
            "region_list and materials_get for the rest)"
    return text


def build(client: Any, question: str, hidden: set[str] | None = None) -> str:
    got = client.call("project.get") or {}
    mats: dict[str, dict[str, Any]] = {}
    for p in (got.get("document") or {}).get("parts") or []:
        mid = p.get("material")
        if mid and mid not in mats:
            try:
                mats[mid] = client.call("materials.get", {"id": mid}) or {}
            except Exception:  # noqa: BLE001, S112 - a missing material just has no rows here
                continue
    return summarise(got, mats, question, hidden)
