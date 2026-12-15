"""A cron run's row moves only along the ledger's arrows, so its completion is logged exactly once (harness 68).

Any sequence of the holder's and the scheduler's writes on one real `cron/executions.db` row (start, finish as
completed or failed, settle a lost run as unknown, abandon a claim, cancel): each write takes effect exactly when its
from-status allows it (`hermes.store.cron.TRANSITIONS`), a refused write changes nothing, and once the row is
terminal its outcome and finish time never change again. `main`: cron/executions.py `finish_execution` and the
reclaim fixes (6b0e0a33a9 "stale-run reclaim acts only on the snapshot it judged", f656543e03). The audit found
the start and finish status guards unproven (both mutants survived); dropping either guard turns this red.
"""

import tempfile
from datetime import UTC, datetime
from pathlib import Path

from hypothesis import given, settings
from hypothesis import strategies as st

from hermes.core.clock import Instant
from hermes.cron.ledger import Owner, Status
from hermes.store.cron import TERMINAL, Claimed, open_executions

T0 = Instant(datetime(2026, 3, 7, 12, 0, tzinfo=UTC).timestamp())
OWNER = Owner("p1", 4242, None)
# write -> (the statuses it moves from, the status it moves to)
WRITES = {
    "start": ({Status.CLAIMED}, Status.RUNNING),
    "complete": ({Status.RUNNING, Status.UNKNOWN}, Status.COMPLETED),
    "fail": ({Status.RUNNING, Status.UNKNOWN}, Status.FAILED),
    "settle": ({Status.RUNNING}, Status.UNKNOWN),
    "abandon": ({Status.CLAIMED}, Status.MISSED),
    "cancel": ({Status.CLAIMED, Status.RUNNING}, Status.CANCELLED),
}


@settings(max_examples=60, deadline=None)
@given(st.lists(st.sampled_from(sorted(WRITES)), min_size=1, max_size=8))
def test_each_write_lands_only_from_its_status_and_a_terminal_row_never_changes(writes: list[str]) -> None:
    with tempfile.TemporaryDirectory() as home:
        ledger = open_executions(Path(home))
        try:
            claimed = ledger.claim("job1", None, "direct", OWNER, T0, lambda _e, _n: False)
            assert isinstance(claimed, Claimed)
            row, status, ended = claimed.execution.id, Status.CLAIMED, None
            for step, write in enumerate(writes, start=1):
                now = Instant(T0.epoch + step)
                current = ledger.get(row)
                assert current is not None
                match write:
                    case "start":
                        done = ledger.start(row, now)
                    case "complete":
                        done = ledger.finish(row, Status.COMPLETED, None, None, now)
                    case "fail":
                        done = ledger.finish(row, Status.FAILED, "boom", None, now)
                    case "settle":
                        done = ledger.settle(current, "lost", now)
                    case _:
                        done = getattr(ledger, write)(current if write == "abandon" else row, "why", now)
                sources, target = WRITES[write]
                assert done == (status in sources), (write, status)
                if done:
                    status = target
                after = ledger.get(row)
                assert after is not None and after.status is status
                if status in TERMINAL and status is not Status.UNKNOWN:
                    if ended is None:
                        ended = (after.status, after.finished_at, after.error)
                    assert (after.status, after.finished_at, after.error) == ended   # logged once
        finally:
            ledger.close()
