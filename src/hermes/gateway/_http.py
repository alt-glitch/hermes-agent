"""A small HTTP/1.1 server on the gateway's loop, for the OpenAI-compatible API.

Requests are parsed once into a frozen `Request` (method, path, query, lowercased headers, body);
a handler answers with a `Response` (a body) or a `Stream` (status, headers and an async iterator
of chunks, sent with chunked transfer: server-sent events). Keep-alive is honored; a body is read
by `Content-Length` (at most `MAX_BODY`), chunked request bodies are refused with 411.
"""
from __future__ import annotations

import asyncio
import contextlib
import email.utils
import json
import logging
import urllib.parse
from collections.abc import AsyncGenerator, Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from hermes.gateway.adapter import Bound, Listener

log = logging.getLogger("hermes.gateway.platforms.api_server")

MAX_BODY = 64 * 1024 * 1024
_REASONS = {200: "OK", 202: "Accepted", 400: "Bad Request", 401: "Unauthorized", 404: "Not Found",
            405: "Method Not Allowed", 409: "Conflict", 411: "Length Required", 413: "Payload Too Large",
            429: "Too Many Requests", 500: "Internal Server Error", 503: "Service Unavailable"}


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


async def serve_on(via: Listener | None, handler: Handler, host: str, port: int) -> Bound:
    """Serve *handler* where the gateway's `Listener` says (None: on `host:port`)."""
    if via is not None:
        return await via.serve(handler, host, port)
    return await serve(handler, host, port)


async def serve(handler: Handler, host: str, port: int) -> asyncio.Server:
    async def connection(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        peer = str((writer.get_extra_info("peername") or ("",))[0])
        try:
            while (request := await _read(reader, writer, peer)) is not None:
                try:
                    answer = await handler(request)
                except Exception:
                    log.exception("%s %s failed", request.method, request.path)
                    answer = Response.json(500, {"error": {"message": "internal error", "type": "server_error",
                                                           "param": None, "code": None}})
                keep = request.headers.get("connection", "").lower() != "close"
                if isinstance(answer, Stream):
                    await _stream(writer, answer)
                    keep = False
                else:
                    writer.write(_head(answer.status, answer.headers, len(answer.body)) + answer.body)
                    await writer.drain()
                if not keep:
                    break
        except (ConnectionError, asyncio.IncompleteReadError):
            pass
        finally:
            with contextlib.suppress(Exception):
                writer.close()

    return await asyncio.start_server(connection, host, port)


async def _read(reader: asyncio.StreamReader, writer: asyncio.StreamWriter, peer: str) -> Request | None:
    try:
        head = await reader.readuntil(b"\r\n\r\n")
    except (asyncio.IncompleteReadError, asyncio.LimitOverrunError):
        return None
    lines = head.decode("latin-1").split("\r\n")
    try:
        method, target, _version = lines[0].split(" ", 2)
    except ValueError:
        return None
    headers: dict[str, str] = {}
    for line in lines[1:]:
        name, sep, value = line.partition(":")
        if sep:
            headers[name.strip().lower()] = value.strip()
    if "chunked" in headers.get("transfer-encoding", "").lower():
        writer.write(_head(411, (), 0))
        return None
    length = int(headers.get("content-length", "0") or 0)
    if length > MAX_BODY:
        writer.write(_head(413, (), 0))
        return None
    body = await reader.readexactly(length) if length else b""
    url = urllib.parse.urlsplit(target)
    query = dict(urllib.parse.parse_qsl(url.query))
    return Request(method.upper(), urllib.parse.unquote(url.path), query, headers, body, peer)


def _head(status: int, headers: tuple[tuple[str, str], ...], length: int | None) -> bytes:
    lines = [f"HTTP/1.1 {status} {_REASONS.get(status, 'Status')}"]
    lines += [f"{name}: {value}" for name, value in headers]
    lines.append("Content-Length: " + str(length) if length is not None else "Transfer-Encoding: chunked")
    lines.append("Date: " + email.utils.formatdate(usegmt=True))
    return ("\r\n".join(lines) + "\r\n\r\n").encode()


async def _stream(writer: asyncio.StreamWriter, stream: Stream) -> None:
    writer.write(_head(stream.status, stream.headers, None))
    finished = False
    try:
        await writer.drain()
        async for chunk in stream.chunks:
            if chunk:
                writer.write(f"{len(chunk):x}\r\n".encode() + chunk + b"\r\n")
                await writer.drain()
        writer.write(b"0\r\n\r\n")
        await writer.drain()
        finished = True
    finally:
        if not finished:
            stream.closed()
            with contextlib.suppress(Exception):
                await stream.chunks.aclose()
