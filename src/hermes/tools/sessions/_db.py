"""Read-only access to one profile's `state.db` for the recall tool.

The tool never writes, so it opens its own `mode=ro` connection per call instead of the store's
writer: a recall on a busy gateway cannot take the write lock, and another profile's file is read
without migrating or repairing it. Every read here is one statement against the on-disk schema.
"""
from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from hermes.tools.sessions._query import Query, is_cjk

Sort = Literal["newest", "oldest"] | None
_CONTENT_JSON = "\x00json:"
_ROW = ("m.id, m.session_id, m.role, m.content, m.timestamp, m.tool_calls, m.tool_name, m.tool_call_id, m.active,"
        " m.compacted")
_SUPERSEDED = ("(m.active = 0 AND m.compacted = 0 AND m.message_uid IS NOT NULL AND EXISTS (SELECT 1 FROM messages t"
               " WHERE t.session_id = m.session_id AND t.message_uid = m.message_uid AND t.id <> m.id"
               " AND (t.active = 1 OR t.compacted = 1) AND t.content IS NOT m.content))")
_HIT = "m.id, m.session_id, m.role, {snippet}, m.timestamp, s.source, s.model, s.started_at"
_FTS_ORDER = {None: "rank", "newest": "m.timestamp DESC, rank", "oldest": "m.timestamp ASC, rank"}
_DELEGATE = ("json_extract(CASE WHEN json_valid({a}.model_config) THEN {a}.model_config ELSE json_object() END,"
             " '$.{key}')")
_ACTIVITY = ("COALESCE((SELECT MAX(v) FROM (SELECT {a}.last_activity_at AS v UNION ALL SELECT MAX(x.timestamp)"
             " FROM messages x WHERE x.session_id = {a}.id)), {a}.started_at)")
# The newest tip of each lineage among the most recently active rows, as the browse lists it.
_BROWSE = f"""
WITH cand AS (
    SELECT DISTINCT COALESCE(s.lineage_root_id, s.id) AS root FROM sessions s
    WHERE s.archived = 0 AND s.hidden = 0 AND {_DELEGATE.format(a='s', key='_delegate_from')} IS NULL
      AND s.source NOT IN ({{marks}})
    ORDER BY COALESCE(s.last_activity_at, s.started_at) DESC, s.started_at DESC, s.id DESC LIMIT ?),
tips AS (
    SELECT c.root, t.id, {_ACTIVITY.format(a='t')} AS activity FROM cand c
    JOIN sessions t ON COALESCE(t.lineage_root_id, t.id) = c.root
    WHERE NOT EXISTS (SELECT 1 FROM sessions k WHERE k.parent_session_id = t.id AND k.lineage_root_id = c.root
                      AND k.id <> t.id)),
ranked AS (SELECT *, ROW_NUMBER() OVER (PARTITION BY root ORDER BY activity DESC, id DESC) AS n FROM tips)
SELECT t.id, t.source, COALESCE(t.title, r.title), r.started_at, t.message_count, ranked.activity,
       (SELECT m.content FROM messages m WHERE m.session_id = t.id AND m.role = 'user' AND m.content IS NOT NULL
          AND COALESCE(m.display_kind, '') <> 'hidden' AND m.content NOT LIKE '[CONTEXT SUMMARY]:%'
          AND m.content NOT LIKE '[CONTEXT COMPACTION — REFERENCE ONLY] Earlier turns were compacted%'
          AND m.content NOT LIKE '<hermes-notice %'
        ORDER BY m.timestamp, m.id LIMIT 1)
FROM ranked JOIN sessions r ON r.id = ranked.root JOIN sessions t ON t.id = ranked.id
WHERE ranked.n = 1 AND r.archived = 0 AND r.hidden = 0 AND {_DELEGATE.format(a='r', key='_delegate_from')} IS NULL
  AND (r.parent_session_id IS NULL OR {_DELEGATE.format(a='r', key='_branched_from')} IS NOT NULL
       OR {_DELEGATE.format(a='r', key='_reset_from')} IS NOT NULL)
ORDER BY ranked.activity DESC, r.started_at DESC, t.id DESC LIMIT ?
"""


class Unavailable(Exception):
    """The file is missing or is not a session store."""


@dataclass(frozen=True, slots=True)
class Meta:
    id: str
    source: str
    model: str | None
    title: str | None
    started_at: Any
    parent: str | None
    end_reason: str | None
    last_activity_at: float | None


