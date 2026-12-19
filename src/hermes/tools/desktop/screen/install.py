"""Install the Screen's packages on the gateway host from the Screen pane (main's bots/desktop/install.py behind
`display.install`).

The pane shows the distro command (apt-get, dnf or pacman), prefixed with sudo unless Hermes runs as root. `sudo -n
true` is probed first, so a host with passwordless sudo is never asked; when sudo wants a password the pane asks the
person once and it goes to sudo's stdin (`-S -p ''`), never onto a command line, into the log or into an error. A host
with no sudo gets the command to run as root in the log (main's NO_SUDO). The package manager runs in a session of
its own, so a timeout or the gateway's shutdown ends its whole group. One install per profile at a time: a lock file
in the profile's home, held for the install's life, so a second gateway process of that profile cannot start one.
"""

import contextlib
import os
import selectors
import shlex
import shutil
import signal
import subprocess
import sys
import threading
import time
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import IO, Literal

from hermes.core import fs
from hermes.core.owner import Background, Stop
from hermes.core.units import Seconds, seconds

type Manager = Literal["apt", "dnf", "pacman"]

PACKAGES: Mapping[Manager, tuple[str, ...]] = {
    # Xvfb and XTest for the Screen itself, xsetroot for its plain backdrop, and main's Xfce set for the desktop the
    # agent works in (the worker starts xfce4-session under dbus-run-session when both are there).
    "apt": ("xvfb", "libxtst6", "x11-xserver-utils", "xfce4-session", "xfce4-panel", "xfwm4", "xfdesktop4",
            "xfce4-settings", "xfce4-terminal", "dbus-x11", "fonts-dejavu-core"),
    "dnf": ("xorg-x11-server-Xvfb", "libXtst", "xsetroot", "xfce4-session", "xfce4-panel", "xfwm4", "xfdesktop",
            "xfce4-settings", "xfce4-terminal", "dbus-daemon", "dejavu-sans-fonts"),
    "pacman": ("xorg-server-xvfb", "libxtst", "xorg-xsetroot", "xfce4-session", "xfce4-panel", "xfwm4", "xfdesktop",
               "xfce4-settings", "xfce4-terminal", "dbus", "ttf-dejavu"),
}
_MANAGERS: tuple[tuple[str, Manager], ...] = (("apt-get", "apt"), ("dnf", "dnf"), ("pacman", "pacman"))
CANCELLED, NO_SUDO, TIMED_OUT = -1, -2, -9
"""main's exit codes besides the package manager's own: no password given, no sudo on the host, out of time."""
TIMEOUT = seconds(900)
TERM_GRACE = seconds(5)
LOG_KEEP = 2000
LOCK = "screen-install.lock"


class InstallRefused(Exception):
    """Why an install does not start (the message is the person's)."""


@dataclass(frozen=True, slots=True, kw_only=True)
class Plan:
    """What an install would run on this host: the command as the person would type it (None: no supported package
    manager), whether sudo will ask for a password, and why it cannot run here at all."""

    command: str | None
    needs_password: bool
    refusal: str | None


@dataclass(frozen=True, slots=True, kw_only=True)
class Progress:
    """The install's output lines after a point the pane already read, and how it ended."""

    lines: tuple[str, ...]
    next: int
    running: bool
    code: int | None


def running_as_root() -> bool:
    return sys.platform.startswith("linux") and os.geteuid() == 0


def _which(name: str, environ: Mapping[str, str]) -> str | None:
    return shutil.which(name, path=environ.get("PATH", os.defpath))


def command(environ: Mapping[str, str], *, root: bool) -> str | None:
    """main's `install_command`: the distro command, sudo-prefixed unless Hermes runs as root."""
    manager = next((kind for program, kind in _MANAGERS if _which(program, environ)), None)
    if manager is None:
        return None
    packages = " ".join(PACKAGES[manager])
    body = {"apt": f"apt-get install -y --no-install-recommends {packages}", "dnf": f"dnf install -y {packages}",
            "pacman": f"pacman -S --needed --noconfirm {packages}"}[manager]
    return body if root else f"sudo {body}"


def _sudo_asks(environ: Mapping[str, str]) -> bool:
    sudo = _which("sudo", environ)
    if sudo is None:
        return False
    try:
        return subprocess.run([sudo, "-n", "true"], stdin=subprocess.DEVNULL, capture_output=True, timeout=3,
                              env=dict(environ), check=False).returncode != 0
    except (OSError, subprocess.SubprocessError):
        return True


def plan(environ: Mapping[str, str], *, root: bool, platform: str = sys.platform) -> Plan:
    if not platform.startswith("linux"):
        return Plan(command=None, needs_password=False, refusal="Screen runs on Linux gateway hosts only.")
    found = command(environ, root=root)
    if found is None:
        return Plan(command=None, needs_password=False,
                    refusal="No supported package manager (apt-get, dnf, pacman) on this host.")
    return Plan(command=found, needs_password=not root and _sudo_asks(environ), refusal=None)


