"""`/api/sessions`: a profile's stored sessions as REST resources, in `main`'s shapes (f7527b0fdb, PR #33134).

Who calls: `hermes peer dm` from another machine (find the chat by exact title, create it, run a turn), external
web UIs (list, read history a page at a time, expand one cut row, rename, pin, archive, fork, delete, stream a
turn) and the Browser's model lock (7cd48733db). Every route answers for one profile: the `Sessions` a profile's
`Api` builds holds that profile's `state.db` and live registry.

Each request is parsed once, at its route, into a frozen value (`Create`, `Patch`, `Fork`, `Chat`, `Lock`,
`store.session_rows.Listing`/`MessageQuery`); a refusal is a `Refusal` carrying `main`'s status, message and
code. Rows are read and written through `hermes.store` (`session_rows`, `catalog`, `SessionStore`); a turn goes
through the profile's live registry exactly like a chat completion (`Api.start`, `Api.events`).
"""

import json
import re
import time
import uuid
from collections.abc import AsyncGenerator, Mapping
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Literal

from hermes.core import ids
from hermes.core.clock import Instant
from hermes.gateway.listener.server import Request, Response, Stream
from hermes.rpc import events as ev
from hermes.rpc.types import SessionId, Usage

if TYPE_CHECKING:
    from hermes.gateway.api.openai import Api, Turn
    from hermes.store.db import Database
    from hermes.store.session_rows import Json, MessageColumns, MessageQuery, ModelLock, SessionColumns

API_SOURCE = "api_server"
MAX_ID = 256
_CONTROL = re.compile(r"[\r\n\x00]")
_SOURCES = frozenset({"api_server", "hermes_browser", "browser", "cli", "telegram", "discord", "slack", "desktop",
                      "dashboard"})
_PATCHABLE = frozenset({"title", "end_reason", "pinned", "archived", "hidden", "unread"})
_TRUE, _FALSE = frozenset({"1", "true", "yes", "on"}), frozenset({"0", "false", "no", "off"})
_STATUS: dict[str, Literal["completed", "failed", "cancelled", "incomplete"]] = {
    "answered": "completed", "failed": "failed", "interrupted": "cancelled", "budget": "incomplete",
    "truncated": "incomplete"}


@dataclass(frozen=True, slots=True)
class Refusal:
    status: int
    message: str
    code: str | None = None
    bare: bool = False                 # `main`'s `{message, type}` envelope (no param, no code)


class _Unset:
    pass


UNSET = _Unset()


@dataclass(frozen=True, slots=True)
class Lock:
    """What a body asks of the session's model: `model`/`model_id`, `provider`/`provider_id`, a `provider::model`
    id, `require_model_lock`. The API's own advertised name is no model at all."""

    provider: str
    model: str | None
    raw_model: str
    required: bool

    @property
    def asked(self) -> bool:
        return bool(self.model or self.provider)

    @property
    def route_source(self) -> Literal["global", "raw_request"]:
        return "raw_request" if self.model else "global"


@dataclass(frozen=True, slots=True)
class Route:
    """Where a turn's model choice came from, as `main` reports it in `runtime`."""

    source: Literal["global", "raw_request", "session_model_lock"]
    provider: str
    model: str
    locked: bool

    @classmethod
    def of(cls, lock: Lock, held: ModelLock | None) -> Route:
        if lock.asked:
            return cls(lock.route_source, lock.provider, lock.model or "", lock.required)
        if held is not None and held.confirmed:
            return cls("session_model_lock", held.provider, held.model, True)
        return cls("global", "", "", False)


@dataclass(frozen=True, slots=True)
class Create:
    id: ids.SessionId
    source: str
    title: str | None
    system_prompt: str | None
    lock: Lock


@dataclass(frozen=True, slots=True)
class Patch:
    title: str | _Unset | None = UNSET
    end_reason: str | None = None
    pinned: bool | None = None
    archived: bool | None = None
    hidden: bool | None = None
    unread: bool | None = None


@dataclass(frozen=True, slots=True)
class Fork:
    id: ids.SessionId
    title: str | None


@dataclass(frozen=True, slots=True)
class Chat:
    text: str
    lock: Lock
    key: str | None                    # `X-Hermes-Session-Key`, echoed


