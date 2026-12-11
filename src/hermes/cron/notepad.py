"""A job's notepad: durable key/value notes carried across its runs, in `<home>/cron/notepad.db`
(`main`'s table `cron_notepad`, unchanged). The user writes it (`hermes cron notepad`, or the job's
own terminal calls); each run's message carries it (`section`). Caps are `main`'s: a key of 128
characters, a value of 16 KiB, 64 KiB per job; a write past them changes nothing.
"""
from __future__ import annotations

import contextlib
import sqlite3
from collections.abc import Generator
from dataclasses import dataclass
from pathlib import Path

MAX_KEY_CHARS = 128
MAX_VALUE_BYTES = 16 * 1024
MAX_JOB_BYTES = 64 * 1024
_SCHEMA = ("CREATE TABLE IF NOT EXISTS cron_notepad (job_id TEXT NOT NULL, key TEXT NOT NULL, value TEXT NOT NULL, "
           "updated_at TEXT NOT NULL, PRIMARY KEY (job_id, key))")


@dataclass(frozen=True, slots=True)
class Note:
    key: str
    value: str
    updated_at: str


@contextlib.contextmanager
def _open(path: Path, *, create: bool) -> Generator[sqlite3.Connection | None]:
    if not create and not path.exists():
        yield None
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=30, isolation_level=None)
    try:
        conn.execute("PRAGMA busy_timeout=30000")
        conn.execute(_SCHEMA)
        conn.execute("BEGIN IMMEDIATE")
        yield conn
        conn.execute("COMMIT")
    except BaseException:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise
    finally:
        conn.close()


def notes(path: Path, job_id: str) -> list[Note]:
    with _open(path, create=False) as conn:
        if conn is None:
            return []
        rows = conn.execute("SELECT key, value, updated_at FROM cron_notepad WHERE job_id=? ORDER BY key",
                            (job_id,)).fetchall()
    return [Note(*row) for row in rows]


def get(path: Path, job_id: str, key: str) -> str | None:
    return next((n.value for n in notes(path, job_id) if n.key == key), None)


def put(path: Path, job_id: str, key: str, value: str, now: str) -> None:
    """ValueError (nothing written) when the key or value is empty or past a cap."""
    if not job_id:
        raise ValueError("job_id must be non-empty")
    if not key:
        raise ValueError("key must be non-empty")
    if len(key) > MAX_KEY_CHARS:
        raise ValueError(f"key too long (max {MAX_KEY_CHARS} characters)")
    if len(value.encode()) > MAX_VALUE_BYTES:
        raise ValueError(f"value too large (max {MAX_VALUE_BYTES} bytes per key)")
    with _open(path, create=True) as conn:
        assert conn is not None
        (others,) = conn.execute("SELECT COALESCE(SUM(LENGTH(CAST(key AS BLOB)) + LENGTH(CAST(value AS BLOB))), 0) "
                                 "FROM cron_notepad WHERE job_id=? AND key<>?", (job_id, key)).fetchone()
        if int(others) + len(key.encode()) + len(value.encode()) > MAX_JOB_BYTES:
            raise ValueError(f"notepad full: job '{job_id}' would exceed {MAX_JOB_BYTES} bytes total; "
                             "delete unused keys first")
        conn.execute("INSERT INTO cron_notepad (job_id, key, value, updated_at) VALUES (?, ?, ?, ?) "
                     "ON CONFLICT(job_id, key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at",
                     (job_id, key, value, now))


def delete(path: Path, job_id: str, key: str) -> bool:
    with _open(path, create=False) as conn:
        return conn is not None and conn.execute("DELETE FROM cron_notepad WHERE job_id=? AND key=?",
                                                 (job_id, key)).rowcount > 0


def section(path: Path, job_id: str) -> str:
    """`main`'s prompt section; empty for an empty notepad, so the message is unchanged then."""
    found = notes(path, job_id)
    if not found:
        return ""
    lines = "\n".join(f"- {n.key}: {n.value}" for n in found)
    return ("## Job notepad (persistent across runs)\n"
            "This durable scratchpad survives between scheduled runs of this job. Update it via the CLI, e.g.:\n"
            f"`hermes cron notepad {job_id} set <key> <value>` (also: get/delete/list; "
            f"`hermes cron notepad {job_id} delete <key>` removes an entry).\n\n{lines}\n\n")
