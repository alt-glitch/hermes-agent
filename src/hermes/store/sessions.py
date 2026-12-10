"""Sessions and their messages in `state.db`, on the schema the old store writes (v36).

Both trees share the file while both exist, so a fresh file starts exactly as the old store
starts one (schema text, version row, provenance and "already done" markers), and rows carry
what the old readers need to list and resume them. Triggers in the schema fill the derived
columns (message uids, display order, lineage, full-text index).
"""
from __future__ import annotations

import datetime
import hashlib
import json
import sqlite3
import uuid
from dataclasses import dataclass
from pathlib import Path

from hermes.store.db import SCHEMA_VERSION, Database, SchemaMismatch
from hermes.store.records import MessageRecord, SessionRecord, UsageDelta

FTS_STORAGE_VERSION = 3


def open_state(home_path: Path) -> Database:
    return Database.open(home_path / "state.db", "state.sql", _init_state)


def _init_state(conn: sqlite3.Connection) -> None:
    """What the old store writes into a fresh file: a fresh store has no legacy rows to
    backfill or repair, so those markers start done."""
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

    def create(self, record: SessionRecord, first: MessageRecord) -> None:
        """The session row and its first message in one transaction: a session never exists
        without the message that started it."""
        prompt_hash, tools_hash = text_hash(record.system_prompt), text_hash(record.tool_surface)

        def insert(conn: sqlite3.Connection) -> None:
            conn.executemany("INSERT OR IGNORE INTO system_prompts (hash, prompt) VALUES (?, ?)",
                             [(prompt_hash, record.system_prompt), (tools_hash, record.tool_surface)])
            conn.execute(
                "INSERT INTO sessions (id, source, created_source, user_id, model, model_config, system_prompt_hash,"
                " started_at, cwd, billing_provider, billing_base_url, profile_name, tool_names, last_activity_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (record.id, record.source, record.source, record.user_id, record.model,
                 json.dumps(dict(record.model_config)) if record.model_config else None, prompt_hash,
                 record.started_at, record.cwd, record.billing_provider, record.billing_base_url,
                 record.profile_name, tools_hash, record.started_at))
            _insert_message(conn, record.id, first, None)

        self.db.write(insert)

    def append(self, session_id: str, message: MessageRecord, usage: UsageDelta | None = None) -> int:
        """One row, and the usage of the model call that produced it, in one transaction."""
        return self.db.write(lambda conn: _insert_message(conn, session_id, message, usage))

    def stored_prefix(self, session_id: str) -> tuple[str, str] | None:
        """The pinned (system prompt, tools[] document) of a session, byte for byte."""
        def query(conn: sqlite3.Connection) -> tuple[str, str] | None:
            row = conn.execute(
                "SELECT p.prompt, t.prompt FROM sessions s JOIN system_prompts p ON p.hash = s.system_prompt_hash"
                " JOIN system_prompts t ON t.hash = s.tool_names WHERE s.id = ?", (session_id,)).fetchone()
            return (row[0], row[1]) if row else None

        return self.db.read(query)

    def messages(self, session_id: str) -> list[MessageRecord]:
        rows = self.db.read(lambda conn: conn.execute(
            "SELECT role, content, timestamp, tool_calls, tool_call_id, tool_name, finish_reason, reasoning"
            " FROM messages WHERE session_id = ? AND active = 1 ORDER BY id", (session_id,)).fetchall())
        return [MessageRecord(role, content, timestamp, tuple(json.loads(calls)) if calls else (), call_id, name,
                              finish, reasoning)
                for role, content, timestamp, calls, call_id, name, finish, reasoning in rows]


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


# --- reading: listings, counts, previews ---------------------------------------------------------
# A reader never creates or migrates the file; the commands that only look (`sessions list`, `stats`)
# open it read-only so a profile that never chatted keeps no state.db.

_IN_WINDOW = "BETWEEN 0.0 AND 4200000000.0"  # trusted epoch seconds: a garbage cell ranks nowhere
_RESET_END_REASONS = ("session_reset", "session_switch", "idle", "daily", "suspended", "resume_pending_expired")
# Sources nobody types into (cron ticks, deliveries, tools, one-shots): hidden from human listings.
AUTOMATED_SOURCES = ("cron", "webhook", "push", "kanban", "tool", "oneshot")
# A label stored as `local` once the gateway owns the row, keyed by the surface that created it.
_SURFACE_GROUPS = {"cli": ("cli",), "tui": ("tui",), "gui": ("desktop", "gui"), "desktop": ("desktop", "gui"),
                   "acp": ("acp",)}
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
SKILL_SCAFFOLDS = ("[IMPORTANT: The user has invoked the ", '[IMPORTANT: The "')


class ReadUnsupported(Exception):
    """The file holds rows this reader cannot show faithfully yet (named in the message)."""


