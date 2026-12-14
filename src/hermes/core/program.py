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

import json
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Literal

from hermes.core.ids import SessionId, ToolCallId, stored_session_id, tool_call_id
from hermes.core.json import JsonObject, JsonValue, as_array, as_float, as_int, as_object, as_str
from hermes.core.units import EpochSeconds, epoch_seconds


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


# --- the stored form (`messages.display_metadata`, beside the execute_code row: plans/codemode.md D10) ---

STORED_ARGUMENT_CHARS = 2000
"""A stored call keeps each text argument up to this many characters: enough for every surface's preview, while a
program of 50 `write_file` calls does not store their contents twice (the program's source holds them)."""


def stored_form(program: Program) -> JsonObject:
    """*program* as JSON for its tool row; `from_stored` reads it back."""
    return {"call": program.call, "session": program.session, "started_at": program.started_at,
            "calls": [{"index": c.index, "tool": c.tool, "arguments": _bounded(c.arguments),
                       "state": _fields(c.state)} for c in program.calls],
            "state": _fields(program.state)}


def from_stored(value: object) -> Program | None:
    """The program a tool row stored; None for anything this build did not write (never raises)."""
    try:
        row = _object(value)
        calls = tuple(_call(_object(c)) for c in _array(row.get("calls")))
        return Program(call=tool_call_id(row.get("call")), session=stored_session_id(row.get("session")),
                       started_at=epoch_seconds(row.get("started_at")), calls=calls,
                       state=_program_state(_object(row.get("state"))))
    except ValueError:  # InvalidId, UnitError and every shape this build did not write
        return None


def _fields(state: ProgramCallState | ProgramState) -> JsonObject:
    match state:
        case ProgramCallRunning(since=since):
            return {"kind": "running", "since": since}
        case ProgramCallSucceeded(duration_s=took) | ProgramSucceeded(duration_s=took):
            return {"kind": "succeeded", "duration_s": took}
        case ProgramCallFailed(status=status, message=message, duration_s=took):
            return {"kind": "failed", "status": status, "message": message, "duration_s": took}
        case ProgramCallRefused(reason=reason):
            return {"kind": "refused", "reason": reason}
        case ProgramCallInterrupted(duration_s=took) | ProgramInterrupted(duration_s=took):
            return {"kind": "interrupted", "duration_s": took}
        case ProgramFailed(error=error, duration_s=took):
            return {"kind": "failed", "error": error, "duration_s": took}
        case ProgramRunning():
            return {"kind": "running"}


def _bounded(arguments: str) -> str:
    """The arguments with each text value past `STORED_ARGUMENT_CHARS` cut, at any depth (still JSON, so still
    readable)."""
    if len(arguments) <= STORED_ARGUMENT_CHARS:
        return arguments
    try:
        parsed = json.loads(arguments)
    except ValueError:
        return arguments[:STORED_ARGUMENT_CHARS]
    return json.dumps(_cut(parsed), ensure_ascii=False)


def _cut(value: object) -> object:
    if isinstance(value, str):
        return value[:STORED_ARGUMENT_CHARS] + "…" if len(value) > STORED_ARGUMENT_CHARS else value
    if isinstance(value, list):
        return [_cut(item) for item in value]
    if isinstance(value, dict):
        return {key: _cut(item) for key, item in value.items()}
    return value


def _call(row: Mapping[str, JsonValue]) -> ProgramCall:
    index, tool, arguments = as_int(row.get("index")), as_str(row.get("tool")), as_str(row.get("arguments"))
    if index is None or tool is None or arguments is None:
        raise ValueError("a stored program call without its index, tool or arguments")
    state = _object(row.get("state"))
    kind = state.get("kind")
    end: ProgramCallState
    if kind == "running":
        end = ProgramCallRunning(since=epoch_seconds(state.get("since")))
    elif kind == "succeeded":
        end = ProgramCallSucceeded(duration_s=_took(state))
    elif kind == "failed":
        end = ProgramCallFailed(status=_text(state, "status"), message=_text(state, "message"),
                                duration_s=_took(state))
    elif kind == "refused" and (reason := state.get("reason")) in ("budget", "stopped"):
        end = ProgramCallRefused(reason="budget" if reason == "budget" else "stopped")
    elif kind == "interrupted":
        end = ProgramCallInterrupted(duration_s=_took(state))
    else:
        raise ValueError(f"a stored program call in state {kind!r}")
    return ProgramCall(index=index, tool=tool, arguments=arguments, state=end)


def _program_state(state: Mapping[str, JsonValue]) -> ProgramState:
    match state.get("kind"):
        case "running":
            return ProgramRunning()
        case "succeeded":
            return ProgramSucceeded(duration_s=_took(state))
        case "failed":
            return ProgramFailed(error=_text(state, "error"), duration_s=_took(state))
        case "interrupted":
            return ProgramInterrupted(duration_s=_took(state))
        case kind:
            raise ValueError(f"a stored program in state {kind!r}")


def _object(value: object) -> JsonObject:
    if (found := as_object(value)) is None:
        raise ValueError("not a JSON object")
    return found


def _array(value: object) -> list[JsonValue]:
    if (found := as_array(value)) is None:
        raise ValueError("not a JSON array")
    return found


def _took(state: Mapping[str, JsonValue]) -> float:
    took = as_float(state.get("duration_s"))
    if took is None or took < 0:
        raise ValueError("a stored duration that is not a non-negative number")
    return took


def _text(state: Mapping[str, JsonValue], key: str) -> str:
    if (text := as_str(state.get(key))) is None:
        raise ValueError(f"a stored {key} that is not text")
    return text
