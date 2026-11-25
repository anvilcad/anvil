"""Geometry export and bill-of-materials facts (contract section 38).

STL and 3MF come from the absolute-deflection tessellation used everywhere
else (geometry.triangulate); STEP is the exact B-rep through build123d's
XCAF writer, so it carries part names and colours. Units are converted from
the engine's metres to the requested unit (mm by default).
"""

from __future__ import annotations

import io
import struct
import zipfile
from xml.sax.saxutils import escape

import numpy as np

from . import geometry as G
from .expr import StudyError
from .units import quantity

SCALE = {"mm": 1e3, "m": 1.0, "cm": 1e2, "in": 1 / 0.0254}
ANG = 0.35  # rad, angular deflection (stated in every export)


def _mesh(built, defl: float) -> tuple[np.ndarray, np.ndarray]:
    P, T = [], []
    for f in built.shape.faces():
        vs, ts = G.triangulate(f, defl, ANG)
        o = len(P)
        P.extend((v.X, v.Y, v.Z) for v in vs)
        T.extend((a + o, b + o, c + o) for a, b, c in ts)
    return np.asarray(P, dtype=float).reshape(-1, 3), np.asarray(T, dtype=np.int64).reshape(-1, 3)


def stl(parts: list, tol: float, unit: str) -> tuple[bytes, int]:
    """Binary STL of one or more parts [(id, built)]; header states the settings."""
    s = SCALE[unit]
    tris = []
    for _pid, b in parts:
        P, T = _mesh(b, tol)
        if len(T):
            tris.append(P[T] * s)
    tri = np.concatenate(tris) if tris else np.zeros((0, 3, 3))
    n = np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0])
    ln = np.linalg.norm(n, axis=1)
    n = n / np.where(ln > 0, ln, 1.0)[:, None]
    head = (f"anvil STL {unit}; chordal tol {tol * s:.4g} {unit}; angular {ANG} rad; "
            f"parts {','.join(p for p, _ in parts)}").encode()[:80].ljust(80, b" ")
    rec = np.zeros(len(tri), dtype=[("n", "<f4", 3), ("v", "<f4", (3, 3)), ("a", "<u2")])
    rec["n"], rec["v"] = n, tri
    return head + struct.pack("<I", len(tri)) + rec.tobytes(), len(tri)


def _color(project, pid):
    for p in project.doc.get("parts", []):
        if p.get("id") == pid:
            return p.get("color")
    return None


def step(parts: list, project) -> bytes:
    from build123d import Color, Compound, Unit, export_step

    kids = []
    for pid, b in parts:
        # the engine models in metres; build123d's STEP writer takes model units as mm and only labels the
        # file, so without the scale a 10 mm bar is written as a 0.01 mm one (caught by a read-back test)
        sh = b.shape.scale(1000.0)
        # a shape that was ever a build123d Compound(children=...) child keeps a parent link, copies too;
        # export_step then writes an empty DATA section (the app tessellates first, so every app user
        # hit it). Geometry no longer reparents; this detaches anyway.
        sh.parent = None
        sh.label = pid
        col = _color(project, pid)
        if col:
            try:
                sh.color = Color(col)
            except NameError:
                raise  # a bug, never a fallback (silent-except audit, F14)
            except Exception:
                pass
        kids.append(sh)
    buf = io.BytesIO()
    if not export_step(Compound(children=kids) if len(kids) > 1 else kids[0], buf, unit=Unit.MM):
        raise StudyError("STEP export failed")
    data = buf.getvalue()
    # an empty DATA section is a silent failure (a reviewer got a 314-byte motor_bracket.step next to a
    # good STL): refuse to hand it over
    if not any(k in data for k in (b"MANIFOLD_SOLID_BREP", b"BREP_WITH_VOIDS", b"SHELL_BASED_SURFACE_MODEL",
                                   b"ADVANCED_BREP_SHAPE_REPRESENTATION")):
        raise StudyError(f"STEP export produced no solid for {[pid for pid, _ in parts]} (empty DATA section); "
                         f"the STL export of the same parts still works")
    return data


