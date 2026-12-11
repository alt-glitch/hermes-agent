"""One dispatcher tick over one board: keep live workers' claims, end the dead ones', land what waits,
then claim ready tasks within the caps and start a worker for each.

What the tick promises (`plans/services.md`, R2.3): a claim is renewed only while its worker is seen
alive on this host and before it expires, so expiry only ever ends a dead or silent holder's claim;
a claim whose worker could not start is released in the same tick; two dispatchers on one board take
turns (the non-blocking dispatch lock), and even without it the claim's compare-and-set keeps one open
run per task. Processes, the clock and the caps are passed in, so a test drives every path.
"""

import contextlib
import os
import socket
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

from hermes.core.ids import TaskId, task_id
from hermes.core.units import EpochSeconds, Seconds
from hermes.store.kanban import KanbanStore, Task, TaskStatus
from hermes.store.kanban_claims import ClaimWriter
from hermes.store.kanban_transaction import (
    DEFAULT_CLAIM_TTL,
    DEFAULT_FAILURE_LIMIT,
    UNVERIFIED_WORKER,
    Claim,
    KanbanRefused,
    claim_of,
)
from hermes.store.kanban_workflow import ClaimLock
from hermes.store.kanban_writes import BoardWriter


@dataclass(frozen=True, slots=True)
class Worker:
    """A started worker process: its pid and the fingerprint (start time) that tells it from a reused pid."""

    pid: int
    fingerprint: str = UNVERIFIED_WORKER
    workspace: str = ""  # where it runs (shown by `kanban dispatch`)


class Processes(Protocol):
    """The process table as the dispatcher needs it."""

    def alive(self, worker: Worker) -> bool: ...

    def stop(self, worker: Worker) -> None: ...

    def claimer_alive(self, lock: ClaimLock) -> bool:
        """The process that made a claim (`<host>:<pid>`) still runs; True when it cannot tell."""
        ...


class Hold(Protocol):
    """The emergency stop as the tick sees it (`hermes.core.estop.Gate`): True while paused."""

    def held(self) -> bool: ...


class NeverHeld:
    def held(self) -> bool:
        return False


class Spawner(Protocol):
    """Starts the worker that runs `task` under `claim`; raises `OSError` when it cannot."""

    def spawn(self, task: Task, claim: Claim) -> Worker: ...


@dataclass(frozen=True, slots=True)
class Cap:
    """A limit on a count; `Cap()` is no limit."""

    limit: int | None = None

    def reached(self, count: int) -> bool:
        return self.limit is not None and count >= self.limit


@dataclass(frozen=True, slots=True)
class Caps:
    """`kanban.max_in_progress`, `max_in_progress_per_profile`, `--max` and `dispatch_profiles` (None: every
    profile)."""

    in_progress: Cap = Cap()
    per_profile: Cap = Cap()
    spawns: Cap = Cap()
    profiles: frozenset[str] | None = None


@dataclass(slots=True)
class TickResult:
    """What one tick did, as `main`'s `DispatchResult` reports it."""

    paused: bool = False  # the emergency stop held: nothing was spawned
    renewed: list[TaskId] = field(default_factory=list)
    reclaimed: list[TaskId] = field(default_factory=list)
    crashed: list[TaskId] = field(default_factory=list)  # the worker died holding its claim
    orphaned: list[TaskId] = field(default_factory=list)  # the claimer died before a worker started
    promoted: int = 0
    spawned: list[tuple[TaskId, str, Worker]] = field(default_factory=list)  # (task, assignee, worker)
    spawn_failed: list[TaskId] = field(default_factory=list)
    skipped_unassigned: list[TaskId] = field(default_factory=list)
    skipped_capped: list[TaskId] = field(default_factory=list)
    skipped_nonspawnable: list[TaskId] = field(default_factory=list)  # an assignee that is no profile here


def claimer() -> ClaimLock:
    """`<host>:<pid>`, `main`'s claim lock format (the host prefix tells a local claim)."""
    return ClaimLock(f"{socket.gethostname() or 'unknown'}:{os.getpid()}")


def _host_prefix(lock: ClaimLock) -> str:
    return lock.split(":", 1)[0] + ":"


def recorded_worker(task: Task) -> Worker | None:
    """The worker a running row names, without its fingerprint (a stand-in process table's view)."""
    return Worker(task.worker_pid) if task.worker_pid else None


NO_CAPS = Caps()
NEVER_HELD = NeverHeld()


