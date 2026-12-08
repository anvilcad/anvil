"""Volume meshing with gmsh and the (part, face) <-> mesh-facet mapping.

Several parts are meshed together with gmsh's boolean fragment, so touching
parts share nodes on their common faces: a conformal mesh, i.e. perfect
contact for free. A part face that is partly in contact is split by the
fragment; each piece is attributed back to the part face it lies on through a
point of its own surface mesh (a face centroid can lie off an annulus).
"""

from __future__ import annotations

import os
import tempfile
import threading
from dataclasses import dataclass, field

import numpy as np
from build123d import Vector
from skfem import MeshTet

from .geometry import Built, export_brep

_GMSH_LOCK = threading.Lock()  # gmsh is a process-global singleton


@dataclass
class VolMesh:
    mesh: MeshTet
    parts: list[str]
    part_tets: dict[str, np.ndarray]  # part -> tet indices
    ext: dict[tuple[str, int], np.ndarray]  # (part, face) -> external facet ids
    inter: dict[tuple[tuple[str, int], tuple[str, int]], np.ndarray]  # sorted ((pA,fA),(pB,fB)) -> facet ids
    size: float
    tet_part: np.ndarray = field(default=None)
    contacts: list = field(default_factory=list)  # split interfaces (see split_interfaces)
    geometry_offset: tuple | None = None  # (max node distance to the B-rep in m, "part 'x' face i ref")
    note: str = ""  # how the mesh was made when it differs from the default (curvature sizing off)
    quality: dict | None = None  # worst element: see element_quality
    bands: list = field(default_factory=list)  # local refinement as meshed: see mesh_parts(bands=)


    def contact_facets(self) -> np.ndarray:
        if not self.contacts:
            return np.zeros(0, dtype=np.int64)
        return np.concatenate([np.concatenate([c.facets_a, c.facets_b]) for c in self.contacts])

    @property
    def face_facets(self) -> dict[int, np.ndarray]:
        """Single-part view: face index -> external facets."""
        if len(self.parts) != 1:
            raise RuntimeError("face_facets is the single-part view")
        return {f: v for (p, f), v in self.ext.items()}

    def facets(self, part: str, faces, include_interface: bool = False) -> np.ndarray:
        out = [self.ext.get((part, f), np.zeros(0, dtype=np.int64)) for f in faces]
        if include_interface:
            for (a, b), v in self.inter.items():
                if (a[0] == part and a[1] in faces) or (b[0] == part and b[1] in faces):
                    out.append(v)
            for c in self.contacts:
                (pa, fa), (pb, fb) = c.key
                if pa == part and set(fa) & set(faces):
                    out.append(c.facets_a)
                if pb == part and set(fb) & set(faces):
                    out.append(c.facets_b)
        return np.unique(np.concatenate(out)).astype(np.int64) if out else np.zeros(0, dtype=np.int64)

    def interface_facets(self, part_a: str, faces_a, part_b: str, faces_b) -> np.ndarray:
        out = []
        for (a, b), v in self.inter.items():
            if (a[0] == part_a and a[1] in faces_a and b[0] == part_b and b[1] in faces_b) or \
               (b[0] == part_a and b[1] in faces_a and a[0] == part_b and a[1] in faces_b):
                out.append(v)
        return np.unique(np.concatenate(out)).astype(np.int64) if out else np.zeros(0, dtype=np.int64)



QUALITY_WARN = 1e-3  # normalised tet quality (1 = regular); below it a result near that element is suspect


