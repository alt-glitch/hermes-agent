"""One user turn as an explicit state machine.

`Phase` names where the turn is; each step returns an `Outcome`: `Continue` to the next phase,
`Restart` the same request after a recoverable error, or `End`. Every `End`, and any exception,
leaves through one scope exit that closes the open tool calls from their own state.
"""
from __future__ import annotations

import enum
import time
from collections.abc import Callable, Mapping
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, replace

from hermes_agent.agent.transcript import Transcript
from hermes_agent.model import client
from hermes_agent.model.errors import Action, ModelError
from hermes_agent.model.wire import chat
from hermes_agent.model.types import AssistantTurn, ChatRequest, Route, Usage
from hermes_agent.tools import dispatch
from hermes_agent.tools.surface import ToolSurface
from hermes_agent.tools.types import ToolCall, ToolContext, ToolOutcome


class Phase(enum.Enum):
    REQUEST = "request"                # ask the model
    TOOLS = "tools"                    # answer the open round


class EndReason(enum.Enum):
    ANSWER = "answer"
    MODEL_ERROR = "model_error"
    BUDGET = "budget"
    TRUNCATED = "truncated"
    INTERRUPTED = "interrupted"


@dataclass(frozen=True, slots=True)
class Continue:
    phase: Phase


@dataclass(frozen=True, slots=True)
class Restart:
    why: str
    delay: float


@dataclass(frozen=True, slots=True)
class End:
    reason: EndReason
    text: str = ""
    error: str = ""


Outcome = Continue | Restart | End


@dataclass(frozen=True, slots=True)
class Limits:
    max_iterations: int | None = None  # model calls per turn; None = unlimited (the old default)
    max_retries: int = 3               # `agent.api_max_retries`
    max_backoff: float = 30.0


@dataclass(slots=True)
class Observer:
    """What a host hears about a turn (CLI, TUI and gateway each attach their own)."""

    on_text: Callable[[str], None] | None = None
    on_usage: Callable[[Usage], None] | None = None


@dataclass(slots=True)
class Conversation:
    """Everything one conversation holds while it runs. The surface and the prompt inside the
    transcript are pinned at start and never rebuilt here."""

    route: Route
    surface: ToolSurface
    transcript: Transcript
    tools: ToolContext
    environ: Mapping[str, str]
    observer: Observer = field(default_factory=Observer)


@dataclass(slots=True)
class TurnState:
    api_calls: int = 0
    retries: int = 0
    truncation_retried: bool = False
    calls: tuple[ToolCall, ...] = ()


def run_turn(conversation: Conversation, text: str, limits: Limits = Limits()) -> End:
    transcript = conversation.transcript
    transcript.append_user(text)
    state, phase = TurnState(), Phase.REQUEST
    end: End | None = None
    try:
        while end is None:
            outcome = _request(conversation, state, limits) if phase is Phase.REQUEST else _tools(conversation, state)
            match outcome:
                case Continue(next_phase):
                    phase = next_phase
                case Restart(_, delay):
                    time.sleep(delay)
                case End():
                    end = outcome
        return end
    except KeyboardInterrupt:
        end = End(EndReason.INTERRUPTED, error="interrupted")
        return end
    finally:
        transcript.close_open(end.reason.value if end else "error")


def _request(conversation: Conversation, state: TurnState, limits: Limits) -> Outcome:
    if limits.max_iterations is not None and state.api_calls >= limits.max_iterations:
        return End(EndReason.BUDGET, error=f"reached the limit of {limits.max_iterations} model calls")
    request = ChatRequest(conversation.transcript.wire(), conversation.surface.tools)
    try:
        turn = client.complete(conversation.route, request, conversation.environ, conversation.observer.on_text)
    except ModelError as error:
        classified = error.classified
        if classified.action is Action.RETRY and state.retries < limits.max_retries:
            state.retries += 1
            delay = classified.retry_after if classified.retry_after is not None else 2.0 ** state.retries
            return Restart(classified.reason.value, min(delay, limits.max_backoff))
        return End(EndReason.MODEL_ERROR, error=f"{classified.reason.value}: {classified.message}")
    state.api_calls += 1
    state.retries = 0
    if turn.usage is not None and conversation.observer.on_usage is not None:
        conversation.observer.on_usage(turn.usage)
    return _intake(conversation, state, turn)


def _intake(conversation: Conversation, state: TurnState, turn: AssistantTurn) -> Outcome:
    """A cut-off call is never stored or run: retry the request once, then end the turn."""
    if turn.truncated and not turn.tool_calls:
        if not state.truncation_retried:
            state.truncation_retried = True
            return Restart("truncated tool call", 0.0)
        return End(EndReason.TRUNCATED, error="the model's tool call was cut off twice")
    # Name repair and the deferred-tool rewrite change what is stored and resent, so they run
    # before the reply enters the transcript, never after.
    surface = conversation.surface
    turn = replace(turn, tool_calls=tuple(_canonical(dispatch.normalize(call, surface)) for call in turn.tool_calls))
    state.calls = conversation.transcript.append_assistant(turn)
    if state.calls:
        return Continue(Phase.TOOLS)
    return End(EndReason.ANSWER, text=turn.text)


def _canonical(call: ToolCall) -> ToolCall:
    canonical = chat.canonical_arguments(call.arguments)
    return call if canonical is None or canonical == call.arguments else replace(call, arguments=canonical)


def _tools(conversation: Conversation, state: TurnState) -> Outcome:
    calls, transcript = state.calls, conversation.transcript
    specs = [conversation.surface.lookup(call.name) for call in calls]
    parallel = len(calls) > 1 and all(spec is not None and spec.parallel_safe for spec in specs)
    if parallel:
        for call in calls:
            transcript.start(call.id)
        with ThreadPoolExecutor(max_workers=min(len(calls), 8)) as pool:
            outcomes = list(pool.map(lambda call: _run(conversation, call), calls))
        for call, outcome in zip(calls, outcomes, strict=True):
            transcript.add_result(call.id, outcome)
    else:
        for call in calls:
            transcript.start(call.id)
            transcript.add_result(call.id, _run(conversation, call))
    state.calls = ()
    return Continue(Phase.REQUEST)


def _run(conversation: Conversation, call: ToolCall) -> ToolOutcome:
    return dispatch.run(call, conversation.surface, conversation.tools)
