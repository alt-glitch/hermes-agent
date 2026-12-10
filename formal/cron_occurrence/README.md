# cron_occurrence: each scheduled occurrence starts at most one run

Bug classes: CRON-5 (double fire), CRON-8 (claim reclaimed from a live owner), with the PID-1 liveness
rule as the reclaim guard. CRON-7 (manual run) and CRON-9 (repeat slot) are not folded in: neither
adds a behavior these two invariants miss, and modeling them would need the one-shot and repeat paths.

Correction to the CRON-5 report: `ticksim.py dup` claims and marks inline, without the built-in
tick's running set. Under the real built-in tick the twin record fires once
(`CronOccurrenceOld_TwinTick.cfg` passes; the replay's control agrees). The twin does double fire
on the real code under an external cron provider, through the misfire sweep, on every pass.

## Invariant

- `OneRunPerOccurrence`: for every scheduled instant of a job, at most one run starts (`run_job` is
  called at most once per occurrence).
- `ReclaimedOwnerNeverRuns`: a dispatch whose claim on an occurrence was taken over by another
  process before its run started never starts that run.

## Harm

- `OneRunPerOccurrence`: the user's hourly job runs its prompt (and its side effects: messages
  sent, files written, money spent on the model) two or more times for one slot; with a duplicate
  record under an external provider it runs every five minutes forever.
- `ReclaimedOwnerNeverRuns`: a second ticker that judges a busy but live gateway's queued run as
  abandoned takes the slot, and the gateway runs it anyway, so the slot runs twice and the "restored
  once" log line misleads whoever debugs it.

## Old code ↔ actions

| TLA+ action | Old code | What it does |
|---|---|---|
| `TickScans` | `cron/jobs.py:_get_due_jobs_locked` (`cron/jobs.py:3272`), `_evaluate_due_job` (`:3180`), `_restore_unclaimed_slot` (`:3157`), `cron/occurrences.py:unclaimed_pending_slot` (`:99`) | Evaluates a copy of every record (`:3277`). Restores a pending slot stamped by this process when the job is not in its running set, or by another process whose stamp is older than the TTL (`occurrences.py:120-122`). Skips a completed instant (`:3212`). Stamps `pending_slot` (`:3266`) through `persist(job id)`, which writes the FIRST record with the id (`_DueScan.find`, `:2896-2904`). |
| `TickAdvances` | `cron/scheduler_tick.py:_advance_or_drop_recurring` (`cron/scheduler_tick.py:70`) → `cron/jobs.py:advance_next_runs` (`:2678`) | Moves `next_run_at` of EVERY record with the id to now + period (`:2689-2701`). |
| `TickSubmits` | `cron/scheduler_tick.py:_tick_admitted` (`:191-192`) → `cron/scheduler.py:_submit_with_guard` (`cron/scheduler.py:4094`), `try_register_running_job` (`:778`) | Queues the job once per process (`:4140`, `:797`); a twin entry is skipped. Releases `.tick.lock` (`scheduler_tick.py:212`). |
| `WorkerClaims` | `cron/scheduler.py:_process_due_job` (`:4069`) → `cron/jobs.py:claim_job_for_fire` (`:2729`) | On the first record (`_with_job`, `:1644-1653`): lose to a live claim (`:2750`); refuse when the record's own due instant has a completed ledger row (`:2758-2778`); else stamp `fire_claim`, drop `pending_slot`, advance `next_run_at` (`:2783-2793`). Nothing ties it to the pending slot the dispatch was queued under. |
| `ProviderFires` | `cron/scheduler_provider.py:fire_due` (`cron/scheduler_provider.py:193`), `claim_fire` (`:210-248`) | The external provider's fire for the job id → `claim_job_for_fire`. |
| `SweepVisits` | `cron/scheduler_provider.py:fire_overdue_jobs` (`:354-445`), run every 5th housekeeping tick (`gateway/run.py:4248`) | For every record of `load_jobs()` overdue past `cron.misfire_grace_minutes` (default 10, `:21`, `:401`): `claim_fire(job id)` (`:431`), which claims on the first record. |
| `RunStarts` | `cron/scheduler.py:run_one_job` (`:2650`), `_run_with_fire_claim_heartbeat` (`:2566`), `_run_one_job_body` (`:3118`) | Validates fire-claim ownership (`:2590-2599`), wins the ledger's claimed→running CAS (`:3165`), calls `run_job` (`:3198`). |
| `RunHeartbeats` | `cron/jobs.py:heartbeat_fire_claim` (`:2799`), loop at `cron/scheduler.py:2601` | Refreshes `fire_claim.at` every 60 s while the run lives; may stall. The pending slot has no heartbeat. |
| `RunFinishes` | `cron/jobs.py:mark_job_run` (`:2485`) | Owner-fenced on `fire_claim.by` (`:2526-2532`); clears `fire_claim` and `pending_slot` (`:2427-2430`); recomputes `next_run_at` (`:2464`). |
| `ProcessCrashes`, `ProcessRestarts` | `cron/scheduler_ownership.py:_claim_owner_is_dead` (`cron/scheduler_ownership.py:151`), `cron/jobs.py:_claim_is_live` (`:2248-2259`) | A claim whose same-host pid is gone stops being live at once; the restarted process has a new pid. |
| `ClockTicks` | `cron/constants.py:9` (TTL 300 s) | Five minutes pass (one housekeeping pass, one TTL). |

