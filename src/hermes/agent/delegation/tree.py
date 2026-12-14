"""One delegate_task call's children as the value every surface draws (`hermes.core.delegation.Delegation`).

`Delegations.spawn` makes a `Tree` for the call and tells it when each child starts, what tool it runs, and how it
ended (its result entry); the tree publishes the whole value to the conversation's tool state each time
(`ConversationState.observe_delegation`, set by the host that shows the conversation, and `.delegations`, the
newest value of each, which `delegations.list` reads). A child's own calls are relayed to its parent's state, so
the conversation a person watches holds every level of the tree. Nothing here decides how a child ends: the entry
does.
"""

import threading
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from functools import partial
from typing import Any

from hermes.agent.events import Event, ToolFinished, ToolStarted, UsageReported
from hermes.core.delegation import (
    Child,
    ChildQueued,
    ChildRunning,
    ChildState,
    ChildTokens,
    Delegation,
    Mode,
    StopBy,
    finished,
)
from hermes.core.ids import InvalidId, ToolCallId, stored_session_id, tool_call_id
from hermes.core.redact import Mode as RedactionMode
from hermes.core.redact import Redactor
from hermes.core.units import epoch_seconds
from hermes.model import Usage
from hermes.tools.registry.types import ConversationState


class Tree:
    def __init__(self, delegation_id: str, parent: str, mode: Mode, children: Sequence[Child],
                 state: ConversationState | None, call: str = "") -> None:
        self._lock = threading.RLock()
        self._state = state
        self._value = Delegation(id=delegation_id, parent=stored_session_id(parent), mode=mode,
                                 started_at=epoch_seconds(time.time()), children=tuple(children),
                                 call=_made_by(call))
        self._publish()

    @property
    def value(self) -> Delegation:
        return self._value

    def started(self, index: int) -> None:
        self._set(index, lambda _: ChildRunning(since=epoch_seconds(time.time())))

    def observe(self, index: int) -> Callable[[Event], None]:
        """The child's events as its activity (the tool it runs now) and its tokens (each model call's usage): a
        change publishes; deltas do not."""
        def on_event(event: Event) -> None:
            match event:
                case ToolStarted(call):
                    self._set(index, lambda s: replace(s, activity=call.name, tools=s.tools + 1)
                              if isinstance(s, ChildRunning) else s)
                case ToolFinished():
                    self._set(index, lambda s: replace(s, activity=None) if isinstance(s, ChildRunning) else s)
                case UsageReported(usage):
                    self._change(index, lambda c: replace(c, tokens=_added(c.tokens, usage)))
        return on_event

    def finished(self, index: int, entry: Mapping[str, Any], by: StopBy | None = None) -> None:
        """The child's end from its result entry; *by*: who stopped it, for an interrupted one."""
        def end(state: ChildState) -> ChildState:
            since = state.since if isinstance(state, ChildRunning) else time.time()
            now = time.time()
            duration = entry.get("duration_seconds")
            took = float(duration) if isinstance(duration, int | float) and duration else round(now - since, 2)
            return finished(entry.get("status"), _display(entry.get("summary")), _display(entry.get("error")),
                            epoch_seconds(now), max(0.0, took), by)
        self._set(index, end)

    def _set(self, index: int, change: Callable[[Any], ChildState]) -> None:
        """Move a child's state; a finished child stays as it ended."""
        def move(child: Child) -> Child:
            if not isinstance(child.state, ChildQueued | ChildRunning):
                return child
            return replace(child, state=change(child.state))
        self._change(index, move)

    def _change(self, index: int, change: Callable[[Child], Child]) -> None:
        with self._lock:
            children = list(self._value.children)
            for at, child in enumerate(children):
                if child.index == index:
                    after = change(child)
                    if after == child:
                        return
                    children[at] = after
            self._value = replace(self._value, children=tuple(children))
            self._publish()

    def _publish(self) -> None:
        if self._state is not None:
            publish(self._state, self._value)


def publish(state: ConversationState, value: Delegation) -> None:
    """*value* kept as the newest of its id in *state* and told to whoever watches it."""
    state.delegations[value.id] = value
    if (observe := state.observe_delegation) is not None:
        observe(value)


def relay(child: ConversationState, parent: ConversationState) -> None:
    """A child's own delegations shown where its parent's are, so the conversation a person watches gets its
    grandchildren's trees (and theirs, a level per relay): each tree's `parent` is the child that delegated."""
    child.observe_delegation = partial(publish, parent)


def _added(tokens: ChildTokens, usage: Usage) -> ChildTokens:
    return ChildTokens(input=tokens.input + usage.prompt_tokens, output=tokens.output + usage.completion_tokens,
                       cache_read=tokens.cache_read + usage.cache_read_tokens,
                       reasoning=tokens.reasoning + usage.reasoning_tokens, calls=tokens.calls + 1)


def _made_by(call: str) -> ToolCallId | None:
    """The call's id as the value keeps it; None outside a call or for an id it cannot carry (the tree is then
    drawn without its call)."""
    try:
        return tool_call_id(call) if call else None
    except InvalidId:
        return None


def _display(value: object) -> str | None:
    return str(Redactor().redact(value, RedactionMode(force=True))) if isinstance(value, str) else None


def queued(index: int, goal: str, subagent: str, session: str | None, model: str | None) -> Child:
    return Child(index=index, goal=_display(goal) or "", subagent=subagent,
                 session=None if session is None else stored_session_id(session),
                 model=model, state=ChildQueued())
