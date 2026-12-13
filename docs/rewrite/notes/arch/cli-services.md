# cli-services: the service half of `hermes_cli/` (baseline 770108ef16)

**Scope.** Everything in `hermes_cli/` except main/argparse/config/profiles/auth/models/setup/REPL/slash/skins/doctor/status (the `cli-core` survey covers those).

**Method.** I read kanban, telemetry, plugins/MCP/secrets and the long tail myself. Three sub-surveys covered gateway service, update/backup and web/cloud; I spot-checked their key claims, and claims I did not re-run are marked "(sub-survey)".

**Conventions.**
- Paths are relative to the baseline root.
- `docs:N` means `apps/docs/content/en/reference/cli-commands.md:N`.
- Timings come from `_refs/tmp/cs/venv` (`uv sync --frozen`, py3.12, WSL2, warm pyc in a private prefix), best of 3, and are noisy.

## 1. Purpose

Hermes does a lot besides chatting:
- It runs the messaging gateway as an OS service and updates itself in place without killing running chats.
- It backs up and restores a home.
- It serves the HTTP/WS API behind Desktop, the Webapp and the deprecated dashboard.
- It links to Hermes Cloud, Portal and peer machines.
- It runs a multi-agent kanban board whose workers are other profiles.
- It installs, isolates and updates plugins, MCP servers, hooks and secret sources.
- It records opt-in telemetry.
- It offers about 45 maintenance verbs: sessions, logs, debug, worktrees, uninstall and others.

### 1a. Inventory: 998 tracked files, 384.6k lines (371.3k `.py`)

Source: `git ls-files hermes_cli | xargs wc -l`. Each file is counted in the first group that matches.

| lines | files | group | class |
|---:|---:|---|---|
| 112,371 | 300 | **cli-core's half**: main*, _parser, subcommands/, config*, profile(s)*, auth*, model(s)*, setup*, cli_*, commands*, skin*, doctor*, status*, runtime_provider*, tools_config*, banner/curses/completion | (other survey) |
| 34,021 | 78 | `gateway*.py`: service install/run/stop on systemd/launchd/Windows, backend migration, SSH connections, chat client | shipped |
| 29,371 | 79 | `plugins*.py`, `plugin_*.py`, `plugins_settings/`, default/agent/desktop plugins, catalog, bundles | shipped; about 2.7k is author/catalog lint |
| 27,261 | 59 | `update_*.py`, `_early_recovery*`, `_old_updater`, `old_updater_*`, takeover, `post_update`, old-updater shims | shipped (self-update) plus compat |
| 25,583 | 79 | `web_*.py`, `webapp*.py`, `dashboard_auth/`, `dashboard*.py`, `webhook.py` | shipped (`dashboard`/`serve` deprecated, docs:109-110) |
| 24,556 | 39 | `observability/` (11,799 lines are JSON schemas v1–v4) | **telemetry**, opt-in |
| 23,929 | 46 | `web_routers/` (FastAPI routers) | shipped |
| 17,006 | 32 | `kanban*.py` | shipped |
| 11,602 | 26 | install/uninstall, source_*, release_channels, version_info, venv_sync, gitlock, `_launchers`, `_subprocess_compat` | shipped plumbing |
| 10,390 | 42 | `cloud_agents/`, `proxy/`, anon_*, nous_*, portal, relay*, guest/pool/isolated scope, free tier | shipped (Nous Cloud/Portal) |
| 10,016 | 23 | backup*, worktree*, data_cleanup, prune_advisor, archive_safe, git_pack_tidy, git_commit_graph, checkpoints | shipped |
| 8,147 | 29 | `bundle_migration/`, `left_core_migration/`, migrate*, *_retirement, memory_provider_migration | compat/migration |
| 7,626 | 11 | skills_hub, skills_config, curator, journey, pets, goals, loops, heartbeat, projects_* | shipped |
| 7,393 | 22 | mcp_*, hooks, connectors_cmd, secrets_cli, onepassword, vault, security_*, approvals*, credential_* | shipped |
| 6,468 | 20 | sessions_cmd*, session_*, active_sessions, foreign_sessions*, terminal_breadcrumbs | shipped |
| 6,217 | 17 | process*, pty*, service, linux/macos/windows/win*, resource_limits, mem_trim, stdio | shipped plumbing |
| 5,338 | 20 | `local_runtime/` (local GGUF runtime; catalog.json 306) | shipped |
| 2,780 | 11 | debug*, dump, logs, diagnostics_upload, prompt_size, cpu_profile, sqlite_* | support tooling |
| 14,041 | 63 | Long tail. Largest: browser_connect 1203, cron (CLI) 1075, console_engine 890, ssh_workspace_fs 732, linear+github previews 1371, voice 681, clipboard 414 | mostly shipped |
| 493 | 2 | `data/`: plugin_api.json 348 (plugin import allow-list), former_config_defaults.json 145 (telemetry only) | shipped data |

**Totals and churn.**
- This survey's share is about 272k lines.
- Commit churn (`git log --oneline -- <glob> | wc -l`): web* 2516, gateway* 1488, web_routers 1222, plugin* 1152, update* 1134, kanban* 699, observability 319.
- Test mass (rough `wc -l`): kanban tests 26k, plugin tests 35k, shared_metrics tests 32k, update tests 41k, web tests 144k (sub-survey).

## 2. User-facing contracts (must stay 1-to-1)

### 2.0 Cross-cutting
- **Frozen old-updater import surface.** `tests/compat/old_updater_surface.json` lists 605 bare plus 126 guarded names in 69 modules (407 in `hermes_cli`, 67 in `pm`, 27 in `gateway`).
  - An older `hermes update` that is already running imports these from the NEW tree after the checkout swap. The file's own `_comment` warns: "Deleting a bare name bricks every release that loads it, mid-update".
  - Enforced by `tests/compat/*.py` and `scripts/audit-old-updater-imports.py` (1343 lines).
  - Pure shims exist only for this: `plugin_compat.py` (22 lines, no non-test importer), `psutil_android.py`, `npm_engine.py`, `build_info.py`, and `main.py:1871-1918`'s `__getattr__`.
  - **The rewrite must keep stubs at these import paths (or ship a bridge release first).**
- **Verb table:** docs:45-117. This survey owns gateway, proxy, egress, whatsapp*, slack, send, peer, secrets, vault, migrate, codex-runtime, usage, cron, pause/resume, kanban, project, webhook, hooks, security, approvals, dump, prompt-size, debug, backup, checkpoints, import, cloud, logs, console, pairing, skills, bundles, curator, journey, memory, mcp, connectors, plugins, portal, computer-use, pets, clipboard, sessions, insights, serve, dashboard, webapp, desktop/gui, update, uninstall and worktree.
- **Exit codes:**
  - `update`: 2 = install held (`update_lock.py:78`, shared with Tauri `UPDATE_EXIT_CONCURRENT`), 3 = venv holders (`update_cmd_windows.py:337`), 87 = custody refusal (`update_custody.py:518`).
  - Kanban worker: 78 = terminal provider failure.
  - `dashboard`/`serve`: 75 = port in use; EX_CONFIG = auth refusal or gateway holds the port (`web_server_lifecycle.py:439-536`, `web_server_boundary.py:29-50`).
- **Stdout sentinels that Desktop parses:** `HERMES_BACKEND_READY port=N`, `HERMES_DASHBOARD_READY port=N`, `BACKEND_PORT_IN_USE port=N` (`web_server.py:1370-1374`).

### 2.1 Gateway service (docs:310; `subcommands/gateway.py`; dispatch table `gateway.py:5507`; sub-survey)
- **Verbs:**
  - `run [-v] [-q] [--replace] [--force] [--no-supervise] [--external-supervisor] [--accept-hooks]` (hidden `--idle-exit`, `--sessions-only`).
  - `start|restart [--system] [--all] [--force] [-y] [--detach]`, `stop [--system] [--all] [-y|--interrupt]`, `status [--deep] [-l] [--system]`.
  - `install [--force] [--system] [--run-as-user U] [--[no-]start-now] [--[no-]start-on-login] [--if-missing] [--force-unit-path] [--decline]` and `uninstall [--system] [--decline] [--keep-running]`.
  - `list`, `setup`, `enroll`, `migrate-legacy`, `migrate --multiplex` (exit 0/1/2), `migrate --backends [--apply|--restore|--status] …` (exit 0–8).
  - Hidden `--platform` is accepted and ignored.
  - `stop`/`restart` ask before interrupting live sessions unless `-y`.
