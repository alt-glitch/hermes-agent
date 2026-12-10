--------------------------- MODULE OutboundWriteNew ---------------------------
(***************************************************************************)
(* The same two-delta streamed answer on the rewrite's egress design. Each *)
(* outbound write carries an idempotency key and ends in exactly one of    *)
(* {acked, refused, unknown}. What the consumer knows the chat shows       *)
(* (`known`) moves only on an ack or a read-back, never on a guess. An     *)
(* unknown write is resolved by reading back the platform's state for its  *)
(* key (the message's content, or whether a message with that key exists)  *)
(* before the next write is chosen. A refused edit is a definite "not      *)
(* applied", so the tail computed from `known` is exact. A keyed send      *)
(* never creates a second message for its key.                             *)
(* Every write can fail here, the first send and the tail included.        *)
(***************************************************************************)
EXTENDS Naturals

CONSTANTS MaxFaults  \* writes or read-backs that do not get a definite answer

N == 2

VARIABLES
    m1,     \* deltas 1..m1 shown in the preview message (0 = not sent)
    tail,   \* first delta shown by the tail message (0 = no tail message)
    known,  \* deltas the consumer knows the preview shows (acks and read-backs only)
    pc,     \* consumer phase
    faults

vars == <<m1, tail, known, pc, faults>>

Phases == {"streaming", "resolvingPreview", "previewed", "resolvingEdit",
           "fallback", "resolvingTail", "delivered"}

TypeOK ==
    /\ m1 \in 0..N
    /\ tail \in 0..N
    /\ known \in 0..N
    /\ pc \in Phases
    /\ faults \in 0..MaxFaults

Shown(i) == (IF i <= m1 THEN 1 ELSE 0) + (IF tail # 0 /\ i >= tail THEN 1 ELSE 0)

\* Once the turn counts its answer delivered, the chat shows every part of it exactly once.
FinalShownExactlyOnce == pc = "delivered" => \A i \in 1..N : Shown(i) = 1

Init ==
    /\ m1 = 0 /\ tail = 0 /\ known = 0
    /\ pc = "streaming"
    /\ faults = 0

Fault == faults < MaxFaults /\ faults' = faults + 1

\* send(key=k1, delta 1): a keyed send creates the preview only if k1 has no message yet.
PreviewSendAcked ==
    /\ pc = "streaming"
    /\ m1' = IF m1 = 0 THEN 1 ELSE m1
    /\ known' = 1
    /\ pc' = "previewed"
    /\ UNCHANGED <<tail, faults>>

PreviewSendRefused ==
    /\ pc = "streaming" /\ Fault
    /\ UNCHANGED <<m1, tail, known, pc>>

PreviewSendUnknownLanded ==
    /\ pc = "streaming" /\ Fault
    /\ m1' = IF m1 = 0 THEN 1 ELSE m1
    /\ pc' = "resolvingPreview"
    /\ UNCHANGED <<tail, known>>

PreviewSendUnknownLost ==
    /\ pc = "streaming" /\ Fault
    /\ pc' = "resolvingPreview"
    /\ UNCHANGED <<m1, tail, known>>

\* Read back key k1: the preview exists (continue) or it does not (send again, same key).
ReadBackPreview ==
    /\ pc = "resolvingPreview"
    /\ known' = m1
    /\ pc' = IF m1 > 0 THEN "previewed" ELSE "streaming"
    /\ UNCHANGED <<m1, tail, faults>>

\* edit(preview, whole answer): idempotent by target and content.
FinalEditAcked ==
    /\ pc = "previewed"
    /\ m1' = N /\ known' = N
    /\ pc' = "delivered"
    /\ UNCHANGED <<tail, faults>>

\* A definite refusal (message not editable): nothing changed, so `known` is still the truth.
FinalEditRefused ==
    /\ pc = "previewed" /\ Fault
    /\ pc' = "fallback"
    /\ UNCHANGED <<m1, tail, known>>

FinalEditUnknownLanded ==
    /\ pc = "previewed" /\ Fault
    /\ m1' = N
    /\ pc' = "resolvingEdit"
    /\ UNCHANGED <<tail, known>>

FinalEditUnknownLost ==
    /\ pc = "previewed" /\ Fault
    /\ pc' = "resolvingEdit"
    /\ UNCHANGED <<m1, tail, known>>

\* Read back the preview's content: whole answer (done) or not (issue the same edit again).
ReadBackEdit ==
    /\ pc = "resolvingEdit"
    /\ known' = m1
    /\ pc' = IF m1 = N THEN "delivered" ELSE "previewed"
    /\ UNCHANGED <<m1, tail, faults>>

\* send(key=k2, deltas after `known`): never more than one tail message for k2.
TailSendAcked ==
    /\ pc = "fallback"
    /\ tail' = IF tail = 0 THEN known + 1 ELSE tail
    /\ pc' = "delivered"
    /\ UNCHANGED <<m1, known, faults>>

TailSendRefused ==
    /\ pc = "fallback" /\ Fault
    /\ UNCHANGED <<m1, tail, known, pc>>

TailSendUnknownLanded ==
    /\ pc = "fallback" /\ Fault
    /\ tail' = IF tail = 0 THEN known + 1 ELSE tail
    /\ pc' = "resolvingTail"
    /\ UNCHANGED <<m1, known>>

TailSendUnknownLost ==
    /\ pc = "fallback" /\ Fault
    /\ pc' = "resolvingTail"
    /\ UNCHANGED <<m1, tail, known>>

ReadBackTail ==
    /\ pc = "resolvingTail"
    /\ pc' = IF tail # 0 THEN "delivered" ELSE "fallback"
    /\ UNCHANGED <<m1, tail, known, faults>>

\* A read-back can time out too: the write stays unresolved and is read back again.
ReadBackTimesOut ==
    /\ pc \in {"resolvingPreview", "resolvingEdit", "resolvingTail"} /\ Fault
    /\ UNCHANGED <<m1, tail, known, pc>>

Delivered ==
    /\ pc = "delivered"
    /\ UNCHANGED vars

Next ==
    \/ PreviewSendAcked
    \/ PreviewSendRefused
    \/ PreviewSendUnknownLanded
    \/ PreviewSendUnknownLost
    \/ ReadBackPreview
    \/ FinalEditAcked
    \/ FinalEditRefused
    \/ FinalEditUnknownLanded
    \/ FinalEditUnknownLost
    \/ ReadBackEdit
    \/ TailSendAcked
    \/ TailSendRefused
    \/ TailSendUnknownLanded
    \/ TailSendUnknownLost
    \/ ReadBackTail
    \/ ReadBackTimesOut
    \/ Delivered

Spec == Init /\ [][Next]_vars
=============================================================================
