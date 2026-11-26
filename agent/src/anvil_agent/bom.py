"""Bill of materials matched against the user's workshop (contract sections 37 and 38).

The engine gives the facts (`geometry.bom`: per-part material, mass, oriented
bounding box, and each feature's manufacturing capability; plus the project's
purchased parts). This module only matches them against `workshop.get`:

- stock: a stock item of the same material whose size covers the part's
  oriented bounding box plus an allowance, in some orientation;
- capabilities: each feature's capability against the machine kinds the
  workshop has;
- purchased parts against the parts on hand.

Every line says have / short / buy, so the answer to "can I build this here"
is a table, not a guess.
"""

from __future__ import annotations

import re
from typing import Any

# Machining/handling allowance on each stock dimension (mm). A reading, not a rule:
# 1 mm per side for facing/cleanup on cut stock.
ALLOWANCE_MM = 2.0

# Which machine kinds (contract 37) can realise each capability (contract 38).
CAPABILITY_MACHINES: dict[str, set[str]] = {
    "milling_2_5d": {"cnc_mill", "printer_fdm", "printer_resin"},
    "turning": {"lathe"},
    "drilling": {"cnc_mill", "lathe", "hand"},
    "edge_radius": {"cnc_mill", "hand", "printer_fdm", "printer_resin"},
    "edge_chamfer": {"cnc_mill", "hand", "printer_fdm", "printer_resin"},
    "thin_wall": {"printer_fdm", "printer_resin", "cnc_mill"},
    "pocket": {"cnc_mill", "printer_fdm", "printer_resin"},
    "multi_axis_or_printing": {"printer_fdm", "printer_resin"},
    "printing_or_casting": {"printer_fdm", "printer_resin", "furnace"},
    # A plain extrusion: sawn and faced from bar, or printed (plastics only, by class).
    "cut_from_bar_stock": {"cnc_mill", "lathe", "hand", "printer_fdm", "printer_resin"},
}

# Which material classes each machine kind can work (engine 8d123fe: geometry.bom gives
# material.class). A printer cannot make a steel part however its features look; a
# furnace casts metal. A kind not listed works any class. A material with no class (a
# user's own, until set) is not filtered: the line says the class is unknown instead.
MACHINE_CLASSES: dict[str, set[str]] = {
    "printer_fdm": {"polymer", "elastomer", "composite"},
    "printer_resin": {"polymer"},
    "furnace": {"metal"},
}

# Preferred way to make a part of each class, in order: plastics print when a printer
# exists, else machine; metals machine (a furnace only for casting, which the BOM does
# not choose). The first route whose machines the workshop has wins.
ROUTES: dict[str, list[tuple[str, set[str]]]] = {
    "polymer": [("print", {"printer_fdm", "printer_resin"}), ("machine", {"cnc_mill", "lathe"})],
    "elastomer": [("print", {"printer_fdm"}), ("machine", {"cnc_mill", "lathe"})],
    "composite": [("print", {"printer_fdm"}), ("machine", {"cnc_mill", "lathe"})],
    "metal": [("machine", {"cnc_mill", "lathe"}), ("hand", {"hand"})],
}


def route(cls: str | None, kinds: set[str]) -> dict[str, Any]:
    if cls is None:
        return {"route": None, "machines": [], "why": "material class unknown"}
    for name, ms in ROUTES.get(cls, []):
        if ms & kinds:
            return {"route": name, "machines": sorted(ms & kinds)}
    return {"route": None, "machines": [],
            "why": f"no machine in the workshop makes {cls} parts"}


_DIM = re.compile(r"([-+]?\d+(?:\.\d+)?)\s*(mm|cm|m|in)\b", re.IGNORECASE)
_TO_MM = {"mm": 1.0, "cm": 10.0, "m": 1000.0, "in": 25.4}


def size_mm(text: str) -> list[float]:
    """'20 mm x 20 mm x 1 m' -> [20, 20, 1000]."""
    return [float(v) * _TO_MM[u.lower()] for v, u in _DIM.findall(str(text))]


def covers(stock: list[float], need: list[float], allowance: float = ALLOWANCE_MM) -> bool:
    """Does stock of these dimensions contain a box of `need` + allowance, in some orientation?

    Sorting both sides is exact for axis-aligned boxes: the best orientation
    pairs the largest with the largest.
    """
    if len(stock) < len(need) or not need:
        return False
    s, n = sorted(stock, reverse=True), sorted(need, reverse=True)
    return all(si >= ni + allowance for si, ni in zip(s, n))


