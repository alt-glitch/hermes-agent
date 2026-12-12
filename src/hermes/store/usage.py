"""The stored history a report reads, parsed once into typed rows.

Every read takes the sessions started since the window's cutoff, and with a source only that
platform's (plus the `local` sessions that surface created: interactive local sessions are stored
as `local` with the surface in `created_source`). Read-only: the connection is `open_state_reader`'s.
"""

import json
import sqlite3
from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass, field, replace

from hermes.core.units import EpochSeconds, Seconds, epoch_seconds, seconds


@dataclass(frozen=True, slots=True)
class Tokens:
    input: int = 0
    output: int = 0
    cache_read: int = 0
    cache_write: int = 0

    @property
    def prompt(self) -> int:
        return self.input + self.cache_read + self.cache_write


_SKILL_TOOLS = ("skill_view", "skill_manage")


def epoch(value: object) -> EpochSeconds | None:
    """Corrupt cells affect only their own timestamp (main #99959, 496eb13bd7)."""
    try:
        return epoch_seconds(float(value) if isinstance(value, str) else value)
    except (ValueError, OverflowError):
        return None


@dataclass(frozen=True, slots=True)
class Window:
    cutoff: float          # sessions started at or after this epoch second
    source: str | None     # a platform, or None for all


@dataclass(frozen=True, slots=True)
class ModelUsage:
    """The same billing fields occur on session totals and per-model rows.

    The stored session key is only a grouping key here, including for legacy rows.
    """

    session_id: str
    model: str
    billing_provider: str | None
    billing_base_url: str | None
    api_call_count: int
    tokens: Tokens
    estimated_cost: float
    actual_cost: float
    cost_recorded: bool


@dataclass(frozen=True, slots=True)
class Session:
    usage: ModelUsage
    source: str
    started_at: EpochSeconds | None
    ended_at: EpochSeconds | None
    message_count: int
    tool_call_count: int

    @property
    def elapsed(self) -> Seconds | None:
        if self.started_at is None or self.ended_at is None:
            return None
        if self.started_at == 0 or self.ended_at <= self.started_at:
            return None
        return seconds(self.ended_at - self.started_at)


@dataclass(frozen=True, slots=True)
class ToolCalls:
    session_id: str
    names: tuple[str, ...]   # one per call the assistant made, in order


@dataclass(frozen=True, slots=True)
class SkillCall:
    skill: str
    edit: bool               # skill_manage; else skill_view (a load)
    at: EpochSeconds | None


@dataclass(frozen=True, slots=True)
class History:
    sessions: tuple[Session, ...]                 # newest started first
    tool_results: tuple[tuple[str, str, int], ...]  # (session id, tool name, result rows)
    tool_calls: tuple[ToolCalls, ...]
    skill_calls: tuple[SkillCall, ...]
    user_messages: int
    model_usage: tuple[ModelUsage, ...]


def tool_totals(history: History) -> tuple[tuple[str, int], ...]:
    results: Counter[tuple[str, str]] = Counter()
    for session_id, tool, n in history.tool_results:
        results[(session_id, tool)] += n
    calls: Counter[tuple[str, str]] = Counter()
    for row in history.tool_calls:
        calls.update((row.session_id, name) for name in row.names)
    totals: Counter[str] = Counter()
    for key in results.keys() | calls.keys():
        totals[key[1]] += max(results[key], calls[key])
    # main left the order among equal counts to set iteration (random per process); by name here.
    return tuple(sorted(totals.items(), key=lambda item: (-item[1], item[0])))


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


def _scoped(sql: str, window: Window, pin: str) -> tuple[str, tuple[object, ...]]:
    if window.source is None:
        return sql.format(source="", index=pin), (window.cutoff,)
    clause = " AND (s.source = ? OR (s.source = 'local' AND s.created_source = ?))"
    return sql.format(source=clause, index=pin), (window.cutoff, window.source, window.source)


_SESSIONS = ("SELECT id AS session_id, model, billing_provider, billing_base_url, api_call_count,"
             " input_tokens, output_tokens,"
             " cache_read_tokens, cache_write_tokens, estimated_cost_usd, actual_cost_usd, cost_status, cost_source,"
             " source, started_at, ended_at, message_count, tool_call_count"
             " FROM sessions s WHERE started_at >= ?{source} ORDER BY started_at DESC")
_CALL_INDEX = "idx_messages_assistant_calls_by_session"
_TOOL_CALLS = ("SELECT m.session_id, m.tool_calls, m.timestamp FROM messages m{index}"
               " JOIN sessions s ON s.id = m.session_id WHERE s.started_at >= ?{source}"
               " AND m.role = 'assistant' AND m.tool_calls IS NOT NULL")
_TOOL_RESULTS = ("SELECT m.session_id, m.tool_name, COUNT(*) FROM messages m JOIN sessions s ON s.id = m.session_id"
                 " WHERE s.started_at >= ?{source} AND m.role = 'tool' AND m.tool_name IS NOT NULL"
                 " GROUP BY m.session_id, m.tool_name")
