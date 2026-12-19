"""Sessions and their messages in `state.db`, on `main`'s schema 35.

Users' files must keep opening in every Hermes that reads them, so a fresh file starts with what
any reader of it expects (schema text, version row, provenance and "already done" markers), and
rows carry what listing and resuming need. Triggers in the schema fill the derived
columns (message uids, display order, full-text index); lineage is computed (`lineage`).
"""

import datetime
import hashlib
import json
import re
import sqlite3
import tempfile
import uuid
from collections.abc import Generator, Mapping, Sequence
from contextlib import closing, contextmanager
from copy import copy
from dataclasses import dataclass, replace
from enum import StrEnum
from pathlib import Path
from typing import Any

from hermes.core.ids import SessionId
from hermes.core.json import JsonObject, as_int, as_object, as_str
from hermes.core.units import EpochSeconds
from hermes.store import lineage, queries, repair, retirement, skill_turns
from hermes.store.admissions import finish_run, record_run
from hermes.store.bot_chat import TITLE as BOT_CHAT_TITLE
from hermes.store.db import Database, SchemaMismatch, StoreError, UnsafeLink, inspect_database, upgrade_existing
from hermes.store.migrate import UpgradeRefused, UpgradeReport, upgrade
from hermes.store.queries import (
    Archived,
    Filter,
    Hidden,
    MinMessages,
    Pinned,
    SessionQuery,
    Sort,
    Sources,
    Standalone,
)
from hermes.store.records import (
    ChatColumns,
    CompactionGuard,
    MessageRecord,
    SessionRecord,
    StoredSession,
    UsageAnchor,
    UsageDelta,
    decode_metadata,
    pinned_effort,
)
from hermes.store.retirement import RETIRED_PREFIX as RETIRED_PREFIX
from hermes.store.retirement import DeleteRefused
from hermes.store.state_indexes import add as add_state_indexes
from hermes.store.state_upgrade import MAIN_VERSION as SCHEMA_VERSION
from hermes.store.state_upgrade import plan as upgrade_plan
from hermes.store.state_upgrade_steps import history_columns_present

TYPE_CHECKING = False
if TYPE_CHECKING:
    from hermes.store import session_dump

FTS_STORAGE_VERSION = 3

STABLE_PROMPT_CHARS = "_stable_prompt_chars"
"""`sessions.model_config` key: how many leading characters of the pinned prompt are its stable tier (the head the
Messages wire marks as a cache breakpoint of its own), so a resumed conversation keeps that breakpoint. Read only
while `STABLE_PROMPT_OF` names the pinned prompt: a re-pin that does not measure it (compaction, adopting a cron
result) leaves the length stale, and a stale length is ignored."""
STABLE_PROMPT_OF = "_stable_prompt_of"   # the hash of the prompt STABLE_PROMPT_CHARS measured


def stable_prompt(prompt: str, chars: int) -> JsonObject:
    """The `model_config` keys recording that *prompt*'s stable tier is its first *chars* characters."""
    return {STABLE_PROMPT_CHARS: chars, STABLE_PROMPT_OF: text_hash(prompt)}


def open_state(home_path: Path) -> Database:
    """The profile's `state.db` for writing, created when missing; a file an older Hermes wrote is
    brought up to date first (`state_upgrade`), with a copy kept in `<home>/backups/state/`. A damaged
    file is repaired once first, as `main` repairs one its writer meets (`store.repair.heal_on_open`)."""
    path = home_path / "state.db"

    def opened() -> Database:
        return Database.open(path, "state.sql", _init_state, upgrade_plan(path), SCHEMA_VERSION,
                             backup_dir=home_path / "backups" / "state", private=True)

    try:
        return opened()
    except UnsafeLink:
        raise  # refused before SQLite opened anything: not damage
    except sqlite3.DatabaseError as error:
        if not repair.heal_on_open(path, error):
            raise
    return opened()


def upgrade_state(home_path: Path, *, keep_backup: bool = True) -> UpgradeReport:
    """The store's upgrade of a `state.db` an older Hermes wrote, run now (`hermes sessions repair` on such a
    file): the copy first unless *keep_backup* is False, then each missing step."""
    path = home_path / "state.db"
    with closing(sqlite3.connect(path, timeout=5, isolation_level=None, check_same_thread=False)) as conn:
        conn.execute("PRAGMA busy_timeout=5000")
        try:
            return upgrade(path, upgrade_plan(path), conn=conn,
                           backup_dir=home_path / "backups" / "state" if keep_backup else None)
        except UpgradeRefused as refused:
            raise SchemaMismatch(str(refused)) from refused


def create_state(path: Path) -> Database:
    """A new `state.db` of this Hermes's schema at *path* (any name: `sessions recover` writes its output there),
    owner-only like the profile's own (`main`'s StoreHolder secures every store it opens)."""
    return Database.open(path, "state.sql", _init_state, upgrade_plan(path), SCHEMA_VERSION, private=True)


def open_temporary_state() -> Database:
    """A private conversation for one review. The session owns its sole SQLite connection."""
    path = Path(":memory:")
    return Database.open(path, "state.sql", _init_state, upgrade_plan(path), SCHEMA_VERSION)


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
    add_state_indexes(conn)  # what the upgrade's last step adds to an older file


def text_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


class _PricedPrefix:
    """Incremental digest of main's JSON array of (role, fingerprint) pairs.

    Only the session writing a transcript keeps one. Finalizing a copy for the
    provider's response leaves the prefix ready to extend with that response.
    """

    def __init__(self, session_id: str, rows: Sequence[MessageRecord]) -> None:
        self.session_id = session_id
        self.digest = hashlib.sha256(b"[")
        self.count = 0
        self.role = self.last = ""
        for row in rows:
            self.add(row)

    def add(self, row: MessageRecord) -> None:
        self.role, self.last = row.role, _fingerprint(row)
        if self.count:
            self.digest.update(b",")
        self.digest.update(json.dumps([self.role, self.last], separators=(",", ":")).encode())
        self.count += 1

    def extended(self, row: MessageRecord) -> _PricedPrefix:
        """Prepare before the write. The current digest survives a rolled-back append."""
        result = copy(self)
        result.digest = self.digest.copy()
        result.add(row)
        return result

    def anchor(self, usage: UsageDelta, answer: str) -> str:
        digest = self.digest.copy()
        digest.update(b"]")
        return json.dumps({"base_count": self.count, "base_prefix_fp": digest.hexdigest(),
                           "base_last_role": self.role, "base_last_fp": self.last,
                           # the whole prompt, as `main`'s anchor (`usage.prompt_tokens`): the cache's part included
                           "prompt_tokens": usage.input_tokens + usage.cache_read_tokens + usage.cache_write_tokens,
                           "completion_tokens": usage.output_tokens,
                           "answer_fp": answer})


