"""`hermes`: run a command on new code, or hand the process to the old code.

Order: scan argv (`argv.scan`) -> decide from the root rows alone whether the old code takes it
(most commands, today) -> resolve the profile home -> container routing -> argparse for the
selected path only (help is printed here) -> the new handler. Every step that cannot decide
hands over to the old entry, which prints its own messages: a refused or missing profile, a parse
error, a root option a new handler does not take, `-c`/`-r`.

`HERMES_ASSERT_NEW=1` makes a run that took the new path fail at exit if it imported any module
of the old tree, so tests prove a new command runs entirely on new code.
"""

from __future__ import annotations

import os
import sys

from hermes.cli import legacy
from hermes.cli.argv import Invocation, scan
from hermes.cli.parser import top_rows

TYPE_CHECKING = False
if TYPE_CHECKING:
    import argparse
    from collections.abc import Mapping

    from hermes.core.home import Home

NEW_PACKAGES = frozenset({"hermes", "hermes.core", "pm"})
ASSERT_FAILED = 70  # EX_SOFTWARE
_TRUE = frozenset({"1", "true", "yes", "on"})
_VERSION_ARGV = (("--version",), ("-V",))
_ROOT_FLAG_OPTIONS = frozenset({"--version", "-V", "-z", "--oneshot"})  # options of table.ROOT.flags


class _Legacy(Exception):
    """This run belongs to the old code."""


def main() -> None:
    invocation = scan(sys.argv[1:])
    if invocation.command_word == "pm" and not invocation.root_options and invocation.rest[:1] == ("pm",):
        raise SystemExit(_run_pm(invocation))
    try:
        status = _run_new(invocation, os.environ)
    except _Legacy:
        legacy.run()
    raise SystemExit(_assert_new(status))


def _run_new(invocation: Invocation, environ: Mapping[str, str]) -> int:
    _claim_or_hand_over(invocation)
    home = _home(invocation, environ)
    from hermes.cli import stdio, table

    stdio.prepare()
    _warn_if_pid1()
    if not invocation.help and invocation.rest in _VERSION_ARGV:
        import argparse

        return _call(table.ROOT.flags["version"], invocation, home, environ, argparse.Namespace(version=True))
    from hermes.cli.parser import Finished, Handoff, parse

    try:
        namespace, path = parse(list(invocation.rest), lambda: placeholders(home, environ))
    except Finished as done:
        return done.status
    except Handoff:
        raise _Legacy from None
    handler, needs = _handler(invocation, namespace, path)
    from hermes.cli.spec import Need

    if Need.USER_CONFIG in needs and environ.get("HERMES_IGNORE_USER_CONFIG") == "1":
        raise _Legacy
    return _call(handler, invocation, home, environ, namespace)


def _handler(invocation: Invocation, namespace: argparse.Namespace, path: tuple[str, ...]) -> tuple[str, frozenset]:
    """The new handler argparse's answer selects: a command's, or a root flag's when no command
    was given (`--version` counts only as the whole argv, as in the old entry)."""
    from hermes.cli import table
    from hermes.cli.parser import node

    if path:
        spec = node(path)
        if not spec.is_new or invocation.root_options:
            raise _Legacy
        return spec.handler, spec.needs
    chosen = [target for dest, target in table.ROOT.flags.items() if dest != "version" and getattr(namespace, dest, None)]
    if not chosen:
        raise _Legacy
    return chosen[0], table.ROOT.needs


def _run_pm(invocation: Invocation) -> int:
    """`hermes [-p NAME] pm ...` is pm's own subtree (its parser, help and handlers), as in main,
    which routed it before building the command table. The launcher normally runs pm before this
    package is imported; this covers a venv's own `hermes` (dev worktrees, bundles)."""
    if invocation.profile is not None:
        os.environ["HERMES_HOME"] = str(_home(invocation, os.environ).path)
    from pm.cli import main as pm_main

    return pm_main(list(invocation.rest[1:]))


def _claim_or_hand_over(invocation: Invocation) -> None:
    """Hand over before importing anything more when the root rows already say it is old code's."""
    if invocation.profile_refused or invocation.session_flags:
        raise _Legacy
    if invocation.help:
        return
    if invocation.command_word is not None:
        row = top_rows().get(invocation.command_word)
        if row is None or not row.new:
            raise _Legacy
    elif not set(invocation.root_options) & _ROOT_FLAG_OPTIONS:
        raise _Legacy  # bare `hermes` and its launch flags: the chat REPL or TUI


