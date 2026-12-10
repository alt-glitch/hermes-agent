"""AC14: a delegated child's result reaches the parent exactly once: never lost, never twice, also
when several claimers race (two hosts on one profile, a sweep after a restart) and when a child
reports its end twice (a late result after a stop).

A state machine over the real ledger on a real `state.db`, with two independent connections (as two
processes have): children are dispatched and complete (sometimes twice), claimers on either
connection claim one completion or everything pending, sometimes from several threads at once. Every
delivered id is recorded; the invariant is checked after every step and at the end, after a final
sweep, every completed child has been delivered exactly once with its first result.
"""
from __future__ import annotations

import itertools
import tempfile
import threading
from pathlib import Path

from hypothesis import HealthCheck, settings
from hypothesis import strategies as st
from hypothesis.stateful import Bundle, RuleBasedStateMachine, invariant, rule

from hermes.store import open_state
from hermes.store.delegations import DelegationLedger


class Delivery(RuleBasedStateMachine):
    children = Bundle("children")

    def __init__(self) -> None:
        super().__init__()
        self.tmp = tempfile.TemporaryDirectory(prefix="ac14-")
        home = Path(self.tmp.name)
        self.ledgers = [DelegationLedger(open_state(home)), DelegationLedger(open_state(home))]
        self.ids = itertools.count()
        self.first_result: dict[str, dict] = {}
        self.delivered: list[tuple[str, dict]] = []
        self.lock = threading.Lock()

    @rule(target=children)
    def dispatch(self) -> str:
        child = f"d{next(self.ids)}"
        self.ledgers[0].dispatch(child, "parent-1", {"goal": child})
        return child

    @rule(child=children, which=st.integers(0, 1), status=st.sampled_from(["completed", "failed", "interrupted"]))
    def complete(self, child: str, which: int, status: str) -> None:
        result = {"status": status, "summary": f"{child} {status}"}
        if self.ledgers[which].complete(child, result):
            assert child not in self.first_result, "a second completion was recorded"
            self.first_result[child] = result

    @rule(child=children, which=st.integers(0, 1))
    def claim_one(self, child: str, which: int) -> None:
        if (got := self.ledgers[which].claim(child)) is not None:
            self._record([got])

    @rule(racers=st.integers(2, 4))
    def claim_racing(self, racers: int) -> None:
        threads = [threading.Thread(target=lambda i=i: self._record(self.ledgers[i % 2].claim_all("parent-1")))
                   for i in range(racers)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()

    def _record(self, completions: list) -> None:
        with self.lock:
            self.delivered += [(c.delegation_id, dict(c.result)) for c in completions]

    @invariant()
    def never_twice(self) -> None:
        ids = [i for i, _ in self.delivered]
        assert len(ids) == len(set(ids)), f"delivered twice: {ids}"
        for child, result in self.delivered:
            assert result == self.first_result[child], "a delivery carried a later result"

    def teardown(self) -> None:
        """Every completion arrives: a final sweep delivers what is left, each id exactly once."""
        self._record(self.ledgers[1].claim_all("parent-1"))
        self.never_twice()
        assert sorted(i for i, _ in self.delivered) == sorted(self.first_result), "a completion was lost"
        for ledger in self.ledgers:
            ledger.db.close()
        self.tmp.cleanup()


Delivery.TestCase.settings = settings(max_examples=60, stateful_step_count=25, deadline=None,
                                      suppress_health_check=[HealthCheck.too_slow])
test_each_completion_is_delivered_exactly_once = Delivery.TestCase
