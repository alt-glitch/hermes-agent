"""LINE through the Messaging API: a signed webhook in, reply tokens and pushes out, standard library.

Configured by `LINE_CHANNEL_ACCESS_TOKEN` and `LINE_CHANNEL_SECRET` (or the block's
`channel_access_token`/`channel_secret`). Also read, the environment before the block: `LINE_HOST`
(unset: every interface), `LINE_PORT` (8646), `LINE_PUBLIC_URL` (the public HTTPS base LINE fetches
our pictures, voice and video from), `LINE_ALLOWED_USERS`/`_GROUPS`/`_ROOMS` and `LINE_ALLOW_ALL_USERS`
(LINE's own gate, before the gateway's), `LINE_SLOW_RESPONSE_THRESHOLD` (45 s; 0 = off) and the texts
of the "Get answer" button (`LINE_PENDING_TEXT`, `_BUTTON_LABEL`, `_DELIVERED_TEXT`, `_EXPIRED_TEXT`);
the block's `webhook_path` (`/line/webhook`), and `api_base_url`/`data_base_url` (a local stand-in).

Connect checks the token (`/v2/bot/info`, which also names the bot, whose own events are dropped)
and binds the webhook server: `POST <path>` (signed; each event handed on, then 200), `GET
<path>/health`, `GET /line/media/<token>/<name>` (files we send, for LINE to fetch). Out: the
message's reply token while it is fresh (free, single use, about a minute), else a push; text with
Markdown stripped (`[label](url)` as `label (url)`), 4,500 characters per bubble. A turn running past
the threshold spends the reply token on a "Get answer" button and holds its answer (`answers`).
Typing is LINE's loading animation, which exists in one-to-one chats only.
"""
from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import mimetypes
import secrets
import tempfile
import time
import urllib.parse
from collections.abc import AsyncGenerator, Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Any

from hermes.gateway.listener.server import Request, Response, Stream, serve_on
from hermes.gateway.adapter import Bound, Command, Fatal, Listener, Sink
from hermes.gateway.platforms.http_client import Lost, NotSent, Reply, Web, write
from hermes.gateway.platforms.line.answers import Answers, State
from hermes.gateway.platforms.line.inbound import Gate, as_map, chat_of, plain, signed, translate
from hermes.gateway.types import (
    AdapterCaps,
    ChatRef,
    Identity,
    MediaKind,
    MediaRef,
    Outbound,
    Outcome,
    ReplyTarget,
    SendResult,
)

if TYPE_CHECKING:
    from hermes.core.home import Home
    from hermes.gateway.config import PlatformSettings

log = logging.getLogger("hermes.gateway.platforms.line")

MAX_LEN = 4500
BUBBLE = 5000
MAX_BODY = 1024 * 1024
TOKEN_LIFE = 50.0
MEDIA_LIFE = 1800.0
MEDIA_PREFIX = "/line/media"
CAPS = AdapterCaps(max_len=MAX_LEN, typing=True, typing_every=2.0,
                   files=frozenset({MediaKind.IMAGE, MediaKind.VOICE, MediaKind.AUDIO, MediaKind.VIDEO}))
_INTERIM = ("⚡", "⏳", "⏩", "💾")   # busy notices and heartbeats: shown at once, never held for a tap
_FILES = {MediaKind.IMAGE: ("image", 10 << 20, "image exceeds 10 MB LINE limit"),
          MediaKind.VOICE: ("audio", 200 << 20, "audio exceeds 200 MB LINE limit"),
          MediaKind.AUDIO: ("audio", 200 << 20, "audio exceeds 200 MB LINE limit"),
          MediaKind.VIDEO: ("video", 200 << 20, "video exceeds 200 MB LINE limit")}
_NEEDS_URL = {"image": "LINE_PUBLIC_URL must be set to send images (LINE only accepts publicly reachable HTTPS URLs)",
              "audio": "LINE_PUBLIC_URL must be set to send audio",
              "video": "LINE_PUBLIC_URL must be set to send video"}
_WILDCARD = frozenset({"0.0.0.0", "::", ""})
_PREVIEW = bytes.fromhex("89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c4890000000d49444154789c6300"
                         "0100000005000100377a7ff20000000049454e44ae426082")
