"""A Buzz relay event as the gateway's `Inbound`, the way `main`'s Buzz adapter read it.

Each watched conversation keeps a cursor (`Channel`: the newest `created_at`, the ids already seen,
and author and text of recent events so a reply can name what it answers); `main` kept the same and
wrote it to `<home>/buzz/channel-cursors.json` so a restart resumes where it stopped.

An event is a message when its kind is a chat message (9), forum post (45001) or comment (45003),
it has an author and text or attachments, and it is not ours. A conversation is a `dm` when `main`
would say so (`dms list`, or a channel named "DM" without a description, or a chat message there
that tags us without naming us); else a `group`, where with `require_mention` (default) only an
event naming us (`@name`, npub, hex pubkey), tagging our pubkey, or replying to our message is for
us. A leading mention is stripped. The NIP-10 thread root is the thread. Files: NIP-94 `imeta` tags
(HTTPS, an exact size and SHA-256; at most 4 and 20 MB together) and relay `/media/<sha256>` links
in the text, fetched later by the adapter.
"""
from __future__ import annotations

import json
import re
from collections import OrderedDict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from hermes.gateway.types import ChatRef, ChatType, Inbound, MediaKind, MediaRef, Sender, ids

CHAT = 9
KINDS = frozenset({CHAT, 45001, 45003})
KEEP = 500
SNIPPET = 500
MAX_FILES = 4
MAX_BYTES = 20 * 1024 * 1024
_HEX64 = re.compile(r"[0-9a-f]{64}")
_MEDIA = r"https?://[^\s<>\[\]()]+/media/[0-9a-f]{64}(?:\.[a-z0-9]{1,10})?(?:\?[^\s<>\[\]()]*)?"
_MARKDOWN_MEDIA = re.compile(rf"!\[(?P<alt>[^\]]*)\]\(\s*(?P<url>{_MEDIA})(?:\s+[\"'][^\"']*[\"'])?\s*\)",
                             re.IGNORECASE)
_BARE_MEDIA = re.compile(_MEDIA, re.IGNORECASE)
_MEDIA_PATH = re.compile(r"^/media/[0-9a-f]{64}(\.[a-z0-9]{1,10})?/?$", re.IGNORECASE)


@dataclass
class Channel:
    chat_type: str = "group"
    last_ts: int = 0
    seen: OrderedDict[str, None] = field(default_factory=OrderedDict)
    meta: OrderedDict[str, tuple[str, str]] = field(default_factory=OrderedDict)

    def see(self, event_id: str) -> None:
        self.seen[event_id] = None
        while len(self.seen) > KEEP:
            self.seen.popitem(last=False)

    def remember(self, event_id: str, author: str, content: object) -> None:
        self.meta[event_id] = (author, content[:SNIPPET] if isinstance(content, str) else "")
        self.meta.move_to_end(event_id)
        while len(self.meta) > KEEP:
            self.meta.popitem(last=False)


@dataclass(frozen=True, slots=True)
class Me:
    pubkey: str
    npub: str = ""
    name: str = ""


@dataclass(frozen=True, slots=True)
class Policy:
    relay: str = ""
    require_mention: bool = True
    allowed: frozenset[str] = frozenset()
    reaction_only: frozenset[str] = frozenset()


@dataclass(frozen=True, slots=True)
class Seen:
    """What one event came to: a message, a 👀 for a reaction-only identity, or nothing."""

    inbound: Inbound | None = None
    react: bool = False


def e_tags(event: dict[str, Any]) -> list[tuple[str, str]]:
    tags = event.get("tags")
    return [(str(t[1] or "").strip(), str(t[3]) if len(t) > 3 else "") for t in tags
            if isinstance(t, list | tuple) and len(t) >= 2 and str(t[0]) == "e"] if isinstance(tags, list) else []


def parent_of(event: dict[str, Any]) -> str | None:
    """The NIP-10 parent: the `reply` marker, else the `root`, else the last positional tag."""
    found = [(target, marker) for target, marker in e_tags(event) if target]
    return (next((t for t, m in found if m == "reply"), None) or next((t for t, m in found if m == "root"), None)
            or (found[-1][0] if found else None))


def root_of(event: dict[str, Any]) -> str | None:
    """The NIP-10 thread root (a lone `reply` started a thread off its parent, which is the root)."""
    root = reply = None
    for target, marker in e_tags(event):
        if marker.lower() == "root":
            root = target
        elif marker.lower() == "reply" or (not marker and reply is None):
            reply = target
    return root or reply or None


