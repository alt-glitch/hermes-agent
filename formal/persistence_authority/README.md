# persistence_authority: one SQLite store, its FTS index, its repair, its migrations and its writers

Bug classes: C02 (FTS drift), C07 + C18 (repair budget, torn ledger), C04 (backfill lost to the
version stamp), C05 (busy read as empty, accepted write dropped). C08, C14, C16: see Left out.
Report: `notes/bugclasses/sqlite-persistence.md`. Baseline: `hermes-baseline` at 770108ef16.

Four specs, one concern each: `FtsSync*` (a), `Repair*` and `Migration*` (b), `Writer*` (c).

## Invariant

- `SearchMatchesProjection` (FtsSync): while the trigram index serves search, a search returns
  exactly the rows the projection view `messages_fts_trigram_src` holds, after any sequence of
  writes to `messages` or `sessions`.
- `WritesKeepIndexAttached` (FtsSync): no canonical write trips index corruption and detaches FTS.
- `RepairAttemptsBounded` (Repair): automatic repair surgery on one damaged file runs at most
  K = 3 times across restarts, whatever step a crash lands on.
- `StampImpliesBackfilled` (Migration): `schema_version` = N implies every data backfill <= N
  ran to completion on this store.
- `AckedWriteNeverLost` (Writer): a write the store accepted is committed or still pending;
  another process holding the lock never makes the store discard it.
- `BusyNeverReadsAsEmpty` (Writer): a read under another process's lock returns the committed rows
  or a typed busy, never "no rows".

## Harm

- `SearchMatchesProjection`: CJK search silently misses messages (or keeps showing hidden
  subagent rows) after a session's source or delegate marker changes.
- `WritesKeepIndexAttached`: one delete detaches FTS for the whole profile; every search becomes a
  LIKE scan until a rebuild.
- `RepairAttemptsBounded`: a crash loop (watchdog, OOM in VACUUM, disk full) repeats backup +
  scratch copy + VACUUM of a multi-GB file forever, the #86747 disk-filling loop.
- `StampImpliesBackfilled`: a transient disk-full during upgrade loses a lineage repair for good;
  per `_schema.py:1265-1267` the parent's resume walk then opens a subagent transcript.
- `AckedWriteNeverLost`: usage and cost of every API call made while a sibling VACUUMs for over a
  minute vanish from the totals.
- `BusyNeverReadsAsEmpty`: `session_search` and `/api/sessions` say "no matches" while a sibling
  holds the lock; the user concludes the history is gone.

## Old code ↔ actions

Paths are under `persistence/sqlite/` unless they start with `persistence/`.

