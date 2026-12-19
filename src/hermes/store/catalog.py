"""The conversation catalog of `state.db`: list, open, read, search, rename, pin, archive, delete
and branch conversations.

A conversation is a lineage: compression continues it in a child row, so the user-facing identity
is the lineage root id (`hermes.store.lineage` derives it). Every verb here takes any row id of a
lineage and answers for the conversation; its newest row is the tip, where the next turn runs.
"""

import json
import sqlite3
import time
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from enum import Enum
from typing import Any, Final, Literal

from hermes.core.ids import MessageUid, SessionId
from hermes.core.json import JsonObject
from hermes.store import bot_chat, lineage, retirement, tool_preview
from hermes.store.db import Database, StoreError
from hermes.store.records import decode_metadata, effort_pin, pinned_effort
from hermes.store.state_indexes import UID_INDEX
from hermes.store.titles import next_title_in_lineage

CONTENT_JSON_PREFIX: Final = "\x00json:"
PREVIEW_CHARS: Final = 120
HIDDEN_SOURCES: Final = ("subagent", "tool")
# Search and list previews see compaction archives. Rewind and supersession
# clear both flags. A hidden seed or widget prompt stays model-facing.
DISCOVERABLE_MESSAGE: Final = "(m.active = 1 OR m.compacted = 1) AND COALESCE(m.display_kind, '') <> 'hidden'"
_TEXT_PARTS: Final = frozenset({"text", "input_text", "output_text"})
_IMAGE_PARTS: Final = frozenset({"image_url", "input_image", "image"})


class EffortConflict(StoreError):
    """The target route changed, or its previous settings are unreadable."""


@dataclass(frozen=True, slots=True)
class EffortChange:
    model: str
    provider: str
    level: str | None


class BotChatProtected(StoreError):
    """The title names the agent's permanent conversation. Only archiving it frees the name."""


class TitleTaken(StoreError):
    """Another conversation already carries this title (titles are unique in `state.db`): *holder*, when known."""

    def __init__(self, title: str, holder: str | None = None) -> None:
        super().__init__(title)
        self.title, self.holder = title, holder

    def __str__(self) -> str:
        # `main`'s words (set_session_title's ValueError), which every surface shows
        return f"Title '{self.title}' is already in use by session {self.holder}" if self.holder else \
            f"Title '{self.title}' is already in use"


class SessionExists(StoreError):
    """The id asked for a new session belongs to an unrelated session."""


class ProjectChanged(StoreError):
    """A session was moved since this window read its project."""


@dataclass(frozen=True, slots=True, kw_only=True)
class ProjectMove:
    """Move only from the membership this window saw. Null follows the folder, empty detaches."""

    expected: str | None
    target: str | None


type TitleSource = Literal["derived", "llm"]
_TITLE_RANK: Final = {"derived": 1, "llm": 2, "user": 3}


class Unset(Enum):
    TOKEN = 0


UNSET: Final = Unset.TOKEN


@dataclass(frozen=True, slots=True)
class SessionRow:
    """One conversation as a list shows it; usage is summed over every row of the lineage."""

    id: SessionId                      # lineage root
    tip: SessionId                     # newest row of the lineage
    title: str | None
    title_source: str | None           # "derived", "llm" or "user": who named it
    source: str
    model: str | None
    provider: str | None
    started_at: float
    last_active_at: float
    message_count: int
    preview: str
    pinned: bool
    archived: bool
    parent: str | None                 # physical parent segment, including /new and delegation
    cwd: str | None
    ended: bool
    input_tokens: int
    output_tokens: int
    cache_read_tokens: int
    reasoning_tokens: int
    api_calls: int
    cost_usd: float | None
    system_prompt_chars: int | None    # the tip's stored system prompt; None before the first message
    unread: bool = False
    project: str | None = None
    branch_parent: str | None = None    # visible conversation the user forked
    reasoning: str | None = None
    first_branch_message: str | None = None
    cache_write_tokens: int = 0         # prompt tokens written to the provider's cache (apart from input_tokens)


@dataclass(frozen=True, slots=True)
class StoredMessage:
    rowid: int
    uid: str
    session_id: str
    role: str
    content: str | None
    images: tuple[str, ...]
    tool_calls: tuple[dict[str, Any], ...]
    tool_call_id: str | None
    tool_name: str | None
    reasoning: str | None
    finish_reason: str | None
    timestamp: float
    display_kind: str | None = None    # `failed_turn`, `steer`, ...: how a client shows the row
    display_metadata: JsonObject | None = None
    api_content: str | None = None  # for verifying a stored attachment envelope only
    preview: tool_preview.Preview | None = None
    """What a page that asked for previews sends instead of `content` (a long tool output, cut)."""



