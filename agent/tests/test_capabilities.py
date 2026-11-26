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
## 93. Shipped with extras
Status (r93): shipped in engine 76c6516 (stages 1-3). Not shipped: several load cases.
"""
    got = index(doc).splitlines()
    assert got == ["- 90. Shipped thing", "- 91. Future thing [planned, not in this engine]",
                   "- 92. Half thing [only partly in this engine]", "- 93. Shipped with extras [only partly in this engine; not yet: several load cases]"]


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


SECTION_39 = ("Status (r52): shipped in engine 76c6516 (stages 1-3: SIMP, filter, OC, crisp projection, "
              "surface, mesh_solid, verification, mass bisection; r52, r59) and 2172021 (scaled-AMG CG for "
              "large designs). Not shipped: several load cases, keep-outs from other parts or STL, "
              "stress-constrained minimum mass.")


def test_the_real_section_39_line_and_the_other_two_forms() -> None:
    """manager-18: agreed = planned; shipped + "not shipped:" = partly, with the clause; shipped = shipped."""
    from anvil_agent.contract_status import warning

    w = warning(SECTION_39, {})
    assert w is not None and w.startswith("ONLY PARTLY AVAILABLE (r52): not yet: several load cases")
    assert "stress-constrained minimum mass" in w
    got = index("## 39. Generative design: topology optimisation (CR-x)\n" + SECTION_39 + "\n")
    assert got == ("- 39. Generative design: topology optimisation [only partly in this engine; not yet: "
                   "several load cases, keep-outs from other parts or STL, stress-constrained minimum mass]")
    assert warning("Status (r52): agreed, not shipped.", {}).startswith("NOT AVAILABLE")
    assert warning("Status (r52): shipped in engine 76c6516.", {}) is None


def test_section_39_as_the_contract_has_it() -> None:
    """The real, wrapped status paragraph (r85): the clause is on its third line, and the
    paragraph goes on past it."""
    got = [ln for ln in index().splitlines() if ln.startswith("- 39.")]
    assert got == ["- 39. Generative design: topology optimisation [only partly in this engine; not yet: "
                   "several load cases, keep-outs from other parts or STL, stress-constrained minimum mass]"]
    from anvil_agent.ask import contract_text
    from anvil_agent.contract_status import annotate

    ann = annotate(contract_text(), {})
    sec = ann[ann.index("## 39."):]
    w = next(ln for ln in sec.splitlines() if ln.startswith("**ONLY PARTLY"))
    assert "not yet: several load cases" in w and "Worked example" not in w
