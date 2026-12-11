"""The desktop app's tools. Each sends one named request through `ToolContext.desktop` (the methods
and their shapes are documented on `hermes.tools.registry.types.Desktop`) and tells the model what came back.

Arguments are checked here, in `main`'s order and words, before anything reaches the app. Without a
desktop every tool says it is only available in the Hermes desktop app. Preview reads and actions
cross the same boundary as browser output: a vault secret this conversation filled never reaches the
model through a page that echoes it.
"""
from __future__ import annotations

import json
import os
import re
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlparse

from hermes.tools.registry.dispatch import tool_error
from hermes.tools.registry.types import ToolContext

SIDES = ("top", "right", "bottom", "left")
PANES = ("chat", "files", "terminal", "review", "sessions")
DRIVE_ACTIONS = ("elements", "click", "hover", "type", "scroll", "press", "strobe", "back", "forward", "reload")
NEEDS_TARGET = ("click", "hover", "type", "press")  # bare `scroll` scrolls the page
ANNOTATIONS = {"add": "pin", "hold": "hold", "remove": "unpin", "clear": "unpin"}  # ours -> the renderer's
TOUR_ACTIONS = ("targets", "show", "start", "next", "prev", "stop")
SURFACES, PRESETS = ("app", "preview"), ("quick", "full")
SWATCHES = ("mono", "green", "cyan", "nous", "violet", "pink", "red", "orange")
MODES, PICKERS = ("light", "dark", "system"), ("accent", "layout")
BEATS = ("next", "name", "theme", "layout", "connectors", "plugins", "tour", "build", "done")
CATALOG_KINDS = ("plugin", "skill")
_HEX = re.compile(r"^#[0-9a-fA-F]{6}$")
_VAULT_MASK = "«redacted-vault-secret»"

_PREVIEW_ONLY = "The preview pane is only available in the Hermes desktop app."
_NO_PAGE = ("No GUI window answered with a page: no preview tab is open. Open a page with open_preview first. "
            "If the pane IS open, the desktop app may be older than this backend — its bridge-unavailable error "
            "names that case.")
_CATALOG_ONLY = (
    "manage_catalog is available only in the Hermes desktop app, where the approval card can be drawn. "
    "Tell the user to install from a terminal instead: `hermes plugins install <id>` for a plugin, "
    "`hermes skills install <id>` for a skill.")
_CLOSED_NOTE = ("Closed the read-only terminal tab. The process was not killed; its output remains available and "
                "the user can reopen the tab from the status stack.")


def _dump(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False)


def _answer(reply: Any) -> str:
    """The app's reply as the model reads it: JSON passes through, other text is wrapped."""
    if isinstance(reply, str):
        try:
            return _dump(json.loads(reply))
        except ValueError:
            return _dump({"text": reply})
    return _dump(reply)


def _ask(ctx: ToolContext, method: str, params: Mapping[str, Any], absent: str, failed: str, silent: str) -> str:
    """One request whose reply the model reads; the three texts answer no desktop, a raise, no reply."""
    if ctx.desktop is None:
        return tool_error(absent)
    try:
        reply = ctx.desktop(method, {k: v for k, v in params.items() if v is not None})
    except Exception as exc:
        return tool_error(f"{failed}{exc}")
    return _answer(reply) if reply else tool_error(silent)


def _tell(ctx: ToolContext, event: str, params: Mapping[str, Any], absent: str, failed: str,
          result: Mapping[str, Any]) -> str:
    """One event the app paints; the model reads *result* once it is delivered."""
    if ctx.desktop is None:
        return tool_error(absent)
    try:
        ctx.desktop(event, params)
    except Exception as exc:
        return tool_error(f"{failed}{exc}")
    return _dump(result)


def _scrubbed(ctx: ToolContext, text: str) -> str:
    """Mask every vault secret this conversation filled (the page may echo it into text or a label)."""
    from hermes.core.redact import Redactor, RedactPolicy
    from hermes.tools.browser import session

    secrets = sorted(s for s in session.of(ctx.state).secrets if s)
    if not secrets:
        return text
    return str(Redactor(RedactPolicy(enabled=False), [(s, _VAULT_MASK) for s in secrets]).redact(text))


def _window(args: Mapping[str, Any], *fields: tuple[str, str, int]) -> dict[str, int] | None:
    """`(arg, param, floor)` integers, omitted when absent; None when one is not an integer."""
    try:
        return {param: max(floor, int(args[arg])) for arg, param, floor in fields if args.get(arg) is not None}
    except (TypeError, ValueError):
        return None


