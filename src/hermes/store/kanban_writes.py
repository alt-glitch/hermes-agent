"""Writes to a kanban board, each one `BEGIN IMMEDIATE` transaction on `main`'s schema.

Every status change is a compare-and-set on (task, the statuses `kanban_workflow.rule(move)` allows)
and, for the claim holder's writes, on the claim itself: the run is open, `tasks.current_run_id` and
`claim_lock` still name it, and `now < claim_expires`. Children land in the same transaction as the
write that changed their parent (`_settle_children`), the cycle check runs inside the link's
transaction, and a claim opens exactly one run. `formal/kanban_dispatch/` checks these rules with
two dispatchers and three workers; `tests/property/test_services_kanban_dispatch.py` checks this code.

Rows, events and payloads are the ones `main` writes (`hermes_cli/kanban_db.py`), so `main` and
every board UI keep reading a board this module wrote.
"""

import enum
import json
import re
import sqlite3
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Final, assert_never

from hermes.core.ids import SessionId, TaskId, new_task_id
from hermes.core.units import EpochSeconds, Seconds
from hermes.store.db import Database
from hermes.store.kanban import EndedWorker, Task, TaskStatus
from hermes.store.kanban_notifications import inherit
from hermes.store.kanban_workflow import (
    MANUAL,
    PARENT_DONE,
    SCRATCH,
    ClaimLock,
    Goal,
    Landing,
    ModelPin,
    Move,
    RunId,
    Start,
    TaskFields,
    TaskProject,
    Workspace,
    can_move,
    landing,
    rule,
    waiting,
    workspace_columns,
)

S = TaskStatus
DEFAULT_CLAIM_TTL: Final = Seconds(15 * 60)  # `main`'s DEFAULT_CLAIM_TTL_SECONDS
DEFAULT_FAILURE_LIMIT: Final = 2
UNVERIFIED_WORKER: Final = "unverified"  # `main`'s fingerprint for a worker whose start time was unreadable
BLOCK_KINDS: Final = frozenset({"dependency", "needs_input", "capability", "transient"})
BLOCK_RECURRENCE_LIMIT: Final = 2  # the same block after an unblock this often goes to triage
REVIEW_APPROVED: Final = "Review approved without additional evidence."
_MANUAL_APPROVAL: Final[dict[str, object]] = {"source_status": "review", "approval": "manual"}


class Verdict(enum.Enum):
    """What a person's completion came to."""

    DONE = "done"
    REFUSED = "refused"  # unknown, or not in a status a person may complete from
    PARENTS_OPEN = "parents_open"
    EMPTY = "empty"  # no result or summary to show for it
    LIVE = "live"  # a live worker runs it and `force` was not given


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
class _Tx:
    """One write transaction: the connection, the time it runs at, and the tasks it changed."""

    conn: sqlite3.Connection
    now: int  # whole epoch seconds, as every kanban column stores time
    changed: list[TaskId] = field(default_factory=list)

    def row(self, task: TaskId) -> sqlite3.Row:
        found = self.find(task)
        if found is None:
            raise UnknownTask(f"unknown task {task}")
        return found

    def find(self, task: TaskId) -> sqlite3.Row | None:
        cursor = self.conn.cursor()
        cursor.row_factory = sqlite3.Row
        return cursor.execute("SELECT * FROM tasks WHERE id = ?", (task,)).fetchone()

    def status(self, task: TaskId) -> str:
        return str(self.row(task)["status"])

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
            f" AND p.status NOT IN ({_marks(PARENT_DONE)}) ORDER BY p.id",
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
        to = target or _land(self, task, spec.landing, spec.target)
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


def _marks(values: Iterable[object]) -> str:
    return ",".join("?" for _ in values)


def _land(tx: _Tx, task: TaskId, how: Landing, target: TaskStatus | None) -> str:
    match how:
        case Landing.FIXED:
            assert target is not None
            return target
        case Landing.PARENTS:
            return landing(not tx.open_parents(task))
        case Landing.RETRY:
            if not _claimed_from_review(tx, task):
                return landing(not tx.open_parents(task))
            return S.REVIEW if not tx.open_parents(task) else S.TODO
        case Landing.RESUME:
            if tx.open_parents(task):
                return S.TODO
            return S.REVIEW if _resumes_review(tx, task) else S.READY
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


def _payload(text: object) -> dict[str, object]:
    try:
        found = json.loads(text) if isinstance(text, str) and text else None
    except ValueError:
        return {}
    return found if isinstance(found, dict) else {}


def _resumes_review(tx: _Tx, task: TaskId) -> bool:
    """The newest lifecycle event says the task was in review (`resume_status`, `retry_status` or
    `source_status`), so it goes back there rather than to `ready`."""
    row = tx.conn.execute(
        f"SELECT payload FROM task_events WHERE task_id = ? AND kind IN ({_marks(_LIFECYCLE)})"
        " ORDER BY id DESC LIMIT 1",
        (task, *_LIFECYCLE),
    ).fetchone()
    payload = _payload(row[0]) if row else {}
    return any(payload.get(key) == "review" for key in ("resume_status", "retry_status", "source_status"))


def _sticky(tx: _Tx, task: TaskId) -> bool:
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
    return bool(trip) and bool(_payload(trip[0]).get("sticky"))


def _claimed_from_review(tx: _Tx, task: TaskId) -> bool:
    row = tx.conn.execute(
        "SELECT e.payload FROM tasks t JOIN task_events e ON e.run_id = t.current_run_id AND e.task_id = t.id"
        " WHERE t.id = ? AND e.kind = 'claimed' ORDER BY e.id DESC LIMIT 1",
        (task,),
    ).fetchone()
    try:
        return bool(row and json.loads(row[0] or "{}").get("source_status") == "review")
    except ValueError:
        return False


def _settle_children(tx: _Tx, parents: Sequence[TaskId]) -> None:
    """Land every child of `parents`: promote those whose parents are now all done, demote a `ready`
    one whose parent reopened (`PromotionExact`, `ReadyOnlyWhenParentsDone`)."""
    seen: set[str] = set()
    for parent in parents:
        # The board-wide promotion pass visits waiting cards in insertion order. Do not let a
        # covering index reorder parallel children by their random ids.
        children = tx.conn.execute(
            "SELECT t.id FROM tasks t JOIN task_links l ON t.id=l.child_id WHERE l.parent_id=? ORDER BY t.rowid",
            (parent,),
        ).fetchall()
        for (child,) in children:
            if child in seen:
                continue
            seen.add(child)
            _settle(tx, TaskId(child), reopened_by=parent)


def _settle(tx: _Tx, task: TaskId, reopened_by: str | None = None) -> None:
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


def _assign(tx: _Tx, task: TaskId, row: sqlite3.Row, profile: str | None, *, default: bool = False) -> None:
    if row["claim_lock"] is not None and row["status"] == S.RUNNING:
        raise MoveRefused(
            f"cannot reassign {task}: currently running (claimed). Wait for completion or reclaim the stale lock first."
        )
    fresh = ", consecutive_failures = 0, last_failure_error = NULL" if row["assignee"] != profile else ""
    tx.conn.execute(f"UPDATE tasks SET assignee = ?{fresh} WHERE id = ?", (profile, task))
    payload: dict[str, object] = {"assignee": profile, "from": row["assignee"]}
    if default:
        payload["source"] = "kanban.default_assignee"
    tx.event(task, "assigned", payload)


