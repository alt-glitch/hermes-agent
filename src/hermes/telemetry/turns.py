"""The conversation observer: turns, model calls, tokens and the closed session, from the events a
turn already emits.

`Conversation.open(home, environ, options)` belongs to one `Session`. `watch(sink, route)` wraps the
turn's event sink when collection is on (the answer is read once per turn) and passes every event
through unchanged:

- turn start: `hermes.task_run.started` and, at most once a day, `hermes.client.active`;
- each model call: `hermes.model_route.count` (a `UsageReported` is a call that succeeded, a
  `Retrying` one that failed and will be tried again, a turn's final failure the last one) with the
  time to its first streamed piece, and `hermes.model_tokens.sum` for each token type it used;
- `TurnEnded`: `hermes.task_run.finished` and `hermes.task_run.duration`, then the daily ship;
- `close`: `hermes.session.count` for a conversation that ran a turn.

Where it ran (`execution_surface`, `entrypoint`, `platform`) comes from the session's options, as
`main` derives it from the session's platform. Hermes-internal skill reviews are not counted.
"""

import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

from hermes.agent.events import (
    EndReason,
    Event,
    MessageStarted,
    Retrying,
    ToolFinished,
    TurnEnded,
    TurnResult,
    UsageReported,
)
from hermes.core.owner import Background
from hermes.core.units import millis, seconds
from hermes.model import Classified, ReasoningDelta, TextDelta, Usage
from hermes.telemetry import contract as c
from hermes.telemetry import names
from hermes.telemetry.record import Telemetry
from hermes.tools import Status

EXIT_FAILURES = (
    ("empty_response", c.TaskFailure.EMPTY_RESPONSE), ("all_retries_exhausted", c.TaskFailure.EMPTY_RESPONSE),
    ("context_compression", c.TaskFailure.CONTEXT_COMPRESSION), ("compaction_", c.TaskFailure.CONTEXT_COMPRESSION),
    ("local_processing_error", c.TaskFailure.LOCAL_ERROR), ("repeated_outer_errors", c.TaskFailure.REPEATED_ERRORS),
    ("error_near_max_iterations", c.TaskFailure.REPEATED_ERRORS), ("session_persistence", c.TaskFailure.PERSISTENCE),
)


class Options(Protocol):
    """What the observer reads of `hermes.agent.SessionOptions`."""

    @property
    def platform(self) -> str: ...

    @property
    def oneshot(self) -> bool: ...

    @property
    def child(self) -> object | None: ...

    @property
    def cron(self) -> tuple[str, str] | None: ...

    @property
    def chat(self) -> object | None: ...

    @property
    def curator(self) -> object | None: ...


class Route(Protocol):
    @property
    def provider(self) -> str: ...

    @property
    def model(self) -> str: ...


@dataclass(frozen=True, slots=True)
class Where:
    """Where a conversation runs, in the contract's words."""

    surface: c.Surface
    entrypoint: c.Entrypoint
    platform: str

    @classmethod
    def of(cls, options: Options) -> Where:
        surface = names.surface(options.platform, chat=options.chat is not None)
        if options.cron is not None:
            surface = c.Surface.SCHEDULED_TASK
        if options.child is not None:
            entrypoint = c.Entrypoint.DELEGATED
        elif surface is c.Surface.SCHEDULED_TASK:
            entrypoint = c.Entrypoint.SCHEDULED_TASK
        elif options.oneshot:
            entrypoint = c.Entrypoint.ONE_SHOT
        elif surface is c.Surface.GATEWAY:
            entrypoint = c.Entrypoint.GATEWAY_MESSAGE
        elif surface in (c.Surface.CLI, c.Surface.TUI, c.Surface.DESKTOP, c.Surface.ACP):
            entrypoint = c.Entrypoint.INTERACTIVE
        elif surface in (c.Surface.API, c.Surface.BATCH, c.Surface.PYTHON, c.Surface.UNKNOWN):
            entrypoint = c.Entrypoint(surface.value)
        else:
            entrypoint = c.Entrypoint.OTHER
        platform = names.gateway_platform(options.platform) if surface is c.Surface.GATEWAY else "none"
        return cls(surface, entrypoint, platform)


