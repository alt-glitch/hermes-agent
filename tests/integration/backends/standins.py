"""Stand-ins for the hosted sandboxes' SDKs and the managed-Modal gateway, so the conformance suite
runs over the rewrite's modal, daytona and vercel_sandbox backends on this host.

Each stand-in has exactly the surface `main`'s client code calls (recorded in `recorded/<vendor>.json`
from `main`'s `terminal_backends/*.py` and the pinned SDK sources) and runs every command for real
in a container of `rigs.IMAGE` (`docker exec`), so output, timeouts, files and processes are real.
Every call is appended to `Wire.calls` as `(name, details)` for the wire comparison."""
from __future__ import annotations

import json
import subprocess
import threading
import types
import uuid
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any


@dataclass
class Wire:
    image: str
    calls: list[tuple[str, dict[str, Any]]] = field(default_factory=list)
    boxes: list[Box] = field(default_factory=list)

    def call(self, name: str, **details: Any) -> None:
        self.calls.append((name, details))

    def names(self) -> list[str]:
        return [name for name, _ in self.calls]

    def box(self) -> Box:
        box = Box(self.image)
        self.boxes.append(box)
        return box


class Box:
    """One container standing in for one hosted sandbox."""

    def __init__(self, image: str) -> None:
        out = subprocess.run(["docker", "run", "-d", "--rm", "--init", "--label", "hermes-conformance=hosted",
                              "--network=none", image, "sleep", "infinity"], capture_output=True, text=True,
                             check=True, timeout=120)
        self.id = out.stdout.strip().splitlines()[-1]
        self.alive = True

    def popen(self, argv: list[str], *, cwd: str | None = None) -> subprocess.Popen[bytes]:
        return subprocess.Popen(["docker", "exec", "-i", *(["-w", cwd] if cwd else []), self.id, *argv],
                                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)

    def exec(self, argv: list[str], *, stdin: bytes = b"", cwd: str | None = None,
             timeout: float | None = None) -> tuple[bytes, int]:
        proc = self.popen(argv, cwd=cwd)
        try:
            out, _ = proc.communicate(stdin, timeout=timeout)
        except subprocess.TimeoutExpired:
            proc.kill()
            out, _ = proc.communicate()
            return out, 124
        return out, proc.returncode

    def remove(self) -> None:
        subprocess.run(["docker", "rm", "-f", "-v", self.id], capture_output=True, check=False, timeout=60)
        self.alive = False


# --- modal (direct SDK) ---------------------------------------------------------------------------

class _ModalStdin:
    def __init__(self, wire: Wire, buf: bytearray) -> None:
        self._wire, self._buf = wire, buf

    def write(self, data: bytes | str) -> None:
        self._wire.call("modal.ContainerProcess.stdin.write", size=len(data))
        self._buf += data.encode() if isinstance(data, str) else data

    def write_eof(self) -> None:
        self._wire.call("modal.ContainerProcess.stdin.write_eof")

    def drain(self) -> None:
        self._wire.call("modal.ContainerProcess.stdin.drain")


class _ModalProcess:
    """`Sandbox.exec`'s process: the command starts when its output is first read (after stdin)."""

    def __init__(self, wire: Wire, box: Box, args: tuple[str, ...], timeout: int | None) -> None:
        self._wire, self._box, self._args, self._timeout = wire, box, args, timeout
        self._stdin_buf = bytearray()
        self.stdin = _ModalStdin(wire, self._stdin_buf)
        self.stdout = types.SimpleNamespace(read=self._read)
        self.returncode: int | None = None
        self._out: bytes | None = None

    def _run(self) -> None:
        if self._out is None:
            self._out, self.returncode = self._box.exec(list(self._args), stdin=bytes(self._stdin_buf),
                                                        timeout=self._timeout)

    def _read(self) -> str:
        self._wire.call("modal.ContainerProcess.stdout.read")
        self._run()
        return (self._out or b"").decode("utf-8", "replace")

    def wait(self) -> int:
        self._wire.call("modal.ContainerProcess.wait")
        self._run()
        return self.returncode or 0


