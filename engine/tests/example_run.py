"""example_run.py EXAMPLE STUDY [CHANGE_JSON]: validate and solve one shipped example study from a copy in
a temporary directory, and print one JSON line {valid, errors, status, scalars, checks, wall_s,
peak_mib}.

test_examples.py runs it as a child process so the study's peak memory is its own (its VmHWM), not the
pytest process's high-water mark. CHANGE_JSON overrides study keys; "solver" merges, anything else
(time) is replaced whole; a dotted key is a path ("equations.0.topology.iterations")."""
import json
import pathlib
import shutil
import sys
import tempfile
import time

ROOT = pathlib.Path(__file__).resolve().parents[1] / "examples"


def main(example, sid, change):
    from anvil_engine.materials import MaterialsDB
    from anvil_engine.project import Project
    from anvil_engine.study import StudyRun
    with tempfile.TemporaryDirectory() as td:
        tmp = pathlib.Path(td)
        shutil.copytree(ROOT / example, tmp / example)
        t0 = time.time()
        p = Project(MaterialsDB(tmp / "m.db"))
        p.open(str(tmp / example / f"{example}.anvil.json"))
        sd = json.loads(json.dumps(p.studies[sid]))
        for k, val in change.items():
            if "." in k:  # a path into the study: "equations.0.topology.iterations"
                *head, last = k.split(".")
                node = sd
                for h in head:
                    node = node[int(h)] if isinstance(node, list) else node[h]
                node[int(last) if isinstance(node, list) else last] = val
            else:
                sd[k] = {**sd[k], **val} if k == "solver" and isinstance(sd.get(k), dict) else val
        v = StudyRun(p, sd).validate()
        out = {"valid": v["valid"], "errors": v["errors"]}
        if v["valid"]:
            r = StudyRun(p, sd).solve()
            from helpers import residual_violations  # this file's directory is on sys.path (run as a script)
            out["residual_violations"] = residual_violations(r)
            out |= {"status": r["status"], "error": r.get("error"),
                    "scalars": {k: x.get("value") for k, x in (r.get("scalars") or {}).items()},
                    "checks": {c["name"]: c["status"] for c in r.get("checks", [])},
                    "topology": r.get("topology")}
        out["wall_s"] = time.time() - t0
    # VmHWM is this process's own high-water mark: it starts fresh at exec. ru_maxrss as seen by the
    # parent does not: Linux carries it across exec from the forked parent's image, so late in a full
    # suite every study read pytest's ~860 MiB (oracle at fe0d510).
    with open("/proc/self/status") as f:
        out["peak_mib"] = next(int(ln.split()[1]) for ln in f if ln.startswith("VmHWM")) / 1024
    print(json.dumps(out, default=str))


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2], json.loads(sys.argv[3]) if len(sys.argv) > 3 else {})
