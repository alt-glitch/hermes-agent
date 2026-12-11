"""A Bot Framework activity as an `Inbound`, the way `main`'s Teams adapter read it.

Only `message` activities are messages (joins, reactions and edits are not); a press of one of our
Adaptive Card buttons arrives as an `invoke` named `adaptiveCard/action` and becomes a message whose
text is the button's data. The bot's own activities (its app id, `28:<app id>`, or the activity's
recipient) are dropped. The conversation id is the chat (a channel thread's id keeps its
`;messageid=` suffix, so a thread is its own chat); `conversationType` gives dm / group / channel;
the sender is its Azure AD object id when Teams sends one. `<at>Name</at>` mention tags are removed.
With `require_mention`, a group or channel message is addressed only when it mentions the bot (or,
carrying no mention entities, holds an `<at>` tag) or replies to a message the bot sent.
"""
from __future__ import annotations

import hashlib
import json
import re
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from hermes.gateway.types import ChatRef, ChatType, Inbound, MediaKind, MediaRef, PlatformMessageId, Sender, ids

_KINDS = {"personal": ChatType.DM, "groupChat": ChatType.GROUP, "channel": ChatType.CHANNEL}
_AT = re.compile(r"<at>[^<]*</at>\s*")
DOWNLOAD_INFO = "application/vnd.microsoft.teams.file.download.info"
PRESS = "adaptiveCard/action"


@dataclass(frozen=True, slots=True)
class Reading:
    """What translating an activity needs to know besides the activity."""

    app_id: str
    require_mention: bool = False
    ours: Callable[[str], bool] = lambda _id: False
    """Whether an activity id is one the bot sent (a reply to it is addressed)."""


def _dict(value: object) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def bot_ids(activity: Mapping[str, Any], app_id: str) -> set[str]:
    bots = {i for i in (app_id, _dict(activity.get("recipient")).get("id")) if isinstance(i, str) and i}
    return bots | {f"28:{i}" for i in tuple(bots) if not i.startswith("28:")}


def chat_of(activity: Mapping[str, Any], tenant: str | None = None) -> ChatRef:
    conversation = _dict(activity.get("conversation"))
    kind = _KINDS.get(str(conversation.get("conversationType") or ""), ChatType.DM)
    return ChatRef("teams", ids.chat_id(str(conversation.get("id") or "")), kind,
                   scope_id=str(conversation.get("tenantId") or tenant or "") or None,
                   name=str(conversation.get("name") or "") or None)


def sender_of(activity: Mapping[str, Any]) -> Sender:
    account = _dict(activity.get("from"))
    user = account.get("aadObjectId") or account.get("id") or ""
    return Sender(ids.user_id(str(user)) if str(user) else None, str(account.get("name") or "") or None)


def _mentions_bot(activity: Mapping[str, Any], bots: set[str], text: str) -> bool:
    mentions = [e for e in activity.get("entities") or () if isinstance(e, Mapping) and e.get("type") == "mention"]
    if not mentions:
        return "<at>" in text
    return any(str(_dict(e.get("mentioned")).get("id") or "") in bots for e in mentions)


def _at(activity: Mapping[str, Any]) -> float:
    stamp = activity.get("timestamp")
    if isinstance(stamp, str) and stamp:
        try:
            return datetime.fromisoformat(stamp.replace("Z", "+00:00")).timestamp()
        except ValueError:
            pass
    return time.time()


def message_id(activity: Mapping[str, Any]) -> PlatformMessageId:
    """The activity's id; one without (Teams always sends one) gets an id from what it says, so a
    redelivery is still recognised and two such messages are not taken for one."""
    given = activity.get("id")
    if isinstance(given, str | int) and str(given):
        return ids.platform_message_id(str(given))
    said = [_dict(activity.get("from")).get("id"), activity.get("timestamp"), activity.get("text"),
            activity.get("attachments")]
    return ids.platform_message_id("h:" + hashlib.sha256(json.dumps(said, sort_keys=True, default=str).encode())
                                   .hexdigest()[:24])


def message(activity: Mapping[str, Any], reading: Reading, tenant: str | None = None) -> Inbound | None:
    """The `message` activity as an inbound, or None when `main` dropped it."""
    if activity.get("type") != "message":
        return None
    bots = bot_ids(activity, reading.app_id)
    if str(_dict(activity.get("from")).get("id") or "") in bots:
        return None
    chat = chat_of(activity, tenant)
    if not chat.chat_id:
        return None
    raw = str(activity.get("text") or "")
    answered = str(activity.get("replyToId") or "")
    reply_to = ids.platform_message_id(answered) if answered else None
    addressed = True
    if reading.require_mention and _dict(activity.get("conversation")).get("conversationType") != "personal":
        addressed = _mentions_bot(activity, bots, raw) or (reply_to is not None and reading.ours(reply_to))
        if not addressed and chat.is_dm:
            return None   # no conversation type: keyed as a DM, gated as a group, as `main` did
    text = _AT.sub("", raw).strip() if "<at>" in raw else raw
    return Inbound(chat=chat, sender=sender_of(activity), message_id=message_id(activity), text=text,
                   at=_at(activity), media=media(activity) if addressed else (), reply_to=reply_to,
                   reply_own=reply_to is not None and reading.ours(reply_to), addressed=addressed)


def press(activity: Mapping[str, Any], reading: Reading, tenant: str | None = None) -> tuple[Inbound, str] | None:
    """A press of one of our card buttons: the inbound carrying its data, and the button's label."""
    if activity.get("type") != "invoke" or activity.get("name") != PRESS:
        return None
    data = _dict(_dict(_dict(activity.get("value")).get("action")).get("data"))
    value = data.get("hermes_data")
    chat = chat_of(activity, tenant)
    if not isinstance(value, str) or not value or not chat.chat_id:
        return None
    if str(_dict(activity.get("from")).get("id") or "") in bot_ids(activity, reading.app_id):
        return None
    inbound = Inbound(chat=chat, sender=sender_of(activity), message_id=message_id(activity), text=value,
                      at=_at(activity),
                      reply_to=ids.platform_message_id(answered) if (answered := str(activity.get("replyToId") or ""))
                      else None)
    return inbound, str(data.get("hermes_label") or "")


def media(activity: Mapping[str, Any]) -> tuple[MediaRef, ...]:
    """The files of a message: Teams' pre-authorised file downloads and `contentUrl` attachments; the
    HTML mirror of the text and cards are not files."""
    found: list[MediaRef] = []
    for item in activity.get("attachments") or ():
        if not isinstance(item, Mapping):
            continue
        kind = str(item.get("contentType") or "").lower()
        url = str(item.get("contentUrl") or "")
        name = str(item.get("name") or "") or None
        if kind.startswith("application/vnd.microsoft.card") or (kind in ("text/html", "text/plain") and not url):
            continue
        if kind == DOWNLOAD_INFO:
            content = _dict(item.get("content"))
            download = str(content.get("downloadUrl") or "")
            suffix = str(content.get("fileType") or "").lstrip(".")
            if download:
                found.append(MediaRef(MediaKind.DOCUMENT, download, None,
                                      name or (f"document.{suffix}" if suffix else "document")))
            continue
        if url:
            major = kind.partition("/")[0]
            found.append(MediaRef({"image": MediaKind.IMAGE, "video": MediaKind.VIDEO, "audio": MediaKind.AUDIO}
                                  .get(major, MediaKind.DOCUMENT), url, kind or None, name))
    return tuple(found)
