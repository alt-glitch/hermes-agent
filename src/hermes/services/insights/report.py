"""A report over a window of stored history: totals, cost buckets, models, platforms, tools, skills,
activity and notable sessions.

Rules with a reason behind them, from `main`'s history:
- Tool calls are counted per session from two records of the same calls (`tool_name` on result
  rows, written by the gateway; `tool_calls` on assistant rows, the only record on the CLI): the
  larger count wins per session, then sessions are summed (#9814, 289e0d506f).
- Tokens and cost per model come from `session_model_usage`, so a session that switched models
  splits across them; what the session row holds beyond its usage rows (older sessions,
  interrupted writes) is attributed to the session's own model, never counted twice.
- Cost is three buckets, estimated, included (subscription) and unknown (no price), so neither of
  the last two silently reads as $0 (#77223, ccaaca7e66).
"""

import itertools
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime

from hermes.core.units import EpochSeconds, Seconds, seconds
from hermes.services.insights.history import History, ModelUsage, Session
from hermes.services.insights.pricing import CostStatus, PriceBook, Tokens

DAY_NAMES = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")


@dataclass(frozen=True, slots=True)
class Overview:
    sessions: int
    messages: int
    tool_calls: int
    user_messages: int
    tokens: Tokens
    estimated_cost: float
    included_sessions: int
    unknown_sessions: int
    active_seconds: Seconds            # summed over sessions with a start and a later end
    timed_sessions: int
    first_start: EpochSeconds | None
    last_start: EpochSeconds | None

    @property
    def total_tokens(self) -> int:
        t = self.tokens
        return t.input + t.output + t.cache_read + t.cache_write


@dataclass(slots=True)
class ModelLine:
    model: str                       # the name without its vendor prefix
    session_ids: set[str] = field(default_factory=set)
    tokens: list[int] = field(default_factory=lambda: [0, 0, 0, 0])
    tool_calls: int = 0
    cost: float = 0.0

    @property
    def total_tokens(self) -> int:
        return sum(self.tokens)


@dataclass(frozen=True, slots=True)
class PlatformLine:
    platform: str
    sessions: int
    messages: int
    total_tokens: int


@dataclass(frozen=True, slots=True)
class SkillLine:
    skill: str
    loads: int
    edits: int
    last_used: EpochSeconds | None


@dataclass(frozen=True, slots=True)
class Activity:
    by_day: tuple[int, ...]          # Monday first
    by_hour: tuple[int, ...]         # 0..23, local time
    active_days: int
    best_streak: int


@dataclass(frozen=True, slots=True)
class Notable:
    label: str
    session_id: str                  # its first 16 characters
    value: str
    started_at: EpochSeconds | None


@dataclass(frozen=True, slots=True)
class Empty:
    days: int
    source: str | None


@dataclass(frozen=True, slots=True)
class Summary:
    days: int
    source: str | None
    overview: Overview
    models: tuple[ModelLine, ...]
    platforms: tuple[PlatformLine, ...]
    tools: tuple[tuple[str, int], ...]
    skills: tuple[SkillLine, ...]
    activity: Activity
    notable: tuple[Notable, ...]


type Report = Empty | Summary


def build(history: History, days: int, source: str | None, prices: PriceBook) -> Report:
    if not history.sessions:
        return Empty(days, source)
    models = _models(history, prices)
    return Summary(days, source, _overview(history, models, prices), models, _platforms(history.sessions),
                  _tools(history), _skills(history), _activity(history.sessions), _notable(history.sessions))


def short_model(model: str | None) -> str:
    return (model or "unknown").split("/")[-1]


def _overview(history: History, models: tuple[ModelLine, ...], prices: PriceBook) -> Overview:
    sessions = history.sessions
    # The model lines include side-task usage (titles, compression, vision) that session counters
    # leave out, so their sum is the total whenever there are any.
    if models:
        tokens = Tokens(*(sum(m.tokens[i] for m in models) for i in range(4)))
    else:
        tokens = Tokens(*(sum(getattr(s.usage.tokens, k) for s in sessions) for k in Tokens.__slots__))
    statuses: Counter[CostStatus] = Counter()
    estimated = 0.0
    for s in sessions:
        usage = s.usage
        guess = prices.estimate(usage.model, usage.tokens, usage.billing_provider, usage.billing_base_url)
        estimated += float(guess.amount or 0)
        statuses[guess.status] += 1
    if models:
        estimated = sum(m.cost for m in models)
    durations = [elapsed for s in sessions if (elapsed := s.elapsed) is not None]
    starts = [s.started_at for s in sessions if s.started_at]
    return Overview(
        sessions=len(sessions), messages=sum(s.message_count for s in sessions),
        tool_calls=sum(s.tool_call_count for s in sessions), user_messages=history.user_messages,
        tokens=tokens, estimated_cost=estimated, included_sessions=statuses[CostStatus.INCLUDED],
        unknown_sessions=statuses[CostStatus.UNKNOWN], active_seconds=seconds(sum(durations)),
        timed_sessions=len(durations),
        first_start=min(starts) if starts else None, last_start=max(starts) if starts else None)


