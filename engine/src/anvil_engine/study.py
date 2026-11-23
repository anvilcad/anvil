"""Study pipeline: resolve symbols, check units and scope, plan, solve, check.

validate() never solves. solve() runs validate() first and refuses an invalid
study. Results whose checks fail are returned flagged (status failed_checks).
"""

from __future__ import annotations

import math
import time as _time
from dataclasses import dataclass, field
from typing import Any, Callable

import numpy as np
import sympy as sp

from . import fem
from .expr import (COORDS, REGION_PREFIX, RESERVED, DS, NotSupported, Parsed, StudyError, Sym, check,
                   find_ops, parse)
from .lower import LF, _arr, compile_boundary, compile_pde
from .post import integrate
from .expr import LEN
from .units import DIMENSIONLESS, Q_, UnitError, dim, fmt_dim, from_si, quantity, si, si_unit, ureg

BALANCE_CHECKS = {"energy_balance", "mass_balance", "force_balance", "balance", "conservation"}
KNOWN_CHECKS = {"units", "mesh_convergence"} | BALANCE_CHECKS
CONV_FAIL, CONV_WARN = 0.05, 0.01
BAL_FAIL, BAL_WARN = 0.02, 0.005
GAP_WARN = 0.05


# ------------------------------------------------------------------ values

def _vector_value(v) -> tuple[np.ndarray, str] | None:
    """'[0, 0, 1] m/s' or {'value':[...], 'unit':..} -> (SI array, si unit)."""
    if isinstance(v, dict) and isinstance(v.get("value"), (list, tuple)):
        u = v.get("unit", "")
        arr = np.array([Q_(float(c), u).to_base_units().magnitude for c in v["value"]])
        return arr, str(si_unit(u)) if u else ""
    if isinstance(v, str) and v.strip().startswith("["):
        j = v.index("]")
        comps = [float(c) for c in v[1:j].split(",")]
        u = v[j + 1:].strip()
        arr = np.array([Q_(c, u).to_base_units().magnitude for c in comps])
        return arr, str(si_unit(u)) if u else ""
    return None


def _si_value(v, pparams) -> tuple[Any, str]:
    vec = _vector_value(v)
    if vec is not None:
        return vec
    q = quantity(v, pparams)
    b = q.to_base_units()
    return float(b.magnitude), str(b.units)


# ------------------------------------------------------------------ data

@dataclass
class Eq:
    id: str
    kind: str
    parsed: Parsed
    region: str | None
    part: str | None
    symtab: dict
    unknown: str | None = None
    doc: dict = field(default_factory=dict)


@dataclass
class Issues:
    errors: list = field(default_factory=list)
    warnings: list = field(default_factory=list)

    def err(self, where, message, kind="validation", hint=None):
        d = {"where": where, "kind": kind, "message": message}
        if hint:
            d["hint"] = hint
        self.errors.append(d)

    def warn(self, where, message):
        self.warnings.append({"where": where, "message": message})

    def add(self, e: StudyError, where):
        self.err(e.where or where, str(e), e.kind)


def probe(info: dict, points: np.ndarray, step: int = -1) -> np.ndarray:
    """Field values at points (3, n) for a solved pde block."""
    S = info["sol"]
    return S.asm.basis.probes(np.asarray(points, dtype=float)) @ S.U[step]


