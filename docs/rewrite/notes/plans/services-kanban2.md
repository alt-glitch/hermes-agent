# Plan: services-kanban2 (helper of `services`, round 3): the remaining kanban verbs

Written by the services lead as this helper's brief (2026-12-11, round 3). The helper keeps this file current below
"Progress log"; a fresh agent resumes from it plus `git log rw/services-kanban2`.

Worktree `/home/dev/workspaces/_refs/wt2/services-kanban2`, branch `rw/services-kanban2` (from `rw/services` at
8054a2f53f, environment synced), wrapper `/home/dev/workspaces/_refs/wt2/services-kanban2.sh`. Scratch
`/home/dev/workspaces/_refs/tmp/services-kanban2/`.

## Goal

`hermes kanban` has 51 leaf verbs in `main`; this branch already has handlers for 33 (`grep -c handler=
src/hermes/cli/table/kanban.py`). Build the rest a person or an agent uses, each equal to `main` (screens, exit
codes, and the board's rows after) on the verbs differential, in this order:
1. `boards create`, `boards rm`, `tail`, `watch`, `context` (the worker context `main` builds:
   `hermes_cli/kanban_db_context.py` `build_worker_context`; also what the kanban tools will hand a worker, so make
   it a typed function in `hermes.store` or `hermes.services.kanban` that the tools lead can call),
   `notify-subscribe`, `notify-list`, `notify-unsubscribe` (`kanban_notify_subs`). `context` is the worker's
   briefing: write the builder as `hermes.store.kanban_details.worker_context(store, task, now) -> str` (the tools
   layer cannot import services), use it for `kanban context`, and add it to the `kanban_show` tool's answer as
   `"worker_context"` (`src/hermes/tools/kanban/handler.py`, the `show` function only), as `main` does.
2. The review lifecycle: `request-review`, `request-changes`, `reopen-review` (`main`'s `request_review`,
   `request_changes`, `reopen_review_task` in `hermes_cli/kanban_db.py`: reviewer routing and provenance; the moves
   `REQUEST_REVIEW` and `CLAIM_REVIEW` already exist in `src/hermes/store/kanban_workflow.py`).
3. `attach`, `attachments`, `attach-rm` (the board's attachments directory), `gc`, `repair`.
4. `boards export` / `boards import` (`hermes_cli/kanban_transfer.py`), `swarm`.
Not this helper's: `specify`, `decompose` (they call an auxiliary model), the dispatcher, the worker, the tools.

## What to read first

- `notes/briefs/FRESH.md` (+ `COMMON.md`): the method; no new `_name.py` module; types (no `dict[str, Any]` past
  the parse; tagged unions, not bags of optional fields: the type ratchet `scripts/lint/py_types.py --check` must not
  rise for `hermes.services` or `hermes.store`); no new file with `from __future__ import annotations`.
- `notes/plans/services.md`: "R2.3 Kanban: restatement", "R3.1", "R3.3" and the R3 progress log; `plans/services-kanban.md`
  (the round-2 helper's log: how verbs were judged).
- The code: `src/hermes/store/kanban_{transaction,writes,claims,workflow,details}.py` (every status write goes through
  `Transaction.move` and a `Move` rule; add a `Move` only with a rule and keep `assert_never` exhaustive),
  `src/hermes/services/kanban/{verbs,task_changes,show,reads}.py` (how a verb is written: `_run`, `Flags`, `_bulk`,
  `_commented`, `main`'s words), `tests/differential/test_services_kanban_verbs_vs_main.py` (the judge: add steps),
  `tests/differential/test_services_kanban_reads_vs_main.py` (reads on a generated board).
- `main` (`/home/dev/workspaces/_refs/hermes-baseline`): `hermes_cli/kanban.py`, `kanban_ops.py`, `kanban_db*.py`,
  `kanban_transfer.py`, `kanban_swarm.py`; `git log -S` there for intent.

## You own (write nothing else)

New modules under `src/hermes/services/kanban/` (plain names), additions to `src/hermes/store/kanban_writes.py` and
`kanban_details.py` (new methods/functions only; do not change existing ones: the lead edits those), the `handler=`
values of your verbs in `src/hermes/cli/table/kanban.py`, new steps appended to the verbs differential (or a new
`tests/differential/test_services_kanban_*_vs_main.py`), your rows in `contracts/intended/REASONS.md`, this file.
The lead works on the dispatcher, worker, host, update and webhook in `rw/services` meanwhile.

## Judge and bar

Each verb: steps in a differential on a board `main` builds, stdout/stderr/exit code equal and the board (tasks,
links, comments, events with payloads, runs) equal after; real-home copies for any verb that reads stored data
(`/home/dev/workspaces/_refs/hermes-homes/{home-a,home-b,home-c}`: read-only, `cp -a` to your scratch first, private:
counts, command and key names only in anything you write). `ruff`, `ty` clean; the property test
`tests/property/test_services_kanban_dispatch.py` still passes if you touched the store.

## Rules

Commit each verb (or small group) the moment its steps pass, at least every 20 minutes; write the progress log first.
No helpers of your own; at most 6 processes; never `git stash/reset/rebase/clean/add -A`; stage your paths by name.

## Report (final message, at most 40 lines)

Commits; verbs built with their step counts; REASONS rows; what is not done and why.

## Progress log (newest last)

- 2026-12-11 start at 8054a2f53f: read the brief, FRESH/COMMON, services.md R2.3/R3, services-kanban.md, the store and
  services kanban modules. Baseline: running the verbs differential before any change. Order: item 1 (boards
  create/rm, tail, watch, context + `worker_context` in `kanban_details`, notify-*), then 2, 3, 4.
- 01c046612d item 1a: boards create/rm, tail, watch, context (`kanban_details.worker_context(store, task, now, *,
  timeout)`, plus typed reads `attachments`, `subscriptions`, `events_after`), `worker_context` in the `kanban_show`
  tool. Judge: new `tests/differential/test_services_kanban_more_verbs_vs_main.py` (24 steps + 5 tail/watch
  streams, boards + board dirs equal): passes. Handlers point at the new modules directly
  (`hermes.services.kanban.board_lifecycle:create_command` ...): the package root `__init__` is the lead's.
  Next: notify-subscribe/list/unsubscribe.
- 7a5e1d8963 notify-subscribe/list/unsubscribe (29 steps incl. a gateway session env). Next commit: the review
  lifecycle (22 steps; the board for request-changes is put in a review claim by `main`'s own
  `claim_review_task`). The three review moves go through `Move.MANUAL` (its matrix allows running/ready ->
  review, running -> ready/todo, review -> ready/todo); the lead may prefer dedicated `Move`s.
  Artifact staging on review is not built (complete has none either). Next: attach/attachments/attach-rm, gc, repair.
- 4c71071061 review lifecycle; a7d820ff09 + next: attach/attachments/attach-rm, gc, repair (differential +31 steps;
  gc on a board with an unreadable sibling board defers as `main` does: `reason: unknown`). Store ratchet back at
  baseline. gc's worktree removal needs a remote (a repo without remote-tracking refs keeps the worktree; `main`
  compares with the local trunk then): the safe side. Next: boards export/import, swarm.
- d7d1773b23 + fix: boards export/import (19 steps; each build imports the other's archive; archives' member lists,
  manifests and board.json equal). Next: swarm, then the full differential run, REASONS rows, report.

## From proofs (2026-12-14 23:50 UTC): a mask added to your verbs differential (rw/proofs 50af0bf2d2)
tests/differential/test_services_kanban_verbs_vs_main.py failed once in a shuffled run: `kanban runs` printed a run
started at 23:03 on main's side and 23:04 on ours (the sides run minutes apart). The test now masks rendered
`YYYY-MM-DD HH:MM` times only when they are at or after the module's import time, so the seed board's older times
are still compared. Stored epoch stamps were already masked. Tell me if you would rather pin the clock instead.
- Also (00:30 UTC): rw/proofs 394e8fe13b changes src/hermes/kanban/cleanup.py `_live`: a finished card's workspace
  counts as in use while any child of it is unfinished (reads archived cards too), so another card's release no
  longer rmtrees a folder holding it. Found by tests/property/test_kanban_workspace_cleanup.py (pinned @example).
