"""`Session`: one conversation, opened new or resumed from `state.db`, run one turn at a time.

Opening pins what the model is sent for the whole conversation: the route, the tool surface and
the system prompt. A resumed session takes its prompt and tools[] from the store byte for byte,
so its first request extends the last one it sent before. Every row is stored as it is appended
(`Transcript` calls the sink before anything acts on the row).

Threads: `run_turn` blocks the calling thread; `interrupt` may be called from any other thread
and stops the running turn at once (the model stream is cut, a running command is killed).
"""
from __future__ import annotations

import threading
import time
import uuid
from collections.abc import Mapping
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path
from typing import Any

from hermes.agent._turn import Limits, Turn, run_turn
from hermes.agent.events import EventSink, TurnEnded, TurnResult
from hermes.agent.prompt.build import Extras
from hermes.agent.prompt.build import build as build_prompt
from hermes.agent.prompt.environment import toolchain_line
from hermes.agent.prompt.facts import wants_toolchain
from hermes.agent.prompt.types import PromptInputs
from hermes.agent.transcript import RowMeta, Transcript
from hermes.core.clock import Instant
from hermes.core.config.env import EnvFile
from hermes.core.config.layers import effective
from hermes.core.config.store import Config, ConfigStore
from hermes.core.home import Home
from hermes.model import Cancel, Route, Usage, resolve
from hermes.store import MessageRecord, SessionRecord, SessionStore, UsageDelta, open_state
from hermes.tools import (
    ConversationState,
    NoProvisioner,
    Provisioner,
    SurfaceContext,
    ToolContext,
    ToolSurface,
    build_surface,
    sync_bundled_skills,
)


class SessionNotFound(LookupError):
    """No session with that id in this home's `state.db`."""


class SessionBusy(RuntimeError):
    """A turn is already running on this session."""


@dataclass(frozen=True, slots=True)
class SessionOptions:
    """How to open a conversation, beyond the home, the environment and the directory. None or
    empty means "not given": the profile's config decides.

    The CLI parses its flags into this once: `toolsets` and `skills` already split on commas,
    `ignore_user_config` and `ignore_rules` already fold in `--safe-mode` and
    `HERMES_IGNORE_USER_CONFIG=1`."""

    source: str = "cli"                # `sessions.source`: cli, tui, oneshot, telegram, ...
    platform: str = "cli"              # the surface the prompt and the toolsets are built for
    oneshot: bool = False              # nobody can answer a question or see a later result
    model: str | None = None
    provider: str | None = None
    reasoning: str | None = None
    toolsets: tuple[str, ...] | None = None
    skills: tuple[str, ...] = ()
    usage_file: str | None = None
    yolo: bool = False
    accept_hooks: bool = False
    pass_session_id: bool = False
    checkpoints: bool = False
    ignore_user_config: bool = False
    ignore_rules: bool = False


@dataclass(frozen=True, slots=True)
class _Setup:
    """What opening reads before it knows whether the session is new or resumed."""

    home: Home
    environ: Mapping[str, str]
    config: Config
    route: Route
    store: SessionStore
    packages: Provisioner


