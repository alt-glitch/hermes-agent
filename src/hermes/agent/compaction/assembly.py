"""After the summary exists: save the originals of every tool result the compaction shortens or
replaces, then build the new rows (kept head, the summary, kept tail) with the summary placed so
roles still alternate for the strictest template: its own row, or merged into the tail's first row."""

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from hermes.agent.compaction.cut_plan import Window, demote
from hermes.agent.compaction.policy import texts
from hermes.agent.compaction.row_kinds import (
    Row,
    calls_by_id,
    is_carrier,
    is_real_user,
    mark,
    prior_content,
    text_of,
    visible_role,
)
from hermes.agent.compaction.skills import MARKER_PREFIX, marker, view_names, with_rule
from hermes.agent.compaction.stubs import Archive, has_pointer, is_stub, refs, view_failed, with_pointer
from hermes.agent.conversation.legacy import recognise
from hermes.agent.notices import Kind
from hermes.core.ids import SessionId

_KEEP_ROUNDS = 6                       # newest tool rounds the tail keeps whole
_DEMOTE_CHARS = 1_500


@dataclass(frozen=True, slots=True)
class Assembled:
    rows: tuple[dict[str, Any], ...]
    carrier: int                       # index of the row holding the summary


def commit(originals: Sequence[Row], window: Window, archive: Archive) -> list[dict[str, Any]]:
    """The working rows with every shortened result's original saved and named in its stub, in three
    steps as `main` takes them: what the prune shortened; then the window's results the summary
    replaces (each its stub, or `[Tool output archived]`), saved as they stood after the first step;
    then the stale tail's. A failed write keeps that row as it was before the step."""
    calls = calls_by_id(window.rows)
    rows = _archived(originals, [dict(row) for row in window.rows], archive, calls)
    offloaded = list(rows)
    for i in range(window.start, window.end):
        content = offloaded[i].get("content")
        if not demote(offloaded, i, calls) and offloaded[i].get("role") == "tool" and content and \
                (not isinstance(content, str) or not has_pointer(content)):
            offloaded[i] = {**offloaded[i], "content": texts()["stubs"]["archived"]}
    rows = _archived(rows, offloaded, archive, calls)
    stale = list(rows)
    _demote_stale_tail(stale, window.end, archive.session_id)
    return _archived(rows, stale, archive, calls)


def _archived(before: Sequence[Row], after: list[dict[str, Any]], archive: Archive,
              calls: Mapping[str, tuple[str, str]]) -> list[dict[str, Any]]:
    """*after* with the original of each tool result it changed saved and named."""
    rows = list(after)
    for i, (original, row) in enumerate(zip(before, after, strict=True)):
        if original.get("role") != "tool" or row.get("content") == original.get("content"):
            continue
        body = original.get("content")
        if isinstance(body, str) and has_pointer(body):
            continue
        text = body if isinstance(body, str) else json.dumps(body, ensure_ascii=False)
        name = calls.get(str(original.get("tool_call_id") or ""), ("unknown", ""))[0]
        pointer = archive.save(text, name, str(original.get("tool_call_id")))
        rows[i] = {**row, "content": with_pointer(row.get("content"), pointer)} if pointer else dict(original)
    return rows


def _demote_stale_tail(rows: list[dict[str, Any]], tail: int, session_id: SessionId) -> None:
    kept, rounds, previous = set(), 0, None
    for i in (i for i in range(len(rows) - 1, tail - 1, -1) if rows[i].get("role") == "tool"):
        rounds += previous is None or previous - i > 1
        previous = i
        if rounds > _KEEP_ROUNDS:
            break
        kept.add(i)
    hint = (f" Recover with session_search(query=..., session_id='{session_id}', role_filter='tool', detail='full')"
            if session_id else "")
    calls, skills = calls_by_id(rows), view_names(rows)
    for i in range(tail, len(rows)):
        content = rows[i].get("content")
        if rows[i].get("role") != "tool" or i in kept or not isinstance(content, str) \
                or len(content) < _DEMOTE_CHARS or MARKER_PREFIX in content or is_stub(content):
            continue
        call_id = str(rows[i].get("tool_call_id") or "")
        name = calls.get(call_id, ("tool", ""))[0]
        stub = (f"[{name or 'tool'} output demoted at compaction — {len(content):,} chars preserved in session "
                f"history.{hint}]")
        if (skill := skills.get(call_id)) and not view_failed(content):
            stub += " " + marker(skill)  # the model must not act on instructions it no longer has
        rows[i] = {**rows[i], "content": stub}


