"""Checks on a research row before materials.put, from the M2 review (anvil-f8, 2026-11-26).

What research got wrong when it seeded the FDM plastics, and the rule each
check enforces:

- It recorded Polymaker PolyMide CoPA as "pa12-fdm", although the sheet's own
  grade field says "NOT PA12". Rule: a solid row quotes the sheet's grade or
  product name in conditions.grade, and a polymer family the id names (pa12,
  petg, ...) must be the one that name states.
- It filed a TPU95-HF value under the TPU95 record. Rule: every row of a
  material comes from the same grade. A second source for the same material is
  fine, but it is explicit: conditions.same_grade_because says why.
- It stored a stated 1.20-1.24 g/cm3 range as two rho rows. Rule: a range is
  <prop>_low and <prop>_high, plus <prop> as their midpoint labelled as derived:
  conditions.basis = "midpoint of the stated 1.20-1.24 range (derived)", the
  form anvil-f8's seed uses (conditions.derived is accepted too). Two values for one property from one
  document need conditions that say what differs.

These are screens on what the agent wrote down, not proof it read the sheet
right; anvil-f8's hand check (14 of 14) is the kind of review they do not replace.
"""

from __future__ import annotations

import re
from typing import Any

from .sources import first_url, norm

# Polymer families an id can name. Checked against the grade text with spaces and
# punctuation between letters and digits removed ("PA 12" -> "pa12").
FAMILIES = ("pa6", "pa66", "pa11", "pa12", "pla", "petg", "pet", "abs", "asa", "pc", "tpu",
            "tpe", "pei", "peek", "pekk", "pp", "pe", "hdpe", "ldpe", "pom", "pva", "hips",
            "pmma", "pps", "pvdf", "ptfe")
# Keys that describe one measurement, not which material or case it is.
_NOT_CASE = {"scatter", "note", "notes", "description", "source", "page", "table"}


def _squash(text: str) -> str:
    t = str(text).lower()
    t = re.sub(r"(?<=[a-z])[\s\-_]+(?=\d)", "", t)  # "pa 12", "pa-12" -> "pa12"
    return t


def _words(text: str) -> set[str]:
    return set(re.findall(r"[a-z0-9]+", _squash(text)))


def grade_name(grade: str) -> str:
    """The product/grade name itself: the text before any parenthesis or comma."""
    head = re.split(r"[(,;]", str(grade), maxsplit=1)[0]
    return " ".join(_squash(head).split())


def _names(tok: str, words: set[str]) -> bool:
    """Does a word state this family? "TPU95" states tpu; "PA66" does not state pa6."""
    for w in words:
        if w == tok:
            return True
        if w.startswith(tok):
            nxt = w[len(tok)]
            if tok[-1].isdigit() and not nxt.isdigit():
                return True
            if tok[-1].isalpha() and nxt.isdigit():
                return True
    return False


def family_problem(material_id: str, grade: str) -> str | None:
    words = _words(grade)
    for tok in str(material_id).lower().split("-"):
        if tok not in FAMILIES:
            continue
        if re.search(rf"\bnot\s+{tok}\b", _squash(grade)):
            return (f"the id says {tok.upper()} but the sheet's own grade text says "
                    f"\"NOT {tok.upper()}\" ({grade!r}): name the record for what the sheet "
                    "says it is")
        # "PA6/66" names pa66 too.
        if not _names(tok, words) and not (tok == "pa66" and re.search(r"pa6\s*/\s*6?6", _squash(grade))):
            return (f"the id names {tok.upper()} but the sheet's grade {grade!r} does not: "
                    "use the family the sheet states, quoted in conditions.grade")
    return None


def check(record: dict[str, Any], existing: list[dict[str, Any]]) -> str | None:
    """A refusal message for this row, or None. `existing` are the material's rows."""
    cond = record.get("conditions") or {}
    if not isinstance(cond, dict):
        return "conditions must be an object"
    prop = str(record.get("property", ""))
    grade = str(cond.get("grade") or "").strip()
    if record.get("kind", "solid") == "solid" and not grade:
        return ("quote the document's own grade or product name in conditions.grade "
                "(e.g. \"Polymaker PolyMide CoPA, TDS V5.4\"): it is how a reader checks the "
                "record is the material the id says")
    if grade:
        bad = family_problem(str(record.get("material_id", "")), grade)
        if bad:
            return bad
        others = {grade_name(str((r.get("conditions") or {}).get("grade") or ""))
                  for r in existing} - {""}
        if others and grade_name(grade) not in others and not cond.get("same_grade_because"):
            return (f"this material's rows come from {sorted(others)}; {grade_name(grade)!r} "
                    "is another grade. Give it its own material id, or, if it really is the "
                    "same material, say why in conditions.same_grade_because")
    if _derived(cond):
        return _midpoint_problem(record, existing)
    url = norm(first_url(str(record.get("source", ""))) or "")
    case = {k: v for k, v in cond.items() if k not in _NOT_CASE}
    for r in existing:
        if str(r.get("property")) != prop:
            continue
        r_url = norm(first_url(str(r.get("source", ""))) or "")
        r_case = {k: v for k, v in (r.get("conditions") or {}).items() if k not in _NOT_CASE}
        if url and r_url == url and r_case == case and r.get("value") != record.get("value"):
            return (f"{prop} already has {r.get('value')} {r.get('unit', '')} from this "
                    f"document under the same conditions. A stated range is {prop}_low and "
                    f"{prop}_high, plus {prop} as their midpoint with conditions.basis = "
                    "\"midpoint of the stated A-B range (derived)\"; two cases need conditions "
                    "that say "
                    "what differs")
    return None


def _derived(cond: dict[str, Any]) -> str | None:
    if cond.get("derived"):
        return str(cond["derived"])
    basis = str(cond.get("basis") or "")
    return basis if "derived" in basis.lower() else None


def _midpoint_problem(record: dict[str, Any], existing: list[dict[str, Any]]) -> str | None:
    prop = str(record.get("property", ""))
    if "midpoint" not in str(_derived(record["conditions"])).lower():
        return ("the only derived row research records is a range's midpoint "
                "(conditions.basis = \"midpoint of the stated A-B range (derived)\"); other arithmetic goes in not_found")
    lo = [r for r in existing if r.get("property") == f"{prop}_low"]
    hi = [r for r in existing if r.get("property") == f"{prop}_high"]
    if not lo or not hi:
        return f"record {prop}_low and {prop}_high first, then their midpoint {prop}"
    try:
        want = (float(lo[-1]["value"]) + float(hi[-1]["value"])) / 2
        got = float(record.get("value"))  # type: ignore[arg-type]
    except (TypeError, ValueError, KeyError):
        return "the midpoint and its range must be numbers"
    if abs(got - want) > 1e-9 * max(1.0, abs(want)):
        return f"the midpoint of {lo[-1]['value']} and {hi[-1]['value']} is {want:g}, not {got:g}"
    return None
