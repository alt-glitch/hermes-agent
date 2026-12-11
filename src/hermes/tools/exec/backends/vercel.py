"""vercel_sandbox: a Vercel Sandbox through the SDK (the `vercel` extra), authenticated by
`VERCEL_TOKEN` + `VERCEL_PROJECT_ID` + `VERCEL_TEAM_ID` (or `VERCEL_OIDC_TOKEN` for local trials). A
persistent sandbox is snapshotted on close and its id kept in `vercel_sandbox_snapshots.json`."""
from __future__ import annotations

import contextlib
import shlex
import uuid
from collections.abc import Callable
from datetime import timedelta
from typing import TYPE_CHECKING, Any

from hermes.core import fs
from hermes.core.units import ByteCount
from hermes.tools.exec import _shell, _spawn
from hermes.tools.exec.backends._base import (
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
from hermes.tools.exec.policy import BACKENDS

if TYPE_CHECKING:
    from hermes.tools.exec._environment import Setup
    from hermes.tools.exec.policy import TerminalPolicy

CAPS = Capabilities(isolated=True, host_files=False, pty=False, stdin=False)
DEFAULT_CWD = "/vercel/sandbox"


class Vercel:
    name = "vercel_sandbox"
    caps = CAPS

    def __init__(self, sandbox: Any, workspace: str, keep: Callable[[str], None] | None, home: str = "") -> None:
        self._sandbox, self._workspace, self._keep, self.scratch = sandbox, workspace, keep, scratch_dir()
        self.home = home or workspace

    def run(self, script: str, *, cwd: str, timeout: float, stop: Callable[[], bool],
            stdin: bytes | None = None) -> _spawn.Finished:
        return run_recorded(self._client, self.scratch, script, timeout, stop, stdin)

    def _client(self, wrapped: str, timeout: float, stop: Callable[[], bool], stdin: bytes | None) -> _spawn.Finished:
        def call() -> tuple[bytes, int]:
            command = wrapped
            if stdin is not None:           # the SDK's run_command takes no input: staged as an owner-only file
                staged = f"{self.scratch}/stdin-{uuid.uuid4().hex[:12]}"
                self._sandbox.write_files([{"path": staged, "content": stdin, "mode": 0o600}])
                command = f"exec 0< {shlex.quote(staged)}; rm -f {shlex.quote(staged)}\n{wrapped}"
            done = self._sandbox.run_command("bash", ["-c", _shell.both(command)], cwd=self._workspace)
            output = done.output() if callable(getattr(done, "output", None)) else done
            text = output.decode("utf-8", "replace") if isinstance(output, bytes) else str(output or "")
            return text.encode(), int(getattr(done, "exit_code", 1))
        return blocking(call, timeout + 15, stop)

    def start(self, script: str, *, cwd: str, pty: bool) -> FileJob:
        return FileJob(self, script, cwd)

    def put(self, data: bytes, path: SandboxFile) -> None:
        self._sandbox.write_files([{"path": path, "content": data}])

    def fetch(self, path: SandboxFile, max_bytes: ByteCount) -> bytes:
        return fetch_through(self, path, max_bytes)

    def close(self) -> None:
        try:
            if self._keep is not None:
                snap = self._sandbox.snapshot()
                ident = next((getattr(snap, k, None) for k in ("snapshot_id", "snapshotId", "id")
                              if getattr(snap, k, None)), None)
                if ident:
                    self._keep(str(ident))
        finally:
            try:
                self._sandbox.stop(blocking=True, timeout=timedelta(seconds=15),
                                   poll_interval=timedelta(milliseconds=500))
            except TypeError:               # an SDK whose stop() takes no arguments
                self._sandbox.stop()
            with contextlib.suppress(Exception):
                self._sandbox.client.close()


def create(policy: TerminalPolicy, setup: Setup) -> Vercel:
    if reason := BACKENDS["vercel_sandbox"].check(policy, setup.secrets, setup.packages, setup.which):
        raise BackendError(reason)
    module: Any = sdk(setup.packages, "vercel", "vercel.sandbox")
    creds = {k: setup.secrets[e] for k, e in (("token", "VERCEL_TOKEN"), ("project_id", "VERCEL_PROJECT_ID"),
                                              ("team_id", "VERCEL_TEAM_ID")) if setup.secrets.get(e)}
    kwargs: dict[str, Any] = {**creds, "timeout": timedelta(seconds=max(policy.timeout, 300)),
                              "resources": module.Resources(vcpus=max(1, min(32, int(policy.container_cpu))))}
    store, task = setup.home / "vercel_sandbox_snapshots.json", "default" if policy.container_persistent \
        else setup.conversation
    saved = fs.read_json(store)
    snapshot = saved.get(task) if isinstance(saved, dict) and policy.container_persistent else None
    if isinstance(snapshot, str):
        sandbox = module.Sandbox.create(**kwargs, source={"type": "snapshot", "snapshot_id": snapshot})
    elif policy.vercel_runtime:
        sandbox = module.Sandbox.create(**kwargs, runtime=policy.vercel_runtime)
    else:
        sandbox = module.Sandbox.create(**kwargs, image=policy.vercel_image)
    cwd = getattr(sandbox, "cwd", None) or getattr(getattr(sandbox, "sandbox", None), "cwd", None) or DEFAULT_CWD
    workspace = cwd if isinstance(cwd, str) and cwd.startswith("/") else DEFAULT_CWD
    try:                                    # where `~` points: the sandbox user's home, else the workspace
        probe = sandbox.run_command("sh", ["-lc", 'printf %s "$HOME"'], cwd=workspace)
        found = probe.output() if callable(getattr(probe, "output", None)) else ""
        home = found.strip() if isinstance(found, str) and found.strip().startswith("/") else workspace
    except Exception:
        home = workspace

    def keep(snapshot_id: str) -> None:
        fs.update_json(store, lambda data: {**(data if isinstance(data, dict) else {}), task: snapshot_id},
                       default=dict)
    return Vercel(sandbox, workspace, keep if policy.container_persistent else None, home)
