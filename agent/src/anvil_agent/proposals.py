"""Structured proposals in agent.done.final (contract section 11 + proposals).

The model writes proposals once, as JSON; this module validates them, gives
them ids, and renders the PROPOSAL lines for the CLI, so the text and the
structured list cannot disagree. Kinds:
  calls        {calls: [{method, params}]}        UI runs them in order, stops at first error
  study_patch  {study, patch: [RFC 6902], sources?} UI: study.get -> patch -> put -> validate
  research     {question}                          UI: agent.research {question}
"""

from __future__ import annotations

import json
import re
from typing import Any

from .methods import BY_NAME

_BLOCK = re.compile(r"```json\s*(\{.*?\})\s*```", re.S)
KINDS = ("calls", "study_patch", "research", "advise", "circuits_calls")


def _check(p: Any) -> str | None:
    if not isinstance(p, dict) or not p.get("title"):
        return "proposal needs a title"
    kind = p.get("kind")
    if kind == "calls":
        calls = p.get("calls")
        if not isinstance(calls, list) or not calls:
            return "calls proposal needs a non-empty calls list"
        for c in calls:
            if not isinstance(c, dict) or c.get("method") not in BY_NAME:
                return f"unknown method in calls: {c!r:.80}"
    elif kind == "study_patch":
        if not p.get("study") or not isinstance(p.get("patch"), list) or not p["patch"]:
            return "study_patch proposal needs study and a non-empty patch"
    elif kind == "research":
        if not isinstance(p.get("question"), str) or not p["question"].strip():
            return "research proposal needs a question"
    elif kind == "circuits_calls":
        # Applied against anvil-circuits (ws://127.0.0.1:7880); only these methods (its
        # docs/AGENT_TOOLS.md section 3). KiCad files are never edited by an agent.
        from .circuits import ALLOWED_CALLS

        calls = p.get("calls")
        if not isinstance(calls, list) or not calls:
            return "circuits_calls proposal needs calls"
        bad = [c.get("method") for c in calls if not isinstance(c, dict)
               or c.get("method") not in ALLOWED_CALLS]
        if bad:
            return f"circuits_calls may only use {sorted(ALLOWED_CALLS)}; got {bad}"
    elif kind == "advise":
        if not isinstance(p.get("need"), str) or not p["need"].strip():
            return "advise proposal needs a need (the missing capability)"
    else:
        return f"unknown proposal kind {kind!r}"
    return None


def normalize(raw: list[Any]) -> tuple[list[dict[str, Any]], list[str]]:
    good: list[dict[str, Any]] = []
    errors: list[str] = []
    for p in raw:
        err = _check(p)
        if err:
            errors.append(err)
            continue
        good.append({"id": f"p{len(good) + 1}", "why": "", **p} | {"id": f"p{len(good) + 1}"})
    return good, errors


def render(props: list[dict[str, Any]]) -> str:
    lines = []
    for p in props:
        detail = {"calls": lambda: "; ".join(f"{c['method']} {json.dumps(c.get('params', {}))}"
                                             for c in p["calls"]),
                  "study_patch": lambda: f"patch study {p['study']} ({len(p['patch'])} ops)",
                  "research": lambda: f"anvil research {json.dumps(p['question'])}",
                  "advise": lambda: f"anvil advise {json.dumps(p['need'])}",
                  "circuits_calls": lambda: "; ".join(f"circuits {c['method']}"
                                                      for c in p["calls"])}[p["kind"]]()
        lines.append(f"PROPOSAL {p['id']}: {p['title']}. {p.get('why', '')} [{detail}]")
    return "\n".join(lines)


def gaps_from(text: str) -> list[dict[str, Any]]:
    """The model's declared capability gaps (contract 37), from the same JSON block."""
    for m in reversed(list(_BLOCK.finditer(text))):
        try:
            obj = json.loads(m.group(1))
        except json.JSONDecodeError:
            continue
        if isinstance(obj, dict) and isinstance(obj.get("gaps"), list):
            return [g for g in obj["gaps"] if isinstance(g, dict) and g.get("need")]
    return []


_PLAIN = re.compile(r"^\s*PLAIN:\s*(.+)$", re.MULTILINE)