## Bounds

One clock unit = 5 min. All old cfgs: `TTL = 1` (300 s), `Grace = 2` (10 min), `Period = 12`
(60 min), `MaxCrashes = 1`, `CONSTRAINT RunsBound` (at most 2 runs per instant explored; the twin
otherwise re-fires forever).

| cfg | Procs, Twin, Trigger, MaxNow | invariant | run.sh result |
|---|---|---|---|
| `CronOccurrenceOld.cfg` | {A}, TRUE, external, 3 | `OneRunPerOccurrence` | fail (276 states) |
| `CronOccurrenceOld_Reclaim.cfg` | {A, B}, FALSE, builtin, 2 | `ReclaimedOwnerNeverRuns` | fail (641 states) |
| `CronOccurrenceOld_ReclaimDouble.cfg` | {A, B}, FALSE, builtin, 2 | `OneRunPerOccurrence` | fail (1,349 states) |
| `CronOccurrenceOld_TwinTick.cfg` | {A}, TRUE, builtin, 3 | `OneRunPerOccurrence` | pass (567 states) |
| `CronOccurrenceNew.cfg` | {A, B}, `TTL = 1`, `Period = 2` (two occurrences), `MaxNow = 3`, `MaxCrashes = 1` | both | pass (21,128 states) |
| `CronOccurrenceNewChart.cfg` | {A, B}, `TTL = 1`, `Period = 4` (one occurrence), `MaxNow = 1`, `MaxCrashes = 1` | both | pass (304 states) |

`formal/run.sh cron_occurrence`: `ok`, 3 s. Failing runs stop at the first violation, so their
counts vary with `-workers auto`.

## Left out

- One interval job. Cron expressions, DST and timezone repair, stale re-anchoring, the catch-up
  policy (CRON-6) and `fast_forward_missed_recurring` are not modeled; lateness stays inside the
  30 min grace.
- One-shots (`run_claim`, `claim_dispatch`, the outage marker), the repeat counter (CRON-9),
  run-now (CRON-7), `redelivered_occurrence_taken` and restart-safe external workers
  (`adopted_by`) are not modeled in the old spec. The new spec covers redelivery and stale records
  by letting any process ask to claim any past instant at any time.
- Old spec: one dispatch slot per process. The real external path could start a second concurrent
  run in one process after a stalled heartbeat; leaving it out only removes old behaviors.
- Old spec: the tick's submit loop is one step. The gap between two submits is a few bytecodes,
  while a run includes an agent turn, so a twin cannot finish its first run in between in practice.
