"""Study pipeline: resolve symbols, check units and scope, plan, solve, check.

validate() never solves. solve() runs validate() first and refuses an invalid
study. Results whose checks fail are returned flagged (status failed_checks).
"""

from __future__ import annotations

import math
import pathlib
import re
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

# Bumped whenever what a check reports changes meaning: results stamped with an older value were checked
# by rules since corrected (2: not_run instead of silent skips and of a vacuous balance PASS, 2026-11-24).
CHECKS_VERSION = 2


def engine_rev() -> str:
    """The engine's git revision (short), or the package version when not run from a checkout."""
    global _ENGINE_REV
    if _ENGINE_REV is None:
        import subprocess
        from pathlib import Path

        # the last commit that touched the engine (the repo also carries the app and the agent layer, whose
        # commits must not change the stamp), "+dirty" when the engine has uncommitted changes
        eng = str(Path(__file__).resolve().parents[2])
        try:
            _ENGINE_REV = subprocess.run(["git", "-C", eng, "log", "-1", "--format=%h", "--", "src"],
                                         capture_output=True, text=True, timeout=5).stdout.strip()
            if _ENGINE_REV:
                dirty = subprocess.run(["git", "-C", eng, "status", "--porcelain", "--untracked-files=no", "--", "src"],
                                       capture_output=True, text=True, timeout=5).stdout.strip()
                if dirty:
                    _ENGINE_REV += "+dirty"
        except Exception:
            _ENGINE_REV = ""
        if not _ENGINE_REV:
            try:
                from importlib.metadata import version

                _ENGINE_REV = "v" + version("anvil-engine")
            except Exception:
                _ENGINE_REV = "unknown"
    return _ENGINE_REV


_ENGINE_REV = None


def lang_rev() -> str:
    """The anvil-lang commit actually imported: the installed package's vcs commit, or path:<dir> when
    anvil_lang comes from elsewhere (an eval snapshot on PYTHONPATH), so a mixed-version run shows."""
    import json as _json
    from importlib import metadata
    from pathlib import Path

    import anvil_lang

    here = Path(anvil_lang.__file__).resolve().parent
    try:
        dist = metadata.distribution("anvil-lang")
        files = [Path(dist.locate_file(f)).resolve() for f in (dist.files or []) if f.name == "__init__.py"]
        if any(f.parent == here for f in files):
            info = _json.loads(dist.read_text("direct_url.json") or "{}")
            commit = (info.get("vcs_info") or {}).get("commit_id")
            if commit:
                return commit
            return "v" + dist.version
    except metadata.PackageNotFoundError:
        pass
    return f"path:{here.parent}"

BALANCE_CHECKS = {"energy_balance", "mass_balance", "force_balance", "balance", "conservation"}
KNOWN_CHECKS = {"units", "mesh_convergence", "time_convergence"} | BALANCE_CHECKS
CONV_FAIL, CONV_WARN = 0.05, 0.01
BAL_FAIL, BAL_WARN = 0.02, 0.005
GAP_WARN = 0.05


# ------------------------------------------------------------------ values

# Moved to anvil_lang.symbols (contract section 52, step 2b); the old names stay for the call sites.
from anvil_lang.symbols import Issues, si_value as _si_value, unit_for as _unit_for, vector_value as _vector_value  # noqa: E402,F401
from anvil_lang import symbols as _LS  # noqa: E402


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
    parts: list = field(default_factory=list)
    symtabs: dict = field(default_factory=dict)  # part -> symbol table (materials differ per part)


def probe(info: dict, points: np.ndarray, step: int = -1) -> np.ndarray:
    """Field values at points (3, n) for a solved pde block."""
    S = info["sol"]
    return S.asm.basis.probes(np.asarray(points, dtype=float)) @ S.U[step]


# The topology time estimate is LOW until recalibrated (manager-18, 2026-11-27): measured 5.2x (sole v4: 11.6 s per
# iteration estimated, 60.6 measured) and 6.2x (trial2's cuff: 6.4 estimated, 39.7 measured) on the two recent
# parts. Said wherever the estimate is shown, and the long-run warning counts it, so it is never optimistic in silence
TOPO_ETA_LOW = 5.0
TOPO_ETA_NOTE = "rough: measured 5-6x LOW on 2 recent parts (expect up to ~6x this) until recalibrated"


def _region_warnings(partial: dict, bcs: list, eq_id: str, support_min: float = 0.5) -> tuple:
    """(warning or None, support_note or None) for the load/support regions a verified topology part covers only
    partly ({region: area ratio < 0.99}). Loads and supports differ (r86; manager-18, with trial2's rock pad at
    0.64): a per-area load on a partly removed face totals less force, so it disqualifies the probe; a support
    that lost area still carries the full reaction and the verification models the smaller pad, so it counts,
    unless it has mostly vanished (below support_min the verification is near-singular there and says little
    about the fixture). A region with both a load and a support counts as a load."""
    mine = [b_ for b_ in bcs if b_.get("equation") == eq_id]
    loads = {b_.get("on") for b_ in mine if b_.get("type") != "dirichlet"}
    supports = {b_.get("on") for b_ in mine if b_.get("type") == "dirichlet"} - loads
    warn = []
    lp = {k: v for k, v in partial.items() if k not in supports}
    if lp:
        warn.append("load regions only partly covered by the design (area ratio "
                    + ", ".join(f"{k} {v:.2f}" for k, v in lp.items())
                    + "): per-area loads total less on the part than in the optimiser; put these regions in keep")
    gone = {k: v for k, v in partial.items() if k in supports and v < support_min}
    if gone:
        warn.append("; ".join(f"support region {k} mostly removed (area ratio {v:.2f})" for k, v in gone.items())
                    + ": the verification is near-singular there; put it in keep")
    sp = {k: v for k, v in partial.items() if k in supports and v >= support_min}
    note = ("support regions partly removed (area ratio " + ", ".join(f"{k} {v:.2f}" for k, v in sp.items())
            + "): the full reaction is carried on the remaining area, which the verification models; counted") \
        if sp else None
    return ("; ".join(warn) if warn else None), note


def _is_plastic(e) -> bool:
    """Costed as plasticity (tangent re-assembly, quadrature history): only a plasticity block. A topology block
    lives in the same slot (e.plast) and is elastic per solve; costing it as plastic (115 against 60 kB per
    element) made the post-mesh gate refuse trial2's 4 mm half-sole at 3.97 GiB (2026-11-26), after r86 had
    fixed the same mistake in validate's estimate only."""
    pl = getattr(e, "plast", None)
    return bool(pl) and (pl or {}).get("key") != "topology"


def _verification_why(rep: dict, v: dict) -> str:
    """The causes of a failed or unrun topology verification in one line: whether the optimiser settled, where and
    how much of the part is over the limits, the load/support faces the design only partly covers, and the joins
    that touch at an edge or a vertex."""
    out = []
    if v.get("solve_suspect"):
        out.append(v["solve_suspect"])
    gs = rep.get("grey") or {}
    unsettled = (not gs["design_settled"]) if "design_settled" in gs else (rep.get("grey_fraction") or 0) > 0.05
    if not rep.get("converged") or unsettled:
        cv = rep.get("convergence") or {}
        bits = [f"grey {rep.get('grey_fraction', 0):.2f}"]
        if "interior" in gs:
            bits[0] += f", interior {gs['interior']:.3f}, {gs.get('flip_fraction', 0):.1%} crossing per iteration"
        if cv.get("budget_ended_schedule"):
            bits.append("the iteration budget ended the sharpening early")
        elif not rep.get("converged") and cv.get("last_relative_changes"):
            bits.append(f"compliance still moving {max(cv['last_relative_changes']):.1%} per iteration")
        out.append("the optimiser's design did not settle (" + ", ".join(bits) + ")")
    if v.get("over_stress_limit_volume_fraction") is not None and (v.get("limits") or {}).get("stress") == "fail":
        at = ", ".join(f"{c * 1e3:.0f}" for c in v.get("max_von_mises_at_m") or [])
        p99 = f"p99 {v['p99_von_mises_Pa'] / 1e6:.3g} MPa, " if v.get("p99_von_mises_Pa") is not None else ""
        worst = (f"worst {v.get('max_von_mises_Pa', 0) / 1e6:.3g} MPa at ({at}) mm"
                 + (" at a pinched join (singular)" if v.get("peak_at_pinched_join") else ""))
        out.append(f"{v['over_stress_limit_volume_fraction']:.0%} of the part is over the stress limit, {p99}{worst}")
    if (v.get("limits") or {}).get("displacement") == "fail":
        de = v.get("deformation") if str(v.get("displacement_judged_on", "")).startswith("deformation") else None
        if de:
            at = ", ".join(f"{c * 1e3:.0f}" for c in de.get("at_m") or [])
            out.append(f"the part deforms {de['max_m'] * 1e3:.3g} mm (rigid motion removed) at ({at}) mm")
        else:
            at = ", ".join(f"{c * 1e3:.0f}" for c in v.get("max_displacement_at_m") or [])
            out.append(f"displacement {v.get('max_displacement_m', 0) * 1e3:.3g} mm at ({at}) mm")
    for f_ in v.get("foundation") or []:
        out.extend(f"{f_.get('on')}: {w_}" for w_ in f_.get("warnings") or [])
    part = {rn: m.get("area_ratio") for rn, m in (v.get("regions_mapped") or {}).items()
            if m.get("area_ratio") is not None and m["area_ratio"] < 0.99}
    if part:
        out.append("the design covers only " + ", ".join(f"{r_:.0%} of {rn}" for rn, r_ in part.items())
                   + " (put load and support faces in keep)")
    pj = (rep.get("islands") or {}).get("pinched_joins")
    if pj:
        out.append(f"{pj} join(s) touch only at an edge or a vertex")
    if v.get("error"):
        out.append(v["error"])
    return "; ".join(out)


def _verify_failure(err) -> str:
    """One exact reason for a verification that could not run (manager-18, 2026-11-26: a budget refusal was
    reported as "extracted surface not meshable", which sent users after meshing bugs). One of:
    "mesh failed: ...", "solve refused: <budget line>", "solve did not converge: <residual>", "error: ..."."""
    msg = str(err)
    low = msg.lower()
    kind = getattr(err, "kind", None)
    if kind == "budget" or ("direct solve needs" in low and "left" in low) or "memory budget" in low or \
            "out of memory" in low:
        return "solve refused: " + msg  # an iterative stall then a refused direct solve: both facts, in order
    if "did not converge" in low:
        return "solve did not converge: " + msg
    if "no tetrahedra" in low or "invalid boundary mesh" in low or ("mesh" in low and "fail" in low) or \
            low.startswith("meshing "):
        return "mesh failed: " + msg
    return f"error: {type(err).__name__}: {msg}"


def _is_topology(e) -> bool:
    pl = getattr(e, "plast", None)
    return bool(pl) and (pl or {}).get("key") == "topology"


def _on_region_faces(f, ofaces, tol: float = 1e-6) -> bool:
    """Does a face of the extracted (faceted) part lie on the original region's faces? Its vertices must lie on them
    within tol: they are pinned mesh nodes, which gmsh puts on the B-rep. Its centre is allowed the chord sag of a flat
    triangle on a curved face, 0.1 x its longest edge (for an edge up to half the radius the sag is at most ~L/16;
    a triangle lying across a neighbouring face at more than ~20 deg stays out). trial2's cuff (2026-11-26): on the
    cone o_cuffdom.inner every triangle's centre sat off the surface by its sag, far over 1e-6 m, so the support read
    "no material on the design" while 44 % of the band's vertices lay within 0.01 mm of the cone."""
    from build123d import Vector as _V

    vs = [_V(x.X, x.Y, x.Z) for x in f.vertices()]
    if not vs:
        return False

    def d(pp):
        return min(of.distance_to(pp) for of in ofaces)

    if any(d(v) >= tol for v in vs[:6]):
        return False
    edge = max(((a - b).length for i, a in enumerate(vs) for b in vs[i + 1:]), default=0.0)
    return d(f.center()) < max(tol, 0.1 * edge)


def _probe_verdict(ver: dict) -> tuple[str, str]:
    """A mass-search probe as the search counts it: (pass | fail, why). A probe whose limits pass but whose
    verification warned (a load or support face partly removed) is not counted (contract 39.1)."""
    # a verification that could not run says nothing about the design: unknown, not fail (manager-18 / trial2 v2:
    # a meshing failure at 0.500 made the search climb to 0.725, which then verified at 31.7 of 110 MPa)
    if ver.get("error"):
        return "unknown", f"verification failed: {ver['error']}"
    if not ver:
        return "unknown", "verification did not run (no verified block)"
    lim = ver.get("limits") or {}
    if lim.get("overall") != "pass":
        bad = [k for k, v_ in lim.items() if k != "overall" and v_ == "fail"]
        return "fail", (f"limits fail ({', '.join(bad)})" if bad else f"limits {lim.get('overall', 'not_run')}")
    if ver.get("warning"):
        return "fail", f"limits pass, but not counted: {ver['warning']}"
    if ver.get("support_note"):
        return "pass", f"limits pass ({ver['support_note']})"
    return "pass", "limits pass"


class _Heartbeat:
    """Progress that never goes silent (manager-18 / anvil-ba, 2026-11-26: clients now give up after 10 minutes
    without a progress notification, and a direct factorisation, a topology verification or a mesh can block
    for minutes). Every emit passes straight through; while the last one is older than EVERY seconds, a daemon
    thread repeats it with the time elapsed in that phase ("..., 3:40 elapsed"), same fraction. One lock
    serialises the sends: a solve child's pipe (multiprocessing Connection) is not safe from two threads."""

    EVERY = 45.0

    def __init__(self, fn):
        import threading
        import time as _t

        self.fn, self._t = fn, _t
        self.lock = threading.Lock()
        self.last = None          # (fraction, message, time of the real emit)
        self.sent = 0.0           # time of the last send, real or beat
        self.done = threading.Event()
        self.thread = threading.Thread(target=self._run, name="progress-heartbeat", daemon=True)
        self.thread.start()

    def emit(self, f, m):
        with self.lock:
            now = self._t.time()
            self.last, self.sent = (f, m, now), now
            self.fn(f, m)

    def _run(self):
        while not self.done.wait(min(5.0, self.EVERY / 3)):
            with self.lock:
                if self.last is None:
                    continue
                now = self._t.time()
                if now - self.sent < self.EVERY:
                    continue
                f, m, t0 = self.last
                el = int(now - t0)  # since the phase's real message, not since the last beat
                try:
                    self.fn(f, f"{m}, {el // 60}:{el % 60:02d} elapsed")
                except Exception:
                    return  # the receiver is gone (a closed pipe): the solve itself will report
                self.sent = now

    def stop(self):
        self.done.set()


