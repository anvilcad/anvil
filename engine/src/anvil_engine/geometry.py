"""Feature-history replay with build123d, stable face refs, tessellation.

Geometry is built in SI metres so it shares a frame with the physics.

Face refs ("e1.top", "e1.side.2", "h1.wall", "f3") name faces by the feature
that created them and a role inside that feature. After every rebuild each face
of the final solid is attributed to the *latest* feature whose candidate face
geometrically contains it (sample point on the face lies on the candidate
surface). Topological indices change on rebuild; this attribution does not, as
long as the face still exists.
"""

from __future__ import annotations

import copy
import math
import re
from dataclasses import dataclass, field
from typing import Any

import numpy as np
from build123d import (
    Axis,
    Circle,
    Compound,
    Face,
    GeomType,
    Location,
    Plane,
    Polygon,
    Rectangle,
    Solid,
    Vector,
    Wire,
    Edge,
    extrude as b_extrude,
    revolve as b_revolve,
    offset as b_offset,
)

from .units import UnitError, quantity, si

TOL = 1e-7  # metres; OCC default precision


class GeometryError(Exception):
    pass


import re as _re

_PROFILE = _re.compile(r"^([A-Za-z_][\w-]*)\.profile\[(\d+)\]$")


# ---------------------------------------------------------------- helpers

def _len(v, params) -> float:
    try:
        q = quantity(v, params)
    except UnitError as e:
        raise GeometryError(str(e)) from e
    if q.dimensionless:
        if float(q.magnitude) == 0.0:
            return 0.0
        raise GeometryError(f"length {v!r} has no unit")
    try:
        return float(q.to("m").magnitude)
    except Exception as e:
        raise GeometryError(f"{v!r} is not a length: {e}") from e


def _angle(v, params, default=None) -> float:
    if v is None:
        if default is None:
            raise GeometryError("missing angle")
        return default
    q = quantity(v, params)
    if q.dimensionless:
        return float(q.magnitude)  # bare number = degrees
    return float(q.to("degree").magnitude)


def _vec3(v, params) -> Vector:
    return Vector(*[_len(c, params) for c in v])


def _pt2(v, params) -> tuple[float, float]:
    if v is None:
        return (0.0, 0.0)
    return (_len(v[0], params), _len(v[1], params))


def triangulate(f: Face, deflection: float, angular: float = 0.35):
    """Absolute-deflection triangulation of one face. build123d's own
    tessellate() passes isRelative=True to BRepMesh, which makes small
    tolerances explode (40k triangles on a 0.5 mm fillet), so we call it here."""
    from OCP.BRep import BRep_Tool
    from OCP.BRepMesh import BRepMesh_IncrementalMesh
    from OCP.BRepTools import BRepTools
    from OCP.TopAbs import TopAbs_Orientation
    from OCP.TopLoc import TopLoc_Location

    BRepTools.Clean_s(f.wrapped)
    BRepMesh_IncrementalMesh(f.wrapped, deflection, False, angular, True)
    loc = TopLoc_Location()
    poly = BRep_Tool.Triangulation_s(f.wrapped, loc)
    if poly is None:
        return [], []
    trsf = loc.Transformation()
    rev = f.wrapped.Orientation() == TopAbs_Orientation.TopAbs_REVERSED
    verts = [Vector(*(lambda q: (q.X(), q.Y(), q.Z()))(poly.Node(i).Transformed(trsf)))
             for i in range(1, poly.NbNodes() + 1)]
    tris = []
    for t in poly.Triangles():
        a, b, c = t.Value(1) - 1, t.Value(2) - 1, t.Value(3) - 1
        tris.append((a, c, b) if rev else (a, b, c))
    return verts, tris


def face_sample_point(f: Face) -> Vector:
    """A point guaranteed (to tessellation accuracy) to lie on the trimmed face."""
    try:
        bb = f.bounding_box()
        verts, tris = triangulate(f, max((bb.max - bb.min).length, 1e-9) * 0.05, 0.5)
    except NameError:
        raise  # a bug, never a fallback (silent-except audit, F14)
    except Exception:
        verts, tris = [], []
    if tris:
        best, area = None, -1.0
        for t in tris:
            a, b, c = (verts[i] for i in t)
            ar = (b - a).cross(c - a).length
            if ar > area:
                best, area = (a + b + c) * (1.0 / 3.0), ar
        # project the centroid back onto the surface
        try:
            return _project(f, best)
        except NameError:
            raise  # a bug, never a fallback (silent-except audit, F14)
        except Exception:
            return best
    return f.center()


def _project(f: Face, p: Vector) -> Vector:
    from OCP.BRep import BRep_Tool
    from OCP.GeomAPI import GeomAPI_ProjectPointOnSurf
    from OCP.gp import gp_Pnt

    surf = BRep_Tool.Surface_s(f.wrapped)
    pr = GeomAPI_ProjectPointOnSurf(gp_Pnt(p.X, p.Y, p.Z), surf)
    if pr.NbPoints() == 0:
        return p
    q = pr.NearestPoint()
    return Vector(q.X(), q.Y(), q.Z())


def _coplanar_same_way(faces) -> bool:
    """All planar, parallel, facing the same way and in one plane (1e-7 m)."""
    if not all(f.geom_type == GeomType.PLANE for f in faces):
        return False
    o0 = face_sample_point(faces[0])
    n0 = faces[0].normal_at(o0).normalized()
    for f in faces[1:]:
        sp_ = face_sample_point(f)
        if f.normal_at(sp_).normalized().dot(n0) < 1 - 1e-6 or abs((sp_ - o0).dot(n0)) > 1e-7:
            return False
    return True


def face_frame(f: Face) -> dict | None:
    if f.geom_type != GeomType.PLANE:
        return None
    o = f.center()
    n = f.normal_at(o).normalized()
    x = Vector(1, 0, 0)
    if abs(x.dot(n)) > 0.9:
        x = Vector(0, 1, 0)
    x = (x - n * x.dot(n)).normalized()
    return {"origin": [o.X, o.Y, o.Z], "x_dir": [x.X, x.Y, x.Z], "normal": [n.X, n.Y, n.Z]}


def surface_name(f: Face) -> str:
    return {
        GeomType.PLANE: "plane",
        GeomType.CYLINDER: "cylinder",
        GeomType.CONE: "cone",
        GeomType.SPHERE: "sphere",
        GeomType.TORUS: "torus",
    }.get(f.geom_type, "other")


def _faces(shape) -> list[Face]:
    if shape is None:
        return []
    return list(shape.faces())


def _single_solid(shape):
    if shape is None:
        return None
    solids = shape.solids()
    if len(solids) == 0:
        raise GeometryError("feature produced no solid")
    if len(solids) == 1:
        return solids[0]
    return Compound(list(solids))


# ---------------------------------------------------------------- data

@dataclass
class Candidate:
    feature: str
    role: str  # "top", "side.2", "wall", "" (= generic new face)
    face: Face
    sample: Any = None


@dataclass
class Built:
    part: str
    shape: Any  # Solid | Compound | None
    faces: list[Face] = field(default_factory=list)
    refs: list[str] = field(default_factory=list)  # one per face index
    errors: dict[str, dict] = field(default_factory=dict)
    warnings: dict[str, dict] = field(default_factory=dict)  # per feature: built, but not entirely (fillet skip_failing)
    sketches: dict[str, list[Face]] = field(default_factory=dict)
    feature_ids: list[str] = field(default_factory=list)
    profiles: list = field(default_factory=list)  # (ref, Face) of unconsumed sketch profiles
    consumed_by: str | None = None  # "<part>#<feature>" when used as a boolean tool
    open_wires: list = field(default_factory=list)  # Edges
    hole_threads: dict = field(default_factory=dict)  # hole feature id -> "M4x0.7"
    # "c"-positioned holes: fid -> distances from the centre to the hole face's straight edges (section 44)
    hole_positions: dict = field(default_factory=dict)

    def all_faces(self):
        """Solid faces then profile faces; face_index addresses this list."""
        return list(self.faces) + [f for _, f in self.profiles], list(self.refs) + [r for r, _ in self.profiles]


# ---------------------------------------------------------------- builder

# engine.progress hook (Bogdan, 2026-11-24: never a silent wait over about 5 s). The server sets it to a
# notifier: PROGRESS(op, phase, message, **extra); None outside a server.
PROGRESS = None


def _progress(op: str, phase: str, message: str, **extra):
    if PROGRESS is not None:
        try:
            PROGRESS(op, phase, message, **extra)
        except Exception:  # a progress line must never break a build
            pass


def mesh_solid_typical_s(n_triangles: int) -> float:
    """A whole part build from a mesh, measured on archserver 2026-11-24 after the face-claiming speedup
    (b88a724): 9.2 s per 5120-triangle part (four parts opened in 36.9 s). One clean point; the exponent
    1.25 is kept from the earlier two-point fit (1280 -> 5120 triangles). Rough; it scales with the
    machine."""
    return 1.63 * (max(n_triangles, 1) / 1280.0) ** 1.25


BASE_DIR = None  # the open project's directory (relative mesh_solid files); set by Project before builds
_MESH_SOLIDS: dict = {}  # (path, mtime) -> Solid: sewing thousands of triangles on every rebuild is slow
_MESH_TRIS: dict = {}  # (path, mtime) -> triangle count, for the progress estimate on a sewing-cache hit
_MESH_NOTES: dict = {}  # (path, mtime) -> import warnings (several bodies), repeated on every rebuild


