"""Every shipped example study (engine/examples/*/studies/*.json) is part of the oracle (manager-18,
2026-11-26): it validates, carries its measured cost, and solves.

`expected` = {wall_s, peak_mib, measured_at, machine} comes from a real run of the whole study in its own
process started by a small parent (zsh -> timeout -> python), peak_mib that process's ru_maxrss; re-read
as VmHWM after the fe0d510 oracle, every study agreed within 0.5%. `anvil examples` and Ask show it to users before a solve,
so a stale number misleads them. Each solve here runs in a child process (example_run.py) whose peak is
its own:
- a cheap study (expected wall at most CHEAP_WALL_S) solves in full and must finish inside 2x its
  recorded wall (plus 5 s, so a sub-second study is not failed by start-up noise) and 1.5x its peak;
- an expensive one solves the short/coarse variant in SHORT, with numbers pinned from that variant, so
  a physics change still shows; the variant's own measured wall and peak are checked the same way."""
import json
import os
import pathlib
import subprocess
import sys

import pytest

HERE = pathlib.Path(__file__).resolve().parent
ROOT = HERE.parent / "examples"
CHEAP_WALL_S = 30.0
EXPECTED_KEYS = {"wall_s", "peak_mib", "measured_at", "machine"}

# study id -> (study changes, {scalar: (value, rel_tol)}, measured {wall_s, peak_mib} of the variant).
# Measured on archserver at b025c6c (f8/examples-eta), each variant in its own process.
SHORT = {
    # the first 1.2 s burn in 12 steps instead of 60, on a 4 mm mesh instead of 2.5 mm (6,972 elements)
    "rocket-wall": ({"time": {"end": "1.2 s", "steps": 12}, "solver": {"mesh_size": "4 mm"}},
                    {"T_hot": (831.0634156311664, 1e-6), "vm_hot": (181.98869664163539, 1e-4)},
                    {"wall_s": 8.7, "peak_mib": 981}),
    # the first 4 of 319 plasticity increments (0.02 s each); the full run takes about 30 minutes
    "rocket-wall-plastic": ({"time": {"end": "0.08 s", "steps": 4}},
                            {"T_hot": (357.94287674786415, 1e-6), "svm_hot": (34.040634486922265, 1e-4),
                             "ep_hot": (0.00011727917667373279, 1e-3), "T_mean": (331.0488685819507, 1e-6)},
                            {"wall_s": 31.0, "peak_mib": 1253}),
    # 40 of 100 iterations (measured 2480edd + f8/topo-example). Fewer than 40 leaves a design too grey to
    # mesh: at 20 the extracted surface gave gmsh no tetrahedra and verification did not run.
    # Re-pinned with r102's settled-gated continuation (anvil-16, 2026-12-08): at 40 iterations beta reaches 2, not 4
    # (grey 0.57, was 0.43), so the optimiser's compliance is 0.002710 (was 0.002303); the verified part moved
    # 0.6 % (0.0015544, was 0.0015455) and still passes. The full 100-iteration study: optimiser 0.001810 (was
    # 0.001831), verified 0.001627 (was 0.001615), both pass.
    # Re-pinned with r104's per-element move limit (anvil-16, 2026-12-08): optimiser 0.0027195 (was 0.0027105),
    # verified 0.0015384 (was 0.0015544, 1.0 % stiffer), displacement 1.7623e-05 m (was 1.7700e-05). With
    # ANVIL_TOPO_MOVE_ADAPT=0 (the fixed move) the r104 engine reproduces the old three exactly.
    "bracket-topology": ({"equations.0.topology.iterations": 40},
                         {"topology.0.compliance": (0.002719479975420316, 1e-6),
                          "topology.0.verified.compliance": (0.0015383575230135905, 1e-4),
                          "topology.0.verified.max_displacement_m": (1.7623075841373845e-05, 1e-4)},
                         {"wall_s": 22.0, "peak_mib": 679}),
}


