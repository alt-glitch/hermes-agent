"""A background process as a value: what every surface shows and what the model is told, from one declaration.

The tools own background processes: `hermes.tools.exec.processes.Processes` (the registry) holds the handles and
the monitor, and `Processes.value(proc)` gives this frozen `Process`. The value is declared here, in the layer every
other imports, so the wire, the gateway and a plugin can name it without importing the tools. The terminal UI,
the desktop, a chat platform's text, a plugin hook and the model's notice are renderings of it (`plans/product.md`
§5): none reads the registry's internals and none parses text back.

A process is `Running` until it reaches exactly one `Finished` state, published once
(`hermes.tools.exec.completion.Completion`):

- `Exited(code)`: it ended on its own with an exit status.
- `Signalled(signal, code, stopped_by)`: a signal ended it. `stopped_by` names who in Hermes asked (the model
  through `process_manage`, a person through a surface, the conversation closing, Hermes shutting down); None
  means a signal from outside Hermes. `code` is the status as the backend reported it (-15, or 143 through a shell).
- `Lost(cause)`: its end cannot be known: the backend stopped answering (`backend_gone`), the program that owned
  it died and the process was gone by the time the next owner looked (`owner_died`, found in the profile's
  `processes.json` by `recover`), or it was reattached after its owner died and later ended where nobody could
  collect its exit status (`exit_unseen`).

A process outlives the program that started it. When that program dies (a backend killed and restarted), the next
one to open the conversation reattaches every process still running (`reattached_at`): it is listed, stoppable and
reaches its one end like any other, but what it prints can no longer be read.

There is no timed-out state: `main` puts no deadline on a background process, and a state nothing produces is not
declared. A start that fails is the tool call's error; no process exists for it.
"""

import re
import secrets
from dataclasses import dataclass
from typing import Final, Literal, NewType

from hermes.core.ids import ToolCallId
from hermes.core.units import EpochSeconds

ProcId = NewType("ProcId", str)
"""`proc_` and 12 hex digits: `main`'s form, kept because it is in `processes.json`, receipts and the model's text."""

_PROC_ID: Final = re.compile(r"proc_[0-9a-f]{12}")


def new_proc_id() -> ProcId:
    return ProcId(f"proc_{secrets.token_hex(6)}")


def proc_id(text: str) -> ProcId:
    """A process id read from a file this build or `main` wrote; ValueError for anything else."""
    if not _PROC_ID.fullmatch(text):
        raise ValueError(f"not a process id: {text!r}")
    return ProcId(text)


type StopSource = Literal["model", "user", "session_close", "shutdown"]
type LostCause = Literal["backend_gone", "owner_died", "exit_unseen"]
type Via = Literal["terminal"]


@dataclass(frozen=True, slots=True, kw_only=True)
class Running:
    kind: Literal["running"] = "running"
    since: EpochSeconds


@dataclass(frozen=True, slots=True, kw_only=True)
class Exited:
    kind: Literal["exited"] = "exited"
    code: int
    at: EpochSeconds


@dataclass(frozen=True, slots=True, kw_only=True)
class Signalled:
    kind: Literal["signalled"] = "signalled"
    signal: int
    code: int
    """The exit status as the backend reported it (`-signal`, or `128 + signal` through a shell)."""
    stopped_by: StopSource | None
    at: EpochSeconds


@dataclass(frozen=True, slots=True, kw_only=True)
class Lost:
    kind: Literal["lost"] = "lost"
    cause: LostCause
    at: EpochSeconds


type Finished = Exited | Signalled | Lost
type ProcessState = Running | Finished


@dataclass(frozen=True, slots=True, kw_only=True)
class StartedBy:
    session: str
    """The conversation whose tool call started it (its session id)."""
    turn: int
    """Which user turn of that conversation."""
    call: ToolCallId | None = None
    """The tool call that started it (the model's id): a surface draws the process under that call. None for a
    process started outside a call, or recorded before calls were."""
    via: Via = "terminal"


@dataclass(frozen=True, slots=True, kw_only=True)
class Output:
    """What the process printed, by reference: never its whole text in an event."""

    seen: int
    """Characters it printed in all."""
    kept: int
    """Characters held (the newest, cut at a line boundary); `seen - kept` were dropped."""
    tail: str
    """The last `TAIL_CHARS` of what is held, redacted."""
    tail_cut: int
    """Held characters before the tail (`process_manage log` reads them)."""
    truncated: bool
    """Some of what it printed was dropped (`seen > kept`): the whole output is not available anywhere."""
    receipt: str | None = None
    """Where the finished result is saved (`logs/process-results/<id>.json`, `main`'s file), once finished."""
    read: bool = False
    """The model has taken the result itself (a wait to the end, a log read to the last line, a kill, an
    acknowledged poll: `main`'s "consumed"): nobody needs to announce it again. Read when announcing (it can turn
    true after the end's `process.changed` went out)."""


