# persistence-rpc: the session store (SQLite) and the RPC front ends (tui_gateway, acp_adapter)

Baseline: `/home/dev/workspaces/_refs/hermes-baseline` @ 770108ef16. Scratch evidence (schema dumps, bench
scripts, raw output) lives in `/home/dev/workspaces/_refs/tmp/persistence-rpc/` (`schema.sql`,
`shared-schema.sql`, `bench.out`, `scripts/*.py`). Sizes: `persistence/` 57,468 lines (182 files),
root store files 3,146, `tui_gateway/` ~56k, `acp_adapter/` ~6k. Tests: `tests/contracts` 56,490 (of which the
in-memory reference backend is 19,302), `tests/tui_gateway` 99,482, `tests/acp_adapter` 12,708.

## 1. Purpose

- Keeps every conversation a user has with Hermes (CLI, TUI, desktop, dashboard, messaging, cron, subagents)
  in one SQLite file per profile, `<HERMES_HOME>/state.db`, so sessions can be listed, resumed, searched,
  exported, pruned and recovered after a crash.
- Coordinates several Hermes processes that share that file (turn leases, compression locks, admission queue).
- `tui_gateway` is the JSON-RPC server behind the Ink TUI, the Electron desktop app and the web dashboard.
- `acp_adapter` exposes the same agent to ACP editors (Zed etc.) over stdio.

## 2. User-facing contracts (must stay 1-to-1)

### 2.1 On-disk files
| Contract | Source of truth |
|---|---|
| `<home>/state.db` per profile (`<root>/state.db` = default, `<root>/profiles/<n>/state.db`) | `persistence_assembly.py:215` (`_state_db`) |
| `<root>/shared-state.db`: install-wide hosted-room (Bot Mode group chat) store, shared by all profiles | `persistence/sqlite/gateway/_hosted_store.py:29,39-42` |
| Sidecars `state.db-wal`, `-shm`, `state.db.fts_rebuild.lock`, `state.db.quarantine.lock` (seen after a fresh open) | `ls` of a fresh home (scratch dir) |
| Quarantine names `state.db.{zeroed,notadb}-<YYYYmmdd-HHMMSS>-<pid>[-n].bak` (+`-wal`/`-shm`) | `persistence/sqlite/_state/dbfile.py:802-835` |
| Rescue JSONL `<sessions_dir>/<session_id>.jsonl` (pending messages when state.db was replaced under a live process) | `session_rescue.py:10-23` |
| Legacy gateway `sessions.json` backfill (v18) | `persistence/sqlite/_schema.py:1242-1247,1547` |
| Other SQLite files owned by OTHER subsystems (not this one, list for the lead): `projects.db`, cron `executions.db`/`deliveries.db`/`notepad.db`, `response_store.db`, `runs_idempotency.db`, `verification_evidence.db`, discord recovery dbs, kanban db | `rg -l "CREATE TABLE"` outside persistence |

### 2.2 state.db schema (hard contract; dumped from a fresh open, `tmp/persistence-rpc/schema.sql`, 822 lines)
- `schema_version(version)` = **35** (`persistence/sqlite/_schema_ddl.py:124`). `PRAGMA user_version` is unused (0).
  `PRAGMA application_id` is a **random per-file generation stamp** written once (`_holder.py:1113-1150`), not a magic
  number; it pairs with `state_meta.db_file_generation` to detect a file replaced by `cp`.
- `journal_mode=wal` (fallback `delete`, see 2.4), page_size 4096, auto_vacuum 0.
- 25 ordinary tables: `sessions` (68 cols), `messages` (30 cols, `id INTEGER PRIMARY KEY AUTOINCREMENT`),
  `system_prompts(hash,prompt)`, `state_meta(key,value)`, `schema_version`, `session_model_usage` (6-col PK incl.
  `task`), `gateway_routing(scope,session_key)`, `gateway_heartbeats`, `gateway_hygiene_state`,
  `conversation_generations`, `compression_locks`, `session_turn_leases`, `runtime_epoch` (singleton),
  `session_admissions` (CHECK intent∈queue/steer/redirect, status∈queued/started/unknown/terminal),
  `worker_executions` (kind∈cron/child/compute/kanban, status∈registered/running/unknown/terminal),
  `worker_receipts`, `async_delegations`, `resumable_subagents`, plus lazily created `delivery_obligations`
  (`persistence/sqlite/gateway/_delivery_ledger.py:1-6`: created on first verb, NOT in a fresh dump).
- 2 FTS5 virtual tables, both **external-content** over views:
  `messages_fts(content,tool_name,tool_calls; content='messages_fts_src')` (unicode61; tool rows truncated to 8192
  chars) and `messages_fts_trigram(content,tool_name; tokenize='trigram'; content='messages_fts_trigram_src')`
  which excludes `role='tool'`, sessions with `source IN ('cron','subagent')` and rows whose session
  `model_config.$._delegate_from` is set (`_schema_ddl.py:772-980`, `FTS_TRIGRAM_EXCLUDED_SOURCES` :879).
- 17 triggers: 6 FTS sync (`messages_fts_{insert,delete,update}`, `..._trigram_{insert,delete,update}`) gated on the
  `state_meta` keys `fts_rebuild_high_water`/`fts_rebuild_progress` (resumable background rebuild); 5 display
  ordering (`messages_display_*`); `messages_message_uid_insert` (mints a uid for old-build writers);
  `messages_transcript_revision_update`, `messages_display_revision_update` (bump `sessions.transcript_revision`);
  `sessions_list_revision_{insert,update,delete}` (bump `state_meta.sessions_list_revision`, the sidebar's change
  cursor); `sessions_runtime_ledger_delete_guard` (RAISE with a user-facing downgrade message).
- 35 explicit indexes incl. expression/partial indexes over JSON (`idx_sessions_model_config_key_live`,
  `idx_state_meta_local_*` on `gateway.local_policy.v1:*` keys) and the unique `idx_sessions_title_unique`.
- Values with meaning: `sessions.end_reason` (`compression`, `session_reset`, `branched`, `adopted_by_profile`,
  `orphaned_compression`, `superseded_by_repair`, reset reasons `session_switch,idle,daily,suspended,
  resume_pending_expired`: `persistence/conversation/sessions.py:114-123`, `_schema_ddl.py:55`);
  `title_source` ∈ derived/llm/user (`hermes_state_common.py:13-14`, imported by the Honcho plugin);
  `model_config` JSON markers that encode lineage: `_branched_from`, `_delegate_from`, `_reset_from`,
  `_chat_adopted`, `_subagent_id`, `cron_inbox` (`_schema_ddl.py:34-80`).