def _studies():
    out = []
    for f in sorted(ROOT.glob("*/studies/*.json")):
        doc = json.loads(f.read_text())
        st = doc.get("study", doc)
        sid = st.get("id") or f.stem
        out.append(pytest.param(f.parents[1].name, sid, st, id=sid))
    return out


STUDIES = _studies()


def _run(example, sid, change):
    """The child's result; its "peak_mib" is the child's own VmHWM (see example_run.py)."""
    env = dict(os.environ, PYTHONPATH=os.pathsep.join([str(HERE.parent / "src"), os.environ.get("PYTHONPATH", "")]))
    p = subprocess.run([sys.executable, str(HERE / "example_run.py"), example, sid, json.dumps(change)],
                       capture_output=True, text=True, env=env, timeout=1800)
    assert p.returncode == 0, (sid, p.stderr[-2000:])
    return json.loads(p.stdout.strip().splitlines()[-1])


def _at(r, path):
    """A value inside the child's result by a dotted path: "topology.0.verified.compliance"."""
    node = r
    for k in path.split("."):
        node = node[int(k)] if isinstance(node, list) else node[k]
    return node


def test_every_example_study_is_covered():
    assert len(STUDIES) >= 9
    for p in STUDIES:
        _, sid, st = p.values
        assert EXPECTED_KEYS <= set(st.get("expected") or {}), f"{sid}: expected lacks {EXPECTED_KEYS}"
        assert st["expected"]["wall_s"] <= CHEAP_WALL_S or sid in SHORT, \
            f"{sid} is expensive and has no short variant in SHORT"
    assert not set(SHORT) - {p.values[1] for p in STUDIES}, "SHORT names a study that is not shipped"


@pytest.mark.parametrize("example,sid,st", STUDIES)
def test_example_study_validates_and_solves(example, sid, st):
    cheap = st["expected"]["wall_s"] <= CHEAP_WALL_S
    change, pinned, cost = ({}, {}, st["expected"]) if cheap else SHORT[sid]
    r = _run(example, sid, change)
    assert r["valid"], (sid, r["errors"])
    assert r["status"] == "ok", (sid, r.get("status"), r.get("error"))
    assert not r["residual_violations"], (sid, r["residual_violations"])
    failed = [c for c, s in r["checks"].items() if s == "fail"]
    assert not failed, (sid, failed)
    for name, (want, tol) in pinned.items():
        got = r["scalars"][name] if "." not in name else _at(r, name)
        assert abs(got - want) <= tol * abs(want), f"{sid} short: {name} {got} against pinned {want}"
    what = "" if cheap else " (short variant)"
    assert r["wall_s"] <= max(2 * cost["wall_s"], cost["wall_s"] + 5), \
        f"{sid}{what}: {r['wall_s']:.1f} s against measured {cost['wall_s']} s"
    assert r["peak_mib"] <= 1.5 * cost["peak_mib"], f"{sid}{what}: peak {r['peak_mib']:.0f} MiB against measured {cost['peak_mib']}"


def test_an_at_time_outside_the_simulated_time_is_a_validate_error(tmp_path):
    """Shortening rocket-wall to 0.2 s for the oracle validated, then failed the solve on stress's
    "at" 0.5 s. validate refuses it now, in the solve's words."""
    import shutil
    from anvil_engine.materials import MaterialsDB
    from anvil_engine.project import Project
    from anvil_engine.study import StudyRun
    shutil.copytree(ROOT / "rocket", tmp_path / "rocket")
    p = Project(MaterialsDB(tmp_path / "m.db"))
    p.open(str(tmp_path / "rocket" / "rocket.anvil.json"))
    sd = json.loads(json.dumps(p.studies["rocket-wall"]))
    assert StudyRun(p, sd).validate()["valid"]
    sd["time"] = {"end": "0.2 s", "steps": 10}
    v = StudyRun(p, sd).validate()
    assert not v["valid"]
    assert any("'at' 0.5 s is outside the simulated time 0..0.2 s" in e["message"] for e in v["errors"]), v["errors"]
