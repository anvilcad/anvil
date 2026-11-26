"""Ask's contract copy warns under sections not available here (trial2: r81 quoted as working)."""
from __future__ import annotations

from anvil_agent.contract_status import annotate, reported_revisions, revision, warning

DOC = """## 37. Workshop
Status (r81): agreed, partly shipped. BOM totals: shipped in agent 8b7cc19. Price
validation: NOT shipped.
## 50. max/min
Status (r80): shipped in engine 469e5c0.
## 40. Links
Status (r53): shipped in engine 76c6516 and anvil-circuits 3e2afe7 (circuitsd link.plan).
### 51.11 Motion
Status (r82): shipped in anvil-motion, per item below.
## 99. Future
Status (r90): agreed, not shipped.
"""


def test_status_words_alone() -> None:
    out = annotate(DOC, {})
    assert "ONLY PARTLY AVAILABLE (r81)" in out and "NOT AVAILABLE (r90 is agreed" in out
    assert out.count("**") == 4                     # two warnings, nothing on shipped sections


def test_an_older_connected_service() -> None:
    rep = reported_revisions({"contract": "r79"}, {"contract": "r82"}, {"contract": "r53"})
    out = annotate(DOC, rep)
    assert "NOT IN THE CONNECTED ENGINE (R79): this is r80" in out
    assert "CONNECTED MOTION" not in out and "CONNECTED CIRCUITS" not in out
    rep = reported_revisions({"contract": "r80"}, None, {"contract": "r52"})
    assert "NOT IN THE CONNECTED CIRCUITS (R52): this is r53" in annotate(DOC, rep)


def test_unreported_or_meaningless_revisions_are_not_compared() -> None:
    assert revision(0) is None and revision("0") is None and revision(None) is None
    assert revision("r80") == 80 and revision("v0 r80") == 80
    rep = reported_revisions({"contract_version": 0}, {"contract": 0}, None)
    assert rep == {"engine": None, "motion": None, "circuits": None}
    assert warning("Status (r80): shipped in engine 469e5c0.", rep) is None


def test_a_wrapped_status_is_read_whole() -> None:
    w = next(ln for ln in annotate(DOC, {}).splitlines() if ln.startswith("**ONLY"))
    assert "Price validation: NOT shipped." in w


def test_annotated_contract_with_nothing_reachable(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    from anvil_agent import ask, circuits, motion

    monkeypatch.setattr(motion, "available", lambda timeout=0.3: False)
    monkeypatch.setattr(circuits, "available", lambda timeout=0.3: False)
    monkeypatch.setattr(ask, "contract_text", lambda: DOC)   # not the live contract's state
    text = ask.annotated_contract("ws://127.0.0.1:1")   # no engine there
    assert "NOT AVAILABLE (r90 is agreed" in text          # the status words still count
    assert "CONNECTED ENGINE" not in text                  # nothing reported, nothing compared
