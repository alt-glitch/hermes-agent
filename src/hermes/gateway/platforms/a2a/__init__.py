"""A2A (Agent-to-Agent protocol v1.0): other agents send this agent tasks over HTTP JSON-RPC.

Configured by the platform's block (`enabled: true`, `port`, `advertised_toolsets`, `trusted_peers`) or
`A2A_PORT`, with `A2A_HOST` (127.0.0.1; wider only with a token), `A2A_PEER_TOKENS` / `A2A_BEARER_TOKEN`,
`A2A_TRUSTED_PEERS`, `A2A_ALLOW_ALL_USERS`, `A2A_AGENT_NAME`, `A2A_AGENT_DESCRIPTION`, `A2A_PUBLIC_URL`,
`A2A_RATE_LIMIT` (60/min), `A2A_MAX_PINGPONG_TURNS` (5, at most 20), `A2A_REPLY_TIMEOUT` (300 s),
`A2A_PUSH_SECRET`, `A2A_ADVERTISED_TOOLSETS`. The rules of who may connect are `_guard`'s.

`connect` binds a standard-library HTTP server (its own threads, as on `main`); it serves the Agent
Card at `/.well-known/agent-card.json` (and `agent.json`), `/health`, `/metrics`, and JSON-RPC at `/`
(`SendMessage`, `SendStreamingMessage`, `GetTask`, `ListTasks`, `CancelTask`, `SubscribeToTask`, the
push-notification config methods, and their pre-1.0 `message/send`-style names). A task becomes an
`Inbound` in the DM whose chat is the A2A `contextId` and whose sender is the authenticated peer, its
text framed as untrusted peer input; the request waits for the agent's answer, which arrives as this
adapter's next `send` to that conversation (oldest task first). A reply starting `[INPUT_REQUIRED]`
asks the peer for input. Conversations and an audit trail are written where `main` wrote them.
"""
from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import socket
import threading
import time
from collections import OrderedDict, deque
from collections.abc import Sequence
from concurrent.futures import Future
from concurrent.futures import TimeoutError as FutureTimeout
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import TYPE_CHECKING, Any

from hermes.gateway.adapter import Command, Sink
from hermes.gateway.platforms._web import Lost, NotSent, Web
from hermes.gateway.platforms.a2a import _guard as guard
from hermes.gateway.platforms.a2a import _wire as wire
from hermes.gateway.platforms.a2a._store import Limiter, Logs, Task, Tasks, Turns
from hermes.gateway.types import (
    AdapterCaps,
    ChatRef,
    ChatType,
    Identity,
    Inbound,
    MediaRef,
    Outbound,
    PlatformMessageId,
    ReplyTarget,
    Sender,
    SendResult,
    ids,
)

if TYPE_CHECKING:
    from hermes.core.home import Home
    from hermes.gateway.config import PlatformSettings

log = logging.getLogger("hermes.gateway.platforms.a2a")

MAX_BODY = 1_048_576
KEEPALIVE = 5.0
DESCRIPTION = "Hermes Agent — a general-purpose agent reachable over A2A."
UNSAFE_CONTEXT = ("contextId may only contain ASCII letters, digits, '-' and '_'. Omit contextId to start a new "
                  "conversation.")


@dataclass(frozen=True, slots=True)
class Config:
    port: int = 9900
    name: str = "hermes-agent"
    description: str = DESCRIPTION
    toolsets: tuple[str, ...] = ()
    organization: str = "Hermes Agent"
    provider_url: str = ""
    rate_limit: int = 60
    max_turns: int = 5
    reply_timeout: float = 300.0


