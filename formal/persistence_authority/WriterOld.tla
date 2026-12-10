----------------------------- MODULE WriterOld -----------------------------
(***************************************************************************)
(* Two processes on one state.db as the baseline handles contention. The  *)
(* sibling is any other process on the same file (a VACUUM, a long write,  *)
(* an older build): it holds the write lock (RESERVED / the WAL write      *)
(* lock), or, in DELETE journal mode (network filesystems,                 *)
(* database.journal_mode: delete), an EXCLUSIVE lock that blocks readers.  *)
(* This process has one accepted usage delta (queue_usage returned) and    *)
(* one search in flight. A write retries BEGIN IMMEDIATE until its         *)
(* patience runs out (_holder.py:938-1033); a read waits its busy timeout  *)
(* (_READ_BUSY_TIMEOUT_S, _holder.py:94). Patience = retries before        *)
(* giving up.                                                              *)
(***************************************************************************)
EXTENDS Naturals

CONSTANTS Patience

VARIABLES
    sibling,        \* "idle" | "write" | "exclusive"
    usage,          \* "none" | "queued" | "committed" | "dropped"
    wTries,
    search,         \* "none" | "asked" | "rows" | "empty" | "busy"
    rTries

vars == <<sibling, usage, wTries, search, rTries>>

TypeOK ==
    /\ sibling \in {"idle", "write", "exclusive"}
    /\ usage \in {"none", "queued", "committed", "dropped"}
    /\ wTries \in 0..Patience
    /\ search \in {"none", "asked", "rows", "empty", "busy"}
    /\ rTries \in 0..Patience

\* A write the store accepted is committed or still pending; contention never discards it.
AckedWriteNeverLost == usage # "dropped"

\* A read under another process's lock returns the committed rows or a typed busy, never "nothing".
\* (The store always holds a row the search matches.)
BusyNeverReadsAsEmpty == search # "empty"

Init ==
    /\ sibling = "idle"
    /\ usage = "none" /\ wTries = 0
    /\ search = "none" /\ rTries = 0

SiblingTakesWriteLock ==
    /\ sibling = "idle"
    /\ sibling' = "write"
    /\ UNCHANGED <<usage, wTries, search, rTries>>

SiblingTakesExclusiveLock ==
    /\ sibling \in {"idle", "write"}
    /\ sibling' = "exclusive"
    /\ UNCHANGED <<usage, wTries, search, rTries>>

SiblingReleases ==
    /\ sibling # "idle"
    /\ sibling' = "idle"
    /\ UNCHANGED <<usage, wTries, search, rTries>>

\* usage.queue_usage -> holder.queue_token_counts: appended to the writer thread's queue; the caller is done.
CallerQueuesUsage ==
    /\ usage = "none"
    /\ usage' = "queued"
    /\ UNCHANGED <<sibling, wTries, search, rTries>>

WriterCommits ==
    /\ usage = "queued" /\ sibling = "idle"
    /\ usage' = "committed"
    /\ UNCHANGED <<sibling, wTries, search, rTries>>

WriterHitsBusy ==
    /\ usage = "queued" /\ sibling # "idle"
    /\ wTries < Patience
    /\ wTries' = wTries + 1
    /\ UNCHANGED <<sibling, usage, search, rTries>>

\* _execute_write raises "database is locked (another Hermes process held the state.db write
\* lock ...)"; _apply_token_batch requeues only WriterMutexTimeout and logs-and-drops any other
\* exception (_holder.py:1702-1713).
WriterGivesUp ==
    /\ usage = "queued" /\ sibling # "idle"
    /\ wTries = Patience
    /\ usage' = "dropped"
    /\ UNCHANGED <<sibling, wTries, search, rTries>>

\* search.search_messages
CallerSearches ==
    /\ search = "none"
    /\ search' = "asked"
    /\ UNCHANGED <<sibling, usage, wTries, rTries>>

SearchReads ==
    /\ search = "asked" /\ sibling # "exclusive"
    /\ search' = "rows"
    /\ UNCHANGED <<sibling, usage, wTries, rTries>>

SearchHitsBusy ==
    /\ search = "asked" /\ sibling = "exclusive"
    /\ rTries < Patience
    /\ rTries' = rTries + 1
    /\ UNCHANGED <<sibling, usage, wTries, search>>

\* The MATCH read raises OperationalError("database is locked"), which
\* _search_messages_impl catches as an FTS5 syntax error: `return []` (search.py:815-818).
SearchGivesUp ==
    /\ search = "asked" /\ sibling = "exclusive"
    /\ rTries = Patience
    /\ search' = "empty"
    /\ UNCHANGED <<sibling, usage, wTries, rTries>>

Next ==
    \/ SiblingTakesWriteLock
    \/ SiblingTakesExclusiveLock
    \/ SiblingReleases
    \/ CallerQueuesUsage
    \/ WriterCommits
    \/ WriterHitsBusy
    \/ WriterGivesUp
    \/ CallerSearches
    \/ SearchReads
    \/ SearchHitsBusy
    \/ SearchGivesUp

Spec == Init /\ [][Next]_vars
=============================================================================
