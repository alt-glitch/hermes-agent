# gateway-cron: survey of the old messaging gateway, adapters, relay/API/bots, and cron

**Tree.** `/home/dev/workspaces/_refs/hermes-baseline` @ 770108ef16. Paths in this note are relative to that tree.

**Sizes.** Counted with `wc -l`, non-test .py only.

| Area | Lines |
|---|---|
| `gateway/` | 155,042 (top level 124,822 in about 430 files; `platforms/` 21,823, of which `api_server*` is 10,041; `relay/` 6,433; `outbound/` 1,139) |
| `plugins/platforms/` | 61,349 (21 adapters) |
| `cron/` | 23,927 |
| `bots/` | 5,516 |
| root `session_keys.py` + `registration_lifecycle.py` + `process_identity.py` | 282 |
| **Total** | **about 246k** |

Comments+docstrings: 23% of gateway and cron (`_refs/tmp/gwcron/scripts/comments.py`). Tests: 626,806 lines under
`tests/**gateway**`, 61,471 under `tests/**cron**`. Commits (fix): gateway 9,468 (6,445), cron 1,492 (984), platforms 2,416 (1,716).

Sources: my reads plus six read-only survey agents (runner, message path, adapters, sessions, relay/API/bots, streaming), spot-checked. GUESS = unverified.

## 1. Purpose
- One long-lived process per host (`hermes gateway run`) connects the agent to 21 chat platforms. Each inbound message
  becomes an agent turn, and the streamed reply goes back to the same chat.
- The same process owns every local conversation. The TUI, Desktop, dashboard, ACP, and API server attach over a control
  socket and WebSocket RPC. A durable per-session FIFO (the "session authority") serialises turns from every producer.
- It runs the cron scheduler. Due jobs fire as fresh agent sessions or as scripts, and their output is delivered to chats,
  the inbox, or rooms. It also hosts the kanban dispatcher, background-process completion notices, and home-channel
  restart/update notices.
- Optional extras: an OpenAI-compatible HTTP API, a cloud relay ("Team Gateway"), Bot Mode agent-to-agent DMs, hosted
  Group Chats, and Bot Desktop.
- One process multiplexes every profile on the host (`gateway.multiplex_profiles`). Each profile keeps its own state,
  secrets, and cron store.

## 2. User-facing contracts (must stay 1-to-1)

### 2.1 CLI and chat commands
- `hermes gateway {run,ensure,attach,service-status,tickets,start,stop,restart,status,install,uninstall,list,setup,migrate-legacy,migrate,enroll}`
  (`hermes_cli/subcommands/gateway.py:70-306`).
  - `run`: `-v/-vv -q --replace --force --no-supervise --external-supervisor --accept-hooks`, hidden `--idle-exit --sessions-only`.
  - `restart`: `--system --all --force -y/--interrupt --detach`. `migrate`: 14 flags (`:264`).
  - `enroll --token --connector-url --gateway-id --wake-url` writes relay creds to `.env` (`hermes_cli/gateway_enroll.py:110-201`).
  - Second entry point: `python -m gateway.run --config/-c --verbose` (`gateway/run.py:4835-4918`).
- `hermes cron {list [--all], create|add <schedule> [prompt] --name --deliver …, edit, pause, resume, run, cancel, remove,
  status, runs, incidents, notepad, doctor, tick}` (`hermes_cli/subcommands/cron.py:45-256`). `tick` = headless and refuses agent
  jobs when no gateway owns the home (`cron/scheduler_gateway_gate.py`).
- `python -m cron.scheduler` runs one headless tick. `--external-worker-file F --ack-file A` is the restart-safe worker entry
  (`cron/scheduler.py:4232-4269`), an inter-version contract during restarts.
- Also `hermes peer dm|run|status|stop` (`hermes_cli/subcommands/peer.py:461`) and `hermes computer-use screen install|start|stop`.
- Chat slash commands: registry `hermes_cli/commands.py` (91 `CommandDef`s, 63 reach the gateway).
  - Mid-run `_PLAIN_COMMANDS` (`gateway/run_busy.py:1194`, 22); idle-only `_IDLE_COMMANDS` (`:1200`, 33); `_HM_CANONICAL_COMMANDS`
    (`run_inbound.py:1076`, 10).
  - Aliases reset→new, fork→branch, compact→compress, q→queue, s→steer, ctx→context, bp→blueprint, v→version.
  - Plain words accepted while an approval is pending: `approve yes ok okay confirm y` / `deny no reject cancel n` / 👍 👎
    (`run_busy.py:786-799`, locale `approval.inputs.*`).

### 2.2 Config keys
Read raw via `_load_gateway_config()` (`run.py:2701`, 61 call sites), plus typed `GatewayConfig` (`gateway/config.py:703-763`,
about 28 fields) and `load_config_readonly()`.
- `gateway.*`: `multiplex_profiles, profile_routes, api_port` (invalid → exit 78), `platform_connect_timeout,
  signal_interrupt_grace_timeout, message_timestamps, trust_recent_files_seconds, unmanaged_idle_exit_seconds,
  scale_to_zero.idle_timeout_minutes, restart_loop_guard.{max_restarts,window_seconds,max_gap_seconds}, systemd_watchdog_seconds`
  (default 0, `config.py:732`), `delivery_ledger, bot_loop_guard, write_sessions_json, strict, media_delivery_allow_dirs, relay_*`.
  Read sites include `run_shutdown.py:377-387`, `run_idle_exit.py:44`, `run_runtime_listener.py:61`, `run.py:1212,1945,1952`.
- `agent.*` (`run.py:1790-2005`, `run_config_loaders.py:161-655`): `gateway_timeout` (1800 s), `gateway_timeout_warning,
  gateway_turn_lease_timeout` (5 s), `gateway_notify_interval, session_stall_timeout` (300 s), `restart_drain_timeout,
  restart_after_turn_timeout, cron_drain_timeout, max_turns, prefill_messages_file, service_tier, environment_probe,
  reconnect_attention_after`.
- `display.*` (`run_config_loaders.py:467-483`, `run_busy.py:987,1013`): `busy_input_mode` (interrupt|queue|steer),
  `busy_text_mode, busy_text_debounce_seconds, busy_text_hard_cap_seconds, busy_ack_enabled, busy_ack_detail,
  busy_steer_ack_enabled` (also `display.platforms.<p>.*`), `background_process_notifications`.
- `streaming.*` (0.8 s edit interval, 24-char threshold, `config.py:590-592`), `human_delay.*, max_concurrent_sessions,
  compression.idle_compact_after_seconds, network.force_ipv4, approvals.approvers` (default `["*"]`), `unauthorized_dm_behavior`
  (pair|decline|ignore), `allow_admin_from, group_allow_admin_from, user_allowed_commands, api_server.max_concurrent_runs` (10).
- Per platform `PlatformConfig` (`gateway/config.py:512`): `enabled, token, api_key, home_channel, reply_to_mode,
  gateway_restart_notification, typing_indicator, typing_status_text, channel_overrides, extra{}`. A platform activates on a
  `<name>:` / `platforms.<name>` / `gateway.<name>` / `gateway.platforms.<name>` block, a `<PREFIX>_*` env var, or an auth.json
  pool entry (`gateway/platform_activation.py`).
