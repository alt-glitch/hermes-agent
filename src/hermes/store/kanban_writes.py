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

from __future__ import annotations

import json
import secrets
import sqlite3
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field

from hermes.store.db import Database
from hermes.store.kanban import TaskStatus
from hermes.store.kanban_workflow import (
    MANUAL,
    PARENT_DONE,
    ClaimLock,
    Epoch,
    Landing,
    Move,
    RunId,
    TaskId,
    can_move,
    landing,
    rule,
    waiting,
)

S = TaskStatus
DEFAULT_CLAIM_TTL = 15 * 60  # `main`'s DEFAULT_CLAIM_TTL_SECONDS
DEFAULT_FAILURE_LIMIT = 2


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
    expires: Epoch


@dataclass(frozen=True, slots=True)
class NewTask:
    title: str
    body: str | None = None
    assignee: str | None = None
    created_by: str | None = None
    tenant: str | None = None
    priority: int = 0
    parents: tuple[TaskId, ...] = ()
    triage: bool = False
    blocked: bool = False  # `--initial-status blocked`
    idempotency_key: str | None = None
    max_runtime_seconds: int | None = None
    max_retries: int | None = None
    skills: tuple[str, ...] | None = None
    workspace_kind: str = "scratch"
    workspace_path: str | None = None
    branch_name: str | None = None
    model_override: str | None = None
    provider_override: str | None = None
    goal_mode: bool = False
    goal_max_turns: int | None = None
    session_id: str | None = None
    completion_contract: str | None = None


@dataclass(slots=True)
class _Tx:
    """One write transaction: the connection, the time it runs at, and the tasks it changed."""

    conn: sqlite3.Connection
    now: Epoch
    changed: list[TaskId] = field(default_factory=list)

    def row(self, task: TaskId) -> sqlite3.Row:
        cursor = self.conn.cursor()
        cursor.row_factory = sqlite3.Row
        found = cursor.execute("SELECT * FROM tasks WHERE id = ?", (task,)).fetchone()
        if found is None:
            raise UnknownTask(f"unknown task: {task}")
        return found

    def status(self, task: TaskId) -> str:
        return str(self.row(task)["status"])

    def event(self, task: TaskId, kind: str, payload: dict[str, object] | None = None, run: int | None = None) -> None:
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

    def move(self, task: TaskId, move: Move, target: TaskStatus | None = None, sets: str = "", args: tuple = ()) -> str:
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
    ) -> int | None:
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
        return int(run)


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
        for (child,) in tx.conn.execute("SELECT child_id FROM task_links WHERE parent_id = ?", (parent,)).fetchall():
            if child in seen:
                continue
            seen.add(child)
            _settle(tx, TaskId(child), reopened_by=parent)


def _settle(tx: _Tx, task: TaskId, reopened_by: str | None = None) -> None:
    status, open_parents = tx.status(task), tx.open_parents(task)
    if status == S.TODO and not open_parents:
        tx.move(task, Move.PROMOTE)
        tx.event(task, "promoted")
    elif status == S.READY and open_parents:
        tx.move(task, Move.DEMOTE)
        tx.event(
            task,
            "dependency_wait",
            {"reason": "parent_not_done", "demoted": True, "parent": reopened_by or open_parents[0]},
        )