class PartBuilder:
    def __init__(self, part: dict, params: dict, other_shapes: dict[str, Any]):
        self.part = part
        self.params = params
        self.other = other_shapes  # part id -> Built (or a bare shape)
        self.part_ops: dict[str, str] = {}
        self.body = None
        self.sketches: dict[str, list[Face]] = {}
        self.sketch_edges: dict[str, list[Edge]] = {}
        self.candidates: list[Candidate] = []
        self.warnings: dict[str, dict] = {}  # feature id -> built, but not entirely (fillet skip_failing)
        self.skipped_edges: dict[str, list] = {}  # fillet id -> the edges it skipped (on the body before it)
        self.feature_ids: list[str] = []
        self.feature_names: set[str] = set()
        self.open_wires: dict[str, list[Edge]] = {}
        self.sketch_lines: dict[str, list[Edge]] = {}
        # the sketch plane's normal: extrusion follows it, not the profile's winding (a clockwise polygon
        # used to extrude along -Z: a circuits board landed below z = 0 and its parts floated above it)
        self.sketch_normals: dict[str, Any] = {}
        self.tools: dict[str, list] = {}  # feature id -> [(tool solid, mode)]: pattern/mirror re-apply these
        self.consumed: set[tuple[str, int]] = set()

    def profiles(self) -> list[tuple[str, Face]]:
        """Closed sketch profiles not yet turned into solid (CR-7)."""
        out = []
        for sk, faces in self.sketches.items():
            for k, f in enumerate(faces):
                if (sk, k) not in self.consumed:
                    out.append((f"{sk}.profile[{k}]", f))
        return out

    # -- refs on the *current* body (needed while replaying)
    def current_refs(self) -> tuple[list[Face], list[str]]:
        faces = _faces(self.body)
        return faces, attribute(faces, self.candidates)

    def resolve_faces(self, ref: str) -> list[Face]:
        m = _PROFILE.match(ref)
        if m:
            sk, k = m.group(1), int(m.group(2))
            if sk not in self.sketches or k >= len(self.sketches[sk]):
                raise GeometryError(f"no profile {ref!r}")
            if (sk, k) in self.consumed:
                raise GeometryError(f"profile {ref!r} was already turned into solid")
            return [self.sketches[sk][k]]
        faces, refs = self.current_refs()
        sel = [f for f, r in zip(faces, refs) if ref_matches(r, ref)]
        if not sel and ref.startswith("face:"):
            i = int(ref.split(":", 1)[1])
            if 0 <= i < len(faces):
                sel = [faces[i]]
        if not sel:
            raise GeometryError(f"face ref {ref!r} matches no face of part {self.part['id']!r}")
        return sel

    def _plane_from_dict(self, spec: dict) -> Plane:
        """{origin, normal, x_dir?}. origin is three lengths: unit strings or parameter expressions ("50 mm"),
        or plain numbers in metres (the app sends SI). normal and x_dir are directions (plain numbers); x_dir
        defaults to one perpendicular to normal. trial2: unit strings raised "TypeError: Expected floats", a
        missing x_dir a KeyError, and plain numbers meant to be mm built a part 100 m tall."""
        bad = sorted(set(spec) - {"origin", "normal", "x_dir"})
        if bad:
            raise GeometryError(f"sketch plane: unknown field(s) {', '.join(bad)}; a plane is {{origin, normal, x_dir?}}")
        o = spec.get("origin", [0, 0, 0])
        if not (isinstance(o, list) and len(o) == 3):
            raise GeometryError(f"sketch plane origin is three lengths, e.g. [\"0 mm\", \"0 mm\", \"50 mm\"], got {o!r}")
        origin = tuple(float(c) if isinstance(c, (int, float)) and not isinstance(c, bool) else _len(c, self.params)
                       for c in o)

        def direction(key, v):
            if not (isinstance(v, list) and len(v) == 3 and all(isinstance(c, (int, float)) and not isinstance(c, bool)
                                                                for c in v)):
                raise GeometryError(f"sketch plane {key} is a direction of three numbers, e.g. [0, 0, 1], got {v!r}")
            vv = np.asarray(v, dtype=float)
            if np.linalg.norm(vv) == 0:
                raise GeometryError(f"sketch plane {key} must not be zero")
            return vv / np.linalg.norm(vv)
        if "normal" not in spec:
            raise GeometryError("sketch plane needs a normal (a direction, e.g. [0, 0, 1])")
        n = direction("normal", spec["normal"])
        if "x_dir" in spec:
            x = direction("x_dir", spec["x_dir"])
            x = x - n * float(x @ n)
            if np.linalg.norm(x) < 1e-9:
                raise GeometryError("sketch plane x_dir is parallel to its normal")
        else:
            ref = np.array([1.0, 0, 0]) if abs(n[0]) < 0.9 else np.array([0, 1.0, 0])
            x = ref - n * float(ref @ n)
        x = x / np.linalg.norm(x)
        return Plane(origin=origin, x_dir=tuple(x), z_dir=tuple(n))

    def plane_for(self, spec) -> Plane:
        if spec in (None, "XY"):
            return Plane.XY
        if spec == "YZ":
            return Plane.YZ
        if spec == "XZ":
            return Plane.XZ
        if isinstance(spec, dict):
            return self._plane_from_dict(spec)
        faces = self.resolve_faces(spec)
        fr = face_frame(faces[0])
        if fr is None:
            raise GeometryError(f"{spec!r} is not a planar face")
        return Plane(origin=tuple(fr["origin"]), x_dir=tuple(fr["x_dir"]), z_dir=tuple(fr["normal"]))

    # -- ops
    def run(self, feat: dict, fid: str):
        op = feat.get("op")
        self.part_ops[fid] = op
        fn = getattr(self, f"op_{op}", None)
        if fn is None:
            raise GeometryError(f"unknown feature op {op!r}")
        before = self.body
        fn(feat, fid)
        if self.body is not None and self.body is not before:
            self.body = _single_solid(self.body)
            if op == "transform":
                return  # moves faces, creates none; candidates were moved along
            # generic fallback: faces new to this feature not claimed by a role
            self._claim_new(before, fid)

    def _claim_new(self, before, fid):
        # Same rule as before, made fast (it was O(faces x candidates) in Python, with every previous face's
        # bounding box recomputed per comparison: most of a 5120-triangle mesh part's ~15 s rebuild).
        # Boxes and surface types are computed once; the exact test runs only on box hits.
        prev = _faces(before)
        mine = [c for c in self.candidates if c.feature == fid or c.feature.startswith(fid + ".")]
        tol = 1e-6

        def table(faces_):
            if not faces_:
                return None, None, None
            bx = np.array([_bbox(x) for x in faces_], dtype=float)
            return bx[:, :3] - tol, bx[:, 3:] + tol, np.array([str(x.geom_type) for x in faces_])
        c_lo, c_hi, c_gt = table([c.face for c in mine])
        p_lo, p_hi, p_gt = table(prev)
        new = []
        for f in _faces(self.body):
            s = face_sample_point(f)
            pt = np.array([s.X, s.Y, s.Z])
            gt = str(f.geom_type)
            claimed = False
            if c_lo is not None:
                for k in np.nonzero((c_gt == gt) & np.all((c_lo <= pt) & (pt <= c_hi), axis=1))[0]:
                    try:
                        if mine[k].face.distance_to(s) < 1e-6:
                            claimed = True
                            break
                    except NameError:
                        raise  # a bug, never a fallback (silent-except audit, F14)
                    except Exception:
                        pass
            if claimed:
                continue
            if p_lo is not None:
                old = False
                for k in np.nonzero((p_gt == gt) & np.all((p_lo <= pt) & (pt <= p_hi), axis=1))[0]:
                    try:
                        if prev[k].distance_to(s) < 1e-6:
                            old = True
                            break
                    except NameError:
                        raise  # a bug, never a fallback (silent-except audit, F14)
                    except Exception:
                        pass
                if old:
                    continue
            new.append((f, s))
        if self.part_ops.get(fid) == "boolean":
            # faces of a boolean come from its inputs; one that matches neither
            # is genuinely new: b1.new[k], ordered by sample point for stability
            new.sort(key=lambda fs: (round(fs[1].X, 9), round(fs[1].Y, 9), round(fs[1].Z, 9)))
            for k, (f, _s) in enumerate(new):
                self.candidates.append(Candidate(fid, f"new[{k}]", f, None))
            return
        for f, _s in new:
            self.candidates.append(Candidate(fid, "", f, None))

    def op_sketch(self, feat, fid):
        pl = self.plane_for(feat.get("plane", "XY"))
        self.sketch_normals[fid] = Vector(pl.z_dir)
        add: list[Face] = []
        sub: list[Face] = []
        edges: list[Edge] = []
        loose: list[Edge] = []
        lines: list[Edge] = []  # line shapes in order: "<sketch>.line[k]"
        for sh in feat.get("shapes", []):
            t = sh.get("type")
            cx, cy = _pt2(sh.get("c"), self.params)
            loc = Location((cx, cy, 0))
            if t == "circle":
                face = Circle(_len(sh["r"], self.params)).located(loc).faces()[0]
            elif t == "rect":
                face = Rectangle(_len(sh["w"], self.params), _len(sh["h"], self.params)).located(loc).faces()[0]
            elif t == "polygon":
                pts = [_pt2(p, self.params) for p in sh["points"]]
                face = Polygon(*pts, align=None).faces()[0]
            elif t == "line":
                a, b = _pt2(sh["a"], self.params), _pt2(sh["b"], self.params)
                ln = Edge.make_line((a[0], a[1], 0), (b[0], b[1], 0))
                loose.append(ln)
                lines.append(ln)
                continue
            elif t == "arc":
                r = _len(sh["r"], self.params)
                a0 = _angle(sh.get("start"), self.params, 0.0)
                a1 = _angle(sh.get("end"), self.params, 360.0)
                loose.append(Edge.make_circle(r, Plane.XY.move(loc), a0, a1))
                continue
            else:
                raise GeometryError(f"unknown sketch shape {t!r}")
            (sub if sh.get("subtract") else add).append(face)
        open_edges: list[Edge] = []
        if loose:
            # every closed loop the strokes form is a profile; the rest stay
            # open wires (CR-7) -- e.g. a revolve axis drawn beside a profile
            try:
                wires = Wire.combine(loose)
            except NameError:
                raise  # a bug, never a fallback (silent-except audit, F14)
            except Exception:
                wires = []
            for w in wires:
                if w.is_closed:
                    try:
                        add.append(Face(w))
                        continue
                    except NameError:
                        raise  # a bug, never a fallback (silent-except audit, F14)
                    except Exception:
                        pass
                open_edges.extend(w.edges())
            if not wires:
                open_edges = loose
        self.open_wires[fid] = [pl.from_local_coords(e) for e in open_edges]
        self.sketch_lines[fid] = [pl.from_local_coords(e) for e in lines]
        if not add:
            if open_edges:
                self.sketches[fid] = []
                self.sketch_edges[fid] = []
                return
            raise GeometryError(f"sketch {fid} has no shapes")
        # nested closed loops are holes (even-odd by containment, as in Fusion/Shapr3D): a shape lying
        # entirely inside an odd number of others is cut, at even depth it is added back (an island in a
        # hole). Partly overlapping shapes still fuse. (A reviewer's plate with 5 circles came out solid.)
        areas = [f.area for f in add]

        def inside(i, j):
            if areas[j] <= areas[i] * (1 + 1e-9):
                return False
            try:
                common = add[i].intersect(add[j])  # build123d 0.13: a ShapeList of faces
                if common is None:
                    return False
                ca = sum(f.area for f in common) if isinstance(common, (list, tuple)) else common.area
            except NameError:
                raise  # a bug, never a fallback (silent-except audit, F14)
            except Exception:
                return False
            return ca >= areas[i] * (1 - 1e-6)
        depth = [sum(1 for j in range(len(add)) if j != i and inside(i, j)) for i in range(len(add))]
        order = sorted(range(len(add)), key=lambda i: depth[i])
        region = None
        for i in order:
            if region is None:
                region = add[i]
            elif depth[i] % 2 == 0:
                region = region.fuse(add[i])
            else:
                region = region.cut(add[i])
        for f in sub:
            region = region.cut(f)
        faces = [pl.from_local_coords(f) for f in region.faces()]
        self.sketches[fid] = faces
        # edge order defines side.N numbering: shape order, then edge order
        self.sketch_edges[fid] = [e for f in faces for e in f.edges()]

    def _combine(self, tool, mode, fid):
        self.tools.setdefault(fid, []).append((tool, mode))
        if mode == "new" or self.body is None:
            if mode == "cut":
                raise GeometryError(f"{fid}: nothing to cut from")
            self.body = tool if self.body is None else self.body.fuse(tool)
        elif mode in ("add", "union"):
            self.body = self.body.fuse(tool).clean()
        elif mode == "cut":
            self.body = self.body.cut(tool).clean()
        elif mode == "intersect":
            self.body = self.body.intersect(tool).clean()
        else:
            raise GeometryError(f"{fid}: unknown mode {mode!r}")

    def _prism_candidates(self, fid, base_faces, direction: Vector, dist: float, tool, base_edges):
        """Classify faces of an extruded tool as bottom/top/side.N."""
        d = direction.normalized()
        for tf in tool.faces():
            s = face_sample_point(tf)
            role = None
            if tf.geom_type == GeomType.PLANE:
                n = tf.normal_at(s)
                if abs(abs(n.dot(d)) - 1) < 1e-6:
                    off = (s - face_sample_point(base_faces[0])).dot(d)
                    role = "top" if off > 1e-9 + 1e-6 * abs(dist) else "bottom"
            if role is None:
                idx = None
                for i, e in enumerate(base_edges):
                    mid = e.position_at(0.5)
                    if tf.distance_to(mid) < 1e-6 * max(1.0, abs(dist)) + TOL:
                        idx = i
                        break
                role = "side" if idx is None else f"side.{idx}"
            self.candidates.append(Candidate(fid, role, tf, s))

    def _target_faces(self, until):
        """until: a face ref of this part, or {part, ref} of another (a build dependency)."""
        if isinstance(until, dict):
            other = self.other.get(until.get("part"))
            if not isinstance(other, Built):
                raise GeometryError(f"until: part {until.get('part')!r} is not built")
            idx = select_faces(other, until.get("ref", ""))
            if not idx:
                raise GeometryError(f"until: {until!r} matches no face")
            return [other.faces[i] for i in idx]
        return self.resolve_faces(until)

    def op_extrude(self, feat, fid):
        mode_given = feat.get("mode")
        if mode_given == "new_part":
            raise GeometryError(f"{fid}: mode new_part is resolved by feature.add (it creates a part)")
        if "sketch" in feat:
            sk = feat["sketch"]
            if sk not in self.sketches:
                raise GeometryError(f"{fid}: unknown sketch {sk!r}")
            base = self.sketches[sk]
            if not base:
                raise GeometryError(f"{fid}: sketch {sk!r} has no closed profile")
            picked = range(len(base))
            if feat.get("profile") is not None:  # 23.4 {sketch, profile}: one profile (or several) of the sketch
                pr = feat["profile"]
                picked = [pr] if isinstance(pr, int) and not isinstance(pr, bool) else pr
                if not isinstance(picked, list) or not picked or \
                        not all(isinstance(k, int) and not isinstance(k, bool) for k in picked):
                    raise GeometryError(f"{fid}: profile is an index or a list of indices into {sk!r}'s profiles")
                bad = [k for k in picked if not 0 <= k < len(base)]
                if bad:
                    raise GeometryError(f"{fid}: {sk!r} has {len(base)} profile(s) (0..{len(base) - 1}); "
                                        f"no profile {bad[0]}")
                base = [base[k] for k in picked]
            self.consumed |= {(sk, k) for k in picked}
            edges = self.sketch_edges[sk]
            normal = self.sketch_normals.get(sk) or base[0].normal_at(base[0].center())
        elif "on" in feat:
            on = feat["on"]
            if isinstance(on, list):
                if not on or not all(isinstance(x, str) for x in on):
                    raise GeometryError(f"{fid}: 'on' as a list takes face refs (strings)")
                if any(_PROFILE.match(x) for x in on):
                    raise GeometryError(f"{fid}: a list for 'on' takes faces of the body, not sketch profiles")
                faces = []
                for x in on:
                    got = self.resolve_faces(x)
                    if not got:
                        raise GeometryError(f"{fid}: {x!r} matches no face")
                    faces.extend(got)
                return self._extrude_per_face(feat, fid, faces)
            base = self.resolve_faces(on)
            pm = _PROFILE.match(on)
            if pm:
                self.consumed.add((pm.group(1), int(pm.group(2))))
            if len(base) > 1 and not _coplanar_same_way(base):
                # section 46: a multi-match whose faces point different ways moves each along its own normal
                return self._extrude_per_face(feat, fid, base)
            edges = [e for f in base for e in f.edges()]
            normal = base[0].normal_at(face_sample_point(base[0]))
        else:
            raise GeometryError(f"{fid}: extrude needs 'sketch' or 'on'")
        self._extrude_tail(feat, fid, base, edges, normal)

    def _extrude_per_face(self, feat, fid, faces):
        """Section 46: each face along its own normal; refs <fid>.<role-head>.<k>[.<rest>] per input face."""
        for k, f in enumerate(faces):
            if f.geom_type != GeomType.PLANE:
                raise GeometryError(f"{fid}: face {k} of 'on' is not planar")
            n0 = len(self.candidates)
            self._extrude_tail(feat, fid, [f], list(f.edges()), f.normal_at(face_sample_point(f)))
            for c in self.candidates[n0:]:
                if c.feature == fid:
                    head, _, rest = c.role.partition(".")
                    c.role = f"{head}.{k}" + (f".{rest}" if rest else "")

    def _extrude_tail(self, feat, fid, base, edges, normal):
        mode_given = feat.get("mode")
        normal = normal.normalized()
        origin = face_sample_point(base[0])
        through = bool(feat.get("through_all"))
        until = feat.get("until")
        if through or until is not None:
            dist = None
        else:
            dist = _len(feat["distance"], self.params)
            if dist == 0:
                raise GeometryError(f"{fid}: zero extrude distance")
        # direction: r30 -- a cut with a positive distance goes INTO the material
        if mode_given == "cut":
            if dist is not None and dist < 0:
                raise GeometryError(f"{fid}: a cut takes a positive distance (it goes into the material)")
            sign = -1.0
            mode = "cut"
        elif mode_given is None:
            mode = "add" if (dist is None or dist > 0) else "cut"  # legacy push/pull: negative = cut
            sign = 1.0 if (dist is None or dist > 0) else -1.0
        else:
            mode = mode_given
            sign = 1.0 if (dist is None or dist > 0) else -1.0
        if until is not None:
            tf = self._target_faces(until)
            if tf[0].geom_type != GeomType.PLANE:
                raise GeometryError(f"{fid}: until needs a planar face")
            d = (tf[0].center() - origin).dot(normal)
            if abs(d) < 1e-12:
                raise GeometryError(f"{fid}: the until face lies in the sketch plane")
            sign, dist = (1.0 if d > 0 else -1.0), abs(d)
        elif through:
            boxes = [base[0]] + ([self.body] if self.body is not None else [])
            bb = Compound(list(boxes)).bounding_box()
            dist = 2.0 * (bb.max - bb.min).length + 1e-3
        d1 = abs(dist)
        how = feat.get("direction", "both" if feat.get("both") else "one")
        taper = _angle(feat.get("draft"), self.params, 0.0)
        comp = Compound(list(base))
        dirv = normal * sign
        if how == "one":
            tool = _planar_taper(b_extrude(comp, amount=d1, dir=dirv, taper=taper), taper)
        elif how in ("both", "symmetric"):
            if how == "symmetric":
                d1, d2 = d1 / 2, d1 / 2
            else:
                d2 = abs(_len(feat.get("distance2", feat.get("distance")), self.params))
            t1 = _planar_taper(_single_solid(b_extrude(comp, amount=d1, dir=dirv, taper=taper)), taper)
            t2 = _planar_taper(_single_solid(b_extrude(comp, amount=d2, dir=dirv * -1, taper=taper)), taper)
            tool = t1.fuse(t2).clean()
        else:
            raise GeometryError(f"{fid}: direction must be one, both or symmetric")
        tool = _single_solid(tool)
        self._prism_candidates(fid, base, dirv, d1, tool, edges)
        self._combine(tool, mode, fid)

    def _profile_faces(self, ref, fid):
        faces = self.resolve_faces(ref)
        pm = _PROFILE.match(ref)
        if pm:
            self.consumed.add((pm.group(1), int(pm.group(2))))
        if len(faces) != 1:
            raise GeometryError(f"{fid}: profile {ref!r} must be one face")
        return faces[0]

    def _cap_side_candidates(self, fid, tool, first: Face, last: Face | None, edges):
        for tf in tool.faces():
            s_ = face_sample_point(tf)
            role = None
            if tf.geom_type == GeomType.PLANE:
                if first.distance_to(s_) < 1e-7:
                    role = "start"
                elif last is not None and last.distance_to(s_) < 1e-7:
                    role = "end"
            if role is None:
                role = "side"
                for i, e in enumerate(edges):
                    if tf.distance_to(e.position_at(0.5)) < 1e-6:
                        role = f"side.{i}"
                        break
                else:
                    if tf.geom_type == GeomType.PLANE:
                        role = "end"
            self.candidates.append(Candidate(fid, role, tf, s_))

    def op_sweep(self, feat, fid):
        from build123d import sweep as b_sweep

        prof = self._profile_faces(feat["profile"], fid)
        path = feat["path"]
        if isinstance(path, str) and path in self.open_wires:
            es = self.open_wires[path]
        elif isinstance(path, str) and path in self.sketch_lines:
            es = self.sketch_lines[path]
        else:
            refs = path if isinstance(path, list) else [path]
            faces, frefs = self.current_refs()
            es = [e for r in refs for e in resolve_edges(self.body, faces, frefs, r)]
        if not es:
            raise GeometryError(f"{fid}: path {path!r} has no edges (an open sketch wire or edge refs)")
        try:
            wire = Wire(es) if len(es) > 1 else Wire([es[0]])
            tool = _single_solid(b_sweep(prof, path=wire))
        except Exception as e:
            raise GeometryError(f"{fid}: sweep failed ({e})") from e
        self._cap_side_candidates(fid, tool, prof, None, list(prof.edges()))
        self._combine(tool, feat.get("mode", "add"), fid)

    def op_loft(self, feat, fid):
        from build123d import loft as b_loft

        refs = feat.get("profiles", [])
        if len(refs) < 2:
            raise GeometryError(f"{fid}: loft needs at least two profiles")
        faces = [self._profile_faces(r, fid) for r in refs]
        try:
            tool = _single_solid(b_loft(faces, ruled=bool(feat.get("ruled", False))))
        except Exception as e:
            raise GeometryError(f"{fid}: loft failed ({e})") from e
        self._cap_side_candidates(fid, tool, faces[0], faces[-1], list(faces[0].edges()))
        self._combine(tool, feat.get("mode", "add"), fid)

    def op_revolve(self, feat, fid):
        sk = feat["sketch"]
        if sk not in self.sketches:
            raise GeometryError(f"{fid}: unknown sketch {sk!r}")
        axis = feat.get("axis", "Z")
        ax = {"X": Axis.X, "Y": Axis.Y, "Z": Axis.Z}.get(axis) if isinstance(axis, str) else None
        if ax is None and isinstance(axis, str):
            m = re.match(r"^([A-Za-z_][\w-]*)\.line\[(\d+)\]$", axis)
            if m:
                lines = self.sketch_lines.get(m.group(1), [])
                k = int(m.group(2))
                if k >= len(lines):
                    raise GeometryError(f"{fid}: sketch {m.group(1)!r} has no line[{k}]")
                e = lines[k]
            elif axis.startswith("edge:"):
                faces, refs = self.current_refs()
                hit = resolve_edges(self.body, faces, refs, axis)
                if len(hit) != 1:
                    raise GeometryError(f"{fid}: axis {axis!r} matches {len(hit)} edges, need exactly one")
                e = hit[0]
            else:
                raise GeometryError(f"{fid}: unknown axis {axis!r}")
            if e.geom_type.name != "LINE":
                raise GeometryError(f"{fid}: axis {axis!r} is not a straight line")
            a, b = e.position_at(0), e.position_at(1)
            ax = Axis(a, (b - a).normalized())
        elif ax is None:
            o = _vec3(axis["origin"], self.params)
            ax = Axis(o, Vector(*axis["dir"]))
        ang = _angle(feat.get("angle"), self.params, 360.0)
        self.consumed |= {(sk, k) for k in range(len(self.sketches[sk]))}
        tool = _single_solid(b_revolve(Compound(list(self.sketches[sk])), axis=ax, revolution_arc=ang))
        edges = self.sketch_edges[sk]
        for tf in tool.faces():
            s = face_sample_point(tf)
            role = "side"
            for i, e in enumerate(edges):
                # a revolved face contains the sketch edge (at angle 0)
                if tf.distance_to(e.position_at(0.5)) < 1e-6:
                    role = f"side.{i}"
                    break
            else:
                if tf.geom_type == GeomType.PLANE and ang < 360:
                    role = "start" if any(tf.distance_to(f.center()) < 1e-6 for f in self.sketches[sk]) else "end"
            self.candidates.append(Candidate(fid, role, tf, s))
        self._combine(tool, feat.get("mode", "add"), fid)

    def op_hole(self, feat, fid):
        th = feat.get("thread")
        if th is not None:
            # a geometry fact about the hole (contract r79): a hole drawn at nominal size cannot be told from a
            # plain fit, so the thread is named; anvil-motion treats a shaft in it as screwed in (exo-trial M20)
            if not (isinstance(th, str) and re.fullmatch(r"M\d+(\.\d+)?x\d+(\.\d+)?", th)):
                raise GeometryError(f"{fid}: thread is a metric thread like \"M4x0.7\" (size x pitch, mm), not {th!r}")
            self.__dict__.setdefault("hole_threads", {})[fid] = th
        base = self.resolve_faces(feat["on"])
        f0 = base[0]
        fr = face_frame(f0)
        if fr is None:
            raise GeometryError(f"{fid}: hole must start on a planar face")
        pl = Plane(origin=tuple(fr["origin"]), x_dir=tuple(fr["x_dir"]), z_dir=tuple(fr["normal"]))
        if "at" in feat and "c" in feat:
            raise GeometryError(f"{fid}: give the hole position as 'at' or 'c', not both")
        if "at" in feat:
            cx, cy = self._hole_at(feat["at"], f0, pl, fid)
        else:
            cx, cy = _pt2(feat.get("c"), self.params)
            # remember where the centre sits relative to the face's straight edges: a rebuild that moves it
            # (the face grew, the centre moved with it) is reported as a warning
            ctr = pl.from_local_coords(Vector(cx, cy, 0))
            dists = sorted(round(float(e.distance_to(ctr)), 9) for e in f0.edges() if e.geom_type == GeomType.LINE)
            self.__dict__.setdefault("hole_pos", {})[fid] = {"on": feat["on"], "edge_distances": dists}
        d = _len(feat["d"], self.params)
        bb = self.body.bounding_box()
        diag = (bb.max - bb.min).length
        if feat.get("through", False) or "depth" not in feat:
            depth = 2 * diag + 1e-3
            through = True
        else:
            depth = _len(feat["depth"], self.params)
            through = False
        disk = pl.from_local_coords(Circle(d / 2).located(Location((cx, cy, 0))).faces()[0])
        # start a little outside the face so the cut is clean
        lift = 1e-3 * diag if through else 0.0
        tool = _single_solid(b_extrude(disk.moved(Location(pl.z_dir * lift)), amount=-(depth + lift)))
        for tf in tool.faces():
            s = face_sample_point(tf)
            if tf.geom_type == GeomType.CYLINDER:
                self.candidates.append(Candidate(fid, "wall", tf, s))
            elif not through and (s - pl.origin).dot(pl.z_dir) < -0.5 * depth:
                self.candidates.append(Candidate(fid, "floor", tf, s))
        self._combine(tool, "cut", fid)

    def _hole_at(self, at, f0, pl, fid):
        """Section 44: the centre is where the two lines offset inward from two straight edges of the hole
        face intersect. Returns plane-local (x, y)."""
        fr_ = (at or {}).get("from") if isinstance(at, dict) else None
        if not isinstance(fr_, list) or len(fr_) != 2:
            raise GeometryError(f"{fid}: at needs from: [{{edge, distance}}, {{edge, distance}}]")
        faces, refs = self.current_refs()
        n = pl.z_dir
        c0 = pl.to_local_coords(f0.center())
        lines = []
        for k, it in enumerate(fr_):
            ref = it.get("edge", "")
            hit = resolve_edges(self.body, faces, refs, ref) if str(ref).startswith("edge:") else []
            if len(hit) != 1:
                raise GeometryError(f"{fid}: at.from[{k}].edge {ref!r} matches {len(hit)} edges; it must name "
                                    "exactly one edge of the hole face")
            e = hit[0]
            if e.geom_type != GeomType.LINE:
                raise GeometryError(f"{fid}: at.from[{k}].edge {ref!r} is not straight")
            a, b = e.position_at(0), e.position_at(1)
            if max(abs((a - pl.origin).dot(n)), abs((b - pl.origin).dot(n))) > 1e-7:
                raise GeometryError(f"{fid}: at.from[{k}].edge {ref!r} does not lie on the hole face")
            al, bl = pl.to_local_coords(a), pl.to_local_coords(b)
            dx, dy = bl.X - al.X, bl.Y - al.Y
            ln = (dx * dx + dy * dy) ** 0.5
            dx, dy = dx / ln, dy / ln
            mx, my = -dy, dx  # in-plane normal; flip toward the face centre
            if (c0.X - al.X) * mx + (c0.Y - al.Y) * my < 0:
                mx, my = -mx, -my
            dist = _len(it.get("distance"), self.params)
            lines.append((al.X + dist * mx, al.Y + dist * my, dx, dy))
        (x1, y1, u1, v1), (x2, y2, u2, v2) = lines
        den = u1 * v2 - v1 * u2
        if abs(den) < 1e-9:
            raise GeometryError(f"{fid}: the two edges in at.from are parallel; pick two that meet")
        t = ((x2 - x1) * v2 - (y2 - y1) * u2) / den
        return x1 + t * u1, y1 + t * v1

    def _copy_features(self, feat, fid, xforms):
        """Section 48: re-apply the tools of the listed features through each transform (copy k = 1..),
        in each feature's own mode; the seeds' face candidates are copied as <fid>.<k>.<seed>[.<role>]."""
        from build123d import Vertex

        of = feat.get("of")
        if not isinstance(of, list) or not of:
            raise GeometryError(f"{fid}: 'of' lists the feature ids to copy")
        for sid in of:
            if sid not in self.tools:
                raise GeometryError(f"{fid}: feature {sid!r} is not an earlier feature that made a solid")
        for k, xf in enumerate(xforms, start=1):
            for sid in of:
                for tool, mode in self.tools[sid]:
                    moved = xf(tool)
                    v0 = self.body.volume if (mode == "cut" and self.body is not None) else None
                    self._combine(moved, mode, fid)
                    if v0 is not None and v0 - self.body.volume <= 1e-12 * max(v0, 1e-30):
                        raise GeometryError(f"{fid}: copy {k} of {sid!r} cuts nothing (it lies outside the body)")
                for c in [c for c in self.candidates if c.feature == sid]:
                    if c.sample is None:
                        smp = None
                    else:
                        v_ = Vector(c.sample) if not isinstance(c.sample, Vector) else c.sample
                        smp = xf(Vertex(v_.X, v_.Y, v_.Z)).center()
                    self.candidates.append(Candidate(f"{fid}.{k}.{sid}", c.role, xf(c.face), smp))

    def op_pattern(self, feat, fid):
        from build123d import Axis

        kind = feat.get("kind", "linear")
        n = feat.get("count")
        if not isinstance(n, int) or n < 2:
            raise GeometryError(f"{fid}: count is an integer of at least 2 (the seed is copy 0)")
        if kind == "linear":
            dv = Vector(*[float(x) for x in feat.get("direction", [1, 0, 0])])
            if dv.length == 0:
                raise GeometryError(f"{fid}: direction is a non-zero vector")
            dv = dv.normalized() * _len(feat["spacing"], self.params)
            xforms = [(lambda sh, k=k: sh.translate(dv * k)) for k in range(1, n)]
        elif kind == "circular":
            ax = feat.get("axis") or {}
            org = [_len(x, self.params) if isinstance(x, str) else float(x) for x in ax.get("origin", [0, 0, 0])]
            dr = [float(x) for x in ax.get("direction", [0, 0, 1])]
            axis = Axis(tuple(org), tuple(dr))
            total = _angle(feat.get("angle", "360 deg"), self.params, 360.0)  # degrees
            full = abs(abs(total) - 360.0) < 1e-9
            step = total / (n if full else n - 1)
            xforms = [(lambda sh, k=k: sh.rotate(axis, step * k)) for k in range(1, n)]
        else:
            raise GeometryError(f"{fid}: kind is linear or circular")
        self._copy_features(feat, fid, xforms)

    def op_mirror(self, feat, fid):
        pl_ = feat.get("plane")
        if pl_ in ("XY", "YZ", "XZ"):
            plane = {"XY": Plane.XY, "YZ": Plane.YZ, "XZ": Plane.XZ}[pl_]
        else:
            faces = self.resolve_faces(str(pl_))
            fr = face_frame(faces[0]) if len(faces) == 1 else None
            if fr is None:
                raise GeometryError(f"{fid}: plane is XY, YZ, XZ or one planar face ref")
            plane = Plane(origin=tuple(fr["origin"]), x_dir=tuple(fr["x_dir"]), z_dir=tuple(fr["normal"]))
        self._copy_features(feat, fid, [lambda sh: sh.mirror(plane)])

    def _edges_for(self, sel, fid):
        if sel in (None, "all"):
            return list(self.body.edges())
        sels = sel if isinstance(sel, list) else [sel]
        out = []
        for s in sels:
            if s.startswith("edge:"):
                if s[5:].isdigit():
                    out.append(self.body.edges()[int(s[5:])])
                    continue
                faces, refs = self.current_refs()
                hit = resolve_edges(self.body, faces, refs, s)
                if not hit:
                    raise GeometryError(f"{fid}: edge ref {s!r} matches no edge")
                out.extend(hit)
                continue
            if s.startswith("edges_of:"):
                for f in self.resolve_faces(s.split(":", 1)[1]):
                    out.extend(f.edges())
            else:
                for f in self.resolve_faces(s):
                    out.extend(f.edges())
        # dedupe by geometry
        uniq = []
        for e in out:
            if not any(e.is_same(u) for u in uniq):
                uniq.append(e)
        if not uniq:
            raise GeometryError(f"{fid}: edge selection {sel!r} is empty")
        return uniq

    def op_fillet(self, feat, fid):
        r = _len(feat["r"], self.params)
        edges = self._edges_for(feat.get("edges"), fid)
        try:
            self.body = self.body.fillet(r, edges)
            return
        except Exception as e:
            first = e
        # it failed as a whole: which edges fail on their own? (trial2-df: "fillet failed ... use max_fillet()" named
        # no edge). Named by their edge refs, as edge.pick and geometry.faces name them.
        faces, refs = self.current_refs()
        tab = edge_table(self.body, faces, refs)

        def ref_of(e):
            return next((r_ for e_, r_, _a in tab if e_.is_same(e)), "edge:?")

        alone_ok, alone_bad = [], []
        for e in edges:
            try:
                self.body.fillet(r, [e])
                alone_ok.append(e)
            except Exception:
                alone_bad.append(e)
        if not feat.get("skip_failing"):
            named = ", ".join(ref_of(e) for e in alone_bad[:12]) + (" ..." if len(alone_bad) > 12 else "")
            why = (f"{len(alone_bad)} of {len(edges)} edges fail at r {r * 1e3:.3g} mm even alone: {named}" if alone_bad
                   else "each edge fillets alone, but not together (the fillets meet at corners)")
            raise GeometryError(f"{fid}: fillet failed ({why}; set skip_failing true to fillet the rest and list what "
                                f"was skipped) [{first}]") from first
        # skip_failing: the edges that fillet alone, added one at a time while the set still fillets; the rest skipped
        keep: list = []
        for e in alone_ok:
            try:
                self.body.fillet(r, keep + [e])
                keep.append(e)
            except Exception:
                pass
        skipped = [e for e in edges if not any(e.is_same(k) for k in keep)]
        if not keep:
            raise GeometryError(f"{fid}: fillet failed (no selected edge takes r {r * 1e3:.3g} mm; skipped all "
                                f"{len(edges)})") from first
        skipped_refs = [ref_of(e) for e in skipped]
        self.body = self.body.fillet(r, keep)
        self.skipped_edges[fid] = skipped  # mapped to the BUILT body's edge indices at the end (build_part)
        self.warnings[fid] = {"kind": "fillet_skipped", "applied": len(keep), "skipped": len(skipped),
                              "skipped_edges": skipped_refs,
                              "message": f"{fid}: fillet r {r * 1e3:.3g} mm applied to {len(keep)} of {len(edges)} "
                                         f"edges; {len(skipped)} skipped: {', '.join(skipped_refs[:12])}"
                                         + (" ..." if len(skipped_refs) > 12 else "")}

    def op_chamfer(self, feat, fid):
        d = _len(feat["d"], self.params)
        edges = self._edges_for(feat.get("edges"), fid)
        try:
            self.body = self.body.chamfer(d, None, edges)
        except Exception as e:
            raise GeometryError(f"{fid}: chamfer failed ({e})") from e

    def op_shell(self, feat, fid):
        from build123d import Kind

        t = abs(_len(feat["thickness"], self.params))
        open_faces = []
        for ref in feat.get("open", []):
            open_faces.extend(self.resolve_faces(ref))
        prev_faces, prev_refs = self.current_refs()
        try:
            if open_faces:
                self.body = b_offset(self.body, amount=-t, openings=open_faces, kind=Kind.INTERSECTION)
            else:
                # build123d's offset() with no openings returns the shrunk inner
                # solid, not a hollow one, so cut that out of the body instead
                inner = b_offset(self.body, amount=-t, kind=Kind.INTERSECTION)
                self.body = self.body.cut(inner)
        except Exception as e:
            raise GeometryError(f"{fid}: shell failed ({e})") from e
        # inner faces are named after the face they offset: sh1.inner.e1.side.0
        for f in _faces(self.body):
            sp_ = face_sample_point(f)
            if any(_on_face(pf, f, sp_, _bbox(pf)) for pf in prev_faces):
                continue  # untouched outer face keeps its ref
            src = None
            for pf, pr in zip(prev_faces, prev_refs):
                if pf.geom_type == f.geom_type:
                    try:
                        if abs(pf.distance_to(sp_) - t) < 1e-6 + 1e-3 * t:
                            src = pr
                            break
                    except NameError:
                        raise  # a bug, never a fallback (silent-except audit, F14)
                    except Exception:
                        continue
            self.candidates.append(Candidate(fid, f"inner.{src}" if src else "rim", f))

    def op_boolean(self, feat, fid):
        tool_id = feat["tool"]
        tb = self.other.get(tool_id)
        tool = tb.shape if isinstance(tb, Built) else tb
        if tool is None:
            raise GeometryError(f"{fid}: boolean tool part {tool_id!r} has no geometry")
        if isinstance(tb, Built):
            # faces that come from the tool keep the tool's own (stable) refs,
            # qualified by this feature and the tool part: b1.<tool>.e1.top
            for f, r in zip(tb.faces, tb.refs):
                self.candidates.append(Candidate(fid, f"{tool_id}.{r}", f, None))
        mode = feat.get("mode", "union")
        self._combine(tool, {"union": "add"}.get(mode, mode), fid)

    def op_mesh_solid(self, feat, fid):
        """A solid from a triangle surface file (STL, mm): topology results (section 39) become parts."""
        import os

        from . import topo_extract as TX

        f = feat.get("file")
        if not f:
            raise GeometryError(f"{fid}: mesh_solid needs a file")
        if not os.path.isabs(f) and not BASE_DIR:
            # relative files are relative to the PROJECT file; an unsaved project has none, and "." would be
            # the engine's own working directory (an installed anvil's checkout)
            raise GeometryError(f"{fid}: mesh file {f!r} is relative but the project is not saved yet; save "
                                "the project first or give an absolute path")
        path = f if os.path.isabs(f) else os.path.join(BASE_DIR, f)
        if not os.path.exists(path):
            raise GeometryError(f"{fid}: mesh file {f!r} not found")
        key = (path, os.path.getmtime(path))
        n_tri = _MESH_TRIS.get(key)
        if n_tri is None:
            P, F = TX.read_stl(path)
            n_tri = _MESH_TRIS[key] = int(len(F))
        # announce any build expected over 2 s, whether or not the sewn solid is cached (anvil-19: the
        # cache-hit rebuild was the silent part); a part reused from the build cache never gets here
        typ = mesh_solid_typical_s(n_tri)
        if typ > 2.0:
            import time as _time

            self.__dict__["_progress_t0"] = _time.time()
            self.__dict__["_progress_op"] = f"build {self.part['id']}"
            _progress(f"build {self.part['id']}", "start",
                      f"building part {self.part['id']!r} from {n_tri} triangles (typically {typ:.0f} s on "
                      "archserver)", typical_s=round(typ, 1), triangles=n_tri)
        if key not in _MESH_SOLIDS:
            P, F = TX.read_stl(path)
            # T-junctions (a seam tessellated finer on one side) are geometrically closed and gmsh meshes them
            # (trial2's cuff.stl: 32,096 tets raw, 32,128 repaired); split them first, so only real holes refuse
            F, n_tj = TX.repair_t_junctions(P, F)
            bad, note = TX.check_closed_mesh(P, F)
            if note:
                _MESH_NOTES[key] = note
            if bad:
                raise GeometryError(f"{fid}: the mesh in {f!r} is not one closed solid: " + "; ".join(bad))
            try:
                _MESH_SOLIDS[key] = TX.solid_from_triangles(P, F)
            except Exception as e:
                raise GeometryError(f"{fid}: the mesh in {f!r} does not close into a solid ({e})") from e
        tool = _MESH_SOLIDS[key]
        if _MESH_NOTES.get(key):
            self.warnings[fid] = {"kind": "mesh_bodies", "message": f"{fid}: {f}: " + "; ".join(_MESH_NOTES[key])}
        for tf in tool.faces():
            # no sample point: matching uses the face's bounding box, and a triangulation per face cost
            # seconds on a 5120-triangle part
            self.candidates.append(Candidate(fid, "surface", tf, None))
        self._combine(tool, feat.get("mode", "add"), fid)

    def op_transform(self, feat, fid):
        if self.body is None:
            raise GeometryError(f"{fid}: nothing to transform")
        loc = Location()
        if "rotate" in feat:
            r = feat["rotate"]
            ax = Vector(*r.get("axis", [0, 0, 1]))
            o = _vec3(r.get("origin", ["0 m"] * 3), self.params)
            ang = _angle(r.get("angle"), self.params)
            self.body = self.body.rotate(Axis(o, ax), ang)
            self.candidates = [Candidate(c.feature, c.role, c.face.rotate(Axis(o, ax), ang)) for c in self.candidates]
        if "translate" in feat:
            v = _vec3(feat["translate"], self.params)
            self.body = self.body.moved(Location(v))
            self.candidates = [Candidate(c.feature, c.role, c.face.moved(Location(v))) for c in self.candidates]
        del loc


