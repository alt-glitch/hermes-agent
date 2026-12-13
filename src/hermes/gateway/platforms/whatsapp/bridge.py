"""The bridge process: the Node program holding the WhatsApp Web session, started, checked and stopped
as `main` does it, so a session paired under `main` keeps working and cron sends find it.

Files in the session dir, shared with `main`, `hermes whatsapp` and cron sends: `creds.json` and
Baileys' keys (the pairing; never written here), `.bridge-token` (the bearer every bridge route
wants; a fresh one for every bridge started), `bridge.pid` (`pid`, start ticks, port: the bridge a
later start stops, after checking the start time so a reused pid is never signalled) and the
`lid-mapping-*.json` files. `bridge.log`, beside the session dir, takes the bridge's output.

A bridge dies with the gateway (on Linux the kernel signals it when the gateway goes, however it
goes); elsewhere the next start stops it by its pidfile. A listener on the port that cannot prove it
holds this session's token, or reports another session, is never stopped: the platform stays down
and says which port to change.
"""

import asyncio
import contextlib
import hashlib
import hmac
import logging
import os
import secrets
import shutil
import signal
import socket
import subprocess
import sys
import time
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import IO, Any, NoReturn

from hermes.core.fs import FileLock, write_secret
from hermes.core.proc import ProcessId
from hermes.gateway.adapter import Fatal
from hermes.gateway.platforms.http_client import Lost, NotSent, Reply, Web

log = logging.getLogger("hermes.gateway.platforms.whatsapp")

PASSKEY_EXIT = 78
READY_SECONDS = 15.0
TERM_GRACE = 5.0
PORT_WAIT = 10.0
LOG_ROTATE = 5 * 1024 * 1024
TOKEN = ".bridge-token"
_PRIVATE = 0o077


class Down(Exception):
    """The bridge is not serving now; connecting again may work."""


@dataclass(frozen=True, slots=True)
class Layout:
    """Where the bridge runs and with what: *env* is its whole environment but the token."""

    script: Path
    session: Path
    port: int
    mode: str
    node: str | None
    npm: str | None
    env: Mapping[str, str]
    npm_timeout: float = 300.0
    mirror_from: Path | None = None
    """The install's bridge dir, copied over `script`'s dir first when the install cannot be written."""

    @property
    def pidfile(self) -> Path:
        return self.session / "bridge.pid"

    @property
    def log(self) -> Path:
        return self.session.parent / "bridge.log"


