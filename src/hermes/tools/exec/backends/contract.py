"""What every backend is: a place where bash scripts run (`Backend`), what that place can do
(`Capabilities`), and a background process started there (`Job`). Plus `FileJob`, the background
process of any backend without a local handle: started under `nohup` with its output, pid and exit
status in files inside the environment, read back through `Backend.run`."""

import shlex
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, NewType, Protocol

from hermes.core import units
from hermes.core.units import ByteCount, Seconds
from hermes.tools.exec import shell
from hermes.tools.exec.spawn import Finished

SandboxFile = NewType("SandboxFile", str)
"""An absolute path inside the environment (not the host's): what `Backend.put` and `Backend.fetch` take."""


class BackendError(Exception):
    """The environment cannot be created or reached; the message is shown to the model."""


_RETRY_HINT = ("This is an infrastructure failure, not a command failure. Verify the backend is reachable (network, "
               "service running, credentials), then retry the same command — recovery is automatic once the backend "
               "is back.")


class BackendDegraded(BackendError):
    """The backend's host or daemon does not answer (docker daemon down, ssh host unreachable)."""

    def __init__(self, reason: str, retry_hint: str = _RETRY_HINT) -> None:
        super().__init__(reason)
        self.reason, self.retry_hint = reason, retry_hint


class BackendMissing(BackendError):
    """A package the backend needs is not installed and cannot be installed now."""


class FileFetchError(BackendError):
    """A file asked for is missing, not a regular file, unreadable, too large, or arrived corrupted."""


@dataclass(frozen=True, slots=True)
class Capabilities:
    isolated: bool              # cannot read or write the host's files or signal its processes
    host_files: bool            # paths mean the same as on the host (the file tools see what commands see)
    pty: bool                   # background processes may run on a pseudo-terminal
    stdin: bool                 # a background process can be written to


class Job(Protocol):
    """A background process. `read` and `poll` never block."""

    pid: int | None
    stdin: str | None           # "pty", "pipe" or None (no input channel)
    interval: float             # how often the monitor reads it when it has no descriptor

    def fileno(self) -> int | None: ...

    def read(self) -> bytes | None:
        """Output that arrived since the last read (b"" when none); None once it is all read."""
        ...

    def poll(self) -> int | None: ...

    def kill(self, grace: float) -> bool:
        """End the process tree; True when it is proven gone."""
        ...

    def write(self, data: bytes) -> int: ...

    def close_stdin(self) -> None: ...

    def release(self) -> None: ...


class Backend(Protocol):
    name: str
    caps: Capabilities
    scratch: str                # a writable directory inside the environment (snapshots, job files)
    home: str                   # where `~` and a relative default cwd point inside the environment

    def run(self, script: str, *, cwd: str, timeout: Seconds, stop: Callable[[], bool],
            stdin: bytes | None = None) -> Finished:
        """Run a bash script to its end or the deadline; stdout and stderr merged."""
        ...

    def start(self, script: str, *, cwd: str, pty: bool) -> Job: ...

    def put(self, data: bytes, path: SandboxFile) -> None:
        """Write *data* to the absolute *path* inside the environment, byte for byte (parents made)."""
        ...

    def fetch(self, path: SandboxFile, max_bytes: ByteCount) -> bytes:
        """The bytes of the regular file at the absolute *path* inside the environment. Raises
        `FileFetchError` when it is missing, not a file, unreadable or longer than *max_bytes*."""
        ...

    def close(self) -> None:
        """Tear down what this backend started (a kept container is left running)."""
        ...


_POLL_TIMEOUT = 30.0


def scratch_dir() -> str:
    """A directory of one environment's own inside a remote backend (snapshots, job files, run
    records): `Environment` makes it when the backend is created and removes it on close."""
    return f"/tmp/hermes-{uuid.uuid4().hex[:12]}"


Exec = Callable[[str, Seconds, Callable[[], bool], bytes | None], Finished]


