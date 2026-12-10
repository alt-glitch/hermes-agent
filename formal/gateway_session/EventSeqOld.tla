----------------------------- MODULE EventSeqOld -----------------------------
(***************************************************************************)
(* Event frames of ONE tui_gateway session on one WebSocket, in the       *)
(* ORIGINAL code (baseline 770108ef16). Two threads emit one frame each   *)
(* (the turn thread's message.complete, a tool thread's tool.progress).   *)
(* server.write_json stamps the frame's seq and appends it to the replay  *)
(* ring under event_replay._replay_lock (_stamp_event), releases it, then *)
(* writes through the transport, whose own lock orders socket writes. No  *)
(* lock spans stamp and write. The client keeps the highest seq it saw    *)
(* (json-rpc-gateway.ts recordSeq) and, after a reconnect, asks           *)
(* session.events.since(cursor) (event_replay.events_since).              *)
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

(* write_json -> event_replay._stamp_event (server.py:565): seq + ring, under _replay_lock only. *)
ThreadStamps(t) ==
    /\ pc[t] = "idle"
    /\ seqOf' = [seqOf EXCEPT ![t] = nextSeq]
    /\ ring' = ring \cup {nextSeq}
    /\ nextSeq' = nextSeq + 1
    /\ pc' = [pc EXCEPT ![t] = "stamped"]
    /\ UNCHANGED <<sock, wire, cursor, got>>

(* write_json -> t.write(obj) (server.py:574). A write to a dropped socket is lost; the
   client applies a live frame and records its seq as the new high-water mark. *)
ThreadWrites(t) ==
    /\ pc[t] = "stamped"
    /\ pc' = [pc EXCEPT ![t] = "done"]
    /\ IF sock = "down"
         THEN UNCHANGED <<wire, cursor, got>>
         ELSE /\ wire' = Append(wire, seqOf[t])
              /\ cursor' = Max(cursor, seqOf[t])
              /\ got' = got \cup {seqOf[t]}
    /\ UNCHANGED <<nextSeq, seqOf, ring, sock>>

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
    \/ \E t \in Threads : ThreadStamps(t) \/ ThreadWrites(t)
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