- Message `content` encoding: structured content stored as the string `"\x00json:" + json`
  (`persistence/sqlite/conversation/_store/core.py:184`, decode `_store/messages.py:85`).
- `state_meta` keys with meaning: `store_instance_id`, `store_created_at_utc`, `db_file_generation`,
  `fts_storage_version` (=3, independent of schema_version, `_schema_ddl.py:126-140`), `fts_optimize_available`,
  `fts_stale`, `fts_rebuild_*`, `message_uid_backfill`, `legacy_refusal_repair`, `sessions_list_revision`,
  `gateway.local_policy.v1:*`, `prompt_refresh.epoch`, `telegram_dm_topic_schema_version`.

### 2.3 shared-state.db schema (`tmp/persistence-rpc/shared-schema.sql`)
`hosted_rooms`, `hosted_room_events`, `hosted_room_retired_ids`, `hosted_room_links`, `hosted_room_remote_runs`,
`hosted_room_revoked_grants`, `hosted_room_peer_reservations`, `hosted_room_owed_revokes` (+2 indexes) from
`persistence/sqlite/gateway/_hosted_rooms_schema.py:48-128`; more tables created lazily by sibling steps:
`hosted_room_replicas/_replica_events`, `hosted_room_driver_leases`, `hosted_room_policy_*` (8 tables),
`hosted_room_attachments/_attachment_blobs`, `hosted_room_router_claims`. No schema_version table; readiness is
column-set comparison (`_schema_is_current`, :237). Policy transcript has its own version 5
(`hosted_room_policy.py:39`).

### 2.4 Migration ladder (must open any older state.db)
`_init_schema` (`persistence/sqlite/_schema.py:1062-1168`) on every writable open:
1. `executescript(SCHEMA_SQL)` (all `IF NOT EXISTS`), drop retired CJK index, `_reconcile_columns` (declarative
   `ALTER TABLE ADD COLUMN` for every declared column missing: column additions never bump the version), two PK
   heals (`gateway_routing`, `session_model_usage`), deferred indexes, list-revision triggers, NULL-`active` heal.
2. Version-gated DATA migrations `_run_data_migrations` (:1211-1349): v16 tag delegate children, v18 sessions.json
   backfill, v20 seed usage, v22 usage PK, v23 flag FTS optimize (opt-in, never automatic), v25 dedupe system
   prompts into `system_prompts`, v30 trigram cron/delegate exclusion rebuild, v33/v34/v35 subagent marker repairs,
   chunked `message_uid` backfill. v11 is "kept only for archaeology" (:1217-1221). schema_version advances only when
   FTS5 is available.
3. FTS: `_init_fts`, settled layout stamp. A legacy inline FTS layout (0..2) keeps working until the user runs
   `hermes sessions optimize-storage`.
Downgrade guard: a newer DB blocks an older build's delete through the trigger in 2.2; `hermes_state_common.py:16`
keeps a `# CREATE TABLE IF NOT EXISTS session_admissions` text marker that v0.22.7..v0.23.1 updaters grep for.

### 2.5 Config keys and env
- `database.journal_mode` (wal|delete), `database.{cache_size,mmap_size,temp_store,wal_autocheckpoint,
  journal_size_limit,synchronous}` (`sqlite_support.py:165-175,767-792`; defaults `hermes_cli/config_defaults.py:34-39`).
  macOS forces `synchronous=FULL` and `checkpoint_fullfsync` (`sqlite_support.py:111-129,747-764`).
- `persistence.provider` (only `sqlite` accepted, `persistence_assembly.py:48,192-199`).
- `sessions.{auto_prune,retention_days,auto_archive,auto_archive_days,show_subagents,vacuum_after_prune,
  min_vacuum_interval_days,min_interval_hours,fts_optimize_notice,search_slow_ms,max_resume_messages,
  max_export_messages,orphan_end_grace_s}` (`hermes_cli/config_defaults.py:2215-2262`).
- Env: `HERMES_HOME`; `HERMES_SEARCH_SLOW_MS` (bridge of `sessions.search_slow_ms`, `sqlite_support.py:178-195`);
  `HERMES_STATE_DB_GUARD_BYPASS` (test guard, `_state/guard.py`).

### 2.6 CLI surface backed by this subsystem
`hermes sessions {list,browse,export,delete,prune,archive,optimize,optimize-storage,clean-markers,repair,
set-journal-mode,repair-routing,repair-profiles,repair-prompts,recover,stats,pin,unpin,pinned,rename,
refresh-prompts,retitle-skills,import}` (`hermes_cli/subcommands/sessions.py:24-343`), plus `hermes doctor` state
checks (`hermes_cli/doctor_state.py`).

### 2.7 User-visible storage error copy (GUI keys on `code`)
`storage_user_copy.py:31-98`: cause → code: locked→`storage_locked`, disk_full→`disk_full`, disk→`storage_readonly`,
corrupt→`storage_corrupt`, session_row_missing→`storage_session_missing`, fts_index→`storage_index_corrupt`,
replaced & deleted_wal→`storage_replaced`, compression & turn_lease→`storage_busy`,
compression_closed→`storage_session_rotated`, unknown→`storage_unavailable`. Cause buckets from
`storage_errors.classify_persistence_error` (:154). Lock-timeout message text `database is locked (another Hermes
process held the state.db write lock for over Ns ...)` (`_holder.py:1015-1021`).

### 2.8 Plugin-facing Python API
`hermes_state.SessionDB` etc. are a deprecation shim "removed in v0.27.0" (`hermes_state.py:1-60`,
`hermes_state_registry.py`); `hermes_state_common.TITLE_SOURCE_*` imported by plugin-catalog `honcho`.

### 2.9 Search behaviour (observable through `session_search` tool, `/api/sessions` search, `sessions.search` RPC)
`persistence/sqlite/conversation/_store/search.py:751-868`: sanitize → if `role_filter` has `tool`: LIKE scan of
canonical rows; if FTS stale: LIKE; CJK query: CJK route; else `messages_fts` MATCH ranked by bm25 (or
newest/oldest); during a background rebuild, top up from the unindexed id gap by LIKE; on zero hits retry the
trigram index (≥3-char tokens); then an OR-relaxed retry. Rewound rows (`active=0,compacted=0`) excluded unless
`include_inactive`. Hits carry snippet, session metadata and one message of context.

