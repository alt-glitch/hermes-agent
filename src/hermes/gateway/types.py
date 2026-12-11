"""The values that cross the adapter boundary, parsed once and frozen.

An adapter turns a platform event into an `Inbound` and an `Outbound` into platform calls; it
declares what it can do as `AdapterCaps`. Nothing else crosses: no adapter holds a queue, a busy
flag, a dedupe cache or a profile. Everything here is a frozen value.

Where things are: `ChatRef` names a place a message lives (platform, chat, thread). `Sender` names
who wrote it. `ReplyTarget` is where every write caused by one inbound goes (the chat, its thread,
the message to reply to), fixed at admission so a stream preview, a tool notice, an approval card
and the final answer cannot drift apart (GD-15).
"""
from __future__ import annotations

import enum
import math
from dataclasses import dataclass

from hermes.core.text import utf16_len


class ChatType(enum.StrEnum):
    """The `chat_type` part of a session key and of `sessions.chat_type`, as `main` writes them.
    `room`: a LINE multi-person room (not a group); `webhook`: one delivery of a generic or Graph
    webhook. Neither is a DM, so both key like groups."""

    DM = "dm"
    GROUP = "group"
    CHANNEL = "channel"
    THREAD = "thread"
    ROOM = "room"
    WEBHOOK = "webhook"


@dataclass(frozen=True, slots=True)
class ChatRef:
    """A chat, and the thread or topic inside it when there is one.

    `chat_id` is the platform's id in its canonical form (an adapter that sees one person under two
    ids picks one before building this). `scope_id` is the workspace a chat id is unique within
    where the platform needs one (Slack's team). `prospective_thread_id` is the thread a channel
    message will be answered in when the adapter opens one per conversation (Discord auto-threads),
    so the first message and its in-thread follow-ups share a session. `shared` marks a chat the
    adapter declares one session for everyone even though senders are known.
    """

    platform: str
    chat_id: str
    chat_type: ChatType
    thread_id: str | None = None
    scope_id: str | None = None
    prospective_thread_id: str | None = None
    shared: bool = False
    name: str | None = None
    topic: str | None = None

    def __post_init__(self) -> None:
        if not self.platform or not self.platform.isidentifier() or not self.platform.islower():
            raise ValueError(f"platform must be a lowercase identifier, not {self.platform!r}")

    @property
    def is_dm(self) -> bool:
        return self.chat_type is ChatType.DM


@dataclass(frozen=True, slots=True)
class Sender:
    """Who wrote a message. `id_alt` is a second id the platform knows the same person by (kept
    for the session key, which prefers it)."""

    id: str | None
    name: str | None = None
    id_alt: str | None = None
    is_bot: bool = False


class MediaKind(enum.StrEnum):
    IMAGE = "image"
    VOICE = "voice"
    AUDIO = "audio"
    VIDEO = "video"
    DOCUMENT = "document"
    STICKER = "sticker"


@dataclass(frozen=True, slots=True)
class MediaRef:
    """A file attached to an inbound message, not yet downloaded. `ref` is whatever the adapter's
    `fetch` needs (a Telegram file id, a URL). `duration` in seconds, for voice, audio and video
    when the platform says (the model is told it when speech-to-text is off)."""

    kind: MediaKind
    ref: str
    mime: str | None = None
    name: str | None = None
    size: int | None = None
    duration: float | None = None


@dataclass(frozen=True, slots=True)
class Inbound:
    """One message from a platform, as the adapter saw it.

    `message_id` is unique per (platform, bot, chat): with `edit` it is the durable dedupe key, so
    a redelivery after a reconnect or a restart acts once (GD-04). `edit` is 0 for the message as
    sent and grows with each edit the platform reports. Only provider-supplied fields are part of
    the identity; `at` is the platform's timestamp, never the local arrival time (GD-05).
    `addressed` is True when the message is for the bot: a DM, a mention, a reply to the bot, or a
    command; in a group an unaddressed message may be ignored by policy. `reply_to`/`reply_text`
    name the message this one answers and the text the user quoted (the platform's partial quote
    when there is one); `reply_own` marks that message as the bot's own.
    """

    chat: ChatRef
    sender: Sender
    message_id: str
    text: str
    at: float
    edit: int = 0
    media: tuple[MediaRef, ...] = ()
    reply_to: str | None = None
    reply_text: str | None = None
    reply_own: bool = False
    addressed: bool = True

    @property
    def dedupe_key(self) -> tuple[str, str, int]:
        return (self.chat.chat_id, self.message_id, self.edit)


@dataclass(frozen=True, slots=True)
class ReplyTarget:
    """Where every write caused by one inbound goes."""

    chat: ChatRef
    reply_to: str | None = None


@dataclass(frozen=True, slots=True)
class Button:
    """An inline button; `data` comes back as the text of an `Inbound` when pressed (the adapter
    acknowledges the press itself, where the platform asks for that)."""

    label: str
    data: str


type Buttons = tuple[tuple[Button, ...], ...]
"""Rows of buttons, top to bottom."""


@dataclass(frozen=True, slots=True)
class OutFile:
    """A local file to send (the media downloader and tool outputs both produce paths)."""

    path: str
    kind: MediaKind
    caption: str | None = None