- `cron.*` (`hermes_cli/config_defaults.py:1742-1767`): `catch_up_missed, allow_agent_scheduling, preflight, model,
  model_provider, provider, chronos.{portal_url,callback_url,expected_audience,nas_jwks_url}, wrap_response, delivery.notify,
  mirror_delivery, max_parallel_jobs` (per profile), `output_retention` (50), `script_timeout_seconds` (3600),
  `session_db_timeout_seconds, media_send_timeout_seconds, require_restart_safe_scope, failure_repeat_alert_hours` (6),
  `completed_retention_days, cleanup_timeout_seconds, retry_unreachable, standalone_send_timeout_seconds`.
- `kanban.{dispatch_in_gateway,max_in_progress,failure_limit}`.

### 2.3 Environment variables
- Platform secrets, read per profile via `_get_scoped_secret`. Lower-bound counts per adapter (full lists: each
  `plugins/platforms/<p>/plugin.yaml` plus rg): discord 35, matrix 31, telegram 26, slack 23, photon 23, whatsapp 22, a2a 20,
  whatsapp_cloud 19, teams 17, email 16, line 16, buzz 15, gchat 14, mattermost 12, bluebubbles 11, irc 10, sms 10, signal 9,
  ntfy 8, simplex 6, raft 2. Generic: `<P>_ALLOWED_USERS, <P>_ALLOW_ALL_USERS, <P>_GROUP_ALLOWED_USERS/_CHATS, <P>_ALLOW_BOTS,
  <P>_HOME_CHANNEL, GATEWAY_ALLOWED_USERS, GATEWAY_ALLOW_ALL_USERS`.
- API server: `API_SERVER_KEY` (≥16 chars, not a placeholder, `api_server.py:3840-3893`), `API_SERVER_HOST, _PORT,
  _CORS_ORIGINS, _MODEL_NAME`. (`API_SERVER_HEARTBEAT_SECONDS` is a 30 s constant at `:191`, not an env var.)
- Relay (15): `GATEWAY_RELAY_{URL,ID,SECRET,DELIVERY_KEY,PLATFORMS,BOT_IDS,ROUTE_KEYS,WAKE_URL,SLEEP_URL,ALLOW_DIRECT_PLATFORMS,IDP_*}`
  (`gateway/relay/__init__.py:104-706`); most mirror a `gateway.relay_*` key.
- Behaviour: `HERMES_GATEWAY_LOCK_DIR, HERMES_SCALE_TO_ZERO, FLY_*, GATEWAY_ON_ALL_ADAPTERS_DOWN, GATEWAY_MULTIPLEX_PROFILES,
  HERMES_GATEWAY_EXTERNAL_SUPERVISOR, HERMES_CRON_TIMEOUT` (600 s, 0 = unlimited), `HERMES_TELEGRAM_FOLLOWUP_GRACE_SECONDS,
  HERMES_ACCEPT_HOOKS, HERMES_DESKTOP`, systemd `NOTIFY_SOCKET, WATCHDOG_USEC, INVOCATION_ID`.
- Config→env bridge at import (`run.py:1790-2005`): `HERMES_AGENT_TIMEOUT, HERMES_TURN_LEASE_TIMEOUT, HERMES_SESSION_STALL_TIMEOUT,
  HERMES_RESTART_DRAIN_TIMEOUT, HERMES_CRON_DRAIN_TIMEOUT, HERMES_MAX_ITERATIONS, HERMES_GATEWAY_BUSY_*, HERMES_TIMEZONE`. Readers
  are env-first, so `.env` overrides config: observable, keep or declare the break.
- Set for children: agents get `_HERMES_GATEWAY=1, HERMES_GATEWAY_SESSION, HERMES_EXEC_ASK=1, HERMES_QUIET=1`; workers get
  `HERMES_CRON_SESSION, HERMES_KANBAN_BOARD/_TASK, _HERMES_CRON_EXTERNAL_WORKER=<execution id>`.

### 2.4 Files under HERMES_HOME (per profile unless marked)
- Process (all observed in `_refs/tmp/gwcron/home` after one boot + SIGTERM): `gateway.pid` (JSON, O_EXCL, `status.py:1035`),
  `gateway.lock` (flock + JSON, `runtime_ownership.py:186`), `gateway_state.json` (read by `gateway status` and `/api/status`;
  `gateway_state=running|stopped`, `active_agents`), `gateway-starts.log, .clean_shutdown, .restart_notify.json,
  .restart_pending.json, .restart_failure_counts, .gateway-takeover.json, .gateway-planned-stop.json, .drain_request.json,
  gateway/restart_loop.json, gateway_voice_mode.json, state/gateway.lifecycle.json, state/gateway.heartbeat, gateway.sock(.path),
  pending_messages/*.json, logs/{gateway,gateway-exit-diag,gateway-shutdown-diag,gateway_faulthandler,detached-restart,managed-worker}.log`.
- Per OS user: token locks `<lockdir>/<scope>-<sha256(identity)[:16]>.lock`, lockdir `$HERMES_GATEWAY_LOCK_DIR` else
  `$XDG_STATE_HOME/hermes/gateway-locks` (`status.py:320,457`); `host-gateway.{lock,json}` (`host_rendezvous.py:218-223`).
- Routing/chat: `sessions/sessions.json` (legacy mirror), `channel_directory.json, channel_aliases.json, .chat_mutes.json`,
  `pairing/{platform}-{pending,approved}.json, _rate_limits.json, _declined.json` (code TTL 1 h, ≤3 pending, 1 h lockout after
  5 failures, `pairing.py:32-37`), `gateway/dead_targets.json`, `hooks/<name>/{HOOK.yaml,handler.py}` (events `gateway:startup`,
  `session:start|end|reset`, `agent:start|step|end`, `command:*`).
- Adapter state: `<platform>_threads.json, discord_command_sync_state.json, discord_message_recovery.db,
  telegram_flood_cooldown_<bot>.json, telegram_update_receipts_<bot>.json`, matrix `sync_token.json`, buzz `channel-cursors.json`,
  `a2a_conversations/*.jsonl, google_chat_*`, media caches `image_cache/ audio_cache/ cache/`.
- API/bots: `response_store.db` (0600; tables `responses, conversations, response_keys, response_admissions,
  response_output_order`, `api_server_response_store.py:67-84`), `runs_idempotency.db` (`run_idempotency`, 24 h,
  `api_server_run_idempotency.py:88-110`), `runtime/bot_live_delivery/<id>.json` (`bots/live_delivery.py:27`),
  `<root>/bot_relay/{roster.json,outbox,claimed,replies,locks}` (`bots/relay.py:34-63`), `bot-desktop/`.
- Cron: `cron/jobs.json` is a list of dicts; fields per `cron/job_definition.py` `JOB_DEFINITION_FIELDS`: `id, name, prompt,
  schedule{kind: once|interval|cron,…}, next_run_at, enabled, state (scheduled|paused|completed|error), paused_at,
  repeat{times,completed}, deliver, failure_deliver, skills, script, no_agent, monitor_*, context_from, continuity, workdir,
  timezone, grace_minutes, catch_up, wrap_response, attach_to_session, fire_claim{at,by}, run_claim, pending_slot, last_*,
  manual_run_*`. Also locks `cron/.jobs.lock, .tick.lock, .fire-<uuid5>.lock`; markers `cron/ticker_heartbeat,
  ticker_last_success, dispatch_held.json`; `cron/output/<job_id>/*.md`, `cron/external-workers/<exec>.{json,ready,stderr}`,
  `cron/bot_chat_pending/` (live parking path); kanban `kanban.db, kanban/.dispatcher.lock`.

