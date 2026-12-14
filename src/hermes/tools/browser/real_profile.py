"""Real-profile browsing (`browser.use_real_profile`): the user's default Chromium browser, signed in.

Never the live profile: Chromium 136+ refuses remote debugging on its default user-data-dir and the user's own
browser holds it. The active source profile is snapshotted into `<home>/browser-profile/<browser>` (the auth
databases through SQLite's online backup, never a raw copy of a live file) and the user's REAL browser binary is
started on the copy without the packaged-Chromium keychain switches, so cookies the OS keychain encrypted decrypt
as in the user's own browser. One such browser per home serves every conversation of that profile; turning the
consent off stops it and deletes the snapshot store. As `main`'s browser/session_real_profile.py and
hermes_cli/browser_connect.py, whose messages these are.
"""

import contextlib
import json
import logging
import ntpath
import os
import posixpath
import re
import shutil
import sqlite3
import sys
import threading
import time
from collections.abc import Callable, Generator, Iterable, Mapping
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Literal

import psutil

if sys.platform == "win32":
    import ctypes
    import winreg
    from ctypes import wintypes

from hermes.core.units import Seconds, seconds
from hermes.tools.browser import cdp, persistent
from hermes.tools.browser.local import LaunchError, browser_environ
from hermes.tools.browser.settings import Settings, read
from hermes.tools.exec.spawn import run
from hermes.tools.registry.types import ToolContext

logger = logging.getLogger(__name__)

RP = "browser.use_real_profile is on, but "
_LOCK_TIMEOUT_S = 30.0
# No hang monitor / popup blocking / repost prompt on an unattended browser driving the user's sessions.
# Chrome >= 158 on macOS encrypts cookies with another key ("v11") in any user-data-dir but its own default
# (KeychainKeyProviderUserDataDirProtection) and deletes the snapshot's "v10" cookies: every site signed out.
EXTRA_FLAGS = ("--disable-hang-monitor", "--disable-popup-blocking", "--disable-prompt-on-repost",
               "--disable-features=KeychainKeyProviderUserDataDirProtection")
# Below this share of the snapshot's unexpired cookies left in the launched browser, Chromium purged the copy
# (it deletes every cookie it cannot decrypt: Windows app-bound encryption, a keychain key bound to the folder).
_MIN_SURVIVING_COOKIE_SHARE = 0.1
_CHROME_EPOCH_OFFSET_S = 11644473600
_JAR_QUERY_TIMEOUT_S = 10.0
UNSUPPORTED_CHANNEL = "__unsupported_channel__"
STORE = "browser-profile"
DONE_MARKER = ".hermes-snapshot-complete"
LOCKED_PREFIX = "[profile-locked] "
Blocker = Literal["no_default_browser", "no_profile"]


@dataclass(frozen=True, slots=True)
class _Browser:
    """One Chromium-family product: where it installs and keeps its profile on each platform."""

    key: str
    mac_app: str
    mac_support: tuple[str, ...]          # under ~/Library/Application Support
    win_install: tuple[tuple[str, ...], ...]  # under Program Files / LOCALAPPDATA
    win_profile: tuple[str, ...]          # under LOCALAPPDATA
    linux_bins: tuple[str, ...]           # PATH names
    linux_paths: tuple[str, ...]          # known absolute install paths
    linux_config: str                     # under $XDG_CONFIG_HOME


# Launch-candidate order. Brave Origin is a distinct install identity from Brave (its own profile folder).
BROWSERS = (
    _Browser("chrome", "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome", ("Google", "Chrome"),
             (("Google", "Chrome", "Application", "chrome.exe"),), ("Google", "Chrome", "User Data"),
             ("google-chrome", "google-chrome-stable"),
             ("/opt/google/chrome/chrome", "/usr/bin/google-chrome", "/usr/bin/google-chrome-stable"), "google-chrome"),
    _Browser("chromium", "/Applications/Chromium.app/Contents/MacOS/Chromium", ("Chromium",),
             (("Chromium", "Application", "chrome.exe"), ("Chromium", "Application", "chromium.exe")),
             ("Chromium", "User Data"), ("chromium-browser", "chromium"),
             ("/usr/bin/chromium-browser", "/usr/bin/chromium"), "chromium"),
    _Browser("brave", "/Applications/Brave Browser.app/Contents/MacOS/Brave Browser",
             ("BraveSoftware", "Brave-Browser"),
             (("BraveSoftware", "Brave-Browser", "Application", "brave.exe"),),
             ("BraveSoftware", "Brave-Browser", "User Data"), ("brave-browser", "brave-browser-stable", "brave"),
             ("/usr/bin/brave-browser", "/usr/bin/brave-browser-stable", "/usr/bin/brave", "/snap/bin/brave",
              "/opt/brave.com/brave/brave-browser", "/opt/brave.com/brave/brave", "/opt/brave-bin/brave"),
             "BraveSoftware/Brave-Browser"),
    _Browser("brave-origin", "/Applications/Brave Origin.app/Contents/MacOS/Brave Origin",
             ("BraveSoftware", "Brave-Origin"),
             (("BraveSoftware", "Brave-Origin", "Application", "brave.exe"),
              ("BraveSoftware", "Brave-Origin", "Application", "brave-origin.exe")),
             ("BraveSoftware", "Brave-Origin", "User Data"), ("brave-origin",),
             ("/usr/bin/brave-origin", "/opt/brave.com/brave-origin/brave-origin",
              "/opt/brave.com/brave-origin-nightly/brave-origin"), "BraveSoftware/Brave-Origin"),
    _Browser("edge", "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge", ("Microsoft Edge",),
             (("Microsoft", "Edge", "Application", "msedge.exe"),), ("Microsoft", "Edge", "User Data"),
             ("microsoft-edge", "microsoft-edge-stable"),
             ("/usr/bin/microsoft-edge", "/usr/bin/microsoft-edge-stable", "/opt/microsoft/msedge/microsoft-edge",
              "/opt/microsoft/msedge/msedge"), "microsoft-edge"),
)
_BY_KEY = {b.key: b for b in BROWSERS}

