--------------------------- MODULE RoomAuthority ---------------------------
(***************************************************************************)
(* A group chat's authority across gateways (main e730deedd1, "Group Chats *)
(* survive the authority gateway dying": log replication and fenced        *)
(* takeover; the rewrite's store/room_replicas.py).                        *)
(*                                                                         *)
(* A gateway may host the room (`host[g]`: the lineage <<gateway, epoch>>  *)
(* it believes) with a log of `len[g]` events, and may keep a replica      *)
(* (`rep[g]`: the lineage it stored, how many events, and the sequence its *)
(* roster snapshot was taken at). A host commits events; a replica ingests *)
(* pages, which may arrive late or again (a page is any prefix of the      *)
(* host's log, delivered any time after); a replica is promoted at epoch+1 *)
(* (authority.claimed) once the user confirms its host is gone; a host     *)
(* shown a newer epoch is demoted (authority.lost) and adopts it.          *)
(*                                                                         *)
(* Switches (FALSE reproduces a design a fix removed):                     *)
(*   RefuseOlderEpoch  ingest refuses a page from an older epoch than the  *)
(*                     replica stored (ReplicaEpochRegressionError)        *)
(*   KeepNewerSnapshot a late or retried page never rewinds the stored     *)
(*                     roster snapshot (main 5802a9b454)                   *)
(***************************************************************************)
EXTENDS Naturals

CONSTANTS Gateways, Promoters, MaxEpoch, MaxEvents, RefuseOlderEpoch, KeepNewerSnapshot

NONE == <<"none", 0>>
Lineages == {NONE} \cup (Gateways \X (1..MaxEpoch))

VARIABLES
    host,      \* host[g]: the lineage g believes hosts the room, or NONE
    len,       \* len[g]: events in g's hosted log
    sent,      \* sent[g]: the pages g's log has offered so far, <<lineage, upto>> (a late page is any of them)
    rep,       \* rep[g]: [lineage, n (events stored), latest (snapshot sequence)]
    seen       \* history: every <<epoch, latest>> each replica stored

vars == <<host, len, sent, rep, seen>>

First == CHOOSE g \in Gateways : TRUE
NoReplica == [lineage |-> NONE, n |-> 0, latest |-> 0]

Init ==
    /\ host = [g \in Gateways |-> IF g = First THEN <<g, 1>> ELSE NONE]
    /\ len = [g \in Gateways |-> 0]
    /\ sent = [g \in Gateways |-> {}]
    /\ rep = [g \in Gateways |-> NoReplica]
    /\ seen = [g \in Gateways |-> {}]

Hosts(g) == host[g] # NONE /\ host[g][1] = g

Commit(g) ==
    /\ Hosts(g) /\ len[g] < MaxEvents
    /\ len' = [len EXCEPT ![g] = @ + 1]
    /\ sent' = [sent EXCEPT ![g] = @ \cup {<<host[g], len[g] + 1>>}]
    /\ UNCHANGED <<host, rep, seen>>

\* d stores a page s once offered (now, late, or again): s's lineage then and its log up to `upto`.
Ingest(s, d, page) ==
    /\ s # d /\ page \in sent[s]
    /\ LET stored == rep[d]
           older == stored.lineage # NONE /\ page[1][2] < stored.lineage[2]
           stale == stored.lineage # NONE /\ (page[1][2] < stored.lineage[2]
                    \/ (page[1][2] = stored.lineage[2] /\ page[2] <= stored.latest))
           snapshot == IF KeepNewerSnapshot /\ stale THEN stored.latest ELSE page[2]
       IN /\ ~(RefuseOlderEpoch /\ older)
          /\ rep' = [rep EXCEPT ![d] = [lineage |-> page[1],
                                         n |-> IF page[2] > stored.n THEN page[2] ELSE stored.n,
                                         latest |-> snapshot]]
          /\ seen' = [seen EXCEPT ![d] = @ \cup {<<page[1][2], snapshot>>}]
    /\ UNCHANGED <<host, len, sent>>

\* The user confirms the host can no longer commit: d continues the room at the next epoch. The confirmation is
\* the user's (main: confirm=true); `Promoters` are the gateways the user confirms a takeover on.
Promote(d) ==
    /\ d \in Promoters
    /\ rep[d].lineage # NONE /\ rep[d].lineage[1] # d /\ host[d] = NONE /\ rep[d].lineage[2] < MaxEpoch
    /\ host' = [host EXCEPT ![d] = <<d, rep[d].lineage[2] + 1>>]
    /\ len' = [len EXCEPT ![d] = rep[d].n + 1]
    /\ sent' = [sent EXCEPT ![d] = {<<host'[d], rep[d].n + 1>>}]
    /\ rep' = [rep EXCEPT ![d] = NoReplica]
    /\ seen' = [seen EXCEPT ![d] = {}]

\* A returning host g is shown o's newer lineage and hands the room over.
Demote(g, o) ==
    /\ g # o /\ Hosts(g) /\ Hosts(o) /\ host[o][2] > host[g][2]
    /\ host' = [host EXCEPT ![g] = host[o]]
    /\ UNCHANGED <<len, sent, rep, seen>>

Next ==
    \/ \E g \in Gateways : Commit(g) \/ Promote(g)
    \/ \E s, d \in Gateways : \E page \in sent[s] : Ingest(s, d, page)
    \/ \E g, o \in Gateways : Demote(g, o)

Spec == Init /\ [][Next]_vars

TypeOK == \A g \in Gateways : host[g] \in Lineages /\ rep[g].lineage \in Lineages

\* Once a replica stored epoch e it never goes back to an older lineage: a stale host's late page cannot undo what a
\* takeover proved.
EpochMonotone == \A g \in Gateways : \A s \in seen[g] : s[1] <= rep[g].lineage[2]

\* The stored roster snapshot is the newest one seen at the stored epoch: a late page never rewinds it.
SnapshotNeverRewinds ==
    \A g \in Gateways : \A s \in seen[g] : s[1] = rep[g].lineage[2] => s[2] <= rep[g].latest

\* Two gateways never both host the room at one epoch (given the user confirms one takeover at a time).
NoTwoHostsAtOneEpoch == \A g, o \in Gateways : (g # o /\ Hosts(g) /\ Hosts(o)) => host[g][2] # host[o][2]

\* A demoted host never commits again at its old epoch: it believes the newer lineage.
DemotedHostsDoNotCommit == \A g \in Gateways : host[g] # NONE /\ host[g][1] # g => ~ENABLED Commit(g)
=============================================================================