@dataclass(frozen=True, slots=True)
class Dispatcher:
    store: KanbanStore
    processes: Processes
    spawner: Spawner
    lock: ClaimLock
    ttl: Seconds = DEFAULT_CLAIM_TTL
    failure_limit: int = DEFAULT_FAILURE_LIMIT
    worker_of: Callable[[Task], Worker | None] = recorded_worker
    pause: Hold = NEVER_HELD
    spawnable: Callable[[str], bool] = lambda assignee: True

    @property
    def claims(self) -> ClaimWriter:
        return ClaimWriter(self.store.db)

    @property
    def board(self) -> BoardWriter:
        return BoardWriter(self.store.db)

    def tick(self, now: EpochSeconds, caps: Caps = NO_CAPS, *, dry_run: bool = False) -> TickResult:
        """While the emergency stop is held the tick still keeps live workers' claims and ends dead
        ones (in-flight work is never touched, and a live worker's claim must not lapse during the
        pause), but starts nothing."""
        result = TickResult()
        if not dry_run:
            self._keep_or_end(now, result)
            result.reclaimed += self.claims.expire(now, self.failure_limit)
            result.promoted = self.board.settle(now, self.failure_limit)
        if self.pause.held():
            result.paused = True
            return result
        self._spawn(now, caps, result, dry_run=dry_run)
        return result

    def _keep_or_end(self, now: EpochSeconds, result: TickResult) -> None:
        """For each claim made on this host: renew a live worker's in its second half; stop a worker whose
        claim expired anyway (this dispatcher was not running), so its late writes are refused and it does
        no more; book a worker that died holding its claim as crashed; and release a claim whose claimer
        died before any worker started (no worker recorded a full claim-life later than a spawn takes)."""
        for task in self.store.tasks(status=TaskStatus.RUNNING):
            claim = claim_of(task)
            if claim is None or not claim.lock.startswith(_host_prefix(self.lock)):
                continue
            worker = self.worker_of(task)
            if worker is None:
                if claim.lock != self.lock and not self.processes.claimer_alive(claim.lock):
                    self._orphaned(claim, now, result)
                continue
            alive = self.processes.alive(worker)
            if alive and now < claim.expires and claim.expires - now <= self.ttl / 2:
                if self.claims.renew(claim, now, self.ttl) is not None:
                    result.renewed.append(claim.task)
            elif alive and now >= claim.expires:
                self.processes.stop(worker)
            elif not alive and now < claim.expires:
                error = f"pid {worker.pid} not alive"
                detail: dict[str, object] = {"pid": worker.pid, "claimer": claim.lock}
                with contextlib.suppress(KanbanRefused):
                    self.claims.fail(claim.task, "crashed", error, now, self.failure_limit, claim.run, detail)
                    result.crashed.append(claim.task)

    def _orphaned(self, claim: Claim, now: EpochSeconds, result: TickResult) -> None:
        error = f"claimer {claim.lock} stopped before its worker started"
        with contextlib.suppress(KanbanRefused):
            self.claims.fail(claim.task, "spawn_failed", error, now, self.failure_limit, claim.run, {})
            result.orphaned.append(claim.task)

    def _spawn(self, now: EpochSeconds, caps: Caps, result: TickResult, *, dry_run: bool) -> None:
        running = self.store.tasks(status=TaskStatus.RUNNING)
        in_progress = len(running)
        per_profile: dict[str, int] = {}
        for task in running:
            if task.assignee:
                per_profile[task.assignee] = per_profile.get(task.assignee, 0) + 1
        for task in self.store.tasks(status=TaskStatus.READY):
            if caps.spawns.reached(len(result.spawned)):
                break
            if caps.in_progress.reached(in_progress):
                result.skipped_capped.append(task_id(task.id))
                continue
            if not task.assignee:
                result.skipped_unassigned.append(task_id(task.id))
                continue
            if not self.spawnable(task.assignee):
                result.skipped_nonspawnable.append(task_id(task.id))
                continue
            capped = caps.per_profile.reached(per_profile.get(task.assignee, 0))
            if capped or (caps.profiles is not None and task.assignee not in caps.profiles):
                result.skipped_capped.append(task_id(task.id))
                continue
            if dry_run:
                result.spawned.append((task_id(task.id), task.assignee, Worker(0)))
                continue
            if self._start(task, task.assignee, now, result):
                in_progress += 1
                per_profile[task.assignee] = per_profile.get(task.assignee, 0) + 1

    def _start(self, task: Task, assignee: str, now: EpochSeconds, result: TickResult) -> bool:
        claim = self.claims.claim(task_id(task.id), self.lock, now, self.ttl, expect_assignee=assignee)
        if claim is None:
            return False  # another dispatcher or a person took it first
        try:
            worker = self.spawner.spawn(task, claim)
        except OSError as error:
            with contextlib.suppress(KanbanRefused):
                self.claims.fail(claim.task, "spawn_failed", str(error), now, self.failure_limit, run=claim.run)
            result.spawn_failed.append(claim.task)
            return False
        try:
            self.claims.adopt(claim, worker.pid, worker.fingerprint, now)
        except KanbanRefused:
            # The claim ended between the spawn and now (a person reclaimed it): the worker must not run.
            self.processes.stop(worker)
            return False
        result.spawned.append((claim.task, assignee, worker))
        return True


def dispatch_lock(board_db: Path) -> Path:
    """`main`'s sidecar: one dispatcher tick per board at a time."""
    return board_db.with_name(board_db.name + ".dispatch.lock")
