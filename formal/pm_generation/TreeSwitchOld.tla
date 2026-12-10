------------------------------ MODULE TreeSwitchOld ------------------------------
(***************************************************************************)
(* `hermes update`'s tree move as the ORIGINAL code behaves (baseline      *)
(* 770108ef16): git rewrites the live checkout in place, file by file, and *)
(* moves HEAD last.                                                        *)
(*                                                                         *)
(* Before git runs, hermes_cli/update_cmd_commit.py:arm_tree_move writes   *)
(* <git dir>/hermes-update-pull ("pid=<updater pid>", pre, target). Every  *)
(* entry point first calls _early_recovery.restore_interrupted_pull, which *)
(* puts the files git wrote back to HEAD (pre) unless                      *)
(*  - the checkout kernel lock is held (a live update tree: "Not repairing *)
(*    the checkout now"), or                                               *)
(*  - _claim_owner_alive: the marker's bare pid answers os.kill(pid, 0)    *)
(*    and the marker is younger than 10 minutes;                           *)
(* and then imports the checkout either way. Two files a, b stand for the  *)
(* tree; a launch whose files disagree imports a mixed tree.               *)
(***************************************************************************)
EXTENDS Naturals

CONSTANT ConcurrentLaunch   \* may a launch run while the updater is alive?

VARIABLES
    files,     \* [Files -> {"pre", "post"}]: what each checkout file holds
    head,      \* "pre" | "post": the commit HEAD names
    marker,    \* the interrupted-pull marker exists
    upc,       \* updater: "idle" | "moving" | "moved" | "done" | "dead"
    ulock,     \* the updater tree holds the checkout kernel lock
    reused,    \* the dead updater's pid number now belongs to another process
    aged,      \* the marker is older than _INTERRUPTED_PULL_MAX_AGE_SECONDS (10 min)
    lastRun    \* what the last launch imported: "none" | "whole" | "mixed"

vars == <<files, head, marker, upc, ulock, reused, aged, lastRun>>

Files == {"a", "b"}

TypeOK ==
    /\ files \in [Files -> {"pre", "post"}]
    /\ head \in {"pre", "post"}
    /\ marker \in BOOLEAN
    /\ upc \in {"idle", "moving", "moved", "done", "dead"}
    /\ ulock \in BOOLEAN
    /\ reused \in BOOLEAN
    /\ aged \in BOOLEAN
    /\ lastRun \in {"none", "whole", "mixed"}

Init ==
    /\ files = [f \in Files |-> "pre"] /\ head = "pre"
    /\ marker = FALSE /\ upc = "idle" /\ ulock = FALSE
    /\ reused = FALSE /\ aged = FALSE /\ lastRun = "none"

Mixed(fs) == \E f, g \in Files: fs[f] # fs[g]

(* arm_tree_move: the durable marker, written while the updater holds the *)
(* checkout lock (taken at the start of the update).                       *)
UpdaterArmsMove ==
    /\ upc = "idle"
    /\ upc' = "moving" /\ marker' = TRUE /\ ulock' = TRUE /\ aged' = FALSE
    /\ UNCHANGED <<files, head, reused, lastRun>>

(* git merge --ff-only / reset: one file of the target written in place. *)
GitWritesFile(f) ==
    /\ upc = "moving" /\ files[f] = "pre"
    /\ files' = [files EXCEPT ![f] = "post"]
    /\ UNCHANGED <<head, marker, upc, ulock, reused, aged, lastRun>>

(* git moves HEAD last. *)
GitMovesHead ==
    /\ upc = "moving" /\ \A f \in Files: files[f] = "post"
    /\ head' = "post" /\ upc' = "moved"
    /\ UNCHANGED <<files, marker, ulock, reused, aged, lastRun>>

(* The updater unlinks the marker once git exited, then releases the lock. *)
UpdaterRetiresMarker ==
    /\ upc = "moved"
    /\ marker' = FALSE /\ ulock' = FALSE /\ upc' = "done"
    /\ UNCHANGED <<files, head, reused, aged, lastRun>>

(* SIGKILL or power loss of the update tree (updater and its git): the     *)
(* kernel drops the lock, the marker and the half-written tree stay.       *)
UpdaterIsKilled ==
    /\ upc \in {"moving", "moved"}
    /\ upc' = "dead" /\ ulock' = FALSE
    /\ UNCHANGED <<files, head, marker, reused, aged, lastRun>>

(* After a reboot or in a pid namespace, another process gets that number. *)
PidReused ==
    /\ upc = "dead" /\ ~reused
    /\ reused' = TRUE
    /\ UNCHANGED <<files, head, marker, upc, ulock, aged, lastRun>>

MarkerAges ==
    /\ marker /\ ~aged
    /\ aged' = TRUE
    /\ UNCHANGED <<files, head, marker, upc, ulock, reused, lastRun>>

(* _claim_owner_alive: _pid_is_running(pid) and age < 10 min. *)
OwnerJudgedAlive == (upc \in {"moving", "moved"} \/ reused) /\ ~aged

(* An entry point (hermes, the gateway's supervisor restart, a cron run):  *)
(* restore_interrupted_pull, then import the checkout. One launch at a     *)
(* time: _restore_claim orders concurrent launches.                        *)
LaunchRuns ==
    /\ ConcurrentLaunch \/ upc \in {"idle", "done", "dead"}
    /\ LET repair == marker /\ ~ulock /\ ~OwnerJudgedAlive
           restore == repair /\ head = "pre"
           after == IF restore THEN [f \in Files |-> "pre"] ELSE files
       IN /\ files' = after
          /\ marker' = (marker /\ ~repair)
          /\ lastRun' = IF Mixed(after) THEN "mixed" ELSE "whole"
    /\ UNCHANGED <<head, upc, ulock, reused, aged>>

Next ==
    \/ UpdaterArmsMove \/ \E f \in Files: GitWritesFile(f) \/ GitMovesHead
    \/ UpdaterRetiresMarker \/ UpdaterIsKilled \/ PidReused \/ MarkerAges
    \/ LaunchRuns

Spec == Init /\ [][Next]_vars

(* No process ever imports a tree whose files come from two versions. *)
NeverMixed == lastRun # "mixed"

==================================================================================