def plain_from(text: str) -> str | None:
    """The plain-language headline (beginner review 2026-11-24): the `PLAIN:` line."""
    m = _PLAIN.search(text or "")
    return m.group(1).strip() if m else None


def make_from(text: str) -> dict[str, Any] | None:
    """The structured "make it" list from the JSON block: {buy, cut, steps, notes}."""
    for m in reversed(list(_BLOCK.finditer(text or ""))):
        try:
            obj = json.loads(m.group(1))
        except json.JSONDecodeError:
            continue
        if isinstance(obj, dict) and isinstance(obj.get("make"), dict):
            mk = obj["make"]
            return {k: mk[k] for k in ("buy", "cut", "steps", "notes") if isinstance(mk.get(k),
                                                                                    list)}
    return None


def from_ask(text: str) -> tuple[str, list[dict[str, Any]], list[str]]:
    """Pull the proposals block out of an ask answer. Returns (text, proposals, errors)."""
    for m in reversed(list(_BLOCK.finditer(text))):
        try:
            obj = json.loads(m.group(1))
        except json.JSONDecodeError:
            continue
        if isinstance(obj, dict) and (isinstance(obj.get("proposals"), list)
                                      or isinstance(obj.get("gaps"), list)
                                      or isinstance(obj.get("make"), dict)):
            props, errors = normalize(obj.get("proposals") or [])
            rest = (text[: m.start()] + text[m.end():]).rstrip()
            if props:
                rest += "\n\n" + render(props)
            return rest, props, errors
    return text, [], []


def from_research(obj: Any) -> tuple[list[dict[str, Any]], list[str]]:
    """Turn the research agent's single `proposal` into the shared list."""
    if not isinstance(obj, dict) or not isinstance(obj.get("proposal"), dict):
        return [], []
    p = obj["proposal"]
    sources = sorted({str(r.get("source", "")).split()[0] for r in obj.get("rows") or []
                      if str(r.get("source", "")).startswith("http")})
    subs = "; ".join(f"{s.get('for')} -> {s.get('use')}" for s in p.get("substitutes") or [])
    item = {"title": p.get("summary", "Study change")[:120] or "Study change",
            "why": subs or p.get("summary", ""), "kind": "study_patch",
            "study": p.get("study_id"), "patch": p.get("patch"), "sources": sources}
    return normalize([item])


_VERIFIED = re.compile(r"^(materials:|species:)")


def unverified_constants(studies: list[dict[str, Any]],
                         trusted_urls: set[str] | None = None) -> list[dict[str, Any]]:
    """Constants whose source is not the DB, Cantera, or a URL the DB cites.

    A URL alone proves nothing in an ask run (it has no web tools), so it only
    counts when a materials DB row cites the same page.
    """
    from .sources import first_url, norm

    out = []
    seen: set[str] = set()
    for st in studies:
        for c in st.get("constants") or []:
            name = str(c.get("name"))
            src = str(c.get("source") or "")
            if name in seen or _VERIFIED.match(src.strip()):
                continue
            url = first_url(src)
            if url and trusted_urls is not None and norm(url) in trusted_urls:
                continue
            # Values the user gave, and exact definitions, are not research questions.
            if re.match(r"\s*(user|question|given)\b", src, re.I):
                continue
            # Exact definitions are not research questions.
            if re.search(r"\b(exact|definition|CODATA|ISO 2533|standard atmosphere)\b", src, re.I):
                continue
            seen.add(name)
            out.append({"name": name, "value": c.get("value"), "source": src})
    return out


def ensure_research(props: list[dict[str, Any]], studies: list[dict[str, Any]],
                    trusted_urls: set[str] | None = None) -> list[dict[str, Any]]:
    """Guarantee a research proposal covers every unverified constant.

    Enforced here so it does not depend on the model remembering to do it.
    """
    missing = [c for c in unverified_constants(studies, trusted_urls or set())
               if not any(p["kind"] == "research" and c["name"] in
                          (p.get("question", "") + p.get("title", "") + p.get("why", ""))
                          for p in props)]
    if not missing:
        return props
    names = ", ".join(c["name"] for c in missing)
    detail = "; ".join(f"{c['name']} = {c['value']} ({c['source'][:60]})" for c in missing)
    item = {"title": f"Research unverified values: {names}",
            "why": "these came from memory or assumption, not the DB, Cantera or a fetched source",
            "kind": "research",
            "question": f"Find cited values for: {detail}"}
    good, _ = normalize([*props, item])
    return good


