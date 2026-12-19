"""Kanban notification cursors on the board. A chat and each of its threads have distinct subscriptions."""

import json
import sqlite3
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field

from hermes.core.ids import TaskId
from hermes.core.json import JsonMapping
from hermes.store.db import Database
from hermes.store.kanban import TaskEvent

_MODES = ("notify", "notify+wake", "wake")
_KEY = "task_id=? AND platform=? AND chat_id=? AND thread_id=?"
_EVENTS = (
    "completed",
    "blocked",
    "gave_up",
    "crashed",
    "timed_out",
    "status",
    "archived",
    "unblocked",
    "block_loop_detected",
    "review_requested",
    "changes_requested",
)


type Scalars = dict[str, str | int | float | bool]


def _metadata(raw: object) -> Scalars:
    """A stored JSON object's string, number and boolean fields; anything else is dropped."""
    try:
        decoded = json.loads(raw) if isinstance(raw, str) else raw
    except ValueError:
        return {}
    if not isinstance(decoded, Mapping):
        return {}
    return {k: v for k, v in decoded.items() if isinstance(k, str) and isinstance(v, (str, int, float, bool))}


def _paths(raw: object) -> tuple[str, ...]:
    """A stored event's `artifacts`: its non-blank strings."""
    try:
        decoded = json.loads(raw) if isinstance(raw, str) else raw
    except ValueError:
        return ()
    found = decoded.get("artifacts") if isinstance(decoded, Mapping) else None
    return tuple(a.strip() for a in found if isinstance(a, str) and a.strip()) if isinstance(found, list) else ()


_BLANK_IS_NULL = ("user_id", "user_id_alt", "notifier_profile")  # stored NULL when "", read back as ""


@dataclass(frozen=True, slots=True)
class Target:
    """Where a task's events go. An empty user id or notifier profile is an unknown one (NULL in the table,
    as main stores it). `chat_type` and `delivery_mode` of None keep what an existing subscription has (a new one
    is a DM in `notify` mode, `notify+wake` for the API server)."""

    platform: str
    chat_id: str
    thread_id: str = ""
    user_id: str = ""
    user_id_alt: str = ""
    chat_type: str | None = None
    notifier_profile: str = ""
    delivery_mode: str | None = None
    delivery_metadata: JsonMapping = field(default_factory=dict)

    def key(self, task: str) -> tuple[str, str, str, str]:
        return task, self.platform, self.chat_id, self.thread_id


@dataclass(frozen=True, slots=True)
class Subscription:
    task_id: str
    target: Target
    created_at: int
    last_event_id: int
    last_ping_event_id: int


@dataclass(frozen=True, slots=True)
class Delivery:
    sub: Subscription
    title: str
    event: TaskEvent
    result: str = ""                    # the task's `result`, and the event's `artifacts` (paths): a finished
    artifacts: tuple[str, ...] = ()     # task's files are sent after its notice


def _row(row: sqlite3.Row) -> Subscription:
    values = dict(row)
    values["delivery_metadata"] = _metadata(values["delivery_metadata"])
    values.update({k: values[k] or "" for k in _BLANK_IS_NULL})
    key, created, last, ping = (values.pop(k) for k in ("task_id", "created_at", "last_event_id", "last_ping_event_id"))
    return Subscription(key, Target(**values), created, last, ping)


def inherit(conn: sqlite3.Connection, child: TaskId, parents: Iterable[TaskId], now: int) -> None:
    """A creator or parent that receives progress also receives the follow-up's future events."""
    for parent in dict.fromkeys(parents):
        conn.execute(
            "INSERT OR IGNORE INTO kanban_notify_subs "
            "(task_id,platform,chat_id,thread_id,user_id,user_id_alt,chat_type,notifier_profile,"
            "delivery_mode,delivery_metadata,created_at,last_event_id) "
            "SELECT ?,platform,chat_id,thread_id,user_id,user_id_alt,COALESCE(chat_type,'dm'),notifier_profile,"
            "COALESCE(delivery_mode,'notify'),delivery_metadata,?,"
            "COALESCE((SELECT MAX(id) FROM task_events WHERE task_id=?),0) "
            "FROM kanban_notify_subs WHERE task_id=?",
            (child, now, child, parent),
        )


