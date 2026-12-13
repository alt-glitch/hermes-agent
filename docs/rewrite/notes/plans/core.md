# Plan: core, round 5 (kernel `hermes.core` and stores `hermes.store`): a read is a read, types, proof, downgrade

**Merge points (round 5):**
- **MP1: `rw/core` at ae69b5358a** (on d29e819d56 = round 4 + the libraries swap). (1) A read is a read:
  `ConfigStore` reads no longer keep `backups/config/config.yaml.good.*`; `ConfigStore.keep_good()` keeps it from
  `agent.setup()` (the settings an agent runs on) and `config show`/`get` (REASONS row; `main` keeps it from every
  load of the active home, a read included: tried, `memory status`, `mcp list`, `status`, `doctor`, `config get`,
  `config path`, `config show` each write one in `main`). (2) Type counts back under the baseline for both
  packages, none raised: core any 182->175, any_map 69->62, bare_path 22->20; store bare_id 81->78 (`DelegationId`),
  optional_bag 18->15 (`UpgradeReport.copy` a closed union, `StoredSession.started_at` required, `Peer` = sender +
  `ChatColumns`). Rows read by column name above the store (`_refs/tmp/core6/rowindex.py`): 34 -> 18 (plugins 12 via
  `hermes.store.peek`, cron 4 via `store.cron.in_flight`). Judges (`_refs/tmp/core6/run-mp1.txt`, 95 files: core,
  store, compat, services, cli config/status, agent differentials, `main` named): red only what the base has
  (`test_compat_doctor_config` providers entry, `test_cli_config_write_vs_main[0]` upgrade line, the agent's
  memory-provider compaction comparison, the type-count check's other packages, `core.text` chunking: all checked red
  at d29e819d56) and two redact timing tests under load 37 (green alone). `checks.sh`: ty, ruff, slop green.

## R5 restatement
Five things, in order, each a merge point: (1) a config read writes nothing, `main`'s good copy kept where the
settings are acted on; (2) both packages' type counts under the baseline by typing, then rows decoded once at the
store's edge; (3) branch coverage of both packages to 75% by observable-behaviour tests at their own interfaces,
the v34 guard, the chunking counterexample, three shuffled pooled runs, five more store replays; (4) environment
reads, unowned background work and raw-key config reads in the kernel's offer and the idle packages; (5) `main`
opens a home this build wrote (with the agent lead). Must never: change a user's output, flags, exit codes or files
beyond a REASONS row; raise a count; sweep a running lead's files beyond a one-line call change named in their plan.

# Round 4 (kept): core, round 4: the audit's round

**Merge points (round 4):**
- **MP1: `rw/core` at 8cffb9a774** (on main 7ccc8296ca). The config-save counterexample (the oracle's, plus
  the real lost update it pointed to: `config migrate` wrote a tree read outside the lock; `ConfigStore.save(read,
  edited)`), the sparse schema-30 `state.db` (`sqlite_sequence`), and the fix-commit replay: 5a75ee30e4 (both
  halves), 9a4c2892b6, 714013c493, b1e452e566, 770108ef16 now RED when undone; two absent fixes built
  (4157494d2f surrogate in `write_json`, a62cb1a61e `redact.cdp_url`); cron's bounded `disregard` (42157079fe)
  guarded. Evidence `_refs/tmp/core5/replay/*.txt`, broken variants `_refs/tmp/core5/broken/`.
- **MP2: `rw/core` at 3729cc6d2b** (merges `rw/product` 4992fe7857: take it with or instead of product's MP2-MP5).
  `hermes.core.owner.Background` + cron migrated; `hermes.core.liveness.gateway` + gateway/cron callers;
  `home.account_home`; slop kind `config_read` with its baseline; `Section.of`; the additions rule
  (`test_store_additions_in_main.py`); more replays (0368a44b60 built, dc1881825d, 757006b903, 5e0384bcda guarded).
  Judges: core+store sets and the touched gateway/cron/rpc/cli suites with `main` named
  (`_refs/tmp/core5/run-mp2.txt`): red only the known type-count check and one Hypothesis counterexample in
  `core.text` chunking that predates this round (below, not done). `slop.py --check` green and ratcheted.

## R4 restatement

The audit found the kernel's types right and its tests weak against real past fixes, and found every package
waiting on four things only the kernel can give: an owner for background work, typed config used everywhere,
one account-home function and one gateway-liveness question, and store rows decoded once. This round (1) fixes
the two crashes reported to me (the config-save counterexample, a sparse schema-30 `state.db`); (2) makes the
operator's proof standard hold for both packages (each replayed `main` fix RED when undone, more fixes chosen
from the fix-heavy clusters, branch coverage of each package at 75% through real fault paths); (3) builds the
kernel side of A1-A3 with the check that holds each, migrates the kernel's and the store's own sites and the
idle packages' (cli, gateway, plugins, cron, rpc), and writes rows for the running ones; (4) agrees with the
agent and product leads, in their plans, what may be added to a `main`-schema `state.db`. Must never: change a
user's output, flags, exit codes or files; cost start-up time; sweep a running lead's files.

## R4 item 3a: owned background work (design, before code)

References read (survey by a helper, pointers checked where taken): anyio `TaskHandle` status enum
(`anyio/src/anyio/_core/_tasks.py:248-283`) and `to_thread.run_sync` copying the context and never interrupting
a thread (`_backends/_asyncio.py:2632-2650`); pydantic-ai `in_flight.py` (states `running|succeeded|failed|
cancelled` :68, a done callback turning a task into a state :227-238, refusing a start after close :534-540,
`_aclose` cancelling then waiting under a shield :714-735); Home Assistant `core.py:905-933`
(`async_create_background_task`: tracked set, cancelled at shutdown, not awaited by `block_till_done`) and
`async_stop` (:1191-1328: staged timeouts, every task still running named in a warning); Effect `forkIn` /
`FiberMap` (a scope owns the fiber; forking into a closed scope starts nothing, `Effect.ts:9369-9445`,
`FiberMap.ts:378-419`); CPython `Thread(context=)` (`threading.py:1131-1138`: a thread starts with an EMPTY
context unless given one), `asyncio.TaskGroup.create_task` refusing after close and closing the coroutine
(`taskgroups.py:218-232`), the loop holding tasks weakly (`tasks.py:981-984`), and `subprocess`' Windows reader
reused after a timeout instead of a new one per call (`subprocess.py:1842-1887`).
Rejected: `TaskGroup`'s "one failure cancels the siblings" (background jobs are independent: a dead adapter
loop must not take the others down; HA and pydantic-ai agree); anyio as the kernel's runtime (the kernel is
stdlib, and threads are most of the 76 sites); interrupting threads (Python cannot: a thread is asked to stop
through its `Stop` and joined against a deadline, and one that does not stop is reported, never hidden).

| # | Decision | Why |
|---|---|---|
| B1 | `hermes.core.background.Background(name)`: the owner. `thread(name, fn, *args) -> Job` runs `fn(stop, *args)` on a daemon thread; `task(name, coro) -> Job` schedules on the running loop. Both copy the caller's context at the call (`contextvars.copy_context()`; `Thread(context=)`, `create_task(context=)`), so a bound home/profile and log fields go with the work. | One owner per lifetime (a process, a gateway, a session, a connection) that starts, stops and hears every job; the context copy is what makes "explicit profile" hold in background work. |
| B2 | `Ended` is a closed union of frozen values: `Returned(value)`, `Raised(error)`, `Cancelled()`, `StillRunning(waited)`; `Job.outcome()` is `Ended | None` (None while running), `Job.wait(timeout)`, `Job.stop()`. | A job's end said in fields, matched exhaustively; "still running at close" is a first-class answer, not a hidden daemon. |
| B3 | A job that raises is logged once, at ERROR with its name and traceback (`hermes.core.background` logger), and `on_end(job, ended)` (optional, given to the owner) hears every end. A failure never cancels siblings. | "Hears it die": nothing dies silently, and the owner of the lifetime can react (restart an adapter loop). |
| B4 | `close(timeout) -> tuple[Report, ...]`: refuses new starts from then on (`Closed`; a coroutine handed in is closed, never left unawaited), sets every thread's `Stop`, cancels every task (thread-safely on its loop), joins all against ONE deadline, reports each job's `Ended`. `aclose(timeout)` does the same from the loop and awaits the tasks. A second close returns the first report; `close()` from one of its own threads joins every other job and reports itself still running. Context managers both ways. | One shutdown path; a stuck job costs at most the deadline and is named in the report. |
| B5 | `Stop` is a small value over `threading.Event`: `stopped`, `wait(timeout) -> bool`. A thread's loop polls it or sleeps in `stop.wait(...)`. | Python threads cannot be cancelled: the stop must be asked for in a way the job can hear while it sleeps. |
| B6 | `Background.call(key, fn, timeout) -> T | TimedOut`: a blocking call bounded by a timeout, run on an owned thread, single-flight per key: while a call for *key* is still running (it timed out earlier and is stuck), a new call with that key does not start another thread and answers `TimedOut` at once. | The leak of a thread per timed-out read (`agent/prompt/context_files.py:44`) becomes at most one stuck thread per hung path, owned and reported at close. |
| B7 | The check: `scripts/lint/slop.toml [background]` allows `hermes.core.background` only; every other `threading.Thread(`, `create_task(`, `ensure_future(` counts. The kernel's one site (`core/log.py`, the log listener) moves onto the owner. | A rule is a check (FRESH.md, "The code wins"). |

