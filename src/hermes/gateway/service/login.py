"""Start at login: whether this host can run the gateway as a login service, whether one is installed and
actually on, and the person's recorded choice (`gateway.service_install_choice`: `install` or `decline`).
`main`'s `hermes_cli/gateway_setup_service.py` (`service_status`, `service_unavailable_reason`,
`service_enabled`, `record_service_choice`); `hermes gateway service-status --json` reports it and Hermes
Desktop's start-at-login switch reads it.

A probe that cannot answer (a failing or hung `systemctl is-enabled`, `launchctl print-disabled`) raises
`ProbeFailed`: an unknown state is never reported as on or off.
"""

import os
import shutil
import subprocess
import sys
from collections.abc import Mapping
from pathlib import Path
from typing import Literal

from hermes.core.config.store import ConfigStore
from hermes.core.home import Home
from hermes.core.platform import is_container, is_termux, is_wsl, managed_system
from hermes.gateway.service import launchd_and_tasks as other
from hermes.gateway.service.systemd import systemctl, unit_name, unit_path

type Backend = Literal["systemd", "launchd", "windows"]
type Choice = Literal["install", "decline"]

SYSTEM_UNITS = Path("/etc/systemd/system")
# `systemctl is-enabled` answers for a unit that will not start at login.
_DISABLED = frozenset({"disabled", "masked", "masked-runtime", "static", "indirect", "not-found"})
_SYSTEMD_UP = frozenset({"running", "degraded", "starting", "initializing"})


class ProbeFailed(RuntimeError):
    """The service manager could not say whether start at login is on."""


def _operational(environ: Mapping[str, str], *, system: bool) -> bool:
    """systemd answers in this scope (it is PID 1 there)."""
    try:
        done = systemctl(environ, "is-system-running", system=system, timeout=5)
    except (subprocess.TimeoutExpired, OSError):
        return False
    return done.stdout.strip().lower() in _SYSTEMD_UP


def backend(environ: Mapping[str, str]) -> Backend | None:
    """The host's service manager: systemd on Linux when `systemctl` is there (under WSL only when systemd
    runs: `systemd=true` in wsl.conf; in a container only when its init is systemd), launchd on macOS, the
    Task Scheduler on Windows."""
    if sys.platform.startswith("linux"):
        if is_termux(environ) or shutil.which("systemctl", path=environ.get("PATH")) is None:
            return None
        if is_wsl():
            return "systemd" if _operational(environ, system=True) else None
        if is_container():
            return "systemd" if _operational(environ, system=False) or _operational(environ, system=True) else None
        return "systemd"
    if sys.platform == "darwin":
        return "launchd"
    return "windows" if sys.platform == "win32" else None


def unavailable_reason(home: Home, environ: Mapping[str, str]) -> str | None:
    """Why this host cannot install a login service (`container`, `managed`, `termux`, `unsupported`)."""
    if is_container():
        return "container"
    if managed_system(home, environ):
        return "managed"
    if is_termux(environ):
        return "termux"
    return "unsupported" if backend(environ) is None else None


def _units(home: Home, environ: Mapping[str, str]) -> tuple[tuple[Path, bool], ...]:
    """(unit file, system scope) for the user and the system scope."""
    return (unit_path(home, environ), False), (SYSTEM_UNITS / f"{unit_name(home, environ)}.service", True)


def _ours(path: Path, home: Home) -> bool:
    """The unit runs this home's gateway: it names no other HERMES_HOME (a unit of the same name written for
    another home is not this one's to report or change)."""
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return True
    for line in text.splitlines():
        if line.strip().startswith("Environment=") and "HERMES_HOME=" in line:
            value = line.split("HERMES_HOME=", 1)[1].strip().strip('"').strip("'")
            return os.path.realpath(value) == os.path.realpath(home.path)
    return True


def installed(home: Home, environ: Mapping[str, str], found: Backend | None) -> bool:
    match found:
        case "systemd":
            return any(path.exists() for path, _ in _units(home, environ))
        case "launchd":
            return other.launchd_path(home, environ).exists()
        case "windows":
            return other.task_path(home).exists()
    return False


def _systemd_enabled(home: Home, environ: Mapping[str, str], path: Path, system: bool) -> bool:
    if not path.exists() or not _ours(path, home):
        return False
    try:
        done = systemctl(environ, "is-enabled", unit_name(home, environ), system=system, timeout=10)
    except (subprocess.TimeoutExpired, OSError) as error:
        raise ProbeFailed(f"systemctl is-enabled failed: {error}") from error
    if done.returncode == 0:
        return True
    state = next((line.strip().lower() for line in done.stdout.splitlines() if line.strip()), "")
    if state in _DISABLED:
        return False
    detail = (done.stderr or done.stdout).strip() or f"exit status {done.returncode}"
    raise ProbeFailed(f"systemctl is-enabled failed: {detail}")


def _launchd_enabled(home: Home, environ: Mapping[str, str]) -> bool:
    if not other.launchd_path(home, environ).exists():
        return False
    try:
        done = other.launchctl(environ, "print-disabled", other.launchd_domain(), timeout=10)
    except (subprocess.TimeoutExpired, OSError) as error:
        raise ProbeFailed(f"launchctl print-disabled failed: {error}") from error
    if done.returncode != 0:
        raise ProbeFailed("launchctl print-disabled failed: "
                          f"{(done.stderr or done.stdout).strip() or f'exit status {done.returncode}'}")
    label = f'"{other.launchd_label(home, environ)}"'
    line = next((line for line in done.stdout.splitlines() if label in line), "")
    return not ("=> disabled" in line or "=> true" in line)


def enabled(home: Home, environ: Mapping[str, str], found: Backend | None, *, system: bool | None = None) -> bool:
    """Start at login is on: an enabled systemd unit of this home (either scope, or only *system*'s), a
    launchd agent whose label is not disabled, a Scheduled Task. Raises `ProbeFailed`."""
    match found:
        case "systemd":
            return any(_systemd_enabled(home, environ, path, scope) for path, scope in _units(home, environ)
                       if system is None or scope == system)
        case "launchd":
            return _launchd_enabled(home, environ)
        case "windows":
            return other.task_path(home).exists()
    return False


def choice(home: Home, environ: Mapping[str, str]) -> Choice | None:
    """The recorded choice, as the effective config reads it (`${VAR}` expanded). Raises on a config.yaml
    that cannot be read, so an error is never mistaken for "no choice"."""
    found = ConfigStore(home.path).load(lookup=environ.get).get(("gateway", "service_install_choice"))
    return found if found in ("install", "decline") else None


def record(home: Home, value: Choice) -> None:
    ConfigStore(home.path).update(lambda doc: doc.set(("gateway", "service_install_choice"), value))


def status(home: Home, environ: Mapping[str, str]) -> dict[str, object]:
    """`main`'s `service_status` record. Raises `ProbeFailed` or the config's error."""
    reason = unavailable_reason(home, environ)
    found = backend(environ)
    on_disk = found is not None and installed(home, environ, found)
    return {"available": reason is None, "backend": found, "installed": on_disk,
            "enabled": on_disk and enabled(home, environ, found), "choice": choice(home, environ),
            "managed": bool(managed_system(home, environ)), "reason": reason}


UNKNOWN = {"available": False, "backend": None, "installed": False, "enabled": False, "choice": None,
           "managed": False, "reason": "error"}
"""What `service-status` reports when a probe failed (with exit 1), so the desktop offers Retry."""