class StudyRun:
    def __init__(self, project, study: dict):
        self.project = project
        self.study = study
        self.sid = study.get("id", "study")
        self.issues = Issues()
        self.base: dict[str, Sym] = {}
        self.eqs: list[Eq] = []
        self.bcs: list[dict] = []
        self.order: list[list[Eq]] = []
        self.quantities: dict[str, dict] = {}

    # ================================================================ validate
    def validate(self) -> dict:
        self.issues, self.base, self.eqs, self.bcs, self.order, self.quantities = Issues(), {}, [], [], [], {}
        I = self.issues
        try:
            self._symbols()
            self._equations()
            self._boundaries()
            self._plan()
            self._scope()
        except StudyError as e:
            I.add(e, "study")
        for c in self.study.get("checks", []):
            if c not in KNOWN_CHECKS:
                I.warn(f"checks.{c}", f"unknown check {c!r}; it will be reported not_run")
        return {"id": self.sid, "valid": not I.errors, "errors": I.errors, "warnings": I.warnings}

    def _symbols(self):
        I, st = self.issues, self.study
        pp = self.project.param_quantities()
        for q in st.get("quantities", []):
            n = q.get("name")
            where = f"quantities.{n}"
            if not n or n in RESERVED:
                I.err(where, f"bad or reserved quantity name {n!r}")
                continue
            kind = q.get("kind", "scalar")
            if kind not in ("scalar", "field"):
                I.err(where, f"quantity kind must be scalar or field, not {kind!r}")
                continue
            try:
                dim(q.get("unit", ""))
            except Exception as e:
                I.err(where, f"bad unit {q.get('unit')!r}: {e}")
                continue
            shape = (3,) if q.get("shape") in ("vector", 3, "3") else ()
            if kind == "field" and not q.get("region"):
                I.err(where, "a field needs a region (the part it lives on)")
            self.base[n] = Sym(n, "field" if kind == "field" else "scalar", q.get("unit", ""), shape,
                               region=q.get("region"))
            self.quantities[n] = q
        for n, v in (st.get("parameters") or {}).items():
            if n in self.base:
                continue  # quantities first
            try:
                val, u = _si_value(v, pp)
            except Exception as e:
                I.err(f"parameters.{n}", f"cannot read {v!r}: {e}")
                continue
            self.base[n] = Sym(n, "parameter", u, np.shape(val), val)
        for c in st.get("constants", []):
            n = c.get("name")
            where = f"constants.{n}"
            if not n or n in self.base:
                continue
            src = c.get("source")
            try:
                if "value" in c:
                    val, u = _si_value(c["value"], pp)
                elif src and (src.startswith("materials:") or src.startswith("species:")):
                    val, u = self._lookup_source(src)
                else:
                    I.err(where, "constant needs a value or a materials:<id>#<prop> source")
                    continue
            except StudyError as e:
                I.add(e, where)
                continue
            except Exception as e:
                I.err(where, f"cannot read {c.get('value')!r}: {e}")
                continue
            if not src:
                I.warn(where, f"constant {n!r} has no source; every physical value should carry one")
            self.base[n] = Sym(n, "constant", u, np.shape(val), val, source=src)
        for n, q in pp.items():
            if n not in self.base and n not in RESERVED:
                b = q.to_base_units()
                self.base[n] = Sym(n, "parameter", str(b.units), (), float(b.magnitude), source="project parameter")

    def _lookup_source(self, src: str):
        ref = src
        if ref.startswith("materials:"):
            ref = ref[len("materials:"):]
        if "#" not in ref:
            raise StudyError(f"source {src!r} must be <material>#<property>")
        mid, prop = ref.split("#", 1)
        try:
            rec = self.project.db.prop(mid, prop)
        except LookupError as e:
            raise StudyError(str(e)) from e
        if rec is None:
            raise StudyError(f"materials database has no {prop!r} for {mid!r}")
        q = Q_(rec["value"], rec["unit"] or "").to_base_units()
        return float(q.magnitude), str(q.units)

    def _geo_value(self, fn: str, region: str) -> float:
        from build123d import Compound

        pr = self.project
        if fn == "volume":
            if not pr.is_part(region):
                raise StudyError(f"volume() needs a part, {region!r} is not one")
            shape = pr.built(region).shape
            if shape is None:
                raise StudyError(f"part {region!r} has no solid")
            return float(shape.volume)
        part = pr.region_part(region)
        b = pr.built(part)
        faces = pr.region_faces(region, part)
        if not faces:
            raise StudyError(f"region {region!r} resolves to no faces after the last rebuild")
        if fn == "area":
            return float(sum(b.faces[i].area for i in faces))
        # length: total length of the region's edges, each counted once
        edges = []
        for i in faces:
            for e in b.faces[i].edges():
                if not any(e.is_same(u) for u in edges):
                    edges.append(e)
        return float(sum(e.length for e in edges))

    def _geo_syms(self, p: Parsed, st: dict, where: str) -> dict:
        units = {"volume": "m**3", "area": "m**2", "length": "m"}
        for key, (fn, region) in p.geo.items():
            try:
                v = self._geo_value(fn, region)
            except StudyError as err:
                self.issues.add(err, where)
                continue
            except Exception as err:
                self.issues.err(where, f"{fn}({region}) failed: {err}", kind="geometry")
                continue
            st[key] = Sym(key, "geometry", units[fn], (), v, source=f"{fn}({region}) of the current geometry")
        return st

    def _bc_symtab(self, txt, part, where) -> dict:
        st = self._material_overlay(_names_of(txt), part, where)
        if isinstance(txt, str) and not _is_plain_quantity(txt) and not txt.strip().startswith("["):
            try:
                st = self._geo_syms(parse(txt, where), st, where)
            except StudyError:
                pass
        return st

    def _material_overlay(self, names: set[str], part: str | None, where: str) -> dict:
        st = dict(self.base)
        missing = [n for n in names if n not in st and n not in COORDS and n != "n" and not n.startswith("__geo_")]
        if not missing:
            return st
        mat = self.project.part_material(part) if part else None
        for n in missing:
            rec = self.project.db.prop(mat, n) if mat else None
            if rec is None:
                hint = (f"part {part!r} is {mat!r}, which has no {n!r}" if mat else
                        "give the equation a region so material properties resolve, or add a constant")
                self.issues.err(where, f"symbol {n!r} resolves nowhere (not a quantity, parameter, constant, "
                                       f"project parameter or material property)", hint=hint)
                continue
            q = Q_(rec["value"], rec["unit"] or "").to_base_units()
            st[n] = Sym(n, "material", str(q.units), (), float(q.magnitude),
                        source=f"materials:{mat}#{n} ({rec['source']})")
            if "UNVERIFIED" in rec["source"]:
                self.issues.warn(where, f"{mat}#{n} = {rec['value']} {rec['unit']} is an unverified value")
        return st

    def _region_part(self, region: str | None) -> str | None:
        if region is None:
            return None
        return self.project.region_part(region)

    def _region_dims(self, p: Parsed) -> dict:
        out = {}
        for key, rname in p.regions.items():
            out[key] = 3 if self.project.is_part(rname) else 2
        return out

    def _equations(self):
        I = self.issues
        for k, e in enumerate(self.study.get("equations", [])):
            eid = e.get("id") or f"eq{k}"
            where = f"equations.{eid}"
            kind = e.get("kind")
            if kind not in ("algebraic", "ode", "pde"):
                I.err(where, f"equation kind must be algebraic, ode or pde, not {kind!r}")
                continue
            try:
                p = parse(e.get("expr", ""), where)
            except StudyError as err:
                I.add(err, where)
                continue
            if p.rhs is None:
                I.err(where, "equation needs '='")
                continue
            region = e.get("region")
            part = None
            if region is not None:
                if not self.project.is_part(region) and not self.project.has_region(region):
                    I.err(where, f"unknown region {region!r}")
                    continue
                part = self._region_part(region)
            if kind == "pde" and region is None:
                I.err(where, "a pde needs a region (the part it is solved on)")
                continue
            for key, rname in p.regions.items():
                if not (self.project.is_part(rname) or self.project.has_region(rname)):
                    I.err(where, f"integral() over unknown region {rname!r}")
                elif not self.project.is_part(rname):
                    try:
                        if not self.project.region_faces(rname):
                            I.err(where, f"region {rname!r} resolves to no faces after the last rebuild",
                                  hint="a later feature may have consumed the face; re-select the region")
                    except StudyError as err:
                        I.add(err, where)
            st = self._geo_syms(p, self._material_overlay(p.names, part, where), where)
            if any(n not in st and n not in COORDS and n != "n" for n in p.names):
                continue  # already reported by _material_overlay
            try:
                a = check(p.lhs, st, where, self._region_dims(p))
                b = check(p.rhs, st, where, self._region_dims(p))
                if a.shape != b.shape and not (p.lhs == 0 or p.rhs == 0):
                    raise StudyError(f"left side is shape {a.shape} but right side is {b.shape}", where=where)
                zero_side = p.lhs == 0 or p.rhs == 0
                if a.d != b.d and not zero_side:
                    raise StudyError(f"dimension mismatch across '=': left is [{fmt_dim(a.d)}], right is [{fmt_dim(b.d)}]",
                                     where=where)
            except StudyError as err:
                I.add(err, where)
                continue
            self.eqs.append(Eq(eid, kind, p, region, part, st, doc=e))

    def _boundaries(self):
        I = self.issues
        by_id = {e.id: e for e in self.eqs}
        for k, b in enumerate(self.study.get("boundary_conditions", [])):
            where = f"boundary_conditions[{k}]"
            eq = by_id.get(b.get("equation"))
            if eq is None:
                if b.get("equation") not in [e.get("id") for e in self.study.get("equations", [])]:
                    I.err(where, f"unknown equation {b.get('equation')!r}")
                continue
            if eq.kind != "pde":
                I.err(where, f"boundary conditions apply to pde equations; {eq.id!r} is {eq.kind}")
                continue
            btype = b.get("type")
            alias = {"flux": "flux", "neumann": "flux", "traction": "flux", "robin": "flux",
                     "dirichlet": "dirichlet", "value": "dirichlet", "fixed": "dirichlet",
                     "natural": "natural", "insulated": "natural", "symmetry_flux": "natural", "free": "natural"}
            if btype not in alias:
                I.err(where, f"boundary type {btype!r}; use dirichlet, flux or natural")
                continue
            on = b.get("on")
            try:
                faces = self.project.region_faces(on, eq.part)
            except StudyError as err:
                I.add(err, where)
                continue
            if not faces:
                I.err(where, f"region {on!r} resolves to no faces of part {eq.part!r} after the last rebuild",
                      hint="a later feature may have consumed the face; re-select the region")
                continue
            entry = {"eq": eq, "type": alias[btype], "on": on, "faces": faces, "where": where, "doc": b}
            if alias[btype] != "natural":
                txt = b.get("expr", b.get("value"))
                if txt is None:
                    I.err(where, "boundary condition needs expr")
                    continue
                entry["text"] = txt
            self.bcs.append(entry)

    # ================================================================ planning
    def _plan(self):
        I = self.issues
        fields = {n for n, s in self.base.items() if s.role == "field"}
        scalars = {n for n, s in self.base.items() if s.role == "scalar"}
        assigned: dict[str, Eq] = {}
        alg: list[Eq] = []
        for e in self.eqs:
            names = e.parsed.names
            if e.kind == "pde":
                fs = [n for n in names if n in fields]
                if len(fs) != 1:
                    I.err(f"equations.{e.id}", f"a pde must involve exactly one field quantity, found {fs or 'none'}"
                          + ("; coupled multi-field PDEs are not supported in v0" if len(fs) > 1 else ""),
                          kind="not_supported" if len(fs) > 1 else "validation")
                    continue
                e.unknown = fs[0]
                fs_region = self.base[fs[0]].region
                if fs_region and self._region_part(fs_region) != e.part:
                    I.err(f"equations.{e.id}", f"field {fs[0]!r} lives on {fs_region!r} but the equation is on {e.region!r}")
            elif e.kind == "ode":
                dts = [a.args[0] for a in find_ops(e.parsed.residual, "dt")]
                us = {s.name for d in dts for s in d.free_symbols if s.name in scalars}
                if len(us) != 1:
                    I.err(f"equations.{e.id}", f"an ode needs dt() of exactly one scalar quantity, found {sorted(us) or 'none'}")
                    continue
                e.unknown = us.pop()
                if self.quantities[e.unknown].get("initial") is None:
                    I.err(f"quantities.{e.unknown}", f"{e.unknown!r} is integrated in time and needs 'initial'")
                if any(n in fields for n in e.parsed.names):
                    I.err(f"equations.{e.id}", "an ode may reach fields only through integral()")
            else:
                if find_ops(e.parsed.residual, "dt"):
                    I.err(f"equations.{e.id}", "dt() in an algebraic equation; make it kind ode")
                    continue
                alg.append(e)
                continue
            if e.unknown in assigned:
                I.err(f"equations.{e.id}", f"{e.unknown!r} is already determined by {assigned[e.unknown].id!r}")
                continue
            assigned[e.unknown] = e
        # algebraic equations <-> remaining scalars: bipartite matching
        free = [n for n in scalars if n not in assigned]
        cand = {e.id: [n for n in e.parsed.names if n in free] for e in alg}
        match: dict[str, str] = {}  # scalar -> eq id

        def aug(eid, seen):
            for n in cand[eid]:
                if n in seen:
                    continue
                seen.add(n)
                if n not in match or aug(match[n], seen):
                    match[n] = eid
                    return True
            return False

        for e in alg:
            if not aug(e.id, set()):
                I.err(f"equations.{e.id}", "this algebraic equation determines no new quantity "
                      "(over-determined, or every quantity in it is already solved by another equation)")
        byid = {e.id: e for e in alg}
        for n, eid in match.items():
            byid[eid].unknown = n
            assigned[n] = byid[eid]
        for n in list(scalars) + list(fields):
            if n not in assigned:
                I.err(f"quantities.{n}", f"quantity {n!r} is not determined by any equation (under-determined)")
        if I.errors:
            return
        # dependency graph -> strongly connected components in solve order
        eqs = [e for e in self.eqs if e.unknown]
        deps = {e.id: set() for e in eqs}
        for e in eqs:
            ns = set(e.parsed.names)
            for b in self.bcs:
                if b["eq"] is e and "text" in b:
                    try:
                        ns |= parse(str(b["text"]), b["where"]).names if not _is_plain_quantity(b["text"]) else set()
                    except StudyError:
                        pass
            for n in ns:
                if n in assigned and assigned[n] is not e:
                    deps[e.id].add(assigned[n].id)
        self.order = [[next(e for e in eqs if e.id == i) for i in comp] for comp in _tarjan(deps)]

    def _scope(self):
        I = self.issues
        for comp in self.order:
            kinds = {e.kind for e in comp}
            if "pde" in kinds and len(comp) > 1:
                I.err(f"equations.{comp[0].id}", "a PDE coupled in a loop with other equations ("
                      + ", ".join(e.id for e in comp) + ")", kind="not_supported")
            if "ode" in kinds and "algebraic" in kinds:
                pass  # handled by symbolic elimination; failures surface at solve
        # compile every PDE symbolically now: scope errors belong to validate
        for e in self.eqs:
            if e.kind != "pde" or not e.unknown:
                continue
            try:
                comp = compile_pde(e.parsed.residual, e.symtab, e.unknown, f"equations.{e.id}")
            except StudyError as err:
                I.add(err, f"equations.{e.id}")
                continue
            e.compiled = comp
            self._check_bcs(e, comp)
            if comp.has_dt and not self.study.get("time"):
                I.err(f"equations.{e.id}", "equation has dt() but the study has no time block")
            if comp.has_dt and self.quantities[e.unknown].get("initial") is None:
                I.err(f"quantities.{e.unknown}", f"{e.unknown!r} is transient and needs 'initial'")

    def _check_bcs(self, e: Eq, comp):
        I = self.issues
        u = self.base[e.unknown]
        divs = find_ops(e.parsed.residual, "div") + find_ops(e.parsed.residual, "laplacian")
        for b in [b for b in self.bcs if b["eq"] is e]:
            if b["type"] == "natural":
                continue
            where = b["where"]
            txt = b["text"]
            st = self._bc_symtab(txt, e.part, where)
            if b["type"] == "dirichlet":
                try:
                    b["lf"] = self._bc_value(txt, st, e, u.dim, u.shape, where)
                except StudyError as err:
                    I.add(err, where)
                continue
            # flux: n.F must have the dimension of the vector under div
            if len(comp.vol.divs) != 1:
                I.err(where, f"a flux condition needs exactly one div() term in {e.id!r}, found {len(comp.vol.divs)}",
                      kind="not_supported")
                continue
            try:
                D = check(e.parsed.lhs if e.parsed.lhs != 0 else e.parsed.rhs, e.symtab, f"equations.{e.id}")
                want_d = D.d * LEN
                want_shape = D.shape
                p = parse(str(txt), where)
                g = check(p.residual, st, where)
                if g.shape != want_shape:
                    raise StudyError(f"flux value is shape {g.shape} but the equation is shape {want_shape}", where=where)
                if g.d != want_d:
                    raise StudyError(
                        f"flux has dimension [{fmt_dim(g.d)}]; for this equation a flux (n.(a*F) for its term "
                        f"a*div(F)) must be [{fmt_dim(want_d)}]", where=where)
                b["lf"] = compile_boundary(p.residual, st, e.unknown, where)
            except StudyError as err:
                I.add(err, where)

    def _bc_value(self, txt, st, e, want_dim, want_shape, where) -> LF:
        if isinstance(txt, (int, float)) and float(txt) == 0:
            return LF.known(_zero(want_shape))
        if isinstance(txt, str) and txt.strip() in ("0", "0.0"):
            return LF.known(_zero(want_shape))
        vec = None
        try:
            vec = _vector_value(txt)
        except Exception:
            vec = None
        if vec is not None:
            arr, u = vec
            if dim(u) != want_dim:
                raise StudyError(f"value has dimension [{fmt_dim(dim(u))}], expected [{fmt_dim(want_dim)}]", where=where)
            a = np.empty((3,), dtype=object)
            a[:] = [sp.Float(v) for v in arr]
            return LF.known(a)
        if _is_plain_quantity(txt):
            q = quantity(txt)
            if q.dimensionality != want_dim:
                raise StudyError(f"value {txt!r} has dimension [{fmt_dim(q.dimensionality)}], expected [{fmt_dim(want_dim)}]",
                                 where=where)
            v = sp.Float(float(q.to_base_units().magnitude))
            return LF.known(_full(want_shape, v))
        p = parse(str(txt), where)
        g = check(p.residual, st, where)
        if g.d != want_dim:
            raise StudyError(f"value has dimension [{fmt_dim(g.d)}], expected [{fmt_dim(want_dim)}]", where=where)
        lf = compile_boundary(p.residual, st, e.unknown, where)
        if not lf.is_known:
            raise StudyError("a dirichlet value cannot depend on the unknown itself", where=where)
        if lf.shape != want_shape:
            if lf.shape == () and want_shape:
                return LF.known(_full(want_shape, lf.const[()]))
            raise StudyError(f"value shape {lf.shape} but field shape {want_shape}", where=where)
        return lf

    # ================================================================ solve
    def solve(self, progress: Callable[[float, str], None] | None = None) -> dict:
        v = self.validate()
        if not v["valid"]:
            raise StudyError("study is invalid", "validation")
        prog = progress or (lambda f, m: None)
        checks_req = list(self.study.get("checks", []))
        t0 = _time.time()
        base = self.last_run = self._run(1.0, lambda f, m: prog(0.05 + 0.55 * f if "mesh_convergence" in checks_req else 0.05 + 0.85 * f, m))
        checks = []
        fine = None
        for c in checks_req:
            if c == "units":
                n_eq = len(self.eqs)
                n_bc = len([b for b in self.bcs if b["type"] != "natural"])
                checks.append({"name": "units", "status": "pass",
                               "detail": f"{n_eq} equations and {n_bc} boundary conditions dimensionally consistent"})
            elif c in BALANCE_CHECKS:
                checks.append(self._balance_check(c, base))
            elif c == "mesh_convergence":
                if not base["pde"]:
                    checks.append({"name": c, "status": "not_run", "detail": "no PDE in this study"})
                    continue
                prog(0.62, "mesh_convergence: re-solving on a refined mesh")
                try:
                    fine = self._run(1.6, lambda f, m: prog(0.62 + 0.33 * f, "refined: " + m))
                    checks.append(self._convergence(base, fine))
                except StudyError as err:
                    checks.append({"name": c, "status": "fail", "detail": f"refined solve failed: {err}"})
            else:
                checks.append({"name": c, "status": "not_run", "detail": f"unknown check {c!r}"})
        status = "failed_checks" if any(c["status"] == "fail" for c in checks) else "ok"
        res = self._results(base, checks, status)
        res["warnings"] = v["warnings"]
        res["solve_seconds"] = round(_time.time() - t0, 3)
        prog(1.0, status)
        return res

    def _mesh(self, part: str, refine: float):
        from .mesh import mesh_part

        key = (part, refine)
        if key not in self._meshes:
            sol_cfg = self.study.get("solver", {})
            size = si(sol_cfg["mesh_size"], expect="m") if sol_cfg.get("mesh_size") else None
            try:
                self._meshes[key] = mesh_part(self.project.built(part), size, refine)
            except Exception as err:
                raise StudyError(f"meshing part {part!r} failed: {err}", "solver") from err
        return self._meshes[key]

    def _run(self, refine: float, prog) -> dict:
        self._refine = refine
        if not hasattr(self, "_meshes"):
            self._meshes = {}
        st = self.study
        tb = st.get("time")
        t_end = si(tb["end"], expect="s") if tb else None
        steps = int(tb.get("steps", 100)) if tb else 0
        tgrid = np.linspace(0.0, t_end, steps + 1) if tb else None
        known: dict[str, Any] = {}  # scalar name -> float or np.ndarray over tgrid
        fields: dict[str, dict] = {}
        pde_info: list[dict] = []
        n_blocks = max(1, len(self.order))
        for bi, comp in enumerate(self.order):
            kinds = {e.kind for e in comp}
            frac = bi / n_blocks
            if kinds == {"pde"}:
                e = comp[0]
                prog(frac, f"pde {e.id}: meshing")
                info = self._solve_pde(e, known, refine, t_end, steps,
                                       lambda f, m: prog(frac + f / n_blocks, f"pde {e.id}: {m}"))
                fields[e.unknown] = info
                pde_info.append(info)
            elif "ode" in kinds:
                prog(frac, "ode " + ",".join(e.id for e in comp))
                known.update(self._solve_ode(comp, known, fields, tgrid))
            else:
                prog(frac, "algebraic " + ",".join(e.id for e in comp))
                known.update(self._solve_alg(comp, known, fields, tgrid))
        return {"scalars": known, "fields": fields, "pde": pde_info, "tgrid": tgrid}

    # -------------------------------------------------------------- pde
    def _symtab_with(self, st: dict, known: dict) -> dict:
        out = {}
        for n, s in st.items():
            if s.role == "scalar":
                v = known.get(n)
                if isinstance(v, np.ndarray):
                    raise NotSupported(f"a time-varying scalar ({n!r}) feeding a PDE")
                out[n] = Sym(n, s.role, s.unit, s.shape, v, s.source, s.region)
            else:
                out[n] = s
        return out

    def _solve_pde(self, e: Eq, known: dict, refine: float, t_end, steps, prog) -> dict:
        from .mesh import mesh_part

        st = self._symtab_with(e.symtab, known)
        comp = compile_pde(e.parsed.residual, st, e.unknown, f"equations.{e.id}")
        built = self.project.built(e.part)
        sol_cfg = self.study.get("solver", {})
        vm = self._mesh(e.part, refine)
        bcs = []
        for b in [b for b in self.bcs if b["eq"] is e]:
            if b["type"] == "natural":
                continue
            facets = np.concatenate([vm.face_facets[i] for i in b["faces"] if i in vm.face_facets])
            stb = self._symtab_with(self._bc_symtab(b["text"], e.part, b["where"]), known)
            if b["type"] == "dirichlet":
                lf = self._bc_value(b["text"], stb, e, self.base[e.unknown].dim, self.base[e.unknown].shape, b["where"])
                comps = b["doc"].get("components")
                comps = None if comps is None else ["xyz".index(c) if isinstance(c, str) else int(c) for c in comps]
                bcs.append(fem.BC("dirichlet", facets, lf, comps, b["where"]))
            else:
                g = compile_boundary(parse(str(b["text"]), b["where"]).residual, stb, e.unknown, b["where"])
                bcs.append(fem.BC("flux", facets, g, None, b["where"]))
        q = self.quantities[e.unknown]
        init = None
        if comp.has_dt:
            init = self._bc_value(q["initial"], self._symtab_with(e.symtab, known), e, self.base[e.unknown].dim,
                                  self.base[e.unknown].shape, f"quantities.{e.unknown}.initial")
        order = int(sol_cfg.get("order", 1 if comp.shape == () else 2))
        P = fem.Problem(comp, vm.mesh, bcs, order, init, t_end, steps, float(sol_cfg.get("theta", 1.0)), prog)
        try:
            S = fem.solve(P)
        except StudyError:
            raise
        except Exception as err:
            raise StudyError(f"solver failed on {e.id!r}: {type(err).__name__}: {err}", "solver") from err
        return {"eq": e, "comp": comp, "vm": vm, "sol": S, "bcs": bcs, "built": built,
                "ndofs": S.asm.basis.N, "nelem": vm.mesh.nelements}

    # -------------------------------------------------------------- scalars
    def _env(self, st: dict, known: dict, ti: int | None) -> dict:
        env = {}
        for n, s in st.items():
            if s.role in ("parameter", "constant", "material", "geometry"):
                env[n] = s.value
            elif s.role == "scalar" and n in known:
                v = known[n]
                env[n] = v[ti] if isinstance(v, np.ndarray) and ti is not None else (v if not isinstance(v, np.ndarray) else v[-1])
        return env

    def _integrals(self, e: Eq, fields: dict, known: dict, tgrid) -> tuple[sp.Expr, dict]:
        """Replace each integral(...) in e by a symbol; return symbol -> values (float or per-time array)."""
        repl, vals = {}, {}
        for k, node in enumerate(find_ops(e.parsed.residual, "integral")):
            inner, rkey = node.args
            rname = e.parsed.regions[rkey.name]
            fnames = [n for n in (s.name for s in inner.free_symbols) if n in fields]
            if len(fnames) > 1:
                raise NotSupported(f"integral over two fields at once: {node}")
            sym = sp.Symbol(f"__int{k}")
            repl[node] = sym
            if fnames:
                info = fields[fnames[0]]
                fld = fnames[0]
            else:
                info, fld = None, None
            part = self.project.region_part(rname)
            if info is None:
                # integral of a known expression (e.g. integral(1, R), the mesh
                # measure): integrate on the same mesh a field would use
                from skfem import ElementTetP1

                vm = self._mesh(part, self._refine)
                facets = None if self.project.is_part(rname) else np.concatenate(
                    [vm.face_facets[i] for i in self.project.region_faces(rname, part)])
                st = self._material_overlay({s.name for s in inner.free_symbols}, part, f"equations.{e.id}")
                vals[sym.name] = integrate(inner, vm.mesh, ElementTetP1(), None, facets,
                                           self._env(st, known, None), None, 0.0)
                continue
            if info["eq"].part != part:
                raise StudyError(f"integral over {rname!r} but field {fld!r} lives on {info['eq'].part!r}")
            vm, S = info["vm"], info["sol"]
            if self.project.is_part(rname):
                facets = None
            else:
                faces = self.project.region_faces(rname, part)
                facets = np.concatenate([vm.face_facets[i] for i in faces])
            st = self._material_overlay({s.name for s in inner.free_symbols}, part, f"equations.{e.id}")
            out = []
            for ti, (t, U) in enumerate(zip(S.times, S.U)):
                env = self._env(st, known, ti if len(S.times) > 1 else None)
                out.append(integrate(inner, vm.mesh, S.asm.basis.elem, U, facets, env, fld, t))
            vals[sym.name] = np.array(out) if len(out) > 1 else out[0]
        return e.parsed.residual.xreplace(repl), vals

    def _solve_alg(self, comp: list[Eq], known: dict, fields: dict, tgrid) -> dict:
        unknowns = [e.unknown for e in comp]
        U = [sp.Symbol(n) for n in unknowns]
        residuals, extra = [], {}
        for e in comp:
            r, iv = self._integrals(e, fields, known, tgrid)
            residuals.append(r)
            extra.update(iv)
        st_all = {}
        for e in comp:
            st_all.update(e.symtab)
        series = [n for n in list(known) + list(extra)
                  if isinstance((known | extra).get(n), np.ndarray)]
        used_series = [n for n in series if any(sp.Symbol(n) in r.free_symbols for r in residuals)]
        nt = len(tgrid) if (used_series and tgrid is not None) else None
        if used_series and nt is None:
            nt = len(next((known | extra)[n] for n in used_series))

        def subs_at(ti):
            env = self._env(st_all, known, ti)
            for n, v in extra.items():
                env[n] = v[ti] if isinstance(v, np.ndarray) and ti is not None else v
            sub = {}
            for r in residuals:
                for s in r.free_symbols:
                    if s.name in unknowns or s.name in COORDS:
                        continue
                    if s.name not in env:
                        raise StudyError(f"{s.name!r} has no value when solving {', '.join(unknowns)}", "solver")
                    val = env[s.name]
                    if np.ndim(val):
                        raise NotSupported(f"vector {s.name!r} in an algebraic equation")
                    sub[s] = sp.Float(float(val))
            return [sp.sympify(r).xreplace(sub) for r in residuals]

        def solve_once(rs, guess):
            # linear fast path
            try:
                A, b = sp.linear_eq_to_matrix(rs, U)
                if not A.free_symbols and not b.free_symbols:
                    An = np.array(A, dtype=float)
                    bn = np.array(b, dtype=float).ravel()
                    if np.linalg.matrix_rank(An) == len(U):
                        return np.linalg.solve(An, bn)
            except Exception:
                pass
            from scipy.optimize import root

            f = sp.lambdify([U], rs, "numpy")
            scale = np.where(np.abs(guess) > 0, np.abs(guess), 1.0)
            sol = root(lambda xs: np.array(f(xs * scale), dtype=float), guess / scale, method="hybr")
            x = sol.x * scale
            resid = np.abs(np.array(f(x), dtype=float))
            ref = max(1e-300, max(abs(float(sp.Abs(a))) for r in rs for a in sp.Add.make_args(sp.expand(r).xreplace(dict(zip(U, x))))))
            if not sol.success or (resid > 1e-8 * ref + 1e-300).any():
                raise StudyError(f"could not solve {', '.join(unknowns)} (nonlinear solver: {sol.message})", "solver")
            return x

        guess = np.array([_guess(self.quantities[n]) for n in unknowns])
        if nt is None:
            x = solve_once(subs_at(None), guess)
            return {n: float(v) for n, v in zip(unknowns, x)}
        out = np.zeros((nt, len(U)))
        for ti in range(nt):
            x = solve_once(subs_at(ti), guess)
            out[ti] = x
            guess = np.where(x != 0, x, guess)
        return {n: out[:, j] for j, n in enumerate(unknowns)}

    def _solve_ode(self, comp: list[Eq], known: dict, fields: dict, tgrid) -> dict:
        from scipy.integrate import solve_ivp

        if tgrid is None:
            raise StudyError("ode equations need a time block {end, steps}")
        odes = [e for e in comp if e.kind == "ode"]
        algs = [e for e in comp if e.kind == "algebraic"]
        y = [sp.Symbol(e.unknown) for e in odes]
        dts = [sp.Symbol(f"__d_{e.unknown}") for e in odes]
        st_all = {}
        for e in comp:
            st_all.update(e.symtab)
        res = []
        extra = {}
        for e in odes + algs:
            r, iv = self._integrals(e, fields, known, tgrid)
            extra.update(iv)
            r = r.replace(lambda a: isinstance(a, sp.Function) and type(a).__name__ == "dt",
                          lambda a: _dt_sym(a, odes))
            res.append(r)
        a_unk = [sp.Symbol(e.unknown) for e in algs]
        sol = sp.solve(res, dts + a_unk, dict=True)
        if not sol:
            raise StudyError("cannot solve the ode system for its time derivatives (implicit DAE?)", "not_supported")
        sol = sol[0]
        rhs = [sol[d] for d in dts]
        env = self._env(st_all, known, None)
        series = {n: v for n, v in (known | extra).items() if isinstance(v, np.ndarray)}
        others = sorted({s for r in rhs + [sol[a] for a in a_unk] for s in r.free_symbols}
                        - set(y) - {COORDS["t"]}, key=lambda s: s.name)
        static = {s: sp.Float(float(env[s.name])) for s in others if s.name not in series and s.name in env
                  and np.ndim(env[s.name]) == 0}
        if extra:
            static.update({sp.Symbol(n): sp.Float(float(v)) for n, v in extra.items() if not isinstance(v, np.ndarray)})
        dyn = [s for s in others if s not in static]
        missing = [s.name for s in dyn if s.name not in series]
        if missing:
            raise StudyError(f"no value for {missing} in the ode system", "solver")
        rhs = [r.xreplace(static) for r in rhs]
        f = sp.lambdify([COORDS["t"], y, dyn], rhs, "numpy")
        tg = tgrid

        def fun(t, yy):
            dv = [np.interp(t, tg, series[s.name]) for s in dyn]
            return np.array(f(t, yy, dv), dtype=float)

        y0 = []
        for e in odes:
            v, _ = _si_value(self.quantities[e.unknown]["initial"], self.project.param_quantities())
            y0.append(float(v))
        r = solve_ivp(fun, (tg[0], tg[-1]), y0, t_eval=tg, method="LSODA", rtol=1e-8, atol=1e-12)
        if not r.success:
            raise StudyError(f"ode integration failed: {r.message}", "solver")
        out = {e.unknown: r.y[i] for i, e in enumerate(odes)}
        if algs:
            fa = sp.lambdify([COORDS["t"], y, dyn], [sol[a].xreplace(static) for a in a_unk], "numpy")
            vals = np.array([fa(t, r.y[:, k], [series[s.name][k] for s in dyn]) for k, t in enumerate(tg)], dtype=float)
            for j, e in enumerate(algs):
                out[e.unknown] = vals[:, j]
        return out

    # -------------------------------------------------------------- checks
    def _balance_check(self, name: str, run: dict) -> dict:
        if not run["pde"]:
            return {"name": name, "status": "not_run", "detail": "no PDE: a balance is not definable for this study"}
        worst, gap, details = 0.0, 0.0, []
        for info in run["pde"]:
            try:
                r, d, g = _pde_balance(info, self.project)
            except Exception as err:
                return {"name": name, "status": "not_run", "detail": f"could not evaluate balance: {err}"}
            worst, gap = max(worst, r), max(gap, g)
            details.append(d)
        st = "fail" if worst > BAL_FAIL else "warn" if (worst > BAL_WARN or gap > GAP_WARN) else "pass"
        if st == "warn" and gap > GAP_WARN and worst <= BAL_WARN:
            details.append("balanced, but boundary flux is under-resolved where the gap is large: "
                           "refine the mesh there before trusting a flux read from the gradient")
        return {"name": name, "status": st, "detail": "; ".join(details), "value": float(worst), "flux_gap": float(gap)}

    def _convergence(self, base: dict, fine: dict) -> dict:
        worst, det = 0.0, []
        for a in base["pde"]:
            b = next(x for x in fine["pde"] if x["eq"].id == a["eq"].id)
            # compare at the nearest refined surface vertex: probing coarse
            # vertices inside the refined mesh fails on curved faces, where a
            # vertex on the true surface lies just outside the finer facets
            from scipy.spatial import cKDTree

            verts, _, _ = fem.surface(a["vm"].mesh)
            fverts, _, _ = fem.surface(b["vm"].mesh)
            pa = a["vm"].mesh.p[:, verts].T
            pb = b["vm"].mesh.p[:, fverts].T
            _, near = cKDTree(pb).query(pa)
            ncomp = a["comp"].ncomp
            pairs = [(fem.vertex_values(a["sol"].asm, Ua, verts), fem.vertex_values(b["sol"].asm, Ub, fverts)[near])
                     for Ua, Ub in zip(a["sol"].U, b["sol"].U)]
            # one scale for the whole run: early steps of a transient have a
            # tiny range, and judging them against it inflates the change
            if ncomp > 1:
                scale = max(max(np.linalg.norm(vb, axis=1).max() for _, vb in pairs), 1e-300)
                rel = max(np.linalg.norm(va - vb, axis=1).max() for va, vb in pairs) / scale
            else:
                lo = min(vb.min() for _, vb in pairs)
                hi = max(vb.max() for _, vb in pairs)
                # floor: a near-uniform steady field must not turn a 0.1 K
                # wobble into a 20% "change" (fields are SI, so K for T)
                amax = max(np.abs(vb).max() for _, vb in pairs)
                scale = max(hi - lo, 1e-3 * amax, 1e-300)
                norm_by = "its range over the run" if hi - lo >= 1e-3 * amax else "0.1% of its magnitude (field nearly uniform)"
                absd = max(np.abs(va - vb).max() for va, vb in pairs)
                rel = absd / scale
            worst = max(worst, rel)
            if ncomp > 1:
                norm_by, absd = "its largest magnitude", rel * scale
            det.append(f"{a['eq'].unknown}: max surface change {absd:.3g} (SI), {100 * rel:.2g}% of {norm_by} "
                       f"({a['nelem']} -> {b['nelem']} elements)")
        for n, va in base["scalars"].items():
            vb = fine["scalars"].get(n)
            if vb is None:
                continue
            fa, fb = np.atleast_1d(va), np.atleast_1d(vb)
            if np.allclose(fa, fb, rtol=1e-12, atol=0):
                continue
            rel = float(np.max(np.abs(fa - fb)) / max(np.max(np.abs(fb)), 1e-300))
            worst = max(worst, rel)
            det.append(f"{n}: {100 * rel:.2g}%")
        st = "fail" if worst > CONV_FAIL else "warn" if worst > CONV_WARN else "pass"
        return {"name": "mesh_convergence", "status": st, "detail": "; ".join(det), "value": float(worst)}

    # -------------------------------------------------------------- results
    def _results(self, run: dict, checks: list, status: str) -> dict:
        outs = {o["quantity"]: o for o in self.study.get("outputs", [])}
        scalars = {}
        for n, v in run["scalars"].items():
            q = self.quantities.get(n, {})
            unit = outs.get(n, {}).get("display_unit") or q.get("unit") or ""
            conv = lambda a: from_si(a, unit) if unit else a
            entry = {"value": float(conv(v[-1] if isinstance(v, np.ndarray) else v)), "unit": unit}
            if isinstance(v, np.ndarray):
                entry["series"] = {"times": run["tgrid"].tolist(), "values": np.asarray(conv(v), dtype=float).tolist()}
            scalars[n] = entry
        fields, blobs, sections = {}, {}, {}
        for info in run["pde"]:
            n = info["eq"].unknown
            q = self.quantities[n]
            unit = outs.get(n, {}).get("display_unit") or q.get("unit") or ""
            blob, rng = field_blob(info, unit)
            fields[n] = {"region": q.get("region"), "unit": unit, "times": list(map(float, info["sol"].times)),
                         "range": rng, "components": info["comp"].ncomp,
                         "mesh": f"study.field:{self.sid}/{n}",
                         "elements": int(info["nelem"]), "dofs": int(info["ndofs"])}
            if n in outs and outs[n].get("viz"):
                fields[n]["viz"] = outs[n]["viz"]
            blobs[n] = blob
            sections[n] = section_data(info, unit)
        res = {"study": self.sid, "status": status, "scalars": scalars, "fields": fields, "checks": checks}
        self.blobs = blobs
        self.sections = sections
        return res


