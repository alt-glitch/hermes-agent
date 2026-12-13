"""The managed llama-server: one router process per machine, serving every staged model on demand.

The router is started with the flags `main` starts it with (loopback only, a key, `--models-autoload` so
a chat to an unloaded model loads it, `--no-ui`) and recorded in `runtimes/llamacpp/server.json` in
`main`'s format, so any Hermes process, this build's or `main`'s, finds it and routes `llamacpp` chats
to it. The record names the router's and its owner's incarnations (pid plus boot-relative start time),
never a bare pid: a reused pid is never adopted, and a server whose owner died is an orphan the next
boot replaces. The process that started the server stops it when it closes.
"""

import contextlib
import json
import logging
import os
import secrets
import socket
import subprocess
import sys
import threading
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import IO, Final
from urllib.parse import quote

import httpx
import psutil

from hermes.core import fs
from hermes.core.owner import Background, Stop
from hermes.core.proc import START_TOLERANCE_TICKS, ProcessId
from hermes.core.units import Seconds, seconds
from hermes.model.local.catalog import LocalModelId
from hermes.model.local.engine import Engine

log = logging.getLogger(__name__)

DEFAULT_PORT: Final = 18434
"""Stable across restarts (sessions keep the base URL); deliberately not 8080, a user's own server."""
_RESTART_BACKOFF: Final = (seconds(1), seconds(5), seconds(15), seconds(60))
_HEALTH_POLL: Final = seconds(0.25)
_START_TIMEOUT: Final = seconds(120)
_READ_TIMEOUT: Final = seconds(3)
_UNLOAD_TIMEOUT: Final = seconds(120)
_CREDENTIAL_MARKERS: Final = ("_API_KEY", "_TOKEN", "_SECRET", "PASSWORD", "_CREDENTIALS")
RESIDENT: Final = frozenset({"loaded", "ready"})
LLAMACPP_ALIASES: Final = frozenset({"llamacpp", "llama.cpp", "llama-cpp"})
"""The provider names that mean the managed server (`main`'s `endpoint.LLAMACPP_ALIASES`)."""


class ServerError(Exception):
    pass


@dataclass(frozen=True, slots=True)
class Endpoint:
    base_url: str
    """`http://127.0.0.1:<port>/v1`."""
    api_key: str

    @property
    def root(self) -> str:
        return self.base_url.rsplit("/v1", 1)[0]


def child_env(environ: Mapping[str, str]) -> dict[str, str]:
    """The router's environment: everything but credential-shaped names (it talks to nobody but us, and a
    stray key once crashed the engine's OpenMP runtime on Windows)."""
    return {k: v for k, v in environ.items() if not any(m in k.upper() for m in _CREDENTIAL_MARKERS)}


def child_query(model_id: LocalModelId) -> str:
    """A status read of one router child that never loads it (`autoload=false`)."""
    return f"model={quote(model_id)}&autoload=false"


def _start_ticks(pid: int) -> int | None:
    found = ProcessId.read(pid)
    return found.start_ticks if found is not None else None


@dataclass(frozen=True, slots=True)
class ServerRecord:
    """`server.json`, the fields `main` writes and reads."""

    endpoint: Endpoint
    pid: int
    create_time: float
    start_time: int | None
    executable: str
    owner_pid: int
    owner_create_time: float
    owner_start_time: int | None

    @classmethod
    def parse(cls, raw: object) -> ServerRecord | None:
        if not isinstance(raw, dict):
            return None
        try:
            base_url, api_key = raw["base_url"], raw["api_key"]
            pid, owner_pid = raw["pid"], raw["owner_pid"]
            if not (isinstance(base_url, str) and base_url and isinstance(api_key, str)
                    and type(pid) is int and pid > 0 and type(owner_pid) is int and owner_pid > 0):
                return None
            return cls(Endpoint(base_url, api_key), pid, float(raw["create_time"]), _int_or_none(raw.get("start_time")),
                       str(raw["executable"]), owner_pid, float(raw["owner_create_time"]),
                       _int_or_none(raw.get("owner_start_time")))
        except (KeyError, TypeError, ValueError):
            return None

    def to_json(self) -> dict[str, object]:
        return {"base_url": self.endpoint.base_url, "api_key": self.endpoint.api_key, "pid": self.pid,
                "create_time": self.create_time, "start_time": self.start_time, "executable": self.executable,
                "owner_pid": self.owner_pid, "owner_create_time": self.owner_create_time,
                "owner_start_time": self.owner_start_time}


