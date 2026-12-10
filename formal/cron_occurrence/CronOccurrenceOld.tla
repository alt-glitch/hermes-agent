--------------------------- MODULE CronOccurrenceOld ---------------------------
(***************************************************************************)
(* The ORIGINAL cron store protocol, as hermes-baseline 770108ef16 behaves. *)
(*                                                                         *)
(* One recurring job J (an interval job). jobs.json is a LIST of records;  *)
(* with Twin = TRUE it holds a second record with the same id (hand edit,  *)
(* import). Every by-id write (_with_job cron/jobs.py:1644, _DueScan.find   *)
(* and persist :2896-2904) touches the FIRST record only, so the fire      *)
(* claim, the pending slot and mark_job_run live on record 1, while        *)
(* advance_next_runs (:2689) advances every record with the id and the due *)
(* scan and the misfire sweep look at every record.                        *)
(*                                                                         *)
(* "Already fired" is spread over next_run_at, fire_claim (lease of TTL,    *)
(* cron/constants.py:9), pending_slot (stamped by the due scan, never      *)
(* renewed, cron/occurrences.py:87-125), the in-process running set        *)
(* (try_register_running_job, cron/scheduler.py:778) and the executions    *)
(* ledger (completed_occurrence, cron/occurrences.py:22).                   *)
(*                                                                         *)
(* Trigger = "builtin": in-process tickers (gateway, `hermes cron tick`)    *)
(* serialized by .tick.lock (cron/scheduler_tick.py:100-212).              *)
(* Trigger = "external": an external CronScheduler provider fires the job  *)
(* (fire_due / claim_fire, cron/scheduler_provider.py:193-248) and the     *)
(* gateway's misfire sweep fires overdue records every housekeeping pass   *)
(* (fire_overdue_jobs :354-445, gateway/run.py:4248).                      *)
(*                                                                         *)
(* One clock unit = 5 minutes (one housekeeping pass, the fire-claim TTL). *)
(***************************************************************************)
EXTENDS Naturals

CONSTANTS Procs,       \* processes sharing one profile's cron store
          Twin,        \* jobs.json holds a second record with J's id
          Trigger,     \* "builtin" or "external"
          TTL,         \* FIRE_CLAIM_TTL_SECONDS (300 s), clock units
          Grace,       \* cron.misfire_grace_minutes (10 min default), clock units
          Period,      \* the job's interval (60 min), clock units
          MaxNow,      \* clock bound
          MaxCrashes   \* process crashes allowed in one behavior

Recs     == IF Twin THEN 1..2 ELSE 1..1
Instants == 0..(MaxNow + Period)
Incs     == 1..(MaxCrashes + 1)
Owners   == Procs \X Incs            \* host:pid, one pid per incarnation
NoOwner  == <<"nobody", 0>>
NoClaim  == [by |-> NoOwner, at |-> 0]
NoPend   == [slot |-> 0, by |-> NoOwner, at |-> 0]
IdleDisp == [ph |-> "idle", slot |-> 0, lost |-> FALSE]
IdleScan == [ph |-> "idle", due |-> [r \in Recs |-> FALSE], slot |-> [r \in Recs |-> 0]]

VARIABLES
  now,       \* the clock
  next,      \* next_run_at of each jobs.json record
  claim,     \* fire_claim on record 1: {by, at}
  pend,      \* pending_slot on record 1: {scheduled_at, by, at}
  alive,     \* process is running
  inc,       \* process incarnation (pid)
  disp,      \* the process's dispatch of J (the running set holds at most one)
  scan,      \* the process's tick in progress
  tickLock,  \* holder of .tick.lock
  swept,     \* records the misfire sweep already visited this pass
  runs,      \* runs started per scheduled instant (run_job called)
  done,      \* instants with a completed executions row
  crashes

vars == <<now, next, claim, pend, alive, inc, disp, scan, tickLock, swept, runs, done, crashes>>

Me(p)   == <<p, inc[p]>>
Dead(o) == o # NoOwner /\ (~alive[o[1]] \/ inc[o[1]] # o[2])
\* _claim_is_live (cron/jobs.py:2248): aged within [0, TTL) and owner not provably dead
\* (_claim_owner_is_dead, cron/scheduler_ownership.py:151: same host, pid gone).
Live(c) == c.by # NoOwner /\ now < c.at + TTL /\ ~Dead(c.by)

\* A dispatch of q that has not started its run and whose claim is c.
UnstartedHolder(q, c) == c.by = Me(q) /\ disp[q].ph \in {"queued", "claimed"}

-----------------------------------------------------------------------------
(* claim_job_for_fire (cron/jobs.py:2729-2796) on record 1, for a run whose  *)
(* trigger names instant `slot`. Lost when a live claim exists; refused when *)
(* record 1's own due instant already has a completed ledger row; otherwise  *)
(* stamp the claim, drop pending_slot, advance record 1's next_run_at.       *)
ClaimFire(p, slot) ==
  \/ /\ Live(claim)
     /\ disp' = [disp EXCEPT ![p] = IdleDisp]
     /\ UNCHANGED <<next, claim, pend>>
  \/ /\ ~Live(claim)
     /\ next[1] <= now /\ next[1] \in done
     /\ next' = [next EXCEPT ![1] = now + Period]
     /\ disp' = [disp EXCEPT ![p] = IdleDisp]
     /\ UNCHANGED <<claim, pend>>
  \/ /\ ~Live(claim)
     /\ ~(next[1] <= now /\ next[1] \in done)
     /\ claim' = [by |-> Me(p), at |-> now]
     /\ pend' = NoPend
     /\ next' = [next EXCEPT ![1] = now + Period]
     \* a stale claim taken from a dispatch that has not started yet; the claim
     \* itself carries nothing from the pending slot, so a dispatch that already
     \* lost its slot still wins here
     /\ disp' = [q \in Procs |->
                  IF q = p THEN [ph |-> "claimed", slot |-> slot, lost |-> disp[p].lost]
                  ELSE IF q # p /\ UnstartedHolder(q, claim)
                       THEN [disp[q] EXCEPT !.lost = TRUE]
                       ELSE disp[q]]

-----------------------------------------------------------------------------
(* Built-in tick, process p.                                                *)

\* get_due_jobs (cron/jobs.py:3272): each record's copy is evaluated in order;
\* _restore_unclaimed_slot (:3157, occurrences.py:104) restores a pending slot
\* stamped by THIS process when the job is not in its running set, or by another
\* process whose stamp is no longer Live; completed_occurrence (:3212) skips a
\* completed instant; a due recurring job gets pending_slot (:3266). Every write
\* is persist(job id) = record 1. Only record 1 can carry a pending slot.
TickScans(p) ==
  /\ Trigger = "builtin" /\ alive[p] /\ tickLock = "none" /\ scan[p].ph = "idle"
  /\ LET restore == pend.by # NoOwner /\ disp[p].ph = "idle"
                    /\ (pend.by = Me(p) \/ ~Live(pend))
         n1    == IF restore THEN pend.slot ELSE next[1]
         skip1 == n1 <= now /\ n1 \in done
         due1  == n1 <= now /\ n1 \notin done
         n2    == IF Twin THEN next[2] ELSE 0
         skip2 == Twin /\ n2 <= now /\ n2 \in done
         due2  == Twin /\ n2 <= now /\ n2 \notin done
         anyDue == due1 \/ due2
     IN /\ next' = [next EXCEPT ![1] = IF skip1 \/ skip2 THEN now + Period ELSE n1]
        /\ pend' = IF due2 THEN [slot |-> n2, by |-> Me(p), at |-> now]
                   ELSE IF due1 THEN [slot |-> n1, by |-> Me(p), at |-> now]
                   ELSE IF restore THEN NoPend ELSE pend
        \* restoring another live process's stamp takes the slot from its queued dispatch
        /\ disp' = [q \in Procs |->
                     IF restore /\ q # p /\ pend.by = Me(q) /\ disp[q].ph = "queued"
                     THEN [disp[q] EXCEPT !.lost = TRUE] ELSE disp[q]]
        /\ scan' = [scan EXCEPT ![p] =
                     IF anyDue
                     THEN [ph |-> "scanned",
                           due |-> [r \in Recs |-> IF r = 1 THEN due1 ELSE due2],
                           slot |-> [r \in Recs |-> IF r = 1 THEN n1 ELSE n2]]
                     ELSE IdleScan]
        /\ tickLock' = IF anyDue THEN p ELSE tickLock
  /\ UNCHANGED <<now, claim, alive, inc, swept, runs, done, crashes>>

