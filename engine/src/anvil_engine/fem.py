"""Weak-form assembly and solution for a compiled PDE (see lower.py).

Residual R(u) = const + sum_a C_a atom_a(u) + sum_k s_k div(F_k) = 0, tested
with v and integrated by parts on the div terms:

  int v.(const + C_a atom_a)  -  sum_k s_k int F_k : grad v  +  sum_k s_k oint (F_k.n) v  = 0

On a 'flux' boundary the given expression g(u) is n.(|s| F) for the single div
term s*div(F): for rho*cp*dt(T) = div(k*grad(T)) and for ... = k*laplacian(T)
alike it is k dT/dn, the rate *into* the body per area; on boundaries without a condition F.n = 0; on
'dirichlet' boundaries the dofs are fixed. Time: M dU/dt + K U + L(t) = 0,
theta scheme (backward Euler by default).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable

import numpy as np
import scipy.sparse as spa
import scipy.sparse.linalg as sla
import sympy as sp
from skfem import (Basis, BilinearForm, ElementTetP1, ElementTetP2, ElementVector, FacetBasis,
                   Functional, LinearForm)

from .expr import NotSupported, StudyError
from .lower import LF, NX, NY, NZ, T, XYZ, Compiled

ARGS = (*XYZ, T, NX, NY, NZ)


def _lam(e) -> Callable | float:
    e = sp.sympify(e)
    if not e.free_symbols:
        return float(e)
    f = sp.lambdify(ARGS, e, "numpy")
    return f


def _ev(c, w, t: float, n=None):
    if isinstance(c, float):
        return c
    x = w.x
    if n is None:
        nn = (0.0, 0.0, 0.0)
    else:
        nn = (n[0], n[1], n[2])
    r = c(x[0], x[1], x[2], t, *nn)
    return np.broadcast_to(r, x[0].shape) if np.ndim(r) < x[0].ndim else r


def _lam_arr(a: np.ndarray):
    out = np.empty(a.shape, dtype=object)
    for idx in np.ndindex(a.shape):
        out[idx] = _lam(a[idx])
    return out


def _sgn(s) -> float:
    """A flux condition prescribes n.(|a| F) for the term a*div(F), so the
    sign of the equation's arrangement does not leak into the boundary value."""
    if isinstance(s, float):
        return 1.0 if s >= 0 else -1.0
    raise NotSupported("a flux condition on a div() term whose factor varies in space or time")


def _nz(v) -> bool:
    return not (isinstance(v, float) and v == 0.0)


@dataclass
class BC:
    kind: str  # dirichlet | flux
    facets: np.ndarray
    g: LF | None = None  # flux: n.F expression; dirichlet: value expression (known)
    components: list[int] | None = None
    where: str = ""


@dataclass
class Problem:
    comp: Compiled
    mesh: Any
    bcs: list[BC]
    order: int = 1
    initial: LF | None = None
    t_end: float | None = None
    steps: int = 0
    theta: float = 1.0
    progress: Callable[[float, str], None] | None = None

    # filled by setup()
    basis: Any = None
    fbases: list = field(default_factory=list)


def _val(u, i, scalar):
    return u.value if scalar else u.value[i]


def _grad(u, i, j, scalar):
    return u.grad[j] if scalar else u.grad[i][j]


def _atom(u, key, scalar):
    if key[0] in ("u", "dt"):
        return _val(u, key[1], scalar)
    return _grad(u, key[1], key[2], scalar)


