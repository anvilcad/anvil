from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from anvil_agent.cli import _build_parser, main
from anvil_agent.methods import METHODS

FUEL = {
    "id": "fuel", "question": "heat at 0.1 g/s",
    "parameters": {"mdot": "0.1 g/s"},
    "constants": [{"name": "LHV", "source": "materials:butane#lhv"}],
    "quantities": [{"name": "Q", "kind": "scalar", "unit": "W"}],
    "equations": [{"id": "fuel", "kind": "algebraic", "expr": "Q = mdot * LHV"}],
    "outputs": [{"quantity": "Q", "viz": "value", "display_unit": "kW"}],
    "checks": ["units"],
}


def run(capsys: pytest.CaptureFixture[str], url: str, *argv: str) -> tuple[int, str, str]:
    code = main(["--url", url, *argv])
    out, err = capsys.readouterr()
    return code, out, err


def test_every_contract_method_has_a_subcommand() -> None:
    parser = _build_parser()
    for m in METHODS:
        argv = [m.group, m.verb.replace("_", "-")]
        for a in m.args:
            if a.required and a.kind != "bool":  # bools are --flags
                argv.append({"int": "1", "json": "{}"}.get(a.kind, "x"))
        ns = parser.parse_args(argv)
        assert ns.method == m.name


def test_usage_error_exit_2() -> None:
    assert main(["study", "validate"]) == 2


def test_unreachable_engine_exit_1(capsys: pytest.CaptureFixture[str]) -> None:
    code, _, err = run(capsys, "ws://127.0.0.1:1", "project", "get")
    assert code == 1 and "transport" in err


def test_round_trip(capsys: pytest.CaptureFixture[str], engine_url: str, torch_project: Path,
                    tmp_path: Path) -> None:
    code, out, _ = run(capsys, engine_url, "--json", "project", "open", str(torch_project))
    assert code == 0 and [p["id"] for p in json.loads(out)["document"]["parts"]] == ["nozzle"]
    study = tmp_path / "fuel.json"
    study.write_text(json.dumps(FUEL))
    assert run(capsys, engine_url, "study", "put", str(study))[0] == 0
    _, out, _ = run(capsys, engine_url, "study", "validate", "fuel", "--json")
    assert json.loads(out)["valid"] is True
    code, out, err = run(capsys, engine_url, "study", "solve", "fuel", "--json")
    res = json.loads(out)
    assert code == 0 and res["status"] == "ok"
    # 1e-4 kg/s * 45.7 MJ/kg (mock seed) = 4.57 kW
    assert res["scalars"]["Q"] == {"value": pytest.approx(4.57), "unit": "kW"}
    # exo-trial M24: with --json, progress is off unless -v (agent shells merge stderr in).
    assert "[done ]" not in err and json.loads(out)["status"] == "ok"
    _, _, err_v = run(capsys, engine_url, "study", "solve", "fuel", "--json", "-v")
    assert "[done ]" in err_v


def test_dimension_error_is_reported(capsys: pytest.CaptureFixture[str], engine_url: str,
                                     tmp_path: Path) -> None:
    bad = {**FUEL, "id": "bad",
           "equations": [{"id": "fuel", "kind": "algebraic", "expr": "Q = mdot + LHV"}]}
    (tmp_path / "bad.json").write_text(json.dumps(bad))
    run(capsys, engine_url, "study", "put", str(tmp_path / "bad.json"))
    _, out, _ = run(capsys, engine_url, "--json", "study", "validate", "bad")
    v = json.loads(out)
    assert v["valid"] is False and v["errors"][0]["kind"] == "units"
    code, _, err = run(capsys, engine_url, "study", "solve", "bad")
    assert code == 1 and "validation" in err


def test_call_and_open_params(capsys: pytest.CaptureFixture[str], engine_url: str) -> None:
    code, out, _ = run(capsys, engine_url, "--json", "call", "materials.search", '{"q":"brass"}')
    res = json.loads(out)["results"]
    assert code == 0 and res == [{"id": "brass-c360", "kind": "solid", "name": "brass-c360",
                                  "properties": 3}]
    code, _, _ = run(capsys, engine_url, "ui", "highlight", '{"regions":["nozzle.bore"]}')
    assert code == 0


