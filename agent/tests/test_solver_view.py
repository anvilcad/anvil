"""Convergence lines (engine 05d8d9a: accepted tol, final residual, direct checks, plasticity)."""
from __future__ import annotations

import json
from pathlib import Path

from anvil_agent.solver_view import lines

F = Path(__file__).parent / "fixtures" / "replies"


def test_real_fea_result() -> None:
    got = lines(json.loads((F / "study.result.fea.json").read_text()))
    assert got[0] == "heat: direct (SuperLU)"
    assert got[1].startswith("stress: pyamg smoothed aggregation + CG, ")
    assert "accepted below 1.0e-07, target 1.0e-10" in got[1]


def test_direct_checks_and_plasticity_shapes() -> None:
    """Shapes as engine/src/anvil_engine/solver.py and fem.py build them (05d8d9a)."""
    res = {"resources": {"per_equation": [
        {"equation": "stress", "method": "pyamg smoothed aggregation + CG", "tol": 1e-7,
         "tol_target": 1e-10, "max_iterations": 412, "final_residual_max": 6.3e-8,
         "direct_checks": [{"iterations": 412, "residual": 6.3e-8, "max_rel_difference": 2.1e-5}]},
        {"equation": "shell", "method": "pyamg smoothed aggregation + CG", "tol": 1e-7,
         "tol_target": 1e-10, "max_iterations": 501, "final_residual_max": 9.0e-8,
         "direct_checks": [{"iterations": 501, "residual": 9.0e-8, "max_rel_difference": None,
                            "note": "not checked: the direct solve does not fit the memory budget"}]}]},
        "plasticity": {"increments": 8, "newton_final_residual": [1e-9, 3e-9, None], "newton_tol": 1e-8,
                       "inner_cg": {"tol": 1e-10, "accepted_below": 1e-8, "worst_residual": 4e-11}}}
    got = lines(res)
    assert "checked directly after 412 iterations: answers differ by 2.1e-05 at most" in got[0]
    assert "NOT VERIFIED after 501 iterations (not checked: the direct solve does not fit" in got[1]
    assert got[2] == ("plasticity: 8 increments, Newton residual at most 3.0e-09 (tol 1.0e-08), "
                      "inner CG worst 4.0e-11 (accepted below 1.0e-08)")
    assert lines({}) == [] and lines({"status": "ok"}) == []