@dataclass
class _Run:
    """One streamed turn: its event numbering and what the reply holds so far."""

    session: ids.SessionId
    run: str = field(default_factory=lambda: f"run_{uuid.uuid4().hex}")
    message: str = field(default_factory=lambda: f"msg_{uuid.uuid4().hex}")
    seq: int = 0
    after_tool: bool = False

    def frame(self, name: str, payload: dict[str, Any]) -> bytes:
        self.seq += 1
        data = {**payload, **{k: v for k, v in (("session_id", self.session), ("run_id", self.run),
                                                  ("seq", self.seq), ("ts", time.time())) if k not in payload}}
        return f"event: {name}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n".encode()


class Sessions:
    def __init__(self, api: Api) -> None:
        services = api.runtime.app.services
        self.api = api
        self.state: Database = services.state
        self.catalog = services.catalog
        self.streams = services.streams
        self.live = services.live
        self.model_name = api.settings.model

    async def handle(self, request: Request, path: str) -> Response | Stream:
        parts = path.strip("/").split("/")[2:]  # after "api/sessions"
        match request.method, parts:
            case "GET", []:
                return self.listing(request)
            case "POST", []:
                return self.create(request)
            case method, [raw, *rest]:
                try:
                    session = ids.session_id(raw)  # the path's id, parsed once: every route below takes the type
                except ids.InvalidId:
                    return _refuse(_missing(raw))  # text that cannot be an id names no session
                return await self._one(request, method, session, rest)
            case _:
                return _NOT_FOUND

    async def _one(self, request: Request, method: str, session: ids.SessionId,
                   rest: list[str]) -> Response | Stream:
        match method, rest:
            case "GET", []:
                return self.get(session)
            case "PATCH", []:
                return self.patch(session, request)
            case "DELETE", []:
                return self.delete(session)
            case "GET", ["messages"]:
                return self.messages(session, request)
            case "GET", ["messages", message]:
                return self.message(session, message)
            case "POST", ["fork"]:
                return self.fork(session, request)
            case "POST", ["chat"]:
                return await self.chat(session, request)
            case "POST", ["chat", "stream"]:
                return await self.chat_stream(session, request)
            case "POST", ["model"]:
                return self.model(session, request)
            case _:
                return _NOT_FOUND

    # --- reads ---------------------------------------------------------------------------------------------

    def listing(self, request: Request) -> Response:
        from hermes.store.session_rows import Listing, list_sessions

        query = request.query
        limit, offset = _bounded(query.get("limit"), 50, 200), _bounded(query.get("offset"), 0, 1_000_000)
        title = (query.get("title") or "").strip() or None
        listing = Listing(limit=limit, offset=offset, source=query.get("source") or None, title=title,
                          include_children=_flag(query.get("include_children")),
                          include_hidden=bool(title) and _flag(query.get("include_hidden")))
        rows = list_sessions(self.state, listing)
        windowed = sum(1 for row in rows if not row.pinned)  # back-filled pins come past the page
        return _reply(200, {"object": "list", "data": [_listed(row) for row in rows], "limit": limit,
                            "offset": offset, "has_more": windowed >= limit})

    def get(self, session: ids.SessionId) -> Response:
        row = self._row(session)
        return row if isinstance(row, Response) else _reply(200, _session(row))

    def messages(self, session: ids.SessionId, request: Request) -> Response:
        from hermes.store.session_rows import read_messages

        row = self._row(session)
        if isinstance(row, Response):
            return row
        query = _message_query(request.query)
        if isinstance(query, Refusal):
            return _refuse(query)
        try:
            page = read_messages(self.state, session, query)
        except KeyError:
            return _refuse(_missing(session))
        pagination: dict[str, Any] = {"limit": query.limit, "offset": query.offset,
                                      "order": "latest" if query.latest else "oldest", "returned": len(page.rows)}
        if query.latest:
            from hermes.store.session_rows import encode_cursor

            pagination["has_more"] = page.more
            pagination["next_cursor"] = (encode_cursor(query.compacted, page.rows[0].id)
                                         if page.more and page.rows else None)
        return _reply(200, {"object": "list", "session_id": page.session_id,
                            "data": [_message(m) for m in page.rows], "pagination": pagination})

    def message(self, session: ids.SessionId, message: str) -> Response:
        from hermes.store.session_rows import read_message

        ident = int(message) if message.isdigit() else 0
        if ident < 1:
            return _refuse(Refusal(404, "Message not found", "message_not_found"))
        row = self._row(session)
        if isinstance(row, Response):
            return row
        found = read_message(self.state, session, ids.message_id(ident))
        if found is None:
            return _refuse(Refusal(404, "Message not found", "message_not_found"))
        tip, stored = found
        return _reply(200, {"object": "hermes.message", "session_id": tip, "data": _message(stored)})

    # --- writes --------------------------------------------------------------------------------------------

    def create(self, request: Request) -> Response:
        from hermes.store.catalog import TitleTaken
        from hermes.store.session_rows import Reservation, SessionExists, SessionRetired, reserve

        body = _body(request)
        parsed = _create(body, self.model_name) if isinstance(body, dict) else body
        if isinstance(parsed, Refusal):
            return _refuse(parsed)
        lock = _model_lock(parsed.lock) if parsed.lock.asked else None
        try:
            row = reserve(self.state, Reservation(id=parsed.id, source=parsed.source, title=parsed.title,
                                                  system_prompt=parsed.system_prompt, model=parsed.lock.model,
                                                  lock=lock, at=Instant.now().epoch_seconds))
        except SessionRetired:
            return _refuse(Refusal(409, f"Session was deleted; its id cannot be reused: {parsed.id}",
                                   "session_deleted"))
        except SessionExists:
            return _refuse(Refusal(409, f"Session already exists: {parsed.id}", "session_exists"))
        except TitleTaken:
            return _refuse(Refusal(400, f"Title '{parsed.title}' is already in use", "invalid_title"))
        self._changed(row.id, "created")
        return _reply(201, _session(row))

    def patch(self, session: ids.SessionId, request: Request) -> Response:
        row = self._row(session)
        if isinstance(row, Response):
            return row
        body = _body(request)
        parsed = _patch(body) if isinstance(body, dict) else body
        if isinstance(parsed, Refusal):
            return _refuse(parsed)
        refused = self._apply(session, parsed)
        if refused is not None:
            return _refuse(refused)
        self._changed(session, "updated")
        return self.get(session)

    def _apply(self, session: ids.SessionId, patch: Patch) -> Refusal | None:
        from hermes.store import SessionStore
        from hermes.store.session_rows import set_flags
        from hermes.store.sessions import TitleRefused

        store = SessionStore(self.state)
        if not isinstance(patch.title, _Unset):
            try:
                store.rename(session, patch.title or None)
            except TitleRefused as refused:
                return Refusal(400, str(refused), "invalid_title")
        if patch.archived is not None:
            self.catalog.update(session, archived=patch.archived)
        if patch.hidden is not None and not patch.pinned:
            set_flags(self.state, session, hidden=patch.hidden)
        if patch.pinned is not None:  # a pin shows the row again: it wins over a hidden in the same request
            store.set_pinned(session, patch.pinned)
            if patch.pinned:
                set_flags(self.state, session, hidden=False)
        if patch.unread is not None:
            set_flags(self.state, session, unread=patch.unread,
                      read_at=None if patch.unread else Instant.now().epoch_seconds)
        if patch.end_reason:
            store.end(session, patch.end_reason, time.time())
        return None

    def delete(self, session: ids.SessionId) -> Response:
        row = self._row(session)
        if isinstance(row, Response):
            return row
        if self.live.running(SessionId(session)) is not None:
            return _refuse(Refusal(409, f"A turn is running in session {session}; stop it first",
                                   "session_active_turn"))
        from hermes.store.session_rows import retire

        deleted = self.catalog.delete(session)
        if deleted:
            retire(self.state, session, Instant.now().epoch_seconds)
            self._changed(session, "deleted")
        return _reply(200, {"object": "hermes.session.deleted", "id": session, "deleted": deleted})

    def fork(self, session: ids.SessionId, request: Request) -> Response:
        from hermes.store import SessionStore
        from hermes.store.catalog import SessionExists, TitleTaken
        from hermes.store.session_rows import next_title, read_session

        source = self._row(session)
        if isinstance(source, Response):
            return source
        body = _body(request)
        parsed = _fork(body) if isinstance(body, dict) else body
        if isinstance(parsed, Refusal):
            return _refuse(parsed)
        if read_session(self.state, parsed.id) is not None:
            return _refuse(Refusal(409, f"Session already exists: {parsed.id}", "session_exists"))
        title = parsed.title if parsed.title is not None else next_title(self.state, source.title or "fork")
        try:
            self.catalog.branch(session, new_id=parsed.id, through=None, title=title, now=time.time())
        except SessionExists:
            return _refuse(Refusal(409, f"Session already exists: {parsed.id}", "session_exists"))
        except TitleTaken:
            return _refuse(Refusal(400, f"Title '{title}' is already in use", "invalid_title"))
        SessionStore(self.state).end(session, "branched", time.time())  # CLI /branch: the original ends here
        self._changed(parsed.id, "created")  # the branch's row is the id the body asked for
        forked = read_session(self.state, parsed.id)
        assert forked is not None
        return _reply(201, _session(forked))

    def model(self, session: ids.SessionId, request: Request) -> Response:
        row = self._row(session)
        if isinstance(row, Response):
            return row
        body = _body(request)
        lock = _lock(body, self.model_name, required=True) if isinstance(body, dict) else body
        if isinstance(lock, Refusal):
            return _refuse(lock)
        refused = _unroutable(lock)
        if refused is not None:
            return _refuse(refused)
        self._hold(session, lock)
        runtime = _runtime(Route(lock.route_source, lock.provider, lock.model or "", True), lock.provider,
                           lock.model or "")
        return _reply(200, {"object": "hermes.session.model_lock", "session_id": session, "runtime": runtime})

    def _hold(self, session: ids.SessionId, lock: Lock) -> None:
        """Every later turn of the session runs on the locked model: it is recorded, and set as the
        session's model (what `/model` sets), which the next turn opens with."""
        from hermes.store.session_rows import set_lock

        set_lock(self.state, session, _model_lock(lock), Instant.now().epoch_seconds)
        self.catalog.update(session, model=lock.model, provider=lock.provider or None)

    # --- turns ---------------------------------------------------------------------------------------------

    async def chat(self, session: ids.SessionId, request: Request) -> Response:
        prepared = self._prepare(session, request)
        if isinstance(prepared, Response):
            return prepared
        chat, route = prepared
        turn = await self.api.start(session, chat.text)
        outcome, error, usage = "failed", "the turn ended without an answer", Usage()
        texts: dict[str, list[str]] = {}
        async for event in self.api.events(turn):
            match event:
                case ev.TextDelta(message=message, text=delta):
                    texts.setdefault(message, []).append(delta)
                case ev.TurnFinished(outcome=done, error=failure, usage=spent):
                    outcome, error, usage = done, failure, spent
                case _:
                    pass
        text = "".join(next(reversed(texts.values()), [])) if texts else ""
        status = _STATUS.get(outcome, "failed")
        body: dict[str, Any] = {"object": "hermes.session.chat.completion", "status": status, "session_id": session,
                                "message": {"role": "assistant", "content": text if status != "failed" else
                                            text or f"The model call failed: {error}"},
                                "usage": _usage(usage), "runtime": _runtime(route)}
        return _reply(200, body, _session_headers(session, chat.key))

    async def chat_stream(self, session: ids.SessionId, request: Request) -> Response | Stream:
        prepared = self._prepare(session, request)
        if isinstance(prepared, Response):
            return prepared
        chat, route = prepared
        before = self.catalog.last_message(session)
        turn = await self.api.start(session, chat.text)
        run = _Run(session)
        runtime = _runtime(route)
        return Stream(200, (("Content-Type", "text/event-stream"), ("Cache-Control", "no-cache"),
                            ("X-Accel-Buffering", "no"), *_session_headers(session, chat.key)),
                      self._frames(chat, turn, run, runtime, before), lambda: self.api.stop(session, turn))

    async def _frames(self, chat: Chat, turn: Turn, run: _Run, runtime: dict[str, Any],
                      before: int) -> AsyncGenerator[bytes]:
        texts: dict[str, list[str]] = {}
        yield run.frame("run.started", {"user_message": {"role": "user", "content": chat.text}, "runtime": runtime})
        yield run.frame("message.started", {"message": {"id": run.message, "role": "assistant"}})
        async for event in self.api.events(turn):
            match event:
                case ev.TextDelta(message=message, text=delta):
                    texts.setdefault(message, []).append(delta)
                    prefix, run.after_tool = "\n\n" if run.after_tool else "", False
                    yield run.frame("assistant.delta", {"message_id": run.message, "delta": prefix + delta})
                case ev.ToolStarted(name=name, preview=preview, arguments=arguments):
                    yield run.frame("tool.started", {"message_id": run.message, "tool_name": name, "preview": preview,
                                                     "args": _arguments(arguments)})
                case ev.ToolFinished(call=call, is_error=failed):
                    run.after_tool = True
                    yield run.frame("tool.failed" if failed else "tool.completed", {
                        "message_id": run.message, "tool_name": turn.tools.get(call), "preview": None, "args": None})
                case ev.TurnFinished(outcome=outcome, error=error, usage=usage):
                    for frame in self._finish(run, texts, outcome, error, usage, runtime, before):
                        yield frame
                case None:
                    yield b": keepalive\n\n"
        yield run.frame("done", {})

    def _finish(self, run: _Run, texts: dict[str, list[str]], outcome: str, error: str | None, usage: Usage,
                runtime: dict[str, Any], before: int) -> list[bytes]:
        from hermes.store.session_rows import After, MessageQuery, read_messages

        status = {"completed": "completed", "cancelled": "cancelled"}.get(_STATUS.get(outcome, "failed"), "failed")
        fields: dict[str, Any] = {"completed": status == "completed", "partial": False,
                                  "interrupted": status == "cancelled"}
        if status == "failed":
            fields["turn_exit_reason"] = outcome if outcome != "failed" else "model_error"
        text = "".join(next(reversed(texts.values()), [])) if texts else ""
        bound = After(ids.message_id(before)) if before > 0 else None  # 0: the session held no message yet
        rows = read_messages(self.state, run.session, MessageQuery(limit=500, bound=bound)).rows
        made = [_turn_message(row) for row in rows if row.role in ("assistant", "tool")]
        frames = [run.frame("assistant.completed", {"session_id": run.session, "message_id": run.message,
                                                    "content": text, **fields, "runtime": runtime}),
                  run.frame(f"run.{status}", {"session_id": run.session, "message_id": run.message, **fields,
                                              "messages": made, "usage": _usage(usage), "runtime": runtime})]
        if status == "failed" and error:
            frames.insert(0, run.frame("error", {"message": error}))
        return frames

    def _prepare(self, session: ids.SessionId, request: Request) -> tuple[Chat, Route] | Response:
        """The shared prelude of both turn routes, in `main`'s order: the concurrency cap, the session key
        header, the session, the body, the lock; then the turn's model is held when the body locks it."""
        limited = self.api.limited()
        if limited is not None:
            return limited
        key = _session_key(request.headers.get("x-hermes-session-key", ""))
        if isinstance(key, Refusal):
            return _refuse(key)
        row = self._row(session)
        if isinstance(row, Response):
            return row
        body = _body(request)
        chat = _chat(body, key, self.model_name) if isinstance(body, dict) else body
        if isinstance(chat, Refusal):
            return _refuse(chat)
        refused = _unroutable(chat.lock)
        if refused is not None:
            return _refuse(refused)
        if row.source != API_SOURCE:  # another surface owns this conversation: the API never writes into it
            return _refuse(Refusal(409, "permission_denied", "permission_denied"))
        if chat.lock.required:
            self._hold(session, chat.lock)
        return chat, Route.of(chat.lock, row.lock)

    # --- helpers -------------------------------------------------------------------------------------------

    def _row(self, session: ids.SessionId) -> SessionColumns | Response:
        from hermes.store.session_rows import read_session

        row = read_session(self.state, session)
        return row if row is not None else _refuse(_missing(session))

    def _changed(self, session: ids.SessionId, change: Literal["created", "updated", "deleted"]) -> None:
        self.streams.emit(None, ev.SessionsChanged(session=SessionId(session), change=change))


