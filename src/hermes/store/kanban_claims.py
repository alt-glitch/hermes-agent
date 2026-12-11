"""The claim's lifecycle on a kanban board: what the dispatcher and the worker holding a claim write.

A claim is the pair (run id, lock) that `claim` opens with one `ready -> running` compare-and-set and
one `task_runs` row. It is held while the run is open, `tasks.current_run_id` and `claim_lock` still
name it, and `now < claim_expires`; every holder's write (`heartbeat`, `complete`, `block`, `adopt`)
checks that first and is refused with `ClaimLost` otherwise, so a claim that expired and was given up
is never honoured. `renew` is the dispatcher's extension for a worker it sees alive; `expire` and
`fail` end a run without a verdict and count it toward the failure breaker.
`formal/kanban_dispatch/` and `tests/property/test_services_kanban_dispatch.py` check these rules.
"""

from typing import TYPE_CHECKING

from hermes.core.ids import TaskId
from hermes.core.units import EpochSeconds, Seconds
from hermes.store.kanban import TaskStatus
from hermes.store.kanban_transaction import (
    DEFAULT_CLAIM_TTL,
    DEFAULT_FAILURE_LIMIT,
    Claim,
    ClaimLost,
    MoveRefused,
    Transaction,
    completed_payload,
    fail,
    write,
)
from hermes.store.kanban_workflow import ClaimLock, Move, RunId

if TYPE_CHECKING:
    from hermes.store.db import Database
    from hermes.store.kanban import Task

S = TaskStatus


class ClaimWriter:
    """The claim writes of one board. `now` is passed in (a clock the dispatcher and tests control)."""

    def __init__(self, db: Database) -> None:
        self.db = db

    def claim(
        self,
        task: TaskId,
        lock: ClaimLock,
        now: EpochSeconds,
        ttl: Seconds = DEFAULT_CLAIM_TTL,
        expect_assignee: str | None = None,
    ) -> Claim | None:
        """`ready -> running`, opening one run; None when another claimer won or the task is not ready."""

        def change(tx: Transaction) -> Claim | None:
            row = tx.task(task)
            if row.status != S.READY or row.claim_lock is not None:
                return None
            if expect_assignee is not None and row.assignee != expect_assignee:
                return None
            if tx.open_parents(task):
                tx.move(task, Move.DEMOTE)
                tx.event(task, "claim_rejected", {"reason": "parents_not_done"})
                return None
            return _open_run(tx, task, Move.CLAIM, lock, _expiry(tx, ttl), row)

        return write(self.db, now, change)

    def heartbeat(self, claim: Claim, now: EpochSeconds, ttl: Seconds = DEFAULT_CLAIM_TTL) -> Claim:
        """The holder says it is alive; refused (`ClaimLost`) once the claim expired or ended."""
        return write(self.db, now, lambda tx: _extend(tx, claim, ttl, beat=True))

    def complete(
        self, claim: Claim, result: str | None, summary: str | None, now: EpochSeconds, metadata: object = None
    ) -> None:
        def change(tx: Transaction) -> None:
            _hold(tx, claim)
            if tx.open_parents(claim.task):
                raise MoveRefused(f"cannot complete {claim.task}: a parent is not done")
            tx.move(
                claim.task,
                Move.COMPLETE,
                sets=", result = ?, completed_at = ?, claim_lock = NULL,"
                " claim_expires = NULL, worker_pid = NULL, block_kind = NULL, block_recurrences = 0,"
                " consecutive_failures = 0",
                args=(result, tx.now),
            )
            run = tx.end_run(
                claim.task,
                "completed",
                status="done",
                summary=summary if summary is not None else result,
                metadata=metadata,
            )
            handoff = summary if summary is not None else result
            tx.event(claim.task, "completed", completed_payload(result, handoff, None), run)

        write(self.db, now, change)

    def block(self, claim: Claim, reason: str, now: EpochSeconds, kind: str | None = None) -> None:
        def change(tx: Transaction) -> None:
            _hold(tx, claim)
            tx.move(
                claim.task,
                Move.BLOCK,
                sets=", claim_lock = NULL, claim_expires = NULL, worker_pid = NULL,"
                " block_kind = ?, block_recurrences = block_recurrences + 1",
                args=(kind,),
            )
            run = tx.end_run(claim.task, "blocked", summary=reason)
            tx.event(claim.task, "blocked", {"reason": reason, "kind": kind}, run)

        write(self.db, now, change)

    def adopt(self, claim: Claim, pid: int, fingerprint: str, now: EpochSeconds) -> None:
        """Record the worker started for `claim` (its pid and the fingerprint that tells it from a reused
        pid, `main`'s `_set_worker_pid`). Both the dispatcher and the worker itself call it, so a dispatcher
        that dies between the spawn and this write loses nothing; the second call with the same pid is a
        no-op, another pid is refused, as is any call once the claim is no longer held."""

        def change(tx: Transaction) -> None:
            _hold(tx, claim)
            recorded = tx.task(claim.task).worker_pid
            if recorded == pid:
                return  # the worker recorded itself first (or the dispatcher did): one `spawned` event
            if recorded is not None:
                raise ClaimLost(f"{claim.task}: run {claim.run} already has worker {recorded}")
            tx.conn.execute(
                "UPDATE tasks SET worker_pid = ?, worker_started_at = ? WHERE id = ? AND worker_pid IS NULL",
                (pid, fingerprint, claim.task),
            )
            tx.conn.execute(
                "UPDATE task_runs SET worker_pid = ?, worker_started_at = ? WHERE id = ?", (pid, fingerprint, claim.run)
            )
            tx.event(claim.task, "spawned", {"pid": pid, "started_at": fingerprint}, claim.run)

        write(self.db, now, change)

    def renew(self, claim: Claim, now: EpochSeconds, ttl: Seconds = DEFAULT_CLAIM_TTL) -> Claim | None:
        """The dispatcher extends the claim of a worker it sees alive, before it expires; None when the
        claim already expired or ended (it is then never extended: expiry is final)."""
        try:
            return write(self.db, now, lambda tx: _extend(tx, claim, ttl, beat=False))
        except ClaimLost:
            return None

    def expire(self, now: EpochSeconds, limit: int = DEFAULT_FAILURE_LIMIT) -> list[TaskId]:
        """End every claim past its expiry (the sweep); each counts as a failure toward the breaker."""

        def change(tx: Transaction) -> list[TaskId]:
            rows = tx.conn.execute(
                "SELECT id, claim_lock, worker_pid, claim_expires FROM tasks WHERE status = 'running'"
                " AND claim_expires IS NOT NULL AND claim_expires <= ?",
                (tx.now,),
            ).fetchall()
            for task, lock, pid, expires in rows:
                payload = {"stale_lock": lock, "worker_pid": pid, "claim_expires": expires, "now": tx.now}
                fail(tx, TaskId(task), Move.EXPIRE, "reclaimed", f"claim expired (lock={lock})", limit, payload)
            return [TaskId(r[0]) for r in rows]

        return write(self.db, now, change)

    def fail(
        self,
        task: TaskId,
        outcome: str,
        error: str,
        now: EpochSeconds,
        limit: int = DEFAULT_FAILURE_LIMIT,
        run: RunId | None = None,
        detail: dict[str, object] | None = None,
    ) -> str:
        """A run ended without a verdict (crashed, timed_out, spawn_failed): count it, land or trip.
        `detail` (the worker's pid, exit code, `protocol_violation`) goes on the run and its event."""

        def change(tx: Transaction) -> str:
            if run is not None and tx.task(task).current_run_id != run:
                raise ClaimLost(f"{task}: run {run} is no longer current")
            return fail(tx, task, Move.FAIL, outcome, error, limit, {}, detail)

        return write(self.db, now, change)


