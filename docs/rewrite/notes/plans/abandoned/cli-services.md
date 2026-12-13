# Plan: cli-services (the service half of `hermes_cli/` and the bundled non-platform plugins)

Lead: `cli-services`. Worktree `/home/dev/workspaces/_refs/wt/cli-services`, branch `rw/cli-services`.
Survey: `_refs/notes/arch/cli-services.md` (cited as S§n). Helper data: `_refs/tmp/cli-services/`.
Status legend: `[x]` landed and verified, `[~]` in progress, `[ ]` not started, `[-]` dropped (reason given).

## 0. Scope: the exact file split

Rule (computed by `_refs/tmp/cli-services/scripts/myloc.py`, list in `_refs/tmp/cli-services/hermes_cli_files.txt`):

- **Mine in `hermes_cli/`**: every tracked file that is NOT in cli-core's list
  (`_refs/tmp/cli-core/myfiles.txt`: `__init__`, `_parser`, `_startup_fast`, `_early_recovery*`, `main*`,
  `subcommands/`, `cli_*`, `commands*`, `setup*`, `profile*`, `doctor*`, `status*`, `completion`, `logs`,
  `tips`, `skin*`, `banner`, `version_info`, `runtime_*`, `oneshot`, `nous_*`, `anon_*`, ...) and NOT
  `config*` (kernel-config), `auth*`, `model*`, `provider*` (model). That is 683 files, 267,098 lines
  (253,827 source). Clusters (S§1a): `gateway*` 78 files, `update*`+compat 46, `plugins*`/`plugin_*` 69,
  `web_*`/`web_routers/`/`dashboard*`/`webapp*` 124, `kanban*` 32, `observability/` 39,
  `backup*`/`worktree*`/cleanup 16, `bundle_migration/`/`left_core_migration/`/migrations 29,
  `local_runtime/` 20, `cloud_agents/`/`proxy/` 20, long tail.
- **Mine in `plugins/`**: everything except `plugins/platforms/` (platforms lead) and
  `plugins/model-providers/` (model lead): kanban, hermes-achievements, config_backends, image_gen,
  web, dashboard_auth, video_gen, memory, disk-cleanup, security-guidance, cron_providers, browser,
  computer_use, context_engine, delegation, and the root `plugin_loader.py`, `plugin_storage.py`,
  `plugin_utils.py`, `__init__.py`. 24,983 source lines.
- **Mine, data kept as is**: `plugin-catalog/` (76k lines of YAML) and its auto-install migration
  (`hermes_cli/left_core_migration/`).
- **Overlaps with cli-core's plan** (their `myfiles.txt` predates their plan): `install_identity.py` is
  theirs (plan row "which revision is running, from a stamp"; `write_stamp()` is the one writer and
  `hermes update` calls it). The startup CALL SITE of update debts / boot bootstrap / venv prepare is
  theirs (their U5); the implementations (`boot_bootstrap.py`, `post_update.py`, `venv_sync.py`, the
  update debts) stay mine and expose one entry each for that call site.
- **Parser builders** `hermes_cli/subcommands/*.py` are cli-core's; the parsers for my verbs that live
  in my files (`kanban_parser.py`, the gateway/update/plugins argparse in their command modules)
  stay mine. Help text is a contract either way (`contracts/cli/`).

Baseline lines (`myloc.py <tree> 048d63d80b`): source hermes_cli 253,827, plugins 24,983, total
278,810; data hermes_cli 12,952, plugins 5,832, plugin-catalog 76,080.
Target: hermes_cli 90-100k source (S§9), plugins about 18k.

## 1. Core types (data first)

All frozen dataclasses / Enums, parsed once where the value enters. Kernel types (`hermes_core.home.Home`,
`hermes_core.proc.ProcessId`/`Lease`, `hermes_core.fs.FileLock`/`atomic_write`, `hermes_core.clock.Instant`,
`hermes_core.scalars.parse_*`) are used once `rw/kernel` lands on `rewrite/first-principles`; until then
each package has a private module with the same shape that is deleted on the switch.

