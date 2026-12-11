"""One signal-cli envelope as an `Inbound`, or None for what `main` let pass silently.

Taken: a `dataMessage` (or the new `dataMessage` of an `editMessage`) with text or attachments, and,
when signal-cli runs as a linked device of the user's own phone, a `syncMessage.sentMessage` the
user wrote to themselves (Note to Self) or into a group. Dropped: envelopes without a sender, the
account's own envelopes (except those syncs), echoes of our own replies (their timestamps are ours),
stories, receipts, typing and call messages, contentless updates (profile keys, reactions, remote
deletes), and groups not in `SIGNAL_GROUP_ALLOWED_USERS` (group ids; unset = no groups, `*` = all).

Keys as `main` made them: a DM's chat is the sender (phone number when Signal shows one, else the
service id), a group's is `group:<groupId>`; the sender's service id (UUID) is `Sender.id_alt`, so a
group member keeps one session whether Signal shows their number or not. A message's id is its
timestamp (Signal identifies messages by it: quotes and reactions name it); an edit keeps the
original's id with the edit's own timestamp as `edit`.
"""
from __future__ import annotations

import uuid
from collections import OrderedDict
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from hermes.core.text import utf16_len
from hermes.gateway.types import ChatRef, ChatType, Inbound, MediaKind, MediaRef, Sender, ids

MAX_FILE = 100 * 1024 * 1024
PLACEHOLDER = "￼"
_RECENT = 512
_QUOTE_AUTHOR = ("author", "authorNumber", "authorUuid", "authorAci", "authorServiceId", "authorServiceIdString")
_KINDS = (("audio/", MediaKind.VOICE), ("image/", MediaKind.IMAGE), ("video/", MediaKind.VIDEO))


@dataclass(frozen=True, slots=True)
class Policy:
    account: str
    groups: frozenset[str]
    require_mention: bool


@dataclass(slots=True)
class Memory:
    """What the adapter learned while running: the timestamps of the messages it sent (their echoes
    are not messages, and a quote of one is a reply to the bot), who wrote each recent message (a
    reaction names its author), and phone number <-> service id pairs seen in envelopes."""

    sent: OrderedDict[str, None] = field(default_factory=OrderedDict)
    authors: OrderedDict[str, str] = field(default_factory=OrderedDict)
    uuid_of: dict[str, str] = field(default_factory=dict)
    number_of: dict[str, str] = field(default_factory=dict)

    def sent_one(self, timestamp: object) -> None:
        if timestamp:
            _bounded(self.sent, str(timestamp), None)

    def ours(self, timestamp: object) -> bool:
        return bool(timestamp) and str(timestamp) in self.sent

    def learn(self, number: str | None, service_id: str | None) -> None:
        if number and service_id and is_service_id(service_id):
            self.uuid_of[number] = service_id
            self.number_of[service_id] = number


def _bounded[V](table: OrderedDict[str, V], key: str, value: V) -> None:
    table.pop(key, None)
    table[key] = value
    while len(table) > _RECENT:
        table.popitem(last=False)


def is_service_id(value: str) -> bool:
    if value.startswith(("PNI:", "u:")):
        return True
    try:
        uuid.UUID(value)
    except (ValueError, AttributeError, TypeError):
        return False
    return True


def translate(event: Mapping[str, Any], policy: Policy, memory: Memory) -> Inbound | None:
    envelope: Mapping[str, Any] | None = as_map(event.get("envelope", event))
    synced = "syncMessage" in envelope
    if synced:
        envelope = _unsync(envelope, policy, memory)
    if not envelope:
        return None
    sender = envelope.get("sourceNumber") or envelope.get("sourceUuid") or envelope.get("source")
    service_id = envelope.get("sourceUuid") or None
    memory.learn(sender, service_id)
    if not sender or (sender == policy.account and not synced) or envelope.get("storyMessage"):
        return None
    edit = as_map(envelope.get("editMessage"))
    data = as_map(envelope.get("dataMessage") or edit.get("dataMessage"))
    group = as_map(data.get("groupInfo"))
    group_id = group.get("groupId")
    if not data or (group_id and not (policy.groups and ("*" in policy.groups or group_id in policy.groups))):
        return None
    text = _mentions(str(data.get("message") or ""), data.get("mentions"))
    addressed = True
    if group_id:
        addressed, text = _gate(text, data.get("mentions"), policy, memory)
    media = tuple(_media(data.get("attachments")))
    if not text.strip() and not media:
        return None
    sent_at = data.get("timestamp") or envelope.get("timestamp") or 0
    message_id = str(edit.get("targetSentTimestamp") or sent_at)
    _bounded(memory.authors, message_id, str(sender))
    quote = as_map(data.get("quote"))
    reply_to = str(quote["id"]) if quote.get("id") else None
    name = str(envelope.get("sourceName") or "") or None
    chat = (ChatRef("signal", ids.chat_id(f"group:{group_id}"), ChatType.GROUP, name=group.get("groupName") or None)
            if group_id else ChatRef("signal", ids.chat_id(str(sender)), ChatType.DM, name=name))
    stamp = envelope.get("timestamp") or 0
    return Inbound(chat=chat, sender=Sender(ids.user_id(str(sender)), name or str(sender),
                                            id_alt=ids.user_id(str(service_id)) if service_id else None),
                   message_id=ids.platform_message_id(message_id), text=text,
                   at=stamp / 1000 if isinstance(stamp, int | float) else 0.0,
                   edit=int(sent_at) if edit and isinstance(sent_at, int) else 0, media=media,
                   reply_to=ids.platform_message_id(reply_to) if reply_to is not None else None,
                   reply_text=quote.get("text") or None, reply_own=_own(reply_to, quote, policy, memory),
                   addressed=addressed)


