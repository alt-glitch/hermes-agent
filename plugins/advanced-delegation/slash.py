"""`/delegation`: show the delegation mode and save a new one (CLI, terminal UI, desktop, chats).

    /delegation                   the saved mode and a picker to change it, then: next session or now;
                                  the listing as text where nothing can ask
    /delegation <mode>            save it as this profile's `delegation.backend`; it applies from the next
                                  session (/new). Modes: default, model_map/models, profile_routes/profiles,
                                  or the number shown
    /delegation <mode> --now      save it AND rebuild this chat's tools at its next message
    /delegation preset [NAME] [--now]   list/pick or select a saved model-route preset

Next session is the default because the mode is part of the chat's cached prompt (the `delegate_task` schema
carries the mode's `option` / `profile` choices); `--now` breaks the prompt cache once.
"""

import re
from collections.abc import Mapping
from typing import Any

from hermes_plugin import Choice, CommandCall, Plugin, PluginError

from . import store
from .routes import configured_options, configured_profiles

ALIASES = {
    "default": "default", "1": "default", "off": "default", "builtin": "default",
    "model_map": "model_map", "2": "model_map", "models": "model_map", "model_routes": "model_map",
    "routes": "model_map", "model": "model_map",
    "profile_routes": "profile_routes", "3": "profile_routes", "profiles": "profile_routes",
    "profile": "profile_routes",
}
USAGE = "/delegation [default | model_map | profile_routes] [--now]"
WHEN = (Choice("next", "Next session (recommended)",
               "Saved now; /new starts a chat that uses it. This chat keeps its prompt cache."),
        Choice("now", "Now (rebuilds this chat's tools)",
               "Saved and applied to this chat: its tools are rebuilt at your next message (one prompt-cache "
               "break)."))


def problem(plugin: Plugin, mode: str) -> str:
    """Why backend *mode* cannot run here ("" when it can)."""
    info = next((b for b in plugin.backends.list("delegation") if b.name == mode), None)
    if info is None:
        return f"Delegation backend '{mode}' is not available: no enabled plugin provides it."
    return "" if info.available else (info.reason or f"Delegation backend '{mode}' is not available.")


def ready(mode: str, view: Mapping[str, Any]) -> list[str]:
    """Names the mode would route to; empty for a mode with nothing configured (`default`: [""])."""
    if mode == "model_map":
        return list(configured_options(store.block(view, mode)))
    if mode == "profile_routes":
        return [name for name, _ in configured_profiles(store.block(view, mode))]
    return [""]


def mode_default(mode: str, view: Mapping[str, Any]) -> str:
    default = store.route_default(view) if mode == "model_map" else store.profile_default(view)
    return default if default in ready(mode, view) else ""


def detail(mode: str, view: Mapping[str, Any]) -> str:
    if mode == "default":
        model = " ".join(str(view.get("model") or "").split()) or "the parent's model"
        return f"subagents use delegation.model: {model}"
    names = ready(mode, view)
    if not names:
        return "nothing set up yet (`hermes delegation config`)"
    default = mode_default(mode, view)
    shown = ", ".join(f"{n} (default)" if n == default else n for n in names)
    noun = "route" if mode == "model_map" else "profile"
    return f"{len(names)} {noun}{'s' * (len(names) != 1)}: {shown}"


def parse(raw: str) -> tuple[str | None, bool, str]:
    """`(mode or None, now?, what was not understood)`."""
    words = raw.split()
    flags = [w for w in words if w.startswith("-")]
    if unknown_flag := next((f for f in flags if f != "--now"), ""):
        return None, False, unknown_flag
    now = "--now" in flags
    rest = " ".join(w for w in words if w not in flags).strip()
    if not rest:
        return None, now, ""
    key = re.sub(r"[\s-]+", "_", rest.lower())
    return ALIASES.get(key), now, ("" if key in ALIASES else rest)


def listing(plugin: Plugin, view: Mapping[str, Any], saved: str) -> str:
    lines = [f"Delegation mode: {store.mode_label(saved)}"]
    if trouble := problem(plugin, saved):
        lines.append(f"⚠ {trouble} Switch to a mode below to fix delegation.")
    for i, mode in enumerate(store.MODES, 1):
        mark = "  ← current" if mode == saved else ""
        lines.append(f"  {i}. {store.MODES[mode]:<15} {detail(mode, view)}{mark}")
    lines.append("Switch: /delegation <mode> saves it for the next session (/new); "
                 "/delegation <mode> --now also applies it to this chat (rebuilds its tools once).")
    return "\n".join(lines)


