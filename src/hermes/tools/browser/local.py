"""The browsers that run on this machine: Hermes's Chromium and `lightpanda serve`.

Chromium picks its own DevTools port (`--remote-debugging-port=0`) and writes it to
`<user-data-dir>/DevToolsActivePort`, so there is no port race. Both start through the tools' one
spawn primitive, so `stop()` ends the whole process tree (TS13); their output goes to a log file
beside the profile, never to a pipe nobody reads.
"""

import hashlib
import json
import os
import shutil
import socket
import sys
import time
import urllib.request
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from hermes.core import units
from hermes.core.proc import ProcessId
from hermes.tools.browser.settings import Settings
from hermes.tools.exec import child_environ
from hermes.tools.exec.spawn import Child, run, spawn
from hermes.tools.registry.types import ToolContext

_BASE_FLAGS = ("--no-first-run", "--no-default-browser-check", "--disable-background-networking",
               "--disable-component-update", "--disable-default-apps", "--disable-sync",
               "--disable-features=Translate")
_SANDBOX_BYPASS = ("--no-sandbox", "--disable-dev-shm-usage")
_CHROME_NAMES = frozenset({"chrome", "chromium", "Google Chrome for Testing", "Chromium", "chrome.exe"})
_BAKED = Path("/etc/hermes/chromium-executable-path")
_LOG = "hermes-chromium.log"
_TAIL = 1500
_SOCKET_TMP_MAX = 50     # Chrome's SingletonSocket path must fit AF_UNIX's 108 bytes
_SH_LOG = 'log=$1; shift; exec "$@" >>"$log" 2>&1'
LIGHTPANDA_INSTALL = ("Install Lightpanda from https://lightpanda.io/docs/run-locally/installation/one-liner "
                      "and make sure `lightpanda` is on PATH")


class LaunchError(RuntimeError):
    pass


@dataclass
class LocalBrowser:
    """A browser process this conversation started. `throwaway` is the profile dir to delete after."""

    child: Child
    cdp_url: str
    log: Path
    throwaway: Path | None = None

    def alive(self) -> bool:
        return self.child.poll() is None

    def stop(self) -> None:
        self.child.kill()
        self.child.close()
        if self.throwaway is not None:
            shutil.rmtree(self.throwaway, ignore_errors=True)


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


def _store_chromium(ctx: ToolContext) -> str | None:
    store = (ctx.environ.get("HERMES_RUNTIME_DIR") or "").strip()
    if not store:
        return None
    try:
        facts = json.loads((Path(store) / "facts.json").read_text(encoding="utf-8"))
        entry = Path(store) / facts["packages"]["chromium"]["entry"]
    except (OSError, ValueError, KeyError, TypeError):
        return None
    found = sorted(p for p in entry.rglob("*") if p.name in _CHROME_NAMES and p.is_file())
    return str(found[0]) if found else None


def chromium_executable(ctx: ToolContext, settings: Settings) -> str:
    """`browser.executable_path`, else pm's Chromium, else the Docker image's baked one."""
    if pinned := settings.executable:
        if os.path.isfile(pinned):
            return pinned
        found = shutil.which(pinned, path=ctx.environ.get("PATH"))
        if found:
            return found
        raise LaunchError(f"browser.executable_path is set to {pinned}, which is not a browser on this machine: "
                          "fix the path, or clear it to use Hermes's Chromium.")
    if found := _store_chromium(ctx):
        return found
    try:
        baked = _BAKED.read_text(encoding="utf-8-sig").strip()
    except OSError:
        baked = ""
    if baked and os.path.isfile(baked):
        return baked
    raise LaunchError("Chromium is not installed: run `hermes pm install chromium`.")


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


def chromium_argv(executable: str, profile: str, settings: Settings, *, packaged: bool, display: bool) -> list[str]:
    argv = [executable, "--remote-debugging-port=0", f"--user-data-dir={profile}", *_BASE_FLAGS]
    if packaged:
        argv.append("--password-store=basic")
        if sys.platform == "darwin":
            argv.append("--use-mock-keychain")
    if not (settings.headed and (display or not sys.platform.startswith("linux"))):
        argv.append("--headless=new")
    if sandbox_unusable():
        argv += [flag for flag in _SANDBOX_BYPASS if flag not in settings.chromium_args]
    argv += settings.chromium_args
    switch = "--disable-features="
    features = [f for a in argv if a.startswith(switch) for f in a[len(switch):].split(",") if f]
    argv = [a for a in argv if not a.startswith(switch)] + [switch + ",".join(dict.fromkeys(features))]
    return [*argv, "about:blank"]


