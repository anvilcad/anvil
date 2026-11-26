"""From a topology-optimisation density field to geometry (contract section 39, stage 2).

1. Threshold: elements with density >= 0.5 form the design.
2. Surface: the faces of that element set that are not shared between two of
   its elements; closed by construction, oriented outward.
3. Smoothing: Taubin lambda/mu passes (no net shrinkage). Vertices on the
   design domain's own boundary stay fixed, so load and support faces keep
   their exact positions (the verification solve maps BCs by coincidence).
4. STL out; geometry op `mesh_solid` reads it back as an OCC solid.
"""

from __future__ import annotations

import numpy as np

# local face (vertex indices) of a tet, and the opposite vertex (for orientation)
_FACES = ((1, 2, 3, 0), (0, 3, 2, 1), (0, 1, 3, 2), (0, 2, 1, 3))


def boundary_faces(t: np.ndarray, p: np.ndarray) -> np.ndarray:
    """(m, 3) outward-oriented boundary triangles of the tet set t (4, n) on points p (3, N)."""
    tris, opp = [], []
    for a, b, c, o in _FACES:
        tris.append(np.stack([t[a], t[b], t[c]], axis=1))
        opp.append(t[o])
    tri = np.concatenate(tris)
    op = np.concatenate(opp)
    key = np.sort(tri, axis=1)
    _, inv, cnt = np.unique(key, axis=0, return_inverse=True, return_counts=True)
    once = cnt[inv] == 1
    tri, op = tri[once], op[once]
    # orient outward: the opposite vertex must lie behind the face
    P = p.T
    n = np.cross(P[tri[:, 1]] - P[tri[:, 0]], P[tri[:, 2]] - P[tri[:, 0]])
    flip = np.einsum("ij,ij->i", n, P[op] - P[tri[:, 0]]) > 0
    tri[flip] = tri[flip][:, [0, 2, 1]]
    return tri


def _pinched_vertices(tri: np.ndarray) -> np.ndarray:
    """Vertices whose surrounding boundary triangles form more than one edge-connected fan (the surface
    touches itself at a point: gmsh then reports a segment/facet intersection)."""
    from collections import defaultdict

    by_v = defaultdict(list)
    for k, (a, b, c) in enumerate(tri):
        by_v[a].append(k)
        by_v[b].append(k)
        by_v[c].append(k)
    out = []
    for v, ks in by_v.items():
        if len(ks) < 2:
            continue
        # union-find over the fan: two triangles connect if they share an edge through v
        parent = {k: k for k in ks}

        def find(x):
            while parent[x] != x:
                parent[x] = parent[parent[x]]
                x = parent[x]
            return x
        other = {}
        for k in ks:
            for w in tri[k]:
                if w != v:
                    if w in other:
                        parent[find(k)] = find(other[w])
                    else:
                        other[w] = k
        if len({find(k) for k in ks}) > 1:
            out.append(v)
    return np.asarray(out, dtype=np.int64)


