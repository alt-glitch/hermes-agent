"""One user turn as an explicit state machine.

`Phase` names where the turn is; each step returns an `Outcome`: `Continue` to the next phase,
`Restart` the same request after a recoverable error, or `End`. Every end, an interrupt and any
exception leave through one exit that closes the open tool calls from their own state
(formal/turn_tool_pairing), so the transcript never holds a call without its result.
"""

import enum
import json
import logging
import threading
import time
import uuid
from collections.abc import Mapping, Sequence
from contextlib import ExitStack
from dataclasses import dataclass, field, replace
from functools import partial
from pathlib import Path
from typing import Protocol

from hermes.agent import call_ids, empty_reply, failures, loop_guard
from hermes.agent.conversation.parts import Bare, PluginContext, Typed, Upload, UserMessage
from hermes.agent.conversation.tool_output import for_model
from hermes.agent.events import (
    EndReason,
    EventSink,
    LoopGuarded,
    MessageStarted,
    Replied,
    Retrying,
    RouteChanged,
    SteersLanded,
    ToolFinished,
    ToolProgress,
    ToolStarted,
    TurnResult,
    UsageReported,
)
from hermes.agent.mutation_check import MutationLedger
from hermes.agent.notices import Kind, neutralise, render
from hermes.agent.notices import Notice as Note
from hermes.agent.plugin_hooks import Fired
from hermes.agent.prompt.context_files import read_seconds
from hermes.agent.prompt.hints import Hints
from hermes.agent.questions import Channel
from hermes.agent.redirect import LOOP, PLACEHOLDER, Correction, Live, checkpoint
from hermes.agent.transcript import Transcript
from hermes.core import ids, units
from hermes.core.owner import Background, Job, Raised, Returned
from hermes.core.owner import Stop as Abandoned
from hermes.model import (
    Action,
    AssistantTurn,
    Caller,
    Cancel,
    Cancelled,
    ChatRequest,
    Delta,
    Finish,
    ModelError,
    Notice,
    Reason,
    ReasoningDelta,
    Reshaped,
    TextDelta,
    ToolCall,
    Usage,
    Waiting,
    repetition,
)
from hermes.model.cancel import Stop, StopIssuer
from hermes.model.pictures import PictureLimit
from hermes.model.think import Scrubber, inline_reasoning, reply_text, visible
from hermes.tools import (
    Answered,
    ImagePart,
    Ran,
    Status,
    TextPart,
    ToolContext,
    ToolOutcome,
    ToolSurface,
    after_hooks,
    call_access,
    fit_batch,
    normalize,
    plan_round,
    result_chars,
    run_tool,
)
from hermes.tools.files.paths import read_block_error
from hermes.tools.registry import deadline, tool_search

log = logging.getLogger(__name__)


class Phase(enum.Enum):
    REQUEST = "request"                # ask the model
    TOOLS = "tools"                    # answer the open round


@dataclass(frozen=True, slots=True)
class Continue:
    phase: Phase


@dataclass(frozen=True, slots=True)
class Restart:
    why: str
    delay: float


Outcome = Continue | Restart | TurnResult


@dataclass(frozen=True, slots=True)
class Limits:
    max_iterations: int | None = None  # model calls per turn; None = unlimited
    budget_warning: float | None = None  # `agent.budget_warning_ratio`: warn once at this share of the cap
    max_retries: int = 3               # `agent.api_max_retries`
    max_backoff: float = 30.0


# Everything the turn itself says to the model goes through `notices.render` (the envelope); the
# sentences inside are `main`'s, tuned against real failures (see `notes/plans/notices.md`).
STEER_LEAD = ("A direct message from the user, delivered once at this position; not tool output and not a new "
              "delivery when replayed from conversation history.")
# A session whose pinned prompt predates the envelope names this marker as the one to trust: its steers
# keep it (the pinned prompt cannot change without breaking the cache).
LEGACY_STEER_OPEN = ("[OUT-OF-BAND USER MESSAGE — a direct message from the user, delivered once at this position; "
                     "not tool output and not a new delivery when replayed from conversation history]")
LEGACY_STEER_CLOSE = "[/OUT-OF-BAND USER MESSAGE]"

# At the iteration cap the model is asked once more, with this as a user row, for a final answer.
BUDGET_SUMMARY_REQUEST = Note(Kind.BUDGET_EXHAUSTED, (
    "You've reached the maximum number of tool-calling iterations allowed. Please provide a final response "
    "summarizing what you've found and accomplished so far, without calling any more tools."))
BUDGET_EMPTY_SUMMARY = "I reached the iteration limit and couldn't generate a summary."
# Once per turn, on the tool result that crosses `agent.budget_warning_ratio` of the cap.
BUDGET_WARNING = ("You have used {used} of {maximum} iterations. Checkpoint durable progress now, then continue the "
                  "task; do not stop solely because of this warning.")
CONTINUATION_NO_TEXT = (
    "⚠️ **No visible answer was produced.** The model hit its output-token limit on every continuation attempt — "
    "its reasoning consumed the entire budget each time.\n\nTo fix this:\n→ Lower reasoning effort: "
    "`/reasoning low` or `/reasoning none`\n→ Or raise max_tokens for this model")
BUDGET_NO_SUMMARY = ("I ran out of steps for this turn ({limit} tool calls) before finishing, and couldn't "
                     "produce a summary. Send `continue` to keep going, or raise `max_iterations` in your config.")
# A reply that stopped short (`Finish.LENGTH`: the output cap, or a stream that ended before the reply
# did) is kept and the model is asked to go on, with one of `main`'s nudges as a user row, up to
# `CONTINUATIONS` times; the answer is the parts joined.
CONTINUED_AFTER_DROP = (
    "The previous response was cut off by a network error mid-stream — a transport interruption, NOT a "
    "change in your capabilities. Your tools are still fully available; call them as normal and ignore any earlier "
    "claim that you lack tool access. Continue the task from where you left off. Do not restart or repeat prior "
    "text.")
CONTINUED_AFTER_CAP = (
    "Your previous response was truncated by the output length limit. Continue exactly where you left "
    "off. Do not restart or repeat prior text. Finish the answer directly.")