### Kanban (`hermes_cli/kanban/model.py`)
- `TaskStatus(Enum)`: triage todo scheduled ready running blocked review done archived (stored value =
  today's `tasks.status` text).
- `RunStatus(Enum)`, `RunOutcome(Enum)`, `BlockKind(Enum)` (dependency needs_input capability transient).
- `Event` = a closed set of frozen dataclasses: `Create, Specify, Promote, Claim, Heartbeat, Complete,
  Block, Unblock, Schedule, Wake, RequestReview, RequestChanges, ReopenReview, Reclaim(reason), Crash,
  Timeout, Archive, Restore, ManualMove(dst), ParentReopened, Import`.
- `Transition(src: frozenset[TaskStatus], event: type[Event], guard, dst: Callable|TaskStatus, effects)`
  and ONE table `TRANSITIONS`. `landing_status(task, parents)` is the only place that decides
  `ready` vs `todo` (KB-1); the breaker trip stores the effective limit on the task (KB-2).
- `apply(conn, task_id, event) -> Task` is the only writer of `tasks.status`; it runs inside one
  `BEGIN IMMEDIATE` transaction, re-reads the row, checks the table, writes task + run together.
- `KanbanSettings` (frozen): the 19 `kanban.*` keys parsed once (KB-6).
- `Instant` columns: one parser for int / float / numeric text / ISO with or without offset, used on
  read AND normalised on write; sweeps compare in Python over parsed values or over normalised ints (KB-3).
- `BoardRef(slug)` + `valid_board(slug)` applied to every pointer source (`--board`, env, `current` file) (KB-5).
- `Claim(run_id, worker: ProcessId, lock, expires)`: claim fields live with the run; a claim is a CAS on
  `(tasks.claim_lock, tasks.current_run_id)` inside the write transaction; liveness = same incarnation (KB-4).

### Gateway service (`hermes_cli/service/`)
- `ServiceId(home_key, profile, unit_name, scope: user|system, backend)` computed once per process.
- `ServiceManager(Protocol)`: `render() -> str`, `installed() -> bool`, `install(start_now, on_login)`,
  `uninstall(keep_running)`, `start()`, `stop()`, `restart() -> RestartResult`, `main_pid() -> int|None`,
  `status_lines(deep) -> list[str]`, `available() -> Availability`.
  Variants: `systemd.py`, `launchd.py`, `windows.py`, `s6.py`, picked from ONE table probed once
  (S§6: two dispatchers probe in different orders today).
- `RestartResult(Enum)`: restarted, not_installed, refused(reason) -> exit code table. `gateway restart`
  never exits 0 unless the service restarted (S§7: linger-off returns 0).
- `Verdict(state, reason_code, endpoint, detail)` keeps the `gateway ensure` JSON contract byte for byte.

### Update (`hermes_cli/update/`)
- `InstallKind(Enum)`: pm_managed, git_checkout, zip, pip, docker, nix, homebrew; detected once.
- `Target(channel, ref, sha)`; `Phase(Enum)`: locked, fetched, staged, switched, completed, restarted,
  done, rolled_back.
- `Journal` = one JSON file under the root (`<root>/.hermes-update-journal.json`, written by
  `atomic_write`), the single record of an update in flight; it IS the receipt when finished
  (`logs/update_receipts/*.json`, schema 1 fields kept). Marker v2 `<root>/.hermes-update-in-progress`
  is still written for Tauri/Electron readers; liveness of its holder is judged only by the kernel lock
  plus `(pid, create_time)` with `0 <= age <= ceiling` (PM-01).
- Resume rule: on the next run, a journal in `staged` rolls back (nothing switched yet), in `switched`
  or later resumes forward; both are idempotent. The switch is ONE pointer flip (pm generation
  selection or git ref move of a side-by-side checkout), coordinated with `pm` and `cli-core`.

### Backup (`hermes_cli/backup/`)
- `Snapshot(id, timestamp, label, files, failed_dbs, oversized_skipped)` (manifest.json shape kept).
- One extractor `safe_extract(archive, dest)` used by import, profile import, kanban transfer and update
  zip: refuses top-level non-directories, never writes through a link, links must resolve inside dest
  (PP-08). One `write_secret` path for `.env`/auth files (PP-13).

### Plugins (`hermes_cli/plugins/`)
- `PluginManifest` (plugin.yaml v1/v2, plugin.json), `PluginSource(Enum)` bundled/user/project/entry_point,
  `Provenance`, `PluginState(enabled, disabled)` parsed once from config; `set_enabled(name, bool)` is
  one read-modify-write through the config store (round-trip property).
- `PluginRegistry`: registrations paired with inverses; `PluginContext` is a plain class (no mixins).

### Web (`hermes_cli/web/`)
- `create_app(ctx: ServerContext) -> FastAPI` instead of the module singleton; `Surface(Enum)`
  serve/dashboard/gateway_private/webapp decided at construction.
- `Authenticator` = table of credential extractors; one `TicketStore(scope, uses, ttl)`.
- Routers are thin: parse request -> call the same service function the CLI calls -> serialize.

## 2. Module list (target, with line budgets)

| module | job | budget |
|---|---|---:|
| `kanban/model.py` | types, statuses, transition table, workflow matrix, settings parse | 700 |
| `kanban/store.py` | paths, boards, open + `user_version` migrations that still read drifted legacy boards | 1,200 |
| `kanban/ops.py` | `apply()` and the read API (list/show/stats/log/runs) | 1,200 |
| `kanban/dispatch.py` | tick: reclaim, promote, caps, claim, spawn, reap | 1,000 |
| `kanban/{workspace,notify,context,graph,transfer,diagnostics}.py` | worker workspaces, subscriptions, prompt, links, export/import, distress | 1,600 |
| `kanban/llm.py` | specify / decompose / swarm | 600 |
| `kanban/worker.py` | worker client, env, preflight, log | 500 |
| `kanban/cli.py` (+ parser) | verb table -> ops | 1,300 |
| `service/{identity,base,systemd,launchd,windows,s6,locate,commands}.py` | gateway service management | 3,300 |
| `service/runtime_client.py` | `gateway ensure/attach/tickets/service-status` byte for byte | 900 |
| `update/{journal,kinds,git,zip,channel,lock,gateways,complete,receipt,cli}.py` | self-update | 3,500 |
| `update/compat.py` + generated table | the old-updater surface (design in §6) | 400-800 |
| `backup/{archive,snapshot,full,restore,cli}.py` | backup, import, quick snapshots | 2,000 |
| `plugins/{manifest,discovery,registry,context,dispatch,state}.py` | plugin load path | 3,500 |
| `plugins/{install,scan,provenance,update,catalog,packs,defaults,cli}.py` | install/update/verbs | 4,500 |
| `plugins/host/` | opt-in isolation | 1,500 |
| `observability/` | metric registry, store, sender, consent (v4 package format kept) | 3,000 |
| `web/` | app + ctx + auth + tickets + lifecycle + relay | 4,000 |
| `web_routers/` | routers kept per the route decision list, thin | 12,000 |
| cloud / portal / peer / proxy | | 5,000 |
| mcp / hooks / connectors / secrets / vault / security / approvals | | 4,500 |
| sessions / skills hub / cron CLI / debug / send / long tail | | 15,000 |
| install / launchers / source / venv_sync / gitlock plumbing | | 5,000 |
| process / pty / local_runtime | | 6,000 |

## 3. Ordered units of work

Each unit: what it replaces, how it is checked. Commits are per unit, staged by path.

- [x] U0 Plan, scope list, baseline lines (this file; `myloc.py`).
- [~] U1 Old-updater research + proof harness (subagent, read-only): post-swap flow per shipped
  generation, classification of the 731 names, a harness that runs old releases' `hermes update`
  offline against a target tree. Output `_refs/tmp/cli-services/oldupd/REPORT.md`.
- [ ] U2 Kanban kernel: `hermes_cli/kanban/` replaces `kanban_db*.py`, `kanban_ops.py`,
  `kanban_workflow.py`, `kanban_boards.py`, `kanban_output.py` and the status writes in
  `_graph/_schedule/_swarm/_transfer`; `kanban.py`/`kanban_parser.py` become `kanban/cli.py`.
  `plugins/kanban/dashboard/plugin_api.py` calls `kanban.ops`. Facade `kanban_db.py` etc. kept for
  tools/gateway (list in §8). Check: `contracts/cli/hermes__kanban*` help, property tests KB-1..KB-6,
  integration test driving `hermes kanban ...` against a temp `HERMES_KANBAN_HOME`, legacy board
  fixtures (old schema produced by the baseline) still open.
- [ ] U3 Backup/import: `hermes_cli/backup/` replaces `backup*.py`, `archive_safe.py`, the import
  path; one extractor. Check: property tests (backup then restore is identity on a generated home;
  never follows a symlink out; PP-08 archive member escapes; PP-13 secret modes), integration test of
  `hermes backup` + `hermes import` on a temp home, help contracts.
- [x] U4a Confirmed defect: `gateway restart` after a failed unit restart with linger off exited 0
  (baseline repro in `_refs/tmp/cli-services/linger/`); now exits 1 (7af385b022). Gateway client wire
  contracts pinned (8ab27e8ef0). `hermes hooks list` printed `~/.hermes/config.yaml` for any home
  (fa32d8510e).
- [ ] U4 Gateway service manager: `hermes_cli/service/` replaces the service half of `gateway.py`,
  `gateway_launchd*.py`, `gateway_windows*.py`, `service_manager.py`, `gateway_multiplex_s6.py`,
  `container_boot.py` service bits; dispatch table instead of `globals()[f"systemd_{verb}"]`.
  Fix: `gateway restart` with linger off exits non-zero (S§7), import of `gateway.py` no longer
  mutates `PATH` or `HERMES_HOME`, `supports_systemd_services()` probed once. Check: rendered
  unit/plist/task XML byte-identical to the baseline for generated homes (differential vs baseline),
  integration tests with a recording fake `systemctl`/`launchctl`/`schtasks` on PATH, help contracts.
- [ ] U5 Update state machine: `hermes_cli/update/` replaces `update_cmd*.py`, `update_*.py`
  (journal + receipt + lock + marker), the fleet/obligation sprawl (one obligation ledger keyed by
  gateway incarnation), and the post-update restart of long-lived processes (gateway, dashboard
  restart instead of running old code against new files). Coordinate: install stamp with cli-core,
  generation switching with pm. Check: property test "update killed at any generated step converges
  on the next run to old or new, never a mix"; integration test of `hermes update --check/--plan`
  and a full update of a git checkout against a local bare origin in a temp dir.
- [ ] U6 Old-updater mechanism: build the single mechanism chosen from U1's evidence (§6), delete the
  scattered shims (`_old_updater.py`, `_update_takeover.py`, `old_updater_*.py`, `plugin_compat.py`,
  `psutil_android.py`, `npm_engine.py`, `build_info.py`, the stubs in `update_cmd.py`). Check: the U1
  harness run for 3+ old releases against the rewrite tree, report per release.
- [ ] U7 Plugins: `hermes_cli/plugins/` package replaces `plugins*.py`/`plugin_*.py` mixins and the
  60-name re-export facade; one update module. Check: property test enable/disable round-trips config
  (and comments/unknown keys survive), integration tests of `hermes plugins list/enable/disable/install`
  from the in-tree catalog with a local git repo as the plugin source, `plugin_api.json` regenerated
  with every break listed.
- [ ] U8 Web: per-route caller audit (`rg` across `web/`, `apps/`, `ui-tui/`), decision list recorded in
  §7; `create_app(ctx)`; routers call service functions; cut old-dashboard-only routes whose feature is
  reachable in the Webapp. Check: route table diff, integration tests over real HTTP (uvicorn on an
  ephemeral port) for the Desktop/Webapp routes, sentinels `HERMES_BACKEND_READY port=N`.
- [ ] U9 Telemetry: drop schema v1-v3 (5.7k lines of JSON nobody reads), one metric registry instead of
  25 per-domain modules; v4 package format kept. Check: package golden bytes for generated counters.
- [ ] U10 Long-tail subtraction in three parts (brief `_refs/tmp/cli-services/briefs/U10.md`, file lists
  `U10{a,b,c}_files.txt`): a = runtime/process/terminal/cloud/proxy (21.4k lines, 93 files), b = install
  housekeeping, migrations, worktrees, source/release, desktop build helpers (22.6k, 76), c = command
  modules: sessions, mcp, tools config, skills hub, goals, loops, curator, cron CLI, debug, hooks, secrets,
  approvals, security, projects, previews (34.8k, 93). Dead code, closed one-shot migrations, retired
  shims (MCP removed stubs keep their exit codes), comment archaeology. `hooks list` home fixed (fa32d8510e).
- [ ] U12 Gateway client side (not service management): `gateway_runtime*` (ensure/attach/tickets/
  service-status wire, pinned by 8ab27e8ef0), `gateway_migrate*` (backend migration, ~7k), `gateway_connections*`
  (remote SSH connections), `gateway_chat*`/`gateway_agent`/`gateway_session_store`/`gateway_client`
  (client adapters), `gateway_tools*`, `gateway_setup_wizard`, the rest of `hermes_cli/gateway_*.py` not in
  U4: 58 files, 22.5k lines (list `_refs/tmp/cli-services/U10d_gateway_rest.txt`). Found unassigned while
  splitting the long tail; same brief shape as U10.
- [ ] U11 Merge `rewrite/first-principles` once `hermes_core` lands there; move private lease/lock/
  atomic-write helpers onto `hermes_core` (`process_identity.py`, `_subprocess_compat.py` liveness and
  git env parts); switch the 70 `load_config`+`save_config` read-modify-writes in my 35 files onto
  kernel-config's `ConfigStore.update` (A7; HON-1's in-tree sibling `memory_setup._save_active_provider`
  is one of them).

