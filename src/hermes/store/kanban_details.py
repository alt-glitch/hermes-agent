"""What a task's detail views read beyond its own rows: its direct neighbours in the dependency graph,
the newest run summary, the recorded worker fingerprint (`kanban show`, `kanban diagnostics`), its
attachments and notification subscriptions, the board's event stream (`kanban watch`), and the briefing a
worker reads about its task (`worker_context`: `kanban context`, the `kanban_show` tool, the spawn).

Read-only; every answer is a typed value, in `main`'s order (`hermes_cli/kanban_db.py`: `parent_ids`,
`child_ids`, `task_graph_contexts`, `latest_summary`, `build_worker_context`).
"""

import json
import sqlite3
import time
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from hermes.core.ids import TaskId
from hermes.core.units import EpochSeconds, Seconds
from hermes.store.kanban import KanbanStore, TaskRun, TaskStatus


@dataclass(frozen=True, slots=True)
class Linked:
    """A parent or child as a graph view shows it."""

    id: str
    title: str
    status: str


@dataclass(frozen=True, slots=True)
class Neighbours:
    parents: tuple[Linked, ...] = ()
    children: tuple[Linked, ...] = ()


def neighbours(store: KanbanStore, tasks: Sequence[str]) -> dict[str, Neighbours]:
    """Each task's direct parents and children (id order), for every id asked (empty when none)."""
    wanted = list(dict.fromkeys(tasks))
    parents: dict[str, list[Linked]] = {t: [] for t in wanted}
    children: dict[str, list[Linked]] = {t: [] for t in wanted}
    if wanted:
        marks = ",".join("?" for _ in wanted)

        def read(conn: sqlite3.Connection) -> None:
            for bucket, own, other in ((parents, "child_id", "parent_id"), (children, "parent_id", "child_id")):
                rows = conn.execute(
                    f"SELECT l.{own}, t.id, t.title, t.status FROM task_links l JOIN tasks t ON t.id = l.{other}"
                    f" WHERE l.{own} IN ({marks}) ORDER BY l.{own}, t.id",
                    tuple(wanted),
                ).fetchall()
                for owner, task, title, status in rows:
                    bucket.setdefault(str(owner), []).append(Linked(str(task), str(title or ""), str(status or "")))

        store.db.read(read)
    return {t: Neighbours(tuple(parents.get(t, ())), tuple(children.get(t, ()))) for t in wanted}


def linked_ids(store: KanbanStore, task: str) -> tuple[list[str], list[str]]:
    """(parent ids, child ids) of `task`, each sorted, as `kanban show` lists them."""

    def read(conn: sqlite3.Connection) -> tuple[list[str], list[str]]:
        up = conn.execute("SELECT parent_id FROM task_links WHERE child_id = ? ORDER BY parent_id", (task,))
        parents = [str(r[0]) for r in up.fetchall()]
        down = conn.execute("SELECT child_id FROM task_links WHERE parent_id = ? ORDER BY child_id", (task,))
        return parents, [str(r[0]) for r in down.fetchall()]

    return store.db.read(read)


def latest_summary(store: KanbanStore, task: str) -> str | None:
    """The newest non-empty run summary (workers hand off there and leave `tasks.result` empty)."""

    def read(conn: sqlite3.Connection) -> str | None:
        row = conn.execute(
            "SELECT summary FROM task_runs WHERE task_id = ? AND summary IS NOT NULL AND summary != ''"
            " ORDER BY COALESCE(ended_at, started_at) DESC, id DESC LIMIT 1",
            (task,),
        ).fetchone()
        return None if row is None else str(row[0])

    return store.db.read(read)


def stored_order(store: KanbanStore) -> list[str]:
    """The ids of the live (not archived) tasks in the order the file holds them (`main`'s fleet-wide
    `SELECT * FROM tasks WHERE status != 'archived'`, which names no order)."""

    def read(conn: sqlite3.Connection) -> list[str]:
        rows = conn.execute("SELECT id FROM tasks WHERE status != 'archived' ORDER BY rowid").fetchall()
        return [str(r[0]) for r in rows]

    return store.db.read(read)