def decode_content(raw: str | None) -> tuple[str | None, tuple[str, ...]]:
    """Stored content to (text, image refs). Structured content is a list of OpenAI content parts
    behind the NUL prefix; a prefixed cell that is not valid JSON is kept as written."""
    if raw is None or not raw.startswith(CONTENT_JSON_PREFIX):
        return raw, ()
    try:
        value = json.loads(raw[len(CONTENT_JSON_PREFIX):])
    except ValueError:
        return raw, ()
    if isinstance(value, str):
        return value, ()  # a literal string that began with the prefix, escaped on write
    parts = value if isinstance(value, list) else [value]
    texts: list[str] = []
    images: list[str] = []
    for part in parts:
        if isinstance(part, str):
            texts.append(part)
        elif isinstance(part, dict) and part.get("type") in _TEXT_PARTS and isinstance(part.get("text"), str):
            texts.append(part["text"])
        elif isinstance(part, dict) and part.get("type") in _IMAGE_PARTS and (ref := _image_ref(part)):
            images.append(ref)
    return "\n".join(texts), tuple(images)


def _image_ref(part: dict[str, Any]) -> str | None:
    image = part.get("image_url", part.get("url"))
    if isinstance(image, dict):
        image = image.get("url")
    if image is None and isinstance(source := part.get("source"), dict):
        image = source.get("url") or source.get("data")
    return image if isinstance(image, str) and image else None


def text_sql(column: str) -> str:
    """SQL for the readable text of a stored `content` cell, as `decode_content` reads it: the cell itself, or the
    text parts of a structured one joined by newlines (images left out, so no base64 leaves the file). The prefix
    is compared as bytes: SQLite's text functions stop at its NUL."""
    types = ", ".join(f"'{name}'" for name in sorted(_TEXT_PARTS))
    prefix = CONTENT_JSON_PREFIX.encode().hex()
    body = f"CAST(substr(CAST({column} AS BLOB), {len(CONTENT_JSON_PREFIX) + 1}) AS TEXT)"
    return (f"(CASE WHEN substr(CAST({column} AS BLOB), 1, {len(CONTENT_JSON_PREFIX)}) = x'{prefix}'"
            f" AND json_valid({body})"
            f" THEN (SELECT group_concat(CASE WHEN j.type = 'text' THEN j.value ELSE json_extract(j.value, '$.text')"
            f" END, char(10)) FROM json_each({body}) j WHERE j.type = 'text' OR (j.type = 'object'"
            f" AND json_extract(j.value, '$.type') IN ({types}) AND json_type(j.value, '$.text') = 'text'))"
            f" ELSE {column} END)")


PREVIEW_SOURCE_CHARS: Final = 2000
"""What a preview reads of a first message, after its leading whitespace (`main` 65cca66545: whitespace must not eat
the cut): enough for `PREVIEW_CHARS` once inner runs of whitespace collapse."""


def _preview(raw: str | None) -> str:
    text, _ = decode_content(raw)
    return " ".join((text or "").split())[:PREVIEW_CHARS]


def _tool_calls(raw: str | None) -> tuple[dict[str, Any], ...]:
    try:
        calls = json.loads(raw) if raw else []
    except ValueError:
        return ()
    return tuple(call for call in calls if isinstance(call, dict)) if isinstance(calls, list) else ()


def fts_query(text: str) -> str:
    """User text as an FTS5 query: every whitespace token a quoted string, so operators and quotes
    in it are matched as text instead of parsed."""
    return " ".join('"' + token.replace('"', '""') + '"' for token in text.split())


_PREVIEW = f"""SELECT substr(ltrim({text_sql("m.content")}, char(32, 9, 10, 13)), 1, {PREVIEW_SOURCE_CHARS})
    FROM messages m WHERE m.session_id = r.id AND m.role = 'user' AND m.content IS NOT NULL
    AND {DISCOVERABLE_MESSAGE} AND m._compressed_summary = 0"""

# Fork copies can have timestamps later than the first new prompt. Only older homes
# without a copy boundary need to use the conversation start time as a fallback.
_FORK_BOUNDARY = """CASE WHEN json_valid(r.model_config) THEN
    CASE WHEN json_type(r.model_config, '$._fork_after_row_id') = 'integer'
    THEN json_extract(r.model_config, '$._fork_after_row_id') END END"""

