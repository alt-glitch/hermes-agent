"""Conversations of `state.db` as one query: filter, search, sort and page, fast enough to run on each keystroke.

Every surface that lists or searches conversations asks this module (`query`), with a `SessionQuery`: the
command line's `hermes sessions list`, the wire's `sessions.query`, the API server's `/api/sessions`, the desktop's
chat list and the terminal's switcher. A row is a conversation (a lineage folded to its root, `hermes.store.lineage`),
never a segment.

How it stays fast on a large file: matches are grouped by conversation before anything else is read (FTS5 hands
rowids; nothing reads a message body for a row that is not on the page); the page is a keyset seek, so page 50 costs
what page 1 costs; snippets are made for the page's rows only, and their highlights come back as offsets.
"""

import base64
import binascii
import hashlib
import json
import sqlite3
import unicodedata
from collections.abc import Generator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Final, Literal, NewType, assert_never

from hermes.core.ids import MessageId, MessageUid, SessionId
from hermes.core.units import EpochSeconds
from hermes.store import bot_chat, lineage
from hermes.store.catalog import (
    DISCOVERABLE_MESSAGE,
    HIDDEN_SOURCES,
    PREVIEW_SOURCE_CHARS,
    SessionRow,
    fts_query,
    rows_by_id,
    text_sql,
)
from hermes.store.state_upgrade import TIMESTAMP_INDEX

if TYPE_CHECKING:
    from hermes.store.projects import Project

Cursor = NewType("Cursor", str)
"""Where the next page starts: opaque to callers, valid only for the query that issued it."""

type Sort = Literal["activity", "started", "relevance", "discovery"]
type SearchRole = Literal["user", "assistant", "tool"]

MAX_LIMIT: Final = 500
MIN_PREFIX: Final = 2
"""A last word this long or longer matches as a prefix; one letter alone would match most of the file."""


class BadCursor(ValueError):
    """The cursor was not issued for this query."""


# Filters: each one SQL condition over the conversation (`r` its root row, the members through `lineage_walk`).
# Each carries its `kind` last, so the wire decodes the union by it and a caller still builds one positionally.


# A surface's chats are stored as `local` once the gateway owns the row, with the surface in `created_source`.
SURFACE_GROUPS: Final = {"cli": ("cli",), "tui": ("tui",), "gui": ("desktop", "gui"), "desktop": ("desktop", "gui"),
                         "acp": ("acp",)}


@dataclass(frozen=True, slots=True)
class Sources:
    """Only conversations started on these sources (`cli`, `telegram`, ...); with `exclude`, all others. With
    `local`, a surface's name also matches the gateway's `local` rows that surface created (`SURFACE_GROUPS`)."""

    names: tuple[str, ...]
    exclude: bool = False
    local: bool = False
    kind: Literal["sources"] = "sources"


@dataclass(frozen=True, slots=True)
class InProfile:
    name: str
    kind: Literal["profile"] = "profile"


@dataclass(frozen=True, slots=True)
class Model:
    """Any segment of the conversation ran this model (a conversation that switched model matches both)."""

    name: str
    kind: Literal["model"] = "model"


@dataclass(frozen=True, slots=True)
class Provider:
    name: str
    kind: Literal["provider"] = "provider"


@dataclass(frozen=True, slots=True)
class Active:
    """Last activity inside [since, until)."""

    since: EpochSeconds | None = None
    until: EpochSeconds | None = None
    kind: Literal["active"] = "active"


@dataclass(frozen=True, slots=True)
class Started:
    since: EpochSeconds | None = None
    until: EpochSeconds | None = None
    kind: Literal["started"] = "started"


@dataclass(frozen=True, slots=True)
class HasToolCalls:
    value: bool = True
    kind: Literal["has_tool_calls"] = "has_tool_calls"


@dataclass(frozen=True, slots=True)
class Archived:
    """Without this filter only unarchived conversations are listed; `None` lists both."""

    value: bool | None = True
    kind: Literal["archived"] = "archived"


@dataclass(frozen=True, slots=True)
class Hidden:
    """Without this filter hidden rows (a bot's own chat, ...) are left out; `None` lists both."""

    value: bool | None = True
    kind: Literal["hidden"] = "hidden"


@dataclass(frozen=True, slots=True)
class Title:
    """The title holds this text (case-insensitively, as `LIKE`)."""

    contains: str
    kind: Literal["title"] = "title"


@dataclass(frozen=True, slots=True)
class MinMessages:
    """Some segment of the conversation holds at least this many messages."""

    count: int
    kind: Literal["min_messages"] = "min_messages"


@dataclass(frozen=True, slots=True)
class Delegated:
    """Rows a subagent's run created (`_delegate_from` in `model_config`), or (False) every other row."""

    value: bool = True
    kind: Literal["delegated"] = "delegated"


@dataclass(frozen=True, slots=True)
class Standalone:
    """Only a conversation of its own: a root with no parent, a /branch fork or a /new (reset) continuation; never
    a subagent's run or another row hanging below a session (what `hermes sessions list` shows)."""

    kind: Literal["standalone"] = "standalone"


@dataclass(frozen=True, slots=True)
class Pinned:
    value: bool = True
    kind: Literal["pinned"] = "pinned"


type Filter = (Sources | InProfile | Model | Provider | Active | Started | HasToolCalls | Archived | Pinned | Hidden
               | Title | MinMessages | Delegated | Standalone)


@dataclass(frozen=True, slots=True, kw_only=True)
class SessionQuery:
    text: str = ""
    """Words matched in messages (the last one as a prefix, as a person types) and in titles. Empty: no search."""
    roles: tuple[SearchRole, ...] = ("user", "assistant")
    filters: tuple[Filter, ...] = ()
    sort: Sort = "activity"
    """Freshest first (with `text`: the newest matching message first, then conversations only their title
    matched, freshest first); newest started first; best match first; or Desktop discovery
    (session IDs anywhere in the chain, then messages, then titles anywhere in the chain)."""
    limit: int = 50
    after: Cursor | None = None
    rows: Literal["conversations", "segments"] = "conversations"
    """One row per conversation (its root), or one per stored session row, each ranked by its conversation."""
    offset: int = 0
    """Rows to skip before the page (for an API that pages by offset; a cursor is cheaper on deep pages)."""


@dataclass(frozen=True, slots=True)
class Span:
    """Characters [start, end) of a snippet that matched."""

    start: int
    end: int


@dataclass(frozen=True, slots=True)
class MessageMatch:
    """The text matched messages of the conversation; this is the newest of them."""

    snippet: str
    """One line around the match."""
    ranges: tuple[Span, ...]
    message: MessageUid | None
    """The message's stable id (what a client opens the transcript at); None for a row stored before uids."""
    role: str
    at: EpochSeconds
    hits: int
    """Messages of the conversation that matched (with `exact` false: at least this many; a keystroke search
    stops reading matches once its page is full)."""
    exact: bool = True
    kind: Literal["message"] = "message"