| TLA+ action | old code | what it does |
|---|---|---|
| FtsSync `MessageAppended` | `_schema_ddl.py` trigger `messages_fts_trigram_insert` (`:912-923`) | indexes the row if the view selects it now |
| FtsSync `MessageDeleted` | trigger `messages_fts_trigram_delete` (`:925-936`); `_holder.py:_execute_write` (`:1043-1055`); `_schema.py:_enter_fts_fail_open` (`:1692-1748`) | 'delete' gated on the view now; an unindexed rowid raises SQLITE_CORRUPT_VTAB, FTS detached (`fts_stale`, triggers dropped), delete replayed |
| FtsSync `SessionScopeChanged` | `conversation/sessions.py:patch_model_config` (`:548-551`), `replace_session_config` (`:543-546`, `_store/sessions.py:676-684`), `authority/_local_migration.py:46` (`SET source`), `_schema.py:1314` (v35) | changes `source` / `model_config._delegate_from`, which the view JOINs (`_schema_ddl.py:881-902`); no trigger on `sessions`. `_schema.py:1038-1042` re-indexes by hand for one writer only |
| Repair `ProcessOpensDamagedStore`, `LedgerSaysExhausted` | `_state/repair.py:repair_state_db_schema` (`:961`, `:978`), `_persistent_repair_attempts_exhausted` (`:386-401`), `_read_repair_ledger` (`:379-383`) | unparsable ledger reads as `{}`, i.e. 0 failures |
| Repair `RepairStarts`, `StrategiesFail` | `_repair_state_db_schema_locked` (`:1050-1124`), `_run_repair_strategies` (`:1216-1238`) | backup, scratch copy, four strategies; live file untouched |
| Repair `LedgerWritten`, `CrashMidLedgerWrite` | `_record_repair_outcome` (`:418-442`), `ledger_path.write_text` (`:440`) | records after surgery; write_text truncates first |
| Repair `CrashDuringSurgery` | `repair_state_db_schema` records only at `:998-999` | a death before that records nothing |
| Migration `StoreOpens` | `_schema.py:_init_schema` (`:1147-1160`) | stamped store skips the chain |
| Migration `BackfillCommits`, `BackfillFaultSwallowed`, `BackfillLockRaised` | `_run_data_migrations` v33/v34 (`:1264-1307`) in `_best_effort_backfill` (`:1196-1208`); autocommit writer (`_holder.py:551`); open retry (`_holder.py:581-606`) | lock re-raised; disk full / I/O error logged at DEBUG and skipped |
| Migration `VersionStamped` | `_schema.py:1347-1348` | `UPDATE schema_version` regardless of what was skipped |
| Writer `CallerQueuesUsage` | `conversation/usage.py:SQLiteUsageRepository.queue_usage` (`:134-136`), `_holder.py:queue_token_counts` (`:1586-1618`) | accepted into the writer thread's queue |
| Writer `WriterHitsBusy`, `WriterCommits` | `_store/usage.py:update_token_counts` (`:125-126`), `_execute_write` (`:938-1033`), `_store/sessions.py:445-446` (60 s patience) | BEGIN IMMEDIATE retried until the deadline |
| Writer `WriterGivesUp` | `_holder.py:_apply_token_batch` (`:1702-1713`) | requeues only `WriterMutexTimeout`; a cross-process "database is locked" is logged and dropped |
| Writer `SearchHitsBusy`, `SearchGivesUp` | `_holder.py:94` (5 s read wait), `_get_read_conn` (`:616-617`, no pool outside WAL), `_store/search.py:_search_messages_impl` (`:815-818`) | the lock error is caught as an FTS5 syntax error: `return []` |
| Writer `Sibling*` | another process on the file (VACUUM, long write, older build) | holds the write lock, or EXCLUSIVE in DELETE journal mode |

## Bounds

| spec / cfg | constants | distinct states (run.sh) |
|---|---|---|
| FtsSyncOld.cfg / _Detach.cfg / FtsSyncNew.cfg | `Rows = {1, 2}`, one session | stops at 28 / 58; new 18 |
| RepairOld.cfg / _SurgeryCrash.cfg / RepairNew.cfg | `K = 3`, `MaxCrashes = 1`, `CrashPoints` {ledger} / {surgery} / both; `CONSTRAINT attempts <= K + 1` | 36 / 26; new 30 |
| MigrationOld.cfg / MigrationNew.cfg | `Steps = 2`, `MaxFaults = 1`, `MaxCrashes = 1` | 53; new 37 |
| WriterOld.cfg / _BusyRead.cfg / WriterNew.cfg | `Patience = 1` (one retry, then give up) | 102 / 96; new 90 |

`formal/run.sh persistence_authority`: `ok`, 11 runs in 21 s. Every new cfg is under 500 states,
so it is also the chart cfg (no `*NewChart.cfg`).

## Left out

- FTS: the base `messages_fts` index (no session JOIN, so not in this class), the deferred-rebuild
  window `(progress, high_water]` (every trigger gates on the same id predicate), role/content
  UPDATEs (the messages UPDATE trigger handles both sides), tool-row truncation. Property test below.
- Repair: healable damage (a success unlinks the ledger and changes the fingerprint), backup
  dedupe and retention (`_MAX_MALFORMED_BACKUPS`), the disk guard, and non-destructiveness: the old
  code already runs strategies on a scratch copy and promotes through SQLite's backup API under an
  exclusive guard (`repair.py:1055-1124`), so a crash at any repair step leaves the committed rows;
  the property test below re-checks that.
- Migration: column reconciliation (C03), the FTS layout stamp, a fault on the stamp itself (it
  raises and the next open reruns), the chunked `message_uid` backfill (own done-marker).
