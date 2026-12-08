"""Weak-form assembly and solution for compiled PDEs (see lower.py).

On each part (sub-domain) the residual is

  R(u) = const + sum_a C_a atom_a(u) + sum_k s_k div(F_k) = 0,

tested with v and integrated by parts on the div terms:

  int v.(const + C_a atom_a)  -  sum_k s_k int F_k : grad v  +  sum_k s_k oint (F_k.n) v  = 0

Parts are assembled on their own tets (each with its own material
coefficients) into one global system on a conformal mesh, so the flux is
continuous across touching parts (perfect contact) without any interface
term. On a 'flux' boundary the given g(u) is n.(|s| F) for that part's single
div term: k dT/dn for both div(k*grad(T)) and k*laplacian(T), the rate *into*
the body per area. Faces without a condition get F.n = 0; 'dirichlet' fixes
dofs. Time: M dU/dt + K U + L(t) = 0, theta scheme (backward Euler default).

Coefficients may depend on already-solved fields (coupling): those enter as
extra lambdify arguments, interpolated at the quadrature points of whichever
basis is being assembled.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable

import os

import numpy as np
import scipy.sparse.linalg as sla
import sympy as sp
from skfem import (Basis, BilinearForm, ElementTetN0, ElementTetP1, ElementTetP2, ElementVector, FacetBasis,
                   Functional, LinearForm)

from . import solver as LS
from .expr import NotSupported, StudyError
from .lower import LF, NX, NY, NZ, T, XYZ, Compiled, field_symbols, state_symbols  # noqa: F401

BASE_ARGS = (*XYZ, T, NX, NY, NZ)


# ------------------------------------------------------------------ known fields

@dataclass
class KnownField:
    """A field solved by an earlier equation, used as a coefficient."""
    name: str
    elem: Any
    ncomp: int
    times: list[float]
    U: list[np.ndarray]
    value_syms: list
    grad_syms: list  # [comp][j]
    active: np.ndarray | None = None  # bool per tet: where the field lives (zero elsewhere)

    def at(self, k) -> np.ndarray:
        """Values at step k; a fractional k (a cut-back plasticity increment between two grid times)
        interpolates linearly between the neighbouring steps."""
        if isinstance(k, (int, np.integer)) or float(k).is_integer():
            return self.U[min(int(k), len(self.U) - 1)]
        i = min(int(np.floor(k)), len(self.U) - 2)
        a = float(k) - i
        return (1.0 - a) * self.U[i] + a * self.U[i + 1]


class Ctx:
    """Argument symbols and per-basis values of everything a coefficient may read."""

    def __init__(self, known: list[KnownField], mesh, state_ncomp: int | None = None):
        self.known = known
        self.mesh = mesh
        self.syms = list(BASE_ARGS)
        for kf in known:
            self.syms += kf.value_syms + [g for row in kf.grad_syms for g in row]
        self.tindex = 0
        self._cache: dict = {}
        # nonlinear problems: the current iterate is an argument of every coefficient
        self.state_ncomp = state_ncomp
        self.U = self.U_old = None
        self.dt = None
        if state_ncomp:
            Us, Gs, Ds = state_symbols(state_ncomp)
            self.syms += Us + [g for row in Gs for g in row] + Ds

    def set_state(self, U, U_old=None, dt=None, U_old2=None):
        self.U, self.U_old, self.dt, self.U_old2 = U, U_old, dt, U_old2

    def _state_vals(self, basis) -> list:
        nc = self.state_ncomp
        d = basis.interpolate(self.U)
        val = [d.value] if nc == 1 else [d.value[i] for i in range(nc)]
        grd = [d.grad[j] for j in range(3)] if nc == 1 else [d.grad[i][j] for i in range(nc) for j in range(3)]
        if self.U_old is not None and self.dt:
            do = basis.interpolate(self.U_old)
            ov = [do.value] if nc == 1 else [do.value[i] for i in range(nc)]
            if getattr(self, "U_old2", None) is not None:
                # BDF2: (3 U_n - 4 U_{n-1} + U_{n-2}) / (2 dt)
                do2 = basis.interpolate(self.U_old2)
                o2 = [do2.value] if nc == 1 else [do2.value[i] for i in range(nc)]
                dts = [(1.5 * a - 2.0 * b + 0.5 * c) / self.dt for a, b, c in zip(val, ov, o2)]
            else:
                dts = [(a - b) / self.dt for a, b in zip(val, ov)]
        else:
            dts = [0.0 * v for v in val]
        return val + grd + dts

    def lam(self, e):
        e = sp.sympify(e)
        if not e.free_symbols:
            return complex(e) if e.has(sp.I) else float(e)
        return sp.lambdify(self.syms, e, "numpy")

    def extra(self, w, basis, cache: bool = True) -> list:
        st = self._state_vals(basis) if self.state_ncomp else []
        return self._known_vals(basis, cache) + st

    def forget(self, tindex: int):
        """Drop cached known-field values of one step: a coupled partner's
        values at that step changed (within-step Picard iteration)."""
        for k in [k for k in self._cache if k[1] == tindex]:
            del self._cache[k]

    def _known_vals(self, basis, cache: bool = True) -> list:
        if not self.known:
            return []
        # keep the basis alive in the cache: a freed temporary basis could
        # otherwise hand its id() to a new one and get stale values. A chunk basis (assembly in element chunks)
        # is not cached at all: caching would keep every chunk alive, the memory chunking exists to save
        key = (id(basis), self.tindex)
        if cache and key in self._cache and self._cache[key][0] is basis:
            return self._cache[key][1]
        if True:
            vals = []
            for kf in self.known:
                if isinstance(basis, FacetBasis):
                    kb = FacetBasis(self.mesh, kf.elem, facets=basis.find, quadrature=basis.quadrature)
                else:
                    kb = Basis(self.mesh, kf.elem, elements=basis.tind, quadrature=basis.quadrature)
                d = kb.interpolate(kf.at(self.tindex))
                if kf.ncomp == 1:
                    vv = [d.value] + [d.grad[j] for j in range(3)]
                else:
                    vv = [d.value[i] for i in range(kf.ncomp)] + \
                         [d.grad[i][j] for i in range(kf.ncomp) for j in range(3)]
                if kf.active is not None:
                    # outside its own parts the field is zero, value and gradient alike
                    tets = basis.tind if not isinstance(basis, FacetBasis) else self.mesh.f2t[0, basis.find]
                    m = kf.active[tets][:, None].astype(float)
                    vv = [a * m for a in vv]
                vals += vv
            if cache:
                self._cache[key] = (basis, vals)
        return vals


class _Memo:
    """Coefficient values per assembly: skfem calls a form once per pair of
    local basis functions (900 times per element for P2 vectors), and the
    coefficients only depend on the quadrature points, not on the pair."""

    def __init__(self):
        self.d: dict = {}

    def ev(self, c, w, t, n=None, ex=()):
        if isinstance(c, (float, complex)):
            return c
        k = id(c)
        v = self.d.get(k)
        if v is None:
            v = _ev(c, w, t, n, ex)
            self.d[k] = v
        return v


def _ev(c, w, t: float, n=None, ex=()):
    if isinstance(c, (float, complex)):
        return c
    x = w.x
    nn = (0.0, 0.0, 0.0) if n is None else (n[0], n[1], n[2])
    r = c(x[0], x[1], x[2], t, *nn, *ex)
    return np.broadcast_to(r, x[0].shape) if np.ndim(r) < x[0].ndim else r


def _sgn(s) -> float:
    """A flux condition prescribes n.(|a| F) for the term a*div(F), so the
    sign of the equation's arrangement does not leak into the boundary value."""
    if isinstance(s, float):
        return 1.0 if s >= 0 else -1.0
    raise NotSupported("a flux condition on a div() term whose factor varies in space or time")


def _nz(v) -> bool:
    return not (isinstance(v, (float, complex)) and v == 0)


def _val(u, i, scalar):
    return u.value if scalar else u.value[i]


def _grad(u, i, j, scalar):
    return u.grad[j] if scalar else u.grad[i][j]


def _atom(u, key, scalar):
    if key[0] in ("u", "dt"):
        return _val(u, key[1], scalar)
    if key[0] == "c":
        return u.curl[key[1]]
    return _grad(u, key[1], key[2], scalar)


def _lf_exprs(lf) -> list:
    out = list(lf.const.flat) + [v for c in lf.coef.values() for v in c.flat]
    for item in getattr(lf, "divs", []):
        out += [item[0]] + _lf_exprs(item[1])
    return out


def _has_imag(P) -> bool:
    """A complex problem: any coefficient carries the imaginary unit j."""
    ex = []
    for s_ in P.subs:
        ex += _lf_exprs(s_.comp.vol)
    for b in P.bcs:
        if b.g is not None:
            ex += _lf_exprs(b.g)
    for c in getattr(P, "contacts", []):
        ex += _lf_exprs(c[1]) + _lf_exprs(c[2])
    return any(sp.sympify(v).has(sp.I) for v in ex)


def _as_nonlinear_bc(g: LF, ncomp: int) -> LF:
    U, _G, _D = state_symbols(ncomp)
    out = np.empty(g.const.shape, dtype=object)
    for idx in np.ndindex(g.const.shape):
        out[idx] = g.const[idx] + sum((c[idx] * U[k[1]] for k, c in g.coef.items()), sp.Integer(0))
    r = LF(g.shape, out, dict(g.coef))
    r.nonlinear = True
    return r


def _map_arr(a, f):
    out = np.empty(a.shape, dtype=object)
    for idx in np.ndindex(a.shape):
        out[idx] = f(a[idx])
    return out


# ------------------------------------------------------------------ problem

@dataclass
class Sub:
    part: str
    comp: Compiled
    elements: np.ndarray


@dataclass
class BC:
    kind: str  # dirichlet | flux
    facets: np.ndarray
    g: LF | None = None
    components: list[int] | None = None
    where: str = ""
    sub: int = 0  # which part's div term the flux belongs to


@dataclass
class Problem:
    subs: list[Sub]
    mesh: Any
    bcs: list[BC]
    order: int = 1
    initial: LF | None = None
    t_end: float | None = None
    steps: int = 0
    theta: float = 1.0
    progress: Callable[[float, str], None] | None = None
    known: list[KnownField] = field(default_factory=list)
    rigid: bool = False  # remove the 6 rigid-body modes of an unsupported vector field
    contacts: list = field(default_factory=list)  # (Contact, g on side A, g on side B, where)
    newton_tol: float = 1e-8
    newton_max_iter: int = 30
    guess: LF | None = None  # starting iterate of a steady nonlinear solve
    mesh_h: float | None = None  # for the "mesh size that would fit" in budget errors
    space: str = "h1"  # h1 | hcurl
    time_scheme: str = "be"  # be (theta scheme, theta=1 by default) | bdf2
    times: Any = None  # explicit time grid (segmented, section 35); default: uniform t_end/steps
    # r106 straps (contract 39.3): [{"ends": [(facets, direction (3,)), ...], "k": EA/L0, "T0": pretension}]
    straps: list = field(default_factory=list)

    @property
    def comp(self) -> Compiled:
        return self.subs[0].comp


def _as_nonlinear(R: LF, ncomp: int) -> LF:
    """Rewrite a linear form (const + coef.atoms) as a residual integrand of
    state symbols with its Jacobian, the representation a Newton solve uses."""
    U, G, D = state_symbols(ncomp)

    def sym(k):
        return U[k[1]] if k[0] == "u" else D[k[1]] if k[0] == "dt" else G[k[1]][k[2]]

    def full(lf):
        out = np.empty(lf.const.shape, dtype=object)
        for idx in np.ndindex(lf.const.shape):
            out[idx] = lf.const[idx] + sum((c[idx] * sym(k) for k, c in lf.coef.items()), sp.Integer(0))
        return out

    divs = [(s_, LF(F.shape, full(F), dict(F.coef))) for s_, F in R.divs]
    return LF(R.shape, full(R), dict(R.coef), divs)


class SubForms:
    def __init__(self, sub: Sub, elem, mesh, ctx: Ctx, intorder: int, nonlinear: bool = False, whole=None):
        self.sub = sub
        # a skfem Basis stores every shape function at every quadrature point
        # (P2 vector, 25k tets, 11 points: ~790 MB); a part that is the whole
        # mesh reuses the global one instead of building a second
        if whole is not None and len(sub.elements) == mesh.nelements:
            self.basis = whole
        else:
            self.basis = Basis(mesh, elem, elements=sub.elements, intorder=intorder)
        R = sub.comp.vol
        if nonlinear and not sub.comp.nonlinear:
            R = _as_nonlinear(R, sub.comp.ncomp)
        lam = lambda a: _map_arr(a, ctx.lam)
        self.c0 = lam(R.const)
        self.cK = {k: lam(v) for k, v in R.coef.items() if k[0] != "dt"}
        self.cM = {k: lam(v) for k, v in R.coef.items() if k[0] == "dt"}
        self.divs = []
        for s, F in R.divs:
            ss = sp.sympify(s)
            self.divs.append((float(ss) if not ss.free_symbols else ctx.lam(ss), lam(F.const),
                              {k: lam(v) for k, v in F.coef.items()}))
        self.curls = []
        for s, F in getattr(R, "curls", []):
            ss = sp.sympify(s)
            self.curls.append((ctx.lam(ss) if ss.free_symbols or ss.has(sp.I) else float(ss), lam(F.const),
                               {k: lam(v) for k, v in F.coef.items()}))


ASSEMBLY_CHUNK = 4000  # elements per chunk for the volume stiffness of a large sub-domain (memory)


