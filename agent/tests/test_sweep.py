from __future__ import annotations

import json
from pathlib import Path

import pytest

from anvil_agent.cli import main
from anvil_agent.sweep import SweepError, values_for

STUDY = {
    "id": "sw", "question": "heat",
    "parameters": {"mdot": "0.1 g/s"},
    "constants": [{"name": "LHV", "value": "45.7 MJ/kg", "source": "test"}],
    "quantities": [{"name": "Q", "kind": "scalar", "unit": "W"}],
    "equations": [{"id": "e", "kind": "algebraic", "expr": "Q = mdot * LHV"}],
    "outputs": [{"quantity": "Q", "viz": "value"}],
}


def test_values_for_keeps_units() -> None:
    assert values_for("35:150", "100 W/(m**2*K)") == ["35 W/(m**2*K)", "150 W/(m**2*K)"]
    assert values_for("1 K:3 K:3", "2 K") == ["1 K", "2 K", "3 K"]
    assert values_for("0.1:0.5", {"value": 0.3, "unit": "1"})[1] == {"value": 0.5, "unit": "1"}
    with pytest.raises(SweepError):
        values_for("1:2:1", "1 K")


def test_sweep_end_to_end(capsys: pytest.CaptureFixture[str], engine_url: str,
                          tmp_path: Path) -> None:
    (tmp_path / "s.json").write_text(json.dumps(STUDY))
    assert main(["--url", engine_url, "-q", "study", "put", str(tmp_path / "s.json")]) == 0
    capsys.readouterr()
    code = main(["--url", engine_url, "--json", "-q", "sweep", "sw",
                 "--param", "mdot=0.05:0.2", "--param", "LHV=40:50"])
    rep = json.loads(capsys.readouterr().out)
    assert code == 0 and len(rep["points"]) == 5
    row = rep["summary"][0]
    # Q = mdot*LHV: baseline 4570 W; mdot 0.05..0.2 g/s -> 2285..9140 W; LHV 40..50 -> 4000..5000
    assert row["min"] == pytest.approx(2285) and row["max"] == pytest.approx(9140)
    assert row["dominant"] == "mdot"
    assert main(["--url", engine_url, "--json", "study", "list"]) == 0
    ids = [s["id"] for s in json.loads(capsys.readouterr().out)["studies"]]
    assert "sw" in ids and not [i for i in ids if "~sweep" in i]  # copies cleaned up
    assert main(["--url", engine_url, "--json", "study", "get", "sw"]) == 0
    assert json.loads(capsys.readouterr().out)["study"] == STUDY  # original untouched


def test_bare_name_uses_declared_range(capsys: pytest.CaptureFixture[str], engine_url: str,
                                       tmp_path: Path) -> None:
    st = json.loads(json.dumps(STUDY))
    st["id"] = "sw-range"
    st["constants"][0]["range"] = ["40 MJ/kg", "50 MJ/kg"]
    (tmp_path / "r.json").write_text(json.dumps(st))
    assert main(["--url", engine_url, "-q", "study", "put", str(tmp_path / "r.json")]) == 0
    capsys.readouterr()
    assert main(["--url", engine_url, "--json", "-q", "sweep", "sw-range",
                 "--param", "LHV"]) == 0
    rep = json.loads(capsys.readouterr().out)
    assert rep["params"][0]["values"] == ["40 MJ/kg", "50 MJ/kg"]
    assert rep["summary"][0]["min"] == pytest.approx(4000)
    assert main(["--url", engine_url, "-q", "sweep", "sw-range", "--param", "mdot"]) == 1
    assert "no range" in capsys.readouterr().err


def test_project_param_sweep_is_what_if(capsys: pytest.CaptureFixture[str], engine_url: str,
                                        tmp_path: Path) -> None:
    from anvil_agent.client import EngineClient

    st = {"id": "sw-proj", "quantities": [{"name": "Q", "kind": "scalar", "unit": "W"}],
          "constants": [{"name": "LHV", "value": "45.7 MJ/kg", "source": "test"}],
          "equations": [{"id": "e", "kind": "algebraic", "expr": "Q = mflow * LHV"}],
          "outputs": [{"quantity": "Q", "viz": "value"}]}
    with EngineClient(engine_url) as c:
        c.call("project.new", {"name": "sw"})
        c.call("param.set", {"name": "mflow", "value": "0.1 g/s"})
        c.call("study.put", {"study": st})
    assert main(["--url", engine_url, "--json", "-q", "sweep", "sw-proj",
                 "--param", "mflow=0.05 g/s:0.2 g/s"]) == 0
    rep = json.loads(capsys.readouterr().out)
    assert [p.get("what_if") for p in rep["points"]] == [None, True, True]
    assert rep["summary"][0]["min"] == pytest.approx(2285)
    with EngineClient(engine_url) as c:  # the user's parameter is untouched
        assert c.call("project.get")["document"]["parameters"]["mflow"] == "0.1 g/s"