@dataclass(frozen=True, slots=True)
class TitleMatch:
    """Only the title matched."""

    snippet: str
    """The title."""
    ranges: tuple[Span, ...]
    kind: Literal["title"] = "title"


@dataclass(frozen=True, slots=True)
class IdentifierMatch:
    """The id of the matching segment. Open the conversation by its root as usual."""

    snippet: str
    ranges: tuple[Span, ...]
    kind: Literal["identifier"] = "identifier"


type Match = MessageMatch | TitleMatch | IdentifierMatch


@dataclass(frozen=True, slots=True)
class ConversationRow:
    session: SessionRow
    """The conversation as a list shows it (root, tip, title, usage over every segment, ...)."""
    match: Match | None = None


@dataclass(frozen=True, slots=True)
class QueryPage:
    rows: tuple[ConversationRow, ...]
    next: Cursor | None = None
    used: Literal["words", "substring", "none"] = "none"
    """Which index answered the text: whole words (with a prefix), the trigram index when no word matched, or none."""


def _condition(item: Filter) -> tuple[str, list[object]]:
    """SQL over the row `r` (and its conversation's members through `lineage_walk`) for one filter."""
    match item:
        case Sources(names, exclude, local):
            return _sources(names, exclude=exclude, local=local)
        case InProfile(name):
            return "r.profile_name = ?", [name]
        case Model(name):
            return _any_member("m.model = ?"), [name, name]
        case Provider(name):
            return _any_member("m.billing_provider = ?"), [name, name]
        case Active(since, until):
            return "(? IS NULL OR c.at >= ?) AND (? IS NULL OR c.at < ?)", [since, since, until, until]
        case Started(since, until):
            return "(? IS NULL OR r.started_at >= ?) AND (? IS NULL OR r.started_at < ?)", [since, since, until, until]
        case HasToolCalls(value):
            return f"{'' if value else 'NOT '}{_any_member('COALESCE(m.tool_call_count, 0) > 0')}", []
        case Archived(value):
            return ("1", []) if value is None else ("r.archived = ?", [int(value)])
        case Hidden(value):
            return ("1", []) if value is None else ("r.hidden = ?", [int(value)])
        case Pinned(value):
            return "r.pinned = ?", [int(value)]
        case Title(contains):
            escaped = contains.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            return "r.title LIKE ? ESCAPE '\\'", [f"%{escaped}%"]
        case MinMessages(count):
            return _any_member("m.message_count >= ?"), [count, count]
        case Delegated(value):
            return f"COALESCE({_marker('r', '_delegate_from')}, '') {'<>' if value else '='} ''", []
        case Standalone():
            return _STANDALONE, []
        case _:
            assert_never(item)


def _sources(names: tuple[str, ...], *, exclude: bool, local: bool) -> tuple[str, list[object]]:
    created = sorted({c for name in names for c in SURFACE_GROUPS.get(name, ())}) if local else []
    if not names:
        return ("1" if exclude else "0"), []
    if not created:
        return f"r.source {'NOT IN' if exclude else 'IN'} ({', '.join('?' * len(names))})", list(names)
    named = sorted(set(names) | set(created))
    sql = (f"(r.source IN ({', '.join('?' * len(named))}) OR (r.source = 'local'"
           f" AND r.created_source IN ({', '.join('?' * len(created))})))")
    return (f"NOT {sql}" if exclude else sql), [*named, *created]


def _marker(alias: str, key: str) -> str:
    """The fork marker *key* of *alias*'s `model_config` (NULL when absent or the cell is not JSON)."""
    column = f"{alias}.model_config"
    return f"json_extract(CASE WHEN json_valid({column}) THEN {column} ELSE '{{}}' END, '$.{key}')"


RESET_END_REASONS: Final = ("session_reset", "session_switch", "idle", "daily", "suspended", "resume_pending_expired")
_RESETS = ", ".join(f"'{reason}'" for reason in RESET_END_REASONS)
_STANDALONE: Final = (
    f"(r.parent_session_id IS NULL OR {_marker('r', '_branched_from')} IS NOT NULL"
    " OR EXISTS (SELECT 1 FROM sessions p WHERE p.id = r.parent_session_id AND p.end_reason = 'branched'"
    " AND r.started_at >= p.ended_at)"
    f" OR {_marker('r', '_reset_from')} IS NOT NULL"
    f" OR EXISTS (SELECT 1 FROM sessions p WHERE p.id = r.parent_session_id AND p.end_reason IN ({_RESETS})"
    " AND r.session_key IS NOT NULL AND r.session_key != '' AND r.session_key = p.session_key))"
    f" AND {_marker('r', '_delegate_from')} IS NULL")


def _any_member(test: str) -> str:
    """True when the row or a later segment of its conversation passes *test* (over alias `m`); the
    test's parameters are given twice, for the row and for the members."""
    on_root = test.replace("m.", "r.")
    return (f"({on_root} OR EXISTS (SELECT 1 FROM lineage_walk w JOIN sessions m ON m.id = w.id"
            f" WHERE w.root = r.id AND w.id <> r.id AND {test}))")


def _where(q: SessionQuery, *, exclude_ids: bool = False) -> tuple[str, list[object], str, list[object]]:
    """(SQL over the row `r`, its parameters, SQL over the conversation `c`, its parameters). Unless a filter
    says otherwise: no hidden row, no archived one, and no subagent or tool row (a `Sources` filter that names
    what to include, or `Sources((), exclude=True)`, "every source", replaces that last default)."""
    filters = q.filters
    clauses = [lineage.listed_root("r")] if q.rows == "conversations" else []
    params: list[object] = []
    if exclude_ids:
        # A conversation that qualified by ID already has its place, even if the
        # user mentioned that ID in the conversation or gave it the same title.
        clauses.append("NOT " + _any_member("m.id LIKE ? ESCAPE '\\'"))
        params.extend([_like(q.text)] * 2)
    if not any(isinstance(item, Hidden) for item in filters):
        clauses.append("r.hidden = 0")
    if not any(isinstance(item, Sources) and (not item.exclude or not item.names) for item in filters):
        clauses.append(f"r.source NOT IN ({', '.join('?' * len(HIDDEN_SOURCES))})")
        params.extend(HIDDEN_SOURCES)
    if not any(isinstance(item, Archived) for item in filters):
        clauses.append("r.archived = 0")
    late: list[str] = []
    late_params: list[object] = []
    for item in filters:
        sql, values = _condition(item)
        if isinstance(item, Active):
            late.append(sql)
            late_params.extend(values)
        else:
            clauses.append(sql)
            params.extend(values)
    return " AND ".join(clauses) or "1", params, " AND ".join(late) or "1", late_params


