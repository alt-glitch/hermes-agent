"""The one polled wait for a condition nothing announces (a process count inside a container, a file a
server writes, a tool list a server grows): ask *check* until it holds or *within* runs out. A test that has an
event to wait on (a process's end, a thread's join, a reply) waits on that instead."""

import time
from collections.abc import Callable


def until[T](check: Callable[[], T], within: float, every: float = 0.05) -> T:
    """*check*'s last answer: truthy as soon as it is, else whatever it gave when *within* seconds ran out."""
    deadline = time.monotonic() + within
    while not (answer := check()) and time.monotonic() < deadline:
        time.sleep(every)
    return answer
