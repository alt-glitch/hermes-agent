"""MCP management for one profile. Reads only describe configuration. Testing a connection
or starting a browser sign-in requires an explicit request against the reviewed revision."""

import os
import re
import time
from collections.abc import Callable, Mapping
from typing import TYPE_CHECKING
from urllib.parse import urlsplit

from hermes.core.config.env import NAME, UNWRITABLE, write_denied
from hermes.core.fs import LockTimeout
from hermes.core.profiles.ownership import marker
from hermes.rpc import mcp_types as mt
from hermes.rpc import methods as m
from hermes.rpc.handlers import config_files
from hermes.rpc.server import Call, Fail, Handlers
from hermes.tools.mcp import commands, signins
from hermes.tools.mcp.config import Context, ToolFilter, parse, server_enabled
from hermes.tools.mcp.manage import McpTarget, validate

if TYPE_CHECKING:
    from hermes.core.config.yaml import Document
    from hermes.core.home import Home
    from hermes.rpc.assembly import Services
    from hermes.tools.mcp.config import ServerConfig


def register(handlers: Handlers[Services]) -> None:
    handlers.add(m.MCP_LIST)(servers)
    handlers.add(m.MCP_ADD)(add)
    handlers.add(m.MCP_ENABLE)(enable)
    handlers.add(m.MCP_FILTER)(filter_tools)
    handlers.add(m.MCP_REMOVE)(remove)
    handlers.add(m.MCP_PROBE)(probe)
    handlers.add(m.MCP_LOGIN)(login)
    handlers.add(m.MCP_LOGIN_POLL)(login_poll)
    handlers.add(m.MCP_LOGIN_CANCEL)(login_cancel)
    handlers.add(m.MCP_LOGIN_CALLBACK)(login_callback)
    handlers.add(m.MCP_LOGOUT)(logout)
    handlers.add(m.MCP_SET_KEY)(set_key)
    handlers.add(m.MCP_STATUS)(status)


def _local(home: Home) -> None:
    if owner := marker(home):
        raise Fail("unsupported", owner.message())


def _entries(tree: Mapping[str, object]) -> Mapping[str, object]:
    entries = tree.get("mcp_servers")
    if entries is None:
        return {}
    if not isinstance(entries, Mapping):
        raise Fail("invalid_params", "mcp_servers must be a mapping in config.yaml", path="$.mcp_servers")
    return entries


def _parse(home: Home, name: str, raw: object, env: Mapping[str, str]) -> tuple[ServerConfig | None, str]:

    ctx = Context(env, os.getcwd(), env.get("HOME", ""), str(home.path))
    try:
        settings = parse({"mcp_servers": {name: raw}}, ctx, profile=str(home.profile))
    except (ValueError, TypeError):
        return None, "Invalid MCP server configuration."
    if settings.safe_mode:
        return None, "MCP is disabled in safe mode."
    if name in settings.rejected:
        return None, "MCP security checks refused this server."
    if (server := settings.servers.get(name)) is None:
        return None, "Missing server URL or command."
    if server.unresolved:
        return server, "Set these variables in the profile: " + ", ".join(server.unresolved)
    return server, ""


def _summary(home: Home, name: str, raw: object, env: Mapping[str, str]) -> mt.McpServer:

    cfg, problem = _parse(home, name, raw, env)
    entry = raw if isinstance(raw, Mapping) else {}
    oauth = str(entry.get("auth", "")).lower() == "oauth"
    filters = ToolFilter.parse(entry.get("tools"))
    # Arguments, headers, env and even a URL's path may hold credentials. Leave them on disk.
    target = str(entry.get("command") or "")
    if url := entry.get("url"):
        try:
            parts = urlsplit(str(url))
            target = parts.hostname or ""
            if parts.port:
                target += f":{parts.port}"
        except ValueError:
            target, problem = "", "Invalid server URL."
    return mt.McpServer(name=name, enabled=server_enabled(entry), transport=str(cfg.transport) if cfg else "",
                        target=target, oauth=oauth, signed_in=oauth and commands.signed_in(home, name),
                        include=filters.include, exclude=filters.exclude, problem=problem)


def servers(call: Call[Services], params: m.Empty) -> mt.McpServers:
    home = call.services.home
    snapshot = config_files.read(home)
    env = config_files.environ(home)
    rows = tuple(_summary(home, str(k), v, env) for k, v in _entries(snapshot.user).items())
    return mt.McpServers(servers=rows, revision=snapshot.revision)


