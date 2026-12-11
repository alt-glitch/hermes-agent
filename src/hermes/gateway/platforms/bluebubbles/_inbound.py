"""One BlueBubbles webhook event as an `Inbound`, or why it is not one.

BlueBubbles posts every event it has to the registered URL, in several shapes over its versions:
the message record under `data` (an object, or a list), under `message`, or as the payload itself;
the chat as `chatGuid`, `chat_guid`, the payload's `guid`, or (v1.9 on) `data.chats[0].guid`. Taken:
`new-message`, `message` and `updated-message` events that are not the account's own and not a
tapback. A group (`isGroup`, or `;+;` in the chat guid) with `require_mention` takes only messages
naming a wake word (iMessage has no bot mention), the leading one stripped.

Keys as `main` made them: the chat is the chat guid (`iMessage;-;+15551234567`, `iMessage;+;chat…`)
or, without one, the chat identifier; the sender is the handle's address (phone or email); the
message id is the record's guid, so an `updated-message` for a message already taken is dropped by
the gateway's ledger.
"""
from __future__ import annotations

import hashlib
import json
import logging
import re
import time
import urllib.parse
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from hermes.gateway.types import ChatRef, ChatType, Inbound, MediaKind, MediaRef, Sender, ids

log = logging.getLogger("hermes.gateway.platforms.bluebubbles")

WAKE_WORDS = (r"(?<![\w@])@?hermes\s+agent\b[,:\-]?", r"(?<![\w@])@?hermes\b[,:\-]?")
MESSAGE_EVENTS = frozenset({"new-message", "message", "updated-message"})
TAPBACKS = frozenset({*range(2000, 2006), *range(3000, 3006)})


@dataclass(frozen=True, slots=True)
class Gate:
    require_mention: bool = False
    patterns: tuple[re.Pattern[str], ...] = ()


@dataclass(frozen=True, slots=True)
class Taken:
    """A message to hand on (`inbound`), or the HTTP answer for one that is not (`status`, `error`)."""

    inbound: Inbound | None = None
    status: int = 200
    error: str | None = None


def wake_words(raw: object) -> tuple[re.Pattern[str], ...]:
    """Patterns as users write them (a list, a JSON list, comma or line separated), defaults when unset."""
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
    patterns = []
    for text in (str(p).strip() for p in found):
        if not text:
            continue
        try:
            patterns.append(re.compile(text, re.IGNORECASE))
        except re.error as error:
            log.warning("[bluebubbles] Invalid mention pattern %r: %s", text, error)
    return tuple(patterns)


def parse(body: bytes) -> Any:
    """A webhook body: JSON, else a form whose `payload`/`data`/`message` field holds the JSON."""
    text = body.decode("utf-8", "replace")
    try:
        return json.loads(text)
    except ValueError:
        form = urllib.parse.parse_qs(text)
        field = (form.get("payload") or form.get("data") or form.get("message") or [""])[0]
        return json.loads(field) if field else {}


def _first(*candidates: Any) -> str | None:
    return next((c.strip() for c in candidates if isinstance(c, str) and c.strip()), None)


def _record(payload: Mapping[str, Any]) -> Mapping[str, Any]:
    data = payload.get("data")
    if isinstance(data, Mapping):
        return data
    if isinstance(data, list) and (first := next((i for i in data if isinstance(i, Mapping)), None)):
        return first
    message = payload.get("message")
    return message if isinstance(message, Mapping) else payload


def _where(payload: Mapping[str, Any], record: Mapping[str, Any]) -> tuple[str | None, str | None, str | None]:
    """(chat guid, chat identifier, sender address)."""
    guid = _first(record.get("chatGuid"), payload.get("chatGuid"), record.get("chat_guid"), payload.get("chat_guid"),
                  payload.get("guid"))
    chats = record.get("chats") or []
    if not guid and isinstance(chats, list) and chats and isinstance(chats[0], Mapping):
        guid = chats[0].get("guid") or chats[0].get("chatGuid")
    identifier = _first(record.get("chatIdentifier"), record.get("identifier"), payload.get("chatIdentifier"),
                        payload.get("identifier"))
    handle = record.get("handle")
    sender = (_first(handle.get("address") if isinstance(handle, Mapping) else None, record.get("sender"),
                     record.get("from"), record.get("address")) or identifier or guid)
    if not (guid or identifier) and sender:
        identifier = sender
    return guid, identifier, sender


