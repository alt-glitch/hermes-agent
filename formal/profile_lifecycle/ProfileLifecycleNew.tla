---------------------------- MODULE ProfileLifecycleNew ----------------------------
(***************************************************************************)
(* One named profile home, profiles/p, in the NEW design                   *)
(* (ARCHITECTURE.md layer 0: hermes_core.home ProfileStore, FileLock).     *)
(*                                                                         *)
(*  - Writers never hold a path. They hold a ProfileHandle(name, gen) from *)
(*    ProfileStore, and every write is handle.open(rel): under the         *)
(*    profile's FileLock it checks that gen is still the name's current    *)
(*    life and the home is live, and creates directories only BELOW the    *)
(*    home. A stale handle is refused for good.                            *)
(*  - Only ProfileStore.create / import / restore creates a home. Create   *)
(*    and delete each run under the same FileLock from check to finish.    *)
(* Same invariants, same names as ProfileLifecycleOld.                     *)
(***************************************************************************)
EXTENDS Naturals

CONSTANT MaxGen

VARIABLES
    home,      \* "absent" | "present"
    files,     \* generations whose data sits inside profiles/p
    tomb,      \* "none" | "incomplete" | "deleted"
    gen,       \* current life of the name; 0 = never created
    erased,    \* history: a delete removed the tree and no create has published since
    cpc,       \* create: "idle" | "locked"
    dpc,       \* delete: "idle" | "tombed" | "removed"
    lock,      \* the profile FileLock: "free" | "create" | "delete" | "writer"
    wgen,      \* the writer's ProfileHandle generation (0 = no handle yet)
    wpc        \* writer: "idle" | "open" (check passed, lock held) | "refused" (stale handle)

vars == <<home, files, tomb, gen, erased, cpc, dpc, lock, wgen, wpc>>

Live == gen > 0 /\ ~erased /\ dpc = "idle" /\ tomb = "none" /\ home = "present"

TypeOK ==
    /\ home \in {"absent", "present"}
    /\ files \subseteq 1..MaxGen
    /\ tomb \in {"none", "incomplete", "deleted"}
    /\ gen \in 0..MaxGen
    /\ erased \in BOOLEAN
    /\ cpc \in {"idle", "locked"}
    /\ dpc \in {"idle", "tombed", "removed"}
    /\ lock \in {"free", "create", "delete", "writer"}
    /\ wgen \in 0..MaxGen
    /\ wpc \in {"idle", "open", "refused"}

Init ==
    /\ home = "absent" /\ files = {} /\ tomb = "none" /\ gen = 0 /\ erased = FALSE
    /\ cpc = "idle" /\ dpc = "idle" /\ lock = "free" /\ wgen = 0 /\ wpc = "idle"

(* ProfileStore.create: take the FileLock, check the name is free. *)
CreateLocks ==
    /\ lock = "free" /\ cpc = "idle" /\ gen < MaxGen
    /\ ~Live /\ home = "absent"
    /\ lock' = "create" /\ cpc' = "locked"
    /\ UNCHANGED <<home, files, tomb, gen, erased, dpc, wgen, wpc>>

(* Publish the staged tree as the next life, clear the tombstone, release. *)
CreatePublishes ==
    /\ cpc = "locked"
    /\ home' = "present" /\ files' = {gen + 1} /\ gen' = gen + 1 /\ erased' = FALSE
    /\ tomb' = "none" /\ cpc' = "idle" /\ lock' = "free"
    /\ UNCHANGED <<dpc, wgen, wpc>>

(* A process gets a ProfileHandle while the profile is live. *)
WriterBindsHome ==
    /\ wgen = 0 /\ Live
    /\ wgen' = gen
    /\ UNCHANGED <<home, files, tomb, gen, erased, cpc, dpc, lock, wpc>>

(* ProfileStore.delete: take the FileLock, end this life (tombstone). *)
DeleteTombstones ==
    /\ lock = "free" /\ dpc = "idle" /\ Live
    /\ lock' = "delete" /\ tomb' = "incomplete" /\ dpc' = "tombed"
    /\ UNCHANGED <<home, files, gen, erased, cpc, wgen, wpc>>

DeleteRemovesTree ==
    /\ dpc = "tombed"
    /\ home' = "absent" /\ files' = {} /\ erased' = TRUE /\ dpc' = "removed"
    /\ UNCHANGED <<tomb, gen, cpc, lock, wgen, wpc>>

DeleteRecordsFinished ==
    /\ dpc = "removed"
    /\ tomb' = "deleted" /\ dpc' = "idle" /\ lock' = "free"
    /\ UNCHANGED <<home, files, gen, erased, cpc, wgen, wpc>>

(* handle.open(rel): under the FileLock, the handle's life must be the current one. *)
WriterOpensHandle ==
    /\ wgen > 0 /\ wpc = "idle" /\ lock = "free"
    /\ IF wgen = gen /\ Live
       THEN lock' = "writer" /\ wpc' = "open"
       ELSE lock' = "free" /\ wpc' = "refused"
    /\ UNCHANGED <<home, files, tomb, gen, erased, cpc, dpc, wgen>>

(* The write lands below the live home (directories created relative to it), then release. *)
WriterWritesData ==
    /\ wpc = "open"
    /\ files' = files \cup {wgen}
    /\ lock' = "free" /\ wpc' = "idle"
    /\ UNCHANGED <<home, tomb, gen, erased, cpc, dpc, wgen>>

Next ==
    \/ CreateLocks \/ CreatePublishes
    \/ WriterBindsHome
    \/ DeleteTombstones \/ DeleteRemovesTree \/ DeleteRecordsFinished
    \/ WriterOpensHandle \/ WriterWritesData

Spec == Init /\ [][Next]_vars

NoResurrection == erased => home = "absent"

NoStaleWrite == files \subseteq {gen}
=============================================================================
