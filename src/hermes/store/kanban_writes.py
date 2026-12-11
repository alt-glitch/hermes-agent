"""A person's writes to a kanban board (the CLI's verbs, the RPC's `kanban.move`, the desktop's drag),
each one `BEGIN IMMEDIATE` transaction on `main`'s schema through `kanban_transaction.write`.

The claim's own lifecycle (claim, heartbeat, a holder's verdict, the dispatcher's renew and sweep) is
`kanban_claims`. Rows, events and payloads are the ones `main` writes (`hermes_cli/kanban_db.py`).
"""

import enum
import hashlib
import json
import re
import shutil
import sqlite3
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final, assert_never

from hermes.core.ids import SessionId, TaskId, new_task_id
from hermes.core.units import ByteCount, EpochSeconds, Seconds
from hermes.store.db import Database
from hermes.store.kanban import BUSY_MS, TaskStatus
from hermes.store.kanban_details import Attachment, Recipient, Scalar, attachment_of, delivery_metadata
from hermes.store.kanban_transaction import (
    DEFAULT_FAILURE_LIMIT,
    GraphRefused,
    KanbanRefused,
    MoveRefused,
    Transaction,
    UnknownTask,
    claimed_from_review,
    close_dangling,
    completed_payload,
    first_line,
    land,
    marks,
    payload_of,
    reaches,
    resumes_review,
    said,
    settle,
    sticky,
    synthesize_run,
    write,
)
from hermes.store.kanban_workflow import (
    MANUAL,
    PARENT_DONE,
    SCRATCH,
    Goal,
    Landing,
    ModelPin,
    Move,
    RunId,
    Start,
    Workspace,
    can_move,
    landing,
    rule,
    waiting,
    workspace_columns,
)

S = TaskStatus
BLOCK_KINDS: Final = frozenset({"dependency", "needs_input", "capability", "transient"})
BLOCK_RECURRENCE_LIMIT: Final = 2  # the same block after an unblock this often goes to triage
REVIEW_APPROVED: Final = "Review approved without additional evidence."
_MANUAL_APPROVAL: Final[dict[str, object]] = {"source_status": "review", "approval": "manual"}
_ID_DRAWS: Final = 8  # `t_` + 8 hex digits: a collision is rare, eight in a row means the source is broken


class Verdict(enum.Enum):
    """What a person's completion came to."""

    DONE = "done"
    REFUSED = "refused"  # unknown, or not in a status a person may complete from
    PARENTS_OPEN = "parents_open"
    EMPTY = "empty"  # no result or summary to show for it
    LIVE = "live"  # a live worker runs it and `force` was not given


@dataclass(frozen=True, slots=True)
class Title:
    text: str


@dataclass(frozen=True, slots=True)
class Body:
    text: str


@dataclass(frozen=True, slots=True)
class Priority:
    value: int


type Change = Title | Body | Priority


@dataclass(frozen=True, slots=True)
class Backfill:
    """A done task's late result, with the handoff summary and metadata its completed run carries."""

    result: str
    summary: str | None = None
    metadata: dict[str, object] | None = None


@dataclass(frozen=True, slots=True)
class Edit:
    """`kanban edit`: the fields it changes, and a result to backfill on a done task."""

    changes: tuple[Change, ...] = ()
    backfill: Backfill | None = None


class NotAllowed(MoveRefused):
    """A move `main`'s manual matrix does not offer (no gate was consulted)."""


