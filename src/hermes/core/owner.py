"""Background work with an owner: every thread and asyncio task is started, stopped and heard by one.

A `Background` belongs to one lifetime (a process, a gateway, an adapter, a session, a connection).
It starts each job in a copy of the caller's context, so the bound home, profile and log fields go
with the work (a bare `threading.Thread` starts with an empty context). It keeps every job until it
ends and says how it ended (`Ended`): `Returned`, `Raised`, `Cancelled`, or `StillRunning` when it
outlived the deadline of `close`. A job that raises is logged once with its name and never takes its
siblings down. `close` refuses new jobs, asks every thread to stop (its `Stop`), cancels every task,
joins them all against one deadline and returns the report; Python cannot interrupt a thread, so one
that does not stop is reported, never hidden.

`call(key, fn, timeout)` bounds a blocking call that may hang (a cold read on a network file system):
while an earlier call for the same key is still stuck, a new one answers `TimedOut` at once instead
of starting another thread.
"""

import asyncio
import contextvars
import logging
import threading
import time
from collections.abc import Callable, Coroutine
from typing import Final

from hermes.core.units import Seconds

logger = logging.getLogger(__name__)

CLOSE_TIMEOUT: Final = Seconds(5.0)


class Closed(RuntimeError):
    """The owner is closed (or closing): it starts nothing new."""


class Returned:
    __slots__ = ("value",)

    def __init__(self, value: object) -> None:
        self.value = value

    def __repr__(self) -> str:
        return "Returned()"


class Raised:
    __slots__ = ("error",)

    def __init__(self, error: BaseException) -> None:
        self.error = error

    def __repr__(self) -> str:
        return f"Raised({type(self.error).__name__}: {self.error})"


class Cancelled:
    __slots__ = ()

    def __repr__(self) -> str:
        return "Cancelled()"


class StillRunning:
    """The job had not ended when its owner's close deadline passed."""

    __slots__ = ("waited",)

    def __init__(self, waited: Seconds) -> None:
        self.waited = waited

    def __repr__(self) -> str:
        return f"StillRunning(waited={self.waited:.1f}s)"


type Ended = Returned | Raised | Cancelled | StillRunning


class TimedOut:
    """`Background.call` gave up waiting (or an earlier call for the same key is still stuck)."""

    __slots__ = ()

    def __repr__(self) -> str:
        return "TimedOut()"


TIMED_OUT: Final = TimedOut()


class Stop:
    """How a thread hears that its owner wants it to stop: poll `stopped`, or sleep in `wait`."""

    __slots__ = ("_event",)

    def __init__(self) -> None:
        self._event = threading.Event()

    @property
    def stopped(self) -> bool:
        return self._event.is_set()

    def wait(self, timeout: Seconds | None = None) -> bool:
        """Sleep up to *timeout* seconds; True as soon as a stop is asked for."""
        return self._event.wait(timeout)

    def set(self) -> None:
        self._event.set()


class Job:
    """One thread or task an owner started."""

    __slots__ = ("_done", "_ended", "_task", "_thread", "kind", "name", "started", "stop")

    def __init__(self, name: str, kind: str) -> None:
        self.name, self.kind = name, kind
        self.stop = Stop()
        self.started = time.monotonic()
        self._ended: Ended | None = None
        self._done = threading.Event()
        self._thread: threading.Thread | None = None
        self._task: asyncio.Task[object] | None = None

    def outcome(self) -> Ended | None:
        """How the job ended; None while it runs."""
        return self._ended

    def done(self) -> bool:
        return self._done.is_set()

    def here(self) -> bool:
        """The caller runs on this job's own thread."""
        return self._thread is threading.current_thread()

    def wait(self, timeout: Seconds | None = None) -> Ended | None:
        """Block until the job ends (a thread, or a task on another thread's loop); its outcome, or
        None when *timeout* passed first."""
        self._done.wait(timeout)
        return self._ended

    def cancel(self) -> None:
        """Ask the job to end: a thread's `Stop` is set, a task is cancelled on its own loop."""
        self.stop.set()
        task = self._task
        if task is not None and not task.done():
            task.get_loop().call_soon_threadsafe(task.cancel)

    def _end(self, ended: Ended) -> None:
        self._ended = ended
        self._done.set()

    def __repr__(self) -> str:
        return f"Job({self.name!r}, {self.kind}, {self._ended!r})"


class Report:
    """One job's line in a close report."""

    __slots__ = ("ended", "name")

    def __init__(self, name: str, ended: Ended) -> None:
        self.name, self.ended = name, ended

    def __repr__(self) -> str:
        return f"Report({self.name!r}, {self.ended!r})"


def _join(jobs: list[Job], within: Seconds | None) -> None:
    """Wait for the jobs, all of them *within* one shared span (None: as long as it takes); a
    thread never waits for itself."""
    end = None if within is None else time.monotonic() + within
    for job in jobs:
        if not job.here():
            job.wait(None if end is None else Seconds(max(0.0, end - time.monotonic())))


