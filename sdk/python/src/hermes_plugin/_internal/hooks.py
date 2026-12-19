"""The moments a hook can run at, what each hook is handed, and what it may answer.

Each event has one composition rule, so a hook author knows what an answer does without reading Hermes:

- notify (session.start, session.end, turn.end, model.request, model.response, subagent.start,
  subagent.end, approval.request, approval.response, question.open, question.close, stream.start, tool.start,
  curator.end):
  the answer is ignored; a hook that raises or overruns its deadline is logged and the session goes on.
- contribute (turn.start): returned text is added, in plugin order, as context to the model's copy of
  the user's message; a failing hook adds nothing.
- gate (tool.before): `Block(reason)` stops the call (any one block wins over every rewrite);
  `Rewrite(args)` replaces the arguments for the next hook and the tool. A hook that raises or overruns
  blocks the call: a safety check that cannot decide fails closed.
- transform (tool.after): a returned string replaces the result the model sees, chained in plugin order;
  a failing hook is logged and the result is kept.

A hook is `handler(event, plugin)`; `event` is one of the classes below.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from hermes_plugin._internal import manifest


@dataclass(frozen=True, slots=True)
class SessionStart:
    session_id: str
    platform: str
    model: str
    cwd: str = ""
    parent_id: str = ""


@dataclass(frozen=True, slots=True)
class SessionEnd:
    """Once, when the conversation ends. `reason`: `closed` (the user left or the process ends), `reset`
    (`/new`), `deleted`, `expired`. Not when Hermes only puts an idle conversation away from memory."""

    session_id: str
    reason: str


@dataclass(frozen=True, slots=True)
class CuratorEnd:
    """This profile's own completed review. Both report files exist before notification."""

    run_dir: str
    run_json_path: str
    report_md_path: str
    dry_run: bool


@dataclass(frozen=True, slots=True)
class TurnStart:
    """A user message is about to go to the model. `sender` is the platform user id ("" outside chats)."""

    session_id: str
    turn: int
    message: str
    platform: str
    sender: str = ""


@dataclass(frozen=True, slots=True)
class Client:
    """(1.6) A client connected to this Hermes (a Desktop, the terminal UI), as `TurnEnd.present` lists it. `kind`:
    `desktop`, `webapp`, `tui`, or "" for one that named no kind Hermes knows. `idle_seconds`: since the person's last
    input there (what the client reported of its device or window, or the last message, answer or Stop Hermes saw
    on it), None when none was seen. `can_alert`: whether the client said it can get the person's attention itself;
    None when it never said. Labels and reports the client chose: never grant anything on them."""

    kind: str
    idle_seconds: float | None = None
    can_alert: bool | None = None


@dataclass(frozen=True, slots=True)
class TurnEnd:
    """`reason`: `answered`, `interrupted`, `failed`, `limit`. (1.6) `client`: the kind of client connection that sent
    the turn (`desktop`, `webapp`, `tui`; "" when Hermes started it itself or the sender named no known kind);
    `present`: every client connected when the turn ended, None where this Hermes cannot tell (a turn that did not
    come through a client connection's server, such as the terminal's own REPL or a one-shot run); `origin`: what
    Hermes started the turn for, where it knows (`delegation_result`: a background delegation's result came back;
    `process_notification`: a background process finished, matched a watch or sent a liveness tick; "" for every
    other turn). Compare against the values you handle: new ones may be added."""

    session_id: str
    turn: int
    reply: str
    reason: str
    client: str = ""
    present: tuple[Client, ...] | None = None
    origin: str = ""


@dataclass(frozen=True, slots=True)
class Usage:
    input: int = 0
    output: int = 0
    cache_read: int = 0
    cache_write: int = 0
    reasoning: int = 0


@dataclass(frozen=True, slots=True)
class ModelRequest:
    """One request to a model. `messages` and `tools` are what is sent, in the chat-completions shape.
    `purpose` is `main` or a side task's name (`title_generation`, `compression`, a plugin task)."""

    session_id: str
    request_id: str
    provider: str
    model: str
    purpose: str
    messages: Sequence[Mapping[str, Any]] = ()
    tools: Sequence[Mapping[str, Any]] = ()


@dataclass(frozen=True, slots=True)
class ModelResponse:
    """The answer to `ModelRequest` *request_id*: its text and tool calls, or `error` ("" when it answered)."""

    session_id: str
    request_id: str
    provider: str
    model: str
    purpose: str
    text: str = ""
    tool_calls: Sequence[Mapping[str, Any]] = ()
    usage: Usage = field(default_factory=Usage)
    duration_ms: int = 0
    error: str = ""


@dataclass(frozen=True, slots=True)
class ToolBefore:
    session_id: str
    call_id: str
    name: str
    args: Mapping[str, Any]


@dataclass(frozen=True, slots=True)
class ToolAfter:
    """`status`: `ok`, `error`, `invalid`, `unknown_tool`, `blocked`, `timed_out` (answered at a parallel round's
    deadline: `result` is what the model read; the call's own late end is not reported)."""

    session_id: str
    call_id: str
    name: str
    args: Mapping[str, Any]
    result: str
    status: str
    duration_ms: int = 0


