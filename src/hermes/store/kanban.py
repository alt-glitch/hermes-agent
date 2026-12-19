"""A kanban board's `kanban.db` on `main`'s schema: typed records, readers, and the upgrade of a
board an older `main` wrote.

`<root>/kanban.db` is the default board and `<root>/kanban/boards/<slug>/kanban.db` each other one
(which board is current is the services lead's business: this module opens a path). The file has
no version number: `main` probes its tables on every open and adds what is missing, in an order that
decides the physical column order of an upgraded board. The steps below are those probes, each in
its own transaction (`migrate`), so an interrupted upgrade converges and a current board opens with
no write. The records read what any of `main`'s shapes holds (a renamed counter, a text id on a
board from before the rebuild, a stamp an outside writer stored as text).
"""

import datetime
import enum
import functools
import json
import re
import sqlite3
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from hermes.core.units import Millis
from hermes.store.db import Database, inspect_database, statements
from hermes.store.kanban_health import guard
from hermes.store.migrate import Plan, Step, upgrade_private

BUSY_MS = Millis(120_000)  # `main`'s board timeout: dispatchers on several profiles share one file


class TaskStatus(enum.StrEnum):
    TRIAGE = "triage"
    TODO = "todo"
    READY = "ready"
    RUNNING = "running"
    BLOCKED = "blocked"
    REVIEW = "review"
    SCHEDULED = "scheduled"
    DONE = "done"
    ARCHIVED = "archived"


def _text(value: Any) -> Any:
    """A TEXT cell holding invalid UTF-8 degrades to replacement characters, not a failed read."""
    return value.decode("utf-8", errors="replace") if isinstance(value, bytes) else value


def _epoch(value: Any) -> int | None:
    """Epoch seconds from an int, a float, a numeric string or ISO 8601; None for anything else."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return int(value)
    text = str(_text(value)).strip()
    if not text:
        return None
    try:
        return int(text)
    except ValueError:
        pass
    try:
        return int(datetime.datetime.fromisoformat(text).timestamp())
    except (ValueError, OSError, OverflowError):
        return None


def _json(value: Any) -> Any:
    try:
        return json.loads(_text(value)) if value else None
    except (TypeError, ValueError):
        return None


@dataclass(frozen=True, slots=True)
class Task:
    id: str
    title: str
    body: str | None
    assignee: str | None
    status: str                      # a `TaskStatus` value, or a custom workflow's
    priority: int
    created_by: str | None
    created_at: int | None
    started_at: int | None
    completed_at: int | None
    workspace_kind: str
    workspace_path: str | None
    claim_lock: str | None
    claim_expires: int | None
    tenant: str | None
    branch_name: str | None
    project_id: str | None
    result: str | None
    idempotency_key: str | None
    consecutive_failures: int
    worker_pid: int | None
    worker_started_at: str | None
    last_failure_error: str | None
    max_runtime_seconds: int | None
    last_heartbeat_at: int | None
    current_run_id: int | None
    workflow_template_id: str | None
    current_step_key: str | None
    skills: tuple[str, ...] | None   # None: the profile's defaults; (): explicitly none
    model_override: str | None
    provider_override: str | None
    reasoning_effort: str | None
    max_retries: int | None
    goal_mode: bool
    goal_max_turns: int | None
    session_id: str | None
    block_kind: str | None
    block_recurrences: int
    completion_contract: str | None
    scheduled_until: int | None

    @classmethod
    def from_row(cls, row: sqlite3.Row) -> Task:
        def get(name: str, default: Any = None) -> Any:
            return _text(row[name]) if name in row.keys() else default  # noqa: SIM118 (a Row is not a dict)

        skills = _json(get("skills"))
        return cls(
            id=get("id"), title=get("title"), body=get("body"), assignee=get("assignee"), status=get("status"),
            priority=get("priority") or 0, created_by=get("created_by"),
            created_at=_epoch(get("created_at")), started_at=_epoch(get("started_at")),
            completed_at=_epoch(get("completed_at")), workspace_kind=get("workspace_kind", "scratch"),
            workspace_path=get("workspace_path"), claim_lock=get("claim_lock"),
            claim_expires=_epoch(get("claim_expires")), tenant=get("tenant"), branch_name=get("branch_name"),
            project_id=get("project_id"), result=get("result"), idempotency_key=get("idempotency_key"),
            consecutive_failures=get("consecutive_failures", get("spawn_failures", 0)) or 0,
            worker_pid=get("worker_pid"), worker_started_at=get("worker_started_at"),
            last_failure_error=get("last_failure_error", get("last_spawn_error")),
            max_runtime_seconds=get("max_runtime_seconds"), last_heartbeat_at=_epoch(get("last_heartbeat_at")),
            current_run_id=get("current_run_id"), workflow_template_id=get("workflow_template_id"),
            current_step_key=get("current_step_key"),
            skills=tuple(str(s) for s in skills if s) if isinstance(skills, list) else None,
            model_override=get("model_override") or None, provider_override=get("provider_override") or None,
            reasoning_effort=get("reasoning_effort") or None, max_retries=get("max_retries"),
            goal_mode=bool(get("goal_mode")), goal_max_turns=get("goal_max_turns") or None,
            session_id=get("session_id"), block_kind=get("block_kind") or None,
            block_recurrences=int(get("block_recurrences") or 0), completion_contract=get("completion_contract"),
            scheduled_until=_epoch(get("scheduled_until")))


@dataclass(frozen=True, slots=True)
class TaskRun:
    """One attempt at a task: opened on claim, closed on complete, block, crash, timeout or reclaim."""
    id: int
    task_id: str
    profile: str | None
    step_key: str | None
    status: str
    claim_lock: str | None
    claim_expires: int | None
    worker_pid: int | None
    max_runtime_seconds: int | None
    last_heartbeat_at: int | None
    started_at: int
    ended_at: int | None
    outcome: str | None
    summary: str | None
    metadata: Any
    error: str | None


@dataclass(frozen=True, slots=True)
class TaskAttachment:
    id: int
    filename: str
    stored_path: str
    content_type: str | None
    size: int
    uploaded_by: str | None
    created_at: int


@dataclass(frozen=True, slots=True)
class Completion:
    """A completed run as another task's worker context names it."""
    task_id: str
    title: str
    summary: str | None
    ended_at: int | None


