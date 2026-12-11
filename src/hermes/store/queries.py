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
from collections.abc import Sequence
from dataclasses import dataclass, replace
from typing import Final, Literal, NewType, assert_never

from hermes.core.ids import MessageId, MessageUid
from hermes.core.units import EpochSeconds
from hermes.store import lineage
from hermes.store.catalog import HIDDEN_SOURCES, SessionRow, fts_query, rows_by_id, text_sql

Cursor = NewType("Cursor", str)
"""Where the next page starts: opaque to callers, valid only for the query that issued it."""

type Sort = Literal["activity", "started", "relevance"]
type SearchRole = Literal["user", "assistant", "tool"]

MAX_LIMIT: Final = 500
MIN_PREFIX: Final = 2
"""A last word this long or longer matches as a prefix; one letter alone would match most of the file."""


class BadCursor(ValueError):
    """The cursor was not issued for this query."""


# Filters: each one SQL condition over the conversation (`r` its root row, the members through `lineage_walk`).
# Each carries its `kind` last, so the wire decodes the union by it and a caller still builds one positionally.


@dataclass(frozen=True, slots=True)
class Sources:
    """Only conversations started on these sources (`cli`, `telegram`, ...); with `exclude`, all others."""

    names: tuple[str, ...]
    exclude: bool = False
    kind: Literal["sources"] = "sources"


@dataclass(frozen=True, slots=True)
class Profile:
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
    """Without this filter only unarchived conversations are listed."""

    value: bool = True
    kind: Literal["archived"] = "archived"


@dataclass(frozen=True, slots=True)
class Pinned:
    value: bool = True
    kind: Literal["pinned"] = "pinned"


type Filter = Sources | Profile | Model | Provider | Active | Started | HasToolCalls | Archived | Pinned


@dataclass(frozen=True, slots=True, kw_only=True)
class SessionQuery:
    text: str = ""
    """Words matched in messages (the last one as a prefix, as a person types) and in titles. Empty: no search."""
    roles: tuple[SearchRole, ...] = ("user", "assistant")
    filters: tuple[Filter, ...] = ()
    sort: Sort = "activity"
    """Freshest first; newest started first; or best match first (with `text`)."""
    limit: int = 50
    after: Cursor | None = None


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
    """Messages of the conversation that matched."""
    kind: Literal["message"] = "message"


@dataclass(frozen=True, slots=True)
class TitleMatch:
    """Only the title matched."""

    snippet: str
    """The title."""
    ranges: tuple[Span, ...]
    kind: Literal["title"] = "title"


type Match = MessageMatch | TitleMatch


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
    """SQL over the root row `r` (and its members through `lineage_walk`) for one filter."""
    match item:
        case Sources(names, exclude):
            marks = ", ".join("?" * len(names)) or "NULL"
            return f"r.source {'NOT IN' if exclude else 'IN'} ({marks})", list(names)
        case Profile(name):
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
            return "r.archived = ?", [int(value)]
        case Pinned(value):
            return "r.pinned = ?", [int(value)]
        case _:
            assert_never(item)


def _any_member(test: str) -> str:
    """True when the root row or a later segment of its conversation passes *test* (over alias `m`); the
    test's parameters are given twice, for the root and for the members."""
    on_root = test.replace("m.", "r.")
    return (f"({on_root} OR EXISTS (SELECT 1 FROM lineage_walk w JOIN sessions m ON m.id = w.id"
            f" WHERE w.root = r.id AND w.id <> r.id AND {test}))")


def _where(filters: Sequence[Filter]) -> tuple[str, list[object], str, list[object]]:
    """(SQL over the root row `r`, its parameters, SQL over the conversation `c`, its parameters)."""
    clauses = [lineage.listed_root("r"), "r.hidden = 0"]
    params: list[object] = []
    if not any(isinstance(item, Sources) and not item.exclude for item in filters):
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
    return " AND ".join(clauses), params, " AND ".join(late) or "1", late_params


def _hits(table: str, roles: Sequence[str], *, scored: bool) -> str:
    """CTE `hits(root, message, n, score)`: per conversation, its newest matching message, how many matched and
    the best bm25 score (lower is better). Message bodies are not read."""
    marks = ", ".join("?" * len(roles))
    score = f"bm25({table})" if scored else "NULL"
    return (f"matched(id, score) AS MATERIALIZED (SELECT rowid, {score} FROM {table} WHERE {table} MATCH ?),"
            f" hits(root, message, n, score) AS MATERIALIZED (SELECT COALESCE(w.root, m.session_id), MAX(m.id),"
            f" COUNT(*), MIN(f.score) FROM matched f JOIN messages m ON m.id = f.id"
            f" LEFT JOIN lineage_walk w ON w.id = m.session_id WHERE m.active = 1 AND m.role IN ({marks}) GROUP BY 1)")


_KEYS: Final = {
    "activity": ("COALESCE(c.at, 0.0)", "c.started_at"),
    "started": ("c.started_at", "0.0"),
    "relevance": ("COALESCE(-h.score, 0.0)", "COALESCE(c.at, 0.0)"),
}