TAIL_CHARS: Final = 2000


@dataclass(frozen=True, slots=True, kw_only=True)
class Watch:
    patterns: tuple[str, ...]
    hits: int = 0
    """Matches delivered so far."""
    off: str | None = None
    """Why watching stopped (rate limit, lifetime cap); None while it watches or when nothing was asked."""


@dataclass(frozen=True, slots=True, kw_only=True)
class Process:
    id: ProcId
    command: str
    """Redacted."""
    cwd: str
    backend: str
    """Where it runs: `local`, `docker`, `ssh`, `modal`, `daytona`, `singularity`, `vercel`."""
    pty: bool
    started_by: StartedBy
    started_at: EpochSeconds
    notify: bool
    """The model is told when it ends."""
    heartbeat_s: int
    persist: bool
    """It outlives the conversation that started it."""
    state: ProcessState
    output: Output
    watch: Watch
    reattached_at: EpochSeconds | None = None
    """When a program other than the one that started it took it over (the starter died with the process still
    running). What it printed went to the dead program and what it prints now reaches nobody: `output` is empty.
    None for a process its own starter watches."""

    @property
    def finished(self) -> bool:
        return not isinstance(self.state, Running)


@dataclass(frozen=True, slots=True, kw_only=True)
class OutputChunk:
    """What a process printed from *offset* to *next*, redacted: a surface following it live appends it. Offsets count
    the characters it printed (`Output.seen`), not the redacted text's, so a chunk is placed by offset and a repeat
    changes nothing. A chunk ends at a line end (a long or idle unfinished line is sent as it is), so a secret on one
    line is redacted whole."""

    process: ProcId
    offset: int
    """Where *text* starts. Above what was asked when older output was dropped first (`gap`)."""
    next: int
    """Where the next chunk starts."""
    text: str
    gap: bool
    """Output before *offset* that was asked for had already been dropped (the newest `KEEP_CHARS` are held)."""
    done: bool
    """The process has finished and *next* is the end of its output: nothing follows."""


# `main`'s words for a finished state, where the model and `processes.json`'s readers see them (the tool's JSON
# fields `exit_code`, `completion_reason`, `termination_source`). Rendered here, read nowhere.

_SOURCE_WORDS: Final[dict[StopSource, str]] = {
    "model": "process.kill", "user": "process.stop", "session_close": "agent_close", "shutdown": "gateway.stop"}
_READ_AS: Final[dict[str, StopSource]] = {"env_closed": "session_close"}
"""`main`'s other word for a stop, read from its receipts."""
_CAUSE_WORDS: Final[dict[LostCause, str]] = {
    "backend_gone": "backend_lost", "owner_died": "owner_died", "exit_unseen": "exit_unseen"}


def exit_code(state: Finished) -> int:
    match state:
        case Exited(code=code) | Signalled(code=code):
            return code
        case Lost():
            return -1


def completion_reason(state: Finished) -> Literal["exited", "killed", "lost"]:
    match state:
        case Signalled(stopped_by=None) | Exited():
            return "exited"
        case Signalled():
            return "killed"
        case Lost():
            return "lost"


def termination_source(state: Finished) -> str:
    match state:
        case Signalled(stopped_by=None) | Exited():
            return ""
        case Signalled(stopped_by=who) if who is not None:
            return _SOURCE_WORDS[who]
        case Lost(cause=cause):
            return _CAUSE_WORDS[cause]
        case Signalled():
            return ""


def from_receipt(code: int, reason: str, source: str, when: EpochSeconds) -> Finished:
    """A finished state from a saved result (this build's or `main`'s receipt fields)."""
    if reason == "lost":
        cause = next((cause for cause, word in _CAUSE_WORDS.items() if word == source), "backend_gone")
        return Lost(cause=cause, at=when)
    if reason == "killed":
        stopped = next((who for who, word in _SOURCE_WORDS.items() if word == source), _READ_AS.get(source, "model"))
        return Signalled(signal=_signal(code) or 15, code=code, stopped_by=stopped, at=when)
    if code < 0:
        return Signalled(signal=-code, code=code, stopped_by=None, at=when)
    return Exited(code=code, at=when)


def ended(code: int, when: EpochSeconds) -> Exited | Signalled:
    """What an exit status the backend reported means: a negative one is a signal (`Popen`'s convention)."""
    return Signalled(signal=-code, code=code, stopped_by=None, at=when) if code < 0 else Exited(code=code, at=when)


def _signal(code: int) -> int | None:
    if code < 0:
        return -code
    return code - 128 if 128 < code < 160 else None