@dataclass(frozen=True, slots=True)
class TaskComment:
    id: int
    task_id: str
    author: str
    body: str
    created_at: int


@dataclass(frozen=True, slots=True)
class TaskEvent:
    id: int
    task_id: str
    kind: str
    payload: Any
    created_at: int
    run_id: int | None


@dataclass(frozen=True, slots=True)
class BoardEvent(TaskEvent):
    assignee: str | None
    tenant: str | None


@dataclass(frozen=True, slots=True)
class TaskLink:
    parent_id: str
    child_id: str


SORT_ORDERS = {  # `hermes kanban list --sort`
    "created": "created_at ASC, id ASC", "created-desc": "created_at DESC, id DESC",
    "priority": "priority DESC, created_at ASC", "priority-desc": "priority ASC, created_at ASC",
    "status": "status ASC, created_at ASC", "assignee": "assignee ASC, created_at ASC",
    "title": "title ASC, id ASC", "updated": "started_at DESC NULLS LAST, created_at DESC",
    "completed-desc": "completed_at DESC NULLS LAST, id DESC",
}


@dataclass(frozen=True, slots=True)
class EndedWorker:
    """An ended run that still records the identity of its worker."""

    run: int
    task: str
    pid: int
    fingerprint: str
    lock: str


class KanbanStore:
    def __init__(self, db: Database) -> None:
        self.db = db

    def close(self) -> None:
        self.db.close()

    def _rows(self, sql: str, args: tuple = ()) -> list[sqlite3.Row]:
        def query(conn: sqlite3.Connection) -> list[sqlite3.Row]:
            cursor = conn.cursor()
            cursor.row_factory = sqlite3.Row
            return cursor.execute(sql, args).fetchall()
        return self.db.read(query)

    def tasks(self, *, status: str | None = None, assignee: str | None = None, tenant: str | None = None,
              session_id: str | None = None, include_archived: bool = False, order: str | None = None,
              limit: int | None = None) -> list[Task]:
        """Tasks as `main` lists them: archived ones only when asked (or asked for by status),
        highest priority first, then oldest, unless *order* names a `SORT_ORDERS` key."""
        where, args = ["1=1"], []
        for column, value in (("assignee", assignee), ("status", status), ("tenant", tenant),
                              ("session_id", session_id)):
            if value is not None:
                where.append(f"{column} = ?")
                args.append(value)
        if not include_archived and status != TaskStatus.ARCHIVED:
            where.append("status != 'archived'")
        sort = SORT_ORDERS[order] if order else "priority DESC, created_at ASC"
        tail = f" LIMIT {int(limit)}" if limit else ""
        return [Task.from_row(r) for r in self._rows(
            f"SELECT * FROM tasks WHERE {' AND '.join(where)} ORDER BY {sort}{tail}", tuple(args))]

    def task(self, task_id: str) -> Task | None:
        rows = self._rows("SELECT * FROM tasks WHERE id = ?", (task_id,))
        return Task.from_row(rows[0]) if rows else None

    def activity_counts(self) -> tuple[dict[str, int], dict[str, int]]:
        """Count without loading comment bodies or file records while drawing the board."""
        comments = self._rows("SELECT task_id, COUNT(*) FROM task_comments GROUP BY task_id")
        files = self._rows("SELECT task_id, COUNT(*) FROM task_attachments GROUP BY task_id")
        return {row[0]: row[1] for row in comments}, {row[0]: row[1] for row in files}

    def attachments(self, task_id: str) -> list[TaskAttachment]:
        return [TaskAttachment(**dict(r)) for r in self._rows(
            "SELECT id, filename, stored_path, content_type, size, uploaded_by, created_at FROM task_attachments "
            "WHERE task_id = ? ORDER BY created_at, id", (task_id,))]

    def comments(self, task_id: str, *, after: int = 0) -> list[TaskComment]:
        return [TaskComment(r["id"], r["task_id"], _text(r["author"]), _text(r["body"]), _epoch(r["created_at"]) or 0)
                for r in self._rows("SELECT * FROM task_comments WHERE task_id = ? AND id > ? ORDER BY created_at, id",
                                    (task_id, after))]

    def _history(self, table: str, task_id: str | None, when: str) -> list[sqlite3.Row]:
        """One task's rows in `main`'s order (by *when*, then id: a row written later may carry an earlier stamp),
        else every live task's rows by id."""
        if task_id is not None:
            return self._rows(f"SELECT * FROM {table} WHERE task_id = ? ORDER BY {when}, id", (task_id,))
        return self._rows(
            f"SELECT * FROM {table} WHERE task_id IN (SELECT id FROM tasks WHERE status != 'archived') ORDER BY id"
        )

    def events(self, task_id: str | None) -> list[TaskEvent]:
        return [TaskEvent(r["id"], r["task_id"], _text(r["kind"]), _json(r["payload"]), _epoch(r["created_at"]) or 0,
                          r["run_id"]) for r in self._history("task_events", task_id, "created_at")]

    def event_head(self) -> int:
        return self._rows("SELECT COALESCE(MAX(id), 0) FROM task_events")[0][0]

    def event_batch(self, after: int, task: str | None = None) -> list[BoardEvent]:
        """Read the next page, including events whose task no longer exists."""
        where = " AND e.task_id = ?" if task is not None else ""
        rows = self._rows(
            "SELECT e.*,t.assignee,t.tenant FROM task_events e LEFT JOIN tasks t ON e.task_id = t.id "
            f"WHERE e.id > ?{where} ORDER BY e.id LIMIT 200", (after, task) if task is not None else (after,),
        )
        return [
            BoardEvent(r["id"], _text(r["task_id"]), _text(r["kind"]), _json(r["payload"]),
                       _epoch(r["created_at"]) or 0, r["run_id"], _text(r["assignee"]), _text(r["tenant"]))
            for r in rows
        ]

    def runs(self, task_id: str | None) -> list[TaskRun]:
        return [TaskRun(r["id"], r["task_id"], _text(r["profile"]), r["step_key"], _text(r["status"]),
                        r["claim_lock"], _epoch(r["claim_expires"]), r["worker_pid"], r["max_runtime_seconds"],
                        _epoch(r["last_heartbeat_at"]), _epoch(r["started_at"]) or 0, _epoch(r["ended_at"]),
                        _text(r["outcome"]), _text(r["summary"]), _json(r["metadata"]), _text(r["error"]))
                for r in self._history("task_runs", task_id, "started_at")]

    def recent_completions(self, profile: str, other_than: str, limit: int = 5) -> list[Completion]:
        """*profile*'s newest completed runs on tasks other than *other_than* (`main`'s role history)."""
        return [Completion(_text(r[0]), _text(r[1]), _text(r[2]), _epoch(r[3])) for r in self._rows(
            "SELECT t.id, t.title, r.summary, r.ended_at FROM task_runs r JOIN tasks t ON r.task_id = t.id "
            "WHERE r.profile = ? AND r.task_id != ? AND r.outcome = 'completed' ORDER BY r.ended_at DESC LIMIT ?",
            (profile, other_than, limit))]

    def ended_workers(self, before: int) -> list[EndedWorker]:
        return [EndedWorker(*row) for row in self._rows(
            "SELECT id, task_id, worker_pid, worker_started_at, claim_lock FROM task_runs "
            "WHERE ended_at <= ? AND worker_pid IS NOT NULL AND worker_started_at IS NOT NULL "
            "AND claim_lock IS NOT NULL", (before,))]

    def links(self) -> list[TaskLink]:
        return [TaskLink(r["parent_id"], r["child_id"])
                for r in self._rows("SELECT parent_id, child_id FROM task_links ORDER BY parent_id, child_id")]