def element_quality(vm: "VolMesh") -> dict | None:
    """Worst element of the mesh and where it is. Quality = 6 sqrt(2) V / l_max^3 (1 for a regular tetrahedron,
    0 for a flat one). "near" is the boundary face closest to the worst element, by ref, so a report can say where:
    trial2's soles (2026-11-26) dropped from 1.7e-3 to 8.5e-5 at a boss's sliver faces. A sliver is often too thin
    to own a facet of its own, so the closest facets belong to its neighbours; the caller matches sliver refs by
    distance as well."""
    m = vm.mesh
    if m.t.shape[1] == 0:
        return None
    P, T = m.p.T, m.t.T
    e = np.stack([np.linalg.norm(P[T[:, a]] - P[T[:, c]], axis=1)
                  for a, c in ((0, 1), (0, 2), (0, 3), (1, 2), (1, 3), (2, 3))], 1)
    V = np.abs(np.einsum("ij,ij->i", np.cross(P[T[:, 1]] - P[T[:, 0]], P[T[:, 2]] - P[T[:, 0]]),
                         P[T[:, 3]] - P[T[:, 0]])) / 6
    q = 6 * np.sqrt(2) * V / np.maximum(e.max(1), 1e-300) ** 3
    w = int(np.argmin(q))
    c = P[T[w]].mean(0)
    near, best = None, np.inf
    for (part, fi), ids in vm.ext.items():
        if not len(ids):
            continue
        fc = P[m.facets[:, ids]].mean(axis=0)
        dd = float(np.min(np.linalg.norm(fc - c, axis=1)))
        if dd < best:
            best, near = dd, (part, int(fi))
    return {"worst": float(q[w]), "under_0.05": int((q < 0.05).sum()), "at": c.tolist(), "near": near,
            "part": vm.parts[int(vm.tet_part[w])] if vm.tet_part is not None and len(vm.parts) else None}


def mesh_part(built: Built, size: float | None = None, refine: float = 1.0, bands=None) -> VolMesh:
    return mesh_parts([built], size, refine, bands)


# exo-trial M23 (2026-11-25): with curvature sizing on, gmsh placed some surface nodes OUTSIDE the face they
# mesh (hip_plate's thin crescent e5.bottom: nodes on its plane but 1.37 mm beyond its boundary, OCC's face
# classifier says OUT), so "a meshed surface matches none of its faces"; meshes that did not trip that check
# could carry such an offset silently. Every mesh is now checked against the B-rep; on a mismatch it is
# redone without curvature sizing (verified clean on hip_plate), and failing that it is an error naming the face.
OFFSET_TOL_FRACTION = 1e-3  # of the mesh size: interior surface nodes lie on the CAD surface (gmsh: parametric)


def mesh_parts(builts: list[Built], size: float | None = None, refine: float = 1.0, bands=None) -> VolMesh:
    """bands (contract r89, solver.refine): [{"faces": [(part, face index), ...], "size": m, "within": m}, ...].
    Within `within` of a band's faces elements are about `size`, growing linearly to the mesh size at 2 x within;
    where bands overlap the smallest size wins. refine scales every size, bands included."""
    first_err = None
    for curvature in (16, 0):
        try:
            vm = _mesh_parts_once(builts, size, refine, curvature, bands)
        except RuntimeError as err:
            if "matches none of its faces" not in str(err) or curvature == 0:
                raise
            first_err = err
            continue
        bad = vm.geometry_offset
        if bad is None or bad[0] <= OFFSET_TOL_FRACTION * vm.size:
            if curvature == 0:
                why = str(first_err) if first_err else (
                    "with curvature sizing, mesh nodes lay up to "
                    f"{vm.retry_from[0] * 1e3:.3g} mm off {vm.retry_from[1]}" if getattr(vm, "retry_from", None) else "")
                vm.note = f"meshed without curvature sizing: {why}".strip()
            return vm
        if curvature == 0:
            raise RuntimeError(f"the mesh does not follow the part's geometry: nodes lie {bad[0] * 1e3:.3g} mm off "
                               f"{bad[1]} (tolerance {OFFSET_TOL_FRACTION * vm.size * 1e3:.3g} mm), even without "
                               "curvature sizing; a sliver face there is the usual cause: change the geometry or "
                               "mesh_size")
        retry_from = bad
        vm2 = None
        try:
            vm2 = _mesh_parts_once(builts, size, refine, 0, bands)
        except RuntimeError as err:
            raise RuntimeError(f"{err} (retried without curvature sizing after nodes lay {bad[0] * 1e3:.3g} mm off "
                               f"{bad[1]})") from err
        b2 = vm2.geometry_offset
        if b2 is not None and b2[0] > OFFSET_TOL_FRACTION * vm2.size:
            raise RuntimeError(f"the mesh does not follow the part's geometry: nodes lie {b2[0] * 1e3:.3g} mm off "
                               f"{b2[1]} even without curvature sizing; change the geometry there or mesh_size")
        vm2.note = (f"meshed without curvature sizing: with it, nodes lay {retry_from[0] * 1e3:.3g} mm off "
                    f"{retry_from[1]}")
        return vm2
    raise AssertionError("unreachable")


