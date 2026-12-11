"""`hermes pm`: the parser (help text as users and scripts know it) and one handler per command.

`main(argv)` is the whole subtree; `COMMANDS` maps each command name to its handler for a command
table that routes them one by one. Handlers print what users read and return the exit status.
"""

from __future__ import annotations

import argparse
import contextlib
import io
import os
import sys
from collections.abc import Callable, Mapping
from pathlib import Path

from pm.errors import InstallError
from pm.artifacts.target import ALL_TARGETS


def build_parser() -> tuple[argparse.ArgumentParser, argparse.ArgumentParser]:
    """The `hermes pm` parser and its `lock` subparser (whose own error a check below raises)."""
    parser = argparse.ArgumentParser(prog="hermes pm")
    sub = parser.add_subparsers(dest="cmd", required=True)
    lock = p = sub.add_parser(
        "lock", help="relock uv.lock from pyproject.toml (or --bump a tool pin in pm/lock.json)",
        description="With no arguments: re-resolve uv.lock from pyproject.toml; changes no "
                    "environment and writes nothing when the lock is current. With --bump NAME "
                    "VERSION: pin a pm tool's artifacts in pm/lock.json; uv.lock is untouched.")
    p.add_argument("--bump", dest="name", metavar="NAME",
                   help="pin tool NAME at VERSION in pm/lock.json instead of relocking uv.lock")
    p.add_argument("version", nargs="?", metavar="VERSION", help="the tool version (only with --bump)")
    p = sub.add_parser("install", help="install packages (default: all required + optional defaults)")
    p.add_argument("names", nargs="*")
    p.add_argument("--extra", action="append", default=[], metavar="NAME",
                   help="enable a declared dependency extra in the venv (repeatable)")
    p.add_argument("--without", action="append", default=[], metavar="NAME",
                   help="leave an optional default package (chromium, cua-driver) or a recorded extra outside "
                        "[all] (matrix, ...) out of this and every later default install and update; "
                        "`hermes pm install NAME` / `--extra NAME` opts back in (repeatable)")
    p.add_argument("--tools-only", action="store_true",
                   help="install the tool closure, put it on PATH, and stop before the venv sync")
    p.add_argument("--trust-recorded", action="store_true",
                   help="trust the recorded tool digest instead of re-hashing every entry. "
                        "shell activation only. a deliberate install re-checks the bytes")
    p.add_argument("--test-environment", nargs="?", const="", default=None, metavar="EXTRAS",
                   help="also make this checkout's isolated test environment current (activation). "
                        "EXTRAS is comma-separated; omitted selects [all]")
    p.add_argument("--target", help="stage for a cross target (e.g. linux-arm64-bionic on a glibc "
                                    "CI host); requires explicit package names")
    p = sub.add_parser("env", help="print composed env of installed packages")
    p.add_argument("names", nargs="*")
    p = sub.add_parser("doctor", help="check installed state against the lockfile")
    p.add_argument("--repair", action="store_true",
                   help="remove corrupt entries from PM's uv cache so they are fetched again")
    sub.add_parser("repair", help="rebuild the recorded dependency environment without changing its graph")
    p = sub.add_parser(
        "environment", help="make a named side environment current and print its python",
        description="Build or reuse HERMES_HOME/environments/NAME, an isolated venv that never "
                    "touches Hermes's own: --extra installs the pins of a declared extra, "
                    "--requirement an ad hoc bounded requirement (both repeatable). "
                    "Prints only the interpreter path on stdout.")
    p.add_argument("name")
    p.add_argument("--extra", action="append", default=[], metavar="EXTRA")
    p.add_argument("--requirement", action="append", default=[], metavar="REQ")
    sub.add_parser("gc", help="remove store entries nothing references")
    p = sub.add_parser("bundle", help="stage a payload (repo+store+facts+relocatable venv) into --out")
    p.add_argument("--out", required=True)
    p.add_argument("--ref", help="git ref for the repo snapshot (default HEAD)")
    p.add_argument("--cache", type=Path, help="persistent build cache (default: UV_CACHE_DIR or PM's shared cache)")
    sub.add_parser("status", help="print the latest pm sync receipt (machine-readable)")
    p = sub.add_parser("update", help="resolve latest versions and re-pin the lockfile")
    p.add_argument("names", nargs="*", help="packages to check/update (default: all with a latest source)")
    p.add_argument("--check", action="store_true",
                   help="dry-run: print what would change, write nothing (exit 1 if updates exist)")
    p.add_argument("--target", help="resolve for a different target instead of this machine (e.g. win32-arm64)")
    p.add_argument("--skip-target", action="append", default=[], choices=[t.value for t in ALL_TARGETS],
                   metavar="TARGET", help="leave TARGET's pins as they are, e.g. linux-arm64-bionic while the "
                                          "termux pool lags upstream (repeatable)")
    p.add_argument("--uv", action="store_true", help="also refresh uv.lock + venv (uv update + sync)")
    p.add_argument("--pnpm", action="store_true", help="also refresh pnpm-lock.yaml (pnpm update)")
    p.add_argument("--termux", action="store_true",
                   help="repin the termux pool archives the pool has retired (the runtime-lib "
                        "table + the bionic lock rows); --check reports without writing")
    return parser, lock


def _command(module: str, name: str) -> Callable[[argparse.Namespace], int]:
    def run(args: argparse.Namespace) -> int:
        import importlib

        return getattr(importlib.import_module(module), name)(args)

    return run


COMMANDS: Mapping[str, Callable[[argparse.Namespace], int]] = {
    "install": _command("pm.commands", "install"),
    "status": _command("pm.disk.receipt", "status"),
    "env": _command("pm.commands", "env"),
    "doctor": _command("pm.commands", "doctor"),
    "repair": _command("pm.commands", "repair"),
    "gc": _command("pm.commands", "gc"),
    "environment": _command("pm.commands", "environment"),
    "lock": _command("pm.artifacts.upstream", "lock"),
    "update": _command("pm.artifacts.upstream", "update"),
    "bundle": _command("pm.environments.bundle", "bundle"),
}


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        # pm prints ✓ ✗ ⚠ →; a redirected Windows pipe or a C locale would turn them into '?'
        if isinstance(stream, io.TextIOWrapper):
            with contextlib.suppress(OSError, ValueError):
                stream.reconfigure(encoding="utf-8", errors="replace", line_buffering=True)
    parser, lock_parser = build_parser()
    args = parser.parse_args(argv)
    if args.cmd == "lock" and (args.name is None) != (args.version is None):
        lock_parser.error("--bump NAME and VERSION go together; run with neither to relock uv.lock")
    try:
        return COMMANDS[args.cmd](args)
    except InstallError as error:
        print(f"✗ {error}", file=sys.stderr)
        return 1
    except BrokenPipeError:
        # the reader went away (`| head`); every step so far is whole, the next run continues
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
        return 1
    except PermissionError as error:
        print(f"✗ install state is not writable by this user ({error.filename}); "
              "run as the install owner or grant write access", file=sys.stderr)
        return 1
