"""Event streams: per-stream sequence numbers, the replay log, the live-state projection, fan-out.

One `Stream` per session (and one for the server). `emit` stamps the next seq, folds the event
into the stream's `LiveState`, appends the frame to the replay log and hands it to every
follower, all under the stream's lock (`formal/gateway_session/EventSeqNew.tla`, `ThreadEmits`):
the order followers receive is the seq order, and a frame written to a dead socket is still in
the log above any cursor. `follow` registers a follower under the same lock after queueing what
it missed, so nothing falls between the replay and the live frames.

A follower's `deliver` must not block (it enqueues on its connection).

`LiveState.last_message` is the newest stored message at every seq: a client that joins with a
`reset` holds every stored row up to it (`apps/desktop/src/transcript/order.ts`). A session's
stream starts from the store (`seed`), so a restarted server does not claim an empty transcript.
"""

import json
import threading
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from typing import Protocol

from hermes.rpc import events as ev
from hermes.rpc.transport.codec import encode
from hermes.rpc.types import (
    ClarifyPrompt,
    Epoch,
    LiveMessage,
    LiveState,
    LiveTool,
    LiveTurn,
    MessageId,
    SessionId,
    ToolCallId,
)

LOG_CAPACITY = 4096


class Follower(Protocol):
    def deliver(self, text: str) -> None: ...


@dataclass(slots=True)
class Stream:
    key: SessionId | None
    lock: threading.Lock = field(default_factory=threading.Lock)
    seq: int = 0
    log: deque[tuple[int, str]] = field(default_factory=deque)
    followers: set[Follower] = field(default_factory=set)
    state: LiveState | None = None


type Seed = Callable[[SessionId], LiveState]
"""A session's live state as the store and the server's memory hold it, read when its stream is first made: its
newest stored message and the inputs a dead process lost (`Live.lost_inputs`)."""

type Observer = Callable[[SessionId | None, int, ev.Event], None]
"""Told every event of every stream, typed, in each stream's seq order, under its lock (so it must
not block): how a host in the same process (the messaging gateway) follows sessions."""


class Streams:
    def __init__(self, epoch: Epoch, capacity: int = LOG_CAPACITY, observer: Observer | None = None,
                 seed: Seed = lambda key: LiveState(session=key, turn=None)) -> None:
        self.epoch = epoch
        self.capacity = capacity
        self.observer = observer
        self.seed = seed
        self._streams: dict[SessionId | None, Stream] = {}
        self._lock = threading.Lock()

    def stream(self, key: SessionId | None) -> Stream:
        with self._lock:
            stream = self._streams.get(key)
        if stream is not None:
            return stream
        state = None if key is None else self.seed(key)
        with self._lock:  # the store is read outside the lock; the first one made wins
            return self._streams.setdefault(key, Stream(key, state=state))

    def has(self, key: SessionId | None) -> bool:
        """Whether this server streams *key* (a client followed it, or something was sent on it)."""
        with self._lock:
            return key in self._streams

    def emit_existing(self, key: SessionId | None, event: ev.Event) -> int | None:
        """`emit` on a stream that exists; None (nothing sent, nothing made) for one that does not."""
        with self._lock:
            stream = self._streams.get(key)
        if stream is None:
            return None
        with stream.lock:
            return self._emit_locked(stream, event)

    def emit(self, key: SessionId | None, event: ev.Event) -> int:
        stream = self.stream(key)
        with stream.lock:
            return self._emit_locked(stream, event)

    def emit_with(self, key: SessionId | None, change: Callable[[LiveState | None], ev.Event | None]) -> int | None:
        """Decide the event from the current live state and emit it in one locked step."""
        stream = self.stream(key)
        with stream.lock:
            event = change(stream.state)
            return None if event is None else self._emit_locked(stream, event)

    def _emit_locked(self, stream: Stream, event: ev.Event) -> int:
        stream.seq += 1
        if stream.state is not None:
            stream.state = project(stream.state, event)
        text = self._frame(stream.key, stream.seq, event)
        stream.log.append((stream.seq, text))
        if len(stream.log) > self.capacity:
            stream.log.popleft()
        for follower in tuple(stream.followers):
            follower.deliver(text)
        if self.observer is not None:
            self.observer(stream.key, stream.seq, event)
        return stream.seq

    def follow(self, key: SessionId | None, follower: Follower, epoch: Epoch | None, after: int | None) -> int:
        """Queue to *follower* every frame after (epoch, after), or a reset when the log cannot
        serve that cursor, then add it as a live follower. Returns the head seq."""
        stream = self.stream(key)
        with stream.lock:
            floor = stream.log[0][0] - 1 if stream.log else stream.seq
            replayable = epoch == self.epoch and after is not None and floor <= after <= stream.seq
            if replayable:
                for seq, text in stream.log:
                    if seq > (after or 0):
                        follower.deliver(text)
            else:
                follower.deliver(self._frame(key, stream.seq, ev.Reset(state=stream.state)))
            stream.followers.add(follower)
            return stream.seq

    def unfollow(self, key: SessionId | None, follower: Follower) -> None:
        stream = self.stream(key)
        with stream.lock:
            stream.followers.discard(follower)

    def followed(self, key: SessionId | None) -> bool:
        """Whether any client follows *key*'s stream now."""
        stream = self.stream(key)
        with stream.lock:
            return bool(stream.followers)

    def forget(self, follower: Follower) -> None:
        with self._lock:
            streams = tuple(self._streams.values())
        for stream in streams:
            with stream.lock:
                stream.followers.discard(follower)

    def state(self, key: SessionId) -> LiveState:
        stream = self.stream(key)
        with stream.lock:
            return stream.state or LiveState(session=key, turn=None)

    def _frame(self, key: SessionId | None, seq: int, event: ev.Event) -> str:
        frame = ev.EventFrame(session=key, epoch=self.epoch, seq=seq, event=event)
        return json.dumps({"jsonrpc": "2.0", "method": "event", "params": encode(frame)}, ensure_ascii=False,
                          separators=(",", ":"))


