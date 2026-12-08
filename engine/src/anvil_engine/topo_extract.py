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
    P_raw = P.copy()
    for _ in range(smooth):
        for f in (lam, mu):
            L = (A @ P) / deg[:, None] - P
            P[~fixed] += f * L[~fixed]
    P, threshold_surface.unfolded = unfold(P, P_raw, F, A)
    return P, F, keep


def unfold(P: np.ndarray, P_raw: np.ndarray, F: np.ndarray, A=None, rounds: int = 8):
    """(P, report): smoothed vertices pulled back toward the unsmoothed surface P_raw wherever smoothing made the
    surface cross itself. P_raw is the boundary of a manifold set of conforming tetrahedra, so it cannot cross itself:
    each round puts the crossing triangles' vertices and their neighbours halfway back, then fully back, and as a
    last resort every vertex goes back. Taubin smoothing folded a thin member of trial2's cuff (2026-11-27) and
    gmsh refused the surface ("PLC Error: A segment and a facet intersect")."""
    bad, cut = self_intersections(P, F)
    rep = {"crossing_triangles_smoothed": len(bad), "vertices_restored": 0, "moved": 0, "max_move_m": 0.0,
           "rounds": 0, "check_incomplete": cut}
    if not bad:
        return P, rep
    P0, P = P, P.copy()
    if A is None:
        from scipy.sparse import coo_matrix
        e = np.unique(np.sort(np.concatenate([F[:, [0, 1]], F[:, [1, 2]], F[:, [2, 0]]]), axis=1), axis=0)
        A = coo_matrix((np.ones(2 * len(e)), (np.r_[e[:, 0], e[:, 1]], np.r_[e[:, 1], e[:, 0]])),
                       shape=(len(P), len(P))).tocsr()
    touched = np.zeros(len(P), dtype=bool)
    for k in range(rounds):
        v = np.zeros(len(P), dtype=bool)
        v[np.unique(F[sorted(bad)])] = True
        v |= (A @ v.astype(float)) > 0  # and their one-ring
        w = 0.5 if k < rounds // 2 else 1.0
        P[v] = P[v] + w * (P_raw[v] - P[v])
        touched |= v
        rep["rounds"] = k + 1
        bad, _ = self_intersections(P, F)
        if not bad:
            break
    if bad:
        P = P_raw.copy()
        touched[:] = True
        rep["all_restored"] = True
    # restored counts the vertices considered; moved and max_move_m what actually changed (a vertex already on the
    # unsmoothed surface is considered but does not move)
    rep["vertices_restored"] = int(touched.sum())
    d = np.linalg.norm(P - P0, axis=1)
    rep["moved"] = int((d > 0).sum())
    rep["max_move_m"] = float(d.max()) if len(d) else 0.0
    return P, rep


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


def near_protected(P: np.ndarray, protect, tol: float = 1e-6) -> np.ndarray:
    """Per point: does it lie within tol of the protected faces (A, B, C rows of their triangles)?"""
    from scipy.spatial import cKDTree

    A, B, C = protect
    near = np.zeros(len(P), dtype=bool)
    if len(A) == 0:
        return near
    fc = (A + B + C) / 3.0
    rad = float(max(np.linalg.norm(A - fc, axis=1).max(), np.linalg.norm(B - fc, axis=1).max(),
                    np.linalg.norm(C - fc, axis=1).max()))
    for i, cand in enumerate(cKDTree(fc).query_ball_point(P, tol + rad)):
        if cand:
            near[i] = _point_triangles_distance(P[i], A[cand], B[cand], C[cand]).min() <= tol
    return near