# `{page}` yields (id, ord) of the roots to show; agg reads only those lineages.
_ROWS_SQL = f"""
WITH RECURSIVE page(id, ord) AS MATERIALIZED ({{page}}),
{lineage.members_walk("SELECT id FROM page")},
agg(root, messages, input, output, cache_read, reasoning, calls, cost, activity, cache_write) AS (
    SELECT lm.root, SUM(m.message_count), SUM(m.input_tokens), SUM(m.output_tokens), SUM(m.cache_read_tokens),
           SUM(m.reasoning_tokens), SUM(m.api_call_count), SUM(COALESCE(m.actual_cost_usd, m.estimated_cost_usd)),
           MAX({lineage.freshest("m")}), SUM(m.cache_write_tokens)
    FROM lineage_members lm JOIN sessions m ON m.id = lm.id GROUP BY lm.root)
SELECT r.id, tip.id, r.title, r.source, tip.model, tip.billing_provider, r.started_at,
       COALESCE(agg.activity, r.last_activity_at, r.started_at), COALESCE(agg.messages, 0),
       ({_PREVIEW} ORDER BY m.timestamp, m.id LIMIT 1),
       r.pinned, r.archived, r.parent_session_id, COALESCE(tip.cwd, r.cwd), tip.ended_at IS NOT NULL,
       COALESCE(agg.input, 0), COALESCE(agg.output, 0), COALESCE(agg.cache_read, 0), COALESCE(agg.reasoning, 0),
       COALESCE(agg.calls, 0), agg.cost, r.title_source,
       COALESCE((SELECT length(p.prompt) FROM system_prompts p WHERE p.hash = tip.system_prompt_hash),
                length(tip.system_prompt)),
       COALESCE(tip.last_read_at = 0 OR agg.activity > tip.last_read_at, 0),
       tip.project_id, {lineage.branch_parent("r")},
       CASE WHEN instr(tip.model_config, '"_reasoning"') > 0 THEN tip.model_config END,
       CASE WHEN r.parent_session_id IS NOT NULL AND instr(r.model_config, '"_branched_from"') > 0 THEN
            CASE WHEN {_FORK_BOUNDARY} >= 0 THEN ({_PREVIEW} AND m.id > {_FORK_BOUNDARY} ORDER BY m.id LIMIT 1)
            ELSE ({_PREVIEW} AND m.timestamp >= r.started_at - 0.001 ORDER BY m.timestamp, m.id LIMIT 1) END END,
       COALESCE(agg.cache_write, 0)
FROM page JOIN sessions r ON r.id = page.id
JOIN sessions tip ON tip.id = (SELECT t.id FROM lineage_members lm JOIN sessions t ON t.id = lm.id
                               WHERE lm.root = r.id ORDER BY t.started_at DESC, t.rowid DESC LIMIT 1)
LEFT JOIN agg ON agg.root = r.id
ORDER BY {{order}}
"""
_BY_IDS = "SELECT value, key FROM json_each(?)"
_LINEAGE = "SELECT value FROM json_each(?)"  # bound to `_members(conn, root)`
# Fetch sizable user context only to verify an upload or a confirmed widget prompt.
_VERIFY_USER = """m.role = 'user' AND (instr(m.display_metadata, '"uploads"') > 0 OR
                  (m.display_kind = 'hidden' AND instr(m.display_metadata, '"widget"') > 0))"""
_MESSAGE_COLUMNS = ("m.id, m.message_uid, m.session_id, m.role, m.content, m.tool_calls, m.tool_call_id, m.tool_name,"
                    " m.reasoning, m.finish_reason, m.timestamp, m.display_kind,"
                    f" CASE WHEN m.role = 'tool' OR ({_VERIFY_USER})"
                    " OR (m.role = 'user' AND instr(m.display_metadata, '\"withheld_prompt\"') > 0)"
                    " THEN m.display_metadata END,"
                    f" CASE WHEN {_VERIFY_USER} THEN m.api_content END")


def _session_row(row: Sequence[Any]) -> SessionRow:
    (ident, tip, title, source, model, provider, started, active, count, first, pinned, archived, parent, cwd,
     ended, input_tokens, output_tokens, cache_read, reasoning, calls, cost, title_source, prompt_chars,
     unread, project, branch_parent, config, branch_start, cache_write) = row
    return SessionRow(ident, tip, title, title_source, source, model, provider, started, active, count, _preview(first),
                      bool(pinned), bool(archived), parent, cwd, bool(ended), input_tokens, output_tokens,
                      cache_read, reasoning, calls, cost, prompt_chars or None, bool(unread), project, branch_parent,
                      pinned_effort(decode_metadata(config) or {}, model, provider) if config else None,
                      (_preview(branch_start) or None) if branch_parent else None, cache_write)


