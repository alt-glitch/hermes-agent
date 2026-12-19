"""`hermes uninstall` (keep data, the default) and `--full`: remove an installed git checkout and what the
installers put around it (`main`'s `_perform_uninstall`), in `main`'s order:

    stop and unregister the gateway (macOS: every gateway LaunchAgent) -> PATH lines the old installer
    wrote (Windows: the user PATH and the HERMES_HOME / HERMES_GIT_BASH_PATH variables) -> the `hermes`
    command -> node links into the home ->
    the desktop app's footprint -> caches outside the home -> the checkout -> (Windows) `main`'s
    PortableGit, Node and gateway-service copies -> runtime trees an old install left in the home ->
    (full) named profiles if asked, then the home

The gateways go first, through the checkout's own launcher, while it still runs. Keep-data leaves the
home, the dependency environments and the tool store (a reinstall at the same path reuses them);
`--full` removes the home, and other profiles only when the person said so.
"""

import contextlib
import os
import shlex
import shutil
import signal
import socket
import stat
import subprocess
import sys
import time
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path, PureWindowsPath
from typing import NamedTuple, Protocol

from hermes.core import paths
from hermes.services.uninstall import desktop

if sys.platform == "win32":
    import winreg

Say = Callable[[str], None]
#: What `main`'s install.ps1 put under the home and on the user PATH (PortableGit's cmd, bin and usr\bin, Node,
#: an old venv, the checkout), matched as directory prefixes (`main` `_hermes_path_markers`).
_MAIN_PATH_DIRS = ("hermes-agent", "git", "node", "venv")
#: `main`'s Windows installer tooling in the home: not data, so it goes in either mode (`main`
#: `remove_portable_tooling_windows`, ~200 MB).
_MAIN_TOOLING = ("git", "node", "gateway-service")
#: Every gateway LaunchAgent, under both label schemes `main` installed (`ai.hermes.gateway*`, and the older
#: builds' `io.nousresearch.hermes-agent.gateway*`): each runs this checkout's code, so none survives it (a stale
#: agent kept respawning a gateway after the code was gone, `main` #62209).
_LAUNCH_AGENTS = ("ai.hermes.gateway*.plist", "io.nousresearch.hermes-agent.gateway*.plist")
#: User variables `main`'s install.ps1 set.
_MAIN_VARIABLES = ("HERMES_HOME", "HERMES_GIT_BASH_PATH")
_RC_FILES = (".bashrc", ".bash_profile", ".profile", ".zshrc", ".zprofile")
_COMMANDS = ("hermes", "hermes-acp", "hermes-agent")


class UserEnvironment(Protocol):
    """The user-scope environment variables (Windows: `HKCU\\Environment`), read and written raw: a
    `%VARIABLE%` inside stays unexpanded and the value keeps its registry type."""

    def read(self, name: str) -> tuple[str, int] | None: ...
    def write(self, name: str, value: str, kind: int) -> None: ...
    def delete(self, name: str) -> None: ...


class _Registry:
    """`HKCU\\Environment` through `winreg` (no subprocess: works under Constrained Language Mode, as `main`)."""

    def read(self, name: str) -> tuple[str, int] | None:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment", 0, winreg.KEY_READ) as key:
            try:
                value, kind = winreg.QueryValueEx(key, name)
            except FileNotFoundError:
                return None
        return str(value), int(kind)

    def write(self, name: str, value: str, kind: int) -> None:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment", 0, winreg.KEY_WRITE) as key:
            winreg.SetValueEx(key, name, 0, kind, value)

    def delete(self, name: str) -> None:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment", 0, winreg.KEY_WRITE) as key:
            winreg.DeleteValue(key, name)


def user_environment() -> UserEnvironment | None:
    """This account's user environment on Windows; None elsewhere (nothing there to edit)."""
    return _Registry() if sys.platform == "win32" else None


class Profile(NamedTuple):
    name: str
    path: Path
    alias: Path | None  # the `hermes -p <name>` wrapper on PATH, if there is one


class Install(NamedTuple):
    """One git install: its checkout, the home being uninstalled, the data root and the account."""

    code: Path
    home: Path
    root: Path
    account: Path
    environ: Mapping[str, str]
    platform: str = sys.platform

    @property
    def launcher(self) -> Path:
        return self.code / ".hermes" / "bin" / ("hermes.cmd" if self.platform == "win32" else "hermes")