def tags_me(event: dict[str, Any], me: Me) -> bool:
    tags = event.get("tags")
    return isinstance(tags, list) and any(isinstance(t, list | tuple) and len(t) > 1 and t[0] == "p"
                                          and str(t[1]).lower() == me.pubkey for t in tags)


def names_me(text: str, me: Me) -> bool:
    lowered = text.lower()
    patterns = []
    if _HEX64.fullmatch(me.pubkey):
        patterns.append(rf"(?<![0-9a-f]){re.escape(me.pubkey)}(?![0-9a-f])")
    if me.npub:
        patterns.append(rf"(?<![a-z0-9]){re.escape(me.npub.lower())}(?![a-z0-9])")
    if me.name:
        patterns.append(rf"(?<![\w@])@{re.escape(me.name.lower())}(?=$|[\s,;.!?:)\]}}])")
    return any(re.search(p, lowered) for p in patterns)


def strip_mention(text: str, me: Me) -> str:
    """A leading mention of us taken off, so `@Chip /whoami` is a command; others stay."""
    text = text.strip()
    names = ([rf"@{re.escape(me.name)}(?=$|[\s,;.!?:)\]}}])"] if me.name else []) + (
        [rf"@?{re.escape(me.npub)}(?![a-z0-9])"] if me.npub else []) + (
        [rf"@?{re.escape(me.pubkey)}(?![0-9a-f])"] if me.pubkey else [])
    if not names:
        return text
    return re.sub(rf"^(?:{'|'.join(names)})[\s:,]*", "", text, count=1, flags=re.IGNORECASE).strip()


def safe_name(value: str) -> str:
    name = str(value or "").replace("\\", "/").rsplit("/", 1)[-1]
    name = "".join(c for c in name if ord(c) >= 32 and c != "\x7f").strip()
    if name in ("", ".", ".."):
        return "attachment.bin"
    suffix = Path(name).suffix if len(Path(name).suffix.encode()) <= 20 else ""
    stem = name[: -len(suffix)] if suffix else name
    stem = stem.encode()[: 120 - len(suffix.encode())].decode("utf-8", "ignore").rstrip(" .")
    return f"{stem or 'attachment'}{suffix}"


def imeta(event: dict[str, Any]) -> tuple[list[dict[str, Any]], int]:
    """Accepted NIP-94 attachments and how many were rejected."""
    tags = event.get("tags")
    accepted: list[dict[str, Any]] = []
    rejected = total = 0
    for tag in tags if isinstance(tags, list) else []:
        if not isinstance(tag, list | tuple) or not tag or tag[0] != "imeta":
            continue
        if len(accepted) >= MAX_FILES:
            rejected += 1
            continue
        fields: dict[str, str] = {}
        for key, space, value in (f.partition(" ") for f in tag[1:] if isinstance(f, str)):
            if space and key not in fields:
                fields[key] = value.strip()
        url, digest = fields.get("url", ""), fields.get("x", "").lower()
        try:
            size = int(fields.get("size", ""))
            parts = urlsplit(url)
            _ = parts.port
        except ValueError:
            rejected += 1
            continue
        if (parts.scheme != "https" or not parts.hostname or parts.username or parts.password or parts.fragment
                or not _HEX64.fullmatch(digest) or not 0 < size <= MAX_BYTES or total + size > MAX_BYTES):
            rejected += 1
            continue
        total += size
        accepted.append({"url": url, "sha256": digest, "size": size, "name": safe_name(fields.get("filename", "")),
                         "mime": fields.get("m", "")[:255]})
    return accepted, rejected


def _port(parts: Any) -> int | None:
    try:
        return parts.port or {"http": 80, "https": 443}.get(parts.scheme)
    except ValueError:
        return None


