"""`hermes mcp list`: the profile's `mcp_servers`, one line each, read without connecting.

A server the security screen refuses (`hermes.tools.mcp.config.parse` puts it in `rejected`) is
listed as disabled: the runtime never starts it, and main switches it off in config.yaml on load.
"""

import json
import re
import sys
from collections.abc import Callable, Mapping
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from hermes.cli.context import Context
    from hermes.cli.table.mcp import List
    from hermes.core.redact import Redactor

__all__ = ["auth", "detail", "install", "list_servers", "menu", "selection"]

CYAN, GREEN, BOLD, DIM, RESET = "\033[36m", "\033[32m", "\033[1m", "\033[2m", "\033[0m"


_SECRET_FLAG = re.compile(r"--?[\w-]*(?:key|token|secret|password|authorization|credential)[\w-]*", re.I)


def list_servers(ctx: Context[List]) -> int:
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
        rows = [{"name": name, "transport": "http" if "url" in cfg else "stdio",
                 "target": _hide(redactor, str(cfg["url"] if "url" in cfg else cfg.get("command") or "")),
                 "enabled": server_enabled(cfg) and name not in refused} for name, cfg in servers.items()]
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
    for name, cfg in servers.items():
        enabled = server_enabled(cfg) and name not in refused
        status = paint("✓ enabled", GREEN) if enabled else paint("✗ disabled", DIM)
        if not enabled and name not in refused and server_enabled({k: v for k, v in cfg.items() if k != "disabled"}):
            escaped = name.replace(".", "\\.")
            status += paint(f" (legacy `disabled` key; `hermes config set mcp_servers.{escaped}.enabled true` "
                            "clears it)", DIM)
        print(f"  {name:<16} {_transport(redactor, cfg):<30} {_tools(cfg):<12} {status}")
    print()
    return 0


def _hide(redactor: Redactor, text: str) -> str:
    from hermes.core.redact import Mode
    from hermes.core.text import sanitize_display_text

    return sanitize_display_text(str(redactor.redact(text, Mode(force=True, urls=True))))


def arguments(redactor: Redactor, args: list[str]) -> list[str]:
    shown: list[str] = []
    mask = False
    for arg in args:
        key, sep, _ = arg.partition("=")
        sensitive = _SECRET_FLAG.fullmatch(key)
        shown.append("***" if mask else key + "=***" if sensitive and sep else _hide(redactor, arg))
        mask = bool(sensitive and not sep)
    return shown


def _transport(redactor: Redactor, cfg: Mapping[str, Any]) -> str:
    if "url" in cfg:
        shown = _hide(redactor, str(cfg["url"]))
    elif "command" in cfg:
        args = cfg.get("args")
        argv = [str(a) for a in args[:2]] if isinstance(args, list) else []
        shown = " ".join([_hide(redactor, str(cfg["command"])), *arguments(redactor, argv)])
    else:
        shown = "?"
    return shown[:25] + "..." if len(shown) > 28 else shown


def _tools(cfg: Mapping[str, Any]) -> str:
    """An explicit `include: []` is a real block-all list (main #12865), not "no filter"."""
    tools = cfg.get("tools")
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