# --- parsing: each body once, into its value ----------------------------------------------------------------


def _body(request: Request) -> dict[str, Any] | Refusal:
    try:
        value = json.loads(request.body or b"{}")
    except ValueError:
        return Refusal(400, "Invalid JSON in request body")
    if not isinstance(value, dict):
        return Refusal(400, "Request body must be a JSON object")
    return value


def _create(body: Mapping[str, Any], virtual_model: str) -> Create | Refusal:
    raw = body.get("id") or body.get("session_id")
    ident = str(raw).strip() if raw else f"api_{int(time.time())}_{uuid.uuid4().hex[:8]}"
    if not ident or _CONTROL.search(ident) or _unsafe(ident):
        return Refusal(400, "Invalid session ID", "invalid_session_id")
    if len(ident) > MAX_ID:
        return Refusal(400, "Session ID too long", "invalid_session_id")
    try:
        parsed = ids.session_id(ident)
    except ids.InvalidId:
        return Refusal(400, "Invalid session ID", "invalid_session_id")
    prompt = body.get("system_prompt")
    if prompt is not None and not isinstance(prompt, str):
        return Refusal(400, "system_prompt must be a string", "invalid_system_prompt")
    lock = _lock(body, virtual_model)
    if isinstance(lock, Refusal):
        return lock
    source = str(body.get("source") or API_SOURCE).strip().lower()
    source = API_SOURCE if source not in _SOURCES else "hermes_browser" if source == "browser" else source
    title = body.get("title")
    return Create(parsed, source, None if title is None else str(title), prompt, lock)


