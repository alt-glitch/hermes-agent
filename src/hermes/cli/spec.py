"""The data shapes of the `hermes` command table.

A `CommandSpec` is one command path: its row in the parent's command list, the keywords of its
parser, its arguments in order (`Arg`, with the subcommand slot `Sub` at its position), and the
handler that runs it, named `module:function` and imported only when that path is chosen. A row
with no handler is a command this build does not have yet: its help page still renders.

The table is the source of truth for help, completion, the argv scan and dispatch. Argument
options are argparse's keywords because argparse renders the help pages users already know, byte
for byte; nothing else about argparse leaks into the rows.

The types are named tuples: a table module builds dozens of rows when it is imported, and a
named tuple is the cheapest immutable record Python has.
"""

from __future__ import annotations

from collections.abc import Mapping
from types import MappingProxyType
from typing import Final, NamedTuple

SUPPRESS: Final = "==SUPPRESS=="  # equal to argparse.SUPPRESS; the builder swaps in argparse's object
_EMPTY: Final[Mapping[str, object]] = MappingProxyType({})


class Home(NamedTuple):
    """Help text that names the profile home, filled when a parser is built: `{home}` as displayed
    (`~/...` under the account home), `{home_path}` in full."""

    template: str


class Type(NamedTuple):
    """An argument's value parser named `module:function` (in `hermes.cli.types` or the standard
    library), imported only when the argument is parsed."""

    target: str

    @property
    def name(self) -> str:  # argparse names a type in "invalid <name> value"
        return self.target.rpartition(":")[2]


class Arg(NamedTuple):
    """One argument; `mutex` is 1-based into the command's mutually exclusive groups."""

    flags: tuple[str, ...]
    options: Mapping[str, object] = _EMPTY
    mutex: int = 0


class Sub(NamedTuple):
    """Where the command's subcommands go among its arguments."""

    options: Mapping[str, object] = _EMPTY


class CommandSpec(NamedTuple):
    """One command path.

    `help`: its row in the parent's list (None: unlisted). `handler`: `module:function`, or None
    when this build does not have the command yet. `parser`: the parser keywords (`formatter`
    names the help layout). `groups`: whether each mutually exclusive group is required.
    `defaults`: values the handler finds in its namespace without a flag. `flags` (root only):
    a root option's dest -> the handler that runs when it is set and no command is given.
    `config_free`: the command runs while `--ignore-user-config`/`--safe-mode` is on (it changes no
    settings); a tuple names the options that, when given, make it change settings after all."""

    path: tuple[str, ...]
    aliases: tuple[str, ...] = ()
    help: str | Home | None = None
    arguments: tuple[Arg | Sub, ...] = ()
    handler: str | None = None
    parser: Mapping[str, object] = _EMPTY
    groups: tuple[bool, ...] = ()
    defaults: Mapping[str, object] = _EMPTY
    flags: Mapping[str, str] = MappingProxyType({})
    config_free: bool | tuple[str, ...] = False


class TopRow(NamedTuple):
    """A top-level command as the root lists it, without importing the module that holds its rows."""

    name: str
    aliases: tuple[str, ...]
    help: str | None
    module: str


_PARSER_KEYS: Final = frozenset({"prog", "usage", "description", "epilog", "formatter", "prefix_chars",
                                 "fromfile_prefix_chars", "argument_default", "conflict_handler",
                                 "add_help", "allow_abbrev", "exit_on_error", "suggest_on_error", "color"})


def C(path: tuple[str, ...], *, arguments: tuple[Arg | Sub, ...] = (), groups: tuple[bool, ...] = (),
      defaults: Mapping[str, object] | None = None, aliases: tuple[str, ...] = (),
      help: str | Home | None = None, handler: str | None = None, flags: Mapping[str, str] | None = None,
      config_free: bool | tuple[str, ...] = False, **parser: object) -> CommandSpec:
    """A `CommandSpec`, with the parser keywords given flat."""
    unknown = set(parser) - _PARSER_KEYS
    if unknown:
        raise TypeError(f"{path}: not parser keywords: {sorted(unknown)}")
    return CommandSpec(path, aliases, help, arguments, handler, MappingProxyType(parser), groups,
                       MappingProxyType(defaults or {}), MappingProxyType(flags or {}), config_free)


def A(*flags: str, mutex: int = 0, **options: object) -> Arg:
    return Arg(flags, MappingProxyType(options), mutex)


def S(**options: object) -> Sub:
    return Sub(MappingProxyType(options))


H = Home
T = Type