- Writer: SQLite's lock protocol is taken as given (one RESERVED holder). C14 (POSIX `close()`
  drops every lock the process holds) needs file descriptors in the model and no reachable
  violation was found (report: none found); guard: Linux child-process property test (C14 in the
  report). C16 (close vs in-flight, thread affinity) is an in-process thread race the new single
  owner removes; guard: generated thread schedules (C16). C06 (cause from message prose) is a pure
  function, property test in the report.
- C08 (divergent "compression continuation" predicates) has no state-machine face here: the
  divergence is a pure function of one row (`scripts/edge_divergence.py`). Guard: Hypothesis
  session forests where tip, lineage set, listing, delete targets and routing set must all equal one
  Python reference relation over `(parent, child, edge kind)`.

## Old design counterexample

All seven old cfgs fail as expected. Shortest paths (`chart-old/<cfg>/report.md`):

`FtsSyncOld.cfg`, `SearchMatchesProjection` (2 steps): 0. delegate-child session out of search
scope, no messages; 1. a message is appended (not indexed); 2. the session's delegate marker is
removed: in scope, the index misses its row.

`FtsSyncOld_Detach.cfg`, `WritesKeepIndexAttached` (3 steps): the same two, then 3. the message is
deleted: the delete trigger sends 'delete' for a rowid the index never held, FTS detached.

`RepairOld.cfg`, `RepairAttemptsBounded` (14 steps): three passes of (process starts and finds
state.db damaged, backup + scratch copy + strategies start, every strategy fails), the first two
ending in write_text recording 1 then 2 failures, the third dying mid write_text (ledger torn);
14. a fourth process reads the torn ledger as 0 failures and starts surgery 4.

`RepairOld_SurgeryCrash.cfg` (13 steps): pass 1 dies mid-surgery (nothing recorded), passes 2-3
record 1 and 2 failures, pass 4 starts surgery 4. (Raw TLC puts the crash on pass 3, the
statechart rerun on pass 1, both 13 steps; the replay crashes pass 3.)

`MigrationOld.cfg`, `StampImpliesBackfilled` (4 steps): 1. a process opens a v32 store; 2. disk
full on backfill 1: logged at DEBUG, chain goes on; 3. backfill 2 commits; 4. schema_version is
stamped: stamped current, a backfill never ran.

`WriterOld.cfg`, `AckedWriteNeverLost` (4 steps): usage queued (accepted); another process takes
the write lock; BEGIN IMMEDIATE busy, retry; patience spent, delta dropped. (The two first steps
commute; raw TLC prints lock-first, which the replay drives: queue-first is a race the writer thread
wins.)

`WriterOld_BusyRead.cfg`, `BusyNeverReadsAsEmpty` (4 steps): the user searches; another process
takes an exclusive lock; the read waits on the lock; lock timeout read as no matches. (Again the
first two commute; the replay takes the lock first so the read is the one that waits.)

## Replay on the real old code

```
V=/home/dev/workspaces/_refs/baseline-home/installs/d556304942465951/environments/7157f3a74a714911bda81c415b8b479c/venv/bin
BENCH_HOME=/home/dev/workspaces/_refs/tmp/formal/persistence_authority/home-$RANDOM /home/dev/workspaces/_refs/b.sh $V/python /home/dev/workspaces/_refs/wt/formal/formal/persistence_authority/replay_old.py
```

Every case runs in fresh child processes against its own temp `HERMES_HOME`, through the public
store API (`open_persistence`, `sessions.*`, `messages.append`, `search.search_messages`,
`usage.*`) and `repair_state_db_schema`. Patched (true externals only): a crash point (the ledger's
`Path.write_text` truncates, writes 10 bytes and SIGKILLs the process; `_run_repair_strategies`
replaced by a SIGKILL), a full disk (`PRAGMA max_page_count` clamped to the file's size on
state.db connections), and the sibling process (a raw `sqlite3` connection holding `BEGIN
IMMEDIATE` / `BEGIN EXCLUSIVE`, the locks a VACUUM holds, released on cue). The usage case waits
out the real 60 s patience. Output, trimmed (about 100 s):