# Default-browser identifiers per platform: a stable map plus the pre-release channels, matched FIRST so a
# Beta/Dev/Canary default fails closed instead of driving the stable profile (a different account).
_WINDOWS_PROGIDS = (("chromehtml", "chrome"), ("msedgehtm", "edge"), ("braveohtml", "brave-origin"),
                    ("bravehtml", "brave"), ("chromiumhtm", "chromium"))
_WINDOWS_CHANNELS = ("chromebhtml", "chromedhtml", "chromesshtml", "chromecanaryhtml", "msedgebhtml", "msedgedhtml",
                     "msedgechtml", "bravebetahtml", "bravenightlyhtml", "braveobhtml", "braveodhtml", "braveoshtm")
# Substring match: brave-origin before brave, since `brave-origin.desktop` contains `brave`.
_LINUX_DESKTOPS = (("google-chrome", "chrome"), ("com.google.chrome", "chrome"), ("chromium", "chromium"),
                   ("brave-origin", "brave-origin"), ("brave", "brave"), ("microsoft-edge", "edge"),
                   ("com.microsoft.edge", "edge"), ("msedge", "edge"))
_LINUX_CHANNELS = ("google-chrome-beta", "google-chrome-unstable", "google-chrome-canary", "com.google.chrome.beta",
                   "com.google.chrome.dev", "com.google.chrome.canary", "microsoft-edge-beta", "microsoft-edge-dev",
                   "microsoft-edge-canary", "brave-browser-beta", "brave-browser-nightly", "brave-browser-dev",
                   "brave-origin-beta", "brave-origin-nightly", "brave-origin-dev")
_LINUX_FLATPAK = {"chrome": "com.google.Chrome", "chromium": "org.chromium.Chromium", "brave": "com.brave.Browser",
                  "edge": "com.microsoft.Edge"}
_LINUX_SNAP = {"chromium": ("snap", "chromium", "common", "chromium"),
               "brave": ("snap", "brave", "current", ".config", "BraveSoftware", "Brave-Browser")}
# Exact match: `com.google.chrome.beta` is not `com.google.chrome`.
_DARWIN_BUNDLES = (("com.google.chrome", "chrome"), ("com.microsoft.edgemac", "edge"), ("com.brave.browser", "brave"),
                   ("com.brave.browser.origin", "brave-origin"), ("org.chromium.chromium", "chromium"))
_DARWIN_CHANNELS = ("com.google.chrome.beta", "com.google.chrome.dev", "com.google.chrome.canary",
                    "com.microsoft.edgemac.beta", "com.microsoft.edgemac.dev", "com.microsoft.edgemac.canary",
                    "com.brave.browser.beta", "com.brave.browser.nightly", "com.brave.browser.origin.beta",
                    "com.brave.browser.origin.dev", "com.brave.browser.origin.nightly")


def _system() -> str:
    return {"darwin": "Darwin", "win32": "Windows"}.get(sys.platform, "Linux")


def _home_dir(env: Mapping[str, str]) -> str:
    return env.get("HOME") or os.path.expanduser("~")


def data_dir(browser: str, env: Mapping[str, str], system: str | None = None) -> str | None:
    """The browser's default user-data-dir. Linux tries native ($XDG_CONFIG_HOME), snap, then Flatpak: the
    first that exists, else native so the error names it."""
    b = _BY_KEY.get(browser)
    if b is None:
        return None
    system = system or _system()
    home = _home_dir(env)
    if system == "Darwin":
        return posixpath.join(home, "Library", "Application Support", *b.mac_support)
    if system == "Windows":
        return ntpath.join(env.get("LOCALAPPDATA") or ntpath.join(home, "AppData", "Local"), *b.win_profile)
    parts = b.linux_config.split("/")
    candidates = [posixpath.join(env.get("XDG_CONFIG_HOME") or posixpath.join(home, ".config"), *parts)]
    if browser in _LINUX_SNAP:
        candidates.append(posixpath.join(home, *_LINUX_SNAP[browser]))
    if browser in _LINUX_FLATPAK:
        candidates.append(posixpath.join(home, ".var", "app", _LINUX_FLATPAK[browser], "config", *parts))
    return next((c for c in candidates if os.path.isdir(c)), candidates[0])


