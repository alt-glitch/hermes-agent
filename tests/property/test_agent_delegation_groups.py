"""AC14 per completion unit: with `delegation.independent_completions` on, a background call is one
unit per distinct `group` and one per ungrouped task, and each unit's result reaches the parent
exactly once, carrying exactly its own tasks: every task's result arrives in one message, never
two, never none, also when two hosts on the profile race to claim.

Through a real parent `Session` (real `state.db`, the scripted provider over HTTP): Hypothesis
draws each task's group (none, empty, or one of two names); the parent dispatches them in one call;
once every unit has reported ready, claimer threads on the parent and on a second host
(`Session.resume`, its own connection) race `deliver` over `notices()`. A blank group counts as none, as in
`main`.
"""
from __future__ import annotations

import json
import tempfile
import threading
import time
from pathlib import Path

from hypothesis import HealthCheck, example, given, settings
from hypothesis import strategies as st
from tests.integration.test_agent_delegation import delegate, provider, tool_results

from hermes.agent import CompletionReady, Session, SessionBusy, render

_CONFIG = "delegation:\n  independent_completions: true\n"
_CLAIMERS = 4


def _expected_units(groups: list[str | None]) -> int:
    named = {g for g in groups if g}
    return len(named) + sum(1 for g in groups if not g)


@settings(max_examples=12, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(groups=st.lists(st.sampled_from([None, "", "a", "b"]), min_size=1, max_size=4))
@example(groups=["a", None, "a", ""])
@example(groups=["", ""])
def test_each_unit_reaches_the_parent_exactly_once_with_its_own_tasks(groups: list[str | None]) -> None:
    tasks = [{"goal": f"TASK{i}-GOAL: report on item {i}", **({"group": g} if g is not None else {})}
             for i, g in enumerate(groups)]
    queues = {"": [delegate(tasks=tasks), {"text": "Dispatched."}, *[{"text": "Noted."}] * len(groups)],
              **{f"TASK{i}-GOAL": [{"text": f"result of task {i}"}] for i in range(len(groups))}}
    units = _expected_units(groups)
    with tempfile.TemporaryDirectory(prefix="ac14-groups-") as tmp, \
            provider(Path(tmp), queues, _CONFIG) as (home, environ, work, _log):
        ready: list[str] = []
        with Session.open(home, environ=environ, cwd=work) as first:
            first.on_completion(lambda event: ready.append(event.delegation_id)
                                if isinstance(event, CompletionReady) else None)
            first.run_turn("Dispatch them.")
            (payload,) = tool_results(first)
            deadline = time.monotonic() + 20
            while len(ready) < units and time.monotonic() < deadline:
                time.sleep(0.05)
            with Session.resume(home, first.id, environ=environ) as second:
                frames = _race([first, second])
                frames += [render(n) for n in first.notices() if first.deliver(n) is not None]
                assert first.notices() == [] and second.notices() == []
    unit_ids = [u["delegation_id"] for u in payload.get("units") or [{"delegation_id": payload["delegation_id"]}]]
    assert len(unit_ids) == units, json.dumps(payload)[:400]
    delivered = [f.splitlines()[0] for f in frames]
    assert sorted(delivered) == sorted(f'<hermes-notice kind="delegation-complete" ref="{u}" intent="act">'
                                       for u in unit_ids), delivered
    seen = [i for frame in frames for i in range(len(groups)) if f"TASK {i + 1}/{len(groups)}:" in frame]
    assert sorted(seen) == list(range(len(groups))), f"tasks delivered {seen} for groups {groups}"
    for i in range(len(groups)):
        assert sum(f"result of task {i}" in frame for frame in frames) == 1
    named = sorted(f"group '{g}'" for g in {g for g in groups if g})
    assert sorted(m for f in frames for m in [f.split(" — ")[1].split(" (")[0]] if m.startswith("group")) == named


def _race(hosts: list[Session]) -> list[str]:
    barrier = threading.Barrier(_CLAIMERS)
    got: list[str] = []
    lock = threading.Lock()

    def claim(host: Session) -> None:
        barrier.wait()
        for _ in range(2):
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