def threshold_surface(mesh, tets: np.ndarray, density: np.ndarray, thr: float = 0.5,
                      smooth: int = 10, lam: float = 0.5, mu: float = -0.53):
    """(points (k, 3), triangles (m, 3), kept-element ids) of the thresholded design, smoothed."""
    keep = tets[density >= thr]
    if len(keep) == 0:
        raise ValueError("no element reached the threshold density")
    # manifold repair: elements touching only along an edge leave edges shared by 4 boundary triangles,
    # which do not sew into a valid shell; add the design elements around such edges (a few rounds)
    added = 0
    dens = {int(k_): float(d_) for k_, d_ in zip(tets, density)}
    T4 = mesh.t[:, tets].T
    # first the narrow rule: per pinch, add only the densest element that contains it (the optimiser's own
    # choice of bridge), repeated; adding every element around a pinch put 2728 of 11059 elements back on
    # the reviewer's bracket. The wide rule below remains the fallback, so the surface always closes.
    for _ in range(60):
        tri = boundary_faces(mesh.t[:, keep], mesh.p)
        e = np.sort(np.concatenate([tri[:, [0, 1]], tri[:, [1, 2]], tri[:, [2, 0]]]), axis=1)
        ue, cnt = np.unique(e, axis=0, return_counts=True)
        bad = [tuple(x) for x in ue[cnt > 2]]
        bvs = [int(v) for v in _pinched_vertices(tri)]
        if not bad and not bvs:
            break
        kset = set(int(x) for x in keep)
        picks = set()
        items = [("e", b_) for b_ in bad] + [("v", v_) for v_ in bvs]
        for kind, it in items:
            best, bd = None, -1.0
            for k_, tt in zip(tets, T4):
                k_ = int(k_)
                if k_ in kset:
                    continue
                s4 = set(int(v) for v in tt)
                hit = (it[0] in s4 and it[1] in s4) if kind == "e" else (it in s4)
                if hit and dens[k_] > bd:
                    best, bd = k_, dens[k_]
            if best is not None:
                picks.add(best)
        if not picks:
            break
        keep = np.union1d(keep, np.array(sorted(picks), dtype=np.int64))
        added += len(picks)
    narrow = added
    for _ in range(10):
        tri = boundary_faces(mesh.t[:, keep], mesh.p)
        e = np.sort(np.concatenate([tri[:, [0, 1]], tri[:, [1, 2]], tri[:, [2, 0]]]), axis=1)
        ue, cnt = np.unique(e, axis=0, return_counts=True)
        bad = ue[cnt > 2]
        badv = _pinched_vertices(tri)  # elements touching at a single vertex: the surface pinches there
        if len(bad) == 0 and len(badv) == 0:
            break
        badset = set(map(tuple, bad))
        bvs = set(int(v) for v in badv)
        cand = []
        for k_, tt in zip(tets, T4):
            s4 = set(int(v) for v in tt)
            if any(a in s4 and b in s4 for a, b in badset) or (s4 & bvs):
                cand.append(int(k_))
        new = np.setdiff1d(np.array(cand, dtype=np.int64), keep)
        if len(new) == 0:
            break
        keep = np.union1d(keep, new)
        added += len(new)
    threshold_surface.repaired = added
    threshold_surface.repaired_narrow = narrow
    t = mesh.t[:, keep]
    tri = boundary_faces(t, mesh.p)
    # fixed vertices: those on the design domain's boundary (faces of ALL design elements)
    dom = boundary_faces(mesh.t[:, tets], mesh.p)
    fixed_g = np.unique(dom)
    used = np.unique(tri)
    remap = -np.ones(mesh.p.shape[1], dtype=np.int64)
    remap[used] = np.arange(len(used))
    P = mesh.p[:, used].T.copy()
    F = remap[tri]
    fixed = np.isin(used, fixed_g)
    # vertex adjacency from triangle edges
    e = np.concatenate([F[:, [0, 1]], F[:, [1, 2]], F[:, [2, 0]]])
    e = np.unique(np.sort(e, axis=1), axis=0)
    from scipy.sparse import coo_matrix

    nv = len(P)
    A = coo_matrix((np.ones(2 * len(e)), (np.r_[e[:, 0], e[:, 1]], np.r_[e[:, 1], e[:, 0]])), shape=(nv, nv)).tocsr()
    deg = np.asarray(A.sum(axis=1)).ravel()
    deg[deg == 0] = 1
    for _ in range(smooth):
        for f in (lam, mu):
            L = (A @ P) / deg[:, None] - P
            P[~fixed] += f * L[~fixed]
    return P, F, keep


def volume_of(P: np.ndarray, F: np.ndarray) -> float:
    """Enclosed volume of a closed, outward-oriented triangle surface (divergence theorem)."""
    a, b, c = P[F[:, 0]], P[F[:, 1]], P[F[:, 2]]
    return float(np.einsum("ij,ij->i", a, np.cross(b, c)).sum() / 6.0)


def is_closed(F: np.ndarray) -> bool:
    """Every edge shared by exactly two triangles (watertight, possibly non-manifold-free check)."""
    e = np.concatenate([F[:, [0, 1]], F[:, [1, 2]], F[:, [2, 0]]])
    _, cnt = np.unique(np.sort(e, axis=1), axis=0, return_counts=True)
    return bool(np.all(cnt == 2))