def test_study_patch(capsys: pytest.CaptureFixture[str], engine_url: str, tmp_path: Path) -> None:
    (tmp_path / "s.json").write_text(json.dumps({**FUEL, "id": "patchme"}))
    run(capsys, engine_url, "study", "put", str(tmp_path / "s.json"))
    proposal = {"rows": [], "proposal": {"study_id": "patchme", "patch": [
        {"op": "replace", "path": "/parameters/mdot", "value": "0.2 g/s"},
        {"op": "add", "path": "/checks/-", "value": "energy_balance"}]}}
    (tmp_path / "p.json").write_text(json.dumps(proposal))
    code, out, _ = run(capsys, engine_url, "--json", "study", "patch", "patchme",
                       str(tmp_path / "p.json"))
    assert code == 0 and json.loads(out)["parameters"]["mdot"] == "0.2 g/s"
    _, out, _ = run(capsys, engine_url, "--json", "study", "get", "patchme")
    assert json.loads(out)["study"]["checks"] == ["units", "energy_balance"]
    bad = [{"op": "remove", "path": "/nope"}]
    code, _, err = run(capsys, engine_url, "study", "patch", "patchme", json.dumps(bad))
    assert code == 1 and "unchanged" in err


def test_project_params_resolve_before_materials(capsys: pytest.CaptureFixture[str],
                                                 engine_url: str, torch_project: Path,
                                                 tmp_path: Path) -> None:
    # Contract section 10: project parameters come before material properties.
    run(capsys, engine_url, "project", "open", str(torch_project))
    run(capsys, engine_url, "param", "set", "k", "2 W/(m*K)")
    s = {"id": "order", "quantities": [{"name": "x", "kind": "scalar", "unit": "W/(m*K)"}],
         "equations": [{"id": "e", "kind": "algebraic", "region": "nozzle", "expr": "x = k"}],
         "outputs": [{"quantity": "x", "viz": "value"}]}
    (tmp_path / "o.json").write_text(json.dumps(s))
    run(capsys, engine_url, "study", "put", str(tmp_path / "o.json"))
    code, out, _ = run(capsys, engine_url, "--json", "study", "solve", "order")
    assert code == 0 and json.loads(out)["scalars"]["x"]["value"] == pytest.approx(2.0)


def test_study_delete(capsys: pytest.CaptureFixture[str], engine_url: str, tmp_path: Path) -> None:
    (tmp_path / "d.json").write_text(json.dumps({**FUEL, "id": "deleteme"}))
    run(capsys, engine_url, "study", "put", str(tmp_path / "d.json"))
    assert run(capsys, engine_url, "study", "delete", "deleteme")[0] == 0
    code, _, err = run(capsys, engine_url, "study", "get", "deleteme")
    assert code == 1 and "no study" in err


def test_materials_get_all_rows(capsys: pytest.CaptureFixture[str], engine_url: str) -> None:
    code, out, _ = run(capsys, engine_url, "--json", "materials", "get", "brass-c360",
                       "--all-rows")
    assert code == 0 and isinstance(json.loads(out)["properties"]["k"], list)
    code, out, _ = run(capsys, engine_url, "--json", "materials", "get", "brass-c360")
    assert code == 0 and isinstance(json.loads(out)["properties"]["k"], dict)


def test_relative_paths_are_sent_absolute(tmp_path, monkeypatch, engine_url) -> None:  # type: ignore[no-untyped-def]
    """A trial user's `project save --path design/x.anvil.json` landed in the engine's cwd."""
    import json as _json

    from anvil_agent.cli import absolutize_paths, main

    assert absolutize_paths({"path": "design/x.anvil.json"}, tmp_path) == \
        {"path": str(tmp_path / "design/x.anvil.json")}
    assert absolutize_paths({"path": "/abs/x"}, tmp_path) == {"path": "/abs/x"}
    assert absolutize_paths({"link": {"source": {"file": "e/b.kicad_pcb"}}}, tmp_path) == \
        {"link": {"source": {"file": "e/b.kicad_pcb"}}}        # nested: relative on purpose
    assert absolutize_paths({"spec_file": "https://x.org/a"}, tmp_path)["spec_file"].startswith("https")

    # End to end through the CLI against the mock engine: save then open, both relative.
    monkeypatch.chdir(tmp_path)
    (tmp_path / "design").mkdir()
    assert main(["--url", engine_url, "-q", "project", "new", "--name", "rel"]) == 0
    assert main(["--url", engine_url, "-q", "project", "save", "--path", "design/x.anvil.json"]) == 0
    assert (tmp_path / "design" / "x.anvil.json").exists()
    assert main(["--url", engine_url, "-q", "project", "open", "design/x.anvil.json"]) == 0


