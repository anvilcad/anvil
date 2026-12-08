"""JSON-RPC 2.0 over WebSocket (contract sections 6, 9, 10)."""

from __future__ import annotations

import argparse
import asyncio
import contextvars
import inspect
import base64
import json
import logging
import sys
import threading
import traceback
from typing import Any

import websockets

from . import geometry as G
from .expr import StudyError
from .materials import MaterialsDB, prop_si
from .project import Project, _jsonable

# The CONTRACT.md revision this engine implements (manager-18: a client cites a section only if the connected
# engine has shipped it). Bumped in the commit that ships an engine-side revision.
CONTRACT_REV = "r83"

log = logging.getLogger("anvil-engine")


class RpcError(Exception):
    def __init__(self, message: str, kind: str = "validation", code: int = -32000, data: dict | None = None):
        super().__init__(message)
        self.kind, self.code, self.data = kind, code, data or {}


class Engine:
    def __init__(self, project: Project):
        self.p = project
        # long geometry waits (mesh-solid builds) announce themselves: engine.progress (section 53)
        G.PROGRESS = lambda op, phase, message, **extra: self.notify(
            "engine.progress", {"op": op, "phase": phase, "message": message, **extra})
        self.clients: set = set()
        self.loop: asyncio.AbstractEventLoop | None = None
        self.ui_state: dict = {"selection": [], "camera": None}
        self.solving: dict[str, threading.Thread] = {}
        self.epoch = 0  # +1 on every project.open/new: a solve keeps the epoch it started in
        self.handles: dict[str, dict] = {}  # study id -> {"proc": child process, "cancelled": bool}

    def _autosave(self, blobs=False):
        try:
            self.p.autosave(blobs)
        except Exception:
            log.exception("autosave failed")

    # ---------------------------------------------------------------- notify
    def notify(self, method: str, params: dict):
        msg = json.dumps({"jsonrpc": "2.0", "method": method, "params": params}, default=_jsonable)
        if self.loop is None:
            return
        for ws in list(self.clients):
            asyncio.run_coroutine_threadsafe(_send(ws, msg), self.loop)

    def _fingerprints(self) -> dict:
        try:
            built = self.p.built_all()
        except Exception:
            return {}
        fp = {}
        for pid, b in built.items():
            vol = round(b.shape.volume, 15) if b.shape is not None else None
            fp[pid] = (vol, tuple(b.refs), len(b.profiles), b.consumed_by, tuple(sorted(b.errors)))
        return fp

    def changed(self, reason: str, parts: list[str] | None = None):
        """r21: list every part whose geometry or consumed_by changed, tool
        parts included, whatever the edit named."""
        new = self._fingerprints()
        old = getattr(self, "_fp", {})
        diff = sorted(pid for pid in set(new) | set(old) if new.get(pid) != old.get(pid))
        self._fp = new
        listed = sorted(set(diff) | set(parts or [])) if parts is not None or diff else [p["id"] for p in self.p.doc["parts"]]
        self.notify("project.changed", {"parts": listed, "reason": reason, "revision": self.p.revision})

    # ---------------------------------------------------------------- methods
    def _busy(self) -> dict:
        """What is running now: solves (by study id) and sweeps (by sweep id)."""
        from .isolate import solve_queue

        solves = sorted(sid for sid, t in self.solving.items() if t.is_alive())
        sweeps = sorted(k for k, sw in self.__dict__.get("sweeps", {}).items() if sw.status == "running")
        # r87: solves run one at a time; "solving" lists every accepted solve, running or queued
        return {"busy": bool(solves or sweeps), "solving": solves, "sweeps": sweeps, **solve_queue(),
                "project": str(self.p.path) if self.p.path else None, "epoch": self.epoch}

    def m_engine_busy(self):
        """engine.busy: the running solves and sweeps (anvil study status)."""
        return self._busy()

    def _refuse_if_busy(self, what: str):
        # exo-trial F20: project.open during a solve left the solving client reporting cancelled/StopIteration
        # for neighbouring studies, and the finishing solve wrote into whichever project was open by then
        b = self._busy()
        if b["busy"]:
            running = [f"a solve of {s!r}" for s in b["solving"]] + [f"sweep {s!r}" for s in b["sweeps"]]
            raise RpcError(f"{', '.join(running)} is running on this project; wait for it or cancel it "
                           f"(study.cancel / study.sweep_cancel) before {what}", "busy", data=b)

    def m_project_new(self, name: str = "untitled"):
        self._refuse_if_busy("project.new")
        self.p.new(name)
        self.epoch += 1
        self.changed("part")
        return self.p.get()

    def m_project_open(self, path: str):
        self._refuse_if_busy("project.open")
        try:
            self.p.open(path)
            self.epoch += 1
        except FileNotFoundError as e:
            raise RpcError(f"no such file: {path}") from e
        except json.JSONDecodeError as e:
            raise RpcError(f"{path} is not JSON: {e}") from e
        self.changed("part")
        from . import feature_schema

        out = self.p.get()
        warnings = (list(getattr(self.p, "open_problems", [])) + feature_schema.open_warnings(self.p.doc)
                    + self.p.material_warnings())
        if warnings:
            out = {**out, "warnings": warnings}
        return out

    def m_project_save(self, path: str | None = None):
        return {"path": self.p.save(path)}

    def m_project_get(self):
        return self.p.get()

    def m_param_set_label(self, name: str, label: str, group: str | None = None):
        r = self.p.param_set_label(name, label, group)
        self.changed("param", [])
        return r

    def m_param_delete(self, name: str):
        r = self.p.param_delete(name)
        self.changed("param", [])
        return r

    def m_project_set_workshop(self, workshop: str | None = None):
        r = self.p.set_workshop(workshop)
        self.changed("part", [])
        return r

    def m_param_set(self, name: str, value):
        r = self.p.param_set(name, value)
        self.changed("param", r["parts"])
        out = {"ok": True, "stale_studies": sorted(self.p.stale)}
        if r.get("warnings"):
            out["warnings"] = r["warnings"]  # section 44: centre-positioned holes that moved
        return out

    def m_feature_add(self, part: str, feature: dict, after: str | None = None):
        r = self.p.feature_add(part, feature, after)
        self.changed("feature", [part])
        return r

    def m_feature_preview(self, part: str, feature: dict, after: str | None = None, replace: str | None = None):
        b = self.p.feature_preview(part, feature, after, replace)  # new_part: the would-be part
        out = G.tessellate(b)
        out["regions"] = {}  # regions describe the committed model, not a preview
        out["preview"] = True
        return out

    def m_feature_update(self, part: str, id: str, patch: dict):
        r = self.p.feature_update(part, id, patch)
        self.changed("feature", [part])
        return r

    def m_feature_delete(self, part: str, id: str):
        r = self.p.feature_delete(part, id)
        self.changed("feature", [part])
        return r

    def m_part_add(self, part: str, material: str | None = None):
        r = self.p.part_add(part, material)
        self.changed("part", [part])
        return r

    def m_part_delete(self, part: str, remove_references: bool = False):
        """Section 57.3: a part still placed in the assembly or named by a suit is refused, naming every reference
        (error.data.references); remove_references: true removes them in the same history entry."""
        from . import wearer as W

        refs = W.references_to_part(self.p.doc, part)
        if refs and not remove_references:
            raise RpcError(f"part {part!r} is used by: {W.describe(refs)}. Delete with remove_references: true to "
                           "remove them too", "referenced", data={"references": W.with_text(refs)})
        r = self.p.part_delete(part)
        if refs:
            with self.p.lock:
                W.remove_references(self.p, refs)
            r = {**r, "removed": W.with_text(refs)}
            self._refs_changed(refs)
        self.changed("part", [part])
        return r

    def _refs_changed(self, refs: list[dict]):
        if any(x["kind"] != "suit_part" for x in refs):
            self.notify("assembly.changed", {"revision": self.p.doc["assembly"]["revision"]})
        if any(x["kind"] == "suit_part" for x in refs):
            self.notify("wearer.changed", {"revision": self.p.doc["wearer"]["revision"]})

    def m_project_validate(self):
        """Section 57.3: dangling references in the assembly and wearer blocks."""
        from . import wearer as W

        return {"problems": W.problems(self.p.doc)}

    def m_part_set_color(self, part: str, color=None):
        r = self.p.part_set_color(part, color)
        self.changed("part", [part])
        return r

    def m_requirements_put(self, requirement: dict):
        r = self.p.requirements_put(requirement)
        return r

    def m_requirements_list(self):
        return {"requirements": self.p.doc.get("requirements", [])}

    def m_requirements_delete(self, id: str):
        return self.p.requirements_delete(id)

    def m_requirements_eval(self, overrides: dict | None = None):
        try:
            return self.p.requirements_eval(overrides)
        except StudyError as e:
            raise RpcError(str(e), "validation") from e

    def m_locks_set(self, target: str, locked: bool = True):
        return self.p.locks_set(target, locked)

    def m_locks_list(self):
        return {"locks": self.p.doc.get("locks", [])}

    def m_annotations_set(self, items: list, snapshot: str | None = None):
        r = self.p.annotations_set(items, snapshot)
        self._autosave()
        return r

    def m_annotations_list(self):
        return self.p.annotations

    def m_annotations_clear(self):
        r = self.p.annotations_clear()
        self._autosave()
        return r

    def m_part_set_material(self, part: str, material: str):
        r = self.p.part_set_material(part, material)
        self.changed("part", [part])
        return r

    def m_region_set(self, name: str, part: str, select: str | None = None):
        r = self.p.region_set(name, part, select)
        self.changed("region", [part])
        return r

    def m_region_list(self):
        return {"regions": self.p.region_list()}

    # section 51.2: assembly data (one history entry per op; assembly.changed tells anvil-motion to reload)
    def _asm_changed(self, r: dict) -> dict:
        self.notify("assembly.changed", {"revision": r["revision"]})
        return r

    def m_assembly_get(self):
        from . import assembly as A

        return A.get(self.p)

    def m_assembly_instance_add(self, part: str, pose: dict | None = None, grounded: bool | None = None,
                                id: str | None = None, link: str | None = None):
        from . import assembly as A

        return self._asm_changed(A.instance_add(self.p, part, pose, grounded, id, link))

    def m_assembly_instance_set_pose(self, id: str, pose: dict):
        from . import assembly as A

        return self._asm_changed(A.instance_set_pose(self.p, id, pose))

    def m_assembly_instance_delete(self, id: str, remove_references: bool = False):
        """Section 57.3: refused while a suit part rides on the instance (remove_references: true removes those
        too); the instance's surface conditions and bonds go with it, and the reply lists them."""
        from . import assembly as A
        from . import wearer as W

        refs = W.references_to_instance(self.p.doc, id)
        suits = [x for x in refs if x["kind"] == "suit_part"]
        if suits and not remove_references:
            raise RpcError(f"instance {id!r} is used by: {W.describe(suits)}. Delete with remove_references: true "
                           "to remove them too", "referenced", data={"references": W.with_text(suits)})
        r = A.instance_delete(self.p, id)
        if refs:
            with self.p.lock:
                W.remove_references(self.p, refs)
            r = {**r, "removed": W.with_text(refs), "revision": self.p.doc["assembly"]["revision"]}
            if suits:
                self.notify("wearer.changed", {"revision": self.p.doc["wearer"]["revision"]})
        return self._asm_changed(r)

    # section 57: the wearer and the suits (one history entry per op; wearer.changed tells anvil-motion to reload)
    def _wearer_changed(self, r: dict) -> dict:
        self.notify("wearer.changed", {"revision": r["revision"]})
        return r

    def m_wearer_set_profile(self, profile=None):
        from . import wearer as W

        return self._wearer_changed(W.set_profile(self.p, profile))

    def m_wearer_suit_set(self, suit: dict):
        from . import wearer as W

        return self._wearer_changed(W.suit_set(self.p, suit))

    def m_wearer_suit_delete(self, id: str):
        from . import wearer as W

        return self._wearer_changed(W.suit_delete(self.p, id))

    def m_wearer_set_active(self, id: str | None = None):
        from . import wearer as W

        return self._wearer_changed(W.set_active(self.p, id))

    def m_assembly_set_grounded(self, id: str, grounded: bool):
        from . import assembly as A

        return self._asm_changed(A.set_grounded(self.p, id, grounded))

    def m_assembly_bond_set(self, instance_a: str, faces_a: list, instance_b: str, faces_b: list,
                            kind: str | None = None):
        from . import assembly as A

        return self._asm_changed(A.bond_set(self.p, instance_a, faces_a, instance_b, faces_b, kind))

    def m_assembly_surface_set(self, instance: str, faces: list, condition: str | None = None,
                               record: str | None = None, source: str | None = None):
        from . import assembly as A

        return self._asm_changed(A.surface_set(self.p, instance, faces, condition, record, source))

    # section 51.2: what anvil-motion reads from the engine (read-only; the build is cached per revision)
    def m_geometry_faces(self, part: str):
        b = self.p.built(part)
        if b.shape is None:
            raise RpcError(f"part {part!r} has no solid", "geometry")
        return {"part": part, "revision": self.p.revision, "faces": G.face_info(b)}

    def m_part_mass_properties(self, part: str):
        from .materials import prop_si

        b = self.p.built(part)
        mat = self.p.part_material(part)
        if not mat:
            raise RpcError(f"part {part!r} has no material, so it has no density", "validation")
        rec = self.p.db.prop(mat, "rho")
        if rec is None:
            raise RpcError(f"material {mat!r} has no density (rho) record", "validation")
        mp = G.mass_properties(b, float(prop_si(rec)))
        return {"part": part, "revision": self.p.revision, **mp, "material": mat,
                "density": float(prop_si(rec)), "density_source": rec.get("source")}

    def m_geometry_tessellate(self, part: str, upto: str | None = None):
        if upto is not None:
            pd = self.p.part_doc(part)
            others = {k: v for k, v in self.p.built_all().items() if k != part}
            b = G.build_part(pd, self.p.param_quantities(), others, upto=upto)
        else:
            b = self.p.built(part)
        out = G.tessellate(b)
        out["regions"] = self.p.regions_of(part) if upto is None else {}
        return out

    def m_geometry_pick(self, part: str, face_index: int):
        return G.pick(self.p.built(part), int(face_index), self.p.regions_of(part))

    def m_geometry_pick_edge(self, part: str, edge_index: int):
        return G.pick_edge(self.p.built(part), int(edge_index))

    def m_geometry_edges(self, part: str):
        return {"part": part, "edges": G.edges_info(self.p.built(part))}

    def m_geometry_edge_near(self, part: str, point: list, n: int = 5, face: str | None = None):
        if not (isinstance(point, (list, tuple)) and len(point) == 3):
            raise RpcError("point must be [x, y, z] in metres", "validation")
        return {"part": part, "edges": G.edge_near(self.p.built(part), point, int(n), face)}

    def _measured(self, part: str | None, instance: str | None, where: str):
        """(Built, frame): a part in its own frame, or an assembly instance moved by its pose (exo-trial M19:
        measure ignored poses, so a part posed at +110 deg measured the same as unposed)."""
        if (part is None) == (instance is None):
            raise RpcError(f"{where}: give part (its own frame) or instance (posed in the assembly), not "
                           f"{'both' if part else 'neither'}", "validation")
        if part is not None:
            return self.p.built(part), f"part {part} (its own frame)"
        from . import assembly

        it = next((i for i in assembly.get(self.p)["assembly"].get("instances", []) if i["id"] == instance), None)
        if it is None:
            raise RpcError(f"{where}: no instance {instance!r} in the assembly", "validation")
        return G.posed(self.p.built(it["part"]), it["pose"]), f"instance {instance} (assembly frame)"

    def m_geometry_measure(self, part: str | None = None, faces: list[int] | None = None, region: str | None = None,
                           a: dict | None = None, b: dict | None = None, instance: str | None = None):
        if a is not None or b is not None:
            if not (a and b):
                raise RpcError("cross-part measure needs both a and b")
            ba, fa = self._measured(a.get("part"), a.get("instance"), "a")
            bb, fb = self._measured(b.get("part"), b.get("instance"), "b")
            ea = G.resolve_entity(ba, a.get("face"), a.get("edge"))
            eb = G.resolve_entity(bb, b.get("face"), b.get("edge"))
            out = G.measure_pair(ea, eb)
            if "assembly" in fa or "assembly" in fb:
                if "assembly" not in fa or "assembly" not in fb:
                    raise RpcError("a and b must both be instances (assembly frame) or both parts", "validation")
            return {**out, "frame": f"a: {fa}; b: {fb}"}
        b, frame = self._measured(part, instance, "geometry.measure")
        part = b.part
        mat = self.p.part_material(part)
        rho = None
        if mat:
            rec = self.p.db.prop(mat, "rho")
            rho = prop_si(rec) if rec else None
        idx = faces
        if region:
            idx = self.p.region_faces(region, part)
        return {**G.measure(b, rho, idx), "frame": frame}

    def m_study_put(self, study: dict):
        r = self.p.study_put(study)
        self.changed("study", [])
        return r

    def m_study_delete(self, id: str):
        if id in self.solving and self.solving[id].is_alive():
            raise RpcError(f"study {id!r} is solving; wait for study.done", "solver")
        r = self.p.study_delete(id)
        self.changed("study", [])
        return r

    def m_study_list(self):
        return {"studies": [{"id": sid, "question": s.get("question"), "stale": sid in self.p.stale,
                             "has_result": sid in self.p.results,
                             "status": self.p.results.get(sid, {}).get("status")}
                            for sid, s in self.p.studies.items()]}

    def m_study_get(self, id: str):
        if id not in self.p.studies:
            raise RpcError(f"no study {id!r}")
        out = {"study": self.p.studies[id]}
        sl = _study_stale_links(self.p, self.p.studies[id])
        if sl:
            out["stale_links"] = sl
        return out

    def _run(self, id: str):
        from .study import StudyRun

        if id not in self.p.studies:
            raise RpcError(f"no study {id!r}")
        return StudyRun(self.p, self.p.studies[id])

    def _not_motion(self, id: str, what: str):
        """Section 51.4: motion studies are stored here, run by anvil-motion."""
        st = self.p.studies.get(id) or {}
        if st.get("kind") == "motion":
            raise RpcError(f"study {id!r} is a motion study: the engine stores it but does not {what} it; use "
                           f"{'motion.study_validate' if what == 'validate' else 'run.start'} on the motion "
                           "service at ws://127.0.0.1:7881", "not_supported",
                           data={"service": "anvil-motion", "url": "ws://127.0.0.1:7881",
                            "method": "motion.study_validate" if what == "validate" else "run.start"})

    def m_study_validate(self, id: str | None = None, study: dict | None = None):
        """study.validate {id} (a stored study) or {study: <document>} (trial2 #1): a document is validated
        without being stored, so no study is added and no history entry made in the user's project."""
        if (id is None) == (study is None):
            raise RpcError("study.validate takes id (a stored study) or study (a document to check without "
                           "storing it), not " + ("both" if id is not None else "neither"), "validation")
        if study is not None:
            from .study import StudyRun

            if study.get("kind") == "motion":
                raise RpcError("a motion study is validated by the motion service (motion.study_validate at "
                               "ws://127.0.0.1:7881)", "not_supported")
            return StudyRun(self.p, study).validate()
        self._not_motion(id, "validate")
        return self._run(id).validate()

    def m_engine_study_functions(self):
        """The functions an expression may call and the reserved names (trial2 #4, #5): from the same tables
        parsing and validation use, so a client's listing cannot drift."""
        from anvil_lang.expr import FUNCTIONS, reserved_names_text

        return {"functions": dict(FUNCTIONS), "reserved": reserved_names_text(),
                "units_in_equations": "never: a literal 0 takes any unit; any other value with a unit goes in a "
                                      "constant"}

    def m_study_solve(self, id: str, overrides: dict | None = None):
        self._not_motion(id, "solve")
        if overrides:
            return self._what_if(id, overrides)
        run = self._run(id)
        v = run.validate()
        if not v["valid"]:
            # the reply text carries the errors themselves: "invalid (1 errors)" reached a user with nothing
            # to act on (beginner review)
            every = "; ".join(f"{e_.get('where')}: {e_.get('message')}" for e_ in v["errors"])
            raise RpcError(f"study {id!r} is invalid ({len(v['errors'])} errors): {every}", "validation",
                           data={"errors": v["errors"], "warnings": v["warnings"]})
        if id in self.solving and self.solving[id].is_alive():
            raise RpcError(f"study {id!r} is already solving", "solver")

        epoch = self.epoch
        origin = _origin()

        def work():
            from .isolate import solve_in_child

            handle = self.handles.setdefault(id, {})
            handle.clear()
            try:
                res, blobs, sections = solve_in_child(
                    self.p, self.p.studies[id],
                    lambda f, m: self.notify("study.progress", {"id": id, "fraction": round(f, 4), "message": m,
                                                                 **origin}),
                    lock=self.p.lock, handle=handle)
                if self.epoch != epoch:
                    # another project was opened meanwhile (refused now, but never write into it)
                    log.warning("solve %s finished after a project change; result discarded", id)
                    self.notify("study.done", {**origin, "id": id, "status": "discarded",
                                               "error": {"kind": "busy", "message": "the project changed while "
                                                         "this study solved; its result was not written"}})
                    return
                sl = _study_stale_links(self.p, self.p.studies[id])
                if sl:
                    res["stale_links"] = sl
                    for c in res.get("checks", []):  # a performance requirement on a stale link: warn
                        if str(c.get("name", "")).startswith("req:") and c.get("status") == "pass":
                            c["status"] = "warn"
                            c["detail"] = (c.get("detail", "") + f"; uses stale link {', '.join(sl)}").lstrip("; ")
                self.p.results[id] = res
                self.p.blobs[id] = blobs
                self.p.sections[id] = sections
                self.p.stale.discard(id)
                self._autosave(blobs=True)
                self.notify("study.done", {**origin, "id": id, "status": res["status"]})
            except StudyError as e:
                if e.kind == "cancelled":
                    self.p.results[id] = {"study": id, "status": "cancelled", "scalars": {}, "fields": {},
                                          "checks": []}
                    self.notify("study.done", {**origin, "id": id, "status": "cancelled"})
                    return
                if getattr(e, "trace", None):
                    log.error("solve %s failed in the child:\n%s", id, e.trace)
                self.p.results[id] = {"study": id, "status": "error", "error": e.to_dict(), "scalars": {},
                                      "fields": {}, "checks": [], **(getattr(e, "partial", None) or {})}
                self.notify("study.done", {**origin, "id": id, "status": "error", "error": e.to_dict()})
            except Exception as e:
                log.exception("solve %s", id)
                err = {"kind": "internal", "message": f"{type(e).__name__}: {e}"}
                self.p.results[id] = {"study": id, "status": "error", "error": err, "scalars": {}, "fields": {},
                                      "checks": []}
                self.notify("study.done", {**origin, "id": id, "status": "error", "error": err})

        t = threading.Thread(target=work, name=f"solve-{id}", daemon=True)
        from .isolate import solve_queue

        q = solve_queue()
        ahead = (q["running"] or {}).get("id") or (q["queued"][-1] if q["queued"] else None)
        self.solving[id] = t
        t.start()
        # r87: accepted at once; it may wait behind another solve (study.progress says so while it waits)
        return {"id": id, "started": True, "queued_behind": ahead}

    def _what_if(self, id: str, overrides: dict):
        """Contract section 29: solve as if project parameters had other values; nothing is committed."""
        from .project import WHATIF
        from .study import StudyRun

        if id not in self.p.studies:
            raise RpcError(f"no study {id!r}")
        try:
            ov, locked = self.p.check_overrides(overrides)
            shadow = self.p.shadow(ov)
            v = StudyRun(shadow, shadow.studies[id]).validate()
        except StudyError as e:
            raise RpcError(str(e), "validation") from e
        if not v["valid"]:
            raise RpcError(f"study {id!r} is invalid with these overrides ({len(v['errors'])} errors): " + "; ".join(
                f"{e_.get('where')}: {e_.get('message')}" for e_ in v["errors"]), "validation",
                           data={"errors": v["errors"], "warnings": v["warnings"], "overrides": ov})
        self.what_if_k = getattr(self, "what_if_k", 0) + 1
        rid = f"{id}{WHATIF}{self.what_if_k}"
        rev = self.p.revision

        def work():
            from .isolate import solve_in_child

            try:
                res, blobs, sections = solve_in_child(
                    self.p, self.p.studies[id],
                    lambda f, m: self.notify("study.progress", {"id": rid, "fraction": round(f, 4), "message": m}),
                    lock=self.p.lock, overrides=ov)
                res.update({"result_id": rid, "what_if": True, "overrides": ov, "overridden_locks": locked})
            except StudyError as e:
                res, blobs, sections = ({"study": id, "result_id": rid, "status": "error", "error": e.to_dict(),
                                         "scalars": {}, "fields": {}, "checks": [], "what_if": True,
                                         "overrides": ov, "overridden_locks": locked,
                                         **(getattr(e, "partial", None) or {})}, {}, {})
            except Exception as e:
                log.exception("what-if solve %s", rid)
                res, blobs, sections = ({"study": id, "result_id": rid, "status": "error",
                                         "error": {"kind": "internal", "message": f"{type(e).__name__}: {e}"},
                                         "scalars": {}, "fields": {}, "checks": [], "what_if": True,
                                         "overrides": ov, "overridden_locks": locked}, {}, {})
            with self.p.lock:
                if self.p.revision != rev or id not in self.p.studies:
                    # the project changed while this solved: its result describes a model that is gone
                    self.notify("study.done", {"id": rid, "parent": id, "what_if": True, "status": "discarded",
                                               "detail": "the project changed during the what-if solve"})
                    return
                self.p.results[rid] = res
                self.p.blobs[rid] = blobs
                self.p.sections[rid] = sections
            self.notify("study.done", {"id": rid, "parent": id, "what_if": True, "status": res["status"]})

        t = threading.Thread(target=work, name=f"solve-{rid}", daemon=True)
        self.solving[rid] = t
        t.start()
        return {"id": id, "result_id": rid, "started": True, "what_if": True, "overrides": ov,
                "overridden_locks": locked}

    # contract section 56 (CR-33): the engine runs a sweep as one request
    def m_study_sweep(self, id: str, points: list, outputs: list | None = None, parallel="auto"):
        from .sweep import Sweep

        if id not in self.p.studies:
            raise RpcError(f"no study {id!r}")
        self._not_motion(id, "solve")
        if not isinstance(points, list) or not points or not all(isinstance(q, dict) for q in points):
            raise RpcError("points is a non-empty list of {overrides}", "validation")
        if parallel != "auto" and not (isinstance(parallel, int) and parallel >= 1):
            raise RpcError('parallel is "auto" or a positive integer', "validation")
        sw = Sweep(self, id, points, outputs, parallel)
        self.__dict__.setdefault("sweeps", {})[sw.id] = sw

        def work():
            try:
                sw.run()
            except Exception as e:  # the runner reports per point; this is a bug in the runner itself
                log.exception("sweep %s", sw.id)
                sw.status = "error"
                self.notify("study.sweep_done", {"sweep_id": sw.id, "status": "error",
                                                 "error": f"{type(e).__name__}: {e}", "points": []})

        threading.Thread(target=work, name=f"sweep-{sw.id}", daemon=True).start()
        return {"sweep_id": sw.id, "points": len(points)}

    def _sweep(self, sweep_id: str):
        sw = self.__dict__.get("sweeps", {}).get(sweep_id)
        if sw is None:
            raise RpcError(f"no sweep {sweep_id!r}", "validation")
        return sw

    def m_study_sweep_cancel(self, sweep_id: str):
        sw = self._sweep(sweep_id)
        sw.cancel()
        return {"sweep_id": sweep_id, "cancelling": True}

    def m_study_sweep_check(self, sweep_id: str, points: list):
        sw = self._sweep(sweep_id)
        if sw.expired():
            raise RpcError(f"sweep {sweep_id!r} expired (the project changed or 30 minutes passed); re-run it",
                           "validation")
        if sw.status == "running":
            raise RpcError(f"sweep {sweep_id!r} is still running; check after study.sweep_done", "validation")
        threading.Thread(target=lambda: sw.check(list(points)), name=f"sweepcheck-{sweep_id}", daemon=True).start()
        return {"sweep_id": sweep_id, "checking": list(points)}

    def m_study_cancel(self, id: str):
        """Kill a running solve's child process; the study reports status "cancelled"."""
        h = self.handles.get(id) or {}
        proc = h.get("proc")
        t = self.solving.get(id)
        if t is None or not t.is_alive():
            raise RpcError(f"study {id!r} is not solving", "validation")
        h["cancelled"] = True
        if proc is None:  # still queued behind another solve: it stops when it next checks (within 1 s)
            return {"id": id, "cancelled": True, "queued": True}
        try:
            proc.kill()
        except Exception:
            pass
        return {"id": id, "cancelled": True}

    def m_study_eval(self, id: str, expr: str, region: str | None = None, time_index: int | None = None):
        """Contract section 45: read-only evaluation against the stored result."""
        from .requirements import eval_expr

        if id not in self.p.studies:
            raise RpcError(f"no study {id!r}")
        if id not in self.p.results:
            raise RpcError(f"study {id!r} is not solved; call study.solve", "validation")
        text = expr if region is None else expr.replace("$region", region)
        try:
            out = eval_expr(self.p, self.p.studies[id], self.p.results[id], text, time_index)
        except StudyError as e:
            raise RpcError(str(e), "validation") from e
        if id in self.p.stale:
            out["stale"] = True
        return out

    def m_study_result(self, id: str):
        if id not in self.p.results:
            if id in self.solving and self.solving[id].is_alive():
                raise RpcError(f"study {id!r} is still solving", "solver")
            raise RpcError(f"study {id!r} has no result; call study.solve", "validation")
        r = dict(self.p.results[id])
        r["stale"] = id in self.p.stale
        return r

    def m_study_field(self, id: str, quantity: str):
        b = self.p.blobs.get(id, {}).get(quantity)
        if b is None:
            raise RpcError(f"no field {quantity!r} in the result of {id!r}")
        return {"data_b64": base64.b64encode(b).decode()}

    def m_materials_get(self, id: str, all_rows: bool = False):
        try:
            m = self.p.db.get(id, all_rows)
        except LookupError as e:
            raise RpcError(str(e)) from e
        if m is None:
            raise RpcError(f"no material {id!r}")
        return m

    def m_materials_search(self, q: str = ""):
        return {"results": self.p.db.search(q)}

    def m_materials_set_class(self, id: str, source: str, added_by: str = "user", **kw):
        """materials.set_class {id, class, source}: what a material IS (metal, polymer, composite, ...), with the
        phrase it rests on (a sheet's family line). "class" is a Python keyword, hence **kw: it is the only
        extra key accepted. added_by is the connection's fact (dispatch sets it), never the caller's claim."""
        extra = sorted(set(kw) - {"class"})
        if extra or "class" not in kw:
            raise RpcError(f"materials.set_class takes: id, class, source (got: {', '.join(extra) or 'no class'})",
                           "validation")
        cls = kw["class"]
        if not isinstance(source, str) or not source.strip():
            raise RpcError("materials.set_class: source is the phrase the class rests on (e.g. the sheet's "
                           "composition line)", "validation")
        try:
            self.p.db.set_class(id, cls, source, added_by)
        except ValueError as e:
            raise RpcError(str(e), "validation") from e
        except LookupError as e:
            raise RpcError(f"{e}: put its properties first", "validation") from e
        return {"id": id, "class": cls}

    def m_materials_put(self, record: dict):
        try:
            return self.p.db.put(record)
        except ValueError as e:
            raise RpcError(str(e)) from e

    # links to external services (contract section 40)
    def m_link_put(self, link: dict):
        from . import links

        r = links.put(self.p, link)
        self.notify("link.changed", {"id": r["id"], "status": link.get("status", "fresh")})
        return r

    def m_link_get(self, id: str):
        from . import links

        return links.get(self.p, id)

    def m_link_list(self):
        from . import links

        return links.list_(self.p)

    def m_link_update(self, id: str, source: dict | None = None, parts: list | None = None,
                      parameters: dict | None = None, basis: dict | None = None):
        from . import links

        r = links.update(self.p, id, source or {}, parts or [], parameters or {}, basis)
        self.notify("link.changed", {"id": id, "status": "fresh", "revision": r["revision"]})
        self.changed("link", [])
        return r

    def m_link_mark_stale(self, id: str, source_hash: str, detail: str | None = None):
        from . import links

        r = links.mark_stale(self.p, id, source_hash, detail)
        self._autosave()  # saved with the document, but not a history entry
        self.notify("link.changed", {"id": id, "status": r["status"]})
        return r

    def m_link_delete(self, id: str, keep_items: bool = True):
        from . import links

        r = links.delete(self.p, id, keep_items)
        self.notify("link.changed", {"id": id, "status": "deleted"})
        self.changed("link", [])
        return r

    def m_link_reset_override(self, id: str, item: str):
        from . import links

        return links.reset_override(self.p, id, item)

    # generative design (contract section 39): the extracted surface becomes a part, outside the solve
    def m_topology_make_part(self, study: str, id: str | None = None):
        import os
        from pathlib import Path

        stl = (self.p.blobs.get(study) or {}).get("__topology_stl")
        res = self.p.results.get(study) or {}
        if stl is None or not res.get("topology"):
            raise RpcError(f"study {study!r} has no topology result with an extracted surface; solve it first",
                           "validation")
        design = next((e for e in self.p.studies[study].get("equations", []) if e.get("topology")), None)
        region = design.get("region") if design else None
        src_part = region[0] if isinstance(region, list) else str(region).split(".")[0]
        base = id or f"{src_part}-topo"
        ids = {q["id"] for q in self.p.doc.get("parts", [])}
        pid, k = base, 1
        while pid in ids:
            pid, k = f"{base}-{k}", k + 1
        if self.p.path:
            d = Path(self.p.path).parent / "exports"
            d.mkdir(parents=True, exist_ok=True)
            f = d / f"{pid}.stl"
            ref = os.path.relpath(f, Path(self.p.path).parent)
        else:
            from .materials import data_dir

            d = Path(data_dir()) / "meshes"
            d.mkdir(parents=True, exist_ok=True)
            f = d / f"{pid}.stl"
            ref = str(f)
        f.write_bytes(stl)
        mat = self.p.part_material(src_part) if src_part in ids else None
        with self.p.lock:
            self.p.doc.setdefault("parts", []).append(
                {"id": pid, "material": mat, "features": [{"op": "mesh_solid", "id": "m1", "file": ref}],
                 "origin": {"topology": study}})
            self.p._invalidate()
        b = self.p.built(pid)
        if b.shape is None:
            raise RpcError(f"the extracted surface did not build into a solid: {b.errors}", "geometry")
        self.changed("part", [pid])
        # the part's build warnings in the reply (manager-18: an import note on topology's own surface must be
        # visible where the part is made, not only in a later study)
        return {"part": pid, "file": ref, "volume_m3": float(b.shape.volume), "faces": len(b.faces),
                "warnings": [w.get("message", k) for k, w in sorted((b.warnings or {}).items())]}

    # export and BOM facts (contract section 38): read-only
    def m_geometry_export(self, target="all", format: str = "stl", tolerance=None, units: str = "mm",
                          split: bool = False, inline: bool = False, path: str | None = None,
                          overwrite: bool = False):
        from . import export

        if not isinstance(overwrite, bool):
            raise RpcError(f"overwrite must be true or false, got {overwrite!r}", "validation")
        return export.export(self.p, target, format, tolerance, units, split, inline, path, overwrite)

    def m_geometry_bom(self):
        from . import export

        return export.bom(self.p)

    # workshop profile (contract section 37): user-level data, like materials rows
    def m_workshop_get(self):
        from . import workshop

        return workshop.get()

    def m_workshop_put(self, profile: dict):
        from . import workshop

        r = workshop.put(profile)
        self.notify("workshop.changed", r)
        return r

    def m_workshop_patch(self, op: str, path: str, value=None, **kw):
        from . import workshop

        r = workshop.patch(op, path, value, kw.get("from"))
        self.notify("workshop.changed", r)
        return r

    def m_purchased_get(self):
        return {"purchased": self.p.doc.get("purchased", [])}

    def m_purchased_set(self, items: list):
        return self.p.purchased_set(items)

    def m_project_set_bom(self, bom: dict | None = None):
        return self.p.bom_set(bom)

    def m_part_set_bom(self, part: str, group: str | None = None, options: list | None = None):
        r = self.p.part_set_bom(part, group, options)
        self.changed("part", [part])
        return r

    # mechanisms (contract section 28): data like materials rows; agents may put them
    def m_mechanisms_put(self, name: str, yaml: str, source: str, licence: str | None = None,
                         url: str | None = None, citation: str | None = None, added_by: str = "user"):
        from . import mechanisms

        r = mechanisms.put(name, yaml, source, licence, url, citation, added_by)
        self.notify("mechanisms.changed", {"name": r["name"]})
        return r

    def m_mechanisms_list(self):
        from . import mechanisms

        return {"mechanisms": mechanisms.list_all()}

    def m_mechanisms_get(self, name: str):
        from . import mechanisms

        return mechanisms.get(name)

    def m_mechanisms_delete(self, name: str):
        from . import mechanisms

        r = mechanisms.delete(name, self.p.studies)
        self.notify("mechanisms.changed", {"name": r["name"]})
        return r

    # ui.* forwarded to the UI
    def _ui(self, command: str, args: dict):
        self.notify("ui.command", {"command": command, "args": args})
        return {"ok": True, "clients": len(self.clients)}

    # history (contract section 15)
    def m_history_undo(self):
        rev0 = (self.p.doc.get("assembly") or {}).get("revision")
        w0 = (self.p.doc.get("wearer") or {}).get("revision")
        r = self.p.undo()
        self.changed("history")
        rev1 = (self.p.doc.get("assembly") or {}).get("revision")
        if rev1 != rev0:  # an assembly op was undone/redone: anvil-motion must reload, as after the op itself
            self.notify("assembly.changed", {"revision": rev1 or 0})
        w1 = (self.p.doc.get("wearer") or {}).get("revision")
        if w1 != w0:  # the same for the wearer block (section 57)
            self.notify("wearer.changed", {"revision": w1 or 0})
        return r

    def m_history_redo(self):
        rev0 = (self.p.doc.get("assembly") or {}).get("revision")
        w0 = (self.p.doc.get("wearer") or {}).get("revision")
        r = self.p.redo()
        self.changed("history")
        rev1 = (self.p.doc.get("assembly") or {}).get("revision")
        if rev1 != rev0:  # an assembly op was undone/redone: anvil-motion must reload, as after the op itself
            self.notify("assembly.changed", {"revision": rev1 or 0})
        w1 = (self.p.doc.get("wearer") or {}).get("revision")
        if w1 != w0:  # the same for the wearer block (section 57)
            self.notify("wearer.changed", {"revision": w1 or 0})
        return r

    def m_history_list(self):
        return self.p.history_list()

    def m_study_section(self, id: str, quantity: str, plane: dict, time_index: int | None = None):
        from .section import section_blob

        data = self.p.sections.get(id, {}).get(quantity)
        if data is None:
            raise RpcError(f"no solved field {quantity!r} for {id!r}; solve the study first")
        try:
            blob = section_blob(*data, plane["origin"], plane["normal"], time_index)
        except (KeyError, ValueError, IndexError) as e:
            raise RpcError(f"bad section request: {e}") from e
        return {"data_b64": base64.b64encode(blob).decode()}

    def m_ui_report(self, **kw):
        self.ui_state.update(kw)
        return {"ok": True}

    def m_ui_state(self):
        return self.ui_state

    def m_engine_study_kinds(self):
        """The study kinds study.validate accepts, each with a doc (and an example where it runs here)."""
        import copy

        from .study import BLOCKS_DOC, INTERFACES_DOC, STUDY_KINDS, STUDY_KINDS_NOTE

        # interfaces and blocks are not kinds (kind values are validated against STUDY_KINDS): sibling keys
        return {"kinds": copy.deepcopy(STUDY_KINDS), "note": STUDY_KINDS_NOTE,
                "interfaces": copy.deepcopy(INTERFACES_DOC), "blocks": copy.deepcopy(BLOCKS_DOC)}

    def m_engine_feature_ops(self):
        """Every feature op with its fields, kinds, defaults and an example: the schema feature.add validates
        against, so a client's reference (anvil feature ops) cannot drift from the engine."""
        from . import feature_schema

        return feature_schema.reference()

    def m_engine_info(self):
        from . import solver as LS

        return {"name": "anvil-engine", "contract_version": 0, "methods": sorted(METHODS),
                "memory_budget": LS.budget(), "total_ram": LS.total_ram()}


