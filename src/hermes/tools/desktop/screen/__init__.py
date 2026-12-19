"""One private Linux Screen per profile served by this process.

The display address and cookie are only delivered to child processes of this server.
Neither a remote request nor a profile file may name an existing display. Human control
is an exclusive lease tied to one authenticated connection. In-flight agent calls finish
before a takeover can succeed, and new calls are denied until hand-back.
"""

import math
import os
import re
import secrets
import shutil
import sys
import threading
import time
import weakref
from collections.abc import Callable, Generator, Mapping
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING

from hermes.core.config.store import Config
from hermes.core.config.views import BotDesktopSection
from hermes.core.profiles.ownership import ProfileOwner
from hermes.tools.desktop.screen.install import Installer, InstallRefused, running_as_root
from hermes.tools.desktop.screen.process import DisplayError, MissingPackages, Process
from hermes.tools.desktop.screen.resources import Memory, memory

if TYPE_CHECKING:
    from hermes.tools.registry.types import ToolContext

__all__ = ["Display", "DisplayError", "InstallRefused", "Installer", "Memory", "MissingPackages", "agent_action",
           "check_placement", "memory", "options", "running_as_root"]

class _Displays:
    """The agent screen of each profile in this process: the desktop's viewer (the RPC server) and the agent's
    tools reach the same `Display`. Held only while something uses it. The process's one instance owns the table."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._table: weakref.WeakValueDictionary[ProfileOwner, Display] = weakref.WeakValueDictionary()

    def get(self, key: ProfileOwner, make: Callable[[], Display]) -> Display:
        with self._lock:
            if current := self._table.get(key):
                return current
            screen = make()
            self._table[key] = screen
            return screen

    def drop(self, key: ProfileOwner, screen: Display) -> None:
        """Forget *screen* as the profile's (a closed one), unless another has taken its place."""
        with self._lock:
            if self._table.get(key) is screen:
                del self._table[key]

    def adopt(self, key: ProfileOwner, screen: Display) -> bool:
        """Make *screen* the profile's, unless another live one already is."""
        with self._lock:
            if self._table.get(key, screen) is not screen:
                return False
            self._table[key] = screen
            return True


DISPLAYS = _Displays()


def check_placement(config: Config, environ: Mapping[str, str]) -> None:
    """Refused (DisplayError) when this profile's Screen cannot run on this gateway host: a bad placement setting, or a
    terminal sandbox, whose desktop would have to run inside it."""
    from hermes.tools.exec import PolicyError, policy

    settings = config.view(BotDesktopSection)
    if any(issue.path in {"bot_desktop", "bot_desktop.placement"} for issue in settings.problems):
        raise DisplayError("Choose auto, terminal or gateway for Screen placement.")
    placement = settings.placement.strip().lower()
    if placement not in {"gateway", "auto", "terminal"}:
        raise DisplayError("Choose auto, terminal or gateway for Screen placement.")
    if placement == "gateway":
        return
    try:
        backend = policy(config, environ).backend
    except PolicyError:
        raise DisplayError("Check terminal configuration before selecting the Screen host.") from None
    if backend != "local":
        raise DisplayError("This terminal sandbox cannot host Screen here. Its desktop must run inside the sandbox.")


def options(config: Config, environ: Mapping[str, str], *, resources: Memory | None = None) -> tuple[int, int, float]:
    check_placement(config, environ)
    if sys.platform != "linux":
        raise DisplayError("Screen needs a Linux gateway with Xvfb, libXtst and Pillow XCB support.")
    if not shutil.which("Xvfb", path=os.defpath):
        raise MissingPackages("Screen needs a Linux gateway with Xvfb, libXtst and Pillow XCB support.")
    settings = config.view(BotDesktopSection)
    invalid = {issue.path for issue in settings.problems}
    size = settings.geometry
    match = re.fullmatch(r"(\d{3,4})x(\d{3,4})", size)
    if ("bot_desktop.geometry" in invalid or not match or not 320 <= int(match[1]) <= 2560
            or not 240 <= int(match[2]) <= 1600):
        raise DisplayError("Choose a screen size between 320x240 and 2560x1600.")
    required = settings.min_free_memory_mb
    if "bot_desktop.min_free_memory_mb" in invalid or required < 0:
        raise DisplayError("Set bot_desktop.min_free_memory_mb to a non-negative integer.")
    available = (resources or memory()).available_mb
    if available is not None and available < required:
        raise DisplayError(f"Screen needs {required} MB free. Only {available} MB is available.")
    # Existing fractional idle deadlines predate the integer config view.
    try:
        idle = float(config.get("bot_desktop.idle_stop_minutes", 30)) * 60
    except (TypeError, ValueError, OverflowError):
        idle = 1800.0
    return int(match[1]), int(match[2]), idle if math.isfinite(idle) and idle > 0 else 0.0


