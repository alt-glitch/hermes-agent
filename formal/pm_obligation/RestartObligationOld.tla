------------------------------ MODULE RestartObligationOld ------------------------------
(* PM-05, the OLD design as the baseline (770108ef16) behaves on Linux/macOS.

   One bare, profile-mapped `hermes gateway run` process G serving the default home, and one
   `hermes update` that pauses it at its commit point (hermes_cli/update_cmd_posix_pause.py
   pause_at_commit_point -> _pause -> _stop_gateways). The obligation to bring G back is split
   over four holders: the paused-gateway record (update_pause_record.py), the updater's memory
   (_LEFT_PENDING / token["left_pending"]), the host restart obligation armed at the commit
   point (update_cmd_commit.py arm_commit_obligations -> update_host_obligation.py), and the
   detached relaunch watcher the completion's fleet restart arms for a still-running manual
   gateway (update_cmd_fleet.py _restart_manual_gateways). The updater may be SIGKILLed once,
   at any step; afterwards the next `hermes` launch runs update_pause_record.recover.

   The host obligation is counted as owing G for as long as it is armed, and it is discharged
   only once a successor of G runs the code on disk: the most generous reading of the old code
   (see README "Left out"). *)
EXTENDS Naturals

VARIABLES
    upd,        \* the updater's step; "dead" after the SIGKILL
    disk,       \* the code the checkout holds: "old" until the move, then "new"
    asked,      \* the update asked G to exit (G ACKed pause-for-update: exit 75 once idle)
    gInc,       \* G's incarnation: 0 = the process the update asked, 1 = a successor
    gAlive,     \* G's current incarnation is running
    gPending,   \* G's incarnation 0 holds the update's pending exit-when-idle
    gCode,      \* the code G's current incarnation runs
    rec,        \* the paused-gateway record names G (.hermes-update-paused-gateways.<key>.json)
    host,       \* the host restart obligation is armed (host-update-restart-<key>.json)
    watch,      \* a detached relaunch watcher waits for G's incarnation 0 to exit
    mem,        \* G is in the updater's in-memory custody (token / _LEFT_PENDING)
    cleared     \* history: an owed entry was cleared while no successor of G ran the disk code

vars == <<upd, disk, asked, gInc, gAlive, gPending, gCode, rec, host, watch, mem, cleared>>

Live == {"start", "recorded", "waiting", "paused", "unpaused", "armed", "moved"}
Phases == Live \cup {"done", "dead"}
Code == {"old", "new"}

TypeOK ==
    /\ upd \in Phases
    /\ disk \in Code /\ gCode \in Code
    /\ gInc \in 0..1
    /\ asked \in BOOLEAN /\ gAlive \in BOOLEAN /\ gPending \in BOOLEAN
    /\ rec \in BOOLEAN /\ host \in BOOLEAN /\ watch \in BOOLEAN /\ mem \in BOOLEAN
    /\ cleared \in BOOLEAN

\* A successor incarnation of G runs the code the checkout holds now.
RunningSuccessor == gAlive /\ gInc = 1 /\ gCode = disk
\* The live updater still holds G (in its token, or in _LEFT_PENDING).
UpdaterHolds == upd \in Live /\ mem
\* Something durable or alive will bring G back.
Owed == rec \/ host \/ watch \/ UpdaterHolds

\* paused \cup stopped \subseteq running_new \cup owed
ObligationKept == asked => (RunningSuccessor \/ Owed)
\* An owed entry is discharged only by a successor incarnation running the code on disk.
DischargeBySuccessor == ~cleared

Relaunch ==
    /\ gInc' = 1 /\ gAlive' = TRUE /\ gPending' = FALSE /\ gCode' = disk

Init ==
    /\ upd = "start" /\ disk = "old" /\ asked = FALSE
    /\ gInc = 0 /\ gAlive = TRUE /\ gPending = FALSE /\ gCode = "old"
    /\ rec = FALSE /\ host = FALSE /\ watch = FALSE /\ mem = FALSE /\ cleared = FALSE

(* _pause: record_pause + mark_stop_requested write the record naming G (update_pause_record.write)
   before any stop request. *)
UpdaterRecordsPause ==
    /\ upd = "start"
    /\ upd' = "recorded" /\ rec' = TRUE /\ mem' = TRUE
    /\ UNCHANGED <<disk, asked, gInc, gAlive, gPending, gCode, host, watch, cleared>>

(* _stop_gateways: mark_stop_sent, then _ask_to_drain; G ACKs ("pausing") and from now on exits
   75 at its first idle moment (gateway/restart_when_idle.py request_service_restart). *)
UpdaterAsksGatewayToDrain ==
    /\ upd = "recorded"
    /\ upd' = "waiting" /\ asked' = TRUE /\ gPending' = TRUE
    /\ UNCHANGED <<disk, gInc, gAlive, gCode, rec, host, watch, mem, cleared>>

(* G finishes its turns and exits 75; a bare gateway has no supervisor to relaunch it. *)
GatewayGoesIdleAndExits ==
    /\ gAlive /\ gPending
    /\ gAlive' = FALSE /\ gPending' = FALSE
    /\ UNCHANGED <<upd, disk, asked, gInc, gCode, rec, host, watch, mem, cleared>>

(* The wait loop sees G gone (_disarm: nothing for a bare gateway); _pause syncs the record,
   which still owes G: "Paused for the update". *)
