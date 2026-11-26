"""anvil's own capabilities, generated from CONTRACT.md (trial2: advise recommended CalculiX and
Fusion for topology optimisation, which anvil has had since r52)."""
from __future__ import annotations

from anvil_agent.capabilities import blocks, index


def test_index_lists_shipped_sections_and_marks_unshipped() -> None:
    idx = index()
    assert "39. Generative design: topology optimisation" in idx
    assert "25. Eigenproblems" in idx and "45. study.eval" in idx
    assert "time_convergence" not in idx                     # marked not-agent: left out
    doc = """## 90. Shipped thing (CR-1)
Status (r90): shipped in engine abc.
## 91. Future thing
Status (r91): agreed, not shipped.
## 92. Half thing
Status (r92): agreed, partly shipped. Engine half: x.
"""
    got = index(doc).splitlines()
    assert got == ["- 90. Shipped thing", "- 91. Future thing [planned, not in this engine]",
                   "- 92. Half thing [only partly in this engine]"]


def test_blocks_come_from_the_contracts_examples() -> None:
    names = {b["name"]: b for b in blocks()}
    assert set(names) >= {"plasticity", "topology"}
    assert names["topology"]["title"] == "Generative design: topology optimisation"


def test_advise_prompt_carries_the_index() -> None:
    from anvil_agent.ask import prompt

    assert "{capabilities}" in prompt("advise.md")
    assert "topology" in prompt("advise.md") and "topology" in prompt("ask.md")
