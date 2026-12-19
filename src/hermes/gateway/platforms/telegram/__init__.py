"""Telegram: the Bot API through python-telegram-bot (main's client, at main's pin), translated to and from the
gateway's values.

Configured by `TELEGRAM_BOT_TOKEN` (or `telegram.token`). Read from the platform's block or the profile's
environment: `base_url` (a local Bot API server), `TELEGRAM_PROXY`, `TELEGRAM_REQUIRE_MENTION` (off: a group's
every message is for the bot, as in `main`), `drop_pending_on_cold_boot` (off: updates queued while the gateway
was down are answered, as on `main`; a reconnect always keeps them). The library is imported with this module,
which the gateway loads only when Telegram is configured (`PlatformSpec.load`), so nothing of it is on the path of
a start without it.

In: `getUpdates` with the offset of the last update the gateway admitted, so an update is acknowledged only after
the sink returned (a crash replays it; the ledger drops the replay). With `TELEGRAM_WEBHOOK_URL` set, Telegram
pushes each update to that URL instead (`setWebhook`, `main`'s webhook mode, for hosts that sleep until a request
wakes them): it reaches us on `TELEGRAM_WEBHOOK_HOST:TELEGRAM_WEBHOOK_PORT` (all interfaces, 8443) at the URL's
path, must carry `TELEGRAM_WEBHOOK_SECRET` (required: without it anyone who can reach the port could forge
updates, main's GHSA-3vpc-7q5r-276h), and is answered 200 only after the sink returned, so Telegram sends it again
otherwise. A profile other than the launch one is served on the gateway's listener under `/p/<profile>/`, a
path its URL keeps. This is why the library's `Application` and `Updater` are not used: they acknowledge an update
before anyone has handled it. Each update is decoded here once,
from the library's typed `Update`, into an `Inbound`: `private` chats are DMs, `group`/`supergroup` groups (a forum
topic is the thread; the General topic is "1"), `channel` channels; a button press arrives as a message whose text
is the button's data. Out: `sendMessage` with `parse_mode=HTML` (a message Telegram cannot parse is resent once as
plain text), `editMessageText` ("message is not modified" is success), `sendChatAction`, `setMessageReaction`,
`setMyCommands`. Lengths are UTF-16 code units, 4096 per message. Reconnecting, retry-after and the write log are
the gateway's: one call here is one write, never retried.
"""

import asyncio
import contextlib
import dataclasses
import datetime
import hmac
import html
import json
import logging
import urllib.parse
import warnings
import zlib
from collections.abc import Awaitable, Callable, Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Final

import httpx
from telegram import (
    Animation,
    Audio,
    Bot,
    BotCommand,
    BotCommandScopeAllGroupChats,
    BotCommandScopeAllPrivateChats,
    BotCommandScopeDefault,
    Chat,
    Document,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    InputMediaPhoto,
    Message,
    ReactionTypeEmoji,
    ReplyParameters,
    Sticker,
    Update,
    User,
    Video,
    VideoNote,
    Voice,
)
from telegram.error import BadRequest, Forbidden, InvalidToken, NetworkError, RetryAfter, TelegramError, TimedOut
from telegram.request import HTTPXRequest
from telegram.warnings import PTBDeprecationWarning

from hermes.core.i18n import Strings
from hermes.core.scalars import parse_bool, parse_float
from hermes.core.secret import Secret
from hermes.gateway import texts
from hermes.gateway.adapter import Command, Fatal, Listener, Sink
from hermes.gateway.listener.server import Request, Response, serve_on
from hermes.gateway.platforms import approval_card
from hermes.gateway.platforms.telegram import location
from hermes.gateway.platforms.telegram.album import WAIT_SECONDS, Album, wait_seconds
from hermes.gateway.platforms.telegram.location import LiveShares
from hermes.gateway.platforms.telegram.markup import to_html, to_plain
from hermes.gateway.platforms.telegram.menu import Menu
from hermes.gateway.types import (
    AdapterCaps,
    Button,
    Buttons,
    ChatRef,
    ChatType,
    Identity,
    ImageLinks,
    Inbound,
    Length,
    MediaKind,
    MediaRef,
    OutApproval,
    Outbound,
    OutImage,
    OutPictures,
    PlatformMessageId,
    ReplyTarget,
    Resolution,
    Sender,
    SendResult,
    Settle,
    Wait,
    ids,
)
from hermes.gateway.types import Sticker as StickerInfo

if TYPE_CHECKING:
    from hermes.core.home import Home
    from hermes.gateway.config import PlatformSettings

log = logging.getLogger("hermes.gateway.platforms.telegram")

