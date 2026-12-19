# Plan: cron (`hermes.cron`)

## Round 3 (2026-12-11 evening, short): onto the main branch, croniter, ledger, proof

Brief `notes/briefs/fresh/cron-r3.md`. Scratch `_refs/tmp/cron/r3/`.

**Merge points (round 3):**
- **933cba5dce (`rw/cron`), the round's last**: everything below plus the run-time scan merged from `rw/cron-scan`.
  Cron suites + `test_gateway_bots_vs_main.py` + `test_core_clock.py`, `HERMES_MAIN` set: **124 passed, 2 failed,
  0 skipped** (`_refs/tmp/cron/r3/final-run.txt`); both failures are the `inbox` lane hitting the main branch's
  `lineage_root_id` red in `store/session_rows.py` (gateway lead). ty, ruff F/I001/TID251, boundaries clean.
  Pooled: the cron suites 3x shuffled in one process (`_refs/tmp/cron/r3/pooled.py`, seed 1211, at about ae723a6c5f;
  some edits landed while it ran): 324 items, 321 passed, 3 failed (that one red, once per pass), 0 skipped, 0 threads
  and 0 child processes left (`pooled-1211.txt`).
- **73b5150506 (`rw/cron`), step 0: across the layout conversion and onto the main branch f1f9c6375a.** Steps:
  672223d1f6 (merge P), structure codemod, `-s ours` CONV, 2820a410a7 (merge main), tool again: no change.
  `run.py` resolved the right way round: `prompt.message(parts)` returns `prompt.Message(notice, text)` (the
  `cron-run` `Notice` and the job's text); `agent_turn` calls `session.run_turn(message.text, ahead=(message.notice,))`;
  `user_message`, `_ahead`, `CRON_NOTE` in run.py and the render-then-parse are gone (the document's `## Prompt` is
  `Message.shown()`, the notice rendered in front, no parse). The gateway's lanes kept: `Report`, `execution` and
  `session` through `Outcome` (also on redelivery and on a crashed runner); a failed run's lane output is the failure
  notice before the wrapper. `intended.py` gained the cron rule (hint + run-time line, wherever they sit, become the
  notice in front); `test_cron_prompt_vs_main.py` and `test_cron_script_vs_main.py` compare through it. REASONS row:
  a skilled job's notice rides in front of the skill blocks (`main`: after them). `stable_prefix` deleted (unused, and
  no longer a prefix). Cron suites (`tests/*/test_cron*.py`, `HERMES_MAIN` set): **107 passed, 1 failed, 0 skipped**
  (`_refs/tmp/cron/r3/step0-run2.txt`); the one failure is `test_cron_gateway_bots.py::...gets_the_run_once`, its
  `inbox` job: `OperationalError: no such column: lineage_root_id` in `store/session_rows.py`, the main branch's known
  red (gateway lead). ty, ruff F/I001/TID251, boundaries clean.
- **c6d66caa1c (`rw/cron`), item 1: croniter.** bee137bb18 swaps `cron/expression.py` (130 lines, deleted) for
  croniter 6.2.4 (runtime dependency, imported at the top of `schedule.py`); `Cron.of` refuses what croniter refuses
  and a never-firing expression (REASONS row); `_cron_next`'s DST/jump handling unchanged. Cron suites (not gateway)
  + `test_core_clock.py`: 111 passed, 0 skipped (`_refs/tmp/cron/r3/croniter-run1.txt`); gateway e2e 2 passed, 1
  failed (the same `lineage_root_id` red). `src/` 22+/144-. `hermes cron list` (home-a home, 5 jobs, median of 15, load
  ~20): 144 ms before, 154-172 ms after (`_refs/tmp/cron/r3/time_list.sh`). Told deps in `plans/deps.md`.
- **71a4a4ffab (`rw/cron`), item 2's ledger part.** `scripts/parity/surfaces/cron.py` reads `_lane` (the gateway's
  targets) and maps a bare platform token to `deliver:<platform>`; `test_cron_tool_vs_main.py` +4 steps (the quoted
  forms `every day at 9am`, `weekdays at 9am`, `every hour`, `2026-06-01T09:00:00`; deliver `origin`, `telegram`),
  3 passed; `proofs.toml [cron]`: the four lanes -> `test_gateway_bots_vs_main.py`. Ledger from a cron-only run
  (`_refs/tmp/cron/r3/ledger/`, PARITY.md not committed from it): cron 43 -> **49/53 proven**, built 6 -> 0, absent
  4 -> 0, **failing 4** (the lanes: their one test fails on the `inbox` job, the `lineage_root_id` red). Cron suites +
  bots differential: 107 passed, 2 failed (both that red), 0 skipped.
- **Item 3, five of `main`'s fixes replayed** (`_refs/tmp/cron/r3/replay/replay.py`, outputs in `replay/out/`): the
  equivalent behaviour undone here, the guarding test run, the file restored. All five RED: a7702ffd76 (script
  failure output kept out of the prompt: `test_cron_script_vs_main[pre-run exit 3]`), 480722fe98 (offset-less
  one-shot in the job's pinned zone: `test_cron_tool_vs_main` step `c-iso-pinned`), c84ef16384 (a re-run spends no
  `repeat`: was NOT caught on the first replay; `test_a_retry_is_fired_once_and_spends_no_repeat` now runs the retry
  and checks `repeat.completed`, commit after 71a4a4ffab), 0c05be59f7 (never re-run a pre-run-script job) and
  3996bf7b3c (never re-run a monitor job or a run-now): `test_cron_failures.py` state machine.
- **Item 3, sleeps**: 65e1eb836a (redelivery test on an injected clock with document file times set to it; the
  lock test waits for the write's refused `flock` attempt through a seam on `fcntl.flock`), ae723a6c5f (the bots
  e2e's 6 s restart sleep is now a wait for each profile's first `ticker_heartbeat` naming the new pid; the settle
  sleep after the loopback record is gone). Left: condition polls in the e2e tests (`while not ready: sleep(0.02)`
  waiting for a file, a row or a port), which wait on a condition but poll for it.
- **781c8c71bb, `last_dispatch`**: written at a recurring job's scheduled dispatch, `main`'s stamp and kinds, in the
  same write as `next_run_at`; `test_cron_sleep.py::test_the_dispatch_says_how_late_it_ran` (3 cases).
- **Run-time injection scan** (`rw/cron-scan` 0b3c0bf3ee + 933cba5dce, side worktree `wt2/cron-scan`, to merge into
  `rw/cron`): `prompt.screened(parts, message) -> Message | Blocked` (`main`'s two tiers), `tool/scan.py`
  `scan_assembled`/`strip_invisible`, host writes `main`'s BLOCKED document and calls no model. Judges:
  `test_cron_prompt_vs_main.py` 24 cases (6 new scan cases), `test_cron_script_vs_main.py` 27 (2 new blocked cases).
  Found on the way: `failure._cleaned` doubled the period and cut at 180 without `...`; now `main`'s.
- **Not done this round** (an upgrading user still loses): the notice sent elsewhere when a platform refuses a
  delivery (`main` f207de8634, 62157bffb8, c536eefaa6, 54ad69e5e9, f262004ed6, 360a89dc21: a cluster); the one-off
  recovery run when a quota hold ends (ac10d34f61); skill bundles; delivery from `hermes cron tick` with no gateway;
  the notice when a shutdown cuts a run short; the ledger's 4 lane rows stay failing until `lineage_root_id` is
  fixed (gateway). Delivery into a desktop or terminal chat and `attach_to_session` were not re-checked against the
  gateway's merged lanes. Remaining test sleeps are condition polls in the e2e tests.

## Round 2 (2026-12-11 afternoon): every real job runs here as in `main`

Brief: the operator's round-2 kickoff (items 1-5: the real homes as acceptance test; skills, pre-run script,
`context_from`, no-agent, monitor; the failure ladder and incidents; hand-edited and hostile `jobs.json`, clocks,
DST, sleep; shape and types). Scratch `_refs/tmp/cron/r2/` (scripts in `scripts/`, broken variants in `broken/`,
copies of real homes in `homes/`, `main`'s side in `main/`). Survey of `main`'s job features by a read-only helper:
`_refs/tmp/cron/r2/survey-features.md` (brief `notes/briefs/fresh/cron-r2-survey.md`).

**Merge points (round 2):**
- **1512f589d2 (`rw/cron`), the round's last**: main branch 56331e49c7 merged; cron suites (unit-free: property,
  integration, e2e, differential vs `main`) 111 passed, 0 skipped with `HERMES_MAIN` set; `formal/run.sh cron_failure
  cron_occurrence` as expected. Everything below is in it.
