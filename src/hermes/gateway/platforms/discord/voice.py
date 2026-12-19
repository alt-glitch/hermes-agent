"""Discord voice channels through discord.py, as `main` joined them: the bot joins the voice channel the person
is in, bound to the text channel they typed `/voice channel` in, and the replies spoken there play in it.

discord.py owns the voice protocol (the voice WebSocket, UDP, Opus, and DAVE end-to-end encryption through
davey); a reply's audio file is encoded to Opus by ffmpeg (`FFmpegOpusAudio`, so no system libopus is
needed, where `main`'s `FFmpegPCMAudio` needed one) after `main`'s 200 ms of lead silence
(`voice_fx.lead_silence_ms`), so the voice socket's warm-up does not clip the first word. One voice
connection per server. With nothing played for `voice_channel_inactivity_timeout_seconds` (300; 0 never) the
gateway is asked (`on_idle`): unless the chat's spoken replies are off already (then the bot stays, as
`main`'s did), the bot leaves with `main`'s notice in the bound text channel. Nothing here listens: see
`HearsVoice`.
"""

import asyncio
import contextlib
import logging
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path

import discord

from hermes.core.platform import which
from hermes.core.units import Millis, millis
from hermes.gateway.adapter import Joined as JoinedVoice
from hermes.gateway.adapter import JoinFailed, JoinRefusal, VoiceIdle, VoiceInfo, VoiceJoin
from hermes.gateway.platforms import audio_length
from hermes.gateway.platforms.discord.chats import Chats
from hermes.gateway.platforms.discord.rest import Bot
from hermes.gateway.types import ChatRef, UserId

log = logging.getLogger("hermes.gateway.platforms.discord")

IDLE = 300.0               # `main`'s VOICE_TIMEOUT
PLAYBACK_FLOOR = 120.0     # `main`'s PLAYBACK_TIMEOUT: the least a clip is waited for
PLAYBACK_PADDING = 30.0    # `main`'s PLAYBACK_TIMEOUT_PADDING over the clip's own length
LEAD_SILENCE_MS = millis(200)   # `main`'s voice_fx.lead_silence_ms

type Notify = Callable[[str, str], Awaitable[None]]
"""Posts a text (the second argument) in a text channel (the first): the inactivity notice."""


@dataclass(slots=True)
class _Bound:
    client: discord.VoiceClient
    chat: ChatRef
    due: float | None = None   # when it is left for nothing played (monotonic); None while a clip plays


