# Plan: cron rewrite (lead `cron`)

Worktree `/home/dev/workspaces/_refs/wt/cron`, branch `rw/cron`. Paths owned: `cron/`,
`tools/cronjob_tools.py` (handler + schema; the `tools` lead owns the registry), new
`tests/property/test_cron_*.py`, `tests/integration/cron/`, `tests/e2e/cron/`, and deletion of
`tests/cron/`. Kanban is not mine. Delivery to platforms goes through the gateway's entry point.

Inputs: survey `notes/arch/gateway-cron.md` (2.2 cron keys, 2.4 files, 2.5 tables, 4.4, 5 #5/#10,
9), bug classes `notes/bugclasses/cron-time-misc.md` CRON-1..15, baseline `_refs/hermes-baseline`.

## 1. Core types (data first)

```python
# cron/clock.py  (moves onto hermes_core.clock when it lands)
Instant = datetime                       # always aware; key(i) = i.astimezone(UTC).isoformat()
def host_zone() -> tzinfo                # TZ env if IANA, else /etc/localtime target, else fixed offset
def effective_zone(pin: str|None, profile: ZoneInfo|None) -> tzinfo   # never None
def parse_instant(text, zone) -> Instant # THE naive rule: offset-less = wall clock in `zone`

# cron/schedule.py  (pure)
@frozen Once(at: Instant, display: str)
@frozen Interval(minutes: int, display: str)      # 1 <= minutes <= MAX_INTERVAL_MINUTES
@frozen Cron(expr: str, display: str)             # zone comes from the job, not the schedule
Schedule = Once | Interval | Cron
def parse(text, zone, now) -> Schedule            # raises ValueError only
def decode(record: dict, zone) -> Schedule        # the jobs.json "schedule" object
def encode(s) -> dict                             # byte-compatible with today's records
def next_after(s, after: Instant, zone) -> Instant|None   # strictly > after; DST-correct
def period_seconds(s) -> int|None                 # cadence for grace windows

# cron/model.py
class JobState(Enum): SCHEDULED, PAUSED, COMPLETED, ERROR
@frozen Repeat(times: int|None, completed: int)
@frozen CronJob(id, name, schedule, state, paused_reason, paused_at, next_run_at: Instant|None,
                repeat, timezone: str|None, grace_minutes: int|None, catch_up: bool|None,
                run_requested: RunRequest|None, record: Mapping)   # record = every other key, verbatim
@frozen Quarantined(index, raw, reason)          # kept on disk, never scheduled, reported
def decode_store(data) -> (list[CronJob], list[Quarantined])     # never raises
def encode_job(job) -> dict                      # original key order kept, unknown keys kept

# cron/ledger.py  (executions.db; schema unchanged except the occurrence index becomes UNIQUE)
class Status(Enum): CLAIMED RUNNING COMPLETED FAILED UNKNOWN CANCELLED MISSED
@frozen Owner(process_id, pid, started_at)       # incarnation; hermes_core.proc.ProcessId later
@frozen Execution(id, job_id, source, instant_key|None, status, owner, ...)
def claim(job_id, instant, owner, source) -> Execution|None      # INSERT; IntegrityError -> None
def adopt(execution, owner) -> bool              # CAS takeover of a CLAIMED row from a dead owner
```

One claim per occurrence: an `executions` row keyed `UNIQUE(job_id, scheduled_instant)` is the
only truth for "this occurrence is taken". `fire_claim`, `run_claim`, `pending_slot`,
`manual_run_*`, `.fire-*.lock` and the in-process `_running_job_ids` registry stop being truth;
on load they are migrated (dropped from the record once read).

Research specs: `_refs/tmp/cronrw/spec-store.txt` (record fields, state machine, repeat, missed-run
policy, run-now, executions writes), `_refs/tmp/cronrw/spec-run.txt` (run pipeline, worker, delivery).

## 2. Modules (target lines, about 8k total)