METHODS: dict[str, str] = {}
for _n in dir(Engine):
    if _n.startswith("m_"):
        METHODS[_n[2:].replace("_", ".", 1)] = _n
METHODS["engine.hello"] = "hello"
for _ui in ("camera", "highlight", "select", "show_result"):
    METHODS[f"ui.{_ui}"] = f"ui:{_ui}"


MUTATING = {"project.new", "project.open", "project.save", "param.set", "param.delete", "project.set_workshop",
            "feature.add", "feature.update",
            "feature.delete", "part.add", "part.delete", "part.set_material", "part.set_color", "region.set",
            "study.put", "study.delete", "requirements.put", "requirements.delete", "locks.set", "purchased.set",
            "project.set_bom", "part.set_bom",
            "param.set_label", "link.put", "link.update", "link.delete", "link.reset_override",
            "topology.make_part", "assembly.instance_add", "assembly.instance_set_pose",
            "assembly.instance_delete", "assembly.set_grounded", "assembly.surface_set", "assembly.bond_set",
            "wearer.set_profile", "wearer.suit_set", "wearer.suit_delete", "wearer.set_active"}


def lock_targets(method: str, p: dict) -> list[str]:
    """Targets a mutating call would change (contract 23.2)."""
    if method == "param.set":
        return [f"param:{p.get('name')}"]
    if method in ("feature.add", "feature.update", "feature.delete"):
        t = [f"part:{p.get('part')}"]
        if p.get("id"):
            t.append(f"feature:{p.get('part')}#{p.get('id')}")
        return t
    if method in ("part.delete", "part.set_material", "part.set_color"):
        return [f"part:{p.get('part', p.get('id'))}"]  # M17: "part" is the name; "id" still accepted
    return []


