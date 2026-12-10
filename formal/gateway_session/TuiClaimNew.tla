----------------------------- MODULE TuiClaimNew -----------------------------
(***************************************************************************)
(* The NEW design: one busy owner token per session, held by the gateway  *)
(* session authority (tui_gateway is only its RPC transport).             *)
(*  - acquire(kind) is a compare-and-set none -> me; a writer that loses  *)
(*    the CAS takes the busy path (queue), it never overwrites.           *)
(*  - release() is a no-op unless the caller holds the current token.     *)
(*  - Stop targets the token: it marks the holder cancelled and           *)
(*    interrupts its body; it never clears the token itself.              *)
(*  - A holder checks its token (current, not cancelled) when its body    *)
(*    would start, under the same lock; a cancelled holder releases.      *)
(* Same writers, Stop, constants and invariant as TuiClaimOld.            *)
(***************************************************************************)
EXTENDS Naturals, FiniteSets

CONSTANTS WithStop, SubmitWindow

ASSUME WithStop \in BOOLEAN /\ SubmitWindow \in BOOLEAN

VARIABLES
    claim,     \* the session's busy owner token: "none" | "K" | "S"
    cancelled, \* holders a Stop targeted
    k,         \* kickoff: "idle" | "claimed" | "body" | "done"
    s,         \* prompt.submit: "idle" | "checked" | "body" | "done"
    live,      \* turn bodies running on the session's agent
    stops

vars == <<claim, cancelled, k, s, live, stops>>

TypeOK ==
    /\ claim \in {"none", "K", "S"} /\ cancelled \subseteq {"K", "S"}
    /\ k \in {"idle", "claimed", "body", "done"}
    /\ s \in {"idle", "checked", "body", "done"}
    /\ live \subseteq {"K", "S"} /\ stops \in 0..1

Init ==
    /\ claim = "none" /\ cancelled = {} /\ k = "idle" /\ s = "idle" /\ live = {} /\ stops = 0

Running == claim # "none"

KickoffClaims ==
    /\ k = "idle" /\ claim = "none"
    /\ claim' = "K" /\ k' = "claimed"
    /\ UNCHANGED <<cancelled, s, live, stops>>

KickoffRunsBody ==
    /\ k = "claimed" /\ claim = "K" /\ "K" \notin cancelled
    /\ k' = "body" /\ live' = live \cup {"K"}
    /\ UNCHANGED <<claim, cancelled, s, stops>>

KickoffAbandons ==
    /\ k = "claimed" /\ "K" \in cancelled
    /\ k' = "done" /\ claim' = IF claim = "K" THEN "none" ELSE claim
    /\ UNCHANGED <<cancelled, s, live, stops>>

SubmitChecks ==
    /\ s = "idle" /\ claim = "none"
    /\ IF SubmitWindow
         THEN /\ s' = "checked" /\ UNCHANGED <<claim, live>>
         ELSE /\ s' = "body" /\ claim' = "S" /\ live' = live \cup {"S"}
    /\ UNCHANGED <<cancelled, k, stops>>

(* The CAS: it loses if anyone claimed since the read; the submit then retries / queues. *)
SubmitClaims ==
    /\ s = "checked"
    /\ IF claim = "none"
         THEN /\ s' = "body" /\ claim' = "S" /\ live' = live \cup {"S"}
         ELSE /\ s' = "idle" /\ UNCHANGED <<claim, live>>
    /\ UNCHANGED <<cancelled, k, stops>>

StopArrives ==
    /\ WithStop /\ stops = 0
    /\ stops' = 1
    /\ cancelled' = IF claim = "none" THEN cancelled ELSE cancelled \cup {claim}
    /\ UNCHANGED <<claim, k, s, live>>

TurnBodyEnds(w) ==
    /\ w \in live
    /\ live' = live \ {w}
    /\ claim' = IF claim = w THEN "none" ELSE claim
    /\ k' = IF w = "K" THEN "done" ELSE k
    /\ s' = IF w = "S" THEN "done" ELSE s
    /\ UNCHANGED <<cancelled, stops>>

Done ==
    /\ live = {} /\ k \in {"idle", "done"} /\ s \in {"idle", "done"}
    /\ UNCHANGED vars

Next ==
    \/ KickoffClaims \/ KickoffRunsBody \/ KickoffAbandons \/ SubmitChecks \/ SubmitClaims
    \/ StopArrives \/ \E w \in {"K", "S"} : TurnBodyEnds(w)
    \/ Done

Spec == Init /\ [][Next]_vars

-----------------------------------------------------------------------------
OneBusyOwner == Cardinality(live) <= 1 /\ (live # {} => Running)
=============================================================================