class Assembler:
    def __init__(self, P: Problem):
        self.P = P
        c = P.comp
        self.scalar = c.shape == ()
        for s in P.subs:
            if s.comp.shape != c.shape:
                raise StudyError("the equation has different shapes on different parts")
        self.hcurl = P.space == "hcurl"
        if self.hcurl:
            e = ElementTetN0()  # lowest-order Nedelec: dofs are edge tangential integrals
        else:
            e = ElementTetP2() if P.order == 2 else ElementTetP1()
            if not self.scalar:
                e = ElementVector(e)
        self.elem = e
        # quadrature: stiffness of degree-p elements has degree 2(p-1) integrands,
        # exact at order 2 for p <= 2 with constant coefficients; the mass matrix
        # needs 2p. Fewer points is also far less memory per Basis.
        self.intorder = 2 * P.order if c.has_dt else max(2, 2 * P.order - 2)
        self.dtype = np.complex128 if _has_imag(P) else np.float64
        self.basis = Basis(P.mesh, e, intorder=self.intorder)
        self.idx = list(np.ndindex(c.shape)) if c.shape else [()]
        self.nonlinear = any(s.comp.nonlinear for s in P.subs) or any(
            getattr(b.g, "nonlinear", False) for b in P.bcs if b.kind == "flux")
        if self.nonlinear and P.contacts:
            raise NotSupported("contact interfaces in a nonlinear problem")
        self.ctx = Ctx(P.known, P.mesh, c.ncomp if self.nonlinear else None)
        self.subs = [SubForms(s, e, P.mesh, self.ctx, self.intorder, self.nonlinear, self.basis) for s in P.subs]
        self.flux = []
        for b in [b for b in P.bcs if b.kind == "flux"]:
            if self.nonlinear and not getattr(b.g, "nonlinear", False):
                b = BC(b.kind, b.facets, _as_nonlinear_bc(b.g, c.ncomp), b.components, b.where, b.sub)
            sf = self.subs[b.sub]
            if len(sf.divs) != 1:
                raise NotSupported(
                    f"a flux boundary condition needs exactly one div(...) term in the equation (found {len(sf.divs)})",
                    where=b.where)
            fb = FacetBasis(P.mesh, e, facets=b.facets, intorder=self.intorder)
            self.flux.append((b, fb, _map_arr(b.g.const, self.ctx.lam),
                              {k: _map_arr(v, self.ctx.lam) for k, v in b.g.coef.items()}, sf.divs[0][0]))
        # interface contact: each side gets sgn(s_side) * oint g(u_side, u_other) v_side
        self.contact = []
        names = [sf.sub.part for sf in self.subs]
        for c, ga, gb, where in P.contacts:
            for (part, facets, ofacets, g) in ((c.part_a, c.facets_a, c.facets_b, ga), (c.part_b, c.facets_b, c.facets_a, gb)):
                sf = self.subs[names.index(part)]
                if len(sf.divs) != 1:
                    raise NotSupported("an interface condition needs exactly one div(...) term", where=where)
                fb = FacetBasis(P.mesh, e, facets=facets, intorder=self.intorder)
                fo = FacetBasis(P.mesh, e, facets=ofacets, quadrature=fb.quadrature)
                self.contact.append((fb, fo, _map_arr(g.const, self.ctx.lam),
                                     {k: _map_arr(v, self.ctx.lam) for k, v in g.coef.items()}, sf.divs[0][0], where))
        self.dir = [b for b in P.bcs if b.kind == "dirichlet"]
        # a field on a subset of a shared mesh: dofs no own tet touches are zero
        own = np.concatenate([s_.elements for s_ in P.subs])
        self.active_tets = own
        if len(own) < P.mesh.nelements:
            used = np.unique(self.basis.element_dofs[:, own])
            self.inactive = np.setdiff1d(np.arange(self.basis.N), used)
        else:
            self.inactive = np.zeros(0, dtype=np.int64)
        self.time_dep = any(s.comp.depends_t for s in P.subs) or any(
            any(v.has(T) for v in list(b.g.const.flat) + [q for cc in b.g.coef.values() for q in cc.flat])
            for b in P.bcs if b.g is not None)
        self.field_dep = bool(P.known)
        self.slog = LS.SolveLog()
        # does the stiffness read a known field? (thermal stress: no, only the load does)
        ksyms = set(self.ctx.syms[len(BASE_ARGS):])
        def reads(expr_arr):
            return any(sp.sympify(v).free_symbols & ksyms for v in np.asarray(expr_arr, dtype=object).flat)
        self.K_reads_fields = any(
            any(reads(c) for c in s_.comp.vol.coef.values()) or
            any(reads(c) for _s, F in s_.comp.vol.divs for c in F.coef.values())
            for s_ in P.subs) or any(reads(c) for b in P.bcs if b.g is not None for c in b.g.coef.values())

    @property
    def divs(self):
        return self.subs[0].divs

    # ---------------------------------------------------------------- forms
    def stiffness(self, t: float):
        sc, idx, ctx = self.scalar, self.idx, self.ctx
        K = None
        for sf in self.subs:
            # assembled in element chunks above ASSEMBLY_CHUNK elements (profiled 2026-11-26: skfem's COO assembly
            # of a P2-vector operator was a ~42 kB/element transient, the largest set-up peak of a topology solve
            # and of every large solve); each chunk basis is freed after use. Small sub-domains assemble whole,
            # exactly as before.
            nel_sf = int(sf.basis.nelems)
            if self.hcurl or nel_sf <= ASSEMBLY_CHUNK:
                parts = [(sf.basis, True)]
            else:
                tind = sf.basis.tind
                tind = np.arange(self.P.mesh.nelements) if np.ndim(tind) == 0 else np.asarray(tind)  # whole mesh: a slice
                parts = ((Basis(self.P.mesh, self.elem, elements=tind[c0:c0 + ASSEMBLY_CHUNK],
                                quadrature=sf.basis.quadrature), False) for c0 in range(0, nel_sf, ASSEMBLY_CHUNK))
            for basis_, whole in parts:
                memo = _Memo()
                ex_box: list = []

                @BilinearForm(dtype=self.dtype)
                def a(u, v, w, sf=sf, memo=memo, ex_box=ex_box, basis_=basis_, whole=whole):
                    if not ex_box:
                        ex_box.append(ctx.extra(w, basis_, cache=whole))
                    ex = ex_box[0]
                    E = memo.ev
                    tot = 0.0
                    for i in idx:
                        vi = _val(v, i[0] if i else 0, sc)
                        for k, C in sf.cK.items():
                            if _nz(C[i]):
                                tot = tot + E(C[i], w, t, None, ex) * _atom(u, k, sc) * vi
                    for s, F0, FC in sf.divs:
                        sv = s if isinstance(s, float) else E(s, w, t, None, ex)
                        for i in idx:
                            for j in range(3):
                                dv = _grad(v, i[0] if i else 0, j, sc)
                                for k, C in FC.items():
                                    cij = C[i + (j,)]
                                    if _nz(cij):
                                        tot = tot - sv * E(cij, w, t, None, ex) * _atom(u, k, sc) * dv
                    # s*curl(F): int v.curl F = int F.curl v (+ n x F on the boundary, natural = 0)
                    for s, F0, FC in sf.curls:
                        sv = s if isinstance(s, (float, complex)) else E(s, w, t, None, ex)
                        for i in range(3):
                            cv = v.curl[i]
                            for k, C in FC.items():
                                if _nz(C[i]):
                                    tot = tot + sv * E(C[i], w, t, None, ex) * _atom(u, k, sc) * cv
                    return tot

                Ks = a.assemble(basis_)
                K = Ks if K is None else K + Ks
                del basis_
        if self.hcurl:
            K = K + self._gauge(K)
        for b, fb, g0, gC, s in self.flux:
            memo = _Memo()

            @BilinearForm(dtype=self.dtype)
            def ab(u, v, w, gC=gC, s=s, fb=fb, memo=memo):
                ex = ctx.extra(w, fb)
                tot = 0.0
                sv = _sgn(s)
                for i in idx:
                    vi = _val(v, i[0] if i else 0, sc)
                    for k, C in gC.items():
                        if _nz(C[i]):
                            tot = tot + sv * memo.ev(C[i], w, t, w.n, ex) * _atom(u, k, sc) * vi
                return tot

            K = K + ab.assemble(fb)
        for fb, fo, g0, gC, s, _w in self.contact:
            for side, ub in (("u", fb), ("o", fo)):
                C_side = {k: C for k, C in gC.items() if k[0] == side}
                if not C_side:
                    continue

                @BilinearForm(dtype=self.dtype)
                def ac(u, v, w, C_side=C_side, s=s, fb=fb):
                    ex = ctx.extra(w, fb)
                    tot = 0.0
                    for i in idx:
                        vi = _val(v, i[0] if i else 0, sc)
                        for k, C in C_side.items():
                            if _nz(C[i]):
                                tot = tot + _sgn(s) * _ev(C[i], w, t, w.n, ex) * _val(u, k[1], sc) * vi
                    return tot

                K = K + ac.assemble(ub, fb)
        return K.tocsr()

    def _gauge(self, Kcc):
        """The curl-curl operator is singular on gradients; eps*int A.v removes
        that null space. eps = 1e-8 x (curl-curl / mass diagonal scale), kept
        and reported (section 25)."""
        if getattr(self, "_Mh", None) is None:
            @BilinearForm(dtype=self.dtype)
            def mh(u, v, w):
                return u.value[0] * v.value[0] + u.value[1] * v.value[1] + u.value[2] * v.value[2]

            self._Mh = mh.assemble(self.basis).tocsr()
            dk = float(np.abs(Kcc.diagonal()).mean())
            dm = float(np.abs(self._Mh.diagonal()).mean())
            import os

            # ANVIL_GAUGE_FACTOR: a test knob to show curl(A) does not depend on eps
            fac = float(os.environ.get("ANVIL_GAUGE_FACTOR", 1e-8))
            self.gauge_eps = fac * dk / max(dm, 1e-300)
        return self.gauge_eps * self._Mh

    def mass(self):
        if not any(sf.cM for sf in self.subs):
            return None
        sc, idx, ctx = self.scalar, self.idx, self.ctx
        M = None
        for sf in self.subs:
            if not sf.cM:
                continue

            memo = _Memo()

            @BilinearForm(dtype=self.dtype)
            def m(u, v, w, sf=sf, memo=memo):
                ex = ctx.extra(w, sf.basis)
                tot = 0.0
                for i in idx:
                    vi = _val(v, i[0] if i else 0, sc)
                    for k, C in sf.cM.items():
                        if _nz(C[i]):
                            tot = tot + memo.ev(C[i], w, 0.0, None, ex) * _val(u, k[1], sc) * vi
                return tot

            Ms = m.assemble(sf.basis)
            M = Ms if M is None else M + Ms
        return M.tocsr()

    def load(self, t: float, only=None) -> np.ndarray:
        """Linear problems: the residual at u = 0. Nonlinear: the residual at the
        state set in ctx. only='vol' or ('flux', k) restricts the terms."""
        sc, idx, ctx = self.scalar, self.idx, self.ctx
        L = np.zeros(self.basis.N, dtype=self.dtype)
        for sf in (self.subs if only in (None, "vol") else []):
            memo = _Memo()

            @LinearForm(dtype=self.dtype)
            def l(v, w, sf=sf, memo=memo):
                ex = ctx.extra(w, sf.basis)
                E = memo.ev
                tot = 0.0 * w.x[0]
                for i in idx:
                    vi = _val(v, i[0] if i else 0, sc)
                    if _nz(sf.c0[i]):
                        tot = tot + E(sf.c0[i], w, t, None, ex) * vi
                for s, F0, FC in sf.divs:
                    sv = s if isinstance(s, float) else E(s, w, t, None, ex)
                    for i in idx:
                        for j in range(3):
                            if _nz(F0[i + (j,)]):
                                tot = tot - sv * E(F0[i + (j,)], w, t, None, ex) * _grad(v, i[0] if i else 0, j, sc)
                for s, F0, FC in sf.curls:
                    sv = s if isinstance(s, (float, complex)) else E(s, w, t, None, ex)
                    for i in range(3):
                        if _nz(F0[i]):
                            tot = tot + sv * E(F0[i], w, t, None, ex) * v.curl[i]
                return tot

            L = L + l.assemble(sf.basis)
        for kf_, (b, fb, g0, gC, s) in enumerate(self.flux):
            if only is not None and only != ("flux", kf_):
                continue

            @LinearForm(dtype=self.dtype)
            def lb(v, w, g0=g0, s=s, fb=fb):
                ex = ctx.extra(w, fb)
                tot = 0.0 * w.x[0]
                sv = _sgn(s)
                for i in idx:
                    if _nz(g0[i]):
                        tot = tot + sv * _ev(g0[i], w, t, w.n, ex) * _val(v, i[0] if i else 0, sc)
                return tot

            L = L + lb.assemble(fb)
        for fb, fo, g0, gC, s, _w in (self.contact if only is None else []):
            @LinearForm(dtype=self.dtype)
            def lc(v, w, g0=g0, s=s, fb=fb):
                ex = ctx.extra(w, fb)
                tot = 0.0 * w.x[0]
                for i in idx:
                    if _nz(g0[i]):
                        tot = tot + _sgn(s) * _ev(g0[i], w, t, w.n, ex) * _val(v, i[0] if i else 0, sc)
                return tot

            L = L + lc.assemble(fb)
        return L

    # ---------------------------------------------------------------- dirichlet
    def dirichlet(self, t: float):
        D_all, X_all = [], []
        locs = self.basis.doflocs
        for b in self.dir:
            dofs = self.basis.get_dofs(facets=b.facets)
            if self.hcurl:
                # Nedelec N0: dof k is the tangential integral of A along mesh edge k
                # (verified: dof index = edge index, tangent p1 - p0); the midpoint rule
                # makes it exact for A linear along the edge
                d = dofs.all()
                gv = [sp.sympify(x) for x in np.asarray(b.g.const, dtype=object).flat]
                if all(x == 0 for x in gv):
                    vals = np.zeros(len(d), dtype=self.dtype)
                else:
                    m = self.basis.mesh
                    e0, e1 = m.edges[0, d], m.edges[1, d]
                    mid = (m.p[:, e0] + m.p[:, e1]) / 2
                    tv = m.p[:, e1] - m.p[:, e0]
                    vals = np.zeros(len(d), dtype=self.dtype)
                    for c in range(3):
                        g = gv[c] if len(gv) == 3 else gv[0]
                        if g == 0:
                            continue
                        if not g.free_symbols:
                            vals = vals + (complex(g) if g.has(sp.I) else float(g)) * tv[c]
                        else:
                            f = sp.lambdify(BASE_ARGS, g, "numpy")
                            vals = vals + np.broadcast_to(f(mid[0], mid[1], mid[2], t, 0, 0, 0), (len(d),)) * tv[c]
                D_all.append(d)
                X_all.append(vals.astype(self.dtype))
                continue
            comps = range(1 if self.scalar else 3) if b.components is None else b.components
            for c in comps:
                d = dofs.all() if self.scalar else dofs.all([f"u^{c + 1}"])
                g = sp.sympify(b.g.const[()] if b.g.const.shape == () else b.g.const[c])
                if g.free_symbols - set(BASE_ARGS):
                    raise NotSupported(f"a dirichlet value that depends on another field ({g})", where=b.where)
                if not g.free_symbols:
                    vals = np.full(len(d), complex(g) if g.has(sp.I) else float(g), dtype=self.dtype)
                else:
                    f = sp.lambdify(BASE_ARGS, g, "numpy")
                    x = locs[:, d]
                    vals = np.broadcast_to(f(x[0], x[1], x[2], t, 0, 0, 0), (len(d),)).astype(self.dtype)
                D_all.append(d)
                X_all.append(vals)
        if len(self.inactive):
            D_all.insert(0, self.inactive)
            X_all.insert(0, np.zeros(len(self.inactive), dtype=self.dtype))
        if not D_all:
            return np.zeros(0, dtype=np.int64), np.zeros(0, dtype=self.dtype)
        D = np.concatenate(D_all)
        X = np.concatenate(X_all)
        # later conditions win on shared dofs (edges between two faces)
        _, last = np.unique(D[::-1], return_index=True)
        keep = len(D) - 1 - last
        return D[keep], X[keep]

    def initial_dofs(self, init: LF | None) -> np.ndarray:
        N = self.basis.N
        out = np.zeros(N, dtype=self.dtype)
        if init is None:
            return out
        locs = self.basis.doflocs
        comps = [0] if self.scalar else range(3)
        for c in comps:
            g = sp.sympify(init.const[()] if init.const.shape == () else init.const[c])
            # vector element dofs interleave components (verified: dof i is component i % 3)
            d = np.arange(N) if self.scalar else np.arange(c, N, 3)
            if not g.free_symbols:
                out[d] = float(g)
            else:
                f = sp.lambdify(BASE_ARGS, g, "numpy")
                out[d] = np.broadcast_to(f(locs[0, d], locs[1, d], locs[2, d], 0.0, 0, 0, 0), (len(d),))
        return out