def worker_fingerprint(store: KanbanStore, task: str) -> str | None:
    """`tasks.worker_started_at`: the start-time fingerprint of the worker the row records."""

    def read(conn: sqlite3.Connection) -> str | None:
        row = conn.execute("SELECT worker_started_at FROM tasks WHERE id = ?", (task,)).fetchone()
        return None if row is None or row[0] is None else str(row[0])

    return store.db.read(read)


# --- attachments, subscriptions, the event stream -------------------------------------------------


@dataclass(frozen=True, slots=True)
class Attachment:
    """A file attached to a task: its row in `task_attachments` (the blob lives at `stored_path`)."""

    id: int
    task_id: TaskId
    filename: str
    stored_path: str
    content_type: str | None
    size: int
    uploaded_by: str | None
    created_at: int


def attachment_of(row: tuple[object, ...]) -> Attachment:
    """A `task_attachments` row read in `ATTACHMENT_COLUMNS` order."""
    ident, task, filename, stored, content_type, size, by, created = row
    return Attachment(
        int(str(ident)),
        TaskId(str(task)),
        str(filename),
        str(stored),
        None if content_type is None else str(content_type),
        int(str(size or 0)),
        None if by is None else str(by),
        _stamp(created),
    )


ATTACHMENT_COLUMNS: Final = "id, task_id, filename, stored_path, content_type, size, uploaded_by, created_at"


def attachments(store: KanbanStore, task: TaskId) -> list[Attachment]:
    """A task's attachments, oldest first."""

    def read(conn: sqlite3.Connection) -> list[Attachment]:
        rows = conn.execute(
            f"SELECT {ATTACHMENT_COLUMNS} FROM task_attachments WHERE task_id = ? ORDER BY created_at, id", (task,)
        ).fetchall()
        return [attachment_of(tuple(r)) for r in rows]

    return store.db.read(read)


def attachment(store: KanbanStore, ident: int) -> Attachment | None:
    def read(conn: sqlite3.Connection) -> Attachment | None:
        row = conn.execute(f"SELECT {ATTACHMENT_COLUMNS} FROM task_attachments WHERE id = ?", (ident,)).fetchone()
        return None if row is None else attachment_of(tuple(row))

    return store.db.read(read)


type Scalar = str | int | float | bool


@dataclass(frozen=True, slots=True)
class Recipient:
    """Who a wake is keyed to in the chat (`user_id_alt`: a platform's second id, which session keys prefer)."""

    user_id: str | None = None
    user_id_alt: str | None = None


@dataclass(frozen=True, slots=True)
class Subscription:
    """A chat that wants a task's terminal events (`kanban_notify_subs`); `thread_id` "" is the chat's root lane,
    `last_event_id` the notifier's cursor."""

    task_id: TaskId
    platform: str
    chat_id: str
    thread_id: str
    recipient: Recipient
    chat_type: str | None
    notifier_profile: str | None
    delivery_mode: str
    delivery_metadata: dict[str, Scalar]
    created_at: int
    last_event_id: int
    last_ping_event_id: int


def delivery_metadata(raw: object) -> dict[str, Scalar]:
    """The stored routing anchors: a JSON object of scalars ({} for anything else)."""
    try:
        found = json.loads(str(raw)) if raw else None
    except ValueError:
        return {}
    if not isinstance(found, dict):
        return {}
    return {str(k): v for k, v in found.items() if isinstance(v, str | int | float | bool)}


def _optional(value: object) -> str | None:
    return None if value is None else str(value)


def subscriptions(store: KanbanStore, task: TaskId | None = None) -> list[Subscription]:
    """Every subscription (of one task when given), in the file's order."""

    def read(conn: sqlite3.Connection) -> list[Subscription]:
        sql = (
            "SELECT task_id, platform, chat_id, thread_id, user_id, user_id_alt, chat_type, notifier_profile,"
            " delivery_mode, delivery_metadata, created_at, last_event_id, last_ping_event_id FROM kanban_notify_subs"
        )
        rows = conn.execute(sql + " WHERE task_id = ?", (task,)) if task is not None else conn.execute(sql)
        return [
            Subscription(
                TaskId(str(r[0])),
                str(r[1]),
                str(r[2]),
                str(r[3] or ""),
                Recipient(_optional(r[4]), _optional(r[5])),
                _optional(r[6]),
                _optional(r[7]),
                str(r[8] or "notify"),
                delivery_metadata(r[9]),
                _stamp(r[10]),
                int(r[11] or 0),
                int(r[12] or 0),
            )
            for r in rows.fetchall()
        ]

    return store.db.read(read)