class BoardWriter:
    """The writes of one board. `now` is passed in (a clock the dispatcher and tests control)."""

    def __init__(self, db: Database, ids: Callable[[], TaskId] = new_task_id) -> None:
        self.db = db
        self.ids = ids  # a test passes a source that repeats, to show a collision is drawn again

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
        pin: ModelPin | None = None,
        goal: Goal | None = None,
        session: SessionId | None = None,
        completion_contract: str | None = None,
    ) -> TaskId:
        """A new task, linked under `parents` (an existing non-archived task with `idempotency_key` is
        returned instead of a duplicate)."""
        if not title.strip():
            raise KanbanRefused("title is required")
        kind, path, branch = workspace_columns(workspace)
        columns: dict[str, object] = {
            "title": title.strip(),
            "body": body,
            "assignee": assignee,
            "priority": priority,
            "created_by": created_by,
            "workspace_kind": kind,
            "workspace_path": path,
            "branch_name": branch,
            "tenant": tenant,
            "idempotency_key": idempotency_key,
            "max_runtime_seconds": None if max_runtime is None else int(max_runtime),
            "skills": json.dumps(list(skills)) if skills is not None else None,
            "max_retries": max_retries,
            "model_override": pin.model if pin else None,
            "provider_override": pin.provider if pin else None,
            "goal_mode": 1 if goal else 0,
            "goal_max_turns": goal.max_turns if goal else None,
            "session_id": session,
            "completion_contract": completion_contract,
        }

        def change(tx: Transaction) -> TaskId:
            if idempotency_key:
                found = tx.conn.execute(
                    "SELECT id FROM tasks WHERE idempotency_key = ? AND status != 'archived'"
                    " ORDER BY created_at DESC LIMIT 1",
                    (idempotency_key,),
                ).fetchone()
                if found:
                    return TaskId(found[0])
            return _insert(tx, columns, tuple(dict.fromkeys(parents)), start, self.ids)

        return write(self.db, now, change)

    def link(self, parent: TaskId, child: TaskId, now: EpochSeconds) -> bool:
        """`parent -> child`; True when it sent a `ready` child back to `todo`."""
        if parent == child:
            raise GraphRefused("a task cannot depend on itself")

        def change(tx: Transaction) -> bool:
            missing = [
                t
                for t in (parent, child)
                if tx.conn.execute("SELECT 1 FROM tasks WHERE id = ?", (t,)).fetchone() is None
            ]
            if missing:
                raise UnknownTask(f"unknown task(s): {', '.join(missing)}")
            if tx.status(child) == S.RUNNING:
                raise GraphRefused(f"cannot link {parent} -> {child}: child is already running")
            if reaches(tx.conn, child, parent):
                raise GraphRefused(f"linking {parent} -> {child} would create a cycle")
            tx.conn.execute("INSERT OR IGNORE INTO task_links (parent_id, child_id) VALUES (?, ?)", (parent, child))
            gated = tx.status(child) == S.READY and bool(tx.open_parents(child))
            if gated:
                tx.move(child, Move.DEMOTE)
                tx.event(child, "dependency_wait", {"reason": "parent_not_done", "demoted": True, "parent": parent})
            tx.event(child, "linked", {"parent": parent, "child": child})
            return gated

        return write(self.db, now, change)

    def unlink(self, parent: TaskId, child: TaskId, now: EpochSeconds) -> bool:
        def change(tx: Transaction) -> bool:
            removed = (
                tx.conn.execute("DELETE FROM task_links WHERE parent_id = ? AND child_id = ?", (parent, child)).rowcount
                > 0
            )
            if removed:
                tx.event(child, "unlinked", {"parent": parent, "child": child})
                settle(tx, child)
            return removed

        return write(self.db, now, change)

    def comment(self, task: TaskId, author: str, body: str, now: EpochSeconds) -> int:
        if not body.strip():
            raise KanbanRefused("comment body is required")
        if not author.strip():
            raise KanbanRefused("comment author is required")

        def change(tx: Transaction) -> int:
            tx.task(task)
            cursor = tx.conn.execute(
                "INSERT INTO task_comments (task_id, author, body, created_at) VALUES (?, ?, ?, ?)",
                (task, author.strip(), body.strip(), tx.now),
            )
            tx.event(task, "commented", {"author": author, "len": len(body)})
            return int(cursor.lastrowid or 0)

        return write(self.db, now, change)

    def assign(self, task: TaskId, profile: str | None, now: EpochSeconds) -> bool:
        """Assign or unassign; False for an unknown task. A new profile starts a fresh failure streak."""

        def change(tx: Transaction) -> bool:
            row = tx.find(task)
            if row is None:
                return False
            if row.claim_lock is not None and row.status == S.RUNNING:
                raise MoveRefused(
                    f"cannot reassign {task}: currently running (claimed). "
                    "Wait for completion or reclaim the stale lock first."
                )
            fresh = ", consecutive_failures = 0, last_failure_error = NULL" if row.assignee != profile else ""
            tx.conn.execute(f"UPDATE tasks SET assignee = ?{fresh} WHERE id = ?", (profile, task))
            tx.event(task, "assigned", {"assignee": profile, "from": row.assignee})
            return True

        return write(self.db, now, change)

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
    ) -> Verdict:
        """A person completes a task (`kanban complete`, a review approval): `running`, `ready`,
        `blocked` or `review` -> `done`. Refused while a parent is open, without evidence (a result or
        summary, or one already stored; a review approval needs none), or while a live worker runs it
        unless `force` (closing its run under it would orphan the process: `main`'s `LiveClaimError`)."""

        def change(tx: Transaction) -> Verdict:
            if tx.open_parents(task):
                return Verdict.PARENTS_OPEN
            row = tx.find(task)
            if row is None or row.status not in rule(Move.APPROVE).sources:
                return Verdict.REFUSED
            prior = row.status
            if prior != S.REVIEW and not any(said(x) for x in (result, summary, row.result)):
                preview: dict[str, object] = {
                    "result_preview": first_line(result, 200),
                    "summary_preview": first_line(summary, 200),
                }
                tx.event(task, "completion_blocked_empty_result", preview)
                return Verdict.EMPTY
            live = prior == S.RUNNING and row.claim_lock is not None and bool(row.worker_pid)
            if live and not force and worker_alive(row.worker_pid, tx.fingerprint(task)):
                return Verdict.LIVE
            tx.move(
                task,
                Move.APPROVE,
                sets=", result = ?, completed_at = ?, claim_lock = NULL, claim_expires = NULL, worker_pid = NULL,"
                " block_kind = NULL, block_recurrences = 0, consecutive_failures = 0, last_failure_error = NULL",
                args=(result, tx.now),
            )
            handoff = summary if summary is not None else result
            run = tx.end_run(task, "completed", status="done", summary=handoff, metadata=metadata)
            if run is None and (summary or metadata or result or prior == S.REVIEW):
                note: str | None = handoff
                extra: dict[str, object] | None = metadata
                if prior == S.REVIEW and not note and not extra:
                    note, extra = REVIEW_APPROVED, _MANUAL_APPROVAL
                run = synthesize_run(tx, task, "completed", note, extra)
            shown = REVIEW_APPROVED if prior == S.REVIEW and not handoff else handoff
            tx.event(task, "completed", completed_payload(result, shown, metadata), run)
            return Verdict.DONE

        return write(self.db, now, change)

    def block_by_hand(self, task: TaskId, reason: str | None, kind: str | None, now: EpochSeconds) -> bool:
        """`running`/`ready` -> `blocked` (`main`'s `block_task` without a claim). A `dependency` block
        waits in `todo` (re-kinded `needs_input` when no parent is open); the same kind blocked again
        after an unblock counts a recurrence, and at `BLOCK_RECURRENCE_LIMIT` the task goes to `triage`
        for a person. An untyped breaker block is classified in place when a kind is given."""
        if kind is not None and kind not in BLOCK_KINDS:
            raise KanbanRefused(f"block kind must be one of {sorted(BLOCK_KINDS)} or None")

        def change(tx: Transaction) -> bool:
            row = tx.find(task)
            if row is None:
                return False
            if row.status == S.BLOCKED:
                if kind is None or row.block_kind is not None or row.current_run_id is not None:
                    return False
                tx.conn.execute("UPDATE tasks SET block_kind = ?, block_recurrences = 1 WHERE id = ?", (kind, task))
                tx.event(task, "blocked", {"kind": kind, "reason": reason, "classified_in_place": True})
                return True
            if row.status not in rule(Move.BLOCK_BY_HAND).sources:
                return False
            source = (S.REVIEW if claimed_from_review(tx, task) else S.READY) if row.status == S.RUNNING else S.READY
            payload: dict[str, object] = {"reason": reason, "kind": kind, "source_status": source}
            target, event, sets, args = S.TODO, "dependency_wait", ", block_kind = ?", (kind,)
            if kind == "dependency" and not tx.open_parents(task):
                payload.update(kind="needs_input", requested_kind=kind, rekind_reason="no_open_parent")
            final = payload["kind"]
            if final != "dependency":
                again = row.block_recurrences + 1 if row.block_kind == final else 1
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
                Move.BLOCK_BY_HAND,
                target=target,
                sets=", claim_lock = NULL, claim_expires = NULL, worker_pid = NULL" + sets,
                args=args,
            )
            run = tx.end_run(task, "blocked", status="blocked", summary=reason)
            if run is None and reason:
                run = synthesize_run(tx, task, "blocked", reason, None)
            tx.event(task, event, payload, run)
            return True

        return write(self.db, now, change)

    def open_parents(self, task: TaskId) -> list[tuple[TaskId, str]]:
        """The parents that keep `task` waiting, with their status, in id order."""
        return self.db.read(
            lambda conn: [
                (TaskId(r[0]), str(r[1]))
                for r in conn.execute(
                    "SELECT p.id, p.status FROM task_links l JOIN tasks p ON p.id = l.parent_id WHERE l.child_id = ?"
                    f" AND p.status NOT IN ({marks(PARENT_DONE)}) ORDER BY p.id",
                    (task, *PARENT_DONE),
                )
            ]
        )

    def unblock(self, task: TaskId, now: EpochSeconds) -> bool:
        """`blocked`/`scheduled` -> where it left off (`review` or `ready`), parents permitting. The
        failure streak starts again; the block kind and its recurrence count stay (only a completion
        clears them: `main` found resetting them let unblock/re-block loop forever)."""

        def change(tx: Transaction) -> bool:
            row = tx.find(task)
            if row is None or row.status not in (S.BLOCKED, S.SCHEDULED):
                return False
            resume = S.REVIEW if row.status == S.BLOCKED and resumes_review(tx, task) else S.READY
            close_dangling(tx, task, "invariant recovery on unblock")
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

        return write(self.db, now, change)

    def archive(self, task: TaskId, now: EpochSeconds) -> bool:
        """Archive (from any status); False for an unknown or already archived task. A running task's
        run ends as reclaimed; stopping its worker is the caller's business."""

        def change(tx: Transaction) -> bool:
            row = tx.find(task)
            if row is None or row.status == S.ARCHIVED:
                return False
            tx.move(
                task,
                Move.ARCHIVE,
                sets=", claim_lock = NULL, claim_expires = NULL, worker_pid = NULL, worker_started_at = NULL",
            )
            run = tx.end_run(task, "reclaimed", status="reclaimed", summary="task archived with run still active")
            tx.event(task, "archived", None, run)
            return True

        return write(self.db, now, change)

    def delete_archived(self, task: TaskId, now: EpochSeconds) -> bool:
        """Delete an archived task and every row about it; anything else must be archived first, so losing
        data takes two deliberate steps."""

        def change(tx: Transaction) -> bool:
            row = tx.find(task)
            if row is None or row.status != S.ARCHIVED:
                return False
            tx.conn.execute("DELETE FROM task_links WHERE parent_id = ? OR child_id = ?", (task, task))
            for table in ("task_comments", "task_events", "task_runs", "kanban_notify_subs"):
                tx.conn.execute(f"DELETE FROM {table} WHERE task_id = ?", (task,))
            return tx.conn.execute("DELETE FROM tasks WHERE id = ?", (task,)).rowcount == 1

        return write(self.db, now, change)

    def move_by_hand(self, task: TaskId, to: TaskStatus, now: EpochSeconds) -> str:
        """A person's drag or `kanban.move`, as `main`'s matrix allows; a running task's run ends."""

        def change(tx: Transaction) -> str:
            source = tx.status(task)
            if source not in MANUAL or not can_move(S(source), to):
                raise MoveRefused(f"cannot move {task} from {source} to {to}")
            if to is S.READY and tx.open_parents(task):
                raise MoveRefused(f"cannot move {task} to ready: a parent is not done")
            # To do and Ready are decided by the parents (main promotes a parentless To do at its next tick).
            final = landing(not tx.open_parents(task)) if waiting(to) else to
            if final == source:
                return source
            if source == S.RUNNING:
                tx.end_run(task, "reclaimed", error="moved by hand")
            new = tx.move(task, Move.MANUAL, target=final, sets=", claim_lock = NULL, claim_expires = NULL")
            tx.event(task, "status", {"status": new, "manual": True})
            return new

        return write(self.db, now, change)

    def reclaim(
        self, task: TaskId, reason: str | None, now: EpochSeconds, termination: dict[str, object] | None = None
    ) -> bool:
        """A person ends the run regardless of expiry (`kanban reclaim`); the task goes back to where the run
        was claimed from and the failure streak starts again. `termination` is what stopping the worker
        came to (recorded on the run and the event, as `main` does); False when nothing runs."""

        def change(tx: Transaction) -> bool:
            row = tx.find(task)
            if row is None or row.status != S.RUNNING:
                return False
            lock = row.claim_lock
            retry = land(tx, task, Landing.RETRY, None)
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

        return write(self.db, now, change)

    def settle(self, now: EpochSeconds, limit: int = DEFAULT_FAILURE_LIMIT) -> int:
        """`main`'s `recompute_ready`, run by every dispatcher tick and before `kanban list`: wake parks
        whose time came, land every waiting task, and let a breaker block whose limit now allows it
        return; returns how many moved."""

        def change(tx: Transaction) -> int:
            woke = tx.conn.execute(
                "SELECT id, scheduled_until FROM tasks WHERE status = 'scheduled' AND scheduled_until IS NOT NULL"
                " AND scheduled_until <= ?",
                (tx.now,),
            ).fetchall()
            for raw, deadline in woke:
                task = TaskId(raw)
                close_dangling(tx, task, "invariant recovery on scheduled wake")
                to = tx.move(
                    task,
                    Move.WAKE,
                    sets=", scheduled_until = NULL, current_run_id = NULL, consecutive_failures = 0,"
                    " last_failure_error = NULL",
                )
                reason = "scheduled deadline elapsed"
                tx.event(task, "unblocked", {"reason": reason, "status": to, "deadline": deadline})
            for (raw,) in tx.conn.execute("SELECT id FROM tasks WHERE status IN ('todo', 'ready')").fetchall():
                settle(tx, TaskId(raw))
            for raw, failures, retries in tx.conn.execute(
                "SELECT id, consecutive_failures, max_retries FROM tasks WHERE status = 'blocked'"
            ).fetchall():
                task = TaskId(raw)
                allowed = int(retries) if retries is not None else limit
                if tx.open_parents(task) or sticky(tx, task) or int(failures or 0) >= allowed:
                    continue
                to = tx.move(task, Move.RECOVER)
                tx.event(task, "promoted", {"status": to} if to != S.READY else None)
            return len(tx.changed)

        return write(self.db, now, change)

    def set_model(self, task: TaskId, model: str | None, provider: str | None, now: EpochSeconds) -> bool:
        """Pin (or with no model, clear both) the model a worker of `task` runs on its next dispatch; False for
        an unknown task. A provider without a model is refused: it would re-resolve the profile's model on
        another backend (`main`'s `_validate_model_override`)."""
        model, provider = (model or "").strip() or None, (provider or "").strip() or None
        if provider and not model:
            raise KanbanRefused("provider_override requires a model_override")

        def change(tx: Transaction) -> bool:
            row = tx.find(task)
            if row is None:
                return False
            if row.status == S.ARCHIVED:
                raise KanbanRefused(f"cannot set model override on archived task {task}")
            tx.conn.execute(
                "UPDATE tasks SET model_override = ?, provider_override = ? WHERE id = ?", (model, provider, task)
            )
            tx.event(task, "model_override_set", {"model": model, "provider": provider})
            return True

        return write(self.db, now, change)

    def edit(self, task: TaskId, change_to: Edit, now: EpochSeconds) -> bool:
        """Change a task's title, body or priority, or backfill a done task's result (and the handoff of its
        completed run); False for an unknown task or a result on a task that is not done."""

        def change(tx: Transaction) -> bool:
            row = tx.find(task)
            if row is None or (change_to.backfill is not None and row.status != S.DONE):
                return False
            fields: list[tuple[str, str | int]] = []
            for item in change_to.changes:
                match item:
                    case Title(text):
                        fields.append(("title", text))
                    case Body(text):
                        fields.append(("body", text))
                    case Priority(value):
                        fields.append(("priority", value))
                    case _:
                        assert_never(item)
            if change_to.backfill is not None:
                fields.append(("result", change_to.backfill.result))
            if not fields:
                return False
            sets = ", ".join(f"{name} = ?" for name, _ in fields)
            tx.conn.execute(f"UPDATE tasks SET {sets} WHERE id = ?", (*(v for _, v in fields), task))
            priority = next((v for n, v in fields if n == "priority"), None)
            if priority is not None:
                tx.event(task, "reprioritized", {"priority": priority})
            if change_to.backfill is None:
                named: list[object] = [n for n, _ in fields if n != "priority"]
                if named:
                    tx.event(task, "edited", {"fields": named})
                return True
            _backfill(tx, task, change_to.backfill)
            return True

        return write(self.db, now, change)

    def schedule(
        self, task: TaskId, reason: str | None, until: EpochSeconds | None, run: RunId | None, now: EpochSeconds
    ) -> bool:
        """Park a task in `scheduled` (waiting on time, not a person; never dispatched) until `until`, when
        the dispatcher's `settle` wakes it (None: only `unblock` ends the park). A running task's run ends
        `scheduled`; False when the task is in no status that parks (or runs another run than `run`)."""

        def change(tx: Transaction) -> bool:
            row = tx.find(task)
            if row is None or row.status not in rule(Move.SCHEDULE).sources:
                return False
            if run is not None and row.current_run_id != run:
                return False
            deadline = None if until is None else int(until)
            tx.move(
                task,
                Move.SCHEDULE,
                sets=", claim_lock = NULL, claim_expires = NULL, worker_pid = NULL, scheduled_until = ?",
                args=(deadline,),
            )
            ended = tx.end_run(task, "scheduled", status="scheduled", summary=reason)
            if ended is None and reason:
                ended = synthesize_run(tx, task, "scheduled", reason, None)
            extra: dict[str, object] = {"scheduled_until": deadline} if deadline is not None else {}
            tx.event(task, "scheduled", {"reason": reason, **extra}, ended)
            return True

        return write(self.db, now, change)

    def set_workspace(self, task: TaskId, path: str, now: EpochSeconds, *, branch: str | None = None) -> None:
        """Record where a claimed task's worker works, and a worktree's branch (`main`'s `set_workspace_path`,
        `set_branch_name`: the columns only)."""

        def change(tx: Transaction) -> None:
            tx.conn.execute("UPDATE tasks SET workspace_path = ? WHERE id = ?", (path, task))
            if branch is not None:
                tx.conn.execute("UPDATE tasks SET branch_name = ? WHERE id = ?", (branch, task))

        write(self.db, now, change)

    def note_heartbeat(self, task: TaskId, note: str | None, run: RunId | None, now: EpochSeconds) -> bool:
        """`kanban heartbeat`: a worker outside this host's dispatch says it is alive (`main`'s
        `heartbeat_worker`: the time and a `heartbeat` event; the claim's expiry is the dispatcher's to keep).
        False when the task is not running (or runs another run than `run`)."""

        def change(tx: Transaction) -> bool:
            row = tx.find(task)
            if row is None or row.status != S.RUNNING or (run is not None and row.current_run_id != run):
                return False
            tx.conn.execute("UPDATE tasks SET last_heartbeat_at = ? WHERE id = ?", (tx.now, task))
            current = RunId(row.current_run_id) if row.current_run_id is not None else None
            if current is not None:
                tx.conn.execute("UPDATE task_runs SET last_heartbeat_at = ? WHERE id = ?", (tx.now, current))
            tx.event(task, "heartbeat", {"note": note} if note else None, current)
            return True

        return write(self.db, now, change)

    def promote(self, task: TaskId, actor: str, reason: str | None, now: EpochSeconds, *, dry_run: bool) -> str | None:
        """A person's promotion of a `todo` or `blocked` task to `ready`; None when done (or, dry, when it
        would be), else why not (`main`'s `promote_task` words). Open parents refuse it: the claim re-checks
        them, so a forced promotion would only report a success the first claim reverts."""

        def change(tx: Transaction) -> str | None:
            row = tx.find(task)
            if row is None:
                return f"task {task} not found"
            if row.status not in (S.TODO, S.BLOCKED):
                return f"task {task} is {row.status!r}; promote only applies to 'todo' or 'blocked'"
            waiting = tx.open_parents(task)
            if waiting:
                return (
                    f"unsatisfied parent dependencies: {', '.join(waiting)} (the ready -> running claim re-checks"
                    f" parents, so promotion cannot bypass them; complete the parents or drop the link with"
                    f" `hermes kanban unlink <parent_id> {task}`)"
                )
            if dry_run:
                return None
            tx.move(task, Move.MANUAL, target=S.READY)
            tx.event(task, "promoted_manual", {"actor": actor, "reason": reason})
            return None

        return write(self.db, now, change)

    def move_card(self, task: TaskId, target: TaskStatus, now: EpochSeconds) -> None:
        """A card dragged to `target` (the RPC's `kanban.move`): `main`'s manual matrix decides what may be
        asked (`NotAllowed`), then the verb behind the target applies its own gates: `done` only as `kanban
        complete` would let it, `blocked` as `kanban block`, `archived` as `kanban archive`; `todo`/`ready`
        are decided by the parents. `UnknownTask` for a missing card, `MoveRefused` for a gate."""
        found = self.db.read(lambda conn: Transaction(conn, int(now)).find(task))
        if found is None:
            raise UnknownTask(f"no such task: {task}")
        if found.status != target and (found.status not in MANUAL or not can_move(S(found.status), target)):
            raise NotAllowed(f"cannot move {task} from {found.status} to {target}")
        match target:
            case S.DONE:
                verdict = self.complete_by_hand(task, now)
                if verdict is not Verdict.DONE:
                    raise MoveRefused(f"cannot complete {task}: {verdict.value.replace('_', ' ')}")
            case S.BLOCKED:
                if not self.block_by_hand(task, None, None, now):
                    raise MoveRefused(f"cannot block {task}")
            case S.ARCHIVED:
                self.archive(task, now)
            case S.TRIAGE | S.TODO | S.READY | S.RUNNING | S.REVIEW | S.SCHEDULED:
                self.move_by_hand(task, target, now)
            case _:
                assert_never(target)