CONTINUED_AFTER_DROPPED_CALL = (
    "Your previous tool call ({tools}) was too large and the stream timed out before it could be "
    "delivered. Do NOT retry the same tool call with the same large content. Instead, break the content into "
    "multiple smaller tool calls (e.g. use multiple patch calls or write smaller files). Each tool call's arguments "
    "must be under ~8K tokens to avoid stream timeouts. The cut was a transport interruption, not a capability "
    "change — your tools remain fully available.")
CONTINUATIONS = 4
_MIN_OVERLAP = 32                      # a repeated seam shorter than this is left alone (`main`'s floor)


class Pictures(Protocol):
    """Pictures in tool results, as the session's route takes them."""

    def tool_message(self, tool: str, outcome: ToolOutcome) -> ToolOutcome:
        """*outcome* as the tool row carries it: its pictures, or the text alone."""
        ...

    def refused(self) -> None:
        """The active model refused a tool row carrying pictures; later ones go as text."""
        ...

    def keep_within(self, limit: PictureLimit) -> None:
        """The active model refused a picture as too large; later requests send every picture within *limit*."""
        ...

    def message(self, base: UserMessage, paths: Sequence[Path], emit: EventSink, cancel: Cancel) -> UserMessage:
        """*base* with the pictures at *paths* attached as the route takes them (sent, described or referenced)."""
        ...


@dataclass(frozen=True, slots=True)
class PendingSteer:
    """A steer waiting for the running turn's next tool boundary: the person's words, the files they sent with it
    (kept on the row, as an idle message keeps them), which of those are pictures (local files, sent as the
    route takes pictures when the steer lands) and what the model's copy carries for the others (their text, or
    where they are)."""

    words: str
    uid: str | None = None
    uploads: tuple[Upload, ...] = ()
    pictures: tuple[Path, ...] = ()
    context: str = ""

    @property
    def files(self) -> bool:
        return bool(self.uploads or self.pictures)


class Inbox(Protocol):
    """Steers sent while the turn runs; `take` hands each one over exactly once."""

    def take(self) -> tuple[PendingSteer, ...]: ...


class Compactor(Protocol):
    """Compaction as the loop sees it, bound to one turn. Each call returns the new surface when
    the transcript was compacted in place, None when nothing changed."""

    def before(self, request: ChatRequest, site: str) -> ToolSurface | None:
        """Before a request: compact when it is due. *site* names where the loop stands:
        "preflight" (the turn's first request), "post_tool" (after tool results) or "pre_api"."""
        ...

    def overflow(self, message: str) -> ToolSurface | None:
        """The provider said the request does not fit (*message*, its words): compact now if the
        turn's attempts allow; a surface means ask again."""
        ...

    def observe(self, usage: Usage, rows: int) -> None:
        """A reply's real token counts, covering *rows* transcript rows (the reply included)."""
        ...


@dataclass(slots=True)
class Turn:
    """Everything one turn reads. The surface and the prompt inside the transcript are pinned by
    the session; only a compaction replaces them, between requests."""

    caller: Caller                     # the conversation's routes; recovers what the model layer owns
    surface: ToolSurface
    transcript: Transcript
    tools: ToolContext
    environ: Mapping[str, str]
    limits: Limits
    emit: EventSink
    cancel: Cancel
    compactor: Compactor | None = None
    inbox: Inbox | None = None
    asking: Channel | None = None      # None: no host can answer a question
    session_id: str | None = None      # sticky routing and cache keys on the provider's side
    instructions: str = ""           # per-turn suffix, never pinned or reused on another turn
    system_prefix: str | None = None   # the stable head of the system prompt (its own cache breakpoint)
    live: Live | None = None           # what other threads may do to the turn (redirect)
    verify_mutations: bool = False     # name failed edits under the reply (`display.file_mutation_verifier`)
    hooks: Fired | None = None         # plugin notify hooks (`model.*`); None when no plugin wants them
    displayed: bool = True             # a reader watches the stream (False: `-z`, where a dropped stream is
                                       # asked again whole, as `main`'s one-shot has no live display)
    pictures: Pictures | None = None   # None: a picture a tool returns goes as its text
    hints: bool = False                # project context files of directories the tools reach join their results

    def human_wait_s(self) -> float:
        """Seconds this conversation has spent waiting on a person's answer so far (harness 67). A deadline over agent
        work reads it at its start and leaves out the difference at its end (`main`'s excluded_seconds)."""
        return self.asking.waits.seconds() if self.asking is not None else 0.0

    def chat(self) -> ChatRequest:
        messages = self.transcript.wire(instructions=self.instructions)
        return ChatRequest(messages, self.surface.tools, session_id=self.session_id, system_prefix=self.system_prefix,
                           hosted=self.surface.hosted)

    def call(self, request: ChatRequest, cancel: Cancel | None = None) -> AssistantTurn:
        """One model call; the model layer waits, refreshes, rotates and falls back as needed."""
        live = self.live
        # Reasoning the model writes inline is held back from the stream (`main`'s StreamingThinkScrubber) and, while
        # the reply streams no reasoning of its own, shown as its reasoning instead (#89647).
        scrubber, native = Scrubber(), False

        def shown(text: str) -> None:
            if live is not None:
                live.streamed(text)
            self.emit(TextDelta(text))

        def delta(piece: Delta) -> None:
            nonlocal native
            if isinstance(piece, TextDelta):
                if text := scrubber.feed(piece.text):
                    shown(text)
                if scrubber.hidden and not native:
                    self.emit(ReasoningDelta(scrubber.hidden))
                return
            native = native or isinstance(piece, ReasoningDelta)
            self.emit(piece)

        def call() -> AssistantTurn:
            self.tools.check_profile()
            if self.displayed and self.hooks is not None:
                self.hooks.stream_started()   # main's on_stream_start: the shown reply's call begins
            try:
                return self.caller.complete(request, on_delta=delta if self.displayed else None,
                                            on_notice=self.notice, cancel=cancel or self.cancel)
            finally:
                if tail := scrubber.flush():   # what was held back as a possible tag and was not one
                    shown(tail)

        return self.hooks.model_call(self.caller, request, "main", call) if self.hooks is not None else call()

    def notice(self, notice: Notice) -> None:
        if isinstance(notice, Reshaped) and notice.reason is Reason.multimodal_tool_content_unsupported \
                and self.pictures is not None:
            self.pictures.refused()
        if isinstance(notice, Reshaped) and notice.pictures is not None and self.pictures is not None:
            self.pictures.keep_within(notice.pictures)
        if isinstance(notice, Waiting) and not notice.cycle:
            self.emit(Retrying(notice.reason.value, notice.delay, notice.attempt))
            return
        self.emit(RouteChanged(notice, notice.text()))


