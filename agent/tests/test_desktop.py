

def test_ports_from_env_flags_and_conflicts() -> None:
    import pytest

    from anvil_agent.desktop import DesktopError, resolve_ports

    assert resolve_ports(None, None, {}) == (7878, 7879)
    assert resolve_ports(None, None, {"ANVIL_ENGINE_PORT": "17970",
                                      "ANVIL_AGENT_PORT": "17971"}) == (17970, 17971)
    assert resolve_ports(18000, None, {"ANVIL_AGENT_PORT": "18001"}) == (18000, 18001)
    assert resolve_ports(17970, None, {"ANVIL_ENGINE_PORT": "17970"}) == (17970, 7879)
    with pytest.raises(DesktopError, match="conflicts"):
        resolve_ports(7878, None, {"ANVIL_ENGINE_PORT": "17970"})
    with pytest.raises(DesktopError, match="not a port"):
        resolve_ports(None, None, {"ANVIL_ENGINE_PORT": "abc"})


def test_wait_port_reports_while_waiting() -> None:
    import subprocess
    import sys

    import pytest

    from anvil_agent.desktop import DesktopError, _wait_port

    lines: list[str] = []
    proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    try:
        with pytest.raises(DesktopError, match="did not listen"):
            _wait_port(1, proc, "engine", 6.5, lines.append)
    finally:
        proc.kill()
        proc.wait()
    assert lines and "waiting for the engine on 1: 5 s (usually 1.8 s warm" in lines[0]


def test_owner_check_by_install_path(tmp_path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    import pytest

    from anvil_agent import desktop as D

    mine = tmp_path / "anvil"
    (mine / "engine" / ".venv" / "bin").mkdir(parents=True)
    link = tmp_path / "data-anvil"
    link.symlink_to(mine)                       # ~/data/anvil -> /mnt/anvil/anvil
    py = tmp_path / "uv-python"
    py.write_text("")
    (mine / "engine" / ".venv" / "bin" / "python").symlink_to(py)   # venv python -> shared
    ours = [str(link / "engine/.venv/bin/python"), str(link / "engine/.venv/bin/anvil-engine")]
    theirs = ["/home/x/.local/share/ownbox/tools/anvil/engine/.venv/bin/python"]
    monkeypatch.setattr(D, "owner", lambda port: (123, ours))
    D.check_owner(7878, "engine", mine)                             # own install: fine
    monkeypatch.setattr(D, "owner", lambda port: (456, theirs))
    with pytest.raises(D.DesktopError, match="process 456 running from /home/x/.local"):
        D.check_owner(7878, "engine", mine)
    monkeypatch.setattr(D, "owner", lambda port: (None, []))
    with pytest.raises(D.DesktopError, match="cannot inspect"):
        D.check_owner(7878, "engine", mine)
