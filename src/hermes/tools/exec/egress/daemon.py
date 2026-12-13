"""The managed iron-proxy process: found or installed through pm, started detached, probed, reloaded, stopped.

The daemon outlives the command that started it on purpose (`hermes egress stop` ends it): its pid is in
`iron-proxy.pid`, and a per-start nonce in its environment (also kept in `iron-proxy.nonce`) proves a pid is
still ours across pid reuse. Its environment is an allowlist of infrastructure variables plus exactly the
mapped credentials, so `/proc/<pid>/environ` never shows the operator's other secrets; proxy variables are
always removed (the proxy must not route through itself or a corporate proxy).
"""

import hashlib
import os
import platform
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Generator, Mapping
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from hermes.tools.exec.egress.providers import DEFAULT_TUNNEL_PORT
from hermes.tools.exec.egress.state import (
    MGMT_KEY_ENV,
    EgressError,
    ProxyState,
    config_listen,
    ensure_management_token,
    open_private_append,
    probe_target,
    read_mappings,
    read_text,
)
from pm import Layout, ensure_tool, find_tool

NONCE_ENV: Final = "HERMES_IRON_PROXY_NONCE"
STARTUP_GRACE: Final = 5.0
_ENV_ALLOWLIST: Final = ("PATH", "HOME", "TMPDIR", "TZ", "LANG", "LC_ALL", "LC_CTYPE", "NO_COLOR", "SSL_CERT_DIR",
                         "SSL_CERT_FILE", "SYSTEMROOT", "USERPROFILE")
_ENV_STRIP: Final = ("HTTPS_PROXY", "https_proxy", "HTTP_PROXY", "http_proxy", "ALL_PROXY", "all_proxy", "NO_PROXY",
                     "no_proxy")
_O_NOFOLLOW: Final = 0 if sys.platform == "win32" else os.O_NOFOLLOW
_KILL: Final = signal.SIGTERM if sys.platform == "win32" else signal.SIGKILL
_RELOAD_ERRORS: Final = {
    422: "iron-proxy rejected the new config (validation failed; the running ruleset is unchanged): {body}",
    401: "management API rejected our key (401).  The running daemon was started with a different "
         "management.token — run `hermes egress restart`.",
}


@dataclass(frozen=True, slots=True)
class Status:
    """A snapshot of the proxy: the binary found (and its version when asked), which of the proxy directory's
    files exist, the daemon's pid when it is running and whether its tunnel listener accepts."""

    files: ProxyState
    binary: Path | None = None
    binary_version: str = ""
    has_config: bool = False
    has_ca: bool = False
    pid: int | None = None
    listening: bool = False
    tunnel_port: int = DEFAULT_TUNNEL_PORT

    @property
    def config(self) -> Path | None:
        return self.files.config if self.has_config else None

    @property
    def ca_cert(self) -> Path | None:
        return self.files.ca_cert if self.has_ca else None

    @property
    def configured(self) -> bool:
        return self.has_config and self.has_ca


# -- the binary ---------------------------------------------------------------------------------------


def _layout(home: Path, environ: Mapping[str, str]) -> Layout:
    return Layout.resolve({**environ, "HERMES_HOME": str(home)})


def find_binary(home: Path, environ: Mapping[str, str]) -> Path | None:
    """iron-proxy on PATH, else the copy pm installed; nothing is downloaded."""
    if found := shutil.which("iron-proxy", path=environ.get("PATH")):
        return Path(found)
    tool = find_tool(_layout(home, environ), "iron-proxy")
    return tool.binary if tool is not None else None


def install(home: Path, environ: Mapping[str, str]) -> Path:
    """The pinned binary through pm, verified (and repaired) even when present."""
    return ensure_tool(_layout(home, environ), "iron-proxy", verify=True).executable


def allowlisted_env(environ: Mapping[str, str]) -> dict[str, str]:
    return {name: environ[name] for name in _ENV_ALLOWLIST if name in environ}


def version(binary: Path, environ: Mapping[str, str]) -> str:
    """`iron-proxy --version`, empty when it cannot tell (run without the host's credentials)."""
    try:
        done = subprocess.run([str(binary), "--version"], capture_output=True, text=True, encoding="utf-8",
                              errors="replace", stdin=subprocess.DEVNULL, timeout=30, env=allowlisted_env(environ),
                              check=False)
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return (done.stdout or done.stderr or "").strip()


