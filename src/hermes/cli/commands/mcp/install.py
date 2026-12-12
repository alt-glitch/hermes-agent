"""Discover an MCP server before choosing tools and committing the reviewed entry."""

import getpass
import os
import re
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit

from hermes.cli.commands.config import effective
from hermes.cli.commands.config.keys import is_secret_key
from hermes.cli.commands.mcp import _hide, detail, selection
from hermes.core.config.store import ConfigStore
from hermes.core.profiles.ownership import ProfileOwner
from hermes.core.redact import Redactor
from hermes.core.text import sanitize_display_text
from hermes.tools.mcp import commands, screen
from hermes.tools.mcp.config import section

if TYPE_CHECKING:
    from hermes.cli.context import Context
    from hermes.cli.table.mcp import Add
    from hermes.core.config.yaml import Document

_ENV_NAME = re.compile(r"[a-zA-Z_][a-zA-Z0-9_]*")
_REFERENCE = re.compile(r"\$\{[a-zA-Z_][a-zA-Z0-9_]*\}")


def _target(args: Add) -> tuple[str | None, str | None, list[str]]:
    url, cmd = args.url, args.mcp_command
    words = args.args[1:] if args.args[:1] == ["--"] else args.args
    positionals = args.target[1:] if args.target[:1] == ["--"] else args.target
    if positionals and not (url or cmd):
        if len(positionals) == 1 and positionals[0].startswith(("https://", "http://")):
            url = positionals[0]
        else:
            cmd, words = positionals[0], [*positionals[1:], *words]
    if args.preset:
        if args.preset != "codex":
            raise ValueError(f"Unknown MCP preset: {args.preset}")
        if not (url or cmd):
            cmd, words = "codex", ["mcp-server"]
    return url, cmd, words


def _env_key(server: str) -> str:
    return "MCP_" + re.sub("[^A-Z0-9_]", "_", server.upper()).strip("_") + "_API_KEY"


def _entry(args: Add, secrets: dict[str, str]) -> dict[str, Any]:
    if not args.name.strip() or sanitize_display_text(args.name) != args.name:
        raise ValueError("A printable server name is required.")
    url, cmd, words = _target(args)
    if url:
        if args.env:
            raise ValueError("--env is only supported for stdio MCP servers (--command or stdio presets)")
        parts = urlsplit(url)
        if parts.scheme not in {"http", "https"} or not parts.hostname:
            raise ValueError("An HTTP or HTTPS endpoint is required.")
        return {"url": url}
    if not cmd:
        raise ValueError("Must specify --url <endpoint>, --command <cmd>, or --preset <name>")
    entry: dict[str, Any] = {"command": cmd}
    if words:
        entry["args"] = words
    env: dict[str, str] = {}
    for raw in args.env:
        key, sep, value = raw.strip().partition("=")
        key = key.strip()
        if not sep:
            raise ValueError("Invalid --env value (expected KEY=VALUE)")
        if not _ENV_NAME.fullmatch(key):
            raise ValueError(f"Invalid --env variable name '{key}'")
        if is_secret_key(key) and value and not _REFERENCE.fullmatch(value):
            private = _env_key(args.name).removesuffix("API_KEY") + key
            secrets[private] = value
            value = "${" + private + "}"
        env[key] = value
    if env:
        entry["env"] = env
    return entry


def _auth(args: Add, entry: dict[str, Any], secrets: dict[str, str], env: Mapping[str, str],
          previous: Mapping[str, Any] | None) -> None:
    print()
    if args.auth == "oauth":
        entry["auth"] = "oauth"
        return
    print(f"  Connecting to {_hide(Redactor(), entry['url'])}")
    if not detail.confirm("Does this server require authentication?", default=True):
        return
    key = _env_key(args.name)
    if env.get(key) and (not previous or previous.get("url") == entry["url"]):
        print(f"  ✓ {key}: already configured")
    else:
        token = getpass.getpass("  API key / Bearer token: ").strip()
        if not token:
            return
        token = re.sub(r"^Bearer\s+", "", token, flags=re.I).strip()
        if not token or token.lower() == "bearer":
            raise ValueError("Bearer token is required")
        secrets[key] = token
    entry["headers"] = {"Authorization": "Bearer ${" + key + "}"}