class A2AAdapter:
    caps = AdapterCaps(max_len=100_000, max_parts=1)

    def __init__(self, config: Config, gate: guard.Guard, logs: Logs) -> None:
        self.config = config
        self.guard = gate
        self.logs = logs
        self.tasks = Tasks()
        self.turns = Turns()
        self.limiter = Limiter(config.rate_limit)
        self.metrics = dict.fromkeys(("inbound_total", "outbound_total", "streams_started", "push_sent", "push_failed",
                                      "tasks_completed", "tasks_failed", "anti_loop_triggers",
                                      "rate_limit_triggers"), 0)
        self._pending: dict[str, tuple[str, Future[tuple[str, str]]]] = {}
        self._order: dict[str, deque[str]] = {}
        self._owners: OrderedDict[str, str] = OrderedDict()
        self._lock = threading.Lock()
        self._server: ThreadingHTTPServer | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._sink: Sink | None = None
        self._closed = asyncio.Event()

    # --- lifecycle -------------------------------------------------------------------------------

    async def connect(self) -> Identity:
        self._loop = asyncio.get_running_loop()
        self._closed = asyncio.Event()
        host = self.guard.bind_host()
        if host != self.guard.host:
            log.warning("A2A: A2A_HOST=%s ignored — no usable A2A_BEARER_TOKEN or A2A_PEER_TOKENS; binding to "
                        "127.0.0.1. Configure a token to expose A2A remotely.", self.guard.host)
        family = {"address_family": socket.AF_INET6} if ":" in host else {}
        server_class = type("Server", (ThreadingHTTPServer,), family)
        try:
            server = server_class((host, self.config.port), _handler(self))
        except OSError as error:
            raise ConnectionError(f"A2A bind failed: {error}") from None
        server.daemon_threads = True
        self._server = server
        threading.Thread(target=server.serve_forever, daemon=True, name="a2a-http").start()
        if self.guard.unusable_tokens:
            log.error('A2A: A2A_PEER_TOKENS is set but has no name:token pair (expected "alice:tok1,bob:tok2"); %s',
                      "only the shared A2A_BEARER_TOKEN is accepted." if self.guard.bearer
                      else "every request is refused (401) until it is fixed.")
        if self.guard.fails_closed():
            log.error("A2A: exposed on non-loopback bind %s with no A2A_TRUSTED_PEERS; every dispatch will be refused "
                      "(403). Set A2A_TRUSTED_PEERS, or A2A_ALLOW_ALL_USERS=true for a trusted network.", host)
        log.info("A2A: serving Agent Card + JSON-RPC on http://%s:%s (%s) as %r", host, self.config.port,
                 "localhost-only" if self.guard.open_locally else "REMOTE (bearer auth)", self.config.name)
        return Identity(f"{host}:{self.config.port}", self.config.name)

    async def listen(self, sink: Sink) -> None:
        self._sink = sink
        orphan_after = min(86400.0, max(300.0, self.config.reply_timeout))
        while not self._closed.is_set():
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self._closed.wait(), 60.0)
            with self._lock:
                busy = set(self._pending)
            for task_id in self.tasks.stale(orphan_after, busy):
                if self.tasks.finish(task_id, wire.FAILED, "[task orphaned — no reply produced]"):
                    log.warning("A2A: orphaned task %s marked failed (timeout %gs)", task_id, orphan_after)
                    self.metrics["tasks_failed"] += 1

    async def close(self) -> None:
        self._sink = None
        self._closed.set()
        server, self._server = self._server, None
        if server is not None:
            await asyncio.to_thread(server.shutdown)
            server.server_close()
        with self._lock:
            for task_id in list(self._pending):
                self._settle(task_id, wire.FAILED, "[agent shutting down]")

    # --- the agent's answer ----------------------------------------------------------------------

    def render(self, text: str) -> str:
        return text

    async def send(self, out: Outbound) -> SendResult:
        """The agent's answer to the oldest task waiting in this conversation."""
        context = out.target.chat.chat_id
        with self._lock:
            waiting = list(self._order.get(context, ()))
            settled = next((t for t in waiting if self._settle(t, wire.COMPLETED, out.text)), None)
        if settled is None:
            log.debug("A2A: send() for context %s had no pending waiter", context)
        return SendResult.ok(settled or wire.task_id())

    def _settle(self, task_id: str, state: str, text: str) -> bool:
        """Under the lock: hand the waiting request its answer."""
        entry = self._pending.get(task_id)
        if entry is None or entry[1].done():
            return False
        entry[1].set_result((state, text))
        return True

    # --- tasks (called on the server's threads) ---------------------------------------------------

    def admit(self, params: dict[str, Any], peer: str) -> tuple[Task, Future[tuple[str, str]] | None]:
        """A new task: refused at once (a finished `Task`), or handed to the agent (with the
        future its answer arrives on)."""
        text, message_id = wire.text_of(params), wire.message_id_of(params)
        owner = self.guard.owner(peer)
        context = wire.context_of(params) or wire.context_id(peer, message_id)
        task = self.tasks.add(Task(wire.task_id(), context, peer, owner))
        refusal = ("Empty task — nothing to do." if not text else UNSAFE_CONTEXT if not wire.file_safe(context)
                   else self._claim(context, owner))
        if refusal:
            return self._end(task, wire.REJECTED, refusal), None
        turn = self.turns.count(context)
        if turn > self.config.max_turns:
            self.metrics["anti_loop_triggers"] += 1
            log.warning("A2A: anti-loop triggered for context %s (turn %d > %d)", context, turn, self.config.max_turns)
            return self._end(task, wire.REJECTED, f"Anti-loop protection: context {context} exceeded "
                                                  f"{self.config.max_turns} turns. Start a new context or increase "
                                                  "A2A_MAX_PINGPONG_TURNS."), None
        self.logs.audit("inbound", peer, task.id, text)
        self.logs.append(context, "user", text, task.id)
        self.metrics["inbound_total"] += 1
        push = (params.get("configuration") or {}).get("taskPushNotificationConfig") or {}
        url = (push.get("url") or (push.get("pushNotificationConfig") or {}).get("url") or "") if isinstance(
            push, dict) else ""
        if url:
            self.tasks.set_push(task.id, owner, str(url))
        sink, loop = self._sink, self._loop
        if sink is None or loop is None:
            return self._end(task, wire.FAILED, "Agent gateway not ready to accept A2A tasks."), None
        answer: Future[tuple[str, str]] = Future()
        with self._lock:
            self._pending[task.id] = (context, answer)
            self._order.setdefault(context, deque()).append(task.id)
        inbound = Inbound(chat=ChatRef("a2a", ids.chat_id(context), ChatType.DM, name=f"a2a:{peer}"),
                          sender=Sender(ids.user_id(peer), peer), message_id=ids.platform_message_id(task.id),
                          text=guard.frame(peer, text), at=time.time())
        asyncio.run_coroutine_threadsafe(_admitted(sink, inbound), loop)
        self.tasks.working(task.id)
        return task, answer

    def _claim(self, context: str, owner: str) -> str | None:
        """None when *owner* may use the conversation; else why not. A named peer's first message
        stamps the conversation as theirs before anything is admitted."""
        with self._lock:
            held = self._owners.get(context)
            if held is None:
                try:
                    held = self.logs.owner(context)
                    if held is None:
                        if self.guard.tokens:
                            self.logs.stamp(context, owner)
                        held = owner
                except (OSError, ValueError):
                    log.warning("A2A: owner of context %s unreadable or unrecordable; refusing", context, exc_info=True)
                    return "This conversation is unavailable right now. Omit contextId to start a new one."
            self._owners[context] = held
            while len(self._owners) > 10_000:
                self._owners.popitem(last=False)
        return None if held == owner else ("This contextId belongs to another client. Omit contextId to start a new "
                                           "conversation.")

    def _end(self, task: Task, state: str, text: str) -> Task:
        self.metrics["tasks_failed"] += state == wire.FAILED
        self.tasks.finish(task.id, state)
        return Task(task.id, task.context, task.peer, task.owner, state, text)

    def wait(self, task: Task, answer: Future[tuple[str, str]], keepalive: Any = None) -> tuple[str, str]:
        """The agent's answer (or the reason there is none), recorded and with the task finished."""
        deadline = task.created + self.config.reply_timeout
        result = (wire.FAILED, "[agent did not reply in time]")
        while True:
            try:
                result = answer.result(timeout=KEEPALIVE if keepalive else max(0.0, deadline - time.time()))
                break
            except FutureTimeout:
                if time.time() >= deadline:
                    break
                try:
                    keepalive()
                except OSError:
                    result = (wire.FAILED, "[client disconnected]")
                    break
        return self.finish(task, *result)

    def finish(self, task: Task, state: str, reply: str) -> tuple[str, str]:
        with self._lock:
            self._pending.pop(task.id, None)
            order = self._order.get(task.context)
            if order is not None and task.id in order:
                order.remove(task.id)
            if order is not None and not order:
                self._order.pop(task.context, None)
        reply = guard.scrub(reply or "")
        if state == wire.COMPLETED and reply.lstrip().upper().startswith(wire.INPUT_MARKER):
            state, reply = wire.INPUT_REQUIRED, reply.lstrip()[len(wire.INPUT_MARKER):].strip()
        self.logs.append(task.context, "agent", reply, task.id)
        self.logs.audit("outbound", task.peer, task.id, reply)
        counter = "tasks_completed" if state in (wire.COMPLETED, wire.INPUT_REQUIRED) else "tasks_failed"
        self.metrics[counter] += 1
        self.metrics["outbound_total"] += counter == "tasks_completed"
        if self.tasks.finish(task.id, state, reply) is not None:
            self._push(task, state, reply)
        return state, reply

    def cancel(self, task: Task) -> None:
        self.tasks.finish(task.id, wire.CANCELED, "")
        self.turns.reset(task.context)
        with self._lock:
            self._settle(task.id, wire.CANCELED, "")

    def _push(self, task: Task, state: str, reply: str) -> None:
        url = self.tasks.take_push(task.id)
        if not url:
            return
        if not guard.callback_allowed(url, open_locally=self.guard.open_locally):
            self.metrics["push_failed"] += 1
            log.warning("A2A: push notification for task %s blocked — unsafe callback URL: %s", task.id, url)
            return
        payload = wire.status_update(task.id, task.context, state, (reply or "")[:2000])
        headers = {"Content-Type": "application/json"}
        if signature := self.guard.sign(payload):
            headers["X-A2A-Signature"] = signature

        async def post() -> None:
            try:
                answer = await Web(timeout=10.0).request("POST", url, body=json.dumps(payload).encode(),
                                                         headers=headers)
            except (NotSent, Lost) as error:
                self.metrics["push_failed"] += 1
                log.warning("A2A: push notification for task %s failed: %s", task.id, error)
                return
            self.metrics["push_sent" if answer.ok else "push_failed"] += 1

        if self._loop is not None:
            asyncio.run_coroutine_threadsafe(post(), self._loop)

    def card(self, base: str) -> dict[str, Any]:
        return wire.card(name=self.config.name, url=base, description=self.config.description,
                         skills=wire.skills(list(self.config.toolsets)), auth=not self.guard.open_locally,
                         organization=self.config.organization, provider_url=self.config.provider_url)

    # --- the rest of the contract ----------------------------------------------------------------

    async def draft(self, target: ReplyTarget, draft: str, text: str) -> SendResult:
        return SendResult.refused("A2A has no drafts")

    async def edit(self, message_id: PlatformMessageId, out: Outbound) -> SendResult:
        return SendResult.refused("A2A answers are not edited")

    async def delete(self, chat: ChatRef, message_id: PlatformMessageId) -> bool:
        return False

    async def typing(self, chat: ChatRef) -> None:
        return None

    async def react(self, chat: ChatRef, message_id: PlatformMessageId, emoji: str | None) -> None:
        return None

    async def fetch(self, media: MediaRef, limit: int) -> bytes:
        raise LookupError("A2A tasks carry no files here")

    async def resolve(self, out: Outbound) -> SendResult:
        return SendResult.refused("not supported")

    async def register(self, commands: Sequence[Command]) -> None:
        return None


