# Audit: messaging gateway and model layer (key `gateway_models`), 2026-12-13

Rewrite: `/home/dev/workspaces/hermes-agent`, branch `rewrite/first-principles` at `1c755887ac` (2026-12-12 16:10 UTC).
Reference: `main` = `/home/dev/workspaces/_refs/hermes-baseline` at `770108ef16` (2026-12-10). I checked
`/home/dev/workspaces/_refs/tmp/compat/mainwt`: it is **not** a newer main. Its HEAD `65359fdc64` is a rewrite commit, an
ancestor of the rewrite HEAD. So the baseline is the only reference for this area. The Portal question does not apply here.
Scratch: `/home/dev/workspaces/_refs/tmp/audit-1213/gateway_models/`. Nothing in the repo or the baseline was modified.

Labels: **V** = verified (I ran it or read the code just now), **R** = reported (document path given), **I** = inferred.

## Verdict

The gateway and model layer are broad and well tested on the core path. Every platform in `main`'s core and every bundled
provider has an adapter or a provider row. 1,236 focused tests passed for me (0 failed, 1 skipped). Behind that
are four gaps:

1. **Work done but never merged.** On unmerged branches (35 commits on `rw/gateway-parity`, 15 on `rw/gateway`): the platform
   capability comparison against `main` (about 125 rows), the move of Telegram onto python-telegram-bot, and two
   security fixes in the HTTP API.
2. **Chat commands missing on the gateway.** About 36 of 63 gateway chat commands answer "not in this build". This
   includes `/model`, `/compress`, `/yolo`, `/personality`, `/goal`, `/background`, `/mute`, `/approvals`, `/voice` (the
   last only without a voice setup), `/topic` and `/branch`.
3. **Pieces missing outright.** Gateway event hooks, Discord voice channels, Telegram webhook mode, Telegram albums and
   stickers, 21 HTTP API routes (cron jobs API, run approval/steer/clarify, capabilities/skills/toolsets, room members),
   Vertex AI token minting, Azure Entra keyless auth, and the Codex app-server runtime.
4. **Hand-written protocols.** 12 adapters still use a hand-written `http.client` transport instead of the aiohttp/httpx that
   `main` uses, and Telegram's Bot API client is hand-written on HEAD.

## Numbers

