"""A platform that lives in this process: the proof of the adapter contract, and the chat tests use.

It keeps a chat log the way a platform server would (`Chat`: messages by id, edits applied in
place) and can be told how each write fares (`fate`), so a test can make a write land unseen or
vanish. Inbound messages come from `deliver` (in process) or, when the platform's `port` is set,
from newline-delimited JSON on a loopback TCP socket, which is how an end-to-end test talks to a
real `hermes gateway run`:

    -> {"chat": "c1", "user": "u1", "id": "m1", "text": "hi", "chat_type": "dm", "thread": null,
        "files": [{"kind": "document", "name": "a.txt", "mime": "text/plain", "data": "<base64>"}],
        "reply_to": "5", "reply_text": "quoted", "reply_own": false}
    <- {"op": "send", "chat": "c1", "thread": null, "message_id": "1", "text": "...", "reply_to": "m1"}
    <- {"op": "edit", "chat": "c1", "message_id": "1", "text": "..."}
    <- {"op": "typing", "chat": "c1"}
    <- {"op": "send", ..., "file": {"path": "/abs/file", "kind": "document", "caption": null}}

The port it listens on is written to `<home>/gateway/loopback.json`.

Its connection can be made to misbehave, as a platform's does (`drop`, `connect_failures`): the
server keeps every message until the gateway's sink has returned for it (the acknowledgement), so
a message whose acknowledgement a drop cut off is handed over again after the reconnect, and a
message sent while the connection is down waits for it; while down, every write is refused.
"""

import asyncio
import base64
import contextlib
import itertools
import json
import time
from collections import deque
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from hermes.core.fs import FileLock, read_json, write_json
from hermes.gateway.adapter import Command, Sink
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
    PlatformMessageId,
    ReplyTarget,
    Sender,
    SendResult,
    ids,
)

if TYPE_CHECKING:
    from hermes.core.home import Home
    from hermes.gateway.config import PlatformSettings


class _Dropped:
    """The point in the stream where the connection died."""


type Fate = Callable[[str, Outbound], Outcome | SendResult | None]
"""Decides one write: "send" or "edit" and the write; OK when it returns None. UNKNOWN_LANDED is
spelled `SendResult.unknown("landed")`: the write lands but the sender is told it is unknown."""


@dataclass(slots=True)
class Shown:
    message_id: str
    chat: str
    thread: str | None
    text: str
    reply_to: str | None


@dataclass(slots=True)
class Chat:
    """What the platform's server holds: every message ever shown, by id, in order."""

    messages: dict[str, Shown] = field(default_factory=dict)
    typing: int = 0
    reactions: list[tuple[str, str | None]] = field(default_factory=list)   # (message, emoji or None: cleared)

    def texts(self, chat: str) -> list[str]:
        return [m.text for m in self.messages.values() if m.chat == chat]