def _patch(body: Mapping[str, Any]) -> Patch | Refusal:
    unknown = sorted(set(body) - _PATCHABLE)
    if unknown:
        return Refusal(400, f"Unsupported session fields: {', '.join(unknown)}", "unsupported_session_field")
    flags: dict[str, bool] = {}
    for name in ("pinned", "archived", "hidden", "unread"):
        if name in body:
            if not isinstance(body[name], bool):
                return Refusal(400, f"'{name}' must be a boolean", "invalid_session_field")
            flags[name] = body[name]
    title: str | _Unset | None = UNSET
    if "title" in body:
        title = "" if body["title"] is None else str(body["title"])
    reason = body.get("end_reason")
    return Patch(title=title, end_reason=str(reason) if reason else None, **flags)


def _fork(body: Mapping[str, Any]) -> Fork | Refusal:
    ident = str(body.get("id") or body.get("session_id") or f"api_{int(time.time())}_{uuid.uuid4().hex[:8]}").strip()
    if not ident or _CONTROL.search(ident) or _unsafe(ident) or len(ident) > MAX_ID:
        return Refusal(400, "Invalid session ID", "invalid_session_id")
    try:
        parsed = ids.session_id(ident)
    except ids.InvalidId:
        return Refusal(400, "Invalid session ID", "invalid_session_id")
    title = body.get("title")
    return Fork(parsed, None if title is None else str(title))