def _home(invocation: Invocation, environ: Mapping[str, str]) -> Home:
    from hermes.core import home as homes

    sticky = not (_gateway_supervised(invocation.argv, environ) or "--ssh-session-token-file" in invocation.argv)
    try:
        home = homes.resolve(environ, invocation.profile, sticky=sticky)
    except (homes.InvalidProfileName, homes.ProfileMissing, LookupError, OSError):
        raise _Legacy from None
    if os.path.lexists(home.path / ".container-mode"):
        raise _Legacy  # NixOS container mode: the old entry runs every command inside the container
    homes.set_process_home(home)
    return home


def _gateway_supervised(argv: tuple[str, ...], environ: Mapping[str, str]) -> bool:
    """A supervised gateway child has a fixed profile, so it never follows the sticky profile
    (systemd/launchd/s6 markers; INVOCATION_ID only for gateway commands, since every descendant
    of a systemd service inherits it)."""
    if environ.get("HERMES_SUPERVISED_CHILD") or environ.get("HERMES_S6_SUPERVISED_CHILD"):
        return True
    if next((a for a in argv if not a.startswith("-")), None) == "gateway" and environ.get("INVOCATION_ID"):
        return True
    return any(environ.get(name, "").strip().lower() in _TRUE
               for name in ("HERMES_GATEWAY_EXTERNAL_SUPERVISOR", "HERMES_GATEWAY_PROFILE_PIN"))


def placeholders(home: Home, environ: Mapping[str, str]) -> dict[str, str]:
    """What help text names the home by: `home` as displayed (`~/...` under the account home, else
    as spelled), `home_path` in full."""
    from pathlib import Path

    account = environ.get("HOME") or str(Path.home())
    try:
        shown = "~/" + home.path.relative_to(account).as_posix()
    except ValueError:
        shown = str(home.path)
    return {"home": shown, "home_path": str(home.path)}


def _warn_if_pid1() -> None:
    if os.getpid() == 1:
        print("[hermes] WARNING: this process is PID 1 with no init above it (entrypoint override?). "
              "Orphaned child processes will not be reaped and will accumulate as zombies. Use the "
              "image's default ENTRYPOINT (docker/entrypoint-dispatch.sh) instead of overriding it, or "
              "run with `docker run --init` / `init: true` in Compose.", file=sys.stderr)


def _call(handler: str, invocation: Invocation, home: Home, environ: Mapping[str, str],
          namespace: argparse.Namespace) -> int:
    import importlib

    from hermes.cli.context import Context, Decline

    module_name, _, function = handler.partition(":")
    try:
        module = importlib.import_module(module_name)
    except ModuleNotFoundError as missing:
        # A handler built on a package another branch has not landed yet (`-z` on the agent).
        if (missing.name or "").startswith("hermes.") and importlib.util.find_spec(missing.name) is None:
            raise _Legacy from None
        raise
    try:
        return getattr(module, function)(Context(invocation, home, environ, namespace))
    except Decline:
        raise _Legacy from None


def _assert_new(status: int) -> int:
    if os.environ.get("HERMES_ASSERT_NEW") != "1":
        return status
    loaded = old_modules()
    if not loaded:
        return status
    print(f"HERMES_ASSERT_NEW: a new command imported old modules: {', '.join(loaded)}", file=sys.stderr)
    return ASSERT_FAILED


def old_modules() -> list[str]:
    """Imported modules that belong to the old tree: top-level names of the repository root that
    are not new packages, found where the repository keeps them."""
    root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.realpath(__file__)))))
    found = []
    for name, module in list(sys.modules.items()):
        if name.partition(".")[0] in NEW_PACKAGES:
            continue
        where = getattr(module, "__file__", None) or next(iter(getattr(module, "__path__", None) or ()), None)
        if where and os.path.realpath(where).startswith(root + os.sep) and not _in_environment(where):
            found.append(name)
    return sorted(found)


def _in_environment(path: str) -> bool:
    """Installed packages: a virtualenv inside the checkout is not the old tree."""
    real = os.path.realpath(path)
    return any(real.startswith(os.path.realpath(prefix) + os.sep) for prefix in {sys.prefix, sys.base_prefix})
