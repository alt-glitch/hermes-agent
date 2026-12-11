"""Plugin slash commands (`[[command]]`): their rows for completion and help, and running one.

A plugin command may not take the name or alias of a built-in command (or of another plugin's): the clash is
dropped and reported. `run` answers the text the surface shows; a handler that raises answers the reason.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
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


def run(plugins: Plugins, name: str, args: str, *, session_id: str = "", platform: str = "cli",
        builtin: frozenset[str] = frozenset()) -> str | None:
    """The reply to `/name args`, or None when no enabled plugin owns *name*."""
    from hermes_plugin import CommandCall

    from hermes.plugins.runtime.call import Failed

    rows, _ = commands(plugins, builtin)
    row = next((r for r in rows if name == r.name or name in r.aliases), None)
    if row is None:
        return None
    entry = plugins.entry(row.plugin)
    assert entry is not None and entry.manifest is not None
    command = next(c for c in entry.manifest.commands if c.name == row.name)
    call = CommandCall(name=row.name, args=args, plugin=plugins.activation(row.plugin).handle,
                       session_id=session_id, platform=platform)
    result = plugins.call(row.plugin, command.handler, call, deadline=plugins.hook_timeout)
    if isinstance(result, Failed):
        return f"/{row.name} failed (plugin {row.plugin}): {result.reason}"
    return result if isinstance(result, str) else ""
