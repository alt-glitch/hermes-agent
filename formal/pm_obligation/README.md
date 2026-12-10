# pm_obligation: restart and pause obligations of `hermes update`

Bug class: PM-05 (restart or pause obligations get lost). Report:
`notes/bugclasses/pm-update-install.md` § PM-05; arch survey `notes/arch/pm-packaging.md` §4.
Sibling model: `formal/pm_generation/` (update lock, tree switch, generation gc).

One spec pair, `RestartObligation{Old,New}.tla`: one bare, profile-mapped POSIX
`hermes gateway run` process G; one `hermes update` that asks it to drain at the commit point;
one SIGKILL of the updater at any step; the completion's relaunch and watcher; the next launch's
recovery.

## Invariant

- `ObligationKept`: every gateway the update paused or stopped is running on the code on disk
  as a successor incarnation, or is owed: `asked => RunningSuccessor \/ Owed`, where `Owed` is
  "a durable record names G (the pause record or the host restart obligation; the ledger in the
  new design), a relaunch watcher waits for G, or the live updater holds G". This is
  `paused ∪ stopped ⊆ running_new ∪ owed`, checked at every step.
- `DischargeBySuccessor`: an owed entry is cleared only once a successor incarnation of G runs
  the code on disk, after the update committed (or died before committing).

## Harm

- `ObligationKept`: a gateway the update asked to exit goes down for good. It finishes its turn,
  exits 75, and nothing relaunches it or warns about it: no paused-gateway record, no host
  obligation, no warning at the next launch. The chats it served get no answer until someone
  notices and runs `hermes gateway run`.
- `DischargeBySuccessor`: the durable record forgets G while G's asked incarnation still runs
  and will exit. From then on only the updater's memory owes G, so any exit of the updater
  before the host obligation is armed loses it (the harm above).

## Old code ↔ actions

Paths are in the baseline at 770108ef16 (`hermes_cli/` unless stated).