def _hits(table: str, roles: Sequence[str], *, scored: bool) -> str:
    """CTE `hits(root, message, n, score)`: per conversation, its newest matching message, how many matched and
    the best bm25 score (lower is better). Message bodies are not read."""
    marks = ", ".join("?" * len(roles))
    score = f"bm25({table})" if scored else "NULL"
    return (f"matched(id, score) AS MATERIALIZED (SELECT rowid, {score} FROM {table} WHERE {table} MATCH ?),"
            f" hits(root, message, n, score) AS MATERIALIZED (SELECT COALESCE(w.root, m.session_id), MAX(m.id),"
            f" COUNT(*), MIN(f.score) FROM matched f JOIN messages m ON m.id = f.id"
            f" LEFT JOIN lineage_walk w ON w.id = m.session_id WHERE {DISCOVERABLE_MESSAGE}"
            f" AND m.role IN ({marks}) GROUP BY 1)")


_KEYS: Final = {
    "activity": ("COALESCE(c.at, 0.0)", "c.started_at"),
    "started": ("c.started_at", "0.0"),
    "relevance": ("COALESCE(-h.score, 0.0)", "COALESCE(c.at, 0.0)"),
    # with text, "activity" is the newest matching message (its id), then title-only matches by activity
    "matched": ("COALESCE(h.message, 0.0)", "CASE WHEN h.message IS NULL THEN COALESCE(c.at, 0.0) ELSE 1.0 END"),
}


def _page_sql(q: SessionQuery, table: str | None, *, count: bool = False,
              project: tuple[str, list[str]] | None = None) -> tuple[str, list[object]]:
    # With text but no FTS table, _scan has already read the message hits. Seek the remaining
    # titles with the original search cursor and sort key (0, activity, id), before LIMIT.
    listing = replace(q, filters=(*q.filters, Title(q.text))) if q.text and table is None else q
    root_sql, root_params, late_sql, late_params = _where(listing)
    if project is not None:
        root_sql += " AND r.id IN (SELECT value FROM json_each(?))"
        root_params.append(json.dumps(project[1]))
    sort = "matched" if q.text and q.sort == "activity" else q.sort
    if sort == "discovery":  # without text
        sort = "activity"
    first, second = _KEYS["activity" if sort == "relevance" and table is None else sort]
    head = f"WITH RECURSIVE {lineage.WALK}, {lineage.CHAIN_ACTIVITY}"
    params: list[object] = []
    if table is not None:
        head += ", " + _hits(table, q.roles, scored=q.sort == "relevance")
        params += [_match_text(q.text, table), *q.roles]
    # `c` stays a plain CTE: the planner folds it into the outer query, so a matched conversation is looked up by
    # its primary key instead of the whole list being scanned once per match.
    if q.rows == "conversations":
        head += (f", c(id, at, started_at, title) AS (SELECT r.id, COALESCE(ca.at, {lineage.freshest('r')}),"
                 f" r.started_at, r.title FROM sessions r LEFT JOIN lineage_chain_activity ca ON ca.root = r.id"
                 f" WHERE {root_sql})")
    else:  # every row ranks by its conversation's activity (the freshest of its members), a later segment too
        head += (f", c(id, at, started_at, title) AS (SELECT r.id, COALESCE(ca.at, {lineage.freshest('cr')},"
                 f" r.started_at), r.started_at, r.title FROM sessions r JOIN lineage l ON l.id = r.id"
                 f" JOIN sessions cr ON cr.id = l.root LEFT JOIN lineage_chain_activity ca ON ca.root = l.root"
                 f" WHERE {root_sql})")
    params += root_params
    where = [late_sql]
    params += late_params
    if table is None:
        source = "c LEFT JOIN (SELECT NULL AS id, NULL AS message, 0 AS n, NULL AS score) h ON 0"
    else:
        head += (", cand(id, message, n, score) AS MATERIALIZED (SELECT root, message, n, score FROM hits UNION ALL"
                 " SELECT r.id, NULL, 0, NULL FROM sessions r WHERE r.title LIKE ? ESCAPE '\\'"
                 " AND r.id NOT IN (SELECT root FROM hits))")
        params.append(_like(q.text))
        source = "cand h JOIN c ON c.id = h.id"
    if count:
        return f"{head} SELECT COUNT(*) FROM {source} WHERE {' AND '.join(where)}", params
    if q.after is not None:
        k1, k2, ident = _decode(q.after, q, project[0] if project else None)
        where.append(f"({first}, {second}, c.id) < (?, ?, ?)")
        params += [k1, k2, ident]
    sql = (f"{head} SELECT c.id, {first}, {second}, h.message, h.n FROM {source} WHERE {' AND '.join(where)}"
           f" ORDER BY 2 DESC, 3 DESC, 1 DESC LIMIT ? OFFSET ?")
    return sql, [*params, q.limit + 1, q.offset]


def _clean(text: str) -> str:
    """Text is data, never FTS syntax (`fts_query` quotes every word). What cannot be bound or quoted goes here,
    once, for every use and for the cursor's fingerprint: a lone surrogate becomes U+FFFD, a control character
    (FTS5 ends a string at NUL) a space."""
    bound = text.encode("utf-8", "replace").decode("utf-8")
    return " ".join("".join(" " if unicodedata.category(c) == "Cc" else c for c in bound).split())


def _match_text(text: str, table: str) -> str:
    """Words as FTS5 strings, the last one a prefix (what a person is still typing); for the trigram index the
    whole text as one phrase (a substring)."""
    if table == "messages_fts_trigram":
        return '"' + text.strip().replace('"', '""') + '"'
    words = fts_query(text)
    return words + "*" if len(text.split()[-1]) >= MIN_PREFIX else words


def _like(text: str) -> str:
    return "%" + text.strip().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


def _fingerprint(q: SessionQuery, project: str | None = None) -> str:
    raw = json.dumps([q.text, q.roles, repr(q.filters), q.sort], separators=(",", ":"))
    if project is not None:
        # Bind the cursor to the project, independent of new arrivals since the first page.
        raw += "/project/" + project
    return hashlib.sha256(raw.encode()).hexdigest()[:12]


def _encode(k1: float, k2: float, ident: str, q: SessionQuery, project: str | None = None) -> Cursor:
    raw = json.dumps([k1, k2, ident, _fingerprint(q, project)], separators=(",", ":"))
    return Cursor(base64.urlsafe_b64encode(raw.encode()).decode().rstrip("="))


def _decode(cursor: Cursor, q: SessionQuery, project: str | None = None) -> tuple[float, float, str]:
    try:
        value = json.loads(base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4)))
    except (binascii.Error, ValueError) as error:
        raise BadCursor(cursor) from error
    match value:
        case [int() | float() as k1, int() | float() as k2, str() as ident, str() as mark] \
                if mark == _fingerprint(q, project):
            return float(k1), float(k2), ident
    raise BadCursor(cursor)


