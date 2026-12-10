"""The turn engine over `hermes.agent` as it stands on this branch.

Temporary by design: it assembles a conversation the way `hermes.agent.oneshot` does (route, pinned
tool surface, prompt snapshot) and resumes one by replaying its stored rows, because the agent
package does not publish "open or resume a session" and "run a turn with a host" yet (asked of
the `core` lead; see `notes/plans/rpc.md`, "Interfaces I need from core"). When it does, this
module shrinks to the mapping from the agent's events onto `_live.Host`.

What the agent cannot do yet, so this cannot either: stop between tool calls (an interrupt lands
at the next streamed delta), steer into a running turn, ask approvals or clarifying questions,
stream reasoning or tool progress.
"""
from __future__ import annotations

import os
import threading
import time
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from hermes.core.clock import Instant
from hermes.core.config.env import EnvFile
from hermes.core.config.store import Config, ConfigStore
from hermes.core.home import Home
from hermes.rpc._live import Ended, Host, Job
from hermes.rpc.events import TurnOutcome
from hermes.rpc.types import Message, MessageId, SessionId, ToolCallId, Usage
from hermes.store.catalog import Catalog, StoredMessage
from hermes.store.records import MessageRecord, SessionRecord, UsageDelta
from hermes.store.sessions import SessionStore

_OUTCOMES: dict[str, TurnOutcome] = {"answer": "answered", "model_error": "failed", "budget": "budget",
                                     "truncated": "truncated", "interrupted": "interrupted"}


class Unavailable(Exception):
    """The profile's config names a model this build cannot call."""


@dataclass
class AgentEngine:
    home: Home
    store: SessionStore
    catalog: Catalog
    base_environ: Mapping[str, str] = field(default_factory=lambda: dict(os.environ))
    platform: str = "cli"
    _tool_state: dict[SessionId, Any] = field(default_factory=dict)
    _lock: threading.Lock = field(default_factory=threading.Lock)

    def run(self, job: Job, host: Host) -> Ended:
        from hermes.agent.turn import Observer, run_turn

        environ = self._environ()
        config = ConfigStore(self.home.path).load(lookup=environ.get)
        gate = _Gate()
        conversation, record = self._open(job, config, environ, gate)
        row = self.catalog.get(job.session)
        sink = _Sink(self.store, host, job, record, row.tip if row is not None else job.session)
        gate.target = sink
        # Calls a crashed turn left open get their results now, stored like any row, so the request
        # this turn sends matches what the store holds.
        conversation.transcript.close_open("interrupted")
        conversation.observer = Observer(on_text=sink.on_text, on_usage=sink.on_usage)
        end = run_turn(conversation, job.text, _limits(config))
        return Ended(_OUTCOMES.get(end.reason.value, "failed"), end.error or None)

    def _environ(self) -> dict[str, str]:
        try:
            dotenv = EnvFile.parse((self.home.path / ".env").read_bytes()).resolve(self.base_environ)
        except FileNotFoundError:
            dotenv = {}
        return {**self.base_environ, **dotenv}

    def _state(self, session: SessionId) -> Any:
        from hermes.tools.types import ConversationState

        with self._lock:
            return self._tool_state.setdefault(session, ConversationState())

    def _open(self, job: Job, config: Config, environ: dict[str, str],
              gate: _Gate) -> tuple[Any, SessionRecord | None]:
        """The conversation for *job*: resumed from `state.db`, or built new (with the row to create)."""
        from hermes.agent.transcript import Transcript
        from hermes.agent.turn import Conversation
        from hermes.tools.surface import ToolSurface
        from hermes.tools.types import SurfaceContext, ToolContext

        row = self.catalog.get(job.session)
        given = job.create.cwd if job.create and job.create.cwd else None
        cwd = Path(given or (row.cwd if row and row.cwd else self.home.path))
        model = job.create.model if job.create else None
        route = _route(config, environ, model.model if model else (row.model if row else None),
                       model.provider if model else (row.provider if row else None))
        scratch = self.home.mkdir("cache", "scratch")
        tools = lambda surface_id: ToolContext(  # noqa: E731 - built once the session id is known
            home=self.home, cwd=cwd, environ={**environ, "TMPDIR": str(scratch)}, config=config,
            session_id=surface_id, platform=self.platform, state=self._state(job.session))
        if row is not None:
            prefix = self.store.stored_prefix(row.tip)
            if prefix is None:
                raise Unavailable(f"session {job.session} has no stored prompt")
            context = SurfaceContext(platform=self.platform, model=route.model, provider=route.provider, oneshot=False,
                                     config=config, environ=environ)
            surface = ToolSurface.from_json(prefix[1], context)
            transcript = Transcript(prefix[0], gate)
            _replay(transcript, self.store.messages(row.tip))
            return Conversation(route=route, surface=surface, transcript=transcript, tools=tools(row.tip),
                                environ=environ), None
        surface, prompt = self._fresh(config, environ, route, cwd, scratch)
        record = SessionRecord(
            id=job.session, source=job.create.source if job.create else "desktop", model=route.model,
            started_at=time.time(), cwd=str(cwd), profile_name=self.home.profile.name, user_id=None,
            system_prompt=prompt, tool_surface=surface.to_json(_version()), billing_provider=route.provider,
            billing_base_url=route.endpoint.url)
        return Conversation(route=route, surface=surface, transcript=Transcript(prompt, gate),
                            tools=tools(job.session), environ=environ), record

    def _fresh(self, config: Config, environ: Mapping[str, str], route: Any, cwd: Path,
               scratch: Path) -> tuple[Any, str]:
        from hermes.agent.prompt.build import Extras
        from hermes.agent.prompt.build import build as build_prompt
        from hermes.agent.prompt.types import PromptInputs
        from hermes.tools.skills.sync import ensure_bundled
        from hermes.tools.surface import build as build_surface
        from hermes.tools.types import SurfaceContext

        ensure_bundled(self.home, config=config, environ=environ)
        surface = build_surface(SurfaceContext(platform=self.platform, model=route.model, provider=route.provider,
                                               oneshot=False, config=config, environ=environ))
        snapshot = build_prompt(PromptInputs(
            home=self.home, cwd=cwd, scratch=scratch, config=config, environ=environ, model=route.model,
            provider=route.provider, platform=self.platform, session_id=None, started=Instant(time.time()),
            tool_names=frozenset(surface.names)), Extras(oneshot=False))
        return surface, snapshot.text


