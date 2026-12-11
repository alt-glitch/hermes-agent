"""Where to cut, decided on rows alone (no I/O): the protected head, the old tool results to stub,
and the window `[start, end)` the summary replaces.

The window only ever starts and ends at a group boundary: a cut that would land inside an
assistant row's tool results moves onto that assistant row, so a call and its results are always
summarized, or kept, together (formal/turn_tool_pairing). The newest user request and the newest
visible assistant reply stay in the tail.
"""
from __future__ import annotations

import hashlib
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from hermes.agent.compaction.media import retire_tool_images, without_images
from hermes.agent.compaction.policy import CompactionPolicy, texts
from hermes.agent.compaction.row_kinds import Row, calls_by_id, is_carrier, is_real_user, last_real_user, text_of
from hermes.agent.compaction.skills import is_protected, protected
from hermes.agent.compaction.stubs import MIN_CHARS, demotable, summarize_result

_ROW_FLOOR = 8                         # the most rows a count floor protects
_KEEP_RECENT = 3                       # rows the pressure pass never stubs
_EXCERPT = 600


@dataclass(frozen=True, slots=True)
class Window:
    """`rows` is the working copy (old tool results stubbed); `rows[start:end]` is summarized."""

    rows: tuple[dict[str, Any], ...]
    start: int
    end: int


Price = Callable[[int], int]


def plan(rows: Sequence[Row], policy: CompactionPolicy) -> Window | None:
    """None when there is too little to compact: no window, or too few rows past the head."""
    first_n = 0 if any(map(is_carrier, rows)) else policy.protect_first_n
    if len(rows) <= first_n + 4:
        return None
    working = prune(rows, policy)
    start = forward(working, first_n)
    end = tail_cut(working, start, policy)
    latest = last_real_user(working)
    if end == latest:  # the summary may merge into the first tail row: keep the request out of that slot
        bridge = latest - 1
        role = working[bridge].get("role") if bridge >= 0 else None
        bridge = backward(working, latest) if role == "tool" else bridge if role == "assistant" else -1
        if bridge >= _progress_floor(working, start, bridge):
            end = bridge
    return Window(tuple(working), start, end) if start < end else None


def forward(rows: Sequence[Row], i: int) -> int:
    while i < len(rows) and rows[i].get("role") == "tool":
        i += 1
    return i


def backward(rows: Sequence[Row], i: int) -> int:
    """A cut inside a tool group moves onto the group's assistant row."""
    if i <= 0 or i >= len(rows):
        return i
    check = next((j for j in range(i - 1, -1, -1) if rows[j].get("role") != "tool"), -1)
    return check if check >= 0 and rows[check].get("role") == "assistant" and rows[check].get("tool_calls") else i


def _walk(rows: Sequence[Row], head: int, ceiling: int, floor: int, *, at_break: bool,
          price: Price) -> tuple[int, int]:
    """Newest first, accept rows until *ceiling* (once *floor* rows are held): `(cut, tokens)`."""
    n, spent, cut = len(rows), 0, len(rows)
    for i in range(n - 1, head - 1, -1):
        cost = price(i)
        if spent + cost > ceiling and n - i >= floor:
            return (i if at_break else cut), spent
        spent += cost
        cut = i
    return cut, spent


def _plain(rows: Sequence[Row], policy: CompactionPolicy) -> Price:
    return lambda i: policy.price(rows[i])


def _newest_carrier(rows: Sequence[Row], head: int) -> int:
    return next((i for i in range(len(rows) - 1, head - 1, -1) if is_carrier(rows[i])), -1)


