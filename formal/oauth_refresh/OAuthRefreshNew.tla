---------------------------- MODULE OAuthRefreshNew ----------------------------
(***************************************************************************)
(* The NEW design of a rotating OAuth grant.                               *)
(*                                                                         *)
(* One grant store per grant (no copies): the chat path and the credential *)
(* pool both name the grant by id and read its one file. A refresh is one  *)
(* critical section under the grant's FileLock:                            *)
(*   re-read -> atomic_write(intent: RT_g is being spent) -> POST ->       *)
(*   atomic_write(new pair, intent cleared).                               *)
(* Everyone else only reads. A holder that finds an intent left behind     *)
(* knows the previous holder died between POST and commit (a live holder   *)
(* would still hold the lock): it does not POST, it turns the intent into  *)
(* "sign in again". The server has rotated and the new pair died with the  *)
(* process; no design can get it back, so the store says so instead of     *)
(* serving the spent pair.                                                 *)
(***************************************************************************)
EXTENDS Naturals

CONSTANTS Proc, MaxGen, MaxCrashes

None == "none"
Gens == 0..MaxGen
Rejected == MaxGen + 1

VARIABLES
  live,       \* the generation whose refresh token the server still accepts
  posts,      \* posts[g] = how many times RT_g was POSTed
  grant,      \* generation held by the one grant store
  pending,    \* the store's intent record: a refresh of `grant` is in flight
  committed,  \* ghost: newest generation any commit wrote to the store
  relogin,    \* the store says "sign in again"
  lock,       \* holder of the grant's FileLock
  pc, rt, got, crashes

vars == <<live, posts, grant, pending, committed, relogin, lock, pc, rt, got, crashes>>

PCs == {"idle", "intent", "posted", "foundIntent", "done", "crashed"}

\* Every reader (chat path, credential pool) adopts the one store's pair.
single == grant
row == grant

TypeOK ==
  /\ live \in Gens
  /\ posts \in [Gens -> 0..2]
  /\ grant \in Gens /\ committed \in Gens
  /\ pending \in BOOLEAN /\ relogin \in BOOLEAN
  /\ lock \in Proc \cup {None}
  /\ pc \in [Proc -> PCs]
  /\ rt \in [Proc -> Gens]
  /\ got \in [Proc -> Gens \cup {Rejected}]
  /\ crashes \in 0..MaxCrashes

Init ==
  /\ live = 0 /\ posts = [g \in Gens |-> 0]
  /\ grant = 0 /\ pending = FALSE /\ committed = 0 /\ relogin = FALSE
  /\ lock = None
  /\ pc = [p \in Proc |-> "idle"]
  /\ rt = [p \in Proc |-> 0] /\ got = [p \in Proc |-> 0]
  /\ crashes = 0

(* FileLock, re-read; no intent on file: atomic_write the intent.          *)
LocksAndWritesIntent(p) ==
  /\ pc[p] = "idle" /\ lock = None /\ ~relogin /\ ~pending
  /\ lock' = p
  /\ pending' = TRUE
  /\ rt' = [rt EXCEPT ![p] = grant]
  /\ pc' = [pc EXCEPT ![p] = "intent"]
  /\ UNCHANGED <<live, posts, grant, committed, relogin, got, crashes>>

(* FileLock, re-read; an intent is on file, so its writer died mid-refresh. *)
LocksAndFindsIntent(p) ==
  /\ pc[p] = "idle" /\ lock = None /\ ~relogin /\ pending
  /\ lock' = p
  /\ pc' = [pc EXCEPT ![p] = "foundIntent"]
  /\ UNCHANGED <<live, posts, grant, pending, committed, relogin, rt, got, crashes>>

(* atomic_write("sign in again"), release; RT_g is never POSTed again.     *)
DeclaresSignInAgain(p) ==
  /\ pc[p] = "foundIntent"
  /\ relogin' = TRUE /\ pending' = FALSE
  /\ lock' = None
  /\ pc' = [pc EXCEPT ![p] = "done"]
  /\ UNCHANGED <<live, posts, grant, committed, rt, got, crashes>>

(* The token endpoint; a refresh token is good once. *)
Posts(p) ==
  /\ pc[p] = "intent"
  /\ posts' = [posts EXCEPT ![rt[p]] = @ + 1]
  /\ IF rt[p] = live /\ live < MaxGen
       THEN /\ live' = live + 1
            /\ got' = [got EXCEPT ![p] = live + 1]
       ELSE /\ UNCHANGED live
            /\ got' = [got EXCEPT ![p] = Rejected]
  /\ pc' = [pc EXCEPT ![p] = "posted"]
  /\ UNCHANGED <<grant, pending, committed, relogin, lock, rt, crashes>>

(* One atomic_write: the new pair, intent cleared; release. *)
Commits(p) ==
  /\ pc[p] = "posted" /\ got[p] # Rejected
  /\ grant' = got[p] /\ committed' = got[p] /\ pending' = FALSE
  /\ lock' = None
  /\ pc' = [pc EXCEPT ![p] = "done"]
  /\ UNCHANGED <<live, posts, relogin, rt, got, crashes>>

(* The endpoint refused (revoked elsewhere): atomic_write "sign in again". *)
RefreshRejected(p) ==
  /\ pc[p] = "posted" /\ got[p] = Rejected
  /\ relogin' = TRUE /\ pending' = FALSE
  /\ lock' = None
  /\ pc' = [pc EXCEPT ![p] = "done"]
  /\ UNCHANGED <<live, posts, grant, committed, rt, got, crashes>>

(* The process dies holding the FileLock; the kernel frees it. *)
ProcessCrashes(p) ==
  /\ pc[p] \in {"intent", "posted", "foundIntent"} /\ crashes < MaxCrashes
  /\ crashes' = crashes + 1
  /\ lock' = None
  /\ pc' = [pc EXCEPT ![p] = "crashed"]
  /\ UNCHANGED <<live, posts, grant, pending, committed, relogin, rt, got>>

Finished ==
  /\ \A p \in Proc : pc[p] \in {"done", "crashed"} \/ (pc[p] = "idle" /\ relogin)
  /\ UNCHANGED vars

Next ==
  \/ \E p \in Proc :
       \/ LocksAndWritesIntent(p) \/ LocksAndFindsIntent(p) \/ DeclaresSignInAgain(p)
       \/ Posts(p) \/ Commits(p) \/ RefreshRejected(p) \/ ProcessCrashes(p)
  \/ Finished

Spec == Init /\ [][Next]_vars

(***************************************************************************)
(* OAUTH-SINGLE-USE-REFRESH (same names and meaning as OAuthRefreshOld)    *)
(***************************************************************************)
AtMostOnePost == \A g \in Gens : posts[g] <= 1

NoSpentPairServed ==
  lock = None => (relogin \/ pending \/ (single = live /\ row = live))

CommittedRotationKept ==
  lock = None => (single = committed /\ row = committed)

\* The limit, not an invariant of the design: no refresh ever costs the user
\* their login. Holds without crashes; a crash between POST and commit breaks
\* it in every design (OAuthRefreshNew_Limit.cfg is expected to fail).
NoLoginLostToRefresh ==
  lock = None => (~relogin /\ single = live /\ row = live)
=============================================================================
