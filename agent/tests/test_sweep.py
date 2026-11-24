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