class Reconciled:
    """The boards one long-lived owner (the gateway's notifier, a dispatcher) has opened up to date: its later
    opens of the same file skip the upgrade plan's checks (about 50 statements per open), as `main` runs its init
    pass once per file per process (`kanban_db_connect._INITIALIZED_FILES`). A file is named by (st_dev, st_ino,
    PRAGMA schema_version): a board restored at the same path is another inode, and another process's DDL moves
    the schema cookie, so either is checked again (`main` 1be2525104)."""

    def __init__(self) -> None:
        self._files: dict[Path, tuple[int, int, int]] = {}
        self._lock = threading.Lock()

    def seen(self, path: Path, conn: sqlite3.Connection) -> bool:
        identity = _identity(path, conn)
        with self._lock:
            return identity is not None and self._files.get(path.resolve()) == identity

    def note(self, path: Path, conn: sqlite3.Connection) -> None:
        identity = _identity(path, conn)
        with self._lock:
            if identity is None:
                self._files.pop(path.resolve(), None)
            else:
                self._files[path.resolve()] = identity


def _identity(path: Path, conn: sqlite3.Connection) -> tuple[int, int, int] | None:
    try:
        info = path.stat()
        (cookie,) = conn.execute("PRAGMA schema_version").fetchone()
    except OSError, sqlite3.DatabaseError:
        return None
    return info.st_dev, info.st_ino, cookie


