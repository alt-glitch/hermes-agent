"""From a typed `/line` to its reply: the registry names the command, the handler table runs it.

Order for a name the registry does not have: a retired name answers what replaced it and runs
nothing; a quick command, skill bundle or skill command (not in this build yet) says so; otherwise a unique prefix
of a command's name expands to it (an exact name wins, then the shortest, as completion does);
otherwise the unknown-command lines. Handlers are imported only when chosen.
"""

from __future__ import annotations

import importlib
from collections.abc import Callable, Mapping

from hermes.cli.slash.registry import SlashCommand, normalize, registry
from hermes.cli.slash.reply import Call, Confirm, Host, Reply, Span, Tone

# command name -> ("module:function", host members it needs beyond the base `Host`). A command
# not listed, or whose needs the host lacks, is not in this build on that surface.
HANDLERS: dict[str, tuple[str, tuple[str, ...]]] = {
    "help": ("hermes.cli.slash.info:help_", ("environ",)),
    "profile": ("hermes.cli.slash.info:profile", ("environ",)),
    "version": ("hermes.cli.slash.info:version", ("environ",)),
    "quit": ("hermes.cli.slash.session:quit_", ()),
    "new": ("hermes.cli.slash.session:new", ()),
    "clear": ("hermes.cli.slash.session:clear", ()),
    "redraw": ("hermes.cli.slash.session:redraw", ()),
    "history": ("hermes.cli.slash.session:history", ()),
    "title": ("hermes.cli.slash.session:title", ()),
    "retry": ("hermes.cli.slash.session:retry", ()),
    "undo": ("hermes.cli.slash.session:undo", ()),
    "resume": ("hermes.cli.slash.session:resume", ()),
    "stop": ("hermes.cli.slash.session:stop", ()),
    "queue": ("hermes.cli.slash.queue:queue", ("queued",)),
    "steer": ("hermes.cli.slash.queue:steer", ()),
    "busy": ("hermes.cli.slash.settings:busy", ()),
    "verbose": ("hermes.cli.slash.settings:verbose", ()),
    "statusbar": ("hermes.cli.slash.settings:statusbar", ()),
    "timestamps": ("hermes.cli.slash.settings:timestamps", ()),
    "skin": ("hermes.cli.slash.settings:skin", ("environ",)),
    "reasoning": ("hermes.cli.slash.settings:reasoning", ()),
}


def split(line: str) -> tuple[str, str]:
    """`/name args` -> (`name`, `args`)."""
    parts = line.strip().split(None, 1)
    word = parts[0] if parts else ""
    return word.lstrip("/"), parts[1].strip() if len(parts) > 1 else ""


def not_built(name: str) -> Reply:
    return Reply.say(f"/{name} is not in this build of Hermes yet.", tone=Tone.DIM)


def dispatch(line: str, host: Host) -> Reply:
    word, args = split(line)
    table = registry()
    command = table.resolve(word)
    if command is None:
        if (replacement := table.replacement(word)) is not None:
            return Reply.say(host.strings("commands.retired", old=normalize(word), new=replacement))
        if (answered := _plugin_command(word, args, host)) is not None:
            return answered
        found = _unregistered(word, host)
        if isinstance(found, Reply):
            return found
        command = found
    if not command.runs_on(host.surface):
        return Reply.say(host.strings("cli.command.messaging_only", command=f"/{word.lower()}"), tone=Tone.ACCENT)
    target, needs = HANDLERS.get(command.name, ("", ()))
    if not target or not all(hasattr(host, need) for need in needs):
        return not_built(command.name)
    return _load(target)(Call(command, word, args, host))


