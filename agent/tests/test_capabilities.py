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


def test_print_blocks_reads_the_engines_shape(capsys) -> None:  # type: ignore[no-untyped-def]
    """f8/topo-example's engine.study_kinds "blocks": a top-level doc string beside the blocks."""
    from anvil_agent.cli import _print_blocks

    _print_blocks({"doc": "A block on an elasticity pde.",
                   "topology": {"doc": "SIMP.", "keys": {"filter_radius": "the minimum member size"},
                                "limits": ["One load case per study."],
                                "example": "examples/bracket: studies/bracket-topology.json"}})
    out = capsys.readouterr().out
    assert "A block on an elasticity pde." in out and "  topology: SIMP." in out
    assert "filter_radius: the minimum member size" in out and "limit: One load case" in out
    assert "examples/bracket" in out
    _print_blocks(None)                              # an older engine: the contract's own list
    assert "topology: Generative design" in capsys.readouterr().out