def modal_module(wire: Wire) -> types.ModuleType:
    mod = types.ModuleType("modal")

    class Client:
        @staticmethod
        def from_credentials(token_id: str, token_secret: str) -> Client:
            wire.call("modal.Client.from_credentials")
            return Client()

    class Image:
        def __init__(self, ref: str) -> None:
            self.ref = ref

        @staticmethod
        def from_registry(tag: str, **kw: Any) -> Image:
            wire.call("modal.Image.from_registry", tag=tag)
            return Image(tag)

        @staticmethod
        def from_id(image_id: str, client: Any = None) -> Image:
            wire.call("modal.Image.from_id", image_id=image_id)
            return Image(image_id)

    class App:
        @staticmethod
        def lookup(name: str, *, create_if_missing: bool = False, client: Any = None) -> App:
            wire.call("modal.App.lookup", name=name, create_if_missing=create_if_missing)
            return App()

    class Sandbox:
        def __init__(self, box: Box) -> None:
            self._box = box

        @staticmethod
        def create(*args: str, app: Any = None, image: Any = None, timeout: int = 300, client: Any = None,
                   **kw: Any) -> Sandbox:
            wire.call("modal.Sandbox.create", args=list(args), timeout=timeout, **{k: v for k, v in kw.items()})
            return Sandbox(wire.box())

        def exec(self, *args: str, timeout: int | None = None, **kw: Any) -> _ModalProcess:
            wire.call("modal.Sandbox.exec", argv=list(args[:2]), timeout=timeout)
            return _ModalProcess(wire, self._box, args, timeout)

        def snapshot_filesystem(self, timeout: int = 55, *, ttl: int | None = 30 * 24 * 3600) -> Any:
            wire.call("modal.Sandbox.snapshot_filesystem", ttl=ttl)
            return types.SimpleNamespace(object_id=f"im-{uuid.uuid4().hex[:16]}")

        def terminate(self, *, wait: bool = False) -> None:
            wire.call("modal.Sandbox.terminate")
            self._box.remove()

        @property
        def container(self) -> str:
            return self._box.id

    mod.Client, mod.Image, mod.App, mod.Sandbox = Client, Image, App, Sandbox  # type: ignore[attr-defined]
    return mod


# --- daytona --------------------------------------------------------------------------------------