def open_board(path: Path, *, zone: datetime.tzinfo | None = None, reconciled: Reconciled | None = None,
               ) -> KanbanStore:
    """The board at *path* (created on `main`'s schema when missing). *zone* reads a park marker
    stated without an offset (the configured Hermes timezone; None: this machine's). *reconciled*:
    the caller's memory of boards it already opened up to date (a long-lived owner passes one)."""
    guard(path)
    if reconciled is None:
        return KanbanStore(Database.open(path, "kanban.sql", lambda conn: None, plan(zone), None,
                                         backup_dir=path.parent / "backups" / "kanban", busy_ms=BUSY_MS))
    db = Database.open(path, "kanban.sql", lambda conn: None, plan(zone), None,
                       backup_dir=path.parent / "backups" / "kanban", busy_ms=BUSY_MS,
                       known=lambda conn: reconciled.seen(path, conn))
    db.read(lambda conn: reconciled.note(path, conn))
    return KanbanStore(db)


def snapshot_board(path: Path, *, zone: datetime.tzinfo | None = None) -> KanbanStore:
    """The board at *path* for a command that only looks: a private copy in memory, brought up to
    date when an older `main` wrote it, and an empty board when there is none. The command may
    change the copy (`kanban list` settles it as `main`'s does) but nothing reaches the home: no
    upgrade, backup, journal or new board is written there. A damaged board is quarantined as every
    open does (`guard`): that copy protects the user's tasks."""
    conn = sqlite3.connect(":memory:", isolation_level=None, check_same_thread=False)
    try:
        conn.execute("PRAGMA foreign_keys=ON")
        if path.exists():
            try:
                with inspect_database(path) as source:
                    source.backup(conn)
                damaged = conn.execute("PRAGMA integrity_check").fetchall() != [("ok",)]
            except sqlite3.DatabaseError as error:
                if isinstance(error, sqlite3.OperationalError):
                    raise  # busy or unreadable is not damage
                damaged = True
            if damaged:
                guard(path)
            upgrade_private(path, conn, plan(zone))
        else:
            for statement in statements((Path(__file__).parent / "schema" / "kanban.sql").read_text("utf-8")):
                conn.execute(statement)
    except BaseException:
        conn.close()
        raise
    return KanbanStore(Database(path, conn))


