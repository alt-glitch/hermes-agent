# proofs: the operator's proof standard measured per package, the weakest raised, lifecycle models

Worker: proofs. Worktree `/home/dev/workspaces/_refs/wt2/proofs`, branch `rw/proofs` (from rewrite/first-principles
at 87288d4c0f). Wrapper `/home/dev/workspaces/_refs/wt2/proofs.sh`. Scratch `/home/dev/workspaces/_refs/tmp/proofs/`.

## Progress (bars: done/total; updated 2026-12-14 22:55 UTC)
```
formal models (4 asked)        [##########] 4/4   held_queue, background_process, delegation_child, gateway_restart
replays >=5 per package (13)   [##########] 13/13 (kanban, model, rpc, store+1 by proofs; others from owners' evidence)
coverage measured (13)         [#########-] 12/13 services re-running on mp1 (hang fixed bd4c883ee1); core/gateway v2 queued
shuffled x3 (13 pkgs, 39 runs) [###-------] 12/39 done (agent cron model rpc slash tools ok; cli gateway plugins triaged)
raise weakest                  [######----] kanban, model/rpc/store replays, backup import hang fixed; store/slash wide sets queued
merge point MP1                [########--] merged integration (88515afed6) + bd4c883ee1: checks.sh clean; full suite QUEUED on mp1
```
Host: every sync(2) hangs (stuck FUSE superblock; see overall.md "From proofs" 22:50 and "From core" 20:5x).
main's pm worker calls sync(), so differential tests that build a main home hang until a WSL restart.

## Merge points
- MP1 candidate (not recorded until its full suite finishes): rw/proofs at bd4c883ee1 = merge of
  rewrite/first-principles (88515afed6, clean) + the backup import fix. Frozen copy tmp/proofs/mp1 moved there
  22:45. Its first full run had in fact taken a slot at 22:32 on the old tree (92604c0533), so moving the tree
  and building the TUI under it made that run invalid: stopped (one shard is stuck in the host sync hang). Rerun
  on bd4c883ee1 with the TUI built: slot 2 from 23:04, out tmp/proofs/full/mp1b.out, homes full/mp1b. mp1 frozen.
  checks.sh at bd4c883ee1 (22:50): ty/ruff/boundaries/patterns clean, slop 0 rose, type counts 0 over, just
  typecheck/lint/fmt-check exit 0. formal/run.sh: running (tmp/proofs/formal2.log). Area suites: backup roundtrip
  11 passed (hung before the fix); earlier at 92604c0533: rpc stop/turn claim/e2e, kanban sets + differentials,
  model vertex, store attachments green.

## Task (from the overall lead's kickoff, 2026-12-14)
Bar per package of src/hermes: five of main's real fix commits replayed (old behaviour put back, a test goes red);
branch coverage of the package under its own tests >= 75%; three shuffled single-process runs, nothing failing,
nothing left running; formal models (TLA+, formal/) for critical state machines.

## Checklist
- [ ] 1. Measure every package of src/hermes against the bar now (table below): replays (from existing evidence
      in other plans + own), branch coverage under own tests, 3 shuffled runs.
