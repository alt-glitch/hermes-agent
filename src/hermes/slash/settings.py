"""`/busy`, `/verbose`, `/statusbar`, `/timestamps`, `/reasoning`: how the chat behaves and
looks. A choice applies now through the host's settings; the ones main keeps across chats are saved
to config.yaml here (`display.busy_input_mode`, `display.timestamps`,
`display.platforms.cli.show_reasoning`, `display.reasoning_full`). `/verbose` and `/statusbar` last
for the chat only, as in main."""

from collections.abc import Mapping
from typing import Any, Protocol

from hermes.agent.prompt import personality
from hermes.core.config.store import Config
from hermes.core.config.views import ApprovalsSection, DisplayRuntimeFooterSection
from hermes.slash.config import current, save
from hermes.slash.dispatch import not_built
from hermes.slash.reply import Call, Effect, Host, Line, Reply, Span, Tone, indent
from hermes.tools.approval import parse_mode

_BUSY = ("queue", "steer", "interrupt")
_PROGRESS = ("off", "new", "all", "verbose")
_PROGRESS_TONE = {"off": Tone.DIM, "new": Tone.WARN, "all": Tone.OK, "verbose": Tone.OK}
_ON = frozenset({"on", "enable", "true", "1"})
_OFF = frozenset({"off", "disable", "false", "0"})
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


def busy(call: Call[Host]) -> Reply:
    """What Enter does while a turn runs: queue it, steer it in, or interrupt. main's REPL, attached to
    its gateway, answers /busy through the gateway's own handler, so the words are the gateway's
    (`gateway.busy.*`, markdown as written), each line indented."""
    t, arg = call.host.strings, call.args.lower()
    if not arg or arg == "status":
        mode = str(call.host.setting("busy_input_mode") or "interrupt")
        shown = mode if mode in _BUSY else "interrupt"
        return _lines(t("gateway.busy.status", mode=mode, behavior=t(f"gateway.busy.behavior_{shown}_short")))
    if arg not in _BUSY:
        return _lines(t("gateway.busy.unknown_mode", arg=arg))
    if not save(call.host, ("display", "busy_input_mode"), arg):
        return _lines(t("gateway.busy.save_failed"))
    call.host.set_setting("busy_input_mode", arg)
    reply = _lines(t("gateway.busy.set", mode=arg, behavior=t(f"gateway.busy.behavior_{arg}_long")))
    return Reply(reply.lines, Effect.SETTING, "busy_input_mode")


def busy_app(call: Call[Host]) -> Reply:
    """What Enter does while a turn runs: queue it, steer it in, or interrupt (`main`'s CLI
    `_handle_busy_command`, which its terminal UI prints from its slash worker; its REPL, attached to the
    gateway, answers in the gateway's words: `busy`). The mode is the one
    saved in config.yaml (`display.busy_input_mode`) unless this surface holds a newer one. Unset, the
    terminal UI queues and every other surface interrupts (`main`'s `session_busy_mode`, from its Ink
    TUI_BUSY_DEFAULT: a full-screen composer writes the next prompt while the agent streams)."""
    t, arg = call.host.strings, call.args.strip().lower()
    usage = _dim(t("cli.commands.busy.usage"))
    if not arg or arg == "status":
        fallback = "queue" if call.host.setting("platform") == "tui" else "interrupt"
        mode = str(call.host.setting("busy_input_mode") or current(call.host, ("display", "busy_input_mode"), "")
                   or fallback)
        shown = mode if mode in _BUSY else fallback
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


def _lines(text: str) -> Reply:
    return Reply(tuple(indent(line) for line in text.splitlines()))


def verbose(call: Call[Host]) -> Reply:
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


def statusbar(call: Call[Host]) -> Reply:
    """Show or hide the status bar. `/statusbar battery|indicator` set what it shows (not built)."""
    sub = call.args.split()[0].lower() if call.args else ""
    if sub in ("battery", "indicator"):
        return not_built(f"statusbar {sub}")
    hidden = not bool(call.host.setting("statusbar_hidden"))
    call.host.set_setting("statusbar_hidden", hidden)
    key = "cli.display.status_bar_hidden" if hidden else "cli.display.status_bar_visible"
    return Reply.indented(call.host.strings(key), effect=Effect.SETTING, payload="statusbar_hidden")


def timestamps(call: Call[Host]) -> Reply:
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


