"""The conversation catalog of `state.db`: list, open, read, search, rename, pin, archive, delete
and branch conversations.

A conversation is a lineage: compression continues it in a child row, so the user-facing identity
is the lineage root id (`hermes.store.lineage` derives it). Every verb here takes any row id of a
lineage and answers for the conversation; its newest row is the tip, where the next turn runs.
"""

import base64
import binascii
import json
import sqlite3
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from enum import Enum
from typing import Any, Final, Literal

from hermes.core.ids import SessionId
from hermes.store import lineage
from hermes.store.db import Database, StoreError

CONTENT_JSON_PREFIX: Final = "\x00json:"
PREVIEW_CHARS: Final = 120
HIDDEN_SOURCES: Final = ("subagent", "tool")
_TEXT_PARTS: Final = frozenset({"text", "input_text", "output_text"})
_IMAGE_PARTS: Final = frozenset({"image_url", "input_image", "image"})


class TitleTaken(StoreError):
    """Another conversation already carries this title (titles are unique in `state.db`)."""


class SessionExists(StoreError):
    """The id asked for a new session belongs to an unrelated session."""


type TitleSource = Literal["derived", "llm"]
_TITLE_RANK: Final = {"derived": 1, "llm": 2, "user": 3}


class Unset(Enum):
    TOKEN = 0


UNSET: Final = Unset.TOKEN


@dataclass(frozen=True, slots=True)
class SessionRow:
    """One conversation as a list shows it; usage is summed over every row of the lineage."""

    id: str                            # lineage root
    tip: str                           # newest row of the lineage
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
    parent: str | None                 # the session this conversation was branched from
    cwd: str | None
    ended: bool
    input_tokens: int
    output_tokens: int
    cache_read_tokens: int
    reasoning_tokens: int
    api_calls: int
    cost_usd: float | None
    system_prompt_chars: int | None    # the tip's stored system prompt; None before the first message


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


@dataclass(frozen=True, slots=True)
class SearchHit:
    session: SessionRow
    uid: str
    role: str
    snippet: str
    timestamp: float


@dataclass(frozen=True, slots=True)
class PageKey:
    """The ordering values of the last row of a page; the next page starts strictly after it."""

    activity: float | None
    started_at: float
    id: str

    def to_text(self) -> str:
        raw = json.dumps([self.activity, self.started_at, self.id], separators=(",", ":"))
        return base64.urlsafe_b64encode(raw.encode()).decode().rstrip("=")

    @classmethod
    def parse(cls, text: str) -> PageKey:
        try:
            value = json.loads(base64.urlsafe_b64decode(text + "=" * (-len(text) % 4)))
        except (binascii.Error, ValueError) as error:
            raise ValueError(f"not a page key: {text!r}") from error
        match value:
            case [None | int() | float() as activity, int() | float() as started, str() as ident] \
                    if not isinstance(activity, bool) and not isinstance(started, bool):
                return cls(None if activity is None else float(activity), float(started), ident)
        raise ValueError(f"not a page key: {text!r}")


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


