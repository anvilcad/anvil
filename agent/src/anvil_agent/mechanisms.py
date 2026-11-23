"""Fetch a published combustion mechanism and store it in the engine (contract 28).

The model cannot move a multi-megabyte mechanism through its context, and a
URL it merely typed proves nothing. So the agent layer downloads the raw file
itself (the URL is then verified by construction), converts Chemkin input with
Cantera's ck2yaml when needed, and calls mechanisms.put with the source,
citation and the licence terms the agent read on the source page.
"""

from __future__ import annotations

import subprocess
import tempfile
import urllib.request
from pathlib import Path
from typing import Any

MAX_BYTES = 20 * 1024 * 1024  # the engine's cap (contract 28)


class MechanismError(Exception):
    pass


def _download(url: str) -> bytes:
    if not url.startswith(("https://", "http://")):
        raise MechanismError(f"not a web URL: {url!r}")
    req = urllib.request.Request(url, headers={"User-Agent": "anvil-research/0.1"})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:  # noqa: S310 - http(s) only, checked
            data = r.read(MAX_BYTES + 1)
    except OSError as exc:
        raise MechanismError(f"download failed: {exc}") from exc
    if len(data) > MAX_BYTES:
        raise MechanismError("file is over the 20 MB cap")
    return data


def _ck2yaml(root: Path, chem: bytes, thermo: bytes | None, transport: bytes | None) -> str:
    tool = root / "engine" / ".venv" / "bin" / "ck2yaml"
    if not tool.exists():
        raise MechanismError("Chemkin input needs Cantera's ck2yaml, which is not installed")
    # Strip a UTF-8 byte-order mark: ck2yaml rejects it, and USC Mech II's
    # thermdat.txt (a widely mirrored copy) starts with one.
    bom = b"\xef\xbb\xbf"
    chem = chem.removeprefix(bom)
    thermo = thermo.removeprefix(bom) if thermo else thermo
    transport = transport.removeprefix(bom) if transport else transport
    with tempfile.TemporaryDirectory(prefix="anvil-ck-") as d:
        dp = Path(d)
        (dp / "chem.inp").write_bytes(chem)
        args = [str(tool), f"--input={dp / 'chem.inp'}", f"--output={dp / 'out.yaml'}",
                "--permissive"]
        if thermo:
            (dp / "therm.dat").write_bytes(thermo)
            args.append(f"--thermo={dp / 'therm.dat'}")
        if transport:
            (dp / "tran.dat").write_bytes(transport)
            args.append(f"--transport={dp / 'tran.dat'}")
        p = subprocess.run(args, capture_output=True, text=True, timeout=300, check=False)
        if p.returncode != 0 or not (dp / "out.yaml").exists():
            raise MechanismError("ck2yaml failed: " + (p.stderr or p.stdout)[-800:])
        return (dp / "out.yaml").read_text()


def fetch_and_store(client: Any, root: Path, *, name: str, url: str, source: str,
                    licence: str | None = None, citation: str | None = None,
                    thermo_url: str | None = None,
                    transport_url: str | None = None) -> dict[str, Any]:
    data = _download(url)
    text = data.decode("utf-8", errors="replace")
    looks_yaml = "phases:" in text and "species:" in text
    if looks_yaml:
        yaml = text
        how = "Cantera YAML as published"
    else:
        thermo = _download(thermo_url) if thermo_url else None
        transport = _download(transport_url) if transport_url else None
        yaml = _ck2yaml(root, data, thermo, transport)
        how = "converted from Chemkin with Cantera ck2yaml"
    rec: dict[str, Any] = {"name": name, "yaml": yaml, "source": source, "url": url,
                           "licence": licence or "unknown"}
    if citation:
        rec["citation"] = citation
    got = client.call("mechanisms.put", rec)
    return {**(got or {}), "fetched_from": url, "format": how}
