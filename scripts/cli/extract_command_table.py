#!/usr/bin/env python3
"""Write the `hermes` command table by walking the ORIGINAL argparse tree, once.

    /home/dev/workspaces/_refs/b.sh <baseline venv>/bin/python \\
        <worktree>/scripts/cli/extract_command_table.py --out <dir>

It runs in the original tree's environment: it imports that tree's `hermes_cli.main`, builds the
full parser the way the old `hermes` did and writes one module per top-level command, plus the
root, as `hermes_agent.cli.spec` data. `hermes_agent/cli/table/` was written by this script and is
the source of truth since: rows are edited by hand there (a new handler, a new flag). Re-run it
into a scratch directory and diff to see what the old tree's parser says today.

The walk runs twice under two HERMES_HOME spellings and refuses to write when anything but the
home differs: a value computed from the environment would otherwise be frozen into the table.
Strings that embed the home become `H("...{home}...")`.

Dropped on purpose, because the new entry hands every such case to the old code: handlers
(`set_defaults(func=...)`, every row starts LEGACY), parser classes (they differ only in how they
report errors, and a parse error goes legacy), relaunch tags and the ignore-config allowlist.
"""

from __future__ import annotations

import argparse
import inspect
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

SENTINELS = ("/tmp/hermes-extract-AAAAAAAA/home", "/tmp/hermes-extract-BBBBBBBB/home")
HOME_MARK = "{home}"
PARSER_CLASSES = {"hermes_cli._parser:HermesArgumentParser", "hermes_cli.subcommands.gateway:_GatewayCommandParser",
                  "argparse:ArgumentParser"}
FORMATTERS = {"argparse:HelpFormatter": None, "argparse:RawDescriptionHelpFormatter": "raw_description",
              "argparse:RawTextHelpFormatter": "raw_text"}
BUILTIN_TYPES = {int: "int", float: "float", str: "str"}
ACTION_NAMES = {cls: name for name, cls in argparse.ArgumentParser()._registries["action"].items() if name is not None}


def qualname(obj: object) -> str:
    return f"{obj.__module__}:{obj.__qualname__}"


def value(v: object, home: str) -> object:
    """JSON form of a value the table stores."""
    if isinstance(v, str):
        return {"$home": v.replace(home, HOME_MARK)} if home in v else v
    if isinstance(v, bool | int | float) or v is None:
        return v
    if isinstance(v, tuple):
        return {"$tuple": [value(x, home) for x in v]}
    if isinstance(v, list):
        return [value(x, home) for x in v]
    if isinstance(v, dict):
        return {"$dict": [[value(k, home), value(x, home)] for k, x in v.items()]}
    if isinstance(v, type) and v in BUILTIN_TYPES:
        return {"$builtin": BUILTIN_TYPES[v]}
    if callable(v):
        name = qualname(v)
        assert "<locals>" not in name and "<lambda>" not in name, f"type= closure {name}"
        return {"$type": name}
    raise TypeError(f"cannot store {v!r}")


def action_kwargs(action: argparse.Action, positional: bool, home: str) -> dict:
    """The keywords add_argument needs to recreate *action*, minus argparse's defaults."""
    cls = type(action)
    kw: dict = {}
    if cls is not argparse._StoreAction:
        kw["action"] = ACTION_NAMES[cls]
    for name, param in inspect.signature(cls.__init__).parameters.items():
        if name in ("self", "option_strings", "dest", "prog", "parser_class") or (positional and name == "required"):
            continue
        current = getattr(action, name)
        if current != param.default or type(current) is not type(param.default):
            if name == "choices" and current is not None and not isinstance(current, list | tuple):
                current = list(current)
            kw[name] = current
    if action.option_strings:
        long = [s for s in action.option_strings if s.startswith("--")]
        if action.dest != (long or action.option_strings)[0].lstrip("-").replace("-", "_"):
            kw["dest"] = action.dest
    return {k: value(v, home) for k, v in kw.items()}


def parser_kwargs(parser: argparse.ArgumentParser, path: list[str], prefix: str | None, home: str) -> dict:
    kw: dict = {}
    if parser.prog != ("hermes" if not path else f"{prefix} {path[-1]}"):
        kw["prog"] = parser.prog
    if fmt := FORMATTERS[qualname(parser.formatter_class)]:
        kw["formatter"] = fmt
    for name, default in inspect.signature(argparse.ArgumentParser.__init__).parameters.items():
        if name in ("self", "prog", "parents", "formatter_class"):
            continue
        current = getattr(parser, name, default.default)
        if current != default.default:
            kw[name] = value(current, home)
    return kw


