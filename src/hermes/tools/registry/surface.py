"""A conversation's tool surface: the `tools[]` array, built once and pinned.

`build()` selects the tools the session's toolsets grant, keeps the available ones, renders each
schema for this session (descriptions that name sibling tools, config-driven limits, the one-shot
variants), sanitizes them for strict backends, then moves the deferrable ones behind the
tool_search / tool_describe / tool_call bridge. While Tool Search is on the bridge is on every
surface that has any tool.

The surface never changes after it is built: `wire` is the cached prompt prefix. Only a new
session or a compression builds another; `to_json`/`pinned` carry it across a resume byte for
byte, in the `{"version", "tools"}` shape stored in `sessions.tool_names`.

MCP servers (`SurfaceContext.mcp`) add their tools at build time like any other row (deferred
behind the bridge under the same rules). Tools that appear later (a server that connected late,
a `list_changed`, a server installed mid-conversation) are `late`: the bridge searches,
describes and calls them, and `tools[]` stays as it was built (TS08).
"""

import json
import logging
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, replace
from types import MappingProxyType
from typing import TYPE_CHECKING, Any

from hermes.tools import registry
from hermes.tools.registry import strict_schema, tool_search
from hermes.tools.registry.types import SurfaceContext, ToolSpec, resolve_ref
from hermes.tools.specs import RenderContext

if TYPE_CHECKING:
    from hermes.tools.toolsets import Selection

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class ToolSurface:
    """The pinned `tools[]` of one conversation and everything a call against it may reach.

    - `tools`: the wire definitions in send order.
    - `reachable`: every rendered definition before deferral (what the bridge searches and describes).
    - `specs`: what a call can dispatch to: the listed tools, the deferred ones and the bridge.
    - `deferred`: the names moved behind the bridge, in name order.
    - `toolsets`: the toolset of every built-in tool this build knows, available or not.
    - `registered`: every registered tool name, including tools outside this session.
    """

    tools: tuple[Mapping[str, Any], ...]
    reachable: tuple[Mapping[str, Any], ...] = ()
    specs: Mapping[str, ToolSpec] = field(default_factory=lambda: MappingProxyType({}))
    deferred: frozenset[str] = frozenset()
    toolsets: Mapping[str, str] = field(default_factory=lambda: MappingProxyType({}))
    selection: Selection | None = None
    registered: frozenset[str] = frozenset()
    search: tool_search.SearchConfig = field(default_factory=tool_search.SearchConfig)
    late: Callable[[], tuple[ToolSpec, ...]] | None = field(default=None, compare=False)
    delegation_backend: str = "default"    # the delegation backend delegate_task was built from (pinned with it)
    # Listed tools the provider runs itself on this route (`hosted`): the wire sends its own built-in in their place.
    hosted: frozenset[str] = frozenset()
    names: frozenset[str] = field(init=False)
    wire: str = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        object.__setattr__(self, "names", frozenset(tool_search.fn_name(t) for t in self.tools))
        object.__setattr__(self, "wire", json.dumps(list(self.tools), ensure_ascii=False))

    def lookup(self, name: str) -> ToolSpec | None:
        """The spec a call to *name* dispatches to: listed, deferred, a bridge tool, or a late one."""
        if (spec := self.specs.get(name)) is not None:
            return spec
        return next((s for s in self._late() if s.name == name), None)

    def served(self, name: str) -> Mapping[str, Any] | None:
        """The function schema the model was (or would be, through tool_describe) shown for *name*."""
        for definition in (*self.tools, *self.reachable, *self.extra()):
            if tool_search.fn_name(definition) == name:
                return definition["function"]
        return None

    @property
    def live_toolsets(self) -> frozenset[str]:
        """Skill conditions accept both tool names and names of their active toolsets."""
        return self.names | {self.toolsets[name] for name in self.names if name in self.toolsets}

    def toolset_of(self, name: str) -> str | None:
        if (toolset := self.toolsets.get(name)) is not None:
            return toolset
        return next((s.toolset for s in self._late() if s.name == name), None)

    def selected_toolsets(self) -> Selection | None:
        """Include discovered MCP servers in reports without changing the prompt pinned at first send."""
        if self.selection is None or self.late is None:
            return self.selection
        groups = {**self.toolsets, **{s.name: s.toolset for s in self._late()}}
        servers: dict[str, list[str]] = {}
        for name, group in groups.items():
            if group.startswith("mcp-"):
                servers.setdefault(group[4:], []).append(name)
        mcp = MappingProxyType({key: tuple(names) for key, names in servers.items()})
        return replace(self.selection, table=replace(self.selection.table, mcp=mcp))

    def _late(self) -> tuple[ToolSpec, ...]:
        if self.late is None:
            return ()
        try:
            return self.late()
        except Exception:
            logger.warning("late tool source failed; reaching only the tools built in", exc_info=True)
            return ()

    def extra(self) -> tuple[Mapping[str, Any], ...]:
        """The definitions of tools that became reachable after the build (never part of `tools[]`)."""
        known = {tool_search.fn_name(d) for d in self.reachable}
        return tuple(strict_schema.tool({"type": "function", "function": {**s.schema, "name": s.name}})
                     for s in self._late() if s.name not in known)

    def to_json(self, version: str) -> str:
        """The `sessions.tool_names` pin; *version* is the code identity that built it."""
        pin: dict[str, Any] = {"version": version, "tools": list(self.tools)}
        if self.delegation_backend != "default":  # main's key: the session routes on it
            pin["delegation_backend"] = self.delegation_backend
        if self.hosted:
            pin["hosted"] = sorted(self.hosted)
        return json.dumps(pin)

    def pinned(self, text: str) -> ToolSurface:
        """This build's surface sending the tools[] pinned in *text* (a `to_json` document) byte for
        byte. Dispatch and the deferred catalog stay this build's; a pin that holds only names (an
        older shape) takes this build's definitions of them."""
        saved = json.loads(text)
        pinned = saved.get("tools") if isinstance(saved, dict) else saved
        by_name = {tool_search.fn_name(d): d for d in (*self.tools, *self.reachable)}
        tools = tuple(item if isinstance(item, dict) else by_name[item]
                      for item in pinned or () if isinstance(item, dict) or item in by_name)
        backend = saved.get("delegation_backend") if isinstance(saved, dict) else None
        hosted = saved.get("hosted") if isinstance(saved, dict) else None
        names = frozenset(tool_search.fn_name(t) for t in tools)
        return replace(self, tools=tools, delegation_backend=backend if isinstance(backend, str) and backend
                       else "default",
                       hosted=frozenset(h for h in hosted if h in names) if isinstance(hosted, list) else frozenset())