def _select(name: str, found: commands.Probe, entry: dict[str, Any]) -> bool:
    if not found.ok:
        print(f"  ✗ Failed to connect: {_hide(Redactor(), found.error)}")
        if found.next_step:
            print(f"  {found.next_step}")
        if not detail.confirm("Save config anyway (you can test later)?", default=False):
            return False
        entry["enabled"] = False
        return True
    if not found.tools:
        print("  ⚠ Server connected but reported no tools.")
        return detail.confirm("Save config anyway?", default=True)
    print(f"\n  ✓ Connected! Found {len(found.tools)} tool(s) from '{name}':\n")
    detail.show_tools(found.tools, 40, 60)
    print()
    answer = input(f"  Enable all {len(found.tools)} tools? [Y/n/select]: ").strip().lower()
    if answer in ("n", "no"):
        print("  Cancelled — server not saved.")
        return False
    if answer in ("s", "select"):
        selected = selection.choose(name, found.tools, set(range(len(found.tools))))
        if not selected:
            print("  No tools selected — server not saved.")
            return False
        entry["tools"] = {"include": [found.tools[i][0] for i in sorted(selected)]}
    entry["enabled"] = True
    return True


def add(ctx: Context[Add]) -> int:
    args, name = ctx.args, ctx.args.name
    owner = ProfileOwner.bind(ctx.home.path)
    if reason := owner.problem():
        print(f"  ✗ {reason}")
        return 1
    secrets: dict[str, str] = {}
    try:
        entry = _entry(args, secrets)
        if not detail.writable(ctx, name):
            return 1
        old = commands.servers(ctx.home).get(name)
        if old is not None and not detail.confirm(f"Server '{name}' already exists. Overwrite?", default=False):
            print("  Cancelled.")
            return 0
        if issues := screen(name, entry):
            raise ValueError("; ".join(issues))
        env, cwd = effective.secrets(ctx), os.getcwd()
        if "url" in entry:
            _auth(args, entry, secrets, env, old)
        owner.check()
        cfg = commands.parse(ctx.home, name, entry, {**env, **secrets}, cwd)
        print(f"\n  Connecting to '{name}'...")
        found = commands.probe(ctx.home, cfg, env, cwd, cached_auth=bool(old and old.get("url") == cfg.url))
        owner.check()
        if not _select(name, found, entry):
            return 0

        def commit(doc: Document) -> None:
            owner.check()
            if section(doc.data, "mcp_servers").get(name) != old:
                raise commands.Refused(f"Server '{name}' changed during discovery. Try again.")
            if old and old.get("url") != entry.get("url"):
                commands.logout(ctx.home, name)
            commands.store_secrets(ctx.home, secrets)
            doc.set(("mcp_servers", name), entry)

        owner.check()
        ConfigStore(ctx.home.path).update(commit)
    except (EOFError, KeyboardInterrupt):
        print("\n  Cancelled.")
        return 0
    except (ValueError, OSError) as error:
        print(f"  ✗ {_hide(Redactor(exact_secrets=secrets.values()), str(error))}")
        return 1
    if not found.ok:
        print(f"  ✓ Saved '{name}' to config (disabled)")
        print(f"  Fix the issue, then: hermes mcp test {name}")
    elif not found.tools:
        print(f"  ✓ Saved '{name}' to config")
    else:
        count = len(section(entry, "tools").get("include", found.tools))
        print(f"\n  ✓ Saved '{name}' to {ctx.home.path}/config.yaml ({count}/{len(found.tools)} tools enabled)")
        print("  Open sessions reconcile MCP server changes automatically.")
    return 0
