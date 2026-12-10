"""Replay KanbanOld's two counterexamples on the real baseline kanban store (770108ef16).

  BENCH_HOME=/home/dev/workspaces/_refs/tmp/formal/kanban_claim/home-$RANDOM \
    /home/dev/workspaces/_refs/b.sh <baseline venv>/bin/python formal/kanban_claim/replay_old.py

Real hermes_cli.kanban_db / kanban_db_dispatch functions on a fresh kanban.db under the scratch
HERMES_HOME. Nothing is patched. The dispatcher's crash path is the call it makes,
`_record_task_failure(..., failure_limit=<kanban.failure_limit>)`, with the configured limit 1
(gateway/kanban_watchers_dispatcher.py:78 reads it from config); reclaim is the operator's
`reclaim_task` with no worker pid to signal.
"""
import os
import sys
from pathlib import Path

home = Path(os.environ["HERMES_HOME"])
home.mkdir(parents=True, exist_ok=True)

from hermes_cli import kanban_db as kb  # noqa: E402
from hermes_cli import kanban_db_dispatch as dispatch  # noqa: E402
from hermes_cli.kanban_db_connect import connect, init_db  # noqa: E402

CONFIGURED_LIMIT = 1


def status(conn, task_id):
    row = conn.execute(
        "SELECT status, consecutive_failures FROM tasks WHERE id = ?", (task_id,)).fetchone()
    return f"{row['status']} (consecutive_failures={row['consecutive_failures']})"


def open_runs(conn, task_id):
    return conn.execute(
        "SELECT COUNT(*) FROM task_runs WHERE task_id = ? AND status = 'running'", (task_id,)).fetchone()[0]


def replay_breaker(conn) -> bool:
    print(f"BreakerHoldsUntilOperator (kanban.failure_limit = {CONFIGURED_LIMIT}, "
          f"DEFAULT_FAILURE_LIMIT = {dispatch.DEFAULT_FAILURE_LIMIT}):")
    card = kb.create_task(conn, title="flaky job", assignee="worker")
    print(f"  0. card {card}: {status(conn, card)}")
    kb.claim_task(conn, card, claimer="dispatcher-1")
    print(f"  1. claim_task: {status(conn, card)}, open runs {open_runs(conn, card)}")
    tripped = dispatch._record_task_failure(
        conn, card, "worker crashed", outcome="crashed", failure_limit=CONFIGURED_LIMIT,
        release_claim=True, end_run=True)
    print(f"  2. the run crashes; _record_task_failure(failure_limit={CONFIGURED_LIMIT}) tripped={tripped}: "
          f"{status(conn, card)}")
    other = kb.create_task(conn, title="unrelated card", assignee="worker")
    kb.claim_task(conn, other, claimer="dispatcher-1")
    kb.complete_task(conn, other, result="ok")
    after = conn.execute("SELECT status FROM tasks WHERE id = ?", (card,)).fetchone()["status"]
    print(f"  3. complete_task on an unrelated card runs recompute_ready(conn) (default limit): "
          f"{status(conn, card)}")
    return tripped and after != "blocked"


def replay_gate(conn) -> bool:
    print("ReadyOnlyWhenParentsDone:")
    child = kb.create_task(conn, title="child", assignee="worker")
    parent = kb.create_task(conn, title="parent", assignee="worker")
    print(f"  0. child {child}: {status(conn, child)}; parent {parent}: {status(conn, parent)}")
    claimed = kb.claim_task(conn, child, claimer="dispatcher-1")
    run_id = conn.execute("SELECT current_run_id FROM tasks WHERE id = ?", (child,)).fetchone()[0]
    print(f"  1. claim_task(child): {status(conn, child)}, run {run_id}, claimed={claimed is not None}")
    kb.link_tasks(conn, parent, child, expected_child_run_id=run_id)
    print(f"  2. the owning worker links parent -> child (expected_child_run_id={run_id}): "
          f"parents satisfied={kb._parents_satisfied(conn, child)}")
    kb.reclaim_task(conn, child, reason="replay")
    landed = conn.execute("SELECT status FROM tasks WHERE id = ?", (child,)).fetchone()["status"]
    print(f"  3. reclaim_task(child): {status(conn, child)} while parent is "
          f"{conn.execute('SELECT status FROM tasks WHERE id = ?', (parent,)).fetchone()['status']}")
    again = kb.claim_task(conn, child, claimer="dispatcher-1")
    print(f"     (the next claim_task returns {again} and demotes the child to "
          f"{conn.execute('SELECT status FROM tasks WHERE id = ?', (child,)).fetchone()['status']})")
    return landed == "ready" and not kb._parents_satisfied(conn, child)


if __name__ == "__main__":
    init_db()
    conn = connect()
    results = {"BreakerHoldsUntilOperator": replay_breaker(conn), "ReadyOnlyWhenParentsDone": replay_gate(conn)}
    for inv, hit in results.items():
        print(f"{'REPRODUCED' if hit else 'NOT REPRODUCED'}: {inv}")
    ok = all(results.values())
    print(("REPRODUCED: " if ok else "NOT REPRODUCED: ") + ", ".join(results) + " on the baseline kanban store")
    sys.exit(0 if ok else 1)
