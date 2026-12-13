"""Local models for the desktop's Local Models page: one `LocalModels` per server process, built on first
use and closed with the server (which stops a router it started).

The profile this server serves owns the default model and `local_runtime.enabled`; `ProfileSettings`
writes them through the same config verbs as the settings pages and tells clients the keys changed.
`HF_ENDPOINT`, Hugging Face's own setting for a mirror, points browsing and downloads elsewhere.
"""

import dataclasses
import logging
from collections.abc import Mapping
from pathlib import Path
from typing import TYPE_CHECKING, Final

from hermes.core.config import layers
from hermes.core.config.views import LocalRuntimeSection
from hermes.model.local import hardware
from hermes.model.local.catalog import LocalModelId, local_model_id
from hermes.model.local.engine import Engines
from hermes.model.local.hardware import Hardware
from hermes.model.local.jobs import JobView, LocalJobId
from hermes.model.local.server import LLAMACPP_ALIASES
from hermes.model.local.service import (
    CatalogRow,
    ErrorKind,
    Fits,
    LocalModels,
    LocalModelsError,
    Placement,
    Planned,
    RuntimeSettings,
    TooBig,
    gb_label,
    runtime_settings,
)
from hermes.rpc import local_model_types as lm
from hermes.rpc import methods as m
from hermes.rpc.handlers import config_files, endpoints
from hermes.rpc.server import Call, Fail, Handlers
from pm import Layout

if TYPE_CHECKING:
    from _typeshed import DataclassInstance

    from hermes.core.config.yaml import Document
    from hermes.rpc.assembly import Services

log = logging.getLogger(__name__)

_FAILS: Final[Mapping[ErrorKind, m.ErrorKind]] = {
    "not_found": "not_found", "conflict": "conflict", "invalid": "invalid_params", "unavailable": "unsupported"}


def register(handlers: Handlers[Services]) -> None:
    handlers.add(m.LOCAL_MODELS_STATUS)(status)
    handlers.add(m.LOCAL_MODELS_HARDWARE)(hardware_facts)
    handlers.add(m.LOCAL_MODELS_CATALOG)(catalog)
    handlers.add(m.LOCAL_MODELS_JOBS)(jobs)
    handlers.add(m.LOCAL_MODELS_JOB)(job)
    handlers.add(m.LOCAL_MODELS_INSTALL_RUNTIME)(install_runtime)
    handlers.add(m.LOCAL_MODELS_DOWNLOAD)(download)
    handlers.add(m.LOCAL_MODELS_DOWNLOAD_BROWSED)(download_browsed)
    handlers.add(m.LOCAL_MODELS_PAUSE)(pause)
    handlers.add(m.LOCAL_MODELS_RESUME)(resume)
    handlers.add(m.LOCAL_MODELS_DELETE)(delete)
    handlers.add(m.LOCAL_MODELS_QUICKSTART)(quickstart)
    handlers.add(m.LOCAL_MODELS_SERVER)(server)
    handlers.add(m.LOCAL_MODELS_EJECT)(eject)
    handlers.add(m.LOCAL_MODELS_ACTIVATE)(activate)
    handlers.add(m.LOCAL_MODELS_SEARCH)(search)
    handlers.add(m.LOCAL_MODELS_SEARCH_FILES)(search_files)
    handlers.add(m.LOCAL_MODELS_SIDELOAD)(sideload)


class ProfileSettings:
    """`Settings` for the profile one server serves."""

    def __init__(self, services: Services) -> None:
        self._services = services

    def _merged(self) -> dict[str, object]:
        return config_files.read(self._services.home).merged

    def runtime(self) -> RuntimeSettings:
        view = LocalRuntimeSection.of(self._merged())
        return runtime_settings(view.enabled, view.backend, view.models_max, view.port)

    def set_enabled(self, enabled: bool) -> None:
        config_files.write(self._services.home, lambda doc: doc.set(("local_runtime", "enabled"), enabled))
        config_files.changed(self._services, "local_runtime.enabled")

    def assign(self, model_id: LocalModelId) -> None:
        def change(doc: Document) -> None:
            current = layers.canonical_model(dict(doc.data)).get("model")
            previous = current.get("provider") if isinstance(current, dict) else None
            if previous not in LLAMACPP_ALIASES:
                endpoints.clear_model_route(doc, clear_context=False)
            doc.set(("model", "default"), model_id)
            doc.set(("model", "provider"), "llamacpp")

        config_files.write(self._services.home, change)
        config_files.changed(self._services, "model.default", "model.provider")

    def active_model(self) -> LocalModelId | None:
        section = layers.canonical_model(self._merged()).get("model")
        provider = str(section.get("provider") or "").strip().lower() if isinstance(section, dict) else ""
        if not isinstance(section, dict) or provider not in LLAMACPP_ALIASES:
            return None
        name = str(section.get("default") or section.get("name") or "").strip()
        return LocalModelId(name) if name else None