Migration for others (rows in each lead's plan, with a worked example): a module that starts a thread takes or
holds an owner from the lifetime it belongs to (the gateway's app, an adapter, a session, a subprocess wrapper,
the CLI's root); `threading.Thread(target=f, daemon=True).start()` becomes `owner.thread("name", lambda stop:
f())`, and its loop's `while not self._closing` becomes `while not stop.stopped`; `asyncio.create_task(c)`
becomes `owner.task("name", c)`; the lifetime's close calls `owner.close(timeout)` / `await owner.aclose(...)`.

## R4 item 4: what may be added to a `main`-schema `state.db` (the rule; agreed with agent and product)

Tried with `main` itself (`tests/differential/test_store_additions_in_main.py`; first run in
`_refs/tmp/core5/addrule/`): on a file this build created plus one addition, `main`'s `SessionDB` creates a session,
appends to it and to ours, reads both, lists, searches and exports; integrity holds; the addition survives; this
build opens the file after. Result for an index, a table, a nullable column, and a trigger: all four work in `main`.

| # | Rule | Why |
|---|---|---|
| S1 | Allowed: a `hermes_*` index on `main`'s columns; a `hermes_*` table; a nullable `hermes_*` column without default on a `main` table. | `main` names its columns in every insert and ignores objects it does not know (tried). |
| S2 | Each made by an idempotent upgrade step (`state_upgrade`), never by the fresh-file DDL alone; the version row stays 35; a REASONS row names it (the fresh-file contract is `main`'s schema plus the listed additions). | A `main` repair or rebuild can drop it; the next open puts it back. `main` reads stamp 35 only. |
| S3 | Not allowed: triggers; data that exists only in an added column or table. Per-row data goes in `main`'s own columns (a key inside `display_metadata` or `model_config`, which `main` merge-patches); an index or side table must be recomputable from `main`'s columns. | A trigger runs inside `main`'s writes (its faults and cost are `main`'s: the round-2 overlay lesson); a `main` table rebuild drops added columns. |
| S4 | A new index needs both sides measured: the read it speeds on the operator's homes and the cost to `main`'s append (5 runs each, alternating). | An index is paid on every write, by both programs. |

Agreed: agent's typed parts stay in `display_metadata.hermes_parts` (S3), no column (`plans/agent.md`, "From core
(round 4)"). Product's `messages(timestamp)` index is allowed by S1 and waits on S4's numbers (`plans/product.md`).

## R4 progress log (newest last)

- Started at main 7ccc8296ca (fast-forward: `rw/core` had nothing unmerged), uv sync. Scratch `_refs/tmp/core5/`.
- **Config-save counterexample** (8171858ccf): replayed from the audit's run log (`c-core-11/run.log`): Draw 2 is
  `([], [])`, so writer B saved nothing; A turned `model` into a scalar and back into `{model: None}`, dropping
  `model.0`; the save was exactly A's tree. The first place it went wrong is the test's oracle: it took A's changes
  per leaf, so a dropped section counted as one deleted leaf and an empty `0: {}` was expected to survive. Oracle
  fixed (topmost removed paths), counterexample pinned (`test_a_section_the_writer_dropped_stays_dropped`), 15,000
  examples green. `layers.rebase` had no product caller; the real lost update it exists for was `hermes config
  migrate` (`cli/commands/config/check.py:_write` replaced the file with a tree read outside the lock): now
  `ConfigStore.save(read, edited)` (rebase under the lock). Broken variant: `_refs/tmp/core5/broken/save-replaces-whole-tree.txt`.
- **Sparse schema-30 `state.db`** (d08c503c91): `_declared()` read `sqlite_sequence` from its scratch schema as a
  table to create. Excluded; property over any subset of `main`'s tables at stamps 1..35, reader and writer, pinned
  example `(30, set())`; the cli differential passes with its strict xfail removed (the intended upgrade log line,
  REASONS row "`state.db` from an older `main`", set aside in the comparison).
- **Fix-commit replay** (`_refs/tmp/core5/replay.py`, cases `replay-cases.json`, one log per id in `replay/`):
  audited: 5a75ee30e4 x2, 9a4c2892b6, 714013c493, b1e452e566, 770108ef16: all present here, all GREEN before, RED
  now. Absent here, built: 4157494d2f (`write_json` lone surrogate), a62cb1a61e (`redact.cdp_url`; the browser
  tools' `redact_cdp_url` calls it), 0368a44b60 (a `.env` write drops a credential's controls). Chosen from the
  config cluster: e7e0de4011 (RED already), dc1881825d and 757006b903 (GREEN before, RED now). Store: 41eaac0771
  and 033c9f1baa (RED already), 5e0384bcda (GREEN before, RED now), 10403e9e52 and 15b0786ecf (see below). Cron's
  bounded `disregard` (42157079fe) guarded too.
- **session_rows** (385e19c7ad, then superseded by the product lead's same fix on merge 9fbb6d17e1): lineage by
  query, typed ids. `/api/sessions` 66 + bots e2e green.
- **Owner of background work** (8e21ce9ccb, design above B1-B7): `hermes.core.owner.Background` (renamed from
  `background` at the product merge: `hermes.core.background` is the product lead's process value). Kernel site
  (`core/log.py` listener) moved; cron's three moved as the worked example (its claim watcher leaked a thread per
  run); slop `background` 76 -> 72. Three broken variants fail (`broken/background-*.txt`).
- **Gateway liveness** (7fbc7ba9e3): `hermes.core.liveness.gateway` + `proc.lease_holder` / `probe_held`; gateway
  `running`/`_observed`/`_lease_held`/`legacy_holder` and cron `scheduler_alive` use it. The cli's `gateway_pid`
  stays: it reproduces `main`'s `profile list` display rules (argv, home stamp, start time) that
  `test_cli_profile_vs_main.py` pins (tried: 13 seeds red with the lock-only answer).
- **Account home** (b1d5be8714): `home.account_home(environ)`; gateway 6 copies + cli 2 moved.
- **Config views** (bfd0dd3bbc): kind `config_read` in `slop.py` (145 at its baseline; cron 2 moved: 143); the
  kernel's reasons removed: 12 None-defaulted numeric fields declare their kind, `Section.of(tree)`. The other
  reason is `model`'s `RouteRequest.from_section(raw trees)` (row in `plans/model.md`).
- **Additions rule** (7707007c61, "R4 item 4" above), agreed in `plans/agent.md` and `plans/product.md`.

## R4 not done (and why)

- Type counts: `py_types.py --check` still red for `hermes.core` (any 186 > 177, any_map 69 > 62: all pre-existing
  on the main branch, mine added none net) and `hermes.store` (bare_id 81 > 78: `delegations.py` hold/settle/release,
  callers in the running agent package; optional_bag 18 > 15: `session_rows` column records). Not reset.
- Store rows decoded once into typed records at the edge: started (session_rows, catalog ids), not finished.
- Branch coverage: core 66.1% -> 67.3% under its own tests (`_refs/tmp/core5/cov/core.json`); the bar is 75%. The
  zero-coverage modules (`profiles/clone.py` 264 statements, `channels`, `scope`, `i18n`) are tested only from cli
  tests; `proc.py`/`platform.py` fault paths need real-process tests. Store, measured for the first time under
  its own tests (`test_store_*`, differentials skipped): 30.0% branches / 50.9% statements (`cov/store-summary.txt`):
  the kanban writes, admissions, delegations, routes and session dump are tested only from other packages.
- Environment reads above the kernel: 46, unchanged (the account-home copies moved; the `os.environ` reads in cli,
  rpc, plugins need the environment threaded through their callers: rows written).
- Config reads: 145 -> 143 (cron). cli 37 + slash 8 not converted; 5 more wait on model's `RouteRequest.from_config`.
- Background: 76 -> 72; gateway 34, tools 18, rpc 6, cli 5, agent 4 are rows in their plans.
- Replays still GREEN (unguarded): 10403e9e52 (v34 leaves compression-closed rows alone: the upgrade
  differential's histories never hold a handed-off subagent row closed by compression).
- `core.text` chunking: `test_core_text.py::test_chunks_rebuild_the_input` fails on `'````py\naaaa... [a b](u)
  \n````\n```py\n```\n```py\n```'`, limit 80 (Hypothesis DB copied to `_refs/tmp/core5/hypothesis-text-chunks`).
- `ConfigStore.load` writes `backups/config/*.good.*` on reads (compat and services tests "write nothing" red on the
  main branch): `main` writes it from `load_config` on the active home but not from every read command; matching
  per command not done.

# Round 3 (kept): core, round 3 (kernel `hermes.core` and stores `hermes.store`): types, boundaries, the overlay out

**Merge points (round 3):**
- **Item 1 and item 3 (config views), with the cron worked example and the kernel lint: `rw/core` at
  4c0964d23e** (item 1 alone: be5bfdc4f6; views: 6581fc4147). The lineage overlay is out: a fresh `state.db` is
  `main`'s schema 35 (no intended copy), a file with the overlay loses its indexes and triggers in one converging
  step (`overlay.drop`; its two dead columns stay), lineage is computed by query at `main`'s listing cost, `main`
  reads the upgraded file (same rows). Contract `capture.py check`: **MATCH 497 of 497**
  (`tmp/core4/runs/contract-full.txt`), with `intended/<path>.absent` for the two databases only `main`'s
  one-shot gateway creates. Config views settled names: `Config.view(cls)`, `hermes.core.config.views`
  (`ConfigRoot` and one `<Path>Section` class per schema section, generated by `scripts/core/config_views.py`;
  names follow the schema, so they change only when the table does), `hermes.core.config.section` (`Section`
  with `.problems`, `.unknown`, `.to_tree()`, `Section.parse`; `Problem`), `schema.Field.nullable`. The ratchet
  baseline is reset to the merged main branch (34fdbdd737): the main branch fails `test_core_type_ratchet`
  until this lands.
- **Item 2, the vocabulary: `rw/core` at e5f8e9b899.** Settled names (other
  leads import them now; they will not be renamed): `hermes.core.ids` (`SessionId`, `MessageId`, `MessageUid`,
  `TurnId`, `ToolCallId`, `ProviderId`, `ModelId`, `JobId`, `TaskId`, `InvalidId`, `session_id`, `message_id`,
  `message_uid`, `turn_id`, `tool_call_id`, `model_id`, `job_id`, `task_id`, `new_session_id`, `new_local_session_id`,
  `new_job_id`, `new_task_id`), `hermes.core.units` (`Seconds`, `Millis`, `EpochSeconds`, `EpochMillis`, `ByteCount`,
  `UnitError`, `seconds`, `millis`, `epoch_seconds`, `epoch_millis`, `byte_count`, `to_millis`, `to_seconds`,
  `epoch_to_millis`, `epoch_to_seconds`), `hermes.core.secret` (`Secret`, `reveal()`, `MASK`), `hermes.core.json`
  (`JsonValue`, `JsonObject`, `JsonArray`, `JsonMapping`, `JsonScalar`, `NotJson`, `parse_json`, `parse_object`,
  `to_json`, `as_object`, `as_array`, `as_str`, `as_int`, `as_float`, `as_bool`, `as_strings`), `hermes.core.layout`
  (`HomePath`, `OutsideHome`, `home_path` and the named paths), `hermes.core.environ` (`EnvVar`, `read`, `is_set`, the
  `as_*` parsers), `endpoint.provider_id`, `clock.Instant` (`+`/`-` take `Seconds`, `from_epoch_millis`,
  `epoch_millis`). Not settled yet: the config section views (item 3). `endpoint.ProviderId` (the class) is
  superseded by `provider_id()` and goes once `hermes.model` moves. The ratchet (`tests/integration/
  test_core_type_ratchet.py`) is in the suite from this point: at the merge, if branches cut earlier raise a count,
  the overall lead runs `python3 scripts/lint/py_types.py --reset` once in the merge commit.
(Round 2's: 30f9a91de2, item 1 of that round.)

Lead id `core`. Worktree `/home/dev/workspaces/_refs/wt2/core`, branch `rw/core`, wrapper
`/home/dev/workspaces/_refs/wt2/core.sh`. Scratch `/home/dev/workspaces/_refs/tmp/core4/` (round 3; round 2 used
`tmp/core3/`). Brief: the kickoff of 2026-12-11 afternoon (items 1 overlay out + contract 497/497, 2 type vocabulary +
ratchet, 3 boundaries parsed once, 4 migrate core/store + two worked examples, 5 stores with services/cron + lint,
6 structure codemod). Plan before this round: `tmp/core4/core-plan-before-r3.md`. A fresh agent resumes from this
file plus `git log rw/core`. Started from 59798bfea8 (fast-forward).

I own `src/hermes/core/`, `src/hermes/store/`, `tests/**/test_{core,store}_*.py`, `scripts/store/`,
`scripts/lint/py_types.py` (new), the kernel rows of `contracts/intended/REASONS.md`.

## R3 restatement

The kernel and the store are the layer every package stands on, so their types are the ones every package will copy.
Today the tree passes ids, paths, times and sizes as bare `str`/`int`/`float`, reads `config.yaml` through
`config.get("a.b")` and `dict(x or {})` chains in dozens of places, and passes `dict[str, Any]` as its universal
currency (3,021 `Any`, 2,111 `dict[str, Any]` in `src/`). This round (1) finishes the stored-format decision of
round 2 (the lineage overlay goes; files that have it keep opening; `main` keeps reading them), and makes the contract
check say 497 of 497 with every difference named; (2) publishes a small stdlib-only vocabulary from `hermes.core`:
branded ids and values each made by one validating function, a `Secret` that cannot be printed, logged or pickled by
accident, one `JsonValue`/`JsonObject` for opaque JSON, the tagged-union pattern; with a ratchet script the test suite
runs so the counts only go down; (3) parses the boundaries the kernel owns once (config sections as typed frozen views
derived from the schema, environment variables through one reader, database rows as records, home paths as the
branded type); (4) converts the kernel, the store, and two packages whose leads are idle, as the worked example.
Inputs: the tree as it is, the references, `main` (behaviour only). Outputs: types, parse functions, a ratchet, small
commits. Must never: change what a user sees or has on disk (beyond named, intended differences); cost start-up time
(`--version` ~20 ms, 62 modules); break another lead's running branch by sweeping its files. Hard: the brands must be
cheap enough for hot paths, stable on the first publication (leads import them at once), and honest (a `NewType` is
only a promise; the validating constructor is the only way in, and the ratchet is what keeps callers from going around
it).

## R3 item 1: the overlay out, the contract at 497

Restated: round 2 judged the lineage overlay (two `sessions` columns, two indexes, seven lineage triggers, three
trigram scope triggers; 3 ms per listing) a stored-format change without a strong argument; the overall lead accepted
removing it. After this item a fresh `state.db` is `main`'s schema 35 exactly (the golden file, no intended copy); a
file that carries the overlay (any home the rewrite opened since round 1) opens, loses the overlay's indexes and
triggers in one converging step, and keeps the two columns (dropping a column rewrites the table; `main` ignores
them, nothing reads them); lineage is computed by recursive queries, as `main` does. No reference reading: this is
the removal of our own addition; the design is `main`'s query plus round 2's upgrade engine.

| # | Decision | Why |
|---|---|---|
| L1 | `schema/state.sql` is `main`'s schema 35: the fresh file equals `contracts/db/state.db.sql`; the intended copy and its REASONS row go. | No stored-format change without a strong argument. |
| L2 | Upgrade step `overlay.drop`: drop each overlay index and trigger present (probe: any present). The columns stay. The 36 -> 35 restamp stays. | One transaction, idempotent, converges after a crash; a 164 MB file is not rewritten for two dead columns. |
| L3 | `hermes.store.lineage` (public module, no underscore): the continuation rule as one SQL predicate over aliases, `root_of`, `members`, and the whole-table walk for listings; the schema-text helpers (`definitions`, `same`) move to `hermes.store.ddl`. Callers: `store/catalog.py`, `store/sessions.py`, `tools/sessions/_db.py`, `plugins/_sessions.py` (small edits in the last two; their leads are told). | One rule in one place; the old rule was cut out of trigger text by regex. |
| L4 | Judged by: the old overlay and the new queries give the same roots, members and activity on random histories (property, run before the overlay code is deleted, then kept against a frozen copy of the old DDL as test data); the upgrade properties and differentials of round 2 unchanged; `main` reads an upgraded overlay file. | The removal must not change one listing. |

Contract: `db/cron__executions.db.sql` and `db/projects.db.sql` are created in `main` by the background gateway a
one-shot starts; the rewrite starts none (D1). The check learns `contracts/intended/<path>.absent` (a file saying
"not produced on purpose", with a REASONS row); golden files untouched. `home/layout.txt`: the intended copy expects
`.skills_prompt_snapshot.json` (a start-up cache `main` keeps for the skills index, 5127567d5d "perf(ttft)") and
`backups/` (`main` keeps a copy of the last config that parsed, `backups/config/config.yaml.good.<ts>`, so a fresh
process falls back to it when the file is broken: de2d6a1b93, #31188; the rewrite's reader already looks there,
`cli/commands/_config_read.py`, and nothing writes it: a regression, fixed in the kernel, which then produces
`backups/`). The skills cache is an intended difference (REASONS row; the tools lead is told).

## R3 item 2: the kernel's vocabulary of types

Restated: every package passes the same handful of meanings around (a session, a message, a turn, a tool call, a
profile, a provider, a model, a cron job, a kanban task; a path inside the home; an instant; a duration; a credential;
opaque JSON) as bare `str`, `int`, `float`, `Path` and `dict[str, Any]`. Nothing stops a message id going where a
session id is wanted, milliseconds where seconds are, an API key into a log line (one leak was found by a live check),
or a JSON payload having its keys read in ten places with ten different fallbacks. The kernel publishes one small,
dependency-free type per meaning, each made by one function that checks, so the checker (`ty`) rejects the mix-up,
and a ratchet (`scripts/lint/py_types.py`) so the tree's counts of `Any`, `dict[str, Any]`, casts, ignores and bare
semantic parameters only go down. Must never: cost start-up time (`--version` imports `typing`, `enum`, `re`, `json`,
`datetime`, not `dataclasses`: the vocabulary must not pull `dataclasses`/`inspect` in), break a caller on another
lead's branch (a `NewType` of `str` is still accepted where `str` is, so adoption is gradual), or reject data a user
already has (stored ids of every shape `main` minted must parse). Hard: a `NewType` is a promise, not a check; the
one validating constructor is the only honest way in, and the ratchet must count the ways around it.

### References read (survey `tmp/core4/refs-types.md`, by a helper; pointers checked where taken)

- sentry: `NewType` ids that only a checking function builds (`src/sentry/apidocs/formats.py:53-67`), `Minute`/`Hour`
  brands over `datetime` (`anomaly_detection/contracts.py:27-31`), one typed `env()` reader (`conf/server.py:53-100`),
  strict mypy plus a baseline. Taken: brands made by one function; one env reader. Rejected: `ApiToken`'s repr that
  prints the token (`models/apitoken.py:216`) is exactly the leak class: our `Secret` has no field a repr can reach.
- pydantic: `SecretStr` (`types.py:1550-1554`, `:1871-1879`): masked repr/str, constant-time equality. Taken: the mask
  and `compare_digest`. Rejected: no `__format__` (an f-string with a spec raises instead of masking), pickles the
  plaintext, hashes the value, `len()` leaks; `val_temporal_unit='infer'` (`config.py:596-604`) guesses seconds vs
  milliseconds from magnitude: the bug class our unit brands exist to prevent.
- pydantic-ai: tagged unions as frozen dataclasses with a `part_kind: Literal[...]` field, `assert_never` 185 times,
  strict pyright with unnecessary-ignore errors. Taken: the `kind` literal on each variant and `assert_never` at
  every `match`. Rejected: its JSON alias falling back to `Any` under `TYPE_CHECKING`.
- inspect_ai: the stdlib recursive JSON alias (`_agent_bridge/proxy.py:40-42`); `check_suppressions.py` with a JSON
  ledger that may only shrink. Taken: both (PEP 695 `type` statement; our ledger counts per package).
- Home Assistant: typed keys (`HassKey[T]`) for values looked up by name; `__slots__` on hot objects (`core.py:1355`);
  config validated once per integration but then read as `dict[str, Any]`. Taken: typed keys for environment
  variables (`EnvVar[T]`), slots. Rejected: the untyped dict after validation (our config views are typed).
- httpx: structural masking of URL passwords and auth headers (`_urls.py:380-382`), a private `UnsetType` sentinel.
  Taken: the sentinel class (the kernel has no `typing_extensions`).
- anyio: time as float seconds told apart only by the names `delay` and `deadline`. Rejected as the model (names are
  not checked); its lazy-import machinery is not needed in a kernel that imports nothing heavy.

### Decisions

| # | Decision | Why |
|---|---|---|
| T1 | Ids are `NewType`s in `hermes.core.ids`, each made by one validating function named after it (`session_id(text)`), plus minting functions where Hermes mints (`new_session_id`, `new_task_id`, `new_job_id`). The grammar accepts every shape `main` ever minted (`session_rules/session_ids.py` recognizers, `local-` ids, uuids, legacy job ids) and refuses empty, control characters, whitespace, path separators, over 256 characters. | Free at run time, accepted where `str` is (adoption is gradual), and an id can never be a path component that escapes a directory. |
| T2 | Calling a brand directly (`SessionId(x)`) is allowed only in `hermes.core` and in `hermes.store`'s row readers (the file is the authority for the ids it holds); `py_types.py` counts direct calls elsewhere (`brand_call`). | A `NewType` is only a promise; counting the way around it keeps the promise checkable. |
| T3 | Units: `Seconds` (float), `Millis` (int), `EpochSeconds` (float), `EpochMillis` (int), `ByteCount` (int) in `hermes.core.units`, each with a validating constructor and explicit conversions (`to_millis`, `to_seconds`, ...). `clock.Instant` stays the calendar type; it gains `from_epoch_millis`, `.epoch_millis`, and adds `Seconds`, not bare floats. | Seconds and milliseconds become unmixable at zero run-time cost; only conversion functions cross units. |
| T4 | `hermes.core.secret.Secret`: a slotted class (no `__dict__`), `reveal()` the one way out, repr/str/format all masked, `__reduce__` refuses pickling, equality by `compare_digest`, unhashable, no `len`, falsy when empty. | A key can reach a log line, an exception or a pickle only by a visible `reveal()`. |
| T5 | `hermes.core.json`: `type JsonValue`, `JsonObject`, `JsonArray`, `parse_json`, `parse_object`, and narrowing helpers (`as_object`, `as_str`, `as_int`, ...). | One name for opaque JSON; narrowing replaces `.get()` chains on `Any`. |
| T6 | `hermes.core.layout`: `HomePath` (`NewType` of `Path`) made by `home_path(root, *parts)` (relative parts only, no `..`); every named path of a home built there (`state_db`, `config_yaml`, `env_file`, `config_backups`, ...). | A path inside the home cannot be confused with a user-supplied path, and the home's layout is written once. |
| T7 | `hermes.core.environ`: `EnvVar[T]` typed keys (name + parse) and `read(environ, var) -> T \| None`; the known variables are declared there. | One reader, one parse per variable, typed by its key. |
| T8 | Variants: frozen classes with a `kind: Literal[...]` field, a union alias, `match` ending in `case _: assert_never(x)`; persisted states are `StrEnum`. No bags of optional fields. Example in `src/hermes/core/README.md` ("Types"). | Exhaustiveness checked by `ty` (verified: a missing case is a `type-assertion-failure`). |
| T9 | No `dataclasses` import in the vocabulary modules (plain classes with `__slots__`). | `--version` does not import `dataclasses` today (measured: 75 modules in-process); the vocabulary is imported on that path. |

## R3 item 3: the boundaries the kernel owns, parsed once

Restated: `config.yaml` is the user's file; the schema table (`core/config/table.py`, 988 fields in 171 sections)
says what each key is. Callers today read it through `config.get("a.b")` and `dict(config.get("x") or {})`, each
deciding again what a wrong-typed or missing value means (175 `config.get(` sites in `src/`). After this item a
caller asks for a section and gets a frozen value typed from the schema: `config.view(AgentSection).max_turns`.
Inputs: the effective tree (`ConfigStore.load()`, after compat's upgrade: the seam above). Outputs: typed values,
plus a list of problems (a value of the wrong kind: the default is used and the problem said once). State: none (a
view is cached on its `Config`). Must never: change what a user's file means where it parsed before (a numeric
string where a number goes is still the number; a YAML word where a boolean goes is still the boolean), read an
unknown key (kept on the view as opaque JSON for writing back, never offered as an attribute), cost start-up time
(the views module is imported only by readers of config, never on `--version`). Hard: the schema is data, so the
static types must be generated from it and kept equal to it by a test; `model` is both a leaf (`model: name`) and
a section (`model: {default, provider, ...}`); secrets in the file (`model.api_key`) must come out as `Secret`.

References (config typing; survey `tmp/core4/refs-types.md`): Home Assistant validates each integration's config once
(`config.py:1209`) but hands out `dict[str, Any]` after (`config_entries.py:445-453`): rejected, the parse must give
the type. Sentry's options are `get(key) -> Any` with runtime parsers per key (`options/manager.py:348`): rejected.
inspect_ai declares `GenerateConfig` twice, as a model and as a `TypedDict` (`_generate_config.py:80-92`): rejected,
one declaration, generated. pydantic's `extra='allow'` keeps unknown fields beside the typed ones: taken, as
`unknown` on each view. `@hermes/wire` generated from the RPC method table with a test that the checked-in file is
the generator's output (types-ts lead): taken, the same mechanism for the views.

| # | Decision | Why |
|---|---|---|
| V1 | `scripts/core/gen_config_views.py` writes `src/hermes/core/config/views.py` from `schema.fields()`: one slotted frozen class per section (`AgentSection`, `AgentAgentCacheSection`, ...), one attribute per field, typed by kind (TEXT/STR `str`, INT `int`, FLOAT `float`, BOOL `bool`, LIST `tuple[JsonValue, ...]`, MAP `JsonObject`, ANY `JsonValue`, `None` default `X \| None`, secret `Secret`), a child section as its class. A test fails when the file differs from the generator's output. | Derive from the schema that owns the shape; `ty` checks every reader. |
| V2 | Parsing is one generic function over the class's field table: a wrong-kind value takes the default and adds `(path, found type)` to `view.problems`; numbers accept their canonical text, booleans the YAML words `main` reads; a scalar `model` is `{default: <it>}`. | One rule for "the user wrote the wrong kind", said once, never a crash. |
| V3 | `Config.view(cls)` parses once per `Config` and caches; `view.unknown` holds keys the schema does not know (opaque JSON), `view.to_tree()` writes known fields and unknown keys back. | Unknown keys round-trip untouched (property CV-1), and no reader gets them as attributes. |
| V4 | Environment variables: `hermes.core.environ` (item 2) is the reader; this item moves the kernel's own `os.environ` reads to it. Rows: the store's records lose their remaining `Any`. Home paths: `layout` builds every named path (done in item 2; callers move as touched). | Each boundary has one parse. |

## R3 progress log (newest last)

- Started at 59798bfea8 (fast-forward), uv sync. Reference survey by a helper (`tmp/core4/refs-types.md`). Overlay
  removal delegated to a helper (worktree `wt2/core-lineage`, branch `rw/core-lineage`, notes
  `tmp/core4/lineage/NOTES.md`), judged by the plan's L4; merged here when it returns.
- Contract at start (db,home): MISSING cron executions + projects; `home/layout.txt` differs from the intended copy by
  `.skills_prompt_snapshot.json` and `backups/` (`tmp/core4/contract-base-dbhome.txt`).
- 7c76c7ea92 ratchet `scripts/lint/py_types.py` + baseline + `tests/integration/test_core_type_ratchet.py`; counts at
  start in `tmp/core4/types-before.txt` (total: any 3,672 incl. sdk, any_map 2,410, cast 11, ignore 25, bare_id 474,
  bare_path 271, bare_time 245, bare_size 26, optional_bag 77, newtype 11). ba05259277 `brand_call`; 31791054dd
  `--reset` (overall lead at merges only).
- a46b8eaa0c vocabulary: `ids`, `units`, `secret`, `json`, `layout`, `environ`; `Instant` +/- take `Seconds` (cron's
  five call sites moved); `scalars.parse_duration -> Seconds`; `endpoint.provider_id`. TY-1..TY-5 properties; six
  broken variants fail (`tmp/core4/broken/{secret-str-shows-value,secret-pickles,secret-format-spec,id-allows-slash,
  epoch-no-window,homepath-allows-pardir}.txt`). Costs measured (README "Types"). ef373e2047 README, e5f8e9b899
  package docstring. **Merge point (item 2) at e5f8e9b899.**
- Choice for item 4's worked examples: per-line worst among idle packages is `hermes.cron` (63.7 Any+any_map per
  kloc), then `hermes.rpc` (22.7), `hermes.slash` (21.1), `hermes.cli` (20.4), `pm` (10.9). Chosen: `hermes.cron`
  and `hermes.cli`. Not `rpc`: the types-ts lead is generating `@hermes/wire` from its method table this round.
  `cli` reads `config.yaml` more than any idle package (42 `config.get` sites), which is what the config views are for.
- Third stop (usage window, ~09:45 UTC). Resumed 2026-12-11 afternoon. The wip commit a1671e870c on `rw/core` was the
  kernel's `config/backups.py` (`main`'s last-good copy `backups/config/config.yaml.good.<ts>`, kept by `ConfigStore`
  on each new parsed content; `cli/commands/_config_read.py` falls back through it) plus a differential against
  `main`: the `backups/` half of `home/layout.txt`. `rw/core-lineage` = 4a03279095 (lineage by query + property) and
  a wip of 13 files (callers moved, overlay dropped by an upgrade step, `ddl.py`). The ratchet (7c76c7ea92) and its
  baseline were already on the main branch. Merged rewrite/first-principles (bc0e3b18ca), uv sync.
