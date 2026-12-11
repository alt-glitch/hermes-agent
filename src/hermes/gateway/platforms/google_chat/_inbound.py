"""A Pub/Sub message from Google Chat, as `main` read it: what it is, and the `Inbound` it becomes.

Three envelope shapes arrive (`main` accepted all three): a Workspace Add-ons event
(`chat.messagePayload`), a native Chat event (`{type: MESSAGE, message, space}`; other types are
dropped), and a relay's flat record (`event_type`, `sender_email`, `text`, `thread_name`, `space_name`,
`space_type`, `sender_type`) whose sender gets a stable surrogate id. A `membership` event names the
bot's own `users/<id>` when it is added; a `widget`/`card` event is acknowledged and dropped, as `main`
did (card presses never acted there). A message from any bot is dropped.

Session shape (`main`'s keys): the chat is the space, a DM when its type says so; the sender is their
email, with `users/<id>` as the id that keys their session. Every message in a space sits in a thread.
In a group space the thread is the conversation. In a DM Chat opens a thread for each top-level
message, so `main` counted messages per thread on disk (`google_chat_thread_counts.json`): the first
message of a thread is the DM's main flow (no thread, answered top-level), a later one is a side
thread the user opened on purpose (its own session, answered in it). The bot's own posts count too,
so a user's "reply in thread" under an answer is a side thread.
"""
from __future__ import annotations

import datetime as dt
import json
import logging
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from hermes.core.fs import Corrupt, atomic_write, read_json
from hermes.gateway.types import ChatRef, ChatType, Inbound, MediaKind, MediaRef, Sender, ids

log = logging.getLogger("hermes.gateway.platforms.google_chat")

PLATFORM = "google_chat"
_DM_TYPES = frozenset({"DIRECT_MESSAGE", "DM"})
_KINDS = (("image/", MediaKind.IMAGE), ("audio/", MediaKind.AUDIO), ("video/", MediaKind.VIDEO))


@dataclass(frozen=True, slots=True)
class Joined:
    """The bot was added to a space; `bot` is its `users/<id>` when the event names it."""

    bot: str | None


@dataclass(frozen=True, slots=True)
class Message:
    message: Mapping[str, Any]
    space: Mapping[str, Any]


type Event = Joined | Message | None


def event_of(envelope: Mapping[str, Any], ce_type: str) -> Event:
    """What one decoded Pub/Sub payload is; None for whatever is acknowledged and dropped."""
    if "membership" in ce_type or "MEMBERSHIP" in ce_type:
        payload = _map(_map(envelope.get("chat")).get("membershipPayload"))
        member = _map(_map(payload.get("membership")).get("member"))
        if "created" in ce_type and member.get("type") == "BOT" and member.get("name"):
            return Joined(str(member["name"]))
        return Joined(None) if "created" in ce_type else None
    if "widget" in ce_type or "card" in ce_type.lower():
        return None
    found = _message(envelope)
    if found is None or _map(found.message.get("sender")).get("type") == "BOT":
        return None
    return found


def _message(envelope: Mapping[str, Any]) -> Message | None:
    wrapped = _map(_map(envelope.get("chat")).get("messagePayload"))
    if wrapped:
        message = _map(wrapped.get("message"))
        return Message(message, _map(wrapped.get("space")) or _map(message.get("space")))
    if isinstance(envelope.get("message"), dict):
        if envelope.get("type", "") != "MESSAGE":
            return None
        message = envelope["message"]
        return Message(message, _map(envelope.get("space")) or _map(message.get("space")))
    if "event_type" in envelope or "sender_email" in envelope:
        return _relayed(envelope)
    return None


def _relayed(envelope: Mapping[str, Any]) -> Message | None:
    if envelope.get("event_type", "MESSAGE") != "MESSAGE":
        return None
    email = str(envelope.get("sender_email") or "").strip()
    text = str(envelope.get("text") or "")
    kind = str(envelope.get("sender_type") or "HUMAN").strip().upper()
    surrogate = (email or "unknown").replace("@", "_at_").replace(".", "_")
    message: dict[str, Any] = {
        "name": str(envelope.get("message_name") or ""),
        "sender": {"name": f"users/relay-{surrogate}", "email": email,
                   "displayName": envelope.get("sender_display_name") or email or "Unknown",
                   "type": kind if kind in ("HUMAN", "BOT") else "HUMAN"},
        "text": text, "argumentText": text}
    if envelope.get("thread_name"):
        message["thread"] = {"name": envelope["thread_name"]}
    return Message(message, {"name": str(envelope.get("space_name") or ""),
                             "spaceType": envelope.get("space_type", "SPACE")})


