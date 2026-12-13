"""What an adapter learns from one HTTP request, against real sockets: an answer whatever its status, a
request that never left (safe to retry), or one that left and got no answer (its fate unknown).

Adapters turn these into `SendResult`s (`write`), so a send the platform may have taken is never
retried blindly and one that never left is never reported as possibly delivered.
"""

import asyncio
import socket
import threading
from collections.abc import Awaitable, Callable

import pytest

from hermes.gateway.platforms.http_client import Lost, NotSent, Web, write
from hermes.gateway.types import Outcome, SendResult

type Handler = Callable[[asyncio.StreamReader, asyncio.StreamWriter], Awaitable[None]]


async def _serve(handler: Handler) -> tuple[asyncio.Server, str]:
    server = await asyncio.start_server(handler, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    return server, f"http://127.0.0.1:{port}"


async def _head(reader: asyncio.StreamReader) -> list[str]:
    lines = []
    while (line := await reader.readline()) not in (b"\r\n", b""):
        lines.append(line.decode().rstrip("\r\n"))
    return lines


def _answer(status: int, body: bytes = b"", headers: tuple[str, ...] = ()) -> bytes:
    head = [f"HTTP/1.1 {status} X", f"Content-Length: {len(body)}", *headers, "", ""]
    return "\r\n".join(head).encode() + body


def _closed_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def test_a_refused_connection_never_left_and_is_a_refused_write() -> None:
    async def run() -> None:
        async with Web(f"http://127.0.0.1:{_closed_port()}") as web:
            with pytest.raises(NotSent):
                await web.request("GET", "/x")
            result = await write(web.request("POST", "/x", json_body={"a": 1}))
        assert isinstance(result, SendResult) and result.outcome is Outcome.REFUSED

    asyncio.run(run())


def test_a_request_the_server_read_but_never_answered_is_lost_and_its_write_unknown() -> None:
    async def hang_up(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        await _head(reader)
        writer.close()

    async def run() -> None:
        server, url = await _serve(hang_up)
        async with server, Web(url) as web:
            with pytest.raises(Lost):
                await web.request("GET", "/x")
            result = await write(web.request("POST", "/send", json_body={"text": "hi"}))
        assert isinstance(result, SendResult) and result.outcome is Outcome.UNKNOWN

    asyncio.run(run())


def test_an_error_status_is_an_answer_with_its_wait() -> None:
    async def busy(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        await _head(reader)
        writer.write(_answer(429, b'{"error": "slow down"}', ("Retry-After: 7",)))
        await writer.drain()
        writer.close()

    async def run() -> None:
        server, url = await _serve(busy)
        async with server, Web(url) as web:
            reply = await web.request("POST", "/send", json_body={})
        assert (reply.status, reply.json(), reply.retry_after and reply.retry_after.seconds) == (
            429, {"error": "slow down"}, 7.0)
        refused = reply.refused()
        assert refused.outcome is Outcome.REFUSED and refused.retry_after is not None

    asyncio.run(run())


def test_a_download_past_its_limit_is_refused() -> None:
    async def big(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        await _head(reader)
        writer.write(_answer(200, b"x" * 5000))
        await writer.drain()
        writer.close()

    async def run() -> None:
        server, url = await _serve(big)
        async with server, Web(url) as web:
            with pytest.raises(ValueError):
                await web.download("/file", 4999)
            assert await web.download("/file", 5000) == b"x" * 5000

    asyncio.run(run())


def test_a_redirect_to_another_host_does_not_carry_the_token() -> None:
    seen: dict[str, list[str]] = {}

    def recorder(name: str, answer: Callable[[], bytes]) -> Handler:
        async def handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
            seen[name] = await _head(reader)
            writer.write(answer())
            await writer.drain()
            writer.close()
        return handle

    async def run() -> None:
        other, other_url = await _serve(recorder("other", lambda: _answer(200, b"file")))
        # 127.0.0.1 and localhost are different origins to an HTTP client.
        other_url = other_url.replace("127.0.0.1", "localhost")
        first, url = await _serve(recorder("first", lambda: _answer(302, headers=(f"Location: {other_url}/f",))))
        async with first, other, Web(url, headers={"Authorization": "Bearer secret"}) as web:
            assert await web.download("/start", 100) == b"file"
        assert any(line.lower() == "authorization: bearer secret" for line in seen["first"])
        assert not any(line.lower().startswith("authorization:") for line in seen["other"])

    asyncio.run(run())


def test_a_stream_yields_lines_as_they_come_and_a_stall_is_lost() -> None:
    async def stream(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        await _head(reader)
        writer.write(b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n")
        for chunk in (b"data: one\n\n", b"data: two\r\n"):
            writer.write(f"{len(chunk):x}\r\n".encode() + chunk + b"\r\n")
        await writer.drain()
        await reader.read()   # then nothing more until the client goes away

    async def run() -> None:
        server, url = await _serve(stream)
        got: list[str] = []
        async with server, Web(url) as web:
            with pytest.raises(Lost):
                async for line in web.lines("GET", "/events", timeout=0.5):
                    got.append(line)
        assert got == ["data: one", "", "data: two"]

    asyncio.run(run())


def test_a_stream_refused_by_status_is_lost_with_the_status() -> None:
    async def gone(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        await _head(reader)
        writer.write(_answer(401, b"unauthorized"))
        await writer.drain()
        writer.close()

    async def run() -> None:
        server, url = await _serve(gone)
        async with server, Web(url) as web:
            with pytest.raises(Lost, match="HTTP 401: unauthorized"):
                async for _ in web.lines("GET", "/events"):
                    pass

    asyncio.run(run())


def test_leaving_a_stream_early_closes_it_and_leaves_no_thread() -> None:
    async def run() -> None:
        ended = asyncio.Event()

        async def stream(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
            await _head(reader)
            writer.write(b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n4\r\none\n\r\n")
            await writer.drain()
            await reader.read()   # returns when the client closes the connection
            ended.set()

        server, url = await _serve(stream)
        async with server, Web(url) as web:
            async for line in web.lines("GET", "/events"):
                assert line == "one"
                break
            await asyncio.wait_for(ended.wait(), 10)

    before = threading.active_count()
    asyncio.run(run())
    assert threading.active_count() == before