def _chat(body: Mapping[str, Any], key: str | None, virtual_model: str) -> Chat | Refusal:
    text = _text(body.get("message") or body.get("input"))
    if not text.strip():
        return Refusal(400, "Missing 'message' field", "missing_message")
    if body.get("author") is not None and not isinstance(body.get("author"), dict):
        return Refusal(400, "author must be an object", "invalid_author")
    instructions = body.get("system_message") or body.get("instructions")
    if instructions is not None and not isinstance(instructions, str):
        return Refusal(400, "system_message must be a string", "invalid_system_message")
    lock = _lock(body, virtual_model)
    return lock if isinstance(lock, Refusal) else Chat(text, lock, key)


def _lock(body: Mapping[str, Any], virtual_model: str, *, required: bool = False) -> Lock | Refusal:
    raw_model = _clean(body.get("model") or body.get("model_id"), 200)
    provider = _clean(body.get("provider") or body.get("provider_id"), 80)
    model = raw_model
    if "::" in raw_model:
        prefix, _, rest = raw_model.partition("::")
        if re.fullmatch(r"[a-zA-Z0-9_.-]{2,64}", prefix) and rest.strip():
            provider, model = provider or prefix, rest.strip()
    lock = Lock(provider=provider, model=None if not model or model == virtual_model else model,
                raw_model=raw_model, required=required or _flag(body.get("require_model_lock")))
    if lock.required and not lock.asked:
        return Refusal(400, "require_model_lock was set but no model/provider was provided", "missing_model")
    return lock