async def _send(ws, msg):
    try:
        await ws.send(msg)
    except Exception:
        pass


def _err(id_, code, message, kind, data=None):
    d = {"kind": kind}
    if data:
        d.update(data)
    return {"jsonrpc": "2.0", "id": id_, "error": {"code": code, "message": message, "data": d}}


async def handle(engine: Engine, ws):
    engine.clients.add(ws)
    ws.anvil_client = "ui"  # no hello = ui (r29)
    try:
        async for raw in ws:
            try:
                req = json.loads(raw)
            except json.JSONDecodeError:
                await ws.send(json.dumps(_err(None, -32700, "parse error", "validation")))
                continue
            batch = req if isinstance(req, list) else [req]
            outs = []
            for r in batch:
                out = await dispatch(engine, r, ws)
                if out is not None:
                    outs.append(out)
            if outs:
                await ws.send(json.dumps(outs if isinstance(req, list) else outs[0], default=_jsonable))
    except websockets.ConnectionClosed:
        pass
    finally:
        engine.clients.discard(ws)


def _study_stale_links(project, study: dict) -> list:
    """Section 40: links (stale/broken) whose owned parameters the study reads or whose parts it covers."""
    if not project.doc.get("links"):
        return []
    import re as _re

    from . import links

    text = json.dumps(study)
    from anvil_lang.expr import identifiers

    names = identifiers(text)  # never a number's exponent letter (trial2 #3)
    parts = set()
    for e in study.get("equations", []):
        r = e.get("region")
        for x in (r if isinstance(r, list) else [r] if r else []):
            parts.add(str(x).split(".")[0])
    for b in study.get("boundary_conditions", []):
        if b.get("on"):
            parts.add(str(b["on"]).split(".")[0])
    return links.stale_links_for(project, study, names, parts)