class SessionStore:
    def __init__(self, db: Database) -> None:
        self.db = db
        self._pricing: _PricedPrefix | None = None

    def track_usage(self, session_id: str, rows: Sequence[MessageRecord]) -> None:
        """Start at the exact transcript handed to this writer, before any requests."""
        self._pricing = _PricedPrefix(session_id, rows)

    def create(self, record: SessionRecord, first: MessageRecord) -> int:
        """The session row and its first message in one transaction: a session never exists
        without the message that started it. Returns the message's id."""
        def insert(conn: sqlite3.Connection) -> int:
            insert_session(conn, record)
            if record.cron is not None:

                record_run(conn, record.id, *record.cron)
            return insert_message(conn, record.id, first, None)

        prefix = self._pricing
        updated = prefix.extended(first) if prefix and prefix.session_id == record.id else None
        message_id = self.db.write(insert)
        if updated:
            self._pricing = updated
        return message_id

    def append(self, session_id: str, message: MessageRecord, usage: UsageDelta | None = None) -> int:
        """One row, and the usage of the model call that produced it, in one transaction."""
        prefix = self._pricing if self._pricing and self._pricing.session_id == session_id else None
        updated = prefix.extended(message) if prefix else None
        anchor = None
        if (prefix and updated and prefix.count and message.role == "assistant"
                and usage and usage.input_tokens > 0):
            anchor = prefix.anchor(usage, updated.last)

        def change(conn: sqlite3.Connection) -> int:
            # A user returning to a swept conversation restores the whole compression line.
            # An explicit archive on any segment remains the user's decision.
            if message.role == "user" and conn.execute(
                    "SELECT 1 FROM sessions WHERE id = ? AND auto_archived = 1", (session_id,)).fetchone():
                members = _lineage_of(conn, session_id)
                conn.execute("UPDATE sessions SET archived=0, auto_archived=0 WHERE auto_archived=1 "
                             "AND id IN (SELECT value FROM json_each(?))", (json.dumps(members),))
            message_id = insert_message(conn, session_id, message, usage)
            if anchor:
                # Do not overwrite malformed metadata or any unrelated session settings.
                conn.execute(
                    "UPDATE sessions SET model_config = json_set(coalesce(model_config, '{}'),"
                    " '$._usage_anchor', json(?)) WHERE id = ? AND "
                    "(model_config IS NULL OR CASE WHEN json_valid(model_config) "
                    "THEN json_type(model_config) = 'object' END)", (anchor, session_id))
            return message_id

        message_id = self.db.write(change)
        if updated:
            self._pricing = updated
        return message_id

    def compaction_input(self, session_id: str, uids: tuple[str, ...]) -> tuple[MessageRecord, ...] | None:
        """Match the writer's transcript before asking a model to summarize it. A second
        writer can edit a row without replacing its UID. Compare its content as well."""
        rows = self.db.read(lambda conn: _messages(conn, session_id))
        if tuple(row.uid for row in rows) != uids:
            return None
        prefix = self._pricing
        if (prefix and prefix.session_id == session_id
                and prefix.digest.digest() != _PricedPrefix(session_id, rows).digest.digest()):
            return None
        return rows

    def replace_active(self, session_id: str, rows: Sequence[MessageRecord], system_prompt: str,
                       tool_surface: str, *, expected: tuple[MessageRecord, ...] | None = None) -> bool:
        """Compaction in place, in one transaction: the active rows are archived (`compacted`, kept
        for display and search; one carried over into *rows* under its own uid is only deactivated,
        a superseded copy, so a reader of `active = 1 OR compacted = 1` sees it once), *rows* become
        the active history, and the session points at its new prompt and tools[]. If the input
        changed while a summary was being prepared, leave every row untouched and return False."""
        prompt_hash, tools_hash = text_hash(system_prompt), text_hash(tool_surface)
        carried = [(session_id, row.uid) for row in rows if row.uid]

        def change(conn: sqlite3.Connection) -> bool:
            if expected is not None and _messages(conn, session_id) != expected:
                return False
            conn.execute("UPDATE messages SET active = 0, compacted = 1 WHERE session_id = ? AND active = 1",
                         (session_id,))
            conn.executemany("UPDATE messages SET compacted = 0 WHERE session_id = ? AND message_uid = ?"
                             " AND compacted = 1", carried)
            for row in rows:
                insert_message(conn, session_id, row, None)
            # The counters are the active history's, as `main` sets them after a rewrite (_SET_COUNTERS_SQL): a session
            # list shows the messages the conversation now holds, not every row ever written.
            conn.execute("UPDATE sessions SET message_count = ?, tool_call_count = ? WHERE id = ?",
                         (len(rows), sum(len(row.tool_calls) for row in rows), session_id))
            conn.executemany("INSERT OR IGNORE INTO system_prompts (hash, prompt) VALUES (?, ?)",
                             [(prompt_hash, system_prompt), (tools_hash, tool_surface)])
            conn.execute("UPDATE sessions SET system_prompt_hash = ?, tool_names = ?,"
                         " model_config = CASE WHEN json_valid(model_config) THEN"
                         " json_remove(model_config, '$._usage_anchor') ELSE model_config END WHERE id = ?",
                         (prompt_hash, tools_hash, session_id))
            return True

        pricing = self._pricing
        updated = _PricedPrefix(session_id, rows) if pricing and pricing.session_id == session_id else None
        if not self.db.write(change):
            return False
        if updated:
            self._pricing = updated
        return True

    def close_lost_turn(self, session_id: SessionId, boundary: MessageRecord) -> bool:
        """`main`'s `close_discarded_turn`: a turn a dead process lost left the person's words last in *session_id*;
        *boundary* (a Hermes-authored `failed_turn` row) closes it in one transaction, so the next message is not
        joined to them and resent as context. False (nothing written) when the tail is not an open user row. The
        conversation's newest segment is closed: a key named for its first segment reaches one a compaction began."""
        def change(conn: sqlite3.Connection) -> bool:
            members = lineage.conversation(conn, session_id)
            tip = members[-1] if members else session_id
            tail = conn.execute("SELECT role FROM messages WHERE session_id = ? AND active = 1 AND role NOT IN"
                                " ('session_meta', 'system') ORDER BY id DESC LIMIT 1", (tip,)).fetchone()
            if tail is None or tail[0] != "user":
                return False
            insert_message(conn, tip, boundary, None)
            return True

        return self.db.write(change)

    def repin(self, session_id: str, system_prompt: str, tool_surface: str, stable_chars: int) -> None:
        """Point the session at a new prompt and tools[] (rebuilt for another model), stored content-addressed like
        the others, with the length of the prompt's stable head; its rows are untouched."""
        prompt_hash, tools_hash = text_hash(system_prompt), text_hash(tool_surface)

        def change(conn: sqlite3.Connection) -> None:
            conn.executemany("INSERT OR IGNORE INTO system_prompts (hash, prompt) VALUES (?, ?)",
                             [(prompt_hash, system_prompt), (tools_hash, tool_surface)])
            conn.execute("UPDATE sessions SET system_prompt = NULL, system_prompt_hash = ?, tool_names = ?,"
                         f" model_config = json_set(CASE WHEN json_valid(model_config) THEN model_config ELSE '{{}}'"
                         f" END, '$.{STABLE_PROMPT_CHARS}', ?, '$.{STABLE_PROMPT_OF}', ?) WHERE id = ?",
                         (prompt_hash, tools_hash, stable_chars, prompt_hash, session_id))

        self.db.write(change)

    def repin_tools(self, session_id: str, tool_surface: str) -> None:
        """Point the session at a new tools[] pin (a rebuild between turns), stored content-addressed like the
        others; its rows are untouched."""
        tools_hash = text_hash(tool_surface)

        def change(conn: sqlite3.Connection) -> None:
            conn.execute("INSERT OR IGNORE INTO system_prompts (hash, prompt) VALUES (?, ?)",
                         (tools_hash, tool_surface))
            conn.execute("UPDATE sessions SET tool_names = ? WHERE id = ?", (tools_hash, session_id))

        self.db.write(change)

    def compaction_guard(self, session_id: str) -> CompactionGuard:
        row = self.db.read(lambda conn: conn.execute(
            "SELECT compression_failure_cooldown_until, compression_failure_error, compression_ineffective_count,"
            " compression_recovery_deadline FROM sessions WHERE id = ?", (session_id,)).fetchone())
        if row is None:
            return CompactionGuard()
        return CompactionGuard(float(row[0] or 0.0), row[1] or "", int(row[2] or 0), float(row[3] or 0.0))

    def save_compaction_guard(self, session_id: str, guard: CompactionGuard) -> None:
        self.db.write(lambda conn: conn.execute(
            "UPDATE sessions SET compression_failure_cooldown_until = ?, compression_failure_error = ?,"
            " compression_ineffective_count = ?, compression_recovery_deadline = ? WHERE id = ?",
            (guard.cooldown_until or None, guard.cooldown_error or None, guard.ineffective,
             guard.recovery_deadline or None, session_id)))

    def end(self, session_id: SessionId, reason: str, at: EpochSeconds) -> bool:
        """Mark the session ended; the first reason wins. False when it had already ended."""
        def change(conn: sqlite3.Connection) -> bool:
            cursor = conn.execute("UPDATE sessions SET ended_at = ?, end_reason = ? WHERE id = ? AND ended_at IS NULL",
                                  (at, reason, session_id))
            if cursor.rowcount and reason == "cron_complete":

                finish_run(conn, session_id)
            return cursor.rowcount == 1

        return self.db.write(change)

    def rewind(self, session_id: str, uid: str) -> int:
        """Retire the active row stored under *uid* and every active row after it (an undo, a
        retry, an edit): they stay in the file, inactive, and the session's counters are recounted
        over what is left. Returns how many were retired (0 when no active row has that uid)."""
        def change(conn: sqlite3.Connection) -> tuple[int, _PricedPrefix | None]:
            ids = [i for (i,) in conn.execute(
                "SELECT id FROM messages WHERE session_id = ? AND active = 1 AND id >= (SELECT MIN(id) FROM messages"
                " WHERE session_id = ? AND active = 1 AND message_uid = ?)", (session_id, session_id, uid))]
            if not ids:
                return 0, None
            conn.execute(f"UPDATE messages SET active = 0 WHERE id IN ({','.join('?' * len(ids))})", ids)
            left = [calls for (calls,) in conn.execute(
                "SELECT tool_calls FROM messages WHERE session_id = ? AND active = 1", (session_id,))]
            conn.execute("UPDATE sessions SET rewind_count = rewind_count + 1, message_count = ?, tool_call_count = ?"
                         " WHERE id = ?", (len(left), sum(len(json.loads(c)) for c in left if c), session_id))
            pricing = self._pricing
            if pricing and pricing.session_id == session_id:
                return len(ids), _PricedPrefix(session_id, _messages(conn, session_id))
            return len(ids), None

        retired, updated = self.db.write(change)
        if updated:
            self._pricing = updated
        return retired

    def reopen(self, session_id: str, *, bind: SessionRecord | None = None) -> bool:
        """A resumed session is live again: its end mark is cleared. False when it was not ended."""
        def change(conn: sqlite3.Connection) -> bool:
            if bind is not None:
                # Pin a new explicit choice only while that choice still owns the row.
                conn.execute("UPDATE sessions SET billing_base_url=? WHERE id=? AND model=?"
                             " AND billing_provider=? AND billing_base_url IS NULL",
                             (bind.billing_base_url, session_id, bind.model, bind.billing_provider))
            cursor = conn.execute("UPDATE sessions SET ended_at = NULL, end_reason = NULL WHERE id = ? "
                                  "AND ended_at IS NOT NULL", (session_id,))
            return cursor.rowcount == 1

        return self.db.write(change)

    def load(self, session_id: str) -> StoredSession | None:
        """The session to continue, or None when there is no such id. The prompt and tools[] are the
        pinned bytes; a prompt stored inline (older rows) is read from the row itself."""
        def query(conn: sqlite3.Connection) -> StoredSession | None:
            with queries.snapshot(conn):
                return _load_session(conn, session_id)

        return self.db.read(query)

    def load_tip(self, session_id: SessionId) -> StoredSession | None:
        """Resolve an alias and read the latest segment's prompt and rows in one snapshot."""
        def query(conn: sqlite3.Connection) -> StoredSession | None:
            with queries.snapshot(conn):
                members = lineage.conversation(conn, session_id)
                return _load_session(conn, members[-1]) if members else None

        return self.db.read(query)

    def resolve_id(self, id_or_prefix: str) -> SessionId | None:
        return self.db.read(lambda conn: resolve_id(conn, id_or_prefix))

    def row(self, session_id: str) -> tuple[str | None, bool] | None:
        """(title, pinned) of a session, or None when there is none."""
        found = self.db.read(lambda conn: conn.execute(
            "SELECT title, pinned FROM sessions WHERE id = ?", (session_id,)).fetchone())
        return (found[0], bool(found[1])) if found else None

    def rename(self, session_id: str, title: str | None) -> bool:
        """Give a session the user's title (None or nothing printable clears it). False when the
        session is gone; `TitleRefused` when the title cannot be stored."""
        return self.db.write(lambda conn: _rename(conn, session_id, title))

    def set_pinned(self, session_id: str, pinned: bool) -> bool:
        return self.db.write(lambda conn: _set_pinned(conn, session_id, pinned))

    def deletion_scope(self, session_id: str) -> tuple[SessionId, ...]:
        return self.db.read(lambda conn: lineage.deletion_scope(conn, SessionId(session_id)))

    def delete(self, session_id: str, now: float, *, expected: tuple[SessionId, ...]) -> bool:
        """Recheck ownership and live guards under the same write lock as deletion."""
        def change(conn: sqlite3.Connection) -> bool:
            targets = lineage.deletion_scope(conn, SessionId(session_id))
            if not targets:
                return False
            if targets != expected:
                raise DeleteRefused(f"Cannot delete session '{session_id}': its delegate tasks changed. Try again.")
            retirement.delete(conn, targets, now)
            return True

        return self.db.write(change)

    def messages(self, session_id: str) -> list[MessageRecord]:
        return list(self.db.read(lambda conn: _messages(conn, session_id)))


