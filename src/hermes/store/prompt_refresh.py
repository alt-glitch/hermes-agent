"""Operator requests that continuing sessions rebuild their stored system prompt (`main`'s prompt refresh).

A continuing session replays its stored prompt byte for byte (the provider's prefix cache stays warm), so edits to
SOUL.md, skills or context files never reach it. `hermes sessions refresh-prompts` records a refresh epoch in
`state_meta` (`prompt_refresh.epoch` for the profile, `prompt_refresh.epoch:<id>` for one session: `main`'s keys, so
either tree honours the other's request); a session whose prompt predates the newest epoch that applies to it
rebuilds it once and records the epoch in `model_config.prompt_refresh_epoch`.
"""

import sqlite3
from dataclasses import dataclass

from hermes.core.ids import SessionId
from hermes.store.db import Database
from hermes.store.sessions import STABLE_PROMPT_CHARS, STABLE_PROMPT_OF, text_hash

PROFILE_KEY = "prompt_refresh.epoch"
SESSION_PREFIX = "prompt_refresh.epoch:"
APPLIED = "prompt_refresh_epoch"


def request(db: Database, session_id: SessionId | None = None) -> int:
    """Record a request for every session (or *session_id* alone); the new epoch, one past every epoch so far."""
    key = PROFILE_KEY if session_id is None else SESSION_PREFIX + session_id

    def write(conn: sqlite3.Connection) -> int:
        row = conn.execute("SELECT MAX(CAST(value AS INTEGER)) FROM state_meta WHERE key = ? OR substr(key, 1, ?) = ?",
                           (PROFILE_KEY, len(SESSION_PREFIX), SESSION_PREFIX)).fetchone()
        epoch = int(row[0] or 0) + 1
        conn.execute("INSERT INTO state_meta (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = "
                     "excluded.value", (key, str(epoch)))
        return epoch

    return db.write(write)


def requested(conn: sqlite3.Connection, session_id: SessionId) -> int:
    """The newest epoch that applies to *session_id*; 0 when none was requested."""
    row = conn.execute("SELECT MAX(CAST(value AS INTEGER)) FROM state_meta WHERE key IN (?, ?)",
                       (PROFILE_KEY, SESSION_PREFIX + session_id)).fetchone()
    return int(row[0] or 0) if row else 0


def applied(conn: sqlite3.Connection, session_id: SessionId) -> int:
    """The epoch the session's stored prompt already satisfies; 0 when it was never refreshed."""
    row = conn.execute("SELECT CASE WHEN json_valid(model_config) THEN json_extract(model_config, ?) END FROM sessions "
                       "WHERE id = ?", (f"$.{APPLIED}", session_id)).fetchone()
    return row[0] if row and isinstance(row[0], int) else 0


def stored_prompts(db: Database) -> int:
    """How many sessions hold a stored prompt: the ones a profile-wide request rebuilds."""
    return db.read(lambda conn: conn.execute("SELECT COUNT(*) FROM sessions WHERE system_prompt_hash IS NOT NULL OR "
                                             "system_prompt IS NOT NULL").fetchone()[0])


def has_prompt(db: Database, session_id: SessionId) -> bool:
    return bool(db.read(lambda conn: conn.execute(
        "SELECT 1 FROM sessions WHERE id = ? AND (system_prompt_hash IS NOT NULL OR system_prompt IS NOT NULL)",
        (session_id,)).fetchone()))


def repin(db: Database, session_id: SessionId, prompt: str, epoch_number: int, stable_chars: int) -> None:
    """Store *prompt* as the session's prompt, its first *stable_chars* characters its stable tier (`stable_prompt`),
    and, when *epoch_number* is not 0, record that it satisfies that refresh epoch, in one transaction (`main` stamps
    no epoch when none was requested)."""
    digest = text_hash(prompt)

    def write(conn: sqlite3.Connection) -> None:
        conn.execute("INSERT OR IGNORE INTO system_prompts (hash, prompt) VALUES (?, ?)", (digest, prompt))
        conn.execute("UPDATE sessions SET system_prompt = NULL, system_prompt_hash = ? WHERE id = ?",
                     (digest, session_id))
        # The stable head goes beside the session's settings only where they read as an object: a value this
        # build cannot read is left as it is, and the prompt is then sent whole on later resumes.
        conn.execute("UPDATE sessions SET model_config = json_set(COALESCE(model_config, '{}'), ?, ?, ?, ?) "
                     "WHERE id = ? AND (model_config IS NULL OR (json_valid(model_config) "
                     "AND json_type(model_config) = 'object'))",
                     (f"$.{STABLE_PROMPT_CHARS}", stable_chars, f"$.{STABLE_PROMPT_OF}", digest, session_id))
        if epoch_number:
            conn.execute("UPDATE sessions SET model_config = json_set(CASE WHEN json_valid(model_config) THEN "
                         "model_config ELSE '{}' END, ?, ?) WHERE id = ?", (f"$.{APPLIED}", epoch_number, session_id))

    db.write(write)


@dataclass(frozen=True, slots=True)
class StoredPrompt:
    """A session's stored system prompt and its tools[] pin document as stored ("" when it has none)."""
    session_id: SessionId
    prompt: str
    tools: str


# The pin column holds a hash into `system_prompts`; older rows hold the JSON name list inline (main resolves both).
_STORED = ("SELECT s.id, COALESCE(p.prompt, s.system_prompt, ''), COALESCE(t.prompt, s.tool_names, '') FROM sessions s"
           " LEFT JOIN system_prompts p ON p.hash = s.system_prompt_hash"
           " LEFT JOIN system_prompts t ON t.hash = s.tool_names")


def stored_prompts_of(db: Database) -> list[StoredPrompt]:
    """Every session with a stored prompt (children, archived and hidden ones too), most recently active first."""
    rows = db.read(lambda conn: conn.execute(
        f"{_STORED} WHERE COALESCE(p.prompt, s.system_prompt, '') != ''"
        " ORDER BY COALESCE(s.last_activity_at, s.started_at) DESC, s.started_at DESC, s.id DESC").fetchall())
    return [StoredPrompt(SessionId(str(i)), str(prompt), str(tools)) for i, prompt, tools in rows]


def stored_prompt(db: Database, session_id: SessionId) -> StoredPrompt | None:
    row = db.read(lambda conn: conn.execute(f"{_STORED} WHERE s.id = ?", (session_id,)).fetchone())
    return None if row is None else StoredPrompt(session_id, str(row[1]), str(row[2]))


def clear(db: Database, session_id: SessionId) -> None:
    """Forget the session's stored prompt: its next turn builds and stores a new one (`Session.resume`)."""
    db.write(lambda conn: conn.execute("UPDATE sessions SET system_prompt = NULL, system_prompt_hash = NULL "
                                       "WHERE id = ?", (session_id,)))