@dataclass(frozen=True, slots=True)
class Upload:
    """A file staged outside the transaction. The sender removes it if the write fails."""

    path: Path
    size: int
    content_type: str | None
    author: str


def _attach(tx: _Tx, task: TaskId, upload: Upload) -> int:
    cursor = tx.conn.execute(
        "INSERT INTO task_attachments (task_id,filename,stored_path,content_type,size,uploaded_by,created_at)"
        " VALUES (?,?,?,?,?,?,?)",
        (task, upload.path.name, str(upload.path), upload.content_type, upload.size, upload.author, tx.now),
    )
    key = int(cursor.lastrowid or 0)
    tx.event(task, "attachment_added", {"id": key, "filename": upload.path.name, "size": upload.size})
    return key


class BoardWriter:
    """The writes of one board. `now` is passed in (a clock the dispatcher and tests control)."""

    def __init__(
        self,
        db: Database,
        *,
        expected: Task | None = None,
        holder: Claim | None = None,
        receipt: dict[str, object] | None = None,
    ) -> None:
        self.db = db
        self.expected = expected
        self.holder = holder
        self.receipt = receipt

    def _write[T](self, now: EpochSeconds, change: Callable[[_Tx], T]) -> T:
        def run(conn: sqlite3.Connection) -> T:
            tx = _Tx(conn, int(now))
            if self.holder is not None:
                # Every effect from a worker, including comments and follow-up cards, expires with its run.
                _hold(tx, self.holder)
            if self.expected is not None:
                # A worker can claim the card between a person's read and the write lock.
                # Never close a newer run or signal a different worker after commit.
                seen = self.expected
                row = tx.row(TaskId(seen.id))
                if (
                    row["status"] != seen.status
                    or row["completion_contract"] != seen.completion_contract
                    or row["assignee"] != seen.assignee
                    or row["current_run_id"] != seen.current_run_id
                    or row["claim_lock"] != seen.claim_lock
                    or row["worker_pid"] != seen.worker_pid
                    or row["worker_started_at"] != seen.worker_started_at
                ):
                    raise MoveRefused(f"cannot change {seen.id}: the task changed meanwhile")
            result = change(tx)
            _settle_children(tx, tuple(dict.fromkeys(tx.changed)))
            return result

        return self.db.write(run)

    # --- people -----------------------------------------------------------------------------------

    def create(
        self,
        title: str,
        now: EpochSeconds,
        *,
        body: str | None = None,
        assignee: str | None = None,
        created_by: str | None = None,
        tenant: str | None = None,
        priority: int = 0,
        parents: Sequence[TaskId] = (),
        start: Start = Start.LAND,
        idempotency_key: str | None = None,
        max_runtime: Seconds | None = None,
        max_retries: int | None = None,
        skills: Sequence[str] | None = None,
        workspace: Workspace = SCRATCH,
        project: TaskProject | None = None,
        pin: ModelPin | None = None,
        effort: str | None = None,
        goal: Goal | None = None,
        session: SessionId | None = None,
        completion_contract: str | None = None,
        turn_budget: int | None = None,
    ) -> TaskId:
        """A new task, linked under `parents` (an existing non-archived task with `idempotency_key` is
        returned instead of a duplicate). *turn_budget*: a goal turn budget given without goal mode, stored as
        `main` stores `--goal-max-turns` alone (the dispatcher reads it only in goal mode)."""
        if not title.strip():
            raise KanbanRefused("title is required")
        task = new_task_id()
        kind, path, branch = workspace_columns(workspace, project, task, title)
        columns: dict[str, object] = {
            "title": title.strip(),
            "body": body,
            "assignee": assignee,
            "priority": priority,
            "created_by": created_by,
            "workspace_kind": kind,
            "workspace_path": path,
            "branch_name": branch,
            "project_id": project.id if project else None,
            "tenant": tenant,
            "idempotency_key": idempotency_key,
            "max_runtime_seconds": None if max_runtime is None else int(max_runtime),
            "skills": json.dumps(list(skills)) if skills is not None else None,
            "max_retries": max_retries,
            "model_override": pin.model if pin else None,
            "provider_override": pin.provider if pin else None,
            "reasoning_effort": effort,
            "goal_mode": 1 if goal else 0,
            "goal_max_turns": goal.max_turns if goal else turn_budget,
            "session_id": session,
            "completion_contract": completion_contract,
        }

        def change(tx: _Tx) -> TaskId:
            if idempotency_key:
                found = tx.conn.execute(
                    "SELECT id FROM tasks WHERE idempotency_key = ? AND status != 'archived'"
                    " ORDER BY created_at DESC LIMIT 1",
                    (idempotency_key,),
                ).fetchone()
                if found:
                    return TaskId(found[0])
            return _insert(tx, task, columns, tuple(dict.fromkeys(parents)), start, self.holder)

        return self._write(now, change)

    def attach(self, task: TaskId, upload: Upload, now: EpochSeconds) -> int:
        def change(tx: _Tx) -> int:
            tx.row(task)
            return _attach(tx, task, upload)

        return self._write(now, change)

    def link(self, parent: TaskId, child: TaskId, now: EpochSeconds) -> bool:
        """`parent -> child`; True when it sent a `ready` child back to `todo`."""
        if parent == child:
            raise GraphRefused("a task cannot depend on itself")

        def change(tx: _Tx) -> bool:
            missing = [
                t
                for t in (parent, child)
                if tx.conn.execute("SELECT 1 FROM tasks WHERE id = ?", (t,)).fetchone() is None
            ]
            if missing:
                raise UnknownTask(f"unknown task(s): {', '.join(missing)}")
            if tx.status(child) == S.RUNNING and (self.holder is None or self.holder.task != child):
                raise GraphRefused(f"cannot link {parent} -> {child}: child is already running")
            if _reaches(tx.conn, child, parent):
                raise GraphRefused(f"linking {parent} -> {child} would create a cycle")
            tx.conn.execute("INSERT OR IGNORE INTO task_links (parent_id, child_id) VALUES (?, ?)", (parent, child))
            gated = tx.status(child) == S.READY and bool(tx.open_parents(child))
            if gated:
                tx.move(child, Move.DEMOTE)
                tx.event(child, "dependency_wait", {"reason": "parent_not_done", "demoted": True, "parent": parent})
            tx.event(child, "linked", {"parent": parent, "child": child})
            inherit(tx.conn, child, [parent], tx.now)
            return gated

        return self._write(now, change)

    def unlink(self, parent: TaskId, child: TaskId, now: EpochSeconds) -> bool:
        def change(tx: _Tx) -> bool:
            removed = (
                tx.conn.execute("DELETE FROM task_links WHERE parent_id = ? AND child_id = ?", (parent, child)).rowcount
                > 0
            )
            if removed:
                tx.event(child, "unlinked", {"parent": parent, "child": child})
                _settle(tx, child)
            return removed

        return self._write(now, change)

    def comment(self, task: TaskId, author: str, body: str, now: EpochSeconds) -> int:
        if not body.strip():
            raise KanbanRefused("comment body is required")
        if not author.strip():
            raise KanbanRefused("comment author is required")

        def change(tx: _Tx) -> int:
            tx.row(task)
            cursor = tx.conn.execute(
                "INSERT INTO task_comments (task_id, author, body, created_at) VALUES (?, ?, ?, ?)",
                (task, author.strip(), body.strip(), tx.now),
            )
            tx.event(task, "commented", {"author": author, "len": len(body)})
            return int(cursor.lastrowid or 0)

        return self._write(now, change)

    def detach(self, key: int, now: EpochSeconds) -> tuple[TaskId, str, Path | None] | None:
        """Return a blob to remove only after its last reference has been committed away."""

        def change(tx: _Tx) -> tuple[TaskId, str, Path | None] | None:
            item = tx.conn.execute(
                "SELECT task_id,filename,stored_path FROM task_attachments WHERE id = ?", (key,)
            ).fetchone()
            if item is None:
                return None
            task, name, path = TaskId(item[0]), item[1], item[2]
            if self.holder and self.holder.task != task:
                raise MoveRefused("worker cannot delete another task's attachment")
            tx.conn.execute("DELETE FROM task_attachments WHERE id = ?", (key,))
            remaining = tx.conn.execute(
                "SELECT 1 FROM task_attachments WHERE stored_path = ? LIMIT 1", (path,)
            ).fetchone()
            tx.event(task, "attachment_removed", {"filename": name})
            return task, name, None if remaining else Path(path)

        return self._write(now, change)

    def assign(self, task: TaskId, profile: str | None, now: EpochSeconds, *, default: bool = False) -> bool:
        """Assign or unassign; False for an unknown task. A new profile starts a fresh failure streak."""

        def change(tx: _Tx) -> bool:
            row = tx.find(task)
            if row is None:
                return False
            _assign(tx, task, row, profile, default=default)
            return True

        return self._write(now, change)

    def edit(self, task: TaskId, before: TaskFields, fields: TaskFields, now: EpochSeconds) -> None:
        """Compare and replace the editable fields under one write lock. Comments and
        heartbeats do not invalidate a draft. A refused reassignment rolls back every edit."""
        if not fields.title.strip():
            raise KanbanRefused("title is required")

        def change(tx: _Tx) -> None:
            row = tx.row(task)
            if row["status"] == S.ARCHIVED:
                raise MoveRefused("restore the task before editing it")
            if TaskFields.of(Task.from_row(row)) != before:
                raise MoveRefused("task changed while editing. Reopen the task to see the latest version.")
            if before.assignee != fields.assignee:
                _assign(tx, task, row, fields.assignee)
            if (before.title, before.body) != (fields.title, fields.body):
                tx.conn.execute(
                    "UPDATE tasks SET title = ?, body = ? WHERE id = ?", (fields.title.strip(), fields.body, task)
                )
                tx.event(task, "edited")
            if before.priority != fields.priority:
                tx.conn.execute("UPDATE tasks SET priority = ? WHERE id = ?", (fields.priority, task))
                tx.event(task, "reprioritized", {"priority": fields.priority})
            if before.model != fields.model:
                model = fields.model.model if fields.model else None
                provider = fields.model.provider if fields.model else None
                tx.conn.execute(
                    "UPDATE tasks SET model_override = ?, provider_override = ? WHERE id = ?", (model, provider, task)
                )
                tx.event(task, "model_override_set", {"model": model, "provider": provider})
            if before.effort != fields.effort:
                effort = None if fields.effort == "inherit" else fields.effort
                tx.conn.execute("UPDATE tasks SET reasoning_effort = ? WHERE id = ?", (effort, task))
                tx.event(task, "reasoning_effort_set", {"reasoning_effort": effort})

        self._write(now, change)

    def patch(
        self,
        task: TaskId,
        now: EpochSeconds,
        *,
        title: str | None = None,
        body: str | None = None,
        priority: int | None = None,
        result: str | None = None,
        summary: str | None = None,
        metadata: dict[str, object] | None = None,
    ) -> None:
        """Apply only the CLI fields supplied, in one transaction with any completed run backfill."""
        if title is not None and not title.strip():
            raise KanbanRefused("title is required")
        if priority is not None and not -(2**63) <= priority < 2**63:
            raise KanbanRefused("priority must fit in a 64-bit integer")

        def change(tx: _Tx) -> None:
            row = tx.row(task)
            tx.conn.execute(
                "UPDATE tasks SET title=COALESCE(?,title),body=COALESCE(?,body),"
                "priority=COALESCE(?,priority) WHERE id=?",
                (title, body, priority, task),
            )
            if priority is not None:
                tx.event(task, "reprioritized", {"priority": priority})
            changed = [name for name, value in (("title", title), ("body", body)) if value is not None]
            if changed and result is None:
                tx.event(task, "edited", {"fields": changed})
            if result is not None:
                if row["status"] != S.DONE:
                    raise MoveRefused("only a completed task can have a backfilled result")
                tx.conn.execute("UPDATE tasks SET result = ? WHERE id = ?", (result, task))
                completed = tx.conn.execute(
                    "SELECT id FROM task_runs WHERE task_id = ? AND outcome = 'completed' "
                    "ORDER BY COALESCE(ended_at, started_at, 0) DESC, id DESC LIMIT 1",
                    (task,),
                ).fetchone()
                handoff = summary if summary is not None else result
                if completed is None:
                    run = _synthesize_run(tx, task, "completed", handoff, metadata)
                else:
                    run = RunId(completed[0])
                    encoded = json.dumps(metadata, ensure_ascii=False) if metadata is not None else None
                    tx.conn.execute(
                        "UPDATE task_runs SET summary = ?, metadata = COALESCE(?,metadata) WHERE id = ?",
                        (handoff, encoded, run),
                    )
                changed = ["result", "summary"] + (["metadata"] if metadata is not None else [])
                tx.event(
                    task,
                    "edited",
                    {"fields": changed, "result_len": len(result), "summary": _first_line(handoff, 400)},
                    run,
                )

        self._write(now, change)

    def publish(self, task: TaskId, url: str, now: EpochSeconds) -> None:
        """A repository contract binds to one PR before gathering its checks, including on a failed attempt."""

        def change(tx: _Tx) -> None:
            row = tx.row(task)
            repo = row["completion_contract"]
            prefix = f"https://github.com/{repo}/pull/"
            if (
                not self.expected
                or self.expected.id != task
                or not url.startswith(prefix)
                or not url[len(prefix) :].isdigit()
            ):
                raise MoveRefused(f"cannot publish {task}: expected a pull request from the declared repository")
            tx.conn.execute("UPDATE tasks SET completion_contract=? WHERE id=?", (url, task))

        self._write(now, change)

    def _publication(self, tx: _Tx, task: TaskId) -> KanbanRefused | None:
        """The receipt and decision commit together. Return any refusal to raise after commit."""
        row = tx.row(task)
        if not row["completion_contract"] or row["completion_contract"] == "local-only":
            return None
        if self.expected is None or self.expected.id != task or self.receipt is None:
            raise MoveRefused(f"cannot complete {task} without required GitHub checks")
        proof = self.receipt
        tx.event(task, "pr_acceptance", proof, row["current_run_id"])
        if proof.get("ok") is True and proof.get("pr_url") == row["completion_contract"]:
            return None
        detail = f"PR acceptance {proof['classification']}: {proof.get('detail', '')} {proof['recovery']}"
        tx.conn.execute("UPDATE tasks SET last_failure_error=? WHERE id=?", (detail, task))
        return MoveRefused(detail)

    def complete_by_hand(
        self,
        task: TaskId,
        now: EpochSeconds,
        *,
        result: str | None = None,
        summary: str | None = None,
        metadata: dict[str, object] | None = None,
        worker_alive: Callable[[int, str | None], bool] = lambda pid, fingerprint: False,
        force: bool = False,
        uploads: Sequence[Upload] = (),
        created_cards: Sequence[str] = (),
    ) -> Verdict:
        """A person completes a task (`kanban complete`, a review approval): `running`, `ready`,
        `blocked` or `review` -> `done`. Refused while a parent is open, without evidence (a result or
        summary, or one already stored; a review approval needs none), or while a live worker runs it
        unless `force` (closing its run under it would orphan the process: `main`'s `LiveClaimError`)."""

        def change(tx: _Tx) -> Verdict | KanbanRefused:
            if tx.open_parents(task):
                return Verdict.PARENTS_OPEN
            row = tx.find(task)
            if row is None or row["status"] not in rule(Move.APPROVE).sources:
                return Verdict.REFUSED
            prior = row["status"]
            if prior != S.REVIEW and not any(_said(x) for x in (result, summary, row["result"])):
                preview: dict[str, object] = {
                    "result_preview": _first_line(result, 200),
                    "summary_preview": _first_line(summary, 200),
                }
                tx.event(task, "completion_blocked_empty_result", preview)
                return Verdict.EMPTY
            live = prior == S.RUNNING and row["claim_lock"] is not None and bool(row["worker_pid"])
            if live and not force and worker_alive(int(row["worker_pid"]), row["worker_started_at"]):
                return Verdict.LIVE
            if refused := _validate_cards(tx, task, created_cards, summary or result):
                return refused
            if refused := self._publication(tx, task):
                return refused
            tx.move(
                task,
                Move.APPROVE,
                sets=", result = ?, completed_at = ?, claim_lock = NULL, claim_expires = NULL, worker_pid = NULL,"
                " block_kind = NULL, block_recurrences = 0, consecutive_failures = 0, last_failure_error = NULL",
                args=(result, tx.now),
            )
            for upload in uploads:
                _attach(tx, task, upload)
            handoff = summary if summary is not None else result
            run = tx.end_run(task, "completed", status="done", summary=handoff, metadata=metadata)
            if run is None and (summary or metadata or result or prior == S.REVIEW):
                note: str | None = handoff
                extra: dict[str, object] | None = metadata
                if prior == S.REVIEW and not note and not extra:
                    note, extra = REVIEW_APPROVED, _MANUAL_APPROVAL
                run = _synthesize_run(tx, task, "completed", note, extra)
            shown = REVIEW_APPROVED if prior == S.REVIEW and not handoff else handoff
            _completion(tx, task, run, result, shown, metadata, created_cards)
            return Verdict.DONE

        outcome = self._write(now, change)
        if isinstance(outcome, KanbanRefused):
            raise outcome
        return outcome

    def block_by_hand(self, task: TaskId, reason: str | None, kind: str | None, now: EpochSeconds) -> bool:
        return self._block(task, reason, kind, now, None)

    def _block(
        self, task: TaskId, reason: str | None, kind: str | None, now: EpochSeconds, claim: Claim | None
    ) -> bool:
        """`running`/`ready` -> `blocked` (`main`'s `block_task` without a claim). A `dependency` block
        waits in `todo` (re-kinded `needs_input` when no parent is open); the same kind blocked again
        after an unblock counts a recurrence, and at `BLOCK_RECURRENCE_LIMIT` the task goes to `triage`
        for a person. An untyped breaker block is classified in place when a kind is given."""
        if kind is not None and kind not in BLOCK_KINDS:
            raise KanbanRefused(f"block kind must be one of {sorted(BLOCK_KINDS)} or None")

        def change(tx: _Tx) -> bool:
            row = tx.find(task)
            if row is None:
                return False
            if claim is not None:
                _hold(tx, claim)
            if row["status"] == S.BLOCKED:
                if kind is None or row["block_kind"] is not None or row["current_run_id"] is not None:
                    return False
                tx.conn.execute("UPDATE tasks SET block_kind = ?, block_recurrences = 1 WHERE id = ?", (kind, task))
                tx.event(task, "blocked", {"kind": kind, "reason": reason, "classified_in_place": True})
                return True
            if row["status"] not in rule(Move.BLOCK_BY_HAND).sources:
                return False
            source = (
                (S.REVIEW if _claimed_from_review(tx, task) else S.READY) if row["status"] == S.RUNNING else S.READY
            )
            payload: dict[str, object] = {"reason": reason, "kind": kind, "source_status": source}
            target, event, sets, args = S.TODO, "dependency_wait", ", block_kind = ?", (kind,)
            if kind == "dependency" and not tx.open_parents(task):
                payload.update(kind="needs_input", requested_kind=kind, rekind_reason="no_open_parent")
            final = payload["kind"]
            if final != "dependency":
                again = int(row["block_recurrences"] or 0) + 1 if row["block_kind"] == final else 1
                payload = {"reason": reason, "kind": final, "recurrences": again, "source_status": source}
                if kind == "dependency":
                    payload.update(requested_kind=kind, rekind_reason="no_open_parent")
                target, event = S.BLOCKED, "blocked"
                sets, args = ", block_kind = ?, block_recurrences = ?", (final, again)
                if again >= BLOCK_RECURRENCE_LIMIT:
                    payload["limit"] = BLOCK_RECURRENCE_LIMIT
                    target, event = S.TRIAGE, "block_loop_detected"
            tx.move(
                task,
                Move.BLOCK if claim else Move.BLOCK_BY_HAND,
                target=target,
                sets=", claim_lock = NULL, claim_expires = NULL, worker_pid = NULL" + sets,
                args=args,
            )
            run = tx.end_run(task, "blocked", status="blocked", summary=reason)
            if run is None and reason:
                run = _synthesize_run(tx, task, "blocked", reason, None)
            tx.event(task, event, payload, run)
            return True

        return self._write(now, change)

    def open_parents(self, task: TaskId) -> list[tuple[TaskId, str]]:
        """The parents that keep `task` waiting, with their status, in id order."""
        return self.db.read(
            lambda conn: [
                (TaskId(r[0]), str(r[1]))
                for r in conn.execute(
                    "SELECT p.id, p.status FROM task_links l JOIN tasks p ON p.id = l.parent_id WHERE l.child_id = ?"
                    f" AND p.status NOT IN ({_marks(PARENT_DONE)}) ORDER BY p.id",
                    (task, *PARENT_DONE),
                )
            ]
        )

    def unblock(self, task: TaskId, now: EpochSeconds) -> bool:
        """`blocked`/`scheduled` -> where it left off (`review` or `ready`), parents permitting. The
        failure streak starts again; the block kind and its recurrence count stay (only a completion
        clears them: `main` found resetting them let unblock/re-block loop forever)."""

        def change(tx: _Tx) -> bool:
            row = tx.find(task)
            if row is None or row["status"] not in (S.BLOCKED, S.SCHEDULED):
                return False
            resume = S.REVIEW if row["status"] == S.BLOCKED and _resumes_review(tx, task) else S.READY
            _close_dangling(tx, task, "invariant recovery on unblock")
            to = tx.move(
                task,
                Move.UNBLOCK,
                target=S.TODO if tx.open_parents(task) else resume,
                sets=", current_run_id = NULL, scheduled_until = NULL, consecutive_failures = 0,"
                " last_failure_error = NULL",
            )
            plain = to == S.READY and resume == S.READY
            tx.event(task, "unblocked", None if plain else {"status": to, "resume_status": resume})
            return True

        return self._write(now, change)

    def archive(self, task: TaskId, now: EpochSeconds) -> bool:
        """Archive (from any status); False for an unknown or already archived task. A running task's
        run ends as reclaimed; stopping its worker is the caller's business."""

        def change(tx: _Tx) -> bool:
            row = tx.find(task)
            if row is None or row["status"] == S.ARCHIVED:
                return False
            tx.move(
                task,
                Move.ARCHIVE,
                sets=", claim_lock = NULL, claim_expires = NULL, worker_pid = NULL, worker_started_at = NULL",
            )
            run = tx.end_run(task, "reclaimed", status="reclaimed", summary="task archived with run still active")
            tx.event(task, "archived", None, run)
            return True

        return self._write(now, change)

    def prune_events(self, now: EpochSeconds, days: int) -> int:
        """Prune old terminal events. Decomposition receipts must outlive the other history."""
        if days <= 0:
            return 0

        def change(tx: _Tx) -> int:
            return tx.conn.execute(
                "DELETE FROM task_events WHERE created_at < ? AND kind != 'decomposed' "
                "AND task_id IN (SELECT id FROM tasks WHERE status IN ('done', 'archived'))",
                (max(tx.now - 86_400 * days, 0),),
            ).rowcount

        return self._write(now, change)

    def delete_archived(self, task: TaskId, now: EpochSeconds) -> bool:
        """Delete an archived task and every row about it; anything else must be archived first, so losing
        data takes two deliberate steps."""

        def change(tx: _Tx) -> bool:
            row = tx.find(task)
            if row is None or row["status"] != S.ARCHIVED:
                return False
            tx.conn.execute("DELETE FROM task_links WHERE parent_id = ? OR child_id = ?", (task, task))
            for table in ("task_comments", "task_events", "task_runs", "kanban_notify_subs"):
                tx.conn.execute(f"DELETE FROM {table} WHERE task_id = ?", (task,))
            return tx.conn.execute("DELETE FROM tasks WHERE id = ?", (task,)).rowcount == 1

        return self._write(now, change)

    def move_by_hand(self, task: TaskId, to: TaskStatus, now: EpochSeconds) -> str:
        """A person's drag or `kanban.move`, as `main`'s matrix allows; a running task's run ends."""

        def change(tx: _Tx) -> str:
            source = tx.status(task)
            if source not in MANUAL or not can_move(S(source), to):
                raise MoveRefused(f"cannot move {task} from {source} to {to}")
            parents = tx.open_parents(task)
            if to is S.READY and parents:
                raise MoveRefused(f"cannot move {task} to ready: waiting on {', '.join(parents)}")
            # To do and Ready are decided by the parents (main promotes a parentless To do at its next tick).
            final = landing(not parents) if waiting(to) else to
            if final == source:
                return source
            run = tx.end_run(task, "reclaimed", error="moved by hand") if source == S.RUNNING else None
            new = tx.move(
                task,
                Move.MANUAL,
                target=final,
                sets=", claim_lock = NULL, claim_expires = NULL, worker_pid = NULL, worker_started_at = NULL",
            )
            tx.event(task, "status", {"status": new, "requested_status": to, "manual": True}, run)
            return new

        return self._write(now, change)

    def reclaim(
        self, task: TaskId, reason: str | None, now: EpochSeconds, termination: dict[str, object] | None = None
    ) -> bool:
        """A person ends the run regardless of expiry (`kanban reclaim`); the task goes back to where the run
        was claimed from and the failure streak starts again. `termination` is what stopping the worker
        came to (recorded on the run and the event, as `main` does); False when nothing runs."""

        def change(tx: _Tx) -> bool:
            row = tx.find(task)
            if row is None or row["status"] != S.RUNNING:
                return False
            lock = row["claim_lock"]
            retry = _land(tx, task, Landing.RETRY, None)
            report = dict(termination or {})
            run = tx.end_run(
                task,
                "reclaimed",
                error=f"manual_reclaim: {reason}" if reason else f"manual_reclaim lock={lock}",
                metadata=report or None,
            )
            to = tx.move(
                task,
                Move.RECLAIM,
                target=S(retry),
                sets=", claim_lock = NULL, claim_expires = NULL, worker_pid = NULL, worker_started_at = NULL,"
                " consecutive_failures = 0, last_failure_error = NULL",
            )
            payload: dict[str, object] = {"manual": True, "reason": reason, "prev_lock": lock, "retry_status": to}
            tx.event(task, "reclaimed", {**payload, **report}, run)
            return True

        return self._write(now, change)

    def settle(self, now: EpochSeconds, limit: int = DEFAULT_FAILURE_LIMIT) -> int:
        """`main`'s `recompute_ready`, run by every dispatcher tick and before `kanban list`: wake parks
        whose time came, land every waiting task, and let a breaker block whose limit now allows it
        return; returns how many moved."""

        def change(tx: _Tx) -> int:
            woke = tx.conn.execute(
                "SELECT id, scheduled_until FROM tasks WHERE status = 'scheduled' AND scheduled_until IS NOT NULL"
                " AND scheduled_until <= ?",
                (tx.now,),
            ).fetchall()
            for raw, deadline in woke:
                task = TaskId(raw)
                _close_dangling(tx, task, "invariant recovery on scheduled wake")
                to = tx.move(
                    task,
                    Move.WAKE,
                    sets=", scheduled_until = NULL, current_run_id = NULL, consecutive_failures = 0,"
                    " last_failure_error = NULL",
                )
                reason = "scheduled deadline elapsed"
                tx.event(task, "unblocked", {"reason": reason, "status": to, "deadline": deadline})
            for (raw,) in tx.conn.execute("SELECT id FROM tasks WHERE status IN ('todo', 'ready')").fetchall():
                _settle(tx, TaskId(raw))
            for raw, failures, retries in tx.conn.execute(
                "SELECT id, consecutive_failures, max_retries FROM tasks WHERE status = 'blocked'"
            ).fetchall():
                task = TaskId(raw)
                allowed = int(retries) if retries is not None else limit
                if tx.open_parents(task) or _sticky(tx, task) or int(failures or 0) >= allowed:
                    continue
                to = tx.move(task, Move.RECOVER)
                tx.event(task, "promoted", {"status": to} if to != S.READY else None)
            return len(tx.changed)

        return self._write(now, change)

    # --- the dispatcher and the holder ------------------------------------------------------------

    def claim(
        self,
        task: TaskId,
        lock: ClaimLock,
        now: EpochSeconds,
        ttl: Seconds = DEFAULT_CLAIM_TTL,
        expect_assignee: str | None = None,
        *,
        review: bool = False,
    ) -> Claim | None:
        """`ready -> running`, opening one run; None when another claimer won or the task is not ready."""

        def change(tx: _Tx) -> Claim | None:
            row = tx.row(task)
            if row["status"] != (S.REVIEW if review else S.READY) or row["claim_lock"] is not None:
                return None
            if expect_assignee is not None and row["assignee"] != expect_assignee:
                return None
            if tx.open_parents(task):
                tx.move(task, Move.DEMOTE)
                if review:
                    tx.event(task, "dependency_wait", {"reason": "parent_reopened", "source_status": "review"})
                else:
                    tx.event(task, "claim_rejected", {"reason": "parents_not_done"})
                return None
            return _open_run(tx, task, Move.CLAIM_REVIEW if review else Move.CLAIM, lock, _expiry(tx, ttl), row)

        return self._write(now, change)

    def heartbeat(
        self, claim: Claim, now: EpochSeconds, ttl: Seconds = DEFAULT_CLAIM_TTL, *, note: str | None = None
    ) -> Claim:
        """The holder says it is alive; refused (`ClaimLost`) once the claim expired or ended."""

        def change(tx: _Tx) -> Claim:
            renewed = _extend(tx, claim, ttl, beat=True)
            tx.event(claim.task, "heartbeat", {"note": note} if note else None, claim.run)
            return renewed

        return self._write(now, change)

    def complete(
        self,
        claim: Claim,
        result: str | None,
        summary: str | None,
        now: EpochSeconds,
        metadata: dict[str, object] | None = None,
        *,
        uploads: Sequence[Upload] = (),
        created_cards: Sequence[str] = (),
    ) -> None:
        def change(tx: _Tx) -> KanbanRefused | None:
            _hold(tx, claim)
            if not (_said(summary) or _said(result)):
                raise KanbanRefused("provide at least one of: summary (preferred), result")
            if tx.open_parents(claim.task):
                raise MoveRefused(f"cannot complete {claim.task}: a parent is not done")
            if refused := _validate_cards(tx, claim.task, created_cards, summary or result):
                return refused
            if refused := self._publication(tx, claim.task):
                return refused
            for upload in uploads:
                _attach(tx, claim.task, upload)
            tx.move(
                claim.task,
                Move.COMPLETE,
                sets=", result = ?, completed_at = ?, claim_lock = NULL,"
                " claim_expires = NULL, worker_pid = NULL, block_kind = NULL, block_recurrences = 0,"
                " consecutive_failures = 0, last_failure_error = NULL",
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
            _completion(tx, claim.task, run, result, handoff, metadata, created_cards)

            return None

        if refused := self._write(now, change):
            raise refused

    def block(self, claim: Claim, reason: str, now: EpochSeconds, kind: str | None = None) -> None:
        if not self._block(claim.task, reason, kind, now, claim):
            raise ClaimLost(f"{claim.task}: run {claim.run} is no longer current")

    def schedule(self, task: TaskId, now: EpochSeconds, reason: str | None, deadline: int | None) -> None:
        def change(tx: _Tx) -> None:
            tx.move(
                task,
                Move.SCHEDULE,
                sets=", claim_lock = NULL, claim_expires = NULL, worker_pid = NULL, scheduled_until = ?",
                args=(deadline,),
            )
            run = tx.end_run(task, "scheduled", summary=reason)
            if run is None and reason:
                run = _synthesize_run(tx, task, "scheduled", reason, None)
            details: dict[str, object] = {"reason": reason}
            if deadline is not None:
                details["scheduled_until"] = deadline
            tx.event(task, "scheduled", details, run)

        self._write(now, change)

    def request_review(
        self,
        task: TaskId,
        now: EpochSeconds,
        summary: str,
        reviewer: str | None,
        metadata: dict[str, object] | None = None,
        *,
        uploads: Sequence[Upload] = (),
    ) -> None:
        """A round trip through review remembers both participants even across a retry."""

        def change(tx: _Tx) -> None:
            row = tx.row(task)
            target = reviewer
            if target is None:
                last = tx.conn.execute(
                    "SELECT payload FROM task_events WHERE task_id = ? AND kind = 'changes_requested'"
                    " ORDER BY id DESC LIMIT 1",
                    (task,),
                ).fetchone()
                if last:
                    prior = _payload(last[0]).get("reviewer")
                    if not isinstance(prior, str) or not prior:
                        raise MoveRefused("no previous reviewer recorded, pass reviewer explicitly")
                    target = prior
            implementer = row["assignee"] if row["current_run_id"] or row["assignee"] != target else None
            for upload in uploads:
                _attach(tx, task, upload)
            tx.move(
                task,
                Move.REQUEST_REVIEW,
                sets=", claim_lock = NULL, claim_expires = NULL, worker_pid = NULL, assignee = COALESCE(?, assignee)",
                args=(target,),
            )
            run = tx.end_run(task, "review_requested", status="review", summary=summary, metadata=metadata)
            if run is None and (summary or metadata):
                run = _synthesize_run(tx, task, "review_requested", summary, metadata)
                tx.conn.execute("UPDATE task_runs SET profile=? WHERE id=?", (implementer, run))
            payload = _completed(None, summary, metadata)
            payload.pop("result_len")
            payload.update(implementer=implementer, reviewer=target)
            tx.event(task, "review_requested", payload, run)

        self._write(now, change)

    def reopen_review(self, task: TaskId, now: EpochSeconds) -> bool:
        """Restore the implementer and preserve the retry counter through a review round trip."""

        def change(tx: _Tx) -> bool:
            row = tx.find(task)
            if row is None or row["status"] != S.REVIEW:
                return False
            _close_dangling(tx, task, "invariant recovery on review reopen")
            last = tx.conn.execute(
                "SELECT payload FROM task_events WHERE task_id = ? AND kind='review_requested' "
                "ORDER BY id DESC LIMIT 1",
                (task,),
            ).fetchone()
            implementer = _payload(last[0]).get("implementer") if last else None
            if not isinstance(implementer, str) or not implementer.strip():
                implementer = None
            status = tx.move(
                task,
                Move.REOPEN_REVIEW,
                sets=", current_run_id=NULL, claim_lock=NULL, claim_expires=NULL, worker_pid=NULL, "
                "worker_started_at=NULL, assignee=COALESCE(?,assignee)",
                args=(implementer,),
            )
            payload: dict[str, object] = {"status": status}
            if implementer:
                payload["implementer"] = implementer
            tx.event(task, "review_reopened", payload if payload != {"status": "ready"} else None)
            return True

        return self._write(now, change)

    def promote(
        self, task: TaskId, actor: str, reason: str | None, now: EpochSeconds, *, dry_run: bool = False
    ) -> None:
        """An operator can promote a waiting card only after all parents have landed."""

        def change(tx: _Tx) -> None:
            row = tx.find(task)
            if row is None:
                raise UnknownTask(f"task {task} not found")
            if row["status"] not in (S.TODO, S.BLOCKED):
                raise MoveRefused(f"task {task} is {row['status']!r}; promote only applies to 'todo' or 'blocked'")
            if parents := tx.open_parents(task):
                raise MoveRefused(
                    f"unsatisfied parent dependencies: {', '.join(parents)} "
                    "(the ready -> running claim re-checks parents, so promotion cannot bypass them; "
                    f"complete the parents or drop the link with `hermes kanban unlink <parent_id> {task}`)"
                )
            if not dry_run:
                tx.move(task, Move.MANUAL_PROMOTE)
                tx.event(task, "promoted_manual", {"actor": actor, "reason": reason})

        self._write(now, change)

    def request_changes(self, task: TaskId, now: EpochSeconds, reason: str) -> str:
        def change(tx: _Tx) -> str:
            if not _claimed_from_review(tx, task):
                raise MoveRefused("active run was not claimed from review")
            last = tx.conn.execute(
                "SELECT payload FROM task_events WHERE task_id = ? AND kind='review_requested'"
                " ORDER BY id DESC LIMIT 1",
                (task,),
            ).fetchone()
            implementer = _payload(last[0]).get("implementer") if last else None
            if not isinstance(implementer, str) or not implementer:
                raise MoveRefused("review handoff has no valid implementer provenance")
            reviewer = tx.row(task)["assignee"]
            to = tx.move(
                task,
                Move.REQUEST_CHANGES,
                sets=", claim_lock = NULL, claim_expires = NULL, worker_pid = NULL, assignee = ?",
                args=(implementer,),
            )
            run = tx.end_run(task, "changes_requested", status=to, summary=reason)
            tx.event(
                task,
                "changes_requested",
                {"implementer": implementer, "reviewer": reviewer, "status": to, "reason": reason},
                run,
            )
            return implementer

        return self._write(now, change)

    def workspace(self, claim: Claim, path: Path, branch: str | None, now: EpochSeconds) -> None:
        """Bind the concrete directory and branch before starting a worker on this claim."""

        def change(tx: _Tx) -> None:
            _hold(tx, claim)
            tx.conn.execute(
                "UPDATE tasks SET workspace_path = ?, branch_name = ? WHERE id = ?", (str(path), branch, claim.task)
            )

        self._write(now, change)

    def adopt(self, claim: Claim, pid: int, fingerprint: str, now: EpochSeconds) -> None:
        """Record the worker the dispatcher started for `claim` (its pid and the fingerprint that tells
        it from a reused pid, `main`'s `_set_worker_pid`); refused once the claim is no longer held."""

        def change(tx: _Tx) -> None:
            _hold(tx, claim)
            updated = tx.conn.execute(
                "UPDATE tasks SET worker_pid = ?, worker_started_at = ? WHERE id = ? AND worker_pid IS NULL",
                (pid, fingerprint, claim.task),
            )
            if updated.rowcount != 1:
                raise ClaimLost(f"{claim.task}: run already has a worker")
            tx.conn.execute(
                "UPDATE task_runs SET worker_pid = ?, worker_started_at = ? WHERE id = ?", (pid, fingerprint, claim.run)
            )
            tx.event(claim.task, "spawned", {"pid": pid, "started_at": fingerprint}, claim.run)

        self._write(now, change)

    def renew(self, claim: Claim, now: EpochSeconds, ttl: Seconds = DEFAULT_CLAIM_TTL) -> Claim | None:
        """The dispatcher extends the claim of a worker it sees alive, before it expires; None when the
        claim already expired or ended (it is then never extended: expiry is final)."""
        try:
            return self._write(now, lambda tx: _extend(tx, claim, ttl, beat=False))
        except ClaimLost:
            return None

    def retire(self, worker: EndedWorker, now: EpochSeconds, *, stopped: bool) -> None:
        """Forget a pid only if it still names the closed run we checked."""

        def change(tx: _Tx) -> None:
            cleared = tx.conn.execute(
                "UPDATE task_runs SET worker_pid = NULL, worker_started_at = NULL WHERE id = ? AND ended_at IS NOT NULL"
                " AND worker_pid = ? AND worker_started_at = ?",
                (worker.run, worker.pid, worker.fingerprint),
            )
            if cleared.rowcount and stopped:
                tx.event(
                    TaskId(worker.task),
                    "terminal_worker_reaped",
                    {"pid": worker.pid, "worker_started_at": worker.fingerprint},
                    RunId(worker.run),
                )

        self._write(now, change)

    def deferred(self, task: TaskId, kind: str, payload: dict[str, object], now: EpochSeconds) -> None:
        """Explain a dispatch skip without growing the event stream every tick."""

        def change(tx: _Tx) -> None:
            row = tx.conn.execute(
                "SELECT kind, payload FROM task_events WHERE task_id = ? ORDER BY id DESC LIMIT 1", (task,)
            ).fetchone()
            if row is None or row[0] != kind or row[1] != json.dumps(payload, ensure_ascii=False):
                tx.event(task, kind, payload)

        self._write(now, change)

    def expire(
        self, now: EpochSeconds, limit: int = DEFAULT_FAILURE_LIMIT, *, live: frozenset[TaskId] = frozenset()
    ) -> list[TaskId]:
        """End every claim past its expiry (the sweep); each counts as a failure toward the breaker."""

        def change(tx: _Tx) -> list[TaskId]:
            rows = tx.conn.execute(
                "SELECT id, claim_lock, worker_pid, claim_expires FROM tasks WHERE status = 'running'"
                " AND claim_expires IS NOT NULL AND claim_expires <= ?",
                (tx.now,),
            ).fetchall()
            rows = [row for row in rows if row[0] not in live]
            for task, lock, pid, expires in rows:
                payload = {"stale_lock": lock, "worker_pid": pid, "claim_expires": expires, "now": tx.now}
                _fail(tx, TaskId(task), Move.EXPIRE, "reclaimed", f"claim expired (lock={lock})", limit, payload)
            return [TaskId(r[0]) for r in rows]

        return self._write(now, change)

    def fail(
        self,
        task: TaskId,
        outcome: str,
        error: str,
        now: EpochSeconds,
        limit: int = DEFAULT_FAILURE_LIMIT,
        run: RunId | None = None,
    ) -> str:
        """A run ended without a verdict (crashed, timed_out, spawn_failed): count it, land or trip."""

        def change(tx: _Tx) -> str:
            if run is not None and tx.row(task)["current_run_id"] != run:
                raise ClaimLost(f"{task}: run {run} is no longer current")
            return _fail(tx, task, Move.FAIL, outcome, error, limit, {})

        return self._write(now, change)


def _insert(
    tx: _Tx, task: TaskId, columns: dict[str, object], parents: tuple[TaskId, ...], start: Start, holder: Claim | None
) -> TaskId:
    found = {parent: tx.find(parent) for parent in parents}
    missing = [parent for parent, row in found.items() if row is None]
    if missing:
        raise UnknownTask(f"unknown parent task(s): {', '.join(missing)}")
    tenant = columns["tenant"]
    for row in found.values():
        tenant = tenant or (row["tenant"] if row is not None else None)
    open_parents = [p for p in parents if tx.status(p) not in PARENT_DONE]
    match start:
        case Start.LAND:
            status = landing(not open_parents)
        case Start.TRIAGE:
            status = S.TRIAGE
        case Start.BLOCKED:
            status = S.BLOCKED
        case _:
            assert_never(start)
    row = {**columns, "id": task, "status": status, "tenant": tenant, "created_at": tx.now}
    names = ", ".join(row)
    tx.conn.execute(f"INSERT INTO tasks ({names}) VALUES ({_marks(row)})", tuple(row.values()))
    for parent in parents:
        tx.conn.execute("INSERT OR IGNORE INTO task_links (parent_id, child_id) VALUES (?, ?)", (parent, task))
    skills = columns["skills"]
    tx.event(
        task,
        "created",
        {
            "assignee": columns["assignee"],
            "status": status,
            "parents": list(parents),
            "creator_task_id": holder.task if holder else None,
            "tenant": tenant,
            "workspace_kind": columns["workspace_kind"],
            "workspace_path": columns["workspace_path"],
            "branch_name": columns["branch_name"],
            "project_id": columns["project_id"],
            "skills": json.loads(skills) or None if isinstance(skills, str) else None,
            "goal_mode": True if columns["goal_mode"] else None,
            "model_override": columns["model_override"],
            "provider_override": columns["provider_override"],
        },
    )
    if status == S.BLOCKED:
        actor = columns["created_by"] or "user"
        tx.event(task, "blocked", {"reason": "initial_status", "status": "blocked", "actor": actor})
    if status == S.TODO:
        tx.event(task, "dependency_wait", {"reason": "parent_not_done", "parent": open_parents[0]})
    inherit(tx.conn, task, ([holder.task, *parents] if holder else parents), tx.now)
    return task


def _close_dangling(tx: _Tx, task: TaskId, note: str) -> None:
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


def _reaches(conn: sqlite3.Connection, start: str, goal: str) -> bool:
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


def _expiry(tx: _Tx, ttl: Seconds) -> EpochSeconds:
    """`now + ttl` in the whole seconds the columns hold."""
    return EpochSeconds(tx.now + int(ttl))


def _open_run(tx: _Tx, task: TaskId, move: Move, lock: ClaimLock, expires: EpochSeconds, row: sqlite3.Row) -> Claim:
    tx.move(
        task,
        move,
        sets=", claim_lock = ?, claim_expires = ?, last_heartbeat_at = NULL, worker_started_at = NULL,"
        " started_at = COALESCE(started_at, ?)",
        args=(lock, int(expires), tx.now),
    )
    cursor = tx.conn.execute(
        "INSERT INTO task_runs (task_id, profile, step_key, status, claim_lock, claim_expires, max_runtime_seconds,"
        " started_at) VALUES (?, ?, ?, 'running', ?, ?, ?, ?)",
        (task, row["assignee"], row["current_step_key"], lock, int(expires), row["max_runtime_seconds"], tx.now),
    )
    run = RunId(int(cursor.lastrowid or 0))
    tx.conn.execute("UPDATE tasks SET current_run_id = ? WHERE id = ?", (run, task))
    extra = {"source_status": "review"} if move is Move.CLAIM_REVIEW else {}
    tx.event(task, "claimed", {"lock": lock, "expires": int(expires), "run_id": run, **extra}, run)
    return Claim(task, run, lock, expires)


def _hold(tx: _Tx, claim: Claim) -> None:
    """The claim is still the holder's: its run is open and current, its lock set, and unexpired."""
    held = tx.conn.execute(
        "SELECT 1 FROM tasks t JOIN task_runs r ON r.id = t.current_run_id WHERE t.id = ? AND t.status = 'running'"
        " AND t.current_run_id = ? AND t.claim_lock = ? AND t.claim_expires > ? AND r.ended_at IS NULL",
        (claim.task, claim.run, claim.lock, tx.now),
    ).fetchone()
    if held is None:
        raise ClaimLost(f"{claim.task}: the claim of run {claim.run} is no longer held")


def _extend(tx: _Tx, claim: Claim, ttl: Seconds, *, beat: bool) -> Claim:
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


def _fail(tx: _Tx, task: TaskId, move: Move, outcome: str, error: str, limit: int, extra: dict[str, object]) -> str:
    row = tx.row(task)
    if outcome in ("rate_limited", "stale", "orphaned"):
        retry = S(_land(tx, task, Landing.RETRY, None))
        payload = {"retry_status": retry, **extra}
        run = tx.end_run(task, outcome, error=error[:500], metadata=payload)
        tx.move(
            task,
            move,
            target=retry,
            sets=", claim_lock = NULL, claim_expires = NULL,"
            " worker_pid = NULL, worker_started_at = NULL, last_heartbeat_at = NULL",
        )
        tx.event(task, outcome, payload, run)
        return retry
    failures = int(row["consecutive_failures"] or 0) + 1
    effective = int(row["max_retries"]) if row["max_retries"] is not None else limit
    trip = failures >= effective
    retry = S.BLOCKED if trip else S(_land(tx, task, Landing.RETRY, None))
    run = tx.end_run(task, outcome, error=error[:500], metadata={"failures": failures, "retry_status": retry})
    tx.move(
        task,
        Move.TRIP if trip else move,
        target=retry,
        sets=", claim_lock = NULL, claim_expires = NULL,"
        " worker_pid = NULL, worker_started_at = NULL, consecutive_failures = ?, last_failure_error = ?",
        args=(failures, error[:500]),
    )
    tx.event(task, outcome, {"error": error[:500], "failures": failures, "retry_status": retry, **extra}, run)
    if trip:
        tx.event(task, "gave_up", {"failures": failures, "limit": effective, "error": error[:500]}, run)
    return retry


def _first_line(text: str | None, limit: int) -> str | None:
    lines = (text or "").strip().splitlines()
    return lines[0][:limit] if lines else None


def _said(text: object) -> bool:
    return isinstance(text, str) and bool(text.strip())


def _validate_cards(
    tx: _Tx, task: TaskId, cards: Sequence[str], text: str | None,
) -> KanbanRefused | None:
    """Refuse an unverifiable created-card claim, keeping its evidence on the original run."""
    if not cards:
        return None
    assignee = tx.row(task)["assignee"]
    verified, missing = [], []
    children = {r[0] for r in tx.conn.execute("SELECT child_id FROM task_links WHERE parent_id=?", (task,))}
    for key in dict.fromkeys(cards):
        row = tx.find(TaskId(key))
        creator = row["created_by"] if row is not None else None
        trusted = creator is not None and (creator in {task, assignee} or key in children)
        (verified if trusted else missing).append(key)
    if not missing:
        return None
    tx.event(task, "completion_blocked_hallucination", {
        "phantom_cards": missing, "verified_cards": verified, "summary_preview": _first_line(text, 200),
    })
    return KanbanRefused(f"created_cards: {', '.join(missing)} missing or not created by this worker")


def _completion(
    tx: _Tx, task: TaskId, run: RunId | None, result: str | None, summary: str | None,
    metadata: dict[str, object] | None, cards: Sequence[str],
) -> None:
    payload = _completed(result, summary, metadata)
    if cards:
        payload["verified_cards"] = list(dict.fromkeys(cards))
    tx.event(task, "completed", payload, run)
    # A mention in prose is advisory. An unknown id in created_cards above gates the actual write.
    references = re.findall(r"\bt_[0-9a-f]{8,}\b", " ".join((summary or "", result or "")))
    missing = [key for key in dict.fromkeys(references) if tx.find(TaskId(key)) is None]
    if missing:
        tx.event(task, "suspected_hallucinated_references",
                 {"phantom_refs": missing, "source": "completion_summary"}, run)


def _completed(result: str | None, summary: str | None, metadata: dict[str, object] | None) -> dict[str, object]:
    """The `completed` event: the summary's first line (what notifiers show) and the declared artifacts."""
    payload: dict[str, object] = {"result_len": len(result) if result else 0, "summary": _first_line(summary, 400)}
    artifacts = metadata.get("artifacts") if metadata else None
    if isinstance(artifacts, list | tuple):
        cleaned = [a.strip() for a in artifacts if isinstance(a, str) and a.strip()]
        if cleaned:
            payload["artifacts"] = cleaned
    return payload


def _synthesize_run(
    tx: _Tx, task: TaskId, outcome: str, summary: str | None, metadata: dict[str, object] | None
) -> RunId:
    """A zero-length closed run for a never-claimed task's verdict, so its handoff stays in the history."""
    row = tx.row(task)
    cursor = tx.conn.execute(
        "INSERT INTO task_runs (task_id, profile, step_key, status, outcome, summary, error, metadata, started_at,"
        " ended_at) VALUES (?, ?, ?, ?, ?, ?, NULL, ?, ?, ?)",
        (
            task,
            row["assignee"],
            row["current_step_key"],
            outcome,
            outcome,
            summary,
            json.dumps(metadata, ensure_ascii=False) if metadata else None,
            tx.now,
            tx.now,
        ),
    )
    return RunId(int(cursor.lastrowid or 0))


__all__ = [
    "DEFAULT_CLAIM_TTL",
    "DEFAULT_FAILURE_LIMIT",
    "MANUAL",
    "UNVERIFIED_WORKER",
    "BoardWriter",
    "Claim",
    "ClaimLost",
    "GraphRefused",
    "KanbanRefused",
    "MoveRefused",
    "UnknownTask",
    "Upload",
    "Verdict",
    "claim_of",
]
