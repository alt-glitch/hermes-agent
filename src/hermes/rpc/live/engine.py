"""The turn engine: `hermes.agent.Session` driven for the live registry (`live.sessions`).

One `Session` per conversation stays open between turns, so a turn costs no re-assembly; it is
resumed again when the store holds rows it did not write (another process ran a turn) or when the
session's model was changed. As `main`'s gateway keeps its agents (`agent.agent_cache`), at most `max_size` (128)
idle ones are kept, the least recently used closed first, and one idle past `idle_ttl_secs` (an hour) is closed
when the engine next opens or finishes one. The agent's events become the host's calls in the wire's terms
(`_Relay`); an interrupt reaches the agent through the job's cancel hook.

Identity: the wire's message id is the stored `messages.message_uid`. The user row is stored under
the request id (`run_turn(uid=)`), a reply under the uid its `MessageStarted` announced, a steer
under its request id (`steer(uid=)`; steers joined into one row carry the first one's, and
`SteersLanded` names them all), a redirect's correction under its request id.

Questions: the agent hands each one to the host as an `OpenQuestion` handle (`QuestionOpened`); it
becomes a `prompt.opened`, and `turn.respond` answers the handle. The session's `ask` callable is a
no-op, because the event carries everything and an answer comes later from another thread.
"""

import json
import logging
import os
import threading
import time
from collections import OrderedDict, deque
from collections.abc import Callable, Generator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from functools import cached_property, partial
from pathlib import Path
from typing import TYPE_CHECKING, Literal

from hermes import plugins
from hermes.agent import (
    Approval,
    ApprovalReply,
    Attendance,
    Clarify,
    ClarifyReply,
    Compacted,
    CompactionReport,
    EndReason,
    Event,
    MemoryUnavailable,
    MessageStarted,
    NoReply,
    OpenQuestion,
    Outcome,
    QuestionClosed,
    QuestionOpened,
    ReasoningDelta,
    Relayed,
    Reply,
    Retrying,
    RowStored,
    Secret,
    SecretReply,
    Session,
    SessionOptions,
    SteersLanded,
    TextDelta,
    ToolFinished,
    ToolProgress,
    ToolStarted,
    TurnEnded,
    TurnResult,
    Upload,
    UsageReported,
    UserMessage,
    failures,
    local_chat,
    titles,
)
from hermes.agent.compaction.partial import Preview
from hermes.agent.notices import Kind, Notice, model_switched
from hermes.core import ids, owner
from hermes.core.background import OutputChunk, Process, ProcId
from hermes.core.config.store import ConfigStore
from hermes.core.config.views import AgentAgentCacheSection, ModelSection
from hermes.core.delegation import Delegation
from hermes.core.metrics import DISCARD, Recorder
from hermes.core.program import Program
from hermes.model import Cancel, Cancelled, context_window, supported_efforts
from hermes.model.cancel import Stop
from hermes.model.credentials.providers import display_name
from hermes.model.runtimes import left_out_notice
from hermes.rpc import events as ev
from hermes.rpc import prompt_context
from hermes.rpc.device import DeviceRoutes
from hermes.rpc.events import TurnOutcome, WithdrawReason
from hermes.rpc.handlers import config_files
from hermes.rpc.handlers.attachments import Attachments
from hermes.rpc.handlers.records import refused_by, tool_end, transcript_message
from hermes.rpc.live.sessions import Ended, Host, Job, SteerInput, Unanswered, Unfinished
from hermes.rpc.methods import NewSession
from hermes.rpc.types import (
    Answer,
    ApprovalAnswer,
    ApprovalPrompt,
    Attachment,
    ClarifyAnswer,
    ClarifyPrompt,
    ClarifyQuestion,
    Message,
    MessageId,
    Prompt,
    PromptId,
    RequestId,
    SecretAnswer,
    SecretPrompt,
    SessionId,
    SessionInfo,
    ToolCallId,
    ToolGroup,
    ToolLabel,
    TurnId,
    Usage,
)
from hermes.slash.skills import load_invocation, skill_revision
from hermes.store import inbox, lineage
from hermes.store.delegations import DelegationLedger
from hermes.tools import shell_hooks
from hermes.tools.exec import follow_process, process_history, process_values, stop_process
from hermes.tools.exec.processes import orphaned

if TYPE_CHECKING:
    from hermes_plugin.hooks import Client

    from hermes.core.home import Home
    from hermes.rpc.methods import ControlChild
    from hermes.store.catalog import Catalog
    from hermes.tools import ConversationState
    from hermes.tools.bots.message import BotDoor
    from hermes.tools.mcp import Hub
    from hermes.tools.toolsets import Selection

log = logging.getLogger("hermes.rpc.agent")

MAX_OPEN = 128          # conversations kept open, idle (`main`'s _AGENT_CACHE_MAX_SIZE)
IDLE_TTL_S = 3600.0     # how long an idle one stays open (`main`'s _AGENT_CACHE_IDLE_TTL_SECS)
# An error of the agent's own ends a turn `main` counts as not failed: its words are the turn's reply (stored, shown).
_OUTCOMES: dict[str, TurnOutcome] = {"answer": "answered", "model_error": "failed", "budget": "budget",
                                     "truncated": "truncated", "interrupted": "interrupted", "refused": "failed",
                                     "error": "answered"}


def _unavailable(what: Literal["attachment", "skill", "context"], words: str) -> Ended:
    return Ended("failed", words, ev.InputUnavailable(input=what, message=words))


def _words(result: TurnResult) -> str | None:
    """`turn.finished.error`: what the user is told beside the turn's end; none after an error of the agent's own,
    whose words are its reply (already stored). A reply that is only `main`'s explainer line (a turn that ended with
    nothing to say: `(empty)` stored) is said here, as `main`'s clients show it as the reply."""
    if result.reason is EndReason.ERROR:
        return None
    return result.notice or result.error or (result.text if failures.only_explainer(result.text) else None)


