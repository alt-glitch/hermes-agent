"""Move the portable rows of one board into a new database.

A read transaction includes uncheckpointed WAL pages on a live board. The destination is always
a fresh schema. Neither a trigger in an imported database nor deleted subscription data in a
freelist page can cross this boundary.
"""

import json
import sqlite3
import time
from contextlib import closing
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from hermes.core.ids import task_id
from hermes.store.kanban import open_board

_TABLES = {
    "tasks": {"id", "status", "title", "created_at"},
    "task_links": {"parent_id", "child_id"},
    "task_comments": {"id", "task_id", "author", "body", "created_at"},
    "task_events": {"id", "task_id", "kind", "created_at"},
    "task_runs": {"id", "task_id", "status", "started_at"},
    "task_attachments": {"id", "task_id", "stored_path", "filename", "created_at"},
}
_CLAIM = {"claim_lock", "claim_expires", "worker_pid", "worker_started_at"}
_BINDING = {"workspace_path", "branch_name", "project_id", "session_id", "current_run_id"}
_EVENT_LOCAL = _CLAIM | _BINDING | {"pid", "lock", "worker_session_id", "stored_path"}
_ACTIVE = {"ready", "running", "todo", "scheduled", "review"}


@dataclass
class Transfer:
    counts: dict[str, int] = field(default_factory=dict)
    parked: set[str] = field(default_factory=set)
    missing: int = 0


def _clean(table: str, row: dict[str, Any], now: int, stage: Path, target: Path | None, result: Transfer) -> bool:
    if table == "tasks":
        key = task_id(row["id"])
        row.update(dict.fromkeys(_CLAIM | _BINDING))
        row.update(last_heartbeat_at=None, last_failure_error=None, consecutive_failures=0)
        if row["status"] == "running":
            row["status"] = "ready"
        if target and row.get("workspace_kind") in {"dir", "worktree"} and row["status"] in _ACTIVE:
            result.parked.add(key)
            row["status"] = "triage"
    elif table == "task_runs":
        row.update(dict.fromkeys(_CLAIM))
        if row["status"] == "running":
            row.update(status="released", last_heartbeat_at=None, outcome=row.get("outcome") or "reclaimed",
                       ended_at=row.get("ended_at") or now)
    elif table == "task_events" and row.get("payload"):
        try:
            payload = json.loads(row["payload"])
        except (ValueError, TypeError):
            return True  # Legacy event text.
        if isinstance(payload, dict) and _EVENT_LOCAL.intersection(payload):
            row["payload"] = json.dumps({k: v for k, v in payload.items() if k not in _EVENT_LOCAL})
    elif table == "task_attachments":
        key = task_id(row["task_id"])
        name = Path(str(row["stored_path"]).replace("\\", "/")).name
        if not name or name == ".." or ":" in name or Path(key).drive:
            raise ValueError("invalid attachment file name")
        if target:
            local = Path("attachments") / key / name
            if not (stage / local).is_file():
                result.missing += 1
                return False
            row["stored_path"] = str(target / local)
        else:
            row["stored_path"] = name
    return True


def _copy(source: sqlite3.Connection, dest: sqlite3.Connection, stage: Path, target: Path | None) -> Transfer:
    result = Transfer()
    now = int(time.time())
    kinds = {row["name"]: row["type"] for row in source.execute("PRAGMA table_list")}
    if kinds.get("tasks") != "table":
        raise ValueError("archive database has no tasks table")
    for table in _TABLES:
        if table not in kinds:  # A board exported before attachments or run history.
            continue
        if kinds[table] != "table":
            raise ValueError(f"invalid board table {table!r}")
        # Only use column names from our own schema in the query.
        available = {item["name"] for item in source.execute(f"PRAGMA table_info({table})")}
        if not _TABLES[table].issubset(available):
            raise ValueError(f"missing columns in board table {table!r}")
        cols = [item[1] for item in dest.execute(f"PRAGMA table_info({table})") if item[1] in available]
        names = ",".join(cols)
        insert = f"INSERT INTO {table} ({names}) VALUES ({','.join('?' * len(cols))})"
        for record in source.execute(f"SELECT {names} FROM {table}"):
            row = dict(record)
            if _clean(table, row, now, stage, target, result):
                dest.execute(insert, tuple(row[col] for col in cols))
    if target:
        for (key,) in dest.execute("SELECT id FROM tasks"):
            data = json.dumps({"board": target.name, "parked": key in result.parked})
            dest.execute(
                "INSERT INTO task_events (task_id, kind, payload, created_at) VALUES (?, 'imported', ?, ?)",
                (key, data, now),
            )
    for table in _TABLES:
        result.counts[table] = dest.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
    return result


def transfer(source: Path, stage: Path, *, target: Path | None = None) -> Transfer:
    """Build stage/kanban.db, relocating attachments on import to the final board directory."""
    uri = source.resolve().as_uri() + "?mode=ro" + ("&immutable=1" if target else "")
    with closing(sqlite3.connect(uri, uri=True)) as src, closing(open_board(stage / "kanban.db")) as board:
        src.row_factory = sqlite3.Row
        src.execute("PRAGMA trusted_schema = OFF")
        src.execute("BEGIN")
        return board.db.write(lambda dest: _copy(src, dest, stage, target))
