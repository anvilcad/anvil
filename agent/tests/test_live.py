"""Integration tests against a real, running engine.

Skipped unless ANVIL_LIVE_URL is set. Point it at a separate engine, not the
user's shared session on 7878 (refused unless ANVIL_LIVE_ALLOW_SHARED=1),
because even put-then-delete leaves entries in the undo history. The tests
read the open project and put/validate/solve/delete `agent-test-` studies;
they never open or create a project.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys

import pytest

from anvil_agent.client import EngineClient
from anvil_agent.methods import METHODS

URL = os.environ.get("ANVIL_LIVE_URL")
# 7878 is the user's shared session: test edits land in their undo history.
# Run against a separate engine (e.g. `uv run anvil-engine serve --port 17878`
# from engine/) unless ANVIL_LIVE_ALLOW_SHARED=1 says otherwise on purpose.
_SHARED = bool(URL) and URL.rstrip("/").endswith(":7878")
pytestmark = [
    pytest.mark.skipif(not URL, reason="ANVIL_LIVE_URL not set"),
    pytest.mark.skipif(_SHARED and os.environ.get("ANVIL_LIVE_ALLOW_SHARED") != "1",
                       reason="refusing the shared engine on 7878; use a separate engine port "
                              "or set ANVIL_LIVE_ALLOW_SHARED=1"),
]


@pytest.fixture()
def client() -> EngineClient:
    with EngineClient(URL) as c:
        yield c  # type: ignore[misc]


def test_engine_implements_every_contract_method(client: EngineClient) -> None:
    served = set(client.call("engine.info")["methods"])
    missing = {m.name for m in METHODS} - served
    assert not missing, f"engine lacks contract methods: {sorted(missing)}"


def test_open_project_has_parts_and_tessellates(client: EngineClient) -> None:
    doc = client.call("project.get")
    doc = doc.get("document", doc)
    assert doc["parts"], "no project open in the engine"
    part = doc["parts"][0]["id"]
    t = client.call("geometry.tessellate", {"part": part})
    assert len(t["positions"]) % 3 == 0 and len(t["indices"]) % 3 == 0
    assert len(t["face_ids"]) == len(t["indices"]) // 3
    assert isinstance(t.get("regions"), dict)
    p = client.call("geometry.pick", {"part": part, "face_index": t["face_ids"][0]})
    assert p["ref"] and p["part"] == part


def test_validate_rejects_bad_dimensions(client: EngineClient) -> None:
    s = {"id": "agent-test-dims", "question": "agent test: must fail validate",
         "parameters": {"a": "1 m", "b": "1 s"},
         "quantities": [{"name": "x", "kind": "scalar", "unit": "m"}],
         "equations": [{"id": "e", "kind": "algebraic", "expr": "x = a + b"}],
         "outputs": [{"quantity": "x", "viz": "value"}], "checks": ["units"]}
    client.call("study.put", {"study": s})
    v = client.call("study.validate", {"id": s["id"]})
    assert v["valid"] is False and v["errors"]


def test_algebraic_solve(client: EngineClient) -> None:
    s = {"id": "agent-test-alg", "question": "agent test: Q = mdot * LHV",
         "parameters": {"mdot": "0.1 g/s"},
         "constants": [{"name": "LHV", "value": "45.7 MJ/kg", "source": "test fixture"}],
         "quantities": [{"name": "Q", "kind": "scalar", "unit": "W"}],
         "equations": [{"id": "e", "kind": "algebraic", "expr": "Q = mdot * LHV"}],
         "outputs": [{"quantity": "Q", "viz": "value", "display_unit": "kW"}],
         "checks": ["units"]}
    client.call("study.put", {"study": s})
    assert client.call("study.validate", {"id": s["id"]})["valid"] is True
    r = client.solve(s["id"])
    assert r["status"] in ("ok", "failed_checks")
    assert r["scalars"]["Q"]["value"] == pytest.approx(4.57, rel=1e-6)


def test_mcp_against_live_engine() -> None:
    msgs = [{"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/call",
             "params": {"name": "region_list", "arguments": {}}}]
    p = subprocess.run([sys.executable, "-m", "anvil_agent", "--url", str(URL), "mcp"],
                       input="".join(json.dumps(m) + "\n" for m in msgs),
                       capture_output=True, text=True, timeout=60, check=False)
    r = {x["id"]: x for x in map(json.loads, p.stdout.splitlines())}[2]["result"]
    assert not r["isError"], r


def test_study_patch_and_delete_live(capsys: pytest.CaptureFixture[str]) -> None:
    from anvil_agent.cli import main

    s = {"id": "agent-test-patch", "question": "agent test: patch",
         "parameters": {"mdot": "0.1 g/s"},
         "constants": [{"name": "LHV", "value": "45.7 MJ/kg", "source": "test fixture"}],
         "quantities": [{"name": "Q", "kind": "scalar", "unit": "W"}],
         "equations": [{"id": "e", "kind": "algebraic", "expr": "Q = mdot * LHV"}],
         "outputs": [{"quantity": "Q", "viz": "value"}], "checks": ["units"]}
    assert main(["--url", str(URL), "-q", "study", "put", json.dumps(s)]) == 0
    capsys.readouterr()
    patch = [{"op": "replace", "path": "/parameters/mdot", "value": "0.2 g/s"}]
    assert main(["--url", str(URL), "--json", "study", "patch", s["id"], json.dumps(patch)]) == 0
    assert json.loads(capsys.readouterr().out)["parameters"]["mdot"] == "0.2 g/s"
    assert main(["--url", str(URL), "-q", "study", "delete", s["id"]]) == 0
