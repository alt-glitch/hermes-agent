"""The Hermes process sharing a Chromium it started on an explicit user-data directory.

A profile has its own startup lock. A launch is leased by each connection using
that profile, even across homes. An unrecognized browser is never driven or stopped.
"""

import os
import socket
import stat
import threading
import weakref
from collections.abc import Callable
from contextlib import ExitStack, suppress
from dataclasses import dataclass, replace
from pathlib import Path

from hermes.tools.browser.local import DevToolsEndpoint, LaunchError, LocalBrowser, launch_chromium
from hermes.tools.browser.settings import Settings
from hermes.tools.registry.types import ToolContext


@dataclass
class _Launch:
    process: LocalBrowser
    directory: os.stat_result
    endpoint: os.stat_result
    singleton: os.stat_result | None
    users: int = 0

    def owns(self, folder: Path) -> bool:
        try:
            current = (folder / "DevToolsActivePort").lstat()
            return (os.path.samestat(self.directory, folder.lstat())
                    and os.path.samestat(self.endpoint, current)
                    and current.st_nlink == 1 and current.st_size == self.endpoint.st_size
                    and current.st_mtime_ns == self.endpoint.st_mtime_ns
                    and current.st_ctime_ns == self.endpoint.st_ctime_ns)
        except OSError:
            return False

    def stop(self, folder: Path) -> None:
        if not self.process.stop() or not self.owns(folder):
            return
        # Remove our endpoint before making the profile available for a new launch.
        try:
            (folder / "DevToolsActivePort").unlink()
        except OSError:
            return
        # An abrupt Chromium shutdown can leave its SingletonLock. Retire
        # only the exact link which identified this child on this host.
        if self.singleton is not None:
            with suppress(OSError):
                lock = folder / "SingletonLock"
                current = _singleton(folder, self.process)
                if current is not None and os.path.samestat(self.singleton, current):
                    lock.unlink()


def _singleton(folder: Path, browser: LocalBrowser) -> os.stat_result | None:
    link = folder / "SingletonLock"
    with suppress(FileNotFoundError):
        info = link.lstat()
        if stat.S_ISLNK(info.st_mode) and os.readlink(link) == f"{socket.gethostname()}-{browser.child.id.pid}":
            return info
    return None


class _Profile:
    def __init__(self, folder: Path) -> None:
        self.folder = folder
        self.lock = threading.Lock()
        self.current: _Launch | None = None

    def acquire(self, ctx: ToolContext, settings: Settings, hooks: Hooks | None = None) -> ProfileUse:
        with self.lock:
            ctx.check_profile()
            if ctx.cancel.is_set:
                raise LaunchError("Browser launch interrupted.")
            if self.current is not None and not self.current.process.alive():
                stale, self.current = self.current, None
                stale.stop(self.folder)
            if self.current is None:
                self.current = self._start(ctx, settings, hooks)
            elif not self.current.owns(self.folder):
                raise LaunchError("The shared Chromium profile changed. Reopen the browser and try again.")
            self.current.users += 1
            return ProfileUse(self, self.current)

    def _start(self, ctx: ToolContext, settings: Settings, hooks: Hooks | None) -> _Launch:
        # Inside the profile's lock: nothing else launches on, or prepares, this folder meanwhile.
        if hooks is not None and (refused := hooks.prepare()):
            raise LaunchError(refused)
        self.folder.mkdir(parents=True, exist_ok=True, mode=0o700)
        directory = self.folder.lstat()
        with ExitStack() as cleanup:
            pinned = replace(settings, user_data_dir=str(self.folder))
            browser = launch_chromium(ctx, pinned, f"profile:{self.folder}", own_binary=hooks is not None)
            cleanup.callback(browser.stop)
            if not isinstance(browser.endpoint, DevToolsEndpoint):
                raise LaunchError("The Chromium endpoint could not be verified.")
            launch = _Launch(browser, directory, browser.endpoint.identity, _singleton(self.folder, browser))
            if not launch.owns(self.folder):
                raise LaunchError("The Chromium profile changed during launch.")
            if hooks is not None and (refused := hooks.verify(browser.cdp_url)):
                raise LaunchError(refused)
            cleanup.pop_all()
            return launch


@dataclass(frozen=True, slots=True)
class Hooks:
    """A launch that is the user's own browser (real-profile browsing): *prepare* fills the folder before the
    start, *verify* checks the started browser by its CDP URL; either refuses with its message. The browser
    starts with its own sandbox, always."""

    prepare: Callable[[], str | None]
    verify: Callable[[str], str | None]


@dataclass
class ProfileUse:
    _profile: _Profile
    _launch: _Launch
    _released: bool = False

    @property
    def log(self) -> Path:
        return self._launch.process.log

    @property
    def cdp_url(self) -> str:
        return self._launch.process.cdp_url

    def alive(self) -> bool:
        return not self._released and self._launch.process.alive()

    def verify(self, selected: str) -> None:
        try:
            if Path(selected).resolve() == self._profile.folder and self._launch.owns(self._profile.folder):
                return
        except OSError as error:
            raise LaunchError(f"Could not verify the Chromium profile: {error}") from error
        raise LaunchError("The shared Chromium profile changed. Reopen the browser and try again.")

    def stop(self) -> None:
        with self._profile.lock:
            if self._released:
                return
            self._released = True
            self._launch.users -= 1
            if self._launch.users == 0 and self._profile.current is self._launch:
                self._profile.current = None
                self._launch.stop(self._profile.folder)


class _Profiles:
    """The Chromium profiles in use in this process, by folder: concurrent conversations rendezvous on one
    `_Profile` (one lock, one launch) before launching. Held only while a handle uses it; the final handle
    releases the profile and its lock, even on startup failure. The process's one instance owns the table."""

    def __init__(self) -> None:
        self._guard = threading.Lock()
        self._table: weakref.WeakValueDictionary[Path, _Profile] = weakref.WeakValueDictionary()

    def get(self, folder: Path) -> _Profile:
        with self._guard:
            return self._table.setdefault(folder, _Profile(folder))

    def stop_below(self, root: Path) -> None:
        """Stop every browser this process started on a folder below *root*, whoever still uses it (their
        sessions find it dead and are replaced): the consent it ran under was withdrawn."""
        with self._guard:
            profiles = [p for folder, p in self._table.items() if folder.is_relative_to(root)]
        for profile in profiles:
            with profile.lock:
                launch, profile.current = profile.current, None
            if launch is not None:
                launch.stop(profile.folder)


PROFILES = _Profiles()


def acquire(ctx: ToolContext, settings: Settings, hooks: Hooks | None = None) -> ProfileUse:
    try:
        folder = Path(settings.user_data_dir).resolve()
        profile = PROFILES.get(folder)
        return profile.acquire(ctx, settings, hooks)
    except OSError as error:
        raise LaunchError(f"Could not open the Chromium profile: {error}") from error