_USER_MESSAGES = ("SELECT SUM(CASE WHEN m.role = 'user' THEN 1 ELSE 0 END) FROM messages m"
                  " JOIN sessions s ON s.id = m.session_id WHERE s.started_at >= ?{source}")
_MODEL_USAGE = ("SELECT u.session_id, u.model, u.billing_provider, u.billing_base_url, u.api_call_count,"
                " u.input_tokens, u.output_tokens, u.cache_read_tokens, u.cache_write_tokens,"
                " u.estimated_cost_usd, u.actual_cost_usd, u.cost_status, u.cost_source"
                " FROM session_model_usage u JOIN sessions s ON s.id = u.session_id WHERE s.started_at >= ?{source}")


def read(conn: sqlite3.Connection, window: Window) -> History:
    cursor = conn.cursor()
    cursor.row_factory = sqlite3.Row
    # Keep the selective plan on fresh databases, but a read-only snapshot may predate the index.
    indexed = cursor.execute("SELECT 1 FROM sqlite_master WHERE type='index' AND name=?", (_CALL_INDEX,)).fetchone()
    pin = f" INDEXED BY {_CALL_INDEX}" if indexed else ""

    def rows(sql: str) -> Iterator[sqlite3.Row]:
        text, params = _scoped(sql, window, pin)
        return iter(cursor.execute(text, params))

    sessions = tuple(Session(_usage(r), _text(r["source"]) or "unknown", epoch(r["started_at"]), epoch(r["ended_at"]),
                             _int(r["message_count"]), _int(r["tool_call_count"])) for r in rows(_SESSIONS))
    results = tuple((str(session), str(tool), _int(count)) for session, tool, count in rows(_TOOL_RESULTS))
    calls, skills = [], []
    for session, raw, at in rows(_TOOL_CALLS):
        functions = _functions(raw)
        calls.append(ToolCalls(str(session), tuple(name for name, _ in functions)))
        for name, arguments in functions:
            if name in _SKILL_TOOLS:
                args = _json(arguments)
                skill = args.get("name") if isinstance(args, dict) else None
                if isinstance(skill, str) and skill.strip():
                    skills.append(SkillCall(skill, name == "skill_manage", epoch(at)))
    user = next(rows(_USER_MESSAGES))[0]
    usage = tuple(_usage(r) for r in rows(_MODEL_USAGE))
    return History(sessions, results, tuple(calls), tuple(skills), _int(user), usage)


def _usage(r: sqlite3.Row) -> ModelUsage:
    return ModelUsage(
        session_id=str(r["session_id"]), model=_text(r["model"]) or "",
        billing_provider=_text(r["billing_provider"]), billing_base_url=_text(r["billing_base_url"]),
        api_call_count=_int(r["api_call_count"]),
        tokens=Tokens(_int(r["input_tokens"]), _int(r["output_tokens"]),
                      _int(r["cache_read_tokens"]), _int(r["cache_write_tokens"])),
        estimated_cost=_float(r["estimated_cost_usd"]), actual_cost=_float(r["actual_cost_usd"]),
        cost_recorded=bool(r["cost_status"] or r["cost_source"]))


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


@dataclass(slots=True)
class _Seen:
    """What a session's usage rows already account for."""

    tokens: list[int] = field(default_factory=lambda: [0, 0, 0, 0])
    api_calls: int = 0
    cost: float = 0.0
    actual: float = 0.0


def attributed(history: History) -> Iterator[tuple[Session, ModelUsage]]:
    """Model rows, then each session's unaccounted remainder. A switch or a side task
    contributes to its own model, without counting a token twice."""
    sessions = {s.usage.session_id: s for s in history.sessions}
    seen: dict[str, _Seen] = {}
    for row in history.model_usage:
        mark = seen.setdefault(row.session_id, _Seen())
        for i, n in enumerate((row.tokens.input, row.tokens.output, row.tokens.cache_read, row.tokens.cache_write)):
            mark.tokens[i] += n
        mark.api_calls += row.api_call_count
        mark.cost += row.estimated_cost
        mark.actual += row.actual_cost
        yield sessions[row.session_id], row
    for s in history.sessions:
        usage = s.usage
        mark = seen.get(usage.session_id, _Seen())
        t = usage.tokens
        stored = (t.input, t.output, t.cache_read, t.cache_write)
        rest = Tokens(*(max(0, n - m) for n, m in zip(stored, mark.tokens, strict=True)))
        rest_calls = max(0, usage.api_call_count - mark.api_calls)
        rest_cost = max(0.0, usage.estimated_cost - mark.cost)
        rest_actual = max(0.0, usage.actual_cost - mark.actual)
        if any((rest.input, rest.output, rest.cache_read, rest.cache_write, rest_calls, rest_cost, rest_actual)):
            yield s, replace(usage, tokens=rest, api_call_count=rest_calls, estimated_cost=rest_cost,
                             actual_cost=rest_actual, cost_recorded=True)