_MESSAGE_COLUMNS = ("role, content, timestamp, tool_calls, tool_call_id, tool_name, finish_reason, reasoning,"
                    " token_count, _compressed_summary, message_uid, reasoning_content, reasoning_details,"
                    " api_content, display_kind, display_metadata")


def _load_session(conn: sqlite3.Connection, session_id: str) -> StoredSession | None:
    row = conn.execute(
        "SELECT s.source, s.model, s.cwd, COALESCE(p.prompt, s.system_prompt, ''), COALESCE(t.prompt, ''),"
        " s.started_at, s.billing_provider, s.model_config, s.billing_base_url, COALESCE(s.message_count, 0),"
        " (SELECT COUNT(*) FROM messages WHERE session_id = s.id)"
        " FROM sessions s LEFT JOIN system_prompts p ON p.hash = s.system_prompt_hash"
        " LEFT JOIN system_prompts t ON t.hash = s.tool_names WHERE s.id = ?", (session_id,)).fetchone()
    if row is None:
        return None
    messages = _messages(conn, session_id)
    config = decode_metadata(row[7]) or {}
    return StoredSession(session_id, *row[:5], messages=messages, started_at=row[5], provider=row[6] or None,
                         billing_base_url=row[8] or None, counted=row[9], present=row[10],
                         usage_anchor=_usage_anchor(config, messages),
                         reasoning=pinned_effort(config, row[1], row[6]),
                         preloaded_skills=as_str(config.get("_preloaded_skills")) or "",
                         stable_prompt_chars=(as_int(config.get(STABLE_PROMPT_CHARS)) or 0)
                         if config.get(STABLE_PROMPT_OF) == text_hash(row[3]) else 0)


