# desktop-v1-telem: telemetry / shared metrics matching main

Worktree `/home/dev/workspaces/_refs/wt2/desktop-v1-telem`, branch `rw/desktop-v1-telem` (from rewrite/first-principles 0906b3a564).
Main ref: `/home/dev/workspaces/_refs/hermes-baseline` @ 770108ef16. Contract dump: `_refs/tmp/desktop-v1-telem/contract.json`
(71 metrics, fields and closed values, produced by `dump_contract.py` in main's venv).

## Inventory of main (verified)

### Consent (hermes_cli/observability/shared_metrics_consent.py)
- config.yaml keys `telemetry.shared_metrics.{enabled,send,offer_version,endpoint}`; defaults enabled=false send=false.
- state from RAW config (no defaults): enabled = enabled is True; send = enabled and send is True;
  answered = "enabled" in section or "send" in section; reask = answered and not enabled and offer_version != 2;
  decided = answered and not reask.
- every answer writes enabled, send (= enabled and send), offer_version=2 straight to the raw file (save_config strips
  defaults, so "No thanks" vanished: fix). After every answer: reconcile consent windows with send; when not enabled:
  purge pending receipts (install/update/process markers) and (desktop RPC and CLI) onboarding latches (58530cc7f5).
- offers: terminal before interactive chat (skips -q/-z/oneshot, safe mode, ignore_user_config, HERMES_DESKTOP,
  noninteractive, non-tty, managed); end of every `hermes setup` flow; `hermes setup telemetry` section (yes/no);
  Esc on first question = undecided, Esc on reask = keeps No thanks; Enter default = No thanks; stdin flushed (type-ahead).
  Gateway never asks.
- desktop Portal: `UsageStatsCard` at the foot of the chat sidebar (card), × moves it to the notifications tray
  (guidance ledger `usageStatsOffer: deferred|cleared`), Details opens `UsageStatsDialog` (Share stats / No thanks / Not now),
  reask paragraph. Offer only after onboarding settled, never while the setup profile is focused (90c5e8c7ab).
  Not while free-tier notice, sign-up card, splash. Classic composer strip is out of scope (Classic is out).
  Settings > Privacy switch (shared-metrics-settings.tsx).
- RPC `shared_metrics.status` -> {enabled,send,decided,reask}; `shared_metrics.set {enabled,send,first_run}` forces
  send off without enabled, reconciles, purges on off, first_run records setup.completed surface=desktop.

### Send config (_send_config.py)
- DEFAULT_ENDPOINT https://telemetry.nousresearch.com/v1/telemetry; endpoint from config only (never env).
- send=true without enabled: error logged once, nothing sent. Non-https refused unless loopback http.

### Store (shared_metrics.py): HERMES_HOME/telemetry/shared_metrics/metrics.sqlite3 (dir 0700, file 0600), outbox/ (0700)
- tables telemetry_state(key,value), counter_aggregates(period_start, metric_name, 4 resource cols, dimensions_json,
  value, packaged_value; PK all but values), package_outbox(+ send cols sent_at, send_state, send_attempts,
  next_attempt_at, last_error, sent_install_id, claim_token), send_consent_windows(opened_at,last_confirmed_at,closed_at),
  consent_marks(name in obs|data, stamp). schema_version '2' in telemetry_state; v1 migration; unknown version raises.
- install_id uuid4 in telemetry_state, created on first recorded row.
- latches: client_active_recorded_at (rolling 24h, future stamp corrected), install_snapshot_recorded_at,
  milestone:<m> / feature:<f> once ever, daily_once:<metric>:<dims json minus surface>@<day> (one row per day, 30d prune).
- package: per (period_start day, resource) with value>packaged_value; payload {schema_version hermes.shared_metrics.v4,
  package_id, install_id, period_start/end (day, +1d, Z), generated_at, resource, metrics[{name,type:counter,dimensions,value delta}]};
  compact sorted JSON in payload_json; 'data' mark = max(period_end). Once per UTC day (gate on created_at day).
- export: outbox/<package_id>.json (compact sorted, 0600); exported_at set. Prune: exported >30d deleted (file+row);
  sent/rejected payload_json blanked; packaged counters older than 30d deleted.

### Sender (_sender.py)
- POST endpoint, Content-Type application/json, User-Agent hermes-agent-shared-metrics/1; body json.dumps(payload,
  indent=2, sort_keys=True) with install_id from frozen sent_install_id; gzip (mtime=0) when > 4096 bytes.
- 202 sent; 400/413 rejected permanently; 429 defer Retry-After (clamp 1..86400, default 15 min); other: retry
  3 attempts/pass, backoff 1/5/25 s full jitter, then defer 15 min. MAX_SEND_ATTEMPTS 25; 20 packages/pass;
  claim lease 300 s (next_attempt_at future + claim_token CAS); renew before each POST; consent re-check before each package.
- consent gate: package period inside some window [opened_at, closed_at or last_confirmed_at].
- reconcile_send_consent: obs mark (max, forward cap 30 d), open window at max(obs,data) when send and none open,
  heartbeat last_confirmed_at, close at min(last_confirmed_at, raw stamp) on withdrawal.
- trigger: export on finish_task (once/day gate), then reconcile + send pass on a thread (one per process).

### Desktop events -> RPC (tui_gateway/methods_shared_metrics.py)
status, set, slash_command, startup_latency, update_run, desktop_feature_use, desktop_friction, desktop_onboarding,
desktop_dislike, desktop_daily, desktop_long_frames, desktop_connections. IPC: hermes:desktop-metrics:{crash:take,
crash:ack,set-enabled}, hermes:updates:metric:{pending,take,ack}.

## Fix-derived edge cases (all tested; file in tests/integration unless noted)
- [x] No thanks written explicitly, stays answered: test_telemetry_store::test_no_thanks_is_written_explicitly...
- [x] reask matrix (unversioned off, collect-only opt-in, send-only): test_telemetry_store parametrized + differential consent_state over 11 raw configs
- [x] send without enabled / non-https endpoint: test_send_without_collection_and_plain_http_elsewhere_send_nothing
- [x] data before opt-in never sent: test_telemetry_sender::test_data_from_before_the_opt_in_is_never_sent (613849c190)
- [x] withdrawal closes window at last confirmed moment: test_turning_sending_off_closes_the_window... (8ddff33e4c)
- [x] forward clock poison capped 30 d: test_a_glitched_clock_cannot_drag... (67d152bc7e)
- [x] 400/413 never retried, head-of-line: test_refused_packages..., test_an_unusable_row... (d0a7144ba1)
- [x] 429 Retry-After, 5xx 3 attempts 1/5 s then 15 min: test_rate_limits_wait...
- [x] mid-pass revocation: test_a_withdrawal_mid_pass_stops_the_rest
- [x] gzip + byte-identical resend: test_a_large_package_is_gzipped...
- [x] daily latch one row/day under clock jumps: test_once_a_day_never_counts... (031f652f1d, c52ec91129)
- [x] client.active rolling 24 h, future stamp: test_client_active_is_once...
- [x] user-named provider/model collapse: test_telemetry_turns::test_a_custom_endpoints_model_name... (ccd1a274e8)
- [x] startup once per launch id: test_startup_counts_once_per_client_launch (88eb76f02e); main process claim: apps/desktop/tests/integration/telemetry.test.ts
- [x] opt-out drops onboarding latches: test_onboarding_latches_once_and_an_opt_out_forgets_them (58530cc7f5)
- [x] desktop day once in its own period: test_a_finished_desktop_day..., test_rpc_telemetry (1a07b7259a)
- [x] friction cap 50/day: test_friction_is_capped...
- [x] offer only after onboarding (90c5e8c7ab): consent.ts useOnboardingSettled (no dedicated test)
- [n/a] c9b2bf0f10 (Classic dialog expanded) and 0caa27966f (request-scope pair): Classic out of scope; one backend per profile here

## Status (head 86eb71a6c6)
- Python: src/hermes/telemetry (consent, contract, desktop, names, store, sender, record, resource, turns); rpc methods + handler; emit sites listed in the final report.
- Desktop: apps/desktop/src/telemetry (consent, usage-offer card/dialog/tray notice, settings row, reports, host), main/telemetry.ts + ipc/features/telemetry.ts.
- Tests: 33 python integration (3 shuffled runs clean), 13 differential vs main, RPC contract, 5 renderer property, 2 renderer E2E, 3 main-process integration.
- Left: card mount in shell (chats-panel foot, one line, shell owner); updates:metric IPC + renderer update_run report; desktop daily mode_use / connections producers; dislike, action_use; the ~50 core metrics listed in the report as not wired.