def _marker(alias: str, key: str) -> str:
    column = f"{alias}.model_config"
    return f"json_extract(CASE WHEN json_valid({column}) THEN {column} ELSE '{{}}' END, '$.{key}')"


def _freshest(alias: str) -> str:
    """When a row was last active: the newer of its activity stamp and its newest message, else its start."""
    return (f"COALESCE((SELECT MAX(v) FROM (SELECT {alias}.last_activity_at AS v UNION ALL SELECT MAX(m.timestamp)"
            f" FROM messages m WHERE m.session_id = {alias}.id AND m.timestamp {_IN_WINDOW}) WHERE v {_IN_WINDOW}),"
            f" CASE WHEN {alias}.started_at {_IN_WINDOW} THEN {alias}.started_at END)")


_RESETS = ", ".join(f"'{r}'" for r in _RESET_END_REASONS)
# A conversation of its own: a root, a /branch fork or a reset continuation; never a subagent run
# or a compression continuation. Continuation is the one lineage relation the schema keeps
# (`lineage_root_id`), so a listing, its tips and its message floor cannot disagree on it.
_LISTABLE = (
    "s.lineage_root_id = s.id"
    f" AND (s.parent_session_id IS NULL OR {_marker('s', '_branched_from')} IS NOT NULL"
    " OR EXISTS (SELECT 1 FROM sessions p WHERE p.id = s.parent_session_id AND p.end_reason = 'branched'"
    " AND s.started_at >= p.ended_at)"
    f" OR {_marker('s', '_reset_from')} IS NOT NULL"
    f" OR EXISTS (SELECT 1 FROM sessions p WHERE p.id = s.parent_session_id AND p.end_reason IN ({_RESETS})"
    " AND s.session_key IS NOT NULL AND s.session_key != '' AND s.session_key = p.session_key))"
    f" AND {_marker('s', '_delegate_from')} IS NULL")


@dataclass(frozen=True, slots=True)
class SessionFilter:
    """Which conversations a listing or count admits. `sources=None` admits every source."""

    sources: tuple[str, ...] | None = None
    exclude_sources: tuple[str, ...] = ()
    min_messages: int = 0
    include_archived: bool = False
    listable_only: bool = True

    def where(self) -> tuple[str, list[object]]:
        clauses: list[str] = ["s.hidden = 0"] if self.listable_only else []
        params: list[object] = []
        if self.listable_only:
            clauses.append(_LISTABLE)
        if self.sources:
            clauses.append(_source_clause(self.sources, params))
        if self.exclude_sources:
            clauses.append(f"s.source NOT IN ({', '.join('?' * len(self.exclude_sources))})")
            params.extend(self.exclude_sources)
        if self.min_messages > 0:
            clauses.append("(s.message_count >= ? OR EXISTS (SELECT 1 FROM sessions l"
                           " WHERE l.lineage_root_id = s.id AND l.message_count >= ?))")
            params += [self.min_messages, self.min_messages]
        if not self.include_archived:
            clauses.append("s.archived = 0")
        return (" WHERE " + " AND ".join(clauses)) if clauses else "", params


def _source_clause(sources: tuple[str, ...], params: list[object]) -> str:
    """A surface name also matches the gateway's `local` rows that surface created."""
    created = sorted({c for s in sources for c in _SURFACE_GROUPS.get(s, ())})
    if not created:
        params.extend(sources)
        return f"s.source IN ({', '.join('?' * len(sources))})"
    live = sorted(set(sources) | set(created))
    params.extend([*live, *created])
    return (f"(s.source IN ({', '.join('?' * len(live))}) OR (s.source = 'local'"
            f" AND s.created_source IN ({', '.join('?' * len(created))})))")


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

    @property
    def workspace(self) -> str | None:
        """The git repo root, else the working directory."""
        return (self.git_repo_root or "").strip() or (self.cwd or "").strip() or None


_ROW = (f"SELECT s.id, s.source, s.created_source, s.title, s.end_reason, s.cwd, s.git_repo_root, {_freshest('s')}"
        " FROM sessions s")


def open_state_reader(home_path: Path) -> Database | None:
    """`state.db` opened read-only, or None when the profile has none."""
    path = (home_path / "state.db").absolute()
    if not path.exists():
        return None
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


class SessionReader:
    def __init__(self, db: Database) -> None:
        self.db = db

    def list_conversations(self, admit: SessionFilter, limit: int) -> list[ListedSession]:
        """Conversations, most recently active first (a compressed one by its newest segment).
        A negative *limit* means no limit."""
        return self.db.read(lambda conn: _list(conn, admit, limit))

    def count(self, admit: SessionFilter) -> int:
        where, params = admit.where()
        sql = f"SELECT COUNT(*) FROM sessions s{where}"
        return self.db.read(lambda conn: int(conn.execute(sql, params).fetchone()[0]))

    def message_total(self) -> int:
        return self.db.read(lambda conn: int(conn.execute("SELECT COUNT(*) FROM messages").fetchone()[0]))