| Action | Old code | What it does |
|---|---|---|
| `UpdaterRecordsPause` | `update_cmd_posix_pause.py:_pause` (791) → `update_pause_record.py:record_pause` (783), `mark_stop_requested` (486) at 826-829 | writes `.hermes-update-paused-gateways.<key>.json` naming G (pid, ct, argv, home) under a kernel-locked mutex before any stop |
| `UpdaterAsksGatewayToDrain` | `_stop_gateways` (532): `mark_stop_sent` (547), `_ask_to_drain` (448, ACK at 465-470); gateway side `gateway/run_bootstrap.py:_pause_for_update_handler` (362) → `gateway/restart_when_idle.py:request_service_restart` (342) | G ACKs `pausing`; from now on it exits 75 at its first idle moment (`gateway/run_shutdown.py:2040-2042`); a bare G has no supervisor to relaunch it |
| `GatewayGoesIdleAndExits` | `gateway/restart_when_idle.py:_restart_when_idle` (294) → `runner.stop(restart=True, service_restart=True)` (326) | G's turns finish; exit 75 |
| `UpdaterSeesGatewayExit` | `_stop_gateways` wait loop (576-585), `_disarm` (621), `_pause` → `pause_record.sync` (861) | the record still owes G: "Paused for the update" |
| `DrainBudgetRunsOut` | `_stop_gateways` (592-594) → `_leave_running` (597: G into `_LEFT_PENDING`/`token["left_pending"]` 612-614, out of the token 615-618) → `PauseRefused` → `_pause`'s rollback (851-860): `resume_paused_set` (885, nothing to start, `resume_needed=False` 924) → `pause_record.sync` (859) → `discharge` (556) → `_retire` (632) | G's entry is retired (its pause id goes on `.retired`, the record is unlinked) while G still runs and will exit; G is now owed only in the updater's memory. Introduced by f7cd1f45b2 ("survivors that took the drain leave the token") |
| `UpdaterArmsCommit` | `update_cmd_commit.py:arm_commit_point` (267) → `claim_commit_gate_or_refuse` (245: pause 254, `claim_commit` 257) → `arm_commit_obligations` (125 → `update_cmd_fleet.py:_write_fleet_restart_pending_marker` 67 → `update_host_obligation.py:arm_host_obligation` 134) | the host restart obligation (inventory-less) is armed only here, after the pause returned |
| `UpdaterMovesCheckout` | `arm_tree_move` (290), `update_cmd.py:_move_checkout_to` (1019, called at 1119), marker unlink (1133) | the checkout holds the new code |
| `CompletionResumesPausedGateway` | `update_cmd_windows.py:_resume_windows_gateways_after_update` (1600) → `update_cmd_posix_pause.py:resume_paused_set` (885) → `_relaunch_bare` (672) | relaunch from argv, wait until the new pid serves the home, then the record is discharged |
| `UpdaterFinishes` | `update_cmd_fleet.py:_restart_manual_gateways` (1608: `_prepare_profile_gateway_update_restart` 1641 → `gateway.py:launch_detached_profile_gateway_restart` 994; left-pending 1657) | arms a detached watcher for a still-running profile gateway; finds nothing for one already gone |
| `WatcherRelaunchesGateway` | `gateway.py:_spawn_gateway_restart_watcher` (1010, via 991/997) | waits for the old pid to exit, relaunches |
| `HostObligationDischarged` | `update_cmd_fleet.py:_marker_only_restart_obsolete` (354), `update_host_obligation.py:mark_host_restart_completed` (415) | clears the host record once every live gateway is current (modeled: only with G's successor running) |
| `UpdaterIsKilled` | SIGKILL, OOM, a closed console | memory, `_LEFT_PENDING` and the `atexit` resume go |
| `LaunchResumesPausedGateway`, `LaunchDropsUnaskedGateway` | `update_pause_record.py:recover` (1070) → `orphans` (693; returns `[]` at 698 when no record or claim exists) → `claim` (736) → `_resume_fenced` (980): `drop_never_stopped` (877), `split_draining` (893), `_hand_back` (1051) | resumes an asked, exited G from the record; drops a never-asked one; keeps a still-draining one owed |

## Bounds

One gateway, one successor incarnation, one update, one updater kill (dead is terminal), the
checkout move atomic. From `formal/run.sh pm_obligation` (2 s for all three runs):
`RestartObligationOld=fail:ObligationKept (40 states); RestartObligationOld_Discharge=fail:DischargeBySuccessor (23 states); RestartObligationNew=pass (36 states)`.
No `CONSTRAINT`; `NoDeadlock` is checked (end states take the labeled no-op `Finished`).

## Left out

- Supervised gateways: a systemd unit or launchd job left pending exits 75 and its supervisor
  relaunches it from whatever the checkout holds, so the hole needs a bare gateway. Supervisor
  stop/start, `_escape_cgroup`, `--force` (`update_cmd_force_stop.py`), Windows (its pause runs
  before the fetch, `update_cmd_windows.py`) and serve/dashboard reminders
  (`update_serve_obligations.py`, which name runtimes the update never stops) are not modeled.
- The host obligation is counted as owing G whenever it is armed, and cleared only by G's
  successor. That is generous to the old design: the catch-up restart only touches live
  gateways, and an inventory-less record on a host with no live gateway is cleared by
  `_discharge_gatewayless_marker` (`update_cmd_fleet.py:333`, reached at 419) once every
  profile's `gateway_state.json` says `stopped` (`update_cmd_fleet_gatewayless.py:31`,
  `update_receipt.py:1393`), which a clean exit 75 writes. The docstring of
  `update_cmd_fleet_verify.py:_record_owed_gateway_inventory` (222) names that path. So the real
  loss window is likely wider (a kill after the host arm, before the fleet restart); not
  replayed, a guess.
- Non-crash siblings, read in the code and not replayed: in the same window a dashboard cancel
  at `claim_commit` (`update_cmd_commit.py:259-263` → `rollback_cancelled_pause`, which returns at
  `update_cmd_posix_pause.py:736` because the rollback set `posix_stopped` False) or a failed arm
  (`update_cmd_commit.py:279-286`) ends the update with G still holding its pending exit and
  nothing owing it.
- A left-pending G that exits between the move and the completion's fleet restart is not found
  by `_restart_manual_gateways` (it scans live pids); the model keeps it owed by the host record.
- Torn trees and the tree gate (`tree_is_whole`) are modeled in `formal/pm_generation/`
  (TreeSwitch); here the move is one step. Claims, `.retired` copies, adoption by a second
  update, relaunch backoff and multiple profiles are left out.
