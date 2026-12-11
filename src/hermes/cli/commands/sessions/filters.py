"""The selection flags `hermes sessions export`, `archive` (and later prune) share, read once
into a `SessionMatch` and the sentence that describes it.

`--older-than`/`--newer-than` bound last activity, `--before`/`--after` the start time. A time is
a duration ago (`5h`, `30m`, `2d`, `1w`; a bare number is days) or an ISO timestamp (naive means
local time).
"""

import re
import time
from datetime import UTC, datetime
from typing import Protocol

from hermes.store.session_dump import SessionMatch

_UNITS = {"s": 1, "m": 60, "h": 3600, "d": 86400, "w": 604800}
_DURATION = re.compile(r"(\d+(?:\.\d+)?)\s*(s|secs?|seconds?|m|mins?|minutes?|h|hrs?|hours?|d|days?|w|wks?|weeks?)")
_EPOCH_WINDOW = (0.0, 4_200_000_000.0)


class Selected(Protocol):
    """The selection flags as a command's typed arguments carry them (`SessionsExport`, `SessionsPrune`,
    `SessionsArchive` each declare all of them, under argparse's names)."""

    older_than: str | None
    newer_than: str | None
    before: str | None
    after: str | None
    source: str | None
    title: str | None
    end_reason: str | None
    cwd: str | None
    min_messages: int | None
    max_messages: int | None
    model: str | None
    provider: str | None
    user: str | None
    chat_id: str | None
    chat_type: str | None
    branch: str | None
    min_tokens: int | None
    max_tokens: int | None
    min_cost: float | None
    max_cost: float | None
    min_tool_calls: int | None
    max_tool_calls: int | None


def _values(args: Selected) -> tuple[object, ...]:
    return (args.older_than, args.newer_than, args.before, args.after, args.source, args.title, args.end_reason,
            args.cwd, args.min_messages, args.max_messages, args.model, args.provider, args.user, args.chat_id,
            args.chat_type, args.branch, args.min_tokens, args.max_tokens, args.min_cost, args.max_cost,
            args.min_tool_calls, args.max_tool_calls)


def any_given(args: Selected) -> bool:
    return any(value is not None for value in _values(args))


def selects_something(match: SessionMatch) -> bool:
    """Some bound or text narrows the selection (a 0 bound does not count: `main` refuses an archive of
    every ended session on the same test)."""
    return any((match.last_active_before, match.last_active_after, match.started_before, match.started_after,
                match.source, match.title_like, match.end_reason, match.cwd_prefix, match.min_messages,
                match.max_messages, match.model_like, match.provider, match.user_id, match.chat_id, match.chat_type,
                match.branch_like, match.min_tokens, match.max_tokens, match.min_cost, match.max_cost,
                match.min_tool_calls, match.max_tool_calls))


def describe(match: SessionMatch) -> str:
    """`started after 2026-07-05 14:30, source 'cli'`: what the selection admits."""
    times = [f"{text} {format_epoch(at)}" for text, at in (
        ("last active before", match.last_active_before), ("last active after", match.last_active_after),
        ("started before", match.started_before), ("started after", match.started_after)) if at is not None]
    texts = [text.format(v=value) for text, value in (
        ("source '{v}'", match.source), ("title contains '{v}'", match.title_like),
        ("end reason '{v}'", match.end_reason), ("cwd under '{v}'", match.cwd_prefix)) if value]
    numbers = [text.format(v=value) for text, value in (
        (">= {v} messages", match.min_messages), ("<= {v} messages", match.max_messages)) if value is not None]
    more_texts = [text.format(v=value) for text, value in (
        ("model contains '{v}'", match.model_like), ("provider '{v}'", match.provider),
        ("user '{v}'", match.user_id), ("chat '{v}'", match.chat_id), ("chat type '{v}'", match.chat_type),
        ("git branch contains '{v}'", match.branch_like)) if value]
    bounds = [text.format(v=value) for text, value in (
        (">= {v} tokens", match.min_tokens), ("<= {v} tokens", match.max_tokens), (">= ${v}", match.min_cost),
        ("<= ${v}", match.max_cost), (">= {v} tool calls", match.min_tool_calls),
        ("<= {v} tool calls", match.max_tool_calls)) if value is not None]
    return ", ".join(times + texts + numbers + more_texts + bounds) or "no filters (all ended sessions)"


def parse(args: Selected, now: float | None = None) -> SessionMatch:
    """The flags of *args* as a selection; `ValueError` with the user's message when a time does
    not parse or a window is empty. `--older-than`/`--newer-than` bound last activity, `--before`/`--after`
    the start time."""
    at = time.time() if now is None else now

    def bound(raw: str | None, flag: str) -> float | None:
        return None if raw is None else point_in_time(raw, flag, at)

    active_before, active_after = bound(args.older_than, "--older-than"), bound(args.newer_than, "--newer-than")
    started_before, started_after = bound(args.before, "--before"), bound(args.after, "--after")
    for window, low, high, low_flag, high_flag in (
            ("start-time", started_after, started_before, "--after", "--before"),
            ("activity", active_after, active_before, "--newer-than", "--older-than")):
        if low is not None and high is not None and low >= high:
            raise ValueError(f"Empty {window} window: the {low_flag} bound ({format_epoch(low)}) is not earlier than"
                             f" the {high_flag} bound ({format_epoch(high)}).")
    return SessionMatch(
        last_active_before=active_before, last_active_after=active_after, started_before=started_before,
        started_after=started_after, source=args.source, title_like=args.title, end_reason=args.end_reason,
        cwd_prefix=args.cwd, min_messages=args.min_messages, max_messages=args.max_messages, model_like=args.model,
        provider=args.provider, user_id=args.user, chat_id=args.chat_id, chat_type=args.chat_type,
        branch_like=args.branch, min_tokens=args.min_tokens, max_tokens=args.max_tokens, min_cost=args.min_cost,
        max_cost=args.max_cost, min_tool_calls=args.min_tool_calls, max_tool_calls=args.max_tool_calls)


def duration_seconds(text: str) -> float | None:
    value = str(text).strip().lower()
    if re.fullmatch(r"\d+(?:\.\d+)?", value):
        return float(value) * 86400
    found = _DURATION.fullmatch(value)
    return None if found is None else float(found.group(1)) * _UNITS[found.group(2)[0]]


def point_in_time(raw: str, flag: str, now: float) -> float:
    text = str(raw).strip()
    ago = duration_seconds(text)
    if ago is not None:
        return now - ago
    try:
        moment = datetime.fromisoformat(text)
    except ValueError:
        raise ValueError(f"Invalid value for {flag}: '{raw}'. Use a duration like '5h', '30m', '2d', '1w', a bare"
                         " number of days, or an ISO timestamp like '2026-07-05' or '2026-07-05 14:30'.") from None
    return moment.timestamp() if moment.tzinfo is None else moment.astimezone(UTC).timestamp()


def format_epoch(cell: object) -> str:
    """Local `YYYY-MM-DD HH:MM`; `-` when unset, not a number (a damaged row's text) or outside any sane epoch."""
    if cell is None or cell == "" or isinstance(cell, bool):
        return "-"
    try:
        ts = float(cell) if isinstance(cell, int | float | str) else float("nan")
    except ValueError:
        return "-"
    if not _EPOCH_WINDOW[0] <= ts <= _EPOCH_WINDOW[1]:
        return "-"
    return datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M")
