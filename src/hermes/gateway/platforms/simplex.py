"""SimpleX Chat: a WebSocket to the user's own `simplex-chat` daemon, JSON commands out, events in.

Configured by `SIMPLEX_WS_URL` (the daemon, `ws://127.0.0.1:5225` by default; the variable wins over
`ws_url` in the platform's block, as on `main`), `SIMPLEX_AUTO_ACCEPT` / `auto_accept` (contact requests
are accepted unless it is false), `SIMPLEX_GROUP_ALLOWED` / `group_allowed` (group ids or `*`; groups are
ignored without it), `HERMES_SIMPLEX_TEXT_BATCH_DELAY` (quiet seconds that join rapid messages, 0.8) and
`files_folder` (the daemon's `--files-folder`, which its received-file paths are relative to).
`SIMPLEX_ALLOWED_USERS` holds numeric contact ids (the gateway checks it).

In: `newChatItems` events. A direct chat is a `dm` whose chat and sender are the contact id; a group is
`group:<groupId>` and its sender the member id. Our own items and anything that is not received message
content are ignored; every message of an allowed group is for the bot. The item id is the message id.
A file arrives as a `MediaRef`; `fetch` (only for a sender the gateway admitted) asks the daemon for it
(`/freceive`) and waits up to 45 s for its `rcvFileComplete`.

Out: `/_send @<contact>|#<group> json [...]`. Text is written without waiting for the daemon (it does not
always answer chat commands); files wait for its answer. SimpleX renders its own Markdown, so text goes
as the model wrote it, 8,000 characters per message.
"""

import asyncio
import base64
import contextlib
import hashlib
import io
import itertools
import json
import logging
import ntpath
import os
import posixpath
import time
from collections import OrderedDict
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from hermes.core.home import account_home
from hermes.core.scalars import parse_bool
from hermes.gateway.adapter import Command, Fatal, Sink
from hermes.gateway.types import (
    AdapterCaps,
    ChatRef,
    ChatType,
    Identity,
    ImageLinks,
    Inbound,
    MediaKind,
    MediaRef,
    Outbound,
    OutFile,
    PlatformMessageId,
    ReplyTarget,
    Sender,
    SendResult,
    Settle,
    ids,
)

if TYPE_CHECKING:
    from hermes.core.home import Home
    from hermes.gateway.config import PlatformSettings

log = logging.getLogger("hermes.gateway.platforms.simplex")

MAX_LEN = 8000
FILE_WAIT = 45.0
REPLY_WAIT = 30.0
CORR_PREFIX = "hermes-"
_TEXT_TYPES = frozenset({"text", "file", "image", "voice", "link", "video"})
_FILE_TYPES = frozenset({"image", "file", "voice"})
_INCOMPLETE = frozenset({"rcvInvitation", "rcvAccepted", "rcvProgress"})
_FAILED = frozenset({"rcvCancelled", "rcvAborted"})
_IMAGE_EXTS = frozenset({".jpg", ".jpeg", ".png", ".gif", ".webp"})
_AUDIO_EXTS = frozenset({".mp3", ".wav", ".ogg", ".m4a", ".aac", ".opus"})
_VOICE_EXTS = frozenset({".ogg", ".mp3", ".wav", ".m4a", ".opus"})
_KEEP = 200


@dataclass(frozen=True, slots=True)
class Policy:
    """What decides which chat items are messages: the allowed groups (`*` for any) and the
    daemon's files folder."""

    groups: frozenset[str] = frozenset()
    files_folder: str = ""


def _mapping(value: object) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _name(record: dict[str, Any], profile: str) -> str:
    return str(record.get("localDisplayName") or _mapping(record.get(profile)).get("displayName") or "")


def transfer_key(item: dict[str, Any], file_id: object) -> str:
    """A received file's transfer, scoped by its conversation (file ids may repeat across chats)."""
    info = _mapping(item.get("chatInfo"))
    if info.get("type") == "group":
        return f"group:{_mapping(info.get('groupInfo')).get('groupId', '')}:{file_id}"
    if info.get("type") == "direct":
        return f"direct:{_mapping(info.get('contact')).get('contactId', '')}:{file_id}"
    return f":{file_id}"


def rooted(path: str, files_folder: str) -> str:
    """A daemon path as one this host can open: relative ones are under its `--files-folder`. The
    path is the daemon's, so both POSIX and Windows absolute forms pass through."""
    if not path or posixpath.isabs(path) or ntpath.isabs(path) or not files_folder:
        return path
    return posixpath.join(files_folder, path)