class Bridge:
    """One bridge for one session: `start` makes it serve (or raises `Fatal` / `Down`), `call` talks to it."""

    def __init__(self, layout: Layout) -> None:
        self.layout = layout
        self.base = f"http://127.0.0.1:{layout.port}"
        self.proc: subprocess.Popen[bytes] | None = None
        self.token = ""
        self.web = Web(self.base, timeout=30.0)

    def exited(self) -> int | None:
        return self.proc.poll() if self.proc is not None else None

    async def call(self, method: str, path: str, body: Any = None, *, timeout: float = 30.0) -> Reply:
        return await self.web.request(method, path, json_body=body, timeout=timeout,
                                      headers={"Authorization": f"Bearer {self.token}"})

    async def start(self) -> None:
        if self.proc is not None and self.proc.poll() is None:
            with contextlib.suppress(NotSent, Lost):
                if await self.health(self.token) is not None:
                    return
            await self.stop()
        await asyncio.to_thread(prepare, self.layout)
        await asyncio.to_thread(reap, self.layout)
        await self._free_port()
        self.token = await asyncio.to_thread(mint, self.layout.session)
        self.proc = self._spawn()
        await asyncio.to_thread(_write_pidfile, self.layout, self.proc.pid)
        await self._ready()

    def _spawn(self) -> subprocess.Popen[bytes]:
        """On the loop's own thread: Linux ties the child's death signal to the thread that forked it."""
        layout = self.layout
        argv = [layout.node or "node", str(layout.script), "--port", str(layout.port), "--session",
                str(layout.session), "--mode", layout.mode]
        env = {**layout.env, "HERMES_WHATSAPP_BRIDGE_TOKEN": self.token}
        with _open_log(layout.log) as out:
            if os.name != "posix":
                return subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=out, stderr=out, env=env,
                                        cwd=layout.script.parent)
            return subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=out, stderr=out, env=env,
                                    cwd=layout.script.parent, start_new_session=True, umask=_PRIVATE,
                                    preexec_fn=_die_with_parent if sys.platform == "linux" else None)

    async def _ready(self) -> None:
        """HTTP up within 15 s, then `status: connected` within 15 s more (else go on with a warning, as
        WhatsApp may still be reconnecting)."""
        began, answered = time.monotonic(), False
        while time.monotonic() - began < 2 * READY_SECONDS:
            await asyncio.sleep(0.25)
            if (code := self.exited()) is not None:
                self._died(code)
            try:
                health = await self.health(self.token)
            except (NotSent, Lost):
                health = None
            if health is not None:
                answered = True
                if health.get("status") == "connected":
                    log.info("WhatsApp bridge ready on port %s", self.layout.port)
                    return
            if not answered and time.monotonic() - began >= READY_SECONDS:
                await self.stop()
                raise Down(f"Bridge HTTP server did not start in 15s (see {self.layout.log})")
        log.warning("WhatsApp is not connected after 30s; if the session expired, re-pair: hermes whatsapp "
                    "(bridge log: %s)", self.layout.log)

    def _died(self, code: int) -> NoReturn:
        with contextlib.suppress(OSError):
            self.layout.pidfile.unlink()
        self.proc = None
        if code == PASSKEY_EXIT:
            raise Fatal("WhatsApp requires passkey verification. Run `hermes whatsapp --passkey-browser EXECUTABLE` "
                        "in a local interactive terminal, then restart the gateway.")
        raise Down(f"Bridge process died (exit code {code}); see {self.layout.log}")

    async def health(self, token: str) -> dict[str, Any] | None:
        """The listener's `/health`, asked only after it proved it holds *token* (an impostor that bound
        the port never sees the secret); None when it cannot prove it. No answer raises `Lost`/`NotSent`."""
        nonce = secrets.token_urlsafe(24)
        async with Web(self.base, timeout=2.0) as bare:
            proof = await bare.request("GET", "/auth-proof", headers={"X-Hermes-Bridge-Challenge": nonce})
            given = proof.json() if proof.status == 200 else None
            expected = hmac.new(token.encode(), nonce.encode(), hashlib.sha256).hexdigest().encode()
            claimed = given.get("authProof") if isinstance(given, dict) else None
            if not token or not isinstance(claimed, str) or not hmac.compare_digest(
                    claimed.encode("utf-8", "surrogatepass"), expected):
                return None
            answer = await bare.request("GET", "/health", headers={"Authorization": f"Bearer {token}"})
        data = answer.json() if answer.status == 200 else None
        return data if isinstance(data, dict) else None

    async def _free_port(self) -> None:
        deadline = time.monotonic() + PORT_WAIT
        while not port_free(self.layout.port):
            if time.monotonic() >= deadline:
                await self._judge_holder()
            await asyncio.sleep(0.2)

    async def _judge_holder(self) -> None:
        port, session = self.layout.port, str(self.layout.session)
        change = "give this profile its own port via platforms.whatsapp.extra.bridge_port"
        try:
            health = await self.health(await asyncio.to_thread(read_token, self.layout.session))
        except (NotSent, Lost):
            raise Down(f"Port {port} is held by a process that did not answer /health in time, so Hermes cannot "
                       f"tell whose WhatsApp bridge it is; nothing on port {port} was stopped. Stop that process, "
                       f"or {change}.") from None
        if health is None or (health.get("session") or session) != session:
            other = f" ({health['session']})" if health and health.get("session") else ""
            raise Fatal(f"Port {port} is held by a WhatsApp bridge for a different session{other}, or a process "
                        f"that cannot prove this session's token; nothing on port {port} was stopped. Give this "
                        "profile its own port via platforms.whatsapp.extra.bridge_port (one distinct bridge_port "
                        "per profile).")
        raise Down(f"Port {port} is still held by this session's previous bridge after "
                   f"{PORT_WAIT:.0f}s; no new bridge was spawned. Stop it, or {change}.")

    async def stop(self) -> None:
        """SIGTERM the bridge and what it started, SIGKILL after a second."""
        await self.web.aclose()
        proc, self.proc = self.proc, None
        if proc is None:
            return
        _signal(proc, signal.SIGTERM)
        for _ in range(10):
            if proc.poll() is not None:
                break
            await asyncio.sleep(0.1)
        if proc.poll() is None:
            _signal(proc, getattr(signal, "SIGKILL", signal.SIGTERM))
            with contextlib.suppress(subprocess.TimeoutExpired):
                await asyncio.to_thread(proc.wait, TERM_GRACE)
        with contextlib.suppress(OSError):
            self.layout.pidfile.unlink()


