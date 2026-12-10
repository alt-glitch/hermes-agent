"""manage_connections: connector account status and authorization links."""
from __future__ import annotations

from typing import Any

from hermes_agent.tools.types import ToolSpec


def specs(s: dict[str, Any]) -> tuple[ToolSpec, ...]:
    return (ToolSpec("manage_connections", "connections", s["manage_connections"]),)