def _entry(tree: Mapping[str, object], name: str) -> object:
    rows = _entries(tree)
    if name not in rows:
        raise Fail("not_found", f"No MCP server named {name!r}.", path="$.name")
    return rows[name]


def _write(call: Call[Services], params: mt.McpRef, change: Callable[[Document], None]) -> m.Ok:
    def apply(doc: Document) -> None:
        _entry(doc.data, params.name)
        change(doc)

    config_files.write(call.services.home, apply, params.revision)
    config_files.changed(call.services, "mcp_servers")
    return m.Ok()


def add(call: Call[Services], params: mt.AddMcp) -> m.Ok:

    _local(call.services.home)
    name = params.name
    target = McpTarget(name, url=params.url.strip() or None, command=params.command.strip() or None,
                       args=params.args, env=tuple(params.env.items()), headers=tuple(params.headers.items()),
                       auth="oauth" if params.oauth else None)
    if target.url:
        if target.env:
            raise Fail("invalid_params", "Use headers for an HTTP connection.", path="$.env")
        try:
            parts = urlsplit(target.url)
            if parts.username or parts.password:
                raise ValueError
            _ = parts.port
        except ValueError:
            raise Fail("invalid_params", "Use a valid server URL without embedded credentials.", path="$.url") from None
    if problem := validate("install", [], [target]):
        raise Fail("invalid_params", problem, path="$")

    def insert(doc: Document) -> None:
        if name in _entries(doc.data):
            raise Fail("conflict", f"An MCP server named {name!r} already exists.", path="$.name")
        doc.set(("mcp_servers", name), {**target.entry(), "enabled": params.enabled})

    config_files.write(call.services.home, insert, params.revision)
    config_files.changed(call.services, "mcp_servers")
    return m.Ok()


def enable(call: Call[Services], params: mt.EnableMcp) -> m.Ok:

    def change(doc: Document) -> None:
        if not isinstance(_entry(doc.data, params.name), Mapping):
            raise Fail("invalid_params", "Invalid MCP server configuration.", path="$.name")
        commands.set_entry_enabled(doc, params.name, params.enabled)

    return _write(call, params, change)


def filter_tools(call: Call[Services], params: mt.FilterMcp) -> m.Ok:
    if params.include is not None and params.exclude:
        raise Fail("invalid_params", "Choose either included or excluded tools.", path="$.exclude")

    def change(doc: Document) -> None:
        entry = _entry(doc.data, params.name)
        if not isinstance(entry, Mapping) or not isinstance(entry.get("tools", {}), Mapping):
            raise Fail("invalid_params", "Invalid MCP tools configuration.", path="$.name")
        for key, names in (("include", params.include), ("exclude", params.exclude or None)):
            path = ("mcp_servers", params.name, "tools", key)
            if names is None:
                doc.delete(path)
            else:
                doc.set(path, list(names))

    return _write(call, params, change)


def remove(call: Call[Services], params: mt.McpRef) -> m.Ok:

    _local(call.services.home)
    result = _write(call, params, lambda doc: commands.delete_entry(doc, params.name))
    commands.logout(call.services.home, params.name)
    return result


def _reviewed(home: Home, params: mt.McpRef) -> object:
    snapshot = config_files.read(home)
    if snapshot.revision != params.revision:
        raise Fail("conflict", "Server configuration changed. Refresh and review it.", revision=snapshot.revision)
    return _entry(snapshot.user, params.name)


def _connection(home: Home, params: mt.McpRef, env: Mapping[str, str]) -> ServerConfig:
    server, problem = _parse(home, params.name, _reviewed(home, params), env)
    if not server or problem:
        raise Fail("unsupported", problem)
    return server


_NO_TOKEN = "OAuth authentication required — no token found."


def _live(call: Call[Services], cfg: ServerConfig) -> commands.Probe | None:
    """The tools an open conversation's live connection found, when it was opened with this same server (main's
    probe_or_live_mcp_server); most recently used conversation first."""
    for hub in call.services.engine.mcp_hubs():
        held = hub.live(cfg.name)
        if held is None:
            continue
        opened, found = held
        if (opened.url, opened.command, opened.args) != (cfg.url, cfg.command, cfg.args):
            continue  # edited since that conversation connected: its tools may be another server's
        listed = tuple((str(t.get("name")), str(t.get("description") or "")) for t in found.tools)
        return commands.Probe(True, 0, listed, resources="resources" in found.capabilities,
                              prompts="prompts" in found.capabilities)
    return None


