"""A person's writes to a kanban board (the CLI's verbs, the RPC's `kanban.move`, the desktop's drag),
each one `BEGIN IMMEDIATE` transaction on `main`'s schema through `kanban_transaction.write`.

The claim's own lifecycle (claim, heartbeat, a holder's verdict, the dispatcher's renew and sweep) is
`kanban_claims`. Rows, events and payloads are the ones `main` writes (`hermes_cli/kanban_db.py`).
"""

import enum
import json
from collections.abc import Callable, Sequence
from typing import Final, assert_never

from hermes.core.ids import SessionId, TaskId, new_task_id
from hermes.core.units import EpochSeconds, Seconds
from hermes.store.db import Database
from hermes.store.kanban import TaskStatus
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


def _fresh_id(tx: Transaction, ids: Callable[[], TaskId]) -> TaskId:
    """A task id no row holds, drawn inside the create's transaction so no other writer can take it
    between the check and the insert (the kernel review's ask; `main` lets the INSERT fail)."""
    for _ in range(_ID_DRAWS):
        task = ids()
        if tx.conn.execute("SELECT 1 FROM tasks WHERE id = ?", (task,)).fetchone() is None:
            return task
    raise KanbanRefused(f"no free task id after {_ID_DRAWS} draws")


__all__ = [
    "BLOCK_KINDS",
    "BoardWriter",
    "NotAllowed",
    "Verdict",
]
