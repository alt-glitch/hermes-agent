# Plan: services-kanban (helper of `services`): kanban writes, the dispatcher, the verbs

**Merge-ready: afd9ca94d8 (dispatcher passes its state machine)** — property test passes (150 examples, ~55 s),
ruff/ty clean, my ratchet lines 0, the four broken variants fail (`_refs/tmp/services/kanban/broken/summary-afd9ca94d8.txt`).

Written by the services lead as this helper's brief (2026-12-11, round 2 after the 5-hour stop). The helper keeps
this file current below "Progress log"; a fresh agent resumes from it plus `git log rw/services-kanban`.

Worktree `/home/dev/workspaces/_refs/wt2/services-kanban`, branch `rw/services-kanban` (from rw/services
803b47f551: the main branch 6b35754420 merged, the lead's kanban draft on it), wrapper
`/home/dev/workspaces/_refs/wt2/services-kanban.sh`. Scratch `/home/dev/workspaces/_refs/tmp/services-kanban/`.

## What to read first

- `notes/briefs/FRESH.md` (+ `COMMON.md`): the method, "Module names and package shape", "Types".
- `notes/plans/services.md` section "R2.3 Kanban: restatement (before code)": the system restated, actors, what a
  claim is, what the dispatcher promises, the references read (apscheduler v4, `hermes.store.cron`, Hypothesis
  stateful) and the design. It holds: do not redo it; add to it in this file if the design changes.
- `formal/kanban_dispatch/README.md`: the invariants and TLC results (new design passes; `main`'s expiry and
  promotion counterexamples; two broken variants fail).
- `notes/plans/core.md`: "From services (2026-12-11, round 2): kanban writes in `hermes.store`" (the operations
  asked of the kernel lead, not yet reviewed) and its top "Merge points" (the settled kernel names:
  `hermes.core.ids.TaskId`/`task_id`, `hermes.core.units` `Seconds`/`EpochSeconds`, `hermes.core.json`).
- `main` (`/home/dev/workspaces/_refs/hermes-baseline`): `hermes_cli/kanban*.py`, `hermes_cli/kanban_db*.py`,
  `gateway/kanban_watchers_common.py`; `git log` there for intent.

## You own (write nothing else)

`src/hermes/store/kanban_workflow.py`, `src/hermes/store/kanban_writes.py` (new modules in the kernel lead's
package, offered for review; `hermes/store/kanban.py` is theirs: ask in `plans/core.md` before changing it),
`src/hermes/services/kanban/**`, the `handler=` values in `src/hermes/cli/table/kanban.py`,
`formal/kanban_dispatch/**`, `tests/**/test_services_kanban_*.py`, your rows in `contracts/intended/REASONS.md`,
this file. If the RPC's `kanban.move` handler (`src/hermes/rpc/handlers/automation.py`, rpc lead's) needs only a
call into your function, write the smallest typed function it can call and say so under "For other leads"; do not
edit rpc files.

## Where it stands (the lead's draft, committed as "wip ..." 3509707f36, untested beyond this)

- `formal/kanban_dispatch/`: done (d3d638ad11).
- `store/kanban_workflow.py` (states, moves, rule table), `store/kanban_writes.py` (`BoardWriter`, 709 lines),
  `services/kanban/dispatcher.py` (tick), `tests/property/test_services_kanban_dispatch.py` (two dispatchers, three
  agents): the property test passes at 3509707f36 (part of 28 passed); broken-variant evidence exists in
  `_refs/tmp/services/kanban/broken/` (racy claim, honour expired, no cycle check, promotion later; `run.py`).
  Re-run the broken variants once on your final code and keep the output there.
- Failing now on the merged tree: the type ratchet (`tests/integration/test_core_type_ratchet.py`; the base itself
  fails it for agent/cli/model/plugins, ignore those lines) for yours: `services/kanban/dispatcher.py` brand_call 6,
  optional_bag 1; `store/kanban_writes.py` bare_time 4, optional_bag 1. `ruff` B008 and SIM105 in dispatcher.py.
  Use the kernel's `TaskId`/`task_id` (drop the local `TaskId` NewType), `Seconds`/`EpochSeconds` for times,
  a tagged union where a dataclass has three optional fields.
- Built and merged before: `kanban list`, `kanban boards list` (judged on the real homes 15/15,
  `_refs/tmp/services/homes/judge_kanban.sh`), `kanban stats` (compat lead, `services/kanban/_read.py`).

## Work, in order (commit each unit as soon as it passes; at least every 30 minutes)

