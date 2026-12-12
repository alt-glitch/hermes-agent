---------------------------- MODULE McpConnectionNew ----------------------------
(***************************************************************************)
(* The NEW design of one connection to one MCP server                      *)
(* (`tools/mcp/client/lifecycle.py`, `client/connection.py`, `calls.py`).    *)
(*                                                                         *)
(* One supervisor per connection is the only opener of a transport, and an *)
(* attempt exists only in state "connecting", so attempts never overlap.   *)
(* States move only along TABLE. A write call that was in flight when the  *)
(* transport died is answered "outcome uncertain" and never sent again. A  *)
(* reload (or a session start) rebuilds a parked connection at once; the   *)
(* parked self-probe never re-tries refused credentials or a broken        *)
(* command by itself.                                                      *)
(***************************************************************************)
EXTENDS Naturals

CONSTANTS Budget

Servers == {"up", "down", "auth", "broken"}
States == {"idle", "connecting", "live", "degraded", "parked", "recycled", "closed"}
Parks == {"none", "transient", "auth", "permanent"}

\* The legal moves (`lifecycle.TABLE`), as <<from, event, to>>.
TABLE == {<<"idle", "start", "connecting">>, <<"recycled", "start", "connecting">>,
          <<"connecting", "connected", "live">>, <<"connecting", "failed", "degraded">>,
          <<"connecting", "give_up", "parked">>, <<"live", "dropped", "degraded">>,
          <<"live", "give_up", "parked">>,
          <<"live", "recycle", "recycled">>, <<"degraded", "retry", "connecting">>,
          <<"parked", "wake", "connecting">>}
          \cup {<<s, "close", "closed">> : s \in States \ {"closed"}}

VARIABLES
  state,      \* the connection's State
  park,       \* why it is parked
  failures,   \* consecutive failed attempts
  drops,      \* short connections with no answer since discovery
  server,     \* what the server would do with a connect now (the environment)
  attempts,   \* transports being opened right now
  call,       \* one write call: none | sent | ran | done
  executions, \* times the server ran that call
  revived,    \* FALSE once a reload with the server up left the connection parked
  stormed,    \* TRUE once an attempt started from a park only new inputs may lift
  moved       \* the last move, <<from, event, to>>, or <<>> before the first

vars == <<state, park, failures, drops, server, attempts, call, executions, revived, stormed, moved>>

Bump(n) == IF n < Budget + 1 THEN n + 1 ELSE n   \* "over budget" is all the model needs to know

Reason == IF server = "auth" THEN "auth" ELSE IF server = "broken" THEN "permanent" ELSE "transient"

Go(event, to) == state' = to /\ moved' = <<state, event, to>>

Init == /\ drops = 0 /\ state = "idle" /\ park = "none" /\ failures = 0 /\ server \in Servers /\ attempts = 0
        /\ call = "none" /\ executions = 0 /\ revived = TRUE /\ stormed = FALSE /\ moved = <<>>

ServerChanges == \E s \in Servers : server' = s /\ UNCHANGED <<drops, state, park, failures, attempts, call, executions,
                                                              revived, stormed, moved>>

Start == /\ state \in {"idle", "recycled"} /\ Go("start", "connecting") /\ attempts' = attempts + 1
         /\ UNCHANGED <<drops, park, failures, server, call, executions, revived, stormed>>

\* A caller (or the backoff timer) asks again; a parked one only when it may recover by itself.
Retry == /\ state = "degraded" /\ Go("retry", "connecting") /\ attempts' = attempts + 1
         /\ UNCHANGED <<drops, park, failures, server, call, executions, revived, stormed>>

Probe == /\ state = "parked" /\ park = "transient" /\ Go("wake", "connecting") /\ attempts' = attempts + 1
         /\ stormed' = (stormed \/ park \in {"auth", "permanent"})
         /\ UNCHANGED <<drops, park, failures, server, call, executions, revived>>

