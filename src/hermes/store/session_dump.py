"""Whole sessions read back as stored, for backups, and the selection bulk verbs share.

A backup must carry every row as the file holds it (every column, every message visibility,
garbage cells included), so these reads return plain column mappings and leave shaping to the
file format that writes them. Nothing here writes: `SessionReader` runs these on a read-only
connection.
"""

import sqlite3
from collections.abc import Callable
from dataclasses import dataclass, fields

from hermes.store.lineage import freshest as _freshest

_ESCAPE = "ESCAPE '\\'"
_TOKENS = "(COALESCE(s.input_tokens, 0) + COALESCE(s.output_tokens, 0))"
_COST = "COALESCE(s.actual_cost_usd, s.estimated_cost_usd, 0)"


@dataclass(frozen=True, slots=True)
class SessionDump:
    """One session as stored. `prompt` is the system prompt its hash names (else the row's own
    text); `tools` the tools[] text its `tool_names` hash names (else the stored value);
    `last_active` the newer of its activity stamp and its newest message, else its start."""

    row: dict[str, object]
    messages: tuple[dict[str, object], ...]
    prompt: object
    tools: object
    last_active: object


@dataclass(frozen=True, slots=True)
class SessionMatch:
    """Which ended sessions a bulk verb selects. Unset (None, or empty text) admits every row.
    Times are epoch seconds; `*_like` match a case-insensitive substring, `cwd_prefix` a
    directory and everything under it, the rest exactly; bounds are inclusive except `*_before`."""

    last_active_before: float | None = None
    last_active_after: float | None = None
    started_before: float | None = None
    started_after: float | None = None
    source: str | None = None
    title_like: str | None = None
    end_reason: str | None = None
    cwd_prefix: str | None = None
    min_messages: int | None = None
    max_messages: int | None = None
    model_like: str | None = None
    provider: str | None = None
    user_id: str | None = None
    chat_id: str | None = None
    chat_type: str | None = None
    branch_like: str | None = None
    min_tokens: int | None = None
    max_tokens: int | None = None
    min_cost: float | None = None
    max_cost: float | None = None
    min_tool_calls: int | None = None
    max_tool_calls: int | None = None

    def where(self, *, ended: bool | None = True) -> tuple[str, list[object]]:
        """The SQL condition over `sessions s` and its parameters; only ended rows qualify (*ended* False: only
        open rows; None: either, for the reversible archive alone)."""
        clauses: list[str] = [] if ended is None else ["s.ended_at IS NOT NULL" if ended else "s.ended_at IS NULL"]
        params: list[object] = []
        for field in fields(self):
            value = getattr(self, field.name)
            if value is None or (isinstance(value, str) and not value):
                continue
            sql, args = _CLAUSES[field.name](value)
            clauses.append(sql)
            params.extend(args)
        return " AND ".join(clauses) or "1", params


def _like(value: str) -> list[object]:
    return ["%" + _escape(value.lower()) + "%"]


def _escape(text: str) -> str:
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _under(path: str) -> tuple[str, list[object]]:
    """The directory itself, or a path below it with either separator (`_` and `%` are path
    characters here, not wildcards)."""
    root = path.rstrip("/\\") or path
    return (f"(s.cwd = ? OR s.cwd LIKE ? {_ESCAPE} OR s.cwd LIKE ? {_ESCAPE})",
            [root, _escape(root) + "/%", _escape(root) + "\\\\%"])


def _cmp(sql: str) -> Callable[[object], tuple[str, list[object]]]:
    return lambda value: (sql, [value])


