--------------------------- MODULE InboundDedupeOld ---------------------------
(***************************************************************************)
(* One platform message id X on the baseline gateway (770108ef16). The     *)
(* platform delivers X and redelivers it once (a webhook retry, a          *)
(* websocket resume replay, an unacked poll batch). Between the two, the   *)
(* receiving adapter may be replaced once by the reconnect watcher, or the *)
(* process may restart once.                                               *)
(*                                                                         *)
(* Two dedupe layers sit in front of a turn:                               *)
(*  1. each adapter instance's in-memory cache (WhatsApp Cloud's           *)
(*     OrderedDict `_seen_wamids`); a rebuilt adapter is seeded only from  *)
(*     predecessor attributes whose type is MessageDeduplicator            *)
(*     (`carry_inbound_dedup`);                                            *)
(*  2. the session authority's durable admission row, keyed by             *)
(*     (principal, session, request id = message id). A redelivery of an   *)
(*     admitted id resolves to that row: a settled row is dropped, an      *)
(*     unknown one gets the pause notice, and a row still queued or        *)
(*     running gets one more in-process waiter on the same reply.          *)
(* Each waiter's handler sends the reply it gets; a row with no waiter     *)
(* (recovered after a restart) is answered by its drain.                   *)
(***************************************************************************)
EXTENDS Naturals

CONSTANTS CarryCopiesCache  \* FALSE: the cache is not a MessageDeduplicator (WhatsApp Cloud, Matrix, email, Slack, relay)

Adapters == {"A1", "A2"}

VARIABLES
    live,        \* the adapter instance the platform delivers to
    seen,        \* [Adapters -> BOOLEAN]: X is in that instance's in-memory cache
    deliveries,  \* times the platform has delivered X (first + one redelivery)
    row,         \* the authority's admission row for X
    waiters,     \* in-process handler calls awaiting that row's reply
    turns,       \* turns started for X
    answers,     \* replies to X sent to the chat
    swapped      \* the one adapter replacement or restart has happened

vars == <<live, seen, deliveries, row, waiters, turns, answers, swapped>>

TypeOK ==
    /\ live \in Adapters
    /\ seen \in [Adapters -> BOOLEAN]
    /\ deliveries \in 0..2
    /\ row \in {"none", "queued", "started", "terminal", "unknown"}
    /\ waiters \in 0..2
    /\ turns \in 0..2
    /\ answers \in 0..3
    /\ swapped \in BOOLEAN

\* One platform message id starts at most one turn and is answered at most once.
MessageIdActsOnce == turns <= 1 /\ answers <= 1

Init ==
    /\ live = "A1"
    /\ seen = [a \in Adapters |-> FALSE]
    /\ deliveries = 0
    /\ row = "none"
    /\ waiters = 0
    /\ turns = 0
    /\ answers = 0
    /\ swapped = FALSE

Delivery == deliveries < 2

\* `_dedup_wamid` finds X in this instance's cache: dropped.
AdapterDropsDuplicate ==
    /\ Delivery /\ seen[live]
    /\ deliveries' = deliveries + 1
    /\ UNCHANGED <<live, seen, row, waiters, turns, answers, swapped>>

\* Cache miss: `_dedup_wamid` records X, `handle_message` -> runner -> `admit_message`.
\* No row yet: the authority commits a queued row and the caller waits on it.
AuthorityAdmitsNewRow ==
    /\ Delivery /\ ~seen[live] /\ row = "none"
    /\ seen' = [seen EXCEPT ![live] = TRUE]
    /\ deliveries' = deliveries + 1
    /\ row' = "queued"
    /\ waiters' = waiters + 1
    /\ UNCHANGED <<live, turns, answers, swapped>>

\* Cache miss on a row still queued or running: `reconcile_native_retry` returns the
\* same row and `admit_message` adds a second waiter on its admission id.
AuthorityJoinsLiveRow ==
    /\ Delivery /\ ~seen[live] /\ row \in {"queued", "started"}
    /\ seen' = [seen EXCEPT ![live] = TRUE]
    /\ deliveries' = deliveries + 1
    /\ waiters' = waiters + 1
    /\ UNCHANGED <<live, row, turns, answers, swapped>>

\* Cache miss on a settled row: `admit_message` returns None.
AuthorityDropsSettledRow ==
    /\ Delivery /\ ~seen[live] /\ row = "terminal"
    /\ seen' = [seen EXCEPT ![live] = TRUE]
    /\ deliveries' = deliveries + 1
    /\ UNCHANGED <<live, row, waiters, turns, answers, swapped>>

\* Cache miss on a row lost mid-run: the pause notice, never a rerun.
AuthorityPausesUnknownRow ==
    /\ Delivery /\ ~seen[live] /\ row = "unknown"
    /\ seen' = [seen EXCEPT ![live] = TRUE]
    /\ deliveries' = deliveries + 1
    /\ UNCHANGED <<live, row, waiters, turns, answers, swapped>>

DrainStartsTurn ==
    /\ row = "queued"
    /\ row' = "started"
    /\ turns' = turns + 1
    /\ UNCHANGED <<live, seen, deliveries, waiters, answers, swapped>>

\* Every waiter's handler sends the reply it was handed; with no waiter the drain sends it.
TurnFinishes ==
    /\ row = "started"
    /\ row' = "terminal"
    /\ answers' = answers + (IF waiters = 0 THEN 1 ELSE waiters)
    /\ waiters' = 0
    /\ UNCHANGED <<live, seen, deliveries, turns, swapped>>

\* `_reconnect_failed_platform`: a NEW adapter, `carry_inbound_dedup(predecessor, adapter)`,
\* then `_install_reconnected_adapter`. Waiters are runner tasks and survive the swap.
ReconnectReplacesAdapter ==
    /\ ~swapped /\ live = "A1"
    /\ live' = "A2"
    /\ seen' = [seen EXCEPT !["A2"] = IF CarryCopiesCache THEN seen["A1"] ELSE FALSE]
    /\ swapped' = TRUE
    /\ UNCHANGED <<deliveries, row, waiters, turns, answers>>

\* A new process on the same HERMES_HOME: memory is gone; boot recovery turns a started
\* row of the old epoch into unknown and keeps a queued row queued.
ProcessRestarts ==
    /\ ~swapped
    /\ live' = "A2"
    /\ seen' = [a \in Adapters |-> FALSE]
    /\ waiters' = 0
    /\ row' = IF row = "started" THEN "unknown" ELSE row
    /\ swapped' = TRUE
    /\ UNCHANGED <<deliveries, turns, answers>>

Quiet ==
    /\ deliveries = 2 /\ row \notin {"queued", "started"}
    /\ UNCHANGED vars

Next ==
    \/ AdapterDropsDuplicate
    \/ AuthorityAdmitsNewRow
    \/ AuthorityJoinsLiveRow
    \/ AuthorityDropsSettledRow
    \/ AuthorityPausesUnknownRow
    \/ DrainStartsTurn
    \/ TurnFinishes
    \/ ReconnectReplacesAdapter
    \/ ProcessRestarts
    \/ Quiet

Spec == Init /\ [][Next]_vars
=============================================================================
