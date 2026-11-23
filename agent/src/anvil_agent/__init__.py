"""anvil_agent: the anvil CLI, MCP server, and claude -p study author."""

from __future__ import annotations

__version__ = "0.1.0"

from .cli import main
from .client import EngineClient, EngineError

__all__ = [
    "EngineClient",
    "EngineError",
    "__version__",
    "main",
]
