"""From a typed `/line` to its reply: the registry names the command, the handler table runs it.

Order for a name the registry does not have: a retired name answers what replaced it and runs
nothing. Quick commands, skill bundles and skill commands have priority over a unique prefix
of a command's name expands to it (an exact name wins, then the shortest, as completion does);
otherwise the unknown-command lines. Handlers are imported only when chosen.
"""

import importlib
from collections.abc import Callable, Mapping

from hermes.slash.registry import SlashCommand, Surface, normalize, registry
from hermes.slash.reply import Call, Confirm, Effect, Host, Reply, Span, Tone

# command name -> ("module:function", host members it needs beyond the base `Host`). A command
# not listed, or whose needs the host lacks, is not in this build on that surface.
type Handlers = Mapping[str, tuple[str, tuple[str, ...]]]

# The handlers every surface shares. A surface passes its own table to `dispatch` to add the commands
# only it can answer (the terminal's `/skin`, the gateway's `/sethome`); a handler is imported only
# when its command runs, and must live in a package the surface may import.
HANDLERS: Handlers = {
    "help": ("hermes.slash.info:help_", ("environ",)),
    "skills": ("hermes.slash.write_approval:review", ("profile_owner",)),
    "memory": ("hermes.slash.write_approval:review", ("profile_owner",)),
    "bundles": ("hermes.slash.skills:list_bundles", ("environ",)),
    "blueprint": ("hermes.slash.automations:blueprint", ("environ",)),
    "suggestions": ("hermes.slash.automations:review", ("environ",)),
    "profile": ("hermes.slash.info:profile", ("environ",)),
    "quit": ("hermes.slash.session:quit_", ()),
    "new": ("hermes.slash.session:new", ()),
    "clear": ("hermes.slash.session:clear", ()),
    "redraw": ("hermes.slash.session:redraw", ()),
    "history": ("hermes.slash.session:history", ()),
    "title": ("hermes.slash.session:title", ()),
    "retry": ("hermes.slash.session:retry", ("rewind", "retry_target")),
    "undo": ("hermes.slash.session:undo", ("rewind",)),
    "resume": ("hermes.slash.session:resume", ()),
    "stop": ("hermes.slash.session:stop", ()),
    "queue": ("hermes.slash.queue:queue", ("queued",)),
    "steer": ("hermes.slash.queue:steer", ()),
    "autoprune": ("hermes.slash.session:autoprune", ("environ",)),
    "busy": ("hermes.slash.settings:busy", ()),
    "status": ("hermes.slash.reports:status", ("facts", "environ")),
    "config": ("hermes.slash.reports:config", ("facts", "environ")),
    "toolsets": ("hermes.slash.reports:toolsets", ("selected_toolsets",)),
    "platforms": ("hermes.slash.reports:platforms", ("platform_homes", "environ")),
    "usage": ("hermes.slash.reports:usage", ("facts",)),
    "context": ("hermes.slash.reports:context", ("context_breakdown",)),
    "verbose": ("hermes.slash.settings:verbose", ()),
    "statusbar": ("hermes.slash.settings:statusbar", ()),
    "timestamps": ("hermes.slash.settings:timestamps", ()),
    "reasoning": ("hermes.slash.settings:reasoning", ()),
}


def split(line: str) -> tuple[str, str]:
    """`/name args` -> (`name`, `args`)."""
    parts = line.strip().split(None, 1)
    word = parts[0] if parts else ""
    return word.lstrip("/"), parts[1].strip() if len(parts) > 1 else ""


def not_built(name: str) -> Reply:
    return Reply.say(f"/{name} is not in this build of Hermes yet.", tone=Tone.DIM)


def dispatch(line: str, host: Host, handlers: Handlers = HANDLERS, *,
             counted: Callable[[str], None] | None = None) -> Reply:
    """*counted* hears what `hermes.slash_command.count` calls the typed command, once (`main`'s
    `slash_command_metric_name`): a registered command's canonical name (an alias counts as its
    command), `plugin` or `skill`, else `unknown` (a retired name, a prefix, a typo)."""
    word, args = split(line)
    table = registry()
    command = table.resolve(word)
    count = counted or _uncounted
    if command is not None:
        count(command.name)
    else:
        if (replacement := table.replacement(word)) is not None:
            count("unknown")
            return Reply.say(host.strings("commands.retired", old=normalize(word), new=replacement))
        if (answered := _plugin_command(word, args, host)) is not None:
            count("plugin")
            return answered
        found = _unregistered(word, args, host)
        count("skill" if isinstance(found, Reply) and found.effect is Effect.SKILL else "unknown")
        if isinstance(found, Reply):
            return found
        command = found
    review = host.surface is Surface.GATEWAY and (command.extra or {}).get("gateway_gate") == "skills.write_approval"
    if not command.runs_on(host.surface) and not review:
        return Reply.say(host.strings("cli.command.messaging_only", command=f"/{word.lower()}"), tone=Tone.ACCENT)
    target, needs = handlers.get(command.name, ("", ()))
    if not target or not all(hasattr(host, need) for need in needs):
        return not_built(command.name)
    return _load(target)(Call(command, word, args, host))