def threemf(parts: list, tol: float, unit: str, project) -> tuple[bytes, int]:
    """3MF: one object per part, unit and settings in metadata (written directly, no dependency)."""
    s = SCALE[unit]
    unit_name = {"mm": "millimeter", "cm": "centimeter", "m": "meter", "in": "inch"}[unit]
    objs, items, ntri = [], [], 0
    meta = [("anvil:tessellation", f"chordal {tol * s:.4g} {unit}; angular {ANG} rad")]
    for k, (pid, b) in enumerate(parts, start=1):
        P, T = _mesh(b, tol)
        ntri += len(T)
        vx = "".join(f'<vertex x="{x:.6f}" y="{y:.6f}" z="{z:.6f}"/>' for x, y, z in P * s)
        tx = "".join(f'<triangle v1="{a}" v2="{c}" v3="{d}"/>' for a, c, d in T)
        objs.append(f'<object id="{k}" type="model" name="{escape(pid)}"><mesh><vertices>{vx}</vertices>'
                    f'<triangles>{tx}</triangles></mesh></object>')
        items.append(f'<item objectid="{k}"/>')
        mat = project.part_material(pid) if hasattr(project, "part_material") else None
        if mat:
            meta.append((f"anvil:part:{pid}:material", mat))
        col = _color(project, pid)
        if col:
            meta.append((f"anvil:part:{pid}:color", str(col)))
    md = "".join(f'<metadata name="{escape(n)}">{escape(v)}</metadata>' for n, v in meta)
    model = ('<?xml version="1.0" encoding="UTF-8"?>'
             f'<model unit="{unit_name}" xml:lang="en-US" '
             'xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02">'
             f'{md}<resources>{"".join(objs)}</resources><build>{"".join(items)}</build></model>')
    ct = ('<?xml version="1.0" encoding="UTF-8"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/'
          'content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.'
          'relationships+xml"/><Default Extension="model" ContentType="application/vnd.ms-package.'
          '3dmanufacturing-3dmodel+xml"/></Types>')
    rels = ('<?xml version="1.0" encoding="UTF-8"?><Relationships xmlns="http://schemas.openxmlformats.org/'
            'package/2006/relationships"><Relationship Target="/3D/3dmodel.model" Id="rel0" '
            'Type="http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel"/></Relationships>')
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", ct)
        z.writestr("_rels/.rels", rels)
        z.writestr("3D/3dmodel.model", model)
    return buf.getvalue(), ntri


def export(project, target, fmt: str, tolerance=None, units: str = "mm", split: bool = False,
           inline: bool = False, out_path: str | None = None, overwrite: bool = False) -> dict:
    if fmt not in ("stl", "step", "3mf"):
        raise StudyError(f"format must be stl, step or 3mf, not {fmt!r}")
    if units not in SCALE:
        raise StudyError(f"units must be one of {sorted(SCALE)}")
    all_ids = [p["id"] for p in project.doc.get("parts", [])]
    if target in (None, "all"):
        ids = all_ids
    elif isinstance(target, dict) and "part" in target:
        ids = [target["part"]]
    elif isinstance(target, dict) and "parts" in target:
        ids = list(target["parts"])
    else:
        raise StudyError('target is {"part": id}, {"parts": [..]} or "all"')
    bad = [i for i in ids if i not in all_ids]
    if bad or not ids:
        raise StudyError(f"unknown parts {bad}" if bad else "nothing to export")
    parts = []
    for pid in ids:
        b = project.built(pid)
        if b.shape is None:
            raise StudyError(f"part {pid!r} has no geometry to export")
        parts.append((pid, b))
    tol = float(quantity(tolerance).to("m").magnitude) if tolerance else 5e-5  # 0.05 mm default
    groups = [[p] for p in parts] if split else [parts]
    out_dir = out_file = None
    if out_path is not None:
        from .project import Project

        q = Project._absolute(out_path, "geometry.export")
        ext = {"stl": "stl", "step": "step", "3mf": "3mf"}.get(fmt, fmt)
        if len(groups) > 1 or q.is_dir():
            out_dir = q  # one file per part goes inside it
        elif q.suffix.lower().lstrip(".") in ("stl", "step", "stp", "3mf"):
            if q.suffix.lower().lstrip(".") not in (ext, "stp" if ext == "step" else ext):
                raise StudyError(f"path ends in {q.suffix} but the format is {fmt}", "validation")
            out_file = q
        else:
            out_file = q.with_name(f"{q.name}.{ext}")
    outs = []
    for grp in groups:
        name = grp[0][0] if len(grp) == 1 else (project.doc.get("name") or "project")
        if fmt == "stl":
            data, ntri = stl(grp, tol, units)
        elif fmt == "3mf":
            data, ntri = threemf(grp, tol, units, project)
        else:
            data, ntri = step(grp, project), None
        rec = {"parts": [p for p, _ in grp], "format": fmt, "bytes": len(data),
               "tolerance": None if fmt == "step" else f"{tol * 1e3:.4g} mm chordal, {ANG} rad angular",
               "units": units}
        if ntri is not None:
            rec["triangles"] = int(ntri)
        ext = {"stl": "stl", "step": "step", "3mf": "3mf"}[fmt]
        if out_path is not None:
            # exo-trial M29: an explicit, absolute output path; an existing file only with overwrite=true
            f = out_dir / f"{name}.{ext}" if out_dir is not None else out_file
            if f.exists() and not overwrite:
                raise StudyError(f"{f} exists; pass overwrite: true to replace it, or another path",
                                 "validation")
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_bytes(data)
            rec["path"] = str(f)
        elif inline or not project.path:
            import base64

            rec["data_b64"] = base64.b64encode(data).decode()
        else:
            from pathlib import Path

            d = Path(project.path).parent / "exports"
            d.mkdir(parents=True, exist_ok=True)
            f = d / f"{name}.{ext}"
            k = 1
            while f.exists():  # never overwrite silently
                f = d / f"{name}-{k}.{ext}"
                k += 1
            f.write_bytes(data)
            rec["path"] = str(f)
            if k > 1:  # M29: and say so
                rec["note"] = f"wrote {f.name} because {name}.{ext} exists"
        outs.append(rec)
    return {"files": outs}


