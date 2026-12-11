"""Run with `main`'s Python (cwd = main's checkout): print `hermes pm`'s argparse tree as JSON rows.

`main` builds the parser inside `pm.cli.main`, so the probe stops `parse_args` on its first call and walks
the parser it was called on. Rows: one per command (`pm install`) and one per argument
(`pm install --extra`, positionals as `<dest>`). `where` is the handler (`set_defaults(func=...)`).
The rewrite's side imports `walk` from here with its own `where` function.
"""

import argparse
import inspect
import json
import sys
from collections.abc import Callable
from pathlib import Path


class _Captured(Exception):
    def __init__(self, parser: argparse.ArgumentParser) -> None:
        super().__init__("captured")
        self.parser = parser


def _arg_id(action: argparse.Action) -> str:
    if action.option_strings:
        longs = [o for o in action.option_strings if o.startswith("--")]
        return (longs or action.option_strings)[0]
    return f"<{action.dest}>"


def walk(parser: argparse.ArgumentParser, where_of: Callable[[str, argparse.ArgumentParser], str]) -> list[dict]:
    """Rows of a `pm` parser: `where_of(command, subparser)` places each command."""
    rows: list[dict] = [{"id": "pm", "label": parser.description or "hermes pm", "where": where_of("", parser)}]
    for action in parser._actions:
        if not isinstance(action, argparse._SubParsersAction):
            continue
        helps = {c.dest: c.help or "" for c in action._choices_actions}
        for name, sub in action.choices.items():
            here = where_of(name, sub)
            rows.append({"id": f"pm {name}", "label": helps.get(name, ""), "where": here})
            for arg in sub._actions:
                if isinstance(arg, argparse._HelpAction):
                    continue
                label = arg.help if isinstance(arg.help, str) and arg.help != argparse.SUPPRESS else ""
                rows.append({"id": f"pm {name} {_arg_id(arg)}", "label": label or " ".join(arg.option_strings)
                             or arg.dest, "where": here})
    return rows


def _main_where(root: Path) -> Callable[[str, argparse.ArgumentParser], str]:
    def where_of(command: str, parser: argparse.ArgumentParser) -> str:
        func = parser._defaults.get("func")
        code = getattr(inspect.unwrap(func), "__code__", None) if func else None
        if code is None:
            return "pm/cli.py"
        return f"{Path(code.co_filename).resolve().relative_to(root).as_posix()}:{code.co_firstlineno}"

    return where_of


def main() -> None:
    root = Path.cwd().resolve()
    import pm.cli

    def capture(self: argparse.ArgumentParser, *args: object, **kwargs: object) -> None:
        raise _Captured(self)

    argparse.ArgumentParser.parse_args = capture  # type: ignore[method-assign]
    stdout = sys.stdout
    try:
        pm.cli.main([])
    except _Captured as captured:
        json.dump(walk(captured.parser, _main_where(root)), stdout)
        return
    raise SystemExit("pm.cli.main returned without parsing")


if __name__ == "__main__":
    main()