def tail_cut(rows: Sequence[Row], head: int, policy: CompactionPolicy) -> int:
    n, budget, soft = len(rows), policy.tail_budget, policy.soft_ceiling
    available = max(0, n - head - 1)
    min_tail = min(max(3, min(policy.protect_last_n, _ROW_FLOOR)), max(3, available - 2), available) \
        if available > 1 else 0
    floor = 0 if soft >= min_tail * policy.price({}) else min_tail
    newest = _newest_carrier(rows, head)  # rows up to the newest summary are folded into it: they cost nothing
    price: Price = (lambda i: 0 if i <= newest else policy.price(rows[i])) if newest >= 0 else _plain(rows, policy)
    cut, spent = _walk(rows, head, soft, floor, at_break=False, price=price)
    if cut <= head and 0 < spent <= soft:
        cut, _ = _walk(rows, head, budget, min_tail, at_break=True, price=price)
    cut = min(cut, n - max(floor, 1))
    if cut <= head:
        cut = max(n - min_tail, head + 1)
    cut = backward(rows, cut)
    user = last_real_user(rows, head)
    anchored = _keep_user(rows, cut, head, user)
    split = (anchored < cut and isinstance(rows[user].get("content"), str) and policy.price(rows[user]) <= soft
             and any(rows[i].get("tool_calls") for i in range(user, cut))
             and _walk(rows, anchored, soft, 0, at_break=False, price=_plain(rows, policy))[0] > anchored)
    if not split:
        cut = _keep_reply(rows, anchored, head, policy)
    return min(n, forward(rows, max(cut, _progress_floor(rows, head, cut))))


def _keep_user(rows: Sequence[Row], cut: int, head: int, user: int) -> int:
    if user < 0 or user >= cut:
        return cut
    if head + 1 <= user:
        return user
    pair_end = user + 1  # the clamp would strand the request: summarize the whole exchange instead
    if pair_end < len(rows) and rows[pair_end].get("role") == "assistant":
        pair_end = forward(rows, pair_end + 1)
    return max(pair_end, head + 1)


def _keep_reply(rows: Sequence[Row], cut: int, head: int, policy: CompactionPolicy) -> int:
    """Keep the newest visible assistant reply (and its turn's earlier text rows) in the tail,
    unless that would keep tool output priced over the soft ceiling."""
    last, last_any = -1, -1
    for i in range(len(rows) - 1, head - 1, -1):
        if rows[i].get("role") != "assistant" or is_carrier(rows[i]):
            continue
        last_any = last_any if last_any >= 0 else i
        if text_of(rows[i]).strip():
            last = i
            break
    last = last if last >= 0 else last_any
    if last < 0:
        return cut
    for anchor in _reply_starts(rows, last, head):
        if anchor >= cut:
            return cut
        new_cut = max(backward(rows, anchor), head + 1)
        heavy = (any(rows[i].get("tool_calls") for i in range(new_cut, cut))
                 and sum(policy.price(rows[i]) for i in range(new_cut, cut)) > policy.soft_ceiling)
        if not (new_cut < cut and heavy):
            return new_cut
    return cut


def _reply_starts(rows: Sequence[Row], end: int, lower: int) -> list[int]:
    if sum(1 for row in rows[end + 1:] if is_real_user(row)) > 1:
        return [end]
    starts = [end]
    for i in range(end - 1, lower - 1, -1):
        row = rows[i]
        if row.get("role") not in ("assistant", "tool") or is_carrier(row):
            break
        if row.get("role") == "assistant":
            if rows[i + 1].get("role") == "assistant":
                break
            if text_of(row).strip():
                starts.insert(0, i)
    return starts


def _progress_floor(rows: Sequence[Row], head: int, cut: int) -> int:
    """The lowest cut that leaves the window a row besides earlier summaries."""
    floor, newest = head + 1, _newest_carrier(rows, head)
    if newest < 0 or not all(map(is_carrier, rows[head:max(cut, newest + 1)])):
        return floor
    raised = forward(rows, newest + 2)
    user = last_real_user(rows, newest + 1)
    return floor if raised >= len(rows) or 0 <= user < raised else raised


def pending_round(rows: Sequence[Row]) -> range:
    """The tool results the conversation ends with that no assistant row has answered yet."""
    end = len(rows)
    while end and rows[end - 1].get("role") not in ("assistant", "tool"):
        end -= 1
    start = end
    while start > 0 and rows[start - 1].get("role") == "tool":
        start -= 1
    return range(start, end)


