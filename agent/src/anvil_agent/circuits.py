"""anvil-circuits tools for the ask agent (anvil-circuits docs/AGENT_TOOLS.md).

Thin wrappers over circuitsd's JSON-RPC (ws://127.0.0.1:7880). Tools are
read-only; edits are `circuits_calls` proposals the user applies. KiCad files
are never edited by the agent. The rules circuits-13 asked the model to be told
live in the tool descriptions, so they travel with the tools.
"""

from __future__ import annotations

import os
import socket
from typing import Any
from urllib.parse import urlparse

from .client import EngineClient, EngineError

ALLOWED_CALLS = {"fw.write", "fw.build", "wiring.op", "wiring.undo", "wiring.redo", "link.push"}
MAX_POINTS = 200
MAX_VIOLATIONS = 50


def url() -> str:
    return os.environ.get("ANVIL_CIRCUITS_URL", "ws://127.0.0.1:7880")


def available(timeout: float = 0.3) -> bool:
    u = urlparse(url())
    try:
        with socket.create_connection((u.hostname or "127.0.0.1", u.port or 7880),
                                      timeout=timeout):
            return True
    except OSError:
        return False


def client() -> EngineClient:
    return EngineClient(url(), client_name="agent", hello="circuits.hello", timeout=600)


def _obj(props: dict[str, Any], required: tuple[str, ...] = ()) -> dict[str, Any]:
    return {"type": "object", "properties": props, "required": list(required)}


S, N, A, O = {"type": "string"}, {"type": "number"}, {"type": "array"}, {"type": "object"}

TOOLS: list[dict[str, Any]] = [
    {"name": "circuits_project_open", "inputSchema": _obj({"path": S}, ("path",)),
     "description": "Open a KiCad project in anvil-circuits: name, sheets, whether a board exists."},
    {"name": "circuits_inspect", "inputSchema": _obj({"ref": S}, ("ref",)),
     "description": "One component by reference (R3, U1): value, footprint, library, pins with "
                    "nets, Sim.* fields, board position."},
    {"name": "circuits_sheet", "inputSchema": _obj({"sheet": S}),
     "description": "Schematic sheet as data: symbols {id, value, lib_id, pins [{num, name, "
                    "net}]} and labels, no coordinates. KiCad files are never edited by the "
                    "agent: schematic changes are advice in your answer."},
    {"name": "circuits_board", "inputSchema": _obj({}),
     "description": "PCB as data: outline bbox, thickness, footprints {id, value, side, bbox}, "
                    "net list; no tracks."},
    {"name": "circuits_check", "inputSchema": _obj({"kind": {"enum": ["erc", "drc"]}},
                                                   ("kind",)),
     "description": "ERC or DRC: violations {type, severity, msg, items} (first 50) and the "
                    "total count."},
    {"name": "circuits_spice",
     "inputSchema": _obj({"analysis": O, "window_s": A}, ("analysis",)),
     "description": "Run ngspice and wait: per-device power {avg_W, peak_W}, the balance check, "
                    "vectors downsampled to 200 points (min/max/final always kept). RULE: "
                    "balance.ok == false is a FAILED check: report it and do not use the "
                    "numbers; balance.ok == null means ideal XSPICE blocks, the balance does not "
                    "apply. Analog questions (currents, LED drop, power) belong here, not in "
                    "circuits_sim_run."},
    {"name": "circuits_wiring", "inputSchema": _obj({"name": S}),
     "description": "The Wokwi-style wiring diagram (parts and connections)."},
    {"name": "circuits_fw_list", "inputSchema": _obj({}),
     "description": "Firmware folders in the project."},
    {"name": "circuits_fw_read", "inputSchema": _obj({"name": S, "file": S}, ("name", "file")),
     "description": "Read one firmware source file."},
    {"name": "circuits_fw_build", "inputSchema": _obj({"name": S, "board": S}, ("name",)),
     "description": "Compile firmware into the project's build dir (no user source changes): "
                    "ok, diagnostics {file, line, col, severity, msg}, size."},
    {"name": "circuits_sim_run",
     "inputSchema": _obj({"firmware": S, "wiring": S, "seconds": N, "inputs": A, "expect": A},
                         ("firmware", "seconds")),
     "description": "Run firmware on the wiring diagram's board for exactly `seconds` of "
                    "SIMULATED time (digital and ideal, like Wokwi: no currents, no LED forward "
                    "drop). inputs [{at_s, part, control, value}] land at that simulated time; "
                    "expect [{serial: regex} | {led: {id, min?, max?}, from_s?, to_s?}] (LED "
                    "on-time fraction over the window). Returns serial (last 4 kB), final "
                    "LED/servo/heater state, each expectation with passed, and overall passed. ESP32: "
                    "runs in real time; RTC pins 0, 2, 4, 12-15, 25-27, 32-39 get no internal "
                    "pull-ups in the emulator; I2C reads return 0xFF; no Wi-Fi."},
    {"name": "circuits_power",
     "inputSchema": _obj({"source": {"enum": ["run", "estimate"]}, "supplies": O,
                          "board_supply_net": S, "duty": O}, ("source",)),
     "description": "Power per part: {components: {ref: {P_W, basis, notes, source?}}, duty, "
                    "states}. supplies e.g. {\"+12V\": 12}. 'run' uses the pin duties of the "
                    "last circuits_sim_run; 'estimate' assumes every MCU pin low. RULE: basis "
                    "'estimate' comes from datasheet modes, not the emulator: say so whenever "
                    "you quote it."},
    {"name": "circuits_link_plan",
     "inputSchema": _obj({"link_id": S, "include": A, "min_power_W": N,
                          "source": {"enum": ["run", "estimate"]}, "supplies": O,
                          "board_supply_net": S}, ("link_id", "source")),
     "description": "Dry run of linking this board into the anvil model: the parts and power "
                    "parameters a push would create, and why each other component is left out. "
                    "Read-only. The push itself (link.push) is only ever a circuits_calls "
                    "proposal: it changes the model."},
    {"name": "circuits_link_study",
     "inputSchema": _obj({"link_id": S}, ("link_id",)),
     "description": "A steady heat study for the linked board plus the regions it needs "
                    "{study, regions}. Name the regions (region_set, new names) and study_put "
                    "it like any study you write, then solve."},
    {"name": "circuits_link_temperatures",
     "inputSchema": _obj({"link_id": S, "study": S, "sensor": S, "heater": S},
                         ("link_id", "study")),
     "description": "Mean temperature per linked component from a solved anvil study, the "
                    "study's checks and stale links; with sensor + heater also the Run-stage "
                    "heater coupling r_th_K_per_W (updating the Run stage is a circuits_calls "
                    "proposal: wiring.op attr.set)."},
]


