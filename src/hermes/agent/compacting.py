"""Compaction wired to a session: when the turn loop asks before a request (or after an overflow),
or the user asks (`/compress`), run `compaction.compact` with the session's route as the
summarizer, then commit in place: the rows in `state.db`, the transcript, and a rebuilt system
prompt and tools[] (the same bytes unless something they show changed)."""

import time
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from hermes.agent import setup as _open
from hermes.agent.compaction import partial
from hermes.agent.compaction.guard import Gauge, Guard
from hermes.agent.compaction.media import image_cost, learn
from hermes.agent.compaction.policy import CompactionPolicy, request_tokens, rough_rows, stated_window, texts
from hermes.agent.compaction.row_kinds import Entry, entries, rows_of
from hermes.agent.conversation import codec
from hermes.agent.conversation.parts import AssistantMessage, UserMessage
from hermes.agent.events import (
    Compacted,
    CompactionEnded,
    CompactionNotice,
    CompactionReport,
    CompactionStarted,
    CompactionWarning,
    CompactionWhy,
    EventSink,
)
from hermes.agent.memory import CheckpointUnavailable
from hermes.agent.transcript import RowMeta, Transcript
from hermes.core import units
from hermes.core.config.views import CompressionSection
from hermes.core.ids import SessionId
from hermes.core.profiles.ownership import require_local
from hermes.model import (
    Cancel,
    ChatRequest,
    Finish,
    ModelError,
    Reason,
    Usage,
    cached_windows,
    complete,
    context_window,
    remember_window,
)
from hermes.store import CompactionGuard, MessageRecord
from hermes.store.records import UsageAnchor
from hermes.tools import ToolSurface

if TYPE_CHECKING:
    from hermes.agent.compaction.attempt import Place, Result, Summarize

_TERMINAL = {Reason.auth, Reason.auth_permanent, Reason.billing, Reason.model_entitlement, Reason.overloaded,
             Reason.server_error, Reason.data_policy_denied}
_MIN_MESSAGES = 4                      # `/compress` (and hygiene) below this has nothing to summarize
_HYGIENE_SHARE = 0.85                  # hygiene's trigger, above the agent's: a net for chats grown between turns
_HYGIENE_LADDER = (1, 3, 9)            # repeat hygiene failures: times compression.hygiene_failure_cooldown_seconds
_HYGIENE_MAX_COOLDOWN = 3600.0


def policy(setup: _open.Setup) -> CompactionPolicy:
    """`compression.*` over the route's window: configured, an endpoint's stated one, else the tables."""
    route = setup.route
    window = context_window(route.model, route.provider, route.quirks.context_window, base_url=route.endpoint.url,
                            cache=cached_windows(setup.home.path))
    learned = image_cost(setup.home.path, route.model, route.endpoint.url)
    return replace(CompactionPolicy.from_config(setup.config, window), image_cost=learned)


