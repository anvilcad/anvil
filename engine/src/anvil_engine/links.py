"""Links to external services (contract section 40).

A link records that some parts and parameters were generated from a document
another service owns (first: anvil-circuits, a KiCad board -> parts and power
parameters). The engine stores the record, enforces ownership (edits mark an
owned item overridden; updates leave overridden items alone) and propagates
staleness. It never reads the source file.

Part ownership lives on the part ("origin"); parameter ownership in
"parameter_meta" beside the values, so parameter values stay plain
quantities.
"""

from __future__ import annotations

import copy
import datetime as _dt

from .expr import StudyError

STATUSES = ("fresh", "stale", "broken")


def _links(doc) -> list:
    return doc.setdefault("links", [])


def _find(doc, lid: str) -> dict:
    for ln in doc.get("links", []):
        if ln.get("id") == lid:
            return ln
    raise StudyError(f"no link {lid!r}")


def _part(doc, pid):
    return next((p for p in doc.get("parts", []) if p.get("id") == pid), None)


def owner_of(doc, kind: str, name: str):
    """(link id, origin dict) for an owned part/param, else None."""
    if kind == "part":
        p = _part(doc, name)
        o = (p or {}).get("origin")
    else:
        o = (doc.get("parameter_meta", {}).get(name) or {}).get("origin")
    return (o["link"], o) if isinstance(o, dict) and o.get("link") else None


def touch(doc, kind: str, name: str, deleted: bool = False):
    """An ordinary edit of an owned item: mark it overridden (section 40). A deletion is remembered on the
    link so a later update does not resurrect it."""
    hit = owner_of(doc, kind, name)
    if hit is None:
        return
    lid, origin = hit
    origin["override"] = True
    if deleted:
        try:
            ln = _find(doc, lid)
        except StudyError:
            return
        key = "parts" if kind == "part" else "parameters"
        ln[key] = [x for x in ln.get(key, []) if x != name]
        dl = ln.setdefault("deleted_overrides", [])
        tag = f"{kind}:{name}"
        if tag not in dl:
            dl.append(tag)


def put(project, link: dict) -> dict:
    if not isinstance(link, dict) or not link.get("id") or not link.get("service"):
        raise StudyError("a link needs id and service")
    rec = copy.deepcopy(link)
    rec.setdefault("parts", [])
    rec.setdefault("parameters", [])
    rec.setdefault("status", "fresh")
    if rec["status"] not in STATUSES:
        raise StudyError(f"status must be one of {STATUSES}")
    with project.lock:
        ls = [x for x in _links(project.doc) if x.get("id") != rec["id"]]
        ls.append(rec)
        project.doc["links"] = ls
        project._bump()
    return {"id": rec["id"]}


def get(project, lid: str) -> dict:
    return {"link": copy.deepcopy(_find(project.doc, lid))}


def list_(project) -> dict:
    return {"links": copy.deepcopy(project.doc.get("links", []))}


