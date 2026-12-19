"""Live sessions: who is running a turn, what waits next, and the questions a turn is asking.

The persisted store plus this registry are the one authority for a session. Per session, under
one lock:

- `claim` is the busy owner token (`formal/gateway_session/TuiClaimNew.tla`): taken by
  compare-and-set when a turn starts, released only by the turn that holds it; an interrupt marks
  it cancelled and never clears it.
- `inbox` is the one ordered queue of inputs (`GatewaySessionNew.tla`, rule 1). A turn ending
  takes the oldest input not held as the next turn; a running turn takes it at a tool boundary only
  if it is a steer. A person's Stop holds inputs (`Entry.held`: every queued one with `hold`, a
  leftover steer always): they stay queued, run nothing, and wait for `resume` or removal while
  later input runs first. Which inputs are held is stored (`Admissions.hold`), so a restart holds
  them too.
- Every input is admitted once by its request id in `session_admissions` (`hermes.store.admissions`)
  and stored under that id as its message's uid, so a resend at any delay returns the first receipt
  and never runs a second turn.

Across processes (two servers on one profile: a stdio child and the desktop's daemon), the claim
is backed by a kernel lease per session (`Leases`, `hermes.core.proc.acquire`), taken when the
session leaves idle and released when it returns to idle: at most one process has turns running or
queued in a session at a time, and a send to a session another process is busy in is refused
(`BusyElsewhere`) before anything is admitted.

Events are emitted while the session lock is held (session lock, then stream lock; never the
reverse), so the live state a client sees moves in the same order as this registry.
"""

import logging
import threading
import time
import uuid
from collections import deque
from collections.abc import Callable, Generator, Iterable, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Any, Literal, Protocol

from hermes.core.ids import stored_session_id
from hermes.model.cancel import Stop, StopIssuer
from hermes.rpc import events as ev
from hermes.rpc.artifacts import WidgetOrigin
from hermes.rpc.events import TurnOutcome
from hermes.rpc.live.streams import Streams
from hermes.rpc.methods import NewSession, Receipt, Send
from hermes.rpc.server import Fail
from hermes.rpc.types import (
    Answer,
    ApprovalAnswer,
    ApprovalPrompt,
    Attachment,
    BusyMode,
    ClarifyAnswer,
    ClarifyPrompt,
    ClarifyValue,
    LostInput,
    Message,
    MessageId,
    NoticeId,
    Prompt,
    PromptId,
    QueuedInput,
    RefusedBy,
    RequestId,
    Session,
    SessionId,
    ToolCallId,
    ToolEnd,
    ToolLabel,
    TurnId,
    TurnPhase,
    Usage,
)

if TYPE_CHECKING:
    from hermes.model import Cancel
    from hermes.rpc.desktop import DesktopRequests
    from hermes.store.admissions import Admission, AdmissionId, Admissions

log = logging.getLogger("hermes.rpc.live")

_INTENT = {"queue": "queue", "steer": "steer", "interrupt": "redirect"}


