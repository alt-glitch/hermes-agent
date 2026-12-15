---------------------------- MODULE DelegationChild ----------------------------
(***************************************************************************)
(* One background delegation (`delegate_task`, hermes.agent.delegation.    *)
(* calls.Delegations) with its children, from dispatch to the parent       *)
(* reading the result, across a person's stops, the conversation closing,  *)
(* the owning process dying and the next one recovering.                   *)
(*                                                                         *)
(* A child (hermes.core.delegation.Child) is Queued until its thread       *)
(* starts, Running, then exactly one of Succeeded, Failed, Interrupted     *)
(* (by a person, its parent, or the conversation closing). `cstate` is the *)
(* published tree (`Tree`, a finished child stays as it ended); `cancel`   *)
(* the child's Cancel (the first stop names who stopped it, `cby`);        *)
(* `registered` whether `Delegations.live` holds it (what a person's stop  *)
(* through a surface, `Delegations.control`, can reach).                   *)
(* The unit's ledger row (hermes.store.delegations) goes running ->        *)
(* recorded (the worker, compare-and-set) or unknown (`recover`, when its  *)
(* owner died first) -> delivered (a host claims it between turns,         *)
(* compare-and-set).                                                       *)
(*                                                                         *)
(* OldLostStop: main before 92ede4c93e, a stop landing before the child    *)
(* registered was accepted, found nothing to stop, and the child ran.      *)
(* NoClaimCas (model only): delivery without the ledger's compare-and-set. *)
(* NoRecover (model only): a dead owner's unit is never settled.           *)
(***************************************************************************)
EXTENDS Naturals

CONSTANTS Children, MaxCrashes, OldLostStop, NoClaimCas, NoRecover

Ends == {"succeeded", "failed", "interrupted"}
VARIABLES cstate, cby, cancel, registered, unit, delivered, owner, crashes, stoppedQueued, ends
vars == <<cstate, cby, cancel, registered, unit, delivered, owner, crashes, stoppedQueued, ends>>

TypeOK ==
  /\ cstate \in [Children -> {"none", "queued", "running"} \cup Ends]
  /\ cby \in [Children -> {"-", "user", "parent", "close"}]
  /\ cancel \in [Children -> BOOLEAN] /\ registered \in [Children -> BOOLEAN]
  /\ unit \in {"none", "running", "recorded", "unknown"}
  /\ delivered \in 0..2
  /\ owner \in {"up", "down", "next"}
  /\ stoppedQueued \subseteq Children
  /\ ends \in [Children -> 0..2]

Init ==
  /\ cstate = [c \in Children |-> "none"] /\ cby = [c \in Children |-> "-"]
  /\ cancel = [c \in Children |-> FALSE] /\ registered = [c \in Children |-> FALSE]
  /\ unit = "none" /\ delivered = 0 /\ owner = "up" /\ crashes = 0
  /\ stoppedQueued = {} /\ ends = [c \in Children |-> 0]

Live == owner = "up"   \* the process that dispatched the unit runs its children

\* `spawn`: the children are built and the tree published (Queued); the ledger row is written (`_start`).
Spawn ==
  /\ Live /\ unit = "none"
  /\ cstate' = [c \in Children |-> "queued"] /\ unit' = "running"
  /\ UNCHANGED <<cby, cancel, registered, delivered, owner, crashes, stoppedQueued, ends>>

\* `_start`, under the registry lock: the worker thread starts and the children join `live`.
Register ==
  /\ Live /\ unit = "running" /\ \E c \in Children : ~registered[c]
  /\ registered' = [c \in Children |-> TRUE]
  /\ UNCHANGED <<cstate, cby, cancel, unit, delivered, owner, crashes, stoppedQueued, ends>>

Stop1(c, by) ==   \* `Child.stop`: once; who stopped it stays the first
  /\ cancel' = [cancel EXCEPT ![c] = TRUE]
  /\ cby' = IF cancel[c] THEN cby ELSE [cby EXCEPT ![c] = by]

\* A person's stop through a surface (`Delegations.control`): it reaches a registered child not finished yet.
PersonStop(c) ==
  /\ Live /\ cstate[c] \in {"queued", "running"}
  /\ IF registered[c]
     THEN /\ Stop1(c, "user")
          /\ stoppedQueued' = IF cstate[c] = "queued" THEN stoppedQueued \cup {c} ELSE stoppedQueued
     ELSE IF OldLostStop
     THEN \* main before 92ede4c93e: accepted, nothing registered to stop
          /\ stoppedQueued' = stoppedQueued \cup {c} /\ UNCHANGED <<cancel, cby>>
     ELSE UNCHANGED <<cancel, cby, stoppedQueued>>   \* refused: the surface says it was not stopped
  /\ UNCHANGED <<cstate, registered, unit, delivered, owner, crashes, ends>>

\* The conversation closes (`Delegations.close`): every child of the unit is stopped by the close.
Close ==
  /\ Live /\ unit = "running"
  /\ cancel' = [c \in Children |-> IF registered[c] THEN TRUE ELSE cancel[c]]
  /\ cby' = [c \in Children |-> IF registered[c] /\ ~cancel[c] THEN "close" ELSE cby[c]]
  /\ stoppedQueued' = stoppedQueued \cup {c \in Children : registered[c] /\ cstate[c] = "queued"}
  /\ UNCHANGED <<cstate, registered, unit, delivered, owner, crashes, ends>>

Finish(c, e) == /\ cstate' = [cstate EXCEPT ![c] = e] /\ ends' = [ends EXCEPT ![c] = @ + 1]

\* The pool starts the child (`_entry_of`: `tree.started`); a child stopped before it started ends interrupted
\* without asking the model (its turn sees the Cancel first).
Start(c) ==
  /\ Live /\ registered[c] /\ cstate[c] = "queued"
  /\ IF cancel[c] THEN Finish(c, "interrupted") ELSE /\ cstate' = [cstate EXCEPT ![c] = "running"] /\ UNCHANGED ends
  /\ UNCHANGED <<cby, cancel, registered, unit, delivered, owner, crashes, stoppedQueued>>

\* The child's turn ends: interrupted when stopped, else it answered or failed.
End(c, e) ==
  /\ Live /\ cstate[c] = "running"
  /\ IF cancel[c] THEN Finish(c, "interrupted") ELSE /\ e # "interrupted" /\ Finish(c, e)
  /\ UNCHANGED <<cby, cancel, registered, unit, delivered, owner, crashes, stoppedQueued>>

\* `_run_unit`: every child finished, the result is recorded (`ledger.complete`, only over a running row).
Record ==
  /\ Live /\ unit = "running" /\ \A c \in Children : cstate[c] \in Ends
  /\ unit' = "recorded"
  /\ UNCHANGED <<cstate, cby, cancel, registered, delivered, owner, crashes, stoppedQueued, ends>>

\* The owning process dies: its children (threads) die with it; the ledger stays.
Crash ==
  /\ owner = "up" /\ crashes < MaxCrashes
  /\ owner' = "down" /\ crashes' = crashes + 1
  /\ UNCHANGED <<cstate, cby, cancel, registered, unit, delivered, stoppedQueued, ends>>

\* The next process opens the conversation.
Boot == /\ owner = "down" /\ owner' = "next"
        /\ UNCHANGED <<cstate, cby, cancel, registered, unit, delivered, crashes, stoppedQueued, ends>>

\* `Delegations.recover`: a running row whose owner is dead is recorded `unknown` (with what finished children left).
Recover ==
  /\ owner = "next" /\ unit = "running" /\ ~NoRecover
  /\ unit' = "unknown"
  /\ UNCHANGED <<cstate, cby, cancel, registered, delivered, owner, crashes, stoppedQueued, ends>>

\* Between turns a host claims the result and the parent reads it once (`ledger.offer`, `Session.deliver`).
Deliver ==
  /\ owner \in {"up", "next"} /\ unit \in {"recorded", "unknown"}
  /\ IF NoClaimCas THEN delivered < 2 ELSE delivered = 0
  /\ delivered' = delivered + 1
  /\ UNCHANGED <<cstate, cby, cancel, registered, unit, owner, crashes, stoppedQueued, ends>>

Next ==
  \/ Spawn \/ Register \/ Close \/ Record \/ Crash \/ Boot \/ Recover \/ Deliver
  \/ \E c \in Children : PersonStop(c) \/ Start(c) \/ \E e \in Ends : End(c, e)

Fairness == WF_vars(Register) /\ WF_vars(Record) /\ WF_vars(Boot) /\ WF_vars(Recover) /\ WF_vars(Deliver)
            /\ \A c \in Children : WF_vars(Start(c)) /\ WF_vars(\E e \in Ends : End(c, e))
Spec == Init /\ [][Next]_vars /\ Fairness

(***************************************************************************)
(* Properties                                                              *)
(***************************************************************************)
\* A child ends once: a finished child stays as it ended.
EndsOnce == \A c \in Children : ends[c] <= 1

\* An interrupted child says who stopped it.
InterruptedSaysWho == \A c \in Children : cstate[c] = "interrupted" => cby[c] # "-"

\* A child a person (or the close) stopped before it started never starts working.
StoppedBeforeStartNeverRuns == \A c \in Children : c \in stoppedQueued => cstate[c] \in {"queued", "interrupted"}

\* The parent reads the result at most once, and only a settled one.
DeliveredOnce == delivered <= 1 /\ (delivered > 0 => unit \in {"recorded", "unknown"})

\* Every dispatched unit's result reaches the parent (whatever happens to the process that ran it).
EveryResultDelivered == (unit # "none") ~> (delivered >= 1)
=============================================================================