def test_no_user_facing_text_cites_the_contract() -> None:
    """exo-trial report: help text cited "contract 37/43/56, section 9/17", which users
    cannot read. Walk every parser and argument help string."""
    import argparse
    import re

    from anvil_agent.cli import _build_parser

    bad = re.compile(r"contract\s*(section\s*)?\d|\bsection\s*\d|§|\bCR-\w|CONTRACT\.md",
                     re.IGNORECASE)
    found = []

    def walk(p: argparse.ArgumentParser, path: str) -> None:
        for text in (p.description, p.epilog):
            if text and bad.search(text):
                found.append((path, text))
        for act in p._actions:
            if act.help and act.help != argparse.SUPPRESS and bad.search(str(act.help)):
                found.append((f"{path} {'/'.join(act.option_strings) or act.dest}", act.help))
            if isinstance(act, argparse._SubParsersAction):
                for choice in act._choices_actions:
                    if choice.help and bad.search(str(choice.help)):
                        found.append((f"{path} {choice.dest}", choice.help))
                for name, sp in act.choices.items():
                    walk(sp, f"{path} {name}")

    walk(_build_parser(), "anvil")
    assert not found, found


def test_render_feature_ops() -> None:
    import pytest

    from anvil_agent.cli import _UsageError, render_ops

    ref = {"ops": {"extrude": {"doc": "Push a sketch.", "fields": {
        "sketch": {"kind": "string", "required": True, "doc": "the sketch"},
        "direction": {"kind": "enum", "values": ["one", "both"], "required": False,
                      "default": "one"}},
        "one_of": [["distance", "until"]], "example": {"op": "extrude", "sketch": "s1"}},
        "hole": {"doc": "Drill a hole.", "fields": {}}},
        "generic_fields": ["id", "op"], "kinds": "length  a length: \"12 mm\""}
    lst = render_ops(ref, None)
    assert "extrude  Push a sketch." in lst and "hole" in lst
    one = render_ops(ref, "extrude")
    assert "sketch" in one and "required" in one and "enum (one | both)" in one
    assert 'default "one"' in one and "exactly one of: distance, until" in one
    assert '{"op": "extrude", "sketch": "s1"}' in one and "12 mm" in one
    with pytest.raises(_UsageError, match="no feature op 'extruder'"):
        render_ops(ref, "extruder")


def test_study_document_detection(tmp_path) -> None:  # type: ignore[no-untyped-def]
    """exo-trial F1: a study document passed to study validate is read, not looked up."""
    import json as _json

    from anvil_agent.cli import _study_document

    doc = {"id": "s", "equations": []}
    f = tmp_path / "s.json"
    f.write_text(_json.dumps(doc))
    assert _study_document("heat") is None                       # an id
    assert _study_document(_json.dumps(doc)) == doc               # inline
    assert _study_document(str(f)) == doc                         # a .json file
    assert _study_document("@" + str(f)) == doc                   # @file
    assert _study_document(_json.dumps({"study": doc})) == doc    # study.get's shape


def test_progress_from_other_clients_is_not_printed(capsys) -> None:  # type: ignore[no-untyped-def]
    """exo-trial batch 7: broadcasts from another client's solve must not show."""
    from anvil_agent.cli import _ids_of_interest

    assert _ids_of_interest({"id": "heat"}) == {"heat"}
    assert _ids_of_interest({"study": {"id": "s2", "equations": []}}) == {"s2"}
    assert _ids_of_interest({"name": "x"}) == {"\0none"}


def test_workshop_put_help_example_is_a_valid_profile() -> None:
    """trial2: the help gave no shape. Its example must stay valid JSON in the contract's shape
    (checked on a live engine at 5ebc4fe when written: workshop.put accepted it)."""
    import json

    from anvil_agent.methods import WORKSHOP_DOC

    ex = json.loads(WORKSHOP_DOC.split("A complete example:")[1].split("Fields:")[0])
    kinds = {"printer_fdm", "printer_resin", "cnc_mill", "lathe", "laser", "welder", "soldering",
             "furnace", "hand"}
    assert all(m["kind"] in kinds for m in ex["machines"])
    assert all(set(s) == {"skill", "level"} and s["level"] in
               {"none", "basic", "competent", "expert"} for s in ex["skills"])


