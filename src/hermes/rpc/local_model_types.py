"""Local models on the wire: the managed llama.cpp runtime, its catalog, downloads and jobs.

The facts are the ones `main`'s Local Models page shows (its `/api/local-models/*` payloads), already worded
and sized for display, grouped so that what exists together arrives together (a catalog row either fits,
with its build and window, or is too big, with why). Long work answers a job id at once; the page polls
`local_models.jobs`.
"""

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Literal

type LocalBackend = Literal["cuda", "vulkan", "metal", "hip", "cpu"]
type LocalJobKind = Literal["runtime-install", "model-download", "model-activate", "quickstart"]
type LocalJobStatus = Literal["running", "paused", "done", "error"]
type LocalRecommendedReason = Literal["product-default", "best-quality-resident", "speed-gated-quality"]
type LocalFileFit = Literal["fits-gpu", "needs-ram", "too-big", "unknown"]


@dataclass(frozen=True, slots=True, kw_only=True)
class LocalModelFile:
    id: str
    size_bytes: int
    size_label: str


@dataclass(frozen=True, slots=True, kw_only=True)
class LocalPlanned:
    """The window a model is planned to run at on this machine, and whether its weights spill to RAM."""

    window: int
    label: str
    spilled: bool


@dataclass(frozen=True, slots=True, kw_only=True)
class LocalGranted:
    """The window the running server gave a loaded model."""

    window: int
    label: str


@dataclass(frozen=True, slots=True, kw_only=True)
class LocalPlacement:
    planned: LocalPlanned | None = None
    granted: LocalGranted | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class LocalRuntime:
    backend: LocalBackend | None = None
    """The installed engine's backend; None when no engine is installed."""
    tag: str
    """The installed build, else the build an install would bring."""
    configured_tag: str
    update_available: bool


@dataclass(frozen=True, slots=True, kw_only=True)
class LocalServer:
    base_url: str
    loaded: Mapping[str, str] = field(default_factory=dict)
    """Model id -> `loaded`, `ready` or `loading`."""
    placement: Mapping[str, LocalPlacement] = field(default_factory=dict)


@dataclass(frozen=True, slots=True, kw_only=True)
class LocalModelsStatus:
    enabled: bool
    runtime: LocalRuntime
    server: LocalServer | None = None
    """None while no managed server runs."""
    active_model_id: str | None = None
    """The profile's main model when the local server serves it."""
    models: tuple[LocalModelFile, ...] = ()
    models_dir: str


@dataclass(frozen=True, slots=True, kw_only=True)
class LocalGpu:
    name: str
    util_percent: int
    used_bytes: int


@dataclass(frozen=True, slots=True, kw_only=True)
class LocalHardware:
    uma: bool
    vram_total_bytes: int
    vram_usable_bytes: int
    ram_total_bytes: int
    ram_available_bytes: int
    vram_label: str
    gpu: LocalGpu | None = None
    """Live NVIDIA readings; other vendors report none."""


@dataclass(frozen=True, slots=True, kw_only=True)
class LocalDownloaded:
    model_id: str
    quant: str


@dataclass(frozen=True, slots=True, kw_only=True)
class LocalFits:
    kind: Literal["fits"] = "fits"
    model_id: str
    quant: str
    validated: bool
    variant_count: int
    reason: str
    start: LocalPlanned | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class LocalTooBig:
    kind: Literal["too-big"] = "too-big"
    detail: str


@dataclass(frozen=True, slots=True, kw_only=True)
class LocalCatalogModel:
    id: str
    display_name: str
    description: str
    native_context: int
    native_context_label: str
    recommended: LocalRecommendedReason | None = None
    """Why this is the machine's pick; None when it is not."""
    downloaded: LocalDownloaded | None = None
    mtp: bool
    vision: bool
    needs_engine: bool
    min_engine: str
    size_bytes: int
    size_label: str
    fit_summary: str
    fit: LocalFits | LocalTooBig