def owner(services: Services) -> LocalModels:
    with services.local_models_lock:
        if services.local_models is None:
            home = services.home
            environ = config_files.environ(home)
            layout = Layout.resolve({**environ, "HERMES_HOME": str(home.path)})
            settings = ProfileSettings(services)
            services.local_models = LocalModels(
                home.root, lambda: settings, Engines(layout, hardware.gpu_vendor), environ=environ,
                hub_endpoint=environ.get("HF_ENDPOINT", "").strip() or None)
        return services.local_models


def autostart(services: Services) -> None:
    """At server start: the managed server comes back when this profile has it on (`local_runtime.enabled`).
    An unreadable config.yaml starts nothing here; the settings verbs report it."""
    try:
        owner(services).start_if_enabled()
    except Fail as refused:
        log.warning("local models not started: %s", refused.message)


def _models(call: Call[Services]) -> LocalModels:
    return owner(call.services)


def _model_id(raw: str) -> LocalModelId:
    try:
        return local_model_id(raw)
    except ValueError as error:
        raise Fail("invalid_params", str(error), path="$.model_id") from None


def _fail(error: LocalModelsError) -> Fail:
    return Fail(_FAILS[error.kind], str(error))


def _wire[T: DataclassInstance](cls: type[T], value: object) -> T:
    """A service record as its wire twin of the same field names."""
    return cls(**{f.name: getattr(value, f.name) for f in dataclasses.fields(cls)})


def _planned(value: Planned | None) -> lm.LocalPlanned | None:
    return _wire(lm.LocalPlanned, value) if value is not None else None


def _job(view: JobView) -> lm.LocalJob:
    moved = view.transfer
    rate = None if moved.rate is None else lm.LocalRate(bytes_per_sec=moved.rate.bytes_per_sec,
                                                        eta_seconds=moved.rate.eta_seconds)
    return lm.LocalJob(
        job_id=view.job_id, kind=view.kind, target=view.target, model_id=view.model_id, status=view.status,
        phase=view.phase, detail=view.detail, transfer=lm.LocalTransfer(done=moved.done, total=moved.total, rate=rate),
        started_at=view.started_at, error=view.error, pause_requested=view.pause_requested, can_pause=view.can_pause,
        can_resume=view.can_resume)


def _placement(value: Placement) -> lm.LocalPlacement:
    granted = value.granted
    return lm.LocalPlacement(planned=_planned(value.planned),
                             granted=_wire(lm.LocalGranted, granted) if granted is not None else None)


def status(call: Call[Services], params: m.Empty) -> lm.LocalModelsStatus:
    found = _models(call).status()
    serving = found.server
    server = None if serving is None else lm.LocalServer(
        base_url=serving.base_url, loaded=dict(serving.loaded),
        placement={k: _placement(v) for k, v in serving.placement.items()})
    return lm.LocalModelsStatus(enabled=found.enabled, runtime=_wire(lm.LocalRuntime, found.runtime), server=server,
                                active_model_id=found.active_model_id,
                                models=tuple(_wire(lm.LocalModelFile, row) for row in found.models),
                                models_dir=str(found.models_dir))


def hardware_facts(call: Call[Services], params: m.Empty) -> lm.LocalHardware:
    facts: Hardware = _models(call).hardware_facts()
    budget, gpu = facts.budget, facts.gpu
    return lm.LocalHardware(
        uma=budget.uma, vram_total_bytes=budget.total_device, vram_usable_bytes=budget.usable_vram,
        ram_total_bytes=facts.ram_total, ram_available_bytes=facts.ram_available,
        vram_label=gb_label(budget.total_device),
        gpu=lm.LocalGpu(name=gpu.name, util_percent=gpu.util_percent, used_bytes=gpu.used) if gpu else None)


def _row(row: CatalogRow) -> lm.LocalCatalogModel:
    verdict = row.fit
    fit: lm.LocalFits | lm.LocalTooBig
    match verdict:
        case Fits():
            fit = lm.LocalFits(model_id=verdict.model_id, quant=verdict.quant, validated=verdict.validated,
                               variant_count=verdict.variant_count, reason=verdict.reason,
                               start=_planned(verdict.start))
        case TooBig():
            fit = lm.LocalTooBig(detail=verdict.detail)
    downloaded = row.downloaded
    return lm.LocalCatalogModel(
        id=row.id, display_name=row.display_name, description=row.description, native_context=row.native_context,
        native_context_label=row.native_context_label, recommended=row.recommended,
        downloaded=_wire(lm.LocalDownloaded, downloaded) if downloaded is not None else None, mtp=row.mtp,
        vision=row.vision, needs_engine=row.needs_engine, min_engine=row.min_engine, size_bytes=row.size_bytes,
        size_label=row.size_label, fit_summary=row.fit_summary, fit=fit)


