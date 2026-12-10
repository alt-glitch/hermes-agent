"""Automatic context compaction: when a conversation nears its model's window, the older rows are
summarized by the model and replaced, in place, by the summary; the newest rows stay verbatim.

The rules that keep a compacted conversation valid hold by construction here:

- it runs only between requests, with no tool round open, so no call loses its result
  (formal/turn_tool_pairing);
- the summarized span starts and ends at user rows: it never separates a tool call from its
  results, and the newest user message stays verbatim in the tail;
- the summary is merged in front of the tail's first user row, so roles still alternate;
- the result is smaller than what it replaces, or nothing is replaced;
- it is the one event allowed to change the system prompt and tools[] bytes mid-conversation
  (formal/cache_prefix).

The prompt text the summarizer is sent, and the frame the model sees around the summary, are data
in `compaction.json` (the product's own wording).
"""
from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from typing import Any

from hermes.core.config.store import Config
from hermes.core.scalars import parse_bool, parse_float, parse_int
from hermes.model import ChatRequest

FALLBACK_CONTEXT_LENGTH = 256_000      # when neither config nor the provider row knows the window
_MIN_TRIGGER = 64_000
_TAIL_ROW_FLOOR = 8
_BODY_CAP, _BODY_HEAD, _BODY_TAIL = 6_000, 4_000, 1_500


@cache
def _texts() -> Mapping[str, str]:
    return json.loads((Path(__file__).parent / "compaction.json").read_text(encoding="utf-8"))


@dataclass(frozen=True, slots=True)
class CompactionPolicy:
    """`compression.*` and `model.context_length`, parsed once per session."""

    enabled: bool
    context_length: int
    trigger_tokens: int                # compact when a request would carry this many tokens
    tail_tokens: int                   # rough budget of the verbatim tail
    protect_first_n: int               # rows kept ahead of the summary, first compaction only
    max_attempts: int                  # compactions per turn after context-overflow errors

    @classmethod
    def from_config(cls, config: Config) -> CompactionPolicy:
        section = config.get("compression") or {}
        section = section if isinstance(section, dict) else {}
        window = parse_int(config.get("model.context_length"), 0, lo=1) or FALLBACK_CONTEXT_LENGTH
        reserve = parse_int(config.get("agent.max_tokens"), 0, lo=0)
        ratio = parse_float(section.get("threshold"), 0.5, lo=0.01, hi=1.0)
        if window < 512_000:  # a smaller window would compact with half of it still free
            ratio = max(ratio, 0.75)
        trigger = max(int((window - reserve) * ratio), _MIN_TRIGGER)
        if trigger >= window or trigger == _MIN_TRIGGER:
            trigger = min(trigger, int(window * 0.85), window - 1)
        if cap := parse_int(section.get("threshold_tokens"), 0, lo=1):
            trigger = min(trigger, cap)
        tail = min(max(int(window * 0.025), 10_000), 25_000, trigger // 2, int(window * 0.2))
        return cls(enabled=parse_bool(section.get("enabled", True), True), context_length=window,
                   trigger_tokens=trigger, tail_tokens=tail,
                   protect_first_n=parse_int(section.get("protect_first_n"), 3, lo=0),
                   max_attempts=parse_int(section.get("max_attempts"), 3, lo=1, hi=10))


def rough_tokens(rows: Sequence[Mapping[str, Any]]) -> int:
    """About four bytes of UTF-8 per token, over the rows as they go on the wire."""
    return sum(len(json.dumps(row, ensure_ascii=False).encode("utf-8")) for row in rows) // 4


@dataclass(slots=True)
class Anchor:
    """The last token count a provider reported for this conversation and how many rows (system
    row included) it covered: the base of every later estimate."""

    tokens: int = 0
    rows: int = 0
    # Set by a compaction: the next decision waits for the provider's real count, so a rough
    # over-estimate cannot compact again and again (AC11).
    awaiting: bool = False

    def estimate(self, request: ChatRequest) -> int:
        if self.tokens and self.rows <= len(request.messages):
            return self.tokens + rough_tokens(request.messages[self.rows:])
        return rough_tokens(request.messages) + rough_tokens(request.tools)


@dataclass(frozen=True, slots=True)
class Cut:
    """`rows[:head]` stay ahead of the summary, `rows[head:tail]` are summarized, `rows[tail:]`
    stay verbatim after it. `rows[head]` and `rows[tail]` are user rows."""

    head: int
    tail: int


def plan(rows: Sequence[Mapping[str, Any]], policy: CompactionPolicy, *, first: bool) -> Cut | None:
    """Where to cut, or None when nothing can be summarized without breaking a rule."""
    users = [i for i, row in enumerate(rows) if row.get("role") == "user"]
    if len(users) < 2:
        return None
    start = _tail_start(rows, policy)
    tail = max((i for i in users if i <= start), default=None)
    if tail is None:
        return None
    reach = policy.protect_first_n if first else 0
    head = max((i for i in users if i <= reach), default=users[0])
    return Cut(head, tail) if head < tail else None


def _tail_start(rows: Sequence[Mapping[str, Any]], policy: CompactionPolicy) -> int:
    """Walk back from the newest row while the tail fits its budget, keeping at least a few rows."""
    spent, index = 0, len(rows)
    while index > 0:
        cost = rough_tokens(rows[index - 1:index])
        if len(rows) - index >= _TAIL_ROW_FLOOR and spent + cost > policy.tail_tokens:
            break
        spent += cost
        index -= 1
    return index


def summary_request(rows: Sequence[Mapping[str, Any]], *, today: str) -> ChatRequest:
    """The summarizer's request: its instructions as the system row, the rows as source text."""
    content = sum(len(str(row.get("content") or "")) for row in rows) // 4
    budget = min(max(content // 5, 2_000), 10_000)
    texts = _texts()
    instructions = texts["instructions"].replace("{target}", str(budget + 4_000)).replace("{today}", today)
    source = texts["source_header"] + "\n\n".join(_render(row) for row in rows)
    return ChatRequest(({"role": "system", "content": instructions}, {"role": "user", "content": source}), ())


def _render(row: Mapping[str, Any]) -> str:
    role = str(row.get("role"))
    body = _bounded(str(row.get("content") or ""))
    calls = [f"{(c.get('function') or {}).get('name')}({_bounded((c.get('function') or {}).get('arguments') or '')})"
             for c in row.get("tool_calls") or () if isinstance(c, Mapping)]
    if calls:
        body = (body + "\n" if body else "") + "Tool calls: " + "; ".join(calls)
    return f"[{role.upper()}]: {body}"


def _bounded(text: str) -> str:
    if len(text) <= _BODY_CAP:
        return text
    return f"{text[:_BODY_HEAD]}\n...[{len(text) - _BODY_HEAD - _BODY_TAIL} chars cut]...\n{text[-_BODY_TAIL:]}"


def compacted(rows: Sequence[Mapping[str, Any]], cut: Cut, summary: str) -> list[dict[str, Any]]:
    """The rows that replace *rows*: the head, then the tail's first user row carrying the summary
    in front of its own text, then the rest of the tail."""
    texts = _texts()
    first = dict(rows[cut.tail])
    framed = f"{texts['summary_prefix']}\n{summary.strip()}\n\n{texts['end_marker']}"
    first["content"] = f"{framed}\n\n{first.get('content') or ''}"
    return [dict(row) for row in rows[:cut.head]] + [first] + [dict(row) for row in rows[cut.tail + 1:]]
