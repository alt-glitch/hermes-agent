"""Discord: the bot's Gateway in, its REST API out, through discord.py (as `main`; the `discord` extra).

Configured by `DISCORD_BOT_TOKEN` (or `discord.token`). Read from the `discord:` block (and its
`extra`) or the profile's environment, the environment winning as in `main`: `require_mention`,
`thread_require_mention`, `free_response_channels`, `allowed_channels`, `ignored_channels`,
`no_thread_channels`, `auto_thread`, `free_response_auto_thread`, `allow_bots`,
`bots_require_inline_mention`, `reactions`, `allow_mentions.*`, `max_attachment_bytes`,
`slash_commands`, `DISCORD_IGNORE_NO_MENTION`, `DISCORD_COMMAND_SYNC_POLICY`, `DISCORD_PROXY`,
`HERMES_DISCORD_TEXT_BATCH_DELAY_SECONDS` (and `_SPLIT_`), and `api_url` (a local stand-in).

In: `connect` logs in (a rejected token is `Fatal`) and connects; discord.py resumes a dropped session,
so Discord replays what the bot missed with the same message ids.
MESSAGE_CREATE passes `main`'s gates (`policy`) and becomes an `Inbound`: a DM, a guild channel
(`group`), or a thread whose chat id is the thread's. A top-level message that would open an
auto-thread is keyed by the thread it opens: Discord gives a thread started from a message that
message's id, so the chat is known before the thread exists, and the thread is opened at the first
write to it (typing comes first), after the gateway admitted the message. Slash commands and
button presses arrive as INTERACTION_CREATE and are acknowledged at once (Discord allows three
seconds); a command's text is `/name args`.

Out: `POST /channels/{id}/messages` with the rendered text (tables as bullets), `main`'s
`allowed_mentions`, a reply reference, buttons as components, and a nonce Discord enforces, so a
write whose answer was lost is settled by sending it again (`resolve`). Lengths are characters,
2,000 per message. Edits, deletes, typing, reactions, and files (voice as native voice messages).
"""

import asyncio
import dataclasses
import datetime
import hashlib
import logging
import re
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Any

from hermes.core.i18n import Strings
from hermes.core.units import Millis, millis
from hermes.gateway.adapter import Command, Fatal, Sink, VoiceIdle, VoiceInfo, VoiceJoin
from hermes.gateway.platforms import approval_card
from hermes.gateway.platforms.discord import commands as _commands
from hermes.gateway.platforms.discord import uploads, voice
from hermes.gateway.platforms.discord.chats import Channel, Chats, Joined
from hermes.gateway.platforms.discord.format import render, strip_mention, thread_name
from hermes.gateway.platforms.discord.gateway_socket import (
    DIRECT_MESSAGES,
    GUILD_MEMBERS,
    GUILD_MESSAGES,
    GUILD_VOICE_STATES,
    GUILDS,
    MESSAGE_CONTENT,
    Socket,
)
from hermes.gateway.platforms.discord.policy import Policy, Route, Seen
from hermes.gateway.platforms.discord.rest import API, Bot, Rest, refusal
from hermes.gateway.platforms.http_client import Lost, NotSent, Reply, write
from hermes.gateway.types import (
    AdapterCaps,
    Button,
    Buttons,
    ChatRef,
    ChatType,
    Decision,
    Identity,
    ImageLinks,
    Inbound,
    MediaKind,
    MediaRef,
    OutApproval,
    Outbound,
    Outcome,
    OutFile,
    OutPictures,
    PlatformMessageId,
    ReplyTarget,
    Resolution,
    Sender,
    SendResult,
    Settle,
    UserId,
    ids,
)

if TYPE_CHECKING:
    from hermes.core.home import Home
    from hermes.gateway.config import PlatformSettings

log = logging.getLogger("hermes.gateway.platforms.discord")

MAX_LEN = 2000
EMPTY_TEXT = "(The user sent a message with no text content)"
THREAD_FAILED = ("⚠️ Hermes could not create a Discord thread for this message, so the request was not processed. "
                 "Please retry.")                                     # platform.discord.thread.auto_create_failed
