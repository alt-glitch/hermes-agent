"""Sessions and messages of `state.db` row by row, as the API server's `/api/sessions` routes show them.

`catalog` answers for a conversation (a lineage); a REST client of `main`'s API names one `sessions` row and
reads its own columns (who ended it and why, its cost split, its flags), so these reads take a row id and
return that row. A client may also reserve an empty row before its first turn (`reserve`): the agent fills
the row's prompt and tools when that turn stores its first message (`sessions.insert_session`).
"""

import base64
import binascii
import json
import sqlite3
from collections.abc import Sequence
from dataclasses import dataclass, replace
from typing import Final

from hermes.core.ids import MessageId, SessionId
from hermes.core.json import as_int, as_object, as_str
from hermes.core.units import ByteCount, EpochSeconds
from hermes.store import lineage
from hermes.store.catalog import CONTENT_JSON_PREFIX, HIDDEN_SOURCES, SessionExists, TitleTaken, decode_content
from hermes.store.db import Database
from hermes.store.sessions import RETIRED_PREFIX, clean_title

LIST_PREVIEW: Final = 60
type Json = bool | int | float | str | list[Json] | dict[str, Json] | None

# `main`'s tool preview table (persistence/conversation/messages.py): cards stay whole; these envelopes keep
# their status fields while their bodies are cut.
WHOLE_CARD_TOOLS: Final = frozenset({
    "edit_file", "patch", "write_file", "clarify", "todo", "todo_list", "image_generate", "delegate_task",
    "manage_connections", "setup_mcp", "manage_catalog", "set_theme", "setup_beat", "tool_call", "message_agent",
    "text_to_speech", "browser_take_screenshot", "vision_analyze", "web_search"})
ENVELOPES: Final = (
    (("terminal", "execute_code"), ("output", "stdout", "stderr"),
     ("exit_code", "success", "ok", "status", "duration_s", "duration_seconds")),
    (("read_file",), ("content",), ("total_lines", "file_size", "path", "truncated", "next_offset", "is_binary")),
    (("search_files", "browser_snapshot"), ("matches_text", "snapshot"), ("total_count", "count", "truncated", "url",
                                                                          "title")),
)


class SessionRetired(SessionExists):
    """The id belonged to a session that was deleted; it is not given out again."""


@dataclass(frozen=True, slots=True)
class ModelLock:
    """A client's confirmed choice of model for every turn of one session (`model_config.browser_model_lock`)."""

    provider: str
    model: str
    route_source: str
    confirmed: bool


@dataclass(frozen=True, slots=True)
class SessionColumns:
    """One `sessions` row as `main`'s API shows it; every optional field is null in `main`'s JSON too."""

    id: SessionId
    source: str
    user_id: str | None
    model: str | None
    title: str | None
    started_at: EpochSeconds
    ended_at: EpochSeconds | None
    end_reason: str | None
    message_count: int
    tool_call_count: int
    input_tokens: int
    output_tokens: int
    cache_read_tokens: int
    cache_write_tokens: int
    reasoning_tokens: int
    estimated_cost_usd: float | None
    actual_cost_usd: float | None
    api_call_count: int
    parent_session_id: SessionId | None
    pinned: bool
    archived: bool
    hidden: bool
    has_system_prompt: bool
    has_model_config: bool
    delegate_child: bool               # a subagent's row: reachable by id, never listed
    lock: ModelLock | None
    last_active: EpochSeconds | None   # the freshest of the row's activity and its newest message
    preview: str                       # its first user message, one line


@dataclass(frozen=True, slots=True)
class Listing:
    limit: int
    offset: int
    source: str | None = None
    title: str | None = None           # exact title (matched after a substring filter in SQL)
    include_children: bool = False
    include_hidden: bool = False


@dataclass(frozen=True, slots=True)
class Reservation:
    """A client's empty row; title, prompt, model and lock are each optional in `main`'s request body."""

    id: SessionId
    source: str
    title: str | None
    system_prompt: str | None
    model: str | None
    lock: ModelLock | None
    at: EpochSeconds