def test_study_functions_on_an_older_engine(engine_url: str, capsys) -> None:  # type: ignore[no-untyped-def]
    """The mock engine predates engine.study_functions: the CLI says so in words."""
    from anvil_agent.cli import main

    assert main(["--url", engine_url, "study", "functions"]) == 1
    assert "older than the function list" in capsys.readouterr().err


def test_study_functions_prints_the_catalogue(monkeypatch, capsys) -> None:  # type: ignore[no-untyped-def]
    from anvil_agent import cli

    reply = {"functions": {"abs(x)": "|x|, keeps x's unit"}, "reserved": "x, y, z, t",
             "units_in_equations": "never"}

    class C:
        def __init__(self, *a: object, **k: object) -> None:
            pass

        def __enter__(self) -> "C":
            return self

        def __exit__(self, *a: object) -> None:
            pass

        def call(self, method: str, params: object = None) -> dict:
            assert method == "engine.study_functions"
            return reply

    monkeypatch.setattr(cli, "EngineClient", C)
    assert cli.main(["study", "functions"]) == 0
    out = capsys.readouterr().out
    assert "abs(x)" in out and "Reserved names (not for quantities): x, y, z, t" in out
    assert "Units inside equations: never" in out


def test_engine_warnings_and_notes_reach_stderr(capsys) -> None:  # type: ignore[no-untyped-def]
    """trial2 t2-act: a missing study sidecar's warning sat at the end of a JSON dump."""
    from anvil_agent.cli import _surface

    _surface({"document": {}, "warnings": [
        {"where": "studies.rc", "message": "study sidecar x.json is missing"}, "plain text"],
        "notes": [{"message": "stored as competent"}]})
    err = capsys.readouterr().err.splitlines()
    assert err == ["anvil: warning: studies.rc: study sidecar x.json is missing",
                   "anvil: warning: plain text", "anvil: note: stored as competent"]


def test_bom_help_example_runs_verbatim(tmp_path) -> None:  # type: ignore[no-untyped-def]
    """`anvil bom --help`'s worked example, every command as printed and every claimed output
    line checked (trial2: fractional per-kg/m quantities were undocumented). Opt-in: it makes
    a new project on ANVIL_LIVE_URL's engine, so point it at a private one."""
    import os
    import subprocess
    import sys
    from pathlib import Path

    import pytest

    if not os.environ.get("ANVIL_LIVE_URL"):
        pytest.skip("ANVIL_LIVE_URL not set")
    env = {**os.environ, "ANVIL_ENGINE_URL": os.environ["ANVIL_LIVE_URL"],
           "PATH": f"{Path(sys.executable).parent}{os.pathsep}{os.environ['PATH']}"}
    script = Path(__file__).parents[1] / "dev" / "run_help_example.py"
    r = subprocess.run([sys.executable, str(script), "anvil_agent.cli:BOM_HELP"], cwd=tmp_path,
                       env=env, capture_output=True, text=True, timeout=600, check=False)
    assert r.returncode == 0 and "ALL OK" in r.stdout, r.stdout[-2000:]


def test_bom_option_on_an_engine_without_r83(engine_url: str, capsys) -> None:  # type: ignore[no-untyped-def]
    """manager-18: on the shipping engine (r82) --option must say why, not fail obscurely."""
    from anvil_agent.cli import main

    assert main(["--url", engine_url, "bom", "--option", "o1"]) == 2
    err = capsys.readouterr().err
    assert "--option needs design options (contract r83), not in your installed engine" in err


def test_study_kinds_prints_interfaces(capsys) -> None:  # type: ignore[no-untyped-def]
    """The engine's interfaces entry (anvil-f8's f8/contact 8c0d82b), printed in its words."""
    from anvil_agent.cli import _print_interfaces

    _print_interfaces({
        "doc": "Interfaces couple ONE field equation across two TOUCHING parts.",
        "forms": {"one-sided": {"expr": "kn*min(dot(u_other - u, n) - delta, 0)*n",
                                "doc": "elastic contact that may separate"}},
        "kn": "kn is a penalty stiffness: about 100 x E/h.",
        "sign_check": "sn_max <= 0: compression everywhere, the result holds.",
        "examples": ["examples/shrink-fit: studies/shrink-fit-spin.json"]})
    out = capsys.readouterr().out
    assert "== interfaces (coupling two touching parts)" in out
    assert "  one-sided: kn*min(dot(u_other - u, n) - delta, 0)*n" in out
    assert "kn: kn is a penalty stiffness" in out and "sign check: sn_max <= 0" in out
    assert "example: examples/shrink-fit" in out
    _print_interfaces(None)                     # an engine without the key: nothing printed
    assert capsys.readouterr().out == ""


