"""Message search over the FTS5 and trigram indexes with the LIKE fallbacks, and the index rebuild.

The user's text is parsed once into an ``FtsQuery`` and every route reads that: MATCH only ever receives
double-quoted strings joined by the operators the parse kept, so no query text can be FTS5 syntax."""


import json
import logging
import re
import sqlite3
import time
import unicodedata
from contextlib import contextmanager
from dataclasses import dataclass, replace
from enum import Enum
from typing import Any, Collection, Optional, Sequence
from persistence.conversation.search import SEARCH_RESULT_FIELDS
from persistence.sqlite._state.common import fts_rebuild_admission
from persistence.sqlite._state.errors import _DISK_IO_ERROR_MARKER
from persistence.sqlite._state.health import note_storage_error
from sqlite_support import routed_sessions_setting
from storage_errors import is_fts_scoped_corruption_error, is_malformed_db_error
from persistence.sqlite._holder import StoreHolder
from persistence.sqlite._schema import _enter_fts_fail_open, _mark_fts_detached, _present_fts_tables
from persistence.sqlite._schema_ddl import (
    FTS_STALE_KEY, FTS_TOOL_CONTENT_PREFIX_CHARS, FTS_TRIGRAM_EXCLUDED_SOURCES, fts_trigram_session_sql,
)
from persistence.sqlite.conversation._store.messages import _decode_content, _row_to_message_dict, get_messages_around
from persistence.sqlite.conversation._store.rules import _sanitize_surrogates
from persistence.sqlite.conversation._store.sessions import list_sessions_rich
from persistence.sqlite.conversation._store.sql_common import MAX_FTS5_QUERY_CHARS, _in_one_read
from persistence.sqlite._state.common import escape_like as _escape_like


logger = logging.getLogger("hermes_state")


