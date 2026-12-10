------------------------------ MODULE RestartObligationNew ------------------------------
(* PM-05, the NEW design: one append-only obligation ledger keyed by (gateway id, incarnation).

   Same slice as RestartObligationOld: one bare gateway G, one `hermes update` that asks it to
   drain at the commit point, one SIGKILL of the updater at any step, the completion's relaunch
   and watcher, the next launch's recovery.

   The ledger (SQLite table, or an atomic_write file under a FileLock, in the root home) holds
   rows that are only ever appended:
     intent   (G, ProcessId of incarnation 0)   written by the updater BEFORE it asks G;
     accepted (G, incarnation 0)                written by G itself, under the ledger lock,
                                                before it ACKs and starts draining;
     void     (G, incarnation 0)                a launch closes an intent G never accepted
                                                (the update's Lease is free, so no ask can land);
     done     (G, incarnation 0, successor ProcessId)
                                                written by whoever observes a successor of G
                                                running the code on disk once the update has
                                                committed (or died before committing).
   G is owed while its entry is accepted and has no done row. Nothing else may close it: the
   drain budget running out, a rollback, a refusal, a crash change nothing in the ledger. *)
EXTENDS Naturals

VARIABLES
    upd,        \* the updater's step; "dead" after the SIGKILL
    disk,       \* the code the checkout holds: "old" until the move, then "new"
    asked,      \* G accepted the update's request to exit (exit once idle)
    gInc,       \* G's incarnation: 0 = the process the update asked, 1 = a successor
    gAlive,     \* G's current incarnation is running
    gPending,   \* G's incarnation 0 holds the update's pending exit-when-idle
    gCode,      \* the code G's current incarnation runs
    led,        \* G's ledger entry: "none", "intent", "owes" (accepted), "void", "done"
    watch,      \* a detached relaunch watcher waits for G's incarnation 0 to exit
    mem,        \* G is in the updater's in-memory custody
    cleared     \* history: an owed entry was closed while no successor of G ran the disk code

vars == <<upd, disk, asked, gInc, gAlive, gPending, gCode, led, watch, mem, cleared>>

Live == {"start", "recorded", "waiting", "paused", "unpaused", "moved"}
Phases == Live \cup {"done", "dead"}
Code == {"old", "new"}
Entry == {"none", "intent", "owes", "void", "done"}

TypeOK ==
    /\ upd \in Phases
    /\ disk \in Code /\ gCode \in Code
    /\ gInc \in 0..1
    /\ asked \in BOOLEAN /\ gAlive \in BOOLEAN /\ gPending \in BOOLEAN
    /\ led \in Entry /\ watch \in BOOLEAN /\ mem \in BOOLEAN
    /\ cleared \in BOOLEAN

\* A successor incarnation of G runs the code the checkout holds now.
RunningSuccessor == gAlive /\ gInc = 1 /\ gCode = disk
\* The live updater still holds G.
UpdaterHolds == upd \in Live /\ mem
\* The update has settled: it committed (the checkout moved) or it died.
Settled == upd \in {"moved", "done", "dead"}
\* Something durable or alive will bring G back.
Owed == led = "owes" \/ watch \/ UpdaterHolds

\* paused \cup stopped \subseteq running_new \cup owed
ObligationKept == asked => (RunningSuccessor \/ Owed)
\* An owed entry is discharged only by a successor incarnation running the code on disk.
DischargeBySuccessor == ~cleared

Relaunch ==
    /\ gInc' = 1 /\ gAlive' = TRUE /\ gPending' = FALSE /\ gCode' = disk

Init ==
    /\ upd = "start" /\ disk = "old" /\ asked = FALSE
    /\ gInc = 0 /\ gAlive = TRUE /\ gPending = FALSE /\ gCode = "old"
    /\ led = "none" /\ watch = FALSE /\ mem = FALSE /\ cleared = FALSE

(* The updater appends intent (G, ProcessId) before any request reaches G. *)
UpdaterRecordsObligation ==
    /\ upd = "start"
    /\ upd' = "recorded" /\ led' = "intent" /\ mem' = TRUE
    /\ UNCHANGED <<disk, asked, gInc, gAlive, gPending, gCode, watch, cleared>>

(* G receives the request, appends accepted under the ledger lock (the update's Lease is held),
   ACKs and from now on exits at its first idle moment. *)
UpdaterAsksGatewayToDrain ==
    /\ upd = "recorded" /\ led = "intent"
    /\ upd' = "waiting" /\ led' = "owes" /\ asked' = TRUE /\ gPending' = TRUE
    /\ UNCHANGED <<disk, gInc, gAlive, gCode, watch, mem, cleared>>

GatewayGoesIdleAndExits ==
    /\ gAlive /\ gPending
    /\ gAlive' = FALSE /\ gPending' = FALSE
    /\ UNCHANGED <<upd, disk, asked, gInc, gCode, led, watch, mem, cleared>>

UpdaterSeesGatewayExit ==
    /\ upd = "waiting" /\ ~gAlive
    /\ upd' = "paused"
    /\ UNCHANGED <<disk, asked, gInc, gAlive, gPending, gCode, led, watch, mem, cleared>>

(* The drain budget runs out with G busy: the update goes on unpaused; the ledger is untouched. *)
DrainBudgetRunsOut ==
    /\ upd = "waiting" /\ gAlive /\ gPending
    /\ upd' = "unpaused"
    /\ UNCHANGED <<disk, asked, gInc, gAlive, gPending, gCode, led, watch, mem, cleared>>

(* claim_commit, the tree-move marker, git moves the checkout. *)
UpdaterMovesCheckout ==
    /\ upd \in {"paused", "unpaused"}
    /\ upd' = "moved" /\ disk' = "new"
    /\ UNCHANGED <<asked, gInc, gAlive, gPending, gCode, led, watch, mem, cleared>>

(* After the dependency step: an owed G that has exited is relaunched from its recorded argv. *)
CompletionRelaunchesGateway ==
    /\ upd = "moved" /\ led = "owes" /\ ~gAlive /\ gInc = 0
    /\ Relaunch
    /\ UNCHANGED <<upd, disk, asked, led, watch, mem, cleared>>

(* An owed G still draining gets a detached watcher that relaunches it once it exits. *)
CompletionArmsWatcher ==
    /\ upd = "moved" /\ led = "owes" /\ gAlive /\ gInc = 0 /\ ~watch
    /\ watch' = TRUE
    /\ UNCHANGED <<upd, disk, asked, gInc, gAlive, gPending, gCode, led, mem, cleared>>

(* The completion ends once every owed G was relaunched or watched; the ledger keeps the debt. *)
UpdaterFinishes ==
    /\ upd = "moved"
    /\ led = "owes" => (gInc = 1 \/ watch)
    /\ upd' = "done" /\ mem' = FALSE
    /\ UNCHANGED <<disk, asked, gInc, gAlive, gPending, gCode, led, watch, cleared>>

WatcherRelaunchesGateway ==
    /\ watch /\ ~gAlive /\ gInc = 0
    /\ Relaunch /\ watch' = FALSE
    /\ UNCHANGED <<upd, disk, asked, led, mem, cleared>>

(* The only discharge: a successor ProcessId of G, observed running the code on disk after the
   update settled, is appended as the entry's done row. *)
LedgerRecordsSuccessor ==
    /\ led = "owes" /\ Settled /\ RunningSuccessor
    /\ led' = "done"
    /\ cleared' = (cleared \/ ~RunningSuccessor)
    /\ UNCHANGED <<upd, disk, asked, gInc, gAlive, gPending, gCode, watch, mem>>

UpdaterIsKilled ==
    /\ upd \in Live
    /\ upd' = "dead"
    /\ UNCHANGED <<disk, asked, gInc, gAlive, gPending, gCode, led, watch, mem, cleared>>

(* The next launch, with the update's Lease free: an owed G whose incarnation 0 is gone is
   relaunched from the ledger row (a still-draining one is left owed). *)
LaunchRelaunchesOwedGateway ==
    /\ upd \in {"done", "dead"} /\ led = "owes" /\ ~gAlive /\ gInc = 0
    /\ Relaunch
    /\ UNCHANGED <<upd, disk, asked, led, watch, mem, cleared>>

(* An intent G never accepted: no request can land any more (the Lease is free), so the launch
   appends void. G was never asked; nothing was owed. *)
LaunchVoidsUnacceptedIntent ==
    /\ upd = "dead" /\ led = "intent"
    /\ led' = "void"
    /\ UNCHANGED <<upd, disk, asked, gInc, gAlive, gPending, gCode, watch, mem, cleared>>

(* End states: nothing else happens. *)
Finished ==
    /\ upd \in {"done", "dead"}
    /\ UNCHANGED vars

Next ==
    \/ UpdaterRecordsObligation
    \/ UpdaterAsksGatewayToDrain
    \/ GatewayGoesIdleAndExits
    \/ UpdaterSeesGatewayExit
    \/ DrainBudgetRunsOut
    \/ UpdaterMovesCheckout
    \/ CompletionRelaunchesGateway
    \/ CompletionArmsWatcher
    \/ UpdaterFinishes
    \/ WatcherRelaunchesGateway
    \/ LedgerRecordsSuccessor
    \/ UpdaterIsKilled
    \/ LaunchRelaunchesOwedGateway
    \/ LaunchVoidsUnacceptedIntent
    \/ Finished

Spec == Init /\ [][Next]_vars
==========================================================================================
