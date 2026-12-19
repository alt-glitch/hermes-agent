"""WhatsApp through the Baileys bridge: a local Node process holds the WhatsApp Web session.

Configured by `WHATSAPP_ENABLED=true` (`false` keeps it off) once the account is paired
(`hermes whatsapp` writes `creds.json` into the session dir). Read from the platform's block or the
profile's environment, as `main` read them: `WHATSAPP_MODE` (`self-chat`, the default: you message
yourself; `bot`: a number of its own), `dm_policy`/`WHATSAPP_DM_POLICY` and
`group_policy`/`WHATSAPP_GROUP_POLICY` (`pairing` by default, which admits no group), `allow_from`/
`WHATSAPP_ALLOWED_USERS`, `group_allow_from`/`WHATSAPP_GROUP_ALLOWED_USERS` (group JIDs),
`require_mention`, `mention_patterns`, `free_response_chats`, `reply_prefix`/`WHATSAPP_REPLY_PREFIX`,
`send_read_receipts`, `web_version`, `bridge_port` (3000, or the profile's
`platforms/whatsapp/bridge_port`), `bridge_script`, `session_path`, `text_batch_delay_seconds`.

The bridge (`scripts/whatsapp-bridge/bridge.js`, carried over from `main` unchanged with its pinned
Baileys, so the paired session keeps opening) is started with `node bridge.js --port P --session DIR
--mode M` and spoken to over `http://127.0.0.1:P` with the session's bearer token (`bridge`).
In: `GET /messages` once a second; each message becomes an `Inbound` (`inbound`), and a read receipt
follows when `send_read_receipts` is on. Out: `POST /send`, `/edit`, `/send-media`, `/typing`.
Markdown is rendered as WhatsApp markup (`markup`). The bridge prefixes replies in self-chat mode
and splits at 4096 UTF-16 units, so a part's budget is 4096 less the prefix (at least 1024).
"""

import asyncio
import contextlib
import logging
import os
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Any

from hermes.core.text import utf16_len
from hermes.gateway.adapter import Command, Sink
from hermes.gateway.platforms.http_client import Reply, Web, write
from hermes.gateway.platforms.whatsapp import identities
from hermes.gateway.platforms.whatsapp.bridge import Bridge, Down
from hermes.gateway.platforms.whatsapp.inbound import Gate, Where, translate
from hermes.gateway.platforms.whatsapp.markup import render
from hermes.gateway.platforms.whatsapp.settings import setup
from hermes.gateway.types import (
    AdapterCaps,
    ChatRef,
    Identity,
    ImageLinks,
    Length,
    MediaKind,
    MediaRef,
    Outbound,
    PlatformMessageId,
    ReplyTarget,
    SendResult,
    Settle,
    Wait,
)

if TYPE_CHECKING:
    from hermes.core.home import Home
    from hermes.gateway.config import PlatformSettings

__all__ = ["WhatsAppAdapter", "bridge", "create", "settings"]

log = logging.getLogger("hermes.gateway.platforms.whatsapp")

LIMIT = 4096
RETRY = Wait(2.0)   # the bridge names no wait; `main` backed off 2 s before resending
_MEDIA_TYPE = {MediaKind.IMAGE: "image", MediaKind.STICKER: "image", MediaKind.VIDEO: "video",
               MediaKind.VOICE: "audio"}


