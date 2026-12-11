"""One write to a kanban board: the transaction every writer runs in, and the rules it lands by.

Every status change is a compare-and-set on (task, the statuses `kanban_workflow.rule(move)` allows)
and, for the claim holder's writes, on the claim itself (`kanban_claims`). Children land in the same
transaction as the write that changed their parent (`settle_children`, run by `write` after every
change), and a run left open on a task that is not running is closed before the task moves. Reads
inside a transaction come back as the store's `Task` (`Task.from_row`, the one parse of a row).

`kanban_writes` (a person's verbs) and `kanban_claims` (the claim's lifecycle) are the two callers.
Rows, events and payloads are the ones `main` writes (`hermes_cli/kanban_db.py`), so `main` and every
board UI keep reading a board written here.
"""

import json
import sqlite3
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from typing import Final, assert_never

from hermes.core.ids import TaskId
from hermes.core.units import EpochSeconds, Seconds
from hermes.store.db import Database
from hermes.store.kanban import Task, TaskStatus
from hermes.store.kanban_workflow import PARENT_DONE, ClaimLock, Landing, Move, RunId, can_move, landing, rule

S = TaskStatus
DEFAULT_CLAIM_TTL: Final = Seconds(15 * 60)  # `main`'s DEFAULT_CLAIM_TTL_SECONDS
DEFAULT_FAILURE_LIMIT: Final = 2
UNVERIFIED_WORKER: Final = "unverified"  # `main`'s fingerprint for a worker whose start time was unreadable


class KanbanRefused(Exception):
    """A write the board refused; the message is the one `main` gives."""


class UnknownTask(KanbanRefused):
    pass


class GraphRefused(KanbanRefused):
    """A link that would make a task depend on itself, a cycle, or gate a running task."""


class MoveRefused(KanbanRefused):
    pass


class ClaimLost(KanbanRefused):
    """The claim is no longer this holder's: it expired, was reclaimed, or the run ended."""


@dataclass(frozen=True, slots=True)
class Claim:
    """What a holder proves ownership with: the run its claim opened, the lock, and the expiry."""

    task: TaskId
    run: RunId
    lock: ClaimLock
    expires: EpochSeconds


def claim_of(task: Task) -> Claim | None:
    """The claim a `running` row records (what the dispatcher renews), or None when it records none."""
    if task.current_run_id is None or task.claim_lock is None or task.claim_expires is None:
        return None
    return Claim(
        TaskId(task.id), RunId(task.current_run_id), ClaimLock(task.claim_lock), EpochSeconds(task.claim_expires)
    )


