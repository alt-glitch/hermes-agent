"""AC14 through the real loop: a background delegation's result reaches the parent conversation
exactly once, with its first result, when two hosts claim at once, a child is stopped mid-run, and
a late second report arrives after the result was recorded.

A real parent `Session` dispatches two background units in one turn (one finishes, one is stopped
by the model); a second host opens the same conversation (`Session.resume`, its own connection to
`state.db`); claimer threads on both hosts then race `Session.deliver` over `Session.notices()` from a barrier.
Every notice any of them delivered (a turn ran on it) is counted.
"""
from __future__ import annotations

import threading
from pathlib import Path

from tests.integration.test_agent_delegation import delegate, provider, tool_results, wait_for

from hermes.agent import Session, SessionBusy, render
from hermes.store import open_state
from hermes.store.delegations import DelegationLedger

_CLAIMERS = 6


def test_each_result_reaches_the_parent_once_with_its_first_value(tmp_path: Path) -> None:
    stop = {**delegate(action="stop", subagent_id="$SUBAGENT"), "delay": 2}
    queues = {"": [delegate(tasks=[{"goal": "QUICK-GOAL: answer at once"}]),
                   delegate(tasks=[{"goal": "SLOW-GOAL: work until stopped"}]), stop, {"text": "Both dispatched."},
                   {"text": "Noted the first result."}, {"text": "Noted the second result."}],
              "QUICK-GOAL": [{"text": "Quick answer."}],
              "SLOW-GOAL": [{"text": "Slow partial so far",
                             "tool_calls": [{"name": "terminal", "arguments": {"command": "sleep 20"}}]}]}
    with provider(tmp_path, queues) as (home, environ, work, _log):
        recorded: list[str] = []
        both = threading.Event()

        def heard(event: object) -> None:
            recorded.append(getattr(event, "delegation_id", ""))
            if len(recorded) == 2:
                both.set()

        with Session.open(home, environ=environ, cwd=work) as first:
            first.on_completion(heard)
            first.run_turn("Dispatch two, stop the slow one.")
            quick, slow, _stopped = tool_results(first)
            wait_for(both)
            late = DelegationLedger(open_state(home.path)).complete(
                slow["delegation_id"], {"results": [], "error": "a late second report", "goals": []}, "completed")
            with Session.resume(home, first.id, environ=environ) as second:
                frames = _race([first, second])
                frames += [render(n) for n in first.notices() if first.deliver(n) is not None]
                after = first.notices() + second.notices()
    ids = [frame.splitlines()[0] for frame in frames]
    assert late is False and after == []
    assert sorted(ids) == sorted(f'<hermes-notice kind="delegation-complete" ref="{d}" intent="act">' for d in
                                 (quick["delegation_id"], slow["delegation_id"])), ids
    (slow_frame,) = [f for f in frames if slow["delegation_id"] in f.splitlines()[0]]
    assert "(status=interrupted" in slow_frame and "Partial output:\nSlow partial so far" in slow_frame


def _race(hosts: list[Session]) -> list[str]:
    barrier = threading.Barrier(_CLAIMERS)
    got: list[str] = []
    lock = threading.Lock()

    def claim(host: Session) -> None:
        barrier.wait()
        for _ in range(3):
            for notice in host.notices():
                try:
                    delivered = host.deliver(notice)
                except SessionBusy:   # the conversation's turn is another claimer's right now
                    continue
                if delivered is not None:
                    with lock:
                        got.append(render(notice))

    threads = [threading.Thread(target=claim, args=(hosts[i % len(hosts)],)) for i in range(_CLAIMERS)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    return got