def _obb_mm(part: dict[str, Any]) -> list[float]:
    # The engine's geometry.bom sends oriented_bbox_mm / bbox_mm (lists, mm). This read
    # only obb/oriented_bbox/bbox until 2026-11-26, so on a real engine every part had no
    # size and no stock ever matched; the unit tests' fake facts used the same wrong keys.
    for key in ("oriented_bbox_mm", "bbox_mm"):
        v = part.get(key)
        if isinstance(v, list) and len(v) == 3:
            return [float(d) for d in v]
    box = part.get("obb") or part.get("oriented_bbox") or part.get("bbox") or {}
    if isinstance(box, dict):
        dims = box.get("size") or box.get("dims") or box.get("extent_mm")
        if isinstance(dims, list):
            return [float(d) for d in dims]
    if isinstance(box, list) and len(box) == 3 and all(isinstance(d, (int, float)) for d in box):
        return [float(d) for d in box]
    if isinstance(box, list) and len(box) == 2:  # [[min], [max]] in mm
        return [abs(float(b) - float(a)) for a, b in zip(box[0], box[1])]
    return []


def match(facts: dict[str, Any], profile: dict[str, Any] | None) -> dict[str, Any]:
    profile = profile or {}
    kinds = {m.get("kind") for m in profile.get("machines") or []}
    stock = list(profile.get("stock") or [])
    rows, gaps = [], []
    for part in facts.get("parts") or []:
        m = part.get("material")
        mat = m.get("id") if isinstance(m, dict) else m
        cls = (m.get("class") or None) if isinstance(m, dict) else None
        usable = {k for k in kinds if cls is None or cls in MACHINE_CLASSES.get(k, {cls})}
        need = _obb_mm(part)
        fits = [s for s in stock if s.get("material_id") == mat and (s.get("qty") or 0) > 0
                and covers(size_mm(s.get("size", "")), need)]
        status = "have" if fits else ("short" if any(s.get("material_id") == mat for s in stock)
                                      else "buy")
        caps = []
        for f in part.get("features") or []:
            cap = f.get("capability")
            if not cap:
                continue
            fit = CAPABILITY_MACHINES.get(cap, set()) & kinds
            able = sorted(fit & usable)
            caps.append({"feature": f.get("id"), "capability": cap, "machines": able})
            if not able:
                why = (f"no machine in the workshop provides {cap}" if not fit else
                       f"{cap} needs {' or '.join(sorted(fit))}, which cannot work "
                       f"{mat} ({cls})")
                gaps.append({"need": f"{cap} for {part.get('id')}/{f.get('id')}",
                             "why": why, "severity": "high"})
        rows.append({"part": part.get("id"), "material": mat, "material_class": cls,
                     "mass_kg": part.get("mass_kg", part.get("mass")),
                     "stock_needed_mm": [round(d + ALLOWANCE_MM, 1) for d in sorted(need,
                                                                                   reverse=True)],
                     "stock": status,
                     "stock_match": fits[0] if fits else None,
                     "make": route(cls, kinds),
                     "min_wall_estimate": part.get("min_wall_estimate_mm",
                                                   part.get("min_wall_estimate")),
                     "capabilities": caps})
    have_parts = {str(p.get("name", "")).strip().lower(): p for p in profile.get("parts") or []}
    bought = []
    for p in facts.get("purchased") or []:
        h = have_parts.get(str(p.get("name", "")).strip().lower())
        need_q = p.get("qty") or 1
        have_q = (h or {}).get("qty") or 0
        bought.append({**p, "on_hand": have_q,
                       "status": "have" if have_q >= need_q else
                       ("short" if have_q else "buy")})
    return {"parts": rows, "purchased": bought, "gaps": gaps,
            "allowance_mm": ALLOWANCE_MM,
            "note": "stock match: same material, size covers the oriented bounding box plus "
                    f"{ALLOWANCE_MM} mm per dimension in some orientation; machines are "
                    "matched to the material's class (printers: plastics; furnace: metal), "
                    "and a material_class of null means unknown, so not filtered"}
