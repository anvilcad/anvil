from __future__ import annotations

import json
import re
import subprocess
import sys

from anvil_agent.ask import SourceAudit
from anvil_agent.mcp_server import tool_list
from anvil_agent.methods import METHODS

AGENT_TOOLS = {"study_sweep", "view_snapshot", "mechanism_fetch", "document_fetch", "examples", "example_study", "bom", "proposal_check", "study_run", "params_set", "features_add", "assembly_seat"}  # agent-layer tools, not engine methods


def test_tool_names_are_claude_safe() -> None:
    tools = tool_list()
    assert len(tools) == len([m for m in METHODS if m.mcp]) + len(AGENT_TOOLS)
    assert AGENT_TOOLS <= {t["name"] for t in tools}
    assert "history_undo" not in {t["name"] for t in tools}
    for t in tools:
        assert re.fullmatch(r"[A-Za-z0-9_-]{1,64}", t["name"])
        assert t["inputSchema"]["type"] == "object"


def test_stdio_session(engine_url: str) -> None:
    msgs = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize",
         "params": {"protocolVersion": "2025-06-18"}},
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
        {"jsonrpc": "2.0", "id": 3, "method": "tools/call",
         "params": {"name": "materials_get", "arguments": {"id": "butane"}}},
        {"jsonrpc": "2.0", "id": 4, "method": "tools/call",
         "params": {"name": "study_validate", "arguments": {"id": "missing"}}},
        {"jsonrpc": "2.0", "id": 5, "method": "nope"},
    ]
    p = subprocess.run([sys.executable, "-m", "anvil_agent", "--url", engine_url, "mcp"],
                       input="".join(json.dumps(m) + "\n" for m in msgs),
                       capture_output=True, text=True, timeout=60, check=False)
    replies = {r["id"]: r for r in map(json.loads, p.stdout.splitlines())}
    assert set(replies) == {1, 2, 3, 4, 5}
    assert replies[1]["result"]["protocolVersion"] == "2025-06-18"
    assert len(replies[2]["result"]["tools"]) == len([m for m in METHODS if m.mcp]) + len(AGENT_TOOLS)
    ok = replies[3]["result"]
    assert not ok["isError"] and "lhv" in ok["content"][0]["text"]
    bad = replies[4]["result"]
    assert bad["isError"] and "validation" in bad["content"][0]["text"]
    assert replies[5]["error"]["code"] == -32601


def test_source_audit_flags_unfetched_citation() -> None:
    a = SourceAudit()
    a.see({"type": "tool_call", "id": "f", "tool": "WebFetch",
           "input": {"url": "https://www.example.org/table"}})
    for i, url in (("1", "https://example.org/table/"), ("2", "https://never-opened.org/x")):
        a.see({"type": "tool_call", "id": i, "tool": "materials_put",
               "input": {"record": {"material_id": "m", "property": "k",
                                    "source": f"{url} (row 3)"}}})
    a.see({"type": "tool_result", "id": "2", "tool": "materials_put", "is_error": False})
    a.see({"type": "tool_result", "id": "1", "tool": "materials_put", "is_error": False})
    ev = a.event()
    assert [r["fetched"] for r in ev["rows"]] == [False, True]
    assert ev["unverified"][0]["source_url"] == "https://never-opened.org/x"