def test_sweep_reports_progress(capsys: pytest.CaptureFixture[str], engine_url: str,
                                tmp_path: Path) -> None:
    (tmp_path / "s.json").write_text(json.dumps(STUDY))
    assert main(["--url", engine_url, "-q", "study", "put", str(tmp_path / "s.json")]) == 0
    capsys.readouterr()
    assert main(["--url", engine_url, "sweep", "sw", "--param", "mdot=0.05:0.2"]) == 0
    err = capsys.readouterr().err
    assert "solve 1/3: baseline" in err and "solve 3/3: mdot=" in err
    assert "s left" in err  # an ETA once one solve has been timed


def test_engine_sweep_path_marks_unchecked_points() -> None:
    """Contract 56: one study.sweep request; inherited points carry the not-checked note."""
    from anvil_agent.sweep import NOT_CHECKED, sweep

    study = {"id": "h", "constants": [{"name": "h_flame", "value": "150 W/(m**2*K)",
                                       "range": ["50 W/(m**2*K)", "250 W/(m**2*K)"]}]}

    class Fake:
        on_notify = None

        def __init__(self) -> None:
            self.calls: list[tuple[str, dict]] = []

        def call(self, m, p=None):  # type: ignore[no-untyped-def]
            self.calls.append((m, p or {}))
            if m == "study.get":
                return {"study": study}
            if m == "engine.info":
                return {"methods": ["study.sweep", "study.solve"]}
            if m == "study.sweep":
                self.req = p
                return {"sweep_id": "sw1"}
            raise AssertionError(m)

        def wait_for(self, method, match, timeout=None):  # type: ignore[no-untyped-def]
            assert method == "study.sweep_done" and match({"sweep_id": "sw1"})
            n = len(self.req["points"])
            conv = ["checked"] + ["inherited"] * (n - 2) + ["checked"]
            return {"sweep_id": "sw1", "status": "ok", "points": [
                {"index": i, "status": "ok", "checks": [], "convergence": conv[i],
                 "outputs": {"T_flange": {"unit": "degC", "initial": 20, "final": 400 + i,
                                          "max": 427 + i, "min": 20, "t_max": 13.0}}}
                for i in range(n)]}

    c = Fake()
    rep = sweep(c, "h", ["h_flame=50 W/(m**2*K):250 W/(m**2*K):3"])  # type: ignore[arg-type]
    assert rep["engine_sweep"] and rep["sweep_id"] == "sw1"
    assert not [m for m, _ in c.calls if m in ("study.put", "study.solve")]  # no copies, one call
    assert c.req["points"][0] == {"overrides": {}}
    assert c.req["points"][1]["overrides"] == {"h_flame": "50 W/(m**2*K)"}
    mid = [p for p in rep["points"] if p["convergence"] == "inherited"]
    assert mid and all(NOT_CHECKED in p["note"] for p in mid)
    assert rep["points"][0]["outputs"]["max(T_flange)"] == {"value": 427.0, "unit": "degC",
                                                           "t": 13.0}
    assert rep["summary"] and rep["convergence"]["inherited"] == [p["k"] for p in mid]


