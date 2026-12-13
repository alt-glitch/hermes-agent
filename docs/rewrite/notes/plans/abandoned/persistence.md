# Plan: persistence (lead `persistence`, branch `rw/persistence`, worktree `_refs/wt/persistence`)

Inputs: survey `notes/arch/persistence-rpc.md` (persistence half), bug classes
`notes/bugclasses/sqlite-persistence.md` C01-C18 and `desktop-tui-state.md` T14, test survey
`notes/arch/tests-plugins.md`. Scratch: `_refs/tmp/persistence-lead/` (census, bench, logs).

## 0. Facts this plan rests on (measured at 048d63d80b)

- Paths owned: `persistence/` 57,468 lines in 182 files; root files 3,161 (`persistence_assembly` 425,
  `hermes_state*` 852, `sqlite_support` 1,073, `storage_*` 406, `session_retention` 274,
  `lineage_adoption` 93, `session_rescue` 23, `session_keys` 15); `session_rules/` 5,280.
- 509 repository verbs on 22 repositories. Census (`tmp/persistence-lead/census.py` -> `census.json`):
  424 have a direct `.repo.verb` caller outside my paths, 58 more are reached by name (several by
  `getattr(store, repo)` string tables in `agent/context_compressor_durable.py:22-43`, so a name-only
  match counts as live). Verified dead by `rg -w <verb>` over the whole tree minus persistence internals
  and tests: `sessions.delete_if_empty`, `sessions.owns_session`, `messages.clear_transcript` (only the
  `hermes_state` shim), `lineage.finalize_orphaned_compression_children`,
  `coordination.list_orphan_completion_owners`, `coordination.mark_delegation_delivered`,
  `routing.prepare_topic_storage`, `worker_executions.{acquire_turn_lease, cleanup_turn_lease,
  record_usage, renew_turn_lease}`.
- 383 files outside my paths import my modules. Import paths used from outside (counts):
  `persistence.core.errors` 201, `persistence_assembly` 187, `session_rules.turns` 116,
  `persistence.conversation.sessions` 73, `.messages` 61, `persistence` 38, `persistence.gateway.hosted_rooms`
  31, `storage_user_copy` 30, `session_retention` 23, `persistence.core.admin` 22, `sqlite_support` 20, and
  ~35 more modules with 1-16 importers each. Only one outside import reaches `persistence.sqlite.*`
  (`persistence.sqlite._state.common`).
- The golden `contracts/db/state.db.sql` stores the exact `sqlite_master.sql` text, so DDL text is
  byte-for-byte contract. Hosted-room tables appear in `state.db` too (profile placement).
- Old suites run on this tree: `tests/contracts` + `tests/conformance/persistence`, sqlite only
  (`-k "not in_memory"`), log `tmp/persistence-lead/contracts-before.txt`.

## 1. Core types (data shapes first)

Kept as-is (they are what 383 outside files construct and read): the ~250 frozen record dataclasses
and enums in `persistence/{conversation,authority,workers,gateway,housekeeping}/*.py` and the error
classes in `persistence/core/errors.py`. The `Protocol` classes around them go.

New:

```python
class JournalMode(Enum): WAL = "wal"; DELETE = "delete"
@dataclass(frozen=True, slots=True)
class DatabaseOptions:                 # parsed once from config `database.*` by the caller
    journal_mode: JournalMode = WAL; journal_mode_explicit: bool = False
    cache_size: int | None; mmap_size: int | None; temp_store: str | None
    wal_autocheckpoint: int | None; journal_size_limit: int | None; synchronous: int | None
    search_slow_ms: int | None
    @classmethod
    def from_config(cls, database: Mapping, sessions: Mapping) -> DatabaseOptions  # the one parser

class StorageFault(Enum):              # the 11 cause buckets; .code is the GUI string
    LOCKED=("locked","storage_locked"); DISK_FULL=("disk_full","disk_full"); DISK=("disk","storage_readonly")
    CORRUPT; SESSION_ROW_MISSING; FTS_INDEX; REPLACED; DELETED_WAL; COMPRESSION; TURN_LEASE;
    COMPRESSION_CLOSED; UNKNOWN
def classify(exc: BaseException) -> StorageFault   # by type, errno, sqlite_errorcode only (C06)

@dataclass(frozen=True) class FtsTerm: text: str          # search query AST (C01): rendered only as
@dataclass(frozen=True) class FtsQuery: terms; any: bool   # double-quoted tokens joined by AND / OR
```