# -- liveness -----------------------------------------------------------------------------------------


def read_pid(state: ProxyState) -> int | None:
    try:
        pid = int(state.pidfile.read_text(encoding="utf-8-sig", errors="replace").strip())
    except (OSError, ValueError):
        return None
    return pid if pid > 0 else None


def _owned_by_us(fd: int) -> bool:
    return sys.platform == "win32" or os.fstat(fd).st_uid == os.getuid()


def _persisted_nonce(state: ProxyState) -> str | None:
    """The nonce file, unless it is missing, a link, empty or someone else's: it decides what stop may kill."""
    try:
        fd = os.open(state.nonce, os.O_RDONLY | _O_NOFOLLOW)
    except OSError:
        return None
    try:
        if not _owned_by_us(fd):
            return None
        return os.read(fd, 256).decode("utf-8", "ignore").strip() or None
    finally:
        os.close(fd)


def alive(state: ProxyState, pid: int) -> bool:
    """*pid* is running AND is our iron-proxy: its environment carries our nonce, else its argv[0] is named
    iron-proxy (a loose "iron-proxy in the command line" would match `tail iron-proxy.log`). A process that exits
    while it is being probed reads as gone (`main` c6d6538c51)."""
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except PermissionError, ProcessLookupError, OSError:
        return False
    if nonce := _persisted_nonce(state):
        with suppress(OSError):
            if f"{NONCE_ENV}={nonce}".encode() in Path(f"/proc/{pid}/environ").read_bytes():
                return True
    if Path("/proc/self/cmdline").exists():
        try:
            argv0 = Path(f"/proc/{pid}/cmdline").read_bytes().split(b"\x00")[0]
        except FileNotFoundError, ProcessLookupError:
            return False
        except OSError:
            argv0 = None
        if argv0 is not None:
            return os.path.basename(argv0.decode("utf-8", "ignore")).startswith("iron-proxy")
    with suppress(OSError, subprocess.TimeoutExpired):
        done = subprocess.run(["ps", "-p", str(pid), "-o", "comm="], capture_output=True, text=True, timeout=2,
                              stdin=subprocess.DEVNULL, check=False)
        if done.returncode == 0:
            return os.path.basename(done.stdout.strip()).startswith("iron-proxy")
    return True  # nothing else to ask: the OS says it is alive


def _start_time(pid: int) -> str | None:
    """Field 22 of /proc/<pid>/stat (after the command name, which may hold spaces and parentheses)."""
    try:
        text = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8")
    except OSError:
        return None
    fields = text[text.rfind(")") + 1:].split() if ")" in text else []
    return fields[19] if len(fields) > 19 else None


def listening(host: str, port: int) -> bool:
    try:
        with socket.create_connection((host, port), timeout=0.5):
            return True
    except OSError:
        return False


def status(home: Path, environ: Mapping[str, str], *, with_version: bool = False) -> Status:
    """A snapshot without side effects (the Docker backend asks for one per container it creates)."""
    state = ProxyState.of(home)
    host, port = probe_target(state)
    binary = find_binary(home, environ)
    pid = read_pid(state)
    running = pid is not None and alive(state, pid)
    return Status(state, binary=binary, binary_version=version(binary, environ) if binary and with_version else "",
                  has_config=state.config.exists(), has_ca=state.ca_cert.exists(), pid=pid if running else None,
                  listening=running and listening(host, port), tunnel_port=port)


# -- start and stop -----------------------------------------------------------------------------------


def daemon_env(state: ProxyState, environ: Mapping[str, str],
               secrets: Mapping[str, str] | None = None) -> dict[str, str]:
    """The daemon's environment: the allowlist, then each mapped credential from *environ* (under its canonical
    name, taken from an alias when only the alias is set), then *secrets* (Bitwarden's fresh values) over them;
    proxy variables removed whatever the source."""
    env = allowlisted_env(environ)
    for mapping in read_mappings(state):
        name = mapping.real_env_name
        source = name if name in environ else next((a for a in mapping.alias_env_names if environ.get(a)), None)
        if source is not None:
            env[name] = environ[source]
    env.update(secrets or {})
    for name in _ENV_STRIP:
        env.pop(name, None)
    env.setdefault("NO_COLOR", "1")
    return env


