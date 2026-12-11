"""A delegation (the agent's `delegate_task`) as a value: the tree every surface draws, from one declaration.

The agent owns delegation (`hermes.agent.delegation.calls.Delegations`: the children's sessions, threads and the
ledger); it publishes this frozen `Delegation` each time one of its children changes state. The value is declared
here, in the layer every other imports, so the wire, the gateway and a plugin name it without importing the agent
(`plans/product.md` §6). A child that delegates in turn has its own `Delegation` whose `parent` is the child's
session: the tree is the join of values, not nested copies.

A child is `Queued` until its thread starts, then `Running` (with what it is doing, when the agent knows), then
exactly one of:

- `Succeeded(summary)`: it answered its task.
- `Failed(error)`: the model failed, it answered nothing usable, or it raised.
- `Interrupted`: its parent (or a person, through the parent) stopped it; `summary` is what it had said so far.
- `TimedOut(error)`: it went quiet past `delegation.child_timeout_seconds` and was stopped.

A delegation's own state is derived: running while any child is not finished, settled when all are.
"""

from dataclasses import dataclass
from typing import Literal

from hermes.core.ids import SessionId
from hermes.core.units import EpochSeconds

type Mode = Literal["sync", "background"]


@dataclass(frozen=True, slots=True, kw_only=True)
class Queued:
    kind: Literal["queued"] = "queued"


@dataclass(frozen=True, slots=True, kw_only=True)
class Running:
    kind: Literal["running"] = "running"
    since: EpochSeconds
    activity: str | None = None
    """The tool the child is running now (its name), None while it thinks or waits for the model."""
    tools: int = 0
    """Tool calls it has started so far."""


@dataclass(frozen=True, slots=True, kw_only=True)
class Succeeded:
    kind: Literal["succeeded"] = "succeeded"
    summary: str
    at: EpochSeconds
    duration_s: float


@dataclass(frozen=True, slots=True, kw_only=True)
class Failed:
    kind: Literal["failed"] = "failed"
    error: str
    at: EpochSeconds
    duration_s: float


@dataclass(frozen=True, slots=True, kw_only=True)
class Interrupted:
    kind: Literal["interrupted"] = "interrupted"
    summary: str | None
    at: EpochSeconds
    duration_s: float


@dataclass(frozen=True, slots=True, kw_only=True)
class TimedOut:
    kind: Literal["timed_out"] = "timed_out"
    error: str
    at: EpochSeconds
    duration_s: float


type Finished = Succeeded | Failed | Interrupted | TimedOut
type ChildState = Queued | Running | Finished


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


@dataclass(frozen=True, slots=True, kw_only=True)
class Delegation:
    id: str
    """`deleg_<hex>` (`main`'s form; a background call split into units is `<id>-1`, `-2`...)."""
    parent: SessionId
    """The conversation that delegated."""
    mode: Mode
    started_at: EpochSeconds
    children: tuple[Child, ...]

    @property
    def settled(self) -> bool:
        return all(not isinstance(child.state, Queued | Running) for child in self.children)


def finished(status: object, summary: object, error: object, at: EpochSeconds, duration_s: float) -> Finished:
    """A child's end from its result entry (`main`'s `status`: completed, failed, error, interrupted, timeout)."""
    said = summary if isinstance(summary, str) else None
    why = error if isinstance(error, str) and error else (said or "")
    match status:
        case "completed":
            return Succeeded(summary=said or "", at=at, duration_s=duration_s)
        case "interrupted":
            return Interrupted(summary=said, at=at, duration_s=duration_s)
        case "timeout":
            return TimedOut(error=why, at=at, duration_s=duration_s)
        case _:
            return Failed(error=why, at=at, duration_s=duration_s)