class Assembler:
    def __init__(self, P: Problem):
        self.P = P
        c = P.comp
        self.scalar = c.shape == ()
        e = ElementTetP2() if P.order == 2 else ElementTetP1()
        if not self.scalar:
            e = ElementVector(e)
        self.basis = Basis(P.mesh, e, intorder=2 * P.order)
        R = c.vol
        self.idx = list(np.ndindex(c.shape)) if c.shape else [()]
        # volume coefficient lambdas
        self.c0 = _lam_arr(R.const)
        self.cK = {k: _lam_arr(v) for k, v in R.coef.items() if k[0] != "dt"}
        self.cM = {k: _lam_arr(v) for k, v in R.coef.items() if k[0] == "dt"}
        self.divs = [(float(sp.sympify(s)) if not sp.sympify(s).free_symbols else _lam(s),
                      _lam_arr(F.const), {k: _lam_arr(v) for k, v in F.coef.items()}) for s, F in R.divs]
        flux_bcs = [b for b in P.bcs if b.kind == "flux"]
        if flux_bcs and len(self.divs) != 1:
            raise NotSupported(
                f"a flux boundary condition needs exactly one div(...) term in the equation (found {len(self.divs)})",
                where=flux_bcs[0].where)
        self.flux = []
        for b in flux_bcs:
            fb = FacetBasis(P.mesh, self.basis.elem, facets=b.facets, intorder=2 * P.order)
            self.flux.append((b, fb, _lam_arr(b.g.const), {k: _lam_arr(v) for k, v in b.g.coef.items()}))
        self.dir = [b for b in P.bcs if b.kind == "dirichlet"]
        self.time_dep = c.depends_t or any(
            any(v.has(T) for v in list(b.g.const.flat) + [q for cc in b.g.coef.values() for q in cc.flat])
            for b in P.bcs if b.g is not None)

    # ---------------------------------------------------------------- forms
    def stiffness(self, t: float):
        sc, idx = self.scalar, self.idx

        @BilinearForm
        def a(u, v, w):
            tot = 0.0
            for i in idx:
                vi = _val(v, i[0] if i else 0, sc)
                for k, C in self.cK.items():
                    ci = C[i]
                    if _nz(ci):
                        tot = tot + _ev(ci, w, t) * _atom(u, k, sc) * vi
            for s, F0, FC in self.divs:
                sv = s if isinstance(s, float) else _ev(s, w, t)
                for i in idx:
                    for j in range(3):
                        dv = _grad(v, i[0] if i else 0, j, sc)
                        for k, C in FC.items():
                            cij = C[i + (j,)]
                            if _nz(cij):
                                tot = tot - sv * _ev(cij, w, t) * _atom(u, k, sc) * dv
            return tot

        K = a.assemble(self.basis)
        for b, fb, g0, gC in self.flux:
            s = self.divs[0][0]

            @BilinearForm
            def ab(u, v, w, gC=gC, s=s):
                tot = 0.0
                sv = _sgn(s)
                for i in idx:
                    vi = _val(v, i[0] if i else 0, sc)
                    for k, C in gC.items():
                        if _nz(C[i]):
                            tot = tot + sv * _ev(C[i], w, t, w.n) * _atom(u, k, sc) * vi
                return tot

            K = K + ab.assemble(fb)
        return K.tocsr()

    def mass(self):
        if not self.cM:
            return None
        sc, idx = self.scalar, self.idx

        @BilinearForm
        def m(u, v, w):
            tot = 0.0
            for i in idx:
                vi = _val(v, i[0] if i else 0, sc)
                for k, C in self.cM.items():
                    if _nz(C[i]):
                        tot = tot + _ev(C[i], w, 0.0) * _val(u, k[1], sc) * vi
            return tot

        return m.assemble(self.basis).tocsr()

    def load(self, t: float) -> np.ndarray:
        sc, idx = self.scalar, self.idx

        @LinearForm
        def l(v, w):
            tot = 0.0 * w.x[0]
            for i in idx:
                vi = _val(v, i[0] if i else 0, sc)
                if _nz(self.c0[i]):
                    tot = tot + _ev(self.c0[i], w, t) * vi
            for s, F0, FC in self.divs:
                sv = s if isinstance(s, float) else _ev(s, w, t)
                for i in idx:
                    for j in range(3):
                        if _nz(F0[i + (j,)]):
                            tot = tot - sv * _ev(F0[i + (j,)], w, t) * _grad(v, i[0] if i else 0, j, sc)
            return tot

        L = l.assemble(self.basis)
        for b, fb, g0, gC in self.flux:
            s = self.divs[0][0]

            @LinearForm
            def lb(v, w, g0=g0, s=s):
                tot = 0.0 * w.x[0]
                sv = _sgn(s)
                for i in idx:
                    if _nz(g0[i]):
                        tot = tot + sv * _ev(g0[i], w, t, w.n) * _val(v, i[0] if i else 0, sc)
                return tot

            L = L + lb.assemble(fb)
        return L

    # ---------------------------------------------------------------- dirichlet
    def dirichlet(self, t: float):
        """(dof indices, values) of all fixed dofs at time t."""
        D_all, X_all = [], []
        locs = self.basis.doflocs
        for b in self.dir:
            dofs = self.basis.get_dofs(facets=b.facets)
            comps = range(1 if self.scalar else 3)
            if b.components is not None:
                comps = b.components
            for c in comps:
                d = dofs.all() if self.scalar else dofs.all([f"u^{c + 1}"])
                g = b.g.const[()] if b.g.const.shape == () else b.g.const[c]
                f = _lam(g)
                if isinstance(f, float):
                    vals = np.full(len(d), f)
                else:
                    x = locs[:, d]
                    vals = np.broadcast_to(f(x[0], x[1], x[2], t, 0, 0, 0), (len(d),)).astype(float)
                D_all.append(d)
                X_all.append(vals)
        if not D_all:
            return np.zeros(0, dtype=np.int64), np.zeros(0)
        D = np.concatenate(D_all)
        X = np.concatenate(X_all)
        # later conditions win on shared dofs (edges between two faces)
        _, last = np.unique(D[::-1], return_index=True)
        keep = len(D) - 1 - last
        return D[keep], X[keep]

    def initial_dofs(self, init: LF | None) -> np.ndarray:
        N = self.basis.N
        if init is None:
            return np.zeros(N)
        locs = self.basis.doflocs
        out = np.zeros(N)
        if self.scalar:
            f = _lam(init.const[()])
            out[:] = f if isinstance(f, float) else np.broadcast_to(f(locs[0], locs[1], locs[2], 0.0, 0, 0, 0), (N,))
            return out
        alld = self.basis.get_dofs(elements=True) if False else None
        for c in range(3):
            g = init.const[()] if init.const.shape == () else init.const[c]
            f = _lam(g)
            d = self._comp_dofs(c)
            out[d] = f if isinstance(f, float) else np.broadcast_to(f(locs[0, d], locs[1, d], locs[2, d], 0.0, 0, 0, 0), (len(d),))
        return out

    def _comp_dofs(self, c: int) -> np.ndarray:
        # vector element dofs interleave components; verified against named dofs on boundary
        return np.arange(c, self.basis.N, 3)