def _geometry_offset(builts: list[Built], surf) -> tuple[float, str] | None:
    """The largest distance from a sampled interior surface node to the nearest face of the part(s) the
    surface bounds, with that face named; None when there is nothing to sample."""
    worst = None
    for _tris, parts, inner in surf:
        for pi in parts:
            bt = builts[pi]
            for q in inner:
                v = Vector(*q)
                best = None
                for i, f in enumerate(bt.faces):
                    try:
                        d = f.distance_to(v)
                    except Exception:  # noqa: BLE001 - a face OCC cannot measure is not a candidate
                        continue
                    if best is None or d < best[0]:
                        best = (d, i)
                if best is None:
                    continue
                if worst is None or best[0] > worst[0]:
                    ref = bt.refs[best[1]] if best[1] < len(bt.refs) else f"face {best[1]}"
                    worst = (best[0], f"part {bt.part!r} face {best[1]} {ref}")
    return worst


def _mesh_parts_once(builts: list[Built], size: float | None, refine: float, curvature: int, bands=None) -> VolMesh:
    import gmsh
    from build123d import Compound

    for b in builts:
        if b.shape is None:
            raise RuntimeError(f"part {b.part!r} has no geometry")
    bb = Compound([b.shape for b in builts]).bounding_box()
    diag = (bb.max - bb.min).length
    h0 = size if size else diag / 15.0
    with _GMSH_LOCK, tempfile.TemporaryDirectory() as td:
        gmsh.initialize(interruptible=False)
        try:
            gmsh.option.setNumber("General.Terminal", 0)
            gmsh.option.setNumber("General.Verbosity", 1)
            gmsh.model.add("anvil")
            inputs = []
            for k, b in enumerate(builts):
                path = os.path.join(td, f"p{k}.brep")
                export_brep(b, path)
                dts = gmsh.model.occ.importShapes(path)
                vols = [dt for dt in dts if dt[0] == 3]
                if not vols:
                    raise RuntimeError(f"part {b.part!r} has no volume")
                inputs.append(vols)
            vol_part: dict[int, int] = {}
            if len(builts) > 1:
                flat = [dt for vs in inputs for dt in vs]
                _, mp = gmsh.model.occ.fragment(flat[:1], flat[1:])
                k = 0
                for pi, vs in enumerate(inputs):
                    for _ in vs:
                        for d, t in mp[k]:
                            if d != 3:
                                continue
                            if t in vol_part and vol_part[t] != pi:
                                raise RuntimeError(
                                    f"parts {builts[vol_part[t]].part!r} and {builts[pi].part!r} overlap; "
                                    f"a multi-part domain needs parts that touch, not intersect")
                            vol_part[t] = pi
                        k += 1
            else:
                for _, t in inputs[0]:
                    vol_part[t] = 0
            gmsh.model.occ.synchronize()
            # MeshSizeFactor scales every size, including the curvature-driven
            # ones; scaling only MeshSizeMax barely refines curved parts (a
            # "1.6x refine" of the torch nozzle went 24k -> 28k tets)
            gmsh.option.setNumber("Mesh.MeshSizeMax", h0)
            gmsh.option.setNumber("Mesh.MeshSizeMin", min([h0 / 20] + [b_["size"] / 4 for b_ in bands or []]))
            band_rep = _band_fields(builts, vol_part, bands, h0) if bands else []
            gmsh.option.setNumber("Mesh.MeshSizeFactor", 1.0 / refine)
            gmsh.option.setNumber("Mesh.MeshSizeFromCurvature", curvature)
            gmsh.option.setNumber("Mesh.Optimize", 1)
            try:
                gmsh.model.mesh.generate(3)
            except Exception as err:
                msg = str(err)
                if not msg.strip() or "alloc" in msg.lower() or "memory" in msg.lower():
                    # under the solve's RLIMIT_AS cap gmsh fails with an empty message or bad_alloc
                    raise MemoryError(f"gmsh ran out of memory meshing at size {h0 / refine * 1000:.3g} mm") from err
                raise
            ntags, coords, _ = gmsh.model.mesh.getNodes()
            coords = coords.reshape(-1, 3)
            idx = np.full(int(ntags.max()) + 1, -1, dtype=np.int64)
            idx[ntags.astype(np.int64)] = np.arange(len(ntags))
            tets, tet_part = [], []
            for _, vt in gmsh.model.getEntities(3):
                et, _, en = gmsh.model.mesh.getElements(3, vt)
                for t_, nodes in zip(et, en):
                    if t_ == 4:
                        tt = idx[nodes.astype(np.int64)].reshape(-1, 4)
                        tets.append(tt)
                        tet_part.append(np.full(len(tt), vol_part[vt]))
            if not tets:
                raise RuntimeError("gmsh produced no tetrahedra")
            tets = np.vstack(tets)
            tet_part = np.concatenate(tet_part)
            surf: list[tuple[np.ndarray, list[int]]] = []
            for _, st in gmsh.model.getEntities(2):
                et, _, en = gmsh.model.mesh.getElements(2, st)
                tris = [idx[n.astype(np.int64)].reshape(-1, 3) for t_, n in zip(et, en) if t_ == 2]
                if not tris:
                    continue
                up, _ = gmsh.model.getAdjacencies(2, st)
                # a sample of the surface's interior nodes, for the post-mesh geometry check (exo-trial M23:
                # some were 1.37 mm off the part's faces, so the mesher's surface is not always the B-rep)
                _nt, inner, _ = gmsh.model.mesh.getNodes(2, st, includeBoundary=False)
                inner = np.asarray(inner, dtype=float).reshape(-1, 3)
                if len(inner) > 5:
                    inner = inner[np.linspace(0, len(inner) - 1, 5).astype(int)]
                surf.append((np.vstack(tris), sorted({vol_part[int(v)] for v in up if int(v) in vol_part}), inner))
        finally:
            gmsh.finalize()
    used = np.unique(tets)
    remap = np.full(len(coords), -1, dtype=np.int64)
    remap[used] = np.arange(len(used))
    p = coords[used].T.copy()
    m = MeshTet(p, remap[tets].T.copy())
    fac = np.sort(m.facets, axis=0)
    key = {tuple(c): i for i, c in enumerate(fac.T)}
    ext: dict = {}
    inter: dict = {}
    offset = _geometry_offset(builts, surf)
    if offset is not None and offset[0] > OFFSET_TOL_FRACTION * (h0 / refine) and curvature:
        # off the B-rep: the caller retries without curvature sizing; face matching would only fail here
        vm_off = VolMesh(MeshTet(), [], {}, {}, {}, h0 / refine)
        vm_off.geometry_offset = offset
        return vm_off
    for tris, parts, inner in surf:
        tr = np.sort(remap[tris], axis=1)
        ids = np.array([key.get(tuple(r), -1) for r in tr], dtype=np.int64)
        if (ids < 0).any():
            raise RuntimeError(f"{int((ids < 0).sum())} surface triangles not found among mesh facets")
        a, b_, c = (p[:, remap[tris[:, k]]] for k in range(3))
        ar = np.linalg.norm(np.cross((b_ - a).T, (c - a).T), axis=1)
        j = int(np.argmax(ar))
        pt = Vector(*((a[:, j] + b_[:, j] + c[:, j]) / 3))
        owners = []
        for pi in parts:
            fi = _face_of_surface(builts[pi], inner, pt, h0)
            if fi is None:
                raise RuntimeError(_unmatched(builts[pi], tris, a, b_, c, ar, pt))
            owners.append((builts[pi].part, fi))
        if len(owners) == 1:
            k = owners[0]
            ext[k] = np.concatenate([ext.get(k, np.zeros(0, dtype=np.int64)), ids])
        elif len(owners) == 2:
            k = tuple(sorted(owners))
            inter[k] = np.concatenate([inter.get(k, np.zeros(0, dtype=np.int64)), ids])
        else:
            raise RuntimeError("a surface bounds more than two parts")
    names = [b.part for b in builts]
    part_tets = {n: np.nonzero(tet_part == k)[0] for k, n in enumerate(names)}
    vm_ = VolMesh(m, names, part_tets, ext, inter, h0 / refine, tet_part)
    vm_.geometry_offset = offset
    if bands:
        vm_.bands = _band_elements(vm_, bands, band_rep)
    vm_.quality = element_quality(vm_)
    return vm_