def _label(method: str, params: dict, res) -> str:
    p = params if isinstance(params, dict) else {}
    if method == "link.update":
        return f"Update link {p.get('id')}"
    if method.startswith("assembly."):
        rid = (res or {}).get("id") or p.get("id") or p.get("instance") or p.get("part")
        return {"assembly.instance_add": f"Place {rid}", "assembly.instance_set_pose": f"Move {rid}",
                "assembly.instance_delete": f"Remove {rid}",
                "assembly.set_grounded": f"{'Ground' if p.get('grounded') else 'Unground'} {rid}",
                "assembly.surface_set": f"Surface of {rid}: {p.get('condition') or p.get('record')}"}.get(
                    method, method)
    if method.startswith("wearer."):
        suit = p.get("suit") if isinstance(p.get("suit"), dict) else {}
        sid = p.get("id") or suit.get("id")
        return {"wearer.set_profile": "Wearer profile", "wearer.suit_set": f"Suit {sid}",
                "wearer.suit_delete": f"Remove suit {sid}",
                "wearer.set_active": f"Active suit {p.get('id') or 'none'}"}.get(method, method)
    if method in ("link.put", "link.delete", "link.reset_override"):
        return f"{method.split('.', 1)[1].replace('_', ' ').capitalize()} link {p.get('id') or (p.get('link') or {}).get('id')}"
    f = p.get("feature") or {}
    if method == "feature.add":
        what = f.get("op", "feature")
        if f.get("distance"):
            what = ("Pull " if not str(f["distance"]).strip().startswith("-") else "Push ") + str(f["distance"]).lstrip("-")
        return f"{what} ({(res or {}).get('id', '')} on {p.get('part')})"
    if method == "feature.update":
        return f"Edit {p.get('id')} on {p.get('part')}"
    if method == "feature.delete":
        return f"Delete {p.get('id')} on {p.get('part')}"
    if method == "param.set":
        return f"Set {p.get('name')} = {p.get('value')}"
    if method in ("part.add", "part.delete"):
        return f"{'Add' if method == 'part.add' else 'Delete'} part {p.get('part', p.get('id'))}"
    if method == "requirements.put":
        r = p.get("requirement") or {}
        return f"Requirement {r.get('id')}"
    if method == "requirements.delete":
        return f"Delete requirement {p.get('id')}"
    if method == "locks.set":
        tgt = str(p.get("target", ""))
        return f"{'Lock' if p.get('locked', True) else 'Unlock'} {tgt.split(':', 1)[-1]}"
    if method == "part.set_color":
        return f"Colour of {p.get('part', p.get('id'))}"
    if method == "part.set_material":
        return f"Material of {p.get('part', p.get('id'))} = {p.get('material')}"
    if method == "region.set":
        return f"Region {p.get('name')}"
    if method == "study.put":
        return f"Study {(p.get('study') or {}).get('id')}"
    if method == "study.delete":
        return f"Delete study {p.get('id')}"
    return method