UNAUTHORIZED = ("This bot is private and you're not on its allowed list. If you own it, run `hermes pairing approve "
                "discord <request-id>` on the host (`hermes pairing list` shows the id).")
_RAW_MENTION = re.compile(r"<@!?(\d+)>")
_VOICE_MESSAGE = 1 << 13
_STYLES = {"once": 3, "approve": 3, "yes": 3, "always": 1, "session": 2, "deny": 4, "cancel": 4, "no": 4}
_DECISION_STYLES = {Decision.ONCE: 3, Decision.SESSION: 2, Decision.ALWAYS: 1, Decision.DENY: 4}
APPROVAL_QUESTION = "Do you want Hermes to run this command?"   # platform.discord.approval.question
APPROVAL_COMMAND_LABEL = "Requested command:"                  # platform.discord.approval.requested_command_label
APPROVAL_REASON_BUDGET = 300   # `main`'s _EA_REASON_BUDGET: the reason shares the 2000-character content
ORANGE = 0xE67E22              # discord.Color.orange()
# discord.Color green / blue / purple / red / dark_grey: a pressed card's embed (`main`'s ExecApprovalView)
RESOLVED_COLORS = {Decision.ONCE: 0x2ECC71, Decision.SESSION: 0x3498DB, Decision.ALWAYS: 0x9B59B6,
                   Decision.DENY: 0xE74C3C}
DARK_GREY = 0x607D8B
BUTTONED = 256   # messages sent with buttons, remembered so an edit without them takes them away
_ENGLISH = Strings()   # a pressed card's footer (`main` worded it in the display language)