\* _advance_or_drop_recurring -> advance_next_runs (cron/jobs.py:2678): every
\* record with the id moves to now + Period before any run.
TickAdvances(p) ==
  /\ alive[p] /\ scan[p].ph = "scanned"
  /\ next' = [r \in Recs |-> now + Period]
  /\ scan' = [scan EXCEPT ![p].ph = "advanced"]
  /\ UNCHANGED <<now, claim, pend, alive, inc, disp, tickLock, swept, runs, done, crashes>>

\* _submit_with_guard (cron/scheduler.py:4094) for each due entry in order:
\* try_register_running_job skips the job when it is already in the running
\* set, so at most one entry is queued; the tick then releases .tick.lock.
TickSubmits(p) ==
  /\ alive[p] /\ scan[p].ph = "advanced"
  /\ LET first == CHOOSE r \in Recs : scan[p].due[r] /\ \A q \in Recs : scan[p].due[q] => r <= q
     IN disp' = IF disp[p].ph = "idle"
                THEN [disp EXCEPT ![p] = [ph |-> "queued", slot |-> scan[p].slot[first], lost |-> FALSE]]
                ELSE disp
  /\ scan' = [scan EXCEPT ![p] = IdleScan]
  /\ tickLock' = "none"
  /\ UNCHANGED <<now, next, claim, pend, alive, inc, swept, runs, done, crashes>>