POLL_SECONDS: Final = 25
ALBUM_PACE: Final = 0.25   # how often to ask Telegram for more while an album is held
GENERAL_TOPIC: Final = "1"
_ENGLISH: Final = Strings()   # the card's button labels (`main` worded them in the display language)
CAPTION_CHARS: Final = 1024
ALBUM_LIMIT: Final = 10   # photos one `sendMediaGroup` takes
PHOTO_BURST: Final = 0.8   # `main`'s photo-burst window (HERMES_TELEGRAM_MEDIA_BATCH_DELAY_SECONDS)
_CHAT_TYPES: Final = {Chat.PRIVATE: ChatType.DM, Chat.GROUP: ChatType.GROUP, Chat.SUPERGROUP: ChatType.GROUP,
                      Chat.CHANNEL: ChatType.CHANNEL}
_ALLOWED: Final = (Update.MESSAGE, Update.EDITED_MESSAGE, Update.CALLBACK_QUERY)
_GONE: Final = ("bot was blocked", "chat not found", "bot was kicked", "user is deactivated", "have no rights to send")
# A request that never reached Telegram: nothing happened, the write may be tried again.
_NOT_SENT: Final = (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout)
CAPS: Final = AdapterCaps(max_len=4096, length=Length.UTF16, edit=True, delete=True, typing=True, typing_every=4.0,
                          reactions=True, threads=True, buttons=True, max_parts=8, settle=Settle(), drafts=True,
                          inline_text_files=True, image_links=ImageLinks.NATIVE, pictures=ALBUM_LIMIT,
                          animations_alone=True,
                          files=frozenset({MediaKind.IMAGE, MediaKind.DOCUMENT, MediaKind.VOICE, MediaKind.AUDIO,
                                           MediaKind.VIDEO}))

type Write = Callable[[], Awaitable[Message | bool]]

WEBHOOK_PORT: Final = 8443
SECRET_HEADER: Final = "x-telegram-bot-api-secret-token"
NO_SECRET: Final = (
    "TELEGRAM_WEBHOOK_SECRET is required when TELEGRAM_WEBHOOK_URL is set. Without it, the webhook endpoint accepts "
    "forged updates from anyone who can reach it — see "
    "https://github.com/NousResearch/hermes-agent/security/advisories/GHSA-3vpc-7q5r-276h.\n\n"
    "Generate a secret and set it in your .env:\n  export TELEGRAM_WEBHOOK_SECRET=\"$(openssl rand -hex 32)\"\n\n"
    "Then register it with Telegram when setting the webhook via setWebhook's secret_token parameter.")


@dataclasses.dataclass(frozen=True, slots=True)
class Webhook:
    """Where Telegram pushes updates (`url`) and where that reaches us (`host:port`, the URL's path)."""

    url: str
    secret: Secret
    host: str = ""   # all interfaces, IPv4 and IPv6
    port: int = WEBHOOK_PORT

    @property
    def path(self) -> str:
        return urllib.parse.urlsplit(self.url).path or "/telegram"

    def serves(self, path: str) -> bool:
        """Whether a request for *path* is the push URL's. A profile other than the launch one is mounted on the
        gateway's listener, which hands the handler the path without its `/p/<profile>` prefix, while the URL
        Telegram was given keeps it."""
        if path == self.path:
            return True
        head, _, rest = self.path.removeprefix("/p/").partition("/")
        return self.path.startswith("/p/") and bool(head) and f"/{rest}" == path


