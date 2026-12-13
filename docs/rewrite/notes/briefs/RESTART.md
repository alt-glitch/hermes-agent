# Resuming after your process stopped

Your process stopped while you were mid-round (a host restart on 2026-12-11 02:47 UTC; the
account's usage limit at about 06:50 UTC the same day). You and any helper agents you had
started are gone; nothing you were holding in memory survives. What survives is on disk:

- your branch, with every commit you made (checked: the repository is intact);
- your plan under `/home/dev/workspaces/_refs/notes/plans/`, as you last wrote it;
- evidence and scratch files under `/home/dev/workspaces/_refs/tmp/`;
- if your worktree had uncommitted files, they were saved as one commit titled
  starting "wip: work in progress saved". Treat its contents as
  a draft: read it, finish or discard it, and never assume it was tested.
- helper worktrees `wt2/<id>-*` and their branches; all were already merged into yours unless
  the note that sent you here says otherwise.

How to resume, in order:

1. Read your round's brief (named in the note that sent you here), then your plan, then
   `git log --oneline -40` on your branch. The gap between the plan's progress log and the
   log of commits is what you were doing when the machine stopped.
2. Stray processes from before the restart cannot exist, but stale lock files, sockets and
   pid files in test homes under `_refs/tmp/` can. Delete your own if a test trips on one.
3. Run your package's tests and judges once to learn the branch's real state before changing
   anything. Do not trust the plan's last numbers over a fresh run.
4. `git merge rewrite/first-principles`, then `uv sync --frozen --all-extras --group dev` as in
   `/home/dev/workspaces/_refs/mkwt.sh` (the main branch has moved: 22 platform adapters, the
   gateway's and command line's later rounds, and several fixes are merged).
5. Continue the round from where it stopped. Do not redo work that is intact.

Usage is finite: the second stop was the account running out. Spend on what moves the
round's judge, start a helper only for a slice you have specified and would otherwise do
yourself next, and never re-run a long suite to see a result you already have in a log.

Rules that matter more after three stops: commit each working unit as soon as it passes, at
least every half hour of work; write the plan's progress log before starting a long step,
not after; helpers commit to their own branches just as often.

## Third kind of stop: the account's 5-hour usage window (2026-12-11, about 09:45 UTC)

Twelve leads and eleven helpers used a 5-hour window in under three hours; every agent died at once,
mid-edit, and the window reopened at 12:00 UTC. It will happen again. So:
- **Commit small and often.** A working unit committed is kept; an edit in progress is a draft someone
  must re-read. Ten minutes of work is not too small to commit.
- **Write the merge point the moment a slice is green,** before starting the next slice. Three leads had
  green, unrecorded work when the window closed.
- **Helpers: at most one at a time,** and only for a slice whose brief you have written to a file. A helper
  costs as much as you do and its uncommitted work dies with it. Tools, backends and browser helpers of
  one lead lost everything they had (no commits in 40 minutes).
- **Do not re-run long suites to look at them.** The full Python suite as parallel shards:
  `python3 scripts/test/shards.py --wrapper /home/dev/workspaces/_refs/wt2/<id>.sh --main
  /home/dev/workspaces/_refs/hermes-baseline --jobs 6 --homes /home/dev/workspaces/_refs/tmp/<id>/shards` (on the main branch; minutes, not an hour and a half).
  Keep its output in a file and read the file.
- Drafts are saved on each branch (yours and your helpers') as commits starting "wip: work in progress
  saved". A helper's branch is `rw/<worktree name>` in `wt2/<worktree name>`.
- **A run that does not name the original skips about 1,300 comparison tests in silence** (`HERMES_MAIN is not set`).
  The overall lead's full runs on the main branch did exactly that for a day. Always pass `--main` to the sharded
  runner (or set `HERMES_MAIN` and `HERMES_BASELINE` as `scripts/test/shards.py` does), and when you report a suite
  result, report the skipped count and its reasons beside the passed count.