class WhatsAppAdapter:
    def __init__(self, bridge: Bridge, gate: Gate, where: Where, *, prefix: str, receipts: bool,
                 settle: Settle | None) -> None:
        self.bridge = bridge
        self.gate = gate
        self.where = where
        self.receipts = receipts
        self.caps = AdapterCaps(max_len=max(1024, LIMIT - utf16_len(prefix)), length=Length.UTF16, edit=True,
                                typing=True, settle=settle, inline_text_files=True,
                                files=frozenset({MediaKind.IMAGE, MediaKind.VIDEO, MediaKind.VOICE,
                                                 MediaKind.AUDIO, MediaKind.DOCUMENT}), image_links=ImageLinks.FILE)
        self._closed = asyncio.Event()
        self._tasks: set[asyncio.Task[None]] = set()
        self._desync: str | None = None

    async def connect(self) -> Identity:
        self._closed.clear()
        await self.bridge.start()
        layout = self.bridge.layout
        return Identity(str(layout.session), f"the WhatsApp bridge on port {layout.port}")

    async def listen(self, sink: Sink) -> None:
        while not self._closed.is_set():
            try:
                if (code := self.bridge.exited()) is not None:
                    raise Down(f"WhatsApp bridge process exited unexpectedly (code {code}).")
                reply = await self.bridge.call("GET", "/messages", timeout=30.0)
                if not reply.ok:
                    raise Down(f"the bridge answered /messages with HTTP {reply.status}")
            except Exception:
                if self._closed.is_set():
                    return
                raise
            batch = reply.json()
            for item in batch if isinstance(batch, list) else ():
                if isinstance(item, dict):
                    await self._take(item, sink)
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self._closed.wait(), 1.0)

    async def _take(self, item: dict[str, Any], sink: Sink) -> None:
        kind = item.get("event")
        if kind == "session_health":
            self._health(item)
        elif kind == "delivery_status":
            log.info("WhatsApp delivery status: message=%s chat=%s status=%s%s at=%s%s", item.get("messageId"),
                     item.get("chatId"), item.get("status"),
                     f" recipient={item['recipientId']}" if item.get("recipientId") else "", item.get("timestamp"),
                     f" error={item['error']}" if item.get("error") else "")
        elif kind is None:
            inbound = translate(item, self.gate, self.where)
            if inbound is None:
                return
            await sink(inbound)
            key = item.get("readReceiptKey")
            if self.receipts and isinstance(key, dict):
                task = asyncio.create_task(self._read(key))
                self._tasks.add(task)
                task.add_done_callback(self._tasks.discard)

    def _health(self, item: Mapping[str, Any]) -> None:
        """The bridge says, with every poll, whether it can still decrypt what arrives (an open socket on a
        session out of sync hears nothing)."""
        if item.get("state") == "ok":
            if self._desync is not None:
                log.info("WhatsApp bridge decrypts incoming messages again.")
            self._desync = None
        elif item.get("state") == "failing":
            message = (f"WhatsApp is connected but cannot decrypt incoming messages ({item.get('failedMessages')} "
                       f"failed, last: {item.get('lastError') or 'unknown'}); the paired session is out of sync. "
                       "Re-pair from the dashboard or run `hermes whatsapp`.")
            if message != self._desync:
                log.error("%s", message)
            self._desync = message

    async def _read(self, key: dict[str, Any]) -> None:
        try:
            reply = await self.bridge.call("POST", "/read", {"key": key}, timeout=5.0)
            if not reply.ok:
                log.warning("WhatsApp read receipt failed with HTTP %s", reply.status)
        except Exception as error:
            log.warning("WhatsApp read receipt failed: %s", error)

    # --- out ---------------------------------------------------------------------------------

    def render(self, text: str) -> str:
        return render(text)

    async def send(self, out: Outbound) -> SendResult:
        if out.file is not None:
            return await self._send_file(out)
        text = render(out.text)
        if not text.strip():
            return SendResult.ok(None)
        body: dict[str, Any] = {"chatId": address(out.target.chat), "message": text}
        if out.target.reply_to:
            body["replyTo"] = out.target.reply_to
        return _result(await write(self.bridge.call("POST", "/send", body, timeout=30.0)))

    async def _send_file(self, out: Outbound) -> SendResult:
        """`/send-media`: a voice note as `audio` (the bridge makes it a voice bubble); other audio and
        any document as a named document, as `main` sent them."""
        assert out.file is not None
        path = out.file.path
        if not await asyncio.to_thread(os.path.exists, path):
            return SendResult.refused(f"File not found: {path}")
        kind = _MEDIA_TYPE.get(out.file.kind, "document")
        body: dict[str, Any] = {"chatId": address(out.target.chat), "filePath": path, "mediaType": kind}
        if out.file.caption:
            body["caption"] = out.file.caption
        if kind == "document":
            body["fileName"] = os.path.basename(path)
        return _result(await write(self.bridge.call("POST", "/send-media", body, timeout=120.0)))

    async def draft(self, target: ReplyTarget, draft: str, text: str) -> SendResult:
        return SendResult.refused("WhatsApp shows no drafts")

    async def edit(self, message_id: PlatformMessageId, out: Outbound) -> SendResult:
        text = render(out.text)
        if not text.strip():
            return SendResult.ok(message_id)
        body = {"chatId": address(out.target.chat), "messageId": message_id, "message": text}
        result = _result(await write(self.bridge.call("POST", "/edit", body, timeout=15.0)))
        return SendResult.ok(message_id) if result.outcome.value == "ok" else result

    async def delete(self, chat: ChatRef, message_id: PlatformMessageId) -> bool:
        return False

    async def typing(self, chat: ChatRef) -> None:
        with contextlib.suppress(Exception):
            await self.bridge.call("POST", "/typing", {"chatId": address(chat)}, timeout=5.0)

    async def react(self, chat: ChatRef, message_id: PlatformMessageId, emoji: str | None) -> None:
        return None

    async def fetch(self, media: MediaRef, limit: int) -> bytes:
        """A file the bridge already downloaded into the cache dirs (or, from an old bridge, a URL)."""
        if media.ref.startswith(("http://", "https://")):
            async with Web() as web:
                return await web.download(media.ref, limit)
        path = Path(media.ref)
        if not self.where.holds(path):
            raise ValueError(f"{media.ref} is outside the media cache")
        return await asyncio.to_thread(_read_file, path, limit)

    async def resolve(self, out: Outbound) -> SendResult:
        return SendResult.refused("the bridge cannot look a message up by key")

    async def register(self, commands: Sequence[Command]) -> None:
        return None

    async def close(self) -> None:
        self._closed.set()
        await self.bridge.stop()