def _point_tri_dist(X: np.ndarray, A: np.ndarray, B: np.ndarray, C: np.ndarray) -> np.ndarray:
    """Exact distance from each point X (n, 3) to the nearest of the triangles (A, B, C) (m, 3);
    chunked so memory stays at ~chunk * m doubles (Ericson, Real-Time Collision Detection 5.1.5)."""
    out = np.empty(len(X))
    ab, ac = B - A, C - A
    chunk = max(1, int(2e6 // max(len(A), 1)))
    for s0 in range(0, len(X), chunk):
        x = X[s0:s0 + chunk, None, :]
        ap = x - A
        d1, d2 = (ab * ap).sum(-1), (ac * ap).sum(-1)
        bp = x - B
        d3, d4 = (ab * bp).sum(-1), (ac * bp).sum(-1)
        cp = x - C
        d5, d6 = (ab * cp).sum(-1), (ac * cp).sum(-1)
        va, vb, vc = d3 * d6 - d5 * d4, d5 * d2 - d1 * d6, d1 * d4 - d3 * d2
        den = va + vb + vc
        den = np.where(np.abs(den) > 0, den, 1e-300)
        v, w = vb / den, vc / den
        Q = A + v[..., None] * ab + w[..., None] * ac  # interior projection
        # region tests, in Ericson's order (the last assignment wins, so assign from general to specific)
        def seg(P0, P1):
            d = P1 - P0
            t = np.clip(((x - P0) * d).sum(-1) / np.maximum((d * d).sum(-1), 1e-300), 0, 1)
            return P0 + t[..., None] * d
        m_bc = (va <= 0) & (d4 - d3 >= 0) & (d5 - d6 >= 0)
        m_ac = (vb <= 0) & (d2 >= 0) & (d6 <= 0)
        m_ab = (vc <= 0) & (d1 >= 0) & (d3 <= 0)
        Q = np.where(m_bc[..., None], seg(B, C), Q)
        Q = np.where(m_ac[..., None], seg(A, C), Q)
        Q = np.where(m_ab[..., None], seg(A, B), Q)
        Q = np.where(((d1 <= 0) & (d2 <= 0))[..., None], A, Q)
        Q = np.where(((d3 >= 0) & (d4 <= d3))[..., None], B, Q)
        Q = np.where(((d6 >= 0) & (d5 <= d6))[..., None], C, Q)
        out[s0:s0 + chunk] = np.sqrt(((x - Q) ** 2).sum(-1)).min(axis=1)
    return out


def deviation(P0, F0, P1, F1) -> float:
    """Symmetric max vertex-to-surface distance between two triangle surfaces (a Hausdorff bound on
    vertices; mid-face deviations of flat triangles are not larger for a closed decimation)."""
    d01 = _point_tri_dist(P0, P1[F1[:, 0]], P1[F1[:, 1]], P1[F1[:, 2]]).max()
    d10 = _point_tri_dist(P1, P0[F0[:, 0]], P0[F0[:, 1]], P0[F0[:, 2]]).max()
    return float(max(d01, d10))


def coverage(P: np.ndarray, F: np.ndarray, protect, tol: float = 1e-6) -> float:
    """Area of the triangles whose three vertices all lie within tol (m) of the protected faces (A, B, C: rows of
    their triangles): what verification's region remap (coincidence within 1e-6 m) will find of those faces."""
    from scipy.spatial import cKDTree

    A, B, C = protect
    if len(A) == 0 or len(F) == 0:
        return 0.0
    fc = (A + B + C) / 3.0
    rad = float(max(np.linalg.norm(A - fc, axis=1).max(), np.linalg.norm(B - fc, axis=1).max(),
                    np.linalg.norm(C - fc, axis=1).max()))
    near = np.zeros(len(P), dtype=bool)
    for i, cand in enumerate(cKDTree(fc).query_ball_point(P, tol + rad)):
        if cand:
            near[i] = _point_triangles_distance(P[i], A[cand], B[cand], C[cand]).min() <= tol
    on = near[F].all(axis=1)
    if not on.any():
        return 0.0
    t = P[F[on]]
    return float(0.5 * np.linalg.norm(np.cross(t[:, 1] - t[:, 0], t[:, 2] - t[:, 0]), axis=1).sum())


def decimate(P: np.ndarray, F: np.ndarray, max_error: float,
             reductions=(0.95, 0.9, 0.8, 0.7, 0.5, 0.3), protect=None):
    """Quadric decimation (fast-simplification), the strongest reduction whose result is still closed and
    within max_error (metres) of the input. Returns (P, F, report). Falls back to the input unchanged when
    the library is absent or no reduction meets the bound: decimation is a nicety, never a requirement.
    protect (A, B, C rows of the keep and load/support faces' triangles): a reduction may not cut the area
    verification's remap finds on them by more than 1 % (r89 v2: trial2's pad on a 0.5 mm boss, under an error
    bound of 1.25 mm, mapped at area ratio 0.64 and 0.38 after decimation flattened the boss)."""
    rep = {"triangles_in": int(len(F)), "max_error_bound_m": float(max_error)}
    cov0 = coverage(P, F, protect) if protect is not None else None
    if cov0 is not None:
        rep["protected_coverage_m2"] = {"undecimated": cov0}
    try:
        import fast_simplification as fs
    except ImportError:
        return P, F, {**rep, "triangles_out": int(len(F)), "error_m": 0.0,
                      "note": "fast-simplification not installed; not decimated"}
    scale = float(np.abs(P).max()) or 1.0  # the library works better on O(1) coordinates
    for r in reductions:
        try:
            Pd, Fd = fs.simplify((P / scale).astype(np.float64), F.astype(np.int32), target_reduction=r, agg=7.0)
        except NameError:
            raise  # a bug, never a fallback (silent-except audit, F14)
        except Exception:
            continue
        Pd = Pd * scale
        Fd = np.asarray(Fd, dtype=np.int64)
        if len(Fd) == 0 or not is_closed(Fd) or len(_pinched_vertices(Fd)):
            continue
        err = deviation(P, F, Pd, Fd)
        if err <= max_error and abs(volume_of(Pd, Fd) - volume_of(P, F)) <= 0.05 * abs(volume_of(P, F)):
            if cov0:
                cov = coverage(Pd, Fd, protect)
                if cov < 0.99 * cov0:
                    rep.setdefault("rejected", []).append({"reduction": r, "protected_coverage_m2": cov})
                    continue
                rep["protected_coverage_m2"]["decimated"] = cov
            return Pd, Fd, {**rep, "triangles_out": int(len(Fd)), "reduction": r, "error_m": err}
    return P, F, {**rep, "triangles_out": int(len(F)), "error_m": 0.0,
                  "note": "no reduction met the error bound" + (" and kept the protected faces" if cov0 else "")
                          + "; not decimated"}


def components(F: np.ndarray) -> int:
    """Edge-connected pieces of a triangle surface (a design in several pieces has floating parts or
    internal voids; either way the count is worth reporting)."""
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import connected_components

    nv = int(F.max()) + 1
    e = np.concatenate([F[:, [0, 1]], F[:, [1, 2]], F[:, [2, 0]]])
    A = coo_matrix((np.ones(len(e)), (e[:, 0], e[:, 1])), shape=(nv, nv))
    used = np.unique(F)
    n, lab = connected_components(A, directed=False)
    return int(len(np.unique(lab[used])))


def write_stl(path, P: np.ndarray, F: np.ndarray, scale: float = 1e3, header: str = "anvil topology"):
    """Binary STL in mm (engine geometry is in metres)."""
    import struct

    tri = P[F] * scale
    n = np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0])
    ln = np.linalg.norm(n, axis=1)
    n = n / np.where(ln > 0, ln, 1.0)[:, None]
    rec = np.zeros(len(tri), dtype=[("n", "<f4", 3), ("v", "<f4", (3, 3)), ("a", "<u2")])
    rec["n"], rec["v"] = n, tri
    with open(path, "wb") as f:
        f.write(header.encode()[:80].ljust(80, b" ") + struct.pack("<I", len(tri)) + rec.tobytes())


