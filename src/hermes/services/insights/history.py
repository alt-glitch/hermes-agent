"""The stored history a report reads, parsed once into typed rows.

Every read takes the sessions started since the window's cutoff, and with a source only that
platform's (plus the `local` sessions that surface created: interactive local sessions are stored
as `local` with the surface in `created_source`). Read-only: the connection is `open_state_reader`'s.
"""

from __future__ import annotations

import json
import math
import sqlite3
from dataclasses import dataclass

from hermes.services.insights.pricing import Tokens

# Epoch seconds a stored timestamp must fall in to be trusted (1970 .. ~2103). SQLite lets a TEXT
# cell, inf/nan or a salvaged garbage double sit in a REAL column; one such cell degrades its own
# session to "unknown time" instead of failing the report (main #99959, 496eb13bd7).
_EPOCH_MAX = 4_200_000_000.0
_SKILL_TOOLS = ("skill_view", "skill_manage")


def epoch(value: object) -> float | None:
    """A stored timestamp cell as epoch seconds, or None when unset or untrustworthy."""
    if value is None or value == "" or isinstance(value, (bytes, bool)):
        return None
    try:
        seconds = float(value) if isinstance(value, (int, float, str)) else math.nan
    except ValueError:
        return None
    return seconds if 0.0 <= seconds <= _EPOCH_MAX else None


@dataclass(frozen=True, slots=True)
class Window:
    cutoff: float          # sessions started at or after this epoch second
    source: str | None     # a platform, or None for all


@dataclass(frozen=True, slots=True)
class Session:
    id: str
    source: str | None
    model: str | None
    started_at: float | None
    ended_at: float | None
    message_count: int
    tool_call_count: int
    tokens: Tokens
    api_call_count: int
    billing_provider: str | None
    billing_base_url: str | None
    estimated_cost: float
    actual_cost: float
    cost_status: str | None


@dataclass(frozen=True, slots=True)
class ModelUsage:
    """One `session_model_usage` row: a session's calls to one model on one route (and side task)."""

    session_id: str
    model: str | None
    billing_provider: str | None
    billing_base_url: str | None
    tokens: Tokens
    reasoning_tokens: int
    api_call_count: int
    estimated_cost: float
    actual_cost: float
    cost_recorded: bool      # the writer priced it (a cost status or source); else it is estimated now
    cost_status: str | None


@dataclass(frozen=True, slots=True)
class ToolCalls:
    session_id: str
    names: tuple[str, ...]   # one per call the assistant made, in order


@dataclass(frozen=True, slots=True)
class SkillCall:
    skill: str
    edit: bool               # skill_manage; else skill_view (a load)
    at: float | None


@dataclass(frozen=True, slots=True)
class History:
    sessions: tuple[Session, ...]                 # newest started first
    tool_results: tuple[tuple[str, str, int], ...]  # (session id, tool name, result rows)
    tool_calls: tuple[ToolCalls, ...]
    skill_calls: tuple[SkillCall, ...]
    user_messages: int
    model_usage: tuple[ModelUsage, ...]


def _int(value: object) -> int:
    try:
        return int(value) if isinstance(value, (int, float, str)) and value != "" else 0
    except (ValueError, OverflowError):
        return 0


def _float(value: object) -> float:
    try:
        return float(value) if isinstance(value, (int, float, str)) and value != "" else 0.0
    except ValueError:
        return 0.0


def _text(value: object) -> str | None:
    return value if isinstance(value, str) else None


def _scoped(sql: str, window: Window, alias: str = "s.") -> tuple[str, tuple[object, ...]]:
    if window.source is None:
        return sql.format(source=""), (window.cutoff,)
    clause = f" AND ({alias}source = ? OR ({alias}source = 'local' AND {alias}created_source = ?))"
    return sql.format(source=clause), (window.cutoff, window.source, window.source)


_SESSIONS = ("SELECT id, source, model, started_at, ended_at, message_count, tool_call_count, input_tokens,"
             " output_tokens, cache_read_tokens, cache_write_tokens, api_call_count, billing_provider,"
             " billing_base_url, estimated_cost_usd, actual_cost_usd, cost_status"
             " FROM sessions WHERE started_at >= ?{source} ORDER BY started_at DESC")
_ASSISTANT_CALLS = (" FROM messages m INDEXED BY idx_messages_assistant_calls_by_session"
                    " JOIN sessions s ON s.id = m.session_id WHERE s.started_at >= ?{source}"
                    " AND m.role = 'assistant' AND m.tool_calls IS NOT NULL")