@dataclass(slots=True)
class Compaction:
    """One session's compaction state: its policy, the token gauge, and what blocks it."""

    setup: _open.Setup
    session_id: SessionId
    cwd: Path
    started: float
    transcript: Transcript
    policy: CompactionPolicy
    gauge: Gauge = field(default_factory=Gauge)
    guard: Guard = field(default_factory=Guard)

    @classmethod
    def load(cls, setup: _open.Setup, session_id: SessionId, cwd: Path, started: float, transcript: Transcript,
             stored: Sequence[Mapping[str, Any]], sent: Sequence[MessageRecord],
             anchor: UsageAnchor | None) -> Compaction:
        """A resumed session picks up its stored guard, and the last reading when the stored rows
        are what the transcript holds."""
        held = setup.store.compaction_guard(session_id)
        guard = Guard(held.cooldown_until, held.cooldown_error, held.ineffective, held.recovery_deadline)
        gauge = Gauge()
        if transcript.messages == tuple(stored):
            for index in reversed(range(len(sent))):
                if tokens := sent[index].token_count:
                    gauge.tokens, gauge.rows = tokens, index + 1
                    break
            else:
                if anchor is not None:
                    gauge.observe(anchor.prompt, anchor.completion, anchor.rows)
        return cls(setup, session_id, cwd, started, transcript, policy(setup), gauge, guard)

    def for_turn(self, emit: EventSink, cancel: Cancel, surface: ToolSurface) -> TurnCompactor:
        return TurnCompactor(self, emit, cancel, surface)

    def hygiene(self, surface: ToolSurface, emit: EventSink, cancel: Cancel) -> ToolSurface:
        """`main`'s session hygiene, before a turn's message joins: the stored history is compacted
        when it holds 85% of the window or `compression.hygiene_hard_message_limit` rows. Its figure
        is the last reading (plus an estimate of the rows since), else an estimate of the rows, never
        deferred: an estimate runs high, which only compacts early. Held while a failed summary's
        stored cooldown runs. When it did not shrink the history (compaction off, held, failed), the
        turn's requests send at most the hard limit's newest rows (`Transcript.bound`). The surface to
        send next (the same one when nothing changed)."""
        rows = self.transcript.messages
        section = self.setup.config.view(CompressionSection)
        limit = section.hygiene_hard_message_limit
        if len(rows) < _MIN_MESSAGES:
            return surface
        if not self.policy.enabled:
            self.transcript.bound(unsent(rows, limit))
            return surface
        cost, gauge = self.policy.image_cost, self.gauge
        if gauge.tokens and gauge.rows <= len(rows):
            tokens = gauge.tokens + rough_rows(rows, cost, start=gauge.rows)
        else:
            tokens = rough_rows(rows, cost)
        if tokens < int(self.policy.context_length * _HYGIENE_SHARE) and len(rows) < limit:
            return surface
        if self.guard.cooldown_until > time.time():
            self.transcript.bound(unsent(rows, limit))
            return surface
        result, new = self.run(tokens, "hygiene", (), None, surface, emit, cancel)
        if new is surface:
            self.transcript.bound(unsent(self.transcript.messages, limit))
        if result.aborted:
            # A summary model that keeps failing is asked again after 1x, 3x, then 9x the configured
            # cooldown, at most an hour (`main` c0d974b19f, #79624: five days of retries every 300 s); a real
            # compaction (or a fallback summary that replaced the rows) starts the count again. The count lives
            # with the open conversation: a new process (each `-z`) starts at 1x, the stored cooldown still held.
            streak = self.guard.ladders["hygiene"] = self.guard.ladders.get("hygiene", 0) + 1
            base = float(section.hygiene_failure_cooldown_seconds)
            seconds = min(base * _HYGIENE_LADDER[min(streak, len(_HYGIENE_LADDER)) - 1], _HYGIENE_MAX_COOLDOWN)
            self.guard.failed(time.time(), seconds, result.error or "hygiene compaction failed")
            self._save_guard()
        elif result.rows:
            self.guard.ladders.pop("hygiene", None)
        return new

    def manual(self, focus: str | None, surface: ToolSurface, emit: EventSink,
               cancel: Cancel, keep: int | None = None) -> tuple[CompactionReport, ToolSurface]:
        """`/compress`: no automatic gate applies, and it clears them; *focus* is the user's topic. *keep*
        (`/compress here [N]`): the last N exchanges stay verbatim and only the rows before them are summarized
        (the whole conversation when that split would keep everything)."""
        from hermes.agent.compaction.attempt import Outcome

        rows = self.transcript.messages
        tokens = request_tokens(self.transcript.system, rows, surface.tools, self.policy.image_cost)
        if len(rows) < _MIN_MESSAGES:
            emit(CompactionEnded("manual", tokens, Outcome.NOTHING.value, "few_messages"))
            return CompactionReport(Outcome.NOTHING.value, tokens, tokens, len(rows), len(rows), ""), surface
        self.guard.forced()
        result, new = self.run(tokens, "manual", (), focus, surface, emit, cancel,
                               keep_from=partial.boundary(rows, keep) if keep is not None else 0)
        after = request_tokens(self.transcript.system, self.transcript.messages, new.tools, self.policy.image_cost)
        return CompactionReport(result.outcome.value, tokens, after, len(rows), len(self.transcript.messages),
                                result.error), new

    def run(self, tokens: int, trigger: str, lines: tuple[str, ...], focus: str | None, surface: ToolSurface,
            emit: EventSink, cancel: Cancel, *, keep_from: int = 0) -> tuple[Result, ToolSurface]:
        """One attempt, ended by `CompactionEnded` however it went (a stop raises through it uncounted). Rows
        from *keep_from* on (when not 0) are left out of it and kept verbatim after what it returns."""
        result, new, why = self._attempt(tokens, trigger, lines, focus, surface, emit, cancel, keep_from)
        emit(CompactionEnded(trigger, tokens, result.outcome.value, why))
        return result, new

    def _attempt(self, tokens: int, trigger: str, lines: tuple[str, ...], focus: str | None, surface: ToolSurface,
                 emit: EventSink, cancel: Cancel, keep_from: int) -> tuple[Result, ToolSurface, CompactionWhy]:
        from hermes.agent.compaction.attempt import Outcome, Result, compact

        def refuse(reason: str, why: CompactionWhy) -> tuple[Result, ToolSurface, CompactionWhy]:
            emit(CompactionWarning(CompactionNotice.ABORTED, reason))
            return Result(Outcome.ABORTED, error=reason), surface, why

        cancel.check()
        changed = "The conversation changed. Reopen it before compacting."
        saved = self.setup.store.compaction_input(self.session_id, self.transcript.uids)
        if saved is None:
            return refuse(changed, "changed")
        notices = texts()["notices"]
        self.guard.warned = ""
        emit(CompactionStarted(tokens, self.policy.threshold, trigger, (*lines, notices["started"])))
        cancel.check()
        memory = self.setup.memory
        before = entries(self.transcript.messages, self.transcript.typed, self.transcript.uids)
        written = self.transcript.written()
        required = self.setup.config.view(CompressionSection).checkpoint_required
        if required and memory is None:
            return refuse("Compression requires a completed memory checkpoint.", "checkpoint")
        context = ""
        if memory is not None:
            summaries = {i for i, entry in enumerate(before) if entry.summary is not None}
            try:
                context = memory.pre_compress(written, require_checkpoint=required, summaries=summaries)
            except CheckpointUnavailable as error:
                return refuse(str(error), "checkpoint")
        cancel.check()
        head, tail = (before[:keep_from], before[keep_from:]) if keep_from else (before, [])
        result = compact(head, self.policy, self._place(), self._summarizer(cancel), focus=focus, memory=context)
        if tail and result.rows:
            result = replace(result, rows=partial.rejoin(result.rows, tail), kept_tail=result.kept_tail + len(tail))
        cancel.check()
        new = surface
        if result.outcome in (Outcome.COMPACTED, Outcome.FALLBACK):
            committed = self._commit(result, tokens, emit, cancel, saved)
            if committed is None:
                return refuse(changed, "changed")
            new = committed
            if memory is not None:
                memory.ended(written)
        now = time.time()
        if result.outcome is Outcome.NOTHING:
            self.guard.nothing(now, len(self.transcript.messages))
        elif result.outcome is Outcome.COMPACTED:
            self.guard.succeeded()
        else:
            if result.cooldown:
                self.guard.failed(now, result.cooldown, result.error)
            if result.outcome is Outcome.GREW:
                self.guard.refused()
            kind = {Outcome.ABORTED: CompactionNotice.ABORTED, Outcome.GREW: CompactionNotice.GREW}.get(
                result.outcome, CompactionNotice.FALLBACK)
            emit(CompactionWarning(kind, notices[kind.value].format(error=result.error or "unknown error")))
        if result.outcome is Outcome.FALLBACK:
            self.guard.backoff_until, self.guard.verify = 0.0, True
        self._save_guard()
        return result, new, "summary" if result.outcome in (Outcome.FALLBACK, Outcome.ABORTED) else ""

    def _place(self) -> Place:
        from hermes.agent.compaction.attempt import Place

        home = self.setup.home.path
        try:
            display = "~/" + home.resolve().relative_to(Path(self.setup.environ.get("HOME") or Path.home())).as_posix()
        except ValueError:
            display = str(home)
        return Place(home, display, self.session_id, datetime.now().astimezone().strftime("%Y-%m-%d"))

    def _summarizer(self, cancel: Cancel) -> Summarize:
        from hermes.agent.compaction.attempt import SummaryFailed

        timeouts = replace(self.setup.route.timeouts, total=units.seconds(120.0))
        route = replace(self.setup.route, reasoning=None, timeouts=timeouts)
        where = texts()["notices"]

        def summarize(messages: tuple[dict[str, Any], ...]) -> str:
            try:
                require_local(self.setup.owner)
                reply = complete(route, ChatRequest(messages, ()), self.setup.environ, cancel=cancel)
            except ModelError as error:
                reason, message = error.classified.reason, error.classified.message
                cooldown = self.guard.ladder("timeout") if reason is Reason.timeout else 60.0
                raise SummaryFailed(message, terminal=reason in _TERMINAL, cooldown=cooldown) from error
            text = reply.text if reply.text.strip() else (reply.reasoning or "")[:8_000]
            if not text.strip():
                raise SummaryFailed(where["empty"].format(provider=route.provider, model=route.model),
                                    terminal=True, cooldown=30.0)
            if reply.finish is Finish.LENGTH:
                raise SummaryFailed(where["truncated"].format(provider=route.provider, model=route.model),
                                    terminal=True, cooldown=self.guard.ladder("truncated"))
            return text

        return summarize

    def _commit(self, result: Result, tokens: int, emit: EventSink, cancel: Cancel,
                expected: tuple[MessageRecord, ...]) -> ToolSurface | None:
        pinned = _open.pin(self.setup, self.session_id, self.cwd, self.started, time.time())
        rows = rows_of(result.rows)
        uids = [entry.uid or uuid.uuid4().hex for entry in result.rows]
        records = [_open.record(entry.row, _metadata(entry, uid), summary=i == result.carrier)
                   for i, (entry, uid) in enumerate(zip(result.rows, uids, strict=True))]
        require_local(self.setup.owner)
        cancel.check()
        if not self.setup.store.replace_active(self.session_id, records, pinned.prompt, pinned.tools_document,
                                               expected=expected):
            return None
        cost = self.policy.image_cost
        saved = rough_rows(self.transcript.messages, cost) - rough_rows(rows, cost)
        self.transcript.replace(pinned.prompt, rows, uids, [entry.message for entry in result.rows])
        self.setup.state.results_left()
        self.gauge.voided()
        emit(Compacted(tokens, tokens - saved, result.summarized))
        return pinned.surface

    def _save_guard(self) -> None:
        g = self.guard
        self.setup.store.save_compaction_guard(self.session_id, CompactionGuard(
            g.cooldown_until, g.cooldown_error, g.ineffective, g.recovery_deadline))

    def warn_blocked(self, tokens: int, emit: EventSink) -> bool:
        """True (and the warning, once per kind) when a due compaction is held back."""
        reason = self.guard.blocked(time.time(), len(self.transcript.messages))
        if reason is None:
            return False
        kind = reason.split(":", 1)[0]
        if self.guard.warned != kind:
            self.guard.warned = kind
            emit(CompactionWarning(CompactionNotice.BLOCKED, texts()["notices"]["blocked"].format(
                tokens=tokens, threshold=self.policy.threshold, reason=reason)))
        return True


