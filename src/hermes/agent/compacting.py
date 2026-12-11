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
from hermes.agent.compaction.guard import Gauge, Guard
from hermes.agent.compaction.media import image_cost, learn
from hermes.agent.compaction.policy import CompactionPolicy, request_tokens, rough_rows, stated_window, texts
from hermes.agent.compaction.row_kinds import Entry, entries, rows_of
from hermes.agent.conversation import codec, wire
from hermes.agent.conversation.parts import Restated, Summary, UserMessage
from hermes.agent.events import (
    Compacted,
    CompactionNotice,
    CompactionReport,
    CompactionStarted,
    CompactionWarning,
    EventSink,
)
from hermes.agent.images import durable
from hermes.agent.transcript import RowMeta, Transcript
from hermes.core import units
from hermes.core.ids import SessionId
from hermes.core.json import JsonObject
from hermes.model import (
    Cancel,
    ChatRequest,
    Finish,
    ModelError,
    Reason,
    ToolCall,
    Usage,
    cached_windows,
    complete,
    context_window,
    remember_window,
)
from hermes.store import CompactionGuard
from hermes.tools import ToolSurface

if TYPE_CHECKING:
    from hermes.agent.compaction.attempt import Place, Result, Summarize

_TERMINAL = {Reason.auth, Reason.auth_permanent, Reason.billing, Reason.model_entitlement, Reason.overloaded,
             Reason.server_error, Reason.data_policy_denied}
_MIN_MESSAGES = 4                      # `/compress` below this has nothing to summarize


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
             stored: Sequence[Mapping[str, Any]] = (), token_counts: Sequence[int | None] = (),
             anchored: tuple[int, int] | None = None) -> Compaction:
        """A resumed session picks up its stored guard, and the last reading when the stored rows
        are what the transcript holds: this build's own (a reply's `token_count`), else `main`'s usage
        anchor (*anchored*: tokens and the rows they cover, `usage_anchor.reading`), so a long session
        resumed in a new process is measured, and compacted before its first request when over."""
        held = setup.store.compaction_guard(session_id)
        guard = Guard(held.cooldown_until, held.cooldown_error, held.ineffective, held.recovery_deadline)
        gauge = Gauge()
        if list(transcript.messages) == [dict(row) for row in stored]:
            last = next((i for i in range(len(token_counts) - 1, -1, -1) if token_counts[i]), -1)
            if last >= 0:
                gauge.tokens, gauge.rows = int(token_counts[last] or 0), last + 1
        if not gauge.tokens and anchored is not None:
            gauge.tokens, gauge.rows = anchored
            gauge.last_prompt = anchored[0]
        return cls(setup, session_id, cwd, started, transcript, policy(setup), gauge,
                   guard)

    def for_turn(self, emit: EventSink, cancel: Cancel, surface: ToolSurface) -> TurnCompactor:
        return TurnCompactor(self, emit, cancel, surface)

    def manual(self, focus: str | None, surface: ToolSurface, emit: EventSink) -> tuple[CompactionReport, ToolSurface]:
        """`/compress`: no automatic gate applies, and it clears them; *focus* is the user's topic."""
        from hermes.agent.compaction.attempt import Outcome

        rows = self.transcript.messages
        tokens = request_tokens(self.transcript.system, rows, surface.tools, self.policy.image_cost)
        if len(rows) < _MIN_MESSAGES:
            return CompactionReport(Outcome.NOTHING.value, tokens, tokens, len(rows), len(rows), ""), surface
        self.guard.forced()
        result, new = self.run(tokens, "manual", (), focus, surface, emit, Cancel())
        after = request_tokens(self.transcript.system, self.transcript.messages, new.tools, self.policy.image_cost)
        return CompactionReport(result.outcome.value, tokens, after, len(rows), len(self.transcript.messages),
                                result.error), new

    def run(self, tokens: int, trigger: str, lines: tuple[str, ...], focus: str | None, surface: ToolSurface,
            emit: EventSink, cancel: Cancel) -> tuple[Result, ToolSurface]:
        from hermes.agent.compaction.attempt import Outcome, compact

        notices = texts()["notices"]
        self.guard.warned = ""
        emit(CompactionStarted(tokens, self.policy.threshold, trigger, (*lines, notices["started"])))
        memory = self.setup.memory
        before = entries(self.transcript.messages, self.transcript.typed)
        written = self.transcript.written()
        result = compact(before, self.policy, self._place(), self._summarizer(cancel), focus=focus,
                         memory=memory.pre_compress(written) if memory is not None else "")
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
        if result.outcome not in (Outcome.COMPACTED, Outcome.FALLBACK):
            return result, surface
        if memory is not None:  # the rows that leave are, to the provider, a conversation that ended
            memory.ended(written)
        return result, self._commit(result, tokens, emit)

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

    def _commit(self, result: Result, tokens: int, emit: EventSink) -> ToolSurface:
        pinned = _open.pin(self.setup, self.session_id, self.cwd, self.started, time.time())
        rows = rows_of(result.rows)
        names = {str(c.get("id")): str((c.get("function") or {}).get("name") or "")
                 for row in rows for c in row.get("tool_calls") or ()}
        uids = carried_uids(entries(self.transcript.messages, self.transcript.typed), self.transcript.uids,
                            result.rows, result.carrier)
        records = [_open.record(entry.row, RowMeta(call=ToolCall(entry.call_id, names.get(entry.call_id, ""), "")
                                                   if entry.role == "tool" else None, uid=uid,
                                                   metadata=kept_parts(entry), message=entry.message),
                                summary=i == result.carrier)
                   for i, (entry, uid) in enumerate(zip(result.rows, uids, strict=True))]
        self.setup.store.replace_active(self.session_id, records, pinned.prompt, pinned.tools_document)
        cost = self.policy.image_cost
        saved = rough_rows(self.transcript.messages, cost) - rough_rows(rows, cost)
        self.transcript.replace(pinned.prompt, rows, uids, [entry.message for entry in result.rows])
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


