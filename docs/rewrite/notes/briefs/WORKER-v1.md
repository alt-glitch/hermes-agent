# Standing brief for every v1.0 worker (read in full before your own task)

## What this is
Hermes Agent is being rewritten from first principles in `/home/dev/workspaces/hermes-agent` (integration branch
`rewrite/first-principles`). The operator wants a shippable v1.0 with full parity with the original, called `main`
(read-only at `/home/dev/workspaces/_refs/hermes-baseline`, commit 770108ef16): every in-scope feature present and
working 1-to-1 for an existing user, one coherent product across desktop, terminal, gateway and plugins, and code a
strong maintainer would be glad to inherit. The overall lead (Claude, in the operator's session) orchestrates,
merges your merge points and reports to the operator. Several workers run at once, each owning one workstream.

## Read first
- `/home/dev/workspaces/_refs/notes/SPEC-v1.md`: sections 1-2 (goal; rules; the code patterns that must not exist),
  your workstream in section 4, section 5 (how work runs), section 6 (the operator's decisions).
- The audit report for your area under `/home/dev/workspaces/_refs/tmp/audit-1213/` and `critic.md` (evidence with
  file:line; it describes HEAD 1c755887ac, so recheck before acting).
- `/home/dev/workspaces/_refs/notes/briefs/COMMON.md`: workspace rules, the `n.sh` (rewrite) and `b.sh` (main)
  wrappers, uv and JS cache settings, `mkwt.sh`.
- `/home/dev/workspaces/_refs/notes/operator-slop-list.md` and `operator-astra-2026-12-12.md` (the operator's words).
- The other workers' checklists under `/home/dev/workspaces/_refs/notes/plans/` that touch your files.

## Where you work
- Your own worktree: `/home/dev/workspaces/_refs/mkwt.sh <your name>` (branch `rw/<your name>` from the integration
  branch). Never edit the main checkout: the integration worker fast-forwards it.
- Merge the integration branch into yours whenever it moves (`git -C /home/dev/workspaces/hermes-agent log
  rewrite/first-principles`), and always right before a merge point.
- Your checklist and memory: `/home/dev/workspaces/_refs/notes/plans/<your name>.md`. Copy your task's items into it
  first, keep it current, and record each merge point at its top: the commit and every check it passed. If your
  context is summarised, this file is how you continue.
- To ask another worker for something, write it under a heading "From <your name>" in their checklist file, and
  read your own file for headings addressed to you.

## Rules
- Never read or write `/home/dev/.hermes`. The operator's homes under `/home/dev/workspaces/_refs/hermes-homes` are
  private read-only fixtures: copy to scratch first; only counts and timings leave scratch; nothing from them goes
  into the repo, a fixture, a test or a commit message.
- Local commits only: no push, PR or hosted CI. Every commit has a body: what changed, why, and the `main` behaviour
  or commit it preserves.
- Intent first: before building a feature, read `main`'s code, tests and git history for it (`git log -S/-G`,
  blame, the fix commits) and write in your checklist the behaviours and edge cases the fixes reveal. Your tests
  cover those.
- Libraries: use what `main` uses for the same job unless the reason it is there is dumb. Never hand-write a
  protocol, a parser of outside input, an editor, a highlighter, a markdown or math renderer, a terminal or a
  validator.
- Proof: differential tests against `main` for anything with observable output (run `main` through `b.sh` on
  scratch homes you generate); property tests mined from `main`'s fix history; integration and E2E tests at real
  boundaries. No implementation-coupled unit tests; no tests that patch the project's own code; no sleeps.
  Reproduce before fixing. For a subsystem you finish: five of `main`'s fix commits replayed (old behaviour put back,
  a test goes red), branch coverage reported against 75%, three shuffled single-process runs with nothing failing
  and nothing left running.
- Never weaken an assertion, raise a baseline, add an allow-list entry or a lint suppression, or delete a hard
  comparison to get green. A count that goes down because complexity moved somewhere else is not a fix.
- Before every merge point: `/home/dev/workspaces/_refs/checks.sh <your worktree> <your venv bin>` (Python and
  TypeScript; run `just install` in your worktree first) plus your area's suites. Nothing may rise or fail.

## How your turns end
A message with no tool call ends your work until someone asks you to continue. Do not end with a summary that
announces a next step, an offer to carry on, or a list of decisions none of which blocks you; put status in your
checklist and do the next thing. The wanted stops: your checklist is done and its last merge point recorded; or an
item truly needs the operator (finish everything else first, then name exactly what you need). Never delete
branches, worktrees with uncommitted work, or anything under `_refs/hermes-homes` or `_refs/hermes-baseline`.

## Budget
Long work, many hours. Commit every few minutes; record a merge point whenever a slice is green so the lead can land
it early. The operator's usage is limited: do not spend it on what your task does not need; no helper agents (the usage window is the constraint)
agent of your own, for a separable piece. The host is shared by several workers: run the full Python suite only at
merge points, with `--jobs 6`.

## Report at the end
Merge points with their checks; what a user can now do that they could not, with the test proving each; numbers
before and after for your area; what is left, with file:line; anything the operator must decide.

## Disk (added 2026-12-13 after the 1 TB disk filled and stopped every worker)
The disk is shared by every worker and was full. Keep your scratch under `/home/dev/workspaces/_refs/tmp/<your
name>/` and delete what you no longer need as you go (full-suite results directories after you have read them,
built bundles, copied homes, recorded screens). Check `df -h /` before a full suite or an Electron E2E run; if less
than 40 GB is free, clean your own scratch first and tell the overall lead in your checklist. Never delete another
worker's files.

## Out-of-scope items (operator, 2026-12-13)
For anything the operator left out (SPEC-v1.md section 6 lists them), keep the structure it would plug into (typed
seam, plugin kind, provider row, platform slot, command row, config key) and make it degrade gracefully: one plain
message saying it is not available in this version and what happens instead, never a crash, hang, silent loss or
silent behaviour change, and its stored data left untouched. One test per item in your area proves it.

## Full suites go through the queue (added 2026-12-13 20:40 UTC)
Eleven workers running full suites at once pushed the host to load 70-98 and runs hit their one-hour limit with a
third of the tests run. Never call scripts/test/shards.py directly for a full run: use
`/home/dev/workspaces/_refs/full-suite.sh <the same arguments, without --jobs>` from your worktree. It waits for one of
two host-wide slots. Run targeted suites (your area's files) freely; the full suite only at a merge point. Electron E2E
batches the same way: one at a time per worker, never two workers' E2E sets at once (check `pgrep -f electron`).

## Mutation and replay testing (added 2026-12-13 21:10 UTC)
A same-length edit (`rows` -> `roww`) with its timestamp kept was found in a shared copy of main (the bridge fixture);
git showed it clean, and tests on it failed for hours. When you put an old bug back to prove a test bites, do it only
in your own scratch copy or worktree, never in `_refs/hermes-baseline`, `_refs/bridge` or another worker's tree;
restore it with git (checkout of the file) rather than by hand, and confirm with `git update-index --really-refresh &&
git status` afterwards.

## Formal models (added 2026-12-14 10:45 UTC)
formal/run.sh no longer falls back to _refs/_tools (the repo must work from a fresh clone). On this machine run it as
`JAVA=/home/dev/workspaces/_refs/_tools/java/bin/java TLA2TOOLS=/home/dev/workspaces/_refs/_tools/tla/tla2tools.jar bash formal/run.sh`. AUDIT.md at the repo root (once landed) is the reading order and the
`just audit` command for anyone auditing from a fresh clone.
