"""Compaction wired to a session: when the turn loop asks before a request (or after an overflow),
or the user asks (`/compress`), run `compaction.compact` with the session's route as the
summarizer, then commit in place: the rows in `state.db`, the transcript, and a rebuilt system
prompt and tools[] (the same bytes unless something they show changed)."""
from __future__ import annotations

import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime
from pathlib import Path
from typing import Any

from hermes.agent import _open
from hermes.agent.compaction import (
    CompactionPolicy,
    Gauge,
    Guard,
    Outcome,
    Place,
    Result,
    Summarize,
    SummaryFailed,
    compact,
    request_tokens,
    rough_rows,
    texts,
)
from hermes.agent.events import (
    Compacted,
    CompactionNotice,
    CompactionReport,
    CompactionStarted,
    CompactionWarning,
    EventSink,
)
from hermes.agent.transcript import RowMeta, Transcript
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
)
from hermes.store import CompactionGuard
from hermes.tools import ToolSurface

_TERMINAL = {Reason.auth, Reason.auth_permanent, Reason.billing, Reason.model_entitlement, Reason.overloaded,
             Reason.server_error, Reason.data_policy_denied}
_MIN_MESSAGES = 4                      # `/compress` below this has nothing to summarize


def policy(setup: _open.Setup) -> CompactionPolicy:
    """`compression.*` over the route's window: configured, an endpoint's stated one, else the tables."""
    route = setup.route
    window = context_window(route.model, route.provider, base_url=route.endpoint.url,
                            cache=cached_windows(setup.home.path))
    return CompactionPolicy.from_config(setup.config, window)


@dataclass(slots=True)
class Compaction:
    """One session's compaction state: its policy, the token gauge, and what blocks it."""

    setup: _open.Setup
    session_id: str
    cwd: Path
    started: float
    transcript: Transcript
    policy: CompactionPolicy
    gauge: Gauge = field(default_factory=Gauge)
    guard: Guard = field(default_factory=Guard)

    @classmethod
    def load(cls, setup: _open.Setup, session_id: str, cwd: Path, started: float, transcript: Transcript,
             stored: Sequence[Mapping[str, Any]] = (), token_counts: Sequence[int | None] = ()) -> Compaction:
        """A resumed session picks up its stored guard, and the last reading when the stored rows
        are what the transcript holds."""
        held = setup.store.compaction_guard(session_id)
        guard = Guard(held.cooldown_until, held.cooldown_error, held.ineffective, held.recovery_deadline)
        gauge = Gauge()
        if list(transcript.messages) == [dict(row) for row in stored]:
            last = next((i for i in range(len(token_counts) - 1, -1, -1) if token_counts[i]), -1)
            if last >= 0:
                gauge.tokens, gauge.rows = int(token_counts[last] or 0), last + 1
        return cls(setup, session_id, cwd, started, transcript, policy(setup), gauge,
                   guard)

    def for_turn(self, emit: EventSink, cancel: Cancel, surface: ToolSurface) -> TurnCompactor:
        return TurnCompactor(self, emit, cancel, surface)

    def manual(self, focus: str | None, surface: ToolSurface, emit: EventSink) -> tuple[CompactionReport, ToolSurface]:
        """`/compress`: no automatic gate applies, and it clears them; *focus* is the user's topic."""
        rows = self.transcript.messages
        tokens = request_tokens(self.transcript.system, rows, surface.tools)
        if len(rows) < _MIN_MESSAGES:
            return CompactionReport(Outcome.NOTHING.value, tokens, tokens, len(rows), len(rows), ""), surface
        self.guard.forced()
        result, new = self.run(tokens, "manual", (), focus, surface, emit, Cancel())
        after = request_tokens(self.transcript.system, self.transcript.messages, new.tools)
        return CompactionReport(result.outcome.value, tokens, after, len(rows), len(self.transcript.messages),
                                result.error), new

    def run(self, tokens: int, trigger: str, lines: tuple[str, ...], focus: str | None, surface: ToolSurface,
            emit: EventSink, cancel: Cancel) -> tuple[Result, ToolSurface]:
        notices = texts()["notices"]
        self.guard.warned = ""
        emit(CompactionStarted(tokens, self.policy.threshold, trigger, (*lines, notices["started"])))
        result = compact(self.transcript.messages, self.policy, self._place(), self._summarizer(cancel), focus=focus)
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
        return result, self._commit(result, tokens, emit)

    def _place(self) -> Place:
        home = self.setup.home.path
        try:
            display = "~/" + home.resolve().relative_to(Path(self.setup.environ.get("HOME") or Path.home())).as_posix()
        except ValueError:
            display = str(home)
        return Place(home, display, self.session_id, datetime.now().astimezone().strftime("%Y-%m-%d"))

    def _summarizer(self, cancel: Cancel) -> Summarize:
        route = replace(self.setup.route, reasoning=None, timeouts=replace(self.setup.route.timeouts, total=120.0))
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
        names = {str(c.get("id")): str((c.get("function") or {}).get("name") or "")
                 for row in result.rows for c in row.get("tool_calls") or ()}
        records = [_open.record(row, RowMeta(call=ToolCall(str(row["tool_call_id"]), names.get(
            str(row["tool_call_id"]), ""), "")) if row.get("role") == "tool" else None, summary=i == result.carrier)
            for i, row in enumerate(result.rows)]
        self.setup.store.replace_active(self.session_id, records, pinned.prompt, pinned.tools_document,
                                        kept_tail=result.kept_tail)
        saved = rough_rows(self.transcript.messages) - rough_rows(result.rows)
        self.transcript.replace(pinned.prompt, result.rows)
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
        tokens = owner.gauge.reading(system, request.messages[1:], request.tools, policy.threshold)
        if tokens is None or tokens < policy.threshold or self.attempts >= policy.max_attempts:
            return None
        if owner.warn_blocked(tokens, self.emit):
            return None
        notices = texts()["notices"]
        line = {"preflight": notices["preflight"], "pre_api": notices["pre_api"]}.get(site, notices["running"])
        return self._run(tokens, site, line.format(tokens=tokens, threshold=policy.threshold))

    def overflow(self) -> ToolSurface | None:
        if self.attempts >= self.owner.policy.max_attempts:
            return None
        rows = self.owner.transcript.messages
        return self._run(request_tokens(self.owner.transcript.system, rows, self.surface.tools), "overflow", "")

    def _run(self, tokens: int, trigger: str, line: str) -> ToolSurface | None:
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
        owner = self.owner
        owner.gauge.observe(usage.prompt_tokens, usage.completion_tokens, rows)
        before = owner.guard.ineffective
        owner.guard.judge(usage.prompt_tokens, owner.policy.threshold)
        if owner.guard.ineffective != before:
            owner._save_guard()
