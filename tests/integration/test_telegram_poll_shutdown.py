"""A stopped gateway must release Telegram's one outstanding poll before a successor connects."""

import asyncio

import pytest
from telegram.error import TelegramError

from hermes.core.secret import Secret
from hermes.gateway.platforms.telegram import TelegramAdapter, build


@pytest.mark.parametrize("stop", ["adapter", "cancel"])
def test_shutdown_closes_the_peer_socket_while_the_poll_is_pending(stop: str) -> None:
    async def run() -> None:
        polls = asyncio.Queue[tuple[asyncio.StreamReader, asyncio.StreamWriter]]()

        async def unexpected(_: object) -> None:
            pytest.fail("A closed poll delivered an update")

        async with await asyncio.start_server(lambda r, w: polls.put_nowait((r, w)), "127.0.0.1", 0) as server:
            port = server.sockets[0].getsockname()[1]
            adapter = TelegramAdapter(build(Secret("1:synthetic"), f"http://127.0.0.1:{port}/testing", None))
            listener = asyncio.create_task(adapter.listen(unexpected))
            reader, writer = await asyncio.wait_for(polls.get(), 3)
            try:
                request = await reader.readuntil(b"\r\n\r\n")
                assert request.startswith(b"POST /testing/bot1:synthetic/getUpdates ")
                size = int(request.lower().split(b"content-length:")[1].split(b"\r")[0])
                await reader.readexactly(size)
                # The service deliberately never replies. A cancelled Python task alone
                # does not prove the socket that blocks the next poll has been released.
                if stop == "adapter":
                    await adapter.close()
                    await asyncio.wait_for(listener, 2)
                else:
                    listener.cancel()
                    with pytest.raises(asyncio.CancelledError):
                        await listener
                assert await asyncio.wait_for(reader.read(1), 2) == b""
            finally:
                writer.close()
                await writer.wait_closed()
                await adapter.close()
                listener.cancel()
                await asyncio.gather(listener, return_exceptions=True)

    asyncio.run(run())


@pytest.mark.parametrize("redirect", [False, True])
def test_poll_uses_the_configured_proxy_and_never_follows_a_redirect(redirect: bool) -> None:
    async def run() -> None:
        polls = asyncio.Queue[tuple[asyncio.StreamReader, asyncio.StreamWriter]]()
        async with await asyncio.start_server(lambda r, w: polls.put_nowait((r, w)), "127.0.0.1", 0) as server:
            proxy = f"http://127.0.0.1:{server.sockets[0].getsockname()[1]}"
            bot = build(Secret("1:synthetic"), "http://127.0.0.1:1/testing", proxy)
            poll = asyncio.create_task(bot.get_updates(timeout=25, read_timeout=3))
            reader, writer = await asyncio.wait_for(polls.get(), 3)
            try:
                request = await reader.readuntil(b"\r\n\r\n")
                assert request.startswith(b"POST http://127.0.0.1:1/testing/bot1:synthetic/getUpdates ")
                size = int(request.lower().split(b"content-length:")[1].split(b"\r")[0])
                await reader.readexactly(size)
                if redirect:
                    writer.write(b"HTTP/1.1 302 Found\r\nLocation: /other\r\nContent-Length: 0\r\n\r\n")
                    with pytest.raises(TelegramError):
                        await poll
                    assert polls.empty()   # the redirect was not followed: no second request
                else:
                    writer.write(b'HTTP/1.1 200 OK\r\nConnection: close\r\n\r\n{"ok":true,"result":[{"update_id":42}]}')
                    writer.close()
                    assert [update.update_id for update in await poll] == [42]
            finally:
                writer.close()
                await writer.wait_closed()
                poll.cancel()
                await asyncio.gather(poll, return_exceptions=True)

    asyncio.run(run())