def _rows_by_id(conn: sqlite3.Connection, ids: Iterable[str]) -> dict[str, SessionRow]:
    sql = _ROWS_SQL.format(page=_BY_IDS, order="page.ord")
    return {row.id: row for row in map(_session_row, conn.execute(sql, (json.dumps(list(ids)),)))}


def rows_by_id(conn: sqlite3.Connection, ids: Iterable[str]) -> dict[str, SessionRow]:
    """The list rows of the conversations rooted at *ids* (an id that is no root is left out)."""
    return _rows_by_id(conn, ids)


def _root(conn: sqlite3.Connection, session_id: SessionId) -> SessionId:
    root = lineage.root_of(conn, session_id)  # looked up as given: an unknown id is a KeyError
    if root is None:
        raise KeyError(session_id)
    return root


def _members(conn: sqlite3.Connection, root: SessionId) -> str:
    """The conversation's row ids as a JSON array, for `_LINEAGE`."""
    return json.dumps(lineage.members(conn, root))


def _tip(conn: sqlite3.Connection, root: SessionId) -> SessionId:
    return lineage.members(conn, root)[-1]


def _row(conn: sqlite3.Connection, root: str) -> SessionRow:
    return _rows_by_id(conn, [root])[root]


# What history shows: each message once, at the place and with the content it was first stored
# with. A compaction that carries a row over stores a copy under the same uid (later in the file,
# a tool result possibly cut to a stub); the copy proves the message is still part of the
# conversation, the first row is what the user saw. Rows a rewind took back have no live or
# archived row left; compaction summaries are the model's view and never shown.
_SHOWN = (f"SELECT MIN(f.id) FROM messages f WHERE f.session_id IN ({_LINEAGE}) AND f.message_uid IN ("
          f"SELECT s.message_uid FROM messages s WHERE s.session_id IN ({_LINEAGE})"
          " AND (s.active = 1 OR s.compacted = 1) AND s._compressed_summary = 0) GROUP BY f.message_uid"
          f" UNION ALL SELECT n.id FROM messages n WHERE n.session_id IN ({_LINEAGE}) AND n.message_uid IS NULL"
          " AND (n.active = 1 OR n.compacted = 1) AND n._compressed_summary = 0")


# `_SHOWN` asked of one row `m` (bound twice to `_members`): what a page reads from the newest row down, so a
# page costs its own rows, not the conversation's (`UID_INDEX` answers the two uid lookups from the index alone).
_SHOWN_ROW = ("((m.message_uid IS NULL AND (m.active = 1 OR m.compacted = 1) AND m._compressed_summary = 0)"
              f" OR (m.message_uid IS NOT NULL AND m.id = (SELECT MIN(f.id) FROM messages f INDEXED BY {UID_INDEX}"
              f" WHERE f.message_uid = m.message_uid AND f.session_id IN ({_LINEAGE}))"
              f" AND EXISTS (SELECT 1 FROM messages s INDEXED BY {UID_INDEX} WHERE s.message_uid = m.message_uid"
              f" AND s.session_id IN ({_LINEAGE}) AND (s.active = 1 OR s.compacted = 1)"
              " AND s._compressed_summary = 0)))")
_NEWEST_SHOWN = {bounded: "SELECT {columns} FROM messages m WHERE m.session_id = ?"
                 + (" AND m.id < ?" if bounded else "") + f" AND {_SHOWN_ROW} ORDER BY m.id DESC LIMIT ?"
                 for bounded in (False, True)}


def _newest_shown(conn: sqlite3.Connection, members: Sequence[str], columns: str, before: int | None,
                  limit: int) -> list[Any]:
    """The newest *limit* rows history shows below row *before* (None: from the newest), newest first, with
    *columns* (the first must be `m.id`): each segment read down its own index range, the pages merged. A file
    without `UID_INDEX` (a reader that does not upgrade, or `main` dropped it) groups the whole
    conversation instead, as before: asking each row without the index would read the conversation per row."""
    ids = json.dumps(list(members))
    if conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'index' AND name = ?", (UID_INDEX,)).fetchone() is None:
        return conn.execute(f"SELECT {columns} FROM messages m WHERE m.id IN ({_SHOWN}) AND (? IS NULL OR m.id < ?)"
                            " ORDER BY m.id DESC LIMIT ?", (ids, ids, ids, before, before, limit)).fetchall()
    sql = _NEWEST_SHOWN[before is not None].format(columns=columns)
    bound = () if before is None else (before,)
    rows = [row for member in members for row in conn.execute(sql, (member, *bound, ids, ids, limit))]
    return sorted(rows, key=lambda row: row[0], reverse=True)[:limit]