# `{page}` yields (id, ord) of the roots to show; agg reads only those lineages.
_ROWS_SQL = f"""
WITH RECURSIVE page(id, ord) AS MATERIALIZED ({{page}}),
{lineage.members_walk("SELECT id FROM page")},
agg(root, messages, input, output, cache_read, reasoning, calls, cost, activity) AS (
    SELECT lm.root, SUM(m.message_count), SUM(m.input_tokens), SUM(m.output_tokens), SUM(m.cache_read_tokens),
           SUM(m.reasoning_tokens), SUM(m.api_call_count), SUM(COALESCE(m.actual_cost_usd, m.estimated_cost_usd)),
           MAX({lineage.freshest("m")})
    FROM lineage_members lm JOIN sessions m ON m.id = lm.id GROUP BY lm.root)
SELECT r.id, tip.id, r.title, r.source, tip.model, tip.billing_provider, r.started_at,
       COALESCE(agg.activity, r.last_activity_at, r.started_at), COALESCE(agg.messages, 0),
       (SELECT substr(ltrim({text_sql("m.content")}, char(32, 9, 10, 13)), 1, {PREVIEW_SOURCE_CHARS}) FROM messages m
        WHERE m.session_id = r.id AND m.role = 'user' AND m.active = 1 ORDER BY m.id LIMIT 1),
       r.pinned, r.archived, r.parent_session_id, COALESCE(tip.cwd, r.cwd), tip.ended_at IS NOT NULL,
       COALESCE(agg.input, 0), COALESCE(agg.output, 0), COALESCE(agg.cache_read, 0), COALESCE(agg.reasoning, 0),
       COALESCE(agg.calls, 0), agg.cost, r.title_source,
       COALESCE((SELECT length(p.prompt) FROM system_prompts p WHERE p.hash = tip.system_prompt_hash),
                length(tip.system_prompt)),
       agg.activity
FROM page JOIN sessions r ON r.id = page.id
JOIN sessions tip ON tip.id = (SELECT t.id FROM lineage_members lm JOIN sessions t ON t.id = lm.id
                               WHERE lm.root = r.id ORDER BY t.started_at DESC, t.rowid DESC LIMIT 1)
LEFT JOIN agg ON agg.root = r.id
ORDER BY {{order}}
"""
_BY_IDS = "SELECT value, key FROM json_each(?)"
_LIST_ORDER = "r.pinned DESC, agg.activity DESC, r.started_at DESC, r.id DESC"
_LINEAGE = "SELECT value FROM json_each(?)"  # bound to `_members(conn, root)`
_MESSAGE_COLUMNS = ("m.id, m.message_uid, m.session_id, m.role, m.content, m.tool_calls, m.tool_call_id, m.tool_name,"
                    " m.reasoning, m.finish_reason, m.timestamp, m.display_kind")


def _session_row(row: Sequence[Any]) -> SessionRow:
    (ident, tip, title, source, model, provider, started, active, count, first, pinned, archived, parent, cwd,
     ended, input_tokens, output_tokens, cache_read, reasoning, calls, cost, title_source, prompt_chars, _) = row
    return SessionRow(ident, tip, title, title_source, source, model, provider, started, active, count, _preview(first),
                      bool(pinned), bool(archived), parent, cwd, bool(ended), input_tokens, output_tokens,
                      cache_read, reasoning, calls, cost, prompt_chars or None)


def _rows_by_id(conn: sqlite3.Connection, ids: Iterable[str]) -> dict[str, SessionRow]:
    sql = _ROWS_SQL.format(page=_BY_IDS, order="page.ord")
    return {row.id: row for row in map(_session_row, conn.execute(sql, (json.dumps(list(ids)),)))}


def rows_by_id(conn: sqlite3.Connection, ids: Iterable[str]) -> dict[str, SessionRow]:
    """The list rows of the conversations rooted at *ids* (an id that is no root is left out)."""
    return _rows_by_id(conn, ids)


def _root(conn: sqlite3.Connection, session_id: str) -> SessionId:
    root = lineage.root_of(conn, SessionId(session_id))  # looked up as given: an unknown id is a KeyError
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


def _message_id(conn: sqlite3.Connection, root: SessionId, uid: str) -> int:
    """The row id of a shown message of the lineage (live, or archived by a compaction), by uid."""
    row = conn.execute(f"SELECT id FROM messages WHERE message_uid = ? AND (active = 1 OR compacted = 1)"
                       f" AND session_id IN ({_LINEAGE}) ORDER BY active DESC LIMIT 1",
                       (uid, _members(conn, root))).fetchone()
    if row is None:
        raise KeyError(uid)
    return row[0]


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


