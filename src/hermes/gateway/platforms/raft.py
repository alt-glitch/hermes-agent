"""Raft: a local wake endpoint for `raft agent bridge`, which the gateway starts and stops.

Configured by `RAFT_PROFILE` (the Raft CLI profile of the external agent), with the platform block's
`host` (127.0.0.1), `port` (0: any free port), `path` (`/wake`), `bridge_token` (random per start),
`runtime_session` (`default`) and `max_body_bytes` (16 KB).

`connect` serves `POST <path>`, `POST /activity`, `GET /activity/drain` and `GET /health` on the
gateway's loop, then starts `raft --profile P agent bridge --wake-adapter wake-channel
--wake-channel-endpoint <url>` with the token as `RAFT_CHANNEL_TOKEN` (and nothing of Hermes'
credentials); the bridge dies with the gateway. A wake carries no message content (a payload holding a
`text`, `body`, `content`, `message(s)`, `preview` or `snippet` field anywhere is refused): it becomes a
fixed notice in the `runtime_session` DM from `raft-bridge`, keyed by the wake's event id, and the agent
reads and answers its Raft messages with the Raft CLI, so `send` writes nothing. Activity events
(`raft-activity.v1`) wait in a bounded queue the bridge drains.
"""

import asyncio
import contextlib
import json
import logging
import re
import secrets
import shutil
import signal
import subprocess
import sys
import time
from collections import deque
from collections.abc import Sequence
from typing import TYPE_CHECKING, Any

from hermes.core.secret import Secret
from hermes.gateway.listener.server import Request, Response, serve
from hermes.gateway.adapter import Command, Fatal, Sink
from hermes.gateway.listener.server import Request, Response, serve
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

log = logging.getLogger("hermes.gateway.platforms.raft")

TOKEN_HEADER = "x-raft-bridge-token"
WAKE = ("Raft wake hint received. New Raft messages may be pending. If you have not read the Raft manual in this "
        "session, run `raft manual get raft-cli-overview` before using Raft commands.")
_WAKE_IDS = ("eventId", "attemptId", "messageId", "delivery_id", "wake_id", "id")
_CONTENT = frozenset({"body", "content", "message", "messages", "preview", "snippet", "text"})
_SAFE = re.compile(r"^[a-zA-Z0-9._:@/ -]+$")
ACTIVITY_SCHEMA, DRAIN_SCHEMA = "raft-activity.v1", "raft-activity-drain.v1"
ACTIVITY_CAP, QUEUE_CAP = 4096, 500
_ACTIVITY_FIELDS = frozenset({
    "schema", "eventId", "sessionId", "hookEventName", "status", "occurredAt", "toolName", "toolInput", "toolOutput",
    "toolInputTruncated", "toolOutputTruncated", "truncated", "errorClass", "durationMs"})
_BASICS = ("PATH", "HOME", "LANG", "LC_ALL", "TMPDIR", "XDG_CONFIG_HOME", "SSL_CERT_FILE")


def has_content(value: object) -> bool:
    if isinstance(value, dict):
        return any(str(k).strip().lower() in _CONTENT or has_content(v) for k, v in value.items())
    return isinstance(value, list) and any(has_content(item) for item in value)


def _safe(value: object) -> bool:
    return isinstance(value, str) and 0 < len(value) <= 120 and bool(_SAFE.match(value))


def activity(value: object) -> dict[str, Any]:
    """A `raft-activity.v1` event, checked field by field (`ValueError` says which); long tool
    input or output is cut to 4,096 characters and marked truncated."""
    if not isinstance(value, dict):
        raise ValueError("activity event must be an object")
    if value.get("schema") != ACTIVITY_SCHEMA:
        raise ValueError("unsupported activity event schema")
    if unknown := set(value) - _ACTIVITY_FIELDS:
        raise ValueError(f"activity event field {min(unknown)} is not allowed")
    for key in ("eventId", "sessionId", "hookEventName", "occurredAt"):
        if not _safe(value.get(key)):
            raise ValueError(f"activity event {key} must be a safe non-empty string")
    if value.get("status") not in ("ok", "error"):
        raise ValueError("activity event status must be ok|error")
    rules = ((("toolName", "errorClass"), _safe, "a safe string"),
             (("durationMs",), lambda v: isinstance(v, int | float) and not isinstance(v, bool) and v >= 0,
              "a non-negative number"),
             (("truncated", "toolInputTruncated", "toolOutputTruncated"), lambda v: isinstance(v, bool), "a boolean"))
    for keys, valid, what in rules:
        for key in keys:
            if value.get(key) is not None and not valid(value[key]):
                raise ValueError(f"activity event {key} must be {what}")
    event = dict(value)
    if event.get("durationMs") is not None:
        event["durationMs"] = int(event["durationMs"])
    for key in ("toolInput", "toolOutput"):
        content = event.get(key)
        if content is not None and not isinstance(content, str):
            raise ValueError(f"activity event {key} must be a string")
        if content is not None and len(content) > ACTIVITY_CAP:
            event[key] = content[:ACTIVITY_CAP]
            event["truncated"] = event[f"{key}Truncated"] = True
    return event