def _messages(conn: sqlite3.Connection, session_id: str) -> tuple[MessageRecord, ...]:
    rows = conn.execute(f"SELECT {_MESSAGE_COLUMNS} FROM messages WHERE session_id = ? AND active = 1 ORDER BY id",
                        (session_id,)).fetchall()
    return tuple(_message_record(row) for row in rows)


def _message_record(row: Sequence[Any]) -> MessageRecord:
    (role, content, timestamp, calls, call_id, name, finish, reasoning, tokens, summary, uid, reasoning_content,
     details, api_content, display_kind, metadata) = row
    return MessageRecord(role, content, timestamp, tuple(json.loads(calls)) if calls else (), call_id, name, finish,
                         reasoning, uid, tokens, bool(summary), reasoning_content, _details(details), api_content,
                         display_kind, decode_metadata(metadata))


def _usage_anchor(config: JsonObject, messages: Sequence[MessageRecord]) -> UsageAnchor | None:
    """Read the original agent/usage_anchor.py format. An edit anywhere in the priced
    prefix invalidates the count, even if the last priced message survives."""
    anchor = as_object(config.get("_usage_anchor"))
    if not anchor:
        return None
    prompt = as_int(anchor.get("prompt_tokens")) or 0
    count = as_int(anchor.get("base_count")) or 0
    if prompt <= 0 or not 0 < count <= len(messages):
        return None
    last = messages[count - 1]
    if last.role != anchor.get("base_last_role") or _fingerprint(last) != anchor.get("base_last_fp"):
        return None
    prefix = [(row.role, _fingerprint(row)) for row in messages[:count]]
    if text_hash(json.dumps(prefix, separators=(",", ":"))) != anchor.get("base_prefix_fp"):
        return None
    completion = max(0, as_int(anchor.get("completion_tokens")) or 0)
    answered = count < len(messages) and messages[count].role == "assistant"
    # Older Hermes anchors bind only the input. Our writer also verifies the measured reply.
    if "answer_fp" in anchor and (not answered or _fingerprint(messages[count]) != anchor["answer_fp"]):
        return None
    return UsageAnchor(prompt, completion, count + int(answered))


def _fingerprint(row: MessageRecord) -> str:
    fields = {"role": row.role, "content": row.content, "api_content": row.api_content,
              "tool_call_id": row.tool_call_id, "tool_calls": row.tool_calls or None}
    payload = {key: value for key, value in fields.items() if value is not None}
    return text_hash(json.dumps(payload, sort_keys=True, separators=(",", ":")))


def _details(raw: str | None) -> tuple[Mapping[str, Any], ...]:
    """A stored `reasoning_details` sidecar; one this store cannot read is not replayed."""
    try:
        value = json.loads(raw) if raw else None
    except ValueError:
        return ()
    return tuple(item for item in value if isinstance(item, dict)) if isinstance(value, list) else ()


def insert_session(conn: sqlite3.Connection, record: SessionRecord) -> None:
    """The session row (and its pinned prompt and tools[] text). Callers insert its first message
    in the same transaction."""
    if retirement.retired(conn, record.id):
        raise StoreError("A deleted session id cannot be reused.")
    prompt_hash, tools_hash = text_hash(record.system_prompt), text_hash(record.tool_surface)
    conn.executemany("INSERT OR IGNORE INTO system_prompts (hash, prompt) VALUES (?, ?)",
                     [(prompt_hash, record.system_prompt), (tools_hash, record.tool_surface)])
    chat = record.chat or ChatColumns()
    if _fill_reserved(conn, record, prompt_hash, tools_hash, chat):
        return
    conn.execute(
        "INSERT INTO sessions (id, source, created_source, user_id, model, model_config, system_prompt_hash,"
        " started_at, cwd, billing_provider, billing_base_url, profile_name, tool_names, last_activity_at,"
        " parent_session_id, session_key, chat_id, chat_type, thread_id, display_name, origin_json, project_id)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (record.id, record.source, record.source, record.user_id, record.model,
         json.dumps(config) if (config := record.config()) else None, prompt_hash,
         record.started_at, record.cwd, record.billing_provider, record.billing_base_url,
         record.profile_name, tools_hash, record.started_at, record.parent_session_id, chat.session_key,
         chat.chat_id, chat.chat_type, chat.thread_id, chat.display_name,
         json.dumps(dict(chat.origin)) if chat.origin else None, record.project))


def _fill_reserved(conn: sqlite3.Connection, record: SessionRecord, prompt_hash: str, tools_hash: str,
                   chat: ChatColumns) -> bool:
    """A row a client reserved before its first turn (`session_rows.reserve`) takes the turn's settings; it
    keeps its source, title, flags and start time."""
    cursor = conn.execute(
        "UPDATE sessions SET user_id = ?, model = ?, model_config = json_patch(COALESCE(model_config, '{}'), ?),"
        " system_prompt_hash = ?, cwd = ?, billing_provider = ?, billing_base_url = ?, profile_name = ?,"
        " tool_names = ?, parent_session_id = ?, session_key = ?, chat_id = ?, chat_type = ?, thread_id = ?,"
        " display_name = ?, origin_json = ? WHERE id = ? AND system_prompt_hash IS NULL"
        " AND NOT EXISTS (SELECT 1 FROM messages WHERE session_id = ?)",
        (record.user_id, record.model, json.dumps(record.config()), prompt_hash, record.cwd,
         record.billing_provider, record.billing_base_url, record.profile_name, tools_hash,
         record.parent_session_id, chat.session_key, chat.chat_id, chat.chat_type, chat.thread_id,
         chat.display_name, json.dumps(dict(chat.origin)) if chat.origin else None, record.id, record.id))
    return cursor.rowcount == 1