class DiscordAdapter:
    def __init__(self, rest: Rest, socket: Socket, chats: Chats, joined: Joined, policy: Policy, *,
                 voice_idle: float = voice.IDLE, playback_floor: float = voice.PLAYBACK_FLOOR,
                 lead_silence_ms: Millis = voice.LEAD_SILENCE_MS) -> None:
        self.rest = rest
        self.socket = socket
        self.chats = chats
        self.joined = joined
        self.policy = policy
        settle = (Settle(fast=policy.batch, fast_len=1 << 30, short=policy.batch, short_len=1 << 30,
                         long=policy.batch, split=policy.batch_split, split_len=1900) if policy.batch > 0 else None)
        self.caps = AdapterCaps(max_len=MAX_LEN, edit=True, delete=True, typing=True, typing_every=8.0,
                                reactions=policy.reactions, threads=True, buttons=True, resolves=True, max_parts=8,
                                settle=settle, inline_text_files=True, image_links=ImageLinks.FILE,
                                pictures=uploads.PICTURES,
                                files=frozenset({MediaKind.IMAGE, MediaKind.DOCUMENT, MediaKind.VOICE,
                                                 MediaKind.AUDIO, MediaKind.VIDEO}))
        self.me = Identity("", None)
        self.app_id = ""
        self._pending: dict[str, tuple[str, str]] = {}   # auto-thread (= its message id) -> (channel, name)
        self._failed: set[str] = set()
        self._opening = asyncio.Lock()
        self._reacted: dict[str, str] = {}
        self.strings = Strings()
        self._buttoned: dict[str, bool] = {}   # messages sent with buttons, oldest first (`BUTTONED`)
        self.voice = voice.Voice(socket.bot, chats, self._notify, idle=voice_idle, playback_floor=playback_floor,
                                 lead_silence_ms=lead_silence_ms,
                                 left_notice=self.strings("platform.discord.voice.left_inactivity"))

    # --- connection ------------------------------------------------------------------------------

    async def connect(self) -> Identity:
        await self.socket.open()
        user = self.socket.ready.get("user") or {}
        self.me = Identity(str(user.get("id") or ""), user.get("username"))
        self.app_id = str((self.socket.ready.get("application") or {}).get("id") or self.me.id)
        return self.me

    async def listen(self, sink: Sink) -> None:
        try:
            async with asyncio.TaskGroup() as group:   # the voice channels' idle timers run while it listens
                watching = group.create_task(self.voice.watch(), name="discord-voice-idle")
                try:
                    await self._read(sink)
                finally:
                    watching.cancel()
        except BaseExceptionGroup as grouped:   # only reading raises (the watcher keeps its own errors)
            raise grouped.exceptions[0] from None

    async def _read(self, sink: Sink) -> None:
        async for kind, data in self.socket.events():
            if kind == "MESSAGE_CREATE":
                inbound = await self._quietly(self._message(data))
                if inbound is not None:
                    await sink(inbound)
            elif kind == "INTERACTION_CREATE":
                await self._interaction(data, sink)
            else:
                self.chats.learn(kind, data)

    async def close(self) -> None:
        await self.voice.close()
        await self.socket.close()

    # --- voice channels (`VoiceChannels`) ------------------------------------------------------------

    async def join_voice(self, chat: ChatRef, user: UserId | None) -> VoiceJoin:
        return await self.voice.join(chat, user)

    async def leave_voice(self, chat: ChatRef) -> bool:
        return await self.voice.leave(chat)

    def in_voice(self, chat: ChatRef) -> bool:
        return self.voice.bound(chat)

    def voice_info(self, chat: ChatRef) -> VoiceInfo | None:
        return self.voice.info(chat)

    async def speak(self, chat: ChatRef, path: Path) -> bool:
        return await self.voice.play(chat, path)

    def on_idle(self, listener: VoiceIdle) -> None:
        self.voice.on_idle(listener)

    async def _notify(self, channel_id: str, text: str) -> None:
        result = await self._post(channel_id, {"content": text, "allowed_mentions": {"parse": []}})
        if result.outcome is not Outcome.OK:
            log.warning("discord: the voice notice was not posted: %s", result.error)

    async def _quietly(self, work: Any) -> Inbound | None:
        """One event's translation; a payload it cannot read is logged, never the end of the connection."""
        try:
            return await work
        except (KeyError, TypeError, ValueError):
            log.exception("discord: could not read an event")
            return None

    # --- in ----------------------------------------------------------------------------------------

    async def _message(self, m: dict[str, Any]) -> Inbound | None:
        author = m.get("author") or {}
        me = self.me.id
        if str(author.get("id")) == me or int(m.get("type") or 0) not in (0, 19):
            return None
        channel = await self.chats.channel(str(m["channel_id"]), str(m["guild_id"]) if m.get("guild_id") else None)
        content = str(m.get("content") or "")
        mentions = [u for u in m.get("mentions") or () if isinstance(u, dict)]
        listed = {str(u.get("id")) for u in mentions}
        inline = me in {match.group(1) for match in _RAW_MENTION.finditer(content)}
        seen = Seen(dm=channel.dm, keys=self.chats.keys(channel), thread=channel.thread,
                    joined=channel.id in self.joined, bot=bool(author.get("bot")) or bool(m.get("webhook_id")),
                    mentioned=me in listed or inline, inline=inline, others=bool(listed - {me}),
                    other_bots=any(u.get("bot") and str(u.get("id")) != me for u in mentions),
                    reply=int(m.get("type") or 0) == 19)
        route = self.policy.route(seen)
        if route is Route.DROP:
            return None
        snapshots = [s.get("message") or {} for s in m.get("message_snapshots") or () if isinstance(s, dict)]
        text = content.strip() or "\n".join(str(s["content"]).strip() for s in snapshots if s.get("content"))
        if seen.mentioned:
            text = strip_mention(text, me)
        referenced = m.get("referenced_message") or {}
        media, notices = self._media([*(m.get("attachments") or ()),
                                      *(a for s in snapshots for a in s.get("attachments") or ()),
                                      *(referenced.get("attachments") or ())], int(m.get("flags") or 0))
        if not text and not media and not notices and seen.mentioned:
            return None   # a bare mention: nothing to answer
        name = thread_name(text)
        if notices:
            block = "[Discord attachment notice]\n" + "\n".join(f"- {n}" for n in notices)
            text = f"{block}\n\n{text}" if text else block
        if route is Route.THREAD:
            guild = await self.chats.guild_name(channel.guild_id) if channel.guild_id else None
            chat = self.chats.thread(ids.chat_id(str(m["id"])), name, channel, guild)
            if str(m["id"]) not in self.chats.channels:   # a replay of a message whose thread is open
                self._pending[str(m["id"])] = (channel.id, name)
        else:
            chat = await self.chats.chat(channel, author=author.get("username"))
            if channel.thread:   # `main` counts a thread joined once a message there is for the bot
                await self.joined.mark(channel.id)
        reference = m.get("message_reference") or {}
        return Inbound(
            chat=chat, sender=_sender(m, seen.bot), message_id=ids.platform_message_id(m["id"]),
            text=text or EMPTY_TEXT,
            at=_when(m), media=media,
            reply_to=ids.platform_message_id(str(reference["message_id"])) if reference.get("message_id") else None,
            reply_text=referenced.get("content") or None,
            reply_own=bool(referenced) and str((referenced.get("author") or {}).get("id")) == me)

    def _media(self, attachments: Sequence[Any], flags: int) -> tuple[tuple[MediaRef, ...], list[str]]:
        found: list[MediaRef] = []
        notices: list[str] = []
        cap = self.policy.max_attachment
        for item in attachments:
            if not isinstance(item, dict) or not item.get("url"):
                continue
            mime = str(item.get("content_type") or "")
            size = item.get("size") if isinstance(item.get("size"), int) else None
            if mime.startswith("image/"):
                kind = MediaKind.IMAGE
            elif mime.startswith("video/"):
                kind = MediaKind.VIDEO
            elif mime.startswith("audio/"):
                voice = flags & _VOICE_MESSAGE or ("duration_secs" in item and "waveform" in item)
                kind = MediaKind.VOICE if voice else MediaKind.AUDIO
            else:
                kind = MediaKind.DOCUMENT
                if cap and size and size > cap:
                    notices.append(_skipped(str(item.get("filename") or "this attachment"), size, cap, mime))
                    continue
            duration = item.get("duration_secs")
            found.append(MediaRef(kind, str(item["url"]), mime or None, item.get("filename"), size,
                                  float(duration) if isinstance(duration, int | float) else None))
        return tuple(found), notices

    async def _interaction(self, data: dict[str, Any], sink: Sink) -> None:
        """A slash command or a button press: acknowledged first (Discord waits three seconds at
        most), then handed over as a message; a command's "thinking..." reply is then edited to
        `main`'s follow-up or removed."""
        kind = data.get("type")
        if kind not in (2, 3) or not data.get("channel_id"):
            return
        user = (data.get("member") or {}).get("user") or data.get("user") or {}
        guild = str(data["guild_id"]) if data.get("guild_id") else None
        given = data.get("channel") or {}
        channel = (Channel.of(given, guild) if given.get("id") and "type" in given
                   else await self.chats.channel(str(data["channel_id"]), guild))
        if given.get("id"):
            self.chats.channels.setdefault(channel.id, channel)
        body = data.get("data") or {}
        if kind == 2:
            keys = self.chats.keys(channel)
            allowed = self.policy.allowed
            if not channel.dm and ((allowed and "*" not in allowed and not keys & allowed)
                                   or "*" in self.policy.ignored or keys & self.policy.ignored):
                await self._respond(data, {"type": 4, "data": {"content": UNAUTHORIZED, "flags": 64}})
                return
            text, ack = _commands.invocation(body), {"type": 5, "data": {"flags": 64}}
        else:
            text, ack = str(body.get("custom_id") or ""), {"type": 6}
        acked = await self._respond(data, ack)
        chat = await self.chats.chat(channel, author=user.get("username"))
        sender = _sender({"author": user, "member": data.get("member")}, bool(user.get("bot")))
        await sink(Inbound(chat=chat, sender=sender, message_id=ids.platform_message_id(f"i{data['id']}"), text=text,
                           at=_snowflake_time(str(data["id"]))))
        if kind == 2 and acked:
            await self._finish(data, _commands.followup(str(body.get("name") or "")))

    async def _respond(self, data: dict[str, Any], response: dict[str, Any]) -> bool:
        try:
            reply = await self.rest.call("POST", f"/interactions/{data['id']}/{data['token']}/callback", body=response)
        except (NotSent, Lost) as error:
            log.warning("discord: could not acknowledge interaction %s: %s", data.get("id"), error)
            return False
        if not reply.ok:
            log.warning("discord: interaction %s was not acknowledged: %s", data.get("id"), refusal(reply))
        return reply.ok

    async def _finish(self, data: dict[str, Any], followup: str | None) -> None:
        path = f"/webhooks/{data.get('application_id') or self.app_id}/{data['token']}/messages/@original"
        try:
            if followup:
                await self.rest.call("PATCH", path, body={"content": followup})
            else:
                await self.rest.call("DELETE", path)
        except (NotSent, Lost) as error:
            log.debug("discord: interaction clean-up failed: %s", error)

    # --- out ---------------------------------------------------------------------------------------

    def render(self, text: str) -> str:
        return render(text)

    async def send(self, out: Outbound) -> SendResult:
        channel_id, failure = await self._writable(out.target.chat)
        if failure is not None:
            return failure
        base = self._base(out, channel_id)
        known = self.chats.channels.get(channel_id)
        forum = known is not None and known.forum
        limit = max(uploads.DEFAULT_UPLOAD_LIMIT, self.chats.upload_limits.get(known.guild_id or "", 0)
                    if known is not None else 0)
        if out.file is not None:
            result = await uploads.upload(self.rest, channel_id, out.file, base, limit=limit, forum=forum)
        elif isinstance(out.native, OutPictures):
            files = tuple(item for item in out.native.items if isinstance(item, OutFile))
            result = await uploads.pictures(self.rest, channel_id, files, base, limit=limit, forum=forum,
                                            strings=self.strings)
        elif forum:
            result = await self._forum_post(channel_id, base, out.text)
        elif isinstance(out.native, OutApproval) and len((card := approval_message(out.native))["content"]) <= MAX_LEN:
            result = await self._post(channel_id, base | card)
        else:
            result = await self._post(channel_id, base | {"content": render(out.text)})
        if result.outcome.value == "ok" and out.target.chat.chat_type is ChatType.THREAD:
            await self.joined.mark(channel_id)
        if result.outcome.value == "ok" and result.message_id and out.buttons:
            self._buttoned[result.message_id] = True
            while len(self._buttoned) > BUTTONED:
                self._buttoned.pop(next(iter(self._buttoned)))
        return result

    def _base(self, out: Outbound, channel_id: str) -> dict[str, Any]:
        body: dict[str, Any] = {"allowed_mentions": self.policy.mentions.payload()}
        if out.key:
            body["nonce"] = hashlib.blake2b(out.key.encode(), digest_size=8).hexdigest()
            body["enforce_nonce"] = True
        if out.silent:
            body["flags"] = uploads.SILENT_FLAG
        reply_to = out.target.reply_to
        if reply_to and reply_to.isdigit() and reply_to != channel_id:   # an auto-thread's starter is not in it
            body["message_reference"] = {"message_id": reply_to, "fail_if_not_exists": False}
        if out.buttons:
            body["components"] = components(out.buttons)
        return body

    async def _post(self, channel_id: str, body: dict[str, Any]) -> SendResult:
        answer = await write(self.rest.call("POST", f"/channels/{channel_id}/messages", body=body))
        if isinstance(answer, Reply) and not answer.ok and "message_reference" in body \
                and refusal(answer).code in (10008, 50035):
            body = {k: v for k, v in body.items() if k != "message_reference"}   # a system message, or gone
            answer = await write(self.rest.call("POST", f"/channels/{channel_id}/messages", body=body))
        return _result(answer)

    async def _forum_post(self, forum_id: str, base: dict[str, Any], text: str) -> SendResult:
        """A forum takes no plain messages: the text starts a new post, titled by its first line."""
        from hermes.gateway.platforms.discord.format import forum_title

        message = {k: v for k, v in base.items() if k not in ("nonce", "enforce_nonce", "message_reference")}
        answer = await write(self.rest.call("POST", f"/channels/{forum_id}/threads", body={
            "name": forum_title(text), "message": message | {"content": render(text)}}))
        if isinstance(answer, Reply) and answer.ok:
            post = answer.json() or {}
            return SendResult.ok(str((post.get("message") or {}).get("id") or post.get("id")))
        return _result(answer)

    async def _writable(self, chat: ChatRef) -> tuple[str, SendResult | None]:
        """The channel to write *chat* into, opening its auto-thread first when it has none yet."""
        channel_id = chat.chat_id
        if channel_id in self._failed:
            return channel_id, SendResult.refused("the auto-thread for this message could not be created", gone=True)
        if channel_id not in self._pending:
            return channel_id, None
        async with self._opening:
            if channel_id not in self._pending:
                return channel_id, None
            return channel_id, await self._open_thread(channel_id)

    async def _open_thread(self, thread_id: str) -> SendResult | None:
        parent, name = self._pending[thread_id]
        answer = await write(self.rest.call("POST", f"/channels/{parent}/messages/{thread_id}/threads",
                                            body={"name": name, "auto_archive_duration": 1440}))
        if isinstance(answer, SendResult):
            return answer
        found = refusal(answer) if not answer.ok else None
        if found is None or found.code == 160004:   # already opened (a replay, or another write raced us)
            del self._pending[thread_id]
            if found is None and isinstance(answer.json(), dict):
                self.chats.learn("THREAD_CREATE", answer.json() | {"parent_id": parent})
            await self.joined.mark(thread_id)
            return None
        if found.status == 429:
            return found.result()
        log.warning("discord: could not open a thread in %s: %s", parent, found)
        del self._pending[thread_id]
        self._failed.add(thread_id)
        await write(self.rest.call("POST", f"/channels/{parent}/messages", body={
            "content": THREAD_FAILED, "allowed_mentions": self.policy.mentions.payload()}))
        return SendResult.refused(f"the auto-thread could not be created: {found}", gone=True)

    async def draft(self, target: ReplyTarget, draft: str, text: str) -> SendResult:
        return SendResult.refused("Discord shows no drafts")

    async def edit(self, message_id: PlatformMessageId, out: Outbound) -> SendResult:
        body: dict[str, Any] = {"content": render(out.text), "allowed_mentions": self.policy.mentions.payload()}
        if out.buttons or self._buttoned.pop(message_id, False):   # a PATCH without `components` leaves a
            body["components"] = components(out.buttons)          # message's buttons live
        if isinstance(out.native, OutApproval) and out.native.resolved is not None:
            drawn = resolved_message(out.native, out.native.resolved)
            if len(drawn["content"]) <= MAX_LEN:   # else it went as the gateway's own card: redrawn as that
                body = drawn | {"allowed_mentions": self.policy.mentions.payload()}
        answer = await write(self.rest.call("PATCH", f"/channels/{out.target.chat.chat_id}/messages/{message_id}",
                                            body=body))
        result = _result(answer)
        return SendResult.ok(message_id) if result.outcome.value == "ok" else result

    async def delete(self, chat: ChatRef, message_id: PlatformMessageId) -> bool:
        return await self._quiet_call("DELETE", f"/channels/{chat.chat_id}/messages/{message_id}")

    async def typing(self, chat: ChatRef) -> None:
        channel_id, failure = await self._writable(chat)
        if failure is None and await self._quiet_call("POST", f"/channels/{channel_id}/typing") \
                and chat.chat_type is ChatType.THREAD:
            await self.joined.mark(channel_id)

    async def react(self, chat: ChatRef, message_id: PlatformMessageId, emoji: str | None) -> None:
        """Set the bot's one reaction on a message (`main`'s 👀, then ✅ or ❌); an auto-thread's
        first message lives in the channel the thread was opened from."""
        if not self.policy.reactions:
            return
        channel_id = chat.chat_id
        if message_id == chat.chat_id and chat.chat_type is ChatType.THREAD:
            pending = self._pending.get(message_id)
            known = self.chats.channels.get(message_id)
            parent = self.chats.channels.get(known.parent_id) if known and known.parent_id else None
            if pending:
                channel_id = pending[0]
            elif known is not None and known.parent_id and not (parent is not None and parent.forum):
                channel_id = known.parent_id   # a forum post's first message is inside the post
        base = f"/channels/{channel_id}/messages/{message_id}/reactions"
        previous = self._reacted.pop(message_id, None)
        if previous and previous != emoji:
            await self._quiet_call("DELETE", f"{base}/{_quote(previous)}/@me")
        if emoji and await self._quiet_call("PUT", f"{base}/{_quote(emoji)}/@me"):
            self._reacted[message_id] = emoji
            while len(self._reacted) > 1000:
                del self._reacted[next(iter(self._reacted))]

    async def fetch(self, media: MediaRef, limit: int) -> bytes:
        cap = min(limit, self.policy.max_attachment) if self.policy.max_attachment else limit
        if media.size is not None and media.size > cap:
            raise ValueError(f"the file is larger than {cap} bytes")
        return await self.rest.cdn.download(media.ref, cap)

    async def resolve(self, out: Outbound) -> SendResult:
        """Send it again with the same nonce: Discord answers with the message it already made from
        that nonce, or makes it now."""
        if not out.key:
            return SendResult.refused("no key to settle the write by")
        return await self.send(out)

    async def register(self, commands: Sequence[Command]) -> None:
        if not self.policy.slash_commands or self.policy.sync == "off" or not self.app_id:
            return
        wanted = _commands.payloads(commands)
        path = f"/applications/{self.app_id}/commands"
        if self.policy.sync == "safe":
            current = await self.rest.call("GET", path)
            if current.ok and isinstance(current.json(), list) and _commands.same(current.json(), wanted):
                return
        reply = await self.rest.call("PUT", path, body=wanted)
        if not reply.ok:
            raise RuntimeError(f"Discord refused the command menu: {refusal(reply)}")

    async def _quiet_call(self, method: str, path: str) -> bool:
        try:
            reply = await self.rest.call(method, path)
        except (NotSent, Lost) as error:
            log.debug("discord %s %s failed: %s", method, path, error)
            return False
        if not reply.ok:
            log.debug("discord %s %s refused: %s", method, path, refusal(reply))
        return reply.ok