def _surface_owner_faces(builts: list[Built], vol_part: dict, h0: float) -> dict[int, list[tuple[str, int]]]:
    """gmsh surface tag -> [(part, face index)] BEFORE meshing, so size fields can be put on a part's faces. Points
    are sampled on a 7 x 7 parametric grid and kept where gmsh says they are inside the (trimmed) surface; the
    majority face of those wins, the centre of mass when none is inside. A face split by a multi-part fragment is
    several gmsh surfaces, each found here."""
    import gmsh

    out: dict[int, list[tuple[str, int]]] = {}
    for _, st in gmsh.model.getEntities(2):
        up, _ = gmsh.model.getAdjacencies(2, st)
        parts = sorted({vol_part[int(v)] for v in up if int(v) in vol_part})
        pts = []
        try:
            lo, hi = gmsh.model.getParametrizationBounds(2, st)
            g = np.linspace(0.05, 0.95, 7)
            uv = np.array([[lo[0] + a * (hi[0] - lo[0]), lo[1] + b * (hi[1] - lo[1])] for a in g for b in g])
            ins = gmsh.model.isInside(2, st, uv.ravel().tolist(), parametric=True)
            ok = np.asarray(ins if isinstance(ins, (list, tuple, np.ndarray)) else [ins] * len(uv)).astype(bool)
            if ok.shape[0] == len(uv) and ok.any():
                xyz = np.asarray(gmsh.model.getValue(2, st, uv[ok].ravel().tolist())).reshape(-1, 3)
                pts = [Vector(*q) for q in xyz]
        except Exception:  # noqa: BLE001 - no parametrisation: fall back to the centre of mass below
            pts = []
        own = []
        for pi in parts:
            votes: dict[int, int] = {}
            for q in pts:
                fi = _face_containing(builts[pi], q, h0, tol=max(1e-7, OFFSET_TOL_FRACTION * h0))
                if fi is not None:
                    votes[fi] = votes.get(fi, 0) + 1
            if votes:
                own.append((builts[pi].part, max(votes, key=votes.get)))
                continue
            c = gmsh.model.occ.getCenterOfMass(2, st)
            fi = _face_containing(builts[pi], Vector(*c), h0)
            if fi is not None:
                own.append((builts[pi].part, fi))
        out[int(st)] = own
    return out


