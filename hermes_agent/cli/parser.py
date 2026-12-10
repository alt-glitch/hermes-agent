"""argparse for the selected command path only, built from the command table.

`parse()` builds the root parser; its subparser map holds a placeholder per command, and a
child's parser (with its own placeholders) is built only when argparse routes to it. The root
help page lists the commands from the top-level rows, so it imports no command's table module.

argparse stays the authority on what argv means, so every help page, wrap and abbreviation
matches the old tree, which used the same argparse. Where the old tree would print an error,
this raises `Handoff` instead and prints nothing: the old code then runs the same argv and
prints its own message (its parsers word some errors differently from stock argparse).
"""

from __future__ import annotations

import argparse
import importlib
import sys
from hermes_agent.cli import table
from hermes_agent.cli.spec import SUPPRESS, Arg, CommandSpec, Home, TopRow, Type

TYPE_CHECKING = False
if TYPE_CHECKING:
    from collections.abc import Callable, Iterator, Mapping
    from typing import Any, NoReturn

Path = tuple[str, ...]
FORMATTERS: dict[object, type[argparse.HelpFormatter]] = {
    None: argparse.HelpFormatter,
    "raw_description": argparse.RawDescriptionHelpFormatter,
    "raw_text": argparse.RawTextHelpFormatter,
}
NEW_TREE = ("hermes_agent.", "hermes_core.")


class Handoff(Exception):
    """The old code must run this argv: argparse would report an error, or a value needs a
    conversion only the old tree has."""


class Finished(Exception):
    """argparse ended the run itself (it printed help); `status` is the exit code."""

    def __init__(self, status: int) -> None:
        super().__init__(status)
        self.status = status


class _NoValidation:
    def _format_args(self, action: argparse.Action, default_metavar: str) -> str:
        return ""


class TableParser(argparse.ArgumentParser):
    # Every row was checked when the table was written (each page renders its golden text).
    # argparse's per-argument check builds a formatter, which imports `_colorize`, on every run.
    def _get_validation_formatter(self) -> _NoValidation:  # type: ignore[override]
        return _NoValidation()

    def _check_help(self, action: argparse.Action) -> None:
        pass

    def error(self, message: str) -> NoReturn:
        raise Handoff(message)

    def exit(self, status: int = 0, message: str | None = None) -> NoReturn:
        if status or message:
            raise Handoff(message or f"exit {status}")
        raise Finished(status)


def top_rows() -> dict[str, TopRow]:
    """Every top-level word (names and aliases) and the row it names."""
    return {word: row for row in table.COMMANDS for word in (row.name, *row.aliases)}


def module_nodes(module: str) -> dict[Path, CommandSpec]:
    return {spec.path: spec for spec in importlib.import_module(f"hermes_agent.cli.table.{module}").NODES}


def node(path: Path) -> CommandSpec:
    if not path:
        return table.ROOT
    return module_nodes(top_rows()[path[0]].module)[path]


def children(path: Path) -> Iterator[tuple[str, tuple[str, ...], object, Path]]:
    """(name, aliases, help row or None when unlisted, path) of each subcommand, in order."""
    if not path:
        for row in table.COMMANDS:
            yield row.name, row.aliases, row.help, (row.name,)
        return
    for spec in module_nodes(top_rows()[path[0]].module).values():
        if len(spec.path) == len(path) + 1 and spec.path[:-1] == path:
            yield spec.path[-1], spec.aliases, spec.help, spec.path


def _old_type(name: str) -> Callable[[str], object]:
    def convert(_value: str) -> NoReturn:
        raise Handoff(f"type {name} lives in the old tree")

    convert.__name__ = name
    return convert


def resolve_type(ref: Type) -> Callable[[str], object]:
    module, _, attr = ref.target.partition(":")
    if not (module.startswith(NEW_TREE) or module.partition(".")[0] in sys.stdlib_module_names):
        return _old_type(ref.name)
    target: Any = importlib.import_module(module)
    for part in attr.split("."):
        target = getattr(target, part)
    return target