def perform(install: Install, say: Say, *, full: bool, profiles: Sequence[Profile] = (),
            registry: UserEnvironment | None = None) -> bool:
    """Every step, each one saying what it removed; a step that fails says so and the next runs. False when
    the home a full uninstall promised to remove survives (`main` 3b62a68d95: never reported as complete).
    *registry*: the user environment a Windows install edits (`user_environment()`)."""
    say("→ Checking for running gateway...")
    stopped = stop_gateways(install, None, say) | any([stop_gateways(install, p.name, say) for p in profiles])
    if install.platform == "darwin":
        for plist in remove_launch_agents(install):
            say(f"✓ Removed macOS gateway service ({plist})")
            stopped = True
    if not stopped:
        say("→ No gateway service or processes found")
    _step(say, "Removing PATH entries from shell configs...", lambda: strip_rc_paths(install.account),
          "Updated {}", "No PATH entries found to remove in shell rc files")
    if install.platform == "win32":
        _step(say, "Removing PATH entries from Windows User environment...",
              lambda: strip_windows_path(install, registry),
              "Removed from User PATH: {}", "No Hermes-owned PATH entries in User environment")
        _step(say, "Removing HERMES_HOME / HERMES_GIT_BASH_PATH User env vars...",
              lambda: remove_windows_variables(registry, say),
              "Removed User env var: {}", "No Hermes-set User env vars to remove")
    _step(say, "Removing hermes command...", lambda: remove_commands(install), "Removed {}", "No wrapper script found")
    if install.platform == "win32":
        _step(say, "Removing Windows hermes launchers...", lambda: remove_windows_launchers(install, say),
              "Removed {}", "No Windows hermes launchers found")
    _step(say, "Removing Hermes-managed node/npm/npx symlinks...", lambda: remove_node_links(install),
          "Removed {}", "No Hermes-managed node/npm/npx symlinks found")
    say("→ Removing desktop Chat GUI artifacts...")
    try:
        desktop.uninstall(install.root, install.account, install.environ, say, remove_userdata=full,
                          platform=install.platform)
    except OSError as error:
        say(f"⚠ Could not remove desktop GUI artifacts: {error}")
    _step(say, "Removing app caches and leftovers outside the install...", lambda: remove_leftovers(install, full),
          "Removed {}", "No app caches or leftovers found")
    say("→ Removing installation directory...")
    stop_git_housekeeping(install.code, say)
    code_gone = _rmtree(install.code, say)
    if install.platform == "win32":
        _step(say, "Removing Windows installer artifacts (PortableGit, Node, gateway-service)...",
              lambda: remove_windows_tooling(install), "Removed {}", "No Windows installer artifacts to remove")
    _step(say, "Removing managed runtime trees...", lambda: remove_legacy_runtimes(install.home),
          "Removed {}", "No legacy runtime trees to remove")
    if not code_gone:  # said above with git's or the OS's reason; never reported as a finished uninstall
        # The `hermes` command is gone by now, so the way out is the folder itself.
        say(f"⚠ Uninstall did not finish: the code is still present in {install.code}. Remove it with:")
        say(f"    rm -rf {shlex.quote(str(install.code))}")
        return False
    if not full:
        say(f"→ Keeping configuration and data in {install.home}")
        return True
    for profile in profiles:
        say(f"→ Uninstalling profile '{profile.name}'...")
        if profile.alias is not None:
            try:
                profile.alias.unlink()
                say(f"✓   Removed alias {profile.alias}")
            except OSError as error:
                say(f"⚠   Could not remove alias {profile.alias}: {error}")
        _rmtree(profile.path, say, indent="  ")
    if remove_home(install, say, keep_profiles=not profiles):
        return True
    # The checkout and the command are gone already: an orphaned home must not be called a success.
    say(f"⚠ Uninstall did not finish: Hermes data is still present in {install.home}")
    return False


def _step(say: Say, label: str, remove: Callable[[], Sequence[object]], done: str, none: str) -> None:
    say(f"→ {label}")
    removed = remove()
    for item in removed:
        say(f"✓ {done.format(item)}")
    if not removed:
        say(f"→ {none}")