def daytona_module(wire: Wire) -> types.ModuleType:
    mod = types.ModuleType("daytona")
    named: dict[str, Sandbox] = {}

    class DaytonaError(Exception):
        pass

    @dataclass
    class DaytonaConfig:
        api_key: str = ""

    @dataclass
    class Resources:
        cpu: int = 1
        memory: int = 1
        disk: int = 1

    @dataclass
    class CreateSandboxFromImageParams:
        image: str = ""
        name: str = ""
        labels: dict[str, str] = field(default_factory=dict)
        auto_stop_interval: int = 15
        resources: Any = None

    class _Process:
        def __init__(self, box: Box) -> None:
            self._box = box

        def exec(self, command: str, cwd: str | None = None, env: Any = None, timeout: int | None = None) -> Any:
            wire.call("daytona.Sandbox.process.exec", timeout=timeout)
            out, code = self._box.exec(["bash", "-c", command], cwd=cwd, timeout=timeout)
            return types.SimpleNamespace(result=out.decode("utf-8", "replace"), exit_code=code)

    class _Fs:
        def __init__(self, box: Box) -> None:
            self._box = box

        def upload_file(self, file: bytes, remote_path: str, timeout: int = 1800) -> None:
            wire.call("daytona.Sandbox.fs.upload_file", size=len(file))
            out, code = self._box.exec(["sh", "-c", 'cat > "$0"', remote_path], stdin=file)
            if code:
                raise DaytonaError(out.decode())

        def set_file_permissions(self, path: str, mode: str | None = None, **kw: Any) -> None:
            wire.call("daytona.Sandbox.fs.set_file_permissions", mode=mode)
            self._box.exec(["chmod", mode or "600", path])

        def delete_file(self, path: str, recursive: bool = False, **kw: Any) -> None:
            wire.call("daytona.Sandbox.fs.delete_file")
            self._box.exec(["rm", "-rf" if recursive else "-f", path])

    class Sandbox:
        def __init__(self, box: Box, name: str) -> None:
            self._box, self.name, self.id, self.state = box, name, uuid.uuid4().hex, "started"
            self.process, self.fs = _Process(box), _Fs(box)

        def start(self, timeout: float | None = 60) -> None:
            wire.call("daytona.Sandbox.start")

        def stop(self, timeout: float | None = 60, force: bool = False) -> None:
            wire.call("daytona.Sandbox.stop")
            self.state = "stopped"
            self._box.remove()

        def delete(self, timeout: float | None = 60, wait: bool = False) -> None:
            wire.call("daytona.Sandbox.delete")
            named.pop(self.name, None)
            self._box.remove()

        def refresh_data(self, request_timeout: float | None = None) -> None:
            wire.call("daytona.Sandbox.refresh_data")

        @property
        def container(self) -> str:
            return self._box.id

    class Daytona:
        def __init__(self, config: DaytonaConfig | None = None) -> None:
            wire.call("daytona.Daytona")

        def get(self, name: str, request_timeout: float | None = None) -> Sandbox:
            wire.call("daytona.Daytona.get", name=name)
            if name not in named:
                raise DaytonaError(f"sandbox {name} not found")
            return named[name]

        def list(self, labels: dict[str, str] | None = None, limit: int | None = None) -> list[Sandbox]:
            wire.call("daytona.Daytona.list", labels=labels, limit=limit)
            return []

        def create(self, params: CreateSandboxFromImageParams | None = None, *, timeout: float = 60) -> Sandbox:
            assert params is not None
            wire.call("daytona.Daytona.create", name=params.name, labels=params.labels,
                      auto_stop_interval=params.auto_stop_interval)
            sandbox = Sandbox(wire.box(), params.name)
            named[params.name] = sandbox
            return sandbox

        def delete(self, sandbox: Sandbox, timeout: float = 60, wait: bool = False) -> None:
            wire.call("daytona.Daytona.delete")
            named.pop(sandbox.name, None)
            sandbox._box.remove()

    for cls in (DaytonaError, DaytonaConfig, Resources, CreateSandboxFromImageParams, Daytona):
        setattr(mod, cls.__name__, cls)
    mod.SandboxState = types.SimpleNamespace(STOPPED="stopped", ARCHIVED="archived")  # type: ignore[attr-defined]
    return mod


# --- vercel sandbox -------------------------------------------------------------------------------

WORKSPACE = "/vercel/sandbox"


def vercel_module(wire: Wire) -> types.ModuleType:
    mod = types.ModuleType("vercel.sandbox")

    @dataclass
    class Resources:
        vcpus: int = 1

    class Finished:
        def __init__(self, out: bytes, code: int) -> None:
            self._out, self.exit_code = out, code

        def output(self, stream: str = "both") -> str:
            return self._out.decode("utf-8", "replace")

    class Sandbox:
        def __init__(self, box: Box) -> None:
            self._box = box
            box.exec(["mkdir", "-p", WORKSPACE])
            self.sandbox = types.SimpleNamespace(cwd=WORKSPACE, id=uuid.uuid4().hex)
            self.status = None
            self.client = types.SimpleNamespace(close=lambda: wire.call("vercel.Sandbox.client.close"))

        @staticmethod
        def create(**kw: Any) -> Sandbox:
            wire.call("vercel.Sandbox.create", **{k: v for k, v in kw.items() if k not in ("token", "resources")},
                      token=bool(kw.get("token")))
            return Sandbox(wire.box())

        def run_command(self, cmd: str, args: list[str] | None = None, *, cwd: str | None = None,
                        env: Any = None, sudo: bool = False) -> Finished:
            wire.call("vercel.Sandbox.run_command", cmd=cmd, flag=(args or [""])[0], cwd=cwd)
            out, code = self._box.exec([cmd, *(args or [])], cwd=cwd)
            return Finished(out, code)

        def write_files(self, files: list[dict[str, Any]]) -> None:
            wire.call("vercel.Sandbox.write_files", count=len(files))
            for f in files:
                self._box.exec(["sh", "-c", 'mkdir -p "$(dirname "$0")" && cat > "$0"', f["path"]],
                               stdin=f["content"])

        def snapshot(self, **kw: Any) -> Any:
            wire.call("vercel.Sandbox.snapshot")
            return types.SimpleNamespace(snapshot_id=f"snap_{uuid.uuid4().hex[:12]}")

        def stop(self, **kw: Any) -> None:
            wire.call("vercel.Sandbox.stop", blocking=kw.get("blocking", False))
            self._box.remove()

        @property
        def container(self) -> str:
            return self._box.id

    mod.Resources, mod.Sandbox = Resources, Sandbox  # type: ignore[attr-defined]
    return mod


