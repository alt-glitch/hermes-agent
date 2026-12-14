"""What every backend is: a place where bash scripts run (`Backend`), what that place can do
(`Capabilities`), and a background process started there (`Job`). Plus `FileJob`, the background
process of any backend without a local handle: started under `nohup` with its output, pid and exit
status in files inside the environment, read back through `Backend.run`."""

import contextlib
import importlib
import shlex
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from types import ModuleType
from typing import Any, Final, Protocol, runtime_checkable

from hermes.core.units import Seconds
from hermes.tools.exec.spawn import Finished, Tree
from hermes.tools.registry.types import Provisioner
from pm import InstallError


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


@dataclass(frozen=True, slots=True)
class Capabilities:
    isolated: bool              # cannot read or write the host's files or signal its processes
    host_files: bool            # paths mean the same as on the host (the file tools see what commands see)
    pty: bool                   # background processes may run on a pseudo-terminal
    stdin: bool                 # a background process can be written to


@dataclass(frozen=True, slots=True)
class ExitUnseen:
    """A job's process ended where nobody could collect its exit status (it was reattached after the program that
    started it died, so it is not this program's child)."""


EXIT_UNSEEN: Final = ExitUnseen()


class Job(Protocol):
    """A background process. `read` and `poll` never block."""

    pid: int | None
    stdin: str | None           # "pty", "pipe" or None (no input channel)
    interval: float             # how often the monitor reads it when it has no descriptor

    @property
    def tree(self) -> Tree | None:
        """The process tree on this host, for a job whose processes run here (what a later program needs to find
        and end it again); None for one inside a sandbox."""
        ...

    def fileno(self) -> int | None: ...

    def read(self) -> bytes | None:
        """Output that arrived since the last read (b"" when none); None once it is all read."""
        ...

    def poll(self) -> int | ExitUnseen | None:
        """The exit status once it has ended (`EXIT_UNSEEN` when it ended but the status cannot be had); None while
        it runs."""
        ...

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

    def run(self, script: str, *, cwd: str, timeout: float, stop: Callable[[], bool],
            stdin: bytes | None = None) -> Finished:
        """Run a bash script to its end or the deadline; stdout and stderr merged."""
        ...

    def start(self, script: str, *, cwd: str, pty: bool) -> Job: ...

    def close(self) -> None:
        """Tear down what this backend started (a kept container is left running)."""
        ...


@dataclass(frozen=True, slots=True)
class Yielded:
    """A foreground command handed to the background while it ran: its job and what it printed so far."""

    job: Job
    output: bytes


@runtime_checkable
class Yielding(Protocol):
    """A backend whose foreground command can be handed to the background without being stopped (a live process on
    this host: `main` yields only on its local backend, 463292351f)."""

    def run_or_yield(self, script: str, place: Path, timeout: Seconds, *, stop: Callable[[], bool],
                     hand_off: Callable[[], bool]) -> Finished | Yielded:
        """`Backend.run` in the host directory *place*, except that once *hand_off* answers True while the command
        runs, it is returned running."""
        ...


_POLL_TIMEOUT = 30.0