def read_stl(path) -> tuple[np.ndarray, np.ndarray]:
    """Binary STL (mm) -> (points in metres (k, 3), triangles (m, 3)), vertices merged."""
    data = open(path, "rb").read()
    import struct

    n = struct.unpack("<I", data[80:84])[0]
    rec = np.frombuffer(data[84:84 + 50 * n], dtype=[("n", "<f4", 3), ("v", "<f4", (3, 3)), ("a", "<u2")])
    V = rec["v"].reshape(-1, 3).astype(float) * 1e-3
    key = np.round(V / 1e-9).astype(np.int64)
    uniq, inv = np.unique(key, axis=0, return_inverse=True)
    P = np.zeros((len(uniq), 3))
    P[inv] = V
    return P, inv.reshape(-1, 3)


def solid_from_triangles(P: np.ndarray, F: np.ndarray):
    """Sewn triangles -> an OCC solid (build123d Solid)."""
    from build123d import Solid
    from OCP.BRepBuilderAPI import (BRepBuilderAPI_MakePolygon, BRepBuilderAPI_MakeFace,
                                    BRepBuilderAPI_MakeSolid, BRepBuilderAPI_Sewing)
    from OCP.gp import gp_Pnt
    from OCP.ShapeFix import ShapeFix_Solid
    from OCP.TopAbs import TopAbs_SHELL, TopAbs_SOLID
    from OCP.TopExp import TopExp_Explorer
    from OCP.TopoDS import TopoDS

    sew = BRepBuilderAPI_Sewing(1e-9)
    for a, b, c in F:
        poly = BRepBuilderAPI_MakePolygon(gp_Pnt(*P[a]), gp_Pnt(*P[b]), gp_Pnt(*P[c]), True)
        sew.Add(BRepBuilderAPI_MakeFace(poly.Wire()).Face())
    sew.Perform()
    sh = sew.SewedShape()
    exp = TopExp_Explorer(sh, TopAbs_SHELL)
    shells = []
    while exp.More():
        shells.append(TopoDS.Shell(exp.Current()))  # this OCP build has no Shell_s
        exp.Next()
    if not shells:
        raise ValueError("sewing produced no shell")
    mk = BRepBuilderAPI_MakeSolid()
    for s in shells:
        mk.Add(s)
    fix = ShapeFix_Solid(mk.Solid())
    fix.Perform()
    sol = fix.Solid()
    # coplanar triangles -> one planar face each (support and load faces come back as real faces)
    try:
        from OCP.ShapeUpgrade import ShapeUpgrade_UnifySameDomain

        u = ShapeUpgrade_UnifySameDomain(sol, True, True, False)
        u.SetLinearTolerance(1e-7)
        u.SetAngularTolerance(1e-4)
        u.Build()
        sh = u.Shape()
        exp = TopExp_Explorer(sh, TopAbs_SOLID)
        if exp.More():
            sol = TopoDS.Solid(exp.Current())
    except NameError:
        raise  # a bug, never a fallback (silent-except audit, F14)
    except Exception:
        pass  # unmerged triangles are still a valid solid
    return Solid(sol)