@dataclass(frozen=True, slots=True)
class Outbound:
    """One platform message to send or edit into. `text` is Markdown as the model wrote it,
    already cut to fit (`AdapterCaps.max_len` after the adapter's rendering); the adapter renders
    it for its platform. `key` identifies this write for adapters that can resolve an unknown
    outcome (`AdapterCaps.resolves`)."""

    target: ReplyTarget
    text: str = ""
    key: str = ""
    buttons: Buttons = ()
    file: OutFile | None = None
    silent: bool = False


class Outcome(enum.StrEnum):
    """How one write ended. `UNKNOWN`: the request may have landed (a timeout after it left)."""

    OK = "ok"
    REFUSED = "refused"
    UNKNOWN = "unknown"


@dataclass(frozen=True, slots=True)
class Wait:
    """A server's "try again later" hint, finite and capped (GD-12)."""

    seconds: float

    @classmethod
    def parse(cls, raw: object, *, cap: float = 3600.0) -> Wait | None:
        """Any value a platform may send (number, numeric text, HTTP-date-free seconds) to a wait in
        [0, cap]; None when it says nothing usable. Never raises."""
        if isinstance(raw, bool):
            return None
        value: float
        if isinstance(raw, int):
            value = float(min(raw, 1 << 53)) if raw >= 0 else -1.0
        elif isinstance(raw, float):
            value = raw
        elif isinstance(raw, str | bytes):
            text = raw.decode("ascii", "replace") if isinstance(raw, bytes) else raw
            try:
                value = float(text.strip()[:32])
            except ValueError:
                return None
        else:
            return None
        if math.isnan(value) or value < 0:
            return None
        return cls(min(value, cap))


@dataclass(frozen=True, slots=True)
class SendResult:
    """The fate of one write. `message_id` is the platform's id of the message written (OK), or of
    the message edited. `retry_after` is set when the platform asked to wait; `gone` when the chat
    can never be written again (bot removed, user blocked it)."""

    outcome: Outcome
    message_id: str | None = None
    error: str | None = None
    retry_after: Wait | None = None
    gone: bool = False

    @classmethod
    def ok(cls, message_id: str | None) -> SendResult:
        return cls(Outcome.OK, message_id)

    @classmethod
    def refused(cls, error: str, *, retry_after: Wait | None = None, gone: bool = False) -> SendResult:
        return cls(Outcome.REFUSED, None, error, retry_after, gone)

    @classmethod
    def unknown(cls, error: str) -> SendResult:
        return cls(Outcome.UNKNOWN, None, error)


class Length(enum.StrEnum):
    """How a platform counts a message's length. `utf8`: bytes (Matrix: a homeserver caps an event's
    canonical JSON, so a CJK character costs three)."""

    CHARS = "chars"
    UTF16 = "utf16"
    UTF8 = "utf8"

    def measure(self, text: str) -> int:
        match self:
            case Length.UTF16:
                return utf16_len(text)
            case Length.UTF8:
                return len(text.encode("utf-8", "surrogatepass"))
            case _:
                return len(text)


@dataclass(frozen=True, slots=True)
class Settle:
    """How long a chat's rapid messages are held to become one turn, for a platform whose clients
    split one long message into several (Telegram cuts a paste at 4096). The wait after the last
    part grows with what arrived: `fast` up to `fast_len` characters in total, `short` up to
    `short_len`, else `long`; `split` when the last part was `split_len` or longer (its
    continuation is almost certain)."""

    fast: float = 0.18
    fast_len: int = 320
    short: float = 0.24
    short_len: int = 1024
    long: float = 1.5
    split: float = 2.0
    split_len: int = 4000

    def wait(self, total: int, last: int) -> float:
        if last >= self.split_len:
            return self.split
        return self.fast if total <= self.fast_len else self.short if total <= self.short_len else self.long


@dataclass(frozen=True, slots=True)
class AdapterCaps:
    """What an adapter can do, declared as data (never probed with `getattr`).

    `max_len` and `length` bound one message after rendering. `edit`: sent messages can be edited
    (streaming previews edit in place). `typing`: a typing indicator exists (refreshed every
    `typing_every` seconds). `resolves`: an UNKNOWN write can be settled by its key
    (`Adapter.resolve`); without it an unknown write is resent marked as a possible duplicate.
    `max_parts` caps how many messages one reply may open (the rest is cut with a notice).
    `settle`: rapid messages are held and joined before they become a turn (None: each is sent at
    once). `drafts`: a reply can stream as a draft the user sees typing (`Adapter.draft`) before
    its final send. `command_prefix`: how users start a chat command here (`!` where `/` belongs to
    the platform). `inline_text_files`: a small text document's content goes into the model's text
    (`main`'s Telegram did; elsewhere the model is told where the file is).
    """

    max_len: int
    length: Length = Length.CHARS
    edit: bool = False
    delete: bool = False
    typing: bool = False
    typing_every: float = 4.0
    reactions: bool = False
    threads: bool = False
    buttons: bool = False
    files: frozenset[MediaKind] = frozenset()
    resolves: bool = False
    max_parts: int = 20
    settle: Settle | None = None
    drafts: bool = False
    command_prefix: str = "/"
    inline_text_files: bool = False

    def __post_init__(self) -> None:
        if self.max_len < 16:
            raise ValueError("max_len below 16 cannot hold a chunk indicator")


@dataclass(frozen=True, slots=True)
class Identity:
    """Who the adapter is connected as, learned at connect. `id` keys the token lock, the inbound
    ledger and the command registration (two bots on one platform never share them)."""

    id: str
    name: str | None = None