def _first_file(paths: Iterable[str]) -> str | None:
    return next((p for p in paths if p and os.path.isfile(p)), None)


def executable(browser: str, env: Mapping[str, str], system: str | None = None) -> str | None:
    """The browser's own binary (never the packaged Chromium)."""
    b = _BY_KEY.get(browser)
    if b is None:
        return None
    system = system or _system()
    if system == "Darwin":
        return _first_file((b.mac_app,))
    if system == "Windows":
        bases = (env.get("PROGRAMFILES", r"C:\Program Files"), env.get("PROGRAMFILES(X86)", r"C:\Program Files (x86)"),
                 env.get("LOCALAPPDATA", ntpath.join(_home_dir(env), "AppData", "Local")))
        return _first_file(ntpath.join(base, *parts) for base in bases for parts in b.win_install)
    found = next(filter(None, (shutil.which(name, path=env.get("PATH")) for name in b.linux_bins)), None)
    return found or _first_file(b.linux_paths)


def _classify(value: str, channels: Iterable[str], table: Iterable[tuple[str, str]],
              match: Callable[[str, str], bool]) -> str | None:
    if any(match(value, channel) for channel in channels):
        return UNSUPPORTED_CHANNEL
    return next((key for fragment, key in table if match(value, fragment)), None)


def _stdout(argv: list[str], env: Mapping[str, str]) -> str | None:
    try:
        done = run(argv, cwd=_home_dir(env), env=env, timeout=5.0, merge=False)
    except OSError:
        return None
    return done.output.decode("utf-8", "replace")


def launchservices_https_handler(dump: str) -> str | None:
    """The bundle id registered for `https` in `defaults read ... LSHandlers` output. Only the
    `LSHandlerURLScheme = https` entry counts; its nested LSHandlerPreferredVersions block (a version number on
    macOS 26) is dropped before the role values are read."""
    entries: list[str] = []
    depth, buf = 0, []
    for ch in dump:
        depth += (ch == "{") - (ch == "}")
        if ch == "{" and depth == 1:
            buf = []
        elif ch == "}" and depth == 0:
            entries.append("".join(buf))
        elif depth >= 1:
            buf.append(ch)
    for entry in entries:
        low = entry.lower()
        if not re.search(r'lshandlerurlscheme\s*=\s*"?https"?\s*;', low):
            continue
        low = re.sub(r"lshandlerpreferredversions\s*=\s*\{[^}]*\}\s*;", "", low)
        roles = re.findall(r'lshandlerrole(?:all|viewer)\s*=\s*"?([a-z0-9.\-]+)"?\s*;', low)
        return next((role for role in roles if role != "-"), None)
    return None


def _windows_progid() -> str | None:
    """The https ProgId as the Shell resolves it, else the registry (Windows 11 25H2 writes only
    `UserChoiceLatest\\ProgId`; the legacy `UserChoice` key can be stale)."""
    if sys.platform != "win32":
        return None
    try:
        query = ctypes.WinDLL("shlwapi", use_last_error=True).AssocQueryStringW
        query.argtypes = [wintypes.DWORD, wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.LPWSTR,
                          ctypes.POINTER(wintypes.DWORD)]
        query.restype = ctypes.c_long
        buf = ctypes.create_unicode_buffer(256)
        size = wintypes.DWORD(len(buf))
        if query(0, 20, "https", None, buf, ctypes.byref(size)) == 0 and buf.value:  # 20 = ASSOCSTR_PROGID
            return buf.value
    except (AttributeError, OSError):
        pass
    assoc = r"Software\Microsoft\Windows\Shell\Associations\UrlAssociations\https"
    for sub in (r"UserChoiceLatest\ProgId", "UserChoice"):
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, rf"{assoc}\{sub}") as key:
                prog_id, _ = winreg.QueryValueEx(key, "ProgId")
        except OSError:
            continue
        if prog_id:
            return str(prog_id)
    return None


def default_browser(env: Mapping[str, str], system: str | None = None) -> str | None:
    """The default browser's key, `UNSUPPORTED_CHANNEL` for a pre-release Chromium, None when it is not a
    supported Chromium (Firefox, Safari) or cannot be read."""
    system = system or _system()
    if system == "Windows":
        prog_id = _windows_progid()
        return _classify(prog_id.lower(), _WINDOWS_CHANNELS, _WINDOWS_PROGIDS, str.startswith) if prog_id else None
    if system == "Darwin":
        out = _stdout(["defaults", "read", "com.apple.LaunchServices/com.apple.launchservices.secure",
                       "LSHandlers"], env)
        bundle = launchservices_https_handler(out) if out is not None else None
        return _classify(bundle.lower(), _DARWIN_CHANNELS, _DARWIN_BUNDLES, str.__eq__) if bundle else None
    out = (_stdout(["xdg-settings", "get", "default-web-browser"], env) or "").strip().lower()
    return _classify(out, _LINUX_CHANNELS, _LINUX_DESKTOPS, str.__contains__)


