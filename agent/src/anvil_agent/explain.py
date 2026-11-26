"""agent.explain: a plain-language summary of a solved study (hobbyist review, 2026-11-24).

After an Apply that solves, the app asks for a two-sentence summary such as
"the flange hits about 430 C; cardboard chars around 230 C". The results are
read here, in code, converted to everyday units, and given to the model; it has
no tools. Every number in its text is then checked against those values (within
2 %, or a 2-significant-figure rounding): a number that matches none is flagged.
That check is a screen, not a verdict: "about 3 times" is derived, not read.
"""

from __future__ import annotations

import re
from typing import Any

_EVERYDAY = {"K": ("degC", lambda v: v - 273.15), "kg": ("g", lambda v: v * 1000),
             "m": ("mm", lambda v: v * 1000), "Pa": ("MPa", lambda v: v / 1e6),
             "m**3": ("cm3", lambda v: v * 1e6), "s": ("s", lambda v: v)}


def values(result: dict[str, Any]) -> list[tuple[str, float, str]]:
    """(name, value, unit) in everyday units from a results document."""
    out: list[tuple[str, float, str]] = []

    def add(name: str, v: Any, unit: str) -> None:
        if not isinstance(v, (int, float)):
            return
        u, f = _EVERYDAY.get(unit, (unit, lambda x: x))
        out.append((name, float(f(v)), u))

    # A series lives inside its scalar: scalars[name] = {value, unit, series: {times,
    # values}} (study.result). This read a top-level "series" until 2026-11-26, which the
    # engine never sends, so a maximum over time was never offered nor screened (its test
    # faked that shape; tests/test_real_replies.py now uses a recorded reply).
    for name, s in (result.get("scalars") or {}).items():
        if not isinstance(s, dict):
            continue
        unit = str(s.get("unit", ""))
        add(name, s.get("value"), unit)
        ser = s.get("series") if isinstance(s.get("series"), dict) else {}
        vs = [v for v in ser.get("values") or [] if isinstance(v, (int, float))]
        if vs:
            add(f"{name} (end)", vs[-1], unit)
            add(f"{name} (max)", max(vs), unit)
            add(f"{name} (min)", min(vs), unit)
    for c in result.get("checks") or []:
        if isinstance(c, dict):
            out.append((f"check {c.get('name')}: {c.get('status')}", float("nan"), ""))
    return out


def unmatched(text: str, vals: list[tuple[str, float, str]]) -> list[str]:
    nums = [v for _, v, _ in vals if v == v]
    bad = []
    for m in re.finditer(r"(?<![\w.])-?\d{1,3}(?:,\d{3})+(?![\d])|(?<![\w.])-?\d+(?:[.,]\d+)?",
                         text):
        tok = m.group(0)
        # "1,160 W" is a thousands separator, "1,5" a decimal comma.
        x = float(tok.replace(",", "") if re.fullmatch(r"-?\d{1,3}(?:,\d{3})+", tok)
                  else tok.replace(",", "."))
        if abs(x) < 10 and "." not in tok and "," not in tok:
            continue  # small integers: counts, "2 sentences", "3 times"
        if not any(abs(x - v) <= 0.02 * max(abs(v), 1e-9) or float(f"{v:.2g}") == x
                   or round(v) == x for v in nums):
            bad.append(tok)
    return bad


PROMPT = """You explain a finished simulation to the person who ran it. AT MOST TWO
short sentences (a live run wrote three: keep it to two), everyday words, no variable names, no equations. Say the
answer to their question, the main number with its unit, and the one thing that
matters most (a failing check, a temperature limit, a weak point). Use ONLY the
numbers listed below; round them sensibly. If a check failed, say the result is
not trustworthy and why. No tools: everything you need is here."""


def build_prompt(study: dict[str, Any], result: dict[str, Any], audience: str | None) -> str:
    lines = [f"Question: {study.get('question') or study.get('id')}",
             f"Status: {result.get('status')}", "Results:"]
    for name, v, u in values(result):
        lines.append(f"- {name}" if v != v else f"- {name}: {v:.4g} {u}")
    if audience == "engineer":
        lines.append("The reader is an engineer: technical words are fine, still two sentences.")
    return "\n".join(lines)
