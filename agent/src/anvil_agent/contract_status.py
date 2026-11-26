"""The agents' contract copy says which sections are not available to them yet.

trial2 (2026-11-26): Ask quoted contract r81's prices as working, and its own example
failed on the installed engine: r81 was agreed, its engine half not shipped. Since
then every revision and the sections it changes carry a status line (CONTRACT.md
preamble): "Status (rN): agreed, not shipped" / "partly shipped ..." / "shipped in
<component> <rev>". Before the contract goes into an agent's system prompt, each
section that is not available here gets a warning line under its status:

- not shipped, or partly shipped: in words, from the status line;
- shipped, but a connected service reports an older contract revision in its hello
  (engine.hello / motion.hello / circuits.hello "contract": "rM"): "agreed in rN, not
  in your installed <service> (rM)".

A service that reports no revision is not compared (older builds): only the status
words count for it.
"""

from __future__ import annotations

import re
from typing import Any

_STATUS = re.compile(r"^Status \(r(\d+)[a-z]?(?:[^)]*)\): (.*)$")
# Components named in status lines -> the service whose hello reports a revision.
_SERVICE = {"engine": "engine", "motion": "motion", "anvil-motion": "motion",
            "anvil-circuits": "circuits"}


def revision(v: Any) -> int | None:
    """'r80' / 'v0 r80' -> 80; anything else -> None (not reported). A bare number is not a
    revision: circuitsd's old hello sent "contract": 0, which meant nothing."""
    m = re.fullmatch(r"(?:v0 )?r(\d+)", str(v or "").strip())
    return int(m.group(1)) if m else None


def _services_in(status: str) -> set[str]:
    words = re.findall(r"[a-z-]+", status.lower())
    return {_SERVICE[w] for w in words if w in _SERVICE}


def warning(status_line: str, reported: dict[str, int | None]) -> str | None:
    m = _STATUS.match(status_line.strip())
    if not m:
        return None
    rev, text = int(m.group(1)), m.group(2)
    low = text.lower()
    # "shipped in ... Not shipped: X" (section 39, anvil-f8 2026-11-26) is partly shipped, and
    # the unshipped clause is carried along so nobody promises it (manager-18: a multi-load-case
    # topology run would be trial2's mistake again)
    if low.startswith("shipped") and (cut := re.search(r"not shipped:\s*", text, re.IGNORECASE)):
        # only the clause's own sentence: the status paragraph goes on ("Worked example: ...")
        rest = re.split(r"(?<=\.)\s", text[cut.end():].strip(), maxsplit=1)[0]
        return (f"ONLY PARTLY AVAILABLE (r{rev}): not yet: {rest} Present only the rest as "
                "working; say these are planned.")
    if low.startswith("agreed, not shipped") or "not shipped" in low and "shipped in" not in low:
        return (f"NOT AVAILABLE (r{rev} is agreed, not shipped): do not present this as "
                "working or give its example as something to run; say it is planned.")
    if "partly shipped" in low:
        return (f"ONLY PARTLY AVAILABLE (r{rev}): {text} Present only the shipped part as "
                "working; say the rest is planned.")
    behind = sorted(f"{svc} (r{got})" for svc in _services_in(text)
                    if (got := reported.get(svc)) is not None and got < rev)
    if behind:
        return (f"NOT IN THE CONNECTED {', '.join(behind).upper()}: this is r{rev}; the "
                "installed service is older. Do not present it as working; say it needs "
                "an update.")
    return None


def status_paragraph(lines: list[str], i: int) -> tuple[str, int]:
    """The status line at lines[i] joined with its wrapped continuation; returns it and the
    index of its last line. It runs to the next blank line, heading, status, table or list."""
    para = [lines[i].strip()]
    while i + 1 < len(lines) and lines[i + 1].strip() and not lines[i + 1].startswith(
            ("#", "Status (", "|", "- ")):
        i += 1
        para.append(lines[i].strip())
    return " ".join(para), i


def annotate(text: str, reported: dict[str, int | None] | None = None) -> str:
    """A status line may wrap: its paragraph runs to the next blank line, heading or status."""
    reported = reported or {}
    lines = text.splitlines(keepends=True)
    out: list[str] = []
    i = 0
    while i < len(lines):
        ln = lines[i]
        out.append(ln)
        if _STATUS.match(ln.strip()):
            para, end = status_paragraph(lines, i)
            out.extend(lines[i + 1:end + 1])
            i = end
            w = warning(para, reported)
            if w:
                out.append(f"**{w}**\n")
        i += 1
    return "".join(out)


def reported_revisions(engine_hello: Any = None, motion_hello: Any = None,
                       circuits_hello: Any = None) -> dict[str, int | None]:
    def rev(h: Any) -> int | None:
        return revision(h.get("contract")) if isinstance(h, dict) else None

    return {"engine": rev(engine_hello), "motion": rev(motion_hello),
            "circuits": rev(circuits_hello)}
