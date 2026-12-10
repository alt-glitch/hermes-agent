----------------------------- MODULE PoolStatusOld -----------------------------
(***************************************************************************)
(* The OLD design (baseline 770108ef16) of credential-pool status across   *)
(* processes: one pool entry e1 in auth.json, two processes each holding a *)
(* full in-memory copy of the pool (CredentialPool, loaded by load_pool).  *)
(*                                                                         *)
(* Every status change edits the in-memory entry, then _persist runs under *)
(* the auth-store flock: _store_synced brings the copy in line with the    *)
(* store (_adopt_store_rows -> _reconciled -> _merge_disk_cooldown_state), *)
(* then write_credential_pool writes the whole snapshot back, merging each *)
(* row with the disk by per-field recency (_merge_pool_row_generation).    *)
(* One process action = one _persist, atomic under the flock.              *)
(*                                                                         *)
(* A row is [present, status, at, cleared]: at = last_status_at,           *)
(* cleared = status_cleared_at, both on a logical clock (0 = None). The    *)
(* exhaustion cooldown (a 402: one hour or more) is still binding for the  *)
(* whole run; no model cooldowns, no token change (no re-auth).            *)
(***************************************************************************)
EXTENDS Naturals

CONSTANTS Proc, MaxTime

Times == 0..MaxTime
Statuses == {"ok", "exhausted"}
Rows == [present : BOOLEAN, status : Statuses, at : Times, cleared : Times]
NoRow == [present |-> FALSE, status |-> "ok", at |-> 0, cleared |-> 0]

VARIABLES
  store,    \* the auth.json row for e1
  mem,      \* mem[p]: process p's in-memory entry (present = p's pool holds it)
  seen,     \* seen[p]: _store_seen, the store row p last read or wrote
  clock,    \* time.time(), as a counter
  last,     \* ghost: status set by the last acknowledged mark or reset
  removed   \* ghost: a remove was acknowledged

vars == <<store, mem, seen, clock, last, removed>>

TypeOK ==
  /\ store \in Rows
  /\ mem \in [Proc -> Rows] /\ seen \in [Proc -> Rows]
  /\ clock \in Times
  /\ last \in Statuses /\ removed \in BOOLEAN

Init ==
  /\ store = [present |-> TRUE, status |-> "ok", at |-> 0, cleared |-> 0]
  /\ mem = [p \in Proc |-> store] /\ seen = [p \in Proc |-> store]
  /\ clock = 0 /\ last = "ok" /\ removed = FALSE

Health(r) == <<r.present, r.status, r.at, r.cleared>>

WithDiskStatus(e, d) == [e EXCEPT !.status = d.status, !.at = d.at, !.cleared = d.cleared]

(* hermes_cli/auth.py:_merge_disk_cooldown_state (one row, cooldown binding). *)
MergeDisk(e, d) ==
  IF ~d.present THEN e
  ELSE LET e1 == IF d.cleared > e.cleared THEN [e EXCEPT !.cleared = d.cleared] ELSE e
       IN IF e1.status = "exhausted" /\ d.cleared > e1.at THEN WithDiskStatus(e1, d)
          ELSE IF d.status # "exhausted" THEN e1
          ELSE IF d.at <= e1.at THEN e1
          ELSE WithDiskStatus(e1, d)

(* agent/credential_pool_selection.py:_reconciled, when the store's health  *)
(* differs from what this pool last saw.                                    *)
Reconciled(e, d) ==
  LET m == MergeDisk(e, d)
      e2 == IF <<m.status, m.at>> # <<e.status, e.at>> THEN WithDiskStatus(e, m) ELSE e
  IN IF d.cleared > e.cleared THEN [e2 EXCEPT !.cleared = d.cleared] ELSE e2

(* _store_synced -> _adopt_store_rows: a row seen and now gone leaves memory. *)
Synced(p, e) ==
  IF store.present
    THEN IF e.present /\ Health(store) # Health(seen[p]) THEN Reconciled(e, store) ELSE e
    ELSE IF e.present /\ seen[p].present THEN NoRow ELSE e

(* write_credential_pool: _merge_pool_row_generation per row (same token    *)
(* pair, so a status-cleared row skips the merge); disk rows missing from   *)
(* the snapshot and not removed are merged back.                            *)
Written(e, isRemove, statusCleared) ==
  IF e.present THEN (IF statusCleared THEN e ELSE MergeDisk(e, store))
  ELSE IF store.present /\ ~isRemove THEN store
  ELSE NoRow

(* _persist(removed_ids, status_cleared_ids) from process p with entry e. *)
Persist(p, e, isRemove, statusCleared) ==
  LET s == Synced(p, e)
      w == Written(s, isRemove, statusCleared)
  IN /\ store' = w
     /\ mem' = [mem EXCEPT ![p] = s]
     /\ seen' = [seen EXCEPT ![p] = w]

(* mark_exhausted_and_rotate(status_code=402) -> _mark_failed_entry ->      *)
(* _mark_exhausted -> _adopt -> _persist().                                 *)
MarksExhausted(p) ==
  /\ mem[p].present /\ clock < MaxTime
  /\ clock' = clock + 1
  /\ Persist(p, [mem[p] EXCEPT !.status = "exhausted", !.at = clock + 1], FALSE, FALSE)
  /\ last' = "exhausted"
  /\ UNCHANGED removed

(* credential_pool_admin.py:reset_status -> _cleared_status_copy ->         *)
(* _persist(status_cleared_ids=[e1]); returns the cleared copy.             *)
ResetsStatus(p) ==
  /\ mem[p].present /\ clock < MaxTime
  /\ clock' = clock + 1
  /\ Persist(p, [mem[p] EXCEPT !.status = "ok", !.at = 0, !.cleared = clock + 1], FALSE, TRUE)
  /\ last' = "ok"
  /\ UNCHANGED removed

(* credential_pool_admin.py:remove_index -> _persist(removed_ids=[e1]). *)
Removes(p) ==
  /\ mem[p].present
  /\ Persist(p, NoRow, TRUE, FALSE)
  /\ removed' = TRUE
  /\ UNCHANGED <<clock, last>>

(* load_pool: a fresh copy of the store. *)
Reloads(p) ==
  /\ mem[p] # store
  /\ mem' = [mem EXCEPT ![p] = store]
  /\ seen' = [seen EXCEPT ![p] = store]
  /\ UNCHANGED <<store, clock, last, removed>>

Idle ==
  /\ \A p \in Proc : ~mem[p].present \/ clock = MaxTime
  /\ UNCHANGED vars

Next ==
  \/ \E p \in Proc : MarksExhausted(p) \/ ResetsStatus(p) \/ Removes(p) \/ Reloads(p)
  \/ Idle

Spec == Init /\ [][Next]_vars

(***************************************************************************)
(* POOL-STATE-MERGE                                                        *)
(***************************************************************************)
\* The last acknowledged status change wins in auth.json; a remove is final.
LastActionWins ==
  /\ removed => ~store.present
  /\ ~removed => (store.present /\ store.status = last)
=============================================================================
