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


def _literal(text: str, params, symtab=None):
    """A quantity literal ("0.5 s", "2*wall"), or None. Text that names one of the study's own symbols is
    never a literal: pint would read a quantity named `qa` as quecto-annum (3.16e-23 s), and a requirement
    `qa < 0.5 s` passed on that (found with exo-trial F3)."""
    if symtab:
        own = set(re.findall(r"[A-Za-z_]\w*", text)) & (set(symtab) - set(params or {}))
        if own:
            return None
    try:
        q = quantity(text, params)
    except NameError:
        raise  # a bug, never a fallback (silent-except audit, F14)
    except Exception:
        return None
    return q


def _calls(text: str, name: str) -> list[tuple[int, int, str]]:
    """(start, end, inner) of each name(...) call, balanced parentheses."""
    out, i = [], 0
    while True:
        m = re.search(rf"\b{name}\s*\(", text[i:])
        if not m:
            return out
        a, j, depth = i + m.start(), i + m.end(), 1
        while j < len(text) and depth:
            depth += text[j] == "("
            depth -= text[j] == ")"
            j += 1
        out.append((a, j, text[i + m.end():j - 1]))
        i = j


def _time_forms(text: str, ctx, red: dict) -> str:
    """Contract section 36: final(e) is e at the last step (the default for scalars and reductions,
    written out); max_t(e)/min_t(e) range a scalar expression over its time series."""
    for fn in ("max_t", "min_t", "final"):
        while True:
            hits = _calls(text, fn)
            if not hits:
                break
            a, b, inner = hits[0]
            if fn == "final":
                text = text[:a] + f"({inner})" + text[b:]
                continue
            if not hasattr(ctx, "series_extreme"):
                raise StudyError(f"{fn}({inner}) needs a solved study")
            k = f"__red_{len(red)}"
            red[k] = ("series", fn, inner)
            text = text[:a] + k + text[b:]
    return text


def _side(text: str, ctx) -> tuple[float, object]:
    """(SI value, dimensionality) of one side."""
    q = _literal(text, ctx.params, getattr(ctx, "symtab", None))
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

    t = _MASS.sub(sub_mass, _RED.sub(sub_red, _time_forms(text, ctx, red)))
    p = parse(t, "requirement")
    st = dict(ctx.symtab)
    st = ctx.run._geo_syms(p, st, "requirement")
    for k, (fn, a, b) in red.items():
        if fn == "series":
            from .study import _unit_for

            v, D_ = ctx.series_extreme(a, b)
            st[k] = Sym(k, "geometry", _unit_for(D_), (), v)
            continue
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
            q = _literal(side, ctx.params, getattr(ctx, "symtab", None))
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
            except NameError:
                raise  # a bug, never a fallback (silent-except audit, F14)
            except Exception:
                pass
        notes = getattr(ctx, "notes", [])
        extra = f"; {'; '.join(notes)}" if notes else ""
        if hasattr(ctx, "notes"):
            ctx.notes = []
        return {"id": rid, "status": status, "value": shown, "value_si": va,
                "detail": f"{a} = {va:.6g} (SI) {op} {b} = {vb:.6g} (SI); margin {100 * rel:+.3g}%{extra}"}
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


def field_extreme(project, info: dict, fn: str, region: str) -> np.ndarray:
    """Per saved step: max or min over the region's mesh vertices of a field (the magnitude for a vector
    field). One implementation for requirements and study equations (section 50), so they cannot disagree.
    The extreme is over vertices, not the continuous P2 field (see README for the measured gap)."""
    from .fem import vertex_values

    vm, S = info["vm"], info["sol"]
    part = project.region_part(region)
    if project.is_part(region):
        verts = np.unique(vm.mesh.t[:, vm.part_tets[part]])
    else:
        fac = vm.facets(part, project.region_faces(region, part), True)
        verts = np.unique(vm.mesh.facets[:, fac])
    out = []
    for U in S.U:
        vals = vertex_values(S.asm, U, verts)
        m = vals[:, 0] if vals.shape[1] == 1 else np.linalg.norm(vals, axis=1)
        out.append(float(m.max() if fn == "max" else m.min()))
    return np.asarray(out)


