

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
