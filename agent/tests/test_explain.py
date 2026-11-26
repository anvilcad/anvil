from anvil_agent.explain import build_prompt, unmatched, values

# The engine's study.result shape: a series lives inside its scalar.
RES = {"status": "solved",
       "scalars": {"T_flange": {"value": 703.15, "unit": "K"}, "m": {"value": 0.02991, "unit": "kg"},
                   "T_bore": {"value": 1100.0, "unit": "K", "series": {
                       "times": [0.0, 1.0, 2.0], "values": [293.15, 900.0, 1100.0]}}},
       "checks": [{"name": "energy_balance", "status": "pass"}]}


def test_values_are_everyday_units() -> None:
    v = {n: (round(x, 2), u) for n, x, u in values(RES) if x == x}
    assert v["T_flange"] == (430.0, "degC") and v["m"] == (29.91, "g")
    assert v["T_bore (max)"] == (826.85, "degC")
    assert "energy_balance: pass" in build_prompt({"question": "q"}, RES, None)


def test_unmatched_numbers_are_flagged() -> None:
    vals = values(RES)
    assert unmatched("The flange hits about 430 C and the part weighs 29.9 g, 3 times over.",
                     vals) == []
    assert unmatched("The flange hits 512 C.", vals) == ["512"]


def test_thousands_separator() -> None:
    vals = [("P", 1160.0, "W")]
    assert unmatched("a flame of about 1,160 W", vals) == []
    assert unmatched("a flame of about 1,950 W", vals) == ["1,950"]