def _int_or_none(value: object) -> int | None:
    return value if type(value) is int else None


@dataclass(frozen=True, slots=True)
class Birth:
    """When a recorded process started: boot-relative ticks (`main`'s `start_time`) when recorded, else
    psutil's wall-clock `create_time`, which moves when the clock is stepped."""

    ticks: int | None
    created: float


def _same_incarnation(proc: psutil.Process, birth: Birth) -> bool:
    if birth.ticks is None:
        return proc.create_time() == birth.created
    current = _start_ticks(proc.pid)
    return current is not None and abs(current - birth.ticks) <= START_TOLERANCE_TICKS


class Runtime:
    """Where the machine's server state lives: `<root>/runtimes/llamacpp/`."""

    def __init__(self, root: Path) -> None:
        self.dir = root / "runtimes" / "llamacpp"
        self.state = self.dir / "server.json"
        self.key_file = self.dir / ".api_key"
        self.boot_lock = self.dir / "boot.lock"
        self.log = root / "logs" / "llama-server.log"

    def record(self) -> ServerRecord | None:
        with contextlib.suppress(OSError, ValueError):
            return ServerRecord.parse(json.loads(self.state.read_text(encoding="utf-8-sig")))
        return None

    def process(self, record: ServerRecord) -> psutil.Process | None:
        """The recorded router, when the pid still names that incarnation and that executable."""
        try:
            proc = psutil.Process(record.pid)
            if not proc.is_running() or not _same_incarnation(proc, Birth(record.start_time, record.create_time)):
                return None
            if Path(proc.exe()) != Path(record.executable):
                return None
            return proc
        except (psutil.Error, OSError):
            return None

    def owner_dead(self, record: ServerRecord) -> bool:
        try:
            owner = psutil.Process(record.owner_pid)
            birth = Birth(record.owner_start_time, record.owner_create_time)
            return not owner.is_running() or not _same_incarnation(owner, birth)
        except psutil.NoSuchProcess:
            return True
        except (psutil.Error, OSError):
            return False

    def live(self) -> Endpoint | None:
        """The running managed server's endpoint, whoever started it."""
        record = self.record()
        return record.endpoint if record is not None and self.process(record) is not None else None

    def api_key(self) -> str:
        """One key for the life of the install: sessions keep base URL and key as one unit."""
        with contextlib.suppress(OSError):
            existing = self.key_file.read_text(encoding="utf-8-sig").strip()
            if len(existing) >= 16:
                with contextlib.suppress(OSError):
                    os.chmod(self.key_file, 0o600)
                return existing
        key = secrets.token_urlsafe(24)
        try:
            fs.write_secret(self.key_file, key)
        except OSError as error:
            log.warning("could not keep the local server key (%s); sessions re-pick after a restart", error)
        return key

    def key_file_holds(self, key: str) -> bool:
        """llama-server reads the key file's line verbatim: use it only when its bytes are the key."""
        try:
            return self.key_file.read_bytes() in (key.encode(), key.encode() + b"\n")
        except OSError:
            return False


def stop_tree(proc: psutil.Process | subprocess.Popen[bytes]) -> None:
    """The router and its model children (each holds gigabytes of GPU memory): children first found,
    all asked to stop, then killed."""
    try:
        children = psutil.Process(proc.pid).children(recursive=True)
    except psutil.Error:
        children = []
    for child in children:
        with contextlib.suppress(psutil.Error):
            child.terminate()
    with contextlib.suppress(OSError, psutil.Error):
        proc.terminate()
    try:
        proc.wait(timeout=15)
    except (subprocess.TimeoutExpired, psutil.TimeoutExpired):
        with contextlib.suppress(OSError, psutil.Error):
            proc.kill()
        with contextlib.suppress(subprocess.TimeoutExpired, psutil.TimeoutExpired):
            proc.wait(timeout=5)
    for child in children:
        with contextlib.suppress(psutil.Error):
            if child.is_running():
                child.kill()


