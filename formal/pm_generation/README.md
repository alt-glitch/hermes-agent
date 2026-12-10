# pm_generation: the update lock, the code tree switch and generation collection

Bug classes: PM-01 (liveness of a lock or marker holder judged by pid), PM-02 (a killed or
concurrent multi-step tree move leaves a mixed tree), PM-03 (gc reclaims something in use, or
never reclaims). Report: `notes/bugclasses/pm-update-install.md`; arch survey
`notes/arch/pm-packaging.md` §4. PM-05 (restart/pause obligations) is not modeled (see Left out).

Three spec pairs:

| Pair | Machine | Old cfgs | New cfg |
|---|---|---|---|
| `UpdateLock*` | an updater that may be killed while it holds the update lock, and a later taker | `UpdateLockOld.cfg` (v2 marker), `UpdateLockOld_Legacy.cfg` (legacy breadcrumb), `UpdateLockOld_Takeover.cfg` (passes) | `UpdateLockNew.cfg` |
| `TreeSwitch*` | `hermes update` moving the checkout, launches, the launch-time restore | `TreeSwitchOld.cfg` (launch during the move), `TreeSwitchOld_Reused.cfg` (pid reuse) | `TreeSwitchNew.cfg` |
| `GenerationGc*` | generations of one environment, a build, a booting process, `hermes pm gc` | `GenerationGcOld.cfg` (side environments), `GenerationGcOld_Venv.cfg` (passes) | `GenerationGcNew.cfg`, `GenerationGcNew_Venv.cfg` |

## Invariant

- `NoWedge` (`UpdateLock*`): a dead holder never blocks a taker past the ceiling: once the
  holder is gone and the ceiling (20 min) has passed, a taker is refused only while a holder is
  alive.
- `NoLiveTakeover` (`UpdateLock*`): never two holders; a live holder's lock is never taken over.
- `NeverMixed` (`TreeSwitch*`): no process ever imports a code tree whose files come from two
  versions.
- `GcKeepsInUse` (`GenerationGc*`): gc never removes the selected generation, the one a running
  process runs from, or the one being built.
- `GcReclaimsUnused` (`GenerationGc*`): a gc pass leaves nothing behind that nothing uses, once
  it is past the grace.

## Harm

- `NoWedge`: `hermes update` reports "Another Hermes update is already running (started 0s ago,
  process N)" for a day or more after the updater died, naming an unrelated process; with the
  legacy breadcrumb, automatic dependency repair never runs and every source-update completion
  fails with "an update is still running" for as long as that unrelated process lives.
- `NoLiveTakeover`: two updaters write one checkout (holds in the old code).
- `NeverMixed`: a launch runs half old, half new code: import errors, or worse, old callers
  against new callees with no error.
- `GcKeepsInUse`: a running process loses its interpreter or modules under it (holds in the old
  code for the app venv).
- `GcReclaimsUnused`: every changed requirement of a side environment
  (`hermes pm environment <name>`, the test environment) leaves a full venv on disk forever;
  `hermes pm gc` reports "removed 0" and the disk fills.

## Old code ↔ actions

Paths are in the baseline at 770108ef16.