class Subscriptions:
    def __init__(self, db: Database) -> None:
        self.db = db

    def subscriptions(self, task: str | None = None) -> list[Subscription]:
        def read(conn: sqlite3.Connection) -> list[Subscription]:
            cursor = conn.cursor()
            cursor.row_factory = sqlite3.Row
            if task is None:
                cursor.execute("SELECT * FROM kanban_notify_subs")
            else:
                cursor.execute("SELECT * FROM kanban_notify_subs WHERE task_id=?", (task,))
            return [_row(row) for row in cursor]

        return self.db.read(read)

    def add(self, task: TaskId, target: Target, now: int, *, automatic: bool = False) -> bool:
        if not target.platform.strip() or not target.chat_id.strip():
            raise ValueError("platform and chat id are required")

        def change(conn: sqlite3.Connection) -> bool:
            if not conn.execute("SELECT 1 FROM tasks WHERE id=?", (task,)).fetchone():
                return False
            key = target.key(task)
            old = conn.execute(f"SELECT delivery_metadata FROM kanban_notify_subs WHERE {_KEY}", key).fetchone()
            if automatic and old:
                return True
            metadata = _metadata(old[0]) if old else {}
            metadata.update(_metadata(target.delivery_metadata))
            if target.chat_type:
                metadata["chat_type"] = target.chat_type
            mode = target.delivery_mode if target.delivery_mode in _MODES else None
            initial = mode or ("notify+wake" if target.platform == "api_server" else "notify")
            conn.execute(
                "INSERT INTO kanban_notify_subs "
                "(task_id,platform,chat_id,thread_id,user_id,user_id_alt,chat_type,notifier_profile,"
                "delivery_mode,delivery_metadata,created_at,last_event_id) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,COALESCE((SELECT MAX(id) FROM task_events WHERE task_id=?),0)) "
                "ON CONFLICT(task_id,platform,chat_id,thread_id) DO UPDATE SET "
                "user_id=COALESCE(NULLIF(user_id,''),excluded.user_id),"
                "user_id_alt=COALESCE(NULLIF(user_id_alt,''),excluded.user_id_alt),"
                "chat_type=COALESCE(?,chat_type),notifier_profile=COALESCE(NULLIF(notifier_profile,''),"
                "excluded.notifier_profile),delivery_mode=COALESCE(?,delivery_mode),"
                "delivery_metadata=excluded.delivery_metadata",
                (
                    *key,
                    target.user_id or None,
                    target.user_id_alt or None,
                    target.chat_type or "dm",
                    target.notifier_profile or None,
                    initial,
                    json.dumps(metadata) if metadata else None,
                    now,
                    task,
                    target.chat_type,
                    mode,
                ),
            )
            return True

        return self.db.write(change)

    def remove(self, task: TaskId, target: Target) -> bool:
        return self.db.write(
            lambda conn: conn.execute(f"DELETE FROM kanban_notify_subs WHERE {_KEY}", target.key(task)).rowcount == 1
        )

    def pending(self, profile: str, *, legacy: bool = False) -> list[Delivery]:
        """Read the oldest deliverable event per matching route. Leave absent platforms' cursors alone."""

        def read(conn: sqlite3.Connection) -> list[Delivery]:
            cursor = conn.cursor()
            cursor.row_factory = sqlite3.Row
            cursor.execute(
                "SELECT s.* FROM kanban_notify_subs s WHERE (notifier_profile=? OR "
                "(? AND COALESCE(notifier_profile,'')='')) AND EXISTS "
                "(SELECT 1 FROM task_events e WHERE e.task_id=s.task_id AND e.id>s.last_event_id)",
                (profile, legacy),
            )
            rows = []
            marks = ",".join("?" for _ in _EVENTS)
            for row in cursor:
                sub = _row(row)
                event = conn.execute(
                    f"SELECT t.title,e.id,e.kind,e.payload,e.created_at,e.run_id,t.result FROM task_events e "
                    f"JOIN tasks t ON t.id=e.task_id WHERE e.task_id=? AND e.id>? AND e.kind IN ({marks}) "
                    "ORDER BY e.id LIMIT 1",
                    (sub.task_id, sub.last_event_id, *_EVENTS),
                ).fetchone()
                if event:
                    title, key, kind, payload, stamp, run, result = event
                    rows.append(Delivery(sub, title, TaskEvent(key, sub.task_id, kind, _metadata(payload), stamp, run),
                                         result or "", _paths(payload)))
            return rows

        return self.db.read(read)

    def reserve(self, delivery: Delivery) -> bool:
        sub = delivery.sub

        def change(conn: sqlite3.Connection) -> bool:
            cursor = conn.cursor()
            cursor.row_factory = sqlite3.Row
            key = sub.target.key(sub.task_id)
            row = cursor.execute(f"SELECT * FROM kanban_notify_subs WHERE {_KEY}", key).fetchone()
            if row is None or _row(row) != sub:
                return False
            conn.execute(f"UPDATE kanban_notify_subs SET last_event_id=? WHERE {_KEY}", (delivery.event.id, *key))
            return True

        return self.db.write(change)

    def acknowledge_ping(self, delivery: Delivery) -> None:
        self._finish(delivery, rewind=False)

    def retry(self, delivery: Delivery) -> None:
        self._finish(delivery, rewind=True)

    def _finish(self, delivery: Delivery, *, rewind: bool) -> None:
        sub = delivery.sub

        def change(conn: sqlite3.Connection) -> None:
            update = "last_event_id=?" if rewind else "last_ping_event_id=MAX(last_ping_event_id,?)"
            conn.execute(
                f"UPDATE kanban_notify_subs SET {update} WHERE {_KEY} AND created_at=? AND last_event_id=?",
                (
                    sub.last_event_id if rewind else delivery.event.id,
                    *sub.target.key(sub.task_id),
                    sub.created_at,
                    delivery.event.id,
                ),
            )

        self.db.write(change)

    def purge(self, before: int) -> int:
        return self.db.write(
            lambda conn: (
                conn.execute(
                    "DELETE FROM kanban_notify_subs WHERE task_id IN (SELECT t.id FROM tasks t "
                    "WHERE t.status IN ('done','blocked') AND COALESCE((SELECT MAX(e.created_at) FROM task_events e "
                    "WHERE e.task_id=t.id),t.completed_at,t.created_at)<?)",
                    (before,),
                ).rowcount
            )
        )