def _shown_id(conn: sqlite3.Connection, root: SessionId, uid: str) -> int:
    """Where history shows the message stored under *uid* (its first row)."""
    row = conn.execute(f"SELECT MIN(id) FROM messages WHERE message_uid = ? AND session_id IN ({_LINEAGE})",
                       (uid, _members(conn, root))).fetchone()
    if row is None or row[0] is None:
        raise KeyError(uid)
    return row[0]


def _stored_message(row: Sequence[Any]) -> StoredMessage:
    rowid, uid, session_id, role, raw, calls, call_id, tool_name, reasoning, finish, timestamp, kind = row
    content, images = decode_content(raw)
    return StoredMessage(rowid, uid, session_id, role, content, images, _tool_calls(calls), call_id, tool_name,
                         reasoning, finish, timestamp, kind)


def _page_sql(after: PageKey | None, limit: int, archived: bool, sources: tuple[str, ...],
              title: str | None) -> tuple[str, list[Any]]:
    """The roots of one list page: every conversation's root that passes the filters with its
    activity (the freshest of its rows), every pinned one first, then the unpinned ones after the
    key by a row-value comparison."""
    where = "r.hidden = 0 AND r.archived = ?"
    shown = sources or HIDDEN_SOURCES
    where += f" AND r.source {'IN' if sources else 'NOT IN'} ({', '.join('?' * len(shown))})"
    filters: list[Any] = [archived, *shown]
    if title:
        where += " AND r.title LIKE ? ESCAPE '\\'"
        filters.append("%" + title.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%")
    roots = (f"WITH RECURSIVE {lineage.WALK}, {lineage.CHAIN_ACTIVITY}, listed(id, pinned, at, started_at) AS ("
             f" SELECT r.id, r.pinned, COALESCE(ca.at, {lineage.freshest('r')}), r.started_at FROM sessions r"
             f" LEFT JOIN lineage_chain_activity ca ON ca.root = r.id WHERE {lineage.listed_root('r')} AND {where}) ")
    order = "ORDER BY at DESC, started_at DESC, id DESC"
    if after is None:
        seek, key = "", []
    elif after.activity is None:
        seek, key = " AND at IS NULL AND (started_at, id) < (?, ?)", [after.started_at, after.id]
    else:
        seek = " AND (at, started_at, id) < (?, ?, ?)"
        key = [after.activity, after.started_at, after.id]
    sql = f"SELECT * FROM (SELECT id, 0 FROM listed WHERE pinned = 0{seek} {order} LIMIT ?)"
    if after is not None:
        return roots + sql, [*filters, *key, limit + 1]
    pinned = f"SELECT * FROM (SELECT id, 0 FROM listed WHERE pinned = 1 {order})"
    return f"{roots}{pinned} UNION ALL {sql}", [*filters, limit + 1]


class Catalog:
    def __init__(self, db: Database) -> None:
        self.db = db

    def page(self, *, limit: int, after: PageKey | None, archived: bool, sources: tuple[str, ...],
             title: str | None) -> tuple[list[SessionRow], PageKey | None]:
        """One page of conversations, newest activity first. The first page (`after` None) leads
        with every pinned conversation, then `limit` unpinned ones; later pages hold unpinned only."""
        if limit < 1:
            raise ValueError(f"limit must be at least 1, got {limit}")
        page_sql, params = _page_sql(after, limit, archived, sources, title)
        sql = _ROWS_SQL.format(page=page_sql, order=_LIST_ORDER)
        rows = self.db.read(lambda conn: conn.execute(sql, params).fetchall())
        listed = [_session_row(row) for row in rows]
        pinned = sum(1 for row in listed if row.pinned) if after is None else 0
        if len(listed) - pinned <= limit:
            return listed, None
        last = rows[pinned + limit - 1]
        return listed[:pinned + limit], PageKey(last[-1], last[6], last[0])

    def get(self, session_id: str) -> SessionRow | None:
        def query(conn: sqlite3.Connection) -> SessionRow | None:
            try:
                return _row(conn, _root(conn, session_id))
            except KeyError:
                return None

        return self.db.read(query)

    def message(self, rowid: int) -> StoredMessage | None:
        """One stored message by its `messages.id`, as `messages` returns it."""
        row = self.db.read(lambda conn: conn.execute(
            f"SELECT {_MESSAGE_COLUMNS} FROM messages m WHERE m.id = ?", (rowid,)).fetchone())
        return _stored_message(row) if row is not None else None

    def last_message(self, session_id: str) -> int:
        """The newest `messages.id` the session holds, archived rows included (0 when none): a
        writer that remembers it can tell whether anyone else wrote since."""
        row = self.db.read(lambda conn: conn.execute(
            "SELECT MAX(id) FROM messages WHERE session_id = ?", (session_id,)).fetchone())
        return row[0] or 0

    def messages(self, session_id: str, *, before: str | None, limit: int) -> tuple[list[StoredMessage], bool]:
        """The newest `limit` messages of the conversation older than message `before` (None: the
        newest), oldest first, and whether older ones exist: the live rows and the rows a compaction
        archived, each once, where and as it was first stored (`_SHOWN`). Compression summaries are
        the model's view of rows the user already has, so they are left out."""
        def query(conn: sqlite3.Connection) -> tuple[list[StoredMessage], bool]:
            root = _root(conn, session_id)
            bound = _shown_id(conn, root, before) if before is not None else None
            ids = _members(conn, root)
            rows = conn.execute(
                f"SELECT {_MESSAGE_COLUMNS} FROM messages m WHERE m.id IN ({_SHOWN}) AND (? IS NULL OR m.id < ?)"
                " ORDER BY m.id DESC LIMIT ?",
                (ids, ids, ids, bound, bound, limit + 1)).fetchall()
            return [_stored_message(row) for row in reversed(rows[:limit])], len(rows) > limit

        return self.db.read(query)

    def search(self, query: str, *, limit: int, roles: tuple[str, ...]) -> list[SearchHit]:
        """Live messages matching every word of `query`, newest first. When no whole word matches,
        a query of 3+ characters is retried as a substring through the trigram index (which leaves
        out tool output and cron and subagent sessions)."""
        words = fts_query(query)
        if not words or not roles:
            return []
        hits = self.db.read(lambda conn: _search(conn, "messages_fts", words, limit, roles))
        if not hits and len(query.strip()) >= 3:
            phrase = '"' + query.strip().replace('"', '""') + '"'
            hits = self.db.read(lambda conn: _search(conn, "messages_fts_trigram", phrase, limit, roles))
        return hits

    def update(self, session_id: str, *, title: str | Unset | None = UNSET, pinned: bool | None = None,
               archived: bool | None = None, model: str | None = None, provider: str | None = None) -> SessionRow:
        """Change what was given: title, pin and archive mark the conversation (its root row);
        model and provider set what the next turn uses (its tip row). An empty title clears it."""
        def change(conn: sqlite3.Connection) -> SessionRow:
            root = _root(conn, session_id)
            on_root: dict[str, Any] = {}
            if not isinstance(title, Unset):
                on_root["title"] = title or None
                on_root["title_source"] = "user" if title else None
            if pinned is not None:
                on_root["pinned"] = int(pinned)
            if archived is not None:
                on_root["archived"] = int(archived)
            on_tip = {key: value for key, value in (("model", model), ("billing_provider", provider)) if value}
            _set(conn, root, on_root)
            _set(conn, _tip(conn, root), on_tip)
            return _row(conn, root)

        return self.db.write(change)

    def user_turns(self, session_id: str) -> int:
        """The user messages the conversation holds."""
        return self.db.read(lambda conn: conn.execute(
            f"SELECT COUNT(*) FROM messages WHERE role = 'user' AND active = 1 AND session_id IN ({_LINEAGE})",
            (_members(conn, _root(conn, session_id)),)).fetchone()[0])

    def auto_title(self, session_id: str, title: str, source: TitleSource) -> SessionRow | None:
        """Title the conversation at *source* authority (`derived` < `llm` < `user`), as `main`'s
        provenance rule says: never over a title of equal or higher authority. A name another
        conversation holds gets `#2`, `#3`... for a model title and is skipped for a derived one.
        None when nothing was written."""
        def change(conn: sqlite3.Connection) -> SessionRow | None:
            root = _root(conn, session_id)
            held, held_source = conn.execute("SELECT title, title_source FROM sessions WHERE id = ?",
                                             (root,)).fetchone()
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

    def delete(self, session_id: str) -> bool:
        """Delete the whole conversation. Branches taken from it stay, as conversations of their own."""
        def change(conn: sqlite3.Connection) -> bool:
            try:
                root = _root(conn, session_id)
            except KeyError:
                return False
            ids = _members(conn, root)
            rows = conn.execute("SELECT id, parent_session_id FROM sessions WHERE id IN (SELECT value FROM"
                                " json_each(?))", (ids,)).fetchall()
            conn.execute("UPDATE sessions SET parent_session_id = NULL WHERE parent_session_id IN"
                         " (SELECT value FROM json_each(?)) AND id NOT IN (SELECT value FROM json_each(?))",
                         (ids, ids))
            # The ledger rows hold the delete-guard trigger shut; they belong to the conversation.
            for sql in ("DELETE FROM session_admissions WHERE target_session_id IN (SELECT value FROM json_each(?))",
                        "DELETE FROM worker_receipts WHERE execution_id IN (SELECT execution_id FROM worker_executions"
                        " WHERE session_id IN (SELECT value FROM json_each(?)))",
                        "DELETE FROM worker_executions WHERE session_id IN (SELECT value FROM json_each(?))",
                        "DELETE FROM messages WHERE session_id IN (SELECT value FROM json_each(?))",
                        "DELETE FROM session_model_usage WHERE session_id IN (SELECT value FROM json_each(?))"):
                conn.execute(sql, (ids,))
            for ident in _children_first(rows):
                conn.execute("DELETE FROM sessions WHERE id = ?", (ident,))
            return True

        return self.db.write(change)

    def branch(self, session_id: str, *, new_id: str, through: str | None, title: str | None,
               now: float) -> SessionRow:
        """A new conversation `new_id` holding this one's live messages up to and including
        message `through` (None: all), configured as its tip. Retrying with the same `new_id`
        returns the branch already made."""
        def change(conn: sqlite3.Connection) -> SessionRow:
            root = _root(conn, session_id)
            existing = conn.execute("SELECT model_config FROM sessions WHERE id = ?", (new_id,)).fetchone()
            if existing is not None:
                origin = _config(existing[0]).get("_branched_from")
                if origin in lineage.members(conn, root):
                    return _row(conn, _root(conn, new_id))
                raise SessionExists(new_id)
            tip = _tip(conn, root)
            bound = _message_id(conn, root, through) if through is not None else None
            _insert_branch(conn, tip, new_id, title, now)
            copied = conn.execute(
                "INSERT INTO messages (session_id, role, content, tool_call_id, tool_calls, tool_name, timestamp,"
                " finish_reason, reasoning, reasoning_content, reasoning_details, message_uid)"
                " SELECT ?, role, content, tool_call_id, tool_calls, tool_name, timestamp, finish_reason, reasoning,"
                " reasoning_content, reasoning_details, lower(hex(randomblob(16))) FROM messages"
                f" WHERE session_id IN ({_LINEAGE}) AND active = 1 AND _compressed_summary = 0"
                " AND (? IS NULL OR id <= ?) ORDER BY id", (new_id, _members(conn, root), bound, bound)).rowcount
            conn.execute(
                "UPDATE sessions SET message_count = ?, tool_call_count = (SELECT COALESCE(SUM(CASE WHEN"
                " json_valid(tool_calls) THEN json_array_length(tool_calls) ELSE 0 END), 0) FROM messages"
                " WHERE session_id = ?) WHERE id = ?", (copied, new_id, new_id))
            return _row(conn, new_id)

        return self.db.write(change)

    def revision(self) -> int:
        """Bumped by the schema on every change a session list shows; equal values mean an
        unchanged list."""
        row = self.db.read(lambda conn: conn.execute(
            "SELECT value FROM state_meta WHERE key = 'sessions_list_revision'").fetchone())
        return int(row[0]) if row else 0


def _search(conn: sqlite3.Connection, table: str, match: str, limit: int, roles: tuple[str, ...]) -> list[SearchHit]:
    marks = ", ".join("?" * len(roles))
    rows = conn.execute(
        f"WITH RECURSIVE {lineage.WALK}"
        f" SELECT m.message_uid, m.role, snippet({table}, -1, '>>>', '<<<', '...', 16), m.timestamp, l.root"
        f" FROM {table} JOIN messages m ON m.id = {table}.rowid JOIN lineage l ON l.id = m.session_id"
        f" JOIN sessions r ON r.id = l.root"
        f" WHERE {table} MATCH ? AND m.active = 1 AND m.role IN ({marks}) AND r.hidden = 0"
        " ORDER BY m.id DESC LIMIT ?", (match, *roles, limit)).fetchall()
    sessions = _rows_by_id(conn, {root for *_, root in rows})
    return [SearchHit(sessions[root], uid, role, snippet.replace(CONTENT_JSON_PREFIX, ""), timestamp)
            for uid, role, snippet, timestamp, root in rows]


def _set(conn: sqlite3.Connection, session_id: str, values: dict[str, Any]) -> None:
    if not values:
        return
    columns = ", ".join(f"{column} = ?" for column in values)
    try:
        conn.execute(f"UPDATE sessions SET {columns} WHERE id = ?", (*values.values(), session_id))
    except sqlite3.IntegrityError as error:
        if "sessions.title" in str(error):
            raise TitleTaken(values["title"]) from error
        raise


def _config(raw: str | None) -> dict[str, Any]:
    try:
        value = json.loads(raw) if raw else {}
    except ValueError:
        return {}
    return value if isinstance(value, dict) else {}


def _insert_branch(conn: sqlite3.Connection, tip: str, new_id: str, title: str | None, now: float) -> None:
    # `_branched_from` keeps a branch its own conversation (`lineage.continues`) even when its
    # parent ended in compression.
    config = conn.execute("SELECT model_config FROM sessions WHERE id = ?", (tip,)).fetchone()[0]
    config = json.dumps({**_config(config), "_branched_from": tip})
    try:
        conn.execute(
            "INSERT INTO sessions (id, source, created_source, model, model_config, system_prompt_hash, tool_names,"
            " cwd, billing_provider, billing_base_url, profile_name, parent_session_id, started_at,"
            " last_activity_at, title)"
            " SELECT ?, source, source, model, ?, system_prompt_hash, tool_names, cwd, billing_provider,"
            " billing_base_url, profile_name, id, ?, ?, ? FROM sessions WHERE id = ?",
            (new_id, config, now, now, title or None, tip))
    except sqlite3.IntegrityError as error:
        if "sessions.title" in str(error):
            raise TitleTaken(title) from error
        raise


def _children_first(rows: Sequence[Sequence[Any]]) -> list[str]:
    """Row ids ordered so each comes before its parent (the parent FK refuses the reverse)."""
    parent = {ident: up for ident, up in rows}

    def level(ident: str) -> int:
        seen = {ident}
        up = parent.get(ident)
        while up in parent and up not in seen:
            seen.add(up)
            up = parent.get(up)
        return len(seen)

    return sorted(parent, key=level, reverse=True)
