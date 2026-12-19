"""One checkout and what makes it runnable: git, the tree's own `pm install`, its launcher.

Standard library only: the bridge imports this in an interpreter started with `-I -S`, before any
environment of the new tree exists.
"""

import json
import os
import shlex
import subprocess
import sys
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import NamedTuple

from hermes.core.units import Seconds, seconds

Say = Callable[[str], None]

#: Present in every launcher this tree's pm writes, absent from `main`'s: how a launcher is told apart.
NEW_LAUNCHER_MARK = "pm.environments.boot"
#: Environment variables of the interpreter that ran the old code, never inherited by the new tree's.
_FOREIGN = ("PYTHONPATH", "PYTHONHOME", "VIRTUAL_ENV", "PYTHONSTARTUP", "__PYVENV_LAUNCHER__")


class Outcome(NamedTuple):
    ok: bool
    detail: str
    #: Done, but later: a gateway busy with live work restarts on the new code once it is idle.
    pending: bool = False

    @property
    def mark(self) -> str:
        return "↻" if self.pending else "✓" if self.ok else "⚠"


#: git's automatic housekeeping runs in the foreground of the call that triggers it, or not at all.
# The new build preparing every profile's plugin packages (a playwright is large): applied, as the install's own,
# once the step's output has ended.
_PLUGINS_TIMEOUT = seconds(1800)
# Every profile's config migration: file edits, applied as the plugins step's.
_CONFIGS_TIMEOUT = seconds(600)
_NO_DETACH = ("-c", "gc.autoDetach=false", "-c", "maintenance.auto=false")


