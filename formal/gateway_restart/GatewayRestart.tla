---------------------------- MODULE GatewayRestart ----------------------------
(***************************************************************************)
(* A gateway restart that waits for idle (`main`'s gateway/                *)
(* restart_when_idle.py, 579565e0e1; the rewrite's hermes.gateway.process. *)
(* serve._when_idle). SIGUSR1, `/restart`, `hermes gateway restart` and    *)
(* `hermes update` ask for it: the gateway keeps serving, waits until the  *)
(* work it counts is done, closes admission in the tick that sees idle     *)
(* (3fed600eba), then stops (exit 75) and its successor starts.            *)
(*                                                                         *)
(* Work comes from `Sources`: chat (a platform message's turn, or the API  *)
(* server's run), rpc (a desktop or terminal UI connected to the gateway's *)
(* own app server), cron (the profile's scheduler runs a job), deleg (a    *)
(* background delegation a turn dispatched; it outlives the turn).         *)
(* `Counted` is what the idle check counts; `Gated` the sources whose new  *)
(* work waits for the next process once admission is closed (a chat       *)
(* message stays in the ledger and is replayed). Work still running when   *)
(* the process stops is cut off: that is what the restart must never do.   *)
(***************************************************************************)
EXTENDS Naturals

CONSTANTS Sources, Counted, Gated, MaxRuns, LateClose

VARIABLES phase, run, interrupted, deferred
vars == <<phase, run, interrupted, deferred>>

TypeOK ==
  /\ phase \in {"serving", "waiting", "verdict", "closed", "stopped"}
  /\ run \in [Sources -> 0..MaxRuns]
  /\ interrupted \in BOOLEAN /\ deferred \in BOOLEAN

Init == /\ phase = "serving" /\ run = [s \in Sources |-> 0] /\ interrupted = FALSE /\ deferred = FALSE

Up == phase # "stopped"
Closed(s) == phase = "closed" /\ s \in Gated
Turns == run["chat"] + run["rpc"]

\* New work from source s. A delegation is dispatched by a running turn. Once admission is closed a gated
\* source's work waits for the next process (`Runtime.closing`: the message stays in the ledger).
Start(s) ==
  /\ Up /\ run[s] < MaxRuns
  /\ s = "deleg" => Turns > 0
  /\ IF Closed(s)
     THEN /\ deferred' = TRUE /\ UNCHANGED run
     ELSE /\ run' = [run EXCEPT ![s] = @ + 1] /\ UNCHANGED deferred
  /\ UNCHANGED <<phase, interrupted>>

Finish(s) == /\ Up /\ run[s] > 0 /\ run' = [run EXCEPT ![s] = @ - 1]
             /\ UNCHANGED <<phase, interrupted, deferred>>

\* SIGUSR1, `/restart`, `hermes gateway restart`, `hermes update`.
Request == /\ phase = "serving" /\ phase' = "waiting" /\ UNCHANGED <<run, interrupted, deferred>>

\* The wait's tick sees nothing it counts running: admission closes in the same tick (or, LateClose, main before
\* 3fed600eba: one step later, after the stop's helper launch yields).
Idle(r) == \A s \in Counted : r[s] = 0
Verdict == /\ phase = "waiting" /\ Idle(run)
           /\ phase' = IF LateClose THEN "verdict" ELSE "closed"
           /\ UNCHANGED <<run, interrupted, deferred>>
CloseAdmission == /\ phase = "verdict" /\ phase' = "closed" /\ UNCHANGED <<run, interrupted, deferred>>
VerdictStart(s) ==   \* the window LateClose leaves: admission is still open
  /\ phase = "verdict" /\ run[s] < MaxRuns /\ (s = "deleg" => Turns > 0)
  /\ run' = [run EXCEPT ![s] = @ + 1] /\ UNCHANGED <<phase, interrupted, deferred>>

\* The process stops (`serve`'s shutdown: notify, host.stop, Live.close): whatever still runs is cut off.
Stop == /\ phase = "closed" /\ phase' = "stopped"
        /\ interrupted' = (\E s \in Sources : run[s] > 0)
        /\ UNCHANGED <<run, deferred>>

Next ==
  \/ Request \/ Verdict \/ CloseAdmission \/ Stop
  \/ \E s \in Sources : Start(s) \/ Finish(s) \/ VerdictStart(s)

Spec == Init /\ [][Next]_vars

\* A restart that waits for idle never cuts off work that was running (only a forced restart or a stop may).
NothingCutOff == ~interrupted
=============================================================================
