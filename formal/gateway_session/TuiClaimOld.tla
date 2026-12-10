----------------------------- MODULE TuiClaimOld -----------------------------
(***************************************************************************)
(* The tui_gateway busy claim of ONE session in the ORIGINAL code         *)
(* (baseline 770108ef16): session["running"], a plain bool with many      *)
(* writers. Two writers and one Stop:                                      *)
(*  - "K": crash auto-continue (session_auto_continue.py kickoff): claims *)
(*    running under history_lock, then blocks in                          *)
(*    _ensure_active_session_slot, then runs the turn body through        *)
(*    _run_prompt_submit -> _admit_prompt_turn, which checks neither      *)
(*    running nor _turn_cancel_requested. The kickoff worker is started   *)
(*    without session=; only the body's own thread (prompt-turn-{sid})    *)
(*    becomes session["_run_thread"].                                      *)
(*  - "S": prompt.submit (methods_prompt.py): reads running under         *)
(*    history_lock, releases it, then claims in a second lock section     *)
(*    (_lock_in_submit_turn) without re-reading running; its turn body    *)
(*    runs on session["_run_thread"].                                      *)
(*  - Stop (session_lifecycle._interrupt_session_turn): with no live run  *)
(*    thread and no manual compaction it clears running itself.           *)
(*  - A finished turn body clears running unconditionally                 *)
(*    (prompt_turn.py finally, 1272).                                      *)
(***************************************************************************)
EXTENDS Naturals, FiniteSets

CONSTANTS WithStop,      \* one Stop arrives
          SubmitWindow   \* TRUE: prompt.submit's check and claim are separate steps (as in the code)

ASSUME WithStop \in BOOLEAN /\ SubmitWindow \in BOOLEAN

VARIABLES
    running,   \* session["running"]
    cancel,    \* session["_turn_cancel_requested"]
    runThread, \* whose thread session["_run_thread"] last named: "none" | "K" | "S"
    k,         \* kickoff: "idle" | "claimed" | "body" | "done"
    s,         \* prompt.submit: "idle" | "checked" | "body" | "done"
    live,      \* turn bodies running on the session's agent
    stops

vars == <<running, cancel, runThread, k, s, live, stops>>

TypeOK ==
    /\ running \in BOOLEAN /\ cancel \in BOOLEAN /\ runThread \in {"none", "K", "S"}
    /\ k \in {"idle", "claimed", "body", "done"}
    /\ s \in {"idle", "checked", "body", "done"}
    /\ live \subseteq {"K", "S"} /\ stops \in 0..1

Init ==
    /\ running = FALSE /\ cancel = FALSE /\ runThread = "none"
    /\ k = "idle" /\ s = "idle" /\ live = {} /\ stops = 0

(* session_auto_continue.py:102-106: under history_lock, bail if running or a cancel is
   latched, else running = True. *)
KickoffClaims ==
    /\ k = "idle" /\ ~running /\ ~cancel
    /\ running' = TRUE /\ k' = "claimed"
    /\ UNCHANGED <<cancel, runThread, s, live, stops>>

(* :111 _ensure_active_session_slot returns; :130 _run_prompt_submit ->
   prompt_turn._admit_prompt_turn (145): no running / cancel check; the body starts on
   prompt-turn-{sid}, registered as session["_run_thread"] (prompt_turn.py:1324). *)
KickoffRunsBody ==
    /\ k = "claimed"
    /\ k' = "body" /\ live' = live \cup {"K"} /\ runThread' = "K"
    /\ UNCHANGED <<running, cancel, s, stops>>

(* methods_prompt.py:934-937: `with history_lock: if not running: break`. With no window the
   check and the claim below are one step. *)
SubmitChecks ==
    /\ s = "idle" /\ ~running
    /\ IF SubmitWindow
         THEN /\ s' = "checked" /\ UNCHANGED <<running, cancel, runThread, live>>
         ELSE /\ s' = "body" /\ running' = TRUE /\ cancel' = FALSE
              /\ runThread' = "S" /\ live' = live \cup {"S"}
    /\ UNCHANGED <<k, stops>>

(* _claim_submit_turn -> _lock_in_submit_turn (methods_prompt.py:831-834): running = True,
   _turn_cancel_requested = False, no re-read; then the run thread starts the body (:1006). *)
SubmitClaims ==
    /\ s = "checked"
    /\ s' = "body" /\ running' = TRUE /\ cancel' = FALSE
    /\ runThread' = "S" /\ live' = live \cup {"S"}
    /\ UNCHANGED <<k, stops>>

(* session_lifecycle._interrupt_session_turn (828): latch the cancel; a live body is
   hard-interrupted; with no live run thread and no compaction, clear running (875-878). *)
StopArrives ==
    /\ WithStop /\ stops = 0
    /\ stops' = 1 /\ cancel' = TRUE
    /\ running' = IF running /\ runThread \notin live THEN FALSE ELSE running
    /\ UNCHANGED <<runThread, k, s, live>>

(* prompt_turn.py finally (1270-1272): running = False whoever holds it; the thread dies. *)
TurnBodyEnds(w) ==
    /\ w \in live
    /\ live' = live \ {w}
    /\ running' = FALSE
    /\ k' = IF w = "K" THEN "done" ELSE k
    /\ s' = IF w = "S" THEN "done" ELSE s
    /\ UNCHANGED <<cancel, runThread, stops>>

Done ==
    /\ live = {} /\ k \in {"idle", "done"} /\ s \in {"idle", "done"}
    /\ UNCHANGED vars

Next ==
    \/ KickoffClaims \/ KickoffRunsBody \/ SubmitChecks \/ SubmitClaims \/ StopArrives
    \/ \E w \in {"K", "S"} : TurnBodyEnds(w)
    \/ Done

Spec == Init /\ [][Next]_vars

-----------------------------------------------------------------------------
(* T9: the busy claim has one owner: at most one turn body runs, and a running body is
   always covered by the claim (a finished turn never clears a newer turn's claim). *)
OneBusyOwner == Cardinality(live) <= 1 /\ (live # {} => running)
=============================================================================
