"""Engine state: the project document, built geometry, studies and results."""

from __future__ import annotations

import copy
import json
import logging
import os
import re
import threading
from pathlib import Path
from typing import Any

from . import geometry as G
from .expr import StudyError
from .materials import MaterialsDB
from .units import UnitError, quantity

WHATIF = "~whatif-"  # scratch result ids: <study>~whatif-<k> (contract section 29)

CONTRACT_VERSION = 0


def new_doc(name: str = "untitled") -> dict:
    return {"contract_version": CONTRACT_VERSION, "name": name, "parameters": {}, "parts": [], "regions": {},
            "studies": []}



# default feature ids per op (one table: feature.add and its replay used to carry two copies, and every op
# missing from them fell back to "f", the fillet prefix: a pattern showed up as "Pattern f1")
FEATURE_PREFIX = {"sketch": "s", "extrude": "e", "hole": "h", "fillet": "f", "chamfer": "c", "revolve": "r",
                  "shell": "sh", "boolean": "b", "transform": "t", "pattern": "p", "mirror": "m", "sweep": "sw",
                  "loft": "l", "mesh_solid": "ms"}

log = logging.getLogger("anvil.project")

class DiskSpaceError(OSError):
    pass


DISK_MARGIN = 64 * 2 ** 20


def _size(n: int) -> str:
    """Bytes in the largest unit that keeps a nonzero leading digit: 0 bytes, 812 bytes, 3.4 KiB, 1.2 MiB."""
    for unit, k in (("GiB", 2 ** 30), ("MiB", 2 ** 20), ("KiB", 2 ** 10)):
        if n >= k:
            return f"{n / k:.1f} {unit}"
    return f"{n} bytes"


