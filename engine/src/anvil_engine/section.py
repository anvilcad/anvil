"""Plane sections through a solved tet mesh (contract section 15)."""

from __future__ import annotations

import json
import struct

import numpy as np


def cut(p: np.ndarray, t: np.ndarray, origin, normal):
    """Marching tetrahedra. Returns (positions (n,3), triangles (m,3), edge pairs
    (n,2), weights (n,)): each cut point lies on mesh edge (a,b) at a + w (b - a)."""
    nrm = np.asarray(normal, dtype=float)
    ln = np.linalg.norm(nrm)
    if ln == 0:
        raise ValueError("plane normal is zero")
    nrm = nrm / ln
    d = (p.T - np.asarray(origin, dtype=float)) @ nrm
    d = np.where(d == 0.0, 1e-300, d)  # a vertex on the plane counts as above it
    tets = t.T
    pos = d[tets] > 0
    npos = pos.sum(axis=1)
    hit = np.nonzero((npos > 0) & (npos < 4))[0]
    key2idx: dict[tuple[int, int], int] = {}
    pairs: list[tuple[int, int]] = []
    tris: list[list[int]] = []

    def point(a, b):
        k = (a, b) if a < b else (b, a)
        i = key2idx.get(k)
        if i is None:
            i = len(pairs)
            key2idx[k] = i
            pairs.append(k)
        return i

    for e in hit:
        v = tets[e]
        up = [x for x, s in zip(v, pos[e]) if s]
        dn = [x for x, s in zip(v, pos[e]) if not s]
        if len(up) == 1 or len(dn) == 1:
            lone, rest = (up[0], dn) if len(up) == 1 else (dn[0], up)
            tris.append([point(lone, r) for r in rest])
        else:
            a, b = up
            c, dd = dn
            q = [point(a, c), point(a, dd), point(b, dd), point(b, c)]
            tris.append([q[0], q[1], q[2]])
            tris.append([q[0], q[2], q[3]])
    if not pairs:
        return np.zeros((0, 3)), np.zeros((0, 3), dtype=np.int64), np.zeros((0, 2), dtype=np.int64), np.zeros(0)
    pr = np.array(pairs, dtype=np.int64)
    da, db = d[pr[:, 0]], d[pr[:, 1]]
    w = da / (da - db)
    P = p[:, pr[:, 0]].T + w[:, None] * (p[:, pr[:, 1]] - p[:, pr[:, 0]]).T
    T = np.array(tris, dtype=np.int64)
    # orient every triangle along the plane normal
    nn = np.cross(P[T[:, 1]] - P[T[:, 0]], P[T[:, 2]] - P[T[:, 0]]) @ nrm
    flip = nn < 0
    T[flip] = T[flip][:, [0, 2, 1]]
    return P, T, pr, w


def section_blob(p, t, vals, origin, normal, time_index=None) -> bytes:
    """vals: (steps, nvertices, ncomp) in display units. Same layout as study.field."""
    P, T, pr, w = cut(p, t, origin, normal)
    V = vals if time_index is None else vals[[int(time_index)]]
    sec = V[:, pr[:, 0], :] + w[None, :, None] * (V[:, pr[:, 1], :] - V[:, pr[:, 0], :]) if len(pr) else \
        np.zeros((V.shape[0], 0, V.shape[2]))
    hdr = {"vertex_count": int(len(P)), "triangle_count": int(len(T)), "time_steps": int(sec.shape[0]),
           "components": int(V.shape[2])}
    js = json.dumps(hdr).encode()
    js += b" " * ((-(4 + len(js))) % 4)
    return (struct.pack("<I", len(js)) + js + P.astype("<f4").tobytes() + T.astype("<u4").tobytes()
            + sec.astype("<f4").tobytes())
