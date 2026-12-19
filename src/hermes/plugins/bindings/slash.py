"""Plugin slash commands (`[[command]]`): their rows for completion and help, and running one.

A plugin command may not take the name or alias of a built-in command (or of another plugin's): the clash is
dropped and reported. `run` answers the text the surface shows; a handler that raises answers the reason.

`CommandCall.ask_choice` on a surface that draws a picker: the command runs once per answer. Each run answers
the questions asked so far from *picked* (in order; "" is a cancel, so the call returns None) and stops at the
first one not answered yet, which `run` returns as a `Question` for the surface to ask. Code before a question
therefore runs again on each answer; only reads belong there, as in `main`'s commands that ask.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from hermes.plugins.runtime.discover import has_any
from hermes.plugins.runtime.shared import shared

if TYPE_CHECKING:
    from hermes_plugin import Choice

    from hermes.core.home import Home
    from hermes.plugins.runtime.host import Plugins


@dataclass(frozen=True, slots=True)
class SlashRow:
    plugin: str
    name: str
    description: str
    args: str
    aliases: tuple[str, ...]


def commands(plugins: Plugins, builtin: frozenset[str] = frozenset()) -> tuple[tuple[SlashRow, ...], list[str]]:
    rows: list[SlashRow] = []
    clashes: list[str] = []
    taken = set(builtin)
    for entry, command in plugins.each_enabled(lambda m: m.commands):
        names = (command.name, *command.aliases)
        if taken & set(names):
            clashes.append(f"{entry.id}: /{command.name} is not offered: a command already has that name")
            continue
        taken.update(names)
        rows.append(SlashRow(entry.id, command.name, command.description, command.args, command.aliases))
    return tuple(rows), clashes


def plugin_commands(home: Home, environ: Mapping[str, str], cwd: Path | None,
                    builtin: frozenset[str]) -> tuple[SlashRow, ...]:
    """The commands the profile's enabled plugins offer, a name a built-in (*builtin*) or another plugin holds
    dropped; a profile with no plugin folder costs one listdir."""
    return commands(shared(home, environ, cwd), builtin)[0] if has_any(home) else ()


@dataclass(frozen=True, slots=True)
class Question:
    """The command's first `ask_choice` the answers so far do not reach."""

    title: str
    choices: tuple[Choice, ...]


class _Unanswered(BaseException):
    """Ends a run at its first unanswered question (a BaseException, so a handler's `except Exception` lets it
    pass; the question is kept before this is raised, so a handler that swallows it still asks)."""


class _Answers:
    def __init__(self, picked: Sequence[str] | None) -> None:
        self.picked = picked
        self.used = 0
        self.question: Question | None = None

    def __call__(self, title: str, choices: Sequence[Choice]) -> str | None:
        if self.picked is None or self.question is not None:   # nothing can ask here, or already asking
            return None
        if self.used < len(self.picked):
            value = self.picked[self.used]
            self.used += 1
            return value if any(value == choice.value for choice in choices) else None
        self.question = Question(title, tuple(choices))
        raise _Unanswered


def run(plugins: Plugins, name: str, args: str, *, session_id: str = "", platform: str = "cli",
        builtin: frozenset[str] = frozenset(), picked: Sequence[str] | None = None) -> str | Question | None:
    """The reply to `/name args`, or None when no enabled plugin owns *name*. *picked*: the answers to the
    command's questions so far, when the surface draws a picker (None: `ask_choice` answers None, as when
    the user cancels); a `Question` is the next one to ask."""
    from hermes_plugin import CommandCall

    from hermes.plugins.runtime.call import Failed

    rows, _ = commands(plugins, builtin)
    row = next((r for r in rows if name == r.name or name in r.aliases), None)
    if row is None:
        return None
    entry = plugins.entry(row.plugin)
    assert entry is not None and entry.manifest is not None
    command = next(c for c in entry.manifest.commands if c.name == row.name)
    answers = _Answers(picked)
    call = CommandCall(name=row.name, args=args, plugin=plugins.activation(row.plugin).handle,
                       session_id=session_id, platform=platform, surface=platform, ask=answers)
    result = plugins.call(row.plugin, command.handler, call, deadline=plugins.hook_timeout)
    if answers.question is not None:
        return answers.question
    if isinstance(result, Failed):
        return f"/{row.name} failed (plugin {row.plugin}): {result.reason}"
    return result if isinstance(result, str) else ""