def insert_message(conn: sqlite3.Connection, session_id: str, message: MessageRecord,
                    usage: UsageDelta | None) -> int:
    calls = json.dumps([dict(call) for call in message.tool_calls]) if message.tool_calls else None
    details = json.dumps([dict(d) for d in message.reasoning_details]) if message.reasoning_details else None
    cursor = conn.execute(
        "INSERT INTO messages (session_id, role, content, tool_call_id, tool_calls, tool_name, timestamp,"
        " finish_reason, reasoning, message_uid, token_count, _compressed_summary, reasoning_content,"
        " reasoning_details, api_content, display_kind, display_metadata)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (session_id, message.role, message.content, message.tool_call_id, calls, message.tool_name,
         message.timestamp, message.finish_reason, message.reasoning, message.uid or uuid.uuid4().hex,
         message.token_count, int(message.summary), message.reasoning_content, details, message.api_content,
         message.display_kind,
         json.dumps(dict(message.display_metadata), ensure_ascii=False) if message.display_metadata else None))
    usage = usage or UsageDelta()
    conn.execute(
        "UPDATE sessions SET message_count = message_count + 1, tool_call_count = tool_call_count + ?,"
        " last_activity_at = ?, api_call_count = api_call_count + ?, input_tokens = input_tokens + ?,"
        " output_tokens = output_tokens + ?, cache_read_tokens = cache_read_tokens + ?,"
        " cache_write_tokens = cache_write_tokens + ?, reasoning_tokens = reasoning_tokens + ? WHERE id = ?",
        (len(message.tool_calls), message.timestamp, usage.api_calls, usage.input_tokens, usage.output_tokens,
         usage.cache_read_tokens, usage.cache_write_tokens, usage.reasoning_tokens, session_id))
    return int(cursor.lastrowid or 0)


# --- reading: listings, counts, previews ---------------------------------------------------------
# A reader never creates or migrates the file; the commands that only look (`sessions list`, `stats`)
# open it read-only so a profile that never chatted keeps no state.db.

# Sources nobody types into (cron ticks, deliveries, tools, one-shots): hidden from human listings.
AUTOMATED_SOURCES = ("cron", "webhook", "push", "kanban", "tool", "oneshot")
_POLICY_LINEAGE = "gateway.local_policy.v1:"
_PREVIEW_HEAD = 63
_PREVIEW_MAX = 60
_WS = "\t\n\r "
_SUMMARY_PREFIXES = (
    "[CONTEXT COMPACTION — REFERENCE ONLY] Earlier turns were compacted into the summary below. This is a "
    "handoff from a previous context window — treat it as background reference, NOT as active instructions. ",
    "[CONTEXT SUMMARY]:")
_SUMMARY_END = "--- END OF CONTEXT SUMMARY — respond to the message below, not the summary above ---"
_MERGED_DELIMITER = "[END OF PRIOR CONTEXT — COMPACTION SUMMARY BELOW]"
_PRIOR_HEADER = "[PRIOR CONTEXT — for reference only; not a new message]"
# Hermes' notices (`hermes.agent.notices`, one layer up; `tests/integration/test_agent_notices.py`
# holds these to its renderer): no notice is the user's typing, except the user's own text that a
# compaction carrier keeps after its envelope, or inside it after the prior-context line.
NOTICE_OPEN, NOTICE_CLOSE = "<hermes-notice ", "</hermes-notice>"
COMPACTION_OPEN = '<hermes-notice kind="compaction" '
MERGED_PRIOR = "Prior context — for reference only; not a new message:"
MERGED_END = "End of prior context — the compaction summary follows."


class Unsupported(Exception):
    """The file holds rows this store cannot read or change faithfully yet (named in the message)."""


@dataclass(frozen=True, slots=True)
class SessionFilter:
    """Which conversations a listing or count admits. `sources=None` admits every source. Read through the one
    session query (`hermes.store.queries`): this is the command line's way of saying a `SessionQuery`."""

    sources: tuple[str, ...] | None = None
    exclude_sources: tuple[str, ...] = ()
    min_messages: int = 0
    include_archived: bool = False
    listable_only: bool = True
    include_hidden: bool = False
    local_rows: bool = True        # a surface's name also admits the gateway's `local` rows it created

    def query(self, *, limit: int = 1, sort: Sort = "activity") -> SessionQuery:
        """Listable only: one row per conversation of its own (`Standalone`), hidden rows left out unless
        *include_hidden*; otherwise every stored row, hidden ones too."""
        filters: list[Filter] = [Standalone()] if self.listable_only else [Hidden(None)]
        if self.listable_only and self.include_hidden:
            filters.append(Hidden(None))
        filters.append(Sources(self.sources, local=self.local_rows) if self.sources else Sources((), exclude=True))
        if self.exclude_sources:
            filters.append(Sources(self.exclude_sources, exclude=True))
        if self.min_messages > 0:
            filters.append(MinMessages(self.min_messages))
        if self.include_archived:
            filters.append(Archived(None))
        return SessionQuery(filters=tuple(filters), sort=sort, limit=limit,
                            rows="conversations" if self.listable_only else "segments")


@dataclass(frozen=True, slots=True)
class ListedSession:
    """One conversation as a listing shows it: a compressed conversation shows its live tip's id,
    title, activity, preview and place, under its root's source."""

    id: str
    source: str
    created_source: str | None
    title: str | None
    preview: str
    last_active: float | None
    cwd: str | None
    git_repo_root: str | None
    message_count: int = 0
    pinned: bool = False

    @property
    def workspace(self) -> str | None:
        """The git repo root, else the working directory."""
        return (self.git_repo_root or "").strip() or (self.cwd or "").strip() or None


_ROW = (f"SELECT s.id, s.source, s.created_source, s.title, s.end_reason, s.cwd, s.git_repo_root,"
        f" {lineage.freshest('s')}, s.message_count, s.pinned FROM sessions s")
_NO_LIMIT = 2**62


def open_state_reader(home_path: Path) -> Database | None:
    """Upgrade an existing store, then return a read-only handle. For observational CLI
    commands that must leave the original untouched, use `inspect_history`."""
    path = (home_path / "state.db").absolute()
    if not path.exists():
        return None
    _upgrade_in_place(path, home_path)
    conn = sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True, isolation_level=None, check_same_thread=False)
    try:
        conn.execute("PRAGMA busy_timeout=5000")
        version = conn.execute("SELECT version FROM schema_version LIMIT 1").fetchone()
    except sqlite3.Error:
        conn.close()
        raise
    if version is None or version[0] != SCHEMA_VERSION:
        conn.close()
        raise SchemaMismatch(f"{path} has schema {version and version[0]}, this reader reads {SCHEMA_VERSION}")
    return Database(path, conn)


