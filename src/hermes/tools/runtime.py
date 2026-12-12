"""Resolve installed binaries for tool discovery, runtime and setup without installing anything."""

import json
import os
import shutil
import sys
from collections.abc import Mapping
from pathlib import Path

from hermes.core.paths import expand_user
from hermes.core.platform import is_termux

_BAKED = Path("/etc/hermes/chromium-executable-path")
_CHROME_NAMES = frozenset({"chrome", "chromium", "Google Chrome for Testing", "Chromium", "chrome.exe"})


class Missing(RuntimeError):
    """A user-specified path is invalid. Do not silently replace their selected program."""


def _installed(home: Path, env: Mapping[str, str], package: str) -> str | None:
    from pm import InstallError, Layout, find_tool

    try:
        found = find_tool(Layout.resolve({**env, "HERMES_HOME": str(home)}), package)
        if found and found.binary and found.binary.is_file():
            return str(found.binary)
    except (InstallError, OSError, ValueError):
        pass
    # A profile upgraded from main can still point to the previous store until PM migration runs.
    if not (store := env.get("HERMES_RUNTIME_DIR", "").strip()):
        return None
    try:
        root = Path(store).resolve()
        facts = json.loads((root / "facts.json").read_text(encoding="utf-8"))
        entry = (root / facts["packages"][package]["entry"]).resolve()
        if entry == root or not entry.is_relative_to(root):
            return None
        if package == "chromium":
            matches = sorted(p for p in entry.rglob("*") if p.name in _CHROME_NAMES and p.is_file())
            return str(matches[0]) if matches else None
        name = {"darwin": "CuaDriver.app/Contents/MacOS/cua-driver", "win32": "cua-driver.exe"}.get(
            sys.platform, "cua-driver")
        for binary in (entry / name, entry / "cua-driver"):
            if binary.is_file():
                return str(binary)
    except (KeyError, OSError, ValueError, TypeError):
        return None
    return None


def cua_driver(home: Path, env: Mapping[str, str]) -> str | None:
    if override := env.get("HERMES_CUA_DRIVER_CMD", "").strip():
        if path := shutil.which(expand_user(override, env), path=env.get("PATH", "")):
            return path
        raise Missing(f"HERMES_CUA_DRIVER_CMD names {override!r}, which is not an executable on this machine")
    return _installed(home, env, "cua-driver")


def chromium(home: Path, env: Mapping[str, str], pinned: str = "") -> str | None:
    if pinned:
        if os.path.isfile(pinned):
            return pinned
        if path := shutil.which(pinned, path=env.get("PATH", "")):
            return path
        raise Missing(f"browser.executable_path is set to {pinned}, which is not a browser on this machine: "
                      "fix the path, or clear it to use Hermes's Chromium.")
    if found := _installed(home, env, "chromium"):
        return found
    if sys.platform != "win32" and _BAKED.is_file():
        baked = _BAKED.read_text(encoding="utf-8-sig").strip()
        if baked and os.path.isfile(baked):
            return baked
        raise Missing("The Chromium executable recorded by the image is missing. Rebuild the image.")
    if is_termux(env):
        if found := shutil.which("chromium", path=env.get("PATH", "")):
            return found
        raise Missing("Install Chromium with `pkg install chromium`.")
    return None


def lightpanda(home: Path, env: Mapping[str, str]) -> str | None:
    if os.name == "nt":
        return None
    path = os.pathsep.join([env.get("PATH", ""), "/opt/homebrew/bin", "/usr/local/bin", "/usr/bin", "/bin"])
    if found := shutil.which("lightpanda", path=path):
        return found
    user = Path(env.get("HOME") or "~")
    for candidate in (user / ".lightpanda" / "lightpanda", user / ".local" / "bin" / "lightpanda",
                      home / "bin" / "lightpanda"):
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return str(candidate)
    return None