- **Client JSON interface:**
  - `ensure [--json] [--timeout 60]` exits 0 ready, 2 invalid, 3 incompatible, 4 auth/profile mismatch, 5 deadline, 6 draining, 7 conflict (`gateway_runtime_cli.py:11-17`). A bad invocation prints exactly `{"endpoint":null,"reason_code":"invalid_invocation","state":"inaccessible"}`.
  - `attach [--start|--recover]` prints the WS URL plus a 30 s ticket.
  - `service-status` prints one JSON line.
  - `tickets --probe|--serve` is a JSON-lines stdin/stdout protocol.
- **Service names** (suffix `""` | profile | `sha256(home)[:8]`, `gateway.py:2131`):
  - systemd `hermes-gateway[-sfx].service`, user dir or `/etc/systemd/system/`.
  - launchd `ai.hermes.gateway[-sfx]` plist in `~/Library/LaunchAgents`.
  - Windows task `Hermes_Gateway[_sfx]`, with `<home>/gateway-service/<task>.{cmd,vbs}` and a Startup-folder fallback.
  - s6 `/run/hermes-service/gateway-<profile>`.
- **Unit contents** (`gateway.py:3035-3135`): `Restart=always`, `RestartForceExitStatus=75`, `SuccessExitStatus=75`, `RestartPreventExitStatus=78`, `KillMode=mixed`, `ExecReload=kill -USR1`, `TimeoutStopSec` from the drain timeouts, `Environment=HERMES_HOME=…`, `HERMES_SUPERVISED_CHILD=1`.
- **Plist and task XML:** plist `KeepAlive{SuccessfulExit=false}`, `ThrottleInterval 30`, `ExitTimeOut 60` (`gateway_launchd.py:372-485`); task XML LogonTrigger with 30 s delay and restart 1 min ×999 (`gateway_windows.py:582-637`). 99 test files pin these names.
- **Files written here:** `gateway_migration.json`, `backend_migration.json` plus `backend_migration/{run.lock, detach-ack-*.json, …}`, `state/gateway.start-attestation.json`, `<root>/gateway-connections.json` and `gateway-connection-tokens.json` (shared with Electron), `runtimes/llamacpp/{server.json, boot.lock}`.
- **Files read here:** `gateway.pid`, `gateway.lock`, `gateway_state.json`, `gateway.sock` (or its `.path` pointer), `host-gateway.{json,lock,token}`.
- **Config:** `gateway.{service_install_choice, multiplex_profiles (false is ignored), standalone ("temporary compatibility shim"), auto_multiplex_migration, systemd_watchdog_seconds, startup_watchdog*, respawn_storm.*, relay_url}` and `agent.{restart_drain_timeout, cron_drain_timeout, restart_after_turn_timeout}`.
- **Behaviour env vars** (against the root rule): `HERMES_RESTART_DRAIN_TIMEOUT`, `HERMES_GATEWAY_MAX_STARTS`, `HERMES_GATEWAY_NO_SUPERVISE`, `HERMES_ALLOW_ROOT_GATEWAY`, `GATEWAY_RELAY_URL`, …

### 2.2 Update / backup / uninstall / migrate / worktree (docs:2290, 1147, 1225, 629)
- **`hermes update` flags** (`subcommands/update.py:8-120`): `--check --plan --list-venv-holders --no-backup --backup -y --keep-stash --branch --switch-branch --force --force-venv --set-channel --channel --install-id --gateway --no-gateway-restart`.
- **Channels:** names match `[a-z0-9-]{≤32}` (`release_channels.py:36`). In practice they are stable (default, `update_channel.py:376`), canary and main.
- **Files:**
  - Marker `<root>/.hermes-update-in-progress` v2, `<pid>\n<started_at>\nct:<s.3f>\n[delegate:…]`. It is read by Tauri (`apps/bootstrap-installer/src-tauri/src/update.rs`) and Electron (`update-marker*.ts`) (`update_lock.py:1-19`).
  - Kernel lock `<git-common-dir>/hermes-update.lock`.
  - Receipts `<root>/logs/update_receipts/*.json` (keep 20, schema 1: `kind update_id correlation_id action_id argv pid outcome steps[] skips[] gateway_restart fleet[] stop_reason exit_code`, `update_receipt.py:154-167`).
  - Chat `/update` IPC: `<home>/.update_prompt.json`, `.update_response`, `.update_exit_code`.
  - Pause record `<root>/.hermes-update-paused-gateways.<install_key>.json`.
  - `install-stamp.json` schema 2.
- **Env vars:** `HERMES_UPDATE_HANDOFF_PID`, `HERMES_UPDATE_STATUS_FILE`, `HERMES_UPDATE_UI_ACTIVE`.
- **Config:** `updates.{check, pre_update_backup quick|full|off (legacy bools), backup_keep, non_interactive_local_changes, auto_switch_parked_branch, parked_branch_strategy, refresh_cua_driver}` (`config_defaults.py:2291-2325`) and `update.installs.<id>`.
- **Backup and import:**
  - `hermes backup -o -q -l -k N --routines-paused`.
  - `hermes import ZIP --force --keep-host --messaging-off --routines-paused`. There is no `restore` verb.
  - A full backup is a manifest-less zip of the root; out-of-home memory files go under `_external/` (`backup.py:187,455`).
  - Quick snapshot: `<home>/state-snapshots/<id>/manifest.json` with `{id,timestamp,label,file_count,total_size,files,failed_dbs,oversized_skipped}` (`backup.py:1328`).
- **Uninstall:** `--full|--gui|--data|--migrate-from-source PATH`, plus `--keep-checkout --force-stop --json --gui-summary --yes --dry-run` and 7 hidden Desktop flags.
- **Migrate:** `hermes migrate xai|relay|<openclaw|claude-code|codex|cursor|grok-bot|openbot>`.
- **Worktree:** `hermes worktree list|audit|prune|restore` (refs `refs/hermes/archive/<tree>`), plus `worktrees.*` config.

### 2.3 Web / dashboard / webapp / cloud / peer (docs:2014-2207, 1290, 567, 981)
- **CLI flags:**
  - `dashboard`/`serve` share `--port 9119 (0=OS) --host 127.0.0.1 --insecure(no-op) --skip-build --isolated --stop --status`.
  - `dashboard` adds `--no-open`, hidden `--external-supervisor` (the Docker s6 contract) and `register|password`.
  - `serve` adds `--ssh-session-token-file --ssh-owner-nonce`, which Desktop SSH passes (`subcommands/dashboard.py:37-67`).
  - `webapp`: `--host --port --no-open --force-build --skip-build --build-only|--status|--sign-out`, plus `register|password`.
  - `cloud list|move|undo`; `peer add|set|list|remove|dm|run|status|stop --json`; `pairing list|approve|revoke|clear-pending`; `webhook subscribe|list|remove|test`.
  - `proxy start|status|providers` (aiohttp, port 8645, `proxy/server.py:40`).
- **HTTP surface:** 442 routes, 384 of them core (GET 196, POST 167, PUT 36, DELETE 31, PATCH 9; counted from the live `app.routes`, sub-survey).
  - Every path/method that `apps/desktop` or `apps/shared` call is a contract.
  - 50 routes are referenced only by `web/src`, the deprecated SPA.
  - Prefixes do not map to router files: `/api/gateway/*` spans actions, ops and backend_migration.
  - Two file APIs: `/api/files/*` (SPA) and `/api/fs/*` (Desktop).
- **WebSockets (12):**
  - `/api/ws` carries JSON-RPC, subprotocol `hermes-gateway-v1`, with the ticket in subprotocol `hermes-gateway-ticket.<t>` (`web_server_boundary.py:182`).
  - `/api/pty` carries raw bytes, resize `\x1b[RESIZE:c;r]`.
  - Also `/api/events?channel=`, `/api/console`, `/api/display/ws`, `/api/audio/{transcribe,speak}-stream`, `/api/host-terminal` and `/api/relay/{id}/{path}`.
  - Close codes: 4400, 4401, 4403, 4404, 4408, 4513, 4514.
- **Auth: 15 credential kinds.**
  - `X-Hermes-Session-Token` or a Bearer token (`web_server.py:235,307-318`).
  - Cookies `hermes_session_{at,rt,provider,pkce}`, `hermes_sso_attempt` and `hermes_webapp_signin`, with `__Host-`/`__Secure-` variants (`dashboard_auth/cookies.py:36-45`).
  - WS tickets (30 s), file tickets (60 s / 3 uses), `X-Hermes-Gateway-Ticket`, peer pass, pool-claim secret, and a NAS JWT on `/api/cron/fire`.
  - 8 public `/api` paths (`dashboard_auth/public_paths.py`).
  - A non-loopback bind or a public_url always gates.
