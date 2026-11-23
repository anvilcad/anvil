"""Drive the torch example end to end through the engine API (no in-process calls).

    uv run python examples/torch/run.py [ws://127.0.0.1:7878]

Opens the project, validates and solves studies/torch-heat.json, prints the
scalars and checks, decodes the binary field blob and writes it to
examples/torch/out/. Opening a project replaces the engine's open project.
"""
import asyncio
import base64
import json
import pathlib
import struct
import sys
import time

import numpy as np

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "tests"))
from wsclient import Client  # noqa: E402


async def main(url):
    async with Client(url) as c:
        await c.call("project.open", path=str(HERE / "torch.anvil.json"))
        for part in ("body", "nozzle"):
            m = await c.call("geometry.measure", part=part)
            print(f"{part}: size {m['size']}, volume {m['volume']}, mass {m.get('mass')}")
        v = await c.call("study.validate", id="torch-heat")
        print("validate:", "valid" if v["valid"] else v["errors"], "warnings:", len(v["warnings"]))
        t0 = time.time()
        await c.call("study.solve", id="torch-heat")
        done = await c.wait_note("study.done", lambda p: p["id"] == "torch-heat", timeout=1800)
        print(f"solved in {time.time() - t0:.1f} s: {done['status']}")
        r = await c.call("study.result", id="torch-heat")
        if r["status"] == "error":
            print(r["error"])
            return 1
        for n, s in r["scalars"].items():
            print(f"  {n:8s} = {s['value']:.5g} {s['unit']}" + ("  (series)" if "series" in s else ""))
        for n, f in r["fields"].items():
            print(f"  field {n}: {f['range'][0]:.2f}..{f['range'][1]:.2f} {f['unit']}, {len(f['times'])} steps, "
                  f"{f['elements']} tets")
        for ch in r["checks"]:
            print(f"  check {ch['name']}: {ch['status']}  {ch.get('detail', '')[:220]}")
        out = HERE / "out"
        out.mkdir(exist_ok=True)
        (out / "torch-heat.result.json").write_text(json.dumps(r, indent=1))
        for q in r["fields"]:
            blob = base64.b64decode((await c.call("study.field", id="torch-heat", quantity=q))["data_b64"])
            (out / f"{q}.mesh.bin").write_bytes(blob)
            (jl,) = struct.unpack("<I", blob[:4])
            hdr = json.loads(blob[4:4 + jl])
            print(f"  blob {q}: {len(blob)} bytes, header {hdr}")
        return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main(sys.argv[1] if len(sys.argv) > 1 else "ws://127.0.0.1:7878")))
