"""The toolset table (`table.json`) and the set algebra over it.

A toolset grants tools directly (`tools`), through other toolsets (`includes`), or as a platform bundle
(`core`: the shared core list, minus `without`). Three views answer what a name grants:

- static: the authored rows only. Platform inference reads this view, so a tool some module registers
  into a toolset never decides whether the toolset counts as covered by a composite (TS09).
- live (the default): the static rows plus the tools the session's spec rows register into a toolset
  (`registered`: `browser_cdp` in `browser-cdp`; a command that only edits config registers none, as
  `main`'s `hermes tools` imports no tool module), plugin toolsets (`a2a`), the live MCP servers
  (`mcp-<server>` and the bare server name), and the implicit `hermes-<platform>` bundle of a gateway
  platform.

`select` is the one place a session's enabled and disabled lists become tool names: the union of what
the enabled names grant, minus what the disabled names grant, subtracted last.
"""

import json
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from types import MappingProxyType
from typing import Any

_DATA = Path(__file__).with_name("table.json")
ALL = frozenset({"all", "*"})
# The shared core list every chat platform bundle grants. These never defer behind tool_search unless
# `tools.tool_search.defer` names them.
CORE_TOOLS: tuple[str, ...] = (
    "web_search", "web_extract", "terminal", "process_manage", "read_file", "write_file", "patch",
    "search_files", "vision_analyze", "image_generate", "skills_list", "skill_view", "skill_manage",
    "browser_exec", "browser_cdp", "browser_dialog", "browser_vault", "text_to_speech", "todo_list", "memory",
    "session_search", "clarify", "execute_code", "delegate_task", "cronjob_manage", "kanban_show",
    "kanban_list", "kanban_complete", "kanban_block", "kanban_request_review", "kanban_request_changes",
    "kanban_heartbeat", "kanban_comment", "kanban_create", "kanban_link", "kanban_unblock", "kanban_attach",
    "kanban_attach_url", "kanban_attachments", "computer_use", "manage_connections")


@dataclass(frozen=True, slots=True)
class Toolset:
    description: str
    tools: tuple[str, ...] = ()
    includes: tuple[str, ...] = ()
    posture: bool = False                    # a per-session stance (coding), never a platform capability
    platforms: frozenset[str] | None = None  # the session platforms it exists for; None: every one


@dataclass(frozen=True, slots=True)
class PluginToolset:
    """A toolset a plugin registers: listed after the built-in rows of `hermes tools`."""

    key: str
    label: str
    tools: tuple[str, ...] = ()
    default_platforms: frozenset[str] | None = None  # None: on by default wherever it is not default-off
    description: str = ""   # its plugin's description (`main` lists it in `GET /v1/toolsets`)


@dataclass(frozen=True, slots=True)
class Platform:
    label: str
    default_toolset: str


def _toolset(core: tuple[str, ...], row: Mapping[str, Any]) -> Toolset:
    tools = list(row.get("tools", ()))
    if row.get("core"):
        without = set(row.get("without", ()))
        tools = [t for t in core if t not in without] + tools
    platforms = row.get("platforms")
    return Toolset(row["description"], tuple(tools), tuple(row.get("includes", ())), bool(row.get("posture")),
                   frozenset(platforms) if platforms is not None else None)


def _group(pairs: Iterable[tuple[str, str]]) -> dict[str, tuple[str, ...]]:
    out: dict[str, list[str]] = {}
    for toolset, tool in pairs:
        out.setdefault(toolset, []).append(tool)
    return {k: tuple(v) for k, v in out.items()}