def _unroutable(lock: Lock) -> Refusal | None:
    if lock.required and lock.model is None:
        return Refusal(409, "Requested Browser model lock cannot be routed; refusing silent global fallback",
                       "model_lock_unavailable")
    return None


def _model_lock(lock: Lock) -> ModelLock:
    from hermes.store.session_rows import ModelLock

    return ModelLock(provider=lock.provider, model=lock.model or "", route_source=lock.route_source,
                     confirmed=lock.required)


def _message_query(query: Mapping[str, str]) -> MessageQuery | Refusal:
    """`main`'s pagination grammar (`limit`, `offset`, `order`, `before_cursor`, `tool_preview_chars`,
    `include_compacted`) as a `MessageQuery`, or the `Refusal` `main` answers."""
    from hermes.store.session_rows import Before, MessageQuery, decode_cursor

    order = query.get("order")
    if order not in (None, "oldest", "latest"):
        return Refusal(400, "order must be one of: oldest, latest", "invalid_pagination")
    try:
        offset = int(query.get("offset", "0"))
        limit = None if query.get("limit") is None else int(query["limit"])
    except ValueError:
        offset, limit = -1, -1
    if offset < 0 or (limit is not None and limit < 0):
        return Refusal(400, "limit and offset must be non-negative integers", "invalid_pagination")
    preview: int | None = None
    if query.get("tool_preview_chars"):
        preview = int(query["tool_preview_chars"]) if query["tool_preview_chars"].lstrip("-").isdigit() else -1
        if not 1 <= preview <= 65536:
            return Refusal(400, "tool_preview_chars must be an integer between 1 and 65536", "invalid_pagination")
    compacted = _flag(query.get("include_compacted"))
    before: ids.MessageId | None = None
    if (cursor := query.get("before_cursor")) is not None:
        if order == "oldest":
            return Refusal(400, "before_cursor is incompatible with order=oldest", "invalid_pagination")
        if offset > 0:
            return Refusal(400, "before_cursor is incompatible with offset", "invalid_pagination")
        try:
            view, before = decode_cursor(cursor)
        except ValueError as error:
            return Refusal(400, str(error), "invalid_pagination")
        if view != compacted:
            return Refusal(400, "before_cursor view does not match include_compacted", "invalid_pagination")
    latest = order == "latest" or before is not None or (order is None and limit is None)
    return MessageQuery(limit=500 if limit is None else min(limit, 500), offset=offset, latest=latest,
                        bound=None if before is None else Before(before), compacted=compacted,
                        preview_chars=preview)