def _band_fields(builts: list[Built], vol_part: dict, bands: list, h0: float) -> list[dict]:
    """gmsh Distance -> Threshold per band on its faces' surfaces, Min of them as the background field (contract r89).
    Returns per band {"surfaces": n, "unmatched": [(part, face)...]}. The Distance field samples each surface on a
    grid fine enough for the band's size (capped), so the distance is not a coarse polygon of the face."""
    import gmsh

    owners = _surface_owner_faces(builts, vol_part, h0)
    F = gmsh.model.mesh.field
    ths, rep = [], []
    for b_ in bands:
        want = {(p_, int(f_)) for p_, f_ in b_["faces"]}
        tags = sorted(t for t, own in owners.items() if want & set(own))
        found = {k for own in owners.values() for k in own}
        rep.append({"surfaces": len(tags), "unmatched": sorted(want - found)})
        if not tags:
            continue
        ext = 0.0
        for t in tags:
            x0, y0, z0, x1, y1, z1 = gmsh.model.getBoundingBox(2, t)
            ext = max(ext, x1 - x0, y1 - y0, z1 - z0)
        d = F.add("Distance")
        F.setNumbers(d, "SurfacesList", tags)
        F.setNumber(d, "Sampling", int(min(400, max(20, 2 * ext / b_["size"]))))
        t_ = F.add("Threshold")
        F.setNumber(t_, "InField", d)
        F.setNumber(t_, "SizeMin", b_["size"])
        F.setNumber(t_, "SizeMax", h0)
        F.setNumber(t_, "DistMin", b_["within"])
        F.setNumber(t_, "DistMax", 2 * b_["within"])
        ths.append(t_)
    if ths:
        mn = F.add("Min")
        F.setNumbers(mn, "FieldsList", ths)
        F.setAsBackgroundMesh(mn)
    return rep


