"""One bridge event (a JSON object from `GET /messages`) as an `Inbound`, or None where `main` dropped it.

The bridge has already dropped what its mode and policies exclude (other people's chats in self-chat
mode, echoes of our own sends, DMs and groups its `WHATSAPP_DM_POLICY` / `WHATSAPP_GROUP_POLICY`
refuse). Here, as in `main`'s adapter: status and channel broadcasts are dropped; a DM passes when the
DM policy is `pairing`, `allowlist` with the sender listed, or `open` with an allow-all opt-in; a group
passes when its policy is `open`, or `allowlist` with the group listed. In a group a message is
addressed when mentions are not required, the group answers freely, or it is a command, a reply to
the bot, a mention of the bot, or matches a configured wake pattern; the bot's `@number` is taken out
of the text there.

Ids: a DM's chat is the sender's canonical number (`identities.canonical`, `scope_id` "lid" when that
number is a LID so the answer can be addressed), a group keeps its `…@g.us` JID; the sender is always
the canonical number. That gives `main`'s stored session keys, its pairing ids and its allowlist
matching. The message id is WhatsApp's own (`key.id`), the same when WhatsApp delivers it again.
"""

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from hermes.gateway.platforms.whatsapp import identities
from hermes.gateway.types import ChatRef, ChatType, Inbound, MediaKind, MediaRef, Sender, ids

OWNER_PREFIX = "[owner reply] "
_KINDS = {"image": MediaKind.IMAGE, "video": MediaKind.VIDEO, "gif": MediaKind.DOCUMENT, "ptt": MediaKind.VOICE,
          "audio": MediaKind.AUDIO, "document": MediaKind.DOCUMENT, "sticker": MediaKind.STICKER}
_QUOTED_MIME = {"image": "image/jpeg", "video": "video/mp4", "gif": "video/mp4", "audio": "audio/ogg",
                "ptt": "audio/ogg", "document": "application/octet-stream", "sticker": "image/webp"}
_THIRD_PARTY = frozenset({"contact", "contacts", "location", "live_location"})
# The start of an `@kind:` context reference, as the agent reads them: in text the sender did not write
# (a shared contact's card, a place's name) its `@` is made fullwidth so nothing expands.
_REFERENCE = re.compile(r"(?<![\w/])@(?:(?:diff|staged)(?![\w-])|[A-Za-z][\w-]*:(?=\S|$)|(?:diff|staged)\b)")


@dataclass(frozen=True, slots=True)
class Gate:
    """Who may reach the gateway from WhatsApp, and when a group message is for the bot."""

    dm_policy: str = "pairing"
    group_policy: str = "pairing"
    allow: frozenset[str] = frozenset()
    group_allow: frozenset[str] = frozenset()
    open_dms: bool = False
    require_mention: bool = False
    free_chats: frozenset[str] = frozenset()
    patterns: tuple[re.Pattern[str], ...] = ()

    def admits(self, chat_id: str, sender: str, group: bool, session: Path) -> bool:
        if identities.is_broadcast(chat_id):
            return False
        if group:
            if self.group_policy == "allowlist":
                return identities.allowed(chat_id, self.group_allow, session)
            return self.group_policy == "open"
        if not sender.strip():
            return False
        if self.dm_policy == "allowlist":
            return identities.allowed(sender, self.allow, session)
        return self.dm_policy == "pairing" or (self.dm_policy == "open" and self.open_dms)

    def addressed(self, event: Mapping[str, Any], chat_id: str) -> bool:
        if chat_id in self.free_chats or not self.require_mention:
            return True
        body = str(event.get("body") or "")
        return (body.strip().startswith("/") or replies_to_bot(event) or mentions_bot(event)
                or any(pattern.search(body) for pattern in self.patterns))


@dataclass(frozen=True, slots=True)
class Where:
    """The bridge's session dir (its mapping files) and the cache dirs its downloads may sit in."""

    session: Path
    caches: tuple[Path, ...] = field(default_factory=tuple)

    def holds(self, path: Path) -> bool:
        if not path.is_absolute():
            return False
        try:
            resolved = path.resolve()
        except (OSError, ValueError):
            return False
        return any(resolved.is_relative_to(root.resolve()) for root in self.caches)


def bot_ids(event: Mapping[str, Any]) -> set[str]:
    return {found for raw in event.get("botIds") or () if (found := identities.device_free(raw))}


def replies_to_bot(event: Mapping[str, Any]) -> bool:
    quoted = identities.device_free(event.get("quotedParticipant"))
    return bool(quoted) and quoted in bot_ids(event)