def _session_key(raw: str) -> str | Refusal | None:
    key = raw.strip()
    if not key:
        return None
    if _CONTROL.search(key):
        return Refusal(400, "Invalid session key", bare=True)
    if len(key) > MAX_ID:
        return Refusal(400, "Session key too long", bare=True)
    return key


def _text(value: object) -> str:
    """A message as text: a string, or the text parts of a content list."""
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        return "\n".join(str(part.get("text", "")) for part in value
                         if isinstance(part, dict) and part.get("type") in ("text", "input_text"))
    return ""


def _clean(value: object, cap: int) -> str:
    text = "" if value is None else str(value).strip()
    return "" if len(text) > cap or _CONTROL.search(text) else text


def _flag(value: str | bool | None) -> bool:
    if isinstance(value, bool):
        return value
    return isinstance(value, str) and value.strip().lower() in _TRUE


def _bounded(value: str | None, default: int, cap: int) -> int:
    try:
        parsed = int(value) if value is not None else default
    except ValueError:
        return default
    return default if parsed < 0 else min(parsed, cap)


def _unsafe(ident: str) -> bool:
    """An id that could leave the sessions directory when it names a file (`main`'s `_is_path_unsafe`)."""
    return ".." in ident or "/" in ident or "\\" in ident or (len(ident) >= 2 and ident[0].isalpha()
                                                              and ident[1] == ":")


def _missing(session: str) -> Refusal:
    return Refusal(404, f"Session not found: {session}", "session_not_found")


# --- answers: `main`'s shapes -------------------------------------------------------------------------------


def _reply(status: int, value: object, headers: tuple[tuple[str, str], ...] = ()) -> Response:
    from hermes.gateway.api.openai import _json

    return _json(status, value, headers)