@dataclass(frozen=True, slots=True)
class Row:
    id: int
    session_id: str
    role: str
    content: Any               # text, or the stored list of content parts
    timestamp: float
    tool_calls: tuple[Any, ...]
    tool_name: str | None
    tool_call_id: str | None
    active: bool
    compacted: bool


@dataclass(frozen=True, slots=True)
class Hit:
    id: int
    session_id: str
    role: str
    snippet: str
    timestamp: float
    source: str | None
    model: str | None
    session_started: Any


@dataclass(frozen=True, slots=True)
class Stored:
    """Where a message lives and whether it is still in its session's live transcript."""

    session_id: str
    active: bool
    compacted: bool
    superseded: bool           # a rewound original whose rewritten copy replaced it at compaction

    @property
    def left_live(self) -> bool:
        return (not self.active and self.compacted) or self.superseded


@dataclass(frozen=True, slots=True)
class View:
    """Rows around an anchor, how many lie beyond each side, and the session's bookends."""

    rows: tuple[Row, ...]
    before: int
    after: int
    start: tuple[Row, ...] = ()
    end: tuple[Row, ...] = ()


@dataclass(frozen=True, slots=True)
class Listed:
    session_id: str
    source: str
    title: str | None
    started_at: float
    message_count: int | None
    last_active: float | None
    first_user: str | None


@dataclass(frozen=True, slots=True)
class Scope:
    """What a search may match besides the words: roles, session start bounds, sessions."""

    roles: tuple[str, ...]
    after: int | None = None
    before: int | None = None
    exclude_sources: tuple[str, ...] = ()
    session_ids: tuple[str, ...] | None = None
    left_live_in: str | None = None   # only that session's rows that left its live transcript

    def where(self) -> tuple[list[str], list[Any]]:
        params: list[Any] = []
        if self.left_live_in is not None:
            where = [f"m.session_id = ? AND (m.compacted = 1 OR {_SUPERSEDED})"]
            params.append(self.left_live_in)
        else:
            where = ["(m.active = 1 OR m.compacted = 1)"]
        where.append("COALESCE(m.display_kind, '') <> 'hidden'")
        for column, values, negate in (("s.source", self.exclude_sources, True), ("m.role", self.roles, False),
                                       ("m.session_id", self.session_ids, False)):
            if values is not None and (values or not negate):
                where.append(f"{column} {'NOT IN' if negate else 'IN'} ({','.join('?' * len(values)) or 'NULL'})")
                params.extend(values)
        if self.after is not None:
            where.append("s.started_at >= ?")
            params.append(self.after)
        if self.before is not None:
            where.append("s.started_at < ?")
            params.append(self.before)
        return where, params


def _decode(raw: Any) -> Any:
    if isinstance(raw, str) and raw.startswith(_CONTENT_JSON):
        try:
            return json.loads(raw[len(_CONTENT_JSON):])
        except ValueError:
            return raw
    return raw


def _calls(raw: Any) -> tuple[Any, ...]:
    try:
        value = json.loads(raw) if raw else []
    except ValueError:
        return ()
    return tuple(value) if isinstance(value, list) else ()


def _row(r: Sequence[Any]) -> Row:
    return Row(r[0], r[1], r[2], _decode(r[3]), r[4], _calls(r[5]), r[6], r[7], bool(r[8]), bool(r[9]))


def _like(term: str) -> str:
    return "%" + term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


_LIKE_ANY = ("(COALESCE(m.content, '') LIKE ? ESCAPE '\\' OR COALESCE(m.tool_name, '') LIKE ? ESCAPE '\\'"
             " OR COALESCE(m.tool_calls, '') LIKE ? ESCAPE '\\')")


