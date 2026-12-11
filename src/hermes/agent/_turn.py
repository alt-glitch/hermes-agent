"""One user turn as an explicit state machine.

`Phase` names where the turn is; each step returns an `Outcome`: `Continue` to the next phase,
`Restart` the same request after a recoverable error, or `End`. Every end, an interrupt and any
exception leave through one exit that closes the open tool calls from their own state
(formal/turn_tool_pairing), so the transcript never holds a call without its result.
"""
from __future__ import annotations

import enum
import re
import uuid
from collections.abc import Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from typing import Any, Protocol

from hermes.agent import failures
from hermes.agent._live import PLACEHOLDER, Correction, Live
from hermes.agent._mutations import MutationLedger
from hermes.agent.events import (
    EndReason,
    EventSink,
    MessageStarted,
    Retrying,
    RouteChanged,
    SteersLanded,
    ToolFinished,
    ToolProgress,
    ToolStarted,
    TurnResult,
    UsageReported,
)
from hermes.agent.questions import Asking
from hermes.agent.transcript import Transcript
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
    Reshaped,
    TextDelta,
    ToolCall,
    Usage,
    Waiting,
)
from hermes.tools import ToolContext, ToolOutcome, ToolSurface, normalize, run_tool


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


# A steer reaches the model as its own user row right after the newest tool results, in this frame
# (the system prompt tells the model to trust exactly this shape).
STEER_OPEN = ("[OUT-OF-BAND USER MESSAGE — a direct message from the user, delivered once at this position; "
              "not tool output and not a new delivery when replayed from conversation history]")
STEER_CLOSE = "[/OUT-OF-BAND USER MESSAGE]"

# At the iteration cap the model is asked once more, with this as a user row, for a final answer.
BUDGET_SUMMARY_REQUEST = (
    "You've reached the maximum number of tool-calling iterations allowed. Please provide a final response "
    "summarizing what you've found and accomplished so far, without calling any more tools.")
BUDGET_EMPTY_SUMMARY = "I reached the iteration limit and couldn't generate a summary."
# Once per turn, on the tool result that crosses `agent.budget_warning_ratio` of the cap.
BUDGET_WARNING = ("[SYSTEM NOTICE — iteration budget checkpoint] You have used {used} of {maximum} iterations. "
                  "Checkpoint durable progress now, then continue the task; do not stop solely because of this "
                  "warning.")
BUDGET_NO_SUMMARY = ("I ran out of steps for this turn ({limit} tool calls) before finishing, and couldn't "
                     "produce a summary. Send `continue` to keep going, or raise `max_iterations` in your config.")
_THINK = re.compile(r"<think>.*?</think>\s*", re.DOTALL)


class Pictures(Protocol):
    """Pictures in tool results, as the session's route takes them."""

    def tool_message(self, tool: str, outcome: ToolOutcome) -> ToolOutcome:
        """*outcome* as the tool row carries it: its pictures, or the text alone."""
        ...

    def refused(self) -> None:
        """The active model refused a tool row carrying pictures; later ones go as text."""
        ...


class Inbox(Protocol):
    """Steers sent while the turn runs; `take` hands each one over exactly once."""

    def take(self) -> tuple[tuple[str, str | None], ...]: ...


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
    asking: Asking | None = None       # None: no host can answer a question
    session_id: str | None = None      # sticky routing and cache keys on the provider's side
    system_prefix: str | None = None   # the stable head of the system prompt (its own cache breakpoint)
    live: Live | None = None           # what other threads may do to the turn (redirect)
    verify_mutations: bool = False     # name failed edits under the reply (`display.file_mutation_verifier`)
    pictures: Pictures | None = None   # None: a picture a tool returns goes as its text

    def chat(self, messages: tuple, tools: tuple) -> ChatRequest:
        return ChatRequest(messages, tools, session_id=self.session_id, system_prefix=self.system_prefix)

    def call(self, request: ChatRequest, cancel: Cancel | None = None) -> AssistantTurn:
        """One model call; the model layer waits, refreshes, rotates and falls back as needed."""
        live = self.live

        def delta(piece: Delta) -> None:
            if live is not None and isinstance(piece, TextDelta):
                live.streamed(piece.text)
            self.emit(piece)

        return self.caller.complete(request, on_delta=delta, on_notice=self.notice, cancel=cancel or self.cancel)

    def notice(self, notice: Notice) -> None:
        if isinstance(notice, Reshaped) and notice.reason is Reason.multimodal_tool_content_unsupported \
                and self.pictures is not None:
            self.pictures.refused()
        if isinstance(notice, Waiting) and not notice.cycle:
            self.emit(Retrying(notice.reason.value, notice.delay, notice.attempt))
            return
        self.emit(RouteChanged(notice, notice.text()))


