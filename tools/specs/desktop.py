"""Tool specs: annotate_preview, close_terminal, drive_preview, focus_pane, desktop_preview, desktop_project, react_to_message, read_terminal, read_window_below, set_theme, setup_beat, show_tip, gui_tour. Schemas: ``desktop.json``."""

from tools.spec import ToolSpec, words


def handle_annotate_preview(args, **kw):
    from tools.annotate_preview_tool import annotate_preview_tool

    return annotate_preview_tool(
        action=args.get("action", "add"),
        ref=args.get("ref"),
        selector=args.get("selector"),
        label=args.get("label"),
        callback=kw.get("callback"),
    )


def handle_close_terminal(args, **kw):
    from tools.close_terminal_tool import close_terminal_tool

    return close_terminal_tool(process_id=args.get("process_id", ""))


def handle_drive_preview(args, **kw):
    from tools.drive_preview_tool import drive_preview_tool

    return drive_preview_tool(
        action=args.get("action", ""),
        limit=args.get("max"),
        callback=kw.get("callback"),
        **{
            k: args.get(k)
            for k in ("ref", "selector", "text", "key", "submit", "amount", "to", "full", "allow_shortcut")
        },
    )


def handle_focus_pane(args, **kw):
    from tools.focus_pane_tool import focus_pane_tool

    return focus_pane_tool(pane=args.get("pane", ""))


def handle_react_to_message(args, **kw):
    from tools.react_to_message_tool import react_to_message_tool

    return react_to_message_tool(
        emoji=args.get("emoji", ""), message_row_id=args.get("message_row_id"), messages_back=args.get("messages_back")
    )


def handle_read_terminal(args, **kw):
    from tools.read_terminal_tool import read_terminal_tool

    return read_terminal_tool(start_line=args.get("start_line"), count=args.get("count"), callback=kw.get("callback"))


def handle_read_window_below(args, **kw):
    from tools.read_window_tool import read_window_below_tool

    return read_window_below_tool(callback=kw.get("callback"))


def handle_set_theme(args, **kw):
    from tools.set_theme_tool import set_theme_tool

    return set_theme_tool(
        callback=kw.get("callback"), **{k: args.get(k) for k in ("accent", "mode", "layout", "picker")}
    )


def handle_setup_beat(args, **kw):
    from tools.setup_beat_tool import setup_beat_tool

    return setup_beat_tool(args)


def handle_show_tip(args, **kw):
    from tools.tip_tool import tip_tool

    return tip_tool(**{k: args.get(k, "") for k in ("text", "selector", "title", "side")})


def handle_gui_tour(args, **kw):
    from tools.tour_tool import tour_tool

    return tour_tool(
        action=args.get("action", ""),
        callback=kw.get("callback"),
        **{k: args.get(k) for k in ("surface", "selector", "title", "text", "side", "steps", "step_index", "preset")},
    )


def check_react_requirements() -> bool:
    """Opt-in flag (Settings → Appearance); ``desktop_ui`` already restricts to GUI sessions."""
    from tools import desktop_ui

    return desktop_ui.user_enabled("message_reactions", default=False)


def check_tips_enabled() -> bool:
    """The user's Settings → Appearance switch. On unless they turned it off."""
    from tools import desktop_ui

    return desktop_ui.user_enabled("in_app_tips", default=True)


def check_tours_enabled() -> bool:
    """The user's Settings → Appearance switch. On unless they turned it off."""
    from tools import desktop_ui

    return desktop_ui.user_enabled("in_app_tours", default=True)


def specs(s):
    return (
        ToolSpec(
            name="annotate_preview",
            toolset="desktop_ui",
            schema=s["annotate_preview"],
            handler="tools.specs.desktop:handle_annotate_preview",
            emoji="🔖",
        ),
        ToolSpec(
            name="close_terminal",
            toolset="desktop_ui",
            schema=s["close_terminal"],
            handler="tools.specs.desktop:handle_close_terminal",
            emoji="🖥️",
            self_checked_args=words("process_id"),
        ),
        ToolSpec(
            name="drive_preview",
            toolset="desktop_ui",
            schema=s["drive_preview"],
            handler="tools.specs.desktop:handle_drive_preview",
            render="tools.specs.browser:with_vault_note",
            emoji="🖱️",
        ),
        ToolSpec(
            name="focus_pane",
            toolset="desktop_ui",
            schema=s["focus_pane"],
            handler="tools.specs.desktop:handle_focus_pane",
            emoji="🪟",
        ),
        ToolSpec(
            name="desktop_preview",
            toolset="desktop_ui",
            schema=s["desktop_preview"],
            handler="tools.preview_tool:_handle_preview",
            emoji="🖼️",
        ),
        ToolSpec(
            name="desktop_project",
            toolset="project",
            schema=s["desktop_project"],
            handler="tools.project_tools:_handle_project",
        ),
        ToolSpec(
            name="react_to_message",
            toolset="desktop_ui",
            schema=s["react_to_message"],
            handler="tools.specs.desktop:handle_react_to_message",
            available="tools.specs.desktop:check_react_requirements",
            emoji="💛",
            self_checked_args=words("emoji"),
        ),
        ToolSpec(
            name="read_terminal",
            toolset="desktop_ui",
            schema=s["read_terminal"],
            handler="tools.specs.desktop:handle_read_terminal",
            emoji="🖥️",
        ),
        ToolSpec(
            name="read_window_below",
            toolset="desktop_ui",
            schema=s["read_window_below"],
            handler="tools.specs.desktop:handle_read_window_below",
            emoji="🪟",
        ),
        ToolSpec(
            name="set_theme",
            toolset="desktop_ui",
            schema=s["set_theme"],
            handler="tools.specs.desktop:handle_set_theme",
            emoji="🎨",
        ),
        ToolSpec(
            name="setup_beat",
            toolset="onboarding",
            schema=s["setup_beat"],
            handler="tools.specs.desktop:handle_setup_beat",
            emoji="🎛",
        ),
        ToolSpec(
            name="show_tip",
            toolset="desktop_ui",
            schema=s["show_tip"],
            handler="tools.specs.desktop:handle_show_tip",
            available="tools.specs.desktop:check_tips_enabled",
            emoji="💡",
            self_checked_args=words("selector text"),
        ),
        ToolSpec(
            name="gui_tour",
            toolset="desktop_ui",
            schema=s["gui_tour"],
            handler="tools.specs.desktop:handle_gui_tour",
            available="tools.specs.desktop:check_tours_enabled",
            emoji="🧭",
        ),
    )