HISTORY_SKIP = {"project.new", "project.open", "project.save"}


# The JSON-RPC request being handled, and its client: set by dispatch; asyncio.to_thread copies it into the
# handler's thread, so a solve or sweep can stamp its progress with who started it (exo-trial batch 7: an
# unrelated CLI call printed another client's solve progress).
_REQUEST = contextvars.ContextVar("anvil_request", default=None)


def _origin() -> dict:
    r = _REQUEST.get()
    return {"request_id": r[0], "client": r[1]} if r else {}


def _type_ok(value, ann) -> bool | None:
    """True/False for the annotation types the handlers use; None when the annotation is not checkable."""
    import types
    import typing

    if ann is inspect.Parameter.empty or ann is typing.Any:
        return None
    origin = typing.get_origin(ann)
    if origin in (typing.Union, types.UnionType):
        got = [_type_ok(value, a_) for a_ in typing.get_args(ann)]
        return None if any(g is None for g in got) else any(got)
    if ann is type(None):
        return value is None
    base = origin or ann
    if base is bool:
        return isinstance(value, bool)
    if base is int:
        return isinstance(value, int) and not isinstance(value, bool)
    if base is float:
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if base in (str, dict, list):
        return isinstance(value, base)
    return None


def _describe(value) -> str:
    return f"the string {value!r}" if isinstance(value, str) else f"{type(value).__name__} {value!r}"[:80]