def test_hidden_study_is_invisible(engine_url: str) -> None:
    import os
    study = {"id": "secret", "quantities": [], "equations": []}
    msgs = [
        {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
         "params": {"name": "study_put", "arguments": {"study": study}}},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/call",
         "params": {"name": "study_get", "arguments": {"id": "secret"}}},
        {"jsonrpc": "2.0", "id": 3, "method": "tools/call",
         "params": {"name": "study_list", "arguments": {}}},
    ]
    # Put it with an unrestricted session first, then look with a restricted one.
    subprocess.run([sys.executable, "-m", "anvil_agent", "--url", engine_url, "mcp"],
                   input=json.dumps(msgs[0]) + "\n", capture_output=True, text=True,
                   timeout=60, check=True)
    env = {**os.environ, "ANVIL_MCP_HIDE_STUDIES": "secret"}
    p = subprocess.run([sys.executable, "-m", "anvil_agent", "--url", engine_url, "mcp"],
                       input="".join(json.dumps(m) + "\n" for m in msgs[1:]), env=env,
                       capture_output=True, text=True, timeout=60, check=False)
    r = {x["id"]: x["result"] for x in map(json.loads, p.stdout.splitlines())}
    assert r[2]["isError"] and "not available" in r[2]["content"][0]["text"]
    assert "secret" not in r[3]["content"][0]["text"]


def test_research_put_requires_fetched_url(engine_url: str, tmp_path) -> None:  # type: ignore[no-untyped-def]
    import os
    ledger = tmp_path / "fetched"
    ledger.write_text("example.org/fetched-page\n")
    rec = {"material_id": "m", "kind": "solid", "property": "k", "value": 1, "unit": "W/(m*K)",
           "conditions": {"grade": "test grade M"}}
    msgs = [{"jsonrpc": "2.0", "id": i, "method": "tools/call",
             "params": {"name": "materials_put", "arguments": {"record": {**rec, "source": src}}}}
            for i, src in ((1, "https://www.example.org/fetched-page/ (table 2)"),
                           (2, "https://example.org/never-opened"), (3, "Incropera Table A.1"))]
    env = {**os.environ, "ANVIL_MCP_FETCH_LEDGER": str(ledger)}
    p = subprocess.run([sys.executable, "-m", "anvil_agent", "--url", engine_url, "mcp"],
                       input="".join(json.dumps(m) + "\n" for m in msgs), env=env,
                       capture_output=True, text=True, timeout=60, check=False)
    r = {x["id"]: x["result"] for x in map(json.loads, p.stdout.splitlines())}
    assert not r[1]["isError"]
    assert r[2]["isError"] and "not fetched" in r[2]["content"][0]["text"]
    assert r[3]["isError"] and "URL" in r[3]["content"][0]["text"]


def test_view_snapshot_returns_image_content(engine_url: str) -> None:
    import base64
    png = base64.b64encode(b"\x89PNG\r\n\x1a\nfake").decode()
    set_ = {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
            "params": {"name": "view_snapshot", "arguments": {}}}
    from anvil_agent.client import EngineClient
    with EngineClient(engine_url) as c:
        c.call("annotations.set", {"items": [{"id": "a1", "kind": "circle",
                                              "faces": [{"part": "nozzle", "ref": "e1.top"}],
                                              "note": "thicker"}],
                                   "snapshot": png})
    p = subprocess.run([sys.executable, "-m", "anvil_agent", "--url", engine_url, "mcp"],
                       input=json.dumps(set_) + "\n", capture_output=True, text=True,
                       timeout=60, check=False)
    r = json.loads(p.stdout.splitlines()[0])["result"]
    assert r["content"][0] == {"type": "image", "data": png, "mimeType": "image/png"}
    with EngineClient(engine_url) as c:
        c.call("annotations.clear")


def test_source_audit_checks_urls_in_the_answer_text() -> None:
    a = SourceAudit()
    a.see({"type": "tool_call", "id": "f", "tool": "WebFetch",
           "input": {"url": "https://www.law.cornell.edu/cfr/text/49/178.33a-8"}})
    ev = a.event("Read on [LII](https://www.law.cornell.edu/cfr/text/49/178.33a-8). "
                 "A paper says 12 bar (https://www.sciencedirect.com/science/article/abs/pii/X).")
    assert ev["text_unopened"] == ["https://www.sciencedirect.com/science/article/abs/pii/X"]


