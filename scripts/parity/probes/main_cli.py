"""Run with `main`'s Python (cwd = main's checkout): print `main`'s `hermes` argparse tree as JSON rows.

Rows: one per command path (`hermes cron list`) and one per argument of each path
(`hermes cron list --all`, positionals as `<dest>`). `where` is the handler the path dispatches to
(`set_defaults(func=...)`), else the parser's own module; argparse keeps no line for a parser.
"""

import argparse
import inspect
import json
import sys
from pathlib import Path


def _where(func: object, root: Path) -> str:
    target = inspect.unwrap(func) if callable(func) else None
    code = getattr(target, "__code__", None)
    if code is None:
        return ""
    try:
        rel = Path(code.co_filename).resolve().relative_to(root)
    except ValueError:
        return ""
    return f"{rel.as_posix()}:{code.co_firstlineno}"


def _arg_id(action: argparse.Action) -> str:
    if action.option_strings:
        longs = [o for o in action.option_strings if o.startswith("--")]
        return (longs or action.option_strings)[0]
    return f"<{action.dest}>"


def walk(parser: argparse.ArgumentParser, path: tuple[str, ...], helps: dict[tuple[str, ...], str],
         root: Path, inherited: str, out: dict[str, list[dict[str, str]]]) -> None:
    func = parser._defaults.get("func")
    here = _where(func, root) if func else inherited
    name = " ".join(("hermes", *path))
    label = helps.get(path, "") or (parser.description or "").split("\n")[0]
    out["cli"].append({"id": name, "label": label, "where": here})
    for action in parser._actions:
        if isinstance(action, argparse._HelpAction):
            continue
        if isinstance(action, argparse._SubParsersAction):
            row_help = {c.dest: c.help or "" for c in action._choices_actions}
            seen: dict[int, str] = {}
            for sub_name, sub in action.choices.items():
                if id(sub) in seen:  # an alias of a command already walked: list it on the command's row
                    first = (*path, seen[id(sub)])
                    helps[first] = f"{helps[first]} (alias: {sub_name})".strip()
                    continue
                seen[id(sub)] = sub_name
                helps[(*path, sub_name)] = row_help.get(sub_name, "")
            for sub_name, sub in action.choices.items():
                if seen.get(id(sub)) != sub_name:
                    continue
                walk(sub, (*path, sub_name), helps, root, here, out)
            continue
        label = action.help if isinstance(action.help, str) and action.help != argparse.SUPPRESS else ""
        out["cli-flags"].append({"id": f"{name} {_arg_id(action)}", "label": label or " ".join(action.option_strings),
                                 "where": here})


def main() -> None:
    root = Path.cwd().resolve()
    import hermes_cli.main as cli_main  # noqa: PLC0415 - imported inside main's interpreter only

    parser, _subparsers = cli_main._build_cli_parser()
    out: dict[str, list[dict[str, str]]] = {"cli": [], "cli-flags": []}
    walk(parser, (), {}, root, _where(cli_main.main, root), out)
    json.dump(out, sys.stdout)


if __name__ == "__main__":
    main()