## 4. Contracts and how each is tested

| contract | test |
|---|---|
| help/flags of every verb I own | `scripts/contracts/capture.py check` (`contracts/cli/`) |
| kanban on-disk format (39-column `tasks`, links, runs, events, notify subs; legacy drifted boards) | integration: board created by the baseline (`_refs/b.sh hermes kanban ...`) opens and lists identically in the rewrite |
| kanban CLI output (`list`, `show`, `stats`, `--json`) | integration: same commands on both trees over the same board, diffed |
| dispatcher: one worker per card | property KB-4 + integration with a real dispatcher tick spawning a fake worker |
| update across install kinds, marker v2, exit codes 2/3/87, receipts schema 1 | property (journal kill points) + integration on a temp git checkout; marker read by a v2 parser fixture |
| old updaters land on the rewrite | U1 harness against 3+ old releases |
| service unit/plist/task contents and names | differential render vs baseline over generated homes/profiles |
| `gateway ensure` JSON + exit codes 0-7 | integration on a temp home with no gateway (exact bytes) |
| dashboard routes used by Desktop/Webapp, WS subprotocols, close codes, sentinels | integration over real HTTP |
| plugin discovery/enable/disable/install from catalog | integration with a local plugin repo |
| backup zip layout (`_external/`), quick snapshot manifest | integration + property |