```
== fts: FtsSyncOld.cfg -> SearchMatchesProjection; FtsSyncOld_Detach.cfg -> WritesKeepIndexAttached
  Init: sessions.create(source='cli', model_config={'_delegate_from': 'parent'})
  step 1 MessageAppended(1): messages.append('夜间报告已经完成') -> view=[] index=[]
  step 2 SessionScopeChanged: sessions.patch_model_config(_delegate_from=None) -> view=[1] index=[]
         search.search_messages('报告已经') -> [] while the projection holds [1]
  step 3 MessageDeleted(1): sessions.delete -> logged ['state.db FTS indexes remain corrupt (database disk image is malformed); ...']
         state_meta fts_stale=[('1',)] FTS triggers left=[]
   SearchMatchesProjection (FtsSyncOld.cfg): reproduced
   WritesKeepIndexAttached (FtsSyncOld_Detach.cfg): reproduced
== migration: MigrationOld.cfg -> StampImpliesBackfilled
  Init: a store left by the v32 release -> schema_version=32 v33_rows_pending=400 v34_rows_pending=1
  step 1 StoreOpens: open_persistence(eager=True) on a disk with no free space beyond the file
  step 2 BackfillFaultSwallowed: v33 UPDATE (400 rows grow, needs new pages) -> logged ['v33 data migration skipped: database or disk is full']
  step 3 BackfillCommits: v34 UPDATE (one row, grows in place) commits
  step 4 VersionStamped: UPDATE schema_version; after this open: schema_version=35 v33_rows_pending=400 v34_rows_pending=0
  next open, disk free again: open_persistence(eager=True) -> schema_version=35 v33_rows_pending=400 v34_rows_pending=0 migrations logged []
   StampImpliesBackfilled (MigrationOld.cfg): reproduced
== repair: RepairOld.cfg -> RepairAttemptsBounded
  Init: state.db with 300 messages, leaf page 91 of `messages` overwritten (damage no strategy heals)
  process start 1 (ProcessOpensDamagedStore, RepairStarts, StrategiesFail, LedgerWritten): repair_state_db_schema(state.db)
         repaired=False surgery ran=True error='database disk image is malformed'
         ledger now {..., "failed_attempts": 1, ...}
  process start 2 (ProcessOpensDamagedStore, RepairStarts, StrategiesFail, LedgerWritten): repair_state_db_schema(state.db)
         repaired=False surgery ran=True error='database disk image is malformed'
         ledger now {..., "failed_attempts": 2, ...}
  process start 3 (ProcessOpensDamagedStore, RepairStarts, StrategiesFail, CrashMidLedgerWrite): repair_state_db_schema(state.db)
         surgery ran: True; Path.write_text truncated the ledger, wrote '{"fingerpr', process dies
  process start 4 (ProcessOpensDamagedStore, RepairStarts): repair_state_db_schema(state.db)
         repaired=False surgery ran=True error='database disk image is malformed'
         ledger now {..., "failed_attempts": 1, ...}
  surgeries run on one unchanged damaged file: 4 (budget _MAX_PERSISTENT_REPAIR_ATTEMPTS = 3)
   RepairAttemptsBounded (RepairOld.cfg): reproduced
== repair-surgery: RepairOld_SurgeryCrash.cfg -> RepairAttemptsBounded
  Init and process starts 1-2 as above: failed_attempts 1, then 2
  process start 3 (ProcessOpensDamagedStore, RepairStarts, CrashDuringSurgery): repair_state_db_schema(state.db)
         scratch copy staged, strategies starting: process dies
  process start 4 (ProcessOpensDamagedStore, RepairStarts): repair_state_db_schema(state.db)
         repaired=False surgery ran=True error='database disk image is malformed'
         ledger now {..., "failed_attempts": 3, ...}
  surgeries run on one unchanged damaged file: 4 (budget _MAX_PERSISTENT_REPAIR_ATTEMPTS = 3)
   RepairAttemptsBounded (RepairOld_SurgeryCrash.cfg): reproduced
== busy-read: WriterOld_BusyRead.cfg -> BusyNeverReadsAsEmpty
  Init: journal_mode=delete (database.journal_mode: delete), one message 'deploy the staging cluster'
  step 1 SiblingTakesExclusiveLock: another process holds BEGIN EXCLUSIVE on state.db
  step 2 CallerSearches: search.search_messages('staging')
  step 3-4 SearchHitsBusy, SearchGivesUp: returned [] after 10.1s (read busy timeout 5s)
  sibling released: the same search -> [1]
   BusyNeverReadsAsEmpty (WriterOld_BusyRead.cfg): reproduced
== usage: WriterOld.cfg -> AckedWriteNeverLost
  Init: one API call accounted, sessions.api_call_count=1
  step 1 SiblingTakesWriteLock: another process holds BEGIN IMMEDIATE (the WAL write lock)
  step 2 CallerQueuesUsage: usage.queue_usage(api_call_count=1) returned; the delta is accepted
  step 3 WriterHitsBusy: the token writer retried BEGIN IMMEDIATE for 61s
  step 4 WriterGivesUp: logged ['async token accounting: apply failed (session=s1): database is locked (another Hermes process held the state.db write lock for over 60s ...)']
  sibling released: usage.flush_usage() -> True; sessions.api_call_count=1 (2 calls were accepted)
   AckedWriteNeverLost (WriterOld.cfg): reproduced
REPRODUCED: SearchMatchesProjection, WritesKeepIndexAttached, StampImpliesBackfilled,
  RepairAttemptsBounded (x2), BusyNeverReadsAsEmpty, AckedWriteNeverLost
```