\* The pool worker starts: _process_due_job claims (cron/scheduler.py:4069).
WorkerClaims(p) ==
  /\ alive[p] /\ disp[p].ph = "queued"
  /\ ClaimFire(p, disp[p].slot)
  /\ UNCHANGED <<now, alive, inc, scan, tickLock, swept, runs, done, crashes>>

-----------------------------------------------------------------------------
(* External provider, process p.                                            *)

\* The provider's fire for the armed slot (fire_due -> claim_fire).
ProviderFires(p) ==
  /\ Trigger = "external" /\ alive[p] /\ disp[p].ph = "idle"
  /\ next[1] <= now
  /\ ClaimFire(p, next[1])
  /\ UNCHANGED <<now, alive, inc, scan, tickLock, swept, runs, done, crashes>>

\* fire_overdue_jobs (cron/scheduler_provider.py:390-439): every record of
\* load_jobs() overdue past the grace is fired through claim_fire(job id), which
\* claims on record 1. One visit per record per pass.
SweepVisits(p, r) ==
  /\ Trigger = "external" /\ alive[p] /\ disp[p].ph = "idle"
  /\ r \in Recs /\ r \notin swept[p]
  /\ next[r] + Grace <= now
  /\ swept' = [swept EXCEPT ![p] = @ \cup {r}]
  /\ ClaimFire(p, next[r])
  /\ UNCHANGED <<now, alive, inc, scan, tickLock, runs, done, crashes>>

-----------------------------------------------------------------------------
(* The run (run_one_job, cron/scheduler.py:2650), any trigger.              *)

\* _run_with_fire_claim_heartbeat validates ownership (:2590) before the body
\* calls run_job; a dispatch whose claim is no longer its own does not run.
RunStarts(p) ==
  /\ alive[p] /\ disp[p].ph = "claimed"
  /\ IF claim.by = Me(p)
     THEN /\ disp' = [disp EXCEPT ![p].ph = "running"]
          /\ runs' = [runs EXCEPT ![disp[p].slot] = @ + 1]
          /\ claim' = [claim EXCEPT !.at = now]
     ELSE /\ disp' = [disp EXCEPT ![p] = IdleDisp]
          /\ UNCHANGED <<runs, claim>>
  /\ UNCHANGED <<now, next, pend, alive, inc, scan, tickLock, swept, done, crashes>>

\* heartbeat_fire_claim (cron/jobs.py:2799), every 60 s; may stall.
RunHeartbeats(p) ==
  /\ alive[p] /\ disp[p].ph \in {"claimed", "running"}
  /\ claim.by = Me(p) /\ claim.at # now
  /\ claim' = [claim EXCEPT !.at = now]
  /\ UNCHANGED <<now, next, pend, alive, inc, disp, scan, tickLock, swept, runs, done, crashes>>

