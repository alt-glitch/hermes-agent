"""iMessage through a BlueBubbles server (a Mac running BlueBubbles Server), with the standard library.

Configured by `BLUEBUBBLES_SERVER_URL` and `BLUEBUBBLES_PASSWORD` (Settings -> API in BlueBubbles
Server); the block's `server_url`/`password` when they are unset. Also read, the environment first:
`_WEBHOOK_HOST` (127.0.0.1), `_WEBHOOK_PORT` (8645), `_WEBHOOK_PATH` (`/bluebubbles-webhook`),
`_REQUIRE_MENTION` and `_MENTION_PATTERNS` (wake words for groups; iMessage has no bot mention), and
the block's `send_read_receipts` (true). Access (`BLUEBUBBLES_ALLOWED_USERS`, ...) is the gateway's.

Connect: `GET /api/v1/ping` and `/api/v1/server/info` (whether the Private API helper is there, which
typing, read receipts, replies to a message and new chats need), then the webhook server is bound
and its URL registered with the server (`/api/v1/webhook`, once: a registration left by an unclean
stop is reused) and unregistered at close. Every REST call carries the password as a query
parameter, which is also how BlueBubbles authenticates its posts to us (it cannot send headers).
In: each authenticated POST is parsed (`inbound`), handed to the sink, then answered `ok`. Out:
`POST /api/v1/message/text` to the chat's guid (an address is looked up in `/api/v1/chat/query`, or
with the Private API a new chat is opened), Markdown stripped (links keep their URL on the next
line, which iMessage links again), 4,000 characters per message; files by multipart upload, a voice
note as an iMessage audio message. A chat a message came from is marked read when the agent starts
on it (only admitted messages reach that point, so a stranger never sees "Read").
"""

import asyncio
import contextlib
import hmac
import logging
import os
import re
import time
import urllib.parse
import uuid
from collections import OrderedDict
from collections.abc import Sequence
from typing import TYPE_CHECKING, Any

from hermes.core.scalars import parse_bool
from hermes.core.secret import Secret
from hermes.gateway.listener.server import Request, Response, serve_on
from hermes.gateway.adapter import Bound, Command, Fatal, Listener, Sink
from hermes.gateway.listener.server import Request, Response, serve_on
from hermes.gateway.platforms.bluebubbles.inbound import Gate, parse, translate, wake_words
from hermes.gateway.platforms.http_client import Lost, NotSent, Reply, Web, write
from hermes.gateway.platforms.plain_text import strip_markdown
from hermes.gateway.types import (
    AdapterCaps,
    ChatRef,
    Identity,
    MediaKind,
    MediaRef,
    Outbound,
    PlatformMessageId,
    ReplyTarget,
    SendResult,
)

if TYPE_CHECKING:
    from hermes.core.home import Home
    from hermes.gateway.config import PlatformSettings

log = logging.getLogger("hermes.gateway.platforms.bluebubbles")

MAX_LEN = 4000
MAX_BODY = 1024 * 1024
CAPS = AdapterCaps(max_len=MAX_LEN, typing=True, typing_every=2.0,
                   files=frozenset({MediaKind.IMAGE, MediaKind.VOICE, MediaKind.AUDIO, MediaKind.VIDEO,
                                    MediaKind.DOCUMENT}))
_LOCAL = frozenset({"0.0.0.0", "127.0.0.1", "localhost", "::"})
_ADDRESS = re.compile(r"^\+\d+")
_GUIDS = 500


