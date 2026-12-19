"""The chat-platform adapter contract: what a platform adapter implements and the values it exchanges
with the gateway. Hermes' own adapters and plugin adapters implement the same contract (one registry, one
shape): a plugin's `[[platform]]` factory returns an `Adapter`.

An adapter only translates. It turns platform events into `Inbound` values and hands each to the sink,
turns one `Outbound` into one platform write and reports its fate as a `SendResult`, and declares what it
can do as `AdapterCaps`. It holds no queue, no busy state, no dedupe cache and no retry loop: the gateway
owns chunking, retry-after, typing cadence, reconnect supervision, media caching and the durable ledgers.

Rules an adapter keeps:
- `listen` awaits `sink(inbound)` before it acknowledges the event to the platform; the sink returns once
  the inbound is durably admitted, so a crash between the two only causes a redelivery, which the gateway
  drops.
- `send` makes at most one platform message and never retries; a timeout after the request left is
  `Outcome.UNKNOWN`. A 429 is `REFUSED` with `retry_after`.
- `edit` with unchanged text is a success.
- `connect` raises `Fatal` for what retrying cannot fix and any other exception for what it may.
- Nothing is read from the process environment: settings and secrets arrive in `PlatformSetup`.

Where things are: `ChatRef` names a place a message lives (platform, chat, thread). `Sender` names who wrote
it. `ReplyTarget` is where every write caused by one inbound goes, fixed at admission (GD-15). The ids in them
are `hermes_plugin.ids` types (`ChatId`, `ThreadId`, `UserId`, `PlatformMessageId`): plain strings at run time,
made by the adapter once from its payload with `chat_id(raw)`, `thread_id(raw)`, ... so a type checker
keeps a message id out of a chat id's place.
"""

import enum
import math
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Protocol

from hermes_plugin.ids import ChatId, PlatformMessageId, ThreadId, UserId, platform_message_id

if TYPE_CHECKING:
    from hermes_plugin._internal.context import Plugin


def _utf16_len(text: str) -> int:
    """UTF-16 code units in *text* (what Telegram's limits count: an astral character is two)."""
    return len(text.encode("utf-16-le")) // 2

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
    adapter declares one session for everyone even though senders are known. `parent_id` is the chat
    a thread hangs under when the thread has an id of its own (a Discord thread or forum post), so a
    rule about the chat (`gateway.profile_routes`) also covers its threads; never part of the key.
    """

    platform: str
    chat_id: ChatId
    chat_type: ChatType
    thread_id: ThreadId | None = None
    scope_id: str | None = None
    prospective_thread_id: ThreadId | None = None
    shared: bool = False
    name: str | None = None
    topic: str | None = None
    parent_id: ChatId | None = None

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

    id: UserId | None
    name: str | None = None
    id_alt: UserId | None = None
    is_bot: bool = False


class MediaKind(enum.StrEnum):
    IMAGE = "image"
    VOICE = "voice"
    AUDIO = "audio"
    VIDEO = "video"
    DOCUMENT = "document"
    STICKER = "sticker"


@dataclass(frozen=True, slots=True)
class Sticker:
    """What a platform says of a sticker (Telegram): `unique_id` names the picture across every message that
    sends it (the gateway describes it once per id), `emoji` and `pack` as the platform names them, and
    `animated` for one that moves (it is not looked at: the model is told its emoji)."""

    unique_id: str
    emoji: str = ""
    pack: str = ""
    animated: bool = False


@dataclass(frozen=True, slots=True)
class MediaRef:
    """A file attached to an inbound message, not yet downloaded. `ref` is whatever the adapter's
    `fetch` needs (a Telegram file id, a URL). `duration` in seconds, for voice, audio and video
    when the platform says (the model is told it when speech-to-text is off). `sticker`: what the
    platform says of a sticker (`MediaKind.STICKER`), where it says it."""

    kind: MediaKind
    ref: str
    mime: str | None = None
    name: str | None = None
    size: int | None = None
    duration: float | None = None
    sticker: Sticker | None = None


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
    message_id: PlatformMessageId
    text: str
    at: float
    edit: int = 0
    media: tuple[MediaRef, ...] = ()
    reply_to: PlatformMessageId | None = None
    reply_text: str | None = None
    reply_own: bool = False
    addressed: bool = True

    @property
    def dedupe_key(self) -> tuple[ChatId, PlatformMessageId, int]:
        return (self.chat.chat_id, self.message_id, self.edit)


@dataclass(frozen=True, slots=True)
class ReplyTarget:
    """Where every write caused by one inbound goes."""

    chat: ChatRef
    reply_to: PlatformMessageId | None = None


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
    """A local file to send (the media downloader and tool outputs both produce paths). `url`: the address
    the gateway downloaded it from, for a picture the reply linked (None: a file the agent made or named);
    an adapter whose platform named such pictures by their place in a message reads it."""

    path: str
    kind: MediaKind
    caption: str | None = None
    url: str | None = None


@dataclass(frozen=True, slots=True)
class OutImage:
    """A picture the reply links (`![alt](https://...)` or `<img src=...>`), for an adapter whose
    platform fetches a picture from its URL (`ImageLinks.NATIVE`). `animated`: the URL names a GIF,
    sent as the platform's animation where it has one."""

    url: str
    alt: str = ""
    animated: bool = False


