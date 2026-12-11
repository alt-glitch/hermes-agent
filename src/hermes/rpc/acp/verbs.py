"""The ACP verbs, each a translation onto the wire's own verbs (`hermes.rpc.handlers`) and services.

A session the editor opens (`session/new`) gets its id here and is created by its first prompt,
as every session is (`turn.send` with `create`); until then only this process knows it. A session
the editor loads, resumes or forks is the stored conversation; the editor may hold any id of it
(a compression tip), and every update is addressed to the id it holds.

Errors keep the shape editors already handle: `{"code": -32603, "message": "Internal error",
"data": {"details": "not_found"}}` for a session this process does not hold.
"""
from __future__ import annotations

import threading
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from typing import TYPE_CHECKING, Any

from hermes.rpc import methods as m
from hermes.rpc.acp import questions, prompts, sessions as _session
from hermes.rpc.acp.jsonrpc import Peer, RpcError
from hermes.rpc.acp.turn import Turn
from hermes.rpc.server import Call, Connection, Fail
from hermes.rpc.types import Answer, ModelChoice, PromptId, RequestId, SessionId, TurnId

if TYPE_CHECKING:
    from hermes.core.home import Home
    from hermes.rpc.assembly import App, Services

type Json = Any

PROTOCOL_VERSION = 1
LIST_PAGE = 50
SOURCE = "acp"


@dataclass(eq=False)
class Held:
    """A session this editor has open."""

    editor_id: str
    key: SessionId
    """The conversation's id: the stream to follow and the session to send to."""
    cwd: str
    mode: str = "default"
    reasoning: str = "default"
    model: ModelChoice | None = None
    """A pick made before the first prompt created the session."""
    turns: set[Turn] = field(default_factory=set)
    """Its prompts still running (an editor may send the next before the last ends: it queues)."""


