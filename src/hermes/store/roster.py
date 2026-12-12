"""Read the latest activity for a profile without creating or reopening a chat."""

import sqlite3
from dataclasses import dataclass

from hermes.core.ids import SessionId
from hermes.store import bot_chat
from hermes.store.catalog import PREVIEW_SOURCE_CHARS, rows_by_id, text_sql
from hermes.store.queries import SessionQuery, select


@dataclass(frozen=True, slots=True)
class BotActivity:
    session: SessionId | None = None
    tip: SessionId | None = None
    last_active_at: float = 0
    preview: str = ""


_LATEST = f"""
SELECT substr(trim({text_sql("m.content")}, char(32, 9, 10, 13)), 1, {PREVIEW_SOURCE_CHARS}) AS words
FROM messages m
WHERE m.session_id = ? AND m.active = 1 AND m.role IN ('user', 'assistant')
  AND COALESCE(m.display_kind, '') <> 'hidden' AND m._compressed_summary = 0 AND words <> ''
ORDER BY m.id DESC LIMIT 1
"""


def activity(conn: sqlite3.Connection) -> BotActivity:
    """Use the same snapshot for selection and text. A tie goes to the permanent Bot Chat."""
    with conn:
        conn.execute("BEGIN")
        chat = bot_chat.holder(conn)
        candidates = list(select(conn, SessionQuery(limit=1)).ids)
        if chat and not chat.archived and chat.root not in candidates:
            candidates.insert(0, chat.root)
        if not candidates:
            return BotActivity()
        rows = rows_by_id(conn, candidates)
        newest = max((rows[key] for key in candidates), key=lambda row: row.last_active_at)
        line = conn.execute(_LATEST, (newest.tip,)).fetchone()
        text = " ".join(line[0].split()) if line else ""
        preview = text[:80] + "..." if len(text) > 80 else text
        return BotActivity(SessionId(newest.id), SessionId(newest.tip), newest.last_active_at, preview)
