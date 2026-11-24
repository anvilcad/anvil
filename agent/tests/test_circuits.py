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
        elif meth == "sim.start":
            res = {"run_id": "sim-0001", "board": "uno"}
        elif meth == "sim.expect":
            ws.send(json.dumps({"jsonrpc": "2.0", "method": "sim.serial",
                                "params": {"text": "temp 21.5\n"}}))
            res = {"passed": True, "waited_s": 0.4}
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
        "inputs": [{"at_s": 0, "part": "btn1", "control": "pressed", "value": 1}],
        "expect": [{"serial": "temp", "timeout_s": 2}]})
    assert r["serial"] == "temp 21.5\n" and r["expectations"][0]["passed"]
    with pytest.raises(EngineError, match="timed inputs"):
        circuits.call_tool(cc, "circuits_sim_run", {"firmware": "h", "seconds": 2, "inputs": [
            {"at_s": 1.0, "part": "b", "control": "pressed", "value": 1}]})


def test_circuits_calls_proposals() -> None:
    ok = {"title": "Fix debounce", "kind": "circuits_calls",
          "calls": [{"method": "fw.write", "params": {"name": "h", "file": "h.ino", "text": ""}},
                    {"method": "fw.build", "params": {"name": "h"}}]}
    bad = {"title": "Edit KiCad", "kind": "circuits_calls",
           "calls": [{"method": "kicad.write", "params": {}}]}
    props, errors = normalize([ok, bad])
    assert [p["title"] for p in props] == ["Fix debounce"] and "kicad.write" in errors[0]