### 2.10 tui_gateway wire (hard contract shared with `ui-tui` and `apps/desktop`)
- **Framing**: newline-delimited JSON-RPC 2.0 both ways; stdio `json.dumps(obj)+"\n"` (`tui_gateway/transport.py:108-128`,
  read loop `entry.py:384-426`, parse error -32700); WS `/api/ws` one text frame per message (`ws.py:933-954`),
  subprotocol `hermes-gateway-v1` (`gateway/session_contract.py:9`), ticket auth minted on the owner-only control
  socket (`gateway/run_api.py:98,525,620,681-695`); dashboard mount `hermes_cli/web_routers/chat_ws.py:670-741`.
  `gateway.ping` is answered in the WS reader (`ws.py:948`). No fixed port (Desktop discovers `api_origin`,
  `apps/desktop/electron/local-gateway.ts:273`).
- **Methods**: one table `_methods` (`server.py:104`) filled by `@method` (`server.py:760-771`) and
  `HandlerRegistry.install` for 52 split modules (`method_ctx.py:46-78`, import loop `server.py:1959-2003`).
  **268 legacy methods**, exactly equal to the Pydantic catalog `METHODS` (`tui_gateway/contracts/registry.py:61`;
  imported set diff = empty). Namespaces: session.* (33), prompt/approval/clarify/request/clipboard/file/pdf/image/input
  (~20), slash/command(s)/complete/paste/cli/shell (9), tools/toolsets/agents/mcp.*/plugins/skills/reload/process/cron/
  insights/learning/rollback/system/browser (~40), config/model/setup/diagnostics/profiles/onboarding/i18n/machine (~24),
  subagent/delegation/handoff/spawn_tree (13), projects.* (15) + project.facts, groups.* (24) + bot_relay/bot_delivery (5),
  billing/subscription/usage/verification/free_tier (18), pet.* (15), voice/wake (9), display.* (9), vault.* (9),
  connectors.*/connection.respond (12), shared_metrics.* (12), ping/client.activity/client.capabilities/
  gateway.capabilities/llm.oneshot/message.react/terminal.resize. Full list: `tmp/persistence-rpc/scripts/prpc_list.py` imports
  of `registry.METHODS` (names are the dict keys).
- **Canonical catalog** `CANONICAL_METHODS` (`registry.py:64`): 59 methods + namespace `plugin.{plugin_id}.{name}`,
  served by `gateway/session_controls.py::AuthorityConnection`, not by tui_gateway; 25 names overlap the legacy table
  with different models (session.create/resume/list/interrupt/steer/redirect/events.since, prompt.submit, config.get/set,
  approval.respond, clarify.lock, shell.exec, groups.*, image.attach_bytes, profiles.list, ...); canonical-only:
  client.hello, runtime.describe, prompt.{cancel,receipt,replace_queued,resolve_unknown,resume_queue,steer_queued},
  session.{account_usage,automation,detach,export,info,mutate,prune,stats,transcript,worktrees}, worker.{adopt,persist,
  register}, cron.*, inbox.*, kanban.run, a2a.forward, command.observe, rollback.session_diff, bot_relay.{cancel,settle}.
- **Events** (80, `contracts/events.py` + `display.py`, `connectors_operation.py`, `server_requests.py`; frame
  `{"method":"event","params":{type,session_id,payload,seq}}` via `_emit`→`_event_frame`, `server.py:578-588`):
  message.{start,delta,interim,complete,reaction}, reasoning.{delta,available}, thinking.delta, tool.{start,progress,
  generating,complete,output_risk}, subagent.{start,spawn_requested,thinking,tool,progress,complete}, session.{info,title,
  usage,control.update,reclaimed,resume_progress}, sessions.changed, gateway.ready, status.update, error, notice,
  approval.cancelled, request.cancel, background.complete, btw.complete, moa.*, voice.*, wake.detected, preview.*,
  display.*, pet.*, notification.{show,clear}, todo.updated, agent.print, agent.terminal.output, terminal.close, and
  ~20 *.changed/misc. **Undeclared** canonical events published by the gateway and hand-typed in TS:
  session.updated, session.tools_changed, session.replay_gap, approval.request/settled, clarify.request/settled
  (`gateway/session_mutations.py:379`; `apps/shared/src/gateway-types.ts:72`, `gateway-events.ts:37`).
- **Server→client requests** (20, `contracts/server_requests.py`, runtime `tui_gateway/server_requests.py:209-395`,
  ids `srq-<12hex>`): approval, clarify, sudo, secret, device.{authorize,cancel,exec,release}, display.install.sudo,
  preview.{act,read}, setup_beat, terminal.read, theme.{apply,pick}, tour, vault.{code,save_login,unlock_prompt},
  window.read. Open requests replay on resume / events.since; gated on `client.capabilities {server_requests:true}`.
- **Generated TS**: `scripts/gen_gateway_contracts.py` (400 lines; `--check` exits 1 when stale, `main` :379) renders
  Pydantic 2.14.1 `model_json_schema()` of `METHODS`, `SERVER_REQUESTS`, `EVENTS`, `CANONICAL_METHODS`,
  `CANONICAL_NAMESPACES` (+ connector enums) into `apps/shared/src/gateway-contract.generated.ts` (8,053 lines:
  `RpcMethods`, `ServerRequestMap`, `BackendGatewayEventMap`, `CanonicalRpcMethods`) and
  `gateway-contract.openrpc.json` (55,796 lines, read only by tests/CI). Kept in sync by
  `tests/tui_gateway/contracts/test_generated.py:31` (byte-for-byte) and `:99` (regex scan of emit helpers vs tables);
  `just move-generate` (`justfile:236`). Runtime payload checks raise only under `HERMES_TEST_ISOLATION`
  (`registry.py:124`); production logs. Consumers: 298 desktop files, 75 ui-tui files import `@hermes/shared`.
- **Error codes clients branch on**: -32601 (capability fallback, `ui-tui/src/app/userMessages.ts:107`), 4000/4001
  (unknown params legacy/canonical), 4064, 5035 (shutdown), 5036; 98 distinct codes in `_err` calls overall.
- **`gateway.ready` payload**: `skin`, `replay_epoch`, `change_events`, `resumed_handshake`, `session_authority`.
- Config: `max_live_sessions` (16), `max_concurrent_sessions`, `dashboard.turn_isolation` (False,
  `config_defaults.py:987`), `dashboard.sessions: legacy`; env `HERMES_TUI_RPC_POOL_WORKERS` (`server.py:210`) and 44
  other `HERMES_*` names read in tui_gateway.

