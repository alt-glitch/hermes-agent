"""The agent: one conversation, run one turn at a time.

- `session`: `Session` (open or resume, `run_turn`, `steer`, `interrupt`), `SessionOptions`.
- `events`: what a host hears while a turn runs (`Event`), and `TurnResult` / `EndReason`.
- `questions`: questions to the user from inside a turn (`Ask`, `OpenQuestion`, opened / closed).
- `conversation/`: a user message as typed parts (`UserMessage`, `Typed`, `Relayed`, ...), the one
  serializer to provider and stored text (`wire`), and the store's decoder (`rows`; `legacy`, the only
  reader of text forms: `parse`, `find`, `recognise` are re-exported from there).
- `notices`: the one envelope Hermes speaks to the model in mid-conversation (`Notice`, `render`,
  `neutralise`, `POLICY`).
- `transcript`: `Transcript`, the one owner of the one-result-per-tool-call rule.
- `compaction/`: when and how older rows are summarized in place (`CompactionPolicy`, `compact`).
- `prompt/`: the system prompt as pure sections, pinned in a `PromptSnapshot`.
- `oneshot`: `run_oneshot`, the `hermes -z` driver; `local_chat`, the identity of a chat at this terminal.
- `onboarding`: `FirstContact`, the note on a profile's very first message (the offer once, else the intro).
- `checkpoints/`: filesystem snapshots for `/rollback` (`Session.checkpoints`, `.rollback`) and
  `hermes checkpoints` (its `status`, `prune`, `clear`); the session-facing types are re-exported.
- `turn`: the turn loop as an explicit state machine. `setup`: what opening reads and pins.
  `compacting`: compaction wired to a session (automatic before a request, `Session.compact`).

The question and reply types are `hermes.tools`' (tools ask; they sit below the agent), re-exported.

Names are imported on first use (PEP 562): `import hermes.agent.checkpoints` (the `hermes checkpoints`
commands) or `hermes.agent.notices` does not pay for the conversation loop, and a host pays for a
`Session` when it first names one.
"""

import importlib
from typing import TYPE_CHECKING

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
    from hermes.agent.context_usage import ContextBreakdown, ContextCategory, ContextOccupancy
    from hermes.agent.conversation.legacy import Recognised, find, parse, recognise, user_typed
    from hermes.agent.conversation.parts import Relayed, Typed, Upload, UserMessage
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
    from hermes.agent.notices import (
        POLICY,
        DisplayKind,
        Intent,
        Kind,
        Notice,
        NoticeRef,
        Source,
        Urgency,
        coalesce,
        neutralise,
        notice_ref,
        render,
    )
    from hermes.agent.onboarding import FirstContact
    from hermes.agent.oneshot import local_chat
    from hermes.agent.oneshot import run as run_oneshot
    from hermes.agent.prompt.personality import UnknownPersonality
    from hermes.agent.prompt.personality import available as personalities
    from hermes.agent.questions import Ask, OpenQuestion, QuestionClosed, QuestionOpened
    from hermes.agent.review import Phrase, ReviewSaved
    from hermes.agent.session import Refined, Rewound, Session, SessionBusy, SessionNotFound, SessionOptions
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