| Module | Job | Budget |
|---|---|---|
| `clock.py` | zones, naive rule, instant keys | 120 |
| `schedule.py` | grammar table, parse, display, next_after | 350 |
| `model.py` | CronJob, JobState, decode/encode, quarantine | 450 |
| `store.py` | jobs.json read/mutate under FileLock, atomic write, output files | 400 |
| `jobs.py` | public job API (create/update/pause/resume/trigger/remove/list/get/resolve) | 600 |
| `ledger.py` | executions.db, claim, adopt, finish, recover, list | 450 |
| `plan.py` | pure `plan(job, now, zone, policy) -> Decision` (due/missed/catch-up/grace) | 250 |
| `tick.py` | per-home tick, tick lock, ticker thread, heartbeat markers | 350 |
| `run.py` | run one execution: agent, script, no_agent, monitor gate | 1,200 |
| `worker.py` | restart-safe external worker (systemd-run handoff, `-m cron.scheduler`) | 400 |
| `deliver.py` | targets, wrap, call the gateway delivery entry point, outcome | 900 |
| `incidents.py`, `notepad.py`, `monitor.py` | features | 600 |
| `blueprints.py`, `suggestions.py` | features | 900 |
| `provider.py` | external scheduler providers (Chronos) | 450 |
| `guards.py` | prompt scan, lifecycle guard (shrunk) | 400 |
| `scheduler.py`, `__init__.py`, facade modules | names other subsystems import | 300 |

## 3. Units (ordered; tick when landed with commit)

- [x] U1 `clock.py` + `schedule.py`; `jobs.py` parse/compute delegate to them; delete
      `jobs_time.py` zone code. Check: property tests CRON-1/2/3 + baseline differential corpus.
      Landed ac7109a144. Differential: 1,879 inputs (`_refs/tmp/cronrw/diff/`), 1 diff, intended
      (`0 0 31 2 *` never fires: now refused). Broken variants V1-V5 each fail a test.
- [ ] U2 `model.py` + `store.py` (landed c8dc64df99, not yet wired); jobs.json load/save/mutate through them; quarantine. Check:
      CRON-4 property, CRON-10 state property, contract check, golden `cron list`.
- [ ] U3 `ledger.py`; unique occurrence claim; delete `fire_claim`, `run_claim`, `pending_slot`,
      `occurrences.py`, `execution_identity`, `scheduler_liveness`, `fire_claim_loss`, in-process
      registry as truth. Check: CRON-5/8 RuleBasedStateMachine with real processes.
- [ ] U4 `plan.py` + `tick.py`; delete `missed_runs.py`, `extra_fire.py`, stale-error/tz-repair/
      re-anchor predicates. Check: CRON-6/7/9 properties.
- [ ] U5 `run.py` + `worker.py`; shrink `scheduler*.py`. Check: integration test real scheduler +
      fake provider -> delivered result; worker handoff test.
- [ ] U6 `deliver.py`; collapse `scheduler_delivery*`, `delivery_queue`, `delivery_outcome`.
- [ ] U7 `tools/cronjob_tools.py` on the new API; schema byte-identical (prompt-surface snapshot).
- [ ] U8 features: incidents, notepad, monitor, blueprints, suggestions, provider, guards.
- [ ] U9 delete `tests/cron/`; port real e2e suites; ruff + ty clean.
- [ ] U10 measure `hermes cron list` and one tick over 200 jobs, both trees, 5 alternating runs.

## 4. Contracts and how each is tested

| Contract | Test |
|---|---|
| `hermes cron ...` help and outputs | contract check (`contracts/cli/hermes__cron*`, `outputs/cron-list.txt`) |
| `jobs.json` loads, every key kept | property: decode/encode round trip over generated records keeps unknown keys and order |
| `executions.db` schema | contract check; one declared change (occurrence index UNIQUE) |
| schedule grammar | property + example corpus diffed against baseline `parse_schedule` |
| `cronjob` tool schema | prompt-surface snapshot unchanged (`scripts/ci/prompt_surface.py`) |
| pause/resume/run-now, missed runs | CRON-6/7/10 properties over the public job API + tick |
| restart-safe worker | integration test: `python -m cron.scheduler --external-worker-file` handoff |
| delivery targets | integration test with the fake provider through a due job |

## 5. Bug classes encoded (tests/property/test_cron_*.py)