@dataclass(frozen=True, slots=True)
class Selection:
    """Which rows a query selects, in order, before anything is read for them: what a caller with its own row
    shape (the API's columns, the command line's lines) reads its rows for."""

    ids: tuple[str, ...]
    next: Cursor | None
    more: bool
    """Rows past this page exist (with an offset page there is no cursor; this says whether to ask again)."""
    used: Literal["words", "substring", "none"]


@contextmanager
def snapshot(conn: sqlite3.Connection) -> Generator[None]:
    """Keep related reads together even if a second process edits or compacts the conversation.
    A caller's transaction already provides the snapshot."""
    if conn.in_transaction:
        yield
        return
    with conn:
        conn.execute("BEGIN")
        yield


@dataclass(frozen=True, slots=True)
class BotActivity:
    session: SessionId | None = None
    tip: SessionId | None = None
    last_active_at: float = 0
    preview: str = ""


_LATEST_VISIBLE_WORDS = f"""
SELECT substr(trim({text_sql("m.content")}, char(32, 9, 10, 13)), 1, {PREVIEW_SOURCE_CHARS}) AS words
FROM messages m
WHERE m.session_id = ? AND m.active = 1 AND m.role IN ('user', 'assistant')
  AND COALESCE(m.display_kind, '') <> 'hidden' AND m._compressed_summary = 0 AND words <> ''
ORDER BY m.id DESC LIMIT 1
"""


def bot_activity(conn: sqlite3.Connection) -> BotActivity:
    """Use the same snapshot for selection and text. A tie goes to the permanent Bot Chat."""
    with snapshot(conn):
        chat = bot_chat.holder(conn)
        candidates = list(select(conn, SessionQuery(limit=1)).ids)
        if chat and not chat.archived and chat.root not in candidates:
            candidates.insert(0, chat.root)
        if not candidates:
            return BotActivity()
        rows = rows_by_id(conn, candidates)
        newest = max((rows[key] for key in candidates), key=lambda row: row.last_active_at)
        line = conn.execute(_LATEST_VISIBLE_WORDS, (newest.tip,)).fetchone()
        text = " ".join(line[0].split()) if line else ""
        preview = text[:80] + "..." if len(text) > 80 else text
        return BotActivity(SessionId(newest.id), SessionId(newest.tip), newest.last_active_at, preview)


def query(conn: sqlite3.Connection, q: SessionQuery) -> QueryPage:
    """One page of conversations for *q*, as a list shows them (`select`, then each row read once)."""
    if not 1 <= q.limit <= MAX_LIMIT:
        raise ValueError(f"limit must be 1..{MAX_LIMIT}, got {q.limit}")
    q = replace(q, text=_clean(q.text))
    with snapshot(conn):
        found, more, table = _select(conn, q)
        sessions = rows_by_id(conn, [hit.root for hit in found])
        rows = tuple(ConversationRow(sessions[hit.root], _match(conn, table, q.text, sessions[hit.root].title, hit))
                     for hit in found)
    return QueryPage(rows, _next(found, more, q), _used(table))


def select(conn: sqlite3.Connection, q: SessionQuery) -> Selection:
    """The ids of one page for *q*, in order (no limit cap: a caller inside the core may list everything)."""
    if q.limit < 1:
        raise ValueError(f"limit must be at least 1, got {q.limit}")
    q = replace(q, text=_clean(q.text))
    found, more, table = _select(conn, q)
    return Selection(tuple(hit.root for hit in found), _next(found, more, q), more, _used(table))


def _select(conn: sqlite3.Connection, q: SessionQuery) -> tuple[list[_Hit], bool, str | None]:
    """The page's hits, whether more follow, and the index that answered the text. With text, whole words are
    tried first; when none match and the text has three characters or more, the trigram index finds it as a
    substring (as `main`'s search does)."""
    if q.rows == "segments" and q.text:
        raise ValueError("a text search lists conversations, not segments")
    if q.offset and q.after is not None:
        raise ValueError("a page has a cursor or an offset, not both")
    tables: tuple[str | None, ...] = (None,)
    if q.text:
        tables = ("messages_fts", "messages_fts_trigram") if len(q.text) >= 3 else ("messages_fts",)
    if q.text and q.sort == "discovery":
        wanted = q.offset + q.limit
        ids = _metadata(conn, replace(q, limit=wanted), identifiers=True)
        if len(ids) > wanted:
            return ids[q.offset:wanted], True, None
        rest = replace(q, limit=wanted - len(ids), offset=0)
        for table in tables:
            assert table is not None
            hits, more, matched = _scan(conn, rest, table)
            if matched:
                break
        return (ids + hits)[q.offset:], more, table
    if q.text and q.sort == "activity" and q.rows == "conversations" and not q.offset:
        newest: list[_Hit] = []
        more = matched = False
        for table in tables:
            assert table is not None
            newest, more, matched = _scan(conn, q, table)
            if newest or (q.after is not None and matched):
                break
        return newest, more, table
    if not q.text and q.sort == "activity" and q.rows == "conversations" and not q.offset:
        top = _pinned(conn, q) if any(isinstance(f, Pinned) and f.value for f in q.filters) else None
        top = top or _freshest_first(conn, q)
        if top is not None:
            return top[0], top[1], None
    found: list[_Hit] = []
    table: str | None = None
    for table in tables:
        sql, params = _page_sql(q, table)
        found = [_hit(tuple(row)) for row in conn.execute(sql, params)]
        if found or q.after is not None:
            break
    return found[:q.limit], len(found) > q.limit, table


SCAN_CHUNK: Final = 512


