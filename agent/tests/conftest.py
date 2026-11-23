from __future__ import annotations

import socket
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path

import pytest

DEV = Path(__file__).resolve().parents[1] / "dev"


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
