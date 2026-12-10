---------------------------- MODULE AppInstanceNew ----------------------------
(***************************************************************************)
(* Single-instance lock in the NEW design. Each launch first takes         *)
(* hermes_core.fs.FileLock(<userData>/instance.lock), nonblocking, through *)
(* a close-on-exec descriptor it keeps for its lifetime. The kernel drops  *)
(* a flock when the holder's last descriptor closes, and a process closes  *)
(* every descriptor before it becomes a zombie, so a dead or zombie owner  *)
(* never holds it. A launch that does not get it is a secondary: it hands  *)
(* its argv to the holder (which focuses its window) and exits. Chromium's *)
(* SingletonLock is still requested for the second-instance channel, and   *)
(* its stale-link break runs only while the FileLock is held, so no other  *)
(* live launch can be mid-break. Same variables as AppInstanceOld plus     *)
(* `flock`; same invariant.                                                *)
(***************************************************************************)
EXTENDS Naturals

Launches == {"A", "B"}
Owners == Launches \cup {"Z", "none"}

VARIABLES link, pc, seen, flock

vars == <<link, pc, seen, flock>>

PCs == {"start", "locked", "secondary", "lost", "read", "stale", "unlinked", "primary", "exited", "crashed"}

TypeOK ==
    /\ link \in Owners
    /\ pc \in [Launches -> PCs]
    /\ seen \in [Launches -> Owners]
    /\ flock \in Launches \cup {"none"}

Init ==
    /\ link = "Z"
    /\ pc = [l \in Launches |-> "start"]
    /\ seen = [l \in Launches |-> "none"]
    /\ flock = "none"

Defunct(o) == o = "Z" \/ (o \in Launches /\ pc[o] = "crashed")

Set(l, s) == pc' = [pc EXCEPT ![l] = s]

(* FileLock.try_acquire: flock(LOCK_EX | LOCK_NB). *)
TakeInstanceLock(l) ==
    /\ pc[l] = "start"
    /\ IF flock = "none" THEN flock' = l /\ Set(l, "locked")
                         ELSE Set(l, "secondary") /\ UNCHANGED flock
    /\ UNCHANGED <<link, seen>>

ChromiumRequest(l) ==
    /\ pc[l] = "locked"
    /\ IF link = "none" THEN link' = l /\ Set(l, "primary")
                        ELSE Set(l, "lost") /\ UNCHANGED link
    /\ UNCHANGED <<seen, flock>>

(* A launch that leaves without becoming primary closes its descriptor: the FileLock is free. *)
Leave(l) == Set(l, "exited") /\ flock' = "none"

ReadLock(l) ==
    /\ pc[l] = "lost"
    /\ IF link = "none" THEN Leave(l) /\ UNCHANGED seen
                        ELSE seen' = [seen EXCEPT ![l] = link] /\ Set(l, "read") /\ UNCHANGED flock
    /\ UNCHANGED link

CheckOwner(l) ==
    /\ pc[l] = "read"
    /\ IF Defunct(seen[l]) THEN Set(l, "stale") /\ UNCHANGED flock ELSE Leave(l)
    /\ UNCHANGED <<link, seen>>

UnlinkLock(l) ==
    /\ pc[l] = "stale"
    /\ link' = "none" /\ Set(l, "unlinked")
    /\ UNCHANGED <<seen, flock>>

ChromiumRetry(l) ==
    /\ pc[l] = "unlinked"
    /\ IF link = "none" THEN link' = l /\ Set(l, "primary") /\ UNCHANGED flock
                        ELSE Leave(l) /\ UNCHANGED link
    /\ UNCHANGED seen

(* The primary dies, even as an unreaped zombie: its link stays, its FileLock goes. *)
PrimaryCrashes(l) ==
    /\ pc[l] = "primary"
    /\ Set(l, "crashed") /\ flock' = "none"
    /\ UNCHANGED <<link, seen>>

AllSettled ==
    /\ \A l \in Launches : pc[l] \in {"primary", "secondary", "exited", "crashed"}
    /\ UNCHANGED vars

Next ==
    \/ \E l \in Launches :
        \/ TakeInstanceLock(l) \/ ChromiumRequest(l) \/ ReadLock(l) \/ CheckOwner(l)
        \/ UnlinkLock(l) \/ ChromiumRetry(l) \/ PrimaryCrashes(l)
    \/ AllSettled

Spec == Init /\ [][Next]_vars

OneAppInstance == \A a, b \in Launches : (pc[a] = "primary" /\ pc[b] = "primary") => a = b
=============================================================================