def _insert(
    tx: Transaction, columns: dict[str, object], parents: tuple[TaskId, ...], start: Start, ids: Callable[[], TaskId]
) -> TaskId:
    found = {parent: tx.find(parent) for parent in parents}
    missing = [parent for parent, row in found.items() if row is None]
    if missing:
        raise UnknownTask(f"unknown parent task(s): {', '.join(missing)}")
    tenant = columns["tenant"]
    for row in found.values():
        tenant = tenant or (row.tenant if row is not None else None)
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
    task = _fresh_id(tx, ids)
    row = {**columns, "id": task, "status": status, "tenant": tenant, "created_at": tx.now}
    names = ", ".join(row)
    tx.conn.execute(f"INSERT INTO tasks ({names}) VALUES ({marks(row)})", tuple(row.values()))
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
            "creator_task_id": None,
            "tenant": tenant,
            "workspace_kind": columns["workspace_kind"],
            "workspace_path": columns["workspace_path"],
            "branch_name": columns["branch_name"],
            "project_id": None,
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
    return task


def _backfill(tx: Transaction, task: TaskId, change_to: Backfill) -> None:
    """A done task's late result: the newest completed run carries the handoff (one is made if none)."""
    handoff = change_to.summary if change_to.summary is not None else change_to.result
    found = tx.conn.execute(
        "SELECT id FROM task_runs WHERE task_id = ? AND outcome = 'completed'"
        " ORDER BY COALESCE(ended_at, started_at, 0) DESC, id DESC LIMIT 1",
        (task,),
    ).fetchone()
    if found is None:
        run = synthesize_run(tx, task, "completed", handoff, change_to.metadata)
    else:
        run = RunId(int(found[0]))
        tx.conn.execute("UPDATE task_runs SET summary = ? WHERE id = ?", (handoff, run))
        if change_to.metadata is not None:
            text = json.dumps(change_to.metadata, ensure_ascii=False)
            tx.conn.execute("UPDATE task_runs SET metadata = ? WHERE id = ?", (text, run))
    fields: list[object] = ["result", "summary"] + (["metadata"] if change_to.metadata is not None else [])
    payload: dict[str, object] = {
        "fields": fields,
        "result_len": len(change_to.result),
        "summary": first_line(handoff, 400) or None,
    }
    tx.event(task, "edited", payload, run)


