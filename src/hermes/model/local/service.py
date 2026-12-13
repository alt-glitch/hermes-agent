"""Local models for one Hermes process: what the Local Models page reads and does.

Machine-wide things live under the data root (`models/`, `runtimes/llamacpp/`, pm's engine store) and are
shared by every profile and by `main`. What belongs to a profile, the default model and
`local_runtime.enabled`, is written through `Settings`, which the caller binds to the profile that asked.
Slow work runs as jobs (`jobs.Jobs`); a router this process starts is stopped when it closes.
"""

import contextlib
import logging
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Final, Literal, Protocol

import httpx
import psutil

from hermes.core import owner
from hermes.core.fs import FileLock, LockTimeout
from hermes.core.owner import Background
from hermes.core.units import seconds
from hermes.model.local import fit
from hermes.model.local.catalog import (
    CATALOG_URL,
    Asset,
    Catalog,
    CatalogError,
    Entry,
    LocalModelId,
    Reason,
    Variant,
    select_variant,
)
from hermes.model.local.engine import Backend, Engine, EngineError, Engines, parse_backend
from hermes.model.local.hardware import Hardware, HardwareProbe
from hermes.model.local.hub import FileGroup, Hit, Hub, HubError, browsed_model_id
from hermes.model.local.jobs import Job, JobFailed, Jobs, JobView, LocalJobId
from hermes.model.local.library import Library
from hermes.model.local.server import Endpoint, Router, Runtime, ServerError, Supervisor, stop_tree
from hermes.model.local.transfer import Paused, Source, TransferError, run

log = logging.getLogger(__name__)

_CATALOG_TTL_S: Final = 6 * 3600.0
_BOOT_LOCK_S: Final = 130.0
_START_FAILED: Final = "The local server could not start — check the runtime is installed"
_QUANT_REASONS: Final = {
    "best-large-window": ("Recommended build ({quant}) — the quant class this engine is optimized for; "
                          "runs fully on your GPU with a large context window"),
    "best-fits": "Recommended build ({quant}) — the quant class this engine is optimized for; runs fully on your GPU",
}
_QUANT_REASON_COMPACT: Final = "Compact build sized for this machine ({quant}) — larger than GPU memory, runs slower"

type ErrorKind = Literal["not_found", "conflict", "invalid", "unavailable"]


class LocalModelsError(Exception):
    def __init__(self, kind: ErrorKind, message: str) -> None:
        super().__init__(message)
        self.kind = kind


@dataclass(frozen=True, slots=True)
class RuntimeSettings:
    """`local_runtime` in the profile's config."""

    enabled: bool
    backend: Backend | Literal["auto"]
    models_max: int
    port: int


class Settings(Protocol):
    """The profile's config as local models need it; the caller binds it to one profile."""

    def runtime(self) -> RuntimeSettings: ...
    def set_enabled(self, enabled: bool) -> None: ...
    def assign(self, model_id: LocalModelId) -> None:
        """Make *model_id* on the local server the main model for new chats."""
        ...

    def active_model(self) -> LocalModelId | None:
        """The main model when its provider is the local server."""
        ...


def gb_label(size: float) -> str:
    return f"{size / fit.GIB:.1f} GB"


def k_label(tokens: int) -> str:
    return f"{tokens // 1024}K"


@dataclass(frozen=True, slots=True)
class StagedRow:
    id: LocalModelId
    size_bytes: int
    size_label: str


@dataclass(frozen=True, slots=True)
class Planned:
    """The window a catalog model is planned to run at here, and whether its weights spill to RAM."""

    window: int
    label: str
    spilled: bool


@dataclass(frozen=True, slots=True)
class Granted:
    """The window the running server gave a loaded model."""

    window: int
    label: str


@dataclass(frozen=True, slots=True)
class Placement:
    planned: Planned | None
    granted: Granted | None