def test_grid_sweep_and_table_on_the_engine_path() -> None:
    """exo-trial batch 5: every combination of two axes, a joint range, a 2-D table."""
    from anvil_agent.sweep import NOT_CHECKED, grid_sweep, render_table

    study = {"id": "g", "constants": [{"name": "a", "value": "1 W"}, {"name": "b", "value": "2 W"}]}

    class Fake:
        on_notify = None

        def call(self, m, p=None):  # type: ignore[no-untyped-def]
            if m == "study.get":
                return {"study": study}
            if m == "engine.info":
                return {"methods": ["study.sweep"]}
            if m == "study.sweep":
                self.req = p
                return {"sweep_id": "sw"}
            raise AssertionError(m)

        def wait_for(self, method, match, timeout=None):  # type: ignore[no-untyped-def]
            pts = []
            for i, pt in enumerate(self.req["points"]):
                o = pt["overrides"]
                a = float(str(o.get("a", "1 W")).split()[0])
                b = float(str(o.get("b", "2 W")).split()[0])
                pts.append({"index": i, "status": "ok", "checks": [],
                            "convergence": "checked" if i < 3 else "inherited",
                            "outputs": {"Q": {"value": a + 10 * b, "unit": "W"}}})
            return {"sweep_id": "sw", "status": "ok", "points": pts}

    c = Fake()
    rep = grid_sweep(c, "g", ["a=1 W:3 W:3", "b=2 W:4 W:2"], workers=2)  # type: ignore[arg-type]
    assert c.req["parallel"] == 2
    assert len(c.req["points"]) == 1 + 3 * 2 - 1           # baseline once, not twice
    row = rep["summary"][0]
    assert row["min"] == 21.0 and row["max"] == 43.0 and "joint range" in row["text"]
    t = row["table"]
    assert t["rows"] == "a" and t["cols"] == "b" and len(t["cells"]) == 3
    assert "Q [W]" in render_table(row)
    assert any(p.get("note") == NOT_CHECKED for p in rep["points"])


def test_mcp_sweep_output_keeps_convergence_notes(monkeypatch) -> None:
    """The not-convergence-checked note must reach the model (it was dropped once)."""
    from anvil_agent import mcp_server as M
    from anvil_agent import sweep as S

    fake = {"summary": [], "sweep_id": "sw", "convergence": {"inherited": [1]},
            "points": [{"k": 1, "param": "h", "value": "2 mm", "status": "ok", "outputs": {},
                        "convergence": "inherited", "note": S.NOT_CHECKED}]}
    monkeypatch.setattr(S, "sweep", lambda *a, **k: fake)
    srv = M.Server.__new__(M.Server)
    srv.hidden = set()
    srv.client = None  # type: ignore[assignment]
    out = json.loads(srv._sweep({"id": "x", "params": ["h=1 mm:3 mm"]})["content"][0]["text"])
    assert out["sweep_id"] == "sw" and out["points"][0]["note"] == S.NOT_CHECKED


def test_algebraic_sweeps_ask_for_one_worker() -> None:
    from anvil_agent.sweep import _default_parallel

    alg = {"equations": [{"kind": "algebraic", "expr": "Q = P"}]}
    pde = {"equations": [{"kind": "pde", "expr": "div(k*grad(T)) = 0"}]}
    assert _default_parallel(alg, None) == 1
    assert _default_parallel(pde, None) == "auto"
    assert _default_parallel(alg, 3) == 3          # an explicit choice is honoured


def test_all_failed_sweep_carries_the_reasons(monkeypatch) -> None:
    """exo-trial batch 9: an all-failed sweep must say why, in the engine's words."""
    from anvil_agent import mcp_server as M
    from anvil_agent import sweep as S

    pts = [{"k": i, "param": "h", "value": f"{i} mm", "status": "error",
            "error": "budget: needs 1.4 GiB, 1.0 available", "outputs": {}} for i in range(3)]
    monkeypatch.setattr(S, "sweep", lambda *a, **k: {"summary": [], "points": pts})
    srv = M.Server.__new__(M.Server)
    srv.hidden = set()
    srv.client = None  # type: ignore[assignment]
    out = json.loads(srv._sweep({"id": "x", "params": ["h=1 mm:3 mm"]})["content"][0]["text"])
    assert out["all_failed"] and out["reasons"] == ["budget: needs 1.4 GiB, 1.0 available"]
    assert "All 3 sweep points failed" in out["say"]


def test_split_reads_value_dicts() -> None:
    """exo-trial F7: {value: "20.0", source} failed with 'cannot read a number'."""
    from anvil_agent.sweep import _split

    assert _split({"value": "20.0", "source": "user"}) == (20.0, "")
    assert _split({"value": 3, "unit": "s"}) == (3.0, "s")
    assert _split({"value": "20 mm"}) == (20.0, "mm")
    assert _split({"value": "5", "unit": "W"}) == (5.0, "W")
    assert _split("2 mm") == (2.0, "mm")