@dataclass(frozen=True, slots=True)
class SubagentStart:
    session_id: str
    child_id: str
    goal: str


@dataclass(frozen=True, slots=True)
class SubagentEnd:
    """`outcome`: `completed`, `failed`, `interrupted`."""

    session_id: str
    child_id: str
    outcome: str
    summary: str = ""


@dataclass(frozen=True, slots=True)
class ApprovalRequest:
    """A person is asked to allow a command. `keys` name the rules that matched."""

    session_id: str
    request_id: str
    command: str
    description: str
    keys: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class ApprovalResponse:
    """`choice`: `once`, `session`, `always`, `deny`, `timeout`; `decided_by`: `person`, `guardian`, `policy`."""

    session_id: str
    request_id: str
    choice: str
    decided_by: str


@dataclass(frozen=True, slots=True)
class Asked:
    """One question of a clarify, as the person sees it: `choices` best first, empty for a free-text answer."""

    id: str
    question: str
    choices: tuple[str, ...] = ()
    multi_select: bool = False


@dataclass(frozen=True, slots=True)
class QuestionOpen:
    """The conversation waits on a person (1.6): every question a turn puts to them, whichever surface shows it.
    `kind`: `approval` (a command to allow; `approval.request` comes first with its rules), `clarify` (`questions`,
    asked together), `secret` (a value for the variable `name`, never handed to a plugin). `prompt` is what the
    person reads first: the command, the first question, the secret's description. `question_id` names it in
    `question.close` (and is the `request_id` of an approval). Text is as the person sees it: a plugin that sends
    it anywhere redacts it (`plugin.redact`). A `secret`'s `purpose` says what it asks for: `credential` (a
    variable a tool or skill needs), `one_time_code` (a site's verification code), `save_login` (the sign-in name
    of a login the browser saves), `save_login_password` (that login's password, asked right after) or `sudo` (the
    administrator password a command needs); `site` is the host a browser prompt is for, `command` the command a
    sudo password is for. All three are "" for the other kinds."""

    session_id: str
    question_id: str
    kind: str
    prompt: str
    questions: tuple[Asked, ...] = ()
    name: str = ""
    purpose: str = ""
    site: str = ""
    command: str = ""


@dataclass(frozen=True, slots=True)
class QuestionClose:
    """The wait is over (1.6): `outcome` `answered`, `cancelled` (the turn stopped or the host withdrew it),
    `timed_out` or `undelivered` (no surface could show it). Never carries the answer."""

    session_id: str
    question_id: str
    kind: str
    outcome: str


@dataclass(frozen=True, slots=True)
class StreamStart:
    """(1.6) A model call whose reply is shown as it is written starts streaming (`main`'s `on_stream_start`):
    the agent is writing. Not sent where nobody watches the stream (a one-shot run, a cron job)."""

    session_id: str


@dataclass(frozen=True, slots=True)
class ToolStart:
    """(1.6) A tool call starts: every `tool.before`, hook script and approval let it run (`main`'s observer
    `on_tool_start`). For a plugin that only watches: unlike `tool.before`, nothing it does can stop or change the
    call."""

    session_id: str
    call_id: str
    name: str


@dataclass(frozen=True, slots=True)
class Block:
    """`tool.before` answer: do not run the call; the model is told *reason*."""

    reason: str


@dataclass(frozen=True, slots=True)
class Rewrite:
    """`tool.before` answer: run the call with *args* instead."""

    args: Mapping[str, Any]


NOTIFY, CONTRIBUTE, GATE, TRANSFORM = "notify", "contribute", "gate", "transform"

EVENTS: Mapping[str, tuple[type, str]] = {
    "session.start": (SessionStart, NOTIFY),
    "session.end": (SessionEnd, NOTIFY),
    "curator.end": (CuratorEnd, NOTIFY),
    "turn.start": (TurnStart, CONTRIBUTE),
    "turn.end": (TurnEnd, NOTIFY),
    "model.request": (ModelRequest, NOTIFY),
    "model.response": (ModelResponse, NOTIFY),
    "tool.before": (ToolBefore, GATE),
    "tool.after": (ToolAfter, TRANSFORM),
    "subagent.start": (SubagentStart, NOTIFY),
    "subagent.end": (SubagentEnd, NOTIFY),
    "approval.request": (ApprovalRequest, NOTIFY),
    "approval.response": (ApprovalResponse, NOTIFY),
    "question.open": (QuestionOpen, NOTIFY),
    "question.close": (QuestionClose, NOTIFY),
    "stream.start": (StreamStart, NOTIFY),
    "tool.start": (ToolStart, NOTIFY),
}
"""Event name -> (the class a hook is handed, its composition rule)."""

if set(EVENTS) != manifest.HOOK_EVENTS:  # pragma: no cover - a build error, caught by any import
    raise ImportError("hermes_plugin: hook events and the manifest's event names differ")