def _text(args: Mapping[str, Any], name: str) -> str:
    value = args.get(name)
    return value.strip() if isinstance(value, str) else ""


def read_terminal(args: Mapping[str, Any], ctx: ToolContext) -> str:
    if ctx.desktop is None:
        return tool_error("read_terminal is only available in the Hermes desktop app.")
    if (window := _window(args, ("start_line", "start", 0), ("count", "count", 1))) is None:
        return tool_error("start_line and count must be integers.")
    return _ask(ctx, "terminal.read", window, "", "Failed to read terminal: ", (
        "No in-app terminal answered: nothing is open, or the bridge timed out. If the terminal pane IS open, "
        "the desktop app may be older than this backend — update it and retry."))


def read_window_below(args: Mapping[str, Any], ctx: ToolContext) -> str:
    return _ask(ctx, "window.read", {}, "read_window_below is only available in the Hermes desktop app.",
                "Failed to read the window below: ", (
                    "Could not determine the window underneath (the desktop app did not answer, or window "
                    "enumeration is unavailable on this system)."))


def close_terminal(args: Mapping[str, Any], ctx: ToolContext) -> str:
    """Hides the tab only; the process keeps running and buffering."""
    pid = _text(args, "process_id")
    if not pid:
        return tool_error("process_id is required (the background process whose tab to close).")
    if ctx.desktop is None:
        return _dump({"status": "error", "error": "close_terminal is only available in the Hermes desktop app."})
    try:
        ctx.desktop("terminal.close", {"process_id": pid})
    except Exception as exc:
        return _dump({"status": "error", "error": str(exc)})
    return _dump({"status": "ok", "closed": pid, "note": _CLOSED_NOTE})


def focus_pane(args: Mapping[str, Any], ctx: ToolContext) -> str:
    pane = _text(args, "pane").lower()
    if pane not in PANES:
        return tool_error(f"pane must be one of: {', '.join(PANES)}.")
    return _tell(ctx, "pane.reveal", {"pane": pane}, "Pane focus is only available in the Hermes desktop app.",
                 f"Failed to focus the {pane} pane: ", {"success": True, "pane": pane})


def show_tip(args: Mapping[str, Any], ctx: ToolContext) -> str:
    text, selector, title, side = (_text(args, k) for k in ("text", "selector", "title", "side"))
    if not text:
        return tool_error("tip needs text — the one line the bubble says.")
    if not selector:
        return tool_error("tip needs a selector to point at. Call tour(action='targets') to see what's on screen "
                          "and prefer a target reporting stable: true.")
    if side and side not in SIDES:
        return tool_error(f"side must be one of: {', '.join(SIDES)}.")
    params = {"selector": selector, "text": text, **{k: v for k, v in (("title", title), ("side", side)) if v}}
    return _tell(ctx, "tip.show", params, "tip is only available in the Hermes desktop app.",
                 "Failed to show the tip: ", {"success": True, "selector": selector})


def preview_target(raw: str) -> str:
    """A bare domain becomes https, a bare localhost http; paths and explicit schemes pass through."""
    value = raw.strip().strip("`").strip()
    if not value or "://" in value or value.startswith(("/", "./", "../", "~", "file:")):
        return value
    if re.match(r"^(localhost|127\.0\.0\.1|0\.0\.0\.0|\[::1\])(:\d+)?(/|$)", value, re.IGNORECASE):
        return "http://" + value
    if re.match(r"^[\w.-]+\.[a-z]{2,}(:\d+)?(/.*)?$", value, re.IGNORECASE):
        return "https://" + value
    return value


def _local_path(target: str, ctx: ToolContext) -> Path | None:
    """The file a local target names, relative to the conversation's directory; None for a URL."""
    path = target
    if "://" in target:
        parsed = urlparse(target)
        if parsed.scheme.lower() != "file":
            return None
        path = unquote(parsed.path or "")
        if parsed.netloc not in ("", "localhost"):
            path = f"//{parsed.netloc}{path}"
        elif os.name == "nt" and len(path) >= 3 and path[0] == "/" and path[2] == ":":
            path = path[1:]
    if path == "~" or path.startswith("~/"):
        path = ctx.environ.get("HOME", "~") + path[1:]
    return ctx.cwd / path if path else None