Lineage (schema v36, see section 5): `sessions.lineage_root_id` = the compression-chain head the row
belongs to (the stable conversation id clients key on, T14), `sessions.lineage_activity_at` = on a head,
the freshest activity over its chain. Both maintained by triggers from ONE edge relation:

```
cont(p, c) := c.parent_session_id = p.id AND p.end_reason = 'compression'
              AND no marker of c (_branched_from, _delegate_from, _reset_from) equals p.id
              AND COALESCE(c.source, '') != 'tool'
lineage_root_id(c) := cont(parent(c), c) ? lineage_root_id(parent(c)) : c.id
```

## 2. Modules (target shape and line budget)

| Module | Job | Budget |
|---|---|---:|
| `persistence/__init__.py`, `core/` | ids, scope, one error family + `StorageFault`, health, admin types, aio view | 1,200 |
| `persistence/{conversation,authority,workers,gateway,housekeeping}/*.py` | records + enums only (no Protocols, contract prose cut to one line per type) | 3,000 |
| `persistence/sqlite/db.py` | `Store`: one writer conn + lock per process per file, `BEGIN IMMEDIATE` with bounded jittered retry, reader conns, generation stamp check, quarantine of a non-SQLite file, corrupt latch refusing writes; the one process cache (refcount by real path) | 700 |
| `persistence/sqlite/journal.py` (from `sqlite_support`) | pure `choose_journal_mode(facts)`, pragma application from `DatabaseOptions` | 300 |
| `persistence/sqlite/schema.py`, `ddl.py` | byte-identical DDL text, numbered steps with per-step done markers (C04), v36 lineage columns + triggers + backfill, FTS layout | 1,800 |
| `persistence/sqlite/conversation/*.py` | sessions, messages, lineage, search, usage verbs: adapters and `_store` merged, one module per repository | 7,000 |
| `persistence/sqlite/{authority,workers,housekeeping}/*.py` | admissions, runtime, bindings, coordination, executions, maintenance verbs | 4,000 |
| `persistence/sqlite/gateway/*.py` | routing + hosted rooms; the single owner of the hosted-room schema in both files | 3,500 |
| `persistence/sqlite/admin.py` | doctor, backup (`Connection.backup`), integrity, optimize, recover, profile repair | 1,000 |
| `persistence_assembly.py` | the door: scope, `DatabaseOptions` parsed from the profile's config file, open/reader/admin | 250 |
| `storage_errors.py`, `storage_user_copy.py` | facade over `StorageFault` (outside importers) | 200 |

Honest target: about 22k after this phase (from 66k), with the 10k figure reachable only after the
callers of the 482 live verbs are merged and their facade can shrink. Stated, not hidden.

## 3. Units (ordered; tick as they land)