@dataclass(slots=True)
class Transaction:
    """One write transaction: the connection, the time it runs at (whole epoch seconds, as every kanban
    column stores time), and the tasks whose status it changed."""

    conn: sqlite3.Connection
    now: int
    changed: list[TaskId] = field(default_factory=list)

    def task(self, task: TaskId) -> Task:
        found = self.find(task)
        if found is None:
            raise UnknownTask(f"unknown task {task}")
        return found

    def find(self, task: TaskId) -> Task | None:
        cursor = self.conn.cursor()
        cursor.row_factory = sqlite3.Row
        row = cursor.execute("SELECT * FROM tasks WHERE id = ?", (task,)).fetchone()
        return None if row is None else Task.from_row(row)

    def status(self, task: TaskId) -> str:
        return self.task(task).status

    def fingerprint(self, task: TaskId) -> str | None:
        """The recorded worker's start-time fingerprint (`worker_started_at`; the reader's `Task` has none)."""
        found = self.conn.execute("SELECT worker_started_at FROM tasks WHERE id = ?", (task,)).fetchone()
        return None if found is None or found[0] is None else str(found[0])

    def event(
        self, task: TaskId, kind: str, payload: dict[str, object] | None = None, run: RunId | None = None
    ) -> None:
        text = json.dumps(payload, ensure_ascii=False) if payload else None
        self.conn.execute(
            "INSERT INTO task_events (task_id, run_id, kind, payload, created_at) VALUES (?, ?, ?, ?, ?)",
            (task, run, kind, text, self.now),
        )

    def open_parents(self, task: TaskId) -> list[TaskId]:
        rows = self.conn.execute(
            "SELECT p.id FROM task_links l JOIN tasks p ON p.id = l.parent_id WHERE l.child_id = ?"
            f" AND p.status NOT IN ({marks(PARENT_DONE)}) ORDER BY p.id",
            (task, *PARENT_DONE),
        ).fetchall()
        return [TaskId(r[0]) for r in rows]

    def move(
        self, task: TaskId, move: Move, target: TaskStatus | None = None, sets: str = "", args: tuple[object, ...] = ()
    ) -> str:
        """The CAS for `move`: from any of its rule's sources to its landing; returns the new status."""
        spec = rule(move)
        source = self.status(task)
        if source not in spec.sources:
            raise MoveRefused(f"cannot {move.value} {task}: it is {source}")
        to = target or land(self, task, spec.landing, spec.target)
        if move is Move.MANUAL and not can_move(S(source), S(to)):
            raise MoveRefused(f"cannot move {task} from {source} to {to}")
        done = self.conn.execute(
            f"UPDATE tasks SET status = ?{sets} WHERE id = ? AND status = ?", (to, *args, task, source)
        )
        if done.rowcount != 1:
            raise MoveRefused(f"cannot {move.value} {task}: it changed meanwhile")
        self.changed.append(task)
        return to

    def end_run(
        self,
        task: TaskId,
        outcome: str,
        *,
        status: str | None = None,
        summary: str | None = None,
        error: str | None = None,
        metadata: object = None,
    ) -> RunId | None:
        found = self.conn.execute("SELECT current_run_id FROM tasks WHERE id = ?", (task,)).fetchone()
        run = found[0] if found else None
        if run is None:
            return None
        self.conn.execute(
            "UPDATE task_runs SET status = ?, outcome = ?, summary = ?, error = ?, metadata = ?, ended_at = ?,"
            " claim_expires = NULL WHERE id = ? AND ended_at IS NULL",
            (
                status or outcome,
                outcome,
                summary,
                error,
                json.dumps(metadata, ensure_ascii=False) if metadata else None,
                self.now,
                run,
            ),
        )
        self.conn.execute("UPDATE tasks SET current_run_id = NULL WHERE id = ?", (task,))
        return RunId(int(run))


def write[T](db: Database, now: EpochSeconds, change: Callable[[Transaction], T]) -> T:
    """Run `change` in one write transaction at `now`, then land the children of every task it moved."""

    def run(conn: sqlite3.Connection) -> T:
        tx = Transaction(conn, int(now))
        result = change(tx)
        settle_children(tx, tuple(dict.fromkeys(tx.changed)))
        return result

    return db.write(run)


def marks(values: Iterable[object]) -> str:
    return ",".join("?" for _ in values)


def land(tx: Transaction, task: TaskId, how: Landing, target: TaskStatus | None) -> str:
    match how:
        case Landing.FIXED:
            assert target is not None
            return target
        case Landing.PARENTS:
            return landing(not tx.open_parents(task))
        case Landing.RETRY:
            if not claimed_from_review(tx, task):
                return landing(not tx.open_parents(task))
            return S.REVIEW if not tx.open_parents(task) else S.TODO
        case Landing.RESUME:
            if tx.open_parents(task):
                return S.TODO
            return S.REVIEW if resumes_review(tx, task) else S.READY
        case _:
            assert_never(how)


# The events that say where a task left off (`main`'s `_resume_status_from_events`).
_LIFECYCLE = (
    "blocked",
    "block_loop_detected",
    "dependency_wait",
    "gave_up",
    "unblocked",
    "changes_requested",
    "review_reopened",
    "status",
    "reclaimed",
    "stale",
    "timed_out",
    "crashed",
    "spawn_failed",
    "rate_limited",
)


