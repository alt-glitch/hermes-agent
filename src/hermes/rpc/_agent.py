"""The turn engine: `hermes.agent.Session` driven for the live registry (`_live`).

One `Session` per conversation stays open between turns, so a turn costs no re-assembly; it is
resumed again when the store holds rows it did not write (another process ran a turn) or when the
session's model was changed. The agent's events become the host's calls in the wire's terms
(`_Relay`); an interrupt reaches the agent through the job's cancel hook.

Identity: the wire's message id is the stored `messages.message_uid`. Until the agent takes a uid
for the rows it stores (asked of the `agent` lead, `notes/plans/rpc.md`), `_adopt` writes the uid
the wire announced onto the row the agent just stored, before anyone is told of it.
"""
from __future__ import annotations

import os
import threading
from collections import deque
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING

from hermes.agent import (
    Compacted,
    Event,
    ReasoningDelta,
    Retrying,
    RowStored,
    Session,
    SessionOptions,
    TextDelta,
    ToolFinished,
    ToolStarted,
    UsageReported,
)
from hermes.rpc._live import Ended, Host, Job
from hermes.rpc.events import TurnOutcome
from hermes.rpc.handlers._rows import message_of
from hermes.rpc.types import Message, MessageId, RequestId, SessionId, ToolCallId, Usage
from hermes.tools import Status

if TYPE_CHECKING:
    from hermes.core.home import Home
    from hermes.store.catalog import Catalog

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
    _open: dict[SessionId, _Open] = field(default_factory=dict)
    _lock: threading.Lock = field(default_factory=threading.Lock)

    def run(self, job: Job, host: Host) -> Ended:
        opened, created = self._session(job)
        relay = _Relay(self.catalog, job, host, opened.session, created)

        def stop() -> None:
            opened.session.interrupt(job.cancel.reason or "interrupted")

        with job.cancel.on_cancel(stop):
            result = opened.session.run_turn(job.text, relay)
        host.steers_returned(relay.pushed)
        opened.last = self.catalog.last_message(opened.session.id)
        return Ended(_OUTCOMES.get(result.reason.value, "failed"), result.error or None)

    def close(self) -> None:
        with self._lock:
            opened, self._open = list(self._open.values()), {}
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
            return cached, False
        if cached is not None:
            self._forget(job.session)
        session = Session.resume(self.home, row.tip, environ=self.environ,
                                 options=SessionOptions(source=row.source, platform=self.platform, model=row.model,
                                                        provider=row.provider))
        return self._remember(job.session, _Open(session, choice, self.catalog.last_message(row.tip))), False

    def _new(self, job: Job) -> _Open:
        create = job.create
        choice = create.model if create else None
        options = SessionOptions(source=create.source if create else "desktop", platform=self.platform,
                                 model=choice.model if choice else None, provider=choice.provider if choice else None)
        cwd = Path(create.cwd) if create and create.cwd else self.home.path
        session = Session.open(self.home, environ=self.environ, cwd=cwd, options=options, session_id=job.session)
        return _Open(session, (session.route.model, session.route.provider), 0)

    def _remember(self, key: SessionId, opened: _Open) -> _Open:
        with self._lock:
            self._open[key] = opened
        return opened

    def _forget(self, key: SessionId) -> None:
        with self._lock:
            opened = self._open.pop(key, None)
        if opened is not None:
            opened.session.close()


class _Relay:
    """One turn's agent events told to the host, in order, on the turn's thread.

    The agent stores each row before it reports it, so a client is told of a message only once the
    store holds it. Steers are pushed into the agent when a tool round starts (it delivers them
    after that round's results); the n-th user row after the turn's own is the n-th pushed steer.
    """

    def __init__(self, catalog: Catalog, job: Job, host: Host, session: Session, created: bool) -> None:
        self.catalog, self.job, self.host, self.session, self.created = catalog, job, host, session, created
        self.began = False
        self.streaming: MessageId | None = None      # the assistant message whose deltas are arriving
        self.callers: dict[str, MessageId] = {}       # tool call id -> the assistant message that made it
        self.results: dict[str, MessageId] = {}       # tool call id -> its stored result row
        self.pushed: deque[tuple[RequestId, str]] = deque()

    def __call__(self, event: Event) -> None:
        match event:
            case TextDelta(text):
                self.host.text(self._streaming(), text)
            case ReasoningDelta(text):
                self.host.reasoning(self._streaming(), text)
            case RowStored(row, message_id):
                self._stored(row, message_id)
            case ToolStarted(call):
                caller = self.callers.get(call.id) or self._streaming()
                self.host.tool_started(caller, ToolCallId(call.id), call.name, call.arguments)
                self._push_steer()
            case ToolFinished(call, status, _content):
                result = self.results.get(call.id)
                if result is not None:
                    self.host.tool_finished(ToolCallId(call.id), status is not Status.OK, result)
            case UsageReported(usage):
                self.host.usage(Usage(input_tokens=usage.prompt_tokens, output_tokens=usage.completion_tokens,
                                      cache_read_tokens=usage.cache_read_tokens,
                                      reasoning_tokens=usage.reasoning_tokens, api_calls=1))
            case Retrying(reason, delay, attempt):
                self.streaming = None  # the next attempt streams a new message; the partial is never stored
                self.host.notice("warning", f"The model call failed ({reason}); retry {attempt} in {delay:.0f} s.")
            case Compacted(before, after, rows):
                self.host.notice("info", f"Compacted {rows} older messages (~{before:,} to ~{after:,} tokens).")
            case _:
                pass

    def _streaming(self) -> MessageId:
        if self.streaming is None:
            self.streaming = self.host.message_started()
        return self.streaming

    def _stored(self, row: Mapping[str, object], rowid: int) -> None:
        role = row.get("role")
        if role == "user" and not self.began:
            self.began = True
            self.host.begin(self._message(rowid, self.job.request), self.created)
        elif role == "user" and self.pushed:
            request, _text = self.pushed.popleft()
            self.host.committed(self._message(rowid, request))
            self.host.steer_landed(request)
        elif role == "assistant":
            uid, self.streaming = self._streaming(), None
            message = self._message(rowid, uid)
            self.host.committed(message)
            calls = row.get("tool_calls") or ()
            for call in calls if isinstance(calls, list | tuple) else ():
                self.callers[str(call.get("id"))] = uid
            if calls:
                self.host.phase("tools")
        else:
            message = self._message(rowid, None)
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

    def _message(self, rowid: int, uid: str | None) -> Message:
        """The stored row as the wire shows it, carrying *uid* when the wire announced one."""
        if uid is not None:
            _adopt(self.catalog, rowid, uid)
        stored = self.catalog.message(rowid)
        if stored is None:  # deleted under the turn; still tell the client what was written
            raise LookupError(f"message {rowid} vanished")
        return message_of(stored)


def _adopt(catalog: Catalog, rowid: int, uid: str) -> None:
    """Stopgap until the agent stores rows under a uid it is given (`notes/plans/rpc.md`, item 1)."""
    catalog.db.write(lambda conn: conn.execute("UPDATE messages SET message_uid = ? WHERE id = ?", (uid, rowid)))