def run_recorded(call: Exec, scratch: str, script: str, timeout: Seconds, stop: Callable[[], bool],
                 stdin: bytes | None) -> Finished:
    """Run *script* through a client (`call(wrapped, timeout, stop, stdin)`) whose death does not
    reach the far side, and when it was interrupted or timed out end it there over a second call."""
    pidfile = f"{scratch}/run-{uuid.uuid4().hex[:12]}.pid"
    done = call(shell.recorded(script, timeout, pidfile), timeout, stop, stdin)
    if done.interrupted or done.timed_out:
        call(shell.stop_recorded(pidfile), units.seconds(_POLL_TIMEOUT), lambda: False, None)
    return done


class FileJob:
    """A background process inside a remote environment, observed through files it writes."""

    stdin = None
    interval = 2.0

    def __init__(self, backend: Backend, script: str, cwd: str) -> None:
        self._backend, self._offset, self._code, self._eof, self._misses = backend, 0, None, False, 0
        base = f"{backend.scratch}/hermes_bg_{uuid.uuid4().hex[:12]}"
        self._log, self._pidf, self._exitf = base + ".log", base + ".pid", base + ".exit"
        body = f"bash -c {shlex.quote(script)} > {self._log} 2>&1; echo $? > {self._exitf}"
        launch = (f"mkdir -p {shlex.quote(backend.scratch)}; : > {self._log}; "
                  f"if command -v setsid >/dev/null 2>&1; then nohup setsid bash -c {shlex.quote(body)} "
                  f">/dev/null 2>&1 & else nohup bash -c {shlex.quote(body)} >/dev/null 2>&1 & fi; "
                  f"echo $! > {self._pidf}; cat {self._pidf}")
        done = backend.run(launch, cwd=cwd, timeout=units.seconds(_POLL_TIMEOUT), stop=lambda: False)
        text = done.output.decode("utf-8", "replace").strip()
        if done.returncode != 0 or not text.splitlines() or not text.splitlines()[-1].isdigit():
            raise BackendError(f"could not start the process: {text[-500:] or done.returncode}")
        self.pid: int | None = int(text.splitlines()[-1])

    def fileno(self) -> int | None:
        return None

    def read(self) -> bytes | None:
        if self._eof:
            return None
        # The exit status is read before the log: once it exists the log is whole, so no output
        # written between the two reads is lost.
        sep = b"\0HERMES-LOG:"
        done = self._backend.run(f"cat {self._exitf} 2>/dev/null; printf '\\0HERMES-LOG:'; "
                                 f"tail -c +{self._offset + 1} {self._log} 2>/dev/null", cwd="/",
                                 timeout=units.seconds(_POLL_TIMEOUT), stop=lambda: False)
        status, found, out = done.output.partition(sep)
        if not found:
            self._misses += 1
            if self._misses >= 3:
                raise BackendError("the environment no longer answers")
            return b""
        self._misses = 0
        self._offset += len(out)
        if status.strip().lstrip(b"-").isdigit():
            self._code = int(status.strip())
            if not out:
                self._eof = True
        return out

    def poll(self) -> int | None:
        return self._code

    def kill(self, grace: float) -> bool:
        pid = self.pid
        script = (f"kill -TERM -- -{pid} 2>/dev/null || kill -TERM {pid} 2>/dev/null; sleep {max(0.0, grace):.1f}; "
                  f"kill -KILL -- -{pid} 2>/dev/null; kill -KILL {pid} 2>/dev/null; sleep 0.2; "
                  f"kill -0 {pid} 2>/dev/null && echo alive || echo gone")
        done = self._backend.run(script, cwd="/", timeout=units.seconds(_POLL_TIMEOUT + grace), stop=lambda: False)
        return done.output.decode("utf-8", "replace").strip().endswith("gone")

    def write(self, data: bytes) -> int:
        raise BrokenPipeError("no stdin on a remote backend")

    def close_stdin(self) -> None:
        raise BrokenPipeError("no stdin on a remote backend")

    def release(self) -> None:
        pass


