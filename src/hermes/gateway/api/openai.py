"""The OpenAI-compatible HTTP API (`main`'s "API server" platform), on the gateway's loop.

A request is a turn like a chat message: it is sent to the session's live registry with its own
request id and answered from that turn's events (`Runtime.listen`). The session of a chat
completion is `X-Hermes-Session-Id`, else `api-` + the first 16 hex of sha256(system prompt + "\\n" +
first user message), so a client that resends its whole history continues one conversation; the
history the model sees is the stored one, and only the last user message is new.

Enabled by a usable `API_SERVER_KEY` (16+ characters, not a placeholder) in the profile's
environment or `platforms.api_server` with a key; binds `API_SERVER_HOST`:`API_SERVER_PORT`
(127.0.0.1:8642). Every route but `/health` and `/v1/health` needs `Authorization: Bearer <key>`.
Shapes are `main`'s (`_refs/tmp/gateway/spec/lifecycle_api.md` section 3, captures in `api/`).
"""

import asyncio
import hashlib
import hmac
import json
import logging
import time
import uuid
from collections.abc import AsyncGenerator, AsyncIterator, Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

from hermes.core import ids
from hermes.core.config.store import ConfigStore
from hermes.core.config.views import ModelSection
from hermes.core.json import JsonMapping, JsonObject, JsonValue
from hermes.gateway.api.client_ids import BadSessionId, agent_error, client_session_id
from hermes.gateway.api.jobs import Jobs
from hermes.gateway.api.responses import Items
from hermes.gateway.bots import room_members
from hermes.gateway.bots.grants import Permission
from hermes.gateway.bots.room_members import Refused, RoomMembers
from hermes.gateway.inbound.ledger import KEEP_DAYS
from hermes.gateway.listener.server import Request, Response, Stream
from hermes.plugins import plugin_table
from hermes.rpc import events as ev
from hermes.rpc.methods import NewSession, Send
from hermes.rpc.types import Message, RequestId, SessionId, ToolResultPart, TurnId, Usage
from hermes.tools.knowledge.skills.tools import skills_list
from hermes.tools.registry import load
from hermes.tools.registry.types import ConversationState, SurfaceContext, ToolContext
from hermes.tools.specs.vision import aux_vision_available
from hermes.tools.toolsets import Facts, platform_toolsets, rows

if TYPE_CHECKING:
    from hermes.gateway.process.runtime import Runtime

log = logging.getLogger("hermes.gateway.platforms.api_server")

KEEPALIVE = 10.0
TOOL_PROGRESS = "hermes.tool.progress"
SECURITY = (("Content-Security-Policy", "default-src 'none'; frame-ancestors 'none'"),
            ("Permissions-Policy", "camera=(), microphone=(), geolocation=()"),
            ("Strict-Transport-Security", "max-age=31536000; includeSubDomains"),
            ("X-Content-Type-Options", "nosniff"), ("X-Frame-Options", "DENY"), ("X-XSS-Protection", "0"),
            ("Referrer-Policy", "no-referrer"))
_PLACEHOLDERS = frozenset({"changeme", "change-me", "your-api-key", "your_api_key", "xxxxxxxxxxxxxxxx", "secret"})
_AUTH_FAILED = {"error": {"message": "Invalid gateway API key (API_SERVER_KEY)", "type": "gateway_auth_error",
                          "code": "gateway_auth_failed"}}


@dataclass(frozen=True, slots=True)
class ApiSettings:
    key: str
    host: str = "127.0.0.1"
    port: int = 8642
    model: str = "hermes-agent"
    max_runs: int = 10

    @classmethod
    def parse(cls, tree: JsonMapping, environ: Mapping[str, str], *, profile: str = "default"
              ) -> ApiSettings | None:
        """None without a usable key. The advertised model is `model_name`, else the profile's
        name (a named profile), else `hermes-agent`, as `main` names it."""
        from hermes.gateway.config import _block, _mapping

        block = _block(tree, "api_server") or {}
        extra = {**block, **_mapping(block.get("extra"))}
        key = str(extra.get("key") or environ.get("API_SERVER_KEY") or "").strip()
        if not usable(key):
            if block.get("enabled") or environ.get("API_SERVER_KEY"):
                log.error("[Api_Server] Refusing to start: API_SERVER_KEY is a placeholder or too short (<16 chars).")
            return None
        gateway = _mapping(tree.get("gateway"))
        limits = _mapping(gateway.get("api_server"))
        try:
            port = int(extra.get("port") or environ.get("API_SERVER_PORT") or 8642)
            runs = max(0, int(limits.get("max_concurrent_runs", 10)))
        except (TypeError, ValueError):
            port, runs = 8642, 10
        return cls(key=key, host=str(extra.get("host") or environ.get("API_SERVER_HOST") or "127.0.0.1"),
                   port=port, model=str(extra.get("model_name") or environ.get("API_SERVER_MODEL_NAME")
                                        or (profile if profile not in ("default", "custom", "") else "hermes-agent")),
                   max_runs=runs)


