"""Discord's Gateway WebSocket: identify or resume, heartbeat, and the dispatch events in order.

One `Socket` serves one bot for the life of the adapter; each `open` is one connection. It keeps
what resuming needs across connections (`session_id`, the last sequence number, the resume URL):
after a drop the next `open` resumes, and Discord replays every event the bot missed, the same
messages with the same ids, which the gateway's ledger then drops if they were already admitted.
Events that arrive while a resume completes are kept and yielded first by `events`.

Discord's close codes decide what a drop means: 4004 (bad token) and 4014 (privileged intents not
enabled) are `Fatal`; 4007/4009 end the session (the next `open` identifies afresh); anything else
is resumed. A heartbeat that Discord did not acknowledge before the next one is a zombie
connection: it is closed (as a resumable close) so the supervisor reconnects.
"""
from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import random
import sys
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Any

from hermes.core.secret import Secret
from hermes.gateway.adapter import Fatal

log = logging.getLogger("hermes.gateway.platforms.discord")

DISPATCH, HEARTBEAT, IDENTIFY, RESUME, RECONNECT, INVALID_SESSION, HELLO, HEARTBEAT_ACK = 0, 1, 2, 6, 7, 9, 10, 11
GUILDS, GUILD_MEMBERS, GUILD_MESSAGES, DIRECT_MESSAGES, MESSAGE_CONTENT = 1, 1 << 1, 1 << 9, 1 << 12, 1 << 15
_END_SESSION = frozenset({4007, 4009})
_FATAL = {4010: "invalid shard", 4011: "sharding required", 4012: "invalid API version", 4013: "invalid intents"}
TOKEN_REJECTED = ("Discord bot token rejected: {detail}. The token is invalid or was revoked — regenerate it in "
                  "the Discord Developer Portal and update DISCORD_BOT_TOKEN.")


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


@dataclass(slots=True)
class Session:
    """What a resume needs; cleared when Discord ends the session."""

    id: str | None = None
    seq: int | None = None
    url: str | None = None
    pending: list[tuple[str, dict[str, Any]]] = field(default_factory=list)