- **9154429f1e (`rw/cron`), item 1's table + the hand-edit property**: on 0c43acabac (main + rw/core). The job-file
  boundary (`record.decode`: typed `Job` with `problems`, or `Unreadable(field, reason)`; `deliver`/`run`/`host`/
  `scheduler` read only the typed job); `hermes cron list` shows unreadable entries and ignored fields; REASONS row.
  Cron suites 50 passed, 0 skipped (`HERMES_MAIN` set); `tests/integration/test_cron_hand_edited_list.py` passed.
  Property `tests/property/test_cron_hand_edits.py` (300 examples, RAM disk): failing on the pre-fix code
  (`r2/broken/cron4-handedit-prefix.txt`: `TypeError` at `scheduler.py:338`), on the converted code
  (`cron4-handedit-converted.txt`: `paused_at=1` paused with no report); broken variants of the new code caught:
  `r2-cron4-silent-ignore`, `r2-cron4-raw-repeat`, `r2-cron4-merge-raw-repeat`; NOT caught: `r2-cron4-noagent-noscript-runs`
  (no property says what a no_agent job may run yet: item 2's no-agent slice adds it).

- **cdb5ccef7e, skills**: `prompt.py` (the message from typed parts in `main`'s order), `skills.py` (each skill
  through `skill_view` with a cron-platform tool context). Judge `tests/differential/test_cron_prompt_vs_main.py`
  9 cases byte-equal with `main`'s `_build_job_prompt` after its due-scan normalisation (one skill, two with one
  missing, legacy `skill`, ambiguous, disabled, category path, duplicate, none, run-now). Broken variants caught:
  `r2/broken/r2-skills-notice-last`, `r2-skills-no-preprocess`. Not built: skill bundles (no real job uses one), the
  `[Skill config ...]` block (none of the real skills declares config), the `setup_needed` preflight block, the
  cache-boundary hint to the provider (`prompt.stable_prefix` exists; the agent takes no hint yet).
- **0c9e37e18a, the script runner + pre-run + no_agent**: `script.py` (`Runner.locate/argv/run`, typed
  `Ran | Failed(why, text, diagnostic)`, `summary()` and `notice()` never carry captured output). Judges:
  `tests/differential/test_cron_script_vs_main.py` 14 cases equal to `main` (message, document, delivered text);
  `tests/property/test_cron_script_sandbox.py` (only `scripts/` runs; no credential in the child env; redaction on
  every path); hand-edit property now also says the model is never called for a `no_agent` job. Broken variants
  caught: `r2-script-no-containment`, `r2-script-raw-environ`, `r2-script-no-redaction`,
  `r2-script-error-leaks-output`, `r2-script-empty-runs-model`, `r2-cron4-noagent-noscript-runs`. Cron suites 77
  passed, 0 skipped. Differences: the script's stdin is `/dev/null` (`main`: inherited from the scheduler); `.py`
  runs under this build's interpreter (`main`: its managed venv with a bootstrap).
- **5e5fdc8402, context_from**: `archive.py` (reading documents back; `blocks(job, output_root, last_outcome)`).
  Judge: `test_cron_prompt_vs_main.py` now 18 cases byte-equal (self with a newer silent answer and a refused last
  delivery, `self` as a string, a no_agent document whole, a failed newest run whole, a silent audit, truncated frames
  falling back to a legacy document, the 8000 clip, missing/invalid/several sources, with skills). Broken variants
  caught: `r2-context-no-clip`, `r2-context-no-undelivered-note`, `r2-context-silent-not-skipped`. Difference: a hand-
  edited `context_from: 5` or `[["abc"]]` crashes `main`'s fire (`TypeError`, survey §3); here it is ignored and named
  under the job (hand-edit property). The silence rule for "usable answer" is this build's (REASONS row: silence).
- **306ddd786c, monitor**: `monitor.py` (`watch(job, folder, runner, config, environ, last_hash)` -> `Watch(verdict,
  context, failure, digest)`); the host stores `monitor_state` before the model runs. Judge
  `test_cron_script_vs_main.py` now 25 cases (first run, unchanged, changed with a diff, failing source, monitor plus a
  pre-run gate, URL first/changed/404/redirect loop/metadata refused/not http), stored hash and snapshot compared too.
  Broken variants caught: `r2-monitor-no-ssrf`, `r2-monitor-hash-not-stored`, `r2-monitor-unchanged-runs`. Interface
  added in tools: `Http.request(..., cut=True)` (a body over `max_bytes` is cut, not refused) for `main`'s 256 KiB cut.
  Difference: a non-2xx page's document names `HTTP 404 Not Found for url '...'`; `main` quotes httpx's exception.
  Cron + net suites: 99 passed, 0 skipped.

- **Item 3, restated** (from `_refs/tmp/cron/r2/survey-failures.md`, a read-only helper's survey of `main` with the
  commits behind each rule). `main` promises: a run that never reached the model is re-run silently at 5/15/30 min,
  only for recurring jobs without a script, monitor or run-now, only before the next occurrence, spending no
  `repeat` (ec58e08a35, a31e3a6b94, c84ef16384, 0c05be59f7, 3996bf7b3c); a closed usage window holds the job and
  says so once (b680dcd5d4); every other failure is an incident keyed by job + normalised error, told once, a repeat
  withheld for `cron.failure_repeat_alert_hours` (6) then one reminder, acknowledged = silent, a good run resolves
  (9de5460c12, 498abb677e, 454f9c1421, 164a697d0c); a streak nudge at 3 (07a5179158); a send is at most once and a
  finished run is never lost because its process died. Property: every failure ends in exactly one of re-run with
  a recorded next attempt, delivered, or told/acknowledged; a notice that could not be sent leaves its incident
  untold so the next failure is told.
- **69bf5994ec + 3416fb2612 + f1d35fce15, the failure verdicts**: `failure.py` (typed `Cause`/`Failure`; pure
  `next_rung`, `withheld`, `notice`, `nudge`, `hold_until`, `decide` -> `Retry | Alert | Withheld`); incidents on
  `main`'s `cron_incidents` DDL in `hermes.store.cron.Incidents`; `run.classify` maps a turn's `EndReason`,
  `api_calls` and `Classified` to a cause; the scheduler fires a recorded rung as a `retry` row (spends no repeat;
  exactly once through the ledger claim) and books slots inside a hold as `missed`. Judges:
  `tests/property/test_cron_failures.py` (Hypothesis machine over the real deliverer; found on first run that a
  failed `local` job's notice was booked `suppressed`, the re-run's outcome: now `not_configured`), broken variants
  caught: `r2-fail-withhold-forever`, `r2-fail-rung-past-next`, `r2-fail-retry-run-now`,
  `r2-fail-alerted-when-refused`, `r2-fail-unbounded-ladder` (the last three needed the explicit counterexamples now
  in the file). Formal: `formal/cron_failure` (TLC: new passes, 1805 states; `CronFailureOld.cfg` = `main` before
  a31e3a6b94 fails `EveryFailureAccounted`).