class BoardWriter:
    """The writes of one board. `now` is passed in (a clock the dispatcher and tests control)."""

    def __init__(self, db: Database) -> None:
        self.db = db

    def _write[T](self, now: int, change: Callable[[_Tx], T]) -> T:
        def run(conn: sqlite3.Connection) -> T:
            tx = _Tx(conn, Epoch(now))
            result = change(tx)
            _settle_children(tx, tuple(dict.fromkeys(tx.changed)))
            return result

        return self.db.write(run)

    # --- people -----------------------------------------------------------------------------------

    def create(self, spec: NewTask, now: int) -> TaskId:
        title = spec.title.strip()
        if not title:
            raise KanbanRefused("title is required")

        def change(tx: _Tx) -> TaskId:
            if spec.idempotency_key:
                found = tx.conn.execute(
                    "SELECT id FROM tasks WHERE idempotency_key = ? AND status != 'archived'"
                    " ORDER BY created_at DESC LIMIT 1",
                    (spec.idempotency_key,),
                ).fetchone()
                if found:
                    return TaskId(found[0])
            return _insert(tx, spec, title)

        return self._write(now, change)

    def link(self, parent: TaskId, child: TaskId, now: int) -> bool:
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
            if tx.status(child) == S.RUNNING:
                raise GraphRefused(f"cannot link {parent} -> {child}: child is already running")
            if _reaches(tx.conn, child, parent):
                raise GraphRefused(f"linking {parent} -> {child} would create a cycle")
            tx.conn.execute("INSERT OR IGNORE INTO task_links (parent_id, child_id) VALUES (?, ?)", (parent, child))
            gated = tx.status(child) == S.READY and bool(tx.open_parents(child))
            if gated:
                tx.move(child, Move.DEMOTE)
                tx.event(child, "dependency_wait", {"reason": "parent_not_done", "demoted": True, "parent": parent})
            tx.event(child, "linked", {"parent": parent, "child": child})
            return gated

        return self._write(now, change)

    def unlink(self, parent: TaskId, child: TaskId, now: int) -> bool:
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

    def comment(self, task: TaskId, author: str, body: str, now: int) -> int:
        def change(tx: _Tx) -> int:
            tx.row(task)
            cursor = tx.conn.execute(
                "INSERT INTO task_comments (task_id, author, body, created_at) VALUES (?, ?, ?, ?)",
                (task, author, body, tx.now),
            )
            tx.event(task, "commented", {"author": author, "len": len(body)})
            return int(cursor.lastrowid or 0)

        return self._write(now, change)

    def assign(self, task: TaskId, profile: str | None, now: int) -> None:
        def change(tx: _Tx) -> None:
            if tx.status(task) == S.RUNNING:
                raise MoveRefused(f"cannot reassign {task}: currently running (claim active)")
            tx.conn.execute("UPDATE tasks SET assignee = ? WHERE id = ?", (profile, task))
            tx.event(task, "assigned", {"assignee": profile})

        self._write(now, change)

    def approve(self, task: TaskId, result: str | None, summary: str | None, now: int) -> None:
        """A person completes a task by hand (`kanban complete` without a claim; review approval)."""

        def change(tx: _Tx) -> None:
            if tx.open_parents(task):
                raise MoveRefused(f"cannot complete {task}: a parent is not done")
            tx.move(
                task,
                Move.APPROVE,
                sets=", result = ?, completed_at = ?, claim_lock = NULL, claim_expires = NULL,"
                " worker_pid = NULL, block_kind = NULL, block_recurrences = 0, consecutive_failures = 0",
                args=(result, tx.now),
            )
            run = tx.end_run(task, "completed", status="done", summary=summary if summary is not None else result)
            tx.event(task, "completed", _completed(result, summary), run)

        self._write(now, change)

    def unblock(self, task: TaskId, now: int) -> str:
        def change(tx: _Tx) -> str:
            to = tx.move(
                task, Move.UNBLOCK, sets=", consecutive_failures = 0, block_kind = NULL, block_recurrences = 0"
            )
            tx.event(task, "unblocked", None if to == S.READY else {"status": to})
            return to

        return self._write(now, change)

    def archive(self, task: TaskId, now: int) -> None:
        def change(tx: _Tx) -> None:
            if tx.status(task) == S.RUNNING:
                tx.end_run(task, "reclaimed", error="archived")
            tx.move(task, Move.ARCHIVE, sets=", claim_lock = NULL, claim_expires = NULL, worker_pid = NULL")
            tx.event(task, "archived")

        self._write(now, change)

    def move_by_hand(self, task: TaskId, to: TaskStatus, now: int) -> str:
        """A person's drag or `kanban.move`, as `main`'s matrix allows; a running task's run ends."""

        def change(tx: _Tx) -> str:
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

        return self._write(now, change)

    def reclaim(self, task: TaskId, reason: str | None, now: int) -> str:
        """A person ends the run regardless of expiry; the failure count starts again."""

        def change(tx: _Tx) -> str:
            lock = tx.row(task)["claim_lock"]
            retry = _land(tx, task, Landing.RETRY, None)
            run = tx.end_run(
                task, "reclaimed", error=f"manual_reclaim: {reason}" if reason else f"manual_reclaim lock={lock}"
            )
            to = tx.move(
                task,
                Move.RECLAIM,
                target=S(retry),
                sets=", claim_lock = NULL, claim_expires = NULL,"
                " worker_pid = NULL, worker_started_at = NULL, consecutive_failures = 0",
            )
            tx.event(task, "reclaimed", {"manual": True, "reason": reason, "prev_lock": lock, "retry_status": to}, run)
            return to

        return self._write(now, change)

    def settle(self, now: int) -> int:
        """Land every waiting task (a board `main` left with promotions pending; `kanban list` first does
        this, as `main`'s `recompute_ready`); returns how many moved."""

        def change(tx: _Tx) -> int:
            woke = tx.conn.execute(
                "SELECT id FROM tasks WHERE status = 'scheduled' AND scheduled_until IS NOT NULL"
                " AND scheduled_until <= ?",
                (tx.now,),
            ).fetchall()
            for (task,) in woke:
                to = tx.move(TaskId(task), Move.WAKE, sets=", scheduled_until = NULL")
                tx.event(TaskId(task), "woke", {"status": to})
            for (task,) in tx.conn.execute("SELECT id FROM tasks WHERE status IN ('todo', 'ready')").fetchall():
                _settle(tx, TaskId(task))
            return len(tx.changed)

        return self._write(now, change)

    # --- the dispatcher and the holder ------------------------------------------------------------

    def claim(
        self, task: TaskId, lock: ClaimLock, now: int, ttl: int = DEFAULT_CLAIM_TTL, expect_assignee: str | None = None
    ) -> Claim | None:
        """`ready -> running`, opening one run; None when another claimer won or the task is not ready."""

        def change(tx: _Tx) -> Claim | None:
            row = tx.row(task)
            if row["status"] != S.READY or row["claim_lock"] is not None:
                return None
            if expect_assignee is not None and row["assignee"] != expect_assignee:
                return None
            if tx.open_parents(task):
                tx.move(task, Move.DEMOTE)
                tx.event(task, "claim_rejected", {"reason": "parents_not_done"})
                return None
            return _open_run(tx, task, Move.CLAIM, lock, Epoch(tx.now + ttl), row)

        return self._write(now, change)

    def heartbeat(self, claim: Claim, now: int, ttl: int = DEFAULT_CLAIM_TTL) -> Claim:
        """The holder says it is alive; refused (`ClaimLost`) once the claim expired or ended."""
        return self._write(now, lambda tx: _extend(tx, claim, ttl, beat=True))

    def complete(
        self, claim: Claim, result: str | None, summary: str | None, now: int, metadata: object = None
    ) -> None:
        def change(tx: _Tx) -> None:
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
            tx.event(claim.task, "completed", _completed(result, summary), run)

        self._write(now, change)

    def block(self, claim: Claim, reason: str, now: int, kind: str | None = None) -> None:
        def change(tx: _Tx) -> None:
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

        self._write(now, change)

    def renew(self, claim: Claim, now: int, ttl: int = DEFAULT_CLAIM_TTL) -> Claim | None:
        """The dispatcher extends the claim of a worker it sees alive, before it expires; None when the
        claim already expired or ended (it is then never extended: expiry is final)."""
        try:
            return self._write(now, lambda tx: _extend(tx, claim, ttl, beat=False))
        except ClaimLost:
            return None

    def expire(self, now: int, limit: int = DEFAULT_FAILURE_LIMIT) -> list[TaskId]:
        """End every claim past its expiry (the sweep); each counts as a failure toward the breaker."""

        def change(tx: _Tx) -> list[TaskId]:
            rows = tx.conn.execute(
                "SELECT id, claim_lock, worker_pid, claim_expires FROM tasks WHERE status = 'running'"
                " AND claim_expires IS NOT NULL AND claim_expires <= ?",
                (tx.now,),
            ).fetchall()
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
        now: int,
        limit: int = DEFAULT_FAILURE_LIMIT,
        run: RunId | None = None,
    ) -> str:
        """A run ended without a verdict (crashed, timed_out, spawn_failed): count it, land or trip."""

        def change(tx: _Tx) -> str:
            if run is not None and tx.row(task)["current_run_id"] != run:
                raise ClaimLost(f"{task}: run {run} is no longer current")
            return _fail(tx, task, Move.FAIL, outcome, error, limit, {})

        return self._write(now, change)


