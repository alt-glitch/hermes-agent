"""Slack's Socket Mode through slack_sdk's aiohttp `SocketModeClient` (the client `main`'s slack-bolt app drives).

The SDK owns the protocol: `apps.connections.open` for a one-time `wss://` URL, `hello`, pings, the
`disconnect` Slack sends before it closes a connection for maintenance, and reconnecting. Each envelope
(`events_api`, `slash_commands`, `interactive`) is queued here as an `Envelope` and acknowledged by the
adapter when it has admitted it (`ack`), with a `payload` where Slack shows one (a slash command's immediate
answer): an event left unacknowledged for 3 seconds is delivered again with a higher `retry_attempt`.
"""

import asyncio
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True, slots=True)
class Envelope:
    id: str
    kind: str
    payload: dict[str, Any]
    retry: int = 0


class Socket:
    """One Socket Mode client, connected; its envelopes in arrival order until `close`."""

    def __init__(self, client: Any, queue: asyncio.Queue[Envelope | None]) -> None:
        self.client = client
        self._queue = queue

    @classmethod
    async def open(cls, app_token: str, web: Any, proxy: str | None) -> Socket:
        """Connect with *app_token*; *web* is the `AsyncWebClient` that calls `apps.connections.open`."""
        from slack_sdk.socket_mode.aiohttp import SocketModeClient

        queue: asyncio.Queue[Envelope | None] = asyncio.Queue()

        async def listen(_client: Any, request: Any) -> None:
            payload = request.payload if isinstance(request.payload, dict) else {}
            queue.put_nowait(Envelope(str(request.envelope_id), str(request.type), payload,
                                      int(request.retry_attempt or 0)))

        client = SocketModeClient(app_token=app_token, web_client=web, proxy=proxy, auto_reconnect_enabled=True)
        client.socket_mode_request_listeners.append(listen)
        await client.connect()
        return cls(client, queue)

    async def envelopes(self) -> AsyncIterator[Envelope]:
        """Envelopes until `close`; the SDK reconnects underneath."""
        while (envelope := await self._queue.get()) is not None:
            yield envelope

    async def ack(self, envelope_id: str, payload: dict[str, Any] | None = None) -> None:
        from slack_sdk.socket_mode.response import SocketModeResponse

        await self.client.send_socket_mode_response(SocketModeResponse(envelope_id=envelope_id, payload=payload))

    async def close(self) -> None:
        self._queue.put_nowait(None)
        await self.client.close()