def stop_gateways(install: Install, profile: str | None, say: Say) -> bool:
    """Stop the gateway of the home (or of a named profile) and remove its login service, through the
    checkout's own launcher (`main` shells out too: service names derive from the home), passing on what
    it says it did. True when it stopped or removed something."""
    if not install.launcher.exists():
        return False
    acted = False
    environ = {**install.environ, "HERMES_HOME": str(install.home)}
    for verb in ("stop", "uninstall"):
        argv = [str(install.launcher), *(["-p", profile] if profile else []), "gateway", verb]
        try:
            done = subprocess.run(argv, env=environ, capture_output=True, text=True, timeout=120,
                                  stdin=subprocess.DEVNULL, check=False, errors="replace")
        except (OSError, subprocess.TimeoutExpired):
            continue
        said = [line.strip() for line in done.stdout.splitlines() if line.lstrip().startswith("✓")]
        for line in said:
            say(f"{line} ({profile})" if profile else line)
        acted |= done.returncode == 0 and bool(said)
    return acted


def remove_launch_agents(install: Install) -> list[Path]:
    """macOS: every gateway LaunchAgent of the account booted out (the Aqua and the per-user domain, whichever holds
    the job, then the legacy `unload`) before its plist goes, so launchd never respawns a job whose plist is gone
    (`main` `_remove_launchd_gateway`). Unverified on this host (no macOS)."""
    agents = install.account / "Library" / "LaunchAgents"
    try:
        found = sorted({plist for pattern in _LAUNCH_AGENTS for plist in agents.glob(pattern)})
    except OSError:
        return []
    removed: list[Path] = []
    for plist in found:
        uid = os.getuid()
        for args in (("bootout", f"gui/{uid}/{plist.stem}"), ("bootout", f"user/{uid}/{plist.stem}"),
                     ("unload", str(plist))):
            with contextlib.suppress(OSError, subprocess.TimeoutExpired):
                subprocess.run(["launchctl", *args], env=dict(install.environ), capture_output=True, timeout=30,
                               stdin=subprocess.DEVNULL, check=False)
        try:
            plist.unlink()
        except OSError:
            continue
        removed.append(plist)
    return removed


def strip_rc_paths(account: Path) -> list[Path]:
    """Lines an old installer added to put Hermes on PATH (`# Hermes Agent` and the PATH line under it, or
    any PATH line naming hermes), written back atomically with the file's mode. The rewrite's installer
    only adds `~/.local/bin`, which other tools share, and that line stays."""
    updated: list[Path] = []
    for rc in (account / name for name in _RC_FILES):
        if not rc.is_file():
            continue
        try:
            text = rc.read_text(encoding="utf-8-sig")
        except (OSError, UnicodeDecodeError):
            continue
        kept: list[str] = []
        after_comment = False
        for line in text.split("\n"):
            lowered = line.lower()
            if "# hermes agent" in lowered or "# hermes-agent" in lowered:
                after_comment = True
                continue
            names_path = "hermes" in lowered and "path=" in lowered
            if names_path or (after_comment and "hermes" in lowered and "PATH" in line):
                after_comment = False
                continue
            after_comment = False
            kept.append(line)
        new = "\n".join(kept)
        while "\n\n\n" in new:
            new = new.replace("\n\n\n", "\n\n")
        if new == text:
            continue
        try:
            _replace(rc, new)
            updated.append(rc)
        except OSError:
            continue
    return updated


def _replace(path: Path, text: str) -> None:
    """Write `text` over `path` (following a linked rc to its file) by rename, keeping its mode."""
    target = path.resolve()
    temporary = target.with_name(f".{target.name}.hermes-uninstall")
    temporary.write_text(text, encoding="utf-8")
    shutil.copymode(target, temporary)
    os.replace(temporary, target)


def remove_commands(install: Install) -> list[Path]:
    """`hermes` (and `main`'s `hermes-acp`, `hermes-agent`) in `~/.local/bin` and `/usr/local/bin`, when it
    is ours: a link into this checkout, or one of `main`'s wrapper scripts."""
    removed: list[Path] = []
    code = install.code.resolve()
    for directory in (install.account / ".local" / "bin", Path("/usr/local/bin")):
        for name in _COMMANDS:
            path = directory / name
            if not (path.is_symlink() or path.is_file()):
                continue
            try:
                ours = path.resolve().is_relative_to(code) if path.is_symlink() else _main_wrapper(path)
                if ours:
                    path.unlink()
                    removed.append(path)
            except OSError:
                continue
    return removed


def _main_wrapper(path: Path) -> bool:
    try:
        head = path.read_text(encoding="utf-8-sig", errors="replace")[:4096]
    except OSError:
        return False
    return "hermes_cli" in head or "hermes-agent" in head


