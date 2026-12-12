"""Session maintenance. Preview, size estimates and the write-side recheck share one selector."""

import contextlib
import hashlib
import json
import sqlite3
from collections.abc import Callable
from dataclasses import astuple, dataclass

from hermes.core.ids import SessionId
from hermes.core.profiles.ownership import ProfileOwner
from hermes.store import lineage, queries, retirement
from hermes.store.bot_chat import TITLE as BOT_CHAT_TITLE
from hermes.store.session_dump import SessionMatch
from hermes.store.sessions import DeleteRefused, SessionStore


@dataclass(frozen=True, slots=True)
class Archive:
    include_open: bool = False
    idle: bool = False


@dataclass(frozen=True, slots=True)
class Prune:
    include_archived: bool = False
    include_pinned: bool = False


@dataclass(frozen=True, slots=True)
class NeverActive:
    before: float


@dataclass(frozen=True, slots=True)
class Removed:
    ids: tuple[SessionId, ...]
    routes: int
    skipped: int


@dataclass(frozen=True, slots=True)
class Candidate:
    id: SessionId
    activity: float | None
    source: str
    title: str
    model: str
    messages: int
    revision: int
    session_key: str


@dataclass(frozen=True, slots=True)
class Preview:
    rows: tuple[Candidate, ...]
    targets: tuple[SessionId, ...]
    pinned: int
    opened: int
    reviewed: str


@dataclass(frozen=True, slots=True)
class Estimate:
    total_sessions: int
    prunable_sessions: int
    prunable_bytes: int


def _selection(match: SessionMatch, policy: Archive | Prune) -> tuple[str, list[object]]:
    """Only an archive can include open sessions. Pins protect all continuations. An unmatched
    segment keeps its ancestors out of pruning, even when their own activity is ancient."""
    where, params = match.where(include_open=True)
    if isinstance(policy, Archive):
        where += " AND s.archived = 0 AND COALESCE(s.end_reason, '') <> 'compression'"
        # Manual bulk archive protects even visible continuation tips carrying this
        # title. The idle sweep only protects the hidden canonical Bot Chat.
        if policy.idle:
            where += " AND NOT (s.hidden <> 0 AND COALESCE(s.title, '') = ?)"
        else:
            where += " AND COALESCE(s.title, '') <> ?"
        params.append(BOT_CHAT_TITLE)
    elif not policy.include_archived:
        where += " AND s.archived = 0"
    include_open = isinstance(policy, Archive) and policy.include_open
    include_pinned = isinstance(policy, Prune) and policy.include_pinned
    sql = f"""WITH RECURSIVE
        protected(id) AS (
            SELECT id FROM sessions WHERE pinned = 1
            UNION SELECT c.id FROM protected d JOIN sessions p ON p.id = d.id
                JOIN sessions c ON c.parent_session_id = p.id WHERE {lineage.continues('c', 'p')}
        ),
        matches AS MATERIALIZED (
            SELECT s.id, s.pinned, s.ended_at IS NULL AS opened,
                   s.id IN (SELECT id FROM protected) AS kept FROM sessions s WHERE {where}
        ),
        eligible(id) AS (
            SELECT id FROM matches WHERE ({int(include_open)} OR NOT opened) AND ({int(include_pinned)} OR NOT kept)
        )"""
    if isinstance(policy, Archive):
        return sql + ", selected AS (SELECT id FROM eligible)", params
    return sql + f""",
        survivors(id) AS (
            SELECT id FROM sessions WHERE id NOT IN (SELECT id FROM eligible)
            UNION SELECT p.id FROM survivors d JOIN sessions c ON c.id = d.id
                JOIN sessions p ON p.id = c.parent_session_id WHERE {lineage.continues('c', 'p')}
        ),
        selected AS (SELECT id FROM eligible WHERE id NOT IN (SELECT id FROM survivors))""", params


def _message_size(conn: sqlite3.Connection) -> str:
    columns = [name.replace('"', '""') for _, name, kind, *_ in conn.execute("PRAGMA table_info(messages)")
               if kind.upper() in ("TEXT", "BLOB", "")]
    return " + ".join(f'COALESCE(LENGTH(CAST(m."{name}" AS BLOB)), 0)' for name in columns) or "0"


def total_bytes(conn: sqlite3.Connection) -> int:
    """Full message scan for a low-disk estimate, cached separately from the eligible subset."""
    return conn.execute(f"SELECT COALESCE(sum({_message_size(conn)}), 0) FROM messages m").fetchone()[0]


