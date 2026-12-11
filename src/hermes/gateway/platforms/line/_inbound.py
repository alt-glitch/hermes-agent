"""LINE webhook events read once: the signature, who may talk, and each message as an `Inbound`.

A webhook body is signed with the channel secret (`X-Line-Signature`: base64 HMAC-SHA256 of the raw
body). Each event names its source: a user (`U…`, a DM), a group (`C…`) or a multi-person room
(`R…`); LINE's three allowlists gate them before the gateway sees anything, as on `main`
(`LINE_ALLOWED_USERS`, `_GROUPS`, `_ROOMS`, or `LINE_ALLOW_ALL_USERS`). A message's id is LINE's
message id, which a redelivered webhook repeats. Pictures, voice clips, videos and files become
`[image]`, `[audio]`, `[video]`, `[file]` with the file fetched later; stickers and locations become
a bracketed line whose `@` cannot start a context reference (the sender did not write those words).
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import mimetypes
import re
import time
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from hermes.core.secret import Secret
from hermes.gateway.types import ChatRef, ChatType, Inbound, MediaKind, MediaRef, Sender, ids

_SOURCES = {"user": ("userId", ChatType.DM), "group": ("groupId", ChatType.GROUP), "room": ("roomId", ChatType.ROOM)}
_MEDIA = {"image": (MediaKind.IMAGE, "image/jpeg", ".jpg"), "audio": (MediaKind.VOICE, "audio/mp4", ".m4a"),
          "video": (MediaKind.VIDEO, "video/mp4", ".mp4"), "file": (MediaKind.DOCUMENT, None, ".bin")}
# The start of an `@kind:` context reference as the agent reads them.
_REFERENCE = re.compile(r"(?<![\w/])@(?:(?:diff|staged)(?![\w-])|[A-Za-z][\w-]*:(?=\S|$)|(?:diff|staged)\b)")
_FULLWIDTH_AT = chr(0xFF20)
_STRIP = (
    (re.compile(r"```[a-zA-Z0-9_+-]*\n?(.*?)```", re.DOTALL), lambda m: m.group(1).rstrip("\n")),
    (re.compile(r"`([^`]+)`"), r"\1"),
    (re.compile(r"\[([^\]]+)\]\((https?://[^\s)]+)\)"), lambda m: f"{m.group(1)} ({m.group(2)})"),
    (re.compile(r"\*\*(.+?)\*\*"), r"\1"),
    (re.compile(r"(?<!\*)\*(?!\s)(.+?)(?<!\s)\*(?!\*)"), r"\1"),
    (re.compile(r"^#{1,6}\s+", re.MULTILINE), ""),
    (re.compile(r"^[\s]*[-*+]\s+", re.MULTILINE), "• "),
)


def plain(text: str) -> str:
    """Markdown LINE would show literally, removed: code keeps its content, `[label](url)` becomes
    `label (url)` (LINE links bare URLs only), list markers become `•`."""
    for pattern, replacement in _STRIP:
        text = pattern.sub(replacement, text)  # type: ignore[arg-type]
    return text


def signed(body: bytes, signature: str, secret: Secret) -> bool:
    if not signature or not secret:
        return False
    expected = base64.b64encode(hmac.new(secret.reveal().encode(), body, hashlib.sha256).digest()).decode()
    return hmac.compare_digest(signature.encode(), expected.encode())


@dataclass(frozen=True, slots=True)
class Gate:
    allow_all: bool = False
    users: frozenset[str] = frozenset()
    groups: frozenset[str] = frozenset()
    rooms: frozenset[str] = frozenset()

    def admits(self, source: Mapping[str, Any]) -> bool:
        if self.allow_all:
            return True
        kind = source.get("type")
        key = {"user": ("userId", self.users), "group": ("groupId", self.groups), "room": ("roomId", self.rooms)}
        if kind not in key:
            return False
        field, allowed = key[kind]
        return bool(source.get(field)) and source.get(field) in allowed


def as_map(value: object) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def chat_of(source: Mapping[str, Any]) -> ChatRef:
    kind = _SOURCES.get(str(source.get("type") or ""))
    if kind is None:
        return ChatRef("line", ids.chat_id(""), ChatType.DM)   # no source: an event nobody can be answered in
    chat = str(source.get(kind[0]) or "")
    return ChatRef("line", ids.chat_id(chat), kind[1], name=chat)


def _inert(text: str) -> str:
    return _REFERENCE.sub(lambda m: _FULLWIDTH_AT + m.group()[1:], text)


def _text(message: Mapping[str, Any]) -> tuple[str, tuple[MediaRef, ...]]:
    kind = str(message.get("type") or "")
    if kind == "text":
        return str(message.get("text") or ""), ()
    if kind in _MEDIA:
        media_kind, mime, extension = _MEDIA[kind]
        name = message.get("fileName") or message.get("file_name")
        if kind == "file":
            mime = mimetypes.guess_type(str(name or f"line_file{extension}"))[0] or "application/octet-stream"
        duration = message.get("duration")
        ref = MediaRef(media_kind, str(message.get("id") or ""), mime, str(name) if name else f"line{extension}",
                       message.get("fileSize") if isinstance(message.get("fileSize"), int) else None,
                       duration / 1000 if isinstance(duration, int | float) else None)
        return f"[{kind}]", (ref,) if ref.ref else ()
    if kind == "sticker":
        words = message.get("keywords")
        return (_inert(f"[sticker: {', '.join(map(str, words))}]") if words else "[sticker]"), ()
    if kind == "location":
        return _inert(f"[location: {message.get('title', '')} {message.get('address', '')}]".strip()), ()
    return f"[unsupported message type: {kind}]", ()


def translate(event: Mapping[str, Any]) -> Inbound | None:
    """A `message` event as an `Inbound` (other event types are the adapter's or nobody's)."""
    if event.get("type") != "message":
        return None
    source, message = as_map(event.get("source")), as_map(event.get("message"))
    chat = chat_of(source)
    user = ids.user_id(str(source.get("userId") or "") or chat.chat_id)
    text, media = _text(message)
    stamp = event.get("timestamp")
    message_id = ids.platform_message_id(str(message.get("id") or event.get("webhookEventId") or ""))
    return Inbound(chat=chat, sender=Sender(user or None, user or None), message_id=message_id, text=text,
                   media=media, at=stamp / 1000 if isinstance(stamp, int | float) else time.time())
