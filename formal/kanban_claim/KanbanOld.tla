------------------------------- MODULE KanbanOld -------------------------------
(***************************************************************************)
(* One kanban card C with one possible parent P, as the ORIGINAL code      *)
(* (baseline 770108ef16, hermes_cli/kanban_db*.py) moves it.               *)
(*                                                                         *)
(* Three writers decide C's next status, each with its own rule:           *)
(*  - claim_task re-checks parents and demotes ready -> todo;              *)
(*  - run-ending paths (reclaim_task, release_stale_claims, the crash /    *)
(*    timeout path) land on _retry_status_for_run = "ready", parents       *)
(*    ignored;                                                             *)
(*  - recompute_ready promotes todo/blocked when parents are done, and     *)
(*    skips a blocked card only when failures >= ITS failure_limit         *)
(*    argument: the dispatcher passes the configured Limit, every other    *)
(*    caller (complete_task, unblock, link, the kanban tool) the default.  *)
(***************************************************************************)
EXTENDS Naturals

CONSTANTS
    Limit,          \* kanban dispatch failure_limit from config
    Default,        \* DEFAULT_FAILURE_LIMIT (kanban_db_dispatch.py:38) = 2
    MaxFailures     \* bound on consecutive_failures for TLC

VARIABLES
    status,     \* C: "todo" | "ready" | "running" | "blocked" | "done"
    linked,     \* task_links has P -> C
    pdone,      \* P is done
    failures,   \* C.consecutive_failures
    openRuns,   \* task_runs rows for C with status 'running'
    tripped     \* history: the breaker blocked C and no operator acted since

vars == <<status, linked, pdone, failures, openRuns, tripped>>

ParentsDone == ~linked \/ pdone

TypeOK ==
    /\ status \in {"todo", "ready", "running", "blocked", "done"}
    /\ linked \in BOOLEAN /\ pdone \in BOOLEAN
    /\ failures \in 0..MaxFailures
    /\ openRuns \in 0..2
    /\ tripped \in BOOLEAN

Init ==
    /\ status = "ready" /\ linked = FALSE /\ pdone = FALSE
    /\ failures = 0 /\ openRuns = 0 /\ tripped = FALSE

(* recompute_ready(conn, failure_limit=lim) (kanban_db.py:2000), as it treats C. *)
Recompute(lim) ==
    IF status \in {"todo", "blocked"} /\ ParentsDone
       /\ ~(status = "blocked" /\ failures >= lim)
    THEN "ready" ELSE status

(* claim_task (kanban_db.py:2138): parents re-checked in the txn, then the
   _claim_and_open_run CAS ready -> running with claim_lock IS NULL (2091). *)
DispatcherClaims ==
    /\ status = "ready"
    /\ IF ParentsDone
       THEN status' = "running" /\ openRuns' = openRuns + 1
       ELSE status' = "todo" /\ UNCHANGED openRuns
    /\ UNCHANGED <<linked, pdone, failures, tripped>>

(* link_tasks(P, C, expected_child_run_id=run) (kanban_db.py:1498): the owning
   worker may link its own running card to an open parent. *)
WorkerLinksOpenParent ==
    /\ status = "running" /\ ~linked /\ ~pdone
    /\ linked' = TRUE
    /\ UNCHANGED <<status, pdone, failures, openRuns, tripped>>

(* The run crashes or times out: the dispatcher closes the run, restores
   _retry_status_for_run (2203) and calls _record_task_failure with the
   configured Limit (kanban_db_dispatch.py:1341), which trips at failures >= Limit. *)
WorkerFails ==
    /\ status = "running" /\ failures < MaxFailures
    /\ failures' = failures + 1
    /\ openRuns' = openRuns - 1
    /\ IF failures + 1 >= Limit
       THEN status' = "blocked" /\ tripped' = TRUE
       ELSE status' = "ready" /\ UNCHANGED tripped
    /\ UNCHANGED <<linked, pdone>>

(* complete_task(C) (2607): done, run closed, then recompute_ready(conn) (2706). *)
WorkerCompletes ==
    /\ status = "running"
    /\ status' = "done" /\ openRuns' = openRuns - 1
    /\ UNCHANGED <<linked, pdone, failures, tripped>>

(* reclaim_task (2442) / release_stale_claims (2284): end the run, land on
   _retry_status_for_run = "ready" whatever the parents; an operator reclaim
   also clears the failure counter (_clear_failure_counter). *)
OperatorReclaims ==
    /\ status = "running"
    /\ status' = "ready" /\ openRuns' = openRuns - 1 /\ failures' = 0
    /\ UNCHANGED <<linked, pdone, tripped>>

(* complete_task on ANOTHER card: its recompute_ready(conn) uses the default. *)
OtherCardCompletes ==
    /\ status' = Recompute(Default)
    /\ UNCHANGED <<linked, pdone, failures, openRuns, tripped>>

(* The dispatcher tick: recompute_ready(conn, failure_limit=Limit) (dispatch 2032). *)
DispatcherRecomputes ==
    /\ status' = Recompute(Limit)
    /\ UNCHANGED <<linked, pdone, failures, openRuns, tripped>>

(* P completes; complete_task(P) then runs recompute_ready(conn) with the default. *)
ParentCompletes ==
    /\ linked /\ ~pdone
    /\ pdone' = TRUE
    /\ status' = IF status \in {"todo", "blocked"} /\ ~(status = "blocked" /\ failures >= Default)
                 THEN "ready" ELSE status
    /\ UNCHANGED <<linked, failures, openRuns, tripped>>

(* unblock_task (3524): the operator's action; lands by _landing_status_after_parents. *)
OperatorUnblocks ==
    /\ status = "blocked"
    /\ status' = IF ParentsDone THEN "ready" ELSE "todo"
    /\ failures' = 0 /\ tripped' = FALSE
    /\ UNCHANGED <<linked, pdone, openRuns>>

Next ==
    \/ DispatcherClaims \/ WorkerLinksOpenParent \/ WorkerFails \/ WorkerCompletes
    \/ OperatorReclaims \/ OtherCardCompletes \/ DispatcherRecomputes
    \/ ParentCompletes \/ OperatorUnblocks

Spec == Init /\ [][Next]_vars

(* KB-2: a breaker-blocked card stays blocked until an operator acts. *)
BreakerHoldsUntilOperator == tripped => status = "blocked"

(* KB-1: a card is never ready while a parent is not done. *)
ReadyOnlyWhenParentsDone == status = "ready" => ParentsDone

(* KB-4 / C17 at the row level: at most one open run per card. *)
AtMostOneOpenRun == openRuns <= 1 /\ (openRuns = 1 <=> status = "running")
=============================================================================