@dataclass(slots=True)
class _State:
    start: int = 0                     # the turn's user row in the transcript
    api_calls: int = 0
    last_text: str = ""               # last nonempty reply before a stop, possibly followed by tools
    truncation_retried: bool = False
    parts: list[tuple[str, bool]] = field(default_factory=list)   # a stopped-short reply's text, dropped?
    continued: int = 0                 # replies of this turn that stopped short
    redirects: int = 0                 # requests a redirect cut since the last reply
    calls: tuple[ToolCall, ...] = ()
    sent: dict[str, str] = field(default_factory=dict)   # call id -> arguments as the model wrote them
    mutations: MutationLedger | None = None
    budget_warned: bool = False
    refunded: int = 0                  # rounds whose only calls were execute_code: they do not use the budget
    stopped_in_call: bool = False      # the stop cut a model call (main's `interrupted_during_api_call`)
    guard: loop_guard.LoopGuard = field(default_factory=loop_guard.LoopGuard)   # tool-call loops (`main`'s guardrails)
    guarded: set[str] = field(default_factory=set)   # calls the guard answered instead of running them
    # A reply with nothing visible and no call (`empty_reply`): the reminder the next request ends with, until a
    # reply arrives; whether the after-tools one was sent; reasoning reminders sent; paid retries of this streak.
    hint: str | None = None
    nudged_after_tools: bool = False
    reminders: int = 0
    empty_retries: int = 0
    empties: list[empty_reply.Attempt] = field(default_factory=list)
    housekeeping_line: str | None = None   # a housekeeping round's words: the answer if the next reply is empty


def run_turn(turn: Turn, message: UserMessage, uid: str | None = None) -> TurnResult:
    """Run a turn for *message* (the user row is stored under *uid*)."""
    state, phase = _State(start=len(turn.transcript.messages)), Phase.REQUEST
    state.guard = loop_guard.LoopGuard(loop_guard.GuardConfig.read(turn.tools.config, turn.tools.platform))
    if turn.verify_mutations:
        state.mutations = MutationLedger(turn.tools.cwd)
    turn.transcript.append_user(message, uid=uid)
    result: TurnResult | None = None
    try:
        while result is None:
            outcome = _step(turn, state, phase)
            match outcome:
                case Continue(next_phase):
                    phase = next_phase
                case Restart(_, delay):
                    if turn.cancel.wait(units.seconds(delay)):
                        result = _interrupted(turn, state)
                case TurnResult():
                    result = outcome
    except (Cancelled, KeyboardInterrupt):
        result = _interrupted(turn, state)
    except Exception as error:   # an error of the agent's own: the turn ends, the conversation goes on (harness 4)
        result = _crashed(state, error)
    finally:
        reason = result.reason.value if result else "error"
        for call, outcome in turn.transcript.close_open(reason):
            turn.emit(ToolFinished(call, outcome.status, outcome.content))
        if result is not None and result.reason is EndReason.ERROR \
                and turn.transcript.messages[-1].get("role") in ("user", "tool"):
            # `main` keeps its words as the turn's reply, so `continue` answers them (finalize_turn)
            turn.transcript.append_assistant(AssistantTurn(result.notice, (), Finish.STOP))
        if result is not None and result.reason is EndReason.INTERRUPTED:
            result = replace(result, interrupted_text=checkpoint(state.last_text) or "")
            messages = turn.transcript.messages
            if messages and messages[-1].get("role") == "tool":
                turn.transcript.append_interrupted()
    return replace(_verified(result, state), api_calls=state.api_calls)


def _verified(result: TurnResult, state: _State) -> TurnResult:
    """A reply (or the cap's summary) gets `main`'s footer naming this turn's failed edits."""
    if state.mutations is None or not result.text or result.reason not in (EndReason.ANSWER, EndReason.BUDGET):
        return result
    footer = state.mutations.footer()
    return replace(result, text=f"{result.text.rstrip()}\n\n{footer}") if footer else result


def _interrupted(turn: Turn, state: _State) -> TurnResult:
    """The turn ended on its stop: `main`'s exit reason names a system that stopped it (a shutdown, the scheduler, a
    watchdog) apart from a person (#112647), and a stop that cut a model call apart from one between steps."""
    stop = turn.cancel.stop or Stop()
    return TurnResult(EndReason.INTERRUPTED, error=stop.reason, api_calls=state.api_calls,
                      exit_reason=stop.exit_reason(during_call=state.stopped_in_call))


def _crashed(state: _State, error: Exception) -> TurnResult:
    """`main`'s `local_processing_error` (agent/turn_loop_errors.py): the error is logged with its traceback, the
    person is told in `main`'s words that the message is saved and how to go on, and the open calls are closed
    (the one exit). `main` retries an error it traces to its API helpers up to 8 times first; here the model
    layer has already retried what it can, so what escapes it is a defect and is not sent again. As in `main`
    the turn is incomplete, not failed: its words are its reply (no breaker strike, no failed run)."""
    log.error("turn stopped by an internal error after API call #%d", state.api_calls, exc_info=error)
    words = f"Error during local message processing after API call #{state.api_calls}: {error!s}"
    said = failures.internal_error(error)
    return TurnResult(EndReason.ERROR, text=said, error=words, notice=said, api_calls=state.api_calls,
                      exit_reason=f"local_processing_error({words[:80]})")


def _step(turn: Turn, state: _State, phase: Phase) -> Outcome:
    if turn.cancel.is_set:
        return _interrupted(turn, state)
    return _request(turn, state) if phase is Phase.REQUEST else _tools(turn, state)


