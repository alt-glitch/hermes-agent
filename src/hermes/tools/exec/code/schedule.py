"""The order a program's tool calls run in.

Calls are taken in the order they arrive (a program's threads may issue several at once). A call whose tool is
`parallel_safe` (the flag the agent loop uses to run a round's calls together) runs beside other such calls, at most
`width` at once. Any other call is a barrier: it starts only after every earlier call has ended, and no later call
starts until it ends, so dependent writes happen in the order the program asked for them. The queue is strict:
a read issued after a write waits for that write.

`stop()` ends the program's authority: queued calls are refused without running, a later `submit` is refused at
once, and calls already running are left to end (they see the program's `Cancel`). Every submitted call resolves
exactly once. The scheduler owns its worker threads; `close()` joins them.
"""

import threading
from collections import deque
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass
from functools import partial


@dataclass(frozen=True, slots=True)
class Request:
    index: int
    tool: str
    args: object
    parallel: bool


@dataclass(frozen=True, slots=True)
class Stopped:
    """The call never ran: the program was stopped before the host could start it."""

    request: Request


class Scheduler[R]:
    def __init__(self, run: Callable[[Request], R], *, width: int = 8,
                 started: Callable[[Request], None] | None = None) -> None:
        self._run = run
        self._started = started
        self.width = width
        self._lock = threading.Lock()
        self._idle = threading.Condition(self._lock)
        self._queue: deque[tuple[Request, Future[R | Stopped]]] = deque()
        self._running = 0
        self._barrier = False
        self._stopped = False
        self._next = 0
        self._pool = ThreadPoolExecutor(max_workers=width, thread_name_prefix="hermes-program-call")

    def submit(self, tool: str, args: object, parallel: bool) -> Future[R | Stopped]:
        future: Future[R | Stopped] = Future()
        with self._lock:
            request = Request(self._next, tool, args, parallel)
            self._next += 1
            if self._stopped:
                future.set_result(Stopped(request))
                return future
            self._queue.append((request, future))
            self._pump()
        return future

    def stop(self) -> None:
        with self._lock:
            self._stopped = True
            refused = list(self._queue)
            self._queue.clear()
        for request, future in refused:
            future.set_result(Stopped(request))

    def join(self) -> None:
        """Wait until no call is running."""
        with self._idle:
            self._idle.wait_for(lambda: self._running == 0 and (self._stopped or not self._queue))

    def close(self) -> None:
        self.stop()
        self.join()
        self._pool.shutdown(wait=True)

    def _pump(self) -> None:
        """Start calls from the head of the queue while the rules allow (the lock is held)."""
        while self._queue:
            request, future = self._queue[0]
            if request.parallel:
                if self._barrier or self._running >= self.width:
                    return
            elif self._running:
                return
            self._queue.popleft()
            self._running += 1
            self._barrier = not request.parallel
            if self._started is not None:
                self._started(request)
            self._pool.submit(self._go, request, future)

    def _go(self, request: Request, future: Future[R | Stopped]) -> None:
        """Run one call; the queue moves on before its future resolves, so whoever waits on it sees the calls its
        end let start already started."""
        finish: Callable[[], None]
        try:
            finish = partial(future.set_result, self._run(request))
        except BaseException as exc:  # handed to the waiter below, never dropped
            finish = partial(future.set_exception, exc)
        with self._lock:
            self._running -= 1
            if not request.parallel:
                self._barrier = False
            if not self._stopped:
                self._pump()
            self._idle.notify_all()
        finish()