class LoopbackAdapter:
    def __init__(self, *, max_len: int = 4096, edit: bool = True, fate: Fate | None = None,
                 port: int | None = None, home: Home | None = None, bot: str = "loopback",
                 drafts: bool = False, inline_text_files: bool = False, length: Length = Length.CHARS,
                 reactions: bool = False) -> None:
        self.caps = AdapterCaps(max_len=max_len, length=length, edit=edit, delete=True, typing=True,
                                typing_every=2.0, reactions=reactions, threads=True, buttons=True, drafts=drafts,
                                files=frozenset(MediaKind), inline_text_files=inline_text_files)
        self.chat = Chat()
        self.fate = fate
        self.port = port
        self.home = home
        self.bot = bot
        self.registered: tuple[Command, ...] = ()
        self._ids = itertools.count(1)
        self._inbox: asyncio.Queue[Inbound | _Dropped | None] = asyncio.Queue()
        self._clients: set[asyncio.StreamWriter] = set()
        self._backlog: list[bytes] = []
        self.blobs: dict[str, bytes] = {}
        self._server: asyncio.Server | None = None
        self._closed = False
        self.in_flight = 0
        self.down = False              # the connection was dropped and not made again (`drop`)
        self.connect_failures = 0      # how many of the next `connect` calls fail as a network would
        self.connects: list[tuple[float, bool]] = []   # (loop time, succeeded) of each connect attempt
        self._again: deque[Inbound] = deque()   # handed over, never acknowledged: handed over first
        self._lose_ack = False
        self.slow: Callable[[Outbound], float] | None = None   # seconds a send takes before it lands

    async def connect(self) -> Identity:
        now = asyncio.get_running_loop().time()
        if self.connect_failures > 0:
            self.connect_failures -= 1
            self.connects.append((now, False))
            self.down = True
            raise ConnectionError("loopback: connection refused")
        self.connects.append((now, True))
        self.down = False
        self._closed = False
        if self.port is not None and self._server is None:
            server = await asyncio.start_server(self._client, "127.0.0.1", self.port)
            try:
                if self.home is not None:
                    record = self.home.mkdir("gateway") / "loopback.json"
                    with FileLock.beside(record, timeout=1):
                        write_json(record, {"port": server.sockets[0].getsockname()[1]})
            except BaseException:
                server.close()
                raise
            self._server = server
        return Identity(self.bot, "Loopback")

    async def listen(self, sink: Sink) -> None:
        while True:
            item = self._again.popleft() if self._again else await self._inbox.get()
            if item is None:
                return
            if isinstance(item, _Dropped):
                raise ConnectionError("loopback: connection lost")
            self.in_flight += 1
            try:
                await sink(item)
            finally:
                self.in_flight -= 1
            if self._lose_ack:   # admitted, but the acknowledgement never reached the platform
                self._lose_ack, self.down = False, True
                self._again.append(item)
                raise ConnectionError("loopback: connection lost before the acknowledgement")

    def drop(self, *, lose_ack: bool = False) -> None:
        """The connection dies: `listen` raises once it reaches this point of the stream, and
        writes are refused until the next `connect`. *lose_ack*: instead, it dies right after the
        next message is handed over, before the platform hears it was taken (it is handed over
        again after the reconnect)."""
        if self.down or self._lose_ack:
            return
        if lose_ack:
            self._lose_ack = True
            return
        self.down = True
        self._inbox.put_nowait(_Dropped())

    @property
    def idle(self) -> bool:
        """Every delivered message has been handed to the gateway and admitted (or dropped)."""
        return self._inbox.empty() and self.in_flight == 0 and not self._again

    def deliver(self, inbound: Inbound) -> None:
        """A message arrives from the platform (thread-unsafe: call on the gateway's loop)."""
        self._inbox.put_nowait(inbound)

    def render(self, text: str) -> str:
        return text

    async def send(self, out: Outbound) -> SendResult:
        if self.down:
            return SendResult.refused("loopback: not connected")
        if self.slow is not None:
            await asyncio.sleep(self.slow(out))
        decided = self._decide("send", out)
        if decided.outcome is Outcome.REFUSED:
            return decided
        message_id = str(next(self._ids))
        chat = out.target.chat
        if decided.outcome is Outcome.UNKNOWN and decided.error != "landed":
            return decided
        self.chat.messages[message_id] = Shown(message_id, chat.chat_id, chat.thread_id, out.text, out.target.reply_to)
        frame: dict[str, Any] = {"op": "send", "chat": chat.chat_id, "thread": chat.thread_id,
                                 "message_id": message_id, "text": out.text, "reply_to": out.target.reply_to}
        if out.buttons:
            frame["buttons"] = [[[b.label, b.data] for b in row] for row in out.buttons]
        if out.file is not None:
            frame["file"] = {"path": out.file.path, "kind": out.file.kind.value, "caption": out.file.caption}
        self._emit(frame)
        return decided if decided.outcome is Outcome.UNKNOWN else SendResult.ok(message_id)

    async def draft(self, target: ReplyTarget, draft: str, text: str) -> SendResult:
        if not self.caps.drafts:
            return SendResult.refused("drafts are off")
        self._emit({"op": "draft", "chat": target.chat.chat_id, "draft": draft, "text": text})
        return SendResult.ok(None)

    async def edit(self, message_id: PlatformMessageId, out: Outbound) -> SendResult:
        if self.down:
            return SendResult.refused("loopback: not connected")
        shown = self.chat.messages.get(message_id)
        if shown is None:
            return SendResult.refused("message to edit not found")
        decided = self._decide("edit", out)
        if decided.outcome is Outcome.REFUSED or (decided.outcome is Outcome.UNKNOWN and decided.error != "landed"):
            return decided
        shown.text = out.text
        self._emit({"op": "edit", "chat": shown.chat, "message_id": message_id, "text": out.text})
        return decided if decided.outcome is Outcome.UNKNOWN else SendResult.ok(message_id)

    async def delete(self, chat: ChatRef, message_id: PlatformMessageId) -> bool:
        return self.chat.messages.pop(message_id, None) is not None

    async def typing(self, chat: ChatRef) -> None:
        if self.down:
            raise ConnectionError("loopback: not connected")
        self.chat.typing += 1
        self._emit({"op": "typing", "chat": chat.chat_id})

    async def react(self, chat: ChatRef, message_id: PlatformMessageId, emoji: str | None) -> None:
        self.chat.reactions.append((message_id, emoji))

    async def fetch(self, media: MediaRef, limit: int) -> bytes:
        data = self.blobs.get(media.ref)
        if data is None:
            raise ValueError(f"no file {media.ref}")
        if len(data) > limit:
            raise ValueError(f"{media.ref} is over {limit} bytes")
        return data

    async def resolve(self, out: Outbound) -> SendResult:
        return SendResult.refused("the loopback platform cannot resolve writes")

    async def register(self, commands: Sequence[Command]) -> None:
        self.registered = tuple(commands)

    async def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        self._inbox.put_nowait(None)
        if self._server is not None:
            # A profile can be moved and adopted again as soon as this adapter stops.
            # Do not advertise the old port in its new home or erase a successor's port.
            server, self._server = self._server, None
            try:
                if self.home is not None and server.sockets:
                    record = self.home.path / "gateway" / "loopback.json"
                    with contextlib.suppress(OSError), FileLock.beside(record, timeout=1):
                        if record.is_file() and read_json(record) == {"port": server.sockets[0].getsockname()[1]}:
                            record.unlink()
            finally:
                server.close()
        for writer in list(self._clients):
            writer.close()

    def _decide(self, op: str, out: Outbound) -> SendResult:
        decided = self.fate(op, out) if self.fate is not None else None
        if decided is None or decided is Outcome.OK:
            return SendResult.ok(None)
        if isinstance(decided, SendResult):
            return decided
        return SendResult.refused("refused by the test") if decided is Outcome.REFUSED else SendResult.unknown("lost")

    def _emit(self, frame: dict[str, Any]) -> None:
        line = (json.dumps(frame, ensure_ascii=False) + "\n").encode()
        if not self._clients:   # nobody connected yet (a notice right after a start): the first client gets it
            self._backlog.append(line)
        for writer in list(self._clients):
            with contextlib.suppress(Exception):
                writer.write(line)

    async def _client(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        self._clients.add(writer)
        backlog, self._backlog = self._backlog, []
        for line in backlog:
            writer.write(line)
        try:
            while line := await reader.readline():
                with contextlib.suppress(ValueError, KeyError, TypeError):
                    self.deliver(_inbound(json.loads(line), self.blobs))
        finally:
            self._clients.discard(writer)


def _inbound(data: dict[str, Any], blobs: dict[str, bytes]) -> Inbound:
    thread, answered = data.get("thread"), data.get("reply_to")
    chat = ChatRef(platform="loopback", chat_id=ids.chat_id(str(data["chat"])),
                   chat_type=ChatType(data.get("chat_type", "dm")),
                   thread_id=ids.thread_id(thread) if thread is not None else None, name=data.get("chat_name"))
    sender = Sender(id=ids.user_id(str(data["user"])) if data.get("user") is not None else None,
                    name=data.get("user_name"), is_bot=data.get("bot") is True)
    media = []
    for index, item in enumerate(data.get("files", ())):
        ref = f"{data['id']}/{index}"
        blobs[ref] = base64.b64decode(item.get("data", ""))
        media.append(MediaRef(MediaKind(item.get("kind", "document")), ref, item.get("mime"), item.get("name"),
                              len(blobs[ref]), item.get("duration")))
    return Inbound(chat=chat, sender=sender, message_id=ids.platform_message_id(str(data["id"])),
                   text=str(data.get("text", "")),
                   at=float(data.get("at", time.time())), edit=int(data.get("edit", 0)), media=tuple(media),
                   reply_to=ids.platform_message_id(answered) if answered is not None else None,
                   reply_text=data.get("reply_text"),
                   reply_own=bool(data.get("reply_own", False)))


def create(settings: PlatformSettings, home: Home) -> LoopbackAdapter:
    port = settings.extra.get("port")
    return LoopbackAdapter(max_len=int(settings.extra.get("max_len", 4096)),
                           edit=bool(settings.extra.get("edit", True)),
                           drafts=bool(settings.extra.get("drafts", False)),
                           inline_text_files=bool(settings.extra.get("inline_text_files", False)),
                           port=int(port) if port is not None else 0, home=home)