def _band_elements(vm: VolMesh, bands: list, band_rep: list) -> list[dict]:
    """Per band, as meshed: elements whose centroid lies within `within` of the band's faces (measured to points
    sampled on their mesh facets: vertices, edge midpoints and centroids, so about a quarter facet off at most),
    and the mean edge length of those elements."""
    from scipy.spatial import cKDTree

    m = vm.mesh
    cen = m.p[:, m.t].mean(axis=1).T
    out = []
    for b_, r_ in zip(bands, band_rep):
        keys = {(p_, int(f_)) for p_, f_ in b_["faces"]}
        fids = [v for k, v in vm.ext.items() if k in keys]
        fids += [v for k, v in vm.inter.items() if keys & set(k)]
        row = {"surfaces": r_["surfaces"], "elements": 0, "mean_edge_m": None}
        if r_["unmatched"]:
            row["unmatched_faces"] = [f"{p_} face {f_}" for p_, f_ in r_["unmatched"]]
        if fids:
            fac = m.facets[:, np.unique(np.concatenate(fids))]
            a, b, c = (m.p[:, fac[k]].T for k in range(3))
            pts = np.vstack([a, b, c, (a + b) / 2, (b + c) / 2, (c + a) / 2, (a + b + c) / 3])
            dist, _ = cKDTree(pts).query(cen, distance_upper_bound=b_["within"] * 1.0001)
            inb = np.isfinite(dist)
            row["elements"] = int(inb.sum())
            if inb.any():
                T = m.t[:, inb]
                e = [np.linalg.norm(m.p[:, T[i]] - m.p[:, T[j]], axis=0) for i in range(4) for j in range(i + 1, 4)]
                row["mean_edge_m"] = float(np.mean(e))
        out.append(row)
    return out


def _face_of_surface(built: Built, inner: np.ndarray, centroid: Vector, h: float) -> int | None:
    """The face a meshed surface lies on: a majority vote of its sampled interior nodes, which the geometry
    check has just shown to lie on the B-rep (so the vote cannot hide a mismatch); the largest triangle's
    centroid only for a surface with no interior node. A centroid alone fails on a coarse curved face: the
    chord sag put it 3.57 mm inside hip_plate's c6 cylinder once curvature sizing was off (M23)."""
    votes: dict[int, int] = {}
    for q in inner:
        fi = _face_containing(built, Vector(*q), h, tol=max(1e-7, OFFSET_TOL_FRACTION * h))
        if fi is not None:
            votes[fi] = votes.get(fi, 0) + 1
    if votes:
        return max(votes, key=votes.get)
    return _face_containing(built, centroid, h)


def _unmatched(built: Built, tris, a, b_, c, ar, centroid: Vector) -> str:
    """Name the surface that matched no face, so the message says where to look (exo-trial M23)."""
    area = float(ar.sum()) / 2
    cen = ((a + b_ + c) / 3 * ar).sum(axis=1) / max(float(ar.sum()), 1e-300)
    pt = Vector(*cen)
    near = []
    for i, f in enumerate(built.faces):
        try:
            near.append((f.distance_to(pt), i, str(f.geom_type).split(".")[-1].lower()))
        except NameError:
            raise  # a bug, never a fallback (silent-except audit, F14)
        except Exception:  # noqa: BLE001 - a face OCC cannot measure is simply not a candidate
            continue
    near.sort()
    refs = built.refs if len(built.refs) == len(built.faces) else [""] * len(built.faces)
    close = "; ".join(f"face {i}{' ' + refs[i] if refs[i] else ''} ({gt}) {d * 1e3:.3g} mm away"
                      for d, i, gt in near[:2])
    return (f"a meshed surface of part {built.part!r} matches none of its faces: area {area * 1e6:.4g} mm2, "
            f"centroid ({', '.join(f'{v * 1e3:.4g}' for v in cen)}) mm, {len(tris)} triangles; nearest: {close}")


def _face_boxes(built: Built) -> np.ndarray:
    """(n, 6) bounding boxes of the built part's faces (OCC boxes enclose the face), cached on the Built."""
    bx = getattr(built, "_face_bbox", None)
    if bx is None or len(bx) != len(built.faces):
        rows = []
        for f in built.faces:
            try:
                bb = f.bounding_box()
                rows.append([bb.min.X, bb.min.Y, bb.min.Z, bb.max.X, bb.max.Y, bb.max.Z])
            except Exception:  # noqa: BLE001 - no box: never excluded by the prefilter
                rows.append([-np.inf, -np.inf, -np.inf, np.inf, np.inf, np.inf])
        bx = np.asarray(rows, float).reshape(-1, 6)
        try:
            built._face_bbox = bx
        except Exception:  # noqa: BLE001 - a Built that takes no attributes: recompute next time
            pass
    return bx


