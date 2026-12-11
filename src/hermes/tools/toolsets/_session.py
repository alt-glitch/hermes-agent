"""One session's toolset selection: what it enables, what it subtracts, and the tools that comes to.

A session that names its toolsets (a cron job's list, `-t`, a delegate) keeps them; otherwise its
platform's configured toolsets apply. The desktop and the TUI are clients of the CLI's configuration:
they read `platform_toolsets.cli` and fold in the toolsets that exist only because the client can answer
them (`desktop_ui`, `project`, `catalog` on the desktop; `project` in the TUI).

Disabled toolsets are subtracted last, so no composite brings one back: the session's own list,
`agent.disabled_toolsets`, every toolset gated to other session platforms (`onboarding`, `catalog`
outside the desktop), and `clarify` in a one-shot run nobody can answer.
"""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from hermes.tools.toolsets._platform import (
    Facts,
    disabled_names,
    platform_toolsets,
    saved_list,
    section,
    takes_every_server,
)
from hermes.tools.toolsets._table import Table

CLIENT_SURFACES: Mapping[str, tuple[str, ...]] = {"desktop": ("catalog", "desktop_ui", "project"), "tui": ("project",)}
CLIENT_SURFACE_TOOLSETS = frozenset({"catalog", "desktop_ui", "project"})
# Toolsets only a GUI session has (the client's, and those gated to the desktop): they stay listed in
# tools[] rather than deferring, and a call from elsewhere is told it needs the desktop app.
GUI_TOOLSETS = CLIENT_SURFACE_TOOLSETS | {"onboarding"}
ONESHOT_DISABLED = ("clarify",)
# The client's own control surface: `agent.disabled_toolsets` does not remove it from the fold-in.
_ALWAYS_FOLDED = "desktop_ui"


@dataclass(frozen=True, slots=True)
class Selection:
    """`enabled` None means every toolset a session may have without asking (not the same as `()`).
    `every_server`: the session takes every enabled MCP server, also one configured after it began."""

    enabled: frozenset[str] | None
    disabled: tuple[str, ...]
    every_server: bool = False

    def tools(self, table: Table) -> frozenset[str]:
        return table.select(sorted(self.enabled) if self.enabled is not None else None, self.disabled)


def configured(table: Table, config: Mapping[str, Any], platform: str, facts: Facts) -> frozenset[str] | None:
    """The toolsets a session on *platform* gets from config (MCP servers included)."""
    if platform not in CLIENT_SURFACES:
        return platform_toolsets(table, config, platform, facts)
    enabled = platform_toolsets(table, config, "cli", facts)
    if enabled:
        disabled = set(disabled_names(config)) - {_ALWAYS_FOLDED}
        return enabled | (frozenset(CLIENT_SURFACES[platform]) - disabled)
    # An explicitly saved list that resolves to nothing is a zero-tool session; an absent one
    # resolving to nothing (everything disabled) leaves the session unrestricted.
    return frozenset() if saved_list(section(config, "platform_toolsets").get("cli")) is not None else None


def selection(table: Table, config: Mapping[str, Any], platform: str, facts: Facts, *,
              enabled: tuple[str, ...] | None, disabled: tuple[str, ...], oneshot: bool) -> Selection:
    chosen = frozenset(enabled) if enabled is not None else configured(table, config, platform, facts)
    if facts.kanban_worker and chosen is not None:  # a dispatcher-spawned worker always gets its card's tools
        chosen = chosen | frozenset({"kanban"})
    names = [*disabled, *disabled_names(config)]
    names += [ts for ts, platforms in table.session_gated().items() if platform not in platforms]
    names += ONESHOT_DISABLED if oneshot else ()
    every = enabled is None and takes_every_server(table, config, "cli" if platform in CLIENT_SURFACES else platform,
                                                   facts)
    return Selection(chosen, tuple(dict.fromkeys(names)), every)
