"""The turn engine: `hermes.agent.Session` driven for the live registry (`_live`).

One `Session` per conversation stays open between turns, so a turn costs no re-assembly; it is
resumed again when the store holds rows it did not write (another process ran a turn) or when the
session's model was changed. At most `KEEP_OPEN` idle ones are kept (each holds a `state.db`
connection), the least recently used closed first. The agent's events become the host's calls in the wire's terms
(`_Relay`); an interrupt reaches the agent through the job's cancel hook.

Identity: the wire's message id is the stored `messages.message_uid`. The user row is stored under
the request id (`run_turn(uid=)`), a reply under the uid its `MessageStarted` announced. A steer's
row is the one the agent does not yet take a uid for (asked of the `agent` lead, `notes/plans/rpc.md`):
`_adopt` writes the steer's request id onto it before anyone is told of it.

Questions: the agent hands each one to the host as an `OpenQuestion` handle (`QuestionOpened`); it
becomes a `prompt.opened`, and `turn.respond` answers the handle. The session's `ask` callable is a
no-op, because the event carries everything and an answer comes later from another thread.
"""
from __future__ import annotations

import os
import threading
from collections import OrderedDict, deque
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING

from hermes.agent import (
    Approval,
    ApprovalReply,
    Clarify,
    ClarifyReply,
    Compacted,
    Event,
    MessageStarted,
    NoReply,
    OpenQuestion,
    Outcome,
    QuestionClosed,
    QuestionOpened,
    ReasoningDelta,
    Reply,
    Retrying,
    RowStored,
    Secret,
    SecretReply,
    Session,
    SessionOptions,
    TextDelta,
    ToolFinished,
    ToolProgress,
    ToolStarted,
    UsageReported,
)
from hermes.rpc._live import Ended, Host, Job
from hermes.rpc.events import TurnOutcome
from hermes.rpc.handlers._rows import message_of
from hermes.rpc.types import (
    Answer,
    ApprovalAnswer,
    ApprovalPrompt,
    ClarifyAnswer,
    ClarifyPrompt,
    ClarifyQuestion,
    Message,
    MessageId,
    Prompt,
    PromptId,
    RequestId,
    SecretAnswer,
    SecretPrompt,
    SessionId,
    ToolCallId,
    TurnId,
    Usage,
)
from hermes.tools import Status

if TYPE_CHECKING:
    from hermes.core.home import Home
    from hermes.store.catalog import Catalog

KEEP_OPEN = 8
_OUTCOMES: dict[str, TurnOutcome] = {"answer": "answered", "model_error": "failed", "budget": "budget",
                                     "truncated": "truncated", "interrupted": "interrupted"}


@dataclass
class _Open:
    session: Session
    choice: tuple[str | None, str | None]      # the (model, provider) it was opened with
    last: int                                  # the newest messages.id when it last ran