def _expiry(tx: Transaction, ttl: Seconds) -> EpochSeconds:
    """`now + ttl` in the whole seconds the columns hold."""
    return EpochSeconds(tx.now + int(ttl))


def _open_run(tx: Transaction, task: TaskId, move: Move, lock: ClaimLock, expires: EpochSeconds, row: Task) -> Claim:
    tx.move(
        task,
        move,
        sets=", claim_lock = ?, claim_expires = ?, started_at = COALESCE(started_at, ?)",
        args=(lock, int(expires), tx.now),
    )
    cursor = tx.conn.execute(
        "INSERT INTO task_runs (task_id, profile, step_key, status, claim_lock, claim_expires, max_runtime_seconds,"
        " started_at) VALUES (?, ?, ?, 'running', ?, ?, ?, ?)",
        (task, row.assignee, row.current_step_key, lock, int(expires), row.max_runtime_seconds, tx.now),
    )
    run = RunId(int(cursor.lastrowid or 0))
    tx.conn.execute("UPDATE tasks SET current_run_id = ? WHERE id = ?", (run, task))
    extra = {"source_status": "review"} if move is Move.CLAIM_REVIEW else {}
    tx.event(task, "claimed", {"lock": lock, "expires": int(expires), "run_id": run, **extra}, run)
    return Claim(task, run, lock, expires)


def _hold(tx: Transaction, claim: Claim) -> None:
    """The claim is still the holder's: its run is open and current, its lock set, and unexpired."""
    held = tx.conn.execute(
        "SELECT 1 FROM tasks t JOIN task_runs r ON r.id = t.current_run_id WHERE t.id = ? AND t.status = 'running'"
        " AND t.current_run_id = ? AND t.claim_lock = ? AND t.claim_expires > ? AND r.ended_at IS NULL",
        (claim.task, claim.run, claim.lock, tx.now),
    ).fetchone()
    if held is None:
        raise ClaimLost(f"{claim.task}: the claim of run {claim.run} is no longer held")


def _extend(tx: Transaction, claim: Claim, ttl: Seconds, *, beat: bool) -> Claim:
    _hold(tx, claim)
    renewed = Claim(claim.task, claim.run, claim.lock, _expiry(tx, ttl))
    beat_sql = ", last_heartbeat_at = ?" if beat else ""
    beat_args = (tx.now,) if beat else ()
    tx.conn.execute(
        f"UPDATE tasks SET claim_expires = ?{beat_sql} WHERE id = ?", (int(renewed.expires), *beat_args, claim.task)
    )
    tx.conn.execute(
        f"UPDATE task_runs SET claim_expires = ?{beat_sql} WHERE id = ?", (int(renewed.expires), *beat_args, claim.run)
    )
    return renewed


__all__ = ["ClaimWriter"]
