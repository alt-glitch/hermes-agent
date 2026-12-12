"""Bare `hermes mcp`: the terminal picker or a non-interactive list and command guide."""

import sys
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any

from hermes.cli.commands.mcp import _hide, auth, detail, list_servers, selection
from hermes.cli.table.mcp import List
from hermes.core.config.store import ConfigStore
from hermes.core.redact import Redactor
from hermes.core.text import sanitize_display_text
from hermes.services.setup.menu import Choice, Nav
from hermes.tools.mcp import commands
from hermes.tools.mcp.config import server_enabled

if TYPE_CHECKING:
    from hermes.cli.context import Context

_USAGE = """  Commands:
  hermes mcp                                    Open interactive MCP server picker
  hermes mcp add <name> <url>                   Add an HTTP server (--auth oauth for OAuth)
  hermes mcp add <name> -- <cmd> [args...]      Add a stdio server
  hermes mcp list [--json]                      List configured servers
  hermes mcp get <name> [--json] [--probe]      Inspect or probe a server
  hermes mcp enable|disable <name>              Enable or disable a server (config or plugin)
  hermes mcp remove <name>                      Remove a server
  hermes mcp login <name> | --all               Authenticate OAuth server(s)
  hermes mcp logout <name> | --all              Clear stored OAuth tokens
  hermes mcp configure <name>                   Toggle tools
"""


def _options(ctx: Context[object], name: str, entry: Mapping[str, Any]) -> list[str]:
    if not server_enabled(entry):
        return ["Enable", "Back"]
    actions = ["View tools", "Reconnect", "Disable"]
    if entry.get("auth") == "oauth":
        actions.append("Deauthenticate" if commands.signed_in(ctx.home, name) else "Authenticate")
    return [*actions, "Back"]


def main(ctx: Context[object]) -> int:
    if not sys.stdin.isatty() or not sys.stdout.isatty():
        from hermes.cli.context import Context as Invocation

        list_servers(Invocation(ctx.invocation, ctx.home, ctx.environ, List.defaults(), ctx.config_ignored))
        print(_USAGE)
        return 0
    selected, note = 0, ""
    while True:
        local = commands.servers(ctx.home)
        servers = commands.with_plugins(ConfigStore(ctx.home.path).user(), detail.plugins(ctx))
        if not servers:
            print("  No MCP servers configured. Add one with: hermes mcp add <name> <url>")
            return 0
        names = list(servers)
        labels = [sanitize_display_text(f"{name}  {'enabled' if server_enabled(cfg) else 'disabled'}")
                  for name, cfg in servers.items()]
        index = Choice("MCP servers (configured & plugin)", labels, min(selected, len(labels) - 1),
                       searchable=True, description=note).pick()
        if isinstance(index, Nav):
            return 0
        name, selected, note = names[index], index, ""
        entry = servers[name]
        actions = _options(ctx, name, entry)
        choice = Choice(sanitize_display_text(name), actions, back=True).pick()
        if isinstance(choice, Nav):
            continue
        match actions[choice]:
            case "View tools":
                selection.edit(ctx, name, entry, plugin=name not in local)
            case "Reconnect":
                result = detail.probe(ctx, name, entry)
                note = f"Connected. {len(result.tools)} tools." if result.ok else _hide(Redactor(), result.error)
            case "Enable" | "Disable" as action:
                if detail.toggle(ctx, name, action == "Enable") == 0:
                    note = f"{action}d '{name}'"
            case "Authenticate":
                auth.sign_in(ctx, name, entry, plugin=name not in local)
            case "Deauthenticate":
                try:
                    commands.logout(ctx.home, name)
                except (OSError, ValueError) as error:
                    note = _hide(Redactor(), str(error))
                else:
                    note = f"Cleared stored OAuth tokens for '{name}'."