### 2.11 acp_adapter (ACP editors)
`agent-client-protocol==0.9.0` (`pyproject.toml:471`), stdio via `acp.run_agent(agent, use_unstable_protocol=True)`
(`acp_adapter/entry.py:213`); console script `hermes-acp` (`pyproject.toml:612`) and `hermes acp`
(`hermes_cli/main_agent_cmds.py:94`). Live agent `GatewayACPAgent` (`acp_adapter/gateway_server.py:67`):
`initialize` :140 (advertises load_session, image prompts, fork, list, resume), `authenticate` :151, `session/new` :271,
`session/load` :416, `session/resume` :419, `session/cancel` :448, `session/fork` :459, `session/set_model` :480,
`session/set_mode` :572, `session/set_config_option` :581, `session/list` :644 (pages of 50), `session/prompt` :655;
no `session/close`. Client-bound: `session/update`, `session/request_permission` (:1200), `elicitation/create` for
clarify (:1171). It is a viewer of the profile gateway (`hermes_cli.gateway_client.connect_gateway`, canonical
methods runtime.describe/session.create(source="acp")/resume/info/prompt.submit/receipt/cancel/session.mutate/
detach/approval.respond/clarify.respond/config.set); direct persistence use is read-only (`acp_adapter/catalog.py:15-59`).
`_meta.hermes` extensions in `provenance.py`.

## 3. Module map

Dependency direction (intended): callers → `persistence_assembly` (the one door, 425) → `persistence.core.backend`
Protocols → `persistence.sqlite` backend → `_holder`/`_registry` → `sqlite_support` (1,073). Actual: the backend also
imports upward into `gateway.runtime_ownership`, `gateway.status`, `hermes_cli.sqlite_safe_read`,
`hermes_cli.projects_db`, `hermes_cli.config` (lazy imports, `rg "^\s*(from|import) (gateway|hermes_cli)" persistence`:
23+9 sites) and 74 imports of `session_rules/` (5,280 lines of shared domain rules).

| Layer | Lines | Owns |
|---|---|---|
| `persistence/core/` | 1,567 | ids, `ProfileScope`, 40+ error types (`errors.py` 398), capabilities, health, `aio` awaitable view, `io_guard` |
| `persistence/{conversation,authority,workers,gateway,housekeeping}/` | 3,343 + 2,545 + 932 + 1,297 + 564 | 34 `Protocol` classes and ~250 frozen dataclass records; 22 repositories, **509 public verbs** (`scripts/verbs.py`): sessions 86, messages 66, coordination 54, admissions 34, hosted_rooms 33, lineage 26, runtime 26, hosted_room_driver 26, bindings 24, routing 24, maintenance 24, ... |
| `persistence/sqlite/conversation/*.py` | 2,842 | adapters: each verb calls a `_store` function and maps rows/dicts to records |
| `persistence/sqlite/conversation/_store/` | 12,189 (43 files) | "The legacy store's conversation SQL" (`_store/__init__.py:1`): the old `hermes_state.py` functions moved here; biggest: `sessions.py` 1,978, `messages.py` 1,963, `search.py` 985, `compression.py` 798 |
| `persistence/sqlite/_holder.py` | 1,784 | `StoreHolder`: one writer conn + `threading.Lock`, `BEGIN IMMEDIATE` with jittered time-based retry, read pool, WAL/generation guards, corruption latch, token-accounting thread |
| `persistence/sqlite/_registry.py` | 533 | one refcounted holder per resolved path per process; generation retirement on inode change |
| `persistence/sqlite/_schema.py` + `_schema_ddl.py` | 2,000 + 1,185 | DDL text, migration ladder, FTS layout detection and repair |
| `persistence/sqlite/_state/` | 4,780 | file probes, `/proc` holder scans, OFD lock guard, read budgets, repair, test-isolation guard |
| `persistence/sqlite/admin/` | 5,488 | doctor, backup/restore, VACUUM/optimize, offline recovery, `.recover` salvage, profile repair |
| `persistence/sqlite/authority/` + `workers/` | 5,285 + 2,019 | admissions, leases, runtime epoch, worker receipts, delegation ledger |
| `persistence/sqlite/gateway/` | 6,704 | gateway routing + hosted rooms (shared-state.db) |
| `persistence/sqlite/housekeeping/` | 1,877 | prune, archive, export/import, heartbeats |
| root: `hermes_state*.py` 852, `storage_*.py` 406, `session_retention.py` 274, `lineage_adoption.py` 93, `session_rescue.py` 23 | 3,146 incl. `sqlite_support.py`, `persistence_assembly.py` | shims, error copy, post-delete hooks, cross-profile lineage heal |

Entry points: `persistence_assembly.open_persistence(scope)` (101 non-test files call it or
`open_persistence_reader`: hermes_cli 21, gateway 16, tui_gateway 9, agent 9, tools 5, acp 3, cron 3, evals 25).
Hot startup path: `import persistence_assembly` → `persistence.core.backend` imports every Protocol module
(`persistence.conversation.messages` 41 ms self, `.sessions` 41 ms, `authority.runtime` 31 ms,
`authority.coordination` 24 ms; whole import 320-440 ms, 543 modules, `-X importtime`), then first use opens the
holder (section 8).

**tui_gateway (55,789 lines, 139 files)**: contracts/ 11,312 (26 Pydantic files); session core 6,893 (registry 875,
lifecycle 1,198, reaper 833, workdir 1,026, notifications 981, history 552, auto_continue 611); turn 6,261
(methods_prompt 1,615, prompt_turn 1,335, agent_factory 732, agent_callbacks 667, tool_progress 542, model_switch 542);
hosted rooms + groups 5,533; voice/display/vault/connectors/browser/images/device/pets 3,580; session methods 3,480
(methods_session 2,204); transport/dispatch 3,376 (**entry points** `ws.py` 988 `handle_ws`, `entry.py` 426 stdio);
projects/tree/change watch 3,291; config/profiles/onboarding 2,959; tools/mcp 2,469 (methods_tools 1,954); slash
2,237; `server.py` 2,003 (globals, emit, scope); compute host 1,770; billing/metrics 625.
Hot path: `ws.py` → `server.py`, which at import runs `load_hermes_dotenv` (`server.py:63-64`), an update-check
prefetch (:94), builds every Pydantic model, and imports + rebinds 52 modules. Split modules are re-created with
`types.FunctionType(code, server_globals)` (`method_ctx.py:78`): one god-module in 53 files.
**acp_adapter (6,946)**: `gateway_server.py` 1,245 (live), `server.py` 1,197 + `session.py` 714 + `commands.py` 313 +
`events.py` 297 (in-process agent, legacy), `tools.py` 851, `catalog.py`, `elicitation.py`, `provenance.py`.
**Not in this subsystem but load-bearing for it**: the canonical session authority lives in `gateway/session_*.py`
(154 files, 40,118 lines) and also writes state.db.