def start(home: Path, environ: Mapping[str, str], *, install_if_missing: bool,
          secrets: Mapping[str, str] | None = None) -> Status:
    """Start the daemon (a running one is left as it is) and wait until its tunnel listener accepts."""
    state = ProxyState.of(home)
    if (pid := read_pid(state)) is not None and alive(state, pid):
        return status(home, environ)
    binary = find_binary(home, environ) or (install(home, environ) if install_if_missing else None)
    if binary is None:
        raise EgressError("iron-proxy binary not available — run `hermes egress install`.")
    if not state.config.exists():
        raise EgressError(f"iron-proxy config not found at {state.config}. Run `hermes egress setup` first.")
    env = daemon_env(state, environ, secrets)
    if config_listen(state, "management", "listen") is not None:
        env[MGMT_KEY_ENV] = ensure_management_token(state)
    nonce = hashlib.sha256(os.urandom(16)).hexdigest()
    env[NONCE_ENV] = nonce
    proc = _spawn(binary, state, env)
    try:
        _write_pidfile(state, proc.pid, nonce)
    except EgressError:
        _kill(proc)
        raise
    host, port = probe_target(state)
    with _interrupt_guard(lambda: (_kill(proc), state.pidfile.unlink(missing_ok=True))):
        up = _await(proc, host, port)
    if proc.poll() is not None:
        state.pidfile.unlink(missing_ok=True)
        raise EgressError(f"iron-proxy exited immediately (code {proc.returncode}). Last log lines:\n{_tail(state)}")
    if not up:
        _kill(proc)
        state.pidfile.unlink(missing_ok=True)
        raise EgressError(f"iron-proxy did not bind {host}:{port} within {STARTUP_GRACE:g}s.  Process was killed.  "
                          f"Last log lines:\n{_tail(state)}")
    return status(home, environ)


def _spawn(binary: Path, state: ProxyState, env: dict[str, str]) -> subprocess.Popen[bytes]:
    """The daemon with its output appended to iron-proxy.log (0600, never through a planted link, ours)."""
    state.ensure_dir()
    try:
        fd = open_private_append(state.log, strict_chmod=False)
    except OSError as error:
        raise EgressError(f"Refusing to write iron-proxy log {state.log}: {error}.  Remove that path manually and "
                          "retry.") from error
    try:
        if not _owned_by_us(fd):
            raise EgressError(f"iron-proxy log {state.log} has unexpected owner uid={os.fstat(fd).st_uid}; refusing "
                              "to write.")
        # A daemon meant to outlive this command: `hermes egress stop` ends it through the pidfile and nonce.
        return subprocess.Popen([str(binary), "-config", str(state.config)], env=env, stdin=subprocess.DEVNULL,
                                stdout=fd, stderr=subprocess.STDOUT, start_new_session=os.name != "nt")
    except OSError as error:
        raise EgressError(f"failed to spawn iron-proxy: {error}") from error
    finally:
        os.close(fd)


def _write_pidfile(state: ProxyState, pid: int, nonce: str) -> None:
    """O_EXCL and O_NOFOLLOW: an existing pidfile is either a start in progress (refused) or a crash's leftover
    (replaced once)."""
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | _O_NOFOLLOW
    try:
        fd = os.open(state.pidfile, flags, 0o600)
    except FileExistsError:
        if (other := read_pid(state)) is not None and alive(state, other):
            raise EgressError(f"Another iron-proxy start appears to be in progress (pidfile {state.pidfile} -> pid "
                              f"{other}).  Run `hermes egress stop` if that proxy is stuck.") from None
        state.pidfile.unlink(missing_ok=True)
        fd = os.open(state.pidfile, flags, 0o600)
    except OSError as error:
        raise EgressError(f"Refusing to write pidfile {state.pidfile}: {error}.  Remove that path manually and "
                          "retry.") from error
    try:
        if not _owned_by_us(fd):
            raise EgressError(f"pidfile {state.pidfile} has unexpected owner uid={os.fstat(fd).st_uid}")
        os.write(fd, str(pid).encode())
    finally:
        os.close(fd)
    with suppress(OSError):
        fd = os.open(state.nonce, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | _O_NOFOLLOW, 0o600)
        try:
            os.write(fd, nonce.encode())
        finally:
            os.close(fd)


