"""argparse for the selected command path only, built from the command table.

`parse()` builds the root parser; its subcommand map holds a placeholder per command, and a
child's parser (with its own placeholders) is built only when argparse routes to it. The root
help page lists the commands from the top-level rows, so it imports no command's table module.

argparse renders every help page and every usage error, so wrapping, abbreviations and messages
are the ones users already know. One error is Hermes' own: an unknown subcommand gets three short
lines with the closest names instead of argparse's dump of every choice.
"""

import argparse
import importlib

from hermes.cli import table
from hermes.cli.spec import SUPPRESS, Arg, CommandSpec, Home, TopRow, Type

TYPE_CHECKING = False
if TYPE_CHECKING:
    from collections.abc import Callable, Iterator, Mapping
    from typing import Any

Path = tuple[str, ...]
FORMATTERS: dict[object, type[argparse.HelpFormatter]] = {
    None: argparse.HelpFormatter,
    "raw_description": argparse.RawDescriptionHelpFormatter,
    "raw_text": argparse.RawTextHelpFormatter,
}


class _NoValidation:
    def _format_args(self, action: argparse.Action, default_metavar: str) -> str:
        return ""


class TableParser(argparse.ArgumentParser):
    """An argparse parser built from table rows.

    `unknown_hint` adds a line to the unknown-subcommand error (the root's plugin install hint)."""

    unknown_hint: Callable[[str, str], str] | None = None

    # The help-page test renders every row, which is the check argparse repeats per argument on
    # every run; that check builds a formatter, and the formatter imports `_colorize`.
    def _get_validation_formatter(self) -> _NoValidation:  # type: ignore[override]
        return _NoValidation()

    def _check_help(self, action: argparse.Action) -> None:
        pass

    def _check_value(self, action: argparse.Action, value: Any) -> None:
        if isinstance(action, argparse._SubParsersAction) and value not in (action.choices or {}):
            self.exit(2, unknown_command(self.prog, str(value), list(action.choices or ()), self.unknown_hint))
        super()._check_value(action, value)


def unknown_command(prog: str, value: str, choices: list[str], hint: Callable[[str, str], str] | None) -> str:
    import difflib

    lines = [f"{prog}: '{value}' is not a `{prog}` command."]
    extra = hint(prog, value) if hint else ""
    close = difflib.get_close_matches(value, choices, n=3, cutoff=0.6)
    if extra:
        lines.append(extra)
    elif close:
        lines.append(f"Did you mean: {', '.join(close)}?")
    lines.append(f"Run `{prog} --help` to see all commands.")
    return "\n".join(lines) + "\n"


def top_rows() -> dict[str, TopRow]:
    """Every top-level word (names and aliases) and the row it names."""
    return {word: row for row in table.COMMANDS for word in (row.name, *row.aliases)}


def module_nodes(module: str) -> dict[Path, CommandSpec]:
    return {spec.path: spec for spec in importlib.import_module(f"hermes.cli.table.{module}").NODES}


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


def resolve_type(ref: Type) -> Callable[[str], object]:
    module, _, attr = ref.target.partition(":")
    target: Any = importlib.import_module(module)
    for part in attr.split("."):
        target = getattr(target, part)
    return target


class _Pending:
    __slots__ = ("path", "prog")

    def __init__(self, path: Path, prog: str) -> None:
        self.path, self.prog = path, prog


class _LazySubParsers(argparse._SubParsersAction):
    """argparse's subcommand action whose children are built when routed to."""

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
        kw: dict[str, Any] = {key: self._value(value) for key, value in spec.parser.items() if key != "formatter"}
        kw.setdefault("prog", prog)
        parser = TableParser(formatter_class=FORMATTERS[spec.parser.get("formatter")], **kw)
        parser.register("action", "parsers", _LazySubParsers)
        groups = [parser.add_mutually_exclusive_group(required=required) for required in spec.groups]
        for argument in spec.arguments:
            options: dict[str, Any] = {key: self._value(value) for key, value in argument.options.items()}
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
        rows = list(children(spec.path))
        if "metavar" not in options and any(row is None for _name, _aliases, row, _child in rows):
            # An unlisted command stays out of the usage line's choices too, not only out of the list.
            listed = [word for name, aliases, row, _child in rows if row is not None for word in (name, *aliases)]
            options["metavar"] = "{" + ",".join(listed) + "}"
        action = parser.add_subparsers(**options)
        assert isinstance(action, _LazySubParsers)
        action.builder = self
        for name, aliases, row, child in rows:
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


def parse(argv: list[str], home: Callable[[], Mapping[str, str]],
          unknown_hint: Callable[[str, str], str] | None = None) -> tuple[argparse.Namespace, Path]:
    """Parse argv (no program name, `-p` removed): the namespace and the command path argparse
    routed to. argparse prints help and usage errors itself and exits (`SystemExit`)."""
    builder = Builder(home)
    root = builder.parser(table.ROOT, "hermes")
    root.unknown_hint = unknown_hint
    commands = next(a for a in root._actions if isinstance(a, _LazySubParsers))
    # A command is required once any word of argv names one: an unknown word after a known one
    # (`hermes status bogus`) is then reported against the command list, not as an extra argument.
    commands.required = any(word in commands.choices for word in argv if not word.startswith("-"))
    return root.parse_args(argv), builder.selected