## 5. Bug classes encoded (`tests/property/test_services_*.py`)

| class | property | file |
|---|---|---|
| KB-1 dependency gate | RuleBasedStateMachine over create/link/claim/complete/block/unblock/reclaim/expire: no ready/running card with an undone parent; `@example` the confirmed reclaim counterexample | `test_services_kanban_transitions.py` |
| KB-2 breaker limit | tripped card stays blocked under every recompute caller | same |
| KB-3 time encodings | one instant under each encoding gives identical sweep outcomes | `test_services_kanban_time.py` |
| KB-4 run ownership | generated concurrent claims/moves: transitions stay in the table, at most one open run, at most one worker per card | `test_services_kanban_dispatch.py` |
| KB-5 archived board active | no pointer source yields an archived board; `connect()` never raises | `test_services_kanban_boards.py` |
| KB-6 config parse | any YAML value gives a valid `KanbanSettings` or the documented default; boot == live | `test_services_kanban_settings.py` |
| PM-01 marker liveness | judge over generated marker bytes and process tables; future `started_at` and legacy `pid=` counterexamples as `@example` | `test_services_update_lock.py` |
| PM-02 / PM-14 interrupted update | kill at any generated step, next run converges to old or new, never a mix | `test_services_update_journal.py` |
| PM-05 restart obligations | paused/stopped gateways ⊆ running_new ∪ owed; discharge only by successor incarnation | `test_services_update_obligations.py` |
| PP-08 archive escape | generated tar/zip members never write outside dest or through a link | `test_services_backup_archive.py` |
| PP-13 secret modes | after backup/import/snapshot restore, secret files are 0600 and nothing outside home is chmodded | same |
| backup identity | backup then import is the identity on a generated home; never follows a symlink out | `test_services_backup_roundtrip.py` |
| plugins round-trip | enable/disable sequences round-trip config; comments and unknown keys survive | `test_services_plugins_state.py` |
| HON-1 | the code left core (catalog plugin); the in-core sibling `memory_setup._save_active_provider` load-save without lock gets the config-store update path; property: concurrent provider saves never lose another key | `test_services_memory_setup.py` |
| PP-10 | case-insensitive volume needed; not runnable here (no such fs in `_refs`); skipped, reason recorded | - |

