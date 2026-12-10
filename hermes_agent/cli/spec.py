"""The data shapes of the `hermes` command table.

A `CommandSpec` is one command path: its row in the parent's command list, the keywords of its
argparse parser, the `add_argument` calls that build it (in order, the subparsers action at its
position), and what runs it: a new handler named `module:function`, or `LEGACY` (the old
`hermes_cli.main` gets the process). The modules under `hermes_agent.cli.table` hold only these.

The types are immutable named tuples rather than dataclasses: every `hermes` run, a legacy one
included, imports this module, and decorating seven dataclasses costs more than the scan itself.
"""

from __future__ import annotations

import enum
from collections import namedtuple
from types import MappingProxyType

TYPE_CHECKING = False
if TYPE_CHECKING:
    from collections.abc import Mapping
    from typing import Final

LEGACY: Final = "legacy"
SUPPRESS: Final = "==SUPPRESS=="  # equal to argparse.SUPPRESS; the builder swaps in argparse's object
_EMPTY: Mapping[str, object] = MappingProxyType({})


class Need(enum.Enum):
    """What a new handler depends on beyond the resolved home, which every new command gets."""

    USER_CONFIG = "config"   # reads config.yaml: a run told to ignore it (HERMES_IGNORE_USER_CONFIG=1) goes legacy


class Home(namedtuple("Home", "template")):
    """Help text that names the profile home, filled when the parser is built: `{home}` as the
    old help spelled it for display (`~/...` under the account home), `{home_path}` in full."""

    __slots__ = ()
    template: str


class Type(namedtuple("Type", "target")):
    """An argparse `type=` callable named `module:function`. Only a new-tree or standard-library
    callable is ever imported; calling an old one hands the run to the old code."""

    __slots__ = ()
    target: str

    @property
    def name(self) -> str:  # argparse names a type in "invalid <name> value"
        return self.target.rpartition(":")[2]


class Arg(namedtuple("Arg", "flags options mutex", defaults=(_EMPTY, 0))):
    """One `add_argument` call; `mutex` is 1-based into the node's mutually exclusive groups."""

    __slots__ = ()
    flags: tuple[str, ...]
    options: Mapping[str, object]
    mutex: int


class Sub(namedtuple("Sub", "options", defaults=(_EMPTY,))):
    """The node's `add_subparsers` call."""

    __slots__ = ()
    options: Mapping[str, object]


class CommandSpec(namedtuple("CommandSpec", "path aliases help arguments handler needs parser groups defaults flags",
                             defaults=((), None, (), LEGACY, frozenset(), _EMPTY, (), _EMPTY, _EMPTY))):
    """One command path. `help` is its row in the parent's list (None: added without one, so
    unlisted). `parser` holds the ArgumentParser keywords (`formatter` names the formatter class).
    `groups` holds the `required` flag of each mutually exclusive group. `flags` (root only) maps a
    top-level option's dest to the handler that runs when it is set and no command is given."""

    __slots__ = ()
    path: tuple[str, ...]
    aliases: tuple[str, ...]
    help: str | Home | None
    arguments: tuple[Arg | Sub, ...]
    handler: str
    needs: frozenset[Need]
    parser: Mapping[str, object]
    groups: tuple[bool, ...]
    defaults: Mapping[str, object]
    flags: Mapping[str, str]

    @property
    def is_new(self) -> bool:
        return self.handler != LEGACY


class TopRow(namedtuple("TopRow", "name aliases help module new", defaults=(False,))):
    """A top-level command as the root lists it, without importing its module. `new`: some path
    under it has a new handler, so the entry must look closer before handing it to the old code."""

    __slots__ = ()
    name: str
    aliases: tuple[str, ...]
    help: str | None
    module: str
    new: bool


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
