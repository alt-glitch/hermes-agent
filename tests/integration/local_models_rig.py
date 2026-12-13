"""The local-models test rig: a file server with `Range` and gates, an engine archive pm installs from a pinned
lock, a small catalog served by it, a fixed hardware budget, and settings that record what was written."""

import contextlib
import hashlib
import io
import json
import os
import sys
import tarfile
import threading
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from hermes.core.units import seconds
from hermes.model.local import fit
from hermes.model.local.catalog import Catalog, LocalModelId
from hermes.model.local.engine import Engines
from hermes.model.local.hardware import Hardware
from hermes.model.local.jobs import JobView, LocalJobId
from hermes.model.local.service import LocalModels, RuntimeSettings
from pm import Layout
from pm.artifacts.target import detect

GIB = 1 << 30
WAIT = seconds(60)
HERE = Path(__file__).resolve().parent


@dataclass
class Gate:
    after: int
    """Bytes sent before the response waits for `open`."""
    open: threading.Event = field(default_factory=threading.Event)
    reached: threading.Event = field(default_factory=threading.Event)


class Files:
    """A file server with `Range` support. A gated path sends its first bytes, then waits for the test."""

    def __init__(self) -> None:
        self.files: dict[str, bytes] = {}
        self.gates: dict[str, Gate] = {}
        self.requests: list[tuple[str, str | None]] = []
        self.fetched = threading.Event()
        owner = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, format: str, *args: object) -> None:
                return

            def do_GET(self) -> None:
                path = self.path.split("?", 1)[0]
                owner.requests.append((path, self.headers.get("Range")))
                owner.fetched.set()
                data = owner.files.get(path)
                if data is None:
                    self.send_response(404)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                asked = self.headers.get("Range")
                start = int(asked.removeprefix("bytes=").rstrip("-")) if asked else 0
                if start >= len(data) and start:
                    self.send_response(416)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                self.send_response(206 if start else 200)
                self.send_header("Content-Length", str(len(data) - start))
                self.end_headers()
                gate = owner.gates.get(path)
                body = data[start:]
                if gate is not None and not gate.open.is_set() and len(body) > gate.after:
                    self.wfile.write(body[: gate.after])
                    self.wfile.flush()
                    gate.reached.set()
                    gate.open.wait(60)
                    body = body[gate.after:]
                self.wfile.write(body)

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._server.daemon_threads = True
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self._server.server_address[1]}"

    def close(self) -> None:
        for gate in self.gates.values():
            gate.open.set()
        self._server.shutdown()
        self._server.server_close()


@dataclass
class FixedProbe:
    budget_for: Callable[[], fit.Budget]

    def budget(self, *, planning: bool) -> fit.Budget:
        return self.budget_for()

    def hardware(self) -> Hardware:
        budget = self.budget_for()
        return Hardware(budget, 64 * GIB, 32 * GIB, None)


@dataclass
class RecordingSettings:
    enabled: bool = False
    assigned: list[str] = field(default_factory=list)

    def runtime(self) -> RuntimeSettings:
        return RuntimeSettings(enabled=self.enabled, backend="auto", models_max=2, port=0)

    def set_enabled(self, enabled: bool) -> None:
        self.enabled = enabled

    def assign(self, model_id: LocalModelId) -> None:
        self.assigned.append(model_id)

    def active_model(self) -> LocalModelId | None:
        return LocalModelId(self.assigned[-1]) if self.assigned else None


DISCRETE = fit.Budget(usable_vram=24 * GIB, total_device=32 * GIB, ram_available=64 * GIB, platform="linux")