def payload_of(text: object) -> dict[str, object]:
    """An event payload as stored: a JSON object, or {} for anything else."""
    try:
        found = json.loads(text) if isinstance(text, str) and text else None
    except ValueError:
        return {}
    return found if isinstance(found, dict) else {}


def resumes_review(tx: Transaction, task: TaskId) -> bool:
    """The newest lifecycle event says the task was in review (`resume_status`, `retry_status` or
    `source_status`), so it goes back there rather than to `ready`."""
    row = tx.conn.execute(
        f"SELECT payload FROM task_events WHERE task_id = ? AND kind IN ({marks(_LIFECYCLE)}) ORDER BY id DESC LIMIT 1",
        (task, *_LIFECYCLE),
    ).fetchone()
    payload = payload_of(row[0]) if row else {}
    return any(payload.get(key) == "review" for key in ("resume_status", "retry_status", "source_status"))


def sticky(tx: Transaction, task: TaskId) -> bool:
    """A block only a person may lift: the newest block event is an explicit `blocked`, or the breaker
    tripped with `sticky` after the last unblock (`main`'s `_has_sticky_block`)."""
    row = tx.conn.execute(
        "SELECT kind FROM task_events WHERE task_id = ? AND kind IN ('blocked', 'unblocked') ORDER BY id DESC LIMIT 1",
        (task,),
    ).fetchone()
    if row and row[0] == "blocked":
        return True
    trip = tx.conn.execute(
        "SELECT payload FROM task_events WHERE task_id = ? AND kind = 'gave_up' AND id > COALESCE("
        " (SELECT MAX(id) FROM task_events WHERE task_id = ? AND kind = 'unblocked'), 0) ORDER BY id DESC LIMIT 1",
        (task, task),
    ).fetchone()
    return bool(trip) and bool(payload_of(trip[0]).get("sticky"))


def claimed_from_review(tx: Transaction, task: TaskId) -> bool:
    row = tx.conn.execute(
        "SELECT e.payload FROM tasks t JOIN task_events e ON e.run_id = t.current_run_id AND e.task_id = t.id"
        " WHERE t.id = ? AND e.kind = 'claimed' ORDER BY e.id DESC LIMIT 1",
        (task,),
    ).fetchone()
    return bool(row) and payload_of(row[0] or "{}").get("source_status") == "review"


def settle_children(tx: Transaction, parents: Sequence[TaskId]) -> None:
    """Land every child of `parents`: promote those whose parents are now all done, demote a `ready`
    one whose parent reopened (`PromotionExact`, `ReadyOnlyWhenParentsDone`)."""
    seen: set[str] = set()
    for parent in parents:
        for (child,) in tx.conn.execute("SELECT child_id FROM task_links WHERE parent_id = ?", (parent,)).fetchall():
            if child in seen:
                continue
            seen.add(child)
            settle(tx, TaskId(child), reopened_by=parent)


def settle(tx: Transaction, task: TaskId, reopened_by: str | None = None) -> None:
    status, open_parents = tx.status(task), tx.open_parents(task)
    if status == S.TODO and not open_parents:
        to = tx.move(task, Move.PROMOTE)
        tx.event(task, "promoted", {"status": to} if to != S.READY else None)
    elif status == S.READY and open_parents:
        tx.move(task, Move.DEMOTE)
        tx.event(
            task,
            "dependency_wait",
            {"reason": "parent_not_done", "demoted": True, "parent": reopened_by or open_parents[0]},
        )


def close_dangling(tx: Transaction, task: TaskId, note: str) -> None:
    """A run left open on a task that is not running (a board an older writer left so) is closed before
    the task moves, so an open run always means a running task."""
    found = tx.conn.execute("SELECT current_run_id FROM tasks WHERE id = ?", (task,)).fetchone()
    if found and found[0]:
        tx.conn.execute(
            "UPDATE task_runs SET status = 'reclaimed', outcome = 'reclaimed', summary = COALESCE(summary, ?),"
            " ended_at = ?, claim_lock = NULL, claim_expires = NULL, worker_pid = NULL"
            " WHERE id = ? AND ended_at IS NULL",
            (note, tx.now, int(found[0])),
        )