def _insert(tx: _Tx, spec: NewTask, title: str) -> TaskId:
    tenant = spec.tenant
    for parent in spec.parents:
        row = tx.row(parent)  # unknown parents refuse the whole create
        tenant = tenant or row["tenant"]
    open_parents = [p for p in spec.parents if tx.status(p) not in PARENT_DONE]
    status = S.BLOCKED if spec.blocked else S.TRIAGE if spec.triage else landing(not open_parents)
    task = TaskId("t_" + secrets.token_hex(4))
    skills = json.dumps(list(spec.skills)) if spec.skills is not None else None
    tx.conn.execute(
        "INSERT INTO tasks (id, title, body, assignee, status, priority, created_by, created_at, workspace_kind,"
        " workspace_path, branch_name, project_id, tenant, idempotency_key, max_runtime_seconds, skills,"
        " max_retries, model_override, provider_override, reasoning_effort, goal_mode, goal_max_turns, session_id,"
        " completion_contract) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, ?, ?, ?, ?, ?, ?, ?, NULL, ?, ?, ?, ?)",
        (
            task,
            title,
            spec.body,
            spec.assignee,
            status,
            spec.priority,
            spec.created_by,
            tx.now,
            spec.workspace_kind,
            spec.workspace_path,
            spec.branch_name,
            tenant,
            spec.idempotency_key,
            spec.max_runtime_seconds,
            skills,
            spec.max_retries,
            spec.model_override,
            spec.provider_override,
            1 if spec.goal_mode else 0,
            spec.goal_max_turns,
            spec.session_id,
            spec.completion_contract,
        ),
    )
    for parent in spec.parents:
        tx.conn.execute("INSERT OR IGNORE INTO task_links (parent_id, child_id) VALUES (?, ?)", (parent, task))
    tx.event(
        task,
        "created",
        {
            "assignee": spec.assignee,
            "status": status,
            "parents": list(spec.parents),
            "creator_task_id": None,
            "tenant": tenant,
            "workspace_kind": spec.workspace_kind,
            "workspace_path": spec.workspace_path,
            "branch_name": spec.branch_name,
            "project_id": None,
            "skills": list(spec.skills) if spec.skills else None,
            "goal_mode": spec.goal_mode or None,
            "model_override": spec.model_override,
            "provider_override": spec.provider_override,
        },
    )
    if status == S.BLOCKED:
        tx.event(task, "blocked", {"reason": "initial_status", "status": "blocked", "actor": spec.created_by or "user"})
    if status == S.TODO:
        tx.event(task, "dependency_wait", {"reason": "parent_not_done", "parent": open_parents[0]})
    return task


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