class Activity:
    """The newest activity events, at most once each; overflow drops the oldest and is counted."""

    def __init__(self, cap: int = QUEUE_CAP) -> None:
        self.events: deque[dict[str, Any]] = deque()
        self.cap, self.dropped = cap, 0

    def push(self, event: Any) -> None:
        self.events.append(activity(event))
        while len(self.events) > self.cap:
            self.events.popleft()
            self.dropped += 1

    def drain(self, most: int) -> dict[str, Any]:
        taken = [self.events.popleft() for _ in range(min(max(1, most), len(self.events)))]
        dropped, self.dropped = self.dropped, 0
        return {"schema": DRAIN_SCHEMA, "events": taken, "dropped": dropped}


class RaftAdapter:
    caps = AdapterCaps(max_len=4096)

    def __init__(self, settings: PlatformSettings) -> None:
        extra = settings.extra
        self.settings = settings
        self.profile = (settings.env("RAFT_PROFILE") or "").strip()
        self.host = str(extra.get("host") or "127.0.0.1")
        self.port = int(extra.get("port") or 0)
        path = str(extra.get("path") or "/wake").strip() or "/wake"
        self.path = path if path.startswith("/") else f"/{path}"
        self.token = settings.secret(None, "bridge_token") or Secret(secrets.token_hex(32))
        self.session = str(extra.get("runtime_session") or "default")
        self.max_body = int(extra.get("max_body_bytes") or 16_384)
        self.activity = Activity()
        self._sink: Sink | None = None
        self._server: asyncio.Server | None = None
        self._bridge: subprocess.Popen[bytes] | None = None
        self._closed = asyncio.Event()

    async def connect(self) -> Identity:
        self._closed = asyncio.Event()
        try:
            self._server = await serve(self._handle, self.host, self.port)
        except OSError as error:
            raise Fatal(f"Raft: cannot listen on {self.host}:{self.port} ({error}); set platforms.raft.port") from None
        port = self._server.sockets[0].getsockname()[1]
        log.info("raft: Raft channel listening on %s:%d%s", self.host, port, self.path)
        self._start_bridge(port)
        return Identity(self.profile or self.session, f"raft/{self.profile or self.session}")

    def _start_bridge(self, port: int) -> None:
        raft = shutil.which("raft", path=self.settings.env("PATH"))
        if raft is None:
            log.warning("raft: raft CLI not found in PATH; bridge not spawned — wake-only polling mode")
            return
        if not self.profile:
            log.warning("raft: RAFT_PROFILE not set; bridge not spawned")
            return
        endpoint = f"http://{self.host}:{port}{self.path}"
        env = {name: value for name in _BASICS if (value := self.settings.env(name))}
        env |= {"RAFT_PROFILE": self.profile, "RAFT_CHANNEL_TOKEN": self.token.reveal()}
        try:
            self._bridge = subprocess.Popen(
                [raft, "--profile", self.profile, "agent", "bridge", "--wake-adapter", "wake-channel",
                 "--wake-channel-endpoint", endpoint], env=env, stdin=subprocess.DEVNULL,
                start_new_session=sys.platform != "win32",
                preexec_fn=_die_with_parent if sys.platform == "linux" else None)
        except OSError:
            log.exception("raft: failed to spawn the bridge")
            return
        log.info("raft: spawned bridge pid=%d profile=%s endpoint=%s", self._bridge.pid, self.profile, endpoint)

    async def listen(self, sink: Sink) -> None:
        self._sink = sink
        try:
            await self._closed.wait()
        finally:
            self._sink = None

    async def close(self) -> None:
        self._closed.set()
        bridge, self._bridge = self._bridge, None
        if bridge is not None:
            await asyncio.to_thread(_stop, bridge)
        if self._server is not None:
            self._server.close()
            self._server = None

    # --- the endpoint ----------------------------------------------------------------------------

    async def _handle(self, request: Request) -> Response:
        if request.method == "GET" and request.path == "/health":
            return Response.json(200, {"status": "ok", "platform": "raft", "runtimeSession": self.session,
                                       "activity": {"queueSize": len(self.activity.events), "endpoint": "/activity",
                                                    "drainEndpoint": "/activity/drain"}})
        known = {("POST", self.path), ("POST", "/activity"), ("GET", "/activity/drain")}
        if (request.method, request.path) not in known:
            return Response.json(404, {"ok": False, "error": "not_found"})
        if not secrets.compare_digest(request.headers.get(TOKEN_HEADER, "").encode(), self.token.reveal().encode()):
            return Response.json(401, {"ok": False, "error": "unauthorized"})
        if request.path == "/activity/drain":
            try:
                most = int(request.query.get("max", "200"))
            except ValueError:
                most = 200
            return Response.json(200, self.activity.drain(most))
        if len(request.body) > self.max_body:
            return Response.json(413, {"ok": False, "error": "payload_too_large"})
        if request.path == "/activity":
            try:
                self.activity.push(json.loads(request.body))
            except ValueError as error:
                return Response.json(400, {"ok": False, "error": "invalid_json" if isinstance(
                    error, json.JSONDecodeError) else str(error)})
            return Response.json(202, {"ok": True})
        return await self._wake(request.body)

    async def _wake(self, body: bytes) -> Response:
        try:
            payload = json.loads(body) if body.strip() else {}
        except ValueError:
            return Response.json(400, {"ok": False, "error": "invalid_json"})
        if not isinstance(payload, dict):
            return Response.json(400, {"ok": False, "error": "invalid_payload"})
        if has_content(payload):
            return Response.json(400, {"ok": False, "error": "content_not_allowed"})
        not_ready = {"ok": False, "error": "not_ready", "runtimeSession": self.session}
        sink = self._sink
        if sink is None:
            log.warning("raft: wake received before the gateway listens")
            return Response.json(503, not_ready)
        try:
            await sink(wake(payload, self.session))
        except Exception:
            log.exception("raft: failed to inject the wake")
            return Response.json(503, not_ready)
        return Response.json(202, {"ok": True, "runtimeSession": self.session})

    # --- out: the agent answers with the Raft CLI ------------------------------------------------

    def render(self, text: str) -> str:
        return text

    async def send(self, out: Outbound) -> SendResult:
        log.debug("raft: send is a no-op; the agent delivers with the raft CLI")
        return SendResult.ok(None)

    async def draft(self, target: ReplyTarget, draft: str, text: str) -> SendResult:
        return SendResult.refused("Raft has no drafts")

    async def edit(self, message_id: PlatformMessageId, out: Outbound) -> SendResult:
        return SendResult.refused("not supported")

    async def delete(self, chat: ChatRef, message_id: PlatformMessageId) -> bool:
        return False

    async def typing(self, chat: ChatRef) -> None:
        return None

    async def react(self, chat: ChatRef, message_id: PlatformMessageId, emoji: str | None) -> None:
        return None

    async def fetch(self, media: MediaRef, limit: int) -> bytes:
        raise LookupError("Raft wakes carry no files")

    async def resolve(self, out: Outbound) -> SendResult:
        return SendResult.refused("not supported")

    async def register(self, commands: Sequence[Command]) -> None:
        return None


