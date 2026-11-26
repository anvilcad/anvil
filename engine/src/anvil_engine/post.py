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
        if isinstance(e, (sp.Max, sp.Min)):
            # pointwise at the quadrature points (trial2: a compression-only foundation reaction
            # integral(kw*max(-dot(u, n), 0), face) failed "cannot evaluate Max(0, -dot(u, n))": sympy's Max and
            # Min are not Functions). Scalars only: the max of a vector is ambiguous
            parts = [rec(a) for a in e.args]
            for a, r in zip(e.args, parts):
                if np.ndim(r) > len(qshape):
                    raise StudyError(f"{'max' if isinstance(e, sp.Max) else 'min'}() of a non-scalar in a "
                                     f"post-processed integral: {a}; take a component or a norm first")
            out = np.broadcast_to(parts[0], qshape).astype(float)
            for r in parts[1:]:
                out = (np.maximum if isinstance(e, sp.Max) else np.minimum)(out, np.broadcast_to(r, qshape))
            return out
        if isinstance(e, sp.Function):
            name = type(e).__name__
            if name == "grad":
                a = e.args[0]
                if isinstance(a, sp.Symbol) and a.name in fmap:
                    return fmap[a.name].grad
                if not (a.free_symbols & {sp.Symbol(f) for f in fmap}):
                    return np.zeros(np.shape(rec(a))[:-len(qshape)] + (3,) + qshape) if a.free_symbols else np.zeros((3,) + qshape)
                raise NotSupported(f"grad of a compound expression in post-processing: {e}")
            if name == "interp":
                xv = rec(e.args[0])
                tx, ty = (np.asarray(env[a.name], dtype=float).ravel() for a in e.args[1:3])
                return np.interp(xv, tx, ty)
            if name == "curl":
                a = e.args[0]
                if isinstance(a, sp.Symbol) and a.name in fmap and hasattr(fmap[a.name], "curl"):
                    return fmap[a.name].curl
                raise NotSupported(f"curl of a compound expression in post-processing: {e}")
            if name == "cross":
                a, b = rec(e.args[0]), rec(e.args[1])
                return np.stack([a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]])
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


_BASES: dict = {}


def dry_check(e, fields: dict, values: dict, surface: bool) -> None:
    """Evaluate e once on a fake 2x2 block of quadrature points, with every field given a value and gradient
    of its shape (fields: name -> shape, () for a scalar) and every other name its value (or 1.0). Raises what
    the real post-processing would raise for the expression's STRUCTURE (an unsupported operator inside an
    integral, a non-scalar where a scalar is needed), so validate reports it before a long solve instead of
    after it (trial2: integral(max(...)) validated, then failed after a 20 s solve). Numbers are not judged."""
    from types import SimpleNamespace

    q = (2, 2)
    w = SimpleNamespace(x=np.full((3,) + q, 0.01))
    fmap = {}
    for n, shape in fields.items():
        shape = tuple(shape)
        fmap[n] = SimpleNamespace(value=np.full(shape + q, 1.0), grad=np.full(shape + (3,) + q, 0.5),
                                  curl=np.full((3,) + q, 0.5) if shape == (3,) else None)
    env = dict(values)
    for s_ in e.free_symbols:
        if s_.name not in env and s_.name not in fields:
            env[s_.name] = 1.0
    nrm = np.stack([np.zeros(q), np.zeros(q), np.ones(q)]) if surface else None
    r = numeval(e, w, env, fmap, None, nrm, 0.0)
    if np.ndim(r) not in (0, len(q)):
        raise StudyError(f"integral() of a non-scalar: {e}")


def clear_bases():
    _BASES.clear()


def _basis(mesh, element, facets, elements, intorder, like=None):
    """Bases are expensive (a P2 vector basis on 24k tets at intorder 4 holds
    ~760 MB of shape values) and an integral is evaluated per time step, so
    they are built once per (mesh, element, region) and reused."""
    key = (id(mesh), type(element).__name__, getattr(element, "elem", None).__class__.__name__,
           None if facets is None else (len(facets), int(np.asarray(facets).sum())),
           None if elements is None else (len(elements), int(np.asarray(elements).sum())), intorder,
           None if like is None else id(like))
    hit = _BASES.get(key)
    if hit is not None and hit[0] is mesh:
        return hit[1]
    if like is not None:
        b = (Basis(mesh, element, elements=like.tind, quadrature=like.quadrature) if facets is None
             else FacetBasis(mesh, element, facets=like.find, quadrature=like.quadrature))
    elif facets is None:
        b = Basis(mesh, element, intorder=intorder, elements=elements)
    else:
        b = FacetBasis(mesh, element, facets=facets, intorder=intorder)
    _BASES[key] = (mesh, b)
    return b


_WEIGHTS: dict = {}


def linear_weights(mesh, element, facets, elements, intorder=2):
    """w with integral(u, region) = w @ U for the field's own dofs U: the integral of a bare field is linear
    in its dofs, so a per-step reduction (mean(T, face), a sweep's outputs) is one dot product instead of an
    interpolation plus an expression evaluation per step (17 % of a heat-sweep point, measured). Built once
    per (mesh, element, region), on the same cached basis and quadrature as integrate()."""
    from skfem import LinearForm

    b = _basis(mesh, element, facets, elements, intorder)
    key = id(b)
    hit = _WEIGHTS.get(key)
    if hit is not None and hit[0] is b:
        return hit[1]
    w = LinearForm(lambda v, _w: v).assemble(b)
    _WEIGHTS[key] = (b, w)
    return w


def integrate(e, mesh, element, U, facets, env, field, t=0.0, intorder=2, elements=None, more=None,
              reduce=None) -> float:
    """integral of scalar e over the volume (facets None; optionally only `elements`) or over facets.
    `more`: further fields on the same mesh, [(name, element, U)], interpolated at the same points.
    intorder 2: these are screens and reductions, not the solve; it keeps P2 bases affordable.
    reduce "max"/"min": instead the extreme of e over the same quadrature points (max(expr, region))."""
    b = _basis(mesh, element, facets, elements, intorder)
    uh = b.interpolate(U) if U is not None else None
    extra = {}
    for name, el, Um in (more or []):
        bb = _basis(mesh, el, facets, elements, intorder, like=b)
        extra[f"__m_{name}"] = bb.interpolate(Um)

    seen: list[float] = []
    cplx = (U is not None and np.iscomplexobj(U)) or any(np.iscomplexobj(Um) for _n, _e, Um in (more or []))

    @Functional(dtype=np.complex128 if cplx else np.float64)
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
        if reduce is not None:
            seen.append(float(np.max(r) if reduce == "max" else np.min(r)))
        return r

    kw = dict(extra)
    if uh is not None:
        kw["u"] = uh
    v = f.assemble(b, **kw)
    if reduce is not None:
        if not seen:
            raise StudyError(f"{reduce}() over an empty region: {e}")
        return max(seen) if reduce == "max" else min(seen)
    return complex(v) if np.iscomplexobj(v) and abs(np.imag(v)) > 0 else float(np.real(v))