class ThreadCounts:
    """`google_chat_thread_counts.json`: `{space: {thread: messages seen}}`, written through."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self._counts: dict[str, dict[str, int]] = {}

    def load(self) -> None:
        raw = read_json(self.path)
        if isinstance(raw, Corrupt):
            log.warning("google_chat: thread-count store at %s is corrupt; starting fresh", self.path)
        self._counts = {}
        for space, threads in (raw.items() if isinstance(raw, dict) else ()):
            if isinstance(space, str) and isinstance(threads, dict):
                clean = {t: n for t, n in threads.items() if isinstance(t, str) and type(n) is int}
                if clean:
                    self._counts[space] = clean

    def bump(self, space: str, thread: str) -> int:
        """Count one more message in *thread*; the count before it."""
        threads = self._counts.setdefault(space, {})
        before = threads.get(thread, 0)
        threads[thread] = before + 1
        self._save()
        return before

    def undo(self, space: str, thread: str) -> None:
        """Take back a `bump` for a message that was not admitted, so its redelivery reads the same."""
        threads = self._counts.get(space, {})
        if threads.get(thread, 0) > 0:
            threads[thread] -= 1
            self._save()

    def _save(self) -> None:
        try:
            atomic_write(self.path, json.dumps(self._counts, separators=(",", ":")))
        except OSError as error:
            log.warning("google_chat: could not persist the thread-count store at %s: %s", self.path, error)


@dataclass(frozen=True, slots=True)
class Translated:
    inbound: Inbound
    email: str             # the sender's email, lowercased: whose OAuth token uploads files here
    counted: str | None    # the thread `ThreadCounts.bump` counted, to undo when not admitted


def translate(found: Message, counts: ThreadCounts, published: float, delivery: str) -> Translated:
    """*published* is the delivery's time, used when Chat gave none; *delivery* is the id of a message
    without a name (a relay's): `pubsub:<message id>`, stable across Pub/Sub's redeliveries."""
    message, space = found.message, found.space
    space_name = str(space.get("name") or "")
    space_type = str(space.get("type") or space.get("spaceType") or "").upper()
    thread_name = str(_map(message.get("thread")).get("name") or "") or None
    sender = _map(message.get("sender"))
    email, name = str(sender.get("email") or ""), str(sender.get("name") or "")
    dm = space_type in _DM_TYPES
    text = str(message.get("argumentText") or message.get("text") or "").strip()
    command = str(_map(message.get("slashCommand")).get("commandId") or "")
    if command and not text.startswith("/"):
        text = f"/cmd_{command} {text}".strip()
    counted = thread_name if thread_name and space_name else None
    before = counts.bump(space_name, counted) if counted else 0
    thread = (thread_name if before > 0 else None) if dm else thread_name
    chat = ChatRef(PLATFORM, ids.chat_id(space_name), ChatType.DM if dm else ChatType.GROUP,
                   thread_id=ids.thread_id(thread) if thread is not None else None,
                   name=str(space.get("displayName") or space.get("name") or "") or None)
    who = Sender(ids.user_id(email or name) if email or name else None,
                 str(sender.get("displayName") or email or name) or None, ids.user_id(name) if name else None)
    ident = ids.platform_message_id(str(message.get("name") or "") or delivery)
    inbound = Inbound(chat, who, ident, text, stamp(message.get("createTime"), published),
                      media=tuple(media for item in message.get("attachment") or () if (media := _media(item))))
    return Translated(inbound, email.strip().lower(), counted)


def _media(item: object) -> MediaRef | None:
    """An attachment `fetch` can read: Chat's own upload (`attachmentDataRef`) or its download URI. A
    Drive file shared through the picker has neither for a bot and is skipped, as `main` skipped it."""
    if not isinstance(item, dict):
        return None
    resource = str(_map(item.get("attachmentDataRef")).get("resourceName") or "")
    uri = str(item.get("downloadUri") or "")
    if (item.get("source") == "DRIVE_FILE" and not resource) or not (resource or uri):
        return None
    mime = str(item.get("contentType") or "")
    kind = next((kind for prefix, kind in _KINDS if mime.startswith(prefix)), MediaKind.DOCUMENT)
    name = str(item.get("contentName") or str(item.get("name") or "").rsplit("/", 1)[-1]) or None
    return MediaRef(kind, json.dumps([resource, uri]), mime or None, name)


def stamp(value: object, fallback: float) -> float:
    """An RFC 3339 time (Chat writes nanoseconds) as epoch seconds."""
    if not isinstance(value, str) or not value:
        return fallback
    head, _, rest = value.rstrip("Z").partition(".")
    fraction = "".join(c for c in rest if c.isdigit())[:6]
    try:
        moment = dt.datetime.fromisoformat(head)
    except ValueError:
        return fallback
    moment = moment if moment.tzinfo else moment.replace(tzinfo=dt.UTC)
    return moment.timestamp() + (int(fraction.ljust(6, "0")) / 1e6 if fraction else 0.0)


def _map(value: object) -> Mapping[str, Any]:
    return value if isinstance(value, dict) else {}
