"""Numeric evaluation of expressions over a solved field (integral(), checks)."""

from __future__ import annotations

import numpy as np
import sympy as sp
from skfem import Basis, FacetBasis, Functional

from .expr import COORDS, IDENT, NotSupported, StudyError


def numeval(e, w, env: dict, field, fdat, normal=None, t: float = 0.0):
    """Evaluate e at quadrature points. env: name -> SI value (float or vector).
    field/fdat: one field name and its skfem DiscreteField, or dicts name -> data."""
    qshape = w.x[0].shape
    fmap = field if isinstance(field, dict) else ({field: fdat} if field else {})

    def rec(e):
        if isinstance(e, sp.Number) or e in (sp.pi, sp.E):
            return np.full(qshape, float(e))
        if e == IDENT:
            return np.broadcast_to(np.eye(3)[:, :, None, None], (3, 3) + qshape)
        if isinstance(e, sp.Symbol):
            n = e.name
            if n == "n":
                if normal is None:
                    raise StudyError("the normal n only exists on surfaces")
                return normal
            if n in ("x", "y", "z"):
                return w.x["xyz".index(n)]
            if n == "t":
                return np.full(qshape, t)
            if n in fmap:
                return fmap[n].value
            if n not in env or env[n] is None:
                raise StudyError(f"{n!r} has no value here")
            v = np.asarray(env[n], dtype=float)
            return np.broadcast_to(v.reshape(v.shape + (1,) * len(qshape)), v.shape + qshape)
        if isinstance(e, sp.Add):
            return sum(rec(a) for a in e.args)
        if isinstance(e, sp.Mul):
            out = None
            for a in e.args:
                r = rec(a)
                if out is None:
                    out = r
                elif out.ndim > len(qshape) and r.ndim > len(qshape):
                    raise StudyError("product of two non-scalars; use dot()")
                else:
                    out = out * r
            return out
        if isinstance(e, sp.Pow):
            return rec(e.base) ** rec(e.exp)
        if isinstance(e, sp.Function):
            name = type(e).__name__
            if name == "grad":
                a = e.args[0]
                if isinstance(a, sp.Symbol) and a.name in fmap:
                    return fmap[a.name].grad
                if not (a.free_symbols & {sp.Symbol(f) for f in fmap}):
                    return np.zeros(np.shape(rec(a))[:-len(qshape)] + (3,) + qshape) if a.free_symbols else np.zeros((3,) + qshape)
                raise NotSupported(f"grad of a compound expression in post-processing: {e}")
            if name == "sym_grad":
                g = rec(sp.Function("grad")(e.args[0]))
                return 0.5 * (g + np.swapaxes(g, 0, 1))
            if name == "dot":
                a, b = rec(e.args[0]), rec(e.args[1])
                na, nb = a.ndim - len(qshape), b.ndim - len(qshape)
                if na == 1 and nb == 1:
                    return np.einsum("i...,i...->...", a, b)
                if na == 2 and nb == 1:
                    return np.einsum("ij...,j...->i...", a, b)
                if na == 1 and nb == 2:
                    return np.einsum("i...,ij...->j...", a, b)
                if na == 2 and nb == 2:
                    return np.einsum("ij...,jk...->ik...", a, b)
                raise StudyError(f"dot of unsupported ranks: {e}")
            if name == "vec":
                return np.stack([np.broadcast_to(rec(a), qshape) for a in e.args])
            if name == "tr":
                a = rec(e.args[0])
                return a[0, 0] + a[1, 1] + a[2, 2]
            if name in ("div", "laplacian", "dt", "integral"):
                raise NotSupported(f"{name}() inside a post-processed integral: {e}")
            args = [rec(a) for a in e.args]
            f = sp.lambdify(sp.symbols("a0:%d" % len(args)), e.func(*sp.symbols("a0:%d" % len(args))), "numpy")
            return f(*args)
        raise StudyError(f"cannot evaluate {e}")

    return rec(e)


def integrate(e, mesh, element, U, facets, env, field, t=0.0, intorder=4, elements=None, more=None) -> float:
    """integral of scalar e over the volume (facets None; optionally only `elements`) or over facets.
    `more`: further fields on the same mesh, [(name, element, U)], interpolated at the same points."""
    if facets is None:
        b = Basis(mesh, element, intorder=intorder, elements=elements)
    else:
        b = FacetBasis(mesh, element, facets=facets, intorder=intorder)
    uh = b.interpolate(U) if U is not None else None
    extra = {}
    for name, el, Um in (more or []):
        bb = (Basis(mesh, el, elements=b.tind, quadrature=b.quadrature) if facets is None
              else FacetBasis(mesh, el, facets=b.find, quadrature=b.quadrature))
        extra[f"__m_{name}"] = bb.interpolate(Um)

    @Functional
    def f(w):
        nrm = w.n if facets is not None else None
        fm = {}
        if uh is not None and field:
            fm[field] = w["u"]
        for name, _el, _U in (more or []):
            fm[name] = w[f"__m_{name}"]
        r = numeval(e, w, env, fm, None, nrm, t)
        if np.ndim(r) == 0:
            r = np.full(w.x[0].shape, float(r))
        if r.ndim != w.x[0].ndim:
            raise StudyError(f"integral() of a non-scalar: {e}")
        return r

    kw = dict(extra)
    if uh is not None:
        kw["u"] = uh
    return float(f.assemble(b, **kw))
