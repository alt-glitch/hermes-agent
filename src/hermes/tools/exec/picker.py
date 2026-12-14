"""The terminal backend picker: where commands can run and whether each place is ready, for the desktop's Tools
page (`main`'s `/api/tools/terminal/backends`, hermes_cli/web_routers/tools.py, #67203).

Each row carries a probe of its own, cheap and side-effect free: Docker answers `version` within two seconds, SSH
has a host and a user, Modal and Daytona have credentials. `needs_setup` is guidance (the person may still pick it,
as the CLI allows); `unavailable` means it cannot run on this machine at all (Docker inside a container with no
engine attached, 447ca80288), so the picker does not offer it. A probe never raises: a failure is a status.
"""

import subprocess
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from hermes.core.units import seconds
from hermes.tools.exec.policy import Which, docker_binary
from hermes.tools.registry.types import PluginTerminals

type Status = Literal["ready", "needs_setup", "unavailable"]

DOCKER_TIMEOUT = seconds(2.0)


@dataclass(frozen=True, slots=True)
class Choice:
    name: str
    label: str
    description: str


# main's `_TERMINAL_BACKENDS` (hermes_cli/web_server_profiles.py), in its order.
BUILT_IN: tuple[Choice, ...] = (
    Choice("local", "Local", "Run commands directly on this machine. No isolation."),
    Choice("docker", "Docker / Podman",
           "Run commands in an isolated Docker or Podman container with a persistent workspace."),
    Choice("modal", "Modal", "Run commands in a Modal cloud sandbox."),
    Choice("daytona", "Daytona", "Run commands in a Daytona cloud sandbox."),
    Choice("ssh", "SSH", "Run commands on a remote host over SSH."),
)


@dataclass(frozen=True, slots=True)
class Readiness:
    status: Status
    detail: str


@dataclass(frozen=True, slots=True)
class Host:
    """What the probes read about this machine; tests give their own."""

    environ: Mapping[str, str]
    which: Which
    container: bool
    # Runs `<docker> version` and answers its exit code; raises subprocess.TimeoutExpired past the timeout.
    docker_version: Callable[[str], int]
    # ~/.modal.toml: the host's own Modal login (main counts it for the process's own profile).
    modal_login: bool


def docker_version(executable: str) -> int:
    done = subprocess.run([executable, "version"], capture_output=True, timeout=DOCKER_TIMEOUT, check=False,
                          stdin=subprocess.DEVNULL)
    return done.returncode


def modal_login() -> bool:
    try:
        return (Path.home() / ".modal.toml").exists()
    except (OSError, RuntimeError):  # no home directory to look in
        return False


def choices(terminals: PluginTerminals) -> tuple[Choice, ...]:
    """The built-in rows, then each enabled plugin's terminal backend (main's `_plugin_terminal_backend_rows`)."""
    taken = {row.name for row in BUILT_IN}
    plugins = tuple(Choice(row.name, row.label, "") for row in terminals.rows if row.name not in taken)
    return (*BUILT_IN, *plugins)


def active(terminal: Mapping[str, object], offered: tuple[Choice, ...]) -> str:
    """`terminal.backend` as config.yaml has it; one the picker does not offer reads as local (main)."""
    name = str(terminal.get("backend") or "local").strip().lower()
    return name if name in {row.name for row in offered} else "local"


def _setting(terminal: Mapping[str, object], key: str, variable: str, environ: Mapping[str, str]) -> str:
    """A terminal.* setting from config.yaml, else its environment variable (main's `_terminal_cfg_value`)."""
    value = terminal.get(key)
    if value is not None and str(value).strip():
        return str(value).strip()
    return (environ.get(variable) or "").strip()


def _docker(host: Host) -> Readiness:
    executable = docker_binary(host.environ, host.which)
    if executable is None:
        if not host.container:
            return Readiness("needs_setup", "Docker CLI not found — install Docker Desktop, docker-ce, or Podman.")
        return Readiness("unavailable", (
            "Hermes runs inside a container with no Docker engine attached, so it cannot start Docker sandboxes. Run "
            "the container with the host's Docker socket mounted to use this backend."))
    runtime = "Podman" if "podman" in Path(executable).name.lower() else "Docker"
    hint = "run `podman machine start` and retry" if runtime == "Podman" else "start Docker and retry"
    try:
        if host.docker_version(executable) == 0:
            return Readiness("ready", "")
    except subprocess.TimeoutExpired:
        return Readiness("needs_setup", f"{runtime} not responding (timed out).")
    except OSError as error:
        return Readiness("unavailable", f"{runtime} probe failed: {error}")
    if not host.container:
        return Readiness("needs_setup", f"{runtime} not reachable — {hint}.")
    return Readiness("unavailable", (
        "Hermes runs inside a container with no Docker engine attached, so it cannot start Docker sandboxes. Run "
        "the container with the host's Docker socket mounted to use this backend."))


def _ssh(terminal: Mapping[str, object], host: Host) -> Readiness:
    address = _setting(terminal, "ssh_host", "TERMINAL_SSH_HOST", host.environ)
    user = _setting(terminal, "ssh_user", "TERMINAL_SSH_USER", host.environ)
    missing = [key for key, value in (("terminal.ssh_host", address), ("terminal.ssh_user", user)) if not value]
    if missing:
        return Readiness("needs_setup",
                         f"Set {' and '.join(missing)} in config.yaml (or the matching TERMINAL_SSH_* env vars).")
    return Readiness("ready", f"{user}@{address}")


def _modal(host: Host) -> Readiness:
    if all((host.environ.get(name) or "").strip() for name in ("MODAL_TOKEN_ID", "MODAL_TOKEN_SECRET")) \
            or host.modal_login:
        return Readiness("ready", "")
    return Readiness("needs_setup",
                     "Modal credentials not found — set MODAL_TOKEN_ID and MODAL_TOKEN_SECRET (or run `modal setup`).")


def _daytona(host: Host) -> Readiness:
    if (host.environ.get("DAYTONA_API_KEY") or "").strip():
        return Readiness("ready", "")
    return Readiness("needs_setup", "Set DAYTONA_API_KEY to use the Daytona backend.")


def readiness(name: str, terminal: Mapping[str, object], host: Host, terminals: PluginTerminals) -> Readiness:
    """One row's probe (main's `_probe_terminal_backend`); a plugin's backend answers through its own check."""
    match name:
        case "local":
            return Readiness("ready", "")
        case "docker":
            return _docker(host)
        case "ssh":
            return _ssh(terminal, host)
        case "modal":
            return _modal(host)
        case "daytona":
            return _daytona(host)
    plugin = terminals.get(name)
    if plugin is None:
        return Readiness("unavailable", f"Unknown backend: {name}")
    reason = plugin.unavailable()
    return Readiness("ready", "") if reason is None else Readiness("needs_setup", reason)
