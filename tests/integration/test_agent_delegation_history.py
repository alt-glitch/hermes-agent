"""Only the originating chat can read an interrupted delegation's retained child."""

import json
import sqlite3
import subprocess
import sys
from contextlib import closing
from pathlib import Path

from tests.integration.test_agent_delegation import delegate, provider

from hermes.agent import Session
from hermes.core.delegation import ChildInterrupted
from hermes.core.ids import stored_session_id
from hermes.core.proc import ProcessId
from hermes.store import open_state
from hermes.store.delegations import DelegationLedger

# Lose the owner just after the worker closes its own session, before the
# parent can save either a continuation or a terminal result.
_EXIT_BEFORE_PUBLICATION = """
import os, sys, time
from pathlib import Path
from hermes.agent import Session
from hermes.core.home import Home
from hermes.store.delegations import DelegationLedger
DelegationLedger.record_subagent = lambda *a, **kw: os._exit(19)
owner = Session.open(Home.at(Path(sys.argv[1])), environ=dict(os.environ), cwd=Path(sys.argv[2]))
print(owner.id, flush=True)
owner.run_turn("Please delegate.")
time.sleep(10)
"""


def test_worker_transcript_survives_an_exit_before_the_result_record(tmp_path: Path) -> None:
    queues = {"": [delegate(tasks=[{"goal": "Check the notes"}]), {"text": "On it."}],
              "Check the notes": [{"text": "Three lines in the file."}]}
    with provider(tmp_path, queues) as (home, environ, work, _log):
        proc = subprocess.run([sys.executable, "-c", _EXIT_BEFORE_PUBLICATION, str(home.path), str(work)],
                              capture_output=True, text=True, env=environ, timeout=30)
        assert proc.returncode == 19, proc.stderr
        owner = stored_session_id(proc.stdout.strip())
        with closing(open_state(home.path)) as store:
            ledger = DelegationLedger(store)
            (before,) = ledger.history(owner)
            (worker,) = before.children
            assert worker.goal == "Check the notes" and worker.session
            assert isinstance(worker.state, ChildInterrupted)
            assert "Three lines in the file." in (worker.state.summary or "")
            assert ledger.history(stored_session_id("unrelated")) == ()
            assert ledger.subagent(worker.subagent) is None
        with Session.resume(home, owner, environ=environ) as session:
            assert len(session.notices()) == 1
        with closing(open_state(home.path)) as store:
            ledger = DelegationLedger(store)
            (after,) = ledger.history(owner)
            assert after.children[0].session == worker.session
            assert ledger.subagent(worker.subagent) is None
            assert len(ledger.offer(owner)) == 1
            with closing(sqlite3.connect(home.path / "state.db")) as conn:
                (task,) = conn.execute("SELECT task_json FROM async_delegations").fetchone()
                (pid, ticks) = conn.execute("SELECT owner_pid, owner_started_at FROM async_delegations").fetchone()
                live = ProcessId.current()
                identity = live.to_json()
                wrong = json.loads(task)
                wrong["_children"][worker.session]["subagent"] = "unknown"
                duplicate = json.loads(task)
                duplicate["_children"]["other"] = duplicate["_children"][worker.session]
                excluded = {**json.loads(task), "task_indexes": [1]}
                for data, owner_pid, started in (
                    ("{}", pid, ticks),
                    ("invalid", pid, ticks),
                    (json.dumps(wrong), pid, ticks),
                    (json.dumps(duplicate), pid, ticks),
                    (json.dumps(excluded), pid, ticks),
                    (task, live.pid, ticks),
                    (json.dumps({**json.loads(task), "_owner": identity}), live.pid, live.start_ticks),
                ):
                    conn.execute("UPDATE async_delegations SET task_json=?, owner_pid=?, owner_started_at=?",
                                 (data, owner_pid, started))
                    conn.commit()
                    assert ledger.history(owner) == ()
                conn.execute("UPDATE async_delegations SET task_json=?, owner_pid=?, owner_started_at=?",
                             (task, pid, ticks))
                conn.commit()
                assert ledger.history(owner) == (after,)
                conn.execute("INSERT INTO async_delegations(delegation_id, origin_session_id, parent_session_id,"
                             "origin_session, dispatched_at, updated_at, owner_pid, owner_started_at, state, task_json)"
                             " SELECT 'deleg_conflicting', origin_session_id, parent_session_id, origin_session,"
                             " dispatched_at, updated_at, owner_pid, owner_started_at, state, task_json"
                             " FROM async_delegations")
                conn.commit()
                assert ledger.history(owner) == ()
                conn.execute("DELETE FROM async_delegations WHERE delegation_id='deleg_conflicting'")
                conn.commit()
                (raw,) = conn.execute("SELECT model_config FROM sessions WHERE id = ?", (worker.session,)).fetchone()
                for field in ("_delegate_from", "_subagent_id"):
                    changed = {**json.loads(raw), field: "other"}
                    conn.execute("UPDATE sessions SET model_config=? WHERE id=?", (json.dumps(changed), worker.session))
                    conn.commit()
                    assert ledger.history(owner) == ()
                conn.execute("UPDATE sessions SET model_config=?, parent_session_id='other' WHERE id=?",
                             (raw, worker.session))
                conn.commit()
                assert ledger.history(owner) == ()
