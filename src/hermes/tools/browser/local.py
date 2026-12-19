"""The browsers that run on this machine: Hermes's Chromium and `lightpanda serve`.

Chromium picks its own DevTools port (`--remote-debugging-port=0`) and writes it to
`<user-data-dir>/DevToolsActivePort`, so there is no port race. Both start through the tools' one
spawn primitive, so `stop()` ends the whole process tree (TS13); their output goes to a log file
beside the profile, never to a pipe nobody reads.
"""

import dataclasses
import hashlib
import os
import shutil
import socket
import stat
import sys
import tempfile
import time
import urllib.request
from collections.abc import Mapping
from contextlib import ExitStack
from dataclasses import dataclass
from pathlib import Path

from hermes.core import units
from hermes.core.proc import ProcessId
from hermes.tools import runtime
from hermes.tools.browser.settings import Settings
from hermes.tools.exec import child_environ
from hermes.tools.exec.spawn import Child, run, spawn
from hermes.tools.registry.types import ToolContext

_BASE_FLAGS = ("--no-first-run", "--no-default-browser-check", "--disable-background-networking",
               "--disable-component-update", "--disable-default-apps", "--disable-sync",
               "--disable-features=Translate")
_SANDBOX_BYPASS = ("--no-sandbox", "--disable-dev-shm-usage")
_LOG = "hermes-chromium.log"
_TAIL = 1500
_SOCKET_TMP_MAX = 50     # Chrome's SingletonSocket path must fit AF_UNIX's 108 bytes
_SH_LOG = 'log=$1; shift; exec "$@" >>"$log" 2>&1'
LIGHTPANDA_INSTALL = ("Install Lightpanda from https://lightpanda.io/docs/run-locally/installation/one-liner "
                      "and make sure `lightpanda` is on PATH")


class LaunchError(RuntimeError):
    pass


@dataclass(frozen=True, slots=True)
class _TemporaryProfile:
    path: Path
    identity: os.stat_result

    def remove(self) -> None:
        # The user may have moved the profile or replaced its home while Chrome ran.
        try:
            if os.path.samestat(self.identity, self.path.lstat()):
                shutil.rmtree(self.path, ignore_errors=True)
        except OSError:
            return


@dataclass(frozen=True, slots=True)
class DevToolsEndpoint:
    url: str
    identity: os.stat_result


@dataclass
class LocalBrowser:
    """A browser process this conversation started. `throwaway` is the profile dir to delete after."""

    child: Child
    endpoint: str | DevToolsEndpoint
    log: Path
    throwaway: _TemporaryProfile | None = None

    @property
    def cdp_url(self) -> str:
        return self.endpoint if isinstance(self.endpoint, str) else self.endpoint.url

    def alive(self) -> bool:
        return self.child.poll() is None

    def stop(self) -> bool:
        try:
            stopped = self.child.kill()
        finally:
            self.child.close()
        if stopped and self.throwaway is not None:
            self.throwaway.remove()
        return stopped


def browser_environ(ctx: ToolContext) -> dict[str, str]:
    """Every browser child's environment: no Hermes credential (TS12), loopback never proxied, and a
    TMPDIR short enough for Chromium's singleton socket."""
    env = child_environ(ctx.environ)
    for name in ("NO_PROXY", "no_proxy"):
        have = [p for p in env.get(name, "").split(",") if p.strip()]
        env[name] = ",".join(dict.fromkeys([*have, "127.0.0.1", "localhost", "::1"]))
    if len(env.get("TMPDIR", "")) > _SOCKET_TMP_MAX or not env.get("TMPDIR"):
        env["TMPDIR"] = env["TMP"] = env["TEMP"] = "/tmp"
    return env


def _spawn_logged(argv: list[str], env: Mapping[str, str], log: Path, cwd: str) -> Child:
    log.parent.mkdir(parents=True, exist_ok=True)
    return spawn(["/bin/sh", "-c", _SH_LOG, "sh", str(log), *argv], cwd=cwd, env=env)


def _tail(log: Path) -> str:
    try:
        return log.read_bytes()[-_TAIL:].decode("utf-8", "replace").strip()
    except OSError:
        return ""


# --- Chromium ------------------------------------------------------------------------------------


def chromium_executable(ctx: ToolContext, settings: Settings) -> str:
    try:
        found = runtime.chromium(ctx.home.path, ctx.environ, settings.executable)
    except runtime.Missing as error:
        raise LaunchError(str(error)) from error
    if not found:
        raise LaunchError("Chromium is not installed: run `hermes pm install chromium`.")
    return found


