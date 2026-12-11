"""vercel_sandbox: a Vercel Sandbox through the SDK (the `vercel` extra), authenticated by
`VERCEL_TOKEN` + `VERCEL_PROJECT_ID` + `VERCEL_TEAM_ID` (or `VERCEL_OIDC_TOKEN` for local trials). A
persistent sandbox is snapshotted on close and its id kept in `vercel_sandbox_snapshots.json`."""
from __future__ import annotations

from collections.abc import Callable
from datetime import timedelta
from typing import TYPE_CHECKING, Any

from hermes.core import fs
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
from hermes.tools.exec.policy import BACKENDS

if TYPE_CHECKING:
    from hermes.tools.exec._environment import Setup
    from hermes.tools.exec.policy import TerminalPolicy

CAPS = Capabilities(isolated=True, host_files=False, pty=False, stdin=False)
DEFAULT_CWD = "/vercel/sandbox"


class Vercel:
    name = "vercel_sandbox"
    caps = CAPS

    def __init__(self, sandbox: Any, workspace: str, keep: Callable[[str], None] | None) -> None:
        self._sandbox, self._workspace, self._keep, self.scratch = sandbox, workspace, keep, scratch_dir()
        self.home = workspace

    def run(self, script: str, *, cwd: str, timeout: float, stop: Callable[[], bool],
            stdin: bytes | None = None) -> _spawn.Finished:
        if stdin is not None:
            raise BackendError(f"the {self.name} backend takes no standard input")

        def call() -> tuple[bytes, int]:
            done = self._sandbox.run_command("bash", ["-c", _shell.merged(script, timeout)], cwd=self._workspace)
            output = done.output() if callable(getattr(done, "output", None)) else done
            text = output.decode("utf-8", "replace") if isinstance(output, bytes) else str(output or "")
            return text.encode(), int(getattr(done, "exit_code", 1))
        return blocking(call, timeout + 15, stop)

    def start(self, script: str, *, cwd: str, pty: bool) -> FileJob:
        return FileJob(self, script, cwd)

    def put(self, data: bytes, path: str) -> None:
        self._sandbox.write_files([{"path": path, "content": data}])

    def fetch(self, path: str, max_bytes: int) -> bytes:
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
            self._sandbox.stop()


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

    def keep(snapshot_id: str) -> None:
        fs.update_json(store, lambda data: {**(data if isinstance(data, dict) else {}), task: snapshot_id},
                       default=dict)
    return Vercel(sandbox, workspace, keep if policy.container_persistent else None)
