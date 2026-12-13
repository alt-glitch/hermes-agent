"""The one polled wait the tests use: a condition that code on another thread, task or process makes true.

`until(check)` returns the first truthy value *check* gives and fails the test (`AssertionError`, with *why*) when
*timeout* seconds pass first; `until_async` is the same on a running loop. Replaces the copies of this loop that
tests used to carry, each with its own sleep.
"""

import asyncio
import time
from collections.abc import Callable


def _reason(why: str | Callable[[], object]) -> str:
    return why if isinstance(why, str) else str(why())


def until[T](check: Callable[[], T], *, timeout: float = 30.0, interval: float = 0.02,
             why: str | Callable[[], object] = "timed out") -> T:
    deadline = time.monotonic() + timeout
    while not (value := check()):
        if time.monotonic() >= deadline:
            raise AssertionError(_reason(why))
        time.sleep(interval)
    return value


async def until_async[T](check: Callable[[], T], *, timeout: float = 30.0, interval: float = 0.01,
                         why: str | Callable[[], object] = "timed out") -> T:
    deadline = time.monotonic() + timeout
    while not (value := check()):
        if time.monotonic() >= deadline:
            raise AssertionError(_reason(why))
        await asyncio.sleep(interval)
    return value