def _shown_id(conn: sqlite3.Connection, root: SessionId, uid: str) -> int:
    """Where history shows the message stored under *uid* (its first row)."""
    row = conn.execute(f"SELECT MIN(id) FROM messages WHERE message_uid = ? AND session_id IN ({_LINEAGE})",
                       (uid, _members(conn, root))).fetchone()
    if row is None or row[0] is None:
        raise KeyError(uid)
    return row[0]


def _branch_boundary(conn: sqlite3.Connection, root: SessionId, uid: str) -> int:
    """An assistant action includes the tool replies immediately following it. Work in displayed
    order: a compacted row can have a much later physical copy, and a rewind can remove it."""
    start = _shown_id(conn, root, uid)
    ids = _members(conn, root)
    rows = conn.execute(f"SELECT id, role FROM messages WHERE id IN ({_SHOWN}) AND id >= ? ORDER BY id",
                        (ids, ids, ids, start))
    first = rows.fetchone()
    if first is None or first[0] != start:
        raise KeyError(uid)
    if first[1] == "assistant":
        for rowid, role in rows:
            if role != "tool":
                break
            start = rowid
    return start


def _stored_message(row: Sequence[Any], conn: sqlite3.Connection | None = None,
                    preview: int | None = None) -> StoredMessage:
    """One `_MESSAGE_COLUMNS` row; with *preview*, a long tool output also carries the preview a page sends."""
    (rowid, uid, session_id, role, raw, calls, call_id, tool_name, reasoning, finish, timestamp,
     kind, metadata, api_content) = row
    content, images = decode_content(raw)
    cut = None
    if conn is not None and preview is not None and role == "tool":
        cut = tool_preview.preview(conn, tool_preview.ToolRow(rowid, SessionId(session_id), tool_name or "", call_id,
                                                              raw), preview)
    return StoredMessage(rowid, uid, session_id, role, content, images, _tool_calls(calls), call_id, tool_name,
                         reasoning, finish, timestamp, kind, decode_metadata(metadata), api_content, cut)