# Discovery uses the same two cursor keys as the other sorts. The first ranks
# exact, prefix and substring ID matches (4, 3, 2), messages (1), then titles (0).
# The second is activity for metadata and the newest matching rowid for messages.
def _metadata(conn: sqlite3.Connection, q: SessionQuery, *, identifiers: bool) -> list[_Hit]:
    after = _decode(q.after, q) if q.after is not None else None
    if identifiers and after is not None and after[0] < 2:
        return []
    root_sql, root_params, late_sql, late_params = _where(q, exclude_ids=not identifiers)
    params: list[str | float | int | None]
    if identifiers:
        label = "s.id"
        priority = "CASE WHEN s.id = ? COLLATE NOCASE THEN 4 WHEN instr(lower(s.id), lower(?)) = 1 THEN 3 ELSE 2 END"
        test = "s.id LIKE ? ESCAPE '\\'"
        params = [q.text, q.text, _like(q.text)]
    else:
        label, priority = "s.title", "0"
        test = "s.title LIKE ? ESCAPE '\\'"
        params = [_like(q.text)]
        compact = "".join(c for c in q.text if c.isalnum())
        if compact:
            test += " OR replace(replace(replace(replace(s.title, '-', ''), '_', ''), '.', ''), ' ', '') LIKE ?"
            params.append(_like(compact))
    # Rank only matching segments, keeping one per conversation. Join the
    # resulting roots for the usual profile, source, archive and activity filters.
    # CROSS JOIN keeps SQLite looking up those roots by primary key. The reverse
    # plan scanned every first-place match for each session on common prefixes.
    sql = f"""
        WITH RECURSIVE {lineage.WALK}, {lineage.CHAIN_ACTIVITY},
        candidates AS (
            SELECT COALESCE(w.root, s.id) AS root, s.id AS segment, {label} AS label, {priority} AS priority
            FROM sessions s LEFT JOIN lineage_walk w ON w.id = s.id WHERE {test}),
        ranked AS (
            SELECT *, row_number() OVER (PARTITION BY root ORDER BY priority DESC, segment) AS place FROM candidates),
        c AS (
            SELECT r.id, h.label, h.priority, COALESCE(ca.at, {lineage.freshest('r')}, 0.0) AS at
            FROM ranked h CROSS JOIN sessions r ON r.id = h.root LEFT JOIN lineage_chain_activity ca ON ca.root = r.id
            WHERE h.place = 1 AND {root_sql})
        SELECT c.id, c.priority, c.at, c.label FROM c WHERE {late_sql}
    """
    seek = " AND (c.priority, c.at, c.id) < (?, ?, ?)" if after is not None else ""
    sql += seek + " ORDER BY 2 DESC, 3 DESC, 1 DESC LIMIT ?"
    values = [*params, *root_params, *late_params, *(after or ()), q.limit + 1]
    found: list[_Hit] = []
    for root, rank, at, snippet in conn.execute(sql, values):
        ranges = _spans(snippet, [q.text], prefix=False)
        match = IdentifierMatch(snippet, ranges) if identifiers else TitleMatch(snippet, ranges)
        found.append(_Hit(root, rank, _key(at), None, 0, metadata=match))
    return found


def _scan(conn: sqlite3.Connection, q: SessionQuery, table: str) -> tuple[list[_Hit], bool, bool]:
    """A keystroke's page, newest match first, reading only as many matches as the page needs: the index's
    rowids newest first in chunks, each new conversation filtered once, stopping at `limit + 1` admitted
    conversations past the cursor. When the matches run out, conversations only their title matched follow,
    freshest first. (page, more, whether any message matched at all)."""
    match = _match_text(q.text, table)
    after = _decode(q.after, q) if q.after is not None else None
    roles = ", ".join("?" * len(q.roles))
    newest: dict[str, int] = {}          # root -> its newest matching message, in the order first seen
    counts: dict[str, int] = {}
    roots: dict[str, str] = {}           # session -> its conversation's root
    admitted: set[str] = set()
    exhausted = False

    def page() -> list[_Hit]:
        rows = []
        for root, message in newest.items():
            if root in admitted:
                keys = (1.0, float(message)) if q.sort == "discovery" else (float(message), 1.0)
                rows.append(_Hit(root, *keys, MessageId(message), counts[root], exhausted))
        return [hit for hit in rows if after is None or (hit.first, hit.second, hit.root) < after]

    # One statement read in chunks: a prefix's doclist is expanded once, not once per chunk.
    matches = conn.execute(f"SELECT rowid FROM {table} WHERE {table} MATCH ? ORDER BY rowid DESC", (match,))
    while len(page()) <= q.limit:
        rowids = [row[0] for row in matches.fetchmany(SCAN_CHUNK)]
        if not rowids:
            exhausted = True
            break
        fresh: list[str] = []
        found = conn.execute(
            "SELECT m.id, m.session_id FROM messages m WHERE m.id IN (SELECT value FROM json_each(?))"
            f" AND {DISCOVERABLE_MESSAGE} AND m.role IN ({roles}) ORDER BY m.id DESC",
            (json.dumps(rowids), *q.roles)).fetchall()
        # The chunk's new sessions' roots in one statement, not one walk per session.
        roots |= lineage.roots_of(conn, (session for _, session in found if session not in roots))
        for message, session in found:
            root = roots.setdefault(session, session)
            if root not in newest:
                newest[root], counts[root] = message, 0
                fresh.append(root)
            counts[root] += 1
        admitted |= _admit(conn, q, fresh).keys()
    matches.close()
    if q.sort == "discovery" and not admitted and table == "messages_fts" and len(q.text) >= 3:
        # Trigrams get a chance before we fill this page with title matches.
        return [], False, False
    found = page()
    if exhausted and len(found) <= q.limit:
        # Allow for every title that could duplicate a message hit, including on earlier pages.
        titles = replace(q, limit=q.limit + len(newest))
        if q.sort == "discovery":
            found.extend(hit for hit in _metadata(conn, titles, identifiers=False) if hit.root not in newest)
        else:
            sql, params = _page_sql(titles, None)
            found.extend(_hit(tuple(row)) for row in conn.execute(sql, params) if row[0] not in newest)
    return found[:q.limit], len(found) > q.limit, bool(newest)


def _admit(conn: sqlite3.Connection, q: SessionQuery, roots: Sequence[str]) -> dict[str, float]:
    return {root: at for root, (at, _) in _admit_rows(conn, q, roots).items()}


def _admit_rows(conn: sqlite3.Connection, q: SessionQuery, roots: Sequence[str]) -> dict[str, tuple[float, object]]:
    """Of *roots* (conversation roots), those *q*'s filters admit, with their activity. The lineage walk is made
    for these conversations only (the whole-table walk is what a keystroke cannot afford on a large file)."""
    if not roots:
        return {}
    root_sql, root_params, late_sql, late_params = _where(q, exclude_ids=q.sort == "discovery" and bool(q.text))
    sql = (f"WITH RECURSIVE {lineage.members_walk('SELECT value FROM json_each(?1)')},"
           f" lineage_walk(id, root) AS (SELECT id, root FROM lineage_members), {lineage.CHAIN_ACTIVITY},"
           f" c(id, at, started_at, title) AS (SELECT r.id, COALESCE(ca.at, {lineage.freshest('r')}), r.started_at,"
           f" r.title FROM sessions r LEFT JOIN lineage_chain_activity ca ON ca.root = r.id"
           f" WHERE r.id IN (SELECT value FROM json_each(?1)) AND {root_sql})"
           f" SELECT c.id, COALESCE(c.at, 0.0), c.started_at FROM c WHERE {late_sql}")
    return {str(ident): (_key(at), started) for ident, at, started in conn.execute(
        sql, (json.dumps(list(roots)), *root_params, *late_params))}