\* mark_job_run(expected_fire_owner) (cron/jobs.py:2485) then finish_execution:
\* a stale owner's completion is discarded.
RunFinishes(p) ==
  /\ alive[p] /\ disp[p].ph = "running"
  /\ IF claim.by = Me(p)
     THEN /\ claim' = NoClaim
          /\ pend' = NoPend
          /\ next' = [next EXCEPT ![1] = now + Period]
          /\ done' = done \cup {disp[p].slot}
     ELSE UNCHANGED <<claim, pend, next, done>>
  /\ disp' = [disp EXCEPT ![p] = IdleDisp]
  /\ UNCHANGED <<now, alive, inc, scan, tickLock, swept, runs, crashes>>

-----------------------------------------------------------------------------
(* Environment.                                                             *)

ProcessCrashes(p) ==
  /\ alive[p] /\ crashes < MaxCrashes
  /\ alive' = [alive EXCEPT ![p] = FALSE]
  /\ disp' = [disp EXCEPT ![p] = IdleDisp]
  /\ scan' = [scan EXCEPT ![p] = IdleScan]
  /\ tickLock' = IF tickLock = p THEN "none" ELSE tickLock
  /\ crashes' = crashes + 1
  /\ UNCHANGED <<now, next, claim, pend, inc, swept, runs, done>>

ProcessRestarts(p) ==
  /\ ~alive[p]
  /\ alive' = [alive EXCEPT ![p] = TRUE]
  /\ inc' = [inc EXCEPT ![p] = @ + 1]
  /\ UNCHANGED <<now, next, claim, pend, disp, scan, tickLock, swept, runs, done, crashes>>

ClockTicks ==
  /\ now < MaxNow
  /\ now' = now + 1
  /\ swept' = [p \in Procs |-> {}]
  /\ UNCHANGED <<next, claim, pend, alive, inc, disp, scan, tickLock, runs, done, crashes>>

TimeBoundReached == now = MaxNow /\ UNCHANGED vars

-----------------------------------------------------------------------------
Init ==
  /\ now = 0
  /\ next = [r \in Recs |-> 0]
  /\ claim = NoClaim
  /\ pend = NoPend
  /\ alive = [p \in Procs |-> TRUE]
  /\ inc = [p \in Procs |-> 1]
  /\ disp = [p \in Procs |-> IdleDisp]
  /\ scan = [p \in Procs |-> IdleScan]
  /\ tickLock = "none"
  /\ swept = [p \in Procs |-> {}]
  /\ runs = [s \in Instants |-> 0]
  /\ done = {}
  /\ crashes = 0

Next ==
  \/ \E p \in Procs :
       \/ TickScans(p) \/ TickAdvances(p) \/ TickSubmits(p) \/ WorkerClaims(p)
       \/ ProviderFires(p) \/ \E r \in Recs : SweepVisits(p, r)
       \/ RunStarts(p) \/ RunHeartbeats(p) \/ RunFinishes(p)
       \/ ProcessCrashes(p) \/ ProcessRestarts(p)
  \/ ClockTicks
  \/ TimeBoundReached

Spec == Init /\ [][Next]_vars

-----------------------------------------------------------------------------
TypeOK ==
  /\ now \in 0..MaxNow
  /\ next \in [Recs -> Instants]
  /\ claim \in [by : Owners \cup {NoOwner}, at : 0..MaxNow]
  /\ pend \in [slot : Instants, by : Owners \cup {NoOwner}, at : 0..MaxNow]
  /\ alive \in [Procs -> BOOLEAN]
  /\ inc \in [Procs -> Incs]
  /\ disp \in [Procs -> [ph : {"idle", "queued", "claimed", "running"}, slot : Instants, lost : BOOLEAN]]
  /\ scan \in [Procs -> [ph : {"idle", "scanned", "advanced"},
                         due : [Recs -> BOOLEAN], slot : [Recs -> Instants]]]
  /\ tickLock \in Procs \cup {"none"}
  /\ swept \in [Procs -> SUBSET Recs]
  /\ runs \in [Instants -> 0..3]
  /\ done \subseteq Instants
  /\ crashes \in 0..MaxCrashes

\* CRON-5: each scheduled occurrence starts at most one run.
OneRunPerOccurrence == \A s \in Instants : runs[s] <= 1

\* CRON-8: a dispatch whose claim on the occurrence was taken over by another
\* process before its run started never starts that run.
ReclaimedOwnerNeverRuns == \A p \in Procs : disp[p].ph = "running" => ~disp[p].lost

\* Exploration bound: the twin re-fires on every sweep pass forever.
RunsBound == \A s \in Instants : runs[s] <= 2
=============================================================================
