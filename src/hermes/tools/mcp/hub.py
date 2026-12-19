"""The MCP servers of one profile: one `Connection` per configured server, and their tools as specs.

Each session hands the same hub to its `SurfaceContext` and
`ToolContext` it builds (`mcp=hub`); `close()` ends every server it started.

- `refresh(config)` reads the settings and reconciles: new or changed servers get a fresh
  connection (connecting in the background unless `lazy`), removed or disabled ones are closed,
  and a parked server is woken, so a reload never leaves a recovered server parked.
- `offer(ctx)` is what a surface build calls: the specs of this session's servers, waiting at most
  `mcp_discovery_timeout` (one-shot: `mcp_single_query_discovery_timeout`) for servers still
  connecting. A server that misses the window, or a lazy one, is offered from the schema cache
  (`cache/mcp_schema_cache.json`) when its fingerprint matches; otherwise its tools arrive later.
- `late(pick)` answers the specs that became live after a surface was built; the surface reaches
  them through tool_search / tool_call only, so a conversation's `tools[]` never changes (TS08).
"""

import json
import logging
import os
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING, Any

from hermes.core.profiles.ownership import ProfileOwner
from hermes.tools.mcp import calls, schema
from hermes.tools.mcp.client.connection import Connection, Discovered, Hooks, Transports
from hermes.tools.mcp.client.elicitation import Sampler, elicit
from hermes.tools.mcp.client.jsonrpc import METHOD_NOT_FOUND, RpcError
from hermes.tools.mcp.client.lifecycle import Park, State
from hermes.tools.mcp.config import Context, ServerConfig, Settings, parse

if TYPE_CHECKING:
    from hermes.core.home import Home
    from hermes.tools.registry.types import SurfaceContext, ToolContext, ToolOutcome, ToolSpec

logger = logging.getLogger(__name__)

CACHE_FILE = "mcp_schema_cache.json"
_KEYS = ("mcp_servers", "mcp", "mcp_discovery_timeout", "mcp_single_query_discovery_timeout", "timeouts",
         "tool_budget", "plugins")

Pick = Callable[[str], bool]


@dataclass(frozen=True, slots=True)
class Offer:
    """A surface's MCP part: the specs for `tools[]`, and the way to the ones that come later."""

    specs: tuple[ToolSpec, ...]
    late: Callable[[], tuple[ToolSpec, ...]]


def _tree(config: Any) -> dict[str, Any]:
    if isinstance(config, Mapping):
        return {k: config.get(k) for k in _KEYS if k in config}
    return {k: v for k in _KEYS if (v := config.get(k)) is not None}


def selection(ctx: SurfaceContext, settings: Settings) -> Pick:
    """Which servers a session gets: those its toolset selection names (bare or `mcp-<name>`; the
    platform's configured toolsets already carry every enabled server unless the saved list names some
    or says `no_mcp`), every server under `all`, minus the ones a disabled list names."""
    from hermes.tools import toolsets

    chosen = toolsets.selection(toolsets.Table.load(), ctx.config.data, ctx.platform, toolsets.Facts(),
                                enabled=ctx.enabled_toolsets, disabled=ctx.disabled_toolsets, oneshot=ctx.oneshot)
    known = set(settings.servers)

    def bare(names: frozenset[str] | tuple[str, ...]) -> set[str]:
        return {n[4:] if n.startswith("mcp-") and n not in known else n for n in names}

    every = chosen.every_server or chosen.enabled is None or bool(chosen.enabled & {"all", "*"})
    named, off = bare(chosen.enabled or frozenset()), bare(chosen.disabled)
    return lambda name: (every or name in named) and name not in off


@dataclass(frozen=True, slots=True)
class Reloaded:
    """What `/reload mcp` found: the servers live before it and after it, the enabled ones that start at once and did
    not connect (named, never passed over as success), and how many tools the live ones offer."""

    before: frozenset[str] = frozenset()
    after: frozenset[str] = frozenset()
    failed: tuple[str, ...] = ()
    tools: int = 0

    @property
    def reconnected(self) -> tuple[str, ...]:
        return tuple(sorted(self.after & self.before))

    @property
    def added(self) -> tuple[str, ...]:
        return tuple(sorted(self.after - self.before))

    @property
    def removed(self) -> tuple[str, ...]:
        return tuple(sorted(self.before - self.after))