def assemble(rows: Sequence[Row], window: Window, tail_start: int, carriers: set[int], summary: str,
             archive: Archive, originals: Sequence[Row]) -> Assembled:
    """Head, summary, tail. The summary names every archive the dropped rows pointed at that no kept
    row (nor the summary itself) still names."""
    head = [kept for row in rows[:window.start] if (kept := prior_content(row)) is not None]
    tail = [kept for i in range(max(window.end, tail_start), len(rows))
            if not (i in carriers and i >= tail_start) and (kept := prior_content(rows[i])) is not None]
    named = refs(kept for row in rows if (kept := prior_content(row)) is not None)
    missing = sorted(named - refs([*head, {"content": summary}, *tail]))
    if missing:
        listed = "".join(f"\n- {archive.display(ref)}" for ref in missing)
        summary += f"\n\n{texts()['post']['archive_heading']}{listed}"
    summary, head, tail = with_rule(summary, head, tail)
    return _restate(_place(head, tail, window.start, summary), _in_flight(originals))


def _place(head: list[dict[str, Any]], tail: list[dict[str, Any]], start: int, summary: str) -> Assembled:
    declared = {str(c.get("id")) for row in (*head, *tail) for c in row.get("tool_calls") or ()}
    head, tail = ([row for row in rows if row.get("role") != "tool" or str(row.get("tool_call_id")) in declared]
                  for rows in (head, tail))  # a result whose call was summarized goes with it
    frame = texts()["frame"]
    last_head = next((r for r in map(visible_role, reversed(head)) if r is not None), None) if head else "user"
    first = next(((i, r) for i, r in enumerate(map(visible_role, tail)) if r is not None), (None, None))
    forced = start == 0 or last_head == "system" or not any(
        row.get("role") == "user" and text_of(row).strip() for row in (*head, *tail))
    role = "user" if last_head in (None, "assistant", "tool") or forced else "assistant"
    merge = False
    if first[1] is not None and role == first[1]:
        flipped = "assistant" if role == "user" else "user"
        if flipped != last_head and last_head is not None and not forced:
            role = flipped
        else:
            merge = bool(tail)
    if not merge:
        carrier = {"role": role, "content": f"{summary}\n\n{frame['end']}"}
        return _paired([*head, carrier, *tail], carrier)
    row = tail[first[0] if forced and first[0] is not None else 0]
    old = text_of(row)
    if forced and role == "user":
        row["content"] = f"{summary}\n\n{frame['end']}\n\n{old}"
    else:
        inner = summary.removeprefix(f"{frame['open']}\n")   # one envelope around the kept row and the summary
        row["content"] = f"{frame['prior_header']}\n{old}\n\n{frame['delimiter']}\n\n{inner}\n\n{frame['end']}"
    return _paired([*head, *tail], row)


def _paired(rows: list[dict[str, Any]], carrier: dict[str, Any]) -> Assembled:
    """Calls whose results were summarized are stripped (a row left with neither text nor calls
    says so). The newest assistant row's calls are the round in flight and stay."""
    answered = {str(row.get("tool_call_id")) for row in rows if row.get("role") == "tool"}
    last = next((i for i in range(len(rows) - 1, -1, -1) if rows[i].get("role") != "tool"), -1)
    for i, row in enumerate(rows):
        calls = row.get("tool_calls")
        if row.get("role") != "assistant" or i == last or not calls:
            continue
        kept = [c for c in calls if str(c.get("id")) in answered]
        if len(kept) == len(calls):
            continue
        if kept:
            row["tool_calls"] = kept
        else:
            row.pop("tool_calls")
            row["content"] = row.get("content") or "(tool call removed)"
    return Assembled(tuple(rows), next(i for i, row in enumerate(rows) if row is carrier))