def _is_directory(target: str, ctx: ToolContext) -> bool:
    path = _local_path(target, ctx)
    try:
        return path is not None and path.is_dir()
    except OSError:
        return False


def _preview_open(args: Mapping[str, Any], ctx: ToolContext) -> str:
    target = preview_target(_text(args, "url"))
    if not target:
        return tool_error("url is required — a web URL (https://…), a localhost dev server, or a file path to show "
                          "in the preview pane.")
    if _is_directory(target, ctx):
        return tool_error(f"directories are not previewable — pass a file path or a URL. {target} is a directory.")
    label = _text(args, "label")
    return _tell(ctx, "preview.open", {"url": target, "label": label}, _PREVIEW_ONLY,
                 "Failed to open the preview pane: ", {"success": True, "url": target, "label": label})


def _preview_close(args: Mapping[str, Any], ctx: ToolContext) -> str:
    target = preview_target(_text(args, "url"))
    return _tell(ctx, "preview.close", {"url": target}, _PREVIEW_ONLY, "Failed to close the preview: ",
                 {"success": True, "closed": target or "all"})


def _preview_read(args: Mapping[str, Any], ctx: ToolContext) -> str:
    if ctx.desktop is None:
        return tool_error("read_preview is only available in the Hermes desktop app.")
    if (window := _window(args, ("start", "start", 0), ("count", "count", 1))) is None:
        return tool_error("start and count must be integers.")
    return _scrubbed(ctx, _ask(ctx, "preview.read", window, "", "Failed to read the preview pane: ", (
        "No preview tab answered: no page is loaded (call open_preview first), or the bridge timed out. If the "
        "pane IS open, the desktop app may be older than this backend — update it and retry.")))


_PREVIEW: Mapping[str, Callable[[Mapping[str, Any], ToolContext], str]] = {
    "open": _preview_open, "close": _preview_close, "read": _preview_read}


def desktop_preview(args: Mapping[str, Any], ctx: ToolContext) -> str:
    action = _PREVIEW.get(_text(args, "action"))
    return action(args, ctx) if action else tool_error("action must be one of: open, close, read.")


def _drive_refusal(verb: str, args: Mapping[str, Any]) -> str | None:
    if verb not in DRIVE_ACTIONS:
        return f"action must be one of: {', '.join(DRIVE_ACTIONS)}."
    if verb in NEEDS_TARGET and not (args.get("ref") or args.get("selector")):
        return f"{verb} needs a ref from action='elements' (e.g. 'btn-sign-in') or a CSS selector."
    if verb == "type" and args.get("text") is None:
        return "type needs the text to enter."
    if verb == "press" and not args.get("key"):
        return "press needs a key, e.g. 'Enter' or 'Escape'."
    if args.get("to") is not None and args.get("to") not in ("top", "bottom"):
        return "to must be one of: top, bottom."
    return None


def drive_preview(args: Mapping[str, Any], ctx: ToolContext) -> str:
    if ctx.desktop is None:
        return tool_error("drive_preview is only available in the Hermes desktop app.")
    verb = _text(args, "action").lower()
    if (refusal := _drive_refusal(verb, args)) is not None:
        return tool_error(refusal)
    try:
        sizes = {k: None if args.get(k) is None else int(args[k]) for k in ("amount", "max")}
    except (TypeError, ValueError):
        return tool_error("amount and max must be integers.")
    params = {"action": verb, **{k: args.get(k) for k in (
        "ref", "selector", "text", "key", "submit", "full", "to", "allow_shortcut")}, **sizes}
    return _scrubbed(ctx, _ask(ctx, "preview.act", params, "", "Failed to act on the in-app browser: ", _NO_PAGE))


def annotate_preview(args: Mapping[str, Any], ctx: ToolContext) -> str:
    if ctx.desktop is None:
        return tool_error("annotate_preview is only available in the Hermes desktop app.")
    verb = _text(args, "action").lower() or "add"
    if verb not in ANNOTATIONS:
        return tool_error(f"action must be one of: {', '.join(ANNOTATIONS)}.")
    ref, selector = args.get("ref"), args.get("selector")
    if verb in ("add", "remove") and not (ref or selector):
        return tool_error(f"{verb} needs a ref from drive_preview action='elements' (e.g. 'btn-sign-in') or a CSS "
                          "selector.")
    targeted = verb in ("add", "remove")  # hold and clear act on the whole page
    params = {"action": ANNOTATIONS[verb], "ref": ref if targeted else None,
              "selector": selector if targeted else None, "text": args.get("label")}
    return _ask(ctx, "preview.act", params, "", "Failed to annotate the in-app browser: ", _NO_PAGE)