def blocker(env: Mapping[str, str]) -> Blocker | None:
    """Why the consent cannot work on this machine (checked before the user turns it on): no supported,
    installed stable Chromium is the default browser, or it has never been launched (no profile yet)."""
    browser = default_browser(env)
    if browser in (None, UNSUPPORTED_CHANNEL) or not executable(browser, env):
        return "no_default_browser"
    src = data_dir(browser, env)
    return None if src and os.path.isdir(src) else "no_profile"


def unsupported_reason(browser: str | None) -> str | None:
    if browser is None:
        return (RP + "your default browser is not a supported Chromium browser (Chrome, Edge, Brave, "
                "Brave Origin, Chromium). Real-profile browsing requires a Chromium default; "
                "set one or turn the toggle off.")
    if browser == UNSUPPORTED_CHANNEL:
        return (RP + "your default browser is a pre-release Chromium channel (Beta / Dev / Canary), which "
                "real-profile browsing does not support. Set your default to a "
                "stable Chrome / Edge / Brave / Brave Origin / Chromium, or turn the toggle off.")
    return None


def fallback_note(error: str) -> str:
    """The tool-result note when the profile cannot load and a fresh browser serves instead."""
    return (f"{error} Using a fresh browser without the user's logins for this session instead; "
            "tell the user if the task needs their accounts.")


# --- the snapshot ----------------------------------------------------------------------------------

# Caches, telemetry and replay-prone state (extensions and service workers wedge a fresh renderer) stay behind;
# only auth/login state is kept. SQLite sidecars never travel: the databases come through online backup.
_IGNORES = ("*Cache*", "Extensions", "Extension*", "Local Extension Settings", "Service Worker", "IndexedDB",
            "Crash Reports", "Crashpad", "BrowserMetrics*", "Snapshots", "OptimizationGuide*",
            "optimization_guide_model_store", "Safe Browsing", "SafetyTips", "OnDeviceHeadSuggestModel",
            "segmentation_platform", "Sync Data", "Shared Dictionary", "History*", "Favicons*", "Singleton*",
            "RunningChromeVersion", "SingletonSocket", "*.tmp", "*-journal", "*-wal", "*-shm",
            "BrowserMetrics-spare.pma")
# Re-synced from the live profile on every consented launch (relative to a profile folder).
_AUTH_FILES = ("Cookies", "Network/Cookies", "Login Data", "Login Data For Account", "Web Data", "Preferences")
_SQLITE_AUTH = frozenset({"Cookies", "Login Data", "Login Data For Account", "Web Data"})
_SESSION_AUTH = frozenset({"Cookies"})   # what keeps the copy signed in; the rest is passwords and autofill
_BACKUP_DEADLINE_S = 5.0
_OPTIONAL_BACKUP_DEADLINE_S = 0.5
DB_LOCKED = "SQLite backup made no progress within five seconds — a running browser holds a write lock on it"


def copy_dir(home: Path, browser: str) -> Path:
    return home / STORE / browser


def _last_used(src: str) -> str:
    """The profile folder the browser last used (`Local State` profile.last_used), else `Default`: the signed-in
    session usually lives in the profile actually browsed."""
    try:
        with open(os.path.join(src, "Local State"), encoding="utf-8-sig", errors="replace") as fh:
            last = ((json.load(fh).get("profile") or {}).get("last_used")) or "Default"
    except (OSError, ValueError, AttributeError):
        last = "Default"
    return last if isinstance(last, str) and os.path.isdir(os.path.join(src, last)) else "Default"


def source_profile(src: str, pin: str) -> tuple[str | None, str | None]:
    """`(profile folder, error)`: the pin when set, else the last used. A pin missing under *src* fails closed:
    falling back would browse as another identity."""
    if pin:
        if os.path.isdir(os.path.join(src, pin)):
            return pin, None
        return None, (f"browser.real_profile_pin is set to '{pin}' but that profile directory does not "
                      f"exist under {src!r}. Profile directories are named like 'Default' or 'Profile 2' "
                      f"— list them with: ls {src!r}. Fix the pin, or remove it to fall back to the "
                      "last-used profile.")
    return _last_used(src), None


def _secure(path: Path, *, contents: bool = False) -> None:
    """Owner-only: the snapshot holds copies of the user's cookies and saved logins. Best effort."""
    with contextlib.suppress(OSError):
        if not contents:
            os.chmod(path, 0o700)
            return
        for root, dirs, files in os.walk(path):
            for name in dirs:
                os.chmod(os.path.join(root, name), 0o700)
            for name in files:
                os.chmod(os.path.join(root, name), 0o600)


