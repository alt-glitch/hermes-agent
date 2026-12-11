"""Owned background work (`hermes.core.owner`): OWNED-BACKGROUND from the operator's structure findings.

- every job's end is heard once, as a typed value, and a failing job never takes its siblings down;
- a job runs in a copy of the caller's context (the bound home goes with it; a bare thread starts empty);
- close refuses new work (a coroutine handed in is closed, never left un-awaited), stops and cancels
  every job, and a job that ignores the stop is reported still running after the one deadline;
- a bounded blocking call that hangs leaves at most one thread per key, however often it is retried.

Broken variants shown to fail (`_refs/tmp/core5/broken/background-*.txt`): no context copy, a close that
forgets the threads' stop, `call` without the per-key guard.
"""

import asyncio
import contextvars
import threading
import time
import warnings

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from hermes.core.owner import (
    TIMED_OUT,
    Background,
    Cancelled,
    Closed,
    Raised,
    Returned,
    StillRunning,
    Stop,
)
from hermes.core.units import Seconds

TAG: contextvars.ContextVar[str] = contextvars.ContextVar("test_background_tag", default="unset")

plans = st.lists(st.sampled_from(["return", "raise", "wait_stop"]), min_size=1, max_size=8)


class Boom(Exception):
    pass


def _work(plan: str):
    def run(stop: Stop) -> str:
        match plan:
            case "return":
                return TAG.get()
            case "raise":
                raise Boom(TAG.get())
            case _:
                stop.wait()
                return "stopped"
    return run


@settings(max_examples=40, deadline=None)
@given(plans)
def test_every_thread_s_end_is_heard_once_and_a_failure_spares_its_siblings(plan: list[str]) -> None:
    heard: list[tuple[str, str]] = []
    owner = Background("t", on_end=lambda job, ended: heard.append((job.name, type(ended).__name__)))
    token = TAG.set("mine")
    try:
        jobs = [owner.thread(f"j{i}", _work(p)) for i, p in enumerate(plan)]
    finally:
        TAG.reset(token)
    for job, p in zip(jobs, plan, strict=True):
        if p != "wait_stop":
            ended = job.wait(Seconds(30))
            assert isinstance(ended, Returned if p == "return" else Raised)
            assert (ended.value if isinstance(ended, Returned) else str(ended.error)) == "mine"  # context carried
    report = owner.close(Seconds(30))
    assert [line.name for line in report] == [f"j{i}" for i, p in enumerate(plan) if p == "wait_stop"]
    assert all(isinstance(line.ended, Returned) for line in report)  # the stop was heard
    assert sorted(heard) == sorted((f"j{i}", {"return": "Returned", "raise": "Raised", "wait_stop": "Returned"}[p])
                                   for i, p in enumerate(plan))
    assert owner.jobs() == ()


def test_a_closed_owner_starts_nothing_and_closes_the_coroutine_it_was_handed() -> None:
    owner = Background("t")
    assert owner.close() == ()

    async def never() -> None:
        raise AssertionError("must not run")

    with pytest.raises(Closed):
        owner.thread("late", lambda stop: None)

    async def main() -> None:
        coro = never()
        with pytest.raises(Closed):
            owner.task("late", coro)
        assert coro.cr_frame is None  # closed: no "coroutine was never awaited" at collection

    with warnings.catch_warnings():
        warnings.simplefilter("error", RuntimeWarning)
        asyncio.run(main())


def test_a_thread_that_ignores_its_stop_is_reported_after_one_deadline() -> None:
    release = threading.Event()
    owner = Background("t")
    owner.thread("stuck", lambda stop: release.wait())
    owner.thread("polite", lambda stop: stop.wait())
    started = time.monotonic()
    report = owner.close(Seconds(0.5))
    took = time.monotonic() - started
    release.set()
    assert {line.name: type(line.ended) for line in report} == {"stuck": StillRunning, "polite": Returned}
    assert took < 5  # one deadline for all, not one per job
    assert owner.close() is report  # a second close answers the first report


def test_tasks_carry_the_context_and_are_cancelled_at_close() -> None:
    async def main() -> None:
        owner = Background("t")
        started = asyncio.Event()

        async def forever() -> None:
            started.set()
            await asyncio.Event().wait()

        async def tagged() -> str:
            return TAG.get()

        TAG.set("loop")
        quick = owner.task("quick", tagged())
        long = owner.task("forever", forever())
        await started.wait()
        await asyncio.to_thread(quick.wait, Seconds(30))
        done = quick.outcome()
        assert isinstance(done, Returned) and done.value == "loop"
        report = await owner.aclose(Seconds(5))
        assert [(line.name, type(line.ended)) for line in report] == [("forever", Cancelled)]
        assert isinstance(long.outcome(), Cancelled)

    asyncio.run(main())


def test_a_failing_task_is_heard_and_logged_once(caplog: pytest.LogCaptureFixture) -> None:
    async def main() -> None:
        heard = []
        owner = Background("t", on_end=lambda job, ended: heard.append(ended))

        async def fail() -> None:
            raise Boom("task")

        job = owner.task("fail", fail())
        await asyncio.to_thread(job.wait, Seconds(30))
        assert len(heard) == 1 and isinstance(heard[0], Raised) and str(heard[0].error) == "task"
        await owner.aclose()

    asyncio.run(main())
    assert [r.getMessage() for r in caplog.records if r.name == "hermes.core.owner"] == [
        "t: background job 'fail' failed"]


@settings(max_examples=10, deadline=None)
@given(st.integers(2, 12))
def test_a_hung_call_leaves_one_thread_per_key_however_often_it_is_retried(retries: int) -> None:
    """The leak `agent/prompt/context_files.py` had: one daemon thread per timed-out read."""
    release = threading.Event()
    owner = Background("t")
    calls = []

    def hang() -> str:
        calls.append(1)
        release.wait()
        return "late"

    answers = [owner.call("/net/AGENTS.md", hang, Seconds(0.05)) for _ in range(retries)]
    assert answers == [TIMED_OUT] * retries
    assert len(calls) == 1 and len(owner.jobs()) == 1
    assert owner.call("/other", lambda: "fine", Seconds(30)) == "fine"
    with pytest.raises(Boom):
        owner.call("/broken", lambda: (_ for _ in ()).throw(Boom("x")), Seconds(30))
    release.set()
    owner.jobs()[0].wait(Seconds(30)) if owner.jobs() else None
    assert owner.call("/net/AGENTS.md", lambda: "again", Seconds(30)) == "again"  # the stuck one ended: a new call runs
    owner.close(Seconds(5))
