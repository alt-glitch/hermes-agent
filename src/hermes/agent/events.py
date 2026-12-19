"""What a host hears while a turn runs, and how the turn ended.

A host passes one `EventSink` to `Session.run_turn`; the session calls it one event at a time, in
order (from the turn's thread, or from a tool's worker thread while a parallel round runs):
`MessageStarted` before each model request, deltas while the model streams, `ToolStarted` /
`ToolFinished` around each call (every started call finishes, also when the turn is interrupted)
with `ToolProgress` and `QuestionOpened` / `QuestionClosed` between them, `Retrying` before a
backoff, `Replied` and `UsageReported` after each model call, `RowStored` as each row is committed,
`CompactionStarted` / `CompactionWarning` / `Compacted` around a compaction, and `TurnEnded` last,
exactly once. A turn with images opens with `ImagesAttached` or `ImageNoted` events; the first turn
of a conversation whose memory provider is unavailable opens with `MemoryUnavailable`. A sink
ignores kinds it does not know: kinds are added, never changed.
"""

import enum
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from hermes.agent.context_usage import ContextOccupancy
from hermes.agent.conversation.parts import Message
from hermes.agent.loop_guard import Mark
from hermes.agent.questions import QuestionClosed, QuestionOpened
from hermes.model import AssistantTurn, Classified, ReasoningDelta, Route, TextDelta, ToolCall, Usage
from hermes.tools import DeniedBy, Status


class EndReason(enum.StrEnum):
    ANSWER = "answer"                  # the model replied without tool calls
    MODEL_ERROR = "model_error"        # a model call failed past its retries
    BUDGET = "budget"                  # `agent.max_turns` model calls were spent
    TRUNCATED = "truncated"            # the reply cannot safely be continued
    INTERRUPTED = "interrupted"        # `Session.interrupt` (or Ctrl-C) stopped it
    REFUSED = "refused"                # a scheduled job's session runs only that job: the message was not run
    ERROR = "error"                    # an error of the agent's own stopped it: `text` (and `notice`) say so in
                                       # `main`'s words; incomplete, not failed, as `main` counts it


@dataclass(frozen=True, slots=True)
class TurnResult:
    reason: EndReason
    text: str = ""                     # the final reply (ANSWER), or the summary asked for at the cap (BUDGET)
    error: str = ""                    # why it ended otherwise, one line
    notice: str = ""                   # what the user is told when it failed, in `main`'s words
    api_calls: int = 0
    unsent_steers: tuple[str, ...] = ()   # steers the turn ended before delivering, oldest first
    failure: Classified | None = None  # MODEL_ERROR: the provider's classified error
    failed_on: Route | None = None     # MODEL_ERROR: the route its last attempt ran on
    attempts: int = 0                  # MODEL_ERROR: how many attempts the model layer made
    # `main`'s `turn_exit_reason` ("text_response(finish_reason=stop)", "max_iterations_reached(3/3)",
    # "interrupted_by_user", ...; "" for a failed call): the `-z --usage-file` report and the explainer.
    exit_reason: str = ""
    interrupted_text: str = ""        # last visible work from this turn, excluding provider-only rows
    withheld: bool = False             # a policy veto, so no titles, memory or model work may use the prompt


@dataclass(frozen=True, slots=True)
class MessageStarted:
    """A model request is about to go out; its reply is stored under `uid`
    (`messages.message_uid`)."""

    uid: str


@dataclass(frozen=True, slots=True)
class ToolStarted:
    call: ToolCall


@dataclass(frozen=True, slots=True)
class ToolFinished:
    call: ToolCall
    status: Status
    content: str                       # what the model is told
    produced: int | None = None        # characters the tool produced before the result cap (None: not run)
    capped: bool = False               # the cap replaced the result with a summary and a saved file
    denied_by: DeniedBy | None = None  # who refused a DENIED call
    stopped: bool = False              # it returned because the turn was stopped (the wire shows it interrupted)


@dataclass(frozen=True, slots=True)
class ToolProgress:
    call: ToolCall
    text: str


@dataclass(frozen=True, slots=True)
class Retrying:
    reason: str                        # the error's `Reason` value
    delay: float                       # seconds until the request is sent again
    attempt: int


@dataclass(frozen=True, slots=True)
class UsageReported:
    usage: Usage


@dataclass(frozen=True, slots=True)
class Replied:
    """A primary model call answered (before the agent acts on it): the reply as the provider gave
    it and the route that answered (a fallback, when the call fell back). The shared metrics count
    model routes, reply issues and emitted tool calls from it."""

    reply: AssistantTurn
    route: Route


@dataclass(frozen=True, slots=True)
class RowStored:
    """A transcript row reached `state.db` (before anything acts on it): its wire shape and the
    `messages.id` it was stored under; every row also as its typed message (`message`: a user row's
    parts, a reply's words, reasoning and calls, a tool result or its stub, a compaction's summary), so
    a client renders each part by its kind instead of reading `row["content"]` back."""

    row: Mapping[str, Any]
    message_id: int
    uid: str = ""
    message: Message | None = None
    withheld: bool = False