def usable(key: str) -> bool:
    return len(key) >= 16 and key.lower() not in _PLACEHOLDERS and len(set(key)) > 2


@dataclass(slots=True)
class Turn:
    """One request's turn as its events arrive."""

    session: SessionId
    request: RequestId
    queue: asyncio.Queue[ev.Event] = field(default_factory=asyncio.Queue)
    turn: TurnId | None = None
    messages: set[str] = field(default_factory=set)
    texts: list[str] = field(default_factory=list)
    tools: dict[str, str] = field(default_factory=dict)
    results: dict[str, str] = field(default_factory=dict)   # a call's result as the model reads it
    prompts: set[str] = field(default_factory=set)   # the questions this turn asked
    after_tool: bool = False
    unlisten: Callable[[], None] | None = None


class Api:
    def __init__(self, runtime: Runtime, settings: ApiSettings) -> None:
        from hermes.gateway.api import Sessions
        from hermes.gateway.api.runs import Runs

        self.runtime = runtime
        self.settings = settings
        self.active = 0
        self.runs = Runs(self)
        self.sessions = Sessions(self)
        self.room_members = RoomMembers(runtime, _json)
        self.jobs = Jobs(runtime)

    async def handle(self, request: Request) -> Response | Stream:
        path = request.path
        if path.startswith("/p/"):  # /p/<profile>/... names this profile's own routes
            path = "/" + path.split("/", 3)[3] if path.count("/") >= 3 else "/"
        if path in ("/health", "/v1/health") and request.method == "GET":
            return _json(200, {"status": "ok", "platform": "hermes-agent", "version": _version()})
        if path.startswith(room_members.PREFIX):   # RoomLink: a grant authenticates these, the API key only invitations
            if request.method == "POST" and path == room_members.PREFIX + "runs/close":
                return await asyncio.to_thread(self.room_members.close_key, request, self.runtime.ledger.find_or_close)
            answer = await self.room_members.handle(request, path, keyed=self._authorized(request))
            if answer is not None:
                return answer
        if (path == "/v1/runs" or path.startswith("/v1/runs/")) and RoomMembers.token(request) is not None:
            return await self._member_run(request, path)
        if not self._authorized(request):
            log.warning("API server rejected invalid API key: remote=%r method=%r path=%r", request.peer,
                        request.method, request.path)
            return _json(401, _AUTH_FAILED)
        match request.method, path:
            case "GET", "/v1/models":
                return _json(200, {"object": "list", "data": [{
                    "id": self.settings.model, "object": "model", "created": int(time.time()), "owned_by": "hermes",
                    "permission": [], "root": self.settings.model, "parent": None}]})
            case "POST", "/v1/chat/completions":
                return await self._limited(self._chat, request)
            case "POST", "/v1/responses":
                return await self._limited(self._responses, request)
            case "GET", _ if path.startswith("/v1/responses/"):
                return self._stored(path.removeprefix("/v1/responses/"))
            case "GET", "/health/detailed":
                return _json(200, self._detailed())
            case "GET", "/v1/capabilities":
                return _json(200, self._capabilities())
            case "GET", "/v1/skills":
                return await asyncio.to_thread(self._skills)
            case "GET", "/v1/toolsets":
                return await asyncio.to_thread(self._toolsets)
            case "POST", "/v1/runs":
                return await self._limited(self.runs.create, request)
            case "GET", _ if path.startswith("/v1/runs/") and path.endswith("/events"):
                return self.runs.events(path.removeprefix("/v1/runs/").removesuffix("/events"))
            case "POST", _ if path.startswith("/v1/runs/") and path.endswith("/steer"):
                return await self.runs.steer(path.removeprefix("/v1/runs/").removesuffix("/steer"), request)
            case "POST", _ if path.startswith("/v1/runs/") and path.endswith("/approval"):
                return await self.runs.approval(path.removeprefix("/v1/runs/").removesuffix("/approval"), request)
            case "POST", _ if path.startswith("/v1/runs/") and path.endswith("/clarify"):
                return await self.runs.clarify(path.removeprefix("/v1/runs/").removesuffix("/clarify"), request)
            case "POST", _ if path.startswith("/v1/runs/") and path.endswith("/stop"):
                return await self.runs.stop(path.removeprefix("/v1/runs/").removesuffix("/stop"))
            case "GET", _ if path.startswith("/v1/runs/") and path.count("/") == 3:
                return self.runs.record(path.removeprefix("/v1/runs/"))
            case _, _ if path == "/api/sessions" or path.startswith("/api/sessions/"):
                return await self.sessions.handle(request, path)
            case _, _ if (path == "/api/jobs" or path.startswith("/api/jobs/")) and (
                    answer := await asyncio.to_thread(self.jobs.handle, request, path)) is not None:
                return _json(*answer)
            case "DELETE", _ if path.startswith("/v1/responses/"):
                response_id = path.removeprefix("/v1/responses/")
                if not self.runtime.ledger.drop_response(response_id):
                    return _not_found(response_id)
                return _json(200, {"id": response_id, "object": "response", "deleted": True})
            case _:
                return Response(404, b"404: Not Found", (("Content-Type", "text/plain; charset=utf-8"),))

    async def _member_run(self, request: Request, route: str) -> Response | Stream:
        """The run routes under a room grant (main's `_check_run_auth`): a member turn a group on another install
        starts here, and its status, events, approvals and stop, each needing its own permission of the grant and
        seeing only the seat's own runs."""
        run_id, _, action = route.removeprefix("/v1/runs").strip("/").partition("/")
        permission: Permission = (
            "stop" if action in ("stop", "resolve-unknown") else "approve" if action in ("approval", "clarify")
            else "status" if request.method == "GET" else "dispatch")
        try:
            scope = await asyncio.to_thread(self.room_members.run_scope, request, permission)
            if request.method == "POST" and not run_id:
                if (refused := self.limited()) is not None:
                    return refused
                return await self.runs.create_member(await asyncio.to_thread(self.room_members.admit, request, scope))
        except Refused as refused:
            return refused.response
        match request.method, action:
            case "GET", "":
                return self.runs.record(run_id, scope)
            case "GET", "events":
                return self.runs.events(run_id, scope)
            case "POST", "approval":
                if self.runs.find(run_id, scope) is not None and _choice(request) not in ("once", "deny"):
                    # a room answers one question, never for the whole session
                    return _json(400, _error("Room approvals require once or deny", "invalid_request_error", None))
                return await self.runs.approval(run_id, request, scope)
            case "POST", "clarify":
                return await self.runs.clarify(run_id, request, scope)
            case "POST", "stop":
                return await self.runs.stop(run_id, scope)
            case "POST", "steer":
                return await self.runs.steer(run_id, request, scope)
            case _:
                return Response(404, b"404: Not Found", (("Content-Type", "text/plain; charset=utf-8"),))

    def _capabilities(self) -> JsonObject:
        """`main`'s `GET /v1/capabilities` (`api_server._handle_capabilities`): what an external UI may use here.
        It claims only what this server answers: a feature it does not have is false and its endpoint is left
        out, as `main` leaves out an endpoint whose feature is off."""
        features: JsonObject = {**FEATURES, "runs_idempotency": {
            "supported": True, "durable": True, "retention_seconds": KEEP_DAYS * 86400}, "cors": False}
        return {"object": "hermes.api_server.capabilities", "platform": "hermes-agent", "model": self.settings.model,
                "auth": {"type": "bearer", "required": True},
                "runtime": {"mode": "server_agent", "tool_execution": "server", "split_runtime": False,
                            "description": "The API server creates a server-side Hermes AIAgent; tools execute on "
                                           "the API-server host unless a future explicit split-runtime mode is "
                                           "enabled."},
                "features": features,
                "endpoints": {name: {"method": method, "path": path} for name, method, path, gate in ENDPOINTS
                              if gate is None or features.get(gate)}}

    def _skills(self) -> Response:
        """`main`'s `GET /v1/skills`: the skills `/skills list` shows (name, description, category; enabled and
        offered here), ordered by category then name, as the agent's own `skills_list` lists them."""
        home = self.runtime.home
        config = ConfigStore(home.path).load(lookup=self.runtime.environ.get)
        context = ToolContext(home=home, cwd=Path(self.runtime.cwd or home.path), environ=self.runtime.environ,
                              config=config, session_id="api_server", platform="api_server",
                              state=ConversationState(), async_delivery=False)
        listed = json.loads(skills_list({}, context))
        if "skills" not in listed:
            log.error("GET /v1/skills failed: %s", listed.get("error"))
            return _json(500, _error("Failed to enumerate skills", "server_error", None))
        return _json(200, {"object": "list", "data": listed["skills"]})

    def _toolsets(self) -> Response:
        """`main`'s `GET /v1/toolsets` (`api_server._handle_toolsets`): each toolset of the `hermes tools` checklist
        (the built-in rows, then the plugins' toolsets), whether the API server's agent has it on, whether it is
        configured, and the tools it expands to.

        "configured" is `main`'s `_toolset_has_keys`. Every checklist category of `main` carries a provider row that
        needs no key (Edge TTS, local Whisper, the managed Nous rows, the local browser, xAI sign-in, cua-driver), and
        the rows outside a category need nothing, so every toolset reads as configured but `vision`, which is
        configured when the auxiliary vision route can resolve: the gate `vision_analyze` itself is offered by.
        Not carried over: a Nous pool-only account, for which `main` hides the managed video row."""
        try:
            home, environ = self.runtime.home, self.runtime.environ
            config = ConfigStore(home.path).load(lookup=environ.get)
            model = config.view(ModelSection)
            table = plugin_table(home, environ, registered=[(spec.toolset, name) for name, spec in load().items()])
            enabled = platform_toolsets(table, config.data, "api_server", Facts.read(home.path, environ),
                                        include_default_mcp=False)
            vision = aux_vision_available(SurfaceContext(
                platform="api_server", model=model.default or "", provider=model.provider or "", oneshot=False,
                config=config, environ={**environ, "HERMES_HOME": str(home.path)}))
            plugins = {p.key: p.description or ", ".join(sorted(p.tools)) for p in table.plugins
                       if p.key not in table.configurable_keys}
            data: list[JsonValue] = []
            for name, label, description in rows(table):
                row: JsonObject = {
                    "name": name, "label": f"🔌 {name.replace('_', ' ').title()}" if name in plugins else label,
                    "description": plugins.get(name, description), "enabled": name in enabled,
                    "configured": vision if name == "vision" else True, "tools": list[JsonValue](sorted(table.resolve(name)))}
                data.append(row)
        except (OSError, ValueError, KeyError) as error:
            log.error("GET /v1/toolsets failed: %s", error)
            return _json(500, _error("Failed to enumerate toolsets", "server_error", None))
        return _json(200, {"object": "list", "platform": "api_server", "data": data})

    def _detailed(self) -> JsonObject:
        """`main`'s `/health/detailed` record: readiness checks, the gateway state file's facts, this
        listener's counters."""
        import os
        import shutil

        from hermes.core.fs import read_json

        home = self.runtime.home
        state = read_json(home.path / "gateway_state.json")
        state = state if isinstance(state, dict) else {}
        disk = shutil.disk_usage(home.path)
        found = state.get("platforms")
        platforms: JsonObject = found if isinstance(found, dict) else {}
        connected: list[JsonValue] = [*sorted(name for name, entry in platforms.items()
                                              if isinstance(entry, dict) and entry.get("state") == "connected")]
        disk_check: JsonObject = {"used_percent": round(100 * disk.used / disk.total, 1) if disk.total else 0.0,
                                  "free_bytes": disk.free}
        checks: JsonObject = {
            "state_db": "ok", "session_store": "ok", "config": "ok", "model": "ok", "disk": disk_check,
            "gateway": {"state": state.get("gateway_state", "running"), "connected_platforms": connected,
                        "platforms": platforms},
            "background_queues": {"active_api_runs": self.active, "process_completions": 0, "active_delegations": 0}}
        api: JsonObject = {"host": self.settings.host, "port": self.settings.port, "active_runs": self.active,
                           "stored_runs": len(self.runs.runs)}
        return {"status": "ok", "readiness": {"status": "ready", "checks": checks}, "platform": "hermes-agent",
                "version": _version(), "gateway_state": state.get("gateway_state", "running"), "platforms": platforms,
                "api_server": api, "active_agents": int(state.get("active_agents", 0) or 0),
                "exit_reason": state.get("exit_reason"), "updated_at": state.get("updated_at"), "pid": os.getpid()}

    def _authorized(self, request: Request) -> bool:
        given = request.headers.get("authorization", "").removeprefix("Bearer ").strip()
        return hmac.compare_digest(given.encode(), self.settings.key.encode())

    def limited(self) -> Response | None:
        """The 429 a turn gets while `max_concurrent_runs` turns run."""
        cap = self.settings.max_runs
        if cap and self.active >= cap:
            return _json(429, _error(f"Too many concurrent runs (max {cap})", "rate_limit_error",
                                     "rate_limit_exceeded"), (("Retry-After", "1"),))
        return None

    async def _limited(self, route: Any, request: Request) -> Response | Stream:
        if (refused := self.limited()) is not None:
            return refused
        try:
            body = request.json()
        except ValueError:
            return _json(400, _error("Invalid JSON body", "invalid_request_error", None))
        if not isinstance(body, dict):
            return _json(400, _error("Invalid JSON body", "invalid_request_error", None))
        return await route(request, body)

    # --- chat completions ------------------------------------------------------------------------

    async def _chat(self, request: Request, body: JsonObject) -> Response | Stream:
        messages = body.get("messages")
        if not isinstance(messages, list) or not messages:
            return _json(400, _error("messages is required", "invalid_request_error", None))
        users = [m for m in messages if isinstance(m, dict) and m.get("role") == "user"]
        if not users:
            return _json(400, _error("at least one user message is required", "invalid_request_error", None))
        text = _content(users[-1].get("content"))
        system = next((_content(m.get("content")) for m in messages if isinstance(m, dict)
                       and m.get("role") == "system"), "")
        named = request.headers.get("x-hermes-session-id", "").strip()
        try:
            session = client_session_id(named) if named else ids.stored_session_id(
                "api-" + hashlib.sha256((system + "\n" + _content(users[0].get("content"))).encode()).hexdigest()[:16])
        except BadSessionId as refused:
            return _json(400, {"error": {"message": str(refused), "type": "invalid_request_error"}})
        key = request.headers.get("idempotency-key")
        if key:
            admitted = self.runtime.ledger.request(f"chat:{key}", hashlib.sha256(request.body).hexdigest())
            if admitted is None:
                return _json(409, _error("admission_conflict", "invalid_request_error", "admission_conflict"))
            new, stored = admitted
            if not new and stored is not None:
                result = json.loads(stored)
                return _json(200, self._completion(result["text"], result["usage"], "stop"),
                             (("X-Hermes-Session-Id", session),))
        turn = await self.start(session, text, unattended=True)
        completion = _chunk_id()
        if body.get("stream"):
            return self._chat_stream(turn, completion)
        outcome, error, usage = await self._wait(turn)
        content = "".join(turn.texts).strip() if outcome != "failed" else f"The model call failed: {error}"
        if key and outcome != "failed":
            self.runtime.ledger.settle_request(f"chat:{key}", json.dumps({"text": content, "usage": usage}))
        elif key:
            self.runtime.ledger.forget_request(f"chat:{key}")
        headers: tuple[tuple[str, str], ...] = (("X-Hermes-Session-Id", session),)
        if outcome == "failed":
            headers += (("X-Hermes-Completed", "false"), ("X-Hermes-Partial", "false"),
                        ("X-Hermes-Error", _header_text(error or "error")))
        return _json(200, self._completion(content, usage, "error" if outcome == "failed" else "stop", completion),
                     headers)

    def _completion(self, content: str, usage: Mapping[str, int], finish: str, ident: str | None = None
                    ) -> JsonObject:
        return {"id": ident or _chunk_id(), "object": "chat.completion", "created": int(time.time()),
                "model": self.settings.model, "choices": [{"index": 0, "message": {"role": "assistant",
                                                                                   "content": content},
                                                           "finish_reason": finish}],
                "usage": dict(usage)}

    def _chat_stream(self, turn: Turn, ident: str) -> Stream:
        created, model = int(time.time()), self.settings.model

        def chunk(delta: JsonObject, finish: str | None = None, **extra: Any) -> bytes:
            body = {"id": ident, "object": "chat.completion.chunk", "created": created, "model": model,
                    "choices": [{"index": 0, "delta": delta, "finish_reason": finish}], **extra}
            return f"data: {json.dumps(body)}\n\n".encode()

        async def frames() -> AsyncGenerator[bytes]:
            yield chunk({"role": "assistant"})
            async for event in self._events(turn):
                match event:
                    case ev.TextDelta(text=text):
                        prefix = "\n\n" if turn.after_tool else ""
                        turn.after_tool = False
                        yield chunk({"content": prefix + text})
                    case ev.ToolStarted(name=name, call=call, arguments=arguments) if not name.startswith("_"):
                        turn.after_tool = True
                        yield _named(TOOL_PROGRESS, {"tool": name, "emoji": "⚙️", "label": _label(arguments),
                                                     "toolCallId": call, "status": "running"})
                    case ev.ToolFinished(call=call) if not turn.tools.get(call, "_").startswith("_"):
                        yield _named(TOOL_PROGRESS, {"tool": turn.tools[call], "toolCallId": call,
                                                     "status": "completed"})
                    case ev.TurnFinished(outcome=outcome, error=error, usage=usage):
                        error = agent_error(error)
                        extra: JsonObject = {"usage": dict(_usage(usage))}
                        if outcome == "failed":
                            extra["error"] = {"message": error or "error", "type": "agent_error"}
                        yield chunk({}, "error" if outcome == "failed" else "stop", **extra)
                        yield b"data: [DONE]\n\n"
                    case None:
                        yield b": keepalive\n\n"

        return self._sse(turn, frames())

    # --- responses -----------------------------------------------------------------------------

    async def _responses(self, request: Request, body: JsonObject) -> Response | Stream:
        text = _input_text(body.get("input"))
        if not text:
            return _json(400, _error("input is required", "invalid_request_error", None))
        previous = body.get("previous_response_id")
        stored = self.runtime.ledger.response(str(previous)) if previous else None
        if previous and stored is None:
            return _not_found(str(previous))
        session = ids.stored_session_id(stored[0] if stored else str(uuid.uuid4()))
        turn = await self.start(session, text, unattended=True)
        response_id = "resp_" + uuid.uuid4().hex[:28]
        if body.get("stream"):
            return self._responses_stream(turn, response_id, body.get("store") is not False)
        items = Items(response_id)
        outcome, error, usage = "failed", "the turn ended without an answer", _usage(None)
        async for update in self._events(turn):
            match update:
                case ev.TurnFinished(outcome=outcome, error=error, usage=spent):
                    error, usage = agent_error(error), _usage(spent)
                case _:
                    _feed(items, turn, update)
        items.finish("".join(turn.texts).strip())
        result = self._response(response_id, items.answer, usage, "failed" if outcome == "failed" else "completed",
                                error)
        if body.get("store") is not False:
            self.runtime.ledger.keep_response(response_id, turn.session, json.dumps(result))
        return _json(200, result, (("X-Hermes-Session-Id", session),))

    def _response(self, response_id: str, output: list[JsonObject], usage: Mapping[str, int], status: str,
                  error: str | None = None) -> JsonObject:
        result: JsonObject = {
            "id": response_id, "object": "response", "status": status, "created_at": int(time.time()),
            "model": self.settings.model, "output": list(output),
            "usage": {"input_tokens": usage["prompt_tokens"], "output_tokens": usage["completion_tokens"],
                      "total_tokens": usage["total_tokens"]}}
        if error:
            result["error"] = {"message": error, "code": "agent_error"}
        return result

    def _responses_stream(self, turn: Turn, response_id: str, store: bool) -> Stream:
        created, items = int(time.time()), Items(response_id)
        seq = iter(range(1_000_000))

        def event(name: str, data: JsonObject) -> bytes:
            return _named(name, {"type": name, **data, "sequence_number": next(seq)})

        async def frames() -> AsyncGenerator[bytes]:
            yield event("response.created", {"response": {"id": response_id, "object": "response",
                                                          "status": "in_progress", "created_at": created,
                                                          "model": self.settings.model, "output": []}})
            async for update in self._events(turn):
                match update:
                    case ev.TurnFinished(outcome=outcome, error=error, usage=usage):
                        error = agent_error(error)
                        text = "".join(items.texts)
                        for name, data in items.finish(text):
                            yield event(name, data)
                        status = "failed" if outcome == "failed" else "completed"
                        result = self._response(response_id, items.terminal(text), _usage(usage), status, error)
                        if store:
                            self.runtime.ledger.keep_response(response_id, turn.session, json.dumps(result))
                        yield event(f"response.{status}", {"response": result})
                    case None:
                        yield b": keepalive\n\n"
                    case _:
                        for name, data in _feed(items, turn, update):
                            yield event(name, data)

        return self._sse(turn, frames())

    def _stored(self, response_id: str) -> Response:
        found = self.runtime.ledger.response(response_id)
        return _json(200, json.loads(found[1])) if found else _not_found(response_id)

    # --- turns -----------------------------------------------------------------------------------

    def events(self, turn: Turn) -> AsyncIterator[ev.Event | None]:
        return self._events(turn)

    def _release(self, turn: Turn) -> None:
        if turn.unlisten is not None:
            turn.unlisten()
            turn.unlisten = None
            self.active -= 1

    def stop(self, turn: Turn) -> None:
        """Also runs if writing the stream's headers failed, before iteration began."""
        self._release(turn)
        self.runtime.app.services.live.cancel_request(turn.session, turn.request)

    async def start(self, session: SessionId, text: str, *, instructions: str = "",
                    unattended: bool = False, create: NewSession | None = None) -> Turn:
        """*unattended*: the OpenAI-shaped routes, whose request/response client can answer no question
        (`main`'s API server has no approval notifier there); runs and session chats ask theirs. *create*: how a
        new conversation opens (default: an API server one in the gateway's directory)."""
        turn = Turn(session=session, request=RequestId(uuid.uuid4().hex))
        turn.unlisten = self.runtime.listen(session, turn.queue.put_nowait)
        self.active += 1
        live, catalog = self.runtime.app.services.live, self.runtime.app.services.catalog
        send = Send(session=turn.session, request=turn.request, text=text, mode="queue",
                    create=create or NewSession(source="api_server", cwd=self.runtime.cwd), instructions=instructions,
                    unattended=unattended)
        try:
            await asyncio.to_thread(live.send, send, lambda s: catalog.get(s) is not None)
        except Exception:
            self._release(turn)
            raise
        return turn

    async def _events(self, turn: Turn) -> AsyncIterator[ev.Event | None]:
        """This request's events, with None for every `KEEPALIVE` seconds of silence; ends after its
        `turn.finished`."""
        try:
            while True:
                try:
                    event = await asyncio.wait_for(turn.queue.get(), KEEPALIVE)
                except TimeoutError:
                    yield None
                    continue
                match event:
                    case ev.TurnStarted(turn=ident, request=request) if request == turn.request:
                        turn.turn = ident
                    case ev.MessageStarted(turn=ident, message=message) if ident == turn.turn:
                        turn.messages.add(message)
                    case ev.TextDelta(message=message) if message in turn.messages:
                        turn.texts.append(event.text)
                        yield event
                    case ev.ReasoningDelta(message=message) if message in turn.messages:
                        yield event
                    case ev.MessageCommitted(message=Message(role="tool", parts=parts), turn=ident) \
                            if ident == turn.turn:
                        for part in parts:
                            if isinstance(part, ToolResultPart):
                                turn.results[part.call] = part.content
                    case ev.ToolStarted(turn=ident, call=call, name=name) if ident == turn.turn:
                        turn.tools[call] = name
                        yield event
                    case ev.ToolFinished(call=call) if call in turn.tools:
                        yield event
                    case ev.PromptOpened(prompt=prompt) if prompt.turn == turn.turn:
                        turn.prompts.add(prompt.id)
                        yield event
                    case ev.PromptClosed(prompt=prompt) if prompt in turn.prompts:
                        turn.prompts.discard(prompt)
                        yield event
                    # By its request too: a turn whose conversation could not open ends without a start.
                    case ev.TurnFinished(turn=ident, request=request) if ident == turn.turn or request == turn.request:
                        yield event
                        return
                    case _:
                        pass
        finally:
            self._release(turn)

    async def _wait(self, turn: Turn) -> tuple[str, str | None, dict[str, int]]:
        async for event in self._events(turn):
            if isinstance(event, ev.TurnFinished):
                return event.outcome, agent_error(event.error), _usage(event.usage)
        return "failed", "the turn ended without an answer", _usage(None)

    def _sse(self, turn: Turn, frames: AsyncGenerator[bytes]) -> Stream:
        return Stream(200, (("Content-Type", "text/event-stream"), ("Cache-Control", "no-cache"),
                            ("X-Accel-Buffering", "no"), ("X-Hermes-Session-Id", turn.session)), frames,
                      lambda: self.stop(turn))


