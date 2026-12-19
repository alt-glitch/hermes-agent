"""What `hermes mcp add|remove|list|get|test|enable|disable|logout` does, as plain functions that
return data and print nothing. The `cli` lead renders them; `manage_connections` reuses the writes.

Every write goes through `ConfigStore` (one locked read-modify-write of `config.yaml`); an entry the
security screen refuses is never saved. `probe()` connects once with a private connection, lists
the tools and closes it, so it never disturbs a running session's servers.
"""

import re
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit

from hermes.core.config.store import ConfigStore
from hermes.core.config.yaml import Document
from hermes.core.home import Home
from hermes.core.profiles.ownership import marker
from hermes.tools.mcp.config import Context, ServerConfig, interpolate, section, server, server_enabled
from hermes.tools.mcp.screening import problems

if TYPE_CHECKING:
    from hermes.tools.mcp.client.oauth import Started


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


def with_plugins(tree: Mapping[str, Any],
                 plugins: Mapping[str, Mapping[str, object]]) -> dict[str, dict[str, Any]]:
    """Apply the same per-profile switches and filters in live sessions and the terminal picker."""
    servers = {str(k): dict(v) for k, v in section(tree, "mcp_servers").items() if isinstance(v, Mapping)}
    filters = section(section(tree, "plugins"), "mcp_tools")
    for name, entry in plugins.items():
        if name in section(tree, "mcp_servers"):
            continue
        server = dict(entry)
        options = section(filters, name)
        if isinstance(options.get("enabled"), bool):
            server["enabled"] = options["enabled"]
        server["tools"] = {k: options[k] for k in ("include", "exclude") if isinstance(options.get(k), list)}
        servers[name] = server
    return servers


def _entry(home: Home, name: str) -> dict[str, Any]:
    found = servers(home)
    if name not in found:
        raise NotConfigured(name, list(found))
    return found[name]


def save(home: Home, name: str, entry: Mapping[str, Any]) -> None:
    """Add or replace `mcp_servers.<name>`. Raises `Refused` for a suspicious entry."""
    if owner := marker(home):
        raise Refused(owner.message())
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


def remove(home: Home, name: str, *, expected: Mapping[str, Any] | None = None) -> None:
    """Delete the entry and the server's OAuth token files."""
    if owner := marker(home):
        raise Refused(owner.message())

    def change(doc: Document) -> None:
        if expected is not None and section(doc.data, "mcp_servers").get(name) != expected:
            raise Refused(f"Server '{name}' changed during confirmation. Try again.")
        delete_entry(doc, name)

    ConfigStore(home.path).update(change)
    logout(home, name, forget=True)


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


def logout(home: Home, name: str, *, forget: bool = False) -> None:
    from hermes.tools.mcp.client.oauth import Tokens

    Tokens(home.path, name).clear(forget=forget)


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
    ctx = Context(environ, cwd, environ.get("HOME", ""), str(home.path))
    if issues := problems(name, interpolate(dict(entry), ctx)[0]):
        raise Refused("; ".join(issues))
    parsed = server(name, entry, ctx, profile=str(home.profile))
    if parsed is None:
        raise ValueError(f"MCP server '{name}' names neither a url nor a command")
    return parsed


def resolve(home: Home, name: str, environ: Mapping[str, str], cwd: str) -> ServerConfig:
    return parse(home, name, _entry(home, name), environ, cwd)


_BEARER = re.compile(r"^Bearer\s+", re.IGNORECASE)


def api_key_name(server: str) -> str:
    """The profile `.env` variable that holds a server's API key or bearer token: `MCP_<NAME>_API_KEY`
    (`main`'s `_env_key_for_server`, shared by `hermes mcp add` and the desktop's key field)."""
    return "MCP_" + re.sub("[^A-Z0-9_]", "_", server.upper()).strip("_") + "_API_KEY"


def bearer_token(raw: str) -> str:
    """A pasted token without a `Bearer ` prefix of its own: the header template already says `Bearer
    ${...}`, and `Bearer Bearer <jwt>` gets a 401 (`main` #37792). Raises ValueError when no token is left."""
    token = _BEARER.sub("", raw.strip()).strip()
    if not token or token.lower() == "bearer":
        raise ValueError("Bearer token is required")
    return token


def bearer_header(variable: str) -> str:
    """The `Authorization` value config.yaml keeps: a reference to the `.env` variable, never the token."""
    return "Bearer ${" + variable + "}"


def store_secrets(home: Home, values: Mapping[str, str]) -> None:
    """Credentials the user entered, into the profile's `.env` (never into config.yaml)."""
    if not values:
        return

    def change(env: Any) -> None:
        if owner := marker(home):
            raise Refused(owner.message())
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
          timeout: float | None = None, *, cached_auth: bool = True) -> Probe:
    """Connect once, list the tools, close."""
    from hermes.tools.mcp.client.connection import Connection, Hooks
    from hermes.tools.mcp.client.lifecycle import State
    from hermes.tools.mcp.client.oauth import Tokens

    if owner := marker(home):
        return Probe(False, 0, error=owner.message())
    tokens = Tokens(home.path, cfg.name, cfg.url or "")
    hooks = Hooks(server_request=lambda _c, _m, _p: {},
                  bearer=lambda c: tokens.bearer() if cached_auth and c.oauth else None,
                  refresh=lambda c: cached_auth and c.oauth and tokens.refresh())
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
    return details(name, _entry(home, name))


def details(name: str, cfg: Mapping[str, Any]) -> dict[str, Any]:
    """Fields for a single inspection, from the same snapshot the probe will connect to."""
    return {"name": name, "transport": "http" if "url" in cfg else "stdio", "enabled": server_enabled(cfg),
            "url": cfg.get("url"), "command": cfg.get("command"), "args": [str(a) for a in cfg.get("args") or ()],
            "tools": cfg.get("tools")}


def login(home: Home, name: str) -> Any:
    """`hermes mcp login <name>`: start the browser sign-in; returns `Started` (`url` to open, `done`
    to wait on, `error` when it failed). Raises `NotConfigured`, or `ValueError` with the reason."""
    from hermes.tools.mcp.client.oauth import authorize

    entry = _entry(home, name)
    return authorize(home.path, name, str(entry.get("url") or ""), entry.get("oauth"))


def sign_in(home: Home, cfg: ServerConfig, relay: str = "") -> Started:
    """Use the reviewed connection's URL, even if a concurrent edit changes the file. `relay`: the client's own
    loopback redirect, for a backend the browser cannot reach (the client hands the redirect in)."""
    from hermes.tools.mcp.client.oauth import authorize

    return authorize(home.path, cfg.name, cfg.url or "", cfg.oauth_options, relay=relay)


def authenticate(home: Home, cfg: ServerConfig, flow: str, display: Callable[[str, str], None]) -> None:
    """Sign in and wait for tokens to reach disk before a short-lived CLI process exits."""
    from hermes.tools.mcp.client.oauth import authorize, authorize_device

    if not cfg.url:
        raise ValueError(f"Server '{cfg.name}' has no URL — not an OAuth-capable server")
    if flow == "device":
        authorize_device(home.path, cfg.name, cfg.url, cfg.oauth_options, display)
    elif flow == "browser":
        started = authorize(home.path, cfg.name, cfg.url, cfg.oauth_options)
        display(started.url, "")
        started.done.wait()
        if started.error:
            raise ValueError(started.error[0])
    else:
        raise ValueError("oauth.flow must be browser or device")