def mentions_bot(event: Mapping[str, Any]) -> bool:
    bots = bot_ids(event)
    if not bots:
        return False
    if {found for raw in event.get("mentionedIds") or () if (found := identities.device_free(raw))} & bots:
        return True
    body = str(event.get("body") or "").lower()
    return any(number and number in body for number in (bot.split("@", 1)[0].lower() for bot in bots))


def _without_mention(text: str, event: Mapping[str, Any]) -> str:
    cleaned = text
    for bot in bot_ids(event):
        if number := bot.split("@", 1)[0]:
            cleaned = re.sub(rf"@{re.escape(number)}\b[,:\-]*\s*", "", cleaned)
    return cleaned.strip() or text


def _inert(text: str) -> str:
    starts = [match.start() for match in _REFERENCE.finditer(text)]
    if not starts:
        return text
    chars = list(text)
    for start in starts:
        chars[start] = "\uff20"
    return "".join(chars)


def at(raw: object) -> float:
    """Baileys' `messageTimestamp`: seconds as a number, a numeric string or a `Long` object."""
    if isinstance(raw, bool):
        return 0.0
    if isinstance(raw, int | float):
        return float(raw)
    if isinstance(raw, str):
        try:
            return float(raw)
        except ValueError:
            return 0.0
    if isinstance(raw, Mapping) and isinstance(raw.get("low"), int):
        return float((raw.get("high") or 0) * 2**32 + (raw["low"] & 0xFFFFFFFF))
    return 0.0


def _media(event: Mapping[str, Any], where: Where) -> tuple[MediaRef, ...]:
    found: list[MediaRef] = []
    kind = _KINDS.get(str(event.get("mediaType") or ""), MediaKind.DOCUMENT)
    mime = str(event.get("mime") or "") or None
    name = str(event.get("fileName") or "") or None
    if event.get("hasMedia"):
        for path in _paths(event.get("mediaUrls"), where):
            found.append(MediaRef(kind, path, mime, name or Path(path).name))
    quoted_type = str(event.get("quotedMediaType") or "")
    if event.get("hasQuotedMessage"):
        for path in _paths(event.get("quotedMediaUrls"), where):
            found.append(MediaRef(_KINDS.get(quoted_type, MediaKind.DOCUMENT), path,
                                  _QUOTED_MIME.get(quoted_type, "application/octet-stream"), Path(path).name))
    return tuple(found)


def _paths(raw: Any, where: Where) -> Sequence[str]:
    """Files the bridge saved; a path outside the cache dirs is refused (a rogue listener on the port
    could name `/etc/passwd`)."""
    if not isinstance(raw, list):
        return ()
    return [path for path in raw if isinstance(path, str)
            and (path.startswith(("http://", "https://")) or where.holds(Path(path)))]


def translate(event: Mapping[str, Any], gate: Gate, where: Where) -> Inbound | None:
    chat_jid = str(event.get("chatId") or "")
    sender_jid = str(event.get("senderId") or event.get("from") or "")
    message_id = str(event.get("messageId") or "")
    group = bool(event.get("isGroup"))
    if not chat_jid or not message_id or not gate.admits(chat_jid, sender_jid, group, where.session):
        return None
    sender = identities.canonical(sender_jid, where.session) or None
    if group:
        chat = ChatRef("whatsapp", ids.chat_id(chat_jid), ChatType.GROUP, name=str(event.get("chatName") or "") or None)
    else:
        number = identities.canonical(chat_jid, where.session)
        chat = ChatRef("whatsapp", ids.chat_id(number), ChatType.DM, name=str(event.get("chatName") or "") or None,
                       scope_id="lid" if identities.is_lid(number, chat_jid, where.session) else None)
    text = str(event.get("body") or "")
    if group:
        text = _without_mention(text, event)
    if str(event.get("mediaType") or "") in _THIRD_PARTY:
        text = _inert(text)
    media = _media(event, where)
    if event.get("mediaType") == "ptt" and media and text.strip().lower() == "[ptt received]":
        text = ""   # the bridge's placeholder for a voice note without words: the audio is the message
    if event.get("fromOwner") and not text.startswith(OWNER_PREFIX):
        text = OWNER_PREFIX + text
    quoted = bool(event.get("hasQuotedMessage"))
    reply_to = event.get("quotedMessageId") if quoted else None
    return Inbound(
        chat=chat, sender=Sender(ids.user_id(sender) if sender is not None else None,
                                 str(event.get("senderName") or "") or None),
        message_id=ids.platform_message_id(message_id),
        text=text, at=at(event.get("timestamp")), media=media,
        reply_to=ids.platform_message_id(str(reply_to)) if reply_to is not None else None,
        reply_text=str(event.get("quotedText") or "").strip() or None,
        reply_own=quoted and replies_to_bot(event),
        addressed=not group or gate.addressed(event, chat_jid))
