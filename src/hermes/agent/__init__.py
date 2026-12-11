"""The agent: one conversation, run one turn at a time.

- `session`: `Session` (open or resume, `run_turn`, `steer`, `interrupt`), `SessionOptions`.
- `events`: what a host hears while a turn runs (`Event`), and `TurnResult` / `EndReason`.
- `questions`: questions to the user from inside a turn (`Ask`, `OpenQuestion`, opened / closed).
- `transcript`: `Transcript`, the one owner of the one-result-per-tool-call rule.
- `compaction/`: when and how older rows are summarized in place (`CompactionPolicy`, `compact`).
- `prompt/`: the system prompt as pure sections, pinned in a `PromptSnapshot`.
- `oneshot`: `run_oneshot`, the `hermes -z` driver.
- `checkpoints/`: filesystem snapshots for `/rollback` (`Session.checkpoints`, `.rollback`) and
  `hermes checkpoints` (its `status`, `prune`, `clear`); the session-facing types are re-exported.
- `_turn`: the turn loop as an explicit state machine. `_open`: what opening reads and pins.
  `_compacting`: compaction wired to a session (automatic before a request, `Session.compact`).

The question and reply types are `hermes.tools`' (tools ask; they sit below the agent), re-exported.

Names are imported on first use (PEP 562): `import hermes.agent.checkpoints` (the `hermes checkpoints`
commands) or `hermes.agent.notices` does not pay for the conversation loop, and a host pays for a
`Session` when it first names one.
"""

from __future__ import annotations

import importlib
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from hermes.agent.checkpoints import (
        Checkpoint,
        CheckpointDiff,
        CheckpointError,
        CheckpointsOff,
        Restored,
        Rollback,
    )
    from hermes.agent.compaction import CompactionPolicy
    from hermes.agent.context_usage import CATEGORIES as CONTEXT_CATEGORIES
    from hermes.agent.context_usage import ContextBreakdown, ContextCategory
    from hermes.agent.events import (
        Compacted,
        CompactionNotice,
        CompactionReport,
        CompactionStarted,
        CompactionWarning,
        CompletionReady,
        EndReason,
        Event,
        EventSink,
        ImageNote,
        ImageNoted,
        ImagesAttached,
        MemoryUnavailable,
        MessageStarted,
        Retrying,
        RouteChanged,
        RowStored,
        SteersLanded,
        ToolFinished,
        ToolProgress,
        ToolStarted,
        TurnEnded,
        TurnResult,
        UsageReported,
    )
    from hermes.agent.memory import MemoryProvider
    from hermes.agent.oneshot import run as run_oneshot
    from hermes.agent.prompt.personality import UnknownPersonality
    from hermes.agent.prompt.personality import available as personalities
    from hermes.agent.questions import Ask, OpenQuestion, QuestionClosed, QuestionOpened
    from hermes.agent.review import Phrase, ReviewSaved
    from hermes.agent.session import Rewound, Session, SessionBusy, SessionNotFound, SessionOptions
    from hermes.agent.transcript import IllegalAppend, Transcript
    from hermes.model import ReasoningDelta, TextDelta
    from hermes.store import ChatColumns
    from hermes.tools import (
        Approval,
        ApprovalReply,
        Clarify,
        ClarifyQuestion,
        ClarifyReply,
        Decision,
        NoReply,
        Outcome,
        Question,
        Reply,
        Secret,
        SecretReply,
    )