- [ ] 2. Raise the weakest packages with behaviour tests and replays (no implementation-coupled unit tests, no
      patching the project's own code, no sleeps).
  - kanban (weakest: own-prefix branch cov 42.6%, wide set 56.4%, no replays recorded):
    - [x] b2d272314b property test: workspace release on archive (real kanban.db, move_task) + diagnostics on a
          finished card (CLI, incl. a board main left). Replays RED: b8a149cf48, 37e89a7abe, 695d53981f,
          9405cd0812, 5829fe1378 (tmp/proofs/replay/kanban-*.diff|log). Not red (defence in depth, other layer
          guards): 0e21933114 alone, symlink check alone.
    - [x] cd8156b7fe generative differential `kanban diagnostics --json` vs main; found + fixed 9 findings' wording
          and the card order (main: insertion order).
    - [x] after-coverage on the worktree: 61.3 -> 65.4 branches (runs-wt2); shuffled 22/33/44/55/66 clean (runs-wt2,
          runs-wt3): 0 failed, nothing left running. Kanban again on mp1 in the shuffle queue.
  - model: [x] 8a8f28568e vertex rotation test; 5 replays red.
  - rpc: [x] 5 replays red (existing tests; no new code).
- [x] 3. Formal model: held message queue -> `formal/held_queue` (503e35ab5e). Found 2 gaps in Live at 87288d4c0f,
      reproduced red on real code, fixed (taken steers held via Claim.taken; holds write keeps un-adopted orphans'
      holds; recover pops per orphan). Each test red when its half is undone (tmp/proofs/replay/heldq-m{1,2}.*).
- [x] 4. Formal model: background process value -> `formal/background_process` (643a3d474c). New passes; 3 main
      designs fail (b730652c3b overwrite, 7550800d8b invented exit, silent recover_from_checkpoint).
- [x] 5. Formal model: delegation child states -> `formal/delegation_child` (4db1e1b49e). New passes; main before
      92ede4c93e fails StoppedBeforeStartNeverRuns; 2 model-only variants. Also run.sh: TLC 1.8 temporal wording.
      StoppedBeforeStartNeverRuns has no real-code test: a call's task count is capped by max_concurrent_children,
      which is also its pool size, so a child is Queued only for the milliseconds before the pool starts it
      (tried 20:10: "Too many tasks" refusal). Guarded by design (children registered under the lock at dispatch).
- [x] 6. Formal model: gateway restart -> `formal/gateway_restart` (b9dd3af9f8). FAILS for the tree: cron runs and
      background delegations not counted by Runtime.work (reproduced on a real gateway:
      tmp/proofs/restart-cron-repro.diff, red), app-server sends not gated at the verdict. Handed to gateway-v1
      ("From proofs" in plans/gateway-v1.md). INVARIANTS.md rows 84d6224ae1.
- [ ] 7. Merge rewrite/first-principles before each merge point; checks.sh + area suites; record merge point.

## Measurement table (snapshot 87288d4c0f unless marked; updated as runs finish)
Coverage = coverage.py branch measurement of `hermes.<pkg>` in the pytest process and every Python child, under
the package's own tests (file prefix; `platform` -> gateway; else the most-imported package). Shown as
branches-only % / coverage.py's combined % (its headline figure with --branch). Bar: 75%.
Replays = main fix commits put back in the rewrite with a test going red; evidence named.
*lower bound: measured before 20:35, when the coverage hook started only in children that kept the test's
environment; differential tests that run `hermes` in a clean environment were not counted. From 20:35 the hook
reads the setting from the nearest ancestor (runs-v2, runs-wt2, runs-b2 use it).

| pkg | replays red (>=5) | cov own tests: branch / combined | shuffled x3 | notes |
|---|---|---|---|---|
| agent | 5: plans/agent.md step 4 (c1b4b62a49 ...; _refs/tmp/agent2/r4/replay) | 73.1 / 82.9 | pending | 461 passed |
| cli | 5: plans/cli-v1.md 19:30 (9a7feb56b3, ebd3434ee9, adee619279, #14676, #121230) | 36.7 / 48.6 (lower bound*) ; re-run v2 queued | pending | |
| core | 5: plans/core.md R4 MP1 (5a75ee30e4, 9a4c2892b6, 714013c493, b1e452e566, 770108ef16; _refs/tmp/core5/replay) | 72.6 / 81.5 (lower bound*) | pending | |
| cron | 5: plans/cron.md item 3 (a7702ffd76, 480722fe98, c84ef16384, 0c05be59f7, 3996bf7b3c) | 81.1 / 87.7 | pending | 152 passed |
| gateway | >5: plans/gateway-v1.md (718e4e2e7e, 1314b4b541, e3b8b6d32c, 51ca575994...), bots.md 5/5 + 6/6 | 71.9 / 81.9 (lower bound*) | pending | 7 failed under coverage incl. a real Hypothesis counterexample (test_gateway_session, seed in gateway-v1 "From proofs"); restart-when-idle gap handed to gateway-v1 |
| kanban | 5 (proofs): b8a149cf48, 37e89a7abe, 695d53981f, 9405cd0812, 5829fe1378 | before 61.3 / 74.7 (snap, runs-b2); after 65.4 / 78.1 (wt cd8156b7fe, runs-wt2; the create differential adds more) | 5 clean runs on the worktree (runs-wt2 22/33, runs-wt3 44/55; 66 running): 0 failed, 0 processes, 0 threads left | 2 differentials vs main added; 11 parity fixes |
| model | 5 (proofs): 027f587ea4, 6a99766424, f31621bf0a, b085de8e3c, 913b910434 (tmp/proofs/replay/model-*) | 69.0 / 79.9 | pending | 815 passed |
| plugins | >5: plans/plugin-api.md, plugins-v1.md (17d55a2032, 3b6b0e24e4, 33f3d96b99, b3946bb032, 0631710ae4 ...) | 63.8 / 75.2 | pending | 4 failed under coverage (bubblewrap differential x3, plugin slash in terminal UI): recheck in shuffled runs |
| rpc | 5 (proofs): 01c3262c4e, 34f2ce4cbd, 26f5606838, 0d9b67236a, 6d50abc580 (tmp/proofs/replay/rpc-*) | 74.2 / 84.8 | pending | 967 passed; + 2 own gaps fixed (formal/held_queue) |
| services | 10: plans/shipping.md (update 5, uninstall 5) | run 1 hung 77 min: `hermes import hand.zip` (test_a_hand_zipped_hermes_fold...) stuck in D state, kernel wait `request_wait_answer` (FUSE); killed; v2 queued | pending | host issue, see Log 20:30 |
| slash | 5: plans/slash.md session 5 | 45.5 / 59.1 (v2: children counted) - BELOW | pending | below the bar under its own tests; terminal-UI probes vs main found /steer and /insights differences + a /queue hang: handed to slash ("From proofs" in plans/slash.md) |
| store | 5: core5/replay s1 41eaac0771, s2 033c9f1baa, s3 5e0384bcda, s5 15b0786ecf (s4 10403e9e52 GREEN) + proofs 08946095d0 | 54.2 / 67.2 (v2) - BELOW | pending | 0% own-test coverage: approval_history, kanban_graph, routes; <20%: delegations, pets, room_files, kanban_transfer, profile_moves (tested only under other packages' names) |
| tools | >10: plans/tools.md (tools5/replay/results.txt), codemode.md 5, cli-migrate 3 | 62.5 / 72.3 (lower bound*); re-run v2 queued | pending | 1 failed under coverage (linear-time test) |

### Second pass on the merge-point copy (tmp/proofs/mp1 at bd4c883ee1, TUI bundle built), from 22:55
- Why: the snapshot had no `just tui build`, so ~12 terminal-UI tests failed there for that reason alone (cli,
  plugins); services could not be measured (the import hang, now fixed). Every remaining run goes on mp1.
- Two sets per package: own (prefix, else most-imported; as above) and wide = own + every test file that
  imports the package directly (`sets-mp1/<pkg>-wide.txt`). Many packages' behaviours are tested under the user
  surface's name (store's ledger under agent, pet studio under tools, approval history under cli), so "own" alone
  undercounts. Both are reported; the verdict uses branches-only.
- Queues (detached, `bin/queue4.sh`, at most 6-7 runs at once on a 24-core host at load ~32):
  jobs-mp1.txt (services cov + 3 shuffles), jobs-wide.txt (8 wide coverage runs), jobs-shuf-mp1.txt (36 shuffled
  runs, 12 packages x seeds 1-3). Bars: `bash tmp/proofs/bin/bars.sh`. Results in tmp/proofs/runs-mp1/.
- Shuffled triage of the snapshot's seed-1 runs (no order-dependent rewrite failure found):
  cli 13F/6E = terminal UI missing (env), AF_UNIX path too long (scratch path length, env), vault differential
  and slash differentials (also in file order: base), retention dry-run (clock minute boundary between sides),
  profile clone (main's pm worker hung in sync: host). gateway 8F/1E = Hypothesis counterexample (base, handed
  to gateway), pause differential [interrupt] (main's side answered late: load), LINE 403 (network), takeover/
  render (main's gateway could not start: host sync hang), AF_UNIX (env). plugins 3F = bubblewrap trust anchors
  (host), AF_UNIX, terminal UI missing.
- services shuffled seed 1 on mp1: 312 passed, 3 failed = test_services_setup_vs_main [existing-quick,
  first-blank-walk, first-blank-finish]: "Speech-to-Text (Local Whisper) ✓" vs main's "not installed": this
  worktree's venv has faster_whisper (the stt-whisper extra), main's environment and the main checkout's venv do not.
  Environment, not code; the differential assumes both sides have the same optional packages. Told services-setup.
- Results on mp1 so far: slash wide (24 files) 64.3 / 75.2 (branches / combined); cron shuffled s1 clean;
  services s1-s3: 3/4/5 failed, all in the setup differential (env + timing, told services-setup) and one
  kanban verbs clock-minute flake (fixed in the test, 50af0bf2d2); nothing left running.
- Finding about the measure itself: the project tests most behaviour through a surface (rpc `commands.run`, the
  CLI, the gateway), so a module is usually covered by tests named after another package. slash's automations
  (12.5% in its wide set) is driven end to end by tests/integration/test_cron_blueprints.py through rpc; store's
  delegation ledger by test_agent_delegation_delivery; store.approval_history by test_cli_approval_suggestions.
  So own/wide figures are lower bounds. A whole-suite coverage run (every package at once, every Python child)
  is armed to start through the host queue right after the MP1 full suite: bin/fullcov.sh -> fullcov/perpkg.txt.


## Measurement setup (scratch /home/dev/workspaces/_refs/tmp/proofs)
- Frozen snapshot worktree `snap` (detached at 87288d4c0f, own venv + node_modules) so commits here do not move
  the measured tree. `.pth` hook in snap's venv starts coverage in every Python child when COVERAGE_PROCESS_START
  is set (covlib = coverage 7.18.0 in scratch). Remove snap with `git worktree remove` when done.
- Sets: `bin/sets.py` -> `sets/<pkg>.txt`: file prefix names the package (`platform` -> gateway), else the
  package the file imports most; `none` (pm/, packaging, compat, shards: import no src/hermes package) left out.
- `bin/queue.sh 5` (detached, setsid) runs `jobs.txt` through `bin/run_one.sh MODE PKG SEED` (cov: branch
  coverage of hermes.PKG incl. subprocesses; shuf: seeded shuffle + leak checks). Results `runs/<mode>-<pkg>-<seed>/`
  (run.log, junit.xml, rc, procs-left.txt, threads.txt, docker-diff.txt, git-diff.txt). `bin/progress.sh` = bars.
  `bin/covreport.sh PKG [N]` combines and prints totals. A job with `rc` is skipped on re-run of queue.sh.

## Next (for whoever resumes this plan)
1. Full suite: `tail full/mp1.out` (tmp/proofs/full/mp1.out; homes full/mp1). If it passes apart from failures the
   base already has, record MP1 above with its numbers; else reproduce on the worktree. Then delete full/mp1 homes.
2. Shuffled runs: tmp/proofs/bin/queue2.sh (detached) works through jobs.txt; tmp/proofs/bin/table.sh prints the
   table rows (coverage + s1..s3 with processes/threads left). Copy them into the table. queue3.sh runs jobs-v2.txt.
3. Below the bar under own tests: slash 59.1, store 67.2, cli (v2 pending), tools (v2 pending). Raise with
   behaviour tests at their own interfaces (store: delegations ledger, approval_history, routes; slash: the probes).
4. Cleanup when done: `git worktree remove` tmp/proofs/snap and tmp/proofs/mp1; delete runs*/; remove
   `zz_proofs_coverage.pth` from the worktree's and snap's venvs.

## Log
- 18:20 worktree made; plan created; measurement queue started 18:24 (51 jobs, 5 at a time).
- 18:50 held_queue model + fix committed 503e35ab5e.
- 19:00-19:15 background_process, delegation_child, gateway_restart models; INVARIANTS rows; handoff to gateway-v1.
- 19:55 checks.sh clean on 8a8f28568e; formal/run.sh 19 models as expected (128 s). Frozen copy tmp/proofs/mp1
  at 8a8f28568e; full suite queued (full-suite.sh, homes tmp/proofs/full/mp1, out full/mp1.out).
  Measurement queue: old xargs queue stopped 20:00 (jobs kept running); bin/queue2.sh 4 starts the rest.
- 20:35 coverage hook reads COVERAGE_PROCESS_START from the nearest ancestor (clean-env children counted).
  kanban before (snap, new hook, runs-b2): 61.3 / 74.7; after (wt, runs-wt2): 65.4 / 78.1.
- 20:40 b1a97e3818 store attachments test (08946095d0 red); 33c342ffe2 create differential (+2 parity fixes).
- 20:50 kanban shuffled seed 11 on the worktree: 1 error = the run's leak check: main's pm workers left by my
  create differential (fresh main home per example). Fixed 92604c0533 (3 homes per module, main's helpers stopped).
  HOST NOTE: main's `pm/worker.py` processes hang in D state (uninterruptible IO) for an hour+, unkillable, also
  from other workers' tests (/tmp/pytest-of-dev/...): any test whose leak check sees them fails at teardown.
  Fresh kanban shuffles 44/55/66 on 92604c0533 -> runs-wt3.
- 20:30 HOST NOTE 2: processes hang in D state on `request_wait_answer` (a FUSE wait; WSLg's /mnt/wslg/doc is
  the only overlay/FUSE-backed mount visible): main's pm workers (10+, from many workers' tests) and the services
  run's `hermes import`. Any test whose leak check meets them fails at teardown (seen: 2 slash differentials, 3
  bubblewrap differentials). Lead: worth a host check; not a code bug in the rewrite as far as proofs can tell.
- 20:50 slash probes vs main (not committed) handed to slash.
- Replay evidence per plan (rough: main SHAs cited near "replay"): agent, cron, core(audit-measure), store (core.md),
  gateway (bots, gateway-v1, gateway), plugins (plugin-api, plugins-v1, ports), slash, tools (codemode, tools),
  cli (cli-v1 4 + cli-migrate 3), rpc 4, model 4; services 0 (shipping 5 touch services/update), kanban 0.
  Next: kanban is weakest (own-prefix branch cov 42.6%, no replays) -> raise it first.

## From gateway (2026-12-14 ~20:40 UTC): your two gateway notes
- test_gateway_session seed 221489006623585875148046723546042124661: passes at rw/gateway-v1-next 3dcea6c1a4 (the
  chat side of the held queue, harness 33, plus the teardown releasing held messages with /queue and a new
  held-waits invariant). Re-check after my MP5 lands.
- restart when idle vs cron runs / delegations / admissions (your 19:10 note): accepted, next on my list.

## From integration (W0, 2026-12-14 22:55 UTC): restore fsync, take the integration's version when you merge
Integration batch 15 carries 4e7a7c249d (same fix as your bd4c883ee1, made before I saw yours): restore.stage fsyncs
the staged files 32 at a time after staging. Measured on a 3,000-file home at load ~32: serial per-file fsync (your
version) 30-38 s, the pooled one 1.9-2.8 s, no flush 1.2 s. When you merge rewrite/first-principles, resolve
restore.py to the integration's side.