def _tour_refusal(verb: str, surface: str, args: Mapping[str, Any]) -> str | None:
    steps, preset = args.get("steps"), args.get("preset")
    if verb not in TOUR_ACTIONS:
        return f"action must be one of: {', '.join(TOUR_ACTIONS)}."
    if surface not in SURFACES:
        return f"surface must be one of: {', '.join(SURFACES)}."
    if args.get("side") is not None and args.get("side") not in SIDES:
        return f"side must be one of: {', '.join(SIDES)}."
    if preset is not None and preset not in PRESETS:
        return f"preset must be one of: {', '.join(PRESETS)}."
    if preset is not None and steps is not None:
        return "preset picks a built-in tour; pass steps or preset, not both."
    if verb == "show" and not (args.get("selector") or args.get("title") or args.get("text")):
        return "show needs a selector (and/or title/text for the popover)."
    if verb == "start" and steps is None and surface != "app":
        return "The built-in tour runs on surface='app'; pass steps for a preview tour."
    if verb != "start" or steps is None:
        return None
    if not isinstance(steps, list) or not steps:
        return "start needs a non-empty steps array, or no steps for the built-in tour."
    for i, step in enumerate(steps):
        if not isinstance(step, dict):
            return f"steps[{i}] must be an object."
        if not (step.get("selector") or step.get("title") or step.get("text")):
            return f"steps[{i}] needs a selector and/or title/text."
    return None


def gui_tour(args: Mapping[str, Any], ctx: ToolContext) -> str:
    if ctx.desktop is None:
        return tool_error("tour is only available in the Hermes desktop app.")
    verb, surface = _text(args, "action").lower(), (_text(args, "surface") or "app").lower()
    if (refusal := _tour_refusal(verb, surface, args)) is not None:
        return tool_error(refusal)
    params = {"action": verb, "surface": surface, **{k: args.get(k) for k in (
        "selector", "title", "text", "side", "steps", "step_index", "preset")}}
    return _ask(ctx, "tour", params, "", "Tour action failed: ", (
        "The tour request timed out, or no GUI window answered. For surface='preview' open a page in the preview "
        "pane first."))


def _unknown(what: str, value: str, available: list[str], hint: str = "") -> str:
    return _dump({"success": False, "error": f"Unknown {what} {value!r}{hint}.", "available": available})


def set_theme(args: Mapping[str, Any], ctx: ToolContext) -> str:
    """Apply accent, mode or layout, or show one picker card and wait for the pick. The renderer checks
    layouts (it knows the user's saved ones) and answers with what it applied."""
    if ctx.desktop is None:
        return tool_error("set_theme is only available in the Hermes desktop app.")
    values = {k: v for k in ("accent", "mode", "layout") if (v := _text(args, k))}
    picker = args.get("picker")
    if picker is not None:
        if picker not in PICKERS:
            return tool_error(f"picker must be one of: {', '.join(PICKERS)}.")
        if values:
            return tool_error("picker shows a card for the user to choose; pass picker alone, without values.")
        return _dump(ctx.desktop("theme", {"picker": picker}))
    if not values:
        return tool_error("Pass at least one of accent, mode or layout, or picker to let the user choose.")
    if values.get("mode", "light") not in MODES:
        return _unknown("mode", values["mode"], list(MODES))
    accent = values.get("accent", "theme")
    if accent not in (*SWATCHES, "theme") and not _HEX.match(accent):
        return _unknown("accent", accent, [*SWATCHES, "theme"], ": use a swatch id, 'theme' or #rrggbb")
    return _dump(ctx.desktop("theme", values))


def react_to_message(args: Mapping[str, Any], ctx: ToolContext) -> str:
    """Set, replace or (empty emoji) retract the agent's one reaction; the host stores it and paints it."""
    if ctx.desktop is None:
        return tool_error("Session storage is unavailable.")
    try:
        row = None if args.get("message_row_id") is None else int(args["message_row_id"])
        back = max(0, int(args.get("messages_back") or 0))
    except (TypeError, ValueError):
        return tool_error("message_row_id and messages_back must be integers.")
    params = {"emoji": _text(args, "emoji"), "message_row_id": row, "messages_back": back}
    return _ask(ctx, "message.react", params, "", "Failed to set the reaction: ",
                f"No user message found {back} back." if back else "No user message to react to yet.")


