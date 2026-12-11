"""The ended sessions a bulk verb selects (`hermes sessions archive`, later `prune`), and the archive itself.

A selection is a `SessionMatch` plus the guards every bulk verb keeps: archived rows are left out unless asked
for, and a pin is a keep flag, so a pinned row and the unpinned continuations of a pinned segment are never
selected unless asked for. An archive matches a conversation through its newest segment only (an old
compression ancestor never qualifies on its own age) and hides the whole compression line at once; it never
retires a bot's canonical chat (`Bot Chat`), which only a per-chat archive may.
"""

import sqlite3
from dataclasses import dataclass

from hermes.core.ids import SessionId
from hermes.store.lineage import continues
from hermes.store.lineage import freshest as _freshest
from hermes.store.session_dump import SessionMatch
from hermes.store.sessions import BOT_CHAT_TITLE, lineage_of


@dataclass(frozen=True, slots=True)
class Bulk:
    match: SessionMatch
    archived: bool | None = False
    """Only unarchived rows (False), only archived ones (True), or both (None)."""
    include_pinned: bool = False
    tips_only: bool = False
    """Leave out compression ancestors and the canonical bot chat (an archive's rule)."""
    include_open: bool = False
    """Open rows qualify too (an archive only: it can be undone)."""


@dataclass(frozen=True, slots=True)
class Candidate:
    id: SessionId
    source: str
    title: str
    """'' when the row has none."""
    model: str
    """'' when the row has none."""
    last_active: object
    """Epoch seconds as the row holds it (a damaged file can hold text there: shown as `-`)."""
    message_count: int


_PINNED_TAIL = (
    "WITH RECURSIVE tail(id) AS (SELECT c.id FROM sessions c JOIN sessions p ON p.id = c.parent_session_id"
    f" WHERE COALESCE(p.pinned, 0) = 1 AND {continues('c', 'p')} UNION SELECT c.id FROM tail t"
    f" JOIN sessions p ON p.id = t.id JOIN sessions c ON c.parent_session_id = p.id WHERE {continues('c', 'p')})"
    " SELECT id FROM tail")


def _where(bulk: Bulk, *, ended: bool | None = True, pinned_only: bool = False) -> tuple[str, list[object]]:
    sql, params = bulk.match.where(ended=None if bulk.include_open and ended else ended)
    clauses = [sql]
    if bulk.tips_only:
        clauses += ["COALESCE(s.end_reason, '') <> 'compression'", "COALESCE(s.title, '') <> ?"]
        params.append(BOT_CHAT_TITLE)
    if bulk.archived is not None:
        clauses.append(f"s.archived = {int(bulk.archived)}")
    if pinned_only:
        clauses.append("COALESCE(s.pinned, 0) = 1")
    elif not bulk.include_pinned:
        clauses.append(f"COALESCE(s.pinned, 0) = 0 AND s.id NOT IN ({_PINNED_TAIL})")
    return " AND ".join(clauses), params


def candidates(conn: sqlite3.Connection, bulk: Bulk) -> list[Candidate]:
    """The rows *bulk* selects, least recently active first."""
    where, params = _where(bulk)
    rows = conn.execute(f"SELECT s.id, s.source, s.title, s.model, {_freshest('s')} AS last_active, s.message_count"
                        f" FROM sessions s WHERE {where} ORDER BY last_active ASC, s.started_at ASC", params)
    return [Candidate(SessionId(r[0]), r[1], r[2] or "", r[3] or "", r[4], r[5]) for r in rows]


def pinned_matches(conn: sqlite3.Connection, bulk: Bulk) -> int:
    """Pinned rows that would match if pins did not keep them (what the verb tells the user it spared)."""
    where, params = _where(bulk, pinned_only=True)
    return int(conn.execute(f"SELECT COUNT(*) FROM sessions s WHERE {where}", params).fetchone()[0])


def open_matches(conn: sqlite3.Connection, bulk: Bulk) -> int:
    """Open rows that match but are left out because they have not ended (0 when open rows are included)."""
    if bulk.include_open:
        return 0
    where, params = _where(bulk, ended=False)
    return int(conn.execute(f"SELECT COUNT(*) FROM sessions s WHERE {where}", params).fetchone()[0])


def archive(conn: sqlite3.Connection, session_id: SessionId) -> list[str]:
    """Hide *session_id* and its whole compression line (a deliberate archive: the idle sweep's mark is
    cleared, so later activity never unhides it); the ids it hid that were visible before."""
    line = lineage_of(conn, session_id)
    marks = ", ".join("?" * len(line))
    newly = [r[0] for r in conn.execute(f"SELECT id FROM sessions WHERE id IN ({marks}) AND archived = 0", line)]
    conn.execute(f"UPDATE sessions SET archived = 1, auto_archived = 0 WHERE id IN ({marks})", line)
    return newly
