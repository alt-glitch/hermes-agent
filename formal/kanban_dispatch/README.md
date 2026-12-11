# kanban_dispatch: two dispatchers, three agents, claims that expire, dependencies

Bug classes: KB-4 / C17 (one owner per running card, `sqlite-persistence.md`), KB-1 (`cron-time-misc.md`), and
the operator's kanban invariants for the rewrite (2026-12-11). `kanban_claim/` (one card, the failure breaker,
KB-2) stays beside it; this model adds several actors, time and the graph.

## Invariants

- `OneOpenRunPerTask`: a task has at most one open run, and exactly one while it is `running`.
- `NeverRunTwice`: the board accepts at most one completion per task.
- `ExpiredClaimNeverHonoured`: no write carrying a claim (heartbeat, complete, block) is accepted at or after
  that claim's expiry.
- `NoCycle`: the dependency graph stays acyclic.
- `ReadyOnlyWhenParentsDone`: no task is `ready` while a parent is not done.
- `PromotionExact`: in every state, a task waiting on its parents (`todo`/`ready`) is `ready` exactly when all
  its parents are done: a parent finishing promotes exactly those children, in the same step.

## Harm

- Two open runs: two workers do the same task (double side effects, double model spend, conflicting results).
- An expired claim honoured: a worker the board already gave up on (its run may be reclaimed and the task handed
  to another worker at the next sweep) completes or keeps the task, so the work runs twice or a stale result wins.
- A cycle: every task on it waits forever; the board shows them as To do with no explanation.
- A missed or wrong promotion: a task waits after its parents finished (until something else recomputes), or
  runs before them.

## Actions ↔ code

| Action | `main` (770108ef16) | New (`hermes.store` kanban writes) |
|---|---|---|
| `Claim` | `kanban_db.claim_task` 2138 → `_claim_and_open_run` 2091 (CAS `ready -> running`, `claim_lock IS NULL`) | `BoardWriter.claim` (one CAS opening the run) |
| `ClaimRead`/`ClaimWrite` | broken variant only (a read-then-write claim) | — |
| `Heartbeat` | `heartbeat_claim` 2258 (checks `claim_lock` only) | `BoardWriter.heartbeat` (run open, lock, `now < claim_expires`) |
| `Extend` | `release_stale_claims` 2284 → `_extend_live_stale_claim` (after expiry, for a live local pid) | the dispatcher renews a live worker's claim *before* expiry |
| `Complete`/`Block` | `complete_task` 2607 (`current_run_id`), `block_task` 3092 | `BoardWriter.complete/block` with the claim |
| `Expire` | `release_stale_claims` (CAS on the expired lock, `_retry_status_for_run`) | `BoardWriter.expire` |
| `Crash` | a worker process dying (its run stays open until the sweep) | same |
| `Link`/`Unlink` | `link_tasks` 1498 + `_would_cycle` 1557; `unlink_tasks` 1575 | `BoardWriter.link/unlink` |
| `Recompute` | `recompute_ready` 2000, called after complete/unlink/unblock in its own transaction, by the dispatcher and by `kanban list` | none: landing is inside every write's transaction |

## Bounds

3 tasks, 3 agents, 2 dispatchers, TTL 2, clock 0..3, at most 3 claims. `CHECK_DEADLOCK FALSE` (done is an end).

## Results (`formal/run.sh kanban_dispatch`, 17 s; states of a failing run vary with TLC workers)

```
KanbanDispatchNew=pass (1085886 states)
KanbanDispatchMain_Expiry=fail:ExpiredClaimNeverHonoured (2630 states)
KanbanDispatchMain_Promotion=fail:PromotionExact (343 states)
KanbanDispatchBroken_Racy=fail:OneOpenRunPerTask (171 states)
KanbanDispatchBroken_NoCycleCheck=fail:NoCycle (360 states)
```

`Main_Expiry` is reproduced on the real code (`replay_old.py`, run with `main`'s Python and a private home:
`BENCH_HOME=... b.sh <main venv>/python formal/kanban_dispatch/replay_old.py`):

```
ExpiredClaimNeverHonoured:
  1. claim_task(ttl_seconds=1): running, run 1, expires 1796981267
  2. now 1796981269 >= claim_expires 1796981267: the claim has expired, no sweep ran
  3. heartbeat_claim by the old holder: True
  4. after it expired again, complete_task(expected_run_id=1): True -> done
REPRODUCED: ExpiredClaimNeverHonoured
```

`Main_Promotion` is model-only: `main`'s callers run `recompute_ready` right after their write, in a second
transaction, so the wrong state is a window another process can read (a dispatcher tick between the two), not a
lasting one; `kanban list` and every dispatcher tick also recompute. `Broken_*` are the deliberately broken designs
the property test's broken variants mirror.

## Design rule

One transaction per verb; every status change is a CAS on (task, source status) and, for a holder's write, on
(run id, lock, `now < claim_expires`); landing (`ready` iff every parent is done, else `todo`) and the promotion of
children happen inside the same transaction as the write that changed a parent; the cycle check runs inside the
link's transaction. The dispatcher renews a live worker's claim before it expires, so expiry only ever happens to
a dead or silent holder, and once it has, nothing that holder sends is accepted.

## Property test

`tests/property/test_services_kanban_dispatch.py`: a Hypothesis state machine with two dispatchers and three
agents on one real `kanban.db` (each its own connection), a fake clock and process table, checking the six
invariants after every step; broken variants mirroring `Broken_*` and `Main_*` fail it.