class SolveCtx(GeometryCtx):
    """After a solve: also the study's scalars and field reductions at the final time."""

    def __init__(self, project, run, results_run: dict):
        super().__init__(project)
        self.solved = run
        self.base = results_run
        self.notes: list[str] = []
        from anvil_lang.units import si_unit

        for n, v in results_run["scalars"].items():
            # a solved quantity is not in run.base (parameters/constants); its unit comes from its declaration,
            # in SI like the stored value. With "" a bare `qa < 0.5 s` compared 1 (dimensionless) against
            # seconds and passed with a meaningless value (found with exo-trial F3).
            q = getattr(run, "quantities", {}).get(n) or {}
            unit = run.base[n].unit if n in run.base else (str(si_unit(q["unit"])) if q.get("unit") else "")
            self.symtab[n] = Sym(n, "scalar", unit, (), float(v[-1] if isinstance(v, np.ndarray) else v))

    def series_extreme(self, fn: str, inner: str):
        """max_t/min_t of a scalar expression over its series (all on one grid); the time is noted."""
        p = parse(inner, "requirement")
        names = [n for n in p.names if n in self.base["scalars"]]
        st = dict(self.symtab)
        D = check(p.lhs, st, "requirement")
        series = {n: np.atleast_1d(np.asarray(self.base["scalars"][n], dtype=float)) for n in names}
        lens = {len(v) for v in series.values() if len(v) > 1}
        if len(lens) > 1:
            raise StudyError(f"{fn}({inner}): its series live on different grids")
        nt = lens.pop() if lens else 1
        sy = [sp.Symbol(n) for n in names]
        vals_c = {sp.Symbol(n): sp.Float(float(s_.value)) for n, s_ in st.items()
                  if n not in names and s_.value is not None and np.ndim(s_.value) == 0}
        f = sp.lambdify(sy, p.lhs.xreplace(vals_c), "numpy")
        vals = np.array([float(f(*[series[n][min(i, len(series[n]) - 1)] for n in names])) for i in range(nt)])
        i = int(np.argmax(vals) if fn == "max_t" else np.argmin(vals))
        times = None
        for n in names:
            tt = getattr(self.solved, "_series_times", {}).get(n)
            if tt is not None and len(tt) == nt:
                times = tt
        if times is None and getattr(self.solved, "_tgrid", None) is not None and len(self.solved._tgrid) == nt:
            times = self.solved._tgrid
        if times is not None:
            self.notes.append(f"{fn}({inner}) at t = {float(times[i]):.4g} s")
        return float(vals[i]), D.d

    def uses(self, req) -> bool:
        names = set(re.findall(r"[A-Za-z_]\w*", req.get("expr") or ""))
        return bool(names & (set(self.base["scalars"]) | set(self.base["fields"])))

    def reduce(self, fn, a, b):
        if fn == "mass":
            return super().reduce(fn, a, b)
        info = self.base["fields"].get(a)
        if info is None:
            raise StudyError(f"{fn}({a}, {b}): {a!r} is not a solved field of this study")
        S = info["sol"]
        if fn == "mean_v":
            from .fem import vertex_values

            vm, pr = info["vm"], self.project
            part = pr.region_part(b)
            if pr.is_part(b):
                verts = np.unique(vm.mesh.t[:, vm.part_tets[part]])
            else:
                verts = np.unique(vm.mesh.facets[:, vm.facets(part, pr.region_faces(b, part), True)])
            vals = vertex_values(S.asm, S.U[-1], verts)
            v = float((vals[:, 0] if vals.shape[1] == 1 else np.linalg.norm(vals, axis=1)).mean())
            return v, self.solved.base[a].unit or ""
        # max/min over space AND every saved step: a transient's limit is about its worst moment (the
        # rocket wall's no_melt "passed" at 293 K after cool-down, having reached 1298 K in the burn)
        per = field_extreme(self.project, info, fn, b)
        k = int(np.argmax(per) if fn == "max" else np.argmin(per))
        v = per[k]
        if len(per) > 1:
            self.notes.append(f"{fn}({a}, {b}) at t = {float(S.times[k]):.4g} s")
        return float(v), self.solved.base[a].unit or ""


def eval_expr(project, study: dict, result: dict, expr: str, time_index: int | None = None) -> dict:
    """Contract section 45 (study.eval): an expression over the study's parameters and constants, the
    project's parameters and geometry (area, volume, length, mass) and the stored result's scalar
    quantities (at time_index; default the last). Field reductions need the solution, which lives only in
    the solve child, so they are refused with a pointer to requirements. A top-level "[a, b, c]" is
    evaluated per component (a vector, e.g. a traction for a load glyph)."""
    from .study import StudyRun, _unit_for

    text = str(expr).strip()
    if re.search(r"\b(max|min|mean|integral|flux)\(", text):
        raise StudyError("study.eval answers from the stored result, which keeps no solution fields; "
                         "field reductions (max/min/mean/integral/flux) are available as requirements")
    ctx = GeometryCtx(project)
    run = StudyRun(project, study)
    run.validate()
    for n, s in run.base.items():
        if s.role in ("parameter", "constant") and s.value is not None and n not in ctx.symtab:
            ctx.symtab[n] = s
    for n, e in (result.get("scalars") or {}).items():
        if not isinstance(e, dict) or e.get("value") is None:
            continue
        v = e["value"]
        ser = (e.get("series") or {}).get("values")
        if time_index is not None:
            if not ser:
                raise StudyError(f"{n!r} has no series; time_index applies to transient results")
            if not -len(ser) <= time_index < len(ser):
                raise StudyError(f"time_index {time_index} is outside 0..{len(ser) - 1}")
            v = ser[time_index]
        try:
            b = Q_(float(v), e.get("unit") or "").to_base_units()
        except NameError:
            raise  # a bug, never a fallback (silent-except audit, F14)
        except Exception:
            continue
        ctx.symtab[n] = Sym(n, "scalar", str(b.units), (), float(b.magnitude))
    parts = None
    if text.startswith("[") and text.endswith("]"):
        depth, cur, parts = 0, "", []
        for ch in text[1:-1]:
            if ch in "([":
                depth += 1
            elif ch in ")]":
                depth -= 1
            if ch == "," and depth == 0:
                parts.append(cur)
                cur = ""
            else:
                cur += ch
        parts.append(cur)
    comps = [c.strip() for c in (parts if parts is not None else [text])]
    vals, dims = [], []
    for c in comps:
        v, D = _side(c, ctx)
        vals.append(v)
        dims.append(D)
    nz = [d for d, v in zip(dims, vals) if v != 0]
    D0 = nz[0] if nz else dims[0]
    if any(d != D0 for d, v in zip(dims, vals) if v != 0):
        raise StudyError("the vector's components have different units")
    unit = _unit_for(D0)
    for named in ("Pa", "N", "J", "W", "m", "kg", "s", "K", "m**2", "m**3", "N*m", "V", "A", "W/m**2", "Hz"):
        if quantity("1 " + named).dimensionality == D0:
            unit = named  # a readable SI name for the base-unit string
            break
    if parts is not None:
        return {"value": vals, "unit": unit, "kind": "vector"}
    return {"value": vals[0], "unit": unit, "kind": "scalar"}
