---------------------------- MODULE FtsSyncNew ----------------------------
(***************************************************************************)
(* The trigram FTS index under the layer-1 rule of ARCHITECTURE.md: the    *)
(* FTS tables are kept in step by triggers on EVERY table their content    *)
(* depends on. The projection reads sessions.source and                    *)
(* sessions.model_config, so an AFTER UPDATE OF source, model_config ON    *)
(* sessions trigger moves the session's rows out of (or into) the index in *)
(* the same transaction as the UPDATE. (Equivalent: a denormalised         *)
(* messages.search_scope column written by the one writer, which the view  *)
(* reads instead of the JOIN.) Everything else is FtsSyncOld unchanged,    *)
(* including what a 'delete' of an unindexed rowid does, so the pass shows *)
(* that branch is unreachable, not removed.                                *)
(***************************************************************************)
EXTENDS Naturals

CONSTANTS Rows

VARIABLES inScope, live, born, idx, attached

vars == <<inScope, live, born, idx, attached>>

Projection == IF inScope THEN live ELSE {}

SearchHits == IF attached THEN idx \cap live ELSE live

TypeOK ==
    /\ inScope \in BOOLEAN
    /\ live \subseteq Rows /\ born \subseteq Rows /\ idx \subseteq Rows
    /\ live \subseteq born
    /\ attached \in BOOLEAN

SearchMatchesProjection == SearchHits = Projection

WritesKeepIndexAttached == attached

Init ==
    /\ inScope = FALSE
    /\ live = {} /\ born = {} /\ idx = {}
    /\ attached = TRUE

MessageAppended(r) ==
    /\ r \notin born
    /\ born' = born \cup {r}
    /\ live' = live \cup {r}
    /\ idx' = IF attached /\ inScope THEN idx \cup {r} ELSE idx
    /\ UNCHANGED <<inScope, attached>>

MessageDeleted(r) ==
    /\ r \in live
    /\ live' = live \ {r}
    /\ IF attached /\ inScope
         THEN IF r \in idx
                THEN idx' = idx \ {r} /\ attached' = TRUE
                ELSE idx' = idx /\ attached' = FALSE
         ELSE UNCHANGED <<idx, attached>>
    /\ UNCHANGED <<inScope, born>>

\* UPDATE sessions SET source / model_config, and in the same transaction the sessions
\* trigger: 'delete' each of the session's rows the OLD row put in the view (corrupt if
\* one is not indexed), insert each row the NEW row puts in the view.
SessionScopeChanged ==
    /\ inScope' = ~inScope
    /\ IF ~attached
         THEN UNCHANGED <<idx, attached>>
         ELSE IF inScope /\ ~(live \subseteq idx)
                THEN idx' = idx /\ attached' = FALSE
                ELSE /\ idx' = IF inScope' THEN idx \cup live ELSE idx \ live
                     /\ attached' = TRUE
    /\ UNCHANGED <<live, born>>

Next ==
    \/ \E r \in Rows : MessageAppended(r)
    \/ \E r \in Rows : MessageDeleted(r)
    \/ SessionScopeChanged

Spec == Init /\ [][Next]_vars
=============================================================================