| Action | Old code | What it does |
|---|---|---|
| `P1Acquires` | `hermes_cli/update_lock.py:UpdateLock.acquire` (1572) → `_acquire_checkout` (1174) → `_claim_marker` (1601, body at 1614) | flock on `<git dir>/hermes-update.lock`, then the marker `<root home>/.hermes-update-in-progress` = `pid / started_at (int(time.time())) / ct:<creation time>`. Legacy: an older version wrote `<checkout>/.update-incomplete` = `pid=N` and held no lock the readers check |
| `P1Finishes` | `UpdateLock.release` (1689) | marker, then lock, released |
| `P1IsKilled` | SIGKILL, OOM, power loss | the kernel drops the flock; the marker stays |
| `PidReused`, `CeilingPasses` | the process table, the wall clock | P1's pid number goes to an unrelated process (reboot, pid namespace, wrap); its creation time may be unreadable (`process_create_time` → None: Windows other-user/elevated, Linux `hidepid`); time passes |
| `P2TriesToAcquire` (v2) | `_claim_marker`: `_publish_exclusive` fails → `marker_mutex` → `_read_marker` → `_live_partners` (905) → `_Marker.owner_live` (625) → `_identity_live` (345) → `_incarnation` (327) → `_adopt_or_refuse` (1666) | unreadable creation time: verdict None, so `age <= UPDATE_MARKER_MAX_AGE_SECONDS` (45) decides, and a `started_at` ahead of the reader's clock gives a negative age, which always passes: live, refused |
| `P2TriesToAcquire` (legacy) | `hermes_cli/_early_recovery.py:recover_if_needed` (1397, check at 1434); `hermes_cli/venv_sync.py:_finish_source_update` (705) | `_marker_owner_is_live` (194): the bare pid answers `_pid_is_running` (149, `os.kill(pid, 0)`, PermissionError counts as live); no creation time, no age ceiling |
| `P2Retries`, `P2Finishes` | the user runs it again | |
| `UpdaterArmsMove` | `hermes_cli/update_cmd_commit.py:arm_commit_point` (267) → `arm_tree_move` (290) | durable `<git dir>/hermes-update-pull` = `pid=<updater pid>`, `pre`, `target`, written while the updater holds the checkout lock |
| `GitWritesFile`, `GitMovesHead` | `hermes_cli/update_cmd.py:_move_checkout_to` (called at 1119) | git rewrites the live checkout in place, file by file, and moves HEAD last |
| `UpdaterRetiresMarker` | `update_cmd.py:1133` | `pull_marker.unlink()` once git exited 0 |
| `UpdaterIsKilled` | SIGKILL / power loss of the update tree | lock dropped, marker and half-written tree stay |
| `LaunchRuns` | every entry point: `hermes_bootstrap.py:659`, `hermes_cli/main.py:28`, `run_agent.py:23` → `_early_recovery.restore_interrupted_pull` (933) | checkout lock held: prints "Not repairing the checkout now" and returns False (991-994, under `_checkout_custody` 1002); else `_restore_holding_claim` (1167) skips the repair when `_claim_owner_alive` (1043): the bare pid answers `os.kill(pid, 0)` and the marker is younger than `_INTERRUPTED_PULL_MAX_AGE_SECONDS` (216, 10 min). On False the caller imports the checkout as it is |
| `InstallerStartsBuild` | side: `pm/operations.py:_ensure_generation` (250, `gen-<uuid>` at 309); venv: `pm/install.py` sync under `installs/<key>/locks/install.lock` | mkdir the new generation and build into it, holding the install lock |
| `InstallerSelects` | side: `flush_before_selecting`, `_write(root / "active.json")` (315-318); venv: `facts.json` `packages.venv` | the atomic selection record; "the prior generation survives both successful replacement and failed builds" (docstring, 256) |
| `InstallerIsKilled` | SIGKILL skips the `except BaseException: rmtree` (319-321) | partial generation stays |
| `ProcessBootsLocked`, `ProcessReadsUnlocked`, `ProcessLeases`, `ProcessRereads`, `ProcessExits` | `pm/environments.py:activate_dependencies` (689), `committed_venv` (365); `hermes_cli/runtime_state.py:lease_directory` (174) | venv: read and lease under the lock, or read → lease → re-read until stable; side environments are not leased |
| `GcRuns` | `pm/cli.py:cmd_gc` (628-654) → `_gc_store`, `hermes_cli/runtime_state.py:collect_generations` (219, `min_age_seconds=86400`), `pm/runtime.py:collect_runtime_generations`, `pm/install_states.py:collect_orphan_install_states` | sweeps the store, the app venv generations and PM runtime generations; nothing visits `<home>/environments/<name>/gen-*` |

## Bounds

Two processes and one taker retry (`UpdateLock*`); two files and one launch at a time
(`TreeSwitch*`); two generations, one build, one booting process (`GenerationGc*`).

From `formal/run.sh pm_generation` (5 s for all eleven runs):
`UpdateLockOld=fail:NoWedge (84 states); UpdateLockOld_Legacy=fail:NoWedge (44 states); UpdateLockOld_Takeover=pass (156 states); UpdateLockNew=pass (79 states); TreeSwitchOld=fail:NeverMixed (80 states); TreeSwitchOld_Reused=fail:NeverMixed (76 states); TreeSwitchNew=pass (87 states); GenerationGcOld=fail:GcReclaimsUnused (66 states); GenerationGcOld_Venv=pass (108 states); GenerationGcNew=pass (108 states); GenerationGcNew_Venv=pass (108 states)`.