class Catalog:
    def __init__(self, db: Database) -> None:
        self.db = db

    def get(self, session_id: str) -> SessionRow | None:
        def query(conn: sqlite3.Connection) -> SessionRow | None:
            try:
                return _row(conn, _root(conn, SessionId(session_id)))  # looked up as given
            except KeyError:
                return None

        return self.db.read(query)

    def message(self, rowid: int) -> StoredMessage | None:
        """One stored message by its `messages.id`, as `messages` returns it."""
        row = self.db.read(lambda conn: conn.execute(
            f"SELECT {_MESSAGE_COLUMNS} FROM messages m WHERE m.id = ?", (rowid,)).fetchone())
        return _stored_message(row) if row is not None else None

    def last_message(self, session_id: SessionId) -> int:
        """The newest `messages.id` the session holds, archived rows included (0 when none): a
        writer that remembers it can tell whether anyone else wrote since."""
        row = self.db.read(lambda conn: conn.execute(
            "SELECT MAX(id) FROM messages WHERE session_id = ?", (session_id,)).fetchone())
        return row[0] or 0

    def active_message(self, session_id: SessionId, uid: str) -> bool:
        """Whether the current model history still contains a particular displayed message."""
        return self.db.read(lambda conn: conn.execute(
            "SELECT 1 FROM messages WHERE session_id = ? AND message_uid = ? AND active = 1"
            " AND _compressed_summary = 0", (session_id, uid)).fetchone() is not None)

    def visible_message(self, session_id: SessionId, uid: str) -> StoredMessage | None:
        """Look up a delivery by message uid, with the same visibility and content as history."""
        def query(conn: sqlite3.Connection) -> StoredMessage | None:
            try:
                ids = _members(conn, _root(conn, session_id))
            except KeyError:
                return None
            row = conn.execute(
                f"SELECT {_MESSAGE_COLUMNS} FROM messages m WHERE m.message_uid = ? AND m.id IN ({_SHOWN})",
                (uid, ids, ids, ids)).fetchone()
            return _stored_message(row) if row is not None else None

        return self.db.read(query)

    def reply_to(self, session_id: SessionId, uid: str) -> str:
        """The final assistant text after this visible user message, before any later request.

        Use the same displayed order as history, even for a turn archived during compression.
        A missing or withdrawn request must never publish an answer from another turn.
        """
        def query(conn: sqlite3.Connection) -> str:
            root = _root(conn, session_id)
            start = _shown_id(conn, root, uid)
            ids = _members(conn, root)
            rows = conn.execute(
                f"SELECT id, role, content, tool_calls, display_kind FROM messages WHERE id IN ({_SHOWN})"
                " AND id >= ? AND role IN ('user', 'assistant') ORDER BY id", (ids, ids, ids, start))
            first = rows.fetchone()
            if first is None or first[0] != start or first[1] != "user":
                raise KeyError(uid)
            answer = ""
            for _, role, raw, calls, kind in rows:
                if role == "user":
                    break
                if kind not in ("hidden", "failed_turn") and not _tool_calls(calls):
                    text, _images = decode_content(raw)
                    if text:
                        answer = text
            return answer

        return self.db.read(query)

    def messages(self, session_id: SessionId, *, before: str | None, limit: int,
                 preview: int | None = None) -> tuple[list[StoredMessage], bool]:
        """The newest `limit` messages of the conversation older than message `before` (None: the
        newest), oldest first, and whether older ones exist: the live rows and the rows a compaction
        archived, each once, where and as it was first stored (`_SHOWN`). Compression summaries are
        the model's view of rows the user already has, so they are left out. With *preview* a long tool
        output also carries the preview a page sends (`tool_preview`)."""
        def query(conn: sqlite3.Connection) -> tuple[list[StoredMessage], bool]:
            root = _root(conn, session_id)
            bound = _shown_id(conn, root, before) if before is not None else None
            rows = _newest_shown(conn, lineage.members(conn, root), _MESSAGE_COLUMNS, bound, limit + 1)
            return [_stored_message(row, conn, preview) for row in reversed(rows[:limit])], len(rows) > limit

        return self.db.read(query)

    def shown_message(self, session_id: SessionId, uid: MessageUid) -> StoredMessage | None:
        """One message history shows in the conversation, whole (where it was first stored, as `messages` reads
        it); None when the conversation shows no message *uid*."""
        def query(conn: sqlite3.Connection) -> StoredMessage | None:
            root = _root(conn, session_id)
            try:
                rowid = _shown_id(conn, root, uid)
            except KeyError:
                return None
            row = conn.execute(
                f"SELECT {_MESSAGE_COLUMNS} FROM messages m WHERE m.id = ? AND EXISTS (SELECT 1 FROM messages s"
                f" WHERE s.message_uid = m.message_uid AND s.session_id IN ({_LINEAGE})"
                " AND (s.active = 1 OR s.compacted = 1) AND s._compressed_summary = 0)",
                (rowid, _members(conn, root))).fetchone()
            return _stored_message(row) if row is not None else None

        return self.db.read(query)

    def project_in_use(self, project: str) -> bool:
        """Whether a conversation has been explicitly filed under this project."""
        return self.db.read(lambda c: c.execute("SELECT 1 FROM sessions WHERE project_id = ? LIMIT 1",
                                               (project,)).fetchone() is not None)

    def update(self, session_id: SessionId, *, title: str | Unset | None = UNSET, pinned: bool | None = None,
               archived: bool | None = None, model: str | None = None, provider: str | None = None,
               cwd: str | None = None, unread: bool | None = None, project: ProjectMove | str | None = None,
               seen_through: str | None = None, effort: EffortChange | None = None) -> SessionRow:
        """Change a conversation's title, lineage-wide flags, or the model and folder of its next turn."""
        def change(conn: sqlite3.Connection) -> SessionRow:
            root = _root(conn, session_id)
            if archived or not isinstance(title, Unset):
                chat = bot_chat.holder(conn)
                if chat and chat.root == root:
                    if archived:
                        bot_chat.retire(conn, chat)
                    elif chat.hidden and title != bot_chat.TITLE:
                        raise BotChatProtected("Archive the agent chat to start fresh. Its name identifies it.")
            on_root: dict[str, Any] = {}
            if not isinstance(title, Unset):
                on_root["title"] = title or None
                on_root["title_source"] = "user" if title else None
            _set(conn, root, on_root)
            members = lineage.members(conn, root)
            tip = members[-1]
            assignment = project
            if isinstance(project, ProjectMove):
                current = conn.execute("SELECT project_id FROM sessions WHERE id = ?", (tip,)).fetchone()[0]
                if current != project.expected:
                    raise ProjectChanged("This chat's project changed in another window.")
                assignment = project.target
            flags = {key: int(value) for key, value in (("pinned", pinned), ("archived", archived))
                     if value is not None}
            for member in members:
                _set(conn, member, flags)
            if unread is not None:
                # A focus acknowledgement can cross a new reply in another window. Check
                # the same display order as history, inside the transaction stamping it.
                if seen_through is not None:
                    head = _newest_shown(conn, members, "m.id, m.message_uid", None, 1)
                    current = bool(head) and head[0][1] == seen_through
                else:
                    current = True
                if current:
                    lineage.mark_read(conn, members, read=not unread)
            on_tip: dict[str, Any] = {k: v for k, v in (("model", model), ("billing_provider", provider)) if v}
            if provider:
                # An explicit switch authorizes this provider's current destination.
                on_tip["billing_base_url"] = None
            if on_tip or effort is not None:
                _change_effort(conn, tip, model, provider, effort)
            _set(conn, tip, on_tip)
            if cwd is not None:
                # Invalidate outstanding git probes and the old folder's project assignment together.
                conn.execute("UPDATE sessions SET cwd = ?, git_branch = NULL, git_repo_root = NULL,"
                             " project_id = NULL, git_metadata_generation = git_metadata_generation + 1"
                             " WHERE id = ? AND cwd IS NOT ?", (cwd, tip, cwd))
            if project is not None:
                conn.executemany("UPDATE sessions SET project_id = ? WHERE id = ?",
                                 [(assignment, key) for key in members])
            return _row(conn, root)

        return self.db.write(change)

    def user_turns(self, session_id: SessionId) -> int:
        """The user messages the conversation holds."""
        return self.db.read(lambda conn: conn.execute(
            f"SELECT COUNT(*) FROM messages WHERE role = 'user' AND active = 1 AND session_id IN ({_LINEAGE})",
            (_members(conn, _root(conn, session_id)),)).fetchone()[0])

    def auto_title(self, session_id: SessionId, title: str, source: TitleSource) -> SessionRow | None:
        """Title the conversation at *source* authority (`derived` < `llm` < `user`), as `main`'s
        provenance rule says: never over a title of equal or higher authority. A name another
        conversation holds gets `#2`, `#3`... for a model title and is skipped for a derived one.
        None when nothing was written."""
        def change(conn: sqlite3.Connection) -> SessionRow | None:
            root = _root(conn, session_id)
            held, held_source = conn.execute("SELECT title, title_source FROM sessions WHERE id = ?",
                                             (root,)).fetchone()
            if held == bot_chat.TITLE:
                return None
            if held and _TITLE_RANK.get(held_source or "user", 3) >= _TITLE_RANK[source]:
                return None
            for attempt in range(1, 100 if source == "llm" else 2):
                candidate = title if attempt == 1 else f"{title} #{attempt}"
                try:
                    _set(conn, root, {"title": candidate, "title_source": source})
                except TitleTaken:
                    continue
                return _row(conn, root)
            return None

        return self.db.write(change)

    def delete(self, session_id: SessionId) -> bool:
        """Delete the whole conversation. Branches taken from it stay, as conversations of their own."""
        def change(conn: sqlite3.Connection) -> bool:
            try:
                root = _root(conn, session_id)
            except KeyError:
                return False
            retirement.delete(conn, tuple(lineage.members(conn, root)), time.time())
            return True

        return self.db.write(change)

    def branch(self, session_id: SessionId, *, new_id: SessionId, through: str | None, title: str | None,
               now: float) -> SessionRow:
        """An independent copy of the displayed history through the requested message and its
        tool results (None: all), configured as its tip. An older fork must not inherit a later
        compaction's summary. Retrying with the same `new_id` returns the branch already made."""
        def change(conn: sqlite3.Connection) -> SessionRow:
            root = _root(conn, session_id)
            if retirement.retired(conn, new_id):
                raise SessionExists(new_id)
            existing = conn.execute("SELECT model_config FROM sessions WHERE id = ?", (new_id,)).fetchone()
            if existing is not None:
                origin = _config(existing[0]).get("_branched_from")
                if origin in lineage.members(conn, root):
                    return _row(conn, _root(conn, new_id))
                raise SessionExists(new_id)
            tip = _tip(conn, root)
            bound = _branch_boundary(conn, root, through) if through is not None else None
            ids = _members(conn, root)
            name = title or next_title_in_lineage(conn, _row(conn, root).title or "branch")
            _insert_branch(conn, tip, new_id, name, "user" if title else "derived", now)
            copied = conn.execute(
                "INSERT INTO messages (session_id, role, content, tool_call_id, tool_calls, tool_name, timestamp,"
                " finish_reason, reasoning, reasoning_content, reasoning_details, api_content, display_kind,"
                " display_metadata, message_uid)"
                " SELECT ?, role, content, tool_call_id, tool_calls, tool_name, timestamp, finish_reason, reasoning,"
                " reasoning_content, reasoning_details, api_content, display_kind, display_metadata,"
                " lower(hex(randomblob(16))) FROM messages"
                f" WHERE id IN ({_SHOWN}) AND (? IS NULL OR id <= ?) ORDER BY id",
                (new_id, ids, ids, ids, bound, bound)).rowcount
            conn.execute(
                "UPDATE sessions SET message_count = ?, tool_call_count = (SELECT COALESCE(SUM(CASE WHEN"
                " json_valid(tool_calls) THEN json_array_length(tool_calls) ELSE 0 END), 0) FROM messages"
                " WHERE session_id = ?), model_config = json_set(model_config, '$._fork_after_row_id',"
                " (SELECT COALESCE(MAX(id), 0) FROM messages WHERE session_id = ?)) WHERE id = ?",
                (copied, new_id, new_id, new_id))
            return _row(conn, new_id)

        return self.db.write(change)

    def revision(self) -> int:
        """Bumped by the schema on every change a session list shows; equal values mean an
        unchanged list."""
        row = self.db.read(lambda conn: conn.execute(
            "SELECT value FROM state_meta WHERE key = 'sessions_list_revision'").fetchone())
        return int(row[0]) if row else 0


