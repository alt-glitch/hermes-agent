"""Scheduled results in a profile's state.db.

The marker belongs to the tip a run finished on. Clients keep addressing the same
conversation (its root) through compaction, opening it and replying in place.
"""

import sqlite3
from dataclasses import dataclass
from enum import Enum
from typing import Final

from hermes.core.ids import SessionId
from hermes.core.json import parse_object
from hermes.store import lineage
from hermes.store.db import Database
from hermes.store.records import SessionRecord, decode_metadata
from hermes.store.session_rows import INBOX_MARKER
from hermes.store.sessions import text_hash

WINDOW: Final = 200
CONTINUED: Final = "cron_inbox_continued"


@dataclass(frozen=True, slots=True)
class Result:
    session: SessionId
    job_id: str
    job_name: str
    delivered_at: float
    preview: str
    unread: bool
    running: bool


class State(Enum):
    RUNNING = "running"
    FINISHED = "finished"
    CONTINUED = "continued"


def _state(config: str | None, ended: float | None) -> State | None:
    data = decode_metadata(config)
    if not data or not isinstance(data.get(INBOX_MARKER), dict):
        return None
    if data.get(CONTINUED) is True:
        return State.CONTINUED
    return State.RUNNING if ended is None else State.FINISHED


def state(db: Database, tip: str) -> State | None:
    row = db.read(lambda conn: conn.execute("SELECT model_config, ended_at FROM sessions WHERE id = ?",
                                          (tip,)).fetchone())
    return _state(*row) if row is not None else None


# Match idx_sessions_model_config_key_live. Bound the walk *before* resolving
# compressed ids, reading activity or sorting the page by delivery time.
_RECENT = f"""
WITH RECURSIVE recent AS MATERIALIZED (
    SELECT id, model_config, ended_at, last_read_at
      FROM sessions
     WHERE json_extract(CASE WHEN json_valid(model_config) THEN model_config ELSE json_object() END,
                        '$.{INBOX_MARKER}') IS NOT NULL
       AND COALESCE(end_reason, '') != 'compression'
     ORDER BY started_at DESC LIMIT ?
), ancestors(tip, id) AS (
    SELECT id, id FROM recent
    UNION
    SELECT a.tip, p.id FROM ancestors a JOIN sessions c ON c.id = a.id
      JOIN sessions p ON p.id = c.parent_session_id WHERE {lineage.continues("c", "p")}
), roots AS (
    SELECT a.tip, a.id FROM ancestors a JOIN sessions s ON s.id = a.id WHERE {lineage.is_root("s")}
)
SELECT COALESCE(roots.id, r.id), json_extract(r.model_config, '$.{INBOX_MARKER}'),
       json_extract(r.model_config, '$.{CONTINUED}'), r.ended_at, r.last_read_at, {lineage.freshest("t")}
  FROM recent r JOIN sessions t ON t.id = r.id LEFT JOIN roots ON roots.tip = r.id
 WHERE json_type(r.model_config, '$.{INBOX_MARKER}') = 'object'
"""


def recent(db: Database) -> list[Result]:
    """The badge and its items come from a single snapshot, newest delivery first."""
    rows = db.read(lambda conn: conn.execute(_RECENT, (WINDOW,)).fetchall())
    items = []
    for session, data, continued, ended, read, active in rows:
        marker = parse_object(data)
        job = str(marker.get("job_id") or "")
        at = marker.get("delivered_at")
        # JS Date's range in Unix seconds. Skip malformed markers without
        # letting a broken old entry hide all the healthy results.
        if (not job or isinstance(at, bool) or not isinstance(at, (int, float))
                or not -8.64e12 <= at <= 8.64e12):
            continue
        # After the first reply, ordinary chat activity must never re-badge the result.
        unread = read == 0 or (not continued and read is not None and (active or 0) > read)
        items.append(Result(SessionId(session), job, str(marker.get("job_name") or job), float(at),
                            str(marker.get("preview") or ""), unread, ended is None and not continued))
    return sorted(items, key=lambda item: item.delivered_at, reverse=True)


def mark(db: Database, session: SessionId, read: bool) -> SessionId | None:
    """Mark the whole conversation, only if the tip is a delivered result."""
    def write(conn: sqlite3.Connection) -> SessionId | None:
        root = lineage.root_of(conn, session)
        if root is None:
            return None
        members = lineage.members(conn, root)
        tip = conn.execute("SELECT model_config, ended_at FROM sessions WHERE id = ?", (members[-1],)).fetchone()
        if _state(*tip) is None:
            return None
        lineage.mark_read(conn, members, read=read)
        return root

    return db.write(write)


def adopt(db: Database, record: SessionRecord) -> None:
    """Replace the scheduler's prompt and tools with one interactive snapshot.

    The sender already holds the conversation's turn lease. Recheck the tip and
    publish both pins and the continued marker together, so a failed first reply
    can retry without ever running an interactive turn with a cron prompt.
    """
    prompt, tools = text_hash(record.system_prompt), text_hash(record.tool_surface)

    def change(conn: sqlite3.Connection) -> None:
        members = lineage.conversation(conn, SessionId(record.id))
        row = conn.execute("SELECT model_config, ended_at FROM sessions WHERE id = ?", (record.id,)).fetchone()
        if not members or members[-1] != record.id or _state(*row) is not State.FINISHED:
            raise ValueError("This scheduled result is no longer available to continue.")
        conn.executemany("INSERT OR IGNORE INTO system_prompts (hash, prompt) VALUES (?, ?)",
                         [(prompt, record.system_prompt), (tools, record.tool_surface)])
        conn.execute(
            "UPDATE sessions SET model_config = json_set(json_remove(model_config, '$._usage_anchor'),"
            f" '$.{CONTINUED}', json('true')),"
            " model = ?, billing_provider = ?, billing_base_url = ?, system_prompt = NULL,"
            " system_prompt_hash = ?, tool_names = ?, ended_at = NULL, end_reason = NULL WHERE id = ?",
            (record.model, record.billing_provider, record.billing_base_url, prompt, tools, record.id))
        # Keep created_source (cron) as provenance. The session's current surface
        # determines how subsequent resumes assemble tools and where it is listed.
        conn.executemany("UPDATE sessions SET source = ? WHERE id = ?", [(record.source, key) for key in members])

    db.write(change)
