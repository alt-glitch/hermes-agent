"""A surface's slash table: the handler for each command the surface offers, or why it has none.

A handler is a function of a `Call[H]`, where `H` is what it needs from the host: `reply.Host`, which
every surface is, or a capability Protocol over it (`Rewinds`, `Reports`...). Handlers that need the
same capability form a `Group[H]`. A surface builds its table once, from its host type and the
groups it serves. The type checker proves the host has every member each group needs (a group whose
capability the host lacks is an argument-type error), and `Table.build` proves every command the
surface offers is bound, answered by the surface itself before the shared dispatch (`elsewhere`), or
refused with words the user reads. Nothing about the host is looked up while a command runs.

What a surface offers is the registry's (`main`'s `cli_only` / `gateway_only` and
`gateway_config_gate`, `commands.json`).
"""

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from typing import NamedTuple

from hermes.core.i18n import Strings
from hermes.slash.registry import SlashCommand, Surface, registry
from hermes.slash.reply import Call, Host, Reply

type Handler[H: Host] = Callable[[Call[H]], Reply]


class Group[H: Host](NamedTuple):
    """Commands whose handlers need the same host capability `H`, by registry name. A group for a
    poorer host serves a richer one (contravariant; a NamedTuple for the reason `reply.Call` is one)."""

    handlers: Mapping[str, Callable[[Call[H]], Reply]]


@dataclass(frozen=True, slots=True)
class Refused:
    """A command this surface offers but cannot run, and the words that say why: a catalog key given
    `command` (`/name`), or, without a key, `text` with `{command}` in it."""

    key: str | None
    text: str = ""

    def words(self, strings: Strings, command: str) -> str:
        return strings(self.key, command=command) if self.key else self.text.format(command=command)


# The commands whose handlers are still to be written on some surface (W1, `_refs/notes/plans/slash.md`).
# A surface refuses each one it offers and does not bind with these words; the list only shrinks.
NOT_BUILT = Refused(None, "{command} is not in this build of Hermes yet.")
UNBUILT: frozenset[str] = frozenset({
    "save", "retry", "prompt", "undo", "rewind", "handoff", "branch", "worktree", "compress", "rollback", "backup",
    "discard", "pause", "bg", "btw", "agents", "journey", "queue", "goal", "refine", "review", "loop", "plan", "moa",
    "status", "context", "whoami", "config", "model", "personality", "diff", "footer", "mute", "topic", "yolo",
    "approvals", "fast", "skin", "voice", "wake", "tools", "mcp", "pet", "learn", "init", "cron", "curator",
    "kanban", "reload", "browser", "plugins", "palette", "usage", "login", "billing", "copy", "paste",
    "image", "update", "version", "debug", "toolsets", "platforms", "verbose",
})


def offered(surface: Surface) -> tuple[SlashCommand, ...]:
    """The commands *surface* offers: those that run there, and on messaging also the terminal
    commands a config key can open to chats (`gateway_gate`, main's `gateway_config_gate`)."""
    return tuple(command for command in registry().commands if command.runs_on(surface) or (
        surface is Surface.GATEWAY and bool((command.extra or {}).get("gateway_gate"))))


@dataclass(frozen=True, slots=True)
class Table[H: Host]:
    surface: Surface
    handlers: Mapping[str, Callable[[Call[H]], Reply]]
    refused: Mapping[str, Refused]
    elsewhere: frozenset[str]      # answered by the surface before the shared dispatch (a client draws it,
    #                                the chat layer answers it): a group's handler for one is not bound

    def answers(self, name: str) -> bool:
        return name in self.handlers or name in self.refused or name in self.elsewhere


def bind[H: Host](host: type[H]) -> Binding[H]:
    """The first step of a surface's table: its host type, so every group is checked against it."""
    return Binding(host)


@dataclass(frozen=True, slots=True)
class Binding[H: Host]:
    host: type[H]

    def table(self, surface: Surface, *groups: Group[H], refused: Mapping[str, Refused] | None = None,
              elsewhere: Iterable[str] = ()) -> Table[H]:
        """The table for *surface*. Raises ValueError when a name is not a command the surface offers,
        is given twice, or when an offered command is left without an answer."""
        return _build(surface, self.host, groups, refused or {}, frozenset(elsewhere))


def _build[H: Host](surface: Surface, host: type[H], groups: Iterable[Group[H]], refused: Mapping[str, Refused],
                    away: frozenset[str]) -> Table[H]:
    names = {command.name for command in offered(surface)}
    handlers: dict[str, Handler[H]] = {}
    for group in groups:
        for name, handler in group.handlers.items():
            if name in handlers:
                raise ValueError(f"/{name} is bound twice in the {surface} table")
            handlers[name] = handler
    refusals = dict(refused)
    for name in (*handlers, *refusals, *away):
        if registry().resolve(name) is None:
            raise ValueError(f"/{name} is not a registered command")
        if name not in names:
            raise ValueError(f"/{name} is not offered on the {surface} surface")
    if overlap := refusals.keys() & (handlers.keys() | away):
        raise ValueError(f"{sorted(overlap)} have two answers in the {surface} table")
    handlers = {name: handler for name, handler in handlers.items() if name not in away}
    for name in sorted(names & UNBUILT - handlers.keys() - refusals.keys() - away):
        refusals[name] = NOT_BUILT
    if missing := sorted(names - handlers.keys() - refusals.keys() - away):
        raise ValueError(f"the {surface} table ({host.__name__}) leaves {missing} without an answer")
    return Table(surface, handlers, refusals, away)