class _Gate:
    """The transcript's sink: closed while stored rows are replayed (they are stored already), then
    open onto this turn's `_Sink`."""

    def __init__(self) -> None:
        self.target: _Sink | None = None

    def __call__(self, message: Mapping[str, Any], meta: Any) -> None:
        if self.target is not None:
            self.target(message, meta)


class _Sink:
    """Stores each row the transcript appends and tells the host, in that order: a client never
    sees a message the store does not hold."""

    def __init__(self, store: SessionStore, host: Host, job: Job, create: SessionRecord | None, tip: str) -> None:
        self.store, self.host, self.job, self.create, self.tip = store, host, job, create, tip
        self.message: MessageId | None = None
        self.calls: dict[str, MessageId] = {}

    def on_text(self, delta: str) -> None:
        if self.job.cancel.is_set():
            raise KeyboardInterrupt  # the agent's one stop point today: it ends the turn as interrupted
        if self.message is None:
            self.message = self.host.message_started()
        self.host.text(self.message, delta)

    def on_usage(self, usage: Any) -> None:
        self.host.usage(Usage(input_tokens=usage.prompt_tokens, output_tokens=usage.completion_tokens,
                              cache_read_tokens=usage.cache_read_tokens, reasoning_tokens=usage.reasoning_tokens,
                              api_calls=1))

    def __call__(self, message: Mapping[str, Any], meta: Any) -> None:
        role, now = message["role"], time.time()
        if role == "user":
            self.host.begin(MessageRecord(role="user", content=message.get("content"), timestamp=now,
                                          uid=self.job.request), self.create)
            self.create = None
            return
        if role == "assistant":
            uid = self.message or self.host.message_started()
            self.message = None
        else:
            uid = MessageId(os.urandom(16).hex())
        record = MessageRecord(role=role, content=message.get("content"), timestamp=now,
                               tool_calls=tuple(message.get("tool_calls") or ()),
                               tool_call_id=message.get("tool_call_id"),
                               tool_name=meta.call.name if meta.call else None, finish_reason=meta.finish, uid=uid)
        rowid = self.store.append(self.tip, record, _delta(meta.usage))
        self.host.committed(_message(record, rowid, self.tip))
        if role == "assistant":
            for call in record.tool_calls:
                function = call.get("function") or {}
                self.host.tool_started(uid, ToolCallId(call["id"]), function.get("name", ""),
                                       function.get("arguments", ""))
            if record.tool_calls:
                self.host.phase("tools")
        elif role == "tool" and record.tool_call_id:
            failed = meta.status is not None and meta.status.value != "ok"
            self.host.tool_finished(ToolCallId(record.tool_call_id), failed, uid)


