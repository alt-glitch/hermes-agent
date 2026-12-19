"""`hermes`: from argv to the handler of one command path.

Order: scan argv (`argv.scan`) -> resolve the profile home -> `hermes pm` (its own command
line) -> container routing -> argparse for the selected path only (help and usage errors are
printed here) -> the path's handler, imported only now. A path with no handler is a command this
build does not have yet: one line on stderr and exit `NOT_BUILT`; its help page still renders from the table.
"""

import os
import sys

from hermes.cli import stdio
from hermes.cli.argv import Invocation, scan

TYPE_CHECKING = False
if TYPE_CHECKING:
    import argparse
    from collections.abc import Mapping

    from hermes.cli.spec import CommandSpec
    from hermes.core.home import Home

_TRUE = frozenset({"1", "true", "yes", "on"})
_VERSION_ARGV = (("--version",), ("-V",))
# Inspecting profiles and reading stored history remain available. These commands
# start the profile or use its adapters, so refuse before discovery or migration.
_LOCAL_RUNS = {(), ("chat",), ("acp",), ("send",), ("cron", "run"), ("cron", "tick"), ("curator", "run"),
               ("kanban", "daemon"), ("kanban", "dispatch"), ("kanban", "specify"), ("kanban", "decompose")}
_GATEWAY_RUNS = {("gateway",), ("gateway", "run"), ("serve",)}


class _Exit(Exception):
    def __init__(self, status: int) -> None:
        super().__init__(status)
        self.status = status


def main() -> int:
    try:
        return run(scan(sys.argv[1:]), os.environ)
    except _Exit as done:
        return done.status


def run(invocation: Invocation, environ: Mapping[str, str]) -> int:
    if invocation.profile_refused is not None:
        _refuse_profile(invocation.profile_refused)
    home = _home(invocation, environ)
    stdio.prepare()
    _warn_if_pid1()
    if invocation.rest[:1] == ("pm",):
        return _pm(home, list(invocation.rest[1:]))
    if os.path.lexists(home.path / ".container-mode"):
        from hermes.cli import container

        container.route(home, environ, invocation.argv)  # returns only when the home is served here
    from hermes.cli import file_log

    if not invocation.help and invocation.rest in _VERSION_ARGV:
        from types import SimpleNamespace  # argparse is not needed to know this argv

        from hermes.cli import table

        file_log.start(home, environ, invocation.command_word, config_ignored=_ignores_config(invocation, environ))
        return _call(table.ROOT.flags["version"], invocation, home, environ, SimpleNamespace(version=True))
    # Before the log files exist, as `main` applies the sources while it imports: a source's warning (a failed
    # helper, a dropped endpoint) reaches the terminal, not only agent.log.
    _report_secret_sources(home, environ)
    file_log.start(home, environ, invocation.command_word, config_ignored=_ignores_config(invocation, environ))
    if invocation.command_word is not None and not invocation.command_path:
        _trust_the_os_store()
        code = _plugin_command(invocation, home, environ)
        if code is not None:
            return code
        from hermes.plugins import left_out_command

        if reason := left_out_command(invocation.command_word):   # `hermes mcp-serve`, `hermes import-agent`
            print(reason)
            return 1
    from hermes.cli.parser import node, parse

    namespace, path = parse(list(invocation.rest), lambda: placeholders(home, environ),
                            lambda prog, value: _unknown_hint(prog, value, home))
    spec = node(path)
    if path in _LOCAL_RUNS or path in _GATEWAY_RUNS:
        from hermes.core.profiles.ownership import marker

        if owner := marker(home):
            print(owner.message(), file=sys.stderr)
            return 78 if path in _GATEWAY_RUNS else 1
    if profile := getattr(namespace, "cpu_profile", None):
        return _profiled(profile, invocation, home, environ, spec, namespace)
    return _dispatch(invocation, home, environ, spec, namespace)


def _ignores_config(invocation: Invocation, environ: Mapping[str, str]) -> bool:
    """`--ignore-user-config` or `--safe-mode` anywhere before `--` (the root's or `chat`'s), or the environment's
    `HERMES_IGNORE_USER_CONFIG=1`: known before argparse runs."""
    words = invocation.rest[:invocation.rest.index("--")] if "--" in invocation.rest else invocation.rest
    flags = {"--ignore-user-config", "--safe-mode"}
    return environ.get("HERMES_IGNORE_USER_CONFIG") == "1" or not flags.isdisjoint(words)