- The earlier probe `tmp/formal/pm_generation/pm05-probe/c3_left_pending.py` (exit by
  `os._exit`, never recorded) is superseded by `replay_old.py` (an external SIGKILL at the
  model's step, a real gateway process that exits 75, a control).

## Old design counterexample

TLC on `RestartObligationOld.cfg`: `ObligationKept` is violated. Shortest path
(`chart-old/report.md`):

1. `_pause` writes the paused-gateway record naming G (`record_pause`, `mark_stop_requested`).
2. `_stop_gateways` records the stop as sent and asks G over the control socket; G ACKs
   `pausing` and will exit 75 once idle.
3. The drain budget runs out with G still busy: `_leave_running` moves G to `_LEFT_PENDING`, the
   rollback finds nothing to resume and `sync()` retires the record. G is owed only in the
   updater's memory.
4. The updater is killed before `arm_commit_obligations` arms the host obligation. G is
   draining and nothing owes it; when its turn ends it exits 75 for good.

`RestartObligationOld_Discharge.cfg`: `DischargeBySuccessor` is violated by steps 1-3 alone
(raw TLC, 23 states): the record's entry for G is cleared while G's asked incarnation still runs.
No crash is needed for that one.

## Replay on the real old code

```
V=/home/dev/workspaces/_refs/baseline-home/installs/d556304942465951/environments/7157f3a74a714911bda81c415b8b479c/venv/bin
BENCH_HOME=/home/dev/workspaces/_refs/tmp/formal/pm_obligation/home-$RANDOM \
  /home/dev/workspaces/_refs/b.sh $V/python /home/dev/workspaces/_refs/wt/formal/formal/pm_obligation/replay_old.py
```

Real processes, all started by the replay: G (a gateway stand-in that, once it has accepted the
pause, exits 75 when its turn ends, as `request_service_restart` makes a gateway with no
supervisor do); the updater, running the real `arm_pause` and `arm_commit_point` (the whole
`_pause` path above, `update_pause_record` writes and retirement under its kernel mutex, the
cancel gate's `claim_commit`), SIGKILLed at the call of `arm_commit_obligations`; the next
launch, running the real `update_pause_record.recover`. Patched, all true externals:
systemd/launchd discovery (none on this host) and the process-table scan for `gateway run`
command lines (returns G); the control-socket exchange (`pause_gateway_for_update` delivers
the request to G as SIGUSR1 and returns the real handler's ACK shape) and the loop-liveness
probe ("alive"); the clock (drain budget 1 s, control 3 s); the crash point (a hook at
`arm_commit_obligations` that reports and blocks until the SIGKILL). Each process gets
`HERMES_HOME`, `HERMES_RUNTIME_DIR`, `HOME`, `XDG_STATE_HOME`, `HERMES_GATEWAY_LOCK_DIR` under
`BENCH_HOME` and `GIT_OPTIONAL_LOCKS=0` (the pause's `git status` of the baseline tree is
read-only). Output (4 s):

```
0. Init: bare gateway G (pid 1964109) serves hermes-home with a turn in flight; no record, no host obligation
1. UpdaterRecordsPause: record_pause + mark_stop_requested wrote .hermes-update-paused-gateways.d55630494246.json: pause_id=e4338f0b, unmapped pids=[1964109], stop_requested=['1964109']
2. UpdaterAsksGatewayToDrain: mark_stop_sent recorded stop_sent=['1964109']; G (pid 1964109) ACKs pause-for-update: pausing=True (exits 75 at its first idle moment)
     | ⏳ Waiting up to 1s for in-flight turns on gateway PID 1964109 to finish before the update...
     | ↻ gateway PID 1964109: still running live work — left running; it exits once idle (start it again with `hermes gateway run` if nothing relaunches it). `hermes update --force` stops it now.
3. DrainBudgetRunsOut: _leave_running dropped G from the token (unmapped=[], left_pending=[[1964109, 1215364]], in memory only)
     | ⚠ Could not pause every gateway (gateway PID 1964109 still running live work past the 1s wait); restarting them, the update continues without the pause
   at arm_commit_obligations (host obligation not yet armed): record exists=False, claims=[], retired ids=['e4338f0b'] (pause_id e4338f0b), G same incarnation alive=True, left_pending=[[1964109, 1215364]] (memory only)
4. UpdaterIsKilled: SIGKILL of the updater (pid 1964123) at arm_commit_obligations; exit -9
5. (past the trace) GatewayGoesIdleAndExits: G's turn finishes; it exits 75 (restart requested, no supervisor)
6. (past the trace) the next launch runs update_pause_record.recover; LaunchResumesPausedGateway has nothing to resume: record exists=False, claims=[], orphans()=[], host obligation armed=False (its path under BENCH_HOME: True); gateways ever started: ['1964109.started']
=== control: same steps, G goes idle inside the drain budget
     | ⏸ Paused for the update: gateway PID 1964648 (restarted after the dependency step)
   G exited 75 inside the budget; at the same crash point the record exists=True; after the SIGKILL the next launch's orphans()=[{'file': '.hermes-update-paused-gateways.d55630494246.json', 'unmapped': [1964648], 'argv_known': True}]: recover() would claim it and replay G's argv
REPRODUCED: DischargeBySuccessor (RestartObligationOld_Discharge.cfg: the record's entry for G was retired while G's asked incarnation still ran, no successor); ObligationKept (RestartObligationOld.cfg: SIGKILL before the host obligation; G exited 75 and nothing durable owes it) on the real baseline code
```

Verdict: both counterexamples reproduced on the real baseline code (exit 0). The control shows
the record does its job when G exits inside the budget: the next launch finds one orphaned
obligation naming G and its argv. The control stops at `orphans()`: `_resume_claimed` takes the
checkout lock inside the baseline tree's `.git`, which the replay must not write.

## Design rule

**One append-only obligation ledger is the only holder of a restart debt, and only a recorded
successor closes it.** The ledger is a table in the root home (SQLite, or an `atomic_write`
JSON-lines file under a `FileLock`) keyed by `(gateway id, incarnation)`, the incarnation a
`hermes.core.proc.ProcessId` (pid and start time). Rows are only appended:

1. `intent (G, ProcessId)` with the relaunch recipe (unit, or argv + `Home`), written by the
   updater before any request leaves it;
2. `accepted (G, ProcessId)`, written by G itself under the ledger lock, only while the
   update's `Lease` is held, before it ACKs and starts draining: from here G is owed;
3. `void (G, ProcessId)`, written by a launch for an intent never accepted once the update's
   `Lease` is free (no request can land any more);
4. `done (G, ProcessId, successor ProcessId, generation)`, written by whoever observes a
   successor with a later start time serving G's home on the selected generation, after the
   update committed or died. Nothing else closes an entry: a drain budget running out, a
   rollback, a refusal, a cancel or a crash write nothing.

The completion relaunches owed gateways that have exited and arms a watcher for ones still
draining; every launch, with the update's `Lease` free, relaunches owed gateways whose
incarnation is gone. Both only append `done` after seeing the successor. The pause record, the
host obligation, `_LEFT_PENDING`, the fleet inventory and the serve reminders collapse into
this one table.

`RestartObligationNew.tla` encodes it: `led` moves only `none → intent → owes → done` (or
`intent → void`); `DrainBudgetRunsOut` leaves it alone; `LedgerRecordsSuccessor` is the only
exit from `owes` and is guarded by `RunningSuccessor` and a settled update. Both invariants
hold (36 states); a mutation where the budget expiry closes the entry fails `ObligationKept`
in 4 steps.

ARCHITECTURE.md maps: `proc.ProcessId` and `proc.Lease`, `fs.FileLock` and `fs.atomic_write`
(layer 0). ARCHITECTURE.md should add an `ObligationLedger` to layer 4's update surface (one
table, append-only, discharge by successor `ProcessId`), and state that a gateway's
acceptance of a pause request is a ledger write it makes itself.

## New design chart

`chart/chart.mmd` (`RestartObligationNew.cfg`, 36 states, 18 arrows). The view hides the
end-state no-op `Finished`; the completion arming a watcher stays inside one gateway state;
all relaunchers (completion, watcher, next launch) share one arrow:

```mermaid
---
title: "One bare gateway, one hermes update, one updater kill"
---
stateDiagram-v2
  direction LR
  state "Legend" as legend {
    lg0: before
    lg1: after
    lg2: killed
  }
  class lg0 blue
  class lg1 teal
  class lg2 orange
  state "At the same time" as all {
    state "Update" as r0 {
      s0: Before the drain request
      s1: Updater killed
      s2: Waiting for G to drain
      s3: Drain over, update goes on
      s4: Checkout moved to the new code
      s5: Update finished
      [*] --> s0
      s0 --> s1: the updater is killed
      s0 --> s2: G accepts the drain request (accepted row) [when Ledger is Intent written, G not asked yet]
      s2 --> s1: the updater is killed
      s2 --> s3: the drain ends (G gone, or the wait runs out)
      s3 --> s1: the updater is killed
      s3 --> s4: git moves the checkout
      s4 --> s1: the updater is killed
      s4 --> s5: the update finishes
    }
    --
    state "Gateway" as r1 {
      s6: G serving
      s7: G draining (exits once idle)
      s8: G stopped
      s9: G back, on the code on disk
      [*] --> s6
      s6 --> s7: G accepts the drain request (accepted row) [when Update is Before the drain request and Ledger is Intent written, G not asked yet]
      s7 --> s8: G finishes its turns and exits 75
      s8 --> s9: G is relaunched (completion, watcher or next launch) [when Update is none of Drain over, update goes on, Waiting for G to drain]
    }
    --
    state "Ledger" as r2 {
      s10: No entry
      s11: Intent written, G not asked yet
      s12: G owed in the ledger
      s13: Intent voided (G never accepted)
      s14: Discharged by G's successor
      [*] --> s10
      s10 --> s11: the update appends G's intent to the ledger [when Update is Before the drain request]
      s11 --> s12: G accepts the drain request (accepted row) [when Update is Before the drain request]
      s11 --> s13: the next launch voids the intent [when Update is Updater killed]
      s12 --> s14: G's successor is recorded [when Update is none of Drain over, update goes on, Waiting for G to drain and Gateway is G back, on the code on disk]
    }
  }
  class s0 blue
  class s1 orange
  class s2 blue
  class s3 blue
  class s4 teal
  class s5 teal
  class s13 orange
```

## Property test

PM-05: Hypothesis `RuleBasedStateMachine` over the rewrite's update pause and the
`ObligationLedger`, with real child processes as gateways (bare and fake-supervised; each
accepts a pause by its own ledger write and exits 75 once a generated "turn ends" rule fires)
and the updater as a real child SIGKILLed at a generated step. Rules: record intent, ask, turn
ends, drain budget expires, cancel, refuse, commit, move, completion relaunch, watcher, kill
updater, launch recovery, supervisor relaunch. Invariant after every rule: every gateway that
accepted a pause is a live successor (later start time) serving the selected generation or has
an open ledger entry; every `done` row names such a successor; a never-accepted intent is
closed only by `void` with the update's `Lease` free.

## Coverage

Baseline 770108ef16: `hermes_cli/update_cmd_posix_pause.py` (`arm_pause`,
`pause_at_commit_point`, `_pause`, `_stop_gateways`, `_ask_to_drain`, `_leave_running`,
`_disarm`, `resume_paused_set`, `_relaunch_bare`, `rollback_cancelled_pause`),
`hermes_cli/update_pause_record.py` (`record_pause`, `write`, `mark_stop_requested`,
`mark_stop_sent`, `sync`, `discharge`, `_retire`, `orphans`, `claim`, `recover`,
`_resume_fenced`, `drop_never_stopped`, `split_draining`, `_hand_back`),
`hermes_cli/update_cmd_commit.py` (`arm_commit_point`, `claim_commit_gate_or_refuse`,
`arm_commit_obligations`, `disarm_commit_obligations`), `hermes_cli/update_host_obligation.py`
(`arm_host_obligation`, `write_host_obligation`, `release_host_obligation`,
`mark_host_restart_completed`), `hermes_cli/update_cmd_fleet.py`
(`_write_fleet_restart_pending_marker`, `_marker_only_restart_obsolete`,
`_restart_manual_gateways`), `hermes_cli/update_cancel_gate.py` (`claim_commit`),
`gateway/restart_when_idle.py` (`request_service_restart`, `request_restart`),
`gateway/run_bootstrap.py` (`_pause_for_update_handler`). Read, not modeled:
`hermes_cli/update_serve_obligations.py`, `hermes_cli/update_restart_recovery.py` (the
fresh-interpreter retry of a failed restart phase, supervised profiles and serve units only),
`hermes_cli/update_cmd_fleet_gatewayless.py`, `hermes_cli/update_cmd_fleet_verify.py`.

Regenerate (the specs extend only `Naturals`; run statechart from a scratch copy so TLC's
`states/` stays out of the model dir):

```
formal/run.sh pm_obligation
JAVA=... TLA2TOOLS=... statechart RestartObligationNew.tla --config RestartObligationNew.cfg --view view.mjs --out chart
JAVA=... TLA2TOOLS=... statechart RestartObligationOld.tla --config RestartObligationOld.cfg --view view.mjs --out chart-old
```