def probe(call: Call[Services], params: mt.ProbeMcp) -> mt.McpProbe:
    home = call.services.home
    _local(call.services.home)
    env = config_files.environ(home)
    cfg = _connection(home, params, env)
    checked = (None if params.refresh else _live(call, cfg)) or commands.probe(home, cfg, env, os.getcwd())
    if checked.ok and cfg.oauth and not commands.signed_in(home, cfg.name):
        # A server that lists tools without a token is not signed in (main #34807: anonymous answers passed as
        # authenticated, then every tool call hung).
        return mt.McpProbe(ok=False, seconds=checked.seconds, tools=(), error=_NO_TOKEN,
                           next_step=f"Sign in: hermes mcp login {cfg.name}", resources=False, prompts=False)
    tools = tuple(mt.McpTool(name=k, description=v, enabled=cfg.tools.allows(k)) for k, v in checked.tools)
    # Exceptions passed up from a transport can contain its expanded URI or headers.
    error = ""
    if not checked.ok:
        if "401" in checked.error or "403" in checked.error:
            error = "The server rejected the sign-in."
        elif "timed out" in checked.error.lower():
            error = "The connection timed out."
        else:
            error = "Could not connect to the server."
    return mt.McpProbe(ok=checked.ok, seconds=checked.seconds, tools=tools, error=error,
                       next_step=checked.next_step, resources=checked.resources, prompts=checked.prompts)


def _signins(services: Services) -> signins.SignIns:
    with services.mcp_signins_lock:
        if services.mcp_signins is None:
            services.mcp_signins = signins.SignIns()
        return services.mcp_signins


def login(call: Call[Services], params: mt.StartMcpSignIn) -> mt.McpLogin:
    """Start a browser sign-in held by id (`main`'s mcp.servers.oauth.start): the desktop opens `url` and polls the
    id, so a refused or abandoned sign-in comes back with its reason. With `client_redirect_uri` the client catches
    the redirect itself and relays it (a remote backend the browser cannot reach)."""
    home = call.services.home
    _local(call.services.home)
    cfg = _connection(home, params, config_files.environ(home))
    if not cfg.oauth or not cfg.url:
        raise Fail("unsupported", "Only HTTP servers configured for OAuth can sign in.")
    relay = params.client_redirect_uri.strip()
    if relay:
        try:
            relay = signins.relay_redirect(relay)
        except ValueError as bad:
            raise Fail("invalid_params", str(bad), path="$.client_redirect_uri") from None
    try:
        session, url = _signins(call.services).start(cfg.name, lambda: commands.sign_in(home, cfg, relay))
    except signins.Busy as busy:
        raise Fail("conflict", str(busy)) from None
    except (OSError, ValueError):
        raise Fail("unsupported", "Could not start OAuth. Check the server URL and sign-in settings.") from None
    return mt.McpLogin(url=url, session=session)


def _outcome(poll: signins.Poll) -> mt.McpSignIn:
    return mt.McpSignIn(status=poll.outcome, error=poll.error)


def login_poll(call: Call[Services], params: mt.McpSignInRef) -> mt.McpSignIn:
    return _outcome(_signins(call.services).poll(params.session, params.name))


def login_cancel(call: Call[Services], params: mt.McpSignInRef) -> mt.McpSignIn:
    return _outcome(_signins(call.services).cancel(params.session, params.name))


def login_callback(call: Call[Services], params: mt.McpSignInCallback) -> mt.McpSignIn:
    query = {key: value for key, value in (("code", params.code), ("state", params.state), ("error", params.error),
                                           ("iss", params.iss)) if value}
    return _outcome(_signins(call.services).deliver(params.session, params.name, query))


def logout(call: Call[Services], params: mt.McpRef) -> m.Ok:

    _local(call.services.home)
    _reviewed(call.services.home, params)
    commands.logout(call.services.home, params.name)
    config_files.changed(call.services, "mcp_servers")
    return m.Ok()


