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
