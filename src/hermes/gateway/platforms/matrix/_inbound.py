"""A Matrix room event as the gateway's `Inbound`, or nothing, by `main`'s rules.

Dropped, in `main`'s order: the bot's own events (and every event while the bot's id is unknown),
appservice and bridge senders (localpart starting `_`), `MATRIX_IGNORE_USER_PATTERNS`, rooms
outside `MATRIX_ALLOWED_ROOMS` (DMs exempt), events older than the start (`STARTUP_GRACE`) unless
catch-up chose them, edits, `m.notice` (unless `MATRIX_PROCESS_NOTICES`), other msgtypes, empty
bodies, media whose URL is not `mxc://` or whose declared size passes `MATRIX_MAX_MEDIA_BYTES`.

In a room (not a DM) a message needs a mention or a leading `/` unless the room is free-response
or the thread is one the bot took part in; `thread_require_mention` asks a mention there too. A
mention is the bot in `m.mentions`, its id or localpart in the body, or its `matrix.to` pill in
the HTML; the bot's id is cut from the text. An unmentioned voice message waits two minutes for
its sender's bare mention (Element X sends the mention as a separate event) and is answered then.
A known `!command` becomes `/command`. A reply's quoted fallback is cut from the text and given as
the quoted text. Without a real thread the reply opens one on the message itself (`auto_thread`,
`session_scope`, and in DMs `MATRIX_DM_AUTO_THREAD` / `dm_mention_threads`).
"""
from __future__ import annotations

import logging
import mimetypes
import re
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import PurePosixPath
from typing import Any

from hermes.gateway.platforms.matrix._options import Options
from hermes.gateway.platforms.matrix._rooms import Rooms, Threads
from hermes.gateway.types import ChatRef, ChatType, Inbound, MediaKind, MediaRef, Sender, ids

log = logging.getLogger("hermes.gateway.platforms.matrix")

STARTUP_GRACE = 5.0
VOICE_WAIT = 120.0
VOICES_KEPT = 4
_BANG = re.compile(r"^!([A-Za-z][A-Za-z0-9_-]*)(?=$|\s)(.*)$", re.S)
_PILL = re.compile(r"^>\s*<(@[^>]+)>\s*(.*)$")
_MEDIA = {"m.image": (MediaKind.IMAGE, "image/png"), "m.audio": (MediaKind.AUDIO, "audio/ogg"),
          "m.video": (MediaKind.VIDEO, "video/mp4"), "m.file": (MediaKind.DOCUMENT, "application/octet-stream")}
_IMAGE_EXTS = frozenset({".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp", ".svg", ".heic", ".heif", ".avif"})
_MEDIA_EXTS = frozenset({".ogg", ".oga", ".opus", ".m4a", ".mp3", ".wav", ".flac", ".aac", ".amr", ".mp4", ".webm",
                         ".mov", ".mkv"})
VOICE_KEY = "org.matrix.msc3245.voice"


@dataclass(frozen=True, slots=True)
class Seen:
    """An event that passed the room-level filters, with what gating needs to know."""

    room: str
    event_id: str
    sender: str
    at: float
    content: dict[str, Any]

    @property
    def relates(self) -> dict[str, Any]:
        relates = self.content.get("m.relates_to")
        return relates if isinstance(relates, dict) else {}

    @property
    def thread(self) -> str | None:
        return str(self.relates.get("event_id")) if self.relates.get("rel_type") == "m.thread" else None

    @property
    def voice(self) -> bool:
        return self.content.get("msgtype") == "m.audio" and self.content.get(VOICE_KEY) is not None