class BlueBubblesAdapter:
    listener: Listener | None = None   # set by `create` from the settings (run 3)
    caps = CAPS

    def __init__(self, web: Web, password: Secret, *, host: str, port: int, path: str, gate: Gate,
                 read_receipts: bool) -> None:
        self.web = web
        self.password = password
        self.host, self.port, self.path = host, port, path
        self.gate = gate
        self.read_receipts = read_receipts
        self.private = self.helper = False
        self._guids: OrderedDict[str, str] = OrderedDict()
        self._unread: set[str] = set()
        self._server: Bound | None = None
        self._sink: Sink | None = None
        self._closed = asyncio.Event()

    def _url(self, path: str) -> str:
        return f"{path}{'&' if '?' in path else '?'}password={urllib.parse.quote(self.password.reveal(), safe='')}"

    async def _api(self, method: str, path: str, **kwargs: Any) -> Reply:
        return await self.web.request(method, self._url(path), **kwargs)

    # --- connection ---------------------------------------------------------------------------

    async def connect(self) -> Identity:
        self._closed.clear()
        try:
            ping = await self._api("GET", "/api/v1/ping")
            info = await self._api("GET", "/api/v1/server/info") if ping.ok else ping
        except (NotSent, Lost) as error:
            raise ConnectionError(f"cannot reach server at {self.web.base}: {error}") from None
        if info.status == 401:
            raise Fatal(f"BlueBubbles server at {self.web.base} rejected the password (401). Check "
                        "BLUEBUBBLES_PASSWORD.")
        if not info.ok:
            raise ConnectionError(f"cannot reach server at {self.web.base}: HTTP {info.status}")
        data = (info.json() or {}).get("data") if isinstance(info.json(), dict) else None
        server = data if isinstance(data, dict) else {}
        self.private, self.helper = bool(server.get("private_api")), bool(server.get("helper_connected"))
        log.info("[bluebubbles] connected to %s (private_api=%s, helper=%s)", self.web.base, self.private, self.helper)
        if self._server is None:
            self._server = await serve_on(self.listener, self._handle, self.host, self.port)
            log.info("[bluebubbles] webhook listening on http://%s:%s%s", self.host, self.port, self.path)
        await self._register()
        return Identity(self.web.base, str(server.get("detected_icloud") or "") or None)

    @property
    def webhook(self) -> str:
        host = "localhost" if self.host in _LOCAL else self.host
        return f"http://{host}:{self.port}{self.path}?password={urllib.parse.quote(self.password.reveal(), safe='')}"

    async def _registered(self) -> list[dict[str, Any]]:
        with contextlib.suppress(NotSent, Lost):
            data = (await self._api("GET", "/api/v1/webhook")).json()
            hooks = data.get("data") if isinstance(data, dict) else None
            if isinstance(hooks, list):
                return [h for h in hooks if isinstance(h, dict) and h.get("url") == self.webhook]
        return []

    async def _register(self) -> None:
        """The server posts only to webhooks registered through its API; one left by an unclean stop
        is reused, never doubled."""
        shown = self.webhook.split("?")[0] + "?password=***"
        if await self._registered():
            log.info("[bluebubbles] webhook already registered: %s", shown)
            return
        try:
            reply = await self._api("POST", "/api/v1/webhook", json_body={
                "url": self.webhook, "events": ["new-message", "updated-message"]})
        except (NotSent, Lost) as error:
            log.warning("[bluebubbles] failed to register webhook with server: %s", error)
            return
        status = (reply.json() or {}).get("status", reply.status) if isinstance(reply.json(), dict) else reply.status
        if isinstance(status, int) and 200 <= status < 300:
            log.info("[bluebubbles] webhook registered with server: %s", shown)
        else:
            log.warning("[bluebubbles] webhook registration returned status %s", status)

    async def listen(self, sink: Sink) -> None:
        self._sink = sink
        await self._closed.wait()

    async def close(self) -> None:
        self._closed.set()
        for hook in await self._registered():
            if hook.get("id") is not None:
                with contextlib.suppress(NotSent, Lost):
                    await self._api("DELETE", f"/api/v1/webhook/{hook['id']}")
        server, self._server = self._server, None
        if server is not None:
            server.close()
            with contextlib.suppress(Exception):
                await asyncio.wait_for(server.wait_closed(), 5.0)

    # --- the webhook --------------------------------------------------------------------------

    async def _handle(self, request: Request) -> Response:
        if request.method == "GET" and request.path == "/health":
            return Response(200, b"ok")
        if request.path != self.path:
            return Response(404)
        if request.method != "POST":
            return Response(405)
        token = (request.query.get("password") or request.query.get("guid") or request.headers.get("x-password")
                 or request.headers.get("x-guid") or request.headers.get("x-bluebubbles-guid") or "")
        if not self.password or not hmac.compare_digest(token.encode(), self.password.reveal().encode()):
            return Response.json(401, {"error": "unauthorized"})
        if len(request.body) > MAX_BODY:
            return Response(413)
        try:
            taken = translate(parse(request.body), self.gate)
        except ValueError as error:
            log.error("[bluebubbles] webhook parse error: %s", error)
            return Response.json(400, {"error": "invalid payload"})
        if taken.error:
            return Response.json(taken.status, {"error": taken.error})
        if taken.inbound is not None:
            if self._sink is None:
                return Response(503)   # not listening yet: nothing was taken
            self._unread.add(taken.inbound.chat.chat_id)
            await self._sink(taken.inbound)
        return _ok()

    # --- out ------------------------------------------------------------------------------------

    def render(self, text: str) -> str:
        return strip_markdown(text, keep_link_targets=True)

    async def _guid(self, target: str) -> str | None:
        """An address as the guid of its own chat (never a group it is in: a DM reply must not land
        in a group); a guid as it is."""
        target = target.strip()
        if not target or ";" in target:
            return target or None
        if target in self._guids:
            self._guids.move_to_end(target)
            return self._guids[target]
        with contextlib.suppress(NotSent, Lost):
            reply = await self._api("POST", "/api/v1/chat/query", json_body={"limit": 100, "offset": 0})
            data = reply.json() if reply.ok else None
            for chat in (data.get("data") or []) if isinstance(data, dict) else []:
                if not isinstance(chat, dict) or (chat.get("chatIdentifier") or chat.get("identifier")) != target:
                    continue
                if guid := chat.get("guid") or chat.get("chatGuid"):
                    self._guids[target] = str(guid)
                    while len(self._guids) > _GUIDS:
                        self._guids.popitem(last=False)
                    return str(guid)
        return None

    async def send(self, out: Outbound) -> SendResult:
        if out.file is not None:
            return await self._send_file(out)
        text = strip_markdown(out.text, keep_link_targets=True)
        if not text:
            return SendResult.refused("BlueBubbles send requires text")
        return await self._text(out.target, text)

    async def _text(self, target: ReplyTarget, text: str) -> SendResult:
        chat_id = target.chat.chat_id
        guid = await self._guid(chat_id)
        if not guid:
            if self.private and ("@" in chat_id or _ADDRESS.match(chat_id)):   # an address: a new chat
                return _result(await write(self._api("POST", "/api/v1/chat/new", json_body={
                    "addresses": [chat_id], "message": text, "tempGuid": _temp()})))
            return SendResult.refused(f"BlueBubbles chat not found for target: {chat_id}")
        payload: dict[str, Any] = {"chatGuid": guid, "tempGuid": _temp(), "message": text}
        if target.reply_to and self.private and self.helper:
            payload |= {"method": "private-api", "selectedMessageGuid": target.reply_to, "partIndex": 0}
        return _result(await write(self._api("POST", "/api/v1/message/text", json_body=payload)))

    async def _send_file(self, out: Outbound) -> SendResult:
        assert out.file is not None
        guid = await self._guid(out.target.chat.chat_id)
        if not guid:
            return SendResult.refused(f"Chat not found: {out.target.chat.chat_id}")
        name = os.path.basename(out.file.path)
        try:
            data = await asyncio.to_thread(_read, out.file.path)
        except OSError:
            return SendResult.refused(f"File not found: {out.file.path}")
        form = {"chatGuid": guid, "name": name, "tempGuid": uuid.uuid4().hex}
        if out.file.kind is MediaKind.VOICE:
            form["isAudioMessage"] = "true"
        answer = await write(self._api("POST", "/api/v1/message/attachment", form=form, timeout=120.0,
                                       files={"attachment": (name, data, "application/octet-stream")}))
        result = _result(answer, require_status=True)
        if out.file.caption:   # iMessage has no caption: it follows as its own message, as on `main`
            caption = strip_markdown(out.file.caption, keep_link_targets=True)
            if caption:
                await self._text(out.target, caption)
        return result

    async def _chat_call(self, chat: ChatRef, action: str, method: str) -> None:
        """A Private API chat action (typing, read): only with the helper connected."""
        if not (self.private and self.helper):
            return
        with contextlib.suppress(NotSent, Lost):
            if guid := await self._guid(chat.chat_id):
                await self._api(method, f"/api/v1/chat/{urllib.parse.quote(guid, safe='')}/{action}", timeout=5.0)

    async def typing(self, chat: ChatRef) -> None:
        if self.read_receipts and chat.chat_id in self._unread:
            self._unread.discard(chat.chat_id)
            await self._chat_call(chat, "read", "POST")
        await self._chat_call(chat, "typing", "POST")

    async def fetch(self, media: MediaRef, limit: int) -> bytes:
        path = f"/api/v1/attachment/{urllib.parse.quote(media.ref, safe='')}/download"
        return await self.web.download(self._url(path), limit)

    async def draft(self, target: ReplyTarget, draft: str, text: str) -> SendResult:
        return SendResult.refused("iMessage shows no drafts")

    async def edit(self, message_id: PlatformMessageId, out: Outbound) -> SendResult:
        return SendResult.refused("BlueBubbles messages are not edited here")

    async def delete(self, chat: ChatRef, message_id: PlatformMessageId) -> bool:
        return False

    async def react(self, chat: ChatRef, message_id: PlatformMessageId, emoji: str | None) -> None:
        return None

    async def resolve(self, out: Outbound) -> SendResult:
        return SendResult.refused("not supported")

    async def register(self, commands: Sequence[Command]) -> None:
        return None