def downsample(vec: list[Any], n: int = MAX_POINTS) -> list[Any]:
    if len(vec) <= n:
        return vec
    step = (len(vec) - 1) / (n - 1)
    return [vec[round(i * step)] for i in range(n)]


def _trim_spice(res: dict[str, Any]) -> dict[str, Any]:
    out = {k: v for k, v in res.items() if k != "vectors"}
    vecs = {}
    for name, v in (res.get("vectors") or {}).items():
        vals = v.get("values") if isinstance(v, dict) else v
        if isinstance(vals, list) and vals and all(isinstance(x, (int, float)) for x in vals):
            meta = {k: x for k, x in v.items() if k != "values"} if isinstance(v, dict) else {}
            vecs[name] = {**meta, "min": min(vals), "max": max(vals), "final": vals[-1],
                          "points": len(vals), "values": downsample(vals)}
        else:
            vecs[name] = v
    out["vectors"] = vecs
    return out


def trim_sheet(r: dict[str, Any]) -> dict[str, Any]:
    """view.sheet -> what the model needs: no coordinates, wires or UUIDs (21 kB -> a few kB
    on the heater example), unconnected pins folded into one list per symbol."""
    h: dict[str, Any] = r["hitmap"] if isinstance(r.get("hitmap"), dict) else r
    syms = []
    for sym in h.get("symbols") or []:
        pins, nc = [], []
        for p in sym.get("pins") or []:
            net = str(p.get("net") or "")
            if not net or net.startswith("unconnected-"):
                nc.append(p.get("num"))
            else:
                pins.append({"num": p.get("num"), "name": p.get("name"), "net": net})
        syms.append({k: sym.get(k) for k in ("id", "value", "lib_id", "footprint") if sym.get(k)}
                    | {"pins": pins, **({"unconnected_pins": nc} if nc else {})})
    labels = [{"text": lb.get("text"), "net": lb.get("net")} for lb in h.get("labels") or []]
    return {"sheet": r.get("sheet"), "symbols": syms, "labels": labels,
            "no_connects": len(h.get("no_connects") or [])}