def atomic_write(path: Path, data: bytes) -> None:
    """Write `path` whole or not at all. Free space is checked first (the data plus a margin); the bytes go to
    a .tmp that replaces the file only when complete, and any failure removes the .tmp. trial2 (2026-11-26):
    autosave rewrote a 250 MB session.json plus its .tmp on every change, root filled up, and a failed write
    left a 76 MB .tmp behind while project.save failed with ENOSPC."""
    import shutil

    path.parent.mkdir(parents=True, exist_ok=True)
    free = shutil.disk_usage(path.parent).free
    old = path.stat().st_size if path.exists() else 0
    if free + 0 < len(data) + DISK_MARGIN:  # the .tmp exists next to the old file until the swap
        # adaptive units (manager-18: "0.0 MiB needed, 0.0 MiB free" could not tell a real 0 from a small file)
        raise DiskSpaceError(28, f"not enough free space to write {path.name}: {_size(len(data))} plus a "
                                 f"{_size(DISK_MARGIN)} margin needed, {_size(free)} free (old file {_size(old)} kept)")
    tmp = path.with_name(path.name + ".tmp")
    try:
        with open(tmp, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        tmp.replace(path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


def _drop_fields_dir(d: Path):
    """Remove a <id>.fields directory the engine wrote: only its .bin/.npz files, then the directory if
    that left it empty (a file someone else put there keeps it)."""
    if not d.is_dir():
        return
    for f in d.iterdir():
        if f.is_file() and f.suffix in (".bin", ".npz"):
            f.unlink()
    try:
        d.rmdir()
    except OSError:
        pass  # not empty: something that is not ours is in it


class Project:
    def __init__(self, db: MaterialsDB | None = None):
        self.db = db or MaterialsDB()
        self.lock = threading.RLock()
        self.doc = new_doc()
        self.path: Path | None = None
        self.studies: dict[str, dict] = {}
        self.study_files: dict[str, str] = {}
        self.results: dict[str, dict] = {}
        self.blobs: dict[str, dict[str, bytes]] = {}
        self.stale: set[str] = set()
        self._built: dict[str, G.Built] | None = None
        self.revision = 0
        self.max_revision = 0
        self.saved_revision: int | None = None
        self.history: list[dict] = []  # entries {label, source, before, after, rev_before, rev_after}
        self.cursor = 0  # entries[:cursor] are applied
        self.sections: dict[str, dict] = {}  # study -> quantity -> (p, t, vertex values)
        self.annotations: dict = {"items": [], "snapshot": None}  # session only, not the document

    def _bump(self):
        """Revisions are unique: after an undo, a new edit never reuses one."""
        self.max_revision += 1
        self.revision = self.max_revision
        self.drop_what_ifs()

    # ---------------------------------------------------------------- what-if (contract section 29)
    def drop_what_ifs(self, parent: str | None = None):
        """Scratch results belong to one document revision: any change drops them."""
        for d in (getattr(self, "results", {}), getattr(self, "blobs", {}), getattr(self, "sections", {})):
            for k in [k for k in d if WHATIF in k and (parent is None or k.split(WHATIF)[0] == parent)]:
                del d[k]

    def check_overrides(self, overrides: dict) -> tuple[dict, list[str]]:
        """(overrides as given, the overridden locked parameter names). Each name must be a
        project parameter and each value must keep that parameter's dimension."""
        if not isinstance(overrides, dict) or not overrides:
            raise StudyError("overrides is an object {<project parameter>: <value>}")
        params = self.param_quantities()
        out = {}
        for n, v in overrides.items():
            if n not in self.doc.get("parameters", {}):
                raise StudyError(f"override {n!r}: not a project parameter "
                                 f"(parameters: {', '.join(sorted(self.doc.get('parameters', {}))) or 'none'})")
            try:
                q = quantity(v, params)
            except Exception as e:
                raise StudyError(f"override {n}={v!r}: {e}") from e
            if n in params and q.dimensionality != params[n].dimensionality:
                raise StudyError(f"override {n}={v!r} has dimension {q.dimensionality}, "
                                 f"the parameter has {params[n].dimensionality}")
            out[n] = v
        return out, sorted(n for n in out if self.locked(f"param:{n}"))

    def shadow(self, overrides: dict) -> "Project":
        """A throwaway copy of this project with parameters overridden: nothing here changes."""
        q = Project(self.db)
        with self.lock:
            q.doc = copy.deepcopy(self.doc)
            q.studies = copy.deepcopy(self.studies)
            q.path = self.path
        q.doc.setdefault("parameters", {}).update(overrides)
        q._invalidate(mark_stale=False)
        return q

    # ---------------------------------------------------------------- lifecycle
    def new(self, name: str = "untitled"):
        with self.lock:
            self.doc = new_doc(name)
            self.path = None
            self.studies, self.study_files, self.results, self.blobs = {}, {}, {}, {}
            self.sections = {}
            self._invalidate()
            self.history, self.cursor, self.saved_revision = [], 0, None

    @staticmethod
    def _absolute(path: str, what: str) -> Path:
        """A client path must be absolute (a leading ~ is fine): a relative one would resolve against the
        engine's own working directory, which for an installed anvil is its ownbox checkout (exo-trial: a
        CLI-relative path wrote a project file inside it)."""
        if not isinstance(path, str) or not path.strip():
            raise StudyError(f"{what}: a path is required", "validation")
        p = Path(path).expanduser()
        if not p.is_absolute():
            raise StudyError(f"{what}: path must be absolute, got {path!r} (a relative path would resolve "
                             f"against the engine's working directory, not yours)", "validation")
        return p.resolve()

    def open(self, path: str):
        p = self._absolute(path, "project.open")
        doc = json.loads(p.read_text())
        studies, files = {}, {}
        self.open_problems = []
        for s in doc.get("studies", []):
            if isinstance(s, str):
                sp_ = (p.parent / s)
                try:
                    sd = json.loads(sp_.read_text())
                except FileNotFoundError:
                    # trial2: "no such file" named the PROJECT file; saved work opens, without that study
                    self.open_problems.append({"where": f"studies.{Path(s).stem}",
                                               "message": f"study sidecar {sp_} is missing; the project opens "
                                                          "without that study"})
                    continue
                except (json.JSONDecodeError, OSError) as err:
                    self.open_problems.append({"where": f"studies.{Path(s).stem}",
                                               "message": f"study sidecar {sp_} could not be read ({err}); the "
                                                          "project opens without that study"})
                    continue
                studies[sd["id"]] = sd
                files[sd["id"]] = s
            elif isinstance(s, dict):
                studies[s["id"]] = s
        with self.lock:
            self.doc = doc
            self.path = p
            self.studies, self.study_files = studies, files
            self.results, self.blobs = {}, {}
            self.sections = {}
            self._invalidate()
            self.stale = set()
            for sid, rel in files.items():
                self._load_result(sid, p.parent / rel)
            self.history, self.cursor, self.saved_revision = [], 0, self.revision

    def save(self, path: str | None = None) -> str:
        with self.lock:
            p = self._absolute(path, "project.save") if path else self.path
            if p is None:
                raise StudyError("project has no path; pass one", "validation")
            doc = copy.deepcopy(self.doc)
            refs = []
            # studies live in a directory of THIS project (<stem>.studies/): a shared studies/ next to
            # several projects in one folder made their studies collide and go stale across projects.
            # A save-as to another path re-homes every study, so it cannot overwrite another project's.
            stem = p.name[:-len(".anvil.json")] if p.name.endswith(".anvil.json") else p.stem
            if self.path is None or p != self.path:
                self.study_files = {}
            for sid, sd in self.studies.items():
                rel = self.study_files.get(sid) or f"{stem}.studies/{sid}.json"
                f = p.parent / rel
                atomic_write(f, (json.dumps(sd, indent=2) + "\n").encode())
                self.study_files[sid] = rel
                refs.append(rel)
                self._save_result(sid, f)
            doc["studies"] = refs
            atomic_write(p, (json.dumps(doc, indent=2) + "\n").encode())  # a failed save keeps the old file
            self._drop_orphans(p.parent / f"{stem}.studies")
            self.path = p
            self.saved_revision = self.revision
            return str(p)

    # exo-trial M28: results were lost on an engine restart (only study documents were saved). Each study's
    # result now sits beside its document: <id>.result.json and <id>.fields/ (field blobs, probe sections).
    def _fingerprints(self, sid: str) -> dict:
        import hashlib

        def fp(obj):
            return hashlib.sha256(json.dumps(obj, sort_keys=True, default=_jsonable).encode()).hexdigest()[:16]
        return {"study": fp(self.studies.get(sid)), "project": fp({k: v for k, v in self.doc.items()
                                                                   if k != "studies"})}

    def _save_result(self, sid: str, study_file: Path):
        import numpy as np

        base = study_file.parent / study_file.name[:-len(".json")] if study_file.name.endswith(".json") \
            else study_file.parent / study_file.name
        rf, fd = base.parent / f"{base.name}.result.json", base.parent / f"{base.name}.fields"
        res = self.results.get(sid)
        if res is None:
            rf.unlink(missing_ok=True)
            _drop_fields_dir(fd)
            return
        payload = json.dumps({"result": res, "stale": sid in self.stale, "fingerprints": self._fingerprints(sid)},
                             default=_jsonable).encode()
        if rf.exists() and rf.stat().st_size == len(payload) and rf.read_bytes() == payload:
            return  # unchanged: no rewrite (a project's sidecars were rewritten whole on every save)
        atomic_write(rf, payload)
        _drop_fields_dir(fd)
        if self.blobs.get(sid) or self.sections.get(sid):
            fd.mkdir(exist_ok=True)
            for q, b in (self.blobs.get(sid) or {}).items():
                (fd / f"{q}.bin").write_bytes(b)
            for q, (pp, tt, vv) in (self.sections.get(sid) or {}).items():
                np.savez_compressed(fd / f"section__{q}.npz", p=pp, t=tt, v=vv)

    def _load_result(self, sid: str, study_file: Path):
        import numpy as np

        base = study_file.parent / study_file.name[:-len(".json")]
        rf, fd = base.parent / f"{base.name}.result.json", base.parent / f"{base.name}.fields"
        if not rf.exists():
            return
        try:
            st = json.loads(rf.read_text())
        except (OSError, json.JSONDecodeError) as err:
            log.warning("result of %s not loaded: %s", sid, err)
            return
        self.results[sid] = st.get("result") or {}
        if st.get("stale") or st.get("fingerprints") != self._fingerprints(sid):
            self.stale.add(sid)  # edited since it was solved (here, or in the file by hand)
        if fd.is_dir():
            for b in fd.iterdir():
                if b.suffix == ".bin":
                    self.blobs.setdefault(sid, {})[b.stem] = b.read_bytes()
                elif b.suffix == ".npz" and b.stem.startswith("section__"):
                    z = np.load(b)
                    self.sections.setdefault(sid, {})[b.stem[len("section__"):]] = (z["p"], z["t"], z["v"])

    def _drop_orphans(self, sdir: Path):
        """Remove what the engine wrote for a study the saved project no longer has: <id>.json,
        <id>.result.json, <id>.fields/. Only those names, only for a study-id-shaped <id>, only in this
        project's own studies folder; anything else there is left alone. An undo brings the study back in
        memory and the next save writes it again."""
        if not sdir.is_dir():
            return
        keep = {Path(r).name for r in self.study_files.values()}
        live = {n[:-len(".json")] for n in keep if n.endswith(".json")}
        for f in sdir.iterdir():
            m = re.fullmatch(r"([\w.\-]+?)(\.result\.json|\.json|\.fields)", f.name)
            if not m or m.group(1) in live:
                continue
            if m.group(2) == ".fields":
                _drop_fields_dir(f)
            elif f.is_file():
                f.unlink()

    def get(self) -> dict:
        with self.lock:
            d = copy.deepcopy(self.doc)
            d["studies"] = list(self.studies)
            try:
                built = self.built_all()
                for pd in d.get("parts", []):
                    cb = built.get(pd["id"]).consumed_by if pd["id"] in built else None
                    if cb:
                        pd["consumed_by"] = cb
            except Exception:
                pass
            return {"document": d, "path": str(self.path) if self.path else None,
                    "stale_studies": sorted(self.stale), "revision": self.revision,
                    "saved_revision": self.saved_revision}

    def _invalidate(self, mark_stale: bool = True):
        self._built = None
        self._bump()
        if mark_stale:
            self.stale |= set(self.results)

    # ---------------------------------------------------------------- params
    def param_quantities(self) -> dict:
        out = {}
        pending = dict(self.doc.get("parameters", {}))
        # parameters may reference each other; resolve in passes
        for _ in range(len(pending) + 1):
            progress = False
            for n, v in list(pending.items()):
                try:
                    out[n] = quantity(v, out)
                    del pending[n]
                    progress = True
                except UnitError:
                    continue
            if not pending or not progress:
                break
        if pending:
            n = next(iter(pending))
            raise G.GeometryError(f"parameter {n!r} = {pending[n]!r} cannot be evaluated")
        return out

    def _touch_owned(self, kind: str, name: str, deleted: bool = False):
        """Section 40: an ordinary edit of an item a link owns marks it overridden."""
        if self.doc.get("links"):
            from . import links

            links.touch(self.doc, kind, name, deleted)

    def param_set_label(self, name: str, label: str, group: str | None = None) -> dict:
        """Section 43: a display label (and optional group) for a parameter, kept beside the value in
        "parameter_labels" so parameter values stay plain quantities. Display only: no rebuild."""
        if name not in self.doc.get("parameters", {}):
            raise StudyError(f"no parameter {name!r}")
        if not isinstance(label, str) or not label.strip():
            raise StudyError("label must be a non-empty string")
        with self.lock:
            meta = {"label": label.strip()}
            if group:
                meta["group"] = str(group)
            self.doc.setdefault("parameter_labels", {})[name] = meta
            self._bump()
        return {"name": name, **meta}

    def param_references(self, name: str) -> list[str]:
        """Where a parameter is used: other parameters, feature fields, regions, links, studies (any string
        naming it as a whole word), as readable paths."""
        pat = re.compile(rf"(?<![A-Za-z0-9_.]){re.escape(name)}(?![A-Za-z0-9_])")
        hits: list[str] = []

        def walk(x, where):
            if isinstance(x, str):
                if pat.search(x) or x == f"param:{name}":
                    hits.append(where)
            elif isinstance(x, dict):
                for k, v in x.items():
                    walk(v, f"{where}.{k}")
            elif isinstance(x, list):
                for i, v in enumerate(x):
                    walk(v, f"{where}[{v.get('id') if isinstance(v, dict) and v.get('id') else i}]")
        for n, v in (self.doc.get("parameters") or {}).items():
            if n != name:
                walk(v, f"parameters.{n}")
        for part in self.doc.get("parts", []) or []:
            for f in part.get("features", []) or []:
                walk({k: v for k, v in f.items() if k not in ("id", "op")}, f"{part.get('id')}.{f.get('id')}")
        for k in ("regions", "links", "requirements", "assembly"):
            if self.doc.get(k):
                walk(self.doc[k], k)
        for sid, st in self.studies.items():
            walk(st, f"study {sid}")
        return hits

    def param_delete(self, name: str) -> dict:
        """M21: delete an unused parameter; refused, naming every use, while anything references it."""
        with self.lock:
            if name not in (self.doc.get("parameters") or {}):
                raise StudyError(f"no parameter {name!r}", "validation")
            uses = self.param_references(name)
            if uses:
                more = f" (and {len(uses) - 8} more)" if len(uses) > 8 else ""
                raise StudyError(f"parameter {name!r} is used by {', '.join(uses[:8])}{more}; change those "
                                 "first", "validation")
            del self.doc["parameters"][name]
            (self.doc.get("parameter_labels") or {}).pop(name, None)
            self._bump()
            return {"deleted": name}

    def set_workshop(self, workshop: str | None) -> dict:
        """Link the project to a workshop profile (its workshop:<machine>:<rule> requirements then apply),
        or unlink it with None. One history entry (anvil-ba, exo-trial M22)."""
        if workshop not in (None, "default"):
            # one workshop profile per installation (workshop.get/put); a name would pretend there are several
            raise StudyError(f"workshop is \"default\" (the installation's one workshop profile) or null, "
                             f"not {workshop!r}", "validation")
        with self.lock:
            if workshop is None:
                self.doc.pop("workshop", None)
            else:
                self.doc["workshop"] = workshop
            self._bump()
            return {"workshop": self.doc.get("workshop")}

    def param_set(self, name: str, value) -> dict:
        self._touch_owned("param", name)
        with self.lock:
            old = copy.deepcopy(self.doc)
            self.doc.setdefault("parameters", {})[name] = value
            try:
                self.param_quantities()
            except G.GeometryError:
                self.doc = old
                raise
            before = {pid: dict(getattr(bb, "hole_positions", {}) or {}) for pid, bb in (self._built or {}).items()}
            self._invalidate()
            out = {"parts": [p["id"] for p in self.doc["parts"]]}
            warns = self._hole_drift(before)
            if warns:
                out["warnings"] = warns
            return out

    def _hole_drift(self, before: dict) -> list[str]:
        """Section 44: a "c"-positioned hole that moved relative to its face's edges in this rebuild."""
        if not any(before.values()):
            return []
        out = []
        try:
            after = self.built_all()
        except NameError:
            raise  # a bug, never a fallback (silent-except audit, F14)
        except Exception:
            return []
        for pid, holes in before.items():
            nb = after.get(pid)
            if nb is None:
                continue
            for fid, old in holes.items():
                new = (nb.hole_positions or {}).get(fid)
                if new is None or old["on"] != new["on"]:
                    continue
                a, b = old["edge_distances"], new["edge_distances"]
                if len(a) != len(b) or any(abs(x - y) > 1e-7 for x, y in zip(a, b)):
                    out.append(f"hole {fid} on {pid} is placed from the face centre and moved with it; "
                               "use 'at' to fix it to the edges")
        return out

    # ---------------------------------------------------------------- geometry
    def built_all(self) -> dict[str, G.Built]:
        with self.lock:
            if self._built is None:
                G.BASE_DIR = str(self.path.parent) if self.path else None
                self._built = G.build_all(self.doc, self.param_quantities())
            return self._built

    def built(self, part: str) -> G.Built:
        b = self.built_all().get(part)
        if b is None:
            raise G.GeometryError(f"no part {part!r}")
        return b

    def part_doc(self, part: str) -> dict:
        for p in self.doc["parts"]:
            if p["id"] == part:
                return p
        raise G.GeometryError(f"no part {part!r}")

    def part_material(self, part: str) -> str | None:
        return self.part_doc(part).get("material")

    def is_part(self, name: str) -> bool:
        return any(p["id"] == name for p in self.doc["parts"])

    def has_region(self, name: str) -> bool:
        return name in self.doc.get("regions", {})

    def region_part(self, name: str) -> str:
        if self.is_part(name):
            return name
        r = self.doc.get("regions", {}).get(name)
        if r is None:
            raise StudyError(f"unknown region {name!r}")
        return r["part"]

    def region_faces(self, name: str, part: str | None = None) -> list[int]:
        """Face indices of a named region; a raw selector on `part` is also accepted."""
        r = self.doc.get("regions", {}).get(name)
        if r is not None:
            if part is not None and r["part"] != part:
                raise StudyError(f"region {name!r} is on part {r['part']!r}, not {part!r}")
            return G.select_faces(self.built(r["part"]), r["select"])
        if self.is_part(name):
            return list(range(len(self.built(name).faces)))
        if part is not None:
            idx = G.select_faces(self.built(part), name)
            if idx:
                return idx
        raise StudyError(f"unknown region {name!r}")

    def regions_of(self, part: str) -> dict[str, list[int]]:
        out = {}
        for n, r in self.doc.get("regions", {}).items():
            if r["part"] == part:
                try:
                    out[n] = G.select_faces(self.built(part), r["select"])
                except NameError:
                    raise  # a bug, never a fallback (silent-except audit, F14)
                except Exception:
                    out[n] = []
        return out

    def feature_add(self, part: str, feature: dict, after: str | None = None) -> dict:
        self._touch_owned("part", part)
        from . import feature_schema

        feature_schema.validate(feature)  # the same schema engine.feature_ops publishes
        if feature.get("op") == "extrude" and feature.get("mode") == "new_part":
            return self._extrude_new_part(part, feature)
        with self.lock:
            pd = self.part_doc(part)
            feats = pd.setdefault("features", [])
            f = copy.deepcopy(feature)
            ids = {x.get("id") for x in feats}
            if not f.get("id"):
                prefix = FEATURE_PREFIX.get(f.get("op"), str(f.get("op") or "f"))
                k = 1
                while f"{prefix}{k}" in ids:
                    k += 1
                f["id"] = f"{prefix}{k}"
            elif f["id"] in ids:
                raise G.GeometryError(f"feature id {f['id']!r} already exists")
            pos = len(feats)
            if after is not None:
                pos = next((i + 1 for i, x in enumerate(feats) if x.get("id") == after), None)
                if pos is None:
                    raise G.GeometryError(f"no feature {after!r}")
            new = copy.deepcopy(self.doc)
            next(p for p in new["parts"] if p["id"] == part)["features"].insert(pos, f)
            self._try(new, part, f["id"])
            out = {"id": f["id"]}
            big = self._implausible_size(part)
            if big:
                out["warnings"] = [big]
            return out

    def feature_preview(self, part: str, feature: dict, after: str | None = None, replace: str | None = None):
        """Section 20: the part as if `feature` were inserted (or replaced
        `replace`), with nothing committed. Raises like feature.add would."""
        if replace is None and feature.get("op") == "extrude" and feature.get("mode") == "new_part":
            return self._extrude_new_part(part, feature, commit=False)
        with self.lock:
            pd = copy.deepcopy(self.part_doc(part))
            params = self.param_quantities()
            others = {k: v for k, v in self.built_all().items() if k != part}
        feats = pd.setdefault("features", [])
        f = copy.deepcopy(feature)
        if replace is not None:
            k = next((i for i, x in enumerate(feats) if x.get("id") == replace), None)
            if k is None:
                raise G.GeometryError(f"no feature {replace!r} in {part!r}")
            merged = dict(feats[k])
            merged.update({kk: vv for kk, vv in f.items() if vv is not None})
            merged["id"] = replace
            feats[k] = merged
            fid = replace
        else:
            ids = {x.get("id") for x in feats}
            if not f.get("id"):
                prefix = FEATURE_PREFIX.get(f.get("op"), str(f.get("op") or "f"))
                k = 1
                while f"{prefix}{k}" in ids:
                    k += 1
                f["id"] = f"{prefix}{k}"
            elif f["id"] in ids:
                raise G.GeometryError(f"feature id {f['id']!r} already exists")
            pos = len(feats)
            if after is not None:
                pos = next((i + 1 for i, x in enumerate(feats) if x.get("id") == after), None)
                if pos is None:
                    raise G.GeometryError(f"no feature {after!r}")
            feats.insert(pos, f)
            fid = f["id"]
        return G.build_part(pd, params, others, strict=fid)

    def _extrude_new_part(self, part: str, feature: dict, commit: bool = True):
        """mode new_part (23.4): a new part holding a copy of the sketch, its
        plane frozen to an explicit frame so the new part stands alone.
        commit=False returns the would-be part's Built (feature.preview)."""
        with self.lock:
            sk = feature.get("sketch")
            if not sk:
                raise G.GeometryError("mode new_part needs a sketch extrude (a face push/pull cannot start a part)")
            pd = self.part_doc(part)
            skf = next((f for f in pd.get("features", []) if f.get("id") == sk), None)
            if skf is None:
                raise G.GeometryError(f"no sketch {sk!r} in {part!r}")
            skf = copy.deepcopy(skf)
            plane = skf.get("plane", "XY")
            if plane not in ("XY", "YZ", "XZ") and not isinstance(plane, dict):
                b = G.build_part(pd, self.param_quantities(), {k: v for k, v in self.built_all().items() if k != part},
                                 upto=sk)
                faces, refs = b.faces, b.refs
                hit = [f for f, r in zip(faces, refs) if G.ref_matches(r, plane)]
                fr = G.face_frame(hit[0]) if hit else None
                if fr is None:
                    raise G.GeometryError(f"cannot freeze sketch plane {plane!r}")
                skf["plane"] = fr
            ext = {kk: v for kk, v in feature.items() if kk not in ("mode", "new_part_id")}
            ext["id"] = ext.get("id") or "e1"
            # name from the source sketch, unique: tube-s2, tube-s2-2, ...
            stem = feature.get("new_part_id") or f"{part}-{sk}"
            pid, k = stem, 2
            while self.is_part(pid):
                pid = f"{stem}-{k}"
                k += 1
            new_part = {"id": pid, "material": pd.get("material"), "features": [skf, ext]}
            if not commit:
                others = {k_: v for k_, v in self.built_all().items()}
                return G.build_part(new_part, self.param_quantities(), others, strict=ext["id"])
            new_doc = copy.deepcopy(self.doc)
            new_doc["parts"].append(new_part)
            self._try(new_doc, pid, ext["id"])
            return {"id": ext["id"], "part": pid}

    def feature_update(self, part: str, fid: str, patch: dict) -> dict:
        self._touch_owned("part", part)
        with self.lock:
            new = copy.deepcopy(self.doc)
            pd = next((p for p in new["parts"] if p["id"] == part), None)
            if pd is None:
                raise G.GeometryError(f"no part {part!r}")
            f = next((x for x in pd.get("features", []) if x.get("id") == fid), None)
            if f is None:
                raise G.GeometryError(f"no feature {fid!r} in {part!r}")
            from . import feature_schema

            legacy = set(feature_schema.unknown_fields(f)) - set(patch)  # saved stray keys: kept, not refused
            for k, v in patch.items():
                if v is None:
                    f.pop(k, None)
                else:
                    f[k] = v
            feature_schema.validate(f, tolerate=legacy)  # the feature as it will be, after the patch
            self._try(new, part, fid)
            return {"id": fid}

    def feature_delete(self, part: str, fid: str) -> dict:
        self._touch_owned("part", part)
        with self.lock:
            pd = self.part_doc(part)
            before = len(pd.get("features", []))
            pd["features"] = [x for x in pd.get("features", []) if x.get("id") != fid]
            if len(pd["features"]) == before:
                raise G.GeometryError(f"no feature {fid!r} in {part!r}")
            self._invalidate()
            return {"id": fid}

    def _implausible_size(self, part: str) -> str | None:
        """A part over 10 m along any axis is far more often a unit slip than a design (trial2: plain numbers
        meant as mm made a part 100 m tall, 151 kg). Lengths without units are metres."""
        try:
            b = self.built(part)
            if b.shape is None:
                return None
            bb = b.shape.bounding_box()
            ext = max(bb.max.X - bb.min.X, bb.max.Y - bb.min.Y, bb.max.Z - bb.min.Z)
        except NameError:
            raise
        except Exception:  # noqa: BLE001 - a size check never blocks an edit
            return None
        if ext > 10.0:
            return (f"part {part!r} is {ext:.3g} m across; lengths without units are metres. Did you mean mm? "
                    "(write \"50 mm\")")
        return None

    def _try(self, new_doc: dict, part: str, fid: str):
        """CR-3: a new/updated feature that fails itself is an error and not applied."""
        old_doc, old_built = self.doc, self._built
        self.doc = new_doc
        try:
            G.BASE_DIR = str(self.path.parent) if self.path else None
            self._built = G.build_all(new_doc, self.param_quantities(), strict=(part, fid))
        except Exception:
            self.doc, self._built = old_doc, old_built
            raise
        self._bump()
        self.stale |= set(self.results)

    def _known_material(self, material: str | None):
        """exo-trial M2/M5: a part's material "petg" resolved to nothing with no error, and Ask then used an
        unverified density; research had created "petg-fdm". An id that is not in the materials database is an
        error, with the closest ids as suggestions."""
        if material is None:
            return
        if not isinstance(material, str) or not material.strip():
            raise StudyError("material is a material id from the materials database, or null", "validation")
        if self.db.get(material) is not None:
            return
        import difflib

        ids = sorted({r["id"] for r in self.db.search("")} if hasattr(self.db, "search") else [])
        near = difflib.get_close_matches(material, ids, n=3, cutoff=0.5) or \
            [i for i in ids if material.lower() in i.lower() or i.lower().startswith(material.lower())][:3]
        hint = f"; did you mean {', '.join(repr(n) for n in near)}?" if near else \
            "; materials.search lists the ids (anvil research adds a cited record)"
        raise StudyError(f"no material {material!r} in the materials database{hint}", "validation")

    def material_warnings(self) -> list[dict]:
        """Parts whose material id is not in the database: reported on open (a saved file always opens)."""
        out = []
        for part in self.doc.get("parts", []) or []:
            m = part.get("material")
            if m and self.db.get(m) is None:
                try:
                    self._known_material(m)
                except StudyError as err:
                    out.append({"where": f"parts.{part.get('id')}.material", "message": str(err)})
        return out

    def part_add(self, pid: str, material: str | None = None) -> dict:
        self._known_material(material)
        with self.lock:
            if self.is_part(pid):
                raise G.GeometryError(f"part {pid!r} exists")
            self.doc["parts"].append({"id": pid, "material": material, "features": []})
            self._invalidate()
            return {"id": pid}

    def part_delete(self, pid: str) -> dict:
        self._touch_owned("part", pid, deleted=True)
        with self.lock:
            self.part_doc(pid)
            self.doc["parts"] = [p for p in self.doc["parts"] if p["id"] != pid]
            self.doc["regions"] = {n: r for n, r in self.doc.get("regions", {}).items() if r["part"] != pid}
            self._invalidate()
            return {"id": pid}

    def part_set_color(self, pid: str, color) -> dict:
        self._touch_owned("part", pid)
        with self.lock:
            pd = self.part_doc(pid)
            if color is None:
                pd.pop("color", None)
            else:
                if not (isinstance(color, str) and re.fullmatch(r"#[0-9a-fA-F]{6}", color)):
                    raise G.GeometryError(f"color must be '#rrggbb' or null, not {color!r}")
                pd["color"] = color.lower()
            self._bump()
            return {"id": pid, "color": pd.get("color")}

    # ---------------------------------------------------------------- requirements / locks (23.2)
    def requirements_put(self, req: dict) -> dict:
        if not isinstance(req, dict) or not req.get("id"):
            raise StudyError("a requirement needs an id")
        if req.get("kind", "geometry") not in ("geometry", "performance"):
            raise StudyError("requirement kind must be geometry or performance")
        with self.lock:
            rs = [r for r in self.doc.setdefault("requirements", []) if r.get("id") != req["id"]]
            rs.append({"kind": "geometry", "hard": True, **req})
            self.doc["requirements"] = rs
            self._bump()
        return {"id": req["id"]}

    def requirements_delete(self, rid: str) -> dict:
        with self.lock:
            before = len(self.doc.get("requirements", []))
            self.doc["requirements"] = [r for r in self.doc.get("requirements", []) if r.get("id") != rid]
            if len(self.doc["requirements"]) == before:
                raise StudyError(f"no requirement {rid!r}")
            self._bump()
        return {"id": rid}

    def requirements_eval(self, overrides: dict | None = None) -> dict:
        from .requirements import GeometryCtx, evaluate

        target = self
        extra = {}
        if overrides:
            ov, locked = self.check_overrides(overrides)
            target = self.shadow(ov)
            extra = {"what_if": True, "overrides": ov, "overridden_locks": locked}
        out = []
        ctx = None
        for r in self.doc.get("requirements", []):
            if r.get("kind", "geometry") == "geometry" or not r.get("expr"):
                ctx = ctx or GeometryCtx(target)
                out.append(evaluate(r, ctx))
                continue
            if overrides:
                out.append({"id": r["id"], "status": "not_run",
                            "detail": "a performance requirement under overrides needs a what-if solve "
                                      "(study.solve with the same overrides)"})
                continue
            # performance: the latest result carrying req:<id>
            hit = None
            for sid, res in self.results.items():
                if WHATIF in sid:
                    continue  # a hypothetical solve never satisfies a real requirement
                for c in res.get("checks", []):
                    if c.get("name") == f"req:{r['id']}":
                        hit = {"id": r["id"], "status": c["status"], "detail": f"{c.get('detail', '')} (study {sid})"}
                        for k_ in ("value", "value_si"):
                            if k_ in c:
                                hit[k_] = c[k_]
            out.append(hit or {"id": r["id"], "status": "not_run", "detail": "no solved study uses it yet"})
        # generated workshop requirements (section 37): soft unless the project promotes the id
        if target.doc.get("workshop"):
            from . import workshop

            # a project entry with a workshop:<machine>:<rule> id only carries "hard": drop its own
            # (expression-less) evaluation and use the generated one, which reads that flag
            out = [o for o in out if not str(o["id"]).startswith("workshop:")] + workshop.requirements(target)
        return {"status": out, **extra}

    def purchased_set(self, items: list) -> dict:
        """Bought parts (section 37): [{name, spec, qty, url?, price?}], replaced as a whole."""
        if not isinstance(items, list):
            raise StudyError("purchased is a list of {name, spec, qty, url?, price?}")
        for k, it in enumerate(items):
            if not isinstance(it, dict) or not it.get("name"):
                raise StudyError(f"purchased[{k}] needs a name")
            if not isinstance(it.get("qty", 1), (int, float)) or it.get("qty", 1) <= 0:
                raise StudyError(f"purchased[{k}].qty must be a positive number")
            extra = set(it) - {"name", "spec", "qty", "url", "price", "group", "options"}
            if extra:
                raise StudyError(f"purchased[{k}]: unknown keys {sorted(extra)}")
            self._bom_tags(it, f"purchased[{k}]")
            if it.get("price") is not None:
                from .workshop import PER_PURCHASED, price

                price(it["price"], f"purchased[{k}].price", PER_PURCHASED)
        with self.lock:
            self.doc["purchased"] = items
            self._bump()
        return {"purchased": items}

    # ---------------------------------------------------------------- bom (contract 37, r83)
    _BOM_ID = re.compile(r"[a-z0-9][a-z0-9_-]{0,31}")

    def _bom_money(self, v, where: str) -> dict:
        """r83: a budget in r81's money form. A bare number is in the workshop's currency (refused without
        one); an explicit currency may differ from the workshop's (a USD project in an RSD workshop)."""
        from . import workshop as W

        explicit = isinstance(v, dict) and v.get("currency") or (isinstance(v, str) and re.search(r"[A-Z]{3}", v))
        if explicit:
            return W.money(v, None, where)
        cur = (W.get().get("profile") or {}).get("currency")
        if not cur:
            raise StudyError(f"{where}: {v!r} has no currency and the workshop profile has none; write e.g. "
                             f"\"{v} EUR\"")
        return W.money(v, cur, where)

    def _bom_tags(self, it: dict, where: str, bom: dict | None = None) -> None:
        bom = self.doc.get("bom") or {} if bom is None else bom
        g = it.get("group")
        if g is not None and g not in (bom.get("groups") or {}):
            raise StudyError(f"{where}.group {g!r} is not declared in the project's bom.groups "
                             f"({', '.join(sorted(bom.get('groups') or {})) or 'none'}); project.set_bom declares it")
        if "options" in it:
            o = it["options"]
            if not isinstance(o, list) or not o:
                raise StudyError(f"{where}.options is a non-empty list of option ids; omit it for a line common "
                                 "to every option")
            if len(set(o)) != len(o):
                raise StudyError(f"{where}.options lists an id twice: {o}")
            bad = [x for x in o if x not in (bom.get("options") or {})]
            if bad:
                raise StudyError(f"{where}.options {bad} not declared in the project's bom.options "
                                 f"({', '.join(sorted(bom.get('options') or {})) or 'none'})")

    def _bom_users(self) -> list[tuple[str, dict]]:
        """(label, tags) of every tagged line: bought parts and parts."""
        out = []
        for k, it in enumerate(self.doc.get("purchased") or []):
            out.append((f"purchased[{k}] {it.get('name')!r}", it))
        for pt in self.doc.get("parts") or []:
            if pt.get("bom"):
                out.append((f"part {pt.get('id')!r}", pt["bom"]))
        return out

    def bom_set(self, bom: dict | None) -> dict:
        """The project's BOM block (r83): {budget?, groups?: {id: {budget?, label?}}, options?: {id: {label?}}},
        replaced whole; None clears it. Removing a group or option still used by a line is refused."""
        if bom is not None:
            if not isinstance(bom, dict):
                raise StudyError("bom is {budget?, groups?, options?}")
            bad = sorted(set(bom) - {"budget", "groups", "options"})
            if bad:
                raise StudyError(f"bom: unknown field(s) {', '.join(bad)}; it takes budget, groups, options")
            if bom.get("budget") is not None:
                self._bom_money(bom["budget"], "bom.budget")
            for key, allowed in (("groups", {"budget", "label"}), ("options", {"label"})):
                d = bom.get(key) or {}
                if not isinstance(d, dict):
                    raise StudyError(f"bom.{key} is an object {{id: {{...}}}}")
                for gid, g in d.items():
                    w = f"bom.{key}.{gid}"
                    if not self._BOM_ID.fullmatch(str(gid)):
                        raise StudyError(f"{w}: ids are lowercase letters, digits, '_' and '-', up to 32 characters")
                    if not isinstance(g, dict) or set(g) - allowed:
                        raise StudyError(f"{w} takes {', '.join(sorted(allowed))}, got {g!r}"[:200])
                    if "label" in g and not (isinstance(g["label"], str) and g["label"].strip()):
                        raise StudyError(f"{w}.label is a non-empty string")
                    if g.get("budget") is not None:
                        self._bom_money(g["budget"], f"{w}.budget")
        new = bom or {}
        users = []
        for label, it in self._bom_users():
            if it.get("group") is not None and it["group"] not in (new.get("groups") or {}):
                users.append(f"group {it['group']!r} is used by {label}")
            for o in it.get("options") or []:
                if o not in (new.get("options") or {}):
                    users.append(f"option {o!r} is used by {label}")
        if users:
            raise StudyError("; ".join(users[:6]) + ("; ..." if len(users) > 6 else "") + "; retag them first")
        with self.lock:
            if bom is None:
                self.doc.pop("bom", None)
            else:
                self.doc["bom"] = bom
            self._bump()
        return {"bom": self.doc.get("bom")}

    def part_set_bom(self, part: str, group: str | None = None, options: list | None = None) -> dict:
        """A part's BOM tags (r83): group and options; None clears each."""
        pd = self.part_doc(part)
        tags = {k: v for k, v in (("group", group), ("options", options)) if v is not None}
        self._bom_tags(tags, f"part {part!r}")
        with self.lock:
            if tags:
                pd["bom"] = tags
            else:
                pd.pop("bom", None)
            self._bump()
        return {"part": part, "bom": pd.get("bom")}

    def locked(self, target: str) -> bool:
        return any(l_.get("target") == target for l_ in self.doc.get("locks", []))

    def locks_set(self, target: str, locked: bool) -> dict:
        if not re.fullmatch(r"(part:[\w.\-]+|feature:[\w.\-]+#[\w.\-]+|param:\w+)", target or ""):
            raise StudyError("lock target is part:<id>, feature:<part>#<id> or param:<name>")
        with self.lock:
            ls = [l_ for l_ in self.doc.setdefault("locks", []) if l_.get("target") != target]
            if locked:
                ls.append({"target": target, "by": "user"})
            self.doc["locks"] = ls
            self._bump()
        return {"locks": self.doc["locks"]}

    def annotations_set(self, items: list, snapshot: str | None = None) -> dict:
        kinds = {"circle", "arrow", "stroke", "pin"}
        for k, it in enumerate(items or []):
            if not isinstance(it, dict) or it.get("kind") not in kinds:
                raise StudyError(f"annotation {k}: kind must be one of {sorted(kinds)}")
            pts = it.get("points", [])
            if not isinstance(pts, list) or not all(isinstance(q, list) and len(q) == 3 for q in pts):
                raise StudyError(f"annotation {k}: points must be [[x, y, z], ...] in metres")
        snap = self.annotations.get("snapshot")
        if snapshot is not None:
            import base64

            raw = base64.b64decode(snapshot)
            if len(raw) > 2 * 2 ** 20:
                raise StudyError(f"snapshot is {len(raw) / 2**20:.2f} MB; the cap is 2 MB")
            if raw[:8] != b"\x89PNG\r\n\x1a\n" or raw[12:16] != b"IHDR":
                raise StudyError("snapshot must be a PNG")
            w, h = int.from_bytes(raw[16:20], "big"), int.from_bytes(raw[20:24], "big")
            snap = {"mime": "image/png", "data_b64": snapshot, "width": w, "height": h}
        with self.lock:
            self.annotations = {"items": list(items or []), "snapshot": snap}
        return {"count": len(self.annotations["items"]), "snapshot": snap is not None}

    def annotations_clear(self) -> dict:
        with self.lock:
            self.annotations = {"items": [], "snapshot": None}
        return {"ok": True}

    def part_set_material(self, pid: str, material: str) -> dict:
        self._known_material(material)
        self._touch_owned("part", pid)
        with self.lock:
            self.part_doc(pid)["material"] = material
            self.stale |= set(self.results)
            self._bump()
            return {"id": pid}

    def region_set(self, name: str, part: str, select: str | None) -> dict:
        with self.lock:
            if select is None:
                self.doc.get("regions", {}).pop(name, None)
                faces = []
            else:
                self.part_doc(part)
                # trial2: a region whose selector matched nothing was created silently, and studies on it
                # then failed far from the cause. Checked before it is stored; the document is unchanged.
                built = self.built(part)
                nf = len(built.faces)
                for alt in [a_.strip() for a_ in select.split("|")]:
                    try:
                        got = G.select_faces(built, alt)
                    except (G.GeometryError, ValueError) as err:
                        raise G.GeometryError(f"region {name!r}: selector {alt!r} on part {part!r}: {err}") from None
                    bad = [i for i in got if not 0 <= i < nf]
                    if bad:
                        raise G.GeometryError(f"region {name!r}: part {part!r} has faces 0-{nf - 1}, not {bad[0]}")
                    if not got:
                        raise G.GeometryError(f"region {name!r}: selector {alt!r} matches no faces of part {part!r}; "
                                              "region.list and geometry.faces show what there is")
                faces = G.select_faces(built, select)
                self.doc.setdefault("regions", {})[name] = {"part": part, "select": select}
            self.stale |= set(self.results)
            self._bump()
            return {"name": name, "faces": faces}

    def region_list(self) -> list[dict]:
        out = []
        for n, r in self.doc.get("regions", {}).items():
            try:
                faces = G.select_faces(self.built(r["part"]), r["select"])
                err = None
            except Exception as e:
                faces, err = [], str(e)
            d = {"name": n, "part": r["part"], "select": r["select"], "faces": faces}
            if err:
                d["error"] = err
            out.append(d)
        return out

    # ---------------------------------------------------------------- studies
    def study_put(self, sd: dict) -> dict:
        if not isinstance(sd, dict) or not sd.get("id"):
            raise StudyError("study needs an id")
        with self.lock:
            self.studies[sd["id"]] = copy.deepcopy(sd)
            self._bump()  # history entries need distinct revisions
            if sd["id"] in self.results:
                self.stale.add(sd["id"])
            return {"id": sd["id"]}

    def study_delete(self, sid: str) -> dict:
        with self.lock:
            if sid not in self.studies:
                raise StudyError(f"no study {sid!r}")
            del self.studies[sid]
            self._bump()
            for d in (self.results, self.blobs, self.study_files, self.sections):
                d.pop(sid, None)
            self.stale.discard(sid)
            return {"id": sid, "deleted": True}

    # ---------------------------------------------------------------- autosave
    def session_dir(self) -> Path:
        """The autosave directory: $ANVIL_SESSION_DIR, else $ANVIL_DATA/session. Several engines on one
        machine set their own (anvil engine start --port N uses $ANVIL_DATA/sessions/<port>) and keep sharing
        $ANVIL_DATA's materials database and mechanisms."""
        import os

        from .materials import data_dir

        env = os.environ.get("ANVIL_SESSION_DIR")
        d = Path(env).expanduser() if env else data_dir() / "session"
        if env and not d.is_absolute():
            raise StudyError(f"ANVIL_SESSION_DIR must be an absolute path, got {env!r}", "validation")
        d.mkdir(parents=True, exist_ok=True)
        return d

    def autosave(self, blobs: bool = False):
        """Write the open project, studies and results to $ANVIL_DATA/session so
        an engine restart never drops the user's model (contract section 12).
        The user's own file is only written by project.save."""
        with self.lock:
            d = self.session_dir()
            # results are not inlined (trial2: 266 MB of 12k-point series in one session.json, rewritten whole
            # with a .tmp copy on every change): one gzip file per study, written when its result changes
            import gzip

            rd = d / "results"
            written = self.__dict__.setdefault("_autosaved_results", {})
            keep = {k for k in self.results if WHATIF not in k}
            for sid in keep:
                res = self.results[sid]
                f = rd / f"{sid}.json.gz"
                if written.get(sid) is res and f.exists():
                    continue
                try:
                    atomic_write(f, gzip.compress(json.dumps(res, default=_jsonable).encode(), compresslevel=3))
                    written[sid] = res
                except DiskSpaceError as err:
                    log.warning("autosave skipped the result of %s: %s", sid, err)
            if rd.is_dir():
                for f in rd.glob("*.json.gz"):
                    if f.name[:-len(".json.gz")] not in keep:
                        f.unlink(missing_ok=True)
                        written.pop(f.name[:-len(".json.gz")], None)
            state = {"path": str(self.path) if self.path else None, "doc": self.doc, "studies": self.studies,
                     "study_files": self.study_files, "results_files": sorted(keep),
                     "stale": sorted(self.stale),
                     "revision": self.revision, "max_revision": self.max_revision,
                     "saved_revision": self.saved_revision, "annotations": self.annotations}
            try:
                atomic_write(d / "session.json", json.dumps(state, default=_jsonable).encode())
            except DiskSpaceError as err:
                log.warning("autosave skipped: %s", err)
                return
            if blobs:
                import numpy as np

                sd = d / "sections"
                sd.mkdir(exist_ok=True)
                for f in sd.iterdir():
                    f.unlink()
                for sid, qs in self.sections.items():
                    if WHATIF in sid:
                        continue
                    for q, (pp, tt, vv) in qs.items():
                        np.savez_compressed(sd / f"{sid}__{q}.npz", p=pp, t=tt, v=vv)
                bd = d / "blobs"
                bd.mkdir(exist_ok=True)
                for f in bd.iterdir():
                    f.unlink()
                for sid, fields in self.blobs.items():
                    if WHATIF in sid:
                        continue
                    for q, b in fields.items():
                        (bd / f"{sid}__{q}.bin").write_bytes(b)

    def restore(self) -> bool:
        d = self.session_dir()
        f = d / "session.json"
        if not f.exists():
            return False
        st = json.loads(f.read_text())
        with self.lock:
            self.doc = st["doc"]
            self.path = Path(st["path"]) if st.get("path") else None
            self.studies = st.get("studies", {})
            self.study_files = st.get("study_files", {})
            self.results = st.get("results", {})  # sessions written before the per-study files
            if "results_files" in st:
                import gzip

                for sid in st["results_files"]:
                    f = d / "results" / f"{sid}.json.gz"
                    try:
                        self.results[sid] = json.loads(gzip.decompress(f.read_bytes()))
                    except (OSError, ValueError) as err:
                        log.warning("restore: the result of %s was not read (%s); re-solve it", sid, err)
                self.__dict__["_autosaved_results"] = {sid: r for sid, r in self.results.items()}
            self.stale = set(st.get("stale", []))
            self.blobs = {}
            bd = d / "blobs"
            if bd.exists():
                for b in bd.iterdir():
                    sid, q = b.stem.split("__", 1)
                    self.blobs.setdefault(sid, {})[q] = b.read_bytes()
            self._built = None
            self.max_revision = max(st.get("max_revision", 0), st.get("revision", 0))
            self.revision = st.get("revision", self.max_revision)
            self.saved_revision = st.get("saved_revision")
            self.annotations = st.get("annotations") or {"items": [], "snapshot": None}
            sd = d / "sections"
            if sd.exists():
                import numpy as np

                for f in sd.glob("*.npz"):
                    sid, q = f.stem.split("__", 1)
                    z = np.load(f)
                    self.sections.setdefault(sid, {})[q] = (z["p"], z["t"], z["v"])
        return True


    # ---------------------------------------------------------------- history
    def snapshot(self) -> dict:
        with self.lock:
            return {"doc": copy.deepcopy(self.doc), "studies": copy.deepcopy(self.studies), "rev": self.revision}

    def record(self, label: str, source: str, before: dict):
        """One history entry per mutating call; a mutation after undo drops the redo tail."""
        with self.lock:
            if before["rev"] == self.revision and before["doc"] == self.doc and before["studies"] == self.studies:
                return
            del self.history[self.cursor:]
            self.history.append({"label": label, "source": source, "before": before, "after": self.snapshot()})
            self.cursor = len(self.history)

    def _restore(self, snap: dict):
        self.doc = copy.deepcopy(snap["doc"])
        self.studies = copy.deepcopy(snap["studies"])
        self._built = None
        self.revision = snap["rev"]
        self.stale |= set(self.results)

    def undo(self) -> dict:
        with self.lock:
            if self.cursor == 0:
                raise StudyError("nothing to undo")
            self.cursor -= 1
            e = self.history[self.cursor]
            self._restore(e["before"])
            return {"revision": self.revision, "label": e["label"]}

    def redo(self) -> dict:
        with self.lock:
            if self.cursor >= len(self.history):
                raise StudyError("nothing to redo")
            e = self.history[self.cursor]
            self.cursor += 1
            self._restore(e["after"])
            return {"revision": self.revision, "label": e["label"]}

    def history_list(self) -> dict:
        return {"entries": [{"revision": e["after"]["rev"], "label": e["label"], "source": e["source"]}
                            for e in self.history], "cursor": self.cursor}


def _jsonable(o):
    import numpy as np

    if isinstance(o, np.generic):
        return o.item()
    if isinstance(o, np.ndarray):
        return o.tolist()
    return str(o)
