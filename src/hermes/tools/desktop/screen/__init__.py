"""One private Linux Screen per profile served by this process.

The display address and cookie are only delivered to child processes of this server.
Neither a remote request nor a profile file may name an existing display. Human control
is an exclusive lease tied to one authenticated connection. In-flight agent calls finish
before a takeover can succeed, and new calls are denied until hand-back.
"""

import os
import re
import secrets
import shutil
import sys
import threading
from collections.abc import Generator, Mapping
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING

from hermes.core.config.store import Config
from hermes.tools.desktop.screen.process import DisplayError, Process

if TYPE_CHECKING:
    from hermes.tools.registry.types import ToolContext

__all__ = ["Display", "DisplayError", "agent_action", "options"]

_active: dict[str, Display] = {}
_registry = threading.Lock()


def _available() -> int | None:
    """Use the tighter of host and container memory, as the original Screen launcher does."""
    bounds: list[int] = []
    try:
        for line in Path("/proc/meminfo").read_text().splitlines():
            if line.startswith("MemAvailable:"):
                bounds.append(int(line.split()[1]) // 1024)
    except (OSError, ValueError, IndexError):
        pass
    for limit, used in (("memory.max", "memory.current"),
                        ("memory/memory.limit_in_bytes", "memory/memory.usage_in_bytes")):
        base = Path("/sys/fs/cgroup")
        try:
            bounds.append((int((base / limit).read_text()) - int((base / used).read_text())) // 2**20)
        except (OSError, ValueError):
            continue
    return min(bounds) if bounds else None


def _placement(config: Config, environ: Mapping[str, str]) -> None:
    from hermes.tools.exec import PolicyError, policy

    placement = str(config.get("bot_desktop.placement", "auto")).strip().lower()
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


def options(config: Config, environ: Mapping[str, str]) -> tuple[int, int]:
    _placement(config, environ)
    if sys.platform != "linux" or not shutil.which("Xvfb", path=os.defpath):
        raise DisplayError("Screen needs a Linux gateway with Xvfb, libXtst and Pillow XCB support.")
    size = str(config.get("bot_desktop.geometry", "1440x900"))
    match = re.fullmatch(r"(\d{3,4})x(\d{3,4})", size)
    if not match or not 320 <= int(match[1]) <= 2560 or not 240 <= int(match[2]) <= 1600:
        raise DisplayError("Choose a screen size between 320x240 and 2560x1600.")
    required = config.get("bot_desktop.min_free_memory_mb", 1536)
    if not isinstance(required, int) or required < 0:
        raise DisplayError("Set bot_desktop.min_free_memory_mb to a non-negative integer.")
    available = _available()
    if available is not None and available < required:
        raise DisplayError(f"Screen needs {required} MB free. Only {available} MB is available.")
    return int(match[1]), int(match[2])


class Display:
    def __init__(self, key: str) -> None:
        self.key = key
        self.lock = threading.RLock()
        self.process: Process | None = None
        self.generation = secrets.token_hex(16)
        self.human: object | None = None
        self.viewers: set[object] = set()
        self.busy = 0
        self.closed = False

    def start(self, viewer: object, width: int, height: int) -> None:
        with self.lock:
            if self.closed:
                raise DisplayError("This gateway is closing.")
            if not self.process:
                with _registry:
                    if self.key in _active:
                        raise DisplayError("This agent already has a screen.")
                    _active[self.key] = self
                try:
                    self.process = Process(width, height)
                except BaseException:
                    self.stop()
                    raise
                self.generation = secrets.token_hex(16)
            self.viewers.add(viewer)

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
        if take:
            self.human = viewer
        else:
            if self.human is not viewer:
                raise DisplayError("You do not control this screen.")
            self.send("release")
            self.human = None
        self.generation = secrets.token_hex(16)

    def send(self, command: str) -> str:
        if not self.process:
            raise DisplayError("Start Screen first.")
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
            if not self.viewers:
                self.stop()
            elif self.human is viewer:
                self.control(viewer, False)

    def stop(self) -> None:
        with self.lock:
            with _registry:
                if _active.get(self.key) is self:
                    del _active[self.key]
            self.human = None
            self.viewers.clear()
            process, self.process = self.process, None
            self.generation = secrets.token_hex(16)
            if process:
                process.close()

    def close(self) -> None:
        with self.lock:
            self.closed = True
            self.stop()


@contextmanager
def agent_action(ctx: ToolContext, tool: str) -> Generator[ToolContext]:
    """A driver started on one display must never silently migrate to another."""
    # Resolve policy before considering liveness. A stopped Screen cannot make the
    # user's terminal boundary disappear.
    _placement(ctx.config, ctx.environ)
    with _registry:
        screen = _active.get(ctx.home.key)
    if not screen:
        if ctx.state.extra.get("screen.target"):
            raise DisplayError("The private display stopped. Restart Screen before continuing this conversation.")
        yield ctx
        return
    with screen.lock:
        screen.reap()
        if screen.human is not None or screen.process is None:
            raise DisplayError("A viewer controls Screen or the screen is closing. Wait for hand-back.")
        process = screen.process
        target = str(process.root)
        if tool == "computer_use" and ctx.environ.get("HERMES_CUA_DRIVER_CMD"):
            raise DisplayError("Screen requires the local computer-use driver without a command override.")
        if tool.startswith("browser_"):
            from hermes.tools.browser import session, settings

            browser = session.of(ctx.state)
            configured = settings.read(ctx, browser.live_cdp)
            # The browser harness reads its own operator overrides before the browser settings.
            if (ctx.environ.get("BU_CDP_URL") or ctx.environ.get("BU_CDP_WS") or configured.executable
                    or configured.cdp_override or configured.real_profile or configured.user_data_dir
                    or configured.cloud or configured.chromium_args or configured.engine != "auto"):
                raise DisplayError("Screen requires a new local browser without a remote or personal profile.")
        if ctx.state.extra.get("screen.target") != target:
            from hermes.tools.browser import session
            from hermes.tools.desktop.computer_use.handler import release

            browser = session.of(ctx.state)
            release(ctx.state)
            browser.close()
            ctx.state.extra["screen.target"] = target
        screen.busy += 1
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
    finally:
        with screen.lock:
            screen.busy -= 1