# ------------------------------------------------------------------ helpers

def _probe_vec(Pr, U, nv):
    # vector P2: probes maps all dofs -> interleaved component values
    v = Pr @ U
    return v.reshape(3, nv).T if v.shape[0] == 3 * nv else v.reshape(nv, 3)


def _zero(shape):
    a = np.empty(shape, dtype=object)
    a.fill(sp.Integer(0))
    return a


def _full(shape, v):
    a = np.empty(shape, dtype=object)
    a.fill(v)
    return a


def _names_of(txt) -> set[str]:
    if not isinstance(txt, str) or _is_plain_quantity(txt) or txt.strip().startswith("["):
        return set()
    try:
        return parse(txt).names
    except StudyError:
        return set()


def _is_plain_quantity(txt) -> bool:
    if not isinstance(txt, str):
        return isinstance(txt, (int, float, dict))
    try:
        quantity(txt)
        return True
    except Exception:
        return False


def _guess(q: dict) -> float:
    g = q.get("guess")
    if g is None:
        return 1.0
    try:
        return si(g)
    except Exception:
        return 1.0


def _dt_sym(a, odes):
    arg = a.args[0]
    for e in odes:
        s = sp.Symbol(e.unknown)
        if arg == s:
            return sp.Symbol(f"__d_{e.unknown}")
        if arg.has(s):
            c = sp.diff(arg, s)
            if not c.has(s):
                return c * sp.Symbol(f"__d_{e.unknown}")
    raise NotSupported(f"dt() of {arg}")


