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
    from hermes.agent.context_usage import ContextBreakdown, ContextCategory
    from hermes.agent.conversation.legacy import Recognised, find, parse, recognise, user_typed
    from hermes.agent.conversation.parts import (
        AssistantMessage,
        Call,
        Message,
        Output,
        Relayed,
        Said,
        Stub,
        Summary,
        Thought,
        ToolResult,
        Typed,
        UserMessage,
    )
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
    from hermes.agent.oneshot import local_chat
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
    "DisplayKind": ("hermes.agent.notices", "DisplayKind"),
    "EndReason": ("hermes.agent.events", "EndReason"),
    "Event": ("hermes.agent.events", "Event"),
    "EventSink": ("hermes.agent.events", "EventSink"),
    "IllegalAppend": ("hermes.agent.transcript", "IllegalAppend"),
    "ImageNote": ("hermes.agent.events", "ImageNote"),
    "ImageNoted": ("hermes.agent.events", "ImageNoted"),
    "ImagesAttached": ("hermes.agent.events", "ImagesAttached"),
    "Intent": ("hermes.agent.notices", "Intent"),
    "Kind": ("hermes.agent.notices", "Kind"),
    "MemoryProvider": ("hermes.agent.memory", "MemoryProvider"),
    "MemoryUnavailable": ("hermes.agent.events", "MemoryUnavailable"),
    "MessageStarted": ("hermes.agent.events", "MessageStarted"),
    "NoReply": ("hermes.tools", "NoReply"),
    "Notice": ("hermes.agent.notices", "Notice"),
    "NoticeRef": ("hermes.agent.notices", "NoticeRef"),
    "OpenQuestion": ("hermes.agent.questions", "OpenQuestion"),
    "Outcome": ("hermes.tools", "Outcome"),
    "POLICY": ("hermes.agent.notices", "POLICY"),
    "Phrase": ("hermes.agent.review", "Phrase"),
    "Question": ("hermes.tools", "Question"),
    "QuestionClosed": ("hermes.agent.questions", "QuestionClosed"),
    "QuestionOpened": ("hermes.agent.questions", "QuestionOpened"),
    "ReasoningDelta": ("hermes.model", "ReasoningDelta"),
    "Recognised": ("hermes.agent.conversation.legacy", "Recognised"),
    "Relayed": ("hermes.agent.conversation.parts", "Relayed"),
    "AssistantMessage": ("hermes.agent.conversation.parts", "AssistantMessage"),
    "Call": ("hermes.agent.conversation.parts", "Call"),
    "Message": ("hermes.agent.conversation.parts", "Message"),
    "Output": ("hermes.agent.conversation.parts", "Output"),
    "Said": ("hermes.agent.conversation.parts", "Said"),
    "Stub": ("hermes.agent.conversation.parts", "Stub"),
    "Summary": ("hermes.agent.conversation.parts", "Summary"),
    "Thought": ("hermes.agent.conversation.parts", "Thought"),
    "ToolResult": ("hermes.agent.conversation.parts", "ToolResult"),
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
    "Source": ("hermes.agent.notices", "Source"),
    "SteersLanded": ("hermes.agent.events", "SteersLanded"),
    "TextDelta": ("hermes.model", "TextDelta"),
    "ToolFinished": ("hermes.agent.events", "ToolFinished"),
    "ToolProgress": ("hermes.agent.events", "ToolProgress"),
    "ToolStarted": ("hermes.agent.events", "ToolStarted"),
    "Transcript": ("hermes.agent.transcript", "Transcript"),
    "Typed": ("hermes.agent.conversation.parts", "Typed"),
    "TurnEnded": ("hermes.agent.events", "TurnEnded"),
    "TurnResult": ("hermes.agent.events", "TurnResult"),
    "UnknownPersonality": ("hermes.agent.prompt.personality", "UnknownPersonality"),
    "Urgency": ("hermes.agent.notices", "Urgency"),
    "UsageReported": ("hermes.agent.events", "UsageReported"),
    "UserMessage": ("hermes.agent.conversation.parts", "UserMessage"),
    "coalesce": ("hermes.agent.notices", "coalesce"),
    "find": ("hermes.agent.conversation.legacy", "find"),
    "neutralise": ("hermes.agent.notices", "neutralise"),
    "notice_ref": ("hermes.agent.notices", "notice_ref"),
    "parse": ("hermes.agent.conversation.legacy", "parse"),
    "personalities": ("hermes.agent.prompt.personality", "available"),
    "recognise": ("hermes.agent.conversation.legacy", "recognise"),
    "render": ("hermes.agent.notices", "render"),
    "local_chat": ("hermes.agent.oneshot", "local_chat"),
    "run_oneshot": ("hermes.agent.oneshot", "run"),
    "user_typed": ("hermes.agent.conversation.legacy", "user_typed"),
}


def __getattr__(name: str) -> object:
    target = _LAZY.get(name)
    if target is None and name in __all__:
        return importlib.import_module(f"{__name__}.{name}")  # a declared submodule
    if target is None:
        raise AttributeError(f"module 'hermes.agent' has no attribute {name!r}")
    value = getattr(importlib.import_module(target[0]), target[1])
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
    "AssistantMessage",
    "Call",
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
    "DisplayKind",
    "EndReason",
    "Event",
    "EventSink",
    "IllegalAppend",
    "ImageNote",
    "ImageNoted",
    "ImagesAttached",
    "Intent",
    "Kind",
    "MemoryProvider",
    "MemoryUnavailable",
    "Message",
    "MessageStarted",
    "NoReply",
    "Notice",
    "NoticeRef",
    "OpenQuestion",
    "Outcome",
    "Output",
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
    "ReviewSaved",
    "Rewound",
    "Rollback",
    "RouteChanged",
    "RowStored",
    "Said",
    "Secret",
    "SecretReply",
    "Session",
    "SessionBusy",
    "SessionNotFound",
    "SessionOptions",
    "Source",
    "SteersLanded",
    "Stub",
    "Summary",
    "TextDelta",
    "Thought",
    "ToolFinished",
    "ToolProgress",
    "ToolResult",
    "ToolStarted",
    "Transcript",
    "TurnEnded",
    "TurnResult",
    "Typed",
    "UnknownPersonality",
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
    "checkpoints",
    "compaction",
    "context_usage",
    "delegation",
    "events",
    "failures",
    "memory",
    "notices",
    "oneshot",
    "prompt",
    "questions",
    "review",
    "session",
    "titles",
    "transcript",
]
