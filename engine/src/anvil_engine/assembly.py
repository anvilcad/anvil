"""Assembly data in the project document (contract section 51.2): placed instances of parts and per-face
surface conditions. The engine stores and validates them; anvil-motion derives the seats from the
geometry and never stores them (a stored seat could go stale silently). Every op bumps
assembly.revision and is one history entry (the server records it), so Ctrl+Z undoes a placement."""

from __future__ import annotations

import copy
import math
import re

from .expr import StudyError

CONDITIONS = ("dry", "greased", "oiled")
_RECORD = re.compile(r"^surfaces:[A-Za-z0-9_.\-]+#[A-Za-z_][A-Za-z0-9_]*$")


def _asm(doc) -> dict:
    a = doc.setdefault("assembly", {})
    a.setdefault("revision", 0)
    a.setdefault("instances", [])
    a.setdefault("surfaces", [])
    a.setdefault("bonds", [])
    return a


BOND_KINDS = ("bonded", "welded")


def bond_set(project, instance_a: str, faces_a: list, instance_b: str, faces_b: list,
             kind: str | None = None) -> dict:
    """Bond faces of two instances (contract r79, exo-trial M20): a physical fact about two faces, set like
    grease, not a joint type; anvil-motion fixes the pair. kind "bonded" | "welded"; null removes the bond
    between exactly these faces. Stored as {instance_a, faces_a, instance_b, faces_b, kind}, the shape
    anvil-motion reads. Faces must exist; whether they touch is motion's to report (it knows the poses)."""
    from . import geometry as G

    if kind is not None and kind not in BOND_KINDS:
        raise StudyError(f"kind is one of {', '.join(BOND_KINDS)}, or null to remove the bond; not {kind!r}")
    if instance_a == instance_b:
        raise StudyError("a bond joins two different instances")
    for nm, fs in (("faces_a", faces_a), ("faces_b", faces_b)):
        if not isinstance(fs, list) or not fs or not all(isinstance(f, str) for f in fs):
            raise StudyError(f"{nm} is a non-empty list of face refs")
    with project.lock:
        a = _asm(project.doc)
        resolved = []
        for inst, fs in ((instance_a, faces_a), (instance_b, faces_b)):
            it = _inst(a, inst)
            built = project.built(it["part"])
            refs = []
            for f in fs:
                hit = G.select_faces(built, f)
                if not hit:
                    raise StudyError(f"face {f!r} matches no face of part {it['part']!r} (instance {inst})")
                refs += [built.refs[i] for i in hit if built.refs[i] not in refs]
            # stored as the exact refs geometry.faces reports, not the selector typed: anvil-motion matches
            # refs literally, and a pattern or index form would have been "faces do not touch; ignored"
            resolved.append(refs)
        faces_a, faces_b = resolved

        def same(bd):
            return {(bd["instance_a"], tuple(bd["faces_a"])), (bd["instance_b"], tuple(bd["faces_b"]))} == \
                {(instance_a, tuple(faces_a)), (instance_b, tuple(faces_b))}
        keep = [bd for bd in a["bonds"] if not same(bd)]
        if kind is not None:
            keep.append({"instance_a": instance_a, "faces_a": list(faces_a), "instance_b": instance_b,
                         "faces_b": list(faces_b), "kind": kind})
        a["bonds"] = keep
        return {"bonds": len(keep), "revision": _bump(project, a)}


def _pose(pose) -> dict:
    """{pos: [x, y, z] m, quat: [w, x, y, z]} with the quaternion normalised; anything else is an error."""
    if not isinstance(pose, dict):
        raise StudyError("pose is {pos: [x, y, z] in metres, quat: [w, x, y, z]}")
    bad = sorted(set(pose) - {"pos", "quat"})
    if bad:
        # anvil-ba (trial2): {"t": [...]} was accepted and the part stayed at the origin
        raise StudyError(f"pose takes pos ([x, y, z] in metres) and quat ([w, x, y, z]), not {', '.join(bad)}")
    pos = pose.get("pos", [0, 0, 0])
    if isinstance(pos, list) and len(pos) == 3 and any(isinstance(v, str) for v in pos):
        # lengths as unit strings ("40 mm"), like every other length; plain numbers stay metres
        from .units import quantity

        try:
            pos = [float(quantity(v).to("m").magnitude) if isinstance(v, str) else v for v in pos]
        except Exception as err:  # noqa: BLE001 - pint raises several types; the message names the value
            raise StudyError(f"pose.pos must be three lengths: {err}") from None
    quat = pose.get("quat", [1, 0, 0, 0])
    if not (isinstance(pos, list) and len(pos) == 3 and all(isinstance(v, (int, float)) for v in pos)):
        raise StudyError("pose.pos must be three numbers (metres)")
    if not (isinstance(quat, list) and len(quat) == 4 and all(isinstance(v, (int, float)) for v in quat)):
        raise StudyError("pose.quat must be four numbers [w, x, y, z]")
    if not all(math.isfinite(v) for v in pos + quat):
        raise StudyError("pose values must be finite")
    n = math.sqrt(sum(v * v for v in quat))
    if n < 1e-12:
        raise StudyError("pose.quat must not be zero")
    return {"pos": [float(v) for v in pos], "quat": [float(v) / n for v in quat]}