def address(chat: ChatRef) -> str:
    """The JID to write to: a group's or a given JID as is, a DM's number in its own namespace."""
    if "@" in chat.chat_id:
        return identities.jid(chat.chat_id)
    return f"{chat.chat_id}@lid" if chat.scope_id == "lid" else identities.jid(chat.chat_id)


def _read_file(path: Path, limit: int) -> bytes:
    with path.open("rb") as handle:
        data = handle.read(limit + 1)
    if len(data) > limit:
        raise ValueError(f"the file is larger than {limit} bytes")
    return data


def _result(answer: Reply | SendResult) -> SendResult:
    """The bridge's answer as the fate of one write: 200 carries `messageId`; 503 (not connected to
    WhatsApp yet) and a rate limit are worth a retry; a send that timed out inside the bridge may have
    gone out."""
    if isinstance(answer, SendResult):
        return answer
    data = answer.json()
    if answer.ok:
        message_id = data.get("messageId") if isinstance(data, dict) else None
        return SendResult.ok(str(message_id) if message_id else None)
    error = str((data.get("error") if isinstance(data, dict) else None) or answer.text[:300] or answer.status)
    lowered = error.lower()
    if answer.status in (429, 503) or "rate-overlimit" in lowered:
        return SendResult.refused(error, retry_after=RETRY)
    if "timed out" in lowered:
        return SendResult.unknown(error)
    return SendResult.refused(error)


def create(settings: PlatformSettings, home: Home) -> WhatsAppAdapter:
    found = setup(settings, home)
    return WhatsAppAdapter(Bridge(found.layout), found.gate, found.where, prefix=found.prefix,
                           receipts=found.receipts, settle=found.settle)
