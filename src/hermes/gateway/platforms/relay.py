"""One authenticated connector WebSocket for the launch profile's shared text bots.

The connector owns platform credentials, address gates and access grants. The gateway
owns the chat ledger. A buffered event is acknowledged only after admission. Every
outbound carries its own platform and bot id, even on a one-bot installation.
"""

import asyncio
import hashlib
import json
import mimetypes
import secrets
import time
import zlib
from collections.abc import AsyncIterator, Callable, Mapping, Sequence
from pathlib import Path
from typing import TYPE_CHECKING

import httpx
from websockets.asyncio.client import ClientConnection, connect
from websockets.exceptions import ConnectionClosed, InvalidStatus, WebSocketException

from hermes.core.home import ProfileId
from hermes.gateway.adapter import Command, Fatal, Sink
from hermes.gateway.relay_chat import RelayChat, Unserved
from hermes.gateway.types import (
    AdapterCaps,
    ChatRef,
    ChatType,
    Identity,
    Inbound,
    Length,
    MediaKind,
    MediaRef,
    Outbound,
    Outcome,
    OutFile,
    PlatformMessageId,
    ReplyTarget,
    Sender,
    SendResult,
    ids,
)
from hermes.rpc.server import Fail

if TYPE_CHECKING:
    from hermes.gateway.relay_links import RelayLinks

type Frame = Mapping[str, object]
_LIMIT = 1024 * 1024
# A connector whose descriptor has no `supported_ops` predates it and takes these (main's relay contract §2);
# any other op is used only where a descriptor advertises it.
LEGACY_OPS = frozenset({"send", "edit", "typing", "follow_up"})
DEFAULT_LIMIT = 4096   # a descriptor's `max_message_length` of 0 or garbage (main's descriptor.from_json)
MEDIA_LIMIT = 25 * 1024 * 1024   # the connector refuses a larger upload (contract: mediaStore MEDIA_MAX_BYTES)
REACTED = 1024   # messages whose reaction is remembered (to remove it when it changes)
FILES = frozenset({MediaKind.IMAGE, MediaKind.VOICE, MediaKind.AUDIO, MediaKind.VIDEO, MediaKind.DOCUMENT})


class _Upgrade(connect):
    """A redirect must never carry the gateway's bearer to another endpoint."""

    def process_redirect(self, exc: Exception) -> Exception:
        return exc


async def _frames(socket: ClientConnection) -> AsyncIterator[Frame]:
    partial = ""
    async for data in socket:
        if not isinstance(data, str) or len(partial) + len(data) > _LIMIT:
            raise ValueError("Invalid connector frame")
        *lines, partial = (partial + data).split("\n")
        for line in lines:
            if line.strip():
                frame = json.loads(line)
                if not isinstance(frame, dict):
                    raise ValueError("Invalid connector frame")
                yield frame


async def _send(socket: ClientConnection, frame: Frame) -> None:
    await socket.send(json.dumps(frame) + "\n")


def _text(value: object) -> str | None:
    return value if isinstance(value, str) and value else None


def _inbound(frame: Frame, relay: Relay, commands: frozenset[str]) -> Inbound | None:
    identities = relay.links.identities
    event = frame.get("event")
    if not isinstance(event, Mapping) or event.get("prompt_response"):
        return None
    source = event.get("source")
    if not isinstance(source, Mapping):
        return None
    stamp = source.get("profile")
    if stamp not in (None, ""):
        if not isinstance(stamp, str) or ProfileId.entry(stamp) is None:
            return None
        if stamp != relay.profile and not relay.multiplex:
            return None
    name = _text(source.get("platform"))
    if (not name or name not in identities or frame.get("platform", name) != name
            or frame.get("botId", identities[name]) != identities[name]):
        return None
    text = _text(event.get("text"))
    if not text or source.get("is_bot") or event.get("is_bot"):
        return None
    if name == "slack" and text.split(maxsplit=1)[:1] == ["/hermes"]:
        payload = text.strip()[len("/hermes"):].strip()
        word, _, rest = payload.partition(" ")
        text = (f"/{word} {rest}".strip() if word in commands else payload) or "/help"
    try:
        sender = ids.user_id(source.get("user_id"))
        message = ids.platform_message_id(event.get("message_id") or source.get("message_id"))
        chat_id = ids.chat_id(source.get("chat_id"))
        if not sender or not message or not chat_id or sender == identities[name]:
            return None
        thread, reply = source.get("thread_id"), event.get("reply_to_message_id")
        chat = RelayChat(name, chat_id, ChatType(source.get("chat_type") or "dm"),
                         relay_user=sender, relay_profile=_text(stamp), relay_owner=relay.profile,
                         relay_binding=relay.binding(name),
                         thread_id=ids.thread_id(thread) if thread else None,
                         scope_id=_text(source.get("scope_id")), name=_text(source.get("chat_name")))
        user = Sender(sender, _text(source.get("user_display_name")) or _text(source.get("user_name")))
        reply_id = ids.platform_message_id(reply) if reply else None
        return Inbound(chat, user, message, text, time.time(), reply_to=reply_id)
    except (TypeError, ValueError):
        return None