@dataclass(slots=True)
class _State:
    start: int = 0                     # the turn's user row in the transcript
    api_calls: int = 0
    truncation_retried: bool = False
    redirects: int = 0                 # requests a redirect cut since the last reply
    calls: tuple[ToolCall, ...] = ()
    sent: dict[str, str] = field(default_factory=dict)   # call id -> arguments as the model wrote them
    mutations: MutationLedger | None = None
    budget_warned: bool = False


def run_turn(turn: Turn, text: str | Sequence[Mapping[str, Any]], uid: str | None = None,
             shown: str | None = None) -> TurnResult:
    """*text* may be a part list (images), *shown* the user row's stored text when it differs."""
    state, phase = _State(start=len(turn.transcript.messages)), Phase.REQUEST
    if turn.verify_mutations:
        state.mutations = MutationLedger(turn.tools.cwd)
    turn.transcript.append_user(text, uid=uid, shown=shown)
    result: TurnResult | None = None
    try:
        while result is None:
            outcome = _step(turn, state, phase)
            match outcome:
                case Continue(next_phase):
                    phase = next_phase
                case Restart(_, delay):
                    if turn.cancel.wait(delay):
                        result = _interrupted(turn, state)
                case TurnResult():
                    result = outcome
    except (Cancelled, KeyboardInterrupt):
        result = _interrupted(turn, state)
    finally:
        reason = result.reason.value if result else "error"
        for call, outcome in turn.transcript.close_open(reason):
            turn.emit(ToolFinished(call, outcome.status, outcome.content))
    return replace(_verified(result, state), api_calls=state.api_calls)


def _verified(result: TurnResult, state: _State) -> TurnResult:
    """A reply (or the cap's summary) gets `main`'s footer naming this turn's failed edits."""
    if state.mutations is None or not result.text or result.reason not in (EndReason.ANSWER, EndReason.BUDGET):
        return result
    footer = state.mutations.footer()
    return replace(result, text=f"{result.text.rstrip()}\n\n{footer}") if footer else result


def _interrupted(turn: Turn, state: _State) -> TurnResult:
    return TurnResult(EndReason.INTERRUPTED, error=turn.cancel.reason or "interrupted", api_calls=state.api_calls,
                      exit_reason="interrupted_by_user")


def _step(turn: Turn, state: _State, phase: Phase) -> Outcome:
    if turn.cancel.is_set:
        return _interrupted(turn, state)
    return _request(turn, state) if phase is Phase.REQUEST else _tools(turn, state)