def _now() -> str:
    return _dt.datetime.now(_dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def update(project, lid: str, source: dict, parts: list, parameters: dict, basis: dict | None = None) -> dict:
    """Replace the link's owned items with the given ones (one history entry; the caller records it)."""
    doc = project.doc
    ln = _find(doc, lid)
    deleted = set(ln.get("deleted_overrides", []))
    added, changed, removed, skipped = [], [], [], []
    with project.lock:
        meta = doc.setdefault("parameter_meta", {})
        params = doc.setdefault("parameters", {})
        # parts
        new_ids = []
        for p in parts or []:
            pid = p["id"]
            if f"part:{pid}" in deleted:
                skipped.append(f"part:{pid}")
                continue
            cur = _part(doc, pid)
            if cur is not None and (cur.get("origin") or {}).get("override"):
                skipped.append(f"part:{pid}")
                new_ids.append(pid)
                continue
            rec = {"id": pid, "material": p.get("material"), "features": copy.deepcopy(p.get("features", [])),
                   "origin": {"link": lid, **{k: v for k, v in (p.get("origin") or {}).items() if k != "override"}}}
            for k in ("color", "name"):
                if k in p:
                    rec[k] = p[k]
            if cur is None:
                doc.setdefault("parts", []).append(rec)
                added.append(f"part:{pid}")
            else:
                if {k: cur.get(k) for k in rec} != rec:
                    doc["parts"] = [rec if q.get("id") == pid else q for q in doc["parts"]]
                    changed.append(f"part:{pid}")
            new_ids.append(pid)
        for pid in ln.get("parts", []):
            if pid in new_ids:
                continue
            cur = _part(doc, pid)
            if cur is None:
                continue
            if (cur.get("origin") or {}).get("override"):
                skipped.append(f"part:{pid}")
                continue
            doc["parts"] = [q for q in doc["parts"] if q.get("id") != pid]
            removed.append(f"part:{pid}")
        # parameters
        new_names = []
        for name, spec in (parameters or {}).items():
            if f"param:{name}" in deleted:
                skipped.append(f"param:{name}")
                continue
            m_ = meta.get(name) or {}
            if (m_.get("origin") or {}).get("override"):
                skipped.append(f"param:{name}")
                new_names.append(name)
                continue
            val = spec.get("value") if isinstance(spec, dict) else spec
            nm = {"origin": {"link": lid, **{k: v for k, v in ((spec or {}).get("origin") or {}).items()
                                              if k != "override"}}}
            if isinstance(spec, dict) and spec.get("source"):
                nm["source"] = spec["source"]
            if name not in params:
                added.append(f"param:{name}")
            elif params[name] != val or m_ != nm:
                changed.append(f"param:{name}")
            params[name] = val
            meta[name] = nm
            new_names.append(name)
        for name in ln.get("parameters", []):
            if name in new_names or name not in params:
                continue
            if ((meta.get(name) or {}).get("origin") or {}).get("override"):
                skipped.append(f"param:{name}")
                continue
            params.pop(name, None)
            meta.pop(name, None)
            removed.append(f"param:{name}")
        ln["parts"] = [x for x in new_ids if _part(doc, x) is not None]
        ln["parameters"] = [x for x in new_names if x in params]
        ln["source"] = {**ln.get("source", {}), **(source or {})}
        if basis is not None:
            ln["basis"] = basis
        ln["status"] = "fresh"
        ln.pop("status_detail", None)
        if added or changed or removed:
            ln["updated"] = _now()
            project._invalidate()
    return {"revision": project.revision, "added": added, "changed": changed, "removed": removed,
            "skipped_overrides": skipped}


def mark_stale(project, lid: str, source_hash: str, detail: str | None = None) -> dict:
    ln = _find(project.doc, lid)
    with project.lock:
        ln["status"] = "broken" if detail else "stale"
        ln["stale_source_hash"] = source_hash
        if detail:
            ln["status_detail"] = detail
    return {"id": lid, "status": ln["status"]}


def delete(project, lid: str, keep_items: bool) -> dict:
    doc = project.doc
    ln = _find(doc, lid)
    with project.lock:
        removed = []
        for pid in list(ln.get("parts", [])):
            cur = _part(doc, pid)
            if cur is None:
                continue
            if keep_items or (cur.get("origin") or {}).get("override"):
                cur.pop("origin", None)  # detached: an ordinary part now
            else:
                doc["parts"] = [q for q in doc["parts"] if q.get("id") != pid]
                removed.append(f"part:{pid}")
        meta = doc.get("parameter_meta", {})
        for name in list(ln.get("parameters", [])):
            m_ = meta.get(name) or {}
            if keep_items or (m_.get("origin") or {}).get("override"):
                m_.pop("origin", None)
            else:
                doc.get("parameters", {}).pop(name, None)
                meta.pop(name, None)
                removed.append(f"param:{name}")
        doc["links"] = [x for x in doc.get("links", []) if x.get("id") != lid]
        project._invalidate()
    return {"id": lid, "deleted": True, "removed": removed}


def reset_override(project, lid: str, item: str) -> dict:
    kind, _, name = item.partition(":")
    if kind not in ("part", "param"):
        raise StudyError('item is "part:<id>" or "param:<name>"')
    doc = project.doc
    ln = _find(doc, lid)
    with project.lock:
        if kind == "part":
            cur = _part(doc, name)
            if cur is not None and (cur.get("origin") or {}).get("link") == lid:
                cur["origin"].pop("override", None)
        else:
            m_ = doc.get("parameter_meta", {}).get(name) or {}
            if (m_.get("origin") or {}).get("link") == lid:
                m_["origin"].pop("override", None)
        ln["deleted_overrides"] = [x for x in ln.get("deleted_overrides", []) if x != item]
        project._bump()
    return {"id": lid, "item": item, "override": False}


def stale_links_for(project, study: dict, names: set[str], parts: set[str]) -> list[str]:
    """Links (stale or broken) whose owned parameters a study reads or whose owned parts it covers."""
    out = []
    for ln in project.doc.get("links", []):
        if ln.get("status") not in ("stale", "broken"):
            continue
        if set(ln.get("parameters", [])) & names or set(ln.get("parts", [])) & parts:
            out.append(ln["id"])
    return out