- The sweep reads each record when it visits it, not the pass's `load_jobs()` snapshot.
- The 60 s heartbeat is a nondeterministic refresh, which also models a stalled (SIGSTOPped,
  suspended) process. Liveness is pid-gone on one host; pid reuse and start-time drift (PID-1) are
  out. Delivery, executions-ledger recovery to `unknown`, and the external provider's own registry
  are out.
- Safety only. "A dead owner's claim is released within its TTL, so a job never wedges" is a
  liveness property and is not checked.

## Old design counterexample

`CronOccurrenceOld.cfg`: `Invariant OneRunPerOccurrence is violated`. Shortest path
(`chart-old/report.md`), in the code's words:

0. `jobs.json` holds two records with the same id, both `next_run_at` 12:00.
1. Five minutes pass. 2. Five minutes pass (12:10).
3. The external provider fires: `claim_fire` → `claim_job_for_fire` claims on record 1 and moves
   record 1 to 13:10. Record 2 still says 12:00.
4. `run_job` starts.
5. The run finishes: `mark_job_run` clears record 1's `fire_claim`.
6. The misfire sweep visits record 2, overdue by 10 min, and calls `claim_fire(job id)`, which
   claims on record 1 again (no live claim; record 1's instant is in the future, so no
   completed-occurrence check).
7. `run_job` starts a second run for the 12:00 slot.

`CronOccurrenceOld_Reclaim.cfg`: `Invariant ReclaimedOwnerNeverRuns is violated`, and
`CronOccurrenceOld_ReclaimDouble.cfg`: `Invariant OneRunPerOccurrence is violated`. The second
trace extends the first (TLC, `-workers 1`):

1. Ticker A's due scan stamps `pending_slot {12:00, by A}`. 2. A advances `next_run_at` to 13:00.
3. A queues the job in its pool (running set).
4. Five minutes pass; A's stamp is older than the TTL, while A is alive and its run still queued.
5. Ticker B's due scan restores 12:00 as a slot "never claimed" and stamps its own `pending_slot`.
6. A's pool worker starts: `claim_job_for_fire` wins.
7. A's run starts (`ReclaimedOwnerNeverRuns` broken). 8. A's run finishes.
9. B advances. 10. B queues the job in its own running set.
11. B's worker: `claim_job_for_fire` wins; record 1's instant is in the future, so no completed check.
12. B's run starts: a second run of 12:00 (`OneRunPerOccurrence` broken).

## Replay on the real old code

```
V=/home/dev/workspaces/_refs/baseline-home/installs/d556304942465951/environments/7157f3a74a714911bda81c415b8b479c/venv/bin
BENCH_HOME=/home/dev/workspaces/_refs/tmp/formal/cron_occurrence/home-$RANDOM /home/dev/workspaces/_refs/b.sh $V/python /home/dev/workspaces/_refs/wt/formal/formal/cron_occurrence/replay_old.py
```

