"""Turn reduction A-D: the project summary and study_run."""
from __future__ import annotations

import json
import subprocess
import sys

from anvil_agent.context_summary import MAX_BYTES, summarise

MAT = {"id": "steel-304", "name": "Stainless steel AISI 304", "properties": {
    "k": {"row_id": 8, "value": 16.2, "unit": "W/(m*K)", "conditions": {"T": "293 K"},
          "source": "datasheet"},
    "cp": {"row_id": 11, "value": 477.0, "unit": "J/(kg*K)", "source": "from memory"}}}


def _got(parts: int, studies: list[str]) -> dict:
    return {"revision": 7, "stale_studies": ["old"], "document": {
        "name": "p", "parameters": {"h": "100 mm", "w": {"value": "10 mm", "label": "Width"}},
        "parts": [{"id": f"p{i}", "material": "steel-304" if i == 0 else f"m{i}",
                   "features": [{}]} for i in range(parts)],
        "regions": {"p0.top": {"part": "p0", "select": "faces_of:e1.top"}},
        "studies": studies}}


def test_small_project_summary() -> None:
    t = summarise(_got(1, ["heat", "ref", "old"]), {"steel-304": MAT}, "how hot", {"ref"})
    assert t.startswith("Project summary as of revision 7")
    assert "w = 10 mm (Width)" in t and "p0.top = faces_of:e1.top on p0" in t
    assert "heat" in t and "old (stale)" in t and "ref" not in t.replace("refer", "")
    assert "[materials:steel-304#k@8]" in t and "cp = 477 J/(kg*K)" in t
    assert "(unverified source)" in t.split("cp =")[1].splitlines()[0]


def test_big_project_rows_only_for_named_parts_and_cap() -> None:
    mats = {"steel-304": MAT} | {f"m{i}": {**MAT, "id": f"m{i}", "name": f"mat {i}"}
                                 for i in range(1, 9)}
    t = summarise(_got(9, []), mats, "what about part p3?")
    assert "  m3 (" in t and "  steel-304 (" not in t
    assert "no part" in summarise(_got(9, []), mats, "general question")
    huge = _got(400, [f"s{i}" for i in range(400)])
    assert len(summarise(huge, mats, "q").encode()) <= MAX_BYTES


def test_study_run_validates_then_solves(engine_url: str) -> None:
    bad = {"id": "sr-bad", "quantities": [], "equations": [
        {"id": "e", "kind": "pde", "region": "nowhere", "expr": "laplacian(T) = 0"}]}
    good = {"id": "sr-good", "quantities": [{"name": "Q", "kind": "scalar", "unit": "W"}],
            "constants": [{"name": "P", "value": "5 W", "source": "test"}],
            "equations": [{"id": "e", "kind": "algebraic", "expr": "Q = P"}]}
    msgs = [{"jsonrpc": "2.0", "id": i, "method": "tools/call",
             "params": {"name": "study_run", "arguments": {"study": st}}}
            for i, st in ((1, bad), (2, good))]
    p = subprocess.run([sys.executable, "-m", "anvil_agent", "--url", engine_url, "mcp"],
                       input="".join(json.dumps(m) + "\n" for m in msgs),
                       capture_output=True, text=True, timeout=120, check=False)
    r = {x["id"]: x["result"] for x in map(json.loads, p.stdout.splitlines())}
    first = json.loads(r[1]["content"][0]["text"])
    second = json.loads(r[2]["content"][0]["text"])
    assert first["stage"] == "validate" and r[1]["isError"], first
    assert second["stage"] == "solved", second