def drop_surface_pieces(P: np.ndarray, F: np.ndarray, protect, tol: float = 1e-6):
    """(P, F, report): the extracted surface without its pieces that touch no protected face (keep and load/support
    faces). Element islands are dropped before extraction, by vertex connectivity; a piece joined to the design only
    at a vertex or an edge is attached there but extracts as a separate shell (trial2's cuff k9, 2026-11-26: a free
    0.18 cm3 sliver, which made the verification solve singular). Never passed to verification."""
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import connected_components

    rep = {"pieces": 0, "dropped_pieces": 0, "dropped_volume_m3": 0.0}
    if len(F) == 0:
        return P, F, rep
    n = int(F.max()) + 1
    e = np.concatenate([F[:, [0, 1]], F[:, [1, 2]], F[:, [2, 0]]])
    k, lab = connected_components(coo_matrix((np.ones(len(e)), (e[:, 0], e[:, 1])), shape=(n, n)), directed=False)
    flab = lab[F[:, 0]]
    pieces = np.unique(flab)
    rep["pieces"] = int(len(pieces))
    if len(pieces) < 2 or protect is None or len(protect[0]) == 0:
        return P, F, rep
    near = near_protected(P, protect, tol)
    anchored = {int(lab[v]) for v in np.flatnonzero(near[:n])}
    if not anchored:
        return P, F, rep  # nothing anchored at all: keep the surface as it is, the verification reports it
    keep = np.isin(flab, list(anchored))
    if keep.all():
        return P, F, rep
    gone = F[~keep]
    rep["dropped_pieces"] = int(len(set(flab[~keep])))
    rep["dropped_volume_m3"] = float(abs(volume_of(P, gone)))
    F2 = F[keep]
    used = np.unique(F2)
    remap = -np.ones(len(P), dtype=np.int64)
    remap[used] = np.arange(len(used))
    return P[used], remap[F2], rep


def coverage(P: np.ndarray, F: np.ndarray, protect, tol: float = 1e-6) -> float:
    """Area of the triangles whose three vertices all lie within tol (m) of the protected faces (A, B, C: rows of
    their triangles): what verification's region remap (coincidence within 1e-6 m) will find of those faces."""
    from scipy.spatial import cKDTree

    if len(protect[0]) == 0 or len(F) == 0:
        return 0.0
    near = near_protected(P, protect, tol)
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
        n_si = self_intersecting(Pd, Fd)
        if n_si:
            # an edge collapse folded the surface through itself (trial2's cuff, 2026-11-27: 2 triangles, which the
            # import check then flagged): a weaker reduction, or none, never a crossing surface
            rep.setdefault("rejected", []).append({"reduction": r, "self_intersecting_triangles": n_si})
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


def _seg_tri_hits(p0, p1, A, B, C, eps=1e-12):
    """Row by row (p0, p1, A, B, C broadcast to (m, 3)): does segment p0-p1 cross triangle ABC's interior
    (Moller-Trumbore, segment ends and triangle edges excluded, so neighbours sharing an edge never count)?"""
    p0, p1, A, B, C = np.broadcast_arrays(p0, p1, A, B, C)
    d = p1 - p0
    e1, e2 = B - A, C - A
    h = np.cross(d, e2)
    a = np.einsum("ij,ij->i", e1, h)
    ok = np.abs(a) > eps
    f = np.where(ok, 1.0 / np.where(ok, a, 1.0), 0.0)
    s_ = p0 - A
    u = f * np.einsum("ij,ij->i", s_, h)
    q = np.cross(s_, e1)
    v = f * np.einsum("ij,ij->i", d, q)
    t = f * np.einsum("ij,ij->i", e2, q)
    te = 1e-9
    return ok & (u > te) & (v > te) & (u + v < 1 - te) & (t > te) & (t < 1 - te)


def _inside(pt, P, F) -> bool:
    """Is a point inside the closed triangle surface (P, F)? Generalised winding number."""
    a, b, c = P[F[:, 0]] - pt, P[F[:, 1]] - pt, P[F[:, 2]] - pt
    la, lb, lc = (np.linalg.norm(x, axis=1) for x in (a, b, c))
    num = np.einsum("ij,ij->i", a, np.cross(b, c))
    den = la * lb * lc + np.einsum("ij,ij->i", a, b) * lc + np.einsum("ij,ij->i", b, c) * la \
        + np.einsum("ij,ij->i", c, a) * lb
    return abs(np.arctan2(num, den).sum() / (2 * np.pi)) > 0.5


