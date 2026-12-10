"""The agent: one conversation, run one turn at a time.

- `session`: `Session` (open or resume, `run_turn`, `interrupt`), `SessionOptions`.
- `events`: what a host hears while a turn runs (`Event`), and `TurnResult` / `EndReason`.
- `transcript`: `Transcript`, the one owner of the one-result-per-tool-call rule.
- `compaction`: when and how older rows are summarized in place (`CompactionPolicy`, `plan`).
- `prompt/`: the system prompt as pure sections, pinned in a `PromptSnapshot`.
- `oneshot`: `run_oneshot`, the `hermes -z` driver.
- `_turn`: the turn loop as an explicit state machine. `_open`: what opening reads and pins.
"""

from hermes.agent.compaction import CompactionPolicy
from hermes.agent.events import (
    Compacted,
    EndReason,
    Event,
    EventSink,
    Retrying,
    RowStored,
    ToolFinished,
    ToolStarted,
    TurnEnded,
    TurnResult,
    UsageReported,
)
from hermes.agent.oneshot import run as run_oneshot
from hermes.agent.session import Session, SessionBusy, SessionNotFound, SessionOptions
from hermes.agent.transcript import IllegalAppend, Transcript
from hermes.model import ReasoningDelta, TextDelta

__all__ = [
    "Compacted", "CompactionPolicy", "EndReason", "Event", "EventSink", "IllegalAppend", "ReasoningDelta",
    "Retrying", "RowStored", "Session", "SessionBusy", "SessionNotFound", "SessionOptions", "TextDelta", "ToolFinished",
    "ToolStarted", "Transcript", "TurnEnded", "TurnResult", "UsageReported", "run_oneshot",
]