def _model_failed(result: TurnResult) -> ev.ModelFailed | None:
    """The agent's classified model failure as the wire's value (None for every turn that did not fail on it)."""
    failure, route = result.failure, result.failed_on
    if failure is None or route is None:
        return None
    return ev.ModelFailed(reason=failure.reason, message=failure.message, provider=route.provider, model=route.model,
                          status=failure.status, retry_after=failure.retry_after, attempts=result.attempts)


@dataclass
class _Open:
    session: Session
    choice: tuple[str | None, str | None, str | None]  # model, provider and session effort pin
    cwd: str | None                           # the stored folder. None for a detached desktop chat
    last: int                                  # the newest messages.id when it last ran
    create: NewSession | None = None           # opened ahead of its first send (`session.info`) with this
    used: float = field(default_factory=time.monotonic)   # when a turn or a reader last took it (`_evict`)


@dataclass
class AgentEngine:
    home: Home
    catalog: Catalog
    environ: Mapping[str, str] = field(default_factory=lambda: dict(os.environ))
    platform_of: Callable[[str], str | None] = lambda _source: None
    """The platform a session of this source runs as (a messaging host maps `telegram` to itself);
    None: the surface this server gives the source (`surface_of`)."""
    notice: Callable[[SessionId, str], None] | None = None
    """Shows a line on a conversation's stream outside its turns: what a background review saved
    (`main`'s `review.summary`, "💾 Self-improvement review: ...")."""
    metrics: Recorder = DISCARD
    """Where the conversations' shared metrics go (the profile's recorder)."""
    background: Callable[[SessionId, Process | OutputChunk | Delegation | Program], None] | None = None
    """Told each value of an open conversation's background work: a process (start, end, watch match: its stream's
    `process.changed`), what a process printed (`process.output`), a delegation (a child started, began a tool,
    ended: `delegation.changed`) or a code-mode program (a call started or ended, the program ended:
    `program.changed`)."""
    completions: Callable[[SessionId], None] = lambda _key: None
    """Told when an open conversation has a notification to run as a turn of its own between the user's (a
    background delegation's result, a background process's completion or watch match): the registry queues it
    (`Live.completion`), and a job with `completion` set runs it here. The default drops the call: a host that
    runs no turns between the user's leaves the notification waiting for the next one."""
    devices: DeviceRoutes = field(default_factory=lambda: DeviceRoutes(""))
    """Each conversation's route to the user's computer (`device.declare`); empty until a Desktop declares one."""
    bot_door: Callable[[SessionId], BotDoor | None] = lambda _key: None
    """Bot Mode: the door a conversation's `message_agent` delivers through (a gateway serving its profiles);
    None: no live owner of the Bot Chats here, so the tool is not offered."""
    present: Callable[[], tuple[Client, ...] | None] = lambda: None
    """The client connections open now, with when each person last gave input there (`presence.Clients`): told
    to each turn's plugin `turn.end` with the kind of client that sent the turn. None: this host cannot say."""
    first_contact: Callable[[SessionId], str | None] = lambda _key: None
    """The one-shot note for a conversation's first message, after the person's words on the model's copy
    (`Kind.FIRST_CONTACT`), or None. Asked only when the conversation has no message yet; the host decides the rest
    (`main`'s gateway: a DM on an install with no sessions at all, and the profile-build offer latched in config,
    agent/onboarding.first_contact_turn_note)."""
    _open: OrderedDict[SessionId, _Open] = field(default_factory=OrderedDict)
    _ahead: dict[SessionId, list[Notice]] = field(default_factory=dict)   # for the next message (`model_switched`)
    _running: set[SessionId] = field(default_factory=set)
    _opening: dict[SessionId, threading.Lock] = field(default_factory=dict)
    _lock: threading.Lock = field(default_factory=threading.Lock)
    _closer: owner.Background = field(default_factory=lambda: owner.Background("engine-close"))
    _closing: dict[SessionId, owner.Job] = field(default_factory=dict)   # evicted, still closing (`_close_later`)

    @contextmanager
    def _running_session(self, key: SessionId) -> Generator[None]:
        """A turn or summary owns the cached agent until it finishes, even under eviction."""
        with self._lock:
            self._running.add(key)
        try:
            yield
        finally:
            with self._lock:
                self._running.discard(key)
                if (opened := self._open.get(key)) is not None:
                    opened.used = time.monotonic()   # idle from the end of its turn, not from when it opened
            self._evict()

    def model_switched(self, key: SessionId, old: str, new: str, provider: str) -> None:
        """The conversation was moved to another model: its next message tells the model so, in `main`'s words
        (main keeps the note in memory for the next message too; a newer switch before it replaces it)."""
        self.note_next(key, model_switched(old, new, display_name(provider)))

    def note_next(self, key: SessionId, note: Notice) -> None:
        """*note* rides on the conversation's next message, on the model's copy (`main`'s one-shot notes: a /model
        switch, a /reload skills diff). One of each kind waits: a newer one replaces it."""
        with self._lock:
            self._ahead[key] = [n for n in self._ahead.get(key, ()) if n.kind is not note.kind] + [note]

    def compact(self, key: SessionId, cancel: Cancel, focus: str | None = None,
                keep: int | None = None) -> CompactionReport:
        """`/compress [focus]`: summarize the older rows now; *focus* is what the summary keeps in full, *keep*
        (`/compress here [N]`) the last exchanges kept verbatim after it."""
        with self._running_session(key):
            opened, _ = self._session(key, None, for_turn=True)
            report = opened.session.compact(focus, cancel=cancel, keep=keep)
            if report.outcome in ("compacted", "fallback"):
                opened.last = self.catalog.last_message(opened.session.id)
            return report

    def compaction_preview(self, key: SessionId, keep: int | None, *, spoken: bool) -> Preview:
        """`/compress --preview`: what `compact` would take now; nothing changes, so a running turn is no bar."""
        with self._running_session(key):
            opened, _ = self._session(key, None)
            return opened.session.compaction_preview(keep, spoken=spoken)

    def run(self, job: Job, host: Host) -> Ended:
        if job.completion:
            return self._deliver(job, host)
        with self._running_session(job.session):
            # Queued turns can wait behind another turn long after initial admission.
            if (gone := self._unavailable_file(job.attachments)) is not None:
                return _unavailable("attachment", f"{gone.name} changed or is unavailable. Attach the file again.")
            uploads = _uploads(job.attachments)
            message = (UserMessage((Relayed(job.text),)) if job.notice
                       else UserMessage.typed(job.text, uploads=uploads,
                                              widget=job.widget.identity if job.widget else None))
            opened, created = self._session(job.session, job.create, for_turn=True)
            if job.skill:
                try:
                    context, revision = load_invocation(job.text, opened.session.skill_context(),
                                                        revision=job.skill_revision or job.queued_revision or "",
                                                        replay=job.skill_replay)
                except (ValueError, OSError):
                    return _unavailable("skill", "The selected skill changed or is unavailable. Check it and resend.")
                message = message.with_context(context, skill_revision=revision)
            if job.context_paths and not (job.notice or job.widget or job.instructions):
                try:
                    job.cancel.check()
                    if opened.cwd:
                        ctx = opened.session.skill_context()
                        extra = prompt_context.expand(ctx, job.text, job.context_paths, _window(opened.session),
                                                      job.cancel)
                    else:
                        extra = "No workspace was selected. Workspace references were not read."
                    if extra:
                        message = message.with_context(extra)
                except Cancelled:
                    return Ended("interrupted")
                except prompt_context.TooLarge as error:
                    return _unavailable("context", str(error))
            if (documents := self._documents(job.attachments)) and not job.notice:
                # `main`'s desktop sends each non-picture file as an `@file:` reference the turn expands.
                try:
                    ctx = opened.session.skill_context()
                    extra = prompt_context.attached(prompt_context.documents(ctx, documents),
                                                    _window(opened.session), job.cancel)
                except Cancelled:
                    return Ended("interrupted")
                except prompt_context.TooLarge as error:
                    return _unavailable("context", str(error))
                if extra:
                    message = message.with_context(extra)
            if created:
                _previous_api_notice(self.home, host)
            stop = _Stop(job, opened.session)
            relay = _Relay(self.catalog, job, host, opened.session, created, stop, self._steer_files)
            # `Session.redirect` is asked of the agent lead (plans/agent.md, "Asked by gateway"); a
            # session without it is interrupted and the message runs next, as before.
            redirect = getattr(opened.session, "redirect", None)
            job.redirect.set((lambda text, uid: redirect(text, uid=uid)) if redirect is not None else None)
            try:
                with job.cancel.on_cancel(stop):
                    desktop = (job.desktop.bind(job.session, job.cancel, cwd=opened.session.cwd)
                               if job.desktop else None)
                    with self._lock:
                        ahead = tuple(self._ahead.pop(job.session, ()))
                    if job.guidance:
                        ahead = (*ahead, Notice(Kind.GUIDANCE, job.guidance))
                    first = (None if job.notice or opened.session.started
                             else self.first_contact(job.session))
                    behind = (Notice(Kind.FIRST_CONTACT, first),) if first else ()
                    device = self.devices.route(job.session)
                    result = opened.session.run_turn(message, relay, uid=job.request, ahead=ahead, behind=behind,
                                                     images=self._pictures(job.attachments),
                                                     instructions=job.instructions, desktop=desktop, device=device,
                                                     unattended=job.unattended,
                                                     attendance=Attendance(job.client, self.present))
            finally:
                job.redirect.set(None)
            host.steers_returned(relay.pushed)
            opened.last, opened.create = self.catalog.last_message(opened.session.id), None
        outcome = _OUTCOMES.get(result.reason.value, "failed")
        if outcome == "answered" and relay.opening is not None:
            self._title_later(job.session, relay.opening, host)
        return Ended(outcome, _words(result), _model_failed(result), _stopped(opened.session.last_stop),
                     withheld=result.withheld)

    def _deliver(self, job: Job, host: Host) -> Ended:
        """The oldest notification waiting for the conversation, run as a turn of its own (its row is the
        notification's envelope, stored under the job's request id). Nothing waiting (another process delivered it,
        or a wait or a poll already took it): it ends without a turn. More waiting: the registry is told again."""
        with self._running_session(job.session):
            opened, _created = self._session(job.session, None, for_turn=True, delivering=True)
            waiting = opened.session.notices()
            if not waiting:
                return Ended("answered")
            stop = _Stop(job, opened.session)
            relay = _Relay(self.catalog, job, host, opened.session, False, stop, self._steer_files)
            with job.cancel.on_cancel(stop):
                result = opened.session.deliver(waiting[0], relay, uid=job.request,
                                                attendance=Attendance("", self.present))
            host.steers_returned(relay.pushed)
            opened.last = self.catalog.last_message(opened.session.id)
            more = bool(opened.session.notices())
        if more:
            self.completions(job.session)
        if result is None:
            return Ended("answered")
        outcome = _OUTCOMES.get(result.reason.value, "failed")
        return Ended(outcome, _words(result), _model_failed(result), _stopped(opened.session.last_stop))

    def _pictures(self, attachments: tuple[Attachment, ...]) -> tuple[Path, ...]:
        """The pictures the user attached, as the files `attachments.put` stored (`main` sends them
        as images or describes them, per route); other files are `_documents`."""
        return tuple(self.home.path / "attachments" / a.id / a.name for a in attachments
                     if a.mime.startswith("image/"))

    def _documents(self, attachments: tuple[Attachment, ...]) -> tuple[Path, ...]:
        """The other files the user attached (not pictures), as `attachments.put` stored them: the model is given
        their text, or where its tools find them (`prompt_context.attached`)."""
        return tuple(self.home.path / "attachments" / a.id / a.name for a in attachments
                     if not a.mime.startswith("image/"))

    def _unavailable_file(self, attachments: tuple[Attachment, ...]) -> Attachment | None:
        """The first attached file that changed or is gone since it was attached (None: all are as sent)."""
        files = Attachments(self.home)
        return next((file for file in attachments if not files.available(file)), None)

    def _steer_files(self, steer: SteerInput, session: Session, cancel: Cancel) -> SteerFiles | None:
        """A steer's files as the agent takes them (kept on the row; the pictures among them; the others' text for
        the model); None when one changed or is gone, or they are too large to give the model, so the steer runs
        as an input of its own and says so rather than joining bare."""
        if self._unavailable_file(steer.attachments) is not None:
            return None
        context = ""
        if documents := self._documents(steer.attachments):
            try:
                context = prompt_context.attached(prompt_context.documents(session.skill_context(), documents),
                                                  _window(session), cancel)
            except (prompt_context.TooLarge, Cancelled):
                return None
        return SteerFiles(_uploads(steer.attachments), self._pictures(steer.attachments), context)

    def queued_skill(self, key: SessionId, command: str) -> str | None:
        opened = self._opened(key)
        return skill_revision(command, opened.session.skill_context()) if opened else None

    def active_tools(self, key: SessionId) -> ConversationState | None:
        opened = self._opened(key)
        return opened.session.tool_state if opened else None

    def mcp_hubs(self) -> tuple[Hub, ...]:
        """The MCP hubs of the conversations open here, most recently used first. Reading never opens a
        conversation, connects or starts a sign-in (`mcp.status`)."""
        with self._lock:
            opened = tuple(reversed(self._open.values()))
        return tuple(hub for o in opened if (hub := o.session.mcp) is not None)

    def selected_toolsets(self, key: SessionId) -> Selection | None:
        opened = self._opened(key)
        return opened.session.surface.selected_toolsets() if opened else None

    def processes(self, key: SessionId) -> tuple[Process, ...]:
        """Read-only results survive eviction, compaction and a fresh server. Processes a dead server left
        running in this conversation are reattached first: the conversation is opened for them (opening it takes
        them over), so they are listed running and can be stopped, never dropped."""
        opened = self._opened(key)
        owners = set(self.catalog.db.read(lambda conn: lineage.conversation(conn, ids.SessionId(key))))
        if orphaned(self.home.path, owners):
            if opened is None:
                opened, _ = self._session(key, None)
            else:
                opened.session.reattach_processes()
        live = () if opened is None else process_values(opened.session.tool_state)
        return process_history(self.home.path, owners, live)

    def delegations(self, key: SessionId) -> tuple[Delegation, ...]:
        """Every level: the conversation's own calls, then each child's that delegated in turn (a tree's `parent`
        joins it to its child). A running call can have finished siblings already in the ledger. Show the live
        tree once."""
        opened = self._opened(key)
        ledger = DelegationLedger(self.catalog.db)
        trees: dict[str, Delegation] = {}
        asked, ask = set[ids.SessionId](), [ids.SessionId(key)]
        while ask:
            session = ask.pop()
            asked.add(session)
            for tree in ledger.history(session):
                trees[tree.id] = tree
                ask.extend(c.session for c in tree.children if c.session is not None and c.session not in asked)
        if opened is not None:
            trees.update(opened.session.tool_state.delegations)
        return tuple(sorted(trees.values(), key=lambda tree: tree.started_at))

    def control_child(self, params: ControlChild) -> bool:
        opened = self._opened(params.session)
        return opened is not None and opened.session.control_child(
            params.delegation, params.subagent, params.action, params.request)

    def follow_process(self, key: SessionId, process: ProcId, after: int) -> OutputChunk | None:
        """What a process of an open conversation printed from *after*; None when this server runs no such process."""
        opened = self._opened(key)
        return None if opened is None else follow_process(opened.session.tool_state, process, after)

    def stop_process(self, key: SessionId, process: ProcId) -> Process | None:
        """Stop one running process for a person (`stopped_by: user`); None when this server has no such process."""
        opened = self._opened(key)
        return None if opened is None else stop_process(opened.session.tool_state, process, "user")

    def open_keys(self) -> tuple[SessionId, ...]:
        """The conversations this server holds open now (`/agents` lists their running processes)."""
        with self._lock:
            return tuple(self._open)

    def _opened(self, key: SessionId) -> _Open | None:
        with self._lock:
            return self._open.get(key)

    def info(self, key: SessionId, create: NewSession | None) -> SessionInfo:
        """What the conversation runs with; one not stored yet is opened now, kept for its first send."""
        row = self.catalog.get(key)
        if row is not None and row.source == "cron":
            # Inspecting a result must neither reopen the run nor adopt it before a reply.
            with Session.resume(self.home, row.tip, environ=self.environ, ask=_ask, reopen=False,
                                options=SessionOptions(source="cron", platform="cron")) as session:
                return self._describe(key, session)
        opened, _created = self._session(key, create)
        return self._describe(key, opened.session)

    def _describe(self, key: SessionId, session: Session) -> SessionInfo:
        groups: dict[str, list[str]] = {}
        for definition in session.surface.tools:
            name = str((definition.get("function") or {}).get("name", ""))
            groups.setdefault(session.surface.toolset_of(name) or "other", []).append(name)
        route = session.route
        configured = config_files.read(self.home).merged.get("model")
        length = configured.get("context_length") if isinstance(configured, dict) else None
        return SessionInfo(session=key, model=route.model, provider=route.session_provider,
                           reasoning=("none" if route.reasoning.off else route.reasoning.requested)
                           if route.reasoning else None,
                           reasoning_levels=supported_efforts(route.provider, route.model),
                           tools=tuple(ToolGroup(toolset=name, tools=tuple(tools)) for name, tools in groups.items()),
                           context_window=context_window(route.model, route.provider,
                                                         length if isinstance(length, int) else None),
                           cwd=str(session.cwd))

    def use[T](self, key: SessionId, act: Callable[[Session], T]) -> T:
        """*act* on the stored conversation *key*, opening it when it is not open (a slash command
        between turns: `/config`, `/undo`, `/rollback`). Raises KeyError when it is not stored."""
        if self.catalog.get(key) is None:
            raise KeyError(key)
        opened, _created = self._session(key, None)
        return act(opened.session)

    def peek(self, key: SessionId) -> Session | None:
        """The conversation *key* when this server has it open, without opening it."""
        opened = self._opened(key)
        return opened.session if opened else None

    def rewind(self, key: SessionId, through: MessageId) -> str | None:
        """Take back the stored conversation from the user message *through* on (`Session.rewind`);
        its text, or None when *through* is not a user message of it."""
        if self.catalog.get(key) is None:
            raise KeyError(key)
        opened, _created = self._session(key, None)
        rewound = opened.session.rewind(through=through)
        return rewound.text if rewound is not None else None

    def _title_later(self, key: SessionId, text: str, host: Host) -> None:
        """After an answered turn: the model's title replaces the derived one, off the turn's thread."""
        with self._lock:
            opened = self._open.get(key)
        if opened is None or not titles.titleable(text):
            return

        def name() -> None:
            try:
                titled = opened.session.title(text)
                if titled is not None and self.catalog.auto_title(key, *titled) is not None:
                    host.session_changed()
            except Exception:  # a title is a nicety: the derived one stays
                log.warning("titling %s failed", key, exc_info=True)

        threading.Thread(target=name, name=f"title-{key}", daemon=True).start()

    def close(self) -> None:
        """The process is ending: the plugins of every open conversation that has messages hear `session.end`
        (`closed`; `Session.finish` skips one opened ahead and never used)."""
        with self._lock:
            opened, self._open = list(self._open.values()), OrderedDict()
        for entry in opened:
            entry.session.finish("closed")
            entry.session.close()
        self._closer.close(timeout=None)   # the evicted ones still closing finish before the store closes

    def end(self, key: SessionId, reason: str) -> bool:
        """End the stored conversation *key* with *reason* (`sessions.end_reason`; its plugins hear `session.end`)
        and let it go from this server; a later message resumes it, which clears the stamp. False when it had ended
        already or holds no message yet."""
        try:
            ended = self.use(key, lambda session: session.end(reason))
        except KeyError:
            return False
        self._forget(key)
        return ended

    def ended(self, key: SessionId, reason: str) -> None:
        """The conversation *key* ended (`reset`, `deleted`, `expired`): its plugins hear `session.end` once,
        from its open Session or, when it is not open, from the profile's plugins directly."""
        with self._lock:
            opened = self._open.get(key)
        if reason == "deleted":   # `main`'s on_session_delete reaches the profile's shell hooks too
            shell_hooks.notify_session_delete(self.home, ConfigStore(self.home.path).load(lookup=self.environ.get),
                                              self.environ, self.home.path, (key,), primary=key)
        if opened is not None:
            opened.session.finish(reason)
            return
        plugins.notify_session_end(self.home, self.environ, key, reason)

    def _session(self, key: SessionId, create: NewSession | None, *, for_turn: bool = False,
                 delivering: bool = False) -> tuple[_Open, bool]:
        """The conversation's open `Session`, reused while nobody else wrote to it; (it, whether it is
        new). One opening per conversation at a time: `session.info` and the first send may race. A stored
        conversation opened here with results its background work left waiting (a process that ended before
        delivering them, or a child recorded `unknown` because its process died) asks for them to run as a turn
        of their own (`completions`), unless *delivering* them is why it is opened."""
        with self._lock:
            opening = self._opening.setdefault(key, threading.Lock())
        with opening:
            # Inspecting a live turn must never close its tools or replace its
            # route. The next turn picks up any model or effort change.
            if not for_turn:
                with self._lock:
                    if key in self._running and (current := self._open.get(key)) is not None:
                        return current, False
            return self._session_locked(key, create, delivering)

    def _session_locked(self, key: SessionId, create: NewSession | None, delivering: bool) -> tuple[_Open, bool]:
        with self._lock:
            closing = self._closing.get(key)
        if closing is not None:   # evicted a moment ago: its close ends before it opens again
            closing.wait()
        row = self.catalog.get(key)
        with self._lock:
            cached = self._open.get(key)
        if row is None or (row.message_count == 0 and self._reserved(key)):  # a client's empty row
            if row is not None and row.cwd:
                create = replace(create or NewSession(source=row.source), cwd=row.cwd)
            if cached is not None and cached.last == 0 and cached.create == create:
                return self._remember(key, cached), True  # opened ahead by `session.info`
            if cached is not None:  # deleted since, or asked for with other settings: forget it
                self._forget(key)
            return self._remember(key, self._new(key, create)), True
        choice = (row.model, row.provider, row.reasoning)
        if (cached is not None and cached.choice == choice and cached.cwd == row.cwd
                and cached.last == self.catalog.last_message(row.tip)):
            return self._remember(key, cached), False
        if cached is not None:
            self._forget(key)
        source, adopt = row.source, None
        if source == "cron":
            status = inbox.state(self.catalog.db, row.tip)
            if status is inbox.State.FINISHED:
                adopt = partial(inbox.adopt, self.catalog.db)
            elif status is not inbox.State.CONTINUED:
                raise ValueError("This scheduled run is read-only.")
            source = "desktop"
        cwd = self.home.path if source == "desktop" and not row.cwd else None
        # The launcher's --in/-w/--no-restore-cwd applies only to the conversation it named.
        # A later /resume in the same terminal keeps that other conversation's own workspace.
        if key == self.environ.get("HERMES_TUI_RESUME") and (pinned := self.environ.get("HERMES_TUI_RESUME_CWD")):
            cwd = Path(pinned)
        with self._lock:
            switched = any(n.kind is Kind.MODEL_SWITCH for n in self._ahead.get(key, ()))
        session = Session.resume(self.home, row.tip, environ=self.environ, ask=_ask,
                                 cwd=cwd, adopt=adopt, reprompt=switched,
                                 options=SessionOptions(source=source, platform=self._platform(source),
                                                        metrics=self.metrics, bot_door=self._door(key),
                                                        hygiene=self._hygiene(source)))
        if adopt is not None:
            choice = session.route.model, session.route.session_provider, None
        opened = self._remember(key, _Open(session, choice, row.cwd, self.catalog.last_message(row.tip)))
        if not delivering and session.results_waiting:
            # `main` replays undelivered completions for the session that owns them when a process starts
            # (agent/subagents/background.py `restore_undelivered_completions`; #97202, a desktop reload).
            self.completions(key)
        return opened, False

    def _reserved(self, key: SessionId) -> bool:
        """A client reserved the row and no turn has stored anything in it yet. Every reservation's id
        passed `ids.session_id`, so a key it refuses was never reserved."""
        from hermes.store.session_rows import is_reserved

        try:
            return is_reserved(self.catalog.db, ids.session_id(key))
        except ids.InvalidId:
            return False

    def _new(self, key: SessionId, create: NewSession | None) -> _Open:
        choice = create.model if create else None
        source = create.source if create else "desktop"
        options = SessionOptions(source=source, platform=self._platform(source), metrics=self.metrics,
                                 model=choice.model if choice else None, provider=choice.provider if choice else None,
                                 bot_door=self._door(key), hygiene=self._hygiene(source))
        if create is not None:  # the launch options a client hands a new conversation (`hermes --tui -t -s --yolo`)
            options = replace(options, project=create.project, base_url=create.base_url, api_key=create.api_key,
                              reasoning=create.reasoning, toolsets=create.toolsets, skills=create.skills,
                              yolo=create.yolo, checkpoints=create.checkpoints, pass_session_id=create.pass_session_id,
                              accept_hooks=create.accept_hooks, ignore_rules=create.ignore_rules,
                              ignore_user_config=create.ignore_user_config, max_turns=create.max_turns,
                              project_files=create.project_files)
        if source == "cli":
            options = local_chat(options)
        if source == "desktop" and not (create and create.cwd):
            options = replace(options, record_cwd=False)
        cwd = Path(create.cwd) if create and create.cwd else self.home.path
        session = Session.open(self.home, environ=self.environ, cwd=cwd, options=options, session_id=key,
                               ask=_ask)
        return _Open(session, (session.route.model, session.route.session_provider, options.reasoning),
                     str(session.cwd) if options.record_cwd else None, 0, create)

    def _door(self, key: SessionId) -> BotDoor | None:
        return self.bot_door(key)

    def _platform(self, source: str) -> str:
        return self.platform_of(source) or surface_of(source)

    def _hygiene(self, source: str) -> bool:
        """A conversation the messaging gateway serves as a platform of its own runs `main`'s session
        hygiene before each turn; the terminal UI's and the desktop's do not (`SessionOptions.hygiene`)."""
        return self.platform_of(source) is not None

    def _remember(self, key: SessionId, opened: _Open) -> _Open:
        if (notice := self.notice) is not None:  # again on reuse: the same listener replaces itself
            opened.session.on_review(lambda saved: notice(key, saved.summary()))
        completions = self.completions
        opened.session.on_completion(lambda _ready: completions(key))
        opened.session.tool_state.observe_notice = lambda: completions(key)
        if (background := self.background) is not None:
            opened.session.tool_state.observe_process = lambda value: background(key, value)
            opened.session.tool_state.observe_output = lambda chunk: background(key, chunk)
            opened.session.tool_state.observe_delegation = lambda value: background(key, value)
            opened.session.tool_state.observe_program = lambda value: background(key, value)
        opened.used = time.monotonic()
        with self._lock:
            self._open[key] = opened
            self._open.move_to_end(key)
        self._evict()
        return opened

    def _evict(self) -> None:
        """Close the conversations `main`'s agent cache would let go (`agent.agent_cache`, gateway/run_agent_cache.py):
        the least recently used idle ones past `max_size`, and every one idle longer than `idle_ttl_secs`; never one
        a turn holds or whose background work still runs (closing it would stop its processes and children)."""
        size, ttl = self._cache_bounds
        now = time.monotonic()
        with self._lock:
            idle = [key for key, opened in self._open.items()
                    if key not in self._running and not opened.session.working_in_background]
            over = set(idle[:max(0, len(idle) - size)])
            closing = [(key, self._open.pop(key)) for key in idle if key in over or now - self._open[key].used > ttl]
        for key, opened in closing:
            self._close_later(key, opened)

    @cached_property
    def _cache_bounds(self) -> tuple[int, float]:
        """`agent.agent_cache.max_size` and `idle_ttl_secs` as configured, read once (`main` resolves them once per
        process); a value that is not a positive number keeps `main`'s default (128 conversations, an hour)."""
        section = AgentAgentCacheSection.of(config_files.read(self.home).merged)
        size = section.max_size if _positive(section.max_size) else MAX_OPEN
        ttl = float(section.idle_ttl_secs) if _positive(section.idle_ttl_secs) else IDLE_TTL_S
        return size, ttl

    def _close_later(self, key: SessionId, opened: _Open) -> None:
        """Close an evicted conversation on the engine's closer, off the thread of the turn whose end evicted it: a
        slow close (a memory provider's flush, an MCP server's exit, a sandbox's stop) must not hold back that turn's
        `turn.finished` (harness 36). Opening it again waits for the close; the engine's own close waits for all."""
        def close(_stop: owner.Stop) -> None:
            try:
                opened.session.close()
            finally:
                with self._lock:
                    if self._closing.get(key) is job:
                        del self._closing[key]

        with self._lock:
            try:
                job = self._closer.thread(f"close-{key}", close)
            except owner.Closed:   # the engine is closing: close it here
                job = None
            else:
                self._closing[key] = job
        if job is None:
            opened.session.close()

    def _forget(self, key: SessionId) -> None:
        with self._lock:
            opened = self._open.pop(key, None)
        if opened is not None:
            opened.session.close()


