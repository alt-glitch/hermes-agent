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
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Protocol

from hermes.core.ids import TaskId, task_id
from hermes.core.units import EpochSeconds, Seconds
from hermes.kanban.guards import wait_for
from hermes.store.kanban import KanbanStore, Task, TaskStatus
from hermes.store.kanban_workflow import ClaimLock
from hermes.store.kanban_writes import (
    DEFAULT_CLAIM_TTL,
    DEFAULT_FAILURE_LIMIT,
    UNVERIFIED_WORKER,
    BoardWriter,
    Claim,
    KanbanRefused,
    claim_of,
)


@dataclass(frozen=True, slots=True)
class Worker:
    """A started worker process: its pid and the fingerprint (start time) that tells it from a reused pid."""

    pid: int
    fingerprint: str = UNVERIFIED_WORKER
    workspace: str = ""
    # The detached child waits for this signal. Losing the adoption race never starts an agent.
    activate: Callable[[], None] | None = None
    abort: Callable[[], None] | None = None


class Processes(Protocol):
    """The process table as the dispatcher needs it."""

    def alive(self, worker: Worker) -> bool: ...

    def stop(self, worker: Worker) -> None: ...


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
class Allow:
    """A set of assignee names; `Allow()` admits every name."""

    names: frozenset[str] | None = None

    def admits(self, name: str | None) -> bool:
        return self.names is None or name in self.names


@dataclass(frozen=True, slots=True)
class Caps:
    """`kanban.max_in_progress`, `max_in_progress_per_profile`, `--max`, `dispatch_profiles` (`profiles`) and
    the profiles installed here (`installed`)."""

    in_progress: Cap = Cap()
    per_profile: Cap = Cap()
    spawns: Cap = Cap()
    profiles: Allow = Allow()
    installed: Allow = Allow()
    default_assignee: str | None = None
    review: bool = True
    stale_seconds: int = 0
    reconcile_orphans: bool = True
    other_running: int = 0
    cooldown: int = 300


@dataclass(slots=True)
class TickResult:
    """What one tick did, as `main`'s `DispatchResult` reports it."""

    paused: bool = False  # the emergency stop held: nothing was spawned
    renewed: list[TaskId] = field(default_factory=list)
    reclaimed: list[TaskId] = field(default_factory=list)
    promoted: int = 0
    spawned: list[tuple[TaskId, str, int]] = field(default_factory=list)  # (task, assignee, pid)
    spawn_failed: list[TaskId] = field(default_factory=list)
    skipped_unassigned: list[TaskId] = field(default_factory=list)
    skipped_capped: list[TaskId] = field(default_factory=list)
    skipped_nonspawnable: list[TaskId] = field(default_factory=list)
    per_profile_capped: list[tuple[TaskId, str, int]] = field(default_factory=list)
    assigned: list[TaskId] = field(default_factory=list)
    auto_blocked: list[TaskId] = field(default_factory=list)
    crashed: list[TaskId] = field(default_factory=list)
    timed_out: list[TaskId] = field(default_factory=list)
    stale: list[TaskId] = field(default_factory=list)
    guarded: list[tuple[TaskId, str]] = field(default_factory=list)
    rate_limited: list[TaskId] = field(default_factory=list)
    reaped: list[TaskId] = field(default_factory=list)
    orphans: list[TaskId] = field(default_factory=list)
    workspaces: dict[TaskId, str] = field(default_factory=dict)
    ready_pending: bool = False
    skipped_locked: bool = False
    memory_pressure: str | None = None


def claimer() -> ClaimLock:
    """`<host>:<pid>`, `main`'s claim lock format (the host prefix tells a local claim)."""
    return ClaimLock(f"{socket.gethostname() or 'unknown'}:{os.getpid()}")


def _host_prefix(lock: ClaimLock) -> str:
    return lock.split(":", 1)[0] + ":"


def recorded_worker(task: Task) -> Worker | None:
    if not task.worker_pid:
        return None
    return Worker(task.worker_pid, str(task.worker_started_at or UNVERIFIED_WORKER))


NO_CAPS = Caps()
NEVER_HELD = NeverHeld()


