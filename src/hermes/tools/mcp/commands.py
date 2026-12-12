"""What `hermes mcp add|remove|list|get|test|enable|disable|logout` does, as plain functions that
return data and print nothing. The `cli` lead renders them; `manage_connections` reuses the writes.

Every write goes through `ConfigStore` (one locked read-modify-write of `config.yaml`); an entry the
security screen refuses is never saved. `probe()` connects once with a private connection, lists
the tools and closes it, so it never disturbs a running session's servers.
"""

import re
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlsplit

from hermes.core.config.store import ConfigStore
from hermes.core.config.yaml import Document
from hermes.core.home import Home
from hermes.tools.mcp.config import Context, ServerConfig, section, server, server_enabled
from hermes.tools.mcp.screening import problems


class NotConfigured(LookupError):
    """No `mcp_servers.<name>` entry; `configured` names the ones that exist."""

    def __init__(self, name: str, configured: Sequence[str]) -> None:
        super().__init__(f"Server '{name}' not found in config.")
        self.name, self.configured = name, tuple(configured)


class Refused(ValueError):
    """The entry is shaped like an attack (`screening`); it was not saved."""


def servers(home: Home) -> dict[str, dict[str, Any]]:
    """`mcp_servers` as the file holds it (references unexpanded)."""
    raw = ConfigStore(home.path).user().get("mcp_servers")
    return {str(k): dict(v) for k, v in raw.items() if isinstance(v, Mapping)} if isinstance(raw, Mapping) else {}


def _entry(home: Home, name: str) -> dict[str, Any]:
    found = servers(home)
    if name not in found:
        raise NotConfigured(name, list(found))
    return found[name]


def save(home: Home, name: str, entry: Mapping[str, Any]) -> None:
    """Add or replace `mcp_servers.<name>`. Raises `Refused` for a suspicious entry."""
    if issues := problems(name, entry):
        raise Refused("; ".join(issues))
    ConfigStore(home.path).set(("mcp_servers", name), dict(entry))


def add(home: Home, name: str, *, url: str | None = None, command: str | None = None, args: Sequence[str] = (),
        env: Mapping[str, str] | None = None, headers: Mapping[str, str] | None = None, auth: str | None = None,
        ) -> dict[str, Any]:
    """The entry `hermes mcp add` writes; returns it."""
    entry: dict[str, Any] = {"url": url} if url else {"command": command or "", "args": list(args)}
    if url and headers:
        entry["headers"] = dict(headers)
    if url and auth == "oauth":
        entry["auth"] = "oauth"
    if not url and env:
        entry["env"] = dict(env)
    save(home, name, entry)
    return entry


def delete_entry(doc: Document, name: str) -> None:
    current = doc.data.get("mcp_servers")
    if not isinstance(current, Mapping) or name not in current:
        raise NotConfigured(name, list(current or {}))
    doc.delete(("mcp_servers",) if len(current) == 1 else ("mcp_servers", name))


def remove(home: Home, name: str) -> None:
    """Delete the entry and the server's OAuth token files."""
    ConfigStore(home.path).update(lambda doc: delete_entry(doc, name))
    logout(home, name)


def set_entry_enabled(doc: Document, name: str, enabled: bool) -> None:
    """Write `enabled`, dropping the legacy `disabled` key."""
    current = doc.data.get("mcp_servers")
    if not isinstance(current, Mapping) or not isinstance(current.get(name), Mapping):
        raise NotConfigured(name, list(current or {}))
    if "disabled" in current[name]:
        doc.delete(("mcp_servers", name, "disabled"))
    doc.set(("mcp_servers", name, "enabled"), bool(enabled))


def set_enabled(home: Home, name: str, enabled: bool) -> None:
    ConfigStore(home.path).update(lambda doc: set_entry_enabled(doc, name, enabled))


def signed_in(home: Home, name: str) -> bool:
    """Does this server have an access token? No refresh or network request."""
    from hermes.tools.mcp.client.oauth import Tokens

    return Tokens(home.path, name).present()


def logout(home: Home, name: str) -> None:
    from hermes.tools.mcp.client.oauth import Tokens

    Tokens(home.path, name).clear()


@dataclass(frozen=True, slots=True)
class Row:
    """One line of `hermes mcp list`."""

    name: str
    transport: str            # "http" or "stdio"
    target: str               # url, or command and its first two arguments
    tools: str                # "all", "N selected", "-N excluded"
    enabled: bool
    legacy_disabled: bool     # disabled only by the legacy `disabled: true` key


def rows(home: Home) -> list[Row]:
    out = []
    for name, cfg in servers(home).items():
        tools = section(cfg, "tools")
        include, exclude = tools.get("include"), tools.get("exclude")
        shown = (f"{len(include) if isinstance(include, list) else 1} selected" if include is not None
                 else f"-{len(exclude) if isinstance(exclude, list) else 1} excluded" if exclude else "all")
        listed = cfg.get("args")
        args: list[Any] = listed if isinstance(listed, list) else []
        target = str(cfg["url"]) if "url" in cfg else " ".join([str(cfg.get("command") or ""), *map(str, args[:2])])
        enabled = server_enabled(cfg)
        out.append(Row(name, "http" if "url" in cfg else "stdio", target.strip(), shown, enabled,
                       not enabled and server_enabled({k: v for k, v in cfg.items() if k != "disabled"})))
    return out


