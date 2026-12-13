"""The client a package describes: Hermes version, OS family, architecture, install method.

Each field is one of `main`'s closed values (`client_resource` in its contract): an OS or machine
name outside the taxonomy reads `unknown`, as does an install method `main` does not name.
"""

from collections.abc import Mapping
from importlib import metadata
from pathlib import Path
from typing import Final

from hermes.core import platform
from hermes.core.home import Home
from hermes.telemetry.store import Resource

_OS: Final = {"linux": "linux", "darwin": "macos", "win32": "windows", "cygwin": "windows", "android": "android"}
_ARCH: Final = {"amd64": "x86_64", "x64": "x86_64", "x86_64": "x86_64", "aarch64": "arm64", "arm64": "arm64",
                "i386": "x86", "i486": "x86", "i586": "x86", "i686": "x86", "x86": "x86"}
_METHODS: Final = frozenset({"apt", "docker", "git", "home-manager", "homebrew", "microsoft-store", "nixos", "pip"})
_CODE_ROOT: Final = Path(__file__).resolve().parents[3]


def version() -> str:
    try:
        text = metadata.version("hermes-agent").split("+", 1)[0].strip()
    except metadata.PackageNotFoundError:
        return "unknown"
    return text if 0 < len(text) <= 64 else "unknown"


def os_family(environ: Mapping[str, str]) -> str:
    if platform.is_termux(environ):
        return "android"
    return _OS.get(platform.os_family(), "unknown")


def architecture() -> str:
    name = platform.machine_name().replace("-", "_")
    return _ARCH.get(name) or ("arm" if name.startswith("armv") else "unknown")


def _stamp(path: Path) -> str | None:
    try:
        text = path.read_text(encoding="utf-8-sig").strip().lower()
    except OSError:
        return None
    return text or None


def install_method(home: Path, environ: Mapping[str, str]) -> str:
    """The install's own stamp, the home's (not a container's), the managed marker, a Nix store
    path, a git checkout, else `unknown`; spelled as `main`'s taxonomy spells it."""
    method = _stamp(_CODE_ROOT / ".install_method") or _stamp(home / ".install_method")
    if method is None:
        managed = platform.managed_system(Home.at(home), environ)
        method = managed.lower().replace(" ", "-") if managed else None
    if method is None and str(_CODE_ROOT).startswith("/nix/store/"):
        method = "nixos"
    if method is None and (_CODE_ROOT / ".git").exists():   # a worktree's .git is a file
        method = "git"
    method = "nixos" if method == "nix" else method
    return method if method in _METHODS else "unknown"


def resource(home: Path, environ: Mapping[str, str]) -> Resource:
    return Resource(version(), os_family(environ), architecture(), install_method(home, environ))


__all__ = ["architecture", "install_method", "os_family", "resource", "version"]