@dataclass
class _BackfillProgress:
    """How many messages a backfill pass (``backfill`` = base + trigram) has
    indexed out of the messages at or below its high water. Counts rows, never ids: a pruned
    store's id gaps would otherwise read 0% then jump to 99%. The step engine adds the rows each
    window covered (:meth:`_FtsStorageOptimizer.fts_rebuild_step`)."""

    phase: str
    total: int = 0
    indexed: int = 0

    def info(self) -> dict[str, Any]:
        done, total = self.indexed, self.total
        return {"phase": self.phase, "percent": min(100, 100 * done // total) if total else 100,
                "indexed": min(done, total), "total": total}


def _search_slow_ms() -> float:
    """``sessions.search_slow_ms`` for the served profile (default 1000; 0 logs every call)."""
    value = routed_sessions_setting("search_slow_ms", "HERMES_SEARCH_SLOW_MS")
    try:
        return 1000.0 if value is None or str(value).strip() == "" else float(value)
    except (TypeError, ValueError):
        return 1000.0


_CJK_RANGES = (
    (0x4E00, 0x9FFF), (0x3400, 0x4DBF), (0x20000, 0x2A6DF), (0x3000, 0x303F), (0x3040, 0x309F),
    (0x30A0, 0x30FF), (0xAC00, 0xD7AF),
)


def _is_cjk(cp: int) -> bool:
    return any(lo <= cp <= hi for lo, hi in _CJK_RANGES)


def _contains_cjk(text: str) -> bool:
    return any(_is_cjk(ord(ch)) for ch in text)


def _count_cjk(text: str) -> int:
    return sum(1 for ch in text if _is_cjk(ord(ch)))


class _Op(Enum):
    AND = "AND"
    OR = "OR"
    NOT = "NOT"


_OPERATORS = {op.value: op for op in _Op}


@dataclass(frozen=True, slots=True)
class FtsTerm:
    """A bare word or a quoted phrase. ``prefix`` is a trailing ``*``; ``op`` joins the term to the one before it
    (None is FTS5's implicit AND, which binds tighter than NOT, NOT tighter than AND, AND tighter than OR)."""

    text: str
    prefix: bool = False
    op: Optional[_Op] = None

    def quoted(self) -> str:
        return '"' + self.text.replace('"', '""') + '"' + ("*" if self.prefix else "")


@dataclass(frozen=True, slots=True)
class FtsQuery:
    """Terms in query order. Every value renders to valid FTS5: quoted strings with a binary operator only ever
    between two of them (the first term's ``op`` is not rendered)."""

    terms: tuple[FtsTerm, ...] = ()

    def render(self) -> str:
        parts = []
        for i, term in enumerate(self.terms):
            if i and term.op is not None:
                parts.append(term.op.value)
            parts.append(term.quoted())
        return " ".join(parts)

    def words(self) -> list[str]:
        """The whitespace-separated words of every term: the substring routes' units."""
        return [word for term in self.terms for word in term.text.split()]

    def substrings(self) -> "FtsQuery":
        """The trigram index's query: one term per word (a phrase's words implicitly ANDed) and no prefix mark,
        which a substring match already covers."""
        return FtsQuery(tuple(FtsTerm(word, op=term.op if i == 0 else None)
                              for term in self.terms for i, word in enumerate(term.text.split())))

    def any_term(self) -> Optional["FtsQuery"]:
        """Every term ORed, or None when that cannot loosen it: fewer than two terms, or an explicit OR / NOT
        (the user already chose the semantics)."""
        if len(self.terms) < 2 or any(term.op in (_Op.OR, _Op.NOT) for term in self.terms):
            return None
        return FtsQuery(self.terms[:1] + tuple(replace(term, op=_Op.OR) for term in self.terms[1:]))

    @property
    def cjk(self) -> bool:
        return any(_contains_cjk(term.text) for term in self.terms)


# Characters that end a bare word: FTS5 syntax with no meaning in a search box (``TODO: fix`` is two words, not a
# column filter). ``%`` stays in CJK text, which the substring routes match literally. ``.``, ``-``, ``_`` and the
# rest stay inside the word, so the tokenizer reads ``chat-send`` or ``P2.2`` as a phrase.
_SEPARATORS = "+{}():^@/#&|~[]<>,;!?$=\\'"
_LEXEME_RE = re.compile(r'"([^"]*)"(\**)|[^\s"]+')
_PIECE_RE = {cjk: re.compile(f"([^{re.escape(_SEPARATORS + ('' if cjk else '%'))}*]+)(\\**)") for cjk in (False, True)}


def _has_token_char(text: str) -> bool:
    """Whether the unicode61 tokenizer finds a token in ``text`` (its token classes are L*, N* and Co)."""
    return any(unicodedata.category(ch)[0] in "LN" or unicodedata.category(ch) == "Co" for ch in text)


def parse_query(text: str) -> FtsQuery:
    """The one place search text enters: cut to ``MAX_FTS5_QUERY_CHARS``, lone surrogates replaced (they cannot be
    bound) and NUL made a space (it ends an FTS5 string). A balanced ``"phrase"`` is kept as written, so ``"!!!"``
    still reaches the substring retry; a stray quote separates. A bare word needs a letter or digit, and a ``*``
    ends it as a prefix. Uppercase AND / OR / NOT outside quotes are operators: one with no term on a side is
    dropped and the last of a run wins (``a AND NOT b`` is ``a NOT b``)."""
    text = _sanitize_surrogates(text[:MAX_FTS5_QUERY_CHARS]).replace("\x00", " ")
    piece_re = _PIECE_RE[_contains_cjk(text)]
    terms: list[FtsTerm] = []
    op: Optional[_Op] = None
    for lexeme in _LEXEME_RE.finditer(text):
        phrase = lexeme.group(1)
        if phrase is not None:
            if phrase.strip():
                terms.append(FtsTerm(phrase.strip(), bool(lexeme.group(2)), op if terms else None))
                op = None
            continue
        for piece in piece_re.finditer(lexeme.group(0)):
            word, prefix = piece.group(1), bool(piece.group(2))
            if not prefix and word in _OPERATORS:
                op = _OPERATORS[word]
            elif _has_token_char(word):
                terms.append(FtsTerm(word, prefix, op if terms else None))
                op = None
    return FtsQuery(tuple(terms))


_SEARCH_SELECT_TAIL = "m.timestamp, m.tool_name, s.source, s.model, s.started_at AS session_started"


_LIKE_SNIPPET_SQL = "substr(m.content, max(1, instr(m.content, ?) - 40), 120) AS snippet"


_LIKE_ANY_COLUMN_SQL = (
    "(m.content LIKE ? ESCAPE '\\' OR m.tool_name LIKE ? ESCAPE '\\' OR m.tool_calls LIKE ? ESCAPE '\\')"
)


_LIKE_COALESCED_COLUMN_SQL = (
    "(COALESCE(m.content, '') LIKE ? ESCAPE '\\' OR "
    "COALESCE(m.tool_name, '') LIKE ? ESCAPE '\\' OR "
    "COALESCE(m.tool_calls, '') LIKE ? ESCAPE '\\')"
)


_FTS_RANK_ORDER_BY = "ORDER BY rank"
_FTS_ORDER_BY = {"newest": "ORDER BY m.timestamp DESC, rank", "oldest": "ORDER BY m.timestamp ASC, rank"}


_CONTEXT_WINDOW_SQL = """WITH target AS (
    SELECT session_id, timestamp, id FROM messages WHERE id IN (SELECT value FROM json_each(?))
)
SELECT t.id AS match_id, m.role, m.content
FROM target t JOIN messages m ON m.id IN (
    t.id,
    (SELECT p.id FROM messages p
     WHERE p.session_id = t.session_id AND (p.timestamp, p.id) < (t.timestamp, t.id)
     ORDER BY p.timestamp DESC, p.id DESC LIMIT 1),
    (SELECT n.id FROM messages n
     WHERE n.session_id = t.session_id AND (n.timestamp, n.id) > (t.timestamp, t.id)
     ORDER BY n.timestamp, n.id LIMIT 1)
)
ORDER BY t.id, m.timestamp, m.id"""


def _like_params(term: str) -> list[str]:
    """One ``%term%`` bind per column of ``_LIKE_ANY_COLUMN_SQL``."""
    return [f"%{_escape_like(term)}%"] * 3


def _flatten_text(decoded: Any) -> str:
    """Multimodal part list -> joined text (or the placeholder); str passes through; else ''."""
    if isinstance(decoded, list):
        parts = [p.get("text", "") for p in decoded if isinstance(p, dict) and p.get("type") == "text"]
        return " ".join(t for t in parts if t).strip() or "[multimodal content]"
    return decoded if isinstance(decoded, str) else ""


def _search_select_sql(snippet_sql: str, from_sql: str, where: list[str], order_by: str, limit_sql: str) -> str:
    """Result-row SELECT shared by the FTS and LIKE routes."""
    return f"""
            SELECT m.id, m.session_id, m.role,
                   {snippet_sql},
                   {_SEARCH_SELECT_TAIL}
            FROM {from_sql}
            JOIN sessions s ON s.id = m.session_id
            WHERE {' AND '.join(where)}
            {order_by}
            {limit_sql}
        """


# A rewound row whose text survives nowhere else: compaction replaced it with a rewritten copy (same uid, different
# content; a demoted tool result's stub), live or archived by a later compaction. Undo rows and verbatim carried
# copies have no such twin.
SUPERSEDED_ORIGINAL_SQL = (
    "(m.active = 0 AND m.compacted = 0 AND m.message_uid IS NOT NULL AND EXISTS ("
    "SELECT 1 FROM messages twin WHERE twin.session_id = m.session_id AND twin.message_uid = m.message_uid "
    "AND twin.id <> m.id AND (twin.active = 1 OR twin.compacted = 1) AND twin.content IS NOT m.content))")


@dataclass(frozen=True, slots=True)
class _Filters:
    include_inactive: bool = False
    source_filter: Optional[Sequence[str]] = None
    exclude_sources: Optional[Sequence[str]] = None
    role_filter: Optional[Sequence[str]] = None
    after_ts: Optional[int] = None
    before_ts: Optional[int] = None
    session_ids: Optional[Sequence[str]] = None
    compacted_in_session: Optional[str] = None

    def apply(self, where: list[str], params: list) -> None:
        """Append the predicates every route shares. Live (active=1) and compaction-archived (compacted=1) rows are
        discoverable; rewind/undo rows (active=0, compacted=0) only with ``include_inactive``. The session-start
        bounds and the session scope sit inside the query so LIMIT cannot be filled by out-of-scope hits.
        ``compacted_in_session`` keeps only that session's rows that left its live transcript: archived rows plus
        superseded originals. A value list binds as one JSON parameter, so no length can pass SQLite's
        bound-variable limit."""
        if self.compacted_in_session is not None:
            where.append(f"m.session_id = ? AND (m.compacted = 1 OR {SUPERSEDED_ORIGINAL_SQL})")
            params.append(self.compacted_in_session)
        elif not self.include_inactive:
            where.append("(m.active = 1 OR m.compacted = 1)")
        # display_kind="hidden" rows are model-facing scaffolding the person never saw; a hit would confuse.
        where.append("COALESCE(m.display_kind, '') <> 'hidden'")
        for column, values in (("s.source IN", self.source_filter), ("s.source NOT IN", self.exclude_sources),
                               ("m.role IN", self.role_filter or None), ("m.session_id IN", self.session_ids)):
            if values is not None:
                where.append(f"{column} (SELECT value FROM json_each(?))")
                params.append(json.dumps(list(values)))
        if self.after_ts is not None:
            where.append("s.started_at >= ?")
            params.append(int(self.after_ts))
        if self.before_ts is not None:
            where.append("s.started_at < ?")
            params.append(int(self.before_ts))


@dataclass(frozen=True, slots=True)
class _Route:
    """What every route of one search shares: filters, the caller's sort (lowercased) and the page."""

    filters: _Filters
    sort: Optional[str]
    limit: int
    offset: int

    @property
    def fts_order(self) -> str:
        return _FTS_ORDER_BY.get(self.sort or "", _FTS_RANK_ORDER_BY)


def _search_message_fields(fields: Optional[Collection[str]]) -> Optional[tuple[str, ...]]:
    """Validate and canonically order an optional result projection."""
    if fields is None:
        return None
    if isinstance(fields, str):
        raise TypeError("search fields must be a collection of field names, not a string")
    requested = set(fields)
    unknown = requested.difference(SEARCH_RESULT_FIELDS)
    if unknown:
        raise ValueError(f"unknown search result field(s): {', '.join(sorted(unknown))}")
    return tuple(field for field in SEARCH_RESULT_FIELDS if field in requested)


def fts_rebuild_status(holder: StoreHolder) -> Optional[dict[str, Any]]:
    """Deferred-rebuild progress ``{"pending", "total", "indexed", "percent"}`` or None. Reads
    via the pooled reader (not get_meta/self._lock) so search never blocks on the writer."""
    rows = holder._read_all("SELECT key, value FROM state_meta WHERE key IN (?, ?)",
                          ("fts_rebuild_high_water", "fts_rebuild_progress"))
    meta = {r["key"]: r["value"] for r in rows}
    high_water = meta.get("fts_rebuild_high_water")
    if high_water is None or int(high_water) <= 0:
        return None
    total, progress = int(high_water), int(meta.get("fts_rebuild_progress") or 0)
    return {"pending": True, "total": total, "indexed": progress, "percent": min(100, int(100 * progress / total))}


_BASE_BOUNDARY_SWEEP_SQL = (
    "INSERT INTO messages_fts(rowid, content, tool_name, tool_calls) "
    "SELECT m.id, CASE WHEN m.role = 'tool' THEN substr(COALESCE(m.content, ''), 1, ?) "
    "ELSE m.content END, m.tool_name, m.tool_calls FROM messages m WHERE m.id > ? AND m.id <= ? "
    "AND NOT EXISTS (SELECT 1 FROM messages_fts_docsize d WHERE d.id = m.id)"
)


_TRIGRAM_BOUNDARY_SWEEP_SQL = (
    "INSERT INTO messages_fts_trigram(rowid, content, tool_name) "
    "SELECT m.id, m.content, m.tool_name FROM messages m JOIN sessions s ON s.id = m.session_id "
    f"WHERE m.id > ? AND m.id <= ? AND m.role <> 'tool' AND {fts_trigram_session_sql('s')} "
    "AND NOT EXISTS (SELECT 1 FROM messages_fts_trigram_docsize d WHERE d.id = m.id)"
)


_CHUNK_INSERT_SQL = (
    "INSERT INTO messages_fts(rowid, content, tool_name, tool_calls) "
    "SELECT id, CASE WHEN role = 'tool' "
    f"THEN substr(COALESCE(content, ''), 1, {FTS_TOOL_CONTENT_PREFIX_CHARS}) "
    "ELSE content END, tool_name, tool_calls FROM messages WHERE id > ? AND id <= ?"
)


_TRIGRAM_CHUNK_INSERT_SQL = (
    "INSERT INTO messages_fts_trigram(rowid, content, tool_name) "
    "SELECT m.id, m.content, m.tool_name FROM messages m JOIN sessions s ON s.id = m.session_id "
    f"WHERE m.id > ? AND m.id <= ? AND m.role <> 'tool' AND {fts_trigram_session_sql('s')}"
)


def _backfill_progress(holder: StoreHolder, phase: str) -> Optional[_BackfillProgress]:
    """Messages at or below the rebuild high water, and how many of them the resume marker already
    covers (one scan per pass); None when the pass has nothing pending."""
    st = fts_rebuild_status(holder)
    if st is None:
        return None
    with holder._read_ctx() as conn:
        # ``+id`` keeps the planner off the rowid range: counting from a covering index reads
        # far fewer pages (1.97M messages, cold: 73 s on the table b-tree, 1.9 s here).
        total, done = conn.execute("SELECT COUNT(*), COALESCE(SUM(id <= ?), 0) FROM messages WHERE +id <= ?",
                                   (st["indexed"], st["total"])).fetchone()
    return _BackfillProgress(phase=phase, total=int(total), indexed=int(done))


_OPTIMIZE_CHUNK_ATTEMPTS = 3


_VACUUM_TICK_S = 1.0


_HOLDER_SCAN_INTERVAL_S = 2.0


def get_anchored_view(
    holder: StoreHolder, session_id: str, around_message_id: int, window: int = 5, bookend: int = 3,
    keep_roles: Optional[tuple[str, ...]] = ("user", "assistant")) -> dict[str, Any]:
    """Anchored window (``get_messages_around``) plus session bookends, so one call yields the
    goal and the resolution of a long session. ``window`` is filtered to ``keep_roles``
    (None disables) EXCEPT the anchor; ``bookend_start`` / ``bookend_end`` are the
    first/last ``bookend`` non-empty-content messages with ids strictly outside the
    window (empty when it overlaps the head/tail). Empty result when the anchor isn't
    in the session."""
    bookend = max(bookend, 0)
    primitive = get_messages_around(holder, session_id, around_message_id, window=window)
    window_rows = primitive["window"]
    if not window_rows:
        return {"window": [], "messages_before": 0, "messages_after": 0, "bookend_start": [], "bookend_end": []}

    filtered_window = window_rows
    if keep_roles is not None:
        keep_set = set(keep_roles)
        filtered_window = [m for m in window_rows if m.get("id") == around_message_id or m.get("role") in keep_set]
    bookend_start_rows: list[Any] = []
    bookend_end_rows: list[Any] = []
    if bookend > 0:
        role_clause = "" if keep_roles is None else f" AND role IN ({','.join('?' for _ in keep_roles)})"
        role_params = [] if keep_roles is None else list(keep_roles)
        with holder._read_ctx() as conn:
            def _bookend(op: str, boundary_id: int, order: str):
                return conn.execute(
                    f"SELECT * FROM messages "
                    f"WHERE session_id = ? AND id {op} ?{role_clause} "
                    f"AND length(content) > 0 "
                    f"ORDER BY id {order} LIMIT ?",
                    (session_id, boundary_id, *role_params, bookend),
                ).fetchall()
            bookend_start_rows = _bookend("<", window_rows[0]["id"], "ASC")
            # End rows come back DESC for the LIMIT cap; flip to ASC.
            bookend_end_rows = list(reversed(_bookend(">", window_rows[-1]["id"], "DESC")))

    def _hydrate(row) -> dict[str, Any]:
        return _row_to_message_dict(holder, row, warn_context="get_anchored_view", summary_flag=False)
    return {
        "window": filtered_window, "messages_before": primitive["messages_before"],
        "messages_after": primitive["messages_after"],
        "bookend_start": [_hydrate(r) for r in bookend_start_rows],
        "bookend_end": [_hydrate(r) for r in bookend_end_rows],
    }


def _trigram_route_ok(holder: StoreHolder, words: list[str]) -> bool:
    """The trigram tokenizer needs 3 CJK characters per CJK word: ``广西 OR 桂林 OR 漓江`` has 6 in all but
    matches nothing there."""
    return (holder._trigram_available and _count_cjk("".join(words)) >= 3
            and not any(_count_cjk(word) < 3 for word in words if _contains_cjk(word)))


def _describe_search_path(holder: StoreHolder, query: str) -> str:
    """The routing path a query takes (log-only)."""
    if holder._fts_stale:
        return "like_scan_fts_stale"
    parsed = parse_query(query or "")
    if not parsed.terms:
        return "empty"
    if not parsed.cjk:
        return "fts5"
    return "trigram" if _trigram_route_ok(holder, parsed.words()) else "like_scan"


def _fts_match_sql(table: str, match_query: str, route: _Route) -> tuple[str, list]:
    """MATCH query + params against one FTS5 index joined to messages/sessions."""
    where = [f"{table} MATCH ?"]
    params: list = [match_query]
    route.filters.apply(where, params)
    params.extend([route.limit, route.offset])
    sql = _search_select_sql(
        f"snippet({table}, -1, '>>>', '<<<', '...', 40) AS snippet",
        f"{table}\n            JOIN messages m ON m.id = {table}.rowid", where, route.fts_order, "LIMIT ? OFFSET ?",
    )
    return sql, params


class _RankProbeIoerr(sqlite3.OperationalError):
    """A disk I/O error from the rank probe, carrying the corruption error it was diagnosing:
    ``_read_retrying_ioerr`` replays it as an IOERR, and ``_fts_match_read`` fails closed with the
    carried error once the retry budget is spent."""

    def __init__(self, ioerr: sqlite3.OperationalError, unattributed: sqlite3.DatabaseError):
        super().__init__(str(ioerr))
        self.unattributed = unattributed


def _attribute_ranked_corruption(
    conn: sqlite3.Connection, table: str, match_query: str, order_by_sql: str, exc: sqlite3.DatabaseError,
) -> sqlite3.DatabaseError:
    """The error to raise for a failed MATCH read: FTS5 runs ``ORDER BY rank`` in a nested sorter
    statement whose error SQLite masks to the primary code, so index damage bm25 reports as
    ``SQLITE_CORRUPT_VTAB`` arrives as bare ``SQLITE_CORRUPT`` and would latch the whole store.
    For that case only, re-ask the index on the same connection without the sort, which keeps the
    extended code. A disk I/O error from that probe raises ``_RankProbeIoerr`` for a replay; any other
    outcome keeps *exc*, so damage the index does not reproduce fails closed."""
    if order_by_sql != _FTS_RANK_ORDER_BY or getattr(exc, "sqlite_errorcode", None) != sqlite3.SQLITE_CORRUPT:
        return exc
    try:
        # bm25() is refused inside an aggregate, so stream the rows.
        for _ in conn.execute(f"SELECT bm25({table}) FROM {table} WHERE {table} MATCH ?", (match_query,)):
            pass
    except sqlite3.OperationalError as probe_exc:
        if _DISK_IO_ERROR_MARKER in str(probe_exc).lower():
            raise _RankProbeIoerr(probe_exc, exc) from probe_exc  # _read_retrying_ioerr replays the read
        logger.debug("%s rank-corruption probe could not run; keeping the original error", table, exc_info=True)
    except sqlite3.DatabaseError as probe_exc:
        if is_fts_scoped_corruption_error(probe_exc):
            logger.warning("%s ranked MATCH reported bare SQLITE_CORRUPT; the index alone reports %s, "
                           "so this is index damage, not a corrupt state.db", table, probe_exc)
            return probe_exc
        logger.debug("%s rank-corruption probe failed another way; keeping the original error", table, exc_info=True)
    return exc


def _fts_match_read(holder: StoreHolder, table: str, match_query: str, route: _Route) -> list[dict[str, Any]]:
    """One MATCH read whose corruption error is attributed inside ``_read_retrying_ioerr``'s callback,
    before the storage-health latch sees it (see ``_attribute_ranked_corruption``). A probe IOERR that
    outlasts the retry budget is published and raised here as the original, unattributed error."""
    sql, params = _fts_match_sql(table, match_query, route)

    def read(conn: sqlite3.Connection) -> list[sqlite3.Row]:
        try:
            return conn.execute(sql, params).fetchall()
        except sqlite3.OperationalError:
            raise
        except sqlite3.DatabaseError as exc:
            attributed = _attribute_ranked_corruption(conn, table, match_query, route.fts_order, exc)
            if attributed is exc:
                raise
            raise attributed from exc

    if route.fts_order != _FTS_RANK_ORDER_BY:
        return [dict(row) for row in holder._read_retrying_ioerr(read)]
    try:
        # One snapshot for the failed read and its probe: a peer rebuild in between must not hide the damage.
        return [dict(row) for row in _in_one_read(holder, read)]
    except _RankProbeIoerr as exc:
        # The probe's IOERR outlasted the retry budget: the corruption it was diagnosing stays unattributed,
        # so it fails closed as the read reported it.
        note_storage_error(holder.db_path, exc.unattributed)
        raise exc.unattributed from exc


def _detach_fts_for_search(holder: StoreHolder, exc: sqlite3.DatabaseError) -> bool:
    """``_enter_fts_fail_open`` for a search read. A read-only handle cannot write the stale
    breadcrumb: it stops using the indexes for its own lifetime only. Nothing is persisted, so the
    damage stays on disk until a writable handle reaches it (a search or a write that hits it detaches
    the index for repair) or ``optimize-storage`` rebuilds."""
    if not holder.read_only:
        return _enter_fts_fail_open(holder, exc)
    if not holder._fts_enabled or not is_fts_scoped_corruption_error(exc):
        return False
    logger.warning("FTS search on a read-only handle hit index damage (%s); this handle answers from canonical "
                   "rows. A writable handle that hits it detaches the index for repair, or run `hermes sessions optimize-storage`.",
                   exc)
    _mark_fts_detached(holder)
    return True


def _match_rows(holder: StoreHolder, table: str, query: FtsQuery, route: _Route, label: str) -> Optional[list[dict[str, Any]]]:
    """One MATCH against *table*; None when a corruption-class error detached the derived indexes, so the caller
    answers from canonical rows (a live search never runs the unbounded rebuild). Any other error propagates: the
    rendered query cannot be a syntax error, so an OperationalError is the store's."""
    try:
        return _fts_match_read(holder, table, query.render(), route)
    except sqlite3.OperationalError:
        raise
    except sqlite3.DatabaseError as exc:
        if not _detach_fts_for_search(holder, exc):
            raise
        logger.warning("%s FTS search hit a corruption error (%s); detached FTS and falling back to canonical LIKE.",
                       label, exc)
        return None


def _like_rows(holder: StoreHolder, where: list[str], params: list, *, order_by: str, limit_sql: str) -> list[dict[str, Any]]:
    """Canonical-table LIKE scan; ``params[0]`` is the snippet anchor term."""
    sql = _search_select_sql(_LIKE_SNIPPET_SQL, "messages m", where, order_by, limit_sql)
    return [dict(row) for row in holder._read_all(sql, params)]


def _like_boolean(query: FtsQuery) -> tuple[str, list[Any]]:
    """The query as LIKE predicates: OR separates groups, every term of a group must appear (implicit AND and AND
    alike) and NOT excludes the term it joins."""
    groups: list[list[str]] = []
    params: list[Any] = []
    for term in query.terms:
        if not groups or term.op is _Op.OR:
            groups.append([])
        groups[-1].append(("NOT " if term.op is _Op.NOT else "") + _LIKE_COALESCED_COLUMN_SQL)
        params.extend(_like_params(term.text))
    return " OR ".join(f"({' AND '.join(group)})" for group in groups), params


def _like_search(holder: StoreHolder, query: FtsQuery, route: _Route) -> list[dict[str, Any]]:
    """Canonical rows by ``_like_boolean``: the tool-role route and a detached index."""
    predicate, params = _like_boolean(query)
    where = [f"({predicate})"]
    route.filters.apply(where, params)
    order = "ASC" if route.sort == "oldest" else "DESC"
    return _like_rows(holder, where, [query.terms[0].text, *params, route.limit, route.offset],
                      order_by=f"ORDER BY m.timestamp {order}, m.id {order}", limit_sql="LIMIT ? OFFSET ?")


def _refresh_fts_stale_state(holder: StoreHolder) -> None:
    """Observe fail-open initiated by another process sharing state.db."""
    if holder._fts_stale or not holder._fts_enabled:
        return
    try:
        stale = holder._read_one("SELECT 1 FROM state_meta WHERE key = ? LIMIT 1", (FTS_STALE_KEY,))
    except sqlite3.Error:
        return
    if stale is not None:
        _mark_fts_detached(holder)


def _finalize_search_matches(
    holder: StoreHolder, matches: list[dict[str, Any]], result_fields: Optional[Collection[str]] = None) -> list[dict[str, Any]]:
    """Attach neighboring messages in one read, only when context is requested."""
    if matches and (result_fields is None or "context" in result_fields):
        contexts: dict[Any, list] = {match["id"]: [] for match in matches}
        try:
            with holder._read_ctx() as conn:
                for row in conn.execute(_CONTEXT_WINDOW_SQL, (json.dumps(list(contexts)),)).fetchall():
                    contexts[row["match_id"]].append(row)
        except Exception:  # health: allow BLE001 -- context is optional; a failed read drops it
            contexts = {}
        for match in matches:
            try:
                match["context"] = [
                    {"role": row["role"], "content": _flatten_text(_decode_content(row["content"]))[:200]}
                    for row in contexts.get(match["id"], [])]
            except Exception:  # health: allow BLE001 -- an undecodable context is empty
                match["context"] = []
    # No route selects full content; the pop guards any future one that does.
    for match in matches:
        match.pop("content", None)
    if result_fields is not None:
        matches = [{field: match[field] for field in result_fields if field in match} for match in matches]
    return matches


@contextmanager
def _search_admission(holder: StoreHolder):
    """Hold one of the file's search permits around a message search, so long searches leave pooled readers for
    ordinary reads. No permit is needed by a handle that never borrows a pooled reader (read-only, non-WAL), or by a
    thread that already holds one: its search reads on that reader, and waiting for a permit while holding it could
    leave the admitted searches without a reader to run on."""
    if not holder._wal_active or holder.read_only or getattr(holder._thread_read_conn, "conn", None) is not None:
        yield
        return
    with holder._read_budget.search_permits:
        yield


def search_messages(
    holder: StoreHolder, query: str, source_filter: list[str] | None = None, exclude_sources: list[str] | None = None,
    role_filter: list[str] | None = None, limit: int = 20, offset: int = 0, sort: str | None = None,
    include_inactive: bool = False, fields: Optional[Collection[str]] = None,
    after_ts: Optional[int] = None, before_ts: Optional[int] = None, session_ids: Optional[list[str]] = None,
    compacted_in_session: Optional[str] = None,
) -> list[dict[str, Any]]:
    """FTS5 search across session messages (words, ``"phrases"``, AND/OR/NOT, ``prefix*``; see ``parse_query``).
    Returns snippet + session metadata + 1-message context per hit; ``fields`` selects a projection. ``sort``:
    None = BM25 rank; "newest"/"oldest" = timestamp then rank (the CJK LIKE route ignores it). The filters
    (``_Filters``) bound every route. One log line per slow search names the route taken (threshold
    ``sessions.search_slow_ms``, default 1000; 0 logs every call)."""
    result_fields = _search_message_fields(fields)
    route = _Route(_Filters(include_inactive, source_filter, exclude_sources, role_filter, after_ts, before_ts,
                            session_ids, compacted_in_session),
                   sort.strip().lower() if isinstance(sort, str) else None, limit, offset)
    started = time.time()
    searching_from = None
    rows = None
    try:
        with _search_admission(holder):
            searching_from = time.time()
            rows = _search(holder, parse_query(query or ""), route, result_fields)
        return rows
    finally:
        # The slow-search line times the search itself; the wait for admission is reported beside it, so a fast
        # query that queued behind long ones is not logged as a slow query.
        ended = time.time()
        elapsed_ms = (ended - (searching_from or ended)) * 1000.0
        waited_ms = ((searching_from or ended) - started) * 1000.0
        if elapsed_ms >= _search_slow_ms():
            logger.info("slow session search: path=%s elapsed=%.0fms admission_wait=%.0fms rows=%s query=%r",
                        _describe_search_path(holder, query), elapsed_ms, waited_ms,
                        len(rows) if rows is not None else "err", query[: 200])


def _search_messages_stale(holder: StoreHolder, query: FtsQuery, route: _Route,
                           result_fields: Optional[tuple[str, ...]]) -> list[dict[str, Any]]:
    """Search canonical rows while FTS is detached: the exact terms, then (Latin text) any term on a miss."""
    matches = _like_search(holder, query, route)
    relaxed = None if matches or query.cjk else query.any_term()
    if relaxed is not None:
        matches = _like_search(holder, relaxed, route)
    return _finalize_search_matches(holder, matches, result_fields=result_fields)


def _search(holder: StoreHolder, parsed: FtsQuery, route: _Route,
            result_fields: Optional[tuple[str, ...]]) -> list[dict[str, Any]]:
    """The routes of one search, in order, each run only when the ones before it found nothing."""
    if not parsed.terms:
        return []
    filters = route.filters
    # New oversized tool results index only a bounded prefix; an explicit tool-role search is the opt-in full-body
    # path and scans canonical rows. The trigram index also skips tool rows.
    if filters.role_filter and "tool" in filters.role_filter:
        return _finalize_search_matches(holder, _like_search(holder, parsed, route), result_fields=result_fields)
    _refresh_fts_stale_state(holder)
    if holder._fts_stale:
        return _search_messages_stale(holder, parsed, route, result_fields)
    if not holder._fts_enabled:
        return []
    if parsed.cjk:
        # FTS_TRIGRAM_EXCLUDED_SOURCES sessions are outside the trigram index; a filter for them scans the base table.
        unindexed = any(src in FTS_TRIGRAM_EXCLUDED_SOURCES for src in filters.source_filter or ())
        matches = _search_cjk(holder, parsed, unindexed, route)
    else:
        found = _match_rows(holder, "messages_fts", parsed, route, "FTS")
        if found is None:
            return _search_messages_stale(holder, parsed, route, result_fields)
        matches = found

    # Deferred-rebuild supplement: while the backfill is pending the FTS indexes miss
    # the (progress, high_water] gap; top up with a bounded LIKE scan so old messages
    # never vanish mid-rebuild. Cost decays to zero as the backfill advances.
    if fts_rebuild_status(holder) is not None and len(matches) < route.limit:
        seen_ids = {m["id"] for m in matches}
        matches.extend(m for m in _search_unindexed_gap(holder, parsed, route.limit - len(matches), filters)
                       if m["id"] not in seen_ids)

    # unicode61 puts no boundary between Latin and adjacent CJK ("修改youer服务端" is one token, so MATCH "youer"
    # misses). On a zero-result Latin miss retry the trigram index (>=3-char words). Gated on a miss so hits keep
    # their ranking ("cat" may then match "concatenate").
    if not matches and not parsed.cjk and holder._trigram_available and all(len(w) >= 3 for w in parsed.words()):
        matches = _match_rows(holder, "messages_fts_trigram", parsed.substrings(), route, "Trigram") or matches

    # Any-term retry: implicit AND makes a paraphrase miss a stored sentence that lacks even ONE of its words. Once
    # the exact query and the substring retry miss, match ANY term on the unicode61 index; rank order puts rows
    # covering more terms first, newest/oldest keep their order. Explicit OR/NOT and CJK queries are left alone.
    relaxed = None if matches or parsed.cjk or holder._fts_stale else parsed.any_term()
    if relaxed is not None:
        matches = _match_rows(holder, "messages_fts", relaxed, route, "OR-relaxed") or matches
    if not matches and holder._fts_stale:
        # A retry detached the indexes: answer as every later request on this store will.
        return _search_messages_stale(holder, parsed, route, result_fields)
    return _finalize_search_matches(holder, matches, result_fields=result_fields)


def _search_cjk(holder: StoreHolder, query: FtsQuery, unindexed: bool, route: _Route) -> list[dict[str, Any]]:
    """CJK routing: the unicode61 table splits CJK into single characters (false positives, missed phrases).
    Trigram serves >=3 CJK chars per word unless the query wants rows it excludes; everything else is a LIKE
    substring scan with one clause per word so "广西 OR 桂林 OR 漓江" matches each word."""
    words = query.words()
    if not unindexed and _trigram_route_ok(holder, words):
        matches = _match_rows(holder, "messages_fts_trigram", query.substrings(), route, "Trigram")
        if matches is not None:
            return matches
    where = [f"({' OR '.join([_LIKE_ANY_COLUMN_SQL] * len(words))})"]
    params: list = [p for word in words for p in _like_params(word)]
    route.filters.apply(where, params)
    # instr() for the snippet uses the first word.
    return _like_rows(holder, where, [words[0], *params, route.limit, route.offset],
                      order_by="ORDER BY m.timestamp DESC", limit_sql="LIMIT ? OFFSET ?")


def _search_unindexed_gap(holder: StoreHolder, query: FtsQuery, limit: int, filters: _Filters) -> list[dict[str, Any]]:
    """LIKE-scan ids in (fts_rebuild_progress, fts_rebuild_high_water], the rows the deferred rebuild has not
    indexed yet, by ``_like_boolean``: recall over precision mid-rebuild."""
    status = fts_rebuild_status(holder)
    if status is None or limit <= 0:
        return []
    predicate, like_params = _like_boolean(query)
    where = ["m.id > ? AND m.id <= ?", f"({predicate})"]
    params: list = [status["indexed"], status["total"], *like_params]
    filters.apply(where, params)
    return _like_rows(holder, where, [query.terms[0].text, *params, limit], order_by="ORDER BY m.timestamp DESC",
                      limit_sql="LIMIT ?")


def search_sessions_by_id(
    holder: StoreHolder, query: str, limit: int = 20, include_archived: bool = True, source: str | None = None,
    sources: list[str] | None = None, exclude_sources: list[str] | None = None) -> list[dict[str, Any]]:
    """Search surfaced sessions by exact/prefix/substring session id. Also matches
    ``_lineage_root_id`` so an old compression root id resolves to the live continuation."""
    needle = (query or "").strip().lower()
    if not needle or limit <= 0:
        return []
    # list_sessions_rich pushes the id LIKE filter (own id + forward compression
    # chain) into SQL; over-fetch so the in-Python ranking has candidates.
    candidates = list_sessions_rich(holder,
        source=source, sources=sources, exclude_sources=exclude_sources, limit=max(limit * 4, limit),
        offset=0, include_archived=include_archived, order_by_last_active=True, id_query=needle)

    def score(row: dict[str, Any]) -> int:
        normalized = [v.lower() for v in (str(row.get("id") or ""), str(row.get("_lineage_root_id") or "")) if v]
        if any(value == needle for value in normalized):
            return 0
        return 1 if any(value.startswith(needle) for value in normalized) else 2
    ranked = sorted(enumerate(candidates), key=lambda item: (score(item[1]), item[0]))
    return [row for _, row in ranked[:limit]]


def rebuild_fts(holder: StoreHolder) -> int:
    """Rebuild every FTS5 index from ``messages`` with the ``'rebuild'`` command (discard and recreate the index
    data, unlike ``'optimize'``, which merges segments): the recovery for a corrupt index that rejects writes while
    reads succeed. Returns the number of indexes rebuilt. Two processes rebuilding one state.db at once have
    corrupted it, so this admits through the cross-process ``fts_rebuild_admission`` and FAILS CLOSED: denied
    admission returns 0, which callers read as "no progress" and retry through the stale-FTS breadcrumb
    (``retry_deferred_fts_recovery`` on the housekeeping tick, and at the next startup)."""
    holder._raise_if_db_corrupt()
    rebuilt = 0
    with fts_rebuild_admission(holder.db_path) as admitted:
        if not admitted:
            logger.warning(
                "Deferred in-place FTS rebuild: another process holds the rebuild authority for this state.db.")
            return 0
        with holder._lock:
            holder._raise_if_db_replaced()
            conn = holder._conn if holder._conn is not None else holder._reopen_after_close_locked(context="write")
            for tbl in _present_fts_tables(holder):
                try:
                    conn.execute(f"INSERT INTO {tbl}({tbl}) VALUES('rebuild')")
                    conn.commit()
                    rebuilt += 1
                except sqlite3.DatabaseError as exc:  # SQLITE_CORRUPT is not an OperationalError
                    conn.rollback()
                    if is_malformed_db_error(exc):
                        logger.error(
                            "FTS rebuild failed with a corruption-class error for %s: %s; "
                            "run 'hermes sessions repair' (or 'hermes doctor --fix') to rebuild the index offline",
                            tbl, exc)
                    else:
                        logger.warning("FTS rebuild failed for %s: %s", tbl, exc)
    return rebuilt