def _feed(items: Items, turn: Turn, update: ev.Event | None) -> list[tuple[str, JsonObject]]:
    """One turn event into the Responses items; a text after a tool starts a new paragraph, as in chat."""
    match update:
        case ev.ReasoningDelta(text=text):
            return items.think(text)
        case ev.TextDelta(text=text):
            prefix = "\n\n" if turn.after_tool else ""
            turn.after_tool = False
            return items.text(prefix + text)
        case ev.ToolStarted(name=name, call=call, arguments=arguments) if not name.startswith("_"):
            turn.after_tool = True
            return items.call(call, name, arguments)
        case ev.ToolFinished(call=call) if call in turn.results:
            return items.result(call, turn.results[call])
        case _:
            return []


def _json(status: int, value: Any, headers: tuple[tuple[str, str], ...] = ()) -> Response:
    return Response(status, json.dumps(value).encode(),
                    (("Content-Type", "application/json; charset=utf-8"), *SECURITY, *headers))


def _header_text(text: str) -> str:
    """A turn's error as one header line: `main`'s 200-character cut; a line break (which no header may hold, and
    which made the server drop the whole answer) becomes a space."""
    return " ".join(text.split())[:200]


def _choice(request: Request) -> object:
    """The `choice` an approval's body names, if it is a JSON object."""
    try:
        body = request.json()
    except ValueError:
        return None
    return body.get("choice") if isinstance(body, dict) else None


