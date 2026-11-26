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
        "plasticity": {"increments": 8, "newton_iterations": [3, 5, 4],
                       "newton_final_residual": [1e-9, 3e-9, None], "newton_tol": 1e-8,
                       "inner_cg": {"tol": 1e-10, "accepted_below": 1e-8, "worst_residual": 4e-11}}}
    got = lines(res)
    assert "checked directly after 412 iterations: answers differ by 2.1e-05 at most" in got[0]
    assert "NOT VERIFIED after 501 iterations (not checked: the direct solve does not fit" in got[1]
    assert got[2] == ("plasticity: 8 increments, Newton 3-5 iterations per increment, Newton "
                      "residual at most 3.0e-09 (tol 1.0e-08)")
    assert "accepted below 1.0e-08" not in got[2]       # the inner CG's stale figure is not shown
    listed = lines({"plasticity": [{**res["plasticity"], "equation": "stress"}]})
    assert listed == ["plasticity (stress): 8 increments, Newton 3-5 iterations per increment, "
                      "Newton residual at most 3.0e-09 (tol 1.0e-08)"]
    assert lines({}) == [] and lines({"status": "ok"}) == []


def test_inexact_newton_and_uncounted_iterations() -> None:
    """engine 73003cf: per-solve tolerances for plasticity's inner CG; no false 0 iterations."""
    eq = {"equation": "stress", "method": "pyamg smoothed aggregation + CG", "tol": 1e-6,
          "tol_target": 1e-7, "final_residual_max": 4.2e-7, "inexact_newton": True,
          "worst_residual_over_tol": 0.42}
    got = lines({"resources": {"per_equation": [eq]}})[0]
    assert "iterations" not in got.split(";")[0]                      # not counted: not shown
    assert got.endswith("inexact Newton: each inner solve met its own tolerance (worst at 0.42 of it)")
    bad = lines({"resources": {"per_equation": [{**eq, "worst_residual_over_tol": 1.3}]}})[0]
    assert "AN INNER SOLVE MISSED ITS TOLERANCE (1.30 times it)" in bad


def test_real_plasticity_result() -> None:
    """The rocket-wall-plastic SHORT variant (4 increments), recorded under the heavy lock;
    anvil-19's app tests read the same file. plasticity is a list per equation, and the inner
    CG's stale accepted_below (1e-8 under inexact Newton) must not reach the text."""
    r = json.loads((F / "study.result.plastic.json").read_text())
    assert isinstance(r["plasticity"], list)
    got = lines(r)
    stress = next(x for x in got if x.startswith("stress:"))
    assert "inexact Newton: each inner solve met its own tolerance (worst at 0.10 of it)" in stress
    plast = next(x for x in got if x.startswith("plasticity (stress):"))
    assert "Newton 4-6 iterations per increment" in plast and "1.0e-08)" in plast
    assert not any("accepted below 1.0e-08" in x for x in got)


def test_topology_lines_from_a_failed_mass_search() -> None:
    """The shape f8/topo-verify writes (study.py: probes, islands, surface.decimation), kept on
    the error result of a mass search that found nothing."""
    from anvil_agent.solver_view import lines

    res = {"status": "error", "topology": [{
        "equation": "stress",
        "islands": {"pieces": 3, "dropped_pieces": 2, "dropped_elements": 41, "dropped_volume_m3": 2.1e-7},
        "surface": {"decimation": {"verified_on": "undecimated",
                                   "decimated_failed": "Invalid boundary mesh (overlapping facets)"}},
        "verified": {"limits": {"overall": "pass"}},
        "mass_search": {"label": "no volume fraction met the verified limits", "volume_fraction": None,
                        "probes": [
                            {"volume_fraction": 0.5, "counted": "fail", "reason": "limits fail (displacement)",
                             "max_von_mises_Pa": 8.1e7, "max_displacement_m": 2.6e-4},
                            {"volume_fraction": 0.75, "counted": "fail",
                             "reason": "limits pass, but not counted: area ratio 0.4 on load face",
                             "max_von_mises_Pa": 6.0e7, "max_displacement_m": 1.5e-4}]}}]}
    got = lines(res)
    assert got[0] == ("topology (stress): dropped 2 floating piece(s) touching no keep, load or support "
                      "(41 elements, 0.21 cm^3)")
    assert "undecimated surface" in got[1] and "overlapping facets" in got[1]
    assert got[3] == "topology (stress): mass search: no volume fraction met the verified limits"
    assert got[4] == "  probe 0.500: fail, limits fail (displacement) (von Mises 81 MPa, displacement 0.26 mm)"
    assert "not counted: area ratio" in got[5]
    assert lines({"topology": [{"equation": "s", "islands": {"dropped_pieces": 0}}]}) == []


def test_a_verification_refused_for_memory_names_its_budget() -> None:
    """r91 (cfaaab2): verified.error gives the exact reason and verified.budget the budget it ran under."""
    from anvil_agent.solver_view import topology_lines

    ver = {"error": "solve refused: a direct solve needs ~2.10 GiB, 1.61 GiB left",
           "limits": {"overall": "not_run"},
           "budget": {"released_before_bytes": 343932928,
                      "text": "budget 1.61 GiB = 3.00 cap - 0.43 server - 0.72 solve process - 0.25 margin"}}
    got = topology_lines({"topology": [{"equation": "el", "verified": ver}]})
    assert got == ["topology (el): VERIFICATION DID NOT RUN: solve refused: a direct solve needs ~2.10 GiB, "
                   "1.61 GiB left (budget 1.61 GiB = 3.00 cap - 0.43 server - 0.72 solve process - 0.25 margin)"]
    ver2 = {"error": "mesh failed: Invalid boundary mesh (overlapping facets)", "limits": {"overall": "not_run"},
            "budget": {"text": "budget 1.61 GiB"}}
    assert "budget" not in topology_lines({"topology": [{"equation": "el", "verified": ver2}]})[0]


def test_a_solve_run_under_the_memory_cap_says_so() -> None:
    """r92 (engine 62943fa): per_equation[].memory_gate; the study's peak_rss is in resources."""
    from anvil_agent.solver_view import lines

    g = 2 ** 30
    res = {"resources": {"peak_rss": int(2.28 * g), "per_equation": [
        {"equation": "el", "method": "direct (SuperLU)",
         "memory_gate": {"estimate_bytes": int(2.79 * g), "budget_bytes": int(2.25 * g),
                         "decision": "run under the memory cap"}},
        {"equation": "heat", "method": "direct (SuperLU)",
         "memory_gate": {"estimate_bytes": 1, "budget_bytes": 2, "decision": "run"}}]}}
    got = lines(res)
    assert got[0] == ("el: direct (SuperLU); ran under the memory cap (estimate 2.79 GiB over the "
                      "2.25 GiB budget, study peak 2.28 GiB)")
    assert got[1] == "heat: direct (SuperLU)"


def test_the_iterative_path_gate_reads_too() -> None:
    """r93 (engine 71640ef): solver_memory_gate {estimate_bytes, left_bytes, decision}."""
    from anvil_agent.solver_view import lines

    g = 2 ** 30
    res = {"resources": {"per_equation": [
        {"equation": "el", "method": "AMG-CG",
         "solver_memory_gate": {"estimate_bytes": int(1.3 * g), "left_bytes": int(1.0 * g),
                                "decision": "run under the memory cap"}}]}}
    assert lines(res) == ["el: AMG-CG; ran under the memory cap (estimate 1.30 GiB over the 1.00 GiB left)"]
