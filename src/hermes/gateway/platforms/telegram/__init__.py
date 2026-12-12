"""Telegram: the Bot API by long polling, translated to and from the gateway's values.

Configured by `TELEGRAM_BOT_TOKEN` (or `telegram.token`). Read from the platform's block or the
profile's environment: `base_url` (a local Bot API server), `TELEGRAM_PROXY`,
`TELEGRAM_REQUIRE_MENTION` (off: a group's every message is for the bot, as in `main`).

In: `getUpdates` with the offset of the last update the gateway admitted, so an update is
acknowledged only after the sink returned (a crash replays it; the ledger drops the replay).
`private` chats are DMs, `group`/`supergroup` groups (a forum topic is the thread; the General
topic is "1"), `channel` channels. A button press arrives as a message whose text is the button's
data. Out: `sendMessage` with `parse_mode=HTML` (a message Telegram cannot parse is resent once as
plain text), `editMessageText` ("message is not modified" is success), `sendChatAction`,
`setMessageReaction`, `setMyCommands`. Lengths are UTF-16 code units, 4096 per message.
"""

import asyncio
import dataclasses
import logging
import zlib
from collections.abc import Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Any

from hermes.core.scalars import parse_bool
from hermes.gateway.adapter import Command, Fatal, Sink
from hermes.gateway.platforms.telegram.bot_api import Bot, Lost, NotSent, Refused
from hermes.gateway.platforms.telegram.markup import to_html, to_plain
from hermes.gateway.platforms.telegram.menu import Menu
from hermes.gateway.types import (
    AdapterCaps,
    ChatRef,
    ChatType,
    Identity,
    Inbound,
    Length,
    MediaKind,
    MediaRef,
    Outbound,
    OutFile,
    PlatformMessageId,
    ReplyTarget,
    Sender,
    SendResult,
    Settle,
    Wait,
    ids,
)

if TYPE_CHECKING:
    from hermes.core.home import Home
    from hermes.gateway.config import PlatformSettings

log = logging.getLogger("hermes.gateway.platforms.telegram")

POLL_SECONDS = 25
GENERAL_TOPIC = "1"
_CHAT_TYPES = {"private": ChatType.DM, "group": ChatType.GROUP, "supergroup": ChatType.GROUP,
               "channel": ChatType.CHANNEL}
_FILE_METHODS = {MediaKind.IMAGE: ("sendPhoto", "photo"), MediaKind.VOICE: ("sendVoice", "voice"),
                 MediaKind.AUDIO: ("sendAudio", "audio"), MediaKind.VIDEO: ("sendVideo", "video")}
_GONE = ("bot was blocked", "chat not found", "bot was kicked", "user is deactivated", "have no rights to send")
CAPS = AdapterCaps(max_len=4096, length=Length.UTF16, edit=True, delete=True, typing=True, typing_every=4.0,
                   reactions=True, threads=True, buttons=True, max_parts=8, settle=Settle(), drafts=True,
                   inline_text_files=True,
                   files=frozenset({MediaKind.IMAGE, MediaKind.DOCUMENT, MediaKind.VOICE, MediaKind.AUDIO,
                                    MediaKind.VIDEO}))