@dataclass(frozen=True, slots=True)
class Ending:
    """How a turn ended, in the contract's words."""

    outcome: c.TaskOutcome
    end_reason: c.EndReason
    termination: c.Termination
    failure_class: str

    @classmethod
    def of(cls, result: TurnResult) -> Ending:
        match result.reason:
            case EndReason.INTERRUPTED:
                return cls(c.TaskOutcome.CANCELLED, c.EndReason.USER_CANCELLED, c.Termination.USER_CANCELLED, "none")
            case EndReason.ANSWER:
                return cls(c.TaskOutcome.SUCCESS, c.EndReason.COMPLETED, c.Termination.NONE, "none")
            case EndReason.BUDGET:
                return cls(c.TaskOutcome.FAILED, c.EndReason.ITERATION_LIMIT, c.Termination.SYSTEM_ABORTED,
                           failure_class(result.exit_reason, None))
            case EndReason.MODEL_ERROR | EndReason.TRUNCATED:
                return cls(c.TaskOutcome.FAILED, c.EndReason.FAILED, c.Termination.NONE,
                           failure_class(result.exit_reason, result.failure))


def error_class(failure: Classified | None) -> c.ErrorClass:
    if failure is None:
        return c.ErrorClass.UNKNOWN
    try:
        return c.ErrorClass(failure.reason.value)
    except ValueError:
        return c.ErrorClass.UNKNOWN


def failure_class(exit_reason: str, failure: Classified | None) -> str:
    """A failed turn's class: the model error when there was one, else from the exit reason."""
    if failure is not None and (found := error_class(failure)) not in (c.ErrorClass.NONE, c.ErrorClass.UNKNOWN):
        return found.value
    text = exit_reason.strip().lower()
    return next((label.value for prefix, label in EXIT_FAILURES if text.startswith(prefix)), c.TaskFailure.OTHER.value)


@dataclass
class _Tally:
    """One conversation's totals, for `hermes.session.count`."""

    turns: int = 0
    failed: int = 0
    calls: int = 0
    replies: int = 0
    tools: int = 0
    first: float = 0.0
    last: float = 0.0
    outcome: c.TaskOutcome = c.TaskOutcome.UNKNOWN


@dataclass
class _Turn:
    started: float
    retries: int = 0
    request_at: float | None = None
    first_piece: float | None = None