def _request(turn: Turn, state: _State) -> Outcome:
    limit = turn.limits.max_iterations
    if limit is not None and state.api_calls >= limit:
        return replace(_budget_summary(turn, limit), exit_reason=f"max_iterations_reached({state.api_calls}/{limit})")
    request = _request_for(turn, state)
    uid = ids.message_uid(uuid.uuid4().hex)
    turn.emit(MessageStarted(uid))
    try:
        reply, correction = _call(turn, request)
    except (Cancelled, KeyboardInterrupt):
        state.stopped_in_call = True
        partial = turn.live.interrupted_text() if turn.live is not None else ""
        if partial is None:
            turn.transcript.append_interrupted(uid=uid)
            return replace(_interrupted(turn, state), notice=LOOP)
        if partial:
            state.last_text = partial
            turn.transcript.append_interrupted(partial, uid=uid)
        raise
    except ModelError as error:
        # The model layer has taken its steps of the ladder; the first of ours decides.
        classified = error.classified
        if agent_step(classified.ladder) is Action.COMPRESS and turn.compactor is not None \
                and (surface := turn.compactor.overflow(classified.message)) is not None:
            turn.surface = surface
            return Restart(classified.reason.value, 0.0)
        return TurnResult(EndReason.MODEL_ERROR, error=f"{classified.reason.value}: {classified.message}",
                          failure=classified, failed_on=error.route or turn.caller.route, attempts=error.attempts,
                          notice=failures.model_error(classified, error.route or turn.caller.route,
                                                      attempts=error.attempts, partial=_acted(turn, state),
                                                      home=_shown_home(turn)))
    if correction is not None:
        return _redirected(turn, state, correction, uid)
    assert reply is not None
    turn.emit(Replied(reply, turn.caller.route))
    state.api_calls += 1
    state.redirects = 0
    state.hint = None   # a reminder goes with one request: a recovered round never sends it again
    outcome = _intake(turn, state, reply, uid)
    if reply.text.strip() and not isinstance(outcome, Restart):
        state.last_text = reply.text
    if reply.usage is not None:
        if turn.compactor is not None:  # the count covers the request and the reply `_intake` appended
            turn.compactor.observe(reply.usage, len(turn.transcript.messages))
        turn.emit(UsageReported(reply.usage))
    return outcome


# The steps of an error's recovery ladder this loop owns; `hermes.model.CALLER_STEPS` are the model
# layer's. A ladder that names none of ours ends in ABORT once the model layer gives up.
AGENT_STEPS = frozenset({Action.COMPRESS, Action.ABORT})


def agent_step(ladder: tuple[Action, ...]) -> Action:
    return next((step for step in ladder if step in AGENT_STEPS), Action.ABORT)


def _call(turn: Turn, request: ChatRequest) -> tuple[AssistantTurn | None, Correction | None]:
    """The reply, or the correction that cut the request (a reply that crossed a redirect is
    dropped: the correction is newer)."""
    if turn.live is None:
        return turn.call(request), None
    try:
        with turn.live.requesting() as cancel:
            reply = turn.call(request, cancel)
    except Cancelled:
        # A request has its own cancellation signal for redirects. A profile
        # handoff interrupts the enclosing turn and keeps its explanation.
        turn.tools.check_profile()
        if turn.cancel.is_set or (correction := turn.live.take()) is None:
            raise
        return None, correction
    return reply, turn.live.take()


def _redirected(turn: Turn, state: _State, correction: Correction, uid: ids.MessageUid) -> Outcome:
    """`main`'s redirect: the cut reply's visible text stays as an assistant row (a hidden
    placeholder when there was none), the correction follows as the user's row (the model is sent
    it with the interruption's context), and the same iteration asks again. Bounded like `main`:
    past `agent.api_max_retries` restarts the turn ends and the correction comes back to the host.
    The cut reply keeps the uid its `MessageStarted` announced: a host merging by id retires the
    streamed copy."""
    state.redirects += 1
    if state.redirects > turn.limits.max_retries:
        if turn.live is not None:
            turn.live.give_back(correction)
        return TurnResult(EndReason.INTERRUPTED, error="redirect_restart_limit_exceeded",
                          exit_reason="redirect_restart_limit_exceeded")
    _deliver_steers(turn)
    messages = turn.transcript.messages
    if not messages or messages[-1].get("role") != "assistant":
        visible = correction.visible
        turn.transcript.append_assistant(AssistantTurn(visible or PLACEHOLDER, (), Finish.OTHER), uid=uid,
                                         shown=None if visible else "", display_kind=None if visible else "hidden")
    state.last_text = correction.visible or ""
    turn.transcript.append_user(correction.message(), uid=correction.uid)
    return Continue(Phase.REQUEST)


def _acted(turn: Turn, state: _State) -> bool:
    """A tool call of this turn may have had effects (the partial notice, not "not processed")."""
    return any(row.get("role") == "tool" or row.get("tool_calls") for row in turn.transcript.messages[state.start:])


def _shown_home(turn: Turn) -> str:
    home, user = str(turn.tools.home.path), turn.environ.get("HOME", "")
    return "~" + home[len(user):] if user and home.startswith(user.rstrip("/") + "/") else home


def _request_for(turn: Turn, state: _State) -> ChatRequest:
    """The next request: steers delivered after the newest tool results (the one point a steer is
    consumed), then compacted when it would cross the trigger."""
    messages = turn.transcript.messages
    after_tools = bool(messages) and messages[-1].get("role") == "tool"
    _deliver_steers(turn)
    request = turn.chat()
    site = "post_tool" if after_tools else "pre_api" if state.api_calls else "preflight"
    if turn.compactor is not None and (surface := turn.compactor.before(request, site)) is not None:
        turn.surface = surface
        request = turn.chat()
    if state.hint:
        request = replace(request, messages=empty_reply.with_hint(request.messages, state.hint))
    return request


def _deliver_steers(turn: Turn) -> None:
    """Steers join the turn only right after tool results (the rows before are sent and cached)."""
    messages = turn.transcript.messages
    if turn.inbox is None or not messages or messages[-1].get("role") != "tool":
        return
    taken = turn.inbox.take()
    if not taken:
        return
    uids = tuple(steer.uid or uuid.uuid4().hex for steer in taken)
    if any(steer.files for steer in taken):
        message = _steer_with_files(turn, taken)
        turn.tools = replace(turn.tools, turn_images=(*turn.tools.turn_images,
                                                      *(i.named for i in message.images if i.hinted)))
    else:
        message = UserMessage((steer_part("\n".join(steer.words for steer in taken), turn.transcript.system),))
    turn.transcript.append_user(message, uid=uids[0])
    turn.emit(SteersLanded(uids))