class Relay:
    """The supervisor owns reconnects. Each connection gets a fresh bearer, reader and descriptor set."""

    def __init__(self, links: RelayLinks, profile: str, *,
                 interrupt: Callable[[str, str, str, str], None] | None = None, multiplex: bool = False) -> None:
        self.links = links
        self.profile = profile
        self.interrupt = interrupt
        self.multiplex = multiplex
        self.caps = AdapterCaps(max_len=2000, length=Length.UTF16, threads=True)
        self._socket: ClientConnection | None = None
        self._reader: AsyncIterator[Frame] | None = None
        self._early: list[Frame] = []
        self._pending: dict[str, asyncio.Future[SendResult]] = {}
        self._idle: asyncio.Event | None = None
        self._commands: frozenset[str] = frozenset()
        self._descriptors: dict[str, Frame] = {}
        self._reacted: dict[tuple[str, str, str], str] = {}   # (platform, chat, message) -> the bot's emoji there

    def binding(self, platform: str) -> str:
        """A pending receipt must not follow a changed bot, host or connector after restart."""
        address = self.links.socket_url(), self.links.identity, self.profile, self.links.identities.get(platform)
        return hashlib.sha256(json.dumps(address).encode()).hexdigest()

    def owns(self, chat: RelayChat) -> bool:
        try:
            return chat.platform in self.links.identities and self.binding(chat.platform) == chat.relay_binding
        except ValueError:
            return False  # malformed replacement URL, before even attempting a handshake

    async def connect(self) -> Identity:
        try:
            url = self.links.socket_url()
            auth = self.links.authorization()
        except (Fail, ValueError):
            raise Fatal("Check the Team Gateway URL and credentials.") from None
        try:
            socket = await _Upgrade(url, additional_headers={"Authorization": auth}, proxy=None,
                                    open_timeout=10, close_timeout=3, max_size=_LIMIT)
            reader = _frames(socket)
            try:
                async with asyncio.timeout(30):
                    await self._hello(socket, reader)
                self._socket, self._reader = socket, reader
            finally:
                if self._socket is not socket:
                    self._early.clear()
                    await socket.close()
        except InvalidStatus as error:
            if error.response.status_code in (401, 403) or 300 <= error.response.status_code < 400:
                raise Fatal("Team Gateway refused the upgrade. Check its address and credentials.") from None
            raise ConnectionError("Team Gateway is unavailable.") from None
        except ConnectionClosed as error:
            if error.rcvd and error.rcvd.code in (4401, 4403):
                raise Fatal("Team Gateway rejected the configured credentials.") from None
            raise ConnectionError("Team Gateway closed during sign-in.") from None
        except (OSError, ValueError, WebSocketException, StopAsyncIteration):
            raise ConnectionError("Could not complete the Team Gateway handshake.") from None
        return Identity(self.links.identity, "Team Gateway")

    async def _hello(self, socket: ClientConnection, reader: AsyncIterator[Frame]) -> None:
        waiting = set(self.links.identities)
        for name, bot in self.links.identities.items():
            await _send(socket, {"type": "hello", "platform": name, "botId": bot})
        limits: list[int] = []
        while waiting:
            frame = await anext(reader)
            if frame.get("type") == "inbound":
                if len(self._early) >= 32:
                    raise ValueError("Too many messages before handshake")
                self._early.append(frame)
                continue
            descriptor = frame.get("descriptor")
            if frame.get("type") != "descriptor" or not isinstance(descriptor, Mapping):
                raise ValueError("Expected a connector descriptor")
            name, length = _text(descriptor.get("platform")), descriptor.get("max_message_length")
            if name not in waiting or descriptor.get("contract_version") != 1:
                raise Fatal("Team Gateway did not confirm the configured platforms or protocol.")
            if not isinstance(length, int) or isinstance(length, bool) or length <= 0:
                length = DEFAULT_LIMIT   # "no limit" or garbage: the contract's default, so replies can be cut
            if length < 16:
                raise Fatal("Team Gateway did not advertise a valid message limit.")
            waiting.remove(name)
            limits.append(length)
            self._descriptors[name] = descriptor
        # One lane serves every fronted platform: text must fit whichever owns the reply, and a preview is
        # edited (or a message deleted) only where every connector sender can.
        names = list(self._descriptors)
        utf16 = any(d.get("len_unit") == "utf16" for d in self._descriptors.values())
        self.caps = AdapterCaps(max_len=min(limits), length=Length.UTF16 if utf16 else Length.CHARS, threads=True,
                                typing=True,
                                edit=all(self._edits(n) for n in names),
                                delete=all("delete" in self._ops(n) for n in names),
                                reactions=all("react" in self._ops(n) for n in names),
                                drafts=all(self._drafts(n) for n in names),
                                files=FILES if all("send_media" in self._ops(n) for n in names) else frozenset())

    async def listen(self, sink: Sink) -> None:
        socket, reader = self._socket, self._reader
        if socket is None or reader is None:
            return
        try:
            for frame in self._early:
                await self._receive(socket, frame, sink)
            self._early.clear()
            async for frame in reader:
                await self._receive(socket, frame, sink)
            if self._socket is socket and self._idle is None:
                raise ConnectionError("Team Gateway disconnected.")
        except (OSError, ValueError, WebSocketException):
            if self._socket is socket and self._idle is None:
                raise ConnectionError("Team Gateway disconnected.") from None
        finally:
            await self.close()

    async def _receive(self, socket: ClientConnection, frame: Frame, sink: Sink) -> None:
        if frame.get("type") == "outbound_result":
            waiting = self._pending.get(_text(frame.get("requestId")) or "")
            if waiting is None or waiting.done():
                return
            result = frame.get("result")
            reply = SendResult.unknown("Team Gateway could not confirm this message.")
            if isinstance(result, Mapping):
                if result.get("success") is True:
                    reply = SendResult.ok(_text(result.get("message_id")))
                elif result.get("success") is False and not result.get("ambiguous"):
                    reply = SendResult.refused("Team Gateway declined this message.")
            waiting.set_result(reply)
        elif frame.get("type") == "going_idle_ack":
            if self._idle is not None and self._socket is socket:
                self._idle.set()
        elif self._idle is not None and self._idle.is_set():
            # The connector owns new arrivals now. Never acknowledge a buffered message here.
            return
        elif frame.get("type") == "interrupt_inbound" and self.interrupt is not None:
            key, chat = _text(frame.get("session_key")), _text(frame.get("chat_id"))
            if key and chat:
                parts = key.split(":", 3)
                if len(parts) != 4 or parts[0] != "agent":
                    return
                profile = {"main": "default", "main~": "main"}.get(parts[1], parts[1])
                platform = parts[2]
                bot = self.links.identities.get(platform)
                if (bot and frame.get("profile", profile) == profile
                        and frame.get("botId", bot) == bot and frame.get("platform", platform) == platform):
                    self.interrupt(profile, platform, key, chat)
        elif frame.get("type") == "inbound":
            event = _inbound(frame, self, self._commands)
            if event is None:
                return
            try:
                await sink(event)
            except Unserved:
                return
            if buffer := _text(frame.get("bufferId")):
                await _send(socket, {"type": "inbound_ack", "bufferId": buffer})

    def _ops(self, platform: str) -> frozenset[str]:
        """The outbound ops the connector's sender for *platform* takes (`supported_ops`, else the legacy set)."""
        listed = self._descriptors.get(platform, {}).get("supported_ops")
        if isinstance(listed, list) and listed:
            return frozenset(str(op) for op in listed)
        return LEGACY_OPS

    def _drafts(self, platform: str) -> bool:
        """The descriptor says so and lists the `draft` op (it predates no connector: never assumed). Not on Slack,
        where main's draft is the message itself and is sealed instead of followed by a send (not built here)."""
        found = self._descriptors.get(platform, {})
        return platform != "slack" and found.get("supports_draft_streaming") is True and "draft" in self._ops(platform)

    def _edits(self, platform: str) -> bool:
        return self._descriptors.get(platform, {}).get("supports_edit") is True and "edit" in self._ops(platform)

    async def send(self, out: Outbound) -> SendResult:
        if out.file is not None:
            return await self._send_file(out, out.file)
        action: dict[str, object] = {"op": "send", "chat_id": out.target.chat.chat_id, "content": out.text}
        if out.target.reply_to:
            action["reply_to"] = out.target.reply_to
        return await self._outbound(out.target.chat, action)

    async def _send_file(self, out: Outbound, file: OutFile) -> SendResult:
        """A file by reference (`send_media`): uploaded to the connector first, as `main`'s relay re-hosts a
        local file; only where the connector lists `send_media`."""
        chat = out.target.chat
        if "send_media" not in self._ops(chat.platform) or file.kind not in FILES:
            return SendResult.refused("Team Gateway cannot send files on this platform.")
        try:
            source = await self._upload(Path(file.path))
        except (OSError, ValueError, httpx.HTTPError, Fail) as error:
            return SendResult.refused(f"Team Gateway did not take the file: {error}")
        action: dict[str, object] = {"op": "send_media", "chat_id": chat.chat_id, "media_kind": file.kind.value,
                                     "source_url": source, "content": file.caption or ""}
        if out.target.reply_to:
            action["reply_to"] = out.target.reply_to
        return await self._outbound(chat, action)

    async def _upload(self, path: Path) -> str:
        """`POST /relay/media` (raw bytes, `Content-Type`, `X-Media-Filename`, the gateway's bearer); the reference
        the connector sends from."""
        data = await asyncio.to_thread(path.read_bytes)
        if len(data) > MEDIA_LIMIT:
            raise ValueError("the file is larger than the connector takes (25 MB)")
        url = self.links.media_url()
        headers = {"Authorization": self.links.authorization(), "X-Media-Filename": path.name,
                   "Content-Type": mimetypes.guess_type(path.name)[0] or "application/octet-stream"}
        async with httpx.AsyncClient(timeout=60, follow_redirects=False, trust_env=False) as client:
            answer = await client.post(url, content=data, headers=headers)
            answer.raise_for_status()
            found = answer.json()
        ident = found.get("id") if isinstance(found, dict) else None
        if not isinstance(ident, str) or not ident or "/" in ident:
            raise ValueError("the connector did not name the upload")
        return f"{url}/{ident}"

    async def _outbound(self, chat: ChatRef, action: dict[str, object]) -> SendResult:
        """One `outbound` frame for *chat*'s platform and bot, its `metadata` stamped with the chat's thread and,
        for a chat the connector delivered, its tenant discriminators; the connector's `outbound_result`."""
        socket = self._socket
        bot = self.links.identities.get(chat.platform)
        if not socket or not bot:
            return SendResult.refused("Team Gateway cannot send this message.")
        metadata = {"thread_id": str(chat.thread_id)} if chat.thread_id else {}
        if isinstance(chat, RelayChat):
            if not self.owns(chat):
                return SendResult.refused("The Team Gateway account changed.")
            metadata["user_id"] = chat.relay_user
            if chat.relay_profile:
                metadata["profile"] = chat.relay_profile
            if chat.scope_id:
                metadata["scope_id"] = chat.scope_id
        if metadata:
            action["metadata"] = metadata
        request = secrets.token_hex(16)
        answer: asyncio.Future[SendResult] = asyncio.get_running_loop().create_future()
        self._pending[request] = answer
        try:
            async with asyncio.timeout(30):
                await _send(socket, {"type": "outbound", "requestId": request, "platform": chat.platform,
                                     "botId": bot, "action": action})
                return await answer
        except (OSError, WebSocketException):
            return SendResult.unknown("Team Gateway did not confirm the write.")
        finally:
            self._pending.pop(request, None)

    async def go_idle(self) -> None:
        """Request buffered delivery while all profiles can still admit in-flight messages."""
        if self._idle is not None:
            return
        self._idle = asyncio.Event()
        try:
            if self._socket is not None:
                async with asyncio.timeout(2):
                    await _send(self._socket, {"type": "going_idle"})
                    await self._idle.wait()
        except (OSError, WebSocketException):
            pass  # Even a connector that never acknowledges the switch must not hold shutdown.
        finally:
            self._idle.set()

    async def close(self) -> None:
        socket, self._socket = self._socket, None
        if self._idle is not None:
            self._idle.set()
        self._reader = None
        self._early.clear()
        for waiting in self._pending.values():
            if not waiting.done():
                waiting.set_result(SendResult.unknown("Team Gateway disconnected before confirmation."))
        self._pending.clear()
        if socket is not None:
            await socket.close()

    async def register(self, commands: Sequence[Command]) -> None:
        self._commands = frozenset(command.name for command in commands)

    def render(self, text: str) -> str:
        return text

    async def edit(self, message_id: PlatformMessageId, out: Outbound) -> SendResult:
        chat = out.target.chat
        if not self._edits(chat.platform):
            return SendResult.refused("Team Gateway cannot edit messages on this platform.")
        result = await self._outbound(chat, {"op": "edit", "chat_id": chat.chat_id, "message_id": message_id,
                                             "content": out.text})
        return SendResult.ok(message_id) if result.outcome is Outcome.OK else result

    async def draft(self, target: ReplyTarget, draft: str, text: str) -> SendResult:
        """One `draft` frame (not final: the reply is sent as usual after it), where the connector streams drafts
        on the chat's platform (main's send_draft). `draft_id` is an int on the wire (main's): the gateway's key
        (a message id) is hashed to a non-zero one, as the Telegram adapter does."""
        chat = target.chat
        if not self._drafts(chat.platform):
            return SendResult.refused("Team Gateway does not stream drafts on this platform.")
        number = int(draft) if draft.isdigit() else zlib.crc32(draft.encode()) or 1
        result = await self._outbound(chat, {"op": "draft", "chat_id": chat.chat_id, "draft_id": number,
                                             "content": text,
                                             "final": False})
        return SendResult.ok(None) if result.outcome is Outcome.OK else result

    async def delete(self, chat: ChatRef, message_id: PlatformMessageId) -> bool:
        """Only where the connector advertises `delete` (else the preview stays, as `main`)."""
        if "delete" not in self._ops(chat.platform):
            return False
        result = await self._outbound(chat, {"op": "delete", "chat_id": chat.chat_id, "message_id": message_id})
        return result.outcome is Outcome.OK

    async def typing(self, chat: ChatRef) -> None:
        """One `typing` frame (no `content`: an empty one is Slack's clear); cosmetic, its answer unread."""
        await self._outbound(chat, {"op": "typing", "chat_id": chat.chat_id})

    async def react(self, chat: ChatRef, message_id: PlatformMessageId, emoji: str | None) -> None:
        """The bot's reaction on a message (None: none), where the connector lists `react`: a changed one is
        removed, then the new one added (`main`'s processing acks); cosmetic, answers unread."""
        if "react" not in self._ops(chat.platform):
            return
        key = (chat.platform, str(chat.chat_id), str(message_id))
        before = self._reacted.pop(key, None)
        if before == emoji and emoji is not None:
            self._reacted[key] = emoji
            return
        frame: dict[str, object] = {"op": "react", "chat_id": chat.chat_id, "message_id": message_id}
        if before is not None:
            await self._outbound(chat, {**frame, "emoji": before, "remove": True})
        if emoji is not None:
            await self._outbound(chat, {**frame, "emoji": emoji, "remove": False})
            self._reacted[key] = emoji
            while len(self._reacted) > REACTED:
                self._reacted.pop(next(iter(self._reacted)))

    async def fetch(self, media: MediaRef, limit: int) -> bytes:
        raise LookupError("Team Gateway supports text messages.")

    async def resolve(self, out: Outbound) -> SendResult:
        return SendResult.unknown("Team Gateway cannot retrieve delivery receipts after disconnect.")