class Tree(NamedTuple):
    """A source checkout: the directory holding `pyproject.toml`, `src/` and `.git`."""

    root: Path

    @property
    def launcher(self) -> Path:
        return self.root / ".hermes" / "bin" / ("hermes.cmd" if os.name == "nt" else "hermes")

    def git(
        self, *args: str, timeout: float = 120, env: Mapping[str, str] | None = None
    ) -> subprocess.CompletedProcess[str]:
        """git in this checkout, in this process's environment or, given `env`, in that one whole. It never
        forks a detached gc or maintenance child (`main` ea665a911d): one would keep writing into `.git`
        after the update ends, under the next update or an uninstall removing the checkout."""
        return subprocess.run(
            ["git", "-c", "core.hooksPath=", *_NO_DETACH, *args],
            cwd=self.root,
            capture_output=True,
            text=True,
            timeout=timeout,
            stdin=subprocess.DEVNULL,
            check=False,
            env=None if env is None else dict(env),
        )

    def head(self) -> str | None:
        done = self.git("rev-parse", "--verify", "HEAD")
        return done.stdout.strip() if done.returncode == 0 else None

    def short(self, commit: str | None = None) -> str:
        done = self.git("rev-parse", "--short=10", commit or "HEAD")
        return done.stdout.strip() if done.returncode == 0 else (commit or "?")[:10]

    def enclosing(self) -> str | None:
        """The other repository git resolves this checkout to, or None when git sees the checkout itself (or
        cannot run). With a damaged `.git`, git walks up to the nearest enclosing repository (a home directory
        kept in git), and every stash, reset and lock of the update would land there (`main` #146032)."""
        top = self.git("rev-parse", "--show-toplevel")
        found = top.stdout.strip()
        if top.returncode != 0 or not found:
            return None
        return None if _same(found, self.root) else found

    def rejected_by_git(self, stderr: str) -> bool:
        """A fetch failed because git cannot open the checkout itself, not because of its remote (git says
        `fatal: not a git repository` for a broken remote too, so the checkout must also fail to resolve)."""
        if not any(line.startswith("fatal: not a git repository") for line in stderr.splitlines()):
            return False
        top = self.git("rev-parse", "--show-toplevel")
        return top.returncode != 0 or not _same(top.stdout.strip(), self.root)

    def damaged(self) -> str:
        """`main`'s repair for a checkout git rejects: the installer pointed at THIS checkout (a bare one-liner
        would rebuild the default directory and leave a `--dir` install broken)."""
        if sys.platform == "win32":
            quoted = "'" + str(self.root).replace("'", "''") + "'"
            repair = ("& ([scriptblock]::Create((irm https://hermes-agent.nousresearch.com/install.ps1)))"
                      f" -InstallDir {quoted}")
        else:
            repair = ("curl -fsSL https://hermes-agent.nousresearch.com/install.sh | bash -s -- --dir "
                      f"{shlex.quote(str(self.root))}")
        return (f"This Hermes checkout's git data is damaged (git no longer recognizes {self.root / '.git'}), so it"
                " cannot be updated in place.\n  Run the installer again to repair it; it moves the damaged checkout"
                f" aside and keeps your config and chats:\n    {repair}")

    def is_new(self) -> bool:
        """This checkout holds the rewrite (its pm under `src/`), not `main`."""
        return (self.root / "src" / "pm" / "__init__.py").is_file()

    def launcher_is_new(self) -> bool:
        try:
            return NEW_LAUNCHER_MARK in self.launcher.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return False

    def install(self, python: str, environ: Mapping[str, str], say: Say, timeout: float = 3600) -> Outcome:
        """Run this tree's own `pm install` (tools, the Python environment, the launcher), the step a
        fresh install runs, streaming its output. `python` is any CPython that can run pm (stdlib)."""
        code = "import sys; sys.path.insert(0, sys.argv[1]); from pm.cli import main; sys.exit(main(['install']))"
        ran = self._stream([python, "-I", "-c", code, str(self.root / "src")], environ, say, seconds(timeout))
        if isinstance(ran, str):
            return Outcome(False, f"could not run the new version's installer: {ran}")
        code_, lines = ran
        if code_ != 0:
            said = [line.strip() for line in lines if line.strip()]
            last = next((line for line in reversed(said) if line.startswith("error")), said[-1] if said else "")
            return Outcome(False, f"the new version's installer exited {code_}" + (f": {last}" if last else ""))
        return Outcome(True, "installed")

    def prepare_plugins(self, home: Path, environ: Mapping[str, str], say: Say) -> Outcome:
        """The new version prepares the enabled plugins' Python packages it has not prepared, in every profile of
        *home*'s data root (`hermes update --prepare-plugins`), so no gateway or chat start has to. Never fails an
        update (`main`'s rule: a plugin that cannot be prepared stays off with its reason)."""
        ran = self._stream([str(self.launcher), "update", "--prepare-plugins"],
                           {**environ, "HERMES_HOME": str(home)}, say, _PLUGINS_TIMEOUT)
        if isinstance(ran, str):
            return Outcome(False, f"plugin packages not prepared: {ran}")
        if ran[0] != 0:
            return Outcome(False, f"plugin packages not prepared: `hermes update --prepare-plugins` exited {ran[0]}")
        return Outcome(True, "plugin packages prepared")

    def migrate_configs(self, home: Path, environ: Mapping[str, str], say: Say) -> Outcome:
        """The new version migrates every profile's config.yaml of *home*'s data root (`hermes update
        --migrate-configs`), its lines said as it prints them (`main`'s screen). Exit 1: the invoking profile's
        migration is owed (said by the child); never a failed update."""
        ran = self._stream([str(self.launcher), "update", "--migrate-configs"],
                           {**environ, "HERMES_HOME": str(home)}, say, _CONFIGS_TIMEOUT, indent="")
        if isinstance(ran, str):
            say(f"  ⚠ Update follow-up 'config_migration' did not finish: {ran} "
                "(the next launch or `hermes update` retries it)")
            return Outcome(False, f"config migration did not run: {ran}")
        if ran[0] != 0:
            return Outcome(False, f"config migration owed: `hermes update --migrate-configs` exited {ran[0]}")
        return Outcome(True, "every profile's config.yaml at this version")

    def sync_skills(self, home: Path, environ: Mapping[str, str], say: Say) -> Outcome:
        """The new version's bundled skills synced into every profile of *home*'s data root (`hermes update
        --sync-skills`), its lines said as it prints them. Never a failed update."""
        ran = self._stream([str(self.launcher), "update", "--sync-skills"], {**environ, "HERMES_HOME": str(home)},
                           say, _CONFIGS_TIMEOUT, indent="")
        if isinstance(ran, str):
            say(f"  ⚠ Skills sync during update failed: {ran}")
            return Outcome(False, f"skills sync did not run: {ran}")
        if ran[0] != 0:
            return Outcome(False, f"`hermes update --sync-skills` exited {ran[0]}")
        return Outcome(True, "every profile's bundled skills at this version")

    def complete_from_main(self, home: Path, snapshots: Mapping[str, object], environ: Mapping[str, str],
                           say: Say) -> Outcome:
        """The first update from `main`: the new version does what `main`'s completion did once its code moved
        (`hermes update --complete-from-main`: the state.db guard, every profile's config pass, the Relay
        migration, the safety nets against `main`'s own pre-update *snapshots*), its lines said as it prints them.
        Never a failed update."""
        ran = self._stream([str(self.launcher), "update", "--complete-from-main", json.dumps(dict(snapshots))],
                           {**environ, "HERMES_HOME": str(home)}, say, _CONFIGS_TIMEOUT, indent="")
        if isinstance(ran, str):
            say(f"  ⚠ Update follow-up 'config_migration' did not finish: {ran} "
                "(the next launch or `hermes update` retries it)")
            return Outcome(False, f"the completion did not run: {ran}")
        if ran[0] != 0:
            return Outcome(False, f"`hermes update --complete-from-main` exited {ran[0]}")
        return Outcome(True, "every profile checked and migrated")

    def _stream(self, command: list[str], environ: Mapping[str, str], say: Say,
                timeout: Seconds, indent: str = "  ") -> tuple[int, list[str]] | str:
        """Run *command* in this checkout, each output line said as it comes (under *indent*): (exit code,
        lines), or why it could not run."""
        lines: list[str] = []
        try:
            with subprocess.Popen(
                command,
                cwd=self.root,
                env=clean_environment(environ),
                text=True,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                errors="replace",
            ) as process:
                assert process.stdout is not None
                for line in process.stdout:
                    lines.append(line.rstrip("\n"))
                    say(indent + line.rstrip("\n"))
                return process.wait(timeout=timeout), lines
        except (OSError, subprocess.SubprocessError) as error:
            return str(error)

    def answers(self, environ: Mapping[str, str], timeout: float = 120) -> Outcome:
        """The installed launcher starts and runs a command that loads the CLI and resolves the home. Not its
        config.yaml: every start migrates it, and the update's own pass (`migrate_configs`) migrates and reports
        it once this answers (`main`'s launchers take `--ignore-user-config` too, so a rollback checks the same).
        """
        try:
            done = subprocess.run(
                [str(self.launcher), "--ignore-user-config", "config", "path"],
                cwd=self.root,
                env=clean_environment(environ),
                capture_output=True,
                text=True,
                timeout=timeout,
                stdin=subprocess.DEVNULL,
                check=False,
                errors="replace",
            )
        except (OSError, subprocess.SubprocessError) as error:
            return Outcome(False, f"`hermes` did not start: {error}")
        if done.returncode != 0:
            tail = (done.stderr.strip() or done.stdout.strip()).splitlines()[-1:] or [""]
            return Outcome(False, f"`hermes config path` exited {done.returncode}: {tail[0]}")
        return Outcome(True, done.stdout.strip())


