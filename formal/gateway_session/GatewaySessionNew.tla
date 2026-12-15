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
(*  - Hold (harness invariant 33, the operator's decision of 2026-12-13): *)
(*    a person's Stop never discards and never runs what was queued. It  *)
(*    holds every queued entry (Stop with hold) or the leftover steers   *)
(*    (Stop without), in place. A held entry runs nothing until Resume   *)
(*    releases the held ones (they run in arrival order) or the person   *)
(*    removes one; input sent after the Stop runs first. `rpc/live`      *)
(*    `Entry.held`, `SessionLive.runnable`, `Live.resume`, `unqueue`.    *)
(*  - Generation: Stop bumps the session generation. Every outbound      *)
(*    write carries its turn's generation; the one egress drops a write   *)
(*    whose generation is not current, in the same critical section that *)
(*    Stop's bump takes.                                                   *)
(* Same constants and scripts as GatewaySessionOld; the delivery invariant *)
(* reads "in order" as main's FIFO except where input sent after a Stop   *)
(* overtakes what the Stop held, and "cancelled by a Stop" as "held for  *)
(* the person, or removed by them".                                        *)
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
    held,       \* ids a Stop holds: they stay in the inbox and run nothing until released
    wasHeld,    \* ids a Stop ever held (history, for the order invariant)
    dropped,    \* ids the person removed while held
    gen,        \* session generation (bumped by an accepted Stop)
    turnGen,    \* generation the current turn started under
    out,        \* pending outbound final: the generation it carries, or None
    chat,       \* writes that reached the chat: [g |-> write's gen, at |-> gen when it landed]
    stops

vars == <<kind, arrived, inbox, phase, delivered, held, wasHeld, dropped, gen, turnGen, out, chat, stops>>

Range(s) == {s[i] : i \in DOMAIN s}

(* What runs next: the oldest entry no Stop holds (`SessionLive.runnable`). *)
Runnable == {i \in DOMAIN inbox : inbox[i] \notin held}
First == CHOOSE i \in Runnable : \A j \in Runnable : i <= j
Without(s, i) == SubSeq(s, 1, i - 1) \o SubSeq(s, i + 1, Len(s))

TypeOK ==
    /\ kind \in Scripts
    /\ arrived \in 0..N
    /\ phase \in {"idle", "running", "settled"}
    /\ \A s \in {inbox, delivered} : s \in Seq(Msgs) /\ Len(s) <= N
    /\ held \subseteq Msgs /\ wasHeld \subseteq Msgs /\ dropped \subseteq Msgs
    /\ gen \in 0..1 /\ turnGen \in 0..1 /\ stops \in 0..1
    /\ out \in {None, 0, 1}
    /\ chat \in Seq([g : 0..1, at : 0..1]) /\ Len(chat) <= 2 * N

Init ==
    /\ kind \in Scripts
    /\ arrived = 0 /\ inbox = <<>> /\ phase = "idle" /\ delivered = <<>>
    /\ held = {} /\ wasHeld = {} /\ dropped = {}
    /\ gen = 0 /\ turnGen = 0 /\ out = None /\ chat = <<>> /\ stops = 0

(* Session.admit(entry): one append, whatever the kind and whether a turn runs. *)
MessageArrives ==
    /\ arrived < N
    /\ arrived' = arrived + 1
    /\ inbox' = Append(inbox, arrived + 1)
    /\ UNCHANGED <<kind, phase, delivered, held, wasHeld, dropped, gen, turnGen, out, chat, stops>>

(* The idle session takes the oldest entry no Stop holds as its next turn (the busy owner
   token is taken in the same step). *)
TurnTakesInboxHead ==
    /\ phase = "idle" /\ Runnable # {}
    /\ delivered' = Append(delivered, inbox[First])
    /\ inbox' = Without(inbox, First)
    /\ phase' = "running" /\ turnGen' = gen
    /\ UNCHANGED <<kind, arrived, held, wasHeld, dropped, gen, out, chat, stops>>

(* A running turn at a tool boundary takes that entry only when it is a Steer. *)
TurnTakesSteerAtToolBoundary ==
    /\ phase = "running" /\ Runnable # {} /\ kind[inbox[First]] = "steer"
    /\ delivered' = Append(delivered, inbox[First])
    /\ inbox' = Without(inbox, First)
    /\ UNCHANGED <<kind, arrived, phase, held, wasHeld, dropped, gen, turnGen, out, chat, stops>>

(* The turn's last model reply: from here on the turn takes nothing from the inbox. *)
AgentFinishes ==
    /\ phase = "running"
    /\ phase' = "settled"
    /\ UNCHANGED <<kind, arrived, inbox, delivered, held, wasHeld, dropped, gen, turnGen, out, chat, stops>>

(* The turn ends: its final is handed to the egress stamped with the turn's generation, and
   the busy token is released by its owner. *)
TurnEnds ==
    /\ phase = "settled"
    /\ phase' = "idle" /\ out' = turnGen
    /\ UNCHANGED <<kind, arrived, inbox, delivered, held, wasHeld, dropped, gen, turnGen, chat, stops>>

(* The one egress: compare the write's generation with the session's, then write; a stale
   write is dropped. *)
FinalSent ==
    /\ out # None
    /\ chat' = IF out = gen THEN Append(chat, [g |-> out, at |-> gen]) ELSE chat
    /\ out' = None
    /\ UNCHANGED <<kind, arrived, inbox, phase, delivered, held, wasHeld, dropped, gen, turnGen, stops>>

(* A person's Stop: generation + 1, the running turn is interrupted, and what is queued is held
   in place: everything with `hold` (the desktop, chats), only the leftover steers without it
   (the terminal UI lets its queue run on). Nothing is discarded. *)
StopAccepted(withHold) ==
    /\ WithStop /\ stops = 0 /\ phase \in {"running", "settled"}
    /\ stops' = 1 /\ gen' = gen + 1
    /\ LET stopped == {m \in Range(inbox) : withHold \/ kind[m] = "steer"}
       IN held' = held \cup stopped /\ wasHeld' = wasHeld \cup stopped
    /\ phase' = "settled"
    /\ UNCHANGED <<kind, arrived, inbox, delivered, dropped, turnGen, out, chat>>

(* `turn.resume` (chats: `/queue`): what was held runs again, in arrival order. *)
Resume ==
    /\ held # {}
    /\ held' = {}
    /\ UNCHANGED <<kind, arrived, inbox, phase, delivered, wasHeld, dropped, gen, turnGen, out, chat, stops>>

(* `turn.unqueue` (chats: `/queue clear`): the person removes a held entry. *)
Remove(m) ==
    /\ m \in held
    /\ inbox' = SelectSeq(inbox, LAMBDA x : x # m)
    /\ held' = held \ {m} /\ dropped' = dropped \cup {m}
    /\ UNCHANGED <<kind, arrived, phase, delivered, wasHeld, gen, turnGen, out, chat, stops>>

Done ==
    /\ arrived = N /\ phase = "idle" /\ Runnable = {} /\ out = None
    /\ UNCHANGED vars

Next ==
    \/ MessageArrives \/ TurnTakesInboxHead \/ TurnTakesSteerAtToolBoundary
    \/ AgentFinishes \/ TurnEnds \/ FinalSent \/ \E h \in BOOLEAN : StopAccepted(h)
    \/ Resume \/ \E m \in Msgs : Remove(m)
    \/ Done

Spec == Init /\ [][Next]_vars

-----------------------------------------------------------------------------
\* No turn, nothing runnable queued, nothing left to send: nothing will run until the person acts.
AtRest == phase = "idle" /\ Runnable = {} /\ out = None

\* Each message reaches the model once, in arrival order except that input sent after a Stop may
\* overtake what the Stop held; at rest every message that arrived was delivered, is held for the
\* person (still queued), or was removed by them. Nothing is lost.
FollowUpsDeliveredOnceInOrder ==
    /\ \A i, j \in DOMAIN delivered : i < j => delivered[i] # delivered[j]
    /\ \A i, j \in DOMAIN delivered : i < j /\ delivered[i] > delivered[j] => delivered[j] \in wasHeld
    /\ held \subseteq Range(inbox)
    /\ AtRest => \A m \in 1..arrived : m \in Range(delivered) \/ m \in held \/ m \in dropped

\* Nothing the person's Stop held reaches the model while it is held.
NothingHeldRuns == \A m \in held : m \notin Range(delivered)

NoStaleOutput == \A i \in DOMAIN chat : chat[i].g = chat[i].at
=============================================================================