1. Make the draft clean: ratchet lines for your files at or below baseline, `ruff`, `ty`, the property test, the
   broken variants failing. Commit. Then write in this file "Merge-ready: <commit> (dispatcher passes its state
   machine)" at the top: the lead records it as a merge point.
2. Update the request in `plans/core.md` (the operation list as it now is) so the kernel lead can review the SQL.
3. Verbs, each compared with `main` on the same board (copies of the real homes, as `judge_kanban.sh` does; and
   generated boards for verbs the real boards cannot exercise): first `kanban list`'s todo promotion
   (`main`'s `recompute_ready` before listing), then the verbs real boards use most (count them from the homes'
   `task_events` kinds), then the rest of the 51. The dispatcher loop (`kanban dispatch`, `daemon`): honour the
   emergency stop: `Gate(Estop.of(home), "kanban", log).held()` from `hermes.core.estop` before each spawn tick.
   `hermes project bind-board` wants a board-metadata writer for `board.json` `default_workdir` (see
   `plans/services.md` "From services-misc"): provide it.
4. `kanban.move` for the RPC wire: the function the rpc handler calls (typed request, typed result).

Rules: `main`'s screens and exit codes for every verb; differences that keep `main`'s intent get a
`contracts/intended/REASONS.md` row with the `main` commit that shows the intent. States and moves stay an enum
and a table checked with `assert_never`; rows parsed once by the store. New modules plain-named (no leading
underscore). Real homes `/home/dev/workspaces/_refs/hermes-homes/{home-a,home-b,home-c}`: read-only, `cp -a` to your
scratch first, private (counts, command and key names only in anything you write). No helpers of your own. At most
6 processes. Never `git stash/reset/rebase/clean/add -A`; stage your paths by name.

## Report (final message, at most 40 lines)

Commits with what each holds; the property and broken-variant results; verbs built vs `main`'s 51 with the judge's
numbers; REASONS rows; what is not done; what the kernel and rpc leads must act on.

## Progress log (newest last)

- 2026-12-11 (helper start): at 803b47f551 the property test passes (45 s, 150 examples); ruff: SIM105 in
  dispatcher.py:158 and the test; ty: `BoardWriter.adopt` missing (dispatcher.py:164); ratchet (mine):
  dispatcher brand_call 6 + optional_bag 1 (`Caps`), kanban_writes bare_time 4 (`ttl: int`) + optional_bag 1
  (`NewTask`). Item 1 plan: kernel `TaskId`, `EpochSeconds`/`Seconds` at the API (columns keep whole seconds),
  `claim_of(Task)` in the store (no brand calls in services), `Cap` (one optional limit) for `Caps`, `create()`
  with keyword options and small tagged types instead of the 15-optional `NewTask`, `adopt` (main's
  `_set_worker_pid`: pid + fingerprint, `spawned` event), and a property-test rule that drives the real
  `Dispatcher.tick` (it had no test).
- afd9ca94d8 item 1: kernel types, `claim_of`, `Cap`, keyword `create`, `adopt`, tick rule in the property test.
  Property test: pass (150 examples). Broken variants on afd9ca94d8 (runner `_refs/tmp/services-kanban/broken/run.py`,
  outputs in `_refs/tmp/services/kanban/broken/`): racy-claim FAIL (one_open_run_per_task), honour-expired FAIL
  (expired claim honoured), no-cycle-check FAIL (task depends on itself), promotion-later FAIL (todo with parents
  done). Item 2: `plans/core.md` request rewritten with the current operation list.
- Real boards (copies in `_refs/tmp/services-kanban/realdb/`): 4 boards, 25 tasks (24 archived), event kinds:
  archived 24, claimed 22, spawned 22, created 16, completed 10, promoted 10, reclaimed 10, crashed 2, commented 2,
  blocked 1, heartbeat 1. So: list promotion, create, archive, comment, then link/assign/unblock; generated boards
  for the rest.
- Item 3 in progress (uncommitted until the property test re-passes): `settle` = `main`'s `recompute_ready`
  (scheduled wake with `unblocked` event, promotion to `review` when the task left off there, breaker-block
  recovery when the limit allows and the block is not sticky); `unblock` (blocked/scheduled, resume to review,
  block kind kept), `assign` (bool, `from`, fresh streak), `archive` (bool, run summary), `delete_archived`,
  `comment` (strip, refusals). Verbs module `services/kanban/verbs.py`: create, comment, assign, link, unlink,
  archive (+ `--rm`), unblock; `kanban list` settles first. Create-request types moved to `kanban_workflow.py`.
  Judge: `_refs/tmp/services-kanban/judge/judge_verbs.py OUT` (a board `main` builds + home-a/home-c copies).
  Not started: complete, block, show, the other verbs.