class Voice:
    """The adapter's voice connections, one per server, each bound to the text chat that asked for it."""

    def __init__(self, bot: Bot, chats: Chats, notify: Notify, *, idle: float = IDLE,
                 playback_floor: float = PLAYBACK_FLOOR, lead_silence_ms: Millis = LEAD_SILENCE_MS,
                 left_notice: str = "") -> None:
        self.bot = bot
        self.chats = chats
        self.notify = notify
        self.idle = idle
        self.playback_floor = playback_floor
        self.lead_silence_ms = lead_silence_ms
        self.left_notice = left_notice
        self._bound: dict[int, _Bound] = {}
        self._locks: dict[int, asyncio.Lock] = {}
        self._idle: VoiceIdle | None = None
        self._changed = asyncio.Event()

    def on_idle(self, listener: VoiceIdle) -> None:
        self._idle = listener

    async def _guild(self, chat: ChatRef) -> int | None:
        if chat.is_dm:
            return None
        channel = await self.chats.channel(chat.chat_id)
        if channel.guild_id is None and channel.parent_id is not None:   # a thread: its parent's server
            channel = await self.chats.channel(channel.parent_id)
        return int(channel.guild_id) if channel.guild_id else None

    async def join(self, chat: ChatRef, user: UserId | None) -> VoiceJoin:
        guild_id = await self._guild(chat)
        if guild_id is None:
            return JoinRefusal.GUILD_ONLY
        client = await self.bot.client()
        guild = client.get_guild(guild_id)
        member = guild.get_member(int(user)) if guild is not None and user and user.isdigit() else None
        channel = member.voice.channel if member is not None and member.voice is not None else None
        if guild is None or not isinstance(channel, discord.VoiceChannel | discord.StageChannel):
            return JoinRefusal.NOT_IN_VOICE
        allowed = channel.permissions_for(guild.me) if guild.me is not None else None
        if allowed is not None and not (allowed.connect and allowed.speak):
            return JoinRefusal.PERMISSIONS
        async with self._locks.setdefault(guild_id, asyncio.Lock()):
            bound = self._bound.get(guild_id)
            try:
                if bound is not None and bound.client.is_connected():
                    if bound.client.channel.id != channel.id:
                        await bound.client.move_to(channel)
                    bound.chat = chat
                else:
                    self._bound[guild_id] = bound = _Bound(await channel.connect(), chat)
            except RuntimeError as error:   # discord.py names the voice package it lacks (PyNaCl, davey)
                if any(name in str(error).lower() for name in ("nacl", "davey")):
                    return JoinRefusal.DEPS_MISSING
                return JoinFailed(str(error))
            except (discord.ClientException, discord.HTTPException, TimeoutError, OSError) as error:
                log.warning("discord: joining voice channel %s failed: %s", channel.name, error)
                return JoinFailed(str(error) or type(error).__name__)
            self._arm(guild_id, bound)
        return JoinedVoice(channel.name)

    async def leave(self, chat: ChatRef) -> bool:
        guild_id = await self._guild(chat)
        if guild_id is None or guild_id not in self._bound:
            return False
        await self._disconnect(guild_id)
        return True

    async def _disconnect(self, guild_id: int) -> ChatRef | None:
        async with self._locks.setdefault(guild_id, asyncio.Lock()):
            bound = self._bound.pop(guild_id, None)
            if bound is None:
                return None
            if bound.client.is_connected():
                if bound.client.is_playing():
                    bound.client.stop()
                await bound.client.disconnect()
            return bound.chat

    def _for(self, chat: ChatRef) -> tuple[int, _Bound] | None:
        return next(((g, b) for g, b in self._bound.items()
                     if b.chat.chat_id == chat.chat_id and b.client.is_connected()), None)

    def bound(self, chat: ChatRef) -> bool:
        return self._for(chat) is not None

    def info(self, chat: ChatRef) -> VoiceInfo | None:
        found = self._for(chat)
        if found is None:
            return None
        client = found[1].client
        return VoiceInfo(client.channel.name,   # everyone there but the bot itself (`main`'s voice status)
                         tuple(m.display_name for m in client.channel.members if m.id != client.user.id))

    async def play(self, chat: ChatRef, path: Path) -> bool:
        """Play *path* in the voice channel bound to *chat* and wait until it ends (`main`'s
        `play_in_voice_channel`: the idle timer is held while it plays)."""
        found = self._for(chat)
        ffmpeg = which("ffmpeg")
        if found is None or ffmpeg is None:
            return False
        guild_id, bound = found
        bound.due = None   # playing is activity (`main` held its timer while a clip played)
        length = await asyncio.to_thread(audio_length.seconds, path)
        limit = max(self.playback_floor, (length or 0.0) + PLAYBACK_PADDING)
        done = asyncio.Event()
        loop = asyncio.get_running_loop()

        def after(error: Exception | None) -> None:
            if error is not None:
                log.warning("discord: voice playback failed: %s", error)
            loop.call_soon_threadsafe(done.set)

        lead = f"-af adelay={self.lead_silence_ms}:all=1" if self.lead_silence_ms > 0 else None
        try:
            waited = 0.0
            while bound.client.is_playing() and waited < limit:   # the previous clip ends first (`main`)
                await asyncio.sleep(0.1)
                waited += 0.1
            if bound.client.is_playing():
                log.warning("discord: the previous voice clip still plays after %.0f s; stopped", limit)
                bound.client.stop()
            bound.client.play(discord.FFmpegOpusAudio(str(path), executable=ffmpeg, options=lead), after=after)
            try:
                await asyncio.wait_for(done.wait(), timeout=limit)
            except TimeoutError:
                log.warning("discord: voice playback took longer than %.0f s; stopped", limit)
                bound.client.stop()
            return True
        except (discord.DiscordException, OSError) as error:   # not connected, Opus not available
            log.warning("discord: cannot play in the voice channel: %s", error)
            return False
        finally:
            if self._bound.get(guild_id) is bound:
                self._arm(guild_id, bound)

    def _arm(self, guild_id: int, bound: _Bound) -> None:
        bound.due = time.monotonic() + self.idle if self.idle > 0 else None
        self._changed.set()

    async def watch(self) -> None:
        """Leave each voice channel nothing has played in for `idle` seconds; runs while the adapter listens
        (a deadline that passed while it did not is acted on when it listens again)."""
        while True:
            dues = [b.due for b in self._bound.values() if b.due is not None]
            self._changed.clear()
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self._changed.wait(), max(0.0, min(dues) - time.monotonic()) if dues else None)
            now = time.monotonic()
            for guild_id, bound in list(self._bound.items()):
                if bound.due is not None and bound.due <= now:
                    bound.due = None
                    try:
                        await self._expire(guild_id)
                    except (discord.DiscordException, OSError) as error:   # the next connection is unaffected
                        log.warning("discord: leaving the idle voice channel failed: %s", error)

    async def _expire(self, guild_id: int) -> None:
        bound = self._bound.get(guild_id)
        if bound is None or (self._idle is not None and not await self._idle(bound.chat)):
            return   # spoken replies are off: `main` stayed in the channel (and its timer stopped)
        chat = await self._disconnect(guild_id)
        if chat is None:
            return
        log.info("discord: left the voice channel of server %s after %.0f s without playing", guild_id, self.idle)
        if self.left_notice:
            await self.notify(chat.chat_id, self.left_notice)

    async def close(self) -> None:
        for guild_id in list(self._bound):
            with contextlib.suppress(Exception):
                await self._disconnect(guild_id)
