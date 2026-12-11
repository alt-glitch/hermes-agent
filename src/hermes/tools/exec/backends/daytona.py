"""daytona: a Daytona sandbox named `hermes-<task>` through the SDK (the `daytona` extra). A
persistent sandbox is stopped on close and started again by name next time; otherwise deleted."""

import math
import shlex
import uuid
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from hermes.core import units
from hermes.core.units import ByteCount, Seconds
from hermes.tools.exec import shell, spawn
from hermes.tools.exec.backends.contract import (
    BackendError,
    Capabilities,
    FileJob,
    SandboxFile,
    blocking,
    fetch_through,
    run_recorded,
    scratch_dir,
    sdk,
)

if TYPE_CHECKING:
    from hermes.tools.exec.environment import Setup
    from hermes.tools.exec.policy import TerminalPolicy

CAPS = Capabilities(isolated=True, host_files=False, pty=False, stdin=False)


class Daytona:
    name = "daytona"
    caps = CAPS

    def __init__(self, client: Any, sandbox: Any, persistent: bool, home: str, stopped: tuple[Any, ...] = ()) -> None:
        self._client_api, self._stopped = client, stopped
        self._sandbox, self._persistent, self.home, self.scratch = sandbox, persistent, home, scratch_dir()

    def run(self, script: str, *, cwd: str, timeout: Seconds, stop: Callable[[], bool],
            stdin: bytes | None = None) -> spawn.Finished:
        return run_recorded(self._client, self.scratch, script, timeout, stop, stdin)

    def _client(self, wrapped: str, timeout: Seconds, stop: Callable[[], bool], stdin: bytes | None) -> spawn.Finished:
        def call() -> tuple[bytes, int]:
            self._sandbox.refresh_data()
            if self._sandbox.state in self._stopped:
                self._sandbox.start()
            command = wrapped
            if stdin is not None:           # the SDK's exec takes no input: staged as an owner-only file
                staged = f"{self.scratch}/stdin-{uuid.uuid4().hex[:12]}"
                self._sandbox.fs.upload_file(stdin, staged)
                self._sandbox.fs.set_file_permissions(staged, mode="600")
                command = f"exec 0< {shlex.quote(staged)}; rm -f {shlex.quote(staged)}\n{wrapped}"
            done = self._sandbox.process.exec("bash -c " + shlex.quote(shell.both(command)),
                                              timeout=int(timeout) + 10)
            return str(done.result or "").encode(), int(done.exit_code)
        return blocking(call, units.seconds(timeout + 15), stop)

    def start(self, script: str, *, cwd: str, pty: bool) -> FileJob:
        return FileJob(self, script, cwd)

    def put(self, data: bytes, path: SandboxFile) -> None:
        parent = path.rsplit("/", 1)[0] or "/"
        self._sandbox.process.exec(f"mkdir -p -- {shlex.quote(parent)}")
        self._sandbox.fs.upload_file(data, path)

    def fetch(self, path: SandboxFile, max_bytes: ByteCount) -> bytes:
        return fetch_through(self, path, max_bytes)

    def close(self) -> None:
        if self._persistent:
            self._sandbox.stop()
        else:
            self._client_api.delete(self._sandbox)


def create(policy: TerminalPolicy, setup: Setup) -> Daytona:
    key = (setup.secrets.get("DAYTONA_API_KEY") or "").strip()
    if not key:
        raise BackendError("the 'daytona' backend is missing its API key or SDK")
    daytona: Any = sdk(setup.packages, "daytona", "daytona")
    client = daytona.Daytona(daytona.DaytonaConfig(api_key=key))
    task = "default" if policy.container_persistent else setup.conversation
    name, sandbox = f"hermes-{task}", None
    if policy.container_persistent:
        try:
            sandbox = client.get(name)
            sandbox.start()
        except Exception:
            sandbox = None
    if sandbox is None:
        resources = daytona.Resources(cpu=max(1, int(policy.container_cpu)),
                                      memory=max(1, math.ceil(policy.container_memory / 1024)),
                                      disk=min(10, max(1, math.ceil(policy.container_disk / 1024))))
        sandbox = client.create(daytona.CreateSandboxFromImageParams(
            image=policy.daytona_image, name=name, labels={"hermes_task_id": task}, auto_stop_interval=0,
            resources=resources))
    home = str(sandbox.process.exec("echo $HOME").result or "").strip()
    return Daytona(client, sandbox, policy.container_persistent, home if home.startswith("/") else "/root",
                   (daytona.SandboxState.STOPPED, daytona.SandboxState.ARCHIVED))