def _solve(A, b):
    if A.shape[0] == 0:
        return np.zeros(0)
    return sla.spsolve(A.tocsc(), b)


@dataclass
class Solution:
    asm: Assembler
    times: list[float]
    U: list[np.ndarray]  # dof vectors per saved time


def solve(P: Problem) -> Solution:
    asm = Assembler(P)
    N = asm.basis.N
    prog = P.progress or (lambda f, m: None)
    if not P.comp.has_dt:
        prog(0.1, "assembling")
        K = asm.stiffness(0.0)
        L = asm.load(0.0)
        D, xD = asm.dirichlet(0.0)
        U = np.zeros(N)
        U[D] = xD
        I = np.setdiff1d(np.arange(N), D)
        prog(0.4, f"solving {len(I)} unknowns")
        rhs = -L[I] - K[I][:, D] @ xD
        U[I] = _solve(K[I][:, I], rhs)
        if not np.all(np.isfinite(U)):
            raise StudyError("linear solve produced non-finite values (singular system: missing boundary condition?)",
                             kind="solver")
        return Solution(asm, [0.0], [U])
    if P.t_end is None or P.steps <= 0:
        raise StudyError("equation has dt() but the study has no time block {end, steps}")
    M = asm.mass()
    dt = P.t_end / P.steps
    th = P.theta
    U = asm.initial_dofs(P.initial)
    D, xD = asm.dirichlet(0.0)
    U[D] = xD
    times, Us = [0.0], [U.copy()]
    K = asm.stiffness(0.0)
    L_old = asm.load(0.0)
    lu = None
    I = None
    for n in range(1, P.steps + 1):
        t = n * dt
        if asm.time_dep:
            K_new = asm.stiffness(t)
            L_new = asm.load(t)
        else:
            K_new, L_new = K, L_old
        A = M / dt + th * K_new
        rhs = (M / dt - (1 - th) * K) @ U - th * L_new - (1 - th) * L_old
        D, xD = asm.dirichlet(t)
        Inew = np.setdiff1d(np.arange(N), D)
        if lu is None or asm.time_dep or I is None or len(Inew) != len(I) or np.any(Inew != I):
            I = Inew
            AII = A[I][:, I].tocsc()
            lu = sla.splu(AII) if AII.shape[0] else None
            AID = A[I][:, D]
        Un = np.zeros(N)
        Un[D] = xD
        if lu is not None:
            Un[I] = lu.solve(rhs[I] - AID @ xD)
        U = Un
        if not np.all(np.isfinite(U)):
            raise StudyError(f"time step {n} produced non-finite values", kind="solver")
        K, L_old = K_new, L_new
        times.append(t)
        Us.append(U.copy())
        if n % max(1, P.steps // 20) == 0:
            prog(0.1 + 0.8 * n / P.steps, f"step {n}/{P.steps}")
    return Solution(asm, times, Us)


# ---------------------------------------------------------------- post-processing

def surface(mesh) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """(vertex ids into mesh.p, triangles in local numbering (outward), facet ids)."""
    bf = mesh.boundary_facets()
    tri = mesh.facets[:, bf].T.copy()
    # orient outward: compare with the owning tet's opposite vertex
    t2 = mesh.f2t[0, bf]
    p = mesh.p
    a, b, c = p[:, tri[:, 0]], p[:, tri[:, 1]], p[:, tri[:, 2]]
    nrm = np.cross((b - a).T, (c - a).T)
    cen = p[:, mesh.t[:, t2]].mean(axis=1)
    inward = np.einsum("ij,ij->i", nrm, (cen - a).T) > 0
    tri[inward] = tri[inward][:, [0, 2, 1]]
    verts, inv = np.unique(tri, return_inverse=True)
    return verts, inv.reshape(-1, 3), bf


def vertex_values(asm: Assembler, U: np.ndarray, verts: np.ndarray) -> np.ndarray:
    """(n_verts, ncomp) values at mesh vertices."""
    nd = asm.basis.nodal_dofs  # (ncomp, nvertices) -- vertex dofs
    vals = U[nd[:, verts]]
    return vals.T


def flux_through(asm: Assembler, U: np.ndarray, facets: np.ndarray, t: float) -> np.ndarray:
    """sum_k s_k oint F_k(u).n over facets, per residual component (from the solution)."""
    sc, idx = asm.scalar, asm.idx
    fb = FacetBasis(asm.P.mesh, asm.basis.elem, facets=facets, intorder=2 * asm.P.order)
    uh = fb.interpolate(U)
    out = []
    for i in idx:
        @Functional
        def f(w, i=i):
            tot = 0.0 * w.x[0]
            for s, F0, FC in asm.divs:
                sv = s if isinstance(s, float) else _ev(s, w, t)
                for j in range(3):
                    Fij = _ev(F0[i + (j,)], w, t) if _nz(F0[i + (j,)]) else 0.0
                    for k, C in FC.items():
                        if _nz(C[i + (j,)]):
                            Fij = Fij + _ev(C[i + (j,)], w, t) * _atom(w["u"], k, sc)
                    tot = tot + sv * Fij * w.n[j]
            return tot

        out.append(f.assemble(fb, u=uh))
    return np.array(out)


def bc_flux(asm: Assembler, U: np.ndarray, t: float) -> np.ndarray:
    """sum over flux BCs of s oint g(u), per component."""
    sc, idx = asm.scalar, asm.idx
    tot = np.zeros(len(idx))
    for b, fb, g0, gC in asm.flux:
        s = asm.divs[0][0]
        uh = fb.interpolate(U)
        for ii, i in enumerate(idx):
            @Functional
            def f(w, i=i):
                sv = s if isinstance(s, float) else _ev(s, w, t, w.n)
                r = (_ev(g0[i], w, t, w.n) if _nz(g0[i]) else 0.0) + 0.0 * w.x[0]
                for k, C in gC.items():
                    if _nz(C[i]):
                        r = r + _ev(C[i], w, t, w.n) * _atom(w["u"], k, sc)
                return sv * r

            tot[ii] += f.assemble(fb, u=uh)
    return tot


def volume_terms(asm: Assembler, U: np.ndarray, t: float, which: str) -> np.ndarray:
    """int (const + sum C_a atom_a) dV per component; which = 'K' (non-dt) or 'M' (dt coefficients applied to u)."""
    sc, idx = asm.scalar, asm.idx
    uh = asm.basis.interpolate(U)
    out = []
    for i in idx:
        @Functional
        def f(w, i=i):
            r = 0.0 * w.x[0]
            if which == "K":
                if _nz(asm.c0[i]):
                    r = r + _ev(asm.c0[i], w, t)
                for k, C in asm.cK.items():
                    if _nz(C[i]):
                        r = r + _ev(C[i], w, t) * _atom(w["u"], k, sc)
            else:
                for k, C in asm.cM.items():
                    if _nz(C[i]):
                        r = r + _ev(C[i], w, t) * _val(w["u"], k[1], sc)
            return r

        out.append(f.assemble(asm.basis, u=uh))
    return np.array(out)


def bc_flux_one(asm: Assembler, k: int, U: np.ndarray, t: float) -> np.ndarray:
    """s oint g(u) over the k-th flux boundary condition, per component."""
    sc, idx = asm.scalar, asm.idx
    b, fb, g0, gC = asm.flux[k]
    s = asm.divs[0][0]
    uh = fb.interpolate(U)
    out = []
    for i in idx:
        @Functional
        def f(w, i=i):
            sv = _sgn(s)
            r = (_ev(g0[i], w, t, w.n) if _nz(g0[i]) else 0.0) + 0.0 * w.x[0]
            for kk, C in gC.items():
                if _nz(C[i]):
                    r = r + _ev(C[i], w, t, w.n) * _atom(w["u"], kk, sc)
            return sv * r

        out.append(f.assemble(fb, u=uh))
    return np.array(out)