def approval_message(card: OutApproval) -> dict[str, Any]:
    """The approval card as `main`'s Discord sent it: the words in the content (an embed alone can be
    invisible on web and mobile), the command in a `bash` fence its backticks cannot close, the reason cut
    to 300 characters, an orange embed titled with the header, and one row of buttons: Allow Once green,
    Allow Session grey, Always Allow blurple, Deny red. Past Discord's 2000 characters the adapter sends the
    gateway's own card instead (it fits one message), so the command is never cut with Allow offered."""
    code = approval_card.fence(card.command)
    content = (f"⚠️ **{card.header}**\n\n{APPROVAL_QUESTION}\n\n**{APPROVAL_COMMAND_LABEL}**\n"
               f"{code}bash\n{card.command}\n{code}\n"
               f"**{card.reason_label}:** {approval_card.fit(card.reason, APPROVAL_REASON_BUDGET)}")
    content += f"\n\n{card.deadline}" if card.deadline else ""
    row = [{"type": 2, "style": _DECISION_STYLES[c.decision], "label": c.button.label[:80],
            "custom_id": c.button.data[:100]} for c in card.choices]
    return {"content": content, "embeds": [{"type": "rich", "title": f"⚠️ {card.header}"[:256], "color": ORANGE}],
            "components": [{"type": 1, "components": row}] if row else []}