def unsent(rows: Sequence[Mapping[str, Any]], limit: int) -> int:
    """How many of the oldest *rows* a request leaves out so that at most *limit* go (`main`'s
    `bound_model_input_without_hygiene`, #111988: a history hygiene did not shrink, cut for the model only). The
    kept rows never start on a tool result, whose call would be left out with the rows before it."""
    if len(rows) <= limit:
        return 0
    start = len(rows) - limit
    while start < len(rows) and rows[start].get("role") == "tool":
        start += 1
    return start


def _metadata(entry: Entry, uid: str) -> RowMeta:
    """Retain the user-visible parts of each kept row, including tool and summary metadata."""
    message = entry.message
    if isinstance(message, UserMessage):
        return RowMeta.user(message, uid, entry.content)
    if isinstance(message, AssistantMessage):
        summary = entry.summary
        metadata = codec.carried(summary, entry.content) if summary and isinstance(entry.content, str) else None
        return RowMeta(uid=uid, finish=message.finish.value if message.finish else None,
                       metadata=metadata, message=message)
    return RowMeta(uid=uid, message=message)


@dataclass(slots=True)
class TurnCompactor:
    """The turn loop's `Compactor`: at most `compression.max_attempts` compactions per turn."""

    owner: Compaction
    emit: EventSink
    cancel: Cancel
    surface: ToolSurface
    attempts: int = 0

    def before(self, request: ChatRequest, site: str) -> ToolSurface | None:
        owner, policy = self.owner, self.owner.policy
        system = str(request.messages[0].get("content") or "")
        tokens = owner.gauge.reading(system, request.messages[1:], request.tools, policy,
                                     turn_start=site == "preflight")
        if tokens is None or tokens < policy.threshold or self.attempts >= policy.max_attempts:
            return None
        if owner.warn_blocked(tokens, self.emit):
            return None
        notices = texts()["notices"]
        line = {"preflight": notices["preflight"], "pre_api": notices["pre_api"]}.get(site, notices["running"])
        return self._run(tokens, site, line.format(tokens=tokens, threshold=policy.threshold))

    def overflow(self, message: str) -> ToolSurface | None:
        """`main`'s COMPRESS step: a window the provider states below the one assumed is adopted
        (and kept for later sessions); then compact. Ask again when the rows shrank or the window
        did (after `main`'s 2 s pause), else give up."""
        owner = self.owner
        if self.attempts >= owner.policy.max_attempts:
            return None
        stated = stated_window(message)
        shrank = stated is not None and stated < owner.policy.context_length
        if stated is not None and shrank:
            owner.policy = replace(CompactionPolicy.from_config(owner.setup.config, stated=stated),
                                   image_cost=owner.policy.image_cost)
            remember_window(owner.setup.home.path, owner.setup.route, stated)
        rows = owner.transcript.messages
        surface = self._run(request_tokens(owner.transcript.system, rows, self.surface.tools, owner.policy.image_cost),
                            "overflow", "")
        if surface is None and shrank and not self.cancel.wait(units.seconds(2.0)):
            return self.surface
        return surface

    def _run(self, tokens: int, trigger: str, line: str) -> ToolSurface | None:
        from hermes.agent.compaction.attempt import Outcome

        self.attempts += 1
        result, surface = self.owner.run(tokens, trigger, (line,) if line else (), None, self.surface, self.emit,
                                         self.cancel)
        if result.outcome in (Outcome.ABORTED, Outcome.GREW):
            self.owner.warn_blocked(tokens, self.emit)
        if surface is self.surface:
            return None
        self.surface = surface
        return surface

    def observe(self, usage: Usage, rows: int) -> None:
        owner, gauge, route = self.owner, self.owner.gauge, self.owner.setup.route
        if gauge.tokens and not gauge.awaiting and gauge.rows < rows:  # the price of the pictures sent since
            learned = learn(owner.setup.home.path, route.model, route.endpoint.url, anchor=gauge.tokens,
                            anchor_rows=gauge.rows, request=owner.transcript.messages[:rows - 1],
                            prompt=usage.prompt_tokens)
            if learned is not None:
                owner.policy = replace(owner.policy, image_cost=learned)
        gauge.observe(usage.prompt_tokens, usage.completion_tokens, rows)
        before = owner.guard.ineffective
        owner.guard.judge(usage.prompt_tokens, owner.policy.threshold)
        if owner.guard.ineffective != before:
            owner._save_guard()