def _signal(proc: subprocess.Popen[bytes], sig: int) -> None:
    with contextlib.suppress(OSError):
        if os.name == "posix":
            os.killpg(proc.pid, sig)   # the bridge leads its group: ffmpeg children go with it
        else:
            proc.kill() if sig != signal.SIGTERM else proc.terminate()


def _die_with_parent() -> None:
    import ctypes

    with contextlib.suppress(Exception):
        ctypes.CDLL(None, use_errno=True).prctl(1, signal.SIGTERM)   # PR_SET_PDEATHSIG


@contextlib.contextmanager
def _open_log(path: Path) -> Any:
    """`bridge.log` (it carries the QR pairing payloads, so owner-only), rotated once past 5 MB."""
    with contextlib.suppress(OSError):
        if path.stat().st_size > LOG_ROTATE:
            os.replace(path, path.with_name(path.name + ".1"))
    path.parent.mkdir(parents=True, exist_ok=True)
    handle: IO[bytes] = open(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600), "ab")  # noqa: SIM115
    with contextlib.suppress(OSError):
        os.chmod(path, 0o600)
    try:
        yield handle
    finally:
        handle.close()


def prepare(layout: Layout, *, pairing: bool = False) -> None:
    """What retrying cannot fix, checked before anything starts; then the bridge's packages."""
    if layout.node is None:
        raise Fatal("Node.js is not installed — install Node.js and re-run `hermes gateway`.")
    if layout.mirror_from is not None:
        # Refreshed every start: a mirror frozen at its first copy would keep running an old bridge.
        with contextlib.suppress(OSError, shutil.Error):
            shutil.copytree(layout.mirror_from, layout.script.parent, dirs_exist_ok=True,
                            ignore=shutil.ignore_patterns("node_modules"))
    if not layout.script.exists():
        raise Fatal(f"WhatsApp bridge script missing at {layout.script}.")
    if not pairing and not (layout.session / "creds.json").exists():
        raise Fatal("WhatsApp enabled but not paired — pair from the dashboard or run `hermes whatsapp`.")
    if not pairing:
        with contextlib.suppress(OSError):
            os.chmod(layout.session, 0o700)   # the session holds the account's keys
    install(layout)