def project(state: LiveState, event: ev.Event) -> LiveState:
    """The live state after *event*: what a `reset` carries, so a client that joins late draws
    the same turn a client that saw every frame draws."""
    turn = state.turn
    match event:
        case ev.TurnStarted():
            started = LiveTurn(id=event.turn, request=event.request, started_at=event.message.created_at,
                               phase="requesting")
            return replace(state, turn=started, queue=tuple(q for q in state.queue if q.request != event.request),
                           last_message=event.message.id)
        case ev.TurnFinished():
            return replace(state, turn=None)
        case ev.TurnPhaseChanged() if turn is not None:
            return replace(state, turn=replace(turn, phase=event.phase))
        case ev.TurnStopping() if turn is not None:
            return replace(state, turn=replace(turn, stopping=True))
        case ev.MessageStarted() if turn is not None:
            return replace(state, turn=replace(turn, messages=(*turn.messages, LiveMessage(id=event.message))))
        case ev.TextDelta() | ev.ReasoningDelta() if turn is not None:
            return replace(state, turn=_on_message(turn, event.message, lambda m: _delta(m, event)))
        case ev.ToolStarted() if turn is not None:
            tool = LiveTool(call=event.call, message=event.message, name=event.name, arguments=event.arguments,
                            status="running", preview=event.preview, labels=event.labels,
                            started_at=event.started_at)
            return replace(state, turn=replace(turn, tools=(*turn.tools, tool)))
        case ev.ToolProgress() | ev.ToolFinished() if turn is not None:
            return replace(state, turn=_on_tool(turn, event.call, event))
        case ev.MessageCommitted():
            kept = turn if turn is None else replace(
                turn, messages=tuple(m for m in turn.messages if m.id != event.message.id))
            return replace(state, turn=kept, last_message=event.message.id)
        case ev.PromptOpened():
            return replace(state, prompts=(*state.prompts, event.prompt))
        case ev.PromptProgress():
            return replace(state, prompts=tuple(
                replace(p, locked={**p.locked, event.question: event.answer})
                if isinstance(p, ClarifyPrompt) and p.id == event.prompt else p for p in state.prompts))
        case ev.PromptClosed():
            return replace(state, prompts=tuple(p for p in state.prompts if p.id != event.prompt))
        case ev.QueueChanged():
            return replace(state, queue=event.queue, held=event.held, lost=event.lost)
        case ev.HistoryRewound():
            return replace(state, last_message=event.last_message)
        case _:
            return state


def _on_message(turn: LiveTurn, message: MessageId, change: Callable[[LiveMessage], LiveMessage]) -> LiveTurn:
    return replace(turn, messages=tuple(change(m) if m.id == message else m for m in turn.messages))


def _delta(message: LiveMessage, event: ev.TextDelta | ev.ReasoningDelta) -> LiveMessage:
    """Write the delta at its offset: a replayed delta changes nothing."""
    current = message.text if isinstance(event, ev.TextDelta) else message.reasoning
    if event.offset > len(current):
        return message
    merged = current[:event.offset] + event.text + current[event.offset + len(event.text):]
    return replace(message, text=merged) if isinstance(event, ev.TextDelta) else replace(message, reasoning=merged)


def _on_tool(turn: LiveTurn, call: ToolCallId, event: ev.ToolProgress | ev.ToolFinished) -> LiveTurn:
    def change(tool: LiveTool) -> LiveTool:
        if tool.call != call:
            return tool
        if isinstance(event, ev.ToolProgress):
            return replace(tool, progress=event.text)
        return replace(tool, status="error" if event.is_error else "done", end=event.end)

    return replace(turn, tools=tuple(change(tool) for tool in turn.tools))