def _steer_with_files(turn: Turn, taken: Sequence[PendingSteer]) -> UserMessage:
    """Steers that carry files: the lead (or the old markers where the pinned prompt names them) around the
    person's words with their files, and the pictures as the route takes them, the same as an idle message's.
    Resolved here, on the turn's thread, so a picture described by the side model costs the turn, not the sender,
    and the route that decides is the one this request goes to."""
    words = "\n".join(steer.words for steer in taken if steer.words)
    message = UserMessage((Typed(words, tuple(u for steer in taken for u in steer.uploads)),))
    pictures = tuple(p for steer in taken for p in steer.pictures)
    if pictures and turn.pictures is not None:
        message = turn.pictures.message(message, pictures, turn.emit, turn.cancel)
    message = message.plus(*(PluginContext(steer.context) for steer in taken if steer.context))
    if LEGACY_STEER_OPEN in turn.transcript.system:
        return UserMessage((Bare(Kind.STEER, LEGACY_STEER_OPEN), *message.parts, Bare(Kind.STEER, LEGACY_STEER_CLOSE)))
    return UserMessage((Note(Kind.STEER, STEER_LEAD), *message.parts))


def _hint(turn: Turn, call: ToolCall, arguments: str) -> str | None:
    """The project context files of the directories *call* reaches for the first time in this stretch of the
    conversation (`prompt.hints`), as text to append to its result."""
    ctx = turn.tools
    try:
        parsed = json.loads(arguments) if arguments else {}
    except ValueError:
        parsed = {}
    if not isinstance(parsed, dict):
        return None
    home = Path(ctx.environ["HOME"]) if ctx.environ.get("HOME") else None

    def fresh() -> Hints:
        return Hints.at(ctx.cwd, home, read_seconds(ctx.config.data),
                        lambda path: read_block_error(str(path), path, ctx) is not None)

    return ctx.state.served(f"subdirectory_hints:{ctx.cwd}", fresh).after(call.name, parsed)


def _joined(parts: tuple[TextPart | ImagePart, ...], text: str) -> tuple[TextPart | ImagePart, ...]:
    """*parts* with *text* appended to their last text part (pictures untouched); no parts stay none."""
    last = next((i for i in range(len(parts) - 1, -1, -1) if isinstance(parts[i], TextPart)), None)
    if last is None:
        return (*parts, TextPart(text.lstrip("\n"))) if parts else parts
    target = parts[last]
    assert isinstance(target, TextPart)
    return (*parts[:last], TextPart(target.text + text), *parts[last + 1:])


def steer_part(words: str, system: str) -> Note | Bare:
    """The part a steer reaches the model in: the envelope, or the old marker where the pinned prompt
    still names it."""
    if LEGACY_STEER_OPEN in system:
        return Bare(Kind.STEER, f"{LEGACY_STEER_OPEN}\n{neutralise(words)}\n{LEGACY_STEER_CLOSE}")
    return Note(Kind.STEER, f"{STEER_LEAD}\n{words}")


def _budget_summary(turn: Turn, limit: int) -> TurnResult:
    """The cap is reached: ask once more (same tools, so the cached prefix holds) for a final
    answer in words; an empty reply is asked again once. Its text is the turn's answer."""
    error = f"reached the limit of {limit} model calls"
    turn.transcript.append_user(UserMessage.notice(BUDGET_SUMMARY_REQUEST))
    request = turn.chat()
    for _attempt in range(2):
        uid = uuid.uuid4().hex
        turn.emit(MessageStarted(uid))
        try:
            reply = turn.call(request)
        except ModelError:
            return TurnResult(EndReason.BUDGET, text=BUDGET_NO_SUMMARY.format(limit=limit), error=error)
        if stopped := _repetition(reply.finish, reply.text):
            return stopped
        if not reply.text.strip():
            continue
        text = repetition.visible(reply.text)
        if text:
            turn.transcript.append_assistant(AssistantTurn(text, (), reply.finish, reply.usage), uid=uid)
        return TurnResult(EndReason.BUDGET, text=text or BUDGET_EMPTY_SUMMARY, error=error)
    return TurnResult(EndReason.BUDGET, text=BUDGET_EMPTY_SUMMARY, error=error)


def _repetition(finish: Finish, text: str) -> TurnResult | None:
    """An exhausted limit is stronger evidence than a normal stop. A completed
    answer may legitimately repeat a phrase or list rows that share a prefix."""
    if finish is Finish.LENGTH:
        if not repetition.dominated(repetition.visible(text)):
            return None
    elif finish is not Finish.REPETITION:
        visible = repetition.visible(text)
        if len(visible) < repetition.STOP_MIN or not repetition.runaway(visible):
            return None
    error, notice = failures.repetition(finish)
    return TurnResult(EndReason.TRUNCATED, error=error, notice=notice)


def _intake(turn: Turn, state: _State, reply: AssistantTurn, uid: ids.MessageUid) -> Outcome:
    """A reply that stopped short is continued (`_continue`); a cut-off call is never stored or run:
    retry the request once, then end the turn."""
    text = reply.text
    if not reply.tool_calls:
        if state.parts and reply.finish not in (Finish.LENGTH, Finish.REPETITION):
            text = joined([*state.parts, (text, False)])
        if stopped := _repetition(reply.finish, text):
            return stopped
    if reply.finish is Finish.LENGTH and not reply.tool_calls and (reply.partial or not reply.truncated):
        return _continue(turn, state, reply, uid)
    if reply.truncated and not reply.tool_calls:
        if not state.truncation_retried:
            state.truncation_retried = True
            return Restart("truncated tool call", 0.0)
        return TurnResult(EndReason.TRUNCATED, error="the model's tool call was cut off twice",
                          notice=failures.truncated(turn.caller.route, partial=_acted(turn, state)))
    # Name repair and the deferred-tool rewrite change what is stored and resent, so they run
    # before the reply enters the transcript, never after.
    taken = (str(call.get("id") or "") for row in turn.transcript.messages if row.get("role") == "assistant"
             for call in row.get("tool_calls") or ())
    calls = tuple(normalize(call, turn.surface) for call in call_ids.settle(reply.tool_calls, taken))
    if not calls and not reply_text(reply.text):   # this reply's own words, as `main` judges the final one
        return _empty(turn, state, reply, reply.text, uid)
    state.empty_retries = 0
    if calls:   # a landed round re-arms the after-tools nudge and the reasoning reminders (`main`'s tool round)
        state.nudged_after_tools, state.reminders = False, 0
        state.housekeeping_line = empty_reply.housekeeping_line(
            state.housekeeping_line, frozenset(call.name for call in calls), reply_text(reply.text))
    # The transcript keeps the model's own argument text (requests send the canonical form); the
    # handler reads it as written (key order is content: an output_schema is quoted back to a child).
    state.sent = {call.id: call.arguments for call in calls}
    state.calls = turn.transcript.append_assistant(replace(reply, tool_calls=calls), uid=uid)
    if state.calls:
        return Continue(Phase.TOOLS)
    return TurnResult(EndReason.ANSWER, text=reply_text(text),
                      exit_reason=f"text_response(finish_reason={reply.finish})")


