"""A conversation's tool surface: the `tools[]` array, built once and pinned.

`build()` selects the tools the session's toolsets grant, keeps the available ones, renders each
schema for this session (descriptions that name sibling tools, config-driven limits, the one-shot
variants), sanitizes them for strict backends, then moves the deferrable ones behind the
tool_search / tool_describe / tool_call bridge. While Tool Search is on the bridge is on every
surface that has any tool.

The surface never changes after it is built: `wire` is the cached prompt prefix. Only a new
session or a compression builds another; `to_json`/`pinned` carry it across a resume byte for
byte, in the `{"version", "tools"}` shape stored in `sessions.tool_names`.
"""
from __future__ import annotations

import json
import logging
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from types import MappingProxyType
from typing import Any

from hermes.tools import bridge, registry, sanitize
from hermes.tools.specs import RenderContext
from hermes.tools.types import SurfaceContext, ToolSpec, resolve_ref

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class ToolSurface:
    """The pinned `tools[]` of one conversation and everything a call against it may reach.

    - `tools`: the wire definitions in send order.
    - `reachable`: every rendered definition before deferral (what the bridge searches and describes).
    - `specs`: what a call can dispatch to: the listed tools, the deferred ones and the bridge.
    - `deferred`: the names moved behind the bridge, in name order.
    - `toolsets`: the toolset of every built-in tool this build knows, available or not.
    - `registered`: every built-in tool name, including those this build has no row for yet.
    """

    tools: tuple[Mapping[str, Any], ...]
    reachable: tuple[Mapping[str, Any], ...] = ()
    specs: Mapping[str, ToolSpec] = field(default_factory=lambda: MappingProxyType({}))
    deferred: frozenset[str] = frozenset()
    toolsets: Mapping[str, str] = field(default_factory=lambda: MappingProxyType({}))
    registered: frozenset[str] = frozenset()
    search: bridge.SearchConfig = field(default_factory=bridge.SearchConfig)
    names: frozenset[str] = field(init=False)
    wire: str = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        object.__setattr__(self, "names", frozenset(bridge.fn_name(t) for t in self.tools))
        object.__setattr__(self, "wire", json.dumps(list(self.tools), ensure_ascii=False))

    def lookup(self, name: str) -> ToolSpec | None:
        """The spec a call to *name* dispatches to: listed, deferred or a bridge tool."""
        return self.specs.get(name)

    def served(self, name: str) -> Mapping[str, Any] | None:
        """The function schema the model was (or would be, through tool_describe) shown for *name*."""
        for definition in (*self.tools, *self.reachable):
            if bridge.fn_name(definition) == name:
                return definition["function"]
        return None

    def toolset_of(self, name: str) -> str | None:
        return self.toolsets.get(name)

    def to_json(self, version: str) -> str:
        """The `sessions.tool_names` pin; *version* is the code identity that built it."""
        return json.dumps({"version": version, "tools": list(self.tools)})

    def pinned(self, text: str) -> ToolSurface:
        """This build's surface sending the tools[] pinned in *text* (a `to_json` document) byte for
        byte. Dispatch and the deferred catalog stay this build's; a pin that holds only names (an
        older shape) takes this build's definitions of them."""
        saved = json.loads(text)
        pinned = saved.get("tools") if isinstance(saved, dict) else saved
        by_name = {bridge.fn_name(d): d for d in (*self.tools, *self.reachable)}
        tools = tuple(item if isinstance(item, dict) else by_name[item]
                      for item in pinned or () if isinstance(item, dict) or item in by_name)
        return replace(self, tools=tools)


def _available(specs: list[ToolSpec], ctx: SurfaceContext) -> list[ToolSpec]:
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
    return {bridge.fn_name(d): ToolSpec(bridge.fn_name(d), "tool_search", d["function"]) for d in definitions}


def build(ctx: SurfaceContext, *, context_length: int | None = None) -> ToolSurface:
    """The surface for a session. *context_length* bounds the catalog listing (5% of the window by
    default); unknown, a 10K-token listing budget applies."""
    table = registry.load()
    plugin = {spec.name: spec for spec in ctx.plugin_specs if spec.name not in table}
    names = registry.select(ctx) | registry.select_plugins(ctx, plugin.values())
    table = MappingProxyType({**table, **plugin})
    specs = _available([table[name] for name in sorted(names) if name in table], ctx)
    rctx = RenderContext(ctx, frozenset(spec.name for spec in specs))
    rendered = [(spec, d) for spec in specs if (d := _definition(spec, rctx)) is not None]
    reachable = tuple(sanitize.tool(d) for _, d in rendered)
    by_name = {spec.name: spec for spec, _ in rendered}
    search = bridge.SearchConfig.parse((ctx.config.get("tools") or {}).get("tool_search"))
    plain = ToolSurface(tools=reachable, reachable=reachable, specs=MappingProxyType(by_name), search=search,
                        toolsets=MappingProxyType({n: s.toolset for n, s in table.items()}),
                        registered=frozenset(table) | registry.OTHER_BUILTIN_NAMES)
    if not names or search.enabled == "off":  # an empty selection can reach nothing, so no bridge either
        return plain
    hidden = {name for name, spec in by_name.items() if bridge.is_deferrable(name, spec.toolset, search.defer)}
    visible = [d for d in reachable if bridge.fn_name(d) not in hidden]
    deferred = [d for d in reachable if bridge.fn_name(d) in hidden]
    text, form = (None, "none") if search.listing == "off" else bridge.listing(
        deferred, plain.toolsets, search.listing_budget(context_length))
    schemas = bridge.schemas(len(deferred), text, form, "manage_connections" in by_name)
    return replace(plain, tools=(*visible, *schemas), specs=MappingProxyType({**by_name, **_bridge_specs(schemas)}),
                   deferred=frozenset(hidden))
