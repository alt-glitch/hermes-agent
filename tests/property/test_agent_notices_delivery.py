"""NT4: a notification that starts a turn is delivered exactly once across crashes and restarts.

A state machine over the real ledger (`DelegationLedger` on a real `state.db`) and the real delivery
protocol (`hermes.agent._delivery.deliver`): background results complete; delivery attempts run, and
some die at a random point (before the row is stored, after it is stored but before the ledger is
settled), leaving their hold behind as a dead process would. The conversation's rows are the list
`deliver` stores into (the same seam `Session.deliver` passes: store a row, look rows up).

Invariant at every step: no result is in the conversation twice. After a final drain by a live
host: every completed result is in it exactly once, and nothing is offered any more.

Broken variants shown failing (`_refs/tmp/notices/broken/nt4-lookup.txt`, `nt4-order.txt`): a
delivery that does not look for its row before running (a crash after storing doubles it), and the
old claim-then-run order (a crash before storing loses it).
"""
from __future__ import annotations

import contextlib
import json
import tempfile
import time
from pathlib import Path

from hypothesis import settings
from hypothesis import strategies as st
from hypothesis.stateful import RuleBasedStateMachine, invariant, rule

from hermes.agent import Kind, Notice, parse, render
from hermes.agent._delivery import Claimant, deliver, stored
from hermes.core import proc
from hermes.store import open_state
from hermes.store.delegations import DelegationLedger

_ORIGIN = "parent-session"


class Crash(BaseException):
    """The delivering process died here: none of the attempt's own code runs after it."""


def _dead() -> Claimant:
    """A hold left by a process that no longer exists."""
    here = proc.ProcessId.current().to_json()
    gone = {**here, "pid": 4_194_000, "start_ticks": 1}
    return Claimant(json.dumps({"process": gone, "at": time.time(), "attempt": "dead"}))


class Delivery(RuleBasedStateMachine):
    def __init__(self) -> None:
        super().__init__()
        self.tmp = tempfile.TemporaryDirectory(prefix="nt4-")
        self.ledger = DelegationLedger(open_state(Path(self.tmp.name)))
        self.rows: list[tuple[str, str]] = []
        self.done: list[str] = []

    def teardown(self) -> None:
        self.tmp.cleanup()

    def _notice(self) -> Notice | None:
        offered = self.ledger.offer(_ORIGIN)
        return Notice(Kind.DELEGATION, json.dumps(offered[0].result), ref=offered[0].delegation_id) if offered else None

    def _run(self, crash: str | None):
        def run(notice: Notice) -> str:
            if crash == "before_store":
                raise Crash
            self.rows.append(("user", render(notice)))
            if crash == "after_store":
                raise Crash
            return "answered"
        return run

    @rule(n=st.integers(0, 3))
    def complete(self, n: int) -> None:
        delegation_id = f"deleg_{len(self.done):04d}{n}"
        self.ledger.dispatch(delegation_id, _ORIGIN, {"goals": ["g"]})
        self.ledger.complete(delegation_id, {"results": [{"summary": f"result {delegation_id}"}]})
        self.done.append(delegation_id)

    @rule(crash=st.sampled_from([None, "before_store", "after_store"]))
    def attempt(self, crash: str | None) -> None:
        notice = self._notice()
        if notice is None:
            return
        claimant = _dead() if crash else Claimant.here()
        with contextlib.suppress(Crash):
            deliver(self.ledger, notice, claimant, in_transcript=lambda n: stored(n, self.rows), run=self._run(crash))

    @invariant()
    def never_twice(self) -> None:
        refs = [n.ref for _role, text in self.rows if (n := parse(text)) is not None]
        assert len(refs) == len(set(refs)), refs

    def check_drained(self) -> None:
        for _ in range(len(self.done) + 1):
            notice = self._notice()
            if notice is None:
                break
            deliver(self.ledger, notice, Claimant.here(), in_transcript=lambda n: stored(n, self.rows),
                    run=self._run(None))
        refs = sorted(n.ref for _role, text in self.rows if (n := parse(text)) is not None)
        assert refs == sorted(self.done) and self.ledger.offer(_ORIGIN) == []


class DrainedDelivery(Delivery):
    @rule()
    def drain(self) -> None:
        self.check_drained()


DrainedDelivery.TestCase.settings = settings(max_examples=60, stateful_step_count=25, deadline=None)
TestExactlyOnce = DrainedDelivery.TestCase
