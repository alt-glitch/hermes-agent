"""The gateway's HTTP serving, on aiohttp's server (`main` served its API and webhooks with `aiohttp.web`).

A request is read once into a frozen `Request` (method, path, query, lowercased headers, body, peer);
a handler answers with a `Response` (a body) or a `Stream` (status, headers and an async iterator of
chunks, sent with chunked transfer: server-sent events). aiohttp owns the protocol: parsing, keep-alive,
chunked request bodies, and the `MAX_BODY` cap (413). It is imported when a server starts, so the
adapters that only name these types load none of it.
"""

import asyncio
import contextlib
import json
import logging
from collections.abc import AsyncGenerator, Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from aiohttp import web

    from hermes.gateway.adapter import Bound, Listener

log = logging.getLogger("hermes.gateway.platforms.api_server")

MAX_BODY = 64 * 1024 * 1024


@dataclass(frozen=True, slots=True)
class Request:
    method: str
    path: str
    query: Mapping[str, str]
    headers: Mapping[str, str]
    body: bytes
    peer: str

    def json(self) -> Any:
        return json.loads(self.body or b"{}")


@dataclass(frozen=True, slots=True)
class Response:
    status: int
    body: bytes = b""
    headers: tuple[tuple[str, str], ...] = ()

    @classmethod
    def json(cls, status: int, value: Any, headers: tuple[tuple[str, str], ...] = ()) -> Response:
        return cls(status, json.dumps(value).encode(), (("Content-Type", "application/json; charset=utf-8"),
                                                         *headers))


@dataclass(slots=True)
class Stream:
    status: int
    headers: tuple[tuple[str, str], ...]
    chunks: AsyncGenerator[bytes]
    closed: Callable[[], None] = field(default=lambda: None)
    """Called when the client went away before the stream ended."""


type Handler = Callable[[Request], Awaitable[Response | Stream]]

_FAILED = Response.json(500, {"error": {"message": "internal error", "type": "server_error", "param": None,
                                        "code": None}})


class Served:
    """A handler served on its own port. `close` stops accepting; `wait_closed` waits for the shutdown."""

    def __init__(self, runner: web.AppRunner) -> None:
        self._runner = runner
        self._stopping: asyncio.Task[None] | None = None

    @property
    def port(self) -> int:
        address = self._runner.addresses[0]
        return int(address[1])

    def close(self) -> None:
        if self._stopping is None:
            self._stopping = asyncio.get_running_loop().create_task(self._runner.cleanup())

    async def wait_closed(self) -> None:
        if self._stopping is not None:
            await self._stopping


async def serve_on(via: Listener | None, handler: Handler, host: str, port: int) -> Bound:
    """Serve *handler* where the gateway's `Listener` says (None: on `host:port`)."""
    if via is not None:
        return await via.serve(handler, host, port)
    return await serve(handler, host, port)


async def serve(handler: Handler, host: str, port: int) -> Served:
    """Serve *handler* on `host:port` (0: a free port, read back from `Served.port`). Raises OSError when the
    address is taken."""
    from aiohttp import web

    async def answer(raw: web.Request) -> web.StreamResponse:
        request = Request(raw.method.upper(), raw.path, dict(raw.query),
                          {name.lower(): value for name, value in raw.headers.items()}, await raw.read(),
                          raw.remote or "")
        try:
            reply = await handler(request)
        except Exception:
            log.exception("%s %s failed", request.method, request.path)
            reply = _FAILED
        if isinstance(reply, Stream):
            return await _stream(raw, reply)
        return web.Response(status=reply.status, body=reply.body, headers=reply.headers)

    app = web.Application(client_max_size=MAX_BODY)
    app.router.add_route("*", "/{tail:.*}", answer)
    runner = web.AppRunner(app, access_log=None, handle_signals=False)
    await runner.setup()
    try:
        await web.TCPSite(runner, host, port).start()
    except BaseException:
        await runner.cleanup()
        raise
    return Served(runner)


async def _stream(raw: web.Request, stream: Stream) -> web.StreamResponse:
    from aiohttp import web

    response = web.StreamResponse(status=stream.status, headers=stream.headers)
    finished = False
    try:
        await response.prepare(raw)
        async for chunk in stream.chunks:
            if chunk:
                await response.write(chunk)
        await response.write_eof()
        finished = True
    except ConnectionError:
        pass
    finally:
        if not finished:
            stream.closed()
            with contextlib.suppress(Exception):
                await stream.chunks.aclose()
    return response