@dataclass(frozen=True, slots=True)
class Cut:
    """A preview cut the content: the stored content's length."""

    chars: int
    bytes: ByteCount


@dataclass(frozen=True, slots=True)
class MessageColumns:
    """One `messages` row as `main`'s API shows it; every optional field is null in `main`'s JSON too."""

    id: MessageId
    session_id: SessionId
    role: str
    content: Json
    tool_call_id: str | None
    tool_calls: Json
    tool_name: str | None
    timestamp: EpochSeconds
    token_count: int | None
    finish_reason: str | None
    reasoning: str | None
    reasoning_content: str | None
    display_kind: str | None
    summary: bool                      # a compaction summary: the model's view, never shown as text
    cut: Cut | None = None


@dataclass(frozen=True, slots=True)
class Before:
    """A page older than this row (a latest page's cursor)."""

    id: MessageId


@dataclass(frozen=True, slots=True)
class After:
    """Only the rows newer than this one."""

    id: MessageId


@dataclass(frozen=True, slots=True)
class MessageQuery:
    limit: int
    offset: int = 0
    latest: bool = False               # the newest `limit` rows (oldest first) instead of the oldest
    bound: Before | After | None = None
    compacted: bool = False            # also the rows a compaction archived
    preview_chars: int | None = None


@dataclass(frozen=True, slots=True)
class MessagePage:
    rows: tuple[MessageColumns, ...]
    more: bool                         # older rows exist (a latest page)
    session_id: SessionId              # the row the reads resolved to (the lineage's tip)


_ROW = """
SELECT s.id, s.source, s.user_id, s.model, s.title, s.started_at, s.ended_at, s.end_reason,
       COALESCE(s.message_count, 0), COALESCE(s.tool_call_count, 0), COALESCE(s.input_tokens, 0),
       COALESCE(s.output_tokens, 0), COALESCE(s.cache_read_tokens, 0), COALESCE(s.cache_write_tokens, 0),
       COALESCE(s.reasoning_tokens, 0), s.estimated_cost_usd, s.actual_cost_usd, COALESCE(s.api_call_count, 0),
       s.parent_session_id, s.pinned, s.archived, s.hidden,
       s.system_prompt_hash IS NOT NULL OR COALESCE(s.system_prompt, '') != '', s.model_config,
       COALESCE((SELECT MAX(v) FROM (SELECT s.last_activity_at AS v UNION ALL
                 SELECT MAX(m.timestamp) FROM messages m WHERE m.session_id = s.id)), s.started_at),
       (SELECT m.content FROM messages m WHERE m.session_id = s.id AND m.role = 'user' AND m.content IS NOT NULL
        AND COALESCE(m.display_kind, '') <> 'hidden' AND m._compressed_summary = 0 ORDER BY m.timestamp, m.id LIMIT 1)
FROM sessions s"""
_MESSAGE = ("SELECT m.id, m.session_id, m.role, m.content, m.tool_call_id, m.tool_calls, m.tool_name, m.timestamp,"
            " m.token_count, m.finish_reason, m.reasoning, m.reasoning_content, m.display_kind,"
            " m._compressed_summary FROM messages m")


def _config(raw: object) -> dict[str, Json]:
    try:
        value = json.loads(raw) if isinstance(raw, str) and raw else None
    except ValueError:
        return {}
    return as_object(value) or {}


def _lock(config: dict[str, Json]) -> ModelLock | None:
    match config.get("browser_model_lock"):
        case {"provider": str(provider), "model": str(model)} as found:
            return ModelLock(provider, model, str(found.get("route_source") or ""), found.get("confirmed") is True)
    return None


# A cell as the column's type. The file is the authority for its own ids and times (they are branded as
# read); a cell of the wrong type reads as the column's empty value rather than failing the whole listing.
def _text(cell: object) -> str | None:
    return None if cell is None else str(cell)


def _count(cell: object) -> int:
    return as_int(cell) or 0