def _message(record: MessageRecord, rowid: int, session: str) -> Message:
    from hermes.rpc.handlers._rows import message_of

    return message_of(StoredMessage(rowid=rowid, uid=record.uid or "", session_id=session, role=record.role,
                                    content=record.content, images=(),
                                    tool_calls=tuple(dict(c) for c in record.tool_calls),
                                    tool_call_id=record.tool_call_id, tool_name=record.tool_name,
                                    reasoning=record.reasoning, finish_reason=record.finish_reason,
                                    timestamp=record.timestamp))


def _replay(transcript: Any, rows: list[MessageRecord]) -> None:
    """Rebuild the in-memory transcript from stored rows, through the same pairing rules."""
    from hermes.model.types import AssistantTurn, Finish, ToolCall
    from hermes.tools.types import Status, ToolOutcome

    for row in rows:
        if row.role == "user":
            transcript.append_user(row.content or "")
        elif row.role == "assistant":
            calls = tuple(ToolCall(id=c["id"], name=(c.get("function") or {}).get("name", ""),
                                   arguments=(c.get("function") or {}).get("arguments", "")) for c in row.tool_calls)
            finish = Finish(row.finish_reason) if row.finish_reason in Finish._value2member_map_ else Finish.STOP
            transcript.append_assistant(AssistantTurn(text=row.content or "", tool_calls=calls, finish=finish))
        elif row.role == "tool" and row.tool_call_id and row.tool_call_id in transcript.pending():
            transcript.start(row.tool_call_id)
            transcript.add_result(row.tool_call_id, ToolOutcome(row.content or "", Status.OK))


def _route(config: Config, environ: Mapping[str, str], model: str | None, provider: str | None) -> Any:
    from hermes.model import RouteError, RouteRequest, resolve

    section: Any = config.get("model")
    section = dict(section) if isinstance(section, dict) else {"default": section}
    if model:
        section["default"] = model
    if provider:
        section["provider"] = provider
    try:
        return resolve(RouteRequest.from_section(section, dict(config.get("agent") or {})), environ)
    except RouteError as error:
        raise Unavailable(str(error)) from error


def _limits(config: Config) -> Any:
    from hermes.agent.turn import Limits

    raw = config.get("agent.max_turns")
    try:
        cap = int(raw) if raw is not None and str(raw).strip().lower() not in ("none", "unlimited", "inf") else 0
    except ValueError:
        cap = 0
    retries = config.get("agent.api_max_retries")
    return Limits(max_iterations=cap if cap > 0 else None, max_retries=int(retries) if retries is not None else 3)


def _delta(usage: Any) -> UsageDelta | None:
    if usage is None:
        return None
    return UsageDelta(api_calls=1, input_tokens=usage.prompt_tokens, output_tokens=usage.completion_tokens,
                      cache_read_tokens=usage.cache_read_tokens, reasoning_tokens=usage.reasoning_tokens)


def _version() -> str:
    from importlib import metadata

    try:
        return metadata.version("hermes-agent")
    except metadata.PackageNotFoundError:
        return "0.0.0"
