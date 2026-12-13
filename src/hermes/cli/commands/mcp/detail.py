"""Inspect one server without a connection, or explicitly connect and discover its tools.

Only the probe expands the server's environment. The displayed command is the one the user
wrote. An inspection must never interpolate a credential into stdout.
"""

import json
import os
from collections.abc import Mapping
from pathlib import Path
from typing import TYPE_CHECKING, Any

from hermes.cli.commands.config import effective
from hermes.cli.commands.config.read import load
from hermes.cli.commands.mcp import _hide, arguments
from hermes.cli.paint import BOLD, CYAN, DIM, GREEN, painter
from hermes.core.config.store import ConfigStore
from hermes.core.profiles.ownership import marker
from hermes.core.redact import Redactor
from hermes.tools.mcp import commands
from hermes.tools.mcp.config import section

if TYPE_CHECKING:
    from hermes.cli.context import Context
    from hermes.cli.table import mcp
    from hermes.core.config.yaml import Document


def confirm(message: str, *, default: bool) -> bool:
    try:
        answer = input(f"  {message} [{'Y/n' if default else 'y/N'}]: ").strip().lower()
    except KeyboardInterrupt:
        print()
        return False
    except EOFError:
        print()
        return default
    return answer in {"y", "yes"} if answer else default


def plugins(ctx: Context[object]) -> dict[str, dict[str, object]]:
    from hermes.plugins import Plugins, has_any, mcp_servers

    if marker(ctx.home) or not has_any(ctx.home):
        return {}
    host = Plugins.open(ctx.home, ctx.environ, cwd=Path.cwd())
    try:
        return mcp_servers(host)
    finally:
        host.close()


def writable(ctx: Context[object], name: str, *, plugin: bool = False) -> bool:
    managed = load(ctx).managed
    servers = section(section(managed, "plugins"), "mcp_tools") if plugin else section(managed, "mcp_servers")
    if name in servers:
        print(f"  ✗ MCP server '{name}' is administrator-managed")
        return False
    return True


def toggle(ctx: Context[object], name: str, enabled: bool) -> int:
    plugin = name not in commands.servers(ctx.home)
    if plugin and name not in plugins(ctx):
        print(f"  ✗ \"Server '{name}' not found\"")
        return 1
    if not writable(ctx, name, plugin=plugin):
        return 1

    def change(doc: Document) -> None:
        if name in section(doc.data, "mcp_servers"):
            raise ValueError(f"Server '{name}' changed while editing. Try again.")
        path = ("plugins", "mcp_tools", name)
        if enabled:
            doc.delete((*path, "enabled"))
            for key in (path, path[:2], path[:1]):
                if doc.get(key) == {}:
                    doc.delete(key)
        else:
            doc.set((*path, "enabled"), False)

    try:
        if plugin:
            ConfigStore(ctx.home.path).update(change)
        else:
            commands.set_enabled(ctx.home, name, enabled)
    except (commands.NotConfigured, OSError, ValueError) as error:
        print(f"  ✗ {error}")
        return 1
    print(f"  ✓ {'Enabled' if enabled else 'Disabled'} '{name}'")
    return 0


def enable(ctx: Context[mcp.Enable]) -> int:
    return toggle(ctx, ctx.args.name, True)


def disable(ctx: Context[mcp.Disable]) -> int:
    return toggle(ctx, ctx.args.name, False)


def lookup(ctx: Context[object], name: str, label: str = "Available servers") -> dict[str, Any] | None:
    servers = commands.servers(ctx.home)
    if name in servers:
        return servers[name]
    print(f"  ✗ Server '{name}' not found in config.")
    if servers:
        print(f"  {label}: {', '.join(servers)}")
    return None


def remove(ctx: Context[mcp.Remove]) -> int:
    if owner := marker(ctx.home):
        print(f"  ✗ {owner.message()}")
        return 1
    name = ctx.args.name
    original = lookup(ctx, name)
    if original is None:
        return 0
    if not writable(ctx, name):
        return 1
    if not confirm(f"Remove server '{name}'?", default=True):
        print("  Cancelled.")
        return 0
    try:
        commands.remove(ctx.home, name, expected=original)
    except (commands.NotConfigured, OSError, ValueError) as error:
        print(f"  ✗ {error}")
        return 1
    print(f"  ✓ Removed '{name}' from config")
    print("  ✓ Cleaned up OAuth tokens")
    return 0