- The main branch fails the ratchet: plugins r2, model, cli, agent were cut before the baseline (12 counts rose).
  34fdbdd737 `--reset` on this branch (as the plan said the overall lead would at the merge). Told the overall lead.
- Told structure (its plan, "From core (round 3)") where the vocabulary lives and that its `_lineage.py` row must go.
- Core/store suite after the merge (`tmp/core4/runs/core-store-after-merge.txt`): failures = the ratchet (fixed by
  34fdbdd737) and 5 `test_core_redact` linear-cost timings at load average 38 (to recheck when the host is quiet).
  The wip's good-copy differential passes with `main` (2 of 2); its broken variant was recorded before the stop.
- Seam with compat confirmed in both plans. 6581fc4147 item 3a: `config/views.py` generated by
  `scripts/core/config_views.py` (171 classes, 988 fields), runtime `config/section.py`, `Config.view(cls)`,
  `Field.nullable` (5 fields where null means off). CV-1..CV-4 pass; broken variants fail
  (`tmp/core4/broken/view-{drops-unknown,keeps-wrong-kind,secret-as-text}.txt`). `views` imports in ~2.5 ms of its
  own at load 38 (schema/table already imported by any config reader); not on the `--version` path.
- Merged `rw/core-lineage` (clean). Fixed on top: `store/session_dump.py` (new on the main branch since the helper
  branched) imported the removed `sessions._freshest` (every `sessions export` died: 4 failures), now
  `lineage.freshest`; the property `test_an_overlay_another_program_took_apart_is_finished_off` compared the
  version row it meant to skip (`skip=` names columns, not tables), fixed. Listing cost (script
  `tmp/core4/scripts/bench_listing.py`, file of 2,000 sessions with 871 compression segments built by the overlay
  build, load average ~50): overlay build 1.5 ms (`sessions list`, 21 rows) / 0.8 ms (catalog page); the helper's
  whole-table walk 15 ms / 15 ms; `main` HEAD's own `sessions list` query on the same file 11-13 ms
  (`scripts/bench_main.py`). Walk now seeded only from roots that ended in compression (as `main` seeds its chain
  walk), listing joins chain activity only: 12.2-12.7 ms / 12.0-12.6 ms, i.e. `main`'s cost. Same rows in the same
  order as the overlay build on all three listings and the count. `main` reads the upgraded overlay file and lists
  the same 2,0xx rows as from the file before the upgrade (`bench/main-reads-*.json`, identical).