def trim_board(r: dict[str, Any]) -> dict[str, Any]:
    """view.board -> outline bbox, footprints {id, value, side, bbox} with pad nets, net list
    (12 kB -> ~3 kB on the heater example)."""
    h: dict[str, Any] = r["hitmap"] if isinstance(r.get("hitmap"), dict) else r
    fps = [{k: f.get(k) for k in ("id", "value", "footprint", "side", "bbox") if f.get(k)}
           | {"pad_nets": sorted({str(p.get("net")) for p in f.get("pads") or []
                                  if p.get("net")})}
           for f in h.get("footprints") or []]
    return {"unit": (h.get("frame") or {}).get("unit", "mm"), "bbox": h.get("bbox"),
            "outline": h.get("outline"), "layers": r.get("layers"), "footprints": fps,
            "nets": h.get("nets"), "tracks": len(h.get("tracks") or []),
            "vias": len(h.get("vias") or []), "zones": len(h.get("zones") or [])}


_LINK = {"circuits_link_plan": "link.plan", "circuits_link_study": "link.study_template",
         "circuits_link_temperatures": "link.temperatures"}


def call_tool(c: EngineClient, name: str, a: dict[str, Any]) -> Any:
    if name == "circuits_project_open":
        return c.call("project.open", {"path": a["path"]})
    if name == "circuits_inspect":
        return c.call("inspect", {"id": a["ref"]})
    if name == "circuits_sheet":
        r = c.call("view.sheet", {"svg": False, **({"sheet": a["sheet"]} if a.get("sheet")
                                                   else {})})
        return trim_sheet(r or {})
    if name == "circuits_board":
        return trim_board(c.call("view.board", {"svg": False}) or {})
    if name == "circuits_check":
        r = c.call(f"check.{a['kind']}") or {}
        vs = r.get("violations") or []
        return {**r, "violations": vs[:MAX_VIOLATIONS], "total": len(vs)}
    if name == "circuits_spice":
        started = c.call("spice.run", {"analysis": a["analysis"],
                                       **({"window_s": a["window_s"]} if a.get("window_s")
                                          else {})})
        rid = (started or {}).get("run_id")
        c.wait_for("spice.done", lambda p: p.get("run_id") == rid)
        return _trim_spice(c.call("spice.result", {"run_id": rid}) or {})
    if name == "circuits_wiring":
        return c.call("wiring.get", {"name": a["name"]} if a.get("name") else {})
    if name == "circuits_fw_list":
        return c.call("fw.list")
    if name == "circuits_fw_read":
        return c.call("fw.read", {"name": a["name"], "file": a["file"]})
    if name == "circuits_fw_build":
        return c.call("fw.build", {"name": a["name"], **({"board": a["board"]}
                                                          if a.get("board") else {})})
    if name == "circuits_sim_run":
        return sim_run(c, a)
    if name in _LINK:
        # circuitsd talks to an engine itself (default 7878); point it at the agent's,
        # which differs in evals (private ports) and with a non-default engine.
        if name == "circuits_link_plan":
            return c.call("link.plan", a)  # a dry run against the board only, no engine
        return c.call(_LINK[name], {**a, "engine": os.environ.get("ANVIL_ENGINE_URL",
                                                                  "ws://127.0.0.1:7878")})
    if name == "circuits_power":
        return c.call("power.table", {k: a[k] for k in ("source", "supplies",
                                                        "board_supply_net", "duty") if k in a})
    raise EngineError(f"unknown circuits tool {name}", kind="validation")


def sim_run(c: EngineClient, a: dict[str, Any]) -> dict[str, Any]:
    """One sim.script call: exactly `seconds` of simulated time, inputs applied at their
    simulated at_s, expectations judged by circuitsd."""
    params = {"firmware": a["firmware"], "seconds": float(a["seconds"]),
              "inputs": a.get("inputs") or [], "expect": a.get("expect") or []}
    if a.get("wiring"):
        params["wiring"] = a["wiring"]
    r = c.call("sim.script", params) or {}
    if isinstance(r.get("serial"), str):
        r["serial"] = r["serial"][-4096:]
    return r
