"""Replay KanbanDispatchMain_* counterexamples on `main`'s real kanban code (770108ef16).

Run with `main`'s Python and a private HERMES_HOME (see README.md). Nothing is patched.
"""

import time

from hermes_cli import kanban_db as kb
from hermes_cli.kanban_db_connect import connect, init_db

init_db()
conn = connect()

print("ExpiredClaimNeverHonoured:")
task = kb.create_task(conn, title="expiry", body="b", assignee="a1")
claimed = kb.claim_task(conn, task, ttl_seconds=1, claimer="host:a1")
run = claimed.current_run_id
print(f"  1. claim_task(ttl_seconds=1): {claimed.status}, run {run}, expires {claimed.claim_expires}")
time.sleep(2.2)
now = int(time.time())
print(f"  2. now {now} >= claim_expires {kb.get_task(conn, task).claim_expires}: the claim has expired, no sweep ran")
print(f"  3. heartbeat_claim by the old holder: {kb.heartbeat_claim(conn, task, ttl_seconds=1, claimer='host:a1')}")
time.sleep(2.2)
done = kb.complete_task(conn, task, result="late", summary="late", expected_run_id=run)
print(f"  4. after it expired again, complete_task(expected_run_id={run}): {done} -> {kb.get_task(conn, task).status}")
if done:
    print("REPRODUCED: ExpiredClaimNeverHonoured")