def as_map(value: object) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def _unsync(envelope: Mapping[str, Any], policy: Policy, memory: Memory) -> Mapping[str, Any] | None:
    """A message the account's own phone sent, as a message to the agent: only to itself (Note to
    Self) or into a group, and never the echo of a reply we sent."""
    sent = as_map(as_map(envelope.get("syncMessage")).get("sentMessage"))
    if not sent:
        return None
    destination = sent.get("destinationNumber") or sent.get("destination")
    group = as_map(sent.get("groupInfo"))
    if destination != policy.account and not group.get("groupId"):
        return None
    if memory.ours(sent.get("timestamp")):
        return None
    return {**envelope, "dataMessage": sent}


def _mentions(text: str, mentions: object) -> str:
    """Each mention's placeholder as `@<number or service id>`. Signal counts `start` and `length`
    in UTF-16 units, as it counts every body range."""
    if not text or PLACEHOLDER not in text or not isinstance(mentions, list):
        return text
    units = [0]
    for char in text:
        units.append(units[-1] + utf16_len(char))
    index = {unit: position for position, unit in enumerate(units)}
    for mention in sorted((m for m in mentions if isinstance(m, Mapping)), key=lambda m: m.get("start", 0),
                          reverse=True):
        start, length = mention.get("start", 0), mention.get("length", 1)
        if not isinstance(start, int) or not isinstance(length, int) or start not in index:
            continue
        end = index.get(start + length, index[start] + length)
        who = mention.get("number") or mention.get("uuid") or "user"
        text = text[: index[start]] + f"@{who}" + text[end:]
    return text


def _gate(text: str, mentions: object, policy: Policy, memory: Memory) -> tuple[bool, str]:
    """Whether a group message is for the bot (always, unless `require_mention`), and its text with
    the bot's own @mention taken out so the model does not read it as a number to contact."""
    account = policy.account
    listed = [m for m in mentions if isinstance(m, Mapping)] if isinstance(mentions, list) else []
    addressed = (not policy.require_mention or f"@{account}" in text
                 or any(account in (m.get("number"), m.get("uuid")) for m in listed))
    if text and account:
        text = text.replace(f"@{account}", "")
        if own := memory.uuid_of.get(account):
            text = text.replace(f"@{own}", "")
        text = text.replace("  ", " ").strip()
    return addressed, text


def _media(attachments: object) -> list[MediaRef]:
    found = []
    for item in attachments if isinstance(attachments, list) else ():
        if not isinstance(item, Mapping) or not item.get("id"):
            continue
        size = item.get("size") if isinstance(item.get("size"), int) else None
        if size is not None and size > MAX_FILE:
            continue
        mime = str(item.get("contentType") or "") or None
        kind = next((k for prefix, k in _KINDS if (mime or "").startswith(prefix)), MediaKind.DOCUMENT)
        found.append(MediaRef(kind, str(item["id"]), mime, str(item.get("filename") or "") or None, size))
    return found


def _own(reply_to: str | None, quote: Mapping[str, Any], policy: Policy, memory: Memory) -> bool:
    if reply_to and memory.ours(reply_to):
        return True
    author = next((str(quote[k]).strip() for k in _QUOTE_AUTHOR if quote.get(k)), None)
    account = policy.account
    return bool(author and account) and (author == account or author == memory.uuid_of.get(account)
                                         or memory.number_of.get(author) == account)
