"""Workshop profile (contract section 37): what the user HAS, stored per user.

`$ANVIL_DATA/workshop.json` holds {"revision": n, "profile": {...}}; it lives
outside the checkout, so updates keep it, like the materials database.

From the profile the engine generates soft geometry requirements per machine:
- `workshop:<machine>:fits`: every part's oriented bounding box, sorted by
  size, fits the machine envelope, sorted by size (the box in some axis
  orientation).
- `workshop:<machine>:min_wall`: when the machine has a `min_wall` param,
  the parts' estimated minimum wall (geometry.min_wall_estimate, an
  approximation with a stated sampling blind spot) is at least that.
A project opts in with `"workshop": "default"`; a requirement in the project
with the same id promotes one to hard (or sets it soft).
"""

from __future__ import annotations

import copy
import json
import re
from pathlib import Path

from .expr import StudyError
from .units import quantity

KINDS = {"printer_fdm", "printer_resin", "cnc_mill", "lathe", "laser", "welder", "soldering", "furnace", "hand"}
LEVELS = {"none", "basic", "competent", "expert"}


def _path() -> Path:
    from .materials import data_dir

    return Path(data_dir()) / "workshop.json"


def _load() -> dict:
    f = _path()
    if not f.exists():
        return {"revision": 0, "profile": {"machines": [], "stock": [], "parts": [], "skills": [], "safety": []}}
    st = json.loads(f.read_text())
    # stored before 2026-11-26: skills written {"name", "level"} were kept with "name" (the engine read only
    # "level"), e.g. the installed anvil's profile; read them as contract 37's "skill". The file itself is
    # rewritten only by the next put/patch, so reading never changes user data on disk.
    for sk in (st.get("profile") or {}).get("skills") or []:
        if isinstance(sk, dict) and "skill" not in sk and isinstance(sk.get("name"), str):
            sk["skill"] = sk.pop("name")
    return st


def _save(state: dict):
    f = _path()
    f.parent.mkdir(parents=True, exist_ok=True)
    tmp = f.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(state, indent=2))
    tmp.replace(f)


def _q(text, where: str, length: bool = False):
    try:
        q = quantity(text)
    except Exception as e:
        raise StudyError(f"{where}: cannot read {text!r} ({e})") from e
    if length and q.dimensionality != quantity("1 m").dimensionality:
        raise StudyError(f"{where}: {text!r} is not a length")
    return q


def money(v, default_currency: str | None = None, where: str = "budget") -> dict:
    """Money is not a physical unit (pint has no EUR): a number, "<number> <ISO 4217 code>" or
    {amount, currency}. Returns {amount, currency}; a currency that contradicts the profile's is an error."""
    import re as _re

    cur = None
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        amt = float(v)
    elif isinstance(v, str):
        m = _re.fullmatch(r"\s*([0-9]+(?:\.[0-9]+)?)\s*([A-Z]{3})?\s*", v)
        if not m:
            raise StudyError(f"{where}: {v!r} is not an amount like '300 EUR'")
        amt, cur = float(m.group(1)), m.group(2)
    elif isinstance(v, dict) and isinstance(v.get("amount"), (int, float)):
        amt, cur = float(v["amount"]), v.get("currency")
    else:
        raise StudyError(f"{where}: a number, '<amount> <ISO currency>' or {{amount, currency}}")
    if amt < 0:
        raise StudyError(f"{where}: a negative amount")
    if cur is not None and not (isinstance(cur, str) and _re.fullmatch(r"[A-Z]{3}", cur)):
        raise StudyError(f"{where}: currency must be an ISO 4217 code like EUR, not {cur!r}")
    if cur and default_currency and cur != default_currency:
        raise StudyError(f"{where}: {cur} differs from the profile currency {default_currency}")
    return {"amount": amt, "currency": cur or default_currency}


PRICE_KEYS = ("amount", "currency", "per", "pack_qty", "breaks", "source", "as_of")
PER_PURCHASED = ("each", "pack", "kg", "m")
PER_STOCK = ("kg", "m", "piece")