_WITHDRAWN: dict[str, WithdrawReason] = {"timed_out": "timed_out", "undelivered": "undelivered"}
"""Why the asking tool stopped waiting (the tools' question `Outcome`), as `prompt.closed` says it."""


def surface_of(source: str) -> str:
    """The surface a conversation's prompt is written for: the terminal UI and the desktop app have
    their own (`main` tells the model which one it is in); any other client gets the CLI's."""
    return source if source in ("tui", "desktop") else "cli"


def _previous_api_notice(home: Home, host: Host) -> None:
    """A new session tells the desktop and terminal UI which of the profile's plugins this build cannot load,
    and that the turn runtime config.yaml asks for is not in this version (`model.runtimes`)."""
    for note in (plugins.previous_api_notice(home), left_out_notice(ConfigStore(home.path).user())):
        if note:
            host.notice("warning", note)


class _Stop:
    """Hands the job's stop to the agent's turn. `Session.interrupt` reaches only a turn whose cancel
    `run_turn` has made; a stop acknowledged earlier (while the session opened, or inside `run_turn`
    before that) would be lost, and the turn would ask the model and store its answer. So it is
    called on the job's cancel and again at each of the turn's events until it lands: the first of
    them (the user row stored) comes after the turn's cancel exists and before the model is asked."""

    def __init__(self, job: Job, session: Session) -> None:
        self.job, self.session = job, session
        self.landed = False

    def __call__(self) -> None:
        if self.job.cancel.is_set and not self.landed:
            self.landed = self.session.interrupt(self.job.cancel.stop or Stop())