def _woken(text: str, gate: Gate) -> str | None:
    """The text with its leading wake word removed, or None when it names none."""
    if not text or not any(p.search(text) for p in gate.patterns):
        return None
    stripped = text.lstrip()
    for pattern in gate.patterns:
        if found := pattern.match(stripped):
            return stripped[found.end():].lstrip(" ,:-") or text
    return text


def _voice(item: Mapping[str, Any]) -> bool:
    return str(item.get("mimeType") or "").lower().startswith("audio/") or str(item.get("uti") or "").endswith("caf")


def _media(record: Mapping[str, Any]) -> tuple[MediaRef, ...]:
    found = []
    for item in record.get("attachments") or []:
        if not isinstance(item, Mapping) or not item.get("guid"):
            continue
        mime = str(item.get("mimeType") or "").lower()
        voice = _voice(item)
        if voice and not mime.startswith("audio/"):
            mime = "audio/x-caf"   # a voice memo sent as octet-stream is still audio
        kind = (MediaKind.IMAGE if mime.startswith("image/") else MediaKind.VOICE if voice
                else MediaKind.VIDEO if mime.startswith("video/") else MediaKind.DOCUMENT)
        size = item.get("totalBytes") if isinstance(item.get("totalBytes"), int) else None
        found.append(MediaRef(kind, str(item["guid"]), mime or None, _first(item.get("transferName")), size))
    return tuple(found)


def _fingerprint(chat: str, sender: str, text: str, record: Mapping[str, Any]) -> str:
    """An id for a message that names no guid, the same however and however often it is posted."""
    files = [str(a.get("guid")) for a in record.get("attachments") or [] if isinstance(a, Mapping)]
    seed = json.dumps([chat, sender, text, record.get("dateCreated"), files], default=str)
    return "bb-" + hashlib.sha256(seed.encode()).hexdigest()[:24]


def translate(payload: Any, gate: Gate) -> Taken:
    if not isinstance(payload, Mapping):
        return Taken(status=400, error="invalid payload")
    event = _first(payload.get("type"), payload.get("event")) or ""
    if event and event not in MESSAGE_EVENTS:
        return Taken()
    record = _record(payload)
    if record.get("isFromMe") or record.get("fromMe") or record.get("is_from_me"):
        return Taken()
    if record.get("associatedMessageType") in TAPBACKS and isinstance(record.get("associatedMessageType"), int):
        return Taken()
    text = _first(record.get("text"), record.get("message"), record.get("body")) or ""
    guid, identifier, sender = _where(payload, record)
    group = bool(record.get("isGroup")) or ";+;" in (guid or "")
    if group and gate.require_mention:
        woken = _woken(text, gate)
        if woken is None:
            return Taken()   # not for the bot: answered, never downloaded
        text = woken
    media = _media(record)
    if not text and record.get("attachments"):
        text = "(attachment)"
    if not sender or not (guid or identifier) or not text:
        return Taken(status=400, error="missing message fields")
    created = record.get("dateCreated")
    message_id = (_first(record.get("guid"), record.get("messageGuid"), record.get("id"))
                  or _fingerprint(str(guid or identifier), sender, text, record))
    reply_to = _first(record.get("threadOriginatorGuid"), record.get("associatedMessageGuid"))
    chat = ChatRef("bluebubbles", ids.chat_id(str(guid or identifier)), ChatType.GROUP if group else ChatType.DM,
                   name=identifier or sender)
    return Taken(Inbound(
        chat=chat, sender=Sender(ids.user_id(sender), sender), text=text, media=media,
        message_id=ids.platform_message_id(message_id),
        at=created / 1000 if isinstance(created, int | float) and created > 0 else time.time(),
        reply_to=ids.platform_message_id(reply_to) if reply_to is not None else None))