def _catalog_doc(sizes: dict[str, int]) -> dict[str, object]:
    def entry(entry_id: str, quality: int, files: list[str], kv: int, **extra: object) -> dict[str, object]:
        return {"id": entry_id, "display_name": entry_id.title(), "description": f"The {entry_id} model",
                "repo": f"org/{entry_id}", "n_ctx_train": 65536, "full_layers": 2, "recurrent_layers": 0,
                "per_layer_f16": kv, "quality": quality,
                "variants": [{"quant": "Q4_K_M", "files": [{"path": f, "size_bytes": sizes[f]} for f in files]}],
                **extra}

    return {"schema_version": 3, "models": [
        # tiny's context costs ~7 GB at the 64K floor; split's next to nothing.
        entry("tiny", 60, ["tiny-Q4_K_M.gguf"], 100_000,
              mmproj={"path": "mmproj-F16.gguf", "size_bytes": sizes["mmproj-F16.gguf"], "local": "mmproj-tiny.gguf"},
              draft={"path": "tiny-draft.gguf", "size_bytes": 4096, "repo": "org/drafts"},
              draft_spec_type="draft-dflash"),
        entry("split", 40, ["split-Q4_K_M-00001-of-00002.gguf", "split-Q4_K_M-00002-of-00002.gguf"], 1024),
    ]}


@dataclass
class Rig:
    root: Path
    files: Files
    settings: RecordingSettings
    models: LocalModels
    record: Path
    budget: list[fit.Budget]

    def wait(self, job_id: LocalJobId | str | None, until: Callable[[JobView], bool] | None = None) -> JobView:
        assert job_id is not None
        done = until or (lambda view: view.status not in ("running",))
        return self.models.jobs.wait(LocalJobId(job_id), done, WAIT)

    def other(self) -> LocalModels:
        """Another LocalModels on the same machine root (a second Hermes process's view)."""
        return LocalModels(self.root, lambda: self.settings, self.models.engines, environ=self.models._environ,
                           hub_endpoint=self.files.url, catalog=self.models.catalog, catalog_url=None,
                           hardware=self.models.hardware)


def _engine_archive() -> bytes:
    script = f"#!{sys.executable}\n" + (HERE / "fake_llama_server.py").read_text(encoding="utf-8")
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as archive:
        data = script.encode()
        info = tarfile.TarInfo("llama-b99999/llama-server")
        info.size, info.mode = len(data), 0o755
        archive.addfile(info, io.BytesIO(data))
    return buffer.getvalue()


@contextlib.contextmanager
def open_rig(tmp_path: Path) -> Iterator[Rig]:
    files = Files()
    sizes = {"tiny-Q4_K_M.gguf": 300_000, "mmproj-F16.gguf": 2048, "split-Q4_K_M-00001-of-00002.gguf": 1024,
             "split-Q4_K_M-00002-of-00002.gguf": 4096}
    for name, size in sizes.items():
        repo = "split" if name.startswith("split") else "tiny"
        files.files[f"/org/{repo}/resolve/main/{name}"] = os.urandom(size)
    archive = _engine_archive()
    files.files["/engine/llama-b99999-bin.tar.gz"] = archive
    target = detect()
    lock = tmp_path / "lock.json"
    lock.write_text(json.dumps({"schema": 1, "packages": {"llamacpp-cpu": {"version": "99999", "artifacts": {
        target.value: {"sha256": hashlib.sha256(archive).hexdigest(),
                       "url": f"{files.url}/engine/llama-b99999-bin.tar.gz"}}}}}))
    mirror = tmp_path / "mirror.json"
    mirror.write_text(json.dumps({"origin": files.url, "prefix": "mirror/"}))
    root = tmp_path / "home"
    root.mkdir()
    environ = {"PATH": os.environ.get("PATH", ""), "HERMES_HOME": str(root),
               "HERMES_RUNTIME_DIR": str(tmp_path / "store"), "FAKE_LLAMA_RECORD": str(tmp_path / "launch.json"),
               "OPENAI_API_KEY": "fictional-key", "SOME_TOKEN": "fictional-token"}
    layout = Layout.resolve(environ)._replace(lock_file=lock, mirror_file=mirror)
    settings = RecordingSettings()
    budget = [DISCRETE]
    models = LocalModels(root, lambda: settings, Engines(layout, lambda: "none"), environ=environ,
                         hub_endpoint=files.url, catalog=Catalog.parse(_catalog_doc(sizes)), catalog_url=None,
                         hardware=FixedProbe(lambda: budget[0]))
    try:
        yield Rig(root, files, settings, models, tmp_path / "launch.json", budget)
    finally:
        for gate in files.gates.values():
            gate.open.set()
        models.close()
        files.close()
