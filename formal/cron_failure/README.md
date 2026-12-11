# cron_failure: every failed run ends in one verdict

`CronFailure.tla` models one recurring job's failures, recoveries, acknowledgements and the clock, with the
rewrite's rules (`hermes.cron.failure`): a run that never reached the model is re-run silently at most three
times and only before the schedule's next occurrence; any other failure opens or refreshes an incident whose
notice is told once per `Window` unless acknowledged; a notice that could not be sent leaves the incident
untold. Invariants: `EveryFailureAccounted` (one of retried, delivered, told, untold), `RetryRecorded`,
`NeverSilent`, `UntoldStaysUntold`.

`CronFailureOld.cfg` sets `OldWillRetry`: `main` before a31e3a6b94 withheld the notice for every retryable
failure, even when the next occurrence came first and no re-run was recorded ("held every failure notice ...
forever" during a sustained outage). TLC finds the failure that is neither re-run nor told.

The same rules on the real code: `tests/property/test_cron_failures.py` (Hypothesis machine over
`hermes.cron.host.Work.deliver`, real `jobs.json`, real `executions.db` incidents, a courier that can refuse).