@dataclass(frozen=True, slots=True)
class Probe:
    """`hermes mcp test`: whether a connect worked, how long it took, and what it found."""

    ok: bool
    seconds: float
    tools: tuple[tuple[str, str], ...] = ()
    error: str = ""
    next_step: str = ""
    resources: bool = False
    prompts: bool = False
    instructions: str = ""
    extra: Mapping[str, Any] = field(default_factory=dict)


def parse(home: Home, name: str, entry: Mapping[str, Any], environ: Mapping[str, str], cwd: str) -> ServerConfig:
    """*entry* as a connection would use it (references expanded from *environ*)."""
    parsed = server(name, entry, Context(environ, cwd, environ.get("HOME", ""), str(home.path)),
                    profile=str(home.profile))
    if parsed is None:
        raise ValueError(f"MCP server '{name}' names neither a url nor a command")
    return parsed


def resolve(home: Home, name: str, environ: Mapping[str, str], cwd: str) -> ServerConfig:
    return parse(home, name, _entry(home, name), environ, cwd)


def store_secrets(home: Home, values: Mapping[str, str]) -> None:
    """Credentials the user entered, into the profile's `.env` (never into config.yaml)."""
    if not values:
        return

    def change(env: Any) -> None:
        for key, value in values.items():
            env.set(key, value)

    ConfigStore(home.path).update_env(change)


_FLAG_VALUE = re.compile(r"^(--?[A-Za-z0-9][\w-]*(?:token|key|secret|password|auth)[\w-]*)=(.+)$", re.IGNORECASE)


def launch(entry: Mapping[str, Any]) -> str:
    """What an entry runs or contacts, for a consent line: the URL without credentials, or the
    command line with secret-looking flag values masked."""
    if isinstance(entry.get("url"), str) and entry["url"].strip():
        parts = urlsplit(entry["url"].strip())
        netloc = parts.hostname or ""
        netloc += f":{parts.port}" if parts.port else ""
        return parts._replace(netloc=netloc, query="").geturl()
    args = entry.get("args")
    argv = [args] if isinstance(args, str) else [str(a) for a in args or () if a is not None]
    shown = [m[1] + "=***" if (m := _FLAG_VALUE.match(a)) else a for a in argv]
    return " ".join([str(entry.get("command") or ""), *shown]).strip()


def probe(home: Home, cfg: ServerConfig, environ: Mapping[str, str], cwd: str,
          timeout: float | None = None) -> Probe:
    """Connect once, list the tools, close."""
    from hermes.tools.mcp.client.connection import Connection, Hooks
    from hermes.tools.mcp.client.lifecycle import State
    from hermes.tools.mcp.client.oauth import Tokens

    tokens = Tokens(home.path, cfg.name, cfg.url or "")
    hooks = Hooks(server_request=lambda _c, _m, _p: {}, bearer=lambda c: tokens.bearer() if c.oauth else None,
                  refresh=lambda c: c.oauth and tokens.refresh())
    conn = Connection(cfg, environ={**environ, "HERMES_HOME": str(home.path)}, cwd=cwd,
                      stderr_log=home.path / "logs" / "mcp-stderr.log", hooks=hooks)
    began = time.monotonic()
    try:
        conn.start()
        conn.settled(timeout or cfg.connect_timeout)
        seconds = time.monotonic() - began
        found = conn.discovered
        if conn.state is not State.LIVE or found is None:
            error = conn.error or f"Connecting to MCP server '{cfg.name}' timed out after {seconds:.0f}s"
            return Probe(False, seconds, error=error, next_step=_next_step(cfg.name, error))
        listed = tuple((str(t.get("name")), str(t.get("description") or "")) for t in found.tools)
        return Probe(True, seconds, listed, resources="resources" in found.capabilities,
                     prompts="prompts" in found.capabilities, instructions=found.instructions)
    finally:
        conn.close()


def _next_step(name: str, error: str) -> str:
    """The one command that fixes the common probe failures."""
    if "401" in error or "403" in error:
        return f"The server rejected the sign-in. Run: hermes mcp login {name}"
    if "missing executable" in error:
        return f"Install that command, or set mcp_servers.{name}.command in config.yaml to its full path."
    return f"Check the server is running and the URL/command in its config, then run: hermes mcp test {name}"


def test(home: Home, name: str, environ: Mapping[str, str], cwd: str) -> Probe:
    """`hermes mcp test <name>`; raises `NotConfigured` (the CLI's exit 3)."""
    return probe(home, resolve(home, name, environ, cwd), environ, cwd)


def get(home: Home, name: str) -> dict[str, Any]:
    """`hermes mcp get <name> --json` without the probe: the entry's shape."""
    cfg = _entry(home, name)
    return {"name": name, "transport": "http" if "url" in cfg else "stdio", "enabled": server_enabled(cfg),
            "url": cfg.get("url"), "command": cfg.get("command"), "args": [str(a) for a in cfg.get("args") or ()],
            "tools": cfg.get("tools")}


def login(home: Home, name: str) -> Any:
    """`hermes mcp login <name>`: start the browser sign-in; returns `Started` (`url` to open, `done`
    to wait on, `error` when it failed). Raises `NotConfigured`, or `ValueError` with the reason."""
    from hermes.tools.mcp.client.oauth import authorize

    entry = _entry(home, name)
    return authorize(home.path, name, str(entry.get("url") or ""), entry.get("oauth"))


def sign_in(home: Home, cfg: ServerConfig) -> str:
    """Use the reviewed connection's URL, even if a concurrent edit changes the file."""
    from hermes.tools.mcp.client.oauth import authorize

    return authorize(home.path, cfg.name, cfg.url or "", cfg.oauth_options).url