def _targets(call: dict[str, Any]) -> list[str]:
    """Lock targets (contract 23.2) a proposed engine call would change."""
    m, p = call.get("method", ""), call.get("params") or {}
    if m == "param.set":
        return [f"param:{p.get('name')}"]
    if m.startswith("feature."):
        part = p.get("part")
        out = [f"part:{part}"]
        if p.get("id"):
            out.append(f"feature:{part}#{p['id']}")
        return out
    if m.startswith("part."):
        return [f"part:{p.get('id')}"]
    return []


# Calls a proposal may never contain: these are the external service's own writes
# (contract 40). An agent asks for a link update with a "calls" proposal of
# link.update only through the service's Update path, so here the agent may name
# link.update (the user applies it), but never mark_stale/put, which belong to the service.
SERVICE_ONLY = {"link.put", "link.mark_stale"}


def drop_service_calls(props: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[str]]:
    kept, errors = [], []
    for p in props:
        bad = [c.get("method") for c in p.get("calls") or [] if c.get("method") in SERVICE_ONLY]
        if bad:
            errors.append(f"dropped proposal {p.get('title')!r}: {', '.join(bad)} belong to the "
                          "linked service, not to an agent")
        else:
            kept.append(p)
    return kept, errors


def enforce_locks(props: list[dict[str, Any]],
                  locks: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[str]]:
    """Drop proposals that would change a locked target; checked here, not trusted to the model.

    A feature lock is also hit by a lock on its whole part.
    """
    locked = {str(lk.get("target")) for lk in locks or [] if lk.get("target")}
    if not locked:
        return props, []
    kept, errors = [], []
    for p in props:
        hit = sorted({t for c in p.get("calls") or [] for t in _targets(c) if t in locked}) \
            if p.get("kind") == "calls" else []
        if hit:
            errors.append(f"dropped proposal {p.get('title')!r}: it would change locked "
                          f"{', '.join(hit)}")
        else:
            kept.append(p)
    return kept, errors


def mark_requirement_risk(props: list[dict[str, Any]],
                          requirements: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Flag geometry-changing proposals with the hard requirements they could break.

    Whether a change actually breaks one is only known after it is applied
    (engine req:<id> checks), so this flags rather than refuses.
    """
    hard = [r for r in requirements or [] if r.get("hard") and r.get("expr")]
    if not hard:
        return props
    out = []
    for p in props:
        geom = p.get("kind") == "calls" and any(_targets(c) for c in p.get("calls") or [])
        out.append({**p, "requirements_to_check": [r["id"] for r in hard]} if geom else p)
    return out


def precheck_requirements(props: list[dict[str, Any]], client: Any
                          ) -> tuple[list[dict[str, Any]], list[str]]:
    """Refuse param-only proposals that would break a hard geometry requirement.

    requirements.eval {overrides} (contract section 29) evaluates geometry
    requirements as if the parameters were set, without committing anything.
    Proposals that also edit features cannot be evaluated that way and keep
    their requirements_to_check flag.
    """
    kept, errors = [], []
    for p in props:
        calls = p.get("calls") or []
        if p.get("kind") != "calls" or not calls or \
                any(c.get("method") != "param.set" for c in calls):
            kept.append(p)
            continue
        overrides = {c["params"]["name"]: c["params"]["value"] for c in calls}
        try:
            got = client.call("requirements.eval", {"overrides": overrides})
            reqs = {r.get("id"): r for r in (client.call("requirements.list") or {})
                    .get("requirements") or []}
        except Exception:  # noqa: BLE001 - no pre-check available: keep the flag
            kept.append(p)
            continue
        broken = [st for st in (got or {}).get("status") or []
                  if st.get("status") == "fail" and reqs.get(st.get("id"), {}).get("hard")]
        if broken:
            errors.append(f"dropped proposal {p.get('title')!r}: with {overrides} it breaks hard "
                          "requirement(s) " + ", ".join(f"{b['id']} ({b.get('value', '')})"
                                                        for b in broken))
        else:
            kept.append({**p, "requirements_checked": "pass"})
    return kept, errors
