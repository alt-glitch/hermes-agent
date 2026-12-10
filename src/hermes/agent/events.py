"""What a host hears while a turn runs, and how the turn ended.

A host passes one `EventSink` to `Session.run_turn`; it is called on the thread running the turn,
one event at a time, in order: deltas while the model streams, `ToolStarted` / `ToolFinished`
around each call (every started call finishes, also when the turn is interrupted), `Retrying`
before a backoff, `UsageReported` after each model call, `RowStored` as each row is committed,
`Compacted` after a compaction, and `TurnEnded` last, exactly once.
"""
from __future__ import annotations

import enum
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

from hermes.model import ReasoningDelta, TextDelta, ToolCall, Usage
from hermes.tools import Status


class EndReason(enum.StrEnum):
    ANSWER = "answer"                  # the model replied without tool calls
    MODEL_ERROR = "model_error"        # a model call failed past its retries
    BUDGET = "budget"                  # `agent.max_turns` model calls were spent
    TRUNCATED = "truncated"            # the model's tool call was cut off twice
    INTERRUPTED = "interrupted"        # `Session.interrupt` (or Ctrl-C) stopped it


@dataclass(frozen=True, slots=True)
class TurnResult:
    reason: EndReason
    text: str = ""                     # the final reply (ANSWER only)
    error: str = ""                    # why it ended otherwise, one line
    api_calls: int = 0
    unsent_steers: tuple[str, ...] = ()   # steers the turn ended before delivering, oldest first


@dataclass(frozen=True, slots=True)
class ToolStarted:
    call: ToolCall


@dataclass(frozen=True, slots=True)
class ToolFinished:
    call: ToolCall
    status: Status
    content: str                       # what the model is told


@dataclass(frozen=True, slots=True)
class Retrying:
    reason: str                        # the error's `Reason` value
    delay: float                       # seconds until the request is sent again
    attempt: int


@dataclass(frozen=True, slots=True)
class UsageReported:
    usage: Usage


@dataclass(frozen=True, slots=True)
class RowStored:
    """A transcript row reached `state.db` (before anything acts on it): its wire shape and the
    `messages.id` it was stored under."""

    row: Mapping[str, Any]
    message_id: int


@dataclass(frozen=True, slots=True)
class Compacted:
    """Older rows were summarized and replaced; the next request has a new prompt prefix."""

    tokens_before: int                 # the estimate that triggered it
    tokens_after: int
    rows_summarized: int


@dataclass(frozen=True, slots=True)
class TurnEnded:
    result: TurnResult


Event = (TextDelta | ReasoningDelta | ToolStarted | ToolFinished | Retrying | UsageReported | RowStored
         | Compacted | TurnEnded)
EventSink = Callable[[Event], None]
