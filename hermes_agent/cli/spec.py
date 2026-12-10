"""The data shapes of the `hermes` command table.

A `CommandSpec` is one command path: its row in the parent's command list, the keywords of its
argparse parser, the `add_argument` calls that build it (in order, the subparsers action at its
position), and what runs it: a new handler named `module:function`, or `LEGACY` (the old
`hermes_cli.main` gets the process). The modules under `hermes_agent.cli.table` hold only these.
"""

from __future__ import annotations

import enum
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import TYPE_CHECKING, Final

if TYPE_CHECKING:
    from collections.abc import Mapping

LEGACY: Final = "legacy"
SUPPRESS: Final = "==SUPPRESS=="  # equal to argparse.SUPPRESS; the builder swaps in argparse's object
_EMPTY: Mapping[str, object] = MappingProxyType({})


class Need(enum.Enum):
    """What a new handler depends on beyond the resolved home, which every new command gets."""

    USER_CONFIG = "config"   # reads config.yaml: a run told to ignore it (HERMES_IGNORE_USER_CONFIG=1) goes legacy


@dataclass(frozen=True, slots=True)
class Home:
    """Help text that names the profile home: `{home}` is filled when the parser is built."""

    template: str


@dataclass(frozen=True, slots=True)
class Type:
    """An argparse `type=` callable named `module:function`. Only a new-tree callable is ever
    imported; calling an old one hands the run to the old code, which owns that conversion."""

    target: str

    @property
    def name(self) -> str:  # argparse names a type in "invalid <name> value"
        return self.target.rpartition(":")[2]


@dataclass(frozen=True, slots=True)
class Arg:
    """One `add_argument` call; `mutex` is 1-based into the node's mutually exclusive groups."""

    flags: tuple[str, ...]
    options: Mapping[str, object] = _EMPTY
    mutex: int = 0


@dataclass(frozen=True, slots=True)
class Sub:
    """The node's `add_subparsers` call."""

    options: Mapping[str, object] = _EMPTY


@dataclass(frozen=True, slots=True)
class CommandSpec:
    """One command path. `help` is its row in the parent's list (None: added without one, so
    unlisted). `parser` holds the ArgumentParser keywords (`formatter` names the formatter class).
    `groups` holds the `required` flag of each mutually exclusive group. `flags` (root only) maps a
    top-level option's dest to the handler that runs when it is set and no command is given."""

    path: tuple[str, ...]
    aliases: tuple[str, ...] = ()
    help: str | Home | None = None
    arguments: tuple[Arg | Sub, ...] = ()
    handler: str = LEGACY
    needs: frozenset[Need] = frozenset()
    parser: Mapping[str, object] = _EMPTY
    groups: tuple[bool, ...] = ()
    defaults: Mapping[str, object] = _EMPTY
    flags: Mapping[str, str] = field(default=_EMPTY)

    @property
    def is_new(self) -> bool:
        return self.handler != LEGACY


@dataclass(frozen=True, slots=True)
class TopRow:
    """A top-level command as the root lists it, without importing its module. `new`: some path
    under it has a new handler, so the entry must look closer before handing it to the old code."""

    name: str
    aliases: tuple[str, ...]
    help: str | None
    module: str
    new: bool = False


_PARSER_KEYS: Final = frozenset({"prog", "usage", "description", "epilog", "formatter", "prefix_chars",
                                 "fromfile_prefix_chars", "argument_default", "conflict_handler",
                                 "add_help", "allow_abbrev", "exit_on_error", "suggest_on_error", "color"})


def C(path: tuple[str, ...], *, arguments: tuple[Arg | Sub, ...] = (), groups: tuple[bool, ...] = (),
      defaults: Mapping[str, object] | None = None, aliases: tuple[str, ...] = (),
      help: str | Home | None = None, handler: str = LEGACY, needs: frozenset[Need] = frozenset(),
      flags: Mapping[str, str] | None = None, **parser: object) -> CommandSpec:
    """A `CommandSpec`, with the ArgumentParser keywords given flat."""
    unknown = set(parser) - _PARSER_KEYS
    if unknown:
        raise TypeError(f"{path}: not ArgumentParser keywords: {sorted(unknown)}")
    return CommandSpec(path, aliases, help, arguments, handler, needs, MappingProxyType(parser), groups,
                       MappingProxyType(defaults or {}), MappingProxyType(flags or {}))


def A(*flags: str, mutex: int = 0, **options: object) -> Arg:
    return Arg(flags, MappingProxyType(options), mutex)


def S(**options: object) -> Sub:
    return Sub(MappingProxyType(options))


H = Home
T = Type
