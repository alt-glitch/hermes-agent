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

Events arrive on the stream's threads and hop onto the event loop, where every update is sent in
order (each awaited), so all of a turn's updates reach the editor before its reply.

A cancel stops this prompt's own turn only: a queued input is taken back, a running turn is
interrupted, and a turn that has not started yet is interrupted the moment it does.
"""

import asyncio
import contextlib
import json
import logging
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from acp import RequestError
from acp.agent.connection import AgentSideConnection
from acp.schema import (
    AgentMessageChunk,
    AgentPlanUpdate,
    AgentThoughtChunk,
    SessionInfoUpdate,
    TextContentBlock,
    ToolCallProgress,
    ToolCallStart,
    UserMessageChunk,
)
from pydantic import ValidationError

from hermes.rpc import events as ev
from hermes.rpc.acp import questions, tool_calls
from hermes.rpc.acp.sessions import EditorSessionId
from hermes.rpc.methods import Receipt
from hermes.rpc.transport.codec import decode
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

type Update = (UserMessageChunk | AgentMessageChunk | AgentThoughtChunk | ToolCallStart | ToolCallProgress
               | AgentPlanUpdate | SessionInfoUpdate)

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
    """The editor's side of one prompt. `deliver` is the stream follower (called on the stream's
    threads; it must not block)."""

    client: AgentSideConnection
    session: EditorSessionId
    """The id the editor holds; every update is addressed to it."""
    request: RequestId
    form: bool
    respond: Callable[[PromptId, Answer], bool]
    interrupt: Callable[[TurnId], None]
    take_back: Callable[[RequestId], bool]
    loop: asyncio.AbstractEventLoop
    title: str | None = None
    """The title the editor shows; a rename during the turn is passed on."""
    turn: TurnId | None = None
    cancelled: bool = False
    inbox: asyncio.Queue[str] = field(default_factory=asyncio.Queue)
    _messages: dict[MessageId, _Message] = field(default_factory=dict)
    _calls: dict[ToolCallId, tuple[str, dict[str, Any]]] = field(default_factory=dict)
    _results: dict[ToolCallId, str] = field(default_factory=dict)
    _asking: dict[PromptId, asyncio.Task[None]] = field(default_factory=dict)

    def deliver(self, text: str) -> None:
        with contextlib.suppress(RuntimeError):  # a closed loop means the editor is gone
            self.loop.call_soon_threadsafe(self.inbox.put_nowait, text)

    async def sent(self, receipt: Receipt) -> None:
        """The send was admitted; a cancel that came first applies now."""
        if receipt.turn is not None:
            self.turn = receipt.turn
        if self.cancelled:
            await self.cancel()

    async def cancel(self) -> None:
        self.cancelled = True
        if self.turn is not None:
            await asyncio.to_thread(self.interrupt, self.turn)
        elif await asyncio.to_thread(self.take_back, self.request):
            self.inbox.put_nowait(_TAKEN_BACK)

    async def follow(self) -> Ending:
        """Forward this prompt's turn until it ends."""
        try:
            while True:
                item = await self.inbox.get()
                if item == _TAKEN_BACK:
                    return Ending("interrupted")
                frame = decode(ev.EventFrame, json.loads(item)["params"])
                ending = await self._on(frame.event)
                if ending is not None:
                    return ending
        finally:
            await self._stop_asking()

    async def _on(self, event: ev.Event) -> Ending | None:
        match event:
            case ev.TurnStarted() if event.request == self.request:
                self.turn = event.turn
                if self.cancelled:
                    await asyncio.to_thread(self.interrupt, event.turn)
            case ev.TurnFinished() if event.turn == self.turn:
                for call, (name, _args) in self._calls.items():
                    await self._update(tool_calls.abandoned(call, name))
                return Ending(event.outcome, event.error)
            case ev.MessageStarted() if event.turn == self.turn:
                self._messages[event.message] = _Message(_message_id(event.message))
            case ev.TextDelta() | ev.ReasoningDelta() if event.message in self._messages:
                await self._chunk(event.message, event.text, thought=isinstance(event, ev.ReasoningDelta))
            case ev.MessageCommitted():
                await self._committed(event)
            case ev.ToolStarted() if event.turn == self.turn:
                args = tool_calls.arguments_of(event.arguments)
                self._calls[event.call] = (event.name, args)
                await self._update(tool_calls.started(event.call, event.name, args))
            case ev.ToolProgress() if event.call in self._calls:
                await self._update(tool_calls.progress(event.call, event.text))
            case ev.ToolFinished() if event.call in self._calls:
                await self._finished(event)
            case ev.PromptOpened() if event.prompt.turn == self.turn:
                self._open(event.prompt)
            case ev.PromptClosed() if event.prompt in self._asking:
                self._asking[event.prompt].cancel()
            case ev.SessionUpdated() if event.session.title and event.session.title != self.title:
                self.title = event.session.title
                await self._update(SessionInfoUpdate(session_update="session_info_update", title=self.title,
                                                     updated_at=datetime.now(UTC).isoformat()))
            case _:
                pass
        return None

    async def _chunk(self, message: MessageId, text: str, *, thought: bool) -> None:
        held = self._messages[message]
        content = TextContentBlock(type="text", text=text)
        if thought:
            held.reasoning += len(text)
            await self._update(AgentThoughtChunk(session_update="agent_thought_chunk", content=content,
                                                 message_id=held.acp_id))
        else:
            held.text += len(text)
            await self._update(AgentMessageChunk(session_update="agent_message_chunk", content=content,
                                                 message_id=held.acp_id))

    async def _committed(self, event: ev.MessageCommitted) -> None:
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
                await self._chunk(message.id, part.text[held.reasoning:], thought=True)
            elif isinstance(part, TextPart) and len(part.text) > held.text:
                await self._chunk(message.id, part.text[held.text:], thought=False)

    async def _finished(self, event: ev.ToolFinished) -> None:
        name, args = self._calls.pop(event.call)
        result = self._results.pop(event.call, None)
        await self._update(tool_calls.finished(event.call, name, result, args, is_error=event.is_error))
        if name == "todo" and (panel := tool_calls.plan(result)) is not None:
            await self._update(panel)

    def _open(self, prompt: Any) -> None:
        if isinstance(prompt, ApprovalPrompt):
            asked: tuple[questions.Question, ...] = (questions.approval(prompt),)
        elif isinstance(prompt, ClarifyPrompt):
            asked = questions.clarify(self.session, prompt, form=self.form)
        else:
            return  # a secret is never asked through the editor; another client may answer it
        self._asking[prompt.id] = self.loop.create_task(self._put(prompt.id, asked), name="acp-ask")

    async def _put(self, prompt: PromptId, asked: tuple[questions.Question, ...]) -> None:
        """Ask each dialog in turn; answer once all are answered. One left unanswered (dismissed,
        the editor gone, or settled by another client, which cancels this task) leaves the prompt
        open for another client."""
        answers: list[Answer] = []
        for question in asked:
            answer = await self._put_one(prompt, question)
            if answer is None:
                return
            answers.append(answer)
        await asyncio.to_thread(self.respond, prompt, questions.merged(answers))

    async def _put_one(self, prompt: PromptId, question: questions.Question) -> Answer | None:
        match question:
            case questions.Form():
                try:
                    # Outside the SDK's schema at this version: its connection sends the raw request.
                    return question.read(await self.client._conn.send_request(questions.ELICITATION, question.params))
                except (RequestError, ConnectionError) as error:
                    log.info("ACP question %s not answered: %s", prompt, error)
                    return None
            case questions.Card():
                allowed = False
                try:
                    reply = await self.client.request_permission(options=list(question.options),
                                                                 session_id=self.session, tool_call=question.tool_call)
                    allowed = questions.allowed(question, reply)
                    return question.read(reply)
                except (RequestError, ConnectionError, ValidationError) as error:
                    log.info("ACP question %s not answered: %s", prompt, error)
                    return None
                finally:
                    await asyncio.shield(self._update(questions.closed_card(question, allowed=allowed)))

    async def _stop_asking(self) -> None:
        for task in self._asking.values():
            task.cancel()
        await asyncio.gather(*self._asking.values(), return_exceptions=True)

    async def _update(self, update: Update) -> None:
        await self.client.session_update(session_id=self.session, update=update)


def _message_id(message: MessageId) -> str:
    """ACP wants a UUID; a message id is one in hex, so the editor's id stays tied to the stored row."""
    try:
        return str(uuid.UUID(hex=message))
    except ValueError:
        return str(uuid.uuid5(uuid.NAMESPACE_URL, f"hermes:{message}"))