def _tarjan(graph: dict[str, set]) -> list[list[str]]:
    """SCCs in dependency order (dependencies first)."""
    index, low, on, stack, out = {}, {}, set(), [], []
    counter = [0]

    def strong(v):
        index[v] = low[v] = counter[0]
        counter[0] += 1
        stack.append(v)
        on.add(v)
        for w in graph[v]:
            if w not in index:
                strong(w)
                low[v] = min(low[v], low[w])
            elif w in on:
                low[v] = min(low[v], index[w])
        if low[v] == index[v]:
            comp = []
            while True:
                w = stack.pop()
                on.discard(w)
                comp.append(w)
                if w == v:
                    break
            out.append(comp)

    for v in graph:
        if v not in index:
            strong(v)
    return out


def _bc_dofs(asm, b) -> list[np.ndarray]:
    """Per-component dof indices fixed by one dirichlet condition."""
    dofs = asm.basis.get_dofs(facets=b.facets)
    if asm.scalar:
        return [dofs.all()]
    comps = b.components if b.components is not None else range(3)
    out = []
    for c in range(3):
        out.append(dofs.all([f"u^{c + 1}"]) if c in comps else np.zeros(0, dtype=np.int64))
    return out


def _pde_balance(info: dict, project) -> tuple[float, str, float]:
    """Global balance with test function 1 (partition of unity, per component):
    storage + volume terms + flux conditions + dirichlet-face flux = 0.

    Graded on the dirichlet flux taken from the discrete residual at the fixed
    dofs (the reaction), which is the variationally consistent boundary flux;
    a nonzero residual then means an assembly/formulation error. The same flux
    recovered from the solution gradient is reported alongside: a large gap
    means the boundary flux is under-resolved there (thermal shocks, corner
    singularities) even when the field itself is accurate -> warn."""
    S = info["sol"]
    asm = S.asm
    P = asm.P
    th = P.theta
    ncomp = len(asm.idx)
    times = S.times
    steady = len(times) == 1
    dir_bcs = [b for b in info["bcs"] if b.kind == "dirichlet"]
    flux_idx = {id(b): i for i, (b, *_r) in enumerate(asm.flux)}
    M = asm.mass()
    # later conditions win on shared dofs, as in Assembler.dirichlet
    owner: dict[int, int] = {}
    for bi, b in enumerate(dir_bcs):
        for c, d in enumerate(_bc_dofs(asm, b)):
            for i in d:
                owner[int(i)] = bi
    sel = [[np.array(sorted(i for i, o in owner.items() if o == bi and (asm.scalar or i % 3 == c)), dtype=np.int64)
            for c in range(ncomp)] for bi in range(len(dir_bcs))]
    terms: dict[str, np.ndarray] = {}
    grad_terms: dict[str, np.ndarray] = {}

    def add(d, name, v):
        d[name] = d.get(name, np.zeros(ncomp)) + v

    if steady:
        steps = [(0, 0.0, 1.0)]
    else:
        steps = [(k, times[k], times[k] - times[k - 1]) for k in range(1, len(times))]
    K_prev = L_prev = None
    for k, t, w in steps:
        U = S.U[k]
        K, L = asm.stiffness(t), asm.load(t)
        if steady:
            r = K @ U + L
        else:
            if K_prev is None:
                K_prev, L_prev = asm.stiffness(times[k - 1]), asm.load(times[k - 1])
            Up = S.U[k - 1]
            r = M @ (U - Up) / w + th * (K @ U + L) + (1 - th) * (K_prev @ Up + L_prev)
        K_prev, L_prev = K, L
        tq = t if th == 1.0 or steady else t  # forms evaluated where the scheme evaluates them
        add(terms, "volume", w * (th * fem.volume_terms(asm, U, tq, "K") +
                                  ((1 - th) * fem.volume_terms(asm, S.U[k - 1], times[k - 1], "K") if not steady else 0)))
        for b in info["bcs"]:
            if b.kind == "flux":
                v = th * fem.bc_flux_one(asm, flux_idx[id(b)], U, t)
                if not steady and th != 1.0:
                    v = v + (1 - th) * fem.bc_flux_one(asm, flux_idx[id(b)], S.U[k - 1], times[k - 1])
                add(terms, f"flux@{b.where}", w * v)
        for bi, b in enumerate(dir_bcs):
            react = np.array([-r[sel[bi][c]].sum() if len(sel[bi][c]) else 0.0 for c in range(ncomp)])
            add(terms, f"dirichlet@{b.where}", w * react)
            add(grad_terms, f"dirichlet@{b.where}", w * fem.flux_through(asm, U, b.facets, t))
    if not steady:
        terms["storage"] = fem.volume_terms(asm, S.U[-1], times[-1], "M") - fem.volume_terms(asm, S.U[0], 0.0, "M")
    vals = np.array(list(terms.values()))
    total = vals.sum(axis=0)
    # one scale for all components: an unloaded component's noise must not be
    # judged against its own (noise-sized) magnitude
    mag = max(float(np.abs(vals).max()), 1e-300)
    worst = float((np.abs(total) / mag).max())
    gap = 0.0
    gap_desc = []
    for name, g in grad_terms.items():
        dgap = float((np.abs(g - terms[name]) / mag).max())
        gap = max(gap, dgap)
        gap_desc.append(f"{name} {100 * dgap:.2g}%")
    desc = ", ".join(f"{k} {np.array2string(v, precision=4)}" for k, v in terms.items() if np.any(np.abs(v) > 0))
    d = f"{info['eq'].id}: residual {100 * worst:.3g}% of the largest term ({desc})"
    if gap_desc:
        d += "; gradient-recovered dirichlet flux differs by " + ", ".join(gap_desc)
    return worst, d, gap