def subparsers_entry(action: argparse._SubParsersAction, path: list[str], home: str) -> dict:
    sub: dict = {"$sub": True}
    defaults = inspect.signature(argparse._SubParsersAction.__init__).parameters
    for name in ("dest", "required", "help", "metavar"):
        if getattr(action, name) != defaults[name].default:
            sub[name] = value(getattr(action, name), home)
    assert qualname(action._parser_class) in PARSER_CLASSES, path
    assert not action._deprecated, path
    return sub


def children_of(action: argparse._SubParsersAction) -> list[tuple[str, argparse.ArgumentParser, list[str], dict | None]]:
    rows = {pseudo.dest: pseudo for pseudo in action._choices_actions}
    aliases: dict[int, list[str]] = {}
    order: list[tuple[str, argparse.ArgumentParser]] = []
    for name, child in action._name_parser_map.items():
        if id(child) in aliases:
            aliases[id(child)].append(name)
        else:
            aliases[id(child)] = []
            order.append((name, child))
    return [(name, child, aliases[id(child)], {"help": rows[name].help} if name in rows else None)
            for name, child in order]


def walk(parser: argparse.ArgumentParser, path: list[str], aliases: list[str], row: dict | None,
         prefix: str | None, home: str, nodes: list[dict]) -> None:
    assert qualname(type(parser)) in PARSER_CLASSES, (path, qualname(type(parser)))
    node: dict = {"path": path, "aliases": aliases, "kw": parser_kwargs(parser, path, prefix, home)}
    if row is not None:
        node["help"] = value(row["help"], home)
    assert [g.title for g in parser._action_groups] == ["positional arguments", "options"], path
    groups = parser._mutually_exclusive_groups
    assert all(g._container is parser for g in groups), path
    node["groups"] = [g.required for g in groups]
    args: list[dict] = []
    below: list[tuple] = []
    for index, action in enumerate(parser._actions):
        if isinstance(action, argparse._HelpAction) and index == 0 and parser.add_help:
            continue
        if isinstance(action, argparse._SubParsersAction):
            assert action in parser._action_groups[0]._group_actions, (path, "titled subparsers")
            args.append(subparsers_entry(action, path, home))
            below += [(child, [*path, name], names, info, action._prog_prefix)
                      for name, child, names, info in children_of(action)]
            continue
        entry: dict = {"flags": list(action.option_strings) or [action.dest],
                       "kw": action_kwargs(action, not action.option_strings, home)}
        entry["mutex"] = next((i + 1 for i, g in enumerate(groups) if action in g._group_actions), 0)
        extra = set(vars(action)) - {"option_strings", "dest", "nargs", "const", "default", "type", "choices",
                                     "required", "help", "metavar", "deprecated", "container", "inherit_on_relaunch"}
        assert not extra, (path, action.dest, extra)
        args.append(entry)
    node["args"] = args
    node["defaults"] = {k: value(v, home) for k, v in parser._defaults.items()
                        if not callable(v) and not isinstance(v, argparse.ArgumentParser)}
    nodes.append(node)
    for child, child_path, names, info, child_prefix in below:
        walk(child, child_path, names, info, child_prefix, home, nodes)


def dump(home: str) -> list[dict]:
    """Build the original parser with HERMES_HOME=home and return every node as JSON data."""
    os.environ["HERMES_HOME"] = home
    sys.argv = ["hermes"]
    import hermes_cli.main as original  # the old tree: this script runs in its environment

    parser, _ = original._build_cli_parser()
    nodes: list[dict] = []
    walk(parser, [], [], None, None, home, nodes)
    return nodes


# --- emission ------------------------------------------------------------------------------


def py(v: object) -> str:
    if v == argparse.SUPPRESS:
        return "SUPPRESS"
    if isinstance(v, dict):
        if "$home" in v:
            return f"H({v['$home']!r})"
        if "$builtin" in v:
            return v["$builtin"]
        if "$type" in v:
            return f"T({v['$type']!r})"
        if "$tuple" in v:
            items = [py(x) for x in v["$tuple"]]
            return "(" + ", ".join(items) + ("," if len(items) == 1 else "") + ")"
        if "$dict" in v:
            return "{" + ", ".join(f"{py(k)}: {py(x)}" for k, x in v["$dict"]) + "}"
        raise TypeError(v)
    if isinstance(v, list):
        return "[" + ", ".join(py(x) for x in v) + "]"
    return repr(v)