def _bbox(f: Face):
    bb = f.bounding_box()
    return (bb.min.X, bb.min.Y, bb.min.Z, bb.max.X, bb.max.Y, bb.max.Z)


def _in_bbox(bb, p: Vector, tol=1e-6) -> bool:
    return (bb[0] - tol <= p.X <= bb[3] + tol and bb[1] - tol <= p.Y <= bb[4] + tol
            and bb[2] - tol <= p.Z <= bb[5] + tol)


def _on_face(cand: Face, f: Face, s: Vector, bb=None) -> bool:
    if bb is not None and not _in_bbox(bb, s):  # the cheap float test first; geom_type asks OCC
        return False
    if cand.geom_type != f.geom_type:
        return False
    try:
        return cand.distance_to(s) < 1e-6
    except NameError:
        raise  # a bug, never a fallback (silent-except audit, F14)
    except Exception:
        return False


def _cand_bbox(c: Candidate) -> tuple:
    """The candidate face's bounding box, cached on the candidate. (It used to overwrite c.sample, the
    sample POINT that pattern/mirror copies read.)"""
    bb = c.__dict__.get("_bb")
    if bb is None:
        bb = _bbox(c.face)
        c.__dict__["_bb"] = bb
    return bb


def _on(c: Candidate, f: Face, s: Vector) -> bool:
    return _on_face(c.face, f, s, _cand_bbox(c))


