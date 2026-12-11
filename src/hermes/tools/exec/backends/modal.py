"""modal: a Modal sandbox (`sleep infinity`, app `hermes-agent`), reached directly through the SDK
or through the managed Nous tool gateway. Either way commands run inside the shared wrapper, so
`cd` and exports carry between calls on both routes.

Direct: the `modal` extra through the provisioner, credentials from `MODAL_TOKEN_ID` /
`MODAL_TOKEN_SECRET`; a persistent sandbox's filesystem is snapshotted on close and its image id
kept in `modal_snapshots.json` (key `direct:<task>`). Managed: HTTP to the gateway (`MODAL_GATEWAY_URL`,
else `<scheme>://modal-gateway.<domain>` from `TOOL_GATEWAY_SCHEME` / `TOOL_GATEWAY_DOMAIN`) with the
bearer `TOOL_GATEWAY_USER_TOKEN`."""

import json
import shlex
import time
import urllib.error
import urllib.request
import uuid
from collections.abc import Callable, Mapping
from typing import TYPE_CHECKING, Any

from hermes.core import fs, units
from hermes.core.units import ByteCount, Seconds
from hermes.tools.exec import shell, spawn
from hermes.tools.exec.backends.contract import (
    BackendError,
    Capabilities,
    FileJob,
    SandboxFile,
    blocking,
    fetch_through,
    put_through,
    run_recorded,
    scratch_dir,
    sdk,
)
from hermes.tools.exec.policy import BACKENDS, modal_route

if TYPE_CHECKING:
    from hermes.tools.exec.environment import Setup
    from hermes.tools.exec.policy import TerminalPolicy

CAPS = Capabilities(isolated=True, host_files=False, pty=False, stdin=False)
_FINAL = frozenset({"completed", "failed", "cancelled", "timeout"})
_STDIN_CHUNK = 1024 * 1024


class ModalDirect:
    name = "modal"
    caps = CAPS
    home = "/root"

    def __init__(self, sandbox: Any, *, snapshots: Callable[[str], None] | None) -> None:
        self._sandbox, self._snapshots, self.scratch = sandbox, snapshots, scratch_dir()

    def _client(self, wrapped: str, timeout: Seconds, stop: Callable[[], bool], stdin: bytes | None) -> spawn.Finished:
        def call() -> tuple[bytes, int]:
            proc = self._sandbox.exec("bash", "-c", shell.both(wrapped), timeout=int(timeout) + 10)
            if stdin is not None:           # in drained pieces: the legacy server path holds 2 MB at most
                for at in range(0, len(stdin), _STDIN_CHUNK):
                    proc.stdin.write(stdin[at:at + _STDIN_CHUNK])
                    proc.stdin.drain()
                proc.stdin.write_eof()
                proc.stdin.drain()
            out = proc.stdout.read()
            proc.wait()
            return (out.encode() if isinstance(out, str) else out), int(proc.returncode)
        return blocking(call, units.seconds(timeout + 15), stop)

    def run(self, script: str, *, cwd: str, timeout: Seconds, stop: Callable[[], bool],
            stdin: bytes | None = None) -> spawn.Finished:
        return run_recorded(self._client, self.scratch, script, timeout, stop, stdin)

    def start(self, script: str, *, cwd: str, pty: bool) -> FileJob:
        return FileJob(self, script, cwd)

    def put(self, data: bytes, path: SandboxFile) -> None:
        put_through(self, data, path)

    def fetch(self, path: SandboxFile, max_bytes: ByteCount) -> bytes:
        return fetch_through(self, path, max_bytes)

    def close(self) -> None:
        try:
            if self._snapshots is not None:
                self._snapshots(self._sandbox.snapshot_filesystem(ttl=None).object_id)   # Hermes owns its lifetime
        finally:
            self._sandbox.terminate()


class ModalManaged:
    name = "modal"
    caps = CAPS
    home = "/root"

    def __init__(self, origin: str, token: str, sandbox: str, persistent: bool) -> None:
        self._origin, self._token, self._sandbox, self._persistent = origin, token, sandbox, persistent
        self.scratch = scratch_dir()

    def run(self, script: str, *, cwd: str, timeout: Seconds, stop: Callable[[], bool],
            stdin: bytes | None = None) -> spawn.Finished:
        return run_recorded(lambda wrapped, limit, halt, feed: self._client(wrapped, cwd, limit, halt, feed),
                            self.scratch, script, timeout, stop, stdin)

    def _client(self, wrapped: str, cwd: str, timeout: Seconds, stop: Callable[[], bool],
                stdin: bytes | None) -> spawn.Finished:
        exec_id = str(uuid.uuid4())
        body: dict[str, Any] = {"execId": exec_id, "command": "bash -c " + shlex.quote(shell.both(wrapped)),
                                "cwd": cwd, "timeoutMs": int(timeout * 1000)}
        if stdin is not None:
            body["stdinData"] = stdin.decode("utf-8", "replace")
        state = _request(self._origin, self._token, "POST", f"/v1/sandboxes/{self._sandbox}/execs", body,
                         units.seconds(10))
        until = time.monotonic() + timeout + 10
        while state.get("status") not in _FINAL:
            if stop() or time.monotonic() >= until:
                _request(self._origin, self._token, "POST", f"/v1/sandboxes/{self._sandbox}/execs/{exec_id}/cancel",
                         {}, units.seconds(5), quiet=True)
                return spawn.Finished(b"", b"", 130 if stop() else 124, timed_out=not stop(), interrupted=stop())
            time.sleep(0.25)
            state = _request(self._origin, self._token, "GET", f"/v1/sandboxes/{self._sandbox}/execs/{exec_id}",
                             None, units.seconds(10))
        code = int(state.get("returncode", 1))
        return spawn.Finished(str(state.get("output") or "").encode(), b"", code, timed_out=code == 124)

    def start(self, script: str, *, cwd: str, pty: bool) -> FileJob:
        return FileJob(self, script, cwd)

    def put(self, data: bytes, path: SandboxFile) -> None:
        put_through(self, data, path)

    def fetch(self, path: SandboxFile, max_bytes: ByteCount) -> bytes:
        return fetch_through(self, path, max_bytes)

    def close(self) -> None:
        _request(self._origin, self._token, "POST", f"/v1/sandboxes/{self._sandbox}/terminate",
                 {"snapshotBeforeTerminate": self._persistent}, units.seconds(60), quiet=True)


