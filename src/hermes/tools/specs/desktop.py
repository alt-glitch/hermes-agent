"""The desktop app's tools: desktop_ui (read_terminal, close_terminal, desktop_preview, drive_preview,
annotate_preview, read_window_below, focus_pane, react_to_message, gui_tour, show_tip, set_theme),
project (desktop_project), catalog (manage_catalog) and onboarding (setup_beat).

Three of them follow a Settings > Appearance switch the desktop mirrors into `display.*`: a tour or a
tip the user turned off is never offered, and agent reactions are opt-in."""

from collections.abc import Mapping
from typing import Any

from hermes.core.json import JsonObject
from hermes.core.scalars import parse_bool
from hermes.tools.registry.types import SurfaceContext, ToolSpec
from hermes.tools.specs import RenderContext, availability, family_schemas
from hermes.tools.specs.browser import with_vault_note

_M = "hermes.tools.specs.desktop"
_H = "hermes.tools.desktop"
_DESKTOP_UI = ("read_terminal", "close_terminal", "desktop_preview", "drive_preview", "annotate_preview",
               "read_window_below", "focus_pane", "react_to_message", "gui_tour", "show_tip", "set_theme")
_OWN_TOOLSET = {"desktop_project": "project", "manage_catalog": "catalog", "setup_beat": "onboarding"}


def _switch(ctx: SurfaceContext, name: str, default: bool) -> bool:
    display = availability.section(ctx, "display")
    return parse_bool(display[name], default) if name in display else default


def reactions_available(ctx: SurfaceContext) -> bool:
    return _switch(ctx, "message_reactions", False)


def tips_available(ctx: SurfaceContext) -> bool:
    return _switch(ctx, "in_app_tips", True)


def tours_available(ctx: SurfaceContext) -> bool:
    return _switch(ctx, "in_app_tours", True)


def render_drive_preview(fn: dict[str, Any], rctx: RenderContext) -> dict[str, Any]:
    """The vault warning goes where the model decides how to fill a password field, and names this
    page's vault target."""
    noted = with_vault_note(fn, rctx)
    if noted is fn:
        return fn
    return {**noted, "description": noted["description"] + family_schemas("desktop")["drive_preview@vault_target"]}


_AVAILABLE = {"react_to_message": f"{_M}:reactions_available", "show_tip": f"{_M}:tips_available",
              "gui_tour": f"{_M}:tours_available"}


def specs(s: Mapping[str, JsonObject]) -> tuple[ToolSpec, ...]:
    return tuple(
        ToolSpec(name, _OWN_TOOLSET.get(name, "desktop_ui"), s[name], handler=f"{_H}:{name}",
                 available=_AVAILABLE.get(name),
                 render=f"{_M}:render_drive_preview" if name == "drive_preview" else None)
        for name in (*_DESKTOP_UI, *_OWN_TOOLSET))