## 4. State and lifecycles

### 4.1 Persistence state
| State | Owner | Other writers | Lifecycle |
|---|---|---|---|
| `state.db` rows | `StoreHolder` writer per process | every Hermes process on the profile (CLI, gateway, TUI gateway, desktop backend, cron, ACP) and old builds | forever; prune/archive by `session_retention.py` |
| `_shared[home_key] = [backend, handles]` | `persistence_assembly.py:72-74` | - | first handle binds lazily; last close releases backend |
| `_registry` generations per path | `persistence/sqlite/_registry.py` | - | refcounted; retired on inode change; teardown barrier serializes final close with next open |
| writer conn + `_lock` | `StoreHolder` (`_holder.py:336`) | - | reopened after close-all sweep (`_reopen_after_close_locked`) |
| read pool (≤8 `mode=ro` conns per file, process-wide permit budget, fd-headroom gate) | `_state/readpool.py:35` | - | degrade to writer conn when exhausted |
| token/cost delta queue + idle-retiring writer thread | `_holder.py:1586-1782` | - | drained at close/atexit; 30 s idle exit |
| corruption latch per path | `_state/health.py` | readers & writers | sticky until restart/repair |
| FTS flags `_fts_stale`, `_fts_enabled`, `_trigram_available` | holder | `state_meta.fts_stale` across processes | detached on FTS corruption, rebuilt only by repair |
| `aio` thread pool `hermes-sqlite-store` | `_backend.py:155-164` | - | process lifetime |

### 4.2 State machines (guards in SQL or code)
- **Admission** (`session_admissions`): queued → started (requires owner_epoch+generation, CHECK) → terminal(outcome
  completed/interrupted/rejected/failed/cancelled/steering); started → unknown (owner died) → terminal. FIFO per
  target session by `seq`; dedup `UNIQUE(principal,target,request)` + payload digest
  (`persistence/authority/admissions.py:53-80`).
- **Worker execution**: registered → running → unknown → terminal, receipts strictly sequenced (`last_sequence`,
  `worker_receipts` PK) (`schema.sql`; `persistence/workers/executions.py`).
- **Session row**: open (ended_at NULL) → ended(end_reason) → reopened (`reopen`, `reopen_if_explicitly_closed`);
  `end_reason='compression'` makes the next child a continuation segment; `archived`, `pinned`, `hidden` flags;
  `handoff_state` ∈ pending/running/completed/failed (`_schema.py:1282-1307`).
- **Holder generation**: open → (file replaced) retired → drained → closed; corrupt latch → refuse writes;
  `DeletedWalGeneration` → refuse writes until restart (`_holder.py:1184-1260`).
- **FTS layout**: legacy(0..2) → optimize requested → rebuild in progress (high_water/progress markers) → current(3);
  any → stale (detached, triggers dropped) → rebuilt.
- **Leases**: `compression_locks`, `session_turn_leases` (holder, expires_at); writers wait 5 s on a live compression
  lease then refuse (`_holder.py:257-268,991-1006`).

### 4.3 Implicit invariants (not enforced in one place)
- Session lineage is not a column: it is derived on every read from `parent_session_id` + `end_reason` + JSON
  markers in `model_config`, with legacy heuristics (`_schema_ddl.py:43-80`). Three migrations (v33-v35) exist
  only to repair markers that writers got wrong; list, prune, compression and resume must all agree on the same
  predicate (comment at `_schema_ddl.py:37`: "single owner so prune and compression agree").
- `_execute_write` callbacks must be idempotent under whole-callback replay (`_holder.py:944-946`); nothing checks it.
- Callers must not commit (`_holder.py:942`).
- Tool rows indexed truncated to 8192 chars in the trigger AND the view: they must stay byte-identical or FTS
  integrity-check drifts (`_schema_ddl.py:131-139`).
- No SQLite I/O while holding the gateway's in-memory locks: `io_guard` only warns by default
  (`persistence/core/io_guard.py:12-15`), raise mode only in tests.
- Opening reads the profile's `config.yaml` (`database.*`), so a store open must run under that profile's home
  (`_backend.py:167-183` `_home_bound`).

### 4.4 tui_gateway state
- `_sessions: dict[sid, dict]` + `RLock` (`server.py:101,110`): one process serves many sessions and many profiles
  (multiplex, `launch_profile_policy.py`). The record is an **untyped dict with 119 distinct keys (84 assigned)**,
  built by `_init_session` (`session_registry.py:356`) or `_deferred_session_record` (:466, `agent=None` +
  `agent_ready` Event).
- Implicit session machine (flags, no enum): build (`agent is None`/`agent_ready`/`agent_error`) → idle ⇄ running
  (`running`, `_run_thread`, `inflight_turn`; compaction holds `running` with no thread, `session_lifecycle.py:845`;
  `_compute_host_active`) ; attachment: live transport | `_detached_ws_transport` sentinel (:818-826) | `FanoutTransport`;
  ownership: `active_session_lease` claimed on the first real turn, not on create/resume (:124-142),
  `_lease_taken_over`; lifecycle live → closing → popped (`_pop_session_by_id` :688) → teardown.
- create `session.create` (`methods_session.py:384`): idempotency map 300 s (`server.py:117-119`) →
  deferred record → `_schedule_agent_build` thread (`session_registry.py:555,221`) binding profile scope, opening a
  dedicated profile DB handle (`server.py:347`) handed to the agent (`_transfer_db_to_agent` :328).
  resume `session.resume` (:940) → claim live/parked runtimes → hydrate from `messages.read_resume_conversations`.
  close (:2040) → `_finalize_session` (`session_lifecycle.py:487`): hook, memory commit, lease release,
  `runtime.end_unless_ledger_busy`, `agent.close()`.
  reap (`session_reaper.py`): idle compact+close (:266), `max_live_sessions` LRU (:411), lease release (:356),
  orphan-row sweep via backend heartbeats (:479-585), pre-cache-expiry compactor (:628-830), 20 s orphan grace and
  600 s stale-interrupt timers (`server.py:146-160`).
- Concurrency: WS per-connection lanes (`ws.py:495`): serial (queue 256), control (`session.interrupt/redirect/steer`,
  `prompt.cancel/replace_queued/steer_queued`, `ws.py:119`), concurrent reads limit 2 (:106), 60 s reader-park
  watchdog (:132). Legacy handlers run inline unless in `_LONG_HANDLERS` (~75 names, `server.py:189-208`) → pool of 8.
  40 Thread/Timer/Executor constructions in the package.
