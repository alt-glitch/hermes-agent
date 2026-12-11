"""One `session/prompt`: send the user's message, stream its turn to the editor, answer with a stop reason.

The prompt follows the session's event stream (the same `Streams.follow` a graphical client gets)
before it sends, so no event of its turn can pass unseen. Its turn is the one `turn.started` names
with the prompt's request id; events of other turns (another client typing into the same session)
are left alone. Translation, event by event:

    message.started         a new `messageId`, so each assistant message is its own bubble
    text.delta              agent_message_chunk
    reasoning.delta         agent_thought_chunk
    tool.started            tool_call (kind, title, what the card shows)
    tool.progress           tool_call_update in_progress
    tool.finished           tool_call_update completed / failed, with the stored result
    message.committed       the part of a stored assistant message that was never streamed
    session.updated         session_info_update when the title changed
    prompt.opened           a permission card or a form, answered through `turn.respond`
    turn.finished           calls left open close as failed; the reply is the stop reason

A cancel stops this prompt's own turn only: a queued input is taken back, a running turn is
interrupted, and a turn that has not started yet is interrupted the moment it does.
"""
from __future__ import annotations

import json
import logging
import queue
import threading
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from hermes.rpc import events as ev
from hermes.rpc.transport.codec import decode
from hermes.rpc.acp import questions as _ask, tool_calls
from hermes.rpc.acp.jsonrpc import Peer, PeerClosed, RpcError
from hermes.rpc.methods import Receipt
from hermes.rpc.types import (
    Answer,
    ApprovalPrompt,
    ClarifyPrompt,
    MessageId,
    PromptId,
    ReasoningPart,
    RequestId,
    TextPart,
    ToolCallId,
    ToolResultPart,
    TurnId,
)

log = logging.getLogger("hermes.rpc.acp")

type Json = Any

_TAKEN_BACK = "taken-back"
"""Put in the inbox when the prompt's queued input was taken back before it ran."""


@dataclass(frozen=True, slots=True)
class Ending:
    outcome: ev.TurnOutcome
    error: str | None = None


@dataclass
class _Message:
    acp_id: str
    text: int = 0
    reasoning: int = 0
    """Characters already streamed to the editor, so a stored message adds only what is missing."""