def _media(item: dict[str, Any], policy: Policy, voice_seconds: object) -> tuple[MediaRef, ...]:
    file = _mapping(_mapping(item.get("chatItem")).get("file"))
    if not file:
        return ()
    path = str(_mapping(file.get("fileSource")).get("filePath") or "")
    name = str(file.get("fileName") or "")
    file_id = file.get("fileId")
    status = str(_mapping(file.get("fileStatus")).get("type") or "")
    ready = bool(path) and status not in _INCOMPLETE
    if not ready and (file_id is None or status in _FAILED):
        return ()
    ext = (Path(path).suffix or Path(name).suffix).lower()
    mime = (f"image/{ext[1:]}" if ext in _IMAGE_EXTS else f"audio/{ext[1:]}" if ext in _AUDIO_EXTS
            else "application/octet-stream")
    kind = MediaKind.VOICE if ext in _AUDIO_EXTS else MediaKind.IMAGE if ext in _IMAGE_EXTS else MediaKind.DOCUMENT
    ref = json.dumps({"id": file_id, "key": transfer_key(item, file_id),
                      "path": rooted(path, policy.files_folder) if ready else ""})
    size = file.get("fileSize")
    seconds = voice_seconds if kind is MediaKind.VOICE and isinstance(voice_seconds, int | float) else None
    return (MediaRef(kind, ref, mime, name or None, size if isinstance(size, int) else None,
                     float(seconds) if seconds else None),)


def _when(meta: dict[str, Any]) -> float:
    raw = meta.get("itemTs") or meta.get("createdAt")
    try:
        return datetime.fromisoformat(str(raw)).timestamp() if raw else time.time()
    except ValueError:
        return time.time()


def _where(info: dict[str, Any], direction: dict[str, Any], policy: Policy) -> tuple[ChatRef, Sender] | None:
    if info.get("type") == "direct":
        contact = _mapping(info.get("contact"))
        contact_id, name = str(contact.get("contactId", "")), _name(contact, "profile")
        return (ChatRef("simplex", ids.chat_id(contact_id), ChatType.DM, name=name or None),
                Sender(ids.user_id(contact_id) if contact_id else None, name or None))
    if info.get("type") != "group":
        return None
    group = _mapping(info.get("groupInfo"))
    group_id = str(group.get("groupId", ""))
    if not policy.groups or ("*" not in policy.groups and group_id not in policy.groups):
        return None
    member = _mapping(direction.get("groupMember"))
    member_id, chat = str(member.get("memberId", "")), f"group:{group_id}"
    return (ChatRef("simplex", ids.chat_id(chat), ChatType.GROUP, name=_name(group, "groupProfile") or chat),
            Sender(ids.user_id(member_id) if member_id else None, _name(member, "memberProfile") or None))


def translate(item: dict[str, Any], policy: Policy) -> Inbound | None:
    """One chat item of a `newChatItems` event as a message, or None when it is not one for the bot."""
    data = _mapping(item.get("chatItem"))
    direction = _mapping(data.get("chatDir"))
    content = _mapping(data.get("content"))
    message = _mapping(content.get("msgContent"))
    if direction.get("type") in ("directSnd", "groupSnd") or content.get("type") != "rcvMsgContent":
        return None
    kind = str(message.get("type") or "")
    text = str(message.get("text") or "") if kind in _TEXT_TYPES else ""
    if not text and kind not in _FILE_TYPES:
        return None
    where = _where(_mapping(item.get("chatInfo")), direction, policy)
    if where is None or not where[1].id:
        return None
    meta = _mapping(data.get("meta"))
    item_id = meta.get("itemId")
    message_id = (str(item_id) if item_id is not None else
                  "h" + hashlib.sha256(json.dumps(item, sort_keys=True).encode()).hexdigest()[:24])
    return Inbound(chat=where[0], sender=where[1], message_id=ids.platform_message_id(message_id), text=text,
                   at=_when(meta),
                   media=_media(item, policy, message.get("duration")))


def send_command(chat_id: str, items: list[dict[str, Any]]) -> str:
    """`/_send` addressed by id (`@name` and `#name` are display-name lookups the daemon drops
    silently when they do not resolve); JSON keeps the text intact."""
    target = f"#{chat_id[6:]}" if chat_id.startswith("group:") else f"@{chat_id}"
    return f"/_send {target} json {json.dumps(items)}"


