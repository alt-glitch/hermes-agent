"""After the summary exists: save the originals of every tool result the compaction shortens or
replaces, then build the new rows (kept head, the summary, kept tail) with the summary placed so
roles still alternate for the strictest template: its own row, or merged into the tail's first row.

Every row built here is typed as it is made: the carrier holds a `Summary` (its text made by the one
serializer, `conversation.wire.carrier`), a shortened result a `Stub`, a restated request `Restated`."""

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace

from hermes.agent.compaction import markers
from hermes.agent.compaction.cut_plan import Window, demote
from hermes.agent.compaction.policy import texts
from hermes.agent.compaction.row_kinds import (
    Entry,
    calls_by_id,
    is_carrier,
    is_real_user,
    is_steer,
    prior_content,
    text_of,
    visible_role,
)
from hermes.agent.compaction.skills import marker, view_names, with_rule
from hermes.agent.compaction.stubs import Archive, has_pointer, refs, view_failed, with_pointer
from hermes.agent.conversation import wire
from hermes.agent.conversation.parts import (
    AssistantMessage,
    Call,
    Layout,
    Message,
    Output,
    Restated,
    Said,
    Stub,
    StubKind,
    Summary,
    ToolResult,
    UserMessage,
)
from hermes.agent.notices import Kind
from hermes.core.ids import SessionId

_KEEP_ROUNDS = 6                       # newest tool rounds the tail keeps whole
_DEMOTE_CHARS = 1_500


@dataclass(frozen=True, slots=True)
class Assembled:
    rows: tuple[Entry, ...]
    carrier: int                       # index of the row holding the summary


def commit(originals: Sequence[Entry], window: Window, archive: Archive) -> list[Entry]:
    """The working rows with every shortened result's original saved and named in its stub, in three
    steps as `main` takes them: what the prune shortened; then the window's results the summary
    replaces (each its stub, or `[Tool output archived]`), saved as they stood after the first step;
    then the stale tail's. A failed write keeps that row as it was before the step."""
    calls = calls_by_id(window.rows)
    rows = _archived(originals, list(window.rows), archive, calls)
    offloaded = list(rows)
    for i in range(window.start, window.end):
        entry = offloaded[i]
        if not demote(offloaded, i, calls) and entry.role == "tool" and entry.content and \
                (not isinstance(entry.content, str) or not has_pointer(entry)):
            offloaded[i] = entry.shortened(Stub(StubKind.ARCHIVED, texts()["stubs"]["archived"]))
    rows = _archived(rows, offloaded, archive, calls)
    stale = list(rows)
    _demote_stale_tail(stale, window.end, archive.session_id)
    return _archived(rows, stale, archive, calls)


def _archived(before: Sequence[Entry], after: list[Entry], archive: Archive,
              calls: Mapping[str, tuple[str, str]]) -> list[Entry]:
    """*after* with the original of each tool result it changed saved and named."""
    rows = list(after)
    for i, (original, entry) in enumerate(zip(before, after, strict=True)):
        if original.role != "tool" or entry.content == original.content:
            continue
        if isinstance(original.content, str) and has_pointer(original):
            continue
        body = original.content
        text = body if isinstance(body, str) else json.dumps(body, ensure_ascii=False)
        name = calls.get(original.call_id, ("unknown", ""))[0]
        ref = archive.save(text, name, original.call_id)
        stub = entry.stub
        rows[i] = entry.shortened(with_pointer(stub, ref, archive.display(ref))) if ref and stub else original
    return rows


def _demote_stale_tail(rows: list[Entry], tail: int, session_id: SessionId) -> None:
    kept, rounds, previous = set(), 0, None
    for i in (i for i in range(len(rows) - 1, tail - 1, -1) if rows[i].role == "tool"):
        rounds += previous is None or previous - i > 1
        previous = i
        if rounds > _KEEP_ROUNDS:
            break
        kept.add(i)
    hint = (f" Recover with session_search(query=..., session_id='{session_id}', role_filter='tool', detail='full')"
            if session_id else "")
    calls, skills = calls_by_id(rows), view_names(rows)
    for i in range(tail, len(rows)):
        entry = rows[i]
        content = entry.content
        if entry.role != "tool" or i in kept or not isinstance(content, str) or len(content) < _DEMOTE_CHARS \
                or not isinstance(entry.message, ToolResult) or not isinstance(entry.message.body, Output):
            continue
        name = calls.get(entry.call_id, ("tool", ""))[0]
        line = (f"[{name or 'tool'} output demoted at compaction — {len(content):,} chars preserved in session "
                f"history.{hint}]")
        marks: tuple[str, ...] = ()
        if (skill := skills.get(entry.call_id)) and not view_failed(entry.message.body):
            line += " " + marker(skill)  # the model must not act on instructions it no longer has
            marks = (skill,)
        rows[i] = entry.shortened(Stub(StubKind.DEMOTED, line, None, marks))