class Background:
    """The owner of one lifetime's threads and tasks. `on_end(job, ended)` hears every end."""

    def __init__(self, name: str, *, on_end: Callable[[Job, Ended], None] | None = None) -> None:
        self.name = name
        self._on_end = on_end
        self._lock = threading.Lock()
        self._jobs: dict[int, Job] = {}
        self._keyed: dict[object, Job] = {}
        self._closing = False
        self._report: tuple[Report, ...] | None = None

    # --- starting ----------------------------------------------------------------------------

    def thread[*A](self, name: str, fn: Callable[[Stop, *A], object], *args: *A) -> Job:
        """Run `fn(stop, *args)` on a daemon thread, in a copy of the caller's context."""
        job = Job(name, "thread")
        context = contextvars.copy_context()
        thread = threading.Thread(target=self._run_thread, args=(job, fn, args), name=f"{self.name}:{name}",
                                  daemon=True, context=context)
        job._thread = thread
        self._admit(job)
        thread.start()
        return job

    def task(self, name: str, coro: Coroutine[object, object, object]) -> Job:
        """Schedule *coro* on the running loop, in a copy of the caller's context. Strongly held
        until it ends (the loop alone holds a task weakly)."""
        job = Job(name, "task")
        try:
            loop = asyncio.get_running_loop()
            self._admit(job)
        except BaseException:
            coro.close()  # never left un-awaited
            raise
        task = loop.create_task(coro, name=f"{self.name}:{name}", context=contextvars.copy_context())
        job._task = task
        task.add_done_callback(lambda done: self._task_done(job, done))
        return job

    def call[T](self, key: object, fn: Callable[[], T], timeout: Seconds) -> T | TimedOut:
        """`fn()` on an owned thread, waited for at most *timeout* seconds. While an earlier call for
        *key* is still running (it timed out and is stuck), answers `TIMED_OUT` without starting
        another. An exception from *fn* is raised here."""
        with self._lock:
            stuck = self._keyed.get(key)
            if stuck is not None and not stuck.done():
                return TIMED_OUT
        result: list[tuple[T] | BaseException] = []

        def work(_stop: Stop) -> None:
            try:
                result.append((fn(),))
            except BaseException as error:  # handed to the caller below, raised on its thread
                result.append(error)

        job = self.thread(f"call:{key}", work)
        with self._lock:
            self._keyed[key] = job
        if job.wait(timeout) is None or not result:
            return TIMED_OUT
        found = result[0]
        if isinstance(found, BaseException):
            raise found
        return found[0]

    def jobs(self) -> tuple[Job, ...]:
        """The jobs still running."""
        with self._lock:
            return tuple(self._jobs.values())

    def _admit(self, job: Job) -> None:
        with self._lock:
            if self._closing:
                raise Closed(f"{self.name} is closed; {job.name!r} was not started")
            self._jobs[id(job)] = job

    # --- ending ------------------------------------------------------------------------------

    def _run_thread(self, job: Job, fn: Callable[..., object], args: tuple[object, ...]) -> None:
        try:
            ended: Ended = Returned(fn(job.stop, *args))
        except BaseException as error:  # a background thread's outermost frame: every end is heard
            ended = Raised(error)
        self._finish(job, ended)

    def _task_done(self, job: Job, task: asyncio.Task[object]) -> None:
        if task.cancelled():
            ended: Ended = Cancelled()
        elif (error := task.exception()) is not None:
            ended = Raised(error)
        else:
            ended = Returned(task.result())
        self._finish(job, ended)

    def _finish(self, job: Job, ended: Ended) -> None:
        with self._lock:
            self._jobs.pop(id(job), None)
        if isinstance(ended, Raised):
            logger.error("%s: background job %r failed", self.name, job.name, exc_info=ended.error)
        job._end(ended)
        if self._on_end is not None:
            try:
                self._on_end(job, ended)
            except Exception:  # a listener's own failure must not hide the job's end
                logger.exception("%s: on_end listener failed for %r", self.name, job.name)

    def close(self, timeout: Seconds | None = CLOSE_TIMEOUT) -> tuple[Report, ...]:
        """Refuse new jobs, stop and cancel every job, join them against one deadline (None: wait as
        long as it takes). Each job's `Ended` in start order; a second close returns the first report."""
        jobs = self._begin_close()
        if jobs is None:
            return self._report or ()
        _join(jobs, timeout)
        return self._settle(jobs, timeout)

    async def aclose(self, timeout: Seconds = CLOSE_TIMEOUT) -> tuple[Report, ...]:
        """`close` from the event loop: tasks are cancelled and awaited, threads joined off the loop."""
        jobs = self._begin_close()
        if jobs is None:
            return self._report or ()
        started = time.monotonic()
        tasks = [job._task for job in jobs if job._task is not None]
        if tasks:
            await asyncio.wait(tasks, timeout=timeout)
        threads = [job for job in jobs if job._thread is not None]
        if threads:
            await asyncio.to_thread(_join, threads, Seconds(max(0.0, timeout - (time.monotonic() - started))))
        return self._settle(jobs, timeout)

    def _begin_close(self) -> list[Job] | None:
        with self._lock:
            if self._closing:
                return None
            self._closing = True
            jobs = list(self._jobs.values())
        for job in jobs:
            job.cancel()
        return jobs

    def _settle(self, jobs: list[Job], timeout: Seconds | None) -> tuple[Report, ...]:
        waited = timeout or Seconds(0.0)
        report = tuple(Report(job.name, job.outcome() or StillRunning(waited)) for job in jobs)
        late = [line.name for line in report if isinstance(line.ended, StillRunning)]
        if late:
            logger.warning("%s: still running after %.1fs: %s", self.name, waited, ", ".join(late))
        self._report = report
        return report

    def __enter__(self) -> Background:
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()

    async def __aenter__(self) -> Background:
        return self

    async def __aexit__(self, *_exc: object) -> None:
        await self.aclose()
