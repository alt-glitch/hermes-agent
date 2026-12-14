"""A delegation (the agent's `delegate_task`) as a value: the tree every surface draws, from one declaration.

The agent owns delegation (`hermes.agent.delegation.calls.Delegations`: the children's sessions, threads and the
ledger); it publishes this frozen `Delegation` each time one of its children changes state. The value is declared
here, in the layer every other imports, so the wire, the gateway and a plugin name it without importing the agent
(`plans/product.md` §6). A child that delegates in turn has its own `Delegation` whose `parent` is the child's
session: the tree is the join of values, not nested copies.

A child is `ChildQueued` until its thread starts, then `ChildRunning` (with what it is doing, when the agent
knows), then exactly one of:

- `ChildSucceeded(summary)`: it answered its task.
- `ChildFailed(error)`: the model failed, it answered nothing usable, or it raised.
- `ChildInterrupted(by)`: it was stopped, `by` a person (`user`, through a surface), its `parent` (the parent agent
  asked, or the parent's turn was interrupted), or the conversation closing (`session_close`); `summary` is what it had
  said so far.
- `ChildTimedOut(error)`: it went quiet past `delegation.child_timeout_seconds` and was stopped.

A delegation's own state is derived: running while any child is not finished, settled when all are.
"""

from dataclasses import dataclass
from typing import Literal

from hermes.core.ids import SessionId, ToolCallId
from hermes.core.units import EpochSeconds

type Mode = Literal["sync", "background"]
type StopBy = Literal["user", "parent", "session_close"]


@dataclass(frozen=True, slots=True, kw_only=True)
class StopChild:
    kind: Literal["stop"] = "stop"


@dataclass(frozen=True, slots=True, kw_only=True)
class SteerChild:
    kind: Literal["steer"] = "steer"
    message: str


type ChildAction = StopChild | SteerChild


@dataclass(frozen=True, slots=True, kw_only=True)
class ChildQueued:
    kind: Literal["queued"] = "queued"


@dataclass(frozen=True, slots=True, kw_only=True)
class ChildRunning:
    kind: Literal["running"] = "running"
    since: EpochSeconds
    activity: str | None = None
    """The tool the child is running now (its name), None while it thinks or waits for the model."""
    tools: int = 0
    """Tool calls it has started so far."""


@dataclass(frozen=True, slots=True, kw_only=True)
class ChildSucceeded:
    kind: Literal["succeeded"] = "succeeded"
    summary: str
    at: EpochSeconds
    duration_s: float


@dataclass(frozen=True, slots=True, kw_only=True)
class ChildFailed:
    kind: Literal["failed"] = "failed"
    error: str
    at: EpochSeconds
    duration_s: float


@dataclass(frozen=True, slots=True, kw_only=True)
class ChildInterrupted:
    kind: Literal["interrupted"] = "interrupted"
    summary: str | None
    at: EpochSeconds
    duration_s: float
    by: StopBy | None = None
    """Who stopped it; None when not known (a result recorded before this was kept)."""


@dataclass(frozen=True, slots=True, kw_only=True)
class ChildTimedOut:
    kind: Literal["timed_out"] = "timed_out"
    error: str
    at: EpochSeconds
    duration_s: float


type ChildFinished = ChildSucceeded | ChildFailed | ChildInterrupted | ChildTimedOut
type ChildState = ChildQueued | ChildRunning | ChildFinished


@dataclass(frozen=True, slots=True, kw_only=True)
class ChildTokens:
    """What a child's model calls used so far, summed over its calls (its own: a child that delegates has its own
    `Delegation`, whose children's tokens a surface adds for the subtree)."""

    input: int = 0
    output: int = 0
    cache_read: int = 0
    reasoning: int = 0
    calls: int = 0


@dataclass(frozen=True, slots=True, kw_only=True)
class Child:
    index: int
    """The task's place in the call (`task_index`)."""
    goal: str
    subagent: str
    """`main`'s subagent id (`sa-<index>-<hex>`): what `delegate_task` actions (steer, stop, continue) name."""
    session: SessionId | None
    """The child's own conversation (open it to read the transcript)."""
    model: str | None
    state: ChildState
    tokens: ChildTokens = ChildTokens()


@dataclass(frozen=True, slots=True, kw_only=True)
class Delegation:
    id: str
    """`deleg_<hex>` (`main`'s form; a background call split into units is `<id>-1`, `-2`...)."""
    parent: SessionId
    """The conversation that delegated."""
    mode: Mode
    started_at: EpochSeconds
    children: tuple[Child, ...]
    call: ToolCallId | None = None
    """The `delegate_task` call that made it (a surface draws the tree under that call); None when not known."""

    @property
    def settled(self) -> bool:
        return all(not isinstance(child.state, ChildQueued | ChildRunning) for child in self.children)


def finished(status: object, summary: object, error: object, at: EpochSeconds, duration_s: float,
             by: StopBy | None = None) -> ChildFinished:
    """A child's end from its result entry (`main`'s `status`: completed, failed, error, interrupted, timeout); *by*:
    who stopped it, for an interrupted one."""
    said = summary if isinstance(summary, str) else None
    why = error if isinstance(error, str) and error else (said or "")
    match status:
        case "completed":
            return ChildSucceeded(summary=said or "", at=at, duration_s=duration_s)
        case "interrupted":
            return ChildInterrupted(summary=said, at=at, duration_s=duration_s, by=by)
        case "timeout":
            return ChildTimedOut(error=why, at=at, duration_s=duration_s)
        case _:
            return ChildFailed(error=why, at=at, duration_s=duration_s)


def stop_by(value: object) -> StopBy | None:
    """Who stopped a child, read back from a record (None for anything else)."""
    match value:
        case "user":
            return "user"
        case "parent":
            return "parent"
        case "session_close":
            return "session_close"
        case _:
            return None