@dataclass(frozen=True, slots=True)
class OutPictures:
    """Several pictures as one platform message (an album, a post with several files), for an adapter whose
    `AdapterCaps.pictures` is above 1; never more than that many, never fewer than two. Each is a file (with
    its caption) or, where the adapter takes linked pictures natively, a URL. A plain refusal of the whole
    message makes the gateway send them one by one; the adapter never falls back itself."""

    items: tuple[OutFile | OutImage, ...]


class Decision(enum.StrEnum):
    """An answer an approval card offers: run it once, allow it for the session, always, or not."""

    ONCE = "once"
    SESSION = "session"
    ALWAYS = "always"
    DENY = "deny"


@dataclass(frozen=True, slots=True)
class Choice:
    """One answer on an approval card: what it decides, and the gateway's button for it (its label in the
    gateway's wording; its `data` is what a press must bring back, whatever the adapter draws)."""

    decision: Decision
    button: Button


@dataclass(frozen=True, slots=True)
class Resolution:
    """How a press settled an approval card: the `decision` it made (None: the card was no longer waiting,
    so nothing ran) and the display name of who pressed (`by`; None when the platform gave none)."""

    decision: Decision | None
    by: str | None = None


@dataclass(frozen=True, slots=True)
class OutApproval:
    """An approval card's parts, worded by the gateway, for an adapter that draws the card in its
    platform's own markup and controls (`main` rendered the card per platform). `Outbound.text` carries
    the same card as Markdown and `Outbound.buttons` the same choices for every other adapter.
    `deadline`: the line saying the command will not run without an answer (None: the approval does not
    expire). `choices`: the answers offered, in order. `resolved`: set when a press settled the card; the
    gateway then edits the card's message with it (or, where the platform cannot edit, sends it), no buttons
    offered, and the adapter shows the outcome as its platform did (`main` edited the card, or answered it)."""

    header: str
    command: str
    reason_label: str
    reason: str
    deadline: str | None = None
    choices: tuple[Choice, ...] = ()
    resolved: Resolution | None = None


class ImageLinks(enum.StrEnum):
    """How the pictures a reply links reach this platform. `TEXT`: a message with the alt text and the
    URL (the platform previews it, if it does). `FILE`: the gateway downloads the picture (guarded as
    every model-chosen URL is) and sends it as an image file. `NATIVE`: the adapter gets
    `Outbound.native` (an `OutImage`) and sends the URL itself; when that write is refused the gateway falls back to
    `FILE` where the platform takes images, then to `TEXT`."""

    TEXT = "text"
    FILE = "file"
    NATIVE = "native"


@dataclass(frozen=True, slots=True)
class Origin:
    """(1.6) What produced a message the gateway sends on its own: a scheduled job's run. `session_id` is the run's
    own conversation when the message is its answer, "" for a notice about it (a failure)."""

    job_id: str
    session_id: str = ""


