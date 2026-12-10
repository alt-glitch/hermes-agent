# kanban_claim: card status, the failure breaker and the dispatcher claim

Bug classes: KB-2 and KB-1 (`cron-time-misc.md`), KB-4 / C17 at the row level (`sqlite-persistence.md`).

## Invariant

- `BreakerHoldsUntilOperator`: a card the failure breaker blocked stays blocked until an operator
  unblocks or reclaims it.
- `ReadyOnlyWhenParentsDone`: a card is never `ready` while one of its parents is not done.
- `AtMostOneOpenRun`: a card has at most one open run row, and exactly one while it is running.

## Harm

- `BreakerHoldsUntilOperator`: a user who set `kanban.failure_limit: 1` to stop a failing,
  expensive card after one failure gets it re-run as soon as any other card completes (up to
  `DEFAULT_FAILURE_LIMIT` = 2 runs): paid model time and side effects the user turned off.
- `ReadyOnlyWhenParentsDone`: the board shows the card as Ready (actionable) while it waits on an
  open parent; the next claim attempt silently demotes it to To do (`claim_rejected` event).
  Transient and self-healing, so low harm.
- `AtMostOneOpenRun`: two workers would run one card at once.

## Old code ↔ actions

| Action | Old code | What it does |
|---|---|---|
| `DispatcherClaims` | `hermes_cli/kanban_db.py:claim_task` 2138, `_claim_and_open_run` 2091 | parents re-checked in the txn (open parent: ready → todo), then CAS `ready → running` with `claim_lock IS NULL`, opens a run row |
| `WorkerLinksOpenParent` | `kanban_db.py:link_tasks` 1498 | the owning worker may link its running card (`expected_child_run_id`) to an open parent |
| `WorkerFails` | `hermes_cli/kanban_db_dispatch.py:_record_task_failure` 1341 | run closed, status from `_retry_status_for_run` (`kanban_db.py` 2203, parents ignored); trips to `blocked` at `failures >= failure_limit` (the dispatcher passes `kanban.failure_limit`, `gateway/kanban_watchers_dispatcher.py:78`) |
| `WorkerCompletes` | `kanban_db.py:complete_task` 2607 | done, run closed, then `recompute_ready(conn)` (2706) |
| `OperatorReclaims` | `kanban_db.py:reclaim_task` 2442 (and `release_stale_claims` 2284) | ends the run, lands on `_retry_status_for_run` = `ready`, clears the failure counter |
| `OtherCardCompletes` | `complete_task` on another card → `recompute_ready(conn)` 2000 | promotes todo/blocked with done parents; skips a blocked card only if `failures >= DEFAULT_FAILURE_LIMIT` |
| `DispatcherRecomputes` | `kanban_db_dispatch.py` 2032 | `recompute_ready(conn, failure_limit=<configured>)` |
| `ParentCompletes` | `complete_task(P)` | parent done, then `recompute_ready(conn)` with the default |
| `OperatorUnblocks` | `kanban_db.py:unblock_task` 3524 | lands through `_landing_status_after_parents` 3518, resets failures |

## Bounds

One card, one possible parent, `Limit = 1` (configured), `Default = 2`, `MaxFailures = 2`.
`CHECK_DEADLOCK FALSE`: `done` is a legitimate end. `formal/run.sh kanban_claim`:
`KanbanOld=fail:BreakerHoldsUntilOperator (15 states); KanbanOld_Gate=fail:ReadyOnlyWhenParentsDone (33 states); KanbanOld_Runs=pass (34 states); KanbanNew=pass (12 states)`.

## Left out

The dispatcher's worker-liveness side paths, where KB-4 / C17 would break if anywhere:
`detect_stale_running`, `reap_terminal_workers`, `_defer_reclaim_for_live_worker`,
`kanban_owner_recovery.py`, which judge a worker alive from pids, TTLs and heartbeats outside the
write transaction. The model has one run row per claim and shows the claim CAS and the modeled
run-ending paths keep `AtMostOneOpenRun` (old and new); it does not model worker processes, so a
second live worker process after a reclaim whose signal missed is not covered. Also left out:
review claims, archive, several dispatchers (the claim is one CAS, so a second dispatcher only
loses), KB-3 (time encodings; a property test), KB-5 (board pointer; a property test).

## Old design counterexample

TLC: `Invariant BreakerHoldsUntilOperator is violated` (3 steps), `Invariant
ReadyOnlyWhenParentsDone is violated` (3 steps); `AtMostOneOpenRun` holds. From
`chart-old/report.md` and `chart-old-gate/report.md`:

BreakerHoldsUntilOperator:
1. The dispatcher claims the ready card (`claim_task`): Running.
2. The run crashes; `_record_task_failure(failure_limit=1)` counts failure 1 and trips: Blocked.
3. Another card completes; its `recompute_ready(conn)` uses the default limit 2, sees 1 < 2 and
   promotes the tripped card: Ready, so the dispatcher runs it again.