Connected == /\ state = "connecting" /\ server = "up" /\ Go("connected", "live") /\ attempts' = attempts - 1
             /\ park' = "none" /\ failures' = 0 /\ UNCHANGED <<drops, server, call, executions, revived, stormed>>

Failed == /\ state = "connecting" /\ server # "up" /\ attempts' = attempts - 1 /\ failures' = Bump(failures)
          /\ IF park # "none" \/ server \in {"auth", "broken"} \/ Bump(failures) > Budget
               THEN Go("give_up", "parked") /\ park' = Reason
               ELSE Go("failed", "degraded") /\ park' = park
          /\ UNCHANGED <<drops, server, call, executions, revived, stormed>>

Dropped == /\ state = "live" /\ server # "up" /\ drops' = Bump(drops)
           /\ IF Bump(drops) > Budget
                 THEN Go("give_up", "parked") /\ park' = "transient"
                 ELSE Go("dropped", "degraded") /\ park' = park
           /\ UNCHANGED <<failures, server, attempts, call, executions, revived, stormed>>

\* A reply after discovery or a full keepalive interval proves the session.
Stable == /\ state = "live" /\ server = "up" /\ drops' = 0
          /\ UNCHANGED <<state, park, failures, server, attempts, call, executions, revived, stormed, moved>>

Recycle == /\ state = "live" /\ call \in {"none", "done"} /\ Go("recycle", "recycled")
           /\ UNCHANGED <<drops, park, failures, server, attempts, call, executions, revived, stormed>>

\* A reload with the server up rebuilds a parked connection: a fresh one starts connecting.
Reload == /\ server = "up" /\ state = "parked"
          /\ state' = "connecting" /\ moved' = <<>> /\ park' = "none" /\ failures' = 0 /\ attempts' = attempts + 1
          /\ revived' = (revived /\ state' # "parked")
          /\ drops' = 0 /\ UNCHANGED <<server, call, executions, stormed>>

Close == /\ state # "closed" /\ Go("close", "closed")
         /\ attempts' = IF state = "connecting" THEN attempts - 1 ELSE attempts
         /\ UNCHANGED <<drops, park, failures, server, call, executions, revived, stormed>>

CallSent == /\ state = "live" /\ call = "none" /\ call' = "sent"
            /\ UNCHANGED <<drops, state, park, failures, server, attempts, executions, revived, stormed, moved>>

ServerRuns == /\ state = "live" /\ server = "up" /\ call = "sent" /\ call' = "ran" /\ executions' = executions + 1
              /\ UNCHANGED <<drops, state, park, failures, server, attempts, revived, stormed, moved>>

Answered == /\ state = "live" /\ call = "ran" /\ call' = "done"
            /\ drops' = 0 /\ UNCHANGED <<state, park, failures, server, attempts, executions, revived, stormed, moved>>

\* The transport died with the call in flight: the caller hears "outcome uncertain"; nothing is resent.
LostInFlight == /\ state # "live" /\ call \in {"sent", "ran"} /\ call' = "done"
                /\ UNCHANGED <<drops, state, park, failures, server, attempts, executions, revived, stormed, moved>>

Next == Stable \/ ServerChanges \/ Start \/ Retry \/ Probe \/ Connected \/ Failed \/ Dropped \/ Recycle \/ Reload \/ Close
        \/ CallSent \/ ServerRuns \/ Answered \/ LostInFlight

TypeOK == /\ state \in States /\ park \in Parks /\ server \in Servers /\ attempts \in 0..2
          /\ call \in {"none", "sent", "ran", "done"} /\ executions \in 0..2

AtMostOneAttempt == attempts <= 1
NeverReplayed == executions <= 1
MovesFollowTheTable == moved = <<>> \/ moved \in TABLE
ReloadRevives == revived
NoRetryStorm == ~stormed
DropBudget == moved = <<"live", "dropped", "degraded">> => drops <= Budget
================================================================================
