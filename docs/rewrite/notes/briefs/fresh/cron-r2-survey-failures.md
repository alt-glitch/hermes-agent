Read /home/dev/.claude/skills/poteto-mode/worker.md before anything else.

You are a read-only survey helper for the cron lead of the Hermes rewrite. Read
/home/dev/workspaces/_refs/notes/briefs/COMMON.md (rules; you write nothing in any repository).

Goal: write `/home/dev/workspaces/_refs/tmp/cron/r2/survey-failures.md`: what `main` (the frozen original at
`/home/dev/workspaces/_refs/hermes-baseline`, commit 770108ef16) PROMISES a user when a scheduled job goes wrong,
with `path:line` for every claim and, above all, the commit ids and messages that explain why each behaviour exists
(this area was rewritten more than once; the reasons are the requirements). Use `git log -S'<string>'`,
`git log --follow`, `git log -L`, `git blame` in that checkout; `gh` is not needed. Write the file incrementally.
You may run `main` only through `/home/dev/workspaces/_refs/b.sh` with `BENCH_HOME` under
`/home/dev/workspaces/_refs/tmp/cron/r2/survey-homes/f*`. Never read `_refs/hermes-homes/`.

Sections, each with: the user-visible promise in one paragraph; the state it keeps (which fields in jobs.json,
which tables/columns in `cron/executions.db` and `cron/deliveries.db`, exact DDL); the transitions (as a table:
state, event, next state, side effect, user message verbatim); config keys and env vars with defaults; the commits.

1. The retry ladder (`cron/unreachable_retry.py`): which failures are retried (model unreachable with zero API
   calls; a provider error that is and is not retryable: how is it classified, `cron/scheduler_failure_copy.py`,
   `agent/error_classifier.py` or wherever), the delays, the cap, what the user is told and when (is the
   failure notice withheld while a retry is pending?), interaction with the next natural slot, recurring vs one-shot,
   `cron.retry_unreachable`.
2. The quota hold (`cron/quota_hold.py`): the reset-time parsing ("retry after Ns", headers?), where the job is
   parked, what a cron expression job does, the one notice (`hold_notice`), how the hold ends.
3. Failure incidents and the alert throttle (`cron/incidents.py`, `_upsert_incident_for_failure`,
   `_resolve_incidents_for_recovered_job`, `cron.failure_repeat_alert_hours`, the error signature: how computed,
   incident states open/alerted/closed, ack, the streak nudge `_failure_streak_nudge` text), the `cron_incidents`
   DDL, `failure_type` values and how each is decided.
4. Redelivery: a run that finished but whose send never started (NULL `delivery_outcome` after a crash), the
   durable delivery queue (`cron/delivery_queue.py`: states, who drains it, retries, at-most-once rules, what is
   never resent and why), `last_delivery_error`, delivery-failure notices to home channels (`delivery_failure_notice`
   or similar), the interrupted-run notice.
5. The commands: `hermes cron incidents` (list/ack/close? flags), `hermes cron doctor` (every check it makes and its
   exact output lines), `hermes cron tick` (what it does, exit codes). Capture each one's real output on a small home
   you prepare (a failed job with an open incident, an acked one, a healthy one) and paste it verbatim.
6. Catch-up after a sleep: what `main` does when the machine was asleep through N occurrences (grace, collapse,
   `catch_up`, the `missed ×N` rows, any user notice), and the commits that chose it. Also: a run still going at
   its next occurrence; a clock jump backwards.

Be exact about text: quote format strings verbatim. Keep the file under about 700 lines. Your final message: the
file path and a 10-line summary of the invariants a rewrite must keep (each one sentence).