Verdict: all seven counterexamples reproduced on the real baseline code.

## Design rule

- (a) Index membership is a function of columns the sync triggers watch. `FtsSyncNew` adds the
  `AFTER UPDATE OF source, model_config ON sessions` trigger to `SessionScopeChanged`: the same
  transaction removes the session's rows from the index (or adds them), so `idx = view` after
  every commit and 'delete' is only ever sent for an indexed row. Preferred build: a denormalised
  `messages.search_scope` column written by the single writer, read by the view instead of the
  JOIN. Maps to ARCHITECTURE.md layer 1, "FTS tables kept in step by triggers on every table their
  content depends on"; add there: "a projection never reads a table without its own sync trigger".
- (b) Claim before you spend, in a write that cannot tear; derive the version from per-step
  markers. `RepairNew` writes `failed_attempts + 1` with `atomic_write` before any backup or
  scratch copy and reads an unreadable ledger as exhausted; `MigrationNew` commits each backfill
  with its own done-marker in one transaction, a failure ends the chain with the step pending, and
  `schema_version` is written only when every marker exists. Maps to `hermes.core.fs.atomic_write`;
  ARCHITECTURE.md layer 1 must add both rules (it names neither repair nor migration today).
- (c) Busy is one typed outcome at one boundary, and an accepted write leaves only by committing.
  `WriterNew`: patience spent backs the queued write off and keeps it queued; a read raises
  `StoreBusy`. Maps to layer 1's "single writer connection per process per file, BEGIN IMMEDIATE,
  bounded retry"; add: "the connection owner maps SQLITE_BUSY/LOCKED to `StoreBusy`; callers never
  catch sqlite3 errors; nothing acknowledged is discarded on busy".

## New design chart

FtsSyncNew (`chart/FtsSync/chart.mmd`):

```mermaid
stateDiagram-v2
  s0: Session out of search scope, no messages
  s1: Session out of search scope, index in step
  s2: Session in search scope, no messages
  s3: Session in search scope, index in step
  [*] --> s0
  s0 --> s1: a message is appended
  s0 --> s2: the session's source or delegate marker changes
  s1 --> s3: the session's source or delegate marker changes
  s1 --> s0: a message is deleted
  s2 --> s0: the session's source or delegate marker changes
  s2 --> s3: a message is appended
  s3 --> s1: the session's source or delegate marker changes
  s3 --> s2: a message is deleted
```

RepairNew (`chart/Repair/chart.mmd`; the three passes repeat, abridged to the last):