@dataclass
class Conversation:
    """The observer of one session (`Session` holds it and closes it)."""

    telemetry: Telemetry
    where: Where
    counted: bool
    owner: Background = field(default_factory=lambda: Background("shared-metrics"))
    tally: _Tally = field(default_factory=_Tally)
    clock: Callable[[], float] = time.monotonic

    @classmethod
    def open(cls, home: Path, environ: Mapping[str, str], options: Options) -> Conversation:
        return cls(Telemetry(home, environ), Where.of(options), counted=options.curator is None)

    @property
    def summarized(self) -> bool:
        """Whether closing counts the conversation: a top-level one a person kept open (`main` closes no
        one-shot and counts no delegated child)."""
        return self.where.entrypoint not in (c.Entrypoint.ONE_SHOT, c.Entrypoint.DELEGATED)

    def watch(self, sink: Callable[[Event], None], route: Callable[[], Route]) -> Callable[[Event], None]:
        """*sink*, observed for this turn when collection is on."""
        if not self.counted or not self.telemetry.enabled():
            return sink
        turn = _Turn(self.clock())
        self.telemetry.active()
        self.telemetry.count(c.TaskStarted(self.where.entrypoint, self.where.surface, self.where.platform))

        def observed(event: Event) -> None:
            self._hear(turn, event, route)
            sink(event)

        return observed

    def _hear(self, turn: _Turn, event: object, route: Callable[[], Route]) -> None:
        match event:
            case MessageStarted():
                turn.request_at, turn.first_piece = self.clock(), None
            case TextDelta() | ReasoningDelta() if turn.first_piece is None:
                turn.first_piece = self.clock()
            case UsageReported(usage=usage):
                self._call(turn, route(), c.CallOutcome.SUCCESS, c.ErrorClass.NONE, usage)
            case Retrying(reason=reason):
                turn.retries += 1
                self._call(turn, route(), c.CallOutcome.FAILED, _reason(reason), None)
            case ToolFinished(call=call, status=status):
                self.tally.tools += 1
                if status is Status.OK:   # `main` reads these off its tool-usage rows
                    self.telemetry.milestones(c.Milestone.FIRST_TOOL_SUCCESS, *(
                        (c.Milestone.FIRST_DELEGATION,) if call.name == "delegate_task" else ()))
            case TurnEnded(result=result):
                self._ended(turn, result, route())
            case _:
                pass

    def _call(self, turn: _Turn, route: Route, outcome: c.CallOutcome, error: c.ErrorClass,
              usage: Usage | None) -> None:
        provider = names.provider(route.provider)
        model = names.model(route.model, provider)
        if turn.request_at is None or turn.first_piece is None:
            # A turn that shows nothing (a one-shot) streams without telling the host: unknown, not "not streamed".
            ttft = c.Ttft.UNKNOWN
        else:
            ttft = c.ttft_bucket(seconds(max(0.0, turn.first_piece - turn.request_at)))
        self.tally.calls += 1
        counters: list[c.Counter] = [c.ModelRoute(c.CallRole.PRIMARY, error, model, outcome, provider, ttft)]
        amounts: dict[int, int] = {}
        if usage is not None:
            self.tally.replies += 1
            for token_type, amount in _tokens(usage):
                amounts[len(counters)] = amount
                counters.append(c.ModelTokens("none", c.CallRole.PRIMARY, model, provider, token_type))
        self.telemetry.count(*counters, amounts=amounts)
        turn.request_at = turn.first_piece = None

    def _ended(self, turn: _Turn, result: TurnResult, route: Route) -> None:
        ending = Ending.of(result)
        if result.reason is EndReason.MODEL_ERROR:
            self._call(turn, route, c.CallOutcome.FAILED, error_class(result.failure), None)
        now = self.clock()
        self.telemetry.count(
            c.TaskFinished(ending.end_reason, self.where.entrypoint, self.where.surface, ending.failure_class,
                           ending.outcome, self.where.platform, ending.termination),
            c.TaskDuration(c.duration_bucket(millis((now - turn.started) * 1000)), self.where.surface, ending.outcome,
                           c.count_bucket(turn.retries)))
        tally = self.tally
        tally.first = tally.first if tally.turns else turn.started
        tally.turns += 1
        tally.failed += ending.outcome is c.TaskOutcome.FAILED
        tally.last, tally.outcome = now, ending.outcome
        self.telemetry.ship(self.owner)

    def close(self) -> None:
        """Count the conversation (when it ran a turn while collecting) and stop any send pass."""
        tally = self.tally
        if tally.turns and self.counted and self.summarized and self.telemetry.enabled():
            self.telemetry.count(c.SessionCount(
                c.session_duration_bucket(millis((tally.last - tally.first) * 1000)), self.where.entrypoint,
                self.where.surface, c.count_bucket(tally.failed), tally.outcome,
                c.long_size_bucket(tally.turns + tally.replies + tally.tools), c.long_size_bucket(tally.calls),
                self.where.platform, c.long_size_bucket(tally.tools), c.size_bucket(tally.turns)))
        self.tally = _Tally()
        self.owner.close(seconds(2.0))


def _reason(value: str) -> c.ErrorClass:
    try:
        return c.ErrorClass(value)
    except ValueError:
        return c.ErrorClass.UNKNOWN


def _tokens(usage: Usage) -> list[tuple[c.TokenType, int]]:
    """Token amounts by type, `main`'s split: input excludes what was read from the cache."""
    amounts = ((c.TokenType.INPUT, usage.prompt_tokens - usage.cache_read_tokens),
               (c.TokenType.OUTPUT, usage.completion_tokens), (c.TokenType.CACHE_READ, usage.cache_read_tokens),
               (c.TokenType.REASONING, usage.reasoning_tokens))
    return [(kind, amount) for kind, amount in amounts if amount > 0]


__all__ = ["Conversation", "Ending", "Where", "error_class", "failure_class"]