def _face_containing(built: Built, pt: Vector, h: float, tol: float | None = None) -> int | None:
    """The face within lim of pt (the nearest such), or None. Only faces whose bounding box, grown by lim, holds pt
    are measured: any face within lim of pt is among them, so the answer is the same as measuring every face. r89
    measured the cost of not doing this: matching trial2's o2_cuff (358 faces) to gmsh surfaces for a refine band
    took 1,130 s of distance calls, against 1.5 s for gmsh's meshing."""
    # a triangle centroid on a curved face sits off the true surface by the chord sag
    lim = tol if tol is not None else max(1e-6, 0.05 * h)
    bx = _face_boxes(built)
    q = np.array([pt.X, pt.Y, pt.Z])
    cand = np.flatnonzero(np.all(bx[:, :3] - lim <= q, axis=1) & np.all(q <= bx[:, 3:] + lim, axis=1))
    best, bd = None, None
    for i in cand:
        try:
            d = built.faces[int(i)].distance_to(pt)
        except Exception:
            continue
        if bd is None or d < bd:
            best, bd = int(i), d
    return best if bd is not None and bd < lim else None


@dataclass
class Contact:
    """One split interface: facet ids on each side, index-aligned (facet k of
    side A coincides with facet k of side B, same vertex order)."""
    part_a: str
    part_b: str
    facets_a: np.ndarray
    facets_b: np.ndarray
    key: tuple


def split_interfaces(vm: VolMesh, pairs: list[tuple[tuple[str, list[int]], tuple[str, list[int]]]]):
    """Duplicate the nodes of the given interfaces on side B so the two sides
    are only coupled through an interface term (contact conductance). New node
    ids follow the old ones in the same order, so each facet keeps its sorted
    vertex order and the quadrature points of paired facets coincide."""
    m = vm.mesh
    fac = m.facets
    # which facets (by node triple) belong to each split interface, A-side triples
    trip_sets = []
    split_nodes = set()
    for (pa, fa), (pb, fb) in pairs:
        ids = vm.interface_facets(pa, fa, pb, fb)
        if len(ids) == 0:
            raise RuntimeError(f"parts {pa!r} and {pb!r} do not touch on the given faces")
        trip = fac[:, ids].T.copy()
        trip_sets.append(((pa, pb), trip))
        split_nodes |= set(trip.ravel().tolist())
    nodes = np.array(sorted(split_nodes), dtype=np.int64)
    new_of = {int(n): m.nvertices + k for k, n in enumerate(nodes)}
    t = m.t.copy()
    p = np.hstack([m.p, m.p[:, nodes]])
    sides_b = {pb for (_, pb), _ in trip_sets}
    for pb in sides_b:
        tt = vm.part_tets[pb]
        sub = t[:, tt]
        for n, nn in new_of.items():
            sub[sub == n] = nn
        t[:, tt] = sub
    m2 = MeshTet(p, t)
    key = {tuple(c): i for i, c in enumerate(np.sort(m2.facets, axis=0).T)}

    def lookup(triples):
        ids = np.array([key.get(tuple(sorted(r)), -1) for r in triples], dtype=np.int64)
        if (ids < 0).any():
            raise RuntimeError("interface split lost facets")
        return ids

    def remap_part(pt, triples):
        if pt not in sides_b:
            return triples
        return np.vectorize(lambda n: new_of.get(int(n), int(n)))(triples)

    ext = {k_: lookup(remap_part(k_[0], fac[:, v].T)) for k_, v in vm.ext.items()}
    inter = {}
    contacts = []
    split_keys = set()
    for ((pa, pb), trip), ((_, fa), (_, fb)) in zip(trip_sets, pairs):
        ia = lookup(trip)
        ib = lookup(remap_part(pb, trip))
        contacts.append(Contact(pa, pb, ia, ib, ((pa, tuple(fa)), (pb, tuple(fb)))))
    for k_, v in vm.inter.items():
        trip = fac[:, v].T
        # an interface that was split is no longer shared; keep the others
        tset = {tuple(r) for _, tr in trip_sets for r in tr}
        keep = np.array([tuple(r) not in tset for r in trip])
        if keep.any():
            inter[k_] = lookup(trip[keep])
    return VolMesh(m2, vm.parts, vm.part_tets, ext, inter, vm.size, vm.tet_part, contacts)