def _free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def _stable_port() -> int:
    try:
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", DEFAULT_PORT))
            return DEFAULT_PORT
    except OSError:
        log.warning("port %d busy; the local server uses an ephemeral port", DEFAULT_PORT)
        return _free_port()


def _engine_help(binary: Path) -> str:
    try:
        done = subprocess.run([str(binary), "--help"], capture_output=True, text=True, encoding="utf-8",
                              errors="replace", timeout=15, cwd=binary.parent, check=False)
    except (OSError, subprocess.SubprocessError):
        return ""
    return done.stdout + done.stderr


class Router:
    """HTTP to a running router."""

    def __init__(self, endpoint: Endpoint, client: httpx.Client) -> None:
        self.endpoint = endpoint
        self._client = client

    def _get(self, route: str, timeout: Seconds) -> object:
        response = self._client.get(self.endpoint.root + route, timeout=timeout,
                                    headers={"Authorization": f"Bearer {self.endpoint.api_key}"})
        response.raise_for_status()
        return response.json()

    def models(self, timeout: Seconds = _READ_TIMEOUT) -> dict[str, str]:
        """{model id: status} from `GET /models`."""
        data = self._get("/models", timeout)
        rows = data.get("data", []) if isinstance(data, dict) else []
        out = {}
        for row in rows:
            if isinstance(row, dict) and isinstance(row.get("id"), str):
                status = row.get("status")
                out[row["id"]] = str(status.get("value", "unknown")) if isinstance(status, dict) else "unknown"
        return out

    def context_window(self, model_id: LocalModelId) -> int | None:
        data = self._get(f"/props?{child_query(model_id)}", _READ_TIMEOUT)
        settings = data.get("default_generation_settings") if isinstance(data, dict) else None
        n_ctx = settings.get("n_ctx") if isinstance(settings, dict) else None
        return n_ctx if type(n_ctx) is int and n_ctx > 0 else None

    def unload(self, model_id: LocalModelId) -> None:
        response = self._client.post(self.endpoint.root + "/models/unload", json={"model": model_id},
                                     timeout=_UNLOAD_TIMEOUT,
                                     headers={"Authorization": f"Bearer {self.endpoint.api_key}"})
        response.raise_for_status()