@dataclass(frozen=True, slots=True)
class Table:
    """The toolsets of one build and the plugin and MCP toolsets live beside them.

    `mcp` maps each live MCP server to its tool names; empty where no server is connected (a command
    that only edits config), which is also how `main` reads them there."""

    core: tuple[str, ...]
    toolsets: Mapping[str, Toolset]
    retired: Mapping[str, Toolset]
    legacy: Mapping[str, tuple[str, ...]]
    configurable: tuple[tuple[str, str, str], ...]
    config_only: frozenset[str]
    default_off: frozenset[str]
    restrictions: Mapping[str, frozenset[str]]
    platforms: Mapping[str, Platform]
    gateway_platforms: frozenset[str]
    registered: Mapping[str, tuple[str, ...]] = field(default_factory=lambda: MappingProxyType({}))
    plugins: tuple[PluginToolset, ...] = ()
    mcp: Mapping[str, tuple[str, ...]] = field(default_factory=lambda: MappingProxyType({}))

    @classmethod
    def load(cls, *, registered: Iterable[tuple[str, str]] = (), plugins: Iterable[PluginToolset] | None = None,
             mcp: Mapping[str, tuple[str, ...]] | None = None) -> Table:
        """The shipped table. *registered* are `(toolset, tool)` pairs the session's spec rows declare;
        *plugins* replaces the bundled plugin toolsets when given."""
        data = json.loads(_DATA.read_text(encoding="utf-8"))
        core = CORE_TOOLS
        bundled = tuple(PluginToolset(p["key"], p["label"], tuple(p["tools"]), description=p.get("description", ""))
                        for p in data["plugin_toolsets"])
        return cls(
            core=core,
            toolsets=MappingProxyType({k: _toolset(core, v) for k, v in data["toolsets"].items()}),
            retired=MappingProxyType({k: _toolset(core, v) for k, v in data["retired"].items()}),
            legacy=MappingProxyType({k: tuple(v) for k, v in data["legacy"].items()}),
            configurable=tuple((k, label, summary) for k, label, summary in data["configurable"]),
            config_only=frozenset(data["config_only"]),
            default_off=frozenset(data["default_off"]),
            restrictions=MappingProxyType({k: frozenset(v) for k, v in data["restrictions"].items()}),
            platforms=MappingProxyType({k: Platform(*v) for k, v in data["platforms"].items()}),
            gateway_platforms=frozenset(data["gateway_platforms"]),
            registered=MappingProxyType(_group(registered)),
            plugins=tuple(plugins) if plugins is not None else bundled,
            mcp=MappingProxyType(dict(mcp or {})))

    # --- names -------------------------------------------------------------------------------------

    @property
    def configurable_keys(self) -> frozenset[str]:
        return frozenset(k for k, _, _ in self.configurable)

    @property
    def plugin_keys(self) -> frozenset[str]:
        """Toolsets only plugins declare. A plugin adding a tool to a declared toolset (a row, or a
        checklist key such as `stt`) leaves it a built-in one: the tool follows the toolset (TS09)."""
        declared = self.toolsets.keys() | self.configurable_keys
        return frozenset(p.key for p in self.plugins if p.key not in declared)

    def knows(self, platform: str) -> bool:
        """A platform with default toolsets of its own: a built-in row, or a gateway platform whose
        `hermes-<platform>` bundle is the core tools plus what its plugin registers."""
        return platform in self.platforms or platform in self.gateway_platforms

    def default_toolset(self, platform: str) -> str:
        known = self.platforms.get(platform)
        return known.default_toolset if known is not None else f"hermes-{platform}"

    def allowed(self, toolset: str, platform: str) -> bool:
        """False for a toolset scoped to other platforms (`discord` outside Discord)."""
        scope = self.restrictions.get(toolset)
        return scope is None or platform in scope

    def session_gated(self) -> Mapping[str, frozenset[str]]:
        return {k: ts.platforms for k, ts in self.toolsets.items() if ts.platforms is not None}

    def _dynamic(self) -> dict[str, tuple[str, ...]]:
        """Toolsets that exist beside the static rows: registered-only, plugin, and `mcp-<server>`."""
        out = {k: v for k, v in self.registered.items() if k not in self.toolsets}
        out.update((p.key, p.tools) for p in self.plugins if p.key not in self.toolsets)
        out.update((f"mcp-{server}", tools) for server, tools in self.mcp.items()
                   if f"mcp-{server}" not in self.toolsets)
        return out

    def names(self) -> list[str]:
        """Every toolset a session can name, each once (an MCP server under its bare name)."""
        dynamic = [k for k in self._dynamic()
                   if not (k.startswith("mcp-") and k[4:] in self.mcp and k[4:] not in self.toolsets)]
        return sorted({*self.toolsets, *dynamic, *(s for s in self.mcp if s not in self.toolsets)})

    def description(self, name: str) -> str:
        """Display the declared description even when an MCP server extends a built-in group."""
        if row := self.toolsets.get(name):
            return row.description
        if name in self.mcp:
            return f"MCP server '{name}' tools"
        return f"Plugin toolset: {name}"

    def known(self, name: str) -> bool:
        return (name in ALL or name in self.toolsets or name in self.retired or name in self._dynamic()
                or name in self.mcp)

    # --- what a name grants ------------------------------------------------------------------------

    def _row(self, name: str, *, static: bool) -> Toolset | None:
        """The definition *name* resolves to in a view; the live view merges registered and MCP tools."""
        row = self.toolsets.get(name) or self.retired.get(name)
        if static:
            return row
        extra = (*self.registered.get(name, ()), *self.mcp.get(name, ()))
        if row is not None:
            return Toolset(row.description, tuple(dict.fromkeys((*row.tools, *extra))), row.includes, row.posture,
                           row.platforms) if extra else row
        if (tools := self._dynamic().get(name)) is not None:
            return Toolset("", tools)
        if name in self.mcp:
            return Toolset("", self.mcp[name])
        return None

    def _platform_bundle(self, name: str) -> frozenset[str]:
        """`hermes-<platform>` of a gateway platform with no static row: the core tools plus what that
        platform's plugin registers under the platform's name."""
        platform = name.removeprefix("hermes-")
        if not name.startswith("hermes-"):
            return frozenset()
        if platform not in self.gateway_platforms:
            platform = platform.replace("-", "_")
            if platform not in self.gateway_platforms:
                return frozenset()
        own = next((p.tools for p in self.plugins if p.key == platform), ())
        return frozenset((*self.core, *own, *self.registered.get(platform, ())))

    def resolve(self, name: str, *, static: bool = False) -> frozenset[str]:
        """Every tool *name* grants, includes followed (a cycle or a diamond counts each tool once)."""
        return frozenset(self._resolve(name, set(), static))

    def _resolve(self, name: str, visited: set[str], static: bool) -> set[str]:
        if name in ALL:
            gated = self.session_gated()
            return {t for n in self.names() if n not in gated for t in self._resolve(n, set(visited), static)}
        if name in visited:
            return set()
        visited.add(name)
        row = self._row(name, static=static)
        if row is None:
            return set() if static else set(self._platform_bundle(name))
        tools = set(row.tools)
        for included in row.includes:
            tools |= self._resolve(included, visited, static)
        return tools

    def preset(self, name: str) -> frozenset[str]:
        """What a saved composite name carries: a retired bundle its own core list, else `resolve`."""
        retired = self.retired.get(name)
        return frozenset(retired.tools) if retired is not None else self.resolve(name)

    def bundle_delta(self, name: str) -> frozenset[str]:
        """What disabling a bundle or posture removes: its own tools (one level of includes) that are
        not core, so `disabled: [hermes-discord]` keeps the core tools every other toolset shares."""
        row = self._row(name, static=False)
        if row is None:
            return self.resolve(name) - frozenset(self.core)
        tools = set(row.tools)
        for included in row.includes:
            if (inner := self._row(included, static=False)) is not None:
                tools |= set(inner.tools)
        return frozenset(tools) - frozenset(self.core)

    def grants(self, name: str, *, disable: bool = False) -> frozenset[str] | None:
        """The tools one entry of an enabled (or disabled) list stands for; None for an unknown name."""
        if self.known(name):
            row = self._row(name, static=False)
            if disable and (name.startswith("hermes-") or (row is not None and row.posture)):
                return self.bundle_delta(name)
            return self.resolve(name)
        legacy = self.legacy.get(name)
        return frozenset(legacy) if legacy is not None else None

    def select(self, enabled: Iterable[str] | None, disabled: Iterable[str] = ()) -> frozenset[str]:
        """The tool names a selection comes to: every name *enabled* grants (None: every toolset a
        session can have without asking), minus everything *disabled* grants, subtracted last."""
        tools: set[str] = set()
        if enabled is None:
            gated = self.session_gated()
            for name in self.names():
                if name not in gated:
                    tools |= self.resolve(name)
        else:
            for name in enabled:
                tools |= self.grants(name) or frozenset()
        for name in disabled:
            tools -= self.grants(name, disable=True) or frozenset()
        return frozenset(tools)
