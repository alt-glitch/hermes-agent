----------------------------- MODULE TokenLockOld -----------------------------
(***************************************************************************)
(* Two gateway processes start for the same bot token and race for its     *)
(* scoped lock, as `gateway/status.py:_acquire_scoped_lock_at` does it     *)
(* (770108ef16): read the JSON record; an empty or invalid file means "the *)
(* previous process died between O_EXCL create and json.dump()" and is     *)
(* unlinked; a record whose owner is dead is renamed to a tombstone; then  *)
(* `_write_json_excl` creates the file with O_CREAT|O_EXCL and dumps the   *)
(* record into the file it opened. One of the two may crash once.          *)
(*                                                                         *)
(* The file at the lock path is an inode; a process writes its record      *)
(* into the inode it created, even after another process unlinked it.     *)
(* Liveness of a recorded owner is judged correctly here (no pid reuse):   *)
(* the race does not need a wrong liveness verdict.                        *)
(***************************************************************************)
EXTENDS Naturals

CONSTANTS MaxInodes

Procs == {"P1", "P2"}

VARIABLES
    path,       \* inode at the lock path (0 = no file)
    content,    \* [1..MaxInodes -> "none" | "empty" | owner]: what each inode holds
    nextInode,  \* next fresh inode number
    fd,         \* [Procs -> 0..MaxInodes]: the inode each process created
    pc,         \* [Procs -> phase]
    alive,      \* [Procs -> BOOLEAN]
    crashes

vars == <<path, content, nextInode, fd, pc, alive, crashes>>

Phases == {"idle", "sawEmpty", "sawStale", "create", "created", "holds", "refused"}

TypeOK ==
    /\ path \in 0..MaxInodes
    /\ content \in [1..MaxInodes -> {"none", "empty"} \cup Procs]
    /\ nextInode \in 1..(MaxInodes + 1)
    /\ fd \in [Procs -> 0..MaxInodes]
    /\ pc \in [Procs -> Phases]
    /\ alive \in [Procs -> BOOLEAN]
    /\ crashes \in 0..1

Holds(p) == alive[p] /\ pc[p] = "holds"

\* At most one live process believes it holds the token's lock.
OneHolderPerToken == \A p, q \in Procs : Holds(p) /\ Holds(q) => p = q

\* Whenever no live process holds the lock, one eventually does (a dead holder's lock is reclaimed).
CrashedHolderReclaimed == (\A p \in Procs : ~Holds(p)) ~> (\E p \in Procs : Holds(p))

Init ==
    /\ path = 0
    /\ content = [i \in 1..MaxInodes |-> "none"]
    /\ nextInode = 1
    /\ fd = [p \in Procs |-> 0]
    /\ pc = [p \in Procs |-> "idle"]
    /\ alive = [p \in Procs |-> TRUE]
    /\ crashes = 0

Go(p, from, to) == alive[p] /\ pc[p] = from /\ pc' = [pc EXCEPT ![p] = to]

\* `_read_json_file(lock_path)` returns None and no file exists.
ReadsNoLock(p) ==
    /\ Go(p, "idle", "create") /\ path = 0
    /\ UNCHANGED <<path, content, nextInode, fd, alive, crashes>>

\* `_read_json_file` returns None (empty file) and `lock_path.exists()`.
ReadsEmptyLock(p) ==
    /\ Go(p, "idle", "sawEmpty") /\ path # 0 /\ content[path] = "empty"
    /\ UNCHANGED <<path, content, nextInode, fd, alive, crashes>>

\* A record whose owner is live: return False ("token already in use").
ReadsLiveHolder(p) ==
    /\ Go(p, "idle", "refused") /\ path # 0 /\ content[path] \in Procs /\ alive[content[path]]
    /\ UNCHANGED <<path, content, nextInode, fd, alive, crashes>>

\* `_scoped_lock_record_is_stale` is True: the owner is dead.
ReadsDeadHolder(p) ==
    /\ Go(p, "idle", "sawStale") /\ path # 0 /\ content[path] \in Procs /\ ~alive[content[path]]
    /\ UNCHANGED <<path, content, nextInode, fd, alive, crashes>>

\* `_unlink_quietly(lock_path)`: removes whatever file is at the path now.
UnlinksEmptyLock(p) ==
    /\ Go(p, "sawEmpty", "create")
    /\ path' = 0
    /\ UNCHANGED <<content, nextInode, fd, alive, crashes>>

\* `os.replace(lock_path, tombstone)` then unlink the tombstone: whatever is at the path now.
TombstonesStaleLock(p) ==
    /\ Go(p, "sawStale", "create")
    /\ path' = 0
    /\ UNCHANGED <<content, nextInode, fd, alive, crashes>>

\* `_write_json_excl`: `os.open(O_CREAT|O_EXCL)` makes an empty file.
CreatesLockFile(p) ==
    /\ Go(p, "create", "created") /\ path = 0 /\ nextInode <= MaxInodes
    /\ path' = nextInode
    /\ content' = [content EXCEPT ![nextInode] = "empty"]
    /\ fd' = [fd EXCEPT ![p] = nextInode]
    /\ nextInode' = nextInode + 1
    /\ UNCHANGED <<alive, crashes>>

\* O_EXCL raises FileExistsError: return False.
CreateFindsLock(p) ==
    /\ Go(p, "create", "refused") /\ path # 0
    /\ UNCHANGED <<path, content, nextInode, fd, alive, crashes>>

\* `json.dump(record, handle)` into the inode it opened; `acquire_scoped_lock` returns True.
WritesRecord(p) ==
    /\ Go(p, "created", "holds")
    /\ content' = [content EXCEPT ![fd[p]] = p]
    /\ UNCHANGED <<path, nextInode, fd, alive, crashes>>

\* The adapter's reconnect loop tries again.
RefusedRetries(p) ==
    /\ Go(p, "refused", "idle")
    /\ UNCHANGED <<path, content, nextInode, fd, alive, crashes>>

\* SIGKILL, OOM, container kill: the file stays as it is.
Crashes(p) ==
    /\ alive[p] /\ crashes = 0
    /\ alive' = [alive EXCEPT ![p] = FALSE]
    /\ crashes' = 1
    /\ UNCHANGED <<path, content, nextInode, fd, pc>>

HolderServes(p) ==
    /\ Holds(p)
    /\ UNCHANGED vars

Step(p) ==
    \/ ReadsNoLock(p) \/ ReadsEmptyLock(p) \/ ReadsLiveHolder(p) \/ ReadsDeadHolder(p)
    \/ UnlinksEmptyLock(p) \/ TombstonesStaleLock(p)
    \/ CreatesLockFile(p) \/ CreateFindsLock(p) \/ WritesRecord(p)
    \/ RefusedRetries(p)

Next ==
    \E p \in Procs :
        \/ Step(p)
        \/ Crashes(p)
        \/ HolderServes(p)

Spec == Init /\ [][Next]_vars

FairSpec == Spec /\ \A p \in Procs : WF_vars(Step(p))
=============================================================================