class Display:
    def __init__(self, key: ProfileOwner | str) -> None:
        self.key = ProfileOwner.bind(Path(key)) if isinstance(key, str) else key
        self.lock = threading.RLock()
        self.process: Process | None = None
        self.generation = secrets.token_hex(16)
        self.human: object | None = None
        self.viewers: set[object] = set()
        self.busy = 0
        self.closed = False
        self._owners: set[object] = set()
        self._automatic = False
        self._idle = 0.0
        self._last = 0.0
        self._timer: threading.Timer | None = None

    @classmethod
    def for_profile(cls, key: ProfileOwner | str) -> Display:
        if isinstance(key, str):
            key = ProfileOwner.bind(Path(key))
        # A status probe and a tool may arrive in either order. Creating this
        # handle never starts a display or a timer.
        owner = key
        return DISPLAYS.get(owner, lambda: cls(owner))

    def _schedule(self, delay: float) -> None:
        if delay > 0:
            self._timer = threading.Timer(min(delay, threading.TIMEOUT_MAX / 2), self._expire)
            self._timer.daemon = True
            self._timer.start()

    def _expire(self) -> None:
        with self.lock:
            if self._timer is not threading.current_thread():
                return  # stopped, or a later start replaced this timer
            self.reap()
            if not self.process:
                return
            limit = self._idle if self.human is None else max(600, 4 * self._idle)
            remaining = limit - (time.monotonic() - self._last)
            if self.busy:
                self._schedule(max(1.0, self._idle))
            elif remaining > 0:
                self._schedule(remaining)
            else:
                self.stop()

    def _leave(self, owner: object) -> None:
        with self.lock:
            if owner not in self._owners:
                return
            self._owners.remove(owner)
            if not self._owners and not self.viewers:
                self.stop()

    def start(self, viewer: object | None, width: int, height: int, idle: float = 1800.0) -> None:
        with self.lock:
            self.check_owner()
            if self.closed:
                raise DisplayError("This gateway is closing.")
            if not self.process:
                if not DISPLAYS.adopt(self.key, self):
                    raise DisplayError("This agent already has a screen.")
                try:
                    self.process = Process(width, height)
                    self._idle = idle
                    self._automatic = viewer is None
                    self._schedule(idle)
                except BaseException:
                    self.stop()
                    raise
                self.generation = secrets.token_hex(16)
            self._last = time.monotonic()
            if viewer is not None:
                self.viewers.add(viewer)

    def check_owner(self) -> None:
        if problem := self.key.problem():
            self.close()
            raise DisplayError(problem)

    def reap(self) -> None:
        if self.process and self.process.worker.poll() is not None:
            self.stop()

    def check(self, generation: str, viewer: object) -> Process:
        if not self.process or generation != self.generation or viewer not in self.viewers:
            raise DisplayError("Screen changed. Reopen it before trying again.")
        if self.human is not None and self.human is not viewer:
            raise DisplayError("Another viewer controls this screen.")
        return self.process

    def control(self, viewer: object, take: bool) -> None:
        if self.busy:
            raise DisplayError("The agent is using Screen. Try again after the current action finishes.")
        self._last = time.monotonic()
        if take:
            self.human = viewer
        else:
            if self.human is not viewer:
                raise DisplayError("You do not control this screen.")
            self.send("release")
            self.human = None
        self.generation = secrets.token_hex(16)

    def send(self, command: str) -> str:
        self.check_owner()
        if not self.process:
            raise DisplayError("Start Screen first.")
        if command != "thumbnail":
            self._last = time.monotonic()
        try:
            return self.process.send(command)
        except (OSError, DisplayError):
            self.stop()
            raise

    def detach(self, viewer: object) -> None:
        with self.lock:
            if viewer not in self.viewers:
                return
            self.viewers.discard(viewer)
            if not self.viewers and not self._owners:
                self.stop()
            elif self.human is viewer:
                self.control(viewer, False)

    def stop(self) -> None:
        with self.lock:
            if self._timer:
                self._timer.cancel()
                self._timer = None
            self.human = None
            self.viewers.clear()
            self._owners.clear()
            process, self.process = self.process, None
            self.generation = secrets.token_hex(16)
            if process:
                process.close()

    def close(self) -> None:
        with self.lock:
            self.closed = True
            self.stop()
            DISPLAYS.drop(self.key, self)

    def _prepare(self, ctx: ToolContext, tool: str) -> Process | None:
        """Called under the display lock. Validate the route before starting anything."""
        self.reap()
        if self.human is not None:
            raise DisplayError("A viewer controls Screen. Wait for hand-back.")
        configured = None
        if tool.startswith("browser_"):
            from hermes.tools.browser import session, settings

            configured = settings.read(ctx, session.of(ctx.state).live_cdp)
        if self.process is None:
            headed = tool == "browser_exec" and configured and configured.headed and configured.engine == "auto"
            automatic = ((tool == "computer_use" or headed) and ctx.config.get("bot_desktop.auto_start") is True
                         and not ctx.environ.get("DISPLAY") and not ctx.environ.get("WAYLAND_DISPLAY"))
            if not automatic:
                if ctx.state.extra.get("screen.target"):
                    raise DisplayError("The private display stopped. Restart Screen to continue this conversation.")
                return None
        if tool == "computer_use" and ctx.environ.get("HERMES_CUA_DRIVER_CMD"):
            raise DisplayError("Screen requires the local computer-use driver without a command override.")
        # The browser harness reads its own operator overrides before the browser settings.
        if configured and (
            ctx.environ.get("BU_CDP_URL") or ctx.environ.get("BU_CDP_WS") or configured.executable
            or configured.cdp_override or configured.real_profile or configured.user_data_dir
            or configured.cloud or configured.chromium_args or configured.engine != "auto"
        ):
            raise DisplayError("Screen requires a new local browser without a remote or personal profile.")
        if self.process is None:
            self.start(None, *options(ctx.config, ctx.environ))
        process = self.process
        assert process is not None
        if self._automatic:
            # Watching an agent-owned display does not transfer its lifetime to
            # the viewer. Only conversations using this particular start count.
            token = ctx.state.extra.setdefault("screen.owner", object())
            if ctx.state.extra.get("screen.monitor") is not self:
                ctx.state.extra["screen.monitor"] = self
                ctx.state.on_close(lambda: self._leave(token))
            self._owners.add(token)
        target = str(process.root)
        if ctx.state.extra.get("screen.target") != target:
            from hermes.tools.browser import session
            from hermes.tools.desktop.computer_use.handler import release

            browser = session.of(ctx.state)
            release(ctx.state)
            browser.close()
            ctx.state.extra["screen.target"] = target
        self.busy += 1
        return process


