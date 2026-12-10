"""A conversation's tool surface: the ``tools[]`` array, built once and pinned.

``build()`` runs the pipeline: select the tools the toolsets name, keep the available ones,
render each schema for this session (descriptions that name sibling tools, config-driven
limits), clean the schemas for strict backends, then hide the deferrable tools behind the
``tool_search``/``tool_describe``/``tool_call`` bridge. While Tool Search is on the bridge is on
every surface, even one with nothing to defer yet.

A ``ToolSurface`` never changes after it is built: the bytes it sends are the cached prompt
prefix. A tool that appears later in the conversation (an MCP server connecting late, a
``list_changed``, a check turning true, core tools included) is reachable through ``tool_search``
and ``tool_call`` and joins ``tools[]`` in the next session. Only a new session, ``/reload mcp``
or a context compression builds a new surface.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

from tools.registry import is_available, registry
from tools.spec import RenderCtx

logger = logging.getLogger(__name__)


def _name(definition: dict[str, Any]) -> str:
    return definition["function"]["name"]


@dataclass(frozen=True, slots=True)
class ToolSurface:
    """The pinned ``tools[]`` of one conversation."""

    tools: tuple[dict[str, Any], ...]
    # Every tool the session can reach before deferral (what ``tool_describe`` serves).
    reachable: tuple[dict[str, Any], ...]
    tier: int = 0
    deferred_count: int = 0
    deferred_tokens: int = 0
    listing_form: str = "none"
    wire: bytes = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        object.__setattr__(self, "wire", json.dumps(list(self.tools), ensure_ascii=False).encode())

    @property
    def names(self) -> frozenset[str]:
        return frozenset(_name(t) for t in self.tools)

    @property
    def reachable_names(self) -> frozenset[str]:
        return frozenset(_name(t) for t in self.reachable)

    def lookup(self, name: str):
        """The spec a ``tool_call`` for *name* dispatches to: pinned, deferred, or registered since
        the surface was built."""
        return registry.get_entry(name)


def _definition(spec, ctx: RenderCtx) -> dict[str, Any] | None:
    """*spec* rendered for this session; a render that fails serves the static schema."""
    try:
        return spec.definition(ctx)
    except (Exception, SystemExit) as exc:  # one tool's render never takes the surface down
        logger.warning("render for tool %s raised %s; serving its static schema", spec.name, type(exc).__name__,
                       exc_info=True)
        return {"type": "function", "function": {**spec.schema, "name": spec.name}}


def render_definitions(names: Iterable[str]) -> list[dict[str, Any]]:
    """The available tools among *names*, in name order, each rendered against the others."""
    entries = registry._merged(None)
    memo: dict = {}
    specs = [spec for name in sorted(set(names)) if (spec := entries.get(name)) is not None and is_available(spec, memo)]
    ctx = RenderCtx(frozenset(spec.name for spec in specs))
    return [d for spec in specs if (d := _definition(spec, ctx)) is not None]


def build(enabled_toolsets: list[str] | None = None, disabled_toolsets: list[str] | None = None, *,
          quiet: bool = True, defer: bool = True) -> ToolSurface:
    """The surface for a session with these toolsets. ``defer=False`` keeps every tool visible (the
    Tool Search catalog reads the uncollapsed list)."""
    from tools import context as tool_context
    from tools.kanban_toolset_context import scoped_kanban_toolset_selection
    from tools.schema_sanitizer import sanitize_tool_schemas
    from tools.toolsets import _select_tool_names

    names = _select_tool_names(enabled_toolsets, disabled_toolsets, quiet)
    with scoped_kanban_toolset_selection(enabled_toolsets):
        defs = render_definitions(names)
    if not quiet:
        print(f"🛠️  Final tool selection ({len(defs)} tools): {', '.join(_name(t) for t in defs)}"
              if defs else "🛠️  No tools selected (all filtered out or unavailable)")
    defs = sanitize_tool_schemas(defs)
    reachable = tuple(defs)
    assembly = None
    # An empty selection can never reach a tool, so it gets no bridge either.
    if defer and names:
        from tools.deferral import (
            _TOOL_SEARCH_LISTING_FORMS, _resolve_active_context_length, assemble_tool_defs, load_config)
        config = load_config()
        if config.enabled != "off":
            assembly = assemble_tool_defs(defs, context_length=_resolve_active_context_length(), config=config)
            if assembly.activated and not quiet:
                print(f"🔎 Tool Search (tier {assembly.tier}): {assembly.deferred_count} MCP/plugin tools deferred "
                      f"(~{assembly.deferred_tokens} tokens) behind tool_search/describe/call — "
                      f"{_TOOL_SEARCH_LISTING_FORMS.get(assembly.listing_form, assembly.listing_form)}.")
            defs = assembly.tool_defs
    # A hosted scope runs only its allowlist (the bridge included): the rest would only earn refusals.
    tools = tuple(t for t in defs if tool_context.hosted_tool_refusal(_name(t)) is None)
    if assembly is None:
        return ToolSurface(tools=tools, reachable=reachable)
    return ToolSurface(tools=tools, reachable=reachable, tier=assembly.tier, deferred_count=assembly.deferred_count,
                       deferred_tokens=assembly.deferred_tokens, listing_form=assembly.listing_form)
