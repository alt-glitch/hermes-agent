"""The ACP verbs: the SDK's `Agent` interface, each verb a translation onto the wire's own verbs
(`hermes.rpc.handlers`) and services.

A session the editor opens (`session/new`) gets its id here and is created by its first prompt,
as every session is (`turn.send` with `create`); until then only this process knows it. A session
the editor loads, resumes or forks is the stored conversation; the editor may hold any id of it
(a compression tip), and every update is addressed to the id it holds.

The services are synchronous (threads, SQLite); every verb that reaches them runs that part on a
worker thread, so the event loop keeps reading the editor (a `session/cancel` during a prompt).

Errors keep the shape editors already handle: `{"code": -32603, "message": "Internal error",
"data": {"details": "not_found"}}` for a session this process does not hold.
"""

import asyncio
import threading
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from typing import TYPE_CHECKING, Any

import acp
from acp.agent.connection import AgentSideConnection
from acp.connection import StreamDirection, StreamEvent
from acp.schema import (
    AgentCapabilities,
    AuthenticateResponse,
    ClientCapabilities,
    ForkSessionResponse,
    HttpMcpServer,
    Implementation,
    InitializeResponse,
    ListSessionsResponse,
    LoadSessionResponse,
    McpServerStdio,
    NewSessionResponse,
    PromptCapabilities,
    PromptResponse,
    ResumeSessionResponse,
    SessionCapabilities,
    SessionConfigOptionSelect,
    SessionForkCapabilities,
    SessionListCapabilities,
    SessionModelState,
    SessionModeState,
    SessionResumeCapabilities,
    SetSessionConfigOptionResponse,
    SetSessionModelResponse,
    SetSessionModeResponse,
    SseMcpServer,
)

from hermes.rpc import methods as m
from hermes.rpc.acp import prompts, questions
from hermes.rpc.acp import sessions as _session
from hermes.rpc.acp.sessions import EditorSessionId
from hermes.rpc.acp.turn import Turn, Update
from hermes.rpc.server import Call, Connection, Fail
from hermes.rpc.types import Answer, Cursor, ModelChoice, PromptId, RequestId, SessionId, TurnId

if TYPE_CHECKING:
    from hermes.core.home import Home
    from hermes.rpc.assembly import App, Services

type McpServers = list[HttpMcpServer | SseMcpServer | McpServerStdio] | None

LIST_PAGE = 50
SOURCE = "acp"
SHUTDOWN_GRACE = 5.0
"""Seconds the prompts still running when the editor hangs up get to end after their interrupt."""


async def off_loop[**P, R](fn: Callable[P, R], *args: P.args, **kwargs: P.kwargs) -> R:
    """*fn* on a worker thread; a service's refusal becomes the error editors handle."""
    try:
        return await asyncio.to_thread(fn, *args, **kwargs)
    except Fail as failure:
        raise acp.RequestError.internal_error({"details": failure.kind}) from None


def not_found() -> acp.RequestError:
    return acp.RequestError.internal_error({"details": "not_found"})


def invalid() -> acp.RequestError:
    return acp.RequestError.internal_error({"details": "invalid_params"})


def _editor_id(value: object) -> EditorSessionId:
    """Keep the editor's address verbatim, including when it names an old tip."""
    if not isinstance(value, str):
        raise invalid()
    return EditorSessionId(value)


@dataclass(eq=False)
class Held:
    """A session this editor has open."""

    editor_id: EditorSessionId
    key: SessionId
    """The conversation's id: the stream to follow and the session to send to."""
    cwd: str
    mode: str = "default"
    reasoning: str = "default"
    model: ModelChoice | None = None
    """A pick made before the first prompt created the session."""
    turns: set[Turn] = field(default_factory=set)
    """Its prompts still running (an editor may send the next before the last ends: it queues)."""


@dataclass(frozen=True, slots=True)
class Fields:
    """What new, load, resume and fork answer besides the id."""

    models: SessionModelState | None
    modes: SessionModeState
    config_options: list[SessionConfigOptionSelect]
    meta: dict[str, Any]