class TelegramAdapter:
    listener: Listener | None = None   # set by `create` from the settings (another profile's webhook shares a port)

    def __init__(self, bot: Bot, *, require_mention: bool = False, reactions: bool = False,
                 menu: Menu | None = None, webhook: Webhook | None = None, drop_pending: bool = False,
                 album_wait: float = WAIT_SECONDS, photo_burst: float = PHOTO_BURST) -> None:
        # `main`: reactions off unless TELEGRAM_REACTIONS; photos sent one by one held `photo_burst` for more
        self.caps = dataclasses.replace(CAPS, reactions=reactions, settle=Settle(media=photo_burst))
        self.bot = bot
        self.menu = menu or Menu()
        self.require_mention = require_mention
        self.webhook = webhook
        self.drop_pending = drop_pending
        self.album_wait = album_wait
        self.me: User | None = None   # who `getMe` says we are, once connected
        self.offset: int | None = None
        self._booted = False   # a later connect is a reconnect: it never drops what Telegram queued
        self.live = LiveShares()
        self._closed = asyncio.Event()

    async def connect(self) -> Identity:
        me = await self._open()
        drop = self._drop_now()
        if self.webhook is None:
            await self.bot.delete_webhook(drop_pending_updates=drop)
        else:
            await self._set_webhook(self.webhook, drop)
        self._booted = True
        return Identity(str(me.id), me.username)

    async def open_to_send(self) -> None:
        """`getMe` only: a send from outside the gateway leaves its webhook or polling as it is (`SendsAlone`)."""
        await self._open()

    async def _open(self) -> User:
        self._closed.clear()
        try:
            await self.bot.initialize()   # getMe
        except InvalidToken as refused:
            raise Fatal(f"Telegram bot token rejected: {refused}. The token is invalid or was revoked — "
                        "generate a new one with @BotFather and update TELEGRAM_BOT_TOKEN.") from None
        except TelegramError as error:   # retried by the supervisor; `main`'s state text for it
            raise ConnectionError(f"Telegram startup failed: {error}") from error
        self.me = self.bot.bot
        return self.me

    def _drop_now(self) -> bool:
        """Whether this connect asks Telegram to discard the updates it queued: only a cold boot, only when the
        user said so; the choice is logged (a command that never ran is otherwise invisible, main #71811)."""
        if self._booted:
            return False
        log.info("Cold boot: %s Telegram updates queued while offline "
                 "(platforms.telegram.extra.drop_pending_on_cold_boot: %s)",
                 "dropping" if self.drop_pending else "preserving", "true" if self.drop_pending else "false")
        return self.drop_pending

    async def _set_webhook(self, hook: Webhook, drop: bool) -> None:
        """`setWebhook`. A refusal fails this connect, which the supervisor retries, so one transient failure
        never leaves the webhook unset (main 8bfe13bf17)."""
        try:
            await self.bot.set_webhook(hook.url, secret_token=hook.secret.reveal(), allowed_updates=_ALLOWED,
                                       drop_pending_updates=drop)
        except TelegramError as error:
            raise ConnectionError(f"Telegram setWebhook failed: {error}") from error

    async def listen(self, sink: Sink) -> None:
        if self.webhook is not None:
            await self._serve(self.webhook, sink)
            return
        albums: dict[tuple[str, str], Album] = {}   # held until their wait is over, each unacknowledged till given
        handled = (self.offset or 0) - 1   # the newest update read; Telegram sends a held album's again until acked
        while not self._closed.is_set():
            if albums:   # Telegram answers at once while held items are unacknowledged: ask at a pace
                due = min(album.due(self.album_wait) for album in albums.values())
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(self._closed.wait(), min(due, ALBUM_PACE))
                if self._closed.is_set():
                    return
                await self._give_due(albums, sink, handled)
            wait = 0 if albums else POLL_SECONDS
            poll = asyncio.create_task(self.bot.get_updates(
                offset=self.offset, timeout=wait, read_timeout=wait + 10, allowed_updates=_ALLOWED))
            closed = asyncio.create_task(self._closed.wait())
            try:
                await asyncio.wait({poll, closed}, return_when=asyncio.FIRST_COMPLETED)
            finally:
                # A supervisor can cancel listen() directly, without calling close first.
                closed.cancel()
                poll.cancel()
                await asyncio.gather(closed, poll, return_exceptions=True)
            if self._closed.is_set():
                return
            for update in poll.result():
                if update.update_id <= handled:
                    continue   # an item of a held album, sent again until it is acknowledged
                handled = update.update_id
                inbound = await self._inbound(update)
                key = _album_key(update, inbound)
                if key is not None and inbound is not None:
                    if key in albums:
                        albums[key].add(inbound, update.update_id)
                    else:
                        albums[key] = Album.start(key, inbound, update.update_id)
                    continue
                if inbound is not None:
                    for held in [k for k in albums if k[0] == inbound.chat.chat_id]:   # the chat's order is kept
                        await sink(albums.pop(held).inbound())
                    await sink(inbound)
                self.offset = _acknowledged(albums, handled)
            await self._give_due(albums, sink, handled)

    async def _give_due(self, albums: dict[tuple[str, str], Album], sink: Sink, handled: int) -> None:
        """Each held album whose wait is over to the sink as one message, then acknowledged."""
        for key in [k for k, album in albums.items() if not album.due(self.album_wait)]:
            await sink(albums.pop(key).inbound())
        self.offset = _acknowledged(albums, handled)

    async def _serve(self, hook: Webhook, sink: Sink) -> None:
        """Telegram's pushes, each answered 200 once the sink admitted it (anything else: Telegram retries)."""
        secret = hook.secret.reveal().encode()

        albums: dict[tuple[str, str], Album] = {}
        async with asyncio.TaskGroup() as group:   # the albums being held; a sink that fails ends the server
            async def handle(request: Request) -> Response:
                if not hook.serves(request.path):
                    return Response(404)
                if request.method != "POST":
                    return Response(405)
                if not hmac.compare_digest(request.headers.get(SECRET_HEADER, "").encode(), secret):
                    log.warning("telegram: refused a webhook request without the secret token from %s", request.peer)
                    return Response(403)
                try:
                    update = Update.de_json(json.loads(request.body), self.bot)
                except (ValueError, TypeError, KeyError):
                    return Response(400)
                if update is None:
                    return Response(400)
                inbound = await self._inbound(update)
                key = _album_key(update, inbound)
                if key is not None and inbound is not None and key in albums:
                    albums[key].add(inbound, update.update_id)
                elif key is not None and inbound is not None:
                    # Held, and this push answered at once: Telegram pushes the album's next item only after
                    # this answer, so holding the answer until the album is given would split it.
                    albums[key] = Album.start(key, inbound, update.update_id)
                    group.create_task(self._give_when_due(albums, key, sink))
                elif inbound is not None:
                    await sink(inbound)
                return Response(200)

            server = await serve_on(self.listener, handle, hook.host, hook.port)
            log.info("telegram: webhook server listening on %s:%d%s",
                     hook.host or "* (all interfaces, IPv4+IPv6)", hook.port, hook.path)
            try:
                await self._closed.wait()
            finally:
                server.close()

    async def _give_when_due(self, albums: dict[tuple[str, str], Album], key: tuple[str, str], sink: Sink) -> None:
        album = albums[key]
        while (left := album.due(self.album_wait)) > 0:   # each later item moves the album's wait on
            album.arrived.clear()
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(album.arrived.wait(), left)
        await sink(albums.pop(key).inbound())

    # --- in: one typed update to one Inbound ---------------------------------------------------

    async def _inbound(self, update: Update) -> Inbound | None:
        if (query := update.callback_query) is not None:
            await self._quietly(query.answer)
            message = query.message if isinstance(query.message, Message) else None
            return None if message is None else self._message(
                message, query.from_user, query.data or "", f"cb{query.id}", edit=0, addressed=True)
        message = update.edited_message or update.message
        if message is None:
            return None
        sender = message.from_user
        if sender is not None and self._ours(sender):
            return None
        located = message.venue.location if message.venue is not None else message.location
        if located is not None and self.live.redundant(message, located):
            return None
        text = location.text(located, message.venue) if located is not None else message.text or message.caption or ""
        edit = update.update_id if update.edited_message is not None else 0
        return self._message(message, sender, text, str(message.message_id), edit=edit,
                             addressed=self._addressed(message, text))

    def _message(self, message: Message, sender: User | None, text: str, ident: str, *, edit: int,
                 addressed: bool) -> Inbound:
        chat = message.chat
        kind = _CHAT_TYPES.get(chat.type, ChatType.DM)
        thread = message.message_thread_id
        if chat.is_forum:
            thread = thread if message.is_topic_message else int(GENERAL_TOPIC)
        title = chat.title or " ".join(filter(None, (chat.first_name, chat.last_name))) or None
        reply = message.reply_to_message
        quote = message.quote.text if message.quote is not None else None
        when = message.edit_date or message.date
        return Inbound(
            chat=ChatRef("telegram", ids.chat_id(str(chat.id)), kind, name=title,
                         thread_id=ids.thread_id(str(thread)) if thread is not None and kind is not ChatType.DM
                         else None),
            sender=_sender(sender),
            message_id=ids.platform_message_id(ident), text=text,
            at=when.timestamp() if when is not None else 0.0, edit=edit,
            media=_media(message),
            reply_to=ids.platform_message_id(str(reply.message_id)) if reply is not None else None,
            reply_text=quote or (reply.text or reply.caption if reply is not None else None),
            reply_own=reply is not None and self._ours(reply.from_user),
            addressed=addressed)

    def _addressed(self, message: Message, text: str) -> bool:
        if message.chat.type == Chat.PRIVATE or not self.require_mention:
            return True
        username = self.me.username if self.me is not None else ""
        reply = message.reply_to_message
        replied = reply is not None and self._ours(reply.from_user)
        return replied or text.startswith("/") or (bool(username) and f"@{username}".lower() in text.lower())

    def _ours(self, user: User | None) -> bool:
        return user is not None and self.me is not None and user.id == self.me.id

    # --- out ---------------------------------------------------------------------------------

    def render(self, text: str) -> str:
        return to_html(text)

    async def send(self, out: Outbound) -> SendResult:
        if out.file is not None:
            return await self._send_file(out)
        if isinstance(out.native, OutImage):
            return await self._send_linked(out, out.native)
        if isinstance(out.native, OutPictures):
            return await self._send_album(out, out.native)
        chat, thread = _where(out.target.chat)
        card = approval_html(out.native) if isinstance(out.native, OutApproval) else None
        if card is not None and Length.UTF16.measure(card) > CAPS.max_len:
            card = None   # past one message: the gateway's own card fits one, and nothing is cut with Allow offered
        buttons = approval_buttons(out.native) if isinstance(out.native, OutApproval) else out.buttons
        markup = InlineKeyboardMarkup([[InlineKeyboardButton(b.label, callback_data=b.data[:64]) for b in row]
                                       for row in buttons]) if buttons else None
        reply = _reply_to(out.target)

        body = card if card is not None else to_html(out.text)

        def html(thread: int | None) -> Write:
            return lambda: self.bot.send_message(chat, body, parse_mode="HTML",
                                                 disable_notification=out.silent, message_thread_id=thread,
                                                 reply_parameters=reply, reply_markup=markup)

        def plain(thread: int | None) -> Write:
            return lambda: self.bot.send_message(chat, to_plain(out.text), disable_notification=out.silent,
                                                 message_thread_id=thread, reply_parameters=reply,
                                                 reply_markup=markup)

        return await self._write(html, plain, thread)

    async def _send_file(self, out: Outbound) -> SendResult:
        """One file: `sendPhoto`, `sendVoice`, `sendAudio`, `sendVideo` or `sendDocument`; a caption is plain text
        cut to Telegram's 1024 characters, as `main` sends it. A photo Telegram will not take (too large, not an
        image it reads) is sent again as a document."""
        assert out.file is not None
        path = Path(out.file.path)
        try:
            data = await asyncio.to_thread(path.read_bytes)
        except OSError as error:
            return SendResult.refused(f"cannot read {path}: {error}")
        chat, thread = _where(out.target.chat)
        caption, html = _caption(out.file.caption or "")
        upload = _Upload(chat, data, path.name, caption, html, out.silent, thread, _reply_to(out.target))
        result = await self._one(lambda: upload.send(self.bot, out.file.kind if out.file else MediaKind.DOCUMENT))
        if out.file.kind is MediaKind.IMAGE and result.outcome.value == "refused" and result.retry_after is None \
                and not result.gone:
            return await self._one(lambda: upload.send(self.bot, MediaKind.DOCUMENT))
        return result

    async def _send_linked(self, out: Outbound, image: OutImage) -> SendResult:
        """A picture the reply links, by its URL (Telegram fetches it): `sendAnimation` for a GIF, else
        `sendPhoto`, the caption plain and cut to 1024 characters, as `main` sends them."""
        chat, thread = _where(out.target.chat)
        caption, reply = image.alt[:CAPTION_CHARS] or None, _reply_to(out.target)
        if image.animated:
            return await self._one(lambda: self.bot.send_animation(
                chat, image.url, caption=caption, disable_notification=out.silent, message_thread_id=thread,
                reply_parameters=reply))
        return await self._one(lambda: self.bot.send_photo(
            chat, image.url, caption=caption, disable_notification=out.silent, message_thread_id=thread,
            reply_parameters=reply))

    async def _send_album(self, out: Outbound, pictures: OutPictures) -> SendResult:
        """Several pictures as one album (`sendMediaGroup`): a linked one by its URL, a file by its bytes, each
        with its caption plain and cut to 1024 characters, as `main`'s `telegram_album.send_photo_album`."""
        media: list[InputMediaPhoto] = []
        for item in pictures.items:
            if isinstance(item, OutImage):
                media.append(InputMediaPhoto(item.url, caption=item.alt[:CAPTION_CHARS] or None))
                continue
            path = Path(item.path)
            try:
                data = await asyncio.to_thread(path.read_bytes)
            except OSError as error:
                return SendResult.refused(f"cannot read {path}: {error}")
            media.append(InputMediaPhoto(data, caption=(item.caption or "")[:CAPTION_CHARS] or None,
                                         filename=path.name))
        chat, thread = _where(out.target.chat)
        try:
            sent = await self.bot.send_media_group(chat, media, disable_notification=out.silent,
                                                   message_thread_id=thread, reply_parameters=_reply_to(out.target))
        except TelegramError as error:
            return _failed(error)
        return SendResult.ok(str(sent[0].message_id) if sent else None)

    async def draft(self, target: ReplyTarget, draft: str, text: str) -> SendResult:
        """`sendMessageDraft` (Bot API 9.5): private chats only, as `main` streams DMs."""
        if not target.chat.is_dm:
            return SendResult.refused("drafts are shown in private chats only")
        number = int(draft) if draft.isdigit() else zlib.crc32(draft.encode()) or 1   # a non-zero int
        chat, thread = _where(target.chat)
        result = await self._write(
            lambda thread: lambda: self.bot.send_message_draft(int(chat), number, to_html(text), thread,
                                                               parse_mode="HTML"),
            lambda thread: lambda: self.bot.send_message_draft(int(chat), number, to_plain(text), thread),
            thread)
        return SendResult.ok(None) if result.outcome.value == "ok" else result

    async def edit(self, message_id: PlatformMessageId, out: Outbound) -> SendResult:
        chat, number = out.target.chat.chat_id, int(message_id)
        body = to_html(out.text)
        if isinstance(out.native, OutApproval) and out.native.resolved is not None:
            body = resolved_html(out.native, out.native.resolved)
        result = await self._write(   # no reply_markup: the edit takes a pressed card's buttons away
            lambda _thread: lambda: self.bot.edit_message_text(body, chat, number, parse_mode="HTML"),
            lambda _thread: lambda: self.bot.edit_message_text(to_plain(out.text), chat, number),
            None)
        return SendResult.ok(message_id) if result.outcome.value == "ok" else result

    async def _write(self, html: Callable[[int | None], Write], plain: Callable[[int | None], Write],
                     thread: int | None) -> SendResult:
        """One write: HTML first; Telegram refusing the markup sends it once as plain text, and a topic that is gone
        sends it once to the chat itself."""
        markup = True
        for _ in range(3):
            try:
                return _sent(await (html if markup else plain)(thread)())
            except BadRequest as refused:
                description = refused.message.lower()
                if "not modified" in description:
                    return SendResult.ok(None)
                if "parse entities" in description and markup:
                    markup = False
                    continue
                if "thread not found" in description and thread is not None:
                    thread = None
                    continue
                return SendResult.refused(str(refused), gone=any(reason in description for reason in _GONE))
            except TelegramError as error:
                return _failed(error)
        return SendResult.refused("refused three times")

    async def _one(self, write: Write) -> SendResult:
        try:
            return _sent(await write())
        except TelegramError as error:
            return _failed(error)

    async def delete(self, chat: ChatRef, message_id: PlatformMessageId) -> bool:
        return await self._quietly(lambda: self.bot.delete_message(chat.chat_id, int(message_id)))

    async def typing(self, chat: ChatRef) -> None:
        thread = int(chat.thread_id) if chat.thread_id and chat.thread_id.isdigit() else None
        await self._quietly(lambda: self.bot.send_chat_action(chat.chat_id, "typing", message_thread_id=thread))

    async def react(self, chat: ChatRef, message_id: PlatformMessageId, emoji: str | None) -> None:
        reaction = [ReactionTypeEmoji(emoji)] if emoji else []
        await self._quietly(lambda: self.bot.set_message_reaction(chat.chat_id, int(message_id), reaction))

    async def fetch(self, media: MediaRef, limit: int) -> bytes:
        found = await self.bot.get_file(media.ref)
        if found.file_size is not None and found.file_size > limit:
            raise ValueError(f"the file is larger than {limit} bytes")
        data = bytes(await found.download_as_bytearray())
        if len(data) > limit:
            raise ValueError(f"the file is larger than {limit} bytes")
        return data

    async def resolve(self, out: Outbound) -> SendResult:
        return SendResult.refused("Telegram cannot look a message up by key")

    async def register(self, commands: Sequence[Command]) -> None:
        listed = [BotCommand(entry["command"], entry["description"]) for entry in self.menu.entries(commands)]
        for scope in (BotCommandScopeDefault(), BotCommandScopeAllPrivateChats(), BotCommandScopeAllGroupChats()):
            await self._quietly(lambda scope=scope: self.bot.set_my_commands(listed, scope=scope))

    async def close(self) -> None:
        self._closed.set()
        await self._quietly(self.bot.shutdown)

    async def _quietly(self, call: Callable[[], Awaitable[object]]) -> bool:
        try:
            await call()
        except TelegramError as error:
            log.debug("telegram call failed: %s", error)
            return False
        return True