class SimplexAdapter:
    def __init__(self, url: str, policy: Policy, *, auto_accept: bool, batch_delay: float) -> None:
        self.url = url
        self.policy = policy
        self.auto_accept = auto_accept
        delay = max(batch_delay, 0.0)
        self.caps = AdapterCaps(max_len=MAX_LEN, settle=Settle(delay, 320, delay, 1024, delay, delay),
                                files=frozenset(MediaKind) - {MediaKind.STICKER}, image_links=ImageLinks.FILE)
        self._ws: Any = None
        self._serial = itertools.count(1)
        self._replies: dict[str, asyncio.Future[dict[str, Any]]] = {}
        self._waiting: dict[str, asyncio.Future[str]] = {}
        self._landed: OrderedDict[str, str] = OrderedDict()
        self._closing = False
        self._warned = False

    async def connect(self) -> Identity:
        from websockets.asyncio.client import connect
        from websockets.exceptions import InvalidURI

        self._closing = False
        try:
            self._ws = await connect(self.url, open_timeout=10, ping_interval=20, ping_timeout=20, close_timeout=10,
                                     max_size=None)
        except InvalidURI:
            raise Fatal(f"SIMPLEX_WS_URL {self.url!r} is not a WebSocket URL") from None
        except (OSError, TimeoutError) as error:
            raise ConnectionError(f"cannot reach the simplex-chat daemon at {self.url}: {error}") from None
        return Identity(self.url, self.url)

    async def listen(self, sink: Sink) -> None:
        items: asyncio.Queue[dict[str, Any] | None] = asyncio.Queue()
        reader = asyncio.ensure_future(self._read(self._ws, items))
        try:
            while (item := await items.get()) is not None:
                inbound = translate(item, self.policy)
                if inbound is not None:
                    self._warn_relative(inbound)
                    await sink(inbound)
        finally:
            reader.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await reader
            self._fail_pending()
        if not self._closing:
            raise ConnectionError("the simplex-chat daemon closed the WebSocket")

    async def _read(self, ws: Any, items: asyncio.Queue[dict[str, Any] | None]) -> None:
        """Every frame: replies and file completions are settled here, chat items queued for the
        sink (which may be waiting on a completion this loop must still read)."""
        from websockets.exceptions import ConnectionClosed

        try:
            async for raw in ws:
                try:
                    event = json.loads(raw)
                except ValueError:
                    continue
                if isinstance(event, dict):
                    for item in await self._event(event):
                        items.put_nowait(item)
        except ConnectionClosed as closed:
            log.info("simplex: the daemon closed the WebSocket (%s)", closed)
        finally:
            items.put_nowait(None)

    async def _event(self, event: dict[str, Any]) -> list[dict[str, Any]]:
        resp = event["resp"] if isinstance(event.get("resp"), dict) else event
        corr = event.get("corrId")
        if isinstance(corr, str) and corr in self._replies:
            future = self._replies.pop(corr)
            if not future.done():
                future.set_result(resp)
            return []
        if isinstance(corr, str) and corr.startswith(CORR_PREFIX):
            return []
        kind = resp.get("type") or event.get("type")
        if kind == "newChatItems":
            found = resp.get("chatItems") or []
            return [i for i in (found if isinstance(found, list) else [found]) if isinstance(i, dict)]
        if kind == "newChatItem":
            return [resp]
        if kind == "rcvFileComplete":
            self._completed(resp)
        elif kind == "contactRequest" and self.auto_accept:
            request = _mapping(resp.get("contactRequest")).get("contactRequestId")
            if request is not None:
                log.info("simplex: accepting contact request %s", request)
                await self._write(f"/accept {request}")
        return []

    def _completed(self, resp: dict[str, Any]) -> None:
        item = _mapping(resp.get("chatItem"))
        file = _mapping(_mapping(item.get("chatItem")).get("file"))
        transfer = _mapping(resp.get("rcvFileTransfer"))
        file_id = file.get("fileId") if file.get("fileId") is not None else transfer.get("fileId")
        path = next((str(p) for block in (file, transfer)
                     if (p := _mapping(block.get("fileSource")).get("filePath"))), "")
        if file_id is None or not path:
            return
        path = rooted(path, self.policy.files_folder)
        key = transfer_key(item, file_id) if item.get("chatInfo") else None
        if key is None or key.startswith(":"):   # a completion naming no conversation: match the id alone
            key = next((k for k in self._waiting if k.endswith(f":{file_id}")), f":{file_id}")
        self._landed[key] = path
        while len(self._landed) > _KEEP:
            self._landed.popitem(last=False)
        future = self._waiting.pop(key, None)
        if future is not None and not future.done():
            future.set_result(path)

    def _fail_pending(self) -> None:
        for future in [*self._replies.values(), *self._waiting.values()]:
            if not future.done():
                future.set_exception(ConnectionError("the WebSocket to the simplex-chat daemon closed"))
        self._replies.clear()
        self._waiting.clear()

    def _warn_relative(self, inbound: Inbound) -> None:
        for media in inbound.media:
            path = json.loads(media.ref)["path"]
            if path and not self.policy.files_folder and not (posixpath.isabs(path) or ntpath.isabs(path)) \
                    and not self._warned:
                self._warned = True
                log.warning("simplex: received a relative file path %r but platforms.simplex.extra.files_folder is "
                            "unset; point it at the daemon's --files-folder or the file cannot be opened", path)

    # --- commands --------------------------------------------------------------------------------

    def _corr(self) -> str:
        return f"{CORR_PREFIX}{next(self._serial)}-{int(time.time() * 1000)}"

    async def _write(self, command: str, corr: str | None = None) -> SendResult:
        """One command frame, not waiting for an answer."""
        from websockets.exceptions import ConnectionClosed

        if self._ws is None:
            return SendResult.refused("not connected to the simplex-chat daemon")
        try:
            await self._ws.send(json.dumps({"corrId": corr or self._corr(), "cmd": command}))
        except ConnectionClosed as closed:
            return SendResult.refused(f"the simplex-chat daemon closed the WebSocket ({closed})")
        except Exception as error:
            return SendResult.unknown(f"simplex: {type(error).__name__}: {error}")
        return SendResult.ok(None)

    async def _ask(self, command: str) -> SendResult:
        """One command whose answer is awaited: an error answer is a refusal, none in time unknown."""
        corr = self._corr()
        future: asyncio.Future[dict[str, Any]] = asyncio.get_running_loop().create_future()
        self._replies[corr] = future
        written = await self._write(command, corr)
        if written.outcome.value != "ok":
            self._replies.pop(corr, None)
            return written
        try:
            answer = await asyncio.wait_for(future, REPLY_WAIT)
        except (TimeoutError, ConnectionError) as error:
            self._replies.pop(corr, None)
            return SendResult.unknown(f"simplex: no answer to {command.split(' ', 2)[0]}: {error or 'timeout'}")
        kind = str(answer.get("type") or "")
        if "error" in kind.lower():
            return SendResult.refused(f"simplex: {kind}: {json.dumps(answer)[:300]}")
        return SendResult.ok(None)

    # --- out -------------------------------------------------------------------------------------

    def render(self, text: str) -> str:
        return text

    async def send(self, out: Outbound) -> SendResult:
        chat = out.target.chat.chat_id
        if out.file is not None:
            item = await asyncio.to_thread(_file_item, out.file)
            if isinstance(item, SendResult):
                return item
            return await self._ask(send_command(chat, [item]))
        return await self._write(send_command(chat, [{"msgContent": {"type": "text", "text": out.text}}]))

    async def draft(self, target: ReplyTarget, draft: str, text: str) -> SendResult:
        return SendResult.refused("SimpleX shows no drafts")

    async def edit(self, message_id: PlatformMessageId, out: Outbound) -> SendResult:
        return SendResult.refused("SimpleX messages are not edited here")

    async def delete(self, chat: ChatRef, message_id: PlatformMessageId) -> bool:
        return False

    async def typing(self, chat: ChatRef) -> None:
        return None

    async def react(self, chat: ChatRef, message_id: PlatformMessageId, emoji: str | None) -> None:
        return None

    async def fetch(self, media: MediaRef, limit: int) -> bytes:
        ref = json.loads(media.ref)
        path = str(ref.get("path") or "")
        if not (path and await asyncio.to_thread(_on_disk, path)):
            path = await self._receive(str(ref["key"]), ref.get("id"))
        return await asyncio.to_thread(_read, path, limit)

    async def _receive(self, key: str, file_id: object) -> str:
        """Ask the daemon for a file and wait for it to land (a stalled transfer gives up)."""
        if key in self._landed:
            return self._landed[key]
        future = self._waiting.get(key)
        if future is None:
            future = self._waiting[key] = asyncio.get_running_loop().create_future()
            written = await self._write(f"/freceive {file_id}")
            if written.outcome.value != "ok":
                self._waiting.pop(key, None)
                raise ConnectionError(written.error or "simplex: /freceive not sent")
        try:
            return await asyncio.wait_for(asyncio.shield(future), FILE_WAIT)
        except TimeoutError:
            self._waiting.pop(key, None)
            raise TimeoutError(f"simplex: file {file_id} did not arrive within {FILE_WAIT:.0f} s") from None

    async def resolve(self, out: Outbound) -> SendResult:
        return SendResult.refused("not supported")

    async def register(self, commands: Sequence[Command]) -> None:
        return None

    async def close(self) -> None:
        self._closing = True
        if self._ws is not None:
            with contextlib.suppress(Exception):
                await self._ws.close()