Every property test is shown to fail on a deliberately broken variant (recorded in the report).

## 6. Old-updater mechanism (decision pending U1 evidence)

Constraint found while planning: an import finder can only serve names after it is installed in the
OLD process, and that process has already imported `hermes_cli`, `hermes_constants`, `gateway`, `pm`
before the swap, so their new `__init__` never runs. The first new-tree file the old process reads
must therefore be a real file at an old path. Options, decided by U1's per-generation trace:
(a) a small fixed set of real modules at the old paths each old generation reads first after the swap,
each importing one `hermes_cli/update/compat.py` that installs one meta-path finder serving a generated
table (old name -> small real implementation: almost always "hand off to a fresh process on the new
tree that finishes the update, wait, exit with its status"); (b) if most names are only bound, never
called, a generated set of stub modules with honest behaviour. Either way: one generator, one table
file, one test that runs old releases.

Refinement from U1's first traces (`_refs/tmp/cli-services/oldupd/runs/*/summary.md`): after the swap,
v0.18.0-v0.21.3 loaded exactly two new-tree modules (`hermes_cli.managed_uv`, `hermes_cli._old_updater`);
v0.21.5-v0.22.2 loaded none (every post-swap import resolved to a module already in memory). A name in a
module the old process already holds is served from memory, so the new file is irrelevant for it. The
honest surface is therefore (modules NOT preloaded by release R) ∩ (modules R's post-swap code can
import), not 731 names. Candidate mechanism: one table of those first-touch module paths, one
`_old_updater.guard(__name__)` as the first statement of each such module (live or a generated 2-line
stub for a retired path) that hands off to the takeover child inside a historical update, and a check
that every table path has that first statement. Everything else in `old_updater_surface.json` is deleted.

## 7. Route decisions (filled by U8)

First pass (heuristic static-chunk match, `_refs/tmp/cli-services/scripts/route_callers.py`, output
`_refs/tmp/cli-services/route_callers.tsv`): of 442 baseline routes, 260 have a Desktop/TUI/Tauri/plugin-UI
caller, 57 are referenced only by the old `web/` SPA, 125 matched no client (many are built from template
strings, e.g. `/api/desktop-plugins/${route}`, the kanban plugin UI's base-relative calls, auth pages,
the SPA catch-all). U8 replaces this with a per-route decision list with file:line evidence
(`_refs/tmp/cli-services/route_decisions.tsv`).

## 8. Facade kept for other subsystems

Names other subsystems import from my modules today (full list with importer counts:
`_refs/tmp/cli-services/ext_importers.txt`). Kept importable until the lead merges everyone:
`hermes_cli.plugins` (90 importers: hooks, `VALID_HOOKS`, discovery), `hermes_cli._subprocess_compat` (56),
`hermes_cli.left_core_migration` (38), `hermes_cli.process_identity` (36), `hermes_cli.route_identity` (35),
`hermes_cli.lifecycle` (30), `hermes_cli.gateway_client` (28), `hermes_cli.update_channel` (26),
`hermes_cli.managed_scope` (21), `hermes_cli.gateway` (19), `hermes_cli.kanban_db` (13),
`hermes_cli.gateway_runtime` (13), `hermes_cli.observability.*` (about 60 names), ... (to be finalised
per unit; each unit lists the names it keeps).

## 9. Outside my paths

- For desktop-electron and the Tauri installer owner (not edited by me): the same PM-01 flaw exists in
  `apps/desktop/electron/update-marker-judge.ts:176` (`env.nowS - startedAt <= V1_MAX_AGE_S` is true for a
  future `started_at`; the Tauri reader `apps/bootstrap-installer/src-tauri/src/marker.rs:274` computes
  `now.saturating_sub(started_at)`, so a future marker reads age 0, same effect: live for the clock offset
  plus 20 min) and should become `0 <= age <= V1_MAX_AGE_S` with a shared-corpus case
  ("v1 future-started, pid alive -> dead") added to `tests/fixtures/update_marker_corpus.json` once all
  three readers agree. Python side fixed in e3b7958cd2.
- For cli-core: `_early_recovery._marker_owner_is_live` judges a legacy `.update-incomplete` `pid=` marker
  with no creation time and no age ceiling (PM-01 counterexample b); pm's plan D3 names one
  `pm.proc.holder_live(record, now)` for it.

## 10. Decisions

- D1 Packages: `hermes_cli/{kanban,service,update,backup,plugins,web}/` folders with facade `__init__`.
  `hermes_cli/plugins.py` becomes the package `hermes_cli/plugins/` (same import name).
- D2 Kanban claim fields: keep writing both `tasks.claim_*` and `task_runs.claim_*` (on-disk format is a
  contract and old readers exist), but only `apply()` writes them, in one transaction.
- D3 Kanban schema: add `PRAGMA user_version` migrations while keeping the drifted-table repair for
  boards written by old versions (S§9 contract).
- D4 Service tests never touch the real user systemd/launchd (this host runs systemd with linger on):
  backends take their command runner and unit dir from `ServiceId`; tests put recording fakes of the
  external programs on PATH and a temp `XDG_CONFIG_HOME`.
- D5 Subagents work in this worktree on disjoint paths and commit by path; I read every diff.
