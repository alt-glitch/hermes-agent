------------------------------ MODULE TreeSwitchNew ------------------------------
(***************************************************************************)
(* The code tree as a generation, switched by one pointer.                 *)
(*                                                                         *)
(* `hermes update` never edits the live tree. It builds the target commit  *)
(* as a complete sibling tree (a new directory, file by file), flushes it, *)
(* and only then rewrites the one selection record that names the live    *)
(* tree (hermes.core.fs.atomic_write: temp, fsync, rename). A launch reads *)
(* the selection once, takes a lease on the tree it names, and imports     *)
(* every module from that tree, however long it runs. A selected tree is   *)
(* never written again; a superseded one is removed only by gc, which      *)
(* skips leased trees (GenerationGcNew). There is no recovery step and no  *)
(* liveness judge: a kill at any point leaves the selection on a whole     *)
(* tree, and a partial sibling is just unselected garbage.                 *)
(* Same environment as TreeSwitchOld: launches may run while the updater   *)
(* is alive, and the updater may be killed at any step.                    *)
(***************************************************************************)
EXTENDS Naturals

CONSTANT ConcurrentLaunch   \* may a launch run while the updater is alive?

VARIABLES
    sibling,   \* [Files -> {"absent", "post"}]: the target tree being built beside the live one
    sel,       \* "pre" | "post": the tree the selection record names
    upc,       \* updater: "idle" | "building" | "done" | "dead"
    lpc,       \* the launch: "idle" | "started" (selection read, importing) | "done"
    lroot,     \* the tree the launch resolved: "pre" | "post"
    got,       \* [Files -> {"none", "pre", "post"}]: the version of each module the launch imported
    lastRun    \* what the last finished launch imported: "none" | "whole" | "mixed"

vars == <<sibling, sel, upc, lpc, lroot, got, lastRun>>

Files == {"a", "b"}

TypeOK ==
    /\ sibling \in [Files -> {"absent", "post"}]
    /\ sel \in {"pre", "post"}
    /\ upc \in {"idle", "building", "done", "dead"}
    /\ lpc \in {"idle", "started", "done"}
    /\ lroot \in {"pre", "post"}
    /\ got \in [Files -> {"none", "pre", "post"}]
    /\ lastRun \in {"none", "whole", "mixed"}

Init ==
    /\ sibling = [f \in Files |-> "absent"] /\ sel = "pre"
    /\ upc = "idle" /\ lpc = "idle" /\ lroot = "pre"
    /\ got = [f \in Files |-> "none"] /\ lastRun = "none"

(* What file f holds in tree t: the pre tree is whole and immutable; the  *)
(* post tree holds what the builder has written so far.                    *)
Content(t, f) == IF t = "pre" THEN "pre" ELSE sibling[f]

UpdaterStartsBuild ==
    /\ upc = "idle"
    /\ upc' = "building"
    /\ UNCHANGED <<sibling, sel, lpc, lroot, got, lastRun>>

(* One file of the target written into the sibling, never into a live tree. *)
UpdaterWritesFile(f) ==
    /\ upc = "building" /\ sibling[f] = "absent"
    /\ sibling' = [sibling EXCEPT ![f] = "post"]
    /\ UNCHANGED <<sel, upc, lpc, lroot, got, lastRun>>

(* Flush the sibling, then atomic_write the selection: the only commit point. *)
UpdaterSelects ==
    /\ upc = "building" /\ \A f \in Files: sibling[f] = "post"
    /\ sel' = "post" /\ upc' = "done"
    /\ UNCHANGED <<sibling, lpc, lroot, got, lastRun>>

(* SIGKILL or power loss at any step: nothing to clean up before a launch. *)
UpdaterIsKilled ==
    /\ upc = "building"
    /\ upc' = "dead"
    /\ UNCHANGED <<sibling, sel, lpc, lroot, got, lastRun>>

(* An entry point reads the selection once and leases the tree it names. *)
LaunchStarts ==
    /\ lpc \in {"idle", "done"}
    /\ ConcurrentLaunch \/ upc \in {"idle", "done", "dead"}
    /\ lpc' = "started" /\ lroot' = sel /\ got' = [f \in Files |-> "none"]
    /\ UNCHANGED <<sibling, sel, upc, lastRun>>

(* The launch imports module f, always from the tree it resolved. *)
LaunchImports(f) ==
    /\ lpc = "started" /\ got[f] = "none"
    /\ got' = [got EXCEPT ![f] = Content(lroot, f)]
    /\ IF \A g \in Files \ {f}: got[g] # "none"
       THEN /\ lpc' = "done"
            /\ lastRun' = IF \E g, h \in Files: got'[g] # got'[h] THEN "mixed" ELSE "whole"
       ELSE UNCHANGED <<lpc, lastRun>>
    /\ UNCHANGED <<sibling, sel, upc, lroot>>

Next ==
    \/ UpdaterStartsBuild \/ \E f \in Files: UpdaterWritesFile(f) \/ UpdaterSelects
    \/ UpdaterIsKilled \/ LaunchStarts \/ \E f \in Files: LaunchImports(f)

Spec == Init /\ [][Next]_vars

(* No process ever imports a tree whose files come from two versions. *)
NeverMixed == lastRun # "mixed"

==================================================================================
