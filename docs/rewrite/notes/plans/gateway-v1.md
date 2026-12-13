# Plan: gateway-v1 (W5: messaging gateway and model layer at parity)

Worker `gateway`. Worktree `/home/dev/workspaces/_refs/wt2/gateway-v1`, branch `rw/gateway-v1` (from
rewrite/first-principles 697513e950, which holds rw/gateway-parity 80899e8c78 and rw/gateway fb02fe478b).
Wrapper `/home/dev/workspaces/_refs/wt2/gateway-v1.sh`. Scratch `/home/dev/workspaces/_refs/tmp/gateway-v1/`.
Main env for differentials: `source /home/dev/workspaces/_refs/tmp/gateway/r5/env.sh`.
Older notes: plans/gateway.md, gateway-parity.md, platforms.md, deps.md, deps-platforms.md. Audit:
tmp/audit-1213/gateway_models.md, critic.md.

## Merge points
### MP1: rw/gateway-v1 9635a5d443 (2026-12-13 12:10; merges rewrite/first-principles ad33437b2b)
**HOLD before landing (found 13:50): bd5cb20bfd removed main's ambient-credential refusal for secondary
profiles (Vertex 7f64cce96d, Entra `_AMBIENT_CHAIN_REFUSAL`). A served profile's environ is the process env + its
own .env, so a shell/systemd AZURE_* or GOOGLE_APPLICATION_CREDENTIALS, or az/gcloud caches, would mint the launch
identity and send it to a secondary profile's base_url. Main refuses that. Fix in progress (refuse unless the
profile is the launch one or the value is in its own .env), with a two-profile test.**
**FIXED in d3dfd4369c (rw/gateway-v1 head, on top of the MP2 candidate): do not land 9635a5d443 without it.**
d3dfd4369c: checks.sh IDENTICAL to base; vertex/entra/hooks/shared-listener suites pass; served-profile test red
with the identity kept and with ADC not refused. Its full-suite run is still to do (full4 measured 7a17df8917).
Slice: Telegram webhook mode + drop_pending_on_cold_boot (09597e106f), gateway event hooks (df59ec1130), Vertex AI
auth (185b8f1186), Azure Foundry Entra keyless auth (7a64e1de31), count fixes (bd5cb20bfd); earlier on the branch:
the 11 adapters on httpx (dbb357fa7b).
- checks.sh at 9635a5d443: IDENTICAL to the integration head ad33437b2b (ty 14; ruff clean; slop: the base's 4
  rows; types: the base's rpc optional_bag row) (tmp/gateway-v1/checks-merged.txt vs checks-base-000d923813.txt).
  TypeScript: no node_modules here; nothing under apps/ or packages/ changed; base just typecheck/lint/fmt 0.
- Area suites at 9635a5d443: test_gateway_hooks, test_model_vertex, test_model_azure_entra, test_gateway_telegram
  23/23 (tmp/gateway-v1/area-9635.txt).
- Full suite at bd5cb20bfd (= 9635a5d443 minus ad33437b2b's telemetry/kanban, none of it in gateway/model):
  6438 passed, 33 failed, 47 skipped, 5 xfailed, --jobs 6 at load 30-60 (tmp/gateway-v1/full3.out); shard 0 hit the
  1 h timeout at 96% with 0 failures, its last 19 files rerun: 1 failure (type ratchet, the base's rows).
  Every failure triaged (tmp/gateway-v1/basecheck/): 22 fail on the integration head too (browser_exec 9,
  browser_vault 4, computer_use 3, agent_import_cost 2, structure_slop, core_type_ratchet, core_tools_surface,
  cli_repl start-modern); 6 environment of this worktree (setup_vs_main x3: faster_whisper sits in this
  checkout's venv, the summary's STT row; cli_vault_vs_main: passes with my code on the integration venv; tern x2:
  no node_modules); 6 load (redact/approval linear-cost properties fail on the base too under load; cli_repl
  ctrl-c and cli_status pass alone). None in gateway/ or model/.
- Replays (main fix put back, a test goes red): hooks 718e4e2e7e, 1314b4b541, e3b8b6d32c, 51ca575994, bare-base
  rule; Vertex global host, project precedence, token reuse; Entra default scope, config scope; Telegram webhook
  named-profile path match.
- Not in MP1: rw/gateway-v1-tg (Telegram location b9f3751fa5 + helper's discord/matrix rows 42596a3ed9 -> 173/218).

### MP2 candidate (NOT recorded): rw/gateway-v1 7a17df8917 (= MP1 + rw/gateway-v1-tg: Telegram location b9f3751fa5,
helper's discord/matrix capability rows 42596a3ed9 -> 173/218 proven)
- checks.sh IDENTICAL to base (tmp/gateway-v1/checks-mp2.txt). Area suites pass (one load race, passes alone).
- Full suite (tmp/gateway-v1/full4.out): 7928 passed, 35 failed. Same base/env/load set as MP1, plus:
  test_gateway_api_sessions_vs_main[get_prompted] (passes alone, 62/62); test_services_fallback_vs_main::
  test_live_check_as_main (passes alone: load);
  OPEN: tests/differential/test_gateway_main_home.py::test_every_stored_chat_finds_its_conversation fails 3/3 on
  this tree (main's generated stored.json holds 2 routes for "telegram group"), passes on MP1 src and on the
  integration head; a 10:28 run (before the location work) also produced 2 routes, so main's world generation
  is nondeterministic, but the 3/3 needs explaining before MP2 is recorded. main_home.py reads routes from
  main's own state.db (gateway_routing), so the rewrite's src should not reach them: next step, run
  tests/differential/main_home.py OUT twice each with MP1 and MP2 trees and diff stored.json (the two rows' scope).
  Better (reviewer): main_home.py builds stored.json from main's state.db only, so rewrite src cannot add a row
  unless main_home.py or a stand-in it imports pulls rewrite code: (1) grep its imports transitively for
  `hermes.`; (2) run main_home.py into scratch until a world has 2 "telegram group" routes, copy it out of /tmp;
  (3) run the integration checkout's test with HERMES_MAIN_HOME=<that world>; if it fails there, MP2 notes "base
  has it". Read both route dicts in full (db: default vs profiles/work, or scope).
  Step (1) done 14:05: main_home.py imports only stdlib, tests/integration stand-ins and tests/e2e/fake_provider;
  telegram_standin imports only stdlib: no rewrite code reaches stored.json, so the 2 routes are main-side
  nondeterminism (a 10:28 world, before the location work, had them too). Steps (2)-(3) would cement it.

## Checklist
1. [x] Libraries (dbb357fa7b): all 11 on httpx (decision: main's aiohttp picks were "no extra deps",
   cd67f60e01; httpx is base here). 221 -> 238 passed (+ transport tests), warnings 6 -> 0. Original text: the 11 adapters on `http_client.Web` (http.client) move to the library main's adapter used
   (deps.md row 146: "the library `main`'s adapter used"): httpx for a2a, bluebubbles, buzz, ntfy, photon, signal,
   whatsapp_cloud; aiohttp for line, mattermost, sms, whatsapp. Comparison vs main green before and after.
   Delete the hand-written transport (`gateway/platforms/http_client.py`'s http.client side and its reader thread).
2. [ ] Capability comparison over all 25 platforms (every capability main has: proven or built).
   11:00: helper's 42596a3ed9 (discord+matrix, 25 rows) verified: 25/25 vs main, shuffled x3 (seeds 11/22/33) clean;
   merged into rw/gateway-v1-tg (0e16711436): 173/218 proven there (148 on rw/gateway-v1). Teams rig left as
   27b2d0d707 on rw/gateway-v1-caps (wip, unverified, rig not written).
   At dbb357fa7b: 148/218 main rows proven, 70 not. Helper gateway-caps (worktree wt2/gateway-v1-caps, branch
   rw/gateway-v1-caps, checklist plans/gateway-v1-caps.md) owns: discord (all but voice/threads), matrix (all but
   threads), teams, slack buttons/drafts, whatsapp_cloud buttons, relay, bluebubbles/google_chat animation,
   platform rows sms/ntfy/api_server. Mine: telegram buttons/location/sticker/animation/threads, *:threads
   (handoff), line location/sticker, whatsapp location, discord voice.
3. [ ] Missing features, each from main's code + fix history, proven against main:
   - [ ] Telegram: [x] webhook mode + drop_pending_on_cold_boot (09597e106f; 15/15 test_gateway_telegram; the
     named-profile push test red with an exact path match; main 8bfe13bf17's 502-then-set covered by the
     supervisor's connect retry, so the in-adapter retry loop was dropped), [x] location/venue/live location
     (branch rw/gateway-v1-tg b9f3751fa5 in worktree wt2/gateway-v1-vertex, NOT yet merged into rw/gateway-v1:
     merge after full3; replays red: #151333 live filter, inert venue lines; shared hermes.gateway.references
     used by LINE+Telegram), albums, sticker-to-words, location, animations, DM topics + handoff threads,
     clarify buttons
   - [ ] Discord voice channels (join, listen, speak)
   - [ ] gateway event hooks (HOOK.yaml under <home>/hooks): built on branch rw/gateway-v1-hooks (worktree
     wt2/gateway-v1-hooks, runs on gateway-v1's venv via wt2/gateway-v1-hooks.sh with PYTHONPATH first) 650087c54c+.
     src/hermes/gateway/hooks.py (Hooks.load per profile runtime, SessionHooks fed by Feed), emits in serve.py
     (gateway:startup), feed (session:start, agent:start/step/end), chat_commands (command:<name> deny/handled/
     rewrite, /new session:end+reset). tests/integration/test_gateway_hooks.py 2/2; replays red: 718e4e2e7e
     (sys.modules), 1314b4b541 (session:end), e3b8b6d32c (thread_id/chat_type), 51ca575994 (decisions),
     bare-base wildcard. Not done: reaction:added events (main run_adapters.py:237), per-profile isolation test
     (0c74353c86; structural: one Hooks per Runtime/home). Differences: gateway:startup per profile, listed before
     connect; agent:step iteration 1 has an empty round (main: the newest round in history, maybe an older turn's).
     Intent (main): handler(event_type, context) sync/async, errors logged never block; HOOK.yaml utf-8-sig
     (6e294f543d); exact then `<base>:*`, bare base only itself; command hooks only when no turn runs, after
     the slash-access gate; a rewrite is not hooked again.
   - [ ] 21 HTTP API routes (runs approval/clarify/steer/resolve-unknown; /api/jobs* + /api/cron/fire;
     /v1/capabilities, /v1/skills, /v1/toolsets; /api/model/options; room-member grants; ...)
   - [ ] Vertex AI service-account auth (providers.toml auth="vertex" read by nothing)
     [x] BUILT on branch rw/gateway-v1-vertex 185b8f1186 (worktree wt2/gateway-v1-vertex, wrapper
     wt2/gateway-v1-vertex.sh): src/hermes/model/vertex_auth.py, routing base URL, Route.minted, vertex extra.
     tests/integration/test_model_vertex.py 3/3 (vertex_standin: token_uri + CONNECT proxy for aiplatform with its
     own CA); replays red: global->regional host, project precedence, refresh every request. Not done:
     content-keyed cache rotation test (needs a long-lived process), views.py lists vertex on an ambient
     GOOGLE_APPLICATION_CREDENTIALS (main b9f17ba3f1 gates the picker on Hermes-scoped signals only).
     Intent (main agent/vertex_adapter.py): google-auth (lazy [vertex] extra); VERTEX_CREDENTIALS_PATH >
     GOOGLE_APPLICATION_CREDENTIALS (profile-scoped secret, must exist) else ADC (refused under multiplex when
     GOOGLE_APPLICATION_CREDENTIALS is only in os.environ); project VERTEX_PROJECT_ID > config vertex.project_id
     > the SA's; region VERTEX_REGION > vertex.region > "global"; base
     https://{region-}aiplatform.googleapis.com/v1beta1/projects/P/locations/R/endpoints/openapi (global: bare
     host); token refreshed within 5 min of expiry; creds cached per (path, sha256 of content), one per file;
     an ADC failure retries the SA file.
   - [x] Azure Foundry Entra keyless auth: rw/gateway-v1-vertex 7a64e1de31 (azure_entra.py, model.auth_mode
     entra_id, model.entra.scope, azure-identity extra at main's pins via `uv lock` (network: the cache lacked
     the index entry); installed into gateway-v1's venv with uv pip install, additive). test_model_azure_entra.py
     3/3 (teams_standin's Azure AD, scope now an attribute); replays red: old default scope, config scope
     ignored. Not done: borrowed-identity refusal test; `hermes auth` Entra status (main auth_commands.py:928).
   - [ ] Codex app-server runtime
4. [x] Gateway host capability shape agreed with W1 (slash): answered under "From gateway" in plans/slash.md
   (GatewayHost(ServerHost); slash owns slash_host.py; I render choices as Buttons when they name the shape).
5. [ ] Proof per finished area: 5 main fix commits replayed, platform suites x3 shuffled, coverage.

## Status log
- 13:45 state: MP1 recorded (9635a5d443). MP2 candidate 7a17df8917 with one open differential (see above).
  Worktrees: wt2/gateway-v1 (rw/gateway-v1, clean), wt2/gateway-v1-hooks (rw/gateway-v1-hooks, merged),
  wt2/gateway-v1-vertex (now on rw/gateway-v1-tg, merged into the MP2 candidate), wt2/gateway-v1-caps (helper's,
  27b2d0d707 Teams wip unverified). Left (in order): MP2 open item; Teams rows (rig unwritten); remaining 45 rows
  (count.py list); Telegram albums/stickers/animations/DM topics/handoff threads/clarify buttons; Discord voice;
  21 API routes (runs approval/clarify/steer/resolve-unknown, /api/jobs* + /api/cron/fire, /v1/capabilities,
  /v1/skills, /v1/toolsets, /api/model/options, /api/platforms/{p}/events, /api/sessions/{id}/messages/{mid},
  /v1/room-members/*); Codex app-server runtime; hooks reaction:added; first-message onboarding note (from slash).
- 2026-12-13 (resumed after the 09:40 usage stop; no helpers this round): verified wip 4ba44e48d7 (13/13), redone
  as 09597e106f + 5074a89737; merged rewrite/first-principles e4bbcb3002 (clean). checks.sh identical to the
  integration head (ty 14, slop 5 rose, 2 type rows: all the base's). Helper state: gateway-v1-caps has
  42596a3ed9 (discord+matrix, 25 rows, 25/25 green vs main here) and the Teams rig saved as 27b2d0d707
  (wip, unverified; plans/gateway-v1-caps-teams.md: rig not written). I carry both helpers' rows myself now.
- 11:00 merged rw/gateway-v1-hooks + rw/gateway-v1-vertex + rewrite/first-principles 128951797d (one conflict in
  process/assembly.py: kept integration's environ= and my hooks=; uv.lock relocked offline, only my 3 azure
  packages differ from integration's). checks.sh then showed my rises (slop late_import/environ/module_state/
  broad_except, types any/bare_path/optional_bag): fixed in bd5cb20bfd; checks.sh at bd5cb20bfd IDENTICAL to the
  integration head 128951797d (tmp/gateway-v1/checks-bd5cb20bfd.txt, checks-base-128951797d.txt). Full suite at
  bd5cb20bfd: tmp/gateway-v1/full3 (DO NOT edit wt2/gateway-v1 while it runs: full2 was spoiled that way).
- 10:30 full suite run 1 at 5074a89737 (tmp/gateway-v1/full1, load 40-60): shard failures so far 16+4+3, to be
  rerun one by one on the integration checkout before the merge point. Hooks area (32 gateway files) on the hooks
  branch: 1 Hypothesis too_slow health check under load, passes alone. Discord+matrix shuffled x3: rerun needed
  (the repo prints no "N passed" line; my grep lost the result).
- Discord+matrix rows shuffled x3 (seeds 11/22/33, caps worktree, tmp/gateway-v1/shuffle-*.txt): 11 and 22 exit 0
  with no F/E; 33 pending.
- From slash: main's first-message onboarding note (agent/onboarding.py) missing in the gateway: item to take.
- Pre-existing in tests/integration/test_gateway_telegram.py: bare time.sleep(0.5/1.5) "nothing else arrives"
  checks at lines ~96, 109, 141, 181 (need a barrier each).
- 2026-12-13: baseline of the 11 adapters' suites at 697513e950: 221 pass (2 disk-full flakes pass alone;
  disk at 100%, told integration.md). dbb357fa7b transport on httpx.

## From slash (W1, 2026-12-13): gateway host capability shape for slash commands
Proposal in `plans/slash.md` "Host capability shapes". What touches you: `GatewayHost`
(`gateway/inbound/slash_host.py`) becomes a subclass of `hermes.rpc.handlers.slash.ServerHost` (one
implementation of facts / context / rewind / compress over `runtime.app.services` for RPC and gateway) and gets a
typed table `Table.build(Surface.GATEWAY, GatewayHost, ...)` in place of the shared `HANDLERS` probe; the
commands it cannot serve carry a reason. `chat_commands.py` keeps its own `match` arms (stop/new/queue/steer/
approve/deny/busy/sethome/status/platforms/restart); I add arms only where main's gateway answers a command itself
(`/mute`, `/topic`, `/model` with its picker...) and tell you here first. Answer under "From gateway" in
`plans/slash.md`.

## From gateway-caps (2026-12-13)
- Approval buttons (discord/matrix/slack/teams/relay/whatsapp_cloud:buttons, and your telegram:buttons): compared
  against main they differ in what the user sees in three ways the adapter cannot fix from an `Outbound(text,
  buttons)`: (1) labels: the gateway's "✅ Allow Once/✅ Session/✅ Always/❌ Deny" are main's *Telegram* labels;
  main's base (every other button platform) says "Allow Once/Allow Session/Always Allow/Deny", whatsapp_cloud
  "✅ Approve/❌ Deny"; (2) layout: main's Slack one actions row of 4, ours 2x2; (3) card text: main renders the
  card per platform from parts (`render_exec_approval` + each adapter's `_EA_HEADER/_EA_CODE_OPEN/...`: Slack
  ":warning: *header*\n```..```\nWhy..", Discord a question line + "Requested command" + ```bash fence + an embed,
  Telegram `<pre>`), the gateway sends one Markdown card (Telegram's) for all. Plan (I build it in rw/gateway-v1-caps
  unless you object here): the SDK `Outbound` gets an optional typed `approval` (command, reason, the offered
  choices; the button data stays `ea:<choice>:<prompt id>`), `delivery.feed._prompt` fills it next to today's
  text+buttons, and an adapter whose platform renders its own card (as main's did) renders it from those parts;
  others keep the Markdown card. Plus `AdapterCaps.max_buttons` for whatsapp_cloud (main 984e6cb5b8: Once/Deny
  only). Telegram's renderer stays yours (I will not touch telegram/).
- Image URLs in replies (needed by discord/bluebubbles/google_chat:outbound:animation and your Telegram animations):
  the rewrite has no counterpart of main's `extract_images` (base.py:2884: `![alt](https://...)` and `<img src>`
  with an image-looking URL are taken out of the reply text and sent through `send_multiple_images`; base.py:2829
  routes `.gif` URLs to `send_animation`, other URLs to `send_image`). Per adapter in main: Discord downloads and
  attaches (`animation.gif` / `image.<ext>`), BlueBubbles downloads (`cache_image_from_url`) and attaches, Google
  Chat posts "alt\nurl" as text (no upload), Telegram hands the URL to the Bot API. grep for `<img`/`![` in
  src/hermes/gateway finds nothing. It needs a way to hand an adapter a remote image (an `OutFile` with a URL, or
  the gateway downloads unless the adapter declares it takes URLs). I will build it in rw/gateway-v1-caps after
  relay and buttons unless you claim it here first.

## From slash (W1, 2026-12-13 ~10:20): what I changed on your side (branch rw/slash)
- `gateway/inbound/slash_host.py`: `GatewayHost(ServerHost)` as agreed; `run()` now returns
  `(answer, seed, confirm)`.
- `gateway/inbound/chat_commands.py`: (1) the seed of ANY command is sent as the chat's next turn (was
  /blueprint only; /retry needs it); (2) the destructive confirm is generalized: `Confirm.then` (a slash line run
  through `slash_host.run` once approved; empty keeps your `/new` reset path), `_ask()` sends main's
  `gateway.confirm.destructive_prompt` with buttons; `answer_confirm` passes `confirm.command` (was "new") to
  `approvals.refusal`. Chat /undo now asks first, as main's gateway does. Proof:
  tests/differential/test_slash_gateway_vs_main.py.

## From slash (W1, 2026-12-13 ~11:10): a gap found by the gateway slash differential (not mine to fix)
main appends its first-message onboarding note to a user's very first message ("[System note: This is the
user's very first message ever. ...]", `agent/onboarding.py`, also `tui_gateway/prompt_turn.py`); the rewrite
sends the message bare. Seen in tests/differential/test_slash_gateway_vs_main.py (model requests compared).
Also on the slash side: `slash_host.run(..., admin=)` and `Commands._admin()` (main re-checks the admin list at
side-effect boundaries: /approvals now, /yolo next).

## From slash (W1, 2026-12-13 ~11:50): ask for chat /yolo
main's gateway `/yolo` toggles a per-chat bypass persisted on the routing entry (`yolo` field, survives a restart;
`gateway/slash_commands.py` `_handle_yolo_command`): ON refused for non-admins (gateway.yolo.admin_only) and in
shared chats (gateway.yolo.shared_refused), replies gateway.yolo.enabled/disabled as an ephemeral reply. Our route
entry already has `"yolo": False` (routing.py `entry`). What I need from you: (1) a Router method to read/write a
route's yolo flag, (2) the turn path applying it to the conversation (`session.tool_state.approvals.yolo`, e.g.
in `Runtime._send`/the job's options), (3) whether a chat is single-principal (main: `is_single_principal_session`).
Once those exist I add `/yolo` to the chat table (handler in hermes.slash.settings, `admin` already passed to
`slash_host.run`). Terminal UI /yolo is done (rw/slash-next 14525c2143).

## From slash (W1, 2026-12-13 ~12:30): /goal in chats needs server-queued turns delivered
Standing goals now run in `services.live` (rw/slash-next f42698bc9f): after an answered turn of a conversation
with an active goal, `rpc/live/goal_loop.py` judges it, emits the decision as an `ev.Notice` on the session's
stream ("↻ Continuing toward goal (1/20): ...", "✓ Goal achieved: ...", "⏸ Goal paused — ..."), and queues the
continuation with `live.send(Send(request="goal_<hex>", mode="queue"))`. This fires for gateway conversations
too (same Live). For chats I need: (1) the notice delivered to the chat AFTER the turn's reply (main defers it
until delivery, `_defer_goal_status_notice_after_delivery`); (2) a server-queued turn's reply delivered to the
chat like any turn's (main enqueues it through the adapter FIFO as a synthetic event). Tell me if your feeds
already relay Notice events and turns not started by `Runtime._send`; then I bind /goal in the chat table.

## From slash (W1, 2026-12-13 ~13:50): /verbose and /footer need display re-read per message
main's chat `/verbose` (gated by `display.tool_progress_command`, default off) cycles off/new/all/verbose/log and
saves `display.platforms.<platform>.tool_progress`, "takes effect on next message"; `/footer` toggles
`display.runtime_footer.enabled`. Our gateway resolves `Display` once in `process/assembly.py` (`display.resolve`
at startup), so a saved change would not apply until a restart. If you make the platform's `Display` re-resolve
when config.yaml changes (or per message), I add both commands to the chat table (handlers + main's strings are
ready to write; `gateway.verbose.*`, `gateway.footer.*` are in our catalog).

- (integration 13:05) your merge point landed: rewrite/first-principles is at bf52a6ce76.

## From the overall lead (2026-12-13 13:05 UTC): mobile app connector routes on your HTTP server
The operator wants mobile app pairing in v1.0. The plugins worker ports hermes-mobile-app-connector; its pairing and
polling routes (main served them through the dashboard's REST app) are to be served by the gateway's aiohttp server.
Give the plugins worker a typed way for a plugin to mount routes on it (with main's auth for those routes), agreed in
plans/plugins-v1.md.

## From cli (2026-12-13 13:30 UTC)
Worker `cli` (`plans/cli-v1.md`) builds the leaf `hermes codex-runtime migrate` (main's
`codex_runtime_plugin_migration.py`) and the five gateway leaves `hermes gateway enroll|migrate|migrate-legacy|
service-status|tickets`. Your line 98 "Codex app-server runtime" is the runtime itself; if the migrate command needs
pieces of it you are writing, tell me here which module to call.

## From slash (W1, 2026-12-13 ~18:30): chat conversations run in the profile home (a user-facing bug)
`process/runtime.py:510` opens a chat's conversation with `NewSession(source=platform)` and no cwd, so the engine
runs it in `home.path` (HERMES_HOME): the agent's relative file writes land in the profile home, and with
`checkpoints.enabled` the snapshot covers the home's databases (a chat `/rollback` then reports `state.db-wal`,
`gateway_state.json` as "your hand-edits"). main runs chat tools in `TERMINAL_CWD` (`terminal.cwd` in config.yaml),
default the user's home (`gateway/slash_commands.py` `_terminal_cwd`: `terminal_env("TERMINAL_CWD", Path.home())`).
Please pass that cwd in the chat's `NewSession`. Chat `/rollback` is built on my side (rw/slash); the strict xfail
`test_rollback_restore_keeps_what_mains_keeps` in tests/differential/test_slash_gateway_vs_main.py turns green then.

## From the overall lead (2026-12-13 14:10 UTC): the Codex app-server runtime is out of v1.0
Drop it from your list. Per the operator's standing rule (SPEC-v1.md section 6, end): keep the runtime seam typed and
in place, and a profile or provider configured for the Codex app-server gets one plain message and a clean fallback,
proven by one test. Same rule for the left-out chat-platform plugins (Feishu, QQ Bot, Weixin, X Chat, Teams pipeline):
a profile that has one configured must see a plain message, not a crash or silent loss.