- Store coupling (the persistence verbs it calls): sessions.{get×29,set_title×8,list_sessions×6,create,end,reopen,
  delete,set_hidden,set_archived,update_cwd,set_yolo,replace_session_config,...}, messages.{read_conversation×11,
  read_resume_conversations,append,append_batch,replace_transcript,rewind_user_turn,set_reaction,...},
  lineage.{tip,resolve_resume_target,lineage,...}, coordination.{request/get/fail_handoff,
  get_compression_lock_holder,list_active_turn_lease_ids}, runtime.end_unless_ledger_busy,
  maintenance.{sweep_orphaned_sessions,register/clear_backend_heartbeat,session_projection_revision/digest}.
  A second ownership registry lives outside persistence: `hermes_cli.active_sessions.try_acquire_active_session`
  (`session_lifecycle.py:72-88`).

## 5. Bloat map (ranked by lines saved)

| # | Item | Evidence | Est. saved |
|---|---|---|---|
| P1 | Three layers for one backend: Protocol+records (`persistence/{conversation,authority,workers,gateway,housekeeping}` 8.7k) + per-verb adapters (`persistence/sqlite/conversation/*.py` 2.8k, similar in authority/workers/gateway) + SQL functions (`_store` 12.2k). Only one production implementation exists (`_KNOWN_PROVIDERS = ("sqlite",)`, `persistence_assembly.py:48`); the second is the test-only in-memory reference (`tests/contracts/_reference`, 19.3k). Capabilities are branched on in exactly 2 places outside persistence (`gateway/session_transcript.py:493`, `persistence_assembly.py:330`). | `rg` above; `git show 4a66e4b1cd` (Nov 2026, interface introduced in one sweep) | 8-10k src + 19k test |
| P2 | 509 verbs; 20 have no caller outside `persistence/` by name match (an upper bound on liveness, since names like `get` match anything): 18 test-only (`lineage` 10 compression-streak getters/setters, `sessions.delete_if_empty/owns_session`, `messages.clear_transcript`, `coordination.mark_delegation_delivered/list_orphan_completion_owners`, `routing.prepare_topic_storage`, `worker_executions.record_usage/acquire_turn_lease`) and 2 uncalled anywhere (`worker_executions.renew_turn_lease/cleanup_turn_lease`). | `scripts/verbs3.py` | ~1k incl. impl+protocol+tests |
| P3 | `admin/` offline tooling: recovery 1,277, lost_and_found 890, backup 768, maintenance 774, reconcile 549, profile_repair 550, doctor 320. `sqlite3.Connection.backup`, `PRAGMA integrity_check`, `VACUUM INTO` and the sqlite3 CLI `.recover` cover most of it. | file heads | ~3.5k |
| P4 | Migration/FTS-layout archaeology in `_schema.py`/`_schema_ddl.py`: LEGACY_FTS_SQL inline layouts, retired CJK index removal, trigram cron exclusion rebuild, v11 dead branch, PK heals, duplicated comment blocks (`_schema.py:1066-1076` says the same thing twice; NULL-`active` comment at :1104-1112 and :1118-1124). Replace with: "open ≥vN natively; older → one-shot copy-import into a fresh v-current file". | `_schema.py:1062-1349` | ~2k |
| P5 | `_state/` multi-process WAL defense: `/proc` holder scans (`holders.py` 658, `lockowners.py` 124), OFD re-locking (`lockguard.py` 204), deleted-WAL generation capture (`dbfile.py` 963), repair 1,238. Most exists because many processes open the same file and some close it through raw `open()` (`lockguard.py:1-17`). A single owning process per profile (the gateway serving others over RPC) removes the class. | heads | ~3k (if one-writer model adopted) |
| P6 | Duplicate hosted-room store: `gateway/hosted_rooms.py:99-445` DDL+migration and `gateway/hosted_rooms_legacy_import.py` (147) vs `persistence/sqlite/gateway/_hosted_rooms_schema.py:48-264` and `_hosted_rooms_legacy_import.py` (147): DDL diff is 8 lines, both run on open. | `diff` output | ~600 |
| P7 | Comments+docstrings: 2,981 comment lines + 6,743 docstring lines = 17% of `persistence/` (ast count) | `scripts` one-liner | ~4k of rewrite budget |
| P8 | `hermes_state.py` (655) + `hermes_state_registry.py` (37): plugin compat shim slated for removal at v0.27.0. Keep only `hermes_state_common.py` constants (Honcho). | `hermes_state.py:1-7` | ~690 |
| P9 | Test scaffolding in production: `_state/guard.py` (179, pytest ancestry probe and test-holder WeakSet), `io_guard_allowlist.txt` | `guard.py:121-146` | ~250 |
| P10 | 40+ error classes in `core/errors.py` (398) + legacy `_state/errors.py` (201) + `storage_errors.py` (187) string classification: three error vocabularies for one cause set of 11 buckets. | files | ~450 |

| # | RPC item | Evidence | Est. saved |
|---|---|---|---|
| R1 | Legacy session authority in tui_gateway duplicates `gateway/session_*.py` (40k). The canonical authority (47fbfd4ca5, 2026-09-08) owns sessions on every ticketed socket; legacy `session.*`/`prompt.*`/`message.*` are blocked there (`ws_legacy_fallback.py:26-46` lists real double-write bugs). Legacy path survives only for stdio/standalone, `dashboard.sessions: legacy`, Hermes Cloud default, old Desktop pool, attach-only. 590 vs 693 commits since 2026-11-01: both maintained. Gateway imports private helpers from it (`gateway/session_controls.py:137`), so some code moves rather than dies. | subagent survey | 15-20k (guess) |
| R2 | contracts/ 11.3k: two catalogs for 25 shared names, OpenRPC JSON (55.8k lines) read only by tests, 1.3-1.4 s import. One catalog, built only at generation time. | `-X importtime` | 4-6k (guess) |
| R3 | acp in-process agent dead in production: `HermesACPAgent.__new__` returns `GatewayACPAgent` when no `session_manager` (`acp_adapter/server.py:289-292`, c423a431b3); only production construction `entry.py:207` passes none. `server.py`, `session.py`, `commands.py`, most of `events.py` (parallel to `gateway_commands.py`, `gateway_reply.py`, `gateway_session_meta.py`). | verified | ~2.3k |
| R4 | compute-host turn isolation 1,770 + branches; off by default; `synthetic_turn.py` only for `scripts/iso-certify.py:175` | `config_defaults.py:987` | ~1.9k (product call) |
| R5 | `method_ctx` function rebinding, 52-module import loop, keep-alive re-imports (`server.py:25-26`) | `method_ctx.py:46-78` | 1-1.5k |
| R6 | Five scope wrappers + hand-kept lane lists (`_LONG_HANDLERS`, `_WS_CONTROL_METHODS`, `_WS_CONCURRENT_READ_METHODS`, `_TREE_RPC_METHODS`) → fields on the method declaration | `server.py:189`, `ws.py:106-119` | 300-500 |
| R7 | stdio-only pieces: `event_publisher.py` 108, stdio `entry.py` 426, `_stdin_recovery` 101 (Ink now attaches to the gateway over WS, `hermes_cli/gateway_runtime_attach.py:92`) | `entry.py:321-325` | ~600 if stdio dropped |
| R8 | 210 `suppress(Exception)`, 555 `except Exception` across tui_gateway+acp | `rg -c` | unquantified |
Hosted rooms (5.5k in tui_gateway, 6.7k in persistence/sqlite/gateway, ~5k in gateway/hosted_room*) is a shipped
Desktop feature (Bot Mode); keep, but survey separately.