def _upgrade_in_place(path: Path, home_path: Path) -> None:
    """A reader needs the current schema too: an existing file an older Hermes wrote is brought up
    to date before it is read (never created)."""
    if path.stat().st_size == 0:
        return
    conn = sqlite3.connect(path, timeout=5, isolation_level=None, check_same_thread=False)
    try:
        conn.execute("PRAGMA busy_timeout=5000")
        upgrade_existing(path, conn, upgrade_plan(path), home_path / "backups" / "state")
    except sqlite3.OperationalError as error:
        if "no such table" not in str(error):
            raise
    finally:
        conn.close()


@contextmanager
def inspect_history(home: Path, *, preserve_sidecars: bool = False) -> Generator[SessionReader | None]:
    """One read snapshot for a command. A live gateway can keep writing its WAL.

    Older schemas can need columns and data conversions even for listing. Run the
    same migration plan on a private SQLite backup, never on the observed file.
    """
    path = (home / "state.db").absolute()
    if not path.exists():
        yield None
        return
    # Interactive history needs fast, locked reads even for large idle databases.
    # Status additionally promises to leave no new journal or index behind.
    reader = (inspect_database(path) if preserve_sidecars else
              closing(sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True, isolation_level=None)))
    with reader as source:
        source.execute("BEGIN")
        plan = upgrade_plan(path)
        try:
            version = plan.version(source)
        except UpgradeRefused as error:
            raise SchemaMismatch(str(error)) from error
        if version == SCHEMA_VERSION and history_columns_present(source):
            yield SessionReader(Database(path, source))
            return
        if version is not None and version > plan.newest:
            raise SchemaMismatch(f"{path} was written by a newer Hermes (schema {version}). Update Hermes to open it.")
        # Pre-v18 gateway metadata is read relative to the original file by the
        # plan. All writes, including migration locks and ledger entries, are private.
        with tempfile.TemporaryDirectory(prefix="hermes-history-") as folder:
            copy = Path(folder) / "state.db"
            with closing(sqlite3.connect(copy, isolation_level=None)) as snapshot:
                source.backup(snapshot)
                source.rollback()
                upgrade(copy, plan, conn=snapshot, backup_dir=None)
                snapshot.execute("PRAGMA query_only=ON")
                yield SessionReader(Database(copy, snapshot))


class SessionReader:
    def __init__(self, db: Database) -> None:
        self.db = db

    def list_conversations(self, admit: SessionFilter, limit: int, *, by_start: bool = False) -> list[ListedSession]:
        """Conversations, most recently active first (a compressed one by its newest segment), or
        newest started first with *by_start* (the CLI's /resume numbering). A negative *limit* means
        no limit."""
        return self.db.read(lambda conn: _list(conn, admit, limit, by_start))

    def count(self, admit: SessionFilter) -> int:
        return self.db.read(lambda conn: queries.count(conn, admit.query()))

    def active_gateway_sessions(self) -> tuple[int, float | None]:
        """The gateway owns only the newest session of a routing key. An ended
        replacement must not bring an older, still unclosed session back to life."""
        sql = f"""
            SELECT COUNT(*), MAX({lineage.freshest("s")}) FROM sessions s
            WHERE s.session_key IS NOT NULL AND s.ended_at IS NULL
              AND s.started_at = (SELECT MAX(t.started_at) FROM sessions t WHERE t.session_key = s.session_key)
        """
        count, last = self.db.read(lambda conn: conn.execute(sql).fetchone())
        return count, last

    def message_total(self) -> int:
        return self.db.read(lambda conn: int(conn.execute("SELECT COUNT(*) FROM messages").fetchone()[0]))

    def last_turns(self, ids: Sequence[str]) -> dict[str, LastTurn]:
        """How each session's newest stored message left its turn (one query; a session with none is EMPTY)."""
        return self.db.read(lambda conn: last_turns(conn, ids))

    def pinned(self, admit: SessionFilter) -> list[ListedSession]:
        """Pinned conversations: the newest-started admitted one when it is pinned, then every pinned
        one (archived too: a pin is a keep), newest-started first."""
        return self.db.read(lambda conn: _pinned(conn, admit))

    def resolve_id(self, id_or_prefix: str) -> SessionId | None:
        return self.db.read(lambda conn: resolve_id(conn, id_or_prefix))

    # Backups (`hermes.store.session_dump`): rows as stored, every visibility.
    def recent_ids(self, limit: int) -> list[str]:
        from hermes.store import session_dump
        return self.db.read(lambda conn: session_dump.recent_ids(conn, limit))

    def dump(self, session_id: str) -> session_dump.SessionDump | None:
        from hermes.store import session_dump
        return self.db.read(lambda conn: session_dump.dump(conn, session_id))

    def message_rows(self, session_id: str, cap: int) -> int:
        """The session's stored message rows (every visibility), counted up to *cap*."""
        from hermes.store import session_dump
        return self.db.read(lambda conn: session_dump.message_rows(conn, session_id, cap))

    def matching(self, match: session_dump.SessionMatch) -> list[tuple[str, object]]:
        """(id, source) of the ended sessions *match* selects, least recently active first."""
        from hermes.store import session_dump
        return self.db.read(lambda conn: session_dump.matching(conn, match))


def _list(conn: sqlite3.Connection, admit: SessionFilter, limit: int, by_start: bool = False) -> list[ListedSession]:
    _refuse_local_lineages(conn)
    if limit == 0:
        return []
    q = admit.query(limit=limit if limit > 0 else _NO_LIMIT, sort="started" if by_start else "activity")
    return _listed_rows(conn, queries.select(conn, q).ids)


def _listed_rows(conn: sqlite3.Connection, ids: Sequence[str]) -> list[ListedSession]:
    """The rows *ids* names, in that order, as a listing shows them."""
    found = _rows(conn, ids)
    roots = [found[ident] for ident in ids if ident in found]
    chains = _compression_chains(conn, [row[0] for row in roots if row[4] == "compression"])
    tips = _rows(conn, [chain[-1] for chain in chains.values() if len(chain) > 1])
    titles = _titles(conn, [sid for chain in chains.values() for sid in chain[:-1]])
    listed = [_listed(row, chains.get(row[0], [row[0]]), tips, titles) for row in roots]
    shown = previews(conn, [row.id for row in listed])
    return [replace(row, preview=shown[row.id]) for row in listed]


def _rows(conn: sqlite3.Connection, ids: Sequence[str]) -> dict[str, tuple]:
    return {row[0]: row for row in conn.execute(f"{_ROW} WHERE s.id IN (SELECT value FROM json_each(?))",
                                                (json.dumps(list(ids)),))}


def _titles(conn: sqlite3.Connection, ids: Sequence[str]) -> dict[str, str]:
    return {sid: title for sid, title in conn.execute(
        "SELECT id, title FROM sessions WHERE id IN (SELECT value FROM json_each(?)) AND title IS NOT NULL",
        (json.dumps(list(ids)),)) if title}