def remove_node_links(install: Install) -> list[Path]:
    """node/npm/npx links an old installer put beside `hermes`, only while they point into this home's
    `node/` (a link repointed at nvm or fnm stays)."""
    node = (install.home / "node").resolve()
    removed: list[Path] = []
    for directory in (install.account / ".local" / "bin", *([Path("/usr/local/bin")] if install.platform == "linux"
                                                            else [])):
        for name in ("node", "npm", "npx"):
            link = directory / name
            if not link.is_symlink():
                continue
            target = link.resolve()
            if target != node and node not in target.parents:
                continue
            try:
                link.unlink()
                removed.append(link)
            except OSError:
                continue
    return removed


def remove_leftovers(install: Install, full: bool) -> list[Path]:
    """Per-user leftovers outside the home: Hermes-named entries of the macOS Library, the XDG cache dir,
    and on a full uninstall the XDG data dir (`main` #62209)."""
    targets: list[Path] = []
    if install.platform == "darwin":
        library = install.account / "Library"
        for parent in ("Caches", "Logs", "WebKit", "HTTPStorages", "Saved Application State"):
            try:
                targets += [e for e in (library / parent).iterdir() if "hermes" in e.name.lower()]
            except OSError:
                continue
    targets += [install.account / ".cache" / "hermes"]
    if full:
        targets.append(install.account / ".local" / "share" / "hermes")
    removed: list[Path] = []
    for path in targets:
        try:
            if desktop.remove_path(path):
                removed.append(path)
        except OSError:
            continue
    return removed


def preserved_leftovers(install: Install) -> list[Path]:
    """What keep-data leaves outside the home that is the person's data (named in the closing message)."""
    data = install.account / ".local" / "share" / "hermes"
    return [data] if data.exists() else []


def remove_legacy_runtimes(home: Path) -> list[Path]:
    """`node/` and `bin/uv` an install from before runtimes moved into the checkout left in the home: install
    tooling, not data, so they go in either mode. Only that exact layout (a person's own scripts in `bin/`
    stay)."""
    removed: list[Path] = []
    for path in (home / "node", home / "bin" / "uv", home / "bin" / "uv.exe"):
        try:
            if (path.is_dir() and not path.is_symlink()) or path.is_file():
                desktop.remove_path(path)
                removed.append(path)
        except OSError:
            continue
    return removed


def remove_home(install: Install, say: Say, *, keep_profiles: bool) -> bool:
    """The home, whole, or (other profiles kept) everything in it but `profiles/`; whether all of it went."""
    home = install.home
    if not keep_profiles or not (home / "profiles").is_dir() or home != install.root:
        say(f"→ Removing configuration and data: {home}")
        return _rmtree(home, say)
    say(f"→ Removing configuration and data in {home} (named profiles kept in {home / 'profiles'})")
    try:
        children = sorted(home.iterdir())
    except OSError as error:
        say(f"⚠ Could not read {home}: {error}")
        return False
    complete = all([_rmtree(child, say, quiet=True) for child in children if child.name != "profiles"])
    say(f"✓ Removed {home} (except profiles/)" if complete
        else f"⚠ Default-profile data was only partially removed from {home}")
    return complete


def _rmtree(path: Path, say: Say, *, indent: str = "", quiet: bool = False) -> bool:
    """Remove a tree, or one entry of any other kind (a link as itself, a stale socket or FIFO: `main`
    0d6e611456); whether it is gone."""
    try:
        mode = path.lstat().st_mode
    except FileNotFoundError:
        return True
    except OSError as error:
        say(f"⚠ {indent}Could not remove {path}: {error}")
        return False
    try:
        if stat.S_ISDIR(mode):
            shutil.rmtree(path)
        else:
            path.unlink()
    except OSError as error:
        say(f"⚠ {indent}Could not remove {path}: {error}")
        return False
    if not quiet:
        say(f"✓ {indent}Removed {path}")
    return True