## 6. Conflicts

- **Two schema owners for shared-state.db**: `gateway/hosted_rooms.py:_connect` (`:437-445`) and
  `persistence/sqlite/gateway/_hosted_store.py:_connect_shared` (`:70-74`) each create/migrate the same tables.
- **Config read from storage open**: `sqlite_support.resolve_journal_mode`/`apply_database_pragmas` import
  `hermes_cli.config` and read config.yaml on every connection open (`sqlite_support.py:165-175,767-778`), which
  makes the store's correctness depend on the ambient profile scope (hence `_home_bound`, `_backend.py:167`) and
  `routed_sessions_setting` (env bridge vs config under multiplex, `sqlite_support.py:178-195`).
- **Upward imports**: persistence imports `gateway.runtime_ownership`/`gateway.status` to decide whether it may end
  a session or run maintenance (`persistence/sqlite/authority/_runtime_ends.py:36-37`, `admin/_reconcile.py:364-537`).
- **Two process-level caches of one store**: `persistence_assembly._shared` (by home key) over
  `_registry` (by resolved path) over `StoreHolder`; three refcount layers (`persistence_assembly.py:72-140`,
  `_registry.py:1-30`).
- **Sync store, async callers**: the store is synchronous; async code must hop through `aio` (thread pool) or
  `asyncio.to_thread`, guarded only by a debug loop guard (`hermes_state_loop_guard.py`) and `io_guard` in warn mode.
- **Lineage semantics split** between SQL predicates in `_schema_ddl.py` and Python rules in `session_rules/`
  (74 imports) and gateway routing (`gateway_routing.entry_json`).

- **Two session authorities over one state.db**: tui_gateway `_sessions` and `gateway` `SessionAuthority`, separated
  by runtime guards (`_canonical_ledger_refusal`, `session_lifecycle.py:160`; `AUTHORITY_LEASE_KEY` :63-69;
  `owner_forward.py`; `ws_legacy_fallback.py:31-46`), plus two ownership registries (`hermes_cli.active_sessions`
  vs the persistence runtime ledger / `session_turn_leases`).
- **Two wire catalogs, two event type systems**: `METHODS` vs `CANONICAL_METHODS` (25 shared names, different
  models); canonical events missing from `EVENTS`, hand-typed in TS.
- **Layering inversions into tui_gateway**: `agent/conversation_loop.py:802`, `agent/subagents/registry.py:207`,
  `tools/connectors/catalog.py:60` import `tui_gateway.server`; gateway has 91 import sites into tui_gateway and loads
  the whole 3-4 s legacy server for display projection (`gateway/session_controls.py:137`).