def reaches(conn: sqlite3.Connection, start: str, goal: str) -> bool:
    """`goal` is `start` or one of its descendants."""
    seen: set[str] = set()
    stack = [start]
    while stack:
        node = stack.pop()
        if node == goal:
            return True
        if node in seen:
            continue
        seen.add(node)
        stack.extend(r[0] for r in conn.execute("SELECT child_id FROM task_links WHERE parent_id = ?", (node,)))
    return False


def first_line(text: str | None, limit: int) -> str | None:
    lines = (text or "").strip().splitlines()
    return lines[0][:limit] if lines else None


def said(text: object) -> bool:
    return isinstance(text, str) and bool(text.strip())


def completed_payload(result: str | None, summary: str | None, metadata: dict[str, object] | None) -> dict[str, object]:
    """The `completed` event: the summary's first line (what notifiers show) and the declared artifacts."""
    payload: dict[str, object] = {"result_len": len(result) if result else 0, "summary": first_line(summary, 400)}
    artifacts = metadata.get("artifacts") if metadata else None
    if isinstance(artifacts, list | tuple):
        cleaned = [a.strip() for a in artifacts if isinstance(a, str) and a.strip()]
        if cleaned:
            payload["artifacts"] = cleaned
    return payload


def synthesize_run(
    tx: Transaction, task: TaskId, outcome: str, summary: str | None, metadata: dict[str, object] | None
) -> RunId:
    """A zero-length closed run for a never-claimed task's verdict, so its handoff stays in the history."""
    row = tx.task(task)
    cursor = tx.conn.execute(
        "INSERT INTO task_runs (task_id, profile, step_key, status, outcome, summary, error, metadata, started_at,"
        " ended_at) VALUES (?, ?, ?, ?, ?, ?, NULL, ?, ?, ?)",
        (
            task,
            row.assignee,
            row.current_step_key,
            outcome,
            outcome,
            summary,
            json.dumps(metadata, ensure_ascii=False) if metadata else None,
            tx.now,
            tx.now,
        ),
    )
    return RunId(int(cursor.lastrowid or 0))


def fail(
    tx: Transaction,
    task: TaskId,
    move: Move,
    outcome: str,
    error: str,
    limit: int,
    extra: dict[str, object],
    detail: dict[str, object] | None = None,
) -> str:
    """A run ended without a verdict: count the failure, then land the task, or block it when the streak
    reaches the limit (the task's own `max_retries` when it has one: a caller's limit never lifts it)."""
    row = tx.task(task)
    failures = row.consecutive_failures + 1
    effective = row.max_retries if row.max_retries is not None else limit
    trip = failures >= effective
    retry = S.BLOCKED if trip else S(land(tx, task, Landing.RETRY, None))
    metadata = {**(detail or {}), "failures": failures, "retry_status": retry}
    run = tx.end_run(task, outcome, error=error[:500], metadata=metadata)
    tx.move(
        task,
        Move.TRIP if trip else move,
        target=retry,
        sets=", claim_lock = NULL, claim_expires = NULL,"
        " worker_pid = NULL, worker_started_at = NULL, consecutive_failures = ?, last_failure_error = ?",
        args=(failures, error[:500]),
    )
    payload = {**(detail or {}), "error": error[:500], "failures": failures, "retry_status": retry, **extra}
    tx.event(task, outcome, payload, run)
    if trip:
        tx.event(task, "gave_up", {"failures": failures, "limit": effective, "error": error[:500]}, run)
    return retry


__all__ = [
    "DEFAULT_CLAIM_TTL",
    "DEFAULT_FAILURE_LIMIT",
    "UNVERIFIED_WORKER",
    "Claim",
    "ClaimLost",
    "GraphRefused",
    "KanbanRefused",
    "MoveRefused",
    "Transaction",
    "UnknownTask",
    "claim_of",
    "write",
]
