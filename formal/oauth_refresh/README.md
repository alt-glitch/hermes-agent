# oauth_refresh: a rotating OAuth grant and pool status across processes

Bug classes: OAUTH-SINGLE-USE-REFRESH and POOL-STATE-MERGE (`bugclasses/config-auth-providers.md`);
CFG-LOST-UPDATE is the same whole-snapshot write-back shape; PROFILE-SCOPE-ENV only as far as
profiles share one grant (they take the owner's lock, so they are the "processes" here).

## Invariant

OAUTH-SINGLE-USE-REFRESH (`OAuthRefreshOld.tla`, `OAuthRefreshNew.tla`):

- `AtMostOnePost`: every refresh token reaches the token endpoint at most once, across all
  processes and profiles.
- `NoSpentPairServed`: whenever no process holds the lock, every copy of the grant a reader adopts
  holds the pair the server accepts, or the store says the login needs a fresh sign-in.
- `CommittedRotationKept`: once a rotated pair is committed, every copy a reader adopts holds it.

POOL-STATE-MERGE (`PoolStatusOld.tla`, `PoolStatusNew.tla`):

- `LastActionWins`: the last acknowledged status change on a pool entry (mark exhausted, reset)
  is what auth.json holds, whichever process's stale pool made it; a remove is final.

Not an invariant, a stated limit: `NoLoginLostToRefresh` (no refresh ever costs the user the
login) holds in both designs only while no process dies between the POST and the commit.

## Harm

- `AtMostOnePost`: a process killed (Ctrl-C, OOM, `kill`) after the token endpoint answered but
  before the commit leaves the spent token on disk; the next process sends it again, gets
  `refresh_token_reused`, and the login is quarantined ("re-run hermes auth add"). The baseline
  itself records that OpenAI revokes the whole token family on such a reuse
  (`hermes_cli/auth_codex.py:214-218`).
- `NoSpentPairServed`: in that window every reader (chat path, credential pool, status) adopts a
  pair the server already rotated, with nothing telling it the pair is dead.
- `CommittedRotationKept`: a rotation that DID reach disk is thrown away. The pool path writes the
  new pair to the pool row, then to the singleton in a second write; a crash between the two
  leaves the singleton spent, the chat path resends it, the next `load_pool` copies it over the
  good row, and its refresh quarantines the login while the server still accepts the new pair.
- `LastActionWins`: `hermes auth reset` prints "Reset status on ..." but auth.json keeps the
  credential exhausted, so every session keeps skipping it until the cooldown runs out (an hour
  for a 402, `agent/credential_pool.py:138`; a Codex quota window's `last_error_reset_at` can be
  days). In the CLI the window is `load_pool` to `reset_status` in `auth_reset_command`; any
  long-lived pool that persists a status-cleared row has it.

## Old code ↔ actions

All paths are in the baseline at 770108ef16.

| TLA+ action | Old code | What it does |
|---|---|---|
| `ChatPathLocksAndRereads` | `hermes_cli/auth_codex.py:resolve_codex_runtime_credentials` (643, refresh at 765) → `_refresh_codex_auth_tokens` (556, flock 567) | `_provider_state_transaction` takes the auth-store flock and re-reads the singleton `providers.openai-codex.tokens` |
| `PoolPathLocksAndRereads` | `agent/credential_pool.py:_refresh_entry` (1445, flock 1462, re-read 1464); `agent/credential_pool_selection.py:_refresh_locked` (91) | the pool takes the flock, re-reads the auth store and its pool row |
| `PoolLoadReseedsRow` | `credential_pool.py:load_pool` (2781, seed 2816, persist 2844) → `_seed_tokens_singleton` (2520, upsert 2540) → `_upsert_entry` (2236) | a fresh pool copies the singleton's pair over the `device_code` row and writes it |
| `Posts` | `hermes_cli/auth_codex.py:refresh_codex_oauth_pure` (516, POST 527) | the token endpoint; single use |
| `ChatPathCommits` | `auth_codex.py:_refresh_codex_auth_tokens` 597 → `_save_codex_tokens` (208, one `_save_auth_store` at 248) | singleton and pool rows in ONE write, flock released |
| `PoolPathSavesRow` | `credential_pool.py:_commit_rotation` (1667, `_persist` 1675) → `hermes_cli/auth.py:write_credential_pool` (1072, save 1112) | write 1: the pool row |
| `PoolPathSyncsSingleton` | `_commit_rotation` 1679 → `_sync_device_code_entry_to_auth_store` (1376, save 1414) | write 2: the singleton (it also swallows any error, 1415) |
| `RefreshRejected` | chat: `auth_codex.py` 769 (memo), 776 (pool fallback); pool: `credential_pool.py:_recover_failed_refresh` (1683, quarantine 1754) | the endpoint refuses; the pool path clears the login |
| `ProcessCrashes` | `hermes_cli/auth.py:_file_lock` (640, flock 672) | a dead holder's flock is released by the kernel |
| `MarksExhausted` | `credential_pool.py:mark_exhausted_and_rotate` (2068) → `_mark_failed_entry` (2075) → `_mark_exhausted` (1145) → `_adopt` (1100) → `_persist` (1084) | in-memory mark, then the persist below |
| `ResetsStatus` | `agent/credential_pool_admin.py:reset_status` (27, `_cleared_status_copy` 12, persist 35); caller `hermes_cli/auth_commands.py:auth_reset_command` 718-726 | in-memory reset with `status_cleared_at`, persist with `status_cleared_ids` |
| `Removes` | `credential_pool_admin.py:remove_index` (61) | persist with `removed_ids` |
| `Reloads` | `credential_pool.py:load_pool` (2781) | a fresh copy of the store |
| (inside every persist) | `_persist` 1092 → `credential_pool_selection.py:_store_synced` (71) → `_adopt_store_rows` (291) → `_reconciled` (559, 567-573) → `hermes_cli/auth.py:_merge_disk_cooldown_state` (1021, 1049-1063); then `write_credential_pool` (1072) → `_merge_pool_row_generation` (983, a status-cleared row skips the merge at 999) | sync the snapshot by per-field recency, write the whole snapshot back |

Why `PoolStatusOld` breaks: `_merge_disk_cooldown_state` lets a reset win only when the reset is on
the DISK side (1049). A reset made in memory has `last_status_at = None` (epoch 0), so `_reconciled`
in the pre-write sync (`_store_synced`) adopts the peer's older exhaustion over it (1056-1063,
`with_disk_status` copies `status_cleared_at` back to None too), and the write then skips the merge
for the status-cleared id and saves the exhausted copy. `reset_status` still returns its local
cleared copy.