def _fresh_id(tx: Transaction, ids: Callable[[], TaskId]) -> TaskId:
    """A task id no row holds, drawn inside the create's transaction so no other writer can take it
    between the check and the insert (the kernel review's ask; `main` lets the INSERT fail)."""
    for _ in range(_ID_DRAWS):
        task = ids()
        if tx.conn.execute("SELECT 1 FROM tasks WHERE id = ?", (task,)).fetchone() is None:
            return task
    raise KanbanRefused(f"no free task id after {_ID_DRAWS} draws")


# --- notification subscriptions (`kanban notify-*`, the gateway's `/kanban subscribe`) --------------

DELIVERY_MODES: Final = ("notify", "notify+wake", "wake")
NOBODY: Final = Recipient()


@dataclass(frozen=True, slots=True)
class Chat:
    """Where a subscription delivers: a platform's chat and thread ("" = the chat's root lane)."""

    platform: str
    chat_id: str
    thread_id: str = ""


def _anchors(metadata: dict[str, Scalar]) -> str | None:
    return json.dumps(metadata, sort_keys=True, separators=(",", ":")) if metadata else None


def subscribe(
    db: Database,
    task: TaskId,
    chat: Chat,
    now: EpochSeconds,
    *,
    recipient: Recipient = NOBODY,
    chat_type: str | None = None,
    notifier_profile: str | None = None,
    mode: str | None = None,
    metadata: dict[str, Scalar] | None = None,
) -> None:
    """Subscribe `chat` to the task's terminal events (idempotent on task and chat). A new subscription starts
    caught up (its cursor at the task's newest event: history is never replayed) and in `mode`, else `notify`
    (`notify+wake` for the stateless `api_server`, whose wake is its delivery). On an existing one, `chat_type`,
    a valid `mode` and the routing anchors are last-write-wins (anchors merged into the stored ones); the
    recipient ids and the owning profile only fill a gap. `main`'s `add_notify_sub`."""
    valid = mode if mode in DELIVERY_MODES else None
    key = (task, chat.platform, chat.chat_id, chat.thread_id)
    where = " WHERE task_id = ? AND platform = ? AND chat_id = ? AND thread_id = ?"

    def change(tx: Transaction) -> None:
        found = tx.conn.execute("SELECT delivery_metadata FROM kanban_notify_subs" + where, key).fetchone()
        merged = {**(delivery_metadata(found[0]) if found else {}), **(metadata or {})}
        if chat_type:
            merged["chat_type"] = chat_type  # a caller really named one (the column defaults to `dm`)
        anchors = _anchors(merged)
        tx.conn.execute(
            "INSERT OR IGNORE INTO kanban_notify_subs (task_id, platform, chat_id, thread_id, user_id, user_id_alt,"
            " chat_type, notifier_profile, delivery_mode, delivery_metadata, created_at, last_event_id)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?,"
            " COALESCE((SELECT MAX(id) FROM task_events WHERE task_id = ?), 0))",
            (
                *key,
                recipient.user_id,
                recipient.user_id_alt,
                chat_type or "dm",
                notifier_profile,
                valid or ("notify+wake" if chat.platform == "api_server" else "notify"),
                anchors,
                tx.now,
                task,
            ),
        )
        for column, value, fill_only in (
            ("chat_type", chat_type, False),
            ("user_id", recipient.user_id, True),
            ("user_id_alt", recipient.user_id_alt, True),
            ("notifier_profile", notifier_profile, True),
            ("delivery_mode", valid, False),
            ("delivery_metadata", anchors, False),
        ):
            if value:
                gap = f" AND ({column} IS NULL OR {column} = '')" if fill_only else ""
                tx.conn.execute(f"UPDATE kanban_notify_subs SET {column} = ?" + where + gap, (value, *key))

    write(db, now, change)


