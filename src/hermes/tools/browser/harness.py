"""browser-harness, the engine behind browser_exec: its child environment, its per-profile directories,
one run of the model's code, and its long-lived daemons.

The harness names a daemon by `BU_NAME` and reuses any live one in its runtime directory, so every
profile gets its own runtime and tmp directories (`p-<hash of the home>`), or one profile would drive
another's browser. A runtime directory too long for a daemon's AF_UNIX socket moves to a private short
one (`hbh-<hash>`) under `$XDG_RUNTIME_DIR` or `/tmp`.
"""

import contextlib
import hashlib
import importlib.util
import json
import os
import signal
import socket
import stat
import sys
import time
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from hermes.core.paths import expand_user
from hermes.core.proc import ProcessId, send_signal
from hermes.tools.browser import screenshot
from hermes.tools.browser.local import browser_environ
from hermes.tools.exec.spawn import Finished, run
from hermes.tools.registry.types import ToolContext

_SOCKET_BUDGET = {"darwin": 103 - len("/bu-.sock") - 64, "linux": 107 - len("/bu-.sock") - 64}
_DIR_KEYS = ("BH_RUNTIME_DIR", "BH_RUNTIME_DIR_SHARED", "BH_TMP_DIR", "BH_TMP_DIR_SHARED")
# Operator overrides of the harness's own browser discovery pass through untouched.
_OPERATOR = ("BU_CDP_URL", "BU_CDP_WS", "BU_AUTOSPAWN", "BH_HOME", "BROWSER_HARNESS_HOME", "BH_AGENT_WORKSPACE",
             "ANONYMIZED_TELEMETRY", "BH_TELEMETRY", "BROWSER_HARNESS_TELEMETRY")


@dataclass(frozen=True, slots=True)
class Daemon:
    """One harness daemon: its runtime directory and name."""

    runtime: str
    name: str

    def pid_file(self) -> Path:
        return Path(self.runtime) / f"bu-{self.name}.pid"

    def socket(self) -> Path:
        return Path(self.runtime) / f"bu-{self.name}.sock"


def available() -> bool:
    return _site_dir() is not None


def _site_dir() -> str | None:
    spec = importlib.util.find_spec("browser_harness")
    return str(Path(spec.origin).resolve().parent.parent) if spec and spec.origin else None


def _home(env: Mapping[str, str]) -> Path:
    root = env.get("BH_HOME") or env.get("BROWSER_HARNESS_HOME")
    if not root:
        xdg = env.get("XDG_CONFIG_HOME")
        root = str(Path(xdg) / "browser-harness") if xdg else str(Path(env.get("HOME") or "~") / ".config"
                                                                   / "browser-harness")
    return Path(expand_user(root, env))


def _private_dir(path: str) -> bool:
    """Create *path* 0700, or accept it only as a real directory of ours closed to everyone else."""
    try:
        os.mkdir(path, 0o700)
        return True
    except FileExistsError:
        pass
    except OSError:
        return False
    try:
        st = os.lstat(path)
    except OSError:
        return False
    return stat.S_ISDIR(st.st_mode) and st.st_uid == os.getuid() and not st.st_mode & 0o077


def _short_dir(key: str, budget: int, environ: Mapping[str, str]) -> str | None:
    digest = hashlib.sha256(f"{os.getuid()}\0{key}".encode()).hexdigest()[:12]
    roots = []
    xdg = environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"
    with contextlib.suppress(OSError):
        st = os.lstat(xdg)
        if os.path.isabs(xdg) and stat.S_ISDIR(st.st_mode) and st.st_uid == os.getuid() and not st.st_mode & 0o077:
            roots.append(xdg)
    roots.append("/tmp")
    for root in dict.fromkeys(os.path.realpath(r) for r in roots):
        short = os.path.join(root, f"hbh-{digest}")
        if len(short.encode()) <= budget and _private_dir(short):
            return short
    return None


