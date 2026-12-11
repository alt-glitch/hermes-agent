"""PM-05: a restart obligation is never lost and is closed only by a recorded successor.

Real child processes stand in for gateways and for the updater (which holds the update lease and
is SIGKILLed at generated steps). Rules: the updater records an intent, a gateway accepts (its own
ledger write), the gateway exits, a successor is launched and recorded, the drain budget runs out,
the update is cancelled or crashes, a launch recovers. Invariant after every step: every gateway
that accepted is either discharged by a successor that started after it and was running when
recorded, or is still owed; an intent is voided only once no update holds the lease.
"""

from __future__ import annotations

import contextlib
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import pytest
from hypothesis import HealthCheck, settings
from hypothesis import strategies as st
from hypothesis.stateful import RuleBasedStateMachine, initialize, invariant, precondition, rule

from pm import ObligationLedger, ProcessId
from pm.disk.ledger import LedgerRefused, Phase

SRC = str(Path(__file__).resolve().parents[2] / "src")
UPDATER = """
import sys, time
sys.path.insert(0, {src!r})
from pathlib import Path
from pm.disk.lease import acquire
lease = acquire(Path(sys.argv[1]), timeout=0)
print("held", flush=True)
time.sleep(600)
"""
GATEWAYS = ("g1", "g2")


class Restarts(RuleBasedStateMachine):
    @initialize()
    def start(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.ledger = ObligationLedger(root / "restart-ledger.jsonl", root / "update.lock")
        self.updater: subprocess.Popen[str] | None = None
        self.gateways: dict[str, subprocess.Popen[bytes]] = {}
        self.incarnation: dict[str, ProcessId] = {}
        for name in GATEWAYS:
            self._launch(name)
        self.asked: set[tuple[str, ProcessId]] = set()

    def teardown(self) -> None:
        for child in [*self.gateways.values(), *([self.updater] if self.updater else [])]:
            child.kill()
            child.wait()
        self.tmp.cleanup()

    def _launch(self, name: str) -> None:
        time.sleep(0.02)  # start instants are kept in 1/100 s: a successor must start later
        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(600)"])
        self.gateways[name] = child
        found = ProcessId.read(child.pid)
        assert found is not None
        self.incarnation[name] = found

    @precondition(lambda self: self.updater is None)
    @rule()
    def an_update_starts(self) -> None:
        self.updater = subprocess.Popen([sys.executable, "-c", UPDATER.format(src=SRC), str(self.ledger.update_lock)],
                                        stdout=subprocess.PIPE, text=True)
        assert self.updater.stdout is not None and self.updater.stdout.readline().startswith("held")

    @precondition(lambda self: self.updater is not None)
    @rule(name=st.sampled_from(GATEWAYS))
    def the_update_records_intent(self, name: str) -> None:
        with contextlib.suppress(LedgerRefused):  # this incarnation may already have an entry
            self.ledger.intend(name, self.incarnation[name], {"argv": ["hermes", "gateway", "run"]})

    @rule(name=st.sampled_from(GATEWAYS))
    def the_gateway_accepts(self, name: str) -> None:
        key = (name, self.incarnation[name])
        entry = self.ledger.entries().get(key)
        try:
            self.ledger.accept(*key)
        except LedgerRefused:
            assert entry is None or entry.phase is not Phase.INTENT or self.updater is None
            return
        assert entry is not None and entry.phase is Phase.INTENT and self.updater is not None
        self.asked.add(key)

    @rule(name=st.sampled_from(GATEWAYS))
    def the_gateway_exits(self, name: str) -> None:
        self.gateways[name].kill()
        self.gateways[name].wait()

    @rule(name=st.sampled_from(GATEWAYS))
    def a_successor_is_launched_and_recorded(self, name: str) -> None:
        old = self.incarnation[name]
        if self.gateways[name].poll() is None:
            return
        self._launch(name)
        for key, entry in self.ledger.entries().items():
            if key[0] == name and entry.phase is Phase.ACCEPTED and key[1] == old:
                self.ledger.discharge(name, old, self.incarnation[name], "gen-2")

    @rule(name=st.sampled_from(GATEWAYS))
    def nothing_but_a_successor_closes_an_owed_entry(self, name: str) -> None:
        # the drain budget running out, a cancel, a rollback: none may close it
        for key, entry in self.ledger.entries().items():
            if key[0] == name and entry.phase is Phase.ACCEPTED:
                with pytest.raises(LedgerRefused):
                    self.ledger.void(*key)
                with pytest.raises(LedgerRefused):
                    self.ledger.discharge(*key, key[1], "gen-2")  # the same incarnation is no successor

    @precondition(lambda self: self.updater is not None)
    @rule()
    def the_updater_is_killed(self) -> None:
        assert self.updater is not None
        self.updater.kill()
        self.updater.wait()
        self.updater = None

    @rule()
    def a_launch_recovers(self) -> None:
        for key, entry in self.ledger.entries().items():
            if entry.phase is Phase.INTENT:
                if self.updater is None:
                    self.ledger.void(*key)
                else:
                    with pytest.raises(LedgerRefused):
                        self.ledger.void(*key)

    @invariant()
    def every_asked_gateway_is_owed_or_has_a_recorded_successor(self) -> None:
        if not hasattr(self, "ledger"):
            return
        entries = self.ledger.entries()
        for key in self.asked:
            entry = entries[key]
            assert entry.phase in (Phase.ACCEPTED, Phase.DONE), entry
            if entry.phase is Phase.DONE:
                assert entry.successor is not None and entry.successor.succeeds(key[1])


Restarts.TestCase.settings = settings(max_examples=20, stateful_step_count=15, deadline=None,
                                      suppress_health_check=[HealthCheck.too_slow])
TestRestarts = Restarts.TestCase


def test_an_owed_entry_outlives_the_update_and_every_timeout() -> None:
    """The PM-05 sequence: the update asks, the gateway accepts, the updater dies; neither a void
    nor a non-successor may close the entry, and the next launch still sees it owed."""
    machine = Restarts()
    machine.start()
    try:
        machine.an_update_starts()
        machine.the_update_records_intent("g1")
        machine.the_gateway_accepts("g1")
        machine.the_updater_is_killed()
        machine.nothing_but_a_successor_closes_an_owed_entry("g1")
        machine.a_launch_recovers()
        assert [o.service for o in machine.ledger.owed()] == ["g1"]
        machine.the_gateway_exits("g1")
        machine.a_successor_is_launched_and_recorded("g1")
        assert machine.ledger.owed() == []
        machine.every_asked_gateway_is_owed_or_has_a_recorded_successor()
    finally:
        machine.teardown()