def _list(conn: sqlite3.Connection, admit: SessionFilter, limit: int) -> list[ListedSession]:
    _refuse_local_lineages(conn)
    where, params = admit.where()
    rank = f"COALESCE(CASE WHEN s.lineage_root_id = s.id THEN s.lineage_activity_at END, {_freshest('s')})"
    rows = conn.execute(f"{_ROW}{where} ORDER BY {rank} DESC, s.started_at DESC, s.id DESC LIMIT ?",
                        [*params, limit]).fetchall()
    return [_listed(conn, row) for row in rows]


def _refuse_local_lineages(conn: sqlite3.Connection) -> None:
    """Gateway reset lineages list as one row per conversation; this reader does not fold them yet."""
    found = conn.execute(
        "SELECT 1 FROM state_meta WHERE key GLOB ? AND json_valid(value)"
        " AND json_array_length(value, '$.lineage') > 1 LIMIT 1", (_POLICY_LINEAGE + "*",)).fetchone()
    if found:
        raise ReadUnsupported("gateway reset lineages")


def _listed(conn: sqlite3.Connection, row: tuple) -> ListedSession:
    sid, source, created, title, end_reason, cwd, repo, active = row
    chain = _compression_chain(conn, sid) if end_reason == "compression" else [sid]
    if len(chain) > 1:
        tip = conn.execute(f"{_ROW} WHERE s.id = ?", (chain[-1],)).fetchone()
        _, _, _, tip_title, _, cwd, repo, active = tip
        title = tip_title if tip_title is not None else _nearest_title(conn, chain[:-1], title)
    return ListedSession(chain[-1], source or "", created, title, preview(conn, chain[-1]), active, cwd, repo)


def _compression_chain(conn: sqlite3.Connection, root: str) -> list[str]:
    """Root first, through the live tip: at each step the continuation that itself rotated, else
    the open one, else the freshest."""
    chain, seen = [root], {root}
    for _ in range(1000):
        step = conn.execute(
            "SELECT c.id FROM sessions c JOIN sessions p ON p.id = c.parent_session_id"
            " WHERE c.parent_session_id = ? AND c.lineage_root_id = ? AND p.end_reason = 'compression'"
            " ORDER BY CASE WHEN c.end_reason = 'compression' THEN 0 WHEN c.ended_at IS NULL THEN 1 ELSE 2 END,"
            f" {_freshest('c')} DESC, c.started_at DESC, c.id DESC LIMIT 1", (chain[-1], root)).fetchone()
        if step is None or step[0] in seen:
            break
        seen.add(step[0])
        chain.append(step[0])
    return chain


def _nearest_title(conn: sqlite3.Connection, ancestors: list[str], fallback: str | None) -> str | None:
    for sid in reversed(ancestors):
        found = conn.execute("SELECT title FROM sessions WHERE id = ? AND title IS NOT NULL", (sid,)).fetchone()
        if found and found[0]:
            return found[0]
    return fallback


def preview(conn: sqlite3.Connection, session_id: str) -> str:
    """The first thing the user typed in *session_id*, on one line, clipped."""
    rows = conn.execute(
        "SELECT content FROM messages WHERE session_id = ? AND role = 'user' AND content IS NOT NULL"
        " AND COALESCE(display_kind, '') <> 'hidden' ORDER BY timestamp, id", (session_id,))
    for (content,) in rows:
        raw = _typed_text(str(content))
        if raw is not None:
            return _shape(raw)
    return ""


def _typed_text(content: str) -> str | None:
    """What the user typed in one stored user row, or None for a row that only carries a compaction
    summary. A carrier keeps the user's text after the summary (or before it, when merged)."""
    if content.lstrip(_WS).startswith(_SUMMARY_PREFIXES):
        _, found, after = content.partition(_SUMMARY_END)
        return after if found and after.strip(_WS) else None
    before, found, after = content.partition(_MERGED_DELIMITER)
    if found and after.lstrip(_WS).startswith(_SUMMARY_PREFIXES):
        prior = before.strip(_WS)
        if prior.startswith(_PRIOR_HEADER):
            prior = prior[len(_PRIOR_HEADER):].lstrip(_WS)
        return prior if prior.strip(_WS) else None
    if content[:40].lower().startswith(tuple(p.lower() for p in SKILL_SCAFFOLDS)):
        raise ReadUnsupported("previews of /skill invocations")
    return content.replace("\n", " ").replace("\r", " ").lstrip(_WS)[:_PREVIEW_HEAD]


def _shape(raw: str) -> str:
    text = raw.strip().replace("\n", " ").replace("\r", " ")
    if text.startswith(SKILL_SCAFFOLDS):
        raise ReadUnsupported("previews of /skill invocations")
    text = text.split("\x1e")[0]  # an excerpt joint: the head is what the user typed
    return text[:_PREVIEW_MAX] + "..." if len(text) > _PREVIEW_MAX else text
