"""What anvil itself can do, generated from CONTRACT.md, for the agents that would otherwise
recommend outside tools.

trial2 (2026-11-26): asked for organic, topology-optimised parts, `anvil advise` recommended
BESO + CalculiX or Fusion, although the engine has had SIMP topology optimisation since r52
(section 39). advise never saw the contract, and nothing listed what anvil does. This index
is built from the contract's own section titles, so a new section cannot be missed again:
each shipped section is one line, and a section not (fully) available says so in its
status words.
"""

from __future__ import annotations

import re

from .ask import NOT_AGENT, contract_text
from .contract_status import warning


def index(text: str | None = None) -> str:
    text = text if text is not None else contract_text()
    rows = []
    for part in re.split(r"(?m)^(?=## \d+\.)", text):
        m = re.match(r"## (\d+)\. ([^\n]+)", part)
        if not m:
            continue
        lines = part.splitlines()
        if len(lines) > 1 and lines[1].strip() == NOT_AGENT:
            continue
        title = re.sub(r"\s*\((?:CR|r)[^)]*\)\s*$", "", m.group(2)).strip()
        title = re.sub(r"\s*\([^)]*20\d\d-\d\d-\d\d[^)]*\)\s*$", "", title).strip()
        st = re.search(r"^Status \(r\d+[^)]*\): [^\n]+", part, re.MULTILINE)
        # the same rule as Ask's contract warnings, so the two never disagree; a shipped status
        # that lists unshipped extras ("shipped in engine X ... Not shipped: several load
        # cases") stays shipped (anvil-f8's section 39 status, 2026-11-26)
        w = warning(st.group(0), {}) if st else None
        note = ""
        if w and w.startswith("NOT AVAILABLE"):
            note = " [planned, not in this engine]"   # manager-18: never promise it
        elif w and w.startswith("ONLY PARTLY"):
            yet = re.search(r"not yet: (.*?) Present only", w)
            note = (f" [only partly in this engine; not yet: {yet.group(1).rstrip('.')}]" if yet
                    else " [only partly in this engine]")
        rows.append(f"- {m.group(1)}. {title}{note}")
    return "\n".join(rows)


def blocks(text: str | None = None) -> list[dict[str, str]]:
    """Blocks on an elasticity equation, found in the contract's own examples: a key whose object
    starts with "stress" (plasticity, topology, and any later one). Until the engine lists them
    itself (a "blocks" key in engine.study_kinds), `anvil study kinds` prints these."""
    text = text if text is not None else contract_text()
    out, seen = [], set()
    for part in re.split(r"(?m)^(?=## \d+\.)", text):
        m = re.match(r"## (\d+)\. ([^\n]+)", part)
        if not m:
            continue
        for name in re.findall(r'"(\w+)": \{"stress":', part):
            if name in seen:
                continue
            seen.add(name)
            body = part.split("\n", 1)[1].strip()
            first = re.split(r"(?<=\.)\s", " ".join(body.split("\n\n")[0].split()), maxsplit=1)[0]
            title = re.sub(r"\s*\((?:CR|r)[^)]*\)\s*$", "", m.group(2)).strip()
            out.append({"name": name, "title": title, "doc": first})
    return out
