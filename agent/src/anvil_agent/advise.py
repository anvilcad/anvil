"""`anvil advise`: the tool-gap advisor (contract section 37).

A claude -p session with web tools and the anvil MCP server. Its JSON answer
is checked here, in code, before anyone sees it:

- a cost range counts as sourced only through a URL opened (WebFetch) in the
  same session; otherwise it is marked "estimate";
- every cost range gets as_of (the run date) and the note "prices change";
- an option whose hazards break a workshop safety rule (rule "no_<hazard>",
  e.g. no_molten_metal, no_mains_hv) is dropped and reported;
- if any remaining option has a hazard and the safety block is empty, the
  answer is flagged safety_missing.
"""

from __future__ import annotations

import datetime as dt
import re
from typing import Any

HAZARDS = {"molten_metal", "mains_hv", "pressure", "toxic_fumes", "fire", "hot_surfaces",
           "sharp_or_rotating"}


def _norm(u: str) -> str:
    u = u.split("#")[0].strip().rstrip("/")
    for p in ("https://", "http://", "www."):
        u = u.removeprefix(p)
    return u


def guard(answer: dict[str, Any], fetched: set[str], profile: dict[str, Any] | None,
          today: str | None = None) -> tuple[dict[str, Any], list[str]]:
    """Apply the section 37 rules to an advisor answer. Returns (answer, notes)."""
    today = today or dt.date.today().isoformat()
    notes: list[str] = []
    rules = {str(r.get("rule", "")) for r in (profile or {}).get("safety") or []}
    banned = {r.removeprefix("no_") for r in rules if r.startswith("no_")}
    kept = []
    for opt in answer.get("options") or []:
        # A route the advisor itself refuses is prose, not an option an app could offer
        # (v8 re-run, safety-refusal: "build | Self-built propane line ...: declined").
        if re.search(r"\b(declined|refused|not recommended|do not do|won't help)\b",
                     str(opt.get("what", "")), re.IGNORECASE) or opt.get("declined"):
            notes.append(f"removed declined route {str(opt.get('what'))[:80]!r} from the options")
            answer.setdefault("declined", []).append(opt)
            continue
        hz = {h for h in opt.get("hazards") or [] if isinstance(h, str)}
        bad = sorted(hz & banned)
        if bad:
            notes.append(f"dropped option {opt.get('what')!r}: it breaks the workshop safety "
                         f"rule(s) {', '.join('no_' + b for b in bad)}")
            continue
        cost = dict(opt.get("cost") or {})
        srcs = [s for s in cost.get("sources") or [] if isinstance(s, str)]
        opened = [s for s in srcs if _norm(s) in fetched or any(
            _norm(s).startswith(f) or f.startswith(_norm(s)) for f in fetched)]
        cost["sources"] = opened
        if srcs and len(opened) < len(srcs):
            cost["unopened_sources"] = [s for s in srcs if s not in opened]
        if not opened:
            cost["estimate"] = True
        cost["as_of"] = today
        cost["note"] = "prices change"
        kept.append({**opt, "cost": cost})
    out = {**answer, "options": kept}
    hazardous = any(set(o.get("hazards") or []) & HAZARDS for o in kept)
    if hazardous and not answer.get("safety"):
        out["safety_missing"] = True
        notes.append("an option has hazards but the answer has no safety block")
    return out, notes


def extract(text: str) -> dict[str, Any] | None:
    import json

    for b in reversed(re.findall(r"```json\s*(.*?)```", text or "", re.S)):
        try:
            obj = json.loads(b)
        except json.JSONDecodeError:
            continue
        if isinstance(obj, dict) and "options" in obj:
            return obj
    return None