REASON_BUDGET: Final = 500   # `main`'s `_EA_REASON_BUDGET`: UTF-16 units of the escaped reason


def approval_html(card: OutApproval) -> str:
    """The approval card as `main`'s Telegram drew it: the header in bold, the command in `<pre>`, the
    reason cut to `REASON_BUDGET` after escaping (`...` when cut), the deadline line."""
    reason = approval_card.fit(card.reason, REASON_BUDGET, _escaped_units)
    text = (f"⚠️ <b>{html.escape(card.header)}</b>\n\n<pre>{html.escape(card.command)}</pre>\n\n"
            f"{html.escape(card.reason_label)}: {html.escape(reason)}")
    return text + (f"\n\n{html.escape(card.deadline)}" if card.deadline else "")


def resolved_html(card: OutApproval, resolution: Resolution) -> str:
    """A pressed card as `main`'s Telegram redrew it (`edit_keeping_prompt`): the card without its deadline line,
    then "— " and what the press came to; only that line where the card would no longer fit one message."""
    line = html.escape(texts.resolution_line(resolution, _ENGLISH))
    body = f"{approval_html(dataclasses.replace(card, deadline=None))}\n\n— {line}"
    return body if Length.UTF16.measure(body) <= CAPS.max_len else line


def approval_buttons(card: OutApproval) -> Buttons:
    """The card's choices as `main`'s Telegram drew them: its shorter labels (two share a row on a phone,
    `platform.telegram.approval.action_*`), two to a row."""
    row = [Button(_ENGLISH(f"platform.telegram.approval.action_{c.decision.value}"), c.button.data)
           for c in card.choices]
    return tuple(tuple(row[i:i + 2]) for i in range(0, len(row), 2))