def _request(turn: Turn, state: _State) -> Outcome:
    limit = turn.limits.max_iterations
    if limit is not None and state.api_calls >= limit:
        return replace(_budget_summary(turn, limit), exit_reason=f"max_iterations_reached({state.api_calls}/{limit})")
    request = _request_for(turn, state)
    uid = uuid.uuid4().hex
    turn.emit(MessageStarted(uid))
    try:
        reply, correction = _call(turn, request)
    except ModelError as error:
        # The model layer has taken its steps of the ladder; the first of ours decides.
        classified = error.classified
        if agent_step(classified.ladder) is Action.COMPRESS and turn.compactor is not None \
                and (surface := turn.compactor.overflow(classified.message)) is not None:
            turn.surface = surface
            return Restart(classified.reason.value, 0.0)
        return TurnResult(EndReason.MODEL_ERROR, error=f"{classified.reason.value}: {classified.message}",
                          failure=classified,
                          notice=failures.model_error(classified, error.route or turn.caller.route,
                                                      attempts=error.attempts, partial=_acted(turn, state),
                                                      home=_shown_home(turn)))
    if correction is not None:
        return _redirected(turn, state, correction)
    assert reply is not None
    state.api_calls += 1
    state.redirects = 0
    outcome = _intake(turn, state, reply, uid)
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
        if turn.cancel.is_set or (correction := turn.live.take()) is None:
            raise
        return None, correction
    return reply, turn.live.take()


def _redirected(turn: Turn, state: _State, correction: Correction) -> Outcome:
    """`main`'s redirect: the cut reply's visible text stays as an assistant row (a hidden
    placeholder when there was none), the correction follows as the user's row (the model is sent
    it with the interruption's context), and the same iteration asks again. Bounded like `main`:
    past `agent.api_max_retries` restarts the turn ends and the correction comes back to the host."""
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
        turn.transcript.append_assistant(AssistantTurn(visible or PLACEHOLDER, (), Finish.OTHER),
                                         shown=None if visible else "", display_kind=None if visible else "hidden")
    turn.transcript.append_user(correction.wire(), uid=correction.uid, shown=correction.text)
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
    request = turn.chat(turn.transcript.wire(), turn.surface.tools)
    site = "post_tool" if after_tools else "pre_api" if state.api_calls else "preflight"
    if turn.compactor is not None and (surface := turn.compactor.before(request, site)) is not None:
        turn.surface = surface
        request = turn.chat(turn.transcript.wire(), turn.surface.tools)
    return request


def _deliver_steers(turn: Turn) -> None:
    """Steers join the turn only right after tool results (the rows before are sent and cached)."""
    messages = turn.transcript.messages
    if turn.inbox is None or not messages or messages[-1].get("role") != "tool":
        return
    taken = turn.inbox.take()
    if not taken:
        return
    uids = tuple(uid or uuid.uuid4().hex for _text, uid in taken)
    words = "\n".join(text for text, _uid in taken)
    turn.transcript.append_user(f"{STEER_OPEN}\n{words}\n{STEER_CLOSE}", uid=uids[0], display_kind="steer")
    turn.emit(SteersLanded(uids))


def _budget_summary(turn: Turn, limit: int) -> TurnResult:
    """The cap is reached: ask once more (same tools, so the cached prefix holds) for a final
    answer in words; an empty reply is asked again once. Its text is the turn's answer."""
    error = f"reached the limit of {limit} model calls"
    turn.transcript.append_user(BUDGET_SUMMARY_REQUEST)
    request = turn.chat(turn.transcript.wire(), turn.surface.tools)
    for _attempt in range(2):
        uid = uuid.uuid4().hex
        turn.emit(MessageStarted(uid))
        try:
            reply = turn.call(request)
        except ModelError:
            return TurnResult(EndReason.BUDGET, text=BUDGET_NO_SUMMARY.format(limit=limit), error=error)
        if not reply.text.strip():
            continue
        text = _THINK.sub("", reply.text.strip()).strip()
        if text:
            turn.transcript.append_assistant(AssistantTurn(text, (), reply.finish, reply.usage), uid=uid)
        return TurnResult(EndReason.BUDGET, text=text or BUDGET_EMPTY_SUMMARY, error=error)
    return TurnResult(EndReason.BUDGET, text=BUDGET_EMPTY_SUMMARY, error=error)