class Hub:
    def __init__(self, home: Home, environ: Mapping[str, str], *, cwd: str | None = None,
                 transports: Transports | None = None,
                 plugins: Mapping[str, Mapping[str, object]] | None = None) -> None:
        self.home, self.environ = home, {**environ, "HERMES_HOME": str(home.path)}
        self._owner = ProfileOwner.bind(home.path)
        self._transports = transports
        self._plugins = plugins or {}
        self.cwd = cwd or environ.get("TERMINAL_CWD") or os.getcwd()
        self.settings = Settings()
        self._lock = threading.RLock()
        self._reload = threading.Lock()
        self._conns: dict[str, Connection] = {}
        self._breakers: dict[str, calls.Breaker] = {}
        self._samplers: dict[str, Sampler] = {}
        self._warned: set[str] = set()
        self._specs: dict[str, tuple[Discovered, tuple[ToolSpec, ...]]] = {}
        self._refreshed = False

    # --- configuration --------------------------------------------------------------------------

    def _servers(self, config: Any) -> dict[str, object]:
        """Explicit profile entries win, including disabled ones. Apply the same
        screening and environment expansion to plugin entries on every reload."""
        tree = _tree(config)
        if not self._plugins:
            return tree
        from hermes.tools.mcp.commands import with_plugins

        return {**tree, "mcp_servers": with_plugins(tree, self._plugins)}

    def refresh(self, config: Any, *, start: bool = True) -> Settings:
        ctx = Context(self.environ, self.cwd, self.environ.get("HOME") or str(Path.home()), str(self.home.path))
        settings = parse(self._servers(config), ctx, profile=str(self.home.profile))
        for text in settings.warnings:
            if text not in self._warned:
                self._warned.add(text)
                logger.warning("%s", text)
        with self._reload:
            self._reconcile(settings, start=start)
        return settings

    def _reconcile(self, settings: Settings, *, start: bool) -> None:
        stale: list[Connection] = []
        with self._lock:
            if settings != self.settings:
                self._specs.clear()  # Filters, parallel calls and result limits can change in place.
            wanted = {name: cfg for name, cfg in settings.servers.items() if cfg.enabled}
            for name, conn in list(self._conns.items()):
                cfg = wanted.get(name)
                if cfg is None or cfg.identity != conn.config.identity or self._revive(conn):
                    stale.append(self._conns.pop(name))
                    self._specs.pop(name, None)
                else:
                    conn.config = cfg                   # call settings apply without a reconnect
        # Session shutdown can run a hook that reads the hub. Keep the registry
        # lock free, but drain the old transport before starting its replacement.
        for old in stale:
            old.close()
        with self._lock:
            self.settings, self._refreshed = settings, True
            for name, cfg in wanted.items():
                if name not in self._conns:
                    self._conns[name] = self._connection(cfg)
                    if start and not cfg.lazy:
                        self._conns[name].start()

    def reload(self, config: Any) -> Reloaded:
        """`/reload mcp`: every server connects again from *config* (config.yaml as saved now), as `main`'s gateway
        shuts its servers down and connects them again (gateway/run_turn.py `_execute_mcp_reload`); waits up to the
        discovery timeout for the enabled servers that start at once. A server that needs a sign-in stays parked:
        connecting never starts one."""
        before = self._live()
        self.close()
        settings = self.refresh(config)
        deadline = time.monotonic() + settings.discovery_timeout
        starting = [name for name, cfg in settings.servers.items() if cfg.enabled and not cfg.lazy]
        for name in starting:
            if (conn := self.connection(name)) is not None:
                conn.settled(max(0.0, deadline - time.monotonic()))
        after = self._live()
        return Reloaded(before, after, tuple(name for name in starting if name not in after),
                        sum(len(self.tool_names(name)) for name in sorted(after)))

    def _live(self) -> frozenset[str]:
        with self._lock:
            return frozenset(name for name, conn in self._conns.items() if conn.state is State.LIVE)

    def _revive(self, conn: Connection) -> bool:
        """A parked server is rebuilt at every reload: one fresh attempt, whatever parked it (the user
        may have fixed the command or signed in). Its own probe never retries those by itself."""
        return conn.state is State.PARKED

    def _connection(self, cfg: ServerConfig) -> Connection:
        hooks = Hooks(server_request=self._server_request, changed=self._changed, connected=self._connected,
                      bearer=self._bearer, refresh=self._refresh_token)
        return Connection(cfg, environ=self.environ, cwd=self.cwd, stderr_log=self.home.path / "logs" /
                          "mcp-stderr.log", hooks=hooks, sampling=True, transports=self._transports, owner=self._owner)

    def _bearer(self, cfg: ServerConfig) -> str | None:
        if not cfg.oauth or self._owner.problem():
            return None
        from hermes.tools.mcp.client.oauth import Tokens

        return Tokens(self.home.path, cfg.name, cfg.url or "").bearer()

    def _refresh_token(self, cfg: ServerConfig) -> bool:
        from hermes.tools.mcp.client.oauth import Tokens

        return not self._owner.problem() and Tokens(self.home.path, cfg.name, cfg.url or "").refresh()

    def learn(self, values: Mapping[str, str]) -> None:
        """Credentials saved to `.env` while running: later connects may reference them."""
        if values:
            self.environ = {**self.environ, **values}

    def tool_names(self, name: str) -> list[str]:
        """The tool names a live server offers now."""
        return sorted(s.name for s in self._server_specs(name, cached=False))

    def connection(self, name: str) -> Connection | None:
        with self._lock:
            return self._conns.get(name)

    def live(self, name: str) -> tuple[ServerConfig, Discovered] | None:
        """What a live connection to `name` found, with the config it was opened with (main's
        get_live_mcp_server_tools); None unless that connection is live now."""
        with self._lock:
            conn = self._conns.get(name)
            if conn is None or conn.state is not State.LIVE or conn.discovered is None:
                return None
            return conn.config, conn.discovered

    def close(self) -> None:
        with self._reload:
            with self._lock:
                conns, self._conns = list(self._conns.values()), {}
                self._specs.clear()
            for conn in conns:
                conn.close()

    # --- what servers ask of us -----------------------------------------------------------------

    def _server_request(self, conn: Connection, method: str, params: Mapping[str, Any]) -> Any:
        self._owner.check()
        caller = conn.callers[-1] if conn.callers else None
        if method == "ping":
            return {}
        if method == "elicitation/create":
            return elicit(conn.name, params, caller, conn.config.elicitation)
        if method == "sampling/createMessage" and conn.config.sampling.enabled:
            with self._lock:
                sampler = self._samplers.setdefault(conn.name, Sampler(conn.name, conn.config.sampling))
            return sampler.create(params, caller)
        raise RpcError(METHOD_NOT_FOUND, f"Method not found: {method}")

    def _connected(self, conn: Connection) -> None:
        """A (re)connected server starts with a closed breaker."""
        with self._lock:
            if self._conns.get(conn.name) is not conn:
                return
            breaker = self._breakers.get(conn.name)
        if breaker is not None:
            breaker.reset()

    def _changed(self, conn: Connection) -> None:
        with self._lock:
            if self._conns.get(conn.name) is not conn:
                return
            self._specs.pop(conn.name, None)
        if conn.discovered is not None:
            self._write_cache(conn.config, conn.discovered)

    # --- specs ----------------------------------------------------------------------------------

    def offer(self, ctx: SurfaceContext, taken: frozenset[str] = frozenset()) -> Offer:
        """The specs for a surface being built now; *taken* are built-in names (they win)."""
        if not self._refreshed:
            self.refresh(ctx.config, start=False)  # only the selected servers below should launch
        settings = self.settings
        pick = selection(ctx, settings)
        names = sorted(n for n, cfg in settings.servers.items() if cfg.enabled and pick(n))
        wait = settings.single_query_timeout if ctx.oneshot else settings.discovery_timeout
        deadline = time.monotonic() + wait
        for name in names:
            if (conn := self.connection(name)) is not None and not conn.config.lazy:
                conn.start()
        for name in names:
            if (conn := self.connection(name)) is not None and not conn.config.lazy:
                conn.settled(max(0.0, deadline - time.monotonic()))
        specs = self._assemble(names, taken, cached=True)
        return Offer(specs, partial(self._late, pick, taken, frozenset(s.name for s in specs)))

    def _late(self, pick: Pick, taken: frozenset[str], offered: frozenset[str]) -> tuple[ToolSpec, ...]:
        names = sorted(n for n, cfg in self.settings.servers.items() if cfg.enabled and pick(n))
        return tuple(s for s in self._assemble(names, taken, cached=False, quiet=True) if s.name not in offered)

    def _assemble(self, names: list[str], taken: frozenset[str], *, cached: bool,
                  quiet: bool = False) -> tuple[ToolSpec, ...]:
        """Specs in server-name order; a name another server or a built-in already holds is skipped."""
        out: list[ToolSpec] = []
        seen = set(taken)
        for name in names:
            for spec in self._server_specs(name, cached=cached):
                if spec.name in seen:
                    log = logger.debug if quiet else logger.warning
                    log("MCP server '%s': tool name '%s' is already taken; skipping", name, spec.name)
                    continue
                seen.add(spec.name)
                out.append(spec)
        return tuple(out)

    def _server_specs(self, name: str, *, cached: bool) -> tuple[ToolSpec, ...]:
        with self._lock:
            conn = self._conns.get(name)
            if conn is None:
                return ()
            cfg = conn.config
            discovered = conn.discovered if conn.state is State.LIVE else None
            hit = self._specs.get(name)
            if hit is not None and hit[0] is discovered:
                return hit[1]
        live = discovered is not None
        if discovered is None and cached:
            discovered = self._read_cache(cfg)
        if discovered is None:
            return ()
        specs = self._build(cfg, discovered)
        if live:
            # Offered from the live server: the cache holds it before the surface does, whatever the connection's
            # own write (`_changed`, on its thread) is doing, so a caller that exits at once leaves it for a lazy
            # session (harness 11: the cache write raced `hub.close()`).
            self._write_cache(cfg, discovered)
        with self._lock:
            # A relist or reload can finish while schemas are being converted.
            if self._conns.get(name) is conn and conn.config is cfg and conn.discovered is discovered:
                self._specs[name] = (discovered, specs)
        return specs

    def _build(self, cfg: ServerConfig, discovered: Discovered) -> tuple[ToolSpec, ...]:
        from hermes.tools.registry.types import ToolSpec

        native = [schema.convert(cfg.name, t) for t in discovered.tools if cfg.tools.allows(str(t.get("name")))]
        utility = schema.utility_schemas(cfg.name, discovered.capabilities, resources=cfg.tools.resources,
                                          prompts=cfg.tools.prompts)
        counts: dict[str, int] = {}
        for item in native:
            counts[item.schema["name"]] = counts.get(item.schema["name"], 0) + 1
        clashing = {n for n, c in counts.items() if c > 1}
        for n in sorted(clashing):
            logger.error("MCP server '%s': name normalization collision for '%s'; skipping every colliding entry",
                         cfg.name, n)
        ops = {"list_resources": "resources/list", "read_resource": "resources/read", "list_prompts": "prompts/list",
               "get_prompt": "prompts/get"}
        kept = [(c, "tools/call") for c in native if c.schema["name"] not in clashing]
        kept += [(u, ops[u.tool]) for u in utility if u.schema["name"] not in counts]
        specs = []
        for item, op in kept:
            target = calls.Target(cfg.name, item.tool, op, item.keys, item.read_only)
            specs.append(ToolSpec(item.schema["name"], f"mcp-{cfg.name}", item.schema, handler=partial(self._handle,
                                  target), parallel_safe=cfg.parallel,
                                  max_result_chars=self.settings.result_chars, third_party=True, rules=item.rules,
                                  own_deadline=cfg.own_deadline))
        return tuple(specs)

    def _handle(self, target: calls.Target, args: Mapping[str, Any], ctx: ToolContext) -> str | ToolOutcome:
        with self._lock:
            cfg = self.settings.servers.get(target.server)
            conn = self._conns.get(target.server)
            breaker = self._breakers.setdefault(target.server, calls.Breaker())
        if cfg is None:
            return calls.error(f"MCP server '{target.server}' is not connected")
        return calls.call(target, calls.Route(cfg, conn, breaker, self.home.path), args, ctx)

    # --- the schema cache -----------------------------------------------------------------------

    def _cache_path(self) -> Path:
        return self.home.path / "cache" / CACHE_FILE

    def _read_cache(self, cfg: ServerConfig) -> Discovered | None:
        if self._owner.problem():
            return None
        try:
            data = json.loads(self._cache_path().read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        entry = data.get(cfg.name) if isinstance(data, dict) else None
        if not isinstance(entry, dict) or entry.get("fingerprint") != cfg.fingerprint:
            return None
        tools = tuple(t for t in entry.get("tools") or () if isinstance(t, dict) and t.get("name"))
        keys = [str(u.get("handler_key") or "") for u in entry.get("utility_tools") or () if isinstance(u, dict)]
        return Discovered(tools, {("resources" if "resource" in k else "prompts"): {} for k in keys if k})

    def _write_cache(self, cfg: ServerConfig, discovered: Discovered) -> None:
        if self._owner.problem():
            return
        from hermes.core.fs import update_json

        tools = [{"name": t.get("name"), "description": t.get("description") or "",
                  "inputSchema": t.get("inputSchema") or {},
                  **({"annotations": {"readOnlyHint": True}} if (t.get("annotations") or {}).get("readOnlyHint") is True
                     else {})} for t in discovered.tools]
        utility = [{"schema": dict(u.schema), "handler_key": u.tool} for u in schema.utility_schemas(
            cfg.name, discovered.capabilities, resources=cfg.tools.resources, prompts=cfg.tools.prompts)]
        entry = {"fingerprint": cfg.fingerprint, "tools": tools, "utility_tools": utility,
                 "written_at": int(time.time() * 1000)}

        def change(data: Any) -> Any:
            data = data if isinstance(data, dict) else {}
            data[cfg.name] = entry
            return data

        try:
            self._cache_path().parent.mkdir(parents=True, exist_ok=True)
            update_json(self._cache_path(), change, default=dict)
        except Exception:
            logger.debug("MCP schema cache write failed for %s", cfg.name, exc_info=True)

    # --- status ---------------------------------------------------------------------------------

    @property
    def plugin_servers(self) -> frozenset[str]:
        """The servers enabled plugins declared (the rest come from config.yaml)."""
        return frozenset(self._plugins)

    def status(self) -> list[dict[str, Any]]:
        """One row per configured server, in config order."""
        rows = []
        for name, cfg in self.settings.servers.items():
            conn = self.connection(name)
            state = conn.state if conn is not None else None
            live = state is State.LIVE
            row: dict[str, Any] = {
                "name": name, "transport": "stdio" if cfg.command and not cfg.url else
                ("sse" if cfg.transport.value == "sse" else "http"),
                "connected": live, "disabled": not cfg.enabled,
                "status": "disabled" if not cfg.enabled else "connected" if live else
                "connecting" if state in (State.CONNECTING, State.IDLE) and not cfg.lazy else
                "lazy" if cfg.lazy and state in (State.IDLE, State.RECYCLED) else "failed" if conn and conn.error
                else "configured",
                "tools": len(self._server_specs(name, cached=cfg.lazy)) if conn is not None else 0,
                "needs_auth": bool(conn is not None and state is State.PARKED and conn.life.park is Park.AUTH),
                "state": state.value if state is not None else "disabled"}
            if conn is not None and conn.error and not live:
                row["error"] = conn.error
            rows.append(row)
        return rows