def set_key(call: Call[Services], params: mt.SetMcpKey) -> mt.McpKeySaved:
    """`main`'s `mcp.servers.set_api_key`: the secret into `.env` first, then only a reference into config.yaml
    (an HTTP server's `Authorization: Bearer ${VAR}` header, a local server's `env` entry). Other headers and
    env entries stay as they are."""
    home = call.services.home
    _local(home)
    variable = params.env_var.strip() or commands.api_key_name(params.name)
    if not NAME.fullmatch(variable) or write_denied(variable):
        raise Fail("invalid_params", "Use a variable name of letters, digits and _.", path="$.env_var")
    entry = _reviewed(home, params)
    if not isinstance(entry, Mapping):
        raise Fail("invalid_params", "Invalid MCP server configuration.", path="$.name")
    remote = bool(entry.get("url"))
    value = params.value.strip()
    if remote:
        try:
            value = commands.bearer_token(value)
        except ValueError:
            raise Fail("invalid_params", "Enter the API key or bearer token.", path="$.value") from None
    if not value:
        raise Fail("invalid_params", "Enter the API key or bearer token.", path="$.value")
    if UNWRITABLE.search(value):
        raise Fail("invalid_params", "A key cannot hold line breaks or NUL.", path="$.value")
    try:
        commands.store_secrets(home, {variable: value})
    except LockTimeout:
        raise Fail("busy", "Another program is writing .env; retry.") from None
    config_files.changed(call.services, "secrets")
    reference = "${" + variable + "}"

    def change(doc: Document) -> None:
        current = _entry(doc.data, params.name)
        block = "headers" if remote else "env"
        keyed = current.get(block) if isinstance(current, Mapping) else None
        if not isinstance(keyed, Mapping):
            doc.set(("mcp_servers", params.name, block), {})
        if remote:
            doc.set(("mcp_servers", params.name, "headers", "Authorization"), commands.bearer_header(variable))
        else:
            doc.set(("mcp_servers", params.name, "env", variable), reference)

    config_files.write(home, change, params.revision)
    config_files.changed(call.services, "mcp_servers")
    return mt.McpKeySaved(env_var=variable, revision=config_files.read(home).revision)


_SEEN = ("connected", "connecting", "failed", "lazy")
# main's desktop `isLoopbackPreviewUrl` (lib/local-preview.ts): the hosts that are this machine.
_LOOPBACK = re.compile(r"^(localhost|127(?:\.\d{1,3}){3}|0\.0\.0\.0|::1)$")


def _local_server(raw: object) -> bool:
    """A spawned command or a loopback URL (main's `isLocalMcpServer`)."""
    url = raw.get("url") if isinstance(raw, Mapping) else None
    if not isinstance(url, str):
        return True
    try:
        parts = urlsplit(url)
    except ValueError:
        return False
    return parts.scheme in ("http", "https") and bool(_LOOPBACK.match((parts.hostname or "").rstrip(".")))


def _status_row(name: str, raw: Mapping[str, object], configured: object | None) -> mt.McpServerStatus:
    tools = raw.get("tools")
    return mt.McpServerStatus(
        name=name, transport=str(raw.get("transport", "")), tools=tools if isinstance(tools, int) else 0,
        connected=raw.get("connected") is True, disabled=raw.get("disabled") is True,
        status=str(raw.get("status", "configured")), needs_auth=raw.get("needs_auth") is True,
        source="plugin" if configured is None else "config",
        local=raw.get("transport") == "stdio" if configured is None else _local_server(configured))


def status(call: Call[Services], params: m.Empty) -> mt.McpStatus:
    """What the conversations open in this server last saw of each server (`main`'s `mcp.servers.status`). It
    never connects, probes or starts a sign-in: a probe of its own raced start-up connections, evicted
    single-session servers and opened sign-in tabs nobody asked for (`main` #133155, #89576, #142406)."""
    home = call.services.home
    env = config_files.environ(home)
    configured = _entries(config_files.read(home).user)
    rows: dict[str, mt.McpServerStatus] = {}
    for name, raw in configured.items():
        cfg, _problem = _parse(home, str(name), raw, env)
        disabled = not server_enabled(raw if isinstance(raw, Mapping) else {})
        rows[str(name)] = mt.McpServerStatus(
            name=str(name), transport=str(cfg.transport) if cfg else "", tools=0, connected=False,
            disabled=disabled, status="disabled" if disabled else "configured", needs_auth=False, source="config",
            local=_local_server(raw))
    for hub in call.services.engine.mcp_hubs():  # most recently used conversation first
        for raw in hub.status():
            name = str(raw.get("name", ""))
            known = rows.get(name)
            if known is None and name not in hub.plugin_servers:
                continue  # removed from config.yaml since that conversation opened: it is not configured
            if known is not None and known.disabled:
                continue  # turned off in config.yaml: config wins over a conversation that still holds it
            seen = _status_row(name, raw, configured.get(name))
            if known is None or (known.status not in _SEEN and (seen.status in _SEEN or seen.needs_auth)):
                rows[name] = seen
    return mt.McpStatus(servers=tuple(rows.values()), checked_at=int(time.time() * 1000))
