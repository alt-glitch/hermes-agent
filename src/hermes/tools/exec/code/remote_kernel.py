"""A Python session inside the terminal's own environment.

The backend owns process groups. The interpreter exchanges one cell and its tool
calls through a private directory. Only startup can fall back to a foreground
script. An unanswered cell may already have changed the workspace.
"""

import contextlib
import json
import secrets
import shlex
import time
from collections.abc import Callable
from dataclasses import dataclass

from hermes.core.json import JsonObject, NotJson, parse_object
from hermes.core.units import Seconds
from hermes.tools.exec.backends import Backend, BackendError, Job
from hermes.tools.exec.code import remote, runner
from hermes.tools.exec.code.capacity import Capacity, Limits, Owner
from hermes.tools.exec.code.kernel import Settled

_POLL_S = 0.1
_TRANSPORT = (BackendError, OSError)


@dataclass(frozen=True, slots=True)
class Spec:
    cwd: str
    tools: frozenset[str]
    idle: Seconds
    functions: str | None = None       # code mode: the generated tool functions (`runner.program_module`)


@dataclass(slots=True)
class Kernel:
    backend: Backend
    spec: Spec
    directory: str
    job: Job
    pid: int
    count: int = 0

    @classmethod
    def start(cls, backend: Backend, spec: Spec, cancelled: Callable[[], bool]) -> Kernel:
        directory = remote.private_directory(backend)
        root = shlex.quote(directory)
        job = None
        try:
            library = runner.tools_module(spec.tools, "files") if spec.functions is None else \
                runner.program_module(spec.functions, "files")
            remote.ship(backend, f"{directory}/hermes_tools.py", library)
            remote.ship(backend, f"{directory}/kernel.py", runner.REMOTE_KERNEL)
            launch = (f"umask 077 && cd {shlex.quote(spec.cwd)} && exec python3 -Bu {root}/kernel.py "
                      f"{spec.idle} </dev/null >/dev/null 2>&1")
            job = backend.start(launch, cwd=spec.cwd, pty=False)
            ready = backend.run(f"for ((i=0;i<50;i++)); do if test -s {root}/ready; then "
                                f"cat {root}/ready; exit; fi; sleep 0.1; done; exit 1",
                                cwd="/", timeout=10, stop=cancelled)
            pid = ready.output.strip()
            if ready.returncode or not pid.isdigit() or len(pid) > 10 or int(pid) <= 0:
                raise BackendError("The remote Python session did not start.")
            return cls(backend, spec, directory, job, int(pid))
        except (*_TRANSPORT, NotImplementedError):
            if job is not None:
                _stop(job)
            remote.cleanup(backend, directory)
            raise

    def alive(self) -> bool:
        check = self.backend.run(f"test -s {shlex.quote(self.directory)}/ready && kill -0 {self.pid} 2>/dev/null",
                                 cwd="/", timeout=10, stop=lambda: False)
        return check.returncode == 0

    def close(self) -> None:
        try:
            _stop(self.job)
        finally:
            remote.cleanup(self.backend, self.directory)

    def run(self, code: str, timeout: Seconds, cancelled: Callable[[], bool],
            dispatch: Callable[[str, object], str]) -> Settled:
        if cancelled():
            return Settled("interrupted")
        self.count += 1
        rpc, token = "rpc_" + secrets.token_hex(16), secrets.token_urlsafe(32)
        deadline = time.monotonic() + timeout
        remote.ship(self.backend, f"{self.directory}/cell", json.dumps({"code": code, "rpc": rpc, "token": token}))
        root = shlex.quote(self.directory)
        endpoint = f"{self.directory}/{rpc}"
        poll = (f"if test -f {root}/done; then printf 'done '; cat {root}/done; rm -f {root}/done; "
                f"elif ! kill -0 {self.pid} 2>/dev/null; then exit 1; "
                f"else {remote.next_request(endpoint)}; fi")
        while True:
            if cancelled():
                return Settled("interrupted")
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return Settled("timeout")
            event = self.backend.run(poll, cwd="/", timeout=min(remaining, 15), stop=cancelled)
            if event.interrupted or cancelled():
                return Settled("interrupted")
            if event.timed_out or time.monotonic() > deadline:
                return Settled("timeout")
            if event.returncode:
                return Settled("error")
            if event.output.startswith(b"done "):
                return _result(event.output[5:])
            if event.output:
                remote.answer_request(self.backend, endpoint, token, event.output, dispatch)
            else:
                time.sleep(min(remaining, _POLL_S))


def _stop(job: Job) -> None:
    with contextlib.suppress(*_TRANSPORT):
        job.read()  # refresh the exit status of a detached job
        if job.poll() is None:
            job.kill(0.1)
    job.release()


def _result(raw: bytes) -> Settled:
    try:
        payload = parse_object(raw)
    except NotJson:
        return Settled("error")
    if payload.get("status") not in ("ok", "exit", "error"):
        return Settled("error")
    return Settled("success", payload)


_CAPACITY = Capacity[Kernel]()


@dataclass(slots=True)
class Session:
    """One owner and one terminal. A different tool grant requires a fresh set of stubs."""

    backend: Backend
    owner: Owner[Kernel]

    def close(self) -> None:
        self.owner.close()

    def execute(
        self, spec: Spec, code: str, *, limits: Limits, timeout: Seconds, reset: bool,
        cancelled: Callable[[], bool], dispatch: Callable[[str, object], str],
    ) -> tuple[Settled, JsonObject] | None:
        with _CAPACITY.attach(self.owner, limits):
            meta: JsonObject = {"remote": True, "reused": False}
            if self.owner.current is not None:
                if reset or self.owner.current.spec != spec:
                    meta["state_reset"] = True
                    self.owner.discard()
                elif not self.owner.current.alive():
                    self.owner.lost = True
                    self.owner.discard()
                else:
                    meta["reused"] = True
            if self.owner.current is None:
                try:
                    self.owner.current = Kernel.start(self.backend, spec, cancelled)
                except (*_TRANSPORT, NotImplementedError):
                    return None
            if self.owner.lost:
                meta.update(state_lost=True, note="The previous remote Python session ended. Starting fresh.")
                self.owner.lost = False
            kernel = self.owner.current
            try:
                settled = kernel.run(code, timeout, cancelled, dispatch)
            except _TRANSPORT as exc:
                settled = Settled("error", stderr=str(exc))
            meta["execution_count"] = kernel.count
            if settled.status != "success" or settled.payload.get("status") == "exit":
                meta["ended"] = True
                if settled.status != "success":
                    meta["state_lost"] = True
                self.owner.discard()
            return settled, meta
