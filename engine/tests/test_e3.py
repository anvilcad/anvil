"""E3 analytic cases: eigenproblems."""

import json
import math
import pathlib

import numpy as np
import pytest

from helpers import box_project, run

RESULTS = {}


def record(name, **kw):
    RESULTS[name] = kw
    print(f"\n[{name}] " + ", ".join(f"{k}={v:.6g}" if isinstance(v, float) else f"{k}={v}" for k, v in kw.items()))


@pytest.fixture(scope="module", autouse=True)
def dump():
    yield
    out = pathlib.Path(__file__).with_name("e3_results.json")
    old = json.loads(out.read_text()) if out.exists() else {}
    old.update(RESULTS)
    out.write_text(json.dumps(old, indent=2) + "\n")


E, NU, RHO = 193e9, 0.29, 8000.0  # steel-304 seed values
ELASTIC = "0 = div(E*nu/((1+nu)*(1-2*nu))*tr(sym_grad(u))*I + E/(1+nu)*sym_grad(u)) + rho*lam*u"


def test_cantilever_modes(tmp_path):
    p = box_project(tmp_path)
    s = {"id": "modal", "quantities": [{"name": "u", "kind": "field", "unit": "m", "region": "bar", "shape": "vector"},
                                       {"name": "lam", "kind": "scalar", "unit": "1/s**2"},
                                       {"name": "f", "kind": "scalar", "unit": "Hz"}],
         "equations": [{"id": "modes", "kind": "eigen", "region": "bar", "expr": ELASTIC, "eigenvalue": "lam", "modes": 6},
                       {"id": "freq", "kind": "algebraic", "expr": "f = sqrt(lam)/(2*pi)"}],
         "boundary_conditions": [{"equation": "modes", "on": "bar.bottom", "type": "dirichlet", "expr": "0"}],
         "solver": {"mesh_size": "4 mm", "order": 2},
         "checks": ["units", "mesh_convergence"]}
    r, res = run(p, s)
    L, b = 0.1, 0.01
    I_, A = b ** 4 / 12, b * b
    eb = [(bl ** 2) * math.sqrt(E * I_ / (RHO * A * L ** 4)) / (2 * math.pi) for bl in (1.87510, 4.69409)]
    f = res["scalars"]["f"]["modes"]
    part = res["fields"]["u"]["participation"]
    record("cantilever_modes_P2", f_modes=json.dumps([round(x, 2) for x in f]), f1_EB=eb[0], f2_EB=eb[1],
           rel_err_f1=(f[0] - eb[0]) / eb[0], rel_err_f1b=(f[1] - eb[0]) / eb[0],
           participation_mode1=json.dumps({k: round(v, 4) for k, v in part[0].items()}),
           elements=res["fields"]["u"]["elements"], dofs=res["fields"]["u"]["dofs"],
           method=res["resources"]["method"],
           checks=json.dumps({c["name"]: c["status"] for c in res["checks"]}))
    assert res["fields"]["u"]["axis"] == "modes" and res["fields"]["u"]["modes"] == [1, 2, 3, 4, 5, 6]
    # square section: the first bending mode appears twice (x and y), within ~2% of Euler-Bernoulli
    assert abs(f[0] - eb[0]) / eb[0] < 0.03 and abs(f[1] - eb[0]) / eb[0] < 0.03
    # first bending mode moves ~61% of the mass (Euler-Bernoulli 0.613). Modes 1 and 2 are a
    # degenerate pair (square section), so the solver returns an arbitrary rotation of the x and
    # y shapes: the fraction is split between x and y, and their sum is the physical number
    for m in (0, 1):
        assert abs(part[m]["x"] + part[m]["y"] - 0.613) < 0.03, part[m]
    assert abs(part[0]["x"] + part[1]["x"] - 0.613) < 0.03
    assert res["scalars"]["lam"]["value"] == res["scalars"]["lam"]["modes"][0]


def test_free_free_axial_modes_scalar(tmp_path):
    """Scalar Neumann eigenproblem on a slender bar: lam_n = (n pi / L)^2 E/rho, the first is ~0 (rigid)."""
    p = box_project(tmp_path, w="5 mm", h="5 mm", L="100 mm")
    s = {"id": "axial", "quantities": [{"name": "w", "kind": "field", "unit": "m", "region": "bar"},
                                       {"name": "lam", "kind": "scalar", "unit": "1/s**2"}],
         "equations": [{"id": "ax", "kind": "eigen", "region": "bar", "expr": "0 = div(E*grad(w)) + rho*lam*w",
                        "eigenvalue": "lam", "modes": 4}],
         "solver": {"mesh_size": "2.5 mm", "order": 2}}
    r, res = run(p, s)
    lam = res["scalars"]["lam"]["modes"]
    c2 = E / RHO
    exact = [(n * math.pi / 0.1) ** 2 * c2 for n in (1, 2, 3)]
    errs = [abs(lam[n] - exact[n - 1]) / exact[n - 1] for n in (1, 2, 3)]
    record("free_free_axial", lam0=lam[0], rel_errs=json.dumps([round(e, 6) for e in errs]),
           f1_Hz=math.sqrt(lam[1]) / (2 * math.pi), f1_exact_Hz=math.sqrt(exact[0]) / (2 * math.pi))
    assert abs(lam[0]) < 1e-6 * exact[0]
    assert max(errs) < 1e-3