def _throwaway_dir(ctx: ToolContext, key: str) -> Path:
    digest = hashlib.sha256(f"{ctx.home.key}\0{key}".encode()).hexdigest()[:16]
    me = ProcessId.current()
    return Path(ctx.home.path) / "cache" / "browser" / "chromium" / f"{digest}-{me.pid}-{me.start_ticks}"


def _devtools(profile: Path) -> tuple[int, str] | None:
    try:
        lines = (profile / "DevToolsActivePort").read_text(encoding="utf-8-sig").splitlines()
    except OSError:
        return None
    if len(lines) < 2 or not lines[0].strip().isdigit() or not lines[1].startswith("/devtools/browser/"):
        return None
    return int(lines[0]), lines[1].strip()


def launch_chromium(ctx: ToolContext, settings: Settings, key: str) -> LocalBrowser:
    executable = chromium_executable(ctx, settings)
    persistent = bool(settings.user_data_dir)
    profile = Path(settings.user_data_dir) if persistent else _throwaway_dir(ctx, key)
    if not persistent:
        shutil.rmtree(profile, ignore_errors=True)
    try:
        profile.mkdir(parents=True, exist_ok=True, mode=0o700)
        (profile / "DevToolsActivePort").unlink(missing_ok=True)
    except OSError as exc:
        raise LaunchError(f"Could not create the browser profile directory {profile}: {exc}") from exc
    env = browser_environ(ctx)
    argv = chromium_argv(executable, str(profile), settings, packaged=not settings.executable,
                         display=bool(env.get("DISPLAY") or env.get("WAYLAND_DISPLAY")))
    log = profile / _LOG
    try:
        child = _spawn_logged(argv, env, log, str(profile))
    except OSError as exc:
        raise LaunchError(f"Failed to launch Chromium ({executable}): {exc}") from exc
    browser = LocalBrowser(child, "", log, None if persistent else profile)
    deadline = time.monotonic() + settings.launch_timeout
    while (found := _devtools(profile)) is None:
        if child.poll() is not None or time.monotonic() >= deadline or ctx.cancel.is_set:
            code = child.poll()
            browser.stop()
            tail = _tail(log)
            if code is None:
                raise LaunchError("Chromium did not expose a DevTools endpoint in time.")
            hint = (" Chromium's sandbox could not start; add --no-sandbox to browser.chromium_args."
                    if "sandbox" in tail.lower() else "")
            raise LaunchError(f"Chromium exited with code {code} during startup.{hint}" + (f"\n{tail}" if tail else ""))
        time.sleep(0.1)
    browser.cdp_url = f"ws://127.0.0.1:{found[0]}{found[1]}"
    return browser


# --- Lightpanda ----------------------------------------------------------------------------------


def lightpanda_binary(ctx: ToolContext) -> str | None:
    if os.name == "nt":
        return None
    path = os.pathsep.join([ctx.environ.get("PATH", ""), "/opt/homebrew/bin", "/usr/local/bin", "/usr/bin", "/bin"])
    if found := shutil.which("lightpanda", path=path):
        return found
    home = Path(ctx.environ.get("HOME") or "~")
    for candidate in (home / ".lightpanda" / "lightpanda", home / ".local" / "bin" / "lightpanda",
                      Path(ctx.home.path) / "bin" / "lightpanda"):
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return str(candidate)
    return None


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
        done = run([binary, "help"], cwd=str(ctx.cwd), env=browser_environ(ctx), timeout=units.seconds(3.0))
    except OSError:
        return False
    return b"--http-cache-dir" in done.output


def launch_lightpanda(ctx: ToolContext, name: str, *, block_private: bool) -> LocalBrowser:
    binary = lightpanda_binary(ctx)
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