@contextmanager
def agent_action(ctx: ToolContext, tool: str) -> Generator[ToolContext]:
    """A driver started on one display must never silently migrate to another."""
    # Resolve policy before considering liveness. A stopped Screen cannot make the
    # user's terminal boundary disappear.
    check_placement(ctx.config, ctx.environ)
    if ctx.state.profile_owner is None:
        ctx.state.profile_owner = ProfileOwner.bind(ctx.home.path)
    owner = ctx.state.profile_owner
    if owner.path != ctx.home.path:
        raise DisplayError("The screen belongs to another profile.")
    screen = Display.for_profile(owner)
    with screen.lock:
        screen.check_owner()
        process = screen._prepare(ctx, tool)
    if process is None:
        yield ctx
        return
    try:
        # A harness daemon reuses a live browser by name. Keep its runtime directory,
        # configuration and desktop session distinct from the same chat outside Screen.
        ambient = {"DBUS_SESSION_BUS_ADDRESS", "WAYLAND_DISPLAY", "BH_HOME", "BROWSER_HARNESS_HOME",
                   "BU_AUTOSPAWN", "BH_AGENT_WORKSPACE", "BROWSER_USE_API_KEY", "PULSE_SERVER",
                   "SSH_AUTH_SOCK", "SSH_AGENT_PID"}
        env = {k: v for k, v in ctx.environ.items() if k not in ambient and not k.startswith("XDG_")}
        env.update(process.environment)
        config = ctx.config.to_dict()
        if tool.startswith("browser_"):
            section = config.setdefault("browser", {})
            if not isinstance(section, dict):
                raise DisplayError("Check the browser section in config.yaml before using Screen.")
            section["headed"] = True
        yield replace(ctx, environ=env, config=Config(config, user=ctx.config.user))
        with screen.lock:
            screen.check_owner()
    finally:
        with screen.lock:
            screen.busy -= 1
            if screen.process is process:
                screen._last = time.monotonic()
