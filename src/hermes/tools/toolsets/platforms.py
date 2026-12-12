"""Which toolsets a platform gets from config.yaml, as `main` decides it.

The inputs are the merged config tree and a few facts from outside it (`Facts`). The saved
`platform_toolsets.<platform>` is tri-state and the three are never conflated (TS09):

- absent (or not a list): the platform's composite (`hermes-cli`, ...) is reverse-mapped to the
  configurable toolsets it covers, minus the default-off ones;
- a list naming configurable or plugin toolsets: exactly those, plus whatever a composite also named
  in it covers;
- an empty list: nothing, and no MCP server either.

Then plugin toolsets, the context engine's toolset, MCP servers (every enabled one unless the list
names some, or says `no_mcp`), the legacy `toolsets: [kanban]` opt-in, and last `agent.disabled_toolsets`,
which also drops any toolset whose every tool it strips.
"""

import ast
import json
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from hermes.tools.toolsets.table import Table

LEGACY_COMPOSITES: Mapping[str, tuple[str, ...]] = {"hermes": ("hermes-cli", "hermes-api-server")}


@dataclass(frozen=True, slots=True)
class Facts:
    """What platform resolution reads besides config: xAI credentials turn on `x_search` for a platform
    that never saved a list; `portable_mcp` are MCP servers enabled plugins bring."""

    xai_credentials: bool = False
    portable_mcp: frozenset[str] = frozenset()

    @classmethod
    def read(cls, home: Path, environ: Mapping[str, str]) -> Facts:
        """Offline: `XAI_API_KEY`, else an xAI login in the profile's `auth.json`."""
        if (environ.get("XAI_API_KEY") or "").strip():
            return cls(xai_credentials=True)
        try:
            store = json.loads((home / "auth.json").read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            return cls()
        if not isinstance(store, dict):
            return cls()
        state = (store.get("providers") or {}).get("xai-oauth")
        pool = (store.get("credential_pool") or {}).get("xai-oauth")
        states = [state, *(pool if isinstance(pool, list) else ())]
        return cls(xai_credentials=any(_tokens(s) for s in states))


NO_FACTS = Facts()


def _tokens(state: Any) -> bool:
    tokens = state.get("tokens", state) if isinstance(state, dict) else None
    return isinstance(tokens, dict) and all(str(tokens.get(k) or "").strip() for k in ("access_token", "refresh_token"))


def saved_list(value: Any) -> list[str] | None:
    """A saved `platform_toolsets.<platform>`: a list, or the list-literal string older `hermes config set`
    builds stored; anything else is None (the platform default applies)."""
    if isinstance(value, list):
        return [str(item) for item in value]
    if isinstance(value, str) and value.strip().startswith("["):
        try:
            parsed = ast.literal_eval(value.strip())
        except (ValueError, SyntaxError):
            return None
        if isinstance(parsed, list):
            return [str(item) for item in parsed]
    return None


def string_list(value: Any) -> list[str]:
    """`agent.disabled_toolsets` and its kin: a list, a list-literal string, or one bare name."""
    if isinstance(value, str):
        parsed = saved_list(value)
        return parsed if parsed is not None else [value]
    return [str(item) for item in value] if isinstance(value, list | tuple | set | frozenset) else []


def section(config: Mapping[str, Any], key: str) -> Mapping[str, Any]:
    value = config.get(key)
    return value if isinstance(value, Mapping) else {}


def disabled_names(config: Mapping[str, Any]) -> list[str]:
    return [n.strip() for n in string_list(section(config, "agent").get("disabled_toolsets")) if n.strip()]


def mcp_servers(config: Mapping[str, Any], facts: Facts) -> tuple[frozenset[str], frozenset[str]]:
    """(enabled servers, every configured server name). A server is on unless `enabled` is falsey or the
    legacy `disabled` is truthy; a plugin's server counts unless config.yaml has one by that name."""
    from hermes.tools.mcp.config import server_enabled

    servers = section(config, "mcp_servers")
    enabled = {str(n) for n, c in servers.items() if isinstance(c, Mapping) and server_enabled(c)}
    enabled |= facts.portable_mcp - {str(n) for n in servers}
    return frozenset(enabled), frozenset(enabled | {str(n) for n in servers})


@dataclass(frozen=True, slots=True)
class _Resolver:
    table: Table
    config: Mapping[str, Any]
    platform: str
    facts: Facts

    def default_off(self, explicit: bool) -> set[str]:
        """Off unless asked for. A platform named after one keeps it, except a platform-scoped one
        (`discord` on Discord), for which a saved list is the opt-in."""
        off = set(self.table.default_off)
        if self.platform in off and self.platform not in self.table.restrictions:
            off.discard(self.platform)
        if explicit:
            off -= {ts for ts in off if self.platform in self.table.restrictions.get(ts, ())}
        return off

    def covered(self, tools: frozenset[str]) -> set[str]:
        """Configurable toolsets whose authored tools all lie in *tools* (static view: a registered
        extra never decides coverage)."""
        out = set()
        for key, _, _ in self.table.configurable:
            own = self.table.resolve(key, static=True)
            if self.table.allowed(key, self.platform) and own and own <= tools:
                out.add(key)
        return out

    def explicit(self, names: list[str], known: frozenset[str], explicit: bool) -> set[str]:
        enabled = {ts for ts in names if ts in known and self.table.allowed(ts, self.platform)}
        presets = [n for n in names if n not in known and (n in self.table.toolsets or n in self.table.retired)]
        carried = frozenset(t for n in presets for t in self.table.preset(n))
        if carried:
            enabled |= self.covered(carried) - self.default_off(explicit)
        return enabled

    def composite(self, names: list[str], explicit: bool) -> set[str]:
        enabled = self.covered(frozenset(t for n in names for t in self.table.preset(n)))
        off = self.default_off(explicit)
        if self.table.allowed("x_search", self.platform) and self.facts.xai_credentials:
            enabled.add("x_search")
            off.discard("x_search")
        return enabled - off

    def plugins(self, names: list[str]) -> set[str]:
        """Plugin toolsets: on unless default-off, scoped to other platforms, or already offered on this
        platform's checklist (`known_plugin_toolsets`) and left out of the saved list."""
        offered = section(self.config, "known_plugin_toolsets").get(self.platform)
        seen = set(string_list(offered)) if isinstance(offered, list) else set()
        out = set()
        for plugin in self.table.plugins:
            if plugin.key not in self.table.plugin_keys:
                continue
            scoped = plugin.default_platforms
            if plugin.key in names or (plugin.key not in self.table.default_off and plugin.key not in seen
                                       and (scoped is None or self.platform in scoped)):
                out.add(plugin.key)
        return out

    def listed(self, passthrough: set[str]) -> set[str]:
        """The saved list's names outside the table, a configured server's `mcp-<name>` read as its name."""
        _, known = mcp_servers(self.config, self.facts)
        return {n[4:] if n.startswith("mcp-") and n not in known and n[4:] in known else n for n in passthrough}

    def every_server(self, names: list[str], passthrough: set[str]) -> bool:
        """Whether the platform takes every enabled MCP server: the list names none and not `no_mcp`."""
        _, known = mcp_servers(self.config, self.facts)
        return "no_mcp" not in names and not self.listed(passthrough) & known

    def mcp(self, names: list[str], passthrough: set[str], include_default: bool) -> set[str]:
        """The passthrough names plus this platform's MCP servers: the listed ones (bare or `mcp-<name>`),
        else every enabled one; `no_mcp` means none."""
        enabled, known = mcp_servers(self.config, self.facts)
        listed = self.listed(passthrough)
        result = listed - known
        if "no_mcp" in names:
            return result - {"no_mcp"}
        if include_default and self.every_server(names, passthrough):
            return result | enabled
        return result | (listed & enabled)


def _expand(names: Iterable[str]) -> list[str]:
    return [part for name in names for part in LEGACY_COMPOSITES.get(name, (name,))]


def _context_engine(config: Mapping[str, Any]) -> bool:
    context = config.get("context") or {}
    name = str(context.get("engine") or "compressor").strip().lower() if isinstance(context, Mapping) else "compressor"
    return bool(name) and name != "compressor"


def _kanban_opt_in(config: Mapping[str, Any]) -> bool:
    legacy = config.get("toolsets") or []
    return isinstance(legacy, str | list | tuple) and "kanban" in legacy


def profile_uses_kanban(config: Mapping[str, Any]) -> bool:
    """A saved opt-in on any platform makes the board skills relevant to the
    profile. It does not enable board tools on another platform."""
    if _kanban_opt_in(config):
        return True
    saved = [str(key) for key, names in section(config, "platform_toolsets").items() if isinstance(names, list)]
    if not saved:
        return False
    table = Table.load()
    return any("kanban" in platform_toolsets(table, config, key, include_default_mcp=False) for key in saved)


def _saved_names(table: Table, config: Mapping[str, Any], platform: str) -> tuple[list[str], bool, set[str]]:
    """(the names the platform's row stands for, whether a list was saved, the names outside the table)."""
    saved = saved_list(section(config, "platform_toolsets").get(platform))
    names = _expand(saved if saved is not None else [table.default_toolset(platform)])
    known = table.configurable_keys | table.plugin_keys
    presets = {p.default_toolset for p in table.platforms.values()} | set(table.retired)
    return names, saved is not None, {n for n in names if n not in known and n not in presets}


def takes_every_server(table: Table, config: Mapping[str, Any], platform: str, facts: Facts = NO_FACTS) -> bool:
    """True when *platform* gets every enabled MCP server, including one configured later: its saved
    row is not an empty list, does not say `no_mcp`, and names no server."""
    names, explicit, passthrough = _saved_names(table, config, platform)
    return not (explicit and not names) and _Resolver(table, config, platform, facts).every_server(names, passthrough)


def platform_toolsets(table: Table, config: Mapping[str, Any], platform: str, facts: Facts = NO_FACTS, *,
                      include_default_mcp: bool = True) -> frozenset[str]:
    """The toolset names *platform* is configured with. *include_default_mcp* False is the
    config-editing view: enabled MCP servers join only when the saved list names them."""
    names, explicit, passthrough = _saved_names(table, config, platform)
    resolver = _Resolver(table, config, platform, facts)
    known = table.configurable_keys | table.plugin_keys
    if any(n in known for n in names):
        enabled = resolver.explicit(names, known, explicit)
    else:
        enabled = resolver.composite(names, explicit)
    if table.plugin_keys:
        enabled |= resolver.plugins(names)
    nothing = explicit and not names
    if _context_engine(config) and not nothing:
        enabled.add("context_engine")
    if not nothing:
        enabled |= resolver.mcp(names, passthrough, include_default_mcp)
    if not explicit and _kanban_opt_in(config):
        enabled.add("kanban")
    if disabled := disabled_names(config):
        enabled = set(prune(table, frozenset(enabled), disabled))
    return frozenset(enabled)


def prune(table: Table, enabled: frozenset[str], disabled: list[str]) -> frozenset[str]:
    """*enabled* minus the disabled names, and minus every toolset whose tools the disabled names strip
    entirely (a toolset that grants nothing, or names an offline MCP server, stays)."""
    remaining = enabled - set(disabled)
    grants = {name: table.resolve(name) if table.known(name) else frozenset() for name in remaining}
    surviving = set().union(*grants.values())
    for name in disabled:
        surviving -= table.grants(name, disable=True) or frozenset()
    return frozenset(name for name, tools in grants.items() if not tools or tools & surviving)