def assemble(rows: Sequence[Entry], window: Window, tail_start: int, carriers: set[int], summary: str,
             archive: Archive, originals: Sequence[Entry]) -> Assembled:
    """Head, summary, tail. The summary names every archive the dropped rows pointed at that no kept
    row (nor the summary itself) still names."""
    head = [kept for row in rows[:window.start] if (kept := prior_content(row)) is not None]
    tail = [kept for i in range(max(window.end, tail_start), len(rows))
            if not (i in carriers and i >= tail_start) and (kept := prior_content(rows[i])) is not None]
    named = refs(kept for row in rows if (kept := prior_content(row)) is not None)
    missing = sorted(named - refs([*head, *tail]) - set(markers.archives(summary)))
    body = _body(summary)
    text = summary
    if missing:
        listed = "".join(f"\n- {archive.display(ref)}" for ref in missing)
        text += f"\n\n{texts()['post']['archive_heading']}{listed}"
    ruled, head, tail = with_rule(text, head, tail)
    if ruled != text:
        body += ruled[len(text):]
    typed = Summary(ruled, body, archives=tuple(sorted(markers.archives(ruled))),
                    skills=markers.skills(ruled))
    return _restate(_place(head, tail, window.start, typed), _in_flight(originals))


def _body(summary: str) -> str:
    prefix = texts()["frame"]["prefix"]
    return summary[len(prefix):].strip() if summary.startswith(prefix) else summary.strip()


def _carrying(entry: Entry, summary: Summary) -> Entry:
    """*entry* (a kept row, or a new one) holding *summary*: its text the serializer's, its calls kept."""
    message: Message
    if entry.role == "assistant":
        calls = tuple(p for p in entry.message.parts if isinstance(p, Call)) \
            if isinstance(entry.message, AssistantMessage) else ()
        message = AssistantMessage((summary, *calls))
    else:
        message = UserMessage((summary,))
    return Entry({**entry.row, "content": wire.carrier(summary)}, message)


def _kind(entry: Entry) -> Kind | None:
    return entry.message.kind if isinstance(entry.message, UserMessage) else None


def _place(head: list[Entry], tail: list[Entry], start: int, summary: Summary) -> Assembled:
    declared = {str(c.get("id")) for row in (*head, *tail) for c in row.calls}
    head, tail = ([row for row in rows if row.role != "tool" or row.call_id in declared]
                  for rows in (head, tail))  # a result whose call was summarized goes with it
    last_head = next((r for r in map(visible_role, reversed(head)) if r is not None), None) if head else "user"
    first = next(((i, r) for i, r in enumerate(map(visible_role, tail)) if r is not None), (None, None))
    forced = start == 0 or last_head == "system" or not any(
        row.role == "user" and text_of(row).strip() for row in (*head, *tail))
    role = "user" if last_head in (None, "assistant", "tool") or forced else "assistant"
    merge = False
    if first[1] is not None and role == first[1]:
        flipped = "assistant" if role == "user" else "user"
        if flipped != last_head and last_head is not None and not forced:
            role = flipped
        else:
            merge = bool(tail)
    if not merge:
        carrier = _carrying(Entry({"role": role, "content": ""}, UserMessage(())), summary)
        return _paired([*head, carrier, *tail], len(head))
    at = first[0] if forced and first[0] is not None else 0
    row = tail[at]
    layout = Layout.AHEAD if forced and role == "user" else Layout.MERGED
    tail[at] = _carrying(row, replace(summary, layout=layout, prior=text_of(row), prior_kind=_kind(row)))
    return _paired([*head, *tail], len(head) + at)


def _paired(rows: list[Entry], carrier: int) -> Assembled:
    """Calls whose results were summarized are stripped (a row left with neither text nor calls
    says so). The newest assistant row's calls are the round in flight and stay."""
    answered = {row.call_id for row in rows if row.role == "tool"}
    last = next((i for i in range(len(rows) - 1, -1, -1) if rows[i].role != "tool"), -1)
    for i, entry in enumerate(rows):
        calls = entry.calls
        if entry.role != "assistant" or i == last or not calls:
            continue
        kept = [c for c in calls if str(c.get("id")) in answered]
        if len(kept) == len(calls):
            continue
        row = dict(entry.row)
        if kept:
            row["tool_calls"] = kept
        else:
            row.pop("tool_calls")
            row["content"] = row.get("content") or "(tool call removed)"
        message = entry.message
        if isinstance(message, AssistantMessage):
            ids = {str(c.get("id")) for c in kept}
            parts = [p for p in message.parts if not isinstance(p, Call) or p.id in ids]
            if not kept and not entry.content:
                parts.append(Said("(tool call removed)"))
            message = AssistantMessage(tuple(parts), message.finish)
        rows[i] = entry.with_row(row, message)
    return Assembled(tuple(rows), carrier)


