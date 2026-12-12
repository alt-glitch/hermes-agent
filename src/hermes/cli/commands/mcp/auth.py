"""Explicit sign-in for configured OAuth MCP servers and plugin manifests."""

import os
import sys
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any

from hermes.cli.commands.config import effective
from hermes.cli.commands.mcp import _hide, detail
from hermes.core.config.store import ConfigStore
from hermes.core.profiles.ownership import ProfileOwner
from hermes.core.redact import Redactor
from hermes.core.text import sanitize_display_text
from hermes.tools.mcp import commands
from hermes.tools.mcp.config import section

if TYPE_CHECKING:
    from hermes.cli.context import Context
    from hermes.cli.table.mcp import Login
    from hermes.core.config.yaml import Document


def display(link: str, code: str) -> None:
    if code:
        print(f"\n  MCP OAuth: open {sanitize_display_text(link)} on any device.\n"
              f"  Code: {sanitize_display_text(code)}\n  Waiting for approval...", file=sys.stderr, flush=True)
        return
    print(f"  Open this URL to sign in: {sanitize_display_text(link)}", file=sys.stderr, flush=True)
    if sys.stdin.isatty():
        import webbrowser

        webbrowser.open(link)


def sign_in(ctx: Context[object], name: str, entry: Mapping[str, Any], *, flow: str | None = None,
            plugin: bool = False) -> bool:
    owner = ProfileOwner.bind(ctx.home.path)
    if reason := owner.problem():
        print(f"  ✗ {reason}")
        return False
    if not entry.get("url"):
        print(f"  ✗ Server '{name}' has no URL — not an OAuth-capable server")
        return False
    adopt = entry.get("auth") != "oauth"
    if adopt:
        if entry.get("headers") or entry.get("auth"):
            print(f"  ✗ Server '{name}' is not configured for OAuth (auth={entry.get('auth')})")
            print("  Use `hermes mcp remove` + `hermes mcp add` to reconfigure auth.")
            return False
        if not plugin and not detail.writable(ctx, name):
            return False
        print(f"  Server '{name}' has no auth configured — setting up OAuth for it.")
    print(f"\n  Starting OAuth flow for '{name}'...")

    def commit(doc: Document) -> None:
        owner.check()
        if section(doc.data, "mcp_servers").get(name) != entry:
            raise commands.Refused(f"Server '{name}' changed during sign-in.")
        doc.set(("mcp_servers", name, "auth"), "oauth")

    try:
        env = effective.secrets(ctx)
        owner.check()
        cfg = commands.parse(ctx.home, name, {**entry, "auth": "oauth"}, env, os.getcwd())
        selected = flow or str(cfg.oauth_options.get("flow") or "browser")
        commands.authenticate(ctx.home, cfg, selected, display)
        owner.check()
        if adopt and not plugin:
            ConfigStore(ctx.home.path).update(commit)
            print(f"  ✓ Saved auth: oauth for '{name}' in {ctx.home.path}/config.yaml")
        print(f"  ✓ Authenticated '{name}'")
        return True
    except (OSError, ValueError, TimeoutError) as error:
        print(f"  ✗ {_hide(Redactor(), str(error))}")
        return False
    except KeyboardInterrupt:
        print("\n  Cancelled.")
        return False


def login(ctx: Context[Login]) -> int:
    servers = commands.servers(ctx.home)
    name, flow = ctx.args.name, ctx.args.flow
    if ctx.args.all:
        selected = [(key, cfg) for key, cfg in servers.items() if cfg.get("auth") == "oauth" and cfg.get("url")]
        if not selected:
            print("  No OAuth-based MCP servers found in config.")
            return 0
        print(f"\n  Re-authenticating {len(selected)} OAuth server(s) one at a time...")
        successes = 0
        for key, cfg in selected:
            print(f"\n  ── {key} ──")
            successes += int(sign_in(ctx, key, cfg, flow=flow))
        print(f"\n  ✓ Re-authenticated {successes}/{len(selected)} server(s)")
        return 0 if successes == len(selected) else 1
    if not name:
        print("  ✗ Specify a server name, or use --all to re-auth every OAuth server.")
        print("  Usage: hermes mcp reauth <name>   |   hermes mcp reauth --all")
        return 1
    plugin = name not in servers
    entry = detail.plugins(ctx).get(name) if plugin else servers[name]
    if entry is None:
        detail.lookup(ctx, name)
        return 1
    return 0 if sign_in(ctx, name, entry, flow=flow, plugin=plugin) else 1