# --- managed modal: the tool gateway over HTTP ----------------------------------------------------

class Gateway:
    """The Nous tool gateway's `/v1/sandboxes` API on a loopback port (`main`'s `managed_modal.py`)."""

    def __init__(self, wire: Wire) -> None:
        self.wire, self.boxes, self.execs = wire, dict[str, Box](), dict[str, dict[str, Any]]()
        gateway = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a: Any) -> None:
                pass

            def _reply(self, body: dict[str, Any], code: int = 200) -> None:
                data = json.dumps(body).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def _body(self) -> dict[str, Any]:
                size = int(self.headers.get("Content-Length") or 0)
                return json.loads(self.rfile.read(size) or b"{}")

            def do_POST(self) -> None:  # noqa: N802 - the http.server hook name
                self._reply(*gateway.post(self.path, self._body(), dict(self.headers)))

            def do_GET(self) -> None:  # noqa: N802
                self._reply(*gateway.get(self.path, dict(self.headers)))

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.origin = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self) -> None:
        self.server.shutdown()
        for box in self.boxes.values():
            if box.alive:
                box.remove()

    def post(self, path: str, body: dict[str, Any], headers: dict[str, str]) -> tuple[dict[str, Any], int]:
        parts = path.strip("/").split("/")
        self.wire.call(f"POST /{'/'.join('{id}' if i in (2, 4) else p for i, p in enumerate(parts))}",
                       keys=sorted(body), auth=headers.get("Authorization", "").startswith("Bearer "),
                       idempotency="x-idempotency-key" in {k.lower() for k in headers})
        if parts == ["v1", "sandboxes"]:
            sid = f"sb-{uuid.uuid4().hex[:12]}"
            self.boxes[sid] = self.wire.box()
            return {"id": sid}, 200
        box = self.boxes[parts[2]]
        if parts[3:] == ["execs"]:
            run: dict[str, Any] = {"status": "running"}
            self.execs[body["execId"]] = run
            proc = box.popen(["bash", "-c", body["command"]], cwd=body.get("cwd") or None)

            def finish(feed: bytes = str(body.get("stdinData") or "").encode()) -> None:
                out, _ = proc.communicate(feed, timeout=body["timeoutMs"] / 1000 + 30)
                run.update(status="completed", output=out.decode("utf-8", "replace"), returncode=proc.returncode)
            threading.Thread(target=finish, daemon=True).start()
            run["proc"] = proc
            return {"execId": body["execId"], "status": "running"}, 200
        if parts[3] == "execs" and parts[5:] == ["cancel"]:
            run = self.execs[parts[4]]
            run["proc"].kill()
            run.update(status="cancelled", output="", returncode=130)
            return {"status": "cancelled"}, 200
        if parts[3:] == ["terminate"]:
            box.remove()
            return {"status": "terminated"}, 200
        return {"error": "unknown"}, 404

    def get(self, path: str, headers: dict[str, str]) -> tuple[dict[str, Any], int]:
        parts = path.strip("/").split("/")
        self.wire.call("GET /v1/sandboxes/{id}/execs/{id}")
        run = self.execs.get(parts[4]) if len(parts) == 5 else None
        if run is None:
            return {"error": "not found"}, 404
        return {k: v for k, v in run.items() if k != "proc"}, 200

