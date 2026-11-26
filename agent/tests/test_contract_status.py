"""CONTRACT.md status lines (manager-18, 2026-11-26): a user could not tell documented from
shipped. Every revision entry from r70 on says whether, and where, it shipped."""
from __future__ import annotations

import re
from pathlib import Path

CONTRACT = Path(__file__).resolve().parents[2] / "docs" / "CONTRACT.md"


def test_every_revision_from_r70_has_a_status() -> None:
    missing = []
    for ln in CONTRACT.read_text().splitlines():
        m = re.match(r"^- v0 r(\d+)a? \(", ln)
        if m and int(m.group(1)) >= 70 and not re.search(
                r"Status: (shipped in |agreed, (not shipped|partly shipped))", ln):
            missing.append(ln[:40])
    assert not missing, f"revision entries without a status line: {missing}"
