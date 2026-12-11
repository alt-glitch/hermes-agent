"""A sidecar event as the gateway's `Inbound`, the way `main`'s Photon adapter read it.

An event is `{messageId, space: {id, type: dm|group, phone}, sender: {id}, content, timestamp}`.
The space id is the chat (a DM's `any;-;+1555...`, a group's GUID); the sender is the sender id,
else the space's phone, else the space. Content: `text`; `attachment`/`voice` with the bytes inline
as base64 (`(attachment)`/`(voice)` with the file, or a `[Photon ... received: ...]` marker when the
sidecar sent none); `richlink` (title, summary, URL); `group` (its parts, joined); `reply` (the inner
content, quoting its target); `reaction` (only on our own messages, as `reaction:added:<emoji>`);
`poll_option` (a chosen option, as its title); `read` receipts and the U+FFFC placeholder are not
messages. iMessage sends preview art right after a link: those attachments are dropped for 30 s
after a link-only message in the chat. With `require_mention`, a group message is for the bot only
when it matches a wake word, which is then stripped.
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import json
import logging
import re
import time
from collections import OrderedDict
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from hermes.gateway.types import ChatRef, ChatType, Inbound, MediaKind, MediaRef, Sender, ids

log = logging.getLogger("hermes.gateway.platforms.photon")

WAKE_WORDS = (r"(?<![\w@])@?hermes\s+agent\b[,:\-]?", r"(?<![\w@])@?hermes\b[,:\-]?")
PREVIEW_SECONDS = 30.0
PREVIEW_MARK = ".pluginpayloadattachment"
_URL_ONLY = re.compile(r"https?://\S+", re.IGNORECASE)
_DM_GUID = re.compile(r"^any;-;(\+\d{6,})$")
_KEEP = 1000


@dataclass(frozen=True, slots=True)
class Gate:
    require_mention: bool = False
    patterns: tuple[re.Pattern[str], ...] = ()


@dataclass
class Memory:
    """What one connection remembers: the messages we sent (any chat) and their text by chat (for a
    reply that quotes one; a DM's `any;-;+1555...` and its bare number are one chat), and when each
    chat last sent a bare link (to drop its preview art)."""

    sent: OrderedDict[str, None] = field(default_factory=OrderedDict)
    texts: OrderedDict[tuple[str, str], str] = field(default_factory=OrderedDict)
    links: dict[str, float] = field(default_factory=dict)

    def sent_one(self, chat_id: str, message_id: str | None, text: str) -> None:
        if not message_id:
            return
        self.sent[message_id] = None
        self.texts[(chat_key(chat_id), message_id)] = text
        for table in (self.sent, self.texts):
            while len(table) > _KEEP:
                table.popitem(last=False)

    def text_of(self, chat_id: str, message_id: str) -> str | None:
        return self.texts.get((chat_key(chat_id), message_id))


def chat_key(chat_id: str) -> str:
    found = _DM_GUID.match(chat_id)
    return found.group(1) if found else chat_id


@dataclass(frozen=True, slots=True)
class Taken:
    """A message and the inline bytes of its files, by `MediaRef.ref`."""

    inbound: Inbound
    blobs: dict[str, bytes]


def wake_words(raw: object) -> tuple[re.Pattern[str], ...]:
    """Patterns as users write them (a list, a JSON list, comma or line separated); defaults when unset."""
    if raw is None:
        found: list[Any] = list(WAKE_WORDS)
    elif isinstance(raw, str):
        try:
            loaded = json.loads(raw.strip()) if raw.strip() else []
        except ValueError:
            loaded = None
        split = [part.strip() for line in raw.splitlines() for part in line.split(",")]
        found = loaded if isinstance(loaded, list) else split
    else:
        found = raw if isinstance(raw, list) else [raw]
    compiled = []
    for text in (str(p).strip() for p in found):
        if not text:
            continue
        try:
            compiled.append(re.compile(text, re.IGNORECASE))
        except re.error as error:
            log.warning("[photon] Invalid mention pattern %r: %s", text, error)
    return tuple(compiled)


def url_only(text: str) -> str | None:
    candidate = (text or "").strip()
    if not _URL_ONLY.fullmatch(candidate):
        return None
    rest = candidate.split("://", 1)[1]
    return candidate if rest and rest[0] not in "/?#" else None


def _dict(value: object) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _items(content: dict[str, Any]) -> list[dict[str, Any]]:
    return [c for c in (_dict(i).get("content") for i in content.get("items") or []) if isinstance(c, dict)]


def _richlink_text(content: dict[str, Any]) -> str:
    url, title, summary = (str(content.get(k) or "").strip() for k in ("url", "title", "summary"))
    parts = [p for p in (title, summary if summary != title else "", url) if p]
    return "\n".join(parts) if parts else "[Photon rich link received with no URL]"


def _is_voice(payload: dict[str, Any]) -> bool:
    return payload.get("type") == "voice" or (payload.get("type") == "attachment" and (
        str(payload.get("name") or "").lower().endswith(".caf") or payload.get("mimeType") == "audio/x-caf"))


def _is_preview(content: dict[str, Any]) -> bool:
    def art(payload: dict[str, Any]) -> bool:
        return payload.get("type") == "attachment" and any(
            PREVIEW_MARK in str(payload.get(k) or "").lower() for k in ("name", "id"))
    if art(content):
        return True
    items = content.get("items") or []
    parts = _items(content)
    return content.get("type") == "group" and bool(items) and len(parts) == len(items) and all(map(art, parts))


def _link_of(content: dict[str, Any]) -> str | None:
    kind = content.get("type")
    if kind in ("text", "richlink"):
        return url_only(str(content.get("text" if kind == "text" else "url") or ""))
    if kind == "group":
        return next((u for u in map(_link_of, _items(content)) if u), None)
    return None


def _gate_text(content: dict[str, Any]) -> str:
    kind = content.get("type")
    if kind == "text":
        return str(content.get("text") or "")
    if kind == "richlink":
        return _richlink_text(content)
    if kind == "group":
        return "\n".join(p for p in map(_gate_text, _items(content)) if p)
    return ""


def _media(payload: dict[str, Any], ref: str) -> tuple[MediaRef | None, bytes | None, str]:
    """A file payload as a `MediaRef` and its bytes, or None and the marker `main` wrote instead."""
    voice = _is_voice(payload)
    name = str(payload.get("name") or "") or None
    mime = str(payload.get("mimeType") or "")
    data: bytes | None = None
    if payload.get("data"):
        try:
            data = base64.b64decode(str(payload["data"]), validate=False)
        except (ValueError, binascii.Error):
            data = None
    if data is None:
        duration = payload.get("duration")
        extra = f", duration: {duration}s" if isinstance(duration, int | float) else ""
        label, shown = ("voice", name or "voice") if voice else ("attachment", name or "(unnamed)")
        return None, None, f"[Photon {label} received: {shown} ({mime or 'unknown MIME'}{extra})]"
    lowered = mime.lower()
    if voice:
        kind = MediaKind.VOICE
        if not lowered.startswith("audio/"):
            mime = "audio/x-caf" if str(name or "").lower().endswith(".caf") else "audio/mp4"
    else:
        kind = (MediaKind.IMAGE if lowered.startswith("image/") else MediaKind.VIDEO if lowered.startswith("video/")
                else MediaKind.AUDIO if lowered.startswith("audio/") else MediaKind.DOCUMENT)
    duration = payload.get("duration")
    return (MediaRef(kind, ref, mime or "application/octet-stream", name, len(data),
                     float(duration) if isinstance(duration, int | float) else None), data, "")


def content_of(content: dict[str, Any], message_id: str) -> tuple[str, list[MediaRef], dict[str, bytes]]:
    """The text the model reads and the files of one content payload."""
    kind = content.get("type")
    if kind == "text":
        return str(content.get("text") or ""), [], {}
    if kind == "richlink":
        return _richlink_text(content), [], {}
    if kind in ("attachment", "voice"):
        ref, data, marker = _media(content, f"{message_id}#0")
        if ref is None or data is None:
            return marker, [], {}
        return ("(voice)" if _is_voice(content) else "(attachment)"), [ref], {ref.ref: data}
    if kind == "group":
        parts: list[str] = []
        refs: list[MediaRef] = []
        blobs: dict[str, bytes] = {}
        for index, item in enumerate(_items(content)):
            item_kind = item.get("type")
            if item_kind in ("attachment", "voice"):
                ref, data, marker = _media(item, f"{message_id}#{index}")
                if ref is not None and data is not None:
                    refs.append(ref)
                    blobs[ref.ref] = data
                else:
                    parts.append(marker)
            elif item_kind == "text":
                parts.append(str(item.get("text") or ""))
            elif item_kind == "richlink":
                parts.append(_richlink_text(item))
            elif item_kind:
                parts.append(f"[Photon content type not handled: {item_kind}]")
        text = "\n".join(p for p in parts if p).strip()
        return text or ("(attachment)" if refs else "[Photon empty group received]"), refs, blobs
    return f"[Photon content type not handled: {kind}]", [], {}


def _when(raw: object) -> float:
    try:
        return datetime.fromisoformat(str(raw)).timestamp() if raw else time.time()
    except ValueError:
        return time.time()


def _strip_wake(text: str, gate: Gate) -> str:
    stripped = text.lstrip() if text else ""
    for match in filter(None, (pattern.match(stripped) for pattern in gate.patterns)):
        return stripped[match.end():].lstrip(" ,:-") or text
    return text


def translate(event: dict[str, Any], gate: Gate, memory: Memory, *, now: float | None = None) -> Taken | None:
    """One sidecar event as a message for the gateway, or None when it is not one."""
    space, content = _dict(event.get("space")), _dict(event.get("content"))
    space_id = str(space.get("id") or "")
    if not space_id:
        return None
    message_id = str(event.get("messageId") or "") or "h" + hashlib.sha256(
        json.dumps(event, sort_keys=True).encode()).hexdigest()[:24]
    group = space.get("type") == "group"
    sender_id = str(_dict(event.get("sender")).get("id") or space.get("phone") or space_id)
    chat = ChatRef("photon", ids.chat_id(space_id), ChatType.GROUP if group else ChatType.DM, name=space_id)
    base = Inbound(chat=chat, sender=Sender(ids.user_id(sender_id), sender_id),
                   message_id=ids.platform_message_id(message_id), text="",
                   at=_when(event.get("timestamp")))
    reply: dict[str, Any] = {}
    inner = _dict(content.get("content"))
    if content.get("type") == "reply" and inner.get("type") not in (None, "unknown"):
        target = str(content.get("targetMessageId") or "") or None
        stored = memory.text_of(space_id, target) if target and not content.get("targetText") else None
        own = content.get("targetDirection") == "outbound" or (target in memory.sent) or stored is not None
        reply = {"reply_to": target, "reply_text": content.get("targetText") or stored, "reply_own": own}
        content = inner
    kind = content.get("type")
    if kind in ("read", "read_receipt"):
        return None
    if kind == "reaction":
        target = str(content.get("targetMessageId") or "") or None
        if not (content.get("targetDirection") == "outbound" or target in memory.sent):
            return None
        return Taken(_with(base, text=f"reaction:added:{content.get('emoji') or ''}", reply_to=target,
                           reply_text=content.get("targetText") or None, reply_own=True), {})
    if kind == "text" and str(content.get("text") or "").strip() == "￼":
        return None
    moment = time.monotonic() if now is None else now
    if _is_preview(content) and moment - memory.links.get(space_id, -1e18) <= PREVIEW_SECONDS:
        return None
    if kind == "poll_option":
        choice = str(content.get("title") or "").strip()
        return Taken(_with(base, text=choice, **reply), {}) if content.get("selected") is not False and choice else None
    gated = group and gate.require_mention
    if gated and not any(p.search(_gate_text(content)) for p in gate.patterns if _gate_text(content)):
        return Taken(_with(base, text=_gate_text(content), addressed=False, **reply), {})
    text, refs, blobs = content_of(content, message_id)
    if gated:
        text = _strip_wake(text, gate)
    if _link_of(content) or url_only(text):
        memory.links[space_id] = moment
    return Taken(_with(base, text=text, media=tuple(refs), **reply), blobs)


def _with(base: Inbound, **changes: Any) -> Inbound:
    from dataclasses import replace

    return replace(base, **changes)