class _Relay:
    """One turn's agent events told to the host, in order (the session serializes its sink).

    The agent stores each row before it reports it, so a client is told of a message only once the
    store holds it. Steers are pushed into the agent as each tool call finishes (it delivers them with
    the next request, after the round's results); the n-th user row after the turn's own is the n-th
    pushed steer.
    """

    def __init__(self, catalog: Catalog, job: Job, host: Host, session: Session, created: bool,
                 stop: Callable[[], None], files: Callable[[SteerInput, Session, Cancel], SteerFiles | None]) -> None:
        self.catalog, self.job, self.host, self.session, self.created = catalog, job, host, session, created
        self.stop, self.files = stop, files
        self.began = False
        self.streaming: MessageId | None = None      # the reply being requested and streamed
        self.callers: dict[str, MessageId] = {}       # tool call id -> the assistant message that made it
        self.results: dict[str, MessageId] = {}       # tool call id -> its stored result row
        self.prompts: dict[str, PromptId] = {}        # the agent's question id -> the wire's prompt id
        self.pushed: deque[SteerInput] = deque()
        self.opening: str | None = None               # the user's text, when this turn may name the session
        self.asked = time.monotonic()                 # when the current model request went out

    def __call__(self, event: Event) -> None:
        self.stop()  # a stop acknowledged before the agent's turn began lands now (`_Stop`)
        match event:
            case MessageStarted(uid):
                self.asked = time.monotonic()
                self.streaming = MessageId(uid)
                self.host.message_started(self.streaming)
                self.host.phase("requesting")
            case TextDelta(text) if self.streaming is not None:
                self.host.text(self.streaming, text)
            case ReasoningDelta(text) if self.streaming is not None:
                self.host.reasoning(self.streaming, text)
            case RowStored(row, message_id, uid, withheld=withheld):
                self._stored(row, message_id, MessageId(uid), withheld=withheld)
            case ToolStarted(call):
                caller = self.callers.get(call.id) or self.streaming or MessageId("")
                self.host.tool_started(caller, ToolCallId(call.id), call.name, call.arguments, *_line(call.name,
                                                                                                    call.arguments))
            case ToolProgress(call, text):
                self.host.tool_progress(ToolCallId(call.id), text)
            case ToolFinished(call, status, _content, denied_by=denied_by, stopped=stopped):
                result = self.results.get(call.id)
                if result is not None:
                    self.host.tool_finished(ToolCallId(call.id), tool_end(status, stopped=stopped), result,
                                            refused_by(status, denied_by))
                self._push_steer()
            case QuestionOpened(question):
                self._ask(question)
            case QuestionClosed(question_id, outcome):
                prompt = self.prompts.pop(question_id, None)
                if prompt is not None:
                    self.host.close_prompt(prompt, _WITHDRAWN.get(outcome.value, "cancelled"))
            case UsageReported(usage):
                self.host.usage(Usage(input_tokens=usage.input_tokens, output_tokens=usage.completion_tokens,
                                      cache_read_tokens=usage.cache_read_tokens,
                                      cache_write_tokens=usage.cache_write_tokens,
                                      reasoning_tokens=usage.reasoning_tokens, api_calls=1,
                                      context_tokens=usage.prompt_tokens, prompt_tokens=usage.prompt_tokens,
                                      model_seconds=time.monotonic() - self.asked))
            case TurnEnded(context=context) if context is not None:
                self.host.usage(Usage(context_tokens=context.tokens))
            case Retrying(reason, delay, attempt):
                self.host.notice("warning", f"The model call failed ({reason}); retry {attempt} in {delay:.0f} s.")
            case SteersLanded(uids):
                for uid in uids:
                    self.pushed = deque(taken for taken in self.pushed if taken.request != uid)
                    self.host.steer_landed(RequestId(uid))
            case MemoryUnavailable(notice=notice):
                # A provider left out of this version or one that reports itself down: the user is told once
                # that built-in memory is used (SPEC-v1 section 6), as the one-shot and the REPL tell them.
                self.host.notice("warning", notice)
            case Compacted(before, after, rows):
                self.host.notice("info", f"Compacted {rows} older messages (~{before:,} to ~{after:,} tokens).")
            case _:
                pass

    def _stored(self, row: Mapping[str, object], rowid: int, uid: MessageId, *, withheld: bool) -> None:
        role = row.get("role")
        if role == "user" and not self.began:
            self.began = True
            if not withheld:
                self._name()
            self.host.begin(self._message(rowid), self.created)
        elif role == "user":  # steers (under the first one's request id) and a redirect's correction
            self.host.committed(self._message(rowid))
        elif role == "assistant":
            self.streaming = None
            self.host.committed(self._message(rowid))
            calls = row.get("tool_calls") or ()
            for call in calls if isinstance(calls, list | tuple) else ():
                self.callers[str(call.get("id"))] = uid
            if calls:
                self.host.phase("tools")
        else:
            message = self._message(rowid)
            if role == "tool":
                self.results[str(row.get("tool_call_id"))] = message.id
            self.host.committed(message)

    def _name(self) -> None:
        """`main` titles a conversation from each of its first three user turns until a model title
        (or the user's) holds: the derived title now, the model's after the answer. One `chat -q` started stays
        untitled when it is continued (`main`'s one-shot footprint is the session's: agent/oneshot_footprint.py)."""
        row = self.catalog.get(self.job.session)
        if row is None or row.title_source in ("llm", "user") or row.source == "oneshot" \
                or (row.title and self.catalog.user_turns(row.id) > 3):
            return
        self.opening = self.job.text
        derived = titles.derive(self.job.text)
        if row.title is None and derived is not None:
            self.catalog.auto_title(row.id, derived, "derived")

    def _push_steer(self) -> None:
        """Every steer at the inbox head joins the turn, in order: they land together at its next boundary, in one
        row (harness 32; `main` joins its buffered steers). One the turn cannot take goes back and ends the run."""
        while (taken := self.host.take_steer()) is not None:
            files = self.files(taken, self.session, self.job.cancel)
            if files is None or not self.session.steer(taken.text, uid=taken.request, uploads=files.uploads,
                                                       pictures=files.pictures, context=files.context):
                self.host.steers_returned([taken])
                return
            self.pushed.append(taken)

    def _ask(self, question: OpenQuestion) -> None:
        call = ToolCallId(question.call.id) if question.call is not None else None
        turn = self.job.turn

        def settle(answer: Answer | Unanswered | Unfinished) -> bool:
            return question.answer(_reply(answer))

        prompt = self.host.open_prompt(lambda pid: _prompt(pid, turn, call, question), settle)
        if prompt is None:
            question.answer(NoReply(Outcome.CANCELLED, "the turn is stopping"))
        else:
            self.prompts[question.id] = prompt

    def _message(self, rowid: int) -> Message:
        """The stored row as the wire shows it (the one place a row becomes a `Message`)."""
        stored = self.catalog.message(rowid)
        if stored is None:
            raise LookupError(f"message {rowid} vanished under its turn")
        return transcript_message(stored)


