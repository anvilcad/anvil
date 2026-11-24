"""Project requirements and locks (contract 23.2, r29).

A requirement's expr is a comparison, `<side> <op> <side>`, where a side is a
quantity literal ("100 g", "200 degC") or an expression in study grammar plus
mass(part), max/min/mean(field, region). Both sides are reduced to SI with
their dimension, which must agree.
"""

from __future__ import annotations

import re

import numpy as np
import sympy as sp

from .expr import StudyError, Sym, check, parse
from .units import Q_, UnitError, fmt_dim, quantity

OPS = ("<=", ">=", "==", "<", ">")
_RED = re.compile(r"\b(max|min|mean_v)\(\s*([A-Za-z_]\w*)\s*,\s*([A-Za-z_][\w.\-]*)\s*\)")
_MASS = re.compile(r"\bmass\(\s*([A-Za-z_][\w\-]*)\s*\)")


def split(expr: str):
    for op in OPS:
        m = re.search(rf"(?<![<>=!]){re.escape(op)}(?![=])", expr)
        if m:
            return expr[:m.start()].strip(), op, expr[m.end():].strip()
    raise StudyError(f"requirement {expr!r} needs a comparison ({', '.join(OPS)})")


def _literal(text: str, params):
    try:
        q = quantity(text, params)
    except Exception:
        return None
    return q


def _side(text: str, ctx) -> tuple[float, object]:
    """(SI value, dimensionality) of one side."""
    q = _literal(text, ctx.params)
    if q is not None and not re.search(r"\b(mass|max|min|area|volume|length|mean)\(", text):
        b = Q_(q.magnitude, q.units).to_base_units()
        return float(b.magnitude), q.dimensionality
    red: dict = {}

    def sub_red(m):
        k = f"__red_{len(red)}"
        red[k] = (m.group(1), m.group(2), m.group(3))
        return k

    def sub_mass(m):
        k = f"__red_{len(red)}"
        red[k] = ("mass", m.group(1), None)
        return k

    t = _MASS.sub(sub_mass, _RED.sub(sub_red, text))
    p = parse(t, "requirement")
    st = dict(ctx.symtab)
    st = ctx.run._geo_syms(p, st, "requirement")
    for k, (fn, a, b) in red.items():
        v, unit = ctx.reduce(fn, a, b)
        st[k] = Sym(k, "geometry", unit, (), v)
    for n in p.names:
        if n not in st:
            raise StudyError(f"{n!r} is not known here (a parameter, or a quantity of a solved study)")
    D = check(p.lhs, st, "requirement")
    vals = {sp.Symbol(n): sp.Float(float(s.value)) for n, s in st.items()
            if s.value is not None and np.ndim(s.value) == 0}
    v = float(sp.N(p.lhs.xreplace(vals)))
    return v, D.d


def evaluate(req: dict, ctx) -> dict:
    """{id, status, value?, detail?} for one requirement."""
    rid = req.get("id")
    expr = req.get("expr")
    if not expr:
        return {"id": rid, "status": "guidance", "detail": req.get("text", "")}
    try:
        a, op, b = split(expr)
        va, da = _side(a, ctx)
        vb, db = _side(b, ctx)
        lit_unit = None
        for side in (b, a):
            q = _literal(side, ctx.params)
            if q is not None and not re.search(r"\b(mass|max|min|area|volume|length|mean)\(", side):
                lit_unit = str(q.units)
                break
        if da != db:
            raise StudyError(f"the two sides have different dimensions: [{fmt_dim(da)}] vs [{fmt_dim(db)}]")
        ok = {"<=": va <= vb, ">=": va >= vb, "<": va < vb, ">": va > vb,
              "==": abs(va - vb) <= 1e-9 * max(abs(va), abs(vb), 1e-300)}[op]
        margin = (vb - va) if op in ("<=", "<") else (va - vb)
        rel = margin / max(abs(vb), 1e-300)
        status = "pass" if ok else ("fail" if req.get("hard", True) else "warn")
        from .study import _unit_for
        from .units import from_si

        unit = _unit_for(da)
        shown = f"{va:.6g} {unit}".strip()
        if lit_unit:
            try:  # in the unit the requirement was written in (offset units like degC included)
                shown = f"{float(from_si(va, lit_unit)):.6g} {lit_unit}"
            except Exception:
                pass
        return {"id": rid, "status": status, "value": shown, "value_si": va,
                "detail": f"{a} = {va:.6g} (SI) {op} {b} = {vb:.6g} (SI); margin {100 * rel:+.3g}%"}
    except (StudyError, UnitError, ValueError) as err:
        return {"id": rid, "status": "not_run", "detail": str(err)}