def _error(message: str, kind: str, code: str | None) -> JsonObject:
    return {"error": {"message": message, "type": kind, "param": None, "code": code}}


def _not_found(response_id: str) -> Response:
    return _json(404, _error(f"Response not found: {response_id}", "invalid_request_error", None))


def _named(name: str, data: JsonMapping) -> bytes:
    return f"event: {name}\ndata: {json.dumps(dict(data))}\n\n".encode()


def _chunk_id() -> str:
    return "chatcmpl-" + uuid.uuid4().hex[:29]


def _usage(usage: Usage | None) -> dict[str, int]:
    """`main`'s API counts the whole prompt (`session_prompt_tokens`: uncached input, cache reads and writes)."""
    prompt = usage.input_tokens + usage.cache_read_tokens + usage.cache_write_tokens if usage is not None else 0
    completion = usage.output_tokens if usage is not None else 0
    return {"prompt_tokens": prompt, "completion_tokens": completion, "total_tokens": prompt + completion}


def _content(value: object) -> str:
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        return "".join(str(part.get("text", "")) for part in value if isinstance(part, dict))
    return ""


# `main`'s capability flags (api_server.py `_STATIC_FEATURE_FLAGS` and the computed ones), false where this server
# lacks the feature: run approvals and their events, the model-picker inventory, unknown-run resolution.
FEATURES: Final[JsonObject] = {
    "chat_completions": True, "chat_completions_streaming": True, "responses_api": True, "responses_streaming": True,
    "run_submission": True, "run_status": True, "run_events_sse": True, "run_stop": True, "run_steer": True,
    "run_approval_response": True, "tool_progress_events": True, "approval_events": False,
    "session_resources": True, "model_options": False, "session_chat": True, "session_chat_streaming": True,
    "session_fork": True, "session_model_lock": True, "reasoning_streaming": True, "admin_config_rw": False,
    "jobs_admin": False, "memory_write_api": False, "skills_api": True, "audio_api": False, "realtime_voice": False,
    "session_continuity_header": "X-Hermes-Session-Id", "session_key_header": "X-Hermes-Session-Key",
    "run_unknown_resolution": False}