def face_samples(f: Face, n: int = 24) -> list[tuple[Vector, float]]:
    """Up to n (point, weight) samples spread over the face, weights = area."""
    try:
        bb = f.bounding_box()
        verts, tris = triangulate(f, max((bb.max - bb.min).length, 1e-9) * 0.05, 0.5)
    except NameError:
        raise  # a bug, never a fallback (silent-except audit, F14)
    except Exception:
        tris = []
    pts = []
    for t in tris:
        a, b, c = (verts[i] for i in t)
        pts.append(((a + b + c) * (1 / 3), (b - a).cross(c - a).length / 2))
    if not pts:
        return [(f.center(), 1.0)]
    pts.sort(key=lambda x: -x[1])
    pts = pts[:n]
    out = []
    for p, w in pts:
        try:
            p = _project(f, p)
        except NameError:
            raise  # a bug, never a fallback (silent-except audit, F14)
        except Exception:
            pass
        out.append((p, w))
    return out


def attribute(faces: list[Face], candidates: list[Candidate]) -> list[str]:
    """Each face gets the ref that claims most of its area, each sample point
    voting for the latest feature whose candidate surface contains it. Area
    voting keeps refs stable when coplanar faces from two features merge."""
    # Same rule as before, made fast: every candidate's bounding box and surface type are computed once,
    # and a sample point is tested exactly (distance_to) only against candidates whose box contains it and
    # whose type matches, newest first. Before, each (face, sample, candidate) asked OCC for the surface
    # type: quadratic, 32 s for a 1280-triangle mesh solid (3.3 million GetType calls).
    if not candidates:
        return [f"face:{i}" for i in range(len(faces))]
    boxes = np.empty((len(candidates), 6))
    gts = []
    for k, c in enumerate(candidates):
        boxes[k] = _cand_bbox(c)
        gts.append(c.face.geom_type)
    gts_arr = np.array([str(g) for g in gts])
    tol = 1e-6
    lo, hi = boxes[:, :3] - tol, boxes[:, 3:] + tol
    refs = []
    for i, f in enumerate(faces):
        votes: dict[str, float] = {}
        same = gts_arr == str(f.geom_type)
        for p, w in face_samples(f):
            pt = np.array([p.X, p.Y, p.Z])
            hit = np.nonzero(same & np.all((lo <= pt) & (pt <= hi), axis=1))[0]
            for k in hit[::-1]:
                c = candidates[k]
                try:
                    on = c.face.distance_to(p) < 1e-6
                except NameError:
                    raise  # a bug, never a fallback (silent-except audit, F14)
                except Exception:
                    on = False
                if on:
                    r = c.feature + (f".{c.role}" if c.role else "")
                    votes[r] = votes.get(r, 0.0) + w
                    break
        refs.append(max(votes.items(), key=lambda kv: kv[1])[0] if votes else f"face:{i}")
    return refs


