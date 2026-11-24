"""Driver for the rocket-wall-plastic runs summarised in this directory (README: rocket nozzle example).
Run from the engine directory, one at a time inside a capped scope (~2.3 GiB, ~27-45 min each):
  python examples/rocket/results/run_plastic.py TAG 'OVERRIDES_JSON' 'CHECKS_JSON'
e.g. run_plastic.py fmelt05 '{"f_melt": "0.5"}' '["units"]'. Writes plastic_TAG.json: time series of
hot-face mean T / von Mises / plastic strain, the final maxima, plastic statistics and the checks. These are
summaries, not engine result files (no fields): the app cannot open them."""
import sys, json, time, tempfile
import numpy as np
from anvil_engine.project import Project
from anvil_engine.materials import MaterialsDB
from anvil_engine.study import StudyRun
from anvil_engine.requirements import SolveCtx, evaluate

def main(tag, overrides, checks):
    p = Project(MaterialsDB(tempfile.mktemp())); p.open("examples/rocket/rocket.anvil.json")
    for k, v in overrides.items():
        p.param_set(k, v)
    s = json.loads(json.dumps(p.studies["rocket-wall-plastic"]))
    s["checks"] = checks
    t0 = time.time()
    last = [0.0]
    def prog(f, m):
        if time.time() - last[0] > 30:
            last[0] = time.time()
            print(f"  {time.time() - t0:6.0f}s {f:.2f} {m}", flush=True)
    r = StudyRun(p, s)
    res = r.solve(prog)
    ctx = SolveCtx(p, r, r.last_run)
    red = {e: evaluate({"id": "x", "expr": e}, ctx).get("value") for e in
           ("max(T, nozzle) <= 2000 K", "max(ep, nozzle) <= 1", "max(svm, nozzle) <= 1 GPa")}
    sc = res["scalars"]
    def ser(n):
        x = sc[n]; s_ = x.get("series", {})
        return {"times": s_.get("times"), "values": s_.get("values"), "final": x["value"], "unit": x["unit"]}
    out = {"tag": tag, "overrides": overrides, "wall_s": round(time.time() - t0, 1),
           "peak_rss_GiB": round(res["resources"]["peak_rss"] / 2**30, 2), "dofs": res["resources"].get("dofs"),
           "T_hot": ser("T_hot"), "svm_hot": ser("svm_hot"), "ep_hot": ser("ep_hot"), "T_mean": ser("T_mean"),
           "final_max": red, "plasticity": {k: v for k, v in res["plasticity"][0].items() if k != "plastic_volume_fraction"},
           "pvf_final": res["plasticity"][0]["plastic_volume_fraction"][-1],
           "checks": [{k: c.get(k) for k in ("name", "where", "status", "detail")} for c in res["checks"]]}
    json.dump(out, open(f"examples/rocket/results/plastic_{tag}.json", "w"), indent=1)
    print("DONE", tag, out["wall_s"], "s peak", out["peak_rss_GiB"], "GiB; T_hot max", max(out["T_hot"]["values"]),
          "residual svm_hot", out["svm_hot"]["final"], "ep_hot", out["ep_hot"]["final"], "final max", red, flush=True)

if __name__ == "__main__":
    tag = sys.argv[1]
    ov = json.loads(sys.argv[2]) if len(sys.argv) > 2 else {}
    ch = json.loads(sys.argv[3]) if len(sys.argv) > 3 else ["units"]
    main(tag, ov, ch)