def _uncounted(_name: str) -> None:
    return None


def answer(confirm: Confirm, raw: str | None, host: Host, handlers: Handlers = HANDLERS) -> Reply:
    """What a confirmation's answer does: a cancel or an answer nobody chose runs nothing; "always"
    saves `approvals.<setting>: false` first; "once" and "always" then run `confirm.then`."""
    t, command = host.strings, confirm.command
    if raw is None or not raw.strip():
        return Reply.say(t("cli.modal.cancelled_no_input", command=command))
    choice = confirm_choice(confirm, raw)
    if choice is None:
        return Reply.say(t("cli.modal.unrecognized_choice", raw=raw.strip(), command=command))
    if choice == "cancel":
        return Reply.say(t("cli.modal.cancelled", command=command, unchanged=t("cli.modal.conversation_unchanged")))
    before = Reply()
    if choice == "always":
        from hermes.slash.config import save

        if save(host, ("approvals", confirm.setting), False):
            before = Reply.say(t("cli.modal.destructive_always_msg"), t("cli.modal.re_enable_hint",
                                                                         setting=confirm.setting))
        else:
            before = Reply.say(t("cli.modal.persist_failed_proceeding"))
    return before.then(dispatch(confirm.then, host, handlers))


def confirm_choice(confirm: Confirm, raw: str) -> str | None:
    """The choice key a typed answer names (`1`, `yes`, `always`, `nevermind`...), or None when it names
    none of *confirm*'s choices: a surface with a highlighted row then takes that row, as main does."""
    typed = raw.strip().lower()
    keys = {choice.key for choice in confirm.choices}
    word = _CONFIRM_WORDS.get(typed)
    return word if word in keys else typed if typed in keys else None


# What a typed answer means, besides the choice keys themselves (main's slash-confirm aliases).
_CONFIRM_WORDS = {"1": "once", "once": "once", "approve": "once", "yes": "once", "y": "once", "ok": "once",
                  "2": "always", "always": "always", "remember": "always",
                  "3": "cancel", "cancel": "cancel", "nevermind": "cancel", "no": "cancel", "n": "cancel"}


def _plugin_command(word: str, args: str, host: Host) -> Reply | None:
    """An enabled plugin's `/command` (`hermes.plugins`); None when no plugin owns *word*. A profile with no
    plugin folder costs one listdir."""
    from hermes.plugins import has_any

    if not has_any(host.home):
        return None
    from hermes.plugins.bindings.slash import run
    from hermes.plugins.runtime.shared import shared

    builtin = frozenset(name for command in registry().commands for name in command.names)
    text = run(shared(host.home, host.environ, host.cwd), word.lower(), args, session_id=host.session_id or "",
               platform=str(host.surface), builtin=builtin)
    return None if text is None else Reply.say(text)


def _unregistered(word: str, args: str, host: Host) -> SlashCommand | Reply:
    """A skill or bundle command, else the command a unique prefix names, else why nothing ran."""
    typed = "/" + normalize(word)
    quick = host.config.get("quick_commands")
    if isinstance(quick, Mapping) and (word in quick or word.lower() in quick):
        return not_built(word)  # a quick command from config.yaml (exec or alias)
    extra: set[str] = set()
    if hasattr(host, "environ"):
        from hermes.slash import skills as _skills

        bundles = _skills.bundle_commands(host.home.path, host.environ)
        skills = _skills.skill_commands(host)
        if typed in bundles or typed in skills:
            return Reply(effect=Effect.SKILL, payload=f"{typed} {args}".rstrip())
        extra = set(bundles) | set(skills)
    return _expand(typed, args, host, extra)


def _expand(typed: str, args: str, host: Host, extra: set[str]) -> SlashCommand | Reply:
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
        return Reply(effect=Effect.SKILL, payload=f"{matches[0]} {args}".rstrip())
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