class Redirect:
    """How a running turn takes a message sent in interrupt mode into itself (`main`'s redirect: the
    model call in flight is cancelled and asked again with the message added; during a tool it is
    a steer). The engine sets the hook while the turn runs; calling it answers False when no hook
    is set or the turn refused, and the registry then interrupts and queues the message instead."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._hook: Callable[[str, RequestId], bool] | None = None

    def set(self, hook: Callable[[str, RequestId], bool] | None) -> None:
        with self._lock:
            self._hook = hook

    def __call__(self, text: str, request: RequestId) -> bool:
        with self._lock:
            hook = self._hook
        if hook is None:
            return False
        try:
            return bool(hook(text, request))
        except Exception:
            log.exception("redirecting the running turn failed")
            return False


@dataclass(frozen=True, slots=True)
class SteerInput:
    """A steer handed to the running turn at a tool boundary: its request, the person's words and the files sent
    with it (they join the turn with the words)."""

    request: RequestId
    text: str
    attachments: tuple[Attachment, ...] = ()


@dataclass(frozen=True, slots=True)
class Job:
    """One input to run as a turn."""

    session: SessionId
    request: RequestId
    text: str
    turn: TurnId
    cancel: Cancel
    attachments: tuple[Attachment, ...] = ()
    create: NewSession | None = None
    redirect: Redirect = field(default_factory=Redirect)
    notice: bool = False
    desktop: DesktopRequests | None = None  # per socket, never part of the admission payload
    client: str = ""                   # the sending connection's kind ("" when Hermes started the turn)
    widget: WidgetOrigin | None = None
    instructions: str = ""
    guidance: str = ""                 # rides on the model's copy of the message (`Kind.GUIDANCE`)
    skill: bool = False
    context_paths: tuple[str, ...] = ()
    skill_revision: str = ""
    skill_replay: str | None = None   # a retried skill turn's text as first sent: its inline shell never runs twice
    queued_revision: str | None = None
    unattended: bool = False
    completion: bool = False   # run the conversation's oldest waiting notification, not an input (`Live.completion`)


@dataclass(frozen=True, slots=True)
class Ended:
    outcome: TurnOutcome
    error: str | None = None
    failure: ev.TurnError | None = None
    stopped_by: ev.StoppedBy = "nobody"   # an interrupted turn's cause, as its engine knows it ("nobody": not known)
    withheld: bool = False                # its reply is a plugin policy's veto, not the model's (`TurnFinished`)


class Host(Protocol):
    """What a running turn tells the registry and asks of it (implemented by `TurnHost`)."""

    def begin(self, user: Message, created: bool) -> None: ...
    def message_started(self, message: MessageId) -> None: ...
    def text(self, message: MessageId, delta: str) -> None: ...
    def reasoning(self, message: MessageId, delta: str) -> None: ...
    def tool_started(self, message: MessageId, call: ToolCallId, name: str, arguments: str, preview: str | None = None,
                     labels: tuple[ToolLabel, ...] = ()) -> None: ...
    def tool_progress(self, call: ToolCallId, text: str) -> None: ...
    def tool_finished(self, call: ToolCallId, end: ToolEnd, result: MessageId,
                      refused_by: RefusedBy | None = None) -> None: ...
    def committed(self, message: Message) -> None: ...
    def phase(self, phase: TurnPhase) -> None: ...
    def usage(self, usage: Usage) -> None: ...
    def notice(self, level: Literal["info", "warning", "error"], text: str) -> None: ...
    def open_prompt(self, prompt: Callable[[PromptId], Prompt], settle: Settle) -> PromptId | None: ...
    def close_prompt(self, prompt: PromptId, reason: ev.WithdrawReason = "cancelled") -> None: ...
    def take_steer(self) -> SteerInput | None: ...
    def steer_landed(self, request: RequestId) -> None: ...
    def steers_returned(self, steers: Iterable[SteerInput]) -> None: ...
    def session_changed(self) -> None: ...


class Engine(Protocol):
    """Runs one turn (the adapter over `hermes.agent`, or a test's stand-in for it). It stores the
    user row under `job.request` as its uid, then calls `host.begin` before anything else, and
    returns soon after `job.cancel` is set."""

    def run(self, job: Job, host: Host) -> Ended: ...


class Held(Protocol):
    def release(self) -> None: ...


class Leases(Protocol):
    """The cross-process half of the busy claim: `take` holds the session's lease or answers None
    when another process holds it (its pid, when known, in `holder`)."""

    def take(self, session: SessionId) -> Held | None: ...
    def held(self, session: SessionId) -> bool: ...
    def holder(self, session: SessionId) -> int | None: ...


class _Closing(RuntimeError):
    """Shutdown won the race to start a turn."""


class DecisionNotOffered(ValueError):
    """The prompt is still open. The caller can choose an option shown on this card."""


class Busy(Exception):
    """A turn, queued input or manual summary owns this session in this process."""

    def __init__(self, session: SessionId) -> None:
        super().__init__(f"session {session} is busy")


class OnHold(Exception):
    """A pausable input refused while `hermes pause` holds new work; `notice` is what its sender is told."""

    def __init__(self, notice: str) -> None:
        super().__init__(notice)
        self.notice = notice


class BusyElsewhere(Exception):
    """Another process is running a turn in this session."""

    def __init__(self, session: SessionId, pid: int | None) -> None:
        super().__init__(f"session {session} is busy in another process" + (f" (pid {pid})" if pid else ""))
        self.pid = pid


@dataclass(eq=False, slots=True)
class Claim:
    """The busy owner token of one turn."""

    turn: TurnId
    job: Job
    generation: int
    admission: AdmissionId | None = None
    contributors: list[RequestId] = field(default_factory=list)
    stopped: bool = False   # a person stopped it (`turn.interrupt`), not a send that cut in
    # Steers it took at a tool boundary and has not landed or handed back. Still queued in the ledger; once a
    # person stops the turn they are held there too, so a process that dies before the turn ends never runs them.
    taken: dict[RequestId, Entry] = field(default_factory=dict)


type Unanswered = Literal["withdrawn", "expired", "undelivered"]


@dataclass(frozen=True, slots=True)
class Unfinished:
    """A clarify prompt that closed (*why*) before every question was answered: the answers the person locked one
    at a time stand (`main`'s settle_batch)."""

    answers: Mapping[str, ClarifyValue]
    why: Unanswered


Settle = Callable[[Answer | Unanswered | Unfinished], bool]
"""Hands the user's answer (or why there is none) to whoever asked; True when it was the one that
settled the question."""


@dataclass(eq=False, slots=True)
class Pending:
    prompt: Prompt
    claim: Claim
    settle: Settle
    timer: threading.Timer | None = None
    contributors: tuple[RequestId, ...] = ()
    locked: dict[str, ClarifyValue] = field(default_factory=dict)   # a clarify's answers given one at a time

    def close(self, answer: Answer | Unanswered) -> bool:
        """Settle it (the caller removed it from the open set under the session lock). A clarify's locked answers
        stand: a whole answer is laid over them, and a close without one hands them on."""
        if self.timer is not None:
            self.timer.cancel()
        if isinstance(answer, ClarifyAnswer):
            return self.settle(ClarifyAnswer(answers={**self.locked, **answer.answers}))
        if isinstance(answer, str) and self.locked:
            return self.settle(Unfinished(dict(self.locked), answer))
        return self.settle(answer)


@dataclass(slots=True)
class Entry:
    request: RequestId
    text: str
    mode: BusyMode
    attachments: tuple[Attachment, ...] = ()
    create: NewSession | None = None
    notice: bool = False
    desktop: DesktopRequests | None = None  # per socket, never part of the admission payload
    client: str = ""                   # the sending connection's kind (`presence.kind_of`); likewise per socket
    widget: WidgetOrigin | None = None
    instructions: str = ""
    guidance: str = ""                 # rides on the model's copy of the message (`Kind.GUIDANCE`)
    skill: bool = False
    context_paths: tuple[str, ...] = ()
    skill_revision: str = ""
    skill_replay: str | None = None
    queued_revision: str | None = None
    unattended: bool = False
    note: Admission | None = None   # a finished local result, stored in order without a model turn
    completion: bool = False        # a waiting notification's turn (`Live.completion`), not a person's input
    held: bool = False              # a person's Stop holds it: it waits until `turn.resume`, or is removed
    pausable: bool = False          # `hermes pause` holds it (`Live.send`); not kept across a restart
    admitted: bool = False          # its admission is in the ledger (it waits there across a restart)


@dataclass(frozen=True, slots=True)
class ClosedPrompt:
    """How a prompt closed, kept a while so a late or resent answer can be told (harness 44)."""

    outcome: Literal["answered", "withdrawn", "expired"]
    reason: ev.WithdrawReason | None = None
    request: RequestId | None = None   # the answer that closed it, when it said its id


CLOSED_KEPT = 64   # closed prompts remembered per conversation


@dataclass(slots=True)
class SessionLive:
    lock: threading.Lock = field(default_factory=threading.Lock)
    claim: Claim | None = None
    compacting: Cancel | None = None
    inbox: deque[Entry] = field(default_factory=deque)
    prompts: dict[PromptId, Pending] = field(default_factory=dict)
    closed: dict[PromptId, ClosedPrompt] = field(default_factory=dict)   # the newest closed prompts, how each closed
    generation: int = 0
    lease: Held | None = None

    @property
    def held(self) -> bool:
        """Some of its inputs are held by a person's Stop."""
        return any(entry.held for entry in self.inbox)

    def runnable(self) -> Entry | None:
        """What runs next: the oldest input no Stop holds (a held one waits however long the queue runs)."""
        return next((entry for entry in self.inbox if not entry.held), None)

    def release_if_idle(self) -> None:
        if self.claim is None and self.lease is not None:
            self.lease.release()
            self.lease = None


def _payload(item: Send | Entry | Job, skill_revision: str = "", skill_replay: str | None = None) -> dict[str, Any]:
    """The same request identity before admission, while waiting and after recovery.
    Compare attachment IDs even if the files no longer exist. A retry may change
    the delivery mode, but cannot change what the model will receive."""
    if isinstance(item, Entry) and item.note is not None:
        return dict(item.note.payload)
    ids = list(item.attachments) if isinstance(item, Send) else [a.id for a in item.attachments]
    payload: dict[str, Any] = {"text": item.text, "attachments": ids}
    # Omit absent options so older admissions keep their original digest.
    if item.context_paths:
        payload["context_paths"] = list(item.context_paths)
    if item.skill:
        payload["skill"] = True
        revision = skill_revision if isinstance(item, Send) else item.skill_revision
        if revision:
            payload["skill_revision"] = revision
        replay = skill_replay if isinstance(item, Send) else item.skill_replay
        if replay is not None:
            payload["skill_replay"] = replay
    if item.notice:
        payload["notice"] = True
    if isinstance(item, Entry | Job) and item.completion:
        payload["completion"] = True
    if item.widget:
        payload["widget"] = {"identity": item.widget.identity, "message": item.widget.message}
    if item.instructions:
        payload["instructions"] = item.instructions
    if item.guidance:
        payload["guidance"] = item.guidance
    if item.unattended:
        payload["unattended"] = True
    return payload


_MODES: dict[str, BusyMode] = {"queue": "queue", "steer": "steer", "redirect": "interrupt"}


class Live:
    def __init__(self, streams: Streams, ledger: Admissions, engine: Engine, epoch: int,
                 attachments: Callable[[tuple[str, ...]], tuple[Attachment, ...]] = lambda ids: (),
                 leases: Leases | None = None, describe: Callable[[SessionId], Session | None] = lambda key: None
                 ) -> None:
        self.streams = streams
        self.describe = describe
        self.leases = leases
        self.ledger = ledger
        self.engine = engine
        self.epoch = epoch
        self.resolve_attachments = attachments
        self._sessions: dict[SessionId, SessionLive] = {}
        self._lock = threading.Lock()
        self._threads: set[threading.Thread] = set()
        self._asides = 0
        self._summaries: set[threading.Event] = set()
        self._orphans: dict[tuple[SessionId, RequestId], Admission] = {}   # queued by a dead process, not yet adopted
        self._holds: dict[str, frozenset[str]] = {}   # what a dead process's Stops held: adopted as held
        # What a dead process held that only its host kept (sent before the session's row existed, so never in the
        # ledger): its resend waits, held, as it did there. Gone once resent, or once the person releases the queue.
        self._unsent_holds: dict[str, set[str]] = {}
        self._lost: dict[SessionId, RequestId] = {}   # a person's turn a dead process lost, per session (`lost`)
        # Every person's input a dead process lost and nobody acknowledged yet (`lost_inputs`), with its admission.
        self._lost_inputs: dict[SessionId, list[tuple[AdmissionId, LostInput]]] = {}
        self.closed = False
        # Told after each answered turn, on its thread once `turn.finished` went out: the session and
        # when the turn started (the standing goal's judge, `goal_loop`).
        self.after_answered: Callable[[SessionId, float], None] | None = None
        # `hermes pause` (`hermes.core.estop`): the notice while it holds new work, else None. A pausable input
        # (one a person sent: a chat message, an interactive prompt) is held when it would start a turn, as
        # `main`'s `_hm_estop_gate` checks each message as it would start and never stops work that runs:
        # `send` refuses it (`OnHold`) when nothing runs, and a queued one is dropped when its turn comes, its
        # row finished, and `held` tells its sender (after `turn.finished` of the turn it waited for).
        self.paused: Callable[[], str | None] = lambda: None
        # What a person queued behind their turn that a dead process lost waits, held, for them (harness 34). A
        # host that cannot tell its people so keeps the old order: it runs on (`assembly.start(hold_behind_lost=)`).
        self.hold_behind_lost = True
        self.held: Callable[[SessionId, RequestId, str], None] | None = None
        # At start, for each conversation whose person's turn a dead process lost: close that turn in the store
        # (`main`'s `close_discarded_turn`), so the next message is not joined to its words (`assembly.start`).
        self.close_lost: Callable[[SessionId], object] = lambda _key: None

    def session(self, key: SessionId) -> SessionLive:
        with self._lock:
            return self._sessions.setdefault(key, SessionLive())

    def running(self, key: SessionId) -> TurnId | None:
        running = self.running_request(key)
        return running[0] if running else None

    def idle(self, key: SessionId) -> bool:
        """No turn runs, nothing waits to run and no summary is being made in *key* in this process."""
        live = self.session(key)
        with live.lock:
            return live.claim is None and not live.inbox and live.compacting is None

    def working(self) -> list[SessionId]:
        """The sessions with a turn running or input waiting to run: what a restart when idle waits for. Input a
        Stop holds waits for its person, not for this process (the hold is stored: the next process holds it too)."""
        with self._lock:
            sessions = list(self._sessions.items())
        busy: list[SessionId] = []
        for key, live in sessions:
            with live.lock:
                if live.claim is not None or live.runnable() is not None:
                    busy.append(key)
        return busy

    def queued(self, key: SessionId) -> tuple[QueuedInput, ...]:
        """The inputs waiting, as `queue.changed` last said them: what no Stop holds, then what is held."""
        live = self.session(key)
        with live.lock:
            return _waiting(live)

    def running_request(self, key: SessionId) -> tuple[TurnId, RequestId] | None:
        """Snapshot a request and its exact turn together for later conditional interruption."""
        live = self.session(key)
        with live.lock:
            return (live.claim.turn, live.claim.job.request) if live.claim else None

    def send(self, params: Send, exists: Callable[[SessionId], bool], *,
             desktop: DesktopRequests | None = None, client: str = "", skill_revision: str = "",
             skill_replay: str | None = None, resolve_skill: Callable[[], str] | None = None,
             pausable: bool = False) -> Receipt:
        from hermes.store.admissions import Intent, Status

        live = self.session(params.session)
        with live.lock:
            duplicate = self._duplicate_locked(live, params, skill_revision, skill_replay)
            if duplicate is not None:
                return duplicate
            if self.closed:
                raise _Closing("the server is shutting down")
            entry = Entry(request=params.request, text=params.text, mode=params.mode, desktop=desktop, client=client,
                          attachments=self.resolve_attachments(tuple(params.attachments)), create=params.create,
                          notice=params.notice, widget=params.widget, instructions=params.instructions,
                          guidance=params.guidance,
                          skill=params.skill, context_paths=params.context_paths, skill_revision=skill_revision,
                          skill_replay=skill_replay, unattended=params.unattended, pausable=pausable)
            if not exists(params.session) and params.create is None and live.claim is None:
                raise KeyError(params.session)
            resent = self._resent_held(params.session, params.request)
            entry.held = (params.hold and live.held) or resent
            if live.claim is None and live.runnable() is None and not entry.held:
                if pausable and (notice := self.paused()) is not None:
                    raise OnHold(notice)
                with self._held_locked(params.session, live):
                    if params.notice and exists(params.session):
                        # No client resends a notice. Store it after acquiring the lease and before
                        # starting the turn so a shutdown in between leaves it for recovery.
                        self.ledger.queue(params.session, params.request, Intent(_INTENT[params.mode]),
                                          _payload(entry))
                    turn = self._start_locked(params.session, live, entry)
                    return Receipt(request=params.request, status="started", turn=turn)
            # A steer joins the running turn: what it leaves undelivered belongs to that work, which
            # `hermes pause` never stops (`main` runs a leftover steer straight after the turn).
            entry.pausable = pausable and params.mode != "steer"
            if params.skill and not skill_revision:
                # A gateway already bound its permission and selection before reaching this queue.
                # An RPC command resolves only after duplicate detection and only if it must wait.
                entry.queued_revision = resolve_skill() if resolve_skill else ""
            if exists(params.session):
                self._admit_waiting_locked(params.session, live)
                admission, _ = self.ledger.queue(params.session, params.request, Intent(_INTENT[params.mode]),
                                                 _payload(entry), skill_revision=entry.queued_revision)
                if admission.status is not Status.QUEUED:
                    return _receipt(params.request, admission, duplicate=True)
                entry.admitted = True
            if params.mode == "interrupt" and self._redirect_locked(live, entry):
                if exists(params.session):
                    self.ledger.finish(admission.id, "redirected")
                turn = live.claim.turn if live.claim else None
                return Receipt(request=params.request, status="redirected", turn=turn)
            if params.mode == "interrupt":
                self._interrupt_locked(params.session, live, None)
            live.inbox.append(entry)
            if entry.held:
                self._holds_changed_locked(params.session, live)
            self._queue_changed_locked(params.session, live)
            if resent:   # what the dead process held, as it was there: seen before, nothing new (no ack)
                return Receipt(request=params.request, status="queued", duplicate=True)
            return Receipt(request=params.request, status="steered" if params.mode == "steer" else "queued")

    def _admit_waiting_locked(self, key: SessionId, live: SessionLive) -> None:
        """Admit, in arrival order, the person's inputs that queued before their conversation had its first row (the
        creating turn was still building its prompt): the ledger keys on the conversation, and from here they wait
        there across a restart like every input queued after it."""
        from hermes.store.admissions import Intent

        for entry in live.inbox:
            if not entry.admitted and entry.note is None and not entry.completion:
                self.ledger.queue(key, entry.request, Intent(_INTENT[entry.mode]), _payload(entry),
                                  skill_revision=entry.queued_revision)
                entry.admitted = True

    def completion(self, key: SessionId) -> None:
        """A notification waits for this conversation (a background delegation's result, a background process's
        completion or watch match): it runs as a turn of its own once the conversation is free, after what was
        queued before it, as `main` puts a completion in the session's queue. One waiting entry stands for every
        notification: its turn runs the oldest, and the engine asks again while more wait. Another process holding
        the conversation runs them there."""
        live = self.session(key)
        with live.lock:
            if self.closed or any(entry.completion for entry in live.inbox):
                return
            entry = Entry(request=RequestId(f"completion-{uuid.uuid4().hex}"), text="", mode="queue",
                          completion=True)
            if live.claim is not None or live.runnable() is not None:
                live.inbox.append(entry)
                return
            try:
                with self._held_locked(key, live):
                    self._start_locked(key, live, entry)
            except (BusyElsewhere, _Closing):
                log.info("a notification for %s waits for the process that holds it", key)

    def note(self, key: SessionId, request: RequestId, text: str, *, diagnostic: bool) -> None:
        """Admit a local scheduled result to the same FIFO as turns. No model call."""
        from hermes.store.admissions import Intent, Status

        live = self.session(key)
        with live.lock, self._held_locked(key, live):
            payload = {"note": True, "text": text, "diagnostic": diagnostic}
            admission, _ = self.ledger.queue(key, request, Intent.QUEUE, payload)
            if admission.status is Status.QUEUED:
                with self._lock:
                    self._orphans.pop((key, request), None)
                self._place_note_locked(key, live, admission)

    def _place_note_locked(self, key: SessionId, live: SessionLive, admission: Admission) -> None:
        if live.claim is not None:
            if not any(entry.request == admission.request for entry in live.inbox):
                live.inbox.append(Entry(RequestId(admission.request), admission.payload["text"], "queue",
                                        note=admission))
        elif (event := self._commit_note(admission)) is not None:
            self.streams.emit(key, event)
            if self._updated_locked(key):
                self.streams.emit(None, ev.SessionsChanged(session=key, change="updated"))

    def _commit_note(self, admission: Admission) -> ev.MessageCommitted | None:
        from hermes.agent import Relayed, UserMessage
        from hermes.agent.conversation import codec
        from hermes.rpc.handlers.records import message_of
        from hermes.store.catalog import Catalog
        from hermes.store.records import MessageRecord

        message = UserMessage((Relayed(admission.payload["text"]),))
        row, metadata = codec.encode_message(message)
        metadata["completion_admission"] = admission.id
        if admission.payload["diagnostic"]:
            metadata["notification_category"] = "diagnostic"
        record = MessageRecord("user", row.content, time.time(), uid=admission.request, api_content=row.api_content,
                               display_kind=row.display_kind, display_metadata=metadata)
        ident = self.ledger.complete_note(admission, record)
        stored = Catalog(self.ledger.db).message(ident) if ident is not None else None
        return ev.MessageCommitted(message=message_of(stored)) if stored is not None else None

    @staticmethod
    def _redirect_locked(live: SessionLive, entry: Entry) -> bool:
        """Give *entry* to the running turn when it is the only thing waiting and the turn takes it."""
        claim = live.claim
        if (claim is None or claim.job.cancel.is_set or live.runnable() is not None or entry.attachments
                or entry.instructions or entry.guidance or entry.skill or entry.context_paths):
            return False
        if not claim.job.redirect(entry.text, entry.request):
            return False
        claim.contributors.append(entry.request)
        return True

    def _duplicate_locked(self, live: SessionLive, params: Send, skill_revision: str,
                          skill_replay: str | None) -> Receipt | None:
        from hermes.store.admissions import Reused

        payload = _payload(params, skill_revision, skill_replay)
        key = (params.session, params.request)
        with self._lock:
            orphan = self._orphans.get(key)
            if orphan is not None:
                if orphan.payload != payload:
                    raise Reused(params.request)
                del self._orphans[key]
        if orphan is not None:   # the original request takes its place now
            return self._adopt_locked(params.session, live, orphan)
        if live.claim is not None and live.claim.job.request == params.request:
            if _payload(live.claim.job) != payload:
                raise Reused(params.request)
            return Receipt(request=params.request, status="started", turn=live.claim.turn, duplicate=True)
        for queued in live.inbox:
            if queued.request == params.request:
                if _payload(queued) != payload:
                    raise Reused(params.request)
                return Receipt(request=params.request, status="queued", duplicate=True)
        stored = self.ledger.retry(params.session, params.request, payload)
        if stored is None:
            # Stored but never marked started: the process died in between. It ran; its outcome is unknown.
            stored_row = self.ledger.stored(params.session, params.request)
            return Receipt(request=params.request, status="unknown", duplicate=True) if stored_row else None
        return _receipt(params.request, stored, duplicate=True)

    def interrupt(self, key: SessionId, turn: TurnId | None, *, hold: bool = False) -> TurnId | None:
        """A person's Stop. With *hold* what is queued is held now (until `resume`, or removed); a steer left over
        is held whatever *hold* says. Input sent after the Stop is not held: it runs before what is."""
        live = self.session(key)
        with live.lock:
            claim = live.claim
            if claim is not None and (turn is None or claim.turn == turn):
                claim.stopped = True
                self._hold_locked(key, live, [e for e in live.inbox if hold or e.mode == "steer"])
                if claim.taken:
                    self._holds_changed_locked(key, live)
            return self._interrupt_locked(key, live, turn)

    def _hold_locked(self, key: SessionId, live: SessionLive, entries: Iterable[Entry]) -> None:
        """Hold the person's inputs among *entries* (a local result and a notification are nobody's: never held)."""
        held = [e for e in entries if e.note is None and not e.completion and not e.held]
        for entry in held:
            entry.held = True
        if held:
            self._holds_changed_locked(key, live)
            self._queue_changed_locked(key, live)

    def resume(self, key: SessionId) -> TurnId | None:
        """Release what a Stop held: it rejoins the queue in the order it arrived, and the oldest input starts now
        when the session is free. None when nothing started (nothing was held, or a turn runs)."""
        live = self.session(key)
        with live.lock:
            if not live.held:
                return None
            for entry in live.inbox:
                entry.held = False
            with self._lock:
                self._unsent_holds.pop(key, None)
            self._holds_changed_locked(key, live)
            try:
                started = self._start_next_locked(key, live)
            finally:
                self._queue_changed_locked(key, live)
            return started

    def _start_next_locked(self, key: SessionId, live: SessionLive) -> TurnId | None:
        """Start the oldest input no Stop holds when the session is free."""
        following = live.runnable()
        if live.claim is not None or following is None or self.closed:
            return None
        with self._held_locked(key, live):
            turn = self._start_locked(key, live, following)
        live.inbox.remove(following)
        return turn

    def _interrupt_locked(self, key: SessionId, live: SessionLive, turn: TurnId | None,
                          stop: Stop | None = None) -> TurnId | None:
        """Stop the running turn (only *turn*, when named); *stop* says why (None: the person, `turn.interrupt` or
        a send that cuts in)."""
        if turn is None and live.compacting is not None:
            live.compacting.set()
        claim = live.claim
        if claim is None or (turn is not None and claim.turn != turn):
            return None
        if claim.job.cancel.is_set:
            return claim.turn  # already stopping: asking again changes nothing
        claim.job.cancel.set(stop or Stop())
        live.generation += 1
        self.streams.emit(key, ev.TurnStopping(turn=claim.turn))
        self._withdraw_locked(key, live, claim)
        return claim.turn

    def unqueue(self, key: SessionId, request: RequestId) -> bool:
        live = self.session(key)
        with live.lock:
            return self._unqueue_locked(key, live, request)

    def cancel_request(self, key: SessionId, request: RequestId) -> bool:
        """Cancel just this input, including a queued input as it becomes the running job.

        A transport may lose the client before it reads TurnStarted. The claim
        and the queue change under the same lock, so no turn ID or event is needed.
        """
        live = self.session(key)
        with live.lock:
            if live.claim is not None and live.claim.job.request == request:
                return self._interrupt_locked(key, live, live.claim.turn) is not None
            return self._unqueue_locked(key, live, request)

    def _unqueue_locked(self, key: SessionId, live: SessionLive, request: RequestId) -> bool:
        if self._acknowledge_lost(key, request):
            self._queue_changed_locked(key, live)
            return True
        for entry in live.inbox:
            if entry.request == request and entry.note is None:
                live.inbox.remove(entry)
                if entry.held:
                    self._holds_changed_locked(key, live)
                admission = self.ledger.find(key, request)
                if admission is not None:
                    self.ledger.finish(admission.id, "cancelled")
                self._queue_changed_locked(key, live)
                return True
        return False

    def prompt_contributors(self, key: SessionId, prompt: PromptId) -> tuple[RequestId, ...] | None:
        """Additional inputs merged into the turn before this specific question opened."""
        live = self.session(key)
        with live.lock:
            pending = live.prompts.get(prompt)
            return pending.contributors if pending else None

    def respond(self, key: SessionId, prompt: PromptId, answer: Answer) -> bool:
        """Whether *answer* closed the prompt."""
        return self.answer(key, prompt, answer)[0]

    def answer(self, key: SessionId, prompt: PromptId, answer: Answer,
               request: RequestId | None = None) -> tuple[bool, ClosedPrompt | None]:
        """(accepted, how it had closed when not). An answer sent again under the *request* that closed the prompt
        is accepted again: its first reply was lost."""
        live = self.session(key)
        with live.lock:
            pending = live.prompts.get(prompt)
            if pending is None:
                closed = live.closed.get(prompt)
                if closed is not None and request is not None and closed.request == request:
                    return True, None
                return False, closed
            if pending.prompt.kind != answer.kind:
                raise ValueError(f"a {pending.prompt.kind} prompt takes a {pending.prompt.kind} answer")
            if (isinstance(pending.prompt, ApprovalPrompt) and isinstance(answer, ApprovalAnswer)
                    and answer.decision not in pending.prompt.choices):
                raise DecisionNotOffered("This decision was not offered on the approval prompt.")
            del live.prompts[prompt]
            accepted = pending.close(answer)
            closed = self._prompt_closed_locked(key, live, prompt, "answered" if accepted else "withdrawn",
                                                None if accepted else "late", request if accepted else None)
            return accepted, None if accepted else closed

    def _prompt_closed_locked(self, key: SessionId, live: SessionLive, prompt: PromptId,
                              outcome: Literal["answered", "withdrawn", "expired"],
                              reason: ev.WithdrawReason | None = None,
                              request: RequestId | None = None) -> ClosedPrompt:
        """Every client hears the prompt closed (`prompt.closed`); how it closed is kept for a late answer."""
        closed = live.closed[prompt] = ClosedPrompt(outcome, reason, request)
        while len(live.closed) > CLOSED_KEPT:
            del live.closed[next(iter(live.closed))]
        self.streams.emit(key, ev.PromptClosed(prompt=prompt, outcome=outcome, reason=reason))
        return closed

    def lock_answer(self, key: SessionId, prompt: PromptId, question: str, answer: ClarifyValue) -> tuple[bool, bool]:
        """One question of a clarify prompt answered on its own (`main`'s clarify.lock): it stands however the
        prompt closes, and the last one closes it answered. (accepted, closed); not accepted when the prompt had
        closed. Raises ValueError for a prompt that is no clarify or a question it does not ask."""
        live = self.session(key)
        with live.lock:
            pending = live.prompts.get(prompt)
            if pending is None:
                return False, False
            if not isinstance(pending.prompt, ClarifyPrompt):
                raise ValueError(f"a {pending.prompt.kind} prompt is answered whole (turn.respond)")
            asked = [q.id for q in pending.prompt.questions]
            if question not in asked:
                raise ValueError(f"the prompt asks no question {question!r}")
            pending.locked[question] = answer
            self.streams.emit(key, ev.PromptProgress(prompt=prompt, question=question, answer=answer))
            if any(q not in pending.locked for q in asked):
                return True, False
            del live.prompts[prompt]
            accepted = pending.close(ClarifyAnswer(answers={}))
            self._prompt_closed_locked(key, live, prompt, "answered" if accepted else "withdrawn",
                                       None if accepted else "late")
            return True, True

    def withdraw(self, key: SessionId, prompt: PromptId, *, undelivered: bool = False) -> bool:
        """The person moved on without answering (a chat's message that is no answer): the question closes
        unanswered, as when its asker stops waiting. *undelivered*: the surface cannot show it (a secret in a
        chat), and the asker is told so at once. False when it was already closed."""
        live = self.session(key)
        with live.lock:
            pending = live.prompts.pop(prompt, None)
            if pending is None:
                return False
            pending.close("undelivered" if undelivered else "withdrawn")
            self._prompt_closed_locked(key, live, prompt, "withdrawn", "undelivered" if undelivered else "cancelled")
            return True

    def _idle_lease(self, key: SessionId, live: SessionLive) -> Held | None:
        if live.claim is not None or live.runnable() is not None or live.compacting is not None:
            raise Busy(key)
        if self.leases is None or live.lease is not None:
            return None
        lease = self.leases.take(key)
        if lease is None:
            raise BusyElsewhere(key, self.leases.holder(key))
        return lease

    @contextmanager
    def compacting(self, key: SessionId) -> Generator[Cancel]:
        """Keep the cross-process lease during a model call. Leave the lock free for Stop."""
        from hermes.model import Cancel

        live = self.session(key)
        done = threading.Event()
        cancel = Cancel()
        with live.lock:
            if self.closed:
                raise _Closing("the server is shutting down")
            lease = self._idle_lease(key, live)
            live.compacting = cancel
            with self._lock:
                self._summaries.add(done)
        try:
            yield cancel
        finally:
            with live.lock:
                live.compacting = None
                if lease is not None:
                    lease.release()
            with self._lock:
                self._summaries.remove(done)
                done.set()

    def exclusive[T](self, key: SessionId, change: Callable[[], tuple[T, ev.Event | None]]) -> T:
        """Run *change* while the session is idle here and in every other process (its busy lease
        held), so no turn starts under it; emit the event it returns, in the same locked step, and the
        session's new header. Raises `Busy` while a turn runs or inputs wait, `BusyElsewhere`."""
        live = self.session(key)
        with live.lock:
            lease = self._idle_lease(key, live)
            try:
                result, event = change()
            finally:
                if lease is not None:
                    lease.release()
            if event is not None:
                self.streams.emit(key, event)
                if self._updated_locked(key):
                    self.streams.emit(None, ev.SessionsChanged(session=key, change="updated"))
            return result

    def orphans(self) -> None:
        """At start: inputs a dead process started have an unknown outcome; the inputs it queued
        wait to be adopted, by their resend (a host that kept them resends them in the order they
        arrived) or by `recover`."""
        # A turn another live server still runs is not lost: its lease is held (a second window's backend, a
        # one-shot beside a gateway); only a server that died lets its leases go.
        people = [a for a in self.ledger.abandon_started(self.epoch)
                  if a.payload.get("completion") is not True and a.payload.get("note") is not True
                  and not self._running_elsewhere(stored_session_id(a.session))]
        lost = {a.session for a in people}
        found = {(SessionId(a.session), RequestId(a.request)): a for a in self.ledger.queued()}
        holds = self.ledger.holds()
        # A person's turn lost with the dead process: what was queued behind it waits for them (harness 34; `main`
        # pauses the session's queue behind a lost turn) instead of running at boot behind a turn nobody saw end.
        for key in lost if self.hold_behind_lost else ():
            behind = {request for (session, request) in found if session == key}
            if behind - holds.get(key, frozenset()):
                holds[key] = frozenset(holds.get(key, frozenset()) | behind)
                self.ledger.hold(key, holds[key])
        unacknowledged: dict[SessionId, list[tuple[AdmissionId, LostInput]]] = {}
        for admission in self.ledger.lost():
            if (admission.payload.get("completion") is not True and admission.payload.get("note") is not True
                    and not self._running_elsewhere(stored_session_id(admission.session))):
                unacknowledged.setdefault(stored_session_id(admission.session), []).append(
                    (admission.id, self._lost_input(admission)))
        with self._lock:
            self._orphans, self._holds = found, holds
            self._unsent_holds = {key: set(held) - {request for session, request in found if session == key}
                                  for key, held in holds.items()}
            self._lost = {stored_session_id(a.session): RequestId(a.request) for a in people}
            self._lost_inputs = unacknowledged
        for key in {stored_session_id(a.session) for a in people}:
            self.close_lost(key)

    def _running_elsewhere(self, key: SessionId) -> bool:
        """Another live server holds *key*'s lease (asked at start, before this one takes any)."""
        return self.leases is not None and self.leases.held(key)

    def _lost_input(self, admission: Admission) -> LostInput:
        """A lost admission as the wire shows it: its words, and the files it named that are still here."""
        text = admission.payload.get("text")
        try:
            attachments = self.resolve_attachments(tuple(admission.payload.get("attachments", ())))
        except (Fail, OSError, TypeError, ValueError, OverflowError):
            attachments = ()
        return LostInput(request=RequestId(admission.request), text=text if isinstance(text, str) else "",
                         attachments=attachments)

    def lost_inputs(self, key: SessionId) -> tuple[LostInput, ...]:
        """The session's inputs whose turn a dead process lost, oldest first, until each is acknowledged (harness
        34: a client reopening the conversation shows them; `unqueue` acknowledges one)."""
        with self._lock:
            return tuple(lost for _admission, lost in self._lost_inputs.get(key, ()))

    def _acknowledge_lost(self, key: SessionId, request: RequestId) -> bool:
        """Settle a lost input the person let go (`main`'s `prompt.resolve_unknown`: the row ends interrupted and
        is never run again). False when *request* is not one."""
        with self._lock:
            kept = self._lost_inputs.get(key, [])
            found = next((admission for admission, lost in kept if lost.request == request), None)
            if found is None:
                return False
            self._lost_inputs[key] = [(a, lost) for a, lost in kept if a != found]
        self.ledger.finish(found, "interrupted")
        return True

    def lost(self) -> dict[SessionId, RequestId]:
        """Each session whose person's turn the dead process lost (found at start, `orphans`), and that turn's
        request (the newest, when it lost more than one): a host tells the person, who decides whether to run it
        again (harness 34)."""
        with self._lock:
            return dict(self._lost)

    def recover(self) -> None:
        """Run every input a dead process queued that no resend has adopted yet, oldest first. Each stays an orphan
        until its own adoption, so a holds write meanwhile keeps what the dead process held of it."""
        with self._lock:
            left = list(self._orphans.items())
        for (key, request), admission in left:
            live = self.session(key)
            with live.lock:
                with self._lock:
                    if self._orphans.pop((key, request), None) is None:
                        continue   # a resend adopted it meanwhile
                try:
                    self._adopt_locked(key, live, admission)
                except (Busy, BusyElsewhere):
                    log.info("queued input %s of %s waits: the session is busy", admission.request, key)

    def _adopt_locked(self, key: SessionId, live: SessionLive, admission: Admission) -> Receipt:
        request = RequestId(admission.request)
        if self.ledger.stored(key, admission.request):  # the dead process stored it, then died
            self.ledger.finish(admission.id, "unknown")
            return Receipt(request=request, status="unknown", duplicate=True)
        payload = admission.payload
        if payload.get("completion") is True:   # the notification stays with its source; the next open runs it
            self.ledger.finish(admission.id, "unknown")
            return Receipt(request=request, status="done", duplicate=True)
        if payload.get("note") is True:
            with self._held_locked(key, live):
                self._place_note_locked(key, live, admission)
            return Receipt(request=request, status="queued" if live.claim else "done", duplicate=True)
        try:
            attachments = self.resolve_attachments(tuple(payload.get("attachments", ())))
        except (Fail, OSError, TypeError, ValueError, OverflowError):  # absent upload or invalid metadata
            log.warning("queued input %s of %s names a missing attachment", admission.request, key)
            self.ledger.finish(admission.id, "failed")
            return Receipt(request=request, status="done", duplicate=True)
        origin = payload.get("widget")
        widget = WidgetOrigin(identity=origin["identity"], message=MessageId(origin["message"])) if (
            isinstance(origin, dict) and isinstance(origin.get("identity"), str)
            and isinstance(origin.get("message"), str)) else None
        entry = Entry(request=request, text=payload.get("text", ""), widget=widget,
                      mode=_MODES.get(admission.intent.value, "queue"), attachments=attachments,
                      notice=payload.get("notice") is True, instructions=payload.get("instructions", ""),
                      guidance=payload.get("guidance", ""),
                      skill=payload.get("skill") is True, context_paths=tuple(payload.get("context_paths", ())),
                      skill_revision=payload.get("skill_revision", ""), skill_replay=payload.get("skill_replay"),
                      unattended=payload.get("unattended") is True,
                      queued_revision=admission.skill_revision or "",
                      held=admission.request in self._holds.get(key, frozenset()), admitted=True)
        if live.claim is None and live.runnable() is None and not entry.held:
            with self._held_locked(key, live):
                turn = self._start_locked(key, live, entry)
                return Receipt(request=request, status="started", turn=turn, duplicate=True)
        live.inbox.append(entry)
        self._queue_changed_locked(key, live)
        return Receipt(request=request, status="queued", duplicate=True)

    def close(self) -> None:
        """Shutting down: start no more turns and stop the running ones. Queued inputs stay in the
        ledger, so the next process runs them."""
        with self._lock:
            self.closed = True
            sessions = list(self._sessions.items())
        for key, live in sessions:
            with live.lock:
                self._interrupt_locked(key, live, None, Stop.by(StopIssuer.SHUTDOWN, "the server is shutting down"))

    def aside(self, key: SessionId, work: Callable[[], None]) -> None:
        """Run *work* beside the conversation's turns (`/btw`'s side question) on a thread this server
        owns: `join` waits for it like a turn. Raises `_Closing` once the server is shutting down."""
        def counted() -> None:
            try:
                work()
            finally:
                with self._lock:
                    self._asides -= 1

        def started() -> None:   # `_spawn` calls these under the lock
            self._asides += 1

        def failed() -> None:
            self._asides -= 1

        self._spawn(f"aside-{key}", counted, started, failed)

    def side_jobs(self) -> int:
        """How many side jobs (`aside`: `/btw`, `/bg`) are still running (`main`'s gateway async jobs)."""
        with self._lock:
            return self._asides

    def _spawn(self, name: str, work: Callable[[], None], started: Callable[[], None],
               failed: Callable[[], None]) -> None:
        """Start *work* on a thread this server owns (`join` and `close` wait for it), in the caller's
        context: a host serving several profiles binds each one's home there, so its log records reach
        that profile's own files. Registered and started under the lock `close` and `join` take, so
        neither misses it; *started* runs just before it starts, *failed* if it could not start."""
        from hermes.core.home import carry

        thread = threading.Thread(target=carry(work), name=name, daemon=True)
        with self._lock:
            if self.closed:
                raise _Closing("the server is shutting down")
            started()
            try:
                thread.start()
            except BaseException:
                failed()
                raise
            self._threads = {t for t in self._threads if t.is_alive()} | {thread}

    def join(self, timeout: float | None = None) -> None:
        """Wait for running turns and manual summaries (tests and shutdown)."""
        deadline = None if timeout is None else time.monotonic() + timeout
        while True:
            with self._lock:
                threads = [t for t in self._threads if t.is_alive()]
                summary = next(iter(self._summaries), None)
            if not threads and summary is None:
                return
            remaining = None if deadline is None else max(0.0, deadline - time.monotonic())
            if summary is not None:
                summary.wait(remaining)
            else:
                threads[0].join(remaining)
            if deadline is not None and time.monotonic() >= deadline:
                return

    # Turn lifecycle.

    @contextmanager
    def _held_locked(self, key: SessionId, live: SessionLive) -> Generator[None]:
        """Keep the lease only if a running turn takes responsibility for it."""
        if live.compacting is not None:
            raise Busy(key)
        if self.closed:
            raise _Closing("the server is shutting down")
        if live.lease is None and self.leases is not None:
            live.lease = self.leases.take(key)
            if live.lease is None:
                raise BusyElsewhere(key, self.leases.holder(key))
        try:
            yield
        finally:
            live.release_if_idle()

    def _start_locked(self, key: SessionId, live: SessionLive, entry: Entry) -> TurnId:
        from hermes.model import Cancel  # the model package loads with the first turn, not before `hello`

        turn = TurnId(uuid.uuid4().hex)
        job = Job(session=key, request=entry.request, text=entry.text, turn=turn, cancel=Cancel(),
                  attachments=entry.attachments, create=entry.create, notice=entry.notice,
                  widget=entry.widget, instructions=entry.instructions, guidance=entry.guidance, skill=entry.skill,
                  desktop=entry.desktop, client=entry.client,
                  skill_revision=entry.skill_revision, skill_replay=entry.skill_replay,
                  queued_revision=entry.queued_revision, context_paths=entry.context_paths,
                  unattended=entry.unattended, completion=entry.completion)
        claim = Claim(turn=turn, job=job, generation=live.generation)
        def claimed() -> None:
            live.claim = claim

        def unclaimed() -> None:
            live.claim = None

        self._spawn(f"turn-{key}", lambda: self._run(key, live, claim, entry), claimed, unclaimed)
        return turn

    def _run(self, key: SessionId, live: SessionLive, claim: Claim, entry: Entry) -> None:
        started = time.time()
        host = TurnHost(self, key, live, claim, entry)
        try:
            if entry.skill and not entry.skill_revision and entry.queued_revision == "":
                words = "Cannot verify the queued skill. Resend the command to use it."
                ended = Ended("failed", words, ev.InputUnavailable(input="skill", message=words))
            else:
                ended = self.engine.run(claim.job, host)
        except Exception as error:
            log.exception("turn %s of %s failed", claim.turn, key)
            words = str(error) or type(error).__name__
            ended = Ended("failed", words, ev.TurnCrashed(message=words))
        if claim.job.cancel.is_set and ended.outcome == "answered":
            ended = Ended("interrupted")
        self._finish(key, live, claim, ended, host)
        if ended.outcome == "answered" and self.after_answered is not None and not self.closed \
                and not _silent(claim):
            self.after_answered(key, started)

    def _finish(self, key: SessionId, live: SessionLive, claim: Claim, ended: Ended, host: TurnHost) -> None:
        with live.lock:
            self._withdraw_locked(key, live, claim)
            admission = claim.admission
            if admission is None:  # it failed before its input was stored: a queued row must not run again
                queued = self.ledger.find(key, claim.job.request)
                admission = queued.id if queued is not None and queued.status.value == "queued" else None
            if admission is not None:
                # A turn this server's shutdown stopped ended, but nobody stopped it: `shutdown`, not `interrupted`
                # (main's owner_stopped), so a teammate waiting on it is not told it was cancelled.
                stopped = ended.outcome == "interrupted" and self.closed
                self.ledger.finish(admission, "shutdown" if stopped else ended.outcome)
            if live.claim is claim:
                live.claim = None
            notes, held = [], []
            while live.claim is None and not self.closed and (head := live.runnable()) is not None:
                if note := head.note:
                    live.inbox.remove(head)
                    try:
                        if (event := self._commit_note(note)) is not None:
                            notes.append(event)
                    except Exception:  # its ledger row stays queued for recovery
                        log.exception("could not write queued completion %s of %s", note.request, key)
                elif head.pausable and (notice := self.paused()) is not None:
                    held.append((self._drop_held_locked(key, live, head), notice))
                else:
                    break   # what a person's Stop holds is never the head here: no pause drops it
            following = live.runnable() if live.claim is None and not self.closed else None
            if following is None:
                # Released before `turn.finished` goes out: a client told the turn ended may send
                # through another process at once.
                live.release_if_idle()
            if not _silent(claim):
                self.streams.emit(key, ev.TurnFinished(turn=claim.turn, request=claim.job.request,
                                                       outcome=ended.outcome, error=ended.error, usage=host.total,
                                                       failure=ended.failure, stopped_by=_stopped_by(ended, claim),
                                                       withheld=ended.withheld))
            for event in notes:
                self.streams.emit(key, event)
            if self._updated_locked(key) and notes:
                self.streams.emit(None, ev.SessionsChanged(session=key, change="updated"))
            if held:
                self._queue_changed_locked(key, live)
                for request, notice in held:
                    if self.held is not None:
                        self.held(key, request, notice)
            if following is not None:
                try:
                    self._start_locked(key, live, following)
                except _Closing:
                    return  # The next process adopts the still-queued ledger row.
                finally:
                    live.release_if_idle()
                live.inbox.remove(following)
                self._queue_changed_locked(key, live)

    def _drop_held_locked(self, key: SessionId, live: SessionLive, entry: Entry) -> RequestId:
        """The pausable input next to run while `hermes pause` holds new work: taken out, its row finished so no
        restart runs it."""
        live.inbox.remove(entry)
        queued = self.ledger.find(key, entry.request)
        if queued is not None and queued.status.value == "queued":
            self.ledger.finish(queued.id, "held")
        return entry.request

    def updated(self, key: SessionId) -> None:
        """The session's header changed outside a turn's lifecycle (a title arrived): tell its
        followers, and the session list."""
        live = self.session(key)
        with live.lock:
            if self._updated_locked(key):
                self.streams.emit(None, ev.SessionsChanged(session=key, change="updated"))

    def _updated_locked(self, key: SessionId) -> bool:
        session = self.describe(key)
        if session is not None:
            self.streams.emit(key, ev.SessionUpdated(session=session))
        return session is not None

    def _withdraw_locked(self, key: SessionId, live: SessionLive, claim: Claim) -> None:
        for prompt_id, pending in list(live.prompts.items()):
            if pending.claim is claim:
                del live.prompts[prompt_id]
                pending.close("withdrawn")
                self._prompt_closed_locked(key, live, prompt_id, "withdrawn", "turn_ended")

    def _queue_changed_locked(self, key: SessionId, live: SessionLive) -> None:
        """The inputs waiting, in the order they will run: what no Stop holds, then what is held (in arrival order
        each)."""
        self.streams.emit(key, ev.QueueChanged(queue=_waiting(live), held=live.held, lost=self.lost_inputs(key)))

    def _resent_held(self, key: SessionId, request: RequestId) -> bool:
        """Whether *request* is a resend of an input a dead process's Stop held that only its host kept (a steer sent
        before the session's row existed): it waits, held, as it did there, instead of running by itself."""
        with self._lock:
            kept = self._unsent_holds.get(key)
            if kept is None or request not in kept:
                return False
            kept.discard(request)
            return True

    def _holds_changed_locked(self, key: SessionId, live: SessionLive) -> None:
        """Store which of the session's inputs are held, so a restart holds them too: those waiting here, the steers
        a turn a person stopped has taken, and what a dead process held of the inputs not adopted yet
        (`formal/held_queue`)."""
        held = {e.request for e in live.inbox if e.held}
        if live.claim is not None and live.claim.stopped:
            held |= live.claim.taken.keys()
        with self._lock:
            before = self._holds.get(key, frozenset())
            kept = self._unsent_holds.get(key, set())
            held = frozenset(held | {request for request in before
                                     if (key, request) in self._orphans or request in kept})
            if before == held:
                return
            self._holds[key] = held
        self.ledger.hold(key, held)


def _waiting(live: SessionLive) -> tuple[QueuedInput, ...]:
    """A session's inputs in the order they will run (what no Stop holds, then what is held; arrival order each).
    Under `live.lock`."""
    shown = [e for e in live.inbox if e.note is None and not e.completion]
    return tuple(QueuedInput(request=e.request, text=e.text, mode=e.mode, attachments=e.attachments, held=e.held)
                 for e in sorted(shown, key=lambda e: e.held))


def _silent(claim: Claim) -> bool:
    """A notification's turn that found nothing to run (never began): no turn to announce or end on the wire."""
    return claim.job.completion and claim.admission is None


def _receipt(request: RequestId, admission: Admission, *, duplicate: bool) -> Receipt:
    match admission.status.value:
        case "queued" | "started" | "unknown" as status:
            return Receipt(request=request, status=status, duplicate=duplicate)
        case _:
            return Receipt(request=request, status="done", duplicate=duplicate)


class TurnHost:
    """The registry's side of one running turn. Deltas of a turn that was told to stop are
    dropped (a Stop the user saw is not followed by more streamed text); stored rows and the
    turn's end still go out, because they are what the transcript now holds."""

    def __init__(self, live: Live, key: SessionId, session: SessionLive, claim: Claim, entry: Entry) -> None:
        self.live, self.key, self.session, self.claim, self.entry = live, key, session, claim, entry
        self.total = Usage()
        self._offsets: dict[tuple[MessageId, str], int] = {}
        self._tool_clock: dict[ToolCallId, float] = {}   # a call's start (monotonic), for its duration

    def _emit(self, event: ev.Event) -> None:
        with self.session.lock:
            self.live.streams.emit(self.key, event)

    def begin(self, user: Message, created: bool) -> None:
        """The engine stored the user row (its uid is the request id): mark the input started, then
        announce the turn."""
        from hermes.store.admissions import Intent

        job = self.claim.job
        admission, _ = self.live.ledger.begin(job.session, job.request, Intent(_INTENT[self.entry.mode]),
                                              _payload(self.entry), epoch=self.live.epoch,
                                              generation=self.claim.generation)
        self.claim.admission = admission.id
        with self.session.lock:
            self.live._admit_waiting_locked(self.key, self.session)   # the conversation's row exists from here
            self.live.streams.emit(self.key, ev.TurnStarted(turn=job.turn, request=job.request, message=user))
            if created:
                self.live.streams.emit(None, ev.SessionsChanged(session=job.session, change="created"))

    def message_started(self, message: MessageId) -> None:
        """The engine is requesting a reply that will be stored under *message*."""
        self._emit(ev.MessageStarted(turn=self.claim.turn, message=message))

    def text(self, message: MessageId, delta: str) -> None:
        self._delta(message, delta, "text")

    def reasoning(self, message: MessageId, delta: str) -> None:
        self._delta(message, delta, "reasoning")

    def _delta(self, message: MessageId, delta: str, kind: str) -> None:
        if not delta or self.claim.job.cancel.is_set:
            return
        offset = self._offsets.get((message, kind), 0)
        self._offsets[(message, kind)] = offset + len(delta)
        event = (ev.TextDelta if kind == "text" else ev.ReasoningDelta)(message=message, offset=offset, text=delta)
        self._emit(event)

    def tool_started(self, message: MessageId, call: ToolCallId, name: str, arguments: str, preview: str | None = None,
                     labels: tuple[ToolLabel, ...] = ()) -> None:
        self._tool_clock[call] = time.monotonic()
        self._emit(ev.ToolStarted(turn=self.claim.turn, message=message, call=call, name=name, arguments=arguments,
                                  preview=preview, labels=labels, started_at=round(time.time(), 3)))

    def tool_progress(self, call: ToolCallId, text: str) -> None:
        if not self.claim.job.cancel.is_set:
            self._emit(ev.ToolProgress(call=call, text=text))

    def tool_finished(self, call: ToolCallId, end: ToolEnd, result: MessageId,
                      refused_by: RefusedBy | None = None) -> None:
        began = self._tool_clock.pop(call, None)
        took = None if began is None else round(time.monotonic() - began, 3)
        self._emit(ev.ToolFinished(call=call, is_error=end != "succeeded", result=result, end=end, duration_s=took,
                                   refused_by=refused_by))

    def committed(self, message: Message) -> None:
        self._emit(ev.MessageCommitted(message=message, turn=self.claim.turn))

    def phase(self, phase: TurnPhase) -> None:
        self._emit(ev.TurnPhaseChanged(turn=self.claim.turn, phase=phase))

    def usage(self, usage: Usage) -> None:
        total = self.total
        self.total = Usage(input_tokens=total.input_tokens + usage.input_tokens,
                           output_tokens=total.output_tokens + usage.output_tokens,
                           cache_read_tokens=total.cache_read_tokens + usage.cache_read_tokens,
                           cache_write_tokens=total.cache_write_tokens + usage.cache_write_tokens,
                           reasoning_tokens=total.reasoning_tokens + usage.reasoning_tokens,
                           api_calls=total.api_calls + usage.api_calls,
                           context_tokens=usage.context_tokens or total.context_tokens,
                           prompt_tokens=usage.prompt_tokens or total.prompt_tokens,
                           model_seconds=total.model_seconds + usage.model_seconds)

    def notice(self, level: Literal["info", "warning", "error"], text: str) -> None:
        self._emit(ev.Notice(id=NoticeId(uuid.uuid4().hex), level=level, text=text))

    def open_prompt(self, prompt: Callable[[PromptId], Prompt], settle: Settle) -> PromptId | None:
        """Put a question to the user. `turn.respond` (any client) settles it with the answer; a
        stop or the turn's end withdraws it; an approval nobody answers by its `expires_at` expires.
        None when the turn is already stopping."""
        prompt_id = PromptId(uuid.uuid4().hex)
        pending = Pending(prompt=prompt(prompt_id), claim=self.claim, settle=settle)
        expires = getattr(pending.prompt, "expires_at", None)
        with self.session.lock:
            if self.claim.job.cancel.is_set:
                return None
            pending.contributors = tuple(self.claim.contributors)
            self.session.prompts[prompt_id] = pending
            self.live.streams.emit(self.key, ev.PromptOpened(prompt=pending.prompt))
            if expires is not None:
                pending.timer = threading.Timer(max(0.0, expires - time.time()), self._expire, (prompt_id,))
                pending.timer.daemon = True
                pending.timer.start()
        return prompt_id

    def _expire(self, prompt: PromptId) -> None:
        with self.session.lock:
            pending = self.session.prompts.pop(prompt, None)
            if pending is not None:
                pending.close("expired")
                self.live._prompt_closed_locked(self.key, self.session, prompt, "expired")

    def close_prompt(self, prompt: PromptId, reason: ev.WithdrawReason = "cancelled") -> None:
        """The asker stopped waiting (*reason*): withdraw the card if it is still open."""
        with self.session.lock:
            pending = self.session.prompts.pop(prompt, None)
            if pending is not None:
                if pending.timer is not None:
                    pending.timer.cancel()
                self.live._prompt_closed_locked(self.key, self.session, prompt, "withdrawn", reason)

    def take_steer(self) -> SteerInput | None:
        """At a tool boundary: the inbox head, if it is a steer, is handed to this turn with its files. It stays
        admitted as queued until it lands (`steer_landed`) or comes back (`steers_returned`), so a
        crash in between runs it as a turn of its own instead of losing it."""
        with self.session.lock:
            entry = self.session.runnable()
            if self.claim.job.cancel.is_set or entry is None or entry.mode != "steer":
                return None
            self.session.inbox.remove(entry)
            self.claim.taken[entry.request] = entry
            self.live._queue_changed_locked(self.key, self.session)
            return SteerInput(entry.request, entry.text, entry.attachments)

    def steer_landed(self, request: RequestId) -> None:
        """The steer is stored in this turn's transcript."""
        with self.session.lock:
            if self.claim.taken.pop(request, None):
                self.claim.contributors.append(request)
        admission = self.live.ledger.find(self.key, request)
        if admission is not None:
            self.live.ledger.finish(admission.id, "steered")

    def session_changed(self) -> None:
        self.live.updated(self.key)

    def steers_returned(self, steers: Iterable[SteerInput]) -> None:
        """Steers the turn ended before delivering go back to the head of the inbox, in order: the
        next turn starts with them (after a person's Stop they are held). They belong to the running work, which
        `hermes pause` never stops (`main` runs a leftover steer straight after the turn, past its gate)."""
        with self.session.lock:
            entries = [replace(self.claim.taken.pop(steer.request), pausable=False)
                       for steer in steers if steer.request in self.claim.taken]
            if not entries:
                return
            self.session.inbox.extendleft(reversed(entries))
            if self.claim.stopped:   # a person's Stop: they wait, never a turn of their own
                self.live._hold_locked(self.key, self.session, entries)
            self.live._queue_changed_locked(self.key, self.session)


def _stopped_by(ended: Ended, claim: Claim) -> ev.StoppedBy:
    """Who stopped an interrupted turn: what its engine says (the agent's own stop: a watchdog, a profile change), else
    the issuer of the stop this registry set (a person when none is named); `nobody` for any other outcome."""
    if ended.outcome != "interrupted":
        return "nobody"
    if ended.stopped_by != "nobody":
        return ended.stopped_by
    stop = claim.job.cancel.stop
    return "user" if stop is None or stop.issuer is None else stop.issuer.value