def resolved_message(card: OutApproval, resolution: Resolution) -> dict[str, Any]:
    """A pressed card as `main`'s Discord stamped it (`_finalize_embed`): the words kept, the embed recoloured
    (green once, blue session, purple always, red deny; dark grey when it was no longer waiting) with a footer
    saying what the press came to and who pressed (`platform.discord.approval.by_user`), every button
    disabled."""
    drawn = approval_message(dataclasses.replace(card, resolved=None))
    if resolution.decision is None:
        color, footer = DARK_GREY, _ENGLISH("platform.discord.approval.expired")
    else:
        color = RESOLVED_COLORS[resolution.decision]
        footer = _ENGLISH("platform.discord.approval.by_user",
                          label=_ENGLISH(f"platform.discord.approval.resolved_{resolution.decision.value}"),
                          user=resolution.by or "?")
    drawn["embeds"] = [drawn["embeds"][0] | {"color": color, "footer": {"text": footer[:2048]}}]
    drawn["components"] = [{"type": 1, "components": [b | {"disabled": True} for b in row["components"]]}
                           for row in drawn["components"]]
    return drawn


def components(buttons: Buttons) -> list[dict[str, Any]]:
    """Rows of buttons as Discord action rows (5 rows of 5 at most); the style follows the choice."""
    return [{"type": 1, "components": [_button(button) for button in row[:5]]} for row in buttons[:5] if row]


