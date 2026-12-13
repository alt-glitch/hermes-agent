"""Shared metrics: the consent window and the sender, against the real store (two handles on one file
stand for two processes) and a local stand-in for the ingest service (`tests/e2e/metrics_capture.py`;
no real network). Each test replays a bug `main` fixed:

- 67d152bc7e: one glitched-forward clock sample while consented must not stretch the window over the
  refused days that follow (the observation advances 30 days at most).
- 5e380d95ba: a rolled-back clock must not open a window beneath a package already stored (the data mark).
- d0a7144ba1: only 400 and 413 are final; 429 waits for Retry-After; anything else is retried.
- 60addb16e2: a claim whose lease another process took over can neither post nor settle the package.
- 806acb68ec: recording a turn's rows never waits on the store, even while another process holds it.
"""

import sqlite3
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st
from tests.e2e import metrics_capture

from hermes.core import metrics as m
from hermes.store.metrics import CLAIM_LEASE, FAILURE_BACKOFF, MAX_ATTEMPTS, Claim, Metrics, MetricsStore, Sender

RESOURCE = m.resource("1.0.0", "linux", "x86_64", "git")
T0 = datetime(2026, 1, 1, 10, tzinfo=UTC)
GLITCH = datetime(2099, 6, 1, tzinfo=UTC)
ROW = m.TaskStarted("one_shot", "cli")


def _send_all(store: MetricsStore, now: datetime) -> list[dict]:
    capture = metrics_capture.serve()
    try:
        Sender(store, capture.url, lambda: True, now=lambda: now).run()
    finally:
        capture.close()
    return capture.packages


def test_a_forward_clock_glitch_never_releases_the_refused_days_after_it(tmp_path: Path) -> None:
    store = MetricsStore(tmp_path)
    store.reconcile(True, T0)            # opted in
    store.reconcile(True, GLITCH)        # one sample reads 2099 while consented
    store.reconcile(False, GLITCH)       # the opt-out is observed while the clock still reads 2099
    for day in (40, 41, 42):             # collect-only days: counted, sending refused
        store.record(ROW, RESOURCE, T0 + timedelta(days=day))
    later = T0 + timedelta(days=43)
    store.reconcile(False, later)
    store.package_due(later)
    yes_again = T0 + timedelta(days=44)
    store.reconcile(True, yes_again)     # says yes again, honest clock
    assert _send_all(store, yes_again) == []
    assert {state for _id, state, _n in store.sends()} == {None}


def test_a_rolled_back_clock_never_opens_a_window_beneath_a_stored_package(tmp_path: Path) -> None:
    store = MetricsStore(tmp_path)
    store.reconcile(True, T0)
    store.reconcile(False, T0 + timedelta(hours=1))         # said no
    counted = datetime(2026, 3, 10, 12, tzinfo=UTC)          # collect-only, weeks later
    store.record(ROW, RESOURCE, counted)
    packaged = counted + timedelta(days=1)
    store.reconcile(False, packaged)                         # the observation catches up 30 days at most
    store.package_due(packaged)                              # the refused day is a package on disk
    store.reconcile(True, datetime(2026, 2, 15, tzinfo=UTC))  # the clock is rolled back; says yes
    honest = counted + timedelta(days=2)
    store.reconcile(True, honest)
    assert _send_all(store, honest) == []


STATUSES = st.sampled_from([202, 400, 413, 429, 401, 403, 404, 408, 500, 502, 503])


