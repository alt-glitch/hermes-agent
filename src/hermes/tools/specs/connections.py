"""manage_connections: plain MCP servers (status, install, enable, disable, remove, authorize) and
hosted connector accounts (connect, reconnect, status, display and rename)."""

from typing import Any

from hermes.tools.registry.types import ToolSpec


def specs(s: dict[str, Any]) -> tuple[ToolSpec, ...]:
    return (ToolSpec("manage_connections", "connections", s["manage_connections"],
                     handler="hermes.tools.mcp.manage:manage_connections"),)
