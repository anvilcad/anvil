"""Generic PDE compiler: equation text -> linear form over the unknown field.

Every sub-expression lowers to an LF of some tensor shape S:

    value = const + sum_a coef[a] * atom_a  +  sum_k s_k * div(F_k)

where atoms are the unknown's components u_i, their gradients g_ij = d u_i/d x_j
and their time derivatives dt_i; const and coef are arrays (shape S) of sympy
expressions in x, y, z, t only. div terms are kept unexpanded so the weak form
can integrate them by parts, and so a flux boundary condition can replace the
normal component of exactly the vector under div.

There is nothing about heat, mass or elasticity in here. rho*cp*dt(T) =
div(k*grad(T)) and div(lambda*tr(sym_grad(u))*I + 2*mu*sym_grad(u)) = 0 are
both just text that lowers to this form.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import sympy as sp

from .expr import IDENT, NORMAL, NotSupported, StudyError, Sym, COORDS, REGION_PREFIX

X, Y, Z, T = (COORDS[c] for c in "xyzt")


def field_symbols(name: str, ncomp: int):
    """Placeholder symbols for an already-solved field's value and gradient."""
    if ncomp == 1:
        return [sp.Symbol(f"__fld_{name}")], [[sp.Symbol(f"__fldg_{name}_{j}") for j in range(3)]]
    return ([sp.Symbol(f"__fld_{name}_{i}") for i in range(ncomp)],
            [[sp.Symbol(f"__fldg_{name}_{i}_{j}") for j in range(3)] for i in range(ncomp)])
XYZ = (X, Y, Z)
NX, NY, NZ = sp.symbols("n_x n_y n_z")


def _zeros(shape) -> np.ndarray:
    a = np.empty(shape, dtype=object)
    a.fill(sp.Integer(0))
    return a


def _full(shape, v) -> np.ndarray:
    a = np.empty(shape, dtype=object)
    a.fill(v)
    return a


def _is_zero_arr(a: np.ndarray) -> bool:
    return all(sp.simplify(v) == 0 if not isinstance(v, (int, float)) else v == 0 for v in a.flat)