## Left out

- PM-05 (pause and restart obligations across a crash) is not modeled: an earlier probe
  (`tmp/formal/pm_generation/pm05-probe/c3_left_pending.py`) was cut off by the host crash with
  no recorded result, and the obligation records (pause record, host obligation, fleet inventory,
  serve obligations) are too many to model honestly in the time left.
- `UpdateLock*`: the marker mutex, delegates and hand-off partners, the R6 rule (a dead marker
  over a checkout lock held by the dead owner's child) and the empty in-flight marker are left
  out; `NoLiveTakeover` holds through the kernel lock alone.
- `TreeSwitch*`: ZIP installs (`update_cmd_zip.py`), rollback moves, user edits to tracked files
  (PM-04), symlinks and the recovery closure are left out; a tree is two files.
- `GenerationGc*`: store entries, tool pins, PM runtime generations and orphan install states
  are not modeled; only the app venv family and the side environment family.
- Liveness ("a dead holder is eventually reclaimed") is phrased as the safety rule `NoWedge`
  over a `late` flag rather than a temporal property.

## Old design counterexample

TLC: `UpdateLockOld.cfg` violates `NoWedge` in 5 steps (raw TLC trace; `chart-old/report.md`
gives an equivalent order):

1. `hermes update` (P1) takes the checkout lock and publishes its v2 marker; P1's wall clock is
   ahead of the clock later readers will have (`mAhead`).
2. P1 is killed: the kernel drops the checkout lock; the marker stays.
3. P1's pid number goes to an unrelated process whose creation time cannot be read.
4. More than 20 minutes pass.
5. A second `hermes update` takes the free checkout lock, judges the marker: pid alive,
   creation time unknown, age negative, so live; it refuses with "another update is running".

`UpdateLockOld_Legacy.cfg` violates `NoWedge` in 5 steps: an older updater writes
`.update-incomplete` (`pid=N`, no lock), is killed, its pid is reused, time passes, and the
launch-time repair finds the pid alive and treats the update as running.

`TreeSwitchOld.cfg` violates `NeverMixed` in 3 steps (`chart-old-tree/report.md`):
`hermes update` arms the move; git writes one file in place; a launch finds the checkout lock
held, prints "Not repairing the checkout now", returns False and imports the half-moved tree.

`TreeSwitchOld_Reused.cfg` violates `NeverMixed` in 5 steps (`chart-old-tree-reused/report.md`):
arm, git writes one file, the updater is killed, its pid number is reused within 10 minutes, a
launch judges the marker's owner alive, skips the restore and imports the half-moved tree.

`GenerationGcOld.cfg` violates `GcReclaimsUnused` in 4 steps (`chart-old-gc/report.md`): a day
passes; a side environment build starts and selects the new generation; `hermes pm gc` runs and
leaves the old, unselected, unused generation.

`UpdateLockOld_Takeover.cfg` (`NoLiveTakeover`) and `GenerationGcOld_Venv.cfg` (both gc
invariants for the app venv) pass: those parts of the old design hold.

## Replay on the real old code

```
V=/home/dev/workspaces/_refs/baseline-home/installs/d556304942465951/environments/7157f3a74a714911bda81c415b8b479c/venv/bin
BENCH_HOME=/home/dev/workspaces/_refs/tmp/formal/pm_generation/home-$RANDOM \
  /home/dev/workspaces/_refs/b.sh $V/python formal/pm_generation/replay_old.py
```

Each section runs in its own subprocess with its own `HERMES_HOME`, `HERMES_RUNTIME_DIR` and
`HOME` (b.sh points `HERMES_RUNTIME_DIR` at the shared baseline store, so every section overrides
it, and E refuses to run gc unless every root it sweeps is under `BENCH_HOME`). Updaters are real
subprocesses running the real `UpdateLock.acquire` and `arm_tree_move`, killed with SIGKILL.
Patched, all true externals: the process table for the one reused pid number
(`update_lock._pid_alive` / `process_create_time` in A, `os.kill(pid, 0)` in B and D: a pid
cannot be handed out on demand without root); the clock (P1's wall clock a day ahead and 25
minutes passing in A, the breadcrumb's mtime in B, a generation's age in E); in E the PM
toolchain lookup and the uv build (a stdlib `venv.create` into the same path); in C and D the
target blob written in place stands for git's own file write. Each section has a control on the
same state without the counterexample's condition, which shows the real code does the right
thing there. Output (trimmed):

```
=== A: UpdateLockOld.cfg -> NoWedge
1. P1Acquires: `hermes update` (pid 91515, clock a day ahead) UpdateLock.acquire() -> True; marker b'91515\n1797002505\nct:1796916104.180\n'
2. P1IsKilled: SIGKILL; checkout lock held now: False; marker still there: True
3. PidReused: pid 91515 now names an unrelated live process whose creation time cannot be read
4. CeilingPasses: 25 minutes later (the 20-minute UPDATE_MARKER_MAX_AGE_SECONDS ceiling has passed)
5. P2TriesToAcquire: UpdateLock.acquire() -> False; holder pid 91515; judge_marker -> ('live', 91515, None); marker age seen -84900 s
   ✗ Another Hermes update is already running (started 0s ago, process 91515).
   controls: clocks in step -> ('dead', None, None); reused pid's creation time readable -> ('dead', None, None)
=== B: UpdateLockOld_Legacy.cfg -> NoWedge
1. P1Acquires: an older `hermes update` (pid 91557) wrote .update-incomplete: 'pid=91557\n' (no lock)
4. CeilingPasses: the breadcrumb is 343 days old
5. P2TriesToAcquire: _marker_owner_is_live -> True; recover_if_needed -> False, repair_dependencies called 0 times; _finish_source_update -> RuntimeError: an update is still running; wait for it to exit, then relaunch Hermes
   control, same breadcrumb with pid 91557 not reused: recover_if_needed -> True, repair_dependencies called 1 times, breadcrumb left: False
=== C: TreeSwitchOld.cfg -> NeverMixed
1. UpdaterArmsMove: `hermes update` (pid 91572) UpdateLock.acquire() -> True; arm_tree_move wrote hermes-update-pull: ['pid=91572', 'pre=8590c469…', 'target=c0d8bb24…']
2. GitWritesFile(b): b.py now holds the target; on disk {'a': 'pre', 'b': 'post'}; HEAD still 8590c469 (pre)
3. LaunchRuns: restore_interrupted_pull -> False ('⚠ Not repairing the checkout now: ✗ Another Hermes update is already running (started 3s ago, process 91572).'); the launch imports {'a': 'pre', 'b': 'post'}
   control, after the updater is killed (no pid reuse): restore_interrupted_pull -> True; imports {'a': 'pre', 'b': 'pre'}; marker left: False
=== D: TreeSwitchOld_Reused.cfg -> NeverMixed
2. GitWritesFile(a): a.py now holds the target; on disk {'a': 'post', 'b': 'pre'}; HEAD still f3fb059b (pre)
3. UpdaterIsKilled: SIGKILL; checkout lock held: False; marker left: True
4. PidReused: pid 92063 names another live process (marker 0 s old, younger than _INTERRUPTED_PULL_MAX_AGE_SECONDS = 600)
5. LaunchRuns: restore_interrupted_pull -> False (_claim_owner_alive: the marker's pid answers os.kill(pid, 0)); the launch imports {'a': 'post', 'b': 'pre'}
   control, same state without the reuse: restore_interrupted_pull -> True; imports {'a': 'pre', 'b': 'pre'}
=== E: GenerationGcOld.cfg -> GcReclaimsUnused
0. Init: `hermes pm environment replay-side` built and selected gen-41f3c976
1-2. InstallerStartsBuild, InstallerSelects: a changed requirement built and selected gen-031000da; active.json names gen-031000da
3. GraceElapses(gen-41f3c976): two days old, nothing runs from it
4. GcRuns: `hermes pm gc` -> 'gc: removed 0, kept 0; removed 0 dependency generations, 0 PM runtime generations, 0 install state dir(s) of deleted checkouts'
   environments/replay-side still holds ['gen-031000da', 'gen-41f3c976']; selected gen-031000da

REPRODUCED: NoWedge (UpdateLockOld.cfg), NoWedge (UpdateLockOld_Legacy.cfg), NeverMixed (TreeSwitchOld.cfg), NeverMixed (TreeSwitchOld_Reused.cfg), GcReclaimsUnused (GenerationGcOld.cfg) on the real baseline code
```

Verdict: all five counterexamples reproduced on the real baseline code (exit 0). A needs both of
its conditions together (a clock stepped back after the marker was written, and a reused pid
whose creation time cannot be read); the controls show either alone is judged dead. B needs
only a reused pid: `_pid_is_running` also counts another user's process (PermissionError) as live.

## Design rule

1. **The kernel lock is the only authority on liveness** (`UpdateLockNew.tla`). The update lock
   is a `hermes_core.proc.Lease`: a `hermes_core.fs.FileLock` (flock / LockFileEx) plus a record
   naming the holder's `ProcessId` (pid and start time), written while the lock is held. The
   kernel drops the lock when the holder dies, so a taker that gets the lock is right to take it
   and a taker that does not is facing a live holder. The record is advisory (display, signals);
   no reader judges a pid, an age or a clock, and legacy breadcrumbs are read once at migration,
   never as a liveness signal.
2. **Never edit a live tree; switch generations with one pointer** (`TreeSwitchNew.tla`). An
   update builds the target as a complete sibling tree, flushes it, and then rewrites the one
   selection record (`atomic_write`). A launch reads the selection once, leases that tree and
   imports every module from it. There is no restore step and nothing to judge: a kill at any
   point leaves the selection on a whole tree.
3. **One collector, one reference rule, every family** (`GenerationGcNew.tla`). App venvs, side
   environments and code trees are generations of registered family roots; a generation is in
   use exactly when the selection names it or a kernel lease pins it (every process that runs
   from one leases it, side environments included); `pm gc` sweeps every registered root under
   the family lock.

ARCHITECTURE.md maps: `proc.Lease` and `fs.FileLock`, `fs.atomic_write` (layer 0), `pm` (layer
1). ARCHITECTURE.md should add the `Generation` family (root, selection record, lease, one
collector) as the `pm` layer-1 shape, and state that the code tree itself is a generation.

## New design chart

`chart/chart.mmd` (`UpdateLockNew.cfg`, 79 states; the view hides the end-state no-op
`BothFinished`; pid reuse and the ceiling passing stay in one chart state, since nothing reads them):

```mermaid
stateDiagram-v2
  s0: No update yet
  s1: Update running
  s2: Second update running
  s3: Update finished
  s4: Second update finished
  s5: Updater killed, its marker left
  s6: Update running, a second one refused
  [*] --> s0
  s0 --> s1: you run #96;hermes update#96;
  s0 --> s2: a second #96;hermes update#96; takes the lock
  s1 --> s3: the update finishes
  s1 --> s5: the updater is killed
  s1 --> s6: a second #96;hermes update#96; is refused
  s2 --> s4: the second update finishes
  s3 --> s2: a second #96;hermes update#96; takes the lock
  s5 --> s2: a second #96;hermes update#96; takes the lock
  s6 --> s1: you try again
  s6 --> s3: you try again
  s6 --> s5: you try again
```

`chart-tree/chart.mmd` (`TreeSwitchNew.cfg`, 87 states; files written into the new tree stay in
one chart state):

```mermaid
stateDiagram-v2
  s0: Old tree selected
  s1: Old tree selected, new tree being built beside it
  s2: Old tree selected#59; a launch imports from the old tree
  s3: Updater killed, old tree still selected
  s4: Old tree selected, new tree being built beside it#59; a launch imports from the old tree
  s5: Updater killed, old tree still selected#59; a launch imports from the old tree
  s6: New tree selected
  s7: New tree selected#59; a launch imports from the new tree
  s8: New tree selected#59; a launch imports from the old tree
  [*] --> s0
  s0 --> s1: #96;hermes update#96; starts building the new tree
  s0 --> s2: Hermes is launched
  s1 --> s3: the updater is killed
  s1 --> s4: Hermes is launched
  s2 --> s4: #96;hermes update#96; starts building the new tree
  s3 --> s5: Hermes is launched
  s4 --> s5: the updater is killed
  s2 --> s0: the launch imports a module
  s1 --> s6: the selection switches to the new tree
  s4 --> s1: the launch imports a module
  s6 --> s7: Hermes is launched
  s4 --> s8: the selection switches to the new tree
  s5 --> s3: the launch imports a module
  s7 --> s6: the launch imports a module
  s8 --> s6: the launch imports a module
```

`chart-gc/chart.mmd` (`GenerationGcNew.cfg`, 108 states; a day passing and a process booting or
exiting stay in one chart state unless they change what is in use):

```mermaid
stateDiagram-v2
  s0: Old generation selected
  s1: Building a new generation
  s2: Build killed, partial generation left
  s3: New generation selected, old one kept
  s4: New generation selected, old one kept#59; a process runs from the old one
  s5: New generation selected, old one gone
  s6: Build killed, partial generation removed
  [*] --> s0
  s0 --> s1: an install starts a new generation
  s1 --> s2: the install is killed
  s1 --> s3: the install selects it
  s1 --> s4: the install selects it
  s4 --> s3: the process exits
  s2 --> s6: #96;hermes pm gc#96; runs
  s3 --> s5: #96;hermes pm gc#96; runs
```

## Property test

- PM-01: Hypothesis `RuleBasedStateMachine` with real child processes calling `Lease.acquire` on
  a temp lock, paused at generated points and SIGKILLed, plus a fake process table (pid reuse,
  unreadable start time) and a stepped clock fed to every reader: at most one live holder, and
  the first acquire after the holder dies succeeds whatever the record says. A second test over
  `judge(record, world)`: never "live" for a dead holder whose lock is free.
- PM-02: Hypothesis stateful over the rewrite's tree switch: generate pre and post trees and a
  kill index into the build; interleave launches (each records the version of every module it
  imports); every launch imports one version only, and after any kill the selection names a
  whole tree.
- PM-03: Hypothesis `RuleBasedStateMachine` over every generation family: publish, select, boot
  (lease), exit, kill a build, advance the clock, `pm gc`; safety: every selected or leased
  generation exists; reclaim: after processes exit and the grace passes, a gc pass leaves only
  selected generations, in every family.

## Coverage

Baseline 770108ef16: `hermes_cli/update_lock.py` (`UpdateLock.acquire`, `_claim_marker`,
`_live_partners`, `_Marker`, `_identity_live`, `_incarnation`, `judge_marker`,
`describe_holder`), `hermes_cli/_early_recovery.py` (`_pid_is_running`,
`_marker_owner_is_live`, `recover_if_needed`, `restore_interrupted_pull`, `_checkout_custody`,
`_restore_holding_claim`, `_claim_owner_alive`), `hermes_cli/venv_sync.py`
(`_finish_source_update`), `hermes_cli/update_cmd_commit.py` (`arm_commit_point`,
`arm_tree_move`), `hermes_cli/update_cmd.py` (the move and the marker retirement),
`pm/operations.py` (`ensure_environment`, `_ensure_generation`), `pm/cli.py` (`cmd_gc`),
`hermes_cli/runtime_state.py` (`collect_generations`, `lease_directory`), `pm/environments.py`
(`activate_dependencies`).

Regenerate (the specs extend only `Naturals`, so statechart reads them in place; run it from a
scratch copy so TLC's `states/` stays out of the model dir):

```
formal/run.sh pm_generation
JAVA=... TLA2TOOLS=... statechart UpdateLockNew.tla --config UpdateLockNew.cfg --view view.mjs --out chart
JAVA=... TLA2TOOLS=... statechart TreeSwitchNew.tla --config TreeSwitchNew.cfg --view view.mjs --out chart-tree
JAVA=... TLA2TOOLS=... statechart GenerationGcNew.tla --config GenerationGcNew.cfg --view view.mjs --out chart-gc
JAVA=... TLA2TOOLS=... statechart UpdateLockOld.tla --config UpdateLockOld.cfg --view view.mjs --out chart-old
(likewise chart-old-legacy, chart-old-tree, chart-old-tree-reused, chart-old-gc)
```
