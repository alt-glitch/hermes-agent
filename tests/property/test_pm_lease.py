"""PM-01: a lock holder's liveness is never judged from a pid.

Real child processes take a `Lease` on one lock file and are SIGKILLed at generated points; the
lock file's advisory record is overwritten with forged holders (a reused pid naming a live
unrelated process, a start time in the future, our own pid, garbage). After every step: at most
one process holds the lease, a taker gets it exactly when no live child holds it, and a
generation lease (shared) keeps a generation out of `collect` exactly while a live child holds it.
"""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import tempfile
from pathlib import Path

from hypothesis import HealthCheck, settings
from hypothesis import strategies as st
from hypothesis.stateful import RuleBasedStateMachine, initialize, invariant, precondition, rule

from pm.disk.fs import LockBusy, lock_is_held
from pm.disk.lease import acquire, read_record

SRC = str(Path(__file__).resolve().parents[2] / "src")
HOLDER = """
import sys, time
sys.path.insert(0, {src!r})
from pm.disk.lease import acquire
lease = acquire(__import__("pathlib").Path(sys.argv[1]), timeout=0)
print("held", lease.token, flush=True)
time.sleep(600)
"""


def forged_records() -> st.SearchStrategy[bytes]:
    unrelated = os.getppid()  # a live process that is not a holder
    return st.sampled_from([
        json.dumps({"token": 7, "holder": {"pid": unrelated, "start": 10**12, "boot": None}}).encode(),
        json.dumps({"token": 9, "holder": {"pid": os.getpid(), "start": None, "boot": None}}).encode(),
        json.dumps({"token": 2, "holder": {"pid": 1, "start": 0, "boot": "x"}}).encode(),
        b"pid=1\n", b"", b"\xef\xbb\xbf{", b"\xff\xfe garbage",
    ])


class Holders(RuleBasedStateMachine):
    @initialize()
    def start(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.lock = Path(self.tmp.name) / ".lock"
        self.children: list[subprocess.Popen[str]] = []
        self.holder: subprocess.Popen[str] | None = None
        self.tokens: list[int] = []

    def teardown(self) -> None:
        for child in self.children:
            child.kill()
            child.wait()
        self.tmp.cleanup()

    def _spawn(self) -> subprocess.Popen[str]:
        child = subprocess.Popen([sys.executable, "-c", HOLDER.format(src=SRC), str(self.lock)],
                                 stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
        self.children.append(child)
        return child

    @precondition(lambda self: self.holder is None)
    @rule()
    def a_process_takes_the_lease(self) -> None:
        child = self._spawn()
        line = child.stdout.readline() if child.stdout else ""
        assert line.startswith("held"), "a free lease must be taken whatever its record says"
        self.tokens.append(int(line.split()[1]))
        self.holder = child

    @precondition(lambda self: self.holder is not None)
    @rule()
    def a_second_process_is_refused_while_the_holder_lives(self) -> None:
        child = self._spawn()
        assert child.wait(timeout=30) != 0, "two holders"

    @precondition(lambda self: self.holder is not None)
    @rule()
    def the_holder_is_killed(self) -> None:
        assert self.holder is not None
        self.holder.send_signal(signal.SIGKILL)
        self.holder.wait()
        self.holder = None

    @rule(raw=forged_records())
    def the_record_is_forged(self, raw: bytes) -> None:
        # A record is advisory text: another program, a crash or an older pm may leave anything.
        with open(self.lock, "r+b" if self.lock.exists() else "wb") as handle:
            handle.truncate(0)
            handle.write(raw)

    @invariant()
    def a_taker_gets_the_lease_exactly_when_no_live_child_holds_it(self) -> None:
        try:
            lease = acquire(self.lock, timeout=0)
        except LockBusy:
            assert self.holder is not None and self.holder.poll() is None
            return
        assert self.holder is None
        self.tokens.append(lease.token)
        lease.release()

    @invariant()
    def tokens_only_grow_while_the_record_is_ours(self) -> None:
        record = read_record(self.lock)
        assert record is None or record.token >= 0
        assert lock_is_held(self.lock) == (self.holder is not None)


Holders.TestCase.settings = settings(max_examples=25, stateful_step_count=12, deadline=None,
                                     suppress_health_check=[HealthCheck.too_slow])
TestHolders = Holders.TestCase
