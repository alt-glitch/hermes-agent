--------------------------- MODULE GatewaySessionOld ---------------------------
(***************************************************************************)
(* One messaging chat (one session key) in the ORIGINAL gateway (baseline *)
(* 770108ef16), with the session authority the production start always   *)
(* builds (gateway/run_bootstrap.py:1037). Messages 1..N arrive in id     *)
(* order while a turn may be running; busy_input_mode is "steer".         *)
(*                                                                         *)
(* Where a follow-up goes depends on its kind and on whether the runner   *)
(* still holds the turn's agent (state.turn.agent, cleared only at        *)
(* _release_running_agent_state):                                          *)
(*  - text / command: the authority's durable FIFO (one row each);        *)
(*  - steer: agent.steer() buffers it ON THE AGENT and the busy path      *)
(*    answers "steered" (run_busy.py:_resolve_busy_steer_or_redirect).    *)
(* The agent drains its buffer at a tool boundary, and once more at turn  *)
(* end (turn_finalizer._settle_leftover_steer -> result.pending_steer).   *)
(* The runner reads result.pending_steer after the agent thread returned  *)
(* (run_turn._run_agent_drain_pending) and, if set, delivers the turn's   *)
(* final through the queued lane and recurses into a follow-up turn.      *)
(* Stop bumps the run generation (_interrupt_running_turn); a few send    *)
(* sites re-check it, the queued-lane first response does not.            *)
(***************************************************************************)
EXTENDS Naturals, Sequences

CONSTANTS N,         \* messages that arrive (ids 1..N, in arrival order)
          Scripts,   \* the kind sequences to explore: each a tuple over {"text", "command", "steer"}
          WithStop   \* one Stop may arrive while a turn is live

ASSUME N \in 1..3 /\ WithStop \in BOOLEAN
ASSUME \A k \in Scripts : \A m \in 1..N : k[m] \in {"text", "command", "steer"}

Msgs == 1..N
None == 99           \* no pending outbound write

\* Script sets for the cfgs (a TLC config cannot spell a tuple): Scripts <- TextThenSteer.
TextThenSteer == {<<"text", "steer">>}
AllScripts == [1..N -> {"text", "command", "steer"}]

VARIABLES
    kind,       \* kind[m]: the script of this run (fixed in Init)
    arrived,    \* messages 1..arrived have reached the gateway
    fifo,       \* authority FIFO (session_admissions rows, queued)
    phase,      \* "idle" | "running" | "settled" | "firstResp"
    buf,        \* agent._pending_steer parts: accepted steers not yet drained
    leftover,   \* result["pending_steer"] handed back by the finalizer
    delivered,  \* message ids in the order the model received them
    cancelled,  \* ids a later Stop cancelled (its reply tells the sender)
    gen,        \* run generation (bumped by an accepted Stop)
    turnGen,    \* generation the current turn chain started under
    out,        \* pending outbound final: the generation of its turn, or None
    chat,       \* writes that reached the chat: [g |-> write's gen, at |-> gen when it landed]
    stops       \* Stops used

vars == <<kind, arrived, fifo, phase, buf, leftover, delivered, cancelled, gen, turnGen, out, chat, stops>>

Range(s) == {s[i] : i \in DOMAIN s}
AgentHeld == phase \in {"running", "settled", "firstResp"}   \* state.turn.agent is the turn's agent

TypeOK ==
    /\ kind \in Scripts
    /\ arrived \in 0..N
    /\ phase \in {"idle", "running", "settled", "firstResp"}
    /\ \A s \in {fifo, buf, leftover, delivered} : s \in Seq(Msgs) /\ Len(s) <= N
    /\ cancelled \subseteq Msgs
    /\ gen \in 0..1 /\ turnGen \in 0..1 /\ stops \in 0..1
    /\ out \in {None, 0, 1}
    /\ chat \in Seq([g : 0..1, at : 0..1]) /\ Len(chat) <= 2 * N

Init ==
    /\ kind \in Scripts
    /\ arrived = 0 /\ fifo = <<>> /\ phase = "idle" /\ buf = <<>> /\ leftover = <<>>
    /\ delivered = <<>> /\ cancelled = {} /\ gen = 0 /\ turnGen = 0 /\ out = None
    /\ chat = <<>> /\ stops = 0

(* adapter.handle_message -> _handle_message_while_active -> dispatch_busy_burst ->
   runner._hm_admit_to_fifo -> _hm_busy_preempt (run_inbound.py:814): with the agent held,
   a steer is agent.steer(text) (interrupt_control.py:370, returns True for any non-empty
   text) and is never admitted; anything else is admitted to the FIFO (admit_message). *)
MessageArrives ==
    /\ arrived < N
    /\ LET m == arrived + 1 IN
         /\ arrived' = m
         /\ IF kind[m] = "steer" /\ AgentHeld
              THEN /\ buf' = Append(buf, m) /\ UNCHANGED fifo
              ELSE /\ fifo' = Append(fifo, m) /\ UNCHANGED buf
    /\ UNCHANGED <<kind, phase, leftover, delivered, cancelled, gen, turnGen, out, chat, stops>>

(* SessionAuthority drain claims the FIFO head; session_ingress.execute_admission runs
   runner._handle_message -> _handle_message_with_agent -> _run_agent. *)
TurnStartsFromFifo ==
    /\ phase = "idle" /\ fifo # <<>>
    /\ delivered' = Append(delivered, Head(fifo))
    /\ fifo' = Tail(fifo)
    /\ phase' = "running" /\ turnGen' = gen
    /\ UNCHANGED <<kind, arrived, buf, leftover, cancelled, gen, out, chat, stops>>

(* agent/turn_iteration_prep.py:_deliver_pending_steer_at_tool_tail and
   agent_runtime_helpers.apply_pending_steer_to_tool_results: buffered steers join the turn. *)
AgentTakesSteerAtToolBoundary ==
    /\ phase = "running" /\ buf # <<>>
    /\ delivered' = delivered \o buf
    /\ buf' = <<>>
    /\ UNCHANGED <<kind, arrived, fifo, phase, leftover, cancelled, gen, turnGen, out, chat, stops>>

(* agent/turn_finalizer.py:_settle_leftover_steer (651): the buffer becomes
   result["pending_steer"]; the agent thread then returns to the runner. *)
AgentFinishes ==
    /\ phase = "running"
    /\ leftover' = buf /\ buf' = <<>>
    /\ phase' = "settled"
    /\ UNCHANGED <<kind, arrived, fifo, delivered, cancelled, gen, turnGen, out, chat, stops>>

(* gateway/run_turn.py:_run_agent_drain_pending (1453). owns_queue() false after a Stop:
   nothing is drained and _handle_message_with_agent discards the stale result
   (run_turn.py:230). A leftover steer: the queued lane delivers this turn's final first
   (_run_agent_deliver_first_response, 1513). Otherwise the turn releases the agent
   (run_turn.py:1790, run_inbound.py:1480) and the native waiter sends the final. *)
RunnerDrains ==
    /\ phase = "settled"
    /\ IF turnGen # gen
         THEN /\ phase' = "idle" /\ leftover' = <<>> /\ UNCHANGED out
         ELSE IF leftover # <<>>
           THEN /\ phase' = "firstResp" /\ out' = turnGen /\ UNCHANGED leftover
           ELSE /\ phase' = "idle" /\ out' = turnGen /\ UNCHANGED leftover
    /\ UNCHANGED <<kind, arrived, fifo, buf, delivered, cancelled, gen, turnGen, chat, stops>>

(* The network write: adapter.send via send_final_ledgered (base.py:4116). No generation
   is carried by the write; the queued lane (run_notifications._deliver_queued_first_response,
   314) checks none. *)
FinalSent ==
    /\ out # None
    /\ chat' = Append(chat, [g |-> out, at |-> gen])
    /\ out' = None
    /\ UNCHANGED <<kind, arrived, fifo, phase, buf, leftover, delivered, cancelled, gen, turnGen, stops>>

(* run_turn._run_agent_queued_followup (1594): after the first response, recurse into
   _run_agent with the leftover steer as the next user message, same run_generation. *)
FollowUpStarts ==
    /\ phase = "firstResp" /\ out = None
    /\ delivered' = delivered \o leftover
    /\ leftover' = <<>>
    /\ phase' = "running"
    /\ UNCHANGED <<kind, arrived, fifo, buf, cancelled, gen, turnGen, out, chat, stops>>

(* /stop on a busy chat: base_session_command.dispatch_active_session_command ->
   run_busy._busy_stop_command (1308) -> _interrupt_and_clear_session: run generation + 1,
   hard interrupt (the finalizer drops buffered steers on a user Stop,
   interrupt_control._settle_turn_end_steer 354), queued messaging rows cancelled
   (run_inbound._hm_stop_owner_turn 690). The adapter's own task is cancelled after the
   reply, but the authority drain that runs the turn is not: a leftover steer already in
   the queued lane still becomes the follow-up turn. In "settled" the drain returns early
   (owns_queue() false) and the leftover is dropped with the Stop. *)
StopAccepted ==
    /\ WithStop /\ stops = 0 /\ AgentHeld
    /\ stops' = 1 /\ gen' = gen + 1
    /\ cancelled' = cancelled \cup Range(fifo) \cup Range(buf)
                      \cup (IF phase = "firstResp" THEN {} ELSE Range(leftover))
    /\ fifo' = <<>> /\ buf' = <<>>
    /\ leftover' = IF phase = "firstResp" THEN leftover ELSE <<>>
    /\ phase' = IF phase = "running" THEN "settled" ELSE phase
    /\ UNCHANGED <<kind, arrived, delivered, turnGen, out, chat>>

Done ==
    /\ arrived = N /\ phase = "idle" /\ fifo = <<>> /\ out = None
    /\ UNCHANGED vars

Next ==
    \/ MessageArrives \/ TurnStartsFromFifo \/ AgentTakesSteerAtToolBoundary
    \/ AgentFinishes \/ RunnerDrains \/ FinalSent \/ FollowUpStarts \/ StopAccepted
    \/ Done

Spec == Init /\ [][Next]_vars

-----------------------------------------------------------------------------
\* No turn, nothing queued in a gateway store, nothing left to send: nothing will run.
AtRest == phase = "idle" /\ fifo = <<>> /\ out = None

Increasing(s) == \A i, j \in DOMAIN s : i < j => s[i] < s[j]

(* GD-08: every follow-up is delivered to the model once, in arrival order, as its own
   message; at rest (no turn, nothing queued, nothing to send) each one that arrived was
   delivered or cancelled by a later Stop that said so. *)
FollowUpsDeliveredOnceInOrder ==
    /\ Increasing(delivered)
    /\ AtRest => \A m \in 1..arrived : m \in Range(delivered) \/ m \in cancelled

(* GD-09: once a Stop is accepted, nothing a superseded generation wrote reaches the chat. *)
NoStaleOutput == \A i \in DOMAIN chat : chat[i].g = chat[i].at
=============================================================================