class Session:
    """Use `Session.open` or `Session.resume`; close it (or use it as a context manager)."""

    def __init__(self, setup: _Setup, session_id: str, surface: ToolSurface, transcript: Transcript,
                 tools: ToolContext) -> None:
        self.id = session_id
        self.route = setup.route
        self.surface = surface
        self.transcript = transcript
        self._setup = setup
        self._tools = tools
        self._limits = _limits(setup.config)
        self._lock = threading.Lock()
        self._cancel: Cancel | None = None

    @classmethod
    def open(cls, home: Home, *, environ: Mapping[str, str], cwd: Path, options: SessionOptions = SessionOptions(),
             packages: Provisioner | None = None) -> Session:
        """A new conversation in *cwd*. Nothing is stored until its first message. *packages*
        answers for optional packages (None: none is installed or installable)."""
        started = time.time()
        setup = _setup(home, environ, options, packages or NoProvisioner())
        session_id = f"{datetime.fromtimestamp(started):%Y%m%d_%H%M%S}_{uuid.uuid4().hex[:6]}"
        cwd = cwd.resolve()
        with ThreadPoolExecutor(2) as side:
            # The toolchain probe spawns Pythons (~0.25 s); it overlaps the skills sync and the
            # surface build instead of delaying the first request.
            probe = side.submit(toolchain_line, setup.environ) if wants_toolchain(setup.config, setup.environ) else None
            version = side.submit(_code_version)
            surface = _surface(setup, options)
            scratch = home.mkdir("cache", "scratch")
            snapshot = build_prompt(PromptInputs(
                home=home, cwd=cwd, scratch=scratch, config=setup.config, environ=setup.environ,
                model=setup.route.model, provider=setup.route.provider, platform=options.platform,
                session_id=session_id, started=Instant(started), tool_names=frozenset(surface.names)),
                Extras(oneshot=options.oneshot, pass_session_id=options.pass_session_id,
                       skip_context_files=options.ignore_rules, toolchain=probe.result() if probe else ""))
            record = SessionRecord(
                id=session_id, source=options.source, model=setup.route.model, started_at=started, cwd=str(cwd),
                profile_name=home.profile.name, user_id=None, system_prompt=snapshot.text,
                tool_surface=surface.to_json(version.result()), billing_provider=setup.route.provider,
                billing_base_url=setup.route.endpoint.url)
        transcript = Transcript(snapshot.text, _Sink(setup.store, record, created=False))
        return cls(setup, session_id, surface, transcript, _tool_context(setup, options, session_id, cwd, scratch))

    @classmethod
    def resume(cls, home: Home, session_id: str, *, environ: Mapping[str, str], cwd: Path | None = None,
               options: SessionOptions = SessionOptions(), packages: Provisioner | None = None) -> Session:
        """The stored conversation *session_id*, its prompt and tools[] as pinned. *cwd* None means
        the directory it was started in (or the process's, when that one is gone)."""
        setup = _setup(home, environ, options, packages or NoProvisioner())
        stored = setup.store.load(session_id)
        if stored is None:
            setup.store.db.close()
            raise SessionNotFound(session_id)
        if cwd is None:
            cwd = Path(stored.cwd) if stored.cwd and Path(stored.cwd).is_dir() else Path.cwd()
        fresh = _surface(setup, options)
        surface = fresh.pinned(stored.tool_surface) if stored.tool_surface else fresh
        record = SessionRecord(id=session_id, source=stored.source, model=stored.model or setup.route.model,
                               started_at=0.0, cwd=str(cwd), profile_name=home.profile.name, user_id=None,
                               system_prompt=stored.system_prompt, tool_surface=stored.tool_surface,
                               billing_provider=setup.route.provider, billing_base_url=setup.route.endpoint.url)
        transcript = Transcript.restore(stored.system_prompt, (_wire(m) for m in stored.messages),
                                        _Sink(setup.store, record, created=True))
        tools = _tool_context(setup, options, session_id, cwd.resolve(), home.mkdir("cache", "scratch"))
        return cls(setup, session_id, surface, transcript, tools)

    def run_turn(self, text: str, on_event: EventSink | None = None) -> TurnResult:
        """Send *text* and run until the model answers, fails or is interrupted. Raises
        `SessionBusy` when another thread's turn is still running."""
        if not self._lock.acquire(blocking=False):
            raise SessionBusy(self.id)
        emit = on_event or _ignore
        try:
            cancel = self._cancel = Cancel()
            turn = Turn(route=self.route, surface=self.surface, transcript=self.transcript,
                        tools=replace(self._tools, cancel=cancel), environ=self._setup.environ,
                        limits=self._limits, emit=emit, cancel=cancel)
            result = run_turn(turn, text)
        finally:
            self._cancel = None
            self._lock.release()
        emit(TurnEnded(result))
        return result

    def interrupt(self, reason: str = "interrupted") -> bool:
        """Stop the running turn; False when no turn is running."""
        cancel = self._cancel
        return cancel.set(reason) if cancel is not None else False

    def close(self) -> None:
        self.interrupt("the session was closed")
        with self._lock:
            self._setup.store.db.close()

    def __enter__(self) -> Session:
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()


def _ignore(_event: object) -> None:
    pass


