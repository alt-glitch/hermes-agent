"""What happened to each occurrence: the execution ledger's records and the operations cron needs.

An occurrence of a job is `(job_id, scheduled instant)`. It has at most one row in
`cron/executions.db` (`main`'s table, unchanged), and that row is the only place "this occurrence is
taken" is recorded (formal/cron_occurrence, design rule). Its life:

    (none) --claim--> claimed --start--> running --finish--> completed | failed
    (none) --miss---> missed                     \\--settle--> unknown (holder dead or silent)
    claimed --reclaim (new id)--> claimed        claimed|running --cancel--> cancelled
    claimed --abandon--> missed (holder died before starting, past the grace)
    unknown --finish (same id)--> completed | failed

Every arrow is one compare-and-set write: it names the row id and the status it expects, and
reports whether it matched. A reclaim gives the row a new id, so the old holder's `start` matches
nothing and it never runs the occurrence (`ReclaimedOwnerNeverRuns`); a `running` row is never run
again, only settled `unknown` (`OneRunPerOccurrence`). A manual run (`hermes cron run`) is a row
with no scheduled instant: an extra fire that never takes the schedule's place (CRON-7).

`Ledger` is the interface cron codes against; `hermes.store` implements it on the real file
(plans/core.md, "Asked by cron"), `hermes.cron._executions` until then.
"""
from __future__ import annotations

import enum
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC
from typing import Protocol

from hermes.core.clock import Instant


class Status(enum.StrEnum):
    CLAIMED = "claimed"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    UNKNOWN = "unknown"
    CANCELLED = "cancelled"
    MISSED = "missed"


OPEN = frozenset({Status.CLAIMED, Status.RUNNING})
TERMINAL = frozenset(Status) - OPEN
# from-status -> statuses one write may move it to (None: the row does not exist yet)
TRANSITIONS: dict[Status | None, frozenset[Status]] = {
    None: frozenset({Status.CLAIMED, Status.MISSED}),
    Status.CLAIMED: frozenset({Status.CLAIMED, Status.RUNNING, Status.CANCELLED, Status.MISSED}),
    Status.RUNNING: frozenset({Status.COMPLETED, Status.FAILED, Status.UNKNOWN, Status.CANCELLED}),
    Status.UNKNOWN: frozenset({Status.COMPLETED, Status.FAILED}),
}


class Source(enum.StrEnum):
    """`executions.source` as `main` writes it."""

    TICK = "builtin"
    MANUAL = "direct"
    SCHEDULER = "scheduler"   # rows the scheduler books itself (missed)


class Delivery(enum.StrEnum):
    """`executions.delivery_outcome` as `main` writes it."""

    DELIVERED = "delivered"
    FAILED = "failed"
    QUEUED = "queued"
    NOT_CONFIGURED = "not_configured"
    SUPPRESSED = "suppressed"


@dataclass(frozen=True, slots=True)
class Owner:
    """The process holding a row: `main`'s per-process id, pid and start time (clock ticks)."""

    process_id: str
    pid: int
    started: int | None


@dataclass(frozen=True, slots=True)
class Execution:
    id: str
    job_id: str
    source: str
    owner: Owner
    status: Status
    claimed_at: Instant
    started_at: Instant | None
    finished_at: Instant | None
    error: str | None
    delivery: str | None
    scheduled: Instant | None
    progress_at: Instant | None

    @property
    def heard(self) -> Instant:
        """When the holder last showed it was alive."""
        return self.progress_at or self.started_at or self.claimed_at


@dataclass(frozen=True, slots=True)
class Claimed:
    execution: Execution


@dataclass(frozen=True, slots=True)
class Taken:
    """Someone else holds or already settled the occurrence."""

    execution: Execution


Lapsed = Callable[[Execution, Instant], bool]


def instant_text(at: Instant) -> str:
    """`scheduled_instant` as `main` stores it: UTC isoformat with `+00:00`."""
    return at.at(UTC).isoformat()


class Ledger(Protocol):
    def claim(self, job_id: str, scheduled: Instant | None, source: str, owner: Owner, now: Instant,
              lapsed: Lapsed, limit: int | None = None) -> Claimed | Taken:
        """Take the occurrence: insert a `claimed` row unless a row exists for it or for a later
        occurrence of the job, or the job already has *limit* runs (`runs`); a `claimed` row whose
        holder *lapsed* is reclaimed under a new id. One transaction."""
        ...

    def start(self, execution_id: str, now: Instant) -> bool: ...
    def beat(self, execution_id: str, now: Instant) -> bool:
        """Renew the holder's lease; False once the row is no longer this holder's to run."""
        ...

    def finish(self, execution_id: str, status: Status, error: str | None, delivery: str | None,
               now: Instant) -> bool: ...
    def miss(self, job_id: str, scheduled: Instant, reason: str, owner: Owner, now: Instant) -> bool: ...
    def settle(self, execution: Execution, reason: str, now: Instant) -> bool:
        """`running` -> `unknown`, only if the row is still as *execution* saw it."""
        ...

    def abandon(self, execution: Execution, reason: str, now: Instant) -> bool:
        """`claimed` -> `missed`, only if the row is still as *execution* saw it."""
        ...

    def cancel(self, execution_id: str, reason: str, now: Instant) -> bool: ...
    def set_delivery(self, execution_id: str, expected: str | None, outcome: str) -> bool: ...
    def last_scheduled(self, job_id: str) -> Instant | None:
        """The latest scheduled instant booked for the job, any status."""
        ...

    def open_rows(self) -> list[Execution]: ...
    def get(self, execution_id: str) -> Execution | None: ...
    def close(self) -> None: ...
    def history(self, job_id: str | None = None, limit: int = 20) -> list[Execution]: ...
    def runs(self, job_id: str) -> int:
        """Scheduled occurrences of the job that ran or may have (claimed, running, completed,
        failed, unknown): what `repeat: N` counts."""
        ...