def relay_media(text: str, relay: str) -> tuple[list[str], str]:
    """Media links on our own relay (private: fetched with our identity) and the text without them
    (a Markdown image keeps its alt text)."""
    base = urlsplit(relay)

    def ours(url: str) -> bool:
        parts = urlsplit(url)
        return bool(parts.scheme in ("http", "https") and parts.hostname and base.hostname
                    and parts.hostname.lower() == base.hostname.lower() and _port(parts) == _port(base)
                    and _MEDIA_PATH.fullmatch(parts.path))

    urls: list[str] = []
    cuts: list[tuple[int, int, str]] = []
    for match in _MARKDOWN_MEDIA.finditer(text):
        if ours(match.group("url")):
            cuts.append((*match.span(), match.group("alt").strip()))
            urls += [match.group("url")] if match.group("url") not in urls else []
    for match in _BARE_MEDIA.finditer(text):
        if any(s <= match.start() and match.end() <= e for s, e, _ in cuts) or not ours(match.group(0)):
            continue
        cuts.append((*match.span(), ""))
        urls += [match.group(0)] if match.group(0) not in urls else []
    if not urls:
        return [], text
    for start, end, keep in sorted(cuts, reverse=True):
        text = text[:start] + keep + text[end:]
    return urls, re.sub(r"\n{3,}", "\n\n", re.sub(r"[ \t]+\n", "\n", text)).strip()


def _kind(mime: str) -> MediaKind:
    mime = mime.lower()
    return (MediaKind.IMAGE if mime.startswith("image/") else MediaKind.AUDIO if mime.startswith("audio/")
            else MediaKind.VIDEO if mime.startswith("video/") else MediaKind.DOCUMENT)


def _files(attachments: list[dict[str, Any]], links: list[str]) -> tuple[MediaRef, ...]:
    import mimetypes

    refs = [MediaRef(_kind(a["mime"] or mimetypes.guess_type(a["name"])[0] or ""), json.dumps(a),
                     a["mime"] or None, a["name"], a["size"]) for a in attachments]
    for url in links:
        name = urlsplit(url).path.rstrip("/").rsplit("/", 1)[-1]
        mime = mimetypes.guess_type(name)[0] or "application/octet-stream"
        shown = f"buzz_{name[:12]}{Path(name).suffix}"
        refs.append(MediaRef(_kind(mime), json.dumps({"relay_media": url}), mime, shown))
    return tuple(refs)


def translate(channel_id: str, channel: Channel, event: dict[str, Any], me: Me, policy: Policy, *,
              dm_shaped: bool = False, name: str | None = None) -> Seen:
    """One relay event in a watched conversation; updates the conversation's cursor."""
    event_id = str(event.get("id") or "")
    if not event_id or event_id in channel.seen:
        return Seen()
    channel.see(event_id)
    channel.last_ts = max(channel.last_ts, _int(event.get("created_at")))
    pubkey, content = str(event.get("pubkey") or "").lower(), event.get("content")
    kind = _int(event.get("kind"))
    attachments, rejected = imeta(event)
    if kind not in KINDS or not pubkey or not isinstance(content, str) or not (
            content.strip() or attachments or rejected):
        return Seen()
    channel.remember(event_id, pubkey, content)
    if pubkey == me.pubkey:
        return Seen()
    if (channel.chat_type != "dm" and dm_shaped and kind == CHAT and tags_me(event, me)
            and not names_me(content, me)):
        channel.chat_type = "dm"   # a DM the relay listed as a channel: it stays one
    parent = parent_of(event)
    quoted = channel.meta.get(parent) if parent else None
    own = quoted is not None and quoted[0] == me.pubkey
    dm = channel.chat_type == "dm"
    if not dm and policy.require_mention and not (names_me(content, me) or tags_me(event, me)) and not own:
        return Seen()
    if policy.allowed and pubkey not in policy.allowed:
        return Seen(react=pubkey in policy.reaction_only and tags_me(event, me) and names_me(content, me))
    text = strip_mention(content, me)
    if rejected:
        count = rejected if rejected <= 999 else "999+"
        text = f"{text}\n[{count} Buzz attachment(s) rejected as malformed or over limits.]".strip()
    links, text = relay_media(text, policy.relay)
    if links and not text:
        text = "(attachment)"
    root = root_of(event)
    chat = ChatRef("buzz", ids.chat_id(channel_id), ChatType.DM if dm else ChatType.GROUP,
                   thread_id=ids.thread_id(root) if root is not None else None, name=name)
    return Seen(Inbound(chat=chat, sender=Sender(ids.user_id(pubkey)), message_id=ids.platform_message_id(event_id),
                        text=text.strip(), at=float(_int(event.get("created_at"))),
                        reply_to=ids.platform_message_id(parent) if parent is not None else None,
                        reply_text=quoted[1] if quoted else None, reply_own=own, media=_files(attachments, links)))


def _int(value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, int | float | str):
        return 0
    try:
        return int(value)
    except ValueError:
        return 0
