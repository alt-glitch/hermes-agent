--------------------------- MODULE OutboundWriteOld ---------------------------
(***************************************************************************)
(* One streamed answer on the baseline GatewayStreamConsumer (770108ef16). *)
(* The final answer is two deltas, 1..2. The preview message shows delta 1 *)
(* (its first send lands), then the turn ends and the consumer finalizes   *)
(* by editing the preview to the whole answer.                             *)
(*                                                                         *)
(* Old rule: `_last_sent_text` (here `believed`) moves only on an acked    *)
(* write. A failed final edit, whether refused or timed out after the      *)
(* request left, enters fallback mode with the believed text as the seen   *)
(* prefix, tries one cursor-strip edit back to that prefix, and at the end *)
(* sends the unseen tail (deltas after the prefix) as a new message.       *)
(* A chat message is described by the delta range it shows: the preview   *)
(* shows 1..m1, the tail message shows tail..N.                            *)
(***************************************************************************)
EXTENDS Naturals

CONSTANTS MaxFaults  \* writes that do not get an ack

N == 2

VARIABLES
    m1,        \* deltas 1..m1 shown in the preview message (0 = not sent)
    tail,      \* first delta shown by the tail message (0 = no tail message)
    believed,  \* deltas the consumer believes the preview shows (`_last_sent_text`)
    prefix,    \* the fallback's seen prefix (`_fallback_prefix`)
    pc,        \* consumer phase
    faults

vars == <<m1, tail, believed, prefix, pc, faults>>

TypeOK ==
    /\ m1 \in 0..N
    /\ tail \in 0..N
    /\ believed \in 0..N
    /\ prefix \in 0..N
    /\ pc \in {"streaming", "previewed", "stripping", "fallback", "delivered"}
    /\ faults \in 0..MaxFaults

Shown(i) == (IF i <= m1 THEN 1 ELSE 0) + (IF tail # 0 /\ i >= tail THEN 1 ELSE 0)

\* Once the turn counts its answer delivered, the chat shows every part of it exactly once.
FinalShownExactlyOnce == pc = "delivered" => \A i \in 1..N : Shown(i) = 1

Init ==
    /\ m1 = 0 /\ tail = 0 /\ believed = 0 /\ prefix = 0
    /\ pc = "streaming"
    /\ faults = 0

Fault == faults < MaxFaults /\ faults' = faults + 1

\* `_first_send`: adapter.send of delta 1 is acked; `_last_sent_text` = delta 1.
PreviewSendLands ==
    /\ pc = "streaming"
    /\ m1' = 1 /\ believed' = 1
    /\ pc' = "previewed"
    /\ UNCHANGED <<tail, prefix, faults>>

\* got_done -> `_edit_existing(finalize=True)`: the edit to the whole answer is acked.
FinalEditLands ==
    /\ pc = "previewed"
    /\ m1' = N /\ believed' = N
    /\ pc' = "delivered"
    /\ UNCHANGED <<tail, prefix, faults>>

\* The edit timed out after the request left and the platform applied it.
\* `_on_edit_failure` -> `_enter_fallback_mode(_visible_prefix())`: prefix = believed.
FinalEditTimesOutButLands ==
    /\ pc = "previewed" /\ Fault
    /\ m1' = N
    /\ prefix' = believed
    /\ pc' = "stripping"
    /\ UNCHANGED <<tail, believed>>

\* The edit was refused, or timed out before it reached the platform: same handling.
FinalEditDoesNotLand ==
    /\ pc = "previewed" /\ Fault
    /\ prefix' = believed
    /\ pc' = "stripping"
    /\ UNCHANGED <<m1, tail, believed>>

\* `_try_strip_cursor`: edit the preview back to the visible prefix (acked or not, it lands).
StripEditLands ==
    /\ pc = "stripping"
    /\ m1' = prefix
    /\ pc' = "fallback"
    /\ UNCHANGED <<tail, believed, prefix, faults>>

\* The strip edit is refused or lost: the preview keeps what it shows.
StripEditDoesNotLand ==
    /\ pc = "stripping" /\ Fault
    /\ pc' = "fallback"
    /\ UNCHANGED <<m1, tail, believed, prefix>>

\* `_finalize_edit_path` -> `_send_fallback_final`: `_continuation_text` is the answer after
\* the prefix, sent as a new message and acked; `_mark_final_delivered`.
TailSendLands ==
    /\ pc = "fallback"
    /\ tail' = IF prefix < N THEN prefix + 1 ELSE 0
    /\ pc' = "delivered"
    /\ UNCHANGED <<m1, believed, prefix, faults>>

Delivered ==
    /\ pc = "delivered"
    /\ UNCHANGED vars

Next ==
    \/ PreviewSendLands
    \/ FinalEditLands
    \/ FinalEditTimesOutButLands
    \/ FinalEditDoesNotLand
    \/ StripEditLands
    \/ StripEditDoesNotLand
    \/ TailSendLands
    \/ Delivered

Spec == Init /\ [][Next]_vars
=============================================================================