ReadyOnlyWhenParentsDone:
1. The dispatcher claims the card: Running.
2. The owning worker links an open parent to it (`link_tasks(..., expected_child_run_id)`).
3. A reclaim ends the run and lands on `_retry_status_for_run` = `ready`: Ready while the parent
   is open.

## Replay on the real old code

```
BENCH_HOME=/home/dev/workspaces/_refs/tmp/formal/kanban_claim/home-$RANDOM \
  /home/dev/workspaces/_refs/b.sh $V/python formal/kanban_claim/replay_old.py
```

Real `create_task`, `claim_task`, `_record_task_failure`, `complete_task`, `link_tasks`,
`reclaim_task` on a fresh `kanban.db`; nothing patched. Output:

```
BreakerHoldsUntilOperator (kanban.failure_limit = 1, DEFAULT_FAILURE_LIMIT = 2):
  0. card t_cab8ace3: ready (consecutive_failures=0)
  1. claim_task: running (consecutive_failures=0), open runs 1
  2. the run crashes; _record_task_failure(failure_limit=1) tripped=True: blocked (consecutive_failures=1)
  3. complete_task on an unrelated card runs recompute_ready(conn) (default limit): ready (consecutive_failures=1)
ReadyOnlyWhenParentsDone:
  0. child t_fa5c2973: ready (consecutive_failures=0); parent t_0fc8ba7e: ready (consecutive_failures=0)
  1. claim_task(child): running (consecutive_failures=0), run 3, claimed=True
  2. the owning worker links parent -> child (expected_child_run_id=3): parents satisfied=False
  3. reclaim_task(child): ready (consecutive_failures=0) while parent is ready
     (the next claim_task returns None and demotes the child to todo)
REPRODUCED: BreakerHoldsUntilOperator
REPRODUCED: ReadyOnlyWhenParentsDone
```

Verdict: both reproduced on the real code (KB-1 is transient: the next claim demotes it).

## Design rule

One rule per decision, stored with the card: every non-terminal write lands through one
`landing_status()` (`ready` only when every parent is done, else `todo`), and the breaker stores
its trip with the effective limit on the card, so no caller's limit argument can release it; only
the operator's unblock or reclaim clears a trip. `KanbanNew.tla` encodes this as `Landing` in
`WorkerFails` and `OperatorReclaims`, and `Recompute` refusing any card with `tripped`. The run
stays one lease row opened by the claim CAS. ARCHITECTURE.md has no kanban section; it should add
these two rules plus "a run is a lease row with a fencing token, and every liveness decision and
terminal booking is one CAS on `(run_id, token)` inside the write transaction" (C17).

## New design chart

```mermaid
---
title: "One kanban card, its parent, and the failure breaker"
---
stateDiagram-v2
  s0: Ready
  s1: Running
  s2: Done
  s3: Running, waiting on a parent it linked
  s4: Blocked by the breaker
  s5: To do
  [*] --> s0
  s0 --> s1: the dispatcher claims it
  s1 --> s0: a reclaim ends the run
  s1 --> s2: the worker completes
  s1 --> s3: the worker links an open parent
  s1 --> s4: the run crashes or times out
  s3 --> s2: the worker completes
  s3 --> s5: a reclaim ends the run
  s3 --> s1: the parent completes
  s3 --> s4: the run crashes or times out
  s4 --> s0: the operator unblocks
  s5 --> s0: the parent completes
  s4 --> s5: the operator unblocks
```

The view hides no steps; recomputes that change nothing stay inside one state.

## Property test

KB-2: Hypothesis over a temp `kanban.db`: generate `failure_limit` in 1..5, failures, and every
`recompute_ready` caller (complete, unblock, link, the kanban tool, the dispatcher) interleaved;
assert a tripped card never leaves `blocked` without `unblock_task` or `reclaim_task`.
KB-1: RuleBasedStateMachine over create, link (incl. the owner's running link), claim, complete,
block, unblock, reclaim, `release_stale_claims`; after each step no `ready` card has an undone
parent. C17 / KB-4: same machine with K connections as dispatchers and a fake process table;
at most one `task_runs` row with status running per card.

## Coverage

Baseline 770108ef16: `hermes_cli/kanban_db.py:claim_task`, `_claim_and_open_run`, `link_tasks`,
`_retry_status_for_run`, `reclaim_task`, `release_stale_claims`, `complete_task`,
`recompute_ready`, `unblock_task`, `_landing_status_after_parents`;
`hermes_cli/kanban_db_dispatch.py:_record_task_failure`, `DEFAULT_FAILURE_LIMIT`;
`gateway/kanban_watchers_dispatcher.py` (failure_limit from config).

Regenerate (from this directory, `JAVA` and `TLA2TOOLS` as in `formal/run.sh`):

```
../run.sh kanban_claim
rm -rf chart chart-old chart-old-gate
statechart KanbanNew.tla --config KanbanNew.cfg --view view.mjs --out chart
statechart KanbanOld.tla --config KanbanOld.cfg --view view.mjs --out chart-old
statechart KanbanOld.tla --config KanbanOld_Gate.cfg --view view.mjs --out chart-old-gate
```