def _inst(a: dict, iid: str) -> dict:
    for it in a["instances"]:
        if it["id"] == iid:
            return it
    raise StudyError(f"no instance {iid!r} in the assembly")


def _bump(project, a: dict) -> int:
    """Revisions are never reused: after an undo, the next op takes one more than the highest revision ever
    issued in this session, so anvil-motion's per-revision cache can never serve a different state under
    an old number. (Undo/redo themselves restore exact earlier states, whose numbers stay valid.)"""
    top = max(int(a.get("revision", 0)), int(getattr(project, "_asm_rev_max", 0)))
    a["revision"] = top + 1
    project._asm_rev_max = a["revision"]
    project._bump()
    return a["revision"]


def get(project) -> dict:
    a = copy.deepcopy(project.doc.get("assembly") or {"revision": 0, "instances": [], "surfaces": []})
    parts = {p["id"] for p in project.doc.get("parts", [])}
    warn = [f"instance {it['id']!r} places part {it['part']!r}, which no longer exists (undo restores it, "
            "or delete the instance)" for it in a.get("instances", []) if it.get("part") not in parts]
    from . import wearer as W

    # section 57: the reply carries the wearer block, and its dangling references join the warnings
    warn += [x["message"] for x in W.problems(project.doc) if not x["where"].startswith("assembly.instances.")]
    wr = copy.deepcopy(project.doc.get("wearer") or {"revision": 0, "profile": None, "suits": [], "active_suit": None})
    return {"assembly": a, "wearer": wr, **({"warnings": warn} if warn else {})}


def instance_add(project, part: str, pose: dict | None = None, grounded: bool | None = None,
                 id: str | None = None, link: str | None = None) -> dict:
    if not project.is_part(part):
        raise StudyError(f"no part {part!r}")
    p_ = _pose(pose or {})
    with project.lock:
        a = _asm(project.doc)
        ids = {it["id"] for it in a["instances"]}
        if id is not None:
            if not isinstance(id, str) or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_\-]*", id) or id in ids:
                raise StudyError(f"instance id {id!r} is taken or not a plain name")
            iid = id
        else:
            iid, k = part, 2
            while iid in ids:
                iid, k = f"{part}-{k}", k + 1
        rec = {"id": iid, "part": part, "pose": p_,
               "grounded": bool(grounded) if grounded is not None else not a["instances"]}
        if link is not None:
            rec["link"] = str(link)
        a["instances"].append(rec)
        return {"id": iid, "revision": _bump(project, a)}


def instance_set_pose(project, id: str, pose: dict) -> dict:
    p_ = _pose(pose)
    with project.lock:
        a = _asm(project.doc)
        _inst(a, id)["pose"] = p_
        return {"id": id, "revision": _bump(project, a)}


def instance_delete(project, id: str) -> dict:
    with project.lock:
        a = _asm(project.doc)
        _inst(a, id)
        a["instances"] = [it for it in a["instances"] if it["id"] != id]
        a["surfaces"] = [s for s in a["surfaces"] if s.get("instance") != id]
        return {"id": id, "deleted": True, "revision": _bump(project, a)}


def set_grounded(project, id: str, grounded: bool) -> dict:
    with project.lock:
        a = _asm(project.doc)
        _inst(a, id)["grounded"] = bool(grounded)
        return {"id": id, "grounded": bool(grounded), "revision": _bump(project, a)}


def surface_set(project, instance: str, faces: list, condition: str | None = None,
                record: str | None = None, source: str | None = None) -> dict:
    """Per-face condition. "dry" removes the entries (the material pair's own mu applies)."""
    from . import geometry as G

    if (condition is None) == (record is None):
        raise StudyError("give exactly one of condition (dry, greased, oiled) or record (surfaces:<id>#<prop>)")
    if condition is not None and condition not in CONDITIONS:
        raise StudyError(f"condition must be one of {CONDITIONS} or use record")
    if record is not None:
        if not _RECORD.match(record):
            raise StudyError(f"record {record!r} is not 'surfaces:<id>#<property>'")
        rid = record.split(":", 1)[1].split("#", 1)[0]
        if project.db.get(rid) is None:
            raise StudyError(f"no surface record {rid!r} in the materials database")
    if not isinstance(faces, list) or not faces:
        raise StudyError("faces is a non-empty list of face refs")
    with project.lock:
        a = _asm(project.doc)
        it = _inst(a, instance)
        built = project.built(it["part"])
        for f in faces:
            if not G.select_faces(built, str(f)):
                raise StudyError(f"face {f!r} matches no face of part {it['part']!r}")
        keep = [s for s in a["surfaces"] if not (s.get("instance") == instance and s.get("face") in faces)]
        if condition != "dry":
            for f in faces:
                e = {"instance": instance, "face": str(f)}
                e.update({"condition": condition} if condition else {"record": record})
                if source:
                    e["source"] = str(source)
                keep.append(e)
        a["surfaces"] = keep
        return {"instance": instance, "faces": list(faces), "revision": _bump(project, a)}
