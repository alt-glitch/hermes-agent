"""JSON-RPC over WebSocket, one message per text frame, for the desktop app and the dashboard.

The client offers two subprotocols: `hermes.wire.v1` and `hermes.token.<credential>`; a handshake
without one is refused with 401 before any frame is read. The credential is the server's token or a
ticket: `GET /api/ticket` with `Authorization: Bearer <token>` mints one, good for one handshake
within 30 s (what `hermes gateway attach` hands a client, so the long-lived token never leaves the
profile's owner-only `endpoint.json`). The token travels as a subprotocol, never in the URL, so it is
not written to access logs or browser history. `GET /health` answers 200 without a credential so a
supervisor can probe readiness. The WebSocket is accepted on any other path (a remote backend is
dialed at `<base>/api/ws`); `GET /api/files/stream` serves media files (`transport.media`). Binds to loopback
unless told otherwise.
"""
from __future__ import annotations

import asyncio
import hmac
import json
import secrets
import sys
import threading
import time
from collections.abc import Callable, Sequence
from http import HTTPStatus

from websockets.asyncio.server import Server, ServerConnection, serve
from websockets.datastructures import Headers
from websockets.http11 import Request, Response
from websockets.typing import Subprotocol

from hermes.rpc.transport import media
from hermes.rpc.server import Connection, Dispatcher

SUBPROTOCOL = "hermes.wire.v1"
TOKEN_PREFIX = "hermes.token."
MAX_FRAME = 64 * 1024 * 1024      # attachments travel as base64 in one frame
MAX_BACKLOG = 100_000             # frames queued for a client that stopped reading: drop it, it will resume
TICKET_TTL = 30.0


class Tickets:
    """Single-use credentials: each redeems once, within `TICKET_TTL` of its minting."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._open: dict[str, float] = {}

    def mint(self) -> str:
        ticket, now = secrets.token_urlsafe(24), time.monotonic()
        with self._lock:
            self._open = {t: at for t, at in self._open.items() if now - at < TICKET_TTL}
            self._open[ticket] = now
        return ticket

    def redeem(self, ticket: str) -> bool:
        with self._lock:
            minted = self._open.pop(ticket, None)
        return minted is not None and time.monotonic() - minted < TICKET_TTL


def _offered(request: Request) -> list[str]:
    raw = ",".join(request.headers.get_all("Sec-WebSocket-Protocol"))
    return [part.strip() for part in raw.split(",") if part.strip()]


def _authorize(token: str, tickets: Tickets) -> Callable[[ServerConnection, Request], Response | None]:
    refused = Response(HTTPStatus.UNAUTHORIZED.value, "Unauthorized", Headers(), b"missing or wrong token\n")

    def check(connection: ServerConnection, request: Request) -> Response | None:
        path = request.path.split("?")[0]
        if path == "/health":
            return connection.respond(HTTPStatus.OK, "ok\n")
        if path in ("/api/ticket", media.ROUTE):
            bearer = request.headers.get("Authorization", "").removeprefix("Bearer ")
            if not hmac.compare_digest(bearer.encode(), token.encode()):
                return refused
            if path == media.ROUTE:
                return media.respond(request.path, request.headers.get("Range"))
            body = json.dumps({"ticket": tickets.mint(), "expires_in": TICKET_TTL}).encode()
            return Response(HTTPStatus.OK.value, "OK", Headers({"Content-Type": "application/json"}), body)
        offered = _offered(request)
        given = next((p[len(TOKEN_PREFIX):] for p in offered if p.startswith(TOKEN_PREFIX)), "")
        if SUBPROTOCOL not in offered or not given:
            return refused
        if not hmac.compare_digest(given.encode(), token.encode()) and not tickets.redeem(given):
            return refused
        return None

    return check


def _select(connection: ServerConnection, offered: Sequence[Subprotocol]) -> Subprotocol | None:
    return Subprotocol(SUBPROTOCOL)


async def _session(dispatcher: Dispatcher, socket: ServerConnection) -> None:
    loop = asyncio.get_running_loop()
    outbound: asyncio.Queue[str | None] = asyncio.Queue()

    def send(text: str) -> None:
        loop.call_soon_threadsafe(outbound.put_nowait, text)

    connection = Connection(send=send)

    async def write() -> None:
        while (text := await outbound.get()) is not None:
            if outbound.qsize() > MAX_BACKLOG:
                await socket.close(1013, "too far behind; resume from your cursor")
                return
            await socket.send(text)

    writer = asyncio.create_task(write())
    try:
        async for message in socket:
            if isinstance(message, str):
                dispatcher.receive(connection, message)
    except Exception:  # a dropped socket ends the session like a close does
        pass
    finally:
        dispatcher.closed(connection)
        outbound.put_nowait(None)
        await asyncio.gather(writer, return_exceptions=True)


async def run(dispatcher: Dispatcher, host: str, port: int, token: str, ready: Callable[[str], None]) -> None:
    server: Server
    check = _authorize(token, Tickets())
    async with serve(lambda socket: _session(dispatcher, socket), host, port, process_request=check,
                     select_subprotocol=_select, max_size=MAX_FRAME, ping_interval=20, ping_timeout=60) as server:
        bound = next(iter(server.sockets)).getsockname()
        ready(json.dumps({"url": f"ws://{bound[0]}:{bound[1]}/", "token": token, "subprotocol": SUBPROTOCOL}))
        await server.serve_forever()


def announce(line: str) -> None:
    sys.stdout.write(line + "\n")
    sys.stdout.flush()