TOP_CHUNK: Final = 256
"""Rows read from each stream between two looks at what is settled."""
TOP_GIVE_UP: Final = 32768
"""Rows a page may read before the whole-table query is the cheaper one: read so far, or foreseen at the rate the
filters admit what is read (measured on 12,011 sessions, 975k messages: an unfiltered page reads 3-10k rows, 40-90 ms
cold; a filter admitting one conversation in 40, `Sources(("discord",))`, would read past 65k rows a page, 1.2 s,
against 0.03 s for the whole-table query)."""
TOP_JUDGE: Final = 1024
"""Rows read before the rate the filters admit them is trusted."""
TOP_FROM: Final = 2000
"""Sessions below which the whole-table query is cheaper than reading the freshest first."""
_ACTIVITY_ORDER: Final = "ORDER BY COALESCE(last_activity_at, started_at) DESC, started_at DESC"
_STAMPS: Final = {
    False: f"SELECT id, COALESCE(last_activity_at, started_at) FROM sessions {_ACTIVITY_ORDER}",
    True: "SELECT id, COALESCE(last_activity_at, started_at) FROM sessions"
          f" WHERE COALESCE(last_activity_at, started_at) <= ? {_ACTIVITY_ORDER}"}
_MESSAGES: Final = {
    False: f"SELECT session_id, timestamp FROM messages INDEXED BY {TIMESTAMP_INDEX}"
           f" WHERE timestamp {lineage.IN_WINDOW} ORDER BY timestamp DESC",
    # The cursor is the range's top (the window's top clamped to it): with `IN_WINDOW AND timestamp <= ?` SQLite
    # starts at the window's constant top and walks every fresher message first (3.8 s for a deep page, 975k).
    True: f"SELECT session_id, timestamp FROM messages INDEXED BY {TIMESTAMP_INDEX}"
          f" WHERE timestamp BETWEEN {lineage.WINDOW[0]!r} AND ? ORDER BY timestamp DESC"}
# Sessions neither read places by their activity: a stamp outside the trusted window (or not a number), or no
# stamp and a start outside it. Few; always candidates. Asked of `main`'s activity index (the stamp, else the start:
# `COALESCE(last_activity_at, started_at)`), each side of the window a range of it, so finding the few costs the
# few, not a read of every session (text and blobs sort above every number: past the window's top, as before).
_ACTIVITY: Final = "COALESCE(last_activity_at, started_at)"
_UNSTAMPED: Final = (f"SELECT id FROM sessions WHERE {_ACTIVITY} IS NULL OR {_ACTIVITY} < {lineage.WINDOW[0]!r}"
                     f" OR {_ACTIVITY} > {lineage.WINDOW[1]!r}")
# Whether the file holds at least `TOP_FROM` sessions, without counting all of them.
_LARGE: Final = "SELECT 1 FROM sessions LIMIT 1 OFFSET ?"


def _freshest_first(conn: sqlite3.Connection, q: SessionQuery) -> tuple[list[_Hit], bool] | None:
    """A page of a list by activity without computing every conversation's activity. Two index reads run side by
    side, each one statement read in chunks: sessions by their activity stamp (`main`'s own index) and messages
    newest first (`TIMESTAMP_INDEX`; `main` appends without stamping, so most of its sessions' stamps are behind
    their messages). Each session met for the first time has its conversation's root found and, once per
    conversation, its exact activity read and the filters applied; the page is settled when `limit + 1` admitted
    conversations are fresher than anything not yet read (a conversation's activity is the freshest stamp or
    message of any of its rows, so nothing unread can pass them). A later page (`q.after`) starts both reads at
    the cursor's activity: whatever follows the cursor has a stamp or a message no fresher than it. A page costs
    the rows fresher than its last conversation, never the whole table. None when the file lacks the index or
    is small, or the filters admit too few of what is read (then the whole-table query is the cheaper one)."""
    if conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'index' AND name = ?", (TIMESTAMP_INDEX,)).fetchone() \
            is None or conn.execute(_LARGE, (TOP_FROM - 1,)).fetchone() is None:
        return None
    after = _decode(q.after, q) if q.after is not None else None
    seek = () if after is None else (after[0],)
    stamps = conn.execute(_STAMPS[after is not None], seek)
    messages = conn.execute(_MESSAGES[after is not None], () if after is None else (min(after[0], lineage.WINDOW[1]),))
    met: set[str] = set()                            # sessions already looked at
    seen: set[str] = set()                           # conversations already put to the filters
    known: dict[str, tuple[float, object]] = {}      # admitted root -> (activity, started_at as stored)
    pending = [str(row[0]) for row in conn.execute(_UNSTAMPED)]  # their stamp sorts nowhere: always candidates
    read = 0
    # Where each read stands: the last value read (inf before the first chunk; -1 once the read is exhausted).
    # The read standing higher is advanced: it is the one holding the page back.
    heads = {stamps: float("inf"), messages: float("inf")}
    try:
        while True:
            top = max(heads.values())
            rows: list[Sequence[object]] = []
            for stream in [s for s, head in heads.items() if head == top and head >= 0]:
                chunk = stream.fetchmany(TOP_CHUNK)
                rows += chunk
                heads[stream] = _bound(chunk[-1][1]) if len(chunk) == TOP_CHUNK else -1.0
            read += len(rows)
            new = list(dict.fromkeys(s for s in [*pending, *(str(r[0]) for r in rows)] if s not in met))
            met.update(new)
            pending = []
            roots = lineage.roots_of(conn, new)
            fresh = [root for root in dict.fromkeys(str(roots.get(s, s)) for s in new) if root not in seen]
            seen.update(fresh)
            known |= _admit_ranked(conn, q, fresh)
            bound = max(heads.values())
            done = bound < 0
            ranked = sorted(((root, keys) for root, keys in known.items()
                             if after is None or _precedes((root, keys), after)),
                            key=lambda item: (item[1][0], _sqlite_order(item[1][1]), item[0]), reverse=True)
            final = ranked if done else [item for item in ranked if item[1][0] > bound]
            if done or len(final) > q.limit:
                page = final[:q.limit + 1]
                return ([_Hit(root, at, _key(started), None, 0) for root, (at, started) in page[:q.limit]],
                        len(page) > q.limit)
            if read >= TOP_GIVE_UP or (read >= TOP_JUDGE and read * (q.limit + 1) > TOP_GIVE_UP * max(len(ranked), 1)):
                return None  # too few of what is read pass the filters: the whole-table query is cheaper
    finally:
        stamps.close()
        messages.close()


def _pinned(conn: sqlite3.Connection, q: SessionQuery) -> tuple[list[_Hit], bool] | None:
    """Pinned conversations by activity: the pinned rows are few, so they are read by their flag and ranked
    here, instead of every conversation's activity being computed to find them. The flag is the root's, as the
    whole-table query reads it (`Pinned`)."""
    candidates = [str(row[0]) for row in conn.execute("SELECT id FROM sessions WHERE pinned = 1")]
    roots = lineage.roots_of(conn, candidates)
    known = _admit_ranked(conn, q, list(dict.fromkeys(str(roots[c]) for c in candidates if c in roots)))
    after = _decode(q.after, q) if q.after is not None else None
    ranked = sorted(((root, keys) for root, keys in known.items()
                     if after is None or _precedes((root, keys), after)),
                    key=lambda item: (item[1][0], _sqlite_order(item[1][1]), item[0]), reverse=True)
    return ([_Hit(root, at, _key(started), None, 0) for root, (at, started) in ranked[:q.limit]],
            len(ranked) > q.limit)


