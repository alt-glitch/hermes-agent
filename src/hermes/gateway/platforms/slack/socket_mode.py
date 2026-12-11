"""Slack's Socket Mode: events arrive over a WebSocket the app opens, each acknowledged by id.

`apps.connections.open` (with the app-level `xapp-` token) returns a one-time `wss://` URL. Slack
then sends `hello`, envelopes (`{"envelope_id", "type": "events_api" | "slash_commands" |
"interactive", "payload", "retry_attempt"}`), and a `disconnect` some seconds before it closes the
connection for maintenance. Each envelope is acknowledged by sending back `{"envelope_id"}`, with a
`payload` where Slack shows one (a slash command's immediate answer). An event left unacknowledged
for 3 seconds is delivered again with a higher `retry_attempt`, carrying the same event.
"""
from __future__ import annotations

import json
import logging
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any

log = logging.getLogger("hermes.gateway.platforms.slack")

MAX_FRAME = 16 * 1024 * 1024


@dataclass(frozen=True, slots=True)
class Envelope:
    id: str
    kind: str
    payload: dict[str, Any]
    retry: int = 0


class Refresh(Exception):
    """Slack asked us to reconnect (`disconnect`), as it does every few hours."""


class Socket:
    """One open Socket Mode connection."""

    def __init__(self, connection: Any) -> None:
        self.connection = connection

    @classmethod
    async def open(cls, url: str, proxy: str | None) -> Socket:
        from websockets.asyncio.client import connect

        return cls(await connect(url, proxy=proxy, max_size=MAX_FRAME, open_timeout=20, ping_interval=20,
                                 ping_timeout=20, user_agent_header="HermesAgent"))

    async def envelopes(self) -> AsyncIterator[Envelope]:
        """Envelopes until the connection closes (returns) or Slack asks for a new one (`Refresh`)."""
        from websockets.exceptions import ConnectionClosed

        try:
            async for raw in self.connection:
                try:
                    frame = json.loads(raw)
                except ValueError:
                    log.debug("slack: a frame that is not JSON was ignored")
                    continue
                if not isinstance(frame, dict):
                    continue
                kind = str(frame.get("type") or "")
                if kind == "hello":
                    log.debug("slack: socket open (%s connections)", frame.get("num_connections"))
                elif kind == "disconnect":
                    raise Refresh(str(frame.get("reason") or "refresh_requested"))
                elif frame.get("envelope_id"):
                    payload = frame.get("payload")
                    yield Envelope(str(frame["envelope_id"]), kind, payload if isinstance(payload, dict) else {},
                                   int(frame.get("retry_attempt") or 0))
        except ConnectionClosed:
            return

    async def ack(self, envelope_id: str, payload: dict[str, Any] | None = None) -> None:
        frame: dict[str, Any] = {"envelope_id": envelope_id}
        if payload:
            frame["payload"] = payload
        await self.connection.send(json.dumps(frame, ensure_ascii=False))

    async def close(self) -> None:
        await self.connection.close()
