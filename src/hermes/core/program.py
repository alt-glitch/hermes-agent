"""A program (an `execute_code` script in code mode) as a value: the calls it made, which every surface draws.

The tools package runs the program and publishes this frozen `Program` each time one of its calls starts or ends,
and once when the program itself ends. It is declared here, in the layer every other imports, so the wire, the
gateway and a plugin name it without importing the tools (as `Delegation` is).

A call is `ProgramCallRunning` from the moment the host starts it, then exactly one of:

- `ProgramCallSucceeded`: the tool ran and answered.
- `ProgramCallFailed(status, message)`: the tool ran or was refused; `status` is the registry's (`error`, `denied`,
  `invalid`, `unknown_tool`, ...), `message` what the program's `ToolError` says.
- `ProgramCallRefused(reason)`: the host never started it: the call budget was spent (`budget`) or the program was
  stopped first (`stopped`).
- `ProgramCallInterrupted`: it was running when the program was stopped.

A program is `ProgramRunning`, then exactly one of `ProgramSucceeded`, `ProgramFailed(error)` (it raised, timed out
or its interpreter died) or `ProgramInterrupted` (the turn was stopped).
"""

from dataclasses import dataclass
from typing import Literal

from hermes.core.ids import SessionId, ToolCallId
from hermes.core.units import EpochSeconds


@dataclass(frozen=True, slots=True, kw_only=True)
class ProgramCallRunning:
    kind: Literal["running"] = "running"
    since: EpochSeconds


@dataclass(frozen=True, slots=True, kw_only=True)
class ProgramCallSucceeded:
    kind: Literal["succeeded"] = "succeeded"
    duration_s: float


@dataclass(frozen=True, slots=True, kw_only=True)
class ProgramCallFailed:
    kind: Literal["failed"] = "failed"
    status: str
    message: str
    duration_s: float


@dataclass(frozen=True, slots=True, kw_only=True)
class ProgramCallRefused:
    kind: Literal["refused"] = "refused"
    reason: Literal["budget", "stopped"]


@dataclass(frozen=True, slots=True, kw_only=True)
class ProgramCallInterrupted:
    kind: Literal["interrupted"] = "interrupted"
    duration_s: float


type ProgramCallEnd = ProgramCallSucceeded | ProgramCallFailed | ProgramCallRefused | ProgramCallInterrupted
type ProgramCallState = ProgramCallRunning | ProgramCallEnd


@dataclass(frozen=True, slots=True, kw_only=True)
class ProgramCall:
    index: int
    """The order the program asked for it (0, 1, ...): calls issued from threads are numbered as they arrive."""
    tool: str
    arguments: str
    """The arguments as JSON text, as the tool received them."""
    state: ProgramCallState


@dataclass(frozen=True, slots=True, kw_only=True)
class ProgramRunning:
    kind: Literal["running"] = "running"


@dataclass(frozen=True, slots=True, kw_only=True)
class ProgramSucceeded:
    kind: Literal["succeeded"] = "succeeded"
    duration_s: float


@dataclass(frozen=True, slots=True, kw_only=True)
class ProgramFailed:
    kind: Literal["failed"] = "failed"
    error: str
    duration_s: float


@dataclass(frozen=True, slots=True, kw_only=True)
class ProgramInterrupted:
    kind: Literal["interrupted"] = "interrupted"
    duration_s: float


type ProgramState = ProgramRunning | ProgramSucceeded | ProgramFailed | ProgramInterrupted


@dataclass(frozen=True, slots=True, kw_only=True)
class Program:
    call: ToolCallId
    """The `execute_code` call that ran it: a surface draws the program under that call."""
    session: SessionId
    started_at: EpochSeconds
    calls: tuple[ProgramCall, ...]
    state: ProgramState

    @property
    def settled(self) -> bool:
        return not isinstance(self.state, ProgramRunning)