def _precedes(item: tuple[str, tuple[float, object]], after: tuple[float, float, str]) -> bool:
    """`(at, started_at, id) < cursor` for a ranked `(root, (at, started_at))`, as SQLite compares the row values
    the whole-table query seeks with: a NULL start compares as unknown (not before); text sorts above numbers."""
    ident, (activity, started) = item
    k1, k2, cursor = after
    if activity != k1:
        return activity < k1
    if not isinstance(started, int | float) or isinstance(started, bool):
        return False
    if started != k2:
        return started < k2
    return ident < cursor


def _bound(cell: object) -> float:
    """What a stamp read from a stream says about everything after it: a number bounds them; text (a damaged
    cell, which SQLite sorts above every number) bounds nothing."""
    return float(cell) if isinstance(cell, int | float) and not isinstance(cell, bool) else float("inf")


def _admit_ranked(conn: sqlite3.Connection, q: SessionQuery, roots: Sequence[str]) -> dict[str, tuple[float, object]]:
    return _admit_rows(conn, q, roots)


def _sqlite_order(cell: object) -> tuple[int, float | str]:
    """*cell* as SQLite orders a column of mixed types: NULL, then numbers, then text (a damaged file's
    `started_at` can hold text, and `main`'s list orders it so)."""
    match cell:
        case None:
            return 0, 0.0
        case int() | float():
            return 1, float(cell)
        case _:
            return 2, str(cell)


def pinned_first(conn: sqlite3.Connection, q: SessionQuery) -> tuple[list[SessionRow], Cursor | None]:
    """A sidebar's page: on the first page every pinned conversation *q* selects, then `q.limit` unpinned ones;
    later pages (`q.after`) hold unpinned ones only. The cursor is the unpinned list's."""
    with snapshot(conn):
        pinned = () if q.after is not None else select(
            conn, replace(q, filters=(*q.filters, Pinned(True)), limit=2**62)).ids
        rest = select(conn, replace(q, filters=(*q.filters, Pinned(False))))
        rows = rows_by_id(conn, [*pinned, *rest.ids])
    return [rows[ident] for ident in (*pinned, *rest.ids) if ident in rows], rest.next


def project_members(conn: sqlite3.Connection, projects: Sequence[Project], *,
                    include_archived: bool) -> dict[str, list[str]]:
    """Index the visible roots once for all projects. Only filing metadata is needed,
    even when an entire project falls outside the profile's first history page."""
    groups: dict[str, list[str]] = {project.id: [] for project in projects}
    if not groups:
        return groups
    # A folder can be offline. Compare the saved paths lexically like Desktop's projectAt.
    folders = sorted(((folder.path, project.id) for project in projects for folder in project.folders
                      if folder.path), key=lambda pair: -len(pair[0]))
    where, params, _, _ = _where(SessionQuery(filters=(Archived(None),)))
    sql = f"""WITH RECURSIVE {lineage.WALK},
        tips AS (SELECT w.root, w.id,
                        ROW_NUMBER() OVER (PARTITION BY w.root ORDER BY s.started_at DESC, s.rowid DESC) AS pos
                 FROM lineage_walk w JOIN sessions s ON s.id = w.id)
        SELECT r.id, tip.project_id, COALESCE(tip.cwd, r.cwd), {lineage.branch_parent("r")},
               r.archived, r.pinned, r.source
        FROM sessions r LEFT JOIN tips t ON t.root = r.id AND t.pos = 1
        JOIN sessions tip ON tip.id = COALESCE(t.id, r.id) WHERE {where}"""
    filed: dict[str, str | None] = {}
    parents: dict[str, str] = {}
    visible: list[str] = []
    for root, project, cwd, parent, archived, pinned, source in conn.execute(sql, params):
        # Pins and routine runs are listed in their own sections outside project pages.
        # Their filing still matters for any ordinary conversation branched from them.
        if (archived and include_archived) or (not archived and not pinned and source.strip().lower() != "cron"):
            visible.append(root)
        if project is not None:
            filed[root] = project if project in groups else None  # includes explicit detachment ("")
            continue
        if isinstance(cwd, str):
            for folder, pid in folders:
                if cwd == folder or (cwd.startswith(folder) and (
                        folder.endswith(("/", "\\")) or cwd[len(folder)] in "/\\")):
                    filed[root] = pid
                    break
        if parent and root not in filed:
            parents[root] = parent

    for root in visible:
        path: set[str] = set()
        current = root
        while current in parents and current not in path and current not in filed:
            path.add(current)
            current = parents[current]
        destination = filed.get(current)
        for branch in path:
            filed[branch] = destination
        if destination is not None:
            groups[destination].append(root)
    return groups


def project_page(conn: sqlite3.Connection, projects: Sequence[Project], pid: str, *,
                 include_archived: bool, limit: int, before: Cursor | None) -> tuple[list[SessionRow], Cursor | None]:
    """Use the history seek order and read previews only for the selected project page."""
    q = SessionQuery(limit=limit, after=before, filters=(Archived(None if include_archived else False),))
    with snapshot(conn):
        groups = project_members(conn, projects, include_archived=include_archived)
        sql, params = _page_sql(q, None, project=(pid, groups[pid]))
        selected = [_hit(tuple(row)) for row in conn.execute(sql, params)]
        ids = [hit.root for hit in selected[:limit]]
        rows = rows_by_id(conn, ids)
        after = None
        if len(selected) > limit:
            tail = selected[limit - 1]
            after = _encode(tail.first, tail.second, tail.root, q, pid)
        return [rows[key] for key in ids], after


def count(conn: sqlite3.Connection, q: SessionQuery) -> int:
    """How many rows *q* selects over every page (no text search: a count of matches is not a list's)."""
    if q.text:
        raise ValueError("a count takes filters, not text")
    sql, params = _page_sql(q, None, count=True)
    return int(conn.execute(sql, params).fetchone()[0])


def _next(found: Sequence[_Hit], more: bool, q: SessionQuery) -> Cursor | None:
    return _encode(found[-1].first, found[-1].second, found[-1].root, q) if more and not q.offset else None


def _used(table: str | None) -> Literal["words", "substring", "none"]:
    return "none" if table is None else "words" if table == "messages_fts" else "substring"


@dataclass(frozen=True, slots=True)
class _Hit:
    """One row of a page query: the conversation's root, its two sort keys, its newest matching message."""

    root: str
    first: float
    second: float
    message: MessageId | None
    hits: int
    exact: bool = True
    metadata: IdentifierMatch | TitleMatch | None = None


def _hit(row: Sequence[object]) -> _Hit:
    match row:
        case [str(root), first, second, None | int() as message, hits]:
            return _Hit(root, _key(first), _key(second), None if message is None else MessageId(message),
                        hits if isinstance(hits, int) else 0)
    raise ValueError(f"unexpected page row {row!r}")