def _same(found: str, root: Path) -> bool:
    return os.path.normcase(os.path.realpath(found)) == os.path.normcase(os.path.realpath(root))


def clean_environment(environ: Mapping[str, str]) -> dict[str, str]:
    return {key: value for key, value in environ.items() if key not in _FOREIGN}


def current_python() -> str:
    return sys.executable


def running_gateway_pid(home: Path) -> int | None:
    """The pid of a gateway this home runs (`gateway_state.json` says running, or draining toward a restart
    or stop it has not reached yet, and the process exists)."""

    try:
        state = json.loads((home / "gateway_state.json").read_text(encoding="utf-8"))
    except OSError, ValueError:
        return None
    pid = state.get("pid") if isinstance(state, dict) else None
    if not isinstance(state, dict) or not isinstance(pid, int):
        return None
    if state.get("gateway_state") not in ("running", "draining"):
        return None
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return None
    except PermissionError:
        pass  # alive under another user
    return pid


#: `hermes gateway restart`'s EX_TEMPFAIL: the gateway's live work outlasted the command's wait; it keeps
#: serving and starts its own successor once idle (`main`'s restart left pending, never stopped).
_RESTARTS_WHEN_IDLE = 75


def restart_gateway(
    launcher: Path, home: Path, environ: Mapping[str, str], *, interrupt: bool = False
) -> Outcome | None:
    """Restart the gateway `home` runs on the code `launcher` starts; None when none runs. `interrupt`
    (`hermes update --force`): live turns are interrupted instead of the restart refusing while they run.

    The call agreed with the gateway lead (`plans/gateway.md`, "From services ... round 2"): the new
    tree.s `hermes gateway restart --detach` with that home, which also stops a gateway `main` started."""
    if running_gateway_pid(home) is None:
        return None
    try:
        done = subprocess.run(
            # no service: the replacement starts in the background
            [str(launcher), "gateway", "restart", "--detach", *(["--interrupt"] if interrupt else [])],
            env={**clean_environment(environ), "HERMES_HOME": str(home)},
            capture_output=True,
            text=True,
            timeout=300,
            stdin=subprocess.DEVNULL,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        return Outcome(False, f"The gateway did not restart ({error}); run `hermes gateway restart`.")
    if done.returncode == _RESTARTS_WHEN_IDLE:
        return Outcome(True, "Gateway still running live work — left running; it restarts itself on the new code "
                             "once idle. `hermes update --force` stops it now.", pending=True)
    if done.returncode != 0:
        return Outcome(False, "The gateway did not restart; run `hermes gateway restart`.")
    return Outcome(True, "Gateway restarted on the new version")


def restart_gateways(launcher: Path, root: Path, environ: Mapping[str, str], *,
                     interrupt: bool = False) -> list[tuple[str, Outcome]]:
    """Every gateway running under the data root restarted once on the new code (`main`'s fleet restart):
    the default profile's (which serves the others) first, then any profile that runs its own. A process
    two homes name is restarted through the first."""
    profiles = root / "profiles"
    homes = [("default", root), *((p.name, p) for p in sorted(profiles.iterdir()) if p.is_dir())] if profiles.is_dir() \
        else [("default", root)]
    seen: set[int] = set()
    restarted: list[tuple[str, Outcome]] = []
    for name, home in homes:
        pid = running_gateway_pid(home)
        if pid is None or pid in seen:
            continue
        seen.add(pid)
        outcome = restart_gateway(launcher, home, environ, interrupt=interrupt)
        if outcome is not None:
            restarted.append((name, outcome))
    return restarted