def _read_file(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def sandbox_unusable() -> bool:
    """Chromium's sandbox cannot start here: root, a container, or a kernel that refuses unprivileged user
    namespaces (Ubuntu's AppArmor default, a zero namespace quota)."""
    if hasattr(os, "geteuid") and os.geteuid() == 0:
        return True
    if os.path.exists("/.dockerenv") or "docker" in _read_file(Path("/proc/1/cgroup")):
        return True
    return (_read_file(Path("/proc/sys/kernel/apparmor_restrict_unprivileged_userns")).strip() == "1"
            or _read_file(Path("/proc/sys/user/max_user_namespaces")).strip() == "0"
            or _read_file(Path("/proc/sys/kernel/unprivileged_userns_clone")).strip() == "0")


def chromium_argv(executable: str, profile: str, settings: Settings, *, packaged: bool, display: bool,
                  sandbox_bypass: bool = True) -> list[str]:
    """The launch argv. *sandbox_bypass* is False for the user's own browser binary (real-profile browsing),
    which is never started without its sandbox."""
    argv = [executable, "--remote-debugging-port=0", f"--user-data-dir={profile}", *_BASE_FLAGS]
    if packaged:
        argv.append("--password-store=basic")
        if sys.platform == "darwin":
            argv.append("--use-mock-keychain")
    if not (settings.headed and (display or not sys.platform.startswith("linux"))):
        argv.append("--headless=new")
    if sandbox_bypass and sandbox_unusable():
        argv += [flag for flag in _SANDBOX_BYPASS if flag not in settings.chromium_args]
    argv += settings.chromium_args
    switch = "--disable-features="
    features = [f for a in argv if a.startswith(switch) for f in a[len(switch):].split(",") if f]
    argv = [a for a in argv if not a.startswith(switch)] + [switch + ",".join(dict.fromkeys(features))]
    return [*argv, "about:blank"]


def _throwaway_dir(ctx: ToolContext, key: str) -> _TemporaryProfile:
    digest = hashlib.sha256(f"{ctx.home.key}\0{key}".encode()).hexdigest()[:16]
    me = ProcessId.current()
    root = ctx.home.mkdir("cache", "browser", "chromium")
    # Several chats in one gateway can use the same key concurrently.
    path = Path(tempfile.mkdtemp(prefix=f"{digest}-{me.pid}-{me.start_ticks}-", dir=root))
    return _TemporaryProfile(path, path.lstat())


def devtools(profile: Path) -> DevToolsEndpoint | None:
    path = profile / "DevToolsActivePort"
    try:
        info = path.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > 1024:
            return None
        flags = os.O_RDONLY | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)
        with os.fdopen(os.open(path, flags), "rb") as stream:
            if not os.path.samestat(info, os.fstat(stream.fileno())):
                return None
            data = stream.read(1025)
            read = os.fstat(stream.fileno())
        lines = data.decode("utf-8-sig").splitlines()
    except (OSError, UnicodeError):
        return None
    if len(data) > 1024 or len(lines) != 2 or not lines[0].isdecimal() or not 0 < int(lines[0]) <= 65535:
        return None
    prefix = "/devtools/browser/"
    if not lines[1].startswith(prefix) or not lines[1][len(prefix):].replace("-", "").isalnum():
        return None
    return DevToolsEndpoint(f"ws://127.0.0.1:{int(lines[0])}{lines[1]}", read)


def launch_chromium(ctx: ToolContext, settings: Settings, key: str, *, own_binary: bool = False) -> LocalBrowser:
    executable = chromium_executable(ctx, settings)
    with ExitStack() as cleanup:
        try:
            temporary = None if settings.user_data_dir else _throwaway_dir(ctx, key)
            if temporary is not None:
                cleanup.callback(temporary.remove)
                profile = temporary.path
            else:
                profile = Path(settings.user_data_dir)
                profile.mkdir(parents=True, exist_ok=True, mode=0o700)
                if any(os.path.lexists(profile / name) for name in ("SingletonLock", "DevToolsActivePort")):
                    raise LaunchError("The Chromium profile is already in use or has an unverified endpoint. "
                                      "Close the browser or select a different browser.user_data_dir.")
                log = profile / _LOG
                if os.path.lexists(log):
                    info = log.lstat()
                    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                        raise LaunchError("The Chromium profile has an unsafe launch log.")
        except OSError as exc:
            raise LaunchError(f"Could not create the browser profile directory: {exc}") from exc
        env = browser_environ(ctx)
        argv = chromium_argv(executable, str(profile), settings, packaged=not settings.executable,
                             display=bool(env.get("DISPLAY") or env.get("WAYLAND_DISPLAY")),
                             sandbox_bypass=not own_binary)
        log = profile / _LOG
        try:
            child = _spawn_logged(argv, env, log, str(profile))
        except OSError as exc:
            raise LaunchError(f"Failed to launch Chromium ({executable}): {exc}") from exc
        browser = LocalBrowser(child, "", log, temporary)
        cleanup.pop_all()  # The child now owns this directory until its entire tree exits.
        cleanup.callback(browser.stop)
        browser.endpoint = _wait_for_chromium(ctx, settings, child, profile, log)
        cleanup.pop_all()
        return browser


