---------------------------- MODULE AppInstanceOld ----------------------------
(***************************************************************************)
(* Single-instance lock of the desktop app as the ORIGINAL code takes it   *)
(* (baseline 770108ef16): bundle-launch-handoff.ts:                        *)
(* acquirePrimaryOrSecondaryLock -> app.requestSingleInstanceLock(), and   *)
(* on failure singleton-lock.ts:removeStaleSingletonLock, then one retry.  *)
(*                                                                         *)
(* Chromium's Linux ProcessSingleton owns <userData>/SingletonLock, a      *)
(* symlink naming `<host>-<pid>`. It refuses while that pid answers        *)
(* kill(pid, 0), which a zombie does (#78101). removeStaleSingletonLock    *)
(* reads the link, checks /proc/<pid>/stat for state Z or no entry, and    *)
(* unlinks the PATH: whatever link is there by then.                       *)
(*                                                                         *)
(* Two launches A and B (a double click, the launcher plus autostart); the *)
(* lock starts held by the zombie Z of an earlier run.                     *)
(***************************************************************************)
EXTENDS Naturals

Launches == {"A", "B"}
Owners == Launches \cup {"Z", "none"}

VARIABLES
    link,  \* who <userData>/SingletonLock names: "Z" | "A" | "B" | "none"
    pc,    \* each launch's place in acquirePrimaryOrSecondaryLock
    seen   \* the link target each launch read (fs.readlinkSync)

vars == <<link, pc, seen>>

PCs == {"start", "lost", "read", "stale", "unlinked", "primary", "exited", "crashed"}

TypeOK ==
    /\ link \in Owners
    /\ pc \in [Launches -> PCs]
    /\ seen \in [Launches -> Owners]

Init ==
    /\ link = "Z"
    /\ pc = [l \in Launches |-> "start"]
    /\ seen = [l \in Launches |-> "none"]

(* A lock owner whose process is gone but still answers kill(pid, 0): the zombie Z, or a launch
   that crashed into a zombie. removeStaleSingletonLock calls exactly these stale (state Z). *)
Defunct(o) == o = "Z" \/ (o \in Launches /\ pc[o] = "crashed")

Set(l, s) == pc' = [pc EXCEPT ![l] = s]

(* app.requestSingleInstanceLock(): symlink(2) the lock; on EEXIST refuse (the owner answers
   kill(pid, 0)). bundle-launch-handoff.ts:207. *)
ChromiumRequest(l) ==
    /\ pc[l] = "start"
    /\ IF link = "none" THEN link' = l /\ Set(l, "primary")
                        ELSE Set(l, "lost") /\ UNCHANGED link
    /\ UNCHANGED seen

(* removeStaleSingletonLock: fs.readlinkSync(SingletonLock) (singleton-lock.ts:109). No link
   (ENOENT) returns null, and the launch exits as a secondary (bundle-launch-handoff.ts:219, 233-235). *)
ReadLock(l) ==
    /\ pc[l] = "lost"
    /\ IF link = "none" THEN Set(l, "exited") /\ UNCHANGED seen
                        ELSE seen' = [seen EXCEPT ![l] = link] /\ Set(l, "read")
    /\ UNCHANGED link

(* parseSingletonLockPid + isStaleSingletonLockOwner(readLinuxProcState(pid)) (singleton-lock.ts:115-123, 77).
   A live owner returns null: the launch exits and Chromium hands its argv to the owner. *)
CheckOwner(l) ==
    /\ pc[l] = "read"
    /\ Set(l, IF Defunct(seen[l]) THEN "stale" ELSE "exited")
    /\ UNCHANGED <<link, seen>>

(* fs.unlinkSync(path.join(userDataDir, 'SingletonLock')) (singleton-lock.ts:126): by path, so it
   removes whichever link is there now, not necessarily the one it judged. *)
UnlinkLock(l) ==
    /\ pc[l] = "stale"
    /\ link' = "none" /\ Set(l, "unlinked")
    /\ UNCHANGED seen

(* return opts.app.requestSingleInstanceLock() (bundle-launch-handoff.ts:216). *)
ChromiumRetry(l) ==
    /\ pc[l] = "unlinked"
    /\ IF link = "none" THEN link' = l /\ Set(l, "primary")
                        ELSE Set(l, "exited") /\ UNCHANGED link
    /\ UNCHANGED seen

(* A primary dies and its parent does not reap it: its link stays, naming a zombie. *)
PrimaryCrashes(l) ==
    /\ pc[l] = "primary"
    /\ Set(l, "crashed")
    /\ UNCHANGED <<link, seen>>

AllSettled ==
    /\ \A l \in Launches : pc[l] \in {"primary", "exited", "crashed"}
    /\ UNCHANGED vars

Next ==
    \/ \E l \in Launches :
        \/ ChromiumRequest(l) \/ ReadLock(l) \/ CheckOwner(l) \/ UnlinkLock(l)
        \/ ChromiumRetry(l) \/ PrimaryCrashes(l)
    \/ AllSettled

Spec == Init /\ [][Next]_vars

(* One app instance owns the user data dir: at most one live primary. *)
OneAppInstance == \A a, b \in Launches : (pc[a] = "primary" /\ pc[b] = "primary") => a = b
=============================================================================