def _on_disk(path: str) -> bool:
    try:
        return os.path.getsize(path) > 0
    except OSError:
        return False


def _read(path: str, limit: int) -> bytes:
    if os.path.getsize(path) > limit:
        raise ValueError(f"the file is larger than {limit} bytes")
    return Path(path).read_bytes()


def _file_item(file: OutFile) -> dict[str, Any] | SendResult:
    """The `/_send` item for a local file: images inline with a thumbnail, audio as a voice note,
    the rest (video included) as a file."""
    path = Path(file.path)
    if not path.is_file():
        return SendResult.refused(f"file not found: {file.path}")
    caption = file.caption or ""
    ext = path.suffix.lower()
    if file.kind is MediaKind.IMAGE:
        shown, thumbnail = _image(path)
        return {"filePath": str(shown), "msgContent": {"type": "image", "image": thumbnail, "text": caption}}
    if file.kind in (MediaKind.VOICE, MediaKind.AUDIO) and ext in _VOICE_EXTS:
        return {"msgContent": {"type": "voice", "text": caption, "duration": 0}, "fileSource": {"filePath": str(path)}}
    return {"filePath": str(path), "msgContent": {"type": "file", "text": caption}}


def _image(path: Path) -> tuple[Path, str]:
    """The image as PNG or JPEG (SimpleX clients show nothing else inline) and its 128 px JPEG
    thumbnail as a data URI (empty when Pillow cannot read it)."""
    shown = path if path.suffix.lower() in (".png", ".jpg", ".jpeg") else path.with_suffix(".png")
    try:
        from PIL import Image

        with Image.open(path) as image:
            if shown != path:
                image.save(shown, "PNG")
            thumb = image.copy()
        thumb.thumbnail((128, 128))
        if thumb.mode not in ("RGB", "L"):
            layer = thumb.convert("RGBA")
            thumb = Image.new("RGB", layer.size, (255, 255, 255))
            thumb.paste(layer, mask=layer.getchannel("A"))
        buffer = io.BytesIO()
        thumb.save(buffer, "JPEG", quality=70)
    except Exception as error:
        log.warning("simplex: image thumbnail unavailable: %s", error)
        return (shown if shown.exists() else path), ""
    return shown, "data:image/jpg;base64," + base64.b64encode(buffer.getvalue()).decode()