def emit_node(node: dict) -> str:
    parts = [repr(tuple(node["path"]))]
    if node["aliases"]:
        parts.append(f"aliases={tuple(node['aliases'])!r}")
    if "help" in node:
        parts.append(f"help={py(node['help'])}")
    parts += [f"{k}={py(v)}" for k, v in node["kw"].items()]
    if node["groups"]:
        parts.append("groups=(" + "".join(f"{g!r}, " for g in node["groups"]) + ")")
    if node["args"]:
        lines = []
        for arg in node["args"]:
            if "$sub" in arg:
                lines.append("        S(" + ", ".join(f"{k}={py(v)}" for k, v in arg.items() if k != "$sub") + "),")
                continue
            items = [repr(f) for f in arg["flags"]] + [f"{k}={py(v)}" for k, v in arg["kw"].items()]
            if arg["mutex"]:
                items.append(f"mutex={arg['mutex']}")
            lines.append(f"        A({', '.join(items)}),")
        parts.append("arguments=(\n" + "\n".join(lines) + "\n    )")
    if node["defaults"]:
        parts.append("defaults={" + ", ".join(f"{k!r}: {py(v)}" for k, v in node["defaults"].items()) + "}")
    return "    C(" + ",\n      ".join(parts) + "),\n"


def module_name(command: str) -> str:
    name = command.replace("-", "_")
    return f"{name}_" if name in {"import", "assert", "global"} else name


HEADER = '''"""{title}

Written once from the original argparse tree by scripts/cli/extract_command_table.py; edited by
hand since. One C(...) per command path: its row in the parent's list, the parser's keywords, the
add_argument calls in order (A), the subparsers action at its position (S), set_defaults data and
the handler (LEGACY unless named).
"""

'''
_SPEC_NAMES = ("SUPPRESS", "A", "C", "H", "S", "T", "TopRow")


def with_imports(header: str, body: str) -> str:
    code = re.sub(r"'(?:[^'\\\n]|\\.)*'|\"(?:[^\"\\\n]|\\.)*\"", "''", body)  # names inside strings do not count
    used = [n for n in _SPEC_NAMES if re.search(rf"(?<![\w.]){n}\b", code)]
    return header + f"from hermes_agent.cli.spec import {', '.join(used)}\n\n" + body


def emit(nodes: list[dict], out: Path) -> None:
    out.mkdir(parents=True, exist_ok=True)
    root, rest = nodes[0], nodes[1:]
    by_top: dict[str, list[dict]] = {}
    for node in rest:
        by_top.setdefault(node["path"][0], []).append(node)
    rows = []
    for top, members in by_top.items():
        head = members[0]
        row_help = py(head["help"]) if "help" in head else "None"
        rows.append(f"    TopRow({top!r}, {tuple(head['aliases'])!r}, {row_help}, {module_name(top)!r}),\n")
        body = "NODES = (\n" + "".join(emit_node(n) for n in members) + ")\n"
        (out / f"{module_name(top)}.py").write_text(
            with_imports(HEADER.format(title=f"`hermes {top}` and its subcommands."), body))
    init = "ROOT = " + emit_node(root).strip().rstrip(",") + "\n\n"
    init += "# Top-level commands in registration order, which is the --help order.\n"
    init += "COMMANDS = (\n" + "".join(rows) + ")\n"
    (out / "__init__.py").write_text(with_imports(HEADER.format(title="The root of the `hermes` command table."), init))


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--out", type=Path)
    ap.add_argument("--dump", help=argparse.SUPPRESS)  # child mode: print JSON for one home
    ns = ap.parse_args()
    if ns.dump:
        home = SENTINELS[int(ns.dump)]
        Path(home).mkdir(parents=True, exist_ok=True)
        print(json.dumps(dump(home)))
        return 0
    results = []
    for i, home in enumerate(SENTINELS):
        proc = subprocess.run([sys.executable, __file__, "--dump", str(i)], capture_output=True, text=True,
                              env=dict(os.environ, HERMES_HOME=home), cwd=tempfile.gettempdir(), check=False)
        if proc.returncode:
            sys.stderr.write(proc.stderr)
            return proc.returncode
        results.append(json.loads(proc.stdout.strip().splitlines()[-1]))
    if results[0] != results[1]:
        for a, b in zip(results[0], results[1], strict=True):
            if a != b:
                print("differs under another HERMES_HOME:", a["path"], file=sys.stderr)
        return 1
    if ns.out:
        emit(results[0], ns.out)
    print(f"{len(results[0])} parser nodes", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