class FileJob:
    """A background process inside a remote environment, observed through files it writes."""

    stdin = None
    interval = 2.0
    tree = None

    def __init__(self, backend: Backend, script: str, cwd: str) -> None:
        self._backend, self._offset, self._eof, self._misses = backend, 0, False, 0
        self._code: int | ExitUnseen | None = None
        base = shlex.quote(f"{backend.scratch}/hermes_bg_{uuid.uuid4().hex}")
        self._log, self._pidf, self._exitf = base + ".log", base + ".pid", base + ".exit"
        body = f"bash -c {shlex.quote(script)} > {self._log} 2>&1; echo $? > {self._exitf}"
        launch = (f"umask 077; mkdir -p {shlex.quote(backend.scratch)} && : > {self._log} || exit 1; "
                  f"if command -v setsid >/dev/null 2>&1; then nohup setsid bash -c {shlex.quote(body)} "
                  f">/dev/null 2>&1 & else nohup bash -c {shlex.quote(body)} >/dev/null 2>&1 & fi; "
                  f"echo $! > {self._pidf}; cat {self._pidf}")
        done = backend.run(launch, cwd=cwd, timeout=_POLL_TIMEOUT, stop=lambda: False)
        text = done.output.decode("utf-8", "replace").strip()
        if done.returncode != 0 or not text.splitlines() or not text.splitlines()[-1].isdigit():
            raise BackendError(f"could not start the process: {text[-500:] or done.returncode}")
        self.pid: int | None = int(text.splitlines()[-1])

    def fileno(self) -> int | None:
        return None

    def read(self) -> bytes | None:
        """What the job printed since the last read. Whether its process lives is asked first, then its exit file
        read: the wrapper writes that file before it exits, so a process found gone with no file was killed (its
        environment stopped or restarted, an OOM kill) and its exit status is unknown, never exit 1 or "running"."""
        if self._eof:
            return None
        sep, alive = b"\0HERMES-EXIT:", b"\0HERMES-ALIVE:"
        done = self._backend.run(f"if kill -0 {self.pid} 2>/dev/null; then a=1; else a=0; fi; "
                                 f"tail -c +{self._offset + 1} {self._log} 2>/dev/null; printf '\\0HERMES-EXIT:'; "
                                 f"cat {self._exitf} 2>/dev/null; printf '\\0HERMES-ALIVE:%s' \"$a\"",
                                 cwd="/", timeout=_POLL_TIMEOUT, stop=lambda: False)
        out, found, rest = done.output.rpartition(sep)
        status, marked, living = rest.partition(alive)
        if not found or not marked:
            self._misses += 1
            if self._misses >= 3:
                raise BackendError("the environment no longer answers")
            return b""
        self._misses = 0
        self._offset += len(out)
        if status.strip().lstrip(b"-").isdigit():
            self._code = int(status.strip())
        elif living.strip() == b"0":
            self._code = EXIT_UNSEEN
        if self._code is not None and not out:
            self._eof = True
        return out

    def poll(self) -> int | ExitUnseen | None:
        return self._code

    def kill(self, grace: float) -> bool:
        pid = self.pid
        script = (f"kill -TERM -- -{pid} 2>/dev/null || kill -TERM {pid} 2>/dev/null; sleep {max(0.0, grace):.1f}; "
                  f"kill -KILL -- -{pid} 2>/dev/null; kill -KILL {pid} 2>/dev/null; sleep 0.2; "
                  f"kill -0 {pid} 2>/dev/null && echo alive || echo gone")
        done = self._backend.run(script, cwd="/", timeout=_POLL_TIMEOUT + grace, stop=lambda: False)
        return done.output.decode("utf-8", "replace").strip().endswith("gone")

    def write(self, data: bytes) -> int:
        raise BrokenPipeError("no stdin on a remote backend")

    def close_stdin(self) -> None:
        raise BrokenPipeError("no stdin on a remote backend")

    def release(self) -> None:
        with contextlib.suppress(BackendError, OSError):
            self._backend.run(f"rm -f {self._pidf} {self._log} {self._exitf}", cwd="/",
                              timeout=_POLL_TIMEOUT, stop=lambda: False)


def sdk(packages: Provisioner, extra: str, module: str) -> ModuleType:
    """Import an optional SDK, installing its extra through the package provisioner first when it does
    not import (`main`'s `ensure_lazy_dep`). Raises `BackendMissing` when it cannot be had."""
    try:
        return importlib.import_module(module)
    except ImportError:
        pass
    try:
        packages.ensure(extra)
    except (InstallError, OSError) as exc:
        raise BackendMissing(f"{module} is not installed and could not be installed: {exc}") from exc
    try:
        return importlib.import_module(module)
    except ImportError as exc:
        raise BackendMissing(f"No module named '{module}'") from exc


def with_input(script: str, stdin: bytes | None, run: Callable[[str], tuple[bytes, int]],
               upload: Callable[[str, bytes], None], stop: Callable[[], bool]) -> tuple[bytes, int]:
    """One-shot SDK shells without a pipe. Open the staged bytes, remove the private directory
    before running the script, and clean up on a failed upload or interrupted launch as well."""
    if stop():
        return b"", 130
    if stdin is None:
        return run(script)
    directory = f"/tmp/hermes-stdin-{uuid.uuid4().hex}"
    path = f"{directory}/input"
    if run(f"umask 077 && mkdir -m 700 -- {directory}")[1]:
        raise BackendError("Could not create a private input directory in the sandbox.")
    cleanup = True
    try:
        upload(path, stdin)
        if stop():
            return b"", 130
        result = run(f"exec < {path} && rm -- {path} && rmdir -- {directory} || exit 126\n{script}")
        cleanup = result[1] != 0
        return result
    finally:
        if cleanup:
            with contextlib.suppress(Exception):
                run(f"rm -f -- {path} && rmdir -- {directory} 2>/dev/null || true")


def blocking(call: Callable[[], tuple[bytes, int]], timeout: float, stop: Callable[[], bool]) -> Finished:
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