def _ids(value: object) -> frozenset[str]:
    return frozenset(part.strip() for part in str(value or "").split(",") if part.strip())


def create(settings: PlatformSettings, home: Home) -> SimplexAdapter:
    extra = settings.extra
    url = str(settings.env("SIMPLEX_WS_URL") or extra.get("ws_url") or "ws://127.0.0.1:5225").strip().rstrip("/")
    accept = settings.env("SIMPLEX_AUTO_ACCEPT")
    auto_accept = (accept.strip().lower() not in ("0", "false", "no", "") if accept is not None
                   else parse_bool(extra.get("auto_accept"), default=True))
    groups = _ids(settings.env("SIMPLEX_GROUP_ALLOWED") or extra.get("group_allowed"))
    try:
        delay = float(settings.env("HERMES_SIMPLEX_TEXT_BATCH_DELAY") or 0.8)
    except ValueError:
        delay = 0.8
    folder = str(extra.get("files_folder") or "").strip()
    if folder == "~" or folder.startswith("~/"):   # written as it is passed to the daemon
        folder = str(account_home(settings.secrets)) + folder[1:]
    log.info("simplex: daemon %s, auto-accept %s, groups %s", url, auto_accept, "enabled" if groups else "disabled")
    return SimplexAdapter(url, Policy(groups, folder), auto_accept=auto_accept, batch_delay=delay)