_NOT_FOUND = Response(404, b"404: Not Found", (("Content-Type", "text/plain; charset=utf-8"),))


def _refuse(refusal: Refusal) -> Response:
    error: dict[str, Any] = {"message": refusal.message, "type": "invalid_request_error"}
    if not refusal.bare:
        error |= {"param": None, "code": refusal.code}
    return _reply(refusal.status, {"error": error})


def _session_headers(session: str, key: str | None) -> tuple[tuple[str, str], ...]:
    return (("X-Hermes-Session-Id", session), *((("X-Hermes-Session-Key", key),) if key else ()))


def _columns(row: SessionColumns) -> dict[str, Any]:
    return {"id": row.id, "source": row.source, "user_id": row.user_id, "model": row.model, "title": row.title,
            "started_at": row.started_at, "ended_at": row.ended_at, "end_reason": row.end_reason,
            "message_count": row.message_count, "tool_call_count": row.tool_call_count,
            "input_tokens": row.input_tokens, "output_tokens": row.output_tokens,
            "cache_read_tokens": row.cache_read_tokens, "cache_write_tokens": row.cache_write_tokens,
            "reasoning_tokens": row.reasoning_tokens, "estimated_cost_usd": row.estimated_cost_usd,
            "actual_cost_usd": row.actual_cost_usd, "api_call_count": row.api_call_count,
            "parent_session_id": row.parent_session_id}


def _flags(row: SessionColumns) -> dict[str, Any]:
    # Full system prompts and model_config never cross this API; only whether they exist.
    return {"pinned": row.pinned, "archived": row.archived, "hidden": row.hidden,
            "has_system_prompt": row.has_system_prompt, "has_model_config": row.has_model_config,
            "is_internal_child": row.delegate_child}


def _session(row: SessionColumns) -> dict[str, Any]:
    return {"object": "hermes.session", "session": {**_columns(row), **_flags(row)}}


def _listed(row: SessionColumns) -> dict[str, Any]:
    return {**_columns(row), "last_active": row.last_active, "preview": row.preview, **_flags(row)}


def _message(row: MessageColumns) -> dict[str, Json]:
    content: Json = "" if row.summary else row.content
    out: dict[str, Json] = {
        "id": row.id, "session_id": row.session_id, "role": row.role, "content": content,
        "tool_call_id": row.tool_call_id, "tool_calls": row.tool_calls, "tool_name": row.tool_name,
        "timestamp": row.timestamp, "token_count": row.token_count, "finish_reason": row.finish_reason,
        "reasoning": row.reasoning, "reasoning_content": row.reasoning_content,
        "display_kind": "hidden" if row.summary else row.display_kind}
    if row.cut is not None:
        out |= {"content_truncated": True, "content_bytes": row.cut.bytes, "content_chars": row.cut.chars}
    return out


def _turn_message(row: MessageColumns) -> dict[str, Json]:
    """A message the turn made, as `run.completed` lists them."""
    if row.role == "tool":
        return {"role": "tool", "content": row.content, "tool_call_id": row.tool_call_id,
                "tool_name": row.tool_name, "timestamp": row.timestamp}
    out: dict[str, Json] = {"role": row.role, "content": row.content}
    if row.tool_calls:
        out["tool_calls"] = row.tool_calls
    return out | {"timestamp": row.timestamp, "finish_reason": row.finish_reason, "reasoning": row.reasoning}


def _usage(usage: Usage) -> dict[str, int]:
    return {"input_tokens": usage.input_tokens, "output_tokens": usage.output_tokens,
            "total_tokens": usage.input_tokens + usage.output_tokens}


def _runtime(route: Route, provider: str = "", model: str = "") -> dict[str, Any]:
    """`main`'s `runtime` block: what ran (it reports nothing a turn result does not carry), the route's source,
    what was asked, and `accepted` for a lock."""
    out: dict[str, Any] = {"provider": provider, "model": model, "route_source": route.source,
                           "requested": {"provider": route.provider, "model": route.model}}
    return out | ({"model_lock": "accepted"} if route.locked else {})


def _arguments(arguments: str) -> Json:
    try:
        value: Json = json.loads(arguments or "null")
    except ValueError:
        return None
    return value
