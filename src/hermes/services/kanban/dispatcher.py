"""One dispatcher tick over one board: keep live workers' claims, end the dead ones', land what waits,
then claim ready tasks within the caps and start a worker for each.

What the tick promises (`plans/services.md`, R2.3): a claim is renewed only while its worker is seen
alive on this host and before it expires, so expiry only ever ends a dead or silent holder's claim;
a claim whose worker could not start is released in the same tick; two dispatchers on one board take
turns (the non-blocking dispatch lock), and even without it the claim's compare-and-set keeps one open
run per task. Processes, the clock and the caps are passed in, so a test drives every path.
"""

from __future__ import annotations

import socket
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

from hermes.store.kanban import KanbanStore, Task, TaskStatus
from hermes.store.kanban_workflow import ClaimLock, Epoch, RunId, TaskId
from hermes.store.kanban_writes import DEFAULT_CLAIM_TTL, DEFAULT_FAILURE_LIMIT, BoardWriter, Claim, KanbanRefused


@dataclass(frozen=True, slots=True)
class Worker:
    """A started worker process: its pid and the start time that tells it from a reused pid."""

    pid: int
    started: int | None


class Processes(Protocol):
    """The process table as the dispatcher needs it."""

    def alive(self, worker: Worker) -> bool: ...

    def stop(self, worker: Worker) -> None: ...


class Spawner(Protocol):
    """Starts the worker that runs `task` under `claim`; raises `OSError` when it cannot."""

    def spawn(self, task: Task, claim: Claim) -> Worker: ...


@dataclass(frozen=True, slots=True)
class Caps:
    """`kanban.max_in_progress`, `max_in_progress_per_profile`, `dispatch_profiles`, `--max`."""

    max_in_progress: int | None = None
    per_profile: int | None = None
    profiles: frozenset[str] | None = None
    max_spawn: int | None = None


@dataclass(slots=True)
class TickResult:
    """What one tick did, as `main`'s `DispatchResult` reports it."""

    skipped_locked: bool = False
    renewed: list[TaskId] = field(default_factory=list)
    reclaimed: list[TaskId] = field(default_factory=list)
    promoted: int = 0
    spawned: list[tuple[TaskId, str, int]] = field(default_factory=list)  # (task, assignee, pid)
    spawn_failed: list[TaskId] = field(default_factory=list)
    skipped_unassigned: list[TaskId] = field(default_factory=list)
    skipped_capped: list[TaskId] = field(default_factory=list)


def claimer() -> ClaimLock:
    """`<host>:<pid>`, `main`'s claim lock format (the host prefix tells a local claim)."""
    import os

    return ClaimLock(f"{socket.gethostname() or 'unknown'}:{os.getpid()}")


def _host_prefix(lock: ClaimLock) -> str:
    return lock.split(":", 1)[0] + ":"


def _claim_of(task: Task) -> Claim | None:
    if task.current_run_id is None or task.claim_lock is None or task.claim_expires is None:
        return None
    return Claim(TaskId(task.id), RunId(task.current_run_id), ClaimLock(task.claim_lock), Epoch(task.claim_expires))


@dataclass(frozen=True, slots=True)
class Dispatcher:
    store: KanbanStore
    writer: BoardWriter
    processes: Processes
    spawner: Spawner
    lock: ClaimLock
    ttl: int = DEFAULT_CLAIM_TTL
    failure_limit: int = DEFAULT_FAILURE_LIMIT
    worker_of: Callable[[Task], Worker | None] = lambda task: (
        Worker(task.worker_pid, None) if task.worker_pid else None
    )

    def tick(self, now: int, caps: Caps = Caps(), *, dry_run: bool = False) -> TickResult:
        result = TickResult()
        if not dry_run:
            self._keep_or_end(now, result)
            result.reclaimed += self.writer.expire(now, self.failure_limit)
            result.promoted = self.writer.settle(now)
        self._spawn(now, caps, result, dry_run=dry_run)
        return result

    def _keep_or_end(self, now: int, result: TickResult) -> None:
        """Renew a live local worker's claim in its second half; stop a worker whose claim expired
        anyway (this dispatcher was not running), so its late writes are refused and it does no more."""
        for task in self.store.tasks(status=TaskStatus.RUNNING):
            claim, worker = _claim_of(task), self.worker_of(task)
            if claim is None or worker is None or not claim.lock.startswith(_host_prefix(self.lock)):
                continue
            alive = self.processes.alive(worker)
            if alive and now < claim.expires and claim.expires - now <= self.ttl // 2:
                if self.writer.renew(claim, now, self.ttl) is not None:
                    result.renewed.append(claim.task)
            elif alive and now >= claim.expires:
                self.processes.stop(worker)

    def _spawn(self, now: int, caps: Caps, result: TickResult, *, dry_run: bool) -> None:
        running = self.store.tasks(status=TaskStatus.RUNNING)
        in_progress = len(running)
        per_profile: dict[str, int] = {}
        for task in running:
            if task.assignee:
                per_profile[task.assignee] = per_profile.get(task.assignee, 0) + 1
        for task in self.store.tasks(status=TaskStatus.READY):
            if caps.max_spawn is not None and len(result.spawned) >= caps.max_spawn:
                break
            if caps.max_in_progress is not None and in_progress >= caps.max_in_progress:
                result.skipped_capped.append(TaskId(task.id))
                continue
            if not task.assignee:
                result.skipped_unassigned.append(TaskId(task.id))
                continue
            capped = caps.per_profile is not None and per_profile.get(task.assignee, 0) >= caps.per_profile
            if capped or (caps.profiles is not None and task.assignee not in caps.profiles):
                result.skipped_capped.append(TaskId(task.id))
                continue
            if dry_run:
                result.spawned.append((TaskId(task.id), task.assignee, 0))
                continue
            pid = self._start(task, now, result)
            if pid is not None:
                in_progress += 1
                per_profile[task.assignee] = per_profile.get(task.assignee, 0) + 1

    def _start(self, task: Task, now: int, result: TickResult) -> int | None:
        claim = self.writer.claim(TaskId(task.id), self.lock, now, self.ttl, expect_assignee=task.assignee)
        if claim is None:
            return None  # another dispatcher or a person took it first
        try:
            worker = self.spawner.spawn(task, claim)
        except OSError as error:
            try:
                self.writer.fail(claim.task, "spawn_failed", str(error), now, self.failure_limit, run=claim.run)
            except KanbanRefused:
                pass
            result.spawn_failed.append(claim.task)
            return None
        self.writer.adopt(claim, worker.pid, worker.started, now)
        assert task.assignee is not None
        result.spawned.append((claim.task, task.assignee, worker.pid))
        return worker.pid


def dispatch_lock(board_db: Path) -> Path:
    """`main`'s sidecar: one dispatcher tick per board at a time."""
    return board_db.with_name(board_db.name + ".dispatch.lock")
