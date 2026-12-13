"""manage_connections: plain MCP servers (status, install, enable, disable, remove, authorize) and
hosted connector accounts (connect, reconnect, status, display and rename)."""

from collections.abc import Mapping

from hermes.core.json import JsonObject
from hermes.tools.registry.types import ToolSpec


def specs(s: Mapping[str, JsonObject]) -> tuple[ToolSpec, ...]:
    return (ToolSpec("manage_connections", "connections", s["manage_connections"],
                     handler="hermes.tools.mcp.manage:manage_connections"),)
