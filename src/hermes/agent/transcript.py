"""`Transcript`: the only owner of the rule that every tool call gets exactly one result.

Messages are append-only, in the wire (and persisted) shape, so every request repeats the one
before it byte for byte. While a round of tool calls is open only that round's results may be
appended, each call once. `close_open` is the turn's one exit for open calls: a call that never
started gets a "not run" result, a call that started gets "outcome unknown", whatever the exit
path was. A result that arrives after that is refused (formal/turn_tool_pairing, design rule).
"""

import enum
import uuid
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import Any

from hermes.agent.conversation import legacy, rows, wire
from hermes.agent.conversation.codec import encode
from hermes.agent.conversation.parts import (
    AssistantMessage,
    AssistantPart,
    Call,
    Ending,
    Message,
    Output,
    Said,
    Thought,
    ToolResult,
    UserMessage,
)
from hermes.agent.redirect import PLACEHOLDER
from hermes.core.ids import MessageUid
from hermes.core.json import JsonObject
from hermes.model import AssistantTurn, ToolCall, Usage, canonical_arguments
from hermes.model.think import inline_reasoning, reply_text
from hermes.tools import Status, ToolOutcome

FAILED_TURN = "failed_turn"            # `messages.display_kind` of a failed turn's boundary row


class IllegalAppend(Exception):
    """An append that would break pairing or alternation. A bug in the caller, never repaired."""


class CallState(enum.Enum):
    PENDING = "pending"
    STARTED = "started"
    ANSWERED = "answered"


@dataclass(slots=True)
class _Round:
    calls: tuple[ToolCall, ...]
    state: dict[str, CallState] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self.state = {call.id: CallState.PENDING for call in self.calls}

    def open_ids(self) -> tuple[str, ...]:
        return tuple(call.id for call in self.calls if self.state[call.id] is not CallState.ANSWERED)


# What the model is told about a call the turn closed. Chosen by the call's state, never by
# the exit path: "not run" is true only for a tool that never started.
SYNTHETIC = {
    CallState.PENDING: (Status.NOT_RUN, "[Tool not run: the turn ended before {name} started ({reason})]"),
    CallState.STARTED: (Status.OUTCOME_UNKNOWN,
                        "[Tool outcome unknown: {name} started but the turn ended before it returned ({reason})]"),
}

@dataclass(frozen=True, slots=True)
class RowMeta:
    """What a store needs beside the wire row: the call a tool row answers, how it ended, and
    the reply's finish reason."""

    finish: str | None = None
    usage: Usage | None = None
    uid: str | None = None             # `messages.message_uid`; the sink mints one when None
    reasoning: str | None = None       # the reply's reasoning text, stored for display (never resent)
    shown: str | None = None           # what a client shows when it differs from what the model is sent
    display_kind: str | None = None    # `messages.display_kind` (`failed_turn`, `hidden`, ...)
    metadata: JsonObject | None = None  # `messages.display_metadata`: the row's parts to keep (`conversation.codec`)
    message: Message | None = None     # the row as a typed message

    @classmethod
    def user(cls, message: UserMessage, uid: str | None, content: object) -> RowMeta:
        """Use the same display text and metadata on append and after compaction."""
        row = wire.stored(message)
        shown = row.content if row.content != content else None
        return cls(uid=uid, shown=shown, display_kind=row.display_kind, metadata=encode(message, row), message=message)


# Called with each appended row before the next request can see it: a row is stored before
# anything acts on it.
Sink = Callable[[Mapping[str, Any], RowMeta], None]


def _canonical_calls(row: Mapping[str, Any]) -> Mapping[str, Any]:
    calls = row.get("tool_calls")
    if not calls:
        return row
    sent = []
    for call in calls:
        function = call.get("function") if isinstance(call, Mapping) else None
        text = function.get("arguments") if isinstance(function, Mapping) else None
        canonical = canonical_arguments(text) if isinstance(text, str) else None
        if isinstance(function, Mapping) and canonical is not None and canonical != text:
            call = {**call, "function": {**function, "arguments": canonical}}
        sent.append(call)
    return {**row, "tool_calls": sent}


