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
- `Lost(cause)`: its end cannot be known: the backend stopped answering, or the program that owned it died
  (found by the next owner of the profile's `processes.json`, `recover`).

There is no timed-out state: `main` puts no deadline on a background process, and a state nothing produces is not
declared. A start that fails is the tool call's error; no process exists for it.
"""

import re
import secrets
from dataclasses import dataclass
from typing import Final, Literal, NewType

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
type LostCause = Literal["backend_gone", "owner_died"]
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

    @property
    def finished(self) -> bool:
        return not isinstance(self.state, Running)


@dataclass(frozen=True, slots=True, kw_only=True)
class OutputChunk:
    """What a running process printed after a follower's offset (`processes.follow`), redacted. Offsets count the
    characters it printed (`Output.seen`), so a follower asks again with `after=next`."""

    process: ProcId
    offset: int
    """Where *text* starts. Above the asked offset when the older output was already dropped (`gap`)."""
    next: int
    """Where the next ask starts (what it has printed so far)."""
    text: str
    gap: bool
    """Output between the asked offset and *offset* was dropped before anyone read it."""
    done: bool
    """The process has finished: nothing will follow *next*."""


StdinRefusal = Literal["finished", "no_stdin", "remote", "error"]
"""Why text did not reach a process's stdin: it has finished; it was started without stdin (a background command
without a pty); it runs where no live stdin reaches (a non-local backend, or recovered after a restart); writing
failed."""


@dataclass(frozen=True, slots=True, kw_only=True)
class Sent:
    """Text reached the process's stdin (`processes.send`); *closed*: its stdin was closed after it (end of file)."""

    process: ProcId
    written: int
    closed: bool = False


@dataclass(frozen=True, slots=True, kw_only=True)
class NotSent:
    process: ProcId
    reason: StdinRefusal
    detail: str = ""
    """The error's words, for `error`."""


Stdin = Sent | NotSent


# `main`'s words for a finished state, where the model and `processes.json`'s readers see them (the tool's JSON
# fields `exit_code`, `completion_reason`, `termination_source`). Rendered here, read nowhere.

_SOURCE_WORDS: Final[dict[StopSource, str]] = {
    "model": "process.kill", "user": "process.stop", "session_close": "agent_close", "shutdown": "gateway.stop"}
_READ_AS: Final[dict[str, StopSource]] = {"env_closed": "session_close"}
"""`main`'s other word for a stop, read from its receipts."""
_CAUSE_WORDS: Final[dict[LostCause, str]] = {"backend_gone": "backend_lost", "owner_died": "owner_died"}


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
        return Lost(cause="owner_died" if source == "owner_died" else "backend_gone", at=when)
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
