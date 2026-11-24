"""circuits tools against a fake circuitsd speaking its JSON-RPC (AGENT_TOOLS.md)."""
from __future__ import annotations

import json
import socket
import threading

import pytest
from websockets.sync.server import serve

from anvil_agent import circuits
from anvil_agent.client import EngineError
from anvil_agent.proposals import normalize


def _fake(ws) -> None:  # type: ignore[no-untyped-def]
    for raw in ws:
        m = json.loads(raw)
        meth, p, rid = m["method"], m.get("params") or {}, m.get("id")
        res: object = {"ok": True}
        if meth == "circuits.hello":
            res = {"service": "anvil-circuits"}
        elif meth.startswith("link."):
            res = {"method": meth, "engine": p.get("engine"), "link_id": p.get("link_id")}
        elif meth == "inspect":
            res = {"id": p["id"], "value": "4.7k"}
        elif meth == "check.erc":
            res = {"violations": [{"type": "pin", "severity": "error"}] * 60}
        elif meth == "spice.run":
            ws.send(json.dumps({"jsonrpc": "2.0", "id": rid, "result": {"run_id": "r1"}}))
            ws.send(json.dumps({"jsonrpc": "2.0", "method": "spice.done",
                                "params": {"run_id": "r1", "status": "ok"}}))
            continue
        elif meth == "spice.result":
            res = {"balance": {"ok": False}, "vectors": {"v(out)": {
                "unit": "V", "values": [i / 999 for i in range(1000)]}}}
        elif meth == "sim.script":
            res = {"t_sim": p["seconds"], "serial": "x" * 5000 + "temp 21.5\n",
                   "expect": [{**e, "passed": True} for e in p["expect"]], "passed": True,
                   "inputs_seen": p["inputs"]}
        ws.send(json.dumps({"jsonrpc": "2.0", "id": rid, "result": res}))


@pytest.fixture()
def cc(monkeypatch):  # type: ignore[no-untyped-def]
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    srv = serve(_fake, "127.0.0.1", port)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    monkeypatch.setenv("ANVIL_CIRCUITS_URL", f"ws://127.0.0.1:{port}")
    assert circuits.available()
    with circuits.client() as c:
        yield c
    srv.shutdown()


def test_tools(cc) -> None:  # type: ignore[no-untyped-def]
    assert circuits.call_tool(cc, "circuits_inspect", {"ref": "R3"})["value"] == "4.7k"
    chk = circuits.call_tool(cc, "circuits_check", {"kind": "erc"})
    assert len(chk["violations"]) == 50 and chk["total"] == 60
    sp = circuits.call_tool(cc, "circuits_spice", {"analysis": {"type": "tran"}})
    v = sp["vectors"]["v(out)"]
    assert len(v["values"]) == 200 and v["points"] == 1000 and v["max"] == 1.0
    assert v["values"][0] == 0.0 and v["values"][-1] == 1.0 and sp["balance"]["ok"] is False


def test_sim_run(cc) -> None:  # type: ignore[no-untyped-def]
    r = circuits.call_tool(cc, "circuits_sim_run", {
        "firmware": "heater", "seconds": 2,
        "inputs": [{"at_s": 1.0, "part": "btn1", "control": "pressed", "value": 1}],
        "expect": [{"serial": "temp"}]})
    assert r["serial"].endswith("temp 21.5\n") and len(r["serial"]) == 4096
    assert r["passed"] and r["inputs_seen"][0]["at_s"] == 1.0 and r["t_sim"] == 2.0


def test_circuits_calls_proposals() -> None:
    ok = {"title": "Fix debounce", "kind": "circuits_calls",
          "calls": [{"method": "fw.write", "params": {"name": "h", "file": "h.ino", "text": ""}},
                    {"method": "fw.build", "params": {"name": "h"}}]}
    bad = {"title": "Edit KiCad", "kind": "circuits_calls",
           "calls": [{"method": "kicad.write", "params": {}}]}
    props, errors = normalize([ok, bad])
    assert [p["title"] for p in props] == ["Fix debounce"] and "kicad.write" in errors[0]


def test_trim_sheet_and_board() -> None:
    from anvil_agent.circuits import trim_board, trim_sheet

    sheet = {"sheet": "s", "hitmap": {"symbols": [{"id": "R1", "value": "4.7k", "xy": [1, 2],
              "uuid": "u", "pins": [{"num": "1", "net": "/A", "xy": [0, 0]},
                                    {"num": "2", "net": "unconnected-(R1-Pad2)"}]}],
              "labels": [{"text": "A", "net": "/A", "xy": [0, 0]}], "wires": [{"pts": []}]}}
    t = trim_sheet(sheet)
    assert t["symbols"] == [{"id": "R1", "value": "4.7k", "pins": [{"num": "1", "name": None,
                                                                    "net": "/A"}],
                             "unconnected_pins": ["2"]}] and "wires" not in t
    b = trim_board({"layers": ["F.Cu"], "hitmap": {"bbox": [0, 0, 1, 1], "footprints": [
        {"id": "R1", "value": "47", "xy": [1, 1], "pads": [{"net": "+12V"}, {"net": "GND"}]}],
        "tracks": [1, 2], "nets": ["+12V", "GND"]}})
    assert b["footprints"][0] == {"id": "R1", "value": "47", "pad_nets": ["+12V", "GND"]}
    assert b["tracks"] == 2


def test_circuits_project_resolves_link_source(tmp_path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    from anvil_agent import ask as A

    (tmp_path / "electronics" / "blinky").mkdir(parents=True)
    pro = tmp_path / "electronics" / "blinky" / "blinky.kicad_pro"
    pro.write_text("{}")
    doc = {"links": [{"id": "blinky", "service": "anvil-circuits",
                      "source": {"file": "electronics/blinky/blinky.kicad_pcb"}},
                     {"id": "other", "service": "elsewhere", "source": {"file": "x"}}]}

    class Fake:
        def __init__(self, *a, **k):  # type: ignore[no-untyped-def]
            pass

        def __enter__(self):  # type: ignore[no-untyped-def]
            return self

        def __exit__(self, *a):  # type: ignore[no-untyped-def]
            return None

        def call(self, m, p=None):  # type: ignore[no-untyped-def]
            return {"document": doc, "path": str(tmp_path / "p.anvil.json")}

    monkeypatch.setattr(A, "EngineClient", Fake)
    assert A.circuits_project(None, None) == str(pro)
    assert A.circuits_project(None, {"link": "blinky"}) == str(pro)
    assert A.circuits_project(None, {"link": "nope"}) is None


def test_link_tools_pass_the_agents_engine(cc, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    monkeypatch.setenv("ANVIL_ENGINE_URL", "ws://127.0.0.1:17970")
    r = circuits.call_tool(cc, "circuits_link_temperatures", {"link_id": "heater", "study": "s"})
    assert r == {"method": "link.temperatures", "engine": "ws://127.0.0.1:17970",
                 "link_id": "heater"}
    assert circuits.call_tool(cc, "circuits_link_plan", {"link_id": "h", "source": "run"})[
        "engine"] == "ws://127.0.0.1:17970"
    assert circuits.call_tool(cc, "circuits_link_study", {"link_id": "h"})["method"] == \
        "link.study_template"