class _Pending:
    __slots__ = ("path", "prog")

    def __init__(self, path: Path, prog: str) -> None:
        self.path, self.prog = path, prog


class _LazySubParsers(argparse._SubParsersAction):
    """argparse's subparsers action whose children are built when routed to."""

    builder: Builder

    def __call__(self, parser: argparse.ArgumentParser, namespace: argparse.Namespace,
                 values: Any, option_string: str | None = None) -> None:
        pending = self._name_parser_map.get(values[0])
        if isinstance(pending, _Pending):
            built = self.builder.parser(node(pending.path), pending.prog)
            for word, value in list(self._name_parser_map.items()):
                if value is pending:
                    self._name_parser_map[word] = built
            self.builder.selected = pending.path
        super().__call__(parser, namespace, values, option_string)


class Builder:
    """Builds parsers from the table. `home` gives the values of a `Home` text's placeholders and
    is called only when such a text is rendered."""

    def __init__(self, home: Callable[[], Mapping[str, str]]) -> None:
        self._home = home
        self.selected: Path = ()

    def _value(self, value: object) -> object:
        if isinstance(value, Home):
            return render(value, self._home())
        if isinstance(value, Type):
            return resolve_type(value)
        return argparse.SUPPRESS if value == SUPPRESS else value  # argparse tests SUPPRESS by identity

    def parser(self, spec: CommandSpec, prog: str) -> TableParser:
        kw = {key: self._value(value) for key, value in spec.parser.items() if key != "formatter"}
        kw.setdefault("prog", prog)
        parser = TableParser(formatter_class=FORMATTERS[spec.parser.get("formatter")], **kw)
        parser.register("action", "parsers", _LazySubParsers)
        groups = [parser.add_mutually_exclusive_group(required=required) for required in spec.groups]
        for argument in spec.arguments:
            options = {key: self._value(value) for key, value in argument.options.items()}
            if isinstance(argument, Arg):
                (groups[argument.mutex - 1] if argument.mutex else parser).add_argument(*argument.flags, **options)
            else:
                self._subparsers(parser, spec, options)
        if spec.defaults:
            parser.set_defaults(**{key: self._value(value) for key, value in spec.defaults.items()})
        return parser

    def _subparsers(self, parser: TableParser, spec: CommandSpec, options: dict[str, Any]) -> None:
        before = spec.arguments[:next(i for i, a in enumerate(spec.arguments) if not isinstance(a, Arg))]
        if not any(not a.flags[0].startswith("-") for a in before if isinstance(a, Arg)):
            options.setdefault("prog", parser.prog)  # what argparse would format, without a formatter
        action = parser.add_subparsers(**options)
        assert isinstance(action, _LazySubParsers)
        action.builder = self
        for name, aliases, row, child in children(spec.path):
            if row is not None:
                action._choices_actions.append(action._ChoicesPseudoAction(name, aliases, self._value(row)))
            pending = _Pending(child, f"{action._prog_prefix} {name}")
            for word in (name, *aliases):
                action._name_parser_map[word] = pending


def render(text: Home, placeholders: Mapping[str, str]) -> str:
    rendered = text.template
    for name, value in placeholders.items():
        rendered = rendered.replace("{" + name + "}", value)
    return rendered


def parse(argv: list[str], home: Callable[[], Mapping[str, str]]) -> tuple[argparse.Namespace, Path]:
    """Parse argv (no program name, `-p` removed) as the old `hermes` did: the namespace and the
    command path argparse routed to. Raises `Finished` once argparse printed help, `Handoff` where
    the old tree would print an error."""
    builder = Builder(home)
    root = builder.parser(table.ROOT, "hermes")
    commands = next(a for a in root._actions if isinstance(a, _LazySubParsers))
    # The old entry required a command whenever a word of argv names one (its bpo-9338 workaround);
    # it changes the usage error, never a successful parse, but help must be rendered the same way.
    commands.required = any(word in commands.choices for word in argv if not word.startswith("-"))
    return root.parse_args(argv), builder.selected