@dataclass(frozen=True, slots=True)
class BoardEvent:
    """One `task_events` row with the assignee and tenant of its task (`kanban watch`'s filters)."""

    id: int
    task_id: TaskId
    kind: str
    payload: object
    created_at: int
    assignee: str | None
    tenant: str | None


def last_event_id(store: KanbanStore) -> int:
    return int(store.db.read(lambda conn: conn.execute("SELECT COALESCE(MAX(id), 0) FROM task_events").fetchone()[0]))


def events_after(store: KanbanStore, cursor: int, limit: int = 200) -> list[BoardEvent]:
    """The board's events past `cursor`, oldest first, at most `limit`."""

    def read(conn: sqlite3.Connection) -> list[BoardEvent]:
        rows = conn.execute(
            "SELECT e.id, e.task_id, e.kind, e.payload, e.created_at, t.assignee, t.tenant FROM task_events e"
            " LEFT JOIN tasks t ON t.id = e.task_id WHERE e.id > ? ORDER BY e.id LIMIT ?",
            (cursor, limit),
        ).fetchall()
        return [
            BoardEvent(
                int(r[0]), TaskId(str(r[1])), str(r[2]), _payload(r[3]), _stamp(r[4]), _optional(r[5]), _optional(r[6])
            )
            for r in rows
        ]

    return store.db.read(read)


def _payload(raw: object) -> object:
    try:
        return json.loads(str(raw)) if raw else None
    except ValueError:
        return None


def _stamp(value: object) -> int:
    """A stored time as epoch seconds (0 when unreadable), as the store's records read it."""
    from hermes.store.kanban import _epoch

    return _epoch(value) or 0


# --- the worker's briefing (`main`'s `build_worker_context`) -------------------------------------

MAX_PRIOR_ATTEMPTS: Final = 10  # most recent runs shown in full
MAX_COMMENTS: Final = 30
MAX_FIELD: Final = 4 * 1024  # characters per summary, error, metadata or result
MAX_BODY: Final = 8 * 1024
MAX_COMMENT: Final = 2 * 1024
TERMINAL_GRACE: Final = 30  # the worker's terminal timeout stays this far under its runtime cap


def relative_age(stamp: int | None, now: int) -> str:
    """`just now` / `18m ago` / `3h ago` / `2d ago` ("" for no time): a model reads a bare date as current
    fact, an age makes it re-check stale work. A time ahead of `now` (clock skew) is `just now`."""
    if stamp is None:
        return ""
    delta = now - stamp
    if delta < 60:
        return "just now"
    if delta < 3600:
        return f"{delta // 60}m ago"
    if delta < 86400:
        return f"{delta // 3600}h ago"
    return f"{delta // 86400}d ago"


def _cap(text: str | None, limit: int = MAX_FIELD) -> str:
    text = (text or "").strip()
    return text if len(text) <= limit else text[:limit] + f"… [truncated, {len(text) - limit} chars omitted]"


def _when(stamp: int, now: int) -> str:
    shown = time.strftime("%Y-%m-%d %H:%M", time.localtime(stamp))
    age = relative_age(stamp, now)
    return f"{shown}, {age}" if age else shown


def _metadata_line(metadata: object) -> str | None:
    if not metadata:
        return None
    try:
        return f"_metadata_: `{_cap(json.dumps(metadata, ensure_ascii=False, sort_keys=True))}`"
    except TypeError, ValueError:
        return None


def _newest[T](items: list[T], cap: int, noun: str) -> tuple[list[T], str | None]:
    omitted = max(0, len(items) - cap)
    if not omitted:
        return items, None
    plural = "s" if omitted != 1 else ""
    return items[-cap:], f"_({omitted} earlier {noun}{plural} omitted; showing most recent {cap})_"


def terminal_timeout(max_runtime: int | None, current: str | None) -> str | None:
    """The worker's raised terminal timeout when its runtime cap exceeds the current one (`main`'s
    `_worker_terminal_timeout_env`): a long command is not killed by the generic default first."""
    if max_runtime is None or max_runtime <= 0:
        return None
    wanted = max(1, max_runtime - TERMINAL_GRACE)
    try:
        existing = int(str(current).strip()) if current else 0
    except ValueError:
        existing = 0
    return None if existing >= wanted else str(wanted)