def _profiled(profile: str, invocation: Invocation, home: Home, environ: Mapping[str, str],
              spec: CommandSpec, namespace: argparse.Namespace) -> int:
    """--cpu-profile records this process. Write both reports even on an early exit."""
    import cProfile
    import pstats
    from pathlib import Path

    try:
        target = Path(profile).expanduser()
        if not target.is_absolute():
            target = home.path / "logs" / "profiles" / target
        target = target.resolve()
        target.parent.mkdir(parents=True, exist_ok=True)
    except (OSError, RuntimeError) as error:
        print(f"Cannot start CPU profiling: {error}", file=sys.stderr)
        return 1
    print(f"CPU profiling enabled: {target}", file=sys.stderr)
    recorder = cProfile.Profile()
    try:
        return recorder.runcall(_dispatch, invocation, home, environ, spec, namespace)
    finally:
        try:
            recorder.dump_stats(str(target))
            with target.with_suffix(target.suffix + ".txt").open("w", encoding="utf-8") as summary:
                pstats.Stats(recorder, stream=summary).sort_stats("cumulative").print_stats(80)
        except OSError as error:
            print(f"Failed to write CPU profile: {error}", file=sys.stderr)


def _dispatch(invocation: Invocation, home: Home, environ: Mapping[str, str],
              spec: CommandSpec, namespace: argparse.Namespace) -> int:
    handler, what = _handler(spec, namespace)
    from hermes.cli.context import user_config_ignored

    if user_config_ignored(namespace, environ) and not _runs_without_config(spec, namespace):
        sys.stderr.write("Error: config.yaml is ignored in this run (--ignore-user-config, --safe-mode): "
                         "start Hermes without it to change settings\n")
        return 1
    if handler is None:
        return _not_built(what)
    ignored = user_config_ignored(namespace, environ)
    if not ignored and spec.migrate_config:
        from hermes.services.config_upgrade import on_start

        on_start(home, environ)
    shape = spec.shape if handler == spec.handler else None   # a root flag's handler (`-z`) takes the namespace
    args = shape.parse(namespace) if shape is not None else namespace
    _trust_the_os_store()
    return _call(handler, invocation, home, environ, args, config_ignored=ignored)


def _trust_the_os_store() -> None:
    """truststore under every SSL context of the process before a handler imports a client library (as `main`'s
    launcher does): a library that captured the stdlib `SSLContext` before the injection and builds one after it
    (urllib3, botocore) would recurse in its setters. `--version` and help pages never pay for it."""
    from hermes.core import tls

    tls.install()


def _plugin_command(invocation: Invocation, home: Home, environ: Mapping[str, str]) -> int | None:
    """`hermes <word>` where *word* is no built-in command: an enabled plugin's `[[cli]]` command, else None
    (argparse then reports the unknown word as before)."""
    from hermes.plugins.bindings.cli import route

    assert invocation.command_word is not None
    position = invocation.command_index
    assert position is not None
    words = list(invocation.rest)
    # Preserve launch options on either side of the verb. Its own parser owns
    # defaults and repeated flags just as when all flags follow the verb.
    leading = words[:position]
    if leading and leading[-1] == "--":
        leading.pop()
    return route(home, environ, invocation.command_word, leading + words[position + 1:])


def _handler(spec: CommandSpec, namespace: argparse.Namespace) -> tuple[str | None, str]:
    """The handler argparse's answer selects and how to name it: a command's, or with no command
    a root flag's (`-z`), else the chat REPL's (the root row's own)."""
    if spec.path:
        return spec.handler, "hermes " + " ".join(spec.path)
    for dest, target in spec.flags.items():
        if dest != "version" and getattr(namespace, dest, None):
            return target, f"hermes --{dest}"
    launch = next((flag for flag in ("tui", "worktree") if getattr(namespace, flag, None)), None)
    return spec.handler, f"hermes --{launch}" if launch else "hermes (the chat REPL)"


def _runs_without_config(spec: CommandSpec, namespace: argparse.Namespace) -> bool:
    if isinstance(spec.config_free, tuple):
        return not any(getattr(namespace, dest, None) for dest in spec.config_free)
    return spec.config_free


def _refuse_profile(raw: str) -> None:
    from hermes.core.home import InvalidProfileName

    sys.stderr.write(f"Error: {InvalidProfileName(raw)}\nRun `hermes profile list` to see your profiles.\n")
    raise _Exit(2)


def _home(invocation: Invocation, environ: Mapping[str, str]) -> Home:
    from hermes.core import home as homes

    sticky = not (_gateway_supervised(invocation.argv, environ) or "--ssh-session-token-file" in invocation.argv)
    try:
        home = homes.resolve(environ, invocation.profile, sticky=sticky)
    except homes.ProfileMissing as missing:
        if not (missing.from_sticky and _recovers_from_stale_sticky(invocation)):
            sys.stderr.write(f"Error: {missing}\n")
            raise _Exit(1) from None
        sys.stderr.write(f"Warning: saved profile '{missing.profile}' no longer exists; "
                         "running this recovery command in the default profile.\n")
        home = homes.resolve(environ, "default", sticky=False)
    except homes.InvalidProfileName as refused:
        sys.stderr.write(f"Error: {refused}\n")
        raise _Exit(1) from None
    homes.set_process_home(home)
    return home