@dataclass(slots=True)
class Reader:
    options: Options
    rooms: Rooms
    threads: Threads
    me: str = ""
    commands: frozenset[str] = frozenset()
    started: float = 0.0
    exempt: set[str] = field(default_factory=set)
    skipped: int = 0
    parked: dict[tuple[str, str], list[tuple[float, Seen]]] = field(default_factory=dict)
    clock: Callable[[], float] = time.monotonic

    def admit(self, room: str, event: dict[str, Any]) -> Seen | None:
        """The filters `main` ran before looking at the message itself."""
        sender = str(event.get("sender") or "")
        own = self.me.strip().lower()
        if not own or sender.strip().lower() == own:
            return None
        localpart = sender.strip().lstrip("@").partition(":")[0]
        if not localpart or localpart.startswith("_"):
            log.debug("Matrix: ignoring system/bridge sender %s in %s", sender, room)
            return None
        if any(p.search(sender) for p in self.options.ignore_users):
            return None
        if self.options.allowed_rooms and room not in self.options.allowed_rooms and not self.rooms.is_dm(room):
            log.info("Matrix: ignoring message from unauthorized room %s", room)
            return None
        event_id, stamp = str(event.get("event_id") or ""), event.get("origin_server_ts")
        at = float(stamp) / 1000 if isinstance(stamp, int | float) and not isinstance(stamp, bool) else 0.0
        caught_up = event_id in self.exempt
        self.exempt.discard(event_id)
        if at and at < self.started - STARTUP_GRACE and not caught_up:
            self.skipped += 1
            return None
        content = event.get("content")
        if not isinstance(content, dict) or not event_id:
            return None
        seen = Seen(room, event_id, sender, at or time.time(), content)
        if seen.relates.get("rel_type") == "m.replace":
            return None
        msgtype = content.get("msgtype")
        if msgtype == "m.notice" and not self.options.process_notices:
            return None
        return seen if msgtype in ("m.text", "m.notice", *_MEDIA) else None

    def read(self, seen: Seen) -> tuple[Inbound, str] | None:
        """The message as an `Inbound` and the event to mark read, or None when gated out."""
        msgtype = seen.content.get("msgtype")
        body = str(seen.content.get("body") or "")
        if msgtype in _MEDIA:
            return self._media(seen, body, claimed=False)
        if not body:
            return None
        if self._parked(seen.room, seen.sender) and not self.strip(body).strip() and self.mentions_me(body,
                                                                                                      seen.content):
            voice = self._claim(seen.room, seen.sender)
            if voice is not None:
                found = self._media(voice, str(voice.content.get("body") or ""), claimed=True)
                return (found[0], seen.event_id) if found else None
        return self._message(seen, self.bang(body), None, claimed=False)

    def _media(self, seen: Seen, body: str, *, claimed: bool) -> tuple[Inbound, str] | None:
        content = seen.content
        url = str(content.get("url") or "")
        if not url.startswith("mxc://"):
            log.warning("Matrix: rejecting inbound media %s without an mxc:// URL", seen.event_id)
            return None
        raw_info = content.get("info")
        info: dict[str, Any] = raw_info if isinstance(raw_info, dict) else {}
        size = info.get("size") if isinstance(info.get("size"), int) else None
        if size and size > self.options.max_media:
            log.warning("Matrix: rejecting oversized inbound media %s (%d > %d bytes)", seen.event_id, size,
                        self.options.max_media)
            return None
        kind, default_mime = _MEDIA[str(content.get("msgtype"))]
        if kind is MediaKind.AUDIO and seen.voice:
            kind = MediaKind.VOICE
        duration = info.get("duration")
        ref = MediaRef(kind, url, str(info.get("mimetype") or default_mime), str(content.get("filename") or body or "")
                       or None, size, duration / 1000 if isinstance(duration, int | float) and duration > 0 else None)
        return self._message(seen, body, ref, claimed=claimed)

    def _message(self, seen: Seen, body: str, media: MediaRef | None,
                 *, claimed: bool) -> tuple[Inbound, str] | None:
        dm = self.rooms.is_dm(seen.room)
        thread = seen.thread
        mentioned = claimed or self.mentions_me(body, seen.content)
        if not dm and not self._room_admits(seen, body, mentioned, claimed):
            return None
        if mentioned and self.options.require_mention:
            if seen.relates.get("m.in_reply_to"):
                quote, rest = split_fallback(body)
                body = quote + self.strip(rest)
            else:
                body = self.strip(body)
        if not thread:
            if dm:
                synthetic = (self.options.dm_mention_threads and mentioned) or self.options.dm_auto_thread
            else:
                scope = self.options.scope
                synthetic = scope == "thread" or (scope != "room" and self.options.auto_thread)
            thread = seen.event_id if synthetic else None
        reply_to = (seen.relates.get("m.in_reply_to") or {}).get("event_id")
        reply_text = author = None
        if reply_to and body.startswith("> "):
            reply_text, author = fallback(body)
            body = strip_fallback(body)
        if media is None:
            body = self.bang(body)
        elif bare_filename(str(seen.content.get("msgtype")), body):
            body = ""
        room = self.rooms.rooms.get(seen.room)
        count = room.count if room else None
        chat = ChatRef("matrix", ids.chat_id(seen.room), ChatType.DM if dm else ChatType.GROUP,
                       thread_id=ids.thread_id(thread) if thread is not None else None,
                       shared=dm and (count is None or count > 2), name=self.rooms.label(seen.room),
                       topic=room.topic if room else None)
        sender = Sender(ids.user_id(seen.sender), self.rooms.display_name(seen.room, seen.sender),
                        is_bot=seen.content.get("msgtype") == "m.notice")
        inbound = Inbound(chat=chat, sender=sender, message_id=ids.platform_message_id(seen.event_id), text=body,
                          at=seen.at, media=(media,) if media else (),
                          reply_to=ids.platform_message_id(str(reply_to)) if reply_to else None,
                          reply_text=reply_text, reply_own=bool(author) and author == self.me)
        return inbound, seen.event_id

    def _room_admits(self, seen: Seen, body: str, mentioned: bool, claimed: bool) -> bool:
        options = self.options
        if options.allowed_rooms and seen.room not in options.allowed_rooms:
            return False
        free = seen.room in options.free_rooms
        in_thread = bool(seen.thread and seen.thread in self.threads)
        if options.require_mention and not free and not in_thread:
            if not mentioned and not body.startswith("/"):
                if seen.voice and not claimed:
                    self._park(seen)
                return False
        elif options.thread_require_mention and in_thread and not free and not mentioned:
            return False
        return True

    # --- mentions and commands --------------------------------------------------------------------

    @property
    def localpart(self) -> str:
        return self.me.split(":")[0].lstrip("@") if ":" in self.me else ""

    def mentions_me(self, body: str, content: dict[str, Any]) -> bool:
        mentions = content.get("m.mentions")
        users = mentions.get("user_ids") if isinstance(mentions, dict) else None
        if isinstance(users, list) and self.me and self.me in users:
            return True
        formatted = content.get("formatted_body")
        if not body and not formatted:
            return False
        if self.me and self.me in body:
            return True
        if self.localpart and re.search(r"\b" + re.escape(self.localpart) + r"\b", body, re.IGNORECASE):
            return True
        return bool(isinstance(formatted, str) and self.me and f"matrix.to/#/{self.me}" in formatted)

    def strip(self, body: str) -> str:
        """The bot's `@user:server` and `@localpart` cut out (never a bare word: "Hermes Agent")."""
        if not body:
            return ""
        if self.me:
            body = body.replace(self.me, "")
        if self.localpart:
            body = re.sub(r"(?<![\w])@" + re.escape(self.localpart) + r"\b", "", body, flags=re.IGNORECASE)
        body = re.sub(r"[ \t]{2,}", " ", body)
        return re.sub(r"\s+([,.;:!?])", r"\1", body).strip()

    def bang(self, text: str) -> str:
        """A known `!command` as `/command` (clients keep `/` for their own commands)."""
        m = _BANG.match(text) if text.startswith("!") else None
        if m is None:
            return text
        name = m.group(1).lower()
        known = next((c for c in dict.fromkeys((name, name.replace("_", "-"))) if c in self.commands), None)
        return f"/{known}{m.group(2) or ''}" if known else text

    # --- voice messages waiting for their mention -------------------------------------------------

    def _park(self, seen: Seen) -> None:
        key = (seen.room, seen.sender)
        now = self.clock()
        waiting = [(t, s) for t, s in self.parked.get(key, []) if now - t <= VOICE_WAIT]
        self.parked[key] = [*waiting, (now, seen)][-VOICES_KEPT:]

    def _parked(self, room: str, sender: str) -> bool:
        now = self.clock()
        return any(now - t <= VOICE_WAIT for t, _ in self.parked.get((room, sender), ()))

    def _claim(self, room: str, sender: str) -> Seen | None:
        now = self.clock()
        waiting = [s for t, s in self.parked.pop((room, sender), []) if now - t <= VOICE_WAIT]
        return waiting[-1] if waiting else None