def price(v, where: str, pers: tuple) -> dict:
    """A price (contract 37, r81): {amount, currency, per, pack_qty?, breaks?, source, as_of}. Checked, never
    converted or totalled (the agent layer totals). A price without a date and a source is a guess."""
    import datetime as _dt

    if not isinstance(v, dict):
        raise StudyError(f"{where} is {{amount, currency, per, source, as_of, pack_qty?, breaks?}}, got {v!r}"[:200])
    bad = sorted(set(v) - set(PRICE_KEYS))
    if bad:
        raise StudyError(f"{where}: unknown field(s) {', '.join(bad)}; a price takes {', '.join(PRICE_KEYS)}")
    amt = v.get("amount")
    if isinstance(amt, bool) or not isinstance(amt, (int, float)) or amt < 0:
        raise StudyError(f"{where}.amount: a number >= 0, got {amt!r}")
    cur = v.get("currency")
    if not (isinstance(cur, str) and re.fullmatch(r"[A-Z]{3}", cur)):
        raise StudyError(f"{where}.currency must be an ISO 4217 code like EUR, not {cur!r}")
    per = v.get("per")
    if per not in pers:
        raise StudyError(f"{where}.per: one of {', '.join(pers)} here, not {per!r}")
    if per == "pack":
        pq = v.get("pack_qty")
        if isinstance(pq, bool) or not isinstance(pq, int) or pq < 1:
            raise StudyError(f"{where}: per \"pack\" needs pack_qty, an integer >= 1 (got {pq!r})")
    elif "pack_qty" in v:
        raise StudyError(f"{where}: pack_qty only goes with per \"pack\" (per is {per!r})")
    last = 0
    for k, br in enumerate(v.get("breaks") or []):
        w = f"{where}.breaks[{k}]"
        if not isinstance(br, dict) or set(br) - {"min_qty", "amount"}:
            raise StudyError(f"{w} is {{min_qty, amount}} in the price's currency, got {br!r}"[:200])
        mq, ba = br.get("min_qty"), br.get("amount")
        if isinstance(mq, bool) or not isinstance(mq, int) or mq < 1:
            raise StudyError(f"{w}.min_qty: an integer >= 1, got {mq!r}")
        if mq <= last:
            raise StudyError(f"{w}.min_qty must increase ({mq} after {last})")
        if isinstance(ba, bool) or not isinstance(ba, (int, float)) or ba < 0:
            raise StudyError(f"{w}.amount: a number >= 0, got {ba!r}")
        last = mq
    if v.get("breaks") is not None and not isinstance(v["breaks"], list):
        raise StudyError(f"{where}.breaks is a list of {{min_qty, amount}}")
    src = v.get("source")
    if not (isinstance(src, str) and src.strip()):
        raise StudyError(f"{where}.source: where the price is from, a URL or a text like \"receipt, local shop\"")
    try:
        d = _dt.date.fromisoformat(str(v.get("as_of")))
    except ValueError:
        raise StudyError(f"{where}.as_of: the date the price was checked, YYYY-MM-DD (got {v.get('as_of')!r})") from None
    if d > _dt.date.today():
        raise StudyError(f"{where}.as_of {d} is in the future")
    return v


PROFILE_KEYS = ("currency", "budget", "machines", "stock", "parts", "skills", "safety")
ITEM_KEYS = {"stock": ("material_id", "form", "size", "qty", "unit", "price"),
             "parts": ("name", "spec", "qty"),
             "safety": ("rule", "text")}


def _list_of_objects(profile: dict, key: str) -> list:
    v = profile.get(key, [])
    if v is None:
        return []
    if not isinstance(v, list):
        raise StudyError(f"{key} is a list, got {type(v).__name__} {v!r}"[:200])
    return v