Real `cron.jobs`, `cron.scheduler`, `cron.scheduler_tick`, `cron.scheduler_provider` and
`cron.executions` on fresh homes, one child process per case. Patched, as true externals: the clock
(`hermes_time.now` and every cron module's `_hermes_now`), and `cron.scheduler.run_job`, the agent
turn (provider HTTP), which logs the run start and returns success. Everything around it is real:
heartbeat, ledger CAS, local delivery, `mark_job_run`, `finish_execution`. Case 2 adds two holds at
the model's split points: A's pool worker waits before `_process_due_job` (a dispatch queued behind
a long job with `cron.max_parallel_jobs: 1`), and B's tick waits before `advance_next_runs`. A and
B are two real processes with their own pids and running sets. The external provider in case 1 is
a minimal `CronScheduler` subclass using the base class's real `claim_fire` / `fire_claimed`.

Output (trimmed):

```
Case 1, CronOccurrenceOld.cfg: a duplicate record under an external cron provider (CRON-5)
  0. jobs.json holds two records with id 814d8f7c7f7c (an hourly job), both next_run_at 12:00
  3. the external provider fires: claim_fire -> claimed=True, _scheduled_instant=2026-06-01T12:00:00+00:00; records now ['2026-06-01T13:10:05+00:00', '2026-06-01T12:00:00+00:00']
        run_job starts in twin (pid 186331) at 12:10:05, execution scheduled_instant=2026-06-01T12:00:00+00:00
  5. the run finishes: mark_job_run cleared record 1's fire_claim; records [('2026-06-01T13:10:05+00:00', None), ('2026-06-01T12:00:00+00:00', None)]
  6. the misfire sweep (fire_overdue_jobs, every 5th housekeeping tick) visits every record:
        log cron.scheduler_provider: Misfire catch-up: job 814d8f7c7f7c (dup) was due 2026-06-01T12:00:00+00:00 (10 min overdue) and no external fire arrived — firing locally.
  7. run_job starts:
        run_job starts in twin (pid 186331) at 12:10:05, execution scheduled_instant=None
  (beyond the trace) the next pass at 12:15:05 fires the twin again:
        run_job starts in twin (pid 186331) at 12:15:05, execution scheduled_instant=None
     executions ledger: [('replay-external', 'completed', '2026-06-01T12:00:00+00:00'), ('replay-external', 'completed', None), ('replay-external', 'completed', None)]
     -> OneRunPerOccurrence: REPRODUCED (twin record: 3 runs between 12:00 and 13:00 of an hourly job)

Control, CronOccurrenceOld_TwinTick.cfg (expected to hold): the same twin under one built-in ticker
  built-in tick() every minute 12:00..12:15 on the twin records: 1 run (try_register_running_job skips the twin, advance_next_runs moves both records: ['2026-06-01T13:00:05+00:00', '2026-06-01T13:00:05+00:00'])
     -> control: HOLDS (twin under one built-in ticker)

Case 2, CronOccurrenceOld_Reclaim.cfg then _ReclaimDouble.cfg: two tickers, A's queued dispatch loses its pending slot (CRON-8)
  1. TickScans(A): get_due_jobs -> due ['d2a0bef6efc1']; pending_slot={'scheduled_at': '2026-06-01T12:00:00+00:00', 'at': '2026-06-01T12:00:05+00:00', 'by': 'host:186531'}
  2. TickAdvances(A): advance_next_runs -> next_run_at=2026-06-01T13:00:05+00:00
  3. TickSubmits(A): _submit_with_guard put d2a0bef6efc1 in A's running set (is_job_running=True) and queued it; A's worker waits in the pool
  4. six minutes pass (12:06:05): A's pending_slot stamp is older than FIRE_CLAIM_TTL_SECONDS=300; A is alive, its run still queued
        log cron.jobs: Job 'hourly' (d2a0bef6efc1): occurrence 2026-06-01T12:00:00+00:00 was taken off the schedule but never claimed (scheduler stopped before dispatch); re
  5. TickScans(B): get_due_jobs in B (pid 186573) -> due ['d2a0bef6efc1'], snapshot _scheduled_instant=['2026-06-01T12:00:00+00:00']
     store after B's scan: next_run_at=2026-06-01T12:00:00+00:00, pending_slot={..., 'by': 'host:186573'} (A's slot taken: True)
  6. WorkerClaims(A): A's pool worker starts; claim_job_for_fire -> won; fire_claim={'at': '2026-06-01T12:06:05+00:00', 'by': 'host:186531'}
        run_job starts in ticker-a (pid 186531) at 12:06:05, execution scheduled_instant=2026-06-01T12:00:00+00:00
     -> ReclaimedOwnerNeverRuns: REPRODUCED (A's queued dispatch ran after B's scan took its pending slot)
  9. TickAdvances(B): advance_next_runs -> next_run_at=2026-06-01T13:06:05+00:00
 11. WorkerClaims(B): claim_job_for_fire -> won (A's claim was cleared by A's mark_job_run; record instant is now in the future, so no completed_occurrence check)
        run_job starts in ticker-b (pid 186573) at 12:06:05, execution scheduled_instant=2026-06-01T12:00:00+00:00
     executions ledger, completed rows: [(186531, '2026-06-01T12:00:00+00:00'), (186573, '2026-06-01T12:00:00+00:00')]
     -> OneRunPerOccurrence: REPRODUCED (pending-slot reclaim: 2 runs of the 12:00 occurrence)
REPRODUCED: OneRunPerOccurrence (twin record re-fired by the misfire sweep), ReclaimedOwnerNeverRuns and OneRunPerOccurrence (pending slot reclaimed from a live queued dispatch)
```

Verdict: all three counterexamples reproduced; the control holds as the model says. The restore log
line names the cause "scheduler stopped before dispatch" while A is alive. The ledger allows two
completed rows for one `(job_id, scheduled_instant)`: its index is not unique
(`cron/executions.py:109-112`). The pending-slot guard came with eaa5ac94ea (#107485, 2026-09-12),
whose docstring wants a live second gateway honoured (`cron/occurrences.py:104-106`), but the stamp
is judged by age alone and never renewed while queued.

## Design rule

An occurrence is a row, not a set of fields on the job. `claim(job_id, scheduled_instant)` inserts
into `runs` with `UNIQUE(job_id, scheduled_instant)` in the profile's one SQLite store; the inserter
holds a `Lease` (holder `ProcessId`, fencing token, renewed_at). Every write after the claim (renew,
start, finish) is `UPDATE ... WHERE token = :mine`. A `claimed` row whose lease is not live (holder's
`ProcessId` gone, or not renewed within the TTL) may be reclaimed: token + 1, so the old holder's
start matches no row. A `running` row is never run again: a dead or silent holder's row is settled
`unknown`. The job store is a map keyed by id, so a duplicate record cannot exist, and due-ness is
derived from the schedule and the `runs` table, never from `next_run_at`, `fire_claim`,
`pending_slot` or `run_claim`. Every trigger (built-in tick, external fire, redelivery, misfire
sweep) is the same `claim` call.

`CronOccurrenceNew.tla`: `DispatcherClaims` is the insert (enabled only when no row exists),
`DispatcherReclaims` is guarded by `~LeaseLive` and bumps `tok`, `WorkerStarts` /
`RunFinishes` / `LeaseRenews` compare `tok`, `StaleWorkerStops` is the failed start, and
`SilentRunSettled` moves a started row to `unknown`. Crashes, restarts and stalled heartbeats are
environment actions; any process may ask for any past instant at any time.

ARCHITECTURE.md maps: Layer 4 "`cron` keys a run by `(job id, scheduled instant)` with a uniqueness
constraint"; Layer 0 `proc.ProcessId`, `proc.Lease`; Layer 1 `persistence`. ARCHITECTURE.md must
add: (1) `Lease` carries a fencing token, acquire bumps it, and every write after acquire is
conditional on it; (2) the cron job store is a SQLite table keyed by job id (today a JSON list);
(3) "already fired" lives only in `runs`: no mutable dispatch stamps on the job; (4) every cron
trigger goes through one `claim` call.

## New design chart

`chart/chart.mmd` (`CronOccurrenceNewChart.cfg`, 304 states, 8 chart states, 14 arrows):

```mermaid
---
title: "The 12:00 occurrence of one hourly cron job"
---
stateDiagram-v2
  state "Legend" as legend {
    lg0: pending
    lg1: ran
    lg2: settled
  }
  class lg0 blue
  class lg1 teal
  class lg2 tan
  s0: 12:00 not claimed
  s1: 12:00 claimed, worker queued
  s2: 12:00 claimed, lease lapsed (holder dead or silent)
  s3: 12:00 running
  s4: 12:00 re-claimed, the first worker fenced out
  s5: 12:00 running, lease lapsed
  s6: 12:00 done
  s7: 12:00 outcome unknown, never re-run
  [*] --> s0
  s0 --> s1: a dispatcher inserts the (job, 12:00) row
  s1 --> s2: the holder's process dies or five minutes pass
  s1 --> s3: the worker's start matches its token
  s2 --> s1: another dispatcher reclaims the lapsed lease (token + 1) or the holder renews its lease
  s2 --> s4: another dispatcher reclaims the lapsed lease (token + 1)
  s2 --> s3: the worker's start matches its token
  s3 --> s5: the holder's process dies or five minutes pass
  s3 --> s6: the run finishes (write matches its token)
  s4 --> s1: the holder's process dies or the fenced worker's start matches no row and it stops
  s4 --> s3: the worker's start matches its token
  s5 --> s7: the silent run is settled unknown
  s5 --> s3: the holder renews its lease
  s5 --> s6: the run finishes (write matches its token)
  s4 --> s2: the fenced worker's start matches no row and it stops
  class s0 blue
  class s1 blue
  class s2 blue
  class s3 teal
  class s4 blue
  class s5 teal
  class s6 tan
  class s7 tan
```

Hidden by the view: `TimeBoundReached`, the no-op at the clock bound. Not drawn because they stay
inside one label: lease renewals that do not change liveness, a fenced worker stopping after the new
holder already started or finished, a fenced run's discarded finish after `unknown`, and crashes or
restarts of a process that holds nothing.

## Property test

CRON-5 / CRON-8, Hypothesis `RuleBasedStateMachine` over the rewrite's cron store API on a temp
`HERMES_HOME`, with a fake clock and a fake process table behind `ProcessId`. Rules: tick(process k),
external fire(k, instant), redelivered fire(k, past instant), misfire sweep(k), import a duplicate
job record, crash(k) at a generated point (after claim, after start), restart(k), stall(k) (stop
renewing), advance clock by up to 2×TTL. The side effect is a counter keyed by
`(job_id, scheduled_instant)`. Invariants after every rule: each counter is at most 1
(`OneRunPerOccurrence`); a worker whose claim was reclaimed never reaches the side effect, and every
side effect happened under the row's current token (`ReclaimedOwnerNeverRuns`).

## Coverage

Baseline at 770108ef16: `cron/jobs.py` (`_with_job`, `_DueScan.find`/`persist`,
`_get_due_jobs_locked`, `_evaluate_due_job`, `_restore_unclaimed_slot`, `advance_next_runs`,
`claim_job_for_fire`, `heartbeat_fire_claim`, `mark_job_run`, `_record_run_outcome`,
`_claim_is_live`), `cron/occurrences.py` (`unclaimed_pending_slot`, `pending_slot_stamp`,
`completed_occurrence`), `cron/scheduler_ownership.py:_claim_owner_is_dead`,
`cron/scheduler_tick.py` (`tick`, `_tick_admitted`, `_advance_or_drop_recurring`),
`cron/scheduler.py` (`try_register_running_job`, `_submit_with_guard`, `_process_due_job`,
`run_one_job`, `_run_with_fire_claim_heartbeat`, `_run_one_job_body`),
`cron/scheduler_provider.py` (`fire_due`, `claim_fire`, `fire_claimed`, `fire_overdue_jobs`),
`cron/executions.py` (`create_execution`, `mark_execution_running`, schema), `cron/constants.py`,
`gateway/run.py:_start_gateway_housekeeping`, `gateway/run_bootstrap.py:_start_gateway_start_cron_and_housekeeping`.

Regenerate (from `formal/cron_occurrence/`):

```
formal/run.sh cron_occurrence
export JAVA=/home/dev/workspaces/_refs/_tools/java/bin/java TLA2TOOLS=/home/dev/workspaces/_refs/_tools/tla/tla2tools.jar
rm -rf chart chart-old
/home/dev/.claude/skills/statechart/scripts/statechart CronOccurrenceNew.tla --config CronOccurrenceNewChart.cfg --view view.mjs --out chart
/home/dev/.claude/skills/statechart/scripts/statechart CronOccurrenceOld.tla --config CronOccurrenceOld.cfg --view view.mjs --out chart-old
```
