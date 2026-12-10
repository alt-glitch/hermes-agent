"""From a typed `/line` to its reply: the registry names the command, the handler table runs it.

Order for a name the registry does not have: a retired name answers what replaced it and runs
nothing; otherwise a unique prefix of a command's name expands to it (the shortest wins a tie, as
completion does); otherwise the unknown-command lines. Handlers are imported only when chosen.
"""

from __future__ import annotations

import importlib
from collections.abc import Callable

from hermes.cli.slash.registry import SlashCommand, registry
from hermes.cli.slash.reply import Call, Host, Reply, Span, Tone

# command name -> "module:function". A command not listed runs on no surface of this build yet.
HANDLERS: dict[str, str] = {
    "help": "hermes.cli.slash.info:help_",
    "quit": "hermes.cli.slash.session:quit_",
    "new": "hermes.cli.slash.session:new",
    "clear": "hermes.cli.slash.session:clear",
    "redraw": "hermes.cli.slash.session:redraw",
    "history": "hermes.cli.slash.session:history",
    "title": "hermes.cli.slash.session:title",
    "retry": "hermes.cli.slash.session:retry",
    "queue": "hermes.cli.slash.session:queue",
    "steer": "hermes.cli.slash.session:steer",
    "stop": "hermes.cli.slash.session:stop",
    "busy": "hermes.cli.slash.settings:busy",
    "verbose": "hermes.cli.slash.settings:verbose",
    "statusbar": "hermes.cli.slash.settings:statusbar",
    "timestamps": "hermes.cli.slash.settings:timestamps",
    "profile": "hermes.cli.slash.info:profile",
    "version": "hermes.cli.slash.info:version",
}


def split(line: str) -> tuple[str, str]:
    """`/name args` -> (`name`, `args`)."""
    word, _, args = line.strip().partition(" ")
    return word.lstrip("/"), args.strip()


def dispatch(line: str, host: Host, *, extra_names: tuple[str, ...] = ()) -> Reply:
    word, args = split(line)
    table = registry()
    command = table.resolve(word)
    if command is None:
        if (replacement := table.replacement(word)) is not None:
            from hermes.cli.slash.registry import normalize

            return Reply.say(host.strings("commands.retired", old=normalize(word), new=replacement))
        expanded = _expand(word, host, extra_names)
        if isinstance(expanded, Reply):
            return expanded
        command = expanded
    if not command.runs_on(host.surface):
        return Reply.say(host.strings("cli.command.messaging_only", command=f"/{word.lower()}"), tone=Tone.ACCENT)
    target = HANDLERS.get(command.name)
    if target is None:
        return Reply.say(f"/{command.name} is not in this build of Hermes yet.", tone=Tone.DIM)
    return _load(target)(Call(command, word, args, host))


def _expand(word: str, host: Host, extra: tuple[str, ...]) -> SlashCommand | Reply:
    table = registry()
    typed = "/" + word.lower()
    known = {f"/{name}" for command in table.commands if command.runs_on(host.surface) for name in command.names}
    known |= {f"/{name}" for name in extra}
    matches = sorted(name for name in known if name.startswith(typed))
    if len(matches) > 1:
        shortest = min(len(name) for name in matches)
        if len([m for m in matches if len(m) == shortest]) == 1:
            matches = [next(m for m in matches if len(m) == shortest)]
    if len(matches) == 1 and matches[0] != typed and (found := table.resolve(matches[0])) is not None:
        return found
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