def install(layout: Layout) -> None:
    """`npm install` when `node_modules` is missing or was installed from another `package.json`
    (the stamp `node_modules/.hermes-pkg-hash`, as `main` writes it)."""
    folder = layout.script.parent
    try:
        wanted = hashlib.sha256((folder / "package.json").read_bytes()).hexdigest()[:16]
    except OSError:
        return   # a bridge without a package.json brings its own modules
    stamp = folder / "node_modules" / ".hermes-pkg-hash"
    with contextlib.suppress(OSError):
        if stamp.read_text(encoding="utf-8-sig").strip() == wanted:
            return
    log.info("Installing WhatsApp bridge dependencies...")
    detail = ""
    try:
        done = subprocess.run([layout.npm or "npm", "install", "--silent"], cwd=folder, env=dict(layout.env),
                              capture_output=True, text=True, timeout=layout.npm_timeout, check=False,
                              stdin=subprocess.DEVNULL)
        if done.returncode == 0:
            with contextlib.suppress(OSError):
                stamp.write_text(wanted, encoding="utf-8")
            return
        detail = f" ({done.stderr.strip()[-500:]})" if done.stderr.strip() else ""
    except (OSError, subprocess.SubprocessError) as error:
        detail = f" ({error})"
    raise Fatal(f"WhatsApp bridge npm install failed{detail}. Run `hermes whatsapp`, then restart `hermes gateway`.")


def read_token(session: Path) -> str:
    with contextlib.suppress(OSError):
        return (session / TOKEN).read_text(encoding="utf-8-sig").strip()
    return ""


def mint(session: Path) -> str:
    """A fresh secret for the bridge about to start, written owner-only beside `creds.json` under
    `main`'s lock file, so a cron send never reads half of one."""
    token = secrets.token_urlsafe(32)
    with FileLock(session / f"{TOKEN}.lock", timeout=30):
        write_secret(session / TOKEN, token)
    return token


def port_free(port: int) -> bool:
    """Whether the bridge could bind *port* now (with the bridge's own SO_REUSEADDR, so connections
    left in TIME-WAIT by a stopped bridge do not count)."""
    with socket.socket() as probe:
        if os.name != "nt":
            probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            probe.bind(("127.0.0.1", port))
        except OSError:
            return False
    return True


def _write_pidfile(layout: Layout, pid: int) -> None:
    found = ProcessId.read(pid)
    start = found.start_ticks if found is not None else None
    text = str(pid) if start is None else f"{pid}\n{start}\n{layout.port}"
    with contextlib.suppress(OSError):
        layout.pidfile.write_text(text, encoding="utf-8")


def _recorded(pidfile: Path) -> tuple[int, int | None] | None:
    try:
        lines = [line.strip() for line in pidfile.read_text(encoding="utf-8-sig").split("\n")]
        return int(lines[0]), (int(lines[1]) if len(lines) > 1 and lines[1] else None)
    except (OSError, ValueError, IndexError):
        return None


def _still(pid: int, start: int) -> bool:
    found = ProcessId.read(pid)
    return found is not None and found.start_ticks == start


def running(layout: Layout) -> bool:
    """A pairing must never replace a session in use by the gateway."""
    recorded = _recorded(layout.pidfile)
    if recorded is None:
        return False
    pid, start = recorded
    return _still(pid, start) if start is not None else ProcessId.read(pid) is not None


def reap(layout: Layout) -> None:
    """Stop the bridge `bridge.pid` names, only while that pid still has the recorded start time
    (a pidfile without one proves nothing, as in `main`)."""
    if not layout.pidfile.exists():
        return
    recorded = _recorded(layout.pidfile)
    pid, start = recorded if recorded is not None else (0, None)
    if start is not None and _still(pid, start):
        with contextlib.suppress(OSError):
            os.kill(pid, signal.SIGTERM)
            log.info("stopped the WhatsApp bridge left running as pid %d", pid)
        deadline = time.monotonic() + TERM_GRACE
        while _still(pid, start) and time.monotonic() < deadline:
            time.sleep(0.1)
        if _still(pid, start):
            with contextlib.suppress(OSError):
                os.kill(pid, getattr(signal, "SIGKILL", signal.SIGTERM))
            time.sleep(1.0)
    elif pid and ProcessId.read(pid) is not None:
        log.warning("not stopping pid %d from %s: it cannot be proven to be the bridge", pid, layout.pidfile)
    with contextlib.suppress(OSError):
        layout.pidfile.unlink()
