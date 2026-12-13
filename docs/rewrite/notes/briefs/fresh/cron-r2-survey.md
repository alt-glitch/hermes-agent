Read /home/dev/.claude/skills/poteto-mode/worker.md before anything else.

You are a read-only survey helper for the cron lead of the Hermes rewrite. Read
/home/dev/workspaces/_refs/notes/briefs/COMMON.md (rules; you write nothing in any repository).

Goal: write `/home/dev/workspaces/_refs/tmp/cron/r2/survey-features.md`, a precise description of what `main`
(the frozen original at `/home/dev/workspaces/_refs/hermes-baseline`, commit 770108ef16) does for a user, for
each of the job features below, with `path:line` for every claim and the commit ids (from `git log` in that
checkout: `git log -S'<string>'`, `git log -L`, `git blame`) that explain WHY each behaviour exists (the intent).
Write the file incrementally (after each section), so a stop loses little. Read code; you may run `main` only
through `/home/dev/workspaces/_refs/b.sh` with `BENCH_HOME` under `/home/dev/workspaces/_refs/tmp/cron/r2/survey-homes/`.
Never read the real homes under `_refs/hermes-homes/`.

Sections (in this order, each: what the user sees, inputs, exact text sent to the model or delivered, failure
modes and the exact words the user gets, config keys and env vars, limits/timeouts, the commits behind it):

1. Skills loaded for a cron run (`skills`/`skill` fields): how each skill's content reaches the model (exact
   framing text around it, order, where in the user message or system prompt), a missing skill, a skill
   disabled for the profile, size limits. Files: `cron/scheduler_prompt.py`, `agent/skill_commands.py` or
   wherever `main` builds the skill text.
2. The pre-run script (`script`, `no_agent: false`): where it is looked up (`<home>/scripts/`), how it is run
   (interpreter by extension? shebang? shell?), working directory, environment passed (what is stripped:
   secrets?), stdin, the timeout (config key, default), output size cap, how its output is put in the prompt
   (exact framing), what happens on non-zero exit, timeout, missing file, empty output, `wakeAgent=false`
   gate (the JSON gate), and the sandboxing: path traversal, symlinks, scripts outside `scripts/`, the
   security fixes (search `git log` for "script", "traversal", "symlink", "sandbox", "CVE", "security" in
   `cron/`), what the injection scanner (`cron/prompt_scan.py`) does to script output.
3. `context_from`: which document of the referenced job is used (newest? silent skipped? failed?), the
   exact framing text, size limits, `"self"`, a reference to a missing job, to a job with no runs, a string
   instead of a list, a number, nested lists, how the archived answer is parsed back from the output file.
4. `no_agent` mode: the script's stdout is the delivery; the exact document written; empty output; the
   failure message (`⚠ Cron watchdog ...`); silence rules (`[SILENT]`?); `wakeAgent`.
5. Monitor mode (`monitor_script`, `monitor_url`, `monitor_state`): what is run or fetched, how a change is
   detected (hash of what, stored where), what the model is sent on change, first run, failure of the source,
   the document `**Mode:** monitor`, timeouts, URL fetching rules (SSRF?).
6. Fields seen in real homes whose meaning you must also give: `failure_deliver`, `inactivity_timeout_seconds`,
   `attach_to_session`, `wrap_response`, `profile` (on a job), `model_snapshot`/`provider_snapshot`,
   `canonical_completions`, `last_delivery_reached_none`, `enabled_toolsets` (how the cron session's tools are
   chosen with and without it), `workdir` (what changes in the run: cwd? AGENTS.md loaded?).

Be exact about text: quote format strings verbatim (they are content the rewrite may carry over). Keep the
file under about 600 lines. Your final message: the file path and a 10-line summary of the riskiest findings.
