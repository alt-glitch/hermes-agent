# Intended differences from main

`contracts/` holds what the original code on `main` does, captured by running it, and
it is never edited. When the rewrite differs from `main` on purpose, the file the
rewrite should produce goes here under the same relative path, and this page says why.
The contract check compares against the file here when one exists, and counts how many
files it did that for.

| File | Difference | Why |
|---|---|---|
| `db/state.db.sql` | Schema version 36: two lineage columns on `sessions`, two indexes, ten triggers that keep them current. | Listing sessions ran a recursive query over every session (3.94 ms for 20 of 2,000). With the lineage kept on write it is one indexed read (0.89 ms). A version 35 database is migrated on open. |
| `home/layout.txt` | No gateway daemon files after a one-shot `hermes -z`. | `main` starts a background gateway for a one-shot and spends about 7 of its 9 seconds doing it. Nothing the user sees from a one-shot depends on that gateway. |
| `fixtures/prompt_surface/prompts/*.txt` (all but `cron.claude`) | The skills index leaves out `teams-meeting-pipeline`. | The skill is gated to the Teams channel and cron (`session_platforms: [teams, cron]`). `main`'s snapshot script builds its agent without the session platform a real session binds, so the gate never applies there; every real session of `main` applies it (`contracts/turns/text/system-prompt.txt` has no such line, nor does a `hermes chat -q` session, `_refs/tmp/agent2/runs/main2/requests.jsonl` request 2). The rewrite reads the platform the session was opened for. |
| (no golden file: a cron job's delegated child prompt) | A child of a cron job is told `WORKSPACE PATH:` the job's working directory, the same directory its runtime block names. | `main` tells the child the process's home directory (`/home/dev` in `_refs/tmp/agent2/delegation-spec.txt` section 1, cron run) while its own runtime block names the job's workdir, so the child is told to work in the wrong tree. The rewrite takes both from the session's cwd (`hermes.agent.delegation.child.system_block`). |