def drop_islands(mesh, tets: np.ndarray, density: np.ndarray, anchors: np.ndarray, thr: float = 0.5):
    """(density with floating solid pieces set to 0, report). A piece is a VERTEX-connected set of elements at or
    above thr (material joined only at an edge or a vertex is still attached: the manifold repair bridges it);
    it is kept when it holds an anchor element (keep and load/support regions, positions into tets). Material
    touching nothing that carries load is a casting defect and breaks the verification mesh (trial2's sole,
    2026-11-26: 4 surface pieces). No anchors: nothing is dropped.
    The report also counts pinched joins: places where face-connected pieces meet only at an edge or a vertex
    (the shipped bracket: 25 face-connected pieces in 1 attached piece, 59 repair elements). A member attached
    only there is a stress concentration on the verified part and a casting defect (manager-18)."""
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import connected_components

    density = np.asarray(density, dtype=float).copy()
    solid = np.flatnonzero(density >= thr)
    rep = {"pieces": 0, "dropped_pieces": 0, "dropped_elements": 0, "dropped_volume_m3": 0.0,
           "pinched_joins": 0, "pinched_at_m": [], "kept_layer_pinches": 0}
    if len(solid) == 0:
        return density, rep
    n = len(solid)
    T = np.sort(mesh.t[:, tets[solid]].T, axis=1)                      # (n, 4) vertex ids per solid element
    inc = coo_matrix((np.ones(4 * n), (np.repeat(np.arange(n), 4), T.ravel())),
                     shape=(n, mesh.p.shape[1])).tocsr()
    kv, labv = connected_components((inc @ inc.T).tocsr(), directed=False)
    faces = np.concatenate([T[:, [1, 2, 3]], T[:, [0, 2, 3]], T[:, [0, 1, 3]], T[:, [0, 1, 2]]])
    owner = np.tile(np.arange(n), 4)
    _, inv = np.unique(faces, axis=0, return_inverse=True)
    inv = inv.ravel()
    order = np.argsort(inv, kind="stable")
    si_, so = inv[order], owner[order]
    pair = np.flatnonzero(si_[1:] == si_[:-1])
    kf, labf = connected_components(coo_matrix((np.ones(len(pair)), (so[pair], so[pair + 1])), shape=(n, n)),
                                    directed=False)
    rep["pieces"] = int(kv)
    if kf > kv:
        # where: a vertex shared by elements of two different face-connected pieces. One on the design domain's
        # boundary and touching a kept (anchor) element is a kept-layer pinch: the layer under a kept face is the elements
        # owning its facets, which meet each other only along edges where the design around them is void.
        # Those are reported apart, not warned about: the optimiser did not make them (the shipped bracket: all
        # 24 joins sit on its wall and load faces).
        anc = set(int(a) for a in anchors)
        is_anchor = np.array([int(x) in anc for x in solid])
        on_boundary = np.zeros(mesh.p.shape[1], dtype=bool)
        on_boundary[np.unique(boundary_faces(mesh.t[:, tets], mesh.p))] = True
        V = inc.T.tocsr()
        seen, kept_seen = set(), set()
        for v in np.unique(T):
            els = V.indices[V.indptr[v]:V.indptr[v + 1]]
            fl = set(int(x) for x in labf[els])
            if len(fl) > 1:
                key = tuple(sorted(fl))
                if on_boundary[v] and is_anchor[els].any():  # on a kept face's outline: the layer, not the design
                    kept_seen.add(key)
                    continue
                if key not in seen:
                    seen.add(key)
                    if len(rep["pinched_at_m"]) < 20:
                        rep["pinched_at_m"].append([round(float(c), 6) for c in mesh.p[:, v]])
        rep["pinched_joins"] = int(len(seen))
        rep["kept_layer_pinches"] = int(len(kept_seen - seen))
    if len(anchors) == 0:
        return density, rep
    loc = {int(s_): i for i, s_ in enumerate(solid)}
    anchored = {int(labv[loc[int(a)]]) for a in anchors if int(a) in loc}
    if not anchored:
        return density, rep  # the anchors are all below threshold: leave the design as the optimiser made it
    drop = ~np.isin(labv, list(anchored))
    if drop.any():
        P = mesh.p[:, mesh.t[:, tets[solid[drop]]]]                      # (3, 4, m)
        a, b, c, d = (P[:, i] for i in range(4))
        vol = np.abs(np.einsum("ij,ij->j", np.cross((b - a).T, (c - a).T).T, d - a)) / 6.0
        rep.update(dropped_pieces=int(len(set(labv[drop]))), dropped_elements=int(drop.sum()),
                   dropped_volume_m3=float(vol.sum()))
        density[solid[drop]] = 0.0
    return density, rep