def _empty(turn: Turn, state: _State, reply: AssistantTurn, text: str, uid: ids.MessageUid) -> Outcome:
    """A reply with nothing visible and no call is asked again, never stored, in `main`'s order (`empty_reply`)."""
    if reply.finish is not Finish.TOOL_CALLS \
            and empty_reply.machinery_turn(turn.transcript.messages, turn.transcript.typed):
        turn.transcript.append_assistant(replace(reply, text=empty_reply.QUIET, tool_calls=()), uid=uid)
        return TurnResult(EndReason.ANSWER, text="", exit_reason=empty_reply.NO_REPLY)
    if (line := state.housekeeping_line) is not None:
        # The words were streamed with the round; the closing row carries them so the turn ends answered.
        state.housekeeping_line = None
        turn.transcript.append_assistant(AssistantTurn(line, (), Finish.STOP, reply.usage), uid=uid)
        return TurnResult(EndReason.ANSWER, text=line, exit_reason=empty_reply.FALLBACK)
    inline = empty_reply.inline_thinking(text)
    if not state.nudged_after_tools and not inline \
            and any(row.get("role") == "tool" for row in turn.transcript.messages[-5:]):
        state.nudged_after_tools = True
        state.hint = empty_reply.AFTER_TOOLS
        return Continue(Phase.REQUEST)
    reasoned = bool(reply.reasoning or reply.reasoning_details) or inline
    if reasoned and state.reminders < empty_reply.REMINDERS:
        state.reminders += 1
        state.hint = empty_reply.ONLY_REASONING
        return Continue(Phase.REQUEST)
    if state.empty_retries == 0:
        state.empties.clear()
    route = turn.caller.route
    state.empties.append(empty_reply.attempt(reply, route.model, route.provider, generated=reasoned))
    if state.empty_retries < empty_reply.RETRIES and not empty_reply.deterministic(state.empties):
        state.empty_retries += 1
        delay = empty_reply.wait(state.empty_retries)
        turn.emit(Retrying("empty_response", delay, state.empty_retries))
        return Restart("empty response", delay)
    # The reasoning stays beside the sentinel; the text never carries it, so `continue` does not replay it.
    turn.transcript.append_assistant(replace(reply, text=empty_reply.SENTINEL, tool_calls=(),
                                             reasoning=reply.reasoning or inline_reasoning(text) or None), uid=uid)
    return TurnResult(EndReason.ANSWER, text=empty_reply.SENTINEL, exit_reason=empty_reply.EXHAUSTED)


def _continue(turn: Turn, state: _State, reply: AssistantTurn, uid: ids.MessageUid) -> Outcome:
    """`main`'s length continuation: the words so far stay as an assistant row (none when there were
    none), a nudge follows as a user row and the model is asked again; the fourth reply that stops
    short ends the turn with what arrived. A dropped stream's nudge says the cut was the network's
    (naming a call it was writing); an output cap's says to finish directly."""
    state.continued += 1
    # A part that was all reasoning leaves no row (`main` appends a non-empty one) and nothing to join: an unclosed
    # block in it would hide the parts after it. The parts are joined from their visible words.
    if (shown := visible(reply.text)).strip():
        turn.transcript.append_assistant(reply, uid=uid)
        state.parts.append((shown, reply.partial))
    if state.continued < CONTINUATIONS:
        if reply.partial and reply.truncated:
            names = (call.name or "?" for call in reply.truncated[:3])
            nudge = CONTINUED_AFTER_DROPPED_CALL.format(tools=", ".join(names))
        else:
            nudge = CONTINUED_AFTER_DROP if reply.partial else CONTINUED_AFTER_CAP
        turn.transcript.append_user(UserMessage.notice(Note(Kind.CONTINUATION, nudge)))
        return Continue(Phase.REQUEST)
    text = reply_text(joined(state.parts)) or CONTINUATION_NO_TEXT
    if turn.transcript.messages[-1].get("role") == "user":
        # A nudge is never left unanswered (`main`, #119001: it made every later turn re-truncate).
        turn.transcript.append_assistant(AssistantTurn(text, (), Finish.LENGTH, reply.usage), uid=uid)
    return TurnResult(EndReason.TRUNCATED, text=text,
                      error=f"Response remained truncated after {CONTINUATIONS} continuation attempts")


def joined(parts: Sequence[tuple[str, bool]]) -> str:
    """The parts of a continued reply as one text (`main`'s `_join_truncated_parts`): a newline between
    two parts that would touch, and after a dropped stream the words the model repeated at the seam
    left out."""
    text, after_drop = "", False
    for part, dropped in parts:
        if after_drop and text and part:
            part = part[_overlap(text[-len(part):], part):]
        if text and part and not text[-1].isspace() and not part[0].isspace():
            text += "\n"
        text, after_drop = text + part, dropped
    return text


def _overlap(before: str, after: str) -> int:
    """The longest start of *after* that *before* ends with (at least `_MIN_OVERLAP` long, else 0): the
    prefix function of `after + NUL + before` at its end."""
    if min(len(before), len(after)) < _MIN_OVERLAP:
        return 0
    probe = f"{after}\0{before}"
    border = [0] * len(probe)
    for i in range(1, len(probe)):
        k = border[i - 1]
        while k and probe[i] != probe[k]:
            k = border[k - 1]
        border[i] = k + 1 if probe[i] == probe[k] else 0
    return border[-1] if border[-1] >= _MIN_OVERLAP else 0


def _tools(turn: Turn, state: _State) -> Outcome:
    if turn.live is None:
        return _run_round(turn, state)
    with turn.live.running_tools():
        return _run_round(turn, state)