class Reader:
    def __init__(self, conn: sqlite3.Connection) -> None:
        self.conn = conn

    @classmethod
    def open(cls, path: Path) -> Reader:
        try:
            conn = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=5.0, check_same_thread=False)
            conn.execute("SELECT 1 FROM sessions, messages LIMIT 0").fetchall()
        except sqlite3.Error as error:
            raise Unavailable(str(error)) from error
        return cls(conn)

    def close(self) -> None:
        self.conn.close()

    def _all(self, sql: str, params: Iterable[Any] = ()) -> list[Any]:
        return self.conn.execute(sql, tuple(params)).fetchall()

    def meta(self, session_id: str) -> Meta | None:
        rows = self._all("SELECT id, source, model, title, started_at, parent_session_id, end_reason,"
                         " last_activity_at FROM sessions WHERE id = ?", (session_id,))
        return Meta(*rows[0]) if rows else None

    def lineage(self, session_id: str) -> list[str]:
        """The compression lineage holding `session_id`, oldest first (the schema keeps each row's
        lineage root); just the session itself when it is not part of one."""
        rows = self._all("SELECT id FROM sessions WHERE lineage_root_id = (SELECT lineage_root_id FROM sessions"
                         " WHERE id = ?) ORDER BY started_at, rowid", (session_id,))
        ids = [r[0] for r in rows]
        return ids if session_id in ids else [session_id]

    def stored(self, message_id: int) -> Stored | None:
        rows = self._all(f"SELECT m.session_id, m.active, m.compacted, {_SUPERSEDED} FROM messages m WHERE m.id = ?",
                         (message_id,))
        return Stored(rows[0][0], bool(rows[0][1]), bool(rows[0][2]), bool(rows[0][3])) if rows else None

    def message(self, message_id: int) -> Row | None:
        rows = self._all(f"SELECT {_ROW} FROM messages m WHERE m.id = ?", (message_id,))
        return _row(rows[0]) if rows else None

    def transcript(self, session_id: str) -> list[Row]:
        """The session's live rows in order."""
        return [_row(r) for r in self._all(f"SELECT {_ROW} FROM messages m WHERE m.session_id = ? AND m.active = 1"
                                           " ORDER BY m.id", (session_id,))]

    def nearest(self, session_id: str, message_id: int) -> int | None:
        """The session's first row after `message_id`, else its last row, whatever its visibility."""
        rows = self._all("SELECT id FROM messages WHERE session_id = ? AND id > ? ORDER BY id LIMIT 1",
                         (session_id, message_id)) or self._all(
            "SELECT id FROM messages WHERE session_id = ? ORDER BY id DESC LIMIT 1", (session_id,))
        return rows[0][0] if rows else None

    def around(self, session_id: str, anchor: int, window: int) -> View:
        """Up to `window` rows each side of the anchor, every visibility; empty when the anchor is
        not in this session."""
        if not self._all("SELECT 1 FROM messages WHERE id = ? AND session_id = ?", (anchor, session_id)):
            return View((), 0, 0)
        upto = self._all(f"SELECT {_ROW} FROM messages m WHERE m.session_id = ? AND m.id <= ? ORDER BY m.id DESC"
                         " LIMIT ?", (session_id, anchor, window + 1))
        after = self._all(f"SELECT {_ROW} FROM messages m WHERE m.session_id = ? AND m.id > ? ORDER BY m.id LIMIT ?",
                          (session_id, anchor, window))
        return View(tuple(_row(r) for r in (*reversed(upto), *after)), max(0, len(upto) - 1), len(after))

    def anchored(self, session_id: str, anchor: int, *, window: int = 5, bookend: int = 3) -> View:
        """The window around the anchor (user and assistant rows, and the anchor itself) plus the
        first and last `bookend` non-empty user/assistant rows outside it: a long session's goal
        and its resolution in one read."""
        around = self.around(session_id, anchor, window)
        if not around.rows:
            return around
        keep = ("user", "assistant")
        rows = tuple(m for m in around.rows if m.id == anchor or m.role in keep)
        sql = (f"SELECT {_ROW} FROM messages m WHERE m.session_id = ? AND m.id {{op}} ? AND m.role IN ('user',"
               " 'assistant') AND length(m.content) > 0 ORDER BY m.id {order} LIMIT ?")
        start = self._all(sql.format(op="<", order="ASC"), (session_id, around.rows[0].id, bookend))
        end = self._all(sql.format(op=">", order="DESC"), (session_id, around.rows[-1].id, bookend))
        return View(rows, around.before, around.after, tuple(map(_row, start)), tuple(map(_row, reversed(end))))

    def by_title(self, title: str) -> str | None:
        """The newest "<title> #N" continuation, else the session titled exactly `title`."""
        numbered = self._all("SELECT id FROM sessions WHERE title LIKE ? ESCAPE '\\' ORDER BY started_at DESC LIMIT 1",
                             (_like(title)[:-1] + " #%",)) if title else []
        if numbered:
            return numbered[0][0]
        exact = self._all("SELECT id FROM sessions WHERE title = ?", (title,))
        return exact[0][0] if exact else None

    def browse(self, limit: int, exclude_sources: Sequence[str]) -> list[Listed]:
        sql = _BROWSE.format(marks=",".join("?" * len(exclude_sources)))
        rows = self._all(sql, (*exclude_sources, max(128, limit * 8), limit))
        return [Listed(r[0], r[1] or "", r[2], float(r[3] or 0.0), r[4], None if r[5] is None else float(r[5]),
                       r[6]) for r in rows]

    def rebuild(self) -> tuple[int, int] | None:
        """(indexed, total) while the search index is being rebuilt in the background."""
        meta = dict(self._all("SELECT key, value FROM state_meta WHERE key IN ('fts_rebuild_high_water',"
                              " 'fts_rebuild_progress')"))
        total = int(meta.get("fts_rebuild_high_water") or 0)
        return (int(meta.get("fts_rebuild_progress") or 0), total) if total > 0 else None

    # --- search ---------------------------------------------------------------------------------

    def search(self, query: Query, scope: Scope, limit: int, sort: Sort) -> list[Hit]:
        """Messages matching `query`. Tool output is searched by substring (its index holds only a
        prefix); CJK text by trigram or substring (the word index does not split it). On a miss the
        word index is retried as a substring (a word glued to CJK text) and then with any term."""
        if not query:
            return []
        if "tool" in scope.roles:
            return self._scan(query.groups(), scope, limit, sort)
        if is_cjk(query.shown()):
            return self._cjk(query.without_prefix(), scope, limit, sort)
        hits = self._match("messages_fts", query.match(), scope, limit, sort)
        if hits is None:  # no word index in this file: answer from the rows themselves
            return self._scan(query.groups(), scope, limit, sort)
        if (pending := self.rebuild()) is not None and len(hits) < limit:
            seen = {h.id for h in hits}
            gap = self._scan([[(t.text, False) for t in query.terms]], scope, limit - len(hits), "newest", pending)
            hits += [h for h in gap if h.id not in seen]
        if not hits and (trigram := query.trigram()) is not None:
            hits = self._match("messages_fts_trigram", trigram, scope, limit, sort) or []
        if not hits and (relaxed := query.any_term()) is not None:
            hits = self._match("messages_fts", relaxed.match(), scope, limit, sort) or []
        return hits

    def _match(self, table: str, match: str, scope: Scope, limit: int, sort: Sort) -> list[Hit] | None:
        where, params = scope.where()
        snippet = f"snippet({table}, -1, '>>>', '<<<', '...', 40)"
        sql = (f"SELECT {_HIT.format(snippet=snippet)} FROM {table} JOIN messages m ON m.id = {table}.rowid"
               f" JOIN sessions s ON s.id = m.session_id WHERE {table} MATCH ? AND {' AND '.join(where)}"
               f" ORDER BY {_FTS_ORDER[sort]} LIMIT ?")
        try:
            return [Hit(*r) for r in self._all(sql, (match, *params, limit))]
        except sqlite3.OperationalError:  # the file lacks this index (MATCH input is never syntax)
            return None

    def _cjk(self, query: Query, scope: Scope, limit: int, sort: Sort) -> list[Hit]:
        cjk_terms = [t for t in query.terms if is_cjk(t.text)]
        if sum(is_cjk(ch) for t in cjk_terms for ch in t.text) >= 3 and all(
                sum(map(is_cjk, t.text)) >= 3 for t in cjk_terms) and (trigram := query.trigram()) is not None:
            hits = self._match("messages_fts_trigram", trigram, scope, limit, sort)
            if hits is not None:
                return hits
        return self._scan([[(t.text, False)] for t in query.terms], scope, limit, "newest")

    def _scan(self, groups: list[list[tuple[str, bool]]], scope: Scope, limit: int, sort: Sort,
              ids: tuple[int, int] | None = None) -> list[Hit]:
        """Substring search over the stored rows: groups ORed, terms ANDed, a negated term excluded."""
        groups = [g for g in groups if any(not negated for _, negated in g)]
        if not groups:
            return []
        clauses, params = [], []
        for group in groups:
            clauses.append("(" + " AND ".join(("NOT " if negated else "") + _LIKE_ANY for _, negated in group) + ")")
            params += [_like(term) for term, _ in group for _ in range(3)]
        where, scope_params = scope.where()
        if ids is not None:
            where.append("m.id > ? AND m.id <= ?")
            scope_params.extend(ids)
        first = next(term for g in groups for term, negated in g if not negated)
        order = "ASC" if sort == "oldest" else "DESC"
        snippet = "substr(m.content, max(1, instr(m.content, ?) - 40), 120)"
        sql = (f"SELECT {_HIT.format(snippet=snippet)} FROM messages m JOIN sessions s ON s.id = m.session_id"
               f" WHERE ({' OR '.join(clauses)}) AND {' AND '.join(where)} ORDER BY m.timestamp {order}, m.id {order}"
               " LIMIT ?")
        return [Hit(*r[:3], r[3] or "", *r[4:]) for r in self._all(sql, (first, *params, *scope_params, limit))]