def ref_matches(face_ref: str, selector: str) -> bool:
    """'e1' matches 'e1.top'; 'e1.side' matches 'e1.side.3'; exact otherwise."""
    return face_ref == selector or face_ref.startswith(selector + ".")


# ---------------------------------------------------------------- project level

def _skipped_edge_indices(b, faces, refs, tol: float = 1e-6) -> None:
    """r96 (anvil-19): a fillet_skipped warning's edges as indices on the BUILT body, the index space of
    tessellate.edge_ids and geometry.pick_edge. The skipped edges' names are taken on the body before the fillet, and
    the fillet rebuilds their neighbours, so on trial2's heel 6 of 70 names (the rib/skin junctions) were not on the
    built part. Matched by identity, else by geometry: the longest built edge whose ends and midpoint lie on the
    skipped edge within tol (a neighbour's fillet trims it to a piece of itself). Never a guess: unmatched is null."""
    from scipy.spatial import cKDTree

    tab = edge_table(b.body, faces, refs)
    if not tab:
        return
    mids = np.array([[*e.position_at(0.5)] for e, _r, _a in tab])
    tree = cKDTree(mids)
    for fid, skipped in b.skipped_edges.items():
        w = b.warnings.get(fid)
        if not w:
            continue
        out = []
        for se in skipped:
            hit = next((i for i, (e, _r, _a) in enumerate(tab) if e.is_same(se)), None)
            if hit is None:
                bb = se.bounding_box()
                c = np.array([(bb.min.X + bb.max.X) / 2, (bb.min.Y + bb.max.Y) / 2, (bb.min.Z + bb.max.Z) / 2])
                rad = 0.5 * float((bb.max - bb.min).length) + tol
                best, blen = None, -1.0
                for i in tree.query_ball_point(c, rad):
                    e = tab[i][0]
                    try:
                        if all(se.distance_to(e.position_at(t)) <= tol for t in (0.0, 0.5, 1.0)) and e.length > blen:
                            best, blen = i, float(e.length)
                    except NameError:
                        raise
                    except Exception:
                        continue
                hit = best
            out.append(hit)
        w["skipped_edge_indices"] = out
        miss = sum(1 for x in out if x is None)
        w["unmatched_edges"] = miss
        if miss:
            w["message"] += f" ({miss} of {len(out)} skipped edges have no counterpart on the built part)"


SLIVER_AREA = 1e-9  # m2 (0.001 mm2): far below any mesh size the engine picks; such a face is a near-tangency


def _sliver_warnings(warnings: dict, faces, refs) -> None:
    """Faces under SLIVER_AREA, named, as a part warning. A sliver is exact geometry, not debris: trial2's pat_sole
    (2026-11-26) has an 8 mm boss tangent to a drafted wall at its top edge; it stands 1-5 um proud of the wall over
    0.21 mm, leaving 0.0002 mm2 pieces of the boss's end faces. The mesh still builds, but its worst element is 20x
    worse, and a fillet or contact there can fail. Moving the boss 0.01 mm inward, or drafting it, removes them."""
    small = [(r, float(f.area)) for f, r in zip(faces, refs) if float(f.area) < SLIVER_AREA]
    if not small:
        return
    named = ", ".join(f"{r} ({a * 1e6:.2g} mm2)" for r, a in small[:8]) + (" ..." if len(small) > 8 else "")
    warnings["_slivers"] = {"kind": "sliver_faces", "faces": [r for r, _ in small],
                            "message": f"{len(small)} sliver face(s) under 0.001 mm2: {named}. Usually a feature "
                                       "tangent to another face (or to a drafted wall); they make the mesh's worst "
                                       "elements and can fail a fillet. Offset the feature slightly to remove them"}


def build_part(part: dict, params: dict, other: dict[str, Any], upto: str | None = None,
               strict: str | None = None) -> Built:
    """strict=<feature id>: raise if that feature fails (feature.add/update)."""
    b = PartBuilder(part, params, other)
    used = set()
    errors: dict[str, dict] = {}
    for n, feat in enumerate(part.get("features", [])):
        fid = feat.get("id") or f"f{n}"
        if fid in used:
            raise GeometryError(f"duplicate feature id {fid!r} in part {part['id']!r}")
        used.add(fid)
        # CR-3: a feature that fails to rebuild is skipped and the rest builds.
        snapshot = (b.body, list(b.candidates))
        try:
            b.run(feat, fid)
        except Exception as e:
            b.body, b.candidates = snapshot
            msg = str(e) if isinstance(e, GeometryError) else f"{type(e).__name__}: {e}"
            errors[fid] = {"kind": "geometry", "message": msg}
            if strict == fid:
                raise GeometryError(f"part {part['id']!r} feature {fid!r} ({feat.get('op')}): {msg}") from e
        b.feature_ids.append(fid)
        if upto is not None and fid == upto:
            break
    faces = _faces(b.body)
    refs = attribute(faces, b.candidates) if faces else []
    if b.__dict__.get("_progress_t0") is not None:
        import time as _time

        _progress(b.__dict__["_progress_op"], "done", f"built part {part['id']!r}",
                  elapsed_s=round(_time.time() - b.__dict__["_progress_t0"], 1))
    _sliver_warnings(b.warnings, faces, refs)
    if b.skipped_edges and b.body is not None:
        _skipped_edge_indices(b, faces, refs)
    return Built(part["id"], b.body, faces, refs, errors=errors, warnings=dict(b.warnings), sketches=b.sketches,
                 feature_ids=b.feature_ids,
                 profiles=b.profiles(), open_wires=[e for w in b.open_wires.values() for e in w], hole_positions=getattr(b, "hole_pos", {}),
                 hole_threads=dict(getattr(b, "hole_threads", {})))


