"""The wearer and the suits in the project document (contract section 57, r99), and the dangling-reference checks
shared with the assembly (57.3). The engine stores the block and checks its TYPES and its references to project
parts and assembly instances; anvil-motion owns what carrier, follow, axis and stiffness mean, so their values
are never interpreted here. Every op bumps wearer.revision (never reused) and is one history entry."""

from __future__ import annotations

import copy
import re

from .expr import StudyError

_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_\-]*$")


def _num(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _w(doc) -> dict:
    w = doc.setdefault("wearer", {})
    w.setdefault("revision", 0)
    w.setdefault("profile", None)
    w.setdefault("suits", [])
    w.setdefault("active_suit", None)
    return w


def _bump(project, w: dict) -> int:
    """As assembly._bump: after an undo the next op takes one more than the highest revision ever issued, so
    anvil-motion's per-revision cache never serves a different state under an old number."""
    top = max(int(w.get("revision", 0)), int(getattr(project, "_wearer_rev_max", 0)))
    w["revision"] = top + 1
    project._wearer_rev_max = w["revision"]
    project._bump()
    return w["revision"]


def check_profile(profile) -> None:
    if profile is None or isinstance(profile, str) and profile:
        return
    if not isinstance(profile, dict):
        raise StudyError("profile is a profile name (e.g. 'ansur2-male-p50'), an object {id, base?, sex?, mass?, mm?}"
                         ", or null")
    if not isinstance(profile.get("id"), str) or not profile["id"]:
        raise StudyError("a personal profile needs an id (a string)")
    for k in ("base", "sex"):
        if k in profile and not isinstance(profile[k], str):
            raise StudyError(f"profile.{k} is a string")
    if "mass" in profile and not (_num(profile["mass"]) and profile["mass"] > 0):
        raise StudyError("profile.mass is a positive number (kg)")
    mm = profile.get("mm")
    if mm is not None and not (isinstance(mm, dict) and all(isinstance(k, str) and _num(v) for k, v in mm.items())):
        raise StudyError("profile.mm maps ANSUR column names to numbers (mm)")


def check_suit(project, suit) -> None:
    """Types, unique ids, and references that exist NOW (as assembly.instance_add refuses a missing part)."""
    if not isinstance(suit, dict):
        raise StudyError("a suit is an object {id, label, origin, parts}")
    sid = suit.get("id")
    if not isinstance(sid, str) or not _NAME.match(sid):
        raise StudyError(f"suit id {sid!r} is not a plain name")
    for k in ("label", "origin"):
        if k in suit and not isinstance(suit[k], str):
            raise StudyError(f"suit {sid}: {k} is a string")
    parts = suit.get("parts", [])
    if not isinstance(parts, list):
        raise StudyError(f"suit {sid}: parts is a list")
    insts = {it["id"] for it in (project.doc.get("assembly") or {}).get("instances", [])}
    seen = set()
    for sp in parts:
        if not isinstance(sp, dict):
            raise StudyError(f"suit {sid}: each part is an object")
        pid = sp.get("id")
        if not isinstance(pid, str) or not _NAME.match(pid):
            raise StudyError(f"suit {sid}: part id {pid!r} is not a plain name")
        if pid in seen:
            raise StudyError(f"suit {sid}: part id {pid!r} is used twice")
        seen.add(pid)
        where = f"suit {sid}, part {pid}"
        if ("instance" in sp) == ("part" in sp):
            raise StudyError(f"{where}: give exactly one of instance (an assembly instance) or part (a project part)")
        if "instance" in sp:
            if not isinstance(sp["instance"], str) or sp["instance"] not in insts:
                raise StudyError(f"{where}: no assembly instance {sp['instance']!r}")
        elif not isinstance(sp["part"], str) or not project.is_part(sp["part"]):
            raise StudyError(f"{where}: no part {sp['part']!r} (parts are referenced by project id, never a path)")
        for k in ("carrier", "follow", "axis", "mass_source"):
            if k in sp and not isinstance(sp[k], str):
                raise StudyError(f"{where}: {k} is a string")
        if "stiffness" in sp:
            s = sp["stiffness"]
            if not (s in ("low", "high") or isinstance(s, dict) and set(s) <= {"trans", "rot"}
                    and all(_num(v) for v in s.values())):
                raise StudyError(f"{where}: stiffness is 'low', 'high' or {{trans, rot}} (numbers)")
        for k in ("damping_ratio", "mass"):
            if k in sp and not _num(sp[k]):
                raise StudyError(f"{where}: {k} is a number")


def set_profile(project, profile) -> dict:
    check_profile(profile)
    with project.lock:
        w = _w(project.doc)
        w["profile"] = copy.deepcopy(profile)
        return {"profile": w["profile"], "revision": _bump(project, w)}


def suit_set(project, suit: dict) -> dict:
    check_suit(project, suit)
    with project.lock:
        w = _w(project.doc)
        s = copy.deepcopy(suit)
        s.setdefault("parts", [])
        i = next((k for k, x in enumerate(w["suits"]) if x.get("id") == s["id"]), None)
        if i is None:
            w["suits"].append(s)
        else:
            w["suits"][i] = s
        return {"id": s["id"], "replaced": i is not None, "revision": _bump(project, w)}


def suit_delete(project, id: str) -> dict:
    with project.lock:
        w = _w(project.doc)
        if not any(s.get("id") == id for s in w["suits"]):
            raise StudyError(f"no suit {id!r}")
        w["suits"] = [s for s in w["suits"] if s.get("id") != id]
        cleared = w.get("active_suit") == id
        if cleared:
            w["active_suit"] = None
        return {"id": id, "deleted": True, "active_cleared": cleared, "revision": _bump(project, w)}


def set_active(project, id: str | None) -> dict:
    with project.lock:
        w = _w(project.doc)
        if id is not None and not any(s.get("id") == id for s in w["suits"]):
            raise StudyError(f"no suit {id!r}")
        w["active_suit"] = id
        return {"active_suit": id, "revision": _bump(project, w)}


# ------------------------------------------------------------------ references (57.3)

def _suit_refs(doc, part: str | None = None, instances: set | None = None) -> list[dict]:
    out = []
    for s in (doc.get("wearer") or {}).get("suits", []):
        for sp in s.get("parts", []):
            if part is not None and sp.get("part") == part or instances and sp.get("instance") in instances:
                out.append({"kind": "suit_part", "suit": s.get("id"), "part_id": sp.get("id"),
                            **({"instance": sp["instance"]} if "instance" in sp else {"part": sp.get("part")})})
    return out


def _instance_refs(doc, iids: set) -> list[dict]:
    a = doc.get("assembly") or {}
    out = [{"kind": "surface", "instance": s.get("instance"), "face": s.get("face")}
           for s in a.get("surfaces", []) if s.get("instance") in iids]
    out += [{"kind": "bond", "instance_a": b.get("instance_a"), "instance_b": b.get("instance_b"),
             "bond": b.get("kind")}
            for b in a.get("bonds", []) if b.get("instance_a") in iids or b.get("instance_b") in iids]
    return out + _suit_refs(doc, instances=iids)


def references_to_part(doc, part: str) -> list[dict]:
    """Everything that would dangle if the part went: its placements, what sits on those placements (bonds,
    surface conditions, suit parts on them), and suit parts naming the part itself."""
    insts = [it for it in (doc.get("assembly") or {}).get("instances", []) if it.get("part") == part]
    out = [{"kind": "instance", "instance": it["id"], "part": part} for it in insts]
    out += _instance_refs(doc, {it["id"] for it in insts})
    return out + _suit_refs(doc, part=part)


def references_to_instance(doc, iid: str) -> list[dict]:
    return _instance_refs(doc, {iid})


def _text(r: dict) -> str:
    k = r["kind"]
    if k == "instance":
        return f"assembly instance {r['instance']}"
    if k == "surface":
        return f"surface condition on {r['instance']} face {r['face']}"
    if k == "bond":
        return f"{r['bond']} bond {r['instance_a']}-{r['instance_b']}"
    return f"suit {r['suit']} part {r['part_id']}"


def with_text(refs: list[dict]) -> list[dict]:
    return [{**r, "text": _text(r)} for r in refs]


def describe(refs: list[dict]) -> str:
    return "; ".join(_text(r) for r in refs)


def remove_references(project, refs: list[dict]) -> None:
    """Remove what refs names (from references_to_part/instance), bumping each block that changed."""
    doc = project.doc
    iids = {r["instance"] for r in refs if r["kind"] == "instance"}
    surf = {(r["instance"], r["face"]) for r in refs if r["kind"] == "surface"}
    bonds = {(r["instance_a"], r["instance_b"]) for r in refs if r["kind"] == "bond"}
    sps = {(r["suit"], r["part_id"]) for r in refs if r["kind"] == "suit_part"}
    if iids or surf or bonds:
        from . import assembly as A

        a = A._asm(doc)
        a["instances"] = [it for it in a["instances"] if it["id"] not in iids]
        a["surfaces"] = [s for s in a["surfaces"] if (s.get("instance"), s.get("face")) not in surf]
        a["bonds"] = [b for b in a["bonds"] if (b.get("instance_a"), b.get("instance_b")) not in bonds]
        A._bump(project, a)
    if sps:
        w = _w(doc)
        for s in w["suits"]:
            s["parts"] = [sp for sp in s.get("parts", []) if (s.get("id"), sp.get("id")) not in sps]
        _bump(project, w)


def problems(doc) -> list[dict]:
    """Dangling references anywhere in the assembly and wearer blocks (project.validate): left by an undo, a
    hand-edited file or a link update, which never pass through part.delete."""
    parts = {p["id"] for p in doc.get("parts", [])}
    a = doc.get("assembly") or {}
    insts = {it["id"] for it in a.get("instances", [])}
    out = []

    def add(where, msg):
        out.append({"kind": "dangling_reference", "where": where, "message": msg})
    for it in a.get("instances", []):
        if it.get("part") not in parts:
            add(f"assembly.instances.{it['id']}", f"instance {it['id']!r} places part {it.get('part')!r}, which does "
                "not exist")
    for s in a.get("surfaces", []):
        if s.get("instance") not in insts:
            add("assembly.surfaces", f"the surface condition on face {s.get('face')!r} names instance "
                f"{s.get('instance')!r}, which does not exist")
    for b in a.get("bonds", []):
        for k in ("instance_a", "instance_b"):
            if b.get(k) not in insts:
                add("assembly.bonds", f"the {b.get('kind')} bond {b.get('instance_a')}-{b.get('instance_b')} names "
                    f"instance {b.get(k)!r}, which does not exist")
    w = doc.get("wearer") or {}
    sids = set()
    for s in w.get("suits", []):
        sids.add(s.get("id"))
        for sp in s.get("parts", []):
            where = f"wearer.suits.{s.get('id')}.parts.{sp.get('id')}"
            if "instance" in sp and sp["instance"] not in insts:
                add(where, f"suit {s.get('id')!r} part {sp.get('id')!r} names assembly instance {sp['instance']!r}, "
                    "which does not exist")
            elif "part" in sp and sp["part"] not in parts:
                add(where, f"suit {s.get('id')!r} part {sp.get('id')!r} names part {sp['part']!r}, which does not "
                    "exist")
    if w.get("active_suit") is not None and w["active_suit"] not in sids:
        add("wearer.active_suit", f"active_suit {w['active_suit']!r} names no suit")
    return out
