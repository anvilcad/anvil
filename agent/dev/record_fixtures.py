"""Record real engine and motiond replies as test fixtures: agent/tests/fixtures/replies/*.json.

Why (manager-18, 2026-11-26): bom.py read `mass` and `obb` for months while the
engine sent `mass_kg` and `oriented_bbox_mm`. Its unit tests fed it hand-written
replies with the same wrong keys, so they passed, and real users saw "None kg".
Consumers are tested against replies recorded here instead; rerun this after an
engine or motiond change and look at the diff.

    uv run python dev/record_fixtures.py [--motion /mnt/anvil/anvil-motion]

It starts its own engine (and motiond) on anvil-ba's ports 17912/17913, checks
they are free first and that the listeners are the processes it started, and
stops them at the end. Long arrays are cut to 40 items so the fixtures stay small;
_recorded.json's "cut_to_40" lists where (never inside a reply: an in-band marker
became a fake spice vector). circuitsd replies come from anvil-circuits'
examples/heater on port 17915.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "agent" / "tests" / "fixtures" / "replies"
ENGINE_PORT, MOTION_PORT, CIRCUITS_PORT = 17912, 17913, 17915  # anvil-ba's range: 17910-17919
CUT = 40

sys.path.insert(0, str(ROOT / "agent" / "src"))
from anvil_agent.client import EngineClient


def trim(v: Any, path: str, cut: dict[str, int]) -> Any:
    """Long arrays cut to CUT items. Where is recorded in `cut` (path -> original length), not in
    the reply: an in-band marker became a fake spice vector and a fake series key."""
    if isinstance(v, list):
        if len(v) > CUT:
            cut[path] = len(v)
        return [trim(x, f"{path}[]", cut) for x in v[:CUT]]
    if isinstance(v, dict):
        out = {k: trim(x, f"{path}.{k}", cut) for k, x in v.items()}
        if isinstance(v.get("data_b64"), str):
            out["data_b64"] = v["data_b64"][:64] + "...(cut)"
        return out
    return v


def free(port: int) -> bool:
    with socket.socket() as s:
        return s.connect_ex(("127.0.0.1", port)) != 0


def listener_pid(port: int) -> int | None:
    out = subprocess.run(["ss", "-ltnpH", f"sport = :{port}"], capture_output=True, text=True, check=False).stdout
    for tok in out.replace(",", " ").split():
        if tok.startswith("pid="):
            return int(tok[4:])
    return None


def start(cmd: list[str], port: int, log: Path, env: dict[str, str]) -> subprocess.Popen[bytes]:
    if not free(port):
        raise SystemExit(f"port {port} is in use: not starting there (it is not mine)")
    p = subprocess.Popen(cmd, stdout=open(log, "wb"), stderr=subprocess.STDOUT, env=env,  # noqa: SIM115
                         start_new_session=True)
    for _ in range(240):
        if p.poll() is not None:
            raise SystemExit(f"{cmd[0]} exited {p.returncode}; log {log}")
        pid = listener_pid(port)
        if pid is not None:
            if pid != p.pid and pid not in _children(p.pid):
                os.killpg(p.pid, signal.SIGTERM)
                raise SystemExit(f"port {port} answered from pid {pid}, not mine ({p.pid})")
            return p
        time.sleep(0.5)
    raise SystemExit(f"{cmd[0]} did not listen on {port}")


def _children(pid: int) -> set[int]:
    out = subprocess.run(["pgrep", "-g", str(pid)], capture_output=True, text=True, check=False).stdout
    return {int(x) for x in out.split()}


class Recorder:
    def __init__(self) -> None:
        self.saved: dict[str, Any] = {}
        self.cut: dict[str, dict[str, int]] = {}

    def save(self, name: str, reply: Any) -> Any:
        cut: dict[str, int] = {}
        self.saved[name] = trim(reply, "", cut)
        if cut:
            self.cut[name] = cut
        return reply


def record_engine(rec: Recorder, url: str) -> None:
    rocket = ROOT / "engine" / "examples" / "rocket" / "rocket.anvil.json"
    # Progress notifications to stderr: a slow solve is then visible, not a silent wait
    # (2026-11-26: rocket-wall-plastic ran 15 min with nothing shown).
    def show(method: str, params: dict) -> None:
        if method.endswith("progress"):
            print(f"  [{method}] {str(params.get('message') or params)[:150]}", file=sys.stderr)

    with EngineClient(url, client_name="cli", timeout=900, on_notify=show) as c:
        rec.save("engine.hello", c.call("engine.hello", {"client": "cli"}))
        info = c.call("engine.info")
        rec.save("engine.info", {**info, "methods": sorted(info.get("methods") or [])[:CUT]})
        for m in ("engine.study_kinds", "engine.study_functions", "engine.feature_ops"):
            rec.save(m, c.call(m))
        rec.save("project.open", c.call("project.open", {"path": str(rocket)}))
        rec.save("project.get", c.call("project.get"))
        rec.save("study.list", c.call("study.list"))
        rec.save("study.get", c.call("study.get", {"id": "rocket-perf"}))
        rec.save("study.validate", c.call("study.validate", {"id": "rocket-wall"}))
        rec.save("study.result.lumped", c.solve("rocket-perf"))
        rec.save("study.result.fea", c.solve("rocket-wall"))
        # A plasticity result: the SHORT variant anvil-f8's oracle runs (engine/tests/test_examples.py
        # SHORT: the first 4 of 319 increments, ~31 s; the full run takes ~30 min). The same file
        # feeds the app's tests (anvil-19), so both read one recorded reply.
        plastic = c.call("study.get", {"id": "rocket-wall-plastic"})
        plastic = plastic.get("study", plastic)
        c.call("study.put", {"study": {**plastic, "time": {"end": "0.08 s", "steps": 4}}})
        rec.save("study.result.plastic", c.solve("rocket-wall-plastic"))
        sid = rec.save("study.sweep", c.call("study.sweep", {
            "id": "rocket-perf", "points": [{"overrides": {}}, {"overrides": {"r_t": "2 cm"}}]}))
        rec.save("study.sweep_done", c.wait_for(
            "study.sweep_done", lambda p: p.get("sweep_id") == (sid or {}).get("sweep_id")))
        for m in ("requirements.list", "region.list", "locks.list", "assembly.get",
                  "annotations.list", "geometry.bom"):
            rec.save(m, c.call(m))
        rec.save("geometry.tessellate", c.call("geometry.tessellate", {"part": "nozzle"}))
        rec.save("geometry.measure", c.call("geometry.measure", {"part": "nozzle"}))
        rec.save("materials.search", c.call("materials.search", {"q": "steel"}))
        rec.save("materials.get", c.call("materials.get", {"id": "steel-304"}))
        rec.save("materials.get.all_rows", c.call("materials.get",
                                                  {"id": "tpu-95a-fdm", "all_rows": True}))
        c.call("workshop.put", {"profile": {
            "currency": "EUR", "budget": "300 EUR",
            "machines": [{"id": "mk4", "kind": "printer_fdm", "envelope": ["250 mm", "210 mm",
                                                                         "220 mm"]}],
            "stock": [{"material_id": "copper-c110", "form": "bar", "size": "110 mm x 70 mm x 1 m",
                       "qty": 1, "unit": "pcs",
                       "price": {"amount": 14.0, "currency": "EUR", "per": "kg",
                                 "source": "receipt, local shop", "as_of": "2026-11-20"}}],
            "skills": [{"skill": "soldering", "level": "competent"}]}})
        rec.save("workshop.get", c.call("workshop.get"))
        c.call("purchased.set", {"items": [
            {"name": "608 bearing", "spec": "8x22x7 mm", "qty": 4,
             "price": {"amount": 1.5, "currency": "EUR", "per": "each",
                       "breaks": [{"min_qty": 4, "amount": 1.2}],
                       "source": "receipt, local shop", "as_of": "2026-11-20"}},
            {"name": "servo", "spec": "SG90", "qty": 1,
             "price": {"amount": 3.2, "currency": "USD", "per": "each",
                       "source": "https://shop.example/sg90", "as_of": "2026-11-25"}}]})
        rec.save("purchased.get", c.call("purchased.get"))
        rec.save("geometry.bom.priced", c.call("geometry.bom"))
        # a topology run (contract 39, r85/r86): islands, the verified surface, the decimation
        # report; the engine's own example, about 42 s and 680 MiB (examples/bracket expected)
        bracket = ROOT / "engine" / "examples" / "bracket" / "bracket.anvil.json"
        rec.save("project.open.bracket", c.call("project.open", {"path": str(bracket)}))
        rec.save("study.result.topology", c.solve("bracket-topology"))


def record_motion(rec: Recorder, url: str, murl: str) -> None:
    """The hinge from `anvil motion --help`: block with a bore, arm with a pin, a stop."""
    with EngineClient(url, client_name="cli", timeout=600) as c:
        c.call("project.new", {"name": "hinge"})
        for part, ops in (
            ("block", [{"op": "sketch", "id": "s1", "plane": "XY",
                        "shapes": [{"type": "rect", "w": "40 mm", "h": "40 mm"}]},
                       {"op": "extrude", "id": "e1", "sketch": "s1", "distance": "20 mm"},
                       {"op": "hole", "id": "h1", "on": "e1.top", "d": "10 mm", "through": True}]),
            ("arm", [{"op": "sketch", "id": "s1", "plane": "XY",
                      "shapes": [{"type": "rect", "w": "60 mm", "h": "10 mm"}]},
                     {"op": "extrude", "id": "e1", "sketch": "s1", "distance": "5 mm"},
                     {"op": "sketch", "id": "s2", "plane": "e1.bottom",
                      "shapes": [{"type": "circle", "r": "4.95 mm", "c": ["25 mm", "0 mm"]}]},
                     {"op": "extrude", "id": "e2", "sketch": "s2", "distance": "25 mm"}]),
            ("stop", [{"op": "sketch", "id": "s1", "plane": "XY",
                       "shapes": [{"type": "circle", "r": "3 mm"}]},
                      {"op": "extrude", "id": "e1", "sketch": "s1", "distance": "10 mm"}])):
            c.call("part.add", {"part": part, "material": "al-6061-t6"})
            for op in ops:
                c.call("feature.add", {"part": part, "feature": op})
        c.call("assembly.instance_add", {"part": "block", "grounded": True})
        c.call("assembly.instance_add", {"part": "stop", "grounded": True,
                                         "pose": {"pos": [-0.00126, -0.01796, 0.02],
                                                  "quat": [1, 0, 0, 0]}})
        c.call("assembly.instance_add", {"part": "arm", "pose": {"pos": [0, 0, 0.04],
                                                                 "quat": [1, 0, 0, 0]}})
    from anvil_agent.motion_cli import example_study

    with EngineClient(murl, client_name=None, hello="motion.hello", timeout=600) as m:
        rec.save("motion.hello", m.call("motion.hello"))
        rec.save("assembly.load", m.call("assembly.load", {"engine": url}))
        sug = rec.save("seat.suggest", m.call("seat.suggest", {"instance": "arm", "onto": "block"}))
        with EngineClient(url, client_name="cli") as c:
            c.call("assembly.instance_set_pose", {"id": "arm",
                                                  "pose": sug["suggestions"][0]["pose"]})
        m.call("assembly.load", {"engine": url})
        rec.save("seats.list", m.call("seats.list"))
        rec.save("seat.clearance", m.call("seat.clearance", {"seat": "arm~block",
                                                             "from": "0 deg", "to": "180 deg"}))
        rec.save("place.preview", m.call("place.preview", {
            "instance": "arm", "pose": {"pos": [0, 0, 0.1], "quat": [1, 0, 0, 0]}}))
        study = example_study()
        rec.save("motion.study_validate", m.call("motion.study_validate", {"study": study}))
        rid = m.call("run.start", {"study": study, "realtime": False})["run_id"]
        m.wait_for("motion.done", lambda p: p.get("run_id") == rid, timeout=600)
        rec.save("run.result", m.call("run.result", {"run_id": rid}))
        rec.save("run.list", m.call("run.list"))


def record_circuits(rec: Recorder, curl: str, project: Path) -> None:
    """The heater example: the raw replies circuits.py's tools read (call_tool, trim_*)."""
    with EngineClient(curl, client_name=None, hello="circuits.hello", timeout=600) as c:
        rec.save("circuits.hello", c.call("circuits.hello"))
        rec.save("circuits.project.open", c.call("project.open", {"path": str(project)}))
        rec.save("circuits.view.sheet", c.call("view.sheet", {"svg": False}))
        rec.save("circuits.view.board", c.call("view.board", {"svg": False}))
        rec.save("circuits.check.erc", c.call("check.erc"))
        rid = c.call("spice.run", {"analysis": {"kind": "tran", "step": "10u", "stop": "2m"}}
                     )["run_id"]
        c.wait_for("spice.done", lambda p: p.get("run_id") == rid, timeout=600)
        rec.save("circuits.spice.result", c.call("spice.result", {"run_id": rid}))
        rec.save("circuits.wiring.get", c.call("wiring.get", {}))
        rec.save("circuits.fw.list", c.call("fw.list"))
        rec.save("circuits.sim.script", c.call("sim.script", {
            "firmware": "heater", "seconds": 0.5, "inputs": [], "expect": []}))
        rec.save("circuits.power.table", c.call("power.table", {
            "source": "estimate", "supplies": {"+12V": 12, "+5V": 5}}))


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--motion", default="/mnt/anvil/anvil-motion",
                    help="anvil-motion checkout with a .venv (skipped if absent)")
    ap.add_argument("--circuits", default="/mnt/anvil/anvil-circuits",
                    help="anvil-circuits checkout with service/.venv (skipped if absent)")
    ap.add_argument("--only", choices=["engine", "motion", "circuits"], action="append",
                    help="record only these (default: all that are installed)")
    a = ap.parse_args()
    # A killed run (timeout sends SIGTERM) must still stop the services it started: Python's
    # default SIGTERM skips `finally`, and an engine was left listening on 17912 (2026-11-26).
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))
    data = Path(tempfile.mkdtemp(prefix="anvil-fixtures-"))
    env = {**os.environ, "ANVIL_DATA": str(data)}
    eng_bin = ROOT / "engine" / ".venv" / "bin" / "anvil-engine"
    url, murl = f"ws://127.0.0.1:{ENGINE_PORT}", f"ws://127.0.0.1:{MOTION_PORT}"
    want = set(a.only or ["engine", "motion", "circuits"])
    procs = [start([str(eng_bin), "serve", "--port", str(ENGINE_PORT)], ENGINE_PORT,
                   data / "engine.log", env)] if want & {"engine", "motion"} else []
    rec = Recorder()
    try:
        if want & {"engine", "motion"}:
            record_engine(rec, url)
        cbin = Path(a.circuits) / "service" / ".venv" / "bin" / "anvil-circuits"
        heater = Path(a.circuits) / "examples" / "heater" / "heater.kicad_pro"
        if "circuits" in want and cbin.exists() and heater.exists():
            procs.append(start([str(cbin), "serve", "--port", str(CIRCUITS_PORT)], CIRCUITS_PORT,
                               data / "circuitsd.log", env))
            record_circuits(rec, f"ws://127.0.0.1:{CIRCUITS_PORT}", heater)
        elif "circuits" in want:
            print(f"no anvil-circuits at {a.circuits}: circuits replies not recorded",
                  file=sys.stderr)
        mbin = Path(a.motion) / ".venv" / "bin" / "anvil-motion"
        if "motion" in want and mbin.exists():
            procs.append(start([str(mbin), "serve", "--port", str(MOTION_PORT)], MOTION_PORT,
                               data / "motiond.log", env))
            record_motion(rec, url, murl)
        elif "motion" in want:
            print(f"no anvil-motion at {a.motion}: motion replies not recorded", file=sys.stderr)
    finally:
        for p in procs:
            try:
                os.killpg(p.pid, signal.SIGTERM)
                p.wait(timeout=15)
            except (ProcessLookupError, subprocess.TimeoutExpired):
                os.killpg(p.pid, signal.SIGKILL)
        shutil.rmtree(data, ignore_errors=True)
    rev = subprocess.run(["git", "-C", str(ROOT), "rev-parse", "--short", "HEAD"],
                         capture_output=True, text=True, check=False).stdout.strip()
    mrev = subprocess.run(["git", "-C", a.motion, "rev-parse", "--short", "HEAD"],
                          capture_output=True, text=True, check=False).stdout.strip()
    crev = subprocess.run(["git", "-C", a.circuits, "rev-parse", "--short", "HEAD"],
                          capture_output=True, text=True, check=False).stdout.strip()
    OUT.mkdir(parents=True, exist_ok=True)
    if a.only:  # a partial run keeps the other recordings
        prev = json.loads((OUT / "_recorded.json").read_text()) if (OUT / "_recorded.json").exists() else {}
        rec.cut = {**prev.get("cut_to_40", {}), **rec.cut}
        rec.saved = {**{n: json.loads((OUT / f"{n}.json").read_text())
                        for n in prev.get("replies", []) if (OUT / f"{n}.json").exists()},
                     **rec.saved}
    for name, reply in rec.saved.items():
        (OUT / f"{name}.json").write_text(json.dumps(reply, indent=1, sort_keys=True) + "\n")
    (OUT / "_recorded.json").write_text(json.dumps(
        {"anvil": rev, "anvil_motion": mrev, "anvil_circuits": crev,
         "replies": sorted(rec.saved), "cut_to_40": rec.cut}, indent=1) + "\n")
    print(f"recorded {len(rec.saved)} replies at anvil {rev}, anvil-motion {mrev} -> {OUT}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