CAPABILITY = {"extrude": "milling_2_5d", "revolve": "turning", "hole": "drilling", "fillet": "edge_radius",
              "chamfer": "edge_chamfer", "shell": "thin_wall", "sweep": "multi_axis_or_printing",
              "loft": "multi_axis_or_printing", "mesh_solid": "printing_or_casting"}


def _turned_axis(b):
    """The common axis if every face of the part is a cylinder on one axis or a plane across it (a stepped
    shaft), else None."""
    from OCP.BRepAdaptor import BRepAdaptor_Surface
    from OCP.GeomAbs import GeomAbs_Cylinder, GeomAbs_Plane

    axis = None
    planes = []
    for f in b.shape.faces():
        ad = BRepAdaptor_Surface(f.wrapped)
        t = ad.GetType()
        if t == GeomAbs_Cylinder:
            ax = ad.Cylinder().Axis()
            d = np.array([ax.Direction().X(), ax.Direction().Y(), ax.Direction().Z()])
            o = np.array([ax.Location().X(), ax.Location().Y(), ax.Location().Z()])
            if axis is None:
                axis = (d, o)
                continue
            d0, o0 = axis
            if abs(abs(float(d @ d0)) - 1) > 1e-9 or np.linalg.norm(np.cross(o - o0, d0)) > 1e-7:
                return None
        elif t == GeomAbs_Plane:
            n = ad.Plane().Axis().Direction()
            planes.append(np.array([n.X(), n.Y(), n.Z()]))
        else:
            return None
    if axis is None:
        return None
    return axis if all(abs(abs(float(n @ axis[0])) - 1) <= 1e-9 for n in planes) else None


