"""A Meta webhook payload as `Inbound` values, kept or dropped where `main` kept or dropped them.

The payload is `{"object": "whatsapp_business_account", "entry": [{"id": <WABA>, "changes": [{"field":
"messages", "value": {"metadata": {...}, "contacts": [...], "messages": [...], "statuses": [...]}}]}]}`.
Only changes for our phone number id (and our WABA, when one is configured) count. A message becomes an
`Inbound` in a DM keyed by the sender's `wa_id` (or business-scoped id), with WhatsApp's own `wamid` as
its id, so Meta's retry of a webhook after a restart is recognised by the gateway's ledger (GD-04).
Dropped: reactions, system notices and payloads Meta cannot render, group-shaped messages, and DMs the
policy refuses. A tap on a button arrives as a message whose text is the button's id (its data).
"""
from __future__ import annotations

import logging
import re
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from hermes.gateway.platforms.whatsapp import _ids
from hermes.gateway.types import ChatRef, ChatType, Inbound, MediaKind, MediaRef, Sender, ids

log = logging.getLogger("hermes.gateway.platforms.whatsapp_cloud")

_MEDIA = {"image": MediaKind.IMAGE, "video": MediaKind.VIDEO, "audio": MediaKind.VOICE, "voice": MediaKind.VOICE,
          "document": MediaKind.DOCUMENT, "sticker": MediaKind.STICKER}
_CONTENTLESS = frozenset({"system", "reaction", "unsupported", "unknown"})
_PHONE = re.compile(r"\+?[\d\s().-]+")
_DIGITS = re.compile(r"[1-9][0-9]{5,14}")
_BSUID = re.compile(r"[A-Z]{2}\.[A-Za-z0-9]{1,128}")
_NOWHERE = Path("/nonexistent-whatsapp-session")   # the Cloud API keeps no LID mapping files


def principal(entry: str) -> str:
    """An allowlist entry as the sender id it names: a phone number as its digits, a business-scoped
    id (`US.abc…`) exactly, anything else as written."""
    bare = entry.split("@", 1)[0].strip()
    if _PHONE.fullmatch(bare) and _DIGITS.fullmatch(digits := re.sub(r"\D", "", bare)):
        return digits
    return bare if _BSUID.fullmatch(bare) else entry.strip()


@dataclass(frozen=True, slots=True)
class Gate:
    """Which DMs reach the gateway: `pairing` all, `allowlist` the listed, `open` all once allow-all is
    opted into, `disabled` none."""

    dm_policy: str = "open"
    allow: frozenset[str] = frozenset()
    open_dms: bool = False

    def admits(self, sender: str) -> bool:
        if not sender.strip():
            return False
        if self.dm_policy == "allowlist":
            listed = {principal(entry) for entry in self.allow}
            if _BSUID.fullmatch(sender):
                return sender in listed or "*" in listed
            return principal(sender) in listed or _ids.allowed(sender, self.allow, _NOWHERE)
        return self.dm_policy == "pairing" or (self.dm_policy == "open" and self.open_dms)


def messages(payload: Mapping[str, Any], phone_id: str, waba_id: str) -> Iterator[
        tuple[dict[str, Any], dict[str, str], dict[str, Any]]]:
    """Each message of the payload meant for this number: (message, names by wa_id, metadata)."""
    if payload.get("object") != "whatsapp_business_account":
        return
    for entry in payload.get("entry") or ():
        for change in (entry.get("changes") or ()) if isinstance(entry, dict) else ():
            value = change.get("value") if isinstance(change, dict) and change.get("field") == "messages" else None
            if not isinstance(value, dict):
                continue
            metadata = value.get("metadata") if isinstance(value.get("metadata"), dict) else {}
            ours = str(metadata.get("phone_number_id") or "").strip() == phone_id and (
                not waba_id or str(entry.get("id") or "").strip() == waba_id)
            if not ours:
                log.log(logging.WARNING if value.get("messages") else logging.DEBUG,
                        "ignoring a signed webhook for waba=%r phone_number_id=%r", entry.get("id"),
                        metadata.get("phone_number_id"))
                continue
            names = {wa_id: str((contact.get("profile") or {}).get("name") or "").strip()
                     for contact in value.get("contacts") or () if isinstance(contact, dict)
                     and (wa_id := str(contact.get("wa_id") or "").strip())}
            for status in value.get("statuses") or ():
                if isinstance(status, dict):
                    log.debug("status %s for %s", status.get("status"), status.get("id"))
            for message in value.get("messages") or ():
                if isinstance(message, dict):
                    yield message, names, metadata


def _text(message: Mapping[str, Any], kind: str) -> str:
    if kind == "text":
        return str((message.get("text") or {}).get("body") or "")
    if kind == "button":
        return str((message.get("button") or {}).get("text") or "")
    if kind == "interactive":
        inner = message.get("interactive") or {}
        tapped = inner.get("button_reply") or inner.get("list_reply") or {}
        return str(tapped.get("id") or tapped.get("title") or "")
    inner = message.get(kind) or {}
    caption = str(inner.get("caption") or "") if isinstance(inner, dict) else ""
    if not caption and kind == "document" and (name := str(inner.get("filename") or "").strip()):
        return f"[Document: {name}]"
    return caption


def _media(message: Mapping[str, Any], kind: str) -> tuple[MediaRef, ...]:
    inner = message.get(kind)
    if kind not in _MEDIA or not isinstance(inner, dict) or not str(inner.get("id") or "").strip():
        return ()
    name = str(inner.get("filename") or "").strip() or None
    return (MediaRef(_MEDIA[kind], str(inner["id"]).strip(), str(inner.get("mime_type") or "") or None, name),)


def translate(message: Mapping[str, Any], names: Mapping[str, str], metadata: Mapping[str, Any],
              gate: Gate) -> Inbound | None:
    kind = str(message.get("type") or "text").lower()
    sender = str(message.get("from") or "").strip()
    wamid = str(message.get("id") or "").strip()
    if kind in _CONTENTLESS or not wamid:
        return None
    if message.get("chat"):
        log.warning("received a group-shaped message (chat=%s, wamid=%s): groups are not supported on the Cloud "
                    "API; dropped. Use the whatsapp (bridge) platform for groups.", message.get("chat"), wamid)
        return None
    if not gate.admits(sender):
        return None
    raw_context = message.get("context")
    context: Mapping[str, Any] = raw_context if isinstance(raw_context, dict) else {}
    quoted = str(context.get("id") or "").strip() or None
    ours = str(metadata.get("display_phone_number") or "").strip()
    name = names.get(sender) or None
    try:
        at = float(message.get("timestamp") or 0)
    except (TypeError, ValueError):
        at = 0.0
    return Inbound(chat=ChatRef("whatsapp_cloud", ids.chat_id(sender), ChatType.DM, name=name or sender),
                   sender=Sender(ids.user_id(sender), name), message_id=ids.platform_message_id(wamid),
                   text=_text(message, kind), at=at, media=_media(message, kind),
                   reply_to=ids.platform_message_id(quoted) if quoted is not None else None,
                   reply_own=bool(quoted and ours) and str(context.get("from") or "").strip() == ours)
