"""JSON-RPC over a child process's stdio: one JSON object per line each way.

The protocol owns file descriptor 1. Before serving, `claim_stdout` moves the process's own
stdout (prints, and children that inherit fd 1) onto stderr, so nothing but frames reaches the
client.
"""
from __future__ import annotations

import os
import queue
import sys
import threading
from typing import TYPE_CHECKING, BinaryIO

if TYPE_CHECKING:
    from hermes.rpc.server import Dispatcher


def claim_stdout() -> BinaryIO:
    """A private handle on the real stdout for frames; fd 1 and `sys.stdout` now go to stderr."""
    protocol = os.fdopen(os.dup(1), "wb", buffering=0)
    os.dup2(2, 1)
    sys.stdout = sys.stderr
    return protocol


def serve(dispatcher: Dispatcher, reader: BinaryIO, writer: BinaryIO) -> int:
    from hermes.rpc.server import Connection

    outbound: queue.SimpleQueue[str | None] = queue.SimpleQueue()

    def write() -> None:
        while (text := outbound.get()) is not None:
            try:
                writer.write(text.encode("utf-8") + b"\n")
                writer.flush()
            except (BrokenPipeError, OSError, ValueError):
                return

    connection = Connection(send=outbound.put)
    thread = threading.Thread(target=write, name="rpc-stdout", daemon=True)
    thread.start()
    try:
        for line in reader:
            text = line.decode("utf-8", "replace").strip()
            if text:
                dispatcher.receive(connection, text)
    finally:
        dispatcher.closed(connection)
        outbound.put(None)
        thread.join(timeout=5)
    return 0