def _runs(store: KanbanStore, task: str) -> list[TaskRun]:
    return sorted(store.runs(task), key=lambda r: (r.started_at, r.id))


def worker_context(store: KanbanStore, task: TaskId, now: EpochSeconds, *, timeout: Seconds | None = None) -> str:
    """Everything a worker reads about its task, as markdown: header and body, attachments, prior attempts,
    the handoffs of finished parents, the assignee's recent work elsewhere, the comment thread. Lists keep
    their newest items and fields are capped, so a pathological board still gives a bounded prompt.
    `timeout`: the terminal timeout the worker's environment sets (`TERMINAL_TIMEOUT`), if any."""
    found = store.task(task)
    if found is None:
        raise LookupError(f"unknown task {task}")
    at = int(now)
    lines = [f"# Kanban task {found.id}: {found.title}", "", f"Assignee: {found.assignee or '(unassigned)'}"]
    lines.append(f"Status:   {found.status}")
    if found.tenant:
        lines.append(f"Tenant:   {found.tenant}")
    lines.append(f"Workspace: {found.workspace_kind} @ {found.workspace_path or '(unresolved)'}")
    if found.max_runtime_seconds is not None:
        current = None if timeout is None else f"{int(timeout)}"
        effective = terminal_timeout(found.max_runtime_seconds, current) or current
        lines.append(f"Max runtime: {found.max_runtime_seconds}s")
        if effective:
            lines.append(f"Terminal timeout: {effective}s")
    if found.branch_name:
        lines.append(f"Branch:   {found.branch_name}")
    lines.append("")
    if found.body and found.body.strip():
        lines += ["## Body", _cap(found.body, MAX_BODY), ""]
    _attachments_section(lines, attachments(store, task))
    _attempts_section(lines, store, task, at)
    _parents_section(lines, store, task, at)
    _role_section(lines, store, task, found.assignee, at)
    _comments_section(lines, store, task, at)
    return "\n".join(lines).rstrip() + "\n"


def _attachments_section(lines: list[str], found: list[Attachment]) -> None:
    if not found:
        return
    lines += [
        "## Attachments",
        "Files attached to this task. Read them with the file/terminal tools at the absolute paths below:",
    ]
    for item in found:
        size = f", {max(1, (item.size + 1023) // 1024)} KB" if item.size else ""
        kind = f", {item.content_type}" if item.content_type else ""
        lines.append(f"- `{item.filename}`{kind}{size} → `{item.stored_path}`")
    lines.append("")


def _attempts_section(lines: list[str], store: KanbanStore, task: str, now: int) -> None:
    """Closed runs (an open one is this worker's own)."""
    closed = [r for r in _runs(store, task) if r.ended_at is not None]
    shown, note = _newest(closed, MAX_PRIOR_ATTEMPTS, "attempt")
    if not shown:
        return
    first = len(closed) - len(shown) + 1
    lines.append("## Prior attempts on this task")
    if note:
        lines.append(note)
    for offset, run in enumerate(shown):
        outcome = run.outcome or run.status
        lines.append(
            f"### Attempt {first + offset} — {outcome} ({run.profile or '(unknown)'}, {_when(run.started_at, now)})"
        )
        if run.summary and run.summary.strip():
            lines.append(_cap(run.summary))
        if run.error and run.error.strip():
            lines.append(f"_error_: {_cap(run.error)}")
        meta = _metadata_line(run.metadata)
        if meta:
            lines.append(meta)
        lines.append("")


PARENT_NOTE: Final = (
    "_Handoffs from upstream tasks, captured when each parent completed (see age below). These are point-in-time"
    " snapshots, not live state — if a result drives your current work and it's not recent, re-verify against the"
    " source before acting on it as current._"
)