```mermaid
stateDiagram-v2
  s8: No process, ledger 2 failures, 2 surgeries run
  s9: Process found the store damaged, ledger 2 failures, 2 surgeries run
  s10: Attempt claimed, ledger 3 failures, 2 surgeries run
  s11: Repair surgery running, ledger 3 failures, 3 surgeries run
  s12: No process, ledger 3 failures, 3 surgeries run
  s13: Process found the store damaged, ledger 3 failures, 3 surgeries run
  s14: Repair refused, budget spent, ledger 3 failures, 3 surgeries run
  [*] --> s8
  s8 --> s9: a process starts and finds state.db damaged
  s9 --> s8: the process dies during the claim's write
  s9 --> s10: the attempt is claimed (atomic write)
  s10 --> s11: backup, scratch copy, strategies start
  s11 --> s12: every strategy fails or the process dies mid-surgery
  s12 --> s13: a process starts and finds state.db damaged
  s13 --> s14: the ledger says the budget is spent
```

MigrationNew (`chart/Migration/chart.mmd`):

```mermaid
stateDiagram-v2
  s0: Not stamped, 0 of 2 backfills done
  s1: Open running backfill 1, 0 of 2 done
  s2: Open running backfill 2, 1 of 2 done
  s3: Not stamped, 1 of 2 backfills done
  s4: Open about to stamp, 2 of 2 done
  s5: Open running backfill 1, 1 of 2 done
  s6: Not stamped, 2 of 2 backfills done
  s7: Stamped current, every backfill done
  s8: Open running backfill 1, 2 of 2 done
  s9: Open running backfill 2, 2 of 2 done
  [*] --> s0
  s0 --> s1: a process opens the store
  s1 --> s0: crash, busy or disk full: this open stops
  s1 --> s2: the backfill commits
  s2 --> s3: crash, busy or disk full: this open stops
  s2 --> s4: the backfill commits
  s3 --> s5: a process opens the store
  s4 --> s6: crash, busy or disk full: this open stops
  s4 --> s7: schema_version is stamped
  s5 --> s2: its done-marker exists, skipped
  s6 --> s8: a process opens the store
  s5 --> s3: crash, busy or disk full: this open stops
  s8 --> s9: its done-marker exists, skipped
  s9 --> s4: its done-marker exists, skipped
```

WriterNew (`chart/Writer/chart.mmd`):

```mermaid
stateDiagram-v2
  direction LR
  state "At the same time" as all {
    state "Other process" as r0 {
      s0: idle
      s1: holding an exclusive lock
      s2: holding the write lock
      [*] --> s0
      s0 --> s1: it takes an exclusive lock
      s0 --> s2: it takes the write lock
      s1 --> s0: it releases
      s2 --> s0: it releases
      s2 --> s1: it takes an exclusive lock
    }
    --
    state "Usage delta" as r1 {
      s3: not sent
      s4: queued (accepted)
      s5: committed
      s6: queued, writer retrying
      [*] --> s3
      s3 --> s4: an API call's usage is queued
      s4 --> s5: the writer commits [when Other process is idle]
      s4 --> s6: BEGIN IMMEDIATE is busy, retry [when Other process is not idle]
      s6 --> s4: patience spent, backs off, stays queued [when Other process is not idle]
      s6 --> s5: the writer commits [when Other process is idle]
    }
    --
    state "Search" as r2 {
      s7: not asked
      s8: asked
      s9: returned the rows
      s10: waiting on the lock
      s11: raised StoreBusy
      [*] --> s7
      s7 --> s8: the user searches
      s8 --> s9: the read runs [when Other process is not holding an exclusive lock]
      s8 --> s10: the read waits on the lock [when Other process is holding an exclusive lock]
      s10 --> s11: lock timeout raises StoreBusy [when Other process is holding an exclusive lock]
      s10 --> s9: the read runs [when Other process is not holding an exclusive lock]
    }
  }
```

Hidden by `view.mjs`: `StaysRefused` (a stutter in the refused state) and `StoreOpens` on a
stamped store (it stays in the same state). Repair passes 1 and 2 (identical shape) are abridged
here only; `chart/Repair/chart.mmd` has all 15 states.