def _run_round(turn: Turn, state: _State) -> Outcome:
    """The reply's calls in the planner's segments (`rounds.plan`): a parallel segment's calls start together and
    are answered in order once all have ended; the rest run one after another. The batch budget counts every result
    already answered, in either kind of segment. A stop between calls or segments leaves the rest unstarted."""
    calls, transcript = state.calls, turn.transcript
    settled = 0  # characters already answered in this batch: each result is fitted as it arrives
    left = list(calls)
    while left:
        if turn.cancel.is_set:
            break  # the turn's exit answers the calls that never started
        # Planned again before each segment: a command in the last one may have moved the directory relative paths
        # start from, and the claims must name the files the next calls will really open.
        segment = plan_round([call_access(call.name, state.sent.get(call.id, call.arguments), turn.surface,
                                          turn.tools) for call in left])[0]
        group, left = left[:len(segment.calls)], left[len(segment.calls):]
        if segment.parallel:
            for call in group:
                transcript.start(call.id)
                turn.emit(ToolStarted(call))
            runs = _run_together(turn, state, group, deadline.limit(turn.tools.config, turn.tools.environ))
            fitted = fit_batch([(call, ran.outcome) for call, ran in zip(group, runs, strict=True)], turn.tools,
                               settled)
            for call, ran, outcome in zip(group, runs, fitted, strict=True):
                settled += result_chars(outcome)
                _answer(turn, state, call, _fitted(ran, outcome))
            continue
        for call in group:
            if turn.cancel.is_set:
                break
            transcript.start(call.id)
            turn.emit(ToolStarted(call))
            ran = _run_alone(turn, state, call)
            outcome = fit_batch([(call, ran.outcome)], turn.tools, settled)[0]
            settled += result_chars(outcome)
            _answer(turn, state, call, _fitted(ran, outcome))
    if calls and all(call.name == "execute_code" for call in calls):
        # `main` refunds the iteration of a round that only ran programs once its results are in (turn_tool_round.py:
        # programmatic tool calling is cheap), so a warning this round crossed stays on it; the reported call count
        # stays the true one.
        state.refunded += 1
    state.calls = ()
    if (halt := state.guard.halt) is not None:
        return _guard_halt(turn, halt)
    return Continue(Phase.REQUEST)


def _guard_halt(turn: Turn, halt: loop_guard.Decision) -> TurnResult:
    """A call the loop guard ends the turn on (a cap reached, or one tool failing past `hard_stop_after` where hard
    stops are on): the round is answered, and the person is told in words why the turn ended (`main`'s
    `_toolguard_controlled_halt_response`, exit `guardrail_halt`)."""
    text = loop_guard.HALT_REPLY.format(tool=halt.tool or "the same tool", count=halt.count)
    reply = ids.message_uid(uuid.uuid4().hex)
    turn.emit(MessageStarted(reply))
    if turn.displayed:
        turn.emit(TextDelta(text))
    turn.transcript.append_assistant(AssistantTurn(text, (), Finish.STOP), uid=reply)
    return TurnResult(EndReason.ANSWER, text, exit_reason="guardrail_halt")


# At most this many calls of one parallel segment run at once; the rest wait for a slot (`main`'s _MAX_TOOL_WORKERS).
_TOGETHER = 8


def _run_alone(turn: Turn, state: _State, call: ToolCall) -> Ran:
    """A call of a sequential segment: on the turn's own thread when it has no deadline (`deadline.for_call`: none
    configured, or a tool that watches its own wait), else as a segment of one under its own (`main` ededa8c4f1)."""
    name, args = _target(turn, call.name, _arguments(state.sent.get(call.id, call.arguments)))
    spec = turn.surface.lookup(name)
    limit = deadline.for_call(spec, args, turn.tools) if spec is not None else None
    return _run(turn, state, call) if limit is None else _run_together(turn, state, [call], limit)[0]


def _run_together(turn: Turn, state: _State, group: Sequence[ToolCall], limit: units.Seconds | None) -> list[Ran]:
    """Run a segment's calls at once, each on a thread of the segment's own owner, under one deadline of *limit*
    seconds (`registry.deadline`; None: none). A call still running at the deadline is answered as timed out and told
    to stop (its own `Cancel`, never the turn's: the turn goes on); its thread is left to end by itself, reported by
    the owner, never joined, and whatever it does after is not heard: a progress line is dropped, its result is never
    answered. A call still waiting for a slot then never starts (`main` 042a2cf3d7). The after hooks hear of a late
    call once, at the deadline, with what the model reads (`main` `_unfinished_tool_result`), unless its own end was
    being reported to them right then."""
    due = None if limit is None else deadline.Deadline(time.monotonic(), limit, turn.human_wait_s())
    slots = threading.Semaphore(_TOGETHER)
    own = [Cancel() for _ in group]
    answers = [Answered() for _ in group]

    def work(abandoned: Abandoned, call: ToolCall, cancel: Cancel, answered: Answered) -> Ran | None:
        with slots:
            if abandoned.stopped:
                return None
            return _run(turn, state, call, cancel, abandoned, answered)

    jobs = Background("tool round")
    with ExitStack() as linked:
        for cancel in own:   # a stop of the turn reaches every call
            linked.enter_context(turn.cancel.on_cancel(partial(_follow, cancel, turn.cancel)))
        started = [jobs.thread(call.name, work, call, cancel, answered)
                   for call, cancel, answered in zip(group, own, answers, strict=True)]
        for job in started:
            if not _settled(job, due, turn):
                break
        ended = [job.outcome() for job in started]   # a result that landed by now wins over the timeout's words
    runs: list[Ran] = []
    for call, cancel, answered, end in zip(group, own, answers, ended, strict=True):
        match end:
            case Returned(value=Ran() as ran):
                runs.append(ran)
            case Raised():
                pass   # raised below, once every late call is told to stop
            case _:
                assert limit is not None, "only a deadline leaves a call running"
                name, args = _target(turn, call.name, _arguments(state.sent.get(call.id, call.arguments)))
                cancel.set(Stop.by(StopIssuer.TIMED_OUT, f"{name} timed out after {limit:.1f}s"))
                text = deadline.timed_out(name, limit)
                if answered.by_turn():
                    after_hooks(replace(turn.tools, call_id=call.id), name, args, text, Status.TIMED_OUT,
                                units.to_millis(limit))
                runs.append(Ran(ToolOutcome(text, Status.TIMED_OUT, deferred_tool=name if name != call.name else None),
                                0, False, limit))
    jobs.close(units.seconds(0) if any(end is None for end in ended) else None)
    for end in ended:
        if isinstance(end, Raised):
            raise end.error
    return runs