def _setup(home: Home, environ: Mapping[str, str], options: SessionOptions, packages: Provisioner) -> _Setup:
    environ = _with_dotenv(home, environ)
    if options.ignore_user_config:
        config = Config(effective({}, lookup=environ.get), {})
    else:
        config = ConfigStore(home.path).load(lookup=environ.get)
    route = _route(config, options, environ)
    return _Setup(home, environ, config, route, SessionStore(open_state(home.path)), packages)


def _with_dotenv(home: Home, base: Mapping[str, str]) -> dict[str, str]:
    """The process environment with the home's `.env` over it: the user's file beats a stale
    shell export."""
    try:
        dotenv = EnvFile.parse((home.path / ".env").read_bytes()).resolve(base)
    except FileNotFoundError:
        dotenv = {}
    return {**base, **dotenv}


def _route(config: Config, options: SessionOptions, environ: Mapping[str, str]) -> Route:
    section: Any = config.get("model")
    section = dict(section) if isinstance(section, dict) else {"default": section}
    if options.model:
        section["default"] = options.model
    if options.provider:
        section["provider"] = options.provider
    agent = dict(config.get("agent") or {})
    if options.reasoning:
        agent["reasoning_effort"] = options.reasoning
    return resolve(section, agent, environ)


def _surface(setup: _Setup, options: SessionOptions) -> ToolSurface:
    """Sync the bundled skills first: the skills index and the skill tools read the home's copy."""
    sync_bundled_skills(setup.home, config=setup.config, environ=setup.environ)
    return build_surface(SurfaceContext(
        platform=options.platform, model=setup.route.model, provider=setup.route.provider, oneshot=options.oneshot,
        config=setup.config, environ=setup.environ, enabled_toolsets=options.toolsets, packages=setup.packages))


def _tool_context(setup: _Setup, options: SessionOptions, session_id: str, cwd: Path, scratch: Path) -> ToolContext:
    return ToolContext(home=setup.home, cwd=cwd, environ={**setup.environ, "TMPDIR": str(scratch)},
                       config=setup.config, session_id=session_id, platform=options.platform,
                       state=ConversationState(), packages=setup.packages)


def _code_version() -> str:
    """The code identity a tools[] pin records; a reader compares it before reusing the pin."""
    from importlib import metadata

    try:
        return metadata.version("hermes-agent")
    except metadata.PackageNotFoundError:
        return "0.0.0"


def _limits(config: Config) -> Limits:
    raw = config.get("agent.max_turns")
    try:
        cap = int(raw) if raw is not None and str(raw).strip().lower() not in ("none", "unlimited", "inf") else 0
    except ValueError:
        cap = 0
    retries = config.get("agent.api_max_retries")
    return Limits(max_iterations=cap if cap > 0 else None, max_retries=int(retries) if retries is not None else 3)


def _wire(message: MessageRecord) -> dict[str, Any]:
    row: dict[str, Any] = {"role": message.role, "content": message.content}
    if message.tool_calls:
        row["tool_calls"] = list(message.tool_calls)
    if message.tool_call_id is not None:
        row["tool_call_id"] = message.tool_call_id
    return row


def _delta(usage: Usage | None) -> UsageDelta | None:
    if usage is None:
        return None
    return UsageDelta(api_calls=1, input_tokens=usage.prompt_tokens, output_tokens=usage.completion_tokens,
                      cache_read_tokens=usage.cache_read_tokens, reasoning_tokens=usage.reasoning_tokens)


class _Sink:
    """Stores each transcript row as it is appended. A new session's row is written with its first
    message, and a reply's usage with the reply: one commit (one fsync) per row."""

    def __init__(self, store: SessionStore, record: SessionRecord, *, created: bool) -> None:
        self.store, self.record, self.created = store, record, created

    def __call__(self, message: Mapping[str, Any], meta: RowMeta) -> None:
        row = MessageRecord(
            role=message["role"], content=message.get("content"), timestamp=time.time(),
            tool_calls=tuple(message.get("tool_calls") or ()), tool_call_id=message.get("tool_call_id"),
            tool_name=meta.call.name if meta.call else None, finish_reason=meta.finish)
        if not self.created:
            self.store.create(self.record, row)
            self.created = True
            return
        self.store.append(self.record.id, row, _delta(meta.usage))