def test_region_set_names_any_face_but_never_redefines(engine_url: str) -> None:
    from anvil_agent.client import EngineClient

    with EngineClient(engine_url) as c:
        c.call("project.new", {"name": "rg"})
        c.call("part.add", {"id": "plate", "material": "brass-c360"})
    msgs = [{"jsonrpc": "2.0", "id": i, "method": "tools/call",
             "params": {"name": "region_set", "arguments": a}} for i, a in (
        (1, {"name": "plate.top", "part": "plate", "select": "faces_of:e1.top"}),
        (2, {"name": "plate.bottom", "part": "plate", "select": "faces_of:e1.bottom"}),
        (3, {"name": "plate.top", "part": "plate", "select": "faces_of:e1.bottom"}))]
    p = subprocess.run([sys.executable, "-m", "anvil_agent", "--url", engine_url, "mcp"],
                       input="".join(json.dumps(m) + "\n" for m in msgs),
                       capture_output=True, text=True, timeout=60, check=False)
    r = {x["id"]: x["result"] for x in map(json.loads, p.stdout.splitlines())}
    assert not r[1]["isError"], r[1]                                   # unmarked: allowed (r57)
    assert not r[2]["isError"], r[2]
    assert r[3]["isError"] and "already exists" in r[3]["content"][0]["text"]