@dataclass(frozen=True, slots=True)
class CompactionStarted:
    """A compaction is about to summarize older rows. `lines` are what `main` prints for it, in
    order (the trigger's own status, then "Compacting context ...")."""

    tokens: int                        # the count that triggered it
    threshold: int
    trigger: str                       # "preflight", "post_tool", "pre_api", "hygiene", "overflow" or "manual"
    lines: tuple[str, ...]


class CompactionNotice(enum.StrEnum):
    BLOCKED = "blocked"                # over the trigger, but a cooldown or the breaker holds compaction
    ABORTED = "aborted"                # the summary failed; nothing was changed
    FALLBACK = "fallback"              # the summary failed; a deterministic summary was used
    GREW = "grew"                      # the result would have been larger; nothing was changed


@dataclass(frozen=True, slots=True)
class CompactionWarning:
    """Something about compaction the user should know, as `main` words it."""

    notice: CompactionNotice
    text: str


@dataclass(frozen=True, slots=True)
class Compacted:
    """Older rows were summarized and replaced; the next request has a new prompt prefix."""

    tokens_before: int                 # the estimate that triggered it
    tokens_after: int
    rows_summarized: int


@dataclass(frozen=True, slots=True)
class CompletionReady:
    """A background delegation finished and its result waits for `Session.completions` (sent to the
    running turn's sink, or to the `Session.on_completion` listener between turns)."""

    delegation_id: str


@dataclass(frozen=True, slots=True)
class CompactionReport:
    """What `Session.compact` (`/compress`) did."""

    outcome: Literal["compacted", "fallback", "nothing", "aborted", "grew"]
    tokens_before: int
    tokens_after: int
    rows_before: int
    rows_after: int
    error: str = ""


type CompactionWhy = Literal["", "few_messages", "changed", "checkpoint", "summary"]


@dataclass(frozen=True, slots=True)
class CompactionEnded:
    """A compaction attempt finished, whichever way (after its `CompactionStarted`, or refused before
    it). *why*: what kept it from a clean summary, `""` when nothing did."""

    trigger: str                       # as `CompactionStarted.trigger`
    tokens: int                        # the count that triggered it
    outcome: Literal["compacted", "fallback", "nothing", "aborted", "grew"]
    why: CompactionWhy = ""


@dataclass(frozen=True, slots=True)
class RouteChanged:
    """The model layer moved the conversation (a key rotated or refreshed, a fallback, the primary
    back at a turn's start, a recovery wait). `text` is what `main` prints for it, `notice` the
    model layer's record (`hermes.model.Notice`)."""

    notice: object
    text: str


@dataclass(frozen=True, slots=True)
class SteersLanded:
    """Steers joined the turn in one row (stored under the first uid, after its `RowStored`):
    every steer's uid, in the order they were sent."""

    uids: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class TurnEnded:
    result: TurnResult
    context: ContextOccupancy | None = None


@dataclass(frozen=True, slots=True)
class ImagesAttached:
    """The turn's images go to the model as pictures (`agent.image_input_mode`, the model's vision).
    *skipped* could not be read or converted; when nothing was attached, `ImageNoted` events follow
    (the images are described in words instead)."""

    attached: tuple[Path, ...]
    skipped: tuple[Path, ...]


class ImageNote(enum.StrEnum):
    DESCRIBING = "describing"          # the vision side call for this image starts
    DESCRIBED = "described"            # its description goes to the model
    UNSEEN = "unseen"                  # the side call failed; the model is told to look itself
    REFERENCED = "referenced"          # terminal UI and desktop: the model gets the path only


@dataclass(frozen=True, slots=True)
class ImageNoted:
    """An image the model reads about instead of seeing (the text route), one event per step."""

    path: Path
    note: ImageNote


@dataclass(frozen=True, slots=True)
class MemoryUnavailable:
    """The configured memory provider reports itself unavailable: external memory is off for this
    conversation, built-in memory still works. *notice* is `main`'s warning, for the user; told once per
    home and process, before the first turn's other events."""

    provider: str
    notice: str


@dataclass(frozen=True, slots=True)
class LoopGuarded:
    """The tool-loop guard spoke about one call: each mark is (signal, detector) as `main` meters it
    (`repeated_tool_call` for a warning or notice, `loop_detected` for a refusal or a halt)."""

    marks: tuple[Mark, ...]


Event = (MessageStarted | TextDelta | ReasoningDelta | ToolStarted | ToolProgress | ToolFinished | QuestionOpened
         | QuestionClosed | Retrying | UsageReported | Replied | RowStored | CompactionStarted | CompactionWarning
         | Compacted | CompactionEnded | CompletionReady | RouteChanged | SteersLanded | TurnEnded
         | ImagesAttached | ImageNoted | MemoryUnavailable | LoopGuarded)
EventSink = Callable[[Event], None]