def _in_flight(rows: Sequence[Row]) -> str | None:
    """The newest request when no text reply has answered it yet (the turn is mid-way), as typed.
    A steer belongs to the turn it was sent into and never stands for its request. A request an
    earlier compaction moved onto its summary row (restated, or merged after the end marker) counts:
    that row is then its only copy."""
    for i in range(len(rows) - 1, -1, -1):
        task = _carried_request(rows[i]) if is_carrier(rows[i]) else _unframed(text_of(rows[i])) \
            if _is_request(rows[i]) else None
        if task is not None:
            break
    else:
        return None
    for row in reversed(rows[i + 1:]):
        if row.get("role") != "assistant" or row.get("tool_calls"):
            break
        if text_of(row).strip():
            return None
    return task if task.strip() else None


def _unframed(text: str) -> str:
    """A request as typed, without the frame an earlier restatement put ahead of it."""
    marker = mark(text, "in_progress")
    return text.rsplit(marker, 1)[1].removeprefix("\n") if marker in text else text


def _is_request(row: Row) -> bool:
    return is_real_user(row) and not _is_steer(text_of(row))


def _is_steer(text: str) -> bool:
    return (hit := recognise(text)) is not None and hit.kind is Kind.STEER


def _carried_request(row: Row) -> str | None:
    """The request a user-role summary row carries after its last end marker, without the restating
    frame; None when nothing follows the marker but a steer."""
    text = text_of(row)
    end = mark(text, "end")
    if row.get("role") != "user" or end not in text:
        return None
    after = text.rsplit(end, 1)[1]
    if mark(after, "in_progress") in after:
        return _unframed(after)
    return after.removeprefix("\n\n") if after.strip() and not _is_steer(after) else None


def _restate(built: Assembled, task: str | None) -> Assembled:
    """A request the summary swallowed while it was still being worked on is said again after the
    summary (whose prefix tells the model to act only on what follows it): merged onto the summary
    row, ahead of a steer it carries, when the rows end on a user turn, else as its own user row. The
    old copy kept ahead of the summary is dropped."""
    frame = texts()["frame"]
    rows, carrier = list(built.rows), built.rows[built.carrier]
    text = text_of(carrier)
    end_mark = mark(text, "end")
    if task is None or end_mark not in text or any(map(_is_request, rows[built.carrier + 1:])) \
            or _carried_request(carrier) is not None:
        return built
    last_visible = next((r for r in map(visible_role, reversed(rows)) if r is not None), None)
    kept = [row for row in rows if row is carrier or row.get("role") != "user" or text_of(row) != task]
    if len(kept) != len(rows):
        first = kept[0] if kept else carrier
        if first.get("role") != "user":
            if visible_role(carrier) is None:
                return built  # the summary rides on a call row: moving it would part the call from its results
            kept.remove(carrier)
            kept.insert(0, carrier)
        before = next((r for r in map(visible_role, reversed(kept[:kept.index(carrier)])) if r is not None), None)
        if visible_role(carrier) == "assistant" and before != "user":
            carrier["role"] = "user"
            last_visible = next((r for r in map(visible_role, reversed(kept)) if r is not None), None)
    restated = f"{frame['in_progress']}\n{task}"
    if last_visible == "user" and visible_role(carrier) == "user":
        summary, end, steer = text.rpartition(end_mark)
        carrier["content"] = f"{summary}{end}\n\n{restated}{steer}"
    elif last_visible == "user":  # an assistant summary, a steer after it: the request goes ahead of the steer
        at = next(i for i in range(kept.index(carrier) + 1, len(kept)) if kept[i].get("role") == "user")
        kept[at] = {**kept[at], "content": f"{restated}\n\n{text_of(kept[at])}"}
    else:
        kept.append({"role": "user", "content": restated})
    return Assembled(tuple(kept), next(i for i, row in enumerate(kept) if row is carrier))
