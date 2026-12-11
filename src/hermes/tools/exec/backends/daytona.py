"""daytona: a Daytona sandbox named `hermes-<task>` through the SDK (the `daytona` extra). A
persistent sandbox is stopped on close and started again by name next time; otherwise deleted."""
from __future__ import annotations

import math
import shlex
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from hermes.tools.exec import _shell, _spawn
from hermes.tools.exec.backends._base import (
    BackendError,
    Capabilities,
    FileJob,
    blocking,
    fetch_through,
    scratch_dir,
    sdk,
)

if TYPE_CHECKING:
    from hermes.tools.exec._environment import Setup
    from hermes.tools.exec.policy import TerminalPolicy

CAPS = Capabilities(isolated=True, host_files=False, pty=False, stdin=False)


class Daytona:
    name = "daytona"
    caps = CAPS

    def __init__(self, sandbox: Any, persistent: bool, home: str) -> None:
        self._sandbox, self._persistent, self.home, self.scratch = sandbox, persistent, home, scratch_dir()

    def run(self, script: str, *, cwd: str, timeout: float, stop: Callable[[], bool],
            stdin: bytes | None = None) -> _spawn.Finished:
        if stdin is not None:
            raise BackendError(f"the {self.name} backend takes no standard input")

        def call() -> tuple[bytes, int]:
            done = self._sandbox.process.exec("bash -c " + shlex.quote(_shell.merged(script, timeout)),
                                              timeout=int(timeout) + 10)
            return str(done.result or "").encode(), int(done.exit_code)
        return blocking(call, timeout + 15, stop)

    def start(self, script: str, *, cwd: str, pty: bool) -> FileJob:
        return FileJob(self, script, cwd)

    def put(self, data: bytes, path: str) -> None:
        parent = path.rsplit("/", 1)[0] or "/"
        self._sandbox.process.exec(f"mkdir -p -- {shlex.quote(parent)}")
        self._sandbox.fs.upload_file(data, path)

    def fetch(self, path: str, max_bytes: int) -> bytes:
        return fetch_through(self, path, max_bytes)

    def close(self) -> None:
        if self._persistent:
            self._sandbox.stop()
        else:
            self._sandbox.delete()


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
    return Daytona(sandbox, policy.container_persistent, home if home.startswith("/") else "/root")