def _copy_auth(src_file: Path, dst_file: Path, deadline_s: float) -> str | None:
    """Copy one auth file; None on success, else why. A database that cannot be backed up consistently within
    the deadline is refused, never copied raw (a raw copy can lose committed WAL)."""
    dst_file.parent.mkdir(parents=True, exist_ok=True)
    try:
        if src_file.name not in _SQLITE_AUTH:
            shutil.copy2(src_file, dst_file)
            return None
        deadline = time.monotonic() + deadline_s
        last: list[int | None] = [None]

        def progress(status: int, remaining: int, total: int) -> None:
            before = total if last[0] is None else last[0]
            last[0] = remaining
            if status != sqlite3.SQLITE_DONE and time.monotonic() >= deadline:
                # A held write lock leaves `remaining` unchanged; a big file on a slow disk keeps shrinking it.
                if remaining < before:
                    raise TimeoutError(f"SQLite backup exceeded {_BACKUP_DEADLINE_S:g}s while still making progress")
                raise TimeoutError(DB_LOCKED)

        with contextlib.closing(sqlite3.connect(src_file.resolve().as_uri() + "?mode=ro", uri=True,
                                                timeout=0.0)) as source, \
                contextlib.closing(sqlite3.connect(dst_file, timeout=0.0)) as out:
            source.backup(out, pages=256, progress=progress, sleep=0.1)
        return None
    except (OSError, sqlite3.Error) as error:
        logger.debug("real-profile: could not copy %s: %s", src_file, error)
        return str(error) or type(error).__name__


def _mirror_auth(src: str, dst: str, profile: str) -> dict[str, str]:
    """The source profile's auth files into the copy's `Default`; `{name: reason}` for the session-cookie
    databases that could not be copied. Locked password/autofill databases are skipped."""
    failed: dict[str, str] = {}
    for rel in _AUTH_FILES:
        source = Path(src, profile, rel)
        if not source.is_file():
            continue
        base = os.path.basename(rel)
        session = base in _SESSION_AUTH
        reason = _copy_auth(source, Path(dst, "Default", rel),
                            _BACKUP_DEADLINE_S if session else _OPTIONAL_BACKUP_DEADLINE_S)
        if not reason or base not in _SQLITE_AUTH:
            continue
        if session:
            failed[rel] = reason
        else:
            logger.info("real-profile snapshot: skipped %s (%s); session cookies still copied", rel,
                        "the running browser holds a write lock on it" if reason == DB_LOCKED else reason)
    return failed


def _unavailable_auth(browser: str, failed: Mapping[str, str]) -> str:
    names = ", ".join(failed)
    if all(reason == DB_LOCKED for reason in failed.values()):
        return (f"{browser} is running and holds the profile's {names} with a write lock, so their "
                "SQLite backup made no progress within five seconds. Hermes does not fall back to a "
                "raw file copy (it could lose committed logins). Fully quit "
                f"{browser} (including any background instance) and retry, or turn "
                "browser.use_real_profile off.")
    details = "; ".join(f"{name}: {reason}" for name, reason in failed.items())
    return (f"could not read the '{browser}' profile's login data ({details}). "
            f"Close {browser} and retry, or turn browser.use_real_profile off.")


def profile_locked(src: str, profile: str) -> bool:
    """The profile's cookie database cannot be opened (Windows: a running browser holds it deny-all). A fast
    probe before the copy; never true on POSIX, where a running browser locks only the password databases."""
    db = _first_file(os.path.join(src, profile, rel) for rel in (os.path.join("Network", "Cookies"), "Cookies"))
    if not db:
        return False
    try:
        with open(db, "rb"):
            return False
    except OSError as error:
        return isinstance(error, PermissionError)


def _locked_error(browser: str, autoclose: bool) -> str:
    """Never closes anything: closing the browser is destructive and needs the user's per-attempt approval."""
    if autoclose:
        message = (f"{browser} is running and has its profile locked, so its login data can't be copied "
                   "yet. Hermes can close it for you (this quits the browser — you'll lose unsaved "
                   "tabs). Ask the user to confirm, then close it and retry; if it's still locked after "
                   "that, they must fully quit it (including any background/tray instance).")
    else:
        message = (f"{browser} is running and has its profile locked, so its login data can't be copied. "
                   "Fully quit the browser (including any background/tray instance) and retry, or turn "
                   "browser.use_real_profile off. (Enable browser.real_profile_autoclose to let Hermes "
                   "offer to close it for you.)")
    return LOCKED_PREFIX + message


def snapshot_error(error: str) -> str:
    """A locked profile names the approved-close command, which the agent must ask the user about first."""
    if error.startswith(LOCKED_PREFIX):
        return (error[len(LOCKED_PREFIX):] + " To close it (only after the user approves — it "
                "quits their browser and loses unsaved tabs), run: `hermes browser close-profile`; the next "
                "browser session then uses the profile.")
    return RP + error