def repair_t_junctions(P: np.ndarray, F: np.ndarray, tol: float = 1e-7, rounds: int = 8):
    """(F, n_split): triangles split where a vertex of the surface lies on one of their open edges (a T-junction: one
    side of a seam was tessellated finer than the other). The surface is geometrically closed but its edges do not
    pair up, so sewing makes an invalid solid and gmsh then finds no tetrahedra (trial2's cuff.stl: 60 such edges,
    8 to 37 mm long). Only open edges are touched, and only at existing vertices within tol of the edge."""
    F = np.asarray(F, dtype=np.int64).copy()
    n_split = 0
    for _ in range(rounds):
        d = np.concatenate([F[:, [0, 1]], F[:, [1, 2]], F[:, [2, 0]]])
        und = np.sort(d, axis=1)
        u, inv, cnt = np.unique(und, axis=0, return_inverse=True, return_counts=True)
        open_rows = np.flatnonzero(cnt[inv] == 1)
        if not len(open_rows):
            break
        cand_v = np.unique(d[open_rows])
        split = {}  # triangle -> (local edge, vertex)
        for r in open_rows:
            t, k = int(r % len(F)), int(r // len(F))
            if t in split:
                continue
            a, b = d[r]
            pa, pb = P[a], P[b]
            ab = pb - pa
            L2 = float(ab @ ab)
            if L2 <= 0:
                continue
            w = P[cand_v] - pa
            tt = (w @ ab) / L2
            dist = np.linalg.norm(w - np.outer(tt, ab), axis=1)
            ok = (tt > 1e-9) & (tt < 1 - 1e-9) & (dist <= tol) & (cand_v != a) & (cand_v != b)
            if ok.any():
                m = cand_v[ok][np.argmin(np.abs(tt[ok] - 0.5))]
                split[t] = (k, int(m))
        if not split:
            break
        new = []
        keep = np.ones(len(F), dtype=bool)
        for t, (k, m) in split.items():
            v0, v1, v2 = F[t, k], F[t, (k + 1) % 3], F[t, (k + 2) % 3]  # edge k runs v0 -> v1
            new += [[v0, m, v2], [m, v1, v2]]
            keep[t] = False
            n_split += 1
        F = np.vstack([F[keep], np.array(new, dtype=np.int64)])
    return F, n_split


def self_intersections(P: np.ndarray, F: np.ndarray, max_pairs: int = 20_000_000) -> tuple[set, bool]:
    """(triangles that cross another triangle of the surface, whether the candidate pairs were cut at max_pairs).
    Pairs sharing no vertex: any edge of one through the other's interior. Pairs sharing ONE vertex: the edge of each
    opposite the shared vertex, through the other (a Taubin fold, one fan triangle passing through its neighbour;
    the old test skipped every vertex-sharing pair, and gmsh's boundary recovery then refused trial2's cuff with
    "PLC Error: A segment and a facet intersect", 2026-11-27). Pairs sharing an EDGE: folded flat onto each other
    (normals opposite within 1e-3 and the two far vertices on the same side of the shared edge)."""
    F = np.asarray(F, dtype=np.int64)
    A, B, C = P[F[:, 0]], P[F[:, 1]], P[F[:, 2]]
    lo, hi = np.minimum(np.minimum(A, B), C), np.maximum(np.maximum(A, B), C)
    # candidate pairs: overlapping bounding boxes, by sweep and prune on x (a long thin triangle stays cheap,
    # unlike a radius search)
    order = np.argsort(lo[:, 0])
    los, his = lo[order], hi[order]
    ends = np.searchsorted(los[:, 0], his[:, 0], side="right")
    chunks, total, cut = [], 0, False
    for i in range(len(order)):
        js = np.arange(i + 1, ends[i])
        if not len(js):
            continue
        ov = np.all((los[js, 1:] <= his[i, 1:]) & (his[js, 1:] >= los[i, 1:]), axis=1)
        if ov.any():
            chunks.append(np.column_stack([np.full(int(ov.sum()), order[i]), order[js[ov]]]))
            total += int(ov.sum())
            if total > max_pairs:
                cut = True
                break
    pairs = np.concatenate(chunks)[:max_pairs] if chunks else np.zeros((0, 2), np.int64)
    area_eps = 1e-12 * float(np.sum((P.max(axis=0) - P.min(axis=0)) ** 2)) if len(P) else 0.0
    bad_t: set = set()
    step = 1_000_000
    for c0 in range(0, len(pairs), step):
        pr = pairs[c0:c0 + step]
        eq = F[pr[:, 0]][:, :, None] == F[pr[:, 1]][:, None, :]  # (m, 3, 3): vertex i of t0 == vertex j of t1
        ns = eq.sum(axis=(1, 2))
        # no shared vertex: every edge both ways
        p0 = pr[ns == 0]
        for x, y in ((0, 1), (1, 2), (2, 0)):
            for i_, j_ in ((0, 1), (1, 0)):
                a_, b_ = p0[:, i_], p0[:, j_]
                hit = _seg_tri_hits(P[F[a_, x]], P[F[a_, y]], A[b_], B[b_], C[b_])
                bad_t.update(a_[hit].tolist())
                bad_t.update(b_[hit].tolist())
        # one shared vertex: the opposite edge of each through the other
        m1 = ns == 1
        p1, e1 = pr[m1], eq[m1]
        if len(p1):
            sa = e1.any(axis=2).argmax(axis=1)  # local index of the shared vertex in t0
            sb = e1.any(axis=1).argmax(axis=1)  # ... in t1
            for t_, s_, o_ in ((p1[:, 0], sa, p1[:, 1]), (p1[:, 1], sb, p1[:, 0])):
                u = F[t_, (s_ + 1) % 3]
                w = F[t_, (s_ + 2) % 3]
                hit = _seg_tri_hits(P[u], P[w], A[o_], B[o_], C[o_])
                bad_t.update(t_[hit].tolist())
                bad_t.update(o_[hit].tolist())
        # one shared edge: folded flat
        m2 = ns == 2
        p2, e2 = pr[m2], eq[m2]
        if len(p2):
            fa = (~e2.any(axis=2)).argmax(axis=1)  # local index of t0's far vertex
            fb = (~e2.any(axis=1)).argmax(axis=1)
            sh = e2.any(axis=2)  # t0's shared vertices
            ia = np.argsort(~sh, axis=1, kind="stable")[:, :2]
            t0, t1 = p2[:, 0], p2[:, 1]
            q0, q1 = P[F[t0, ia[:, 0]]], P[F[t0, ia[:, 1]]]
            ra, rb = P[F[t0, fa]], P[F[t1, fb]]
            n0 = np.cross(B[t0] - A[t0], C[t0] - A[t0])
            n1 = np.cross(B[t1] - A[t1], C[t1] - A[t1])
            l0, l1 = np.linalg.norm(n0, axis=1), np.linalg.norm(n1, axis=1)
            # a triangle smoothing collapsed to a point has a noise normal: it is not a fold (a 1-element tube at
            # 60 Taubin rounds, 2026-12-08: 3 such pairs at area 2e-32 read as "opposite normals")
            ok = (l0 > area_eps) & (l1 > area_eps)
            cosn = np.einsum("ij,ij->i", n0, n1) / np.where(ok, l0 * l1, 1.0)
            ev = q1 - q0
            sa_ = np.einsum("ij,ij->i", np.cross(ev, ra - q0), n0)
            sb_ = np.einsum("ij,ij->i", np.cross(ev, rb - q0), n0)
            hit = ok & (cosn < -1 + 1e-3) & (sa_ * sb_ > 0)
            bad_t.update(t0[hit].tolist())
            bad_t.update(t1[hit].tolist())
    return bad_t, cut


def self_intersecting(P: np.ndarray, F: np.ndarray, max_pairs: int = 20_000_000) -> int:
    """How many triangles cross another triangle of the surface (see self_intersections)."""
    return len(self_intersections(P, F, max_pairs)[0])


def check_closed_mesh(P: np.ndarray, F: np.ndarray, max_self_tests: int = 20_000_000) -> tuple[list[str], list[str]]:
    """(errors, warnings) for a triangle surface as a solid, in words. Errors: holes, non-manifold edges, flipped
    triangles, overlapping or same-facing nested shells. Warnings: self-intersection, several separate bodies. trial2's cuff (2026-11-26): an STL that was not one
    closed manifold shell imported, then failed at solve as "gmsh produced no tetrahedra"; overlapping shells
    imported and counted the overlap's mass twice (0.6705 kg). Problems are found here, at import, by name."""
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import connected_components

    out: list[str] = []
    warn: list[str] = []
    F = np.asarray(F, dtype=np.int64)
    if len(F) < 4:
        return [f"{len(F)} triangles cannot close a solid"], warn
    area = 0.5 * np.linalg.norm(np.cross(P[F[:, 1]] - P[F[:, 0]], P[F[:, 2]] - P[F[:, 0]]), axis=1)
    degen = int((area <= 1e-18).sum())
    if degen:
        out.append(f"{degen} degenerate (zero-area) triangle(s)")
    d = np.concatenate([F[:, [0, 1]], F[:, [1, 2]], F[:, [2, 0]]])
    und = np.sort(d, axis=1)
    _u, cnt = np.unique(und, axis=0, return_counts=True)
    open_e, nm_e = int((cnt == 1).sum()), int((cnt > 2).sum())
    if open_e:
        out.append(f"not closed: {open_e} edge(s) belong to one triangle only (holes in the surface)")
    if nm_e:
        out.append(f"not manifold: {nm_e} edge(s) are shared by more than two triangles")
    _ud, dcnt = np.unique(d, axis=0, return_counts=True)
    flips = int((dcnt > 1).sum())
    if flips:
        out.append(f"inconsistent orientation: {flips} edge(s) are traversed the same way by two triangles "
                   "(flipped normals)")
    n = int(F.max()) + 1
    k, lab = connected_components(coo_matrix((np.ones(len(d)), (d[:, 0], d[:, 1])), shape=(n, n)), directed=False)
    flab = lab[F[:, 0]]
    shells = [np.flatnonzero(flab == c) for c in np.unique(flab)]
    if len(shells) > 1 and not (open_e or nm_e):
        vols = [volume_of(P, F[s_]) for s_ in shells]
        for i, si in enumerate(shells):
            for j, sj in enumerate(shells):
                if i == j:
                    continue
                vin = [_inside(P[v], P, F[sj]) for v in np.unique(F[si])[:: max(1, len(np.unique(F[si])) // 25)]]
                if all(vin):
                    if (vols[i] > 0) == (vols[j] > 0):
                        out.append(f"shell {i + 1} ({abs(vols[i]) * 1e6:.3g} cm3) lies inside shell {j + 1} with "
                                   "the same orientation: its volume would count twice (a cavity must face inwards)")
                elif any(vin):
                    out.append(f"shells {i + 1} and {j + 1} overlap ({abs(vols[i]) * 1e6:.3g} and "
                               f"{abs(vols[j]) * 1e6:.3g} cm3): the overlap's mass would count twice; union them "
                               "into one closed surface before export")
        if not out:
            warn.append(f"{len(shells)} separate bodies in one file (" + ", ".join(
                f"{abs(v_) * 1e6:.4g} cm3" for v_ in vols) + "): the part's mass and volume include all of them, "
                "and a body without its own support makes a solve singular; import one per part if they are "
                "separate pieces")
    if not (open_e or nm_e):
        bad_, cut_ = self_intersections(P, F, max_self_tests)
        n_si = len(bad_)
        if cut_:
            warn.append(f"self-intersection check incomplete: more than {max_self_tests} candidate triangle pairs; "
                        "only the first were tested")
        if n_si:
            # a WARNING, not an error: topology's own extracted surface had 2 crossing triangles after decimation on
            # trial2's cuff (2026-11-27; decimate now rejects such a reduction); refusing it stopped a verification
            # that meshing would have handled. A badly self-intersecting STL still fails at meshing, named
            warn.append(f"self-intersecting: {n_si} triangle(s) cross another triangle of the surface; "
                        "meshing may fail there")
    return out, warn


def _winding(Q: np.ndarray, P: np.ndarray, F: np.ndarray) -> np.ndarray:
    """Generalized winding number of points Q (n, 3) about the closed triangle surface (P, F): +-1 inside, 0 outside."""
    out = np.zeros(len(Q))
    for i in range(0, len(Q), 64):
        q = Q[i:i + 64]
        a, b, c = (P[F[:, k]][None] - q[:, None] for k in range(3))
        la, lb, lc = (np.linalg.norm(x, axis=2) for x in (a, b, c))
        num = np.einsum("qtk,qtk->qt", a, np.cross(b, c))
        den = (la * lb * lc + np.einsum("qtk,qtk->qt", a, b) * lc + np.einsum("qtk,qtk->qt", b, c) * la
               + np.einsum("qtk,qtk->qt", c, a) * lb)
        out[i:i + 64] = (2 * np.arctan2(num, den)).sum(axis=1) / (4 * np.pi)
    return out


def solid_from_triangles(P: np.ndarray, F: np.ndarray):
    """Sewn triangles -> an OCC solid (build123d Solid), or a Compound of solids when the surface has several
    separate bodies. A shell nested inside another is a void of the smallest shell around it; shells side by side
    are separate solids. Putting every shell into ONE solid (before 2026-12-08) made side-by-side bodies an
    invalid solid that gmsh meshed into no tetrahedra at all (trial2's cuff: a 0.04 cm3 sliver beside the design)."""
    from build123d import Compound
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import connected_components

    F = np.asarray(F, dtype=np.int64)
    n = int(F.max()) + 1
    e = np.concatenate([F[:, [0, 1]], F[:, [1, 2]], F[:, [2, 0]]])
    k, lab = connected_components(coo_matrix((np.ones(len(e)), (e[:, 0], e[:, 1])), shape=(n, n)), directed=False)
    flab = lab[F[:, 0]]
    comps = [F[flab == c] for c in np.unique(flab)]
    if len(comps) == 1:
        return _solid_from_shells(P, comps)
    # depth = how many other pieces enclose this one (tested at one vertex: pieces do not cross); even = a body
    inside = np.zeros((len(comps), len(comps)), dtype=bool)
    for i, Fi in enumerate(comps):
        q = P[Fi[0, 0]][None]
        for j, Fj in enumerate(comps):
            if i != j:
                inside[i, j] = abs(_winding(q, P, Fj)[0]) > 0.5
    depth = inside.sum(axis=1)
    vol = np.array([abs(volume_of(P, Fi)) for Fi in comps])
    groups: dict[int, list[int]] = {i: [i] for i in range(len(comps)) if depth[i] % 2 == 0}
    for i in range(len(comps)):
        if depth[i] % 2 == 1:
            enc = [j for j in np.flatnonzero(inside[i]) if depth[j] == depth[i] - 1]
            groups[min(enc, key=lambda j: vol[j])].append(i)
    solids = [_solid_from_shells(P, [comps[i] for i in g]) for g in groups.values()]
    if len(solids) == 1:
        return solids[0]
    return Compound(children=solids)


def _solid_from_shells(P: np.ndarray, comps: list):
    """One OCC solid from an outer triangle shell and the shells of its voids."""
    F = np.concatenate(comps)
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
                    if len(rep["pinched_at_m"]) < 500:  # r105: the singular-peak flag looks for the peak among these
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