- [x] U0 Plan, census, bench script `scripts/metrics/bench_store.py` (0bf63c4177); baseline numbers taken at U13.
- [x] U1 Subtract (a7f665d36c 3 dead verbs + hermes_state shim; 0dc4cba547 the other 8 dead verbs; 30b7e8ad50 `_reference` backend + two-backend parametrization; 1da98dd023 duplicate `_id_chunks`; v11 branch already gone; `_state/guard.py` + io_guard kept: the root conftest's live-home guard depends on them; capability flags not trimmed): the 11 dead verbs (impl + protocol + adapter); `hermes_state.py` and
      `hermes_state_registry.py` (plugin shim; `hermes_state_common.py` stays: Honcho constants and the
      updater grep marker); the in-memory reference backend `tests/contracts/_reference` and the
      two-backend parametrization; test scaffolding in production (`_state/guard.py` pytest probe,
      `io_guard_allowlist.txt` if only tests read it); v11 dead migration branch; duplicate `_id_chunks`;
      capability flags nobody reads (keep `full_text_search`, `physical_admin`). Check: contract suite
      (sqlite) green, `rg` proofs in commit bodies.
- [x] U2 Errors (C06) 1999f29a86: `StorageFault` + `classify()` from type/errno/sqlite_errorcode; `storage_errors`,
      `_state/errors.py`, `_backend._store_error` reduced to it. Property test C06.
- [x] U3 Search (C01, C12, C13) c0c3681f57: query AST rendered as quoted tokens only; a syntax error can no longer
      exist, and `except OperationalError: return []` goes; lone surrogates scrubbed at the boundary;
      `session_ids` passed via `json_each(?)`. Property tests C01, C12 (search part), C13.
- [x] U4 Repair ledger (C07, C18) e1f00a3bdb (moves onto hermes_core.fs after the kernel merge): budget kept in `state_meta`-free sidecar written temp+fsync+rename,
      unreadable ledger = exhausted (fail closed). Property test C07/C18 with RLIMIT_FSIZE.
- [x] U5 Schema v36 9894b79cf2: `lineage_root_id`, `lineage_activity_at` columns, maintenance triggers, trigram
      membership triggers on `sessions` (C02), backfill; migration runner with per-step done markers
      (C04). Property tests C02, C04, C08 (relation), C03 (column-drop opens).
- [x] U6 Lineage readers on the columns 9894b79cf2, d2f1856bfe, 2d2d83bc5b (contract cases moved to the one relation): list, tip, lineage set, delete set, routing set, prune
      protection, message floor (C08, C10, T14). Property tests C08 (projections agree), C10, T14.
- [~] U7 Connection model (done: D5 options 4fd12db08e, C05 requeue 78b26549e0, C15 journal decision e3f308473e, C16 transient reopen 5a84146e4e, C14 test; NOT done: db.py replacing _holder/_registry/_state plumbing, one process cache, upward hermes_cli.sqlite_safe_read imports): `persistence/sqlite/db.py` replaces `_holder.py`, `_registry.py`,
      `_backend` holder plumbing, `persistence_assembly._shared`, `_state/{readpool,holders,lockowners,
      lockguard,dbfile,guard,write}.py`; `DatabaseOptions` passed in; no `hermes_cli`/`gateway` import
      at open. Property tests C05, C14, C15, C16.
- [~] U8 Collapse per domain (done: Protocol twins deleted, docstrings on the impls, fdc733a504; NOT done: adapter + `_store` merge): Protocol classes deleted, adapter + `_store` merged into one module per
      repository, records stay at their import paths. Order: housekeeping, workers, authority,
      conversation, gateway. Check after each: contract suite (sqlite) green.
- [x] U9 shared-state.db single owner 9f5c46af16 (gateway opens through the store's ROOMS_STEP; duplicate import module deleted): `gateway/hosted_rooms.py` schema code removed in favor of
      `persistence/sqlite/gateway` (or the reverse, whichever the callers need less change for).
- [ ] U10 (not started) `admin/` and `_state/repair.py` reduced to the doctor/backup/recover verbs callers use.
- [ ] U11 `session_rules/` (census 2026-12-10: every one of the 17 modules has production importers, nothing to delete outright; merging is U8-scale work): delete what no one imports; keep the 116-importer `turns` surface.
- [~] U12 Tests (done: `_reference` + parity tests deleted 30b7e8ad50, property tests for 13 classes; NOT done: move tests/contracts to tests/integration/persistence, delete tests/persistence_sqlite): port `tests/contracts` (sqlite) and `tests/conformance/persistence` (SIGKILL cells)
      to `tests/integration/persistence/`; delete `tests/persistence_sqlite`, `tests/contracts`,
      `tests/session_rules` unit tests whose code is gone. Property tests in
      `tests/property/test_persistence_*.py`.
- [x] U13 After numbers (bench, loc, contract check; see section 9) (bench, loc, contract check), report.

## 4. Contracts and how each is checked

| Contract | Check |
|---|---|
| state.db DDL text, schema_version, FTS layout, triggers, views (`contracts/db/state.db.sql`) | `scripts/contracts/capture.py check --only db`; v36 adds 2 columns + triggers: golden regenerated and listed |
| older DBs open and migrate | property test C03/C04 over generated legacy shapes; integration test opening DDL of v23/v30/v35 |
| WAL vs DELETE, `database.*` keys | property test C15 over `choose_journal_mode`; integration test with `database.journal_mode: delete` |
| damaged store refuses writes; non-SQLite file moved aside (`state.db.notadb-<ts>-<pid>.bak`) | integration tests (ported from contracts/core) |
| session search results | ported search contract tests + C01 property test |
| `hermes sessions ...` output | `capture.py check` (`outputs/sessions-list.txt`, help pages) |
| storage contract suites, SIGKILL crash cells | ported to `tests/integration/persistence/` |

## 5. Decisions

- D1 Lineage is trigger-maintained, not Python-maintained: old builds inside the supported window
  still write `state.db`, and triggers live in the file, so their writes keep the columns right too.
- D2 One continuation relation, `continuation_edge_sql(child, parent)` in `_schema_ddl.py`: the parent-bound
  marker rule (a marker is a fork only if it names this parent; a delegate's continuation copies
  `_delegate_from` naming its delegator, f2d934d1eb) plus the subagent clause `_CHAIN_STEP_SQL` carried (a chat's
  continuation is never a row its subagent made; a worker's own segments continue each other). The lineage
  triggers, the backfill, the tip walk, the delete walk, maintenance's batches, the routing ancestry, the resume
  ancestry, the lineage set, title ancestry, the lease key and the pin rule all use it or the columns it keeps (C08).
- D3 C02 is fixed by three triggers riding in `FTS_TRIGRAM_SQL` (`IF NOT EXISTS`, kept out of `_FTS_TRIGGERS` so an
  upgrade starts no rebuild): `sessions_fts_trigram_scope_leave`/`_enter` (AFTER UPDATE OF source, model_config)
  and `messages_fts_trigram_move` (AFTER UPDATE OF session_id), found by the property machine on this tree.
  Tradeoff: an older build that drops and recreates the trigram table during optimize-storage without these
  triggers leaves a later session flip unindexed until the next open of this build recreates them.
- D4 `hermes_state.py` shim deleted: plugin-facing internal, slated for removal; three catalog plugins
  (skill-workshop, hermes-share, calling-mom) degrade per their own guards. Listed as a broken plugin
  contract.
- D5 Storage reads no config: `sqlite_support.DatabaseOptions.from_config` parses `database.*` once; the door
  (`persistence_assembly`) builds it per backend (process config for the process's home, as the provider lookup
  already did; the target's own `config.yaml` for another home, which also stops a served profile's store from
  opening with the launch profile's journal mode) and passes it down; `apply_wal_with_fallback` and
  `apply_database_pragmas` take `options=` and read the process config only for the other SQLite stores.
- D6 Records stay at their current import paths; implementation stays under `persistence/sqlite/`.

## 6. Facade kept for other subsystems

- `persistence_assembly`: every name in its `__all__`.
- Every record/enum/error name imported today from `persistence.*` (list: `rg -o "from persistence[\w.]* import"`).
- Repository verbs: all verbs in `tmp/persistence-lead/census.json` minus the 11 dead ones (482 names;
  the per-repository list is in section 8, regenerated by `census.py`).
- `sqlite_support.{open_db, apply_wal_with_fallback, ...}` names imported by projects/kanban/cron dbs.
- `storage_errors`, `storage_user_copy`, `storage_limits`, `session_retention`, `session_rescue`,
  `lineage_adoption`, `session_keys`, `hermes_state_common`, `hermes_state_loop_guard`, `session_rules.*`.

## 7. Bug classes

C01 C02 C06 C07/C18 C08: fix + property test (confirmed). C04 C12 C13: confirm or refute, then fix
+ test. C03 C05 C09 C10 C11 C14 C15 C16: property test of the invariant on real SQLite. C17 is kanban
(`hermes_cli/kanban_db*`, cron lead's area): property test only if its API is stable at merge,
else listed as skipped. T14: property test that the conversation id (lineage root) survives rotations.

## 8. Log

- U5: v36 = 2 columns (`lineage_root_id`, `lineage_activity_at`), 2 indexes, 7 lineage triggers, 3 trigram scope
  triggers, backfill on first open (2,000-session bench store: 0.9 s once). C04 confirmed on the original tree
  (`tmp/persistence-lead/c04/repro.py`: one malformed `model_config` at v15, store stamped 35 with the v16 tag
  missing); fixed by `json_valid` guards plus a stamp that stops below the first failed step.
- U5/U6 property tests: `tests/property/test_persistence_lineage.py` (columns vs a Python reference relation over
  raw-SQL writes; readers stay inside the chain; T14 root survives rotation), `test_persistence_fts_index.py`
  (C02). Broken variants, each failing: B1 update trigger ignores `source`; B2 old head not refreshed; B3 message
  insert never recomputes a fallback; B4 relation forgets `_reset_from`; F1 no scope triggers (the original
  tree); F2 no move trigger. The machine found a new C02 instance on this tree (a message moved between sessions
  then deleted: "database disk image is malformed"), now fixed by `messages_fts_trigram_move` and replayed as a
  fixed case.
- U6: listing on `idx_sessions_lineage_activity` (`SCAN s USING INDEX`), read-only handles on an unmigrated store
  read through TEMP views of the declared shape (`persistence/sqlite/_projection.py`, C03).

## 9. Resume after the host crash (2026-12-10)

- The in-flight unit at the crash mixed U1 (3 dead verbs, hermes_state consumers), U2, U4 and half of D5
  (`DatabaseOptions` parsed, plumbed into holder/registry, not yet passed by the backend). Read, checked, split:
  U2 1999f29a86, U4 e1f00a3bdb, U1 part 1 a7f665d36c (with the shim files deleted and 20 other-area tests ported
  off `hermes_state` by a child), U6 follow-up 2d2d83bc5b. D5 remainder in progress.
- Contract suite (sqlite) on the in-flight state: 10 failed / 2620 passed / 47 skipped, all 10 the C08 cases that
  still encoded the two marker rules (log `_refs/tmp/persistence/contracts-inflight.txt`); fixed in 2d2d83bc5b,
  which also moved `sessions.descendants` (presence rule) onto the parent-bound rule.
- Kernel: `rw/kernel` (hermes_core home/fs/paths/clock/scalars/proc) to be merged; formal model
  `rw/formal:formal/persistence_authority` design rules (a) done by U5/D3, (b) repair done by U4, migration by
  U5's stamp-below-first-failure, (c) busy-typed reads done by U3 (OperationalError propagates to
  StoreContention); usage requeue on cross-process busy (AckedWriteNeverLost) is open (U7a below).
- Done since: kernel merged (e2694335ed); ledger on `hermes_core.fs` (853e71b9d8, broken variants in
  `_refs/tmp/persistence/variants/evidence.txt`); D5 finished (4fd12db08e: backend takes per-store options from
  the door; a served profile without config.yaml now opens with its own defaults, not the launch profile's).
- C05 (U7a) done 78b26549e0: usage requeue on cross-process busy; property test
  `tests/property/test_persistence_contention.py` (writer + busy read), both broken variants fail it.
- Env: after the kernel merge the venv needed `uv sync --frozen ...` (mkwt.sh flags) so the editable finder maps
  `hermes_core`; done.
- Next (was: kernel merge, ledger on `hermes_core.fs`; D5 finish (backend passes options; `_home_bound` kept only for
  the served profile's name in repair copy, residue for U7); U7a C05 usage requeue + property test; U1 part 2
  (8 dead verbs, `_reference` backend + parity tests); then U7/U8 collapses.
- Also landed: v36 golden regenerated 3b622a7f73 (listed contract change); SQL helper dedupe 1da98dd023.
- `tests/contracts/_reference` deleted by a child, 30b7e8ad50 (95 files, 20,581 lines; contracts+conformance 2468 passed,
  3 skipped, 0 failed; 46 SQLite-parametrized cases deleted were all skipping on SQLite: failpoint/reference seams).
  Conformance DELETE legs fixed to configure the store's own home 1d867aa4b7 (13 passed, none skipped).
- C16 found and fixed 5a84146e4e: a writer reopened after close() (straggler of a sweep) leaked a whole holder's
  descriptors (baseline too: 5/30 probe runs); reopen is now transient. Property test `test_persistence_lifecycle.py`.
- C15 e3f308473e: `choose_journal_mode(JournalFacts) -> JournalStep` pure decision + step table in sqlite_support;
  property test `test_persistence_journal_mode.py` (rules over all facts + real files). C14 3940319dea/87c0eb6fbc:
  `test_persistence_posix_locks.py` (12 read-only diagnostics never release this process's write lock).
  Broken-variant evidence for all post-resume tests: `_refs/tmp/persistence/variants/evidence.txt`.
- Property tests now: C01/C12/C13 search, C02 fts_index, C03/C04 migration, C05 contention, C06 errors,
  C07/C18 repair, C08/T14 lineage, C14 posix_locks, C15 journal_mode. C16 lifecycle added. Open: C09, C10, C11 (C17 is kanban).
- 0dc4cba547: the 8 remaining dead verbs gone (tests moved to persist_operation etc. by a child, 398 passed).
- Bench running in background: `_refs/tmp/persistence/bench/after.txt`. Protocol removal prepared in scratch
  (`_refs/tmp/persistence/drop_protocols.py` + `strip_proto_imports.py`: folds 513 verb docstrings onto the SQLite
  classes, deletes 28 Protocol classes; -1,228 lines on a copy, imports OK); apply after the bench.
- Bench (after, 5 alternating runs, load avg ~5; `_refs/tmp/persistence/bench/after.txt`, json beside it), median
  [min..max] ms base -> new: import 105.5 -> 104.8; open 93.8 -> 88.4; list20 3.94 [3.75..4.32] -> 0.89 [0.83..0.91];
  load 0.34 -> 0.35; fts_rare 0.15 -> 0.14; fts_common 30.3 -> 30.8; append 2.83 -> 2.72.
- Protocol removal applied (folded 513 docstrings, 28 Protocols gone, aio reads the impl class): persistence
  57,489 -> 56,236; ty 34 diagnostics on my paths (baseline 38); commit pending the contract run.
- fdc733a504: Protocol removal committed. Final checks at fdc733a504: contracts + conformance 2464 passed, 1 skipped,
  0 failed (`_refs/tmp/persistence/contracts-proto.txt`); persistence property tests 35 passed; capture.py check FAIL
  with only the 2 base-tree kanban.db diffs (`_refs/tmp/persistence/capture-final.txt`); ruff clean; ty 34 (base 38).
- Lines (py, 048d63d80b -> fdc733a504): persistence 57,468 -> 56,236; hermes_state*.py 692 -> 0 (common 17 kept);
  storage_errors 187 -> 31; storage_user_copy 195 -> 182; sqlite_support 1,073 -> 1,146; persistence_assembly 425 -> 436;
  gateway/hosted_rooms.py 1,006 -> 782 (+ legacy import 147 -> 0); session_rules 5,280 (unchanged);
  tests/contracts 56,490 -> 34,843; tests/property 0 -> 3,714.
- Next for a fresh reader: U7 db.py (collapse _holder/_registry/_state + persistence_assembly._shared into one
  writer-conn owner), U8 adapter+_store merge per domain, U10 admin trim, U12 move tests/contracts to
  tests/integration/persistence and delete tests/persistence_sqlite, property tests C09/C10/C11.