def normalize(profile) -> tuple[dict, list[str]]:
    """The profile, checked at every level, in its stored form, plus notes on what was rewritten.
    Contract 37 shapes; any wrong type is an error in words, never an internal error. trial2: a plain-string
    skill ("soldering") crashed put with AttributeError, and {"name", "level"} skills were stored without a
    skill name (only "level" was read)."""
    if not isinstance(profile, dict):
        raise StudyError("the workshop profile is an object (contract 37: currency, budget, machines, stock, "
                         "parts, skills, safety)")
    notes: list[str] = []
    bad = sorted(set(profile) - set(PROFILE_KEYS))
    if bad:
        hint = "; hand tools are machines of kind \"hand\"" if "tools" in bad else ""
        raise StudyError(f"unknown workshop field(s) {', '.join(bad)}; the profile takes "
                         f"{', '.join(PROFILE_KEYS)}{hint}")
    prof = dict(profile)
    if prof.get("budget") is not None:
        money(prof["budget"], prof.get("currency"), "budget")
    ids = set()
    for k, m in enumerate(_list_of_objects(prof, "machines")):
        w = f"machines[{k}]"
        if not isinstance(m, dict):
            raise StudyError(f"{w} must be an object {{id, kind, name?, envelope?, params?}}, got {m!r}"[:200])
        mid = m.get("id")
        if not mid or mid in ids:
            raise StudyError(f"{w}: machine ids must be present and unique ({mid!r})")
        ids.add(mid)
        if m.get("kind") not in KINDS:
            raise StudyError(f"{w}: kind must be one of {sorted(KINDS)}, not {m.get('kind')!r}")
        env = m.get("envelope")
        if env is not None:
            if not (isinstance(env, list) and len(env) == 3):
                raise StudyError(f"{w}.envelope: three lengths")
            for e in env:
                if _q(e, f"{w}.envelope", length=True).to("m").magnitude <= 0:
                    raise StudyError(f"{w}.envelope: lengths must be positive")
        params = m.get("params") or {}
        if not isinstance(params, dict):
            raise StudyError(f"{w}.params must be an object, got {params!r}"[:200])
        for pk, pv in params.items():
            if isinstance(pv, str):
                _q(pv, f"{w}.params.{pk}")
    skills = []
    for k, sk in enumerate(_list_of_objects(prof, "skills")):
        w = f"skills[{k}]"
        if isinstance(sk, str):
            notes.append(f"{w}: {sk!r} stored as {{\"skill\": {sk!r}, \"level\": \"competent\"}}; give a level "
                         f"({', '.join(sorted(LEVELS))}) to say otherwise")
            sk = {"skill": sk, "level": "competent"}
        if not isinstance(sk, dict):
            raise StudyError(f"{w} must be {{skill, level}} (level: {', '.join(sorted(LEVELS))}), got {sk!r}"[:200])
        sk = dict(sk)
        if "skill" not in sk and "name" in sk:
            notes.append(f"{w}: \"name\" is deprecated here, the key is \"skill\" (stored as skill)")
            sk["skill"] = sk.pop("name")
        if not isinstance(sk.get("skill"), str) or not sk["skill"].strip():
            raise StudyError(f"{w} needs a skill name: {{\"skill\": \"welding_mig\", \"level\": \"basic\"}}")
        if sk.get("level") not in LEVELS:
            raise StudyError(f"{w}: level must be one of {sorted(LEVELS)}, not {sk.get('level')!r}")
        skills.append(sk)
    if "skills" in prof:
        prof["skills"] = skills
    for key in ("stock", "parts", "safety"):
        for k, it in enumerate(_list_of_objects(prof, key)):
            if not isinstance(it, dict):
                raise StudyError(f"{key}[{k}] must be an object, got {it!r}"[:200])
            bad = sorted(set(it) - set(ITEM_KEYS[key]))
            if bad:
                # trial2: a probe key "zz" was stored silently (revision 4 -> 5); M17 refuses unknown keys
                raise StudyError(f"{key}[{k}]: unknown field(s) {', '.join(bad)}; a {key} entry takes "
                                 f"{', '.join(ITEM_KEYS[key])}")
            if "qty" in it and not isinstance(it["qty"], (int, float)):
                raise StudyError(f"{key}[{k}].qty: a number")
            if key == "stock" and it.get("price") is not None:
                price(it["price"], f"stock[{k}].price", PER_STOCK)
    return prof, notes


def validate(profile: dict) -> dict:
    """Units parse, envelopes positive, ids unique, kinds and levels known (normalize() checks and rewrites)."""
    return normalize(profile)[0]


def get() -> dict:
    st = _load()
    return {"profile": st["profile"], "revision": st["revision"]}


def put(profile: dict) -> dict:
    profile, notes = normalize(profile)
    st = _load()
    st = {"revision": st["revision"] + 1, "profile": profile}
    _save(st)
    return {"revision": st["revision"], **({"notes": notes} if notes else {})}


def _pointer(path: str) -> list:
    if path == "":
        return []
    if not path.startswith("/"):
        raise StudyError(f"JSON pointer {path!r} must start with '/'")
    return [p.replace("~1", "/").replace("~0", "~") for p in path[1:].split("/")]


def _walk(doc, parts):
    cur = doc
    for p in parts:
        cur = cur[int(p)] if isinstance(cur, list) else cur[p]
    return cur