@settings(max_examples=30, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(status=STATUSES)
def test_only_400_and_413_are_final(tmp_path_factory: pytest.TempPathFactory, status: int) -> None:
    store = MetricsStore(tmp_path_factory.mktemp("home"))
    store.reconcile(True, T0)
    store.record(ROW, RESOURCE, T0 + timedelta(days=1))
    now = T0 + timedelta(days=3)
    store.reconcile(True, now)
    store.package_due(now)
    capture = metrics_capture.serve()
    capture.statuses.extend([status] * MAX_ATTEMPTS)
    try:
        Sender(store, capture.url, lambda: True, now=lambda: now).run()
        first = len(capture.packages)
        capture.statuses.clear()                                               # the service recovers
        [(_id, state, attempts)] = store.sends()
        much_later = now + timedelta(days=2)
        Sender(store, capture.url, lambda: True, now=lambda: much_later).run()
        second = len(capture.packages) - first
    finally:
        capture.close()
    final = store.sends()[0][1]
    if status == 202:
        assert (first, state, second, final) == (1, "sent", 0, "sent")
    elif status in (400, 413):
        assert (first, state, second, final) == (1, "rejected", 0, "rejected")
    elif status == 429:
        assert (first, state, second, final) == (1, "pending", 1, "sent")
    else:
        assert (first, state, second, final) == (MAX_ATTEMPTS, "pending", 1, "sent")
    assert attempts == 1


def test_a_retry_waits_out_its_backoff(tmp_path: Path) -> None:
    store = MetricsStore(tmp_path)
    store.reconcile(True, T0)
    store.record(ROW, RESOURCE, T0 + timedelta(days=1))
    now = T0 + timedelta(days=3)
    store.reconcile(True, now)
    store.package_due(now)
    capture = metrics_capture.serve()
    capture.statuses.extend([503] * MAX_ATTEMPTS)
    try:
        Sender(store, capture.url, lambda: True, now=lambda: now).run()
        soon = now + timedelta(seconds=FAILURE_BACKOFF - 60)
        Sender(store, capture.url, lambda: True, now=lambda: soon).run()
        assert len(capture.packages) == MAX_ATTEMPTS
    finally:
        capture.close()


def test_a_claim_taken_over_can_neither_post_nor_settle(tmp_path: Path) -> None:
    first, second = MetricsStore(tmp_path), MetricsStore(tmp_path)   # two processes
    first.reconcile(True, T0)
    first.record(ROW, RESOURCE, T0 + timedelta(days=1))
    now = T0 + timedelta(days=3)
    first.reconcile(True, now)
    first.package_due(now)
    stalled = first.claim(now, set())
    assert isinstance(stalled, Claim)
    resumed = now + CLAIM_LEASE + timedelta(seconds=1)          # the first process slept past its lease
    taken = second.claim(resumed, set())
    assert isinstance(taken, Claim) and taken.package_id == stalled.package_id
    assert not first.renew(stalled, resumed)                     # it may not post any more
    first.settle(stalled, send_state="rejected", last_error="HTTP 400")   # nor settle what it no longer holds
    assert second.renew(taken, resumed)
    second.settle(taken, send_state="sent", sent_at="x", last_error=None)
    assert [(state, attempts) for _id, state, attempts in second.sends()] == [("sent", 2)]


def test_recording_never_waits_on_the_store(tmp_path: Path) -> None:
    """Another process holds the store's write lock for the whole turn: the turn's rows and its flush
    return at once, and every row is counted once the lock is released."""
    (tmp_path / "config.yaml").write_text("telemetry:\n  shared_metrics:\n    enabled: true\n    send: false\n")
    MetricsStore(tmp_path)
    holder = sqlite3.connect(MetricsStore(tmp_path).path, isolation_level=None)
    holder.execute("BEGIN EXCLUSIVE")
    recorder = Metrics(tmp_path, RESOURCE, now=lambda: T0)
    try:
        started = time.monotonic()
        recorder.activate()
        for _ in range(20):
            recorder.record(m.ToolCallCount("not_required", "success", "file"))
        recorder.record(ROW)            # a milestone latch row too
        recorder.flush()
        elapsed = time.monotonic() - started
    finally:
        holder.rollback()
        holder.close()
    recorder.close()
    assert elapsed < 0.2, elapsed     # one write under the held lock alone takes the 250 ms busy timeout
    counted = {name: value for _d, name, _dims, value, _p in MetricsStore(tmp_path).counters()}
    assert counted["hermes.tool_call.count"] == 20 and counted["hermes.task_run.started"] == 1
