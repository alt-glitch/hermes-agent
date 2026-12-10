------------------------------ MODULE UpdateLockNew ------------------------------
(***************************************************************************)
(* The update lock as a hermes.core.proc.Lease.                            *)
(*                                                                         *)
(* A Lease is a hermes.core.fs.FileLock (flock / LockFileEx) plus a record *)
(* naming the holder's ProcessId (pid AND start time), written while the   *)
(* lock is held, in the same step that takes it. The kernel lock is the    *)
(* only authority on liveness: the kernel drops it when the holder dies.   *)
(* The record is for display and signalling (ProcessId.same() answers      *)
(* same | other | unknown, and "unknown" never blocks); no taker judges a  *)
(* pid, an age or a clock. Same environment as UpdateLockOld: the holder   *)
(* can be killed, its pid reused by a process whose start time cannot be   *)
(* read, its recorded start time can be ahead of the readers' clock, and   *)
(* time passes.                                                            *)
(***************************************************************************)
EXTENDS Naturals

CONSTANTS
    ClockAhead,        \* subset of BOOLEAN: can P1's recorded start be ahead of later readers' clocks
    ReusedCtReadable   \* subset of BOOLEAN: can the reused pid's start time be read

VARIABLES
    pc,        \* [Procs -> {"idle", "holding", "refused", "done", "dead"}]
    lock,      \* who holds the lease's FileLock: "none" | "p1" | "p2"
    rec,       \* whose ProcessId the lease record names: "none" | "p1" | "p2" (advisory)
    recAhead,  \* the record's start time is ahead of the readers' clock
    reused,    \* P1's pid number now belongs to an unrelated live process
    reusedCt,  \* that process's start time can be read
    late,      \* more than any ceiling has passed since the record was written
    refusal    \* P2's last refusal, judged when it happened: "none" | "alive" (holder running) | "early" | "late" (holder gone, before / after the ceiling)

vars == <<pc, lock, rec, recAhead, reused, reusedCt, late, refusal>>

Procs == {"p1", "p2"}

TypeOK ==
    /\ pc \in [Procs -> {"idle", "holding", "refused", "done", "dead"}]
    /\ lock \in {"none", "p1", "p2"}
    /\ rec \in {"none", "p1", "p2"}
    /\ recAhead \in BOOLEAN
    /\ reused \in BOOLEAN
    /\ reusedCt \in BOOLEAN
    /\ late \in BOOLEAN
    /\ refusal \in {"none", "alive", "early", "late"}

Init ==
    /\ pc = [p \in Procs |-> "idle"]
    /\ lock = "none" /\ rec = "none" /\ recAhead = FALSE
    /\ reused = FALSE /\ reusedCt = TRUE /\ late = FALSE /\ refusal = "none"

(* Lease.acquire(): FileLock taken non-blocking; the record is written     *)
(* (atomic_write) while it is held, before acquire() returns.              *)
P1Acquires ==
    /\ pc["p1"] = "idle" /\ lock = "none"
    /\ \E a \in ClockAhead: recAhead' = a
    /\ lock' = "p1" /\ rec' = "p1" /\ late' = FALSE
    /\ pc' = [pc EXCEPT !["p1"] = "holding"]
    /\ UNCHANGED <<reused, reusedCt, refusal>>

P1Finishes ==
    /\ pc["p1"] = "holding"
    /\ pc' = [pc EXCEPT !["p1"] = "done"]
    /\ lock' = "none" /\ rec' = "none"
    /\ UNCHANGED <<recAhead, reused, reusedCt, late, refusal>>

(* The kernel drops the FileLock; the record stays on disk, stale. *)
P1IsKilled ==
    /\ pc["p1"] = "holding"
    /\ pc' = [pc EXCEPT !["p1"] = "dead"]
    /\ lock' = "none"
    /\ UNCHANGED <<rec, recAhead, reused, reusedCt, late, refusal>>

PidReused ==
    /\ pc["p1"] = "dead" /\ ~reused
    /\ \E r \in ReusedCtReadable: reused' = TRUE /\ reusedCt' = r
    /\ UNCHANGED <<pc, lock, rec, recAhead, late, refusal>>

CeilingPasses ==
    /\ rec # "none" /\ ~late
    /\ late' = TRUE
    /\ UNCHANGED <<pc, lock, rec, recAhead, reused, reusedCt, refusal>>

(* Lease.acquire() by P2: a held FileLock refuses (its holder is alive by  *)
(* construction); a free one is taken and the stale record overwritten.    *)
Refusal == IF pc["p1"] = "holding" THEN "alive" ELSE IF late THEN "late" ELSE "early"

P2TriesToAcquire ==
    /\ pc["p2"] = "idle"
    /\ IF lock # "none"
       THEN /\ pc' = [pc EXCEPT !["p2"] = "refused"]
            /\ refusal' = Refusal
            /\ UNCHANGED <<lock, rec, recAhead, late>>
       ELSE /\ pc' = [pc EXCEPT !["p2"] = "holding"]
            /\ lock' = "p2" /\ rec' = "p2" /\ recAhead' = FALSE /\ late' = FALSE
            /\ refusal' = "none"
    /\ UNCHANGED <<reused, reusedCt>>

P2Retries ==
    /\ pc["p2"] = "refused"
    /\ pc' = [pc EXCEPT !["p2"] = "idle"]
    /\ refusal' = "none"
    /\ UNCHANGED <<lock, rec, recAhead, reused, reusedCt, late>>

P2Finishes ==
    /\ pc["p2"] = "holding"
    /\ pc' = [pc EXCEPT !["p2"] = "done"]
    /\ lock' = "none" /\ rec' = "none"
    /\ UNCHANGED <<recAhead, reused, reusedCt, late, refusal>>

BothFinished ==
    /\ pc["p2"] = "done" /\ pc["p1"] \in {"done", "dead"}
    /\ UNCHANGED vars

Next ==
    \/ P1Acquires \/ P1Finishes \/ P1IsKilled \/ PidReused \/ CeilingPasses
    \/ P2TriesToAcquire \/ P2Retries \/ P2Finishes \/ BothFinished

Spec == Init /\ [][Next]_vars

NoLiveTakeover == ~(pc["p1"] = "holding" /\ pc["p2"] = "holding")

NoWedge == refusal # "late"

==================================================================================