@dataclass(frozen=True, slots=True)
class Outbound:
    """One platform message to send or edit into. `text` is Markdown as the model wrote it,
    already cut to fit (`AdapterCaps.max_len` after the adapter's rendering); the adapter renders
    it for its platform. `key` identifies this write for adapters that can resolve an unknown
    outcome (`AdapterCaps.resolves`). `native`: what this message is when it is more than text: a file
    (`OutFile`, read as `file`), a picture the reply links (`ImageLinks.NATIVE`, sent with no text), several
    pictures as one message (`OutPictures`, no text), or an approval card (`text` holds the same card as
    Markdown for every other adapter). `origin` (1.6): set on a scheduled job's delivery, None for a reply in
    a conversation."""

    target: ReplyTarget
    text: str = ""
    key: str = ""
    buttons: Buttons = ()
    silent: bool = False
    native: OutFile | OutImage | OutPictures | OutApproval | None = None
    origin: Origin | None = None

    @property
    def file(self) -> OutFile | None:
        """The file this message sends, if it is one (`native` an `OutFile`)."""
        return self.native if isinstance(self.native, OutFile) else None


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
    message_id: PlatformMessageId | None = None
    error: str | None = None
    retry_after: Wait | None = None
    gone: bool = False

    @classmethod
    def ok(cls, message_id: str | int | None) -> SendResult:
        """A write that landed; *message_id* as the platform answered it (branded here, the one place
        a sent message's id is parsed)."""
        return cls(Outcome.OK, platform_message_id(message_id) if message_id is not None else None)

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
                return _utf16_len(text)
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
    continuation is almost certain). `media`: how long after the last picture a burst that holds one
    waits for more (a user sending several photos one by one, Telegram's photo bursts; 0: no longer
    than its text says)."""

    fast: float = 0.18
    fast_len: int = 320
    short: float = 0.24
    short_len: int = 1024
    long: float = 1.5
    split: float = 2.0
    split_len: int = 4000
    media: float = 0.0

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
    (`main`'s Telegram did; elsewhere the model is told where the file is). `image_links`: how
    pictures the reply links are sent here (`ImageLinks`; `main`'s base adapter posted the URL as text).
    `pictures`: how many pictures one message can carry (`OutPictures`); a reply's pictures go in groups
    of that many (1: one message each, `main`'s base adapter). `animations_alone`: a linked GIF cannot join
    a group (Telegram's albums take photos only); such GIFs go one by one ahead of the groups.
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
    image_links: ImageLinks = ImageLinks.TEXT
    pictures: int = 1
    animations_alone: bool = False

    def __post_init__(self) -> None:
        if self.max_len < 16:
            raise ValueError("max_len below 16 cannot hold a chunk indicator")
        if self.pictures < 1:
            raise ValueError("pictures below 1: a message carries at least one picture")


@dataclass(frozen=True, slots=True)
class Identity:
    """Who the adapter is connected as, learned at connect. `id` keys the token lock, the inbound
    ledger and the command registration (two bots on one platform never share them)."""

    id: str
    name: str | None = None


type Sink = Callable[[Inbound], Awaitable[None]]
"""Where an adapter hands each inbound; returns once it is durably admitted (or dropped)."""


class Fatal(Exception):
    """A failure retrying cannot fix: the adapter stays down until the config changes."""


@dataclass(frozen=True, slots=True)
class Command:
    """A slash command as a platform's command menu shows it."""

    name: str
    description: str


class Adapter(Protocol):
    """One connection to one platform account (one bot)."""

    @property
    def caps(self) -> AdapterCaps: ...

    async def connect(self) -> Identity:
        """Check the credentials and learn who we are. Raises `Fatal` or a transient error."""
        ...

    async def listen(self, sink: Sink) -> None:
        """Receive until `close` (return) or the connection is lost (raise)."""
        ...

    def render(self, text: str) -> str:
        """Model Markdown as the platform's markup (pure; the gateway measures parts with it)."""
        ...

    async def send(self, out: Outbound) -> SendResult:
        """Write one new message."""
        ...

    async def draft(self, target: ReplyTarget, draft: str, text: str) -> SendResult:
        """Show *text* as the streaming draft *draft* of a reply not yet sent (only when
        `caps.drafts`; a chat that cannot show drafts answers REFUSED and the gateway edits a sent
        message instead). The final text is then sent with `send`."""
        ...

    async def edit(self, message_id: PlatformMessageId, out: Outbound) -> SendResult:
        """Replace the text of a message this adapter sent (only when `caps.edit`)."""
        ...

    async def delete(self, chat: ChatRef, message_id: PlatformMessageId) -> bool:
        """Remove a message this adapter sent (only when `caps.delete`)."""
        ...

    async def typing(self, chat: ChatRef) -> None:
        """Show "typing..." once (the gateway repeats it every `caps.typing_every` seconds)."""
        ...

    async def react(self, chat: ChatRef, message_id: PlatformMessageId, emoji: str | None) -> None:
        """Set (or with None clear) the bot's reaction on a message (only when `caps.reactions`)."""
        ...

    async def fetch(self, media: MediaRef, limit: int) -> bytes:
        """Download an inbound file, refusing more than *limit* bytes (`ValueError`)."""
        ...

    async def resolve(self, out: Outbound) -> SendResult:
        """Settle an UNKNOWN write by its key: OK with the message it made, or REFUSED when it
        never landed (only when `caps.resolves`)."""
        ...

    async def register(self, commands: Sequence[Command]) -> None:
        """Publish the command menu, where the platform has one."""
        ...

    async def close(self) -> None:
        """Stop listening and release the connection. Idempotent."""
        ...


@dataclass(frozen=True, slots=True)
class PlatformSetup:
    """What a plugin platform's factory is handed: the platform's settings for one profile. `secrets` is the
    profile's `.env` over the process environment (read it with `env`); `extra` is the platform's block of
    `config.yaml`; `home_channel` is where notices go when no chat asked ("" when unset). The credentials, the
    block and the environment are left out of the repr, so printing a setup never prints a token."""

    name: str
    plugin: Plugin
    token: str = field(default="", repr=False)
    api_key: str = field(default="", repr=False)
    home_channel: str = ""
    extra: Mapping[str, Any] = field(default_factory=dict, repr=False)
    secrets: Mapping[str, str] = field(default_factory=dict, repr=False)

    def env(self, name: str, default: str | None = None) -> str | None:
        value = self.secrets.get(name)
        return value if value not in (None, "") else default