- **Env:** `HERMES_DASHBOARD_SESSION_TOKEN` (a literal or `file:<path>`), `HERMES_DASHBOARD_{PUBLIC_URL,OAUTH_CLIENT_ID,PORTAL_URL,BASIC_AUTH_*}`, `HERMES_WEB_DIST`, `HERMES_PARENT_PID`, `HERMES_DESKTOP_READY_FILE`.
- **Config:**
  - `dashboard.{theme, public_url, sessions gateway|legacy, trusted_proxies, ws_ping_*, oauth.*, basic_auth.*, hidden_plugins, …}`.
  - `webapp.{enabled, host, port 9120, public_url}`.
  - Files: `webhook_subscriptions.json` (0600) and `logs/dashboard-auth.log`.

### 2.4 Kanban (docs:828; `kanban_parser.py`)
- **Verbs** (`--board` is global; both `list` and `ls` must work), 140 flags in total:
  - Boards: `init`, `boards {list,create,rm,switch,show,rename,set-default-workdir,export,import}`.
  - Tasks: `create swarm list|ls show assign set-model reclaim reassign edit link unlink claim comment attach attachments attach-rm`.
  - Lifecycle: `complete block schedule unblock request-review request-changes reopen-review promote archive`.
  - Dispatch and maintenance: `tail dispatch daemon(deprecated) watch stats notify-{subscribe,list,unsubscribe} log runs heartbeat assignees context specify decompose diagnostics gc repair`.
- **Paths** (`kanban_db.py:400-600`):
  - Root is `HERMES_KANBAN_HOME` or the default root, **shared across profiles by design** (`:402-404`).
  - The `default` board lives at `<root>/kanban.db`; other boards at `<root>/kanban/boards/<slug>/{kanban.db,board.json,workspaces/,attachments/,logs/}`.
  - Current-board file `<root>/kanban/current`; sidecars `kanban.db.{init,dispatch}.lock`.
- **Schema** (`kanban_db.py:778-989`): no `user_version`; migrations are additive ALTERs plus rebuilds of drifted tables into `<t>_legacy` (`kanban_db_connect.py:947-1222`).
  - `tasks` has 39 columns. Id is `t_<8hex>`. The rest: status, assignee, priority, workspace_kind scratch|worktree|dir, workspace_path, branch_name, project_id, claim_lock, claim_expires, tenant, idempotency_key, consecutive_failures, worker_pid, worker_started_at (fingerprint text despite INTEGER affinity), current_run_id, skills JSON, model/provider_override, reasoning_effort, max_retries, goal_mode, goal_max_turns, session_id, block_kind, block_recurrences, scheduled_until, …
  - Other tables: `task_links`, `task_comments`, `task_events(kind, payload JSON, run_id)`, `task_runs` (status running|done|blocked|crashed|timed_out|failed|released; outcome completed|blocked|crashed|timed_out|spawn_failed|gave_up|reclaimed), `task_attachments`, and `kanban_notify_subs` (PK task, platform, chat, thread; event cursors).
- **Statuses:** triage, todo, scheduled, ready, running, blocked, review, done, archived. The manual-move matrix (`kanban_workflow.py:114-142`) is pinned to the dashboard API by `tests/plugins/test_kanban_workflow_matrix.py`. Block kinds are dependency|needs_input|capability|transient.
- **Env** (repo-wide mention counts):
  - `HERMES_KANBAN_{TASK 280, DB 159, BOARD 86, RUN_ID 65, HOME 46, CLAIM_LOCK 30, WORKSPACES_ROOT, WORKSPACE, BRANCH, ATTACHMENTS_ROOT, GOAL_MODE, GOAL_MAX_TURNS, TURN_RECOVERY, STOP_NUDGE}`.
  - Tuning: `…_{CLAIM_TTL,CRASH_GRACE,RATE_LIMIT_COOLDOWN}_SECONDS`, `BUSY_TIMEOUT_MS`.
  - Board order: `board=` > `HERMES_KANBAN_BOARD` > `HERMES_KANBAN_DB` > the current file.
- **Config** `kanban.*` (19 keys, `config_defaults.py:1828-1897`): dispatch_in_gateway, notify_in_gateway, review_dispatch, dispatch_interval_seconds 60, failure_limit 2, max_in_progress (None = MemTotal/512MiB clamped to 2..8), max_in_progress_per_profile, dispatch_profiles, auto_decompose, auto_decompose_per_tick 3, dispatch_stale_timeout_seconds 14400, reconcile_orphans, done_sub_retention_days 30, orchestrator_profile, default_assignee, auto_subscribe_on_create, worker_log_*.
- **Worker wire:**
  - The dispatcher spawns `python -P -m hermes_cli.kanban_worker_client` (`kanban_db_dispatch.py:2473`).
  - The client submits `kanban.run` to the assignee profile's gateway ("owner") and reads `prompt.receipt`, waiting ≤180 s for owner silence (`kanban_worker_client.py:19-26`).
  - Agent tools are `tools/kanban_tools.py` (other survey).
  - Hooks: `kanban_task_{claimed,completed,blocked}`, `on_kanban_{worker_spawned,worker_exited,worker_stale_claim,task_updated,dispatch_tick}`.

### 2.5 Plugins / hooks / MCP / secrets (docs:1752, 1652, 1712, 1734, 608, 684)
- **`hermes plugins` verbs:** (TUI) `install <id> [--force --ref SHA --allow-removed] search update [name|--yes] remove|rm|uninstall enable disable config|configure|settings list|ls idle-tasks doctor [--ci] pack {install,export,show} validate browse show compat adopt trust-update-url capabilities`.
- **Manifest:** `plugin.yaml` (`SUPPORTED_MANIFEST_VERSION=2`, `plugins_manifest.py:43`) or portable `plugin.json` (Agent Plugins v1, `agent_plugins.py:46`). Fields: name, version, kind, requires_env, optional_env, provides_tools/hooks, requires_hermes, capabilities, api_version, requires_plugins, python_dependencies, config_schema, emits/listens, provides_locales, …
- **Entry point:** a directory with `__init__.py: register(ctx)`.
- **Sources, later overriding earlier:** bundled `plugins/` (or `HERMES_BUNDLED_PLUGINS`), `<home>/plugins/`, `./.hermes/plugins/` (if `HERMES_ENABLE_PROJECT_PLUGINS`), and the `hermes_agent.plugins` entry points (`plugins.py:1-8`).
- **On disk:** `<home>/plugins/.install-metadata.json` (source, revision, pin, catalog provenance), the untrusted in-plugin `.hermes-catalog.json`, the catalog cache (6 h, with an in-tree fallback), the `removed.yaml` kill list, and pm receipts of kind `plugin-check`.
- **Config:** `plugins.{enabled, disabled, entries.<id>.{settings,allow_tool_override}, clone_timeout_seconds 300, hook_callback_timeout 30, load_timeout_seconds 10, auto_update_check_hours 24, auto_apply false, isolation in_process|host, host.launcher, mcp_tools}` (`config_defaults.py:1657-1682`) and `_default_plugins_installed`.
- **Published API:** `data/plugin_api.json` holds 216 import entries in 24 groups. `validate` only warns on other imports (`plugin_validate_private_imports.py`); `scripts/boundary_lint.py` covers in-tree plugins. The ctx surface is `PluginContext` (`plugins_context.py`, 980 lines).
- **Hooks:**
  - `VALID_HOOKS` has 51 names (`plugins.py:114-220`). It doubles as the shell-hook allow-list; `transform_api_error_classification` is refused for shell hooks.
  - Shell hooks: config `hooks:`, `hooks_auto_accept`, `--accept-hooks`, `HERMES_ACCEPT_HOOKS`; `hermes hooks list|test|revoke|doctor`.
- **MCP:** `hermes mcp add|remove|list|test|configure|login|reauth`. `install|catalog|picker` are removed stubs; `install` exits 1.
- **Other verbs:** `hermes secrets bitwarden|onepassword …`, `hermes vault`, `hermes connectors list|accounts|connect|rename|disconnect`, `hermes security audit` (OSV.dev), `hermes approvals suggest|test`.

### 2.6 Telemetry (opt-in)
- **Consent:** keys `telemetry.shared_metrics.{enabled:false, send:false, endpoint, offer_version}` (`config_defaults.py:2274-2284`).
  - The offer has two answers that set both keys together (`shared_metrics_consent.py:22-26`). `OFFER_VERSION=2` re-asks old refusals once.
  - The offer appears in every `hermes setup`, before the first interactive chat (`main.py:1515`) and in Desktop's consent strip. The gateway never asks.
- **Wire:** `https://telemetry.nousresearch.com/v1/telemetry` (`shared_metrics_send_config.py:15`). It is not env-overridable, and must be HTTPS unless the host is localhost.
  - Package `hermes.shared_metrics.v4`, store schema "2" (`shared_metrics.py:36-37`), event `hermes.metrics.event.v4`.
  - Store: `<home>/telemetry/shared_metrics/metrics.sqlite3` (`shared_metrics.py:212-213`).
  - A package is sent only if its whole period lies inside a consent window. The installer only leaves receipts (7 days max, `shared_metrics_install_run.py:1-40`).