def _point_triangles_distance(p, A, B, C) -> np.ndarray:
    """Distance from point p (3,) to each triangle (A, B, C rows): Ericson's closest-point regions, vectorised."""
    ab, ac, ap = B - A, C - A, p - A
    d1, d2 = (ab * ap).sum(1), (ac * ap).sum(1)
    bp = p - B
    d3, d4 = (ab * bp).sum(1), (ac * bp).sum(1)
    cp = p - C
    d5, d6 = (ab * cp).sum(1), (ac * cp).sum(1)
    va, vb, vc = d3 * d6 - d5 * d4, d5 * d2 - d1 * d6, d1 * d4 - d3 * d2
    den = np.where(np.abs(va + vb + vc) > 0, va + vb + vc, 1.0)
    v, w = vb / den, vc / den
    q = A + ab * v[:, None] + ac * w[:, None]                  # interior projection
    # edge and vertex regions
    with np.errstate(divide="ignore", invalid="ignore"):
        tab = np.clip(d1 / np.where(d1 - d3 != 0, d1 - d3, 1), 0, 1)
        tac = np.clip(d2 / np.where(d2 - d6 != 0, d2 - d6, 1), 0, 1)
        tbc = np.clip((d4 - d3) / np.where((d4 - d3) + (d5 - d6) != 0, (d4 - d3) + (d5 - d6), 1), 0, 1)
    qab, qac, qbc = A + ab * tab[:, None], A + ac * tac[:, None], B + (C - B) * tbc[:, None]
    inside = (va >= 0) & (vb >= 0) & (vc >= 0)
    cands = np.stack([np.linalg.norm(p - qab, axis=1), np.linalg.norm(p - qac, axis=1),
                      np.linalg.norm(p - qbc, axis=1)])
    return np.where(inside, np.linalg.norm(p - q, axis=1), cands.min(axis=0))

