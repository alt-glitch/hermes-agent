"""The desktop app's footprint, for `hermes uninstall --gui`, `--gui-summary` and the code uninstall
(`main`'s `hermes_cli/gui_uninstall.py`): its built files in the checkout, the packaged app in the
standard places for the platform, the record of installed app copies, and its own data folder (Electron
`userData`: connections, sign-ins, window state). Never anything of the agent's: code, environments,
config, sessions or secrets.

Linux: an AppImage lives wherever the person saved it and a deb or rpm belongs to the package manager, so
only the menu entry and icons the app may have written are removed, and the message says how to remove
the rest.
"""

import shutil
import subprocess
import sys
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Final

APP_ID: Final = "com.nousresearch.hermes"
_ICON_SIZES: Final = ("scalable", "24x24", "32x32", "48x48", "256x256", "512x512", "1024x1024")
PACKAGE_HINT: Final = (
    "If you installed the desktop via a .deb / .rpm package, remove it with your package manager "
    "(e.g. 'sudo apt remove hermes' or 'sudo dnf remove hermes'). AppImage builds are a single "
    "file you can delete from wherever you saved it."
)

Say = Callable[[str], None]


def _dir(environ: Mapping[str, str], name: str, fallback: Path) -> Path:
    return Path(value) if (value := environ.get(name)) else fallback


def userdata_dir(account: Path, environ: Mapping[str, str], platform: str = sys.platform) -> Path:
    """Electron's `userData` for the app named Hermes."""
    if platform == "darwin":
        return account / "Library" / "Application Support" / "Hermes"
    if platform == "win32":
        return _dir(environ, "APPDATA", account / "AppData" / "Roaming") / "Hermes"
    return _dir(environ, "XDG_CONFIG_HOME", account / ".config") / "Hermes"


def install_record(root: Path) -> Path:
    """The installed app copies `hermes update` keeps current (machine-wide, so under the root): removing it
    is what stops an uninstalled app being put back by the next update."""
    return root / "desktop-installed-apps.json"


def built_artifacts(root: Path) -> list[Path]:
    """What building the app in the installer's checkout leaves (its own dependencies only: the workspace's
    shared node_modules also serves the terminal UI)."""
    desktop = root / "hermes-agent" / "apps" / "desktop"
    return [desktop / "dist", desktop / "release", desktop / "node_modules", root / "desktop-build-stamp.json"]


def packaged_app_paths(account: Path, environ: Mapping[str, str], platform: str = sys.platform) -> list[Path]:
    """The standard places the packaged app lands (every candidate; callers keep the ones that exist)."""
    if platform == "darwin":
        return [Path("/Applications/Hermes.app"), account / "Applications" / "Hermes.app"]
    if platform == "win32":
        local = _dir(environ, "LOCALAPPDATA", account / "AppData" / "Local")
        program_files = environ.get("ProgramFiles")
        return [local / "Programs" / "Hermes", local / "hermes-desktop", *([Path(program_files) / "Hermes"]
                                                                           if program_files else [])]
    data = _dir(environ, "XDG_DATA_HOME", account / ".local" / "share")
    icons = data / "icons" / "hicolor"
    return [data / "applications" / f"{APP_ID}.desktop", data / "applications" / "hermes.desktop",
            data / "applications" / "Hermes.desktop", *(icons / size / "apps" / "hermes.png" for size in _ICON_SIZES)]


def agent_installed(root: Path) -> bool:
    """A Python agent install is under the root: source or an environment is enough."""
    checkout = root / "hermes-agent"
    return any((checkout / sub).is_dir() for sub in ("src/hermes", "hermes_cli", "venv", ".venv"))


def summary(root: Path, account: Path, environ: Mapping[str, str], *, steward: str | None,
            platform: str = sys.platform) -> dict[str, object]:
    """`--gui-summary`: what is installed, so the desktop app can offer only the options that apply
    (`main`'s keys)."""
    userdata = userdata_dir(account, environ, platform)
    built = [p for p in built_artifacts(root) if p.exists()]
    packaged = [p for p in packaged_app_paths(account, environ, platform) if p.exists()]
    return {
        "hermes_home": str(root),
        "agent_installed": agent_installed(root),
        "gui_installed": bool(built or packaged or userdata.exists() or install_record(root).exists()),
        "source_built_artifacts": [str(p) for p in built],
        "packaged_app_paths": [str(p) for p in packaged],
        "userdata_dir": str(userdata),
        "userdata_exists": userdata.exists(),
        "platform": platform,
        "steward": steward,
        "code_removal_allowed": steward is None,
    }


def remove_path(path: Path) -> bool:
    if path.is_symlink() or path.is_file():
        path.unlink()
    elif path.is_dir():
        shutil.rmtree(path)
    else:
        return False
    return True


def uninstall(root: Path, account: Path, environ: Mapping[str, str], say: Say, *, remove_userdata: bool = True,
              platform: str = sys.platform) -> list[Path]:
    """Remove the app's footprint (its data folder too unless kept); what was removed."""
    removed: list[Path] = []

    def each(paths: list[Path]) -> bool:
        found = False
        for path in (p for p in paths if p.exists() or p.is_symlink()):
            found = True
            try:
                if remove_path(path):
                    say(f"✓ Removed {path}")
                    removed.append(path)
            except OSError as error:
                say(f"⚠ Could not remove {path}: {error}")
        return found

    say("→ Removing built GUI artifacts (renderer, release, node_modules)...")
    each([*built_artifacts(root), install_record(root)])
    say("→ Removing installed desktop app...")
    if not each(packaged_app_paths(account, environ, platform)):
        say("→ No packaged desktop app found in standard locations")
    if remove_userdata and (userdata := userdata_dir(account, environ, platform)).exists():
        say("→ Removing desktop app data (Electron userData)...")
        each([userdata])
    if not removed:
        say("→ No desktop GUI artifacts found to remove")
    if platform.startswith("linux"):
        entries = _dir(environ, "XDG_DATA_HOME", account / ".local" / "share") / "applications"
        if any(p.parent == entries for p in removed):
            for tool in _refresh_menus(entries):
                say(f"✓ Refreshed the application menu cache ({tool})")
        say(f"→ {PACKAGE_HINT}")
    return removed


def _refresh_menus(applications: Path) -> list[str]:
    """Reindex the menu caches so the removed entry leaves the launcher (each tool only where it exists)."""
    plasma = shutil.which("kbuildsycoca6") or shutil.which("kbuildsycoca5")
    database = shutil.which("update-desktop-database")
    commands = ([[database, str(applications)]] if database else []) + ([[plasma, "--noincremental"]] if plasma else [])
    ran: list[str] = []
    for argv in commands:
        try:
            done = subprocess.run(argv, capture_output=True, timeout=60, check=False)
        except (OSError, subprocess.TimeoutExpired):
            continue
        if done.returncode == 0:
            ran.append(Path(argv[0]).name)
    return ran