def _namespace(env: dict[str, str], home_key: str, cwd: Path) -> None:
    root = _home(env)
    leaf = f"p-{hashlib.sha256(home_key.encode()).hexdigest()[:12]}"
    base = env.get("BH_RUNTIME_DIR") or env.get("BH_TMP_DIR") or str(root / "runtime")
    directory = cwd / expand_user(base, env)
    runtime = str(directory / leaf)
    budget = _SOCKET_BUDGET.get("linux" if sys.platform.startswith("linux") else sys.platform)
    if budget is not None and len(str(Path(runtime).resolve()).encode()) > budget:
        runtime = _short_dir(f"{directory}\0{home_key}", budget, env) or runtime
    env["BH_RUNTIME_DIR"] = runtime
    env["BH_RUNTIME_DIR_SHARED"] = "1"
    temporary = env.get("BH_TMP_DIR") or str(root / "tmp")
    env["BH_TMP_DIR"] = str(cwd / expand_user(temporary, env) / leaf)
    env["BH_TMP_DIR_SHARED"] = "1"


def environ(ctx: ToolContext, *, name: str, workspace: str | None, namespace: str = "") -> dict[str, str]:
    """The harness CLI's environment: a browser child's, plus the one credential the harness itself
    reads (Browser Use's key, for a cloud browser it starts), no update check and no telemetry."""
    env = browser_environ(ctx)
    env.update({k: v for k in _OPERATOR if (v := (ctx.environ.get(k) or "").strip())})
    if key := (ctx.environ.get("BROWSER_USE_API_KEY") or "").strip():
        env["BROWSER_USE_API_KEY"] = key
    env.setdefault("ANONYMIZED_TELEMETRY", "false")
    env["BH_UPDATE_CHECK"] = "0"
    _namespace(env, f"{ctx.home.key}\0{namespace}" if namespace else ctx.home.key, ctx.cwd)
    env["BU_NAME"] = name
    if workspace and "BH_AGENT_WORKSPACE" not in env:
        env["BH_AGENT_WORKSPACE"] = workspace
    return env


def daemon_of(env: Mapping[str, str]) -> Daemon:
    return Daemon(env["BH_RUNTIME_DIR"], env.get("BU_NAME", "default"))


def execute(ctx: ToolContext, env: Mapping[str, str], code: str, timeout: float, activate: str,
            journal: Path | None = None) -> Finished:
    """One run of *code* (fed on stdin, never argv), its page-changing steps written to *journal*. A deadline or an
    interrupt kills the run's tree."""
    return run(screenshot.command(sys.executable, activate, journal), cwd=str(ctx.cwd), env=env, timeout=timeout,
               stop=lambda: ctx.cancel.is_set, stdin=code.encode(), merge=False)


def _environ_of(pid: int) -> bytes:
    try:
        return b"\0" + Path(f"/proc/{pid}/environ").read_bytes()
    except OSError:
        return b""


def stop_daemon(daemon: Daemon) -> None:
    """End the daemon *daemon* names, after proving the published pid is that daemon: the harness's
    daemon module, with our runtime directory and name in its environment (a stale or planted pid file
    is never signalled)."""
    try:
        raw = daemon.pid_file().read_text(encoding="utf-8-sig").strip()
        pid = int(json.loads(raw)["pid"]) if raw.startswith("{") else int(raw.split()[0])
    except (OSError, ValueError, KeyError, TypeError, IndexError):
        return
    process = ProcessId.read(pid)
    try:
        cmdline = Path(f"/proc/{pid}/cmdline").read_bytes().split(b"\0")
    except OSError:
        return
    proof = (f"\0BU_NAME={daemon.name}\0".encode(), f"\0BH_RUNTIME_DIR={daemon.runtime}\0".encode())
    seen = _environ_of(pid)
    if process is None or b"browser_harness.daemon" not in cmdline or not all(p in seen for p in proof):
        return
    send_signal(process, signal.SIGTERM)
    deadline = time.monotonic() + 2.0
    while time.monotonic() < deadline and ProcessId.read(pid) == process:
        time.sleep(0.05)
    if ProcessId.read(pid) == process:
        send_signal(process, signal.SIGKILL)


def current_target(daemon: Daemon, timeout: float = 2.0) -> str | None:
    """The tab the daemon is attached to (its own `current_tab` request), or None."""
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as conn:
            conn.settimeout(timeout)
            conn.connect(str(daemon.socket().resolve()))
            conn.sendall(b'{"meta": "current_tab"}\n')
            data = b""
            while not data.endswith(b"\n") and len(data) < 1 << 16:
                chunk = conn.recv(4096)
                if not chunk:
                    break
                data += chunk
        reply = json.loads(data or b"{}")
    except (OSError, ValueError):
        return None
    target = reply.get("targetId") if isinstance(reply, dict) else None
    return target if isinstance(target, str) and target else None