# A row the orphan sweep closed ages from that sweep, not from its old activity: else the next
# prune would delete it before anyone could recover it.
_CLAUSES = {
    "last_active_before": lambda v: (f"{_freshest('s')} < ? AND (COALESCE(s.end_reason, '') != "
                                     "'startup_orphan_reap' OR s.ended_at < ?)", [v, v]),
    "last_active_after": _cmp(f"{_freshest('s')} >= ?"),
    "started_before": _cmp("s.started_at < ?"),
    "started_after": _cmp("s.started_at >= ?"),
    "source": _cmp("s.source = ?"),
    "title_like": lambda v: (f"LOWER(COALESCE(s.title, '')) LIKE ? {_ESCAPE}", _like(v)),
    "end_reason": _cmp("s.end_reason = ?"),
    "cwd_prefix": _under,
    "min_messages": _cmp("s.message_count >= ?"),
    "max_messages": _cmp("s.message_count <= ?"),
    "model_like": lambda v: (f"LOWER(COALESCE(s.model, '')) LIKE ? {_ESCAPE}", _like(v)),
    "provider": lambda v: ("LOWER(COALESCE(s.billing_provider, '')) = ?", [v.lower()]),
    "user_id": _cmp("s.user_id = ?"),
    "chat_id": _cmp("s.chat_id = ?"),
    "chat_type": _cmp("s.chat_type = ?"),
    "branch_like": lambda v: (f"LOWER(COALESCE(s.git_branch, '')) LIKE ? {_ESCAPE}", _like(v)),
    "min_tokens": _cmp(f"{_TOKENS} >= ?"),
    "max_tokens": _cmp(f"{_TOKENS} <= ?"),
    "min_cost": _cmp(f"{_COST} >= ?"),
    "max_cost": _cmp(f"{_COST} <= ?"),
    "min_tool_calls": _cmp("COALESCE(s.tool_call_count, 0) >= ?"),
    "max_tool_calls": _cmp("COALESCE(s.tool_call_count, 0) <= ?"),
}


def _dicts(cursor: sqlite3.Cursor) -> list[dict[str, object]]:
    names = [d[0] for d in cursor.description]
    return [dict(zip(names, row, strict=True)) for row in cursor.fetchall()]


def dump(conn: sqlite3.Connection, session_id: str) -> SessionDump | None:
    found = _dicts(conn.execute(
        f"SELECT s.*, COALESCE(p.prompt, s.system_prompt) AS _prompt, COALESCE(t.prompt, s.tool_names) AS _tools,"
        f" {_freshest('s')} AS _last_active FROM sessions s"
        " LEFT JOIN system_prompts p ON p.hash = s.system_prompt_hash"
        " LEFT JOIN system_prompts t ON t.hash = s.tool_names WHERE s.id = ?", (session_id,)))
    if not found:
        return None
    row = found[0]
    prompt, tools, active = row.pop("_prompt"), row.pop("_tools"), row.pop("_last_active")
    messages = _dicts(conn.execute("SELECT * FROM messages WHERE session_id = ? ORDER BY id", (session_id,)))
    return SessionDump(row, tuple(messages), prompt, tools, active)


def recent_ids(conn: sqlite3.Connection, limit: int) -> list[str]:
    """Every session (hidden, archived, subagent and continuation rows too), most recently
    active first."""
    rows = conn.execute(f"SELECT s.id FROM sessions s ORDER BY {_freshest('s')} DESC, s.started_at DESC,"
                        " s.id DESC LIMIT ?", (limit,)).fetchall()
    return [r[0] for r in rows]


def message_rows(conn: sqlite3.Connection, session_id: str, cap: int) -> int:
    row = conn.execute("SELECT COUNT(*) FROM (SELECT 1 FROM messages WHERE session_id = ? LIMIT ?)",
                       (session_id, cap)).fetchone()
    return int(row[0])


def matching(conn: sqlite3.Connection, match: SessionMatch) -> list[tuple[str, object]]:
    where, params = match.where()
    rows = conn.execute(f"SELECT s.id, s.source FROM sessions s WHERE {where}"
                        f" ORDER BY {_freshest('s')} ASC, s.started_at ASC", params).fetchall()
    return [(r[0], r[1]) for r in rows]