# Keep the lazy boundary at the package root. Group exports like the imports above.
_EXPORTS = {
    "hermes.agent.checkpoints": (
        "Checkpoint", "CheckpointDiff", "CheckpointError", "CheckpointsOff", "Restored", "Rollback",
    ),
    "hermes.agent.compaction": ("CompactionPolicy",),
    "hermes.agent.context_usage": (
        "CONTEXT_CATEGORIES", "ContextBreakdown", "ContextCategory", "ContextOccupancy",
    ),
    "hermes.agent.conversation.legacy": ("Recognised", "find", "parse", "recognise", "user_typed"),
    "hermes.agent.conversation.parts": ("Relayed", "Typed", "Upload", "UserMessage"),
    "hermes.agent.events": (
        "Compacted", "CompactionNotice", "CompactionReport", "CompactionStarted", "CompactionWarning",
        "CompletionReady", "EndReason", "Event", "EventSink", "ImageNote", "ImageNoted", "ImagesAttached",
        "MemoryUnavailable", "MessageStarted", "Retrying", "RouteChanged", "RowStored", "SteersLanded",
        "ToolFinished", "ToolProgress", "ToolStarted", "TurnEnded", "TurnResult", "UsageReported",
    ),
    "hermes.agent.memory": ("MemoryProvider",),
    "hermes.agent.notices": (
        "DisplayKind", "Intent", "Kind", "Notice", "NoticeRef", "POLICY", "Source", "Urgency", "coalesce",
        "neutralise", "notice_ref", "render",
    ),
    "hermes.agent.onboarding": ("FirstContact",),
    "hermes.agent.oneshot": ("local_chat", "run_oneshot"),
    "hermes.agent.prompt.personality": ("UnknownPersonality", "personalities"),
    "hermes.agent.questions": ("Ask", "OpenQuestion", "QuestionClosed", "QuestionOpened"),
    "hermes.agent.review": ("Phrase", "ReviewSaved"),
    "hermes.agent.session": ("Refined", "Rewound", "Session", "SessionBusy", "SessionNotFound", "SessionOptions"),
    "hermes.agent.transcript": ("IllegalAppend", "Transcript"),
    "hermes.model": ("ReasoningDelta", "TextDelta"),
    "hermes.store": ("ChatColumns",),
    "hermes.tools": (
        "Approval", "ApprovalReply", "Clarify", "ClarifyQuestion", "ClarifyReply", "Decision", "NoReply",
        "Outcome", "Question", "Reply", "Secret", "SecretReply",
    ),
}
_MODULE = {name: module for module, names in _EXPORTS.items() for name in names}
_ALIASES = {
    "CONTEXT_CATEGORIES": "CATEGORIES",
    "personalities": "available",
    "run_oneshot": "run",
}


def __getattr__(name: str) -> object:
    module = _MODULE.get(name)
    if module is None and name in __all__:
        return importlib.import_module(f"{__name__}.{name}")  # a declared submodule
    if module is None:
        raise AttributeError(f"module 'hermes.agent' has no attribute {name!r}")
    value = getattr(importlib.import_module(module), _ALIASES.get(name, name))
    globals()[name] = value
    return value


def __dir__() -> list[str]:
    return sorted({*globals(), *__all__})


__all__ = [
    "CONTEXT_CATEGORIES",
    "POLICY",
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
    "ContextOccupancy",
    "Decision",
    "DisplayKind",
    "EndReason",
    "Event",
    "EventSink",
    "FirstContact",
    "IllegalAppend",
    "ImageNote",
    "ImageNoted",
    "ImagesAttached",
    "Intent",
    "Kind",
    "MemoryProvider",
    "MemoryUnavailable",
    "MessageStarted",
    "NoReply",
    "Notice",
    "NoticeRef",
    "OpenQuestion",
    "Outcome",
    "Phrase",
    "Question",
    "QuestionClosed",
    "QuestionOpened",
    "ReasoningDelta",
    "Recognised",
    "Relayed",
    "Reply",
    "Restored",
    "Retrying",
    "Refined",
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
    "Source",
    "SteersLanded",
    "TextDelta",
    "ToolFinished",
    "ToolProgress",
    "ToolStarted",
    "Transcript",
    "TurnEnded",
    "TurnResult",
    "Typed",
    "UnknownPersonality",
    "Upload",
    "Urgency",
    "UsageReported",
    "UserMessage",
    "coalesce",
    "find",
    "local_chat",
    "neutralise",
    "notice_ref",
    "parse",
    "personalities",
    "recognise",
    "render",
    "run_oneshot",
    "user_typed",
]

# The submodules other packages may import (scripts/lint/boundaries.py checks it).
__all__ += [
    "census",
    "checkpoints",
    "compaction",
    "context_usage",
    "conversation",
    "delegation",
    "events",
    "failures",
    "memory",
    "metering",
    "notices",
    "oneshot",
    "prompt",
    "questions",
    "review",
    "session",
    "titles",
    "transcript",
]
