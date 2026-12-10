#!/usr/bin/env python3
"""The `desktop_preview` tool — the preview pane beside the chat, as ONE tool.

open/close/read used to be three tools that each re-taught "the preview pane" world;
one action enum states it once (~576 -> ~210 schema tokens). action=read keeps its
agent-level callback dispatch (agent_runtime_helpers -> agent.read_preview_callback).
Lives in the ``desktop_ui`` toolset — desktop-app sessions only.
"""

from tools import desktop_ui
from tools.open_preview_tool import _normalize_target, open_preview_tool
from tools.registry import tool_error


def preview_close(url: str = "") -> str:
    target = _normalize_target(url or "")
    return desktop_ui.emit_or_error(
        "preview.close",
        {"url": target},
        "Failed to close the preview: ",
        "The preview pane is only available in the Hermes desktop app.",
        {"success": True, "closed": target or "all"},
    )


_ACTIONS = {
    "open": lambda args: open_preview_tool(url=args.get("url", ""), label=args.get("label", "")),
    "close": lambda args: preview_close(url=args.get("url", "")),
    # read needs the GUI callback and is dispatched at the agent level.
    "read": lambda args: tool_error(
        "preview read must run inside a desktop session (no GUI callback here)."),
}


def _handle_preview(args, **kw):
    """Non-read actions only: action=read is dispatched at the agent level."""
    fn = _ACTIONS.get((args.get("action") or "").strip())
    if fn is None:
        return tool_error("action must be one of: open, close, read.")
    return fn(args)