@dataclass(frozen=True, slots=True)
class RuntimeFacts:
    """The engine: the one installed (backend and tag) and the build pm pins for this machine."""

    backend: Backend | None
    tag: str
    configured_tag: str
    update_available: bool


@dataclass(frozen=True, slots=True)
class Serving:
    """The running server: where it listens, which models are in memory and how they sit."""

    base_url: str
    loaded: Mapping[LocalModelId, str]
    placement: Mapping[LocalModelId, Placement]


@dataclass(frozen=True, slots=True)
class Status:
    enabled: bool
    runtime: RuntimeFacts
    server: Serving | None
    active_model_id: LocalModelId | None
    models: tuple[StagedRow, ...]
    models_dir: Path


@dataclass(frozen=True, slots=True)
class Downloaded:
    model_id: LocalModelId
    quant: str


@dataclass(frozen=True, slots=True)
class Fits:
    """The build this machine downloads, and the window it starts at (None when only physics was priced)."""

    model_id: LocalModelId
    quant: str
    validated: bool
    variant_count: int
    reason: str
    start: Planned | None


@dataclass(frozen=True, slots=True)
class TooBig:
    detail: str


@dataclass(frozen=True, slots=True)
class CatalogRow:
    id: LocalModelId
    display_name: str
    description: str
    native_context: int
    native_context_label: str
    recommended: Reason | None
    """Why this is the machine's pick; None when it is not."""
    downloaded: Downloaded | None
    mtp: bool
    vision: bool
    needs_engine: bool
    min_engine: str
    size_bytes: int
    size_label: str
    fit_summary: str
    fit: Fits | TooBig


@dataclass(frozen=True, slots=True)
class Started:
    """A download or setup that was asked for: its job, or nothing to do."""

    job_id: LocalJobId | None
    model_id: LocalModelId
    already_downloaded: bool = False
    display_name: str = ""
    needs_runtime: bool = False
    needs_download: bool = False
    download_bytes: int = 0


type Plan = list[Source]


class Probe(Protocol):
    """What the machine can hold (`hardware.HardwareProbe`)."""

    def budget(self, *, planning: bool) -> fit.Budget: ...
    def hardware(self) -> Hardware: ...


