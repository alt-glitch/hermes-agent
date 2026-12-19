"""Discord's Gateway through discord.py, as `main` connected: identify, heartbeat, resume, reconnect.

discord.py owns the protocol. After a drop it resumes, and Discord replays every event the bot missed, the
same messages with the same ids, which the gateway's ledger then drops if they were already admitted. The
adapter reads each dispatch as Discord sent it (`events` yields `(type, data)`), taken from discord.py's
`socket_raw_receive` before its own parsing.

What a drop means is discord.py's call too, except for the closes no retry fixes, which end `events` with
`Fatal`: 4004 (the token was refused), 4014 (privileged intents not enabled), 4010-4013.
"""

import asyncio
import contextlib
import json
import logging
from collections.abc import AsyncIterator
from typing import Any

import discord

from hermes.gateway.adapter import Fatal
from hermes.gateway.platforms.discord.rest import Bot

log = logging.getLogger("hermes.gateway.platforms.discord")

GUILDS, GUILD_MEMBERS, GUILD_VOICE_STATES, GUILD_MESSAGES, DIRECT_MESSAGES, MESSAGE_CONTENT = \
    1, 1 << 1, 1 << 7, 1 << 9, 1 << 12, 1 << 15
_FATAL = {4010: "invalid shard", 4011: "sharding required", 4012: "invalid API version", 4013: "invalid intents"}
TOKEN_REJECTED = ("Discord bot token rejected: {detail}. The token is invalid or was revoked — regenerate it in "
                  "the Discord Developer Portal and update DISCORD_BOT_TOKEN.")
_DISPATCH = 0


def intents_guidance(members: bool) -> str:
    """`main`'s text for a connection Discord refused over privileged intents."""
    lines = ["Discord rejected the connection because privileged Gateway Intents are not enabled for this bot in "
             "the Developer Portal.", "Hermes is requesting:",
             "  - Message Content Intent (required to read message text)"]
    if members:
        lines.append("  - Server Members Intent (required for username allowlists and/or DISCORD_ALLOWED_ROLES)")
    lines += ["Fix: https://discord.com/developers/applications → your application → Bot → Privileged Gateway "
              "Intents → enable the intent(s) listed above → Save Changes, then restart the gateway.",
              "Docs: https://hermes-agent.nousresearch.com/docs/user-guide/messaging/discord"]
    return "\n".join(lines)


class Socket:
    def __init__(self, bot: Bot, *, members: bool = False) -> None:
        self.bot = bot
        self.members = members
        self.ready: dict[str, Any] = {}
        self._queue: asyncio.Queue[tuple[str, dict[str, Any]] | None] = asyncio.Queue()
        self._ready = asyncio.Event()
        self._task: asyncio.Task[None] | None = None

    async def open(self) -> None:
        """Log in and connect; returns once Discord said READY (`ready` holds it). A token Discord refuses,
        or a close no retry fixes, raises `Fatal`."""
        if self._task is not None:   # a connection that ended: start over on a fresh client
            await self.close()
            self.ready, self._task = {}, None
            self._queue, self._ready = asyncio.Queue(), asyncio.Event()
        try:
            client = await self.bot.client()
        except discord.LoginFailure as error:
            raise Fatal(TOKEN_REJECTED.format(detail=str(error) or "HTTP 401: Unauthorized")) from None

        async def on_socket_raw_receive(raw: str) -> None:
            frame = json.loads(raw)
            if not isinstance(frame, dict) or frame.get("op") != _DISPATCH:
                return
            kind, data = str(frame.get("t")), frame.get("d") or {}
            if kind == "READY" and not self.ready:
                self.ready = data
                self._ready.set()
            self._queue.put_nowait((kind, data if isinstance(data, dict) else {}))

        client.event(on_socket_raw_receive)
        self._task = task = asyncio.create_task(client.connect(reconnect=True))
        task.add_done_callback(lambda _: self._queue.put_nowait(None))
        waiting = asyncio.create_task(self._ready.wait())
        await asyncio.wait({task, waiting}, return_when=asyncio.FIRST_COMPLETED)
        waiting.cancel()
        if task.done():
            self._raise(task)
            raise ConnectionError("Discord closed the connection before READY")

    async def events(self) -> AsyncIterator[tuple[str, dict[str, Any]]]:
        """Each dispatch event in order until `close` (ends) or a close no retry fixes (`Fatal`)."""
        while (item := await self._queue.get()) is not None:
            if item[0] != "READY":
                yield item
        if self._task is not None and self._task.done():
            self._raise(self._task)

    def _raise(self, task: asyncio.Task[None]) -> None:
        error = None if task.cancelled() else task.exception()
        if error is None:
            return
        if isinstance(error, discord.PrivilegedIntentsRequired):
            raise Fatal(intents_guidance(self.members))
        if isinstance(error, discord.LoginFailure):
            raise Fatal(TOKEN_REJECTED.format(detail=str(error)))
        if isinstance(error, discord.ConnectionClosed):
            if error.code == 4004:
                detail = f"Discord closed the connection ({error.code}: {error.reason or 'Authentication failed'})"
                raise Fatal(TOKEN_REJECTED.format(detail=detail))
            if error.code in _FATAL:
                raise Fatal(f"Discord refused the connection ({error.code}: {error.reason or _FATAL[error.code]})")
        raise ConnectionError(f"Discord connection ended: {error}") from error

    async def close(self) -> None:
        await self.bot.close()
        if self._task is not None:
            with contextlib.suppress(Exception, asyncio.CancelledError):
                await self._task