# --- the upgrade of a board an older `main` wrote -------------------------------------------------

# `tasks` columns in the order an older board receives them (its physical column order).
_TASK_COLUMNS = (
    ("body", "TEXT"), ("assignee", "TEXT"), ("priority", "INTEGER DEFAULT 0"), ("created_by", "TEXT"),
    ("started_at", "INTEGER"), ("completed_at", "INTEGER"), ("workspace_kind", "TEXT NOT NULL DEFAULT 'scratch'"),
    ("workspace_path", "TEXT"), ("claim_lock", "TEXT"), ("claim_expires", "INTEGER"),
    ("tenant", "TEXT"), ("result", "TEXT"), ("branch_name", "TEXT"), ("project_id", "TEXT"),
    ("idempotency_key", "TEXT"),
    ("consecutive_failures", "INTEGER NOT NULL DEFAULT 0"), ("worker_pid", "INTEGER"), ("last_failure_error", "TEXT"),
    ("max_runtime_seconds", "INTEGER"), ("last_heartbeat_at", "INTEGER"), ("current_run_id", "INTEGER"),
    ("workflow_template_id", "TEXT"), ("current_step_key", "TEXT"), ("skills", "TEXT"), ("max_retries", "INTEGER"),
    ("model_override", "TEXT"), ("provider_override", "TEXT"), ("reasoning_effort", "TEXT"),
    ("goal_mode", "INTEGER NOT NULL DEFAULT 0"), ("goal_max_turns", "INTEGER"), ("completion_contract", "TEXT"),
    ("session_id", "TEXT"), ("block_kind", "TEXT"), ("block_recurrences", "INTEGER NOT NULL DEFAULT 0"),
    ("worker_started_at", "INTEGER"), ("scheduled_until", "INTEGER"),
)
# A counter renamed by adding the new column and copying the old one's values the first time.
_RENAMED = {"consecutive_failures": "spawn_failures", "last_failure_error": "last_spawn_error"}
_NOTIFY_COLUMNS = (
    ("last_ping_event_id", "INTEGER NOT NULL DEFAULT 0"), ("notifier_profile", "TEXT"),
    ("delivery_mode", "TEXT NOT NULL DEFAULT 'notify'"), ("chat_type", "TEXT"), ("user_id_alt", "TEXT"),
    ("delivery_metadata", "TEXT"),
)
_OLD_EVENT_KINDS = (("ready", "promoted"), ("priority", "reprioritized"), ("spawn_auto_blocked", "gave_up"))


def _columns(conn: sqlite3.Connection, table: str) -> list[tuple]:
    return conn.execute(f"PRAGMA table_info({table})").fetchall()


def _names(conn: sqlite3.Connection, table: str) -> set[str]:
    return {row[1] for row in _columns(conn, table)}


@functools.cache  # the packaged schema, read and split once per process (every open asks it several times)
def _definitions() -> dict[str, str]:
    found = {}
    for statement in statements((Path(__file__).parent / "schema" / "kanban.sql").read_text(encoding="utf-8")):
        match = re.match(r"CREATE (?:TABLE|INDEX) (\w+)", statement)
        if match:
            found[match[1]] = statement.rstrip(";")
    return found


def _tables_due(conn: sqlite3.Connection) -> list[str]:
    present = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    return [name for name, sql in _definitions().items() if sql.startswith("CREATE TABLE") and name not in present]


def _create_tables(conn: sqlite3.Connection) -> None:
    for name in _tables_due(conn):
        conn.execute(_definitions()[name])


def _task_columns_due(conn: sqlite3.Connection) -> bool:
    have = _names(conn, "tasks")  # once: every open of a board asks this
    return any(name not in have for name, _ in _TASK_COLUMNS)


def _add_task_columns(zone: datetime.tzinfo | None) -> Callable[[sqlite3.Connection], None]:
    def apply(conn: sqlite3.Connection) -> None:
        for name, kind in _TASK_COLUMNS:
            had = _names(conn, "tasks")
            if name in had:
                continue
            conn.execute(f"ALTER TABLE tasks ADD COLUMN {name} {kind}")
            if name in _RENAMED and _RENAMED[name] in had:
                conn.execute(f"UPDATE tasks SET {name} = " + (
                    f"COALESCE({_RENAMED[name]}, 0)" if name == "consecutive_failures" else _RENAMED[name]))
            if name == "scheduled_until" and "task_events" in {
                    r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}:
                _arm_parks(conn, zone)
    return apply