| Metric | Value | Source |
|---|---|---|
| Platforms in `main` core (enum + bundled `plugins/platforms/`) | 25 messaging adapters: telegram, discord, slack, whatsapp (Baileys bridge), whatsapp_cloud, signal, mattermost, matrix, email, sms, bluebubbles, teams, google_chat, line, irc, ntfy, simplex, a2a, buzz, photon, raft, webhook, msgraph_webhook, relay, plus api_server | V: `gateway/config.py:247-265`, `ls plugins/platforms` (21 dirs) |
| Platforms that left `main`'s core for catalog plugins (not in main core) | 8: homeassistant, yuanbao, dingtalk, wecom, wecom_callback, weixin, qqbot, feishu | V: `hermes_cli/left_core_migration/rows.py` |
| Rewrite adapters present for main's 25 | 25/25 (plus loopback) | V: `ls src/hermes/gateway/platforms` |
| Platform adapter source lines main → rewrite | 61,349 → 20,535 (33%). Telegram 15,377 → 1,218; Discord 9,667 → 1,659; Slack 8,579 → 1,528 | V: `find … -name '*.py' \| xargs cat \| wc -l` |
| Model providers in `main` (`plugins/model-providers/`) | 37; rewrite `providers.toml` has rows for all 37 + 13 extra ids (regional/alias splits) = 50 | V: `comm` of the two lists: main-only = none |
| Copilot and Google Gemini OAuth | left `main`'s core for the catalog plugins `github-copilot` and `google`. No Copilot in the rewrite | V: rows.py; `grep -ril copilot src/hermes/model` = 0 |
| Gateway differential tests vs main (platform render, session keys, telegram render, API sessions, bots, webhook services) | **218 passed, 0 failed, 0 skipped** | V: command A below |
| Model and gateway-home differential tests vs main | **170 passed, 1 skipped** (anthropic extra missing from main's venv), 18m29s | V: command B |
| Platform and gateway integration tests (stand-ins) | **166 passed, 0 failed** | V: command C |
| Gateway e2e (API, sessions, cron to gateway and bots, loopback, webhook, relay links, profiles, lifecycle) | **94 passed** in 193 s | V: command D |
| Model integration + property tests (incl. wire snapshot of 113 request cells vs main's recording) | **588 passed** in 135 s | V: command E |
| Ledger `platforms` surface | 21/218 proven, 175 built, 22 absent (stale: generated 2026-12-11 18:03, before the capability harness, which never merged) | R: `PARITY.md`, `PARITY.json` |
| Capability harness rows proven against main | 125/218 on `rw/gateway-parity` (merge point `c39be9f33e`) | R: `_refs/notes/plans/gateway-parity.md`; V: `git merge-base --is-ancestor c39be9f33e HEAD` → not an ancestor |
| Unmerged commits in this area | `rw/gateway-parity` 35, `rw/gateway` 15, `rw/services-model` 6, `rw/model-httpx` 4 (likely superseded: HEAD client is on httpx) | V: `git rev-list --count HEAD..<branch>` |
| Ledger `gateway-api` | 11/47 proven, 33 absent (stale: lists `/api/sessions` absent, though it exists on HEAD) | R: PARITY.json; V: my route grep: 21 of main's routes are still absent |
| Ledger `signin` | 0/11 proven, 11 built | R: PARITY.json |
| Gateway chat commands with a handler | 26 of 63 gateway-surface commands (the 26 include `/voice`, which answers only when a voice setup is served). 36 answer "not in this build" | V: script F |

Test commands (all from `/home/dev/workspaces/hermes-agent`, `S=/home/dev/workspaces/_refs/tmp/audit-1213/gateway_models`,
`PY=<baseline venv python from baseline.env>`, `MAINENV="HERMES_MAIN=/home/dev/workspaces/_refs/hermes-baseline HERMES_BASELINE='/home/dev/workspaces/_refs/b.sh $PY'"`):
- A: `env BENCH_HOME=$S/home $MAINENV /home/dev/workspaces/_refs/n.sh .venv/bin/python -m pytest -q -p no:randomly tests/differential/test_platform_*_vs_main.py tests/differential/test_gateway_telegram_render_vs_main.py tests/differential/test_gateway_api_sessions_vs_main.py tests/differential/test_gateway_bots_vs_main.py tests/differential/test_services_webhook_vs_main.py` → 218 dots, exit 0 (`$S/diff-platforms.log`).
- B: same env, `tests/differential/test_model_*_vs_main.py test_agent_model_calls_vs_main.py test_slash_model_switch_vs_main.py test_gateway_main_home.py test_gateway_keys_vs_main.py test_gateway_profile_routes_vs_main.py test_gateway_slash_access_vs_main.py test_gateway_takeover_from_main.py` → `170 passed, 1 skipped in 1109.14s` (`$S/diff-model.log`).
- C: `tests/integration/test_platform_*.py test_gateway_telegram.py test_gateway_voice.py test_gateway_relay.py test_gateway_approvals.py test_gateway_reactions.py test_gateway_robust_fleet.py test_gateway_stream_close.py test_gateway_busy.py` → 166 dots, exit 0 (`$S/int-platforms.log`).
- D: `tests/e2e/test_cron_gateway.py test_cron_gateway_bots.py test_gateway_api.py test_gateway_api_sessions.py test_gateway_loopback.py tests/integration/test_services_webhook_remove.py test_compat_webhook.py test_gateway_relay_links.py test_gateway_profiles.py test_gateway_lifecycle.py` → `94 passed in 193.17s` (`$S/e2e-gateway.log`).
- E: `tests/integration/test_model_*.py test_cli_fallback.py test_plugins_signin_attempt.py tests/property/test_model_*.py` → `588 passed in 135.11s` (`$S/int-model.log`).
- F: a short script over `src/hermes/slash/commands.json` (surfaces `gateway`/`all`) against `hermes.slash.dispatch.HANDLERS` and the `case` arms of `gateway/inbound/chat_commands.py:90-123`. I also called `dispatch('/model', host)` directly: `/model is not in this build of Hermes yet.` (same for `/compress`, `/yolo`, `/goal`, `/personality`).
- CLI on a scratch home (`BENCH_HOME=$S/h1 n.sh .venv/bin/hermes …`): `moa list` → "not in this build", exit 69; `codex-runtime` → "not in this build"; `gateway status`, `fallback list`, `pairing list`, `auth list` → exit 0; `webhook list` → exit 1 with setup hint (as main).
- Copied real homes (config, .env and auth files only, in `$S/homes/`): `hermes status` exits 0 on all 3. One home lists 1 row "not served by this build's gateway yet": the gateway Webapp (`webapp.enabled`).

## Capability table: messaging gateway

Differential = compared with `main`'s own code on the same input. Stand-in = exercised against a local fake of the platform.

### Platforms (25 user-meaningful rows; per-capability ledger rows: 218)

| Platform | State | Evidence and what is missing |
|---|---|---|
| Telegram | **partial** | V: text, HTML render (differential), pairing, allowlist, forum topics, flood wait, interrupt by photo/text (stand-in, `test_gateway_telegram.py` 8 tests). Missing (V, by grep in `platforms/telegram/`): webhook mode (`TELEGRAM_WEBHOOK_URL`; main `adapter.py:2873`), albums/media groups (main `telegram_media_group.py`), location/venue, animations (ledger absent), sticker-to-words vision cache (main `gateway/sticker_cache.py`; R: gateway-parity.md), DM topics / handoff threads (main `dm_topic_callbacks.py`, `create_handoff_thread`), clarify multi-choice binding, live location, dice, LaTeX rendering. Library: **hand-written Bot API client** (`telegram/bot_api.py:11-24`, `http.client` + aiohttp). The python-telegram-bot 22.8 port exists only on unmerged `rw/gateway` `3720a75493`. |
| Discord | **partial** | V: DM, mention to thread, free-response channel, rate limit, slash commands and buttons, files, privileged-intent refusal, interrupt (stand-in, 9 tests). Session keys and render are differential. On discord.py 2.7.1 as main. Missing: **voice channels** (join, listen, speak; main `adapter_opus.py`, `voice_mixer.py`; rewrite: no voice-channel code; R: deps-platforms.md "voice is not built here"), animations (ledger absent). |
| Slack | **partial** | V: DM, channel threads, restart follow-up, rate limit, ephemeral slash replies, buttons, files (stand-in, 9 tests). Render and session keys are differential. On slack_sdk; slack-bolt deliberately dropped (R: deps.md row 183, marked "ask", no operator decision found). Missing: drafts / streaming draft (ledger absent). |
| WhatsApp (Baileys bridge) | built, verified on stand-in | V: 8 stand-in tests (bridge restart, pairing states, groups, media). Differential: session keys and render. Location inbound absent (ledger). Transport: hand-written `http_client.Web` (main: aiohttp). |
| WhatsApp Cloud | built, verified on stand-in | V: stand-in + differential tests passed. R: approval buttons differ (main sends 2 quick replies, the rewrite a 4-row list; gateway-parity.md, pending). Transport `Web` (main: aiohttp/httpx). |
| Signal | built, verified on stand-in | V: 6 stand-in tests + differential. Transport `Web` (main: httpx). |
| Matrix (unencrypted) | built, verified on stand-in | V: 9 stand-in tests incl. E2EE-required refusal; on mautrix 0.21.1 as main. Inbound still reads sync JSON by hand (R: deps-platforms.md). Encrypted rooms: **out of scope** (operator decision; REASONS.md:68). |
| Teams | built, verified on stand-in | V: on microsoft-teams-apps 2.1.1 as main; stand-in + differential passed. |
| Google Chat | built, verified on stand-in | V: on google-auth, googleapiclient and pubsub as main; differential ID-token test passed. REASONS.md:70 says only RS256/PEM certificates are accepted (main accepted ES256 and JWK). |
| Email | built, verified on stand-in | V: imaplib/smtplib as main. RFC 2231 names are intentionally different (REASONS.md:51). |
| SMS (Twilio) | built-unverified vs main | V: stand-in test passes; no `test_platform_sms_vs_main`. Transport `Web` (main: aiohttp). |
| Mattermost, BlueBubbles, LINE, Photon, Buzz, SimpleX, Raft, A2A, IRC, ntfy, MS Graph webhook | built; each has a stand-in test and a `*_vs_main` differential (passed). ntfy and SMS are covered only by `test_platform_plain_vs_main` | V. LINE location/sticker inbound and BlueBubbles animations are ledger-absent. Mattermost, LINE, BlueBubbles, ntfy, Photon sidecar, Buzz and A2A use the hand-written `Web`. A2A serves its own stdlib `ThreadingHTTPServer` in a daemon thread (main did the same; main's habit leaked). |
| Generic webhook platform | built, verified | V: `test_platform_webhook_vs_main`, `test_services_webhook_vs_main`, `test_compat_webhook` passed. |
| Relay (connector) | built-unverified | V: `platforms/relay.py` exists and `test_gateway_relay.py` passes. The ledger still marks relay and its 12 capability rows absent (stale). No differential against main's `gateway/relay/`. |
| api_server as platform | see HTTP API below | |
| Catalog platforms (weixin, feishu, …) | out of main's core | `hermes status` lists such a configured platform as "not served" (REASONS.md:106). |

Per-capability rows (ledger, `scripts/parity/surfaces/platforms.py`): on HEAD, edit/delete/typing/reactions/threads/buttons/
drafts/outbound media/inbound media per platform are **exercised against stand-ins but not compared with main**. The
table-driven comparison (`tests/differential/test_platform_capabilities_vs_main.py` + `tests/differential/capabilities/*.py`)
proved about 125 of 218 rows. It exists **only on `rw/gateway-parity`**, and that worktree is dirty (4 modified files in
`_refs/wt2/gateway-parity`). V: `git log --all -- tests/differential/test_platform_capabilities_vs_main.py`; the file is absent on HEAD.

### Gateway-wide capabilities

| Capability | State | Evidence |
|---|---|---|
| Access: allowlists, DM pairing codes, unauthorized handling | verified | V: telegram pairing/allowlist stand-in tests; `test_gateway_access` property; `hermes pairing list`. |
| Session routing: session keys per chat/thread/group, byte-equal to main's stored keys | verified (differential) | V: per-platform `test_session_keys_match_mains_own_adapter`, `test_gateway_main_home` passed. REASONS.md:67. |
| Multi-profile on one gateway, profile routes | verified | V: `test_gateway_profile_routes_vs_main`, `test_gateway_profiles` passed. |
| Streaming previews (progressive edits) and tool-progress lines | built, exercised on stand-ins | V: `delivery/feed.py`, `test_gateway_stream_close`. No differential against main's `stream_consumer*` (think blocks, fences, redaction). |
| Exec approvals in chat (buttons/text, /approve /deny) | verified on stand-ins | V: `test_gateway_approvals.py`, `test_gateway_approval_actors.py`. R: the Telegram approval card text differs from main (gateway-parity.md, pending). |
| Clarify questions with choices | partial | V: Matrix reaction choice test passes. No Telegram clarify binding (main `telegram_clarify_*`). `/v1/runs/{id}/clarify` absent. |
| Busy handling: queue, steer, interrupt, /stop fencing | verified | V: `test_gateway_busy.py`, interrupt tests on Discord/Telegram; formal model `formal/gateway_session` (R: HANDOFF.md formal.txt). |
| Inbound media: images to vision, voice notes to STT, documents | verified on stand-ins | V: `inbound/media.py`, `test_gateway_voice.py`, platform file tests. Stickers: attached as images instead of words (R: gateway-parity.md). |
| Auto-TTS voice replies, `/voice` | built, partly verified | V: `delivery/voice.py`, `test_gateway_voice.py`, `tests/e2e/test_tools_gateway_voice.py` exists. `/voice` is answered only when a voice setup is served (`chat_commands.py:111`). Streaming TTS (main `streaming_tts_consumer.py`) not found (I). |
| Discord voice channels | **missing** | V and R as above. |
| Delivery guarantees: inbound dedupe ledger, ack-after-admit, redelivery, delivery obligations across restart, reconnect backoff | verified | V: `*_redelivery` property tests (16 platforms), `test_gateway_robust_fleet`, `test_gateway_update_recovery`; REASONS.md:25, 48, 155 (backoff 1 s to 60 s with jitter is intentional). |
| Restart notices, auto-resume of interrupted turns | built-unverified | I: `process/runtime.py` and `restart_notice` references; no test named for auto-resume found. |
| Gateway chat commands (`/model`, `/compress`, `/yolo`, `/personality`, `/goal`, `/background`, `/btw`, `/mute`, `/approvals`, `/fast`, `/topic`, `/branch`, `/rollback`, `/save`, `/login`, `/billing`, `/insights`, `/update`, `/version`, `/debug`, `/whoami`, `/reload`, `/kanban`, `/curator`, `/init`, `/learn`, `/moa`, `/plan`, `/loop`, `/review`, `/refine`, `/agents`, `/pause`, `/discard`, `/footer`, `/diff`) | **stubbed** (answer "not in this build") | V: script F. Main answers these on messaging (`gateway/slash_commands*.py`). `/model` from a phone is a core main workflow. |
| Gateway event hooks (`~/.hermes/hooks/<name>/HOOK.yaml`, events `gateway:startup`, `session:*`, `agent:*`, `command:*`) | **missing** | V: main `gateway/hooks.py:1-10`; rewrite: `grep -rn "HOOK.yaml\|gateway:startup\|agent:end" src/hermes` → none. No REASONS/DECISIONS row. |
| Chat mute, goals in chat, MoA in chat (`run_inbound_moa`) | missing (commands stubbed) | V: script F. |
| Telegram managed-bot QR setup | built-unverified | V: `gateway/telegram_setup.py` exists; no test found by name. |
| Home channel `/sethome`, send_message targets, channel directory | built, verified in part | V: `chat_commands.py:116`, `test_gateway_messaging.py`, `test_gateway_http_targets.py` exist (not all run by me). |
| Cron output delivery to platforms, Bot Chat, Inbox | verified | V: `tests/e2e/test_cron_gateway.py`, `test_cron_gateway_bots.py` passed (D). REASONS.md:156-157. |
| Kanban watcher notifications to chats | built-unverified | I: `process/kanban.py`; not run. |
| Background-process end notices in chat (`display.background_process_notifications`) | partial | R: the byte-equal renderer is unmerged (`rw/gateway-parity` `7c95c44627`). |
| Routine result filed into a desktop/terminal chat (origin `local`) | missing on HEAD | R: unmerged `aa5daab9c4`. |
| Hosted rooms / multi-agent rooms (bots) | partial | V: `gateway/bots/*`, `test_gateway_bots_vs_main` passed; `/v1/room-members/*` routes absent. |
| Gateway Webapp (browser-hosted Desktop on the gateway listener) | missing | V: `hermes status` on a copied home shows the "not served" row; REASONS.md:105, 113 record it as not built. Open question: in or out of scope? The operator retired the web *dashboard*; the Webapp is the desktop in a browser. |
| Service management (systemd, launchd, s6, Windows tasks) | built (other audit's area) | V: `gateway/service/*`; `test_gateway_service*.py` exist. |

### Gateway HTTP API and OpenAI-compatible server

Main's routes: 41 (V: grep of `gateway/platforms/api_server*.py`). Present on HEAD (V: grep of `gateway/api`, `listener`):
`/v1/chat/completions`, `/v1/responses` (+ `/{id}`), `/v1/models`, `/v1/health`, `/health`, `/health/detailed`,
`/v1/runs` (create, get, events, stop), `/api/sessions` (list, create, get, patch, delete, messages, fork, model, chat,
chat/stream).

| Capability | State | Evidence |
|---|---|---|
| OpenAI-compatible chat completions, Responses, models, SSE streaming, idempotency key | verified | V: `tests/e2e/test_gateway_api.py` passed; `api/openai.py`. |
| Sessions API | verified (differential) | V: `test_gateway_api_sessions_vs_main` passed. REASONS.md:147-149 intended differences. |
| Runs API: create/events/stop | verified (e2e) | V. Runs live only in memory; a restart forgets them (`api/runs.py:11`). |
| Runs approval / clarify / steer / resolve-unknown | **missing** | V: no handler in `api/runs.py`. |
| Cron jobs API (`/api/jobs*` 8 routes, `/api/cron/fire`) | **missing** | V. |
| `/v1/capabilities`, `/v1/skills`, `/v1/toolsets`, `/api/model/options`, `/api/platforms/{p}/events`, `/api/sessions/{id}/messages/{mid}` | **missing** | V. |
| `/v1/room-members/*` (5 routes) | **missing** | V. |
| Error masking on API turns | **bug on HEAD** | V: `api/openai.py:236` puts the raw error into the reply ("The model call failed: {error}") and `:244` into the `X-Hermes-Error` header, unmasked and uncut. Main masks it (dbbd1d0f48: a provider message carried a key). The fix `c987a1dd7d` is unmerged on `rw/gateway`; its message also reports that a line break in the header made the server drop the answer, so the client waited forever (R). |
| Client session id validation | **bug on HEAD (I)** | V: `api/openai.py:219` takes `X-Hermes-Session-Id` as is. R: unmerged `150101d42f` restores main's rule (ea1372d2af) that refuses an id that could name a file outside the sessions directory. I did not trace whether HEAD writes a file named by it. |

## Capability table: model layer

| Capability | State | Evidence |
|---|---|---|
| Provider catalogue (37 main providers) | verified for request shape | V: all 37 present. `test_model_wire_snapshot` (113 cells of main's recorded requests) is in E, 588 passed. Ledger providers 47/75 proven (R). |
| Wires: OpenAI chat, Responses (Codex, xAI), Anthropic Messages, Gemini native, Bedrock Converse/Invoke | verified (wire snapshot + local wires) | V: `test_model_wires_local`, `test_model_bedrock_wire`, property wire tests passed. |
| Streaming (SSE via httpx-sse; Bedrock event-stream via botocore), no double-streamed text | verified | V: `test_model_recovery.py` incl. `test_text_on_screen_is_never_streamed_twice` (failed in an earlier run per `failures.tsv`, passed now in E). |
| Routing: provider resolution, named endpoints, custom endpoints, aliases | verified (differential) | V: `test_model_named_routes_vs_main`, `test_model_strategy_vs_main` passed. R: 6 `test_compat_doctor_config` failures in failures.tsv (doctor routing rows); not rerun by me. |
| Fallback chains (`fallback_providers`, legacy `fallback_model`), scoped chains for subagents/cron | verified | V: `test_cli_fallback.py`, `tests/property/test_model_fallback.py` passed; `model/fallback.py`. |
| Credential pools: env numbered keys, `hermes auth add`, strategies, cooldowns, per-row merge across processes | verified (differential) | V: `test_model_credentials_vs_main`, `test_model_pool_selection`, `test_model_pool_windows`, property pool tests passed. |
| Error classification and recovery ladder (retry with Retry-After, refresh, rotate, repair, fallback) | verified (differential) | V: `test_model_recovery_vs_main` (1 case skipped: main's anthropic extra missing), `test_model_retry_headers`. |
| Rate-limit windows, plan limits, free tier | verified (differential) | V: `test_model_plan_limits_vs_main`, `test_model_free_tier_vs_main`. |
| Prompt caching (cache_control markers, prompt_cache_key, retention, cache tier) | verified for request shape | V: wire snapshot cells + `test_model_cache_tier`. Main's cache lifecycle and scope logic (`agent/prompt_cache_*`) is not compared beyond request bytes (I). |
| Nous Portal device sign-in, refresh, agent key | verified on stand-in + one live sign-in | V: `test_model_nous_refresh_vs_main`, `test_model_nous_refresh`. R: a real test-account sign-in on 2026-12-11 (`decisions.tsv`, commit `65359fdc64`). |
| OpenAI Codex device + browser (port 1455) sign-in | built, verified on stand-in | V: `credentials/login/codex.py:1-6`; `test_model_auth_logins_vs_main`, `test_model_login_states_vs_main`. No live check. |
| Anthropic PKCE, OpenRouter PKCE, xAI OAuth, Qwen (CLI credentials), MiniMax OAuth, Nous anonymous free tier | built, verified on stand-ins / differential login states | V: login modules; `test_model_auth_vs_main`, `test_model_callback_page_vs_main`. Ledger `signin` 0/11 "proven" (R; the ledger maps no tests to these rows). |
| Plugin provider sign-in (`[[provider]] sign_in`) | verified | V: `test_plugins_signin_attempt.py` in E. |
| GitHub Copilot sign-in | out of main's core (catalog plugin `github-copilot`); **no port** | V. Open question: is shipping the catalog plugin port required for parity? |
| Google Gemini OAuth (`google` plugin) | out of main's core; no port | V. |
| AWS Bedrock (full credential chain, SigV4) | verified | V: on botocore (`model/aws_auth.py:1-25`); `test_model_aws_credentials`. |
| Google Vertex AI (service-account token, project/region base URL) | **missing** | V: `providers.toml:403-409` declares `auth = "vertex"`, but nothing in `src/hermes/model` reads that auth kind and google-auth is not imported. Main: `agent/vertex_adapter.py`. R: deps.md row 206 "Vertex OAuth not built". |
| Azure Foundry keyless Entra ID (`auth_mode: entra_id`) | **missing** | V: no azure-identity; main `agent/azure_identity_adapter.py`. R: deps.md row 207 "not needed (not built)". No operator decision found. |
| Codex app-server runtime (`/model --runtime codex_app_server`, `hermes codex-runtime migrate`) | **stubbed** | V: `hermes codex-runtime` → "not in this build". Config keys exist (`core/config/table.py:287`), no implementation. |
| `hermes moa` (Mixture of Agents slots) | **stubbed** on HEAD | V: `hermes moa list` → exit 69. R: implemented on unmerged `rw/services-model` (`768867352a`, `563fd05051`). |
| `hermes model` setup for Bedrock/Vertex/Azure/Vercel/Z.AI endpoints, auxiliary models | partial | R: unmerged `rw/services-model` (6 commits). `services/setup/model_setup.py:267` prints "Setting up … is not in this build" for some (V). |
| Live `/models` fetch and pricing in the model picker | intentionally different | REASONS.md:125. |
| Model/provider status in `hermes doctor` | partial | V: `cli/commands/doctor/network.py:112,117` raise NotBuilt for Anthropic/Azure/Google probes. |

### Counts (user-meaningful rows above)

| State | Gateway (platforms + gateway-wide + API) | Model | Total |
|---|---:|---:|---:|
| verified (on stand-ins and/or differential) | 22 | 17 | 39 |
| built-unverified | 6 | 0 | 6 |
| partial | 9 | 2 | 11 |
| stubbed | 1 (36 chat commands) | 2 | 3 |
| missing | 10 | 2 | 12 |
| out of scope | 1 (encrypted Matrix) | 0 | 1 |
| intentionally different | 0 (row-level differences live inside verified rows) | 1 | 1 |
| out of main's core (catalog plugins, not counted) | 8 platforms | 2 (Copilot, Google OAuth) | |

Bugs on HEAD (not counted above): API error masking, and client session-id validation (inferred).

## Differential coverage: what is compared with main and what only with stand-ins

- Compared with main on HEAD (V, passing): per-platform render and session keys for slack, discord, matrix, whatsapp,
  whatsapp_cloud, signal, email, teams, google_chat (+ ID token), line, mattermost, bluebubbles, photon, buzz, simplex,
  raft, a2a, irc, msgraph, webhook, plain (sms/ntfy); telegram render; API sessions; bots; webhook services; gateway keys,
  profile routes, slash access, takeover from main, main-home stored chats. Model: auth (logins, status, profile, states,
  callback page), credentials, free tier, named routes, nous refresh, openrouter keys, picker, plan limits, recovery,
  strategy, vision, agent model calls, slash model switch; wire snapshot vs main's recorded requests (113 cells).
- Only against stand-ins (no main comparison on HEAD): per-platform edit/delete/typing/reactions/buttons/drafts/outbound and
  inbound media (the comparison is unmerged), streaming preview behaviour, approvals cards, voice/TTS, relay, SMS
  details, reconnect/backoff (intentionally different), cron delivery formatting beyond `test_cron_*_vs_main` (other audit).
- Never exercised live: every platform; every OAuth flow except one Nous sign-in (R).

## Libraries vs main (operator rule: same library for the same job; never hand-write a protocol)

| Job | main | rewrite HEAD | Verdict |
|---|---|---|---|
| Telegram Bot API | python-telegram-bot 22.8 | hand-written `telegram/bot_api.py` (http.client + aiohttp) | **violates**. Fix exists on unmerged `rw/gateway` `3720a75493`. |
| HTTP for signal, sms, mattermost, whatsapp bridge, line, ntfy, photon sidecar, buzz, bluebubbles, whatsapp_cloud, a2a, whatsapp | aiohttp / httpx | hand-written `gateway/platforms/http_client.py` (`http.client` in worker threads) | **violates**. deps.md row 125/146 says "restore", not done. |
| Discord, Slack, Matrix, Teams, Google Chat | discord.py, slack-bolt+slack_sdk, mautrix, microsoft-teams-apps, google-* | same, except slack-bolt (dropped on purpose, "ask" row) | OK. The Matrix and Teams inbound paths still parse JSON by hand after the SDK (R). |
| Gateway HTTP server | aiohttp.web | aiohttp server (`listener/server.py:1-20`) | OK |
| A2A server | stdlib ThreadingHTTPServer | same | main's habit leaked; it duplicates the gateway listener |
| Provider HTTP | openai and anthropic SDKs on httpx | httpx + httpx-sse, own wire builders and accumulators | deliberate (deps.md rows 126, 172 "not needed (httpx)"). The request bytes are compared with main's (113 cells). The stream parsing is hand-written, against the letter of the rule; no operator decision recorded. |
| Bedrock | boto3/botocore | botocore (SigV4, credential chain, event-stream decoder) | OK |
| Vertex / Azure Entra | google-auth / azure-identity | none (feature missing) | missing |

## Gaps ordered by user impact

1. **Merge the stranded gateway work** (`rw/gateway` 15 commits, `rw/gateway-parity` 35 + a dirty worktree): Telegram on
   python-telegram-bot, API error masking, session-id validation, the capability harness (125 rows vs main), the photon
   fixes, routine notes, background-process notices. 864 commits landed on HEAD since the branch point, so expect conflicts in
   `telegram/`, `api/`, `process/`. **M**.
2. **Gateway chat commands**: 36 commands answer "not in this build" on messaging, `/model` first, then `/compress`,
   `/yolo`, `/personality`, `/background`/`/btw`, `/approvals`, `/goal`, `/mute`, `/topic`, `/branch`, `/rollback`. Most
   handlers exist in main's gateway and need a gateway Host implementation. **L**.
3. **API security fixes on HEAD** (error text into the reply and header; raw client session id). These are part of item 1;
   if the merge slips, cherry-pick them alone. **S**.
4. **Telegram feature depth**: webhook mode, albums, sticker-to-words, location, animations, DM topics / handoff threads,
   clarify buttons. Telegram is the most-used platform and is down to 8% of main's adapter size. **L**.
5. **Hand-written HTTP transport for 12 adapters** → aiohttp/httpx as in main. This also fixes the unowned reader thread in
   `http_client.py:153` (R: gateway-parity.md notes it writes to a closed loop). **M**.
6. **Missing API routes**: run approval/clarify/steer/resolve-unknown, cron jobs API + `/api/cron/fire`,
   `/v1/capabilities`, `/v1/skills`, `/v1/toolsets`, `/api/model/options`, `/api/platforms/{p}/events`, message expansion,
   room-member grants. External UIs depend on these. **M**.
7. **Gateway event hooks** (`~/.hermes/hooks`): existing users' hooks silently stop firing, with no notice. **S–M**.
8. **Vertex AI and Azure Entra keyless auth**: users configured for them cannot run turns (I: the route resolves with no
   credential). **M**.
9. **Discord voice channels**. **L**.
10. **`hermes moa` and `hermes model` cloud setups**: implemented on unmerged `rw/services-model`; merge them. **S–M**.
11. **Codex app-server runtime**: stubbed CLI and slash flag. **L** (or record an operator decision to drop it).
12. **Gateway Webapp** (browser Desktop on the gateway listener): missing; scope needs a decision. **L** if in scope.

## Quality problems (operator's list)

1. Hand-written protocol client, a rewrite choice against the rule: `src/hermes/gateway/platforms/http_client.py:1-20`
   (`http.client` in worker threads, used by 12 adapters) and `src/hermes/gateway/platforms/telegram/bot_api.py:11-24`.
2. Unowned daemon threads: `gateway/platforms/http_client.py:153` (the reader thread outlives a cancelled task, R),
   `gateway/platforms/a2a/__init__.py:119` (stdlib server thread, main's habit), `gateway/platforms/photon/sidecar_process.py:86`,
   `gateway/cron_host.py:118`.
3. Untyped request bodies checked deep inside: `gateway/api/openai.py:211-220` walks `messages` with `isinstance(m, dict)`
   and `.get` in the handler instead of parsing once at the edge. `dict[str, Any]` appears 529 times in gateway+model. The
   typing fix `74535a169c` is unmerged.
4. Strings standing in for types: `gateway/api/runs.py:35` `status: str = "started"`, and `done` means `status != "started"`;
   events are `list[dict[str, Any]]`.
5. Reflective probing (Blindfold Wiring): `slash/dispatch.py:84` `all(hasattr(host, need) for need in needs)` decides
   whether a command exists on a surface. This is also the mechanism that silently turns 36 gateway commands into "not in
   this build".
6. Swallowed error: `model/credentials/login/anthropic.py:92-93` (`except Exception: pass` around opening the browser).
   52 `except Exception` sites in gateway+model in total.
7. Late imports: 472 indented `import` lines in `gateway/` + `model/` (e.g. `gateway/commands.py:37-39`). Many are deliberate
   lazy SDK loads, but the count hides real cycles.
8. Duplicated HTTP servers: the gateway's aiohttp listener (`listener/server.py`) plus a second stdlib server for A2A
   (`platforms/a2a/http_server.py`).

## Not checked

- Live platforms and live provider accounts (no credentials may be used; one Nous sign-in is only reported).
- The main side of CLI commands on copied homes: main's CLI needs a per-home dependency environment (`hermes pm repair`),
  which I did not build. I compared via the differential tests instead.
- Whether HEAD writes a file named by the raw `X-Hermes-Session-Id` (gap 3, second half).
- The 6 `test_compat_doctor_config` failures and other rows of `failures.tsv` (doctor is another audit's area).
- Kanban watcher notifications, restart auto-resume, Telegram QR setup, service managers: code read only, tests not run.
- Streaming TTS and think-block or fence handling in streamed previews against main's `stream_consumer*`.
- The full shard suite (forbidden). Totals here are only the focused files listed above.
- Whether `rw/model-httpx`'s 4 commits are fully superseded (HEAD's client is already on httpx + httpx-sse; I did not diff them).

## Open questions for the operator

1. Are the catalog-plugin ports of GitHub Copilot and Google Gemini OAuth required for v1.0 parity? They left main's core
   before `770108ef16`.
2. Is the gateway Webapp (browser-hosted Desktop) in scope, or retired with the web dashboard?
3. Is dropping slack-bolt (deps.md "ask"), the openai/anthropic SDKs (own wires), and azure-identity accepted? None of these
   has a recorded operator decision.
4. Codex app-server runtime: build it, or drop it with a REASONS row?
