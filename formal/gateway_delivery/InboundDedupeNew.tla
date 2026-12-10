--------------------------- MODULE InboundDedupeNew ---------------------------
(***************************************************************************)
(* The same message id X, platform redelivery, adapter swap and restart    *)
(* as InboundDedupeOld, on the rewrite's layer-4 design:                   *)
(*  - adapters are stateless connections: no dedupe cache to hand over;    *)
(*  - the gateway admits an inbound by inserting its keyed record          *)
(*    (platform, bot, chat, message id) into its one store before          *)
(*    dispatch; an insert that hits the key is dropped there, whatever the *)
(*    row's state, and no caller ever waits on another caller's row;       *)
(*  - the reply belongs to the admission: the drain sends it once, as an   *)
(*    outbound write keyed by the admission id (OutboundWriteNew).         *)
(***************************************************************************)
EXTENDS Naturals

Adapters == {"A1", "A2"}

VARIABLES
    live,        \* the adapter instance the platform delivers to
    deliveries,  \* times the platform has delivered X
    row,         \* the store's admission record for X ("none" = key absent)
    turns,       \* turns started for X
    answers,     \* replies to X sent to the chat
    swapped      \* the one adapter replacement or restart has happened

vars == <<live, deliveries, row, turns, answers, swapped>>

TypeOK ==
    /\ live \in Adapters
    /\ deliveries \in 0..2
    /\ row \in {"none", "queued", "started", "terminal", "unknown"}
    /\ turns \in 0..2
    /\ answers \in 0..3
    /\ swapped \in BOOLEAN

\* One platform message id starts at most one turn and is answered at most once.
MessageIdActsOnce == turns <= 1 /\ answers <= 1

Init ==
    /\ live = "A1"
    /\ deliveries = 0
    /\ row = "none"
    /\ turns = 0
    /\ answers = 0
    /\ swapped = FALSE

Delivery == deliveries < 2

\* INSERT of the keyed record succeeds: the inbound is admitted, queued for the drain.
GatewayAdmitsNewKey ==
    /\ Delivery /\ row = "none"
    /\ deliveries' = deliveries + 1
    /\ row' = "queued"
    /\ UNCHANGED <<live, turns, answers, swapped>>

\* INSERT hits the unique key: the redelivery ends here, in any row state.
GatewayDropsKnownKey ==
    /\ Delivery /\ row # "none"
    /\ deliveries' = deliveries + 1
    /\ UNCHANGED <<live, row, turns, answers, swapped>>

DrainStartsTurn ==
    /\ row = "queued"
    /\ row' = "started"
    /\ turns' = turns + 1
    /\ UNCHANGED <<live, deliveries, answers, swapped>>

\* The admission's reply: one outbound write keyed by the admission id.
TurnFinishes ==
    /\ row = "started"
    /\ row' = "terminal"
    /\ answers' = answers + 1
    /\ UNCHANGED <<live, deliveries, turns, swapped>>

\* Swapping the connection object moves no state: there is none on it.
ReconnectReplacesAdapter ==
    /\ ~swapped /\ live = "A1"
    /\ live' = "A2"
    /\ swapped' = TRUE
    /\ UNCHANGED <<deliveries, row, turns, answers>>

\* A restart keeps the store; a turn lost mid-run is reported, never rerun.
ProcessRestarts ==
    /\ ~swapped
    /\ live' = "A2"
    /\ row' = IF row = "started" THEN "unknown" ELSE row
    /\ swapped' = TRUE
    /\ UNCHANGED <<deliveries, turns, answers>>

Quiet ==
    /\ deliveries = 2 /\ row \notin {"queued", "started"}
    /\ UNCHANGED vars

Next ==
    \/ GatewayAdmitsNewKey
    \/ GatewayDropsKnownKey
    \/ DrainStartsTurn
    \/ TurnFinishes
    \/ ReconnectReplacesAdapter
    \/ ProcessRestarts
    \/ Quiet

Spec == Init /\ [][Next]_vars
=============================================================================