@dataclass
class AgentEngine:
    home: Home
    catalog: Catalog
    environ: Mapping[str, str] = field(default_factory=lambda: dict(os.environ))
    platform: str = "cli"
    platform_of: Callable[[str], str | None] = lambda _source: None
    """The platform a session of this source runs as (a messaging host maps `telegram` to itself);
    None: this server's own platform."""
    _open: OrderedDict[SessionId, _Open] = field(default_factory=OrderedDict)
    _running: set[SessionId] = field(default_factory=set)
    _lock: threading.Lock = field(default_factory=threading.Lock)

    def run(self, job: Job, host: Host) -> Ended:
        with self._lock:
            self._running.add(job.session)
        try:
            opened, created = self._session(job)
            relay = _Relay(self.catalog, job, host, opened.session, created)

            def stop() -> None:
                opened.session.interrupt(job.cancel.reason or "interrupted")

            # `Session.redirect` is asked of the agent lead (plans/agent.md, "Asked by gateway"); a
            # session without it is interrupted and the message runs next, as before.
            redirect = getattr(opened.session, "redirect", None)
            job.redirect.set((lambda text, uid: redirect(text, uid=uid)) if redirect is not None else None)
            try:
                with job.cancel.on_cancel(stop):
                    result = opened.session.run_turn(job.text, relay, uid=job.request)
            finally:
                job.redirect.set(None)
            host.steers_returned(relay.pushed)
            opened.last = self.catalog.last_message(opened.session.id)
        finally:
            with self._lock:
                self._running.discard(job.session)
            self._evict()
        return Ended(_OUTCOMES.get(result.reason.value, "failed"), result.error or None)

    def close(self) -> None:
        with self._lock:
            opened, self._open = list(self._open.values()), OrderedDict()
        for entry in opened:
            entry.session.close()

    def _session(self, job: Job) -> tuple[_Open, bool]:
        """The conversation's open `Session`, reused while nobody else wrote to it; (it, whether it is
        new). The registry runs one turn per conversation, so no two threads ask for the same one."""
        row = self.catalog.get(job.session)
        with self._lock:
            cached = self._open.get(job.session)
        if row is None:
            if cached is not None:  # deleted since: forget it
                self._forget(job.session)
            return self._remember(job.session, self._new(job)), True
        choice = (row.model, row.provider)
        if cached is not None and cached.choice == choice and cached.last == self.catalog.last_message(row.tip):
            return self._remember(job.session, cached), False
        if cached is not None:
            self._forget(job.session)
        session = Session.resume(self.home, row.tip, environ=self.environ, ask=_ask,
                                 options=SessionOptions(source=row.source, platform=self._platform(row.source),
                                                        model=row.model, provider=row.provider))
        return self._remember(job.session, _Open(session, choice, self.catalog.last_message(row.tip))), False

    def _new(self, job: Job) -> _Open:
        create = job.create
        choice = create.model if create else None
        source = create.source if create else "desktop"
        options = SessionOptions(source=source, platform=self._platform(source),
                                 model=choice.model if choice else None, provider=choice.provider if choice else None)
        cwd = Path(create.cwd) if create and create.cwd else self.home.path
        session = Session.open(self.home, environ=self.environ, cwd=cwd, options=options, session_id=job.session,
                               ask=_ask)
        return _Open(session, (session.route.model, session.route.provider), 0)

    def _platform(self, source: str) -> str:
        return self.platform_of(source) or self.platform

    def _remember(self, key: SessionId, opened: _Open) -> _Open:
        with self._lock:
            self._open[key] = opened
            self._open.move_to_end(key)
        return opened

    def _evict(self) -> None:
        with self._lock:
            idle = [key for key in self._open if key not in self._running]
            closing = [self._open.pop(key) for key in idle[:max(0, len(idle) - KEEP_OPEN)]]
        for opened in closing:
            opened.session.close()

    def _forget(self, key: SessionId) -> None:
        with self._lock:
            opened = self._open.pop(key, None)
        if opened is not None:
            opened.session.close()