def test_kinds_help_runs_verbatim(tmp_path) -> None:  # type: ignore[no-untyped-def]
    """`anvil study kinds --help`'s worked example (opt-in: reads only, solves nothing)."""
    import os
    import subprocess
    import sys
    from pathlib import Path

    import pytest

    if not os.environ.get("ANVIL_LIVE_URL"):
        pytest.skip("ANVIL_LIVE_URL not set")
    env = {**os.environ, "ANVIL_ENGINE_URL": os.environ["ANVIL_LIVE_URL"],
           "PATH": f"{Path(sys.executable).parent}{os.pathsep}{os.environ['PATH']}"}
    script = Path(__file__).parents[1] / "dev" / "run_help_example.py"
    r = subprocess.run([sys.executable, str(script), "anvil_agent.cli:KINDS_HELP"], cwd=tmp_path,
                       env=env, capture_output=True, text=True, timeout=600, check=False)
    assert r.returncode == 0 and "ALL OK" in r.stdout, r.stdout[-2000:]


def test_study_status_reads_the_queue() -> None:
    """r87's one-solve-at-a-time queue (f8/topo-v2 isolate.solve_queue) and an older engine's reply."""
    from anvil_agent.cli import busy_text

    q = {"busy": True, "solving": ["a", "b", "c"], "sweeps": [], "project": "/p/x.anvil.json",
         "running": {"id": "a", "seconds": 95.2}, "queued": ["b", "c"]}
    assert busy_text(q) == "running: a for 1:35\nqueued: b, c\nproject: /p/x.anvil.json"
    assert busy_text({"busy": True, "solving": ["s"], "sweeps": ["sw1"]}) == "solving: s\nsweeps: sw1"
    assert busy_text({"busy": False, "solving": [], "sweeps": [], "running": None, "queued": []}) \
        == "nothing running"


def test_part_list_from_real_replies() -> None:
    """trial2 (t2-struct): no `anvil part list`. Rows composed from the recorded project.get and
    geometry.bom (rocket example) and a face count."""
    from anvil_agent.cli import part_rows, part_source, part_table

    fx = Path(__file__).parent / "fixtures" / "replies"
    doc = json.loads((fx / "project.get.json").read_text())["document"]
    bom = json.loads((fx / "geometry.bom.json").read_text())
    rows = part_rows(doc, bom, {"nozzle": 8})
    assert rows == [{"id": "nozzle", "name": "nozzle", "material": "copper-c110",
                     "mass_kg": bom["parts"][0]["mass_kg"], "volume_m3": bom["parts"][0]["volume_m3"],
                     "faces": 8, "source": "native"}]
    table = part_table(rows).splitlines()
    assert table[0].split() == ["id", "name", "material", "mass", "volume", "faces", "source"]
    assert table[1].split() == ["nozzle", "nozzle", "copper-c110", "611.9", "g", "68.68", "cm^3", "8", "native"]
    # without a BOM (a part that does not build), the list still shows ids and materials
    assert part_rows(doc, None, {})[0]["mass_kg"] is None
    mesh = {"id": "m", "features": [{"op": "mesh_solid", "id": "m1", "file": "x.stl"}]}
    assert part_source(mesh) == "mesh_solid"
    assert part_source({**mesh, "origin": {"topology": "bracket-topology"}}) == "topology"


@pytest.mark.skipif(not os.environ.get("ANVIL_LIVE_URL"), reason="needs ANVIL_LIVE_URL (a private engine)")
def test_part_list_on_a_real_project(capsys) -> None:  # type: ignore[no-untyped-def]
    from anvil_agent.cli import main

    torch = Path(__file__).resolve().parents[2] / "engine" / "examples" / "torch" / "torch.anvil.json"
    assert main(["--url", os.environ["ANVIL_LIVE_URL"], "part", "list", "--project", str(torch), "--json"]) == 0
    rows = {r["id"]: r for r in json.loads(capsys.readouterr().out)}
    assert set(rows) == {"body", "nozzle"}
    assert rows["body"]["material"] == "al-6061-t6" and rows["body"]["source"] == "native"
    assert abs(rows["body"]["mass_kg"] - 0.06749) < 0.001 and rows["body"]["faces"] == 6
    assert main(["--url", os.environ["ANVIL_LIVE_URL"], "materials", "list", "--json"]) == 0
    assert any(m["id"] == "al-6061-t6" for m in json.loads(capsys.readouterr().out))