def _simple_columns(table: str, wanted: tuple[tuple[str, str], ...],
                    first_add: Callable[[sqlite3.Connection, str], None] | None = None) -> Step:
    def due(conn: sqlite3.Connection) -> bool:
        have = _names(conn, table)
        return bool(have) and any(name not in have for name, _ in wanted)

    def apply(conn: sqlite3.Connection) -> None:
        for name, kind in wanted:
            if name not in _names(conn, table):
                conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {kind}")
                if first_add:
                    first_add(conn, name)
    return Step(f"{table}.columns", due, apply)


def _wake_existing_subscriptions(conn: sqlite3.Connection, name: str) -> None:
    # Subscriptions from before the column woke their chat in effect; a TUI one only notified.
    if name == "delivery_mode":
        conn.execute("UPDATE kanban_notify_subs SET delivery_mode = 'notify+wake' WHERE platform != 'tui'")


def _inflight_due(conn: sqlite3.Connection) -> bool:
    return bool(_names(conn, "task_runs")) and conn.execute(
        "SELECT 1 FROM tasks WHERE status = 'running' AND current_run_id IS NULL LIMIT 1").fetchone() is not None


def _open_inflight_runs(conn: sqlite3.Connection) -> None:
    """A task running from before runs existed holds its claim on the task row; it gets the run
    row the dispatcher now ends and heartbeats."""
    for task_id, assignee, lock, expires, pid, cap, beat, started in conn.execute(
            "SELECT id, assignee, claim_lock, claim_expires, worker_pid, max_runtime_seconds, last_heartbeat_at, "
            "started_at FROM tasks WHERE status = 'running' AND current_run_id IS NULL").fetchall():
        run = conn.execute("INSERT INTO task_runs (task_id, profile, status, claim_lock, claim_expires, worker_pid, "
                           "max_runtime_seconds, last_heartbeat_at, started_at) VALUES (?, ?, 'running', ?, ?, ?, ?, "
                           "?, ?)", (task_id, assignee, lock, expires, pid, cap, beat, started or int(time.time()))
                           ).lastrowid
        conn.execute("UPDATE tasks SET current_run_id = ? WHERE id = ? AND current_run_id IS NULL", (run, task_id))


def _old_kinds_due(conn: sqlite3.Connection) -> bool:
    marks = ", ".join(f"'{old}'" for old, _ in _OLD_EVENT_KINDS)
    return conn.execute(f"SELECT 1 FROM task_events WHERE kind IN ({marks}) LIMIT 1").fetchone() is not None


def _rename_kinds(conn: sqlite3.Connection) -> None:
    for old, new in _OLD_EVENT_KINDS:
        conn.execute("UPDATE task_events SET kind = ? WHERE kind = ?", (new, old))


_REBUILT = ("task_events", "task_comments", "task_runs", "kanban_notify_subs")


def _drifted(conn: sqlite3.Connection, table: str) -> bool:
    """A table from before integer ids (and an integer notification cursor)."""
    info = {row[1]: row for row in _columns(conn, table)}
    if table == "kanban_notify_subs":
        cursor = info.get("last_event_id")
        return cursor is not None and (cursor[2] or "").upper() != "INTEGER"
    key = info.get("id")
    return key is not None and not ((key[2] or "").upper() == "INTEGER" and key[5])


def _drift_due(conn: sqlite3.Connection) -> bool:
    return any(_drifted(conn, table) for table in _REBUILT)


def _rebuild_drifted(conn: sqlite3.Connection) -> None:
    """The table again from its definition; a legacy text id is dropped (new ids are assigned), a
    text cursor becomes an integer (0 when unreadable): the first notifier tick replays once."""
    for table in _REBUILT:
        if not _drifted(conn, table):
            continue
        old = [row[1] for row in _columns(conn, table)]
        conn.execute(f"ALTER TABLE {table} RENAME TO {table}_legacy")
        conn.execute(_definitions()[table])
        new = _names(conn, table)
        dropped = "last_event_id" if table == "kanban_notify_subs" else "id"
        shared = ", ".join(c for c in old if c in new and c != dropped)
        extra = (", last_event_id", ", COALESCE(CAST(last_event_id AS INTEGER), 0)") if dropped == "last_event_id" \
            else ("", "")
        conn.execute(f"INSERT INTO {table} ({shared}{extra[0]}) SELECT {shared}{extra[1]} FROM {table}_legacy")
        conn.execute(f"DROP TABLE {table}_legacy")