## Property test

- C02 (`tests/property/test_fts_projection.py`): Hypothesis `RuleBasedStateMachine` over the
  store API on a temp home. Rules: create session (source in cli/cron/subagent/telegram, with or
  without `_delegate_from`), append (any role, CJK and Latin text), `patch_model_config` /
  `replace_session_config` setting or removing markers, relabel `source`, delete message, delete
  session, rewind. After every step: the trigram index's ids (`messages_fts_trigram_docsize`) equal
  the view's ids, `integrity-check` passes on both indexes, `fts_stale` is absent, and a CJK MATCH
  returns the oracle LIKE over the view.
- C07 (`test_repair_budget.py`): Hypothesis stateful over passes on one damaged file, each with
  a crash point in {before claim, at byte k of the ledger write, mid-surgery, none} run as a child
  killed by SIGKILL at that hook. Assert surgeries per fingerprint <= K, every ledger prefix reads
  as valid-or-exhausted, and the committed rows still read back from the live file.
- C04 (`test_migration_markers.py`): Hypothesis over (legacy version, which backfill statement
  faults, fault in SQLITE_FULL / SQLITE_IOERR / SQLITE_BUSY) injected with `max_page_count` or a
  fault VFS; open with the fault, open without. Assert each step whose version is stamped (or whose
  marker exists) holds its postcondition.
- C05 (`test_store_contention.py`): Hypothesis `RuleBasedStateMachine` with a real sibling process
  holding `BEGIN IMMEDIATE` or `BEGIN EXCLUSIVE` (DELETE journal mode) for generated durations
  around the patience; verbs search, list, append, `queue_usage` + `flush_usage`. Assert every read
  returns the oracle rows or raises `StoreBusy`, and after release the totals count every accepted
  delta.

## Coverage

Baseline at 770108ef16: `persistence/sqlite/_schema_ddl.py` (`fts_trigram_session_sql`,
`FTS_TRIGRAM_SQL`), `persistence/sqlite/_schema.py` (`_init_schema`, `_best_effort_backfill`,
`_run_data_migrations`, `_enter_fts_fail_open`, `_heal_reset_rows_carrying_a_delegate_marker`,
`_index_healed_rows_for_trigram`), `persistence/sqlite/_state/repair.py`
(`repair_state_db_schema`, `_repair_state_db_schema_locked`, `_run_repair_strategies`,
`_read_repair_ledger`, `_persistent_repair_attempts_exhausted`, `_record_repair_outcome`),
`persistence/sqlite/_holder.py` (`_execute_write`, `_get_read_conn`, `queue_token_counts`,
`_apply_token_batch`), `persistence/sqlite/conversation/_store/search.py`
(`_search_messages_impl`, `_search_cjk`, `_search_messages_stale`),
`persistence/sqlite/conversation/sessions.py` (`patch_model_config`, `replace_session_config`),
`persistence/sqlite/conversation/_store/usage.py` (`update_token_counts`),
`persistence/sqlite/authority/_local_migration.py` (`bind_legacy_target`). `hermes_state*.py`,
`sqlite_support.py`, `session_rescue.py`, `storage_errors.py`: read, not modeled (shims, journal
mode choice C15, rescue JSONL, prose classification C06).

Regenerate (from this directory; statechart needs `--out` to be new):

```
formal/run.sh persistence_authority
S=$(mktemp -d); cp *.tla *.cfg view.mjs $S; cd $S
export JAVA=/home/dev/workspaces/_refs/_tools/java/bin/java TLA2TOOLS=/home/dev/workspaces/_refs/_tools/tla/tla2tools.jar
SC=/home/dev/.claude/skills/statechart/scripts/statechart
for s in FtsSync Repair Migration Writer; do $SC ${s}New.tla --config ${s}New.cfg --view view.mjs --out <dir>/chart/$s; done
for c in FtsSyncOld FtsSyncOld_Detach RepairOld RepairOld_SurgeryCrash MigrationOld WriterOld WriterOld_BusyRead; do
  $SC ${c%%_*}.tla --config $c.cfg --view view.mjs --out <dir>/chart-old/$c; done
```
