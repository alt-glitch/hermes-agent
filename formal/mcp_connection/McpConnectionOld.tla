---------------------------- MODULE McpConnectionOld ----------------------------
(***************************************************************************)
(* The OLD design (`main`: `tools/mcp/connection.py`, `manager.py`,        *)
(* `handlers.py`), reduced to the three behaviours its history kept fixing *)
(* (TS15). Each is switched on by a constant so one config shows one:      *)
(*                                                                         *)
(* - RaceyStart: two triggers (the discovery pass and a caller's wake)     *)
(*   each read "not connecting" and then spawn: the check and the act are  *)
(*   separate steps (b5ca19118e "guard against duplicate spawns").         *)
(* - Replay: a call in flight when the stdio child died is sent again on   *)
(*   the respawned child (144b86ef48 "avoid replay after mid-call exit").  *)
(* - ReloadIgnoresPark: a parked server waits for its probe timer (300 s   *)
(*   doubling to 3600 s); a reload does not wake it.                       *)
(***************************************************************************)
EXTENDS Naturals

CONSTANTS Budget, RaceyStart, Replay, ReloadIgnoresPark

Servers == {"up", "down"}
Triggers == {"discovery", "caller"}

VARIABLES state, failures, server, attempts, checked, call, executions, revived

vars == <<state, failures, server, attempts, checked, call, executions, revived>>

Bump(n) == IF n < Budget + 1 THEN n + 1 ELSE n

Init == /\ state = "idle" /\ failures = 0 /\ server \in Servers /\ attempts = 0 /\ checked = {}
        /\ call = "none" /\ executions = 0 /\ revived = TRUE

ServerChanges == \E s \in Servers : server' = s /\ UNCHANGED <<state, failures, attempts, checked, call, executions,
                                                              revived>>

\* `_in_connect_attempt` / `connecting` read by one trigger ...
Check(t) == /\ RaceyStart /\ t \notin checked /\ state \in {"idle", "degraded"} /\ checked' = checked \cup {t}
            /\ UNCHANGED <<state, failures, server, attempts, call, executions, revived>>
\* ... and acted on later, after the other trigger may have acted too.
Spawn(t) == /\ t \in checked /\ checked' = checked \ {t} /\ state' = "connecting" /\ attempts' = attempts + 1
            /\ UNCHANGED <<failures, server, call, executions, revived>>
Start == /\ ~RaceyStart /\ state \in {"idle", "degraded"} /\ state' = "connecting" /\ attempts' = attempts + 1
         /\ UNCHANGED <<failures, server, checked, call, executions, revived>>

Connected == /\ state = "connecting" /\ server = "up" /\ attempts > 0 /\ attempts' = attempts - 1
             /\ state' = (IF attempts = 1 THEN "live" ELSE "connecting") /\ failures' = 0
             /\ UNCHANGED <<server, checked, call, executions, revived>>

Failed == /\ state = "connecting" /\ server = "down" /\ attempts > 0 /\ attempts' = attempts - 1
          /\ failures' = Bump(failures)
          /\ state' = (IF attempts > 1 THEN "connecting" ELSE IF Bump(failures) > Budget THEN "parked" ELSE "degraded")
          /\ UNCHANGED <<server, checked, call, executions, revived>>

Dropped == /\ state = "live" /\ server = "down" /\ state' = "degraded"
           /\ UNCHANGED <<failures, server, attempts, checked, call, executions, revived>>

ProbeTimer == /\ state = "parked" /\ state' = "connecting" /\ attempts' = attempts + 1
              /\ UNCHANGED <<failures, server, checked, call, executions, revived>>

Reload == /\ server = "up" /\ state = "parked"
          /\ IF ReloadIgnoresPark
               THEN revived' = FALSE /\ UNCHANGED <<state, attempts>>
               ELSE state' = "connecting" /\ attempts' = attempts + 1 /\ revived' = revived
          /\ UNCHANGED <<failures, server, checked, call, executions>>

CallSent == /\ state = "live" /\ call = "none" /\ call' = "sent"
            /\ UNCHANGED <<state, failures, server, attempts, checked, executions, revived>>
ServerRuns == /\ state = "live" /\ server = "up" /\ call = "sent" /\ call' = "ran" /\ executions' = executions + 1
              /\ UNCHANGED <<state, failures, server, attempts, checked, revived>>
Answered == /\ state = "live" /\ call = "ran" /\ call' = "done"
            /\ UNCHANGED <<state, failures, server, attempts, checked, executions, revived>>
LostInFlight == /\ state # "live" /\ call \in {"sent", "ran"}
                /\ call' = (IF Replay THEN "sent" ELSE "done")
                /\ UNCHANGED <<state, failures, server, attempts, checked, executions, revived>>

Next == ServerChanges \/ Start \/ Connected \/ Failed \/ Dropped \/ ProbeTimer \/ Reload \/ CallSent \/ ServerRuns
        \/ Answered \/ LostInFlight \/ \E t \in Triggers : Check(t) \/ Spawn(t)

AtMostOneAttempt == attempts <= 1
NeverReplayed == executions <= 1
ReloadRevives == revived
================================================================================
