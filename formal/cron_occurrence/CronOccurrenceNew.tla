--------------------------- MODULE CronOccurrenceNew ---------------------------
(***************************************************************************)
(* The NEW cron occurrence protocol, in ARCHITECTURE.md nouns.              *)
(*                                                                         *)
(* - The job store is a map keyed by job id (`jobs` table, PRIMARY KEY id): *)
(*   a duplicate record cannot be represented, and nothing about "already  *)
(*   fired" is stored on the job.                                          *)
(* - `runs` in the profile's one SQLite store holds one row per            *)
(*   (job id, scheduled instant), UNIQUE. A dispatcher claims an occurrence *)
(*   by INSERTing its row; a second insert of the same key conflicts.       *)
(* - The row carries a `Lease`: holder (a `proc.ProcessId`: pid + start     *)
(*   time), a fencing token, and renewed_at. Every write after the claim    *)
(*   (renew, start, finish) is `UPDATE ... WHERE token = :mine`.            *)
(* - A claimed row whose run has not started is reclaimed only when the     *)
(*   lease is not live: the holder's ProcessId is gone, or it has not       *)
(*   renewed within the TTL. Reclaim bumps the token, so the old holder's   *)
(*   start fails. A started row is never run again: if its holder dies or   *)
(*   goes silent it is settled `unknown` (at most once).                   *)
(*                                                                         *)
(* Every trigger (built-in tick, external fire, redelivered fire, misfire   *)
(* sweep, a stale or imported job record) reduces to one call:             *)
(* claim(job id, s) for some lattice instant s <= now. The model lets every *)
(* process ask for every such s at any time, which covers all of them.     *)
(***************************************************************************)
EXTENDS Naturals

CONSTANTS Procs,       \* processes sharing one profile's store
          TTL,         \* lease TTL, clock units
          Period,      \* schedule period, clock units
          MaxNow,      \* clock bound
          MaxCrashes

Slots   == {s \in 0..MaxNow : s % Period = 0}     \* the schedule lattice within the bound
Incs    == 1..(MaxCrashes + 1)
Owners  == Procs \X Incs
NoOwner == <<"nobody", 0>>
MaxTok  == MaxNow + MaxCrashes + 2
States  == {"none", "claimed", "running", "done", "unknown"}
NoRow   == [st |-> "none", holder |-> NoOwner, tok |-> 0, renewed |-> 0]
IdleDisp == [ph |-> "idle", slot |-> 0, tok |-> 0, lost |-> FALSE]

VARIABLES
  now,      \* the clock
  row,      \* runs table: one row per scheduled instant of job J
  alive,    \* process is running
  inc,      \* process incarnation (ProcessId)
  disp,     \* the process's dispatch: queued (lease held, run not started) or running
  runs,     \* runs started per scheduled instant
  crashes

vars == <<now, row, alive, inc, disp, runs, crashes>>

Me(p)   == <<p, inc[p]>>
Dead(o) == o # NoOwner /\ (~alive[o[1]] \/ inc[o[1]] # o[2])
\* proc.Lease: live while the holder's ProcessId is the same live process and it renewed within TTL
LeaseLive(r) == ~Dead(r.holder) /\ now < r.renewed + TTL

-----------------------------------------------------------------------------
\* INSERT INTO runs(job, instant, holder, token, renewed) ... ON CONFLICT DO NOTHING
DispatcherClaims(p, s) ==
  /\ alive[p] /\ disp[p].ph = "idle"
  /\ s \in Slots /\ s <= now
  /\ row[s].st = "none"
  /\ row' = [row EXCEPT ![s] = [st |-> "claimed", holder |-> Me(p), tok |-> 1, renewed |-> now]]
  /\ disp' = [disp EXCEPT ![p] = [ph |-> "queued", slot |-> s, tok |-> 1, lost |-> FALSE]]
  /\ UNCHANGED <<now, alive, inc, runs, crashes>>

\* UPDATE runs SET holder = :me, token = token + 1, renewed = :now
\*   WHERE job = :j AND instant = :s AND state = 'claimed' AND token = :seen   (lease judged not live)
DispatcherReclaims(p, s) ==
  /\ alive[p] /\ disp[p].ph = "idle"
  /\ s \in Slots /\ s <= now
  /\ row[s].st = "claimed" /\ ~LeaseLive(row[s])
  /\ row' = [row EXCEPT ![s] = [st |-> "claimed", holder |-> Me(p), tok |-> row[s].tok + 1, renewed |-> now]]
  /\ disp' = [q \in Procs |->
               IF q = p THEN [ph |-> "queued", slot |-> s, tok |-> row[s].tok + 1, lost |-> FALSE]
               ELSE IF disp[q].ph = "queued" /\ disp[q].slot = s /\ disp[q].tok = row[s].tok
                    THEN [disp[q] EXCEPT !.lost = TRUE]
                    ELSE disp[q]]
  /\ UNCHANGED <<now, alive, inc, runs, crashes>>

\* The process heartbeat renews every lease it holds; it may stall.
LeaseRenews(p) ==
  /\ alive[p] /\ disp[p].ph \in {"queued", "running"}
  /\ row[disp[p].slot].tok = disp[p].tok /\ row[disp[p].slot].renewed # now
  /\ row' = [row EXCEPT ![disp[p].slot].renewed = now]
  /\ UNCHANGED <<now, alive, inc, disp, runs, crashes>>

\* UPDATE runs SET state = 'running' WHERE ... AND state = 'claimed' AND token = :mine
WorkerStarts(p) ==
  /\ alive[p] /\ disp[p].ph = "queued"
  /\ LET s == disp[p].slot IN
     /\ row[s].st = "claimed" /\ row[s].tok = disp[p].tok
     /\ row' = [row EXCEPT ![s].st = "running", ![s].renewed = now]
     /\ runs' = [runs EXCEPT ![s] = @ + 1]
     /\ disp' = [disp EXCEPT ![p].ph = "running"]
  /\ UNCHANGED <<now, alive, inc, crashes>>

\* The start's CAS matched no row: the claim was taken over; the worker stops.
StaleWorkerStops(p) ==
  /\ alive[p] /\ disp[p].ph = "queued"
  /\ LET s == disp[p].slot IN ~(row[s].st = "claimed" /\ row[s].tok = disp[p].tok)
  /\ disp' = [disp EXCEPT ![p] = IdleDisp]
  /\ UNCHANGED <<now, row, alive, inc, runs, crashes>>

\* UPDATE runs SET state = 'done' WHERE ... AND state = 'running' AND token = :mine;
\* a fenced-out holder's result is discarded.
RunFinishes(p) ==
  /\ alive[p] /\ disp[p].ph = "running"
  /\ LET s == disp[p].slot IN
     row' = IF row[s].st = "running" /\ row[s].tok = disp[p].tok
            THEN [row EXCEPT ![s].st = "done"] ELSE row
  /\ disp' = [disp EXCEPT ![p] = IdleDisp]
  /\ UNCHANGED <<now, alive, inc, runs, crashes>>

\* A started run whose lease is not live is settled unknown, never run again;
\* the token bump fences the silent holder's late finish.
SilentRunSettled(p, s) ==
  /\ alive[p] /\ s \in Slots
  /\ row[s].st = "running" /\ ~LeaseLive(row[s])
  /\ row' = [row EXCEPT ![s].st = "unknown", ![s].tok = row[s].tok + 1]
  /\ UNCHANGED <<now, alive, inc, disp, runs, crashes>>

-----------------------------------------------------------------------------
ProcessCrashes(p) ==
  /\ alive[p] /\ crashes < MaxCrashes
  /\ alive' = [alive EXCEPT ![p] = FALSE]
  /\ disp' = [disp EXCEPT ![p] = IdleDisp]
  /\ crashes' = crashes + 1
  /\ UNCHANGED <<now, row, inc, runs>>

ProcessRestarts(p) ==
  /\ ~alive[p]
  /\ alive' = [alive EXCEPT ![p] = TRUE]
  /\ inc' = [inc EXCEPT ![p] = @ + 1]
  /\ UNCHANGED <<now, row, disp, runs, crashes>>

ClockTicks ==
  /\ now < MaxNow
  /\ now' = now + 1
  /\ UNCHANGED <<row, alive, inc, disp, runs, crashes>>

TimeBoundReached == now = MaxNow /\ UNCHANGED vars

-----------------------------------------------------------------------------
Init ==
  /\ now = 0
  /\ row = [s \in Slots |-> NoRow]
  /\ alive = [p \in Procs |-> TRUE]
  /\ inc = [p \in Procs |-> 1]
  /\ disp = [p \in Procs |-> IdleDisp]
  /\ runs = [s \in Slots |-> 0]
  /\ crashes = 0

Next ==
  \/ \E p \in Procs :
       \/ \E s \in Slots : DispatcherClaims(p, s) \/ DispatcherReclaims(p, s) \/ SilentRunSettled(p, s)
       \/ LeaseRenews(p) \/ WorkerStarts(p) \/ StaleWorkerStops(p) \/ RunFinishes(p)
       \/ ProcessCrashes(p) \/ ProcessRestarts(p)
  \/ ClockTicks
  \/ TimeBoundReached

Spec == Init /\ [][Next]_vars

-----------------------------------------------------------------------------
TypeOK ==
  /\ now \in 0..MaxNow
  /\ row \in [Slots -> [st : States, holder : Owners \cup {NoOwner}, tok : 0..MaxTok, renewed : 0..MaxNow]]
  /\ alive \in [Procs -> BOOLEAN]
  /\ inc \in [Procs -> Incs]
  /\ disp \in [Procs -> [ph : {"idle", "queued", "running"}, slot : 0..MaxNow, tok : 0..MaxTok, lost : BOOLEAN]]
  /\ runs \in [Slots -> 0..3]
  /\ crashes \in 0..MaxCrashes

\* CRON-5: each scheduled occurrence starts at most one run.
OneRunPerOccurrence == \A s \in Slots : runs[s] <= 1

\* CRON-8: a dispatch whose claim on the occurrence was taken over by another
\* process before its run started never starts that run.
ReclaimedOwnerNeverRuns == \A p \in Procs : disp[p].ph = "running" => ~disp[p].lost
=============================================================================
