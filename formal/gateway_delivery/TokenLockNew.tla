----------------------------- MODULE TokenLockNew -----------------------------
(***************************************************************************)
(* The same two processes and one crash on the rewrite's design: the token *)
(* lock is a `hermes.core.proc` `Lease`. The lease file for the token is   *)
(* opened with O_CREAT (never O_EXCL, never unlinked or renamed) and the   *)
(* lease is an exclusive `flock` on that open file description, taken      *)
(* without blocking. The kernel drops it when the holder dies, so nobody   *)
(* judges liveness from file content. The record (a `ProcessId`: pid and   *)
(* start time) is written while the flock is held and is only diagnostic   *)
(* text for "who holds it"; no decision reads it.                          *)
(***************************************************************************)
EXTENDS Naturals

Procs == {"P1", "P2"}

VARIABLES
    flock,    \* the process holding the kernel lock on the lease file ("none" if free)
    record,   \* the ProcessId written in the lease file ("none" before any write)
    pc,       \* [Procs -> phase]
    alive,    \* [Procs -> BOOLEAN]
    crashes

vars == <<flock, record, pc, alive, crashes>>

Phases == {"idle", "opened", "locked", "holds", "refused"}

TypeOK ==
    /\ flock \in {"none"} \cup Procs
    /\ record \in {"none"} \cup Procs
    /\ pc \in [Procs -> Phases]
    /\ alive \in [Procs -> BOOLEAN]
    /\ crashes \in 0..1

Holds(p) == alive[p] /\ pc[p] = "holds"

\* At most one live process believes it holds the token's lock.
OneHolderPerToken == \A p, q \in Procs : Holds(p) /\ Holds(q) => p = q

\* Whenever no live process holds the lock, one eventually does (a dead holder's lock is reclaimed).
CrashedHolderReclaimed == (\A p \in Procs : ~Holds(p)) ~> (\E p \in Procs : Holds(p))

Init ==
    /\ flock = "none"
    /\ record = "none"
    /\ pc = [p \in Procs |-> "idle"]
    /\ alive = [p \in Procs |-> TRUE]
    /\ crashes = 0

Go(p, from, to) == alive[p] /\ pc[p] = from /\ pc' = [pc EXCEPT ![p] = to]

\* open(lease file, O_CREAT | O_RDWR): the same inode for every taker, forever.
OpensLeaseFile(p) ==
    /\ Go(p, "idle", "opened")
    /\ UNCHANGED <<flock, record, alive, crashes>>

\* flock(LOCK_EX | LOCK_NB) succeeds: the kernel grants it to exactly one description.
TakesLease(p) ==
    /\ Go(p, "opened", "locked") /\ flock = "none"
    /\ flock' = p
    /\ UNCHANGED <<record, alive, crashes>>

\* flock raises EWOULDBLOCK: a live process holds it.
LeaseBusy(p) ==
    /\ Go(p, "opened", "refused") /\ flock # "none"
    /\ UNCHANGED <<flock, record, alive, crashes>>

\* atomic_write of the ProcessId while holding the flock; Lease.acquire returns.
WritesRecord(p) ==
    /\ Go(p, "locked", "holds")
    /\ record' = p
    /\ UNCHANGED <<flock, alive, crashes>>

RefusedRetries(p) ==
    /\ Go(p, "refused", "idle")
    /\ UNCHANGED <<flock, record, alive, crashes>>

\* Death closes every file description of the process, which releases its flock.
Crashes(p) ==
    /\ alive[p] /\ crashes = 0
    /\ alive' = [alive EXCEPT ![p] = FALSE]
    /\ flock' = IF flock = p THEN "none" ELSE flock
    /\ crashes' = 1
    /\ UNCHANGED <<record, pc>>

HolderServes(p) ==
    /\ Holds(p)
    /\ UNCHANGED vars

Step(p) ==
    \/ OpensLeaseFile(p) \/ TakesLease(p) \/ LeaseBusy(p)
    \/ WritesRecord(p) \/ RefusedRetries(p)

Next ==
    \E p \in Procs :
        \/ Step(p)
        \/ Crashes(p)
        \/ HolderServes(p)

Spec == Init /\ [][Next]_vars

FairSpec == Spec /\ \A p \in Procs : WF_vars(Step(p))
=============================================================================
