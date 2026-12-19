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

from collections.abc import Callable, Mapping
from types import MappingProxyType
from typing import Final, LiteralString, NamedTuple, Self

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


class Args:
    """A command path's arguments as one typed value. Each field is `name: Annotated[T, A(...)]` (the
    subcommand slot: `Annotated[str | None, S(dest="name")]`; flags sharing a dest: `Annotated[T, A(...), A(...)]`),
    in the order argparse adds them: the class
    is the declaration, so help, parsing and the handler's type all come from it (uv's clap structs).
    A field's name is argparse's `dest` for its argument. The handler gets `Context[ThisClass]` and reads
    attributes; `parse` builds the value once from argparse's answer.

    Annotations are evaluated only when the path is chosen (`declarations`): a table module that
    declares a class per path pays for the classes, not for their fields, when it is imported."""

    @classmethod
    def declarations(cls) -> tuple[Arg | Sub, ...]:
        found = _DECLARED.get(cls)
        if found is None:
            found = tuple(d for name, kind in _fields(cls).items() for d in _declarations(cls, name, kind))
            _DECLARED[cls] = found
        return found

    @classmethod
    def parse(cls, namespace: object) -> Self:
        """The typed value of argparse's answer (an option argparse left out reads as None)."""
        value = cls.__new__(cls)
        for name in _fields(cls):
            setattr(value, name, getattr(namespace, name, None))
        return value

    @classmethod
    def defaults(cls) -> Self:
        """The value argparse gives when no argument is typed (another path that runs this one's handler
        without its arguments, as bare `hermes sessions` runs the list)."""
        value = cls.__new__(cls)
        for name, kind in _fields(cls).items():
            options = _declarations(cls, name, kind)[0].options
            action = options.get("action")
            default = options.get("default", action == "store_false" if action in ("store_true", "store_false")
                                  else None)
            setattr(value, name, default)
        return value

    def __repr__(self) -> str:
        return f"{type(self).__name__}({', '.join(f'{n}={getattr(self, n)!r}' for n in _fields(type(self)))})"


_DECLARED: dict[type[Args], tuple[Arg | Sub, ...]] = {}


def _fields(cls: type[Args]) -> dict[str, object]:
    from annotationlib import get_annotations

    return get_annotations(cls)


def _declarations(cls: type[Args], name: str, kind: object) -> tuple[Arg | Sub, ...]:
    """The field's arguments: one, or several that store into it (`--restart` and `--no-restart`), in order."""
    metadata = getattr(kind, "__metadata__", ())
    found = tuple(m for m in metadata if isinstance(m, (Arg, Sub)))
    if not found:
        raise TypeError(f"{cls.__name__}.{name}: not Annotated[T, A(...)] or Annotated[T, S(...)]")
    for declared in found:
        if dest_of(declared) != name:
            raise TypeError(f"{cls.__name__}.{name}: argparse names this argument {dest_of(declared)!r}")
    return found


def dest_of(declared: Arg | Sub) -> str | None:
    """The attribute argparse stores an argument under (`dest`, else the first long flag, else the
    first flag, dashes made underscores; a positional's name)."""
    given = declared.options.get("dest")
    if isinstance(given, str) or isinstance(declared, Sub):
        return given if isinstance(given, str) else None
    flags = declared.flags
    if not flags[0].startswith("-"):
        return flags[0]
    long = next((f for f in flags if f.startswith("--")), flags[0])
    return long.lstrip("-").replace("-", "_")


class CommandSpec(NamedTuple):
    """One command path.

    `help`: its row in the parent's list (None: unlisted). `handler`: `module:function`, or None
    when this build does not have the command yet. `parser`: the parser keywords (`formatter`
    names the help layout). `groups`: whether each mutually exclusive group is required.
    `defaults`: values the handler finds in its namespace without a flag. `flags` (root only):
    a root option's dest -> the handler that runs when it is set and no command is given.
    `config_free`: the command runs while `--ignore-user-config`/`--safe-mode` is on (it changes no
    settings); a tuple names the options that, when given, make it change settings after all.
    `migrate_config`: whether to run the profile upgrade before dispatch. A dry run that promises
    to leave the file exactly as found must inspect the existing settings as they are."""

    path: tuple[str, ...]
    aliases: tuple[str, ...] = ()
    help: str | Home | None = None
    declared: tuple[Arg | Sub, ...] | type[Args] = ()
    handler: str | None = None
    parser: Mapping[str, object] = _EMPTY
    groups: tuple[bool, ...] = ()
    defaults: Mapping[str, object] = _EMPTY
    flags: Mapping[str, str] = MappingProxyType({})
    config_free: bool | tuple[str, ...] = False
    migrate_config: bool = True

    @property
    def arguments(self) -> tuple[Arg | Sub, ...]:
        """Its arguments in order (from its `Args` class when it declares one)."""
        declared = self.declared
        return declared if isinstance(declared, tuple) else declared.declarations()

    @property
    def shape(self) -> type[Args] | None:
        """The typed value its handler gets, when it declares one."""
        return None if isinstance(self.declared, tuple) else self.declared


class TopRow(NamedTuple):
    """A top-level command as the root lists it, without importing the module that holds its rows."""

    name: str
    aliases: tuple[str, ...]
    help: str | None
    module: str


_PARSER_KEYS: Final = frozenset({"prog", "usage", "description", "epilog", "formatter", "prefix_chars",
                                 "fromfile_prefix_chars", "argument_default", "conflict_handler",
                                 "add_help", "allow_abbrev", "exit_on_error", "suggest_on_error", "color"})


def handlers(module: LiteralString) -> Callable[[LiteralString], LiteralString]:
    """Name the commands a module serves without loading it during help or completion.

    Keep the full reference on each row for dispatch and for tools that inspect the table.
    Only `entry._call` imports the selected module.
    """
    def bind(name: LiteralString) -> LiteralString:
        return f"{module}:{name}"

    return bind


# A bare command group's help page (`group_help.main`, exit 0) or its usage error (`usage_error`, exit 2).
group_help = handlers('hermes.cli.commands.group_help')


def C(path: tuple[str, ...], *, arguments: tuple[Arg | Sub, ...] | type[Args] = (), groups: tuple[bool, ...] = (),
      defaults: Mapping[str, object] | None = None, aliases: tuple[str, ...] = (),
      help: str | Home | None = None, handler: str | None = None, flags: Mapping[str, str] | None = None,
      config_free: bool | tuple[str, ...] = False, migrate_config: bool = True, **parser: object) -> CommandSpec:
    """A `CommandSpec`, with the parser keywords given flat."""
    unknown = set(parser) - _PARSER_KEYS
    if unknown:
        raise TypeError(f"{path}: not parser keywords: {sorted(unknown)}")
    return CommandSpec(path, aliases, help, arguments, handler, MappingProxyType(parser), groups,
                       MappingProxyType(defaults or {}), MappingProxyType(flags or {}), config_free, migrate_config)


def A(*flags: str, mutex: int = 0, **options: object) -> Arg:
    return Arg(flags, MappingProxyType(options), mutex)


def S(**options: object) -> Sub:
    return Sub(MappingProxyType(options))


H = Home
T = Type