TEXTS = {"pending": "🤔 Still thinking. Tap below to fetch the answer when it's ready.", "button": "Get answer",
         "delivered": "Already replied ✅", "expired": "That request has expired — send your message again."}


def bubble(text: str) -> dict[str, str]:
    return {"type": "text", "text": text if len(text) <= BUBBLE else text[: BUBBLE - 1] + "…"}


class LineAdapter:
    listener: Listener | None = None   # set by `create` from the settings (run 3)
    caps = CAPS

    def __init__(self, api: Web, data: Web, secret: str, *, host: str | None, port: int, path: str, public: str,
                 gate: Gate, threshold: float, texts: dict[str, str], roots: tuple[Path, ...]) -> None:
        self.api, self.data, self.secret = api, data, secret
        self.host, self.port, self.path, self.public = host, port, path, public.rstrip("/")
        self.gate, self.threshold, self.texts, self.roots = gate, threshold, texts, roots
        self.bot: str | None = None
        self.answers = Answers()
        self._tokens: dict[str, tuple[str, float]] = {}       # chat -> (reply token, good until)
        self._turns: dict[str, float | None] = {}             # chat -> when its turn first showed typing
        self._media: dict[str, tuple[Path, float]] = {}
        self._server: Bound | None = None
        self._sink: Sink | None = None
        self._closed = asyncio.Event()

    async def connect(self) -> Identity:
        self._closed.clear()
        try:
            reply = await self.api.request("GET", "/v2/bot/info", timeout=10.0)
        except (NotSent, Lost) as error:
            raise ConnectionError(f"cannot reach the LINE API: {error}") from None
        if reply.status == 401:
            raise Fatal("LINE channel access token rejected (401). Issue a new long-lived token and update "
                        "LINE_CHANNEL_ACCESS_TOKEN.")
        info = reply.json() if reply.ok and isinstance(reply.json(), dict) else {}
        self.bot = str(info.get("userId") or "") or None
        if self._server is None:
            # "": every interface
            self._server = await serve_on(self.listener, self._handle, self.host or "", self.port)
            log.info("LINE: webhook listening on %s:%s%s%s", self.host or "* (all interfaces, IPv4+IPv6)", self.port,
                     self.path, f" (public: {self.public})" if self.public else "")
        return Identity(self.bot or "line", str(info.get("displayName") or "") or None)

    async def listen(self, sink: Sink) -> None:
        self._sink = sink
        await self._closed.wait()

    async def close(self) -> None:
        self._closed.set()
        server, self._server = self._server, None
        if server is not None:
            server.close()
            with contextlib.suppress(Exception):
                await asyncio.wait_for(server.wait_closed(), 5.0)

    # --- the webhook --------------------------------------------------------------------------

    async def _handle(self, request: Request) -> Response | Stream:
        if request.method == "GET" and request.path == f"{self.path}/health":
            return Response.json(200, {"status": "ok", "platform": "line"})
        if request.method == "GET" and request.path.startswith(f"{MEDIA_PREFIX}/"):
            return await self._serve_media(request.path)
        if request.path != self.path:
            return Response(404)
        if request.method != "POST":
            return Response(405)
        if len(request.body) > MAX_BODY:
            return _text(413, "payload too large")
        if not signed(request.body, request.headers.get("x-line-signature", ""), self.secret):
            return _text(401, "invalid signature")
        try:
            payload = json.loads(request.body.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            return _text(400, "bad json")
        if self._sink is None:
            return Response(503)   # not listening yet: LINE delivers it again
        for event in (payload.get("events") or []) if isinstance(payload, dict) else []:
            if isinstance(event, dict):
                await self._event(event, self._sink)
        return _text(200, "ok")

    async def _event(self, event: dict[str, Any], sink: Sink) -> None:
        source = as_map(event.get("source"))
        if self.bot and source.get("userId") == self.bot:
            return
        if not self.gate.admits(source):
            log.info("LINE: rejecting unauthorized source %s", source)
            return
        kind = event.get("type")
        if kind == "postback":
            await self._tap(event)
        elif kind == "message" and (inbound := translate(event)) is not None:
            chat = inbound.chat.chat_id
            if chat and event.get("replyToken"):
                self._tokens[chat] = (str(event["replyToken"]), time.monotonic() + TOKEN_LIFE)
            self._turns[chat] = None
            await sink(inbound)
        elif kind in ("follow", "unfollow", "join", "leave"):
            log.info("LINE: lifecycle event %s from %s", kind, source)

    async def _tap(self, event: dict[str, Any]) -> None:
        """The "Get answer" button: its answer, or what became of it, on the tap's fresh token."""
        chat = chat_of(as_map(event.get("source"))).chat_id
        token = str(event.get("replyToken") or "")
        try:
            data = json.loads((event.get("postback") or {}).get("data", "") or "")
        except (TypeError, ValueError):
            return
        request = str(data.get("request_id") or "") if isinstance(data, dict) and data.get(
            "action") == "show_response" else ""
        if not token:
            return
        answer = self.answers.tapped(chat, request) if request else None
        if answer is None:
            expired = [bubble(self.texts["expired"])]
            await self._post("/v2/bot/message/reply", {"replyToken": token, "messages": expired})
            return
        if answer.state is State.READY:
            messages = [bubble(plain(answer.text))]
        else:
            messages = [bubble(self.texts["delivered" if answer.state is State.DELIVERED else "pending"])]
        reply = await self._post("/v2/bot/message/reply", {"replyToken": token, "messages": messages})
        if answer.state is not State.READY:
            return
        if not reply.ok and not (await self._post("/v2/bot/message/push", {"to": chat, "messages": messages})).ok:
            log.error("LINE: the held answer for %s could not be delivered", chat)
            return
        self.answers.delivered(chat, request)

    async def _post(self, path: str, body: dict[str, Any]) -> Reply:
        try:
            return await self.api.request("POST", path, json_body=body)
        except (NotSent, Lost) as error:
            return Reply(599, {}, str(error).encode())

    # --- out ------------------------------------------------------------------------------------

    def render(self, text: str) -> str:
        return plain(text)

    async def send(self, out: Outbound) -> SendResult:
        chat = out.target.chat.chat_id
        if out.file is not None:
            return await self._send_file(out)
        if not out.text.startswith(_INTERIM) and (held := self.answers.hold(chat, out.text)) is not None:
            return SendResult.ok(held)   # the button's tap delivers it
        text = plain(out.text)
        if not text:
            return SendResult.ok(None)
        return await self._deliver(chat, [bubble(text)])

    async def _deliver(self, chat: str, messages: list[dict[str, Any]]) -> SendResult:
        """The chat's fresh reply token when there is one (free), else a push."""
        token, until = self._tokens.pop(chat, ("", 0.0))
        if token and time.monotonic() < until:
            answer = await write(self.api.request("POST", "/v2/bot/message/reply",
                                                  json_body={"replyToken": token, "messages": messages}))
            if isinstance(answer, Reply) and answer.ok:
                return SendResult.ok(None)
            if isinstance(answer, SendResult) and answer.outcome is Outcome.UNKNOWN:
                return answer   # it may have landed: a push now could show it twice
            log.info("LINE: reply token rejected (%s); falling back to push",
                     answer.text[:200] if isinstance(answer, Reply) else answer.error)
        answer = await write(self.api.request("POST", "/v2/bot/message/push", json_body={"to": chat,
                                                                                         "messages": messages}))
        if isinstance(answer, SendResult):
            return answer
        if not answer.ok:
            log.error("LINE: push send failed: LINE push %s: %s", answer.status, answer.text[:200])
            return answer.refused(f"LINE push {answer.status}: {answer.text[:200]}")
        return SendResult.ok(None)

    async def typing(self, chat: ChatRef) -> None:
        if chat.chat_id.startswith("U"):
            with contextlib.suppress(NotSent, Lost):
                await self.api.request("POST", "/v2/bot/chat/loading/start", timeout=5.0,
                                       json_body={"chatId": chat.chat_id, "loadingSeconds": 60})
        await self._maybe_button(chat.chat_id)

    async def _maybe_button(self, chat: str) -> None:
        """Past the threshold, with the reply token still good and no button out: spend the token on
        a "Get answer" button and hold the answer for the tap."""
        if self.threshold <= 0 or chat not in self._turns:
            return
        started = self._turns[chat]
        if started is None:
            self._turns[chat] = time.monotonic()
            return
        if time.monotonic() - started < self.threshold or chat not in self._tokens or self.answers.has_button(chat):
            return
        token, until = self._tokens.pop(chat)
        self._turns.pop(chat, None)
        if time.monotonic() >= until:
            return
        request = self.answers.open(chat)
        reply = await self._post("/v2/bot/message/reply", {"replyToken": token, "messages": [
            _button(self.texts["pending"], self.texts["button"], request)]})
        if reply.ok:
            log.info("LINE: sent slow-LLM postback button for chat %s (rid=%s)", chat, request)
        else:
            log.warning("LINE: postback button send failed: %s %s", reply.status, reply.text[:200])
            self.answers.close(chat)

    # --- files ----------------------------------------------------------------------------------

    async def _send_file(self, out: Outbound) -> SendResult:
        assert out.file is not None
        kind, cap, too_big = _FILES[out.file.kind]
        path = Path(out.file.path)
        if not path.is_file():
            return SendResult.refused(f"{kind} file not found: {out.file.path}")
        if path.stat().st_size > cap:
            return SendResult.refused(too_big)
        if not self.public and (self.host is None or self.host in _WILDCARD):
            return SendResult.refused(_NEEDS_URL[kind])
        url = self._share(path)
        if kind == "image":
            if not url.lower().startswith("https://"):
                return SendResult.refused(f"LINE image URL must be HTTPS: {url}")
            messages: list[dict[str, Any]] = [{"type": "image", "originalContentUrl": url, "previewImageUrl": url}]
            if out.file.caption:
                messages.append(bubble(out.file.caption))
        elif kind == "audio":
            messages = [{"type": "audio", "originalContentUrl": url, "duration": 1000}]
        else:
            preview = Path(tempfile.gettempdir()) / f"hermes-line-preview-{secrets.token_hex(4)}.png"
            preview.write_bytes(_PREVIEW)
            messages = [{"type": "video", "originalContentUrl": url, "previewImageUrl": self._share(preview)}]
        return await self._deliver(out.target.chat.chat_id, messages)

    def _share(self, path: Path) -> str:
        now = time.monotonic()
        for token, (_, until) in list(self._media.items()):
            if now > until:
                del self._media[token]
        token = secrets.token_urlsafe(32)
        self._media[token] = (path.resolve(), now + MEDIA_LIFE)
        base = self.public or (f"https://{self.host}" if self.port == 443 else f"https://{self.host}:{self.port}")
        return f"{base}{MEDIA_PREFIX}/{token}/{urllib.parse.quote(path.name, safe='')}"

    async def _serve_media(self, path: str) -> Response | Stream:
        token = path[len(MEDIA_PREFIX) + 1:].split("/", 1)[0]
        found, until = self._media.get(token, (None, 0.0))
        if found is None:
            return _text(404, "not found")
        if time.monotonic() > until:
            self._media.pop(token, None)
            return _text(410, "gone")
        if not found.is_file():
            return _text(404, "not found")
        if not any(found.is_relative_to(root) for root in self.roots):
            log.warning("LINE: refusing to serve outside allowed roots: %s", found)
            return _text(403, "forbidden")
        kind = mimetypes.guess_type(str(found))[0] or "application/octet-stream"
        return Stream(200, (("Content-Type", kind),), _chunks(found))

    async def fetch(self, media: MediaRef, limit: int) -> bytes:
        return await self.data.download(f"/v2/bot/message/{urllib.parse.quote(media.ref, safe='')}/content", limit,
                                        timeout=30.0)

    async def draft(self, target: ReplyTarget, draft: str, text: str) -> SendResult:
        return SendResult.refused("LINE shows no drafts")

    async def edit(self, message_id: str, out: Outbound) -> SendResult:
        return SendResult.refused("LINE messages cannot be edited")

    async def delete(self, chat: ChatRef, message_id: str) -> bool:
        return False

    async def react(self, chat: ChatRef, message_id: str, emoji: str | None) -> None:
        return None

    async def resolve(self, out: Outbound) -> SendResult:
        return SendResult.refused("not supported")

    async def register(self, commands: Sequence[Command]) -> None:
        return None


async def _chunks(path: Path) -> AsyncGenerator[bytes]:
    with open(path, "rb") as handle:
        while chunk := await asyncio.to_thread(handle.read, 1 << 16):
            yield chunk


def _text(status: int, text: str) -> Response:
    return Response(status, text.encode(), (("Content-Type", "text/plain; charset=utf-8"),))


def _button(text: str, label: str, request: str) -> dict[str, Any]:
    """A buttons template: it stays tappable in the history (quick replies vanish). LINE caps the text
    at 160 characters, the alt text at 400 and the label at 20."""
    action = {"type": "postback", "label": label[:20], "displayText": label[:300],
              "data": json.dumps({"action": "show_response", "request_id": request})}
    return {"type": "template", "altText": text if len(text) <= 400 else text[:397] + "...",
            "template": {"type": "buttons", "text": text if len(text) <= 160 else text[:157] + "...",
                         "actions": [action]}}


def _setting(settings: PlatformSettings, env: str, key: str, default: str = "") -> str:
    found = settings.env(env)
    if found:
        return found
    value = settings.extra.get(key)
    return default if value is None or value == "" else str(value)


def _ids(settings: PlatformSettings, env: str, key: str) -> frozenset[str]:
    listed = settings.extra.get(key) or []
    return frozenset(x.strip() for x in (settings.env(env) or "").split(",") if x.strip()) | frozenset(
        str(x) for x in (listed if isinstance(listed, list) else []))


def create(settings: PlatformSettings, home: Home) -> LineAdapter:
    def credential(env: str, key: str) -> str:
        value = settings.env(env) or settings.extra.get(key)
        return value.strip() if isinstance(value, str) else ""   # never key the HMAC with "True"

    token, secret = credential("LINE_CHANNEL_ACCESS_TOKEN", "channel_access_token"), credential(
        "LINE_CHANNEL_SECRET", "channel_secret")
    if not token or not secret:
        raise Fatal("LINE_CHANNEL_ACCESS_TOKEN and LINE_CHANNEL_SECRET must be set")
    allow_all = settings.env("LINE_ALLOW_ALL_USERS")
    gate = Gate(allow_all=(allow_all.strip().lower() in ("1", "true", "yes", "on") if allow_all is not None
                           else bool(settings.extra.get("allow_all_users", False))),
                users=_ids(settings, "LINE_ALLOWED_USERS", "allowed_users"),
                groups=_ids(settings, "LINE_ALLOWED_GROUPS", "allowed_groups"),
                rooms=_ids(settings, "LINE_ALLOWED_ROOMS", "allowed_rooms"))
    try:
        port = int(_setting(settings, "LINE_PORT", "port", "8646"))
    except ValueError:
        port = 8646
    try:
        threshold = float(_setting(settings, "LINE_SLOW_RESPONSE_THRESHOLD", "slow_response_threshold", "45"))
    except ValueError:
        threshold = 45.0
    texts = {name: _setting(settings, env, key, TEXTS[name]) for name, env, key in (
        ("pending", "LINE_PENDING_TEXT", "pending_text"), ("button", "LINE_BUTTON_LABEL", "button_label"),
        ("delivered", "LINE_DELIVERED_TEXT", "delivered_text"), ("expired", "LINE_EXPIRED_TEXT", "expired_text"))}
    bearer = {"Authorization": f"Bearer {token}"}
    roots = tuple({Path(tempfile.gettempdir()).resolve(), Path("/tmp").resolve(), Path(home.path).resolve()})
    adapter = LineAdapter(
        Web(str(settings.extra.get("api_base_url") or "https://api.line.me"), headers=bearer, timeout=15.0),
        Web(str(settings.extra.get("data_base_url") or "https://api-data.line.me"), headers=bearer, timeout=30.0),
        secret, host=_setting(settings, "LINE_HOST", "host") or None, port=port,
        path=str(settings.extra.get("webhook_path") or "/line/webhook"),
        public=_setting(settings, "LINE_PUBLIC_URL", "public_url"), gate=gate,
        threshold=threshold, texts=texts, roots=roots)
    adapter.listener = settings.listener
    return adapter