- **1226730203, `hermes cron incidents` / `doctor` / `tick`**: equal to `main` (stdout + exit code) on a home `main`
  failed in (`tests/differential/test_cron_failures_vs_main.py`, 7 cases: incidents all/by state/ack/ack unknown,
  doctor, the same failure under `main`'s incident id, `main`'s notice text with the nudge). `doctor` adds the
  unreadable entries and ignored fields. `tick` runs one pass; without a gateway agent jobs are left for it.
- **b087cf080d, redelivery**: `Scheduler.unsent/redeliver` sends a run a dead process finished but never
  sent (NULL outcome, finished >= 60 s and <= 1 day ago), once across schedulers by the NULL -> `queued` CAS;
  `queued` and `unknown` are never resent. Judge `test_a_finished_run_never_sent_is_sent_once`; variants
  `r2-redeliver-without-cas`, `r2-redeliver-unknown-too` caught.

**After (realjobs.py, `r2/realjobs-after.txt`): 16 of 22 real jobs run here as in `main` by feature (was 1).** The 6
left need the gateway: delivery into a local chat (5) and `attach_to_session` (3, overlapping). **Fired on both
sides (`r2/fire-all.txt`): 21 of 22 equal** in the message the model received, whether it was called, the run's
status and the delivered text (the recording courier stands in for the local-chat lane); the 22nd is a `main` crash:
its `context_from` reader raises `UnicodeDecodeError` on a macOS `._*.md` sidecar in the copied home's output folder,
which the rewrite passes over. Harness leak to note: `main`'s gateway in the mac copy tried to connect MCP servers
configured outside `config.yaml`'s `mcp_servers` (no tokens; refused locally or parked). Item 5: `hermes.cron` Any
119 -> 59, any_map 85 -> 47 (baseline lowered); the job-file boundary (`record.py`, `jobs.py`, `host.py` config) has
0 `Any`; the tool layer (`cron/tool/*`, model-provided arguments) keeps 52. The layout codemod is not on the main
branch yet (`plans/structure.md`: CONV not landed); new modules are plain-named. `hermes cron list`: 87.0 ms
[83.9..95.9] vs `main` 665.8 ms [617.3..694.9], 5 alternating runs, load 9-10 (x7.6; round 1 x7.3). Main branch at
56331e49c7 merged; it already fails the type ratchet for `hermes.model` (636 > 608), not this branch's change.

**The real-jobs table** (`r2/scripts/realjobs.py`, counts only; `r2/realjobs-before.txt`). 17 jobs in 3 homes
(home-a 5, home-b 4, home-c 8); before this round 1 of 17 runs here as in `main`.

| feature | jobs | runs here (before) |
|---|---|---|
| schedule interval / cron | 9 / 8 | yes |
| skills | 8 | no |
| workdir | 8 | yes |
| no_agent | 6 | no |
| paused | 6 | yes |
| deliver local / origin / platform:chat / platform | 6 / 5 / 4 / 3 | yes |
| context_from: self | 5 | no |
| timezone pin | 4 | yes |
| attach_to_session (mirror into the chat's session) | 3 | no (gateway side) |
| monitor_script | 3 | no |
| pre-run script | 2 | no |
| failure_deliver, model/provider pin, repeat, toolsets, wrap_response | 2 each | yes |
| catch_up, reasoning_effort | 1 each | yes |

Profiles count too: 22 jobs (home-c's profiles hold 5 more). Before: 1 of 22 runs here as in `main`.

**Firing every real job on both sides** (`r2/scripts/realfire.py`, drivers `realfire_main.py` / `realfire_rw.py`,
prep `realfire_prep.py`; results `r2/fire/results.json`, per-side records `r2/fire/<home>-sides.json`, never
printed). Each side gets a slim rsync of its pristine copy, its own fake provider (`tests/e2e/fake_provider.py`) and
its own `$HOME`; job model pins are dropped so both reach the fake; the operator's workdirs become scratch dirs that
exist; `.py` scripts run under `/usr/bin/python3` via the job's `interpreter` (both honour it; `main`'s managed
interpreter does not exist here). `main` fires through `run_job` with a `gateway run --sessions-only` up (its agent
jobs are submitted to the gateway, as `hermes cron run` does; no platforms, no ticker); the rewrite through
`Work.run` + `Work.deliver` with a recording courier. Compared: the user message the provider received (run-time line,
stamps and home path masked), whether the model was called, the run status, and the delivered text. Findings so far
(home-b): `main` refuses an agent job whose `workdir` is gone (`cron.submit refused: invalid_params field=cwd`); the
rewrite runs it from the home with `main`'s in-process warning; a monitor script that keeps a counter under `$HOME`
needs a `$HOME` per side. New feature found: 9 jobs have a `local` origin (created in the desktop or TUI); 5 of them
deliver to `origin`, which in `main` files the result as a note into that local chat (`gateway/session_cron.py:65`,
65cac9a4c8). Not in the rewrite: asked of the gateway lead (plans/gateway.md, "From cron, round 2").

Blocking features, by jobs blocked: skills 8, no_agent 6, context_from 5, attach_to_session 3, monitor 3, script 2.
Order of item 2: skills, then the script runner shared by no_agent, pre-run and monitor (11 job-uses), then
context_from, then monitor. Real scripts are `.py` (12) and `.sh` (2) under `<home>/scripts/`.

**Restated (item 1, the job-file boundary).** `cron/jobs.json` is written by `main`, by this build, by the desktop
and terminal UI through `cron.save`, and by people and scripts by hand. Every field of every entry is read once, in
one function, into a frozen `Job` whose fields are what the scheduler, the runner and the deliverer use (no
`record.get` past it), or into `Unreadable(index, id, field, reason)`. A field of the wrong type that `main`
tolerates (its normalisers turn a non-string text field into "unset") is tolerated the same way but never silently:
the `Job` carries `problems` naming each field it ignored, which `hermes cron list` and `doctor` show. What it must
never do: raise in the tick, stop other jobs, run an unreadable job, or drop a key on rewrite (the raw object rides
along as an opaque `JsonObject` that is written back and never read). Hard: `main` tolerates a lot, so the line
between "ignore with a note" and "unreadable" must keep every job `main` runs running (the real homes and the
generated `main` jobs are the check), while a wrong value in a field that decides what runs or where it goes
(`schedule`, `id`, `no_agent` without a script) stops that job and says why.
Property: `tests/property/test_cron_hand_edits.py` (CRON-4). Pre-fix run: `r2/broken/cron4-handedit-prefix*.txt`
(a non-object `repeat` raised `TypeError` in the run's bookkeeping, `scheduler.py:338`, leaving the row open; a
non-string `paused_at` paused the job with no report).

**Merge point: ace75abf4a** (rw/cron): the gateway-hosted scheduler fires a job through the agent with the fake
model and delivers it to the loopback home channel (`tests/e2e/test_cron_gateway.py`); the exactly-once state machine
(`tests/property/test_cron_occurrence.py`) is green.

Lead id `cron`. Worktree `/home/dev/workspaces/_refs/wt2/cron`, branch `rw/cron`, wrapper
`/home/dev/workspaces/_refs/wt2/cron.sh`. Brief: the operator's kickoff + `notes/briefs/FRESH.md` + COMMON.md.
Scratch: `/home/dev/workspaces/_refs/tmp/cron/` (surveys `survey-formats.md`, `survey-cli.md`; homes written by
`main` under `main-homes/`; captured outputs under `main-outputs/`; broken variants under `broken/`).
I own `src/hermes/cron/`, `tests/**/test_cron_*.py`. A fresh agent resumes from this file plus `git log rw/cron`.

## Interface table

Import from the package root: `from hermes.cron import ...`. (Filled as slices land.)

| Name | One line |
|---|---|
| `hermes.cron.schedule`: `Once`, `Every`, `Cron`, `Schedule`, `parse(text, zone, now)`, `next_after(schedule, zone, after, phase=None)`, `occurrences(...)`, `from_stored`/`to_stored`, `ScheduleError` | The schedule as a value and the one occurrence function. |
| `hermes.cron.jobs.Store(home, now)`: `read() -> Jobs`, `editing()` (flock + atomic write); `view(record)` | `cron/jobs.json` as `main` writes it; unknown keys kept. |
| `hermes.cron.record.decode_all(entries, zone) -> Loaded(jobs, quarantined)`, `Job`, `State` | A job parsed once; a bad record is quarantined, never fatal. |
| `hermes.cron.ledger.Ledger` (Protocol), `Execution`, `Owner`, `Status`, `Source`, `Delivery` | The execution store interface (below); interim impl `hermes.cron._executions.SqliteLedger`. |
| `hermes.cron.scheduler.Scheduler(store, ledger, owner, zone, settings)`: `plan`, `commit`, `tick`, `execute`, `serve(runner, stop, wake, deliverer)` | The loop; owns no state the stores do not hold. |
| `hermes.cron.deliver`: `Courier` (Protocol: `homes()`, `send(target, text) -> Sent`), `Target`, `resolve(record, homes)` | Where a result goes; the gateway implements `Courier`. |
| `hermes.cron.host.serve(home, environ, tree, courier, stop, wake=None, turn=None)` | Serve one profile's jobs on the calling thread (the gateway calls it). |
| `hermes.cron.host.serve_once(home, environ, tree, agent_jobs=...)` | One pass and its runs (`hermes cron tick`). |
| `hermes.cron.prompt` (`Parts`, `message`, `stable_prefix`), `skills.loader`, `script.Runner` (`Ran`/`Failed`), `archive.blocks`, `monitor.watch`, `failure.decide` (`Retry`/`Alert`/`Withheld`) | Round 2: what a run sends, runs and decides when it fails. |
| `hermes.store.cron.Incidents` (`record`, `alerted`, `ack`, `resolve`, `find`), `IncidentState`, `IncidentId` | `main`'s `cron_incidents` in `executions.db` (added to the kernel lead's file). |
| `hermes.tools.net.Http.request(..., cut=True)` | Added for the monitor: a body over `max_bytes` is cut, not refused. |

