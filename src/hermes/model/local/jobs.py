"""Long local-model work as jobs: start returns an id, the client polls the job's view.

A job is one worker at a time. A pause is a request the work honours between chunks (`transfer.Paused`);
the job keeps its counters and resumes by running its body again, which skips what is already on disk
and continues partial files. Rate and time left come from a trailing window of samples: a burst reads
as throughput, not a spike, and a parked or settled job shows none.
"""

import collections
import logging
import threading
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from typing import Final, Literal, NewType

from hermes.core.owner import Background, Closed, Stop
from hermes.core.units import Seconds
from hermes.model.local.catalog import LocalModelId
from hermes.model.local.transfer import Paused

log = logging.getLogger(__name__)

LocalJobId = NewType("LocalJobId", str)

type JobKind = Literal["runtime-install", "model-download", "model-activate", "quickstart"]
type JobStatus = Literal["running", "paused", "done", "error"]

DOWNLOAD_PHASES: Final = frozenset({"starting", "installing-runtime", "downloading-runtime", "downloading"})
RATE_WINDOW_S: Final = 8.0
RATE_MIN_ELAPSED_S: Final = 0.5
_RECENT: Final = 20


class JobFailed(Exception):
    """The work failed for a reason the user is shown as is."""


@dataclass(frozen=True, slots=True)
class Rate:
    bytes_per_sec: float
    eta_seconds: int | None
    """None when the total is unknown."""


@dataclass(frozen=True, slots=True)
class Transfer:
    done: int
    total: int | None
    rate: Rate | None
    """None when the transfer is not moving or cannot be measured honestly yet."""

    @property
    def percent(self) -> int | None:
        return min(100, round(self.done / self.total * 100)) if self.total else None


@dataclass(frozen=True, slots=True)
class JobView:
    job_id: LocalJobId
    kind: JobKind
    target: str
    model_id: LocalModelId | None
    status: JobStatus
    phase: str
    detail: str
    transfer: Transfer
    started_at: float
    error: str | None
    pause_requested: bool
    can_pause: bool
    can_resume: bool


def measure(samples: collections.deque[tuple[float, int]], done: int, total: int | None) -> Rate | None:
    """Slope across the window; unknown rather than guessed when it cannot be measured honestly."""
    if not samples:
        return None
    first, first_done = samples[0]
    elapsed = samples[-1][0] - first
    if elapsed < RATE_MIN_ELAPSED_S or done <= first_done:
        return None
    rate = (done - first_done) / elapsed
    return Rate(rate, max(0, round(max(0, total - done) / rate)) if total else None)


class Job:
    """One job's mutable state; every field is read and written under the registry's lock."""

    def __init__(self, registry: Jobs, kind: JobKind, target: str, model_id: LocalModelId | None,
                 body: Callable[[Job], None], resumable: bool, on_exit: Callable[[], None] | None) -> None:
        self.id = LocalJobId(uuid.uuid4().hex[:12])
        self.kind, self.target, self.model_id = kind, target, model_id
        self.status: JobStatus = "running"
        self.phase, self.detail = "starting", ""
        self.total: int | None = None
        self.done = 0
        self.started_at = time.time()
        self.error: str | None = None
        self.pause = threading.Event()
        self.samples: collections.deque[tuple[float, int]] = collections.deque()
        self.resumable = resumable
        self._registry, self._body, self._on_exit = registry, body, on_exit
        self._worker = threading.Lock()

    # Called by the work.

    def step(self, phase: str, detail: str) -> None:
        with self._registry.lock:
            if self.phase in DOWNLOAD_PHASES and phase not in DOWNLOAD_PHASES and self.pause.is_set():
                raise Paused(self.target)
            self.phase, self.detail = phase, detail
            self._registry.changed.notify_all()

    def progress(self, done: int, total: int | None) -> None:
        with self._registry.lock:
            self.done, self.total = done, total or None
            now = self._registry.clock()
            self.samples.append((now, done))
            while len(self.samples) > 1 and now - self.samples[0][0] > RATE_WINDOW_S:
                self.samples.popleft()
            self._registry.changed.notify_all()

    def reset_counters(self) -> None:
        """A new download plan starts its own count (each stage of a setup is its own plan)."""
        with self._registry.lock:
            self.done, self.total = 0, None
            self.samples.clear()

    def retarget(self, target: str, model_id: LocalModelId | None) -> None:
        with self._registry.lock:
            self.target, self.model_id = target, model_id

    # Owned by the registry.

    def view(self) -> JobView:
        running = self.status == "running"
        requested = self.pause.is_set() and running
        rate = measure(self.samples, self.done, self.total) if running else None
        return JobView(
            job_id=self.id, kind=self.kind, target=self.target, model_id=self.model_id, status=self.status,
            phase=self.phase, detail=self.detail, transfer=Transfer(self.done, self.total, rate),
            started_at=self.started_at, error=self.error, pause_requested=requested,
            can_pause=self.resumable and running and self.phase in DOWNLOAD_PHASES and not requested,
            can_resume=self.resumable and self.status == "paused")

    def start(self, *, initial: bool) -> bool:
        if not self._worker.acquire(blocking=False):
            return False
        with self._registry.lock:
            if not initial and self.status != "paused":
                self._worker.release()
                return False
            self.pause.clear()
            self.samples.clear()
            self.status, self.error = "running", None
        try:
            self._registry.background.thread(f"local-models-{self.kind}", self._run)
        except Closed:
            with self._registry.lock:
                self.status, self.error = "error", "Hermes is shutting down"
            self._worker.release()
            return False
        return True

    def _run(self, stop: Stop) -> None:
        status: JobStatus = "error"
        error: str | None = "stopped unexpectedly"
        try:
            self._body(self)
            status, error = "done", None
        except Paused:
            status, error = "paused", None
        except self._registry.failures as failure:
            error = str(failure) or type(failure).__name__
            log.warning("local models %s failed: %s", self.kind, failure)
        finally:
            try:
                if status != "paused" and self._on_exit is not None:
                    self._on_exit()
            finally:
                with self._registry.lock:
                    if status == "done":
                        self.phase = "done"
                    self.status, self.error = status, error
                    self._worker.release()
                    self._registry.changed.notify_all()