def _apply(doc, op: str, path: str, value=None, from_: str | None = None):
    """One RFC 6902 operation on a copy (add, remove, replace, move, copy, test)."""
    doc = copy.deepcopy(doc)
    parts = _pointer(path)
    if not parts:
        raise StudyError("the patch must target a member, not the whole profile (use workshop.put)")
    parent, key = _walk(doc, parts[:-1]), parts[-1]
    try:
        if op == "test":
            cur = parent[int(key)] if isinstance(parent, list) else parent[key]
            if cur != value:
                raise StudyError(f"test failed at {path}")
            return doc
        if op in ("move", "copy"):
            src = _pointer(from_ or "")
            sp_, sk = _walk(doc, src[:-1]), src[-1]
            value = copy.deepcopy(sp_[int(sk)] if isinstance(sp_, list) else sp_[sk])
            if op == "move":
                if isinstance(sp_, list):
                    sp_.pop(int(sk))
                else:
                    del sp_[sk]
            op = "add"
        if op == "add":
            if isinstance(parent, list):
                parent.insert(len(parent) if key == "-" else int(key), value)
            else:
                parent[key] = value
        elif op == "remove":
            if isinstance(parent, list):
                parent.pop(int(key))
            else:
                del parent[key]
        elif op == "replace":
            if isinstance(parent, list):
                parent[int(key)] = value
            else:
                if key not in parent:
                    raise StudyError(f"replace: no member at {path}")
                parent[key] = value
        else:
            raise StudyError(f"patch op must be add, remove, replace, move, copy or test, not {op!r}")
    except (KeyError, IndexError, ValueError, TypeError) as e:
        raise StudyError(f"patch {op} {path}: {e}") from e
    return doc


def patch(op: str, path: str, value=None, from_: str | None = None) -> dict:
    st = _load()
    prof, notes = normalize(_apply(st["profile"], op, path, value, from_))
    st = {"revision": st["revision"] + 1, "profile": prof}
    _save(st)
    return {"revision": st["revision"], **({"notes": notes} if notes else {})}


def requirements(project) -> list[dict]:
    """Generated workshop requirements for a project that names a workshop (contract section 37)."""
    if not project.doc.get("workshop"):
        return []
    from . import geometry as G

    prof = get()["profile"]
    override = {r.get("id"): r for r in project.doc.get("requirements", [])}
    parts = [p["id"] for p in project.doc.get("parts", [])]
    out = []
    obb_cache, wall_cache = {}, {}
    for m in prof.get("machines", []):
        mid = m["id"]
        if m.get("envelope"):
            rid = f"workshop:{mid}:fits"
            hard = bool(override.get(rid, {}).get("hard", False))
            env = sorted(quantity(e).to("m").magnitude for e in m["envelope"])
            fails, det = [], []
            for pid in parts:
                b = project.built(pid)
                if b.shape is None:
                    continue
                if pid not in obb_cache:
                    obb_cache[pid] = G.obb_dims(b)
                dims = sorted(obb_cache[pid])
                ok = all(d <= e + 1e-9 for d, e in zip(dims, env))
                det.append(f"{pid} {'x'.join(f'{1e3 * d:.1f}' for d in dims)} mm")
                if not ok:
                    fails.append(pid)
            status = "pass" if not fails else ("fail" if hard else "warn")
            out.append({"id": rid, "status": status, "hard": hard,
                        "detail": (f"envelope {'x'.join(f'{1e3 * e:.0f}' for e in env)} mm (sorted); parts' "
                                   f"oriented boxes (sorted): {', '.join(det)}"
                                   + (f"; too large: {fails}" if fails else ""))})
        mw = (m.get("params") or {}).get("min_wall")
        if mw is not None:
            rid = f"workshop:{mid}:min_wall"
            hard = bool(override.get(rid, {}).get("hard", False))
            lim = quantity(mw).to("m").magnitude
            thin, det = [], []
            for pid in parts:
                b = project.built(pid)
                if b.shape is None:
                    continue
                if pid not in wall_cache:
                    wall_cache[pid] = G.min_wall_estimate(b)
                w = wall_cache[pid]
                if w["min_wall"] is None:
                    continue
                det.append(f"{pid} {1e3 * w['min_wall']:.2f} mm (sampling {1e3 * w['spacing']:.2f} mm)")
                if w["min_wall"] < lim:
                    thin.append(pid)
            status = "pass" if not thin else ("fail" if hard else "warn")
            out.append({"id": rid, "status": status, "hard": hard,
                        "detail": (f"min wall {1e3 * lim:.2f} mm; estimated walls (an approximation: features "
                                   f"thinner than the sampling spacing can be missed): {', '.join(det)}"
                                   + (f"; too thin: {thin}" if thin else ""))})
    return out