### 2.5 SQLite tables
- `cron/executions.db`: `executions(id, job_id, source, process_id, pid, process_started_at, status
  ∈ claimed|running|completed|failed|unknown|cancelled|missed, handoff_pending, handoff_started_at, claimed_at, started_at,
  finished_at, error, delivery_outcome, scheduled_instant, progress_at)` (`cron/executions.py:69-113`); a partial index on
  `(job_id, scheduled_instant) WHERE completed` is the occurrence identity. Same file: `cron_incidents` (`incidents.py:72-95`).
- `cron/deliveries.db`: `deliveries(execution_id PK, job_json, content, for_failure, status, owner_*, …)`,
  `delivery_tombstones` (`delivery_queue.py:110-126`). `cron/notepad.db`: `cron_notepad` (16 KB/value cap, `notepad.py:33-50`).
- Each profile's `state.db` (via `persistence/`): `session_admissions` (the FIFO), `runtime_epoch, worker_executions,
  worker_receipts, sessions` (+`session_key, origin_json, runtime_generation, runtime_revision, transport_profile`), `messages,
  session_turn_leases, compression_locks, delivery_obligations` (`persistence/sqlite/gateway/_delivery_ledger.py:33`),
  hosted-room tables (`hosted_room_driver_leases/_tasks`, …), about 17 `state_meta` key families (`gateway.admission.result.v1.*`,
  `gateway.local_policy.v1:*`, `persistence/sqlite/authority/_schema_ddl.py:166-545`).
- Launch home's `state.db`: `gateway_routing` (all profiles' routes, rewritten whole), `gateway_hygiene_state, conversation_generations`.

### 2.6 Wire protocols
- Session key (persisted): `agent:<ns>:<platform>:<chat_type>[:scope][:chat_id][:user|thread]`; `<ns>` = `main` for the
  default profile, `main~` for a profile literally named `main`, else the profile name (`gateway/session.py:704,752-798`).
  Local sessions: `agent:<ns>:local:dm:<session_id>`.
- Control socket `gateway.sock`: one JSON-line request per connection; verbs `identify, session-ticket, pause-for-update,
  cron-fire, apply-claim, hosted-*, webapp-*` (`control_socket.py:256,447`, `run_bootstrap.py:356,447`). Descriptor
  `state='ready'` is the machine ready signal (`run_runtime.py:709`).
- WebSocket JSON-RPC `hermes-gateway-v1` (`session_contract.py:9`) for TUI/Desktop/dashboard/ACP; table
  `AuthorityConnection.handlers()` (`session_controls.py:279-357`); contract registry `tui_gateway/contracts/registry.py:61-68`:
  40 canonical methods (client.hello, prompt.*, session.*, worker.*, cron.*, groups.*, inbox.*, bot_relay.*, display.*), shared
  methods (session.create/resume/list, prompt.submit, slash.exec, config.get/set, approval/clarify.respond), 76 events
  (message.start/delta/complete, tool.*, session.info, sessions.changed, …), 19 server requests (approval, clarify, sudo, secret,
  vault.*). Error codes 4001, 5001, -32601; clients fall back to the legacy path on -32601.
- HTTP API (aiohttp, `_http_route_table` near `api_server.py:3920`; every route mirrored under `/p/{profile}/`, which needs that
  profile's key, fail-closed): `/health` (no auth), `/health/detailed, /v1/health, /v1/models, /api/model/options,
  /v1/capabilities, /v1/skills, /v1/toolsets`; `/api/sessions` (GET/POST), `/api/sessions/{id}` (GET/PATCH/DELETE)
  `+/messages[/{mid}], /fork, /chat, /chat/stream, /model`; `POST /v1/chat/completions`, `POST /v1/responses`,
  `GET|DELETE /v1/responses/{id}`; `/api/platforms/{p}/events`; `/api/jobs[/{id}[/pause|resume|run]]`; `POST /api/cron/fire`
  (NAS JWT); `/v1/runs[/{id}[/events|approval|clarify|steer|resolve-unknown|stop]]` (`api_server_runs.py:325`);
  `/v1/room-members/{invitations,capabilities,grants/refresh,grants/revoke,runs/close}` (`api_server_room_grants.py:88`).
- SSE (keepalive `: keepalive` every 10 s): chat/completions = `chat.completion.chunk` data plus named `hermes.tool.progress`,
  `hermes.status`, `approval.request`; the final chunk carries `finish_reason` + `usage`, then `data: [DONE]`
  (`api_server_openai_routes.py:1157-1252`). responses = `response.created`, `response.output_item.*`,
  `response.output_text.*`, `response.reasoning_summary_*`, terminal `response.completed|incomplete|failed`, no `[DONE]`.
  `/v1/runs/{id}/events` = `id: <seq>` frames, `message.delta|interim, tool.*, approval.*, run.steered|queued`, terminal
  `run.completed|failed|cancelled|interrupted`, resume via `Last-Event-ID` (`runs:1294-1384`). Session `chat/stream` ends `done`
  (`api_server.py:3050-3178`).
- Headers: `X-Hermes-Session-Id` (req and resp), `X-Hermes-Session-Key, Idempotency-Key, Idempotency-Replayed,
  X-Hermes-Completed/-Partial/-Error`; `Authorization: Bearer <API_SERVER_KEY>` or `HermesRoom <grant>`; 429 + `Retry-After: 1`
  over `max_concurrent_runs`.
- Webhook listeners (default ports): generic 8644 `/webhooks/{route}`, BlueBubbles 8645, msgraph 8646, LINE 8646
  `/line/webhook`, Twilio 8080 `/webhooks/twilio`, WhatsApp Cloud 8090, Teams 3978 `/api/messages`, A2A 9900
  `/.well-known/agent(-card).json`, Telegram webhook 8443, photon sidecar 8789.
- Relay WS (NDJSON): sends `hello, interrupt, going_idle, inbound_ack, outbound`; receives `descriptor, inbound,
  going_idle_ack, outbound_result, interrupt_inbound, passthrough_forward` (`gateway/relay/ws_transport.py:514-771,1128`).
  Upgrade auth `Bearer base64url(gwid:exp:hmac)`, 300 s (`relay/auth.py:16-40`); close 4401 = revoked (one re-dial, then latch);
  backoff 1→30 s.
- Platform-side command registration: Telegram `set_my_commands` per scope, fingerprinted (`telegram/adapter.py:2523`); Discord
  app-command sync (`discord/adapter_command_sync.py`); Slack regex matcher + `hermes slack manifest`.

### 2.7 Tools, plugin API, exit codes, strings
- `cronjob_manage` (toolset `cronjob`, `tools/cronjob_tools.py:1173-1328`): `action ∈ create|list|update|pause|resume|remove|
  run|cancel`, job_id, prompt, schedule, name, repeat, deliver, failure_deliver, skills, catch_up, wrap_response
  (on|off|inherit), script, monitor, no_agent, context_from, continuity, enabled_toolsets, workdir, timezone,
  attach_to_session, pinned, paused, paused_reason. `check_fn` passes on `HERMES_INTERACTIVE | HERMES_GATEWAY_SESSION |
  HERMES_EXEC_ASK | HERMES_CRON_SESSION`. Part of the prompt-surface snapshot. Also `message_agent`
  (`tools/message_agent_tool.py`, injected only into a Bot Chat, `agent/turn_context.py:1360`) and the kanban tools.
- Plugin API (`hermes_cli/data/plugin_api.json`) publishes whole modules: `gateway.platforms.base, helpers, _shared, event,
  gateway.platform_registry, gateway.config, gateway.status, cron.plugin_api`. Platform plugins subclass `BasePlatformAdapter`
  and call `ctx.register_platform(...)` (`hermes_cli/plugins_context.py:676`) → `PlatformEntry`, about 45 fields
  (`gateway/platform_registry.py:47-198`). `plugin.yaml`: `name, label, kind: platform, version, description, author,
  requires_env[], optional_env[]`.
- Exit codes:
  - 0 clean (`run.py:4903`);
  - 1 failure or unplanned signal (observed: SIGTERM → 1 so the supervisor revives it, `run_shutdown.py:55-61`);
  - 2 corrupt config.yaml (`run.py:4832`);
  - 75 restart me (`gateway/restart.py:18`, copy at `hermes_startup_watchdog.py:48`);
  - 78 fatal config, parks the supervisor (`hermes_constants.py:1014`, `run_startup.py:1393`; also the kanban
    terminal-provider exit);
  - 128+signum (`host_rendezvous.py:745`).
- Strings:
  - Banner `☤ Hermes Gateway Starting...` (`hermes_cli/gateway.py:4444-4449`). Ready line `Press Ctrl+C to stop`
    (`run_startup.py:1755`). `Gateway running with %s platform(s)` (`:1540`) only when at least one platform connects.
  - `READY=1 STATUS=Hermes Gateway running` only when `systemd_watchdog_seconds > 0` (`run_shutdown.py:1612-1621`).
  - Busy acks `gateway.busy.*` ("⚡ Interrupting current task…", "⏳ Queued for the next turn", "⏩ Steered into current run",
    "↪ Redirected current run"), at most one per 30 s per session (`run_busy.py:1174`). `gateway.stop.*` (`locales/en.yaml`).
    Ledger markers (`delivery_ledger.py:38-50`).
  - Cron wrapper `Cronjob Response: <name>\n(job_id: <id>)\n-------------\n\n<content>\n\nTo stop or manage this job, send me
    a new message (e.g. "stop reminder <name>").` (`cron/scheduler_delivery.py:1869`). Failure copy in
    `cron/scheduler_failure_copy.py`.

## 3. Module map

**Dependency direction.**
- CLI → `gateway.run` (facade and test-patch hub) → the `run_*` mixins → `session*`, `platforms/base`, `cron`, `agent`,
  `persistence`.
- Adapters depend only on `gateway.platforms.{base,helpers,_shared}` and the registry. They load through
  `hermes_cli/plugins_loader.py`.
- `cron` imports `gateway.*` for delivery, and the gateway imports `cron` for ticking: a cycle.

| Module (lines) | Owns |
|---|---|
| **ENTRY** `hermes_cli/gateway.py:4399 run_gateway` → `gateway/run.py:4815 start_gateway` | preflight, banner, `asyncio.run` |
| `run.py` (4,966) | `GatewayRunner(` at `:3157` with **19 mixin bases**: 41 classes and 1,224 methods across its base tree; import-time config→env bridge |
| `run_bootstrap.py` (1,157), `run_startup.py` (1,973), `run_runtime*.py` (1.7k), `runtime_*.py` (1.4k) | **HOT STARTUP**: lock/pid claim, plugin recovery, control socket, listener, MCP discovery, `runner.start` |
| `run_adapters*.py` (2.7k), `run_platform_reconcile.py`, `run_profile_*.py` (2.4k) | adapter connect, reconnect (30→300 s), per-profile adapters, 30 s reconcile |
| `run_inbound*.py` (4.5k), `run_busy.py` (1,883), `authz_mixin.py`, `pairing.py` | admission, authz, busy routing, slash dispatch |
| `run_turn*.py` (about 10k), `run_agent_cache.py`, `turn_*.py` | setup, agent LRU, executor, follow-up drain, persistence, delivery |
| `stream_consumer*.py` (3.2k) | edit-in-place streaming |
| `run_notifications*.py` (2.6k), `run_watchers*.py`, `run_goals.py` | process watchers, notices, goals |
| `run_shutdown*.py`, `restart*.py`, `shutdown_*.py`, `systemd_*.py`, `drain_control.py`, `run_idle_*.py` (about 7k) | stop, drain, restart, watchdogs |
| `status*.py` (2.8k), `runtime_ownership.py`, `host_*.py` | pid, home lock, token locks, host role |
| `slash_commands*.py` (5.9k) | chat command handlers |
| `session.py` + `session_persistence.py` + 13 more (6.4k) | messaging SessionStore and routing index |
| `session_authority.py` + about 29 more (8.4k) | durable FIFO, live sessions, WS RPC table |
| about 110 other `session_*.py` (24k) | local routes, sidecar-parity verbs, recovery, workers, API, Bot Chat, hosted |
| `control_socket.py`, `control_dispatch.py`, `webapp_listener.py` | local transport |
| `delivery*.py`, `outbound/`, `mirror.py`, `channel_directory.py`, `dead_targets.py` | outbound, send_message |
| `platforms/base.py` (4,626), `helpers.py` (1,429), `_shared.py` (775) | adapter base: media cache, retry, typing, batching, busy guard, ledger |
| `platforms/api_server*.py` (10,041 in 20 files) | HTTP API; `runs`, `room_*`, `authority_runs` are free functions taking `self`; `OpenAICompatRoutesMixin` |
| `relay/` (6,433), `hosted_room*.py` (4.9k), `bots/` (5.5k incl. `desktop/` 2.2k), `kanban_watchers*.py` (1.8k) | features in §1 |
| `plugins/platforms/*` (61k): slack 7,078, discord 7,054, telegram 6,671 (main files only), matrix 3,142, ... | 21 adapters |
| `cron/scheduler.py` (4,269) + 26 `scheduler_*.py` (7.6k) | tick, run_job, external worker, delivery |
| `cron/jobs.py` (3,456) + `jobs_*.py` | jobs.json store, schedule parse, due scan, claims |
| `cron/{executions,delivery_queue,incidents,notepad,occurrences,missed_runs,extra_fire,quota_hold,unreachable_retry,dispatch_hold}.py` | ledger and per-policy modules |
| `cron/lifecycle_guard.py` (1,651), `blueprint_catalog.py` (808), `suggestions*.py`, `scheduler_provider.py` (784, Chronos) | guard and product features |

**GatewayRunner is one class**, split across files three ways:
- 33 `run_*.py` files are pure mixin slices.
- 313 free functions in 82 files take `runner` as their first argument.
- 464 function-local `from gateway.run import ...` statements in 115 files keep the 745 test `patch("gateway.run.X")` calls
  working (`run_config_loaders.py` docstring).

It has about 101 attributes at construction (`run.py:3242-3280`, `run_runtime_init.py:9-219`) and 175 `self.X =` names in
all. History: 66366d3dab "split GatewayRunner into 13 run_* mixins + TurnRunner (run.py 31332 -> 6957)", a file split, not
a redesign.

## 4. State and lifecycles

**4.1 Process.** PREFLIGHT → CLAIMED (flock+pid) → BOOTING → RUNNING (descriptor ready) → [DRAINING] → STOPPING → EXITED(code).
Events: SIGINT/SIGTERM (classified takeover | planned | unexpected), SIGUSR1 (restart), `/restart`, `pause-for-update`,
`.drain_request.json`, idle-exit (600 s), scale-to-zero, dependency-generation/downgrade polls (30 s), five watchdogs. Every exit
goes through `os._exit` in `_exit_after_graceful_shutdown` (`run.py:4920`). Measured: teardown 0.26 s, then "Exiting with code 1
(signal-initiated shutdown without restart request)", persisting `gateway_state=running` so `container_boot` restarts it (#42675).

**4.2 Per-session busy machine (in process).** IDLE → SETUP (`turn.agent=_AGENT_PENDING_SENTINEL`, registry lease,
generation+1) → RUNNING ↔ BLOCKED_ON_PROMPT → DRAINING_FOLLOWUPS → IDLE, with GATEWAY_DRAINING overlaid.
- New text while running follows `busy_input_mode`: interrupt (`agent.redirect` for text, else `agent.interrupt`), queue (FIFO),
  steer (`agent.steer`, falling back to queue). Interrupt is demoted to queue during subagents/compression (`run_inbound.py:893-901`).
- `/stop /new /reset` swap in a command guard; the adapter cancels only after the runner accepts (`run_busy.py:1308`, 5 s bound
  `base.py:3793`). Follow-up depth ≤3 (`run.py:3532`). Timeouts: inactivity 1800 s, setup stall 300 s, turn lease 5 s (fail closed).
- "Busy" is stored 8 times: adapter `_active_sessions` + `_session_tasks` (`base.py:1847,1854`), `turn.agent`, the file lease
  (`hermes_cli/active_sessions.py:633`), `turn.lease_tokens`, the durable marker (`run_inbound.py:1849`), authority
  `execution_state`, and `gateway_state.json` `active_agents`.
- "Queued" is stored 7 times: adapter `_pending_messages`, `conversation.queued_events`, `TextDebounceState.queued`,
  `_shared_bursts`, the durable FIFO, the startup-restore queue, and runner `_pending_messages` (same name, different content,
  `run.py:3198`).
- Both guards (adapter, then runner) must bypass control commands; only convention enforces it.

**4.3 Session authority** (`session_admissions`, `_admission_store.py`; traced by the C agent, DDL verified).
- `admit` → QUEUED if the epoch matches, it is not a duplicate, and queued < 32 (`:69-119`). Same digest returns the old row;
  a different digest is `admission_conflict`. Identity `UNIQUE(principal_id, target_session_id, request_id)`; for messaging the
  principal is `messaging:[profile,platform,chat,thread,user]` and the request id the platform message id (+`:edit:<rev>`,
  `session_authority.py:828`).
- QUEUED → STARTED(epoch, gen=rt_gen+1) only when no started/unknown row and no live worker (`:165-201`); any UNKNOWN pauses
  the FIFO. STARTED → QUEUED (`return_claim`). STARTED → TERMINAL{completed,interrupted,rejected,failed} under the same
  epoch/gen; a failed write → UNKNOWN. QUEUED → cancelled; QUEUED → steering → steered|interrupted. Boot: STARTED(old epoch) →
  UNKNOWN; UNKNOWN leaves only via `resolve_unknown` / `settle_unattended_unknown`.
- No time lease: fencing plus asyncio locks (`session_authority.py:72-77`). Implicit invariant: execution re-enters the full
  runner `_handle_message` (`session_ingress.py:378`), so the FIFO relies on §4.2 neither refusing nor double-running a claimed turn.
- Bot Mode receipts (JSON files) derive status from the admission row: queued→queued, started→claimed, unknown→ambiguous,
  terminal→settled|cancelled|failed (`session_bot.py:428-445`). Hosted-room driver: a generation-fenced 30 s TTL lease; tasks
  queued → running (one per room, FIFO head) → settled|failed|indeterminate|cancelled
  (`persistence/sqlite/gateway/hosted_room_driver.py:72-118,452-797`).

**4.4 Cron.**
- Tick (`cron/scheduler_tick.py:34-212`): one supervised daemon thread (`scheduler_thread.py`) every 60 s (`jobs.py:100`) walks
  `profiles_to_serve()` sequentially under `_profile_cron_scope(home)`. Per home: (1) `run_elsewhere` check, `retirement.work()`
  admission, stale-code yield gate (`CronTickYielded`); (2) `.tick.lock`, or mark the store degraded if unwritable; (3) estop and
  drain hold (`can_dispatch`); (4) `reconcile_pending`, legacy Bot Chat drain, dead-owner reap, worktree GC every 6 h;
  (5) `get_due_jobs()` parses all of jobs.json; (6) stale in-flight sweep, headless refusal; (7) **advance recurring
  `next_run_at` before running** (at most once) and stamp `pending_slot`; (8) submit to the per-home pool via
  `try_register_running_job`; (9) MCP orphan sweep.
- Run (`run_one_job`, `scheduler.py:2650`): `create_execution` (status `claimed`) → `_launch_external_cron_worker` (`:3448`;
  under a managed systemd gateway, a `systemd-run` scoped worker with handoff via `external-workers/<exec>.json` + `.ready`,
  else in process) → `_run_one_job_body` (`:3118`): preflight, prompt, script/monitor gate, agent with inactivity watchdog,
  save/compose/deliver, `mark_job_run`, `finish_execution`. A heartbeat thread keeps `fire_claim` fresh (`:2566`).
- Deliver (`scheduler_delivery.py:1817`): targets origin | home | `platform:chat[:thread]` | `local` | `bot-chat[:profile]` | room |
  inbox; live adapter first, then the standalone sender (`gateway/outbound/senders.py`). An external worker instead enqueues to
  `deliveries.db` and waits; the gateway drains it (woken by `run_delivery_queue_watch.py`); a claimed delivery whose gateway
  dies becomes `unknown` and is never retried.
- State: job state is derived from 3 fields (`enabled`, `state`, `paused_at`) with self-heal (`jobs.py:532-576`). Execution:
  claimed → running → completed|failed|unknown|cancelled|missed; terminal is immutable; `unknown` only once the owner is proved
  dead by pid + start time (`executions.py:1-6,168-194`).
- Six overlapping claim mechanisms for one occurrence: `.tick.lock`; jobs.json `fire_claim{at,by}` with TTL (`jobs.py:2729`);
  `run_claim`/`claim_dispatch` for finite one-shots (`:2573`); `pending_slot` + `scheduled_instant` (`occurrences.py`); the
  executions row; in-process `_running_job_ids` keyed `(home, job_id)` (`scheduler.py:570-830`). Plus the `.fire-<id>.lock` fence
  and `.jobs.lock`. Each answers a double-fire or lost-fire incident (#38758, #107485, #101940, #115692).

**4.5 Implicit invariants (no single enforcement point).** Every `next_run_at` write passes the timezone pin (4 sites); a cron
claim is released under its registering home (`release_running_job(home=)`); code outside a turn binds profile scope
(`_profile_runtime_scope` 124 sites/61 files, `owner_scope` 58); streaming: interim sends set `metadata["_interim_send"]`, draft
frames stay prefix-stable, finals reconcile by edit, the seal check sits at 2 egress doors, and the final is not re-sent when
`delivered_final_matches` (`stream_consumer.py:350`).

## 5. Bloat map (ranked by estimated deletable lines)

| # | Item | Evidence | Est. lines |
|---|---|---|---|
| 1 | Comment and docstring archaeology | 23% of gateway and cron is comments; `#NNNN` refs: gateway 1,461, cron 360, platforms 544; relay files 30–51% comments; e83816a4d1 "mechanical sweep" left "# See #60671." three times in a row (`run_turn.py:1145-1147`) and attached comments to the wrong code (`api_server.py:3676`) | 15–20k |
| 2 | Session RPC verbs duplicated with `tui_gateway/methods_*`, still reachable via `ws_legacy_fallback.py` on -32601 | family E, 33 files / 6.0k; `ws.py:438-448` | 4–5k |
| 3 | SessionStore routing index (`gateway_routing` + `sessions.json` + `_entries`, 32 write stripes, 4 locks) parallel to the `sessions` table, which already holds `session_key`/`origin_json` | `session.py:874-953`, `session_persistence.py`, `session_recovery.py` | 3–4k |
| 4 | Adapter duplication. Standalone senders 1,100 (16 `_standalone_send` = 807 + `telegram/standalone.py` 491). Setup wizards 400. Chunkers 300. Backoff/reconnect loops 180 (9 copies: gchat:713, photon:842, buzz:1106, simplex:284, signal:297, mattermost:492, matrix:1694, irc:251, telegram:1907). Retry loops 180. Reaction lifecycle 170 (6 copies). Dependency probes 180. Document injection 190. Auth pre-filters 100. Typing 80. Flag parsers 60 | B agent | about 3k |
| 5 | Cron. 26 `scheduler_*` files late-bind `cron.scheduler as _sched` (import cycle, `scheduler.py:4219`); 6 claim mechanisms; dict jobs (631 `job.get(`/`job[` sites, 38 schedule-kind lookups); 3-field state with self-heal; 6 `scheduler_delivery_*` lanes | §4.4 | 6–8k of 24k |
| 6 | Session recovery: 11 recovery paths; migrations (`session_local_migration.py` 410, per-boot backfills `session_authority.py:1824-1864`, `sessions.json` import); duplicate in-flight record (`active_turn_token`/`resume_pending` beside ledger `unknown`) | C agent | about 2.7k |
| 7 | Runner lifecycle. 4 idle predicates, 4 self-exit paths, 3 restart-loop breakers, 4 unclean-exit signals, 5 watchdogs. 3 planned-stop channels plus a polled `.drain_request.json` whose docstring says "No control channel exists", though `gateway.sock` has existed since 60b6269142. Env bridge, 2 entry points, 42 one-line forwarders | A1 agent | about 2.3k |
| 8 | Busy/queue paths. 4 busy routers (`base.py:3899`, `run_busy.py:1076`, `run_inbound.py:814,839`). 2 follow-up drains (`run_turn.py:1453` vs `base.py:4398`). 2 final-delivery lanes, 2 TTS paths, 2 debouncers. Vestigial 200 ms interrupt monitor (`run_turn.py:1129-1208`) | A2 agent | 1.5–2k |
| 9 | API server. 5 SSE writers plus 4 keepalive loops. 3 approval bridges (`openai_routes:799`, `api_server.py:3180`, `runs:1039`). 2 near-identical turn bodies (`api_server.py:3641-3760` vs `runs:972-1036`). 3 idempotency mechanisms. 2 status mappers. 26 forwarders kept "because tests assert `__dict__` membership" (`api_server.py:3772`) | E agent | about 1.5k |
| 10 | `cron/lifecycle_guard.py`: a 1,651-line, 60-function regex arms race (78 commits) rejecting cron specs that restart the gateway. The root cause is auto-resume re-running a turn that killed its own process | file docstring, `git log` | about 1.4k |
| 11 | Test-shaped production code. 156 `getattr(self,…)` guards in the runner and 126 in adapters. 55 class-level defaults "so partial construction in tests doesn't blow up" (`run.py:3172`). `legacy_dict_property` views. `PYTEST_CURRENT_TEST` gate (`run_shutdown.py:2104`). The `gateway.run` patch hub | A1, A2 | about 1.2k |
| 12 | Streaming leftovers. Streaming TTS (330; no adapter supports it). WeCom/native stream transport with no implementer (330). Test-only `stream_events.py` + `render_message_event`/`format_tool_event` (115). Think scrubber duplicating `agent/stream_delivery.py:447` | A2, B | about 0.9k |
| 13 | Shim files: 20 × 34-line `tools/bot_*` generated by 2115d74421 | E agent | about 0.7k |
| 14 | Hosted-room SQLite code in `gateway/hosted_rooms.py` that nothing reaches, plus `hosted_rooms_legacy_import.py` (147); live copies are in `persistence/sqlite/gateway/` | E agent (rg-verified for the importer; walk estimate for the rest) | about 0.55k |
| 15 | Bots duplication: receipt-status sets defined 6 times, validators twice, hosted-room helpers in 3 places, `gateway/hosted_room_driver.py` (432) forwarding to `store.hosted_room_driver.*` | E agent | about 0.6k |
| 16 | Dead code (identifier appears exactly once in non-test code). Examples: `restart.map_fatal_config_exit_for_launchd` (13), `status.gateway_spawn_intent_subcommand` (32), `runtime_contract.next_start_action` (18). Also the dead credential `GATEWAY_RELAY_DELIVERY_KEY`: written by enroll, unread since d2c53ff558 | `_refs/tmp/gwcron/scripts/dead.py` → 224 lines | about 0.3k |

Truly dead code is small; the mass is parallel implementations and narrative comments. Live despite "legacy" names (do NOT
delete): `hosted_rooms_gateway_import.py` (standalone→gateway handoff, `session_hosted_service.py:330`) and
`cron/bot_chat_legacy.py` (live parking path, `scheduler_tick.py:93`). Getattr-by-name dispatch (`run_busy.py:1208`) hides
handler references from rg, so dead-handler proofs need a runtime trace.

## 6. Conflicts

- **Route → conversation, 4 sources:** `SessionStore._entries`/`gateway_routing`, `sessions.session_key`, `LiveSession.route`
  (`session_authority.py:62`), `rotated_owners` (`:233`). Physical id follows compression (`session.py:1231`) while the FIFO
  targets the lineage root (`session_authority.py:313`).
- **Per-session memory, 3 copies:** runner `SessionState` (by session_key; built to kill "~19 session_key-keyed dicts"),
  `LiveSession` (about 40 fields, by session_id), and about 25 session-keyed dicts on `SessionAuthority` (`:185-247`).
- **Turn exclusion, 4 schemes:** FIFO claim (`_admission_store.py:165`), `session_turn_leases` (`run_turn_prepare.py:699`),
  runner+adapter busy guards, asyncio `claim_gate`/`mutation_lock`; plus the `max_concurrent_sessions` file lease
  (`active_sessions.py:633`). Other leases: room driver (SQL, fenced, TTL), router calls (SQL TTL, no fence,
  `persistence/sqlite/gateway/hosted_rooms.py:817-830`), Bot Desktop (file epoch, no expiry, `bots/desktop/lease.py:13-35`).
- **Dedupe, 2 owners:** durable admission identity (`session_ingress.py:46-77`) vs 10+ adapter in-memory caches.
- **Session-key namespace, 3 parsers:** `session_keys.py:8` (needs ≥2 parts), `persistence/core/keys.py:21` (≥3), and the wrapper
  `SessionStore._profile_from_session_key` (`session_recovery.py:113`). Profiles appear as name (key), home path (`SessionRef`,
  `run_runtime.py:63`), `hermes_home_key`, and sessions_dir (routing scope).
- **Pid and lock:** `gateway.pid`, the `gateway.lock` record and `gateway_state.json` all carry the pid; `status_pid_records.py`
  calls the pid file "advisory", yet `run_bootstrap.py:290,1018` gate on it. Three lock layers: home flock, token locks, host role.
- **Config, read 4 ways:** `GatewayConfig`, raw dict (fail-open `{}`), `load_config_readonly`, env-first bridged values
  (`run_config_loaders.py:145`), while the bridge comment (`run.py:1916`) claims config "unconditionally wins".
- **Profile-scope leaks:** relay self-provision writes `GATEWAY_RELAY_ID/SECRET/DELIVERY_KEY` into process `os.environ`
  (`relay/__init__.py:706-708`) and reads env first (`:218`), giving one relay identity per process (the launch profile's) though
  `profile_env.py:47-50` says they "deliberately stay profile-scoped". Others: Telegram `TELEGRAM_WEBHOOK_HOST` read unscoped
  (`adapter.py:2879`), `busy_ack_enabled` from process env (`run_busy.py:1168`), agent-cache bounds from launch config (`run_agent_cache.py:993`).
- **Cron ↔ gateway:** "who ticks" is decided by the tick lock, `owns_cron_tick_for`, `_cron_profile_gate` (`run.py:1533`) and the
  stale-code yield gate; Chronos fires (`gateway/cron_fire.py`, `POST /api/cron/fire`) race the ticker via `fire_claim`. Two
  delivery queues: cron `deliveries.db` and gateway `delivery_obligations`. Pre-queues outside the FIFO: bot receipt files, the
  bot relay outbox, `cron/bot_chat_pending`, `hosted_room_driver_tasks`; standalone rooms run through tui_gateway, not
  `session_admissions` (`session_hosted_service.py:222-235`).
- **Names and limits:** three things called "relay" (`gateway/relay/` cloud WS, `bots/relay.py` files, `bot_relay.*` RPCs);
  message length in `PlatformEntry.max_message_length` (read only by `outbound/send.py:582`) vs class `MAX_MESSAGE_LENGTH`
  (bluebubbles registers 0, its class says 4000).
- **Sync vs async:** SessionStore threading locks inside per-call `to_thread` (`session.py:847`); the authority is asyncio with
  255 thread hops; cron is threads + file locks.

## 7. Misaligned execution

- **Adapters load with zero platforms configured.** Measured: 99 `plugins.platforms.*` modules (buzz, discord, matrix, signal,
  slack, telegram) are in `sys.modules` by t=5 s, imported by `hermes_cli/plugins_loader.py:719 _import_and_register` on loader
  threads (`_refs/tmp/gwcron/mods.txt`, `who.txt`). Static cause (B agent): `run_platform_reconcile.py:406-416` calls
  `platform_registry.plugin_entries()` → unfiltered `_resolve_all()` (db51c6509a), defeating 41880b65f3's lazy activation. SDKs
  are absent from the baseline venv, so their import cost is unmeasured.
- **aiohttp loads on every boot** even with the API server off: `run_bootstrap.py:334` → `gateway.cron_fire` →
  `api_server_fire_startup` → `from aiohttp import web` (0.43 s in my importtime run); a missing aiohttp breaks boot.
- **`READY=1` only with the watchdog opt-in** (`systemd_watchdog_seconds > 0`, `run_shutdown.py:1612`).
- **Dead targets never recover:** `deliver` skips them before trying (`delivery.py:227-232`), so `clear` (`:239`) never runs and
  nothing else calls it; the log "send to it again to clear" is false.
- **`typing_indicator: false` is bypassed** by direct `send_typing` calls (`run_turn.py:659,1695`, `run_turn_progress.py:866`);
  only Telegram patched around it (#40885). Discord runs a 12 s loop on top of base's 2 s refresh (`discord:4093-4138` vs `base.py:3220`).
- **Partial overflow:** Telegram returns `success=False` + `delivered_prefix`, Discord `success=True` + `partial_overflow`
  (`discord:3317-3327`); the consumer reads `delivered_prefix` (`stream_consumer_fallback.py:70`). GUESS: Discord loses the tail.
- **Cross-session leak:** runner-global `_pre_agent_fallback_notice` (`run_turn_prepare.py:72,344` → `run_turn_runner.py:1475`)
  and `_reasoning_config` (`:1527`) are written by concurrent turn threads (code read).
- **Streaming:** the consumer waits 10 s for creation (`run_turn.py:1094-1099`), which comes after runtime resolution, so a slow
  OAuth refresh means no streaming (GUESS); `streaming.fresh_final_after_seconds` has no effect
  (`stream_consumer_transport.py:546-551`); `edit_interval` is bypassed past 24 chars (`stream_consumer.py:832`).
- **Sessions:** `write_sessions_json: false` still writes on DB-save failure (`session_persistence.py:1074`); `config.get/set`
  from `session_busy_controls` is overwritten in the dict merge (`session_controls.py:303-308`); the `ws_legacy_fallback.py:35`
  allowlist entry `session.active_list` never fires; the default `identify` is always replaced (`run_bootstrap.py:447`).
- **API server:** the no-key auth branch is test-only, so the 403s at `openai_routes:905` and `api_server.py:1659` are
  unreachable; CORS lacks PATCH, `X-Hermes-Session-Key` and `Expose-Headers` (`api_server.py:628`; GUESS: browsers cannot read
  `X-Hermes-Session-Id`); `run.stopping` is never emitted (`runs:1568`).
- **Labels and logs:** `SESSION_NOT_OWNED` is logged as "max_concurrent_sessions reached" (`run_inbound.py:1424`); `/moa` is
  declared `busy_policy="reject"` but queues; the enroll text claims the delivery key is used (`gateway_enroll.py:212`).
- **Misc:** importing `gateway.run` loads `.env`, mutates `os.environ` and prints warnings (`run.py:1429-2005`), against the
  project rule; the `cronjob_manage` `schedule` property repeats `"type"` (`tools/cronjob_tools.py:1197-1198`).

## 8. Performance

**Boot.** `hermes gateway run`, no platforms, fresh isolated home `_refs/tmp/gwcron/home`; harness `_refs/tmp/gwcron/boot.py` and
`boot_full.py` SIGTERM after ready; no process left running. **The host was heavily loaded** (load 42–84 on 24 cores from other
agents): read absolute numbers as an upper bound and use the shares.
- Ready (`gateway.run: Press Ctrl+C to stop`): 13.2 / 21.4 / 26.0 s at load 55; 11.8 / 13.7 / 14.0 s at load 72–80. Banner at
  2.5–3.5 s; cron "will tick" at ready +1 s, kanban dispatcher +4 s. SIGTERM → exit 0.47–0.68 s (exit 1).
- `import gateway.run` alone: 1.64 / 2.00 / 1.73 s, 1,059 modules (122 `gateway.*`, 45 `cron.*`, 220 `agent.*`, 0 adapters).
  The live process holds 3,245 modules at t=5 s.
- One run (`full.log`, `-X importtime`, stack sampler `samples2.txt`):
  - 0 → 3.47 s: CLI + `import gateway.run` (1.62 s cumulative; `gateway.session_authority` 0.66 s, `agent.conversation_loop` 0.47 s).
  - 3.47 → 4.13: during the pid claim `status.py:790 _get_code_identity_fields` → `hermes_cli/version_info.py:240` **spawns `git`**.
  - 4.13 → 8.3: **main loop idle** while thread `gateway-start-plugin-recovery` (`run_startup.py:70` → `catalog_platforms` →
    `plugin_catalog.load_catalog_live`) ruamel-parses the plugin catalog, executor threads import `persistence.*`, and
    `gateway/config.py:240` parses every bundled plugin manifest YAML.
  - 8.3 → 10.3: persistence imports, control socket up; 10.9 "Starting Hermes Gateway".
  - 11.05 → 13.9: "Turn machinery warmed in 3.0s": imports `run_agent` (2.4 s cumulative: `mcp` client 1.7 s, `fastapi` via
    `hermes_cli.web_routers._common` 0.4 s), tool `check_fn`s, auxiliary probes. Ready at 13.96 s.
- Other startup costs (A1 agent): serial per-profile MCP discovery, up to 120 s each (`run.py:1755-1775`); a fixed
  `asyncio.sleep(1.0)` (`run_startup.py:1566`); a 5-subprocess env probe (`run_bootstrap.py:899`); relay self-provision with
  synchronous urllib and a 15 s timeout per platform (`relay/__init__.py:306`; GUESS: may run on the loop).
- About 25 periodic tasks: 1 s (drain_control, hosted-room worker), 2 s (handoff, async delegation), 5 s (kanban notifier, goals,
  heartbeat poller), 30 s (stall, cache edge, profile reconcile, scale-to-zero, downgrade, dependency generation, heartbeat),
  60 s (cron, housekeeping), 300/1200 s, and a 0.5 s planned-stop thread. Several enter every profile's scope on each tick.

**Hot paths.**
- Per message: `.chat_mutes.json` re-parsed on the loop, uncached (`chat_mute.py:22-56`); pairing open+fstat (`pairing.py:415`);
  `name_lane` scans all live sessions (`session_authority.py:357`); ≥2 routing UPSERTs (`session.py:1163,1264`).
- Per turn: file-locked JSON lease (`active_sessions.py:633`); 2 `gateway_state.json` publishes; durable marker set+clear; full
  transcript load plus O(transcript) history rebuild and media regex even with a cached agent (`run_turn_runner.py:998`,
  `run_media_append.py:107`); 3 ledger writes, each pruning; `_load_gateway_config()` deep-copies per call (17 hot sites).
- Route create/reset/compression rewrites every profile's routes (DELETE+INSERT, `persistence/sqlite/gateway/routing.py:133-157`)
  plus an fsynced `sessions.json` (`session_persistence.py:1149`). Every WS frame rebuilds the RPC table: about 25 imports and
  130 `partial`s (`session_controls.py:427`).
- Per running turn: 200 ms interrupt monitor, 50 ms tracker, 50 ms consumer drain, 5 s worker poll; streaming copies the whole
  accumulated string per delta (`stream_consumer.py:313`) and runs 8 redaction passes per tick (about 11 ms).
- API server builds a fresh `AIAgent` per request (`api_server.py:2166-2266`). Cron parses all of `jobs.json` every 60 s per home,
  and every claim/advance/mark rewrites the whole file (`jobs.py:1584-1640`); each managed-topology fire spawns a `systemd-run` worker.

## 9. Proposed shape

**Core types** (frozen dataclasses and enums, parsed at the edge):
- `ChatRef(platform, chat_id, chat_type, thread_id, user_id, profile)`; `route_key()` reproduces today's `agent:<ns>:…` string
  byte for byte.
- `Inbound(ref, message_id, edit_rev, text, media[], reply_to, kind)`; `Outbound(ref, text, media[], reply_to, interim, edit_of)`;
  `SendResult(ok, message_id, delivered_prefix, retry_after)`, one contract for all adapters; `AdapterCaps(max_len, len_fn,
  edit, delete, draft_stream_is_message, reactions, typing, threads, max_split)` replacing getattr-probed flags.
- `Admission(id, principal, session_id, request_id, digest, intent, status: Queued|Started|Unknown|Terminal, epoch, gen)`;
  `SessionRuntime = Idle | Running(turn) | AwaitingPrompt(turn, prompt)`.
- Cron: `CronJob` (+`extra` for unknown keys), `Schedule = Once(at) | Interval(min) | Cron(expr, tz)`,
  `JobState = Scheduled | Paused(reason) | Completed | Error`, `Execution(id, job_id, instant, status, owner)`.

**Invariants by construction.** One queue per session, the durable FIFO; adapters and the runner keep no pending slots;
"busy" = the Started row + the live turn handle (removes the 8 busy and 7 queue stores). One occurrence claim: insert an
`executions` row with `UNIQUE(job_id, scheduled_instant)` under the tick lock; `fire_claim`, `run_claim`, `pending_slot` and the
in-process registry stop being truth. One typed config per profile, no env bridge (read the §2.3 legacy names only where users
set them). Profile scope is a constructor value, never ambient; relay creds are per profile. Dead targets get a TTL and clear
on success; `typing_indicator` lives in the base typing loop, the only caller.

**Modules (target lines):** `gateway/app.py` (one lock file with the pid inside; independent boot phases in parallel;
stop/drain/restart via the control socket only; exit codes; systemd notify) 1,200 · `locks.py` 400 · `config.py` (typed
Gateway/Platform/Cron config) 700 · `inbound.py` + `authz.py` + `pairing.py` 2,400 · `session/` (routing on the `sessions`
table, FIFO, one recovery path) 4,500 · `rpc/` (WS RPC + control socket, one implementation per verb shared with the CLI) 7,000 ·
`turn.py` (agent cache, executor, interrupt/steer/redirect, one follow-up drain) 1,800 · `stream.py` (streaming invariants as
types) 1,300 · `delivery.py` (ledger, dead targets, mirror; standalone send = adapter in send-only mode) 1,000 · `commands/` 3,500 ·
`notify.py` 800 · `platforms/base.py` + helpers (chunking, retry-after, typing, reactions, media, reconnect supervisor,
manifest-driven setup) 3,500 · adapters (slack/discord/telegram about 4k each, matrix 2k, others 0.4–1.2k) 30,000 ·
`api_server/` (one SSE writer per protocol, one turn body, one idempotency store) 4,500 · `relay/` 3,000 · bots + rooms +
Bot Desktop 5,000 · `cron/` (store, schedule, tick, run in-process or worker, deliver, ledger, notepad, incidents, monitor,
blueprints) 8,000.

**Target: about 80–90k lines, down from 246k (35%)**, comments kept to the WHY. The floor is set by: the RPC
verb/event/server-request surface (§2.6) used by TUI/Desktop/dashboard; 21 adapters with their env/config names; the published
plugin API (all of `base.py`) unless a break is declared; the persisted session-key format and existing state.db / jobs.json /
executions.db / response_store.db data (a one-time migration is fine, dual-path compat is not); HTTP routes, SSE shapes and
headers; exit codes 0/1/2/75/78 that systemd/launchd/s6 key on; the `cronjob_manage` schema (prompt snapshot); the
restart-safe cron worker under systemd.