def _escaped_units(text: str) -> int:
    """UTF-16 units of *text* once HTML-escaped (what Telegram counts of the card)."""
    return len(html.escape(text).encode("utf-16-le")) // 2


@dataclasses.dataclass(frozen=True, slots=True)
class _Upload:
    """One file to write, and the method that writes its kind (anything without its own is a document)."""

    chat: str
    data: bytes
    name: str
    caption: str   # "" for none
    html: bool     # the caption is Telegram HTML (else plain text)
    silent: bool
    thread: int | None
    reply: ReplyParameters | None

    async def send(self, bot: Bot, kind: MediaKind) -> Message:
        match kind:
            case MediaKind.IMAGE:
                return await bot.send_photo(self.chat, self.data, caption=self.caption or None,
                                            parse_mode="HTML" if self.html else None, filename=self.name,
                                            disable_notification=self.silent, message_thread_id=self.thread,
                                            reply_parameters=self.reply)
            case MediaKind.VOICE:
                return await bot.send_voice(self.chat, self.data, caption=self.caption or None,
                                            parse_mode="HTML" if self.html else None, filename=self.name,
                                            disable_notification=self.silent, message_thread_id=self.thread,
                                            reply_parameters=self.reply)
            case MediaKind.AUDIO:
                return await bot.send_audio(self.chat, self.data, caption=self.caption or None,
                                            parse_mode="HTML" if self.html else None, filename=self.name,
                                            disable_notification=self.silent, message_thread_id=self.thread,
                                            reply_parameters=self.reply)
            case MediaKind.VIDEO:
                return await bot.send_video(self.chat, self.data, caption=self.caption or None,
                                            parse_mode="HTML" if self.html else None, filename=self.name,
                                            disable_notification=self.silent, message_thread_id=self.thread,
                                            reply_parameters=self.reply)
            case _:
                return await bot.send_document(self.chat, self.data, caption=self.caption or None,
                                               parse_mode="HTML" if self.html else None, filename=self.name,
                                               disable_notification=self.silent, message_thread_id=self.thread,
                                               reply_parameters=self.reply)