### 2.7 Long tail (docs line in brackets)
- `hermes sessions` [1908]: (picker) `list browse export delete prune archive stats rename optimize optimize-storage repair repair-routing repair-prompts refresh-prompts repair-profiles recover retitle-skills set-journal-mode clean-markers pinned pin unpin adopt discard`. Export formats: jsonl, html (single file), md, qmd.
- `hermes skills search|install|list|update|audit|reset|publish|export|tap|trust|add|remove` [1498] (`skills_hub.py`).
- `hermes cron list|edit|pause|resume|run|status|doctor|tick` [800].
- `hermes send` [514] (a stdin scripting contract).
- `hermes logs` [1318], `debug share` [1116] (allow-listed summary plus fail-closed redaction, uploaded to Nous S3), `dump` [1040], `prompt-size` [1394].
- `checkpoints` [1187], `pets` [1887], `clipboard image --json` [1851], `project` [959] (`<home>/projects.db`, per profile).
- Output formats: `chat -q --format stream-json` (one JSON object per line, `stream_json.py`, docs:168) and `-z` one-shot output (`oneshot.py`, docs:213).
- Terminal escapes OSC 9/777/7501/7577 (`terminal_notify.py`, `program_resume.py`).

## 3. Module map

**Direction.**
- The call chain is `main.py` → `subcommands/*` (parser builders, `cmd_*` injected) → `<topic>.py` facade → `<topic>_*.py` siblings → `hermes_cli.config`, `hermes_constants`, `gateway.status`, `persistence`.
- Splits are cyclic. Siblings reach back into the facade late so that tests monkeypatching the facade keep working:
  - Kanban: 218 `_kb.` calls (`rg -c "_kb\." hermes_cli/kanban_db_*.py`).
  - Update: 148 `_m()` calls into `main`.
  - Web: 155 `web_deps.late()` uses (sub-survey).
- **Inverted edges:** core imports web modules. `web_server_profiles` has 71 importers, including `persistence/sqlite/.../usage_analytics.py`; `web_server_gateway` 61; `web_session_sockets` 30 (sub-survey).

**Entry points.**
- `main.py` verbs.
- `python -m hermes_cli.kanban_worker_client`.
- `python -I -S hermes_cli/update_completion.py req res` (the post-swap child).
- `plugin_host_child.py`.
- `python -m hermes_cli.bundle_migration`.
- `web_server.start_server` (`:1497`), which the gateway also mounts via `gateway/run_api.py:62-200`.
- `hermes gateway run`, whose daemon boot (watchdog, respawn storm, conflict guards) lives in `hermes_cli/gateway.py::run_gateway` (`:4281-4534`), not in `gateway/`.

**Hot path on every `hermes` command** (`main.py:24-29, 3180-3215`):
1. `_early_recovery` (1480 lines) is imported first.
2. `_subprocess_compat` (1340 lines, 161 importers).
3. Update-debt recovery: the latest receipt plus `update_pause_record.recover()`.
4. `boot_bootstrap`.
5. `venv_sync.check_runtime`.
6. Chat only: `shared_metrics_process.begin_process` (`main.py:1557`) and the consent offer.
7. Unknown verbs and dashboard only: plugin discovery (`main.py:2334-2341, 2995`).

