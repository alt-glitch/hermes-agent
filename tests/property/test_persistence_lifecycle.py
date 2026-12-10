"""C16: threads that open, read, write and close one store never meet a closed or foreign-thread connection.

The store is one shared holder per file (writer connection, read pool, usage writer thread) behind any number of
handles; handles open and close on any thread, and the process's shutdown sweep can close the store under live
handles. Generated schedules run on real threads against one real file. After every schedule: no operation raised
anything but a typed store error, every append the store acknowledged reads back from a fresh handle, and once
every handle is closed the process holds no more descriptors on the store's files than one plain open and close
leaves (SQLite keeps the descriptor of a connection closed while another held a lock on the file, and reuses it).
"""

from __future__ import annotations

import os
import tempfile
import threading
import time
from pathlib import Path

import pytest
from hypothesis import HealthCheck, example, given, settings
from hypothesis import strategies as st

from persistence import PersistenceError, SessionId
from persistence.conversation.usage import UsageDelta
from persistence_assembly import close_stores_under, open_persistence, profile_scope
from tests.fixtures.storage_seed import seed_messages, seed_session

pytestmark = pytest.mark.platforms("linux")

_SID = SessionId("c16")
_OPS = ("append", "read", "list", "search", "usage", "reopen", "sweep")


def _open_fds_on(directory: Path) -> list[str]:
    found = []
    for fd in os.listdir("/proc/self/fd"):
        try:
            target = os.readlink(f"/proc/self/fd/{fd}")
        except OSError:
            continue
        if target.startswith(str(directory)) and "state.db" in target:
            found.append(target)
    return found


class _Worker:
    def __init__(self, home: Path, name: str, acked: list[str], errors: list[BaseException]) -> None:
        self.home, self.name, self.acked, self.errors = home, name, acked, errors
        self.db = open_persistence(profile_scope(home=home))
        self.count = 0

    def run(self, ops: list[str]) -> None:
        try:
            for op in ops:
                self.step(op)
        except PersistenceError:
            pass  # a typed refusal (contention, a store swept under the handle) is an answer, not a race
        except BaseException as exc:  # health: allow BLE001 -- any other error is the race this test exists to find
            self.errors.append(exc)
        finally:
            self.db.close()

    def step(self, op: str) -> None:
        if op == "append":
            self.count += 1
            text = f"{self.name}-{self.count}"
            seed_messages(self.db, _SID, {"role": "user", "content": text})
            self.acked.append(text)
        elif op == "read":
            self.db.messages.read_transcript(_SID)
        elif op == "list":
            self.db.sessions.get(_SID)
        elif op == "search":
            self.db.search.search_messages("worker")
        elif op == "usage":
            self.db.usage.queue_usage(_SID, UsageDelta(api_call_count=1))
        elif op == "reopen":
            self.db.close()
            self.db = open_persistence(profile_scope(home=self.home))
        elif op == "sweep":
            close_stores_under(self.home)


def _run_schedule(home: Path, schedules: list[list[str]]) -> None:
    seed = open_persistence(profile_scope(home=home), eager=True)
    seed_session(seed, _SID, "cli")
    seed.close()
    resting = len(_open_fds_on(home))
    acked: list[str] = []
    errors: list[BaseException] = []
    workers = [_Worker(home, f"worker{i}", acked, errors) for i in range(len(schedules))]
    threads = [threading.Thread(target=w.run, args=(ops,)) for w, ops in zip(workers, schedules, strict=True)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(60)
        assert not thread.is_alive(), "a worker hung"
    assert not errors, f"{type(errors[0]).__name__}: {errors[0]} under {schedules}"
    check = open_persistence(profile_scope(home=home), eager=True)
    try:
        stored = {row.content for row in check.messages.read_transcript(_SID)}
    finally:
        check.close()
    missing = [text for text in acked if text not in stored]
    assert not missing, f"acknowledged appends lost: {missing} under {schedules}"
    deadline = time.monotonic() + 5  # a store closed under in-flight work finishes its teardown on that thread
    while len(left := _open_fds_on(home)) > resting and time.monotonic() < deadline:
        time.sleep(0.05)
    assert len(left) <= resting, f"descriptors leaked after every handle closed: {left} under {schedules}"


# Found by this test on the original code too: a straggler's write or read on a store the sweep closed reopened the
# writer, and nobody owned that connection any more (a whole holder's descriptors leaked, about 1 run in 6).
_SWEEP_RACE = [["reopen", "append", "sweep", "reopen", "sweep", "read", "sweep"],
               ["reopen", "append", "sweep", "reopen", "sweep", "read", "sweep"],
               ["list", "sweep", "search", "usage", "list", "append", "search", "list"],
               ["read", "list", "reopen", "append", "usage", "usage", "read", "sweep"]]


@settings(max_examples=15, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(schedules=st.lists(st.lists(st.sampled_from(_OPS), min_size=2, max_size=8), min_size=2, max_size=4))
@example(schedules=_SWEEP_RACE)
def test_threads_opening_reading_writing_and_closing_one_store_never_race(schedules):
    # A race shows on some runs only: each schedule runs several times, each on a fresh store.
    for _ in range(6):
        with tempfile.TemporaryDirectory() as tmp:
            _run_schedule(Path(tmp), schedules)