def answer(confirm: Confirm, raw: str | None, host: Host) -> Reply:
    """What a confirmation's answer does: a cancel or an answer nobody chose runs nothing; "always"
    saves `approvals.<setting>: false` first; "once" and "always" then run `confirm.then`."""
    t, command = host.strings, confirm.command
    if raw is None or not raw.strip():
        return Reply.say(t("cli.modal.cancelled_no_input", command=command))
    typed = raw.strip().lower()
    keys = {choice.key for choice in confirm.choices}
    choice = _CONFIRM_WORDS.get(typed) if _CONFIRM_WORDS.get(typed) in keys else typed if typed in keys else None
    if choice is None:
        return Reply.say(t("cli.modal.unrecognized_choice", raw=raw.strip(), command=command))
    if choice == "cancel":
        return Reply.say(t("cli.modal.cancelled", command=command, unchanged=t("cli.modal.conversation_unchanged")))
    before = Reply()
    if choice == "always":
        from hermes.cli.slash._config import save

        if save(host, ("approvals", confirm.setting), False):
            before = Reply.say(t("cli.modal.destructive_always_msg"), t("cli.modal.re_enable_hint",
                                                                         setting=confirm.setting))
        else:
            before = Reply.say(t("cli.modal.persist_failed_proceeding"))
    return before.then(dispatch(confirm.then, host))


# What a typed answer means, besides the choice keys themselves (main's numbered modal rows).
_CONFIRM_WORDS = {"1": "once", "o": "once", "y": "once", "yes": "once", "2": "always", "a": "always",
                  "3": "cancel", "c": "cancel", "n": "cancel", "no": "cancel"}


def _plugin_command(word: str, args: str, host: Host) -> Reply | None:
    """An enabled plugin's `/command` (`hermes.plugins`); None when no plugin owns *word*. A profile with no
    plugin folder costs one listdir."""
    from hermes.plugins import has_any

    if not has_any(host.home):
        return None
    from hermes.plugins._bind_slash import run
    from hermes.plugins._shared import shared

    builtin = frozenset(name for command in registry().commands for name in command.names)
    text = run(shared(host.home, host.environ, host.cwd), word.lower(), args, session_id=host.session_id or "",
               platform=str(host.surface), builtin=builtin)
    return None if text is None else Reply.say(text)


def _unregistered(word: str, host: Host) -> SlashCommand | Reply:
    """A skill or bundle command, else the command a unique prefix names, else why nothing ran."""
    typed = "/" + word.lower()
    quick = host.config.get("quick_commands")
    if isinstance(quick, Mapping) and (word in quick or word.lower() in quick):
        return not_built(word)  # a quick command from config.yaml (exec or alias)
    extra: set[str] = set()
    if hasattr(host, "environ"):
        from hermes.cli.slash import _skills

        bundles = _skills.bundles(host.home.path)
        skills = _skills.skill_commands(host)
        if typed in bundles or typed in skills:
            return not_built(word.lower())
        extra = set(bundles) | set(skills)
    return _expand(typed, host, extra)


def _expand(typed: str, host: Host, extra: set[str]) -> SlashCommand | Reply:
    table = registry()
    known = {f"/{name}" for command in table.commands if command.runs_on(host.surface)
             for name in command.names} | extra
    matches = sorted(name for name in known if name.startswith(typed))
    if len(matches) > 1:
        shortest = [m for m in matches if len(m) == min(len(x) for x in matches)]
        if typed in matches:
            matches = [typed]
        elif len(shortest) == 1:
            matches = shortest
    if len(matches) == 1 and matches[0] != typed:
        if (found := table.resolve(matches[0])) is not None:
            return found
        return not_built(matches[0].lstrip("/"))  # a skill or bundle command
    t = host.strings
    if len(matches) > 1:
        return Reply(((Span(t("cli.command.ambiguous", command=typed), Tone.ACCENT),),
                      (Span(t("cli.command.did_you_mean_many", candidates=", ".join(matches)), Tone.DIM),)))
    import difflib

    close = difflib.get_close_matches(typed, sorted(known), n=1, cutoff=0.6)
    hint = " " + t("cli.command.did_you_mean_one", suggestion=close[0]) if close else ""
    return Reply(((Span(t("cli.command.unknown_nothing_sent", command=typed, hint=hint), Tone.ERROR),),
                  (Span(t("cli.command.type_help"), Tone.DIM),)))


def _load(target: str) -> Callable[[Call], Reply]:
    module, _, function = target.partition(":")
    return getattr(importlib.import_module(module), function)
