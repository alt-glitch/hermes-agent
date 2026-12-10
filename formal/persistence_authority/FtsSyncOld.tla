---------------------------- MODULE FtsSyncOld ----------------------------
(***************************************************************************)
(* The trigram FTS index of state.db as the baseline (770108ef16) keeps it. *)
(*                                                                         *)
(* messages_fts_trigram is an external-content FTS5 table over the view    *)
(* messages_fts_trigram_src, which JOINs sessions: a message row belongs   *)
(* in the index only while its session's source is not cron/subagent and  *)
(* its model_config carries no _delegate_from marker                       *)
(* (persistence/sqlite/_schema_ddl.py:881-902). Every sync trigger is ON   *)
(* messages (:912-958); nothing fires when a sessions row changes. The     *)
(* model holds one session (inScope = its rows are in the view) and two    *)
(* non-tool message rows of that session.                                  *)
(***************************************************************************)
EXTENDS Naturals

CONSTANTS Rows      \* message ids; AUTOINCREMENT, so an id is never reused

VARIABLES
    inScope,        \* the session's columns put its rows in messages_fts_trigram_src
    live,           \* message rows present in `messages`
    born,           \* ids ever inserted
    idx,            \* rowids the trigram index holds (messages_fts_trigram_docsize)
    attached        \* sync triggers installed; FALSE once _enter_fts_fail_open dropped them

vars == <<inScope, live, born, idx, attached>>

\* The rows messages_fts_trigram_src returns.
Projection == IF inScope THEN live ELSE {}

\* What a trigram-routed (CJK) search returns for a query every row matches:
\* MATCH joined to messages while the index is attached; the canonical LIKE scan
\* (_search_messages_stale, search.py:722-731) once FTS is detached.
SearchHits == IF attached THEN idx \cap live ELSE live

TypeOK ==
    /\ inScope \in BOOLEAN
    /\ live \subseteq Rows /\ born \subseteq Rows /\ idx \subseteq Rows
    /\ live \subseteq born
    /\ attached \in BOOLEAN

\* While the index serves search, a search returns exactly the projection's rows.
SearchMatchesProjection == SearchHits = Projection

\* No canonical write ever trips index corruption and detaches FTS for the profile.
WritesKeepIndexAttached == attached

\* The session starts out of scope: a delegate child (model_config._delegate_from) or a cron row.
Init ==
    /\ inScope = FALSE
    /\ live = {} /\ born = {} /\ idx = {}
    /\ attached = TRUE

\* messages.append -> INSERT INTO messages; messages_fts_trigram_insert indexes the row
\* when the view selects it at that moment.
MessageAppended(r) ==
    /\ r \notin born
    /\ born' = born \cup {r}
    /\ live' = live \cup {r}
    /\ idx' = IF attached /\ inScope THEN idx \cup {r} ELSE idx
    /\ UNCHANGED <<inScope, attached>>

\* DELETE FROM messages (sessions.delete, rewind, prune). messages_fts_trigram_delete
\* is gated on the view predicate evaluated NOW; an FTS5 external-content 'delete' of a
\* rowid the index does not hold raises SQLITE_CORRUPT_VTAB, and _execute_write
\* (_holder.py:1043-1055) answers with _enter_fts_fail_open (_schema.py:1692-1748):
\* fts_stale=1, every FTS trigger dropped, the delete replayed without them.
MessageDeleted(r) ==
    /\ r \in live
    /\ live' = live \ {r}
    /\ IF attached /\ inScope
         THEN IF r \in idx
                THEN idx' = idx \ {r} /\ attached' = TRUE
                ELSE idx' = idx /\ attached' = FALSE
         ELSE UNCHANGED <<idx, attached>>
    /\ UNCHANGED <<inScope, born>>

\* UPDATE sessions SET model_config / source: replace_session_config, patch_model_config,
\* bind_legacy_target, the v35 json_set. No trigger watches sessions.
SessionScopeChanged ==
    /\ inScope' = ~inScope
    /\ UNCHANGED <<live, born, idx, attached>>

Next ==
    \/ \E r \in Rows : MessageAppended(r)
    \/ \E r \in Rows : MessageDeleted(r)
    \/ SessionScopeChanged

Spec == Init /\ [][Next]_vars
=============================================================================