def launch_check(ctx: ToolContext, settings: Settings, timeout: units.Seconds) -> bool:
    """Launch the Chromium browser_exec would launch, with a throwaway profile, wait for its DevTools endpoint and
    stop it (`hermes doctor --live`). False when no Chromium is installed; `LaunchError` when one does not start
    (a pinned path that is no browser included)."""
    try:
        if not runtime.chromium(ctx.home.path, ctx.environ, settings.executable):
            return False
    except runtime.Missing as error:
        raise LaunchError(str(error)) from error
    once = dataclasses.replace(settings, user_data_dir="", launch_timeout=timeout)
    launch_chromium(ctx, once, "doctor-live-probe").stop()
    return True


def _wait_for_chromium(ctx: ToolContext, settings: Settings, child: Child, profile: Path,
                       log: Path) -> DevToolsEndpoint:
    deadline = time.monotonic() + settings.launch_timeout
    while True:
        found = devtools(profile)
        if ctx.cancel.is_set:
            raise LaunchError("Chromium startup was cancelled.")
        if (code := child.poll()) is not None:
            tail = _tail(log)
            hint = (" Chromium's sandbox could not start; add --no-sandbox to browser.chromium_args."
                    if "sandbox" in tail.lower() else "")
            raise LaunchError(f"Chromium exited with code {code} during startup.{hint}" + (f"\n{tail}" if tail else ""))
        if found is not None:
            return found
        if time.monotonic() >= deadline:
            raise LaunchError("Chromium did not expose a DevTools endpoint in time.")
        time.sleep(0.1)


# --- Lightpanda ----------------------------------------------------------------------------------


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def debug_ready(root: str, timeout: float = 0.3) -> bool:
    """`root` answers `/json/version` (never through a proxy: it is loopback)."""
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(f"{root.rstrip('/')}/json/version", timeout=timeout) as response:
            return 200 <= response.status < 300
    except (OSError, ValueError):
        return False


def _supports_http_cache(binary: str, ctx: ToolContext) -> bool:
    try:
        done = run([binary, "help"], cwd=str(ctx.cwd), env=browser_environ(ctx), timeout=3.0)
    except OSError:
        return False
    return b"--http-cache-dir" in done.output


def launch_lightpanda(ctx: ToolContext, name: str, *, block_private: bool) -> LocalBrowser:
    binary = runtime.lightpanda(ctx.home.path, ctx.environ)
    if not binary:
        if os.name == "nt":
            raise LaunchError("browser.engine is 'lightpanda' but Lightpanda has no Windows build. "
                              "Set browser.engine to auto (or run Hermes under WSL2).")
        raise LaunchError("browser.engine is 'lightpanda' but no lightpanda binary was found on PATH, ~/.lightpanda "
                          f"or ~/.local/bin. {LIGHTPANDA_INSTALL}, or set browser.engine to auto.")
    state = Path(ctx.home.path) / "cache" / "browser-use" / "lightpanda"
    port = _free_port()
    argv = [binary, "serve", "--host", "127.0.0.1", "--port", str(port)]
    if _supports_http_cache(binary, ctx):
        argv += ["--http-cache-dir", str(state / "http-cache")]
        (state / "http-cache").mkdir(parents=True, exist_ok=True)
    if block_private:
        argv.append("--block-private-networks")
    log = state / f"{name}.log"
    try:
        child = _spawn_logged(argv, browser_environ(ctx), log, str(ctx.cwd))
    except OSError as exc:
        raise LaunchError(f"Failed to launch lightpanda serve ({binary}): {exc}") from exc
    root = f"http://127.0.0.1:{port}"
    browser = LocalBrowser(child, root, log)
    deadline = time.monotonic() + 10.0
    while not debug_ready(root):
        code = child.poll()
        if code is not None or time.monotonic() >= deadline:
            browser.stop()
            last = next((ln for ln in reversed(_tail(log).splitlines()) if ln.strip()), "")
            if code is not None:
                raise LaunchError(f"lightpanda serve exited with code {code} before {root}/json/version answered"
                                  + (f": {last}" if last else ""))
            raise LaunchError(f"lightpanda serve did not expose {root}/json/version within 10s"
                              + (f" (last stderr line: {last})" if last else ""))
        time.sleep(0.1)
    return browser