def _line(name: str, arguments: str) -> tuple[str | None, tuple[ToolLabel, ...]]:
    """What the tool's line shows beside its name: `main`'s preview (80 characters, as its terminal
    UI's `tool.start` context) and labels."""
    from hermes.tools import preview

    try:
        args = json.loads(arguments or "{}")
    except ValueError:
        args = {}
    labels = tuple(ToolLabel(kind=label.kind if label.kind in ("mcp", "connector") else "tool", app=label.app,
                             action=label.action, emoji=label.emoji, text=label.text, name=label.name,
                             preview=label.preview) for label in preview.labels(name, args))
    return preview.preview(name, args, 80), labels


def _prompt(prompt: PromptId, turn: TurnId, call: ToolCallId | None, question: OpenQuestion) -> Prompt:
    match question.question:
        case Approval(title, detail, choices, timeout):
            # `title` and `detail` are the gate's display copy (`hermes.tools.approval.visible`):
            # what will run with nothing hidden; the command that runs is never this text.
            expires = time.time() + timeout if timeout is not None else None
            return ApprovalPrompt(id=prompt, turn=turn, call=call, title=title, detail=detail, choices=choices,
                                  expires_at=expires)
        case Clarify(questions, timeout):
            return ClarifyPrompt(id=prompt, turn=turn, call=call, questions=tuple(
                ClarifyQuestion(id=q.id, question=q.question, choices=q.choices, multi_select=q.multi_select)
                for q in questions), expires_at=time.time() + timeout if timeout is not None else None)
        case Secret(name, description):
            return SecretPrompt(id=prompt, turn=turn, call=call, name=name, description=description)