def _set(conn: sqlite3.Connection, session_id: str, values: dict[str, Any]) -> None:
    if not values:
        return
    columns = ", ".join(f"{column} = ?" for column in values)
    try:
        conn.execute(f"UPDATE sessions SET {columns} WHERE id = ?", (*values.values(), session_id))
    except sqlite3.IntegrityError as error:
        if "sessions.title" in str(error):
            holder = conn.execute("SELECT id FROM sessions WHERE title = ? AND id != ?",
                                  (values["title"], session_id)).fetchone()
            raise TitleTaken(values["title"], holder[0] if holder else None) from error
        raise


def _change_effort(conn: sqlite3.Connection, tip: str, model: str | None, provider: str | None,
                   change: EffortChange | None) -> None:
    old_model, old_provider, raw = conn.execute(
        "SELECT model, billing_provider, model_config FROM sessions WHERE id = ?", (tip,)).fetchone()
    previous = (old_model or "", old_provider or "")
    target = (model or previous[0], provider or previous[1])
    if change is not None and target != (change.model, change.provider):
        raise EffortConflict("The session model changed. Reload before choosing an effort level.")
    config = decode_metadata(raw) if raw is not None else {}
    if config is None:
        if change is not None:
            raise EffortConflict("The stored model settings are unreadable. Repair them before changing effort.")
        return
    if change and change.level:
        config["_reasoning"] = effort_pin(change.model, change.provider, change.level)
    elif "_reasoning" in config and (change or previous != target):
        del config["_reasoning"]
    else:
        return
    conn.execute("UPDATE sessions SET model_config = ? WHERE id = ?", (json.dumps(config), tip))