def _check_params(method: str, fn, params: dict) -> tuple[dict, str | None]:
    """One parameter layer for every method, from the handler's own signature, so it cannot drift
    (exo-trial M17: grounded "false" as a STRING was read as true; M10/M14: a missing or misnamed param
    leaked "missing 1 required positional argument"). Returns (params, a rename note or None)."""
    import typing

    sig = inspect.signature(fn)
    ps = {n: p_ for n, p_ in sig.parameters.items() if p_.kind not in (p_.VAR_POSITIONAL, p_.VAR_KEYWORD)}
    takes_kw = any(p_.kind == p_.VAR_KEYWORD for p_ in sig.parameters.values())
    names = ", ".join(n + ("" if p_.default is inspect.Parameter.empty else "?") for n, p_ in ps.items())
    renamed = None
    # "part" is the parameter's name everywhere; handlers that still say "id" for a part take "part" too
    if "part" in ps and "id" not in ps and "id" in params and "part" not in params:
        params = {**{k: v for k, v in params.items() if k != "id"}, "part": params["id"]}
        renamed = f"{method}: 'id' is deprecated here, the parameter is 'part'"
    unknown = sorted(set(params) - set(ps)) if not takes_kw else []
    if unknown:
        raise RpcError(f"{method} takes: {names} (got: {', '.join(unknown)})", "validation")
    missing = [n for n, p_ in ps.items() if p_.default is inspect.Parameter.empty and n not in params]
    if missing:
        raise RpcError(f"{method} needs {', '.join(missing)}; it takes: {names}", "validation")
    try:
        hints = typing.get_type_hints(fn)
    except Exception:  # noqa: BLE001 - an annotation that does not resolve is simply not checked
        hints = {}
    for n, v in params.items():
        ok = _type_ok(v, hints.get(n, inspect.Parameter.empty))
        if ok is False:
            words = {bool: "true or false", int: "an integer", float: "a number", str: "text", dict: "an object",
                     list: "a list"}
            want = hints[n]
            members = [a_ for a_ in (typing.get_args(want) or (want,)) if a_ is not type(None)]
            word = " or ".join(words.get(typing.get_origin(a_) or a_, str(a_).replace("typing.", ""))
                               for a_ in members)
            if len(members) < len(typing.get_args(want) or (want,)):
                word += " (or null)"
            raise RpcError(f"{method}: {n} must be {word}, got {_describe(v)}", "validation")
    return params, renamed