def stop_git_housekeeping(code: Path, say: Say, wait: float = 10.0) -> None:
    """Stop a `git gc --auto` running in the checkout about to be removed, and wait for it to end.

    git forks it detached after a commit, merge or fetch made there (by the person, or an older Hermes) and
    it keeps writing into `.git` while the removal runs ("Directory not empty"). `.git/gc.pid` names it
    (`<pid> <host>`); it leads its own process group (repack, pack-objects). Only a process of this host
    that works inside the checkout (Linux: its directory) is stopped, so a reused pid is left alone."""
    if sys.platform == "win32":
        return
    try:
        pid_text, _, host = (code / ".git" / "gc.pid").read_text(encoding="utf-8").strip().partition(" ")
        pid = int(pid_text)
    except (OSError, ValueError):
        return
    if pid <= 1 or host.strip() != socket.gethostname():
        return
    if sys.platform.startswith("linux"):
        try:
            where = Path(os.readlink(f"/proc/{pid}/cwd"))
        except OSError:
            return
        if not where.is_relative_to(code):
            return
    try:
        group = os.getpgid(pid)
        if group == pid:
            os.killpg(group, signal.SIGTERM)
        else:
            os.kill(pid, signal.SIGTERM)
    except (ProcessLookupError, PermissionError):
        return
    deadline = time.monotonic() + wait
    while time.monotonic() < deadline:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            break
        time.sleep(0.05)
    say(f"✓ Stopped git's background housekeeping in the checkout (process {pid})")


def strip_windows_path(install: Install, registry: UserEnvironment | None) -> list[str]:
    """Hermes's entries, removed from the user PATH as the installers stored it (read and written raw, so other
    `%VARIABLE%` entries stay unexpanded): this checkout's launcher directory and the home's `bin`, and what
    `main`'s install.ps1 added under the home (`_MAIN_PATH_DIRS`). Unverified on this host (no Windows)."""
    if registry is None or (found := registry.read("Path")) is None:
        return []
    raw, kind = found
    entries = [e for e in raw.split(";") if e]
    dropped = [e for e in entries if _ours_on_path(e, install)]
    if dropped:
        registry.write("Path", ";".join(e for e in entries if e not in dropped), kind)
    return dropped


def _ours_on_path(entry: str, install: Install) -> bool:
    """Windows paths compare case-insensitively and without a trailing separator (`PureWindowsPath`)."""
    path = PureWindowsPath(paths.expand_vars(entry, install.environ, nt=True))
    if path in (PureWindowsPath(install.code / ".hermes" / "bin"), PureWindowsPath(install.home / "bin")):
        return True
    # under the data root, where main's install.ps1 put them (main looked in the active profile's home: the
    # same directory for the default profile, none of them for a named one)
    return any(path.is_relative_to(PureWindowsPath(install.root, name)) for name in _MAIN_PATH_DIRS)


def remove_windows_variables(registry: UserEnvironment | None, say: Say) -> list[str]:
    """`HERMES_HOME` and `HERMES_GIT_BASH_PATH`, which `main`'s install.ps1 set for the user (this installer
    sets neither). Unverified on this host (no Windows)."""
    if registry is None:
        return []
    removed: list[str] = []
    for name in _MAIN_VARIABLES:
        if registry.read(name) is None:
            continue
        try:
            registry.delete(name)
        except OSError as error:
            say(f"⚠ Could not delete {name} from User env: {error}")
            continue
        removed.append(name)
    return removed


def remove_windows_launchers(install: Install, say: Say) -> list[Path]:
    """`main`'s launcher copies in the data root's `bin` (staged onto PATH by its first-run repair; every mode
    removes the checkout they start, so one left behind would dangle), each file, then the directory. A
    launcher Windows keeps locked (the one running this uninstall) is renamed aside instead (`main`
    `remove_windows_bin_launchers`)."""
    folder = install.root / "bin"
    try:
        files = sorted(f for f in folder.iterdir() if f.is_file()) if folder.is_dir() else []
    except OSError:
        return []
    removed: list[Path] = []
    for launcher in files:
        try:
            launcher.unlink()
        except OSError:
            try:
                launcher.rename(launcher.with_name(f"{launcher.name}.uninstalled.{os.getpid()}"))
            except OSError as error:
                say(f"⚠ Could not remove {launcher}: {error}")
                continue
        removed.append(launcher)
    with contextlib.suppress(OSError):  # a launcher renamed aside keeps it until it is no longer running
        folder.rmdir()
    return removed


def remove_windows_tooling(install: Install) -> list[Path]:
    """`main`'s PortableGit, Node and gateway-service copies in the data root: installer tooling isolated from
    any system Git or Node, not data."""
    removed: list[Path] = []
    for path in (install.root / name for name in _MAIN_TOOLING):
        try:
            if path.is_dir() and not path.is_symlink():
                desktop.remove_path(path)
                removed.append(path)
        except OSError:
            continue
    return removed