def section_data(info: dict, unit: str):
    """(p, t, values (steps, nvertices, ncomp) in display unit) for study.section."""
    mesh = info["vm"].mesh
    S = info["sol"]
    allv = np.arange(mesh.nvertices)
    vals = np.array([fem.vertex_values(S.asm, U, allv) for U in S.U])
    if unit:
        vals = np.asarray(from_si(vals, unit), dtype=float)
    return mesh.p.copy(), mesh.t.copy(), vals.astype(np.float32)


def field_blob(info: dict, unit: str) -> tuple[bytes, list[float]]:
    """Contract section 9 blob: uint32 json_len, JSON padded to 4, float32
    positions, uint32 indices, float32 values [step][vertex][component]."""
    import json
    import struct

    mesh = info["vm"].mesh
    S = info["sol"]
    verts, tris, _ = fem.surface(mesh)
    pos = mesh.p[:, verts].T.astype("<f4")
    ncomp = info["comp"].ncomp
    vals = []
    for U in S.U:
        v = fem.vertex_values(S.asm, U, verts)
        vals.append(v)
    arr = np.array(vals)  # (steps, nv, ncomp)
    if unit:
        arr = np.asarray(from_si(arr, unit), dtype=float)
    if ncomp == 1:
        rng = [float(arr.min()), float(arr.max())]
    else:
        mag = np.linalg.norm(arr, axis=2)
        rng = [float(mag.min()), float(mag.max())]
    hdr = {"vertex_count": int(len(verts)), "triangle_count": int(len(tris)), "time_steps": int(len(S.U)),
           "components": int(ncomp)}
    js = json.dumps(hdr).encode()
    pad = (-(4 + len(js))) % 4
    js += b" " * pad
    out = struct.pack("<I", len(js)) + js + pos.tobytes() + tris.astype("<u4").tobytes() + arr.astype("<f4").tobytes()
    return out, rng
