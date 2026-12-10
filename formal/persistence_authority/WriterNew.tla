----------------------------- MODULE WriterNew -----------------------------
(***************************************************************************)
(* The same two processes under the layer-1 connection model of           *)
(* ARCHITECTURE.md: one writer connection per process per file, owned by   *)
(* one object; BEGIN IMMEDIATE with bounded retry; SQLITE_BUSY/LOCKED      *)
(* mapped to one typed StoreBusy at that one boundary. A queued write is   *)
(* acknowledged as queued and stays queued until it commits: running out  *)
(* of patience backs the writer off, it never discards the entry. A read  *)
(* that runs out of patience raises StoreBusy; no caller can catch a raw  *)
(* sqlite3 error and turn it into "no rows". Same sibling, same patience, *)
(* same invariants as WriterOld.                                           *)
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

\* Patience spent: the owner keeps the entry at the head of its queue and backs off.
WriterGivesUp ==
    /\ usage = "queued" /\ sibling # "idle"
    /\ wTries = Patience
    /\ wTries' = 0
    /\ UNCHANGED <<sibling, usage, search, rTries>>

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

\* Patience spent: the caller gets StoreBusy.
SearchGivesUp ==
    /\ search = "asked" /\ sibling = "exclusive"
    /\ rTries = Patience
    /\ search' = "busy"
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