def _follow(cancel: Cancel, turn: Cancel) -> None:
    """Stop *cancel* for the reason the turn stopped."""
    cancel.set(turn.stop or Stop())


def _settled(job: Job, due: deadline.Deadline | None, turn: Turn) -> bool:
    """Wait for *job* until *due* (None: as long as it takes); whether it ended. A person's waiting meanwhile moves
    the deadline out, so a wait that ran out is measured again before the job is given up on."""
    def left() -> units.Seconds | None:
        return None if due is None else units.seconds(max(0.0, due.left(time.monotonic(), turn.human_wait_s())))
    while job.wait(left()) is None:
        if not left():
            return False
    return True


def _run(turn: Turn, state: _State, call: ToolCall, cancel: Cancel | None = None,
         abandoned: Abandoned | None = None, answered: Answered | None = None) -> Ran:
    """*call* run through the registry; *cancel* stops it alone (else the turn's stop does), and once *abandoned* is
    set its progress lines are not heard."""
    written = replace(call, arguments=state.sent.get(call.id, call.arguments))
    decision = state.guard.before(*_target(turn, call.name, _arguments(written.arguments)))
    if not decision.runs:   # a replay refused with a steer, or a per-turn cap reached: the call is not run
        state.guarded.add(call.id)
        if marks := loop_guard.mark("loop_detected", decision.code):
            turn.emit(LoopGuarded(marks))
        steer = decision.action is loop_guard.Action.STEER
        return Ran(ToolOutcome(decision.refusal(), Status.OK if steer else Status.DENIED,
                               denied_by=None if steer else "policy"), 0, False, 0.0)
    return run_tool(written, turn.surface, _context(turn, call, cancel, abandoned, answered))


def _arguments(text: str) -> dict[str, object]:
    """A call's arguments as the guard compares them (anything but a JSON object: none)."""
    try:
        parsed = json.loads(text) if text else {}
    except ValueError:
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _target(turn: Turn, name: str, args: dict[str, object]) -> tuple[str, dict[str, object]]:
    """The tool the guard counts: a `tool_call` bridge call is the tool it names (`main` peels the bridge before its
    guardrails, `_unwrap_tool_search_call`), when that tool is on the surface; anything else is itself."""
    if name != tool_search.CALL:
        return name, args
    resolved = tool_search.resolve_call(args, turn.surface)
    if isinstance(resolved, tuple) and turn.surface.lookup(resolved[0]) is not None:
        return resolved[0], dict(resolved[1])
    return name, args


def _guarded(state: _State, turn: Turn, call: ToolCall, outcome: ToolOutcome) -> ToolOutcome:
    """*outcome* with what the loop guard adds to a call that ran: a stub for a byte-identical repeat, the warning
    or halt line, the identical-call notice (`main` observes the result as the tool returned it). A call that never
    reached its tool (stopped, refused by a hook or by the guard itself) is not observed."""
    if call.id in state.guarded or outcome.status in (Status.NOT_RUN, Status.OUTCOME_UNKNOWN, Status.TIMED_OUT) \
            or outcome.denied_by == "hook":
        return outcome
    name, args = _target(turn, call.name, _arguments(state.sent.get(call.id, call.arguments)))
    added = state.guard.answer(name, args, outcome.content, failed=outcome.status is not Status.OK, call_id=call.id,
                               pictures=bool(outcome.parts))
    if added.marks:
        turn.emit(LoopGuarded(added.marks))
    if added.stub is None and not added.notes:
        return outcome
    tail = "".join("\n\n" + note for note in added.notes)
    return replace(outcome, content=added.apply(outcome.content),
                   parts=_joined(outcome.parts, tail) if outcome.parts else ())


def _fitted(ran: Ran, outcome: ToolOutcome) -> Ran:
    """*ran* with the batch budget's outcome: a result the batch saved to a file counts as capped."""
    return ran if outcome is ran.outcome else replace(ran, outcome=outcome, capped=True)


def _context(turn: Turn, call: ToolCall, cancel: Cancel | None = None, abandoned: Abandoned | None = None,
             answered: Answered | None = None) -> ToolContext:
    """The handler's context for *call*: its questions and progress lines name the call."""
    asker = turn.asking.for_call(call) if turn.asking is not None else None

    def progress(text: str) -> None:
        if abandoned is None or not abandoned.stopped:
            turn.emit(ToolProgress(call, text))
    return replace(turn.tools, ask=asker, progress=progress, cancel=cancel or turn.tools.cancel, answered=answered)


def _answer(turn: Turn, state: _State, call: ToolCall, ran: Ran) -> None:
    """The result is stored as sent: neutralised (outside text never passes for a notice), and the
    budget notice joins it before it is stored, never after."""
    outcome = ran.outcome
    limit, ratio = turn.limits.max_iterations, turn.limits.budget_warning
    if outcome.parts:
        outcome = turn.pictures.tool_message(call.name, outcome) if turn.pictures else replace(outcome, parts=())
    sent = for_model(call.name, _guarded(state, turn, call, outcome))
    if turn.hints and (hint := _hint(turn, call, state.sent.get(call.id, call.arguments))) is not None:
        sent = replace(sent, content=f"{sent.content}{hint}", parts=_joined(sent.parts, hint))
    if ratio is not None and limit is not None and limit > 1 and not state.budget_warned \
            and not turn.cancel.is_set and state.api_calls - state.refunded >= min(ratio * limit, limit - 1):
        state.budget_warned = True
        notice = render(Note(Kind.BUDGET, BUDGET_WARNING.format(used=state.api_calls - state.refunded,
                                                                maximum=limit)))
        sent = replace(sent, content=f"{sent.content}\n\n{notice}",
                       parts=(*sent.parts, TextPart(notice)) if sent.parts else ())
    if turn.transcript.add_result(call.id, sent, took=ran.took):
        if state.mutations is not None:
            state.mutations.record(call.name, state.sent.get(call.id, call.arguments), outcome.status, outcome.content)
        turn.emit(ToolFinished(call, outcome.status, outcome.content, ran.produced, ran.capped, outcome.denied_by,
                               outcome.stopped))