def hosted(ctx: SurfaceContext, listed: frozenset[str]) -> frozenset[str]:
    """The listed client tools the provider runs itself, decided once with the surface: `web_search` on the Codex
    Responses route when web search is set to `openai-native` (`main`'s 1:1 swap for OpenAI's server-side search,
    agent/transports/codex.py `_alias_wire_tools`). Any other setting keeps the client tool."""
    pin = str(ctx.config.get(("web", "search_backend")) or "").strip().lower()
    backend = pin or str(ctx.config.get(("web", "backend")) or "").strip().lower()
    if ctx.provider == "openai-codex" and backend == "openai-native" and "web_search" in listed:
        return frozenset({"web_search"})
    return frozenset()


def available(specs: list[ToolSpec], ctx: SurfaceContext) -> list[ToolSpec]:
    """Availability verdicts, one per distinct check; a check that raises counts as unavailable."""
    verdicts: dict[Any, bool] = {}
    out = []
    if ctx.assume_available:
        return list(specs)
    for spec in specs:
        if spec.available is not None and spec.available not in verdicts:
            try:
                verdicts[spec.available] = bool(resolve_ref(spec.available)(ctx))
            except Exception:
                logger.warning("availability check %s raised; its tools are unavailable", spec.available, exc_info=True)
                verdicts[spec.available] = False
        if spec.available is None or verdicts[spec.available]:
            out.append(spec)
    return out


def _definition(spec: ToolSpec, rctx: RenderContext) -> dict[str, Any] | None:
    """*spec* rendered for this session; a render that raises serves the static schema."""
    fn: dict[str, Any] = {**spec.schema, "name": spec.name}
    if spec.render is not None:
        try:
            rendered = resolve_ref(spec.render)(fn, rctx)
        except Exception:
            logger.warning("render for tool %s raised; serving its static schema", spec.name, exc_info=True)
            rendered = fn
        if rendered is None:
            return None
        fn = rendered
    return {"type": "function", "function": fn}


def _bridge_specs(definitions: list[dict[str, Any]]) -> dict[str, ToolSpec]:
    return {tool_search.fn_name(d): ToolSpec(tool_search.fn_name(d), "tool_search", d["function"]) for d in definitions}


def build(ctx: SurfaceContext, *, context_length: int | None = None) -> ToolSurface:
    """The surface for a session. *context_length* bounds the catalog listing (5% of the window by
    default); unknown, a 10K-token listing budget applies."""
    table = registry.load()
    selected = registry.selection(ctx, table)
    names = selected.tools()
    plugin = {spec.name: spec for spec in ctx.plugin_specs if spec.name not in table}
    table = MappingProxyType({**table, **plugin}) if plugin else table
    specs = available([table[name] for name in sorted(names) if name in table], ctx)
    offer = ctx.mcp.offer(ctx, frozenset(table)) if ctx.mcp is not None else None
    extra = list(offer.specs) if offer is not None else []
    specs += extra
    rctx = RenderContext(ctx, frozenset(spec.name for spec in specs))
    rendered = [(spec, d) for spec in specs if (d := _definition(spec, rctx)) is not None]
    reachable = tuple(strict_schema.tool(d) for _, d in rendered)
    by_name = {spec.name: spec for spec, _ in rendered}
    search = tool_search.SearchConfig.parse((ctx.config.get("tools") or {}).get("tool_search"))
    plain = ToolSurface(tools=reachable, reachable=reachable, specs=MappingProxyType(by_name), search=search,
                        selection=selected,
                        toolsets=MappingProxyType({**{n: s.toolset for n, s in table.items()},
                                                   **{s.name: s.toolset for s in extra}}),
                        registered=frozenset(table) | {s.name for s in extra},
                        late=offer.late if offer is not None else None, delegation_backend=ctx.delegation.backend)
    plain = replace(plain, hosted=hosted(ctx, plain.names))
    if (not names and not extra) or search.enabled == "off":  # an empty selection reaches nothing: no bridge
        return plain
    hidden = {name for name, spec in by_name.items() if tool_search.is_deferrable(name, spec.toolset, search.defer)}
    visible = [d for d in reachable if tool_search.fn_name(d) not in hidden]
    deferred = [d for d in reachable if tool_search.fn_name(d) in hidden]
    text, form = (None, "none") if search.listing == "off" else tool_search.listing(
        deferred, plain.toolsets, search.listing_budget(context_length))
    schemas = tool_search.schemas(len(deferred), text, form, "manage_connections" in by_name)
    return replace(plain, tools=(*visible, *schemas), specs=MappingProxyType({**by_name, **_bridge_specs(schemas)}),
                   deferred=frozenset(hidden))
