"""The selection flags `hermes sessions export` (and later prune and archive) share, read once
into a `SessionMatch` and the sentence that describes it.

`--older-than`/`--newer-than` bound last activity, `--before`/`--after` the start time. A time is
a duration ago (`5h`, `30m`, `2d`, `1w`; a bare number is days) or an ISO timestamp (naive means
local time).
"""

from __future__ import annotations

import re
import time
from datetime import UTC, datetime
from typing import Any

from hermes.store.session_dump import SessionMatch

_UNITS = {"s": 1, "m": 60, "h": 3600, "d": 86400, "w": 604800}
_DURATION = re.compile(r"(\d+(?:\.\d+)?)\s*(s|secs?|seconds?|m|mins?|minutes?|h|hrs?|hours?|d|days?|w|wks?|weeks?)")
_EPOCH_WINDOW = (0.0, 4_200_000_000.0)

# (SessionMatch field, argparse dest, flag, description) for the four time bounds, in parse order.
_TIMES = (
    ("last_active_before", "older_than", "--older-than", "last active before {v}"),
    ("last_active_after", "newer_than", "--newer-than", "last active after {v}"),
    ("started_before", "before", "--before", "started before {v}"),
    ("started_after", "after", "--after", "started after {v}"),
)
# (lower field, upper field, window name, lower flag, upper flag), checked in this order.
_WINDOWS = (
    ("started_after", "started_before", "start-time", "--after", "--before"),
    ("last_active_after", "last_active_before", "activity", "--newer-than", "--older-than"),
)
# (SessionMatch field, argparse dest, description) for the other flags, in description order.
_PLAIN = (
    ("source", "source", "source '{v}'"),
    ("title_like", "title", "title contains '{v}'"),
    ("end_reason", "end_reason", "end reason '{v}'"),
    ("cwd_prefix", "cwd", "cwd under '{v}'"),
    ("min_messages", "min_messages", ">= {v} messages"),
    ("max_messages", "max_messages", "<= {v} messages"),
    ("model_like", "model", "model contains '{v}'"),
    ("provider", "provider", "provider '{v}'"),
    ("user_id", "user", "user '{v}'"),
    ("chat_id", "chat_id", "chat '{v}'"),
    ("chat_type", "chat_type", "chat type '{v}'"),
    ("branch_like", "branch", "git branch contains '{v}'"),
    ("min_tokens", "min_tokens", ">= {v} tokens"),
    ("max_tokens", "max_tokens", "<= {v} tokens"),
    ("min_cost", "min_cost", ">= ${v}"),
    ("max_cost", "max_cost", "<= ${v}"),
    ("min_tool_calls", "min_tool_calls", ">= {v} tool calls"),
    ("max_tool_calls", "max_tool_calls", "<= {v} tool calls"),
)
FLAG_DESTS = tuple(dest for _, dest, _, _ in _TIMES) + tuple(dest for _, dest, _ in _PLAIN)


def describe(match: SessionMatch) -> str:
    """`started after 2026-07-05 14:30, source 'cli'`: what the selection admits."""
    times = [text.format(v=format_epoch(getattr(match, name))) for name, _, _, text in _TIMES
             if getattr(match, name) is not None]
    rest = [text.format(v=getattr(match, name)) for name, _, text in _PLAIN if _given(name, getattr(match, name))]
    return ", ".join(times + rest) or "no filters (all ended sessions)"


def _given(name: str, value: object) -> bool:
    """Numeric bounds count when set (0 is a bound); text only when non-empty."""
    return value is not None if name.startswith(("min_", "max_")) else bool(value)


def any_given(args: Any) -> bool:
    return any(getattr(args, dest, None) is not None for dest in FLAG_DESTS)


def parse(args: Any, now: float | None = None) -> SessionMatch:
    """The flags of *args* as a selection; `ValueError` with the user's message when a time does
    not parse or a window is empty."""
    at = time.time() if now is None else now
    bounds = {name: None if (raw := getattr(args, dest, None)) is None else point_in_time(raw, flag, at)
              for name, dest, flag, _ in _TIMES}
    for low, high, window, low_flag, high_flag in _WINDOWS:
        lo, hi = bounds[low], bounds[high]
        if lo is not None and hi is not None and lo >= hi:
            raise ValueError(f"Empty {window} window: the {low_flag} bound ({format_epoch(lo)}) is not earlier than"
                             f" the {high_flag} bound ({format_epoch(hi)}).")
    given: dict[str, Any] = {**bounds, **{name: getattr(args, dest, None) for name, dest, _ in _PLAIN}}
    return SessionMatch(**given)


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


def format_epoch(ts: float | None) -> str:
    """Local `YYYY-MM-DD HH:MM`; `-` when unset or outside any sane epoch."""
    if ts is None or not _EPOCH_WINDOW[0] <= ts <= _EPOCH_WINDOW[1]:
        return "-"
    return datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M")