def estimate(conn: sqlite3.Connection, match: SessionMatch) -> Estimate:
    """Measure message text and blobs in SQLite, without loading any transcripts."""
    sql, args = _selection(match, Prune(include_archived=True))
    counts = conn.execute(sql + f"""
        SELECT (SELECT count(*) FROM sessions), (SELECT count(*) FROM selected),
               COALESCE(sum({_message_size(conn)}), 0)
        FROM selected t JOIN messages m ON m.session_id = t.id""", args).fetchone()
    return Estimate(*counts)


def preview(conn: sqlite3.Connection, match: SessionMatch, policy: Archive | Prune | NeverActive) -> Preview:
    with queries.snapshot(conn):
        if isinstance(policy, NeverActive):
            return _never_active(conn, policy)
        return _preview(conn, match, policy)


def _never_active(conn: sqlite3.Connection, policy: NeverActive) -> Preview:
    """Only untouched keyed placeholders. The real message check also protects stale counters."""
    result = conn.execute("""
        SELECT id, started_at, source, session_key, transcript_revision FROM sessions s
        WHERE session_key IS NOT NULL AND ended_at IS NULL AND title IS NULL AND last_activity_at IS NULL
        AND COALESCE(message_count, 0) = 0 AND COALESCE(tool_call_count, 0) = 0 AND COALESCE(api_call_count, 0) = 0
        AND COALESCE(input_tokens, 0) = 0 AND COALESCE(output_tokens, 0) = 0 AND pinned = 0 AND archived = 0
        AND started_at < ? AND NOT EXISTS (SELECT 1 FROM messages m WHERE m.session_id = s.id)
        ORDER BY started_at, rowid""", (policy.before,))
    rows = tuple(Candidate(SessionId(i), start, source, "", "", 0, rev, key)
                 for i, start, source, key, rev in result)
    return _review(conn, rows, tuple(row.id for row in rows), 0, 0)


def _review(conn: sqlite3.Connection, rows: tuple[Candidate, ...], targets: tuple[SessionId, ...],
            pinned: int, opened: int) -> Preview:
    # Include ancestors in the check. They are not displayed as additional archive candidates.
    stamp = hashlib.sha256()
    for row in rows:
        stamp.update(json.dumps(astuple(row)).encode())
    for member in conn.execute("""
        SELECT s.id, s.parent_session_id, s.started_at, s.ended_at, s.end_reason, s.archived, s.pinned,
               s.transcript_revision, count(m.id), max(m.id)
        FROM sessions s LEFT JOIN messages m ON m.session_id = s.id
        WHERE s.id IN (SELECT value FROM json_each(?)) GROUP BY s.id ORDER BY s.id""", (json.dumps(targets),)):
        stamp.update(json.dumps(tuple(member)).encode())
    return Preview(rows, targets, pinned, opened, stamp.hexdigest())


def _preview(conn: sqlite3.Connection, match: SessionMatch, policy: Archive | Prune) -> Preview:
    sql, args = _selection(match, policy)
    count_pinned = not isinstance(policy, Prune) or not policy.include_pinned
    count_open = not isinstance(policy, Archive) or not policy.include_open
    counts = conn.execute(sql + """
        SELECT count(*) FILTER (WHERE pinned AND (? OR NOT opened)),
               count(*) FILTER (WHERE opened AND (? OR NOT kept)) FROM matches""",
        [*args, not count_open, not count_pinned]).fetchone()
    found = conn.execute(sql + f"""
        SELECT s.id, {lineage.freshest('s')} AS activity, s.source, s.title, s.model, s.message_count,
               s.transcript_revision, s.session_key FROM sessions s JOIN selected ON selected.id = s.id
        ORDER BY activity, s.started_at, s.rowid""", args)
    rows = tuple(Candidate(SessionId(ident), activity, source or "", title or "", model or "", messages,
                           revision, key or "")
                 for ident, activity, source, title, model, messages, revision, key in found)
    targets = tuple(row.id for row in rows)
    targets = _expand(conn, targets, policy)
    return _review(conn, rows, targets, counts[0] if count_pinned else 0, counts[1] if count_open else 0)


def eligible(conn: sqlite3.Connection, match: SessionMatch, policy: Archive | Prune) -> tuple[SessionId, ...]:
    """A scheduled decision runs entirely inside the write transaction, without a user preview."""
    sql, args = _selection(match, policy)
    rows = conn.execute(sql + " SELECT id FROM selected", args)
    return _expand(conn, tuple(SessionId(row[0]) for row in rows), policy)