# `main`'s endpoint table (`_CAPABILITY_ENDPOINTS`): (name, method, path, the feature that must be on).
ENDPOINTS: Final = (
    ("health", "GET", "/health", None), ("health_detailed", "GET", "/health/detailed", None),
    ("models", "GET", "/v1/models", None), ("model_options", "GET", "/api/model/options", "model_options"),
    ("chat_completions", "POST", "/v1/chat/completions", None), ("responses", "POST", "/v1/responses", None),
    ("runs", "POST", "/v1/runs", None), ("run_status", "GET", "/v1/runs/{run_id}", None),
    ("run_events", "GET", "/v1/runs/{run_id}/events", None),
    ("run_approval", "POST", "/v1/runs/{run_id}/approval", "run_approval_response"),
    ("run_steer", "POST", "/v1/runs/{run_id}/steer", "run_steer"),
    ("run_unknown_resolution", "POST", "/v1/runs/{run_id}/resolve-unknown", "run_unknown_resolution"),
    ("run_stop", "POST", "/v1/runs/{run_id}/stop", None), ("skills", "GET", "/v1/skills", "skills_api"),
    ("toolsets", "GET", "/v1/toolsets", None), ("sessions", "GET", "/api/sessions", None),
    ("session_create", "POST", "/api/sessions", None), ("session", "GET", "/api/sessions/{session_id}", None),
    ("session_update", "PATCH", "/api/sessions/{session_id}", None),
    ("session_delete", "DELETE", "/api/sessions/{session_id}", None),
    ("session_messages", "GET", "/api/sessions/{session_id}/messages", None),
    ("session_fork", "POST", "/api/sessions/{session_id}/fork", None),
    ("session_chat", "POST", "/api/sessions/{session_id}/chat", None),
    ("session_chat_stream", "POST", "/api/sessions/{session_id}/chat/stream", None),
    ("session_model_lock", "POST", "/api/sessions/{session_id}/model", None),
)


def _input_text(value: object) -> str:
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        users = [item for item in value if isinstance(item, dict) and item.get("role", "user") == "user"]
        return _content(users[-1].get("content")) if users else ""
    return ""


def _label(arguments: str) -> str:
    try:
        parsed = json.loads(arguments or "{}")
    except ValueError:
        return ""
    if isinstance(parsed, dict) and parsed:
        first = next(iter(parsed.values()))
        return str(first)[:80]
    return ""


def _version() -> str:
    from importlib import metadata

    try:
        return metadata.version("hermes-agent")
    except metadata.PackageNotFoundError:
        return "unknown"