def bom(project) -> dict:
    """Facts per part (section 38); matching against the workshop is the agent layer's."""
    out = []
    for p in project.doc.get("parts", []):
        pid = p["id"]
        b = project.built(pid)
        if b.shape is None:
            out.append({"id": pid, "error": "no geometry"})
            continue
        mat_id = project.part_material(pid)
        rec = project.db.prop(mat_id, "rho") if mat_id else None
        mrow = project.db.get(mat_id) if mat_id else None
        vol = float(b.shape.volume)
        rho = float(quantity(f"{rec['value']} {rec['unit']}").to("kg/m**3").magnitude) if rec else None
        bb = b.shape.bounding_box()
        feats, stock = [], []
        sketches = {f.get("id"): f for f in p.get("features", []) if f.get("op") == "sketch"}
        params = project.param_quantities()

        def mm(v):
            try:
                return round(float(quantity(v, params).to("mm").magnitude), 3)
            except NameError:
                raise  # a bug, never a fallback (silent-except audit, F14)
            except Exception:
                return v
        fabricable = True
        for f in p.get("features", []):
            op = f.get("op")
            if op == "sketch":
                continue
            cap = CAPABILITY.get(op)
            prm = {k: f[k] for k in ("d", "depth", "through", "r", "distance", "thickness", "axis", "angle")
                   if k in f}
            shapes = (sketches.get(f.get("sketch")) or {}).get("shapes", []) if op == "extrude" else []
            types = {sh.get("type") for sh in shapes if not sh.get("subtract")}
            if op == "extrude" and f.get("mode", "add") != "cut" and len(shapes) == 1 and types <= {"rect", "circle", "polygon"}:
                # a constant cross-section member: cut from stock (beginner review: a welded flat-bar bracket
                # was tagged "milling (2.5D), pockets")
                sh = shapes[0]
                # the length is the LONGEST of the three dimensions, whichever way the user drew it (a flat
                # bar is as often a 200x6 side profile extruded 24 as a 24x6 section extruded 200)
                if sh["type"] == "rect":
                    dims = sorted(x for x in (mm(sh.get("w")), mm(sh.get("h")), mm(f.get("distance")))
                                  if isinstance(x, float))
                    cap = "cut_from_bar_stock"
                    prm = {"section_mm": dims[:2], "length_mm": dims[-1]} if len(dims) == 3 else {}
                elif sh["type"] == "circle":
                    cap = "cut_from_round_bar"
                    prm = {"diameter_mm": mm(f"2*({sh.get('r')})"), "length_mm": mm(f.get("distance"))}
                else:
                    cap = "cut_from_plate"
                    prm = {"thickness_mm": mm(f.get("distance"))}
                stock.append({"feature": f.get("id"), "capability": cap, **prm})
            elif op == "extrude" and f.get("mode") == "cut" and types == {"circle"}:
                cap = "drilling"
                prm = {"diameter_mm": [mm(f"2*({sh.get('r')})") for sh in shapes], "depth": f.get("distance", "through")}
            elif op == "extrude" and f.get("mode") == "cut":
                cap, fabricable = "pocket", False
            elif op == "boolean" and f.get("mode", "cut") == "cut":
                cap, fabricable = "pocket", False
            elif op == "hole":
                cap = "drilling"
            elif op in ("fillet", "chamfer"):
                pass  # edge finishing: by hand or a tool, still fabricable
            else:
                fabricable = False
            if cap is None:
                continue
            feats.append({"id": f.get("id"), "op": op, "capability": cap, "params": prm})
        route = None
        axis = _turned_axis(b) if stock and fabricable and len(stock) > 1 and \
            all(pc["capability"] == "cut_from_round_bar" for pc in stock) else None
        if axis is not None:
            # exo-trial M22: a stepped shaft (coaxial round extrudes) was routed "join (weld or bolt)" two
            # slugs; every face is a coaxial cylinder or a plane across that axis, so it is turned from one bar
            dia = max(pc.get("diameter_mm") or 0 for pc in stock)
            length = round(sum(pc.get("length_mm") or 0 for pc in stock if isinstance(pc.get("length_mm"), float)), 3)
            steps = ["cut round bar to length", "turn the diameters"]
            if any(ft["capability"] == "drilling" for ft in feats):
                steps.append("drill")
            route = {"route": "turned_from_round_bar", "steps": steps,
                     "pieces": [{"capability": "turning", "bar_diameter_mm": dia, "length_mm": length}]}
            stock = []
        if stock and fabricable:
            steps = ["cut stock to length"]
            if any(ft["capability"] == "drilling" for ft in feats):
                steps.append("drill")
            if len(stock) > 1:
                steps.append("join (weld or bolt: the user's choice)")
            route = {"route": "fabricated_from_stock", "steps": steps, "pieces": stock}
        wall = G.min_wall_estimate(b)
        out.append({
            "id": pid, "name": p.get("name", pid), "color": p.get("color"),
            # class (metal, polymer, ...) is what routes a part to a process (exo-trial M22); None = unknown
            "material": {"id": mat_id, "name": (mrow or {}).get("name") if isinstance(mrow, dict) else None,
                         "class": (mrow or {}).get("class") if isinstance(mrow, dict) else None},
            "volume_m3": vol, "mass_kg": vol * rho if rho else None,
            # M22: never a bare None for the user to print as "None kg"
            "mass_note": None if rho else (f"mass unknown: no density for {mat_id}" if mat_id
                                           else "mass unknown: no material assigned"),
            "surface_area_m2": float(b.shape.area),
            "bbox_mm": [round(1e3 * (bb.max.X - bb.min.X), 4), round(1e3 * (bb.max.Y - bb.min.Y), 4),
                        round(1e3 * (bb.max.Z - bb.min.Z), 4)],
            "oriented_bbox_mm": [round(1e3 * x, 4) for x in sorted(G.obb_dims(b))],
            "min_wall_estimate_mm": None if wall["min_wall"] is None else round(1e3 * wall["min_wall"], 4),
            "min_wall_sampling_mm": None if wall["spacing"] is None else round(1e3 * wall["spacing"], 4),
            "features": feats, **({"fabrication": route} if route else {})})
    return {"parts": out, "purchased": project.doc.get("purchased", []),
            "gaps": ["threads are not modelled"]}
