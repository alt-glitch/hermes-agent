--------------------------- MODULE GatewaySessionNew ---------------------------
(***************************************************************************)
(* The NEW design (ARCHITECTURE.md layer 4): `gateway` owns the session   *)
(* (one authority), and the session is carried by ids and numbers:        *)
(*  - Inbox: every inbound message is appended, as a typed entry with its *)
(*    id (Text | Command | Steer), to ONE ordered inbox. Nothing else     *)
(*    holds input: no agent-side steer buffer, no adapter slot.           *)
(*  - The inbox is consumed at one point, under the session lock: the     *)
(*    idle session takes the head as the next turn; a running turn, at a  *)
(*    tool boundary, may take the head only if it is a Steer. Once the    *)
(*    turn has settled it takes nothing: a late steer waits in the inbox  *)
(*    for the next turn, in order.                                         *)
(*  - Generation: Stop bumps the session generation and cancels the       *)
(*    entries admitted before it (its reply says so). Every outbound      *)
(*    write carries its turn's generation; the one egress drops a write   *)
(*    whose generation is not current, in the same critical section that *)
(*    Stop's bump takes.                                                   *)
(* Same constants, scripts, Stop and invariants as GatewaySessionOld.     *)
(***************************************************************************)
EXTENDS Naturals, Sequences

CONSTANTS N, Scripts, WithStop

ASSUME N \in 1..3 /\ WithStop \in BOOLEAN
ASSUME \A k \in Scripts : \A m \in 1..N : k[m] \in {"text", "command", "steer"}

Msgs == 1..N
None == 99
TextThenSteer == {<<"text", "steer">>}
AllScripts == [1..N -> {"text", "command", "steer"}]

VARIABLES
    kind,       \* kind[m]: the script of this run (fixed in Init)
    arrived,    \* messages 1..arrived have reached the gateway
    inbox,      \* Inbox: the session's typed entries, in arrival order
    phase,      \* "idle" | "running" | "settled"
    delivered,  \* message ids in the order the model received them
    cancelled,  \* ids a later Stop cancelled (its reply tells the sender)
    gen,        \* session generation (bumped by an accepted Stop)
    turnGen,    \* generation the current turn started under
    out,        \* pending outbound final: the generation it carries, or None
    chat,       \* writes that reached the chat: [g |-> write's gen, at |-> gen when it landed]
    stops

vars == <<kind, arrived, inbox, phase, delivered, cancelled, gen, turnGen, out, chat, stops>>

Range(s) == {s[i] : i \in DOMAIN s}

TypeOK ==
    /\ kind \in Scripts
    /\ arrived \in 0..N
    /\ phase \in {"idle", "running", "settled"}
    /\ \A s \in {inbox, delivered} : s \in Seq(Msgs) /\ Len(s) <= N
    /\ cancelled \subseteq Msgs
    /\ gen \in 0..1 /\ turnGen \in 0..1 /\ stops \in 0..1
    /\ out \in {None, 0, 1}
    /\ chat \in Seq([g : 0..1, at : 0..1]) /\ Len(chat) <= 2 * N

Init ==
    /\ kind \in Scripts
    /\ arrived = 0 /\ inbox = <<>> /\ phase = "idle" /\ delivered = <<>> /\ cancelled = {}
    /\ gen = 0 /\ turnGen = 0 /\ out = None /\ chat = <<>> /\ stops = 0

(* Session.admit(entry): one append, whatever the kind and whether a turn runs. *)
MessageArrives ==
    /\ arrived < N
    /\ arrived' = arrived + 1
    /\ inbox' = Append(inbox, arrived + 1)
    /\ UNCHANGED <<kind, phase, delivered, cancelled, gen, turnGen, out, chat, stops>>

(* The idle session takes the inbox head as its next turn (the busy owner token is taken
   in the same step). *)
TurnTakesInboxHead ==
    /\ phase = "idle" /\ inbox # <<>>
    /\ delivered' = Append(delivered, Head(inbox))
    /\ inbox' = Tail(inbox)
    /\ phase' = "running" /\ turnGen' = gen
    /\ UNCHANGED <<kind, arrived, cancelled, gen, out, chat, stops>>

(* A running turn at a tool boundary takes the head only when it is a Steer. *)
TurnTakesSteerAtToolBoundary ==
    /\ phase = "running" /\ inbox # <<>> /\ kind[Head(inbox)] = "steer"
    /\ delivered' = Append(delivered, Head(inbox))
    /\ inbox' = Tail(inbox)
    /\ UNCHANGED <<kind, arrived, phase, cancelled, gen, turnGen, out, chat, stops>>

(* The turn's last model reply: from here on the turn takes nothing from the inbox. *)
AgentFinishes ==
    /\ phase = "running"
    /\ phase' = "settled"
    /\ UNCHANGED <<kind, arrived, inbox, delivered, cancelled, gen, turnGen, out, chat, stops>>

(* The turn ends: its final is handed to the egress stamped with the turn's generation, and
   the busy token is released by its owner. *)
TurnEnds ==
    /\ phase = "settled"
    /\ phase' = "idle" /\ out' = turnGen
    /\ UNCHANGED <<kind, arrived, inbox, delivered, cancelled, gen, turnGen, chat, stops>>

(* The one egress: compare the write's generation with the session's, then write; a stale
   write is dropped. *)
FinalSent ==
    /\ out # None
    /\ chat' = IF out = gen THEN Append(chat, [g |-> out, at |-> gen]) ELSE chat
    /\ out' = None
    /\ UNCHANGED <<kind, arrived, inbox, phase, delivered, cancelled, gen, turnGen, stops>>

(* Stop: generation + 1, the entries admitted before it are cancelled with notice, the
   running turn is interrupted. *)
StopAccepted ==
    /\ WithStop /\ stops = 0 /\ phase \in {"running", "settled"}
    /\ stops' = 1 /\ gen' = gen + 1
    /\ cancelled' = cancelled \cup Range(inbox)
    /\ inbox' = <<>>
    /\ phase' = "settled"
    /\ UNCHANGED <<kind, arrived, delivered, turnGen, out, chat>>

Done ==
    /\ arrived = N /\ phase = "idle" /\ inbox = <<>> /\ out = None
    /\ UNCHANGED vars

Next ==
    \/ MessageArrives \/ TurnTakesInboxHead \/ TurnTakesSteerAtToolBoundary
    \/ AgentFinishes \/ TurnEnds \/ FinalSent \/ StopAccepted
    \/ Done

Spec == Init /\ [][Next]_vars

-----------------------------------------------------------------------------
\* No turn, nothing queued in a gateway store, nothing left to send: nothing will run.
AtRest == phase = "idle" /\ inbox = <<>> /\ out = None

Increasing(s) == \A i, j \in DOMAIN s : i < j => s[i] < s[j]

FollowUpsDeliveredOnceInOrder ==
    /\ Increasing(delivered)
    /\ AtRest => \A m \in 1..arrived : m \in Range(delivered) \/ m \in cancelled

NoStaleOutput == \A i \in DOMAIN chat : chat[i].g = chat[i].at
=============================================================================