def test_mechanism_fetch_converts_and_stores(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    from anvil_agent import mechanisms as M

    yaml = "phases:\n- name: gas\nspecies:\n- name: H2\n"
    monkeypatch.setattr(M, "_download", lambda url: yaml.encode())

    class Fake:
        def call(self, method, params):  # type: ignore[no-untyped-def]
            assert method == "mechanisms.put" and params["licence"] == "unknown"
            return {"name": params["name"], "sha256": "x", "species_count": 1}

    from pathlib import Path
    got = M.fetch_and_store(Fake(), Path("."), name="m", url="https://e.org/m.yaml", source="s")
    assert got["format"] == "Cantera YAML as published" and got["fetched_from"].endswith("m.yaml")


def test_ck2yaml_input_has_bom_stripped(monkeypatch, tmp_path) -> None:  # type: ignore[no-untyped-def]
    from anvil_agent import mechanisms as M

    seen = {}

    def fake_run(args, **kw):  # type: ignore[no-untyped-def]
        for a in args:
            if a.startswith("--thermo="):
                seen["thermo"] = open(a.split("=", 1)[1], "rb").read()
            if a.startswith("--output="):
                open(a.split("=", 1)[1], "w").write("phases: []\nspecies: []\n")
        class R:
            returncode, stdout, stderr = 0, "", ""
        return R()

    tool = tmp_path / "engine" / ".venv" / "bin"
    tool.mkdir(parents=True)
    (tool / "python").write_text("")
    monkeypatch.setattr(M.subprocess, "run", fake_run)
    M._ck2yaml(tmp_path, b"ELEMENTS", b"\xef\xbb\xbfTHERMO", None)
    assert seen["thermo"] == b"THERMO"


def test_cut_transport_handles_crlf_and_reports() -> None:
    from anvil_agent.mechanisms import cut_transport

    kept, dropped = cut_transport(b"H2 1 38.0\r\nEND\r\nH2 H2 -9.9 2.0\r\nENDDIFF\r\n")
    assert kept.endswith(b"END\r\n") and dropped == 2
    assert cut_transport(b"H2 1 38.0\nEND\n") == (b"H2 1 38.0\nEND\n", 0)


def test_research_document_fetch_and_grade_checks(engine_url: str, tmp_path) -> None:  # type: ignore[no-untyped-def]
    """A PDF read through document_fetch can be cited; M2's mistakes are refused."""
    import http.server
    import os
    import threading

    from test_documents import SHEET

    class H(http.server.BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            self.send_response(200)
            self.send_header("Content-Length", str(len(SHEET)))
            self.end_headers()
            self.wfile.write(SHEET)

        def log_message(self, *a: object) -> None:
            pass

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{srv.server_address[1]}/copa.pdf"
    ledger = tmp_path / "fetched"
    ledger.write_text("")
    copa = "Polymaker PolyMide CoPA (PA6/PA66 copolymer, NOT PA12)"

    def put(i: int, mid: str, grade: str, prop: str = "E") -> dict:
        return {"jsonrpc": "2.0", "id": i, "method": "tools/call", "params": {
            "name": "materials_put", "arguments": {"record": {
                "material_id": mid, "kind": "solid", "property": prop, "value": 2703,
                "unit": "MPa", "conditions": {"grade": grade},
                "source": f"{url}#page=2 (Mechanical, X-Y)"}}}}

    msgs = [put(1, "pa-copa-fdm", copa),  # before the fetch: not a source yet
            {"jsonrpc": "2.0", "id": 2, "method": "tools/call",
             "params": {"name": "document_fetch", "arguments": {"url": url}}},
            put(3, "pa12-fdm", copa), put(4, "pa-copa-fdm", copa),
            put(5, "pa-copa-fdm", "Polymaker PolyMide PA6-CF", "rho")]
    env = {**os.environ, "ANVIL_MCP_FETCH_LEDGER": str(ledger)}
    try:
        p = subprocess.run([sys.executable, "-m", "anvil_agent", "--url", engine_url, "mcp"],
                           input="".join(json.dumps(m) + "\n" for m in msgs), env=env,
                           capture_output=True, text=True, timeout=60, check=False)
    finally:
        srv.shutdown()
    r = {x["id"]: x["result"] for x in map(json.loads, p.stdout.splitlines())}
    text = {i: r[i]["content"][0]["text"] for i in r}
    assert r[1]["isError"] and "document_fetch" in text[1]
    if "cannot read PDFs" in text[2]:
        return  # no extractor on this machine: the rest needs the read
    assert not r[2]["isError"] and json.loads(text[2])["pages_total"] == 2
    assert r[3]["isError"] and "NOT PA12" in text[3]
    assert not r[4]["isError"], text[4]
    assert r[5]["isError"] and "another grade" in text[5]


def test_set_class_is_research_only_and_cited(engine_url: str, tmp_path) -> None:  # type: ignore[no-untyped-def]
    import os

    ledger = tmp_path / "fetched"
    ledger.write_text("example.org/tds.pdf\n")
    put = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {
        "name": "materials_put", "arguments": {"record": {
            "material_id": "cf-test", "kind": "solid", "property": "rho", "value": 1.17,
            "unit": "g/cm**3", "conditions": {"grade": "Test PA6-CF"},
            "source": "https://example.org/tds.pdf#page=1 (density)"}}}}

    def cls(i: int, src: str) -> dict:
        return {"jsonrpc": "2.0", "id": i, "method": "tools/call", "params": {
            "name": "materials_set_class", "arguments": {
                "id": "cf-test", "class": "composite", "source": src}}}

    good = 'https://example.org/tds.pdf#page=1 ("a carbon fiber reinforced PA6 filament")'

    def run(msgs: list, env: dict) -> dict:
        p = subprocess.run([sys.executable, "-m", "anvil_agent", "--url", engine_url, "mcp"],
                           input="".join(json.dumps(m) + "\n" for m in msgs), env=env,
                           capture_output=True, text=True, timeout=60, check=False)
        return {x["id"]: x["result"] for x in map(json.loads, p.stdout.splitlines())}

    ask = run([cls(9, good)], dict(os.environ))
    assert ask[9]["isError"] and "research sessions" in ask[9]["content"][0]["text"]
    r = run([put, cls(2, "https://example.org/other.pdf (says composite)"), cls(3, good)],
            {**os.environ, "ANVIL_MCP_FETCH_LEDGER": str(ledger)})
    assert not r[1]["isError"]
    assert r[2]["isError"] and "not fetched" in r[2]["content"][0]["text"]
    assert not r[3]["isError"], r[3]["content"][0]["text"]
