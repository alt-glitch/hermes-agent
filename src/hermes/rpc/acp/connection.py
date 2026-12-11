"""One editor connection, from its first frame to its hang-up, on the ACP SDK's own connection.

The SDK speaks JSON-RPC on asyncio streams. `hermes acp` holds its protocol pipe as a private handle
(`claim_stdout`: fd 1 goes to stderr so a stray print cannot corrupt a frame), so the streams are
made over the handles it is given: one thread reads lines into the reader, one writes frames in the
order the SDK queued them, so a slow editor never stalls the event loop.
"""

import asyncio
import logging
import queue
import threading
from typing import TYPE_CHECKING, BinaryIO

import acp

from hermes.rpc.acp.verbs import Agent, LazyApp

if TYPE_CHECKING:
    from hermes.core.home import Home

log = logging.getLogger("hermes.rpc.acp")

FRAME_LIMIT = 50 * 1024 * 1024
"""The longest frame read (an embedded file in a prompt); the SDK's own stdio default."""


def serve(home: Home, reader: BinaryIO, writer: BinaryIO) -> int:
    """Serve the Agent Client Protocol for *home*'s profile on *reader* and *writer* until the
    editor closes its end. Turns its prompts started are stopped; the exit status is 0."""
    app = LazyApp(home)
    try:
        asyncio.run(_serve(home, app, reader, writer))
    finally:
        app.close()
    return 0


async def _serve(home: Home, app: LazyApp, reader: BinaryIO, writer: BinaryIO) -> None:
    agent = Agent(home, app)
    sink = _Sink(writer)
    incoming, outgoing = _streams(reader, sink)
    try:
        await acp.run_agent(agent, outgoing, incoming, use_unstable_protocol=True, observers=[agent.observe])
    finally:
        await agent.aclose()
        sink.close()
        await asyncio.to_thread(sink.join)


def _streams(source: BinaryIO, sink: _Sink) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
    loop = asyncio.get_running_loop()
    incoming = asyncio.StreamReader(limit=FRAME_LIMIT)
    protocol = asyncio.StreamReaderProtocol(incoming)

    def read() -> None:
        try:
            for line in source:
                loop.call_soon_threadsafe(incoming.feed_data, line)
        except (OSError, ValueError):
            log.info("ACP: the editor's end could not be read", exc_info=True)
        finally:
            loop.call_soon_threadsafe(incoming.feed_eof)

    threading.Thread(target=read, name="acp-stdin", daemon=True).start()
    return incoming, asyncio.StreamWriter(sink, protocol, incoming, loop)


class _Sink(asyncio.WriteTransport):
    """Frames to the editor, written by one thread in the order they were queued."""

    def __init__(self, writer: BinaryIO) -> None:
        super().__init__()
        self._writer = writer
        self._queue: queue.SimpleQueue[bytes | None] = queue.SimpleQueue()
        self._closing = False
        self._thread = threading.Thread(target=self._write, name="acp-stdout", daemon=True)
        self._thread.start()

    def write(self, data: bytes | bytearray | memoryview) -> None:
        if not self._closing:
            self._queue.put(bytes(data))

    def _write(self) -> None:
        while (data := self._queue.get()) is not None:
            try:
                self._writer.write(data)
                self._writer.flush()
            except (BrokenPipeError, OSError, ValueError):
                return  # the editor is gone; nothing more can reach it

    def is_closing(self) -> bool:
        return self._closing

    def can_write_eof(self) -> bool:
        return False

    def get_write_buffer_size(self) -> int:
        return 0

    def close(self) -> None:
        if not self._closing:
            self._closing = True
            self._queue.put(None)

    def join(self) -> None:
        """Wait until every frame queued before `close` is written (or the editor is gone)."""
        self._thread.join(timeout=5)