class LocalModels:
    def __init__(self, root: Path, settings: Callable[[], Settings], engines: Engines, *, environ: Mapping[str, str],
                 client: httpx.Client | None = None, hub_endpoint: str | None = None,
                 catalog: Catalog | None = None, catalog_url: str | None = CATALOG_URL,
                 hardware: Probe | None = None) -> None:
        self.library = Library(root)
        self.runtime = Runtime(root)
        self.engines = engines
        self._settings = settings
        self._environ = environ
        self._own_client = client is None
        self._client = client or httpx.Client()
        self.hub = Hub(self._client, hub_endpoint) if hub_endpoint else Hub(self._client)
        self.hardware: Probe = hardware or HardwareProbe(environ, engine_backend=self._engine_backend)
        self.jobs = Jobs((LocalModelsError, EngineError, TransferError, ServerError, HubError, OSError,
                          httpx.HTTPError))
        self._background = Background("local-models-refresh")
        self._catalog = catalog or Catalog.packaged()
        self._catalog_url = catalog_url
        self._catalog_due: float | None = None
        self._lock = threading.RLock()
        self._supervisor: Supervisor | None = None
        self._quickstart = threading.Lock()

    # The catalog document.

    @property
    def catalog(self) -> Catalog:
        return self._catalog

    def _refresh_catalog_soon(self) -> None:
        """A newer catalog lands for the next read; the first one is due at once (never 'refreshed at boot')."""
        now = time.monotonic()
        with self._lock:
            if self._catalog_url is None or (self._catalog_due is not None and now < self._catalog_due):
                return
            self._catalog_due = now + _CATALOG_TTL_S
        self._background.thread("local-models-catalog", lambda _stop: self.refresh_catalog())

    def refresh_catalog(self) -> None:
        """Fetch the catalog document now; one this build cannot read leaves the current one."""
        url = self._catalog_url
        if url is None:
            return
        try:
            response = self._client.get(url, timeout=10, headers={"User-Agent": "hermes-local-runtime"})
            response.raise_for_status()
            fetched = Catalog.parse(response.json())
        except (httpx.HTTPError, ValueError, CatalogError) as error:
            log.debug("catalog refresh skipped: %s", error)
            return
        with self._lock:
            self._catalog = fetched

    # Engine.

    def _backend(self) -> Backend | Literal["auto"]:
        return self._settings().runtime().backend

    def _engine_backend(self) -> str:
        engine = self.installed_engine()
        if engine is not None:
            return engine.backend
        try:
            return self.engines.resolve(self._backend())
        except EngineError:
            return "cpu"

    def installed_engine(self) -> Engine | None:
        supervisor = self._supervisor
        if supervisor is not None and supervisor.running:
            return supervisor.engine
        return self.engines.installed(self._backend())

    def _engine_too_old(self, min_engine: str) -> bool:
        if not min_engine:
            return False
        engine = self.installed_engine()
        try:
            tag = engine.tag if engine is not None else self.engines.pinned_tag(self.engines.resolve(self._backend()))
        except EngineError:
            return False
        return int(tag.removeprefix("b")) < int(min_engine.removeprefix("b"))

    def _eligible(self) -> tuple[Entry, ...]:
        return tuple(e for e in self.catalog.entries if not self._engine_too_old(e.min_engine))

    # Reads.

    def hardware_facts(self) -> Hardware:
        return self.hardware.hardware()

    def _planning(self) -> fit.Budget:
        return self.hardware.budget(planning=True)

    def _installed(self, entry: Entry, variant: Variant) -> bool:
        return all((self.library.models / f.local_name).is_file() for f in variant.files) and all(
            (self.library.assets / a.local_name).is_file() for a in entry.required_assets())

    def catalog_rows(self) -> list[CatalogRow]:
        self._refresh_catalog_soon()
        budget = self._planning()
        picked = self.catalog.recommended(budget, self._eligible(), backend=self._backend())
        staged = set(self.library.staged_ids())
        return [self._row(entry, budget, picked, staged) for entry in self.catalog.entries]

    def _row(self, entry: Entry, budget: fit.Budget, picked: tuple[Entry, Reason] | None,
             staged: set[LocalModelId]) -> CatalogRow:
        on_disk = next((v for v in entry.variants if v.model_id in staged and self._installed(entry, v)), None)
        choice = select_variant(entry, budget)
        smallest = min(entry.variants, key=lambda v: v.size_bytes)
        variant = choice.variant if choice is not None else smallest
        total = entry.download_bytes(variant)
        native = k_label(entry.n_ctx_train)
        verdict: Fits | TooBig
        if choice is None:
            summary = "Needs more memory than this machine has"
            verdict = TooBig(f"even the most compact build ({smallest.quant}, {gb_label(total)}) "
                             "exceeds GPU + system memory")
        else:
            reason = _QUANT_REASONS.get(choice.reason, _QUANT_REASON_COMPACT).format(quant=variant.quant)
            decision, summary, start = entry.decide(variant, budget), reason, None
            if isinstance(decision, fit.Window):
                start = Planned(decision.window, k_label(decision.window), decision.spilled)
                shape = (f"runs at its full {native} context" if decision.window >= entry.n_ctx_train
                         else f"starts at {start.label} and grows toward {native} as you use it")
                summary = shape + (" (larger than your GPU memory — runs slower)" if decision.spilled else "")
            verdict = Fits(variant.model_id, variant.quant, variant.validated, len(entry.variants), reason, start)
        return CatalogRow(
            id=entry.id, display_name=entry.display_name, description=entry.description,
            native_context=entry.n_ctx_train, native_context_label=native,
            recommended=picked[1] if picked is not None and picked[0].id == entry.id else None,
            downloaded=Downloaded(on_disk.model_id, on_disk.quant) if on_disk is not None else None,
            mtp=entry.mtp_capable, vision=entry.vision, needs_engine=self._engine_too_old(entry.min_engine),
            min_engine=entry.min_engine, size_bytes=total, size_label=gb_label(total), fit_summary=summary,
            fit=verdict)

    def endpoint(self) -> Endpoint | None:
        supervisor = self._supervisor
        if supervisor is not None and supervisor.running:
            return supervisor.endpoint
        return self.runtime.live()

    def _router(self) -> Router | None:
        endpoint = self.endpoint()
        return Router(endpoint, self._client) if endpoint is not None else None

    def status(self) -> Status:
        settings = self._settings().runtime()
        engine = self.installed_engine()
        try:
            configured = self.engines.pinned_tag(engine.backend if engine else self.engines.resolve(settings.backend))
        except EngineError:
            configured = ""
        with contextlib.suppress(OSError):
            self.library.adopt_legacy()
        endpoint = self.endpoint()
        serving = None
        if endpoint is not None:
            loaded: dict[LocalModelId, str] = {}
            placement: dict[LocalModelId, Placement] = {}
            try:
                loaded, placement = self._loaded(Router(endpoint, self._client))
            except (httpx.HTTPError, ValueError) as error:
                log.warning("loaded-models read failed: %r", error)
            serving = Serving(endpoint.base_url, loaded, placement)
        rows = tuple(StagedRow(m.id, m.size_bytes, gb_label(m.size_bytes)) for m in self.library.staged())
        runtime = RuntimeFacts(engine.backend if engine else None, engine.tag if engine else configured, configured,
                               update_available=False)
        return Status(enabled=settings.enabled, runtime=runtime, server=serving,
                      active_model_id=self._settings().active_model(), models=rows, models_dir=self.library.models)

    def _loaded(self, router: Router) -> tuple[dict[LocalModelId, str], dict[LocalModelId, Placement]]:
        loaded = {LocalModelId(k): v for k, v in router.models().items() if v in ("loaded", "ready", "loading")}
        placement: dict[LocalModelId, Placement] = {}
        budget = self._planning() if loaded else None
        for model_id, state in loaded.items():
            planned = None
            owner = self.catalog.owner_of(model_id)
            if owner is not None and budget is not None:
                decision = owner[0].decide(owner[1], budget)
                if isinstance(decision, fit.Window):
                    planned = Planned(decision.window, k_label(decision.window), decision.spilled)
            granted = None
            if state in ("loaded", "ready"):
                with contextlib.suppress(httpx.HTTPError, ValueError):
                    window = router.context_window(model_id)
                    granted = Granted(window, k_label(window)) if window is not None else None
            if planned is not None or granted is not None:
                placement[model_id] = Placement(planned, granted)
        return loaded, placement

    def search(self, query: str, limit: int) -> list[Hit]:
        try:
            return self.hub.search(query, limit)
        except HubError as error:
            raise LocalModelsError("unavailable", f"Hugging Face search unavailable: {error}") from None

    def repo_files(self, repo: str) -> list[FileGroup]:
        try:
            return self.hub.files(repo, self._planning())
        except HubError as error:
            raise LocalModelsError("unavailable", f"Could not list {repo}: {error}") from None

    # The server.

    def _boot_lock(self) -> FileLock | None:
        try:
            self.runtime.dir.mkdir(parents=True, exist_ok=True)
            lock = FileLock(self.runtime.boot_lock, timeout=_BOOT_LOCK_S)
            lock.acquire()
        except (OSError, LockTimeout) as error:
            log.warning("boot lock unavailable (%s); starting without it", error)
            return None
        return lock

    def ensure_server(self) -> bool:
        """Serve the installed engine. False when there is nothing to run; a live server another Hermes
        process owns is used as it is. Serialized across processes, so two never boot two routers."""
        with self._lock:
            if self._supervisor is not None and self._supervisor.running:
                return True
            lock = self._boot_lock()
            try:
                record = self.runtime.record()
                proc = self.runtime.process(record) if record is not None else None
                if record is not None and proc is not None:
                    if not self.runtime.owner_dead(record):
                        return True
                    stop_tree(proc)
                engine = self.engines.installed(self._backend())
                if engine is None:
                    return False
                settings = self._settings().runtime()
                self.library.models.mkdir(parents=True, exist_ok=True)
                supervisor = Supervisor(engine, self.library.models, self.runtime, models_max=settings.models_max,
                                        port=settings.port or None, environ=self._environ, client=self._client)
                supervisor.start()
                self._supervisor = supervisor
                return True
            finally:
                if lock is not None:
                    lock.release()

    def start_if_enabled(self) -> owner.Job | None:
        """Bring the server back on start when the profile has it on and a model to serve (main boots it
        at every session start); in the background, so a start never waits on it."""
        if not self._settings().runtime().enabled or not self.library.staged_ids():
            return None
        return self._background.thread("local-models-boot", lambda _stop: self._boot_quietly())

    def _boot_quietly(self) -> None:
        try:
            self.ensure_server()
        except (ServerError, OSError, psutil.Error) as error:
            log.warning("managed local runtime unavailable: %s", error)

    def refresh_server(self) -> None:
        """The router reads the models directory when it starts: bounce a server this process (or a dead
        owner) runs so it sees what was added or removed."""
        with self._lock:
            supervisor = self._supervisor
            if supervisor is not None and supervisor.running:
                supervisor.stop()
                self._supervisor = None
            else:
                record = self.runtime.record()
                if record is None or self.runtime.process(record) is None or not self.runtime.owner_dead(record):
                    return
            try:
                self.ensure_server()
            except (ServerError, OSError, psutil.Error) as error:
                log.warning("local runtime refresh failed: %s", error)

    def _refresh_later(self) -> None:
        self._background.thread("local-models-rescan", lambda _stop: self.refresh_server())

    def set_server(self, action: Literal["start", "stop"]) -> None:
        if action == "stop":
            with self._lock:
                supervisor = self._supervisor
                if supervisor is not None:
                    supervisor.stop()
                    self._supervisor = None
                else:
                    record = self.runtime.record()
                    proc = self.runtime.process(record) if record is not None else None
                    if record is not None and proc is not None:
                        if not self.runtime.owner_dead(record):
                            raise LocalModelsError("conflict", "Another Hermes process owns this server, or its "
                                                               "ownership could not be verified")
                        stop_tree(proc)
            self._settings().set_enabled(False)
            return
        self._settings().set_enabled(True)
        try:
            serving = self.ensure_server()
        except (ServerError, OSError) as error:
            raise LocalModelsError("unavailable", str(error)) from None
        if not serving:
            raise LocalModelsError("unavailable", _START_FAILED)

    def _serve_with(self, job: Job, model_id: LocalModelId, failure: str) -> None:
        """Start the server if needed; a router started before *model_id* landed does not know it, so it is
        bounced (its listing is read once, at start)."""
        job.step("starting-server", "Starting the local server")
        if not self.ensure_server():
            raise JobFailed(failure)
        router = self._router()
        if router is None:
            raise JobFailed(failure)
        with contextlib.suppress(httpx.HTTPError, ValueError):
            if model_id not in router.models(timeout=seconds(10)):
                job.step("starting-server", "Refreshing the local server")
                self.refresh_server()

    def eject(self, model_id: LocalModelId) -> None:
        router = self._router()
        if router is None:
            raise LocalModelsError("conflict", "local server is not running")
        try:
            router.unload(model_id)
        except httpx.HTTPError as error:
            raise LocalModelsError("unavailable", str(error)) from None

    # Jobs.

    def _download(self, job: Job, plan: Plan, label: str, draft: Path | None = None) -> None:
        """The model's own files, then its optional draft: a draft that cannot be fetched costs the model
        nothing (it runs without the speed-up)."""
        required = [s for s in plan if s.dest != draft]
        job.step("downloading", f"Downloading {label}")
        run(required, self.library.partials, client=self._client, pause=job.pause, progress=job.progress)
        optional = [s for s in plan if s.dest == draft]
        if optional:
            job.reset_counters()
            job.step("downloading", "Downloading the draft model that speeds up generation")
            try:
                run(optional, self.library.partials, client=self._client, pause=job.pause, progress=job.progress)
            except (TransferError, OSError) as error:
                log.warning("optional download failed; continuing without it: %s", error)

    def _plan(self, entry: Entry, variant: Variant) -> Plan:
        extras = (*entry.companions, *((entry.draft,) if entry.draft is not None else ()))
        plan = [Source(self._url(entry, f), self.library.models / f.local_name, f.size_bytes) for f in variant.files]
        return plan + [Source(self._url(entry, a), self.library.assets / a.local_name, a.size_bytes) for a in extras]

    def _url(self, entry: Entry, asset: Asset) -> str:
        return self.hub.file_url(asset.repo or entry.repo, PurePosixPath(asset.path), asset.revision)

    def _draft_path(self, entry: Entry) -> Path | None:
        draft = entry.draft
        return self.library.assets / draft.local_name if draft is not None else None

    def _target(self, model_id: LocalModelId) -> tuple[Entry, Variant]:
        entry = self.catalog.by_id(model_id)
        if entry is None:
            owner = self.catalog.owner_of(model_id)
            if owner is None:
                raise LocalModelsError("not_found", f"unknown model {model_id}")
            return owner
        if self._engine_too_old(entry.min_engine):
            raise LocalModelsError("conflict", f"{entry.display_name} needs llama.cpp {entry.min_engine} or newer — "
                                               "update the engine first")
        choice = select_variant(entry, self._planning())
        if choice is None:
            raise LocalModelsError("conflict", f"no variant of {entry.id} fits this machine")
        return entry, choice.variant

    def download(self, model_id: LocalModelId) -> Started:
        entry, variant = self._target(model_id)
        plan = self._plan(entry, variant)
        if all(s.dest.is_file() for s in plan):
            return Started(None, variant.model_id, already_downloaded=True)

        def body(job: Job) -> None:
            self._download(job, plan, entry.display_name, self._draft_path(entry))
            job.step("done", f"{entry.display_name} ready")
            self.refresh_server()

        view = self.jobs.start("model-download", f"{entry.display_name} ({variant.quant})", body, model_id=entry.id,
                               resumable=True)
        return Started(view.job_id, variant.model_id)

    def download_browsed(self, repo: str, paths: list[str]) -> Started:
        files = [p for p in paths if p.lower().endswith(".gguf")]
        if not files:
            raise LocalModelsError("invalid", "no .gguf files given")
        model_id = browsed_model_id(files)
        if model_id in self.library.staged_ids():
            return Started(None, model_id, already_downloaded=True)
        plan = [Source(self.hub.file_url(repo, PurePosixPath(p)), self.library.models / PurePosixPath(p).name)
                for p in files]

        def body(job: Job) -> None:
            self._download(job, plan, model_id)
            job.step("done", f"{model_id} ready")
            self.refresh_server()

        view = self.jobs.start("model-download", f"{model_id} (from {repo})", body, model_id=model_id, resumable=True)
        return Started(view.job_id, model_id)

    def install_runtime(self, backend: Backend | Literal["auto"] | None) -> tuple[LocalJobId, Backend, str]:
        requested = backend or self._backend()
        try:
            resolved = self.engines.resolve(requested)
            tag = self.engines.pinned_tag(resolved)
        except EngineError as error:
            raise LocalModelsError("invalid", str(error)) from None

        def body(job: Job) -> None:
            previous = self.installed_engine()
            engine = self._install_engine(job, resolved)
            drafts = self._missing_drafts(engine.tag)
            if drafts:
                job.reset_counters()
                job.step("downloading", "Downloading draft models that speed up generation")
                try:
                    run(drafts, self.library.partials, client=self._client, pause=job.pause, progress=job.progress)
                except (TransferError, OSError) as error:
                    log.warning("optional download failed; continuing without it: %s", error)
            supervisor = self._supervisor
            if supervisor is not None and supervisor.running and (previous != engine or drafts):
                job.step("restarting", "Switching the running server to the pinned build"
                         if previous != engine else "Restarting the local server")
                self.refresh_server()
            job.step("done", f"llama.cpp {tag} ready ({resolved})")

        view = self.jobs.start("runtime-install", f"llama.cpp {tag} ({resolved})", body, resumable=True)
        return view.job_id, resolved, tag

    def _install_engine(self, job: Job, backend: Backend) -> Engine:
        job.step("installing-runtime", "Preparing the pinned local engine")

        def progress(done: int, total: int) -> None:
            if job.phase != "downloading-runtime":
                job.step("downloading-runtime", "Downloading the local engine")
            job.progress(done, total)
            if job.pause.is_set():
                raise Paused("runtime")

        return self.engines.install(backend, progress)

    def _missing_drafts(self, engine_tag: str) -> Plan:
        """Drafts of downloaded models this engine can load but that are not on disk (models downloaded
        before their draft joined the catalog)."""
        staged = set(self.library.staged_ids())
        build = int(engine_tag.removeprefix("b"))
        plan: Plan = []
        for entry in self.catalog.entries:
            draft = entry.draft
            if draft is None or entry.draft_spec_type != "draft-dflash":
                continue
            if not any(v.model_id in staged for v in entry.variants):
                continue
            if entry.draft_min_engine and build < int(entry.draft_min_engine.removeprefix("b")):
                continue
            dest = self.library.assets / draft.local_name
            if not dest.is_file():
                plan.append(Source(self._url(entry, draft), dest, draft.size_bytes))
        return plan

    def _quickstart_target(self, model_id: LocalModelId | None, budget: fit.Budget) -> tuple[Entry, Variant]:
        if model_id:
            entry = self.catalog.by_id(model_id)
            if entry is None:
                raise LocalModelsError("not_found", f"unknown model {model_id}")
            candidates = [entry]
        else:
            picked = self.catalog.recommended(budget, self._eligible(), backend=self._backend())
            if picked is None:
                raise LocalModelsError("conflict", "No automatic recommendation for this machine — open Local Models "
                                                   "to browse or choose a model explicitly")
            candidates = [picked[0], *(e for e in self.catalog.entries if e.id != picked[0].id and e.recommend)]
        for candidate in candidates:
            choice = select_variant(candidate, budget)
            if choice is not None and not self._engine_too_old(candidate.min_engine):
                return candidate, choice.variant
        raise LocalModelsError("conflict", "no catalog model fits this machine — open Local Models to browse for a "
                                           "smaller build")

    def quickstart(self, model_id: LocalModelId | None) -> Started:
        """One job from nothing to a working default: the engine if missing, this machine's build of the
        model if missing, the server, the default. Refusals are answered before anything starts."""
        entry, variant = self._quickstart_target(model_id, self._planning())
        try:
            backend = self.engines.resolve(self._backend())
        except EngineError as error:
            raise LocalModelsError("invalid", str(error)) from None
        need_runtime = self.engines.installed(backend) is None
        plan = [s for s in self._plan(entry, variant) if not s.dest.is_file()]
        need_download = bool(plan)
        download_bytes = sum(s.size for s in plan)
        if not self._quickstart.acquire(blocking=False):
            raise LocalModelsError("conflict", "Setup is already running")
        chosen: list[tuple[Entry, Variant]] = [(entry, variant)]

        def body(job: Job) -> None:
            current_entry, current_variant = chosen[0]
            if need_runtime and self.engines.installed(backend) is None:
                self._install_engine(job, backend)
            if need_runtime:
                # The engine's own device probe sizes some GPUs: price the pick again before any bytes.
                current_entry, current_variant = self._quickstart_target(model_id, self._planning())
                chosen[0] = (current_entry, current_variant)
                job.retarget(current_entry.display_name, current_entry.id)
            pending = [s for s in self._plan(current_entry, current_variant) if not s.dest.is_file()]
            if pending:
                if job.phase != "downloading":
                    job.reset_counters()
                self._download(job, pending, current_entry.display_name, self._draft_path(current_entry))
            self._settings().set_enabled(True)
            self._serve_with(job, current_variant.model_id, "The local server could not start — open Local Models "
                                                            "for details")
            job.step("setting-default", "Making it your default")
            self._settings().assign(current_variant.model_id)
            job.step("done", f"{current_entry.display_name} is ready — new chats use it")

        try:
            view = self.jobs.start("quickstart", entry.display_name, body, model_id=entry.id, resumable=True,
                                   on_exit=self._quickstart.release)
        except BaseException:
            self._quickstart.release()
            raise
        return Started(view.job_id, entry.id, display_name=entry.display_name, needs_runtime=need_runtime,
                       needs_download=need_download, download_bytes=download_bytes)

    def activate(self, model_id: LocalModelId) -> LocalJobId:
        """Make a downloaded model the default for new chats. Nothing loads now: the first message does."""
        if model_id not in self.library.staged_ids():
            raise LocalModelsError("not_found", f"{model_id} is not downloaded")

        def body(job: Job) -> None:
            self._serve_with(job, model_id, _START_FAILED)
            job.step("setting-default", "Making it your default")
            self._settings().set_enabled(True)
            self._settings().assign(model_id)
            job.step("done", f"{model_id} is the default for new chats")

        return self.jobs.start("model-activate", model_id, body, model_id=model_id).job_id

    def pause(self, job_id: LocalJobId) -> bool:
        paused = self.jobs.pause(job_id)
        if paused is None:
            raise LocalModelsError("not_found", "unknown download job")
        return paused

    def resume(self, job_id: LocalJobId) -> bool:
        resumed = self.jobs.resume(job_id)
        if resumed is None:
            raise LocalModelsError("not_found", "unknown download job")
        return resumed

    def job(self, job_id: LocalJobId) -> JobView:
        view = self.jobs.get(job_id)
        if view is None:
            raise LocalModelsError("not_found", "job not found")
        return view

    # Files.

    def delete(self, model_id: LocalModelId) -> None:
        if not self.library.delete(model_id, self.catalog):
            raise LocalModelsError("not_found", "model not found")
        self._refresh_later()

    def sideload(self, path: Path) -> tuple[LocalModelId, bool]:
        if not path.is_file() or path.suffix.lower() != ".gguf":
            raise LocalModelsError("invalid", "Pick a .gguf model file")
        model_id, present = self.library.sideload(path)
        if not present:
            self._refresh_later()
        return model_id, present

    def close(self) -> None:
        """Stop the jobs, then the server this process started (a server another process owns is left)."""
        self.jobs.close()
        self._background.close()
        with self._lock:
            if self._supervisor is not None:
                self._supervisor.stop()
                self._supervisor = None
        if self._own_client:
            self._client.close()


def runtime_settings(enabled: object, backend: object, models_max: object, port: object) -> RuntimeSettings:
    """`local_runtime` values from the config's typed view; an unknown backend reads as `auto`."""
    try:
        chosen = parse_backend(backend)
    except EngineError:
        chosen = "auto"
    return RuntimeSettings(enabled=enabled is True, backend=chosen,
                           models_max=models_max if type(models_max) is int and models_max > 0 else 4,
                           port=port if type(port) is int and 0 <= port < 65536 else 0)