def delegation(call: CommandCall) -> str:
    plugin = call.plugin
    view = store.section(plugin)
    saved = store.current_mode(view)
    words = (call.args or "").split()
    if words and words[0].lower() == "preset":
        return preset(call, words[1:], view)
    mode, now, unknown = parse(call.args or "")
    if unknown.startswith("-"):
        return f"Unknown option '{unknown}'. Usage: {USAGE}"
    if unknown:
        return f"Unknown delegation mode '{unknown}'. Usage: {USAGE}"
    if mode is None:
        choices = [Choice(m, store.MODES[m] + (" (current)" if m == saved else ""), detail(m, view))
                   for m in store.MODES if ready(m, view)]
        mode = call.ask_choice(f"Delegation mode: {store.mode_label(saved)}. Switch to:", choices)
        if mode is None:
            return listing(plugin, view, saved)
        if not now:
            when = call.ask_choice(f"Use {store.mode_label(mode)} from:", WHEN)
            if when is None:
                return f"Delegation mode unchanged: {store.mode_label(saved)}."
            now = when == "now"
    return switch(call, mode, now, view, saved)


def preset(call: CommandCall, words: list[str], view: Mapping[str, Any]) -> str:
    plugin = call.plugin
    usage = "Usage: /delegation preset [NAME] [--now]"
    flags = [word for word in words if word.startswith("-")]
    names = [word for word in words if not word.startswith("-")]
    if any(flag != "--now" for flag in flags) or len(flags) > 1 or len(names) > 1:
        return f"Invalid preset arguments. {usage}"
    now = bool(flags)
    try:
        saved = store.list_presets(plugin, view)
        active = store.active_preset(plugin, view)
        if not names:
            if not saved:
                return "No model-route presets saved. Create one with `hermes delegation preset save NAME`."
            choices = [Choice(name, name + (" (current)" if name == active else "")) for name in saved]
            name = call.ask_choice("Choose a model-route preset:", choices)
            if name is None:
                return "Model-route presets:\n" + "\n".join(
                    f"  {i}. {item.label}" for i, item in enumerate(choices, 1)) + f"\n{usage}"
            if name not in saved:
                return f"Invalid preset selection. {usage}"
            if not now:
                when = call.ask_choice(f"Use preset {name} from:", WHEN)
                if when is None:
                    return "Preset unchanged."
                if when not in ("now", "next"):
                    return "Invalid timing selection. Preset unchanged."
                now = when == "now"
        else:
            name = names[0]
        if not ready("model_map", store.as_view(store.get_preset(plugin, view, name))):
            return f"Preset {name!r} has no configured model routes; not switched."
        if now and not call.session_id:
            return "Not switched: --now requires a session key."
        if trouble := problem(plugin, "model_map"):
            return f"Not switched: {trouble}"
        store.use_preset(plugin, name, session_id=call.session_id, now=now)
    except (PluginError, OSError) as exc:
        return f"Not switched: {exc}"
    head = f"Preset {name!r} saved"
    if not now:
        return f"{head} for the next session (/new). Add --now to rebuild this chat's tools."
    return f"{head} and applied to this chat: its tools rebuild at the next message (one prompt-cache break)."


def switch(call: CommandCall, mode: str, now: bool, view: Mapping[str, Any], saved: str) -> str:
    if not ready(mode, view):
        return (f"{store.mode_label(mode)} has nothing set up yet, so the agent would have nothing to pick. "
                "Set it up with `hermes delegation config`, then switch.")
    head = f"Delegation mode: {store.mode_label(mode)}"
    if mode == saved and not now:
        return f"{head} is already saved. Add --now to apply it to this chat (rebuilds its tools once)."
    if now and not call.session_id:
        return "Not switched: --now requires a session key."
    try:
        store.set_mode(call.plugin, mode, session_id=call.session_id, now=now)
    except (PluginError, OSError) as exc:  # cannot run here, managed install, bad config
        return f"Not switched: {exc}"
    note = " delegation.model / delegation.provider apply again." if mode == "default" else (
        f" {detail(mode, view).capitalize()}.")
    if now:
        return (f"{head}, saved and applied to this chat: its tools are rebuilt for it at your next message "
                f"(one prompt-cache break).{note}")
    return (f"{head}, saved. It takes effect from the next session (/new); this chat's tools keep the previous "
            f"mode's choices until then (add --now to apply it here, which rebuilds this chat's tools once).{note}")
