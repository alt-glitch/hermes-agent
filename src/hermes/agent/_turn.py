"""One user turn as an explicit state machine.

`Phase` names where the turn is; each step returns an `Outcome`: `Continue` to the next phase,
`Restart` the same request after a recoverable error, or `End`. Every end, an interrupt and any
exception leave through one exit that closes the open tool calls from their own state
(formal/turn_tool_pairing), so the transcript never holds a call without its result.
"""
from __future__ import annotations

import enum
from collections.abc import Mapping
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, replace

from hermes.agent.events import EndReason, EventSink, Retrying, ToolFinished, ToolStarted, TurnResult, UsageReported
from hermes.agent.transcript import Transcript
from hermes.model import (
    Action,
    AssistantTurn,
    Cancel,
    Cancelled,
    ChatRequest,
    ModelError,
    Route,
    ToolCall,
    canonical_arguments,
    complete,
)
from hermes.tools import ToolContext, ToolOutcome, ToolSurface, normalize, run_tool


class Phase(enum.Enum):
    REQUEST = "request"                # ask the model
    TOOLS = "tools"                    # answer the open round


@dataclass(frozen=True, slots=True)
class Continue:
    phase: Phase


@dataclass(frozen=True, slots=True)
class Restart:
    why: str
    delay: float


Outcome = Continue | Restart | TurnResult


@dataclass(frozen=True, slots=True)
class Limits:
    max_iterations: int | None = None  # model calls per turn; None = unlimited
    max_retries: int = 3               # `agent.api_max_retries`
    max_backoff: float = 30.0


@dataclass(frozen=True, slots=True)
class Turn:
    """Everything one turn reads. The surface and the prompt inside the transcript are pinned by
    the session and never rebuilt here."""

    route: Route
    surface: ToolSurface
    transcript: Transcript
    tools: ToolContext
    environ: Mapping[str, str]
    limits: Limits
    emit: EventSink
    cancel: Cancel


@dataclass(slots=True)
class _State:
    api_calls: int = 0
    retries: int = 0
    truncation_retried: bool = False
    calls: tuple[ToolCall, ...] = ()


def run_turn(turn: Turn, text: str) -> TurnResult:
    turn.transcript.append_user(text)
    state, phase = _State(), Phase.REQUEST
    result: TurnResult | None = None
    try:
        while result is None:
            outcome = _step(turn, state, phase)
            match outcome:
                case Continue(next_phase):
                    phase = next_phase
                case Restart(_, delay):
                    if turn.cancel.wait(delay):
                        result = _interrupted(turn, state)
                case TurnResult():
                    result = outcome
    except (Cancelled, KeyboardInterrupt):
        result = _interrupted(turn, state)
    finally:
        reason = result.reason.value if result else "error"
        for call, outcome in turn.transcript.close_open(reason):
            turn.emit(ToolFinished(call, outcome.status, outcome.content))
    return replace(result, api_calls=state.api_calls)


def _interrupted(turn: Turn, state: _State) -> TurnResult:
    return TurnResult(EndReason.INTERRUPTED, error=turn.cancel.reason or "interrupted", api_calls=state.api_calls)


def _step(turn: Turn, state: _State, phase: Phase) -> Outcome:
    if turn.cancel.is_set:
        return _interrupted(turn, state)
    return _request(turn, state) if phase is Phase.REQUEST else _tools(turn, state)


def _request(turn: Turn, state: _State) -> Outcome:
    limit = turn.limits.max_iterations
    if limit is not None and state.api_calls >= limit:
        return TurnResult(EndReason.BUDGET, error=f"reached the limit of {limit} model calls")
    request = ChatRequest(turn.transcript.wire(), turn.surface.tools)
    try:
        reply = complete(turn.route, request, turn.environ, on_delta=turn.emit, cancel=turn.cancel)
    except ModelError as error:
        classified = error.classified
        if classified.action is Action.RETRY and state.retries < turn.limits.max_retries:
            state.retries += 1
            delay = classified.retry_after if classified.retry_after is not None else 2.0 ** state.retries
            delay = min(delay, turn.limits.max_backoff)
            turn.emit(Retrying(classified.reason.value, delay, state.retries))
            return Restart(classified.reason.value, delay)
        return TurnResult(EndReason.MODEL_ERROR, error=f"{classified.reason.value}: {classified.message}")
    state.api_calls += 1
    state.retries = 0
    if reply.usage is not None:
        turn.emit(UsageReported(reply.usage))
    return _intake(turn, state, reply)


def _intake(turn: Turn, state: _State, reply: AssistantTurn) -> Outcome:
    """A cut-off call is never stored or run: retry the request once, then end the turn."""
    if reply.truncated and not reply.tool_calls:
        if not state.truncation_retried:
            state.truncation_retried = True
            return Restart("truncated tool call", 0.0)
        return TurnResult(EndReason.TRUNCATED, error="the model's tool call was cut off twice")
    # Name repair and the deferred-tool rewrite change what is stored and resent, so they run
    # before the reply enters the transcript, never after.
    calls = tuple(_canonical(normalize(call, turn.surface)) for call in reply.tool_calls)
    state.calls = turn.transcript.append_assistant(replace(reply, tool_calls=calls))
    if state.calls:
        return Continue(Phase.TOOLS)
    return TurnResult(EndReason.ANSWER, text=reply.text)


def _canonical(call: ToolCall) -> ToolCall:
    canonical = canonical_arguments(call.arguments)
    return call if canonical is None or canonical == call.arguments else replace(call, arguments=canonical)


def _tools(turn: Turn, state: _State) -> Outcome:
    calls, transcript = state.calls, turn.transcript
    specs = [turn.surface.lookup(call.name) for call in calls]
    if len(calls) > 1 and all(spec is not None and spec.parallel_safe for spec in specs):
        for call in calls:
            transcript.start(call.id)
            turn.emit(ToolStarted(call))
        with ThreadPoolExecutor(max_workers=min(len(calls), 8)) as pool:
            outcomes = list(pool.map(lambda call: run_tool(call, turn.surface, turn.tools), calls))
        for call, outcome in zip(calls, outcomes, strict=True):
            _answer(turn, call, outcome)
    else:
        for call in calls:
            if turn.cancel.is_set:
                break  # the turn's exit answers the calls that never started
            transcript.start(call.id)
            turn.emit(ToolStarted(call))
            _answer(turn, call, run_tool(call, turn.surface, turn.tools))
    state.calls = ()
    return Continue(Phase.REQUEST)


def _answer(turn: Turn, call: ToolCall, outcome: ToolOutcome) -> None:
    if turn.transcript.add_result(call.id, outcome):
        turn.emit(ToolFinished(call, outcome.status, outcome.content))