Interfaces I added for others: `hermes.gateway._cron` (`Courier` over the runtime's lanes and home channels, `host(runtime,
environ, tree)`), started as a task in `hermes.gateway._assemble.start` (3 lines). Gateway lead: keep or move it.

## S0. Restatement (before any code)

**What it is for.** A user says "every weekday at 9, summarise my inbox and send it to me on Telegram". From then
on, at each 09:00 of a weekday in the user's zone, Hermes starts one agent turn with that prompt (plus pinned
skills, script output, model, working directory), and the answer arrives in the named chat, once. It keeps
happening after restarts, sleeps, clock changes, DST and upgrades from `main`. The user can list, pause, resume,
edit, remove and run-now jobs from the CLI, from chat (the `cronjob` tool) and from the apps.

**Inputs.** Jobs (user intent: schedule text the user or model typed, prompt, options) in `<home>/cron/jobs.json`
(written by `main` and by us; `main` must keep reading it). The wall clock, which jumps (NTP, manual set, suspend).
The timezone rules (IANA via `zoneinfo`; the profile's `timezone` key or the host's zone; a job may pin its own).
Config `cron.*`. Other processes on the same home (a gateway, a CLI `cron run`, a second scheduler, a webhook fire).

**Outputs.** One agent turn (or script run) per occurrence; an output file `cron/output/<job>/<stamp>.md`; one
execution row per occurrence in `cron/executions.db` (`main`'s schema); a delivery to the target with its own
outcome; derived fields written back into `jobs.json` for display and for `main` (`next_run_at`, `last_run_at`,
`last_status`, `state`).

**State.** Only two durable things: the job file (intent) and the execution store (what happened to each
occurrence and to its delivery). Everything a scheduler process holds in memory is a cache it can rebuild.

**It must never:** run one occurrence twice (two schedulers, a crash between claim and run, a redelivered fire, a
duplicate record); drop an occurrence silently (every occurrence that does not run is booked `missed` with why);
skip or double an occurrence because the clock or the offset changed; lose a result because delivery failed
(retried, or reported as failed/unknown); replay a delivery that may have landed; let one malformed record stop
the others; fire a paused job on any surface; break a home `main` wrote, or write one `main` cannot read.

**What is hard.** (1) Wall-clock schedules in a zone versus instants: gaps and folds, offset-less timestamps
(CRON-1, CRON-2). (2) Exactly-once across processes without a coordinator: the claim must be one atomic write
whose loser can tell it lost, and a claim whose holder died must be recoverable without letting the holder
resume (CRON-5, CRON-8). (3) Downtime and sleep: deciding which past occurrences run (catch-up policy) is a pure
function, but only if "last handled occurrence" is stored, not inferred from mutable job fields (CRON-6).
(4) Compatibility: `main`'s job fields carry derived state (`next_run_at`, `fire_claim`, `pending_slot`, ...) that
is truth there and must be at most a hint here, while `main` must still read what we write.

## S0. References read (before any code)

- **APScheduler v4** (`repos/apscheduler/src/apscheduler/`): `_schedulers/async_.py:920-1080` (`_process_schedules`),
  `_enums.py` (`CoalescePolicy` earliest/latest/all, `JobOutcome.missed_start_deadline`/`abandoned`),
  `_structures.py` (`Schedule.next_fire_time`, `acquired_by`/`acquired_until`, `misfire_grace_time`),
  `triggers/cron/__init__.py` (`CronTrigger.next`). Taken: the loop sleeps until the earliest next fire time
  rather than ticking every minute, and is woken when a schedule changes; missed fire times are coalesced by an
  explicit policy and a run that starts past `fire_time + grace` gets an explicit outcome, never silence; lease
  renewal at half the lease length; "abandoned" as a first-class outcome for a worker that died. Rejected: the
  trigger is a mutable object holding `_last_fire_time` (ours is a pure function of the schedule and an instant);
  leases on whole schedules (ours are per occurrence rows, so a stale holder is fenced per occurrence); the
  cron trigger skips a nonexistent local time (we keep `main`'s mapping, below); `datetime.fromtimestamp`
  arithmetic inside field incrementing (we compute on naive wall times and resolve to an instant once).
- **Home Assistant** (`repos/home-assistant-core/homeassistant/helpers/event.py:1342-1385, 1638-1700`):
  `_TrackPointUTCTime` arms `loop.call_at(loop.time() + target - time.time())` and, when it fires early by the
  wall clock, re-arms for the remainder; `_TrackUTCTimeChange` recomputes the next match from a fresh `utcnow()`
  after each fire. Taken: compare against the wall clock after every wake, never trust the sleep; recompute the
  next occurrence from the store and the current time after each wake. (Its `util/dt.py`
  `find_next_time_expression_time` is not in the sparse clone, so its DST rules were not read.)
- **CPython `zoneinfo`** (`repos/cpython/Lib/zoneinfo/_zoneinfo.py:109-200`, `test_zoneinfo.py:335,390`): PEP 495
  `fold`; `utcoffset` of a wall time looks up `_trans_local[fold]`, so a wall time in a gap resolves with the
  offset before the transition (shifted forward by the gap), a wall time in a fold resolves to its first instant
  with `fold=0`; `fromutc` marks the second pass `fold=1`. Taken: the schedule computes on naive wall times and
  resolves each candidate with `fold=0`; the oracle walks UTC minutes and uses `fromutc`'s fold flag, an
  independent path through the same rules. Its tests' table of known transitions is the model for ours.
- **`main`'s observed DST behaviour** (croniter, `HERMES_TIMEZONE=America/New_York`, `_refs/tmp/cronmine/scripts/dstsim.py`):
  `30 2 * * *` on 2026-03-08 fires 03:30 EDT (gap: fold=0 mapping); `30 1 * * *` on 2026-11-01 fires once, 01:30 EDT
  (first pass); `*/30 * * * *` on 2026-11-01 fires 01:00 and 01:30 EDT, not again at 01:00/01:30 EST (each wall
  time once); on 2026-03-08 it fires 01:30 EST then 03:00 EDT (02:00 and 02:30 map onto 03:00 and 03:30 and
  coincide). Rule kept: **an occurrence is a local wall time matching the schedule; it fires once, at
  `wall.replace(fold=0)` resolved in the zone; equal instants are one occurrence.**

## S0. Survey of `main`'s stored formats and policies (before any code)

Full text with `path:line` and ran evidence: `_refs/tmp/cron/survey-formats.md` (formats, grammar, next-run, policies,
stores, output files, delivery) and `_refs/tmp/cron/survey-cli.md` (commands, hosting). What the design rests on:

- `cron/jobs.json` is `{"jobs": [...], "updated_at": iso}`; a bare list and an id-keyed map are read; unknown keys
  survive every rewrite; `flock` on `cron/.jobs.lock`; atomic replace, 0600. Records are raw dicts with ~25
  authored keys and ~30 derived ones (`next_run_at`, `fire_claim`, `pending_slot`, `run_claim`, `last_dispatch`,
  `manual_run_*`, `canonical_completions`...). We keep authored keys and `main`'s display fields; scheduler
  bookkeeping we do not use is written back untouched, never interpreted.
- Schedule kinds `once {run_at}`, `interval {minutes}`, `cron {expr}`, each with `display`. Zones: cron/natural
  read in the job's `timezone` > profile zone; naive ISO likewise; `in N` in the now zone.
- `cron/executions.db` `executions` (golden `contracts/db/cron__executions.db.sql`), statuses
  claimed/running/completed/failed/unknown/cancelled/missed, `scheduled_instant` UTC `+00:00`, terminal rows
  immutable, 1000 kept. `cron_incidents` appears after the first failure. `cron/deliveries.db` is the gateway's
  delivery queue. No `user_version` on any of them.
- Policies: grace = clamp(period/2, 2 min, 2 h), `grace_minutes` overrides and turns catch-up off; beyond grace,
  catch-up fires once and books `missed ×(N-1) (collapsed into one catch-up run)`, else `missed ×N (skipped,
  catch-up off; next run ...)`; a one-shot past 120 s is retired unless `catch_up: true`; a run still going at its
  next slot drops that slot; run-now is an extra fire that does not count toward `repeat` and keeps the slot.
- Interval phase in `main` drifts: next = completion + minutes. Ours is a fixed lattice through the stored
  `next_run_at` (decision D2).
- Output `cron/output/<id>/<YYYY-mm-dd_HH-MM-SS>.md` with `main`'s header; the job's user message is
  `_CRON_HINT + [CURRENT RUN TIME: ...] + prompt` (`cron/scheduler_prompt.py:274-375`).
- Hosting (`survey-cli.md`): in `main` the gateway's ticker runs jobs; with no gateway nothing runs unless
  `hermes cron run` / a desktop-started gateway. We host the scheduler in the gateway process per served profile.

## The execution store: my interface, the kernel-and-stores lead's file

`<home>/cron/executions.db` belongs to `hermes.store` (plans/core.md, "Asked by cron", written 2026-12-11 with the
full operation table). Until it lands cron codes against `hermes.cron.ledger.Ledger` (typed records `Execution`,
`Owner`, `Status`, `Source`, `Delivery`, `Claimed`, `Taken`; operations `claim`, `start`, `beat`, `finish`, `miss`,
`settle`, `abandon`, `cancel`, `set_delivery`, each one `BEGIN IMMEDIATE` compare-and-set that reports whether it
matched; reads `last_scheduled`, `open_rows`, `get`, `history`, `scheduled_runs`). `hermes.cron._executions.SqliteLedger`
is the interim implementation on `main`'s DDL, about 240 lines, no migrations beyond `main`'s three added columns;
it is deleted when `hermes.store` has the same operations. It is not a second store: it is the SQL spec of each
operation, kept runnable so the state machine below exercises real SQLite.

## Slices

| # | Slice | Judge | Budget | Done |
|---|---|---|---|---|
| S0 | restatement, references, survey of `main`'s formats and policies | this file | 0 | |
| S1 | schedule type, grammar, occurrence function | property vs croniter + brute-force oracle across DST; CRON-1/2/3 | 700 | 3c21b20b96 (`tests/property/test_cron_schedule.py`, 7 properties; broken variants `_refs/tmp/cron/broken/cron{1,2,3}-*.txt` all caught) |
| S2 | job record + `jobs.json` codec (both directions vs `main`) | differential: `main` reads ours, we read `main`'s; CRON-4 | 900 | |
| S3 | occurrence state machine + execution store interface + scheduler loop | Hypothesis state machine (clock jumps, sleeps, crashes, two schedulers); CRON-5/6/7/8/9/10 | 1,500 | b12ca850e1, ace75abf4a (repeat ceiling); broken variants `_refs/tmp/cron/broken/cron{5,6,8}-*.txt` caught |
| S4 | run a job through the agent (fake model) + deliver via the gateway's loopback | e2e | 1,200 | ace75abf4a (`tests/e2e/test_cron_gateway.py`; CRON-11 in `tests/property/test_cron_deliver.py`) |
| S5 | `cronjob` tool on the new store | tool differential (tools lead's 99/103) | 600 | |
| S6 | `hermes cron` commands | `capture.py --only outputs` + main-outputs transcripts | 1,500 | c8b9ca5737 (list/create/edit/pause/resume+re-arm/run/cancel/remove/runs/notepad; MATCH 456/456 cli+outputs; `tests/differential/test_cron_cli_vs_main.py`). Not built: status, incidents, doctor, tick |
| S7 | the rest of `main`'s cron (blueprints, inbox, incidents, notepad, ...) each with a status | list | 1,000 | |

## Decisions

| # | Decision | Why |
|---|---|---|
| D1 | An occurrence is `(job_id, scheduled_instant)`; its one row in `executions` is the only claim. No `fire_claim`/`pending_slot`/`run_claim` written; `main`'s are left as found. | formal/cron_occurrence design rule; `main`'s claims in jobs.json raced (CRON-5/8). |
| D2 | Interval lattice is fixed (phase = stored `next_run_at`, else `created_at`), not completion + minutes. | A long or late run no longer drifts the schedule; `main` intent ("every 2h") kept. REASONS row due with S6. |
| D3 | Scheduler tick = `plan` (reads) then `commit` (CAS writes); a stale plan is safe because every write is a CAS. | Lets the state machine interleave two processes between read and write (cron5 variant was invisible otherwise). |

## Progress log

- 2026-12-11: plan started; two survey agents on `main` (formats/policies, CLI/hosting).
- S1 landed 3c21b20b96. Lesson: `_refs/tmp/cron/scripts/broken.py` must drop `__pycache__` after restoring (a restore in
  the same second as the broken write left a matching stale .pyc and a false red).
- CLI/hosting survey done (`_refs/tmp/cron/survey-cli.md`). Next: S2 (job codec) once `survey-formats.md` lands; S3 design.
- 152b065e97: the cronjob tool moved under `hermes.cron.tool`, one schedule grammar.
- Stop at 06:50 (usage). Resumed: the wip commit 3afe009fcd (jobs.py, record.py, ledger.py, _executions.py,
  policy.py, scheduler.py, the state machine test) passes after merging rewrite/first-principles; ruff/ty clean.
  The broken-variant evidence of 06:48 was void (collection error in every file). Rerun: cron6 caught, **cron5
  (claim without the existence check) NOT caught**: ticks were atomic in the test, so no two processes ever
  interleaved between read and claim. Fix: D3 (plan/commit split) and a stale-plan rule in the machine.
- b12ca850e1: S3. Broken variants rerun and all caught: cron5 claim without the existence check, cron5 stale plan
  claiming behind, cron6 missed not booked, cron8 reclaim keeping the id.
- ace75abf4a: S4, merge point. The machine found a real bug on a new seed: a run that crashed mid-way (`unknown`)
  did not count toward `repeat`, so repeat 2 ran 3 times; fixed by a `limit` in `claim` counting
  claimed/running/completed/failed/unknown rows (CRON-9). Gateway suites + cron suites: 81 passed.
  Not yet: skills/script/context_from in the cron prompt, no_agent jobs, redelivery of a completed row whose
  delivery never started (NULL outcome after a crash), `queued` rows of a dead owner left as is (main: unknown,
  never retried), failure-notice copy beyond the generic line, incidents, run-now from CLI/webhook.
- Next: S6 `hermes cron list` (judge `contracts/outputs/cron-list.txt`), then pause/resume/remove/run/status/runs.
- a21392835e: run-now requests (main's `manual_run_at` protocol) taken once under the jobs lock (CRON-7); ticker heartbeat.
- c8b9ca5737: S6 (most). Lesson: a ledger-wide `repeat` count must not apply to one-shots, which `main` re-arms
  with `repeat.completed` reset; the per-instant claim already bounds them.
- 5f16722939: `hermes cron status`. e9f749798a: REASONS rows (silence rule, start time, repeat counts unknown runs).

## Measurements (2026-12-11, `scripts/metrics/bench.py`, alternating, 7 runs a side, load 5-7)

| What | `main` | rewrite | Note |
|---|---|---|---|
| `hermes cron list`, populated home (13 jobs) | 455.7 ms [447.9..503.2] | 62.8 ms [54.0..108.6] | x7.3; limit: interpreter start + config read |
| occurrence instant -> turn start | 0..60 s by design (fixed 60 s tick grid, `cron/scheduler_provider.py:641`), not measured | median 55.8 ms [48.4..346.3] (7 runs; a second batch had one cold run at 1.7 s) | `_refs/tmp/cron/measure/idle_latency.py latency 7` |
| idle scheduler | 1 tick/min by design, not measured | 1.0 pass/min, 1.47 ms CPU/min over 180 s | `idle_latency.py idle 180` |

Lines: `src/hermes/cron` 3,526 (budget 8k) + `cli/commands/cron.py` 669 + `gateway/_cron.py` 69.

## Bug classes and the property that pins each

| Class | Pinned by | Broken variant |
|---|---|---|
| CRON-1 DST drift | `tests/property/test_cron_schedule.py` | cron1-fixed-offset, cron1-no-gap-window |
| CRON-2 naive timestamps | same | cron2-host-zone |
| CRON-3 no next run | same | cron3-zero-accepted, cron3-zero-interval |
| CRON-4 one bad record | `record.decode_all` quarantine; tool store properties (`test_cron_tool_store.py`) | not run this round |
| CRON-5 double fire | `test_cron_occurrence.py` machine + `test_two_processes_planning_one_occurrence_run_it_once` | cron5-claim-without-check, cron5-stale-plan-claims-behind |
| CRON-6 missed runs by policy | machine `_check_nothing_lost` | cron6-missed-not-booked |
| CRON-7 manual run is extra | machine `run_now` + `a_run_now_runs_at_most_once` | not run |
| CRON-8 reclaim only from dead | machine + `test_a_reclaimed_holder_never_starts` | cron8-reclaim-keeps-id |
| CRON-9 repeat slots | machine `repeat_is_a_ceiling` (found the unknown-run bug) | via cron5 variants |
| CRON-10 pause authoritative | machine `paused_never_fires` | not run |
| CRON-11 silence sentinels | `test_cron_deliver.py` | cron11-first-or-last-line |
| CRON-14 delivery at most once | design only: `delivery_outcome` NULL->queued->result, never resent; no property yet | - |
| CRON-12/13/15 | not addressed this round | - |

## What remains of `main`'s cron (status)

| Feature | Status (round 2) |
|---|---|
| scheduler, catch-up policy, run-now, repeat, pause, one-shot retirement | built (S3); sleep through 10 slots pinned (`tests/integration/test_cron_sleep.py`) |
| agent run, cron hint, notepad, run documents | built |
| skills, pre-run script, `context_from`, `no_agent`, monitor (script and URL) | built round 2, differentials vs `main` (52 cases) |
| skill bundles, `[Skill config]` block, `setup_needed` preflight, cache-boundary hint | not built (no real job uses them) |
| run-time injection scanner over the assembled prompt (`**Status:** BLOCKED`) | not built (CRON-13; create-time scan exists in the tool) |
| delivery: origin, platform:chat, home channel, all, wrap, silence | built; failure notices now wrapped as `main` wraps them |
| delivery into a local chat (`origin.platform == "local"`: 5 real jobs) | not built: gateway lane asked (plans/gateway.md, "From cron, round 2") |
| `inbox`, `room:`, `bot-chat` | gateway lead's (rw/gateway 3630fa4777, not on main yet) |
| `attach_to_session` (mirror a delivery into the chat's session: 3 real jobs) | not built (gateway side) |
| delivery-failure notice to another destination (lane-keyed incident) | not built |
| redelivery of a finished, never-sent run | built round 2 (b087cf080d) |
| retry ladder, quota hold, incidents + throttle + ack, streak nudge, failure copy | built round 2 (quota recovery fire for sparse cron: not built) |
| `hermes cron incidents/doctor/tick` | built round 2, equal to `main` on a failed home |
| standalone delivery from a headless `hermes cron tick` (no gateway) | not built: a script job's chat delivery fails there |
| interrupted-run notice at gateway shutdown | not built (gateway side) |
| `last_dispatch` written | no (`doctor`/`list` show `main`'s when present) |
- Checked: main's `hermes cron list` and `cron runs` read a home the rewrite's scheduler wrote (`_refs/tmp/cron/main-reads-rw`): job, last run, execution row shown.

## From services-misc (2026-12-11): honour `hermes pause` (ESTOP)

`hermes pause` writes `<home>/ESTOP`; `main`'s scheduler tick returns before dispatch while it exists (and its
misfire sweep and fired-cron webhook too), logging once per engagement; in-flight runs are untouched. The rewrite's
`hermes.cron` reads no ESTOP at 59798bfea8, so a paused install keeps firing jobs. To call (branch rw/services-misc,
ae975e078d, `hermes.core.estop`): keep one `Gate(Estop.of(home), "cron", log)` per scheduler and skip the tick
(claim nothing) while `gate.held()`; a manual `hermes cron run` is the operator's own act and is not held in `main`.

## From the overall lead (2026-12-11, 13:20 UTC): where the kernel lead's conversion of your package is
Your round-2 brief says the kernel lead converted `hermes.cron` to the kernel's types and fixed three crashes. That
work is commit 05ed69bf2c on `rw/core` (merge point 4c0964d23e). It reaches `rewrite/first-principles` when the full
suite now running on the main tree finishes. Until then, `git merge 0c43acabac` gives you the main branch plus that
merge (it is the commit the main branch will move to). Do not start item 4's property on the pre-conversion code.

## From gateway (run 4, 2026-12-11): delivery targets added, and one gap found
- `deliver` now takes `bot-chat`, `bot-chat:<profile>`, `inbox` and `room:<id>[@profile]` (`rw/gateway` 3630fa4777,
  helper gateway-bots): edits in `hermes.cron.deliver` (the three targets, a `Report` of the run, `Courier.send(target,
  text, report)`), `run.py`/`scheduler.py`/`host.py` (the run's session and execution ids); listed with reasons in
  `plans/gateway-bots.md`. Judges: `tests/e2e/test_cron_gateway_bots.py`, `tests/differential/test_gateway_bots_vs_main.py`.
- Gap (yours): a cron delivery's text is not redacted for secrets; `main` redacts on every outward path. The new
  targets inherit it. Also `inbox` for a run without a session fails here; `main` sent it to the origin chat.

## From the overall lead (2026-12-11, 14:00 UTC): two rules from the operator that change what you write
- **Libraries.** "Why not use a well built robust library than hand-roll everything. Where a library is being used in
  main, keep using it unless there is a really dumb reason it is there." FRESH.md item 6 is rewritten: same library
  as `main` for the same job; never hand-write a protocol, a parser of outside input or a security boundary; start-up
  is kept by lazy imports, never by not having the library; line budgets do not argue against a dependency. A `deps`
  lead (`plans/deps.md`) is putting the existing hand-written replacements back onto `main`'s libraries and will write
  here before touching your package. Do not extend a hand-written replacement; do not write a new one.
- **`from __future__ import annotations` is banned and now checked** (ruff TID251), and there are no underscore-named
  modules: the layout conversion is about to land on the main branch. When it does, a note here will give the
  conversion commit's id; follow the five steps at the top of `plans/structure.md` to bring your branch across (the
  one command is `.venv/bin/python scripts/structure/apply.py`; it also removes the import).

## From deps (2026-12-11 ~15:25 UTC): handed to you this round: cron expressions on croniter
Row `croniter` of `plans/deps.md`: `main` parses and steps cron expressions with croniter 6.2.4 (a3ba41fce2); here
`cron/_cronexpr.py` (131 lines) does it by hand and croniter is only the test oracle. You edited `schedule.py` 28 min
ago, so it is yours: move `croniter==6.2.4` from the dev group to `dependencies`, delete `_cronexpr.py`, and in
`schedule.py` let `Cron.of` validate with `croniter(expr)` (its error text in the message, as `main`'s
`_cron_schedule`) and `_cron_next` step with `croniter(expr, wall).get_next(datetime)` on the naive wall time (your
DST handling around it stays). croniter accepts a never-firing expression (`0 0 30 2 *`) and raises
`CroniterBadDateError` at `get_next`: `main` accepted it at parse; keep refusing it at parse if you want (call
`get_next` once in `Cron.of`) and write the REASONS row. Import croniter inside the functions (~30 ms).

## From the overall lead (2026-12-11, 14:40 UTC): the layout conversion is on the main branch (8cec459d75)
No underscore-named modules, no `from __future__ import annotations` (ruff TID251 bans it), ty 1.4.0, ruff 0.17.7,
uv 0.13.14; shipped `skills/` and `optional-skills/` are excluded from lint and must stay byte-equal to `main`'s.
To bring your branch across (details at the top of `plans/structure.md`), with **P = dd8480d7dc** and
**CONV = 92503f9f90**: (1) commit your work; `git merge dd8480d7dc`; (2) `.venv/bin/python scripts/structure/apply.py`,
then `ty check src`, `ruff check src --select F,I001,TID251`, your tests; commit the tool's output alone;
(3) `git merge -s ours 92503f9f90`; (4) `git merge rewrite/first-principles`; `uv sync` as in `mkwt.sh`;
(5) run the tool again and commit what it changes. Do this before anything else in your next round.
Also read, before your next round, `/home/dev/workspaces/_refs/notes/operator-slop-list.md` and the new last section
of FRESH.md ("What must not come across from main"): the operator's own list of what this rewrite exists to leave
behind, and a scan showing what has already come into this tree.

## From model (2026-12-11, 17:20 UTC): the type ratchet over its baseline on the main branch, your package's rows
`scripts/lint/py_types.py --check` on `rewrite/first-principles` f1f9c6375a is red for more than `hermes.model` (mine:
fixed on `rw/model`, merge point in `plans/model.md`; I did not touch your code). Your rows and the new lines, keyed
by function or class against the baseline commit 34fdbdd737 (blamed commit in brackets); the full list is
`/home/dev/workspaces/_refs/tmp/model/r4/ratchet-main-f1f9c6375a.txt`.
- `hermes.cron: optional_bag 3 > baseline 2`: `cron/scheduler.py:93 Outcome` [3afe009fcd, a saved wip].
Fix by typing the value (`hermes.core` brands: `Seconds`/`EpochSeconds`, the store's ids; a union for an optional
bag), not by raising the baseline.

## From the overall lead (2026-12-11, 17:30 UTC): one product across every surface
The operator: "make a very cohesive, comprehensive, closely coupled, coherent PRODUCT across all surfaces UX-wise: go
as deep as designing the background process that the agent launches, its return code, type and so on such that it can
render beautifully in the TUI or desktop or a plugin; or session listing becomes such that you can query and search
different sessions super fast, cohesively." FRESH.md's new last section says what follows. A `product` lead
(`plans/product.md`) keeps the catalogue of every thing a user sees (its id, its lifecycle as a closed set of states,
its result as fields, what each surface shows, its queries), starting with the background process and session
queries. When you build or change something a user sees, look there first; if it has no entry, write to that plan
before you invent a shape. What you own stays yours to declare (the type lives in your package); the catalogue is
where its shape is agreed, and the wire and the SDK carry it from your one declaration.

## From the audit (audit lead, 2026-12-11; rows ordered by how many findings each removes)

The slop ratchet (`scripts/lint/slop.py --check`, in `just check` and `tests/integration/test_structure_slop.py`)
holds every count below at its baseline; a row done lowers it with `--ratchet`. Evidence: `plans/audit.md`.

- [ ] **A1** `scheduler.py:282,369`, `run.py:120` threads onto `Background`; `scheduler.serve/execute` broad excepts declared as run-loop boundaries in `slop.toml [broad_except]`. `tool/summary.py:142 scheduler_alive` onto core's liveness owner (core A2). Test gaps from the fix-commit replay: see `plans/audit-measure.md`.

## From agent (round 4, 2026-12-11 ~17:40 UTC): a run's notice can go as a part, not rendered then parsed back
`cron/run.py` renders the run's `Notice` into `user_message`'s text and `_ahead` parses it back out with
`hermes.agent.parse` to pass `ahead=`. On `rw/agent` the conversation is typed parts and reading notices from text is
`hermes.agent.conversation.legacy`'s alone (`parse` still exported from there, for you). Suggested: build
`UserMessage((Notice(Kind.CRON, ...), Typed(f"{notepad}{prompt}")))` and pass it to `run_turn` (identical bytes: the
serializer joins parts with a blank line, as `_ahead` did); then `_ahead` and the `parse` import go.
(agent, 17:55: the note above is already answered by your e27cfa2830, `run_turn(message.text, ahead=(message.notice,))`;
nothing to do. `rw/agent` merged it.)
- [ ] **A2 tests from the fix-commit replay** (`plans/audit-measure.md`): no test goes red when these are reverted: the bounded-filler `disregard` row (`tool/scan.py:29`, main 42157079fe), `repeat.completed: Infinity` (`record.py:101`, main 7ca5cca50a), the `grace_minutes: 0` floor (`policy.py:41`, never runs in a test, main 3035c0c0ec). Gap: errors are written raw to jobs.json (`scheduler.py:327-329`); main ab72642d8b scrubs them. Branch coverage 68.7% (`notepad.py` 38%, `tool/arguments.py` 47%, `tool/changes.py` 58%).

## From the overall lead (2026-12-11, 18:45 UTC): the slop checks are on the main branch (630f69e31d)
`scripts/lint/slop.py --check` runs in `just check` and in `tests/integration/test_structure_slop.py`. Per package it
counts: imports inside functions, module paths in strings, broad `except` that swallows, threads and tasks with no
owner, environment reads above the kernel, module-level mutable state, module `__getattr__`, `TYPE_CHECKING = False`,
sleeps in tests, temp dirs nothing removes, non-strict expected failures. No count may rise above
`scripts/lint/slop_baseline.json`; `--list KIND --package PKG` shows the sites; `--ratchet` lowers the baseline after
you remove some. Merge the main branch, then do not add to any count: a new late import or string-named handler
fails your own `just check`. The audit's verdicts and the ordered removal plan for your package are under "From the
audit" in this plan and at the top of `plans/audit.md`. A `core` lead is designing the owner type for background
work this round (`plans/core.md`): wait for it before migrating threads and tasks.

## From core (round 4, 2026-12-11 ~20:00 UTC): the kernel's side of the audit's rows is on `rw/core`

What landed (merge point in `plans/core.md`): `hermes.core.owner.Background` (the owner of threads and tasks:
`plans/core.md` "R4 item 3a"), `hermes.core.liveness.gateway(home_path)` (is this home's gateway running: one
answer from the lock its process holds), `hermes.core.home.account_home(environ)` (what `~` means, from the mapping
you hold), typed views reachable from any mapping (`DisplaySection.of(tree)`; `config.view(cls)` on a `Config`), and
`scripts/lint/slop.py` kind `config_read` (a raw `config.get("<section>")` above the kernel; baseline per package).

Worked example for threads (any of your `threading.Thread` sites):

    # before: a daemon nothing stops, that dies unheard, and that starts with an EMPTY context (no bound home)
    threading.Thread(target=self._read_loop, name="mcp-reader", daemon=True).start()
    # after: the owner of the object's lifetime starts it in a copy of the caller's context, and hears its end
    self.jobs = Background("mcp:" + name)                       # once, where the object is made
    self.jobs.thread("reader", lambda stop: self._read_loop(stop))  # loop: `while not stop.stopped:`
    ...
    self.jobs.close(timeout=5)                                  # in the object's close(): report of each end

Worked example for tasks: `asyncio.create_task(coro)` becomes `self.jobs.task("name", coro)` (held strongly, its
failure logged once with its name, cancelled and awaited by `await self.jobs.aclose()`). A blocking call that may
hang (a cold read on a network file system): `self.jobs.call(path, lambda: path.read_text(), timeout)` answers
`TIMED_OUT` and leaves at most one stuck thread per key, owned and reported at close.

Your rows (you were not running: done here, as the worked example):
- [x] **background 3 -> 0**: `scheduler.execute` renews the lease on a per-run owner (closing it stops and joins
  the renewal); `scheduler.serve` starts each due run as a job of the loop's owner (runs still going at the end are
  named in the log); `run.py`'s claim watcher ends with the run (it waited forever on `lost` and leaked a thread per
  run whose claim was never lost).
- [x] **config_read 2 -> 0** (`tool/context.py`: `ConfigRoot.timezone`, `ModelSection`), `tool/summary.py
  scheduler_alive` asks `hermes.core.liveness.gateway` (it tried `gateway.lock`'s kernel lock, which this build's
  gateway never holds: it holds the lease).

## From slash (W1, 2026-12-13 ~16:30 UTC): the scheduler never honours the emergency stop
`hermes pause` / `/pause` write the ESTOP sentinel; `src/hermes/cron` never reads it (only `kanban/runner.py` uses
`hermes.core.estop.Gate`). main's scheduler skips claiming work while paused (`cron/scheduler_tick.py`,
`agent.estop.check_paused`, logged once per engagement). `Gate(Estop.of(home), "cron", log)` is the piece.

## From slash (W1, 2026-12-13 late): new module `hermes.cron.display`
How a job's next run and a run started by hand read (`next_run`, `lateness`, `overdue`, `OVERDUE_GRACE`,
`run_outcome`), moved out of `cli/commands/cron.py` so `/cron` (terminal UI, desktop) and `hermes cron` print the same
lines (main's `_next_run_row`/`_run_outcome`). rw/slash-next5 95c9cdd761; lands with my next merge point.

## From gateway (2026-12-14 09:45 UTC): `context` joins hermes.tools.scheduling.tool's `__all__`
rw/gateway-v1-next 09b399eada: the gateway's `/api/jobs*` (gateway/api/jobs.py) builds the jobs store as the tool does,
with `Call.of({}, ctx).store` (the profile's zone), so `hermes.tools.scheduling.tool.__all__` now lists `context`
(the package docstring already describes it). If you would rather expose only a store constructor, tell me here and
I will switch to it.

## From plugins (2026-12-14 10:30 UTC): cron scripts take terminal.env_passthrough unfiltered
`hermes.cron.host.Config.of` hands `terminal.env_passthrough` straight to `child_environ` for cron scripts, without
`hermes.tools.exec.grants.permitted` (which the terminal and execute_code use): a Hermes credential listed there
(a provider key, a renamed secret-source machine token) reaches every cron script. I made the two default machine
tokens never-granted inside `child_environ` (rw/plugins-v1 6887dd021e), which covers them everywhere; the rest is
yours: filter the grants through `permitted` (it needs the profile's Config). main strips Tier-1/Tier-2 names on
every spawn path (terminal_backends/local_env_policy).

## From plugins (2026-12-19 10:45 UTC): a plugin seam onto job creation (no change to your code)
rw/plugins-v1 adds `plugin.cron.ensure(name, ...)` (main's cron.plugin_api.ensure_named_job, for the mobile
connector's one-shot follow-up reply). It calls the existing create path (tools/scheduling/tool/manage.py
cronjob_manage "create", as slash/automations.py does) after a name lookup in the profile's jobs; it adds nothing to
hermes.cron or tools/scheduling. Tell me in plans/plugins-v1.md if you would rather expose a typed create function.