def _ok() -> Response:
    return Response(200, b"ok", (("Content-Type", "text/plain; charset=utf-8"),))


def _temp() -> str:
    return f"temp-{time.time()}"


def _read(path: str) -> bytes:
    with open(path, "rb") as handle:
        return handle.read()


def _result(answer: Reply | SendResult, *, require_status: bool = False) -> SendResult:
    if isinstance(answer, SendResult):
        return answer
    body = answer.json() if isinstance(answer.json(), dict) else {}
    if not answer.ok:
        return answer.refused(f"HTTP {answer.status}: {str(body.get('message') or answer.text)[:300]}")
    if require_status and body.get("status") != 200:
        return SendResult.refused(str(body.get("message") or "Attachment upload failed"))
    data = body["data"] if isinstance(body.get("data"), dict) else {}
    found = data.get("guid") or data.get("messageGuid")
    return SendResult.ok(str(found) if found else None)


def _setting(settings: PlatformSettings, key: str, env: str, default: str = "") -> str:
    found = settings.env(env)
    if found is not None and found.strip():
        return found.strip()
    value = settings.extra.get(key)
    return default if value is None or not str(value).strip() else str(value).strip()


def create(settings: PlatformSettings, home: Home) -> BlueBubblesAdapter:
    url = _setting(settings, "server_url", "BLUEBUBBLES_SERVER_URL")
    if url and not re.match(r"^https?://", url, re.IGNORECASE):
        url = f"http://{url}"
    password = settings.secret("BLUEBUBBLES_PASSWORD", "password")
    if not url or not password:
        raise Fatal("[bluebubbles] BLUEBUBBLES_SERVER_URL and BLUEBUBBLES_PASSWORD are required")
    try:
        port = int(_setting(settings, "webhook_port", "BLUEBUBBLES_WEBHOOK_PORT", "8645"), 10)
    except ValueError:
        port = 8645
    path = _setting(settings, "webhook_path", "BLUEBUBBLES_WEBHOOK_PATH", "/bluebubbles-webhook")
    mention = settings.env("BLUEBUBBLES_REQUIRE_MENTION")
    if mention is None:
        mention = str(settings.extra.get("require_mention") or "")
    raw = (settings.extra["mention_patterns"] if "mention_patterns" in settings.extra
           else settings.env("BLUEBUBBLES_MENTION_PATTERNS"))
    gate = Gate(require_mention=parse_bool(mention, default=False), patterns=wake_words(raw))
    adapter = BlueBubblesAdapter(
        Web(url.rstrip("/"), timeout=30.0), password, host=_setting(settings, "webhook_host",
                                                                     "BLUEBUBBLES_WEBHOOK_HOST", "127.0.0.1"),
        port=port, path=path if path.startswith("/") else f"/{path}", gate=gate,
        read_receipts=parse_bool(settings.extra.get("send_read_receipts", settings.env(
            "BLUEBUBBLES_SEND_READ_RECEIPTS")), default=True))
    adapter.listener = settings.listener
    return adapter
