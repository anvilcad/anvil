"""Memory budget (contract 23.1): switch to AMG, refuse with a size that fits, cap a runaway."""

import json
import os

import pytest

from helpers import box_project, run
from anvil_engine.expr import StudyError
from anvil_engine.study import StudyRun

SLAB = {"id": "slab", "quantities": [{"name": "T", "kind": "field", "unit": "K", "region": "bar"},
                                     {"name": "Q", "kind": "scalar", "unit": "W"}],
        "parameters": {"T_hot": "373 K", "T_cold": "293 K"},
        "equations": [{"id": "heat", "kind": "pde", "region": "bar", "expr": "0 = div(k*grad(T))"},
                      {"id": "q", "kind": "algebraic", "expr": "Q = flux(T, bar.bottom)"}],
        "boundary_conditions": [{"equation": "heat", "on": "bar.bottom", "type": "dirichlet", "expr": "T_hot"},
                                {"equation": "heat", "on": "bar.top", "type": "dirichlet", "expr": "T_cold"}],
        "solver": {"mesh_size": "0.8 mm"}}


@pytest.fixture
def budget(monkeypatch):
    def set_(v):
        monkeypatch.setenv("ANVIL_MEM_BUDGET", v)
    return set_


def test_switches_to_amg_under_a_small_budget(tmp_path, budget):
    # 400M, not 300M: the whole-solve peak model (calibrated never below a measured peak) puts this mesh at
    # ~0.34 GiB, so a 300M budget refuses it before meshing although it peaks under 300 MB; direct still
    # does not fit 400M, so the switch to AMG is what is tested
    budget("400M")
    r, res = run(box_project(tmp_path), json.loads(json.dumps(SLAB)))
    rs = res["resources"]
    print("\n[budget_amg]", json.dumps({k: v for k, v in rs.items() if k != "per_equation"}), rs["per_equation"])
    assert rs["dofs"] > 15000
    assert "pyamg" in rs["method"]
    assert abs(res["scalars"]["Q"]["value"] - 1.296) / 1.296 < 1e-6  # still the right answer
    assert rs["peak_rss_over_start"] < 300 * 2 ** 20


def test_refuses_and_names_a_mesh_that_fits(tmp_path, budget):
    budget("8M")
    with pytest.raises(StudyError) as ei:
        run(box_project(tmp_path), json.loads(json.dumps(SLAB)))
    assert ei.value.kind == "budget" and "mesh_size of" in str(ei.value), str(ei.value)
    print("\n[budget_refuse]", ei.value)


def test_child_process_cap_stops_a_runaway(tmp_path, budget, monkeypatch):
    """Force a direct solve far over budget inside the capped child: it must be
    stopped and reported as budget, not swap."""
    from anvil_engine.isolate import solve_in_child
    budget("250M")
    monkeypatch.setenv("ANVIL_SOLVER", "direct")
    p = box_project(tmp_path)
    s = json.loads(json.dumps(SLAB))
    s["solver"]["mesh_size"] = "0.8 mm"  # meshing fits; a forced direct LU (~0.6 GB est.) does not
    with pytest.raises(StudyError) as ei:
        solve_in_child(p, s, lambda f, m: None)
    print("\n[budget_cap]", ei.value.kind, ei.value)
    assert ei.value.kind == "budget"