def _mul_arr(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    if a.shape == ():
        return _map(b, lambda v: a[()] * v)
    if b.shape == ():
        return _map(a, lambda v: v * b[()])
    raise StudyError("product of two non-scalars; use dot()")


def _map(a: np.ndarray, f) -> np.ndarray:
    out = np.empty(a.shape, dtype=object)
    for idx in np.ndindex(a.shape):
        out[idx] = f(a[idx])
    return out


def _add(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    """Elementwise sum that stays an object array: numpy returns a bare
    scalar for 0-d + 0-d, which loses the array wrapper downstream."""
    out = np.empty(a.shape, dtype=object)
    for idx in np.ndindex(a.shape):
        out[idx] = a[idx] + b[idx]
    return out


def _arr(v) -> np.ndarray:
    a = np.empty((), dtype=object)
    a[()] = v
    return a


@dataclass
class LF:
    shape: tuple
    const: np.ndarray
    coef: dict = field(default_factory=dict)  # atom -> array(shape)
    divs: list = field(default_factory=list)  # (s scalar expr, LF of shape+(3,))
    curls: list = field(default_factory=list)  # (s scalar expr, LF of shape (3,)): s*curl(F), integrated by parts

    @staticmethod
    def known(arr) -> "LF":
        arr = arr if isinstance(arr, np.ndarray) else _arr(arr)
        return LF(arr.shape, arr)

    @property
    def is_known(self) -> bool:
        return not self.coef and not self.divs and not self.curls

    @property
    def atoms(self) -> set:
        return set(self.coef)

    def has_derivs(self) -> bool:
        return any(a[0] not in ("u", "o") for a in self.coef) or bool(self.divs) or bool(self.curls)

    def __add__(self, o: "LF") -> "LF":
        if self.shape != o.shape:
            raise StudyError(f"adding shapes {self.shape} and {o.shape}")
        coef = {k: v.copy() for k, v in self.coef.items()}
        for k, v in o.coef.items():
            coef[k] = _add(coef[k], v) if k in coef else v
        return LF(self.shape, _add(self.const, o.const), coef, self.divs + o.divs, self.curls + o.curls)

    def scale(self, s) -> "LF":
        """Multiply by a known scalar expression s."""
        return LF(self.shape, _map(self.const, lambda v: s * v),
                  {k: _map(v, lambda q: s * q) for k, v in self.coef.items()},
                  [(s * m, F) for m, F in self.divs], [(s * m, F) for m, F in self.curls])

    def mul_known_array(self, a: np.ndarray) -> "LF":
        if a.shape == ():
            return self.scale(a[()])
        if self.divs or self.curls:
            raise NotSupported("a non-scalar coefficient multiplying div(...) or curl(...)")
        if self.shape != ():
            raise StudyError("product of two non-scalars; use dot()")
        return LF(a.shape, _mul_arr(a, self.const), {k: _mul_arr(a, v) for k, v in self.coef.items()})

    def contract(self, a: np.ndarray, left: bool) -> "LF":
        """dot(a, self) if left else dot(self, a); a is known."""
        if self.divs or self.curls:
            raise NotSupported("dot() of an expression containing div(...) or curl(...)")
        f = (lambda v: np.tensordot(a, v, axes=([a.ndim - 1], [0]))) if left else \
            (lambda v: np.tensordot(v, a, axes=([v.ndim - 1], [0])))
        c = f(self.const)
        return LF(np.shape(c), _obj(c), {k: _obj(f(v)) for k, v in self.coef.items()})

    def transpose(self) -> "LF":
        if len(self.shape) != 2 or self.divs:
            raise StudyError("transpose of a non-tensor")
        return LF(self.shape, self.const.T.copy(), {k: v.T.copy() for k, v in self.coef.items()})

    def trace(self) -> "LF":
        if self.shape != (3, 3) or self.divs:
            raise StudyError("tr() needs a tensor")
        tr = lambda a: _arr(sum(a[i, i] for i in range(3)))
        return LF((), tr(self.const), {k: tr(v) for k, v in self.coef.items()})

    def simplified(self) -> "LF":
        coef = {}
        for k, v in self.coef.items():
            v = _map(v, sp.expand)
            if not all(q == 0 for q in v.flat):
                coef[k] = v
        return LF(self.shape, _map(self.const, sp.expand), coef,
                  [(sp.expand(m), F.simplified()) for m, F in self.divs if sp.expand(m) != 0],
                  [(sp.expand(m), F.simplified()) for m, F in self.curls if sp.expand(m) != 0])


def _obj(v) -> np.ndarray:
    if isinstance(v, np.ndarray) and v.dtype == object:
        return v
    if isinstance(v, np.ndarray):
        return v.astype(object)
    return _arr(v)


@dataclass
class Compiled:
    """R(u) = 0 for an unknown field of shape S."""
    unknown: str
    shape: tuple
    ncomp: int
    vol: LF            # residual, shape S (non-div terms and divs)
    has_dt: bool
    depends_t: bool
    vol_fields: tuple = ()  # already-solved fields the coefficients read
    nonlinear: bool = False  # vol.const = full residual integrand, vol.coef = its Jacobian (state-dependent)


class Lowerer:
    def __init__(self, symtab: dict[str, Sym], unknown: str, where: str, boundary: bool = False, nl: bool = False):
        self.symtab = symtab
        self.unknown = unknown
        self.nl = nl
        # every other field is a known coefficient (solved earlier; ordering
        # is the planner's job, loops are refused there)
        self.kf = {n: field_symbols(n, 1 if s.shape == () else s.shape[0])
                   for n, s in symtab.items() if s.role == "field" and n != unknown}
        u = symtab[unknown]
        self.space = getattr(u, "space", "h1")
        self.ushape = u.shape
        self.ncomp = 1 if u.shape == () else u.shape[0]
        # nonlinear mode: the unknown is carried as state symbols, so a whole
        # expression becomes one function of (u, grad u, dt u); its Jacobian is
        # the symbolic derivative with respect to those
        self.ss = state_symbols(self.ncomp)
        if nl:
            self.kf[unknown] = (self.ss[0], self.ss[1])
        self.where = where
        self.boundary = boundary

    # atoms as LF
    def _u(self) -> LF:
        if self.ushape == ():
            return LF((), _zeros(()), {("u", 0): _full((), sp.Integer(1))})
        coef = {}
        for i in range(self.ncomp):
            e = _zeros((self.ncomp,))
            e[i] = sp.Integer(1)
            coef[("u", i)] = e
        return LF((self.ncomp,), _zeros((self.ncomp,)), coef)

    def lower(self, e) -> LF:
        try:
            return self._lower(e).simplified()
        except StudyError as err:
            if err.where is None:
                err.where = self.where
            raise

    def _lower(self, e) -> LF:
        if isinstance(e, sp.Number) or e in (sp.pi, sp.E) or e == sp.I or (e.is_number and not e.free_symbols):
            return LF.known(_arr(e))
        if e == IDENT:
            a = _zeros((3, 3))
            for i in range(3):
                a[i, i] = sp.Integer(1)
            return LF.known(a)
        if isinstance(e, sp.Symbol):
            n = e.name
            if n == "n":
                if not self.boundary:
                    raise StudyError("the normal n is only defined in boundary expressions")
                a = np.empty((3,), dtype=object)
                a[:] = [NX, NY, NZ]
                return LF.known(a)
            if n in COORDS:
                return LF.known(_arr(e))
            if n == self.unknown and not self.nl:
                return self._u()
            if n == self.unknown and self.nl:
                vs = self.ss[0]
                if self.ushape == ():
                    return LF.known(_arr(vs[0]))
                a = np.empty((self.ncomp,), dtype=object)
                a[:] = vs
                return LF.known(a)
            if self.boundary and n == f"{self.unknown}_other":
                u = self._u()  # same shape, atoms of the other side of an interface
                return LF(u.shape, u.const, {("o",) + k[1:]: v for k, v in u.coef.items()})
            s = self.symtab[n]
            if s.role == "field":
                vs, _ = self.kf[n]
                if s.shape == ():
                    return LF.known(_arr(vs[0]))
                a = np.empty((len(vs),), dtype=object)
                a[:] = vs
                return LF.known(a)
            if getattr(s, "series", False):
                raise NotSupported(f"a time-varying scalar ({n!r}) feeding a PDE")
            if s.value is None:
                return LF.known(_arr(sp.Symbol(n)))  # placeholder during validate
            v = s.value
            if np.ndim(v) == 0:
                return LF.known(_arr(sp.Float(float(v))))
            return LF.known(_map(np.asarray(v, dtype=object), lambda q: sp.Float(float(q))))
        if isinstance(e, sp.Add):
            out = None
            for a in e.args:
                la = self._lower(a)
                out = la if out is None else out + la
            return out
        if isinstance(e, sp.Mul):
            known: list[LF] = []
            unknown: list[LF] = []
            for a in e.args:
                la = self._lower(a)
                (known if la.is_known else unknown).append(la)
            if len(unknown) > 1:
                raise NotSupported(f"nonlinear in {self.unknown!r}: {e}")
            k = _arr(sp.Integer(1))
            for la in known:
                k = _mul_arr(k, la.const)
            if not unknown:
                return LF.known(k)
            u = unknown[0]
            if k.shape == ():
                kk = k[()]
                if u.divs and any(kk.has(c) for c in XYZ):
                    raise NotSupported(f"a spatially varying factor outside div(...) in {e}; move it inside")
                return u.scale(kk)
            return u.mul_known_array(k)
        if isinstance(e, sp.Pow):
            b = self._lower(e.base)
            ex = self._lower(e.exp)
            if not (b.is_known and ex.is_known):
                raise NotSupported(f"nonlinear in {self.unknown!r}: {e}")
            return LF.known(_arr(b.const[()] ** ex.const[()]))
        if isinstance(e, sp.Piecewise):
            pairs = []
            for ex, cond in e.args:
                le = self._lower(ex)
                if not le.is_known:
                    raise NotSupported(f"a piecewise expression of the unknown {self.unknown!r} (nonlinear): {e}")
                if cond is sp.true or cond == True:  # noqa: E712
                    pairs.append((le.const[()], True))
                    continue
                lhs, rhs = self._lower(cond.lhs), self._lower(cond.rhs)
                if not (lhs.is_known and rhs.is_known):
                    raise NotSupported(f"a condition on the unknown {self.unknown!r} (nonlinear): {e}")
                pairs.append((le.const[()], cond.func(lhs.const[()], rhs.const[()])))
            return LF.known(_arr(sp.Piecewise(*pairs)))
        if isinstance(e, (sp.Min, sp.Max)):
            # LatticeOps, not sp.Function: min/max of known expressions (e.g. a load path in t)
            args = [self._lower(a) for a in e.args]
            if not all(a.is_known for a in args):
                raise NotSupported(f"{type(e).__name__.lower()}() of the unknown {self.unknown!r} (nonlinear): {e}")
            return LF.known(_arr(e.func(*[a.const[()] for a in args])))
        if isinstance(e, sp.Function):
            name = type(e).__name__
            m = getattr(self, f"op_{name}", None)
            if m is not None:
                return m(e)
            args = [self._lower(a) for a in e.args]
            if not all(a.is_known for a in args):
                raise NotSupported(f"{name}() of the unknown {self.unknown!r} (nonlinear): {e}")
            return LF.known(_arr(e.func(*[a.const[()] for a in args])))
        raise StudyError(f"cannot compile {type(e).__name__}: {e}")

    def _dx(self, e, j: int):
        """d/dx_j with the chain rule through known fields: d f(x, T)/dx_j =
        df/dx_j + df/dT * dT/dx_j. Second derivatives of a known field are
        refused (piecewise-linear fields have none worth trusting)."""
        e = sp.sympify(e)
        d = sp.diff(e, XYZ[j])
        for name, (vs, gs) in self.kf.items():
            for c, v in enumerate(vs):
                if not e.has(v):
                    continue
                if any(e.has(gg) for row in gs for gg in row):
                    raise NotSupported(f"a second derivative of the solved field {name!r}")
                d = d + sp.diff(e, v) * gs[c][j]
            if any(e.has(gg) for row in gs for gg in row):
                raise NotSupported(f"a second derivative of the solved field {name!r}")
        return d

    # -- operators
    def op_dt(self, e) -> LF:
        if self.nl:
            f = self._lower(e.args[0])
            if not f.is_known:
                raise NotSupported(f"dt() of a derivative: {e}")
            U, G, D = self.ss
            if any(sp.sympify(v).has(g) for v in f.const.flat for row in G for g in row):
                raise NotSupported(f"dt() of a gradient: {e}")
            def d(v):
                v = sp.sympify(v)
                return sp.diff(v, T) + sum(sp.diff(v, U[i]) * D[i] for i in range(self.ncomp))
            return LF.known(_map(f.const, d))
        f = self._lower(e.args[0])
        if f.has_derivs():
            raise NotSupported(f"dt() of a derivative: {e}")
        if any(sp.sympify(v).has(q) for v in f.const.flat for vs, _ in self.kf.values() for q in vs):
            raise NotSupported(f"dt() of a solved field inside another equation: {e}")
        coef = {}
        for (kind, *idx), c in f.coef.items():
            if any(v.has(T) for v in c.flat):
                raise NotSupported(f"time-varying coefficient inside dt(): {e}")
            coef[("dt", *idx)] = c
        return LF(f.shape, _map(f.const, lambda v: sp.diff(v, T)), coef)

    def op_curl(self, e) -> LF:
        """curl of a known vector: symbolic. curl(k*A) of an H(curl) unknown:
        curl atoms. curl(F) with F holding curl atoms: kept whole and
        integrated by parts (int v.curl F = int F.curl v + oint (n x F).v)."""
        F = self._lower(e.args[0])
        if F.shape != (3,):
            raise StudyError(f"curl needs a vector: {e}")
        if F.divs or F.curls:
            raise NotSupported(f"curl of an expression containing div/curl: {e}")
        if F.is_known:
            c = np.empty((3,), dtype=object)
            for i in range(3):
                j, k = (i + 1) % 3, (i + 2) % 3
                c[i] = self._dx(F.const[k], j) - self._dx(F.const[j], k)
            return LF.known(c)
        if self.space != "hcurl":
            raise NotSupported(f"curl of the unknown {self.unknown!r}: declare it \"space\": \"hcurl\"")
        if any(k[0] == "c" for k in F.coef):
            return LF((3,), _zeros((3,)), {}, [], [(sp.Integer(1), F)])
        # F = sum_k coef[u_k] u_k with coef = kappa * e_k (a scalar, constant in space)
        kappa = None
        for i in range(3):
            c = F.coef.get(("u", i))
            if c is None:
                raise NotSupported(f"curl of a non-isotropic multiple of {self.unknown!r}: {e}")
            for m in range(3):
                want = c[i] if m == i else 0
                if sp.simplify(c[m] - want) != 0:
                    raise NotSupported(f"curl of a non-isotropic multiple of {self.unknown!r}: {e}")
            kappa = c[i] if kappa is None else kappa
            if sp.simplify(c[i] - kappa) != 0 or any(sp.sympify(c[i]).has(x) for x in XYZ):
                raise NotSupported(f"curl of a spatially varying multiple of {self.unknown!r}: {e}")
        cst = np.empty((3,), dtype=object)
        for i in range(3):
            j, k = (i + 1) % 3, (i + 2) % 3
            cst[i] = self._dx(F.const[k], j) - self._dx(F.const[j], k)
        coef = {}
        for i in range(3):
            arr = _zeros((3,))
            arr[i] = kappa
            coef[("c", i)] = arr
        return LF((3,), cst, coef)

    def op_interp(self, e) -> LF:
        """interp(x, xs, ys) as a piecewise-linear expression of x, clamped at both ends (the clamp is
        reported after the solve by the interp_range check, never silently)."""
        x = self._lower(e.args[0])
        if not x.is_known:
            raise NotSupported(f"interp() of the unknown {self.unknown!r} (nonlinear): {e}")
        xs, ys = (np.asarray(self.symtab[a.name].value, dtype=float) for a in e.args[1:3])
        return LF.known(_arr(piecewise_linear(x.const[()], xs, ys)))

    def op_cross(self, e) -> LF:
        a, b = self._lower(e.args[0]), self._lower(e.args[1])
        if not (a.is_known and b.is_known):
            raise NotSupported(f"cross() involving the unknown: {e}")
        c = np.empty((3,), dtype=object)
        for i in range(3):
            j, k = (i + 1) % 3, (i + 2) % 3
            c[i] = a.const[j] * b.const[k] - a.const[k] * b.const[j]
        return LF.known(c)

    def op_grad(self, e) -> LF:
        if self.space == "hcurl":
            f0 = self._lower(e.args[0])
            if not f0.is_known:
                raise NotSupported(f"grad of the H(curl) field {self.unknown!r}; use curl")
        f = self._lower(e.args[0])
        if f.has_derivs():
            raise NotSupported(f"second derivative outside div(): {e} (write div(grad(...)) or laplacian)")
        shape = f.shape + (3,)

        def g(a: np.ndarray) -> np.ndarray:
            out = np.empty(shape, dtype=object)
            for idx in np.ndindex(f.shape):
                for j in range(3):
                    out[idx + (j,)] = self._dx(a[idx], j)
            return out

        const = g(f.const)
        coef: dict = {}
        for (kind, i), c in f.coef.items():
            # grad(c u_i) = c grad(u_i) + u_i grad(c)
            gc = g(c)
            if not all(v == 0 for v in gc.flat):
                coef[("u", i)] = _add(coef.get(("u", i), _zeros(shape)), gc)
            for j in range(3):
                arr = _zeros(shape)
                for idx in np.ndindex(f.shape):
                    arr[idx + (j,)] = c[idx]
                key = ("g", i, j)
                coef[key] = _add(coef.get(key, _zeros(shape)), arr)
        return LF(shape, const, coef)

    def op_sym_grad(self, e) -> LF:
        g = self.op_grad(e)
        if g.shape != (3, 3):
            raise StudyError(f"sym_grad needs a vector: {e}")
        gt = g.transpose()
        return (g + gt).scale(sp.Rational(1, 2))

    def op_div(self, e) -> LF:
        F = self._lower(e.args[0])
        if not F.shape or F.shape[-1] != 3:
            raise StudyError(f"div needs a vector or tensor: {e}")
        if F.divs:
            raise NotSupported(f"div of an expression containing div: {e}")
        out_shape = F.shape[:-1]
        if self.nl and F.is_known and _has_state(F.const, self.ss):
            return LF(out_shape, _zeros(out_shape), {}, [(sp.Integer(1), F)])
        if F.is_known:
            c = np.empty(out_shape, dtype=object)
            for idx in np.ndindex(out_shape):
                c[idx] = sum(self._dx(F.const[idx + (j,)], j) for j in range(3))
            return LF.known(c)
        if any(k[0] == "dt" for k in F.coef):
            raise NotSupported(f"dt() inside div(): {e}")
        return LF(out_shape, _zeros(out_shape), {}, [(sp.Integer(1), F)])

    def op_laplacian(self, e) -> LF:
        return self.op_div(sp.Function("div")(sp.Function("grad")(e.args[0])))

    def op_dot(self, e) -> LF:
        a, b = self._lower(e.args[0]), self._lower(e.args[1])
        if a.is_known and b.is_known:
            c = np.tensordot(a.const, b.const, axes=([a.const.ndim - 1], [0]))
            return LF.known(_obj(c))
        if a.is_known:
            return b.contract(a.const, left=True)
        if b.is_known:
            return a.contract(b.const, left=False)
        raise NotSupported(f"nonlinear in {self.unknown!r}: {e}")

    def op_vec(self, e) -> LF:
        """[a, b, c]: three scalar LFs stacked into a vector LF."""
        cs = [self._lower(a) for a in e.args]
        if any(c.shape != () or c.divs for c in cs):
            raise NotSupported(f"vector components must be plain scalar expressions: {e}")
        const = np.empty((3,), dtype=object)
        coef: dict = {}
        for i, c in enumerate(cs):
            const[i] = c.const[()]
            for k, v in c.coef.items():
                arr = coef.setdefault(k, _zeros((3,)))
                arr[i] = v[()]
        return LF((3,), const, coef)

    def op_tr(self, e) -> LF:
        return self._lower(e.args[0]).trace()

    def op_integral(self, e) -> LF:
        raise NotSupported(f"integral() inside a PDE: {e}")


def state_symbols(ncomp: int):
    U = [sp.Symbol(f"__u_{i}") for i in range(ncomp)]
    G = [[sp.Symbol(f"__g_{i}_{j}") for j in range(3)] for i in range(ncomp)]
    D = [sp.Symbol(f"__d_{i}") for i in range(ncomp)]
    return U, G, D


def _has_state(arr, ss) -> bool:
    U, G, D = ss
    syms = set(U) | {g for row in G for g in row} | set(D)
    return any(sp.sympify(v).free_symbols & syms for v in np.asarray(arr, dtype=object).flat)


def _jac(arr: np.ndarray, ss, shape) -> dict:
    """d arr / d atom for every state atom, as LF coefficient arrays."""
    U, G, D = ss
    atoms = [(("u", i), U[i]) for i in range(len(U))] + \
            [(("g", i, j), G[i][j]) for i in range(len(U)) for j in range(3)] + \
            [(("dt", i), D[i]) for i in range(len(U))]
    out = {}
    for key, sym in atoms:
        c = _map(arr, lambda v: sp.diff(sp.sympify(v), sym))
        if not all(q == 0 for q in c.flat):
            out[key] = c
    return out


def piecewise_linear(x, xs, ys):
    """Clamped piecewise-linear interpolation as a sympy expression of x; its derivative is the
    segment slope (what Newton needs when x is the unknown itself)."""
    pieces = [(sp.Float(float(ys[0])), x <= float(xs[0]))]
    for k in range(1, len(xs)):
        slope = (float(ys[k]) - float(ys[k - 1])) / (float(xs[k]) - float(xs[k - 1]))
        pieces.append((sp.Float(float(ys[k - 1])) + sp.Float(slope) * (x - float(xs[k - 1])), x <= float(xs[k])))
    pieces.append((sp.Float(float(ys[-1])), True))
    return sp.Piecewise(*pieces)


def compile_pde(residual, symtab: dict[str, Sym], unknown: str, where: str) -> Compiled:
    try:
        return _compile_linear(residual, symtab, unknown, where)
    except NotSupported as err:
        if "nonlinear" not in str(err):
            raise
    return _compile_nonlinear(residual, symtab, unknown, where)


def _compile_nonlinear(residual, symtab, unknown, where) -> Compiled:
    """R(u) as expressions of state symbols. vol.const is the full residual
    integrand, vol.coef its Jacobian; each div term's F likewise."""
    if getattr(symtab[unknown], "space", "h1") == "hcurl":
        raise NotSupported(f"a nonlinear equation for the H(curl) field {unknown!r}", where=where)
    L = Lowerer(symtab, unknown, where, nl=True)
    R = L.lower(residual)
    if R.shape != L.ushape:
        raise StudyError(f"equation is a {R.shape or 'scalar'} but {unknown!r} has shape {L.ushape or 'scalar'}", where=where)
    jac = _jac(R.const, L.ss, R.shape)
    divs = []
    for s_, F in R.divs:
        if _has_state(_arr(s_), L.ss):
            raise NotSupported(f"a factor depending on {unknown!r} outside div(...); move it inside", where=where)
        divs.append((s_, LF(F.shape, F.const, _jac(F.const, L.ss, F.shape))))
    vol = LF(R.shape, R.const, jac, divs)
    if not jac and not divs:
        raise StudyError(f"equation does not involve {unknown!r}", where=where)
    has_dt = any(k[0] == "dt" for k in jac)
    exprs = list(R.const.flat) + [v for _s, F in divs for v in F.const.flat]
    depends_t = any(sp.sympify(v).has(T) for v in exprs)
    others = {n: v for n, v in L.kf.items() if n != unknown}
    used = tuple(n for n, (vs, gs) in others.items()
                 if any(sp.sympify(v).has(q) for v in exprs for q in vs + [g for row in gs for g in row]))
    return Compiled(unknown, L.ushape, L.ncomp, vol, has_dt, depends_t, used, nonlinear=True)


def _compile_linear(residual, symtab: dict[str, Sym], unknown: str, where: str) -> Compiled:
    L = Lowerer(symtab, unknown, where)
    R = L.lower(residual)
    if R.shape != L.ushape:
        raise StudyError(f"equation is a {R.shape or 'scalar'} but {unknown!r} has shape {L.ushape or 'scalar'}", where=where)
    if not R.coef and not R.divs and not R.curls:
        raise StudyError(f"equation does not involve {unknown!r}", where=where)
    has_dt = any(k[0] == "dt" for k in R.coef)
    exprs = list(R.const.flat) + [v for c in R.coef.values() for v in c.flat]
    for m, F in list(R.divs) + list(R.curls):
        exprs += [m] + list(F.const.flat) + [v for c in F.coef.values() for v in c.flat]
    depends_t = any(sp.sympify(v).has(T) for v in exprs)
    used = tuple(n for n, (vs, gs) in L.kf.items()
                 if any(sp.sympify(v).has(q) for v in exprs for q in vs + [g for row in gs for g in row]))
    return Compiled(unknown, L.ushape, L.ncomp, R, has_dt, depends_t, used)


def compile_boundary(expr, symtab: dict[str, Sym], unknown: str, where: str, nl: bool = False) -> LF:
    """Linear: g = const + coef.u. With nl (or when g is nonlinear in u, e.g.
    radiation T**4): const is g(state) itself and coef its Jacobian; the
    returned LF carries .nonlinear = True."""
    if not nl:
        try:
            L = Lowerer(symtab, unknown, where, boundary=True)
            g = L.lower(expr)
            if g.has_derivs():
                raise NotSupported(f"derivatives of {unknown!r} in a boundary expression: {expr}")
            g.nonlinear = False
            return g
        except NotSupported as err:
            if "nonlinear" not in str(err):
                raise
    L = Lowerer(symtab, unknown, where, boundary=True, nl=True)
    g = L.lower(expr)
    if not g.is_known or any(sp.sympify(v).has(q) for v in g.const.flat for row in L.ss[1] for q in row):
        raise NotSupported(f"derivatives of {unknown!r} in a boundary expression: {expr}")
    out = LF(g.shape, g.const, {k: v for k, v in _jac(g.const, L.ss, g.shape).items() if k[0] == "u"})
    out.nonlinear = True
    return out