_TOOL_CALLS = "SELECT m.session_id, m.tool_calls" + _ASSISTANT_CALLS
_SKILL_CALLS = ("SELECT m.tool_calls, m.timestamp" + _ASSISTANT_CALLS
                + " AND (instr(m.tool_calls, 'skill_view') > 0 OR instr(m.tool_calls, 'skill_manage') > 0)")
_TOOL_RESULTS = ("SELECT m.session_id, m.tool_name, COUNT(*) FROM messages m JOIN sessions s ON s.id = m.session_id"
                 " WHERE s.started_at >= ?{source} AND m.role = 'tool' AND m.tool_name IS NOT NULL"
                 " GROUP BY m.session_id, m.tool_name")
_USER_MESSAGES = ("SELECT SUM(CASE WHEN m.role = 'user' THEN 1 ELSE 0 END) FROM messages m"
                  " JOIN sessions s ON s.id = m.session_id WHERE s.started_at >= ?{source}")
_MODEL_USAGE = ("SELECT u.session_id, u.model, u.billing_provider, u.billing_base_url, u.api_call_count,"
                " u.input_tokens, u.output_tokens, u.cache_read_tokens, u.cache_write_tokens, u.reasoning_tokens,"
                " u.estimated_cost_usd, u.actual_cost_usd, u.cost_status, u.cost_source"
                " FROM session_model_usage u JOIN sessions s ON s.id = u.session_id WHERE s.started_at >= ?{source}")


def read(conn: sqlite3.Connection, window: Window) -> History:
    def rows(sql: str, alias: str = "s.") -> list[tuple[object, ...]]:
        text, params = _scoped(sql, window, alias)
        return conn.execute(text, params).fetchall()

    sessions = tuple(_session(r) for r in rows(_SESSIONS, alias=""))
    results = tuple((str(r[0]), str(r[1]), _int(r[2])) for r in rows(_TOOL_RESULTS))
    calls = tuple(ToolCalls(str(r[0]), tuple(name for name, _ in _functions(r[1]))) for r in rows(_TOOL_CALLS))
    skills = tuple(call for r in rows(_SKILL_CALLS) for call in _skill_calls(r[0], epoch(r[1])))
    user = rows(_USER_MESSAGES)[0][0]
    usage = tuple(_usage(r) for r in rows(_MODEL_USAGE))
    return History(sessions, results, calls, skills, _int(user), usage)


def _session(r: tuple[object, ...]) -> Session:
    return Session(
        id=str(r[0]), source=_text(r[1]), model=_text(r[2]), started_at=epoch(r[3]), ended_at=epoch(r[4]),
        message_count=_int(r[5]), tool_call_count=_int(r[6]),
        tokens=Tokens(_int(r[7]), _int(r[8]), _int(r[9]), _int(r[10])), api_call_count=_int(r[11]),
        billing_provider=_text(r[12]), billing_base_url=_text(r[13]),
        estimated_cost=_float(r[14]), actual_cost=_float(r[15]), cost_status=_text(r[16]))


def _usage(r: tuple[object, ...]) -> ModelUsage:
    return ModelUsage(
        session_id=str(r[0]), model=_text(r[1]), billing_provider=_text(r[2]), billing_base_url=_text(r[3]),
        api_call_count=_int(r[4]), tokens=Tokens(_int(r[5]), _int(r[6]), _int(r[7]), _int(r[8])),
        reasoning_tokens=_int(r[9]), estimated_cost=_float(r[10]), actual_cost=_float(r[11]),
        cost_recorded=bool(r[12] or r[13]), cost_status=_text(r[12]))


def _json(raw: object) -> object:
    if not isinstance(raw, str):
        return raw
    try:
        return json.loads(raw)
    except ValueError:
        return None


def _functions(raw: object) -> list[tuple[str, object]]:
    """(name, arguments) of each well-formed call in a `tool_calls` cell; a malformed call is skipped."""
    calls = _json(raw)
    found: list[tuple[str, object]] = []
    for call in calls if isinstance(calls, list) else ():
        function = call.get("function") if isinstance(call, dict) else None
        name = function.get("name") if isinstance(function, dict) else None
        if isinstance(name, str) and name:
            found.append((name, function.get("arguments") if isinstance(function, dict) else None))
    return found


def _skill_calls(raw: object, at: float | None) -> list[SkillCall]:
    found = []
    for name, arguments in _functions(raw):
        if name not in _SKILL_TOOLS:
            continue
        args = _json(arguments)
        skill = args.get("name") if isinstance(args, dict) else None
        if isinstance(skill, str) and skill.strip():
            found.append(SkillCall(skill, name == "skill_manage", at))
    return found
