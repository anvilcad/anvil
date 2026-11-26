from __future__ import annotations

import pytest

from anvil_agent.result_view import OutputError, evaluate, line, summarize_result

RES = {"status": "ok", "scalars": {
    "F_shin": {"value": 10.0, "unit": "N",
               "series": {"times": [0.0, 0.001, 0.002, 0.003], "values": [0.0, -250.0, 1200.0, 10.0]}},
    "m": {"value": 2.5, "unit": "kg"},
    "u": {"value": 1.0, "unit": "mm", "series": {"increments": [1, 2], "values": [0.5, 1.0]}}}}


def test_summary_replaces_arrays_with_stats() -> None:
    s = summarize_result(RES)["scalars"]
    f = s["F_shin"]["series"]
    assert "values" not in f and f["points"] == 4
    assert (f["max"], f["t_max"], f["min"], f["t_min"]) == (1200.0, 0.002, -250.0, 0.001)
    assert (f["initial"], f["final"]) == (0.0, 10.0)
    assert s["m"] == RES["scalars"]["m"]
    assert s["u"]["series"]["increment_max"] == 2


def test_output_expressions() -> None:
    assert line(evaluate("max(F_shin)", RES)) == "max(F_shin) = 1200 N at t = 0.002 s"
    assert evaluate("maxabs(F_shin)", RES)["value"] == 1200.0
    assert evaluate("min_t(F_shin)", RES) == {"expr": "min_t(F_shin)", "value": 0.001, "unit": "s"}
    assert evaluate("F_shin", RES)["value"] == 10.0          # bare name = final
    assert evaluate("max(m)", RES)["value"] == 2.5           # a single value is its own max
    assert line(evaluate("max(u)", RES)) == "max(u) = 1 mm at increment = 2"


@pytest.mark.parametrize("expr,msg", [("peak(F_shin)", "no function 'peak'"),
                                      ("max(F)", "this result has F_shin, m, u"),
                                      ("max_t(m)", "has one value"),
                                      ("max(F_shin) + 1", "write NAME or FUNC(NAME)")])
def test_output_errors_say_what_to_write(expr: str, msg: str) -> None:
    with pytest.raises(OutputError, match=msg.replace("(", r"\(").replace(")", r"\)")):
        evaluate(expr, RES)


def test_motion_series_names_with_parentheses() -> None:
    res = {"scalars": {"omega(arm~block)": {"value": 0.0, "unit": "rad/s", "series": {
        "times": [0.0, 0.5, 1.0], "values": [0.0, 1.58, 0.0]}}}}
    assert evaluate("max(omega(arm~block))", res)["value"] == 1.58
    assert evaluate("omega(arm~block)", res)["value"] == 0.0