def _sync_local_state(src: str, dst: str, profile: str) -> None:
    """`Local State` rewritten for the copy's single `Default`, carrying the SOURCE profile's identity: verbatim
    it names profiles the copy lacks (signed out), and a foreign identity makes Chrome ask "Continue as"."""
    target = os.path.join(dst, "Local State")
    with contextlib.suppress(OSError):
        if os.path.isfile(os.path.join(src, "Local State")):
            shutil.copy2(os.path.join(src, "Local State"), target)
    try:
        with open(target, encoding="utf-8-sig") as fh:
            state = json.load(fh)
        prof = state.get("profile")
        if isinstance(prof, dict):
            cache = prof.get("info_cache")
            if isinstance(cache, dict) and (entry := cache.get(profile) or cache.get("Default")):
                prof["info_cache"] = {"Default": entry}
            prof["last_used"] = "Default"
            prof["last_active_profiles"] = ["Default"]
        with open(target, "w", encoding="utf-8") as fh:
            json.dump(state, fh)
    except (OSError, ValueError, AttributeError) as error:
        logger.debug("real-profile snapshot: could not normalize Local State: %s", error)


def _copy_tree(src: str, dst: str, profile: str) -> None:
    """The active profile folder into the copy's `Default`, minus caches and the SQLite auth databases."""
    target = os.path.join(dst, "Default")
    shutil.rmtree(target, ignore_errors=True)
    try:
        shutil.copytree(os.path.join(src, profile), target, dirs_exist_ok=True, symlinks=False,
                        ignore=shutil.ignore_patterns(*_IGNORES, *_SQLITE_AUTH), ignore_dangling_symlinks=True)
    except shutil.Error as many:
        logger.info("real-profile snapshot: %d file(s) skipped copying %s/%s",
                    len(many.args[0]) if many.args else 0, src, profile)


def _drop_singletons(dst: str) -> None:
    for leftover in ("SingletonLock", "SingletonSocket", "SingletonCookie"):
        with contextlib.suppress(OSError):
            os.unlink(os.path.join(dst, leftover))


def _marker_source(marker: str) -> str | None:
    try:
        with open(marker, encoding="utf-8-sig") as fh:
            return fh.read().strip() or None
    except OSError:
        return None


def snapshot(home: Path, browser: str, src: str | None, *, pin: str, autoclose: bool) -> tuple[str | None, str | None]:
    """Snapshot *browser*'s active profile (*src*) into the copy folder: `(folder, error)`. The completion marker
    is written last, so a torn copy is redone; a locked live profile reuses a completed snapshot of the same
    source profile (logins as of that copy) and otherwise fails with the locked error."""
    if not src or not os.path.isdir(src):
        return None, (f"profile directory for '{browser}' was not found ({src!r}). "
                      "Launch that browser at least once, or turn browser.use_real_profile off.")
    profile, error = source_profile(src, pin)
    if error or not profile:
        return None, error
    dst = str(copy_dir(home, browser))
    marker = os.path.join(dst, DONE_MARKER)
    populated = os.path.isfile(marker)
    same_source = populated and _marker_source(marker) == profile
    if profile_locked(src, profile):
        if same_source:
            _drop_singletons(dst)
            logger.info("real-profile: %s holds its profile lock; reusing the last snapshot in %s", browser, dst)
            return dst, None
        return None, _locked_error(browser, autoclose)
    try:
        if populated and not same_source:
            # Never let an interrupted switch leave another profile's marker vouching for these cookies.
            os.unlink(marker)
        os.makedirs(dst, exist_ok=True)
        for path in (Path(dst).parent, Path(dst)):
            _secure(path)
        _sync_local_state(src, dst, profile)
        if not populated:
            _copy_tree(src, dst, profile)
        failed = _mirror_auth(src, dst, profile)
        if failed:
            return None, _unavailable_auth(browser, failed)
        _drop_singletons(dst)
        try:
            with open(marker, "w", encoding="utf-8") as fh:
                fh.write(profile)
        except OSError as error:
            logger.debug("real-profile snapshot: could not write done marker: %s", error)
        _secure(Path(dst), contents=True)
    except OSError as error:
        return None, f"could not snapshot the '{browser}' profile into {dst}: {error}"
    return dst, None


def revoke(home: Path) -> None:
    """Consent is off: stop this home's real-profile browser and delete the snapshot store (the copies of the
    user's cookies and logins), so revoking consent removes them. Idempotent; nothing to do without a store."""
    root = home / STORE
    if not root.is_dir():
        return
    persistent.PROFILES.stop_below(root.resolve())
    shutil.rmtree(root, ignore_errors=True)
    logger.info("real-profile: removed snapshot store %s (consent off)", root)


def snapshot_cookies(folder: str) -> int:
    """Unexpired persistent cookies in the snapshot (session cookies are not loaded by a fresh start)."""
    default = Path(folder) / "Default"
    db = next((p for p in (default / "Network" / "Cookies", default / "Cookies") if p.is_file()), None)
    if db is None:
        return 0
    now = int((time.time() + _CHROME_EPOCH_OFFSET_S) * 1_000_000)
    try:
        with contextlib.closing(sqlite3.connect(f"{db.absolute().as_uri()}?mode=ro", uri=True)) as con:
            return int(con.execute("SELECT count(*) FROM cookies WHERE expires_utc > ?", (now,)).fetchone()[0])
    except sqlite3.Error as error:
        logger.debug("real-profile: could not count the snapshot's cookies in %s: %s", db, error)
        return 0


