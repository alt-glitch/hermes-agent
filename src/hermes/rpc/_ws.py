"""JSON-RPC over WebSocket, one message per text frame, for the desktop app and the dashboard.

The client offers two subprotocols: `hermes.wire.v1` and `hermes.token.<token>`; a handshake
without the token is refused with 401 before any frame is read. `GET /health` answers 200 without
a token so a supervisor can probe readiness. Binds to loopback unless told otherwise.
"""
from __future__ import annotations

import asyncio
import hmac
import json
import sys
from collections.abc import Callable, Sequence
from http import HTTPStatus

from websockets.asyncio.server import Server, ServerConnection, serve
from websockets.datastructures import Headers
from websockets.http11 import Request, Response
from websockets.typing import Subprotocol

from hermes.rpc.server import Connection, Dispatcher

SUBPROTOCOL = "hermes.wire.v1"
TOKEN_PREFIX = "hermes.token."
MAX_FRAME = 64 * 1024 * 1024      # attachments travel as base64 in one frame
MAX_BACKLOG = 100_000             # frames queued for a client that stopped reading: drop it, it will resume


def _offered(request: Request) -> list[str]:
    raw = ",".join(request.headers.get_all("Sec-WebSocket-Protocol"))
    return [part.strip() for part in raw.split(",") if part.strip()]


def _authorize(token: str) -> Callable[[ServerConnection, Request], Response | None]:
    def check(connection: ServerConnection, request: Request) -> Response | None:
        if request.path.split("?")[0] == "/health":
            return connection.respond(HTTPStatus.OK, "ok\n")
        offered = _offered(request)
        given = next((p[len(TOKEN_PREFIX):] for p in offered if p.startswith(TOKEN_PREFIX)), "")
        if SUBPROTOCOL not in offered or not hmac.compare_digest(given.encode(), token.encode()):
            return Response(HTTPStatus.UNAUTHORIZED.value, "Unauthorized", Headers(), b"missing or wrong token\n")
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
    async with serve(lambda socket: _session(dispatcher, socket), host, port, process_request=_authorize(token),
                     select_subprotocol=_select, max_size=MAX_FRAME, ping_interval=20, ping_timeout=60) as server:
        bound = next(iter(server.sockets)).getsockname()
        ready(json.dumps({"url": f"ws://{bound[0]}:{bound[1]}/", "token": token, "subprotocol": SUBPROTOCOL}))
        await server.serve_forever()


def announce(line: str) -> None:
    sys.stdout.write(line + "\n")
    sys.stdout.flush()
