"""ntfy: a topic's message stream in, a publish to a topic out, with the standard library.

Configured by `NTFY_TOPIC` (or `topic` in the platform's block, which wins over the environment),
with `server`/`NTFY_SERVER_URL` (https://ntfy.sh), `publish_topic`/`NTFY_PUBLISH_TOPIC` (the topic
replies go to; the subscribed one by default), `token`/`NTFY_TOKEN` (`user:pass` is Basic auth,
anything else a Bearer token), `markdown`/`NTFY_MARKDOWN` and `NTFY_HOME_CHANNEL`.

ntfy has no authenticated users: the topic is the one trusted channel, so it is both the chat and the
sender (`NTFY_ALLOWED_USERS` names topics). In: `GET <server>/<topic>/json?poll=false`, one JSON
event per line; each `message` event with text becomes a message whose id is ntfy's event id;
events we published (tagged `hermes-agent`) are skipped. A 401 or 404 on the stream is final. Out:
`POST <server>/<publish topic>` with the text as the body, tagged `hermes-agent`, `X-Markdown`
when markdown is on; 4,096 characters per message.
"""
from __future__ import annotations

import asyncio
import base64
import json
import logging
import time
from collections.abc import Sequence
from typing import TYPE_CHECKING, Any

from hermes.core.scalars import parse_bool
from hermes.core.secret import Secret
from hermes.gateway.adapter import Command, Fatal, Sink
from hermes.gateway.platforms._web import Lost, Reply, Web, write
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

log = logging.getLogger("hermes.gateway.platforms.ntfy")

CAPS = AdapterCaps(max_len=4096)
ECHO_TAG = "hermes-agent"
STALL_SECONDS = 90   # ntfy sends a keepalive every 55 s


class NtfyAdapter:
    caps = CAPS

    def __init__(self, web: Web, topic: str, publish_topic: str, *, markdown: bool) -> None:
        self.web = web
        self.topic = topic
        self.publish_topic = publish_topic
        self.markdown = markdown
        self._closed = asyncio.Event()

    async def connect(self) -> Identity:
        self._closed.clear()
        return Identity(self.topic, self.topic)

    async def listen(self, sink: Sink) -> None:
        reading = asyncio.ensure_future(self._read(sink))
        closed = asyncio.ensure_future(self._closed.wait())
        done, _ = await asyncio.wait({reading, closed}, return_when=asyncio.FIRST_COMPLETED)
        if closed in done:
            reading.cancel()
            return
        closed.cancel()
        reading.result()
        raise ConnectionError("the ntfy stream ended")

    async def _read(self, sink: Sink) -> None:
        try:
            async for line in self.web.lines("GET", f"/{self.topic}/json?poll=false", timeout=STALL_SECONDS):
                inbound = self._inbound(line)
                if inbound is not None:
                    await sink(inbound)
        except Lost as error:
            text = str(error)
            if text.startswith("HTTP 401"):
                raise Fatal("ntfy server rejected auth (401). Check NTFY_TOKEN.") from None
            if text.startswith("HTTP 404"):
                raise Fatal(f"ntfy topic '{self.topic}' returned 404. Check NTFY_TOPIC.") from None
            raise

    def _inbound(self, line: str) -> Inbound | None:
        try:
            event: Any = json.loads(line) if line.strip() else None
        except ValueError:
            return None
        if not isinstance(event, dict) or event.get("event") != "message" or not event.get("id"):
            return None
        if ECHO_TAG in (event.get("tags") or []):
            return None
        text = str(event.get("message") or "").strip()
        if not text:
            return None
        topic = str(event.get("topic") or self.topic)
        at = event.get("time")
        return Inbound(chat=ChatRef("ntfy", ids.chat_id(topic), ChatType.DM, name=topic),
                       sender=Sender(ids.user_id(topic), topic), message_id=ids.platform_message_id(str(event["id"])),
                       text=text,
                       at=float(at) if isinstance(at, int | float) else time.time())

    # --- out ---------------------------------------------------------------------------------

    def render(self, text: str) -> str:
        return text

    async def send(self, out: Outbound) -> SendResult:
        if out.file is not None:
            return SendResult.refused("ntfy carries text only")
        headers = {"Content-Type": "text/plain; charset=utf-8", "X-Tags": ECHO_TAG}
        if self.markdown:
            headers["X-Markdown"] = "true"
        answer = await write(self.web.request("POST", f"/{self.publish_topic}", body=out.text.encode(),
                                              headers=headers, timeout=15.0))
        if not isinstance(answer, Reply):
            return answer
        if answer.status >= 300:
            log.warning("ntfy: send failed HTTP %d: %s", answer.status, answer.text[:200])
            return answer.refused()
        found = answer.json()
        return SendResult.ok(str(found.get("id")) if isinstance(found, dict) and found.get("id") else None)

    async def draft(self, target: ReplyTarget, draft: str, text: str) -> SendResult:
        return SendResult.refused("ntfy has no drafts")

    async def edit(self, message_id: PlatformMessageId, out: Outbound) -> SendResult:
        return SendResult.refused("an ntfy message cannot be edited")

    async def delete(self, chat: ChatRef, message_id: PlatformMessageId) -> bool:
        return False

    async def typing(self, chat: ChatRef) -> None:
        return None

    async def react(self, chat: ChatRef, message_id: PlatformMessageId, emoji: str | None) -> None:
        return None

    async def fetch(self, media: MediaRef, limit: int) -> bytes:
        raise LookupError("ntfy messages carry no files here")

    async def resolve(self, out: Outbound) -> SendResult:
        return SendResult.refused("not supported")

    async def register(self, commands: Sequence[Command]) -> None:
        return None

    async def close(self) -> None:
        self._closed.set()


def _auth(secret: Secret | None) -> dict[str, str]:
    if not secret:
        return {}
    token = secret.reveal()
    if ":" in token:
        return {"Authorization": "Basic " + base64.b64encode(token.encode()).decode()}
    return {"Authorization": f"Bearer {token}"}


def create(settings: PlatformSettings, home: Home) -> NtfyAdapter:
    extra = settings.extra

    def setting(key: str, env: str, default: str = "") -> str:
        return str(extra.get(key) or settings.env(env) or default).strip()

    topic = setting("topic", "NTFY_TOPIC")
    if not topic:
        raise Fatal("NTFY_TOPIC not configured")
    markdown = parse_bool(extra.get("markdown"), default=False) or (
        (settings.env("NTFY_MARKDOWN") or "").strip().lower() in ("1", "true", "yes"))
    server = setting("server", "NTFY_SERVER_URL", "https://ntfy.sh").rstrip("/")
    proxy = settings.env("HTTPS_PROXY" if server.startswith("https:") else "HTTP_PROXY")
    web = Web(server, headers=_auth(settings.secret(None, "token") or settings.secret("NTFY_TOKEN")), proxy=proxy)
    return NtfyAdapter(web, topic, setting("publish_topic", "NTFY_PUBLISH_TOPIC") or topic, markdown=markdown)