@dataclass(frozen=True, slots=True)
class Dispatcher:
    store: KanbanStore
    writer: BoardWriter
    processes: Processes
    spawner: Spawner
    lock: ClaimLock
    ttl: Seconds = DEFAULT_CLAIM_TTL
    failure_limit: int = DEFAULT_FAILURE_LIMIT
    worker_of: Callable[[Task], Worker | None] = recorded_worker
    pause: Hold = NEVER_HELD

    def tick(self, now: EpochSeconds, caps: Caps = NO_CAPS, *, dry_run: bool = False) -> TickResult:
        """While the emergency stop is held the tick still keeps live workers' claims and ends dead
        ones (in-flight work is never touched, and a live worker's claim must not lapse during the
        pause), but starts nothing."""
        result = TickResult()
        if not dry_run:
            self._reap(now, result)
            live = self._keep_or_end(now, caps, result)
            result.reclaimed += self.writer.expire(now, self.failure_limit, live=live)
            result.promoted = self.writer.settle(now, self.failure_limit)
        if self.pause.held():
            result.paused = True
            return result
        self._spawn(now, caps, result, dry_run=dry_run)
        return result

    def _reap(self, now: EpochSeconds, result: TickResult) -> None:
        """Leave two minutes for finalizing a handoff before stopping a worker that outlived it."""
        for ended in self.store.ended_workers(int(now) - 120):
            if ended.pid == os.getpid() or not ended.lock.startswith(_host_prefix(self.lock)):
                continue
            worker = Worker(ended.pid, ended.fingerprint)
            alive = self.processes.alive(worker)
            if alive:
                self.processes.stop(worker)
                if self.processes.alive(worker):
                    continue
                result.reaped.append(task_id(ended.task))
            self.writer.retire(ended, now, stopped=alive)

    def _keep_or_end(self, now: EpochSeconds, caps: Caps, result: TickResult) -> frozenset[TaskId]:
        """Measure runtime from this attempt's start. Another host's pid never identifies a local process."""
        live: set[TaskId] = set()
        for task in self.store.tasks(status=TaskStatus.RUNNING):
            claim, worker = claim_of(task), self.worker_of(task)
            if task.claim_lock and not task.claim_lock.startswith(_host_prefix(self.lock)):
                continue
            alive = worker is not None and self.processes.alive(worker)
            if claim is None:
                if caps.reconcile_orphans and not alive:
                    with contextlib.suppress(KanbanRefused):
                        BoardWriter(self.store.db, expected=task).fail(
                            task_id(task.id), "orphaned", "missing claim", now, self.failure_limit
                        )
                        result.orphans.append(task_id(task.id))
                continue
            if worker is None:
                continue  # manually claimed, or still being started
            if now >= claim.expires:
                if alive:
                    self.processes.stop(worker)
                    if self.processes.alive(worker):
                        live.add(claim.task)
                continue
            if not alive:
                self._failed(claim, "crashed", "worker exited without a handoff", now, result)
                continue
            if task.max_runtime_seconds or caps.stale_seconds:
                run = next((row for row in reversed(self.store.runs(task.id)) if row.id == claim.run), None)
                if run is None:
                    continue
                age = now - run.started_at
                stale = not run.last_heartbeat_at or now - run.last_heartbeat_at >= 3600
                timeout = bool(run.max_runtime_seconds and age >= run.max_runtime_seconds)
                if timeout or (0 < caps.stale_seconds <= age and stale):
                    self.processes.stop(worker)
                    if not self.processes.alive(worker):
                        reason = "timed_out" if timeout else "stale"
                        self._failed(claim, reason, "runtime limit" if timeout else "heartbeat overdue", now, result)
                    continue
            if claim.expires - now <= self.ttl / 2 and self.writer.renew(claim, now, self.ttl) is not None:
                result.renewed.append(claim.task)
        return frozenset(live)

    def _failed(self, claim: Claim, outcome: str, reason: str, now: EpochSeconds, result: TickResult) -> None:
        with contextlib.suppress(KanbanRefused):
            status = self.writer.fail(claim.task, outcome, reason, now, self.failure_limit, run=claim.run)
            if status == TaskStatus.BLOCKED:
                result.auto_blocked.append(claim.task)
            if outcome == "crashed":
                result.crashed.append(claim.task)
            elif outcome == "stale":
                result.stale.append(claim.task)
            elif outcome == "timed_out":
                result.timed_out.append(claim.task)
            else:
                result.spawn_failed.append(claim.task)
            if outcome != "spawn_failed":
                result.reclaimed.append(claim.task)

    def _spawn(self, now: EpochSeconds, caps: Caps, result: TickResult, *, dry_run: bool) -> None:
        running = self.store.tasks(status=TaskStatus.RUNNING)
        in_progress = len(running) + caps.other_running
        per_profile: dict[str, int] = {}
        for task in running:
            if task.assignee:
                per_profile[task.assignee] = per_profile.get(task.assignee, 0) + 1

        ready = self.store.tasks(status=TaskStatus.READY)
        reviews = self.store.tasks(status=TaskStatus.REVIEW) if caps.review else []
        # A busy implementation queue must leave room for reviews. Give one review first refusal.
        candidates = [*reviews[:1], *ready, *reviews[1:]]
        for task in candidates:
            if caps.spawns.reached(len(running) + len(result.spawned)) or caps.in_progress.reached(in_progress):
                break
            tid = task_id(task.id)
            if tid in result.crashed or tid in result.timed_out or tid in result.stale:
                continue  # wait one tick before retrying a failed worker
            assignee = task.assignee or (caps.default_assignee if task.status == TaskStatus.READY else None)
            if not assignee:
                result.skipped_unassigned.append(tid)
                continue
            if not caps.profiles.admits(assignee) or not caps.installed.admits(assignee):
                if not caps.profiles.admits(assignee):
                    result.skipped_capped.append(tid)
                result.skipped_nonspawnable.append(tid)
                if not dry_run:
                    self.writer.deferred(tid, "skipped_nonspawnable", {"assignee": assignee}, now)
                continue
            count = per_profile.get(assignee, 0)
            if caps.per_profile.reached(count):
                result.per_profile_capped.append((tid, assignee, count))
                continue
            if reason := wait_for(self.store, task, now, caps.cooldown):
                result.guarded.append((tid, reason))
                if reason == "rate_limit_cooldown":
                    result.rate_limited.append(tid)
                if not dry_run:
                    self.writer.deferred(tid, "respawn_guarded", {"reason": reason}, now)
                continue
            if not task.assignee:
                if not dry_run:
                    try:
                        BoardWriter(self.store.db, expected=task).assign(tid, assignee, now, default=True)
                    except KanbanRefused:
                        continue
                result.assigned.append(tid)
                task = replace(task, assignee=assignee)
            if dry_run:
                result.spawned.append((tid, assignee, 0))
            elif not self._start(task, assignee, now, result):
                continue
            in_progress += 1
            per_profile[assignee] = count + 1

    def _start(self, task: Task, assignee: str, now: EpochSeconds, result: TickResult) -> bool:
        claim = self.writer.claim(
            task_id(task.id),
            self.lock,
            now,
            self.ttl,
            expect_assignee=assignee,
            review=task.status == TaskStatus.REVIEW,
        )
        if claim is None:
            return False
        fresh = self.store.task(claim.task)
        if fresh is None or fresh.current_run_id != claim.run:
            return False
        if task.status == TaskStatus.REVIEW:
            fresh = replace(fresh, skills=tuple(dict.fromkeys([*(fresh.skills or ()), "sdlc-review"])))
        try:
            worker = self.spawner.spawn(fresh, claim)
            try:
                self.writer.adopt(claim, worker.pid, worker.fingerprint, now)
                if worker.activate:
                    worker.activate()
            except BaseException:
                if worker.abort:
                    with contextlib.suppress(OSError):
                        worker.abort()
                self.processes.stop(worker)
                raise
        except (OSError, ValueError, KanbanRefused) as error:
            self._failed(claim, "spawn_failed", str(error), now, result)
            return False
        result.spawned.append((claim.task, assignee, worker.pid))
        result.workspaces[claim.task] = worker.workspace
        return True


def dispatch_lock(board_db: Path) -> Path:
    """`main`'s sidecar: one dispatcher tick per board at a time."""
    return board_db.with_name(board_db.name + ".dispatch.lock")
