---------------------------- MODULE OAuthRefreshOld ----------------------------
(***************************************************************************)
(* The OLD design (baseline 770108ef16) of a rotating Codex OAuth grant.   *)
(*                                                                         *)
(* One grant lives in two copies inside the profile's auth.json:           *)
(*   single = providers.openai-codex.tokens (the singleton the chat path,  *)
(*            resolve_codex_runtime_credentials, reads)                    *)
(*   row    = credential_pool.openai-codex[device_code] (the pool row the  *)
(*            credential pool refreshes; load_pool re-seeds it from single)*)
(* Both refresh paths hold the auth-store flock across re-read, POST and   *)
(* commit. The chat path commits both copies in one _save_auth_store; the  *)
(* pool path saves the row (_persist) and then syncs the singleton back    *)
(* (_sync_device_code_entry_to_auth_store) in a second write. A process    *)
(* can die while it holds the flock; the kernel then releases the flock.   *)
(* The token endpoint accepts each refresh token exactly once.             *)
(*                                                                         *)
(* A pair is named by its generation g (refresh token RT_g).               *)
(***************************************************************************)
EXTENDS Naturals

CONSTANTS Proc,        \* processes (and profiles: they all take the same flock here)
          MaxGen,      \* highest generation the server can issue
          MaxCrashes   \* crash budget

None == "none"
Gens == 0..MaxGen
Rejected == MaxGen + 1   \* got[p] when the endpoint refused the token

VARIABLES
  live,       \* the generation whose refresh token the server still accepts
  posts,      \* posts[g] = how many times RT_g was POSTed to the token endpoint
  single,     \* generation held by the singleton copy
  row,        \* generation held by the pool-row copy
  committed,  \* ghost: newest generation any commit wrote to the store
  relogin,    \* the store says "sign in again" (tokens cleared by the quarantine)
  lock,       \* holder of the auth-store flock
  pc,         \* per process: where it is in one refresh
  path,       \* per process: chat path or pool path
  rt,         \* per process: the generation it re-read under the flock (and POSTs)
  got,        \* per process: what the endpoint answered
  crashes

vars == <<live, posts, single, row, committed, relogin, lock, pc, path, rt, got, crashes>>

PCs == {"idle", "locked", "posted", "rowSaved", "done", "crashed"}

\* The old store keeps no record of a refresh in flight.
pending == FALSE

TypeOK ==
  /\ live \in Gens
  /\ posts \in [Gens -> 0..2]
  /\ single \in Gens /\ row \in Gens /\ committed \in Gens
  /\ relogin \in BOOLEAN
  /\ lock \in Proc \cup {None}
  /\ pc \in [Proc -> PCs]
  /\ path \in [Proc -> {"none", "chat", "pool"}]
  /\ rt \in [Proc -> Gens]
  /\ got \in [Proc -> Gens \cup {Rejected}]
  /\ crashes \in 0..MaxCrashes

Init ==
  /\ live = 0 /\ posts = [g \in Gens |-> 0]
  /\ single = 0 /\ row = 0 /\ committed = 0 /\ relogin = FALSE
  /\ lock = None
  /\ pc = [p \in Proc |-> "idle"] /\ path = [p \in Proc |-> "none"]
  /\ rt = [p \in Proc |-> 0] /\ got = [p \in Proc |-> 0]
  /\ crashes = 0

(* resolve_codex_runtime_credentials -> _refresh_codex_auth_tokens:        *)
(* _provider_state_transaction takes the flock and re-reads the singleton. *)
ChatPathLocksAndRereads(p) ==
  /\ pc[p] = "idle" /\ lock = None /\ ~relogin
  /\ lock' = p
  /\ pc' = [pc EXCEPT ![p] = "locked"]
  /\ path' = [path EXCEPT ![p] = "chat"]
  /\ rt' = [rt EXCEPT ![p] = single]
  /\ UNCHANGED <<live, posts, single, row, committed, relogin, got, crashes>>

(* CredentialPool._refresh_entry: _refresh_locked takes the flock, then    *)
(* _sync_entry_from_auth_store / _sync_entry_from_pool_store re-read the   *)
(* store; the pool row is the copy the POST spends.                        *)
PoolPathLocksAndRereads(p) ==
  /\ pc[p] = "idle" /\ lock = None /\ ~relogin
  /\ lock' = p
  /\ pc' = [pc EXCEPT ![p] = "locked"]
  /\ path' = [path EXCEPT ![p] = "pool"]
  /\ rt' = [rt EXCEPT ![p] = row]
  /\ UNCHANGED <<live, posts, single, row, committed, relogin, got, crashes>>

(* load_pool -> _seed_tokens_singleton -> _upsert_entry copies the         *)
(* singleton's pair over the device_code row, and _persist writes it.      *)
PoolLoadReseedsRow(p) ==
  /\ pc[p] = "idle" /\ lock = None /\ row # single
  /\ row' = single
  /\ UNCHANGED <<live, posts, single, committed, relogin, lock, pc, path, rt, got, crashes>>

(* refresh_codex_oauth_pure: the token endpoint; a refresh token is good once. *)
Posts(p) ==
  /\ pc[p] = "locked"
  /\ posts' = [posts EXCEPT ![rt[p]] = @ + 1]
  /\ IF rt[p] = live /\ live < MaxGen
       THEN /\ live' = live + 1
            /\ got' = [got EXCEPT ![p] = live + 1]
       ELSE /\ UNCHANGED live
            /\ got' = [got EXCEPT ![p] = Rejected]
  /\ pc' = [pc EXCEPT ![p] = "posted"]
  /\ UNCHANGED <<single, row, committed, relogin, lock, path, rt, crashes>>

(* _refresh_codex_auth_tokens -> _save_codex_tokens(write_through=True):   *)
(* singleton and _sync_codex_pool_entries in one _save_auth_store.         *)
ChatPathCommits(p) ==
  /\ pc[p] = "posted" /\ path[p] = "chat" /\ got[p] # Rejected
  /\ single' = got[p] /\ row' = got[p] /\ committed' = got[p]
  /\ lock' = None
  /\ pc' = [pc EXCEPT ![p] = "done"]
  /\ UNCHANGED <<live, posts, relogin, path, rt, got, crashes>>

(* _commit_rotation -> _persist -> write_credential_pool: the row (write 1). *)
PoolPathSavesRow(p) ==
  /\ pc[p] = "posted" /\ path[p] = "pool" /\ got[p] # Rejected
  /\ row' = got[p] /\ committed' = got[p]
  /\ pc' = [pc EXCEPT ![p] = "rowSaved"]
  /\ UNCHANGED <<live, posts, single, relogin, lock, path, rt, got, crashes>>

(* _commit_rotation -> _sync_device_code_entry_to_auth_store: the singleton *)
(* (write 2, a compare-and-swap that succeeds under the held flock).        *)
PoolPathSyncsSingleton(p) ==
  /\ pc[p] = "rowSaved"
  /\ single' = got[p]
  /\ lock' = None
  /\ pc' = [pc EXCEPT ![p] = "done"]
  /\ UNCHANGED <<live, posts, row, committed, relogin, path, rt, got, crashes>>

(* The endpoint refused the token (refresh_token_reused). Chat path: memo   *)
(* in _TERMINALLY_REJECTED_CODEX_GRANTS, singleton kept (#136151). Pool     *)
(* path: _recover_failed_refresh -> _clear_terminal_tokens_state +          *)
(* _quarantine_sources: the store now says sign in again.                   *)
RefreshRejected(p) ==
  /\ pc[p] = "posted" /\ got[p] = Rejected
  /\ relogin' = (relogin \/ path[p] = "pool")
  /\ lock' = None
  /\ pc' = [pc EXCEPT ![p] = "done"]
  /\ UNCHANGED <<live, posts, single, row, committed, path, rt, got, crashes>>

(* The process dies holding the flock (kill, OOM, Ctrl-C); the kernel frees it. *)
ProcessCrashes(p) ==
  /\ pc[p] \in {"locked", "posted", "rowSaved"} /\ crashes < MaxCrashes
  /\ crashes' = crashes + 1
  /\ lock' = None
  /\ pc' = [pc EXCEPT ![p] = "crashed"]
  /\ UNCHANGED <<live, posts, single, row, committed, relogin, path, rt, got>>

Finished ==
  /\ \A p \in Proc : pc[p] \in {"done", "crashed"} \/ (pc[p] = "idle" /\ relogin /\ row = single)
  /\ UNCHANGED vars

Next ==
  \/ \E p \in Proc :
       \/ ChatPathLocksAndRereads(p) \/ PoolPathLocksAndRereads(p) \/ PoolLoadReseedsRow(p)
       \/ Posts(p) \/ ChatPathCommits(p) \/ PoolPathSavesRow(p) \/ PoolPathSyncsSingleton(p)
       \/ RefreshRejected(p) \/ ProcessCrashes(p)
  \/ Finished

Spec == Init /\ [][Next]_vars

(***************************************************************************)
(* OAUTH-SINGLE-USE-REFRESH                                                *)
(***************************************************************************)
\* Every refresh token reaches the token endpoint at most once.
AtMostOnePost == \A g \in Gens : posts[g] <= 1

\* Whenever no one holds the flock, every copy a reader adopts holds the pair
\* the server accepts, or the store says the login needs a fresh sign-in.
NoSpentPairServed ==
  lock = None => (relogin \/ pending \/ (single = live /\ row = live))

\* Once a rotated pair is committed, every copy a reader adopts holds it.
CommittedRotationKept ==
  lock = None => (single = committed /\ row = committed)

\* The limit (see OAuthRefreshNew): no refresh ever costs the user their login.
NoLoginLostToRefresh ==
  lock = None => (~relogin /\ single = live /\ row = live)
=============================================================================
