"""The `cronjob_manage` tool: the model's view of scheduled jobs in `<home>/cron/jobs.json`.

- `manage`: `cronjob_manage(args, ctx)`, the tool: each action, its checks and its answer.
- `context`: one call's arguments, zone and store, and the locked change every write goes through.
- `changes`: `update`'s field checks (in `main`'s order) and the merge into the stored record.
- `_store`: the jobs file: locked read-modify-write that keeps every entry it does not change, and
  the total read of one record (state, skills, name). The scheduler can take it as its job store.
- `schedule`: the schedule grammar, the stored schedule record and the next run.
- `_cronexpr`: cron expressions without a third-party parser.
- `arguments`: argument normalizers and validations.
- `scan`: prompt threat scan and the gateway-lifecycle guard.
- `summary`: the job summary, guidance notes, delivery and scheduler-liveness notices.
- `executions`: the scheduler's executions ledger, cancel markers and notepad, as the tool touches them.
"""

__all__ = ["manage"]