def prune(rows: Sequence[Row], policy: CompactionPolicy) -> list[dict[str, Any]]:
    """A copy with old tool results stubbed: duplicates first, then everything older than the
    tail budget, then (when the tail alone is over its ceiling) inside the tail. The round the
    model has not read yet is spared when it fits a fifth of the input window."""
    result = [dict(row) for row in rows]
    n, calls = len(result), calls_by_id(result)
    protect = min(policy.protect_last_n, n, _ROW_FLOOR)
    boundary = min(_walk(result, 0, policy.tail_budget, protect, at_break=True, price=_plain(result, policy))[0],
                   n - protect)
    unread, spared = pending_round(result), spared_round(result, policy)
    boundary = min(boundary, spared.start) if spared else boundary
    _dedupe(result)
    keep = protected(result, boundary)  # a skill just loaded, or named in the tail, keeps its body
    for i in range(max(0, boundary)):
        demote(result, i, calls, unread=i in unread, skills=keep)
    retire_tool_images(result, spared)  # the newest pictures stay; older ones would ride every request
    _pressure(result, boundary, policy, calls, spared, unread)
    return result


def spared_round(rows: Sequence[Row], policy: CompactionPolicy) -> range:
    """The unread round (with its call row), spared by every pass when it fits a fifth of the input window."""
    unread = pending_round(rows)
    spared = range(unread.start - 1, unread.stop) if unread and unread.start > 0 and \
        rows[unread.start - 1].get("tool_calls") else unread
    return range(0) if sum(policy.price(rows[i]) for i in spared) > int(policy.input_window * 0.20) else spared


def _dedupe(result: list[dict[str, Any]]) -> None:
    seen: set[str] = set()
    for i in range(len(result) - 1, -1, -1):
        content = result[i].get("content")
        if result[i].get("role") != "tool" or not isinstance(content, str) or len(content) < MIN_CHARS:
            continue
        digest = hashlib.md5(content.encode("utf-8", errors="replace"), usedforsecurity=False).hexdigest()[:12]
        if digest in seen:
            result[i] = {**result[i], "content": texts()["stubs"]["duplicate"]}
        seen.add(digest)


def demote(result: list[dict[str, Any]], i: int, calls: Mapping[str, tuple[str, str]], *, unread: bool = False,
           skills: set[str] | None = None) -> bool:
    """Replace the tool result at *i* with its stub; an unread one keeps its head and tail. A
    `skill_view` of one of *skills* stays whole."""
    row = result[i]
    if row.get("role") == "tool" and isinstance(row.get("content"), list):
        parts = without_images(row["content"], texts()["media"]["tool"])
        if parts is not None:
            result[i] = {**row, "content": parts}
        return parts is not None
    if row.get("role") != "tool" or not demotable(row.get("content")):
        return False
    content = str(row["content"])
    name, arguments = calls.get(str(row.get("tool_call_id") or ""), ("unknown", ""))
    if is_protected(name, arguments, skills):
        return False
    stub = summarize_result(name, arguments, content)
    if unread and len(content) > _EXCERPT * 2:
        excerpt = (f"{stub} — the full output was demoted unread; its first {_EXCERPT:,} and last {_EXCERPT:,} chars "
                   "follow. Re-read the rest from the source (or page it with a narrower command) rather than "
                   f"re-running this call.\n--- begin excerpt ---\n{content[:_EXCERPT]}\n--- end of head / start of "
                   f"tail ---\n{content[-_EXCERPT:]}\n--- end excerpt ---")
        stub = excerpt if len(excerpt) < len(content) else stub
    result[i] = {**row, "content": stub}
    return True


def _pressure(result: list[dict[str, Any]], boundary: int, policy: CompactionPolicy,
              calls: Mapping[str, tuple[str, str]], spared: range, unread: range) -> None:
    soft, start = policy.soft_ceiling, max(0, boundary)
    end = len(result) - min(_KEEP_RECENT, len(result))

    def over() -> bool:
        return sum(policy.price(result[i]) for i in range(start, len(result))) > soft

    if end <= boundary or not over():
        return
    for i in range(start, end):
        if i not in spared:
            demote(result, i, calls, unread=i in unread)
        if not over():
            return
    last = next((i for i in range(len(result) - 1, -1, -1) if result[i].get("role") == "tool"), None)
    for i in range(start, len(result)):
        if i != last and i not in spared:
            demote(result, i, calls, unread=i in unread)
    if last is not None and last not in spared and last >= boundary and over():
        demote(result, last, calls, unread=last in unread)