@dataclass(frozen=True, slots=True)
class _Request:
    text: str
    uid: str | None


def _in_flight(rows: Sequence[Entry]) -> _Request | None:
    """The newest request when no text reply has answered it yet (the turn is mid-way), as typed.
    A steer belongs to the turn it was sent into and never stands for its request. A request an
    earlier compaction moved onto its summary row (restated, or merged after the end marker) counts:
    that row is then its only copy."""
    for i in range(len(rows) - 1, -1, -1):
        task = _carried_request(rows[i]) if is_carrier(rows[i]) else _request(rows[i]) \
            if _holds_request(rows[i]) else None
        if task is not None:
            break
    else:
        return None
    for row in reversed(rows[i + 1:]):
        if row.role != "assistant" or row.calls:
            break
        if text_of(row).strip():
            return None
    return _Request(task, rows[i].uid) if task.strip() else None


def _request(entry: Entry) -> str:
    """A request as typed, without the frame an earlier restatement put ahead of it."""
    message = entry.message
    if isinstance(message, UserMessage):
        restated = [p.text for p in message.parts if isinstance(p, Restated)]
        if restated:
            return restated[-1]
    return text_of(entry)


def _is_request(entry: Entry) -> bool:
    return is_real_user(entry) and not is_steer(entry)


def _holds_request(entry: Entry) -> bool:
    """A request as typed, or one an earlier compaction restated on a row of its own (that row is then its only
    copy: a second compaction must find it there, not an older request behind it)."""
    message = entry.message
    return _is_request(entry) or (entry.role == "user" and isinstance(message, UserMessage)
                                  and any(isinstance(p, Restated) for p in message.parts))


def _carried_request(entry: Entry) -> str | None:
    """The request a user-role summary row carries after its end line, without the restating frame;
    None when nothing follows the line but a steer."""
    summary = entry.summary
    if entry.role != "user" or summary is None:
        return None
    if summary.restated:
        return summary.restated
    if summary.layout is Layout.AHEAD and summary.prior.strip() and summary.prior_kind is not Kind.STEER:
        return summary.prior
    return None


def _restate(built: Assembled, request: _Request | None) -> Assembled:
    """A request the summary swallowed while it was still being worked on is said again after the
    summary (whose prefix tells the model to act only on what follows it): merged onto the summary
    row, ahead of a steer it carries, when the rows end on a user turn, else as its own user row. The
    old copy kept ahead of the summary is dropped."""
    rows, carrier = list(built.rows), built.rows[built.carrier]
    summary = carrier.summary
    if request is None or summary is None or any(map(_holds_request, rows[built.carrier + 1:])) \
            or _carried_request(carrier) is not None:
        return built
    task = request.text
    last_visible = next((r for r in map(visible_role, reversed(rows)) if r is not None), None)
    kept = [row for row in rows if row is carrier or row.role != "user" or text_of(row) != task]
    if len(kept) != len(rows):
        first = kept[0] if kept else carrier
        if first.role != "user":
            if visible_role(carrier) is None:
                return built  # the summary rides on a call row: moving it would part the call from its results
            kept.remove(carrier)
            kept.insert(0, carrier)
        before = next((r for r in map(visible_role, reversed(kept[:kept.index(carrier)])) if r is not None), None)
        if visible_role(carrier) == "assistant" and before != "user":
            moved = Entry({**carrier.row, "role": "user"}, UserMessage((summary,)))
            kept[kept.index(carrier)] = moved
            carrier = moved
            last_visible = next((r for r in map(visible_role, reversed(kept)) if r is not None), None)
    at_carrier = kept.index(carrier)
    if last_visible == "user" and visible_role(carrier) == "user":
        kept[at_carrier] = _carrying(carrier, replace(summary, restated=task))
    elif last_visible == "user":  # an assistant summary, a steer after it: the request goes ahead of the steer
        at = next(i for i in range(at_carrier + 1, len(kept)) if kept[i].role == "user")
        steer = kept[at]
        parts = steer.message.parts if isinstance(steer.message, UserMessage) else ()
        kept[at] = Entry({**steer.row, "content": f"{wire.restated(task)}\n\n{text_of(steer)}"},
                         UserMessage((Restated(task), *parts)))
    else:
        kept.append(Entry({"role": "user", "content": wire.restated(task)},
                          UserMessage((Restated(task),)), request.uid))
    return Assembled(tuple(kept), at_carrier)
