"""Discord's channels as the gateway names chats, and the threads Hermes has joined.

`Chats` keeps what Discord said about guilds and channels (GUILD_CREATE, CHANNEL_*, THREAD_*
events, or a `GET` on a miss) so a message can be placed: a DM, a guild channel (`group`), or a
thread. Its `ChatRef` is `main`'s session source: a thread's chat id is the thread's own id (also
its `thread_id`), so `main`'s stored keys (`agent:main:discord:thread:<t>:<t>`) keep working; the
guild is the `scope_id` (written as `guild_id`, never keyed).

`Joined` is the list of threads the bot has taken part in, `<home>/discord_threads.json` as
`main` kept it (its last 500): a message there needs no mention.
"""
from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from hermes.core.fs import read_json, write_json
from hermes.gateway.platforms._web import Lost, NotSent
from hermes.gateway.platforms.discord._rest import Rest
from hermes.gateway.types import ChatId, ChatRef, ChatType, ids

log = logging.getLogger("hermes.gateway.platforms.discord")

DM, GROUP_DM, CATEGORY = 1, 3, 4
THREADS = frozenset({10, 11, 12})
FORUMS = frozenset({15, 16})
_JOINED_MAX = 500


@dataclass(frozen=True, slots=True)
class Channel:
    id: ChatId
    type: int
    name: str | None = None
    guild_id: str | None = None
    parent_id: ChatId | None = None
    topic: str | None = None

    @property
    def dm(self) -> bool:
        return self.guild_id is None

    @property
    def thread(self) -> bool:
        return self.type in THREADS

    @property
    def forum(self) -> bool:
        return self.type in FORUMS

    @classmethod
    def of(cls, data: dict[str, Any], guild_id: str | None = None) -> Channel:
        guild = data.get("guild_id") or guild_id
        parent = data.get("parent_id")
        return cls(id=ids.chat_id(str(data["id"])), type=int(data.get("type") or 0), name=data.get("name") or None,
                   guild_id=str(guild) if guild else None, parent_id=ids.chat_id(str(parent)) if parent else None,
                   topic=data.get("topic") or None)


class Chats:
    def __init__(self, rest: Rest) -> None:
        self.rest = rest
        self.channels: dict[str, Channel] = {}
        self.guilds: dict[str, str] = {}
        self.upload_limits: dict[str, int] = {}

    def learn(self, kind: str, data: dict[str, Any]) -> None:
        """Keep what a guild or channel event says."""
        if kind == "GUILD_CREATE":
            guild = str(data.get("id"))
            if data.get("name"):
                self.guilds[guild] = str(data["name"])
            tier = data.get("premium_tier")
            self.upload_limits[guild] = {2: 50, 3: 100}.get(tier if isinstance(tier, int) else 0, 0) * 1024 * 1024
            for item in [*(data.get("channels") or ()), *(data.get("threads") or ())]:
                if isinstance(item, dict) and item.get("id"):
                    self.channels[str(item["id"])] = Channel.of(item, guild)
        elif kind in ("CHANNEL_CREATE", "CHANNEL_UPDATE", "THREAD_CREATE", "THREAD_UPDATE") and data.get("id"):
            self.channels[str(data["id"])] = Channel.of(data)
        elif kind in ("CHANNEL_DELETE", "THREAD_DELETE") and data.get("id"):
            self.channels.pop(str(data["id"]), None)

    async def channel(self, channel_id: str, guild_id: str | None = None) -> Channel:
        """The channel, from what Discord said or a `GET`; a DM when it is unknown and has no guild."""
        known = self.channels.get(channel_id)
        if known is not None:
            return known
        data = await self._get(f"/channels/{channel_id}")
        found = Channel.of(data, guild_id) if data else Channel(ids.chat_id(channel_id), 0 if guild_id else DM,
                                                                       guild_id=guild_id)
        if data:
            self.channels[channel_id] = found
        return found

    async def guild_name(self, guild_id: str) -> str | None:
        if guild_id not in self.guilds:
            data = await self._get(f"/guilds/{guild_id}")
            if data.get("name"):
                self.guilds[guild_id] = str(data["name"])
        return self.guilds.get(guild_id)

    async def _get(self, path: str) -> dict[str, Any]:
        try:
            reply = await self.rest.call("GET", path)
        except (NotSent, Lost) as error:
            log.debug("discord: GET %s failed: %s", path, error)
            return {}
        data = reply.json()
        return data if reply.ok and isinstance(data, dict) else {}

    async def chat(self, channel: Channel, *, author: str | None = None) -> ChatRef:
        """The chat a message in *channel* belongs to, named as `main` named it."""
        if channel.dm:
            return ChatRef("discord", channel.id, ChatType.DM, name=author)
        guild = await self.guild_name(channel.guild_id) if channel.guild_id else None
        if not channel.thread:
            name = channel.name or channel.id
            return ChatRef("discord", channel.id, ChatType.GROUP, scope_id=channel.guild_id,
                           name=f"{guild} / #{name}" if guild else name, topic=channel.topic)
        parent = await self.channel(channel.parent_id, channel.guild_id) if channel.parent_id else None
        return self.thread(channel.id, channel.name or channel.id, parent, guild)

    def thread(self, thread: ChatId, name: str, parent: Channel | None, guild: str | None) -> ChatRef:
        """A thread's chat: its id is both chat and thread; a forum post inherits the forum's topic."""
        guild_id = parent.guild_id if parent else None
        if parent is not None and parent.name and guild:
            label = f"{guild} / {parent.name} / {name}" if parent.forum else f"{guild} / #{parent.name} / {name}"
        elif parent is not None and parent.name:
            label = f"{parent.name} / {name}"
        else:
            label = name
        topic = parent.topic if parent is not None and parent.forum else None
        return ChatRef("discord", thread, ChatType.THREAD, thread_id=ids.thread_id(thread), scope_id=guild_id,
                       name=label, topic=topic, parent_id=parent.id if parent is not None else None)

    def keys(self, channel: Channel) -> frozenset[str]:
        """What the channel lists may name it by: id, name, `#name`, and its parent's."""
        keys: set[str] = {channel.id}
        if channel.name:
            keys |= {channel.name, f"#{channel.name}"}
        if channel.parent_id:
            keys.add(channel.parent_id)
            parent = self.channels.get(channel.parent_id)
            if parent is not None and parent.name:
                keys |= {parent.name, f"#{parent.name}"}
        return frozenset(keys)


class Joined:
    """The threads the bot has taken part in, kept in `main`'s file."""

    def __init__(self, path: Path) -> None:
        self.path = path
        loaded = read_json(path)
        self._ids: dict[str, None] = dict.fromkeys(str(i) for i in loaded) if isinstance(loaded, list) else {}

    def __contains__(self, thread_id: object) -> bool:
        return str(thread_id) in self._ids

    async def mark(self, thread_id: str) -> None:
        if thread_id in self._ids:
            return
        self._ids[thread_id] = None
        while len(self._ids) > _JOINED_MAX:
            del self._ids[next(iter(self._ids))]
        try:
            await asyncio.to_thread(write_json, self.path, list(self._ids), indent=None)
        except OSError as error:
            log.warning("discord: could not save %s: %s", self.path, error)
