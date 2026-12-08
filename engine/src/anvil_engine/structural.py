"""Structural report on a solved linear-elasticity field (contract section 39.1, r105): the rigid motion in a
displacement and what is left of it (the part's own deformation), a robust stress figure, and the state of an
elastic (Winkler) foundation taken from a wearer export.

Linear elasticity represents a rotation only to first order, so the rigid motion is u = t + w x (x - c): a
translation of the centroid c and an infinitesimal rotation vector w (|w| is the angle). It is the least-squares
fit to the vertex displacements, each weighted by its lumped share of the part's volume, so a locally refined
region does not pull the fit toward itself."""
from __future__ import annotations

import json
import math
import pathlib

import numpy as np


def tet_volumes(p: np.ndarray, t: np.ndarray) -> np.ndarray:
    a, b, c, d = (p[:, t[k]] for k in range(4))
    return np.abs(np.einsum("ij,ij->j", b - a, np.cross(c - a, d - a, axis=0))) / 6.0


def vertex_weights(p: np.ndarray, t: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """(vertex ids, lumped volume of each): a quarter of every tet's volume to each of its 4 vertices."""
    v = tet_volumes(p, t[:4])
    w = np.zeros(p.shape[1])
    for k in range(4):
        np.add.at(w, t[k], v / 4)
    ids = np.unique(t[:4])
    return ids, w[ids]


def rigid_fit(X: np.ndarray, U: np.ndarray, w: np.ndarray) -> dict:
    """Weighted least-squares rigid motion of displacements U (n, 3) at points X (n, 3): u ~ t + w x (x - c)."""
    w = np.asarray(w, float) / max(float(np.sum(w)), 1e-300)
    c = w @ X
    t = w @ U
    r = X - c
    v = U - t
    J = (w * (r * r).sum(axis=1)).sum() * np.eye(3) - (r * w[:, None]).T @ r
    rhs = (w[:, None] * np.cross(r, v)).sum(axis=0)
    om = np.linalg.lstsq(J, rhs, rcond=None)[0]
    return {"centroid": c, "translation": t, "omega": om}


def rigid_at(fit: dict, P: np.ndarray) -> np.ndarray:
    return fit["translation"] + np.cross(fit["omega"], np.atleast_2d(P) - fit["centroid"])


def weighted_percentile(values: np.ndarray, weights: np.ndarray, q: float) -> float:
    v, w = np.asarray(values, float).ravel(), np.asarray(weights, float).ravel()
    o = np.argsort(v)
    cw = np.cumsum(w[o])
    k = int(np.searchsorted(cw, q * cw[-1]))
    return float(v[o][min(k, len(v) - 1)])


def parse_point(xyz, quantity) -> np.ndarray:
    """[x, y, z] in metres, or unit strings ("120 mm")."""
    out = []
    for c in xyz:
        out.append(float(quantity(c).to("m").magnitude) if isinstance(c, str) else float(c))
    if len(out) != 3:
        raise ValueError(f"a point needs 3 coordinates, got {xyz!r}")
    return np.array(out)


def rigid_report(X: np.ndarray, U: np.ndarray, w: np.ndarray, points: dict | None = None) -> tuple[dict, dict]:
    """(rigid_motion, deformation) for vertex positions X (n, 3) and displacements U (n, 3)."""
    fit = rigid_fit(X, U, w)
    Ur = rigid_at(fit, X)
    D = U - Ur
    dn = np.linalg.norm(D, axis=1)
    rn = np.linalg.norm(Ur, axis=1)
    ang = float(np.linalg.norm(fit["omega"]))
    rm = {"rotation_deg": math.degrees(ang),
          "axis": [float(a) for a in (fit["omega"] / ang if ang > 0 else np.zeros(3))],
          "centroid_m": [float(a) for a in fit["centroid"]],
          "centroid_translation_mm": float(np.linalg.norm(fit["translation"]) * 1e3),
          "centroid_translation_m": [float(a) for a in fit["translation"]],
          "max_displacement_mm": float(rn.max() * 1e3),
          "max_displacement_at_m": [float(a) for a in X[int(np.argmax(rn))]],
          "weighting": "lumped vertex volume",
          "note": "first-order (linear elasticity): u = t + w x (x - centroid), |w| the rotation; above about "
                  "10 deg the linear model's 'rotation' also stretches the part"}
    if points:
        rm["at_points"] = {f"{k}_mm": float(np.linalg.norm(rigid_at(fit, P)[0]) * 1e3) for k, P in points.items()}
    de = {"max_m": float(dn.max()), "at_m": [float(a) for a in X[int(np.argmax(dn))]],
          "note": "the displacement minus the rigid motion: what the part itself deforms"}
    return rm, de


def wearer_patch(path: str | pathlib.Path, patch: str, level: str) -> dict:
    """kw, kt, depth and the stiffening law of one patch of a wearer export's contact_foundation."""
    doc = json.loads(pathlib.Path(path).read_text())
    cf = doc.get("contact_foundation")
    if not isinstance(cf, dict):
        raise ValueError(f"{path}: no contact_foundation")
    pt = (cf.get("patches") or {}).get(patch)
    if pt is None:
        raise ValueError(f"{path}: no patch {patch!r} (has {sorted((cf.get('patches') or {}))})")
    kw, kt = (pt.get("kw_Pa_per_m") or {}).get(level), (pt.get("kt_Pa_per_m") or {}).get(level)
    if kw is None or kt is None:
        raise ValueError(f"{path}: patch {patch!r} has no level {level!r} (has {sorted(pt.get('kw_Pa_per_m') or {})})")
    return {"kw": float(kw), "kt": float(kt), "h": float(pt["tissue_depth_to_bone_m"]),
            "eps0": float(cf.get("eps0", 0.3)), "n": float(cf.get("n", 2.0)),
            "stiffen_max": float(cf.get("stiffen_max", 20.0))}


D_OVER_H_WARN = 0.5      # the (b) trigger: compression past half the tissue depth reaches the law's stiff part
STIFFEN_WARN = 0.10      # the (b) trigger: the law's stiffening adds over 10 % to the linear pressure somewhere
TENSION_WARN = 0.10      # a linear foundation pulling on over 10 % of the patch models skin glued to the part


def foundation_report(fd: dict, un: np.ndarray, dA: np.ndarray) -> dict:
    """un: the normal displacement u.n (outward from the part, so > 0 presses into the tissue) at facet quadrature
    points, dA their areas."""
    d = np.asarray(un, float).ravel()
    a = np.asarray(dA, float).ravel()
    dmax = float(max(d.max(), 0.0))
    h = fd["h"]
    stiff = min((dmax / (fd["eps0"] * h)) ** fd["n"], fd["stiffen_max"] - 1.0) if h > 0 else 0.0
    tens = float(a[d < 0].sum() / a.sum()) if a.sum() > 0 else 0.0
    out = {"kw_Pa_per_m": fd["kw"], "kt_Pa_per_m": fd["kt"], "depth_to_bone_m": h,
           "max_compression_m": dmax, "d_over_h": dmax / h if h > 0 else None,
           "law_stiffening_at_max": float(stiff), "tension_area_fraction": tens,
           "normal_force_N": float((fd["kw"] * d * a).sum())}
    warn = []
    if h > 0 and dmax / h > D_OVER_H_WARN:
        warn.append(f"the tissue is compressed to {dmax / h:.0%} of its depth to bone (over {D_OVER_H_WARN:.0%}): "
                    "the linear foundation understates the stiffening and the bone stop is near")
    if stiff > STIFFEN_WARN:
        warn.append(f"the tissue law stiffens the pressure by {stiff:.0%} at the most compressed point (over "
                    f"{STIFFEN_WARN:.0%}): the linear foundation is too soft there")
    if tens > TENSION_WARN:
        warn.append(f"the foundation pulls on {tens:.0%} of the patch (over {TENSION_WARN:.0%}): a linear "
                    "foundation there models skin glued to the part, so the stress and displacement there are "
                    "not physical")
    if warn:
        out["warnings"] = warn
    return out


# ---------------------------------------------------------------- straps (contract section 39.3, r106)
# A strap is a horizontal loop (z = const in the wearer frame, the limb's axis along z) whose two ends are anchored
# on the part at the edges of the free arc the part leaves around the limb. The engine gives each strap one
# tension T = T0 - (EA/L0) g.u: g spreads the strap direction at each anchor over the anchor patch (area mean),
# so -g.u is the strap's stretch, and the part feels T g. Tension only (an active set).

STRAP_STRAIN_WARN = 0.05   # past about 5 % a polyester webbing's EA is no longer the linear figure (rough)
ANCHOR_AREA_WARN = 0.5     # the anchor patch under half the band end face: topology removed it
FRAME_GUARD_M = 0.030      # an anchor this far from the limb surface: the part and wearer frames disagree
END_NORMAL = 0.7           # an end-face facet's outward normal along -/+ e_theta at least this much
END_SPREAD_DEG = 8.0       # end-face facets lie within this many degrees of the part's angular edge


def load_stl(path: str | pathlib.Path) -> np.ndarray:
    """Triangles (n, 3, 3) of a binary or ASCII STL, in the file's units."""
    import struct

    b = pathlib.Path(path).read_bytes()
    if b[:5] == b"solid" and b"facet" in b[:512]:
        v = [[float(x) for x in ln.split()[1:4]] for ln in b.decode(errors="replace").splitlines()
             if ln.strip().startswith("vertex")]
        return np.asarray(v, float).reshape(-1, 3, 3)
    n = struct.unpack("<I", b[80:84])[0]
    a = np.frombuffer(b[84:84 + 50 * n], dtype=np.dtype([("n", "<f4", 3), ("v", "<f4", (3, 3)), ("a", "<u2")]))
    return a["v"].astype(float)


def limb_section(tris: np.ndarray, z: float) -> np.ndarray:
    """Segments (m, 2, 2) of the limb's cross-section at height z (xy)."""
    d = tris[:, :, 2] - z
    segs = []
    for tri, dd in zip(tris, d, strict=True):
        pts = []
        for i in range(3):
            a, b, da, db = tri[i], tri[(i + 1) % 3], dd[i], dd[(i + 1) % 3]
            if (da < 0) != (db < 0):
                pts.append((a + (b - a) * da / (da - db))[:2])
        if len(pts) == 2:
            segs.append(pts)
    return np.asarray(segs, float).reshape(-1, 2, 2)


def _ang(v: np.ndarray, c: np.ndarray) -> np.ndarray:
    return np.arctan2(v[..., 1] - c[1], v[..., 0] - c[0])


def _in_arc(a: np.ndarray, a0: float, a1: float) -> np.ndarray:
    """Angles a inside the arc going counter-clockwise from a0 to a1."""
    span = (a1 - a0) % (2 * np.pi)
    return ((a - a0) % (2 * np.pi)) <= span


def _end_width(fn: np.ndarray, fa: np.ndarray, fv: np.ndarray, zc: np.ndarray, dz: float) -> float:
    ws = []
    for z0 in np.arange(zc.min(), zc.max() + dz, dz):
        m = (zc >= z0) & (zc < z0 + dz)
        if not m.any():
            continue
        nm = (fn[m] * fa[m, None]).sum(axis=0)
        sdir = np.array([-nm[1], nm[0]]) / max(float(np.hypot(nm[0], nm[1])), 1e-300)
        r = fv[m, :, :2].reshape(-1, 2) @ sdir
        ws.append(float(r.max() - r.min()))
    return float(np.median(ws)) if ws else 0.0


def strap_geometry(limb: np.ndarray, z: float, width: float, fc: np.ndarray, fn: np.ndarray, fa: np.ndarray,
                   fv: np.ndarray, anchors: tuple[np.ndarray, np.ndarray] | None = None,
                   end_thickness: float | None = None) -> dict:
    """The strap's ends on the part and its free length around the limb.

    limb: the limb's triangles (m); fc, fn, fa: the part's boundary facets (centroids (n, 3), outward unit normals
    (n, 3), areas (n,)); fv: their vertices (n, 3, 3); anchors: optional facet masks (the two named
    regions, either order). Raises ValueError with the reason when the strap cannot sit there."""
    seg = limb_section(limb, z)
    fz = np.stack([fv[:, :, 2].min(axis=1), fv[:, :, 2].max(axis=1)], axis=1)
    if len(seg) < 8:
        raise ValueError(f"the limb has no closed cross-section at z = {z * 1e3:.0f} mm (the strap is above or "
                         "below it, or the wearer frame is not the part's)")
    sl = np.linalg.norm(seg[:, 1] - seg[:, 0], axis=1)
    sm = seg.mean(axis=1)
    c = (sm * sl[:, None]).sum(axis=0) / sl.sum()
    lo, hi = z - width / 2, z + width / 2
    band = (fc[:, 2] >= lo) & (fc[:, 2] <= hi)
    if not band.any():
        raise ValueError(f"the part has no surface in the strap band z {lo * 1e3:.0f}-{hi * 1e3:.0f} mm")
    # the free arc: the widest angular gap of the part's surface in the band
    ab = np.sort(_ang(fc[band], c))
    gaps = np.diff(np.concatenate([ab, ab[:1] + 2 * np.pi]))
    k = int(np.argmax(gaps))
    a0, a1 = float(ab[k]), float(ab[(k + 1) % len(ab)])   # the part ends at a0, the free arc runs ccw to a1
    if gaps[k] < np.radians(20):
        raise ValueError("the part closes around the limb at the strap (no free arc of 20 deg or more)")
    af = _ang(fc, c)
    et = np.stack([-np.sin(af), np.cos(af), np.zeros_like(af)], axis=1)
    ndot = (fn * et).sum(axis=1)
    spread = np.radians(END_SPREAD_DEG)
    # end faces over the whole part height: the outward normal points into the free arc
    near0 = ((a0 - af) % (2 * np.pi) <= spread) | ((af - a0) % (2 * np.pi) <= np.radians(1.0))
    near1 = ((af - a1) % (2 * np.pi) <= spread) | ((a1 - af) % (2 * np.pi) <= np.radians(1.0))
    end0, end1 = near0 & (ndot > END_NORMAL), near1 & (ndot < -END_NORMAL)
    ends = []
    for side, endf, sign, a_ in ((0, end0, 1.0, a0), (1, end1, -1.0, a1)):
        if not endf.any():
            raise ValueError(f"no end face at the part's edge {np.degrees(a_):.0f} deg (an outward normal along "
                             "the strap within 8 deg of the edge); name the anchors as regions")
        zmin, zmax = float(fz[endf, 0].min()), float(fz[endf, 1].max())
        tol = 5e-4
        if zmin > lo + tol or zmax < hi - tol:
            raise ValueError(f"the strap band z {lo * 1e3:.1f}-{hi * 1e3:.1f} mm overhangs the part's end at "
                             f"{np.degrees(a_):.0f} deg (its end face spans z {zmin * 1e3:.1f}-{zmax * 1e3:.1f} "
                             "mm); move the strap line or narrow the band")
        # the wall's width at the end, as the median over z slices of the end face's extent across the wall (its
        # horizontal in-plane direction): a cuff's end twists and widens with height (trial2's sleeve: r 80 ->
        # 100 mm), so one projection over the whole height reads 37 mm for a 10.7 mm wall; the median ignores a
        # hollowed band as long as most of the end face's height is intact
        t_full = float(end_thickness) if end_thickness else _end_width(fn[endf], fa[endf], fv[endf], fc[endf, 2],
                                                                        max(width / 4, 2e-3))
        ends.append({"edge_deg": float(np.degrees(a_)), "sign": sign, "end_face": endf, "thickness_m": t_full})
    # anchor patches: the named regions (inside the band), else the end faces inside the band
    if anchors is not None:
        ma, mb = (np.asarray(m, bool) & band for m in anchors)
        if not ma.any() or not mb.any():
            raise ValueError("an anchor region has no surface inside the strap band")
        # which named region sits at which edge: the nearer mean angle
        da = abs(((_ang(fc[ma], c).mean() - a0 + np.pi) % (2 * np.pi)) - np.pi)
        db = abs(((_ang(fc[mb], c).mean() - a0 + np.pi) % (2 * np.pi)) - np.pi)
        pat = (ma, mb) if da <= db else (mb, ma)
    else:
        pat = (ends[0]["end_face"] & band, ends[1]["end_face"] & band)
    lseg_a = _ang(sm, c)
    free = _in_arc(lseg_a, a0, a1)
    arc = float(sl[free].sum())
    out_ends, runin = [], 0.0
    for e_, m in zip(ends, pat, strict=True):
        if not m.any():
            raise ValueError(f"no anchor surface inside the strap band at the edge {e_['edge_deg']:.0f} deg")
        A = float(fa[m].sum())
        xc = (fc[m] * fa[m, None]).sum(axis=0) / A
        dd = np.linalg.norm(sm - xc[:2], axis=1)
        j = int(np.argmin(dd))
        gap = float(np.min(np.linalg.norm(seg.reshape(-1, 2) - xc[:2], axis=1)))
        gap = min(gap, float(dd[j]))
        if gap > FRAME_GUARD_M:
            raise ValueError(f"the anchor at {e_['edge_deg']:.0f} deg is {gap * 1e3:.0f} mm from the limb surface "
                             f"(over {FRAME_GUARD_M * 1e3:.0f} mm): the part and the wearer export are not in the "
                             "same frame")
        tv = seg[j, 1] - seg[j, 0]
        tv = tv / np.linalg.norm(tv)
        ej = np.array([-np.sin(lseg_a[j]), np.cos(lseg_a[j])])
        if np.dot(tv, ej) * e_["sign"] < 0:
            tv = -tv
        runin += gap
        ref = width * e_["thickness_m"]
        out_ends.append({"edge_deg": e_["edge_deg"], "facets": m, "direction": np.array([tv[0], tv[1], 0.0]),
                         "anchor_area_m2": A, "band_end_face_area_m2": ref, "anchor_area_ratio": A / ref if ref > 0
                         else None, "anchor_centroid_m": [float(v) for v in xc], "run_in_m": gap})
    return {"ends": out_ends, "arc_m": arc, "run_in_m": runin, "L0_m": arc + runin,
            "limb_perimeter_m": float(sl.sum()), "free_share": arc / float(sl.sum()), "limb_centre_m": [float(v) for v in c]}


def strap_report(geo: dict, z: float, width: float, EA: float, T0: float, L0: float, T: float, active: bool,
                 stretch: float, length_from: str) -> dict:
    strain = T / EA if EA > 0 else 0.0
    out = {"z_m": z, "width_m": width, "EA_N": EA, "pretension_N": T0, "L0_m": L0, "length_from": length_from,
           "wrap": {"arc_m": geo["arc_m"], "run_in_m": geo["run_in_m"], "limb_perimeter_m": geo["limb_perimeter_m"],
                    "free_share": geo["free_share"]},
           "tension_N": T, "strain": strain, "active": active, "stretch_m": stretch,
           "force_on_part_N": [float(v) for v in T * sum(e_["direction"] for e_ in geo["ends"])],
           "anchors": [{"edge_deg": e_["edge_deg"], "anchor_area_m2": e_["anchor_area_m2"],
                        "band_end_face_area_m2": e_["band_end_face_area_m2"],
                        "anchor_area_ratio": e_["anchor_area_ratio"], "centroid_m": e_["anchor_centroid_m"],
                        "direction": [float(v) for v in e_["direction"]],
                        "displacement_along_strap_mm": e_.get("u_along_mm")} for e_ in geo["ends"]],
           "note": ("the strap force is a uniform traction over each anchor patch: the real slot or rivet is not "
                    "modelled, so the stress at the hardware is understated; frictionless on the skin, the tissue "
                    "under the strap and the buckle are rigid, the strap direction is fixed (small displacement)")}
    warn = []
    if strain > STRAP_STRAIN_WARN:
        warn.append(f"the strap at z {z * 1e3:.0f} mm is strained {strain:.1%} (over {STRAP_STRAIN_WARN:.0%}): "
                    "outside a linear EA for webbing")
    for e_ in geo["ends"]:
        r = e_["anchor_area_ratio"]
        if r is not None and r < ANCHOR_AREA_WARN:
            warn.append(f"anchor patch mostly removed at z {z * 1e3:.0f} mm, edge {e_['edge_deg']:.0f} deg: "
                        f"{r:.0%} of the band end face ({e_['anchor_area_m2'] * 1e6:.0f} of "
                        f"{e_['band_end_face_area_m2'] * 1e6:.0f} mm2): add the anchor regions to topology keep")
    if warn:
        out["warnings"] = warn
    return out


def strap_active_set(solve_with, k: np.ndarray, T0: np.ndarray, max_passes: int = 10):
    """Tension-only straps. solve_with(active mask) -> (u, gu) with gu[i] = g_i.u for every strap. T = T0 - k gu.
    Drops a strap whose T < 0, re-adds a dropped one that would be stretched (T > 0). Returns
    (u, T, active, passes); raises RuntimeError if the set does not settle in max_passes."""
    active = np.ones(len(k), dtype=bool)
    seen = set()
    for p in range(1, max_passes + 1):
        u, gu = solve_with(active)
        T = T0 - k * gu
        new = T > 0
        if np.array_equal(new, active):
            return u, np.where(active, T, 0.0), active, p
        key = tuple(new)
        if key in seen:
            raise RuntimeError(f"the strap active set cycles ({p} passes): {new.tolist()}")
        seen.add(tuple(active))
        active = new
    raise RuntimeError(f"the strap active set did not settle in {max_passes} passes")
