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

`Ledger` is the interface cron codes against; `hermes.store.cron.ExecutionLedger` implements it on
the real file (`open_executions`), and the records live there, below cron, re-exported here.
"""

from typing import Protocol

from hermes.core.clock import Instant
from hermes.core.ids import JobId
from hermes.store.cron import (
    OPEN,
    TERMINAL,
    TRANSITIONS,
    Claimed,
    Delivery,
    Execution,
    Lapsed,
    Owner,
    Source,
    Status,
    Taken,
    instant_text,
)

__all__ = ["OPEN", "TERMINAL", "TRANSITIONS", "Claimed", "Delivery", "Execution", "Lapsed", "Ledger", "Owner",
           "Source", "Status", "Taken", "instant_text"]


class Ledger(Protocol):
    def claim(self, job_id: JobId, scheduled: Instant | None, source: str, owner: Owner, now: Instant,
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
    def miss(self, job_id: JobId, scheduled: Instant, reason: str, owner: Owner, now: Instant) -> bool: ...
    def settle(self, execution: Execution, reason: str, now: Instant) -> bool:
        """`running` -> `unknown`, only if the row is still as *execution* saw it."""
        ...

    def abandon(self, execution: Execution, reason: str, now: Instant) -> bool:
        """`claimed` -> `missed`, only if the row is still as *execution* saw it."""
        ...

    def cancel(self, execution_id: str, reason: str, now: Instant) -> bool: ...
    def set_delivery(self, execution_id: str, expected: str | None, outcome: str) -> bool: ...
    def last_scheduled(self, job_id: JobId) -> Instant | None:
        """The latest scheduled instant booked for the job, any status."""
        ...

    def open_rows(self) -> list[Execution]: ...
    def get(self, execution_id: str) -> Execution | None: ...
    def close(self) -> None: ...
    def history(self, job_id: JobId | None = None, limit: int = 20) -> list[Execution]: ...
    def runs(self, job_id: JobId) -> int:
        """Scheduled occurrences of the job that ran or may have (claimed, running, completed,
        failed, unknown): what `repeat: N` counts."""
        ...