def _number(cell: object) -> float | None:
    """A numeric cell as stored (an integer stays one: `main`'s JSON prints `0`, not `0.0`)."""
    return cell if isinstance(cell, int | float) and not isinstance(cell, bool) else None


def _when(cell: object) -> EpochSeconds | None:
    number = _number(cell)
    return None if number is None else EpochSeconds(number)


def _session_id(cell: object) -> SessionId | None:
    return None if cell is None else SessionId(str(cell))


def _columns(row: Sequence[object]) -> SessionColumns:
    config = _config(row[23])
    text, _ = decode_content(as_str(row[25]))
    preview = str(text or "").strip().replace("\n", " ").replace("\r", " ")
    return SessionColumns(
        SessionId(str(row[0])), str(row[1]), _text(row[2]), _text(row[3]), _text(row[4]),
        _when(row[5]) or EpochSeconds(0.0), _when(row[6]), _text(row[7]), *map(_count, row[8:15]),
        _number(row[15]), _number(row[16]), _count(row[17]), _session_id(row[18]),
        bool(row[19]), bool(row[20]), bool(row[21]), bool(row[22]), bool(config),
        config.get("_delegate_from") is not None, _lock(config), _when(row[24]),
        preview[:LIST_PREVIEW] + "..." if len(preview) > LIST_PREVIEW else preview)


def _content(raw: str | None) -> tuple[Json, bool]:
    """Stored content as a client reads it: text, or the parts list a structured message was stored as."""
    if raw is None or not raw.startswith(CONTENT_JSON_PREFIX):
        return raw, False
    try:
        value: Json = json.loads(raw[len(CONTENT_JSON_PREFIX):])
    except ValueError:
        return raw, False
    return value, True


def read_session(db: Database, session_id: SessionId) -> SessionColumns | None:
    row = db.read(lambda conn: conn.execute(f"{_ROW} WHERE s.id = ?", (session_id,)).fetchone())
    return _columns(row) if row is not None else None


def list_sessions(db: Database, listing: Listing) -> list[SessionColumns]:
    """One page, freshest conversation first (`main`'s `LAST_ACTIVE` order: a lineage ranks by its freshest
    row), then every pinned row the page missed. Without `include_children`, a conversation is listed once,
    by its root; hidden and archived rows are left out (a pin is kept even when archived)."""
    where = ["COALESCE(json_extract(CASE WHEN json_valid(s.model_config) THEN s.model_config END,"
             " '$._delegate_from'), '') = ''"]
    params: list[str] = []
    if not listing.include_children:
        where.append(lineage.listed_root("s"))
    if listing.source:
        where.append("s.source = ?")
        params.append(listing.source)
    else:
        where.append(f"s.source NOT IN ({', '.join('?' * len(HIDDEN_SOURCES))})")
        params.extend(HIDDEN_SOURCES)
    if not listing.include_hidden:
        where.append("s.hidden = 0")
    if listing.title:
        where.append("s.title LIKE ? ESCAPE '\\'")
        params.append("%" + listing.title.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%")
    shared = " AND ".join(where)
    # Every row ranks by its conversation's activity (the freshest of its members), a child row too.
    ranked = (f"WITH RECURSIVE {lineage.WALK}, {lineage.CHAIN_ACTIVITY} {_ROW}"
              " JOIN lineage ON lineage.id = s.id JOIN sessions chain_root ON chain_root.id = lineage.root"
              " LEFT JOIN lineage_chain_activity ca ON ca.root = lineage.root")
    order = (f"ORDER BY COALESCE(ca.at, {lineage.freshest("chain_root")}, s.started_at) DESC,"
             " s.started_at DESC, s.id DESC")

    def query(conn: sqlite3.Connection) -> list[SessionColumns]:
        page = conn.execute(f"{ranked} WHERE {shared} AND s.archived = 0 {order} LIMIT ? OFFSET ?",
                            (*params, listing.limit, listing.offset)).fetchall()
        pins = conn.execute(f"WITH RECURSIVE {lineage.WALK} {_ROW} WHERE {shared} AND s.pinned = 1"
                            " ORDER BY s.started_at DESC", params).fetchall()
        rows = [_columns(row) for row in page]
        seen = {row.id for row in rows}
        rows += [found for found in map(_columns, pins) if found.id not in seen]
        return [row for row in rows if not listing.title or (row.title or "").strip() == listing.title]

    return db.read(query)


def reserve(db: Database, reservation: Reservation) -> SessionColumns:
    """An empty session row, before its first turn. `SessionExists` when the id is taken, `SessionRetired`
    when it named a deleted session, `TitleTaken` when another session holds the title."""
    def change(conn: sqlite3.Connection) -> SessionColumns:
        if conn.execute("SELECT 1 FROM sessions WHERE id = ?", (reservation.id,)).fetchone():
            raise SessionExists(reservation.id)
        if conn.execute("SELECT 1 FROM state_meta WHERE key = ?", (RETIRED_PREFIX + reservation.id,)).fetchone():
            raise SessionRetired(reservation.id)
        config = None
        if (lock := reservation.lock) is not None:
            config = json.dumps({"browser_model_lock": _lock_json(lock, reservation.at)})
        title = clean_title(reservation.title) if reservation.title else None
        try:
            conn.execute(
                "INSERT INTO sessions (id, source, created_source, model, model_config, system_prompt, started_at,"
                " title, title_source) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (reservation.id, reservation.source, reservation.source, reservation.model, config,
                 reservation.system_prompt, reservation.at, title, "user" if title else None))
        except sqlite3.IntegrityError as error:
            if "sessions.title" in str(error):
                raise TitleTaken(title or "") from error
            raise
        return _columns(conn.execute(f"{_ROW} WHERE s.id = ?", (reservation.id,)).fetchone())

    return db.write(change)


