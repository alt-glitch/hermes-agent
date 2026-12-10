----------------------------- MODULE EventSeqNew -----------------------------
(***************************************************************************)
(* The NEW design: each session has one writer. Stamping the seq,         *)
(* appending the frame to the replay ring and handing it to the socket    *)
(* happen under ONE lock (the lock that already orders that socket's      *)
(* writes), so wire order == seq order. A frame written while the socket  *)
(* is down is still in the ring; the client's cursor is the highest seq   *)
(* it applied and replays session.events.since(cursor) after reconnect.   *)
(* Same threads, drop, client and invariants as EventSeqOld.              *)
(***************************************************************************)
EXTENDS Naturals, Sequences, FiniteSets

CONSTANTS Threads, WithDrop

ASSUME WithDrop \in BOOLEAN

VARIABLES
    nextSeq,   \* event_replay._replay_next_seq[sid] (next seq to hand out)
    pc,        \* per thread: "idle" | "stamped" | "done"
    seqOf,     \* per thread: the seq stamped on its frame (0 = none)
    ring,      \* seqs retained in the session's replay ring
    sock,      \* "up" | "down" (dropped, not yet reconnected) | "back" (reconnected)
    wire,      \* seqs written to a live socket, in write order
    cursor,    \* client's lastSeenSeq for the session
    got        \* seqs the client applied (live or replayed)

vars == <<nextSeq, pc, seqOf, ring, sock, wire, cursor, got>>

N == Cardinality(Threads)
Max(a, b) == IF a > b THEN a ELSE b

TypeOK ==
    /\ nextSeq \in 1..(N + 1)
    /\ pc \in [Threads -> {"idle", "stamped", "done"}]
    /\ seqOf \in [Threads -> 0..N]
    /\ ring \subseteq 1..N /\ got \subseteq 1..N
    /\ sock \in {"up", "down", "back"}
    /\ wire \in Seq(1..N) /\ Len(wire) <= N
    /\ cursor \in 0..N

Init ==
    /\ nextSeq = 1 /\ pc = [t \in Threads |-> "idle"] /\ seqOf = [t \in Threads |-> 0]
    /\ ring = {} /\ sock = "up" /\ wire = <<>> /\ cursor = 0 /\ got = {}

(* SessionWriter.emit(frame): under the socket's ordering lock, seq + ring + write. *)
ThreadEmits(t) ==
    /\ pc[t] = "idle"
    /\ seqOf' = [seqOf EXCEPT ![t] = nextSeq]
    /\ ring' = ring \cup {nextSeq}
    /\ nextSeq' = nextSeq + 1
    /\ pc' = [pc EXCEPT ![t] = "done"]
    /\ IF sock = "down"
         THEN UNCHANGED <<wire, cursor, got>>
         ELSE /\ wire' = Append(wire, nextSeq)
              /\ cursor' = Max(cursor, nextSeq)
              /\ got' = got \cup {nextSeq}
    /\ UNCHANGED sock

SocketDrops ==
    /\ WithDrop /\ sock = "up"
    /\ sock' = "down"
    /\ UNCHANGED <<nextSeq, pc, seqOf, ring, wire, cursor, got>>

(* The client reconnects and replays session.events.since(cursor): every ring frame above
   the cursor (none was evicted, so truncated is false). *)
ClientReplays ==
    /\ sock = "down"
    /\ sock' = "back"
    /\ got' = got \cup {q \in ring : q > cursor}
    /\ cursor' = Max(cursor, IF ring = {} THEN 0 ELSE nextSeq - 1)
    /\ UNCHANGED <<nextSeq, pc, seqOf, ring, wire>>

Done ==
    /\ \A t \in Threads : pc[t] = "done"
    /\ sock # "down"
    /\ UNCHANGED vars

Next ==
    \/ \E t \in Threads : ThreadEmits(t)
    \/ SocketDrops \/ ClientReplays \/ Done

Spec == Init /\ [][Next]_vars

-----------------------------------------------------------------------------
Stamped == 1..(nextSeq - 1)

(* T5: once every frame is written and the client is connected (live or after its replay),
   the client has every stamped seq: a cursor never skips a frame it did not get. *)
ReplayCoversEverySeq == ((\A t \in Threads : pc[t] = "done") /\ sock # "down") => got = Stamped

(* T5: frames reach the live socket in seq order. *)
WireInSeqOrder == \A i, j \in DOMAIN wire : i < j => wire[i] < wire[j]
=============================================================================