def _request(origin: str, token: str, method: str, path: str, body: dict[str, Any] | None, timeout: Seconds,
             *, quiet: bool = False, headers: Mapping[str, str] | None = None) -> dict[str, Any]:
    data = None if body is None else json.dumps(body).encode()
    req = urllib.request.Request(origin + path, data=data, method=method, headers={
        "Authorization": f"Bearer {token}", "Content-Type": "application/json", **(headers or {})})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as response:
            payload = json.loads(response.read() or b"{}")
    except (urllib.error.URLError, OSError, ValueError) as exc:
        if quiet:
            return {}
        detail = exc.read().decode("utf-8", "replace") if isinstance(exc, urllib.error.HTTPError) else str(exc)
        raise BackendError(f"Managed Modal request failed: {detail.strip()[:500]}") from exc
    return payload if isinstance(payload, dict) else {}


def _gateway(environ: Mapping[str, str]) -> tuple[str, str]:
    origin = (environ.get("MODAL_GATEWAY_URL") or "").strip().rstrip("/")
    if not origin:
        scheme = (environ.get("TOOL_GATEWAY_SCHEME") or "").strip().lower() or "https"
        domain = (environ.get("TOOL_GATEWAY_DOMAIN") or "").strip().strip("/") or "nousresearch.com"
        origin = f"{scheme}://modal-gateway.{domain}"
    token = (environ.get("TOOL_GATEWAY_USER_TOKEN") or "").strip()
    if not token:
        raise BackendError("Managed Modal requires a configured tool gateway and Nous user token")
    return origin, token


def _managed(policy: TerminalPolicy, setup: Setup) -> ModalManaged:
    origin, token = _gateway(setup.secrets)
    body: dict[str, Any] = {"image": policy.modal_image, "cwd": policy.cwd or "/root", "cpu": policy.container_cpu,
                            "memoryMiB": policy.container_memory, "timeoutMs": 3_600_000,
                            "idleTimeoutMs": max(300_000, policy.timeout * 1000),
                            "persistentFilesystem": policy.container_persistent, "logicalKey": _task(policy, setup),
                            "diskMiB": policy.container_disk}
    created = _request(origin, token, "POST", "/v1/sandboxes", body, units.seconds(60),
                       headers={"x-idempotency-key": str(uuid.uuid4())})
    if not isinstance(created.get("id"), str) or not created["id"]:
        raise BackendError("Managed Modal create did not return a sandbox id")
    return ModalManaged(origin, token, created["id"], policy.container_persistent)


def _task(policy: TerminalPolicy, setup: Setup) -> str:
    return "default" if policy.container_persistent else setup.conversation


def create(policy: TerminalPolicy, setup: Setup) -> ModalDirect | ModalManaged:
    route = modal_route(policy, setup.secrets)
    if route is None:
        raise BackendError(BACKENDS["modal"].check(policy, setup.secrets, setup.packages, setup.which) or "modal")
    if route == "managed":
        return _managed(policy, setup)
    modal: Any = sdk(setup.packages, "modal", "modal")
    client = modal.Client.from_credentials(setup.secrets["MODAL_TOKEN_ID"], setup.secrets["MODAL_TOKEN_SECRET"])
    store, key = setup.home / "modal_snapshots.json", f"direct:{_task(policy, setup)}"
    saved = fs.read_json(store)
    image_id = saved.get(key) if isinstance(saved, dict) and policy.container_persistent else None
    image = modal.Image.from_id(image_id, client=client) if isinstance(image_id, str) else \
        modal.Image.from_id(policy.modal_image, client=client) if policy.modal_image.startswith("im-") else \
        modal.Image.from_registry(policy.modal_image)
    app = modal.App.lookup("hermes-agent", create_if_missing=True, client=client)
    sandbox = modal.Sandbox.create("sleep", "infinity", app=app, image=image, timeout=3600, cpu=policy.container_cpu,
                                   memory=policy.container_memory, client=client)

    def remember(image_id: str) -> None:
        fs.update_json(store, lambda data: {**(data if isinstance(data, dict) else {}), key: image_id}, default=dict)
    return ModalDirect(sandbox, snapshots=remember if policy.container_persistent else None)