def _button(button: Button) -> dict[str, Any]:
    choice = button.data.split(":")[1] if button.data.count(":") >= 1 else ""
    return {"type": 2, "style": _STYLES.get(choice, 2), "label": button.label[:80], "custom_id": button.data[:100]}


def _result(answer: Reply | SendResult) -> SendResult:
    if isinstance(answer, SendResult):
        return answer
    if not answer.ok:
        return refusal(answer).result()
    message = answer.json()
    return SendResult.ok(str(message.get("id")) if isinstance(message, dict) and message.get("id") else None)


def _sender(m: dict[str, Any], bot: bool) -> Sender:
    author = m.get("author") or {}
    member = m.get("member") or {}
    name = member.get("nick") or author.get("global_name") or author.get("username")
    return Sender(ids.user_id(str(author["id"])) if author.get("id") else None, name, is_bot=bot)


def _when(m: dict[str, Any]) -> float:
    try:
        return datetime.datetime.fromisoformat(str(m.get("timestamp"))).timestamp()
    except ValueError:
        return _snowflake_time(str(m.get("id") or "0"))


def _snowflake_time(snowflake: str) -> float:
    return ((int(snowflake) >> 22) + 1420070400000) / 1000 if snowflake.isascii() and snowflake.isdigit() else 0.0