def sdk(packages: object, extra: str, module: str) -> object:
    """Import an optional SDK through the package provisioner (installing it when allowed). Raises
    `BackendMissing` when it cannot be had."""
    import importlib

    available = getattr(packages, "available", None)
    ensure = getattr(packages, "ensure", None)
    if callable(available) and not available(extra) and callable(ensure):
        try:
            ensure(extra)
        except Exception as exc:
            raise BackendMissing(f"{module} is not installed and could not be installed: {exc}") from exc
    try:
        return importlib.import_module(module)
    except ImportError as exc:
        raise BackendMissing(f"No module named '{module}'") from exc


def blocking(call: Callable[[], tuple[bytes, int]], timeout: Seconds, stop: Callable[[], bool]) -> Finished:
    """Run an SDK call that cannot be interrupted on a worker, answering at the deadline or *stop*
    (the remote command ends itself at its own deadline, see `_shell.under_deadline`)."""
    import threading

    box: dict[str, Any] = {}

    def work() -> None:
        try:
            box["value"] = call()
        except Exception as exc:
            box["error"] = exc

    worker = threading.Thread(target=work, name="hermes-sdk-exec", daemon=True)
    worker.start()
    until = time.monotonic() + timeout
    while worker.is_alive():
        if stop():
            return Finished(b"", b"", 130, interrupted=True)
        if time.monotonic() >= until:
            return Finished(b"", b"", 124, timed_out=True)
        worker.join(0.1)
    if "error" in box:
        raise BackendError(str(box["error"]))
    output, code = box["value"]
    return Finished(output, b"", code, timed_out=code == 124)


_FILE_TIMEOUT = 300.0


def put_through(backend: Backend, data: bytes, path: SandboxFile) -> None:
    """`Backend.put` over the command channel: base64 on standard input, written beside the target
    and renamed over it."""
    import base64

    q, part = shlex.quote(path), shlex.quote(f"{path}.hermes-{uuid.uuid4().hex[:8]}")
    script = f'mkdir -p -- "$(dirname -- {q})" && base64 -d > {part} && mv -f -- {part} {q}'
    done = backend.run(script, cwd="/", timeout=units.seconds(_FILE_TIMEOUT), stop=lambda: False,
                       stdin=base64.b64encode(data))
    if done.returncode != 0:
        backend.run(f"rm -f -- {part}", cwd="/", timeout=units.seconds(_POLL_TIMEOUT), stop=lambda: False)
        raise BackendError(f"could not write {path!r}: {done.output.decode('utf-8', 'replace').strip()[-300:]}")


def fetch_through(backend: Backend, path: SandboxFile, max_bytes: ByteCount) -> bytes:
    """`Backend.fetch` over the command channel: base64 between two markers, read at most one byte
    past *max_bytes* inside the environment (so /dev/zero cannot flood the host), as `main` does."""
    import base64
    import binascii

    q, mark = shlex.quote(path), f"__HERMES_FETCH_{uuid.uuid4().hex[:12]}__"
    done = backend.run(f"[ -f {q} ] && [ -r {q} ] || exit 3; echo {mark}; head -c {max_bytes + 1} < {q} | base64; "
                       f"echo {mark}", cwd="/", timeout=units.seconds(_FILE_TIMEOUT), stop=lambda: False)
    text = done.output.decode("ascii", "replace")
    first, last = text.find(mark), text.rfind(mark)
    if done.returncode != 0 or first == -1 or last <= first:
        raise FileFetchError(f"could not read {path!r} in the sandbox (missing, not a regular file, or unreadable)")
    try:
        data = base64.b64decode("".join(text[first + len(mark):last].split()), validate=True)
    except (ValueError, binascii.Error) as exc:
        raise FileFetchError(f"transfer of {path!r} was corrupted in transit: {exc}") from exc
    if len(data) > max_bytes:
        raise FileFetchError(f"{path!r} exceeds the {max_bytes // (1024 * 1024)} MB delivery limit")
    return data