def _caption(markdown: str) -> tuple[str, bool]:
    """A file's caption as a reply is shown (the model's Markdown as Telegram HTML, as `main`'s standalone sender
    formats it), or as plain text cut to Telegram's limit when the words alone do not fit it."""
    plain = to_plain(markdown)
    if not markdown.strip() or len(plain) > CAPTION_CHARS:
        return plain[:CAPTION_CHARS], False
    return to_html(markdown), True


def _sent(result: Message | bool) -> SendResult:
    return SendResult.ok(str(result.message_id) if isinstance(result, Message) else None)


def _failed(error: TelegramError) -> SendResult:
    """What a refused or lost write means for the gateway: wait and retry (429), never again (403, a chat that is
    gone), nothing happened (the request never left), or it may have landed (sent, no answer)."""
    match error:
        case RetryAfter():
            return SendResult.refused(str(error), retry_after=Wait.parse(_seconds(error.retry_after)))
        case Forbidden():
            return SendResult.refused(str(error), gone=True)
        case BadRequest():   # Telegram answered 400: nothing was sent (the library derives it from NetworkError)
            return SendResult.refused(str(error), gone=any(reason in str(error).lower() for reason in _GONE))
        case TimedOut() | NetworkError() if isinstance(error.__cause__, _NOT_SENT):
            return SendResult.refused(str(error))
        case TimedOut() | NetworkError():
            return SendResult.unknown(str(error))
        case _:
            return SendResult.refused(str(error), gone=any(reason in str(error).lower() for reason in _GONE))


