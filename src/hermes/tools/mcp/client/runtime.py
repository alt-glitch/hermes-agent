"""The event loop the MCP SDK runs on: one asyncio loop on one daemon thread per hub.

The SDK is async and its contexts must be entered and left by one task, while the tools that use a
server are threads with deadlines. `Runtime.submit` hands a coroutine to the loop and returns a
`concurrent.futures.Future` the calling thread waits on (cancelling it cancels the task). The
thread starts with the first coroutine, so a hub whose servers never connect costs no thread.
`close()` cancels what is still running, lets those tasks unwind (a stdio server is stopped in its
task's cleanup) for a bounded time, then stops the loop; a later `submit` starts a fresh one.
"""

import asyncio
import concurrent.futures
import logging
import threading
from collections.abc import Callable, Coroutine
from typing import Any

from hermes.core.owner import Background
from hermes.core.units import seconds

logger = logging.getLogger(__name__)

UNWIND_S = 8.0


class Runtime:
    def __init__(self, name: str = "mcp") -> None:
        self._name = name
        self._lock = threading.Lock()
        self._loop: asyncio.AbstractEventLoop | None = None
        self._jobs: Background | None = None   # one owner per loop: a closed runtime starts a fresh one

    def _running(self) -> asyncio.AbstractEventLoop:
        with self._lock:
            if self._loop is None:
                loop = asyncio.new_event_loop()
                loop.set_exception_handler(_quiet)
                self._jobs = Background(self._name)
                self._jobs.thread("loop", lambda _stop: _run(loop))
                self._loop = loop
            return self._loop

    def submit[T](self, coro: Coroutine[Any, Any, T]) -> concurrent.futures.Future[T]:
        return asyncio.run_coroutine_threadsafe(coro, self._running())

    def call_soon(self, callback: Callable[..., object], *args: object) -> None:
        """Run a plain callback on the loop thread (setting an event the loop waits on)."""
        with self._lock:
            loop = self._loop
        if loop is not None and not loop.is_closed():
            loop.call_soon_threadsafe(callback, *args)

    def close(self, wait: float = UNWIND_S) -> None:
        with self._lock:
            loop, self._loop = self._loop, None
            jobs, self._jobs = self._jobs, None
        if loop is None or loop.is_closed():
            return
        try:
            asyncio.run_coroutine_threadsafe(_unwind(wait), loop).result(wait + 1.0)
        except Exception:
            logger.debug("MCP runtime: tasks still unwinding at close", exc_info=True)
        loop.call_soon_threadsafe(loop.stop)
        if jobs is not None:
            jobs.close(seconds(wait))


def _run(loop: asyncio.AbstractEventLoop) -> None:
    try:
        loop.run_forever()
    finally:
        loop.close()


async def _unwind(wait: float) -> None:
    here = asyncio.current_task()
    tasks = [t for t in asyncio.all_tasks() if t is not here]
    for task in tasks:
        task.cancel()
    if tasks:
        await asyncio.wait(tasks, timeout=wait)


def _quiet(loop: asyncio.AbstractEventLoop, context: dict[str, Any]) -> None:
    """A task nobody awaits any more (its caller timed out) is not an error worth a traceback."""
    logger.debug("MCP loop: %s", context.get("message"), exc_info=context.get("exception"))