class Agent:
    """The SDK's `Agent` for one editor connection."""

    def __init__(self, home: Home, app: Callable[[], App]) -> None:
        self.home, self._app = home, app
        self._conn: AgentSideConnection | None = None
        self._held: dict[EditorSessionId, Held] = {}
        self._lock = threading.Lock()
        self._form = False
        self._prompts: set[asyncio.Task[Any]] = set()
        self._connection = Connection(send=lambda text: None, client="acp", ready=True)

    def on_connect(self, conn: acp.Client) -> None:
        assert isinstance(conn, AgentSideConnection)
        self._conn = conn

    def observe(self, event: StreamEvent) -> None:
        """`initialize`'s raw capabilities: the SDK's `ClientCapabilities` has no `elicitation`."""
        if event.direction is StreamDirection.INCOMING and event.message.get("method") == "initialize":
            self._form = questions.form_elicitation(event.message.get("params"))

    async def aclose(self) -> None:
        """The editor is gone: interrupt the turns its prompts started, give them a moment to end,
        then drop what is left of the connection."""
        for held in list(self._held.values()):
            for turn in self._running(held):
                await turn.cancel()
        if self._prompts:
            await asyncio.wait(self._prompts, timeout=SHUTDOWN_GRACE)
        if self._conn is not None:
            await self._conn.close()

    def _running(self, held: Held) -> tuple[Turn, ...]:
        with self._lock:
            return tuple(held.turns)

    # Connection.

    async def initialize(self, protocol_version: int, client_capabilities: ClientCapabilities | None = None,
                         client_info: Implementation | None = None, **kwargs: Any) -> InitializeResponse:
        methods = await off_loop(_session.auth_methods, self.home)
        return InitializeResponse(
            protocol_version=acp.PROTOCOL_VERSION,
            agent_capabilities=AgentCapabilities(
                load_session=True, prompt_capabilities=PromptCapabilities(image=False),
                session_capabilities=SessionCapabilities(fork=SessionForkCapabilities(), list=SessionListCapabilities(),
                                                         resume=SessionResumeCapabilities())),
            agent_info=Implementation(name="hermes-agent", version=_session.version()),
            auth_methods=methods)

    async def authenticate(self, method_id: str, **kwargs: Any) -> AuthenticateResponse | None:
        method = method_id.strip().lower()
        provider = await off_loop(_session.provider, self.home)
        if provider and method in (_session.SETUP_METHOD, provider):
            return AuthenticateResponse()
        return None

    async def close_session(self, session_id: str, **kwargs: Any) -> None:
        raise acp.RequestError.method_not_found("session/close")

    async def ext_method(self, method: str, params: dict[str, Any]) -> dict[str, Any]:
        raise acp.RequestError.method_not_found(f"_{method}")

    async def ext_notification(self, method: str, params: dict[str, Any]) -> None:
        return None

    async def cancel(self, session_id: object, **kwargs: Any) -> None:
        held = self._held.get(_editor_id(session_id))
        for turn in self._running(held) if held is not None else ():
            await turn.cancel()

    # Opening sessions.

    async def new_session(self, cwd: str, mcp_servers: McpServers = None, **kwargs: Any) -> NewSessionResponse:
        key = _mint()
        held = Held(editor_id=EditorSessionId(key), key=key, cwd=_session.local_cwd(cwd))
        with self._lock:
            self._held[held.editor_id] = held
        fields = await off_loop(self._fields, held)
        return NewSessionResponse(session_id=key, models=fields.models, modes=fields.modes,
                                  config_options=list(fields.config_options), field_meta=fields.meta)

    async def load_session(self, cwd: str, session_id: object, mcp_servers: McpServers = None,
                           **kwargs: Any) -> LoadSessionResponse:
        fields = await self._replayed(_editor_id(session_id), cwd)
        return LoadSessionResponse(models=fields.models, modes=fields.modes,
                                   config_options=list(fields.config_options), field_meta=fields.meta)

    async def resume_session(self, cwd: str, session_id: object, mcp_servers: McpServers = None,
                             **kwargs: Any) -> ResumeSessionResponse:
        fields = await self._replayed(_editor_id(session_id), cwd)
        return ResumeSessionResponse(models=fields.models, modes=fields.modes,
                                     config_options=list(fields.config_options), field_meta=fields.meta)

    async def _replayed(self, editor_id: EditorSessionId, cwd: str) -> Fields:
        """`session/load` and `session/resume`: replay the transcript as updates, then answer."""

        def read() -> tuple[list[Update], Fields]:
            held = self._attach(editor_id, cwd)
            return list(_session.replay(self._services(), held.key)), self._fields(held)

        updates, fields = await off_loop(read)
        for update in updates:
            await self._client().session_update(session_id=editor_id, update=update)
        return fields

    async def fork_session(self, cwd: str, session_id: object, mcp_servers: McpServers = None,
                           **kwargs: Any) -> ForkSessionResponse:
        held, fields = await off_loop(self._fork, _editor_id(session_id), cwd)
        return ForkSessionResponse(session_id=held.editor_id, models=fields.models, modes=fields.modes,
                                   config_options=list(fields.config_options), field_meta=fields.meta)

    def _fork(self, editor_id: EditorSessionId, cwd: str) -> tuple[Held, Fields]:
        from hermes.rpc.handlers import sessions

        parent = self._held_or_stored(editor_id, cwd)
        services = self._services()
        child = _mint()
        sessions.branch(self._call(services), m.BranchSession(session=parent.key, request=RequestId(uuid.uuid4().hex),
                                                              new_session=child))
        held = Held(editor_id=EditorSessionId(child), key=child, cwd=parent.cwd, mode=parent.mode,
                    reasoning=parent.reasoning)
        with self._lock:
            self._held[held.editor_id] = held
        return held, self._fields(held)

    def _attach(self, editor_id: EditorSessionId, cwd: str) -> Held:
        held = self._held.get(editor_id)
        if held is not None:
            return held
        row = self._services().catalog.get(editor_id)
        if row is None:
            raise not_found()
        held = Held(editor_id=editor_id, key=SessionId(row.id), cwd=row.cwd or _session.local_cwd(cwd))
        with self._lock:
            return self._held.setdefault(editor_id, held)

    def _held_or_stored(self, editor_id: EditorSessionId, cwd: str) -> Held:
        held = self._held.get(editor_id)
        if held is not None and self._services().catalog.get(held.key) is None:
            raise not_found()  # nothing stored yet to copy
        return held or self._attach(editor_id, cwd)

    async def list_sessions(self, cursor: str | None = None, cwd: str | None = None,
                            **kwargs: Any) -> ListSessionsResponse:
        return await off_loop(self._list, cursor, cwd)

    def _list(self, cursor: str | None, cwd: str | None) -> ListSessionsResponse:
        from hermes.rpc.handlers import sessions

        services = self._services()
        try:
            page = sessions.list_sessions(self._call(services), m.ListSessions(
                limit=LIST_PAGE, before=Cursor(cursor) if cursor else None, sources=(SOURCE,)))
        except Fail:
            return ListSessionsResponse(sessions=[])
        wanted = _session.same_dir(cwd) if cwd else None
        rows = [_session.info(s) for s in page.sessions if s.message_count > 0
                and (wanted is None or _session.same_dir(s.cwd or ".") == wanted)]
        return ListSessionsResponse(sessions=rows, next_cursor=page.next or None)

    # Settings.

    async def set_session_model(self, model_id: str, session_id: object, **kwargs: Any) -> SetSessionModelResponse:
        held = self._held_session(session_id)

        def pick() -> None:
            choice = _session.parse_choice(model_id, self._current(held))
            if choice is None:
                raise invalid()
            self._pick(held, choice)

        await off_loop(pick)
        return SetSessionModelResponse()

    async def set_session_mode(self, mode_id: str, session_id: object, **kwargs: Any) -> SetSessionModeResponse:
        held = self._held_session(session_id)
        if mode_id not in _session.MODES:
            raise invalid()
        held.mode = mode_id
        return SetSessionModeResponse()

    async def set_config_option(self, config_id: str, session_id: object, value: str | bool,
                                **kwargs: Any) -> SetSessionConfigOptionResponse:
        held = self._held_session(session_id)
        options = await off_loop(self._set_option, held, config_id, value)
        return SetSessionConfigOptionResponse(config_options=list(options))

    def _set_option(self, held: Held, option: str, value: str | bool) -> list[SessionConfigOptionSelect]:
        if option == _session.EDIT_POLICY_OPTION:
            mode = _session.POLICY_TO_MODE.get(str(value))
            if mode is None:
                raise invalid()
            held.mode = mode
        elif option == "model":
            choice = _session.parse_choice(value, self._current(held)) if isinstance(value, str) else None
            if choice is None:
                raise invalid()
            self._pick(held, choice)
        elif option == _session.REASONING_OPTION:
            if value not in _session.REASONING_LEVELS:
                raise invalid()
            held.reasoning = str(value)
        # Another id is accepted, so an editor's own settings writes do not fail.
        return _session.config_options(held.mode, self._current(held), held.reasoning)

    def _pick(self, held: Held, choice: ModelChoice) -> None:
        from hermes.rpc.handlers import sessions

        services = self._services()
        if services.catalog.get(held.key) is None:
            held.model = choice
            return
        sessions.update(self._call(services), m.UpdateSession(session=held.key, model=choice))

    # Prompts.

    async def prompt(self, prompt: list[prompts.Block], session_id: object, message_id: str | None = None,
                     **kwargs: Any) -> PromptResponse:
        held = self._held_session(session_id)
        try:
            text = await off_loop(prompts.prompt_text, prompt)
        except prompts.Unsupported as error:
            raise acp.RequestError.invalid_params({"details": str(error)}) from None
        task = asyncio.current_task()
        assert task is not None
        self._prompts.add(task)
        try:
            return await self._prompt(held, text)
        finally:
            self._prompts.discard(task)

    async def _prompt(self, held: Held, text: str) -> PromptResponse:
        from hermes.rpc.handlers import turns

        services = await off_loop(self._services)
        call, key = self._call(services), held.key

        def respond(prompt: PromptId, answer: Answer) -> bool:
            return turns.respond(call, m.Respond(session=key, prompt=prompt, answer=answer)).accepted

        def interrupt(turn: TurnId) -> None:
            turns.interrupt(call, m.Interrupt(session=key, turn=turn))

        def take_back(request: RequestId) -> bool:
            return turns.unqueue(call, m.Unqueue(session=key, request=request)).removed

        request = RequestId(uuid.uuid4().hex)
        row = await off_loop(services.catalog.get, key)
        turn = Turn(self._client(), held.editor_id, request, self._form, respond, interrupt, take_back,
                    asyncio.get_running_loop(), title=row.title if row is not None else None)
        with self._lock:
            held.turns.add(turn)
        services.streams.follow(key, turn, None, None)
        try:
            create = None if row else m.NewSession(source=SOURCE, cwd=held.cwd, model=held.model)
            send = m.Send(session=key, request=request, text=text, create=create)
            await turn.sent(await off_loop(turns.send, call, send))
            ending = await turn.follow()
        finally:
            services.streams.unfollow(key, turn)
            with self._lock:
                held.turns.discard(turn)
        if ending.outcome == "failed":
            raise acp.RequestError.internal_error({"details": "admitted_turn_failed", "error": ending.error})
        usage = _session.usage(await off_loop(services.catalog.get, key))
        return PromptResponse(stop_reason="cancelled" if ending.outcome == "interrupted" else "end_turn", usage=usage)

    # Shared.

    def _fields(self, held: Held) -> Fields:
        """The model picker, the modes, the composer's pickers, and where the editor's id sits in
        the conversation's lineage."""
        current = self._current(held)
        row = self._services().catalog.get(held.key)
        return Fields(models=_session.models(current) if current is not None else None,
                      modes=_session.modes(held.mode),
                      config_options=_session.config_options(held.mode, current, held.reasoning),
                      meta={"hermes": {"sessionProvenance": _session.provenance(held.editor_id, held.key, row)}})

    def _current(self, held: Held) -> ModelChoice | None:
        row = self._services().catalog.get(held.key)
        if row is not None and row.model:
            return ModelChoice(provider=row.provider or "", model=row.model)
        if held.model is not None:
            return held.model
        route = _session.route(self.home)
        return None if route is None else ModelChoice(provider=route.provider, model=route.model)

    def _held_session(self, session_id: object) -> Held:
        held = self._held.get(_editor_id(session_id))
        if held is None:
            raise not_found()
        return held

    def _client(self) -> AgentSideConnection:
        assert self._conn is not None, "the SDK connects the agent before it dispatches a verb"
        return self._conn

    def _services(self) -> Services:
        return self._app().services

    def _call(self, services: Services) -> Call[Services]:
        return Call(self._connection, services)


def _mint() -> SessionId:
    """A new session id, shaped like every other session's (`20261210_143000_ab12cd`)."""
    return SessionId(f"{datetime.fromtimestamp(time.time()):%Y%m%d_%H%M%S}_{uuid.uuid4().hex[:6]}")


class LazyApp:
    """The server's services, started by the first verb that needs them, so `initialize` is
    answered without waiting for them. Starting them on a thread at once was slower for both
    `initialize` and `session/new`: the two threads only contend for the interpreter."""

    def __init__(self, home: Home) -> None:
        self.home = home
        self._app: App | None = None
        self._lock = threading.Lock()

    def __call__(self) -> App:
        with self._lock:
            if self._app is None:
                from hermes.rpc.assembly import start

                try:
                    self._app = start(self.home)
                except Exception as error:
                    raise acp.RequestError.internal_error(
                        {"details": f"the server could not start: {error}"}) from error
            return self._app

    def close(self) -> None:
        with self._lock:
            if self._app is not None:
                self._app.close()