def test_part_edges_pieces() -> None:
    """trial2 (2026-11-27): finding a fillet edge on a lofted part. Shapes from engine r96
    (f50642d geometry.edges_info / edge_near)."""
    from anvil_agent.cli import edges_table, parse_point
    from anvil_agent.summarize import EDGES_SHOWN, summarize

    assert parse_point("12,0,40") == pytest.approx([0.012, 0.0, 0.04])
    assert parse_point("12, 0, 40 mm") == pytest.approx([0.012, 0.0, 0.04])
    assert parse_point("0.012,0,0.04m") == pytest.approx([0.012, 0.0, 0.04])
    with pytest.raises(ValueError):
        parse_point("1,2")
    e = {"index": 7, "ref": "edge:l1.side.0&l1.top", "faces": ["l1.side.0", "l1.top"], "curve": "other",
         "length_m": 0.0314, "midpoint": [0.012, 0.0, 0.04], "distance_m": 0.0005}
    t = edges_table([e], near=True).splitlines()
    assert t[0].split() == ["#", "ref", "faces", "curve", "length", "mm", "midpoint", "mm", "distance", "mm"]
    assert t[1].split() == ["7", "edge:l1.side.0&l1.top", "l1.side.0", "&", "l1.top", "other", "31.4",
                            "12,0,40", "0.5"]
    assert "distance" not in edges_table([e], near=False)
    many = {"part": "p", "edges": [dict(e, index=i) for i in range(EDGES_SHOWN + 5)]}
    s = summarize("geometry.edges", many)
    assert len(s["edges"]) == EDGES_SHOWN and s["edge_count"] == EDGES_SHOWN + 5 and "edge_near" in s["note"]
    assert summarize("geometry.edges", {"part": "p", "edges": [e]})["edges"] == [e]


@pytest.mark.skipif(not os.environ.get("ANVIL_LIVE_URL"), reason="needs ANVIL_LIVE_URL (a private engine)")
def test_part_edges_on_a_real_loft(capsys) -> None:  # type: ignore[no-untyped-def]
    """trial2's case: a loft's B-spline edges, found by listing, by point and by face, then filleted."""
    from anvil_agent.cli import main

    u = ["--url", os.environ["ANVIL_LIVE_URL"]]
    assert main([*u, "project", "new", "--name", "loftcheck"]) == 0
    assert main([*u, "part", "add", "duct"]) == 0
    for f in ({"op": "sketch", "id": "s1", "plane": "XY", "shapes": [{"type": "rect", "w": "40 mm", "h": "20 mm"}]},
              {"op": "sketch", "id": "s2", "plane": {"origin": [0, 0, 0.03], "x_dir": [1, 0, 0], "normal": [0, 0, 1]},
               "shapes": [{"type": "circle", "r": "8 mm"}]},
              {"op": "loft", "id": "l1", "profiles": ["s1.profile[0]", "s2.profile[0]"]}):
        assert main([*u, "feature", "add", "duct", json.dumps(f)]) == 0
    capsys.readouterr()
    assert main([*u, "part", "edges", "duct", "--json"]) == 0
    edges = json.loads(capsys.readouterr().out)
    assert len(edges) == 15 and sum(e["curve"] == "bspline" for e in edges) == 5
    assert main([*u, "part", "edges", "duct", "--near", "14,0,15", "-n", "1", "--json"]) == 0
    near = json.loads(capsys.readouterr().out)
    assert near[0]["curve"] == "bspline" and near[0]["distance_m"] < 1e-6
    assert main([*u, "part", "edges", "duct", "--face", "l1.end", "--json"]) == 0
    assert {e["curve"] for e in json.loads(capsys.readouterr().out)} == {"circle"}
    ref = next(e["ref"] for e in edges if e["curve"] == "bspline" and "l1.side.1" in e["faces"]
               and "l1.side.2" in e["faces"])
    assert main([*u, "feature", "add", "duct",
                 json.dumps({"op": "fillet", "id": "f1", "edges": [ref], "r": "2 mm"})]) == 0
    capsys.readouterr()
    assert main([*u, "part", "edges", "duct", "--json"]) == 0
    assert len(json.loads(capsys.readouterr().out)) == 17      # the fillet added its edges
