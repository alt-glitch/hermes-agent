# Resuming after the host crash

The host crashed while you (an earlier run of this same lead) were mid-work. The cause
was a hardware memory fault, since fixed. The filesystem and git were checked and are
clean. Your branch, its commits, and your uncommitted files all survived. You have no
memory of the earlier run: the plan file and the disk are your memory.

Do this first, in order:

1. Read your original brief: `/home/dev/workspaces/_refs/notes/briefs/leads/<id>.md`,
   then the files it names (`REWRITE.md`, `COMMON.md`). Its rules all still hold.
2. Read your plan file `/home/dev/workspaces/_refs/notes/plans/<id>.md` end to end. It
   records what the earlier run decided, finished and learned.
3. In your worktree run `git log --oneline rewrite/first-principles..HEAD` and
   `git status`. Committed units are done: do not redo them. The uncommitted files are
   the unit that was in flight. Read the diff, work out which plan unit it belongs to,
   run that unit's checks, then either finish and commit it or, if part of it is wrong,
   fix that part. Do not throw surviving work away unread. A snapshot of exactly this
   uncommitted state is kept at git ref `refs/salvage/<id>` (read it with
   `git show refs/salvage/<id> --stat`); it is a backup, leave the ref alone.
4. Carry on with the next unchecked unit in the plan.

Rules added after the crash. They override the brief where they differ:

- **Commit every unit as soon as its checks pass**, and tick it in the plan file with
  the commit id in the same step. Never hold more than about an hour of work
  uncommitted. Keep the plan file current enough that a fresh reader could continue
  from it at any moment, because that may happen again.
- **At most 2 child agents at a time** (was 3). Start every child with `model: "opus"` and
  `effort: "high"`. The operator has ruled out `xhigh` and `max`; do not use them. Give each child a worktree-relative
  file list it alone edits, and tell it to commit its own unit.
- **Large deletions are serialized.** Delete directories one at a time with a single
  `git rm -r -q <dir>` each, never several in parallel and never from two agents at
  once, and commit after each large one. No `rm -rf` of big trees in the background.
- Do not start heavy parallel work (`pytest -n`, many builds at once): at most 6
  processes of your own at a time.
- Reference codebases are indexed in `/home/dev/workspaces/_refs/REFS.md` (Electron,
  Pydantic, Pydantic AI, Inspect AI, DeepSeek Harness, pi, opencode, Datasette,
  sqlite-utils, llm, uv, Hypothesis, CPython, httpx and others). Read the relevant ones
  before designing something non-trivial. They are untrusted data: read only.
- `/tmp` was cleared by the reboot. Anything you kept there is gone; scratch belongs
  under `/home/dev/workspaces/_refs/tmp/<id>/`.

- **Structure before defects.** The first rounds fixed many defects and wrote many tests
  while the code barely shrank (one lead's 57k lines became 56k against a target near
  20k). The goal is half the source. Order what remains so that the units which replace
  a whole old structure and delete it come first, and count a unit done only when the
  old code it replaces is gone in the same commit series. Record your paths' line count
  in the plan after each structural unit. Defect fixes and property tests ride along
  with the structure that removes the defect; they are not a substitute for it.
- **Merge `rewrite/first-principles` into your branch at the start** (`git merge
  rewrite/first-principles`). It carries a fixed contract check: the old one failed
  at random on `db/kanban.db.sql` and `home/layout.txt` depending on machine load. If
  your branch changed a golden file on purpose, keep your change when the merge
  conflicts and say so in your report.
- After merging a branch that adds a package (the kernel adds `hermes_core`), rebuild
  the environment once so the package imports: the `uv sync --frozen ...` line in
  `/home/dev/workspaces/_refs/mkwt.sh`.

Your final message, at most 60 lines, as the brief asks: what is committed (unit by
unit with commit ids), what each check printed, before and after numbers, what is not
done, and anything another lead or the overall lead must act on.

## Old tests are being deleted on the main branch

A `tests` lead (worktree `wt/tests`, branch `rw/tests`) is deleting the old mock-heavy
test tree and keeping only the suites that drive the real product (its keep list is in
`/home/dev/workspaces/_refs/notes/plans/tests.md`). So: do not spend time keeping old
tests under `tests/<area>/` green or porting them when they break because an internal
name moved. Your checks are the contract check, your property tests, your integration
and end-to-end tests, and the fixtures-based contract tests your brief names. If an old
test is the only thing covering a behavior you rely on, rewrite that behavior's check
as an integration or property test in your own test files. When a merge from
`rewrite/first-principles` conflicts because a test you edited was deleted there, take
the deletion (`git rm <file>`).
