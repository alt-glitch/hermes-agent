------------------------------ MODULE UpdateLockOld ------------------------------
(***************************************************************************)
(* The update lock as the ORIGINAL code behaves (baseline 770108ef16).     *)
(*                                                                         *)
(* P1 is an updater that may be killed while it holds the lock; P2 is a    *)
(* later `hermes update` (or the launch-time dependency repair). Two       *)
(* artifacts guard an update:                                              *)
(*  - the checkout kernel lock (flock on <git dir>/hermes-update.lock):    *)
(*    the kernel drops it when its holder dies;                            *)
(*  - the update marker (<root home>/.hermes-update-in-progress, v2 body   *)
(*    "pid / started_at / ct:<creation time>"), or the legacy breadcrumb   *)
(*    <checkout>/.update-incomplete with a bare "pid=N" line. Nobody drops *)
(*    a marker when its writer dies, so a taker JUDGES its owner:          *)
(*    hermes_cli/update_lock.py:_incarnation / _identity_live (pid alive,  *)
(*    ct compared when both are readable, else age <= 20 min, and a        *)
(*    started_at in the future gives a negative age) and                   *)
(*    hermes_cli/_early_recovery.py:_marker_owner_is_live (pid alive).     *)
(* The process table can hand P1's pid number to an unrelated process      *)
(* after P1 dies (reboot, pid namespace, wrap-around); that process's      *)
(* creation time may be unreadable (Windows other-user, Linux hidepid).    *)
(***************************************************************************)
EXTENDS Naturals

CONSTANTS
    Kinds,             \* marker formats P1 may write: subset of {"v2", "legacy"}
    ClockAhead,        \* subset of BOOLEAN: can P1's started_at be ahead of later readers' clocks
    ReusedCtReadable   \* subset of BOOLEAN: can the reused pid's creation time be read

VARIABLES
    pc,        \* [Procs -> {"idle", "holding", "refused", "done", "dead"}]
    lock,      \* who holds the checkout kernel lock: "none" | "p1" | "p2"
    mOwner,    \* whose pid the marker names: "none" | "p1" | "p2"
    mKind,     \* "v2" | "legacy"
    mAhead,    \* the marker's started_at is ahead of the readers' clock
    reused,    \* P1's pid number now belongs to an unrelated live process
    reusedCt,  \* that process's creation time can be read
    late,      \* more than the 20-minute ceiling has passed since the marker was written
    refusal    \* P2's last refusal, judged when it happened: "none" | "alive" (holder running) | "early" | "late" (holder gone, before / after the ceiling)

vars == <<pc, lock, mOwner, mKind, mAhead, reused, reusedCt, late, refusal>>

Procs == {"p1", "p2"}

TypeOK ==
    /\ pc \in [Procs -> {"idle", "holding", "refused", "done", "dead"}]
    /\ lock \in {"none", "p1", "p2"}
    /\ mOwner \in {"none", "p1", "p2"}
    /\ mKind \in {"v2", "legacy"}
    /\ mAhead \in BOOLEAN
    /\ reused \in BOOLEAN
    /\ reusedCt \in BOOLEAN
    /\ late \in BOOLEAN
    /\ refusal \in {"none", "alive", "early", "late"}

Init ==
    /\ pc = [p \in Procs |-> "idle"]
    /\ lock = "none" /\ mOwner = "none" /\ mKind = "v2" /\ mAhead = FALSE
    /\ reused = FALSE /\ reusedCt = TRUE /\ late = FALSE /\ refusal = "none"

Running(p) == pc[p] \in {"idle", "holding", "refused"}

(* The old judge of a marker's owner o, as P2 sees it. PidAlive is        *)
(* _pid_is_running / _pid_alive (os.kill(pid, 0)); CtReadable is          *)
(* process_create_time(pid) returning a value. A legacy breadcrumb is     *)
(* judged by the pid alone (_marker_owner_is_live). A v2 marker with a    *)
(* readable creation time compares it with the recorded one within 2 s    *)
(* (_incarnation), which a reused pid fails; with an unreadable one the   *)
(* verdict is None and _identity_live falls back to                       *)
(* age = now - started_at at most UPDATE_MARKER_MAX_AGE_SECONDS, which a  *)
(* started_at ahead of the reader's clock (negative age) always passes.   *)
PidAlive(o) == Running(o) \/ (o = "p1" /\ reused)
CtReadable(o) == Running(o) \/ reusedCt
JudgedLive(o) ==
    /\ o # "none"
    /\ PidAlive(o)
    /\ IF mKind = "legacy" THEN TRUE
       ELSE IF CtReadable(o) THEN Running(o)
       ELSE mAhead \/ ~late

(* UpdateLock.acquire: _acquire_checkout, then _claim_marker publishes the *)
(* marker (_publish_exclusive). A legacy updater wrote "pid=N" into        *)
(* .update-incomplete and held no lock the repair checks.                  *)
P1Acquires ==
    /\ pc["p1"] = "idle" /\ lock = "none" /\ mOwner = "none"
    /\ \E k \in Kinds, a \in ClockAhead:
         /\ lock' = IF k = "legacy" THEN "none" ELSE "p1"
         /\ mOwner' = "p1" /\ mKind' = k /\ mAhead' = a
    /\ late' = FALSE
    /\ pc' = [pc EXCEPT !["p1"] = "holding"]
    /\ UNCHANGED <<reused, reusedCt, refusal>>

(* UpdateLock.release: _release_marker deletes our marker, then the lock. *)
P1Finishes ==
    /\ pc["p1"] = "holding"
    /\ pc' = [pc EXCEPT !["p1"] = "done"]
    /\ lock' = IF lock = "p1" THEN "none" ELSE lock
    /\ mOwner' = IF mOwner = "p1" THEN "none" ELSE mOwner
    /\ UNCHANGED <<mKind, mAhead, reused, reusedCt, late, refusal>>

(* SIGKILL, OOM, power loss: the kernel releases the flock; the marker stays. *)
P1IsKilled ==
    /\ pc["p1"] = "holding"
    /\ pc' = [pc EXCEPT !["p1"] = "dead"]
    /\ lock' = IF lock = "p1" THEN "none" ELSE lock
    /\ UNCHANGED <<mOwner, mKind, mAhead, reused, reusedCt, late, refusal>>

(* The process table hands P1's pid number to an unrelated process. *)
PidReused ==
    /\ pc["p1"] = "dead" /\ ~reused
    /\ \E r \in ReusedCtReadable: reused' = TRUE /\ reusedCt' = r
    /\ UNCHANGED <<pc, lock, mOwner, mKind, mAhead, late, refusal>>

(* Wall-clock time passes beyond the 20-minute ceiling (between attempts). *)
CeilingPasses ==
    /\ mOwner # "none" /\ ~late
    /\ late' = TRUE
    /\ UNCHANGED <<pc, lock, mOwner, mKind, mAhead, reused, reusedCt, refusal>>

(* P2: UpdateLock(install_root=...).acquire() or recover_if_needed.        *)
(* A held kernel lock refuses; a free one is taken, then the marker is     *)
(* judged under marker_mutex: live -> _adopt_or_refuse refuses and the     *)
(* lock is dropped; dead -> unlink and publish our own claim.              *)
Refusal == IF pc["p1"] = "holding" THEN "alive" ELSE IF late THEN "late" ELSE "early"

P2TriesToAcquire ==
    /\ pc["p2"] = "idle"
    /\ IF lock # "none" \/ JudgedLive(mOwner)
       THEN /\ pc' = [pc EXCEPT !["p2"] = "refused"]
            /\ refusal' = Refusal
            /\ UNCHANGED <<lock, mOwner, mKind, mAhead, late>>
       ELSE /\ pc' = [pc EXCEPT !["p2"] = "holding"]
            /\ lock' = "p2" /\ mOwner' = "p2" /\ mKind' = "v2" /\ mAhead' = FALSE
            /\ late' = FALSE /\ refusal' = "none"
    /\ UNCHANGED <<reused, reusedCt>>

(* "Another update is in progress": the user runs `hermes update` again later. *)
P2Retries ==
    /\ pc["p2"] = "refused"
    /\ pc' = [pc EXCEPT !["p2"] = "idle"]
    /\ refusal' = "none"
    /\ UNCHANGED <<lock, mOwner, mKind, mAhead, reused, reusedCt, late>>

P2Finishes ==
    /\ pc["p2"] = "holding"
    /\ pc' = [pc EXCEPT !["p2"] = "done"]
    /\ lock' = "none" /\ mOwner' = "none"
    /\ UNCHANGED <<mKind, mAhead, reused, reusedCt, late, refusal>>

BothFinished ==
    /\ pc["p2"] = "done" /\ pc["p1"] \in {"done", "dead"}
    /\ UNCHANGED vars

Next ==
    \/ P1Acquires \/ P1Finishes \/ P1IsKilled \/ PidReused \/ CeilingPasses
    \/ P2TriesToAcquire \/ P2Retries \/ P2Finishes \/ BothFinished

Spec == Init /\ [][Next]_vars

(* Never two holders: a live holder's lock is never taken over. *)
NoLiveTakeover == ~(pc["p1"] = "holding" /\ pc["p2"] = "holding")

(* A dead holder never blocks a taker past the ceiling: a refusal made     *)
(* after it happens only while the holder is alive.                        *)
NoWedge == refusal # "late"

==================================================================================