def _indexes_due(conn: sqlite3.Connection) -> list[str]:
    present = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'index'")}
    return [name for name, sql in _definitions().items() if sql.startswith("CREATE INDEX") and name not in present]


def _create_indexes(conn: sqlite3.Connection) -> None:
    for name in _indexes_due(conn):
        conn.execute(_definitions()[name])


def plan(zone: datetime.tzinfo | None = None) -> Plan:
    return Plan((
        Step("kanban.tables", lambda c: bool(_tables_due(c)), _create_tables),
        Step("tasks.columns", _task_columns_due, _add_task_columns(zone)),
        _simple_columns("task_events", (("run_id", "INTEGER"),)),
        _simple_columns("kanban_notify_subs", _NOTIFY_COLUMNS, _wake_existing_subscriptions),
        _simple_columns("task_runs", (("worker_started_at", "INTEGER"),)),
        Step("task_runs.inflight", _inflight_due, _open_inflight_runs),
        Step("task_events.kinds", _old_kinds_due, _rename_kinds),
        Step("kanban.rebuild", _drift_due, _rebuild_drifted),
        Step("kanban.indexes", lambda c: bool(_indexes_due(c)), _create_indexes),
    ), lambda conn: None, 0, None)


# --- the park marker workers write: `SCHEDULED_UNTIL=<ISO 8601>` ------------------------------------

_MARKER = re.compile(r"SCHEDULED_UNTIL")
_SEPARATOR = re.compile(r"\s*[=:]\s*")
_INSTANT = re.compile(r"\d{4}-\d{2}-\d{2}(?:[T ]\d{2}:\d{2}(?::\d{2})?(?:[.,]\d{1,6})?(?:Z|z|[+-]\d{2}:?\d{2})?)?")
_UNREAD = re.compile(r"[.,:]?\d|:|[Tt]\d")  # more instant after the match: it was not read in full


def park_deadline(reason: str | None, zone: datetime.tzinfo | None = None) -> int | None:
    """The epoch a `SCHEDULED_UNTIL=<instant>` marker in *reason* names, or None when there is no
    marker or it cannot be read with confidence (a stated time is never cut down to its date). A
    date alone is midnight; an instant without offset is read in *zone* (None: this machine's)."""
    text = reason or ""
    token = _MARKER.search(text)
    if token is None:
        return None
    separator = _SEPARATOR.match(text[token.end():])
    if separator is None:
        return None
    value = text[token.end() + separator.end():].lstrip("`'\"([<{")
    instant = _INSTANT.match(value)
    if instant is None:
        return None
    tail = value[instant.end():]
    if (tail and not tail[0].isspace() and tail[0] not in ",;)]}>.\"'`") or _UNREAD.match(tail.lstrip()):
        return None
    stamp = instant[0].replace(",", ".")
    stamp = stamp[:-1] + "+00:00" if stamp[-1] in "Zz" else stamp
    try:
        moment = datetime.datetime.fromisoformat(stamp)
        if moment.tzinfo is None and zone is not None:
            moment = moment.replace(tzinfo=zone)
        return int(moment.timestamp())
    except (ValueError, OverflowError, OSError):
        return None


def _arm_parks(conn: sqlite3.Connection, zone: datetime.tzinfo | None) -> None:
    """Parks made before the deadline column existed get it from their parking event's marker."""
    for task_id, payload in conn.execute(
            "SELECT t.id, e.payload FROM tasks t JOIN task_events e ON e.rowid = (SELECT MAX(rowid) FROM task_events "
            "WHERE task_id = t.id AND kind = 'scheduled') WHERE t.status = 'scheduled' AND t.scheduled_until IS NULL"
            ).fetchall():
        reason = _json(payload)
        reason = reason.get("reason") if isinstance(reason, dict) else None
        deadline = park_deadline(reason if isinstance(reason, str) else None, zone)
        if deadline is not None:
            conn.execute("UPDATE tasks SET scheduled_until = ? WHERE id = ?", (deadline, task_id))