@dataclass(frozen=True, slots=True, kw_only=True)
class LocalCatalog:
    models: tuple[LocalCatalogModel, ...]


@dataclass(frozen=True, slots=True, kw_only=True)
class LocalRate:
    bytes_per_sec: float
    eta_seconds: int | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class LocalTransfer:
    done: int
    total: int | None = None
    rate: LocalRate | None = None
    """None while the bytes are not moving or cannot be measured honestly yet."""


@dataclass(frozen=True, slots=True, kw_only=True)
class LocalJob:
    job_id: str
    kind: LocalJobKind
    target: str
    model_id: str | None = None
    status: LocalJobStatus
    phase: str
    detail: str
    transfer: LocalTransfer
    started_at: float
    error: str | None = None
    pause_requested: bool
    can_pause: bool
    can_resume: bool


@dataclass(frozen=True, slots=True, kw_only=True)
class LocalJobs:
    jobs: tuple[LocalJob, ...]
    """Running and paused first, then the 20 most recent settled."""


@dataclass(frozen=True, slots=True, kw_only=True)
class LocalJobRef:
    job_id: str


@dataclass(frozen=True, slots=True, kw_only=True)
class LocalModelRef:
    model_id: str


@dataclass(frozen=True, slots=True, kw_only=True)
class LocalInstallRuntime:
    backend: LocalBackend | None = None
    """None: `local_runtime.backend` (auto by default)."""


@dataclass(frozen=True, slots=True, kw_only=True)
class LocalRuntimeStarted:
    job_id: str
    backend: LocalBackend
    tag: str


@dataclass(frozen=True, slots=True, kw_only=True)
class LocalDownloadStarted:
    job_id: str | None = None
    """None when every file is already on disk."""
    model_id: str
    already_downloaded: bool = False


@dataclass(frozen=True, slots=True, kw_only=True)
class LocalDownloadBrowsed:
    repo: str
    paths: tuple[str, ...]
    """One GGUF, or every part of a split one, in order."""


@dataclass(frozen=True, slots=True, kw_only=True)
class LocalQuickstart:
    model_id: str | None = None
    """None: this machine's recommendation."""


@dataclass(frozen=True, slots=True, kw_only=True)
class LocalQuickstartStarted:
    job_id: str
    model_id: str
    display_name: str
    needs_runtime: bool
    needs_download: bool
    download_bytes: int


@dataclass(frozen=True, slots=True, kw_only=True)
class LocalServerAction:
    action: Literal["start", "stop"]


@dataclass(frozen=True, slots=True, kw_only=True)
class LocalJobStarted:
    job_id: str


@dataclass(frozen=True, slots=True, kw_only=True)
class LocalPaused:
    paused: bool
    """False when the job could not pause now (usually it settled first)."""


@dataclass(frozen=True, slots=True, kw_only=True)
class LocalResumed:
    resumed: bool


@dataclass(frozen=True, slots=True, kw_only=True)
class LocalSearch:
    q: str
    limit: int = 20


@dataclass(frozen=True, slots=True, kw_only=True)
class LocalHubHit:
    repo: str
    downloads: int
    likes: int
    updated: str
    gated: bool


@dataclass(frozen=True, slots=True, kw_only=True)
class LocalHubHits:
    hits: tuple[LocalHubHit, ...]


@dataclass(frozen=True, slots=True, kw_only=True)
class LocalRepoRef:
    repo: str


@dataclass(frozen=True, slots=True, kw_only=True)
class LocalFileGroup:
    label: str
    paths: tuple[str, ...]
    total_bytes: int
    fit: LocalFileFit


@dataclass(frozen=True, slots=True, kw_only=True)
class LocalRepoFiles:
    files: tuple[LocalFileGroup, ...]


@dataclass(frozen=True, slots=True, kw_only=True)
class LocalSideload:
    path: str
    """An absolute path to a .gguf on this machine."""


@dataclass(frozen=True, slots=True, kw_only=True)
class LocalSideloaded:
    model_id: str
    already_present: bool = False
