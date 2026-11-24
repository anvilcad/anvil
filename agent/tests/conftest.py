from __future__ import annotations

import os
import socket
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path

import pytest

DEV = Path(__file__).resolve().parents[1] / "dev"

# A live circuitsd on this box would add its tools to every MCP session and change tool
# counts; the circuits tools have their own tests against a fake circuitsd.
os.environ["ANVIL_MCP_NO_CIRCUITS"] = "1"
os.environ["ANVIL_MCP_NO_MOTION"] = "1"


@pytest.fixture(scope="session")
def engine_url(tmp_path_factory: pytest.TempPathFactory) -> Iterator[str]:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    data = tmp_path_factory.mktemp("anvil-data")
    proc = subprocess.Popen([sys.executable, str(DEV / "mock_engine.py"), "--port", str(port),
                             "--data", str(data)], stdout=subprocess.PIPE, text=True)
    assert proc.stdout is not None
    assert "mock engine on" in proc.stdout.readline()
    yield f"ws://127.0.0.1:{port}"
    proc.terminate()
    proc.wait()


@pytest.fixture()
def torch_project() -> Path:
    return DEV / "torch" / "torch.anvil.json"