def _config(raw: str | None) -> dict[str, Any]:
    try:
        value = json.loads(raw) if raw else {}
    except ValueError:
        return {}
    return value if isinstance(value, dict) else {}


def _insert_branch(conn: sqlite3.Connection, tip: SessionId, new_id: SessionId, title: str, title_source: str,
                   now: float) -> None:
    # `_branched_from` keeps a branch its own conversation (`lineage.continues`) even when its
    # parent ended in compression.
    raw, source = conn.execute("SELECT model_config, source FROM sessions WHERE id = ?", (tip,)).fetchone()
    # A child of a scheduled run is an ordinary interactive chat. A continued run may already
    # have an interactive prompt, but the result and its read state still belong to its parent.
    options = {} if source == "cron" else _config(raw)
    for marker in ("cron_inbox", "cron_inbox_continued", "_fork_after_row_id"):
        options.pop(marker, None)
    config = json.dumps({**options, "_branched_from": tip})
    surface = "desktop" if source == "cron" else source
    try:
        conn.execute(
            "INSERT INTO sessions (id, source, created_source, model, model_config, system_prompt_hash, tool_names,"
            " cwd, billing_provider, billing_base_url, profile_name, parent_session_id, started_at,"
            " last_activity_at, title, title_source, project_id)"
            " SELECT ?, ?, ?, model, ?, CASE WHEN source <> 'cron' THEN system_prompt_hash END,"
            " CASE WHEN source <> 'cron' THEN tool_names END, cwd, billing_provider,"
            " billing_base_url, profile_name, id, ?, ?, ?, ?, project_id FROM sessions WHERE id = ?",
            (new_id, surface, surface, config, now, now, title, title_source, tip))
    except sqlite3.IntegrityError as error:
        if "sessions.title" in str(error):
            raise TitleTaken(title) from error
        raise
