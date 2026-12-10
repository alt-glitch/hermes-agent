---------------------------- MODULE MigrationOld ----------------------------
(***************************************************************************)
(* The data-migration chain of state.db as the baseline runs it on every   *)
(* writable open (_init_schema -> _run_data_migrations,                    *)
(* persistence/sqlite/_schema.py:1062-1349). The writer connection is      *)
(* autocommit (isolation_level=None, _holder.py:551), so each backfill     *)
(* statement commits on its own. Each backfill runs inside                 *)
(* _best_effort_backfill (:1196-1208): a lock error is re-raised (the open *)
(* fails and is retried), any other sqlite3.OperationalError (disk full,   *)
(* I/O error) is logged at DEBUG and swallowed. schema_version is stamped  *)
(* once, after the whole chain (:1347-1348). Two backfills stand for       *)
(* v33..v35.                                                               *)
(***************************************************************************)
EXTENDS Naturals

CONSTANTS
    Steps,          \* the backfills, run in this order: <<1, 2>>-style ids 1..N
    MaxFaults,      \* transient statement failures (SQLITE_FULL, SQLITE_IOERR)
    MaxCrashes      \* process deaths

VARIABLES
    pc,             \* "closed" | "migrating" | "stamping"
    next,           \* the backfill the open runs next (1..N+1)
    done,           \* done[s]: the rows backfill s rewrites are rewritten
    stamped,        \* schema_version = SCHEMA_VERSION
    faults,
    crashes

vars == <<pc, next, done, stamped, faults, crashes>>

N == Steps

TypeOK ==
    /\ pc \in {"closed", "migrating", "stamping"}
    /\ next \in 1..N+1
    /\ done \in [1..N -> BOOLEAN]
    /\ stamped \in BOOLEAN
    /\ faults \in 0..MaxFaults
    /\ crashes \in 0..MaxCrashes

\* schema_version = N implies every data migration <= N ran to completion on this store.
StampImpliesBackfilled == stamped => \A s \in 1..N : done[s]

\* A store left by an older release: nothing backfilled, version not stamped.
Init ==
    /\ pc = "closed"
    /\ next = 1
    /\ done = [s \in 1..N |-> FALSE]
    /\ stamped = FALSE
    /\ faults = 0
    /\ crashes = 0

\* A writable open reads schema_version; a stamped store skips the whole chain.
StoreOpens ==
    /\ pc = "closed"
    /\ pc' = IF stamped THEN "closed" ELSE "migrating"
    /\ next' = 1
    /\ UNCHANGED <<done, stamped, faults, crashes>>

BackfillCommits ==
    /\ pc = "migrating" /\ next <= N
    /\ done' = [done EXCEPT ![next] = TRUE]
    /\ next' = next + 1
    /\ pc' = IF next = N THEN "stamping" ELSE "migrating"
    /\ UNCHANGED <<stamped, faults, crashes>>

\* SQLITE_FULL / SQLITE_IOERR on the backfill statement: statement rolled back,
\* error logged at DEBUG, the chain goes on.
BackfillFaultSwallowed ==
    /\ pc = "migrating" /\ next <= N
    /\ faults < MaxFaults
    /\ faults' = faults + 1
    /\ next' = next + 1
    /\ pc' = IF next = N THEN "stamping" ELSE "migrating"
    /\ UNCHANGED <<done, stamped, crashes>>

\* SQLITE_BUSY on the backfill: re-raised, the open fails, _connect_and_init_with_lock_patience retries it.
BackfillLockRaised ==
    /\ pc = "migrating" /\ next <= N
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

\* UPDATE schema_version SET version = SCHEMA_VERSION, whatever the chain did.
VersionStamped ==
    /\ pc = "stamping"
    /\ stamped' = TRUE
    /\ pc' = "closed"
    /\ UNCHANGED <<next, done, faults, crashes>>

Next ==
    \/ StoreOpens
    \/ BackfillFaultSwallowed
    \/ BackfillCommits
    \/ BackfillLockRaised
    \/ ProcessCrashes
    \/ VersionStamped

Spec == Init /\ [][Next]_vars
=============================================================================
