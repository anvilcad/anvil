"""Mock anvil engine for testing the agent layer before the real engine serves.

Speaks the CONTRACT.md section 6/9 API over ws://127.0.0.1:7878 (or --port).
It is deliberately small but not fake where the agent loop needs a real "no":

- study.validate really parses every equation with sympy, resolves every symbol
  in the contract's order (quantities, study parameters, constants, material
  project parameters, then material properties of the equation's region part;
  CONTRACT.md section 10) and checks dimensions with pint.
- study.solve really solves the algebraic system with sympy and reports
  equation residuals, so a wrong study gets a wrong-but-honest answer.
- ode/pde, geometry and field blobs are not implemented: they fail with
  data.kind = "not_supported" and say it is the mock.

Run: uv run --extra dev python dev/mock_engine.py [--port 7878] [--data DIR]
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import sqlite3
import time
from pathlib import Path
from typing import Any

import pint
import sympy
from websockets.asyncio.server import ServerConnection, serve

ureg = pint.UnitRegistry()

FUNCS = {"exp", "log", "ln", "sqrt", "sin", "cos", "tan", "asin", "acos", "atan", "sinh",
         "cosh", "tanh", "Abs", "Min", "Max", "pi"}
FIELD_OPS = {"dt", "grad", "div", "laplacian", "dot", "sym_grad", "tr", "integral"}


class RpcError(Exception):
    def __init__(self, message: str, kind: str, data: dict[str, Any] | None = None,
                 code: int = -32000) -> None:
        super().__init__(message)
        self.kind = kind
        self.data = data or {}
        self.code = code


# ---------------------------------------------------------------- materials DB

SEED = [
    # Mock seed only. Values from common handbooks, recorded from memory and not
    # verified, which is why source says so. The real engine owns the real seed.
    ("brass-c360", "solid", "k", 115.0, "W/(m*K)", {"T": "293 K"}),
    ("brass-c360", "solid", "rho", 8500.0, "kg/m**3", {"T": "293 K"}),
    ("brass-c360", "solid", "cp", 380.0, "J/(kg*K)", {"T": "293 K"}),
    ("butane", "fluid", "lhv", 45.7, "MJ/kg", {}),
    ("butane", "fluid", "M", 58.12, "g/mol", {}),
    ("air", "fluid", "cp", 1005.0, "J/(kg*K)", {"T": "300 K"}),
]


def open_db(path: Path, seed: bool = True) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path)
    db.row_factory = sqlite3.Row
    db.execute("""create table if not exists properties(
        id integer primary key, material_id text not null, kind text, property text not null,
        value real not null, unit text not null, conditions text default '{}',
        source text not null, added_by text not null, added_at real)""")
    if seed and db.execute("select count(*) from properties").fetchone()[0] == 0:
        for mid, kind, prop, val, unit, cond in SEED:
            db.execute("insert into properties(material_id,kind,property,value,unit,conditions,"
                       "source,added_by,added_at) values(?,?,?,?,?,?,?,?,?)",
                       (mid, kind, prop, val, unit, json.dumps(cond),
                        "mock seed: handbook value from memory, unverified", "seed", time.time()))
        db.commit()
    return db


def row_dict(r: sqlite3.Row) -> dict[str, Any]:
    d = dict(r)
    d["conditions"] = json.loads(d.get("conditions") or "{}")
    return d


# ---------------------------------------------------------------- units

def to_quantity(v: Any) -> pint.Quantity:
    if isinstance(v, dict):
        return ureg.Quantity(float(v["value"]), v.get("unit", "1") or "1")
    if isinstance(v, (int, float)):
        return ureg.Quantity(float(v), "")
    if isinstance(v, str):
        q = ureg.parse_expression(v)
        return q if isinstance(q, pint.Quantity) else ureg.Quantity(float(q), "")
    raise ValueError(f"not a quantity: {v!r}")


def unit_q(unit: str) -> pint.Quantity:
    return ureg.Quantity(1.0, unit or "")


class DimError(Exception):
    pass


def dims_of(e: sympy.Expr, table: dict[str, pint.Quantity]) -> pint.Quantity:
    """Dimension of a sympy expression, carried as a magnitude-1 pint quantity in SI."""
    if isinstance(e, sympy.Symbol):
        return table[e.name]
    if e.is_Number or e in (sympy.pi, sympy.E):
        return ureg.Quantity(1.0, "")
    if isinstance(e, sympy.Add):
        parts = [dims_of(a, table) for a in e.args]
        first = parts[0]
        for a, p in zip(e.args, parts):
            if p.dimensionality != first.dimensionality:
                raise DimError(f"cannot add [{first.dimensionality}] and "
                               f"[{p.dimensionality}] (term {a})")
        return first
    if isinstance(e, sympy.Mul):
        out = ureg.Quantity(1.0, "")
        for a in e.args:
            out = out * dims_of(a, table)
        return out
    if isinstance(e, sympy.Pow):
        b = dims_of(e.base, table)
        if e.exp.is_Number:
            return b ** float(e.exp)
        ex = dims_of(e.exp, table)
        if not (b.dimensionless and ex.dimensionless):
            raise DimError(f"non-numeric exponent needs dimensionless base and exponent: {e}")
        return ureg.Quantity(1.0, "")
    if isinstance(e, sympy.Function):
        if type(e).__name__ in ("Min", "Max", "Abs"):
            parts = [dims_of(a, table) for a in e.args]
            return parts[0]
        for a in e.args:
            if not dims_of(a, table).dimensionless:
                raise DimError(f"argument of {type(e).__name__} must be dimensionless: {a}")
        return ureg.Quantity(1.0, "")
    raise DimError(f"unsupported expression node {type(e).__name__}: {e}")


# ---------------------------------------------------------------- engine

class Engine:
    def __init__(self, data_dir: Path, seed: bool = True) -> None:
        self.db = open_db(data_dir / "materials.db", seed)
        self.project: dict[str, Any] = {"contract_version": 0, "name": "untitled",
                                        "parameters": {}, "parts": [], "regions": {},
                                        "studies": []}
        self.path: Path | None = None
        self.studies: dict[str, dict[str, Any]] = {}
        self.results: dict[str, dict[str, Any]] = {}
        self.ui_state: dict[str, Any] = {"selection": [], "camera": None}
        self.clients: set[ServerConnection] = set()

    async def broadcast(self, method: str, params: dict[str, Any]) -> None:
        msg = json.dumps({"jsonrpc": "2.0", "method": method, "params": params})
        for ws in list(self.clients):
            try:
                await ws.send(msg)
            except Exception:  # noqa: BLE001 - a dead client must not break others
                self.clients.discard(ws)

    # -- project
    def _part(self, pid: str) -> dict[str, Any]:
        for p in self.project["parts"]:
            if p["id"] == pid:
                return p
        raise RpcError(f"no part {pid!r}", "validation")

    async def project_new(self, p: dict[str, Any]) -> Any:
        self.project = {"contract_version": 0, "name": p.get("name") or "untitled",
                        "parameters": {}, "parts": [], "regions": {}, "studies": []}
        self.path = None
        self.studies, self.results = {}, {}
        return self.project

    async def project_open(self, p: dict[str, Any]) -> Any:
        path = Path(p["path"]).expanduser()
        if not path.is_file():
            raise RpcError(f"no such project file: {path}", "validation")
        self.project = json.loads(path.read_text())
        self.path = path
        self.studies, self.results = {}, {}
        for rel in self.project.get("studies", []):
            sp = path.parent / rel
            if sp.is_file():
                s = json.loads(sp.read_text())
                self.studies[s["id"]] = s
        await self.broadcast("project.changed", {"parts": [x["id"] for x in self.project["parts"]],
                                                 "reason": "part"})
        return await self.project_get({})

    async def project_save(self, p: dict[str, Any]) -> Any:
        path = Path(p["path"]) if p.get("path") else self.path
        if path is None:
            raise RpcError("project has no path; pass one", "validation")
        path.write_text(json.dumps(self.project, indent=2))
        self.path = path
        return {"path": str(path)}

    async def project_get(self, p: dict[str, Any]) -> Any:
        # Reply shapes follow CONTRACT.md section 13.
        return {"document": {**self.project, "studies": list(self.studies)},
                "path": str(self.path) if self.path else None,
                "stale_studies": [], "revision": 0}

    async def param_set(self, p: dict[str, Any]) -> Any:
        self.project.setdefault("parameters", {})[p["name"]] = p["value"]
        self.results.clear()
        await self.broadcast("project.changed", {"parts": [x["id"] for x in self.project["parts"]],
                                                 "reason": "param"})
        return {"ok": True, "stale_studies": list(self.studies)}

    async def feature_add(self, p: dict[str, Any]) -> Any:
        part = self._part(p["part"])
        f = dict(p["feature"])
        f.setdefault("id", f"{f.get('op', 'f')[0]}{len(part['features']) + 1}")
        part["features"].append(f)
        await self.broadcast("project.changed", {"parts": [part["id"]], "reason": "feature"})
        return {"id": f["id"]}

    async def feature_update(self, p: dict[str, Any]) -> Any:
        part = self._part(p["part"])
        for f in part["features"]:
            if f.get("id") == p["id"]:
                f.update(p["patch"])
                return {"id": f["id"]}
        raise RpcError(f"no feature {p['id']!r}", "validation")

    async def feature_delete(self, p: dict[str, Any]) -> Any:
        part = self._part(p["part"])
        part["features"] = [f for f in part["features"] if f.get("id") != p["id"]]
        return {"id": p["id"]}

    async def part_add(self, p: dict[str, Any]) -> Any:
        pid = p.get("part", p.get("id"))  # "part" since engine M17; "id" is the old alias
        self.project["parts"].append({"id": pid, "material": p.get("material"),
                                      "features": []})
        return {"id": pid}

    async def part_delete(self, p: dict[str, Any]) -> Any:
        pid = p.get("part", p.get("id"))
        self.project["parts"] = [x for x in self.project["parts"] if x["id"] != pid]
        return {"id": pid}

    async def region_set(self, p: dict[str, Any]) -> Any:
        self.project.setdefault("regions", {})[p["name"]] = {"part": p["part"],
                                                             "select": p["select"]}
        return {"name": p["name"], "faces": []}  # the mock has no geometry

    async def region_list(self, p: dict[str, Any]) -> Any:
        return {"regions": [{"name": k, **v, "faces": []}
                            for k, v in self.project.get("regions", {}).items()]}

    async def geometry_tessellate(self, p: dict[str, Any]) -> Any:
        raise RpcError("mock engine has no geometry kernel", "not_supported")

    geometry_pick = geometry_measure = geometry_tessellate

    # -- materials
    async def materials_get(self, p: dict[str, Any]) -> Any:
        rows = self.db.execute("select * from properties where material_id=? order by property",
                               (p["id"],)).fetchall()
        if not rows:
            raise RpcError(f"no material {p['id']!r}", "validation")
        props: dict[str, Any] = {}
        for r in map(row_dict, rows):
            row = {"row_id": r["id"], **{k: r[k] for k in
                                         ("value", "unit", "conditions", "source", "added_by")}}
            if p.get("all_rows"):
                props.setdefault(r["property"], []).append(row)
            else:
                props.setdefault(r["property"], row)
        cls, cls_src = getattr(self, "classes", {}).get(p["id"], (None, None))
        return {"id": p["id"], "kind": rows[0]["kind"], "class": cls, "class_source": cls_src,
                "properties": props}

    async def materials_set_class(self, p: dict[str, Any]) -> Any:
        extra = set(p) - {"id", "class", "source"}
        if extra:
            raise RpcError(f"materials.set_class takes: id, class, source (got: {', '.join(sorted(extra))})",
                           "validation")
        classes = ("metal", "polymer", "elastomer", "composite", "ceramic", "semiconductor", "fluid")
        if p.get("class") not in classes:
            raise RpcError(f"class is one of {', '.join(classes)}, not {p.get('class')!r}", "validation")
        if not self.db.execute("select 1 from properties where material_id=?", (p["id"],)).fetchone():
            raise RpcError(f"no material {p['id']!r}: put its properties first", "validation")
        self.classes = {**getattr(self, "classes", {}), p["id"]: (p["class"], p.get("source"))}
        return {"id": p["id"], "class": p["class"]}

    async def materials_search(self, p: dict[str, Any]) -> Any:
        q = f"%{p.get('q', '')}%"
        rows = self.db.execute("select * from properties where material_id like ? or property "
                               "like ? or kind like ? order by material_id, property",
                               (q, q, q)).fetchall()
        mats: dict[str, dict[str, Any]] = {}
        for r in rows:
            m = mats.setdefault(r["material_id"], {"id": r["material_id"], "kind": r["kind"],
                                                   "name": r["material_id"], "properties": 0})
            m["properties"] += 1
        return {"results": list(mats.values())}

    async def materials_put(self, p: dict[str, Any]) -> Any:
        r = p["record"]
        missing = [k for k in ("material_id", "property", "value", "unit", "source") if not r.get(k)
                   and r.get(k) != 0]
        if missing:
            raise RpcError(f"record missing {missing}", "validation")
        try:
            unit_q(r["unit"])
        except Exception as exc:
            raise RpcError(f"unit {r['unit']!r} does not parse: {exc}", "validation") from exc
        cur = self.db.execute(
            "insert into properties(material_id,kind,property,value,unit,conditions,source,"
            "added_by,added_at) values(?,?,?,?,?,?,?,?,?)",
            (r["material_id"], r.get("kind", "solid"), r["property"], float(r["value"]), r["unit"],
             json.dumps(r.get("conditions") or {}), r["source"], r.get("added_by", "user"),
             time.time()))
        self.db.commit()
        return {"row_id": cur.lastrowid}

    # -- ui
    async def _ui(self, command: str, p: dict[str, Any]) -> Any:
        await self.broadcast("ui.command", {"command": command, "args": p})
        return {"ok": True}

    async def ui_camera(self, p: dict[str, Any]) -> Any:
        return await self._ui("camera", p)

    async def ui_highlight(self, p: dict[str, Any]) -> Any:
        return await self._ui("highlight", p)

    async def ui_select(self, p: dict[str, Any]) -> Any:
        return await self._ui("select", p)

    async def ui_show_result(self, p: dict[str, Any]) -> Any:
        return await self._ui("show_result", p)

    async def annotations_set(self, p: dict[str, Any]) -> Any:
        snap = p.get("snapshot")
        self.annotations = {"items": p.get("items") or [],
                            "snapshot": {"mime": "image/png", "data_b64": snap, "width": 0,
                                         "height": 0} if snap else None}
        return {"ok": True}

    async def annotations_list(self, p: dict[str, Any]) -> Any:
        return getattr(self, "annotations", {"items": [], "snapshot": None})

    async def annotations_clear(self, p: dict[str, Any]) -> Any:
        self.annotations = {"items": [], "snapshot": None}
        return {"ok": True}

    async def locks_list(self, p: dict[str, Any]) -> Any:
        return {"locks": self.project.get("locks") or []}

    async def locks_set(self, p: dict[str, Any]) -> Any:
        locks = [lk for lk in self.project.get("locks") or [] if lk["target"] != p["target"]]
        if p.get("locked"):
            locks.append({"target": p["target"], "by": "user"})
        self.project["locks"] = locks
        return {"locks": locks}

    async def requirements_list(self, p: dict[str, Any]) -> Any:
        return {"requirements": self.project.get("requirements") or []}

    async def ui_report(self, p: dict[str, Any]) -> Any:
        self.ui_state = p
        return {"ok": True}

    async def ui_state_(self, p: dict[str, Any]) -> Any:
        return self.ui_state

    # -- studies
    async def study_put(self, p: dict[str, Any]) -> Any:
        s = p["study"]
        if not isinstance(s, dict) or not s.get("id"):
            raise RpcError("study needs an id", "validation")
        self.studies[s["id"]] = s
        self.results.pop(s["id"], None)
        await self.broadcast("project.changed", {"parts": [], "reason": "study"})
        return {"id": s["id"]}

    async def study_delete(self, p: dict[str, Any]) -> Any:
        self._study(p["id"])
        del self.studies[p["id"]]
        self.results.pop(p["id"], None)
        await self.broadcast("project.changed", {"parts": [], "reason": "study"})
        return {"id": p["id"], "deleted": True}

    async def study_list(self, p: dict[str, Any]) -> Any:
        return {"studies": [{"id": k, "question": v.get("question", ""), "stale": False,
                             "has_result": k in self.results,
                             "status": self.results.get(k, {}).get("status")}
                            for k, v in self.studies.items()]}

    def _study(self, sid: str) -> dict[str, Any]:
        if sid not in self.studies:
            raise RpcError(f"no study {sid!r}; study.put it first", "validation")
        return self.studies[sid]

    async def study_get(self, p: dict[str, Any]) -> Any:
        return {"study": self._study(p["id"])}

    def _material_props(self, region: str | None) -> dict[str, pint.Quantity]:
        if not region:
            return {}
        part_id = region
        regs = self.project.get("regions", {})
        if region in regs:
            part_id = regs[region]["part"]
        part = next((x for x in self.project["parts"] if x["id"] == part_id), None)
        if part is None or not part.get("material"):
            return {}
        out: dict[str, pint.Quantity] = {}
        for r in self.db.execute("select * from properties where material_id=? order by id",
                                 (part["material"],)):
            out[r["property"]] = ureg.Quantity(r["value"], r["unit"])  # last row wins
        return out

    def _analyze(self, s: dict[str, Any]) -> dict[str, Any]:
        errors: list[dict[str, Any]] = []
        warnings: list[dict[str, Any]] = []
        known: dict[str, pint.Quantity] = {}
        units: dict[str, pint.Quantity] = {}
        unknowns: list[str] = []

        for q in s.get("quantities", []):
            try:
                units[q["name"]] = unit_q(q.get("unit", "1")).to_base_units()
            except Exception as exc:  # noqa: BLE001
                errors.append({"where": f"quantity {q.get('name')}", "message": f"bad unit: {exc}"})
                continue
            if q.get("kind", "scalar") != "scalar":
                errors.append({"where": f"quantity {q['name']}", "kind": "not_supported",
                               "message": "mock engine: field quantities are not supported"})
            unknowns.append(q["name"])
        for name, v in (s.get("parameters") or {}).items():
            try:
                known.setdefault(name, to_quantity(v))
            except Exception as exc:  # noqa: BLE001
                errors.append({"where": f"parameter {name}", "message": f"does not parse: {exc}"})
        for c in s.get("constants", []):
            name = c.get("name")
            src = str(c.get("source") or "")
            if not src:
                warnings.append({"where": f"constant {name}",
                                 "message": "no source; every physical constant needs one"})
            try:
                if "value" in c:
                    known.setdefault(name, to_quantity(c["value"]))
                elif src.startswith("materials:"):
                    mid, _, prop = src[len("materials:"):].partition("#")
                    r = self.db.execute("select * from properties where material_id=? and "
                                        "property=? order by id desc", (mid, prop)).fetchone()
                    if r is None:
                        raise ValueError(f"{src} not in the materials DB")
                    known.setdefault(name, ureg.Quantity(r["value"], r["unit"]))
                else:
                    raise ValueError("constant needs a value or a materials: source")
            except Exception as exc:  # noqa: BLE001
                errors.append({"where": f"constant {name}", "message": str(exc)})
            if src.startswith("materials:") and "value" in c:
                mid, _, prop = src[len("materials:"):].partition("#")
                r = self.db.execute("select * from properties where material_id=? and property=?",
                                    (mid, prop)).fetchone()
                if r is None:
                    warnings.append({"where": f"constant {name}",
                                     "message": f"cites {src}, which is not in the materials DB"})
        project_params: dict[str, pint.Quantity] = {}
        for name, v in (self.project.get("parameters") or {}).items():
            try:
                project_params[name] = to_quantity(v)
            except Exception:  # noqa: BLE001 - expressions between params: not in the mock
                pass

        eqs: list[tuple[dict[str, Any], sympy.Expr]] = []
        for e in s.get("equations", []):
            eid = e.get("id", "?")
            kind = e.get("kind", "algebraic")
            if kind != "algebraic":
                errors.append({"where": f"equation {eid}", "kind": "not_supported",
                               "message": f"mock engine: {kind} equations are not supported; "
                                          "only algebraic"})
                continue
            text = e.get("expr", "")
            parts = re.split(r"(?<![=<>!])=(?!=)", text)
            if len(parts) != 2:
                errors.append({"where": f"equation {eid}", "message": "needs exactly one '='"})
                continue
            names = set(re.findall(r"[A-Za-z_]\w*", text))
            used_ops = names & FIELD_OPS
            if used_ops:
                errors.append({"where": f"equation {eid}", "kind": "not_supported",
                               "message": f"field operators {sorted(used_ops)} in an algebraic "
                                          "equation"})
                continue
            local = {n: sympy.Symbol(n) for n in names - FUNCS}
            local.update({"ln": sympy.log, "pi": sympy.pi})
            try:
                lhs = sympy.parse_expr(parts[0], local_dict=local)
                rhs = sympy.parse_expr(parts[1], local_dict=local)
            except Exception as exc:  # noqa: BLE001
                errors.append({"where": f"equation {eid}", "message": f"does not parse: {exc}"})
                continue
            mats = self._material_props(e.get("region"))
            table: dict[str, pint.Quantity] = {}
            unresolved = []
            for sym in (lhs - rhs).free_symbols:
                n = sym.name
                if n in units:
                    table[n] = units[n]
                elif n in known:
                    table[n] = unit_q(str(known[n].units)).to_base_units()
                elif n in project_params:
                    known[n] = project_params[n]
                    table[n] = unit_q(str(project_params[n].units)).to_base_units()
                elif n in mats:
                    known[n] = mats[n]
                    table[n] = unit_q(str(mats[n].units)).to_base_units()
                    warnings.append({"where": f"equation {eid}",
                                     "message": f"{n} taken from the material of region "
                                                f"{e.get('region')}"})
                else:
                    unresolved.append(n)
            if unresolved:
                errors.append({"where": f"equation {eid}",
                               "message": f"symbols resolve nowhere: {sorted(unresolved)}",
                               "hint": "declare them as quantities, parameters or constants, or "
                                       "give the equation a region whose part has that material "
                                       "property"})
                continue
            try:
                dl, dr = dims_of(lhs, table), dims_of(rhs, table)
                if dl.dimensionality != dr.dimensionality:
                    raise DimError(f"left side is [{dl.dimensionality}], right side is "
                                   f"[{dr.dimensionality}]")
            except DimError as exc:
                errors.append({"where": f"equation {eid}", "kind": "units",
                               "message": f"dimension mismatch: {exc}"})
                continue
            eqs.append((e, lhs - rhs))

        if not errors and len(eqs) != len(unknowns):
            errors.append({"where": "study", "message": f"{len(eqs)} equations for "
                           f"{len(unknowns)} unknown quantities {unknowns}; the mock needs a "
                           "square algebraic system"})
        out_names = {o.get("quantity") for o in s.get("outputs", [])}
        for n in out_names - set(units):
            errors.append({"where": "outputs", "message": f"output {n!r} is not a quantity"})
        return {"errors": errors, "warnings": warnings, "eqs": eqs, "known": known,
                "units": units, "unknowns": unknowns}

    async def study_validate(self, p: dict[str, Any]) -> Any:
        a = self._analyze(self._study(p["id"]))
        return {"id": p["id"], "valid": not a["errors"], "errors": a["errors"],
                "warnings": a["warnings"]}

    async def study_solve(self, p: dict[str, Any], ws: ServerConnection | None = None) -> Any:
        s = self._study(p["id"])
        if p.get("overrides"):
            # What-if (contract section 29): solve with project params overridden on a
            # copy; the result lives under a scratch id; nothing is committed.
            saved = self.project
            self.project = {**saved, "parameters": {**(saved.get("parameters") or {}),
                                                    **p["overrides"]}}
            try:
                a = self._analyze(s)
            finally:
                self.project = saved
            if a["errors"]:
                raise RpcError(f"study {p['id']} does not validate", "validation",
                               {"errors": a["errors"]})
            self._whatif = getattr(self, "_whatif", 0) + 1
            rid = f"{s['id']}~whatif-{self._whatif}"
            asyncio.get_running_loop().create_task(self._solve({**s, "id": rid}, a))
            return {"result_id": rid, "what_if": True, "overrides": p["overrides"]}
        a = self._analyze(s)
        if a["errors"]:
            raise RpcError(f"study {p['id']} does not validate", "validation",
                           {"errors": a["errors"]})
        asyncio.get_running_loop().create_task(self._solve(s, a))
        return {"id": s["id"], "started": True}

    async def _solve(self, s: dict[str, Any], a: dict[str, Any]) -> None:
        sid = s["id"]
        await self.broadcast("study.progress", {"id": sid, "fraction": 0.1,
                                                "message": "substituting knowns (SI)"})
        subs = {sympy.Symbol(n): q.to_base_units().magnitude for n, q in a["known"].items()}
        syms = [sympy.Symbol(n) for n in a["unknowns"]]
        exprs = [ex.subs(subs) for _, ex in a["eqs"]]
        await self.broadcast("study.progress", {"id": sid, "fraction": 0.4,
                                                "message": f"solving {len(exprs)} equations"})
        result: dict[str, Any] = {"study": sid, "scalars": {}, "fields": {}, "checks": []}
        try:
            sols = await asyncio.to_thread(sympy.solve, exprs, syms, dict=True)
            real = [sl for sl in sols if all(complex(v).imag == 0 for v in sl.values())
                    and len(sl) == len(syms)]
            if not real:
                sl = sympy.nsolve(exprs, syms, [1.0] * len(syms), dict=True)[0]
                real = [sl]
            pos = [sl for sl in real if all(float(complex(v).real) > 0 for v in sl.values())]
            chosen = (pos or real)[0]
            note = None
            if len(real) > 1:
                note = f"{len(real)} real solutions; reported the first " + \
                       ("all-positive one" if pos else "one")
            disp = {o["quantity"]: o.get("display_unit") for o in s.get("outputs", [])}
            qunits = {q["name"]: q.get("unit", "1") for q in s.get("quantities", [])}
            for sym in syms:
                si = float(complex(chosen[sym]).real)
                q = ureg.Quantity(si, a["units"][sym.name].units)
                unit = disp.get(sym.name) or qunits[sym.name]
                v = q.to(unit)
                result["scalars"][sym.name] = {"value": float(v.magnitude), "unit": unit}
            worst = 0.0
            for (e, ex), raw in zip(a["eqs"], exprs):
                r = float(abs(complex(raw.subs(chosen))))
                scale = max(abs(float(t.subs(chosen))) for t in sympy.Add.make_args(raw)) or 1.0
                worst = max(worst, r / scale)
            checks = [{"name": "equation_residual", "status": "pass" if worst < 1e-9 else "fail",
                       "detail": f"max relative residual {worst:.2e}"}]
            if note:
                checks.append({"name": "uniqueness", "status": "warn", "detail": note})
            for c in s.get("checks", []):
                if c == "units":
                    checks.append({"name": "units", "status": "pass",
                                   "detail": "all equations dimensionally consistent"})
                else:
                    checks.append({"name": c, "status": "not_run",
                                   "detail": "mock engine does not implement this check"})
            result["checks"] = checks
            result["status"] = "failed_checks" if any(c["status"] == "fail" for c in checks) \
                else "ok"
        except Exception as exc:  # noqa: BLE001
            result["status"] = "error"
            result["error"] = f"solver failed: {exc}"
        self.results[sid] = result
        await self.broadcast("study.progress", {"id": sid, "fraction": 1.0, "message": "done"})
        await self.broadcast("study.done", {"id": sid, "status": result["status"]})

    async def study_result(self, p: dict[str, Any]) -> Any:
        if "~whatif-" in p["id"] and p["id"] in self.results:
            return {**self.results[p["id"]], "what_if": True}
        self._study(p["id"])
        if p["id"] not in self.results:
            raise RpcError(f"study {p['id']} has no result; solve it (results are dropped when "
                           "the study or a parameter changes)", "validation")
        return self.results[p["id"]]

    async def study_field(self, p: dict[str, Any]) -> Any:
        raise RpcError("mock engine produces no fields", "not_supported")


async def handler(engine: Engine, ws: ServerConnection) -> None:
    engine.clients.add(ws)
    try:
        async for raw in ws:
            try:
                msg = json.loads(raw)
            except json.JSONDecodeError:
                await ws.send(json.dumps({"jsonrpc": "2.0", "id": None,
                                          "error": {"code": -32700, "message": "parse error"}}))
                continue
            mid = msg.get("id")
            method = msg.get("method", "")
            fn_name = method.replace(".", "_")
            if fn_name == "ui_state":
                fn_name = "ui_state_"
            fn = getattr(engine, fn_name, None) if "." in method else None
            try:
                if fn is None:
                    raise RpcError(f"method not found: {method}", "internal", code=-32601)
                result = await fn(msg.get("params") or {})
                reply: dict[str, Any] = {"jsonrpc": "2.0", "id": mid, "result": result}
            except RpcError as exc:
                reply = {"jsonrpc": "2.0", "id": mid, "error": {
                    "code": exc.code, "message": str(exc), "data": {"kind": exc.kind, **exc.data}}}
            except KeyError as exc:
                reply = {"jsonrpc": "2.0", "id": mid, "error": {
                    "code": -32602, "message": f"missing param {exc}",
                    "data": {"kind": "validation"}}}
            except Exception as exc:  # noqa: BLE001
                reply = {"jsonrpc": "2.0", "id": mid, "error": {
                    "code": -32603, "message": repr(exc), "data": {"kind": "internal"}}}
            if mid is not None:
                await ws.send(json.dumps(reply))
    finally:
        engine.clients.discard(ws)


async def amain(port: int, data: Path, seed: bool = True) -> None:
    engine = Engine(data, seed)
    async with serve(lambda ws: handler(engine, ws), "127.0.0.1", port, max_size=None):
        print(f"mock engine on ws://127.0.0.1:{port} (data {data})", flush=True)
        await asyncio.Future()


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=7878)
    ap.add_argument("--data", default=os.environ.get("ANVIL_DATA",
                                                     str(Path(__file__).parent / "data")))
    ap.add_argument("--no-seed", action="store_true", help="start with an empty materials DB")
    a = ap.parse_args()
    asyncio.run(amain(a.port, Path(a.data), not a.no_seed))
