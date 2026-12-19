"""One authenticated connector WebSocket for the launch profile's shared text bots.

The connector owns platform credentials, address gates and access grants. The gateway
owns the chat ledger. A buffered event is acknowledged only after admission. Every
outbound carries its own platform and bot id, even on a one-bot installation.
"""

import asyncio
import hashlib
import json
import mimetypes
import re
import secrets
import time
import zlib
from collections.abc import AsyncIterator, Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING
from urllib.parse import urlsplit

import httpx
from websockets.asyncio.client import ClientConnection, connect
from websockets.exceptions import ConnectionClosed, InvalidStatus, WebSocketException

from hermes.core.home import ProfileId
from hermes.gateway.adapter import Command, Fatal, Sink
from hermes.gateway.platforms import approval_card
from hermes.gateway.relay_chat import RelayChat, Unserved
from hermes.gateway.types import (
    AdapterCaps,
    Button,
    Buttons,
    ChatRef,
    ChatType,
    Decision,
    Identity,
    Inbound,
    Length,
    MediaKind,
    MediaRef,
    OutApproval,
    Outbound,
    Outcome,
    OutFile,
    PlatformMessageId,
    ReplyTarget,
    Resolution,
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
PROMPT_WAIT = 3600.0   # main's `_mint_prompt`: a prompt's buttons answer for an hour (the wire's timeout is advisory)
ANSWERED = 256   # presses remembered, so a double tap or a redelivered press acts once (main's memory)
CMD_BUDGET = 1500   # main's RelayAdapter._EA_CMD_BUDGET: the approval card's command preview, in the chat's units
# platform.relay.prompt_expired: a press on a prompt this gateway made that no longer waits
PROMPT_EXPIRED = "⌛ That prompt is no longer waiting for an answer. Send your reply as a normal message."
# main's _EXEC_APPROVAL_LABELS: what the chat is told once a press settled an approval (the connector's prompt
# message cannot be edited across platforms); a press on a card no longer waiting: prompt_resolvers' words
RESOLVED = {Decision.ONCE: "✅ Approved once", Decision.SESSION: "✅ Approved for session",
            Decision.ALWAYS: "✅ Approved permanently", Decision.DENY: "❌ Denied"}
RESOLVED_LATE = "⌛ Approval expired — no command was waiting."
# an attachment's `kind` (or its MIME type's top level) as the gateway's kind: `voice` is a voice note
UNRETRIEVED = "[The user sent an attachment (file) that could not be retrieved.]"   # main's relay localization
_KINDS = {"image": MediaKind.IMAGE, "audio": MediaKind.AUDIO, "voice": MediaKind.VOICE, "video": MediaKind.VIDEO,
          "document": MediaKind.DOCUMENT, "sticker": MediaKind.STICKER}
_STYLES = {"once": "primary", "deny": "danger", "cancel": "danger"}   # main's _EA_ACTION_STYLES and slash confirm's
_OPTION = re.compile(r"(?:ea|sc):([A-Za-z0-9_-]{1,32}):.+")   # the gateway's approval and confirm buttons


@dataclass(frozen=True, slots=True)
class _Prompt:
    """A prompt this gateway sent: what each option's press brings back (its button's data), and until when."""

    options: Mapping[str, str]
    until: float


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


def _response(frame: Frame) -> tuple[str, str] | None:
    """A press of a prompt's button (the event's `prompt_response`): its prompt id and option id, or None (a
    malformed one is read as the message it mirrors, `/<option>`, as `main` does)."""
    event = frame.get("event")
    found = event.get("prompt_response") if isinstance(event, Mapping) else None
    if not isinstance(found, Mapping):
        return None
    prompt, option = _text(found.get("prompt_id")), _text(found.get("option_id"))
    return (prompt, option) if prompt and option else None


def _media(event: Mapping[str, object], rehosted: Callable[[str], bool]) -> tuple[tuple[MediaRef, ...], int]:
    """An event's attachments the connector re-hosted (the contract's `media_urls`, with the parallel `media`
    entries: kind, mime, size, filename; or the older `media_types` / `media_filenames`), each fetched later by its
    URL (`Relay.fetch`), and how many others it named (a platform link passed through: not read here)."""
    urls = event.get("media_urls")
    if not isinstance(urls, list):
        return (), 0
    def listed(key: str) -> list[object]:
        found = event.get(key)
        return [*found, *[None] * len(urls)] if isinstance(found, list) else [None] * len(urls)
    found: list[MediaRef] = []
    dropped = 0
    for url, entry, mime_alt, name_alt in zip(urls, listed("media"), listed("media_types"), listed("media_filenames"),
                                             strict=False):
        if not isinstance(url, str) or not url.startswith(("https://", "http://")):
            continue
        if not rehosted(url):
            dropped += 1
            continue
        meta = entry if isinstance(entry, Mapping) else {}
        mime = _text(meta.get("mime")) or _text(mime_alt)
        size = meta.get("size")
        kind = (_KINDS.get(str(meta.get("kind") or ""))
                or _KINDS.get((mime or "").split("/", 1)[0], MediaKind.DOCUMENT))
        found.append(MediaRef(kind, url, mime, _text(meta.get("filename")) or _text(name_alt),
                              size if isinstance(size, int) and not isinstance(size, bool) and size >= 0 else None))
    return tuple(found), dropped


def _inbound(frame: Frame, relay: Relay, commands: frozenset[str], pressed: str | None = None) -> Inbound | None:
    """The message an `inbound` frame carries, or with *pressed* the press of a button whose data that is."""
    identities = relay.links.identities
    event = frame.get("event")
    if not isinstance(event, Mapping):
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
    text = pressed or _text(event.get("text")) or ""
    media, dropped = ((), 0) if pressed else _media(event, relay.rehosted)
    text = "\n".join(filter(None, [text, *[UNRETRIEVED] * dropped]))   # main's note, one per file not read
    if (not text and not media) or source.get("is_bot") or event.get("is_bot"):
        return None
    if pressed is None and name == "slack" and text.split(maxsplit=1)[:1] == ["/hermes"]:
        payload = text.strip()[len("/hermes"):].strip()
        word, _, rest = payload.partition(" ")
        text = (f"/{word} {rest}".strip() if word in commands else payload) or "/help"
    try:
        sender = ids.user_id(source.get("user_id"))
        # a press need not name a message of its own: its dedupe is the relay's (`Relay._answered`)
        message = ids.platform_message_id(event.get("message_id") or source.get("message_id")
                                          or (f"press-{secrets.token_hex(8)}" if pressed else None))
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
        return Inbound(chat, user, message, text, time.time(), media=media, reply_to=reply_id)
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
        # The prompts this process sent, by id: `<nonce>.<8 hex>`, the nonce telling ours from a sibling gateway's
        # (the connector fans a press out to every gateway of the tenant). Presses already passed on, by
        # (prompt, presser), oldest first.
        self._nonce = secrets.token_hex(3)
        self._prompts: dict[str, _Prompt] = {}
        self._answered: dict[tuple[str, str | None], None] = {}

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
            name = _text(descriptor.get("platform"))
            if name is None or name not in waiting or descriptor.get("contract_version") != 1:
                raise Fatal("Team Gateway did not confirm the configured platforms or protocol.")
            self._descriptors[name] = descriptor
            if self._limit(name) < 16:
                raise Fatal("Team Gateway did not advertise a valid message limit.")
            waiting.remove(name)
            limits.append(self._limit(name))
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
                                buttons=all("prompt" in self._ops(n) for n in names),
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
            response = _response(frame)
            event = (_inbound(frame, self, self._commands) if response is None
                     else await self._press(socket, frame, *response))
            if event is not None:
                try:
                    await sink(event)
                except Unserved:
                    return
            elif response is None:
                return   # not admitted: the connector keeps it
            if buffer := _text(frame.get("bufferId")):   # a press is always consumed, whoever it was for
                await _send(socket, {"type": "inbound_ack", "bufferId": buffer})

    async def _press(self, socket: ClientConnection, frame: Frame, prompt: str, option: str) -> Inbound | None:
        """A press of a prompt's button as the press of the gateway's button it stands for (an `Inbound` whose
        text is that button's data, from whoever pressed it), or None when there is nothing to pass on: a sibling
        gateway's prompt, a repeat of a press already passed on, or (with `main`'s notice to the chat) a prompt of
        ours that no longer waits. The presser's right to answer is the gateway's to judge, as for a typed one."""
        head, dot, _ = prompt.partition(".")
        if dot and head != self._nonce:
            return None
        found = self._prompts.get(prompt)
        if found is None or found.until < time.monotonic() or option not in found.options:
            event = _inbound(frame, self, self._commands, PROMPT_EXPIRED)
            if event is not None and (sent := self._frame(event.chat, {"op": "send", "chat_id": event.chat.chat_id,
                                                                       "content": PROMPT_EXPIRED})) is not None:
                await _send(socket, sent)   # its result is not awaited: this is the loop that would read it
            return None
        event = _inbound(frame, self, self._commands, found.options[option])
        if event is None or (prompt, event.sender.id) in self._answered:
            return None
        self._answered[(prompt, event.sender.id)] = None
        while len(self._answered) > ANSWERED:
            self._answered.pop(next(iter(self._answered)))
        return event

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
        if isinstance(out.native, OutApproval) and out.native.resolved is not None:
            return await self._resolved(out, out.native.resolved)
        if out.buttons and "prompt" in self._ops(out.target.chat.platform):
            return await self._prompt(out, out.buttons)
        action: dict[str, object] = {"op": "send", "chat_id": out.target.chat.chat_id, "content": out.text}
        if out.target.reply_to:
            action["reply_to"] = out.target.reply_to
        return await self._outbound(out.target.chat, action)

    async def _prompt(self, out: Outbound, buttons: Buttons) -> SendResult:
        """The message with its buttons as one `prompt` (the connector draws the platform's own controls): each
        option's id is the choice the gateway's button names (`once`, `deny`, ...), else its place; a press comes
        back as a `prompt_response` naming the prompt and the option. An approval card is drawn as `main`'s base
        card (`render_exec_approval`), its command whole up to 1500 units, else shortened after being sent whole
        just before it, or with only Deny offered where it cannot be (`main`'s #62359)."""
        chat = out.target.chat
        flat = [button for row in buttons for button in row]
        if isinstance(out.native, OutApproval) and out.native.choices:
            content, flat = await self._card(out, out.native)
        else:
            content = out.text
        named = [m[1] if (m := _OPTION.fullmatch(b.data)) else "" for b in flat]
        kind = "approval"   # the gateway's buttons answer an approval or a confirmation
        if "" in named or len(set(named)) < len(named):
            named, kind = [f"b{i}" for i in range(len(flat))], "choice"
        options = [{"id": n, "label": b.label, **({"style": _STYLES[n]} if n in _STYLES else {})}
                   for n, b in zip(named, flat, strict=True)]
        now = time.monotonic()
        for stale in [k for k, p in self._prompts.items() if p.until < now]:
            del self._prompts[stale]
        prompt = f"{self._nonce}.{secrets.token_hex(4)}"
        self._prompts[prompt] = _Prompt({n: b.data for n, b in zip(named, flat, strict=True)}, now + PROMPT_WAIT)
        action: dict[str, object] = {"op": "prompt", "chat_id": chat.chat_id, "content": content,
                                     "prompt_kind": kind,
                                     "prompt_id": prompt, "options": options}
        if out.target.reply_to:
            action["reply_to"] = out.target.reply_to
        result = await self._outbound(chat, action)
        if result.outcome is not Outcome.OK:   # a card never drawn must not take a later press as its answer
            self._prompts.pop(prompt, None)
        return result

    async def _resolved(self, out: Outbound, resolution: Resolution) -> SendResult:
        """What a press came to, said in the chat after the card (`main`'s relay acks)."""
        text = RESOLVED_LATE if resolution.decision is None else RESOLVED[resolution.decision]
        chat = out.target.chat
        return await self._outbound(chat, {"op": "send", "chat_id": chat.chat_id, "content": text})

    async def _card(self, out: Outbound, card: OutApproval) -> tuple[str, list[Button]]:
        """`main`'s base approval card for *card* (`render_exec_approval`) and the buttons it offers."""
        measure = self._measure(out.target.chat.platform)
        total = len(card.command)

        def shown(notice: str) -> tuple[str, str]:   # the preview and its fence, beside *notice* when cut
            def fit(fence: str) -> str:
                budget = CMD_BUDGET - 2 * (len(fence) - 3)
                whole = approval_card.fit(card.command, budget, measure)
                return whole if whole == card.command else approval_card.fit(
                    card.command, max(budget - measure(notice), budget // 2), measure)
            return approval_card.fit_fenced(card.command, fit)

        offered = [choice.button for choice in card.choices]
        notice = "\n\n" + approval_card.FULL_ABOVE.format(total=total)
        preview, fence = shown(notice)
        if preview == card.command:
            notice = ""
        elif not await self._whole(out, card.command):
            notice = "\n\n" + approval_card.DENY_ONLY.format(total=total)
            preview, fence = shown(notice)
            offered = [choice.button for choice in card.choices if choice.decision is Decision.DENY]
        text = f"⚠️ {card.header}\n\n{fence}\n{preview}\n{fence}\n{card.reason_label}: {card.reason}{notice}"
        return text + (f"\n\n{card.deadline}" if card.deadline else ""), offered

    async def _whole(self, out: Outbound, command: str) -> bool:
        """The whole command sent as one fenced message ahead of a card that shortens it (`main`'s
        `send_full_command`): not where its own backticks would end the fence, nor where it would not fit one
        message (the connector splits, and its answer could not say a part was lost)."""
        chat = out.target.chat
        content = f"```\n{command}\n```"
        if "```" in command or self._measure(chat.platform)(content) > self._limit(chat.platform):
            return False
        return (await self._outbound(chat, {"op": "send", "chat_id": chat.chat_id, "content": content})).outcome \
            is Outcome.OK

    def _limit(self, platform: str) -> int:
        """*platform*'s message limit as its descriptor gives it ("no limit" or garbage: the contract's default, so
        replies can still be cut)."""
        length = self._descriptors.get(platform, {}).get("max_message_length")
        return length if isinstance(length, int) and not isinstance(length, bool) and length > 0 else DEFAULT_LIMIT

    def _measure(self, platform: str) -> Callable[[str], int]:
        """How *platform*'s connector counts a message's length (`len_unit`)."""
        if self._descriptors.get(platform, {}).get("len_unit") == "utf16":
            return lambda text: len(text.encode("utf-16-le")) // 2
        return len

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

    def _frame(self, chat: ChatRef, action: dict[str, object]) -> dict[str, object] | None:
        """The `outbound` frame for *chat*'s platform and bot, its `metadata` stamped with the chat's thread and,
        for a chat the connector delivered, its tenant discriminators; None where this connection cannot send it
        (no bot for the platform, or the chat came through another account)."""
        bot = self.links.identities.get(chat.platform)
        if not bot:
            return None
        metadata = {"thread_id": str(chat.thread_id)} if chat.thread_id else {}
        if isinstance(chat, RelayChat):
            if not self.owns(chat):
                return None
            metadata["user_id"] = chat.relay_user
            if chat.relay_profile:
                metadata["profile"] = chat.relay_profile
            if chat.scope_id:
                metadata["scope_id"] = chat.scope_id
        if metadata:
            action["metadata"] = metadata
        return {"type": "outbound", "requestId": secrets.token_hex(16), "platform": chat.platform, "botId": bot,
                "action": action}

    async def _outbound(self, chat: ChatRef, action: dict[str, object]) -> SendResult:
        """One `outbound` frame (`_frame`) and the connector's `outbound_result`."""
        if isinstance(chat, RelayChat) and not self.owns(chat):
            return SendResult.refused("The Team Gateway account changed.")
        socket = self._socket
        frame = self._frame(chat, action)
        if not socket or frame is None:
            return SendResult.refused("Team Gateway cannot send this message.")
        request = str(frame["requestId"])
        answer: asyncio.Future[SendResult] = asyncio.get_running_loop().create_future()
        self._pending[request] = answer
        try:
            async with asyncio.timeout(30):
                await _send(socket, frame)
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
        if isinstance(out.native, OutApproval) and out.native.resolved is not None:   # a prompt is never edited
            result = await self._resolved(out, out.native.resolved)
            return SendResult.ok(message_id) if result.outcome is Outcome.OK else result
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
        """An attachment the connector re-hosted (`<connector>/relay/media/<id>`, the contract's inbound media), read
        with the gateway's bearer; only on the connector's own origin, so the bearer never goes elsewhere. A link
        the connector passed through (a platform's public URL) is not fetched here."""
        if media.size is not None and media.size > limit:
            raise ValueError(f"the file is larger than {limit} bytes")
        if not self.rehosted(media.ref):
            raise LookupError("Team Gateway re-hosts the files it delivers; this link is not one of them.")
        headers = {"Authorization": self.links.authorization()}
        async with httpx.AsyncClient(timeout=60, follow_redirects=False, trust_env=False) as client, \
                client.stream("GET", media.ref, headers=headers) as answer:
            answer.raise_for_status()
            data = bytearray()
            async for chunk in answer.aiter_bytes():
                data += chunk
                if len(data) > limit:
                    raise ValueError(f"the file is larger than {limit} bytes")
        return bytes(data)

    def rehosted(self, url: str) -> bool:
        """*url* is under the connector's own `/relay/media/` (same scheme, host and port; no user part)."""
        base, found = urlsplit(self.links.media_url()), urlsplit(url)
        return (found.scheme, found.hostname, found.port) == (base.scheme, base.hostname, base.port) \
            and not found.username and found.path.startswith(base.path + "/") and "/" not in found.path[
                len(base.path) + 1:]

    async def resolve(self, out: Outbound) -> SendResult:
        return SendResult.unknown("Team Gateway cannot retrieve delivery receipts after disconnect.")