UpdaterSeesGatewayExit ==
    /\ upd = "waiting" /\ ~gAlive
    /\ upd' = "paused"
    /\ UNCHANGED <<disk, asked, gInc, gAlive, gPending, gCode, rec, host, watch, mem, cleared>>

(* The drain budget runs out with G still busy: _leave_running drops G from the token (into
   _LEFT_PENDING), raises PauseRefused; _pause's rollback resume_paused_set finds nothing, sets
   resume_needed False and sync() discharges the record: G's entry is retired. *)
DrainBudgetRunsOut ==
    /\ upd = "waiting" /\ gAlive /\ gPending
    /\ upd' = "unpaused" /\ rec' = FALSE
    /\ cleared' = (cleared \/ ~RunningSuccessor)
    /\ UNCHANGED <<disk, asked, gInc, gAlive, gPending, gCode, host, watch, mem>>

(* claim_commit, then arm_commit_obligations: arm_completion + the host obligation. *)
UpdaterArmsCommit ==
    /\ upd \in {"paused", "unpaused"}
    /\ upd' = "armed" /\ host' = TRUE
    /\ UNCHANGED <<disk, asked, gInc, gAlive, gPending, gCode, rec, watch, mem, cleared>>

(* arm_tree_move, git moves the checkout, the marker goes: the checkout holds the new code. *)
UpdaterMovesCheckout ==
    /\ upd = "armed"
    /\ upd' = "moved" /\ disk' = "new"
    /\ UNCHANGED <<asked, gInc, gAlive, gPending, gCode, rec, host, watch, mem, cleared>>

(* After the dependency step: resume_paused_set -> _relaunch_bare replays G's argv and returns
   once the new pid serves the home; sync() then discharges the record. *)
CompletionResumesPausedGateway ==
    /\ upd = "moved" /\ rec /\ ~gAlive /\ gInc = 0
    /\ Relaunch
    /\ rec' = FALSE /\ mem' = FALSE
    /\ UNCHANGED <<upd, disk, asked, host, watch, cleared>>

(* The fleet restart: _restart_manual_gateways arms a detached watcher for a still-running
   profile gateway (left pending: not drained again); a gateway already gone is not found. *)
UpdaterFinishes ==
    /\ upd = "moved" /\ ~rec
    /\ upd' = "done" /\ mem' = FALSE
    /\ watch' = (watch \/ (gAlive /\ gInc = 0))
    /\ UNCHANGED <<disk, asked, gInc, gAlive, gPending, gCode, rec, host, cleared>>

(* The watcher sees incarnation 0 exit and relaunches G from the checkout as it is now. *)
WatcherRelaunchesGateway ==
    /\ watch /\ ~gAlive /\ gInc = 0
    /\ Relaunch /\ watch' = FALSE
    /\ UNCHANGED <<upd, disk, asked, rec, host, mem, cleared>>

(* The fleet check (_marker_only_restart_obsolete), at the end of the run or at a later launch,
   clears the host obligation once G's successor serves the checkout's code. *)
HostObligationDischarged ==
    /\ host /\ upd \in {"done", "dead"} /\ RunningSuccessor
    /\ host' = FALSE
    /\ UNCHANGED <<upd, disk, asked, gInc, gAlive, gPending, gCode, rec, watch, mem, cleared>>

(* SIGKILL of the updater (console closed, OOM, power loss): its memory and exit resume go. *)
UpdaterIsKilled ==
    /\ upd \in Live
    /\ upd' = "dead"
    /\ UNCHANGED <<disk, asked, gInc, gAlive, gPending, gCode, rec, host, watch, mem, cleared>>

(* The next launch: recover() -> orphans() -> claim -> _resume_fenced. G asked and gone: the
   paused set is resumed from the record (tree whole) and the claim retired. *)
LaunchResumesPausedGateway ==
    /\ upd = "dead" /\ rec /\ asked /\ ~gAlive /\ gInc = 0
    /\ Relaunch /\ rec' = FALSE
    /\ UNCHANGED <<upd, disk, asked, host, watch, mem, cleared>>

(* drop_never_stopped: G was never asked and still serves; nothing is owed and the claim goes. *)
LaunchDropsUnaskedGateway ==
    /\ upd = "dead" /\ rec /\ ~asked
    /\ rec' = FALSE
    /\ UNCHANGED <<upd, disk, asked, gInc, gAlive, gPending, gCode, host, watch, mem, cleared>>

(* End states: nothing else happens. *)
Finished ==
    /\ upd \in {"done", "dead"}
    /\ UNCHANGED vars

Next ==
    \/ UpdaterRecordsPause
    \/ UpdaterAsksGatewayToDrain
    \/ GatewayGoesIdleAndExits
    \/ UpdaterSeesGatewayExit
    \/ DrainBudgetRunsOut
    \/ UpdaterArmsCommit
    \/ UpdaterMovesCheckout
    \/ CompletionResumesPausedGateway
    \/ UpdaterFinishes
    \/ WatcherRelaunchesGateway
    \/ HostObligationDischarged
    \/ UpdaterIsKilled
    \/ LaunchResumesPausedGateway
    \/ LaunchDropsUnaskedGateway
    \/ Finished

Spec == Init /\ [][Next]_vars
==========================================================================================