def build_order(doc: dict) -> tuple[list[dict], dict[str, str]]:
    """Parts in boolean-dependency order (tools before their targets), and a
    message per part caught in a dependency cycle (contract r21)."""
    parts = {p_["id"]: p_ for p_ in doc.get("parts", [])}
    def _dep(f):
        if f.get("op") == "boolean":
            return f.get("tool")
        u = f.get("until")
        return u.get("part") if isinstance(u, dict) else None

    deps = {pid: [d for d in (_dep(f) for f in p_.get("features", [])) if d in parts and d != pid]
            for pid, p_ in parts.items()}
    order, state, cyc = [], {}, {}

    def visit(pid, stack):
        if state.get(pid) == 2:
            return
        if state.get(pid) == 1:
            loop = stack[stack.index(pid):] + [pid]
            for q in loop:
                cyc[q] = "boolean dependency cycle: " + " -> ".join(loop)
            return
        state[pid] = 1
        for d in deps[pid]:
            visit(d, stack + [pid])
        state[pid] = 2
        order.append(parts[pid])

    for pid in parts:  # document order only breaks ties
        visit(pid, [])
    return order, cyc


# Per-part build cache. An edit used to rebuild EVERY part: three untouched 5120-triangle mesh parts
# added ~15 s each to an edit of a fourth (anvil-19's measurement). A stale entry would be wrong geometry
# that looks right, so the key holds everything a part build reads: the part document, every resolved
# parameter value, the keys of the parts it reads (boolean tools, until-parts), each mesh file's resolved
# absolute path and mtime, and the build123d/OCP versions. Geometry does not read the
# material. Bump BUILD_CACHE_VERSION whenever what a build produces changes.
BUILD_CACHE_VERSION = 1
_BUILD_CACHE: dict = {}
_BUILD_CACHE_MAX = 64


def _versions() -> str:
    import build123d

    try:
        from importlib.metadata import version

        ocp = version("cadquery-ocp")
    except Exception:
        ocp = "?"
    return f"{BUILD_CACHE_VERSION}|{getattr(build123d, '__version__', '?')}|{ocp}"


def _part_key(part: dict, params: dict, dep_keys: dict) -> str:
    import hashlib
    import json
    import os

    mtimes = []
    for f in part.get("features", []):
        if f.get("op") == "mesh_solid" and f.get("file"):
            path = f["file"] if os.path.isabs(f["file"]) else os.path.join(BASE_DIR or "<unsaved>", f["file"])
            try:
                mtimes.append((path, os.path.getmtime(path)))
            except OSError:
                mtimes.append((path, None))
    pv = sorted((k, repr(getattr(v, "magnitude", v)), str(getattr(v, "units", ""))) for k, v in params.items())
    deps = sorted((d, dep_keys.get(d)) for d in _part_deps(part))
    # BASE_DIR itself is not in the key: each mesh path above is already resolved against it, so a relative
    # path still changes the key when the directory does, and absolute paths no longer go cold on a first
    # "Save as" to a new directory (anvil-19: all four parts rebuilt, 31.1 s instead of 8 s)
    blob = json.dumps([part, pv, deps, mtimes, _versions()], sort_keys=True, default=str)
    return hashlib.sha256(blob.encode()).hexdigest()


def _part_deps(part: dict) -> list:
    out = []
    for f in part.get("features", []):
        if f.get("op") == "boolean" and f.get("tool"):
            out.append(f["tool"])
        u = f.get("until")
        if isinstance(u, dict) and u.get("part"):
            out.append(u["part"])
    return out


def build_all(doc: dict, params: dict, strict: tuple[str, str] | None = None) -> dict[str, Built]:
    out: dict[str, Built] = {}
    shapes: dict[str, Any] = {}
    keys: dict[str, str] = {}
    ordered, cycles = build_order(doc)
    for part in ordered:
        if part["id"] in cycles:
            # build it without the booleans that close the cycle
            part = dict(part)
            bad = [f for f in part.get("features", []) if f.get("op") == "boolean" and f.get("tool") in cycles]
            part["features"] = [f for f in part.get("features", []) if f not in bad]
            bp = build_part(part, params, shapes)
            for f in bad:
                bp.errors[f.get("id") or "boolean"] = {"kind": "geometry", "message": cycles[part["id"]]}
            import uuid

            keys[part["id"]] = uuid.uuid4().hex  # never cached: whatever reads it must rebuild too
            out[part["id"]] = bp
            shapes[part["id"]] = bp
            continue
        is_strict = bool(strict and strict[0] == part["id"])
        key = _part_key(part, params, keys)
        keys[part["id"]] = key
        bp = None if is_strict else _BUILD_CACHE.get(key)
        if bp is not None:
            bp.consumed_by = None  # set again below by whichever boolean consumes it in THIS document
        else:
            bp = build_part(part, params, shapes, strict=strict[1] if is_strict else None)
            _BUILD_CACHE[key] = bp
            while len(_BUILD_CACHE) > _BUILD_CACHE_MAX:
                _BUILD_CACHE.pop(next(iter(_BUILD_CACHE)))
        for f in part.get("features", []):
            if f.get("op") == "boolean" and f.get("tool") in out and f.get("id") not in bp.errors:
                out[f["tool"]].consumed_by = f"{part['id']}#{f.get('id')}"
        out[part["id"]] = bp
        shapes[part["id"]] = bp
    return out


def _planar_taper(tool, taper: float):
    """A drafted extrusion's side faces as PLANES where they are planar. With a taper, build123d extrudes along the
    face's normal; where the sketch's normal is opposite to the extrusion direction (a clockwise sketch extruded
    along +z, say) it builds every side as a B-spline surface, though the side of a tapered straight edge is exactly
    a plane, and OCC's fillet cannot blend against those patches (trial2's cast sole, 2026-11-26: rib/skin junctions
    failed at any radius, 0.3 mm included; with planar sides they fillet alone and together at R3 and R5). Each
    non-planar face with four coplanar corners is rebuilt as a planar quad through those corners (in wire order),
    and the faces are sewn into a solid. Arc sides (cones) have more than four corners, or none coplanar, and keep
    their surface. The rebuilt solid must be valid and of the same volume, else the original tool is kept."""
    if not taper or tool is None:
        return tool
    import numpy as _np
    from build123d import Polyline
    from OCP.BRep import BRep_Tool
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeSolid, BRepBuilderAPI_Sewing
    from OCP.BRepTools import BRepTools_WireExplorer

    solids = tool.solids() if hasattr(tool, "solids") else [tool]
    out, changed = [], False
    for sol in solids:
        sew = BRepBuilderAPI_Sewing(1e-9)
        any_ = False
        added = []
        for f in sol.faces():
            quad = None
            if f.geom_type != GeomType.PLANE:
                ex = BRepTools_WireExplorer(f.outer_wire().wrapped)
                pts = []
                while ex.More():
                    p_ = BRep_Tool.Pnt_s(ex.CurrentVertex())
                    pts.append((p_.X(), p_.Y(), p_.Z()))
                    ex.Next()
                if len(pts) == 4:
                    V = _np.array(pts)
                    n = _np.cross(V[1] - V[0], V[2] - V[0])
                    nn = _np.linalg.norm(n)
                    size = float(_np.linalg.norm(V.max(axis=0) - V.min(axis=0)))
                    if nn > 0 and abs(float(_np.dot(V[3] - V[0], n / nn))) <= 1e-9 * max(size, 1e-3):
                        try:
                            q = Face(Wire(Polyline(*pts, close=True).edges()))
                            if q.geom_type == GeomType.PLANE:
                                quad = q
                        except Exception:
                            quad = None
            shape_ = quad.wrapped if quad is not None else f.wrapped
            if quad is not None:
                any_ = True
            sew.Add(shape_)
            added.append(shape_)
        if not any_:
            out.append(sol)
            continue
        try:
            sew.Perform()
            # the shell is built in the ORIGINAL face order (sewing reorders), so face:N selectors and every
            # index-aligned list keep pointing at the same faces
            from OCP.BRep import BRep_Builder
            from OCP.TopoDS import TopoDS_Shell

            bb = BRep_Builder()
            shell = TopoDS_Shell()
            bb.MakeShell(shell)
            for orig in added:
                mod = sew.Modified(orig)
                bb.Add(shell, mod if not mod.IsNull() else orig)
            mk = BRepBuilderAPI_MakeSolid(shell)
            ns = Solid(mk.Solid())
            if ns.volume < 0:
                ns = -ns
            if not ns.is_valid or abs(abs(ns.volume) - sol.volume) > 1e-9 * abs(sol.volume) + 1e-18 \
                    or len(ns.faces()) != len(added):
                return tool
        except Exception:
            return tool
        out.append(ns)
        changed = True
    if not changed:
        return tool
    return out[0] if len(out) == 1 else Compound(out)


def select_faces(built: Built, select: str) -> list[int]:
    """Region selector -> face indices. 'faces_of:<ref>', '<ref>', 'face:<i>', 'all', joined by '|' (or ',':
    trial2 wrote "face:5,face:6,..." and validate died with an internal ValueError)."""
    sels = [s.strip() for s in re.split(r"[|,]", select) if s.strip()]
    idx: list[int] = []
    for s in sels:
        if s in ("all", "faces_of:all"):
            idx.extend(range(len(built.faces)))
            continue
        if s.startswith("faces_of:"):
            s = s.split(":", 1)[1]
        if s.startswith("face:"):
            try:
                idx.append(int(s.split(":", 1)[1]))
            except ValueError:
                raise GeometryError(f"selector {s!r}: face:<index> takes an integer (join several with '|')") from None
            continue
        idx.extend(i for i, r in enumerate(built.refs) if ref_matches(r, s))
    return sorted(set(idx))


# Never build a Compound with children= from cached shapes: build123d then sets the cached shape's parent,
# and export_step of a shape with a parent writes an empty STEP file. Compound(list(...)) does not reparent.
def tessellate(built: Built, tol: float | None = None, ang: float = 0.35) -> dict:
    pos: list[float] = []
    nor: list[float] = []
    ind: list[int] = []
    fids: list[int] = []
    edges: list[float] = []
    faces, _refs = built.all_faces()
    things = ([built.shape] if built.shape is not None else []) + [f for _, f in built.profiles] + built.open_wires
    if not things:
        return {"part": built.part, "unit": "m", "positions": [], "normals": [], "indices": [],
                "face_ids": [], "edges": [], "bbox": None, "errors": built.errors, "sketch_faces": [],
                "edge_ids": [], "consumed_by": built.consumed_by}
    bb = Compound(list(things)).bounding_box()
    size = max((bb.max - bb.min).length, 1e-9)
    tol = tol if tol is not None else size * 1.5e-3
    base = 0
    for fi, f in enumerate(faces):
        verts, tris = triangulate(f, tol, ang)
        if not tris:
            continue
        for v in verts:
            pos.extend((v.X, v.Y, v.Z))
            try:
                n = f.normal_at(v)
            except NameError:
                raise  # a bug, never a fallback (silent-except audit, F14)
            except Exception:
                n = Vector(0, 0, 1)
            nor.extend((n.X, n.Y, n.Z))
        for t in tris:
            a, b_, c = (verts[i] for i in t)
            tn = (b_ - a).cross(c - a)
            n = f.normal_at((a + b_ + c) * (1 / 3))
            if tn.dot(n) < 0:
                t = (t[0], t[2], t[1])
            ind.extend((base + t[0], base + t[1], base + t[2]))
            fids.append(fi)
        base += len(verts)
    all_edges = (list(built.shape.edges()) if built.shape is not None else []) + \
        [e for _, f in built.profiles for e in f.edges()] + list(built.open_wires)
    edge_ids: list[int] = []
    n_solid = len(built.shape.edges()) if built.shape is not None else 0
    for ei, e in enumerate(all_edges):
        try:
            L = e.length
            npts = max(2, min(64, int(math.ceil(L / (size / 60))) + 1)) if e.geom_type.name != "LINE" else 2
            pts = [e.position_at(i / (npts - 1)) for i in range(npts)]
        except NameError:
            raise  # a bug, never a fallback (silent-except audit, F14)
        except Exception:
            continue
        for a, b_ in zip(pts[:-1], pts[1:]):
            edges.extend((a.X, a.Y, a.Z, b_.X, b_.Y, b_.Z))
            edge_ids.append(ei if ei < n_solid else -1)  # -1: sketch profile / open wire
    return {
        "part": built.part,
        "unit": "m",
        "positions": pos,
        "normals": nor,
        "indices": ind,
        "face_ids": fids,
        "edges": edges,
        "bbox": [[bb.min.X, bb.min.Y, bb.min.Z], [bb.max.X, bb.max.Y, bb.max.Z]],
        "errors": built.errors,
        "warnings": built.warnings,
        "sketch_faces": list(range(len(built.faces), len(faces))),
        "edge_ids": edge_ids,
        "consumed_by": built.consumed_by,
    }