class Agent:
    def __init__(self, home: Home, peer: Peer, app: Callable[[], App]) -> None:
        self.home, self.peer, self._app = home, peer, app
        self._held: dict[str, Held] = {}
        self._lock = threading.Lock()
        self._form = False
        self._connection = Connection(send=lambda text: None, client="acp", ready=True)
        self.requests: dict[str, Callable[[Json], Json]] = {
            "initialize": self.initialize, "authenticate": self.authenticate, "session/new": self.new,
            "session/load": self.load, "session/resume": self.load, "session/fork": self.fork,
            "session/list": self.list, "session/prompt": self.prompt, "session/set_model": self.set_model,
            "session/set_mode": self.set_mode, "session/set_config_option": self.set_config_option,
        }

    # Dispatch.

    def on_request(self, method: str, params: Json) -> Json:
        handler = self.requests.get(method)
        if handler is None:
            raise RpcError.method_not_found(method)
        try:
            return handler(params if isinstance(params, dict) else {})
        except Fail as failure:
            raise RpcError.internal(failure.kind) from None
        except prompts.Unsupported as error:
            raise RpcError.invalid_params(str(error)) from None

    def on_notification(self, method: str, params: Json) -> None:
        if method == "session/cancel" and isinstance(params, dict):
            held = self._held.get(str(params.get("sessionId")))
            for turn in self._running(held) if held is not None else ():
                turn.cancel()

    def close(self) -> None:
        """The editor is gone: stop the turns its prompts started."""
        for held in list(self._held.values()):
            for turn in self._running(held):
                turn.cancel()

    def _running(self, held: Held) -> tuple[Turn, ...]:
        with self._lock:
            return tuple(held.turns)

    # Connection.

    def initialize(self, params: Json) -> Json:
        self._form = questions.form_elicitation(params)
        return {"protocolVersion": PROTOCOL_VERSION,
                "agentCapabilities": {"loadSession": True, "promptCapabilities": {"image": False},
                                      "sessionCapabilities": {"fork": {}, "list": {}, "resume": {}}},
                "agentInfo": {"name": "hermes-agent", "version": _session.version()},
                "authMethods": _session.auth_methods(self.home)}

    def authenticate(self, params: Json) -> Json:
        method = str(params.get("methodId") or "").strip().lower()
        provider = _session.provider(self.home)
        if provider and method in (_session.SETUP_METHOD, provider):
            return {}
        return None

    # Opening sessions.

    def new(self, params: Json) -> Json:
        key = _mint()
        held = Held(editor_id=key, key=key, cwd=_session.local_cwd(params.get("cwd")))
        with self._lock:
            self._held[key] = held
        return {"sessionId": key, **self._fields(held)}

    def load(self, params: Json) -> Json:
        """`session/load` and `session/resume`: replay the transcript as updates, then answer."""
        editor_id = str(params.get("sessionId") or "")
        held = self._attach(editor_id, params.get("cwd"))
        for update in _session.replay(self._services(), held.key):
            self.peer.notify("session/update", {"sessionId": editor_id, "update": update})
        return self._fields(held)

    def fork(self, params: Json) -> Json:
        from hermes.rpc.handlers import sessions

        parent = self._held_or_stored(str(params.get("sessionId") or ""), params.get("cwd"))
        services = self._services()
        child = _mint()
        sessions.branch(self._call(services), m.BranchSession(session=parent.key, request=RequestId(uuid.uuid4().hex),
                                                              new_session=child))
        held = Held(editor_id=child, key=child, cwd=parent.cwd, mode=parent.mode, reasoning=parent.reasoning)
        with self._lock:
            self._held[child] = held
        return {"sessionId": child, **self._fields(held)}

    def _attach(self, editor_id: str, cwd: Json) -> Held:
        held = self._held.get(editor_id)
        if held is not None:
            return held
        row = self._services().catalog.get(editor_id)
        if row is None:
            raise RpcError.internal("not_found")
        held = Held(editor_id=editor_id, key=SessionId(row.id), cwd=row.cwd or _session.local_cwd(cwd))
        with self._lock:
            return self._held.setdefault(editor_id, held)

    def _held_or_stored(self, editor_id: str, cwd: Json) -> Held:
        held = self._held.get(editor_id)
        if held is not None and self._services().catalog.get(held.key) is None:
            raise RpcError.internal("not_found")  # nothing stored yet to copy
        return held or self._attach(editor_id, cwd)

    def list(self, params: Json) -> Json:
        from hermes.rpc.handlers import sessions

        services = self._services()
        cursor, cwd = params.get("cursor"), params.get("cwd")
        try:
            page = sessions.list_sessions(self._call(services), m.ListSessions(
                limit=LIST_PAGE, before=cursor if isinstance(cursor, str) and cursor else None, sources=(SOURCE,)))
        except Fail:
            return {"sessions": []}
        wanted = _session.same_dir(cwd) if isinstance(cwd, str) and cwd else None
        rows = [_session.info(s) for s in page.sessions if s.message_count > 0
                and (wanted is None or _session.same_dir(s.cwd or ".") == wanted)]
        return {"sessions": rows, **({"nextCursor": page.next} if page.next else {})}

    # Settings.

    def set_model(self, params: Json) -> Json:
        held = self._held_session(params)
        choice = _session.parse_choice(str(params.get("modelId") or ""), self._current(held))
        if choice is None:
            raise RpcError.internal("invalid_params")
        self._pick(held, choice)
        return {}

    def set_mode(self, params: Json) -> Json:
        held = self._held_session(params)
        mode = params.get("modeId")
        if mode not in _session.MODES:
            raise RpcError.internal("invalid_params")
        held.mode = str(mode)
        return {}

    def set_config_option(self, params: Json) -> Json:
        held = self._held_session(params)
        option, value = params.get("configId"), params.get("value")
        if option == _session.EDIT_POLICY_OPTION:
            mode = _session.POLICY_TO_MODE.get(str(value))
            if mode is None:
                raise RpcError.internal("invalid_params")
            held.mode = mode
        elif option == "model":
            choice = _session.parse_choice(value, self._current(held)) if isinstance(value, str) else None
            if choice is None:
                raise RpcError.internal("invalid_params")
            self._pick(held, choice)
        elif option == _session.REASONING_OPTION:
            if value not in _session.REASONING_LEVELS:
                raise RpcError.internal("invalid_params")
            held.reasoning = str(value)
        # Another id is accepted, so an editor's own settings writes do not fail.
        return {"configOptions": _session.config_options(held.mode, self._current(held), held.reasoning)}

    def _pick(self, held: Held, choice: ModelChoice) -> None:
        from hermes.rpc.handlers import sessions

        services = self._services()
        if services.catalog.get(held.key) is None:
            held.model = choice
            return
        sessions.update(self._call(services), m.UpdateSession(session=held.key, model=choice))

    # Prompts.

    def prompt(self, params: Json) -> Json:
        from hermes.rpc.handlers import turns

        held = self._held_session(params)
        text = prompts.prompt_text(params.get("prompt"))
        services = self._services()
        call, key = self._call(services), held.key

        def respond(prompt: PromptId, answer: Answer) -> bool:
            return turns.respond(call, m.Respond(session=key, prompt=prompt, answer=answer)).accepted

        def interrupt(turn: TurnId) -> None:
            turns.interrupt(call, m.Interrupt(session=key, turn=turn))

        def take_back(request: RequestId) -> bool:
            return turns.unqueue(call, m.Unqueue(session=key, request=request)).removed

        request = RequestId(uuid.uuid4().hex)
        row = services.catalog.get(key)
        turn = Turn(self.peer, held.editor_id, request, self._form, respond, interrupt, take_back,
                    title=row.title if row is not None else None)
        with self._lock:
            held.turns.add(turn)
        services.streams.follow(key, turn, None, None)
        try:
            create = None if row else m.NewSession(source=SOURCE, cwd=held.cwd, model=held.model)
            turn.sent(turns.send(call, m.Send(session=key, request=request, text=text, create=create)))
            ending = turn.follow()
        finally:
            services.streams.unfollow(key, turn)
            with self._lock:
                held.turns.discard(turn)
        if ending.outcome == "failed":
            raise RpcError(-32603, "Internal error", {"details": "admitted_turn_failed", "error": ending.error})
        usage = _session.usage(services.catalog.get(key))
        return {"stopReason": "cancelled" if ending.outcome == "interrupted" else "end_turn",
                **({"usage": usage} if usage else {})}

    # Shared.

    def _fields(self, held: Held) -> dict[str, Json]:
        """What new, load, resume and fork answer besides the id: the model picker, the modes, the
        composer's pickers, and where the editor's id sits in the conversation's lineage."""
        current = self._current(held)
        row = self._services().catalog.get(held.key)
        fields: dict[str, Json] = {}
        if current is not None:
            fields["models"] = _session.models(current)
        fields["modes"] = _session.modes(held.mode)
        fields["configOptions"] = _session.config_options(held.mode, current, held.reasoning)
        fields["_meta"] = {"hermes": {"sessionProvenance": _session.provenance(held.editor_id, held.key, row)}}
        return fields

    def _current(self, held: Held) -> ModelChoice | None:
        row = self._services().catalog.get(held.key)
        if row is not None and row.model:
            return ModelChoice(provider=row.provider or "", model=row.model)
        if held.model is not None:
            return held.model
        route = _session.route(self.home)
        return None if route is None else ModelChoice(provider=route.provider, model=route.model)

    def _held_session(self, params: Json) -> Held:
        held = self._held.get(str(params.get("sessionId") or ""))
        if held is None:
            raise RpcError.internal("not_found")
        return held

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
                    raise RpcError.internal(f"the server could not start: {error}") from error
            return self._app

    def close(self) -> None:
        with self._lock:
            if self._app is not None:
                self._app.close()