def _parents_section(lines: list[str], store: KanbanStore, task: str, now: int) -> None:
    """Each done parent's handoff: its newest completed run's summary and metadata, else its result."""
    wrote = False
    for parent in linked_ids(store, task)[0]:
        row = store.task(parent)
        if row is None or row.status != TaskStatus.DONE:
            continue
        completed = sorted(
            (r for r in _runs(store, parent) if r.outcome == "completed"), key=lambda r: r.started_at, reverse=True
        )
        run = completed[0] if completed else None
        if not wrote:
            lines += ["## Parent task results", PARENT_NOTE]
            wrote = True
        done = run.ended_at if run is not None and run.ended_at else (row.completed_at or None)
        age = relative_age(done, now)
        lines.append(f"### {parent}" + (f" (completed {age})" if age else ""))
        if run is not None and run.summary and run.summary.strip():
            lines.append(_cap(run.summary))
        elif row.result:
            lines.append(_cap(row.result))
        else:
            lines.append("(no result recorded)")
        meta = _metadata_line(run.metadata) if run is not None else None
        if meta:
            lines.append(meta)
        lines.append("")


def _role_section(lines: list[str], store: KanbanStore, task: str, assignee: str | None, now: int) -> None:
    """The assignee's five newest completed runs on other tasks: continuity of role without memory files."""
    if not assignee:
        return

    def read(conn: sqlite3.Connection) -> list[tuple[object, ...]]:
        return [
            tuple(r)
            for r in conn.execute(
                "SELECT t.id, t.title, r.summary, r.ended_at FROM task_runs r JOIN tasks t ON r.task_id = t.id"
                " WHERE r.profile = ? AND r.task_id != ? AND r.outcome = 'completed' ORDER BY r.ended_at DESC LIMIT 5",
                (assignee, task),
            ).fetchall()
        ]

    rows = store.db.read(read)
    if not rows:
        return
    lines.append(f"## Recent work by @{assignee}")
    for ident, title, summary, ended in rows:
        text = (str(summary) if summary is not None else "").strip().splitlines()
        first = text[0][:200] if text else ""
        lines.append(f"- {ident} — {title} ({_when(_stamp(ended), now)}): {first or '(no summary)'}")
    lines.append("")


def _comments_section(lines: list[str], store: KanbanStore, task: str, now: int) -> None:
    """The newest comments, each framed as a worker's comment so an author name such as `hermes-system`
    is never read as a directive (`main` #22452)."""
    shown, note = _newest(store.comments(task), MAX_COMMENTS, "comment")
    if not shown:
        return
    lines.append("## Comment thread")
    if note:
        lines.append(note)
    for comment in shown:
        author = (comment.author or "").replace("`", "")
        lines += [
            f"comment from worker `{author}` at {_when(comment.created_at, now)}:",
            _cap(comment.body, MAX_COMMENT),
        ]
        lines.append("")


# --- whose workspace is it (`kanban gc`) ----------------------------------------------------------------

TERMINAL: Final = ("done", "archived", "failed", "cancelled")


def live_workspaces(store: KanbanStore, besides: TaskId | None = None) -> list[str]:
    """The workspace paths (as stored) of the board's tasks that are not finished, `besides` excepted."""

    def read(conn: sqlite3.Connection) -> list[str]:
        rows = conn.execute(
            "SELECT workspace_path FROM tasks WHERE workspace_path IS NOT NULL AND id != ?"
            f" AND status NOT IN ({','.join('?' for _ in TERMINAL)})",
            (besides or "", *TERMINAL),
        ).fetchall()
        return [str(r[0]) for r in rows if r[0]]

    return store.db.read(read)


def live_workspaces_in(path: Path) -> list[str]:
    """`live_workspaces` of another board's file, read-only (never created, never upgraded)."""
    conn = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True, timeout=1.0)
    try:
        rows = conn.execute(
            "SELECT workspace_path FROM tasks WHERE workspace_path IS NOT NULL"
            f" AND status NOT IN ({','.join('?' for _ in TERMINAL)})",
            TERMINAL,
        ).fetchall()
        return [str(r[0]) for r in rows if r[0]]
    finally:
        conn.close()


__all__ = [
    "ATTACHMENT_COLUMNS",
    "TERMINAL",
    "Attachment",
    "BoardEvent",
    "Linked",
    "Neighbours",
    "Recipient",
    "Subscription",
    "attachment",
    "attachment_of",
    "attachments",
    "delivery_metadata",
    "events_after",
    "last_event_id",
    "latest_summary",
    "linked_ids",
    "live_workspaces",
    "live_workspaces_in",
    "neighbours",
    "relative_age",
    "stored_order",
    "subscriptions",
    "terminal_timeout",
    "worker_context",
    "worker_fingerprint",
]