@dataclass(eq=False)
class Turn:
    """The editor's side of one prompt. `deliver` is the stream follower (it must not block)."""

    peer: Peer
    session: str
    """The id the editor holds; every update is addressed to it."""
    request: RequestId
    form: bool
    respond: Callable[[PromptId, Answer], bool]
    interrupt: Callable[[TurnId], None]
    take_back: Callable[[RequestId], bool]
    inbox: queue.SimpleQueue[str] = field(default_factory=queue.SimpleQueue)
    title: str | None = None
    """The title the editor shows; a rename during the turn is passed on."""
    turn: TurnId | None = None
    cancelled: bool = False
    lock: threading.Lock = field(default_factory=threading.Lock)
    _messages: dict[MessageId, _Message] = field(default_factory=dict)
    _calls: dict[ToolCallId, tuple[str, dict[str, Any]]] = field(default_factory=dict)
    _results: dict[ToolCallId, str] = field(default_factory=dict)
    _asking: dict[PromptId, tuple[threading.Event, threading.Thread]] = field(default_factory=dict)

    def deliver(self, text: str) -> None:
        self.inbox.put(text)

    def sent(self, receipt: Receipt) -> None:
        """The send was admitted; a cancel that came first applies now."""
        with self.lock:
            if receipt.turn is not None:
                self.turn = receipt.turn
        if self.cancelled:
            self.cancel()

    def cancel(self) -> None:
        with self.lock:
            self.cancelled = True
            turn = self.turn
        if turn is not None:
            self.interrupt(turn)
        elif self.take_back(self.request):
            self.inbox.put(_TAKEN_BACK)

    def follow(self) -> Ending:
        """Forward this prompt's turn until it ends."""
        try:
            while True:
                item = self.inbox.get()
                if item == _TAKEN_BACK:
                    return Ending("interrupted")
                frame = decode(ev.EventFrame, json.loads(item)["params"])
                ending = self._on(frame.event)
                if ending is not None:
                    return ending
        finally:
            self._stop_asking()

    def _on(self, event: ev.Event) -> Ending | None:
        match event:
            case ev.TurnStarted() if event.request == self.request:
                with self.lock:
                    self.turn, cancelled = event.turn, self.cancelled
                if cancelled:
                    self.interrupt(event.turn)
            case ev.TurnFinished() if event.turn == self.turn:
                for call, (name, _args) in self._calls.items():
                    self._update(tool_calls.abandoned(call, name))
                return Ending(event.outcome, event.error)
            case ev.MessageStarted() if event.turn == self.turn:
                self._messages[event.message] = _Message(_message_id(event.message))
            case ev.TextDelta() | ev.ReasoningDelta() if event.message in self._messages:
                self._chunk(event.message, event.text, thought=isinstance(event, ev.ReasoningDelta))
            case ev.MessageCommitted():
                self._committed(event)
            case ev.ToolStarted() if event.turn == self.turn:
                args = tool_calls.arguments_of(event.arguments)
                self._calls[event.call] = (event.name, args)
                self._update(tool_calls.started(event.call, event.name, args))
            case ev.ToolProgress() if event.call in self._calls:
                self._update(tool_calls.progress(event.call, event.text))
            case ev.ToolFinished() if event.call in self._calls:
                self._finished(event)
            case ev.PromptOpened() if event.prompt.turn == self.turn:
                self._open(event.prompt)
            case ev.PromptClosed() if event.prompt in self._asking:
                self._asking[event.prompt][0].set()
            case ev.SessionUpdated() if event.session.title and event.session.title != self.title:
                self.title = event.session.title
                self._update({"sessionUpdate": "session_info_update", "title": self.title,
                              "updatedAt": datetime.now(UTC).isoformat()})
            case _:
                pass
        return None

    def _chunk(self, message: MessageId, text: str, *, thought: bool) -> None:
        held = self._messages[message]
        if thought:
            held.reasoning += len(text)
        else:
            held.text += len(text)
        self._update({"sessionUpdate": "agent_thought_chunk" if thought else "agent_message_chunk",
                      "content": {"type": "text", "text": text}, "messageId": held.acp_id})

    def _committed(self, event: ev.MessageCommitted) -> None:
        message = event.message
        for part in message.parts:
            if isinstance(part, ToolResultPart) and part.call in self._calls:
                self._results[part.call] = part.content
        held = self._messages.get(message.id)
        if held is None:
            return
        # Text the model sent whole (a provider that does not stream) reaches the editor once, here.
        for part in message.parts:
            if isinstance(part, ReasoningPart) and len(part.text) > held.reasoning:
                self._chunk(message.id, part.text[held.reasoning:], thought=True)
            elif isinstance(part, TextPart) and len(part.text) > held.text:
                self._chunk(message.id, part.text[held.text:], thought=False)

    def _finished(self, event: ev.ToolFinished) -> None:
        name, args = self._calls.pop(event.call)
        result = self._results.pop(event.call, None)
        self._update(tool_calls.finished(event.call, name, result, args, is_error=event.is_error))
        if name == "todo" and (panel := tool_calls.plan(result)) is not None:
            self._update(panel)

    def _open(self, prompt: Any) -> None:
        if isinstance(prompt, ApprovalPrompt):
            questions: tuple[_ask.Question, ...] = (_ask.approval(self.session, prompt),)
        elif isinstance(prompt, ClarifyPrompt):
            questions = _ask.clarify(self.session, prompt, form=self.form)
        else:
            return  # a secret is never asked through the editor; another client may answer it
        settled = threading.Event()
        thread = threading.Thread(target=self._put, args=(prompt.id, questions, settled), name="acp-ask", daemon=True)
        self._asking[prompt.id] = (settled, thread)
        thread.start()

    def _put(self, prompt: PromptId, questions: tuple[_ask.Question, ...], settled: threading.Event) -> None:
        """Ask each dialog in turn; answer once all are answered. One left unanswered leaves the
        prompt open for another client."""
        answers: list[Answer] = []
        for question in questions:
            reply: Json = None
            try:
                reply = self.peer.request(question.method, question.params, abandon=settled)
                answer = question.read(reply)
            except (PeerClosed, RpcError) as error:
                log.info("ACP question %s not answered: %s", prompt, error)
                answer = None
            finally:
                if (closing := _ask.closed_card(question, reply)) is not None:
                    self._update(closing)
            if answer is None:
                return
            answers.append(answer)
        self.respond(prompt, _ask.merged(answers))

    def _stop_asking(self) -> None:
        for settled, _thread in self._asking.values():
            settled.set()
        for _settled, thread in self._asking.values():
            thread.join(timeout=1)

    def _update(self, update: dict[str, Json]) -> None:
        self.peer.notify("session/update", {"sessionId": self.session, "update": update})


def _message_id(message: MessageId) -> str:
    """ACP wants a UUID; a message id is one in hex, so the editor's id stays tied to the stored row."""
    try:
        return str(uuid.UUID(hex=message))
    except ValueError:
        return str(uuid.uuid5(uuid.NAMESPACE_URL, f"hermes:{message}"))