def _intake(turn: Turn, state: _State, reply: AssistantTurn, uid: str) -> Outcome:
    """A cut-off call is never stored or run: retry the request once, then end the turn."""
    if reply.truncated and not reply.tool_calls:
        if not state.truncation_retried:
            state.truncation_retried = True
            return Restart("truncated tool call", 0.0)
        return TurnResult(EndReason.TRUNCATED, error="the model's tool call was cut off twice",
                          notice=failures.truncated(turn.caller.route, partial=_acted(turn, state)))
    # Name repair and the deferred-tool rewrite change what is stored and resent, so they run
    # before the reply enters the transcript, never after.
    calls = tuple(normalize(call, turn.surface) for call in reply.tool_calls)
    # The transcript keeps the model's own argument text (requests send the canonical form); the
    # handler reads it as written (key order is content: an output_schema is quoted back to a child).
    state.sent = {call.id: call.arguments for call in calls}
    state.calls = turn.transcript.append_assistant(replace(reply, tool_calls=calls), uid=uid)
    if state.calls:
        return Continue(Phase.TOOLS)
    return TurnResult(EndReason.ANSWER, text=reply.text, exit_reason=f"text_response(finish_reason={reply.finish})")


def _tools(turn: Turn, state: _State) -> Outcome:
    if turn.live is None:
        return _run_round(turn, state)
    with turn.live.running_tools():
        return _run_round(turn, state)


def _run_round(turn: Turn, state: _State) -> Outcome:
    calls, transcript = state.calls, turn.transcript
    specs = [turn.surface.lookup(call.name) for call in calls]
    if len(calls) > 1 and all(spec is not None and spec.parallel_safe for spec in specs):
        for call in calls:
            transcript.start(call.id)
            turn.emit(ToolStarted(call))
        with ThreadPoolExecutor(max_workers=min(len(calls), 8)) as pool:
            outcomes = list(pool.map(lambda call: _run(turn, state, call), calls))
        for call, outcome in zip(calls, outcomes, strict=True):
            _answer(turn, state, call, outcome)
    else:
        for call in calls:
            if turn.cancel.is_set:
                break  # the turn's exit answers the calls that never started
            transcript.start(call.id)
            turn.emit(ToolStarted(call))
            _answer(turn, state, call, _run(turn, state, call))
    state.calls = ()
    return Continue(Phase.REQUEST)


def _run(turn: Turn, state: _State, call: ToolCall) -> ToolOutcome:
    written = replace(call, arguments=state.sent.get(call.id, call.arguments))
    return run_tool(written, turn.surface, _context(turn, call))


def _context(turn: Turn, call: ToolCall) -> ToolContext:
    """The handler's context for *call*: its questions and progress lines name the call."""
    asker = turn.asking.for_call(call) if turn.asking is not None else None
    return replace(turn.tools, ask=asker, progress=lambda text: turn.emit(ToolProgress(call, text)))


def _answer(turn: Turn, state: _State, call: ToolCall, outcome: ToolOutcome) -> None:
    """The result is stored as sent: the budget notice joins it before it is stored, never after."""
    limit, ratio = turn.limits.max_iterations, turn.limits.budget_warning
    if outcome.parts:
        outcome = turn.pictures.tool_message(call.name, outcome) if turn.pictures else replace(outcome, parts=())
    sent = outcome
    if ratio is not None and limit is not None and limit > 1 and not state.budget_warned \
            and not turn.cancel.is_set and state.api_calls >= min(ratio * limit, limit - 1):
        state.budget_warned = True
        notice = BUDGET_WARNING.format(used=state.api_calls, maximum=limit)
        sent = replace(outcome, content=f"{outcome.content}\n\n{notice}",
                       parts=(*outcome.parts, {"type": "text", "text": notice}) if outcome.parts else ())
    if turn.transcript.add_result(call.id, sent):
        if state.mutations is not None:
            state.mutations.record(call.name, state.sent.get(call.id, call.arguments), outcome.status, outcome.content)
        turn.emit(ToolFinished(call, outcome.status, outcome.content))