def _lock_json(lock: ModelLock, at: EpochSeconds) -> dict[str, Json]:
    return {"provider": lock.provider, "model": lock.model, "model_options": {}, "route_source": lock.route_source,
            "confirmed": lock.confirmed, "updated_at": at}


def is_reserved(db: Database, session_id: SessionId) -> bool:
    """The row was reserved by a client and no turn has stored anything in it yet."""
    return bool(db.read(lambda conn: conn.execute(
        "SELECT 1 FROM sessions WHERE id = ? AND system_prompt_hash IS NULL AND NOT EXISTS"
        " (SELECT 1 FROM messages WHERE session_id = sessions.id)", (session_id,)).fetchone()))


def retire(db: Database, session_id: SessionId, at: EpochSeconds) -> None:
    """Fence a deleted session's id (`sessions.RETIRED_PREFIX`): `reserve` refuses it, as `main` does."""
    db.write(lambda conn: conn.execute(
        "INSERT INTO state_meta (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (RETIRED_PREFIX + session_id, json.dumps({"retired_at": at, "own": True}))))


def set_lock(db: Database, session_id: SessionId, lock: ModelLock, at: EpochSeconds) -> bool:
    """Record the session's model lock in its `model_config`, beside what else is there."""
    def change(conn: sqlite3.Connection) -> bool:
        row = conn.execute("SELECT model_config FROM sessions WHERE id = ?", (session_id,)).fetchone()
        if row is None:
            return False
        config = {**_config(row[0]), "browser_model_lock": _lock_json(lock, at)}
        conn.execute("UPDATE sessions SET model_config = ? WHERE id = ?", (json.dumps(config), session_id))
        return True

    return db.write(change)


def set_flags(db: Database, session_id: SessionId, *, hidden: bool | None = None,
              read_at: EpochSeconds | None = None, unread: bool = False) -> None:
    """The sidebar flags `catalog.update` does not carry: hidden, and read (`last_read_at`; `unread` clears it)."""
    def change(conn: sqlite3.Connection) -> None:
        if hidden is not None:
            conn.execute("UPDATE sessions SET hidden = ? WHERE id = ?", (int(hidden), session_id))
        if unread or read_at is not None:
            conn.execute("UPDATE sessions SET last_read_at = ? WHERE id = ?", (None if unread else read_at, session_id))

    db.write(change)


INBOX_MARKER: Final = "cron_inbox"
"""The `model_config` key whose presence makes a conversation an Inbox item (`main`'s `cron/inbox.py`)."""


def file_in_inbox(db: Database, session_id: SessionId, marker: dict[str, Json]) -> SessionId | None:
    """File the conversation holding *session_id* into the Inbox, as `main` does: *marker* under
    `INBOX_MARKER` on its tip row (where a run that compressed continued), and unread (`last_read_at`
    0, `main`'s "unread"; NULL means never tracked, which reads as read) across its lineage. A
    conversation filed before is left as it is (a run is filed once; the user may have read it since).
    The tip's id, or None when no such session exists."""
    def change(conn: sqlite3.Connection) -> SessionId | None:
        try:
            members, tip = _lineage(conn, session_id)
        except KeyError:
            return None
        row = conn.execute("SELECT model_config FROM sessions WHERE id = ?", (tip,)).fetchone()
        if INBOX_MARKER in (current := _config(row[0])):
            return tip
        config = {**current, INBOX_MARKER: marker}
        conn.execute("UPDATE sessions SET model_config = ? WHERE id = ?", (json.dumps(config), tip))
        conn.execute(f"UPDATE sessions SET last_read_at = 0.0 WHERE id IN ({_MEMBERS})", (members,))
        return tip

    return db.write(change)


def next_title(db: Database, base: str) -> str:
    """`base` when no session holds it or a numbered form of it, else one past the highest `base #N` (at least 2)."""
    def query(conn: sqlite3.Connection) -> str:
        held = [title for (title,) in conn.execute(
            "SELECT title FROM sessions WHERE title = ? OR title LIKE ? ESCAPE '\\'",
            (base, base.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + " #%"))]
        if not held:
            return base
        numbers = [int(t[len(base) + 2:]) for t in held if t != base and t[len(base) + 2:].isdigit()]
        return f"{base} #{max([1, *numbers]) + 1}"

    return db.read(query)


_MEMBERS: Final = "SELECT value FROM json_each(?)"  # bound to the members `_lineage` returns


def _lineage(conn: sqlite3.Connection, session_id: SessionId) -> tuple[str, SessionId]:
    """(members, tip) of the conversation *session_id* belongs to: its row ids as a JSON array for
    `_MEMBERS`, and its newest member (`lineage.root_of`, `lineage.members`). KeyError when no such session."""
    root = lineage.root_of(conn, session_id)
    if root is None:
        raise KeyError(session_id)
    members = lineage.members(conn, root) or [root]
    return json.dumps(members), members[-1]


def read_messages(db: Database, session_id: SessionId, query: MessageQuery) -> MessagePage:
    """A page of the conversation's messages across its lineage, oldest first."""
    def read(conn: sqlite3.Connection) -> MessagePage:
        members, tip = _lineage(conn, session_id)
        shown = "(m.active = 1 OR m.compacted = 1)" if query.compacted else "m.active = 1"
        where = (f"m.session_id IN ({_MEMBERS}) AND {shown}"
                 " AND (? IS NULL OR m.id < ?) AND (? IS NULL OR m.id > ?)")
        before = query.bound.id if isinstance(query.bound, Before) else None
        after = query.bound.id if isinstance(query.bound, After) else None
        params = (members, before, before, after, after)
        if query.latest:
            found = conn.execute(f"{_MESSAGE} WHERE {where} ORDER BY m.id DESC LIMIT ? OFFSET ?",
                                 (*params, query.limit + 1, query.offset)).fetchall()
            more, found = len(found) > query.limit, list(reversed(found[:query.limit]))
        else:
            found = conn.execute(f"{_MESSAGE} WHERE {where} ORDER BY m.id LIMIT ? OFFSET ?",
                                 (*params, query.limit, query.offset)).fetchall()
            more = False
        return MessagePage(tuple(_message(row, query.preview_chars) for row in found), more, tip)

    return db.read(read)


def read_message(db: Database, session_id: SessionId,
                 message_id: MessageId) -> tuple[SessionId, MessageColumns] | None:
    """One shown message of the conversation, whole, with the tip id the conversation resolves to."""
    def read(conn: sqlite3.Connection) -> tuple[SessionId, MessageColumns] | None:
        members, tip = _lineage(conn, session_id)
        row = conn.execute(f"{_MESSAGE} WHERE m.id = ? AND (m.active = 1 OR m.compacted = 1)"
                           f" AND m.session_id IN ({_MEMBERS})", (message_id, members)).fetchone()
        return (tip, _message(row, None)) if row is not None else None

    return db.read(read)


def _message(row: Sequence[object], preview: int | None) -> MessageColumns:
    (ident, session_id, role, cell, call_id, calls, tool_name, timestamp, tokens, finish, reasoning,
     reasoning_content, kind, summary) = row
    raw = as_str(cell)
    content, structured = _content(raw)
    tool = _text(tool_name)
    message = MessageColumns(MessageId(_count(ident)), SessionId(str(session_id)), str(role), content,
                             _text(call_id), _calls(calls), tool, _when(timestamp) or EpochSeconds(0.0),
                             as_int(tokens), _text(finish), _text(reasoning), _text(reasoning_content), _text(kind),
                             bool(summary))
    if preview is None or structured or role != "tool" or raw is None or len(raw) <= preview:
        return message
    if not tool or tool in WHOLE_CARD_TOOLS or "MEDIA:" in raw:
        return message
    return replace(message, content=_cut(raw, tool, preview), cut=Cut(len(raw), ByteCount(len(raw.encode()))))


def _calls(raw: object) -> Json:
    try:
        value: Json = json.loads(raw) if isinstance(raw, str) and raw else None
    except ValueError:
        return None
    return value if isinstance(value, list) else None


def _cut(raw: str, tool_name: str, limit: int) -> str:
    """A long tool output cut to *limit*: a known JSON envelope keeps its status fields and cuts its bodies."""
    family = next((family for family in ENVELOPES if tool_name in family[0]), None)
    if family is None or not raw.lstrip().startswith("{"):
        return raw[:limit]
    try:
        value = json.loads(raw)
    except ValueError:
        return raw[:limit]
    _names, bodies, scalars = family
    if not isinstance(value, dict) or not any(isinstance(value.get(key), str) for key in bodies):
        return raw[:limit]
    texts = [key for key in bodies if isinstance(value.get(key), str)]
    out: dict[str, Json] = {}
    for key in bodies:
        if isinstance(body := value.get(key), str):
            share = max(limit // 2, 1) if key in ("stdout", "stderr") and set(texts) >= {"stdout", "stderr"} else limit
            out[key] = body[:share]
    for key, cap in (("error", limit), *((name, 256) for name in scalars)):
        match value.get(key):
            case str() as text:
                out[key] = text[:cap]
            case bool() | int() | float() as scalar:
                out[key] = scalar
            case _:
                pass
    return json.dumps(out, separators=(",", ":"), ensure_ascii=False)


def decode_cursor(text: str) -> tuple[bool, MessageId]:
    """(compacted view, row id) of a `next_cursor`; ValueError for anything else."""
    try:
        view, _, ident = base64.urlsafe_b64decode(text + "=" * (-len(text) % 4)).decode().partition(":")
        return {"display": True, "active": False}[view], MessageId(int(ident))
    except (binascii.Error, UnicodeDecodeError, KeyError, ValueError):
        raise ValueError("before_cursor is not a cursor this server issued") from None


def encode_cursor(compacted: bool, before: MessageId) -> str:
    return base64.urlsafe_b64encode(f"{'display' if compacted else 'active'}:{before}".encode()).decode().rstrip("=")