# A reply's reasoning as the provider gave it; kept with the row so each wire can send back its part.
_REASONING = ("reasoning", "reasoning_content", "reasoning_details")


class Transcript:
    def __init__(self, system: str, sink: Sink | None = None) -> None:
        self.system = system
        # Appended to the system message of each request, never stored (a personality, the
        # user's own system prompt): changing it changes no stored byte.
        self.overlay = ""
        # Reshapes each request's messages, never the rows (the session's image replay); given each
        # message's typed form beside it.
        self.rewire: Callable[[tuple[Mapping[str, Any], ...], tuple[Message | None, ...]],
                              tuple[Mapping[str, Any], ...]] | None = None
        self._messages: list[dict[str, Any]] = []
        self._uids: list[str] = []        # each row's `messages.message_uid`, minted here when not given
        # Each row as a typed message, in `_messages` order.
        self._typed: list[Message] = []
        self._round: _Round | None = None
        self._sink = sink
        # Leading rows each request leaves out, the rows kept as they are (`bound`).
        self._unsent = 0

    @classmethod
    def restore(cls, system: str, rows: Iterable[Mapping[str, Any]], sink: Sink | None = None,
                uids: Sequence[str | None] = (), typed: Sequence[Message | None] = ()) -> Transcript:
        """A stored conversation, made whole once, here and nowhere else: a round left open (a crash
        or a kill while tools ran) gets "outcome unknown" results where it stood, and a tool row
        answering no open call is dropped. The repair is not stored: the stored rows stay what
        happened, and every load repairs them to the same bytes. *sink* sees only new rows; *uids* are
        the stored rows' message uids, in order (a row kept keeps its uid); *typed* each row's typed
        form as the store's boundary decoded it (`conversation.rows`), else read from the row here."""
        transcript = cls(system)
        for n, row in enumerate(rows):
            role, uid = row.get("role"), (uids[n] if n < len(uids) else None) or uuid.uuid4().hex
            known = typed[n] if n < len(typed) else None
            if role == "tool":
                transcript._restore_result(row, uid, known)
                continue
            if role not in ("user", "assistant"):
                continue
            transcript.close_open("the session was interrupted before the tool returned")
            if role == "assistant":
                transcript._restore_reply(row, uid, known)
            else:
                content = row.get("content") or ""
                transcript._messages.append({"role": "user", "content": content})
                transcript._uids.append(uid)
                transcript._typed.append(known if isinstance(known, UserMessage) else
                                         legacy.decode(content if isinstance(content, str) else ""))
        transcript.close_open("the session was interrupted before the tool returned")
        transcript._sink = sink
        return transcript

    def attach(self, sink: Sink) -> None:
        """Store every row appended from now on through *sink*."""
        self._sink = sink

    def replace(self, system: str, rows: Sequence[Mapping[str, Any]], uids: Sequence[str],
                typed: Sequence[Message]) -> None:
        """Commit a compaction or rewind between requests, keeping the typed rows and their IDs."""
        if self.pending():
            raise IllegalAppend("a compaction cannot run while tool calls are unanswered")
        if len(uids) != len(rows) or len(typed) != len(rows):
            raise IllegalAppend("missing message identity or parts")
        checked = Transcript.restore(system, rows, uids=uids, typed=typed)
        if checked.messages != tuple(rows):
            raise IllegalAppend("the compacted rows are not a valid conversation")
        self.system, self._messages = system, checked._messages
        self._uids, self._typed = checked._uids, checked._typed
        self._unsent = 0

    def bound(self, unsent: int) -> None:
        """Leave the oldest *unsent* rows out of each request until the next `bound` or `replace`; the rows
        themselves (and the store) keep them. `main`'s cut of a history its session hygiene could not shrink."""
        self._unsent = max(0, min(unsent, len(self._messages)))

    def _restore_reply(self, row: Mapping[str, Any], uid: str, known: Message | None) -> None:
        calls = tuple(ToolCall(str(c.get("id") or ""), str((c.get("function") or {}).get("name") or ""),
                               str((c.get("function") or {}).get("arguments") or ""))
                      for c in row.get("tool_calls") or () if isinstance(c, Mapping))
        message: dict[str, Any] = {"role": "assistant", "content": row.get("content") or ""}
        message.update({key: row[key] for key in _REASONING if row.get(key)})
        if calls:
            message["tool_calls"] = [dict(c) for c in row["tool_calls"] if isinstance(c, Mapping)]
            self._round = _Round(calls)
            for call in calls:
                self._round.state[call.id] = CallState.STARTED
        self._messages.append(message)
        self._uids.append(uid)
        self._typed.append(known if isinstance(known, AssistantMessage) else rows.reply_of(message))

    def _restore_result(self, row: Mapping[str, Any], uid: str, known: Message | None) -> None:
        call_id = str(row.get("tool_call_id") or "")
        if self._round is None or self._round.state.get(call_id) is not CallState.STARTED:
            return
        self._round.state[call_id] = CallState.ANSWERED
        message = {"role": "tool", "content": row.get("content") or "", "tool_call_id": call_id}
        name = next((c.name for c in self._round.calls if c.id == call_id), "")
        self._messages.append(message)
        self._uids.append(uid)
        self._typed.append(known if isinstance(known, ToolResult) else rows.result_of(message, name))
        if not self._round.open_ids():
            self._round = None

    @property
    def messages(self) -> tuple[Mapping[str, Any], ...]:
        return tuple(self._messages)

    @property
    def uids(self) -> tuple[str, ...]:
        """Each row's message uid, as stored (`messages.message_uid`)."""
        return tuple(self._uids)

    @property
    def typed(self) -> tuple[Message, ...]:
        """Each row as a typed message (`messages` order)."""
        return tuple(self._typed)

    @property
    def users(self) -> tuple[UserMessage, ...]:
        """The user rows' typed messages, in order."""
        return tuple(m for m in self._typed if isinstance(m, UserMessage))

    def written(self) -> tuple[Mapping[str, Any], ...]:
        """The rows as their writers wrote them: each user row without the recall fenced on for the
        model (`UserMessage.without_recall`), every other row as appended."""
        return tuple({**row, "content": wire.sent(typed.without_recall())} if isinstance(typed, UserMessage) else row
                     for row, typed in zip(self._messages, self._typed, strict=True))

    def wire(self, *, instructions: str = "") -> tuple[Mapping[str, Any], ...]:
        """The request messages: system (with the overlay) first, then every row as appended, its
        call arguments in canonical form (the rows keep the provider's own text, as stored)."""
        system = f"{self.system}\n\n{self.overlay}".strip() if self.overlay else self.system
        if instructions:
            system = f"{system}\n\n{instructions}".strip()
        start = self._unsent
        messages = ({"role": "system", "content": system}, *map(_canonical_calls, self._messages[start:]))
        typed: tuple[Message | None, ...] = (None, *self._typed[start:])
        return _joined_users(self.rewire(messages, typed) if self.rewire is not None else messages, typed)

    def pending(self) -> tuple[str, ...]:
        return self._round.open_ids() if self._round else ()

    def append_user(self, message: UserMessage, *, uid: str | None = None, withheld: str | None = None) -> None:
        """The model is sent `wire.sent(message)`; the store keeps `wire.stored(message)` and the parts."""
        if self.pending():
            raise IllegalAppend("a user message cannot follow unanswered tool calls")
        content = wire.sent(message)
        meta = RowMeta.user(message, uid, content)
        if withheld is not None:
            meta = replace(meta, metadata={**(meta.metadata or {}), "withheld_prompt": withheld})
        self._append({"role": "user", "content": content}, meta, message)

    def append_assistant(self, turn: AssistantTurn, *, uid: str | None = None, shown: str | None = None,
                         display_kind: str | None = None) -> tuple[ToolCall, ...]:
        """Store the reply; its tool calls open a round. Returns the calls to run."""
        if self.pending():
            raise IllegalAppend("an assistant message cannot follow unanswered tool calls")
        if len({call.id for call in turn.tool_calls}) != len(turn.tool_calls):
            raise IllegalAppend("tool call ids must be unique within a reply")
        # As `main` stores a reply: its inline reasoning blocks out of the text (kept as the reasoning when the reply
        # has no reasoning field), surrounding whitespace dropped (`_assistant_content_for_storage`).
        if (text := reply_text(turn.text)) != turn.text:
            turn = replace(turn, text=text, reasoning=turn.reasoning or inline_reasoning(turn.text))
        message: dict[str, Any] = {"role": "assistant", "content": turn.text}
        # As `main` stores a reply: the reasoning text (also as `reasoning_content`, which thinking
        # endpoints refuse a replay without) and the opaque reasoning the provider wants back.
        # Each wire decides what of it the next request carries.
        if turn.reasoning:
            message["reasoning"] = turn.reasoning
            message["reasoning_content"] = turn.reasoning
        if turn.reasoning_details:
            message["reasoning_details"] = [dict(detail) for detail in turn.reasoning_details]
        if turn.tool_calls:
            message["tool_calls"] = [{"id": call.id, "type": "function",
                                      "function": {"name": call.name, "arguments": call.arguments}}
                                     for call in turn.tool_calls]
        # The round opens before the row is stored: if storing fails, the turn's exit still
        # finds the calls open and answers each one.
        self._round = _Round(turn.tool_calls) if turn.tool_calls else None
        parts: list[AssistantPart] = [Said(turn.text)] if turn.text else []
        parts += [Thought(turn.reasoning)] if turn.reasoning else []
        parts += [Call(call.id, call.name, call.arguments) for call in turn.tool_calls]
        reply = AssistantMessage(tuple(parts), turn.finish)
        self._append(message, RowMeta(finish=turn.finish.value if shown is None else None, usage=turn.usage,
                                      uid=uid, reasoning=turn.reasoning or None, shown=shown,
                                      display_kind=display_kind, message=reply), reply)
        return turn.tool_calls

    def append_interrupted(self, visible: str = "", *, uid: MessageUid | None = None) -> None:
        """Keep a stopped stream or close a tool round before the next user speaks.

        After a tool result a strict provider needs an assistant row even if no text
        arrived. Its wire-only placeholder must remain hidden when the chat reopens.
        """
        if self.pending():
            raise IllegalAppend("an interrupt cannot precede outstanding tool results")
        content = visible or PLACEHOLDER
        reply = AssistantMessage((Said(content),))
        meta = RowMeta(finish="interrupted", uid=uid, metadata={"interrupted": True}, message=reply,
                       shown=None if visible else "", display_kind=None if visible else "hidden")
        self._append({"role": "assistant", "content": content}, meta, reply)

    def start(self, call_id: str) -> None:
        self._call_state(call_id, CallState.PENDING)
        assert self._round is not None
        self._round.state[call_id] = CallState.STARTED

    def add_result(self, call_id: str, outcome: ToolOutcome, *, took: float | None = None) -> bool:
        """Answer an open call. False (and nothing appended) when the call is already answered
        or not in the open round: a late result replaces nothing. An outcome with *parts* (the
        caller kept them for a route that takes pictures) goes as that part list; the store keeps
        it as text, each picture a `[screenshot]` line."""
        if self._round is None or self._round.state.get(call_id) in (None, CallState.ANSWERED):
            return False
        call = next(c for c in self._round.calls if c.id == call_id)
        self._round.state[call_id] = CallState.ANSWERED
        # The unknown-tool row puts tool_call_id before content (users' stored sessions and the
        # golden requests have it so); kept so the
        # bytes a provider caches stay identical across the two trees.
        content = wire.tool_sent(outcome.content, outcome.parts)
        if outcome.status is Status.UNKNOWN_TOOL:
            row = {"role": "tool", "tool_call_id": call_id, "content": content}
        else:
            row = {"role": "tool", "content": content, "tool_call_id": call_id}
        result = ToolResult(call_id, call.name, Output(content if isinstance(content, str) else tuple(content)),
                            Ending(outcome.status, outcome.denied_by, took, outcome.stopped), outcome.edits, outcome.program)
        self._append(row, RowMeta(message=result), result)
        if not self._round.open_ids():
            self._round = None
        return True

    def record_only(self, message: Mapping[str, Any], meta: RowMeta) -> None:
        """Store a row without it entering this conversation in memory (a scheduled job's session refusing a typed
        message: nothing ran). A later resume reads it back like any stored row, as `main` replays it."""
        if self._sink is not None:
            self._sink(message, replace(meta, uid=meta.uid or uuid.uuid4().hex))

    def close_failed(self, notice: str) -> None:
        """`main`'s failed-turn boundary (8f0322da5b): a Hermes-authored assistant row closing a turn that ended
        without an answer. It is sent like any reply, so the next message is not joined to the failed one (the model
        would be asked to act on it again) and the model reads that it was not carried out; its `display_kind` tells
        a client it is not the model's answer."""
        reply = AssistantMessage((Said(notice),))
        self._append({"role": "assistant", "content": notice}, RowMeta(display_kind=FAILED_TURN, message=reply), reply)

    def close_open(self, reason: str) -> tuple[tuple[ToolCall, ToolOutcome], ...]:
        """Answer every open call from its own state; idempotent. Returns what each closed call
        was answered with."""
        open_round = self._round
        if open_round is None:
            return ()
        closed: list[tuple[ToolCall, ToolOutcome]] = []
        failure: Exception | None = None
        for call in open_round.calls:
            state = open_round.state[call.id]
            if state is CallState.ANSWERED:
                continue
            status, template = SYNTHETIC[state]
            outcome = ToolOutcome(template.format(name=call.name, reason=reason), status)
            try:
                self.add_result(call.id, outcome)
            except Exception as error:  # the row is in memory; storing it failed. Close the rest first.
                failure = failure or error
            closed.append((call, outcome))
        if failure is not None:
            raise failure
        return tuple(closed)

    def _call_state(self, call_id: str, expected: CallState) -> None:
        if self._round is None or self._round.state.get(call_id) is not expected:
            raise IllegalAppend(f"call {call_id} is not {expected.value} in the open round")

    def _append(self, message: dict[str, Any], meta: RowMeta, typed: Message) -> None:
        if meta.uid is None:
            meta = replace(meta, uid=uuid.uuid4().hex)
        self._messages.append(message)
        self._uids.append(meta.uid or "")
        self._typed.append(typed)
        if self._sink is not None:
            self._sink(message, meta)


def _joined_users(messages: Sequence[Mapping[str, Any]],
                  typed: Sequence[Message | None]) -> tuple[Mapping[str, Any], ...]:
    """As `main` sends them (`session_rules.turns._merge_consecutive_users`): two user rows in a row
    (a turn that ended unanswered, then the next one) go as one, joined by a blank line, when both are
    plain text the user typed; the stored rows stay apart. *typed*: each message's typed form."""
    joined: list[Mapping[str, Any]] = []
    previous_typed: Message | None = None
    for n, message in enumerate(messages):
        previous = joined[-1] if joined else None
        before, now = (previous or {}).get("content"), message.get("content")
        this = typed[n] if n < len(typed) else None
        was_typed = isinstance(previous_typed, UserMessage) and previous_typed.user_typed
        if previous is not None and previous.get("role") == "user" and message.get("role") == "user" \
                and isinstance(before, str) and isinstance(now, str) and was_typed:
            joined[-1] = {**previous, "content": f"{before}\n\n{now}" if before and now else before or now}
            continue
        joined.append(message)
        previous_typed = this
    return tuple(joined)

