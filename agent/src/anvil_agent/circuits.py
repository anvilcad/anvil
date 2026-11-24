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
     "description": "Run firmware on the wiring diagram's board (digital and ideal, like "
                    "Wokwi: no currents, no LED forward drop). inputs [{at_s, part, control, "
                    "value}] (only at_s 0 until circuitsd has timed inputs), expect [{serial?, "
                    "led?, timeout_s}] waits in SIMULATED seconds. Returns serial text (last "
                    "4 kB), the final part states, each expectation {passed, waited_s}. ESP32: "
                    "runs in real time; RTC pins 0, 2, 4, 12-15, 25-27, 32-39 get no internal "
                    "pull-ups in the emulator; I2C reads return 0xFF; no Wi-Fi."},
    {"name": "circuits_power",
     "inputSchema": _obj({"source": {"enum": ["spice", "run", "estimate"]}}, ("source",)),
     "description": "Power per part {ref: {P_W, basis, window, notes}}. RULE: basis "
                    "'estimate' comes from datasheet modes, not the emulator: say so whenever "
                    "you quote it."},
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


def call_tool(c: EngineClient, name: str, a: dict[str, Any]) -> Any:
    if name == "circuits_project_open":
        return c.call("project.open", {"path": a["path"]})
    if name == "circuits_inspect":
        return c.call("inspect", {"id": a["ref"]})
    if name == "circuits_sheet":
        r = c.call("view.sheet", {"svg": False, **({"sheet": a["sheet"]} if a.get("sheet")
                                                   else {})})
        return {k: v for k, v in (r or {}).items() if k not in ("svg", "coords")}
    if name == "circuits_board":
        r = c.call("view.board", {"svg": False})
        return {k: v for k, v in (r or {}).items() if k not in ("svg", "tracks")}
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
    if name == "circuits_power":
        return c.call("power.table", {"source": a["source"]})
    raise EngineError(f"unknown circuits tool {name}", kind="validation")


def sim_run(c: EngineClient, a: dict[str, Any]) -> dict[str, Any]:
    timed = [i for i in a.get("inputs") or [] if float(i.get("at_s", 0) or 0) > 0]
    if timed:
        # sim.input acts immediately and sim.start runs freely: there is no way to place an
        # input at a simulated time from here. Refuse rather than fake the timing.
        raise EngineError("timed inputs (at_s > 0) are not supported yet: circuitsd has no "
                          "timed input; use at_s 0 and expectations, or ask the user",
                          kind="not_supported")
    serial: list[str] = []
    state: dict[str, Any] = {}

    def keep(method: str, params: dict[str, Any]) -> None:
        if "serial" in method and isinstance(params.get("text"), str):
            serial.append(params["text"])
        elif method.startswith("sim."):
            state[method] = params

    prev = c.on_notify
    c.on_notify = keep
    started = c.call("sim.start", {"firmware": a["firmware"],
                                   **({"wiring": a["wiring"]} if a.get("wiring") else {})})
    results = []
    try:
        for i in a.get("inputs") or []:
            c.call("sim.input", {"part": i["part"], "control": i["control"], "value": i["value"]})
        for e in a.get("expect") or []:
            r = c.call("sim.expect", {k: e[k] for k in ("serial", "led", "timeout_s") if k in e})
            results.append({"expect": e, **(r or {})})
        if not a.get("expect"):
            c.call("sim.expect", {"serial": "\u0000never\u0000",
                                  "timeout_s": float(a.get("seconds", 1))})
    except EngineError as exc:
        if exc.kind != "timeout" and "timeout" not in str(exc).lower():
            raise
    finally:
        c.call("sim.stop")
        c.on_notify = prev
    text = "".join(serial)
    return {"run": started, "serial": text[-4096:], "final_state": state,
            "expectations": results}