# --- reply fallbacks --------------------------------------------------------------------------------


def fallback(body: str) -> tuple[str | None, str | None]:
    """The quoted text of a `> <@user:server> quoted` reply fallback, and its author."""
    lines: list[str] = []
    author: str | None = None
    for line in body.split("\n"):
        if not line.startswith("> "):
            break
        text = line[2:]
        if author is None and (pill := _PILL.match(line)):
            author, text = pill.group(1), pill.group(2)
        lines.append(text)
    return "\n".join(lines).strip() or None, author


def strip_fallback(body: str) -> str:
    kept: list[str] = []
    past = False
    for line in body.split("\n"):
        if not past:
            if line.startswith("> ") or line == ">":
                continue
            past = True
            if line == "":
                continue
        kept.append(line)
    return "\n".join(kept) if kept else body


def split_fallback(body: str) -> tuple[str, str]:
    """`(quote, reply)` that join back to *body*; the blank line after the quote is the quote's."""
    if not body.startswith("> "):
        return "", body
    lines = body.split("\n")
    i = 0
    while i < len(lines) and (lines[i].startswith("> ") or lines[i] == ">"):
        i += 1
    if i < len(lines) and lines[i] == "":
        i += 1
    head = "\n".join(lines[:i])
    return (head, "") if i >= len(lines) else (head + "\n", "\n".join(lines[i:]))


def bare_filename(msgtype: str, body: str) -> bool:
    """A media body that is only the uploaded file's name, not words from the user."""
    if msgtype == "m.image":
        return _filename(body, ("image/",), _IMAGE_EXTS, spaces=True)
    return msgtype in ("m.audio", "m.file", "m.video") and _filename(body, ("audio/", "video/"), _MEDIA_EXTS,
                                                                    spaces=False)


def _filename(text: str, prefixes: tuple[str, ...], exts: frozenset[str], *, spaces: bool) -> bool:
    candidate = text.strip()
    if not candidate or "\n" in candidate or candidate.endswith("/"):
        return False
    if not spaces and any(c.isspace() for c in candidate):
        return False
    path = PurePosixPath(candidate)
    if path.name != candidate or not path.suffix:
        return False
    guessed = mimetypes.guess_type(candidate)[0]
    return bool(guessed and guessed.startswith(prefixes)) or path.suffix.lower() in exts