class _Relay:
    """One turn's agent events told to the host, in order (the session serializes its sink).

    The agent stores each row before it reports it, so a client is told of a message only once the
    store holds it. Steers are pushed into the agent as each tool call finishes (it delivers them with
    the next request, after the round's results); the n-th user row after the turn's own is the n-th
    pushed steer.
    """

    def __init__(self, catalog: Catalog, job: Job, host: Host, session: Session, created: bool) -> None:
        self.catalog, self.job, self.host, self.session, self.created = catalog, job, host, session, created
        self.began = False
        self.streaming: MessageId | None = None      # the reply being requested and streamed
        self.callers: dict[str, MessageId] = {}       # tool call id -> the assistant message that made it
        self.results: dict[str, MessageId] = {}       # tool call id -> its stored result row
        self.prompts: dict[str, PromptId] = {}        # the agent's question id -> the wire's prompt id
        self.pushed: deque[tuple[RequestId, str]] = deque()

    def __call__(self, event: Event) -> None:
        match event:
            case MessageStarted(uid):
                self.streaming = MessageId(uid)
                self.host.message_started(self.streaming)
                self.host.phase("requesting")
            case TextDelta(text) if self.streaming is not None:
                self.host.text(self.streaming, text)
            case ReasoningDelta(text) if self.streaming is not None:
                self.host.reasoning(self.streaming, text)
            case RowStored(row, message_id, uid):
                self._stored(row, message_id, uid)
            case ToolStarted(call):
                caller = self.callers.get(call.id) or self.streaming or MessageId("")
                self.host.tool_started(caller, ToolCallId(call.id), call.name, call.arguments)
            case ToolProgress(call, text):
                self.host.tool_progress(ToolCallId(call.id), text)
            case ToolFinished(call, status, _content):
                result = self.results.get(call.id)
                if result is not None:
                    self.host.tool_finished(ToolCallId(call.id), status is not Status.OK, result)
                self._push_steer()
            case QuestionOpened(question):
                self._ask(question)
            case QuestionClosed(question_id, _outcome):
                prompt = self.prompts.pop(question_id, None)
                if prompt is not None:
                    self.host.close_prompt(prompt)
            case UsageReported(usage):
                self.host.usage(Usage(input_tokens=usage.prompt_tokens, output_tokens=usage.completion_tokens,
                                      cache_read_tokens=usage.cache_read_tokens,
                                      reasoning_tokens=usage.reasoning_tokens, api_calls=1))
            case Retrying(reason, delay, attempt):
                self.host.notice("warning", f"The model call failed ({reason}); retry {attempt} in {delay:.0f} s.")
            case Compacted(before, after, rows):
                self.host.notice("info", f"Compacted {rows} older messages (~{before:,} to ~{after:,} tokens).")
            case _:
                pass

    def _stored(self, row: Mapping[str, object], rowid: int, uid: str) -> None:
        role = row.get("role")
        if role == "user" and not self.began:
            self.began = True
            self.host.begin(self._message(rowid), self.created)
        elif role == "user" and self.pushed:
            request, _text = self.pushed.popleft()
            _adopt(self.catalog, rowid, request)
            self.host.committed(self._message(rowid))
            self.host.steer_landed(request)
        elif role == "assistant":
            self.streaming = None
            self.host.committed(self._message(rowid))
            calls = row.get("tool_calls") or ()
            for call in calls if isinstance(calls, list | tuple) else ():
                self.callers[str(call.get("id"))] = MessageId(uid)
            if calls:
                self.host.phase("tools")
        else:
            message = self._message(rowid)
            if role == "tool":
                self.results[str(row.get("tool_call_id"))] = message.id
            self.host.committed(message)

    def _push_steer(self) -> None:
        taken = self.host.take_steer()
        if taken is None:
            return
        if self.session.steer(taken[1]):
            self.pushed.append(taken)
        else:
            self.host.steers_returned([taken])

    def _ask(self, question: OpenQuestion) -> None:
        call = ToolCallId(question.call.id) if question.call is not None else None
        turn = self.job.turn

        def settle(answer: Answer | None) -> bool:
            return question.answer(_reply(answer))

        prompt = self.host.open_prompt(lambda pid: _prompt(pid, turn, call, question), settle)
        if prompt is None:
            question.answer(NoReply(Outcome.CANCELLED, "the turn is stopping"))
        else:
            self.prompts[question.id] = prompt

    def _message(self, rowid: int) -> Message:
        """The stored row as the wire shows it (the one place a row becomes a `Message`)."""
        stored = self.catalog.message(rowid)
        if stored is None:
            raise LookupError(f"message {rowid} vanished under its turn")
        return message_of(stored)


def _prompt(prompt: PromptId, turn: TurnId, call: ToolCallId | None, question: OpenQuestion) -> Prompt:
    match question.question:
        case Approval(title, detail, choices):
            return ApprovalPrompt(id=prompt, turn=turn, call=call, title=title, detail=detail, choices=choices)
        case Clarify(questions):
            return ClarifyPrompt(id=prompt, turn=turn, call=call, questions=tuple(
                ClarifyQuestion(id=q.id, question=q.question, choices=q.choices, multi_select=q.multi_select)
                for q in questions))
        case Secret(name, description):
            return SecretPrompt(id=prompt, turn=turn, call=call, name=name, description=description)


def _reply(answer: Answer | None) -> Reply:
    match answer:
        case ApprovalAnswer(decision=decision):
            return ApprovalReply(decision)
        case ClarifyAnswer(answers=answers):
            return ClarifyReply(dict(answers))
        case SecretAnswer(value=value):
            return SecretReply(value)
        case None:
            return NoReply(Outcome.CANCELLED, "the question was withdrawn")


def _ask(_question: OpenQuestion) -> None:
    """The session's host callable: the `QuestionOpened` event already put the question to the
    clients, and `turn.respond` answers the handle later."""


def _adopt(catalog: Catalog, rowid: int, uid: str) -> None:
    """Stopgap until `Session.steer` takes the steer row's uid (`notes/plans/rpc.md`)."""
    catalog.db.write(lambda conn: conn.execute("UPDATE messages SET message_uid = ? WHERE id = ?", (uid, rowid)))