def _skipped(name: str, size: int, cap: int, mime: str) -> str:
    detail = ", ".join(p for p in (_size(size), mime) if p)
    return f"Discord attachment {name.replace('@', '_')} ({detail}) was not downloaded: it is over the {_size(cap)} " \
           "attachment limit."


def _size(count: float) -> str:
    if count < 1024:
        return f"{int(count)} B"
    for unit in ("KB", "MB", "GB"):
        count /= 1024.0
        if count < 1024:
            return f"{count:.1f} {unit}"
    return f"{count / 1024.0:.1f} TB"


def _quote(emoji: str) -> str:
    import urllib.parse

    return urllib.parse.quote(emoji, safe="")


def create(settings: PlatformSettings, home: Home) -> DiscordAdapter:
    token = settings.token or settings.secret("DISCORD_BOT_TOKEN")
    if not token:
        raise Fatal("Discord needs DISCORD_BOT_TOKEN")
    policy = Policy.read(settings.extra, settings.secrets)
    extra, fx = settings.extra, settings.extra.get("voice_fx")
    proxy = (settings.env("DISCORD_PROXY") or settings.env("HTTPS_PROXY") or settings.env("https_proxy")
             or settings.env("ALL_PROXY") or settings.env("all_proxy"))
    intents = GUILDS | GUILD_VOICE_STATES | GUILD_MESSAGES | DIRECT_MESSAGES | MESSAGE_CONTENT
    intents |= GUILD_MEMBERS if policy.members_intent else 0
    bot = Bot(token, intents, str(settings.extra.get("api_url") or API).rstrip("/"), proxy=proxy)
    rest = Rest(bot)
    return DiscordAdapter(rest, Socket(bot, members=policy.members_intent), Chats(rest),
                          Joined(home.path / "discord_threads.json"), policy,
                          voice_idle=_whole(extra.get("voice_channel_inactivity_timeout_seconds"), voice.IDLE, 0),
                          playback_floor=_whole(extra.get("voice_playback_timeout_seconds"), voice.PLAYBACK_FLOOR, 1),
                          lead_silence_ms=millis(_whole(fx.get("lead_silence_ms") if isinstance(fx, Mapping) else None,
                                                     voice.LEAD_SILENCE_MS, 0)))


def _whole(value: object, default: float, least: int) -> float:
    """A whole number from config, at least *least* (`main`'s `_load_discord_int_config`)."""
    try:
        return float(max(least, int(str(value)))) if value not in (None, "") else default
    except ValueError:
        return default


__all__ = ["DiscordAdapter", "create"]