def footer(call: Call[Host]) -> Reply:
    """`/footer [on|off|status]`: the runtime footer chats show under a reply (`display.runtime_footer.enabled`),
    as `main`'s classic CLI toggles it (its terminal UI ran the CLI's handler); status names its fields."""
    t, arg = call.host.strings, call.args.lower()
    section = DisplayRuntimeFooterSection.of(call.host.config)
    current = bool(section.enabled)
    label = t("cli.commands.footer.label")
    state = {True: t("cli.commands.shared.state_on"), False: t("cli.commands.shared.state_off")}
    if arg in ("status", "?"):
        fields = ", ".join(str(field) for field in section.fields or ("model", "context_pct", "cwd"))
        return Reply(((Span("  "), Span(f"{label}:", Tone.BOLD), Span(f" {state[current]}")),
                      (Span(f"  {t('cli.commands.footer.fields', fields=fields)}"),)))
    wanted = True if arg in _ON else False if arg in _OFF else (not current) if arg == "" else None
    if wanted is None:
        return Reply.indented(t("cli.commands.shared.usage", usage=t("cli.commands.footer.usage")))
    if not save(call.host, ("display", "runtime_footer", "enabled"), wanted):
        return Reply.indented(t("cli.commands.toggle.save_failed", setting="runtime_footer"))
    return Reply(((Span(f"  {label}: "), Span(state[wanted], Tone.OK if wanted else Tone.DIM)),))


def _display(call: Call[Host]) -> Mapping[str, Any]:
    display = call.host.config.get("display")
    return display if isinstance(display, Mapping) else {}


def _show_reasoning(call: Call[Host]) -> bool:
    live = call.host.setting("show_reasoning")
    if live is not None:
        return bool(live)
    display = _display(call)
    platforms = display.get("platforms")
    cli = platforms.get("cli") if isinstance(platforms, Mapping) else None
    if isinstance(cli, Mapping) and "show_reasoning" in cli:
        return bool(cli["show_reasoning"])
    return bool(display.get("show_reasoning", True))


def reasoning(call: Call[Host]) -> Reply:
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


def _reasoning_status(call: Call[Host]) -> Reply:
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


# --- /approvals -------------------------------------------------------------------------------------

_APPROVAL_MODES = ("manual", "smart", "off")


def _approval_mode(host: Host) -> str:
    """The mode the terminal guard enforces now: config.yaml as it is, else the profile's effective value."""
    return parse_mode(current(host, ("approvals", "mode"), ApprovalsSection.of(host.config).mode or "manual"))


def _approvals(host: Host, requested: str) -> str:
    """`/approvals [manual|smart|off]`: show or save the profile's dangerous-command approval mode, in
    `main`'s words (`hermes_cli/approval_mode.run_approval_mode_command`). The running conversation
    keeps its prompt and tools: the guard reads the mode at each check."""
    requested = requested.strip().lower()
    before = _approval_mode(host)
    if not requested:
        return f"Approval mode: {before} (persistent profile setting)."
    if requested not in _APPROVAL_MODES:
        return "Usage: /approvals [manual|smart|off]"
    if not save(host, ("approvals", "mode"), requested):
        return "Failed to save approval mode: config.yaml could not be written."
    after = _approval_mode(host)
    if after != requested:
        return f"Approval mode remains {after}; the requested value did not become effective."
    return f"Approval mode: {after} (persistent profile setting)."


def approvals(call: Call[Host]) -> Reply:
    """In a terminal: the line indented, as `main`'s CLI prints it."""
    return Reply.indented(_approvals(call.host, call.args))


class ChatHost(Host, Protocol):
    """A chat whose sender may or may not change the profile's security settings (`main`'s gateway
    re-checks the admin list at each side-effect boundary, `slash_access`)."""

    @property
    def admin(self) -> bool: ...


def approvals_chat(call: Call[ChatHost]) -> Reply:
    """`/approvals` in a chat: a change by someone not on the admin list is refused."""
    if call.args.strip() and not call.host.admin:
        return Reply.say(call.host.strings("gateway.approvals.admin_only"))
    return Reply.say(_approvals(call.host, call.args))


# --- /yolo ------------------------------------------------------------------------------------------

class Bypasses(Host, Protocol):
    def toggle_yolo(self) -> bool | None:
        """Turn this conversation's approval bypass the other way; its new state, None without a
        conversation. For the conversation only: nothing is saved. Raises ValueError when it may not
        change (a cron run)."""
        ...


def yolo_app(call: Call[Bypasses]) -> Reply:
    """`/yolo` in the terminal UI and the desktop: `main`'s terminal UI toggles the session's bypass
    (`config.set yolo`) and says "yolo on" / "yolo off"."""
    try:
        state = call.host.toggle_yolo()
    except ValueError as error:
        return Reply.say(str(error), tone=Tone.ERROR)
    if state is None:
        return Reply.say("no active session for /yolo", tone=Tone.ERROR)
    return Reply.say("yolo on" if state else "yolo off")


