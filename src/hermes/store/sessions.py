"""Sessions and their messages in `state.db`, on schema v36.

Users' files must keep opening in every Hermes that reads them, so a fresh file starts with what
any reader of v36 expects (schema text, version row, provenance and "already done" markers), and
rows carry what listing and resuming need. Triggers in the schema fill the derived
columns (message uids, display order, lineage, full-text index).
"""
from __future__ import annotations

import datetime
import hashlib
import json
import sqlite3
import uuid
from collections.abc import Sequence
from pathlib import Path

from hermes.store.db import SCHEMA_VERSION, Database
from hermes.store.records import MessageRecord, SessionRecord, StoredSession, UsageDelta

FTS_STORAGE_VERSION = 3


def open_state(home_path: Path) -> Database:
    return Database.open(home_path / "state.db", "state.sql", _init_state)


def _init_state(conn: sqlite3.Connection) -> None:
    """The rows a fresh file starts with: it has no older rows to backfill or repair, so those
    markers start done."""
    generation = uuid.uuid4().hex
    conn.execute("INSERT INTO schema_version (version) VALUES (?)", (SCHEMA_VERSION,))
    conn.executemany("INSERT OR IGNORE INTO state_meta (key, value) VALUES (?, ?)", [
        ("store_instance_id", str(uuid.uuid4())),
        ("store_created_at_utc", datetime.datetime.now(datetime.UTC).isoformat()),
        ("message_uid_backfill", "1"),
        ("legacy_refusal_repair", "1"),
        ("fts_storage_version", str(FTS_STORAGE_VERSION)),
        ("db_file_generation", generation),
    ])
    conn.execute(f"PRAGMA application_id={(int(generation[:8], 16) & 0x7FFFFFFF) or 1}")


def text_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


class SessionStore:
    def __init__(self, db: Database) -> None:
        self.db = db

    def create(self, record: SessionRecord, first: MessageRecord) -> int:
        """The session row and its first message in one transaction: a session never exists
        without the message that started it. Returns the message's id."""
        prompt_hash, tools_hash = text_hash(record.system_prompt), text_hash(record.tool_surface)

        def insert(conn: sqlite3.Connection) -> int:
            conn.executemany("INSERT OR IGNORE INTO system_prompts (hash, prompt) VALUES (?, ?)",
                             [(prompt_hash, record.system_prompt), (tools_hash, record.tool_surface)])
            conn.execute(
                "INSERT INTO sessions (id, source, created_source, user_id, model, model_config, system_prompt_hash,"
                " started_at, cwd, billing_provider, billing_base_url, profile_name, tool_names, last_activity_at,"
                " parent_session_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (record.id, record.source, record.source, record.user_id, record.model,
                 json.dumps(dict(record.model_config)) if record.model_config else None, prompt_hash,
                 record.started_at, record.cwd, record.billing_provider, record.billing_base_url,
                 record.profile_name, tools_hash, record.started_at, record.parent_session_id))
            return _insert_message(conn, record.id, first, None)

        return self.db.write(insert)

    def append(self, session_id: str, message: MessageRecord, usage: UsageDelta | None = None) -> int:
        """One row, and the usage of the model call that produced it, in one transaction."""
        return self.db.write(lambda conn: _insert_message(conn, session_id, message, usage))

    def replace_active(self, session_id: str, rows: Sequence[MessageRecord], system_prompt: str,
                       tool_surface: str) -> None:
        """Compaction in place, in one transaction: the active rows are archived (`compacted`, kept
        for display and search), *rows* become the active history, and the session points at its
        new prompt and tools[]."""
        prompt_hash, tools_hash = text_hash(system_prompt), text_hash(tool_surface)

        def change(conn: sqlite3.Connection) -> None:
            conn.execute("UPDATE messages SET active = 0, compacted = 1 WHERE session_id = ? AND active = 1",
                         (session_id,))
            for row in rows:
                _insert_message(conn, session_id, row, None)
            conn.executemany("INSERT OR IGNORE INTO system_prompts (hash, prompt) VALUES (?, ?)",
                             [(prompt_hash, system_prompt), (tools_hash, tool_surface)])
            conn.execute("UPDATE sessions SET system_prompt_hash = ?, tool_names = ? WHERE id = ?",
                         (prompt_hash, tools_hash, session_id))

        self.db.write(change)

    def end(self, session_id: str, reason: str, at: float) -> bool:
        """Mark the session ended; the first reason wins. False when it had already ended."""
        def change(conn: sqlite3.Connection) -> bool:
            cursor = conn.execute("UPDATE sessions SET ended_at = ?, end_reason = ? WHERE id = ? AND ended_at IS NULL",
                                  (at, reason, session_id))
            return cursor.rowcount == 1

        return self.db.write(change)

    def load(self, session_id: str) -> StoredSession | None:
        """The session to continue, or None when there is no such id. The prompt and tools[] are the
        pinned bytes; a prompt stored inline (older rows) is read from the row itself."""
        def query(conn: sqlite3.Connection) -> StoredSession | None:
            row = conn.execute(
                "SELECT s.source, s.model, s.cwd, COALESCE(p.prompt, s.system_prompt, ''), COALESCE(t.prompt, '')"
                " FROM sessions s LEFT JOIN system_prompts p ON p.hash = s.system_prompt_hash"
                " LEFT JOIN system_prompts t ON t.hash = s.tool_names WHERE s.id = ?", (session_id,)).fetchone()
            if row is None:
                return None
            return StoredSession(session_id, *row, messages=_messages(conn, session_id))

        return self.db.read(query)


def _messages(conn: sqlite3.Connection, session_id: str) -> tuple[MessageRecord, ...]:
    rows = conn.execute(
        "SELECT role, content, timestamp, tool_calls, tool_call_id, tool_name, finish_reason, reasoning"
        " FROM messages WHERE session_id = ? AND active = 1 ORDER BY id", (session_id,)).fetchall()
    return tuple(MessageRecord(role, content, timestamp, tuple(json.loads(calls)) if calls else (), call_id, name,
                               finish, reasoning)
                 for role, content, timestamp, calls, call_id, name, finish, reasoning in rows)


def _insert_message(conn: sqlite3.Connection, session_id: str, message: MessageRecord,
                    usage: UsageDelta | None) -> int:
    calls = json.dumps([dict(call) for call in message.tool_calls]) if message.tool_calls else None
    cursor = conn.execute(
        "INSERT INTO messages (session_id, role, content, tool_call_id, tool_calls, tool_name, timestamp,"
        " finish_reason, reasoning) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (session_id, message.role, message.content, message.tool_call_id, calls, message.tool_name,
         message.timestamp, message.finish_reason, message.reasoning))
    usage = usage or UsageDelta()
    conn.execute(
        "UPDATE sessions SET message_count = message_count + 1, tool_call_count = tool_call_count + ?,"
        " last_activity_at = ?, api_call_count = api_call_count + ?, input_tokens = input_tokens + ?,"
        " output_tokens = output_tokens + ?, cache_read_tokens = cache_read_tokens + ?,"
        " reasoning_tokens = reasoning_tokens + ? WHERE id = ?",
        (len(message.tool_calls), message.timestamp, usage.api_calls, usage.input_tokens, usage.output_tokens,
         usage.cache_read_tokens, usage.reasoning_tokens, session_id))
    return int(cursor.lastrowid or 0)
