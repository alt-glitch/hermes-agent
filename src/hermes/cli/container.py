"""NixOS container mode: a home holding `.container-mode` is served by Hermes inside a managed
container, so every `hermes` invocation, help and errors included, is replaced by the same argv
run there (`docker|podman exec`).

The file lives in the home, which the container itself can write, so its values only select
among the runtimes the NixOS module offers, found on the PATH this process was launched with,
and fill argv slots where they cannot be read as options.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass
from typing import TYPE_CHECKING, NoReturn

if TYPE_CHECKING:
    from collections.abc import Mapping

    from hermes.core.home import Home

_RUNTIMES = ("docker", "podman")
_SHAPES = {
    "container_name": re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]*"),
    "exec_user": re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]*(?::[A-Za-z0-9_][A-Za-z0-9_.-]*)?"),
    "hermes_bin": re.compile(r"/[^\x00-\x1f]*"),
}
_FORWARDED_ENV = ("TERM", "COLORTERM", "LANG", "LC_ALL")


@dataclass(frozen=True, slots=True)
class Target:
    backend: str = "docker"
    container_name: str = "hermes-agent"
    exec_user: str = "hermes"
    hermes_bin: str = "/data/current-package/bin/hermes"

    @classmethod
    def parse(cls, text: str) -> Target:
        fields: dict[str, str] = {}
        for line in text.splitlines():
            line = line.strip()
            if "=" in line and not line.startswith("#"):
                key, _, value = line.partition("=")
                fields[key.strip()] = value.strip()
        defaults = cls()
        return cls(**{name: fields.get(name, getattr(defaults, name)) for name in cls.__slots__})

    def unusable(self) -> str | None:
        """The first field the host will not act on, or None when all are usable."""
        if self.backend not in _RUNTIMES:
            return "backend"
        return next((name for name, shape in _SHAPES.items() if not shape.fullmatch(getattr(self, name))), None)


def route(home: Home, environ: Mapping[str, str], argv: tuple[str, ...]) -> None:
    """Replace this process with *argv* inside the container; return when this home is served
    here (inside the container already, `HERMES_DEV=1`, or no file after all)."""
    from hermes.core.platform import container_in

    if environ.get("HERMES_DEV") == "1" or container_in(environ):
        return
    marker = home.path / ".container-mode"
    try:
        target = Target.parse(marker.read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        return
    field = target.unusable()
    if field:
        _fail(f"Error: {marker} has {field}={getattr(target, field)!r}, which container routing does not accept "
              f"(backend is one of {', '.join(sorted(_RUNTIMES))}; container_name and exec_user are plain names; "
              "hermes_bin is an absolute path).\n"
              "Re-run the NixOS activation (nixos-rebuild switch) to rewrite the file.")
    _exec(target, dict(environ), list(argv))


def _exec(target: Target, environ: dict[str, str], argv: list[str]) -> NoReturn:
    path = environ.get("PATH", os.defpath)
    runtime = shutil.which(target.backend, path=path)
    if not runtime:
        _fail(f"Error: {target.backend} not found on PATH. Cannot route to container.")
    inspect = [runtime, "inspect", "--format", "ok", target.container_name]
    prefix = [runtime]
    if _probe(inspect, target.backend, environ) != 0:
        sudo = shutil.which("sudo", path=path)
        if not sudo:
            _fail(f"Error: container '{target.container_name}' not found via {target.backend}.\n"
                  f"The container may be running under root. Try: sudo hermes {' '.join(argv)}")
        prefix = [sudo, "-n", runtime]
        if _probe([sudo, "-n", *inspect], f"sudo {target.backend}", environ) != 0:
            _fail(_sudo_help(target, runtime, environ, argv))
    forwarded = [flag for name in _FORWARDED_ENV if environ.get(name) for flag in ("-e", f"{name}={environ[name]}")]
    command = [*prefix, "exec", "-it" if sys.stdin.isatty() else "-i", "-u", target.exec_user, *forwarded,
               target.container_name, target.hermes_bin, *argv]
    os.execve(command[0], command, environ)


def _probe(command: list[str], label: str, environ: Mapping[str, str]) -> int:
    try:
        return subprocess.run(command, capture_output=True, text=True, encoding="utf-8", errors="replace",
                              timeout=15, check=False, env=dict(environ)).returncode
    except subprocess.TimeoutExpired:
        backend = label.removeprefix("sudo ")
        _fail(f"Error: timed out waiting for {label} to respond.\n"
              f"The {backend} daemon may be unresponsive or starting up.")


def _sudo_help(target: Target, runtime: str, environ: Mapping[str, str], argv: list[str]) -> str:
    backend = target.backend
    return (f"Error: container '{target.container_name}' not found via {backend}.\n\n"
            f"The container is likely running as root. Your user cannot see it\n"
            f"because {backend} uses per-user namespaces. Grant passwordless\n"
            f"sudo for {backend} — the -n (non-interactive) flag is required\n"
            f"because a password prompt would hang or break piped commands.\n\n"
            f"On NixOS:\n\n"
            f"  security.sudo.extraRules = [{{\n"
            f'    users = [ "{environ.get("USER", "your-user")}" ];\n'
            f'    commands = [{{ command = "{runtime}"; options = [ "NOPASSWD" ]; }}];\n'
            f"  }}];\n\n"
            f"Or run: sudo hermes {' '.join(argv)}")


def _fail(message: str) -> NoReturn:
    print(message, file=sys.stderr)
    raise SystemExit(1)