CRON-1 DST, CRON-2 naive rule, CRON-3 grammar/next>base, CRON-4 malformed store, CRON-5 at most
once (real processes), CRON-6 catch-up, CRON-7 run-now extra fire, CRON-8 lease, CRON-9 repeat,
CRON-10 pause/state, CRON-11 silence matcher, CRON-12 lifecycle guard (decide in U8).

## 6. Decisions

- D1 Host zone when `timezone: ""`: IANA zone from `TZ` / `/etc/localtime`, never a fixed offset
  (fixes CRON-1). Moves to `hermes_core.clock.zone()` when the kernel lands.
- D2 Naive timestamps: wall clock of the job's effective zone (pin, else profile, else host), at
  the parse boundary only (fixes CRON-2). Legacy naive values on disk decode by the same rule.
- D3 `Interval.minutes` in [1, 527040] (one year); `every 0m` and overflow are ValueError (CRON-3).
- D4 Unknown job keys live in `CronJob.record` and are re-emitted verbatim in original order.
- D5 Malformed records are quarantined, kept on disk byte-for-byte, logged once, shown by
  `cron list`/`doctor`; duplicate ids: first wins, later twins quarantined (CRON-4, CRON-5).
- D6 Occurrence identity = `(job_id, UTC ISO instant)`. `idx_executions_occurrence` becomes a
  partial UNIQUE index `WHERE scheduled_instant IS NOT NULL AND NOT (status IN ('failed','missed')
  AND started_at IS NULL)`: an occurrence is taken by every attempt that is live, finished or may
  have run; only attempts that provably never started release it (catch-up after a missed booking,
  a dispatch that failed before start). One-time migration keeps one holder per legacy duplicate
  (completed first). Declared schema diff. Landed c8dc64df99 (`ledger.py`).
- D7 A dead owner's `claimed` row is adopted by CAS on the owner columns and run (not lost); a dead
  owner's `running` row becomes `unknown` and keeps its occurrence (at most once wins).
- D8 `JobState` has DISABLED (enabled=false, no pause marker: the dashboard toggle, `[disabled]`).
  A pause marker wins over `enabled=true` (CRON-10: pause is authoritative).
- D9 Retired record keys, read once then dropped: `fire_claim`, `run_claim`, `pending_slot`,
  `manual_run_restore_at`, `canonical_completions` (declared wire change: the dashboard/REST return
  the whole record). A queued run-now is `manual_run_at` + `manual_run_prompt` beside the schedule;
  `next_run_at` is only ever the schedule cursor. Manual fires are keyed by their request instant.
- D10 The clock is a parameter: `tick(now=...)`; tests drive time by argument, not by patching.
- D11 Only a run that started spends a repeat slot (CRON-9): cancel-before-start, dispatch failure,
  unknown worker outcome no longer count.

## 7. Facade kept for other subsystems

(filled per unit: names in `cron.jobs`, `cron.scheduler`, `cron.executions`, ... still imported by
`hermes_cli`, `gateway`, `tools`, `tui_gateway`, `agent/monitoring`, `plugins/cron_providers`.
Full list: `_refs/tmp/cronrw/importers.txt`.)

## 8. Misaligned behavior fixed

- CRON-1: `timezone: ""` used a fixed UTC offset; now the host's IANA zone (`clock.host_zone`).
- CRON-2: naive timestamps had two rules (configured zone vs host local); now one (`clock.parse_instant`).
- CRON-3: `every 0m` fired every tick; `every 999999999d` raised OverflowError; a cron expr that
  never fires (`0 0 31 2 *`) was accepted. All three are ValueError at parse.

## 9. Outside my paths

(filled per unit)

## Measurements

Harness `_refs/tmp/cronrw/bench/` (`mkjobs.py` 200 jobs via each tree's create_job, `bench.py N`
alternates trees). Before (5 rounds, load ~8-11): `hermes cron list` old 504.8 ms (450-564),
one in-process tick, nothing due: old 240.4 ms (229-274). Limiter of the old tick (cProfile):
`completed_occurrence` opens executions.db once per job, and each open re-reads config.yaml for
the journal mode (`sqlite_support.resolve_journal_mode`): 0.43 of 0.58 s under the profiler.

## Log

- start: contract check on the untouched worktree -> see `_refs/tmp/cronrw/contract0.log`.