| cluster | main modules (lines) and what each owns |
|---|---|
| kanban 17.0k | `kanban_db` 4170: kernel, dataclasses Task/Run/Comment/Attachment/Event, paths, all transitions, 171 defs. `_dispatch` 2730: tick, spawn, reap, crash/stale detection, caps. `_connect` 1348: open, flocks, corruption quarantine/repair, migrations, `write_txn`. `_workspace` 836, `_notify` 465, `_context` 239 (worker prompt), `_graph`, `_schedule`, `_boards`, `_respawn_guard`. CLI: `kanban.py` 1465, `_parser` 480, `_ops` 410. LLM helpers: decompose/specify/swarm 884. `_diagnostics` 910, `_transfer` 371, `_pr_acceptance` 303. Worker side: `worker_*` 525, `owner_recovery` 309. `kanban_workflow` 142 is pure data (columns plus manual matrix). |
| plugins 29.4k | `plugins.py` 1598: facade plus `PluginManager(PluginLoaderMixin, PluginDispatchMixin, PluginLedgerMixin)` (`:278`); re-exports about 60 sibling names (`:40-71`). `plugins_context` 980: `PluginContext(…CtxMixin×2)`. `_loader` 973, `_dispatch` 842 (hooks, middleware, event bus, prompt sections), `_manifest` 595, `_discovery` 331, `_ledger` 343, `_activation(_live)` 533. Install: `plugins_cmd*` 5.0k, `install_scan(_context)` 1377, `_transaction` 234, `_admission` 89, `_updates/_cadence/_auto_update` 1077. Catalog: `plugin_catalog*` 958, `plugin_packs` 587, `default_plugins*` 1450. Isolation: `plugin_host` 804, `_child` 695, `_wire` 463, `plugin_isolation*` 601. Lint: `plugin_validate*` 2178, `plugin_dev` 525. |
| telemetry 24.6k | `shared_metrics` 810 (store, daily package), `_sender` 526, `_consent` 193. Closed vocabularies: `_contract` 1996, `_catalog` 324, `_fields` 298. `relay_shared_metrics` 1706 (NeMo Relay subscriber, `agent.relay_runtime`). 25 `shared_metrics_<domain>.py` call-site APIs. Called from 99 non-test .py files (232 lines) and 56 Desktop TS files. |
| update 27k+ | `update_cmd` 1984 → git (`_git` 753, `_stash` 868, `_commit` 745 commit point, `update_custody` 848, `update_lock` 1726) → pause/fleet 7.3k in 17 modules (`_posix_pause` 952, `_windows` 1729, `update_pause_record` 1083, `_fleet` 1972, `_fleet_verify` 543, `update_host_obligation` 482, …) → completion (`update_completion` 636, `update_finish` 201, `source_*`) → `update_receipt` 1558. Compat: `_old_updater`, `_update_takeover`, `old_updater_*`, `update_handoff` 992. |
| web 61k | `web_server` 1630 (app singleton, 50 `include_router`), 46 routers 23.9k, 37 `web_server_*` helpers 13.5k, `dashboard_auth/` 4.0k plus `plugins/dashboard_auth` 1.7k, `webapp*` 2.3k, `dashboard_procs` 1097 and `main_dashboard` 1340 (process attach/re-exec), `cloud_agents/` 2.3k, `proxy/` 858. Misfiled by name: `anon_*`/`nous_*` 4.4k (Nous account), `route_identity`, `middleware` (agent tool middleware). |
| gateway 34k (+13k related) | Only about 23.9k is service management. **`gateway.py` 5517 does it all at once:** process scan, liveness, systemd units/linger, launchd PID parsing, reaper, served-profile guards, `run_gateway` daemon boot, `_cmd_*` handlers. It imports `gateway_launchd` 1223 and is imported back (126 `_gw()` calls; about 40 private names re-exported at `:3750-3796`; 48 importers). Also: `gateway_windows*` 2603, `gateway_runtime*` 2780 (ensure/attach/tickets over the control socket), `gateway_migrate*` + `serve_cutover` 7684, multiplex 672, setup 1096. A second backend abstraction lives in `service_manager.py` 773. **Not service code, misfiled by prefix:** `gateway_agent` 1615 / `gateway_session_store` 737 / `gateway_connection` / `gateway_chat*` (7.2k: the classic CLI as a gateway client, imitating `AIAgent`/`SessionDB`); `gateway_connections*` 3.7k (a Python copy of Electron's connection registry and SSH code); `pty_*`/`win_pty_bridge` 1.8k (dashboard terminals); `local_runtime/` 5.0k (llama.cpp). |
| long tail | Flat command modules, each imported once by its `subcommands/` builder. `rg` over all 63 long-tail modules finds no file without an importer. |

## 4. State and lifecycles

### Kanban
- **Ownership.** One SQLite file per board, shared by every profile (and other homes via `HERMES_KANBAN_HOME`).
  - Writers: CLI processes, the gateway-embedded dispatcher, the deprecated `kanban daemon` (plus `plugins/kanban/systemd/hermes-kanban-dispatcher.service`), workers through tools, the dashboard plugin (48 routes) and the gateway notifier.
  - Every write is `write_txn` (`BEGIN IMMEDIATE` plus busy retry, `kanban_db_connect.py:1292`).
- **Task state machine.**
  - Main paths: triage → todo (specify/decompose); todo → ready (all parents done, `recompute_ready`); ready → running (`claim_task`: atomic `claim_lock`/`claim_expires` write plus a new `task_runs` row); running → done | blocked | review | ready (crash, timeout, stale, reclaim); review → ready (request_changes) | done; blocked → ready (unblock); scheduled → ready (`wake_due_scheduled`); any → archived.
  - Guards: `failure_limit` consecutive failures auto-block (`kanban_db_dispatch.py:1341`), and exit 78 blocks on the first attempt; `BLOCK_RECURRENCE_LIMIT=2` re-blocks route to triage (`kanban_db.py:114`); `block_kind=dependency` goes to todo; a parent reopen invalidates descendants; a delegated child is fenced by path.
  - **The transitions are scattered.** There are 98 `status = '<literal>'` SQL sites in 8 files: `kanban_db` 48, `_dispatch` 34, `_schedule` 6, and the rest in `_graph`, `_connect`, `_swarm`, `_transfer` and `_ops`. `kanban_workflow.py:12-16` admits "~20 conditional status writes" are not modelled. This is the top TLA+ target.
- **Runs.**
  - Lifecycle: claim → spawn (pid plus fingerprint `"<boot>|<start>"`) → heartbeat extends `claim_expires` → `_end_run` writes the outcome.
  - Reclaim triggers: TTL expiry, a dead fingerprint, stale heartbeat (`dispatch_stale_timeout_seconds`), NULL-claim orphans, `max_runtime_seconds`.
  - Liveness needs pid AND fingerprint (`kanban_db_dispatch.py:348`); 'unverified' rows are never signalled.
- **Dispatcher tick:** (1) non-blocking `kanban.db.dispatch.lock` flock, skip if held (`kanban_db_connect.py:164`); (2) reclaim → promote → auto-decompose (≤3); (3) spawn within caps (host-global across boards and lanes, per-profile, `dispatch_profiles` allow-list); (4) PASSIVE WAL checkpoint every 300 s (`:222`); (5) hooks fire after the lock is released.
- **Implicit invariants:**
  - (a) A single dispatcher per board. But the flock becomes a no-op when the lock file cannot be opened (`kanban_db_connect.py:193-197`), and CLI writers never take it.
  - (b) `tasks.current_run_id` equals the one open `task_runs` row. Three repair passes exist for drift: `_backfill_legacy_inflight_runs`, `_reclaim_dangling_run`, `reconcile_orphaned_running`.
  - (c) `tasks.claim_*` mirrors `task_runs.claim_*`, but the two are written separately.
  - (d) `project_id` names a row in a per-profile `projects.db` while the board is shared (`kanban_db_project_link.py:1-4`).

### Plugins
- **Lifecycle:** discover (dirs plus entry points; `resolve_manifest_winners`) → gate (enabled/disabled, `removed.yaml`, capability consent) → load (import plus `register(ctx)` under `load_timeout_seconds`, abandoned-load guard) → ledger (every registration paired with its inverse, so unload replays in reverse) → activate "now vs next session" (`plugins_activation.py`), which guards the prompt cache.
- **Install:** clone into staging → scan verdict safe | caution | dangerous, and `--force` cannot pass dangerous (`plugins_install_scan.py:1-12`) → PM dependency admission → `plugins_transaction` publish → write the sidecar.
- **Provenance** is a 2×2 of sidecar row × `.git` (`plugins_provenance.py`).
- **Update cadence:** at gateway start and on its tick, every `auto_update_check_hours`; writes a receipt; applies only with `auto_apply`.
- **Default plugins** install once per home (`default_plugins.py:1-12`).
- **Host mode:** one child per profile replays every ctx call over framed JSON-RPC (`plugin_host.py:1-12`).
- **Writers of `plugins.*` config:** CLI, Desktop and `ctx.set_config`.

### Telemetry
- **Store:** SQLite store schema 2, migrated in place from 1 (`shared_metrics.py:547-583`). Counter rollups become a daily package, which is exported and then sent if its window is consented.
- **Process markers:** `markers/<kind>-<pid>.json`, plus a daemon thread that reports dead predecessors (`shared_metrics_process.py:129-165`).
- **When collection is off,** every chat start deletes receipts and 3 marker directories (`:141-147`).

### Update (sub-survey; condensed)
- **Phases:** lock (marker plus kernel flock) → pre-update backup → Windows pause → fetch and select the channel target → stash/park → **commit point** (`update_cmd_commit.py:1-13`: arms the interrupted-pull marker, recovery closure, completion debt and host restart obligation) → POSIX drain (`pause-for-update`, 120 s) → git moves the tree → completion child (pm deps, launch files, builds, fleet restart plus `code_sha` verify) → receipt finalized.
- **Recovery:** the next launch's `_early_recovery` restores a torn checkout; `venv_sync.prepare_launch` reruns completion; `update_pause_record.recover()` resumes paused gateways.
- **Debt stores (3):** host obligation, legacy per-home `fleet_restart_pending` and `serve_restart_pending/`.

### Web (sub-survey; condensed)
- **Shared mutable state:** one module-global `app` with about 26 untyped `app.state` attributes and `_SESSION_TOKEN`, mutated by `serve`, `dashboard`, the gateway private listener and the Webapp listener (`gateway/run_api.py:95-160`). There are 6 in-memory ticket stores.
- **Exit watchdogs (5 daemon threads):** parent death (`lifecycle.py:380`), idle (SSH only), code skew, owner superseded and dependency generation. Three of them share one admission fence (`web_server_skew_exit.py:56`).
- **Auth chain:** host check → token seam (pool claim → peer pass → native grant → bearer) → cookie session with single-flight refresh (`dashboard_auth/middleware.py:313,400`) → plugin gate. Sign-out or rotation closes tracked sockets.
- **Load-bearing ordering:** middleware order and router include order (`web_server.py:417-420, 797`). Multi-profile activation must run last because it freezes `os.environ` (`:1584-1592`).

### Gateway service (sub-survey)
- **Service lifecycle:** not-installed → `install` (write unit/plist/task, `daemon-reload`, enable, optional start; records `gateway.service_install_choice`) → running (the supervisor owns restarts: exit 75 = restart, 78 = fatal config, no restart; launchd parks 78 via `stderr_timestamp`) → `stop` → `uninstall` (`--keep-running` only disables login start). Every start/restart/status regenerates the whole definition to compare it and rewrites it if stale (`gateway.py:3197-3236`, `gateway_launchd.py:646`), guarded by `gateway_service_owner`.
- **`restart` guard chain:** 10 ordered branches before anything acts (`gateway.py:5294-5381`): inside-gateway refusal, named-profile lifecycle, multiplexer serves the profile, live sessions, s6, `--all`, orphan reap, service restart, linger, external supervisor, then foreground stop/wait/port-free/start.
- **"Is a gateway running?" has 8 sources:** `gateway.pid`, control-socket `identify`, a `/proc`/`ps`/wmic scan (`gateway.py:558-760`), service MainPID, host rendezvous record, `gateway_state.json` `served_profiles`, Windows start attestation, `owned_gateway_pid`. About 12 modules read `gateway.pid` directly.
- **Migrations:**
  - `migrate --multiplex`: plan → preflight → manifest → remove secondaries → flag → restart → wait ≤90 s. A leftover manifest outranks preflight and is resumed (`gateway_migrate.py:1-20`); it also auto-runs after `hermes update`.
  - `migrate --backends`: manifest states `done|rolled_back|restored`; a killed run rolls back next time (`gateway_migrate_backends_apply.py:68-72,229`).
- **Unenforced invariants:**
  - Service identity is recomputed per call from `os.environ`, and `systemd_unit_is_current()` rewrites `HERMES_HOME` as a side effect (`gateway.py:3163-3171`).
  - The drain budget is baked into `TimeoutStopSec` at generation but read live by the gateway.

## 5. Bloat map (ranked by lines saved; "est." = estimate)

| # | item | evidence | est. saved |
|---|---|---|---:|
| 1 | JSON telemetry schemas: v1–v3 are history, and v4 is a hand-kept mirror of the Python contract | No product code reads any `*.schema.json` (`rg "schema.json" --type py -g '!tests/**'`: only `scripts/smoke_nemo_relay_shared_metrics.py`). They ship as package data (`pyproject.toml:776`); v1 is read by one test (`test_relay_shared_metrics.py:84`). v4 has 211 enum lists mirroring `shared_metrics_contract.py`/`_catalog.py`. Generate v4 from the Python types; drop v1–v3 (5,675 lines). | 11.8k |
| 2 | Web routers plus `web_server_*` helpers duplicate domain logic per resource | pairs: `web_server_cron` 654 + `web_routers/cron` 1034; `web_server_sessions` 623 + `sessions` 1306; `web_server_messaging` 330 + `messaging` 1389; `web_server_config` 978 + `config_env` 1331 + `models` 465 + `local_models` 1071 (sub-survey) | 9–11k |
| 3 | Update fleet/obligation sprawl: 17 modules, 3 debt stores, for a design that claims "exactly ONE gateway per host" | `update_host_obligation.py:3-8` vs per-unit enumeration and `collapse_units_to_host_processes` (sub-survey) | ~6k |
| 4 | Deprecated dashboard SPA backend | 50 routes called only by `web/src`; `web_server_dashboard` theme/plugin hub ~800; `main_web_build` 210. Product decision needed (docs:109 says "Deprecated"). | 5–7k |
| 5 | One-time `gateway migrate --backends` (serve/dashboard → Webapp): own manifest, lock, detach protocol, Windows variant, 9 exit codes | `gateway_migrate_backends_*` 5.9k + `serve_cutover` 213, added 129755bcfb (2026-11-09); duplicates `_systemctl`/`_launchctl`/`parse_show` from `gateway.py:2396,1082,1077`. Keep a read-only report (about 400) or time-box it. | 4.5–6k |
| 6 | In-place tree mutation under running processes forces torn-tree recovery, the recovery closure, the ZIP journal, the POSIX pre-swap pause, stale bytecode handling and post-swap compat | `_early_recovery` 1480 + `_zip` 289 + `update_cmd_commit` 745 + `update_custody` 848 + `posix_pause` 952 + gates ~700. Replace with side-by-side generations plus a pointer flip. | ~5k |
| 7 | Kanban kernel scatter: 98 status-write sites, 3 drift-repair passes, duplicated claim columns, cyclic god-file split | §4; `_kb.` back-references 218; 54 test monkeypatches of `kanban_db` (`rg -c "monkeypatch.setattr\((kb\|kanban_db)" tests`). Collapse into one transition table over `(Task, Run)` with claim fields only on `task_runs`. | ~5k of 17k |
| 8 | Gateway client-adapter layer: the classic CLI imitates `AIAgent.run_conversation`/`SessionDB` over `prompt.submit` so that 25 `cli_*` mixins keep their old calls | `gateway_agent.py:1-9`, `gateway_session_store.py:1-15`; 7.2k → about 2.5k if the CLI calls the RPC client directly (belongs with cli-core) (sub-survey) | ~4.5k |
| 9 | Plugin system: mixins, an about-60-name re-export facade, 10 tiny ctx helper modules, two update verbs (`plugins_updates` + `_cadence` + `_auto_update` = 1077) | `plugins.py:40-71, 278`; `plugins_context.py:38`. One registry plus a `ctx` object, with update check and apply in one module. | ~4k |
| 10 | Saved gateway connections implemented twice: Python copy of Electron's `connection-registry.ts`/`ssh-connection.ts`/`remote-lifecycle.ts`, both writing `gateway-connections.json` | `gateway_connections_normalize.py`, `_ssh_transport.py`, `_ssh_remote.py` docstrings; shared fixture `normalize_cases.json`. Pick one owner. | ~3.7k |
| 11 | Five update "where is it / how did it end" records plus two journals | `update_receipt` 1558, `update_stage` 139, `update_handoff` 153, `update_finish` 201, `update_completion` 636; pause record 1083 vs host obligation 482, each with its own mutex | ~3.5k |
| 12 | Web auth: 15 credential kinds, 10 middlewares, 6 ticket stores, register/password CLI duplicated | `_ws_auth_reason` 160 lines (`web_server_chat.py:204-364`); `dashboard_register.py` vs `webapp_access.py:789` (sub-survey) | ~3.5k |
| 13 | Web process lifecycle: 5 exit watchdogs, 5 `busy()` probes, 4 discovery records | `dashboard_procs` 1097, `main_dashboard` 1340, `lifecycle` 692, exit modules 451; ready file + sentinel + rendezvous + ledger "beside — not instead of" (`web_server.py:1356-1374`) | ~3.2k |
| 14 | Plugin admission lint shipped to every user (`plugin_validate*` 2178, `plugin_dev` 525, `install_scan_context` 800) | catalog-maintainer tooling; `validate` only warns. Move to `scripts/` or a dev plugin; keep `install_scan` (577). | ~3k (move) |
| 15 | `observability/` per-domain modules (25 × ~250) behind one store | each is a thin "build dims, call `record_counter`" API; one typed `Metric` registry plus a table | ~3k |
| 16 | Per-profile gateway topology kept after "multiplex-only, no opt-out" (ed703493da, 2026-09-21) | 3-way suffix naming, `legacy_launchd_labels_for_install` (`gateway.py:2751`), `gateway_windows_legacy`, the `gateway.standalone` shim, `gateway_multiplex_mode` 395, `migrate --multiplex` 1.6k, served-profile guards `gateway.py:3904-4186` | ~2.7k |
| 17 | Comment archaeology in `gateway*.py`: 6.3k of 34.0k lines are comments or docstrings (18%); `gateway.py` cites 77 issue numbers; 71% of its commits are fixes (1054/1487) | e.g. a 20-line comment on one frozenset (`container_boot.py:13-43`) (sub-survey) | ~2.5k |
| 18 | Windows-specific update path | `update_cmd_windows` 1729, `_install_repair` 351, `desktop_release_holders` 239; generations remove locked-venv renames (sub-survey guess) | ~2k |
| 19 | Old-updater compat as hand-written modules | 992 lines of modules plus stubs in `update_cmd.py:126-160`; generate stub files from the JSON (~400) | ~2k |
| 20 | Five relay/proxy implementations: 3 WS pumps, 3 HTTP forwarders | `web_server_session_relay.py:566`, `web_server_display_relay.py:245`, `webapp_relay_proxy.py:484`; `peer.py:143`, `webapp_relay_proxy.py:85` | ~1.9k |
| 21 | Duplicated service plumbing: 2 backend dispatchers with different probe orders, 4 `_systemctl` wrappers, 2 `_launchctl` wrappers, 3 process scanners | `service_manager.py:57` vs `gateway.py:4650-4671` (`globals()[f"systemd_{verb}"]`); `_systemctl` at `gateway.py:2396`, `gateway_migrate_backends_host.py:50`, `update_cmd_fleet.py:694`, `main_dashboard.py:156` | ~1.5k |
| 22 | File locking hand-rolled in 44 files (16 in `hermes_cli`), no shared helper | `rg -l "fcntl\.flock\|msvcrt\.locking" --type py -g '!tests/**' \| wc -l` = 44; classes `UpdateLock`, `ZipSwapLock`, `_ShallowLock`, `DesktopBuildLock`, `_FileLock`, `_RecordLock`, kanban `_try_lock_nb` | ~1.5k |
| 23 | SQLite open/WAL/busy-retry repeated per store | about 20 files set WAL/busy_timeout (`kanban_db_connect` 1348, `shared_metrics`, `projects_db`, `sqlite_util`, `persistence/sqlite/*`, `cron/executions`, …); a shared `sqlite_support.apply_wal_with_fallback` exists but kanban adds its own corruption quarantine (~500 lines) | ~1.5k |
| 24 | Session data-repair verbs for past bugs | `repair-prompts` (pre-#122822 bug), `repair-routing`, `repair-profiles` 703, `set-journal-mode` (#100896), `optimize-storage` (v23 FTS migration), `retitle-skills`. Keep the verbs (documented) but they need not survive a new storage engine. | ~1.5k |
| 25 | Two post-update maintenance pipelines, plus "restore what the migration damaged" | `update_cmd_maint._run_post_update_maintenance` (`:1207`) vs `post_update.run_steps` (`:359`); `backup.py:1536-1858` restore_* | ~1.2k |
| 26 | Eight "is a gateway running" sources (§4) | collapse to control-socket `identify` plus `gateway.pid`, with a process scan only for `--all` | ~1k |
| 27 | Windows launcher layers (task → `.vbs` → `.cmd`, Startup fallback, start attestation) | `gateway_windows.py:1163-1410` | ~0.8k |
| 28 | Retired-feature shims and migrations | `xai_retirement` 184 (date 2026-05-15), `stale_modules` 45, `plugin_compat` 22, `psutil_android`/`npm_engine`/`build_info` 44, MCP `install/catalog/picker` stubs, dashboard `--tui`/`--insecure` | ~0.5k |

**Dead code.** By `rg` there is almost none.
- Update: 4 defs, 13 lines (sub-survey).
- Gateway: 2 functions are called only from tests (`gateway_chat.launch_from_kwargs`, `boot_bootstrap.needs_bootstrap`; sub-survey).
- Long tail: 0 files without an importer.
- `plugin_compat.py`: tests only.
- Web: `/api/health/idle` and `/api/health/retirement` have no frontend caller.

The mass is structural: splits, parallel implementations, compat layers and test seams.

## 6. Conflicts
- **Lock and journal schemes for "who owns the install now":**
  - The update marker at root (pid + ct) vs the kernel flock vs the pause-record mutex vs the host-obligation mutex vs the backup lock vs the desktop build lock.
  - `_cleanup_quarantined_exes` checks the update marker, but other startup sweeps do not (`main_install_repair.py:220`).
- **Version identity has five sources:**
  - `version_info` (stamp, then about 7 git spawns, `version_info.py:106-130`).
  - The hardcoded `hermes_cli/__init__.__release_date__`.
  - The pyproject version.
  - `install-stamp.json`, which a source update rewrites.
  - `banner.py:183-238`, which spawns its own git.
  - Install identity likewise has 5 keyings (`install_identity`, `release_channels.install_id`, `update_pause_record._install_key`, `update_owning_install`, `update_channel` sha16).
- **Kanban shared vs per-profile.** The board is root-shared (`kanban_db.py:402`); `projects.db` is per-profile (`projects_db.py:23-25`). `kanban_db_project_link.py` exists only to bridge the two.
  - Notifications must leave through the task's owning profile (`gateway/kanban_watchers_notifier.py`). The worker env is scrubbed per assignee (`kanban_worker_env.py`).
- **Two dispatcher hosts:** gateway-embedded (`kanban.dispatch_in_gateway`) vs `kanban daemon`/systemd unit. They are kept apart only by the board flock (`kanban_db_connect.py:164-182`, motivated by #35240 orphan gateways).
- **Two cron tickers:** the Desktop backend ticks every profile (`web_server.py:100-185`) and gates each tick on `_gateway_owns_cron`, re-probed every tick (fix history #52202, #100489, #107485, #126822; sub-survey). Kanban `schedule`/`scheduled_until` is a third scheduler; `hermes pause` must gate all three (docs:71).
- **Two session hosts:** `dashboard.sessions=gateway` relays `/api/ws` to the gateway, while `legacy` (the Nous Cloud default) runs turns in-process (`web_server_session_relay.py:44-60`).
- **One web app, four hosts.** A module singleton serves serve, dashboard, the gateway private listener and the Webapp listener. The surface is decided by mutable state, not construction (`web_server_surface.py:80-85`).
  - Import-time `GATEWAY_HEALTH_URL` and `WEB_DIST` hold the launch profile's values in a multi-profile server (`web_server.py:66, 659-681`).
  - Three profile-scope helpers: `_profile_scope` (a global RLock), `_config_profile_scope` and `native_profile_scope`.
- **Behaviour config passed as env, against the root rule (`.env` is for secrets):** `HERMES_DASHBOARD_PUBLIC_URL`, `_OAUTH_CLIENT_ID` and `_PORTAL_URL` override `dashboard.*`. There are also 22 `HERMES_KANBAN_*` vars, though most are the worker wire.
- **Two receipt systems:** update receipts and pm receipts, joined by `correlation_id`. pm pointers sit inside the update receipt dir (`update_receipt.py:47-53`).
- **Telemetry reaches across the tree:** 99 core files call `shared_metrics_*`, and `former_config_defaults.json` sits in `hermes_cli/data/` purely for the `config_off_default` metric (`shared_metrics_config_off_default.py:32`).
- **Gateway service identity differs by backend.** s6 slots are keyed by profile name (`gateway.py:1398`); systemd, launchd and Windows use `_profile_suffix`, which may be a hash (`:2131`). Two answers to "which home is this" (`_current_profile_name` `:2159`). Two dispatchers probe backends in different orders (`service_manager.py:57` s6 → windows → macos → systemd; `gateway.py:4650` systemd → macos → windows, s6 separate).
- **Gateway daemon boot is split across two owners.** `hermes_cli/gateway.py::run_gateway` arms the watchdog via `os.environ`, and handles the respawn storm and guards; `gateway/` does the rest. `container_boot.py:44` and `profiles.py:57,246` hard-code their own runtime-file lists.
- **Machine facts:** `local_runtime/hardware.py:155,188-215` shells out to `sysctl`/`nvidia-smi`, duplicating `hermes_platform/host/facts.py:259,366`.

## 7. Misaligned execution
- **Update marker location diverges.**
  - `update_stage._process_home()` uses `get_process_hermes_home()` and says it matches `update_lock.update_marker_path` (`update_stage.py:36-41`).
  - But `update_marker_path()` is "always the profile-tree ROOT home" (`update_lock.py:93-106`).
  - Under `-p`/sticky profiles the Desktop stage UI looks in a different place than the lock writes.
- **Legacy fleet marker still written.**
  - `update_cmd_fleet.py:56` says "Read-compat only — nothing writes it any more".
  - Yet `_write_fleet_restart_pending_marker` (`:67-73`) still writes it, with 3 production callers (sub-survey).
- **Update repairs its own migrations.** `update_cmd_config.py:109-141` restores cron jobs and model settings after a config migration damages them. It runs only on `hermes update`, not on the boot-maintenance path that runs the same migration (`post_update.step_migrate_config`).
- **Kanban single-writer guard fails open.**
  - `_dispatch_tick_lock` yields `True` (acquired) when the lock file cannot be opened (`kanban_db_connect.py:193-197`).
  - `_cross_process_init_lock` proceeds without the lock after its timeout (`:145-153`).
  - Both are deliberate liveness choices, but they mean invariant 4(a) is not guaranteed.
- **Kanban review → todo quirk.** The request lands in `ready`, because `reopen_review_task` ignores the target. This is documented and kept "for zero behavior change" (`kanban_workflow.py:132-133`).
- **Forward-compat columns are written but never read.** `workflow_template_id`, `current_step_key` and `task_runs.step_key` exist per the schema comment: "dispatcher doesn't consult them for routing yet" (`kanban_db.py:822-826, 913-915`).
- **Web is readable unauthenticated on loopback.**
  - `/openapi.json` (356 KB) and `/docs` answer without auth, because `auth_middleware` gates only `/api/` (`web_server.py:478-490`).
  - This includes the Webapp private-launch surface, whose contract is "the launch link is the only way in" (sub-survey, TestClient).
- **SSH runtime markers accumulate.** `.hermes-ssh-runtime-<nonce>` files are written into `site-packages` on every SSH spawn and never unlinked (`web_server.py:262-265`).
- **A global lock stands in for a fix.** `_profile_scope` serializes requests because route bodies do unlocked config read-modify-write (`web_server_profiles.py:214-217`).
- **Hardcoded home in user text.** `hermes hooks list` prints "configured in ~/.hermes/config.yaml" even with `HERMES_HOME` elsewhere (`hooks.py:37`; reproduced with a temp `HERMES_HOME`). `update_fleet_scope.py:147` assumes `Path.home()/".hermes"` for units without `HERMES_HOME` (HX001 class).
- **Import side effect.** `plugins.py:110` installs a stderr logging handler at import when `HERMES_PLUGINS_DEBUG` is set, against the stated "import has no side effect" rule.
- **`gateway status` imports the whole agent runtime for one warning.** `_print_duplicate_credential_warnings` (`gateway.py:1543`) → `gateway_migrate._profile_gateway_config` → `from gateway.run import …`. Profiled at 2.16 s of a 2.62 s run, hidden by `suppress(Exception)` (sub-survey). My end-to-end measurement: 1.14 s vs about 0.4 s for other read verbs.
- **`gateway restart` exits 0 without restarting** when the unit is systemd and linger is off: it prints a warning and `return`s (`gateway.py:5339-5350`), right under a comment saying a silent exit-0 was fixed.
- **Import side effects in `gateway.py`.** Importing it appends `/bin:/usr/bin:/usr/sbin:/sbin` to `os.environ["PATH"]` for all 48 importers (`gateway.py:24-30`). The predicate `systemd_unit_is_current()` rewrites `HERMES_HOME` (`:3163-3171`).
- **Spawn storms.** `supports_systemd_services()` is uncached (32 call sites) and spawns `systemctl is-system-running` on WSL and in containers. `_get_ancestor_pids` spawns `ps` once per ancestor without psutil, which is declared only for py≥3.14 (`pyproject.toml:138`) (sub-survey).

## 8. Performance
- **Wall time**, best of 3 (`python -m hermes_cli.main <verb>`, empty temp home): `--version` 0.18 s, `kanban list` 0.37 s, `backup --help` 0.41 s, `cron list` 0.41 s, `hooks list` 0.42 s, `mcp list` 0.45 s, `plugins list` 0.49 s, `sessions list` 0.54 s, `gateway status` 1.14 s. A pure-read verb costs about 0.2–0.35 s above `--version`.
- **Cumulative import time** (`-X importtime`, best of 3): `hermes_cli.config` 69 ms (249 modules), `kanban_db` 87–103 ms (327), `update_cmd` 111 ms, `gateway` 119 ms, `mcp_config` 131 ms, `relay_shared_metrics` 138 ms, **`web_server` 1,062–1,255 ms (1,188 modules)**.
  - `web_server` spends 195 ms in self time (route registration at import). The sub-survey measured 2.3–4.6 s cold and found 849 `add_api_route` calls (each route is registered twice).
  - `webapp` router alone costs 142 ms (it pulls in `gateway.platforms`).
- **Import-time work:**
  - `kanban_db.py:135` builds `KNOWN_TOOLSET_NAMES` at import, pulling in `tools.toolsets`: 53 ms of `kanban_db`'s 87 ms, paid by every kanban verb and by the gateway.
  - `plugins.py:110` sets up the debug handler.
  - Parser builders import implementation modules: `subcommands/secrets.py:27` imports `secrets_cli` (and therefore `rich`) just to build argparse; `subcommands/egress.py` imports `proxy_cli`.
- **Plugin discovery:** `discover_plugins()` takes **425–433 ms warm** (1.6 s cold) for 59 bundled plugins on an empty home, measured directly. It runs on unknown verbs, `dashboard`/`serve`, and at agent init (`agent/agent_init.py:979`).
- **Every command:** the `_early_recovery` import (59–67 ms cumulative; sub-survey), a receipt read and `venv_sync.check_runtime`. On source installs, `version_info` spawns `git` (1 call with a stamp, about 7 without); it is reached from about 80 importers via `hermes_user_agent`. The banner adds 3–4 more `git` spawns.
- **Per request (web):**
  - An authenticated `GET /api/health` takes 11.2 ms vs 0.9 ms on bare FastAPI. Hermes code accounts for under 1 ms; the gap is 6 `BaseHTTPMiddleware` layers, by reasoning.
  - Public, polled `/api/status` takes about 25 ms on an empty home (gateway probe plus several `load_config` calls).
  - Route matching walks up to 442 routes before the SPA catch-all (sub-survey).
- **Kanban tick** (default 60 s, inside the gateway):
  - Per board it runs reclaim, crash and stale scans over `running` rows, `recompute_ready`, and a cross-board running count that opens every board (`count_running_tasks_other_boards`, `kanban_db_dispatch.py:1754`), so cost is O(boards²) connections per sweep.
  - It reads `/proc/meminfo` for caps and spawns one worker process per claim.
- **Update:** 184 static subprocess sites; drain waits up to 120 s (POSIX), Windows readiness 60 s (sub-survey).
- **Gateway:** `gateway status` (WSL, no unit) made 14 spawns (4× `systemctl is-system-running`, 2× `list-units`, 8× `ps`). With a unit installed it adds `status`, `is-active`, `show`, `loginctl` and `journalctl --deep`. Every start/restart/status regenerates the unit to compare it. The Windows process scan runs wmic (10 s timeout), then PowerShell CIM (15 s) (sub-survey).

## 9. Proposed shape

**Principles.**
- One process-wide `Home`/`ProfileScope` object is passed explicitly; nothing reads profile env at import.
- One `FileLock`, one `sqlite_open(path, migrations)` and one `ProcessId(pid, create_time)` serve everything.
- Facades are thin and siblings never import back.
- Tests target behavior through public functions, not monkeypatched module globals. This removes `_kb`, `_m()` and `web_deps.late()`.

**Core types (frozen dataclasses / Enums).**
- Kanban:
  - `Task`, `Run`, `TaskStatus`, `RunOutcome` and `BlockKind`.
  - `Transition(src, event, guard, dst, effects)`: **one table** drives every kanban status write. The CLI, the tools, the dashboard and the dispatcher call `apply(conn, task_id, event)`.
- Plugins:
  - `PluginManifest`, `PluginSource`, `Provenance`.
  - `PluginRegistry` holds registrations with their inverses.
  - `PluginContext` is a plain object, not mixins.
- Telemetry:
  - `Metric(name, dims: Enum-typed, scope)` in one registry.
  - The v4 JSON schema is generated from it.
  - `Consent(enabled, send, offer_version, windows)`.
- Update:
  - `InstallKind`, `Target(channel, ref, sha)` and `Txn(phase ∈ {locked, fetched, staged, switched, restarted, done, rolled_back})`.
  - The Txn is one journal that also becomes the receipt.
- Web:
  - `Surface`, `ServerContext` and `create_app(ctx)` replace the singleton.
  - `Principal`, an `Authenticator` built from a table of credential extractors, and one `TicketStore(scope, uses, ttl)`.
  - `Supervisor(exit_rules, busy)`.
- Gateway service: `ServiceId(home, root, name, scope)`, computed once. A `Backend` protocol (`render/installed/install/uninstall/start/stop/restart/main_pid/status_lines`) is picked from one table, probed once per process. `Liveness` comes from one `locate(home)` (control socket, then `gateway.pid`). `Verdict(state, reason_code, endpoint, detail)` keeps the ensure contract.

**Modules and target sizes.**

| module | job | lines |
|---|---|---:|
| `kanban/model.py` | dataclasses, statuses, transition table, workflow matrix | 600 |
| `kanban/store.py` | paths, `sqlite_open` + versioned migrations (adds `user_version`), CRUD | 1,200 |
| `kanban/dispatch.py` | tick: reclaim/promote/caps/spawn, liveness via `ProcessId` | 1,200 |
| `kanban/{context,notify,graph,transfer,diagnostics}.py` | worker prompt, subscriptions, decomposition persistence, export/import, distress | 1,500 |
| `kanban/llm.py` | specify/decompose/swarm | 600 |
| `kanban/cli.py` | verb table → `apply()` | 900 |
| `plugins/{manifest,discovery,registry,context,dispatch}.py` | load path; discovery cached by tree signature | 3,500 |
| `plugins/{install,scan,provenance,update,catalog,packs,defaults}.py` | install and update (one update module) | 3,500 |
| `plugins/host/` | opt-in isolation: wire, parent, child | 1,500 |
| `plugins/cli.py` | verbs | 1,200 |
| `telemetry/` | registry, store, sender, consent, process markers, relay subscriber | 3,000 |
| `update/` | lock, txn, git, generation, zip, channel, check, gateways(+windows), complete, receipt, cli (sub-survey design) | 3,500 |
| `compat/old_updater/` | generated from `old_updater_surface.json` | 400 |
| backup + import + keep-host / worktree / uninstall + cleanup | | 4,200 |
| migrations (`bundle_`, `left_core_`, migrate) | keep, they are weeks old | 4,000 |
| `web/` | app+ctx+middleware 600, auth 1,800, tickets 200, lifecycle 900, relay 600, routers ~12.5k (lazy per prefix) | 16,600 |
| cloud/portal/peer/proxy/anon/nous | | 6,000 |
| MCP / hooks / connectors / secrets / vault / security / approvals | | 4,500 |
| sessions / skills hub / cron CLI / debug / logs / send / misc long tail | | 15,000 |
| `service/` | identity 150, systemd 450, launchd 350, windows 700, s6 (absorbs container_boot) 350, locate 250, commands with a guard table 600, runtime client (ensure/attach/tickets byte-for-byte) 900, multiplex migrate 600 (until retired), backends report 400, setup/enroll 700 | 5,450 |
| install / launchers / source / version / venv_sync / gitlock plumbing | one `ProcessId`, one version source, one launcher writer | 6,000 |
| process / pty / platform plumbing, `local_runtime` (if it stays here) | on `hermes_platform` | 7,000 |
| moved out of the gateway cluster | client adapters → cli-core (about 2.5k); connections → one implementation; pty → web; `local_runtime` → providers on `hermes_platform` | (5–8k) |

**Target.** The rows sum to about 91k. With slack that gives 90–100k for this half, down from about 272k: roughly 63–67% less. The gateway client adapters and connection copies are moved to other owners, not counted here.
- The largest single wins are bloat rows 1, 2, 3+6+11 (update), 4 (if the SPA is retired), 5, 7 and 8.
- Without retiring the SPA, add 5–7k.

**Contracts that constrain the size:**
- Every verb and flag in §2.
- The old-updater name surface.
- The marker v2 format, exit codes, receipts and sentinels.
- Every Desktop-called route, WS subprotocol and close code.
- Cookie names.
- The kanban DB schema and env wire (old boards must open unchanged; a rewrite may add `user_version`, but must keep reading column-drifted legacy boards).
- `plugin.yaml` v1/v2 and `plugin.json`.
- `plugin_api.json` names.
- `VALID_HOOKS` names and payloads.
- The telemetry v4 package format and consent semantics.
