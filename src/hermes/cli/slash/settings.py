"""`/busy`, `/verbose`, `/statusbar`, `/timestamps`: how the chat behaves and looks. A choice applies
now through the host's settings and is saved under `display.*` in config.yaml."""

from __future__ import annotations

from hermes.cli.slash.reply import Call, Effect, Line, Reply, Span, Tone

_BUSY = ("queue", "steer", "interrupt")
_VERBOSE = ("off", "new", "all", "verbose")


def _line(text: str, tone: Tone = Tone.PLAIN) -> Line:
    return (Span("  "), Span(text, tone))


def busy(call: Call) -> Reply:
    t = call.host.strings
    arg = call.args.strip().lower()
    usage = _line(t("cli.busy.usage"), Tone.DIM)
    mode = str(call.host.setting("busy_input_mode") or "interrupt")
    if not arg or arg == "status":
        shown = mode if mode in _BUSY else "interrupt"
        return Reply((_line(t("cli.busy.status", mode=mode), Tone.ACCENT),
                      _line(t("cli.busy.enter_while_busy", behavior=t(f"cli.busy.short_{shown}")), Tone.DIM), usage))
    if arg not in _BUSY:
        return Reply((_line(t("cli.shared.unknown_argument", arg=arg), Tone.DIM), usage))
    call.host.set_setting("busy_input_mode", arg)
    return Reply((_line(t("cli.shared.saved_choice", label=t("cli.busy.label"), value=t(f"cli.busy.long_{arg}")),
                        Tone.ACCENT),), Effect.SETTING, "busy_input_mode")


def verbose(call: Call) -> Reply:
    t = call.host.strings
    arg = call.args.strip().lower()
    current = str(call.host.setting("tool_progress") or "all")
    chosen = arg if arg in _VERBOSE else _VERBOSE[(_VERBOSE.index(current) + 1) % 4 if current in _VERBOSE else 0]
    if arg and arg not in _VERBOSE:
        return Reply((_line(t("cli.shared.unknown_argument", arg=arg), Tone.DIM),))
    call.host.set_setting("tool_progress", chosen)
    return Reply((_line(t(f"cli.verbose.mode_{chosen}"), Tone.ACCENT),), Effect.SETTING, "tool_progress")


def statusbar(call: Call) -> Reply:
    shown = not bool(call.host.setting("statusbar_hidden"))
    call.host.set_setting("statusbar_hidden", shown)
    key = "cli.statusbar.hidden" if shown else "cli.statusbar.shown"
    return Reply((_line(call.host.strings(key), Tone.DIM),), Effect.SETTING, "statusbar_hidden")


def timestamps(call: Call) -> Reply:
    t = call.host.strings
    arg = call.args.strip().lower()
    current = bool(call.host.setting("timestamps"))
    if arg in ("", "status"):
        return Reply((_line(t("cli.timestamps.status", state="on" if current else "off")),))
    if arg not in ("on", "off"):
        return Reply((_line(t("cli.shared.unknown_argument", arg=arg), Tone.DIM),))
    call.host.set_setting("timestamps", arg == "on")
    return Reply((_line(t(f"cli.timestamps.{arg}"), Tone.ACCENT),), Effect.SETTING, "timestamps")