def _where(chat: ChatRef) -> tuple[str, int | None]:
    """The chat id and the topic a write goes to (the General topic is written to without one)."""
    thread = chat.thread_id
    return chat.chat_id, int(thread) if thread and thread != GENERAL_TOPIC and thread.isdigit() else None


def _reply_to(target: ReplyTarget) -> ReplyParameters | None:
    reply = target.reply_to
    return ReplyParameters(int(reply), allow_sending_without_reply=True) if reply and reply.isdigit() else None


def _sender(user: User | None) -> Sender:
    if user is None:
        return Sender(None, None)
    name = " ".join(filter(None, (user.first_name, user.last_name))) or user.username
    return Sender(ids.user_id(str(user.id)), name, is_bot=user.is_bot)


def _seconds(value: int | float | datetime.timedelta | None) -> float | None:
    return value.total_seconds() if isinstance(value, datetime.timedelta) else value


def _media(message: Message) -> tuple[MediaRef, ...]:
    """What the message carries, one `MediaRef` per attachment (the largest size of a photo)."""
    found: list[MediaRef] = []
    if message.photo:
        best = message.photo[-1]
        found.append(MediaRef(MediaKind.IMAGE, best.file_id, "image/jpeg", None, best.file_size))
    with warnings.catch_warnings():   # durations: int today, timedelta in the library's next major version
        warnings.simplefilter("ignore", PTBDeprecationWarning)
        items: tuple[tuple[MediaKind, Voice | Audio | Video | VideoNote | Animation | Document | Sticker | None],
                     ...] = ((MediaKind.VOICE, message.voice), (MediaKind.AUDIO, message.audio),
                             (MediaKind.VIDEO, message.video), (MediaKind.DOCUMENT, message.document),
                             (MediaKind.STICKER, message.sticker))
        for kind, item in items:
            match item:
                case None:
                    continue
                case Voice():
                    found.append(MediaRef(kind, item.file_id, item.mime_type, None, item.file_size,
                                          _seconds(item.duration)))
                case Audio() | Video():
                    found.append(MediaRef(kind, item.file_id, item.mime_type, item.file_name, item.file_size,
                                          _seconds(item.duration)))
                case Document():
                    found.append(MediaRef(kind, item.file_id, item.mime_type, item.file_name, item.file_size))
                case Sticker():
                    about = StickerInfo(item.file_unique_id, item.emoji or "", item.set_name or "",
                                        item.is_animated or item.is_video)
                    found.append(MediaRef(kind, item.file_id, None, None, item.file_size, sticker=about))
                case _:
                    continue
    return tuple(found)