def _key(cell: object) -> float:
    """A sort key for the cursor. A damaged file can hold text in a time column (`main` keeps such a row and
    sorts it as SQLite does); the order is SQLite's, the cursor of such a row reads it as 0."""
    return float(cell) if isinstance(cell, int | float) and not isinstance(cell, bool) else 0.0


def _match(conn: sqlite3.Connection, table: str | None, text: str, title: str | None, hit: _Hit) -> Match | None:
    if hit.metadata is not None:
        return hit.metadata
    if table is None:
        return None
    words = _needles(text, table)
    if hit.message is not None:
        row = conn.execute(_WINDOW_SQL, (words[0].lower() if words else "", hit.message)).fetchone()
        if row is not None:
            snippet, ranges = _snippet(_window(row), words, prefix=table == "messages_fts")
            uid = None if row[3] is None else MessageUid(str(row[3]))
            return MessageMatch(snippet, ranges, uid, str(row[0]), EpochSeconds(float(row[1])), hit.hits, hit.exact)
    shown = title or ""
    return TitleMatch(shown, _spans(shown, words, prefix=False))


SNIPPET_CHARS: Final = 160
_WINDOW_SQL: Final = (
    f"SELECT role, timestamp, substr(body, max(1, instr(lower(body), ?1) - {SNIPPET_CHARS}), {SNIPPET_CHARS * 3}),"
    f" message_uid, tool_calls FROM (SELECT role, timestamp, message_uid, tool_calls,"
    f" COALESCE({text_sql('content')}, '') || char(10) || COALESCE(tool_name, '') AS body FROM messages WHERE id = ?2)")
"""The matched message's text and tool name around the first word, and its tool calls (the full-text index holds
all three: a search for a command finds the assistant row that ran it); `_window` adds the calls as words."""


def _window(row: tuple[object, ...]) -> str:
    """The text a snippet is cut from: the message's text window, then each tool call it made as a person reads it
    (`terminal echo checking the store`), never the JSON the provider sent."""
    return f"{row[2] or ''} {_call_words(row[4])}"


def _call_words(cell: object) -> str:
    """Stored tool calls (`[{"function": {"name", "arguments"}}]`) as words: each call's name and its argument
    values. A cell that is not that shape is shown as it is stored."""
    if not isinstance(cell, str) or not cell:
        return ""
    try:
        calls = json.loads(cell)
    except ValueError:
        return cell
    if not isinstance(calls, list):
        return cell
    return " · ".join(_call_text(call) for call in calls)


def _call_text(call: object) -> str:
    function = call.get("function", call) if isinstance(call, dict) else None
    if not isinstance(function, dict):
        return json.dumps(call, ensure_ascii=False)
    arguments = function.get("arguments")
    if isinstance(arguments, str):
        try:
            arguments = json.loads(arguments)
        except ValueError:
            return f"{function.get('name', '')} {arguments}"
    values = arguments.values() if isinstance(arguments, dict) else [arguments] if arguments else []
    shown = (value if isinstance(value, str) else json.dumps(value, ensure_ascii=False) for value in values)
    return " ".join([str(function.get("name", "")), *shown])


def _needles(text: str, table: str) -> list[str]:
    """What the snippet highlights: each word (word index) or the whole text (substring index)."""
    return text.split() if table == "messages_fts" else [text.strip()]


def _spans(text: str, needles: Sequence[str], *, prefix: bool) -> tuple[Span, ...]:
    """Where *needles* occur in *text*, case-insensitively; with *prefix*, only at the start of a word."""
    folded = text.lower() if len(text.lower()) == len(text) else text
    spans: set[tuple[int, int]] = set()
    for needle in (n.lower() for n in needles if n):
        start = folded.find(needle)
        while start >= 0:
            if not prefix or start == 0 or not folded[start - 1].isalnum():
                spans.add((start, start + len(needle)))
            start = folded.find(needle, start + 1)
    return tuple(Span(a, b) for a, b in sorted(spans))


def _snippet(window: str, needles: Sequence[str], *, prefix: bool) -> tuple[str, tuple[Span, ...]]:
    """One line of about `SNIPPET_CHARS` around the first match in *window*, and the matches in it as offsets."""
    line = " ".join(window.split())
    found = _spans(line, needles, prefix=prefix)
    begin = max(0, found[0].start - SNIPPET_CHARS // 3) if found else 0
    cut = line[begin:begin + SNIPPET_CHARS]
    lead = "…" if begin > 0 else ""
    tail = "…" if begin + SNIPPET_CHARS < len(line) else ""
    shift = len(lead) - begin
    inside = tuple(Span(f.start + shift, f.end + shift) for f in found
                   if f.start >= begin and f.end <= begin + SNIPPET_CHARS)
    return lead + cut + tail, inside


@dataclass(frozen=True, slots=True)
class Found:
    """A message of one conversation that the text matched (`find`)."""

    message: MessageUid
    role: str
    at: EpochSeconds
    snippet: str
    ranges: tuple[Span, ...]


def find(conn: sqlite3.Connection, session: SessionId, text: str, roles: Sequence[str],
         limit: int) -> tuple[tuple[Found, ...], bool]:
    """The messages of *session*'s conversation (every compression segment) that *text* matches, newest first, and
    whether more matched: a search inside one chat. Whole words first (the last a prefix), then, when none matched
    and the text has three characters or more, the trigram index as a substring, as `query` searches."""
    if not 1 <= limit <= MAX_LIMIT:
        raise ValueError(f"limit must be 1..{MAX_LIMIT}, got {limit}")
    text = _clean(text)
    members = lineage.conversation(conn, session)
    if not text or not members or not roles:
        return (), False
    marks = ", ".join("?" * len(roles))
    for table in ("messages_fts", "messages_fts_trigram") if len(text) >= 3 else ("messages_fts",):
        rows = conn.execute(
            f"SELECT m.id, m.message_uid FROM {table} f JOIN messages m ON m.id = f.rowid WHERE {table} MATCH ?"
            f" AND m.session_id IN (SELECT value FROM json_each(?)) AND {DISCOVERABLE_MESSAGE}"
            f" AND m.role IN ({marks}) AND m.message_uid IS NOT NULL ORDER BY m.id DESC LIMIT ?",
            (_match_text(text, table), json.dumps(members), *roles, limit + 1)).fetchall()
        if rows:
            break
    else:
        return (), False
    words, found = _needles(text, table), []
    for message, uid in rows[:limit]:
        window = conn.execute(_WINDOW_SQL, (words[0].lower() if words else "", message)).fetchone()
        snippet, ranges = _snippet(_window(window), words, prefix=table == "messages_fts")
        found.append(Found(MessageUid(str(uid)), str(window[0]), EpochSeconds(float(window[1])), snippet, ranges))
    return tuple(found), len(rows) > limit
