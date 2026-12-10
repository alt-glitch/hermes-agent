---------------------------- MODULE MigrationNew ----------------------------
(***************************************************************************)
(* The migration chain under the new rule: a backfill commits its rows and *)
(* its own done-marker (a state_meta row naming the step) in ONE           *)
(* BEGIN IMMEDIATE transaction; any failure rolls both back and ends this  *)
(* open's chain at that step, so the store opens and the step stays        *)
(* pending for the next open. The open skips steps whose marker exists.    *)
(* schema_version is derived: it is written only when every marker is     *)
(* present. Same faults, crashes and invariant as MigrationOld.            *)
(***************************************************************************)
EXTENDS Naturals

CONSTANTS Steps, MaxFaults, MaxCrashes

VARIABLES pc, next, done, stamped, faults, crashes

vars == <<pc, next, done, stamped, faults, crashes>>

N == Steps

TypeOK ==
    /\ pc \in {"closed", "migrating", "stamping"}
    /\ next \in 1..N+1
    /\ done \in [1..N -> BOOLEAN]
    /\ stamped \in BOOLEAN
    /\ faults \in 0..MaxFaults
    /\ crashes \in 0..MaxCrashes

StampImpliesBackfilled == stamped => \A s \in 1..N : done[s]

Init ==
    /\ pc = "closed"
    /\ next = 1
    /\ done = [s \in 1..N |-> FALSE]
    /\ stamped = FALSE
    /\ faults = 0
    /\ crashes = 0

StoreOpens ==
    /\ pc = "closed"
    /\ pc' = IF stamped THEN "closed" ELSE "migrating"
    /\ next' = 1
    /\ UNCHANGED <<done, stamped, faults, crashes>>

\* The step's marker is present: it already ran on this store.
BackfillAlreadyDone ==
    /\ pc = "migrating" /\ next <= N
    /\ done[next]
    /\ next' = next + 1
    /\ pc' = IF next = N THEN "stamping" ELSE "migrating"
    /\ UNCHANGED <<done, stamped, faults, crashes>>

\* Rows and marker commit together.
BackfillCommits ==
    /\ pc = "migrating" /\ next <= N
    /\ ~done[next]
    /\ done' = [done EXCEPT ![next] = TRUE]
    /\ next' = next + 1
    /\ pc' = IF next = N THEN "stamping" ELSE "migrating"
    /\ UNCHANGED <<stamped, faults, crashes>>

\* Disk full / I/O error: the transaction rolls back, the chain stops here, the open goes on.
BackfillFaultSwallowed ==
    /\ pc = "migrating" /\ next <= N
    /\ ~done[next]
    /\ faults < MaxFaults
    /\ faults' = faults + 1
    /\ pc' = "closed"
    /\ UNCHANGED <<next, done, stamped, crashes>>

\* Busy past the bounded retry: same as any failure, the step stays pending.
BackfillLockRaised ==
    /\ pc = "migrating" /\ next <= N
    /\ ~done[next]
    /\ faults < MaxFaults
    /\ faults' = faults + 1
    /\ pc' = "closed"
    /\ UNCHANGED <<next, done, stamped, crashes>>

ProcessCrashes ==
    /\ pc \in {"migrating", "stamping"}
    /\ crashes < MaxCrashes
    /\ crashes' = crashes + 1
    /\ pc' = "closed"
    /\ UNCHANGED <<next, done, stamped, faults>>

\* The derived version: written only when every step's marker is present.
VersionStamped ==
    /\ pc = "stamping"
    /\ \A s \in 1..N : done[s]
    /\ stamped' = TRUE
    /\ pc' = "closed"
    /\ UNCHANGED <<next, done, faults, crashes>>

Next ==
    \/ StoreOpens
    \/ BackfillAlreadyDone
    \/ BackfillCommits
    \/ BackfillFaultSwallowed
    \/ BackfillLockRaised
    \/ ProcessCrashes
    \/ VersionStamped

Spec == Init /\ [][Next]_vars
=============================================================================