class Socket:
    def __init__(self, token: Secret, intents: int, *, proxy: str | None = None, members: bool = False) -> None:
        self.token = token
        self.intents = intents
        self.proxy = proxy
        self.members = members
        self.session = Session()
        self.ready: dict[str, Any] = {}
        self._ws: Any = None
        self._beat: asyncio.Task[None] | None = None
        self._acked = True
        self._closing = False

    async def open(self, gateway_url: str) -> bool:
        """Connect and identify, or resume the last session. True when resumed (`ready` then still
        holds the first READY). Events Discord replays before RESUMED are kept for `events`."""
        from websockets.asyncio.client import connect

        self._closing = False
        resuming = self.session.id is not None and self.session.seq is not None
        base = (self.session.url if resuming and self.session.url else gateway_url).rstrip("/")
        self._ws = await connect(f"{base}/?v=10&encoding=json", proxy=self.proxy, max_size=None, ping_interval=None,
                                 compression=None, open_timeout=30, user_agent_header="DiscordBot (hermes)")
        try:
            hello = await self._frame(30.0)
            if hello.get("op") != HELLO:
                raise ConnectionError(f"Discord sent op {hello.get('op')} before HELLO")
            interval = float((hello.get("d") or {}).get("heartbeat_interval") or 41250) / 1000
            self._acked = True
            self._beat = asyncio.create_task(self._heartbeat(interval))
            await self._send(self._resume() if resuming else self._identify())
            return await self._handshake()
        except BaseException:
            await self.close(resumable=True)
            raise

    async def _handshake(self) -> bool:
        while True:
            frame = await self._frame(60.0)
            op = frame.get("op")
            if op == DISPATCH:
                kind, data = str(frame.get("t")), frame.get("d") or {}
                if kind == "READY":
                    self.ready = data
                    self.session.id = str(data.get("session_id") or "") or None
                    self.session.url = data.get("resume_gateway_url") or None
                    self.session.pending.clear()
                    return False
                if kind == "RESUMED":
                    return True
                self.session.pending.append((kind, data))
            elif op == INVALID_SESSION:
                if not frame.get("d"):
                    self.session = Session()
                    await asyncio.sleep(random.uniform(1.0, 5.0))
                    await self._send(self._identify())
                else:
                    raise ConnectionError("Discord invalidated the session; resuming")
            elif op == RECONNECT:
                raise ConnectionError("Discord asked for a reconnect")
            else:
                await self._control(frame)

    async def events(self) -> AsyncIterator[tuple[str, dict[str, Any]]]:
        """Each dispatch event in order until `close` (ends) or the connection drops (raises)."""
        while self.session.pending:
            yield self.session.pending.pop(0)
        while True:
            try:
                frame = await self._frame(None)
            except ConnectionError:
                if self._closing:
                    return
                raise
            op = frame.get("op")
            if op == DISPATCH:
                yield str(frame.get("t")), frame.get("d") or {}
            elif op == RECONNECT:
                await self.close(resumable=True)
                raise ConnectionError("Discord asked for a reconnect")
            elif op == INVALID_SESSION:
                if not frame.get("d"):
                    self.session = Session()
                await self.close(resumable=True)
                raise ConnectionError("Discord invalidated the session")
            else:
                await self._control(frame)

    async def _control(self, frame: dict[str, Any]) -> None:
        if frame.get("op") == HEARTBEAT_ACK:
            self._acked = True
        elif frame.get("op") == HEARTBEAT:
            await self._send({"op": HEARTBEAT, "d": self.session.seq})

    async def _frame(self, timeout: float | None) -> dict[str, Any]:
        """The next frame, parsed; the sequence number advanced. A closed socket raises: `Fatal` for
        the close codes no retry fixes, `ConnectionError` otherwise."""
        from websockets.exceptions import ConnectionClosed

        try:
            raw = await asyncio.wait_for(self._ws.recv(), timeout)
        except ConnectionClosed as closed:
            self._stop_beat()
            raise self._closed(closed.rcvd.code if closed.rcvd else 1006,
                               closed.rcvd.reason if closed.rcvd else "") from None
        except TimeoutError:
            raise ConnectionError("Discord sent nothing in time") from None
        frame = json.loads(raw)
        if not isinstance(frame, dict):
            return {}
        if isinstance(frame.get("s"), int):
            self.session.seq = frame["s"]
        return frame

    def _closed(self, code: int, reason: str) -> Exception:
        if code == 4004:
            detail = f"Discord closed the connection ({code}: {reason or 'Authentication failed'})"
            return Fatal(TOKEN_REJECTED.format(detail=detail))
        if code == 4014:
            return Fatal(intents_guidance(self.members))
        if code in _FATAL:
            return Fatal(f"Discord refused the connection ({code}: {reason or _FATAL[code]})")
        if code in _END_SESSION:
            self.session = Session()
        return ConnectionError(f"Discord closed the connection ({code}{': ' + reason if reason else ''})")

    def _identify(self) -> dict[str, Any]:
        return {"op": IDENTIFY, "d": {"token": self.token.reveal(), "intents": self.intents,
                                      "properties": {"os": sys.platform, "browser": "hermes", "device": "hermes"}}}

    def _resume(self) -> dict[str, Any]:
        return {"op": RESUME, "d": {"token": self.token.reveal(), "session_id": self.session.id,
                                    "seq": self.session.seq}}

    async def _send(self, payload: dict[str, Any]) -> None:
        from websockets.exceptions import ConnectionClosed

        try:
            await self._ws.send(json.dumps(payload))
        except ConnectionClosed as closed:
            raise ConnectionError(f"Discord connection closed ({closed})") from None

    async def _heartbeat(self, interval: float) -> None:
        await asyncio.sleep(interval * random.random())
        while True:
            if not self._acked:
                log.warning("discord: no heartbeat acknowledgement; reconnecting")
                with contextlib.suppress(Exception):
                    await self._ws.close(code=4000, reason="zombie connection")
                return
            self._acked = False
            with contextlib.suppress(ConnectionError):
                await self._send({"op": HEARTBEAT, "d": self.session.seq})
            await asyncio.sleep(interval)

    def _stop_beat(self) -> None:
        if self._beat is not None and self._beat is not asyncio.current_task():
            self._beat.cancel()
        self._beat = None

    async def close(self, *, resumable: bool = False) -> None:
        """Close the connection. A resumable close keeps the session for the next `open`; a final
        one (1000) ends it at Discord too."""
        self._closing = not resumable
        self._stop_beat()
        if self._ws is not None:
            with contextlib.suppress(Exception):
                await self._ws.close(code=4000 if resumable else 1000)
        if not resumable:
            self.session = Session()
