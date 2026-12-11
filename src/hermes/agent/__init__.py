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
- `turn`: the turn loop as an explicit state machine. `setup`: what opening reads and pins.
  `compacting`: compaction wired to a session (automatic before a request, `Session.compact`).

The question and reply types are `hermes.tools`' (tools ask; they sit below the agent), re-exported.
"""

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

# The submodules other packages may import (scripts/lint/boundaries.py checks it).
__all__ += [
    "checkpoints",
    "compaction",
    "context_usage",
    "delegation",
    "events",
    "failures",
    "memory",
    "oneshot",
    "prompt",
    "questions",
    "review",
    "session",
    "titles",
    "transcript",
]