class Supervisor:
    """Owns one router process: start, health, restart on crash with backoff, stop."""

    def __init__(self, engine: Engine, models_dir: Path, runtime: Runtime, *, models_max: int, port: int | None,
                 environ: Mapping[str, str], client: httpx.Client) -> None:
        self.engine = engine
        self.models_dir = models_dir
        self.runtime = runtime
        self.models_max = models_max
        self.port = port or _stable_port()
        self.api_key = runtime.api_key()
        self._environ = environ
        self._client = client
        self._lock = threading.RLock()
        self._proc: subprocess.Popen[bytes] | None = None
        self._log: IO[str] | None = None
        self._threads = Background("local-server")
        self._stopping = threading.Event()

    @property
    def endpoint(self) -> Endpoint:
        return Endpoint(f"http://127.0.0.1:{self.port}/v1", self.api_key)

    @property
    def running(self) -> bool:
        proc = self._proc
        return proc is not None and proc.poll() is None

    def command(self) -> list[str]:
        binary = self.engine.binary
        help_text = _engine_help(binary)
        if self.runtime.key_file_holds(self.api_key) and "--api-key-file" in help_text:
            key_args = ["--api-key-file", str(self.runtime.key_file)]
        else:
            key_args = ["--api-key", self.api_key]
        load_args = (["--load-mode", "dio"] if "--load-mode" in help_text
                     else ["-dio"] if "--direct-io" in help_text else [])
        return [str(binary), "--host", "127.0.0.1", "--port", str(self.port), *key_args,
                "--models-max", str(self.models_max), "--models-autoload", "--metrics", "--slots", "--no-ui",
                "--jinja", *load_args, "--models-dir", str(self.models_dir)]

    def _spawn(self) -> None:
        command = self.command()
        self.runtime.log.parent.mkdir(parents=True, exist_ok=True)
        if self._log is not None:
            self._log.close()
        self._log = self.runtime.log.open("a", encoding="utf-8", errors="replace")
        masked = ["***" if i and command[i - 1] == "--api-key" else arg for i, arg in enumerate(command)]
        self._log.write(f"\n# spawn: {masked}\n")
        self._log.flush()
        windows = sys.platform == "win32"
        flags = (getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0) | getattr(subprocess, "CREATE_NO_WINDOW", 0)
                 if windows else 0)
        self._proc = subprocess.Popen(command, stdout=self._log, stderr=subprocess.STDOUT,
                                      cwd=self.engine.binary.parent, env=child_env(self._environ),
                                      creationflags=flags, start_new_session=not windows)
        log.info("llama-server spawned pid=%s port=%s", self._proc.pid, self.port)
        self._write_record(self._proc.pid)

    def _write_record(self, pid: int) -> None:
        proc, me = psutil.Process(pid), psutil.Process()
        record = ServerRecord(self.endpoint, pid, proc.create_time(), _start_ticks(pid), proc.exe(),
                              me.pid, me.create_time(), _start_ticks(me.pid))
        self.runtime.dir.mkdir(parents=True, exist_ok=True)
        fs.write_json(self.runtime.state, record.to_json(), mode=0o600)

    def _wait_healthy(self, timeout: Seconds) -> None:
        deadline = timeout
        while deadline > 0:
            proc = self._proc
            if self._stopping.is_set():
                raise ServerError("the local server start was cancelled")
            if proc is None or proc.poll() is not None:
                code = proc.returncode if proc is not None else None
                raise ServerError(f"llama-server exited ({code}) while starting; see {self.runtime.log}")
            with contextlib.suppress(httpx.HTTPError):
                if self._client.get(self.endpoint.root + "/health", timeout=3).status_code == 200:
                    return
            self._stopping.wait(_HEALTH_POLL)
            deadline -= _HEALTH_POLL
        raise ServerError(f"llama-server not healthy after {timeout:.0f}s; see {self.runtime.log}")

    def start(self, timeout: Seconds = _START_TIMEOUT) -> None:
        with self._lock:
            self._stopping.clear()
            self._spawn()
        try:
            self._wait_healthy(timeout)
        except ServerError:
            self.stop()
            raise
        self._threads.thread("llama-server-watch", self._watch)

    def _watch(self, stop: Stop) -> None:
        restarts = 0
        while not stop.stopped and not self._stopping.is_set():
            proc = self._proc
            if proc is None:
                return
            code = proc.wait()
            if self._stopping.is_set() or stop.stopped:
                return
            delay = _RESTART_BACKOFF[min(restarts, len(_RESTART_BACKOFF) - 1)]
            log.warning("llama-server exited (%s); restart %d in %.0fs", code, restarts + 1, delay)
            if stop.wait(delay) or self._stopping.is_set():
                return
            restarts += 1
            try:
                with self._lock:
                    if self._stopping.is_set():
                        return
                    stop_tree(proc)
                    self._spawn()
                self._wait_healthy(_START_TIMEOUT)
            except (ServerError, OSError, psutil.Error) as error:
                log.error("llama-server restart failed: %s", error)

    def router(self) -> Router:
        return Router(self.endpoint, self._client)

    def stop(self) -> None:
        with self._lock:
            self._stopping.set()
            proc = self._proc
            if proc is not None and proc.poll() is None:
                stop_tree(proc)
            if self._log is not None:
                self._log.close()
                self._log = None
        self._threads.close()