def _refuse_local_lineages(conn: sqlite3.Connection) -> None:
    """Gateway reset lineages list as one row per conversation; this reader does not fold them yet."""
    found = conn.execute(
        "SELECT 1 FROM state_meta WHERE key GLOB ? AND json_valid(value)"
        " AND json_array_length(value, '$.lineage') > 1 LIMIT 1", (_POLICY_LINEAGE + "*",)).fetchone()
    if found:
        raise Unsupported("gateway reset lineages")


def _pinned(conn: sqlite3.Connection, admit: SessionFilter) -> list[ListedSession]:
    _refuse_local_lineages(conn)
    first = queries.select(conn, admit.query(sort="started")).ids
    keep = replace(admit, include_archived=True).query(limit=_NO_LIMIT, sort="started")
    pinned = queries.select(conn, replace(keep, filters=(*keep.filters, Pinned()))).ids
    return [row for row in _listed_rows(conn, list(dict.fromkeys([*first, *pinned]))) if row.pinned]


def _listed(row: tuple, chain: list[str], tips: dict[str, tuple], titles: dict[str, str]) -> ListedSession:
    """*row* (`_ROW`) as a listing shows it: a compressed conversation (*chain*, root first) at its live tip, titled
    by the tip, else by the nearest titled segment before it."""
    _, source, created, title, _, cwd, repo, active, count, pinned = row
    if len(chain) > 1:
        _, _, _, tip_title, _, cwd, repo, active, count, _ = tips[chain[-1]]
        title = tip_title if tip_title is not None else next(
            (titles[sid] for sid in reversed(chain[:-1]) if sid in titles), title)
    return ListedSession(chain[-1], source or "", created, title, "", active, cwd, repo, int(count or 0),
                         bool(pinned))


class LastTurn(StrEnum):
    """What a session's newest message says about its last turn (`main`'s picker tags each row with it)."""

    EMPTY = "empty"
    COMPLETE = "complete"
    INTERRUPTED = "interrupted"
    ERROR = "error"


_ERROR_FINISHES = frozenset({"error", "agent_error", "content_filter"})


def last_turns(conn: sqlite3.Connection, ids: Sequence[str]) -> dict[str, LastTurn]:
    """An error finish is ERROR; an interrupted finish, a trailing user or tool row, or an assistant row whose
    tool calls never got results is INTERRUPTED; anything else COMPLETE (a picker must not alarm on a shape it
    does not know)."""
    found = dict.fromkeys(ids, LastTurn.EMPTY)
    rows = conn.execute(
        "SELECT m.session_id, m.role, m.tool_calls IS NOT NULL, m.finish_reason FROM messages m"
        " JOIN (SELECT session_id, MAX(id) AS last FROM messages WHERE session_id IN"
        " (SELECT value FROM json_each(?)) GROUP BY session_id) n ON m.id = n.last", (json.dumps(list(ids)),))
    for sid, role, called, finish in rows:
        finished = str(finish or "").strip().lower()
        said = str(role or "").strip().lower()
        if finished in _ERROR_FINISHES:
            found[sid] = LastTurn.ERROR
        elif finished == "interrupted" or said in ("user", "tool") or (said == "assistant" and called):
            found[sid] = LastTurn.INTERRUPTED
        else:
            found[sid] = LastTurn.COMPLETE
    return found


_CHAIN_STEPS = 1000


def _compression_chains(conn: sqlite3.Connection, roots: Sequence[str]) -> dict[str, list[str]]:
    """Each root's chain, root first, through the live tip: at each step the continuation that itself rotated, else
    the open one, else the freshest. One statement for every root; a chain stops where it would come back to a
    segment it holds (a damaged file's cycle)."""
    sql = (f"WITH RECURSIVE chain(root, id, depth) AS (SELECT value, value, 0 FROM json_each(?)"
           " UNION ALL SELECT chain.root, (SELECT c.id FROM sessions c JOIN sessions p ON p.id = c.parent_session_id"
           f" WHERE c.parent_session_id = chain.id AND {lineage.continues('c', 'p')}"
           " ORDER BY CASE WHEN c.end_reason = 'compression' THEN 0 WHEN c.ended_at IS NULL THEN 1 ELSE 2 END,"
           f" {lineage.freshest('c')} DESC, c.started_at DESC, c.id DESC LIMIT 1), chain.depth + 1"
           f" FROM chain WHERE chain.id IS NOT NULL AND chain.depth < {_CHAIN_STEPS})"
           " SELECT root, id FROM chain WHERE id IS NOT NULL ORDER BY root, depth")
    chains: dict[str, list[str]] = {}
    closed: set[str] = set()
    for root, sid in conn.execute(sql, (json.dumps(list(dict.fromkeys(roots))),)):
        chain = chains.setdefault(root, [])
        if root in closed:
            continue
        if sid in chain:
            closed.add(root)
            continue
        chain.append(sid)
    return chains


_TYPED = ("FROM messages WHERE session_id = {session} AND role = 'user' AND content IS NOT NULL"
          " AND COALESCE(display_kind, '') <> 'hidden' ORDER BY timestamp, id")
_PREVIEW_HEADS = 2  # rows a listing reads per session at once: a compaction carrier with nothing kept, then the typing


def preview(conn: sqlite3.Connection, session_id: str) -> str:
    """The first thing the user typed in *session_id*, on one line, clipped."""
    for (content,) in conn.execute(f"SELECT content {_TYPED.format(session='?')}", (session_id,)):
        raw = _typed_text(str(content))
        if raw is not None:
            return _shape(raw)
    return ""


def previews(conn: sqlite3.Connection, ids: Sequence[str]) -> dict[str, str]:
    """`preview` of each of *ids* in one statement (a listing of 2,000 ran 2,000 before): the first rows each
    session's user typed, read down `idx_messages_session`; a session whose first rows are all compaction
    carriers with nothing kept is read whole, as `preview` reads it."""
    heads: dict[str, list[str]] = {ident: [] for ident in ids}
    sql = (f"SELECT m.session_id, m.content FROM json_each(?) j JOIN messages m ON m.id IN"
           f" (SELECT id {_TYPED.format(session='j.value')} LIMIT {_PREVIEW_HEADS})"
           " ORDER BY m.session_id, m.timestamp, m.id")
    for session, content in conn.execute(sql, (json.dumps(list(heads)),)):
        heads[session].append(str(content))
    shown = {}
    for ident, rows in heads.items():
        raw = next((raw for content in rows if (raw := _typed_text(content)) is not None), None)
        shown[ident] = _shape(raw) if raw is not None else preview(conn, ident) if len(rows) == _PREVIEW_HEADS else ""
    return shown