class ChatBypass(Host, Protocol):
    """A chat's `/yolo`: its bypass, who may turn it on, and whether anyone else shares its conversation."""

    admin: bool

    def chat_yolo(self) -> bool:
        """The bypass is on for this chat (stored on its route, or on in its open conversation)."""
        ...

    def set_chat_yolo(self, on: bool) -> None:
        """Turn the bypass *on* or off: kept across a restart, and on the open conversation now."""
        ...

    def single_principal(self) -> bool:
        """The chat's conversation is its sender's alone."""
        ...


def yolo_chat(call: Call[ChatBypass]) -> Reply:
    """`/yolo` in a chat (`main`'s gateway `_handle_yolo_command`): the bypass the other way, for this chat. Only
    turning it on is checked, against the gateway's admins (a non-admin may have been allowed the command) and a
    shared chat (every member would inherit it); off is the safe direction and always goes."""
    host, t = call.host, call.host.strings
    enable = not host.chat_yolo()
    if enable and not host.admin:
        return Reply.say(t("gateway.yolo.admin_only"))
    if enable and not host.single_principal():
        return Reply.say(t("gateway.yolo.shared_refused"))
    host.set_chat_yolo(enable)
    return Reply.say(t("gateway.yolo.enabled" if enable else "gateway.yolo.disabled"))


# --- /personality -----------------------------------------------------------------------------------

class Personas(Host, Protocol):
    def use_personality(self, name: str) -> None:
        """Apply personality *name* ("" for none) to the open conversation from its next request."""
        ...


def _preview(definition: object, width: int = 50) -> str:
    """`main`'s `describe_personality`: a description, else the prompt, on one line, cut at *width*."""
    text = (definition.get("description") or str(definition.get("system_prompt", ""))
            if isinstance(definition, Mapping) else str(definition))
    text = text.strip().replace("\n", " ")
    return text[:width] + ("..." if len(text) > width else "")


def personality_chat(call: Call[Personas]) -> Reply:
    """`/personality [name]` in a chat (`main`'s gateway `_handle_personality_command`): bare, the list
    with the active one marked; a name (or none) is saved as `display.personality` and used from the
    next message."""
    t, host, wanted = call.host.strings, call.host, call.args.strip()
    config = Config(dict(host.config))
    known = personality.available(config)
    if not wanted:
        active = personality.canonical(current(host, ("display", "personality"), ""))
        lines = [t("gateway.personality.header"), t("gateway.personality.none_option")]
        lines += [t("gateway.personality.item", name=f"{name}{' ✓' if name == active else ''}", preview=_preview(text))
                  for name, text in known.items()]
        return Reply.say(*"\n".join([*lines, t("gateway.personality.usage")]).splitlines())
    try:
        name, _prompt = personality.resolve(wanted, config)
    except personality.UnknownPersonality:
        names = "`none`, " + ", ".join(f"`{n}`" for n in known)
        return Reply.say(*t("gateway.personality.unknown", name=wanted.lower(), available=names).splitlines())
    if not save(host, ("display", "personality"), name):
        return Reply.say(t("gateway.personality.save_failed", error=t("gateway.personality.err_config_write")))
    host.use_personality(name)
    words = t("gateway.personality.set_to", name=name) if name else t("gateway.personality.cleared")
    return Reply.say(*words.splitlines())


def personality_app(call: Call[Personas]) -> Reply:
    """`/personality [name]` in the terminal UI and the desktop: bare, the list as `main`'s terminal UI
    shows it (its CLI's table, through the slash worker); a name saves `display.personality`, applies it
    to the open conversation and answers `personality: <name>` (`config.set personality`, ui-tui)."""
    t, host, wanted = call.host.strings, call.host, call.args.strip()
    config = Config(dict(host.config))
    known = personality.available(config)
    if not wanted:
        active = personality.canonical(current(host, ("display", "personality"), ""))
        border = "+" + "-" * 50 + "+"
        lines = ["", border, "|" + t("cli.commands.personality.title").center(50) + "|", border, "",
                 f" {' *' if not active else '  '}{'none':<12} - {t('cli.commands.personality.none_option')}"]
        lines += [f" {' *' if name == active else '  '}{name:<12} - {_preview(text)}" for name, text in known.items()]
        return Reply.say(*lines, "", f"  {t('cli.commands.personality.usage')}")
    try:
        name, _prompt = personality.resolve(wanted, config)
    except personality.UnknownPersonality as error:
        return Reply.say(*str(error).splitlines(), tone=Tone.ERROR)
    if not save(host, ("display", "personality"), name):
        return Reply.say("Failed to save personality: config.yaml could not be written.", tone=Tone.ERROR)
    host.use_personality(name)
    return Reply.say(f"personality: {wanted}")   # main echoes the value as typed