def live_cookies(cdp_url: str, environ: Mapping[str, str]) -> list[dict[str, object]] | None:
    """The cookies the launched browser holds (`Storage.getCookies` waits for the store's load, so the rows it
    could not decrypt are already gone); None when it cannot be asked."""
    try:
        result = cdp.call_once(cdp_url, "Storage.getCookies", {}, None, _JAR_QUERY_TIMEOUT_S, environ)
    except (OSError, TimeoutError, ValueError, cdp.CdpError) as error:
        logger.debug("real-profile: could not read the copy-browser's cookies: %s", error)
        return None
    cookies = result.get("cookies")
    return list(cookies) if isinstance(cookies, list) else []


def purged_error(browser: str, folder: str, copied: int, live: int) -> str:
    """The copy's cookies were deleted at start: its marker goes, so a later locked launch never reuses it."""
    with contextlib.suppress(OSError):
        os.unlink(os.path.join(folder, DONE_MARKER))
    return (f"{RP}{browser} deleted the copied cookies when it started on the copy ({live} of {copied} "
            "left): it could not decrypt them, because the copy's encryption key differs from your own "
            "profile's (Chrome's app-bound cookie encryption on Windows does this). The copy would be signed "
            "out of every site. To browse signed in, start your browser with a debugging port and attach it "
            "with /browser connect, or turn the toggle off.")


# --- the browser -----------------------------------------------------------------------------------


class _Homes:
    """One launch lock per home: a slow or abandoned launch in one profile never makes another wait. The
    process's one instance owns the table (concurrent conversations of a home rendezvous on its lock)."""

    def __init__(self) -> None:
        self._guard = threading.Lock()
        self._locks: dict[str, threading.Lock] = {}

    def lock(self, home: Path) -> threading.Lock:
        with self._guard:
            return self._locks.setdefault(str(home), threading.Lock())


HOMES = _Homes()


@dataclass(frozen=True, slots=True)
class Launch:
    """What the persistent launcher needs to start the user's browser on the copy."""

    browser: str
    settings: Settings                   # executable = the real binary, user_data_dir = the copy, its flags
    prepare: Callable[[], str | None]    # inside the launch step: the snapshot (an error refuses the launch)
    verify: Callable[[str], str | None]  # after the launch, given the CDP URL: the cookie-survival check


def plan(ctx: ToolContext, settings: Settings, pin: str, autoclose: bool) -> tuple[Launch | None, str | None]:
    """The launch for this profile's real-profile browser, or why it cannot be (the caller falls back to a
    fresh browser and says so). Consent is the caller's check."""
    if settings.engine == "lightpanda":
        return None, (RP + "browser.engine is set to 'lightpanda', which cannot load a real Chromium profile. "
                      "Set browser.engine to 'auto' to use real-profile browsing, or turn the toggle off.")
    env = browser_environ(ctx)
    browser = default_browser(env)
    if (unsupported := unsupported_reason(browser)) is not None or browser is None:
        return None, unsupported
    binary = executable(browser, env)
    if binary is None:
        return None, (f"{RP}the real browser binary for '{browser}' could not be found. "
                      "Reinstall it or turn the toggle off.")
    home = Path(ctx.home.path)
    folder = str(copy_dir(home, browser))
    copied: list[int] = []

    def prepare() -> str | None:
        done, error = snapshot(home, browser, data_dir(browser, env), pin=pin, autoclose=autoclose)
        if error or not done:
            return snapshot_error(error or "")
        copied.append(snapshot_cookies(done))
        return None

    def verify(cdp_url: str) -> str | None:
        if not copied or not copied[0]:
            return None
        cookies = live_cookies(cdp_url, ctx.environ)
        if cookies is None or len(cookies) >= copied[0] * _MIN_SURVIVING_COOKIE_SHARE:
            return None
        logger.warning("real-profile: %s deleted the snapshot's cookies at startup (%d of %d left)", browser,
                       len(cookies), copied[0])
        return purged_error(browser, folder, copied[0], len(cookies))

    own = replace(settings, executable=binary, user_data_dir=folder,
                  chromium_args=(*EXTRA_FLAGS, *settings.chromium_args))
    return Launch(browser, own, prepare, verify), None


def acquire(ctx: ToolContext, settings: Settings) -> persistent.ProfileUse:
    """A hold on this profile's real-profile browser, started (or attached to) now; LaunchError says why it
    cannot serve. Consent is the caller's check."""
    with home_lock(Path(ctx.home.path)):
        launch, error = plan(ctx, settings, settings.real_profile_pin, settings.real_profile_autoclose)
        if launch is None:
            raise LaunchError(error or "")
        return persistent.acquire(ctx, launch.settings, persistent.Hooks(launch.prepare, launch.verify))