def _typed_text(content: str) -> str | None:
    """What the user typed in one stored user row, or None for a row that only carries a compaction
    summary. A carrier keeps the user's text after the summary (or before it, when merged)."""
    if content.lstrip(_WS).startswith(NOTICE_OPEN):
        return _kept_by_notice(content)
    if content.lstrip(_WS).startswith(_SUMMARY_PREFIXES):
        _, found, after = content.partition(_SUMMARY_END)
        return after if found and after.strip(_WS) else None
    before, found, after = content.partition(_MERGED_DELIMITER)
    if found and after.lstrip(_WS).startswith(_SUMMARY_PREFIXES):
        prior = before.strip(_WS)
        if prior.startswith(_PRIOR_HEADER):
            prior = prior[len(_PRIOR_HEADER):].lstrip(_WS)
        return prior if prior.strip(_WS) else None
    if skill_turns.scaffolded(content):
        return skill_turns.excerpt(content)
    return content.replace("\n", " ").replace("\r", " ").lstrip(_WS)[:_PREVIEW_HEAD]


def _kept_by_notice(content: str) -> str | None:
    if not content.lstrip(_WS).startswith(COMPACTION_OPEN):
        return None
    if MERGED_PRIOR in content and MERGED_END in content:
        prior = content.split(MERGED_END, 1)[0].split(MERGED_PRIOR, 1)[1].strip(_WS)
        return prior or None
    after = content.rpartition(NOTICE_CLOSE)[2]
    return after if after.strip(_WS) else None


def _shape(raw: str) -> str:
    text = raw.strip().replace("\n", " ").replace("\r", " ")
    described = skill_turns.describe(text)
    text = described if described is not None else text.split(skill_turns.EXCERPT_JOINT)[0]
    return text[:_PREVIEW_MAX] + "..." if len(text) > _PREVIEW_MAX else text


# --- user edits: titles, pins, deletes ----------------------------------------------------------

TITLE_MAX = 100
_TITLE_DROPPED = re.compile(  # controls (not tab or line ends), zero-width, bidi, object marks
    r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\u200b-\u200f\u2028-\u202e\u2060-\u2069\ufeff\ufffc\ufff9-\ufffb]")
_GHOST = ("message_count = 0 AND ended_at IS NOT NULL AND archived = 0"
          " AND NOT EXISTS (SELECT 1 FROM messages WHERE messages.session_id = sessions.id)")


class TitleRefused(ValueError):
    """The title cannot be stored (too long, held by another session, a bot's canonical chat)."""


def clean_title(title: str | None) -> str | None:
    """The stored form of a title: lone surrogates replaced, control and invisible characters
    dropped, whitespace runs collapsed; None when nothing printable remains."""
    if not title:
        return None
    cleaned = re.sub(r"\s+", " ", _TITLE_DROPPED.sub("", re.sub(r"[\ud800-\udfff]", "\ufffd", title))).strip()
    if not cleaned:
        return None
    if len(cleaned) > TITLE_MAX:
        raise TitleRefused(f"Title too long ({len(cleaned)} chars, max {TITLE_MAX})")
    return cleaned


def _lineage_of(conn: sqlite3.Connection, session_id: str) -> list[str]:
    """*session_id* with every compression segment before and after it on its own line."""
    rows = conn.execute(
        "WITH RECURSIVE up(id) AS (SELECT ? UNION SELECT p.id FROM up JOIN sessions c ON c.id = up.id"
        f" JOIN sessions p ON p.id = c.parent_session_id WHERE {lineage.continues('c', 'p')}),"
        " down(id) AS (SELECT ? UNION SELECT c.id FROM down JOIN sessions p ON p.id = down.id"
        f" JOIN sessions c ON c.parent_session_id = p.id WHERE {lineage.continues('c', 'p')})"
        " SELECT id FROM up UNION SELECT id FROM down", (session_id, session_id)).fetchall()
    return [r[0] for r in rows]


def _free_title(conn: sqlite3.Connection, session_id: str, title: str) -> None:
    """Take *title* from the session holding it when it may be taken: a compression ancestor of
    *session_id* (the title moves to the tip) or an ended, empty, visible ghost."""
    held = conn.execute(f"SELECT id, hidden, {_GHOST} FROM sessions WHERE title = ? AND id != ?",
                        (title, session_id)).fetchone()
    if held is None:
        return
    holder, hidden, ghost = held
    if _is_ancestor(conn, holder, session_id):
        conn.execute("UPDATE sessions SET title = NULL WHERE id = ?", (holder,))
    elif title == BOT_CHAT_TITLE:
        raise Unsupported("renames onto a bot's Bot Chat title")
    elif ghost and not hidden:
        conn.execute("UPDATE sessions SET title = NULL, title_source = NULL WHERE id = ?", (holder,))
    else:
        raise TitleRefused(f"Title '{title}' is already in use by session {holder}")


def _is_ancestor(conn: sqlite3.Connection, ancestor: str, session_id: str) -> bool:
    current, seen = session_id, {session_id}
    while True:
        row = conn.execute("SELECT p.id FROM sessions c JOIN sessions p ON p.id = c.parent_session_id"
                           f" WHERE c.id = ? AND {lineage.continues('c', 'p')}", (current,)).fetchone()
        if row is None or row[0] in seen:
            return False
        if row[0] == ancestor:
            return True
        current = row[0]
        seen.add(current)


def _rename(conn: sqlite3.Connection, session_id: str, title: str | None) -> bool:
    clean = clean_title(title)
    row = conn.execute("SELECT title, hidden FROM sessions WHERE id = ?", (session_id,)).fetchone()
    if row is None:
        return False
    if (row[0] or "") == BOT_CHAT_TITLE and row[1] and clean != BOT_CHAT_TITLE:
        raise TitleRefused("This is the bot's canonical Bot Chat — its name is its identity, and renaming it would "
                           "orphan the conversation. To start fresh, create a new bot instead.")
    if clean:
        _free_title(conn, session_id, clean)
    conn.execute("UPDATE sessions SET title = ?, title_source = ? WHERE id = ?",
                 (clean, "user" if clean else None, session_id))
    return True


def _set_pinned(conn: sqlite3.Connection, session_id: str, pinned: bool) -> bool:
    """A pin keeps the whole compression line; pinning also unhides it (never a bot's canonical chat)."""
    line = _lineage_of(conn, session_id)
    marks = ", ".join("?" * len(line))
    changed = conn.execute(f"UPDATE sessions SET pinned = ? WHERE id IN ({marks})", [int(pinned), *line]).rowcount
    if pinned:
        row = conn.execute("SELECT hidden, title FROM sessions WHERE id = ?", (session_id,)).fetchone()
        if row is not None and not (row[0] and (row[1] or "") == BOT_CHAT_TITLE):
            conn.execute(f"UPDATE sessions SET hidden = 0 WHERE id IN ({marks})", line)
    return changed > 0


def resolve_id(conn: sqlite3.Connection, id_or_prefix: str) -> SessionId | None:
    """The exact id, else the one session whose id starts with it (the file is the authority for its ids)."""
    if conn.execute("SELECT 1 FROM sessions WHERE id = ?", (id_or_prefix,)).fetchone():
        return SessionId(id_or_prefix)
    escaped = id_or_prefix.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    rows = conn.execute("SELECT id FROM sessions WHERE id LIKE ? ESCAPE '\\' ORDER BY started_at DESC LIMIT 2",
                        (escaped + "%",)).fetchall()
    return SessionId(str(rows[0][0])) if len(rows) == 1 else None