- Contract: `capture.py compare` learns `intended/<path>.absent` (a golden file the rewrite does not produce on
  purpose; `PRODUCED` if it appears); `.absent` for `db/cron__executions.db.sql` and `db/projects.db.sql` with REASONS
  rows; `contracts/intended/db/state.db.sql` and its overlay row removed (the fresh file is `main`'s schema).
  `.skills_prompt_snapshot.json` is written by the tools lead's `tools/skills/_snapshot.py` now, so the intended
  layout keeps it.
- Kanban writes (services) and projects writes (services-misc) reviewed: accepted, small asks (sections above and in
  `plans/services.md`). Adoption notes written in the plans of agent, cli, gateway, model, plugins, services, tools.
- Worked example 1, `hermes.cron` (lead idle; cli is running, so not `hermes.cli`; `pm` imports nothing from
  `hermes`, so it cannot take the kernel's types): `record.Job.id: JobId` made by `ids.job_id` (an id that could leave
  `cron/output/` is quarantined), stored records as `JsonMapping`, validators take `object`. The types found three
  crashes: `{**record["repeat"]}` on a hand-edited non-object `repeat` (scheduler tick), `origin.get` on a non-object
  `origin` (`_view.reaches_someone`), iterating a lone number in `context_from` (`_checks.str_list`). Counts
  any 119 -> 80, any_map 85 -> 67.
- `tests/property/test_gateway_session.py` fails at this head (a crash + redeliver runs a message twice); the gateway
  plan already records it at a seed (line 410): not mine.
- be5bfdc4f6 item 1 (lineage callers take/give `SessionId`; ratchet green), 05ed69bf2c cron example, 4c0964d23e lint
  (kernel+store findings 474 -> 32; `table.py` E501 ignored as data, like `cli/table`). Broken variants of the
  overlay removal fail the upgrade properties (`tmp/core4/broken/upgrade-overlay-{not-dropped,drop-stops-at-first}
  .txt`, 2 failures each). Upgrade + lineage properties 6 passed; session/store integration 77 + 58 passed; cron 43
  passed with `main` (differentials included). `test_core_redact` linear-cost timings fail 2-5 of 13 at load
  35-60 (ratio 6.2 against a bound of 6), at the base too. `hermes --version` (5 alternating runs, load ~35):
  this head 43-61 ms, the head before this round's merges 50-68 ms, `main` 215-235 ms: unchanged.
  **Merge point written at the top (4c0964d23e).**

# Round 2 (kept): core, round 2 (kernel `hermes.core` and stores `hermes.store`)

**Merge point: `rw/core` at 30f9a91de2 (item 1 green).** A home any released `main` wrote opens: `state.db` at
schema 1..35 upgrades on open to the rows `main`'s own open leaves, converges when interrupted, and `main` still
opens and reads it (evidence: progress log entry for 30f9a91de2; `tmp/core3/diff-30f9a91de2.txt` 150 passed;
14 of 14 real profile databases, `tmp/core3/real-run2.txt`). Mergeable without the rest of the round.

Lead id `core`. Worktree `/home/dev/workspaces/_refs/wt2/core`, branch `rw/core`, wrapper
`/home/dev/workspaces/_refs/wt2/core.sh`. Scratch `/home/dev/workspaces/_refs/tmp/core3/`. This round's brief
is the kickoff of 2026-12-11 (items: 1 existing homes open, 2 cron/kanban/projects stores, 3 kernel defects,
4 kernel debt). Round 1's plan (store, model, tools, agent) is kept below under "Round 1 archive"; the plan
before this round was saved at `tmp/core3/core-plan-before-r2.md`. A fresh agent resumes from this file plus
`git log rw/core`.

I own `src/hermes/core/`, `src/hermes/store/`, `tests/**/test_{core,store}_*.py`, `scripts/store/`.

## Interface table (`hermes.store`, round 2 additions; `hermes.core` is in `src/hermes/core/README.md`)

| Name | One line |
|---|---|
| `open_state(home_path) -> Database` | `state.db` for writing; created when missing (stamped 35 with the lineage overlay); a file any released `main` wrote is upgraded first, a copy kept in `<home>/backups/state/`. `Database.upgraded` says what the open changed (None: nothing). |
| `open_state_reader(home_path) -> Database \| None` | Read-only; an existing older file is upgraded in place first (never created). |
| `migrate.Step(name, needed, apply, chunked=False)`, `migrate.Plan(steps, version, newest, ledger)`, `migrate.upgrade(path, plan, *, backup_dir, conn=None) -> UpgradeReport`, `UpgradeRefused`, `SchemaTooNew` | The upgrade engine any store file uses (state, cron executions, kanban, projects). |
| `SchemaMismatch` (from `hermes.store`) | A file that cannot be brought up to date: newer than this build, or not a Hermes file; nothing was changed. |

Item 2, decided before built (2026-12-11 08:00 UTC). Layer rule: `hermes.store` cannot import `hermes.cron`, so the
execution records move down into the store and `hermes.cron.ledger` re-exports them unchanged (same names, same
fields as cron's `ledger.py` today); cron then binds `Ledger` to the store's class and deletes `_executions.py`.

| Name | One line |
|---|---|
| `hermes.store.cron`: `Status`, `Source`, `Delivery`, `Owner`, `Execution`, `Claimed`, `Taken`, `Lapsed`, `instant_text` | cron's records as they are in `hermes.cron.ledger` (rw/cron `ledger.py`), moved, not changed. |
| `open_executions(home_path) -> ExecutionLedger` (built 5d0f9f93f8) | `<home>/cron/executions.db` on `main`'s schema unchanged (no `user_version`, WAL, busy 30 s); columns `main` added later are added on open; `main` keeps opening it. |
| `ExecutionLedger` | implements cron's `Ledger` protocol: `claim`, `start`, `beat`, `finish`, `miss`, `settle`, `abandon`, `cancel`, `set_delivery`, `last_scheduled`, `open_rows`, `get`, `history`, `runs`, `close`; each write one `BEGIN IMMEDIATE` compare-and-set returning whether it matched; 1000 terminal rows kept. The SQL is cron's interim `_executions.py` (its specification). |
| `open_deliveries(home_path) -> DeliveryQueue` (built 23f934231a) | `<home>/cron/deliveries.db` on `main`'s schema: `enqueue`, `get`, `take(owner)`, `finish(..., error, suppressed)`, `fence` (`delivering -> unknown`, never retried), `delivering()`. |
| `hermes.store.kanban`: `open_board(db_path, *, zone=None) -> KanbanStore`, records `Task`, `TaskStatus`, `TaskComment`, `TaskEvent`, `TaskRun`, `TaskLink`; `park_deadline(reason, zone)` | (built 90f7f80ead) one board's `kanban.db` (`<root>/kanban.db` is the default board, `kanban/boards/<slug>/kanban.db` the others) on `main`'s schema (tables `tasks`, `task_comments`, `task_events`, `task_links`, `task_runs`, `task_attachments`, `kanban_notify_subs`); readers `tasks(status=None)`, `task(id)`, `comments(id)`, `events(id)`, `runs(id)`; writes added as the services lead asks. `hermes kanban list` is the first caller. |
| `hermes.store.projects`: `open_projects(home_path) -> ProjectStore` (`projects(include_archived=)`, `project(id_or_slug)`, `active_id()`), records `Project`, `ProjectFolder` | (built 90f7f80ead) `<home>/projects.db` on `main`'s schema (`projects`, `project_folders`, `project_meta`, `discovered_repos`); `projects()`, `project(name)`, `folders(project)`; writes as the services lead asks. |

## Item 1: a user's existing home opens

### Restatement

A home directory written by any released `main` (schema 1..35), by an upgrade that was killed half way, or by
`main` and this rewrite taking turns, must open in the rewrite with every conversation, setting and credential
intact, with nothing for the user to do, and it must be possible to say exactly what was changed. Inputs: the
files under the home (and each `profiles/<name>/`): `state.db` at any version and FTS layout, `config.yaml` at any
config version, `auth.json`, `sessions/sessions.json`, the cron, kanban and projects databases. Output: the same
files, brought up to what the rewrite reads, plus a record (inside the file: `state_meta` rows
`hermes.upgrade.<step>`; beside it: a copy taken before the first change; and one line to the user). It must never:
change or drop a row a user wrote; leave a file neither program can read; run a step twice; let two processes
upgrade one file at once; take away `main`'s ability to open the file. What is hard: one version number covers
several on-disk shapes (`main` added columns and tables without bumping, v31 was claimed twice, v3 never existed);
the FTS layout is versioned apart from the schema (legacy inline vs external content, opt-in); a crash can land
anywhere; files are up to tens of GB, so a full-table rewrite holds the write lock for minutes; `main` may run on
the file between two rewrite opens and drop or bypass what the rewrite added.

### What `main` does (research: `tmp/core3/schema-history.md`, `tmp/core3/other-migrations.md`)

- 34 versions on the mainline (1..35, 3 skipped). Releases shipped 4, 5, 6, 8, 11, 13, 14, 16, 17, 19, 22, 23, 25,
  26, 30, 31 (two shapes), 32, 33, maybe 34; the installer cloned `main` and `hermes update` fast-forwarded it until
  6a92a2aa49 (2026-10-09), so every mainline version is a real install. Conclusion: open all of them.
- Kinds of step: additive (2, 4-9, 12-15, 17, 19, 21, 26-28), data (16, 18, 20, 25, 31, 33, 34, 35), table rebuild
  (22; PK heals of `gateway_routing` and `session_model_usage` on every open), FTS rebuild (10, 11 removed; 29/30),
  opt-in FTS layout (23, tracked in `fts_storage_version`), stamp only (24, 32). Since 461ef88705 columns are
  reconciled declaratively on every open; `schema_version` gates data steps only.
- HEAD's guarantees: no backup before migrating (repair alone backs up, `_holder.py:457`); steps idempotent, the
  version stamped once at the end (`_schema.py:1347`); uid backfill resumable by a `state_meta` cursor; no lock
  around the migration (autocommit statements, rebuilds in `BEGIN IMMEDIATE`, FTS rebuild under a file lock);
  **a newer version is opened, never refused** (no `>` check; it applies its own schema and leaves the stamp).
  This last fact is what makes the way back possible: `main` opens a file stamped 36 and lists it (checked on the
  gateway lead's home, `tmp/core3/exp1`).

### References read

- `repos/sqlite-utils/sqlite_utils/migrations.py`: named steps, each step and the record of it applied in one
  transaction, `pending()` read-only. Taken: step + record in one transaction, a read-only "what is missing".
  Rejected: the record as the only truth (a ledger says a step ran, not that its change is still there).
- `repos/llm/llm/migrations.py`: an ordered list of functions keyed by name in `_llm_migrations`; steps check the
  live schema themselves (`m001_initial` adds `chat_id` when missing); not transactional. Taken: steps that look at
  the file before acting. Rejected: no transaction (a crash leaves half a step).
- `repos/datasette/datasette/utils/internal_db.py`: uses sqlite-utils' `Migrations` for its internal database;
  `database.py` uses `PRAGMA schema_version` only to invalidate caches. Nothing more to take.
- Home Assistant's recorder: the sparse clone has only `helpers/recorder.py` (migration in progress / live flags,
  the shape of "tell the user a migration runs"); `components/recorder/migration.py` is not in the clone. From it:
  "live" vs "non-live" migration as a user-visible state. I did not read its code here.
- `main` itself (`persistence/sqlite/_schema.py` `_init_schema`, `_run_data_migrations`, `_reconcile_columns`):
  declarative column reconciliation; version gates for data only. Taken: the same end state. Rejected: statements
  committed one at a time with no lock (a crash between two statements of a rebuild relies on later heals).

### Decisions

| # | Decision | Why |
|---|---|---|
| U1 | Open every `main` version 1..35 and the rewrite's own 36; refuse a newer one with `SchemaMismatch` naming the fix (update Hermes), changing nothing. | Every mainline version is a real install. `main` opens newer files; no `main` ever wrote one (it is frozen at 35), so refusal loses nothing that exists, and a rewrite file from a future build must not be half-understood. |
| U2 | `schema_version` keeps `main`'s meaning ("`main`'s migrations through N applied"). The rewrite stamps 35, never 36; its own additions (two lineage columns, two indexes, ten triggers) are an overlay found by probing the file, not by a number. A file the earlier rewrite stamped 36 is restamped 35. | The way back: `main` sees its own last version and runs nothing; it ignores extra columns and triggers, and the triggers keep the overlay current under `main`'s writes. A number `main` owns is never claimed for something else. |
| U3 | Steps are `Step(name, needed, apply)`: a read-only probe and a change, run in table order, each in its own `BEGIN IMMEDIATE` transaction that probes again first. Data steps of `main` are gated `schema_version < N` and stamp N in the same transaction. | A crash leaves a whole step or none (SQLite DDL is transactional); the rerun finds exactly what is missing; a step's change that another program removed is redone. |
| U4 | A kernel file lock (`state.db.upgrade.lock`) around the run; nothing is locked or written when no step is due. | Two processes upgrade once; a current file opens with no write (the "second open changes nothing" check). |
| U5 | Copy the whole file (SQLite backup API, WAL included) to `<home>/backups/state/state.db.before-upgrade-from-N.<UTC>` before the first change; when the disk lacks room for the copy, go on without it and say so. | The copy is the undo for anything unforeseen; refusing to open a 25 GB history on a nearly full disk would block the user, and every step is transactional, so no copy is not a corruption risk. |
| U6 | The user is told by one WARNING line (`hermes.store`: CLI prints it on stderr; gateway and rpc log it), and every applied step is a `state_meta` row `hermes.upgrade.<step>` = time, source version, copy path. | What was changed can always be said, from the file alone. |
| U7 | Readers (`open_state_reader`, `sessions list`) upgrade an existing file before reading; they never create one. | The rewrite's readers need the overlay; "the user does nothing". |
| U8 | The FTS layout is left as the file has it (legacy inline stays inline, as `main` leaves it until `optimize-storage`); the three trigram scope triggers are installed only on the current external-content layout. | `main` made the layout change opt-in for disk and time reasons; the triggers would fail on the inline table. |

### Versions 1..34 (decided 2026-12-11 after the restart)

Measured first: every fixture (`tmp/core3/fx/<label>/state.db`, built by `scripts/store/main_state_fixtures.py`
from each bump commit's own code) opened by `main` HEAD ends at 35 (`tmp/core3/head/out/<label>.json`, script
`tmp/core3/scripts/head_open_fx.py`). HEAD keeps each file's FTS layout (v1..v10 external on `messages`, v11..v22
inline, v23..v30 external with `tool_calls`), so its end state is not one shape: the judge is "the same rows
`main` leaves", not "the same `sqlite_master`".

| # | Decision | Why |
|---|---|---|
| U9 | The target for an old file is the rows `main` HEAD leaves after opening the same file. Steps follow HEAD's open in order: missing tables, missing columns (declared order, `main`'s reconstruction: type, NOT NULL, DEFAULT), the two primary-key rebuilds (`gateway_routing`, `session_model_usage`), the reset-row marker heal, missing indexes and triggers (never replacing one that exists), `active IS NULL` heal, `main`'s data steps 16, 18, 20, 23, 25, 33, 34, 35, the unique title index (duplicates renamed as `main` does), the uid backfill (chunked, on `main`'s own `state_meta` cursor), the trigram index when absent, the overlay, the stamp. | Equal rows is what "reads back equal" means independent of either reader; `main` remains able to open the file because the file is what `main` itself would have made. |
| U10 | A data step gated `< N` stamps N in its own transaction; the last step stamps 35. | An interrupted upgrade leaves a file whose number is true for `main` too: `main` resumes from there if it opens it next. |
| U11 | FTS layouts are left; only a missing trigram index (files from v1..v9) is created, with `main`'s legacy inline definition and backfilled, as HEAD does. | `main` made layout moves opt-in (hours on large files); search needs both tables to exist. |
| U12 | Not run: `main`'s one-shot legacy refusal repair (`legacy_refusal_repair` key, not version-gated). `main` still runs it the next time it opens the file. A rewrite-only user keeps an old refused turn in a chat's context (the chat stays refused until `/undo`). | Narrow (stored refusals from builds before the fix); recorded as a gap, not hidden. |

### Schema 36 under the operator's test (verdict, 2026-12-11)

The operator's rule for a stored-format change: a strong written argument (what users gain, measured; why it cannot
be had in the existing format), a compatibility layer, and the way back to `main`. Applied to the lineage overlay
(what round 1 called schema 36):

- Gain, measured in round 1: listing 20 of 2,000 sessions 3.94 ms with `main`'s recursive query, 0.89 ms with the
  overlay. About 3 ms per listing; no user perceives it.
- Could it be had in `main`'s format? Yes: `main` computes the same lineage with a recursive query on every listing.
- Compatibility layer: yes (U2..U8: the overlay is added and backfilled on open, restored when `main` drops it).
- Way back: yes, verified: `main` opens and reads a file the rewrite upgraded exactly as the rewrite reads it
  (`main`'s `sessions export` equals the rewrite's byte for byte on 37 version files and 14 real profile databases).
- Costs: ten triggers on every session and message write of every program on the file, `main` included; a lineage
  backfill on the first open; about 140 lines of overlay code and its properties.

Verdict: it fails the "strong argument" part (a small gain available without the change); it passes the other two.
Since the version row is now 35 and `main` neither sees nor needs the overlay, no user is harmed while it stays, so
it does not block item 1. Decision: remove it as slice 1b after item 2's stores: lineage by a recursive query as
`main` does it, an upgrade step that drops the overlay's triggers and indexes (the two columns stay, unused and
harmless, since dropping a column rewrites the table), callers `store/catalog.py`, `tools/sessions/_db.py`,
`plugins/_sessions.py`. The overall lead may overrule (the decision is reversible either way).

## R2 state at the end of this run (2026-12-11 ~08:20 UTC)

Done: item 1 (merge point 30f9a91de2), item 2 (cron executions + deliveries 5d0f9f93f8, 23f934231a; kanban + projects
90f7f80ead; differential 5139df20d4), item 3 (9197007d38; profile identity not reproduced). Not done: item 4 (kernel
lint and file splits; timing checked), slice 1b (overlay removal). Contract `capture.py check`: 493 of 497
(`tmp/core3/contract-final.txt`; MISSING cron executions, kanban, projects databases, home layout differs).
`hermes.store` 4,400 lines of Python + 1,079 of schema data (budget 12k).

## R2: for the overall lead

- Merge point 30f9a91de2 (item 1). Later commits (item 2) are mergeable as they land; each passed its tests.
- 5d0f9f93f8 edits the cron lead's files: `hermes/cron/ledger.py` re-exports the records from `hermes.store.cron`,
  `host.py` and `cli/commands/cron.py` call `open_executions`, `hermes/cron/_executions.py` is deleted. A merge
  with later `rw/cron` work on `_executions.py` is a modify/delete conflict: take the deletion and port the change
  into `hermes/store/cron.py` (or tell me).
- Contract: `db/cron__executions.db.sql` and `db/projects.db.sql` are created in `main` only by the background
  gateway a conversation starts; the rewrite starts none (D1), so they stay MISSING however complete the stores
  are. Either the capture gets a way to say "not produced on purpose" or the judge accepts 2 MISSING with a
  REASONS row. `db/kanban.db.sql` matches as soon as `hermes kanban list` (services) opens a board through
  `open_board` (the fresh file is tested equal to the golden).
- Schema 36 verdict (section above): fails the "strong argument" bar; removal planned as slice 1b, not started.
- Item 4 (kernel debt): not done. `ruff format` on `hermes.core` triples the vertical size (+3,329/-1,093 lines)
  and leaves 377 of the 472 findings (long strings and comments), so it was undone; the rest is hand work.
  `--version` 20 ms, `import hermes.core.home` 10.7 ms (measured, load 7).

## R2 progress log (newest last)

- 2026-12-11: merged rewrite/first-principles at c4491cc3a2; uv sync. Two research agents started (schema history
  of `main`'s state.db -> `tmp/core3/schema-history.md`; other on-start migrations -> `tmp/core3/other-migrations.md`).
- 9197007d38 item 3a: splitter fix (a reopened chunk never starts with a bare fence run); generator widened with
  long fences holding shorter runs; broken variant (old `_closes` check) fails the widened generator without the
  pinned example (`tmp/core3/broken/text-nested-fence.txt`).
- item 3b `test_cli_profile_identity`: 10 seeds x 60 examples pass alone (`tmp/core3/profile-identity-seeds.txt`),
  after the other profile property files in one process, and in the full `tests/property` run
  (`tmp/core3/property-full.txt`: only agent AC10, whatsapp inline code and skill_manage TS05 fail, not mine).
  Not reproduced.
- 0f3beb0207 v35 opens: engine (`store/migrate.py`), overlay (`store/_lineage.py`), plan (`store/_state_upgrade.py`).
- b42b7e10a6 SQ-UPG properties; broken variants fail (`tmp/core3/broken/upgrade-no-second-look.txt`,
  `install-without-backfill.txt`, `backfill-joins-every-child.txt`).
- Next: `main`'s steps for versions 1..34 (fixtures from each bump commit: `tmp/core3/dbs/`, scripts
  `tmp/core3/scripts/`; to be committed as `scripts/store/main_state_fixtures.py`), differential vs `main` HEAD.
- Restart (2026-12-11, after the usage stop): the wip commit d1dd373c7c held `scripts/store/main_state_fixtures.py`;
  it had run to completion (`tmp/core3/fx/`, 37 labels, 17 sessions / 27 messages each). Store and text tests
  pass at head. Merged rewrite/first-principles (c25b8e7891), uv sync. HEAD opens every fixture to 35 (U9 above).
  Building `store/_state_main.py` (U9..U11) next.