def _reply(answer: Answer | Unanswered | Unfinished) -> Reply:
    match answer:
        case ApprovalAnswer(decision=decision, reason=reason):
            return ApprovalReply(decision, reason)
        case ClarifyAnswer(answers=answers):
            return ClarifyReply(dict(answers))
        case SecretAnswer(value=value):
            return SecretReply(value)
        case Unfinished(answers=answers, why=why):
            none = _unanswered(why)
            return ClarifyReply(dict(answers), none.outcome, none.notice)
        case _:
            return _unanswered(answer)


def _unanswered(why: Unanswered) -> NoReply:
    match why:
        case "expired":
            return NoReply(Outcome.TIMED_OUT, "nobody answered in time")
        case "withdrawn":
            return NoReply(Outcome.CANCELLED, "the question was withdrawn")
        case "undelivered":
            return NoReply(Outcome.UNDELIVERED, "the question cannot be shown where the user is")


def _ask(_question: OpenQuestion) -> None:
    """The session's host callable: the `QuestionOpened` event already put the question to the
    clients, and `turn.respond` answers the handle later."""


@dataclass(frozen=True, slots=True)
class SteerFiles:
    """What a steer's files give the running turn: kept on the row, the pictures among them, and the model's copy
    of the others (`prompt_context.attached`, "" when there are none)."""

    uploads: tuple[Upload, ...]
    pictures: tuple[Path, ...]
    context: str


def _positive(value: object) -> bool:
    """A positive number, not a bool (`main`'s agent_cache_pressure `_positive`)."""
    return isinstance(value, int | float) and not isinstance(value, bool) and value > 0


def _window(session: Session) -> int:
    """The context window of the route *session* runs on, as its config states or the model is known to have."""
    route = session.route
    return context_window(route.model, route.provider,
                          session.skill_context().config.view(ModelSection).context_length)


def _uploads(attachments: tuple[Attachment, ...]) -> tuple[Upload, ...]:
    """Attached files as the user row keeps them (clients show them; the model never sees their ids)."""
    return tuple(Upload(file.id, file.name, file.mime) for file in attachments)


def _stopped(stop: Stop | None) -> ev.StoppedBy:
    """Who stopped the agent's turn (`nobody` when it was not stopped)."""
    if stop is None:
        return "nobody"
    return "user" if stop.issuer is None else stop.issuer.value