def pick(built: Built, face_index: int, regions: dict) -> dict:
    faces, refs = built.all_faces()
    if not (0 <= face_index < len(faces)):
        raise GeometryError(f"part {built.part!r} has no face {face_index}")
    f = faces[face_index]
    ref = refs[face_index]
    in_regions = [name for name, idx in regions.items() if face_index in idx]
    out = {
        "part": built.part,
        "face_index": face_index,
        "ref": ref,
        "feature": ref.split(".")[0] if not ref.startswith("face:") else None,
        "surface": surface_name(f),
        "area": f"{f.area:.6g} m**2",
        "regions": in_regions,
    }
    if face_index >= len(built.faces):
        out["sketch"] = True
        out["feature"] = ref.split(".")[0]
    fr = face_frame(f)
    if fr:
        out["frame"] = fr
    return out


def posed(built: Built, pose: dict) -> Built:
    """A copy of a built part moved by an assembly pose {pos: [x, y, z] m, quat: [w, x, y, z]}: shape and
    faces transformed together, so face indices and refs still match."""
    import copy as _copy

    from OCP.gp import gp_Quaternion, gp_Trsf, gp_Vec
    from OCP.TopLoc import TopLoc_Location

    w, x, y, z = pose.get("quat", [1, 0, 0, 0])
    t = gp_Trsf()
    t.SetRotation(gp_Quaternion(x, y, z, w))
    t.SetTranslationPart(gp_Vec(*pose.get("pos", [0, 0, 0])))
    loc = Location(TopLoc_Location(t))
    out = _copy.copy(built)
    out.shape = built.shape.moved(loc) if built.shape is not None else None
    out.faces = [f.moved(loc) for f in built.faces]
    return out


def measure(built: Built, rho: float | None, face_indices: list[int] | None = None) -> dict:
    s = built.shape
    out: dict[str, Any] = {"part": built.part}
    if s is None:
        return out
    out["volume"] = f"{s.volume:.6g} m**3"
    out["area"] = f"{sum(f.area for f in built.faces):.6g} m**2"
    bb = s.bounding_box()
    out["bbox"] = [[bb.min.X, bb.min.Y, bb.min.Z], [bb.max.X, bb.max.Y, bb.max.Z]]
    out["size"] = [f"{(bb.max.X - bb.min.X):.6g} m", f"{(bb.max.Y - bb.min.Y):.6g} m", f"{(bb.max.Z - bb.min.Z):.6g} m"]
    if rho is not None:
        out["mass"] = f"{s.volume * rho:.6g} kg"
    if face_indices:
        out["faces_area"] = f"{sum(built.faces[i].area for i in face_indices):.6g} m**2"
        if len(face_indices) == 2:
            a, b_ = built.faces[face_indices[0]], built.faces[face_indices[1]]
            out["distance"] = f"{a.distance_to(b_):.6g} m"
    return out


def export_brep(built: Built, path: str):
    from build123d import export_brep as _exp

    _exp(built.shape, path)


# ---------------------------------------------------------------- edges (contract section 18)

def edge_table(shape, faces: list[Face], refs: list[str]) -> list[tuple[Edge, str, list[int]]]:
    """(edge, stable ref, adjacent face indices) for every edge of the solid.
    Ref: edge:<refA>&<refB> (sorted), with [k] by midpoint (x, y, z) when two
    faces share several edges; a seam (one face) is edge:<ref>#seam."""
    if shape is None:
        return []
    face_edges = [list(f.edges()) for f in faces]
    rows = []
    for e in shape.edges():
        adj = [i for i, fe in enumerate(face_edges) if any(e.is_same(x) for x in fe)]
        mid = e.position_at(0.5)
        uniq = sorted(set(adj))
        if len(uniq) >= 2:
            key = "edge:" + "&".join(sorted(refs[i] for i in uniq[:2]))
        else:
            key = f"edge:{refs[uniq[0]]}#seam" if uniq else "edge:?"
        rows.append([e, key, uniq, (round(mid.X, 9), round(mid.Y, 9), round(mid.Z, 9))])
    groups: dict[str, list] = {}
    for r in rows:
        groups.setdefault(r[1], []).append(r)
    for key, grp in groups.items():
        if len(grp) > 1:
            for k, r in enumerate(sorted(grp, key=lambda r: r[3])):
                r[1] = f"{key}[{k}]"
    return [(r[0], r[1], r[2]) for r in rows]


def _canonical_edge_ref(ref: str) -> str:
    """edge:A&B[k] with the two face refs in the order edge_table names them (sorted). trial2: 'edge:e4.side.0&e2.top'
    matched nothing because the edge is named 'edge:e2.top&e4.side.0'; either order is accepted now."""
    m = re.fullmatch(r"edge:([^&\[#]+)&([^&\[#]+)(\[\d+\])?", str(ref))
    if not m:
        return ref
    a, b = sorted((m.group(1), m.group(2)))
    return f"edge:{a}&{b}{m.group(3) or ''}"


def resolve_edges(shape, faces, refs, ref: str) -> list[Edge]:
    """Edges matching an edge ref (the two face refs in either order). Without [k], a ref matches every edge of that
    face pair."""
    ref = _canonical_edge_ref(ref)
    tab = edge_table(shape, faces, refs)
    hit = [e for e, r, _ in tab if r == ref or (r.startswith(ref + "[") and "[" not in ref)]
    return hit


def pick_edge(built: Built, edge_index: int) -> dict:
    from OCP.BRepAdaptor import BRepAdaptor_Curve
    from OCP.GeomAbs import GeomAbs_Circle, GeomAbs_Line

    tab = edge_table(built.shape, built.faces, built.refs)
    if not (0 <= edge_index < len(tab)):
        raise GeometryError(f"part {built.part!r} has no edge {edge_index}")
    e, ref, adj = tab[edge_index]
    out = {"part": built.part, "edge_index": edge_index, "ref": ref, "length": f"{e.length:.6g} m",
           "faces": [built.refs[i] for i in adj], **_edge_core(e)}
    c = BRepAdaptor_Curve(e.wrapped)
    t = c.GetType()
    if t == GeomAbs_Line:
        a, b = e.position_at(0), e.position_at(1)
        d = (b - a).normalized()
        out["curve"] = "line"
        out["line"] = {"origin": [a.X, a.Y, a.Z], "dir": [d.X, d.Y, d.Z]}
    elif t == GeomAbs_Circle:
        ci = c.Circle()
        o, n = ci.Location(), ci.Axis().Direction()
        out["curve"] = "circle"
        out["circle"] = {"center": [o.X(), o.Y(), o.Z()], "normal": [n.X(), n.Y(), n.Z()], "radius": ci.Radius()}
    else:
        out["curve"] = _curve_kind(c)
    return out


def _curve_kind(c) -> str:
    """line | circle | ellipse | bspline | bezier | other, from an OCC curve adaptor."""
    from OCP.GeomAbs import GeomAbs_BezierCurve, GeomAbs_BSplineCurve, GeomAbs_Circle, GeomAbs_Ellipse, GeomAbs_Line

    return {GeomAbs_Line: "line", GeomAbs_Circle: "circle", GeomAbs_Ellipse: "ellipse",
            GeomAbs_BSplineCurve: "bspline", GeomAbs_BezierCurve: "bezier"}.get(c.GetType(), "other")


def _edge_core(e) -> dict:
    """Every edge, whatever its curve (trial2, 2026-11-27: a lofted part's edges came back as curve "other" with no
    position, and t2-mech brute-forced 56 refs to find one): start, end, midpoint, bounding box, length (m)."""
    a, m, b = e.position_at(0), e.position_at(0.5), e.position_at(1)
    bb = e.bounding_box()
    return {"start": [a.X, a.Y, a.Z], "end": [b.X, b.Y, b.Z], "midpoint": [m.X, m.Y, m.Z],
            "bbox": [bb.min.X, bb.min.Y, bb.min.Z, bb.max.X, bb.max.Y, bb.max.Z], "length_m": float(e.length)}


def edges_info(built: Built) -> list[dict]:
    """geometry.edges: every edge of the solid in one call, in pick_edge's index order (= tessellate.edge_ids):
    index, ref, its face refs, curve kind, length and midpoint."""
    from OCP.BRepAdaptor import BRepAdaptor_Curve

    out = []
    for i, (e, ref, adj) in enumerate(edge_table(built.shape, built.faces, built.refs)):
        m = e.position_at(0.5)
        out.append({"index": i, "ref": ref, "faces": [built.refs[j] for j in adj],
                    "curve": _curve_kind(BRepAdaptor_Curve(e.wrapped)), "length_m": float(e.length),
                    "midpoint": [m.X, m.Y, m.Z]})
    return out


def edge_near(built: Built, point, n: int = 5, face: str | None = None) -> list[dict]:
    """geometry.edge_near: the n edges nearest a point (m, part frame), nearest first, with their distance; with
    `face`, only edges bordering that face ref. Candidates are ranked by bounding-box distance first, then measured
    exactly, so a 1,042-edge part stays fast."""
    from OCP.BRepAdaptor import BRepAdaptor_Curve

    p = Vector(*map(float, point))
    tab = edge_table(built.shape, built.faces, built.refs)
    rows = []
    for i, (e, ref, adj) in enumerate(tab):
        fr = [built.refs[j] for j in adj]
        if face is not None and face not in fr:
            continue
        bb = e.bounding_box()
        lo, hi = np.array([bb.min.X, bb.min.Y, bb.min.Z]), np.array([bb.max.X, bb.max.Y, bb.max.Z])
        q = np.array([p.X, p.Y, p.Z])
        rows.append((float(np.linalg.norm(np.maximum(0, np.maximum(lo - q, q - hi)))), i, e, ref, fr))
    if face is not None and not rows:
        raise GeometryError(f"part {built.part!r}: no edge borders face {face!r}")
    rows.sort(key=lambda r: r[0])
    exact = []
    for lb, i, e, ref, fr in rows:
        if len(exact) >= n and lb > exact[n - 1][0]:
            break  # no remaining edge can be closer than the n-th found
        exact.append((float(e.distance_to(p)), i, e, ref, fr))
        exact.sort(key=lambda r: r[0])
    return [{"index": i, "ref": ref, "faces": fr, "distance_m": d, "curve": _curve_kind(BRepAdaptor_Curve(e.wrapped)),
             "length_m": float(e.length), **_edge_core(e)} for d, i, e, ref, fr in exact[:n]]



def resolve_entity(built: Built, face=None, edge=None):
    """A face/edge (index or ref) of a part, or the whole solid."""
    if face is not None:
        if isinstance(face, int):
            return built.faces[face]
        idx = select_faces(built, face)
        if len(idx) != 1:
            raise GeometryError(f"face {face!r} of {built.part!r} matches {len(idx)} faces")
        return built.faces[idx[0]]
    if edge is not None:
        tab = edge_table(built.shape, built.faces, built.refs)
        if isinstance(edge, int):
            return tab[edge][0]
        hit = [e for e, r, _ in tab if r == edge]
        if len(hit) != 1:
            raise GeometryError(f"edge {edge!r} of {built.part!r} matches {len(hit)} edges")
        return hit[0]
    if built.shape is None:
        raise GeometryError(f"part {built.part!r} has no geometry")
    return built.shape


def measure_pair(ea, eb) -> dict:
    """Minimum distance with the two closest points; angle between plane
    normals or line directions when both are defined (contract section 18)."""
    d, pa, pb = ea.distance_to_with_closest_points(eb)
    out = {"distance": f"{d:.6g} m", "points": [[pa.X, pa.Y, pa.Z], [pb.X, pb.Y, pb.Z]]}

    def direction(e):
        if isinstance(e, Face) and e.geom_type == GeomType.PLANE:
            return e.normal_at(e.center()), "plane"
        if isinstance(e, Edge) and e.geom_type.name == "LINE":
            return (e.position_at(1) - e.position_at(0)).normalized(), "line"
        return None, None

    (va, ka), (vb, kb) = direction(ea), direction(eb)
    if va is not None and vb is not None and ka == kb:
        c = max(-1.0, min(1.0, va.dot(vb)))
        ang = math.degrees(math.acos(abs(c)))  # unsigned, 0..90 deg
        out["angle"] = f"{ang:.6g} deg"
    return out