Refresh path chosen: Codex. One POST endpoint, the grant lives in auth.json (no external CLI file
such as Anthropic's `~/.claude/.credentials.json`), expiry is read from the JWT locally, and both
refresh paths (chat singleton and pool row) are reachable with a single function call each. Nous
needs a second HTTP call (agent-key mint) and a third store (`shared/nous_auth.json`).

## Bounds

`OAuthRefresh*`: `Proc = {A, B}`, `MaxGen = 2`, `MaxCrashes = 1` (0 in the `_NoCrash` cfgs), each
process refreshes once. `PoolStatus*`: `Proc = {A, B}`, one entry, `MaxTime = 3` (old, logical
clock) or `MaxVer = 3` (new, row versions). End states have labeled no-ops (`Finished`, `Idle`).
`formal/run.sh oauth_refresh`:

```
ok    oauth_refresh            OAuthRefreshOld=fail:AtMostOnePost (139 states); OAuthRefreshOld_Spent=fail:NoSpentPairServed (101 states); OAuthRefreshOld_Copies=fail:CommittedRotationKept (125 states); OAuthRefreshOld_NoCrash=pass (43 states); OAuthRefreshNew=pass (29 states); OAuthRefreshNew_NoCrash=pass (13 states); OAuthRefreshNew_Limit=fail:NoLoginLostToRefresh (25 states); PoolStatusOld=fail:LastActionWins (127 states); PoolStatusNew=pass (74 states) 4s
```

(State counts of failing runs vary by a few with `-workers auto`; TLC stops at the first
violation it meets.)

## Left out

- OAuth: without a crash the old code keeps all three invariants (`OAuthRefreshOld_NoCrash=pass`):
  both refresh paths hold the flock across re-read, POST and commit. The model has no stale
  in-memory pool adoption rules (`singleton_predates_entry`, `_persisted_token_pairs`, the
  "own save failed" guard at `credential_pool.py:1236`), no unlocked readers (`load_pool`'s
  first read), no `_post_outside_pool_lock` deferral, no early-reopen quota probe
  (`_refresh_cooling_codex_grant`, `_rotate_expired_codex_pool_entry`), no `manual:device_code`
  rows, no root write-through for borrowing profiles (they take root's lock too:
  `_pool_owner_lock` 800, `_provider_state_transaction` 827), no xAI/Anthropic/Nous variants, no
  re-login. A failed second write (disk full; `_sync_device_code_entry_to_auth_store` swallows
  it at 1415) reaches the same state as the crash in `OAuthRefreshOld_Copies` without a crash;
  not replayed.
- Pool: one entry; no model cooldowns, no `dead` status, no token rotation on the row, no cooldown
  expiry (the 402 cooldown binds for the whole run), no round-robin counters, no borrowed rows.
  Add is not modeled: a new id is merged back by `write_credential_pool` (1107-1110).

## Old design counterexample

TLC: `Invariant AtMostOnePost is violated` (5 steps), `NoSpentPairServed` (3), `CommittedRotationKept`
(4), `LastActionWins` (2). From `chart-old/*/report.md`:

AtMostOnePost (`chart-old/OAuthRefreshOld`):
1. A's chat path (`resolve_codex_runtime_credentials`) takes the flock and re-reads the singleton.
2. A POSTs rt-0; the server rotates to rt-1.
3. A dies holding the flock; the store still holds rt-0.
4. B's chat path takes the flock and re-reads the singleton: rt-0.
5. B POSTs rt-0 again; the server refuses (`refresh_token_reused`).

NoSpentPairServed (`chart-old/OAuthRefreshOld_Spent`): steps 1-3 above; the flock is free and the
store serves rt-0, which the server no longer accepts, with no sign-in-again marker.

CommittedRotationKept (`chart-old/OAuthRefreshOld_Copies`):
1. A's pool (`_refresh_entry`) takes the flock and re-reads the row.
2. A POSTs rt-0; the server rotates to rt-1.
3. `_commit_rotation` saves the pool row (rt-1).
4. A dies before `_sync_device_code_entry_to_auth_store`: the row holds rt-1, the singleton rt-0.

LastActionWins (`chart-old/PoolStatusOld`):
1. A `mark_exhausted_and_rotate(status_code=402, credential_id="e1")`: auth.json e1 exhausted.
2. B (loaded before step 1) `reset_status("e1")`: returns the cleared entry; auth.json e1 stays
   exhausted.

## Replay on the real old code

```
V=/home/dev/workspaces/_refs/baseline-home/installs/d556304942465951/environments/7157f3a74a714911bda81c415b8b479c/venv/bin
BENCH_HOME=/home/dev/workspaces/_refs/tmp/formal/oauth_refresh/home-$RANDOM \
  /home/dev/workspaces/_refs/b.sh $V/python /home/dev/workspaces/_refs/wt/formal/formal/oauth_refresh/replay_old.py
```

Each TLC process is a real child process on one HERMES_HOME, stepped in the trace's order; they
call the real `resolve_codex_runtime_credentials`, `load_pool`, `select`,
`mark_exhausted_and_rotate`, `reset_status`. Patched: the Codex token endpoint
(`auth_codex._codex_http_client` gets an `httpx.MockTransport` whose fake OAuth server keeps its
state in a file and accepts each refresh token once, answering a reuse with OpenAI's 401
`refresh_token_reused`), the crash points (`os._exit(137)` right after `refresh_codex_oauth_pure`
returns, or on entry to `_sync_device_code_entry_to_auth_store`), and `HOME`/`CODEX_HOME` (scratch,
so no real `~/.hermes` or `~/.codex` is read). Output (trimmed):

```
OAuthRefreshOld (AtMostOnePost) and OAuthRefreshOld_Spent (NoSpentPairServed): chat path, crash after POST
  0. auth.json singleton refresh_token=rt-0, pool rows=[], sign-in-again marker=False; server accepts rt-0, POSTs per token {}
  1-3. A: resolve_codex_runtime_credentials() takes the flock, re-reads the expired singleton, POSTs rt-0; the server rotates; A dies before _save_codex_tokens
     process dies: refresh_codex_oauth_pure returned; before any commit (spent rt-0, server returned rt-1)
     exit status 137; the kernel releases the auth.json flock
     auth.json singleton refresh_token=rt-0, pool rows=[], sign-in-again marker=False; server accepts rt-1, POSTs per token {'rt-0': 1}
  4-5. B: resolve_codex_runtime_credentials() takes the flock, re-reads the singleton, POSTs it
     -> AuthError refresh_token_reused: Codex refresh token was already consumed by another client ...
     auth.json singleton refresh_token=rt-0, pool rows=[], sign-in-again marker=False; server accepts rt-1, POSTs per token {'rt-0': 2}

OAuthRefreshOld_Copies (CommittedRotationKept): pool path, crash between the row save and the singleton sync
  0. auth.json singleton refresh_token=rt-0, pool rows=[], sign-in-again marker=False; server accepts rt-0, POSTs per token {}
  1-4. A: load_pool(openai-codex).select(): _refresh_entry takes the flock, re-reads the row, POSTs rt-0; _commit_rotation saves the row; A dies before the singleton sync
     process dies: _commit_rotation: row persisted; entering _sync_device_code_entry_to_auth_store (row holds rt-1)
     exit status 137; the kernel releases the auth.json flock
     auth.json singleton refresh_token=rt-0, pool rows=['rt-1'], sign-in-again marker=False; server accepts rt-1, POSTs per token {'rt-0': 1}
  afterwards (the next process):
  5. B: resolve_codex_runtime_credentials() POSTs the singleton's rt-0 again, is refused, falls back to the pool row
     -> ok=True {'source': 'credential_pool'}
     auth.json singleton refresh_token=rt-0, pool rows=['rt-1'], sign-in-again marker=False; server accepts rt-1, POSTs per token {'rt-0': 2}
  6. C: load_pool(openai-codex): _seed_tokens_singleton copies the singleton over the row
     auth.json singleton refresh_token=rt-0, pool rows=['rt-0'], sign-in-again marker=False; server accepts rt-1, POSTs per token {'rt-0': 2}
  7. C: select() refreshes the row: POSTs rt-0, refused, _recover_failed_refresh quarantines the login
     -> ok=False {'refresh_token': None}
     auth.json singleton refresh_token=None, pool rows=[], sign-in-again marker=True; server accepts rt-1, POSTs per token {'rt-0': 3}

PoolStatusOld (LastActionWins): two processes with loaded pools
  0. A and B: load_pool(openrouter); auth.json e1 last_status=None status_cleared_at=None
  1. A: mark_exhausted_and_rotate(status_code=402, credential_id='e1')
     auth.json e1 last_status=exhausted status_cleared_at=None
  2. B: reset_status('e1') (what `hermes auth reset` calls)
     -> ok=True {'returned_status': None}
     auth.json e1 last_status=exhausted status_cleared_at=None

  reproduced: AtMostOnePost
  reproduced: NoSpentPairServed
  reproduced: CommittedRotationKept
  reproduced: LastActionWins
REPRODUCED: AtMostOnePost NoSpentPairServed CommittedRotationKept LastActionWins
```

Verdict: all four reproduced on the real code. Steps 5-7 of the second scenario are the model's
`Posts`/`RefreshRejected` and `PoolLoadReseedsRow` after the shortest path: at the end the server
still accepts rt-1, and Hermes has deleted it.

## Design rule

OAuth: one grant store per grant, no copies. The chat path, the credential pool, status and the
dashboard name the grant by id and read its one file; nothing else holds its tokens. A refresh is
one critical section under that file's `FileLock`: re-read, `atomic_write` an intent record
("RT_g is being spent"), POST, `atomic_write` the new pair with the intent cleared, release.
Everyone else only reads. `OAuthRefreshNew.tla` encodes it as `LocksAndWritesIntent`, `Posts`,
`Commits` (one write), and `single == grant`, `row == grant` (both readers see the one store).

A crash between POST and commit, honestly: the server has rotated, the store has not, and the new
pair died with the process. No client design gets it back. The next holder of the lock finds the
intent (a live holder would still hold the lock, so an intent on file means its writer died) and
does NOT POST: it records "sign in again" (`LocksAndFindsIntent`, `DeclaresSignInAgain`). So the
new design promises `AtMostOnePost`, `NoSpentPairServed` and `CommittedRotationKept` even with
crashes (`OAuthRefreshNew=pass`); it cannot promise `NoLoginLostToRefresh`
(`OAuthRefreshNew_Limit=fail` after lock, intent, POST, crash; `OAuthRefreshNew_NoCrash=pass`).
The price of at-most-once: a crash after the intent write but before the request left the machine
also ends in "sign in again", where the old code's resend would have worked. A provider with a
reuse grace window could relax this to one retry; the baseline treats every Codex reuse as
terminal (`hermes_cli/auth_codex.py:502-512`).

Pool status: the store keeps one row per entry with a version; a status change is an operation
(mark, reset, remove), applied under the store's `FileLock` to the row the store just re-read
(compare-and-set on that version), then `atomic_write`; the process adopts the row the store
returns. In-memory pools are read caches for picking a credential and never write a snapshot
back, so there is no recency merge to get wrong. `PoolStatusNew.tla` encodes it as `Apply` on the
current `store` row; `view` is never written back.

ARCHITECTURE.md maps: `FileLock` and `atomic_write` (`hermes_core.fs`); the pool rule is the
`ConfigStore.update` rule ("writes only the keys it changed, under FileLock") applied to pool rows.
ARCHITECTURE.md must add an auth store element beside `ConfigStore`: a `GrantStore` (one file per
grant, keyed under the owning `Home`; `refresh(grant_id, post)` is its only writer, with the
intent record and the sign-in-again verdict) and a `PoolStore` (per-row `apply(entry_id, op)` with
a version); a profile that borrows a grant reads the owner's `GrantStore`, never a copy.

## New design chart

`chart/OAuthRefresh/chart.mmd` (`OAuthRefreshNew.cfg`, 29 states):

```mermaid
---
title: "Rotating OAuth grant and pool status across processes"
---
stateDiagram-v2
  s0: store holds the live pair
  s1: lock held, intent on file, POST next
  s2: holder died: intent left on file
  s3: lock held, POST answered, commit next
  s4: lock held, an intent left by a dead holder found
  s5: store says sign in again
  [*] --> s0
  s0 --> s1: a process takes the lock and writes the intent
  s1 --> s2: a process dies holding the lock
  s1 --> s3: a process POSTs the live token#59; the server rotates
  s2 --> s4: a process takes the lock and finds an intent
  s3 --> s2: a process dies holding the lock
  s3 --> s0: a process writes the new pair, clears the intent
  s4 --> s5: a process records "sign in again", no POST
```

`chart/PoolStatus/chart.mmd` (`PoolStatusNew.cfg`, 74 states):

```mermaid
---
title: "Rotating OAuth grant and pool status across processes"
---
stateDiagram-v2
  s0: auth.json: e1 ok
  s1: auth.json: e1 removed
  s2: auth.json: e1 exhausted
  [*] --> s0
  s0 --> s1: a process removes e1
  s0 --> s2: a process marks e1 exhausted (402)
  s2 --> s1: a process removes e1
  s2 --> s0: a process resets e1
```

Hidden steps: only the end-state no-ops `Finished` and `Idle`. Steps that stay inside one label are
not drawn: a process reloading its cache, a mark of an exhausted entry, a reset of an ok one, a
mark or reset after a remove ("no such credential"). `chart/OAuthRefreshLimit/` draws the limit
run (same graph; its report holds the 3-step lock, POST, crash path).

## Property test

- OAUTH-SINGLE-USE-REFRESH: Hypothesis `RuleBasedStateMachine` against the rewrite's `GrantStore`
  with a fake OAuth server outside the process (each refresh token valid once, a reuse is
  recorded): N real worker processes on one temp `HERMES_HOME` run the chat-path resolve, a pool
  pick, `hermes auth refresh`, a 401 recovery, with SIGKILL at generated points (after the intent
  write, after the POST, mid-commit) and an injected save failure. After every rule: no token was
  POSTed twice; with no lock held, the grant is the server's live pair or carries the
  sign-in-again verdict; a committed generation is never replaced by an older one.
- POOL-STATE-MERGE: Hypothesis `RuleBasedStateMachine` with a bundle of pool views (separate
  processes or store handles) over one temp store; rules mark, reset, remove, add, reload on a
  random view; model = last acknowledged action per entry; after every rule the store's status
  equals the model and a removed id stays gone.

## Coverage

Baseline 770108ef16: `hermes_cli/auth_codex.py:resolve_codex_runtime_credentials`,
`_refresh_codex_auth_tokens`, `refresh_codex_oauth_pure`, `_save_codex_tokens`,
`_sync_codex_pool_entries`; `agent/credential_pool.py:_refresh_entry`, `_refresh_entry_impl`,
`_post_tokens_refresh`, `_commit_rotation`, `_sync_device_code_entry_to_auth_store`,
`_sync_entry_from_auth_store`, `_sync_entry_from_pool_store`, `_recover_failed_refresh`,
`load_pool`, `_seed_tokens_singleton`, `_upsert_entry`, `mark_exhausted_and_rotate`,
`_mark_failed_entry`, `_mark_exhausted`, `_adopt`, `_persist`;
`agent/credential_pool_selection.py:_refresh_locked`, `_store_synced`, `_adopt_store_rows`,
`_reconciled`; `agent/credential_pool_admin.py:reset_status`, `remove_index`;
`hermes_cli/auth.py:_file_lock`, `_auth_store_lock`, `_provider_state_transaction`,
`write_credential_pool`, `_merge_pool_row_generation`, `_merge_disk_cooldown_state`.

Regenerate (from this directory, `JAVA` and `TLA2TOOLS` as in `formal/run.sh`, `statechart` =
`/home/dev/.claude/skills/statechart/scripts/statechart`):

```
../run.sh oauth_refresh
rm -rf chart chart-old && mkdir chart chart-old
statechart OAuthRefreshNew.tla --config OAuthRefreshNew.cfg --view view.mjs --out chart/OAuthRefresh
statechart OAuthRefreshNew.tla --config OAuthRefreshNew_Limit.cfg --view view.mjs --out chart/OAuthRefreshLimit
statechart PoolStatusNew.tla --config PoolStatusNew.cfg --view view.mjs --out chart/PoolStatus
for c in OAuthRefreshOld OAuthRefreshOld_Spent OAuthRefreshOld_Copies; do
  statechart OAuthRefreshOld.tla --config $c.cfg --view view.mjs --out chart-old/$c; done
statechart PoolStatusOld.tla --config PoolStatusOld.cfg --view view.mjs --out chart-old/PoolStatusOld
```