class Installer:
    """One profile's install: started by the pane, read by it until it ends. Its thread belongs to this object, which
    the profile's services close with the server."""

    def __init__(self, home: Path, environ: Mapping[str, str], *, root: bool, timeout: Seconds = TIMEOUT) -> None:
        self._lock_path = home / LOCK
        self._environ = environ
        self._root = root
        self._timeout = timeout
        self._background = Background("screen-install")
        self._guard = threading.Lock()
        self._lines: list[str] = []
        self._dropped = 0
        self._running = False
        self._code: int | None = None

    def plan(self) -> Plan:
        return plan(self._environ, root=self._root)

    def start(self, password: str | None) -> Plan:
        """Start the install (refused while one runs for this profile, here or in another process)."""
        found = self.plan()
        if found.refusal is not None or found.command is None:
            raise InstallRefused(found.refusal or "No supported package manager on this host.")
        if found.needs_password and not password:
            raise InstallRefused("Enter the password sudo asks for on this computer.")
        with self._guard:
            if self._running:
                raise InstallRefused("An install is already running for this profile.")
            held = _flock(self._lock_path)
            if held is None:
                raise InstallRefused("An install is already running for this profile (another process).")
            self._running, self._code, self._lines, self._dropped = True, None, [], 0
        self._background.thread("install", self._run, found.command, password if found.needs_password else None,
                                held)
        return found

    def progress(self, after: int) -> Progress:
        with self._guard:
            start = max(0, after - self._dropped)
            return Progress(lines=tuple(self._lines[start:]), next=self._dropped + len(self._lines),
                            running=self._running, code=self._code)

    def close(self) -> None:
        self._background.close()

    def _line(self, text: str) -> None:
        with self._guard:
            self._lines.append(text)
            if len(self._lines) > LOG_KEEP:
                del self._lines[0]
                self._dropped += 1

    def _run(self, stop: Stop, cmd: str, password: str | None, held: IO[str]) -> None:
        try:
            code = self._install(stop, cmd, password)
        except OSError as error:
            self._line(f"install failed: {error}")
            code = 1
        finally:
            held.close()   # closing drops the lock
        with self._guard:
            self._running, self._code = False, code

    def _install(self, stop: Stop, cmd: str, password: str | None) -> int:
        argv = shlex.split(cmd)
        payload = None
        if argv[0] == "sudo":
            sudo = _which("sudo", self._environ)
            if sudo is None:
                # Minimal containers ship no sudo: hand the person the exact command for the host instead.
                self._line(f"install needs root and this host has no sudo; run on the host as root: {cmd[5:]}")
                return NO_SUDO
            argv = [sudo, *argv[1:]]
            if password is not None:
                argv = [sudo, "-S", "-p", "", *argv[1:]]
                payload = (password + "\n").encode()
        self._line(f"$ {cmd}")
        proc = subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                env={**self._environ, "DEBIAN_FRONTEND": "noninteractive", "LC_ALL": "C.UTF-8"},
                                start_new_session=True)
        assert proc.stdin is not None and proc.stdout is not None
        with contextlib.suppress(OSError):
            if payload is not None:
                proc.stdin.write(payload)
            proc.stdin.close()
        try:
            if self._drain(proc.stdout, stop, self._timeout):
                return proc.wait()
            _end_group(proc)
            self._line("install stopped" if stop.stopped else
                       f"install timed out after {self._timeout:.0f}s; the package manager may still be running as "
                       "root")
            return TIMED_OUT
        finally:
            proc.stdout.close()
            if proc.poll() is None:
                _end_group(proc)

    def _drain(self, out: IO[bytes], stop: Stop, limit: Seconds) -> bool:
        """Lines until EOF (True), or until *limit* passed or a stop (False). Polled, never a blocking read: a
        root-owned package manager no signal of ours reaches keeps the pipe open (main's `_drain_until`)."""
        buffer, deadline = b"", time.monotonic() + limit
        with selectors.DefaultSelector() as selector:
            selector.register(out.fileno(), selectors.EVENT_READ)
            while not stop.stopped:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return False
                if not selector.select(timeout=min(remaining, 0.5)):
                    continue
                chunk = os.read(out.fileno(), 65536)
                if not chunk:
                    if buffer:
                        self._line(buffer.decode("utf-8", "replace"))
                    return True
                *lines, buffer = (buffer + chunk).split(b"\n")
                for line in lines:
                    self._line(line.decode("utf-8", "replace"))
        return False


def _flock(path: Path) -> IO[str] | None:
    path.parent.mkdir(parents=True, exist_ok=True)
    held = path.open("a+", encoding="utf-8")
    if not fs.try_lock(held.fileno()):
        held.close()
        return None
    return held


def _end_group(proc: subprocess.Popen[bytes]) -> None:
    """TERM first so dpkg can finish its transaction, KILL after the grace; done when the whole group is gone, not
    only its leader (main's `_kill_group`, 8b0774550a). As non-root neither reaches a root-owned child, which is why
    the drain never waits on EOF."""
    for sig, grace in ((signal.SIGTERM, TERM_GRACE), (signal.SIGKILL, seconds(1))):
        with contextlib.suppress(ProcessLookupError, PermissionError):
            os.killpg(proc.pid, sig)
        deadline = time.monotonic() + grace
        with contextlib.suppress(subprocess.TimeoutExpired):
            proc.wait(timeout=grace)
        while _group_alive(proc.pid) and time.monotonic() < deadline:
            time.sleep(0.05)
        if not _group_alive(proc.pid):
            return


def _group_alive(group: int) -> bool:
    try:
        os.killpg(group, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True   # a root-owned member is still there
    return True
