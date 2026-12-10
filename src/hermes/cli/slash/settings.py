"""`/busy`, `/verbose`, `/statusbar`, `/timestamps`, `/skin`, `/reasoning`: how the chat behaves and
looks. A choice applies now through the host's settings; the ones main keeps across chats are saved
to config.yaml here (`display.busy_input_mode`, `display.timestamps`, `display.skin`,
`display.platforms.cli.show_reasoning`, `display.reasoning_full`). `/verbose` and `/statusbar` last
for the chat only, as in main."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from hermes.cli.slash._config import save
from hermes.cli.slash.dispatch import not_built
from hermes.cli.slash.reply import Call, Effect, Line, Reply, Span, Tone, indent

_BUSY = ("queue", "steer", "interrupt")
_PROGRESS = ("off", "new", "all", "verbose")
_PROGRESS_TONE = {"off": Tone.DIM, "new": Tone.WARN, "all": Tone.OK, "verbose": Tone.OK}
_ON = frozenset({"on", "enable", "true", "1"})
_OFF = frozenset({"off", "disable", "false", "0"})
# main's built-in skins in the order it lists them (the files carry no order).
_SKIN_ORDER = ("default", "ares", "mono", "slate", "daylight", "warm-lightmode", "poseidon", "sisyphus", "charizard")
_EFFORTS = ("minimal", "low", "medium", "high", "xhigh", "max", "ultra")
# /reasoning word -> (setting, value, headline key, follow-up note key)
_REASONING_TOGGLES = {
    **dict.fromkeys(("show", "on"), ("show_reasoning", True, "headline_on", "note_show")),
    **dict.fromkeys(("hide", "off"), ("show_reasoning", False, "headline_off", "")),
    **dict.fromkeys(("full", "all"), ("reasoning_full", True, "headline_full", "note_full")),
    **dict.fromkeys(("clamp", "collapse", "short"), ("reasoning_full", False, "headline_clamped", "")),
}


def _accent(text: str) -> Line:
    return indent(text, Tone.ACCENT)


def _dim(text: str) -> Line:
    return indent(text, Tone.DIM)


def busy(call: Call) -> Reply:
    """What Enter does while a turn runs: queue it, steer it in, or interrupt."""
    t, arg = call.host.strings, call.args.lower()
    usage = _dim(t("cli.commands.busy.usage"))
    if not arg or arg == "status":
        mode = str(call.host.setting("busy_input_mode") or "interrupt")
        shown = mode if mode in _BUSY else "interrupt"
        return Reply((_accent(t("cli.commands.busy.status", mode=mode)),
                      _dim(t("cli.commands.busy.enter_while_busy", behavior=t(f"cli.commands.busy.short_{shown}"))),
                      usage))
    if arg not in _BUSY:
        return Reply((_dim(t("cli.commands.shared.unknown_argument", arg=arg)), usage))
    call.host.set_setting("busy_input_mode", arg)
    label = t("cli.commands.busy.label")
    if save(call.host, ("display", "busy_input_mode"), arg):
        lines = (_accent(t("cli.commands.shared.set_saved", label=label, value=arg)),
                 _dim(t(f"cli.commands.busy.long_{arg}")))
    else:
        lines = (_accent(t("cli.commands.shared.set_session_only", label=label, value=arg)),)
    return Reply(lines, Effect.SETTING, "busy_input_mode")


def verbose(call: Call) -> Reply:
    """Bare: the next tool-progress mode in off -> new -> all -> verbose. A mode name sets it."""
    t = call.host.strings
    word = call.args.split()[0].lower() if call.args else ""
    if word == "focus":
        return not_built("verbose focus")
    if word and word not in _PROGRESS:
        return Reply.indented(t("cli.verbose.usage"))
    if not word:
        current = str(call.host.setting("tool_progress") or "all")
        word = _PROGRESS[((_PROGRESS.index(current) if current in _PROGRESS else 2) + 1) % len(_PROGRESS)]
    call.host.set_setting("tool_progress", word)
    line = (Span(t(f"cli.verbose.label_{word}"), _PROGRESS_TONE[word]), Span(f" — {t(f'cli.verbose.detail_{word}')}"))
    return Reply((line,), Effect.SETTING, "tool_progress")


def statusbar(call: Call) -> Reply:
    """Show or hide the status bar. `/statusbar battery|indicator` set what it shows (not built)."""
    sub = call.args.split()[0].lower() if call.args else ""
    if sub in ("battery", "indicator"):
        return not_built(f"statusbar {sub}")
    hidden = not bool(call.host.setting("statusbar_hidden"))
    call.host.set_setting("statusbar_hidden", hidden)
    key = "cli.display.status_bar_hidden" if hidden else "cli.display.status_bar_visible"
    return Reply.indented(call.host.strings(key), effect=Effect.SETTING, payload="statusbar_hidden")


def timestamps(call: Call) -> Reply:
    """`[HH:MM]` after message labels and in /history: on, off, status; bare toggles."""
    t, arg = call.host.strings, call.args.lower()
    current = bool(call.host.setting("timestamps"))
    label = t("cli.commands.timestamps.label")
    state = {True: t("cli.commands.shared.state_on"), False: t("cli.commands.shared.state_off")}
    if arg in ("status", "?"):
        return Reply(((Span("  "), Span(f"{label}:", Tone.BOLD), Span(f" {state[current]}")),))
    wanted = True if arg in _ON else False if arg in _OFF else (not current) if arg == "" else None
    if wanted is None:
        return Reply.indented(t("cli.commands.shared.usage", usage=t("cli.commands.timestamps.usage")))
    call.host.set_setting("timestamps", wanted)
    if not save(call.host, ("display", "timestamps"), wanted):
        return Reply.indented(t("cli.commands.toggle.save_failed", setting="timestamps"))
    line = (Span(f"  {label}: "), Span(state[wanted], Tone.OK if wanted else Tone.DIM))
    return Reply((line,), Effect.SETTING, "timestamps")


def _skins(call: Call) -> list[tuple[str, str, bool]]:
    """(name, description, from the profile's skins/) for every skin: built-ins first, in main's
    order, then the profile's own whose name no built-in has."""
    from hermes.cli.repl import skins

    names = skins.builtin_names()
    found = [(name, skins.load(name).description, False)
             for name in sorted(names, key=lambda n: (_SKIN_ORDER.index(n) if n in _SKIN_ORDER else 99, n))]
    folder = call.host.home.path / "skins"
    for path in sorted(folder.glob("*.yaml")) if folder.is_dir() else ():
        data = _yaml(path)
        if data is not None:
            name = str(data.get("name", path.stem))
            if all(name != known for known, _, _ in found):
                found.append((name, str(data.get("description", "")), True))
    return found


def _yaml(path: Any) -> Mapping[str, Any] | None:
    from hermes.core.config import yaml

    try:
        data = yaml.parse(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, yaml.YamlError):
        return None
    return data if isinstance(data, Mapping) and data else None


def skin(call: Call) -> Reply:
    """Bare: the current skin and every skin. `/skin <name>`: switch to it and save it."""
    t, wanted = call.host.strings, call.args.lower()
    listed = _skins(call)
    if not wanted:
        current = str(call.host.setting("skin") or "default")
        lines: list[Line] = [(), indent(t("cli.commands.skin.current", name=current)),
                             indent(t("cli.commands.skin.available_header"))]
        lines += [(Span(f"   {' ●' if name == current else '  '} {name}{' (user)' if user else ''} — {text}"),)
                  for name, text, user in listed]
        return Reply((*lines, (), indent(t("cli.commands.skin.usage")),
                      indent(t("cli.commands.skin.custom_hint", dir=_shown_home(call))), ()))
    names = sorted(name for name, _, _ in listed)
    if wanted not in names:
        return Reply.indented(t("cli.commands.skin.unknown", name=wanted),
                              t("cli.commands.skin.available", names=", ".join(names)))
    call.host.set_setting("skin", wanted)
    saved = t("cli.commands.skin.saved_suffix") if save(call.host, ("display", "skin"), wanted) else ""
    return Reply.indented(t("cli.commands.skin.set_to", name=wanted, saved=saved), t("cli.commands.skin.banner_note"),
                          t("cli.commands.skin.colors_updated"), effect=Effect.SETTING, payload="skin")


def _shown_home(call: Call) -> str:
    home, user = call.host.home.path, call.host.environ.get("HOME")
    return "~/" + home.relative_to(user).as_posix() if user and home.is_relative_to(user) else str(home)


def _display(call: Call) -> Mapping[str, Any]:
    display = call.host.config.get("display")
    return display if isinstance(display, Mapping) else {}


def _show_reasoning(call: Call) -> bool:
    live = call.host.setting("show_reasoning")
    if live is not None:
        return bool(live)
    display = _display(call)
    platforms = display.get("platforms")
    cli = platforms.get("cli") if isinstance(platforms, Mapping) else None
    if isinstance(cli, Mapping) and "show_reasoning" in cli:
        return bool(cli["show_reasoning"])
    return bool(display.get("show_reasoning", True))


def reasoning(call: Call) -> Reply:
    """Bare: the effort and whether thinking is shown. `show|hide|full|clamp`: the display toggles.
    Changing the effort (`/reasoning high`) restarts the agent: not built. The effort label is the
    configured level as written; main also names a level the route clamps (`ultra (sends max ...)`)."""
    t, raw = call.host.strings, call.args
    if not raw:
        return _reasoning_status(call)
    words = raw.lower().split()
    arg = " ".join(word for word in words if word not in ("--global", "--session"))
    toggle = _REASONING_TOGGLES.get(arg)
    if toggle is None:
        if arg in (*_EFFORTS, "none", "false", "disabled"):
            return not_built("reasoning <level>")
        return Reply((_dim(t("cli.commands.shared.unknown_argument", arg=arg)),
                      _dim(t("cli.commands.reasoning.valid_levels", levels=", ".join(("none", *_EFFORTS)))),
                      _dim(t("cli.commands.reasoning.valid_display")), _dim(t("cli.commands.reasoning.valid_scope"))))
    name, value, headline_key, note_key = toggle
    call.host.set_setting(name, value)
    headline = t(f"cli.commands.reasoning.{headline_key}")
    path = ("display", "platforms", "cli", "show_reasoning") if name == "show_reasoning" else ("display", name)
    lines = [_accent(t("cli.commands.reasoning.display_saved", headline=headline)) if save(call.host, path, value)
             else _dim(f"  {headline}")]
    if note_key:
        lines.append(_dim(f"  {t(f'cli.commands.reasoning.{note_key}')}"))
    if name == "reasoning_full" and value and not _show_reasoning(call):
        lines.append(_dim(f"  {t('cli.commands.reasoning.display_off_note')}"))
    return Reply(tuple(lines), Effect.SETTING, name)


def _reasoning_status(call: Call) -> Reply:
    t = call.host.strings
    agent = call.host.config.get("agent")
    effort = agent.get("reasoning_effort") if isinstance(agent, Mapping) else None
    word = str(effort).strip().lower() if effort is not None and effort is not True else ""
    if word in ("none", "false", "disabled"):
        level = t("gateway.reasoning.level_disabled")
    elif word in _EFFORTS:
        level = word
    else:
        level = t("gateway.reasoning.level_default")
    full = call.host.setting("reasoning_full")
    full = bool(_display(call).get("reasoning_full", False)) if full is None else bool(full)
    display = t("cli.commands.reasoning.display_on") if _show_reasoning(call) else t(
        "cli.commands.reasoning.display_off")
    state = t("cli.commands.reasoning.full_state_full") if full else t("cli.commands.reasoning.full_state_clamped")
    return Reply((_accent(t("cli.commands.reasoning.effort_line", level=level)),
                  _accent(t("cli.commands.reasoning.display_line", display=display, full=state)),
                  _dim(t("cli.commands.reasoning.usage", levels="|".join(("none", *_EFFORTS))))))