def _near_null(asm, I):
    """Rigid-body modes on the free dofs: AMG's near-null space for vector fields. With contact interfaces,
    6 modes PER PART (each masked to its own dofs): once contact opens the parts move rigidly relative to
    each other, which global modes do not span, and AMG-CG crawled (trial2's lock: stalled at 1e-7 after 500
    iterations with the contact partly open)."""
    if asm.scalar or getattr(asm, "hcurl", False):
        return None
    R = rigid_modes(asm)
    if getattr(asm.P, "contacts", None) and len(asm.P.subs) > 1:
        ed = asm.basis.element_dofs
        blocks = []
        for sub in asm.P.subs:
            mask = np.zeros(R.shape[1], dtype=bool)
            mask[np.unique(ed[:, np.asarray(sub.elements)])] = True
            Rp = np.where(mask[None, :], R, 0.0)
            blocks.append(Rp)
        R = np.vstack(blocks)
    return np.ascontiguousarray(R[:, I].T)


def _factor(asm, A, I):
    return LS.Factor(A, asm.slog, asm.P.mesh_h, None if asm.hcurl else _near_null(asm, I), hcurl=asm.hcurl)


def _solve(A, b, asm=None, I=None):
    if A.shape[0] == 0:
        return np.zeros(0)
    if asm is None:
        return LS.solve(A, b, LS.SolveLog())
    return _factor(asm, A, I).solve(b)


TOPO_ITER_TOL = 1e-8  # topology's iterative path (see solve_topology.topo_iterative)
DIVERGE_FACTOR = 1e3  # topology CG: a residual this x its start is a failed preconditioner, not slow progress
SPILL_DIR: str | None = None  # set by study's time_convergence: per-step states go to disk (section 47)


class SpillList:
    """A list of numpy arrays kept on disk except the last `keep` (the stepper reads n-1 and n-2), so a
    re-solve whose steps are only compared at the end costs about one state of memory, not all of them.
    Supports append, len, int get/set (negative too), iteration and whole-slice assignment."""

    def __init__(self, directory: str, keep: int = 3):
        import itertools
        import os

        self._dir = directory
        os.makedirs(directory, exist_ok=True)
        self._tag = f"{os.getpid()}-{next(SpillList._ids)}"
        self._n = 0
        self._mem: dict[int, np.ndarray] = {}
        self._keep = keep

    import itertools as _it
    _ids = _it.count()

    def _path(self, i):
        return f"{self._dir}/{self._tag}-{i}.npy"

    def _evict(self):
        for i in [k for k in self._mem if k < self._n - self._keep]:
            np.save(self._path(i), self._mem.pop(i), allow_pickle=False)

    def append(self, a):
        self._mem[self._n] = a
        self._n += 1
        self._evict()

    def __len__(self):
        return self._n

    def _idx(self, i):
        i = int(i)
        if i < 0:
            i += self._n
        if not 0 <= i < self._n:
            raise IndexError(i)
        return i

    def __getitem__(self, i):
        if isinstance(i, slice):
            return [self[k] for k in range(*i.indices(self._n))]
        i = self._idx(i)
        if i in self._mem:
            return self._mem[i]
        return np.load(self._path(i), allow_pickle=False)

    def __setitem__(self, i, a):
        if isinstance(i, slice):
            if i != slice(None):
                raise TypeError("SpillList supports only whole-slice assignment")
            self.clear()
            for x in a:
                self.append(x)
            return
        i = self._idx(i)
        if i in self._mem:
            self._mem[i] = a
        else:
            np.save(self._path(i), a, allow_pickle=False)

    def __iter__(self):
        for k in range(self._n):
            yield self[k]

    def clear(self):
        import os

        for k in range(self._n):
            try:
                os.unlink(self._path(k))
            except FileNotFoundError:
                pass
        self._mem.clear()
        self._n = 0

    def __del__(self):
        try:
            self.clear()
        except Exception:
            pass


def _store():
    """A per-step store: a plain list, or a SpillList while SPILL_DIR is set."""
    return SpillList(SPILL_DIR) if SPILL_DIR else []

@dataclass
class Solution:
    asm: Assembler
    times: list[float]
    U: list[np.ndarray]


def rigid_modes(asm: Assembler) -> np.ndarray:
    """(6, N) rigid-body modes of a vector field: 3 translations, 3 rotations
    about the centroid of the dof locations."""
    N = asm.basis.N
    X = asm.basis.doflocs
    comp = np.arange(N) % 3
    xc = X.mean(axis=1, keepdims=True)
    r = X - xc
    R = np.zeros((6, N))
    for k in range(3):
        R[k, comp == k] = 1.0
    # rotation about axis a: e_a x r, component c of that at dof i
    for a in range(3):
        rot = np.cross(np.eye(3)[a][:, None], r, axis=0)  # (3, N)
        R[3 + a] = rot[comp, np.arange(N)]
    return R


def strap_vectors(asm: Assembler) -> np.ndarray:
    """(N, m): column i is g_i, the area mean of the strap direction over each anchor patch (summed over the two
    ends), so g_i.u is minus strap i's stretch and the part feels T_i g_i."""
    from skfem import LinearForm

    cols = []
    for st in asm.P.straps:
        g = np.zeros(asm.basis.N)
        for facets, d in st["ends"]:
            fb = FacetBasis(asm.P.mesh, asm.elem, facets=np.asarray(facets, dtype=np.int64), intorder=asm.intorder)
            A = float(np.asarray(fb.dx).sum())

            @LinearForm
            def lf(v, w, d=d):
                return (d[0] * v[0] + d[1] * v[1] + d[2] * v[2]) / A

            g += lf.assemble(fb)
        cols.append(g)
    return np.stack(cols, axis=1)


def _steady_straps(asm: Assembler, K, L, D, xD) -> np.ndarray:
    """Linear static with tension-only straps: (K + sum_active k g g^T) u = f + sum_active T0 g. K is factored once;
    K^-1 f and K^-1 g_i give every active set by Woodbury (no refactor)."""
    from . import structural as SR

    N = asm.basis.N
    Gm = strap_vectors(asm)
    k = np.array([float(s_["k"]) for s_ in asm.P.straps])
    T0 = np.array([float(s_["T0"]) for s_ in asm.P.straps])
    I = np.setdiff1d(np.arange(N), D)
    lu = _factor(asm, K[I][:, I], I)
    rhs = -L[I] - K[I][:, D] @ xD
    x0 = lu.solve(rhs)
    GI = Gm[I]
    Y = np.stack([lu.solve(GI[:, j]) for j in range(GI.shape[1])], axis=1)
    gD = Gm[D].T @ xD if len(D) else np.zeros(len(k))  # a fixed dof's share of each g.u

    def solve_with(act):
        a = np.flatnonzero(act)
        T0e = T0[a] - k[a] * gD[a]
        xb = x0 + Y[:, a] @ T0e
        if len(a):
            C = np.diag(k[a])
            M = np.eye(len(a)) + (GI[:, a].T @ Y[:, a]) @ C
            xb = xb - Y[:, a] @ (C @ np.linalg.solve(M, GI[:, a].T @ xb))
        u = np.zeros(N)
        u[D] = xD
        u[I] = xb
        return u, Gm.T @ u

    try:
        U, T, act, passes = SR.strap_active_set(solve_with, k, T0)
    except RuntimeError as err:
        raise StudyError(f"straps: {err}", kind="solver") from err
    asm.strap_log = {"tension_N": T, "active": act, "g_dot_u": Gm.T @ U, "passes": passes}
    return U


def _steady(asm: Assembler, t: float) -> np.ndarray:
    N = asm.basis.N
    K = asm.stiffness(t)
    L = asm.load(t)
    D, xD = asm.dirichlet(t)
    if asm.P.straps:
        U = _steady_straps(asm, K, L, D, xD)
        if not np.all(np.isfinite(U)):
            raise StudyError("linear solve with straps produced non-finite values (singular system)", kind="solver")
        return U
    if asm.P.rigid:
        import scipy.sparse as spa

        R = rigid_modes(asm)
        I = np.setdiff1d(np.arange(N), D)
        if len(D):
            # constrain only the rigid-mode combinations the dirichlet dofs leave free
            Uv, sv, Vt = np.linalg.svd(R[:, D], full_matrices=True)
            rank = int((sv > 1e-9 * max(sv.max(), 1e-300)).sum()) if len(sv) else 0
            free = Uv[:, rank:].T  # (6 - rank, 6)
        else:
            free = np.eye(6)
        Cm = free @ R[:, I]
        U = np.zeros(N)
        U[D] = xD
        KII = K[I][:, I]
        rhs = -L[I] - K[I][:, D] @ xD
        if len(Cm):
            # a saddle point: AMG does not apply, so it is direct or refused
            avail = LS.budget() - LS.used()
            est = LS.est_direct(len(I) + len(Cm), KII.nnz)
            if est > avail:
                raise StudyError(LS._budget_message(len(I), est, est, avail, asm.P.mesh_h)
                                 + " ('rigid' needs a direct solve)", "budget")
            C = spa.csr_matrix(Cm)
            A = spa.bmat([[KII, C.T], [C, None]]).tocsc()
            asm.slog.method = asm.slog.method or "direct (SuperLU, rigid-mode constraints)"
            asm.slog.dofs = max(asm.slog.dofs, len(I))
            sol = sla.spsolve(A, np.concatenate([rhs, np.zeros(len(Cm))]))
            U[I] = sol[:len(I)]
        else:
            U[I] = _solve(KII, rhs, asm, I)
        if not np.all(np.isfinite(U)):
            raise StudyError("rigid-body constrained solve failed (still singular)", kind="solver")
        return U
    U = np.zeros(N, dtype=asm.dtype)
    U[D] = xD
    I = np.setdiff1d(np.arange(N), D)
    U[I] = _solve(K[I][:, I], -L[I] - K[I][:, D] @ xD, asm, I)
    if not np.all(np.isfinite(U)):
        raise StudyError("linear solve produced non-finite values (singular system: missing boundary condition?)",
                         kind="solver")
    return U


def _newton(asm: Assembler, U: np.ndarray, t: float, U_old=None, dt=None, M=None,
            U_old2=None) -> tuple[np.ndarray, list]:
    """Newton with backtracking on ||R||. Raises with the residual history."""
    P = asm.P
    N = asm.basis.N
    D, xD = asm.dirichlet(t)
    U = U.copy()
    U[D] = xD
    I = np.setdiff1d(np.arange(N), D)
    hist = []

    def resid(Uc):
        asm.ctx.set_state(Uc, U_old, dt, U_old2)
        return asm.load(t)

    R = resid(U)
    r0 = None
    for it in range(P.newton_max_iter):
        J = asm.stiffness(t)
        if M is not None and dt:
            J = J + (1.5 if U_old2 is not None else 1.0) * M / dt
        rn = float(np.linalg.norm(R[I]))
        r0 = rn if r0 is None else r0
        dU = _solve(J[I][:, I], -R[I], asm, I)
        if not np.all(np.isfinite(dU)):
            raise StudyError(f"Newton: singular Jacobian at iteration {it} (residual history {hist})", kind="solver")
        alpha = 1.0
        for _ in range(10):
            Un = U.copy()
            Un[I] = U[I] + alpha * dU
            Rn = resid(Un)
            if np.all(np.isfinite(Rn)) and np.linalg.norm(Rn[I]) <= (1 - 1e-4 * alpha) * rn + 1e-300:
                break
            alpha *= 0.5
        U, R = Un, Rn
        step = float(np.abs(alpha * dU).max()) if len(dU) else 0.0
        scale = float(np.abs(U).max()) or 1.0
        hist.append({"iter": it + 1, "residual": float(np.linalg.norm(R[I])), "step": step, "alpha": alpha})
        if step <= P.newton_tol * scale and hist[-1]["residual"] <= max(1e-6 * r0, 1e-12):
            return U, hist
    raise StudyError(f"Newton did not converge in {P.newton_max_iter} iterations; residual history "
                     f"{[round(h['residual'], 6) for h in hist]}", kind="solver")


def solve(P: Problem) -> Solution:
    asm = Assembler(P)
    N = asm.basis.N
    prog = P.progress or (lambda f, m: None)
    if asm.dtype == np.complex128 and asm.nonlinear:
        raise NotSupported("a nonlinear complex (time-harmonic) problem")
    if P.straps and (asm.nonlinear or P.comp.has_dt or P.rigid or P.contacts or asm.dtype == np.complex128
                     or any(len(kf.times) > 1 for kf in P.known)):
        raise NotSupported("straps in anything but a linear static solve (no time, nonlinearity, contact, "
                           "'rigid' or complex fields)")
    if asm.nonlinear:
        asm.newton_log = []
        if not P.comp.has_dt:
            if P.known and any(len(kf.times) > 1 for kf in P.known):
                raise NotSupported("a nonlinear steady PDE fed by a transient field")
            U0 = asm.initial_dofs(P.guess)
            U, hist = _newton(asm, U0, 0.0)
            asm.newton_log.append(hist)
            prog(0.9, f"Newton converged in {len(hist)} iterations")
            return Solution(asm, [0.0], [U])
        if P.theta != 1.0:
            raise NotSupported("theta != 1 for a nonlinear transient (backward Euler only)")
        return _march(Stepper(P, asm=asm), prog)
    if not P.comp.has_dt:
        transient_inputs = [kf for kf in P.known if len(kf.times) > 1]
        if transient_inputs:
            # steady equation fed by a transient field: quasi-static at the
            # requested times (the known fields were interpolated to them)
            times = transient_inputs[0].times
            Us = _store()
            if not asm.K_reads_fields and not asm.time_dep and not asm.P.rigid:
                # one factorisation, only the load changes
                K = asm.stiffness(0.0)
                D, xD = asm.dirichlet(0.0)
                I = np.setdiff1d(np.arange(N), D)
                lu = _factor(asm, K[I][:, I], I)
                KID = K[I][:, D]
                import time as _tm

                qs_t0 = _tm.time()
                for k, t in enumerate(times):
                    asm.ctx.tindex = k
                    L = asm.load(t)
                    U = np.zeros(N, dtype=asm.dtype)
                    U[D] = xD
                    U[I] = lu.solve(-L[I] - KID @ xD)
                    Us.append(U)
                    prog(0.1 + 0.8 * (k + 1) / len(times), f"quasi-static {k + 1}/{len(times)}"
                                                           f"{_eta(qs_t0, k + 1, len(times))}")
                return Solution(asm, list(times), Us)
            import time as _tm

            qs_t0 = _tm.time()
            for k, t in enumerate(times):
                asm.ctx.tindex = k
                Us.append(_steady(asm, t))
                prog(0.1 + 0.8 * (k + 1) / len(times), f"quasi-static {k + 1}/{len(times)}"
                                                       f"{_eta(qs_t0, k + 1, len(times))}")
            return Solution(asm, list(times), Us)
        prog(0.1, "assembling")
        return Solution(asm, [0.0], [_steady(asm, 0.0)])
    return _march(Stepper(P, asm=asm), prog)


def _inner_cg(slog) -> dict:
    """plasticity.inner_cg from the same per-solve log as resources.per_equation, so the two cannot disagree.
    Under inexact Newton each inner CG has its own relative tolerance: tol is the loosest asked, accepted_below
    the loosest accepted, worst_residual the worst relative residual reached (<= accepted_below), and
    worst_residual_over_tol (<= 1) says every solve met its own. anvil-19 (2026-11-26): the fixed 1e-10 / 1e-8
    stayed in the report while the solves ran at 1e-3 / 1e-2, so a met tolerance read as missed by 1e5x."""
    d = {"relative": True, "worst_residual": float(max(slog.residuals))}
    if slog.per_solve and len(slog.per_solve) == len(slog.residuals):
        d["tol"] = float(max(t_ for t_, _a in slog.per_solve))
        d["accepted_below"] = float(max(a_ for _t, a_ in slog.per_solve))
        d["worst_residual_over_tol"] = float(max(r_ / a_ for r_, (_t, a_) in zip(slog.residuals, slog.per_solve)))
    return d