def desktop_project(args: Mapping[str, Any], ctx: ToolContext) -> str:
    action = _text(args, "action")
    if action not in ("create", "switch", "list"):
        return _dump({"success": False, "error": "action must be one of: create, switch, list."})
    name, folder = _text(args, "name"), _text(args, "path")
    if action == "create" and not name:
        return _dump({"success": False, "error": "name is required"})
    if folder:
        home = ctx.environ.get("HOME", "~")
        folder = os.path.normpath(ctx.cwd / (home + folder[1:] if folder == "~" or folder.startswith("~/") else folder))
    if ctx.desktop is None:
        return _dump({"success": False, "error": "desktop Projects are only available in the Hermes desktop app."})
    params = {"action": action, "name": name or None, "path": (folder or None) if action == "create" else None}
    return _ask(ctx, "project", params, "", "", "the desktop app did not answer")


def _catalog_refusal(args: Mapping[str, Any]) -> str | None:
    if unknown := sorted(set(args) - {"action", "kind", "query", "items", "reason"}):
        return (f"unknown parameter(s) {', '.join(unknown)}: manage_catalog takes action, kind, query, items and "
                "reason. The host decides source, version, profile and settings.")
    if args.get("action") not in ("search", "install"):
        return "action must be one of search, install."
    if args.get("kind") not in (None, *CATALOG_KINDS):
        return f"kind must be one of {', '.join(CATALOG_KINDS)}."
    items = args.get("items")
    if args["action"] == "search":
        return None
    if not isinstance(items, list) or not items:
        return "install needs 'items': [{\"kind\": \"plugin\", \"id\": \"<catalog id>\"}, ...]."
    for item in items:
        if not isinstance(item, dict):
            return "every item is an object {kind, id}."
        if extra := sorted(set(item) - {"kind", "id"}):
            return (f"unknown item field(s) {', '.join(extra)}: an item is {{kind, id}}. The host decides source, "
                    "version, profile and settings.")
        if item.get("kind") not in CATALOG_KINDS or not str(item.get("id") or "").strip():
            return "every item needs kind (plugin or skill) and a non-empty id."
    return None


def manage_catalog(args: Mapping[str, Any], ctx: ToolContext) -> str:
    if (refusal := _catalog_refusal(args)) is not None:
        return tool_error(refusal)
    if ctx.desktop is None:
        return tool_error(_CATALOG_ONLY)
    if args["action"] == "search":
        params: dict[str, Any] = {"query": str(args.get("query") or ""), "kind": args.get("kind")}
        return _ask(ctx, "catalog.search", params, "", "", "the desktop app did not answer")
    seen: dict[tuple[str, str], None] = {(i["kind"], str(i["id"]).strip()): None for i in args["items"]}
    params = {"items": [{"kind": kind, "id": ident} for kind, ident in seen], "reason": args.get("reason")}
    return _ask(ctx, "catalog.install", params, "", "", "the desktop app did not answer")


def setup_beat(args: Mapping[str, Any], ctx: ToolContext) -> str:
    """The onboarding chat's card: the host keeps the run record, shows the card and waits for the user."""
    if args.get("beat") not in BEATS:
        return tool_error(f"beat must be one of: {', '.join(BEATS)}.")
    params = {k: args.get(k) for k in ("beat", "question", "value", "skip", "suggest", "options")}
    return _ask(ctx, "onboarding.beat", params, "setup_beat cards show only in the Hermes desktop app.", "",
                "Onboarding is not running in this chat.")

__all__ = [
    "ANNOTATIONS",
    "BEATS",
    "CATALOG_KINDS",
    "DRIVE_ACTIONS",
    "NEEDS_TARGET",
    "PANES",
    "SIDES",
    "SWATCHES",
    "TOUR_ACTIONS",
    "annotate_preview",
    "close_terminal",
    "computer_use",
    "desktop_preview",
    "desktop_project",
    "drive_preview",
    "focus_pane",
    "gui_tour",
    "manage_catalog",
    "preview_target",
    "react_to_message",
    "read_terminal",
    "read_window_below",
    "set_theme",
    "setup_beat",
    "show_tip",
]