def _page_sql(q: SessionQuery, table: str | None) -> tuple[str, list[object]]:
    root_sql, root_params, late_sql, late_params = _where(q.filters)
    first, second = _KEYS["activity" if q.sort == "relevance" and table is None else q.sort]
    head = f"WITH RECURSIVE {lineage.WALK}, {lineage.CHAIN_ACTIVITY}"
    params: list[object] = []
    if table is not None:
        head += ", " + _hits(table, q.roles, scored=q.sort == "relevance")
        params += [_match_text(q.text, table), *q.roles]
    # `c` stays a plain CTE: the planner folds it into the outer query, so a matched conversation is looked up by
    # its primary key instead of the whole list being scanned once per match.
    head += (f", c(id, at, started_at, title) AS (SELECT r.id, COALESCE(ca.at, {lineage.freshest('r')}),"
             f" r.started_at, r.title FROM sessions r LEFT JOIN lineage_chain_activity ca ON ca.root = r.id"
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
    if q.after is not None:
        k1, k2, ident = _decode(q.after, q)
        where.append(f"({first}, {second}, c.id) < (?, ?, ?)")
        params += [k1, k2, ident]
    sql = (f"{head} SELECT c.id, {first}, {second}, h.message, h.n FROM {source} WHERE {' AND '.join(where)}"
           f" ORDER BY 2 DESC, 3 DESC, 1 DESC LIMIT ?")
    return sql, [*params, q.limit + 1]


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


def _fingerprint(q: SessionQuery) -> str:
    raw = json.dumps([q.text, q.roles, repr(q.filters), q.sort], separators=(",", ":"))
    return hashlib.sha256(raw.encode()).hexdigest()[:12]


def _encode(k1: float, k2: float, ident: str, q: SessionQuery) -> Cursor:
    raw = json.dumps([k1, k2, ident, _fingerprint(q)], separators=(",", ":"))
    return Cursor(base64.urlsafe_b64encode(raw.encode()).decode().rstrip("="))


def _decode(cursor: Cursor, q: SessionQuery) -> tuple[float, float, str]:
    try:
        value = json.loads(base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4)))
    except (binascii.Error, ValueError) as error:
        raise BadCursor(cursor) from error
    match value:
        case [int() | float() as k1, int() | float() as k2, str() as ident, str() as mark] if mark == _fingerprint(q):
            return float(k1), float(k2), ident
    raise BadCursor(cursor)


def query(conn: sqlite3.Connection, q: SessionQuery) -> QueryPage:
    """One page of conversations for *q*. With text, whole words are tried first; when none match and the text
    has three characters or more, the trigram index finds it as a substring (as `main`'s search does)."""
    if not 1 <= q.limit <= MAX_LIMIT:
        raise ValueError(f"limit must be 1..{MAX_LIMIT}, got {q.limit}")
    q = replace(q, text=_clean(q.text))
    text = q.text
    tables: tuple[str | None, ...] = (None,)
    if text:
        tables = ("messages_fts", "messages_fts_trigram") if len(text) >= 3 else ("messages_fts",)
    found: list[_Hit] = []
    table: str | None = None
    for table in tables:
        sql, params = _page_sql(q, table)
        found = [_hit(row) for row in conn.execute(sql, params)]
        if found or q.after is not None:
            break
    more = len(found) > q.limit
    found = found[:q.limit]
    sessions = rows_by_id(conn, [hit.root for hit in found])
    rows = tuple(ConversationRow(sessions[hit.root], _match(conn, table, text, sessions[hit.root].title, hit))
                 for hit in found)
    after = _encode(found[-1].first, found[-1].second, found[-1].root, q) if more else None
    used: Literal["words", "substring", "none"] = (
        "none" if table is None else "words" if table == "messages_fts" else "substring")
    return QueryPage(rows, after, used)


@dataclass(frozen=True, slots=True)
class _Hit:
    """One row of a page query: the conversation's root, its two sort keys, its newest matching message."""

    root: str
    first: float
    second: float
    message: MessageId | None
    hits: int


def _hit(row: Sequence[object]) -> _Hit:
    match row:
        case [str(root), int() | float() as first, int() | float() as second, None | int() as message, hits]:
            return _Hit(root, float(first), float(second), None if message is None else MessageId(message),
                        hits if isinstance(hits, int) else 0)
    raise ValueError(f"unexpected page row {row!r}")


def _match(conn: sqlite3.Connection, table: str | None, text: str, title: str | None, hit: _Hit) -> Match | None:
    if table is None:
        return None
    words = _needles(text, table)
    if hit.message is not None:
        row = conn.execute(_WINDOW_SQL, (words[0].lower() if words else "", hit.message)).fetchone()
        if row is not None:
            snippet, ranges = _snippet(str(row[2] or ""), words, prefix=table == "messages_fts")
            uid = None if row[3] is None else MessageUid(str(row[3]))
            return MessageMatch(snippet, ranges, uid, str(row[0]), EpochSeconds(float(row[1])), hit.hits)
    shown = title or ""
    return TitleMatch(shown, _spans(shown, words, prefix=False))


SNIPPET_CHARS: Final = 160
_WINDOW_SQL: Final = (
    f"SELECT role, timestamp, substr(body, max(1, instr(lower(body), ?1) - {SNIPPET_CHARS}), {SNIPPET_CHARS * 3}),"
    f" message_uid FROM (SELECT role, timestamp, message_uid, COALESCE({text_sql('content')}, '') || char(10)"
    f" || COALESCE(tool_name, '') || ' ' || COALESCE(tool_calls, '') AS body FROM messages WHERE id = ?2)")
"""The matched message's text, then its tool name and calls (the full-text index holds all three: a search for a
command finds the assistant row that ran it)."""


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