class TelegramAdapter:
    def __init__(self, bot: Bot, *, require_mention: bool = False, reactions: bool = False,
                 menu: Menu | None = None) -> None:
        self.caps = dataclasses.replace(CAPS, reactions=reactions)   # `main`: off unless TELEGRAM_REACTIONS
        self.bot = bot
        self.menu = menu or Menu()
        self.require_mention = require_mention
        self.me: dict[str, Any] = {}
        self.offset: int | None = None
        self._closed = asyncio.Event()

    async def connect(self) -> Identity:
        self._closed.clear()
        try:
            self.me = await self.bot.call("getMe")
        except Refused as refused:
            if refused.code in (401, 404):
                raise Fatal(f"Telegram bot token rejected: {refused}. The token is invalid or was revoked — "
                            "generate a new one with @BotFather and update TELEGRAM_BOT_TOKEN.") from None
            raise
        await self.bot.call("deleteWebhook", {"drop_pending_updates": False})
        return Identity(str(self.me["id"]), self.me.get("username"))

    async def listen(self, sink: Sink) -> None:
        while not self._closed.is_set():
            params: dict[str, Any] = {"timeout": POLL_SECONDS,
                                      "allowed_updates": ["message", "edited_message", "callback_query"]}
            if self.offset is not None:
                params["offset"] = self.offset
            poll = asyncio.create_task(self.bot.updates(params, POLL_SECONDS + 10))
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
            for update in poll.result() or ():
                inbound = await self._inbound(update)
                if inbound is not None:
                    await sink(inbound)
                self.offset = int(update["update_id"]) + 1

    async def _inbound(self, update: dict[str, Any]) -> Inbound | None:
        if "callback_query" in update:
            query = update["callback_query"]
            await self._quietly("answerCallbackQuery", {"callback_query_id": query["id"]})
            message = query.get("message") or {}
            return self._message(message, query.get("from") or {}, str(query.get("data") or ""),
                                 f"cb{query['id']}", edit=0, addressed=True)
        edited = "edited_message" in update
        message = update.get("edited_message") or update.get("message")
        if not message:
            return None
        sender = message.get("from") or {}
        if sender.get("id") == self.me.get("id"):
            return None
        text = message.get("text") or message.get("caption") or ""
        return self._message(message, sender, text, str(message["message_id"]),
                             edit=int(update["update_id"]) if edited else 0, addressed=self._addressed(message, text))

    def _message(self, message: dict[str, Any], sender: dict[str, Any], text: str, ident: str, *, edit: int,
                 addressed: bool) -> Inbound:
        chat = message.get("chat") or {}
        kind = _CHAT_TYPES.get(str(chat.get("type")), ChatType.DM)
        thread = message.get("message_thread_id")
        if chat.get("is_forum"):
            thread = thread if message.get("is_topic_message") else GENERAL_TOPIC
        name = " ".join(filter(None, (sender.get("first_name"), sender.get("last_name")))) or sender.get("username")
        title = chat.get("title") or " ".join(filter(None, (chat.get("first_name"), chat.get("last_name")))) or None
        reply = message.get("reply_to_message") or {}
        quote = (message.get("quote") or {}).get("text")
        return Inbound(
            chat=ChatRef("telegram", ids.chat_id(str(chat.get("id"))), kind, name=title,
                         thread_id=ids.thread_id(str(thread)) if thread is not None and kind is not ChatType.DM
                         else None),
            sender=Sender(ids.user_id(str(sender["id"])) if sender.get("id") is not None else None, name,
                          is_bot=bool(sender.get("is_bot"))),
            message_id=ids.platform_message_id(ident), text=text,
            at=float(message.get("edit_date") or message.get("date") or 0), edit=edit,
            media=_media(message),
            reply_to=ids.platform_message_id(str(reply["message_id"])) if reply.get("message_id") else None,
            reply_text=quote or reply.get("text") or reply.get("caption"),
            reply_own=bool(reply) and (reply.get("from") or {}).get("id") == self.me.get("id"), addressed=addressed)

    def _addressed(self, message: dict[str, Any], text: str) -> bool:
        if (message.get("chat") or {}).get("type") == "private" or not self.require_mention:
            return True
        username = self.me.get("username") or ""
        replied = ((message.get("reply_to_message") or {}).get("from") or {}).get("id") == self.me.get("id")
        return replied or text.startswith("/") or (bool(username) and f"@{username}".lower() in text.lower())

    # --- out ---------------------------------------------------------------------------------

    def render(self, text: str) -> str:
        return to_html(text)

    async def send(self, out: Outbound) -> SendResult:
        if out.file is not None:
            return await self._send_file(out)
        params = self._target(out) | {"text": to_html(out.text), "parse_mode": "HTML",
                                      "disable_notification": out.silent}
        if out.target.reply_to and out.target.reply_to.isdigit():
            params["reply_parameters"] = {"message_id": int(out.target.reply_to), "allow_sending_without_reply": True}
        if out.buttons:
            params["reply_markup"] = {"inline_keyboard": [[{"text": b.label, "callback_data": b.data[:64]}
                                                           for b in row] for row in out.buttons]}
        return await self._write("sendMessage", params, out.text)

    async def _send_file(self, out: Outbound) -> SendResult:
        """One file: `sendPhoto`, `sendVoice`, `sendAudio`, `sendVideo` or `sendDocument`; a caption
        is plain text cut to Telegram's 1024 characters, as `main` sends it."""
        assert out.file is not None
        method, field = _FILE_METHODS.get(out.file.kind, ("sendDocument", "document"))
        try:
            data = await asyncio.to_thread(Path(out.file.path).read_bytes)
        except OSError as error:
            return SendResult.refused(f"cannot read {out.file.path}: {error}")
        params: dict[str, Any] = self._target(out) | {"disable_notification": out.silent}
        if out.file.caption:
            params["caption"] = out.file.caption[:1024]
        if out.target.reply_to and out.target.reply_to.isdigit():
            params["reply_parameters"] = {"message_id": int(out.target.reply_to), "allow_sending_without_reply": True}
        try:
            result = await self.bot.call(method, params, timeout=60.0, files={field: (Path(out.file.path).name, data)})
        except NotSent as error:
            return SendResult.refused(str(error))
        except Lost as error:
            return SendResult.unknown(str(error))
        except Refused as refused:
            if refused.code == 429:
                return SendResult.refused(str(refused), retry_after=Wait.parse(refused.retry_after))
            if method == "sendPhoto":   # too large or not an image Telegram takes: as a document
                return await self._send_file(Outbound(out.target, out.text, out.key, out.buttons,
                                                      OutFile(out.file.path, MediaKind.DOCUMENT, out.file.caption),
                                                      out.silent))
            return SendResult.refused(str(refused), gone=refused.code == 403)
        message_id = result.get("message_id") if isinstance(result, dict) else None
        return SendResult.ok(str(message_id) if message_id is not None else None)

    async def draft(self, target: ReplyTarget, draft: str, text: str) -> SendResult:
        """`sendMessageDraft` (Bot API 9.5): private chats only, as `main` streams DMs."""
        if not target.chat.is_dm:
            return SendResult.refused("drafts are shown in private chats only")
        number = int(draft) if draft.isdigit() else zlib.crc32(draft.encode()) or 1   # a non-zero int
        params = self._target(Outbound(target)) | {"draft_id": number, "text": to_html(text), "parse_mode": "HTML"}
        result = await self._write("sendMessageDraft", params, text)
        return SendResult.ok(None) if result.outcome.value == "ok" else result

    async def edit(self, message_id: PlatformMessageId, out: Outbound) -> SendResult:
        params = {"chat_id": out.target.chat.chat_id, "message_id": int(message_id), "text": to_html(out.text),
                  "parse_mode": "HTML"}
        result = await self._write("editMessageText", params, out.text)
        return SendResult.ok(message_id) if result.outcome.value == "ok" else result

    async def _write(self, method: str, params: dict[str, Any], markdown: str) -> SendResult:
        for plain in (False, True):
            try:
                result = await self.bot.call(method, params)
            except NotSent as error:
                return SendResult.refused(str(error))
            except Lost as error:
                return SendResult.unknown(str(error))
            except Refused as refused:
                description = refused.description.lower()
                if "not modified" in description:
                    return SendResult.ok(str(params.get("message_id", "")))
                if refused.code == 429:
                    return SendResult.refused(str(refused), retry_after=Wait.parse(refused.retry_after))
                if "parse entities" in description and not plain:
                    params = {k: v for k, v in params.items() if k != "parse_mode"} | {"text": to_plain(markdown)}
                    continue
                if "thread not found" in description and "message_thread_id" in params:
                    params = {k: v for k, v in params.items() if k != "message_thread_id"}
                    continue
                return SendResult.refused(str(refused), gone=refused.code == 403 or any(
                    reason in description for reason in _GONE))
            message_id = result.get("message_id") if isinstance(result, dict) else None
            return SendResult.ok(str(message_id) if message_id is not None else None)
        return SendResult.refused("refused twice")

    def _target(self, out: Outbound) -> dict[str, Any]:
        chat = out.target.chat
        params: dict[str, Any] = {"chat_id": chat.chat_id}
        if chat.thread_id and chat.thread_id != GENERAL_TOPIC and chat.thread_id.isdigit():
            params["message_thread_id"] = int(chat.thread_id)
        return params

    async def delete(self, chat: ChatRef, message_id: PlatformMessageId) -> bool:
        return await self._quietly("deleteMessage", {"chat_id": chat.chat_id, "message_id": int(message_id)})

    async def typing(self, chat: ChatRef) -> None:
        params: dict[str, Any] = {"chat_id": chat.chat_id, "action": "typing"}
        if chat.thread_id and chat.thread_id.isdigit():
            params["message_thread_id"] = int(chat.thread_id)
        await self._quietly("sendChatAction", params)

    async def react(self, chat: ChatRef, message_id: PlatformMessageId, emoji: str | None) -> None:
        reaction = [{"type": "emoji", "emoji": emoji}] if emoji else []
        await self._quietly("setMessageReaction", {"chat_id": chat.chat_id, "message_id": int(message_id),
                                                   "reaction": reaction})

    async def fetch(self, media: MediaRef, limit: int) -> bytes:
        found = await self.bot.call("getFile", {"file_id": media.ref})
        return await self.bot.download(str(found["file_path"]), limit)

    async def resolve(self, out: Outbound) -> SendResult:
        return SendResult.refused("Telegram cannot look a message up by key")

    async def register(self, commands: Sequence[Command]) -> None:
        listed = self.menu.entries(commands)
        for scope in ("default", "all_private_chats", "all_group_chats"):
            await self._quietly("setMyCommands", {"commands": listed, "scope": {"type": scope}})

    async def close(self) -> None:
        self._closed.set()

    async def _quietly(self, method: str, params: dict[str, Any]) -> bool:
        try:
            await self.bot.call(method, params)
        except (NotSent, Lost, Refused) as error:
            log.debug("telegram %s failed: %s", method, error)
            return False
        return True


def _media(message: dict[str, Any]) -> tuple[MediaRef, ...]:
    found: list[MediaRef] = []
    if photos := message.get("photo"):
        best = photos[-1]
        found.append(MediaRef(MediaKind.IMAGE, best["file_id"], "image/jpeg", None, best.get("file_size")))
    for key, kind in (("voice", MediaKind.VOICE), ("audio", MediaKind.AUDIO), ("video", MediaKind.VIDEO),
                      ("document", MediaKind.DOCUMENT), ("sticker", MediaKind.STICKER)):
        if item := message.get(key):
            found.append(MediaRef(kind, item["file_id"], item.get("mime_type"), item.get("file_name"),
                                  item.get("file_size"), item.get("duration")))
    return tuple(found)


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
    return TelegramAdapter(Bot(token, base, proxy), require_mention=mention, reactions=reactions,
                           menu=Menu.parse(settings.extra.get("command_menu")))