class Jobs:
    def __init__(self, failures: tuple[type[Exception], ...] = (), *, clock: Callable[[], float] = time.monotonic
                 ) -> None:
        self.failures: tuple[type[Exception], ...] = (JobFailed, *failures)
        """What a job's work may raise for the user to read; anything else is a bug, logged by the owner."""
        self.lock = threading.RLock()
        self.changed = threading.Condition(self.lock)
        self.clock = clock
        self.background = Background("local-models")
        self._jobs: dict[str, Job] = {}

    def start(self, kind: JobKind, target: str, body: Callable[[Job], None], *, model_id: LocalModelId | None = None,
              resumable: bool = False, on_exit: Callable[[], None] | None = None) -> JobView:
        job = Job(self, kind, target, model_id, body, resumable, on_exit)
        with self.lock:
            self._jobs[job.id] = job
        job.start(initial=True)
        with self.lock:
            return job.view()

    def get(self, job_id: LocalJobId) -> JobView | None:
        with self.lock:
            job = self._jobs.get(job_id)
            return job.view() if job is not None else None

    def wait(self, job_id: LocalJobId, until: Callable[[JobView], bool], timeout: Seconds) -> JobView:
        """The job's view once *until* holds for it; `TimeoutError` when it does not within *timeout*."""
        with self.changed:
            job = self._jobs.get(job_id)
            if job is None:
                raise KeyError(job_id)
            if not self.changed.wait_for(lambda: until(job.view()), timeout):
                raise TimeoutError(f"job {job_id} is {job.view().status} at {job.phase}")
            return job.view()

    def all(self) -> list[JobView]:
        """Running and paused first, then the 20 most recent settled; newest first in each."""
        with self.lock:
            views = sorted((job.view() for job in self._jobs.values()), key=lambda v: -v.started_at)
        active = [v for v in views if v.status in ("running", "paused")]
        settled = [v for v in views if v.status in ("done", "error")][:_RECENT]
        return active + settled

    def pause(self, job_id: LocalJobId) -> bool | None:
        """None for an unknown job; False when it cannot pause now (usually a benign race)."""
        with self.lock:
            job = self._jobs.get(job_id)
            if job is None:
                return None
            if not job.view().can_pause:
                return False
            job.pause.set()
            return True

    def resume(self, job_id: LocalJobId) -> bool | None:
        with self.lock:
            job = self._jobs.get(job_id)
        if job is None:
            return None
        return job.resumable and job.start(initial=False)

    def close(self) -> None:
        """Ask every running job to stop at its next chunk and wait for them."""
        with self.lock:
            for job in self._jobs.values():
                job.pause.set()
        self.background.close()