- 30f9a91de2 item 1: `store/_state_main.py` (`main`'s steps 1..35, U9..U11), engine: chunked steps, foreign keys
  off during an upgrade, no copy when the disk has no room (U5 as planned; the code had refused). Judges, all green:
  `tests/differential/test_store_upgrade_vs_main.py` 150 passed (fixtures built by the lever script inside the run,
  `tmp/core3/diff-full.txt`): rows equal `main`'s open for all 37 version files, exports equal both ways, second open
  writes nothing, cut after every step (before and inside its transaction) converges, a process killed at a random
  moment converges, 200 random histories upgrade to `main`'s rows (`UPGRADE_DIFF_CASES=200`), a newer file is refused
  untouched. Real homes (copies, `tmp/core3/scripts/real_homes.py`, counts only in `tmp/core3/real-run2.txt`): 14 of
  14 profile databases (all schema 34) OK on the same checks, upgrade 0.04..0.78 s. Gateway home: strict xfail now
  passes, mark removed. `capture.py check --only db,turns`: state.db and 36 turns match; 3 db MISSING (item 2).
  Broken variants: v35 step skipped and a version gate ignored fail the rows test (`tmp/core3/broken/upgrade-*.txt`);
  a uid cursor that is not read never converges (the open hangs; killed). The random test itself found a real
  divergence while being written (v16's two statements are one best-effort unit in `main`), fixed.
  Search on v1..v9 files differs on purpose (REASONS row: `main` leaves that index failing FTS5's integrity-check).
- 3a2093d06b merge point note (empty commit; this plan is outside git). Merged rewrite/first-principles (cron landed).
- 5d0f9f93f8 item 2a: `hermes.store.cron` (records moved from `hermes.cron.ledger`, which re-exports them;
  `ExecutionLedger` = cron's interim SQL + retention 1000; `open_executions(home)`), schema file byte-equal to
  `main`'s; cron bound (host, `cron list`/`runs`, occurrence property) and `hermes/cron/_executions.py` deleted:
  cron's 38 tests + `test_cron_cli_vs_main` pass; `tests/integration/test_store_cron.py` (fresh = golden, a
  first-release file upgrades to golden text with rows, second open writes nothing, claim once / reclaim fences).
  For the cron lead: you no longer own `_executions.py`; bind new code to `hermes.store.cron.open_executions`.
  Contract: `db/cron__executions.db.sql` and `db/projects.db.sql` stay MISSING in the capture: in `main` the
  background gateway a conversation starts creates them (checked: `main`'s `cron list` and `kanban list` do not;
  `kanban list` creates `kanban.db`), and the rewrite starts no gateway for `-z` (D1). Matching them would mean a
  read command creating files to please the judge; the overall lead must decide how `contracts/intended` says "not
  produced" (see "For the overall lead"). Not yet: `deliveries.db` (needs `main`'s `cron/delivery_queue.py` DDL).
- 90f7f80ead item 2b: `hermes.store.kanban` (`open_board(path, zone=)`, `KanbanStore.tasks/task/comments/events/runs/
  links`, records `Task`, `TaskRun`, `TaskComment`, `TaskEvent`, `TaskLink`, `TaskStatus`, `SORT_ORDERS`,
  `park_deadline`) and `hermes.store.projects` (`open_projects(home)`, `ProjectStore.projects/project/active_id`,
  `Project`, `ProjectFolder`). Upgrade steps = `main`'s probes (no version in either file). Judges:
  `tests/integration/test_store_boards.py` 9 passed (fresh = golden for both; an old board upgrades as `main`
  does; marker grammar); real homes (copies, counts only, `tmp/core3/realb-run1.txt`): 17 of 17 kanban/projects
  databases end with `main`'s columns and rows after our open, and a second open writes nothing. A helper is
  building historical fixtures for both (`scripts/store/main_{kanban,projects}_fixtures.py`) for a differential.
  For services: `hermes kanban list` is still NotBuilt; build it on `open_board` (it creates `kanban.db`, which
  also makes the contract's `db/kanban.db.sql` match: the fresh file equals the golden, tested).
- 5139df20d4 levers `scripts/store/main_{kanban,projects}_fixtures.py` (helper agent; 23 board shapes + HEAD, projects
  1 shape + HEAD) and `tests/differential/test_store_boards_vs_main.py`: 26 of 26 equal `main` HEAD's open (tables,
  column order, rows, indexes), second open writes nothing. Found by the helper: `main`'s venv serves HEAD modules
  to an old tree through its editable install; the state lever now refuses that (rebuilt: same 37 shapes).
  Regression (`tests/integration` + `tests/property`, `-k store/session/catalog/cron/profile/identity`): 470 passed.
- 23f934231a item 2c: `open_deliveries(home) -> DeliveryQueue` (`enqueue(execution_id, job_json, content, *,
  for_failure, now)`, `get`, `take(owner, execution_id=None)`, `finish(execution_id, owner, *, error, suppressed,
  now)`, `fence(execution_id, error, now)`, `delivering()`; records `QueuedDelivery`, `DeliveryStatus`). The caller
  redacts `error` (its `Redactor`) and decides owner liveness for `fence`, as `main`'s gateway does. Difference:
  `created_at`/`finished_at` written in UTC (`main`: the configured zone); ordering uses `julianday`, same result.


## Round 1 archive (store, model, tools, agent)


Lead id `core`. Worktree `/home/dev/workspaces/_refs/wt2/core`, branch `rw/core`, wrapper
`/home/dev/workspaces/_refs/wt2/core.sh`. Brief: `notes/briefs/FRESH.md` (+ COMMON.md). Scratch:
`/home/dev/workspaces/_refs/tmp/core2/` (`scripts/turn.py PREFIX CASE DIR` runs one capture case and
keeps its home; `scripts/resume_main.sh HOME` runs `main`'s `sessions list --all` and
`chat --resume <id> -q` against HOME with the fake provider). A fresh agent resumes from this file
plus `git log rw/core`.

I own `src/hermes/{store,model,tools,agent}/`, `tests/**/test_{core,agent,model}_*.py`,
`tests/integration/test_agent_session.py`, `tests/conftest.py`.

## Interface table

Import from the package root only (`from hermes.agent import Session`). Everything below is in
the root's `__all__`. "Grows" says where the next leads extend it; nothing else is promised.

### For `rpc`, `cli`, `gateway`, `cron`: run a conversation (`hermes.agent`)

| Name | One line |
|---|---|
| `Session.open(home, *, environ, cwd, options=SessionOptions(), packages=None, session_id=None) -> Session` | New conversation in *cwd*: resolves the route, syncs bundled skills, pins tools[] and the system prompt. Nothing is stored until the first message. A client that mints ids passes `session_id`. |
| `Session.resume(home, session_id, *, environ, cwd=None, options=SessionOptions(), packages=None) -> Session` | Continue a stored session: its prompt and tools[] are the pinned bytes, its rows are repaired once at load (an open tool round gets "outcome unknown"). Raises `SessionNotFound`. |
| `Session.run_turn(text, on_event=None) -> TurnResult` | Blocks until the model answers, fails, hits its budget or is interrupted. One turn at a time: a second caller gets `SessionBusy`. |
| `Session.steer(text) -> bool` | From any thread: the running turn delivers *text* as its own user row right after the next tool results, exactly once, or hands it back in `TurnResult.unsent_steers`. False when no turn runs. |
| `Session.interrupt(reason="interrupted") -> bool` | From any thread: cuts the model stream, kills the running command, ends the turn with `INTERRUPTED`. False when no turn runs. |
| `Session.close()` / `with Session...` | Interrupts, then closes the store. |
| `Session.id`, `.route`, `.surface`, `.transcript` | The session id (`YYYYmmdd_HHMMSS_xxxxxx`), its `Route`, its pinned `ToolSurface`, its `Transcript`. |
| `SessionOptions(source, platform, oneshot, model, provider, reasoning, toolsets, skills, usage_file, yolo, accept_hooks, pass_session_id, checkpoints, ignore_user_config, ignore_rules)` | How to open: `source` is `sessions.source` (cli, tui, oneshot, telegram...), `platform` picks toolsets and prompt hints. The CLI parses its flags into this once (`toolsets`/`skills` split on commas, `--safe-mode` folded in). |
| `EventSink = Callable[[Event], None]` | Called on the turn's thread, in order, one at a time. |
| `Event` = `TextDelta(text)` \| `ReasoningDelta(text)` \| `ToolStarted(call)` \| `ToolFinished(call, status, content)` \| `Retrying(reason, delay, attempt)` \| `UsageReported(usage)` \| `RowStored(row, message_id)` \| `Compacted(tokens_before, tokens_after, rows_summarized)` \| `TurnEnded(result)` | Every `ToolStarted` gets its `ToolFinished` (also on interrupt); `RowStored` after each commit, before anything acts on the row; after `Compacted` re-read the history (the rows were replaced in place); `TurnEnded` is last, exactly once. |
| `TurnResult(reason, text, error, api_calls, unsent_steers)`, `EndReason` (answer, model_error, budget, truncated, interrupted) | How a turn ended. |
| `SessionNotFound`, `SessionBusy` | Errors of the two calls above. |
| `run_oneshot(prompt, home, options, *, environ, cwd) -> int` | `hermes -z`: exit 0 answered, 1 failed, 2 a flag this build cannot honor (said before any request), 130 interrupted. |

How a server drives it (the shape `tests/integration/test_agent_session.py` exercises):

```python
from hermes.agent import Session, SessionOptions, TextDelta, ToolStarted, TurnEnded
session = Session.resume(home, sid, environ=env) if sid else Session.open(home, environ=env, cwd=cwd,
                                                                            options=SessionOptions(source="tui", platform="cli"))
worker = threading.Thread(target=session.run_turn, args=(text, publish))  # publish(event) -> your queue/socket
worker.start()
session.interrupt()        # from the RPC thread; the turn ends INTERRUPTED, TurnEnded is still published
```

For `rpc`'s `TurnHost` (plan rpc.md "Interfaces I need from core"): `text`/`reasoning` are
`TextDelta`/`ReasoningDelta`; `tool_started` is `ToolStarted`; `stored` is `RowStored` (the
`messages.id`; a uid the host mints is not taken yet: the `uid` column is filled by the schema's
trigger); `cancel` is `Session.interrupt()`; `open(home, id, create)` is `Session.resume` /
`Session.open(session_id=)`; `take_steer` is `Session.steer` (the session owns the inbox). Not
yet: `ask` (approval, clarify, secret), `tool_progress`, `message_started`.

Grows: queued input (rpc, gateway), server-to-client requests for approval
and clarify (an `ask` callable in `SessionOptions` or `open`, owned with the approval lead),
`Session.compact()` and a `COMPACT` phase in the turn (compression lead), child sessions for
delegation (`SessionOptions.parent`), title and end-of-session bookkeeping. Events gain kinds; a
sink must ignore kinds it does not know.

### For compression, memory, delegation: the transcript (`hermes.agent`)

| Name | One line |
|---|---|
| `Transcript(system, sink=None)` | The one owner of "every tool call gets exactly one result, its own, in the run right after it". Rows are the wire shape; `sink(row, RowMeta)` stores each row before anything acts on it. |
| `.append_user(text)`, `.append_assistant(turn) -> calls`, `.start(call_id)`, `.add_result(call_id, outcome) -> bool`, `.close_open(reason) -> ((call, outcome), ...)` | The only ways to add rows. A late or duplicate result returns False; `IllegalAppend` is a caller bug, never repaired. |
| `Transcript.restore(system, rows, sink=None)` | The one load-time repair. |
| `.wire()`, `.messages`, `.pending()`, `.system` | The request messages (system first), the rows, the open call ids. |
| `.replace(system, rows)` | Compaction's commit: a new prompt and rows, refused while a round is open or when the rows are not a valid conversation. |
| `CompactionPolicy.from_config(config)`; `compaction.plan(rows, policy, first=)`, `compacted(rows, cut, summary)`, `summary_request(rows, today=)` | When to compact and how; the pure parts the compression lead extends. |

Grows: the compression lead's richer summary input and appendices behind `summary_request` and
`compacted`; manual `/compress` as `Session.compact(focus=None)`.

### For other model wires, credentials, fallback (`hermes.model`)

| Name | One line |
|---|---|
| `resolve(model_section, agent_section, environ) -> Route` | Config `model` + `agent` + environment to a route. `RouteError(problem)` with `RouteProblem.UNSUPPORTED` (no provider row yet) or `MISSING`. |
| `Route(provider, model, endpoint, api_mode, api_key, reasoning_effort, headers, timeout)`, `ApiMode`, `Secret` | One resolved way to call a model; a switch replaces the whole value. |
| `complete(route, request, environ, *, on_delta=None, cancel=None) -> AssistantTurn` | One streaming call. Raises `ModelError` (classified) or `Cancelled`. |
| `ChatRequest(messages, tools)`, `AssistantTurn(text, tool_calls, finish, usage, reasoning, truncated)`, `ToolCall(id, name, arguments)`, `Usage`, `Finish`, `TextDelta`, `ReasoningDelta`, `Delta` | The data a wire turns into a body and folds a stream into. |
| `ModelError.classified -> Classified(reason, status, message, retry_after)`, `Reason`, `Action`, `classify(status, message, retry_after)` | Why a call failed and the first recovery step, one table (`REASON_ACTIONS`). |
| `Cancel` (`set(reason)`, `is_set`, `wait(t)`, `check()`, `on_cancel(hook)`), `Cancelled` | The stop signal of one unit of work, set from any thread. |
| `canonical_arguments(text) -> str \| None` | The stored and resent form of a call's arguments. |

Grows: rows in `resolve.PROVIDERS` (one per provider, data), `wire/<name>.py` per `ApiMode` with
`complete` dispatching on `route.api_mode`, credentials behind `Route.api_key`, the full wording
table behind `classify`, a fallback chain as a list of routes, context length (lazily, never before
the first request).

### For tool families, backends, approval, MCP (`hermes.tools`)

| Name | One line |
|---|---|
| `ToolSpec(name, toolset, schema, handler, available, render, deferred, parallel_safe, max_result_chars)` | One tool as a row; `handler(args, ctx) -> str` named as `"module:function"` (imported on first call) or a callable (MCP, plugins). |
| `build_surface(ctx: SurfaceContext, *, context_length=None) -> ToolSurface` | Select, check availability, render, sanitize, defer behind tool_search. |
| `ToolSurface` (`tools`, `names`, `lookup(name)`, `served(name)`, `to_json(version)`, `pinned(text)`) | The pinned tools[] of one conversation; `pinned` restores a stored pin byte for byte. |
| `SurfaceContext(platform, model, provider, oneshot, config, environ, enabled_toolsets, disabled_toolsets, packages)` | All a surface build may read. |
| `ToolContext(home, cwd, environ, config, session_id, platform, state, packages, cancel, turn)` | All a handler may read; `cancel` is set when the turn is interrupted; `turn` numbers the user turn. |
| `normalize(call, surface) -> ToolCall`, `run_tool(call, surface, ctx) -> ToolOutcome` | The name the transcript records; one call to its one result (never raises). |
| `ToolOutcome(content, status)`, `Status` | The result and how it was produced. |
| `Provisioner` (`available(name)`, `supported(name)`, `ensure(name)`), `NoProvisioner`, `ProvisioningUnavailable` | Optional packages ("extras"); `pm.Extras` has this shape, pass it as `packages=`. |
| `threats.scan(text, scope)` (module `hermes.tools.threats`) | The injection screen for text entering the system prompt (context files, SOUL.md, memory). |
| `restore_todos(rows, state) -> bool` | A resumed conversation's todo list from its newest paired todo result. |
| `ConversationState` | Mutable state one conversation's tools share. |
| `sync_bundled_skills(home, *, config=None, environ=None)` | Keep the home's bundled skills in step with `.bundled_manifest`. |

Grows: spec rows and handlers per family (`specs/<family>.py` + JSON), an execution backend on
`ToolContext` (local today, inside `exec/`), an approval gate inside `run_tool` before the handler,
MCP specs with callable handlers.

### For sessions list/search, gateway, cron (`hermes.store`)

| Name | One line |
|---|---|
| `open_state(home_path) -> Database` | `state.db`, created on schema v36 (`contracts/intended/db/state.db.sql`) when new. |
| `Database` (`write(fn)`, `read(fn)`, `close()`), `StoreError`, `StoreBusy`, `SchemaMismatch` | One writer connection per file per process; each write one `BEGIN IMMEDIATE` transaction with bounded retry. |
| `SessionStore(db)`: `create(record, first) -> message_id`, `append(session_id, message, usage) -> message_id`, `load(session_id) -> StoredSession \| None`, `replace_active(session_id, rows, system_prompt, tool_surface)`, `end(session_id, reason, at)` | Sessions and their rows; compaction in place archives the active rows (`active = 0, compacted = 1`). |
| `SessionRecord`, `MessageRecord`, `UsageDelta`, `StoredSession` | Typed rows. |

Grows: listing and search (the `sessions` lead), end/title/lineage writes, migration of v35 files
on open, the other databases (cron, kanban) as their own schema files.

### Interfaces I added for others

- `hermes.tools.Provisioner` for `pm` (lead `pm`): `available(name)`, `supported(name)`,
  `ensure(name)`, the shape of `pm.Extras` in pm.md, so `Extras` plugs in as is. Until it is
  passed, `NoProvisioner` answers False / True / raises `ProvisioningUnavailable`, which keeps the
  stock tools[] equal to `main`'s. Wire `pm` in by passing `packages=` to `Session.open/resume`.
- `hermes.agent.SessionOptions` for `cli` (lead `cli`, `src/hermes/cli/commands/oneshot.py`): the
  `-z` handler builds it and calls `run_oneshot(prompt, home, options, environ=ctx.environ,
  cwd=Path.cwd())`; I changed that call site. `hermes chat -q` / `--resume` should build the same
  type and use `Session.open` / `Session.resume`.

## Judges

- `python3 scripts/contracts/capture.py check --only turns,db,home --hermes '/home/dev/workspaces/_refs/wt2/core.sh /home/dev/workspaces/_refs/wt2/core/.venv/bin/hermes'`:
  turns 36/36 and `db/state.db.sql` must match. The other three db files and `home/layout.txt`
  depend on commands other leads own (see "For the overall lead").
- `main` opens what we write: `tmp/core2/scripts/resume_main.sh HOME` lists the session
  (`sessions list --all`; `main` hides `oneshot` sessions without `--all`) and resumes it.
- `pytest tests/property/test_agent_* tests/integration/test_agent_session.py tests/integration/test_core_* tests/e2e`.

## Slices

| # | Slice | Judge | Budget | Done |
|---|---|---|---|---|
| R1 | `hermes -z` runs again: one options type, `Provisioner`, deps, skills path, tests collect | turns 36/36, state.db | 200 | c9555c191b |
| R2 | `Session` API (open, resume, run_turn, interrupt, events), `Cancel`, package roots with `__all__`, model below tools | session tests, turns 36/36 | 700 | e08aa517c2 |
| R3 | review of the earlier run's code (moved code rewritten, rule 5) | turns 36/36, tests; old vs new on random inputs (`tmp/core-review/`) | -1,000 | 7715d58e6a, 6f82827ff5 |
| R4 | widen: interrupt kills a running command (a53d4bea2d); `main` resumes our session (6f12e7fd33); AC15 accumulator (233decf2de); `Session.steer` (d10b7b8586); todo_list and memory handlers, differential vs `main` (3bc8ec74fc, b4ff020a64); next: skill_manage, session_search, process_manage, the rest | e2e per handler vs `main` | 2,500 | partly |
| R5 | compaction in place (formal/turn_tool_pairing, formal/cache_prefix): trigger, cut, summary, archive, re-pin | AC10/AC11 property, session integration | 1,500 | c526b25cb9 (structural; see gaps) |

## Decisions

| # | Decision | Why |
|---|---|---|
| D1 | `-z` starts no gateway (`contracts/intended/home/layout.txt`). | `main`'s gateway costs ~7 of 9 s and nothing printed depends on it. |
| D2 | No metadata request before the first chat request. | `main` makes 18; none is needed to answer. Context length is read lazily when compression lands. |
| D3 | Tool schemas stay JSON data under `tools/specs/`. | FRESH rule 1 allows schema data. |
| D4 | The store's DDL is a data file equal to the intended v36 schema text. | The schema text is a contract (`sqlite_master`). |
| D5 | `ToolCall` lives in `hermes.model`; `tools` imports `model`, never the reverse. | FRESH layer order: store, model, tools, agent. |
| D6 | Interrupt is a `Cancel` per turn whose hooks cut the HTTP socket and kill the child process group. | A stop must reach a blocked read at once, not at its next timeout. |
| D7 | Load-time repair is in memory only and deterministic; the stored rows stay what happened. | Every load repairs to the same bytes, so the cache prefix holds across resumes. |
| D8 | Flags whose feature is absent (`--usage-file`, `-s`, `--checkpoints`, `--accept-hooks`) exit 2 before any request. | Running without them would quietly do less than asked. |
| D9 | `browser-harness` and `ruamel.yaml.clib` are dependencies (pins from `main`). | The stock tools[] lists browser_exec when browser-harness is importable; the config reader uses the C parser. |

## Compaction: what matches `main` and what does not yet

Matches (`main` survey in this run, file:line in the Explore report kept in the progress log):
trigger formula (`compression.threshold` raised to 0.75 under 512K, 64K floor, 85% cap,
`threshold_tokens` cap, `model.context_length` else 256,000), lean tail budget (2.5% of the window,
10K-25K, at most half the trigger, at least 8 rows), `protect_first_n` on the first compaction only,
in place (`active = 0, compacted = 1`, same session id), the summarizer's instructions text (rendered
from `main`, `agent/compaction.json`), `SUMMARY_PREFIX` and the end marker, merge in front of the
first tail user row, the date anchoring, overflow error -> compact and retry up to `max_attempts`,
one real usage reading before another decision.

Not yet (for the compression lead): the source turns are sent as one text block, not as typed
turns; no `## Anchor Index` / `## User Messages` / `## Context Recovery` appendices; no iterative
"updating a previous summary" form; no deterministic fallback summary on failure (a failed summary
leaves the conversation unchanged); no cooldowns after failures; no in-flight request restatement;
no printed notices (hosts get the `Compacted` event); `agent.max_tokens` is the only output
reservation; tokens are estimated at four UTF-8 bytes each (no CJK rule).

## For the overall lead

- `contracts/intended/` cannot say "this file is not produced": `db/cron__executions.db.sql` and
  `db/projects.db.sql` come from `main`'s gateway, which D1 removes, so they read MISSING.
  `db/kanban.db.sql` and most of `home/layout.txt` come from the warm-up commands (`sessions list`,
  `cron list`, `kanban list`, ...) that other leads own.
- `cli/commands/oneshot.py`: I changed the call to `run_oneshot(prompt, home, SessionOptions(...),
  environ=, cwd=)`; `rw/cli` renamed `Decline` to `NotBuilt` there, so the merge needs both.
- `rw/rpc` edits my `hermes.store` (`MessageRecord.uid`, `insert_session`, `catalog`, `admissions`);
  I changed `SessionStore.create` (returns the message id), added `load`, `replace_active`, `end`,
  `SessionRecord.parent_session_id`: expect a merge in `store/records.py` and `store/sessions.py`.
- Home skeleton: `main`'s boot creates `SOUL.md` (seeded with the default identity), `memories/`,
  `sessions/`, `logs/`, `cron/output/`, `hooks/`, `pairing/`, `audio_cache/`, `image_cache/`,
  `backups/`; nothing on the new tree does yet (`home/layout.txt`). It belongs with home/boot (cli or
  kernel), not the agent.
- `tests/property/test_core_fs.py::test_text_means_the_same_with_any_bom_or_line_ending` fails on
  text `"\x00"` with a UTF-16 BOM (kernel, not mine).
- `capture.py` reads its request log with `splitlines()`: a reply holding U+0085 or U+2028 breaks the
  judge.
- The `cli` tests (`tests/integration/test_cli_*.py`) still drive the old tree (legacy handoff,
  `HERMES_ASSERT_NEW`); they fail on the base too. `tests/property/test_model_read_surfaces.py`
  runs `python -m hermes_cli.main auth list`, which no longer exists.

## Measurements

`hermes -z 'Say hi.'` against the scripted provider, fresh home per run, 5 runs per side alternating
(`tmp/core2/scripts/bench_oneshot.py`, rows in `tmp/core2/bench-r2.json`), load1 about 4 (other
leads' test runs). At e08aa517c2:

| | wall median | range | requests before the first chat request | modules imported (foreground process) |
|---|---|---|---|---|
| `main` | 6.24 s | 5.94-6.38 s | 18 | 1,016 (plus the gateway it starts) |
| rewrite | 0.32 s | 0.30-0.34 s | 0 | 311 |

At the end of the run (2247d31d3b, `tmp/core2/bench-final.json`, load1 about 5): `main` 6.49 s
(6.12-7.32), 18 requests before the first chat request, 1,016 modules; rewrite 0.30 s (0.30-0.33),
0 requests, 316 modules.

What limits the new number (cProfile, `tmp/core2/scripts/profile_oneshot.py`, 0.30 s in process):
`Session.open` 0.20 s, of which the Python toolchain probe for the prompt (5 child processes,
0.13 s) is the critical path; it overlaps the bundled-skills sync and surface build (0.11 s, most of
it parsing 88 SKILL.md frontmatters, read twice: sync and index). Imports about 0.11 s. The chat
request and three SQLite commits are the rest.

## Line counts (`find ... -name '*.py' | xargs cat | wc -l`)

| After | store | model | tools | agent | data (JSON, SQL) |
|---|---|---|---|---|---|
| R1 | 303 | 758 | 6,487 | 2,569 | 2,554 |
| end of run (1427d7087a) | 333 | 759 | 7,638 (todo 228, memory 586 new) | 2,934 | 2,560 |

## Progress log

- R1 c9555c191b: turns 36/36, state.db matches intended; `main` lists and resumes the session.
- R2 e08aa517c2: Session API; turns 36/36; session tests (events, interrupt during a request, resume extends the last request, crash mid-tool repaired at load).
- a53d4bea2d interrupt kills a running command; 7715d58e6a docstrings; 6f12e7fd33 differential vs `main` (lists and resumes our session); 233decf2de AC15.
- 3f16d383aa RowStored, `open(session_id=)`; d10b7b8586 `Session.steer` (AC9 property + broken variant).
- R5 c526b25cb9: compaction; turns 36/36; AC10/AC11 property + broken variant; integration test compacts and resumes.
- `capture.py` reads its request log with `splitlines()`, which splits on U+0085 and U+2028 inside a JSON line: a reply holding one breaks the judge (found by the AC3 property; my tests split on "\n").

## From the overall lead (2026-12-11): the operator's own home is the acceptance test
- Operator, on the upgrade blocker: "gotta be able to use it with my existing ~/.hermes". So the bar for item 1 of your round
  is a real, long-lived home with real history, not only homes generated today. You must NOT read or write `~/.hermes`
  yourself (it is outside the workspace and holds the operator's credentials and conversations). The overall lead is asking
  the operator for permission to make a private copy under `_refs/`; if granted, its path will be written here and it becomes
  the last judge: it opens, every session reads back, nothing is lost, and `main` still opens it afterwards. Design for homes
  you have not seen: old schema versions, half-finished upgrades, files `main` no longer writes.
- Operator, same day: "I'm ok with compat shims if a strong argument is made for something totally new, but it has to be a
  strong argument." So the default is that an existing home opens as it is, in `main`'s formats. If you conclude a stored
  format should change (as schema 36 already did for session lineage), the change needs a written argument in your plan the
  operator can judge (what users gain, measured; why it cannot be had in the existing format), a compatibility layer so old
  data keeps working without the user acting, and the way back to `main`. Without all three, keep `main`'s format. Apply the
  same test to schema 36 itself and say whether it passes.

## Asked by cron (lead `cron`, 2026-12-11)

cron needs `<home>/cron/executions.db` and `<home>/cron/deliveries.db` from `hermes.store`, on `main`'s schemas
unchanged (`contracts/db/cron__executions.db.sql`; deliveries DDL in `_refs/tmp/cron/survey-formats.md` §5), no
`user_version`, WAL, busy timeout 30 s. `main` must keep opening both files. The interface cron codes against is
`hermes.cron.ledger.Ledger` (records `Execution`, `Owner`, `Status`, `Claimed`, `Taken`); the interim
implementation with the SQL for every operation is `hermes.cron._executions.SqliteLedger` (rw/cron). When yours
lands with the same operations, cron binds to it and deletes its own.

Every write is one `BEGIN IMMEDIATE` transaction and a compare-and-set that reports whether it matched:

| Operation | SQL shape | Notes |
|---|---|---|
| `claim(job_id, scheduled, source, owner, now, lapsed) -> Claimed \| Taken` | read the row for `(job_id, scheduled_instant)`; none: INSERT `claimed`; a `claimed` row whose holder `lapsed(row, now)`: UPDATE it to a **new id** and the new owner (`WHERE id=:old AND status='claimed'`); else `Taken(row)` | the schema has no unique index (main's file), so check-then-insert must be in one immediate transaction; `scheduled=None` (manual run) always inserts |
| `start(id, now)` | `status='running'` WHERE `id AND status='claimed'` | False = fenced out by a reclaim |
| `beat(id, now)` | `progress_at` WHERE `id AND status IN (claimed, running)` | False = the claim is lost |
| `finish(id, status, error, delivery, now)` | WHERE `id AND status IN ('running','unknown')` | an `unknown` row may still get its real outcome from the same id |
| `miss(job_id, scheduled, reason, owner, now)` | INSERT `missed` (source `scheduler`) unless any row exists for the occurrence | |
| `settle(row, reason, now)` | `unknown` WHERE `id AND status='running' AND progress_at IS :seen` | |
| `abandon(row, reason, now)` | `missed` WHERE `id AND status='claimed' AND progress_at IS :seen` | |
| `cancel(id, reason, now)` | `cancelled` WHERE `id AND status IN (claimed, running)` | |
| `set_delivery(id, expected, outcome)` | `delivery_outcome` WHERE `id AND delivery_outcome IS :expected` | |
| reads | `last_scheduled(job_id)`, `open_rows()`, `get(id)`, `history(job_id, limit)`, `scheduled_runs(job_id, since)` | |

`scheduled_instant` is UTC isoformat with `+00:00` (as `main` writes it); compare instants, not other spellings.
Retention as `main`: keep 1000 terminal rows. deliveries.db: `enqueue(execution_id, job_json, content,
for_failure)`, `take(owner) -> row` (pending -> delivering with owner columns), `settle(id, status, error)`,
dead-owner sweep `delivering -> unknown` (never retried), as in `main`'s `cron/delivery_queue.py`.

## From the overall lead (2026-12-11 07:30 UTC): real homes are here, and they are schema 34
- The operator placed redacted copies of three real homes at `/home/dev/workspaces/_refs/hermes-homes/{home-a,home-b,home-c}`
  (permission granted; this replaces the earlier "not yet given"). Rules, the operator's: the directory is read-only reference
  data; `cp -a` a home to a scratch directory under `_refs/tmp/` before running anything; `~/.hermes` itself stays untouched.
  They are private: nothing from them goes into the repository, a fixture, a test's expected output, or a report beyond counts
  and command names.
- **Every `state.db` in them is schema version 34**, not 35 (root and 13 profile databases, up to 164 MB), so real installs
  are at least one version behind the frozen `main`. Your version table must cover what real installs hold: find how far back.
  They also hold what generated homes never do: `state.db.retired-wal-*` artifacts, `kanban.db-wal`/`-shm` left behind,
  zero-byte `cron.db`, `cron/jobs.db`, `hermes_state.db`, `async_delegations.db`, macOS AppleDouble `._state.db` files beside
  every database (4 KB, not databases), `.deleted` under `profiles/`, an empty profile directory, stale `.lock` files, many
  `.bak*` copies, and other databases with no schema table (`kanban.db`, `projects.db`, `shared-state.db`,
  `verification_evidence.db`, `response_store.db`, `cron/executions.db`, `cron/deliveries.db`, `cron/notepad.db`).
- The harness: `python3 scripts/compat/homes.py --fixtures /home/dev/workspaces/_refs/hermes-homes --scratch
  /home/dev/workspaces/_refs/tmp/<yours> --hermes '<wrapper> <tree>/.venv/bin/hermes'` (on the main branch). First run there:
  PASS 149 of 435; `sessions list` and `sessions stats` refuse on all 14 profiles for the schema version. These homes are
  now the last judge of your item 1: every database opens, every session reads back, a second open changes nothing, and
  `main` still opens the copy afterwards. A compatibility lead (`plans/compat.md`) owns the harness and the non-store
  failures; the stores are yours.

- compat (2026-12-11): real homes. 10 of 14 profiles' `config.yaml` are v56 (one step behind). `main` migrates at
  every start (with `.bak` + `backups/config/`), so it reads them as v57; this build reads them unmigrated
  (`ConfigStore.load` applies no step), so a v56 file's stale default (v57: `delegation.max_iterations: 250` -> unset)
  is honoured here and not in `main`. The ladder itself runs clean in memory on all 40 `config.yaml*` generations of
  the three homes (v26..v57, no error, no refusal; effects only on v26-v48). Suggest applying the ladder in memory
  on load (no write) so old files mean what `main` makes them mean. Also: every real `state.db` is v34 (F1, known).
- compat (2026-12-11), concrete case for the note above: 3 of the 10 v56 profiles still carry
  `delegation.max_iterations: 250` (the old default). `main` reads them as unlimited after its v57 step; this build
  caps their subagents at 250 iterations. Same class: any future ladder step is silently skipped for a user who
  never runs `hermes config migrate` (which refuses v<57 today, cli.md).
- compat (2026-12-11): F1 is not only `sessions`: `hermes -z` (and so any chat) on every real profile dies with a raw
  traceback, `hermes.store.db.SchemaMismatch: .../state.db has schema 34, this store writes 36`, from
  `agent/_open.py` `open_state`. Until v34 opens, the error should at least reach the user as one line.
- compat: `ConfigStore.update` deleting a key inside a flow mapping (`model: {provider: x, base_url: y}`) re-emits the
  mapping in block style; `main` keeps the flow style. Cosmetic, user-visible in their own file.

## Asked by services-misc (helper of `services`, 2026-12-11): review the `projects.db` writes

Branch `rw/services-misc` adds typed writes to `hermes.store.projects` for `hermes project` (12 verbs; judged
against `main` on every `projects.db` of the three real homes). Please review the SQL (each op one `Database.write`):
`ProjectId`/`ProjectSlug`/`FolderPath` NewTypes; `NewProject`; `DuplicatePrimary`; `ProjectStore.create` (unique slug
and the unarchived-duplicate-primary check inside the insert transaction, as `main`'s f378a8fb3b intends),
`.rename`, `.set_board`, `.set_archived` (one-column `UPDATE`), `.add_folder` (`INSERT OR IGNORE`, label, primary
when asked or when none), `.remove_folder` (re-points the primary to the oldest folder, else `primary_path = NULL`),
`.set_primary`, `.set_active` (`project_meta.active_id` upsert/delete). One reader change: `project()` looks a slug
up lowercased, as `main`'s `get_project`. Not touched: the open/upgrade plan, `discovered_repos` (desktop's).
Status: **reviewed by core (round 3), accepted** (rw/services 803b47f551, which merged it). Each write is one
transaction; the duplicate-primary check and the unique slug run inside the insert's transaction; the primary is
moved in both places by one helper. Small asks: `remove_folder` picks the next primary by `added_at` alone (ties
between folders added in the same second are in no defined order: add `, rowid`); `create`'s `p_<8 hex>` id can
collide (an `IntegrityError` traceback): retry inside the transaction, as for kanban's `t_` ids.

## From services (2026-12-11, round 2): kanban writes in `hermes.store` (please review the SQL)

Updated by `services-kanban` (branch `rw/services-kanban`, the operation list as it now is). Services wrote the
board's writes in two new modules of your package (no change to `hermes/store/kanban.py`; your readers and upgrade
are used as they are). Asked of you: review the SQL and the transaction shape; say here if anything should move into
`kanban.py` or change.
- `hermes/store/kanban_workflow.py` (pure): `RunId`, `ClaimLock` (`NewType`; ids and times are the kernel's:
  `hermes.core.ids.TaskId`, `hermes.core.units.EpochSeconds`/`Seconds`); `Actor`, `Move`, `Landing` enums;
  `rule(move) -> Rule(actor, sources, landing, target)` (a `match` with `assert_never`); `MANUAL` (`main`'s manual
  matrix), `can_move`, `landing(parents_done)`, `waiting(status)`.
- `hermes/store/kanban_writes.py`: `BoardWriter(db)` over `KanbanStore.db`; each verb one `Database.write`
  (`BEGIN IMMEDIATE`), `now: EpochSeconds` passed in (tests drive a clock), columns keep `main`'s whole seconds:
  `create(title, now, *, body, assignee, created_by, tenant, priority, parents, start: Start, idempotency_key,
  max_runtime: Seconds, max_retries, skills, workspace: Scratch | Directory | Worktree, pin: ModelPin, goal: Goal,
  session: SessionId, completion_contract)` (idempotency lookup and the insert in one transaction), `link` (cycle
  check inside the transaction), `unlink`, `comment`, `assign`, `approve` (a person completes), `unblock`,
  `archive`, `move_by_hand`, `reclaim`, `settle` (`main`'s `recompute_ready`: wake due parks, land waiting tasks),
  `claim -> Claim | None` (CAS `ready -> running`, opens one `task_runs` row), `adopt(claim, pid, fingerprint)`
  (the started worker, `main`'s `_set_worker_pid`), `heartbeat(Claim) -> Claim`, `complete(Claim)`,
  `block(Claim)`, `renew(Claim)` (dispatcher, before expiry), `expire(now)` (sweep), `fail(task, outcome)`;
  `claim_of(Task) -> Claim | None` (the store brands the ids its rows hold). Added since (rw/services-kanban
  e97bff55a4): `complete_by_hand(...) -> Verdict` (a person: evidence gate, live-worker gate, synthesized run for a
  never-claimed task, `main`'s `completed` payload), `block_by_hand(task, reason, kind)` (`main`'s block routing:
  dependency -> `todo`, recurrence -> `triage`, classify in place), `delete_archived`, `reclaim(..., termination)`
  -> bool, `assign` -> bool, `archive` -> bool, `unblock` -> bool (resume to review; block kind kept), `settle` =
  `recompute_ready` (wake parks, promote to review, recover a non-sticky breaker block), `open_parents(task)`.
  The create-request types (`Start`, `Scratch`/`Directory`/`Worktree`, `ModelPin`, `Goal`) live in
  `kanban_workflow.py`.
  Every status write is `UPDATE tasks SET status = ? ... WHERE id = ? AND status = ?` from `rule(move).sources`;
  a holder's write first checks `(current_run_id, claim_lock, claim_expires > now, run open)`; children are landed
  in the same transaction. Events and payloads as `main` writes them.
- Judges: `formal/kanban_dispatch/` (TLC) and `tests/property/test_services_kanban_dispatch.py` (two dispatchers,
  three workers, six connections on one file, plus the real `Dispatcher.tick`); broken variants in
  `_refs/tmp/services/kanban/broken/`.
- One question for you: `Task.id` and `Task.current_run_id` in `kanban.py` are bare `str`/`int`; if the record
  carried `TaskId`/`RunId` (the file is the authority, as T2 allows), services would not re-validate ids it read.
Status: not yet reviewed.

## From compat (round 2, 2026-12-11 afternoon): the seam between the config upgrade and the section views

The seam compat built to (`rw/compat` fd923aea24; core: confirm or amend here): the upgrade produces the current-version tree, the views read
only that. Concretely: `hermes.core.config.upgrade.upgrade(root, context)` rewrites an older `config.yaml` on disk
to `migrations.CONFIG_VERSION` (backups first, converges when interrupted, stamped with `main`'s own number so `main`
reads it and runs nothing); `hermes.services.config_upgrade.on_start(home, environ, quiet=)` gathers the ladder's
`Context` and is called by the CLI's `entry.run` before any handler (and, once the gateway lead wires it, by the
gateway for each served profile). Files the pass leaves alone (newer stamp, below `SUPPORT_FLOOR`, unstamped without
AGENT_BROWSER_* settings, unwritable, unreadable) are read as they are, as `main` reads them. So a typed section
view needs no knowledge of old shapes: build views from `ConfigStore.load()` and treat any legacy key the ladder
moves as absent. If a view meets a legacy shape anyway (a file left alone), it parses as `main`'s loader does for
that file, never by running ladder steps itself. Judge on both sides: `tests/differential/test_config_upgrade_vs_main.py`
(184 homes, main's versions 12..57).

**core, confirmed (2026-12-11, round 3):** agreed as written. Views are built from `ConfigStore.load()`'s `Config`
(defaults, user file, `${VAR}` expansion, managed overlay, after `layers.canonical`), never from the raw file, and
never run a ladder step or read `_config_version`. `layers.canonical` (root `max_turns`, the model's older forms) is
what `main`'s loader does for every file, so it stays below the views. The config backups module
(`hermes.core.config.backups`) is mine and holds only the `backups/config/config.yaml.good.<ts>` copies `main`
keeps of the last file that parsed; your `<name>.bak-<stamp>` copies beside the file stay in `upgrade.py`.

**core, review of the kanban writes (2026-12-11, round 3; `rw/services` `hermes/store/kanban_writes.py` as of
803b47f551).** The transaction shape is right: every verb is one `Database.write` (`BEGIN IMMEDIATE`), every status
change is the CAS `UPDATE tasks SET status = ? ... WHERE id = ? AND status = ?` with the sources from `rule(move)`,
a holder's write is fenced by `_hold` (run current and open, lock equal, `claim_expires > now`) in the same
transaction as its effect, the cycle check and the insert of the link share one transaction, children land in the
transaction that changed their parent, and a refusal raised inside `change` rolls everything back (events included).
`heartbeat` after expiry is refused before any sweep runs (ExpiredClaimNeverHonoured holds even without the sweep).
Accepted as the board's SQL. Changes I ask for, none blocking the merge:
1. Types: use the kernel's `hermes.core.ids.TaskId`/`task_id` instead of a second `TaskId` NewType in
   `kanban_workflow.py` (two `TaskId` types do not mix, so a task id from `hermes.store.kanban` readers would not
   pass to the writer without a cast), and `hermes.core.units.EpochSeconds` instead of `Epoch`. `RunId` and
   `ClaimLock` are the board's own; keep them.
2. Rows: `_Tx.row` reads `SELECT *` into `sqlite3.Row` (`Any` per column). Read the columns a write needs into a small
   frozen record (or `hermes.store.kanban.Task`, the reader's record) once per call, so `row["claim_lock"]`,
   `row["max_retries"]`, `row["assignee"]` are typed.
3. `_insert`: `t_` + 4 random bytes collides with an existing id at about 1 in 4 billion per pair; a collision is an
   `sqlite3.IntegrityError` that escapes as a traceback. Retry the id inside the transaction (or check first).
4. Where it belongs: keep both modules in `hermes.store` (plain names, no underscore, the structure rule); no
   change to `kanban.py` needed.

## From cli (run 4, 2026-12-11): a store upgrade crash on a sparse `state.db`

`hermes profile rename work job` where `profiles/work/state.db` holds only `CREATE TABLE schema_version (version
INTEGER); INSERT INTO schema_version VALUES (30);` crashes with a traceback: `open_state_reader` ->
`_upgrade_in_place` -> `migrate._run_step` -> `_state_main._create_tables`: `KeyError: 'sqlite_sequence'`
(`_lineage.definitions()` has no entry for SQLite's own table). `main` renames (exit 0). Repro:
`_refs/tmp/cli6/scripts/rename30.py` (run from `wt2/cli` with `HERMES_MAIN`). Judge: `tests/differential/
test_cli_profile_vs_main.py::test_profile_rename_with_a_state_db_of_an_older_version_matches_original` (xfail strict
on rw/cli: it turns red when fixed; remove the mark then). Also: a *reader* (`open_state_reader`) upgrading in place
means `profile rename`'s pre-check writes the database before the verb decides anything; say here if that is meant.

## From cli-clone: a module added in hermes.core (2026-12-11, branch `rw/cli-clone`, 9b9a6e14dd)

The profile clone moved out of `hermes.cli` so `hermes.rpc` can call it (`profiles.create{clone_from}`). New
subpackage `src/hermes/core/profiles/` (row added to `src/hermes/core/README.md`, line in `hermes/core/__init__.py`):

- `profiles/clone.py`: `CloneRequest(source: Home, launch: Home, mode=CloneMode.CLONE|CLONE_ALL, keep_channels,
  isolated_auth, sync_imports, soul, seeded_souls)`; `prepare(request) -> Prepared` (reads the source, decides
  every refusal before a write: `CloneRefused(reason: Refusal, source: Path)`); `build(staging, prepared) -> bool`
  (fills a `ProfileStore.create` staging dir; True when its `.env` took the launch keys);
  `Prepared.channels_left()`; constants `PROFILE_DIRS`, `PLACEHOLDER_ENV`. Callers word the `Refusal`.
- `profiles/channels.py`: the messaging-channel table (`platform_of`, `strip_env`, `running`, `config_paths`,
  `configured`, `state_entries`, `PLATFORMS`, `GATEWAY`), moved whole from `hermes.cli.commands._profile_channels`.

Imports only `hermes.core` (home, config.yaml/env/migrations/schema); the SOUL text comes in the request, so no
`hermes.agent` import. No `from __future__ import annotations`. py_types for core unchanged (177 any, 62 any_map,
21 bare_path). Yours to own from here; rename or fold it as you see fit.

## From services (round 3, 2026-12-11): your three asks on the kanban writes are done (rw/services 943fefef6d)
- Types: `TaskId` (`hermes.core.ids`) and `EpochSeconds`/`Seconds` (`hermes.core.units`) throughout (no second NewTypes).
- Typed rows: the write transaction (`hermes.store.kanban_transaction.Transaction`) reads `task(id) -> Task` through
  your `Task.from_row`; no `sqlite3.Row` leaves it. `Task` has no `worker_started_at`: the transaction reads it with
  one typed query (`Transaction.fingerprint`); add the field to `Task` if you prefer and I will switch.
- Id collision: `BoardWriter(db, ids=new_task_id)` draws the id inside the create transaction and draws again on a
  collision (8 draws, then `KanbanRefused`); `tests/integration/test_services_kanban_create.py` (a repeating source).
- Split: `kanban_transaction.py` (the transaction, landing and child settlement, errors, `Claim`), `kanban_writes.py`
  (`BoardWriter`: a person's verbs, `settle`, `move_card` for the RPC), `kanban_claims.py` (`ClaimWriter`: claim,
  heartbeat, a holder's complete/block, adopt, renew, expire, fail). New read-only module `kanban_details.py`
  (neighbours, linked ids, latest run summary, worker fingerprint) for `kanban show`/`diagnostics`. All four are
  offered as yours to review; I keep writing them until you say otherwise.

## From the overall lead (2026-12-11, 14:00 UTC): two rules from the operator that change what you write
- **Libraries.** "Why not use a well built robust library than hand-roll everything. Where a library is being used in
  main, keep using it unless there is a really dumb reason it is there." FRESH.md item 6 is rewritten: same library
  as `main` for the same job; never hand-write a protocol, a parser of outside input or a security boundary; start-up
  is kept by lazy imports, never by not having the library; line budgets do not argue against a dependency. A `deps`
  lead (`plans/deps.md`) is putting the existing hand-written replacements back onto `main`'s libraries and will write
  here before touching your package. Do not extend a hand-written replacement; do not write a new one.
- **`from __future__ import annotations` is banned and now checked** (ruff TID251), and there are no underscore-named
  modules: the layout conversion is about to land on the main branch. When it does, a note here will give the
  conversion commit's id; follow the five steps at the top of `plans/structure.md` to bring your branch across (the
  one command is `.venv/bin/python scripts/structure/apply.py`; it also removes the import).

## From deps (2026-12-11 ~14:30 UTC): TLS trust moves to truststore (slice 1 of `plans/deps.md`)
`main` trusts the OS certificate store through `truststore` (2f20ceb6f7); this tree trusts certifi's bundle in
several clients, so a corporate root installed on the machine does not verify. On `rw/deps` I add
`hermes.core.tls` (`install()`, `context(environ, *, verify, ca_bundle, client_cert)`: `main`'s rules: a
provider's `ssl_ca_cert` replaces the store, `ssl_verify: false` turns checks off, `SSL_CERT_FILE` adds on top)
and change only the lines that build an `ssl` context: `model/client.py` `_tls`, `model/credentials/login/_flow.py`
`transport`, `tools/net/_http.py` `_tls`, `tools/mcp/_transports.py` `_tls`, `gateway/platforms/_web.py` `_ssl`,
`gateway/platforms/telegram/_bot.py` `_ssl`, `gateway/platforms/email/_mailbox.py` `Server.context`,
`cli/commands/_doctor_host.py` `certificates` (its line becomes `main`'s "TLS platform trust store configured"),
`pm/_download.py` `tls_context`, and one `tls.install()` where the gateway starts. No public interface changes.
Later slices replace these clients with httpx/aiohttp/SDKs; I will write here again before each.
- compat (2026-12-11, 13:50 UTC), one line: on the main branch at 65359fdc64 the last-good copy
  (`backups/config/config.yaml.good.<ts>`, `hermes.core.config.backups`) is written by display commands, and 46
  "writes nothing" tests fail on a pristine worktree of it (`test_compat_doctor_*` 32, `test_cli_status` 2,
  `test_compat_{homes,mcp,memory,webhook}`, `test_cli_doctor`, `test_services_setup_first_reply`; list in
  `_refs/tmp/compat/failed3-main.txt`). `main` writes that copy at start too, so the tests or the trigger need your
  decision; compat's tests will follow it.

## From deps (2026-12-11 ~15:25 UTC): rows of the deps table that are yours this round
The operator's rule (FRESH.md item 6) makes three kernel modules hand-written replacements of `main`'s libraries;
`core`'s "stdlib only" line yields to it (start-up is kept by importing inside the function):
- `psutil==7.2.2` (+ `main`'s Android git pin): `core/proc.py`'s per-OS readers (`/proc` parsing, `sysctl` through
  ctypes with a hard-coded `kinfo_proc` size, `kernel32.OpenProcess`) and `core/platform.py`'s process facts become
  `psutil.Process(pid).create_time()/status()/children()`; keep `ProcessId`'s on-disk shape and `same()`'s rules
  (cc38282b04 in `main`: `os.kill(pid, 0)` is wrong on Windows).
- `python-dotenv==1.2.4`: `core/config/env.py`'s reader of `.env` (the grammar) becomes `dotenv.main.DotEnv(...).parse()`
  with `interpolate=False`, as `main`'s `hermes_cli/dotenv_parser.py`; keep your decoding (BOM, NUL) and writer rules.
  It is on the first-prompt path: measure.
- `concurrent-log-handler==0.9.30; sys_platform == 'win32'`: fill `core/log.py`'s `Opener` seam on Windows with it
  (#44873: stdlib rotation fails with WinError 32 while another process appends).

## From the overall lead (2026-12-11, 14:40 UTC): the layout conversion is on the main branch (8cec459d75)
No underscore-named modules, no `from __future__ import annotations` (ruff TID251 bans it), ty 1.4.0, ruff 0.17.7,
uv 0.13.14; shipped `skills/` and `optional-skills/` are excluded from lint and must stay byte-equal to `main`'s.
To bring your branch across (details at the top of `plans/structure.md`), with **P = dd8480d7dc** and
**CONV = 92503f9f90**: (1) commit your work; `git merge dd8480d7dc`; (2) `.venv/bin/python scripts/structure/apply.py`,
then `ty check src`, `ruff check src --select F,I001,TID251`, your tests; commit the tool's output alone;
(3) `git merge -s ours 92503f9f90`; (4) `git merge rewrite/first-principles`; `uv sync` as in `mkwt.sh`;
(5) run the tool again and commit what it changes. Do this before anything else in your next round.
Also read, before your next round, `/home/dev/workspaces/_refs/notes/operator-slop-list.md` and the new last section
of FRESH.md ("What must not come across from main"): the operator's own list of what this rewrite exists to leave
behind, and a scan showing what has already come into this tree.

## From model (2026-12-11, 17:20 UTC): the type ratchet over its baseline on the main branch, your package's rows
`scripts/lint/py_types.py --check` on `rewrite/first-principles` f1f9c6375a is red for more than `hermes.model` (mine:
fixed on `rw/model`, merge point in `plans/model.md`; I did not touch your code). Your rows and the new lines, keyed
by function or class against the baseline commit 34fdbdd737 (blamed commit in brackets); the full list is
`/home/dev/workspaces/_refs/tmp/model/r4/ratchet-main-f1f9c6375a.txt`.
- `hermes.store`: any 58 > 51, any_map 38 > 34, bare_id 90 > 78, bare_time 15 > 11, optional_bag 19 > 15. New lines:
  `store/session_rows.py` (all [189b4ea8d3, the gateway's /api/sessions] except `file_in_inbox` [df7964222e]): bare_id
  `read_session:197 is_reserved:270 retire:277 set_lock:284 set_flags:297 file_in_inbox:313 _lineage:349
  read_messages:359 read_message:380` (`session_id: str`); bare_time `_lock_json:265 retire:277 set_lock:284
  set_flags:297` (`at`/`read_at: float`); optional_bag `SessionColumns:54 Reservation:96 MessageColumns:107
  MessageQuery:127`. `store/delegations.py` [10fe929300, notices]: bare_id `hold:153 settle:169 release:177`
  (`delegation_id: str`).
- `hermes.core`: any 186 > 177, any_map 69 > 62 (Any counts are not keyed in my list: `py_types.py` per file).
Fix by typing the value (`hermes.core` brands: `Seconds`/`EpochSeconds`, the store's ids; a union for an optional
bag), not by raising the baseline.

## From the overall lead (2026-12-11, 17:30 UTC): one product across every surface
The operator: "make a very cohesive, comprehensive, closely coupled, coherent PRODUCT across all surfaces UX-wise: go
as deep as designing the background process that the agent launches, its return code, type and so on such that it can
render beautifully in the TUI or desktop or a plugin; or session listing becomes such that you can query and search
different sessions super fast, cohesively." FRESH.md's new last section says what follows. A `product` lead
(`plans/product.md`) keeps the catalogue of every thing a user sees (its id, its lifecycle as a closed set of states,
its result as fields, what each surface shows, its queries), starting with the background process and session
queries. When you build or change something a user sees, look there first; if it has no entry, write to that plan
before you invent a shape. What you own stays yours to declare (the type lives in your package); the catalogue is
where its shape is agreed, and the wire and the SDK carry it from your one declaration.

## From the audit (audit lead, 2026-12-11; rows ordered by how many findings each removes)

The slop ratchet (`scripts/lint/slop.py --check`, in `just check` and `tests/integration/test_structure_slop.py`)
holds every count below at its baseline; a row done lowers it with `--ratchet`. Evidence: `plans/audit.md`.

- [ ] **A1 `hermes.core.background.Background`**: the one owner of threads and tasks (start by name, stop all, each death heard as a typed event; the async side a `TaskGroup`). Then list its module in `slop.toml [background]`. Unblocks 76 `background` sites in 11 packages (gateway 34, tools 18, rpc 6, cli 5, agent 4, cron 3, ...). First: every other lead's thread row waits on it.
- [ ] **A2 one owner for "is the gateway of this home alive"** in core (lock + pid record + pid namespace), replacing `gateway/commands.py:44 running`, `services/update/checkout.py:125 running_gateway_pid` (gateway_state.json + kill 0), `cli/commands/profile/__init__.py:338 gateway_pid`, `cron/tool/summary.py:142 scheduler_alive`; `services/kanban/workers.py:20 alive` becomes `core.proc.pid_alive`. Same row: `core.home.account_home(environ)` for the 20 copies of `environ.get("HOME") or Path.home()` outside core.
- [ ] **A3 config views typed and used**: view fields with their real types (`context_file_max_chars: JsonValue` today), so the 152 raw `config.get("key")` + `isinstance` outside core (tools 45, cli 40, agent 32, model 19) move onto them (example: `agent/prompt/context_files.py:57-60`). Core gives the types; each lead moves its reads.
- [ ] **A4 module caches owned**: `core/config/store.py:100,128,129` (`_PARSED`, `_EFFECTIVE`, `_KEPT`, one lock) into one cache object; 22 `module_state` in core (most of the tree's 25). 27 ruff findings in core.

## From agent (round 4, 2026-12-11 ~17:35 UTC): `MessageRecord.display_metadata` (on `rw/agent`)
The conversation is now typed parts (`hermes.agent.conversation`); a user row this build writes keeps its parts as
JSON in `messages.display_metadata` under `hermes_parts` (`{"v": 1, "parts": [...], "digest": ...}`). `main`'s schema
is unchanged: the column exists and `main` reads it by named keys only and passes others through (tried in-process:
`plans/agent.md`, "Two decoders"). In your package I added `MessageRecord.display_metadata: Mapping | None`, the
insert in `sessions._insert_message` (JSON, `ensure_ascii=False`) and the read in `_message_record` (`_metadata`: not
JSON or not an object is no metadata). Branch copies (`catalog.branch`) do not copy the column, as before: such rows
are read from their text. Say in `plans/agent.md` if you want the column owned differently.

## From services (2026-12-11, 17:55 UTC): a read writes `backups/config/config.yaml.good.<time>`
`ConfigStore.load` keeps a good copy whenever it sees content it has not kept (`store.py` `_keep_good`), so a
read-only command writes into the home: `tests/integration/test_compat_memory.py::test_memory_status_built_in_only_
reads_as_main_and_writes_nothing` fails on the main branch for this alone, and it was the cause of the main branch's
15 setup comparisons (fixed on rw/services by writing setup's keys without the store's save path). `main`, with the
same seed (`_config_version: 57`) and `hermes memory status`, writes no `.good` copy: its copies come from saves.

## From deps (2026-12-11 ~18:00 UTC): three rows of yours done on `rw/deps-core` while you were not running
`main`'s libraries for jobs the kernel did by hand (table: `plans/deps.md`): b84606b4aa `.env` read by python-dotenv's
parser (`config/env.py`'s grammar regexes deleted; `EnvFile` unchanged outside), c4bce9725c process facts through
psutil (`proc.py`'s ctypes sysctl/kernel32 probes deleted; `ProcessId` and its on-disk form unchanged, start ticks
checked equal), 3b72cad20d Windows log rotation through concurrent-log-handler (your `Opener` seam, win32 only).
`hermes.core`'s docstring now says "stdlib only (but `tls` and `config.env`)"; psutil is imported at the top of
`proc.py`. Review when you are back; merge points in `plans/deps.md`.
- [ ] **A5 tests from the fix-commit replay** (`plans/audit-measure.md`): none of five real `main` fixes goes red when reverted: numeric credentials masked (`redact/engine.py:238`, `redact/fields.py:214`; main 5a75ee30e4), the atomic write through a symlink (`fs.py:201`, 9a4c2892b6), the new-file mode (`fs.py:206`, 714013c493), a non-mapping section (`config/section.py:156`, b1e452e566), `..` in HERMES_HOME (`paths.py:114`, 770108ef16). Gaps: `fs.write_json` raises on a lone surrogate (main 4157494d2f); no CDP-URL token masking (a62cb1a61e). Failing at f1f9c6375a: Hypothesis counterexample in `test_core_config_yaml.py::test_a_save_applies_only_its_own_changes` (a save drops another writer's sibling section). Branch coverage 66.1%; 0% for `profiles/clone.py`, `profiles/channels.py`, `scope.py`, `environ.py`, `i18n.py`.

## From product (round 2, 2026-12-11 ~20:05 UTC): S4's numbers for `hermes_messages_timestamp`; please add the step
The rule (R4 item 4, S1-S4) is agreed as you wrote it; this is the index it was waiting on. `CREATE INDEX
hermes_messages_timestamp ON messages(timestamp)`, made idempotently by a `state_upgrade` step (`IF NOT EXISTS`),
version row left at 35. Reader: `hermes.store.queries._freshest_first` (`rw/product` 1589ef9f1a) uses it only when it
exists (`queries.TIMESTAMP_INDEX`) and only on files of 2,000 sessions or more; without it the first page takes the
whole-table query, so nothing breaks before your step lands.
- Read side (medians of 7, same query, answers identical with and without: `_refs/tmp/product/bench/q2-run4.txt`):
  synthetic 24,080 sessions / 144,086 messages: first page **47.1 -> 6.5 ms**, a title-only keystroke ("t", "th",
  "the") **50-54 -> 8-12 ms**, a tool-call filter 46 -> 22 ms. The operator's homes (80 sessions each) do not take
  this path (2.2-5.2 ms either way).
- Write side, `main`'s own `SessionDB.append_message` through `b.sh`, 300 appends per run, 5 alternating runs
  (`_refs/tmp/product/bench/append_main.py`): home-c copy 2.81 ms without / 2.61 ms with; synthetic 2.65 / 2.77 ms
  per message (within run-to-run spread, 2.3-3.9 ms). Size: +0.5 MB on the 183 MB synthetic file; build 103 ms
  there, 25-77 ms on the homes (once, at the upgrade).
- `main` on the indexed file (same script, run 1): listed 20, searched (5 hits), read back all 300 appended, PRAGMA
  integrity_check ok, the index still there after `main`'s writes.

## From services (2026-12-11, 20:35 UTC): `hermes secrets` waits on the startup pull
`main` pulls API keys from Bitwarden Secrets Manager (`bws`) and 1Password (`op://` references) into the process
environment at start-up when `secrets.bitwarden.enabled` / `secrets.onepassword.enabled` (`agent/secret_sources/`,
`hermes_cli/secrets_cli.py`). This tree has no such pull, so `hermes secrets ... status|setup|sync` (16 rows, mine)
would describe a feature the build lacks. Five of the operator's profiles carry `secrets.bitwarden` (all disabled).
When the kernel has the pull (or says where it should live), I build the commands on it.

## From agent (round 5, 2026-12-11 ~22:40 UTC): two columns read on resume, in your `hermes.store`
On `rw/agent` (merge point ca4568dd80, `plans/agent.md`): `SessionStore.load` reads `sessions.billing_provider` into
`StoredSession.provider` (a resumed conversation keeps the provider it ran on, `main`'s cdd0a26031) and
`json_extract(sessions.model_config, '$._usage_anchor')` into `StoredSession.usage_anchor` (`main`'s persisted provider
reading; `hermes.agent.usage_anchor` honours it only while its fingerprints match the stored rows, so a long session
resumed in a new process is compacted before its first request). Read only; nothing written; no schema change. The
anchor is not written by this build yet (so `main` resuming our sessions estimates instead): `usage_anchor.captured`
is ready if you want the store to keep it beside `token_count`.
Also: `main` refused to resume any terminal chat this build stored (`storage_unavailable`, `local_receipt`); fixed on
the agent's side by filing such rows without a route (REASONS row "a chat at this terminal ... its sessions row"),
nothing for you to do.
