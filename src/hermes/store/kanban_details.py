"""What a task's detail views read beyond its own rows: its direct neighbours in the dependency graph,
the newest run summary, and the recorded worker fingerprint (`kanban show`, `kanban diagnostics`).

Read-only; every answer is a typed value, in `main`'s order (`hermes_cli/kanban_db.py`: `parent_ids`,
`child_ids`, `task_graph_contexts`, `latest_summary`).
"""

import sqlite3
from collections.abc import Sequence
from dataclasses import dataclass

from hermes.store.kanban import KanbanStore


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


__all__ = ["Linked", "Neighbours", "latest_summary", "linked_ids", "neighbours", "stored_order", "worker_fingerprint"]
