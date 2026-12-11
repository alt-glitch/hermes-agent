"""GD-13 (one process per bot token) over `hermes.gateway._supervise.take_token`, with real child
processes on real files: each child tries to take the token's lock and, if it got it, holds it
until killed. Rules: start a contender, SIGKILL a holder or a contender, start another.

Invariants (`formal/gateway_delivery/TokenLockNew.tla`): at most one live process holds the token
(`OneHolderPerToken`); once every holder is dead, the next contender gets it
(`CrashedHolderReclaimed`).

Baseline counterexample (GD-13): `main`'s O_EXCL JSON lock let a second racer unlink the first's
still-empty file and both believed they held the token. Here the empty-file window does not exist:
the kernel lock is the only judge, so the schedule "A creates, B starts before A writes" is just
`start, start`, which the machine runs first in every example.
"""
from __future__ import annotations

import os
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from hypothesis import settings
from hypothesis import strategies as st
from hypothesis.stateful import RuleBasedStateMachine, initialize, invariant, rule

CHILD = """
import sys, time
from pathlib import Path
from hermes.core.secret import Secret
from hermes.gateway._supervise import take_token
from hermes.gateway.adapter import Fatal
try:
    lease = take_token(Path(sys.argv[1]), "telegram", Secret("123:token"))
except Fatal:
    print("refused", flush=True)
    sys.exit(0)
print("holding", flush=True)
time.sleep(600)
"""


class TokenLock(RuleBasedStateMachine):
    @initialize()
    def two_racers(self) -> None:
        self.dir = tempfile.TemporaryDirectory()
        self.procs: list[tuple[subprocess.Popen[str], str]] = []
        self.start()
        self.start()

    @rule()
    def start(self) -> None:
        proc = subprocess.Popen([sys.executable, "-c", CHILD, self.dir.name], stdout=subprocess.PIPE, text=True,
                                env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"})
        assert proc.stdout is not None
        verdict = proc.stdout.readline().strip()
        holders_alive = any(p.poll() is None and v == "holding" for p, v in self.procs)
        self.procs.append((proc, verdict))
        if not holders_alive:
            assert verdict == "holding", "a dead holder kept the token"

    @rule(index=st.integers(0, 50))
    def kill(self, index: int) -> None:
        alive = [p for p, _ in self.procs if p.poll() is None]
        if alive:
            victim = alive[index % len(alive)]
            victim.send_signal(signal.SIGKILL)
            victim.wait()

    @invariant()
    def one_holder(self) -> None:
        if hasattr(self, "procs"):
            assert sum(1 for p, v in self.procs if p.poll() is None and v == "holding") <= 1

    def teardown(self) -> None:
        for proc, _ in getattr(self, "procs", []):
            if proc.poll() is None:
                proc.kill()
                proc.wait()
        if hasattr(self, "dir"):
            time.sleep(0.01)
            self.dir.cleanup()


TestTokenLock = TokenLock.TestCase
TestTokenLock.settings = settings(max_examples=12, stateful_step_count=8, deadline=None)


def test_lock_files_are_never_unlinked(tmp_path: Path) -> None:
    """The lease file stays after its holder dies, so liveness is never judged from content."""
    proc = subprocess.Popen([sys.executable, "-c", CHILD, str(tmp_path)], stdout=subprocess.PIPE, text=True)
    assert proc.stdout is not None and proc.stdout.readline().strip() == "holding"
    proc.kill()
    proc.wait()
    assert list(tmp_path.glob("telegram-*.lock.lease"))