def obb_dims(built: Built) -> list[float]:
    """Edge lengths (m) of the part's oriented bounding box (OCP Bnd_OBB): the stock size."""
    from OCP.Bnd import Bnd_OBB
    from OCP.BRepBndLib import BRepBndLib

    box = Bnd_OBB()
    BRepBndLib.AddOBB_s(built.shape.wrapped, box, True, True, False)
    return [2.0 * box.XHSize(), 2.0 * box.YHSize(), 2.0 * box.ZHSize()]


def min_wall_estimate(built: Built, n: int = 3000) -> dict:
    """Approximate minimum wall thickness (contract section 38): rays cast inward along the normals
    from up to n area-weighted points on the tessellated surface, nearest opposite hit. A feature
    thinner than the sampling spacing (sqrt(area / n), returned) that falls between samples can be
    missed; it is an estimate, not a measurement."""
    import numpy as np

    shp = built.shape
    if shp is None:
        return {"min_wall": None, "spacing": None, "samples": 0}
    bb = shp.bounding_box()
    defl = max((bb.max - bb.min).length / 200.0, 1e-6)
    P, T = [], []
    for f in shp.faces():
        vs, ts = triangulate(f, defl)
        if not ts:
            continue
        o = len(P)
        P.extend((v.X, v.Y, v.Z) for v in vs)
        T.extend((a + o, b + o, c + o) for a, b, c in ts)
    if not T:
        return {"min_wall": None, "spacing": None, "samples": 0}
    P = np.asarray(P, dtype=float)
    T = np.asarray(T, dtype=np.int64)
    A, B, C = P[T[:, 0]], P[T[:, 1]], P[T[:, 2]]
    cr = np.cross(B - A, C - A)
    area2 = np.linalg.norm(cr, axis=1)
    keep = area2 > 0
    A, B, C, cr, area2 = A[keep], B[keep], C[keep], cr[keep], area2[keep]
    nrm = cr / area2[:, None]
    area = 0.5 * area2
    rng = np.random.default_rng(0)
    k = n
    # n points, area-weighted, uniformly inside their triangles (a box tessellates to 12 triangles:
    # sampling whole triangles gave an 18.7 mm spacing on a 10 mm bar)
    pick = rng.choice(len(area), size=k, replace=True, p=area / area.sum())
    r1, r2 = rng.random(k), rng.random(k)
    flip = r1 + r2 > 1
    r1, r2 = np.where(flip, 1 - r1, r1), np.where(flip, 1 - r2, r2)
    eps = 1e-6 * (bb.max - bb.min).length
    O = A[pick] + r1[:, None] * (B[pick] - A[pick]) + r2[:, None] * (C[pick] - A[pick]) - eps * nrm[pick]
    D = -nrm[pick]
    e1, e2 = B - A, C - A
    best = np.full(len(pick), np.inf)
    for s in range(0, len(pick), 128):
        o, d = O[s:s + 128, None, :], D[s:s + 128, None, :]
        pv = np.cross(d, e2[None])
        det = np.einsum("rtk,tk->rt", pv, e1)
        ok = np.abs(det) > 1e-18
        inv = np.where(ok, 1.0 / np.where(ok, det, 1.0), 0.0)
        tv = o - A[None]
        u = np.einsum("rtk,rtk->rt", tv, pv) * inv
        qv = np.cross(tv, e1[None])
        v = np.einsum("rk,rtk->rt", d[:, 0, :], qv) * inv
        t = np.einsum("tk,rtk->rt", e2, qv) * inv
        # only an OPPOSITE wall counts (hit normal within 60 deg of anti-parallel to the source normal):
        # from a point near an acute edge the inward ray leaves through the adjacent face at once, which
        # measures edge sharpness, not wall thickness (the nozzle's exit lip read 0.06 mm)
        facing = np.einsum("rk,tk->rt", d[:, 0, :], nrm) > 0.5
        hit = ok & (u >= 0) & (v >= 0) & (u + v <= 1) & (t > eps) & facing
        tt = np.where(hit, t, np.inf).min(axis=1)
        best[s:s + 128] = tt
    finite = best[np.isfinite(best)]
    return {"min_wall": float(finite.min() + eps) if len(finite) else None,
            "spacing": float(np.sqrt(area.sum() / k)), "samples": int(k)}


# ---------------------------------------------------------------- faces for motion (contract section 51.2)

def _vec(p) -> list[float]:
    return [float(p.X()), float(p.Y()), float(p.Z())]


def _face_points(f: Face, n: int = 400) -> np.ndarray:
    """Points on a trimmed face (its tessellation vertices): extents and axial ranges come from these."""
    try:
        bb = f.bounding_box()
        verts, _ = triangulate(f, max((bb.max - bb.min).length, 1e-9) * 0.02, 0.3)
    except NameError:
        raise  # a bug, never a fallback (silent-except audit, F14)
    except Exception:
        verts = []
    pts = [[v.X, v.Y, v.Z] for v in verts] or [[v.X, v.Y, v.Z] for v in f.vertices()]
    return np.asarray(pts, dtype=float)  # every point: extents are min/max, and thinning dropped boundary vertices


def _frame_bounds(f: Face, o, x, y, z) -> tuple[np.ndarray, np.ndarray] | None:
    """(lo, hi) of a face in the frame (o; x, y, z), from its exact geometry: the face is moved into that frame and
    OCC's optimal bounding box is taken. Extents from tessellation points were short by up to 0.036 mm on 78 faces
    (anvil-motion-dd's descriptor check, 2026-11-26): the points were thinned to 400, dropping boundary vertices, and
    a chord lies inside a curved boundary anyway. None if OCC cannot bound it (the caller uses all the points)."""
    from OCP.Bnd import Bnd_Box
    from OCP.BRepBndLib import BRepBndLib
    from OCP.BRepBuilderAPI import BRepBuilderAPI_Transform
    from OCP.gp import gp_Ax3, gp_Dir, gp_Pnt, gp_Trsf

    try:
        t = gp_Trsf()
        t.SetTransformation(gp_Ax3(gp_Pnt(*map(float, o)), gp_Dir(*map(float, z)), gp_Dir(*map(float, x))))
        moved = BRepBuilderAPI_Transform(f.wrapped, t, True).Shape()
        box = Bnd_Box()
        BRepBndLib.AddOptimal_s(moved, box, False, False)
        if box.IsVoid():
            return None
        lo, hi = box.CornerMin(), box.CornerMax()  # Bnd_Box.Get() returns an unregistered type in this OCP
        return np.array([lo.X(), lo.Y(), lo.Z()]), np.array([hi.X(), hi.Y(), hi.Z()])
    except (NameError, TypeError, AttributeError):
        raise  # a bug (an OCP binding mismatch hid here once), never a fallback (silent-except audit, F14)
    except Exception:
        return None


def face_info(built: Built) -> list[dict]:
    """Section 51.2 geometry.faces: per face of the solid, its stable ref, surface type, area and the
    parameters a seat needs, in the part frame, metres. `inner` (cylinder, sphere, cone): the material is
    outside the surface (a bore or a socket); it is the sign of the outward normal against the radial
    direction, which follows the face orientation (verified on a shaft, a bore, a ball and a socket)."""
    from OCP.BRepAdaptor import BRepAdaptor_Surface

    out = []
    threads = getattr(built, "hole_threads", {}) or {}
    for i, (f, ref) in enumerate(zip(built.faces, built.refs)):
        rec: dict = {"ref": ref, "index": i, "area": float(f.area)}
        head = ref.split(".")
        if len(head) > 1 and head[0] in threads and head[1] == "wall":
            rec["thread"] = threads[head[0]]  # r79: the hole's named thread, on its wall
        gt = f.geom_type
        s = face_sample_point(f)
        n = f.normal_at(s).normalized()
        ad = BRepAdaptor_Surface(f.wrapped)
        pts = _face_points(f)
        try:
            if gt == GeomType.PLANE:
                fr = face_frame(f)
                o = np.asarray(fr["origin"])
                x = np.asarray(fr["x_dir"])
                nn = np.asarray([n.X, n.Y, n.Z])
                y = np.cross(nn, x)
                fb = _frame_bounds(f, o, x, y, nn)
                if fb is not None:
                    ext = [float(fb[0][0]), float(fb[0][1]), float(fb[1][0]), float(fb[1][1])]
                else:
                    uv = np.stack([(pts - o) @ x, (pts - o) @ y], axis=1)
                    ext = [float(uv[:, 0].min()), float(uv[:, 1].min()), float(uv[:, 0].max()), float(uv[:, 1].max())]
                rec.update(type="plane", origin=o.tolist(), normal=nn.tolist(), x_dir=x.tolist(), extent=ext)
            elif gt in (GeomType.CYLINDER, GeomType.CONE):
                g = ad.Cylinder() if gt == GeomType.CYLINDER else ad.Cone()
                ax = g.Axis()
                o = np.asarray(_vec(ax.Location()))
                a = np.asarray(_vec(ax.Direction()))
                t = (pts - o) @ a
                px = np.cross(a, [1.0, 0, 0]) if abs(a[0]) < 0.9 else np.cross(a, [0, 1.0, 0])
                fb = _frame_bounds(f, o, px / np.linalg.norm(px), None, a)
                if fb is not None:
                    t = np.array([fb[0][2], fb[1][2]])
                sp_ = np.asarray([s.X, s.Y, s.Z])
                radial = (sp_ - o) - a * ((sp_ - o) @ a)
                inner = bool(np.dot([n.X, n.Y, n.Z], radial) < 0)
                if gt == GeomType.CYLINDER:
                    rec.update(type="cylinder", origin=o.tolist(), axis=a.tolist(), radius=float(g.Radius()),
                               axial_range=[float(t.min()), float(t.max())], inner=inner)
                else:
                    rec.update(type="cone", origin=o.tolist(), axis=a.tolist(), ref_radius=float(g.RefRadius()),
                               half_angle=float(g.SemiAngle()), apex=_vec(g.Apex()),
                               axial_range=[float(t.min()), float(t.max())], inner=inner)
            elif gt == GeomType.SPHERE:
                g = ad.Sphere()
                c = np.asarray(_vec(g.Location()))
                sp_ = np.asarray([s.X, s.Y, s.Z])
                rec.update(type="sphere", centre=c.tolist(), radius=float(g.Radius()),
                           inner=bool(np.dot([n.X, n.Y, n.Z], sp_ - c) < 0))
            elif gt == GeomType.TORUS:
                g = ad.Torus()
                ax = g.Axis()
                rec.update(type="torus", origin=_vec(ax.Location()), axis=_vec(ax.Direction()),
                           major_radius=float(g.MajorRadius()), minor_radius=float(g.MinorRadius()))
            else:
                rec["type"] = {GeomType.BSPLINE: "bspline", GeomType.BEZIER: "bezier"}.get(gt, "other")
        except (NameError, TypeError, AttributeError):
            raise  # a bug, never a fallback (silent-except audit, F14)
        except Exception as e:  # a surface OCC cannot classify: still listed, with the reason
            rec.update(type="other", note=f"{type(e).__name__}: {e}")
        if rec.get("type") in ("other", "bspline", "bezier"):
            # trial2 (2026-11-27): loft faces came back as "other" with no position at all. The core fields every
            # face can have: centroid, bbox and the outward normal there
            c = f.center()
            bb = f.bounding_box()
            nc = f.normal_at(c).normalized()
            rec.update(centroid=[c.X, c.Y, c.Z], normal=[nc.X, nc.Y, nc.Z],
                       bbox=[bb.min.X, bb.min.Y, bb.min.Z, bb.max.X, bb.max.Y, bb.max.Z])
        out.append(rec)
    return out


def mass_properties(built: Built, density: float) -> dict:
    """Section 51.2 part.mass_properties: volume integrals of the solid (OCC GProp, unit density) times
    the density. Inertia is about the centre of mass, in the part frame, kg m^2."""
    from OCP.BRepGProp import BRepGProp
    from OCP.GProp import GProp_GProps

    if built.shape is None:
        raise GeometryError(f"part {built.part!r} has no solid")
    props = GProp_GProps()
    BRepGProp.VolumeProperties_s(built.shape.wrapped, props)
    vol = float(props.Mass())  # with unit density, GProp's "mass" is the volume
    if vol <= 0:
        raise GeometryError(f"part {built.part!r} has a non-positive volume ({vol}); is the solid inside out?")
    c = props.CentreOfMass()
    m = props.MatrixOfInertia()  # about the centre of mass, unit density
    inertia = [[float(m.Value(i, j)) * density for j in (1, 2, 3)] for i in (1, 2, 3)]
    return {"volume": vol, "mass": vol * density, "com": _vec(c), "inertia": inertia}