def catalog(call: Call[Services], params: m.Empty) -> lm.LocalCatalog:
    return lm.LocalCatalog(models=tuple(_row(row) for row in _models(call).catalog_rows()))


def jobs(call: Call[Services], params: m.Empty) -> lm.LocalJobs:
    return lm.LocalJobs(jobs=tuple(_job(view) for view in _models(call).jobs.all()))


def job(call: Call[Services], params: lm.LocalJobRef) -> lm.LocalJob:
    try:
        return _job(_models(call).job(LocalJobId(params.job_id)))
    except LocalModelsError as error:
        raise _fail(error) from None


def install_runtime(call: Call[Services], params: lm.LocalInstallRuntime) -> lm.LocalRuntimeStarted:
    try:
        job_id, backend, tag = _models(call).install_runtime(params.backend)
    except LocalModelsError as error:
        raise _fail(error) from None
    return lm.LocalRuntimeStarted(job_id=job_id, backend=backend, tag=tag)


def download(call: Call[Services], params: lm.LocalModelRef) -> lm.LocalDownloadStarted:
    try:
        started = _models(call).download(_model_id(params.model_id))
    except LocalModelsError as error:
        raise _fail(error) from None
    return lm.LocalDownloadStarted(job_id=started.job_id, model_id=started.model_id,
                              already_downloaded=started.already_downloaded)


def download_browsed(call: Call[Services], params: lm.LocalDownloadBrowsed) -> lm.LocalDownloadStarted:
    try:
        started = _models(call).download_browsed(params.repo, list(params.paths))
    except LocalModelsError as error:
        raise _fail(error) from None
    return lm.LocalDownloadStarted(job_id=started.job_id, model_id=started.model_id,
                              already_downloaded=started.already_downloaded)


def pause(call: Call[Services], params: lm.LocalJobRef) -> lm.LocalPaused:
    try:
        return lm.LocalPaused(paused=_models(call).pause(LocalJobId(params.job_id)))
    except LocalModelsError as error:
        raise _fail(error) from None


def resume(call: Call[Services], params: lm.LocalJobRef) -> lm.LocalResumed:
    try:
        return lm.LocalResumed(resumed=_models(call).resume(LocalJobId(params.job_id)))
    except LocalModelsError as error:
        raise _fail(error) from None


def delete(call: Call[Services], params: lm.LocalModelRef) -> m.Ok:
    try:
        _models(call).delete(_model_id(params.model_id))
    except LocalModelsError as error:
        raise _fail(error) from None
    return m.Ok()


def quickstart(call: Call[Services], params: lm.LocalQuickstart) -> lm.LocalQuickstartStarted:
    try:
        started = _models(call).quickstart(_model_id(params.model_id) if params.model_id else None)
    except LocalModelsError as error:
        raise _fail(error) from None
    if started.job_id is None:
        raise Fail("internal", "setup did not start")
    return lm.LocalQuickstartStarted(job_id=started.job_id, model_id=started.model_id,
                                     display_name=started.display_name, needs_runtime=started.needs_runtime,
                                     needs_download=started.needs_download, download_bytes=started.download_bytes)


def server(call: Call[Services], params: lm.LocalServerAction) -> m.Ok:
    try:
        _models(call).set_server(params.action)
    except LocalModelsError as error:
        raise _fail(error) from None
    return m.Ok()


def eject(call: Call[Services], params: lm.LocalModelRef) -> m.Ok:
    try:
        _models(call).eject(_model_id(params.model_id))
    except LocalModelsError as error:
        raise _fail(error) from None
    return m.Ok()


def activate(call: Call[Services], params: lm.LocalModelRef) -> lm.LocalJobStarted:
    try:
        return lm.LocalJobStarted(job_id=_models(call).activate(_model_id(params.model_id)))
    except LocalModelsError as error:
        raise _fail(error) from None


def search(call: Call[Services], params: lm.LocalSearch) -> lm.LocalHubHits:
    try:
        hits = _models(call).search(params.q, params.limit)
    except LocalModelsError as error:
        raise _fail(error) from None
    return lm.LocalHubHits(hits=tuple(_wire(lm.LocalHubHit, hit) for hit in hits))


def search_files(call: Call[Services], params: lm.LocalRepoRef) -> lm.LocalRepoFiles:
    try:
        groups = _models(call).repo_files(params.repo)
    except LocalModelsError as error:
        raise _fail(error) from None
    return lm.LocalRepoFiles(files=tuple(_wire(lm.LocalFileGroup, group) for group in groups))


def sideload(call: Call[Services], params: lm.LocalSideload) -> lm.LocalSideloaded:
    try:
        model_id, present = _models(call).sideload(Path(params.path))
    except LocalModelsError as error:
        raise _fail(error) from None
    return lm.LocalSideloaded(model_id=model_id, already_present=present)