def _expand(conn: sqlite3.Connection, targets: tuple[SessionId, ...], policy: Archive | Prune) -> tuple[SessionId, ...]:
    if targets and isinstance(policy, Archive):
        # Walk upward from each selected tip. Another continuation of the same
        # parent can be recent or pinned and must never inherit this archive.
        members = conn.execute(f"""WITH RECURSIVE ancestors(id) AS (
            SELECT value FROM json_each(?)
            UNION SELECT p.id FROM ancestors a JOIN sessions c ON c.id=a.id
                JOIN sessions p ON p.id=c.parent_session_id WHERE {lineage.continues('c', 'p')}
            ) SELECT id FROM ancestors ORDER BY id""", (json.dumps(targets),))
        targets = tuple(SessionId(ident) for (ident,) in members)
    return targets


def available(conn: sqlite3.Connection, candidates: tuple[SessionId, ...], now: float,
              busy: Callable[[SessionId], bool] | None, *, pruning: bool = False) -> tuple[SessionId, ...]:
    if not candidates:
        return ()
    # Never cut a compression conversation around a busy segment. A lease taken after
    # preview stays authoritative, including on an ancestor that the listing collapsed.
    locked = {row[0] for row in conn.execute("""
        SELECT conversation_id FROM session_turn_leases WHERE expires_at > ?1
        UNION SELECT session_id FROM compression_locks WHERE expires_at > ?1
        UNION SELECT target_session_id FROM session_admissions WHERE status != 'terminal'
        UNION SELECT session_id FROM worker_executions WHERE status != 'terminal'""", (now,))}
    groups = {SessionId(ident): SessionId(root) for ident, root in conn.execute(
        f"WITH RECURSIVE {lineage.WALK} SELECT id, root FROM lineage"
        " WHERE id IN (SELECT value FROM json_each(?))", (json.dumps(candidates),))}
    blocked = {root for ident, root in groups.items() if ident in locked or root in locked
               or (busy and (busy(root) or (ident != root and busy(ident))))}
    if pruning:
        # A reset can link multiple compression families. An owner whose queued
        # request continues on a kept target must stay with it, and vice versa.
        families = [members for members, _ in retirement.local_families(conn) if members.intersection(groups)]
        while True:
            count = len(blocked)
            for members in families:
                if any(sid not in groups or groups[sid] in blocked for sid in members):
                    blocked.update(groups[sid] for sid in members if sid in groups)
            if len(blocked) == count:
                break
    return tuple(ident for ident in candidates if groups[ident] not in blocked)


def apply(conn: sqlite3.Connection, match: SessionMatch, policy: Archive | Prune | NeverActive,
          reviewed: str, now: float, *, busy: Callable[[SessionId], bool] | None = None) -> Removed:
    """Called under the store write lock. No new match or changed conversation may inherit consent."""
    confirmed = preview(conn, match, policy)
    if not confirmed.targets or confirmed.reviewed != reviewed:
        raise DeleteRefused("The matching sessions changed. Nothing was changed. Run the command again to review them.")
    targets = available(conn, confirmed.targets, now, busy, pruning=not isinstance(policy, Archive))
    skipped = len(confirmed.targets) - len(targets)
    ids = (json.dumps(targets),)
    if isinstance(policy, Archive):
        if skipped:
            raise DeleteRefused("A matching conversation is busy. Wait for it to finish, then retry.")
        conn.execute("UPDATE sessions SET archived = 1, auto_archived = 0 WHERE id IN (SELECT value FROM json_each(?))",
                     ids)
        return Removed((), 0, 0)
    if not targets:
        return Removed((), 0, skipped)
    routes = 0
    if isinstance(policy, NeverActive):
        routes = conn.execute("""
            DELETE FROM gateway_routing WHERE CASE WHEN json_valid(entry_json)
            THEN json_extract(entry_json, '$.session_id') END IN (SELECT value FROM json_each(?))""", ids).rowcount
    retirement.delete(conn, targets, now, sweep=True)
    return Removed(targets, routes, skipped)


def remove_transcripts(owner: ProfileOwner, store: SessionStore, removed: set[str]) -> None:
    """Match literal names in sessions/ only. A legacy snapshot or dump can also name a
    surviving session (ids can contain underscores), so check every plausible owner."""
    directory = owner.path / "sessions"
    if owner.problem() or directory.is_symlink():
        return
    try:
        files = list(directory.iterdir())
    except OSError:
        return
    for path in files:
        if path.suffix not in (".json", ".jsonl"):
            continue
        stem = path.stem
        owners = {stem}
        if path.suffix == ".json":
            if stem.startswith("session_"):
                owners.add(stem.removeprefix("session_"))
            if stem.startswith("request_dump_"):
                dump = stem.removeprefix("request_dump_")
                owners.update(dump[:i] for i, c in enumerate(dump) if c == "_")
        if removed.intersection(owners) and not any(store.row(name) for name in owners):
            if owner.problem() or directory.is_symlink():
                return
            with contextlib.suppress(OSError):
                path.unlink(missing_ok=True)