async def dispatch(engine: Engine, r: dict, ws=None):
    rid = r.get("id")
    method = r.get("method")
    params = r.get("params") or {}
    if not isinstance(method, str):
        return _err(rid, -32600, "invalid request", "validation")
    target = METHODS.get(method)
    if target is None:
        return _err(rid, -32601, f"method not found: {method}", "not_supported")
    if method == "engine.hello":
        if ws is not None and isinstance(params, dict):
            ws.anvil_client = str(params.get("client", "unknown"))
        from .study import CHECKS_VERSION, engine_rev, lang_rev

        return ({"jsonrpc": "2.0", "id": rid, "result": {"ok": True, "client": getattr(ws, "anvil_client", None),
                                                        "contract_version": 0, "contract": CONTRACT_REV, "checks_version": CHECKS_VERSION,
                                                        "engine_rev": engine_rev(), "lang_rev": lang_rev()}}
                if rid is not None else None)
    if getattr(ws, "anvil_client", "ui") == "agent" and isinstance(params, dict):
        hit = [t for t in lock_targets(method, params) if engine.p.locked(t)]
        if hit:
            return _err(rid, -32000, f"{method} would change locked {', '.join(hit)} (locked by the user)", "locked",
                        {"targets": hit})
        if method in ("locks.set", "requirements.put", "requirements.delete"):
            return _err(rid, -32000, f"{method} is the user's call, not an agent's", "locked")
    if method in ("mechanisms.put", "materials.set_class") and isinstance(params, dict):
        # who stored it is the connection's fact, not the caller's claim
        params = {**params, "added_by": "research-agent" if getattr(ws, "anvil_client", "ui") == "agent" else "user"}
    before = engine.p.snapshot() if method in MUTATING and method not in HISTORY_SKIP else None
    try:
        if target.startswith("ui:"):
            res = engine._ui(target[3:], params if isinstance(params, dict) else {})
        else:
            fn = getattr(engine, target)
            _REQUEST.set((rid, getattr(ws, "anvil_client", None)))
            if isinstance(params, dict):
                params, renamed = _check_params(method, fn, params)
            else:
                renamed = None
            # geometry and studies are CPU bound; keep the socket loop responsive
            if isinstance(params, list):
                res = await asyncio.to_thread(fn, *params)
            else:
                res = await asyncio.to_thread(fn, **params)
    except RpcError as e:
        return _err(rid, e.code, str(e), e.kind, e.data)
    except G.GeometryError as e:
        return _err(rid, -32000, str(e), "geometry")
    except StudyError as e:
        return _err(rid, -32000, str(e), e.kind, {"where": e.where} if e.where else None)
    except TypeError as e:
        return _err(rid, -32602, f"bad params for {method}: {e}", "validation")
    except Exception as e:
        log.exception("internal error in %s", method)
        return _err(rid, -32603, f"{type(e).__name__}: {e}", "internal", {"trace": traceback.format_exc()[-2000:]})
    if target.startswith("m_") and renamed and isinstance(res, dict):
        res = {**res, "warnings": list(res.get("warnings") or []) + [renamed]}
    if before is not None:
        engine.p.record(_label(method, params, res), getattr(ws, "anvil_client", "unknown"), before)
    if method in MUTATING or method.startswith("history."):
        await asyncio.to_thread(engine._autosave, method in ("study.delete", "project.open", "project.new"))
    if rid is None:
        return None
    return {"jsonrpc": "2.0", "id": rid, "result": res}