def _acknowledged(albums: dict[tuple[str, str], Album], handled: int) -> int:
    """The offset to poll from: past every update read, but not past a held album's first item."""
    return min((album.updates[0] for album in albums.values()), default=handled + 1)


def _album_key(update: Update, inbound: Inbound | None) -> tuple[str, str] | None:
    """(chat id, `media_group_id`) when *update* is a new item of an album (an edit of one is its own message)."""
    message = update.message
    if inbound is None or message is None or message.media_group_id is None:
        return None
    return (str(message.chat_id), str(message.media_group_id))


def build(token: Secret, base_url: str, proxy: str | None) -> Bot:
    """The library's client for *token* at *base_url* (a local Bot API server, or Telegram's), through *proxy*.
    Long polls get their own connection, so a write never waits behind one."""
    base = base_url.rstrip("/")
    return Bot(token.reveal(), base_url=f"{base}/bot", base_file_url=f"{base}/file/bot",
               request=HTTPXRequest(connection_pool_size=8, proxy=proxy, connect_timeout=10.0, read_timeout=20.0,
                                    write_timeout=60.0, media_write_timeout=60.0),
               get_updates_request=HTTPXRequest(connection_pool_size=1, proxy=proxy, connect_timeout=10.0,
                                                read_timeout=POLL_SECONDS + 10.0))


def create(settings: PlatformSettings, home: Home) -> TelegramAdapter:
    token = settings.token or settings.secret("TELEGRAM_BOT_TOKEN")
    if not token:
        raise Fatal("Telegram needs TELEGRAM_BOT_TOKEN")
    base = str(settings.extra.get("base_url") or settings.env("TELEGRAM_BASE_URL") or "https://api.telegram.org")
    proxy = settings.env("TELEGRAM_PROXY") or settings.extra.get("proxy_url") or settings.env("HTTPS_PROXY")
    mention = parse_bool(settings.env("TELEGRAM_REQUIRE_MENTION", str(settings.extra.get("require_mention", ""))),
                         default=False)
    reactions = parse_bool(settings.env("TELEGRAM_REACTIONS", str(settings.extra.get("reactions", ""))),
                           default=False)
    adapter = TelegramAdapter(build(token, base, str(proxy) if proxy else None), require_mention=mention,
                              reactions=reactions, menu=Menu.parse(settings.extra.get("command_menu")),
                              webhook=_webhook(settings),
                              drop_pending=parse_bool(str(settings.extra.get("drop_pending_on_cold_boot", "")),
                                                      default=False),
                              album_wait=wait_seconds(settings.extra.get("media_group_wait_seconds", WAIT_SECONDS)),
                              photo_burst=parse_float(settings.env("HERMES_TELEGRAM_MEDIA_BATCH_DELAY_SECONDS"),
                                                      PHOTO_BURST, lo=0.0, hi=60.0))
    adapter.listener = settings.listener
    return adapter


def _webhook(settings: PlatformSettings) -> Webhook | None:
    """Webhook mode when `TELEGRAM_WEBHOOK_URL` is set (from the profile's own secrets, never another profile's)."""
    url = settings.secret("TELEGRAM_WEBHOOK_URL")
    if url is None:
        return None
    secret = settings.secret("TELEGRAM_WEBHOOK_SECRET")
    if secret is None:
        raise Fatal(NO_SECRET)
    port = (settings.env("TELEGRAM_WEBHOOK_PORT") or "").strip()
    host = ((settings.env("TELEGRAM_WEBHOOK_HOST") or "").strip()
            or str(settings.extra.get("webhook_host") or "").strip())
    return Webhook(url.reveal(), secret, host, int(port) if port.isdigit() else WEBHOOK_PORT)