def _eta(t0: float, done: int, total: int) -> str:
    """", ~m:ss left" from the mean time per unit so far; empty at the end or in the first two seconds."""
    import time as _tm

    el = _tm.time() - t0
    if done >= total or done <= 0 or el <= 2:
        return ""
    left = el / done * (total - done)
    return f", ~{int(left // 60)}:{int(left % 60):02d} left"


def _march(st: "Stepper", prog) -> Solution:
    import time as _tm

    t0 = _tm.time()
    for n in range(1, st.steps + 1):
        st.step(n)
        st.accept(n)
        if n % max(1, st.steps // 20) == 0:
            extra = f" ({len(st.asm.newton_log[-1])} Newton iterations)" if st.asm.nonlinear else ""
            prog(0.1 + 0.8 * n / st.steps, f"step {n}/{st.steps}{extra}{_eta(t0, n, st.steps)}")
    return st.solution


class Stepper:
    """One equation's march in time, a step at a time. step(n) computes (or,
    called again, recomputes) U_n from the accepted U_{n-1} and the current
    values of the known fields at step n; accept(n) fixes it. Coupled loops
    call step(n) repeatedly while partners update their own U_n (within-step
    Picard, contract section 25). `Us` may be a list a partner already holds
    a reference to: it is filled in place so that reference stays live.

    Transient equations: theta scheme (linear) or backward Euler + Newton
    (nonlinear). Steady equations inside a transient loop: quasi-static, a
    steady solve at every step."""

    def __init__(self, P: Problem, asm: "Assembler | None" = None, Us: list | None = None):
        if P.t_end is None or P.steps <= 0:
            raise StudyError("equation has dt() but the study has no time block {end, steps}")
        self.P = P
        self.asm = asm = asm or Assembler(P)
        self.grid = (np.asarray(P.times, dtype=float) if P.times is not None
                     else np.linspace(0.0, P.t_end, P.steps + 1))
        self.steps = len(self.grid) - 1
        self.dt = float(self.grid[1] - self.grid[0])
        self.transient = bool(P.comp.has_dt)
        self.N = asm.basis.N
        self.Us = Us if Us is not None else _store()
        self.times = [0.0]
        if asm.nonlinear:
            asm.newton_log = []
        asm.ctx.tindex = 0
        if self.transient:
            U = asm.initial_dofs(P.initial)
            D, xD = asm.dirichlet(0.0)
            U[D] = xD
        else:
            U = self._steady_at(0, 0.0, None)
        self.Us[:] = [U.copy()]
        self.solution = Solution(asm, self.times, self.Us)
        self._lu = self._I = None
        self._A_kind = None
        self.bdf2 = self.transient and P.time_scheme == "bdf2"
        if self.bdf2 and P.theta != 1.0:
            raise StudyError("time_scheme bdf2 and theta are different schemes; set one", kind="validation")
        if self.transient and not asm.nonlinear:
            self.M = asm.mass()
            self.th = P.theta
            self.K = asm.stiffness(0.0)
            self.L_old = asm.load(0.0)
            self.redo = asm.time_dep or asm.field_dep
        elif self.transient:
            self.M = None

    def _steady_at(self, n, t, U_guess):
        asm = self.asm
        asm.ctx.tindex = n
        if asm.nonlinear:
            U0 = U_guess if U_guess is not None else asm.initial_dofs(self.P.guess)
            U, hist = _newton(asm, U0, t)
            asm.newton_log.append(hist)
            return U
        return _steady(asm, t)

    def redo_initial(self):
        """A steady member's step-0 value again (its partners' initial values changed)."""
        if not self.transient:
            self.asm.ctx.forget(0)
            self.Us[0] = self._steady_at(0, 0.0, self.Us[0])

    def _dt(self, n: int) -> float:
        return float(self.grid[n] - self.grid[n - 1])

    def _bdf2_ok(self, n: int) -> bool:
        """BDF2 needs two equal steps; at a segment boundary (section 35) it restarts with one BE step."""
        if not self.bdf2 or n < 2:
            return False
        d1, d0 = self._dt(n), self._dt(n - 1)
        return abs(d1 - d0) <= 1e-9 * d1

    def step(self, n: int) -> np.ndarray:
        asm, t = self.asm, float(self.grid[n])
        self.dt = self._dt(n)
        asm.ctx.forget(n)
        asm.ctx.tindex = n
        prev = self.Us[n - 1]
        if not self.transient:
            U = self._steady_at(n, t, self.Us[n] if len(self.Us) > n else prev)
        elif asm.nonlinear:
            asm.ctx.set_state(prev, prev, self.dt)
            if self.M is None:
                self.M = asm.mass()
            prev2 = self.Us[n - 2] if self._bdf2_ok(n) else None
            U, hist = _newton(asm, self.Us[n] if len(self.Us) > n else prev, t, U_old=prev, dt=self.dt, M=self.M,
                              U_old2=prev2)
            if len(asm.newton_log) >= n:  # a recomputed step replaces its Newton history
                asm.newton_log[n - 1] = hist
            else:
                asm.newton_log.append(hist)
        else:
            if self.redo:
                K_new, L_new = asm.stiffness(t), asm.load(t)
            else:
                K_new, L_new = self.K, self.L_old
            th, dt = self.th, self.dt
            if self._bdf2_ok(n):
                # BDF2 (the first step, and the first of each segment, is backward Euler: its O(dt^2)
                # local error keeps second order)
                kind = ("bdf2", dt)
                A = 1.5 * self.M / dt + K_new
                rhs = self.M @ (2.0 * prev - 0.5 * self.Us[n - 2]) / dt - L_new
            else:
                kind = ("theta", dt)
                A = self.M / dt + th * K_new
                rhs = (self.M / dt - (1 - th) * self.K) @ prev - th * L_new - (1 - th) * self.L_old
            D, xD = asm.dirichlet(t)
            Inew = np.setdiff1d(np.arange(self.N), D)
            if (self._lu is None or self.redo or kind != self._A_kind or self._I is None or len(Inew) != len(self._I)
                    or np.any(Inew != self._I)):
                self._A_kind = kind
                self._I = Inew
                AII = A[Inew][:, Inew].tocsc()
                self._lu = _factor(asm, AII, Inew) if AII.shape[0] else None
                self._AID = A[Inew][:, D]
            U = np.zeros(self.N, dtype=asm.dtype)
            U[D] = xD
            if self._lu is not None:
                U[Inew] = self._lu.solve(rhs[Inew] - self._AID @ xD)
            self._KL_new = (K_new, L_new)
        if not np.all(np.isfinite(U)):
            raise StudyError(f"time step {n} produced non-finite values", kind="solver")
        if len(self.Us) > n:
            self.Us[n] = U
        else:
            self.Us.append(U)
            self.times.append(t)
        return U

    def accept(self, n: int):
        if self.transient and not self.asm.nonlinear:
            self.K, self.L_old = self._KL_new
# ---------------------------------------------------------------- post-processing

def surface(mesh, skip=None, tets=None) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """(vertex ids into mesh.p, triangles in local numbering (outward), facet ids).
    `skip`: facets that are boundary only because an interface was split.
    `tets`: only the surface of these tets (a field living on some parts)."""
    if tets is not None and len(tets) < mesh.nelements:
        act = np.zeros(mesh.nelements, dtype=bool)
        act[tets] = True
        f2t = mesh.f2t
        a0 = act[f2t[0]]
        a1 = np.where(f2t[1] >= 0, act[np.maximum(f2t[1], 0)], False)
        bf = np.nonzero(a0 ^ a1)[0]
        # orient by the active owner: put it first
        f2t = f2t.copy()
        swap = ~a0 & a1
        f2t[0, swap] = f2t[1, swap]
    else:
        bf = mesh.boundary_facets()
        f2t = mesh.f2t
    if skip is not None and len(skip):
        bf = np.setdiff1d(bf, skip)
    tri = mesh.facets[:, bf].T.copy()
    t2 = f2t[0, bf]
    p = mesh.p
    a, b, c = p[:, tri[:, 0]], p[:, tri[:, 1]], p[:, tri[:, 2]]
    nrm = np.cross((b - a).T, (c - a).T)
    cen = p[:, mesh.t[:, t2]].mean(axis=1)
    inward = np.einsum("ij,ij->i", nrm, (cen - a).T) > 0
    tri[inward] = tri[inward][:, [0, 2, 1]]
    verts, inv = np.unique(tri, return_inverse=True)
    return verts, inv.reshape(-1, 3), bf


def vertex_values(asm: Assembler, U: np.ndarray, verts: np.ndarray) -> np.ndarray:
    """(n_verts, ncomp) values at mesh vertices. Nedelec fields have no vertex
    dofs: element-centroid values averaged onto the vertices."""
    if isinstance(asm.elem, ElementTetN0):
        m = asm.basis.mesh
        if getattr(asm, "_c1", None) is None:
            asm._c1 = Basis(m, asm.elem, intorder=1)
            cnt = np.bincount(m.t.ravel(), minlength=m.nvertices)
            asm._cnt = np.maximum(cnt, 1)
        val = asm._c1.interpolate(U).value[:, :, 0]  # (3, nel)
        out = np.zeros((m.nvertices, 3), dtype=val.dtype)
        for k in range(4):
            np.add.at(out, m.t[k], val.T)
        return (out / asm._cnt[:, None])[verts]
    return U[asm.basis.nodal_dofs[:, verts]].T


def sub_of_facets(asm: Assembler, facets: np.ndarray) -> int:
    """The part whose tets own these boundary facets."""
    if len(asm.subs) == 1 or len(facets) == 0:
        return 0
    owner = int(asm.P.mesh.f2t[0, facets[0]])
    for k, sf in enumerate(asm.subs):
        if owner in sf.sub_set:
            return k
    return 0


def flux_through(asm: Assembler, U: np.ndarray, facets: np.ndarray, t: float, k: int | None = None) -> np.ndarray:
    """s oint F(u).n over boundary facets of one part, per component (from the solution gradient)."""
    sc, idx = asm.scalar, asm.idx
    for sf in asm.subs:
        if not hasattr(sf, "sub_set"):
            sf.sub_set = set(sf.sub.elements.tolist())
    sf = asm.subs[sub_of_facets(asm, facets) if k is None else k]
    fb = FacetBasis(asm.P.mesh, asm.elem, facets=facets, intorder=asm.intorder)
    uh = fb.interpolate(U)
    out = []
    for i in idx:
        @Functional(dtype=asm.dtype)
        def f(w, i=i):
            ex = asm.ctx.extra(w, fb)
            tot = 0.0 * w.x[0]
            for s, F0, FC in sf.divs:
                sv = s if isinstance(s, float) else _ev(s, w, t, None, ex)
                for j in range(3):
                    Fij = _ev(F0[i + (j,)], w, t, None, ex) if _nz(F0[i + (j,)]) else 0.0
                    if not asm.nonlinear:  # nonlinear: F0 already is F(state)
                        for kk, C in FC.items():
                            if _nz(C[i + (j,)]):
                                Fij = Fij + _ev(C[i + (j,)], w, t, None, ex) * _atom(w["u"], kk, sc)
                    tot = tot + sv * Fij * w.n[j]
            return tot

        out.append(f.assemble(fb, u=uh))
    return np.array(out)


def bc_flux_one(asm: Assembler, k: int, U: np.ndarray, t: float) -> np.ndarray:
    """s oint g(u) over the k-th flux boundary condition, per component."""
    sc, idx = asm.scalar, asm.idx
    b, fb, g0, gC, s = asm.flux[k]
    uh = fb.interpolate(U)
    out = []
    for i in idx:
        @Functional(dtype=asm.dtype)
        def f(w, i=i):
            ex = asm.ctx.extra(w, fb)
            sv = _sgn(s)
            r = (_ev(g0[i], w, t, w.n, ex) if _nz(g0[i]) else 0.0) + 0.0 * w.x[0]
            for kk, C in gC.items():
                if _nz(C[i]):
                    r = r + _ev(C[i], w, t, w.n, ex) * _atom(w["u"], kk, sc)
            return sv * r

        out.append(f.assemble(fb, u=uh))
    return np.array(out)


def volume_terms(asm: Assembler, U: np.ndarray, t: float, which: str) -> np.ndarray:
    """int (const + sum C_a atom_a) dV per component over all parts; which = 'K' or 'M'."""
    sc, idx = asm.scalar, asm.idx
    tot = np.zeros(len(idx))
    for sf in asm.subs:
        uh = sf.basis.interpolate(U)
        for ii, i in enumerate(idx):
            @Functional(dtype=asm.dtype)
            def f(w, i=i, sf=sf):
                ex = asm.ctx.extra(w, sf.basis)
                r = 0.0 * w.x[0]
                if which == "K":
                    if _nz(sf.c0[i]):
                        r = r + _ev(sf.c0[i], w, t, None, ex)
                    for k, C in sf.cK.items():
                        if _nz(C[i]):
                            r = r + _ev(C[i], w, t, None, ex) * _atom(w["u"], k, sc)
                else:
                    for k, C in sf.cM.items():
                        if _nz(C[i]):
                            r = r + _ev(C[i], w, t, None, ex) * _val(w["u"], k[1], sc)
                return r

            tot[ii] += f.assemble(sf.basis, u=uh)
    return tot


def contact_flux(asm: Assembler, k: int, U: np.ndarray, t: float) -> np.ndarray:
    """sgn(s) oint g(u, u_other) over the k-th contact side, per component."""
    sc, idx = asm.scalar, asm.idx
    fb, fo, g0, gC, s, _w = asm.contact[k]
    uh, oh = fb.interpolate(U), fo.interpolate(U)
    out = []
    for i in idx:
        @Functional(dtype=asm.dtype)
        def f(w, i=i):
            ex = asm.ctx.extra(w, fb)
            r = (_ev(g0[i], w, t, w.n, ex) if _nz(g0[i]) else 0.0) + 0.0 * w.x[0]
            for kk, C in gC.items():
                if _nz(C[i]):
                    r = r + _ev(C[i], w, t, w.n, ex) * _val(w["u"] if kk[0] == "u" else w["o"], kk[1], sc)
            return _sgn(s) * r

        out.append(f.assemble(fb, u=uh, o=oh))
    return np.array(out)


def bc_flux_on(asm: Assembler, k: int, U: np.ndarray, t: float, facets: np.ndarray) -> np.ndarray:
    """sgn(s) oint g(u) over a subset of the k-th flux condition's facets."""
    sc, idx = asm.scalar, asm.idx
    b, _fb, g0, gC, s = asm.flux[k]
    fb = FacetBasis(asm.P.mesh, asm.elem, facets=facets, intorder=asm.intorder)
    uh = fb.interpolate(U)
    out = []
    for i in idx:
        @Functional(dtype=asm.dtype)
        def f(w, i=i):
            ex = asm.ctx.extra(w, fb)
            r = (_ev(g0[i], w, t, w.n, ex) if _nz(g0[i]) else 0.0) + 0.0 * w.x[0]
            if not asm.nonlinear:
                for kk, C in gC.items():
                    if _nz(C[i]):
                        r = r + _ev(C[i], w, t, w.n, ex) * _atom(w["u"], kk, sc)
            return _sgn(s) * r

        out.append(f.assemble(fb, u=uh))
    return np.array(out)


# ---------------------------------------------------------------- eigenproblems (E3)

def split_eigen(comp: Compiled, lam) -> tuple[Compiled, Compiled]:
    """R(u; lam) = R0(u) + lam R1(u), linear in lam: the K-part (lam = 0) and
    the M-part (d/d lam). Every coefficient of the linear form is split."""
    import dataclasses

    def part(fn):
        R = comp.vol
        const = _map_arr(R.const, lambda v: fn(sp.sympify(v)))
        coef = {k: _map_arr(c, lambda v: fn(sp.sympify(v))) for k, c in R.coef.items()}
        divs = [(fn(sp.sympify(s_)) if False else s_, LF(F.shape, _map_arr(F.const, lambda v: fn(sp.sympify(v))),
                                                        {k: _map_arr(c, lambda v: fn(sp.sympify(v))) for k, c in F.coef.items()}))
                for s_, F in R.divs]
        return dataclasses.replace(comp, vol=LF(R.shape, const, coef, divs))

    for s_, _F in comp.vol.divs:
        if sp.sympify(s_).has(lam):
            raise NotSupported("the eigenvalue multiplying div(...) directly; move it inside")
    k_part = part(lambda v: v.subs(lam, 0))
    m_part = part(lambda v: sp.diff(v, lam))
    for c in list(m_part.vol.const.flat):
        if sp.sympify(c) != 0:
            raise NotSupported("a term with the eigenvalue but without the unknown")
    for v in [x for c in k_part.vol.coef.values() for x in c.flat] + [x for c in m_part.vol.coef.values() for x in c.flat]:
        if sp.sympify(v).has(lam):
            raise NotSupported("an equation nonlinear in the eigenvalue")
    return k_part, m_part


def solve_eigen(PK: Problem, PM: Problem, nmodes: int, shift: float | None = None):
    """Lowest modes of K x = lam M x (both from the residual's linear parts:
    R = K_R x + lam M_R x, so A = -K_R, B = M_R, signs fixed so B is positive).
    Returns (eigenvalues, list of full dof vectors, method)."""
    ak, am = Assembler(PK), Assembler(PM)
    N = ak.basis.N
    KR, MR = ak.stiffness(0.0), am.stiffness(0.0)
    D, xD = ak.dirichlet(0.0)
    if len(xD) and np.any(xD != 0):
        raise NotSupported("non-zero dirichlet values in an eigenproblem")
    I = np.setdiff1d(np.arange(N), D)
    A, B = -KR[I][:, I], MR[I][:, I]
    if B.diagonal().sum() < 0:  # the user wrote the eigenvalue term on the other side
        A, B = -A, -B
    A, B = A.tocsc(), B.tocsc()
    k = min(nmodes, len(I) - 2)
    avail = LS.budget() - LS.used()
    est = LS.est_direct(len(I), A.nnz)
    sigma = shift if shift is not None else 0.0
    if est <= min(avail, LS.direct_max()):
        method = "shift-invert Lanczos (eigsh, SuperLU)"
        ak.slog.method, ak.slog.dofs, ak.slog.estimate = method, len(I), est
        # a tiny negative shift keeps a singular A (free bodies) factorisable
        s_eff = sigma if sigma != 0.0 else -1e-6 * abs(A.diagonal()).mean() / max(abs(B.diagonal()).mean(), 1e-300)
        vals, vecs = sla.eigsh(A, k=k, M=B, sigma=s_eff, which="LM")
    else:
        ea = LS.est_amg(len(I), A.nnz) * 2 + 8.0 * len(I) * (k + 4) * 3
        if ea > avail:
            raise StudyError(LS._budget_message(len(I), est, ea, avail, PK.mesh_h), "budget")
        import pyamg

        method = "LOBPCG with an AMG preconditioner"
        ak.slog.method, ak.slog.dofs, ak.slog.estimate = method, len(I), ea
        ml = pyamg.smoothed_aggregation_solver(A.tocsr())
        X = np.random.default_rng(0).standard_normal((len(I), k + 4))
        vals, vecs = sla.lobpcg(A.tocsr(), X, B=B.tocsr(), M=ml.aspreconditioner(), largest=False, tol=1e-8, maxiter=400)
        vals, vecs = vals[:k], vecs[:, :k]
    order = np.argsort(vals)
    vals, vecs = vals[order], vecs[:, order]
    out = []
    for j in range(len(vals)):
        x = np.zeros(N)
        v = vecs[:, j]
        nrm = float(np.sqrt(v @ (B @ v)))
        x[I] = v / (nrm if nrm > 0 else 1.0)  # mass-normalised
        out.append(x)
    return vals, out, method, ak


# ---------------------------------------------------------------- elastoplasticity (contract section 32)

@dataclass
class PlasticSpec:
    """Lowered material expressions (sympy, in BASE_ARGS + known-field symbols)."""
    E: Any
    nu: Any
    sy: Any
    H: Any
    eigen: Any | None  # (3, 3) object array or None
    increments: int = 10


class _QP:
    """Stands in for skfem's w where _ev only needs w.x."""

    def __init__(self, x):
        self.x = x


def _sym(g):
    """(3, 3, nel, nq) displacement gradient -> (nel, nq, 3, 3) small strain."""
    g = np.moveaxis(g, (0, 1), (-2, -1))
    return 0.5 * (g + np.swapaxes(g, -1, -2))


def _T(a):
    return np.moveaxis(a, (-2, -1), (0, 1))


def solve_plastic(P: Problem, spec, prog=None) -> tuple[Solution, dict, dict]:
    """J2 plasticity on the equation's parts. P is the equation compiled with the
    ELASTIC stress in place of the J2 stress, so loads, tractions, Dirichlet
    values and every other term come from the generic assembler unchanged.
    The plastic correction c*(f_int(U) - K_el U) replaces the elastic stress
    term: with no plastic strain and no eigenstrain it is exactly zero.

    Returns (Solution over the load path, report, qp outputs per step)."""
    from . import plasticity as PL

    prog = prog or (lambda f, m: None)
    asm = Assembler(P)
    if asm.nonlinear or asm.dtype != np.float64 or asm.scalar:
        raise NotSupported("plasticity on a nonlinear, complex or scalar equation")
    if P.rigid or P.contacts:
        raise NotSupported("plasticity with 'rigid' boundaries or contact interfaces")
    mesh, N = P.mesh, asm.basis.N
    tets = np.unique(np.concatenate([np.asarray(s.elements) for s in P.subs]))
    if len(tets) == mesh.nelements:  # asm.basis is Basis(mesh, asm.elem, intorder=asm.intorder) over every element
        # plastic everywhere: the assembler's whole-mesh basis is this exact basis (same element, quadrature and
        # element order); a second one cost ~22 kB/element on P2 vector (profiled 2026-11-26)
        pb = asm.basis
    else:
        pb = Basis(mesh, asm.elem, elements=tets, intorder=asm.intorder)
    nel, nq = len(tets), pb.X.shape[-1]  # Basis.X: reference quadrature points (3, nq)
    # memory (23.1): committed + trial history (9 + 1 doubles each) and ~4 tensor temporaries per point
    hist_bytes = nel * nq * 8 * (2 * 10 + 4 * 9 + 4)
    from . import solver as LS
    avail = LS.budget() - LS.used()
    if hist_bytes > avail:
        raise StudyError(f"plastic history needs about {hist_bytes / 2**30:.2f} GiB at {nel * nq} quadrature points, "
                         f"over the {avail / 2**30:.2f} GiB left in the memory budget; use a coarser mesh_size", "budget")
    asm.slog.estimate = max(asm.slog.estimate, hist_bytes)
    # one material spec per part: [(element ids, PlasticSpec)]; a bare spec covers every element
    specs = spec if isinstance(spec, list) else [(tets, spec)]
    spec = specs[0][1]  # increments and the like are equation-wide
    pos = {int(t_): i for i, t_ in enumerate(tets)}
    masks = []
    for els, sp_ in specs:
        m_ = np.zeros(len(tets), dtype=bool)
        m_[[pos[int(t_)] for t_ in np.asarray(els)]] = True
        masks.append((m_[:, None], sp_))
    xq = pb.global_coordinates().value  # (3, nel, nq)
    wq = np.asarray(pb.dx)  # quadrature weights x |J|: volume per point
    vol = float(wq.sum())

    def pvf_of(al_):
        return float((wq * (al_ > 0)).sum()) / vol
    W = _QP(xq)
    ctx = asm.ctx

    def qp(expr, t):
        e = sp.sympify(expr)
        if not e.free_symbols:
            return np.full((nel, nq), float(e))
        return np.broadcast_to(_ev(ctx.lam(e), W, t, None, ctx._known_vals(pb)), (nel, nq)).astype(float)

    def params(t, tindex, lam_f):
        ctx.tindex = tindex
        E_, nu_, sy_, H_ = (np.zeros((nel, nq)) for _ in range(4))
        es = None
        for m_, sp_ in masks:
            E_ = np.where(m_, qp(sp_.E, t), E_)
            nu_ = np.where(m_, qp(sp_.nu, t), nu_)
            sy_ = np.where(m_, qp(sp_.sy, t), sy_)
            H_ = np.where(m_, qp(sp_.H, t), H_)
            if sp_.eigen is not None:
                es = np.zeros((nel, nq, 3, 3)) if es is None else es
                for i in range(3):
                    for j in range(3):
                        if sp.sympify(sp_.eigen[i, j]) != 0:
                            es[..., i, j] = np.where(m_, qp(sp_.eigen[i, j], t), es[..., i, j])
        lam_ = E_ * nu_ / ((1 + nu_) * (1 - 2 * nu_))
        mu_ = E_ / (2 * (1 + nu_))
        if es is not None:
            es = es * lam_f
        return lam_, mu_, sy_, H_, es

    def f_int(U, prm, ep, al):
        lam_, mu_, sy_, H_, es = prm
        eps = _sym(pb.interpolate(U).grad)
        sig, ep_n, al_n, dg, n, q = PL.return_map(eps, ep, al, lam_, mu_, sy_, H_, es)
        R = LinearForm(lambda v, w: np.einsum("ij...,ij...->...", np.asarray(w["s"].value), _T(_sym(v.grad)))
                       ).assemble(pb, s=_T(sig))
        return R, (sig, ep_n, al_n, dg, n, q)

    # symmetric gradients of the 30 local P2-vector basis functions, once per path: (nel, 30, 3, 3, nq)
    from scipy.sparse import coo_matrix

    _G = np.stack([0.5 * (bf[0].grad + bf[0].grad.transpose(1, 0, 2, 3)) for bf in pb.basis])  # (30,3,3,nel,nq)
    _G = np.ascontiguousarray(_G.transpose(3, 0, 1, 2, 4))  # (nel, 30, 3, 3, nq)
    _tr = _G[:, :, 0, 0] + _G[:, :, 1, 1] + _G[:, :, 2, 2]  # (nel, 30, nq)
    _edofs = pb.element_dofs.T  # (nel, 30)
    _rows = np.repeat(_edofs, _edofs.shape[1], axis=1).ravel()
    _cols = np.tile(_edofs, (1, _edofs.shape[1])).ravel()
    _Gf = _G.reshape(nel, _G.shape[1], 9 * nq)

    def k_tan(prm, st):
        """Consistent tangent v : C_ep : u, assembled with batched matrix products per element:
            K_e = sum_q dx [a1 tr x tr + a2 (e:e - tr x tr/3) - a3 (n:e) x (n:e)]
        (the same tangent as plasticity.tangent_apply, checked against finite differences; skfem's
        per-pair form calls, 900 per P2 element, cost 0.86 s per assembly on the rocket wall)."""
        lam_, mu_, sy_, H_, _ = prm
        dg, n, q = st[3], st[4], st[5]
        K = lam_ + 2.0 * mu_ / 3.0
        qs = np.where(q > 0, q, 1.0)
        theta = np.where(dg > 0, 1.0 - 3.0 * mu_ * dg / qs, 1.0)
        thetabar = np.where(dg > 0, 1.0 / (1.0 + H_ / (3.0 * mu_)) - (1.0 - theta), 0.0)
        w1 = np.broadcast_to((K - 2.0 * mu_ * theta / 3.0) * wq, (nel, nq))
        w2 = np.broadcast_to(2.0 * mu_ * theta * wq, (nel, nq))
        w2f = np.repeat(w2[:, None, :], 9, axis=1).reshape(nel, 1, 9 * nq)
        Ke = np.matmul(_Gf * w2f, _Gf.transpose(0, 2, 1))
        Ke += np.matmul(_tr * w1[:, None, :], _tr.transpose(0, 2, 1))
        if np.any(dg > 0):
            ne = np.einsum("eqab,ejabq->ejq", n, _G)  # (nel, 30, nq)
            w3 = 2.0 * mu_ * thetabar * wq
            Ke -= np.matmul(ne * w3[:, None, :], ne.transpose(0, 2, 1))
        return coo_matrix((Ke.ravel(), (_rows, _cols)), shape=(N, N)).tocsr()

    # K_el changes only when E or nu read a field or t; otherwise assemble it once (it was rebuilt on
    # every Newton call and every increment's stiffness check: 216 s for a 2078-dof bar)
    el_varies = any(sp.sympify(x).free_symbols for _m, sp_ in masks for x in (sp_.E, sp_.nu))
    kel_cache: dict = {}

    def k_el(prm, key=None):
        if not el_varies and "K" in kel_cache:
            return kel_cache["K"]
        if el_varies and key is not None and key in kel_cache:
            return kel_cache[key]
        z = np.zeros((nel, nq))
        K = k_tan(prm, (None, None, None, z, np.zeros((nel, nq, 3, 3)), np.ones((nel, nq))))
        kel_cache["K" if not el_varies else key] = K
        if el_varies and len(kel_cache) > 2:
            kel_cache.pop(next(iter(kel_cache)))
        return K

    # load path: a transient driver's time grid, else a proportional ramp
    drivers = [kf for kf in P.known if len(kf.times) > 1]
    if drivers:
        path = [(float(t), k, 1.0) for k, t in enumerate(drivers[0].times)]
    elif asm.time_dep and P.t_end and P.steps:
        # loads that depend on t (e.g. load then unload) follow the study's time grid
        drivers = [True]
        grid = np.asarray(P.times, dtype=float) if P.times is not None else np.linspace(0.0, P.t_end, P.steps + 1)
        path = [(float(t_), k, 1.0) for k, t_ in enumerate(grid)]
    else:
        n_inc = max(1, int(spec.increments))
        path = [(0.0, 0, (k + 1) / n_inc) for k in range(n_inc)]
    ep = np.zeros((nel, nq, 3, 3))
    al = np.zeros((nel, nq))
    U = np.zeros(N)
    times, Us, outs = [], _store(), {"plastic_strain": _store(), "von_mises": _store()}
    residuals = _store()  # converged total residual per recorded state: reactions for flux()
    report = {"increments": 0, "newton_iterations": [], "cutbacks": 0, "plastic_volume_fraction": [],
              "path": "driver" if drivers else "ramp", "cutback_steps": [],
              # what each increment reached, so a result can be checked (manager-18 / t2-struct, 2026-11-26)
              "newton_final_residual": [], "newton_tol": None,
              "inner_cg": {"tol": None, "accepted_below": None, "worst_residual": None}}
    c = None
    tol = P.newton_tol
    state_prev = (0.0, 0, 0.0)  # (t, tindex, load factor) of the last converged state

    def newton(U0, t, k, lam_f, ep_, al_):
        nonlocal c
        prm = params(t, k, lam_f)  # also sets ctx.tindex for the generic stiffness/load below
        Kel = k_el(prm, (k, t))
        if getattr(asm, "K_reads_fields", True) or asm.time_dep or "Kg" not in kel_cache:
            Kg = asm.stiffness(t)
            if not getattr(asm, "K_reads_fields", True) and not asm.time_dep:
                kel_cache["Kg"] = Kg
        else:
            Kg = kel_cache["Kg"]
        if c is None:
            # the generic operator holds the elastic stress term as c*K_el (c = +-1 by how the equation
            # was written); the swap is R_gen + c*(f_int - K_el U)
            r = np.random.default_rng(0).standard_normal(N)
            c = 1.0 if float(r @ (Kg @ r)) * float(r @ (Kel @ r)) > 0 else -1.0
        L = lam_f * asm.load(t)
        D, xD = asm.dirichlet(t)
        xD = lam_f * xD
        I = np.setdiff1d(np.arange(N), D)
        U = U0.copy()
        hist = []
        for it in range(P.newton_max_iter):
            Fi, st = f_int(U, prm, ep_, al_)
            R = Kg @ U + L + c * (Fi - Kel @ U)
            rn = float(np.linalg.norm(R[I]))
            # scale: the whole internal force (reactions included) or the load; at equilibrium the
            # free-dof part of f_int cancels to roundoff and cannot serve as the reference
            ref = max(float(np.linalg.norm(Fi)), float(np.linalg.norm(L)), 1e-300)
            done = np.allclose(U[D], xD, rtol=0, atol=1e-14 * max(1.0, float(np.abs(xD).max()) if len(xD) else 1.0))
            hist.append(rn / ref)
            if done and rn <= max(tol, 1e-10) * ref and it > 0:
                st = st + (R,)
                return U, st, hist, True
            J = Kg + c * (k_tan(prm, st) - Kel)
            dU = np.zeros(N)
            dU[D] = xD - U[D]
            rhs = -R[I] - J[I][:, D] @ dU[D]
            try:
                # inexact Newton (Eisenstat-Walker style forcing): the linear solve only has to beat a
                # tenth of Newton's own relative residual; 1e-10 on every iteration cost ~400 PCG
                # iterations per solve on the rocket wall
                # tied to the requested tol (contract r48): a tighter newton.tol tightens the solves
                eta = min(1e-3, max(0.01 * tol, 0.1 * hist[-1])) if it > 0 else 1e-3
                dU[I] = lin_solve(J, rhs, I, Kg, eta)
            except StudyError:
                raise
            except NameError:
                raise  # a bug, never a fallback (silent-except audit, F14)
            except Exception:
                return U, st, hist, False
            if not np.all(np.isfinite(dU)):
                return U, st, hist, False
            # backtracking on ||R_free||: near melting the yield is a few MPa and the tangent nearly
            # singular; full steps overshoot (the rocket wall's first post-burn step wandered at ~1 and
            # ended in NaN). The prescribed part of dU (Dirichlet increment) is always taken whole.
            alpha, Ut = 1.0, None
            for _ in range(8):
                Ut = U + dU if alpha == 1.0 else U + np.where(np.isin(np.arange(N), D), dU, alpha * dU)
                Ft, _st = f_int(Ut, prm, ep_, al_)
                Rt = Kg @ Ut + L + c * (Ft - Kel @ Ut)
                rt = float(np.linalg.norm(Rt[I]))
                if np.isfinite(rt) and rt <= (1 - 1e-4 * alpha) * rn:
                    break
                alpha *= 0.5
            if it == 0:
                Ut = U + dU  # first correction: rn is the old equilibrium's residual (~0), always take it
            U = Ut
            # divergence guard on this increment's corrections only: hist[0] is the residual of the
            # previous equilibrium (the new load enters through the correction), converged to tol, so
            # comparing against it called any ordinary first-yield iterate "diverging" (anvil-ba's
            # blind plasticity case failed at the first yielding increment this way)
            post = hist[1:]
            if len(post) > 3 and post[-1] > 1e3 * min(post):
                return U, st, hist, False
        return U, st, hist, False

    lin = {"pre": None, "I": None, "mode": None, "iters": []}

    def lin_solve(J, rhs, I, Kg, rtol=1e-10):
        """Tangent solves. Small systems: the usual direct path. Large ones: CG preconditioned by an AMG
        hierarchy built ONCE on the elastic operator (constant along the path, well conditioned). A
        fresh AMG on every plastic tangent cost seconds per Newton iteration and stalled near
        melting, where the tangent loses almost all stiffness in the plastic directions (CG at 3e-2
        after 500 iterations). If PCG stalls: direct, if it fits the whole budget."""
        from scipy.sparse.linalg import cg
        from . import solver as LS_

        import os as _os

        A = J[I][:, I].tocsr()
        n, nnz = A.shape[0], A.nnz
        forced = _os.environ.get("ANVIL_SOLVER", "").lower()  # direct | amg: test knob, as in solver.Factor
        if lin["mode"] is None:
            avail_ = LS_.budget() - LS_.used()
            lin["mode"] = ("pcg" if forced == "amg" else "direct" if forced == "direct" else
                           "direct" if LS_.est_direct(n, nnz) <= min(avail_, LS_.direct_max()) else "pcg")
        if lin["mode"] == "direct":
            return _solve(A, rhs, asm, I)
        if lin["pre"] is None or lin["I"] is None or len(lin["I"]) != len(I) or np.any(lin["I"] != I):
            K0 = Kg[I][:, I].tocsr()
            avail0 = LS_.budget() - LS_.used()
            asm.slog.dofs, asm.slog.nnz = max(asm.slog.dofs, n), max(asm.slog.nnz, nnz)
            # capped at direct_max like every other direct solve: uncapped, the factor of trial2's 86k-unknown
            # greave could take the whole budget on top of assembly and the tangent (out of memory in 3 GB)
            if forced != "amg" and LS_.est_direct(n, nnz) <= min(avail0, LS_.direct_max()):
                # the elastic operator factorised once: CG on the tangent then needs a few iterations
                # while plasticity is a modest perturbation (smoothed aggregation on P2 elasticity needed
                # ~400 per solve on the rocket wall)
                from scipy.sparse.linalg import LinearOperator, splu

                lu0 = splu(K0.tocsc())
                lin["pre"] = LinearOperator(K0.shape, matvec=lu0.solve, dtype=float)
                asm.slog.method = "elastic LU (factorised once) preconditioning CG on the plastic tangent"
            else:
                import pyamg

                B = _near_null(asm, I)
                lin["pre"] = pyamg.smoothed_aggregation_solver(K0, B=B, symmetry="symmetric").aspreconditioner()
                asm.slog.method = "pyamg SA on the elastic operator, preconditioning CG on the plastic tangent"
            lin["I"] = I.copy()
        x, info = cg(A, rhs, rtol=rtol, maxiter=1000, M=lin["pre"])
        rel = float(np.linalg.norm(A @ x - rhs)) / max(float(np.linalg.norm(rhs)), 1e-300)
        asm.slog.residuals.append(rel)
        asm.slog.tol = asm.slog.tol if asm.slog.tol is not None else rtol
        asm.slog.accept = max(1e-8, 10 * rtol)  # what this path accepts, stated in the result
        asm.slog.per_solve.append((float(rtol), float(max(1e-8, 10 * rtol))))
        if _os.environ.get("ANVIL_RESIDUAL_AUDIT") and rel > LS_.ITER_TOL:
            from types import SimpleNamespace

            LS_._audit_solve(_os.environ["ANVIL_RESIDUAL_AUDIT"],
                             SimpleNamespace(n=n, A=A, ed=LS_.est_direct(n, nnz), log=asm.slog), rhs, x, rel, -1)
        if info == 0 or rel < max(1e-8, 10 * rtol):
            return x
        avail_ = LS_.budget() - LS_.used()
        ed = LS_.est_direct(n, nnz)
        if ed <= avail_:
            from scipy.sparse.linalg import splu

            asm.slog.method += "; direct fallback where PCG stalled"
            return splu(A.tocsc()).solve(rhs)
        raise StudyError(f"plasticity: the tangent solve did not converge (PCG relative residual {rel:.2e}; a "
                         f"direct solve needs about {ed / 2**30:.2f} GiB, {avail_ / 2**30:.2f} GiB left). The "
                         f"plastic zone has lost nearly all stiffness: check the yield table near this "
                         f"temperature, or use a coarser mesh_size", "solver")

    def rayleigh(U_a, U_b, prm, st):
        d = U_b - U_a
        ke = float(d @ (k_el(prm, None if not el_varies else ("r",)) @ d))
        return float(d @ (k_tan(prm, st) @ d)) / ke if ke > 0 else 1.0

    total = len(path)
    import time as _tm

    loop_t0 = _tm.time()
    for kk, (t, k, lam_f) in enumerate(path):
        t0, k0, f0 = state_prev
        sub = [(t, k, lam_f)]
        halvings = 0
        smallest = None
        while sub:
            tt, kt_, ff = sub[0]
            Un, st, hist, ok = newton(U, tt, kt_, ff, ep, al)
            if ok:
                if halvings:
                    size = (tt - t0) if drivers else (ff - f0)
                    smallest = size if smallest is None else min(smallest, size)
                # the stiffness ratio is only needed to tell collapse from other failures: keep what it
                # needs and compute it on the failure path
                last_inc = (U, Un, (tt, kt_, ff), st) if report["increments"] else None
                U, ep, al = Un, st[1], st[2]
                report["newton_iterations"].append(len(hist))
                report["newton_final_residual"].append(float(hist[-1]) if hist else None)
                report["newton_tol"] = float(max(tol, 1e-10))
                if asm.slog.residuals:
                    report["inner_cg"] = _inner_cg(asm.slog)
                report["increments"] += 1
                state_prev = (tt, kt_, ff)
                t0, k0, f0 = state_prev
                sub.pop(0)
                report["_last_inc"] = last_inc
                continue
            if halvings >= 5:
                # a time-grid step is cut back too: the driving field is interpolated linearly between
                # its grid times (the rocket wall's first post-burn step needed this)
                pvf = pvf_of(al)
                li = report.get("_last_inc")
                rat = rayleigh(li[0], li[1], params(*li[2]), li[3]) if li is not None else 1.0
                if not drivers and pvf > 0.3 and rat < 0.05:
                    raise StudyError(f"load limit reached at about {100 * f0:.1f}% of the applied load (collapse "
                                     f"mechanism): the plastic zone covers {100 * pvf:.0f}% of the volume and the "
                                     f"tangent stiffness fell to {100 * rat:.1f}% of elastic; relative residual history "
                                     f"{[float('%.3g' % h) for h in hist]}", "solver")
                raise StudyError(f"plasticity: Newton did not converge at {'t = %.4g s' % tt if drivers else 'load %.1f%%' % (100 * ff)}"
                                 f" after {halvings} cutbacks; relative residual history {[float('%.3g' % h) for h in hist]}", "solver")
            halvings += 1
            report["cutbacks"] += 1
            if drivers:
                sub.insert(0, (0.5 * (t0 + tt), 0.5 * (k0 + kt_), ff))
            else:
                sub.insert(0, (tt, kt_, 0.5 * (f0 + ff)))
        # converged at this path point: record (and where the solver had to subdivide, r48)
        if halvings:
            report["cutback_steps"].append({"step": len(times), ("time" if drivers else "load_factor"):
                                            float(t if drivers else lam_f), "halvings": halvings,
                                            ("smallest_substep_s" if drivers else "smallest_substep"): float(smallest)})
        times.append(t if drivers else lam_f)
        Us.append(U.copy())
        residuals.append(st[6])
        sig = st[0]
        outs["plastic_strain"].append(al.copy())
        outs["von_mises"].append(PL.von_mises(sig))
        report["plastic_volume_fraction"].append(pvf_of(al))
        # an ETA from the mean time per step so far (Bogdan: progress everywhere there is a wait)
        eta = _eta(loop_t0, kk + 1, total)
        prog(0.1 + 0.8 * (kk + 1) / total, f"plasticity {'step' if drivers else 'increment'} {kk + 1}/{total}: "
                                           f"{report['newton_iterations'][-1]} Newton iterations{eta}")
    report.pop("_last_inc", None)
    if report["cutback_steps"] and drivers:
        report["note"] = ("driving field linearly interpolated within cut steps (an approximation; the "
                          "steps are listed in cutback_steps)")
    report["sign"] = c
    S = Solution(asm, times, Us)
    S.residuals = residuals
    return S, report, {"basis": pb, "tets": tets, **outs}


# ---------------------------------------------------------------- topology optimisation (contract section 39)

TOPO_CHUNK = 2000  # elements per chunk when forming the element blocks (memory, not speed: see below)


def p2_unit_stiffness_chunked(mesh, elem, tets, intorder, lam, mu, chunk: int | None = None):
    """p2_unit_stiffness over element chunks: a Basis per chunk, freed after use. The same integrals on the same
    quadrature, so Ke is identical. Profiled 2026-11-26 (bracket, 15,243 P2 tets): the all-elements basis kept
    336 MiB of per-function gradients for the whole run, and forming Ke made 3-4 more all-elements quadrature
    arrays at once, so set-up peaked at ~1.2 GB traced (85 kB per element) against ~105 MiB of Ke itself."""
    from skfem import Basis

    chunk = int(chunk or TOPO_CHUNK)
    Kes, eds = [], []
    for a in range(0, len(tets), chunk):
        b = Basis(mesh, elem, elements=tets[a:a + chunk], intorder=intorder)
        Ke_, ed_, _r, _c = p2_unit_stiffness(b, lam[a:a + chunk], mu[a:a + chunk], index=False)
        Kes.append(Ke_)
        eds.append(ed_)
        del b
    Ke = np.concatenate(Kes)
    ed = np.concatenate(eds)
    rows = np.repeat(ed, ed.shape[1], axis=1).ravel()
    cols = np.tile(ed, (1, ed.shape[1])).ravel()
    return Ke, ed, rows, cols


def p2_unit_stiffness(pb, lam, mu, index: bool = True):
    """Element stiffness blocks (nel, 30, 30) of P2-vector elasticity on basis pb, and the global
    row/col index arrays: batched products of the symmetric basis gradients (the same integrals the
    generic assembler computes, on the same quadrature)."""
    nel, nq = pb.nelems, pb.X.shape[-1]
    G = np.stack([0.5 * (bf[0].grad + bf[0].grad.transpose(1, 0, 2, 3)) for bf in pb.basis])  # (30,3,3,nel,nq)
    G = np.ascontiguousarray(G.transpose(3, 0, 1, 2, 4))  # (nel, 30, 3, 3, nq)
    tr = G[:, :, 0, 0] + G[:, :, 1, 1] + G[:, :, 2, 2]
    wq = np.asarray(pb.dx)
    lam_ = np.broadcast_to(np.asarray(lam, dtype=float), (nel, nq)) * wq
    mu2 = np.broadcast_to(2.0 * np.asarray(mu, dtype=float), (nel, nq)) * wq
    Gf = G.reshape(nel, G.shape[1], 9 * nq)
    w2f = np.repeat(mu2[:, None, :], 9, axis=1).reshape(nel, 1, 9 * nq)
    Ke = np.matmul(Gf * w2f, Gf.transpose(0, 2, 1)) + np.matmul(tr * lam_[:, None, :], tr.transpose(0, 2, 1))
    ed = pb.element_dofs.T
    if not index:
        return Ke, ed, None, None
    rows = np.repeat(ed, ed.shape[1], axis=1).ravel()
    cols = np.tile(ed, (1, ed.shape[1])).ravel()
    return Ke, ed, rows, cols


@dataclass
class TopoSpec:
    E: Any
    nu: Any
    volume_fraction: float
    penal: float
    rmin: float
    iterations: int
    tol: float
    keep: np.ndarray  # element ids fixed at 1
    void: np.ndarray  # element ids fixed at 0
    symmetry: str | None = None
    crisp: bool = True      # Heaviside projection with beta continuation (Wang, Lazarov, Sigmund 2011)
    beta_max: float = 16.0


SETTLE_WINDOW = 5        # converged: the relative compliance change stayed under tol for this many iterations, at beta_max
MOVE = 0.2  # OC move limit (the ceiling of the per-element move)
# Per-element adaptive move limit ("halve", r104, the default): with projection at high beta a fixed move let the OC
# update flip elements by the full 0.2 every iteration (trial2's cuff: a 2-cycle of 1.5% in compliance for 100
# iterations at beta 16). An element whose step reverses shrinks its move x0.5, one that keeps going grows x1.2,
# within [0.02, 0.2]. Bracket, 100 iterations: settled 0.001639 vs the fixed move's oscillating 0.001810; the cuff
# at 200: 542.7 flat vs 683.6 <-> 693.7. ANVIL_TOPO_MOVE_ADAPT=0 reproduces the fixed move.
MOVE_ADAPT = os.environ.get("ANVIL_TOPO_MOVE_ADAPT", "1") == "1"
MOVE_SHRINK, MOVE_GROW, MOVE_MIN = 0.5, 1.2, 0.02
OC_DAMP = float(os.environ.get("ANVIL_TOPO_OC_DAMP", "0.5"))  # OC exponent (0.5 = the classic sqrt)
STEP_MIN, STEP_MAX = 20, 40  # beta steps after at least STEP_MIN iterations at a beta AND a settled compliance (1 %),
STEP_SETTLE = 0.01           # and at STEP_MAX at the latest, so an oscillating design still reaches beta_max
# The design settled (r104): interior grey (grey elements away from the 0.5 iso-surface, see grey_split) under
# INTERIOR_SETTLED, and under FLIP_SETTLED of the elements crossing 0.1/0.9 per iteration over the settle window.
# Total grey is mostly the cut layer at a settled design (bracket, beta 16: 0.077 of 0.080; the cuff: up to
# ~0.16 of its 0.26 at r 10.5 mm), so a total-grey bar (0.05 before r104) failed thin-walled parts that had settled.
# Neither ever fails a run: verification is the only pass/fail.
INTERIOR_SETTLED = 0.02
FLIP_SETTLED = 0.005
# Flat objective (r104): n = ln(C/C_solid) / ln(1/vf), the exponent in C/C_solid = (1/vf)^n. About 1 for the
# bracket and 0.5-0.8 for trial2's settled soles; 0.02-0.22 for the cuffs held on a thigh-pad foundation, where the
# support's compliance dominates and the layout is weakly determined. Warned only when the design also did not
# settle (sole v2, n 0.002 at vf 0.84, settled and passed). The 0.3 is fitted on 11 records from 3 problems.
FLAT_N = 0.3
# Why not the max element change (before r102): with projection the OC move limit (0.2) pins it, so every trial2 run
# ended "converged: false" at change 0.200 whether its design had settled (soles, grey 0.03, verified pass) or not
# (cuffs, grey 0.22-0.24, failed). Compliance settling is what the criterion is meant to say.


def _rel_changes(hist: list, n: int) -> list:
    c = [h["compliance"] for h in hist[-(n + 1):]]
    return [abs(c[k] - c[k - 1]) / max(abs(c[k]), 1e-300) for k in range(1, len(c))]


def _settled(hist: list, n: int, tol: float) -> bool:
    r = _rel_changes(hist, n)
    return len(r) >= n and max(r) < tol


def solve_topology(P: Problem, spec: TopoSpec, prog=None, history_cb=None):
    """SIMP compliance minimisation at a volume fraction (contract section 39).

    K(rho) = K_gen + sum_e (s_e - 1) K_e with s_e = Emin + rho_e^p (1 - Emin), Emin = 1e-9: the generic
    operator holds the full-density elastic term (the block's stress compiled as elastic), the swap
    scales it per element. Density filter: cone weights between element centroids within rmin,
    volume-weighted; OC update, move 0.2, volume constraint by element volume. Supports must be
    homogeneous (compliance = F.u). Returns (Solution at the final design, report, densities)."""
    import time
    from scipy.sparse import coo_matrix
    from scipy.spatial import cKDTree

    from . import solver as LS

    prog = prog or (lambda f, m: None)
    asm = Assembler(P)
    if asm.nonlinear or asm.dtype != np.float64 or asm.scalar or P.order != 2:
        raise NotSupported("topology optimisation on a nonlinear, complex, scalar or P1 equation")
    if P.comp.has_dt or P.rigid or P.contacts:
        raise NotSupported("topology optimisation with dt(), rigid boundaries or contact")
    mesh, N = P.mesh, asm.basis.N
    tets = np.unique(np.concatenate([np.asarray(s_.elements) for s_ in P.subs]))
    # quadrature points, weights and element volumes from a P1 basis on the SAME quadrature (4 functions, not
    # 30: the full P2-vector basis held 336 MiB of gradients for 15k elements); the P2 basis is built only if
    # E or nu depend on a known field (its interpolation needs that basis), and freed after
    from skfem import ElementTetP1

    pb = Basis(mesh, ElementTetP1(), elements=tets, intorder=asm.intorder)
    nel, nq = len(tets), pb.X.shape[-1]
    W = _QP(pb.global_coordinates().value)

    def qp(expr):
        e = sp.sympify(expr)
        if not e.free_symbols:
            return np.full((nel, nq), float(e))
        full = Basis(mesh, asm.elem, elements=tets, intorder=asm.intorder)
        try:
            return np.broadcast_to(_ev(asm.ctx.lam(e), W, 0.0, None, asm.ctx._known_vals(full)),
                                   (nel, nq)).astype(float)
        finally:
            del full

    E_, nu_ = qp(spec.E), qp(spec.nu)
    lam_ = E_ * nu_ / ((1 + nu_) * (1 - 2 * nu_))
    mu_ = E_ / (2 * (1 + nu_))
    mem = nel * 900 * 8 * 3
    avail = LS.budget() - LS.used()
    if mem > avail:
        raise StudyError(f"topology optimisation needs about {mem / 2**30:.2f} GiB for {nel} element stiffness blocks, "
                         f"over the {avail / 2**30:.2f} GiB left; use a coarser mesh_size", "budget")
    Ke, ed, rows, cols = p2_unit_stiffness_chunked(mesh, asm.elem, tets, asm.intorder, lam_, mu_)
    Kg = asm.stiffness(0.0)
    L = asm.load(0.0)
    D, xD = asm.dirichlet(0.0)
    if len(xD) and np.abs(xD).max() > 0:
        raise NotSupported("topology optimisation with a non-zero prescribed displacement (compliance needs "
                           "homogeneous supports; apply the load as a force or traction)")
    I = np.setdiff1d(np.arange(N), D)
    F = -L
    # The reduced operator A(rho) = (K_gen + sum_e (s_e - 1) K_e)[I][:, I] on a FIXED sparsity pattern: a scatter
    # map from each element-block entry to its slot in A's data, built once. Each iteration is then one bincount
    # into the pattern. Profiled 2026-11-26: rebuilding it per iteration (COO -> CSR, K + Kd, K[I][:, I], the
    # D A D scaling) made 4-5 full-operator copies per iteration, and the int64 rows/cols stayed all run.
    # The pattern: K_gen's own, plus the few element-block entries its CSR dropped (entries that summed to an exact
    # zero are pruned), merged in a first pass. Both passes run in element chunks (int32 results), so the set-up
    # adds no all-elements int64 temporaries (a first version's np.unique over them cost ~100 MiB at 15k elements).
    red = np.full(N, -1, dtype=np.int64)
    red[I] = np.arange(len(I))
    nI = len(I)
    A0 = Kg[I][:, I].tocsr()
    A0.sum_duplicates()
    A0.sort_indices()
    del Kg
    g_row = np.repeat(np.arange(nI, dtype=np.int64), np.diff(A0.indptr))
    keys_g = g_row * nI + A0.indices
    del g_row
    nloc = Ke.shape[1] * Ke.shape[2]
    step = TOPO_CHUNK * nloc

    def chunk_keys(c0):
        rr = red[rows[c0:c0 + step]]
        cc = red[cols[c0:c0 + step]]
        ok = np.flatnonzero((rr >= 0) & (cc >= 0))
        return ok, rr[ok] * nI + cc[ok]

    missing = []
    for c0 in range(0, len(rows), step):
        _ok, k_ = chunk_keys(c0)
        ps = np.minimum(np.searchsorted(keys_g, k_), len(keys_g) - 1)
        miss = k_[keys_g[ps] != k_]
        if len(miss):
            missing.append(np.unique(miss))
    if missing:
        extra = np.unique(np.concatenate(missing))
        keys = np.union1d(keys_g, extra)
        data0 = np.zeros(len(keys))
        data0[np.searchsorted(keys, keys_g)] = A0.data
    else:
        keys, data0 = keys_g, A0.data
    del missing, keys_g, A0
    a_row = (keys // nI).astype(np.int32)
    a_ind = (keys % nI).astype(np.int32)
    a_ptr = np.concatenate([[0], np.cumsum(np.bincount(a_row, minlength=nI))]).astype(np.int64)
    sel_l, pos_l = [], []
    for c0 in range(0, len(rows), step):
        ok, k_ = chunk_keys(c0)
        sel_l.append((ok + c0).astype(np.int64))
        pos_l.append(np.searchsorted(keys, k_).astype(np.int32))
    sel, pos = np.concatenate(sel_l), np.concatenate(pos_l)
    del sel_l, pos_l, keys, rows, cols
    Ke_flat = Ke.reshape(-1)
    vol_e = np.asarray(pb.dx).sum(axis=1)
    cen = mesh.p[:, mesh.t[:, tets]].mean(axis=1).T  # (nel, 3)
    tree = cKDTree(cen)
    Hd = tree.sparse_distance_matrix(tree, spec.rmin, output_type="coo_matrix")
    w = np.maximum(0.0, spec.rmin - Hd.data)
    keep_d = (w > 0) | (Hd.row == Hd.col)
    H = coo_matrix((np.where(Hd.row == Hd.col, spec.rmin, w)[keep_d], (Hd.row[keep_d], Hd.col[keep_d])),
                   shape=(nel, nel)).tocsr()
    HV = H.multiply(vol_e[None, :]).tocsr()  # volume-weighted
    Hs = np.asarray(HV.sum(axis=1)).ravel()
    mirror = None
    if spec.symmetry:
        ax = {"YZ": 0, "XZ": 1, "XY": 2}[spec.symmetry]
        mc = cen.copy()
        mc[:, ax] *= -1
        dist, mirror = tree.query(mc)
    fixed1 = np.zeros(nel, dtype=bool)
    fixed1[spec.keep] = True
    fixed0 = np.zeros(nel, dtype=bool)
    fixed0[spec.void] = True
    free_e = ~(fixed1 | fixed0)
    Emin, p = 1e-9, spec.penal
    x = np.full(nel, spec.volume_fraction)
    x[fixed1], x[fixed0] = 1.0, 0.0
    Vtot = vol_e.sum()

    eta = 0.5
    state = {"beta": 1.0 if spec.crisp else 0.0}

    def proj(xt):
        b = state["beta"]
        if b <= 0:
            return xt
        return (np.tanh(b * eta) + np.tanh(b * (xt - eta))) / (np.tanh(b * eta) + np.tanh(b * (1 - eta)))

    def dproj(xt):
        b = state["beta"]
        if b <= 0:
            return np.ones_like(xt)
        return b * (1 - np.tanh(b * (xt - eta)) ** 2) / (np.tanh(b * eta) + np.tanh(b * (1 - eta)))

    def filt_raw(xx):
        return np.asarray(HV @ xx).ravel() / Hs

    def filt(xx):
        xp = proj(filt_raw(xx))
        xp[fixed1], xp[fixed0] = 1.0, 0.0
        return xp

    def grey(xp):
        return float(((xp > 0.1) & (xp < 0.9)).mean())

    # face neighbours among the design elements (for the grey split)
    _ft = np.asarray(mesh.t2f)[:, tets].ravel()
    _el = np.repeat(np.arange(nel)[None, :], 4, axis=0).ravel()
    _o = np.argsort(_ft, kind="stable")
    _fs, _es = _ft[_o], _el[_o]
    _pair = np.flatnonzero(_fs[1:] == _fs[:-1])
    _a, _b = _es[_pair], _es[_pair + 1]
    ADJ = coo_matrix((np.ones(2 * len(_a)), (np.r_[_a, _b], np.r_[_b, _a])), shape=(nel, nel)).tocsr()
    _fp = mesh.p[:, mesh.facets[:, _fs[_pair]]]  # (3 coords, 3 vertices, pairs)
    _farea = 0.5 * np.linalg.norm(np.cross(_fp[:, 1] - _fp[:, 0], _fp[:, 2] - _fp[:, 0], axis=0), axis=0)

    def grey_layer(xp):
        """(grey mask, cut-layer mask): see grey_split."""
        g = (xp > 0.1) & (xp < 0.9)
        side = xp >= 0.5
        n_in, n_out = ADJ @ side.astype(float), ADJ @ (~side).astype(float)
        cut = (side & (n_out > 0)) | (~side & (n_in > 0))
        both = ((ADJ @ (xp >= 0.9).astype(float)) > 0) & ((ADJ @ (xp <= 0.1).astype(float)) > 0)
        return g, g & (cut | both)

    def grey_split(xp):
        """(total, cut layer, interior) grey fractions. The cut layer: grey elements with a face neighbour on the
        other side of 0.5, or with both a solid (>= 0.9) and a void (<= 0.1) neighbour; the filter's band around
        the iso-surface puts them there at any settled design. Interior grey is the rest: material undecided."""
        g, layer = grey_layer(xp)
        return float(g.mean()), float(layer.mean()), float((g & ~layer).mean())

    topo_log = {"path": None, "iterations": []}
    warm = {"x": None}

    def topo_iterative(A, b):
        """SIMP spans a 1e9 stiffness contrast; plain AMG-CG stalled on it (bracket, 61k unknowns:
        residual 4.7e-4 after 501 iterations). Symmetric diagonal scaling D^-1/2 A D^-1/2 removes most of the
        contrast; the rigid-body near-null space is scaled to match (A B ~ 0 -> (DAD)(B/d) ~ 0); CG starts from
        the previous design iteration's solution. tol 1e-8: compared head to head with the direct solve."""
        import pyamg

        d = 1.0 / np.sqrt(np.maximum(A.diagonal(), 1e-300))
        # D A D by scaling the data on the fixed pattern: one array, not three matrix products
        As = csr_matrix((A.data * d[a_row] * d[A.indices], A.indices, A.indptr), shape=A.shape)
        B = _near_null(asm, I)
        Bs = None if B is None else np.ascontiguousarray(B / d[:, None])
        ml = pyamg.smoothed_aggregation_solver(As, B=Bs, symmetry="symmetric")
        res = []
        x0 = None if warm["x"] is None else warm["x"] / d

        class _Diverged(Exception):
            pass

        def watch(_xk):
            # stop a CG whose residual has grown DIVERGE_FACTOR over its start (trial2's cuff with a soft Robin
            # support: 8.6e11 after 3001 iterations). Slow progress is NOT stopped early: a "no new minimum in N"
            # rule stopped a slab still converging (5.9e-5 x its start at 562 iterations); it keeps maxiter
            if len(res) > 2 and res[-1] > DIVERGE_FACTOR * res[0]:
                raise _Diverged()

        diverged = False
        try:
            ys = LS.amg_cg(As, ml, Bs, b * d, x0, TOPO_ITER_TOL, 3000, res, callback=watch)
            x = ys * d
            rel = float(np.linalg.norm(b - A @ x) / max(np.linalg.norm(b), 1e-300))
        except _Diverged:
            diverged, x, rel = True, None, float(res[-1] / max(res[0], 1e-300)) if res else float("inf")
        topo_log["iterations"].append(len(res))
        if diverged or rel > 10 * TOPO_ITER_TOL:
            r0 = float(res[0]) if res else float("nan")
            hist = {"iterations": len(res), "first": r0, "last": float(res[-1]) if res else None,
                    "best": float(min(res)) if res else None, "design_iteration": len(topo_log["iterations"])}
            topo_log.setdefault("cg_failures", []).append(hist)
            # the direct solve when it fits under the cap (a solve child only: an overrun is a MemoryError there)
            est = LS.est_direct(A.shape[0], A.nnz)
            room = LS.budget() - LS.used()
            if LS._rlimited() and est <= LS.TRY_DIRECT_RATIO * room:
                try:
                    x = topo_direct(A, b)
                    topo_log["path"] = "direct (after scaled-AMG CG " + ("diverged" if diverged else "stalled") + ")"
                    warm["x"] = x
                    return x
                except MemoryError:
                    topo_log["direct_retry"] = "out of memory under the cap"
            how = (f"diverged (residual {hist['last'] / max(r0, 1e-300):.2g}x its start after {len(res)} iterations)"
                   if diverged else f"did not converge (relative residual {rel:.2e} after {len(res)} iterations)")
            why_not = ("ran out of memory under the cap" if topo_log.get("direct_retry") else
                       "was not tried: no memory cap in this process (solves run in a capped child)"
                       if not LS._rlimited() else "does not fit")
            err = StudyError(f"topology solve {how}: the scaled-AMG preconditioner failed on this operator, and the "
                             f"direct solve ({est / 2**30:.2f} GiB estimated, {room / 2**30:.2f} GiB left) {why_not}"
                             ". Soft (Robin) supports and very thin designs make it ill-conditioned; a stiffer "
                             "support or a coarser mesh helps", "solver")
            err.topology = {"linear_solver": dict(topo_log), "design_iteration": hist["design_iteration"]}
            raise err
        warm["x"] = x
        return x

    from scipy.sparse import csr_matrix

    def topo_direct(A, b):
        """SuperLU on this operator, whatever ANVIL_SOLVER says: the fallback after a failed CG (the generic
        Factor would honour a forced "amg" and stall again). Its residual is recorded beside the CG's."""
        from scipy.sparse.linalg import splu

        x = splu(A.tocsc()).solve(b)
        topo_log.setdefault("direct_residuals", []).append(
            float(np.linalg.norm(b - A @ x) / max(np.linalg.norm(b), 1e-300)))
        return x

    def solve_u(xp):
        s_e = Emin + xp ** p * (1 - Emin)
        w_ = np.repeat(s_e - 1.0, nloc)[sel] * Ke_flat[sel]
        data = data0 + np.bincount(pos, weights=w_, minlength=len(data0))
        del w_
        A = csr_matrix((data, a_ind, a_ptr), shape=(nI, nI))
        U = np.zeros(N)
        if topo_log["path"] is None:
            import os as _os

            forced = _os.environ.get("ANVIL_SOLVER", "").lower()
            fits = LS.est_direct(A.shape[0], A.nnz) <= LS.budget() - LS.used()
            topo_log["path"] = "direct" if (forced == "direct" or (fits and forced != "amg")) else "scaled-amg-cg"
        path = topo_log["path"]
        U[I] = (_solve(A, F[I], asm, I) if path == "direct" else
                topo_direct(A, F[I]) if path.startswith("direct (after") else topo_iterative(A, F[I]))
        return U, s_e

    def comp_and_sens(xp):
        U, s_e = solve_u(xp)
        ue = U[ed]
        ce = np.einsum("ei,eij,ej->e", ue, Ke, ue)
        c = float(F @ U)
        dc = -p * xp ** (p - 1) * (1 - Emin) * ce
        return c, dc, U

    c_solid, _, _ = comp_and_sens(np.ones(nel))
    xPhys = filt(x)
    hist, times_it = [], []
    import resource
    peak0 = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    topo_t0 = time.time()  # the ETA counts optimiser iterations only (not the set-up before them)
    mv = np.full(x.shape, MOVE)
    last_d = np.zeros(x.shape)
    g_prev, lay_prev = grey_layer(xPhys)
    for it in range(spec.iterations):
        t0 = time.time()
        c, dc, U = comp_and_sens(xPhys)
        dv = vol_e.copy()
        # chain rule through the projection and the filter: d xPhys_i / d x_j = H'(xt_i) HV_ij / Hs_i
        dp = dproj(filt_raw(x))
        dc = np.asarray(HV.T @ (dc * dp / Hs)).ravel()
        dv = np.asarray(HV.T @ (dv * dp / Hs)).ravel()
        if mirror is not None:
            dc = 0.5 * (dc + dc[mirror])
            dv = 0.5 * (dv + dv[mirror])
        dc = np.minimum(dc, -1e-300)
        l1, l2 = 0.0, 1e12
        move = mv if MOVE_ADAPT else MOVE
        target = spec.volume_fraction * Vtot
        while (l2 - l1) / (l1 + l2 + 1e-300) > 1e-4:
            lm = 0.5 * (l1 + l2)
            xn = np.clip(x * (-dc / dv / lm) ** OC_DAMP, np.maximum(0.0, x - move), np.minimum(1.0, x + move))
            xn[fixed1], xn[fixed0] = 1.0, 0.0
            xp_ = filt(xn)
            if float(vol_e @ xp_) > target:
                l1 = lm
            else:
                l2 = lm
        change = float(np.abs(xn[free_e] - x[free_e]).max()) if free_e.any() else 0.0
        if MOVE_ADAPT:
            # an element whose step reverses direction is oscillating: shrink its move; one that keeps going grows back
            d = xn - x
            flip = d * last_d < 0
            mv = np.clip(np.where(flip, mv * MOVE_SHRINK, mv * MOVE_GROW), MOVE_MIN, MOVE)
            last_d = d
        x, xPhys = xn, xp_
        stepped = False
        since = it + 1 - state.get("last_step", 0)
        if spec.crisp and state["beta"] < spec.beta_max and since >= STEP_MIN and (
                since >= STEP_MAX or _settled(hist + [{"compliance": c}], SETTLE_WINDOW, STEP_SETTLE)):
            # continuation (r102): sharpen only a design that has settled at this beta, within STEP_MAX
            state["beta"] = min(2.0 * state["beta"], spec.beta_max)
            state["last_step"] = it + 1
            xPhys = filt(x)
            stepped = True
            if state["beta"] >= spec.beta_max:
                state["at_max_from"] = it + 1
        dt_ = time.time() - t0
        times_it.append(dt_)
        g_now, lay_now = grey_layer(xPhys)
        # crossings of 0.1/0.9 outside the cut layer (at this iteration and the one before): the layer's own elements jitter across 0.1/0.9 at a settled
        # design (bracket, 100 iterations: 0.76% of all elements per iteration, interior grey 0.001, verified pass)
        hist.append({"iteration": it + 1, "compliance": c, "volume_fraction": float(vol_e @ xPhys) / Vtot,
                     "change": change, "seconds": round(dt_, 3), "beta": state["beta"], "grey": float(g_now.mean()),
                     "grey_flips": float(((g_now != g_prev) & ~lay_now & ~lay_prev).mean()),
                     "grey_flips_all": float((g_now != g_prev).mean()),
                     # a surface that keeps sliding never shows in grey_flips (its elements are in the layer when
                     # they flip): the share of the layer that is new to it (manager-18, info only)
                     "cut_layer_churn": float((lay_now & ~lay_prev).sum() / max(int(lay_now.sum()), 1))})
        g_prev, lay_prev = g_now, lay_now
        at_max = (not spec.crisp) or state["beta"] >= spec.beta_max
        if history_cb:
            history_cb(hist[-1])
        prog(0.1 + 0.8 * (it + 1) / spec.iterations,
             f"topology iteration {it + 1}/{spec.iterations}: compliance {c:.4g}, change {change:.3g}"
             + _eta(topo_t0, it + 1, spec.iterations))
        if change < spec.tol and it >= 2 and at_max and not stepped:
            # the early stop keeps its pre-r102 rule (the max element change; with projection the move limit pins
            # it, so it ends only unprojected runs). A compliance-settled stop ended SIMP runs while the design was
            # still moving (compliance flattens well before the densities do)
            state["converged"] = True
            break
    if not state.get("converged"):
        if spec.crisp and "at_max_from" not in state and state["beta"] < spec.beta_max:
            state["converged"] = False  # never sharpened to beta_max: not converged however flat compliance is
        else:
            hm = hist[state.get("at_max_from", 0):] if spec.crisp else hist
            state["converged"] = _settled(hm, SETTLE_WINDOW, spec.tol)
    c_final, _, U = comp_and_sens(xPhys)
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    at_max_its = (len(hist) - state["at_max_from"]) if "at_max_from" in state else (0 if spec.crisp else len(hist))
    settle = {"criterion": ("max element change < tol (the run stopped early), or the relative compliance change "
                            "< tol over the last %d iterations at beta_max" % SETTLE_WINDOW),
              "tol": spec.tol, "iterations_at_beta_max": at_max_its,
              "last_relative_changes": [float(v) for v in _rel_changes(hist, SETTLE_WINDOW)],
              "budget_ended_schedule": bool(spec.crisp and state["beta"] < spec.beta_max)}
    g_, g_layer, g_int = grey_split(xPhys)
    # crossings per iteration over the settle window; a beta step re-projects every element at once, so an
    # iteration that stepped is left out
    flips = [h["grey_flips"] for k, h in enumerate(hist) if k >= len(hist) - SETTLE_WINDOW
             and not (k > 0 and h["beta"] != hist[k - 1]["beta"])]
    flip_ = float(np.mean(flips)) if flips else 0.0
    flip_all = float(np.mean([h["grey_flips_all"] for k, h in enumerate(hist) if k >= len(hist) - SETTLE_WINDOW
                              and not (k > 0 and h["beta"] != hist[k - 1]["beta"])] or [0.0]))
    churn = float(np.mean([h["cut_layer_churn"] for k, h in enumerate(hist) if k >= len(hist) - SETTLE_WINDOW
                           and not (k > 0 and h["beta"] != hist[k - 1]["beta"])] or [0.0]))
    design_settled = g_int < INTERIOR_SETTLED and flip_ < FLIP_SETTLED
    # half-width of the grey band in FILTERED density (proj(0.5 + d) = 0.9); a cone filter's slope across an
    # interface is 1/r, so the band is 2 d r thick (0.137 r at beta 16)
    lo_, hi_ = 0.0, 0.5
    for _ in range(60):
        mid_ = 0.5 * (lo_ + hi_)
        lo_, hi_ = (mid_, hi_) if float(proj(np.array([0.5 + mid_]))[0]) < 0.9 else (lo_, mid_)
    band_d = 0.5 * (lo_ + hi_)
    # the grey the band leaves at a settled design: interface area x band thickness / design volume. The area is
    # the element faces between the two sides of 0.5 (inside the domain only: no band on the domain boundary); a
    # staircase, so it overstates a smooth surface's area and the figure is an upper bound
    _sd = xPhys >= 0.5
    iface_area = float(_farea[_sd[_a] != _sd[_b]].sum())
    band_expected = min(1.0, iface_area * 2 * band_d * spec.rmin / float(Vtot))
    vf_ = float(vol_e @ xPhys) / Vtot
    ratio_ = c_final / c_solid
    n_flat = (float(np.log(ratio_) / np.log(1.0 / vf_)) if (vf_ < 0.95 and c_final > c_solid) else None)
    warn_flat = None
    if n_flat is not None and n_flat < FLAT_N and not design_settled:
        warn_flat = (f"the objective barely depends on the design (C only {ratio_ - 1:.1%} above the fully solid "
                     f"domain at volume fraction {vf_:.2f}, n {n_flat:.2f} < {FLAT_N:g}): the support or foundation "
                     "dominates, so the layout is weakly determined and the remaining grey will not resolve")
    warn_settle = None
    if not state.get("converged") or not design_settled:
        why = []
        if settle["budget_ended_schedule"]:
            why.append(f"the {spec.iterations}-iteration budget ended the sharpening at beta {state['beta']:g} of "
                       f"{spec.beta_max:g}")
        elif not state.get("converged"):
            why.append(f"compliance still moving at the end ({max(settle['last_relative_changes'] or [0]):.2%} per "
                       f"iteration; {at_max_its} iterations at beta {spec.beta_max:g})")
        if not design_settled:
            why.append(("objective settled, design not settled: " if state.get("converged") else "")
                       + f"{flip_:.1%} of elements away from the surface cross 0.1/0.9 each iteration, interior grey {g_int:.3f} "
                       f"(total grey {g_:.2f}, {g_layer:.2f} of it the layer the 0.5 surface cuts)")
        warn_settle = ("the design did not settle: " + "; ".join(why) + ". The extracted part may not carry the "
                       "loads the optimiser computed (verification will say); raise iterations")
    report = {"objective": "compliance", "iterations": len(hist), "converged": bool(state.get("converged")),
              "convergence": settle, **({"settle_warning": warn_settle} if warn_settle else {}),
              "compliance": c_final, "compliance_solid": c_solid, "ratio_to_solid": c_final / c_solid,
              "volume_fraction": float(vol_e @ xPhys) / Vtot, "target_volume_fraction": spec.volume_fraction,
              "history": hist, "seconds_per_iteration": float(np.mean(times_it)) if times_it else 0.0,
              "peak_rss_GiB": round(peak / 2**20, 3), "peak_rss_growth_GiB": round((peak - peak0) / 2**20, 3),
              "elements": nel, "dofs": N, "filter_radius_m": spec.rmin, "penal": p,
              "grey_fraction": g_, "grey_fraction_first": hist[0]["grey"] if hist else None,
              "grey": {"total": g_, "cut_layer": g_layer, "interior": g_int, "flip_fraction": flip_,
                       "design_settled": bool(design_settled), "interior_settled_below": INTERIOR_SETTLED,
                       "flip_settled_below": FLIP_SETTLED, "band_halfwidth_filtered": band_d,
                       "band_thickness_m": 2 * band_d * spec.rmin, "flip_fraction_all": flip_all,
                       "cut_layer_churn": churn,
                       "interface_area_m2": iface_area, "expected_band_max": band_expected},
              "flat_objective": {"ratio_to_solid": ratio_, "n": n_flat, "threshold_n": FLAT_N,
                                 **({"warning": warn_flat} if warn_flat else {})},
              "linear_solver": {"path": topo_log["path"], "cg_iterations": topo_log["iterations"] or None},
              "projection": {"crisp": spec.crisp, "beta_final": state["beta"]},
              "note": "the optimiser's own numbers on the density field; the verified answer is a normal "
                      "solve on the extracted shape (section 39)"}
    return Solution(asm, [0.0], [U]), report, {"tets": tets, "density": xPhys, "basis": pb}