def carried_uids(originals: Sequence[Entry], uids: Sequence[str], rows: Sequence[Entry], carrier: int) -> list[str]:
    """Each new row's message uid: a row compaction carried over (verbatim, or its tool result
    shortened to a stub) keeps the uid of the row it came from, and a request restated after the
    summary takes the request's, so a client that shows history by uid shows each message once. The
    summary row is new."""
    by_call: dict[tuple[str, str], str] = {}
    by_text: dict[tuple[str, str], list[str]] = {}
    for entry, uid in zip(originals, uids, strict=True):
        if (key := _call_key(entry)) is not None:
            by_call[key] = uid
        else:
            by_text.setdefault((entry.role, str(entry.content or "")), []).append(uid)
    out: list[str] = []
    for n, entry in enumerate(rows):
        found: str | None = None
        if n != carrier and (key := _call_key(entry)) is not None:
            found = by_call.pop(key, None)
        elif n != carrier:
            same = by_text.get((entry.role, _restated(entry)))
            found = same.pop(0) if same else None
        out.append(found or uuid.uuid4().hex)
    return out


def _restated(entry: Entry) -> str:
    """A row's text, or the request it restates (a `Restated` row of its own)."""
    message = entry.message
    if isinstance(message, UserMessage) and len(message.parts) == 1 and isinstance(part := message.parts[0], Restated):
        return part.text
    return str(entry.content or "")


def kept_parts(entry: Entry) -> JsonObject | None:
    """What a row compaction wrote keeps of its parts in `display_metadata`: a user row's, an assistant
    carrier's summary, a stub (None for a row carried over as it was)."""
    message = entry.message
    if isinstance(message, UserMessage) and any(isinstance(p, Summary | Restated) for p in message.parts):
        return codec.encode(message, wire.stored(message))
    if (summary := entry.summary) is not None and isinstance(entry.content, str):
        return codec.carried(summary, entry.content)
    if (stub := entry.stub) is not None:
        stored = durable(entry.content)
        return codec.stubbed(stub, stored) if isinstance(stored, str) else None
    return None


def _call_key(entry: Entry) -> tuple[str, str] | None:
    """A tool result by the call it answers, a call row by its first call: their content may be shortened."""
    if entry.role == "tool":
        return "tool", entry.call_id
    calls = entry.calls
    return ("call", str(calls[0].get("id"))) if calls else None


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