def unsubscribe(db: Database, task: TaskId, chat: Chat, now: EpochSeconds) -> bool:
    """Remove the subscription; False when there was none."""

    def change(tx: Transaction) -> bool:
        return (
            tx.conn.execute(
                "DELETE FROM kanban_notify_subs WHERE task_id = ? AND platform = ? AND chat_id = ? AND thread_id = ?",
                (task, chat.platform, chat.chat_id, chat.thread_id),
            ).rowcount
            > 0
        )

    return write(db, now, change)


# --- the review lifecycle (`kanban request-review`, `request-changes`, `reopen-review`) -----------------


class ReviewRefused(KanbanRefused):
    """A review handoff the board refused; the message is `main`'s reason."""


def redact_review(value: object) -> object:
    """Secrets masked in every string of a durable review handoff (summary, reason, metadata leaves)."""
    from hermes.core.redact import Mode, Redactor

    if isinstance(value, str):
        return str(Redactor().redact(value, Mode(force=True)))
    if isinstance(value, dict):
        return {key: redact_review(item) for key, item in value.items()}
    if isinstance(value, list | tuple):
        return [redact_review(item) for item in value]
    return value


def _profile(name: str | None) -> str | None:
    """A profile name as rows store it (`default` case-blind, else lowercase)."""
    if name is None:
        return None
    if not name.strip():
        raise KanbanRefused("profile name cannot be empty")
    return "default" if name.strip().casefold() == "default" else name.strip().lower()


def _latest_payload(tx: Transaction, task: TaskId, kind: str, run: int | None = None) -> dict[str, object] | None:
    """The payload of the task's newest `kind` event (of one run when given); None when there is none."""
    scope, args = (" AND run_id = ?", (task, kind, run)) if run is not None else ("", (task, kind))
    row = tx.conn.execute(
        f"SELECT payload FROM task_events WHERE task_id = ? AND kind = ?{scope} ORDER BY id DESC LIMIT 1", args
    ).fetchone()
    return None if row is None else payload_of(row[0])


def _named(value: object) -> str | None:
    return value if isinstance(value, str) and value.strip() else None


def _prior_reviewer(tx: Transaction, task: TaskId) -> str | None:
    """The reviewer who last asked for changes (a re-review goes back to them); None on a first review."""
    run = tx.conn.execute(
        "SELECT id FROM task_runs WHERE task_id = ? AND outcome = 'changes_requested' ORDER BY id DESC LIMIT 1",
        (task,),
    ).fetchone()
    if run is None:
        return None
    reviewer = _named((_latest_payload(tx, task, "changes_requested", int(run[0])) or {}).get("reviewer"))
    if reviewer is None:
        raise ReviewRefused(
            "re-review has no durable reviewer provenance (the latest changes_requested event is missing or"
            " malformed); pass reviewer= explicitly"
        )
    return reviewer