async def serve(host: str, port: int, project_path: str | None):
    p = Project(MaterialsDB())
    if project_path:
        p.open(project_path)
    elif p.restore():
        log.warning("restored session: %s (%d studies, %d results)", p.doc.get("name"), len(p.studies), len(p.results))
    engine = Engine(p)
    engine.loop = asyncio.get_running_loop()
    async with websockets.serve(lambda ws: handle(engine, ws), host, port, max_size=2 ** 28):
        log.warning("anvil-engine listening on ws://%s:%d (materials %s)", host, port, p.db.path)
        await asyncio.Future()


def main(argv=None):
    ap = argparse.ArgumentParser(prog="anvil-engine", description="anvil physics/geometry engine")
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("serve", help="run the JSON-RPC WebSocket server")
    s.add_argument("--host", default="127.0.0.1")
    s.add_argument("--port", type=int, default=7878)
    s.add_argument("--project", help="open this *.anvil.json at start")
    a = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s", stream=sys.stderr)
    logging.getLogger("skfem").setLevel(logging.WARNING)  # logs every assembly at INFO
    if a.cmd == "serve":
        try:
            asyncio.run(serve(a.host, a.port, a.project))
        except KeyboardInterrupt:
            return 0
        except OSError as e:
            print(f"anvil-engine: cannot listen on {a.host}:{a.port}: {e}", file=sys.stderr)
            return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