- 4073d0c7d5 list settles first + create/comment/assign/link/unlink/archive/unblock, estop in the tick,
  `point_board_at` (board.json writer). 0824222728 complete and block by hand (+ the create no-gateway warning,
  `completion_contract` default `local-only`), property test with pause and block-by-hand rules (passes).
  fca9f39232 `move_task` (item 4) + integration test. b700c05812 REASONS rows (5).
- Judge `judge_verbs.py` run 2 (before timestamp normalization): 77 of 78 the same; the one DIFF was
  `created_at`/`completed_at` seconds in `list --json` (the judge now masks stamps).
- 93c06c0869 reclaim (worker stop only when the fingerprint's start time matches `/proc`; an unverifiable live
  worker is left alone and reported `signal_refused`), reassign, runs. Judge run 3 (`judge/run3-93c06c0869.txt`):
  **94 of 94 the same** (a board `main` builds: 67 steps + board compare; home-a and home-c copies: 13 steps each +
  board compare). Verbs with handlers now: list (settles), boards list, create, comment, assign, link, unlink,
  archive (+`--rm`), unblock, complete, block, reclaim, reassign, runs (14 of 51 + `boards list`).
- dab8e21696 boards switch/show/rename/set-default-workdir (+ REASONS row: omit-to-clear, fe5e0bf5a3). Judge run 4
  (`judge/run4-dab8e21696.txt`): 120 of 122, both DIFFs that intended difference. 170c6b33f4 read test updated
  (a parentless todo is promoted first, as `main`). e97bff55a4 `tests/differential/test_services_kanban_verbs_vs_main.py`
  (53 steps on a board `main` builds + board and board.json compare): passes with `HERMES_MAIN`.
- Broken variants re-run on the final code e97bff55a4 (`_refs/tmp/services/kanban/broken/summary-e97bff55a4.txt`):
  all four fail (racy-claim, honour-expired, no-cycle-check, promotion-later). Lines: store kanban_writes 1,074 +
  kanban_workflow 218; services/kanban 1,694 (new this run: verbs 682, board_verbs 100, moves 103, workers 99,
  dispatcher 213).

## State at the end of this run

Verbs with handlers (19 of `main`'s 51 leaf verbs, `boards list` before): list (settles first), create, comment,
assign, link, unlink, archive (+`--rm`), unblock, complete, block, reclaim, reassign, runs, boards switch, boards
show, boards rename, boards set-default-workdir. Not built (next, in this order by use): show (needs
`kanban_diagnostics`' rules), dispatch/daemon (the loop: lock file, config caps, a `Spawner` that starts
`hermes -p <profile>` workers, `Gate(Estop.of(home), "kanban", log)` passed as `Dispatcher.pause`), claim,
heartbeat, edit, set-model, schedule, promote, request-review/request-changes/reopen-review, init, assignees,
log/tail/watch/context, stats (compat's), notify-*, attach*, boards create/rm/export/import, swarm, specify,
decompose, diagnostics, gc, repair. Gaps inside built verbs: the create warning when a gateway runs with
`kanban.dispatch_in_gateway: false` (needs the config view); goal-mode judging on complete (main fails open
without an aux model; here never judged); archive does not stop a running worker or clean its scratch workspace;
the fingerprint check compares the start-time half only; `kanban_writes.py` is ~1,050 lines (split asked of the
kernel lead).

## For other leads

- rpc lead: `kanban.move` can call `hermes.services.kanban.moves.move_task(home.root, environ,
  MoveRequest(board=, task=, status=)) -> hermes.store.kanban.Task`; it raises `MoveFailed(kind, message)` with
  `kind` in `not_found` / `invalid` / `refused` (map to the wire's `not_found`, `invalid_params`, a refusal).
  Replace the `unsupported` stub in `src/hermes/rpc/handlers/automation.py` `kanban_move`.
- services-misc / projects: `hermes project bind-board` can call `hermes.services.kanban.point_board_at(data_root,
  environ, board, primary_path) -> bool` (best effort, `main`'s `write_board_metadata(default_workdir=)`).
- kernel lead: see `plans/core.md` "From services ... kanban writes" (operation list updated). `kanban_writes.py`
  is ~1,000 lines; a split (claims and dispatcher writes vs a person's verbs) wants a third module in your package:
  say yes and name it.
- services lead: `__init__.py` docstring of `hermes.services` still says kanban holds `hermes project` (left to you).
