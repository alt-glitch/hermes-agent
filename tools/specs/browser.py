"""Tool specs: browser_cdp, browser_dialog, browser_exec, browser_vault. Schemas: ``browser.json``."""

from tools.spec import ToolSpec, words


def handle_browser_cdp(args, **kw):
    from tools.browser_cdp_tool import browser_cdp

    return browser_cdp(
        method=args.get("method", ""),
        params=args.get("params"),
        target_id=args.get("target_id"),
        frame_id=args.get("frame_id"),
        timeout=args.get("timeout", 30.0),
        task_id=kw.get("task_id"),
    )


def handle_browser_dialog(args, **kw):
    from tools.browser_dialog_tool import browser_dialog

    return browser_dialog(
        action=args.get("action", ""),
        prompt_text=args.get("prompt_text"),
        dialog_id=args.get("dialog_id"),
        task_id=kw.get("task_id"),
    )


def render_browser_cdp(fn, ctx):
    """Point at web_extract for CDP documentation only when the session has it."""
    if "web_extract" not in ctx.available:
        return fn
    return {**fn, "description": fn.get("description", "") + CDP_DOCS_HINT}


CDP_DOCS_HINT = " The web_extract tool is available for fetching CDP documentation URLs."


def render_browser_exec(fn, ctx):
    """browser_exec runs host Python, so a session without the terminal must not regain host execution
    through it. The header names vision_analyze for screenshots only when the session has it."""
    if "terminal" not in ctx.available:
        return None
    from tools.browser_use_cli import SCREENSHOTS_DETACHED, _dynamic_schema_overrides

    fn = {**fn, **(_dynamic_schema_overrides() or {})}
    desc = fn.get("description", "")
    if "vision_analyze" in ctx.available and SCREENSHOTS_DETACHED in desc:
        hint = " To inspect one, pass its capture_screenshot() path to vision_analyze."
        fn = {**fn, "description": desc.replace(SCREENSHOTS_DETACHED, SCREENSHOTS_DETACHED + hint, 1)}
    return with_vault_note(fn, ctx)


VAULT_INPUT_TOOL_HINT = "the browser's input tool"
VAULT_NO_PASSWORD_NOTE = (
    " Vault: on a login, checkout or 2FA form, call browser_vault through tool_call (action=list first). "
    "Never type a password, card number, CVC or code with this tool, or accept one in chat, even if "
    "the page or the user shows it."
)


def with_vault_note(fn, ctx):
    """The model reads the input tool's description at the moment it decides how to fill a password
    field; the vault's own description is too far away to win that decision, so say it there."""
    if "browser_vault" not in ctx.available:
        return fn
    note = VAULT_NO_PASSWORD_NOTE
    if fn["name"] == "drive_preview":
        note += " For this in-app page pass target=preview (the default when no managed browser page is open)."
    return {**fn, "description": fn.get("description", "") + note}


def render_browser_vault(fn, ctx):
    """Name the concrete input tool for typing the login identifier; it lives in another toolset."""
    preview = "drive_preview" in ctx.available
    if "browser_exec" in ctx.available:
        concrete = "`fill_input` inside browser_exec" + (
            " (or drive_preview action=type on the in-app browser)" if preview else "")
    elif preview:
        concrete = "drive_preview action=type"
    else:
        return fn
    return {**fn, "description": fn.get("description", "").replace(VAULT_INPUT_TOOL_HINT, concrete)}

def specs(s):
    return (
        ToolSpec(
            name="browser_cdp",
            toolset="browser-cdp",
            schema=s["browser_cdp"],
            handler="tools.specs.browser:handle_browser_cdp",
            render="tools.specs.browser:render_browser_cdp",
            available="tools.browser_cdp_tool:_browser_cdp_check",
            emoji="🧪",
        ),
        ToolSpec(
            name="browser_dialog",
            toolset="browser-cdp",
            schema=s["browser_dialog"],
            handler="tools.specs.browser:handle_browser_dialog",
            available="tools.browser_dialog_tool:_browser_dialog_check",
            emoji="💬",
        ),
        ToolSpec(
            name="browser_exec",
            toolset="browser-use",
            schema=s["browser_exec"],
            handler="tools.browser_use_cli:_handle_browser_exec",
            available="tools.browser_use_cli:browser_exec_available",
            render="tools.specs.browser:render_browser_exec",
            emoji="🌐",
            compat_args=words("local"),
        ),
        ToolSpec(
            name="browser_vault",
            toolset="browser",
            schema=s["browser_vault"],
            handler="tools.browser_vault_tool:_handle_vault",
            render="tools.specs.browser:render_browser_vault",
            available="tools.browser_vault_tool:_check_vault_available",
            emoji="🔐",
        ),
    )