# Each public name and where it lives.
_LAZY: dict[str, tuple[str, str]] = {
    "Approval": ("hermes.tools", "Approval"),
    "ApprovalReply": ("hermes.tools", "ApprovalReply"),
    "Ask": ("hermes.agent.questions", "Ask"),
    "CONTEXT_CATEGORIES": ("hermes.agent.context_usage", "CATEGORIES"),
    "ChatColumns": ("hermes.store", "ChatColumns"),
    "Checkpoint": ("hermes.agent.checkpoints", "Checkpoint"),
    "CheckpointDiff": ("hermes.agent.checkpoints", "CheckpointDiff"),
    "CheckpointError": ("hermes.agent.checkpoints", "CheckpointError"),
    "CheckpointsOff": ("hermes.agent.checkpoints", "CheckpointsOff"),
    "Clarify": ("hermes.tools", "Clarify"),
    "ClarifyQuestion": ("hermes.tools", "ClarifyQuestion"),
    "ClarifyReply": ("hermes.tools", "ClarifyReply"),
    "Compacted": ("hermes.agent.events", "Compacted"),
    "CompactionNotice": ("hermes.agent.events", "CompactionNotice"),
    "CompactionPolicy": ("hermes.agent.compaction", "CompactionPolicy"),
    "CompactionReport": ("hermes.agent.events", "CompactionReport"),
    "CompactionStarted": ("hermes.agent.events", "CompactionStarted"),
    "CompactionWarning": ("hermes.agent.events", "CompactionWarning"),
    "CompletionReady": ("hermes.agent.events", "CompletionReady"),
    "ContextBreakdown": ("hermes.agent.context_usage", "ContextBreakdown"),
    "ContextCategory": ("hermes.agent.context_usage", "ContextCategory"),
    "Decision": ("hermes.tools", "Decision"),
    "EndReason": ("hermes.agent.events", "EndReason"),
    "Event": ("hermes.agent.events", "Event"),
    "EventSink": ("hermes.agent.events", "EventSink"),
    "IllegalAppend": ("hermes.agent.transcript", "IllegalAppend"),
    "ImageNote": ("hermes.agent.events", "ImageNote"),
    "ImageNoted": ("hermes.agent.events", "ImageNoted"),
    "ImagesAttached": ("hermes.agent.events", "ImagesAttached"),
    "MemoryProvider": ("hermes.agent.memory", "MemoryProvider"),
    "MemoryUnavailable": ("hermes.agent.events", "MemoryUnavailable"),
    "MessageStarted": ("hermes.agent.events", "MessageStarted"),
    "NoReply": ("hermes.tools", "NoReply"),
    "OpenQuestion": ("hermes.agent.questions", "OpenQuestion"),
    "Outcome": ("hermes.tools", "Outcome"),
    "Phrase": ("hermes.agent.review", "Phrase"),
    "Question": ("hermes.tools", "Question"),
    "QuestionClosed": ("hermes.agent.questions", "QuestionClosed"),
    "QuestionOpened": ("hermes.agent.questions", "QuestionOpened"),
    "ReasoningDelta": ("hermes.model", "ReasoningDelta"),
    "Reply": ("hermes.tools", "Reply"),
    "Restored": ("hermes.agent.checkpoints", "Restored"),
    "Retrying": ("hermes.agent.events", "Retrying"),
    "ReviewSaved": ("hermes.agent.review", "ReviewSaved"),
    "Rewound": ("hermes.agent.session", "Rewound"),
    "Rollback": ("hermes.agent.checkpoints", "Rollback"),
    "RouteChanged": ("hermes.agent.events", "RouteChanged"),
    "RowStored": ("hermes.agent.events", "RowStored"),
    "Secret": ("hermes.tools", "Secret"),
    "SecretReply": ("hermes.tools", "SecretReply"),
    "Session": ("hermes.agent.session", "Session"),
    "SessionBusy": ("hermes.agent.session", "SessionBusy"),
    "SessionNotFound": ("hermes.agent.session", "SessionNotFound"),
    "SessionOptions": ("hermes.agent.session", "SessionOptions"),
    "SteersLanded": ("hermes.agent.events", "SteersLanded"),
    "TextDelta": ("hermes.model", "TextDelta"),
    "ToolFinished": ("hermes.agent.events", "ToolFinished"),
    "ToolProgress": ("hermes.agent.events", "ToolProgress"),
    "ToolStarted": ("hermes.agent.events", "ToolStarted"),
    "Transcript": ("hermes.agent.transcript", "Transcript"),
    "TurnEnded": ("hermes.agent.events", "TurnEnded"),
    "TurnResult": ("hermes.agent.events", "TurnResult"),
    "UnknownPersonality": ("hermes.agent.prompt.personality", "UnknownPersonality"),
    "UsageReported": ("hermes.agent.events", "UsageReported"),
    "personalities": ("hermes.agent.prompt.personality", "available"),
    "run_oneshot": ("hermes.agent.oneshot", "run"),
}


def __getattr__(name: str) -> Any:
    target = _LAZY.get(name)
    if target is None:
        raise AttributeError(f"module 'hermes.agent' has no attribute {name!r}")
    value = getattr(importlib.import_module(target[0]), target[1])
    globals()[name] = value
    return value


def __dir__() -> list[str]:
    return sorted({*globals(), *__all__})


__all__ = [
    "CONTEXT_CATEGORIES",
    "Approval",
    "ApprovalReply",
    "Ask",
    "ChatColumns",
    "Checkpoint",
    "CheckpointDiff",
    "CheckpointError",
    "CheckpointsOff",
    "Clarify",
    "ClarifyQuestion",
    "ClarifyReply",
    "Compacted",
    "CompactionNotice",
    "CompactionPolicy",
    "CompactionReport",
    "CompactionStarted",
    "CompactionWarning",
    "CompletionReady",
    "ContextBreakdown",
    "ContextCategory",
    "Decision",
    "EndReason",
    "Event",
    "EventSink",
    "IllegalAppend",
    "ImageNote",
    "ImageNoted",
    "ImagesAttached",
    "MemoryProvider",
    "MemoryUnavailable",
    "MessageStarted",
    "NoReply",
    "OpenQuestion",
    "Outcome",
    "Phrase",
    "Question",
    "QuestionClosed",
    "QuestionOpened",
    "ReasoningDelta",
    "Reply",
    "Restored",
    "Retrying",
    "ReviewSaved",
    "Rewound",
    "Rollback",
    "RouteChanged",
    "RowStored",
    "Secret",
    "SecretReply",
    "Session",
    "SessionBusy",
    "SessionNotFound",
    "SessionOptions",
    "SteersLanded",
    "TextDelta",
    "ToolFinished",
    "ToolProgress",
    "ToolStarted",
    "Transcript",
    "TurnEnded",
    "TurnResult",
    "UnknownPersonality",
    "UsageReported",
    "personalities",
    "run_oneshot",
]
