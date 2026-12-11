"""`hermes mcp list`: the profile's `mcp_servers`, one line each, read without connecting.

A server the security screen refuses (`hermes.tools.mcp.config.parse` puts it in `rejected`) is
listed as disabled: the runtime never starts it, and main switches it off in config.yaml on load.
"""

import json
import sys
from collections.abc import Callable, Mapping
from typing import TYPE_CHECKING, Any

from hermes.cli.table.mcp import McpList

if TYPE_CHECKING:
    from hermes.cli.context import Context
    from hermes.core.redact import Redactor

CYAN, GREEN, BOLD, DIM, RESET = "\033[36m", "\033[32m", "\033[1m", "\033[2m", "\033[0m"


def list_servers(ctx: Context[McpList]) -> int:
    from hermes.cli.commands.config import effective
    from hermes.core.redact import Redactor
    from hermes.tools.mcp.config import Context as McpContext
    from hermes.tools.mcp.config import parse, server_enabled

    seen = effective.secrets(ctx)
    tree = effective.config(ctx, "hermes mcp list", seen).data
    raw = tree.get("mcp_servers")
    servers = {str(k): v for k, v in raw.items() if isinstance(v, Mapping)} if isinstance(raw, Mapping) else {}
    refused = parse(tree, McpContext(seen, ".", seen.get("HOME", ""), str(ctx.home.path))).rejected
    redactor = Redactor()
    paint = _painter(ctx.environ)
    if ctx.args.as_json:
        rows = [{"name": name, "transport": "http" if "url" in server else "stdio",
                 "target": _hide(redactor, str(server["url"] if "url" in server else server.get("command") or "")),
                 "enabled": server_enabled(server) and name not in refused} for name, server in servers.items()]
        print(json.dumps(rows, indent=2))
        return 0
    if not servers:
        for line in ("", "No MCP servers configured.", "", "Add one with:", "  hermes mcp add <name> --url <endpoint>",
                     "  hermes mcp add <name> --command <cmd> --args <args...>"):
            print(paint(f"  {line}", DIM) if line else "")
        print()
        return 0
    print()
    print(paint("  MCP Servers:", CYAN, BOLD))
    print()
    print(f"  {'Name':<16} {'Transport':<30} {'Tools':<12} {'Status':<10}")
    print(f"  {'─' * 16} {'─' * 30} {'─' * 12} {'─' * 10}")
    for name, server in servers.items():
        enabled = server_enabled(server) and name not in refused
        status = paint("✓ enabled", GREEN) if enabled else paint("✗ disabled", DIM)
        if not enabled and name not in refused and server_enabled({k: v for k, v in server.items() if k != "disabled"}):
            escaped = name.replace(".", "\\.")
            status += paint(f" (legacy `disabled` key; `hermes config set mcp_servers.{escaped}.enabled true` "
                            "clears it)", DIM)
        print(f"  {name:<16} {_transport(redactor, server):<30} {_tools(server):<12} {status}")
    print()
    return 0


def _hide(redactor: Redactor, text: str) -> str:
    from hermes.core.redact import Mode

    return str(redactor.redact(text, Mode(force=True, urls=True)))


def _transport(redactor: Redactor, server: Mapping[str, Any]) -> str:
    if "url" in server:
        shown = _hide(redactor, str(server["url"]))
    elif "command" in server:
        args = server.get("args")
        shown = " ".join(_hide(redactor, str(part)) for part in [server["command"], *(args[:2] if isinstance(args, list)
                                                                                    else [])])
    else:
        shown = "?"
    return shown[:25] + "..." if len(shown) > 28 else shown


def _tools(server: Mapping[str, Any]) -> str:
    """An explicit `include: []` is a real block-all list (main #12865), not "no filter"."""
    tools = server.get("tools")
    tools = tools if isinstance(tools, Mapping) else {}
    include, exclude = tools.get("include"), tools.get("exclude")
    if isinstance(include, list):
        return f"{len(include)} selected"
    return f"-{len(exclude)} excluded" if isinstance(exclude, list) and exclude else "all"


def _painter(environ: Mapping[str, str]) -> Callable[..., str]:
    on = environ.get("NO_COLOR") is None and environ.get("TERM") != "dumb" and sys.stdout.isatty()

    def paint(text: str, *codes: str) -> str:
        return "".join(codes) + text + RESET if on else text

    return paint
