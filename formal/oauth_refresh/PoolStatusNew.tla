----------------------------- MODULE PoolStatusNew -----------------------------
(***************************************************************************)
(* The NEW design of credential-pool status across processes.              *)
(*                                                                         *)
(* The pool store keeps one row per entry with a version. A status change  *)
(* is an operation, not a snapshot: under the store's FileLock the store   *)
(* re-reads the row, applies the operation to it (compare-and-set on the   *)
(* version it just read, so it always applies to the current row), bumps  *)
(* the version and atomic_writes the row. The process adopts the row the   *)
(* store returns. A process's in-memory view is a read cache used to pick  *)
(* a credential; it is never written back. A remove is final for the id.   *)
(***************************************************************************)
EXTENDS Naturals

CONSTANTS Proc, MaxVer

Vers == 0..MaxVer
Statuses == {"ok", "exhausted"}
Rows == [present : BOOLEAN, status : Statuses, ver : Vers]

VARIABLES
  store,    \* the store's row for e1
  view,     \* view[p]: process p's cached copy of the row (read only)
  last,     \* ghost: status set by the last acknowledged mark or reset
  removed   \* ghost: a remove was acknowledged

vars == <<store, view, last, removed>>

TypeOK ==
  /\ store \in Rows /\ view \in [Proc -> Rows]
  /\ last \in Statuses /\ removed \in BOOLEAN

Init ==
  /\ store = [present |-> TRUE, status |-> "ok", ver |-> 0]
  /\ view = [p \in Proc |-> store]
  /\ last = "ok" /\ removed = FALSE

(* Store.apply(e1, op): FileLock, re-read, CAS on the version, atomic_write. *)
Apply(p, newRow) ==
  /\ store' = newRow
  /\ view' = [view EXCEPT ![p] = newRow]

(* A 402 on e1: apply "exhausted" to the current row. *)
MarksExhausted(p) ==
  /\ view[p].present /\ store.ver < MaxVer
  /\ IF store.present
       THEN /\ Apply(p, [store EXCEPT !.status = "exhausted", !.ver = @ + 1])
            /\ last' = "exhausted"
       ELSE /\ view' = [view EXCEPT ![p] = store]   \* "no such credential"
            /\ UNCHANGED <<store, last>>
  /\ UNCHANGED removed

(* `hermes auth reset`: apply "ok" to the current row. *)
ResetsStatus(p) ==
  /\ view[p].present /\ store.ver < MaxVer
  /\ IF store.present
       THEN /\ Apply(p, [store EXCEPT !.status = "ok", !.ver = @ + 1])
            /\ last' = "ok"
       ELSE /\ view' = [view EXCEPT ![p] = store]
            /\ UNCHANGED <<store, last>>
  /\ UNCHANGED removed

(* `hermes auth remove`: the row leaves the store for good. *)
Removes(p) ==
  /\ view[p].present /\ store.present /\ store.ver < MaxVer
  /\ Apply(p, [store EXCEPT !.present = FALSE, !.ver = @ + 1])
  /\ removed' = TRUE
  /\ UNCHANGED last

(* A process refreshes its read cache. *)
Reloads(p) ==
  /\ view[p] # store
  /\ view' = [view EXCEPT ![p] = store]
  /\ UNCHANGED <<store, last, removed>>

Idle ==
  /\ \A p \in Proc : view[p] = store /\ (~store.present \/ store.ver = MaxVer)
  /\ UNCHANGED vars

Next ==
  \/ \E p \in Proc : MarksExhausted(p) \/ ResetsStatus(p) \/ Removes(p) \/ Reloads(p)
  \/ Idle

Spec == Init /\ [][Next]_vars

(***************************************************************************)
(* POOL-STATE-MERGE (same name and meaning as PoolStatusOld)               *)
(***************************************************************************)
LastActionWins ==
  /\ removed => ~store.present
  /\ ~removed => (store.present /\ store.status = last)
=============================================================================