def wake(payload: dict[str, Any], session: str) -> Inbound:
    """A wake as the fixed notice, keyed by the bridge's id so a redelivered wake acts once."""
    found = next((payload[k] for k in _WAKE_IDS if payload.get(k)), None)
    message_id = str(found) if found is not None else f"raft-wake-{int(time.time() * 1000)}"
    return Inbound(chat=ChatRef("raft", ids.chat_id(session), ChatType.DM, name="Raft channel"),
                   sender=Sender(ids.user_id("raft-bridge"), "Raft Bridge"),
                   message_id=ids.platform_message_id(message_id), text=WAKE, at=time.time())


def _die_with_parent() -> None:
    import ctypes

    with contextlib.suppress(Exception):
        ctypes.CDLL(None, use_errno=True).prctl(1, signal.SIGTERM)   # PR_SET_PDEATHSIG


def _stop(bridge: subprocess.Popen[bytes]) -> None:
    for step in (bridge.terminate, bridge.kill):
        with contextlib.suppress(OSError):
            step()
        try:
            bridge.wait(timeout=5)
            log.info("raft: bridge process stopped (pid=%d)", bridge.pid)
            return
        except subprocess.TimeoutExpired:
            continue


def create(settings: PlatformSettings, home: Home) -> RaftAdapter:
    return RaftAdapter(settings)