def _await(proc: subprocess.Popen[bytes], host: str, port: int) -> bool:
    """Until the listener accepts or the grace lapses (checked at least once); False also when the child died."""
    deadline = time.monotonic() + STARTUP_GRACE
    while proc.poll() is None:
        if listening(host, port):
            return True
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.1)
    return False


@contextmanager
def _interrupt_guard(cleanup: Callable[[], object]) -> Generator[None]:
    """Ctrl-C or SIGTERM while waiting for the daemon must not leave an orphan holding the port."""
    if os.name == "nt" or threading.current_thread() is not threading.main_thread():
        yield
        return

    def handler(signum: int, frame: object) -> None:
        cleanup()
        raise KeyboardInterrupt

    previous = [(sig, signal.signal(sig, handler)) for sig in (signal.SIGINT, signal.SIGTERM)]
    try:
        yield
    finally:
        for sig, old in previous:
            signal.signal(sig, old)


def _kill(proc: subprocess.Popen[bytes]) -> None:
    with suppress(OSError):
        proc.terminate()
    try:
        proc.wait(timeout=2)
    except subprocess.TimeoutExpired:
        with suppress(OSError):
            proc.kill()
        with suppress(subprocess.TimeoutExpired):
            proc.wait(timeout=2)


def _tail(state: ProxyState, lines: int = 20) -> str:
    if not state.log.exists():
        return "(no log file)"
    try:
        return "\n".join(state.log.read_bytes()[-8192:].decode("utf-8", "replace").splitlines()[-lines:])
    except OSError as error:
        return f"(could not read log: {error})"


def _forget(state: ProxyState) -> None:
    state.pidfile.unlink(missing_ok=True)
    with suppress(OSError):
        state.nonce.unlink()


def stop(home: Path) -> bool:
    """End the daemon: SIGTERM, five seconds, then SIGKILL unless the pid was reused meanwhile. True when it ran."""
    state = ProxyState.of(home)
    pid = read_pid(state)
    if pid is None or not alive(state, pid):
        _forget(state)
        return False
    before = _start_time(pid)
    try:
        os.kill(pid, signal.SIGTERM)
    except ProcessLookupError:
        _forget(state)
        return False
    deadline = time.monotonic() + 5.0
    while time.monotonic() < deadline and alive(state, pid):
        time.sleep(0.1)
    if alive(state, pid):
        after = _start_time(pid)
        if before is None or after is None or before == after:
            with suppress(ProcessLookupError):
                os.kill(pid, _KILL)
    _forget(state)
    return True


# -- reload ---------------------------------------------------------------------------------------------


def reload(home: Path) -> None:
    """`POST /v1/reload` on the management listener: the running daemon swaps its ruleset in place (a rejected
    config leaves the old one running). New upstream secrets still need a restart."""
    state = ProxyState.of(home)
    if (pid := read_pid(state)) is None or not alive(state, pid):
        raise EgressError("iron-proxy is not running — nothing to reload.  Run `hermes egress start`.")
    if (management := config_listen(state, "management", "listen")) is None:
        raise EgressError("The generated proxy.yaml has no management listener (written before reload support).  "
                          "Re-run `hermes egress setup` and use `hermes egress restart` this one time.")
    if not (token := read_text(state.management_token)):
        raise EgressError("management.token is missing — re-run `hermes egress setup`, then `hermes egress restart`.")
    host, port = management
    request = urllib.request.Request(f"http://{host}:{port}/v1/reload", method="POST", data=b"",
                                     headers={"Authorization": f"Bearer {token}"})
    try:
        with urllib.request.urlopen(request, timeout=15) as response:
            if response.status != 200:
                raise EgressError(f"management API returned unexpected status {response.status}")
    except urllib.error.HTTPError as error:
        body = ""
        with suppress(OSError):
            body = error.read().decode("utf-8", "replace")[:500]
        message = _RELOAD_ERRORS.get(error.code, "management reload failed (HTTP {code}): {body}")
        raise EgressError(message.format(code=error.code, body=body)) from error
    except (urllib.error.URLError, OSError) as error:
        raise EgressError(f"could not reach the management API at {host}:{port} ({error}).  If the daemon was started "
                          "before reload support, run `hermes egress restart` once.") from error


def linux() -> bool:
    return platform.system() == "Linux" and sys.platform != "android"