class StudyRun:
    def _plain(self, txt) -> bool:
        """A plain quantity ("300 K") unless a token names a study symbol used as a name: a parameter
        called Ts is a parameter, not teraseconds (a BC value "Ts" read as a time). A name right after a
        number ("300 K") stays a unit, so a parameter named K does not break "300 K"."""
        if isinstance(txt, str):
            for m_ in re.finditer(r"[A-Za-z_][A-Za-z_0-9]*", txt):
                if m_.group(0) in self.base and not re.search(r"[0-9.)]\s*$", txt[:m_.start()]):
                    return False
        return _is_plain_quantity(txt)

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

    def _at_in_time(self):
        """An equation's "at" time outside the simulated time validated and then failed the solve
        (found shortening the shipped examples for the oracle, 2026-11-26); the same check, at validate."""
        try:
            grid = _time_grid(self.study.get("time"))
        except Exception:
            return  # the time block's own errors are reported where it is parsed
        if grid is None:
            return
        for e in self.eqs:
            at = e.doc.get("at") if isinstance(getattr(e, "doc", None), dict) else None
            if at is None or at == "all":
                continue
            for a in (at if isinstance(at, list) else [at]):
                try:
                    t = si(a, expect="s")
                except Exception:
                    continue
                if t < -1e-12 or t > grid[-1] + 1e-12:
                    self.issues.err(f"equations.{e.id}", f"{e.id}: 'at' {t:g} s is outside the simulated time "
                                                         f"0..{grid[-1]:g} s")

    def _skipped_fillet_warnings(self, names, regions):
        """A part this study uses was built with fillets skipped (skip_failing): say so at study level, so a part
        reported with "R3 fillets" is never silently missing some (manager-18)."""
        parts = {regions[n]["part"] for n in names if isinstance(regions.get(n), dict) and regions[n].get("part")}
        for n in names:
            try:
                if self.project.is_part(n):
                    parts.add(n)
            except NameError:
                raise
            except Exception:
                pass
        for pt in sorted(parts):
            try:
                w_ = self.project.built(pt).warnings
            except NameError:
                raise
            except Exception:
                continue
            for fid, w in sorted((w_ or {}).items()):
                self.issues.warn(f"parts.{pt}.{fid}", f"part {pt!r}: {w.get('message', fid)}")

    def _positional_ref_warnings(self):
        """face:N / edge:N in a region this study uses, on a part with a drafted feature: positional refs are valid for
        the current build only, and a drafted extrude reorders faces (r94: its sides are rebuilt as planes). Names the
        part and the ref, and the named ref the face carries now."""
        doc = getattr(self.project, "doc", None) or {}
        drafted = {p_["id"] for p_ in doc.get("parts", []) if any(f.get("draft") for f in p_.get("features", []))}
        names = set()
        for b_ in self.study.get("boundary_conditions", []) or []:
            if b_.get("on"):
                names.add(b_["on"])
        for e_ in self.study.get("equations", []) or []:
            for k in ("region",):
                if isinstance(e_.get(k), str):
                    names.add(e_[k])
            tb = e_.get("topology") or {}
            for k in ("keep", "void"):
                for n_ in tb.get(k) or []:
                    names.add(n_)
        regions = doc.get("regions") or {}
        self._skipped_fillet_warnings(names, regions)
        for rn in sorted(names):
            r_ = regions.get(rn)
            if not isinstance(r_, dict) or r_.get("part") not in drafted:
                continue
            sel = str(r_.get("select", ""))
            pos = re.findall(r"(?:face|edge):(\d+)", sel)
            if not pos:
                continue
            hint = ""
            try:
                b = self.project.built(r_["part"])
                named = [b.refs[int(i)] for i in re.findall(r"face:(\d+)", sel) if int(i) < len(b.refs)]
                if named:
                    hint = f"; today that is {', '.join(dict.fromkeys(named))}"
            except NameError:
                raise
            except Exception:
                pass
            self.issues.warn(f"regions.{rn}", f"region {rn!r} selects {sel!r} on part {r_['part']!r}, which has a drafted "
                                              f"feature: positional refs are valid for the current build only (a drafted "
                                              f"extrude or a boolean can reorder faces); use the named ref{hint}")

    # ================================================================ validate
    def validate(self) -> dict:
        self.issues, self.base, self.eqs, self.bcs, self.order, self.quantities = Issues(), {}, [], [], [], {}
        kind = self.study.get("kind")
        if kind is not None and kind not in STUDY_KINDS:
            # exo-trial F2: an unknown kind validated and solved "ok" with nothing computed
            self.issues.err("study.kind", f"unknown study kind {kind!r}; kinds: "
                                          f"{', '.join(k for k in STUDY_KINDS if k)} (or leave kind out)")
            return {"id": self.sid, "valid": False, "errors": self.issues.errors, "warnings": []}
        if self.study.get("kind") == "motion":  # section 51.4: stored by the engine, run by anvil-motion
            self.issues.err("study", "a motion study is validated and run by the motion service "
                                     "(motion.study_validate / run.start at ws://127.0.0.1:7881)",
                            kind="not_supported")
            return {"id": self.sid, "valid": False, "errors": self.issues.errors, "warnings": []}
        self.ifaces = []
        self._mixture_docs, self.mixtures, self.implicit_units, self.reactor_outputs = {}, {}, {}, {}
        I = self.issues
        if kind == "lumped":
            fieldy = [e.get("id") for e in self.study.get("equations", []) or []
                      if isinstance(e, dict) and e.get("kind") in ("pde", "eigen")]
            if fieldy:
                I.err("study.kind", f"a lumped study has no field equations, but {', '.join(map(str, fieldy))} "
                                    "are pde/eigen; drop kind or the field equations")
        for k, r in enumerate(self.study.get("requirements") or []):
            if not (isinstance(r, dict) and r.get("id") and r.get("expr")):
                I.err(f"requirements[{k}]", "a study requirement is {id, expr} (e.g. {\"id\": \"peak\", "
                                            "\"expr\": \"max(T) < 350 K\"}); it is checked as req:<id>")
        self._definitions()
        try:
            self._symbols()
            self._equations()
            self._boundaries()
            self._interfaces()
            self._plan()
            self._at_in_time()
            self._scope()
        except StudyError as e:
            I.add(e, "study")
        self._positional_ref_warnings()
        for c in self.study.get("checks", []):
            if c not in KNOWN_CHECKS:
                I.warn(f"checks.{c}", f"unknown check {c!r}; it will be reported not_run")
        if not I.errors:
            try:
                self._cost_warnings()
            except NameError:
                raise  # a bug, never a fallback (silent-except audit, F14)
            except Exception:
                pass  # an estimate must never block validation
            try:
                self._contact_warnings()
            except Exception as err:
                self.issues.warn("study", f"the part-contact check could not run ({type(err).__name__}: {err}); "
                                          "contact between parts is unchecked")
        self._translate_issues(I)
        out = {"id": self.sid, "valid": not I.errors, "errors": I.errors, "warnings": I.warnings}
        est = [{"equation": e.id, **e.topo_cost} for e in getattr(self, "eqs", []) if getattr(e, "topo_cost", None)]
        if est:
            out["estimates"] = est  # contract section 39: time and memory before a topology run
        costs = [{"equation": e.id, "mesh_size_mm": round(e.cost["mesh_size_m"] * 1e3, 4),
                  "elements": e.cost["elements"], "unknowns": e.cost["unknowns"],
                  "memory_bytes": e.cost["memory_bytes"]}
                 for e in getattr(self, "eqs", []) if getattr(e, "cost", None) and "mesh_size_m" in e.cost]
        if costs:
            from . import solver as LS

            # trial2: a client states the mesh and memory before solving ("meshing at 2 mm, ~1.1 GB"); solve
            # refuses a field equation over the budget before meshing (_memory_gate), with the same numbers
            out["memory"] = {"budget_bytes": int(LS.budget()), "equations": costs, "note": LS.PEAK_NOTE}
        return out

    def _translate_issues(self, I):
        """Replace internal placeholder names in messages with what the user wrote."""
        from .expr import INSIDE_PREFIX, inside_part

        maps = self.__dict__.get("_ph", {})
        allm: dict = {}
        for m_ in maps.values():
            allm.update(m_)

        def fix(msg, where):
            m_ = {}
            w_ = where or ""
            while True:  # the issue's own location, then its enclosing ones
                if w_ in maps:
                    m_ = {**maps[w_], **m_}
                if "." not in w_:
                    break
                w_ = w_.rsplit(".", 1)[0]

            def sub(mt):
                k_ = mt.group(0)
                if k_.startswith(INSIDE_PREFIX):
                    return f"inside({inside_part(k_)})"
                return m_.get(k_) or allm.get(k_) or k_
            return re.sub(r"__(?:geo|flux|chem|tab|in)_[A-Za-z0-9_]+", sub, msg)
        for lst in (I.errors, I.warnings):
            for it in lst:
                it["message"] = fix(it.get("message", ""), it.get("where"))

    def _symbols(self):
        I, st = self.issues, self.study
        pp = self.project.param_quantities()
        for q in st.get("quantities", []):
            n = q.get("name")
            where = f"quantities.{n}"
            if not n or n in RESERVED:
                from anvil_lang.expr import reserved_reason

                why = reserved_reason(n) if n else None
                I.err(where, f"quantity name {n!r} is reserved: {why}; pick another name" if why else
                      f"bad quantity name {n!r}: a name is a letter or _ followed by letters, digits or _")
                continue
            kind = q.get("kind", "scalar")
            if kind == "mixture":
                self.quantities[n] = q
                self._mixture_docs[n] = q
                continue
            if kind not in ("scalar", "field"):
                I.err(where, f"quantity kind must be scalar, field or mixture, not {kind!r}")
                continue
            try:
                dim(q.get("unit", ""))
            except Exception as e:
                I.err(where, f"bad unit {q.get('unit')!r}: {e}")
                continue
            shape = (3,) if q.get("shape") in ("vector", 3, "3") else ()
            space = q.get("space", "h1")
            if space not in ("h1", "hcurl"):
                I.err(where, f"space must be h1 or hcurl, not {space!r}")
                continue
            if space == "hcurl":
                if kind != "field":
                    I.err(where, "only a field can be hcurl")
                    continue
                shape = (3,)  # an H(curl) field is a vector field
            if kind == "field" and not q.get("region"):
                I.err(where, "a field needs a region (the part it lives on)")
            self.base[n] = Sym(n, "field" if kind == "field" else "scalar", q.get("unit", ""), shape,
                               region=q.get("region"), space=space)
            self.quantities[n] = q
        # plasticity outputs (contract section 32) are field quantities the equation determines
        for e in st.get("equations", []):
            bkey = next((k_ for k_ in ("plasticity", "topology") if isinstance(e, dict) and isinstance(e.get(k_), dict)),
                        None)
            if bkey is None:
                continue
            blk = e[bkey]
            allowed = ("plastic_strain", "von_mises") if bkey == "plasticity" else ("density",)
            for key, n in (blk.get("outputs") or {}).items():
                where = f"equations.{e.get('id')}.{bkey}.outputs.{key}"
                if key not in allowed:
                    I.err(where, f"{bkey} outputs are {', '.join(allowed)}")
                    continue
                if not isinstance(n, str) or not n or n in RESERVED or n in self.base:
                    I.err(where, f"bad, reserved or already declared name {n!r}")
                    continue
                unit = "Pa" if key == "von_mises" else "1"
                q = {"name": n, "kind": "field", "unit": unit, "region": e.get("region"), "derived": key}
                self.base[n] = Sym(n, "field", unit, (), region=e.get("region"))
                self.quantities[n] = q
        # parameters, constants, unit vectors and project parameters: anvil_lang.symbols (step 2b), in the
        # same order; the mixtures run where they always did, between constants and the unit vectors
        taken = set(self.base)

        def mixtures_here(declared):
            self.base.update(declared)
            self._mixtures(pp)
            taken.update(self.base)
            declared.clear()

        rest = _LS.declare_values(self._material_sources(st, I), pp, I, taken, db=self.project.db,
                                  warned=self.__dict__.setdefault("_warned_rows", set()), between=mixtures_here)
        self.base.update(rest)

    def _study_parts(self, st: dict) -> set:
        """The parts this study's equations touch (by region), for checking where its material data comes from."""
        parts = set()
        for e in st.get("equations", []) or []:
            for r in ([e.get("region")] if e.get("region") else []) + list(e.get("regions") or []):
                try:
                    parts.add(r if self.project.is_part(r) else self.project.region_part(r))
                except Exception:  # noqa: BLE001 - an unknown region is reported by the equation checks
                    continue
        return parts

    def _material_sources(self, st: dict, I) -> dict:
        """exo-trial M25. "source": "part:<part>#<prop>[@row]" reads the part's CURRENT material at solve time
        (the study does not freeze a material id); a row pin must be a row of that material. A constant whose
        materials:<id> source names a material none of the study's parts has any more is warned about."""
        import copy

        out = None
        parts = self._study_parts(st)
        mats = {self.project.part_material(p_): p_ for p_ in parts if self.project.part_material(p_)}
        for k, c in enumerate(st.get("constants", []) or []):
            src = c.get("source") if isinstance(c, dict) else None
            if not isinstance(src, str):
                continue
            where = f"constants.{c.get('name')}"
            m = re.fullmatch(r"part:([\w.\-]+)#([\w.\-]+)(?:@(\d+))?", src.strip())
            if src.startswith("part:"):
                if not m:
                    I.err(where, f"source {src!r} is part:<part>#<property>[@row]")
                    continue
                part, prop, row = m.group(1), m.group(2), m.group(3)
                if not self.project.is_part(part):
                    I.err(where, f"source {src!r}: no part {part!r}")
                    continue
                mat = self.project.part_material(part)
                if not mat:
                    I.err(where, f"source {src!r}: part {part!r} has no material assigned")
                    continue
                if row is not None:
                    rows = [r_["row_id"] for r_ in self.project.db.prop_rows(mat, prop)]
                    if int(row) not in rows:
                        I.err(where, f"{c.get('name')} pins row {row}, which is not a {prop} row of {mat} "
                                     f"(part {part}'s material now; its rows: {', '.join(map(str, rows)) or 'none'})"
                                     "; drop the @row or pick one of those")
                        continue
                if out is None:
                    out = copy.deepcopy(st)
                out["constants"][k]["source"] = f"materials:{mat}#{prop}" + (f"@{row}" if row else "")
            elif src.startswith("materials:") and mats:
                mid = src[len("materials:"):].split("#", 1)[0]
                if mid not in mats:
                    have = ", ".join(f"{m_} ({p_})" for m_, p_ in sorted(mats.items()))
                    I.warn(where, f"{c.get('name')} comes from {mid}, but the study's parts are {have}; if it "
                                  f"should follow the part's material, use source part:<part>#<property>")
        return out if out is not None else st

    def _check_range(self, where, rng, val, unit, pp):
        """Section 21: a declared estimate range; checked, never used by the solve."""
        _LS.check_range(self.issues, where, rng, val, unit, pp)

    def _mixtures(self, pp):
        """Build mixture states from parameters; register reactor outputs."""
        if not self._mixture_docs:
            return
        from . import chem

        qp = dict(pp)
        for n, v in (self.study.get("parameters") or {}).items():
            try:
                qp[n] = quantity(v, pp)
            except NameError:
                raise  # a bug, never a fallback (silent-except audit, F14)
            except Exception:
                pass
        for n, q in self._mixture_docs.items():
            try:
                self.mixtures[n] = chem.mixture_from(q, qp)
            except StudyError as err:
                self.issues.add(err, f"quantities.{n}")
        texts = [str(e.get("expr", "")) for e in self.study.get("equations", [])]
        texts += [str(d.get("expr", "")) for d in self.study.get("definitions", [])]
        for k, e in enumerate(self.study.get("equations", [])):
            if e.get("kind") != "reactor":
                continue
            m = e.get("mixture")
            where = f"equations.{e.get('id') or f'eq{k}'}"
            if m not in self.mixtures:
                if m not in self._mixture_docs:
                    self.issues.err(where, f"reactor needs a mixture quantity; {m!r} is not one")
                continue
            mix = self.mixtures[m]
            outs = {f"{m}__T": "K", f"{m}__p": "Pa"}
            for t in texts:
                for spn in re.findall(rf"\b{re.escape(m)}\.X_([A-Za-z0-9_]+)\b", t):
                    try:
                        canon = chem.resolve_species(mix.mechanism, spn)
                    except StudyError as err:
                        self.issues.add(err, where)
                        continue
                    if canon != spn:
                        self.issues.err(where, f"write {m}.X_{canon}, the mechanism's name for {spn!r}")
                        continue
                    outs[f"{m}__X_{canon}"] = ""
            for name, unit in outs.items():
                self.base[name] = Sym(name, "scalar", unit)
                self.implicit_units[name] = unit
            self.reactor_outputs[m] = list(outs)

    def _flux_pde_doc(self, fld: str):
        """The pde equation that solves `fld` (before planning): solve_for, else
        the only pde whose sole field it is, else the only pde mentioning it."""
        pdes = [e for e in self.study.get("equations", []) if e.get("kind") == "pde"]
        cand = [e for e in pdes if e.get("solve_for") == fld]
        if not cand:
            fields = {n for n, s_ in self.base.items() if s_.role == "field"}
            mention = [e for e in pdes if re.search(rf"\b{re.escape(fld)}\b", self._expr_text(e))]
            sole = [e for e in mention if {n for n in fields if re.search(rf"\b{re.escape(n)}\b", self._expr_text(e))} == {fld}]
            cand = sole or mention
        return cand[0] if len(cand) == 1 else None

    def _post_dry_ok(self, p: Parsed, st: dict, where: str, I) -> bool:
        """Every integral / region extreme of a scalar equation evaluated once on fake quadrature data, so an
        expression post-processing cannot evaluate fails validate, not the end of a long solve."""
        from .post import dry_check

        nodes = [n_ for op in ("integral", "__xmax", "__xmin") for n_ in find_ops(p.residual, op)]
        for node in nodes:
            inner, rkey = node.args
            rname = p.regions.get(getattr(rkey, "name", ""), "")
            fields = {s_.name: (self.base[s_.name].shape or ()) for s_ in inner.free_symbols
                      if s_.name in self.base and self.base[s_.name].role == "field"}
            values = {}
            for s_ in inner.free_symbols:
                sy = st.get(s_.name)
                v = getattr(sy, "value", None) if sy is not None else None
                if v is not None and s_.name not in fields:
                    try:
                        values[s_.name] = np.asarray(v, dtype=float)
                    except (TypeError, ValueError):
                        pass
            try:
                dry_check(inner, fields, values, surface=bool(rname) and not self.project.is_part(rname))
            except NameError:
                raise
            except (StudyError, NotSupported) as err:
                I.err(where, f"this output could not be evaluated after the solve: {err}")
                return False
            except Exception as err:  # noqa: BLE001 - numpy/sympy raise many types; the solve would fail alike
                I.err(where, f"this output could not be evaluated after the solve: {type(err).__name__}: {err}")
                return False
        return True

    def _fext_rewrite(self, p: Parsed):
        """Section 50: max(f, region) / min(f, region) with f a field quantity and region a part or face
        region become placeholders __fext_k (per step: the extreme over the region's vertices). A max/min of
        two scalars stays sympy's Max/Min."""
        fext = {}

        def is_field(n):
            q = self.quantities.get(n) if hasattr(self, "quantities") else None
            return q is not None and q.get("kind") == "field"

        def walk(ex):
            if ex is None:
                return ex
            reps = {}
            for node in sp.preorder_traversal(ex):
                if isinstance(node, (sp.Max, sp.Min)) and len(node.args) == 2 and \
                        all(isinstance(a_, sp.Symbol) for a_ in node.args):
                    a_, b_ = (p.regions.get(x.name, x.name) for x in node.args)
                    for fld, rg in ((a_, b_), (b_, a_)):
                        if is_field(fld) and not is_field(rg) and (self.project.has_region(rg) or self.project.is_part(rg)):
                            key = f"__fext_{len(fext) + len(reps)}"
                            reps[node] = sp.Symbol(key)
                            fext[key] = ("max" if isinstance(node, sp.Max) else "min", fld, rg)
                            break
            return ex.xreplace(reps) if reps else ex

        def region_of(a_):
            """The region an argument of max/min names, or None."""
            if not isinstance(a_, sp.Symbol):
                return None
            rg = p.regions.get(a_.name, a_.name)
            if is_field(rg) or rg in (self.quantities if hasattr(self, "quantities") else {}):
                return None
            return rg if (self.project.has_region(rg) or self.project.is_part(rg)) else None

        xused = set()

        def walk_x(ex):
            """max(expr, region) / min(expr, region) with expr a FIELD EXPRESSION (not a bare field, which
            walk() made a vertex extreme): __xmax(expr, region) / __xmin, the extreme over the quadrature
            points the integral uses (trial2: max(kw*max(-dot(u, n), 0), shell.inner) had no route)."""
            if ex is None:
                return ex
            reps = {}
            for node in sp.preorder_traversal(ex):
                if not isinstance(node, (sp.Max, sp.Min)) or any(node in r_.args for r_ in reps):
                    continue
                regs = [(a_, region_of(a_)) for a_ in node.args]
                regs = [(a_, rg) for a_, rg in regs if rg]
                if len(regs) != 1:
                    continue
                a_, rg = regs[0]
                rest = [b_ for b_ in node.args if b_ is not a_]
                inner = rest[0] if len(rest) == 1 else type(node)(*rest)
                key = a_.name if a_.name in p.regions else f"__region_x{len(p.regions)}"
                p.regions[key] = rg
                xused.add(rg)
                op = "__xmax" if isinstance(node, sp.Max) else "__xmin"
                reps[node] = sp.Function(op)(inner, sp.Symbol(key))
            return ex.xreplace(reps) if reps else ex
        p.lhs = walk(p.lhs)
        p.rhs = walk(p.rhs)
        p.lhs = walk_x(p.lhs)
        p.rhs = walk_x(p.rhs)
        if xused:
            p.names = {n for n in p.names if n not in xused}
        if fext:
            left = set()
            for ex in (p.lhs, p.rhs):
                if ex is not None:
                    left |= {x.name for x in ex.free_symbols}
            used_rg = {r for _, _, r in fext.values()}
            p.names = {n for n in p.names if n in left or (n not in used_rg and p.regions.get(n) not in used_rg)} \
                | set(fext)
        p.fext = fext

    def _fext_syms(self, p: Parsed, st: dict, where: str) -> dict:
        for key, (fn_, fld, rg) in (getattr(p, "fext", None) or {}).items():
            fs = self.base.get(fld)
            if fs is None or fs.role != "field":
                self.issues.err(where, f"{fn_}({fld}, {rg}): {fld!r} is not a field quantity")
                continue
            st[key] = Sym(key, "flux", fs.unit, (), None, source=f"{fn_}({fld}, {rg})")
        return st

    def _flux_syms(self, p: Parsed, st: dict, where: str) -> dict:
        for key, (fld, region) in p.flux.items():
            fs = self.base.get(fld)
            if fs is None or fs.role != "field":
                self.issues.err(where, f"flux({fld}, {region}): {fld!r} is not a field quantity")
                continue
            if getattr(fs, "space", "h1") == "hcurl":
                self.issues.err(where, f"flux({fld}, {region}) of an H(curl) field (n x nu curl A): not_supported in v0",
                                kind="not_supported")
                continue
            if not self.project.has_region(region):
                self.issues.err(where, f"flux({fld}, {region}): unknown face region {region!r}")
                continue
            doc = self._flux_pde_doc(fld)
            if doc is None:
                self.issues.err(where, f"flux({fld}, ...): cannot tell which pde solves {fld!r}; add solve_for")
                continue
            try:
                pp = self._parse(self._expr_text(doc), where)
                part = self.project.region_part(region)
                stp = self._material_overlay(pp.names, part, where)
                D = check(pp.lhs if pp.lhs != 0 else pp.rhs, stp, where)
            except StudyError as err:
                self.issues.add(err, where)
                continue
            dimq = D.d * LEN ** 3
            st[key] = Sym(key, "flux", _unit_for(dimq), D.shape, None, source=f"flux({fld}, {region})")
        return st

    def _chem_syms(self, p: Parsed, st: dict, where: str) -> dict:
        if not p.chem:
            return st
        from . import chem

        units = {"equilibrium_T": "K", "equilibrium_p": "Pa", "equilibrium_X": "", "equilibrium_gamma": "",
                 "equilibrium_M": "kg/mol", "equilibrium_cp": "J/(kg*K)",
                 "equilibrium_mu": "Pa*s", "equilibrium_k": "W/(m*K)", "equilibrium_Pr": ""}
        for key, (fn, mix, mode, spc) in p.chem.items():
            if mix not in self.mixtures:
                self.issues.err(where, f"{fn}: {mix!r} is not a mixture quantity" if mix not in self._mixture_docs
                                else f"{fn}: mixture {mix!r} is invalid")
                continue
            if fn == "equilibrium_X" and not spc:
                self.issues.err(where, "equilibrium_X(gas, MODE, species) needs a species")
                continue
            try:
                v = chem.equilibrium_value(self.mixtures[mix], fn, mode, spc)
            except StudyError as err:
                self.issues.add(err, where)
                continue
            except Exception as err:
                self.issues.err(where, f"Cantera {fn}({mix}, {mode}) failed: {err}", kind="solver")
                continue
            m = self.mixtures[mix]
            st[key] = Sym(key, "chem", units[fn], (), v,
                          source=f"Cantera {chem.version()} {m.mechanism} equilibrium {mode} of {mix}")
        return st

    def _lookup_source(self, src: str):
        return _LS.lookup_source(self.project.db, src, self.study.get("conditions"), self.issues,
                                 self.__dict__.setdefault("_warned_rows", set()))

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
        st = self._material_overlay(self._names_of(txt), part, where)
        # vector literals parse since r31: "[0, 0, -F/area(bar.top)]" must resolve its geometry too
        # (the "[" exclusion predated them and silently dropped area() in vector tractions)
        if isinstance(txt, str) and not self._plain(txt):
            try:
                st = self._geo_syms(self._parse(txt, where), st, where)
            except StudyError:
                pass
        return st

    def _warn_rows(self, mid: str, prop: str, rec: dict, where: str):
        """Section 17: a property with several rows resolves to one; say which."""
        _LS.warn_rows(self.project.db, self.issues, self.__dict__.setdefault("_warned_rows", set()), mid, prop,
                      rec, where)

    def _material_overlay(self, names: set[str], part: str | None, where: str) -> dict:
        st = dict(self.base)
        from .expr import INSIDE_PREFIX, inside_part

        from .expr import TABLE_PREFIX

        for n in names:
            if n.startswith(TABLE_PREFIX):
                ts = self._table_sym(n, where)
                if ts is not None:
                    st[n] = ts
                continue
            if n.startswith(INSIDE_PREFIX):
                pt = inside_part(n)
                if not self.project.is_part(pt):
                    self.issues.err(where, f"inside({pt}): no part {pt!r}")
                    continue
                # 1 on that part's elements, 0 elsewhere: each part compiles separately
                st[n] = Sym(n, "parameter", "", (), 1.0 if pt == part else 0.0, source=f"inside({pt})")
        missing = [n for n in names if n not in st and n not in COORDS and n != "n" and not n.startswith("__geo_")
                   and not n.startswith("__flux_") and not n.startswith("__fext_")
                   and not (n.endswith("_other") and n[:-6] in st and st[n[:-6]].role == "field")]
        if not missing:
            return st
        mat = self.project.part_material(part) if part else None
        for n in missing:
            rec = self.project.db.prop(mat, n, None, self.study.get("conditions")) if mat else None
            if rec is None:
                hint = (f"part {part!r} is {mat!r}, which has no {n!r}" if mat else
                        "give the equation a region so material properties resolve, or add a constant")
                self.issues.err(where, f"symbol {n!r} resolves nowhere (not a quantity, parameter, constant, "
                                       f"project parameter or material property)", hint=hint)
                continue
            q = Q_(rec["value"], rec["unit"] or "").to_base_units()
            st[n] = Sym(n, "material", str(q.units), (), float(q.magnitude),
                        source=f"materials:{mat}#{n}@{rec.get('row_id')} ({rec['source']})")
            self._warn_rows(mat, n, rec, where)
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
            if kind == "reactor":
                m = e.get("mixture")
                if m in self.reactor_outputs:
                    if e.get("model", "const_pressure") not in ("const_pressure", "const_volume"):
                        I.err(where, f"reactor model {e.get('model')!r}; use const_pressure or const_volume")
                        continue
                    if not self.study.get("time"):
                        I.err(where, "a reactor integrates over the study time; add a time block")
                        continue
                    mx = self.mixtures.get(m)
                    nsp = (mx.meta or {}).get("species_count") if mx is not None else None
                    if nsp and nsp > 500:
                        I.warn(where, f"reactor on {mx.mechanism} ({nsp} species): integrating a mechanism this size "
                                      f"is slow; equilibrium functions stay cheap")
                    pz = Parsed("", sp.Integer(0), sp.Integer(0), set())
                    eq = Eq(eid, "reactor", pz, None, None, {}, doc=e)
                    eq.outputs = self.reactor_outputs[m]
                    self.eqs.append(eq)
                continue
            eigen = None
            if kind == "eigen":
                # an eigenproblem is a pde whose terms carrying the eigenvalue form M
                lamn = e.get("eigenvalue")
                if not lamn or lamn not in self.base or self.base[lamn].role != "scalar":
                    I.err(where, f"an eigen equation needs 'eigenvalue' naming a declared scalar quantity, got {lamn!r}")
                    continue
                try:
                    nm = int(e.get("modes", 6))
                except (TypeError, ValueError):
                    nm = 0
                if not 1 <= nm <= 200:
                    I.err(where, "modes must be an integer between 1 and 200")
                    continue
                shift = None
                if e.get("shift") is not None:
                    try:
                        shift = si(e["shift"])
                    except Exception as err:
                        I.err(where, f"bad shift {e['shift']!r}: {err}")
                        continue
                eigen = (lamn, nm, shift)
                kind = "pde"
            if kind not in ("algebraic", "ode", "pde"):
                I.err(where, f"equation kind must be algebraic, ode, pde or reactor, not {kind!r}")
                continue
            plast = None
            text = e.get("expr", "")
            if e.get("plasticity") is not None and e.get("topology") is not None:
                I.err(where, "an equation is either plastic or a topology design space, not both (v1)")
                continue
            for bkey in ("plasticity", "topology"):
                if e.get(bkey) is not None:
                    plast = self._plastic_block(e, where, bkey)
                    break
            if (e.get("plasticity") is not None or e.get("topology") is not None) and plast is None:
                continue
            if plast is not None:
                text = plast["text"]
            try:
                p = self._parse(text, where)
            except StudyError as err:
                I.add(err, where)
                continue
            if p.rhs is None:
                I.err(where, "equation needs '='")
                continue
            if plast is not None:
                # the block's expressions (E(T), sigma_y(T), the thermal eigenstrain) are part of the
                # equation: planning order, symbol tables and known fields must see their names
                try:
                    for k in ("E", "nu", "yield", "hardening", "eigenstrain"):
                        if isinstance(plast["block"].get(k), str) and plast["block"].get(k) not in (None, ""):
                            p.names |= self._parse(str(plast["block"][k]), f"{where}.plasticity.{k}").names
                except StudyError as err:
                    I.add(err, where)
                    continue
            region = e.get("region")
            parts: list[str] = []
            if isinstance(region, list):
                bad = [r for r in region if not self.project.is_part(r)]
                if bad or not region:
                    I.err(where, f"a region list must name parts; not parts: {bad}")
                    continue
                parts = list(dict.fromkeys(region))
            elif region is not None:
                if not self.project.is_part(region) and not self.project.has_region(region):
                    I.err(where, f"unknown region {region!r}")
                    continue
                parts = [self._region_part(region)]
            part = parts[0] if parts else None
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
            symtabs, ok = {}, True
            for pt in (parts or [None]):
                st = self._chem_syms(p, self._geo_syms(p, self._material_overlay(p.names, pt, where), where), where)
                st = self._fext_syms(p, self._flux_syms(p, st, where), where)
                if any(n not in st and n not in COORDS and n != "n" for n in p.names):
                    ok = False  # already reported by _material_overlay, naming the part
                    continue
                try:
                    a = check(p.lhs, st, where, self._region_dims(p))
                    b = check(p.rhs, st, where, self._region_dims(p))
                    zero_side = p.lhs == 0 or p.rhs == 0
                    if a.shape != b.shape and not zero_side:
                        raise StudyError(f"left side is shape {a.shape} but right side is {b.shape}", where=where)
                    if a.d != b.d and not zero_side:
                        raise StudyError(f"dimension mismatch across '=': left is [{fmt_dim(a.d)}], right is "
                                         f"[{fmt_dim(b.d)}]" + (f" (on part {pt!r})" if len(parts) > 1 else ""),
                                         where=where)
                except StudyError as err:
                    I.add(err, where)
                    ok = False
                    break
                symtabs[pt] = st
            if not ok:
                continue
            first = symtabs[parts[0] if parts else None]
            if kind in ("algebraic", "ode"):
                # a field outside integral()/mean()/flux() has no single value in a scalar equation
                # (beginner review: "SF = sigma_y / max(svm)" passed validate and failed at solve with
                # "'svm' has no value")
                outside = p.residual
                for node in find_ops(outside, "integral") + find_ops(outside, "__xmax") + find_ops(outside, "__xmin"):
                    outside = outside.xreplace({node: sp.Integer(1)})
                bad = sorted(n.name for n in outside.free_symbols
                             if n.name in self.base and self.base[n.name].role == "field")
                if bad:
                    I.err(where, f"{', '.join(repr(b_) for b_ in bad)} is a field; {'an' if kind[0] in 'aeiou' else 'a'} {kind} equation needs a "
                                 f"scalar from it: mean({bad[0]}, region), integral(...), or a requirement "
                                 f"max({bad[0]}, region) for its largest value")
                    continue
            if kind in ("algebraic", "ode") and not self._post_dry_ok(p, first, where, I):
                continue
            eq_ = Eq(eid, kind, p, region, part, first, doc=e, parts=parts, symtabs=symtabs)
            eq_.eigen = eigen if kind == "pde" else None
            eq_.plast = plast
            if plast is not None:
                if kind != "pde" or eigen is not None:
                    I.err(where, f"{plast['key']} is an option of a (non-eigen) pde")
                    continue
                if plast["key"] == "topology" and len(parts) != 1:
                    I.err(where, "topology optimisation on several parts: not_supported in v1 (one design part)",
                          kind="not_supported")
                    continue
                # several parts: each part's material resolves the block's names (E, sigma_y, ...)
                if not all(self._plastic_dims(plast, symtabs[pt], where) for pt in parts):
                    continue
            self.eqs.append(eq_)

    def _expr_text(self, doc: dict) -> str:
        """A pde's expression as compiled: with a plasticity block, the J2 stress
        is replaced by the elastic stress (errors are reported by _equations)."""
        bkey = "plasticity" if doc.get("plasticity") is not None else (
            "topology" if doc.get("topology") is not None else None)
        if bkey is None:
            return str(doc.get("expr", ""))
        saved, self.issues = self.issues, Issues()
        try:
            pb = self._plastic_block(doc, "", bkey)
        finally:
            self.issues = saved
        return pb["text"] if pb else str(doc.get("expr", ""))

    # -------------------------------------------------------------- tables (contract section 34)
    def _table_sym(self, n: str, where: str):
        """A placeholder table as a symbol: values in SI, shape (n,). Validated once per table."""
        cache = self.__dict__.setdefault("_table_syms", {})
        if n in cache:
            return cache[n]
        info = getattr(self, "_table_raw", {}).get(n)
        if info is None:
            return None
        raw = info["raw"].strip()
        I = self.issues
        sym = None
        try:
            if raw.startswith("["):
                if not raw.endswith("]"):
                    raise StudyError(f"interp() list {raw!r} is not closed")
                from .expr import _split_top

                qp = dict(self.project.param_quantities())
                for k_, s_ in self.base.items():
                    if s_.role in ("parameter", "constant") and np.ndim(s_.value) == 0 and s_.value is not None:
                        qp.setdefault(k_, Q_(float(s_.value), s_.unit or ""))
                qs = [quantity(el, qp) for el in _split_top(raw[1:-1])]
                if not qs:
                    raise StudyError("empty interp() list")
                d0 = qs[0].dimensionality
                if any(q.dimensionality != d0 for q in qs):
                    raise StudyError(f"interp() list {raw!r} mixes dimensions")
                bs = [q.to_base_units() for q in qs]
                vals = np.array([float(b.magnitude) for b in bs])
                sym = Sym(n, "table", str(bs[0].units), (len(vals),), vals, source=None)
                if info["role"] == "x":  # one warning per call site, on its xs
                    I.warn(where, f"interp() table {raw} (and its ys) is typed inline with no source; put it in a "
                                  "vector constant with a source (contract section 34)")
            else:
                b = self.base.get(raw)
                if b is None or np.ndim(b.value) != 1:
                    raise StudyError(f"interp() list {raw!r} is neither an inline list nor a vector constant/parameter")
                sym = Sym(n, "table", b.unit, (len(b.value),), np.asarray(b.value, dtype=float), source=b.source)
            if len(sym.value) < 2:
                raise StudyError(f"interp() needs at least 2 points, got {raw!r}")
            if info["role"] == "x" and np.any(np.diff(sym.value) <= 0):
                raise StudyError(f"interp() xs {raw!r} must be strictly increasing")
        except StudyError as err:
            I.add(err, where)
            sym = None
        except Exception as err:
            I.err(where, f"interp() list {raw!r}: {err}")
            sym = None
        cache[n] = sym
        return sym

    def _bound_checks(self, run: dict) -> list[dict]:
        """Maximum principle (hobbyist review: a field 10 C below its 20 C ambient shown without
        comment). For a linear scalar diffusion equation with no volume source and constant boundary
        values, the exact field lies within [min, max] of its initial value, Dirichlet values and
        convective ambient values (flux g = h (T_ref - T) -> T_ref = -g0/g1). A computed field outside
        is discretisation (linear elements at a steep front), worth a warning with the amount. Applied
        only where the principle provably holds; skipped otherwise."""
        out = []
        for info in run["pde"]:
            e = info["eq"]

            def skip(why, e=e):
                # never silent: a check that cannot apply says so (manager rule, 2026-11-24)
                out.append({"name": "field_bounds", "where": f"equations.{e.id}", "status": "not_run",
                            "detail": f"{e.unknown}: not run: {why}"})
            try:
                comp = info["comp"]
                S = info["sol"]
                if comp.shape != ():
                    skip("a vector field has no maximum principle")
                    continue
                if comp.nonlinear or getattr(S.asm, "nonlinear", False):
                    skip("the equation is nonlinear; no proof of a bound")
                    continue
                # every part's compiled form: a source written P/volume(part)*inside(part) is zero on the
                # other parts (inside() is a per-part constant), so the first part alone can look sourceless
                subs = getattr(getattr(S.asm, "P", None), "subs", None) or []
                forms = [x.comp for x in subs] or [comp]
                if any(sp.sympify(v) != 0 for c_ in forms for v in c_.vol.const.flat):
                    skip("it has a volume source, so its data alone give no bound")
                    continue
                if any(getattr(c_, "vol_fields", None) for c_ in forms):
                    skip("its terms read another solved field; no bound from its own data")
                    continue
                vals = []
                ok = True
                why = ""
                for b in info["bcs"]:
                    if b.g is None:
                        continue
                    g0 = sp.sympify(b.g.const.flat[0])
                    if b.kind == "dirichlet":
                        if g0.free_symbols:
                            ok, why = False, "a Dirichlet value varies in space or time"
                            break
                        vals.append(float(g0))
                    else:
                        g1 = sp.sympify((b.g.coef.get(("u", 0)) if b.g.coef else np.array(0)).flat[0]) \
                            if b.g.coef else sp.Integer(0)
                        if g0.free_symbols or g1.free_symbols:
                            # h(x) (T_ref - T) with a spatially varying h >= 0 (Bartz on the rocket wall):
                            # the bound is still T_ref when the ratio is a constant
                            r_ = sp.simplify(-g0 / g1) if g1 != 0 else None
                            if r_ is not None and not r_.free_symbols and r_.is_real:
                                vals.append(float(r_))
                                continue
                            ok, why = False, "a boundary reference value varies in space or time"
                            break
                        if float(g1) != 0.0:
                            vals.append(-float(g0) / float(g1))
                        elif float(g0) != 0.0:
                            ok, why = False, "a prescribed flux sets no bound"
                            break
                if not ok:
                    skip(why)
                    continue
                init = self.quantities.get(e.unknown, {}).get("initial")
                if len(S.U) > 1:
                    if init is None or not self._plain(str(init)):
                        skip("the initial value is not a constant")
                        continue
                    vals.append(float(si(init)))
                if not vals:
                    skip("no boundary or initial value fixes a bound")
                    continue
                lo, hi = min(vals), max(vals)
                verts = np.unique(info["vm"].mesh.t[:, S.asm.active_tets])
                fmin = min(float(fem.vertex_values(S.asm, U, verts).min()) for U in S.U)
                fmax = max(float(fem.vertex_values(S.asm, U, verts).max()) for U in S.U)
                span = max(hi - lo, abs(hi), 1e-300)
                under, over = max(0.0, lo - fmin), max(0.0, fmax - hi)
                unit = self.base[e.unknown].unit or ""
                st = "warn" if max(under, over) > 1e-6 * span else "pass"
                det = (f"{e.unknown}: no volume source, so its values must stay within {lo:.6g}..{hi:.6g} (SI) set by "
                       f"its initial and boundary values; computed {fmin:.6g}..{fmax:.6g}")
                if st == "warn":
                    det += (f" ({'undershoot ' + format(under, '.3g') if under else ''}"
                            f"{', ' if under and over else ''}{'overshoot ' + format(over, '.3g') if over else ''} SI): "
                            f"linear elements at a steep front; refine the mesh (or the time step) there")
                out.append({"name": "field_bounds", "where": f"equations.{e.id}", "status": st, "detail": det,
                            "value": max(under, over)})
            except Exception as err:
                skip(f"the check itself failed ({type(err).__name__}: {err})")  # never breaks a result
        return out

    def _interp_checks(self, run: dict) -> list[dict]:
        """Contract section 34: never a silent clamp. Per call site: the fraction of evaluation points
        outside [x1, xn] and the min/max x seen. Field x: vertex values on its parts at every saved
        step; scalar x: its values; anything else is reported as not checked."""
        out = []
        syms = self.__dict__.get("_table_syms", {})
        raw = getattr(self, "_table_raw", {})
        seen = set()
        for (nx, ny), site in getattr(self, "_interp_sites", {}).items():
            tx = syms.get(nx)
            if tx is None:
                out.append({"name": "interp_range", "where": site["where"], "status": "not_run",
                            "detail": f"not run: the table for x = {site['x']} was not found at solve time"})
                continue
            # one call site is parsed several times (validate, compile, the block's own checks), each
            # parse naming its tables afresh: report it once
            key = (site["where"], str(site["x"]), raw.get(nx, {}).get("raw"), raw.get(ny, {}).get("raw"))
            if key in seen:
                continue
            seen.add(key)
            x = site["x"]
            name = {"name": "interp_range", "where": site["where"]}
            vals = None
            if isinstance(x, sp.Symbol) and x.name in run["fields"]:
                info = run["fields"][x.name]
                S, vm = info["sol"], info["vm"]
                verts = np.unique(vm.mesh.t[:, S.asm.active_tets])
                vals = np.concatenate([fem.vertex_values(S.asm, U, verts).ravel() for U in S.U])
            elif isinstance(x, sp.Symbol) and x.name in run["scalars"]:
                vals = np.atleast_1d(np.asarray(run["scalars"][x.name], dtype=float))
            elif isinstance(x, sp.Symbol) and x.name == "t" and getattr(self, "_tgrid", None) is not None:
                vals = np.asarray(self._tgrid, dtype=float)  # a schedule in time: the study's time grid
            elif isinstance(x, sp.Symbol) and x.name in self.base and np.ndim(self.base[x.name].value) == 0 \
                    and self.base[x.name].value is not None:
                vals = np.atleast_1d(float(self.base[x.name].value))
            if vals is None:
                out.append({**name, "status": "not_run",
                            "detail": f"x = {x} is an expression; its range was not checked"})
                continue
            lo, hi = float(tx.value[0]), float(tx.value[-1])
            frac = float(np.mean((vals < lo) | (vals > hi)))
            unit = tx.unit or ""
            det = (f"x = {x} spans {vals.min():.6g}..{vals.max():.6g} {unit} against the table "
                   f"{lo:.6g}..{hi:.6g} {unit}; {100 * frac:.3g}% of the evaluation points are outside "
                   f"(clamped to the end value)")
            out.append({**name, "status": "warn" if frac > 0 else "pass", "detail": det,
                        "value": frac, "x_min": float(vals.min()), "x_max": float(vals.max())})
        return out

    # -------------------------------------------------------------- plasticity (contract section 32)
    def _plastic_block(self, e: dict, where: str, key: str = "plasticity") -> dict | None:
        """Validate a constitutive block (plasticity, section 32; topology, section 39); return it with
        `text`: the equation with the named stress replaced by the elastic stress, so every generic
        piece (dimension checks, BCs and their signs, loads, planning) works unchanged. The solve swaps
        the elastic term for the J2 internal force, or for the SIMP-scaled stiffness."""
        I = self.issues
        blk = e[key]
        w = f"{where}.{key}"
        if not isinstance(blk, dict):
            I.err(w, f"{key} is an object {{stress, E, nu, ...}}")
            return None
        name = blk.get("stress")
        if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z_]\w*", name or "") or name in RESERVED:
            I.err(w, f"stress must name the J2 stress, got {name!r}")
            return None
        if name in self.base or name in (self.study.get("parameters") or {}):
            I.err(w, f"stress name {name!r} is already a quantity or parameter")
            return None
        for k in (("E", "nu", "yield") if key == "plasticity" else ("E", "nu")):
            if blk.get(k) in (None, ""):
                I.err(w, f"{key} needs {k!r}")
                return None
        expr = e.get("expr", "")
        uses = len(re.findall(rf"\b{name}\b", expr))
        as_div = len(re.findall(rf"\bdiv\(\s*{name}\s*\)", expr))
        if uses == 0 or uses != as_div:
            I.err(w, f"the stress {name!r} may appear only as the whole argument of div(), "
                     f"as in '0 = div({name}) + f'")
            return None
        known_keys = set(PLASTICITY_KEYS if key == "plasticity" else TOPOLOGY_KEYS)
        for k in sorted(set(blk) - known_keys):
            hint = " (Newton settings go in solver.newton: {tol, max_iter})" if k == "newton" else ""
            I.warn(w, f"unknown {key} key {k!r} is ignored{hint}")
        inc = blk.get("increments", 10)
        if key == "plasticity" and (not isinstance(inc, int) or not 1 <= inc <= 1000):
            I.err(w, "increments must be an integer from 1 to 1000")
            return None
        if key == "topology" and not self._topo_checks(blk, w):
            return None
        if key == "topology" and (self.study.get("solver") or {}).get("order") == 1:
            # the solve refuses P1 (fem.solve_topology); validate passed it (found writing the bracket example)
            I.err(w, "topology optimisation needs quadratic elements: drop solver.order 1 (order 2 is the default)")
            return None
        vec = [n for n, s_ in self.base.items() if s_.role == "field" and s_.shape == (3,)
               and getattr(s_, "space", "h1") == "h1" and not self.quantities.get(n, {}).get("derived")]
        u = e.get("solve_for") or (vec[0] if len(vec) == 1 else None)
        if u not in vec:
            I.err(w, f"name the displacement with solve_for (vector fields: {vec})")
            return None
        Ee, nue = f"({blk['E']})", f"({blk['nu']})"
        el = (f"({Ee}*{nue}/((1 + {nue})*(1 - 2*{nue}))*tr(sym_grad({u}))*I + {Ee}/(1 + {nue})*sym_grad({u}))")
        text = re.sub(rf"\b{name}\b", el, expr)
        return {"name": name, "u": u, "block": blk, "text": text, "increments": inc, "key": key,
                "outputs": dict(blk.get("outputs") or {})}

    def _topo_checks(self, blk: dict, w: str) -> bool:
        I, ok = self.issues, True
        obj = blk.get("objective", "compliance")
        if obj not in ("compliance", "mass"):
            I.err(w, "objective must be compliance or mass")
            return False
        if obj == "compliance":
            vf = blk.get("volume_fraction")
            if not isinstance(vf, (int, float)) or not 0 < vf < 1:
                I.err(w, "a compliance objective needs volume_fraction between 0 and 1")
                ok = False
        else:
            lim = blk.get("limits") or {}
            if not lim or set(lim) - {"displacement", "stress"}:
                I.err(w, "a mass objective needs limits {displacement?, stress?}")
                ok = False
        try:
            r = quantity(blk.get("filter_radius", ""))
            if r.dimensionality != quantity("1 m").dimensionality or r.to("m").magnitude <= 0:
                raise ValueError("not a positive length")
        except Exception as err:
            I.err(w, f"filter_radius must be a positive length (the minimum member size): {err}")
            ok = False
        p_ = blk.get("penal", 3)
        if not isinstance(p_, (int, float)) or not 1 <= p_ <= 6:
            I.err(w, "penal must be a number from 1 to 6")
            ok = False
        bs = blk.get("bisection_steps", 5)
        if not isinstance(bs, int) or not 1 <= bs <= 10:
            I.err(w, "bisection_steps must be an integer from 1 to 10")
            ok = False
        it = blk.get("iterations", 100)
        if not isinstance(it, int) or not 1 <= it <= 1000:
            I.err(w, "iterations must be an integer from 1 to 1000")
            ok = False
        sym = blk.get("symmetry")
        if sym is not None and (not isinstance(sym, dict) or sym.get("plane") not in ("XY", "YZ", "XZ")):
            I.err(w, "symmetry is {plane: XY | YZ | XZ} (through the origin)")
            ok = False
        for kk in ("keep", "void"):
            for rn in blk.get(kk, []) or []:
                if not (self.project.is_part(rn) or self.project.has_region(rn)):
                    I.err(w, f"{kk}: unknown region or part {rn!r}")
                    ok = False
        if any(k_ not in ("density",) for k_ in (blk.get("outputs") or {})):
            I.err(w, "topology outputs: density")
            ok = False
        return ok

    def _plastic_dims(self, plast, st, where) -> bool:
        blk, ok = plast["block"], True
        want = {"E": ("Pa", ()), "nu": ("1", ()), "yield": ("Pa", ()), "hardening": ("Pa", ()),
                "eigenstrain": ("1", (3, 3))}
        for k, (unit, shape) in want.items():
            if blk.get(k) in (None, ""):
                continue
            try:
                pk = self._parse(str(blk[k]), f"{where}.plasticity.{k}")
                # every parse gives interp() tables fresh placeholder names: resolve this parse's
                stk = dict(st)
                for n in pk.names:
                    if n.startswith("__tab_") and n not in stk:
                        ts = self._table_sym(n, f"{where}.plasticity.{k}")
                        if ts is not None:
                            stk[n] = ts
                d = check(pk.lhs, stk, f"{where}.plasticity.{k}")
                if d.shape != shape:
                    raise StudyError(f"{k} must be {'a 3x3 tensor' if shape else 'a scalar'}, got shape {d.shape}")
                if d.d != Q_(1, unit).dimensionality:
                    raise StudyError(f"{k} has dimension [{fmt_dim(d.d)}], expected [{fmt_dim(Q_(1, unit).dimensionality)}]")
            except StudyError as err:
                self.issues.add(err, f"{where}.plasticity.{k}")
                ok = False
        return ok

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
            fdn = None
            if btype == "strap":
                ent = self._strap_entry(eq, b, where)
                if ent:
                    self.bcs.append(ent)
                continue
            if btype == "foundation":
                # r105: a Winkler foundation from a wearer export (contact_foundation.patches.<patch>), expanded to
                # the linear traction -kw (u.n) n - kt (u - (u.n) n); its state is reported in results.structural
                from . import structural as SR
                src = b.get("wearer")
                if not src:
                    I.err(where, "a foundation needs wearer (the path to the wearer export, relative to the project)")
                    continue
                fp = pathlib.Path(src)
                if not fp.is_absolute() and getattr(self.project, "path", None):
                    fp = pathlib.Path(self.project.path).parent / fp
                try:
                    fdn = SR.wearer_patch(fp, str(b.get("patch", "")), str(b.get("level", "default")))
                except (OSError, ValueError, KeyError) as err:
                    I.err(where, f"foundation: {err}")
                    continue
                fdn.update({"patch": b.get("patch"), "level": str(b.get("level", "default")), "source": str(fp)})
                # the unknown is assigned in _plan; it fills __U__ (see there)
                # equations take no values with units: the export's kw and kt become named constants
                kwn, ktn = f"kw__f{k}", f"kt__f{k}"
                self.base[kwn] = Sym(kwn, "constant", "Pa/m", (), fdn["kw"], source=f"{fp} {b.get('patch')} kw")
                self.base[ktn] = Sym(ktn, "constant", "Pa/m", (), fdn["kt"], source=f"{fp} {b.get('patch')} kt")
                b = {**b, "expr": f"-{kwn}*dot(__U__, n)*n - {ktn}*(__U__ - dot(__U__, n)*n)"}
            alias = {"flux": "flux", "neumann": "flux", "traction": "flux", "robin": "flux", "rigid": "rigid",
                     "foundation": "flux",
                     "dirichlet": "dirichlet", "value": "dirichlet", "fixed": "dirichlet", "tangential": "dirichlet",
                     "natural": "natural", "insulated": "natural", "symmetry_flux": "natural", "free": "natural"}
            if btype not in alias:
                I.err(where, f"boundary type {btype!r}; use dirichlet, flux or natural")
                continue
            if alias[btype] == "rigid":
                if self.base.get(eq.unknown or "", Sym("", "", "")).shape == () and eq.unknown:
                    I.err(where, "'rigid' applies to vector fields")
                    continue
                self.bcs.append({"eq": eq, "type": "rigid", "on": None, "faces": [], "where": where, "doc": b,
                                 "part": eq.parts[0] if eq.parts else None})
                continue
            on = b.get("on")
            bpart, faces, last_err = None, [], None
            for pt in eq.parts:
                try:
                    if self.project.has_region(on) and self.project.region_part(on) != pt:
                        continue
                    faces = self.project.region_faces(on, pt)
                    bpart = pt
                    break
                except StudyError as err:
                    last_err = err
            if bpart is None:
                if last_err:
                    I.add(last_err, where)
                else:
                    I.err(where, f"region {on!r} is not on any part of {eq.id!r} ({eq.parts})")
                continue
            if not faces:
                I.err(where, f"region {on!r} resolves to no faces of part {bpart!r} after the last rebuild",
                      hint="a later feature may have consumed the face; re-select the region")
                continue
            inner = self._interface_faces(bpart, faces, [q for q in eq.parts if q != bpart])
            if inner and len(inner) == len(faces):
                I.err(where, f"region {on!r} is an interface between parts of {eq.id!r}; boundary conditions apply "
                      "to external faces (use interfaces for contact)")
                continue
            entry = {"eq": eq, "type": alias[btype], "on": on, "faces": faces, "where": where, "doc": b,
                     "part": bpart, **({"foundation": fdn} if fdn else {})}
            if alias[btype] != "natural":
                txt = b.get("expr", b.get("value"))
                if txt is None:
                    I.err(where, "boundary condition needs expr")
                    continue
                entry["text"] = txt
            self.bcs.append(entry)

    def _definitions(self):
        """Named sub-expressions, inlined before checking; each may use earlier ones."""
        self.defs: dict = {}
        self.def_names: dict[str, set] = {}
        for k, d in enumerate(self.study.get("definitions", [])):
            where = f"definitions[{k}]"
            n = d.get("name")
            if not n or n in RESERVED or not n.isidentifier():
                from anvil_lang.expr import reserved_reason

                why = reserved_reason(n) if n else None
                self.issues.err(where, f"definition name {n!r} is reserved: {why}; pick another name" if why else
                                f"bad definition name {n!r}: a name is a letter or _ followed by letters, digits or _")
                continue
            try:
                p = parse(d.get("expr", ""), where)
            except StudyError as err:
                self.issues.add(err, where)
                continue
            if p.rhs is not None:
                self.issues.err(where, "a definition is an expression, not an equation (no '=')")
                continue
            if p.regions or p.geo:
                self.issues.err(where, "integral/mean/area/volume/length are not allowed inside definitions")
                continue
            if n in p.names:
                self.issues.err(where, f"definition {n!r} refers to itself")
                continue
            e = p.lhs.xreplace({sp.Symbol(m): v for m, v in self.defs.items()})
            names = set(p.names)
            for m in list(names):
                if m in self.def_names:
                    names |= self.def_names[m]
            self.defs[n] = e
            self.def_names[n] = names - set(self.defs)

    def _parse(self, text, where=""):
        p = parse(text, where)
        self._fext_rewrite(p)
        # user-level names for internal placeholders, per location (geo/flux numbering restarts per
        # parse): messages must say "area(bracket.shelf)", not "__geo_0"
        ph = self.__dict__.setdefault("_ph", {}).setdefault(where, {})
        for k_, (fn, rg) in (p.geo or {}).items():
            ph[k_] = f"{fn}({rg})"
        for k_, (fld, rg) in (p.flux or {}).items():
            ph[k_] = f"flux({fld}, {rg})"
        for k_, (fn_, fld, rg) in (getattr(p, "fext", None) or {}).items():
            ph[k_] = f"{fn_}({fld}, {rg})"
        for k_, c_ in (p.chem or {}).items():
            ph[k_] = f"{c_[0]}({', '.join(x for x in c_[1:] if x)})"
        for k_, t_ in (getattr(p, "tables", None) or {}).items():
            ph[k_] = f"the interp() table {t_['raw']}"
        if getattr(p, "tables", None):
            if not hasattr(self, "_table_raw"):
                self._table_raw, self._interp_sites = {}, {}
            self._table_raw.update(p.tables)
            for side in (p.lhs, p.rhs):
                if side is None:
                    continue
                for node in find_ops(side, "interp"):
                    key = (node.args[1].name, node.args[2].name)
                    self._interp_sites.setdefault(key, {"where": where, "x": node.args[0]})
        defs = getattr(self, "defs", {})
        used = [n for n in p.names if n in defs]
        if used:
            sub = {sp.Symbol(n): defs[n] for n in used}
            p.lhs = p.lhs.xreplace(sub)
            if p.rhs is not None:
                p.rhs = p.rhs.xreplace(sub)
            names = set(p.names) - set(used)
            for n in used:
                names |= self.def_names[n]
            p.names = names
        return p

    def _names_of(self, txt) -> set[str]:
        if not isinstance(txt, str) or self._plain(txt):
            return set()
        try:
            return self._parse(txt).names
        except StudyError:
            return set()

    def _interfaces(self):
        I = self.issues
        by_id = {e.id: e for e in self.eqs}
        for k, it in enumerate(self.study.get("interfaces", [])):
            where = f"interfaces[{k}]"
            eq = by_id.get(it.get("equation"))
            if eq is None or eq.kind != "pde":
                I.err(where, f"interfaces apply to pde equations; {it.get('equation')!r} is not one")
                continue
            typ = it.get("type", "perfect")
            if typ not in ("perfect", "contact"):
                I.err(where, f"interface type {typ!r}; use perfect or contact")
                continue
            btw = it.get("between")
            if not (isinstance(btw, list) and len(btw) == 2):
                I.err(where, "between needs two region names")
                continue
            sides = []
            for r in btw:
                try:
                    pt = self.project.region_part(r)
                    faces = self.project.region_faces(r, pt)
                except StudyError as err:
                    I.add(err, where)
                    break
                if pt not in eq.parts:
                    I.err(where, f"region {r!r} is on part {pt!r}, which {eq.id!r} is not solved on")
                    break
                if not faces:
                    I.err(where, f"region {r!r} resolves to no faces after the last rebuild")
                    break
                sides.append((pt, faces))
            if len(sides) != 2:
                continue
            if sides[0][0] == sides[1][0]:
                I.err(where, "an interface joins two different parts")
                continue
            if typ == "perfect":
                continue  # the default; nothing to assemble
            if "expr" not in it:
                I.err(where, "a contact interface needs expr, e.g. h_c*(T_other - T)")
                continue
            self.ifaces.append({"eq": eq, "sides": sides, "text": it["expr"], "where": where})

    @staticmethod
    def _unilateral(p, unknown: str, where: str):
        """An interface flux with min(g, 0) or max(g, 0) of the unknown: one-sided contact. Rewrites p in place
        to __chi*g and returns (kind, g); None for a linear flux. One such term, compared with 0."""
        us = {unknown, f"{unknown}_other"}
        nodes = []
        for side in (p.lhs, p.rhs):
            if side is None:
                continue
            nodes += [n_ for n_ in sp.preorder_traversal(side) if isinstance(n_, (sp.Min, sp.Max))
                      and {x.name for x in n_.free_symbols} & us]
        if not nodes:
            return None
        if len(nodes) > 1:
            raise NotSupported("one-sided contact takes one min(gap, 0) (or max(..., 0)) of the unknown", where=where)
        node = nodes[0]
        rest = [a_ for a_ in node.args if not (a_.is_number and a_ == 0)]
        if len(rest) != 1 or len(node.args) != 2:
            raise NotSupported(f"one-sided contact compares the gap with 0: min(gap, 0), not {node}", where=where)
        g = rest[0]
        chi = sp.Symbol("__chi")
        p.lhs = p.lhs.xreplace({node: chi * g})
        if p.rhs is not None:
            p.rhs = p.rhs.xreplace({node: chi * g})
        p.names = set(p.names) | {"__chi"}
        return ("min" if isinstance(node, sp.Min) else "max", g)

    def _contact_state(self, e, it, c, vm, S, known) -> np.ndarray:
        """Per side-A facet of a one-sided interface: closed (the min/max term is active) from the gap at the
        facet's quadrature points (its mean); the meshes are conformal, so the pair shares the points."""
        from skfem import FacetBasis

        from .post import numeval

        kind, g = it["unilateral"]
        U = S.U[-1]
        e_ = S.asm.basis.elem
        fb = FacetBasis(vm.mesh, e_, facets=c.facets_a, intorder=S.asm.intorder)
        fo = FacetBasis(vm.mesh, e_, facets=c.facets_b, quadrature=fb.quadrature)
        ua, ub = fb.interpolate(U), fo.interpolate(U)
        part = it["sides"][0][0]
        st = self._bc_symtab(it["text"], part, it["where"])
        env = self._env(st, known, None)
        from types import SimpleNamespace

        w = SimpleNamespace(x=fb.global_coordinates().value if hasattr(fb, "global_coordinates") else fb.mapping.F(fb.X))
        fmap = {e.unknown: ua, f"{e.unknown}_other": SimpleNamespace(value=ub.value, grad=ub.grad)}
        G = np.asarray(numeval(g, w, env, fmap, None, fb.normals, 0.0), dtype=float)
        if G.ndim == 0:
            G = np.full(w.x[0].shape, float(G))
        m = G.mean(axis=1)
        sgap = m if kind == "min" else -m          # signed so that < 0 means "the spring acts" (closed)
        closed = sgap < 0
        # the contact pressure on each facet: -flux.n with the spring on (__chi = 1), the facet mean; a report,
        # so that "no tension where closed" is read from the traction itself, not from the bulk stress (which
        # the contact edge's singularity pollutes)
        fx = it.get("flux_expr")
        pres = None
        if fx is not None:
            try:
                env1 = dict(env)
                env1["__chi"] = 1.0
                F = np.asarray(numeval(fx, w, env1, fmap, None, fb.normals, 0.0), dtype=float)
                pres = -(F * fb.normals).sum(axis=0).mean(axis=1)
            except (StudyError, NotSupported, ValueError):
                pres = None
        it["_last_pressure"] = pres
        it["_last_gap"] = sgap
        return closed

    def _iface_lf(self, e, it, side: int, comp, known: dict | None = None):
        """Compile an interface flux for one side: T is this side, T_other the other."""
        part = it["sides"][side][0]
        u = self.base[e.unknown]
        st = self._bc_symtab(it["text"], part, it["where"])
        st[f"{e.unknown}_other"] = Sym(f"{e.unknown}_other", "other", u.unit, u.shape)
        if known is not None:
            st = self._symtab_with(st, known)
        p = self._parse(str(it["text"]), it["where"])
        uni = self._unilateral(p, e.unknown, it["where"])
        if uni is not None and side == 0:
            it["flux_expr"] = p.residual  # the rewritten flux (with __chi), for the contact pressure report
        if uni is not None:
            # one-sided contact: min(g, 0) / max(g, 0) of the unknown becomes __chi*g, __chi the contact state
            # (1 closed, 0 open) as a known field the active-set loop in _solve_pde updates
            it["unilateral"] = uni
            st["__chi"] = Sym("__chi", "field", "", ())
        g = check(p.residual, st, it["where"])
        D = check(e.parsed.lhs if e.parsed.lhs != 0 else e.parsed.rhs, e.symtabs[part], f"equations.{e.id}")
        if g.shape != D.shape or g.d != D.d * LEN:
            raise StudyError(f"interface flux has dimension [{fmt_dim(g.d)}]; it must be [{fmt_dim(D.d * LEN)}] "
                             "(rate into this side per area)", where=it["where"])
        if len(comp.vol.divs) != 1:
            raise NotSupported("an interface condition needs exactly one div() term", where=it["where"])
        return compile_boundary(p.residual, st, e.unknown, it["where"])

    def _interface_faces(self, part: str, faces: list[int], others: list[str]) -> list[int]:
        """Faces of `part` lying entirely on faces of the other parts (touching)."""
        if not others:
            return []
        from .geometry import face_samples

        b = self.project.built(part)
        out = []
        for fi in faces:
            pts = [q for q, _w in face_samples(b.faces[fi], 8)]
            on_other = True
            for q in pts:
                if not any(any(f.distance_to(q) < 1e-7 for f in self.project.built(o).faces) for o in others):
                    on_other = False
                    break
            if on_other:
                out.append(fi)
        return out

    # ================================================================ planning
    def _plan(self):
        I = self.issues
        fields = {n for n, s in self.base.items() if s.role == "field"}
        scalars = {n for n, s in self.base.items() if s.role == "scalar"}
        assigned: dict[str, Eq] = {}
        alg: list[Eq] = []
        pdes = [e for e in self.eqs if e.kind == "pde"]
        pcand = {}
        for e in pdes:
            sf = e.doc.get("solve_for")
            fs = [n for n in e.parsed.names if n in fields]
            if sf is not None:
                if sf not in fields or sf not in fs:
                    I.err(f"equations.{e.id}", f"solve_for {sf!r} is not a field in this equation")
                    continue
                fs = [sf]
            if not fs:
                I.err(f"equations.{e.id}", "a pde must involve a field quantity")
                continue
            pcand[e.id] = fs
        pmatch: dict[str, str] = {}

        def paug(eid, seen):
            for n in pcand[eid]:
                if n in seen:
                    continue
                seen.add(n)
                if n not in pmatch or paug(pmatch[n], seen):
                    pmatch[n] = eid
                    return True
            return False

        for e in pdes:
            if e.id in pcand and not paug(e.id, set()):
                I.err(f"equations.{e.id}", "this pde determines no field that another pde does not already determine; "
                      "add \"solve_for\"")
        byid_p = {e.id: e for e in pdes}
        for n, eid in pmatch.items():
            e = byid_p[eid]
            e.unknown = n
            assigned[n] = e
            fr = self.base[n].region
            frs = sorted(fr) if isinstance(fr, list) else ([self._region_part(fr)] if fr else None)
            if frs and frs != sorted(e.parts):
                I.err(f"equations.{e.id}", f"field {n!r} lives on {fr!r} but the equation is on {e.region!r}")
        for e in self.eqs:
            if e.kind == "pde":
                if getattr(e, "eigen", None) and e.unknown:
                    assigned[e.eigen[0]] = e  # the eigenproblem determines its eigenvalues too
                for n in (getattr(e, "plast", None) or {}).get("outputs", {}).values():
                    if n in self.base:
                        assigned[n] = e  # plasticity outputs come with the displacement
                continue
            if e.kind == "reactor":
                e.unknown = e.outputs[0]
                for n in e.outputs:
                    assigned[n] = e
                continue
            if e.kind == "ode":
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
        for b in self.bcs:
            if b.get("foundation") and "__U__" in str(b.get("text", "")):
                u_ = b["eq"].unknown
                if not u_ or self.base.get(u_, Sym("", "", "")).shape == ():
                    I.err(b["where"], "'foundation' applies to a vector displacement equation")
                    return
                b["text"] = b["text"].replace("__U__", u_)
        # dependency graph -> strongly connected components in solve order
        eqs = [e for e in self.eqs if e.unknown]
        deps = {e.id: set() for e in eqs}
        for e in eqs:
            ns = set(e.parsed.names)
            for b in self.bcs:
                if b["eq"] is e and "text" in b:
                    try:
                        ns |= self._parse(str(b["text"]), b["where"]).names if not self._plain(b["text"]) else set()
                    except StudyError:
                        pass
            for n in ns:
                if n in assigned and assigned[n] is not e:
                    deps[e.id].add(assigned[n].id)
        self.order = [[next(e for e in eqs if e.id == i) for i in comp] for comp in _tarjan(deps)]
        self._lint_gradient_flux()

    def _lint_gradient_flux(self):
        """integral(..grad(T)..n.., R) over a dirichlet face of T's pde: the
        gradient is first order there (1.3% off on the k(T) slab with P1);
        flux(T, R) is the consistent value."""
        dir_regions = {(b["eq"].unknown, b["on"]) for b in self.bcs if b["type"] == "dirichlet"}
        for e in self.eqs:
            for node in find_ops(e.parsed.residual, "integral"):
                inner, rkey = node.args
                rname = e.parsed.regions.get(getattr(rkey, "name", ""), "")
                if not inner.has(sp.Symbol("n")):
                    continue
                for g in find_ops(inner, "grad"):
                    f = g.args[0]
                    if isinstance(f, sp.Symbol) and (f.name, rname) in dir_regions:
                        self.issues.warn(f"equations.{e.id}",
                                         f"integral of grad({f.name}).n over the dirichlet region {rname!r} reads the "
                                         f"flux from the gradient (first order); flux({f.name}, {rname}) is the "
                                         "consistent value")

    def _scope(self):
        I = self.issues
        for comp in self.order:
            kinds = {e.kind for e in comp}
            if "pde" in kinds and len(comp) > 1:
                # two-way coupling: Picard iteration (section 25); not for ode/reactor/eigen loops
                bad = [e.id for e in comp if e.kind not in ("pde", "algebraic") or getattr(e, "eigen", None)]
                if bad:
                    I.err(f"equations.{comp[0].id}", f"a loop through {bad} cannot be iterated (only pde and "
                          "algebraic equations)", kind="not_supported")
            if "ode" in kinds and "algebraic" in kinds:
                pass  # handled by symbolic elimination; failures surface at solve
        # compile every PDE symbolically now: scope errors belong to validate
        for e in self.eqs:
            if e.kind != "pde" or not e.unknown:
                continue
            try:
                comps = {pt: compile_pde(e.parsed.residual, e.symtabs[pt], e.unknown, f"equations.{e.id}")
                         for pt in e.parts}
            except StudyError as err:
                I.add(err, f"equations.{e.id}")
                continue
            comp = comps[e.parts[0]]
            e.compiled = comp
            for it in [x for x in self.ifaces if x["eq"] is e]:
                try:
                    it["lf"] = [self._iface_lf(e, it, side, comps[it["sides"][side][0]]) for side in (0, 1)]
                except StudyError as err:
                    I.add(err, it["where"])
            self._check_bcs(e, comp)
            if getattr(e, "eigen", None):
                if comp.has_dt:
                    I.err(f"equations.{e.id}", "an eigen equation has no dt(); write the steady operator",
                          kind="not_supported")
                try:
                    fem.split_eigen(comp, sp.Symbol(e.eigen[0]))
                except StudyError as err:
                    I.add(err, f"equations.{e.id}")
                if any(b["type"] == "rigid" for b in self.bcs if b["eq"] is e):
                    I.err(f"equations.{e.id}", "'rigid' is not allowed on an eigenproblem (rigid modes come out near 0)")
            if comp.has_dt and not self.study.get("time"):
                I.err(f"equations.{e.id}", "equation has dt() but the study has no time block")
            if comp.has_dt and self.quantities[e.unknown].get("initial") is None:
                I.err(f"quantities.{e.unknown}", f"{e.unknown!r} is transient and needs 'initial'")
        for comp in self.order:
            if len(comp) > 1 and any(e.kind == "pde" for e in comp):
                tr = [e.id for e in comp if getattr(e, "compiled", None) is not None and e.compiled.has_dt]
                if tr:
                    # within-step Picard: PDE members only (a time-varying scalar cannot feed a PDE yet)
                    loop = [e.id for e in comp]
                    for e in comp:
                        why = None
                        if e.kind != "pde":
                            why = f"{e.kind} equation {e.id!r} inside a loop through transient PDEs {loop}"
                        elif getattr(e, "eigen", None):
                            why = f"eigenproblem {e.id!r} inside a transient loop"
                        elif getattr(self.base.get(e.unknown), "space", "h1") != "h1":
                            why = f"H(curl) field {e.unknown!r} inside a transient loop"
                        elif e.doc.get("at"):
                            why = f"'at' on {e.id!r} inside a transient loop (it is solved at every step)"
                        if why:
                            I.err(f"equations.{e.id}", f"{why}: not_supported in v0", kind="not_supported")
        tb = self.study.get("time")
        if tb is not None:
            try:
                pairs = _time_pairs(tb)
            except StudyError as err:
                I.err(err.where or "time", str(err))
                pairs = []
            t0, prev = 0.0, None
            for k, (t1, dt) in enumerate(pairs):
                if prev is not None and dt > 20 * prev:
                    I.warn(f"time.segments[{k}]", f"step jumps {prev:.4g} s -> {dt:.4g} s = {dt / prev:.0f}x; "
                                                  "add an intermediate segment (the first steps after a change "
                                                  "are where the transient is fastest)")
                t0, prev = t1, dt
        sc = self.study.get("solver", {}) or {}
        if isinstance(sc, dict):
            # exo-trial M27: "method": "direct" validated and was ignored (the same silent class as time.dt)
            bad = sorted(set(sc) - SOLVER_KEYS)
            if bad:
                I.err("solver", f"unknown solver field(s) {', '.join(bad)}; solver takes "
                                f"{', '.join(sorted(SOLVER_KEYS))}")
            m_ = sc.get("method", "auto")
            from . import solver as _LS

            if m_ not in _LS.METHODS:
                I.err("solver.method", f"solver.method is {', '.join(_LS.METHODS)}, not {m_!r}")
            self._refine_bands(I)
        ts = sc.get("time_scheme")
        if ts is not None and ts not in ("be", "bdf2"):
            I.err("solver.time_scheme", f"time_scheme must be be or bdf2, not {ts!r}")
        elif ts == "bdf2" and float(sc.get("theta", 1.0)) != 1.0:
            I.err("solver.time_scheme", "time_scheme bdf2 and theta are different schemes; set one")
        self._mesh_groups()

    def _mesh_groups(self):
        """PDEs coupled through fields share one mesh over the union of their
        parts; each assembles on its own parts (a field is zero elsewhere)."""
        pdes = [e for e in self.eqs if e.kind == "pde" and e.unknown]
        by_field = {e.unknown: e for e in pdes}
        parent = {e.id: e.id for e in pdes}

        def find(x):
            while parent[x] != x:
                parent[x] = parent[parent[x]]
                x = parent[x]
            return x

        for e in pdes:
            for n in e.parsed.names:
                if n in by_field and n != e.unknown:
                    parent[find(e.id)] = find(by_field[n].id)
        groups: dict[str, set] = {}
        for e in pdes:
            groups.setdefault(find(e.id), set()).update(e.parts)
        for e in pdes:
            for n in sorted(e.parsed.names):
                if n in by_field and n != e.unknown:
                    outside = sorted(set(e.parts) - set(by_field[n].parts))
                    if outside:
                        self.issues.warn(f"equations.{e.id}",
                                         f"field {n!r} lives on {sorted(by_field[n].parts)}; in {e.id!r} it is taken as "
                                         f"zero (value and gradient) on {outside}")
        for e in pdes:
            e.mesh_parts = sorted(groups[find(e.id)])
            if [x for x in self.ifaces if x["eq"] is e] and e.mesh_parts != sorted(e.parts):
                self.issues.err(f"equations.{e.id}", "a contact interface in an equation coupled to fields on other "
                                "parts", kind="not_supported")

    def _check_bcs(self, e: Eq, comp):
        I = self.issues
        u = self.base[e.unknown]
        divs = find_ops(e.parsed.residual, "div") + find_ops(e.parsed.residual, "laplacian")
        for b in [b for b in self.bcs if b["eq"] is e]:
            if b["type"] in ("natural", "rigid", "strap"):
                continue
            where = b["where"]
            txt = b["text"]
            st = self._bc_symtab(txt, b["part"], where)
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
                D = check(e.parsed.lhs if e.parsed.lhs != 0 else e.parsed.rhs, e.symtabs[b["part"]], f"equations.{e.id}")
                want_d = D.d * LEN
                want_shape = D.shape
                p = self._parse(str(txt), where)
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
        except NameError:
            raise  # a bug, never a fallback (silent-except audit, F14)
        except Exception:
            vec = None
        if vec is not None:
            arr, u = vec
            if not np.any(arr):  # [0, 0, 0]: zero of any dimension, like a bare 0
                return LF.known(_zero(want_shape))
            if dim(u) != want_dim:
                raise StudyError(f"value has dimension [{fmt_dim(dim(u))}], expected [{fmt_dim(want_dim)}]", where=where)
            a = np.empty((3,), dtype=object)
            a[:] = [sp.Float(v) for v in arr]
            return LF.known(a)
        if self._plain(txt):
            q = quantity(txt)
            if q.dimensionality != want_dim:
                raise StudyError(f"value {txt!r} has dimension [{fmt_dim(q.dimensionality)}], expected [{fmt_dim(want_dim)}]",
                                 where=where)
            v = sp.Float(float(q.to_base_units().magnitude))
            return LF.known(_full(want_shape, v))
        p = self._parse(str(txt), where)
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
        from . import solver as _LS

        old = _LS.METHOD
        _LS.METHOD = ((self.study.get("solver") or {}).get("method") or "auto") \
            if isinstance(self.study.get("solver"), dict) else "auto"
        beat = _Heartbeat(progress) if progress is not None else None
        try:
            return self._solve(beat.emit if beat else None)
        finally:
            if beat:
                beat.stop()
            _LS.METHOD = old

    def _solve(self, progress: Callable[[float, str], None] | None = None) -> dict:
        v = self.validate()
        if not v["valid"]:
            # exo-trial M22: a sweep's points all failed "study is invalid" with no reason; say which errors
            errs = v["errors"]
            every = "; ".join(f"{e_.get('where')}: {e_.get('message')}" for e_ in errs[:5])
            more = f" (and {len(errs) - 5} more)" if len(errs) > 5 else ""
            raise StudyError(f"study is invalid ({len(errs)} error{'s' if len(errs) != 1 else ''}): {every}{more}",
                             "validation")
        prog = progress or (lambda f, m: None)
        self._memory_gate(prog)
        checks_req = list(self.study.get("checks", []))
        t0 = _time.time()
        from . import solver as LS

        LS.set_baseline()
        sampler = _RssSampler()
        sampler.start()
        base = self.last_run = self._run(1.0, lambda f, m: prog(0.05 + 0.55 * f if "mesh_convergence" in checks_req else 0.05 + 0.85 * f, m))
        # what the base solve really cost (plastic histories, stored steps, temporaries): the refined
        # re-solve is sized from this as well as from the linear solver's estimate
        self._base_growth = max(0, int(sampler.peak - sampler.start_rss))
        checks = list(self._interp_checks(base)) + self._bound_checks(base)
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
                refine, why = self._refine_factor(base)
                if refine is None:
                    checks.append({"name": c, "status": "not_run", "detail": why})
                    continue
                prog(0.62, f"mesh_convergence: re-solving on a mesh refined {refine:.2f}x")
                try:
                    fs = _RssSampler()
                    fs.start()
                    try:
                        fine = self._run(refine, lambda f, m: prog(0.62 + 0.33 * f, "refined: " + m))
                    finally:
                        fs.stop()
                    self._refined_resources = {
                        "refine_factor": round(refine, 3), "peak_rss": int(fs.peak),
                        "per_equation": [{"equation": i["eq"].id, "elements": int(i["nelem"]),
                                          **i["sol"].asm.slog.as_dict()} for i in fine["pde"]]}
                    cc = self._convergence(base, fine)
                    if why:
                        cc["detail"] += f"; {why}"
                    checks.append(cc)
                except (StudyError, MemoryError) as err:
                    if isinstance(err, StudyError) and err.kind != "budget":
                        checks.append({"name": c, "status": "fail", "detail": f"refined solve failed: {err}"})
                        continue
                    # exo-trial M30: the refined re-solve ran out of memory (numpy's MemoryError, which this
                    # did not catch, so the whole study failed and its good base result was lost). Compare
                    # against a COARSER mesh instead: it fits wherever the base did, and the coarse-vs-base
                    # difference over-estimates the base's error, so the check stays conservative.
                    checks.append(self._coarser_convergence(base, prog, f"{type(err).__name__}: {err}"))
            elif c == "time_convergence":
                checks.append(self._time_convergence(base, prog))
            else:
                checks.append({"name": c, "status": "not_run", "detail": f"unknown check {c!r}"})
        checks += self._requirement_checks(base)
        status = "failed_checks" if any(c["status"] == "fail" for c in checks) else "ok"
        pe = base.get("post_errors") or []
        if pe:
            status = "error"
        res = self._results(base, checks, status)
        if pe:
            # the solve's fields and the outputs that did evaluate are kept; the error names the rest
            res["error"] = {"kind": pe[0]["kind"], "where": pe[0]["where"],
                            "message": "; ".join(x["message"] for x in pe)
                            + " (the fields and the other outputs are in this result)"}
            res["not_computed"] = [{"name": q, "reason": x["why"]} for x in pe for q in x["quantities"]]
        # keep what _results put there (topology's own warnings, topology_unverified): an assignment here dropped
        # them from every result until 2026-12-08
        res["warnings"] = list(v["warnings"]) + self._mesh_quality_warnings(base) + list(res.get("warnings") or [])
        res["solve_seconds"] = round(_time.time() - t0, 3)
        res["checks_version"] = CHECKS_VERSION
        res["engine_rev"] = engine_rev()
        sampler.stop()
        per = [{"equation": i["eq"].id, "elements": int(i["nelem"]), **i["sol"].asm.slog.as_dict(),
                **({"memory_gate": i["eq"].gate} if getattr(i["eq"], "gate", None) else {}),
                **({"gauge_eps": i["sol"].asm.gauge_eps} if getattr(i["sol"].asm, "gauge_eps", None) else {}),
                **({"contact": i["contact"], "contact_state": self._contact_summary(i)} if i.get("contact") else {})}
               for i in base["pde"]]
        res["resources"] = {
            "peak_rss": int(sampler.peak), "peak_rss_over_start": int(max(0, sampler.peak - sampler.start_rss)),
            "budget": int(LS.budget()),
            "method": "; ".join(sorted({p_["method"] for p_ in per if p_.get("method")})) or "none (no PDE)",
            "dofs": max([p_["dofs"] for p_ in per] or [0]),
            "elements": max([p_["elements"] for p_ in per] or [0]),
            "wall_s": res["solve_seconds"], "per_equation": per}
        if getattr(self, "_refined_resources", None):
            res["resources"]["refined"] = self._refined_resources
        bands_ = [{"near": r_["near"], "size_m": r_["size_m"], "within_m": r_["within_m"], "faces": r_["faces"],
                   "elements": r_["elements"], "mean_edge_m": r_["mean_edge_m"],
                   **({"unmatched_faces": r_["unmatched_faces"]} if r_.get("unmatched_faces") else {})}
                  for vm_ in {id(i["vm"]): i["vm"] for i in base["pde"] if i.get("vm") is not None}.values()
                  for r_ in getattr(vm_, "bands", []) or []]
        if bands_:
            res["resources"]["refine"] = bands_
        prog(1.0, status)
        return res

    def _mesh_quality_warnings(self, base) -> list[dict]:
        """A mesh whose worst element is under mesh.QUALITY_WARN says so, with where it is; when the part has sliver
        faces (geometry's "_slivers" warning) within a few element sizes of it, they are named as the likely cause
        (manager-18: "worst element 8.5e-5 at the sliver faces e14.top ..." rather than a bare number)."""
        from .mesh import QUALITY_WARN

        out, seen = [], set()
        for i in base.get("pde", []):
            vm = i.get("vm")
            qv = getattr(vm, "quality", None)
            if not qv or qv["worst"] >= QUALITY_WARN or id(vm) in seen:
                continue
            seen.add(id(vm))
            where = ""
            cause = ""
            if qv.get("near"):
                pt, fi = qv["near"]
                try:
                    b = self.project.built(pt)
                    where = f" in part {pt!r} next to face {b.refs[fi]}"
                    sl = (b.warnings or {}).get("_slivers")
                    if sl:
                        cpt = np.asarray(qv["at"])
                        close = [r for f_, r in zip(b.faces, b.refs) if r in sl["faces"] and f_.area < 1e-9
                                 and np.linalg.norm(np.asarray([f_.center().X, f_.center().Y, f_.center().Z]) - cpt)
                                 < 3 * vm.size]
                        if close:
                            cause = (f", at the sliver faces {', '.join(dict.fromkeys(close))} (see the part's "
                                     "sliver warning): results there are unreliable")
                except NameError:
                    raise
                except Exception:
                    pass
            out.append({"where": f"equations.{i['eq'].id}.mesh",
                        "message": f"worst mesh element quality {qv['worst']:.2g} (1 = regular){where}{cause}; "
                                   f"{qv['under_0.05']} elements under 0.05"})
        return out

    def _mesh(self, parts, refine: float):
        from .mesh import mesh_parts

        parts = tuple(sorted([parts] if isinstance(parts, str) else parts))
        key = (parts, refine)
        if key not in self._meshes:
            sol_cfg = self.study.get("solver", {})
            size = si(sol_cfg["mesh_size"], expect="m") if sol_cfg.get("mesh_size") else None
            if size is None:
                size = self._default_mesh_size(parts)["h"]
            try:
                bands = [dict(b_, faces=[f_ for f_ in b_["faces"] if f_[0] in parts])
                         for b_ in self._refine_bands()]
                bands = [b_ for b_ in bands if b_["faces"]]
                self._meshes[key] = mesh_parts([self.project.built(p_) for p_ in parts], size, refine, bands or None)
                for b_, r_ in zip(bands, self._meshes[key].bands):
                    r_.update(near=b_["near"], size_m=b_["size"] / refine, within_m=b_["within"],
                              faces=len(b_["faces"]))
                    if r_.get("unmatched_faces"):
                        self.issues.warn(f"solver.refine[{b_['index']}]",
                                         f"the band near {b_['label']} found no mesh surface for "
                                         f"{', '.join(r_['unmatched_faces'])}: not refined there")
                if getattr(self._meshes[key], "note", ""):
                    # how the mesh had to be made (M23: curvature sizing off) reaches the user, once per mesh
                    self.issues.warn(f"mesh {', '.join(parts)}", self._meshes[key].note)
            except MemoryError as err:
                raise StudyError(f"{err}: over the memory budget; use a coarser mesh_size", "budget") from err
            except Exception as err:
                raise StudyError(f"meshing {', '.join(parts)} failed: {err}", "solver") from err
        return self._meshes[key]

    def _refine_bands(self, I=None) -> list[dict]:
        """solver.refine (contract r89) resolved: [{index, near: [names], label, faces: [(part, face)], size, within}].
        near is a region name, a part name (every face of it) or {part, select}; one or a list. With an Issues
        object the problems are reported (validate); without, bands that do not resolve are simply left out."""
        raw = (self.study.get("solver", {}) or {}).get("refine")
        if raw is None:
            return []
        if not isinstance(raw, list):
            if I is not None:
                I.err("solver.refine", "solver.refine is a list of bands {near, size, within}")
            return []
        out = []
        for k, b in enumerate(raw):
            w = f"solver.refine[{k}]"
            if not isinstance(b, dict) or set(b) - {"near", "size", "within"} or not {"near", "size", "within"} <= set(b):
                if I is not None:
                    I.err(w, "a refinement band is {near, size, within}: near names faces (a region, a part, or "
                             "{part, select}), size is the element size there, within the band's thickness")
                continue
            try:
                size = si(b["size"], expect="m")
                within = si(b["within"], expect="m")
            except Exception as err:
                if I is not None:
                    I.err(w, f"size and within are lengths: {err}")
                continue
            bad = False
            if not size > 0:
                bad = True
                if I is not None:
                    I.err(f"{w}.size", f"size must be > 0, not {b['size']!r}")
            if not within > 0:
                bad = True
                if I is not None:
                    I.err(f"{w}.within", f"within must be > 0, not {b['within']!r}")
            near = b["near"] if isinstance(b["near"], list) else [b["near"]]
            faces, names = [], []
            for n in near:
                try:
                    if isinstance(n, dict):
                        pt, sel = n.get("part"), n.get("select")
                        if not (isinstance(pt, str) and isinstance(sel, str)):
                            raise StudyError("a {part, select} reference needs both, as strings")
                        from . import geometry as G
                        idx = G.select_faces(self.project.built(pt), sel)
                        nm = f"{pt}:{sel}"
                    else:
                        pt = self.project.region_part(str(n))
                        idx = self.project.region_faces(str(n))
                        nm = str(n)
                except NameError:
                    raise
                except Exception as err:
                    bad = True
                    if I is not None:
                        I.err(f"{w}.near", f"{n!r} names no faces: {err}")
                    continue
                if not idx:
                    bad = True
                    if I is not None:
                        I.err(f"{w}.near", f"{n!r} selects no face (an empty region cannot be refined)")
                    continue
                names.append(nm)
                faces += [(pt, int(i)) for i in idx]
            if bad or not faces:
                continue
            out.append({"index": k, "near": names, "label": ", ".join(names),
                        "faces": sorted(set(faces)), "size": float(size), "within": float(within)})
        if I is not None:
            self._band_checks(I, out)
        return out

    def _band_volumes(self, band: dict, parts) -> dict:
        """Estimated volumes of a band on `parts` (m3): the band and its transition (the next `within`, at the mean
        of size and mesh size), each capped by what is left of the parts' volume.

        The band is face area x within plus its spill past the face set's outer edges (edges no second band face
        shares). The spill per unit edge length is the part of a disc of radius within that lies in the material
        beyond the face: (90 + beta)/360 of it, where beta is how far the neighbouring face rises above the band
        face's plane at the edge. So a convex 90 deg edge spills nothing (a box's top face: the material ends), a
        flat continuation a quarter disc, a concave 90 deg edge half a disc. The transition's spill is the ring
        from within to 2 x within at the same share.

        Measured: on trial2's R5 corner (739 mm2 of small fillet faces with 269 mm of outer edge, within 3 mm)
        validate said 27k elements without the spill for a mesh of 39k."""
        area, vol, spill = 0.0, 0.0, 0.0
        for p_ in parts:
            b = self.project.built(p_)
            if b.shape is None:
                continue
            vol += float(b.shape.volume)
            fs = [f_ for pt, f_ in band["faces"] if pt == p_ and f_ < len(b.faces)]
            area += sum(float(b.faces[f_].area) for f_ in fs)
            spill += self._edge_spill(b, set(fs))
        w_ = band["within"]
        v_band = min(area * w_ + spill * w_ ** 2, vol)
        v_tr = min(area * w_ + 3 * spill * w_ ** 2, vol - v_band)
        return {"band": v_band, "transition": v_tr, "volume": vol}

    @staticmethod
    def _edge_spill(b, fs: set) -> float:
        """Sum over the face set's outer edges of length x (90 + beta)/360 x pi (multiply by within^2 for a volume);
        see _band_volumes."""
        def key(e_):
            c_ = e_.center()
            return (round(c_.X * 1e6), round(c_.Y * 1e6), round(c_.Z * 1e6), round(e_.length * 1e6))

        emap = getattr(b, "_edge_faces", None)
        if emap is None:
            emap = {}
            for i_, f_ in enumerate(b.faces):
                for e_ in f_.edges():
                    emap.setdefault(key(e_), []).append((i_, e_))
            try:
                b._edge_faces = emap
            except Exception:  # noqa: BLE001 - recompute next time
                pass
        out = 0.0
        for k_, lst in emap.items():
            mine = [(i_, e_) for i_, e_ in lst if i_ in fs]
            if len(mine) != 1:
                continue  # inner edge of the set (or not on it)
            others = [(i_, e_) for i_, e_ in lst if i_ not in fs]
            fi, e_ = mine[0]
            share = 0.25  # no neighbour found: a flat continuation
            if others:
                try:
                    c_ = e_.center()
                    n1 = b.faces[fi].normal_at(c_)
                    n2 = b.faces[others[0][0]].normal_at(c_)
                    t_ = e_.tangent_at(0.5)
                    m2 = n2.cross(t_)
                    m2 = m2 * (1.0 / max(m2.length, 1e-300))
                    eps = 1e-4 * max(e_.length, 1e-3)
                    # the side of the edge the neighbour face lies on
                    if b.faces[others[0][0]].distance_to(c_ + m2 * eps) > b.faces[others[0][0]].distance_to(c_ - m2 * eps):
                        m2 = m2 * -1.0
                    beta = math.degrees(math.asin(max(-1.0, min(1.0, float(m2.dot(n1))))))
                    share = max(0.0, (90.0 + beta) / 360.0)
                except Exception:  # noqa: BLE001 - odd geometry: the flat share
                    share = 0.25
            out += float(e_.length) * share * math.pi
        return out

    def _band_checks(self, I, bands):
        """validate's warnings on bands: size not below mesh_size; a band covering more than half its parts'
        volume (by volume, which drives the element count, not by surface share: anvil-ba, manager-18)."""
        sc = self.study.get("solver", {}) or {}
        try:
            h = si(sc["mesh_size"], expect="m") if sc.get("mesh_size") else None
        except Exception:
            h = None
        for b_ in bands:
            w = f"solver.refine[{b_['index']}]"
            if h is not None and b_["size"] >= h:
                I.warn(f"{w}.size", f"the band near {b_['label']} has size {b_['size'] * 1e3:.3g} mm, not below "
                                    f"mesh_size {h * 1e3:.3g} mm: it refines nothing")
            parts = sorted({pt for pt, _ in b_["faces"]})
            try:
                v = self._band_volumes(b_, parts)
            except NameError:
                raise
            except Exception:
                continue
            if v["volume"] > 0 and v["band"] / v["volume"] > 0.5:
                I.warn(w, f"the band near {b_['label']} covers {100 * v['band'] / v['volume']:.0f} % of "
                          f"{', '.join(parts)} by volume: close to refining it all (a smaller mesh_size does "
                          "the same more simply)")

    def _band_split(self, parts, h: float, thin: float | None) -> list[dict]:
        """The pre-mesh element estimate split into its contributors: each band at its size, its transition at
        the mean size, and the interior at mesh_size (with the thin-wall factor), largest first."""
        rows, used = [], 0.0
        vol = None
        for b_ in self._refine_bands():
            ps = [p_ for p_ in parts if any(pt == p_ for pt, _ in b_["faces"])]
            if not ps:
                continue
            v = self._band_volumes(dict(b_, faces=[f_ for f_ in b_["faces"] if f_[0] in parts]), list(parts))
            vol = v["volume"]
            hm = (b_["size"] + h) / 2
            rows.append({"what": f"the band near {b_['label']} at {b_['size'] * 1e3:.3g} mm",
                         "elements": v["band"] / (self._TET_PER_H3 * b_["size"] ** 3)
                         + v["transition"] / (self._TET_PER_H3 * hm ** 3)})
            used += v["band"] + v["transition"]
        if not rows:
            return []
        if vol is None:
            return []
        rest = max(vol - used, 0.0)
        n_int = rest / (self._TET_PER_H3 * h ** 3) * (h / thin if thin and thin < h else 1.0)
        rows.append({"what": f"the interior at mesh_size {h * 1e3:.3g} mm", "elements": n_int})
        return sorted(rows, key=lambda r: -r["elements"])

    # elements per unit of V/h^3 for gmsh tets (measured: 6972 tets for 68676 mm3 at h = 4 mm -> 0.154)
    _TET_PER_H3 = 0.15
    _DEFAULT_ELEMENT_CAP = 30000

    def _default_mesh_size(self, parts) -> dict:
        """Default sizing that follows the geometry (beginner review: a welded flat-bar bracket ran at
        2.9 GB): about one element through the thinnest member (P2 bends accurately with one), clamped
        to diag/60..diag/15, then coarsened to stay under an element cap."""
        from . import geometry as G

        vols, diag, tmin = 0.0, 0.0, None
        for p_ in parts:
            b = self.project.built(p_)
            if b.shape is None:
                continue
            vols += float(b.shape.volume)
            bb = b.shape.bounding_box()
            diag = max(diag, (bb.max - bb.min).length)
            w = G.min_wall_estimate(b, n=800)
            if w["min_wall"] is not None:
                tmin = w["min_wall"] if tmin is None else min(tmin, w["min_wall"])
        if diag <= 0:
            return {"h": None, "elements": 0, "thinnest": None}
        h = tmin if tmin else diag / 15.0
        h = min(max(h, diag / 60.0), diag / 15.0)
        est = vols / (self._TET_PER_H3 * h ** 3)
        if est > self._DEFAULT_ELEMENT_CAP:
            h = (vols / (self._TET_PER_H3 * self._DEFAULT_ELEMENT_CAP)) ** (1.0 / 3.0)
            est = self._DEFAULT_ELEMENT_CAP
        return {"h": h, "elements": int(est), "thinnest": tmin, "volume": vols}

    def _contact_warnings(self):
        """A multi-part PDE whose parts form groups that do not touch: nothing passes between the groups
        (a clockwise board outline once left every component floating 1.6 mm above the board, and the
        heat study still passed its energy balance). Equations may say "disconnected_ok": true."""
        for e in self.eqs:
            parts = list(getattr(e, "parts", None) or [])
            if e.kind != "pde" or len(parts) < 2:
                continue
            raw = next((x for x in self.study.get("equations", []) if x.get("id") == e.id), {})
            if raw.get("disconnected_ok"):
                continue
            shapes = {}
            for pid in parts:
                b = self.project.built(pid)
                if b.shape is not None:
                    shapes[pid] = b.shape
            ids = list(shapes)
            parent = {i: i for i in ids}

            def find(x):
                while parent[x] != x:
                    parent[x] = parent[parent[x]]
                    x = parent[x]
                return x
            for i, a in enumerate(ids):
                ba = shapes[a].bounding_box()
                for b_ in ids[i + 1:]:
                    if find(a) == find(b_):
                        continue
                    bb = shapes[b_].bounding_box()
                    gap = max(ba.min.X - bb.max.X, bb.min.X - ba.max.X, ba.min.Y - bb.max.Y,
                              bb.min.Y - ba.max.Y, ba.min.Z - bb.max.Z, bb.min.Z - ba.max.Z)
                    if gap > 1e-7:
                        continue  # boxes apart: certainly no contact, skip the exact distance
                    if shapes[a].distance_to(shapes[b_]) <= 1e-7:
                        parent[find(a)] = find(b_)
            groups = {}
            for i in ids:
                groups.setdefault(find(i), []).append(i)
            if len(groups) > 1:
                gl = sorted((sorted(g) for g in groups.values()), key=len, reverse=True)
                self.issues.warn(f"equations.{e.id}",
                                 "parts form " + str(len(gl)) + " groups with no contact between them: "
                                 + "; ".join(", ".join(g) for g in gl)
                                 + ". Heat and stress cannot pass between groups. Check placement (e.g. a "
                                   "part floating above another), or set \"disconnected_ok\": true if "
                                   "intended")

    # the pre-mesh gate refuses only above this x the budget. Its element count is a volume estimate that runs 1.3-1.4x
    # high, and the post-mesh gate re-checks on the real count (and since r92 runs within 1.5x under the cap). At 1.5 it
    # refused trial2's 4 mm half-sole at 1.65x (49,531 estimated elements; 36,735 real, ~1.03x after meshing)
    PREMESH_SLACK = 2.0

    def _memory_gate(self, prog):
        """Before any meshing: each field equation's estimated memory (validate's cost model: elements from
        the volume and mesh size, unknowns, the cheaper of the direct and AMG solve) against the FIXED budget.
        Over it, refuse with the numbers and a mesh_size that fits, instead of growing until the cap or the OOM
        killer stops it (trial2, 2026-11-26: an Ask shell FEA grew to 3.0 GB). Less free memory than the
        estimate right now is a warning, never a refusal (the same study must not pass or fail with the
        machine's load). The estimate is reported as progress either way."""
        from . import solver as LS

        budget = LS.budget()
        avail = budget  # the FIXED budget (manager-18): live usage is the solver's own check, later
        for e in self.eqs:
            cost = getattr(e, "cost", None)
            if not cost:
                continue
            mem, nel = cost["memory_bytes"], cost["elements"]
            h = cost.get("mesh_size_m")
            where = f"{h * 1e3:.3g} mm, " if h else ""
            prog(0.0, f"{e.id}: meshing at {where}~{nel // 1000}k elements, ~{mem / 2**30:.2f} GiB estimated "
                      f"({LS.budget_text()}; {LS.PEAK_NOTE})")
            note = LS.low_memory_note(mem)
            if note and mem <= avail:
                self.issues.warn(f"equations.{e.id}", note)
                prog(0.0, f"{e.id}: {note}")
            # the pre-mesh count is a volume formula: 1.3-1.4x high on solids and non-thin shells (trial2's
            # shell at 3.2 mm: 17,377 estimated, 12,380 meshed), so refusing on it turned away a mesh that fit.
            # Meshing takes about a second: only a clearly hopeless estimate (> PREMESH_SLACK x the budget) is
            # refused here; otherwise mesh, and the post-mesh gate decides on the real element count
            if mem > avail and min(mem, cost.get("solid_memory_bytes", mem)) <= self.PREMESH_SLACK * avail:
                prog(0.0, f"{e.id}: the estimate (~{mem / 2**30:.2f} GiB) is near the budget; meshing to count "
                          "the elements")
                continue
            if mem > avail:
                # the solver's own formula and wording (_budget_message): unknowns ~ h^-3, the denominator
                # floored at 5 % of the budget so a nearly spent budget does not suggest an absurd size
                room = max(avail - LS.PEAK_FIXED, 0.05 * budget, 1.0)
                p_ = 0.5 if cost.get("thin") else 1 / 3
                fit = (f"; a mesh_size of {h * (max(mem - LS.PEAK_FIXED, 1) / room) ** p_ * 1.05 * 1e3:.3g} mm "
                       "or coarser would fit") if h else ""
                if cost.get("split"):
                    fit = "; " + _split_text(cost["split"])
                raise StudyError(f"{e.id}: this mesh needs ~{mem / 2**30:.2f} GiB ({nel // 1000}k elements, "
                                 f"{cost['unknowns'] // 1000}k unknowns; {LS.PEAK_NOTE}), over the memory "
                                 f"{LS.budget_text()}{fit} (or set ANVIL_MEM_BUDGET)",
                                 "budget")

    def _mesh_gate(self, e: Eq, vm, prog):
        """After meshing, before assembly: the same peak model on the REAL element count (validate's count is
        a volume estimate, 1.8x low on trial2's thin tube). Over the budget: refuse with the numbers."""
        from . import solver as LS

        cost = getattr(e, "cost", None) or {}
        nel = int(sum(len(vm.part_tets[pt]) for pt in e.parts if pt in vm.part_tets)) or int(vm.mesh.nelements)
        vec = self.base.get(e.unknown) is not None and self.base[e.unknown].shape == (3,)
        order = int(cost.get("order") or (self.study.get("solver", {}) or {}).get("order", 2 if vec else 1))
        hc = getattr(self.base.get(e.unknown), "space", "h1") == "hcurl"
        pk = LS.peak_estimate(nel, order, vec, _is_plastic(e), hcurl=hc, topology=_is_topology(e))
        budget = LS.budget()
        prog(0.0, f"{e.id}: {nel // 1000}k elements meshed, ~{pk['bytes'] / 2**30:.2f} GiB expected "
                  f"({LS.budget_text()}; {LS.PEAK_NOTE})")
        e.gate = {"estimate_bytes": int(pk["bytes"]), "budget_bytes": int(budget), "decision": "run"}
        if budget < pk["bytes"] <= LS.TRY_GATE_RATIO * budget and LS._rlimited():
            # over the estimate, but the estimate is an upper bound (trial2's 4 mm half-sole: 2.79 GiB estimated,
            # 2.28 measured, refused at 2.78 GiB of room). Inside a solve child the run proceeds under RLIMIT_AS
            # (= start VSZ + budget, within the cgroup's room): a real overrun is a clean "hit the memory cap" in
            # the child, never a cgroup OOM kill (manager-18). The honest estimate stays in the message.
            e.gate["decision"] = "run under the memory cap"
            prog(0.0, f"{e.id}: ~{pk['bytes'] / 2**30:.2f} GiB estimated, over the {budget / 2**30:.2f} GiB budget by "
                      f"{(pk['bytes'] / budget - 1) * 100:.0f} %; running under the memory cap (the estimate is an "
                      "upper bound; an overrun stops the solve cleanly)")
            return
        if pk["bytes"] > budget:
            e.gate["decision"] = "refused"
            h = cost.get("mesh_size_m")
            p_ = 0.5 if cost.get("thin") else 1 / 3  # thin walls: elements grow with h^-2, solids h^-3
            room = max(budget - LS.PEAK_FIXED, 0.05 * budget)
            fit = (f"; a mesh_size of {h * ((pk['bytes'] - LS.PEAK_FIXED) / room) ** p_ * 1.05 * 1e3:.3g} mm "
                   "or coarser would fit") if h else ""
            if getattr(vm, "bands", None):  # as meshed: each band's own elements, the rest is the interior
                rows = [{"what": f"the band near {', '.join(r_['near'])} at {r_['size_m'] * 1e3:.3g} mm",
                         "elements": r_["elements"]} for r_ in vm.bands]
                rows.append({"what": f"the rest at mesh_size {h * 1e3:.3g} mm" if h else "the rest",
                             "elements": max(nel - sum(r_["elements"] for r_ in rows), 0)})
                for r_ in rows:
                    r_["memory_bytes"] = int(pk["bytes"] * r_["elements"] / max(nel, 1))
                fit = "; " + _split_text(sorted(rows, key=lambda r: -r["elements"]))
            raise StudyError(f"{e.id}: the mesh has {nel // 1000}k elements and needs ~{pk['bytes'] / 2**30:.2f} "
                             f"GiB ({LS.PEAK_NOTE}), over the memory {LS.budget_text()}{fit} "
                             "(or set ANVIL_MEM_BUDGET)", "budget")

    def _cost_warnings(self):
        """Validate-time cost estimate per PDE (elements, unknowns, memory); warns when an explicit
        mesh_size implies a heavy model, with the thinnest member and a suggested size."""
        from . import solver as LS

        sol_cfg = self.study.get("solver", {}) or {}
        explicit = sol_cfg.get("mesh_size")
        checks = set(self.study.get("checks", []) or [])
        for e in self.eqs:
            if e.kind != "pde" or not e.parts:
                continue
            try:
                d = self._default_mesh_size(tuple(e.parts))
            except NameError:
                raise  # a bug, never a fallback (silent-except audit, F14)
            except Exception:
                continue
            if not d.get("volume"):
                continue
            h = si(explicit, expect="m") if explicit else d["h"]
            nel = d["volume"] / (self._TET_PER_H3 * h ** 3)
            thin = d.get("thinnest")
            thin_f = h / thin if (thin and thin < h) else 1.0
            if thin and thin < h:
                # a wall thinner than the mesh size: the tets flatten to it, so the count grows with h/t
                # (trial2's 3.5 mm greave at 8 mm: 3,702 estimated, 6,565 meshed; with h/t, 8,460)
                nel *= h / thin
            split = self._band_split(tuple(e.parts), h, thin)
            if split:  # local refinement (r89): the bands at their sizes, the rest at mesh_size
                nel = sum(r_["elements"] for r_ in split)
            vec = self.base.get(e.unknown) is not None and self.base[e.unknown].shape == (3,)
            order = int(sol_cfg.get("order", 2 if vec else 1))
            hc = getattr(self.base.get(e.unknown), "space", "h1") == "hcurl"
            # plasticity's per-element cost (tangent re-assembly, quadrature history) only for plasticity: a
            # topology block lives in the same slot (e.plast) and was costed as plastic, 115 kB/el against
            # elastic's 60 (trial2's 4 mm half-sole: 5.4-5.7 GiB estimated)
            plastic = _is_plastic(e)
            pk = LS.peak_estimate(int(nel), order, vec, plastic, hcurl=hc, topology=_is_topology(e))
            dofs, mem = pk["dofs"], pk["bytes"]
            # the pre-mesh gate refuses on the solid count only: the thin-wall factor uses the "thinnest
            # member", which is tiny on organic topology parts (9.85 GiB estimated for a verification solve
            # that peaks under 2 GiB); the post-mesh gate then decides on the real element count
            solid = LS.peak_estimate(int(nel / thin_f), order, vec, plastic, hcurl=hc,
                                     topology=_is_topology(e))["bytes"]
            mult = 4.1 if "mesh_convergence" in checks else 1.0
            if split:
                for r_ in split:
                    r_["elements"] = int(r_["elements"])
                    r_["memory_bytes"] = int(mem * r_["elements"] / max(nel, 1))
            e.cost = {"elements": int(nel), "unknowns": int(dofs), "memory_bytes": int(mem), "convergence_x": mult,
                      **({"split": split} if split else {}),
                      "mesh_size_m": float(h), "thin": bool(thin and thin < h), "order": order, "vector": vec,
                      "hcurl": hc, "solid_memory_bytes": int(solid), "note": LS.PEAK_NOTE}
            tb = (getattr(e, "plast", None) or {}).get("block") if getattr(e, "plast", None) else None
            if tb is not None and getattr(e, "plast", {}).get("key") == "topology":
                # calibrated on ONE measurement (10.5k unknowns: 0.47 s per iteration, 0.66 GiB peak, plus
                # ~25 s extraction and verification); scaled by unknowns^1.2. Rough: +-50 % or worse.
                its = int(tb.get("iterations", 100))
                runs = int(tb.get("bisection_steps", 5)) if tb.get("objective") == "mass" else 1
                s_it = 0.47 * (dofs / 10461.0) ** 1.2
                secs = runs * (its * s_it + 25.0 * max(1.0, dofs / 10461.0))
                e.topo_cost = {"elements": int(nel), "unknowns": int(dofs), "seconds_per_iteration": round(s_it, 2),
                               "seconds_note": TOPO_ETA_NOTE,
                               "iterations": its, "runs": runs, "seconds": int(secs),
                               "peak_memory_bytes": int(max(mem, 0.66 * 2 ** 30)),
                               "note": "calibrated on one measured case; rough (about +-50 % or worse)"}
                try:
                    rmin = float(quantity(tb["filter_radius"]).to("m").magnitude)
                except Exception:
                    rmin = None
                if rmin is not None and rmin < 1.5 * h:
                    # below ~1.5 elements the filter no longer sets the member size: ragged, pinched surfaces
                    # (trial2's sole, filter 5 mm on a 6 mm mesh: 4 pieces, 1,831 manifold repairs, unmeshable)
                    h_need = rmin / 1.5
                    n_need = d["volume"] / (self._TET_PER_H3 * h_need ** 3) * (h_need / thin if thin and thin < h_need else 1.0)
                    m_need = LS.peak_estimate(int(n_need), order, vec, False, hcurl=hc, topology=True)["bytes"]
                    self.issues.warn(f"equations.{e.id}.topology",
                                     f"the filter cannot enforce a {rmin * 1e3:.3g} mm member on a {h * 1e3:.3g} mm mesh "
                                     f"(filter_radius should be at least 1.5 x mesh_size): refine to mesh_size "
                                     f"<= {h_need * 1e3:.3g} mm (about {int(n_need):,} elements, "
                                     f"{m_need / 2 ** 30:.1f} GiB estimated) or raise filter_radius to "
                                     f">= {1.5 * h * 1e3:.3g} mm")
                if secs * TOPO_ETA_LOW >= 600:
                    self.issues.warn(f"equations.{e.id}.topology",
                                     f"long run: about {secs / 60:.0f} min ({runs} optimisation run(s) x {its} "
                                     f"iterations at ~{s_it:.1f} s each), {TOPO_ETA_NOTE}; a coarser mesh_size or "
                                     "fewer iterations shortens it")
            if explicit and (nel > 60000 or mem * mult > 1.5 * 2 ** 30):
                thin = d.get("thinnest")
                sug = d["h"]
                self.issues.warn(f"equations.{e.id}",
                                 f"heavy model: mesh_size {explicit} gives about {int(nel / 1000)}k elements, "
                                 f"{int(dofs / 1000)}k unknowns and ~{mem / 2**30:.1f} GiB per solve"
                                 + (f" (mesh_convergence re-solves at ~{mult:.0f}x the elements)" if mult > 1 else "")
                                 + (f"; the thinnest member is about {thin * 1e3:.1f} mm, so mesh_size "
                                    f"{sug * 1e3:.1f} mm (one P2 element through it) would give about "
                                    f"{int(d['elements'] / 1000) or 1}k elements" if thin else "")
                                 + "; these estimates are rough (about +-50 %)")

    def _run(self, refine: float, prog) -> dict:
        self._refine = refine
        self._series_times = {}
        self._series_axis = {}
        self._coupling = []
        self._tgrid = _time_grid(self.study.get("time"))
        from .post import clear_bases

        clear_bases()
        self._chem_used = {m.mechanism for m in self.mixtures.values()}
        if not hasattr(self, "_meshes"):
            self._meshes = {}
        st = self.study
        tgrid = _time_grid(st.get("time"))
        t_end = float(tgrid[-1]) if tgrid is not None else None
        steps = len(tgrid) - 1 if tgrid is not None else 0
        known: dict[str, Any] = {}  # scalar name -> float or np.ndarray over tgrid
        fields: dict[str, dict] = {}
        pde_info: list[dict] = []
        derived: list[dict] = []  # fields computed alongside a pde (plasticity outputs)
        post_failed: list[str] = []  # derived scalars that could not be evaluated after the fields solved
        post_errors: list[dict] = []
        n_blocks = max(1, len(self.order))
        for bi, comp in enumerate(self.order):
            kinds = {e.kind for e in comp}
            frac = bi / n_blocks
            if "pde" in kinds and len(comp) > 1:
                prog(frac, "coupled loop " + ",".join(e.id for e in comp))
                self._picard(comp, known, fields, pde_info, refine, t_end, steps, tgrid,
                             lambda f, m: prog(frac + f / n_blocks, m))
                continue
            if kinds == {"reactor"}:
                from . import chem

                e = comp[0]
                m = e.doc["mixture"]
                mix = self.mixtures[m]
                prog(frac, f"reactor {e.id}: {mix.mechanism}")
                specs = [n.split("__X_", 1)[1] for n in e.outputs if "__X_" in n]
                try:
                    out = chem.run_reactor(mix, e.doc.get("model", "const_pressure"), tgrid, specs)
                except Exception as err:
                    raise StudyError(f"reactor {e.id!r} failed: {err}", "solver") from err
                known.update({f"{m}__{k}": np.array(v) for k, v in out.items()})
                self._chem_used.add(mix.mechanism)
                continue
            if kinds == {"pde"}:
                e = comp[0]
                prog(frac, f"pde {e.id}: meshing")
                info = self._solve_pde(e, known, refine, t_end, steps,
                                       lambda f, m: prog(frac + f / n_blocks, f"pde {e.id}: {m}"), fields)
                fields[e.unknown] = info
                pde_info.append(info)
                for d in info.pop("derived_infos", []):
                    fields[d["eq"].unknown] = d
                    derived.append(d)
                if info.get("eigen") is not None:
                    lamn = e.eigen[0]
                    known[lamn] = np.asarray(info["eigen"], dtype=float)
                    self._series_times[lamn] = list(range(1, len(info["eigen"]) + 1))
                    self._series_axis[lamn] = "modes"
            elif "ode" in kinds:
                prog(frac, "ode " + ",".join(e.id for e in comp))
                known.update(self._solve_ode(comp, known, fields, tgrid,
                                             lambda f, m: prog(frac + f / n_blocks, m)))
            else:
                prog(frac, "algebraic " + ",".join(e.id for e in comp))
                try:
                    known.update(self._solve_alg(comp, known, fields, tgrid))
                except (StudyError, NotSupported) as err:
                    if not fields:
                        raise
                    # trial2 (t2-struct): one derived output that could not be evaluated threw away a finished
                    # field solve, and the study "recorded nothing". The fields and every other output are
                    # kept; the result is still an error, naming what was not computed and why.
                    failed = [e.unknown for e in comp]
                    miss = [n for n in post_failed if re.search(rf"\b{re.escape(n)}\b", str(err))]
                    why = f"needs {', '.join(miss)}, which was not computed" if miss else str(err)
                    post_failed.extend(failed)
                    post_errors.append({"where": f"equations.{comp[0].id}", "quantities": failed, "why": why,
                                        "kind": getattr(err, "kind", "not_supported"),
                                        "message": f"{', '.join(failed)} not computed: {why}"})
        return {"scalars": known, "fields": fields, "pde": pde_info, "tgrid": tgrid, "derived": derived,
                "post_errors": post_errors}

    # -------------------------------------------------------------- pde
    MAX_CONTACT_ITERS = 40
    CONTACT_BAND = 1e-3  # hysteresis band for a facet state change, as a fraction of the largest penetration

    def _solve_contact(self, e, P, comp, vm, bcs, prog, known, known_fields, uni):
        """One-sided contact by an active set: every interface starts closed; solve with __chi = 1 on the
        closed facets (per facet, on the tet behind it), re-evaluate each facet's gap, and repeat until no
        facet changes state. Linear
        elasticity with a fixed contact set is linear, so each pass is one linear solve."""
        from dataclasses import replace

        from skfem import ElementTetP0

        from .lower import field_symbols

        ne = vm.mesh.nelements
        f2t = vm.mesh.f2t
        closed = [np.ones(len(c.facets_a), dtype=bool) for c, _it in uni]
        held = self._held_components(e, P, bcs)
        free = [pt for pt, h in held.items() if h == set()]
        partial = {pt: h for pt, h in held.items() if h and h != {"all"} and len(h) < 3}
        log = []
        vs, gs = field_symbols("__chi", 1)
        for k in range(self.MAX_CONTACT_ITERS):
            # PER FACET, as a piecewise-constant field on the interface's tets: after the split each interface
            # facet has one tet on its side, which carries that facet's state. A nodal (P1) field smeared a
            # closed facet's state onto its open neighbours, and on trial2's lock (open and closed facets
            # interleaved) that kept the spring on everywhere: the one-sided result equalled the bilateral one.
            chi = np.zeros(ne)
            for (c, _it), cl in zip(uni, closed):
                chi[f2t[0, c.facets_a[cl]]] = 1.0
                chi[f2t[0, c.facets_b[cl]]] = 1.0
            kf = fem.KnownField("__chi", ElementTetP0(), 1, [0.0], [chi], vs, gs, None)
            Pk = replace(P, known=list(known_fields) + [kf])
            try:
                S = fem.solve(Pk)
            except StudyError as err:
                hint = self._support_hint(free, partial)
                if hint and err.kind == "solver":
                    raise StudyError(f"{err}; {hint}", "solver") from err
                raise
            except MemoryError as err:
                raise StudyError(f"the solve of {e.id!r} ran out of memory ({err}); use a coarser mesh_size",
                                 "budget") from err
            raw = [self._contact_state(e, it, c, vm, S, known) for c, it in uni]
            # hysteresis: a facet changes state only when its gap is clearly past zero; inside the band it keeps
            # its state. Without it, facets straddling the contact edge flipped forever (trial2's lock: 15 of
            # 334 facets after 40 passes). The band scales with the PENETRATION of pressing facets, not the
            # largest gap: a wide-open side made it so wide that opening facets stayed closed in tension
            new, undecided = [], 0
            for (c, it), r_, prev in zip(uni, raw, closed):
                g = it["_last_gap"]
                pen = g[g < 0]
                band = self.CONTACT_BAND * float(np.abs(pen).max()) if len(pen) else 0.0
                n_ = np.where(g < -band, True, np.where(g > band, False, prev))
                undecided += int((np.abs(g) <= band).sum())
                new.append(n_)
            for pt in list(free) + list(partial):
                mine = [x for (c, _it), x in zip(uni, new) if pt in (c.part_a, c.part_b)]
                if mine and not any(x.any() for x in mine):
                    # manager-18: a part whose every contact opened and that has no other support floats
                    # (singular, or the set never settles); say so, never add a foundation silently
                    what = ("has no support" if pt in free else
                            f"is held only in {', '.join(sorted(partial[pt]))}")
                    raise StudyError(f"{e.id}: after contact opened, part {pt!r} {what} (free rigid-body "
                                     "motion); add a support (a dirichlet condition on it) or a weak foundation "
                                     "(a term - k0*u in the equation, k0 about 1e-5 x E/L^2, L the part size)", "validation")
            changed = int(sum(int((a_ != b_).sum()) for a_, b_ in zip(new, closed)))
            log.append({"iteration": k + 1, "closed": int(sum(int(x.sum()) for x in new)),
                        "facets": int(sum(len(x) for x in new)), "changed": changed,
                        "in_band": undecided})
            prog(min(0.95, 0.1 + 0.02 * k), f"{e.id}: contact pass {k + 1}: {log[-1]['closed']} of "
                                            f"{log[-1]['facets']} interface facets closed, {changed} changed")
            if changed == 0:
                break
            closed = new
        else:
            hint = self._support_hint(free, partial)
            raise StudyError(f"{e.id}: the contact set did not settle in {self.MAX_CONTACT_ITERS} passes "
                             f"(last: {log[-1]['changed']} facets changing); "
                             + (hint if hint else "a smaller kn or a finer mesh near the contact edge usually helps"),
                             "solver")
        S.asm.contact_log = log
        return {"eq": e, "comp": comp, "vm": vm, "sol": S, "bcs": bcs, "ndofs": S.asm.basis.N,
                "nelem": vm.mesh.nelements, "newton": None, "contact": log,
                "contact_closed": [(c, it, x) for (c, it), x in zip(uni, new)]}

    @staticmethod
    def _contact_summary(info) -> list:
        """Per one-sided interface: closed facets and the closed share of its area (what a user reads first:
        how much of the fit still bears)."""
        out = []
        m = info["vm"].mesh
        for c, it, closed in info.get("contact_closed", []):
            P = m.p[:, m.facets[:, c.facets_a]]
            area = 0.5 * np.linalg.norm(np.cross((P[:, 1] - P[:, 0]).T, (P[:, 2] - P[:, 0]).T), axis=1)
            d = {"between": [it["sides"][0][0], it["sides"][1][0]], "where": it["where"],
                 "facets": int(len(closed)), "closed": int(closed.sum()),
                 "closed_area_fraction": round(float(area[closed].sum() / max(area.sum(), 1e-300)), 4)}
            pres = it.get("_last_pressure")
            if pres is not None and closed.any():
                pc = pres[closed]
                # Pa; compression positive. On open facets the spring is off: their pressure is 0
                d["pressure"] = {"max": float(pc.max()), "min": float(pc.min()),
                                 "mean": float((pc * area[closed]).sum() / area[closed].sum()), "unit": "Pa"}
            out.append(d)
        return out

    def _held_components(self, e, P, bcs) -> dict:
        """Per part of e: the directions a dirichlet condition holds ({"all"} for every component, {"x", ...}
        for some), or {"all"} when the equation has a zero-order term in the unknown (a foundation)."""
        out = {sub.part: set() for sub in P.subs}
        tet_part = np.full(P.mesh.nelements, -1)
        for i, sub in enumerate(P.subs):
            tet_part[np.asarray(sub.elements)] = i
            if any(k[0] == "u" and any(bool(v_ != 0) for v_ in np.asarray(C, dtype=object).flat)
                   for k, C in sub.comp.vol.coef.items()):
                out[sub.part] = {"all"}
        f2t = P.mesh.f2t
        for b in bcs:
            if b.kind != "dirichlet" or b.facets is None or len(b.facets) == 0:
                continue
            # the part a dirichlet condition holds: from its facets' tets (BC.sub is the flux's part, not this)
            tets = f2t[0, np.asarray(b.facets)]
            for i in set(int(x) for x in tet_part[tets] if x >= 0):
                pt = P.subs[i].part
                if out[pt] == {"all"}:
                    continue
                if not b.components:
                    out[pt] = {"all"}
                else:
                    out[pt] |= {"xyz"[c] if isinstance(c, int) else str(c) for c in b.components}
                    if {"x", "y", "z"} <= out[pt]:
                        out[pt] = {"all"}
        return out

    @staticmethod
    def _support_hint(free: list, partial: dict) -> str:
        bits = [f"part {pt!r} has no support" for pt in free] + \
               [f"part {pt!r} is held only in {', '.join(sorted(h))}" for pt, h in partial.items()]
        if not bits:
            return ""
        return ("; ".join(bits) + ": once contact opens such a part can move freely (rigid-body motion); add a "
                "support or a weak foundation (- k0*u in the equation)")

    def _symtab_with(self, st: dict, known: dict) -> dict:
        out = {}
        for n, s in st.items():
            if s.role == "scalar":
                v = known.get(n)
                if isinstance(v, np.ndarray):
                    # refused only where it is read: an equation's symbol table holds every study symbol,
                    # and a series computed earlier but unused (T_hot next to a stress equation) is harmless
                    sy = Sym(n, s.role, s.unit, s.shape, None, s.source, s.region)
                    sy.series = True
                    out[n] = sy
                    continue
                out[n] = Sym(n, s.role, s.unit, s.shape, v, s.source, s.region)
            else:
                out[n] = s
        return out

    def _solve_pde(self, e: Eq, known: dict, refine: float, t_end, steps, prog, fields: dict | None = None,
                   build_only: bool = False):
        fields = fields or {}
        sol_cfg = self.study.get("solver", {})
        from . import solver as _LSt
        # the LU fill of thin shells is ~0.6x a solid's at the same size (measured): the solver's direct
        # estimate uses this, so a shell that fits a direct solve is not sent to a stalling iterative path
        _LSt.THIN_HINT = bool((getattr(e, "cost", None) or {}).get("thin"))
        vm = self._mesh(getattr(e, "mesh_parts", e.parts), refine)
        self._mesh_gate(e, vm, prog)
        its = [x for x in self.ifaces if x["eq"] is e]
        if its:
            from .mesh import split_interfaces

            key = ("split", e.id, refine)
            if key not in self._meshes:
                try:
                    self._meshes[key] = split_interfaces(vm, [((a, fa), (b, fb)) for (a, fa), (b, fb) in
                                                              (x["sides"] for x in its)])
                except RuntimeError as err:
                    raise StudyError(f"interface: {err}", "geometry") from err
            vm = self._meshes[key]
        subs, comps = [], {}
        for pt in e.parts:
            st = self._symtab_with(e.symtabs[pt], known)
            comps[pt] = compile_pde(e.parsed.residual, st, e.unknown, f"equations.{e.id}")
            subs.append(fem.Sub(pt, comps[pt], vm.part_tets[pt]))
        comp = comps[e.parts[0]]
        # already-solved fields feeding this equation (same mesh: same parts)
        known_fields = []
        used_f = set().union(*[set(c.vol_fields) for c in comps.values()]) if comps else set()
        if getattr(e, "plast", None):
            used_f |= {n for n in e.parsed.names if n in fields and n != e.unknown}
        for n in sorted(used_f):
            info = fields.get(n)
            if info is None:
                raise StudyError(f"field {n!r} is needed by {e.id!r} but was not solved first", "solver")
            if info["vm"] is not vm:
                raise NotSupported(f"field {n!r} lives on a different mesh than {e.unknown!r}")
            nc = info["comp"].ncomp
            from .lower import field_symbols

            vs, gs = field_symbols(n, nc)
            times_k, U_k = list(info["sol"].times), info["sol"].U
            if len(times_k) > 1 and not comp.has_dt and not getattr(e, "plast", None):
                # plasticity walks every driver step (history); its "at" only selects outputs
                times_k, U_k = _at_times(e, times_k, U_k)
            act = None
            if len(info["sol"].asm.active_tets) < vm.mesh.nelements:
                act = np.zeros(vm.mesh.nelements, dtype=bool)
                act[info["sol"].asm.active_tets] = True
            known_fields.append(fem.KnownField(n, info["sol"].asm.elem, nc, times_k, U_k, vs, gs, act))
        bcs = []
        rigid = any(b["type"] == "rigid" for b in self.bcs if b["eq"] is e)
        for b in [b for b in self.bcs if b["eq"] is e]:
            if b["type"] in ("natural", "rigid", "strap"):
                continue
            facets = vm.facets(b["part"], b["faces"])
            if len(facets) == 0:
                raise StudyError(f"{b['on']!r} has no external faces left after meshing (all in contact)",
                                 where=b["where"])
            stb = self._symtab_with(self._bc_symtab(b["text"], b["part"], b["where"]), known)
            k = e.parts.index(b["part"])
            if b["type"] == "dirichlet":
                lf = self._bc_value(b["text"], stb, e, self.base[e.unknown].dim, self.base[e.unknown].shape, b["where"])
                cs = b["doc"].get("components")
                cs = None if cs is None else ["xyz".index(c) if isinstance(c, str) else int(c) for c in cs]
                bcs.append(fem.BC("dirichlet", facets, lf, cs, b["where"], k))
            else:
                g = compile_boundary(self._parse(str(b["text"]), b["where"]).residual, stb, e.unknown, b["where"])
                bcs.append(fem.BC("flux", facets, g, None, b["where"], k))
        q = self.quantities[e.unknown]
        init = None
        if comp.has_dt:
            init = self._bc_value(q["initial"], self._symtab_with(e.symtab, known), e, self.base[e.unknown].dim,
                                  self.base[e.unknown].shape, f"quantities.{e.unknown}.initial")
        order = int(sol_cfg.get("order", 1 if comp.shape == () else 2))
        contacts = []
        for c, it in zip(vm.contacts, its):
            ga = self._iface_lf(e, it, 0, comps[it["sides"][0][0]], known)
            gb = self._iface_lf(e, it, 1, comps[it["sides"][1][0]], known)
            contacts.append((c, ga, gb, it["where"]))
        nw = sol_cfg.get("newton", {}) or {}
        guess = None
        if any(c.nonlinear for c in comps.values()) or any(getattr(b.g, "nonlinear", False) for b in bcs):
            gtxt = q.get("guess", q.get("initial"))
            if gtxt is None:
                vals = [float(b.g.const.flat[0]) for b in bcs if b.kind == "dirichlet"
                        and not sp.sympify(b.g.const.flat[0]).free_symbols]
                if not vals:
                    raise StudyError(f"{e.unknown!r} is nonlinear and needs a starting value: give the quantity "
                                     "'guess' (or 'initial')", where=f"quantities.{e.unknown}")
                gtxt = f"{np.mean(vals)} {str(si_unit(q.get('unit') or ''))}"
            guess = self._bc_value(gtxt, self._symtab_with(e.symtab, known), e, self.base[e.unknown].dim,
                                   self.base[e.unknown].shape, f"quantities.{e.unknown}.guess")
        if getattr(e, "eigen", None):
            return self._solve_eigen(e, subs, vm, bcs, order, known_fields, prog)
        P = fem.Problem(subs, vm.mesh, bcs, order, init, t_end, steps, float(sol_cfg.get("theta", 1.0)), prog,
                        known_fields, rigid, contacts, float(nw.get("tol", 1e-8)), int(nw.get("max_iter", 30)), guess,
                        mesh_h=vm.size, space=getattr(self.base[e.unknown], "space", "h1"),
                        time_scheme=_time_scheme(sol_cfg),
                        times=getattr(self, "_tgrid", None) if steps else None)
        straps = [self._strap_build(e, b_, vm) for b_ in self.bcs if b_["eq"] is e and b_["type"] == "strap"]
        if straps:
            P.straps = [{"ends": [(s_["facet_ids"][en["facets"]], en["direction"]) for en in s_["geo"]["ends"]],
                         "k": s_["EA"] / s_["L0"], "T0": s_["T0"]} for s_ in straps]
        if build_only:
            return P, {"eq": e, "comp": comp, "vm": vm, "bcs": bcs}
        if getattr(e, "plast", None):
            if e.plast.get("key") == "topology":
                return self._solve_topology(e, P, comp, vm, bcs, prog)
            return self._solve_plastic(e, P, comp, vm, bcs, prog)
        uni = [(c, it) for c, it in zip(vm.contacts, its) if it.get("unilateral")]
        if uni:
            return self._solve_contact(e, P, comp, vm, bcs, prog, known, known_fields, uni)
        try:
            S = fem.solve(P)
        except StudyError:
            raise
        except MemoryError as err:
            # running out of memory anywhere in the solve (assembly included) is the budget, not a solver bug
            raise StudyError(f"the solve of {e.id!r} ran out of memory ({err}); the model is too large for the "
                             "memory budget: use a coarser mesh_size", "budget") from err
        except Exception as err:
            raise StudyError(f"solver failed on {e.id!r}: {type(err).__name__}: {err}", "solver") from err
        return {"eq": e, "comp": comp, "vm": vm, "sol": S, "bcs": bcs,
                "ndofs": S.asm.basis.N, "nelem": vm.mesh.nelements,
                "newton": getattr(S.asm, "newton_log", None), **({"straps": straps} if straps else {})}

    def _solve_plastic(self, e: Eq, P, comp, vm, bcs, prog) -> dict:
        from types import SimpleNamespace

        from skfem import Basis, ElementTetP1, LinearForm

        from .lower import Lowerer

        pl = e.plast
        blk = pl["block"]

        def spec_for(pt):
            st = self._symtab_with(e.symtabs[pt], {})
            lw = Lowerer(st, e.unknown, f"equations.{e.id}.plasticity")

            def low(k):
                txt = blk.get(k)
                if txt in (None, ""):
                    return None
                pk = self._parse(str(txt), f"equations.{e.id}.plasticity.{k}")
                for n in pk.names:  # tables and the like named only inside the block
                    if n not in lw.symtab:
                        lw.symtab.update(self._material_overlay({n}, pt, f"equations.{e.id}.plasticity.{k}"))
                lf = lw.lower(pk.lhs)
                if not lf.is_known:
                    raise NotSupported(f"plasticity {k} depends on the displacement", where=f"equations.{e.id}")
                return lf.const[()] if lf.const.shape == () else lf.const

            H = low("hardening")
            return fem.PlasticSpec(low("E"), low("nu"), low("yield"), 0 if H is None else H, low("eigenstrain"),
                                   pl["increments"])

        spec = [(vm.part_tets[pt], spec_for(pt)) for pt in e.parts]
        try:
            S, rep, q = fem.solve_plastic(P, spec, prog)
        except StudyError:
            raise
        except Exception as err:
            raise StudyError(f"plasticity solve failed on {e.id!r}: {type(err).__name__}: {err}", "solver") from err
        axis = "times" if rep["path"] == "driver" else "increments"
        keep = list(range(len(S.times)))
        if e.doc.get("at") not in (None, "all") and axis == "times":
            req = [si(a, expect="s") for a in (e.doc["at"] if isinstance(e.doc["at"], list) else [e.doc["at"]])]
            tarr = np.asarray(S.times)
            keep = sorted({int(np.argmin(np.abs(tarr - t))) for t in req})
            res_all = S.residuals
            S = fem.Solution(S.asm, [S.times[k] for k in keep], [S.U[k] for k in keep])
            S.residuals = [res_all[k] for k in keep]
            for key in ("plastic_strain", "von_mises"):
                q[key] = [q[key][k] for k in keep]
        info = {"eq": e, "comp": comp, "vm": vm, "sol": S, "bcs": bcs, "ndofs": S.asm.basis.N,
                "nelem": vm.mesh.nelements, "axis": axis, "plastic": rep}
        # quadrature values -> P1 nodal values by lumped L2 projection on the same quadrature
        b1 = Basis(vm.mesh, ElementTetP1(), elements=q["tets"], intorder=S.asm.intorder)
        den = LinearForm(lambda v, w: v).assemble(b1)
        has = den > 0
        derived = []
        for key, n in pl["outputs"].items():
            Us = []
            for vals in q[key]:
                num = LinearForm(lambda v, w: np.asarray(w["f"].value) * v).assemble(b1, f=vals)
                U = np.zeros(vm.mesh.nvertices)
                U[has] = num[has] / den[has]
                Us.append(U)
            a1 = SimpleNamespace(elem=ElementTetP1(), basis=b1, active_tets=q["tets"], slog=S.asm.slog)
            derived.append({"eq": SimpleNamespace(id=e.id, unknown=n, parts=e.parts), "vm": vm,
                            "sol": fem.Solution(a1, list(S.times), Us), "comp": SimpleNamespace(ncomp=1),
                            "ndofs": int(vm.mesh.nvertices), "nelem": vm.mesh.nelements, "axis": axis,
                            "derived": key})
        info["derived_infos"] = derived
        return info

    def _solve_topology(self, e: Eq, P, comp, vm, bcs, prog) -> dict:
        """Contract section 39. compliance: one SIMP run at the given volume fraction. mass (v1): bisect the
        volume fraction, each probe a full optimisation plus its verification solve, keeping the smallest
        fraction whose VERIFIED displacement/stress meet the limits. Not minimum mass: no stress
        constraint inside the optimiser (MMA is a stated gap)."""
        tb = e.plast["block"]
        if tb.get("objective", "compliance") == "compliance":
            return self._topo_once(e, P, comp, vm, bcs, prog, float(tb["volume_fraction"]))
        lo, hi = 0.05, 0.95
        n = int(tb.get("bisection_steps", 5))
        probes, best, last = [], None, None
        vf = 0.5
        counted_steps, stopped = 0, None
        while counted_steps < n and len(probes) < n + 2:
            k = len(probes)
            info = self._topo_once(e, P, comp, vm, bcs,
                                   lambda f, m, k=k: prog(min((k + f) / n, 0.99), f"volume fraction {vf:.3f}: {m}"), vf)
            last = info
            ver = info["topology"].get("verified") or {}
            counted, reason = _probe_verdict(ver)
            probes.append({"volume_fraction": vf, "counted": counted, "reason": reason, "verified": ver.get("limits"),
                           "max_von_mises_Pa": ver.get("max_von_mises_Pa"),
                           "max_displacement_m": ver.get("max_displacement_m"),
                           "error": ver.get("error"), "warning": ver.get("warning"),
                           "support_note": ver.get("support_note")})
            # the search moves on the COUNTED verdict, the one printed (trial2, 2026-11-26: probes printed
            # "pass" from the limits alone while area-ratio warnings made the search count them as failures)
            if counted == "unknown":
                # moves neither end of the bracket: one neighbouring, heavier fraction instead (a heavier design
                # meshes more readily); a second unknown in a row stops the search
                if len(probes) >= 2 and probes[-2]["counted"] == "unknown":
                    stopped = (f"verification could not run at vf {probes[-2]['volume_fraction']:.3f} and "
                               f"{vf:.3f}: {probes[-2]['reason']}; {reason}")
                    break
                vf = min(vf + 0.05, 0.95)
                continue
            counted_steps += 1
            if counted == "pass":
                best, hi = info, vf
            else:
                lo = vf
            vf = 0.5 * (lo + hi)
        if best is None and stopped:
            err = StudyError(f"the mass search stopped: {stopped}", "solver", f"equations.{e.id}")
            tp = dict(last["topology"]) if last else {}
            tp["mass_search"] = {"label": "stopped: verification could not run", "volume_fraction": None,
                                 "bracket": [lo, hi], "probes": probes}
            err.partial = {"topology": [{"equation": e.id, **tp}]}
            raise err
        if best is None:
            def mm(p_):
                a = p_.get("max_von_mises_Pa")
                b = p_.get("max_displacement_m")
                return "" if a is None or b is None else f" (von Mises {a / 1e6:.4g} MPa, displacement {b * 1e3:.4g} mm)"
            msg = (f"no probed volume fraction (up to {probes[-1]['volume_fraction']:.3f}, bracket [{lo:.3f}, "
                   f"{hi:.3f}]) met the verified limits; probes: "
                   + "; ".join(f"{p_['volume_fraction']:.3f} {p_['counted']}: {p_['reason']}{mm(p_)}" for p_ in probes))
            if all(p_["reason"].startswith("limits pass, but not counted") and "area ratio" in (p_["warning"] or "")
                   for p_ in probes):
                msg += ("; every probe met the limits but its load/support faces were partly removed: set "
                        "keep_bc_regions true, or put the load and support faces in keep")
            err = StudyError(msg, "solver", f"equations.{e.id}")
            # a failed search keeps its diagnostics (trial2: the error result had no topology block)
            tp = dict(last["topology"]) if last else {}
            tp["mass_search"] = {"label": "no volume fraction met the verified limits", "volume_fraction": None,
                                 "bracket": [lo, hi], "probes": probes}
            err.partial = {"topology": [{"equation": e.id, **tp}]}
            raise err
        best["topology"]["mass_search"] = {
            "label": "smallest volume fraction found meeting the verified limits (not a proven minimum mass)",
            "volume_fraction": hi, "bracket": [lo, hi], "probes": probes}
        if stopped:
            best["topology"]["mass_search"]["stopped"] = stopped
        return best

    def _region_on(self, rn: str, pt: str) -> bool:
        try:
            return self.project.region_part(rn) == pt
        except NameError:
            raise  # a bug, never a fallback (silent-except audit, F14)
        except Exception:
            return False

    def _topo_once(self, e: Eq, P, comp, vm, bcs, prog, vf: float) -> dict:
        """One SIMP compliance minimisation on one design part, then surface extraction and verification."""
        from types import SimpleNamespace

        from skfem import Basis, ElementTetP1, LinearForm

        from .lower import Lowerer

        tb = e.plast["block"]
        pt = e.parts[0]
        st = self._symtab_with(e.symtabs[pt], {})
        lw = Lowerer(st, e.unknown, f"equations.{e.id}.topology")

        def low(k):
            pk = self._parse(str(tb[k]), f"equations.{e.id}.topology.{k}")
            for n in pk.names:
                if n not in lw.symtab:
                    lw.symtab.update(self._material_overlay({n}, pt, f"equations.{e.id}.topology.{k}"))
            lf = lw.lower(pk.lhs)
            if not lf.is_known:
                raise NotSupported(f"topology {k} depends on the displacement", where=f"equations.{e.id}")
            return lf.const[()]

        tets_all = np.asarray(vm.part_tets[pt])
        pos = {int(t_): i for i, t_ in enumerate(np.sort(tets_all))}

        def region_elems(names):
            out = set()
            for rn in names or []:
                if self.project.is_part(rn):
                    out |= {pos[int(t_)] for t_ in vm.part_tets[rn] if int(t_) in pos}
                    continue
                rp = self.project.region_part(rn)
                fac = vm.facets(rp, self.project.region_faces(rn, rp), True)
                owners = vm.mesh.f2t[0, fac]
                out |= {pos[int(t_)] for t_ in owners if int(t_) in pos}
            return np.array(sorted(out), dtype=np.int64)

        # every load/support region of this equation is kept solid (one element layer under it) unless the
        # study opts out: a per-area load on a partly removed face would total less force on the part
        keep_names = list(tb.get("keep") or [])
        if tb.get("keep_bc_regions", True):
            for b_ in self.study.get("boundary_conditions", []):
                on = b_.get("on")
                if b_.get("equation") == e.id and on and on not in keep_names:
                    try:
                        if self.project.is_part(on) or self.project.region_part(on) == pt:
                            if not self.project.is_part(on):
                                keep_names.append(on)
                    except NameError:
                        raise  # a bug, never a fallback (silent-except audit, F14)
                    except Exception:
                        pass
        def region_facets(rn):
            if self.project.is_part(rn):
                return np.zeros(0, dtype=np.int64)
            rp = self.project.region_part(rn)
            return np.asarray(vm.facets(rp, self.project.region_faces(rn, rp), True), dtype=np.int64)

        bc_names = [b_.get("on") for b_ in self.study.get("boundary_conditions", [])
                    if b_.get("equation") == e.id and b_.get("on") and not self.project.is_part(b_["on"])
                    and self._region_on(b_["on"], pt)]
        anchors = np.union1d(region_elems(keep_names), region_elems(bc_names)).astype(np.int64)
        spec = fem.TopoSpec(low("E"), low("nu"), vf, float(tb.get("penal", 3)),
                            float(quantity(tb["filter_radius"]).to("m").magnitude), int(tb.get("iterations", 100)),
                            float(tb.get("tol", 0.01)), region_elems(keep_names), region_elems(tb.get("void")),
                            (tb.get("symmetry") or {}).get("plane"), bool(tb.get("crisp", True)),
                            float(tb.get("beta_max", 16.0)))
        try:
            S, rep, q = fem.solve_topology(P, spec, prog)
        except StudyError as err:
            tl = getattr(err, "topology", None)
            if tl is None:
                raise
            soft = [f"{b_.get('on')} ({b_.get('type')}: " + ", ".join(f"{k} {b_[k]}" for k in sorted(b_)
                                                                      if k not in ("equation", "on", "type")) + ")"
                    for b_ in self.study.get("boundary_conditions", [])
                    if b_.get("equation") == e.id and (str(b_.get("type", "")).lower() in ("robin", "spring", "foundation") or (
                        str(b_.get("type", "")).lower() == "traction" and e.unknown
                        and re.search(rf"\b{re.escape(e.unknown)}\b", str(b_.get("expr", "")))))]
            # a traction depending on the unknown is a spring too (trial2 writes its pad as -kw*dot(u, n)*n - ...)
            if soft:
                err.args = (f"{err.args[0]} Soft supports on {e.id!r}: {'; '.join(soft)}.",) + err.args[1:]
            err.partial = {"topology": [{"equation": e.id, **tl, **({"soft_supports": soft} if soft else {})}]}
            raise
        info = {"eq": e, "comp": comp, "vm": vm, "sol": S, "bcs": bcs, "ndofs": S.asm.basis.N,
                "nelem": vm.mesh.nelements, "topology": rep}
        derived = []
        for key, n in e.plast["outputs"].items():
            b1 = Basis(vm.mesh, ElementTetP1(), elements=q["tets"], intorder=S.asm.intorder)
            den = LinearForm(lambda v, w: v).assemble(b1)
            vals = np.repeat(q["density"][:, None], b1.X.shape[-1], axis=1)
            num = LinearForm(lambda v, w: np.asarray(w["f"].value) * v).assemble(b1, f=vals)
            U1 = np.zeros(vm.mesh.nvertices)
            has = den > 0
            U1[has] = num[has] / den[has]
            a1 = SimpleNamespace(elem=ElementTetP1(), basis=b1, active_tets=q["tets"], slog=S.asm.slog)
            derived.append({"eq": SimpleNamespace(id=e.id, unknown=n, parts=e.parts), "vm": vm,
                            "sol": fem.Solution(a1, [0.0], [U1]), "comp": SimpleNamespace(ncomp=1),
                            "ndofs": int(vm.mesh.nvertices), "nelem": vm.mesh.nelements, "derived": key})
        info["derived_infos"] = derived
        info["element_density"] = q["density"]
        if rep.get("settle_warning"):
            # before extraction (manager-18): the user sees an unsettled design without reading verification
            rep.setdefault("warnings", []).append(rep["settle_warning"])
        if (rep.get("flat_objective") or {}).get("warning"):
            rep.setdefault("warnings", []).append(rep["flat_objective"]["warning"])
        # stage 2: the thresholded design as a closed, smoothed surface (STL bytes kept as a result blob;
        # topology.make_part turns it into a part, outside the solve)
        try:
            import tempfile as _tf

            from . import topo_extract as TX

            # floating pieces (touching no keep, load or support region) are dropped before extraction
            dens_x, isl = TX.drop_islands(vm.mesh, q["tets"], q["density"], anchors, 0.5)
            rep["islands"] = isl
            if isl.get("pinched_joins"):
                rep.setdefault("warnings", []).append(
                    f"{isl['pinched_joins']} join(s) are only edge- or vertex-connected (repaired with "
                    "elements the optimiser did not design); the design is not reliable there: raise filter_radius "
                    "or iterations")
            Pp, Fp, keep = TX.threshold_surface(vm.mesh, q["tets"], dens_x, 0.5)
            uf = getattr(TX.threshold_surface, "unfolded", None) or {}
            if uf.get("crossing_triangles_smoothed"):
                rep.setdefault("warnings", []).append(
                    f"smoothing folded the extracted surface through itself at {uf['crossing_triangles_smoothed']} "
                    f"triangle(s); {uf.get('moved', uf['vertices_restored'])} vertices were moved back toward the "
                    f"unsmoothed surface, by up to {uf.get('max_move_m', 0.0) * 1e3:.2g} mm "
                    + ("(all of them: the surface is unsmoothed)" if uf.get("all_restored") else "there"))
            # quadric decimation, error bound a quarter of the filter radius (the minimum member size)
            pf = np.unique(np.concatenate([region_facets(n_) for n_ in keep_names + bc_names] or [np.zeros(0, int)]))
            prot = None
            if len(pf):
                V = vm.mesh.p[:, vm.mesh.facets[:, pf]]
                prot = (V[:, 0].T, V[:, 1].T, V[:, 2].T)
            Pp, Fp, srep = TX.drop_surface_pieces(Pp, Fp, prot)  # floating shells never reach verification
            vol_thr = TX.volume_of(Pp, Fp)
            P0, F0 = Pp, Fp
            Pp, Fp, drep = TX.decimate(Pp, Fp, 0.25 * spec.rmin, protect=prot)
            drep["surface_pieces_dropped"] = srep
            if srep["dropped_pieces"]:
                rep.setdefault("warnings", []).append(
                    f"{srep['dropped_pieces']} surface piece(s) touching no keep, load or support face were dropped "
                    f"before verification ({srep['dropped_volume_m3'] * 1e6:.3g} cm3; attached to the design only at an "
                    "edge or a vertex): raise filter_radius or iterations if that material matters")
            import os as _os

            def stl(P_, F_):
                with _tf.NamedTemporaryFile(suffix=".stl", delete=False) as fh:
                    path_ = fh.name
                TX.write_stl(path_, P_, F_, header=f"anvil topology {e.id}: rho >= 0.5, Taubin-smoothed, mm")
                return path_

            tmp_ = stl(Pp, Fp)
            info["topology_stl"] = open(tmp_, "rb").read()
            if not getattr(self, "_no_verify", False):
                try:
                    from . import solver as LS

                    released = LS.release_memory()  # the optimiser's freed memory goes back before verification
                    rep["verified"] = self._verify_topology(e, pt, tb, tmp_, float(spec.E), float(spec.nu))
                    rep["verified"]["budget"] = {"released_before_bytes": int(released), "text": LS.budget_text()}
                    drep["verified_on"] = "decimated"
                except Exception as err:
                    first = _verify_failure(err)
                    rep["verified"] = {"error": first, "limits": {"overall": "not_run"},
                                       "budget": {"released_before_bytes": int(released), "text": LS.budget_text()}}
                    retry = drep.get("triangles_out", len(F0)) < len(F0)
                else:
                    retry = False
                # the retry runs OUTSIDE the except block: while an exception is being handled its traceback keeps the
                # failed attempt's frames (its matrices, a partial factorisation) alive, and the retry was then
                # refused for the memory they held (2026-11-26: 1.70 GiB "solve process" after an overrun)
                if retry:
                    LS.release_memory()  # a failed first attempt (a refused or overrun solve) frees its memory
                    # quadric decimation can fold triangles over each other (trial2's sole: "Invalid boundary
                    # mesh (overlapping facets)"); retry once on the surface as extracted
                    tmp2 = stl(P0, F0)
                    try:
                        rep["verified"] = self._verify_topology(e, pt, tb, tmp2, float(spec.E), float(spec.nu))
                        drep["verified_on"] = "undecimated"
                        drep["decimated_failed"] = first
                        info["topology_stl"] = open(tmp2, "rb").read()
                        Pp, Fp = P0, F0
                    except Exception as err2:
                        second = _verify_failure(err2)
                        both_mesh = first.startswith("mesh failed") and second.startswith("mesh failed")
                        rep["verified"] = {"error": ("extracted surface not meshable: " if both_mesh else
                                                     "verification could not run: ")
                                                    + f"decimated: {first}; undecimated: {second}",
                                           "limits": {"overall": "not_run"}}
                    finally:
                        _os.unlink(tmp2)
            _os.unlink(tmp_)
            rep["surface"] = {"triangles": int(len(Fp)), "closed": TX.is_closed(Fp),
                              "volume_m3": TX.volume_of(Pp, Fp), "smoothed_volume_m3": vol_thr,
                              "decimation": drep,
                              "thresholded_volume_m3": float(np.asarray(q["basis"].dx).sum(axis=1)[
                                  np.isin(q["tets"], keep)].sum()),
                              "threshold": 0.5, "surface_pieces": TX.components(Fp),
                              "manifold_repair_elements": int(getattr(TX.threshold_surface, "repaired", 0)),
                              "manifold_repair_narrow": int(getattr(TX.threshold_surface, "repaired_narrow", 0)),
                              "unfold": getattr(TX.threshold_surface, "unfolded", None)}
        except Exception as err:
            rep["surface"] = {"error": f"surface extraction failed: {err}"}
            # a verification that could not run is never silent (manager-18: trial2's "0.500 not_run" probe):
            # the reason travels with the verdict
            rep.setdefault("verified", {"error": f"not run: surface extraction failed: {type(err).__name__}: {err}",
                                        "limits": {"overall": "not_run"}})
        v_ = rep.get("verified") or {}
        pins_ = (rep.get("islands") or {}).get("pinched_at_m") or []
        if pins_ and v_.get("max_von_mises_at_m"):
            # r105: a stress peak at an edge- or vertex-only join is a singularity of the extracted mesh, not a
            # stress the casting will see; the robust figure (p99) leads instead
            dmin_ = float(np.min(np.linalg.norm(np.asarray(pins_) - np.asarray(v_["max_von_mises_at_m"]), axis=1)))
            v_["peak_to_pinched_join_m"] = dmin_
            v_["peak_at_pinched_join"] = bool(dmin_ <= spec.rmin)
        fw_ = [f"{f_.get('on')}: {w_}" for f_ in v_.get("foundation") or [] for w_ in f_.get("warnings") or []]
        for w_ in fw_:  # r105: a foundation outside its valid range is said whatever the verdict
            rep.setdefault("warnings", []).append("verification foundation: " + w_)
        if (v_.get("limits") or {}).get("overall") in ("fail", "not_run") or fw_:
            why = _verification_why(rep, v_)
            if why:
                # one line at the top of a failed verification (manager-18, trial2's cuff 2026-12-08: "43.7 GPa
                # FAIL" said nothing of the unsettled design, the half-covered support or where it failed)
                rep["verified"] = {"why": why, **v_}
                if (v_.get("limits") or {}).get("overall") == "fail":
                    rep.setdefault("warnings", []).append("topology design failed verification: " + why)
        return info

    SUPPORT_MIN = 0.5  # a support region below this area ratio on the verified part disqualifies a probe (r86)

    def _const_of(self, e: Eq, txt, where: str) -> float:
        """A constant (a number with units, a parameter or a material property of the equation's first part)."""
        from .lower import Lowerer

        pt = e.parts[0] if e.parts else None
        st = self._symtab_with(e.symtabs[pt], {}) if pt in (e.symtabs or {}) else dict(e.symtab)
        lw = Lowerer(st, e.unknown, where)
        pk = self._parse(str(txt), where)
        for n in pk.names:
            if n not in lw.symtab and pt:
                lw.symtab.update(self._material_overlay({n}, pt, where))
        lf = lw.lower(pk.lhs)
        if not lf.is_known:
            raise StudyError(f"{where} must be a constant, not depend on the solution")
        return float(lf.const[()])

    STRAP_KEYS = ("type", "equation", "part", "z", "width", "EA", "pretension", "wearer", "segment", "length",
                  "anchors", "end_thickness")

    def _strap_entry(self, eq: "Eq", b: dict, where: str) -> dict | None:
        """r106 (contract 39.3): a strap boundary condition, checked at validate; its numbers are evaluated at solve
        (they may name study constants, so a study.sweep can vary them)."""
        import json

        from . import structural as SR

        I = self.issues
        bad = sorted(set(b) - set(self.STRAP_KEYS))
        if bad:
            I.err(where, f"strap: unknown keys {bad} (has {list(self.STRAP_KEYS)})")
            return None
        if (eq.doc or {}).get("topology"):
            I.err(where, "straps are not supported inside a topology optimisation (the OC loop): run the topology "
                  "with the anchor regions in keep, then verify the part with its straps in an ordinary study",
                  kind="not_supported")
            return None
        for k_ in ("z", "width", "EA", "wearer"):
            if b.get(k_) in (None, ""):
                I.err(where, f"a strap needs {k_}")
                return None
        part = b.get("part") or (eq.parts[0] if eq.parts else None)
        if part not in eq.parts:
            I.err(where, f"strap part {part!r} is not a part of {eq.id!r} ({eq.parts})")
            return None
        fp = pathlib.Path(b["wearer"])
        if not fp.is_absolute() and getattr(self.project, "path", None):
            fp = pathlib.Path(self.project.path).parent / fp
        seg = str(b.get("segment", "thigh"))
        try:
            doc = json.loads(fp.read_text())
            fs = (doc.get("files") or {}).get(seg)
            if not fs or not fs.get("stl"):
                raise ValueError(f"no files.{seg}.stl (has {sorted(doc.get('files') or {})})")
            scale = {"mm": 1e-3, "m": 1.0, "cm": 1e-2}.get(str(doc.get("units", "mm")))
            if scale is None:
                raise ValueError(f"units {doc.get('units')!r}: mm, cm or m")
            limb = SR.load_stl(fp.parent / fs["stl"]) * scale
        except (OSError, ValueError, KeyError) as err:
            I.err(where, f"strap: wearer {fp}: {err}")
            return None
        anchors = b.get("anchors")
        if anchors is not None:
            if not (isinstance(anchors, list) and len(anchors) == 2 and all(isinstance(a_, str) for a_ in anchors)):
                I.err(where, "strap anchors: two region names, one at each end of the free arc")
                return None
            for a_ in anchors:
                try:
                    if self.project.region_part(a_) != part:
                        raise StudyError(f"anchor region {a_!r} is not on part {part!r}")
                except StudyError as err:
                    I.add(err, where)
                    return None
        return {"eq": eq, "type": "strap", "on": None, "faces": [], "where": where, "doc": b, "part": part,
                "strap": {"limb": limb, "source": str(fp), "segment": seg, "anchors": anchors}}

    def _strap_build(self, e: "Eq", b: dict, vm) -> dict:
        """The strap's geometry on the meshed part, its numbers, and the facet ids of its anchors."""
        from . import structural as SR

        d, where = b["doc"], b["where"]

        def num(v, unit, k_):
            """A value with units ("110 mm"), a plain number (SI), or a constant's name or expression."""
            if isinstance(v, (int, float)):
                return float(v)
            # only a string that starts like a number is a quantity: pint reads a bare name too ("EA" is an
            # exa-ampere), and a name here is a study constant
            q_ = quantity(str(v)) if re.match(r"\s*[-+.\d]", str(v)) else None
            if q_ is not None:
                try:
                    return float(q_.to(unit).magnitude)
                except Exception as err:
                    raise StudyError(f"strap {k_}: {v!r} is not in {unit}", where=f"{where}.{k_}") from err
            return self._const_of(e, v, f"{where}.{k_}")

        z = num(d["z"], "m", "z")
        width = num(d["width"], "m", "width")
        EA = num(d["EA"], "N", "EA")
        T0 = num(d.get("pretension", 0), "N", "pretension")
        tk = num(d["end_thickness"], "m", "end_thickness") if d.get("end_thickness") else None
        if width <= 0 or EA < 0 or T0 < 0:
            raise StudyError("strap: width > 0, EA >= 0 and pretension >= 0", where=where)
        part = b["part"]
        F = np.unique(np.concatenate([v for (pt_, _f), v in vm.ext.items() if pt_ == part] or
                                     [np.zeros(0, dtype=np.int64)])).astype(np.int64)
        m = vm.mesh
        V = np.asarray(m.p)[:, np.asarray(m.facets)[:, F]]  # (3, 3 vertices, n)
        fc = V.mean(axis=1).T
        nv = np.cross((V[:, 1] - V[:, 0]).T, (V[:, 2] - V[:, 0]).T)
        fa = 0.5 * np.linalg.norm(nv, axis=1)
        nv = nv / np.maximum(2 * fa, 1e-300)[:, None]
        tc = np.asarray(m.p)[:, np.asarray(m.t)[:4, np.asarray(m.f2t)[0, F]]].mean(axis=1).T
        nv = nv * np.sign(((fc - tc) * nv).sum(axis=1))[:, None]
        masks = None
        if b["strap"]["anchors"]:
            masks = tuple(np.isin(F, vm.facets(part, self.project.region_faces(a_, part))) for a_ in
                          b["strap"]["anchors"])
        try:
            geo = SR.strap_geometry(b["strap"]["limb"], z, width, fc, nv, fa, V.transpose(2, 1, 0), masks, tk)
        except ValueError as err:
            raise StudyError(f"strap at z {z * 1e3:.0f} mm: {err}", where=where) from err
        if d.get("length") not in (None, ""):
            L0, frm = num(d["length"], "m", "length"), "given"
        else:
            L0, frm = geo["L0_m"], f"wearer {b['strap']['segment']}: arc around the limb + the two run-ins"
        if L0 <= 0:
            raise StudyError("strap: the free length must be > 0", where=where)
        return {"where": where, "z": z, "width": width, "EA": EA, "T0": T0, "L0": L0, "length_from": frm,
                "geo": geo, "facet_ids": F}

    def _structural(self, info: dict) -> dict | None:
        """results.structural (r105): for a displacement equation with a structural_report block or a foundation
        boundary condition, the rigid motion and the part's own deformation, the stress (max, p99, the share over
        the limit), each foundation's state, and the limits judged on the deformation."""
        from skfem import FacetBasis

        from . import structural as SR

        e = info["eq"]
        sr = (e.doc or {}).get("structural_report")
        fbs = [b for b in self.bcs if b["eq"].id == e.id and b.get("foundation")]
        if not sr and not fbs and not info.get("straps"):
            return None
        where = f"equations.{e.id}.structural_report"
        sr = sr or {}
        S = info["sol"]
        basis = S.asm.basis
        mesh = basis.mesh
        U = np.asarray(S.U[-1])
        out: dict = {"equation": e.id}
        why: list = []
        # rigid motion and deformation, on the vertices of the solved elements
        tind = np.arange(mesh.t.shape[1]) if basis.tind is None else np.asarray(basis.tind)
        t = np.asarray(mesh.t)[:, tind]
        ids, w = SR.vertex_weights(np.asarray(mesh.p), t)
        nd = np.asarray(basis.nodal_dofs)
        X, Uv = np.asarray(mesh.p)[:, ids].T, U[nd[:, ids]].T
        pts = {}
        for k, v in (sr.get("points") or {}).items():
            try:
                pts[k] = SR.parse_point(v, quantity)
            except (ValueError, TypeError) as err:
                raise StudyError(f"{where}.points.{k}: {err}")
        rm, de = SR.rigid_report(X, Uv, w, pts)
        out["max_displacement_m"] = float(np.linalg.norm(Uv, axis=1).max())
        out["deformation"], out["rigid_motion"] = de, rm
        # a fixed support (dirichlet or rigid) defines the frame: the displacement is then all deformation, and
        # removing a best fit would take out real bending (a clamped cantilever's tip). Only a part riding on
        # springs alone moves as a body (trial2-db's ruling, the cuff on its thigh pad)
        fixed = any(b["eq"].id == e.id and b["type"] in ("dirichlet", "rigid") for b in self.bcs)
        out["displacement_judged_on"] = ("raw: a fixed support holds the part" if fixed else
                                         "deformation: no fixed support (springs or foundations only)")
        judged = out["max_displacement_m"] if fixed else de["max_m"]
        # stress: isotropic elasticity from the report's E and nu
        if sr.get("E") is not None and sr.get("nu") is not None:
            E = self._const_of(e, sr["E"], f"{where}.E")
            nu = self._const_of(e, sr["nu"], f"{where}.nu")
            uh = basis.interpolate(U)
            G_ = np.asarray(uh.grad)
            eps = 0.5 * (G_ + G_.transpose(1, 0, 2, 3))
            lam, mu = E * nu / ((1 + nu) * (1 - 2 * nu)), E / (2 * (1 + nu))
            tr_ = eps[0, 0] + eps[1, 1] + eps[2, 2]
            sig = 2 * mu * eps
            for k in range(3):
                sig[k, k] += lam * tr_
            trs = (sig[0, 0] + sig[1, 1] + sig[2, 2]) / 3
            for k in range(3):
                sig[k, k] -= trs
            vmis = np.sqrt(1.5 * (sig * sig).sum(axis=(0, 1)))
            dxq = np.asarray(basis.dx)
            Xq = np.asarray(basis.global_coordinates().value)
            ie_, iq_ = np.unravel_index(int(np.argmax(vmis)), vmis.shape)
            out["max_von_mises_Pa"] = float(vmis.max())
            out["max_von_mises_at_m"] = [float(v) for v in Xq[:, ie_, iq_]]
            out["p99_von_mises_Pa"] = SR.weighted_percentile(vmis, dxq, 0.99)
            out["stress_note"] = ("p99: the volume-weighted 99th percentile over quadrature points, the robust "
                                  "figure; the max is a single quadrature point, sensitive to corners and joins")
        lim = sr.get("limits") or {}
        verdict = {}
        if lim.get("stress") and "max_von_mises_Pa" in out:
            sl = float(quantity(lim["stress"]).to("Pa").magnitude)
            verdict["stress"] = "pass" if out["max_von_mises_Pa"] <= sl else "fail"
            out["over_stress_limit_volume_fraction"] = float((dxq * (vmis > sl)).sum() / dxq.sum())
            if verdict["stress"] == "fail":
                why.append(f"{out['over_stress_limit_volume_fraction']:.1%} of the part is over the stress limit; "
                           f"p99 {out['p99_von_mises_Pa'] / 1e6:.3g} MPa, worst {out['max_von_mises_Pa'] / 1e6:.3g} "
                           f"MPa at ({', '.join(f'{c * 1e3:.0f}' for c in out['max_von_mises_at_m'])}) mm")
        if lim.get("displacement"):
            dl = float(quantity(lim["displacement"]).to("m").magnitude)
            verdict["displacement"] = "pass" if judged <= dl else "fail"
            if verdict["displacement"] == "fail":
                why.append(f"the part deforms {de['max_m'] * 1e3:.3g} mm (rigid motion removed) at "
                           f"({', '.join(f'{c * 1e3:.0f}' for c in de['at_m'])}) mm" if not fixed else
                           f"displacement {judged * 1e3:.3g} mm (a fixed support holds the part)")
        if verdict:
            verdict["overall"] = "fail" if "fail" in verdict.values() else "pass"
            out["limits"] = verdict
        # foundations
        if fbs:
            fl = []
            for b in fbs:
                fac = np.asarray(info["vm"].facets(b["part"], b["faces"], True), dtype=np.int64)
                fb = FacetBasis(mesh, basis.elem, facets=fac, intorder=S.asm.intorder)
                ub = fb.interpolate(U)
                un = (np.asarray(ub.value) * np.asarray(fb.normals.value)).sum(axis=0)
                fr = SR.foundation_report(b["foundation"], un, np.asarray(fb.dx))
                fd = b["foundation"]
                nn_ = np.asarray(fb.normals.value)
                uu_ = np.asarray(ub.value)
                tr_ = -fd["kw"] * un * nn_ - fd["kt"] * (uu_ - un * nn_)
                fr["force_N"] = [float(v) for v in (tr_ * np.asarray(fb.dx)).sum(axis=(1, 2))]
                fl.append({"on": b["on"], "patch": fd["patch"], "level": fd["level"], "source": fd["source"], **fr})
                why.extend(f"{b['on']}: {w_}" for w_ in fr.get("warnings", []))
            out["foundation"] = fl
        if info.get("straps"):
            lg = getattr(S.asm, "strap_log", None) or {}
            sl_ = []
            for i_, s_ in enumerate(info["straps"]):
                for en in s_["geo"]["ends"]:
                    fb = FacetBasis(mesh, basis.elem, facets=s_["facet_ids"][en["facets"]], intorder=S.asm.intorder)
                    ub = np.asarray(fb.interpolate(U).value)
                    dx_ = np.asarray(fb.dx)
                    um = (ub * dx_).sum(axis=(1, 2)) / dx_.sum()
                    en["u_along_mm"] = float(um @ en["direction"]) * 1e3
                T_ = float(lg["tension_N"][i_]) if lg else 0.0
                rep_ = SR.strap_report(s_["geo"], s_["z"], s_["width"], s_["EA"], s_["T0"], s_["L0"], T_,
                                       bool(lg["active"][i_]) if lg else False,
                                       -float(lg["g_dot_u"][i_]) if lg else 0.0, s_["length_from"])
                sl_.append({"where": s_["where"], **rep_})
                why.extend(rep_.get("warnings", []))
            out["straps"] = sl_
            out["strap_active_set_passes"] = int(lg.get("passes", 0)) if lg else 0
        if why:
            out["why"] = "; ".join(why)
        return out

    def _verify_topology(self, e: Eq, pt: str, tb: dict, stl_path: str, E: float, nu: float) -> dict:
        """Contract section 39: a normal linear elasticity solve on the extracted design. A shadow project
        swaps the design part for the mesh solid (same id); every region on that part is remapped onto the
        new part's faces by geometric coincidence; the study runs without its topology block, with the
        stress defined as plain isotropic elasticity from the block's E and nu."""
        import copy as _copy
        import time as _time

        from build123d import Vector

        from . import geometry as G

        t0 = _time.time()
        orig = self.project.built(pt)
        q = self.project.shadow({})
        for part in q.doc["parts"]:
            if part["id"] == pt:
                part["features"] = [{"op": "mesh_solid", "id": "m1", "file": stl_path}]
        q._invalidate(mark_stale=False)
        new = q.built(pt)
        if new.shape is None:
            raise StudyError(f"the extracted surface did not build into a solid: {new.errors}")
        tol = 1e-6
        mapped, unmapped = {}, []
        for rn, r in list(q.doc.get("regions", {}).items()):
            if r["part"] != pt:
                continue
            try:
                ofaces = [orig.faces[i] for i in G.select_faces(orig, r["select"])]
            except NameError:
                raise  # a bug, never a fallback (silent-except audit, F14)
            except Exception:
                ofaces = []
            hits = [j for j, f in enumerate(new.faces) if ofaces and _on_region_faces(f, ofaces, tol)]
            if hits:
                q.doc["regions"][rn] = {"part": pt, "select": "|".join(f"face:{j}" for j in hits)}
                a0 = sum(float(of.area) for of in ofaces)
                a1 = sum(float(new.faces[j].area) for j in hits)
                mapped[rn] = {"faces": len(hits), "area_ratio": a1 / a0 if a0 > 0 else None}
            else:
                del q.doc["regions"][rn]
                unmapped.append(rn)
        q._invalidate(mark_stale=False)
        used = {b_.get("on") for b_ in self.study.get("boundary_conditions", [])}
        lost = sorted(r for r in unmapped if r in used)
        if lost:
            raise StudyError(f"load/support regions {lost} have no material on the design (add them to keep)")
        s2 = _copy.deepcopy(self.study)
        s2["id"] = f"{self.sid}__verify"
        for eq in s2["equations"]:
            if eq.get("id") == e.id:
                eq.pop("topology", None)
                # r105: the same structural report an ordinary verification study gets (rigid motion, deformation,
                # p99, foundations); the limits are judged below, as before, but displacement on the deformation
                eq["structural_report"] = {"E": tb["E"], "nu": tb["nu"], **({"points": tb["points"]}
                                                                            if tb.get("points") else {})}
        stress = tb["stress"]
        s2.setdefault("definitions", [])
        s2["definitions"] = [d for d in s2["definitions"] if d.get("name") != stress] + [
            {"name": "lam__v", "expr": f"({tb['E']})*({tb['nu']})/((1 + ({tb['nu']}))*(1 - 2*({tb['nu']})))"},
            {"name": "mu__v", "expr": f"({tb['E']})/(2*(1 + ({tb['nu']})))"},
            {"name": stress, "expr": f"lam__v*tr(sym_grad({e.unknown}))*I + 2*mu__v*sym_grad({e.unknown})"}]
        s2.pop("requirements", None)
        s2.pop("checks", None)
        s2["outputs"] = [o for o in s2.get("outputs", []) if o.get("quantity") == e.unknown]
        vr = StudyRun(q, s2)
        vr._no_verify = True
        vres = vr.solve()
        if vres.get("status") not in ("ok", "warn", "solved", None) and not vr.last_run:
            raise StudyError(f"verification study did not solve: {vres.get('status')}")
        info = next(i for i in vr.last_run["pde"] if i["eq"].id == e.id)
        S = info["sol"]
        basis = S.asm.basis
        uh = basis.interpolate(S.U[-1])
        G_ = np.asarray(uh.grad)  # (3, 3, nel, nqp)
        eps = 0.5 * (G_ + G_.transpose(1, 0, 2, 3))
        lam, mu = E * nu / ((1 + nu) * (1 - 2 * nu)), E / (2 * (1 + nu))
        tr_ = eps[0, 0] + eps[1, 1] + eps[2, 2]
        sig = 2 * mu * eps
        for k in range(3):
            sig[k, k] += lam * tr_
        dev = sig.copy()
        trs = (sig[0, 0] + sig[1, 1] + sig[2, 2]) / 3
        for k in range(3):
            dev[k, k] -= trs
        vmis = np.sqrt(1.5 * (dev * dev).sum(axis=(0, 1)))
        energy = float(((sig * eps).sum(axis=(0, 1)) * np.asarray(basis.dx)).sum())
        Un = np.asarray(uh.value)  # (3, nel, nqp)
        umax = float(np.sqrt((Un ** 2).sum(axis=0)).max())  # at quadrature points, so slightly below nodal
        Xq = np.asarray(basis.global_coordinates().value)
        dxq = np.asarray(basis.dx)
        ie_, iq_ = np.unravel_index(int(np.argmax(vmis)), vmis.shape)
        umag_ = np.sqrt((Un ** 2).sum(axis=0))
        je_, jq_ = np.unravel_index(int(np.argmax(umag_)), umag_.shape)
        # compliance = the external work f.u, as the optimiser reports it. The strain energy in the part alone
        # misses what an elastic support (a traction spring such as -k*u on a pad) stores: for the trial2 cuff,
        # held only by a thigh-pad foundation, it said 215 J against 532 J for the whole solid domain.
        work = float(-np.asarray(S.asm.load(S.times[-1])) @ np.asarray(S.U[-1]))
        out = {"max_von_mises_Pa": float(vmis.max()), "max_displacement_m": umax, "compliance": work,
               "strain_energy_in_part": energy,
               "max_von_mises_at_m": [float(v) for v in Xq[:, ie_, iq_]],
               "max_displacement_at_m": [float(v) for v in Xq[:, je_, jq_]],
               "elements": int(info["nelem"]), "dofs": int(info["ndofs"]), "regions_mapped": mapped,
               "regions_unmapped": unmapped, "seconds": round(_time.time() - t0, 1),
               "note": "linear elastic solve on the extracted part (solid material, no density); "
                       "stress is the quadrature-point maximum, sensitive to faceted corners"}
        st_ = next((x_ for x_ in vres.get("structural") or [] if x_.get("equation") == e.id), None)
        if st_:
            for k_ in ("deformation", "rigid_motion", "p99_von_mises_Pa", "foundation", "displacement_judged_on"):
                if k_ in st_:
                    out[k_] = st_[k_]
        lim = tb.get("limits") or {}
        verdict = {}
        if lim.get("displacement"):
            # r105 (trial2-db's ruling): the limit is on what the part itself deforms, the rigid motion removed
            # (a part on a soft foundation moves as a body: trial2's cuff showed 196 mm, mostly rigid);
            # max_displacement_m stays the raw figure
            d = float(quantity(lim["displacement"]).to("m").magnitude)
            dm_ = umax if (out.get("displacement_judged_on") or "raw").startswith("raw") else (
                (out.get("deformation") or {}).get("max_m", umax))
            verdict["displacement"] = "pass" if dm_ <= d else "fail"
        if lim.get("stress"):
            sl = float(quantity(lim["stress"]).to("Pa").magnitude)
            verdict["stress"] = "pass" if vmis.max() <= sl else "fail"
            out["over_stress_limit_volume_fraction"] = float((dxq * (vmis > sl)).sum() / dxq.sum())
        if work < 0 and abs(work) > 1e-6 * abs(energy):
            # K (plus any spring) is positive semi-definite, so f.u < 0 is impossible for a solve that converged:
            # the part is a near-mechanism or the linear solve failed (bracket at 3 iterations: f.u = -3.3e9).
            # Never a silent pass (manager-18, 2026-12-08)
            out["solve_suspect"] = (f"the verification solve is not trustworthy: the external work f.u is negative "
                                    f"({work:.3g}), so the extracted part is near a mechanism or the linear solve "
                                    "failed; its stresses and displacements mean nothing")
            verdict["solve"] = "fail"
        verdict["overall"] = ("fail" if "fail" in verdict.values() else "pass") if verdict else "no_limits"
        partial = {rn: m["area_ratio"] for rn, m in mapped.items()
                   if rn in used and m["area_ratio"] is not None and m["area_ratio"] < 0.99}
        w_, note_ = _region_warnings(partial, self.study.get("boundary_conditions", []), e.id, self.SUPPORT_MIN)
        if w_:
            out["warning"] = w_
        if note_:
            out["support_note"] = note_
        out["limits"] = verdict
        return out

    def _guess_info(self, e: Eq, refine: float) -> dict:
        """A loop field before its first solve: its guess/initial value, frozen."""
        from types import SimpleNamespace

        from skfem import Basis, ElementTetP1, ElementTetP2, ElementVector

        u = self.base[e.unknown]
        q = self.quantities[e.unknown]
        vm = self._mesh(getattr(e, "mesh_parts", e.parts), refine)
        order = int(self.study.get("solver", {}).get("order", 1 if u.shape == () else 2))
        el = ElementTetP2() if order == 2 else ElementTetP1()
        if u.shape != ():
            el = ElementVector(el)
        basis = Basis(vm.mesh, el)
        g = q.get("guess", q.get("initial"))
        U = np.zeros(basis.N)
        if g is not None:
            lf = self._bc_value(g, self._symtab_with(e.symtab, {}), e, u.dim, u.shape, f"quantities.{e.unknown}")
            if u.shape == ():
                U[:] = float(sp.sympify(lf.const[()]).subs({x: 0 for x in sp.sympify(lf.const[()]).free_symbols}))
        asm = SimpleNamespace(elem=el, basis=basis, active_tets=np.arange(vm.mesh.nelements))
        return {"eq": e, "vm": vm, "sol": fem.Solution(asm, [0.0], [U]),
                "comp": SimpleNamespace(ncomp=1 if u.shape == () else u.shape[0]), "guess": True}

    def _picard(self, comp, known, fields, pde_info, refine, t_end, steps, tgrid, prog):
        """Two-way coupling: solve the loop's equations in turn until the largest
        relative change of any loop field or scalar is below tol."""
        cfg = self.study.get("solver", {}).get("picard", {}) or {}
        tol = float(cfg.get("tol", 1e-6))
        max_iter = int(cfg.get("max_iter", 50))
        relax = cfg.get("relax", 1.0)
        aitken = relax == "aitken"
        w = 1.0 if aitken else float(relax)
        pdes = [e for e in comp if e.kind == "pde"]
        algs = [e for e in comp if e.kind == "algebraic"]
        if any(getattr(e, "compiled", None) is not None and e.compiled.has_dt for e in pdes):
            return self._picard_transient(comp, known, fields, pde_info, refine, t_end, steps, prog,
                                          tol, max_iter, aitken, w)
        for e in pdes:
            fields.setdefault(e.unknown, self._guess_info(e, refine))
        hist, r_prev, x_prev = [], None, None
        for it in range(1, max_iter + 1):
            old = {e.unknown: fields[e.unknown]["sol"].U[-1].copy() for e in pdes}
            old_s = {e.unknown: np.atleast_1d(np.asarray(known.get(e.unknown, 0.0), dtype=float)).copy() for e in algs}
            for e in pdes:
                fields[e.unknown] = self._solve_pde(e, known, refine, t_end, steps, lambda f, m: None, fields)
            if algs:
                known.update(self._solve_alg(algs, known, fields, tgrid))
            # stacked update vector r = new - old, for the change and for Aitken
            parts_new = [fields[e.unknown]["sol"].U[-1] for e in pdes] + [np.atleast_1d(np.asarray(known[e.unknown], float)) for e in algs]
            parts_old = [old[e.unknown] for e in pdes] + [old_s[e.unknown] for e in algs]
            changes = []
            for a, b in zip(parts_new, parts_old):
                scale = max(float(np.abs(a).max()), 1e-300)
                changes.append(float(np.abs(a - b).max()) / scale)
            r = np.concatenate([a - b for a, b in zip(parts_new, parts_old)])
            if aitken and r_prev is not None:
                dr = r - r_prev
                den = float(dr @ dr)
                if den > 0:
                    w = -w * float(r_prev @ dr) / den
                    w = float(min(max(w, 0.05), 2.0))
            r_prev = r
            if w != 1.0 and it > 1:
                for e, b in zip(pdes, parts_old[:len(pdes)]):
                    S = fields[e.unknown]["sol"]
                    S.U[-1] = b + w * (S.U[-1] - b)
                for e, b in zip(algs, parts_old[len(pdes):]):
                    v = np.atleast_1d(np.asarray(known[e.unknown], float))
                    known[e.unknown] = (b + w * (v - b)) if v.size > 1 else float((b + w * (v - b))[0])
            hist.append(round(max(changes), 12))
            prog(min(0.95, it / max_iter), f"coupled loop iteration {it}: change {max(changes):.2e}")
            if max(changes) < tol:
                break
        else:
            raise StudyError(f"the coupled loop {[e.id for e in comp]} did not converge in {max_iter} iterations; "
                             f"change history {hist}", "solver")
        for e in pdes:
            pde_info.append(fields[e.unknown])
        self._coupling.append({"loop": [e.id for e in comp], "iterations": len(hist), "residuals": hist,
                               "relax": "aitken" if aitken else w, "tol": tol})

    def _picard_transient(self, comp, known, fields, pde_info, refine, t_end, steps, prog, tol, max_iter, aitken, w0):
        """Two-way coupling through transient PDEs: within each time step, the
        loop's equations are solved in turn (each sees its partners' latest
        values at that step) until the largest relative change of any member's
        step value is below tol; then the step is accepted. Steady members are
        solved quasi-statically at every step."""
        pdes = list(comp)
        # 1. placeholder histories: partners reference these list objects, which the steppers fill in place
        for e in pdes:
            fields[e.unknown] = self._guess_info(e, refine)
        steppers, infos = {}, {}
        for e in pdes:
            P, info = self._solve_pde(e, known, refine, t_end, steps, lambda f, m: None, fields, build_only=True)
            steppers[e.unknown] = fem.Stepper(P, Us=fields[e.unknown]["sol"].U)
            infos[e.unknown] = info
        # 2. point every partner reference at the real element, active parts and time list
        for e in pdes:
            for kf in steppers[e.unknown].P.known:
                st = steppers.get(kf.name)
                if st is None:
                    continue
                kf.elem, kf.times = st.asm.elem, st.times
                act = st.asm.active_tets
                kf.active = None
                if len(act) < st.asm.basis.mesh.nelements:
                    kf.active = np.zeros(st.asm.basis.mesh.nelements, dtype=bool)
                    kf.active[act] = True
        for e in pdes:
            fields[e.unknown] = {**infos[e.unknown], "sol": steppers[e.unknown].solution,
                                 "ndofs": steppers[e.unknown].asm.basis.N, "nelem": infos[e.unknown]["vm"].mesh.nelements}
        order = [steppers[e.unknown] for e in pdes]

        def change(new, old):
            return max(float(np.abs(a - b).max()) / max(float(np.abs(a).max()), 1e-300) for a, b in zip(new, old))

        # 3. step 0: steady members against their partners' initial values (iterated if they couple)
        steady = [st for st in order if not st.transient]
        it0 = 0
        if steady:
            for it0 in range(1, max_iter + 1):
                old = [st.Us[0].copy() for st in steady]
                for st in steady:
                    st.redo_initial()
                if change([st.Us[0] for st in steady], old) < tol:
                    break
            else:
                raise StudyError(f"the coupled loop {[e.id for e in pdes]} did not converge at t = 0 in {max_iter} "
                                 "iterations", "solver")
        for st in order:
            if st.transient and not st.asm.nonlinear:
                st.asm.ctx.forget(0)
                st.asm.ctx.tindex = 0
                st.K, st.L_old = st.asm.stiffness(0.0), st.asm.load(0.0)
        # 4. march: within-step fixed-point iteration
        per_step, worst = [], (0, [])
        for n in range(1, steps + 1):
            w, r_prev = w0, None
            hist = []
            prev_it = [st.Us[n - 1].copy() for st in order]  # the first iterate starts from the last step
            for it in range(1, max_iter + 1):
                for st in order:
                    st.step(n)
                new = [st.Us[n] for st in order]
                r = np.concatenate([a - b for a, b in zip(new, prev_it)])
                if aitken and r_prev is not None:
                    dr = r - r_prev
                    den = float(dr @ dr)
                    if den > 0:
                        w = float(min(max(-w * float(r_prev @ dr) / den, 0.05), 2.0))
                r_prev = r
                if w != 1.0 and it > 1:
                    for st, b in zip(order, prev_it):
                        st.Us[n] = b + w * (st.Us[n] - b)
                    new = [st.Us[n] for st in order]
                c = change(new, prev_it)
                hist.append(c)
                if c < tol:
                    break
                prev_it = [u.copy() for u in new]
            else:
                raise StudyError(f"the coupled loop {[e.id for e in pdes]} did not converge at step {n} "
                                 f"(t = {order[0].grid[n]:.4g} s) in {max_iter} iterations; change history "
                                 f"{[round(h, 12) for h in hist]}", "solver")
            for st in order:
                st.accept(n)
            per_step.append(len(hist))
            if len(hist) > len(worst[1]):
                worst = (n, [round(h, 12) for h in hist])
            if n % max(1, steps // 20) == 0:
                prog(0.1 + 0.85 * n / steps, f"step {n}/{steps}: {len(hist)} loop iterations")
        for e in pdes:
            st = steppers[e.unknown]
            fields[e.unknown]["newton"] = getattr(st.asm, "newton_log", None)
            pde_info.append(fields[e.unknown])
        self._coupling.append({"loop": [e.id for e in pdes], "transient": True, "steps": steps,
                               "iterations_per_step": per_step, "max_iterations": max(per_step) if per_step else 0,
                               "mean_iterations": float(np.mean(per_step)) if per_step else 0.0,
                               "step0_iterations": it0, "worst_step": worst[0], "residuals": worst[1],
                               "relax": "aitken" if aitken else w0, "tol": tol})

    def _solve_eigen(self, e: Eq, subs, vm, bcs, order, known_fields, prog) -> dict:
        lamn, nm, shift = e.eigen
        lam = sp.Symbol(lamn)
        ks, ms = [], []
        for sb in subs:
            kc, mc = fem.split_eigen(sb.comp, lam)
            ks.append(fem.Sub(sb.part, kc, sb.elements))
            ms.append(fem.Sub(sb.part, mc, sb.elements))
        if any(b.kind == "flux" and any(sp.sympify(v).has(lam) for v in list(b.g.const.flat) +
                                        [q for c in b.g.coef.values() for q in c.flat]) for b in bcs):
            raise NotSupported("the eigenvalue in a boundary condition", where=f"equations.{e.id}")
        PK = fem.Problem(ks, vm.mesh, bcs, order, known=known_fields, mesh_h=vm.size)
        PM = fem.Problem(ms, vm.mesh, [b for b in bcs if b.kind == "dirichlet"], order, known=known_fields,
                         mesh_h=vm.size)
        prog(0.2, f"eigen: {nm} modes")
        try:
            vals, vecs, method, asm = fem.solve_eigen(PK, PM, nm, shift)
        except StudyError:
            raise
        except Exception as err:
            raise StudyError(f"eigensolver failed on {e.id!r}: {type(err).__name__}: {err}", "solver") from err
        if len(vals) < nm:
            raise StudyError(f"the eigensolver returned {len(vals)} of the {nm} requested modes "
                             f"(mesh too coarse for that many?)", "solver", where=f"equations.{e.id}")
        S = fem.Solution(asm, [float(k) for k in range(1, len(vals) + 1)], vecs)
        info = {"eq": e, "comp": ks[0].comp, "vm": vm, "sol": S, "bcs": bcs, "ndofs": asm.basis.N,
                "nelem": vm.mesh.nelements, "eigen": [float(v) for v in vals], "axis": "modes", "method": method}
        if ks[0].comp.shape == (3,):
            # effective modal mass fraction per direction, from mass-normalised shapes
            am = fem.Assembler(PM)
            Mf = am.stiffness(0.0)
            if Mf.diagonal().sum() < 0:
                Mf = -Mf
            N = asm.basis.N
            comp_of = np.arange(N) % 3
            part = []
            for x in vecs:
                row = {}
                for d, name in enumerate("xyz"):
                    r = (comp_of == d).astype(float)
                    tot = float(r @ (Mf @ r))
                    g = float(x @ (Mf @ r))
                    row[name] = g * g / tot if tot > 0 else 0.0
                part.append(row)
            info["participation"] = part
        return info

    # -------------------------------------------------------------- scalars
    def _grid_array(self, g):
        """np.asarray(g), cached per list object: _env runs once per step and series times are lists (they go
        into the results), so converting the whole list every step made a run O(steps^2) (exo-trial F14:
        3.8 s of 5000 steps went to asarray). The cache holds the list itself, so a replaced list misses."""
        if isinstance(g, np.ndarray):
            return g
        cache = self.__dict__.setdefault("_grid_cache", {})
        hit = cache.get(id(g))
        if hit is not None and hit[0] is g and len(hit[1]) == len(g):
            return hit[1]
        arr = np.asarray(g)
        cache[id(g)] = (g, arr)
        return arr

    def _env(self, st: dict, known: dict, ti: int | None, t: float | None = None) -> dict:
        """Values at one evaluation point. Series are looked up by TIME when t
        is given (series may live on different grids: a quasi-static field
        solved only "at" 2 times next to a 61-step transient), else by index."""
        env = {}
        grid0 = getattr(self, "_tgrid", None)
        for n, s in st.items():
            if s.role in ("parameter", "constant", "material", "geometry", "chem", "table"):
                env[n] = s.value
            elif s.role == "scalar" and n in known:
                v = known[n]
                if not isinstance(v, np.ndarray) or v.ndim != 1:
                    env[n] = v
                    continue
                g = self._series_times.get(n) if hasattr(self, "_series_times") else None
                g = self._grid_array(g if g is not None else grid0) if (g is not None or grid0 is not None) else None
                if t is not None and g is not None and len(g) == len(v):
                    env[n] = float(np.interp(t, g, v))
                elif ti is not None and ti < len(v):
                    env[n] = v[ti]
                else:
                    env[n] = v[-1]
        return env

    def _integrals(self, e: Eq, fields: dict, known: dict, tgrid) -> tuple[sp.Expr, dict]:
        """Replace each integral(...) in e by a symbol; return symbol -> values (float or per-time array)."""
        repl, vals = {}, {}
        for key, (fld, region) in e.parsed.flux.items():
            info = fields.get(fld)
            if info is None:
                raise StudyError(f"flux({fld}, {region}) needs {fld!r} solved first", "solver")
            part = self.project.region_part(region)
            faces = self.project.region_faces(region, part)
            v = consistent_flux(info, info["vm"].facets(part, faces, True))
            vals[key] = (v[:, 0] if v.shape[1] == 1 else v) if v.shape[0] > 1 else (v[0, 0] if v.shape[1] == 1 else v[0])
            if v.shape[0] > 1:
                self._series_times[key] = list(info["sol"].times)
                self._series_axis[key] = info.get("axis", "times")
        for key, (fn_, fld, region) in (getattr(e.parsed, "fext", None) or {}).items():
            info = fields.get(fld)
            if info is None:
                raise StudyError(f"{fn_}({fld}, {region}) needs {fld!r} solved first", "solver")
            from .requirements import field_extreme

            per = field_extreme(self.project, info, fn_, region)
            vals[key] = per if len(per) > 1 else float(per[0])
            if len(per) > 1:
                self._series_times[key] = list(info["sol"].times)
                self._series_axis[key] = info.get("axis", "times")
        res_ = e.parsed.residual
        nodes = [(n_, None) for n_ in find_ops(res_, "integral")] + \
            [(n_, "max") for n_ in find_ops(res_, "__xmax")] + [(n_, "min") for n_ in find_ops(res_, "__xmin")]
        for k, (node, reduce_) in enumerate(nodes):
            inner, rkey = node.args
            rname = e.parsed.regions[rkey.name]
            fnames = sorted(n for n in (s.name for s in inner.free_symbols) if n in fields)
            if len(fnames) > 1 and len({id(fields[n]["vm"]) for n in fnames}) > 1:
                raise NotSupported(f"integral over fields on different meshes: {node}")
            sym = sp.Symbol(f"__int{k}")
            repl[node] = sym
            if fnames:
                info = fields[fnames[0]]
                fld = fnames[0]
            else:
                info, fld = None, None
            part = self.project.region_part(rname)
            vol = self.project.is_part(rname)
            if info is None:
                # integral of a known expression (e.g. integral(1, R), the mesh
                # measure): integrate on the same mesh a field would use
                from skfem import ElementTetP1

                vm = self._mesh([part], self._refine)
                facets = None if vol else vm.facets(part, self.project.region_faces(rname, part), True)
                st = self._material_overlay({s.name for s in inner.free_symbols}, part, f"equations.{e.id}")
                vals[sym.name] = integrate(inner, vm.mesh, ElementTetP1(), None, facets,
                                           self._env(st, known, None), None, 0.0,
                                           elements=vm.part_tets[part] if vol else None, reduce=reduce_)
                continue
            if part not in info["eq"].parts:
                raise StudyError(f"integral over {rname!r} but field {fld!r} lives on {info['eq'].parts}")
            vm, S = info["vm"], info["sol"]
            facets = None if vol else vm.facets(part, self.project.region_faces(rname, part), True)
            elements = vm.part_tets[part] if vol else None
            st = self._material_overlay({s.name for s in inner.free_symbols}, part, f"equations.{e.id}")
            out = []
            # fields on different time grids (a quasi-static field solved only
            # "at" some times): integrate on the shortest grid, the others
            # interpolated linearly in time onto it
            infos = [fields[n] for n in fnames]
            grid_info = min(infos, key=lambda i: len(i["sol"].times))
            times = list(grid_info["sol"].times)
            if reduce_ is None and inner == sp.Symbol(fld) and len(fnames) == 1 and getattr(info["comp"], "ncomp", 1) == 1:
                # the integral of the bare field is linear in its dofs: one weight vector, one dot per step
                from .post import linear_weights

                wv = linear_weights(vm.mesh, S.asm.basis.elem, facets, elements)
                out = [complex(wv @ _field_at(S, t)) if np.iscomplexobj(S.U[0]) else float(wv @ _field_at(S, t))
                       for t in times]
                vals[sym.name] = np.array(out) if len(out) > 1 else out[0]
                if len(times) > 1:
                    self._series_times[sym.name] = times
                    self._series_axis[sym.name] = grid_info.get("axis", "times")
                continue
            for ti, t in enumerate(times):
                U = _field_at(S, t)
                env = self._env(st, known, ti if len(times) > 1 else None, t if len(times) > 1 else None)
                more = [(n, o["sol"].asm.elem, _field_at(o["sol"], t)) for n, o in zip(fnames[1:], infos[1:])]
                out.append(integrate(inner, vm.mesh, S.asm.basis.elem, U, facets, env, fld, t, elements=elements,
                                     more=more, reduce=reduce_))
            vals[sym.name] = np.array(out) if len(out) > 1 else out[0]
            if len(times) > 1:
                self._series_times[sym.name] = times
                self._series_axis[sym.name] = grid_info.get("axis", "times")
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
        # a 1-D flux value is a vector (steady vector field) or a time series (transient scalar)
        vector_extra = {n for n, v in extra.items() if n.startswith("__flux_") and np.ndim(v) == 1
                        and not _is_series_flux(n, comp, fields)}
        series = [n for n in list(known) + list(extra)
                  if isinstance((known | extra).get(n), np.ndarray) and n not in vector_extra]
        used_series = [n for n in series if any(sp.Symbol(n) in r.free_symbols for r in residuals)]
        nt = None
        grid = None
        tsym = COORDS["t"]
        uses_t = any(tsym in r.free_symbols for r in residuals)
        if uses_t and not used_series:
            # exo-trial F4: `t` validated but was never substituted (no series input meant no grid), so the
            # solve died with an internal NameError. An equation in t is evaluated on the study's time grid.
            if tgrid is None:
                raise StudyError(f"{', '.join(unknowns)}: the equation uses t but the study has no time block",
                                 "validation")
            grid = np.asarray(tgrid)
            nt = len(grid)
        if used_series:
            grids = [np.asarray(self._series_times.get(n, tgrid)) for n in used_series]
            grid = min(grids, key=len)
            nt = len(grid)
            for n, g in zip(used_series, grids):
                if len(g) != nt or not np.allclose(g, grid):
                    src = known if n in known else extra
                    src[n] = np.interp(grid, g, np.asarray(src[n], dtype=float))

        def subs_at(ti):
            env = self._env(st_all, known, ti, float(grid[ti]) if (grid is not None and ti is not None) else None)
            for n, v in extra.items():
                if isinstance(v, np.ndarray) and v.ndim == 2:  # (times, components)
                    env[n] = v[ti if ti is not None else -1]
                elif isinstance(v, np.ndarray) and ti is not None and n not in vector_extra:
                    env[n] = v[ti]
                else:
                    env[n] = v
            sub = {}
            if uses_t:
                if grid is None or ti is None:
                    raise StudyError(f"{', '.join(unknowns)}: the equation uses t but has no time to evaluate at",
                                     "validation")
                sub[tsym] = sp.Float(float(grid[ti]))
            for r in residuals:
                for s in r.free_symbols:
                    if s.name in unknowns or s.name in COORDS:
                        continue
                    if s.name not in env:
                        raise StudyError(f"{s.name!r} has no value when solving {', '.join(unknowns)}", "solver")
                    val = env[s.name]
                    if np.ndim(val) == 1:
                        sub[s] = sp.ImmutableMatrix([sp.Float(float(c)) for c in val])
                    elif np.ndim(val):
                        raise NotSupported(f"tensor {s.name!r} in an algebraic equation")
                    elif np.iscomplexobj(val):
                        sub[s] = sp.sympify(complex(val))
                    else:
                        sub[s] = sp.Float(float(val))
            return [_eval_ops(sp.sympify(r).xreplace(sub)) for r in residuals]

        def solve_once(rs, guess):
            # linear fast path
            try:
                A, b = sp.linear_eq_to_matrix(rs, U)
                if not A.free_symbols and not b.free_symbols:
                    cplx = A.has(sp.I) or b.has(sp.I)
                    An = np.array(A, dtype=complex if cplx else float)
                    bn = np.array(b, dtype=complex if cplx else float).ravel()
                    if np.linalg.matrix_rank(An) == len(U):
                        return np.linalg.solve(An, bn)
            except (NameError, AttributeError, TypeError):
                raise  # a bug, never a fallback (silent-except audit, F14)
            except Exception:
                pass
            from scipy.optimize import root

            f = sp.lambdify([U], rs, "numpy")
            scale = np.where(np.abs(guess) > 0, np.abs(guess), 1.0)
            sol = root(lambda xs: np.array(f(xs * scale), dtype=float), guess / scale, method="hybr")
            x = sol.x * scale
            resid = np.abs(np.array(f(x), dtype=float))
            # scale: the largest additive term at the solution (substituting into
            # the whole sum collapses it to one number, the residual itself)
            subs_x = dict(zip(U, x))
            ref = max([1e-300] + [abs(float(sp.N(a.xreplace(subs_x)))) for r in rs for a in sp.Add.make_args(r)])
            if not sol.success or (resid > 1e-8 * ref + 1e-300).any():
                raise StudyError(f"could not solve {', '.join(unknowns)} (nonlinear solver: {sol.message})", "solver")
            return x

        def explicit_series():
            """One unknown, residual linear in it (a*x + b), all inputs plain real scalars per step: evaluate
            a and b for every step at once with one compiled function and return -b/a. A transient output
            such as T_flange = mean(T, face) was solved symbolically at every step (204 solve_once calls,
            most of a heat-sweep point's algebra time). Anything else returns None: the per-step path."""
            if len(U) != 1 or len(residuals) != 1:
                return None
            r = sp.sympify(residuals[0])
            x = U[0]
            from .expr import OPS as _DOMAIN_OPS  # dt, grad, div, ... : never compiled here

            if r.has(sp.I) or any(isinstance(f_, sp.Function) and type(f_).__name__ in _DOMAIN_OPS
                                  for f_ in sp.preorder_traversal(r)):
                return None
            a_ = sp.diff(r, x)
            if a_.has(x):
                return None  # nonlinear in the unknown
            b_ = sp.expand(r - a_ * x)
            syms = sorted((s_ for s_ in (a_.free_symbols | b_.free_symbols)), key=lambda s_: s_.name)
            if any(s_.name in COORDS for s_ in syms):
                return None
            cols = []
            for ti in range(nt):
                env = self._env(st_all, known, ti, float(grid[ti]))
                for n, v in extra.items():
                    if isinstance(v, np.ndarray) and v.ndim == 2:
                        return None
                    env[n] = v[ti] if (isinstance(v, np.ndarray) and n not in vector_extra) else v
                row = []
                for s_ in syms:
                    if s_.name not in env:
                        return None
                    v = env[s_.name]
                    if np.ndim(v) or np.iscomplexobj(v):
                        return None
                    row.append(float(v))
                cols.append(row)
            arr = np.array(cols, dtype=float).T if syms else np.zeros((0, nt))
            fa = sp.lambdify(syms, a_, "numpy")
            fb = sp.lambdify(syms, b_, "numpy")
            av = np.broadcast_to(np.asarray(fa(*arr), dtype=float), (nt,))
            bv = np.broadcast_to(np.asarray(fb(*arr), dtype=float), (nt,))
            if np.any(av == 0) or not np.all(np.isfinite(av)) or not np.all(np.isfinite(bv)):
                return None
            return (-bv / av).reshape(nt, 1)

        guess = np.array([_guess(self.quantities[n]) for n in unknowns])
        if nt is not None:
            try:
                fast = explicit_series()
            except (NameError, AttributeError, ImportError):
                raise  # a bug in the fast path itself: 00fe988's undefined OPS hid behind the fallback below
            except Exception:
                fast = None  # the per-step path below is the reference
            if fast is not None:
                axs = {self._series_axis.get(n, "times") for n in used_series}
                axis = "modes" if "modes" in axs else "increments" if "increments" in axs else "times"
                for n in unknowns:
                    self._series_times[n] = list(grid)
                    self._series_axis[n] = axis
                return {n: fast[:, j] for j, n in enumerate(unknowns)}
        if nt is None:
            x = solve_once(subs_at(None), guess)
            return {n: (complex(v) if np.iscomplexobj(v) and np.imag(v) != 0 else float(np.real(v))) for n, v in zip(unknowns, x)}
        out = np.zeros((nt, len(U)), dtype=complex)
        for ti in range(nt):
            x = solve_once(subs_at(ti), guess)
            out[ti] = x
            guess = np.where(x != 0, x, guess)
        axs = {self._series_axis.get(n, "times") for n in used_series}
        axis = "modes" if "modes" in axs else "increments" if "increments" in axs else "times"
        for n in unknowns:
            self._series_times[n] = list(grid)
            self._series_axis[n] = axis
        if not np.any(out.imag):
            out = out.real
        return {n: out[:, j] for j, n in enumerate(unknowns)}

    def _solve_ode(self, comp: list[Eq], known: dict, fields: dict, tgrid, progress=None) -> dict:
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

        label = "ode " + ",".join(e.id for e in odes)
        n_steps = len(tg) - 1
        t_start = _time.monotonic()
        last = [t_start]

        def fun(t, yy):
            if progress is not None:
                now = _time.monotonic()
                if now - last[0] > 0.5:  # exo-trial F14: the step count and rate, at most twice a second
                    last[0] = now
                    k = int(n_steps * (t - tg[0]) / max(tg[-1] - tg[0], 1e-300))
                    progress(k / max(n_steps, 1), f"{label}: step {k}/{n_steps} ({k / (now - t_start):.0f} steps/s)")
            dv = [np.interp(t, tg, series[s.name]) for s in dyn]
            return np.array(f(t, yy, dv), dtype=float)

        y0 = []
        for e in odes:
            v, _ = _si_value(self.quantities[e.unknown]["initial"], self.project.param_quantities())
            y0.append(float(v))
        # time.dt is the largest step the integrator may take. t_eval alone only chooses where the solution is
        # sampled: LSODA grew its step across the flat half of max(w, 0) and stepped over the next positive
        # lobe (exo-trial F5: integral 0.50 instead of 1.50, identical for dt 10, 1 and 0.1 ms).
        hmax = float(np.min(np.diff(tg))) if len(tg) > 1 else None
        r = solve_ivp(fun, (tg[0], tg[-1]), y0, t_eval=tg, method="LSODA", rtol=1e-8, atol=1e-12,
                      **({"max_step": hmax} if hmax else {}))
        if not r.success:
            raise StudyError(f"ode integration failed: {r.message}", "solver")
        took = _time.monotonic() - t_start
        self.ode_stats = {"max_step_s": hmax, "rhs_evaluations": int(r.nfev), "method": "LSODA",
                          "steps": n_steps, "seconds": round(took, 3)}
        if progress is not None:
            progress(1.0, f"{label}: {n_steps} steps in {took:.1f} s ({n_steps / max(took, 1e-9):.0f} steps/s)")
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
        cur = [i for i in run["pde"] if getattr(i["sol"].asm, "hcurl", False)]
        if cur:
            det = []
            worst = 0.0
            for info in cur:
                asm = info["sol"].asm
                U = info["sol"].U[-1]
                reg = asm.gauge_eps * (asm._Mh @ U)
                src = asm.load(0.0)
                ratio = float(np.linalg.norm(reg) / max(np.linalg.norm(src), 1e-300))
                worst = max(worst, ratio)
                det.append(f"{info['eq'].id}: curl-curl with gauge eps = {asm.gauge_eps:.3g}; the regularisation term "
                           f"is {100 * ratio:.2g}% of the source. That is the source's discrete gradient "
                           f"(non-solenoidal) part, which the gauge absorbs and curl(A) does not see (B was "
                           f"unchanged to 5 digits for eps x1e-4 on the solenoid)")
            st_ = "pass" if worst < 1e-2 else "warn"
            return {"name": name, "status": st_, "detail": "; ".join(det), "value": worst,
                    "gauge_share": worst}
        if all(i.get("axis") == "modes" for i in run["pde"]):
            return {"name": name, "status": "not_run", "detail": "an eigenproblem has no source/flux balance"}
        checked = 0
        for info in run["pde"]:
            if info.get("axis") == "modes":
                details.append(f"{info['eq'].id}: an eigenproblem has no source/flux balance")
                continue
            if info.get("topology"):
                details.append(f"{info['eq'].id}: topology design (SIMP-scaled stiffness); the elastic balance of "
                               f"the compiled operator does not apply")
                continue
            if info.get("plastic"):
                rp = info["plastic"]
                details.append(f"{info['eq'].id}: plastic equilibrium solved by Newton to the residual tolerance in "
                               f"{rp['increments']} increments (max {max(rp['newton_iterations'])} iterations, "
                               f"{rp['cutbacks']} cutbacks); the elastic source/flux balance does not apply")
                continue
            try:
                r, d, g = _pde_balance(info, self.project)
            except Exception as err:
                return {"name": name, "status": "not_run", "detail": f"could not evaluate balance: {err}"}
            worst, gap = max(worst, r), max(gap, g)
            details.append(d)
            checked += 1
        if not checked:
            # nothing was balanced: not a pass (a not_run never counts toward "all checks passed")
            return {"name": name, "status": "not_run",
                    "detail": "not run: no equation here has a source/flux balance; " + "; ".join(details)}
        st = "fail" if worst > BAL_FAIL else "warn" if (worst > BAL_WARN or gap > GAP_WARN) else "pass"
        if st == "warn" and gap > GAP_WARN and worst <= BAL_WARN:
            details.append("balanced, but boundary flux is under-resolved where the gap is large: "
                           "refine the mesh there before trusting a flux read from the gradient")
        return {"name": name, "status": st, "detail": "; ".join(details), "value": float(worst), "flux_gap": float(gap)}

    def _requirement_checks(self, base: dict) -> list:
        """req:<id> checks: geometry requirements always, performance ones
        when this study's quantities appear in them (contract 23.2), and the
        generated workshop requirements when the project names a workshop (section 37)."""
        wk = []
        if self.project.doc.get("workshop"):
            from . import workshop

            try:
                wk = [{"name": f"req:{w['id']}", "status": w["status"], "detail": w["detail"]}
                      for w in workshop.requirements(self.project)]
            except Exception as err:
                wk = [{"name": "req:workshop", "status": "not_run", "detail": f"cannot evaluate: {err}"}]
        reqs = [r for r in self.project.doc.get("requirements", []) if r.get("expr")]
        # exo-trial F3: a study's own requirements were silently ignored. They are evaluated like the
        # project's performance requirements, always (they belong to this study), as req:<id> checks.
        own = [{**r, "kind": "performance", "_own": True} for r in (self.study.get("requirements") or [])
               if isinstance(r, dict) and r.get("expr")]
        reqs = reqs + own
        if not reqs:
            return wk
        from .requirements import SolveCtx, evaluate

        try:
            ctx = SolveCtx(self.project, self, base)
        except Exception as err:
            return [{"name": f"req:{r['id']}", "status": "not_run", "detail": f"cannot evaluate: {err}"} for r in reqs]
        out = []
        for r in reqs:
            if r.get("kind", "geometry") == "performance" and not r.get("_own") and not ctx.uses(r):
                continue
            ev = evaluate(r, ctx)
            c = {"name": f"req:{r['id']}", "status": ev["status"], "detail": ev.get("detail", "")}
            for k_ in ("value", "value_si"):
                if k_ in ev:
                    c[k_] = ev[k_]
            out.append(c)
        return out + wk

    def _coarser_convergence(self, base: dict, prog, reason: str) -> dict:
        name = "mesh_convergence"
        coarse_r = 1 / 1.6
        try:
            prog(0.8, f"mesh_convergence: the refined mesh did not fit; comparing with a {coarse_r:.2f}x mesh")
            coarse = self._run(coarse_r, lambda f, m: prog(0.8 + 0.15 * f, "coarser: " + m))
        except (StudyError, MemoryError) as err:
            return {"name": name, "status": "not_run",
                    "detail": f"not run: the refined solve did not fit the memory budget ({reason}), and a coarser "
                              f"comparison failed too ({type(err).__name__}: {err})"}
        cc = self._convergence(coarse, base)
        cc["detail"] = (f"checked against a COARSER mesh ({coarse_r:.2f}x), because the refined solve did not fit the "
                        f"memory budget ({reason}); the coarse-to-base change over-estimates the base's error. "
                        + cc.get("detail", ""))
        cc["compared_with"] = "coarser"
        return cc

    def _refine_factor(self, base: dict):
        """1.6x by default; smaller when the refined solve would not fit the
        memory budget (refining by r multiplies unknowns by ~r^3)."""
        from . import solver as LS

        r = 1.6
        avail = LS.budget() - LS.used()
        need = 0.0
        for info in base["pde"]:
            lg = info["sol"].asm.slog
            n, nnz = max(lg.dofs, 1), max(lg.nnz, 1)
            # the cheaper of the two methods at the refined size, as the solver will choose
            need = max(need, min(LS.est_direct(n * r ** 3, nnz * r ** 3), LS.est_amg(n * r ** 3, nnz * r ** 3)))
        # the linear-solver estimate ignores everything else a solve keeps (a plastic study stores a stress
        # tensor per quadrature point per increment: a refined re-solve died with MemoryError in anvil-ba's
        # eval under a 3 GiB cap). Floor it with the base solve's MEASURED growth, scaled like the unknowns.
        grow = float(getattr(self, "_base_growth", 0) or 0)
        need = max(need, grow * r ** 3)
        if need <= avail:
            return r, ""
        if grow > 0:
            r_fit = 0.95 * (avail / grow) ** (1 / 3)  # the margin first, so the 1.2 floor holds after it
            if r_fit < 1.2:
                return None, (f"not run: a refined mesh would not fit the memory budget ({avail / 2**30:.2f} GiB "
                              f"left; the base solve grew by {grow / 2**30:.2f} GiB, so refining by r needs about "
                              f"r^3 times that); refine factor would be {r_fit:.2f} < 1.2")
            r_fit = min(r, r_fit)
            est_el = int(max(i["nelem"] for i in base["pde"]) * r_fit ** 3)
            return r_fit, (f"refined {r_fit:.2f}x (about {est_el} elements), limited by the memory budget "
                           f"(sized from the base solve's measured growth, {grow / 2**30:.2f} GiB)")
        n0 = max(info["sol"].asm.slog.dofs for info in base["pde"])
        nnz0 = max(info["sol"].asm.slog.nnz for info in base["pde"])
        r_fit = (avail / max(LS.est_amg(n0, nnz0), 1.0)) ** (1 / 3)
        if r_fit < 1.2:
            return None, (f"not run: a refined mesh would not fit the memory budget "
                          f"({avail / 2**30:.2f} GiB left); refine factor would be {r_fit:.2f} < 1.2")
        r_fit = min(r, 0.95 * r_fit)
        est_el = int(max(i["nelem"] for i in base["pde"]) * r_fit ** 3)
        return r_fit, f"refined {r_fit:.2f}x (about {est_el} elements), limited by the memory budget"

    def _time_convergence(self, base: dict, prog) -> dict:
        """Section 35: re-solve with every segment's (or the single grid's) step count doubled; compare
        the final values of the scalars and the final state of the fields (same mesh, so same dofs)."""
        import copy

        name = "time_convergence"
        tb = self.study.get("time")
        if not tb:
            return {"name": name, "status": "not_run", "detail": "no time block in this study"}
        tb2 = copy.deepcopy(tb)
        if "segments" in tb2:
            t0 = 0.0
            for sg, (t1, dt) in zip(tb2["segments"], _time_pairs(tb)):
                sg["steps"] = 2 * round((t1 - t0) / dt)
                sg.pop("dt", None)
                t0 = t1
        else:
            t1, dt = _time_pairs(tb)[0]
            tb2["steps"] = 2 * round(t1 / dt)
            tb2.pop("dt", None)
        keep = {k: copy.copy(getattr(self, k, None)) for k in ("_series_times", "_series_axis", "_coupling",
                                                                "_tgrid", "_chem_used", "_refine")}
        saved = self.study
        self.study = {**saved, "time": tb2}
        prog(0.62, "time_convergence: re-solving with halved time steps")
        # section 47: the re-solve keeps its per-step states on disk (only the end state and the scalars
        # are compared), so the check costs about one solve of memory instead of two
        import shutil
        import tempfile

        spill = tempfile.mkdtemp(prefix="anvil-tc-")
        fem.SPILL_DIR = spill
        base_grid, base_ode = getattr(self, "_tgrid", None), getattr(self, "ode_stats", None)
        self.ode_stats = None
        try:
            fine = self._run(1.0, lambda f, m: prog(0.62 + 0.33 * f, "halved dt: " + m))
            fine_grid, fine_ode = getattr(self, "_tgrid", None), self.ode_stats
        except StudyError as err:
            shutil.rmtree(spill, ignore_errors=True)
            return {"name": name, "status": "not_run" if err.kind == "budget" else "fail",
                    "detail": f"the re-solve with halved steps failed: {err}"}
        finally:
            fem.SPILL_DIR = None
            self.study = saved
            for k, v in keep.items():
                setattr(self, k, v)
            self.ode_stats = base_ode
        # exo-trial F5: halving a step the solver ignores changes nothing, and the check passed vacuously.
        # Prove the re-solve really took the smaller step before comparing anything.
        n0 = len(base_grid) - 1 if base_grid is not None else None
        n1 = len(fine_grid) - 1 if fine_grid is not None else None
        honoured = n0 is not None and n1 == 2 * n0
        why = f"{n0} -> {n1} steps"
        if honoured and base_ode and fine_ode and base_ode.get("max_step_s") and fine_ode.get("max_step_s"):
            h0, h1 = base_ode["max_step_s"], fine_ode["max_step_s"]
            honoured = h1 <= 0.5 * h0 * (1 + 1e-9)
            why += f", ode max step {h0:.3g} -> {h1:.3g} s"
        if not honoured:
            shutil.rmtree(spill, ignore_errors=True)
            return {"name": name, "status": "fail", "detail": f"time step not honoured: the re-solve with halved "
                                                              f"steps did not use them ({why})"}
        try:
            r = self._time_conv_compare(base, fine, name)
            if r.get("detail"):
                r["detail"] += f" ({why})"
            return r
        finally:
            del fine
            shutil.rmtree(spill, ignore_errors=True)

    def _time_conv_compare(self, base: dict, fine: dict, name: str) -> dict:
        from anvil_lang.convergence import relative_change

        worst, det = 0.0, []
        for n, v in base["scalars"].items():
            w_ = fine["scalars"].get(n)
            if w_ is None or n.startswith("__"):
                continue
            try:
                # relative to the quantity's scale over both runs, not its final value (exo-trial F22: a
                # quantity ending at ~1e-12 showed "86 %"); the rule is shared with anvil-motion
                rel = relative_change(v, w_)
            except (TypeError, ValueError):
                continue
            worst = max(worst, rel)
            # the absolute change and the scale it is measured against, so a reader can judge a quantity whose
            # final value is far below its range (a decaying temperature) (manager-18, F22)
            from anvil_lang.convergence import scale as _scale

            q = (getattr(self, "quantities", {}) or {}).get(n) or {}
            try:
                u = str(si_unit(q["unit"])) if q.get("unit") else ""
            except Exception:  # noqa: BLE001 - a unit pint cannot normalise is shown as written
                u = q.get("unit", "")
            fa, fb = (np.asarray(x, dtype=complex).ravel()[-1] for x in (v, w_))
            sc = _scale(v, w_)
            u_ = f" {u}" if u and u != "dimensionless" else ""
            det.append(f"{n}: final changes by {abs(fa - fb):.3g}{u_} ({100 * rel:.2g}% of its {sc:.3g}{u_} range)")
        for a in base["pde"]:
            b = next((x for x in fine["pde"] if x["eq"].id == a["eq"].id), None)
            if b is None or len(a["sol"].U[-1]) != len(b["sol"].U[-1]):
                continue
            ua, ub = a["sol"].U[-1], b["sol"].U[-1]
            rel = float(np.abs(ua - ub).max() / max(np.abs(ub).max(), 1e-300))
            worst = max(worst, rel)
            det.append(f"{a['eq'].unknown} (final state): {100 * rel:.2g}%")
        if not det:
            return {"name": name, "status": "not_run",
                    "detail": "not run: no scalar or field final state to compare between the two step sizes"}
        st = "fail" if worst > CONV_FAIL else "warn" if worst > CONV_WARN else "pass"
        return {"name": name, "status": st, "value": float(worst),
                "detail": "change when every time step is halved: " + "; ".join(det)}

    def _convergence(self, base: dict, fine: dict) -> dict:
        worst, det = 0.0, []
        for a in base["pde"]:
            b = next(x for x in fine["pde"] if x["eq"].id == a["eq"].id)
            if a.get("axis") == "modes":
                # mode shapes have arbitrary sign (and degenerate pairs mix); compare eigenvalues
                ea, eb = np.asarray(a["eigen"]), np.asarray(b["eigen"])
                n = min(len(ea), len(eb))
                scale = np.maximum(np.abs(eb[:n]), 1e-12 * max(np.abs(eb).max(), 1e-300))
                rel = float(np.max(np.abs(ea[:n] - eb[:n]) / scale))
                worst = max(worst, rel)
                det.append(f"{a['eq'].eigen[0]}: max change {100 * rel:.2g}% over {n} modes "
                           f"({a['nelem']} -> {b['nelem']} elements)")
                continue
            # compare at the nearest refined surface vertex: probing coarse
            # vertices inside the refined mesh fails on curved faces, where a
            # vertex on the true surface lies just outside the finer facets
            verts, _, _ = fem.surface(a["vm"].mesh, a["vm"].contact_facets(), a["sol"].asm.active_tets)
            pa = a["vm"].mesh.p[:, verts]
            # a vertex belongs to one part (split interfaces duplicate nodes per side)
            cm = a["vm"].mesh
            vpart = np.full(cm.nvertices, -1)
            vpart[cm.t.ravel()] = np.repeat(a["vm"].tet_part[None, :], 4, axis=0).ravel()
            Pr = _probe_matrix(b["sol"].asm.basis, pa, vpart[verts], b["vm"].tet_part)
            ncomp = a["comp"].ncomp
            allv = np.arange(b["vm"].mesh.nvertices)
            pairs = [(fem.vertex_values(a["sol"].asm, Ua, verts), Pr @ fem.vertex_values(b["sol"].asm, Ub, allv))
                     for Ua, Ub in zip(a["sol"].U, b["sol"].U)]
            if np.iscomplexobj(pairs[0][0]):  # complex: real and imaginary parts as two components
                pairs = [(np.hstack([va.real, va.imag]), np.hstack([vb.real, vb.imag])) for va, vb in pairs]
                ncomp = 2 * ncomp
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
        if not det:
            return {"name": "mesh_convergence", "status": "not_run",
                    "detail": "not run: nothing comparable between the two meshes"}
        st = "fail" if worst > CONV_FAIL else "warn" if worst > CONV_WARN else "pass"
        return {"name": "mesh_convergence", "status": st, "detail": "; ".join(det), "value": float(worst)}

    # -------------------------------------------------------------- results
    def _results(self, run: dict, checks: list, status: str) -> dict:
        outs = {o["quantity"]: o for o in self.study.get("outputs", [])}
        scalars = {}
        for n, v in run["scalars"].items():
            q = self.quantities.get(n, {})
            shown = n.replace("__", ".", 1) if n in self.implicit_units else n
            unit = (outs.get(shown, {}).get("display_unit") or q.get("unit")
                    or self.implicit_units.get(n, "") or "")
            conv = lambda a: from_si(a, unit) if unit else a
            last = v[-1] if isinstance(v, np.ndarray) else v
            if np.iscomplexobj(last):
                z = complex(conv(last)) if unit else complex(last)
                scalars[shown] = {"value": abs(z), "re": z.real, "im": z.imag, "abs": abs(z),
                                  "phase": float(np.angle(z)), "unit": unit}
                continue
            entry = {"value": float(conv(last)), "unit": unit}
            if isinstance(v, np.ndarray):
                tt = self._series_times.get(n)
                if getattr(self, "_series_axis", {}).get(n) == "modes":
                    vv = np.asarray(conv(v), dtype=float)
                    entry["value"] = float(vv[0])  # the lowest mode
                    entry["modes"] = vv.tolist()
                else:
                    key = "increments" if getattr(self, "_series_axis", {}).get(n) == "increments" else "times"
                    axis = tt if tt is not None else run["tgrid"]
                    if axis is None or len(axis) != len(v):
                        # a series with no recorded axis (a static study: no time grid) is indexed, never a
                        # TypeError that hides what went wrong (beginner-bracket, 2026-11-26)
                        key, axis = ("increments" if key == "increments" else "index"), list(range(len(v)))
                    entry["series"] = {key: [float(x) for x in axis],
                                       "values": np.asarray(conv(v), dtype=float).tolist()}
            scalars[shown] = entry
        fields, blobs, sections = {}, {}, {}
        for info in run["pde"] + run.get("derived", []):
          n0 = info["eq"].unknown
          parts_ = ["re", "im", "abs"] if np.iscomplexobj(info["sol"].U[0]) else [None]
          for cpart in parts_:
            n = n0 if cpart is None else f"{n0}.{cpart}"
            q = self.quantities[n0]
            unit = outs.get(n, {}).get("display_unit") or outs.get(n0, {}).get("display_unit") or q.get("unit") or ""
            blob, rng = field_blob(info, unit, cpart)
            ax = info.get("axis", "times")
            fields[n] = {"region": q.get("region"), "unit": unit, "axis": ax,
                         (ax if ax in ("modes", "increments") else "times"):
                             (list(range(1, len(info["sol"].U) + 1)) if ax == "modes"
                              else list(map(float, info["sol"].times))),
                         "range": rng, "components": info["comp"].ncomp,
                         "mesh": f"study.field:{self.sid}/{n}",
                         "elements": int(info["nelem"]), "dofs": int(info["ndofs"])}
            if info.get("newton"):
                its = [len(h) for h in info["newton"]]
                fields[n]["newton"] = {"steps": len(its), "max_iterations": max(its),
                                       "final_residual": info["newton"][-1][-1]["residual"]}
            if info.get("participation"):
                fields[n]["participation"] = info["participation"]
            if n in outs and outs[n].get("viz"):
                fields[n]["viz"] = outs[n]["viz"]
            blobs[n] = blob
            sections[n] = section_data(info, unit, cpart)
        res = {"study": self.sid, "status": status, "scalars": scalars, "fields": fields, "checks": checks,
               "order": [e.id for comp in self.order for e in comp]}
        if getattr(self, "_coupling", None):
            res["coupling"] = self._coupling
        pls = [{"equation": i["eq"].id, **i["plastic"]} for i in run["pde"] if i.get("plastic")]
        if pls:
            res["plasticity"] = pls
        sts = [x_ for x_ in (self._structural(i) for i in run["pde"] if not i.get("derived") and not i.get("topology")) if x_]
        if sts:
            res["structural"] = sts
            for x_ in sts:
                for f_ in x_.get("foundation") or []:
                    for w_ in f_.get("warnings") or []:
                        res.setdefault("warnings", []).append({"where": f"equations.{x_['equation']}.foundation",
                                                               "message": f"{f_['on']}: {w_}"})
                for s_ in x_.get("straps") or []:
                    for w_ in s_.get("warnings") or []:
                        res.setdefault("warnings", []).append({"where": s_["where"], "message": f"strap: {w_}"})
                if (x_.get("limits") or {}).get("overall") == "fail":
                    res.setdefault("warnings", []).append({"where": f"equations.{x_['equation']}.structural_report",
                                                           "message": "structural limits failed: " + x_.get("why", "")})
        tps = [{"equation": i["eq"].id, **i["topology"]} for i in run["pde"] if i.get("topology")]
        if tps:
            res["topology"] = tps
            for t_ in tps:  # a topology run's own warnings (pinched joins) reach the result's warnings too
                for w_ in t_.get("warnings") or []:
                    res.setdefault("warnings", []).append({"where": f"equations.{t_['equation']}.topology",
                                                           "message": w_})
                ve_ = (t_.get("verified") or {}).get("error")
                if ve_:  # a design that verification could not check is never presented as checked (manager-18)
                    res.setdefault("warnings", []).append({"where": f"equations.{t_['equation']}.topology.verified",
                                                           "kind": "topology_unverified",
                                                           "message": f"topology design unverified: {ve_}"})
            for i in run["pde"]:
                if i.get("topology_stl"):
                    self._topology_stl = i["topology_stl"]
        if self.mixtures:
            from . import chem

            files = {}
            for mx in self.mixtures.values():
                if mx.mechanism in self._chem_used and mx.mechanism not in files:
                    md = mx.meta or {}
                    files[mx.mechanism] = {"name": mx.mechanism, "file": md.get("file", mx.path or mx.mechanism),
                                           "bundled": md.get("bundled", True), "sha256": md.get("sha256"),
                                           "source": md.get("source"), "licence": md.get("licence")}
            res["chemistry"] = {"cantera": chem.version(), "mechanisms": sorted(self._chem_used),
                                "mechanism_files": [files[k] for k in sorted(files)]}
        if getattr(self, "_topology_stl", None):
            blobs["__topology_stl"] = self._topology_stl  # the extracted design surface (section 39)
        self.blobs = blobs
        self.sections = sections
        return res


# ------------------------------------------------------------------ helpers

def _probe_matrix(basis, pts: np.ndarray, pt_part=None, tet_part=None):
    """Interpolation matrix of `basis` at points (3, n). The containing tet is
    found by barycentric coordinates among nearby tets; points just outside the
    mesh (a vertex of a coarser mesh on a curved face lies outside the finer
    facets by the chord sag) are clamped into the nearest tet."""
    from scipy.spatial import cKDTree

    m = basis.mesh
    cen = m.p[:, m.t].mean(axis=1).T
    if pt_part is not None:
        cand = np.zeros((pts.shape[1], 16), dtype=np.int64)
        for prt in np.unique(pt_part):
            tets = np.nonzero(tet_part == prt)[0]
            sel = np.nonzero(pt_part == prt)[0]
            kk = min(16, len(tets))
            _, c = cKDTree(cen[tets]).query(pts[:, sel].T, k=kk)
            c = np.atleast_2d(c).reshape(len(sel), kk)
            cand[sel, :kk] = tets[c]
            cand[sel, kk:] = tets[c[:, :1]]
    else:
        _, cand = cKDTree(cen).query(pts.T, k=min(16, m.nelements))
        cand = np.atleast_2d(cand)
    best_t = np.zeros(pts.shape[1], dtype=np.int64)
    best_b = np.zeros((pts.shape[1], 4))
    for i in range(pts.shape[1]):
        bt, bb, bmin = None, None, -np.inf
        for t in cand[i]:
            v = m.p[:, m.t[:, t]]
            Tm = np.column_stack([v[:, 1] - v[:, 0], v[:, 2] - v[:, 0], v[:, 3] - v[:, 0]])
            lam = np.linalg.solve(Tm, pts[:, i] - v[:, 0])
            bary = np.array([1 - lam.sum(), *lam])
            if bary.min() > bmin:
                bt, bb, bmin = t, bary, bary.min()
        best_t[i], best_b[i] = bt, bb
    bb = np.clip(best_b, 0, None)
    bb /= bb.sum(axis=1, keepdims=True)
    # Linear interpolation of the refined field's VERTEX values at the points
    # (4 nonzeros per point). skfem's basis.probes() was used here before; its
    # element finder allocates ~points x elements, which on the 334k-element
    # refined mesh of Bogdan's study took 1.3 GB -> OOM (and on his laptop,
    # with no cap, ate 16 GB). For P2 fields this compares against the
    # vertex interpolant of the refined solution: a screen, which is all this is.
    import scipy.sparse as spa_

    rows = np.repeat(np.arange(pts.shape[1]), 4)
    cols = m.t[:, best_t].T.ravel()
    return spa_.csr_matrix((bb.ravel(), (rows, cols)), shape=(pts.shape[1], m.nvertices))


def _zero(shape):
    a = np.empty(shape, dtype=object)
    a.fill(sp.Integer(0))
    return a


def _full(shape, v):
    a = np.empty(shape, dtype=object)
    a.fill(v)
    return a


def _names_of(txt) -> set[str]:
    if not isinstance(txt, str) or self._plain(txt) or txt.strip().startswith("["):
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
    except NameError:
        raise  # a bug, never a fallback (silent-except audit, F14)
    except Exception:
        return False


def _guess(q: dict) -> float:
    g = q.get("guess")
    if g is None:
        return 1.0
    try:
        return si(g)
    except NameError:
        raise  # a bug, never a fallback (silent-except audit, F14)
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
    if info["sol"].asm.nonlinear:
        return _pde_balance_nl(info)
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

    if M is None and not steady:
        # quasi-static (no dt): each saved time is its own steady balance; judge the last
        k_last = len(times) - 1
        asm.ctx.tindex = k_last
        S1 = type(S)(asm, [times[k_last]], [S.U[k_last]])
        sub = dict(info)
        sub["sol"] = S1
        return _pde_balance(sub, project)
    if steady:
        steps = [(0, times[0] if times else 0.0, 1.0)]
    else:
        steps = [(k, times[k], times[k] - times[k - 1]) for k in range(1, len(times))]
    K_prev = L_prev = None
    gross = 0.0
    # the discrete storage of the scheme the stepper used (BDF2 by default since r45; its BE start and
    # restarts at step-size changes): the balance must use the same differences, or a switched load
    # (where BDF2 and BE differ most) reads as a 75 % imbalance (anvil-ba's melt-check case)
    bdf = getattr(P, "time_scheme", "be") == "bdf2" and th == 1.0

    def is_bdf(k):
        if not bdf or k < 2:
            return False
        d1, d0 = times[k] - times[k - 1], times[k - 1] - times[k - 2]
        return abs(d1 - d0) <= 1e-9 * d1

    stor = None
    for k, t, w in steps:
        U = S.U[k]
        K, L = asm.stiffness(t), asm.load(t)
        gross = max(gross, float((abs(K) @ np.abs(U)).sum() + np.abs(L).sum()))
        if steady:
            r = K @ U + L
        else:
            if K_prev is None:
                K_prev, L_prev = asm.stiffness(times[k - 1]), asm.load(times[k - 1])
            Up = S.U[k - 1]
            dU = (1.5 * U - 2.0 * Up + 0.5 * S.U[k - 2]) if is_bdf(k) else (U - Up)
            stor = dU if stor is None else stor + dU
            r = M @ dU / w + th * (K @ U + L) + (1 - th) * (K_prev @ Up + L_prev)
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
        for ci in range(len(asm.contact)):
            v = th * fem.contact_flux(asm, ci, U, t)
            if not steady and th != 1.0:
                v = v + (1 - th) * fem.contact_flux(asm, ci, S.U[k - 1], times[k - 1])
            add(terms, f"interface@{asm.contact[ci][5]}#{ci % 2}", w * v)
        for bi, b in enumerate(dir_bcs):
            react = np.array([-r[sel[bi][c]].sum() if len(sel[bi][c]) else 0.0 for c in range(ncomp)])
            add(terms, f"dirichlet@{b.where}", w * react)
            add(grad_terms, f"dirichlet@{b.where}", w * fem.flux_through(asm, U, b.facets, t))
    if not steady:
        # sum of the scheme's per-step differences (for BE it telescopes to U_N - U_0)
        terms["storage"] = fem.volume_terms(asm, stor, times[-1], "M")
    vals = np.array(list(terms.values()))
    total = vals.sum(axis=0)
    # one scale for all components: an unloaded component's noise must not be
    # judged against its own (noise-sized) magnitude
    # floor: when the physical fluxes are zero (a uniform field), the terms are
    # round-off and must not be judged against themselves
    mag = max(float(np.abs(vals).max()), 1e-10 * gross, 1e-300)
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


def _cpart(a, cpart):
    if cpart is None:
        return a
    return {"re": np.real, "im": np.imag, "abs": np.abs}[cpart](a)


def section_data(info: dict, unit: str, cpart=None):
    """(p, t, values (steps, nvertices, ncomp) in display unit) for study.section."""
    mesh = info["vm"].mesh
    S = info["sol"]
    allv = np.arange(mesh.nvertices)
    vals = np.array([_cpart(fem.vertex_values(S.asm, U, allv), cpart) for U in S.U])
    if unit:
        vals = np.asarray(from_si(vals, unit), dtype=float)
    return mesh.p.copy(), mesh.t.copy(), vals.astype(np.float32)


class _RssSampler:
    """Peak resident memory of this process during a solve (sampled; the
    child process of a server solve, so it is the solve's own peak)."""

    def __init__(self, every: float = 0.05):
        import threading

        self.peak = 0
        self.every = every
        self._stop = threading.Event()
        self._t = threading.Thread(target=self._run, daemon=True)

    def _run(self):
        from . import solver as LS

        while not self._stop.is_set():
            self.peak = max(self.peak, LS.rss())
            self._stop.wait(self.every)

    def start(self):
        from . import solver as LS

        self.peak = self.start_rss = LS.rss()
        self._t.start()

    def stop(self):
        from . import solver as LS

        self._stop.set()
        self.peak = max(self.peak, LS.rss())


def _is_series_flux(n, comp, fields) -> bool:
    """A 1-D flux value is a time series for scalar fields, a vector for steady vector fields."""
    for e in comp:
        if n in e.parsed.flux:
            info = fields.get(e.parsed.flux[n][0])
            return info is not None and len(info["sol"].times) > 1
    return False


def _eval_ops(e):
    """After vectors are substituted as matrices: evaluate dot/tr so an
    algebraic residual is a plain scalar expression."""
    def dot(a, b):
        a, b = sp.ImmutableMatrix(a), sp.ImmutableMatrix(b)
        return (a.T * b)[0, 0]

    for _ in range(3):
        e = e.replace(lambda x: isinstance(x, sp.Function) and type(x).__name__ == "vec",
                      lambda x: sp.ImmutableMatrix(list(x.args)))
        e = e.replace(lambda x: isinstance(x, sp.Function) and type(x).__name__ == "dot", lambda x: dot(*x.args))
        e = e.replace(lambda x: isinstance(x, sp.Function) and type(x).__name__ == "tr",
                      lambda x: sp.ImmutableMatrix(x.args[0]).trace())
    def _interp(x, tx, ty):
        if not (x.is_number and isinstance(tx, sp.MatrixBase) and isinstance(ty, sp.MatrixBase)):
            return None
        return sp.Float(float(np.interp(float(x), np.array(tx, dtype=float).ravel(), np.array(ty, dtype=float).ravel())))

    e = e.replace(lambda x: isinstance(x, sp.Function) and type(x).__name__ == "interp" and _interp(*x.args) is not None,
                  lambda x: _interp(*x.args))
    if isinstance(e, sp.MatrixBase):
        raise NotSupported(f"an algebraic equation that is a vector: {e}")
    return e


# Study kinds (engine.study_kinds publishes this table; validate refuses any other kind).
STUDY_KINDS: dict = {
    "lumped": {"doc": "Scalar quantities only (algebraic equations and ODEs in time); no field (pde/eigen) "
                      "equations. Leaving kind out runs the same study: lumped only adds that check.",
               "example": {"id": "rc", "kind": "lumped",
                           "constants": [{"name": "R", "value": "1 kohm", "source": "datasheet"},
                                         {"name": "C", "value": "1 uF", "source": "datasheet"},
                                         {"name": "V0", "value": "5 V", "source": "supply"}],
                           "quantities": [{"name": "v", "kind": "scalar", "unit": "V", "initial": "0 V"}],
                           "equations": [{"id": "charge", "kind": "ode", "expr": "dt(v) = (V0 - v)/(R*C)"}],
                           "time": {"end": "5 ms", "dt": "10 us"}}},
    "motion": {"doc": "Assemblies that move (joints, fits, friction, servos driven by firmware). Stored by "
                      "the engine, validated and run by the motion service, not by study.validate/solve."},
}
INTERFACES_DOC = {
    "doc": ("Interfaces couple ONE field equation across two TOUCHING parts (coincident faces; overlapping parts are "
            "refused, and there is no gap between separately meshed faces): "
            "{\"equation\": EQ, \"between\": [\"a.face\", \"b.face\"], \"type\": \"contact\", \"expr\": FLUX}. "
            "FLUX is the rate INTO this side per area: U is this side's value, U_other the other side's, n this "
            "side's outward normal."),
    "forms": {
        "thermal": {"expr": "h_c*(T_other - T)", "doc": "contact conductance h_c (W/(m^2 K)) between two parts."},
        "bilateral": {"expr": "kn*(dot(u_other - u, n) - delta)*n",
                      "doc": "elastic contact that never separates (a normal spring); delta is the interference "
                             "(0 when the parts just touch)."},
        "one-sided": {"expr": "kn*min(dot(u_other - u, n) - delta, 0)*n",
                      "doc": "elastic contact that may separate: the spring acts only where the faces press. "
                             "Solved by an active set (passes until no interface facet changes state; the result's "
                             "resources.per_equation[].contact lists the passes)."},
    },
    "kn": ("kn is a penalty stiffness: about 100 x E/h (E the softer part's modulus, h the mesh size; steel at "
           "2.5 mm: 1e16 Pa/m). It leaves a spurious interpenetration of pressure/kn; larger kn makes that smaller "
           "but the system stiffer, and the iterative solver (AMG-CG) may stall: give the budget room for the "
           "direct solve, or lower kn."),
    "sign_check": ("For the bilateral form, check the normal stress on a contact face: an output "
                   "\"sn_max = max(dot(dot(SIGMA, n), n), a.face)\" on an algebraic equation WITH \"region\": \"a\" "
                   "(so the material's E and nu resolve). sn_max <= 0: compression everywhere, the result holds. "
                   "sn_max > 0: the spring is holding faces together where real parts would open; use the "
                   "one-sided form."),
    "sign": "\"- delta\" is the right sign: \"+ delta\" mirrors the answer (a shrunk hub grows).",
    "support": ("When one-sided contact opens fully, a part held only by it moves freely: the solve stops naming the "
                "part (\"after contact opened, part 'hub' is held only in z\"). Give it a support (a dirichlet "
                "condition) or a weak foundation, a term - k0*u in the equation with k0 about 1e-5 x E/L^2."),
    "limits": ["The active set may not settle on large stiff contacts (trial C40, kn = 100 E/h: cycling among "
               "15-30 of 334 facets after 40 passes); the solve then refuses (\"the contact set did not settle in "
               "40 passes\") rather than report a result.",
               "Stiff kn can stall AMG-CG (C40: 1.49e-7 after 501 iterations against 1e-7 accepted); under solver "
               "method auto it falls back to a direct solve where that fits the memory budget."],
    "examples": ["examples/shrink-fit: studies/shrink-fit.json (bilateral, against Lame) and "
                 "studies/shrink-fit-spin.json (one-sided, lift-off under spin, against the exact solution)"],
}

PLASTICITY_KEYS = ("stress", "E", "nu", "yield", "hardening", "eigenstrain", "increments", "outputs")
TOPOLOGY_KEYS = ("stress", "E", "nu", "objective", "volume_fraction", "limits", "keep", "void", "filter_radius",
                 "penal", "iterations", "tol", "symmetry", "outputs", "crisp", "beta_max", "bisection_steps",
                 "keep_bc_regions", "points")

# engine.study_kinds "blocks" (anvil-ba, 2026-11-26: trial2 could not find topology optimisation). Keys are
# the validator's own lists, so the doc cannot drift from what validate accepts.
BLOCKS_DOC = {
    "doc": ("A block on an elasticity pde changes its constitutive law or what it solves for: "
            "{\"id\": \"el\", \"kind\": \"pde\", \"expr\": \"0 = div(sig)\", \"solve_for\": \"u\", "
            "\"plasticity\" | \"topology\": {\"stress\": \"sig\", ...}}. The named stress may appear only as the "
            "whole argument of div(). One block per equation."),
    "plasticity": {
        "doc": ("J2 (von Mises) plasticity with linear isotropic hardening, solved by Newton increments along the "
                "load (or the time grid). Contract section 32."),
        "keys": {k: d for k, d in zip(PLASTICITY_KEYS, (
            "the stress name used in div()", "Young's modulus (expression)", "Poisson's ratio",
            "yield stress (required)", "hardening modulus H (default 0)", "eigenstrain tensor, e.g. thermal",
            "load increments, 1-1000 (default 10; with a time block the time steps)",
            "names for result fields, e.g. {\"plastic_strain\": \"ep\"}"), strict=True)},
        "limits": ["Small strain; no kinematic hardening; no contact in the same equation.",
                   "Long runs: rocket-wall-plastic (319 increments) takes about 30 minutes."],
        "example": "examples/rocket: studies/rocket-wall-plastic.json",
    },
    "topology": {
        "doc": ("Topology optimisation by SIMP densities with a density filter and OC updates: the stiffest design "
                "at a volume fraction (objective compliance), or the smallest volume fraction whose extracted, "
                "re-solved shape meets the limits (objective mass, by bisection; not a true minimum mass). The "
                "result is ALWAYS verified: the iso-surface becomes a part and a normal elasticity solve runs on "
                "it. Contract section 39."),
        "keys": {k: d for k, d in zip(TOPOLOGY_KEYS, (  # strict below: a key without a doc fails at import
            "the stress name used in div()", "Young's modulus", "Poisson's ratio",
            "compliance (default) or mass", "kept share of the design volume, 0-1", 
            "{displacement, stress}: checked on the verified part",
            "regions forced solid; list a strap's anchor regions here (straps are not in the OC loop, section 39.3)",
            "regions forced empty", "filter radius: the minimum member size",
            "SIMP penalty (default 3)", "optimiser iterations", "convergence on the density change",
            "{plane}: a mirror-symmetric design", "names for result fields, e.g. {\"density\": \"rho\"}",
            "Heaviside projection for a crisp 0/1 design (default true)", "final projection sharpness (default 16)",
            "mass objective: bisection steps, 1-10 (default 5)",
            "boundary-condition regions kept solid (default true)",
            "named points {name: [x, y, z]} (m or unit strings): the verified part's rigid motion is reported at "
            "each (verified.rigid_motion.at_points)"), strict=True)},
        "limits": ["One load case per study; keep-outs only as void regions on the design part.",
                   "Quadratic elements only (solver.order 1 is refused); homogeneous supports.",
                   "No dt(), plasticity or contact in the same equation.",
                   "Mass objective is a volume-fraction bisection, not stress-constrained minimum mass.",
                   "validate's time and memory estimates are rough (one calibration case)."],
        "example": "examples/bracket: studies/bracket-topology.json",
    },
}

STUDY_KINDS_NOTE = ("kind is optional: without it the engine runs whatever the equations say (fields, "
                    "lumped scalars, eigen, reactors).")

SOLVER_KEYS = {"mesh_size", "order", "theta", "time_scheme", "newton", "picard", "method", "refine"}


def _split_text(rows: list[dict]) -> str:
    """The budget message's breakdown (contract r89): largest contributor first, so an agent shrinks the right
    thing; coarsening the interior visibly cannot fix a band that alone is over the budget (anvil-ba)."""
    return ("largest: " + "; ".join(f"{r['what']} is {r['elements']:,} elements, {r['memory_bytes'] / 2 ** 30:.2f} GiB "
                                    "of the estimate" for r in rows))


def _time_pairs(tb) -> list[tuple[float, float]]:
    """(t_end, dt) per segment from anvil_lang.timegrid: the one parser of the time block, shared with
    anvil-motion (exo-trial F5: `dt` used to be ignored here)."""
    from anvil_lang.timegrid import time_grid

    return time_grid(tb)


def _time_grid(tb):
    """The study's time grid: {end, steps or dt} (uniform) or {segments: [...]} (section 35), each segment
    uniform. Points by linspace per segment, as before the shared parser (keeps every record bit-identical)."""
    if not tb:
        return None
    pairs = _time_pairs(tb)
    if "segments" not in tb:
        t1, dt = pairs[0]
        return np.linspace(0.0, t1, round(t1 / dt) + 1)
    pts, t0 = [0.0], 0.0
    for t1, dt in pairs:
        pts += list(np.linspace(t0, t1, round((t1 - t0) / dt) + 1)[1:])
        t0 = t1
    return np.asarray(pts)


def _time_scheme(sol_cfg: dict) -> str:
    """Contract r45: bdf2 by default (measured: 4.0-4.5x error drop per halving vs 2x for backward
    Euler, same cost per step). A study that sets only theta asks for the theta scheme."""
    ts = sol_cfg.get("time_scheme")
    if ts:
        return str(ts)
    return "be" if "theta" in sol_cfg else "bdf2"


def _at_times(e, times: list, Us: list):
    """CR-13: a steady equation fed by a transient field is solved at the
    equation's "at" times (default: the final time; "all": every saved time).
    Off-grid times interpolate the field linearly between the nearest steps."""
    at = e.doc.get("at")
    if at == "all":
        return list(times), Us
    req = [times[-1]] if at is None else [si(a, expect="s") for a in (at if isinstance(at, list) else [at])]
    out = []
    tarr = np.asarray(times)
    for t in req:
        if t < tarr[0] - 1e-12 or t > tarr[-1] + 1e-12:
            raise StudyError(f"{e.id}: 'at' {t} s is outside the simulated time 0..{tarr[-1]} s", where=f"equations.{e.id}")
        j = int(np.clip(np.searchsorted(tarr, t), 1, len(tarr) - 1))
        a = (t - tarr[j - 1]) / (tarr[j] - tarr[j - 1])
        out.append((1 - a) * Us[j - 1] + a * Us[j])
    return [float(t) for t in req], out


def _field_at(S, t: float):
    """A solved field's dof vector at time t (linear between saved steps)."""
    times = np.asarray(S.times)
    if len(times) == 1:
        return S.U[0]
    j = int(np.clip(np.searchsorted(times, t), 1, len(times) - 1))
    a = (t - times[j - 1]) / (times[j] - times[j - 1])
    a = min(max(a, 0.0), 1.0)
    return (1 - a) * S.U[j - 1] + a * S.U[j]


_unit_for = _unit_for  # from anvil_lang.symbols (kept: requirements imports it from here)


def consistent_flux(info: dict, facets: np.ndarray) -> np.ndarray:
    """Flux INTO the body through the given boundary facets (section 12
    convention), per saved time (rows) and component (cols): the reaction at
    fixed dofs on dirichlet facets, the BC integral on flux facets, the
    interface term on split interfaces, 0 elsewhere."""
    S = info["sol"]
    asm = S.asm
    P = asm.P
    th = P.theta
    facets = np.asarray(facets, dtype=np.int64)
    ncomp = len(asm.idx)
    comp_of = np.zeros(asm.basis.N, dtype=int) if asm.scalar else np.arange(asm.basis.N) % 3
    dir_f = np.intersect1d(facets, np.concatenate([b.facets for b in asm.dir]) if asm.dir else np.zeros(0, int))
    dofs = np.unique(asm.basis.get_dofs(facets=dir_f).flatten()) if len(dir_f) else np.zeros(0, dtype=np.int64)
    Dall, _ = asm.dirichlet(0.0)
    dofs = np.intersect1d(dofs, Dall)
    sgn = 1.0 if asm.subs[0].divs and isinstance(asm.subs[0].divs[0][0], float) and asm.subs[0].divs[0][0] >= 0 else -1.0
    out = []
    M = asm.mass()
    for k, (t, U) in enumerate(zip(S.times, S.U)):
        asm.ctx.tindex = k
        v = np.zeros(ncomp)
        if len(dofs):
            if getattr(S, "residuals", None) is not None:
                r = S.residuals[k]  # plasticity: the J2 internal force, not the elastic operator
            elif asm.nonlinear:
                asm.ctx.set_state(U, S.U[k - 1] if k else None, (t - S.times[k - 1]) if k else None)
                r = asm.load(t)
            else:
                r = asm.stiffness(t) @ U + asm.load(t)
                if M is not None and k > 0:
                    r = r + M @ (U - S.U[k - 1]) / (t - S.times[k - 1])
            for c in range(ncomp):
                sel = dofs[comp_of[dofs] == c]
                v[c] += -r[sel].sum() / sgn
        for kk, (b, fb, g0, gC, s_) in enumerate(asm.flux):
            ff = np.intersect1d(facets, b.facets)
            if len(ff):
                if asm.nonlinear:
                    asm.ctx.set_state(U, None, None)
                v += fem.bc_flux_on(asm, kk, U, t, ff) * _sgn_f(s_)
        out.append(v)
    return np.array(out)


def _sgn_f(s) -> float:
    return 1.0 if (isinstance(s, float) and s >= 0) else -1.0


def _pde_balance_nl(info: dict) -> tuple[float, str, float]:
    """Nonlinear variant: terms are sums of residual-vector pieces over each
    component's dofs (partition of unity) at the converged state; storage is
    inside the volume term (dt u = (u - u_old)/dt)."""
    S = info["sol"]
    asm = S.asm
    ncomp = len(asm.idx)
    times = S.times
    steady = len(times) == 1
    dir_bcs = [b for b in info["bcs"] if b.kind == "dirichlet"]
    owner: dict[int, int] = {}
    for bi, b in enumerate(dir_bcs):
        for c, d in enumerate(_bc_dofs(asm, b)):
            for i in d:
                owner[int(i)] = bi
    comp_of = (np.zeros(asm.basis.N, dtype=int) if asm.scalar else np.arange(asm.basis.N) % 3)

    def csum(vec, mask=None):
        out = np.zeros(ncomp)
        for c in range(ncomp):
            sel = comp_of == c
            if mask is not None:
                sel &= mask
            out[c] = vec[sel].sum()
        return out

    terms: dict[str, np.ndarray] = {}
    grad_terms: dict[str, np.ndarray] = {}

    def add(d, k, v):
        d[k] = d.get(k, np.zeros(ncomp)) + v

    gross = 0.0
    steps = [(0, 0.0, 1.0)] if steady else [(k, times[k], times[k] - times[k - 1]) for k in range(1, len(times))]
    _P = S.asm.P
    _bdf = getattr(_P, "time_scheme", "be") == "bdf2"

    def _is_bdf(k):  # the stepper's choice per step (BDF2 across equal steps, BE start/restarts)
        if not _bdf or k < 2:
            return False
        d1, d0 = times[k] - times[k - 1], times[k - 1] - times[k - 2]
        return abs(d1 - d0) <= 1e-9 * d1

    for k, t, w in steps:
        U = S.U[k]
        asm.ctx.set_state(U, None if steady else S.U[k - 1], None if steady else w,
                          S.U[k - 2] if (not steady and _is_bdf(k)) else None)
        full = asm.load(t)
        vol = asm.load(t, "vol")
        gross = max(gross, float(np.abs(vol).sum()))
        add(terms, "volume" if steady else "volume+storage", w * csum(vol))
        for kf_ in range(len(asm.flux)):
            add(terms, f"flux@{asm.flux[kf_][0].where}", w * csum(asm.load(t, ("flux", kf_))))
        for bi, b in enumerate(dir_bcs):
            mask = np.zeros(asm.basis.N, dtype=bool)
            mask[[i for i, o in owner.items() if o == bi]] = True
            add(terms, f"dirichlet@{b.where}", -w * csum(full, mask))
            add(grad_terms, f"dirichlet@{b.where}", w * fem.flux_through(asm, U, b.facets, t))
    vals = np.array(list(terms.values()))
    total = vals.sum(axis=0)
    mag = max(float(np.abs(vals).max()), 1e-10 * gross, 1e-300)
    worst = float((np.abs(total) / mag).max())
    gap = 0.0
    gd = []
    for name, g in grad_terms.items():
        dg = float((np.abs(g - terms[name]) / mag).max())
        gap = max(gap, dg)
        gd.append(f"{name} {100 * dg:.2g}%")
    desc = ", ".join(f"{k} {np.array2string(v, precision=4)}" for k, v in terms.items() if np.any(np.abs(v) > 0))
    d = f"{info['eq'].id}: residual {100 * worst:.3g}% of the largest term ({desc}; nonlinear, at the converged state)"
    if gd:
        d += "; gradient-recovered dirichlet flux differs by " + ", ".join(gd)
    return worst, d, gap


def field_blob(info: dict, unit: str, cpart=None) -> tuple[bytes, list[float]]:
    """Contract section 9 blob: uint32 json_len, JSON padded to 4, float32
    positions, uint32 indices, float32 values [step][vertex][component]."""
    import json
    import struct

    mesh = info["vm"].mesh
    S = info["sol"]
    verts, tris, _ = fem.surface(mesh, info["vm"].contact_facets(), info["sol"].asm.active_tets)
    pos = mesh.p[:, verts].T.astype("<f4")
    ncomp = info["comp"].ncomp
    vals = []
    for U in S.U:
        v = _cpart(fem.vertex_values(S.asm, U, verts), cpart)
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