class GeometryCtx:
    """Evaluation context without a solve: parameters, geometry, mass."""

    def __init__(self, project):
        from .study import StudyRun

        self.project = project
        self.params = project.param_quantities()
        self.run = StudyRun(project, {"id": "_requirements"})
        self.run.issues.__init__()
        self.symtab = {}
        for n, q in self.params.items():
            b = q.to_base_units()
            self.symtab[n] = Sym(n, "parameter", str(b.units), (), float(b.magnitude))

    def reduce(self, fn, a, b):
        if fn == "mass":
            built = self.project.built(a)
            if built.shape is None:
                raise StudyError(f"part {a!r} has no geometry")
            mat = self.project.part_material(a)
            rec = self.project.db.prop(mat, "rho") if mat else None
            if rec is None:
                raise StudyError(f"mass({a}): part has no material density")
            rho = Q_(rec["value"], rec["unit"]).to_base_units().magnitude
            return float(built.shape.volume * rho), "kg"
        raise StudyError(f"{fn}({a}, {b}) needs a solved study (a performance requirement)")


class SolveCtx(GeometryCtx):
    """After a solve: also the study's scalars and field reductions at the final time."""

    def __init__(self, project, run, results_run: dict):
        super().__init__(project)
        self.solved = run
        self.base = results_run
        for n, v in results_run["scalars"].items():
            unit = run.base[n].unit if n in run.base else ""
            self.symtab[n] = Sym(n, "scalar", unit, (), float(v[-1] if isinstance(v, np.ndarray) else v))

    def uses(self, req) -> bool:
        names = set(re.findall(r"[A-Za-z_]\w*", req.get("expr") or ""))
        return bool(names & (set(self.base["scalars"]) | set(self.base["fields"])))

    def reduce(self, fn, a, b):
        if fn == "mass":
            return super().reduce(fn, a, b)
        info = self.base["fields"].get(a)
        if info is None:
            raise StudyError(f"{fn}({a}, {b}): {a!r} is not a solved field of this study")
        vm, S = info["vm"], info["sol"]
        mesh = vm.mesh
        pr = self.project
        part = pr.region_part(b)
        if pr.is_part(b):
            verts = np.unique(mesh.t[:, vm.part_tets[part]])
        else:
            fac = vm.facets(part, pr.region_faces(b, part), True)
            verts = np.unique(mesh.facets[:, fac])
        from .fem import vertex_values

        # max/min over space AND every saved step: a transient's limit is about its worst moment (the
        # rocket wall's no_melt "passed" at 293 K after cool-down, having reached 1298 K in the burn);
        # mean_v stays the final state
        steps = S.U if fn in ("max", "min") else [S.U[-1]]
        mags = []
        for U in steps:
            vals = vertex_values(S.asm, U, verts)
            mags.append(vals[:, 0] if vals.shape[1] == 1 else np.linalg.norm(vals, axis=1))
        allm = np.concatenate(mags)
        v = {"max": allm.max(), "min": allm.min(), "mean_v": mags[-1].mean()}[fn]
        return float(v), self.solved.base[a].unit or ""