def _open_run(tx: _Tx, task: TaskId, move: Move, lock: ClaimLock, expires: Epoch, row: sqlite3.Row) -> Claim:
    tx.move(
        task,
        move,
        sets=", claim_lock = ?, claim_expires = ?, started_at = COALESCE(started_at, ?)",
        args=(lock, expires, tx.now),
    )
    cursor = tx.conn.execute(
        "INSERT INTO task_runs (task_id, profile, step_key, status, claim_lock, claim_expires, max_runtime_seconds,"
        " started_at) VALUES (?, ?, ?, 'running', ?, ?, ?, ?)",
        (task, row["assignee"], row["current_step_key"], lock, expires, row["max_runtime_seconds"], tx.now),
    )
    run = RunId(int(cursor.lastrowid or 0))
    tx.conn.execute("UPDATE tasks SET current_run_id = ? WHERE id = ?", (run, task))
    extra = {"source_status": "review"} if move is Move.CLAIM_REVIEW else {}
    tx.event(task, "claimed", {"lock": lock, "expires": expires, "run_id": run, **extra}, run)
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


def _extend(tx: _Tx, claim: Claim, ttl: int, *, beat: bool) -> Claim:
    _hold(tx, claim)
    renewed = Claim(claim.task, claim.run, claim.lock, Epoch(tx.now + ttl))
    beat_sql = ", last_heartbeat_at = ?" if beat else ""
    beat_args = (tx.now,) if beat else ()
    tx.conn.execute(
        f"UPDATE tasks SET claim_expires = ?{beat_sql} WHERE id = ?", (renewed.expires, *beat_args, claim.task)
    )
    tx.conn.execute(
        f"UPDATE task_runs SET claim_expires = ?{beat_sql} WHERE id = ?", (renewed.expires, *beat_args, claim.run)
    )
    return renewed


def _fail(tx: _Tx, task: TaskId, move: Move, outcome: str, error: str, limit: int, extra: dict[str, object]) -> str:
    row = tx.row(task)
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


def _completed(result: str | None, summary: str | None) -> dict[str, object] | None:
    payload: dict[str, object] = {}
    if result:
        payload["result_len"] = len(result)
    text = summary if summary is not None else result
    if text:
        payload["summary"] = text.strip().splitlines()[0][:400] if text.strip() else text
    return payload or None


__all__ = [
    "DEFAULT_CLAIM_TTL",
    "DEFAULT_FAILURE_LIMIT",
    "MANUAL",
    "BoardWriter",
    "Claim",
    "ClaimLost",
    "GraphRefused",
    "KanbanRefused",
    "MoveRefused",
    "NewTask",
    "UnknownTask",
]