# Fields Electron's `cookies.set` can carry; the rest of CDP's cookie record has no partition-side equivalent.
_COOKIE_FIELDS = ("name", "value", "domain", "path", "expires", "httpOnly", "secure", "session", "sameSite")


def _portable(cookie: dict[str, object]) -> dict[str, object] | None:
    """The fields the app's partition takes, or None for a cookie it cannot hold faithfully: a partitioned
    (CHIPS) cookie set unpartitioned would be sent in every top-level context, a wider scope than the site gave."""
    if cookie.get("partitionKey") or not cookie.get("name") or not cookie.get("domain"):
        return None
    return {k: cookie[k] for k in _COOKIE_FIELDS if k in cookie}


def export_signins(ctx: ToolContext) -> dict[str, object]:
    """For the Desktop's in-app browser (`hermes browser export-signins`): `{"status": "disabled"}` when consent
    is off (the app clears what it imported), `{"status": "error", "error": ...}` when the real-profile browser
    cannot serve, else the cookies it holds. The user's own browser decrypts its store; nothing is decrypted
    here. Only this process's hold is released afterwards: a conversation using the browser keeps it."""
    settings = read(ctx)
    if not settings.real_profile:
        revoke(Path(ctx.home.path))
        return {"status": "disabled"}
    try:
        lease = acquire(ctx, settings)
    except LaunchError as exc:
        return {"status": "error", "error": str(exc)}
    try:
        raw = live_cookies(lease.cdp_url, ctx.environ)
    finally:
        lease.stop()
    if raw is None:
        return {"status": "error", "error": "could not read cookies from the real-profile browser: no answer"}
    cookies = [c for c in map(_portable, raw) if c is not None]
    return {"status": "ok", "cookies": cookies, "skipped": len(raw) - len(cookies)}


def close_default(ctx: ToolContext, browser: str | None) -> tuple[bool, str]:
    """`hermes browser close-profile`: end the browser holding *browser*'s (else the default's) profile."""
    env = browser_environ(ctx)
    browser = browser or default_browser(env)
    if not browser or browser == UNSUPPORTED_CHANNEL:
        return False, "No supported Chromium default browser detected."
    src = data_dir(browser, env)
    if not src:
        return False, f"Could not resolve the {browser} profile directory."
    return close_holding(src, read(ctx).real_profile_pin)


@contextlib.contextmanager
def home_lock(home: Path) -> Generator[None]:
    lock = HOMES.lock(home)
    if not lock.acquire(timeout=_LOCK_TIMEOUT_S):
        raise LaunchError(RP + "the real-profile browser is already being prepared by another call that has not "
                          "finished. Retry after that call completes, or restart Hermes if it was abandoned.")
    try:
        yield
    finally:
        lock.release()


# --- `hermes browser close-profile` ----------------------------------------------------------------

_BROWSER_BINS = ("chrome", "chrome.exe", "chromium", "chromium.exe", "chrome_crashpad", "brave", "brave.exe",
                 "msedge", "msedge.exe", "google chrome")


def holders(src: str) -> list[psutil.Process]:
    """Chromium-family processes whose command line names this exact user-data-dir; never an unrelated one."""
    norm = os.path.normcase(os.path.normpath(src))
    found = []
    for proc in psutil.process_iter(["name", "cmdline"]):
        try:
            name = (proc.info.get("name") or "").lower()
            argv = proc.info.get("cmdline") or []
        except (psutil.NoSuchProcess, psutil.AccessDenied, OSError):
            continue
        joined = " ".join(argv)
        first = argv[0].lower() if argv else ""
        if not any(b in name or b in first for b in _BROWSER_BINS):
            continue
        if norm in os.path.normcase(os.path.normpath(joined)) or f"--user-data-dir={src}".lower() in joined.lower():
            found.append(proc)
    return found


def close_holding(src: str, pin: str, timeout: Seconds = seconds(15)) -> tuple[bool, str]:
    """Terminate the browser tree holding *src* and wait for the profile to free. Destructive (unsaved tabs are
    lost): run only with the user's approval."""
    procs = holders(src)
    if not procs:
        return False, "no matching browser process found holding the profile."
    gone = (psutil.NoSuchProcess, psutil.AccessDenied)
    targets = list(procs)
    for proc in procs:
        with contextlib.suppress(*gone):
            targets.extend(proc.children(recursive=True))
    for proc in targets:
        with contextlib.suppress(*gone):
            proc.terminate()
    alive = psutil.wait_procs(targets, timeout=min(timeout, 8.0))[1]
    for proc in alive:
        with contextlib.suppress(*gone):
            proc.kill()
    psutil.wait_procs(alive, timeout=3.0)
    profile = source_profile(src, pin)[0] or _last_used(src)
    deadline = time.monotonic() + timeout
    while profile_locked(src, profile):
        if time.monotonic() >= deadline:
            return False, ("closed the browser processes but the profile is still locked — "
                           "another instance may have relaunched (background/tray mode).")
        time.sleep(0.5)
    return True, "closed the browser and the profile lock released."