def logout(ctx: Context[mcp.Logout]) -> int:
    if owner := marker(ctx.home):
        print(f"  ✗ {owner.message()}")
        return 1
    name = ctx.args.name
    if not name and not ctx.args.all:
        print("  ✗ Specify a server name or --all.")
        return 1
    names = sorted(commands.servers(ctx.home).keys() | plugins(ctx).keys()) if ctx.args.all else [name or ""]
    try:
        for server in names:
            commands.logout(ctx.home, server)
    except (OSError, ValueError) as error:
        print(f"  ✗ {error}")
        return 1
    target = f"{len(names)} server(s)" if ctx.args.all else f"'{name}'"
    print(f"  ✓ Cleared stored OAuth tokens for {target}.")
    return 0


def probe(ctx: Context[object], name: str, entry: Mapping[str, Any]) -> commands.Probe:
    env, cwd = effective.secrets(ctx), os.getcwd()
    try:
        cfg = commands.parse(ctx.home, name, entry, env, cwd)
        return commands.probe(ctx.home, cfg, env, cwd)
    except (OSError, ValueError) as error:
        return commands.Probe(False, 0, error=str(error))


def show_tools(tools: tuple[tuple[str, str], ...], width: int, limit: int) -> None:
    redactor = Redactor()
    for tool, desc in tools:
        text = _hide(redactor, desc)
        short = text[:limit] + "..." if len(text) > limit else text
        print(f"    {_hide(redactor, tool):{width}} {short}")


def _test(ctx: Context[object], name: str, entry: Mapping[str, Any]) -> int:
    paint, redactor = painter(ctx.environ), Redactor()
    print()
    print(paint(f"  Testing '{name}'...", CYAN))
    if "url" in entry:
        print(paint(f"  Transport: HTTP → {_hide(redactor, str(entry['url']))}", DIM))
    else:
        print(paint(f"  Transport: stdio → {_hide(redactor, str(entry.get('command', '?')))}", DIM))
    headers = section(entry, "headers")
    if entry.get("auth") == "oauth":
        print(paint("  Auth: OAuth 2.0", DIM))
    elif headers:
        for key in headers:
            if "key" in key.lower() or "auth" in key.lower():
                print(f"    {key}: ***")
    else:
        print(paint("  Auth: none", DIM))
    result = probe(ctx, name, entry)
    if not result.ok:
        print(f"  ✗ Connection failed ({result.seconds:.1f}s): {_hide(redactor, result.error)}")
        if result.next_step:
            print(paint(f"  {result.next_step}", DIM))
        return 1
    print(paint(f"  ✓ Connected ({result.seconds * 1000:.0f}ms)", GREEN))
    print(paint(f"  ✓ Tools discovered: {len(result.tools)}", GREEN))
    if result.tools:
        print()
        show_tools(result.tools, 36, 55)
    print()
    return 0


def test(ctx: Context[mcp.Test]) -> int:
    name = ctx.args.name
    entry = lookup(ctx, name, "Available")
    return 3 if entry is None else _test(ctx, name, entry)


def get(ctx: Context[mcp.Get]) -> int:
    name = ctx.args.name
    entry = lookup(ctx, name)
    if entry is None:
        return 1
    if ctx.args.probe and not ctx.args.as_json:
        return _test(ctx, name, entry)
    redactor = Redactor()
    payload = commands.details(name, entry)
    for key in ("url", "command"):
        if payload[key]:
            payload[key] = _hide(redactor, str(payload[key]))
    payload["args"] = arguments(redactor, payload["args"])
    code = 0
    if ctx.args.probe:
        result = probe(ctx, name, entry)
        if result.ok:
            payload["probe"] = {"ok": True, "tools": [{"name": _hide(redactor, tool),
                "description": _hide(redactor, desc)} for tool, desc in result.tools]}
        else:
            payload["probe"] = {"ok": False, "error": _hide(redactor, result.error)}
            code = 1
    if ctx.args.as_json:
        print(json.dumps(payload, indent=2))
        return code
    paint = painter(ctx.environ)
    print()
    print(paint(f"  MCP Server: {name}", CYAN, BOLD))
    print(paint(f"  Transport: {payload['transport']}", DIM))
    print(paint(f"  Target:    {payload['url'] or payload['command'] or '?'}", DIM))
    print(paint(f"  Enabled:   {'yes' if payload['enabled'] else 'no'}", DIM))
    print()
    return 0
