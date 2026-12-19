"""A background result nobody took in time is not replayed as a turn (`main`: persistence/sqlite/authority/
coordination.py `_replay_pending`, DELEGATION_REPLAY_MAX_AGE_SECONDS = 48 h, "instead of replaying a turn nobody is
waiting on"; release_delivery and the orphan sweep drop a result claimed DELEGATION_MAX_DELIVERY_ATTEMPTS = 8
times). A real parent dispatches real background children; the results are recorded and left undelivered (a
host that died before delivering them), then aged in `state.db` as days passing would. The conversation opened again
runs the fresh one and drops the others: `delivery_state` ends `dropped`, `main`'s terminal value, and the result is
still in the ledger.
"""

import os
import threading
import time
from contextlib import closing
from pathlib import Path

import pytest
from tests.integration.test_agent_delegation import delegate, provider, tool_results, wait_for

from hermes.agent import Session, SessionBusy
from hermes.store import open_state
from hermes.store.delegations import MAX_DELIVERY_ATTEMPTS

HOUR = 3600.0


def test_old_or_spent_results_are_dropped_and_a_fresh_one_still_runs(tmp_path: Path) -> None:
    goals = ("FRESH-GOAL", "OLD-GOAL", "DISPATCHED-LONG-AGO-GOAL", "SPENT-GOAL")
    queues = {"": [*(delegate(tasks=[{"goal": f"{g}: answer"}]) for g in goals), {"text": "All dispatched."},
                   {"text": "Noted."}],
              **{g: [{"text": f"{g} answered."}] for g in goals}}
    with provider(tmp_path, queues) as (home, environ, work, _log):
        recorded: list[str] = []
        all_four = threading.Event()

        def heard(event: object) -> None:
            recorded.append(getattr(event, "delegation_id", ""))
            if len(recorded) == len(goals):
                all_four.set()

        with Session.open(home, environ=environ, cwd=work) as parent:
            parent.on_completion(heard)   # heard, never delivered: the host died before it could
            parent.run_turn("Dispatch four.")
            ids = dict(zip(goals, (r["delegation_id"] for r in tool_results(parent)), strict=True))
            wait_for(all_four)
            sid = parent.id
        now = time.time()
        with closing(open_state(home.path)) as db:
            db.write(lambda conn: conn.executemany(
                "UPDATE async_delegations SET completed_at = ?, dispatched_at = ?, delivery_attempts = ?"
                " WHERE delegation_id = ?",
                [(now - 47 * HOUR, now - 47 * HOUR, 7, ids["FRESH-GOAL"]),          # inside both limits
                 (now - 49 * HOUR, now - 49 * HOUR, 0, ids["OLD-GOAL"]),
                 (None, now - 49 * HOUR, 0, ids["DISPATCHED-LONG-AGO-GOAL"]),       # no completion time: dispatch
                 (now - HOUR, now - HOUR, 8, ids["SPENT-GOAL"])]))
        with Session.resume(home, sid, environ=environ, cwd=work) as again:
            assert again.results_waiting
            (offered,) = again.notices()
            assert again.deliver(offered) is not None
            assert again.notices() == [] and not again.results_waiting
        with closing(open_state(home.path)) as db:
            states = dict(db.read(lambda conn: conn.execute(
                "SELECT delegation_id, delivery_state FROM async_delegations WHERE result_json IS NOT NULL")))
    assert states == {ids["FRESH-GOAL"]: "delivered", ids["OLD-GOAL"]: "dropped",
                      ids["DISPATCHED-LONG-AGO-GOAL"]: "dropped", ids["SPENT-GOAL"]: "dropped"}


def test_a_delivery_put_off_by_a_busy_conversation_spends_no_claim(tmp_path: Path) -> None:
    """`main`'s defer_delivery: a result whose delivery found the conversation busy (its turn never began) is pending
    again with its claim given back, however often that happens; only failed deliveries count toward the eight."""
    gate = tmp_path / "gate"
    os.mkfifo(gate)
    queues = {"": [delegate(tasks=[{"goal": "QUICK-GOAL: answer"}]), {"text": "Dispatched."},
                   {"tool_calls": [{"name": "terminal", "arguments": {"command": f"cat {gate}"}}]},
                   {"text": "Busy turn done."}, {"text": "Noted."}],
              "QUICK-GOAL": [{"text": "Quick answer."}]}
    with provider(tmp_path, queues) as (home, environ, work, _log):
        ready = threading.Event()
        with Session.open(home, environ=environ, cwd=work) as parent:
            parent.on_completion(lambda _event: ready.set())
            parent.run_turn("Dispatch one.")
            wait_for(ready)
            (offered,) = parent.notices()
            busy = threading.Thread(target=parent.run_turn, args=("Wait on the gate.",), daemon=True)
            busy.start()
            with gate.open("w"):   # returns once the busy turn runs its command
                for _ in range(MAX_DELIVERY_ATTEMPTS + 2):
                    with pytest.raises(SessionBusy):
                        parent.deliver(offered)
            busy.join(60)
            assert parent.deliver(offered) is not None
        with closing(open_state(home.path)) as db:
            ((state, attempts),) = db.read(lambda conn: conn.execute(
                "SELECT delivery_state, delivery_attempts FROM async_delegations").fetchall())
    assert (state, attempts) == ("delivered", 1)