async def _admitted(sink: Sink, inbound: Inbound) -> None:
    await sink(inbound)


def _handler(adapter: A2AAdapter) -> type[BaseHTTPRequestHandler]:
    from hermes.gateway.platforms.a2a._http import Handler

    return type("A2AHandler", (Handler,), {"adapter": adapter})


def create(settings: PlatformSettings, home: Home) -> A2AAdapter:
    extra = settings.extra

    def number(name: str, default: float, key: str = "") -> float:
        try:
            return float(settings.env(name) or (extra.get(key) if key else None) or default)
        except (TypeError, ValueError):
            return default

    toolsets = extra.get("advertised_toolsets") or (settings.env("A2A_ADVERTISED_TOOLSETS") or "").split(",")
    trusted = extra.get("trusted_peers") or []
    try:
        host_name = f"hermes-{socket.gethostname()}"
    except OSError:
        host_name = "hermes-agent"
    config = Config(
        port=int(number("A2A_PORT", 9900, "port")), name=settings.env("A2A_AGENT_NAME") or host_name,
        description=settings.env("A2A_AGENT_DESCRIPTION") or DESCRIPTION,
        toolsets=tuple(str(t).strip() for t in toolsets if str(t).strip()),
        organization=settings.env("A2A_PROVIDER_ORG") or "Hermes Agent",
        provider_url=settings.env("A2A_PROVIDER_URL") or "", rate_limit=int(number("A2A_RATE_LIMIT", 60)),
        max_turns=max(1, min(int(number("A2A_MAX_PINGPONG_TURNS", 5)), 20)),
        reply_timeout=max(1.0, number("A2A_REPLY_TIMEOUT", 300.0)))
    gate = guard.Guard.read(settings.env, settings.secret,
                            [str(p) for p in trusted] if isinstance(trusted, list) else [])
    return A2AAdapter(config, gate, Logs(home.path))