def _ended_or_synthesized(
    tx: Transaction, task: TaskId, outcome: str, status: str, summary: str | None, metadata: object, profile: str | None
) -> RunId | None:
    """End the open run; a never-claimed task's handoff gets a zero-length closed run naming `profile`."""
    run = tx.end_run(task, outcome, status=status, summary=summary, metadata=metadata)
    if run is not None or not (summary or metadata):
        return run
    row = tx.task(task)
    cursor = tx.conn.execute(
        "INSERT INTO task_runs (task_id, profile, step_key, status, outcome, summary, error, metadata, started_at,"
        " ended_at) VALUES (?, ?, ?, ?, ?, ?, NULL, ?, ?, ?)",
        (
            task,
            profile,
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


def request_review(
    db: Database,
    task: TaskId,
    now: EpochSeconds,
    *,
    summary: str | None = None,
    metadata: dict[str, object] | None = None,
    reviewer: str | None = None,
    run: RunId | None = None,
    force: bool = False,
    worker_alive: Callable[[int, str | None], bool] = lambda pid, fingerprint: False,
) -> None:
    """`running`/`ready` -> `review`: the implementation is done and waits for a reviewer (not a block: the
    block recurrence and failure counts are untouched). The task is reassigned to `reviewer` (on a re-review,
    by default the one who asked for changes); the implementer (the run's profile, else a non-reviewer
    assignee) is recorded on the `review_requested` event so requested changes route back. A live worker's
    claim is only ended by its own run (`run`) or with `force`. Raises `ReviewRefused` with `main`'s reason."""
    said_summary = redact_review(summary)
    handoff = said_summary if isinstance(said_summary, str) else None
    cleaned = redact_review(metadata) if metadata else None
    extra = cleaned if isinstance(cleaned, dict) else None

    def change(tx: Transaction) -> None:
        if tx.open_parents(task):
            raise ReviewRefused("parent dependencies are not satisfied")
        row = tx.find(task)
        if row is None:
            raise ReviewRefused("task not found")
        live = row.status == S.RUNNING and row.claim_lock is not None and bool(row.worker_pid)
        if run is None and not force and live and worker_alive(row.worker_pid or 0, tx.fingerprint(task)):
            raise ReviewRefused(
                "task is running under a live claim; pass expected_run_id (worker ownership) or force=True (explicit"
                " operator override) instead of clearing the live run's claim"
            )
        who = _profile(reviewer if reviewer is not None else _prior_reviewer(tx, task))
        implementer = None
        if row.current_run_id is not None:
            found = tx.conn.execute("SELECT profile FROM task_runs WHERE id = ?", (row.current_run_id,)).fetchone()
            implementer = None if found is None or found[0] is None else str(found[0])
        if implementer is None and row.assignee != who:
            implementer = row.assignee
        if row.status not in (S.RUNNING, S.READY) or (run is not None and row.current_run_id != run):
            raise ReviewRefused("task is not in running/ready (or expected_run_id did not match the current run)")
        tx.move(
            task,
            Move.MANUAL,
            target=S.REVIEW,
            sets=", claim_lock = NULL, claim_expires = NULL, worker_pid = NULL"
            + (", assignee = ?" if who is not None else ""),
            args=(who,) if who is not None else (),
        )
        ended = _ended_or_synthesized(tx, task, "review_requested", "review", handoff, extra, implementer)
        payload: dict[str, object] = {
            "summary": first_line(handoff, 400) or None,
            "implementer": implementer,
            "reviewer": who,
        }
        artifacts = extra.get("artifacts") if extra else None
        if isinstance(artifacts, list):
            listed = [a.strip() for a in artifacts if isinstance(a, str) and a.strip()]
            if listed:
                payload["artifacts"] = listed
        tx.event(task, "review_requested", payload, ended)

    write(db, now, change)


def request_changes(db: Database, task: TaskId, reason: str, now: EpochSeconds, *, run: RunId | None = None) -> str:
    """The reviewer's verdict on the review run it holds (claimed from `review`): the run ends
    `changes_requested` and the task goes back to its implementer (from the `review_requested` event),
    `ready` or `todo` by its parents. The failure streak stays (a review is no proof the trouble cleared).
    Returns the implementer; raises `ReviewRefused` with `main`'s reason."""
    said = redact_review(reason or "")
    text = said.strip() if isinstance(said, str) else ""
    if not text:
        raise ReviewRefused("reason is required")

    def change(tx: Transaction) -> str:
        row = tx.find(task)
        if row is None:
            raise ReviewRefused("task not found")
        if row.status != S.RUNNING or row.current_run_id is None:
            raise ReviewRefused("task is not in an active review run")
        if run is not None and row.current_run_id != run:
            raise ReviewRefused("run_id mismatch")
        if not claimed_from_review(tx, task):
            raise ReviewRefused("active run was not claimed from review")
        handoff = _latest_payload(tx, task, "review_requested")
        if handoff is None:
            raise ReviewRefused("no prior review_requested event")
        implementer = _named(handoff.get("implementer"))
        if implementer is None:
            raise ReviewRefused("review handoff has no valid implementer provenance")
        reviewer = _profile(_named(row.assignee))
        to = landing(not tx.open_parents(task))
        tx.move(
            task,
            Move.MANUAL,
            target=to,
            sets=", assignee = ?, claim_lock = NULL, claim_expires = NULL, worker_pid = NULL, worker_started_at = NULL",
            args=(implementer,),
        )
        ended = tx.end_run(task, "changes_requested", status=to, summary=text)
        payload: dict[str, object] = {"reason": text, "implementer": implementer, "reviewer": reviewer, "status": to}
        tx.event(task, "changes_requested", payload, ended)
        return implementer

    return write(db, now, change)


def reopen_review(db: Database, task: TaskId, now: EpochSeconds) -> bool:
    """`review` -> `ready`/`todo` (by its parents) so the implementer runs again on the new comments; the
    implementer recorded on the `review_requested` event gets the task back. False when it is not in review.
    The failure streak and block counts stay (only a completion clears them, `main` #35072)."""

    def change(tx: Transaction) -> bool:
        row = tx.find(task)
        if row is None or row.status != S.REVIEW:
            return False
        close_dangling(tx, task, "invariant recovery on review reopen")
        to = landing(not tx.open_parents(task))
        implementer = _named((_latest_payload(tx, task, "review_requested") or {}).get("implementer"))
        tx.move(
            task,
            Move.MANUAL,
            target=to,
            sets=", current_run_id = NULL, claim_lock = NULL, claim_expires = NULL, worker_pid = NULL,"
            " worker_started_at = NULL" + (", assignee = ?" if implementer else ""),
            args=(implementer,) if implementer else (),
        )
        payload: dict[str, object] = {"status": to}
        if implementer:
            payload["implementer"] = implementer
        tx.event(task, "review_reopened", None if payload == {"status": S.READY} else payload)
        return True

    return write(db, now, change)


# --- attachments (`kanban attach`, `attach-rm`; the blob is the caller's file) -----------------------


def add_attachment(
    db: Database,
    task: TaskId,
    now: EpochSeconds,
    *,
    name: str,
    blob: Path,
    length: ByteCount,
    content_type: str | None = None,
    uploaded_by: str | None = None,
) -> int:
    """Record a blob the caller already wrote under the task's attachments directory (+ an `attached` event);
    an unknown task is refused (`UnknownTask`), so the caller removes its blob. Returns the attachment's id."""
    if not name.strip():
        raise KanbanRefused("attachment filename is required")
    if not str(blob).strip():
        raise KanbanRefused("attachment stored_path is required")

    def change(tx: Transaction) -> int:
        tx.task(task)
        cursor = tx.conn.execute(
            "INSERT INTO task_attachments (task_id, filename, stored_path, content_type, size, uploaded_by, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)",
            (task, name.strip(), str(blob), content_type, int(length), uploaded_by, tx.now),
        )
        tx.event(task, "attached", {"filename": name.strip(), "size": int(length), "by": uploaded_by})
        return int(cursor.lastrowid or 0)

    return write(db, now, change)


@dataclass(frozen=True, slots=True)
class Detached:
    """An attachment row removed; `shared`: another row still names its blob (keep the file)."""

    attachment: Attachment
    shared: bool


def remove_attachment(db: Database, ident: int, now: EpochSeconds) -> Detached | None:
    """Delete the row (the source of truth) with an `attachment_removed` event; None when no row matched.
    Removing the blob is the caller's (best effort, and only when no other row names it)."""

    def change(tx: Transaction) -> Detached | None:
        row = tx.conn.execute(
            "SELECT id, task_id, filename, stored_path, content_type, size, uploaded_by, created_at"
            " FROM task_attachments WHERE id = ?",
            (ident,),
        ).fetchone()
        if row is None:
            return None
        found = attachment_of(tuple(row))
        tx.conn.execute("DELETE FROM task_attachments WHERE id = ?", (ident,))
        shared = (
            tx.conn.execute(
                "SELECT 1 FROM task_attachments WHERE stored_path = ? LIMIT 1", (found.stored_path,)
            ).fetchone()
            is not None
        )
        tx.event(found.task_id, "attachment_removed", {"filename": found.filename})
        return Detached(found, shared)

    return write(db, now, change)


# --- upkeep (`kanban gc`, `kanban repair`) -----------------------------------------------------------


def prune_events(db: Database, cutoff: EpochSeconds, now: EpochSeconds) -> int:
    """Delete events older than `cutoff` of tasks that are done or archived (a `decomposed` event stays: it is
    the identity of a decomposition while its task exists). Returns how many went."""

    def change(tx: Transaction) -> int:
        return tx.conn.execute(
            "DELETE FROM task_events WHERE created_at < ? AND kind != 'decomposed' AND task_id IN"
            " (SELECT id FROM tasks WHERE status IN ('done', 'archived'))",
            (int(cutoff),),
        ).rowcount

    return write(db, now, change)


def note_cleanup_deferred(db: Database, task: TaskId, workspace: Path, reason: str, now: EpochSeconds) -> None:
    """Record that a workspace was kept because another live task may still use it (`shared`) or that could
    not be told (`unknown`)."""
    payload: dict[str, object] = {"path": str(workspace), "reason": reason}
    write(db, now, lambda tx: tx.event(task, "workspace_cleanup_deferred_shared", payload))


@dataclass(frozen=True, slots=True)
class Missing:
    """No database file (or an empty one): nothing to check."""


@dataclass(frozen=True, slots=True)
class Healthy:
    messages: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class Repaired:
    """Only indexes were damaged; the file was copied aside first, then they were rebuilt."""

    messages: tuple[str, ...]
    after: tuple[str, ...]
    reindexed: tuple[str, ...]
    backup: Path | None


@dataclass(frozen=True, slots=True)
class Corrupt:
    """Damage that a rebuild of indexes does not cover (or a rebuild that did not clear it): left as it is."""

    messages: tuple[str, ...]
    after: tuple[str, ...]
    reindexed: tuple[str, ...]
    backup: Path | None


type Checked = Missing | Healthy | Repaired | Corrupt
_INDEX_DAMAGE: Final = (
    re.compile(r"^wrong # of entries in index (?P<index>.+)$"),
    re.compile(r"^row \d+ missing from index (?P<index>.+)$"),
)


def _integrity(path: Path) -> list[str]:
    conn = sqlite3.connect(path, timeout=BUSY_MS / 1000)
    try:
        return [str(r[0]) for r in conn.execute("PRAGMA integrity_check").fetchall() if r and r[0] is not None]
    finally:
        conn.close()


def _clean(messages: Sequence[str]) -> bool:
    return len(messages) == 1 and messages[0].strip().lower() == "ok"


def _damaged_indexes(messages: Sequence[str]) -> list[str]:
    """The indexes named when every message is index damage only; [] when any is something else."""
    names: list[str] = []
    for message in (m.strip() for m in messages if m.strip()):
        match = next((m for p in _INDEX_DAMAGE if (m := p.match(message))), None)
        if match is None:
            return []
        if match["index"].strip() not in names:
            names.append(match["index"].strip())
    return names


def quarantine(path: Path) -> Path | None:
    """Copy the file (and its WAL/SHM) aside as `<name>.corrupt.<sha256[:16]>.bak`, beside it; the same bytes
    reuse one copy. None when the copy failed."""
    digest = hashlib.sha256()
    try:
        with path.open("rb") as handle:
            for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                digest.update(chunk)
    except OSError:
        return None
    copy = path.with_name(f"{path.name}.corrupt.{digest.hexdigest()[:16]}.bak")
    try:
        if not copy.exists():
            shutil.copy2(path, copy)
        for suffix in ("-wal", "-shm"):
            side, kept = path.with_name(path.name + suffix), copy.with_name(copy.name + suffix)
            if side.exists() and not kept.exists():
                shutil.copy2(side, kept)
    except OSError:
        return None
    return copy


def check_board_file(path: Path) -> Checked:
    """`PRAGMA integrity_check` on a board's file and the one repair that is safe: when every error is an
    index's, copy the file aside and `REINDEX` those indexes (tables are intact; an index rebuilds from them).
    Anything else is reported and left untouched. A locked file raises `sqlite3.OperationalError` (busy is
    not damage, and a busy healthy file must never be quarantined)."""
    try:
        if not path.exists() or path.stat().st_size == 0:
            return Missing()
    except OSError:
        return Missing()
    try:
        messages = _integrity(path)
    except sqlite3.OperationalError:
        raise
    except sqlite3.DatabaseError as error:
        return Corrupt((f"sqlite refused to open file: {error}",), (), (), quarantine(path))
    if _clean(messages):
        return Healthy(tuple(messages))
    backup = quarantine(path)
    names = _damaged_indexes(messages)
    if not names:
        return Corrupt(tuple(messages), (), (), backup)
    conn = sqlite3.connect(path, timeout=BUSY_MS / 1000)
    try:
        try:
            for name in names:
                conn.execute(f'REINDEX "{name.replace(chr(34), chr(34) * 2)}"')
        except sqlite3.Error:
            conn.execute("REINDEX")  # an internal index's name does not take a REINDEX of its own
        after = [str(r[0]) for r in conn.execute("PRAGMA integrity_check").fetchall()]
    except sqlite3.Error as error:
        after = [f"REINDEX failed: {error}"]
    finally:
        conn.close()
    if _clean(after):
        return Repaired(tuple(messages), tuple(after), tuple(names), backup)
    return Corrupt(tuple(messages), tuple(after), tuple(names), backup)


# --- moving a board between machines (`kanban boards export|import`) ------------------------------------

COUNTED: Final = ("tasks", "task_links", "task_comments", "task_events", "task_runs", "task_attachments")
_DISPATCHABLE: Final = ("ready", "running", "todo", "scheduled")


def snapshot(source: Path, target: Path) -> None:
    """A consistent copy of a live board's file (SQLite's online backup: a file copy would miss pages still in
    the WAL and could tear under a writer)."""
    src, dst = sqlite3.connect(source, timeout=BUSY_MS / 1000), sqlite3.connect(target)
    try:
        src.backup(dst)
    finally:
        dst.close()
        src.close()


def _scrub(conn: sqlite3.Connection, now: int) -> None:
    """Strip what belongs to the exporting machine: chat subscriptions (they would push events into a
    stranger's chat), claims, pids, heartbeats, sessions, the project link, failure streaks. A task caught
    mid-run runs nowhere the importer can see: back to `ready`, its run released. This is a copy that no
    dispatcher sees, so its statuses are rewritten directly rather than moved."""
    conn.execute("DELETE FROM kanban_notify_subs")
    conn.execute(
        "UPDATE tasks SET claim_lock = NULL, claim_expires = NULL, worker_pid = NULL, current_run_id = NULL,"
        " last_heartbeat_at = NULL, session_id = NULL, project_id = NULL, consecutive_failures = 0,"
        " last_failure_error = NULL"
    )
    conn.execute("UPDATE tasks SET status = 'ready' WHERE status = 'running'")
    conn.execute(
        "UPDATE task_runs SET status = 'released', outcome = COALESCE(outcome, 'reclaimed'),"
        " ended_at = COALESCE(ended_at, ?), last_heartbeat_at = NULL WHERE status = 'running'",
        (now,),
    )
    conn.execute("UPDATE task_runs SET claim_lock = NULL, worker_pid = NULL")


def _counts(conn: sqlite3.Connection) -> dict[str, int]:
    return {table: int(conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]) for table in COUNTED}


def scrub_export(path: Path, now: EpochSeconds) -> dict[str, int]:
    """Scrub a board snapshot for export (`_scrub`); returns its row counts by table (`COUNTED` order)."""
    conn = sqlite3.connect(path)
    try:
        _scrub(conn, int(now))
        conn.commit()
        return _counts(conn)
    finally:
        conn.close()


@dataclass(frozen=True, slots=True)
class Adopted:
    """An imported board made this machine's: counts by table, attachments re-pointed, tasks parked."""

    counts: dict[str, int]
    attachments: int
    parked: int
    warnings: tuple[str, ...]


def adopt_import(path: Path, slug: str, attachments: Path, now: EpochSeconds, staged: Path | None = None) -> Adopted:
    """Make an imported board file (already upgraded to this schema, not yet in place: nothing else reads it)
    this machine's. Scrubbed again (an archive is untrusted); attachment rows re-pointed under `attachments`
    (the board's own tree; `staged`: where the archive's files are until they are moved there) or dropped when
    their file did not travel;
    workspace paths cleared, and a `dir`/`worktree` task the dispatcher could pick up parked in `triage`
    (its directory was on the other machine); an `imported` event on every task."""
    conn = sqlite3.connect(path)
    try:
        _scrub(conn, int(now))
        rehomed = dropped = 0
        for ident, task, stored in conn.execute("SELECT id, task_id, stored_path FROM task_attachments").fetchall():
            landed = attachments / str(task) / Path(str(stored)).name
            if ((staged or attachments) / str(task) / landed.name).is_file():
                conn.execute("UPDATE task_attachments SET stored_path = ? WHERE id = ?", (str(landed), ident))
                rehomed += 1
            else:
                conn.execute("DELETE FROM task_attachments WHERE id = ?", (ident,))
                dropped += 1
        warnings = [f"{dropped} attachment record(s) dropped — the files were not in the archive"] if dropped else []
        parked = [
            str(r[0])
            for r in conn.execute(
                "SELECT id FROM tasks WHERE workspace_kind IN ('dir', 'worktree')"
                f" AND status IN ({','.join('?' for _ in _DISPATCHABLE)})",
                _DISPATCHABLE,
            ).fetchall()
        ]
        conn.execute("UPDATE tasks SET workspace_path = NULL, branch_name = NULL")
        if parked:
            conn.execute(f"UPDATE tasks SET status = 'triage' WHERE id IN ({','.join('?' for _ in parked)})", parked)
            warnings.append(
                f"{len(parked)} task(s) moved to triage — their workspace was a directory or git worktree on the"
                " exporting machine and needs to be pointed somewhere on this one"
            )
        for (task,) in conn.execute("SELECT id FROM tasks").fetchall():
            conn.execute(
                "INSERT INTO task_events (task_id, run_id, kind, payload, created_at)"
                " VALUES (?, NULL, 'imported', ?, ?)",
                (task, json.dumps({"board": slug, "parked": task in parked}, ensure_ascii=False), int(now)),
            )
        conn.commit()
        return Adopted(_counts(conn), rehomed, len(parked), tuple(warnings))
    finally:
        conn.close()


# --- a swarm: parallel workers -> verifier -> synthesizer, in one transaction (`kanban swarm`) ------------

BLACKBOARD: Final = "[swarm:blackboard] "


@dataclass(frozen=True, slots=True)
class SwarmWorker:
    """One parallel worker card: its profile, title (also its brief) and the skills it loads."""

    profile: str
    title: str
    skills: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class Swarm:
    root: TaskId
    workers: tuple[TaskId, ...]
    verifier: TaskId
    synthesizer: TaskId


def _plain(
    title: str, body: str, assignee: str | None, created_by: str, tenant: str | None, priority: int
) -> dict[str, object]:
    """The columns of a plain new task (scratch workspace, no pins), as `create` writes them."""
    return {
        "title": title.strip(),
        "body": body,
        "assignee": _profile(assignee),
        "priority": priority,
        "created_by": created_by,
        "workspace_kind": "scratch",
        "workspace_path": None,
        "branch_name": None,
        "tenant": tenant,
        "idempotency_key": None,
        "max_runtime_seconds": None,
        "skills": None,
        "max_retries": None,
        "model_override": None,
        "provider_override": None,
        "goal_mode": 0,
        "goal_max_turns": None,
        "session_id": None,
        "completion_contract": "local-only",
    }


def _blackboard(tx: Transaction, root: TaskId) -> dict[str, object]:
    """The root's structured comments merged by key, newest winning."""
    merged: dict[str, object] = {}
    rows = tx.conn.execute(
        "SELECT body FROM task_comments WHERE task_id = ? ORDER BY created_at, id", (root,)
    ).fetchall()
    for (body,) in rows:
        text = str(body or "")
        if text.startswith(BLACKBOARD):
            found = payload_of(text[len(BLACKBOARD) :])
            if isinstance(found.get("key"), str) and found["key"]:
                merged[str(found["key"])] = found.get("value")
    return merged


def _known_swarm(tx: Transaction, root: TaskId) -> Swarm | None:
    """The topology an existing root recorded (an idempotent repeat returns it rather than a second graph)."""
    topology = _blackboard(tx, root).get("topology")
    if not isinstance(topology, dict):
        return None
    workers = (
        [str(w) for w in topology.get("worker_ids") or [] if w] if isinstance(topology.get("worker_ids"), list) else []
    )
    verifier, synthesizer = topology.get("verifier_id"), topology.get("synthesizer_id")
    if not (workers and verifier and synthesizer):
        return None
    return Swarm(root, tuple(TaskId(w) for w in workers), TaskId(str(verifier)), TaskId(str(synthesizer)))


def _required(value: str | None, name: str) -> str:
    if not (value or "").strip():
        raise KanbanRefused(f"{name} is required")
    return (value or "").strip()


def create_swarm(
    db: Database,
    now: EpochSeconds,
    *,
    goal: str,
    workers: Sequence[SwarmWorker],
    verifier: str,
    synthesizer: str,
    created_by: str,
    tenant: str | None = None,
    priority: int = 0,
    idempotency_key: str | None = None,
    ids: Callable[[], TaskId] = new_task_id,
) -> Swarm:
    """A swarm as one graph written in one transaction, so a dispatcher never sees half of it: a planning root
    (completed at once: it stays the shared blackboard and audit anchor), the parallel workers under it (ready),
    a verifier waiting on every worker and a synthesizer waiting on the verifier. The topology is recorded on
    the root as a blackboard comment; a repeat with the same `idempotency_key` returns the recorded graph."""
    goal = _required(goal, "goal")
    verifier, synthesizer = _required(verifier, "verifier_assignee"), _required(synthesizer, "synthesizer_assignee")
    if not workers:
        raise KanbanRefused("at least one worker is required")
    for number, spec in enumerate(workers, start=1):
        _required(spec.profile, f"workers[{number}].profile")
        _required(spec.title, f"workers[{number}].title")

    def change(tx: Transaction) -> Swarm:
        root_columns = _plain(
            f"Swarm: {goal.splitlines()[0][:80]}",
            "Kanban Swarm v1 planning/root card. This card is completed immediately so parallel workers can start"
            f" while it remains the shared blackboard and audit anchor.\n\nGoal:\n{goal}",
            created_by,
            created_by,
            tenant,
            priority,
        )
        found = None
        if idempotency_key:
            found = tx.conn.execute(
                "SELECT id FROM tasks WHERE idempotency_key = ? AND status != 'archived' ORDER BY created_at DESC"
                " LIMIT 1",
                (idempotency_key,),
            ).fetchone()
        root = (
            TaskId(str(found[0]))
            if found
            else _insert(tx, {**root_columns, "idempotency_key": idempotency_key}, (), Start.BLOCKED, ids)
        )
        known = _known_swarm(tx, root)
        if known is not None:
            return known
        context = (
            f"\n\n## Swarm protocol\n- Swarm root / shared blackboard: `{root}`.\n- Read sibling/parent handoffs"
            " from Kanban context before working.\n- Put machine-readable facts in completion metadata.\n- Put"
            f" cross-worker notes on the root task using structured comments.\n- Goal: {goal}\n"
        )
        made = [
            _insert(
                tx,
                {
                    **_plain(w.title, w.title + context, w.profile, created_by, tenant, priority),
                    "skills": json.dumps(list(w.skills)) if w.skills else None,
                },
                (root,),
                Start.LAND,
                ids,
            )
            for w in workers
        ]
        gate = (
            "Review every worker handoff and blackboard update. Gate the swarm: complete only with metadata"
            ' {"gate": "pass"} when evidence is sufficient; otherwise block with exact missing work.'
        )
        check = _insert(
            tx,
            {
                **_plain("Verify swarm outputs", gate + context, verifier, created_by, tenant, priority),
                "skills": json.dumps(["requesting-code-review"]),
            },
            tuple(made),
            Start.LAND,
            ids,
        )
        brief = (
            "Synthesize the verified worker outputs into the final deliverable. Do not start until the verifier has"
            " passed the gate."
        )
        final = _insert(
            tx,
            {
                **_plain("Synthesize swarm outputs", brief + context, synthesizer, created_by, tenant, priority),
                "skills": json.dumps(["humanizer"]),
            },
            (check,),
            Start.LAND,
            ids,
        )
        swarm = Swarm(root, tuple(made), check, final)
        topology = {"root_id": root, "worker_ids": list(made), "verifier_id": check, "synthesizer_id": final}
        body = BLACKBOARD + json.dumps(
            {"key": "topology", "value": {**topology, "goal": goal}}, ensure_ascii=False, sort_keys=True
        )
        tx.conn.execute(
            "INSERT INTO task_comments (task_id, author, body, created_at) VALUES (?, ?, ?, ?)",
            (root, created_by.strip(), body.strip(), tx.now),
        )
        tx.event(root, "commented", {"author": created_by, "len": len(body)})
        if tx.status(root) == S.BLOCKED:
            _open_swarm(tx, swarm, goal)
        return swarm

    return write(db, now, change)


def _open_swarm(tx: Transaction, swarm: Swarm, goal: str) -> None:
    """Complete the planning root and start the workers, in the order they were made."""
    summary = "Swarm topology planned; root remains the shared blackboard."
    tx.move(
        swarm.root,
        Move.APPROVE,
        sets=", completed_at = ?, claim_lock = NULL, claim_expires = NULL, worker_pid = NULL",
        args=(tx.now,),
    )
    metadata: dict[str, object] = {"kind": "kanban_swarm_v1", "goal": goal, "worker_count": len(swarm.workers)}
    run = synthesize_run(tx, swarm.root, "completed", summary, metadata)
    tx.event(swarm.root, "completed", {"result_len": 0, "summary": summary[:400] or None}, run)
    for worker in swarm.workers:
        settle(tx, worker)


__all__ = [
    "BLACKBOARD",
    "BLOCK_KINDS",
    "COUNTED",
    "DELIVERY_MODES",
    "Adopted",
    "Backfill",
    "BoardWriter",
    "Body",
    "Chat",
    "Checked",
    "Corrupt",
    "Detached",
    "Edit",
    "Healthy",
    "Missing",
    "NotAllowed",
    "Priority",
    "Repaired",
    "ReviewRefused",
    "Swarm",
    "SwarmWorker",
    "Title",
    "Verdict",
    "add_attachment",
    "adopt_import",
    "check_board_file",
    "create_swarm",
    "note_cleanup_deferred",
    "prune_events",
    "quarantine",
    "redact_review",
    "remove_attachment",
    "reopen_review",
    "request_changes",
    "request_review",
    "scrub_export",
    "snapshot",
    "subscribe",
    "unsubscribe",
]