@dataclass(slots=True)
class _Seen:
    """What a session's usage rows already account for."""

    tokens: list[int] = field(default_factory=lambda: [0, 0, 0, 0])
    api_calls: int = 0
    cost: float = 0.0
    actual: float = 0.0


def _models(history: History, prices: PriceBook) -> tuple[ModelLine, ...]:
    lines: dict[str, ModelLine] = {}

    def add(usage: ModelUsage, tokens: Tokens, cost: float) -> None:
        name = short_model(usage.model)
        line = lines.setdefault(name, ModelLine(name))
        line.session_ids.add(usage.session_id)
        for i, n in enumerate((tokens.input, tokens.output, tokens.cache_read, tokens.cache_write)):
            line.tokens[i] += n
        line.cost += cost

    seen: dict[str, _Seen] = {}
    for row in history.model_usage:
        mark = seen.setdefault(row.session_id, _Seen())
        for i, n in enumerate((row.tokens.input, row.tokens.output, row.tokens.cache_read, row.tokens.cache_write)):
            mark.tokens[i] += n
        mark.api_calls += row.api_call_count
        mark.cost += row.estimated_cost
        mark.actual += row.actual_cost
        add(row, row.tokens, _usage_cost(row, prices))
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
            add(usage, rest, rest_cost)
    for s in history.sessions:
        if s.tool_call_count:
            name = short_model(s.usage.model)
            lines.setdefault(name, ModelLine(name)).tool_calls += s.tool_call_count
    return tuple(sorted(lines.values(), key=lambda m: (m.total_tokens, len(m.session_ids)), reverse=True))


def _usage_cost(row: ModelUsage, prices: PriceBook) -> float:
    if row.cost_recorded:
        return row.estimated_cost
    guess = prices.estimate(row.model or "unknown", row.tokens, row.billing_provider or None, row.billing_base_url)
    return float(guess.amount or 0)


def _platforms(sessions: tuple[Session, ...]) -> tuple[PlatformLine, ...]:
    counts: dict[str, list[int]] = {}
    for s in sessions:
        line = counts.setdefault(s.source, [0, 0, 0])
        t = s.usage.tokens
        line[0] += 1
        line[1] += s.message_count
        line[2] += t.input + t.output + t.cache_read + t.cache_write
    lines = (PlatformLine(name, *numbers) for name, numbers in counts.items())
    return tuple(sorted(lines, key=lambda p: p.sessions, reverse=True))


def _tools(history: History) -> tuple[tuple[str, int], ...]:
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


def _skills(history: History) -> tuple[SkillLine, ...]:
    loads: Counter[str] = Counter()
    edits: Counter[str] = Counter()
    last: dict[str, EpochSeconds | None] = {}
    for call in history.skill_calls:
        (edits if call.edit else loads)[call.skill] += 1
        before = last.setdefault(call.skill, None)
        if call.at is not None and (before is None or call.at > before):
            last[call.skill] = call.at
    lines = [SkillLine(name, loads[name], edits[name], at) for name, at in last.items()]
    return tuple(sorted(lines, key=lambda s: (s.loads + s.edits, s.loads, s.edits, s.last_used or 0, s.skill),
                        reverse=True))


def _activity(sessions: tuple[Session, ...]) -> Activity:
    days, hours, dates = [0] * 7, [0] * 24, Counter[str]()
    for s in sessions:
        if not s.started_at:
            continue
        at = datetime.fromtimestamp(s.started_at)
        days[at.weekday()] += 1
        hours[at.hour] += 1
        dates[at.strftime("%Y-%m-%d")] += 1
    streak = best = 1 if dates else 0
    ordered = [datetime.strptime(d, "%Y-%m-%d") for d in sorted(dates)]
    for prev, cur in itertools.pairwise(ordered):
        streak = streak + 1 if (cur - prev).days == 1 else 1
        best = max(best, streak)
    return Activity(tuple(days), tuple(hours), len(dates), best)


def duration(seconds: Seconds) -> str:
    if seconds < 60:
        return f"{seconds:.0f}s"
    minutes = seconds / 60
    if minutes < 60:
        return f"{minutes:.0f}m"
    hours = minutes / 60
    if hours < 24:
        rest = int(minutes % 60)
        return f"{int(hours)}h {rest}m" if rest else f"{int(hours)}h"
    return f"{hours / 24:.1f}d"


def _notable(sessions: tuple[Session, ...]) -> tuple[Notable, ...]:
    found = []
    timed = [(elapsed, s) for s in sessions if (elapsed := s.elapsed) is not None]
    if timed:
        elapsed, longest = max(timed, key=lambda item: item[0])
        found.append(Notable("Longest session", longest.usage.session_id[:16], duration(elapsed), longest.started_at))
    metrics = (("Most messages", lambda s: s.message_count, "{} msgs"),
               ("Most tokens", lambda s: s.usage.tokens.input + s.usage.tokens.output, "{:,} tokens"),
               ("Most tool calls", lambda s: s.tool_call_count, "{} calls"))
    for label, metric, shape in metrics:
        best = max(sessions, key=metric)
        if metric(best) > 0:
            found.append(Notable(label, best.usage.session_id[:16], shape.format(metric(best)), best.started_at))
    return tuple(found)
