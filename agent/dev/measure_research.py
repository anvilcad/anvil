"""Measure `anvil research` on five well-known properties against reference values.

Starts a mock engine with an empty materials DB, runs one research session per
property (in parallel), then compares every row the agent wrote against the
reference. The reference values below are textbook/standard numbers; they are
the yardstick, and they are cited so the yardstick can be checked too.

A row passes when it is within TOL of the reference and its source is a URL.
This is a screen: alloys and conditions legitimately vary by a few percent.

Run: uv run --extra dev python dev/measure_research.py [--out DIR]
"""

from __future__ import annotations

import argparse
import concurrent.futures as cf
import json
import os
import socket
import sqlite3
import subprocess
import sys
import time
from pathlib import Path

import pint

ureg = pint.UnitRegistry()
HERE = Path(__file__).resolve().parent

TARGETS = [
    {"ask": "thermal conductivity k of pure copper at 300 K",
     "material": "copper", "property": "k", "ref": "401 W/(m*K)", "tol": 0.03,
     "ref_source": "Incropera et al., Fundamentals of Heat and Mass Transfer, Table A.1 (pure copper, 300 K)"},
    {"ask": "Young's modulus E of AISI 304 stainless steel at room temperature",
     "material": "304", "property": "E", "ref": "193 GPa", "tol": 0.04,
     "ref_source": "ASM / AK Steel 304/304L product data bulletin: 28.0e6 psi = 193 GPa"},
    {"ask": "density rho of free-cutting brass C36000 (C360)",
     "material": "brass", "property": "rho", "ref": "8.50 g/cm**3", "tol": 0.02,
     "ref_source": "Copper Development Association, C36000: 0.307 lb/in^3 = 8.50 g/cm^3"},
    {"ask": "specific heat cp of dry air at 300 K and 1 atm",
     "material": "air", "property": "cp", "ref": "1.007 kJ/(kg*K)", "tol": 0.02,
     "ref_source": "Incropera et al., Table A.4 (air, 300 K): 1.007 kJ/(kg*K)"},
    {"ask": "lower heating value (LHV) of n-butane, mass basis",
     "material": "butane", "property": "lhv", "ref": "45.72 MJ/kg", "tol": 0.02,
     "ref_source": "NIST WebBook n-butane: dcH(gas) = -2877.5 kJ/mol (HHV 49.51 MJ/kg) minus "
                   "5 mol H2O x 44.0 kJ/mol latent heat = 45.72 MJ/kg"},
]


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def run_one(t: dict, url: str, out: Path, i: int) -> dict:
    env = {**os.environ, "ANVIL_ENGINE_URL": url}
    t0 = time.monotonic()
    p = subprocess.run(
        [sys.executable, "-m", "anvil_agent", "research", t["ask"],
         "--transcript", str(out / f"research-{i}.jsonl")],
        env=env, capture_output=True, text=True, timeout=1800, check=False)
    (out / f"research-{i}.out").write_text(p.stdout)
    (out / f"research-{i}.err").write_text(p.stderr)
    return {"i": i, "exit": p.returncode, "seconds": round(time.monotonic() - t0)}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(HERE / "data" / f"measure-{time.strftime('%Y%m%d-%H%M%S')}"))
    ap.add_argument("--only", type=int, nargs="*")
    a = ap.parse_args()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    port = free_port()
    mock = subprocess.Popen([sys.executable, str(HERE / "mock_engine.py"), "--port", str(port),
                             "--data", str(out), "--no-seed"],
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    assert mock.stdout is not None
    mock.stdout.readline()
    url = f"ws://127.0.0.1:{port}"
    targets = [(i, t) for i, t in enumerate(TARGETS) if a.only is None or i in a.only]
    try:
        with cf.ThreadPoolExecutor(len(targets)) as ex:
            runs = list(ex.map(lambda it: run_one(it[1], url, out, it[0]), targets))
    finally:
        mock.terminate()

    db = sqlite3.connect(out / "materials.db")
    db.row_factory = sqlite3.Row
    rows = [dict(r) for r in db.execute("select * from properties")]
    report = []
    for (i, t), run in zip(targets, runs):
        ref = ureg.Quantity(t["ref"])
        mine = [r for r in rows if t["material"] in r["material_id"].lower()
                and r["property"] == t["property"]]
        found = []
        for r in mine:
            try:
                v = ureg.Quantity(r["value"], r["unit"]).to(ref.units).magnitude
                err = (v - ref.magnitude) / ref.magnitude
            except Exception as exc:  # noqa: BLE001
                v, err = None, f"unit error: {exc}"
            ok = isinstance(err, float) and abs(err) <= t["tol"] and \
                r["source"].startswith("http")
            found.append({"material_id": r["material_id"], "value": r["value"],
                          "unit": r["unit"], "in_ref_unit": v,
                          "rel_err": err, "pass": ok, "conditions": r["conditions"],
                          "source": r["source"]})
        report.append({"target": t["ask"], "reference": t["ref"], "ref_source": t["ref_source"],
                       "tol": t["tol"], "run": run, "rows": found,
                       "pass": bool(found) and all(f["pass"] for f in found)})
    (out / "report.json").write_text(json.dumps(report, indent=2))
    print(f"{'property':<58} {'reference':>16} {'agent':>26} {'err':>7}  ok")
    for r in report:
        if not r["rows"]:
            print(f"{r['target'][:58]:<58} {r['reference']:>16} {'(no row)':>26} {'':>7}  FAIL")
        for f in r["rows"]:
            e = f"{100 * f['rel_err']:+.1f}%" if isinstance(f["rel_err"], float) else "?"
            print(f"{r['target'][:58]:<58} {r['reference']:>16} "
                  f"{str(f['value']) + ' ' + f['unit']:>26} {e:>7}  {'pass' if f['pass'] else 'FAIL'}")
    print(f"report: {out / 'report.json'}", file=sys.stderr)
    return 0 if all(r["pass"] for r in report) else 1


if __name__ == "__main__":
    raise SystemExit(main())