- **Sync vs async**: WS loop is asyncio, legacy handlers sync (`asyncio.to_thread(server.dispatch)` then maybe the
  pool, `rpc_dispatch.py:93`); worker writes block on a loop future (`ws.py:165`); GIL-starvation bug notes
  (`server.py:174-188`, #108325, #139011). The store underneath is sync too (section 6 above).
- **Profile scope**: `load_hermes_dotenv()` at import writes the launch profile's `.env` into `os.environ`
  (`server.py:63-64`); `_db` is launch-home global (`server.py:314`); 81 of 268 handlers carry no scope wrapper;
  timers/reapers re-enter scope by hand (`session_lifecycle.py:487-531`).

## 7. Misaligned execution

- The v11 data migration branch is unreachable while `SCHEMA_VERSION >= 23` and "kept only for source archaeology"
  (`_schema.py:1216-1221`).
- `idx_sessions_effective_activity` exists, but session listing never uses it: the 12,788-char recursive CTE for
  `list_sessions(LAST_ACTIVE)` does `SCAN s` over all sessions plus a temp B-tree ORDER BY
  (`EXPLAIN QUERY PLAN`, `scripts/sql.py`), so listing 20 rows is O(all sessions): 17 ms at 2,000 sessions vs
  0.03 ms for the plain indexed query on the same file.
- `open_long_read` (used by the legacy `session.list`, `tui_gateway/methods_session.py:140-147`, and
  `methods_config.py:137-179`, `session_registry.py:572`) is 3x slower than
  the pooled read it is meant to protect (51 ms vs 17 ms median) because it opens a fresh side connection per call.
- `PersistenceCapabilities` declares 10 flags "application code branches on", but only `full_text_search` and
  `physical_admin` are ever read outside persistence (`rg capabilities\.` above).

- Contract validation that is meant to protect the wire only raises in tests (`registry.py:124`); in production a
  wrong payload is logged and shipped.
- `synthetic_turn.py` is reachable only with `HERMES_ISO_CERTIFY_SYNTH_TURN=1` from a certify script.
- The stdio entry still exists but refuses any home a gateway already owns (`entry.py:321-325`, 9595c3f345), so in a
  normal install it never serves.

## 8. Performance

Measured on WSL2, Python 3.14, bench DB = 2,000 sessions x 50 messages (user/assistant/tool rotation, 15-60 word
bodies, 35-word vocabulary), seeded through the public API (`append_batch`), median of 5 after one warm-up
(`tmp/persistence-rpc/scripts/bench.py`, `raw.py`):

| Operation | Store API (ms) | Raw SQL same file (ms) |
|---|---|---|
| seed 100k messages | 86.3 s total (0.86 ms/msg, 43 ms per 50-msg batch) | - |
| file size | 122 MB (messages 43.8 MB, trigram FTS 32.5 MB, word FTS 8.2 MB) | - |
| `list_sessions(LAST_ACTIVE, 20, compact)` | 17.4 | 0.03 (indexed ORDER BY LIMIT) |
| same via `open_long_read` (TUI path) | 51.5 | - |
| `list_sessions(STARTED_AT, 100, preview)` | 18.4 | 0.04 (with preview subquery, 20 rows) |
| `read_conversation` one 50-msg session | 0.75 | 0.21 |
| `read_transcript` | 0.96 | - |
| `read_resume_conversations` | 14.7 (min 2.5) | - |
| FTS common word (`kubernetes`, matches ~1/3 of rows), limit 20 | 127 | 206 (bm25 ORDER BY rank) |
| FTS two words | 141 | - |
| FTS substring via trigram (`ubernet`, after zero word hits) | 131 | 120 |
| FTS rare word | 0.35 | - |

Explaining the numbers: listing cost is the lineage CTE (section 7), not Python (cProfile: 100 of 137 ms in
`execute`). FTS cost on common words is bm25 ranking every match; the synthetic 35-word vocabulary makes each word
hit ~30k rows, so treat it as a worst case (rare words: 0.35 ms).

Startup: `import persistence_assembly` 317-366 ms (543 modules). `open_persistence(eager=True)` on an existing
DB 314-393 ms, of which, under cProfile, `resolve_journal_mode` → `import hermes_cli.config` is 312 ms
(it parses 21 platform-plugin manifest YAMLs, `hermes_cli/config.py:3575-3663`) and `persistence.sqlite.admin` import
160 ms: admin/repair code is on the hot open path. Fresh-DB open 300 ms. Writes: every write is `BEGIN IMMEDIATE`
+ commit (fsync), PASSIVE checkpoint every 50 writes, FTS `merge` every 1,000 (`_holder.py:270-275`).
O(n) scans on hot paths: session listing (above); the trigram triggers run an `EXISTS(SELECT ... json_extract(model_config))`
per inserted message.

RPC: `import tui_gateway.server` 2.4-4.9 s (3 runs, WSL noisy), `import tui_gateway.ws` 3.1-4.5 s, 1,083 modules;
`tui_gateway.contracts` 1.40 s of 3.98 s cumulative (`contracts.canonical` 0.47 s), `terminal_backends.local` 0.94 s,
`agent.context_compressor` 0.33 s. `import acp_adapter.entry` 0.11 s (it is a thin client).

## 9. Proposed shape

Principles: one SQLite backend, no Protocol layer (add one only when a second backend ships); one writer process
per profile is the target, but the store must stay safe with several processes because CLI, cron and old builds
open the file directly. Lineage becomes data, not a predicate.

**Core types** (frozen dataclasses / enums, parsed at the boundary):
- `SessionId`, `MessageId` (int rowid), `MessageUid` (hex), `ProfileHome` (resolved path).
- `SessionRow` (the 68 columns, grouped: identity/source, routing, model, counters, cost, git, title, flags,
  compression state), `Lineage` enum {root, compression_continuation, branch, reset, delegate} + `root_id`, `tip`.
- `MessageRow` (30 columns), `Content = str | Json` with the `\x00json:` codec in one place.
- `Admission`, `WorkerExecution`, `Lease` with their status enums (the SQL CHECK sets in 2.2).
- `StorageFault` enum = the 11 cause buckets of 2.7, each with its `code`; one exception type carrying it.

**Modules (persistence)**:
| Module | Job | ~Lines |
|---|---|---|
| `store/db.py` | open (WAL with the documented fallbacks, pragmas passed in as a config value, not read from config.yaml), one writer conn + lock, `BEGIN IMMEDIATE` time-based jittered retry, small read pool, generation stamp check | 600 |
| `store/schema.py` | DDL v36 text, column reconcile, data migrations v16..v35 kept as one ordered list, import path for pre-v23 FTS layouts | 900 |
| `store/sessions.py` | create/end/reopen/title/flags/list/count/delete; listing on materialized `lineage_kind`, `root_id`, `effective_activity_at` columns (new v36 data migration computes them once from today's predicates) | 1,200 |
| `store/messages.py` | append/batch/rewind/compact/replace, transcript pages, resume projection, display ordering (keep the triggers) | 1,500 |
| `store/search.py` | FTS5 word + trigram routes, LIKE fallbacks, CJK, OR-relax, rebuild | 500 |
| `store/coordination.py` | leases, compression lock, admissions, worker executions/receipts, delegation and delivery ledgers, routing, heartbeats | 1,500 |
| `store/maintenance.py` | prune/archive/export/import, VACUUM, backup (`Connection.backup`), integrity check, quarantine of a non-SQLite file, `.recover` salvage | 1,000 |
| `store/hosted_rooms.py` | shared-state.db, single schema owner | 2,500 (separate survey) |
| `store/errors.py` | classification to `StorageFault`, user copy table | 250 |
Target ≈ 10k lines (from 60.6k incl. root files), excluding hosted rooms 2.5k.

**Modules (RPC)**: `rpc/wire.py` (codec, error-code enum, ~150), `rpc/registry.py` (one `Method(name, Params, Result,
handler, lane, scope, capability)` table that also yields the lane lists and scope binding, ~350), `rpc/ws.py` +
`rpc/stdio.py` (~700), `rpc/server_requests.py` (~250), `rpc/events.py` (seq + replay ring, ~250), `rpc/handlers/<topic>.py`
thin adapters for the ~200 non-session methods (~7k), one merged contract catalog (~6k Python, generator unchanged in
output), `Session` as a dataclass with `phase` enum {building, idle, running, compressing, closing, closed} ×
`attachment` {attached, detached} × `lease`, one transition function per edge (a TLA+ target). Sessions are owned by
ONE authority (today's `gateway/SessionAuthority`); tui_gateway keeps no session dict of its own. acp_adapter keeps
only `gateway_server.py` + helpers (~2.5k). RPC target ≈ 17-20k + acp 2.5k (from 62.7k), a guess.

**Contracts that constrain the shape**: the state.db file (2.2-2.4: every table, column name, trigger name, FTS
table names and tokenizers, `schema_version` row, `state_meta` keys, `application_id` stamp, JSON markers, content
codec) must open in place both ways within the supported window, and old builds still write to it (hence the
uid-minting and revision triggers); shared-state.db; quarantine and rescue file names; config keys of 2.5; storage
error `code`s; the generated TS names/shapes, subprotocol, ticket grants, error codes, event `seq`/replay and
`srq-` replay of 2.10; ACP 0.9.0 methods of 2.11. `hermes_state.*` shim can go only if the plugin API break is accepted.