def _recovers_from_stale_sticky(invocation: Invocation) -> bool:
    """The ways out of a sticky profile that was deleted, which must still run (in the default
    profile): `profile list`, `profile use default`, and an `uninstall` that keeps user data."""
    if invocation.command_index is None:
        return False
    words = list(invocation.rest[invocation.command_index:])
    if words[:2] == ["profile", "list"]:
        return True
    if words[:2] == ["profile", "use"]:
        return len(words) > 2 and words[2].casefold() == "default"
    if words[:1] != ["uninstall"]:
        return False
    from hermes.cli.parser import node
    from hermes.cli.spec import Arg

    options = [f for a in node(("uninstall",)).arguments if isinstance(a, Arg) for f in a.flags if f.startswith("--")]
    for word in words[1:]:
        flag = word.partition("=")[0]
        if word.startswith("--") and len(flag) > 2:
            named = [o for o in options if o == flag] or [o for o in options if o.startswith(flag)]
            if len(named) != 1 or named[0] in ("--data", "--full"):
                return False  # wipes user data, or argparse would refuse the abbreviation
    return True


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
    from hermes.core.home import account_home

    account = str(account_home(environ))
    try:
        shown = "~/" + home.path.relative_to(account).as_posix()
    except ValueError:
        shown = str(home.path)
    return {"home": shown, "home_path": str(home.path)}


def _unknown_hint(prog: str, value: str, home: Home) -> str:
    """For `hermes <name>` where *name* is a memory plugin in the catalog that is not installed:
    its command appears once it is, so say how to install it."""
    import re

    from hermes.core.paths import shipped_resources

    if prog != "hermes" or not re.fullmatch(r"[a-z0-9_-]{1,64}", value) or (home.path / "plugins" / value).is_dir():
        return ""
    entry = shipped_resources() / "plugin-catalog" / f"{value}.yaml"
    try:
        memory = "\ncategory: memory\n" in "\n" + entry.read_text(encoding="utf-8")
    except OSError:
        return ""
    if not memory:
        return ""
    from hermes.plugins import left_out

    if reason := left_out(value):
        return reason
    install = _command_for(home, f"plugins install {value}")
    return f"The '{value}' memory plugin is not installed. Install it with: {install}"


def _command_for(home: Home, command: str) -> str:
    """`hermes <command>` aimed at *home*: `-p` is left out only for the default profile while no
    sticky profile is set, since a bare command targets the sticky profile."""
    from hermes.core.home import ProfileStore

    if home.profile.is_default and ProfileStore(home.root).read_sticky() is None:
        return f"hermes {command}"
    return f"hermes -p {home.profile.name} {command}"


def _warn_if_pid1() -> None:
    if os.getpid() == 1:
        print("[hermes] WARNING: this process is PID 1 with no init above it (entrypoint override?). "
              "Orphaned child processes will not be reaped and will accumulate as zombies. Use the "
              "image's default ENTRYPOINT (docker/entrypoint-dispatch.sh) instead of overriding it, or "
              "run with `docker run --init` / `init: true` in Compose.", file=sys.stderr)


def _pm(home: Home, argv: list[str]) -> int:
    """`hermes pm ...` is the runtime provisioner's own command line (`pm.cli`, standard library only,
    independent of `hermes`); it runs on this host even in container mode and learns the profile home
    from `HERMES_HOME`, the one interface it reads."""
    import importlib.util

    if importlib.util.find_spec("pm") is None:
        return _not_built("hermes pm")
    from pm.cli import main as pm_main

    os.environ["HERMES_HOME"] = str(home.path)
    return pm_main(argv)


def _not_built(what: str) -> int:
    from hermes.cli.context import NOT_BUILT, not_built_message

    sys.stderr.write(not_built_message(what))
    return NOT_BUILT


def _report_secret_sources(home: Home, environ: Mapping[str, str]) -> None:
    """`main`'s start-up report of the home's secret sources on stderr, before anything a command, its help or its
    usage error prints (`main` applies the sources while it imports, whatever the arguments: even with
    `--ignore-user-config`; only `--version` answers first). A config.yaml that never names `secrets` switches no
    source on, so most starts never load them."""
    try:
        named = b"secrets" in (home.path / "config.yaml").read_bytes()
    except OSError:
        return
    if named:
        from hermes.cli.commands.config.effective import source_report

        for line in source_report(home, environ):
            print(line, file=sys.stderr)


def _call(handler: str, invocation: Invocation, home: Home, environ: Mapping[str, str],
          args: object, *, config_ignored: bool = False) -> int:
    import importlib

    from hermes.cli.context import Context, NotBuilt

    module_name, _, function = handler.partition(":")
    try:
        context = Context(invocation, home, environ, args, config_ignored)
        return getattr(importlib.import_module(module_name), function)(context)
    except NotBuilt as missing:
        return _not_built(missing.what)
    except Exception as error:
        from hermes.store import HistoryMissing, SchemaMismatch  # only on the failure path

        if not isinstance(error, (SchemaMismatch, HistoryMissing)):
            raise
        # A database this version cannot open (written by a newer Hermes, or not one of ours), or a session
        # whose messages are missing from it: the message says which and what to do; nothing was changed.
        sys.stderr.write(f"Error: {error}\n")
        return 1
