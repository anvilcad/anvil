from __future__ import annotations

from anvil_agent.research_checks import check, family_problem, grade_name

SHEET = "https://wiki.polymaker.com/tds/polyflex-tpu95"
COPA = "Polymaker PolyMide CoPA (PA6/PA66 copolymer, NOT PA12), TDS V5.4"


def row(**kw: object) -> dict:
    base = {"material_id": "tpu-95a-fdm", "kind": "solid", "property": "E", "value": 33.6,
            "unit": "MPa", "conditions": {"grade": "Polymaker PolyFlex TPU95 (TDS V5.4)"},
            "source": f"{SHEET} (Mechanical Properties)"}
    return {**base, **kw}


# The three M2 mistakes (anvil-f8, 2026-11-26), as research wrote them: each is refused.

def test_copa_recorded_as_pa12_is_refused() -> None:
    msg = check(row(material_id="pa12-fdm", conditions={"grade": COPA}), [])
    assert msg and "NOT PA12" in msg
    assert check(row(material_id="pa-copa-fdm", conditions={"grade": COPA}), []) is None
    assert family_problem("pa66-fdm", "PolyMide CoPA (PA6/66)") is None


def test_other_grade_under_the_same_record_is_refused() -> None:
    have = [row()]
    hf = row(property="elongation_break", value=495.8,
             conditions={"grade": "Polymaker PolyFlex TPU95-HF (high-flow variant, Shore 95A)"})
    msg = check(hf, have)
    assert msg and "another grade" in msg and "tpu95-hf" in msg
    # The same grade from a second page of the same sheet is fine...
    assert check(row(property="sigma_uts", value=29.0), have) is None
    # ...and a second source for the same material passes when it says why.
    ok = row(property="rho", value=1.21, conditions={
        "grade": "TPU95 (distributor sheet)", "same_grade_because": "same product code PF01001"})
    assert check(ok, have) is None


def test_range_stored_as_two_rows_is_refused_and_midpoint_checked() -> None:
    lo = row(property="rho", value=1.20, unit="g/cm**3", conditions={"grade": "PolyFlex TPU95"})
    msg = check({**lo, "value": 1.24}, [lo])
    assert msg and "rho_low" in msg and "rho_high" in msg
    rng = [row(property="rho_low", value=1.20, conditions={"grade": "PolyFlex TPU95"}),
           row(property="rho_high", value=1.24, conditions={"grade": "PolyFlex TPU95"})]
    mid = {"grade": "PolyFlex TPU95", "basis": "midpoint of the stated 1.20-1.24 range (derived)"}
    assert check(row(property="rho", value=1.22, conditions=mid), rng) is None
    bad = check(row(property="rho", value=1.23, conditions=mid), rng)
    assert bad and "is 1.22, not 1.23" in bad
    assert "first" in str(check(row(property="rho", value=1.22, conditions=mid), []))
    other = {"grade": "PolyFlex TPU95", "derived": "E from G and nu"}
    assert "not_found" in str(check(row(property="E", value=1.0, conditions=other), []))


def test_two_cases_from_one_sheet_pass_when_conditions_differ() -> None:
    xy = row(conditions={"grade": "PolyFlex TPU95", "orientation": "X-Y"})
    z = row(value=21.0, conditions={"grade": "PolyFlex TPU95", "orientation": "Z"})
    assert check(z, [xy]) is None
    # Scatter is part of one measurement, not a different case.
    same = row(value=21.0, conditions={"grade": "PolyFlex TPU95", "orientation": "X-Y",
                                       "scatter": "+/- 1"})
    assert check(same, [xy]) is not None


def test_grade_required_for_solids_only() -> None:
    assert "conditions.grade" in str(check(row(conditions={}), []))
    air = {"material_id": "air", "kind": "fluid", "property": "mu", "value": 1.8e-5,
           "unit": "Pa*s", "conditions": {"T": "300 K"}, "source": "https://webbook.nist.gov/x"}
    assert check(air, []) is None


def test_grade_name_is_the_product_not_the_notes() -> None:
    assert grade_name("Polymaker PolyFlex TPU95 (TDS V5.4)") == "polymaker polyflex tpu95"
    assert grade_name("PA 12, Shore D") == "pa12"


def test_family_match_reads_model_numbers() -> None:
    assert family_problem("tpu-95a-fdm", "Polymaker PolyFlex TPU95 (TDS V5.4)") is None
    assert family_problem("pa6-fdm", "Nylon PA66 sheet")       # PA66 is not PA6
    assert family_problem("pet-fdm", "PETG filament")          # PETG is not PET
    assert family_problem("pa12-fdm", "PA 12 powder, SLS") is None
