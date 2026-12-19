# Plan: plugin-api (API 1 extensions for the seven in-scope ports)

Worker `plugin-api`. Worktree `/home/dev/workspaces/_refs/wt2/plugin-api`, branch `rw/plugin-api` (from
rewrite/first-principles 9442ebf908, which holds plugins' merge point 69c050dad8). Wrapper
`/home/dev/workspaces/_refs/wt2/plugin-api.sh`. Scratch `/home/dev/workspaces/_refs/tmp/plugin-api/`.
Brief: briefs/WORKER-v1.md + kickoff (2026-12-13 19:10). Requests answered: plans/plugins-v1.md "From ports (...)".
Port branches: rw/port-<name>; merge points of ports recorded in plans/ports.md.

## Progress (session 10, 2026-12-19 13:33-16:00 host clock; base rewrite/first-principles 3f8e17d5ec merged)
```
S7b-d provider API (names, status/sign_out, root_home, redirect, desktop card)    [##########] 100%  (MP7 + MP8)
Google port: google-ai-ultra (+ account replace, per-model efforts)              [##########] 100%
Default install of google + mobile connector (incl. profile create, desktop)     [##########] 100%  (MP9, MP12)
Google port: gemini API key (key order, Interactions, long decode, free tier,    [##########] 100%  (port MP
  fallback/aux/side tasks/doctor, refusal words, wire cells, REASONS)                         58a57ecc49)
S5 desktop plugin SDK (agent pages, ctx.rpc, onEvent done; toolMedia, workspace)  [######----]  60%  (MP15)
Coverage to 75% (google 75%, gemini port 75%; meet 51% (meet_bot 12); MP1 73%)    [#####-----]  50%
```
Session 10 (start 13:33 host clock): none of MP8-MP12 nor the port was in integration. MP13 (e5c0) + MP14 (7f87)
recorded (see Merge points).
- rw/port-google 1a16e3644d = 4c1da125ae + e5c0 merge (e2b9e9ede2: conflicts REASONS, oneshot.py, setup.py,
  plugins/__init__.py) + a8fe136481 (= MP14's API commit) + 7a171c1701 (Gemini refusals as main's: 400
  API_KEY_INVALID is auth, Google's words whole; 404 REASONS row) + 1a16e3644d (revoked-grant e2e reads stdout + log:
  cli-v1b's logging moved log lines off stderr; REASONS row; main's side probed: s8/probe-revoked.txt).
  Review item (1) effort pickers: NOT a bug: main's Desktop and /reasoning menus read only explicit_route_efforts
  (user per-model reasoning_efforts / local catalog; agent/reasoning_effort.py:302-330), not a provider's
  setup_reasoning_efforts, so main's Desktop offered gemini/Ultra the whole ladder too. Item (5) LEFT_CORE wire cells:
  main's cells are its core-era gemini transport (gemini-3-pro on generateContent), not main's plugin (Interactions
  for 3+): not comparable; test_plugins_google_wire_vs_main judges the port. Coverage now 75% branch
  (proof-gemini/coverage.txt). checks.sh at 1a16: clean, 1 base TS row (proof-google/checks-1a16.txt).
  Then 6f301c0ab7 + 58a57ecc49 (sign-in lead): port MP recorded at 58a5.
- rw/plugin-api: c6f8b17bcb S5d onEvent (MP15), 1c9defd00b + cf8ad6a451 catalog notice at update (MP16),
  1575da8e9d plugin sign-in lead (MP17).
NEXT (in order, session 11). FIRST: integration moved to c2d5d582d4 after 3f8e17d5ec: merge it into rw/plugin-api
and rw/port-google before the next merge point (plugins' e814d38808 touches SDK hooks/REFERENCE; gateway-platforms'
3868be4f3c moves agent/images.py: put the port's table=providers on its side_description call).
1. (done) port MP recorded (58a57ecc49), MP17 recorded. Open from the port review: does chat copy redact
   `Classified.said` / provider words as main's redact_sensitive_text did? (core-wide question: agent/failures.py
   model_error shows provider text unredacted for built-ins too). Also: the revoked-grant REASONS row cites scratch
   (tmp/plugin-api/s8/probe-revoked.txt): make that probe a case of tests/differential/test_plugins_google_ai_ultra_
   vs_main.py (status equal; main's turn is its catch-all; ours the sign-in lead; plus a 401 surviving a refresh to
   observe main's sign-in lead) and cite it instead.
2. (done) desktop-plugins.e2e control at 7f87: same failure at load ~55, so the prefs StoreBusy flake is base
   (desktop-v1's; main/shared-file.ts lock budget under load), not S5d.
3. S5 rest, for main's elevenlabs halves: host.openWorkspace (sound/music library tab), TOOL_MEDIA_RENDERER_AREA
   (a frame per card; fallback() to the built-in player), host.composer.submit/insertText, host.openSession,
   ctx.os.revealPath/writeClipboard; then port the halves (main src: _refs/repos/hermes-official-plugins/
   elevenlabs-{sound-effects,music}/src, esbuild per their package.json) onto ctx.rpc (+ [[rpc]] for sfx, music has
   tracks.list/get/audio) under plugins/<p>/desktop/ with a [[page]] row. onEvent (S5d) is done but
   `plugin.<id>.settings.changed` (main's halves listen for it) is emitted by nothing yet: emit it when the Desktop
   saves a plugin's settings (plugins.configure) and when the plugin's config changes on the server.
4. (done: MP16) shipping's catalog-pins notice.
5. meet_bot coverage (stand-in Meet page in real Chromium); MP1 modules 73%.
Session 9 commits (detail in each commit body):
- rw/plugin-api: b83a80c0ba setup/model differentials with main's lazy-install opt-out; 6c6b08daad REASONS default
  plugins; 52745f7fc5 + c5f9b7ff5b plugins.page + Desktop discovery of agent pages; 9114c69a0e ctx.rpc; cfe35fcf51,
  ba572c75bf default tests compare with the shipped defaults; b5ffe90194 [[provider]] account; 8ee8669c9b
  [[provider]] efforts; 60a68ffa16 + 36abb8e647 default pass at profile create (CLI + Desktop).
- rw/port-google: 0badf8eae5 core gemini tests moved to the port; 38a9eafedd aux side model + vision through the
  plugin; 2c24cceb83 side tasks outside a conversation (providers.ask/for_home); f7cb99efcd doctor aux row;
  ff3b2cfd5e free-tier refusal test; 5cca21e409 hermes model lists Gemini on a new home; ee7ca4c76b wire cells +
  REASONS/PORTING (OpenAI-compatible base refused, per-model gemini_api); c55fca00e3 account = google_sub;
  9596f2f5ea kanban_profiles without patching; ad4eb6b7c3 Ultra per-model efforts.
- S5 note: main's published desktop halves cannot draw tool-media cards in a frame as they are (their card takes
  `media.fallback` as a React node and reads bytes with ctx.rest): port the halves before exporting
  TOOL_MEDIA_RENDERER_AREA, or main's halves would draw broken cards.
- Meet coverage remeasured (proof-meet/coverage.txt; coverage-44.txt kept): 51% with coverage's sigterm=True and the
  upgrade e2e: node server 82, node cli 85, registry 96, cli 41; meet_bot 12. Without meet_bot ~73%.
- Seen once under load 60 (base, core/store owner): two `hermes -z` started together on one profile, one died with
  a traceback `sqlite3.OperationalError: database is locked` (test_an_expiring_credential_is_refreshed_once_
  across_processes; passed on rerun).

## Merge points (newest first)
- **MP17 (plugin sign-in lead + label): rw/plugin-api 1575da8e9d** (2026-12-19 ~15:55 host clock; = MP16 +
  1575da8e9d (= rw/port-google 6f301c0ab7); land in place of MP16, then the port). What a user can now do: a plugin
  provider a person signs in to (google-ai-ultra) whose sign-in is refused says "<label> rejected your sign-in ...
  Sign in again: `hermes auth add <id> --type oauth`." (main's accounts-tab lead) instead of "update your API key";
  a plugin provider is named by its [[provider]] label. Test: tests/e2e/test_plugins_provider_keys.py::test_a_refused_
  sign_in_says_to_sign_in_again_and_a_refused_key_to_update_it (red routed as keyed: replays/s10/result.txt R6);
  provider keys/accounts/signin/containment/rpc accounts: 26 pass; signin_attempt, prepare_messages, model_signin,
  model_fallback, plugins_upgrade (claude-subscription transport): all pass (the label change's only caller is
  agent/failures.model_error; main labels a plugin provider by display_name: models_catalog_static.py:442).
  checks.sh clean, 1 base TS row
  (runs/checks-1575.txt). Area: as MP16's (cf8a, below; this commit touches agent/failures.label and the plugin
  row's auth only). Full suite: pending.
- **MP16 (update names catalog plugins behind): rw/plugin-api cf8ad6a451** (2026-12-19 ~14:58 host clock; = MP15 +
  1c9defd00b + cf8ad6a451; land in place of MP15). What a user can now do: `hermes update` tells, per profile, which
  catalog-installed plugins the new catalog moved past and the command that applies them (main's
  report_catalog_updates_after_hermes_update; an install held with --ref is not named; nothing fetched). Shipping's
  routed item; main's live-catalog cache invalidation has no counterpart (in-tree catalog). REASONS row (main's line
  also offered auto-update, not in this build). Test: tests/e2e/test_plugins_defaults.py::test_the_updates_step_names_
  the_catalog_installs_the_new_catalog_moved_past (red with held_with_ref dropped: replays/s10/result.txt R5);
  test_plugins_prepared, test_services_update_run, test_plugins_defaults all pass. checks.sh clean, 1 base TS row
  (runs/checks-mp16.txt). Area at cf8a (same files as MP13): base reds only (setup x3, terminal-ui, left_out memory
  x7, completion bash x2) + bubblewrap home-policy x2 failed/1 error at load ~60, all 9 pass rerun alone
  (runs/area-cf8a.txt: 1384 passed, 15 failed, 1 error, all of them those; runs/bwrap-rerun-cf8a.txt; integration
  logged the same load class). Note: 1575da8e9d was cherry-picked into the worktree while shard 0 of this area ran;
  shard 0 had no failure. Full suite: pending.
- **MP15 (S5d ctx.onEvent): rw/plugin-api c6f8b17bcb** (2026-12-19 ~14:50 host clock; = MP14 + c6f8b17bcb; land in
  place of MP14). What a user can now do: a desktop plugin (an agent plugin's desktop half from the connected Hermes,
  or main's copied half on disk) hears `tool.complete` when one of its own plugin's tools ends in a conversation open
  in the window (main's payload: tool_id, name, args, duration_s; + ok) and the events its plugin sent
  (`plugin.<id>.<event>`); no other plugin's tools or events (main gave every plugin the whole stream). This is what
  main's elevenlabs halves use to refresh their library. Tests: apps/desktop/src/tests/property/plugin-events.test.ts
  (4: a real WireClient following a stand-in conversation; tools carried by connectedPlugins/merged; ownership; only
  the owning running frame), plugin-pages.test.ts. Replays red: replays/s10/result.txt R3 (ownership dropped: 2
  fail), R4 (delivery dropped: 1 fail). Renderer property suite 443 pass (runs/desktop-prop-c6f8.txt). checks.sh
  clean, 1 base TS row (runs/checks-c6f8.txt). desktop-plugins.e2e at c6f8: 5 pass, 1 fail twice at load ~54 =
  "registers isolated live views ... restores" in its second app launch (StoreBusy on ui-preferences.json, then a
  timeout): the load flake integration logged at afaa4c6fb6/b7ff34b396 (desktop-v1.md, 12-14 23:45: fails in the
  full set under load, passes alone); 6/0 at e5c0 at load ~40 (runs/e2e-plugins-c6f8*.txt). Control (apps/desktop/src at
  7f878cf39e, without S5d, rebuilt, same file, load ~55): the same test fails the same way (StoreBusy, "timed out
  waiting for persisted consent") (runs/e2e-plugins-control-7f87.txt): the load flake, not S5d.
  Full suite: pending.
- **MP14 (ProviderError as_is): rw/plugin-api 7f878cf39e** (2026-12-19 ~14:10; = MP13 + 7f878cf39e; land in place
  of MP13). What a user can now do: a plugin provider's own one-line account of a failure (status, the upstream's
  words, the fix) is shown whole after "Provider said:" (main's GeminiAPIError summary, 1,000 characters) instead of
  "HTTP <status>: " + 300 characters. Test: tests/e2e/test_plugins_provider_keys.py::test_a_transports_own_account_
  of_a_failure_is_shown_as_written (red with the old summary: replays/s10/result.txt R1). Provider e2e/containment/
  fallback files: all pass. checks.sh at 7f87: clean, just types 1 row = base's (runs/checks-7f87.txt). Full suite:
  pending.
- **MP13 (MP8-MP12 on today's integration): rw/plugin-api e5c0f521b9** (2026-12-19 ~14:05; = ba572c75bf + integration
  3f8e17d5ec; supersedes MP8, MP9, MP10, MP11, MP12, none of which landed). One conflict: contract.ts (regenerated,
  --check 0). checks.sh: clean, just types 1 row = base's (renderer casts 45>42, apps/desktop/src/app/services.ts:332
  is desktop-ui's) (runs/checks-e5c0.txt). Electron: apps/desktop/src/tests/e2e/desktop-plugins.e2e.test.ts 6 pass,
  0 fail (runs/e2e-plugins-e5c0.txt): the MP10/MP12 Electron caveat is gone. Area (all test_plugin* + 23 provider,
  auth, setup, profile, rpc, kanban, cli files): 1384 passed, 13 failed, all base at 3f8e17d5ec (reproduced on a
  detached checkout of it, tmp/plugin-api/basewt): setup differential x3 (tool categories, known), terminal-ui (no
  TUI bundle, known), test_plugins_left_out memory x7 (cli-v1b's logging sends the left-out memory notice to
  agent.log only), completion bash x2 (`update --migrate-configs` not in the golden) (runs/area-e5c0.txt).
  Full suite: pending. Told integration (integration.md 14:05).
- **Port MP (gemini API key on the google port): rw/port-google 085f0b7606** (HOLD lifted; = 58a57ecc49 + a docstring
  reflow; checks.sh at 085f: clean, 1 base TS row, proof-google/checks-085f.txt) (2026-12-19 ~15:20 host
  clock; supersedes port candidates ad4eb6b7c3/4c1da125ae and port MPs 1cb72bcb14/f00865d9ff). Contains rw/plugin-api
  c6f8b17bcb (MP15) + 6f301c0ab7 (API: a plugin provider's refused sign-in says to sign in again, its own label; to be
  cherry-picked into rw/plugin-api: MP17 1575da8e9d). Land MP17, then this. What a user can now do:
  a profile whose model is gemini (main's google plugin, installed by default) chats through the port with main's key
  order (GOOGLE_API_KEY first), Interactions for Gemini 3+ / generateContent for 2.x and `gemini_api`, the long
  decode budget at xhigh+, signed tool-call round trips; fallback_providers gemini/google, auxiliary.*.provider:
  gemini (side model gemini-3.6-flash), vision, kanban triage, bot routing, profile descriptions and doctor's aux row
  reach it; `hermes model` lists it on a new home, refuses a free-tier key in main's words and offers Ultra's
  per-model levels; a second Ultra sign-in to the same account replaces its row; Google's refusals read as main's (a
  rejected key is a key problem, Google's whole one-liner with its fix after "Provider said:"; 404 and a revoked Ultra
  grant: REASONS rows); an OpenAI-compatible GEMINI_BASE_URL is refused plainly. Evidence: final 30-file list on
  d22a0a0b5b (= 1a16 + MP15, Python identical to 1a16): 699 passed, 3 failed = test_services_setup_vs_main base three
  (proof-google/final-d22a.txt); the files the merge hand-resolved (history-missing, retitle-skills, auth vs main):
  23 pass (proof-google/merged-files-d22a.txt); after 6f301c0ab7/58a57ecc49: every test_plugins_google* + provider
  keys/accounts/signin + auth vs main at 58a5: 103 passed, 0 failed (proof-google/final-58a5.txt). Coverage 75%
  branch (proof-gemini/coverage.txt, at 1a16). Shuffled x3 at 1a16 (58 tests): all pass, 0 threads, 0 pids
  (proof-gemini/summary.txt). checks.sh at 1a16: clean, 1 base TS row (proof-google/checks-1a16.txt). Replays:
  S8 8/8 (replays/s8/result.txt), vision, model default; s10 R1 (as_is), R2 (400 key) red (replays/s10/result.txt).
  Review items closed: (1) effort pickers = main's behaviour (see Session 10), (5) LEFT_CORE cells not comparable.
  Open, non-blocking: main redacts the 1,000 characters it shows (redact_sensitive_text); `said` is shown as the
  plugin wrote it: check whether agent.failures' text is redacted on its way to chat surfaces.
- **MP12 (defaults at profile create, efforts, test fixes): rw/plugin-api ba572c75bf** (= MP11 + 8ee8669c9b
  [[provider]] efforts, 60a68ffa16 + 36abb8e647 default pass at profile create (CLI, Desktop), ba572c75bf tests compare
  with the shipped defaults; land in place of MP10/MP11, same Electron E2E caveat as MP10). checks.sh clean, just types
  = base's 3 rows (runs/checks-ba57.txt). Area at ba57 (plugins + extras + profile differential + rpc/kanban profiles +
  setup differential): 1436 passed, 4 failed = setup differential base three + terminal-ui (no TUI bundle)
  (runs/area-ba57/). Replays: efforts red (replays/s5b/efforts.txt), rpc profile red
  (replays/s5b/rpc-profile.txt). Full suite: pending.
- **MP11 (account replace + defaults test fix): rw/plugin-api b5ffe90194** (2026-12-19 ~10:35; = MP10 9114c69a0e +
  cfe35fcf51 + b5ffe90194; land in place of MP10, same E2E caveat). What a user can now do: signing in again to
  the same account of a plugin provider replaces its row instead of piling up duplicates (`[[provider]] account`,
  main's google replace-by-sub). Tests: tests/e2e/test_plugins_signin.py::test_a_new_sign_in_to_the_same_account_
  replaces_its_row (red without: replays/s5b/account.txt); test_plugins_defaults_vs_main now gives main's home every
  shipped default (was red with google shipped). Checks at b5ff: checks.sh clean, just types = base's 3 rows
  (runs/checks-b5ff.txt); manifest/sdk/provider/signin/accounts/auth-differential/defaults-differential suites all
  pass (runs/sub-b5ff.txt). Full suite: pending.
- **MP10 (S5b agent plugin desktop pages + S5c ctx.rpc): rw/plugin-api 9114c69a0e** (2026-12-19 ~10:55; = MP9
  6c6b08daad + 3 commits; base d2b7a2f0f0). What a user can now do: an enabled plugin's desktop half
  (`[[page]] surface = "desktop"`) is offered on the Desktop from whichever Hermes it is connected to, local or
  remote (main: only a copy from the local home), behind the same approve-this-digest consent as a desktop-plugins/
  module (a local copy of the same id wins: main's copied half of an upgraded home keeps loading); and a desktop
  half can call its own plugin's [[rpc]] methods with ctx.rpc. Commits: 52745f7fc5 (RPC plugins.page +
  PluginInfo.desktop_page, contract.ts regenerated), c5f9b7ff5b (Desktop discovery/runtime), 9114c69a0e (ctx.rpc).
  Tests: tests/integration/test_rpc_plugins.py::test_an_enabled_plugins_desktop_page_comes_from_the_connected_hermes;
  apps/desktop/src/tests/property/plugin-pages.test.ts (4, real WireClient). Replays 5/5 red (replays/s5b/result.txt:
  server digest trusted, disabled plugins asked for, page wins over disk copy, answer to a stale frame, frame names
  the plugin). Checks at 9114: checks.sh clean, just types = the base's 3 rows (runs/checks-9114.txt). rpc suites
  (plugins, limits, provider accounts, contract, desktop rpc, command pick): all pass (runs/rpc-9114.txt); renderer
  property tests 424 pass. NOT run: apps/desktop/src/tests/e2e/desktop-plugins.e2e.test.ts (frame.tsx changed for
  ctx.rpc; Electron busy with other workers, 8 processes): run it before landing; if red, land without 9114c69a0e.
  Full suite: pending (LEAD-1215 #1).
- **MP9 (S9 default plugins + S8a provider keys/check_key/base_url): rw/plugin-api 6c6b08daad** (2026-12-19 ~09:45;
  base integration d2b7a2f0f0, unchanged since 15-12). Land after MP8 (17ab8d5f8e, contained). Port MP for gemini
  (rw/port-google) follows separately. What a user can now do: every home gets the catalog's shipped defaults
  (google, hermes-mobile-app-connector) enabled once at its first start / before an interactive `hermes setup` /
  `hermes model` / for every profile in `hermes update`, as main's installer did, and a user's removal or disable
  sticks (main's records honoured; HERMES_DISABLE_LAZY_INSTALLS / security.allow_lazy_installs: false opt out);
  a plugin provider can be keyed by API key variables (`[[provider]] keys`, first set wins; `hermes auth add`
  asks for a key), check a key in setup (`check_key`: main's free-tier refusal), and name its endpoint
  (`base_url`/`base_url_env`, `ProviderCall.base_url`; keys stored for it bind to it). Commits: 76e1e14a31,
  9cc3cc058e, b50f64d0ea, e9a906e058, 3a968f14a4 (S9); 9f2721c0b7, a8f0ab7d56, 8f07883eb8 (S8a); b83a80c0ba
  (setup/model differentials run both sides with main's lazy-install opt-out: main's records were made offline,
  so main's pass installed nothing); 6c6b08daad (REASONS row). Tests: tests/e2e/test_plugins_defaults.py (6),
  tests/e2e/test_plugins_provider_keys.py (4), test_services_setup_flow check_key case. Replays: S9 8/8 red
  (replays/s9), keys/check_key 4/4 red (replays/s8a), base_url 3/3 red (replays/s8a-base/result.txt). Checks at
  b83a80c0ba: checks.sh clean; `just types` 3 rows over = the base's (LEAD-1219 #3: renderer casts/record/jsonParse,
  desktop/panels), none mine (runs/checks-b83a.txt). Area at b83a (all test_plugin* + rpc plugin/provider, model
  signin/credentials/fallback, auth CLI, cli table/entry, import cost, setup flow, update, model/auth/credentials
  differentials, services_model differential): 1087 passed, 1 failed = known terminal-ui (no TUI bundle), 1 teardown
  error = main's launcher bootstrap left under load 55 in test_plugins_bubblewrap_vs_main[hidden-dot-entry] (rerun of
  that file alone: all pass, runs/area-b83a-rerun.txt). test_services_model_vs_main 0 failed; test_services_setup_vs_main
  4 failed = the base's known four (plans/telemetry.md: tool-category count from extras). Coverage (proof-s9/coverage.txt,
  e2e subprocesses measured): defaults.py 94% branch. Shuffled single-process x3 (defaults + provider keys, 10
  tests): all pass, 0 threads, 0 leftover pids (proof-s9/summary.txt). Full suite: pending (both slots busy since
  08:41; LEAD-1215 #1).
- **MP8 (gemini hint, blocks MP7's landing): rw/plugin-api 17ab8d5f8e** + **Port MP: rw/port-google 1cb72bcb14**
  (2026-12-15 ~02:45; base integration d2b7a2f0f0 merged in 2c1a5ab207). Land rw/plugin-api 17ab8d5f8e (contains
  MP7 4597b7a020), then rw/port-google 1cb72bcb14 (contains f00865d9ff + 17ab + a PORTING fix). Fixes integration's
  23:25 finding: `hermes auth add gemini` (and google, google-gemini, google-ai-studio, google-ai-ultra, solstice...)
  says main's words while no plugin serves it: "Unknown provider 'gemini'. Google (Gemini & Google AI Ultra) moved
  out of core into the 'google' plugin: install it with `hermes plugins install google`." (google* spellings keyed
  as gemini, as main's _PROVIDER_ALIASES). Test: tests/differential/test_model_auth_vs_main.py [empty] (+3 commands:
  auth add google, google-ai-ultra, solstice): 13/13 pass. Replays 3/3 red (replays/mp8/result.txt: S7b label,
  gemini spellings dropped, google not keyed as gemini). checks.sh 17ab: all clean incl. TS (runs/checks-17ab.txt);
  port 1cb72bcb14: checks clean incl. TS (proof-google/checks-1cb7.txt), google e2e/differential/wire + auth
  differential + provider accounts: 40 passed (proof-google/final-1cb7.txt). Area run on 17ab (runs/area-17ab.txt):
  NOT clean evidence: S9 was edited into the same worktree while it ran; its one failure (test_cli_entry "writes
  nothing" [--run-budget]) was S9's and is fixed in b50f64d0ea. Full suite: pending (LEAD #1).
  KNOWN OPEN (S8): with the google plugin enabled main asks for a Gemini key; here the hint still says "install
  google". After S9 (google enabled in every home) that is what most users would see, so S8 is next.
- **MP7 (S7b-d + SignIn.plugin + row shape + S5a): rw/plugin-api 4597b7a020** + **Port MP: rw/port-google
  f00865d9ff** (2026-12-14 ~20:30; base integration 87288d4c0f, unchanged since). Land rw/plugin-api 4597b7a020, then
  rw/port-google f00865d9ff (its src/sdk/apps equal 4597b7a020; adds plugins/google, its tests, packaging rows).
  **Before landing: run apps/desktop/src/tests/e2e/desktop-plugins.e2e.test.ts** (S5a 8fb6a93330 changed the plugin
  frame and adds a case loading main's published plugin.js; never run: 12-20 electron processes of other workers all
  session). If it is red, land without 8fb6a93330 (revert it) and tell me.
  rw/plugin-api: 9cf7707730 provider `names`, own `status`/`sign_out` for `hermes auth status|logout|disconnect`,
  `SignIn.redirect` (loopback; paste over SSH or with no graphical browser), `Credential.id`, `plugin.root_home`,
  LEFT_CORE no longer lists gemini; 58a7730df1 desktop Accounts card for plugin providers; d3d26581cd `SignIn.plugin`;
  4597b7a020 a plugin provider's rows are stored in main's PooledCredential shape (top-level fields,
  expires_at_ms), so main runs on a home this build signed in; 8fb6a93330 S5a (below). What a user can now do: an
  upgraded home with main's google plugin signs in to the Google AI Ultra plan (`hermes auth add google-ai-ultra` or
  the desktop card), chats on it (also as `solstice`), refreshes with main's DPoP key, and status/logout/disconnect
  say main's words; a home main signed in to keeps working here, and main keeps working on a home signed in here.
  Checks at 4597b7a020: checks.sh all clean incl. TS (runs/checks-4597.txt). Area at 4597b7a020 (56 files: all
  test_plugin*, rpc plugins/providers, model signin/credentials/fallback, auth CLI, cli table/entry, import cost,
  setup flow, + differential cli_entry and model_credentials vs main): 843 passed, 1 failed = known terminal-ui (no
  TUI bundle), 9 skipped (runs/area2-4597.txt; counted from the progress lines). The earlier 86-file area run was
  stopped at 18% (load ~55); its one F was this same terminal-ui case (rerun with -rf: runs/diffs-d3d2.txt).
  Port at f00865d9ff: checks.sh clean, TS = 4597b7a020's tree (proof-google/checks-f008.txt); plugin area with
  plugins/google present (all test_plugin* except other ports' own files, rpc plugins, cli table, google tests):
  739 passed, 1 failed = terminal-ui, 1 skipped (proof-google/area-f008.txt). Google tests: e2e 14 (stand-in Google
  over an HTTPS proxy, bearer checked), differential vs main 6 (upgrade both ways, sign-in shape, sign-out x3),
  wire corpus vs main 1 (~500 cases). Coverage 75% branch (proof-google/coverage.txt: port modules +
  plugins/signin.py; 14 functions nothing in the port calls were removed from main's modules, PORTING.md lists
  them; model/credentials/signin.py, where SignInUI.redirect lives, is not in the measure). Shuffled single-process
  x3 (21 tests): all pass, 0 threads, 0 leftover pids (proof-google/summary.txt). Replays: S7b-d 7/7 red (replays/s7bd/result.txt); google 5 main
  fixes (73123e8263, d44fb03bb7, dbb3088d82, e448e5f10e, 5c3421082d) + 2 port behaviours red
  (replays/google/result.txt). Full suite: not run.
- **MP6 = MP4 (S6) + MP5 (S7a) at today's integration: rw/plugin-api 795e728d45** + **Port MP: rw/port-google-meet
  10d2bf1e53** (2026-12-14 ~14:45). SUPERSEDES the MP4/MP5 heads below (same slices, review fixes, integration
  fea2c64632 merged, which already holds MP2, MP3, the meet port 490c6e8808 and the API head dde80c2fdf). Land
  rw/plugin-api 795e728d45, then rw/port-google-meet 10d2bf1e53 (= 795e728d45 + one test file,
  tests/e2e/test_plugins_google_meet_upgrade.py). Review fixes since 43cce52dc6/016f53b1fa: every start asks
  has_any(home) first; a home with an ownership marker is left to its backend (as config upgrade/gateway do; test);
  S7a write-back never overwrites Hermes' row fields and is tested with a rotating refresh token; the update step's
  timeout note corrected (applies once output ends, like the install's). Checks on 795e728d45: checks.sh all clean
  incl. TS (runs/checks-795e.txt); on 10d2bf1e53 clean, no TS there (proof-meet/checks-10d2.txt). Area on
  795e728d45 (plugins, exec, update, cli table/entry, import cost, acp, model credentials, auth CLI; 916): 909
  passed, only the known terminal-ui. Meet integration + differential + upgrade at 10d2bf1e53: 14 pass
  (proof-meet/final-10d2.txt). Replays at 795e728d45: S6 8 of 8 red (replays/s6/result.txt), S7a 4 of 4 red
  (replays/s7/result.txt). Coverage prepared.py 86% and shuffled x3 clean were measured at 43cce52dc6 (proof-s6/;
  the code since: guards and one filter). NOT exercised: the bridge-from-main call (services' sandbox). Full suite:
  queued 14:40 on 10d2bf1e53 (proof-meet/full.txt, results tmp/plugin-api/full-meet; the 13:05 waiter on the stale
  cad62310a4 was killed before it got a slot).
- **MP5 (S7a): rw/plugin-api 016f53b1fa** (2026-12-14 ~14:10) = MP4 (43cce52dc6) + S7a: a sign-in the previous
  Hermes' plugin stored (pool row with expires_at_ms and its own fields at the top level, main's
  PooledCredential.to_dict) is refreshed when due; the plugin gets those fields as Credential.extra; the row is
  written back in main's shape with its source kept. What a user can now do: an upgraded plugin sign-in (main's
  google-ai-ultra once its port lands) keeps working past its first access-token expiry instead of dying. Checks:
  checks.sh all clean incl. TS (runs/checks-016f.txt). Test: tests/e2e/test_plugins_signin.py::test_a_sign_in_the_
  previous_hermes_stored_is_refreshed_and_keeps_its_shape. Replays 4 of 4 red (replays/s7/result.txt: no
  expires_at_ms, no top-level extra, written back as plugin_extra, source replaced). Area (plugins, exec, update,
  cli, acp, model credentials, auth CLI; 915): 908 passed, only the known terminal-ui (runs/area-016f.txt).
  Not measured for this small slice: coverage, shuffled runs, full suite.
- **MP4 (S6): rw/plugin-api 43cce52dc6** + **Port MP: rw/port-google-meet cad62310a4** (2026-12-14 ~13:40;
  re-points the meet MP 490c6e8808). rw/plugin-api 43cce52dc6 = dde80c2fdf (API head on integration 271bfe5017,
  below) + S6. Land 43cce52dc6, then the meet port (cad62310a4 holds S6 up to 5baa15b35d; 43cce52dc6 merges into it
  cleanly: only plugin-api files moved since). S6: enabled plugins' Python packages prepared without a person's
  step (plugins/installation/prepared.py): by `hermes update` (the NEW launcher's hidden `hermes update
  --prepare-plugins` with HERMES_HOME = the updated home, after it answers, before the gateway restart; receipt step
  plugin_dependencies; a failure is a warning) and at the start of hermes/chat/-z, the gateway (launch + each served
  profile) and `hermes acp`, never in a turn. Failures recorded in <profile>/environments/plugin-preparation.json,
  retried on main's launch schedule (venv_sync completion_retry_state: a terminal start at once, then 15 min, max 6;
  a gateway/acp start never at once: main #145470; fresh when sys.prefix/Python/pins change); the fast path also
  keys on each side environment as selected (a removed one is prepared again). Never moved to plugins.disabled
  (decision vs main's plugin_eviction, which parked a misfit so its one shared venv could build). `plugins list`
  says why it does not load; `plugins enable` on an enabled-but-unprepared plugin now prepares it (it said "already
  enabled": the activation error's own hint did nothing). The same call was added to bridge.py (the first update
  from main) but is NOT exercised: the bridge differential needs services' sandbox, not run (asked in shipping.md).
  What a user can now do: an upgraded profile with main's google_meet (or any enabled plugin with pins) works at its
  first start or right after `hermes update`, no command. Real playwright==1.64.0 from PyPI prepared that way on a
  scratch home, `hermes meet setup` then sees it (proof-meet/real-playwright.txt); the tests use a stand-in wheel.
  Checks on 43cce52dc6: checks.sh all clean incl. TS (runs/checks-43cc.txt). Area (all test_plugin*, exec, update,
  cli table/entry, import cost, acp; 879): 872 passed, only the known terminal-ui (runs/area-43cc.txt). Tests:
  tests/e2e/test_plugins_prepared.py (6), test_services_update_run (+1: order and home of the step), meet
  tests/e2e/test_plugins_google_meet_upgrade.py; meet integration + differential + upgrade pass at cad62310a4
  (proof-meet/final-cad6.txt); checks on cad62310a4 clean (proof-meet/checks-final.txt, no TS there). Replays 8 of
  8 red at eb8660d13e (replays/s6/result.txt: no start hook, enable no-op, no backoff, inputs ignored, no re-check
  under the lock, one profile, gateway retries at once, side environments ignored). Coverage prepared.py 86% branch
  at 43cce52dc6 (proof-s6/coverage.txt). Shuffled single-process x3 at 43cce52dc6 (6 tests + the update step):
  all pass, 0 threads, 0 leftover pids (proof-s6/summary.txt). Full suite: queued on
  cad62310a4 since 13:05, no slot yet (proof-meet/full.txt; results tmp/plugin-api/full-meet).
- **API head on today's integration: rw/plugin-api dde80c2fdf** (2026-12-14 12:40). = f852a67608 (everything of MP2
  and MP3's API) merged with integration 271bfe5017; conflicts resolved: agent/setup.py imports (bots' message/roster
  with the terminal policy), ToolContext (tokens' result budget with the plugin terminals/pages rows). Land this in
  place of the API parts of MP2/MP3 (the ports' branches still carry the older merge; they are re-pointed once after
  S6). Checks: checks.sh clean (runs/checks-dde8.txt: ty/ruff/boundaries/patterns clean, 0 slop or type rows over;
  just typecheck/lint 0 after `just install` (runs/ts-*-dde8.txt), fmt-check 0). Area (all test_plugin* + exec):
  347 passed, 1 failed = the known terminal-ui (no TUI bundle in this worktree) (runs/area-dde8.txt). Full suite: not run.
- **Port MP: rw/port-google-meet 490c6e8808** (2026-12-14 ~11:30). Contains rw/plugin-api e22d2e807a (MP3's API:
  land MP3 first or with it; python_child/install_program came with MP2). The Google Meet port (plugins/google-meet:
  5 tools with main's schemas, `hermes meet` setup/install/auth/join/status/transcript/say/stop/node, session.end
  leaving the call, main's bot/audio bridge/realtime client/remote node). What a user can now do: an upgraded
  profile with main's google-meet joins, transcribes, speaks and leaves as before, keeps its sign-in, nodes and a
  running call; a node host and a gateway of different builds work together. Decision (PORTING.md): an interactive
  conversation's end leaves the call; a -z or cron run hands it over (main finalized neither). Checks: checks.sh on
  83abd95690 clean (proof-meet/checks-83ab.txt; TS not checkable in that tree: `git diff --stat 8f2ad1f619
  490c6e8808` over *.ts/*.tsx/*.js/package.json/apps/packages is empty, so its TS is MP3's, checked there), slop/ruff
  rechecked at 490c6e8808 (test-only since). Differential vs main (8: no meeting + refused joins, recorded meeting
  both modes, reused pid, join env + hand-over, meet CLI incl. registry/sign-in 0600, node host of each build x
  gateway of each build), integration 5, e2e python_child. Replays: 5 of main's fixes red (588ec723d4, 1c36c6fa27,
  pid-reuse guard, 99533f70b1, b6fa7cd951) + the hand-over decision red twice (replays/meet/result.txt). Shuffled
  single-process x3 (17 tests): all pass, 0 threads, 0 pids (proof-meet/summary.txt). Branch coverage 44% against
  75% (proof-meet/coverage.txt): meetings 88, tools 80, hooks 80, node registry 78, client 69, jsonfile 73; low:
  meet_bot 12 (main's Playwright driver: needs a browser; the stand-in stops at import), node server 20 (runs in a
  node-host subprocess ended by SIGTERM, so its coverage is not saved), cli 29 (setup/install/auth paths). Area (300):
  only terminal-ui. Not built: S6 (pins prepared at update/first start): an upgraded profile with google-meet
  enabled sees "needs playwright==1.64.0 ... run `hermes plugins enable google-meet`" until it runs that (0 of 4
  fixture homes use google-meet). Full suite: not run for this point.
- **MP3 + Port MP: rw/port-camofox 8f2ad1f619** (2026-12-14 ~11:00). Contains rw/plugin-api e22d2e807a = integration
  e0b0476329 + MP2 + `[[platform]] enabled/home_env/home` (ddb7daa6e8), `plugin.sessions.record` (1261ce8644),
  mains_gateway `keep`, the exec-contract merge (SDK ExitUnseen/EXIT_UNSEEN; core Job = SDK Job + tree). Plus the
  Camofox port (plugins/camofox: 11 tools, the vault on the Camofox tab through the browser_page family, settings
  at main's browser.camofox.* / CAMOFOX_* locations, managed persistence reaching the same Camofox profile, cron
  identity, `hermes camofox setup|status|signed-in|identity`). What a user can now do: an upgraded profile with
  main's camofox plugin browses through its Camofox server as before (same requests, same profile, vault fills on
  the Camofox tab). Checks at 8f2ad1f619: checks.sh all clean (proof-camofox/checks-8f2a.txt); the port's tests
  (37: integration, differential, CLI differential, browser API, vault) pass at this head (final-8f2a.txt).
  At 60074988de (same port code, older base): shuffled single-process x3 (36 tests) all pass, 0 leftover pids;
  the 11 `hermes-plugin-hooks` threads alive at session end are the per-home shared Plugins, closed at atexit
  (count 0 with SHARED.close_all() at session finish: camofox/threads-closeall.txt). Branch coverage 81% (tools
  81, client 81, policy 82, vault 80, cli 74, bindings/pages 82, complete 76, vault/page 86). Replays 7 of 7 red
  (replays/camofox/result.txt). Area (all test_plugin* + browser vault/exec, 335 tests): only the known
  terminal-ui (no TUI bundle in this worktree). rw/plugin-api e22d2e807a area + exec suites (352): only
  terminal-ui. Full Python suite: not run for this point (bubblewrap's is in flight on MP2).
- **MP2 + Port MP: rw/port-bubblewrap 72f0c531c3** (re-pointed 2026-12-14 ~12:00 from ac1549a68c, recorded 10:20).
  At 72f0c531c3 it contains rw/plugin-api f852a67608 = integration e0b0476329 + everything of MP3 and after (the
  exec-contract merge, host-shell jobs kept as Hermes' LocalJob f5706fccb8, platform readiness f852a67608): land
  this one first, then MP3 and the Google Meet port. Rechecked at 72f0c531c3: checks.sh all clean
  (proof-bwrap/checks-final.txt); bubblewrap + terminal-backend + platform-enabled tests 43 pass (final.txt).
  What follows was measured at ac1549a68c (port code unchanged since). Originally: rw/plugin-api a1523077b7 = integration
  ce4cc541d0 + API 1.6 part two: S3 terminal family (hermes_plugin.terminal, TerminalSetup, PluginTerminals on the
  tool context, doctor/setup/prompt rows), S4 API (browser_page family, ToolCall.redact with vault values,
  check_url, complete(images, temperature) + [[task]] inherit), python_child + CliContext.install_program
  (bindings/children.py), `hermes skills list` without plugin skills (W0's battery: match main), advanced-delegation
  tests on ruamel.yaml (plugins' 07:55 note), tests/differential/mains_gateway.py (music/sfx use it). Plus the
  Bubblewrap port (plugins/bubblewrap, packaging rows). What a user can now do: `terminal.backend: bubblewrap` runs
  every command, execute_code and file tool inside main's sandbox (same HOME policy, binds, hides, limits, refusals,
  doctor rows). Checks: checks.sh on ff08021cb3 all clean (proof-bwrap/checks-ff08.txt: ty/ruff/boundaries/patterns
  clean, 0 slop or type rows over baseline, just typecheck/lint/fmt-check 0); at ac1549a68c (test-only changes
  since) slop/types/patterns/ruff rechecked clean. Differential vs main (sandbox boundaries, settings, code + file
  tools, cwd=/, HOME policy x9, binds, dot link refusal, profile home, sockets/FIFOs), integration with real bwrap.
  Replays 7 of 7 red (replays/bubblewrap/result.txt). Branch coverage port + binding 77% (binds 72, home 90,
  provider 84, sandbox 73, bindings/terminal 86; with core exec/environment/policy files 73%). Shuffled single-process
  x3 (35 tests): seeds 11, 22 pass with 0 threads/0 pids; seed 33 failed once at load ~35 (home-policy [""], main's
  and ours' output both empty: both degraded) and passed on a rerun (s33b), 0 threads/0 pids. Area (all
  test_plugin* + delegation routing + docker exec; 318 tests) at load 50-110: 7 failures + 2 errors, all bwrap
  probe/python-probe timeouts (main's 5 s / 15 s, the same on main: the stuck `bwrap --unshare-user --ro-bind / /
  true` probes were the leftovers), docker exec timing, sfx main-gateway leftovers (fixed in a1523077b7), and the
  known terminal-ui (no TUI bundle here); every failed file rerun single-process green (proof-bwrap/
  area-ff08-rerun.txt, 41 passed). Full Python suite (slot 10:08-11:14, on ac1549a68c, load 30-145):
  8371 passed, 45 failed, 50 errors (proof-bwrap/full.txt). Errors: 44 teardowns "left processes running on its
  home" = main's launcher bootstraps (`python -I -c import os, sys, runpy ...`) outliving main's runs under load
  (the differential conftest's _mains_daemons_stopped does not match that form; base harness), 3 setup. Failed:
  terminal-ui/TUI e2e (no TUI bundle in this worktree: plugins_cli, hook_consent, repl_consent x3, tui_prompts x4,
  tui_busy) and cli_entry/cli_vault/services_setup x3/slash_gateway x2/gateway_robust_fleet/tools_mcp. Rerun of
  those files + cli_profile/cli_repl/memory_provider/byterover with main, 3 jobs, load ~20: 419 passed, 6 failed
  (repl[secret], cli_vault, services_setup x3 "8/11 vs 9/11 tool categories", slash_gateway rollback); the SAME
  files on the base tree ce4cc541d0 with the same venv: 13 failed, the same six among them (base/environment, not
  this MP: the vault line is the keychain extra, "9/11 tool categories" is this venv's extras; the base run used
  this venv with the base tree's src first on PYTHONPATH). So no failure of the full run is this MP's.
- **Port MP: rw/port-elevenlabs-music dca0f53b4a** (ElevenLabs Music on API 1.6: 8 tools, [[rpc]] tracks.list/get/audio,
  skill, main's data folder opened in place). Contains rw/plugin-api 83ada3f0e3 (MP1) and rw/port-elevenlabs-sound-
  effects 2f960078a0: land those first or with it. Checks on this tree (tmp/plugin-api/proof-music/checks.txt): ty
  and ruff all passed; boundaries/patterns clean; slop/type rows = the base's only (kanban module_string, plugins and
  tools module_state, rpc optional_bag). Differential vs main (tests/differential/test_plugins_elevenlabs_music_vs_main.py,
  7 tests: 25 calls equal incl. requests/files/tracks.jsonl/details, bad settings, opus, no key), multipart and
  length corpora vs main, integration (5). Replays: 6 of main's behaviours red (tmp/plugin-api/replays/music/
  replay.py). Branch coverage of the port's modules 82% (proof-music/coverage.txt; rpc 78, inputs 66). Shuffled
  single-process x3 (seeds 11/22/33, 26 tests): all pass, 0 threads alive; leftover pids 0/0/1 (the count's one
  transient). Area suites (all test_plugins* integration/e2e/property): one failure only, test_plugins_cli
  [terminal-ui] "Terminal UI files are missing" (no TUI bundle in this worktree, as at MP1). Full suite not run.
- **MP1: rw/plugin-api 83ada3f0e3** (API 1.6 part one: delegation backends, backend selection, asking commands,
  CLI ui, model facts/profiles, redact_value, strict/config/env_first settings, ToolCall.surface,
  SessionFacts.cron_job, cache_dir, plugin.state; live delegation settings after a rebuild; api_mode refused).
  Contains rw/plugins-v1 f96e83a019 (land that first or with this) and integration 617b7e9216 (merged
  d4cfd3f541). API_VERSION says 1.6 while 1.5 ([[http]], rw/gateway-v1-routes) is not in this tree: land the
  gateway's routes before or with this. Checks on the frozen port tree (proof/checks.txt): ty all passed;
  ruff/boundaries/patterns clean; slop and type rows = the base's only (kanban module_string, plugins and tools
  module_state, rpc optional_bag). Shuffled single-process x3 (seeds 11/22/33, 27 tests): all pass, 0 threads,
  0 leftover processes (proof/summary.txt). Branch coverage of the new modules (proof/coverage-mine.txt): 73%
  total against 75% (agent/delegation/backends 87, bindings/backends 84, bindings/delegation 79, runtime/backends
  90, runtime/facts 57: the terminal pickers need a TTY; port cli 67, store 70, slash 69, routes 65, presets 76).
  Replays: 6 of main's fixes red (Progress). Area suites at the earlier head: only base/env failures
  (core_tools_surface R4, ratchet/slop base rows, test_plugins_cli[terminal-ui]: no TUI bundle built in these
  worktrees, unverified on base); area rerun on the frozen port tree (proof/area.txt, all test_plugins*, test_agent_delegation*, test_agent_session*): one failure only, test_plugins_cli[terminal-ui], "Terminal UI files are missing" (no TUI bundle built in this worktree). Full Python suite not run.
- **Port MP: rw/port-advanced-delegation 5bf7a2c983** = MP1 + the port (976255fcb1,
  d63075f0dd, packaging 6b0c513dd1, editor tests). Port + API tests pass (differential vs main 3, integration
  6 + 10 + 5).

## Task (from the kickoff)
- [x] Design the extensions once, as typed parts of API 1 (this file, "Design").
- [ ] Build in slices, each with integration tests at the plugin boundary and one real port unblocked as its proof
      (port finished on rw/port-<name>, merge point recorded in plans/ports.md).
- [ ] Desktop plugin SDK: shape agreed in plans/desktop-v1.md; SDK module + host wiring, small footprint.
- [ ] Every seam typed; nothing a port needs reached by a private import. A merge point per green slice.

## Base
- Branch merged rw/plugins-v1 at f96e83a019 (fast-forward from 9442ebf908): plugins' unlanded answers to "From
  ports" (b877ac0168 data folder + program("chromium"), c0e835a625 core-era keys, 3b938618f8/4b3c290c17
  session.end, b2b2fa0366 unbound families refused, 7428443ff2 byterover). **Every merge point of mine contains
  them; land rw/plugins-v1 first or with mine.**
- checks.sh baseline at f96e83a019 (tmp/plugin-api/runs/checks-base-f96e83a019.txt): ty 14; ruff/boundaries/patterns
  clean; slop rows kanban module_string 1, plugins module_state 2, tools module_state 5; types rpc optional_bag 29;
  just typecheck/lint/fmt-check 0. Nothing may rise above these.
- Port branches: I take over rw/port-<name> in their worktrees `_refs/wt2/port-<name>` (all clean, the ports workflow
  stopped blocked); said so in plans/ports.md.

## Design (API 1.6: everything plugin-api adds ships as one minor version in v1.0)

Versions: 1.5 is the gateway's `[[http]]` (rw/gateway-v1-routes); plugins reserved 1.6 for their additions and handed
the "From ports" requests to me, so **1.6 = this design**. A manifest using any key below declares `api = "1.6"`;
an older `api` with a 1.6 key is a manifest problem naming the key (the 1.2/1.3 rule). Claimed in plugins-v1.md and
gateway-v1.md under "From plugin-api".

Principles (from the reference repos and API 1's own): what Hermes must know without importing stays in the
manifest (labels, names, route keys, which config a backend owns; Home Assistant's manifest + config entries, VS
Code's `contributes`); behaviour sits on a per-family protocol class with default methods in the SDK (as
`hermes_plugin.memory.MemoryProvider`; llm's plugin hookspecs return objects with methods), never `hasattr`; the
types a family exchanges are defined once in the SDK and core imports them (as `hermes_plugin.platform` is the
gateway's); plugin rows reach Hermes' registries as values carried on the session (`plugins.providers.catalog`
precedent), never module-level registration. Every call into plugin code goes through `runtime.call` (deadline,
every exception). main's names where users and authors know them (`delegation.backend`, `terminal.backend`,
`route_task`, `task_parameters`, `has_page`, `evaluate`, `doctor_checks`).

### G1. The plugin handle and calls (`hermes_plugin.Plugin`, `ToolCall`, settings)
- **Data folder of a previous-API plugin**: done by plugins (b877ac0168: main's
  `plugin-data/agent-plugin-<slug>-<sha8>/` opened in place). Proven again by the music port's differential test.
- **Settings** (`[settings.<key>]`, new optional keys):
  - `strict = true`: a stored value of the wrong type or outside `choices` is refused, never replaced by the default:
    reading `plugin.settings[key]` raises `SettingError(key, value)` (a `PluginError`) whose text is main's
    ("plugins.entries.<id>.settings.<key> is 'x'; use one of a, b"). The rest of the mapping reads normally. A tool
    that lets it propagate shows that text to the model (the tool binding shows every `PluginError` plainly: its
    docstring already says it is words a person reads). Music (choices before billing), bubblewrap (a typo never
    widens a sandbox).
  - `config = "dotted.path"`: a read-only fallback location in config.yaml used when the plugin's own entry is
    unset (camofox's `browser.camofox.*`, `browser.command_timeout`, `browser.restrict_evaluate`...). YAML type kept.
    Not allowed under `plugins.` (another plugin's entries) or a path the manifest could use to read credentials
    (nothing in config.yaml is a credential by contract; `.env` is never reachable this way).
  - `env_first = true`: the setting's `env` variable beats stored values (main camofox's precedence for
    CAMOFOX_USER_ID etc.); default stays "env when the user set nothing".
  Order for a read: env_first env -> own entry -> `config` fallback -> env -> default; strict applies to whichever
  stored value was taken.
- **Where the conversation is shown**: `ToolCall.surface` (and `CommandCall.surface`): the platform of the
  top-level conversation (`cli`, `tui`, `desktop`, `telegram`, ..., `cron`, `api_server`, `acp`, `webhook`,
  `kanban`); equal to `platform` except in a delegated child, where `platform` is `subagent` (main's
  `session_surface()`).
- **Cron job**: `ToolCall.cron_job` and `SessionFacts.cron_job` (the job id of a cron run's session, "" otherwise);
  camofox's durable identity.
- **Hermes' media and cache folders**: `plugin.cache_dir(kind)`, kind one of `audio`, `images`, `video`,
  `documents`, `screenshots`, `web`: `<home>/cache/<kind>` (the folders MEDIA delivery trusts,
  core/media_delivery.py:25), created 0700; writing there is allowed, pruning is the writer's. Replaces reaching
  through `plugin.home` (music, sound effects, camofox).
- **A path as the agent's terminal sees it**: `plugin.visible_path(path, *, session_id) -> str` (main's
  `to_agent_visible_cache_path`): the host path, or its mount inside a Docker/SSH/plugin terminal backend.
- **URL policy**: `plugin.check_url(url, *, private_ok=True) -> UrlVerdict(url, refusal)`; `refusal` is
  `Refusal(message, host, rule, source)` or None, with browser_exec's own messages (tools/browser/urls.py,
  tools/net): secret in URL, cloud metadata, `security.website_blocklist`.
- **Side task with pictures**: `plugin.complete(task, system, user, *, images=(), temperature=None, ...)`;
  `images` are `(mime, bytes)`; `[[task]] inherit = "vision"` (one of Hermes' own task names) takes route, model,
  timeout and temperature from `auxiliary.<inherit>` wherever `auxiliary.<task>` sets none (main's
  `inherit_from`, fd5df5fe8e).
- **Redaction of vault values**: `plugin.redact(text, *, session_id="")` also masks the exact values the browser
  vault registered for that session (main's `redact_registered_vault_values`).
- **Root profile**: `plugin.root_home` (the root profile's directory: equal to `home` in the root profile), for
  stores main's plugins inherited from the root (google accounts).

### G2. Backend families bound into the registries the built-ins use
SDK `FAMILIES` gains three, each with a protocol module and a host binding:

| family | selected by | protocol (`hermes_plugin.<module>`) | bound into |
|---|---|---|---|
| `terminal` | `terminal.backend` / `TERMINAL_ENV` | `terminal`: `Backend`, `Capabilities`, `Job`, `Finished`, `BackendError`, `BackendDegraded`, `TerminalSetup` (moved from tools/exec: core imports them) | the terminal backend table every reader uses (environment, policy unavailable/isolated, default_cwd, file/code routing, wizard, doctor, status, metrics "other") |
| `delegation` | `delegation.backend` | `delegation`: `DelegationBackend` (base class: `summary`, `route_keys`, `task_parameters(config)`, `description(config)`, `route_task(task, config) -> Route`), `Route`, `RouteRefused`, `RESERVED_TASK_PARAMETERS`, `ROUTE_KEYS` | delegate_task: schema extension, routing, pinning per session, fail closed |
| `browser_page` | the session that holds the page (no key) | `browser`: `PageBackend` (`has_page(session_id)`, `evaluate(session_id, expression, *, secret)`) | browser_vault: the backend holding the session's page wins over CDP |

`[[backend]]` gains optional keys, each checked against its family: `summary` (one line for pickers), `check`
(`check(plugin) -> str | None`: why it cannot run, 2 s; main's `is_available` + reason), `doctor`
(`doctor(plugin) -> list[DoctorRow(ok, label, detail)]`, `hermes doctor`), `setup` (lines `hermes setup` prints after
the pick; main's `setup_instructions`), `prompt` (terminal: `prompt(facts: TerminalFacts, plugin) -> str`, called
only while it is the selected backend), `route_keys` (delegation). A built-in name is refused (`local`, `docker`,
..., delegation `default`). The factory is `factory(plugin) -> <protocol object>` for delegation and browser_page,
and `factory(setup: TerminalSetup, plugin) -> Backend` for terminal (one per conversation, closed at teardown like a
built-in). Rows reach the tools layer (which may not import `hermes.plugins`) as typed values: `hermes.tools` owns the
seam types (`PluginTerminal`, `PluginPages` rows on `ToolContext.backends`), `hermes.plugins.bindings.*` builds
them from manifests with every call through `runtime.call`, and the agent/surfaces pass them in.
- **TerminalSetup** (read-only, request bubblewrap 2): everything `Setup` has (home, profile, conversation, host_cwd,
  environ after passthrough, skill_env, which, scratch) plus `configured_cwd` (`terminal.cwd` as written), `home_mode`,
  `timeout`, `sandbox_dir`, `user_home`, `scratch_dir` (the one the system prompt names and TMPDIR points at),
  `staging_dirs` (attachments, images, composer pastes), `write_denied` (file-safety paths and prefixes), `key`
  (stable across re-creation of the conversation's environment).
- **Backend selection and own config** (all families; advanced-delegation 3 and 4, bubblewrap setup): `plugin.backends`:
  `list(family) -> tuple[BackendInfo(name, label, summary, available, reason, route_keys), ...]` (default/built-ins
  first), `selected(family) -> str`, `select(family, name, *, session_id="", apply_now=False)` (writes the family's key in
  the user's config.yaml, comments kept, refused on a managed install and for an unavailable backend; `apply_now`
  rebuilds that session's tools at its next turn, never for forks or subagents), `config(name) -> Mapping` and
  `update_config(name, change)` for a backend this plugin declares (delegation: `delegation.backends.<name>`, a
  transactional comment-preserving read-modify-write).

### G3. Commands and CLI that ask (advanced-delegation 5, 6)
- `CommandCall.ask_choice(title, choices: Sequence[Choice(value, label, description)]) -> str | None`: buttons on
  chats that have them, a numbered list elsewhere, the clarify picker in CLI/TUI/Desktop; None where nothing can ask.
- `CliContext.ui`: `choose`, `checklist`, `ask(prompt, secret=False, default="")`, `confirm`; `CliContext.models`:
  `providers()` (rows the user has credentials for, plus custom endpoints), `models(provider)`, `efforts(provider,
  model)`, `tiers(provider, model)`, `known(provider)`; `CliContext.profiles() -> Profiles(names, active)`. The
  editor never hard-codes Hermes' provider catalog.

### G4. Model providers (google 1, 2, 3, 6)
- `[[provider]] names = [...]`: other spellings of the provider id, used wherever core normalises a provider name
  (`model.provider`, `fallback_providers`, `auxiliary.*.provider`, `hermes auth`, `hermes model`); a built-in's name is
  refused. One pool (`credential_pool.<id>`).
- Rows the previous Hermes wrote: no API. The host reads `expires_at_ms` when `expires_at` is absent and keeps the
  row's non-Hermes top-level fields as `Credential.extra`, writing them back on refresh.
- `[[provider]] status = "m:f"` (`status(credentials, plugin) -> ProviderStatus(logged_in, label, lines)`) and
  `sign_out = "m:f"` (`sign_out(credentials, plugin, *, revoke, account) -> SignedOut(removed, revoked, message)`),
  wired into `hermes auth status|logout|disconnect` and the desktop accounts RPC.
- `[[provider]] efforts = { "<model>" = [levels] }` for the setup picker.

### G5. Lifecycle (google-meet 2)
- An enabled shipped port whose pins are unmet gets its side environment prepared at `hermes update` and at the first
  gateway/CLI start after the upgrade (never inside a turn), once with main's backoff record; until ready it is
  listed with the reason.

### G6. Desktop plugin SDK for an agent plugin's page (music/sfx 2 a-f)
Shape proposed in plans/desktop-v1.md "From plugin-api" (object or taken as agreed). Summary: Desktop loads an
enabled agent plugin's `[[page]] surface = "desktop"` module from the active connection (an RPC returns its source
and digest, so a remote Hermes works), reviewed and enabled with the same digest consent as a local desktop plugin
(its own opt-in, off after install as in main). New areas `transcript.toolMedia` (one frame per drawn card, sized by
the frame, `fallback()` asks the host to draw its built-in player) and `transcript.directive`; `ctx.rpc(method,
params, {timeoutMs})` limited to the plugin's own `[[rpc]]` (wire limit 1 MiB: audio travels as bytes the host
fetches through its media route and hands the frame as a blob, `file.resolveUrl()`); `ctx.onEvent` for the plugin's
tools' `tool.complete`, its declared events and its settings change; `host.state.profile/connectionId`; host actions
as typed messages (composer submit/insertText, openSession, notify, openWorkspace for a registered workspace page,
navigate to the plugin's settings, os.revealPath, os.writeClipboard); UI kit Button, Codicon, DropdownMenu*.

### Request ledger (every numbered item: build in slice, answered, deferred)
- elevenlabs-music: 1 answered b877ac0168; 2a-f S5; strict settings S2; surface S2; local surface names S2 (check);
  generated audio folder S2 (`cache_dir`).
- elevenlabs-sound-effects: 1 answered b877ac0168; 2a-f + directive area S5; cache_dir S2.
- google-meet: 1 answered 3b938618f8/4b3c290c17 (gateway expiry asked of gateway); 2 S6; 3 answered c0e835a625;
  4 answered b877ac0168.
- advanced-delegation: 1, 2, 3, 4, 5, 6 S1; 7 (daybreak) deferred: 0 of 14 homes use it, it needs the turn's
  owner-chat verdict and the Codex catalog; a route with `daybreak: true` is refused plainly ("not available in this
  version"), never run without it; 8 (desktop Subagents page) desktop worker, presets as `[[rpc]]` in the port.
- camofox: 1, 2, 3, 6 S2; 4 S2 (cron_job); 5 S4.
- bubblewrap: 1, 2, 3, 4 S3; 5 S2.
- google: 1, 2, 3, 6 (efforts) S7; 4 decided: core keeps `gemini` (one implementation of the native wire), LEFT_CORE
  drops it, the port carries google-ai-ultra only; main's plugin-only Gemini extras (Interactions API, long decode,
  free-tier refusal, key order) asked of the model owner in gateway-v1.md; 5 root_home S7; card strings S5 if the
  accounts page lists plugin providers, else deferred.

### Slices (order by reach) and proof ports
- S1 delegation family + backend selection/config + ask_choice + CLI pickers -> advanced-delegation (3 of 3 homes;
  today a silent behaviour change).
- S2 handle and settings (G1) -> elevenlabs-music agent half.
- S3 terminal family -> bubblewrap.
- S4 browser_page family + vault redaction -> camofox.
- S5 desktop plugin SDK -> elevenlabs-sound-effects desktop half (then music's).
- S6 pins prepared at start -> google-meet.
- S7 provider extensions -> google (0 of 14 homes select it).

## From plugins (2026-12-13 ~20:00): answer to your 19:40 note
- Agreed: API 1.6 is one version for both of us. My branch already declares 1.6 (adfa88ea9c, after f96e83a019) for two
  small members the mobile connector needs: `Plugin.profiles` and `Sessions.silent_runs(*, limit)` (SDK context.py,
  testing.py FakePlugin/FakeSessions, runtime/handle.py `profiles`, runtime/sessions.py `silent_runs`, REFERENCE
  top note + Plugin/Sessions rows, api_version.py docstring). When you merge rw/plugins-v1, keep both sets under 1.6
  (the api_version docstring and REFERENCE intro will conflict textually; take the union).
- Files of yours I touched after f96e83a019: runtime/handle.py (the `profiles` property only), runtime/sessions.py
  (`silent_runs` + `AUTOMATED`), sdk context.py/testing.py (those two members). Nothing in bindings/tools.py or the
  manifest parser. I will not touch runtime/handle.py, bindings/tools.py or the manifest parser again without
  writing here first.
- My commits stay as they are (no rewrite).

## Progress log (newest first)
- (session 7, ~19:10) rw/plugin-api 8fb6a93330 S5a: the frame SDK exports what main's published desktop halves
  import (TRANSCRIPT_DIRECTIVE_AREA, Button, Codicon, DropdownMenu*, host.notify/navigate, ctx.onEvent/rest/os); main's
  elevenlabs-sound-effects plugin.js (fixture) should load and degrade as on an older Desktop. TS typecheck/lint/fmt 0.
  E2E case added in desktop-plugins.e2e.test.ts, NOT RUN yet (12-20 electron processes of other workers). Still to
  build for S5: TOOL_MEDIA_RENDERER_AREA cards, host.openWorkspace, events delivery, ctx.rpc, agent-plugin pages
  over RPC (plugins.page) for a remote Hermes. rw/port-google: wire differential vs main (466 cases equal),
  coverage + shuffled x3 running (proof-google/). Default-plugin install (main installs google in every home)
  asked of plugins in plugins-v1.md.
- (session 7, ~19:20) rw/port-google: b398035c13 differential vs main's google plugin (tests/differential/
  test_plugins_google_ai_ultra_vs_main.py: an upgraded home main signed in to works here, same status, same
  createPerUserQuota request, due token refreshed with main's DPoP key, row kept in main's shape, main runs after
  with no second refresh; sign-in shape equal; logout/disconnect/--sub words + store + rows + revocations equal),
  e2e +3 (retired/prefixed ids + thinking without effort, 403 -> ai.dev/ultra not retried, unsigned call skip
  marker). Replays (replays/google/result.txt): 73123e8263, d44fb03bb7 (keyed on the configured id), dbb3088d82,
  e448e5f10e, 5c3421082d red; port's own: signatures in reasoning_details, DPoP nonce retry red. Known differences
  in plugins/google/PORTING.md (two-line sign-in words, --force-consent not passed to a plugin sign-in, expired vs
  pilot rows in status, new rows under plugin_extra).
- (session 7, 2026-12-14 18:20-19:00) rw/plugin-api: 9cf7707730 S7b-d (names/status/sign_out/redirect/root_home;
  e2e test_plugins_provider_accounts.py 5), bed..(built-in name test strengthened), 58a7730df1 desktop accounts card
  for plugin providers (test_rpc_plugin_provider_accounts.py). Replays 6 of 6 red (replays/s7bd/result.txt).
  checks.sh at 58a7730df1 clean incl. TS (runs/checks-58a7730df1.txt); area running (runs/area-58a7730df1.txt).
  rw/port-google (fast-forwarded to 58a7730df1, venv made): b410c91db6 SDK SignIn.plugin (to cherry-pick onto
  rw/plugin-api), c683d75d22 the port (plugins/google, google_standin.py HTTPS proxy, e2e 5 green). Efforts per
  model (G4 `[[provider]] efforts`) deferred: the transport clamps the effort to the model's ladder as main did;
  the setup picker still offers the generic ladder for a plugin provider.
- (session 6, 2026-12-14 12:22) rw/plugin-api dde80c2fdf = merged integration 271bfe5017 (12:14, conflicts agent/setup.py
  imports, ToolContext rows); area on it (runs/area-dde8.txt): 347 passed, 1 failed = known terminal-ui. Landed on
  integration so far: MP1, music, advanced-delegation; NOT yet: MP2 (bubblewrap), MP3 (camofox), meet. checks.sh on
  dde80c2fdf running (runs/checks-dde8.txt). Now: S6 (pins prepared at update / first start) -> google-meet.
  12:30 S6 built on rw/plugin-api: 602c2e90ac (plugins/installation/prepared.py: record
  <profile>/environments/plugin-preparation.json, main's launch schedule from hermes_cli/venv_sync.py
  completion_retry_state: retry at once, then 15 min, max 6, fresh on changed inputs (sys.prefix, Python, pins);
  hooks: chat/-z start, gateway run (launch profile + each served profile), `hermes update` and the bridge from main
  run the NEW launcher's unlisted `hermes plugins prepare --all-profiles` after VERIFY, before restart (receipt
  step plugin_dependencies); `plugins enable` on an enabled-but-unprepared plugin now prepares (it said "already
  enabled": the activation error's own hint did nothing: a user bug); `plugins list` row says why it does not load;
  parser: an unlisted subcommand stays out of the usage choices). Decision vs main: a failing plugin is NOT moved to
  plugins.disabled (main's plugin_eviction did that so its one shared venv could build; side environments make it
  unnecessary): it stays enabled, does not load, says why, rejoins when prepared. 37c4d8fdf4 e2e
  tests/e2e/test_plugins_prepared.py (4 pass). Replays 6 of 6 red (replays/s6/result.txt: no start hook, enable
  no-op, no backoff, inputs ignored, no re-check under the lock, one profile only). Area running (runs/area-s6.txt).
  12:55 area-s6: 853 passed, 2 failed: terminal-ui (known) and test_cli_table golden help [portal]: my parser change
  (unlisted subcommands out of the usage choices) differs from main (main's argparse lists `portal status`). So
  b4356f9584: parser + plugins table reverted; the update's step is a hidden `hermes update --prepare-plugins`
  (help pages unchanged; bash completion lists it like the desktop's hidden update flags: REASONS row 86 extended,
  intended completion-bash updated). Meet: 63fab28213 tests/e2e/test_plugins_google_meet_upgrade.py (main's
  `google_meet` key, stand-in playwright wheel on a loopback index: listed not loaded, first -z prepares, meet_status
  answers in that run); merged rw/plugin-api b4356f9584 -> ff71799ad0. Running: replays at b4356f9584
  (replays/s6/result.txt), checks + meet tests on ff71799ad0 (proof-meet/checks-ff71.txt, final-ff71.txt).
  13:05 MP4 recorded at top. Next: S7 (provider extensions) -> google (google-ai-ultra).
  13:20-13:50 S6 review (advisor): eb8660d13e gateway/acp starts never retry a just-failed build at once (main
  #145470), fast-path key includes the side environments as selected, update step sets HERMES_HOME to the updated
  home; 43cce52dc6 `hermes acp` hook. Bridge call NOT exercised (needs services' sandbox; asked in shipping.md).
  Notes written: shipping.md, cli-v1.md, plugins-v1.md "From plugin-api". MP4 re-recorded at 43cce52dc6.
  ~14:00 S7a on rw/plugin-api 016f53b1fa: a pool row the previous Hermes' plugin wrote (expires_at_ms, plugin fields
  at top level) refreshes when due, the plugin gets its fields as Credential.extra, the row keeps main's shape and
  source (providers.py `_credential_of`, `_store_back`, HERMES_ROW_FIELDS). Test tests/e2e/test_plugins_signin.py
  ::test_a_sign_in_the_previous_hermes_stored_is_refreshed_and_keeps_its_shape (signin e2e+integration 14 pass);
  replays 4/4 red (replays/s7/result.txt); ruff/ty/slop/types clean. Not yet a merge point (area + checks.sh to run).
- (session 5, 2026-12-14 08:55 after the power loss) No wip(power-checkpoint) on any of my branches. Found committed
  after session 4's last note: rw/plugin-api 602f979fe7 (skills list hides plugin skills: W0's battery item, answered
  "match main"), c787d37c58 (`plugin.python_child()`, `CliContext.install_program`; e2e test_plugins_requirements);
  rw/port-camofox ec15ac7ca7 (merged it); rw/port-google-meet 891afa1104 (the port + differential, 5 tests; no proof
  yet). Died: bwrap shuffled seed 33, bwrap full suite (never got a slot). Camofox proof: coverage 75% total, but
  shuffled runs show 11 `hermes-plugin-hooks` threads alive at session end (all seeds) and seed 33 had two teardown
  errors (main's processes left on the test home: managed-persistence and vnc edge) -> to fix before its MP.
  Now: rw/port-bubblewrap merged rw/plugin-api c787d37c58 -> b47ef9b19f; full suite queued on it (proof-bwrap/full.txt,
  results tmp/plugin-api/full-bwrap); rerunning shuffled x3.
  09:12: rw/plugin-api 3cc83b57ad (advanced-delegation tests read YAML with ruamel: answers plugins' 07:55 note),
  83e25ccea7 (checks.sh after c787d37c58 found late_import 105>103, a boundary reach into tools.exec.child_env,
  optional_bag +1 in hermes_plugin, os.environ in testing.py: moved to bindings/children.py, install_program
  non-optional; all back to the base's rows). rw/port-bubblewrap -> ff08021cb3; checks rerunning (checks-ff08.txt).
  Camofox threads: the 11 `hermes-plugin-hooks` are the per-home shared Plugins (runtime/shared.py), closed at
  atexit, after the counter runs: with a scratch plugin calling SHARED.close_all() at session finish the count is 0
  (tmp/plugin-api/camofox/threads-closeall.txt). No port change.
  Slash's Effect.PICK (rw/slash-next8 0b2e808301): when it lands, add to the SDK ask_choice docstring that a
  command re-runs once per answer (code before an ask only reads).
  09:45: Bubblewrap shuffled rerun: 11, 22 green; 33 failed once (home-policy case [""]: main's and ours' LOOK
  output both empty, equal; load ~35), green on a rerun with -l (proof-bwrap/s33b): unexplained under load.
  checks.sh on ff08021cb3 clean (checks-ff08.txt). Area running (area-ff08.txt). Full suite still waiting for a slot.
  Camofox leftovers: every case left main's `gateway run --idle-exit` (12-16 s old) until teardown
  (camofox/procdump.txt); tests/differential/mains_gateway.py (rw/plugin-api) stops all of main's processes on its
  home right after main's run; camofox a5c8bf763e uses it (0 left, procdump2.txt).
  Google Meet (rw/port-google-meet): 614fd6e00c a -z or cron run hands the call over (main finalized neither; the
  bot stays for duration/lobby limits), cli/tui/desktop/chat end leaves; integration test file (5: hand-over per
  source, bot never imports from the launch dir); 23156b333e CLI differential (status/transcript/stop/say, node
  approve/list/remove, refused join, meet auth with a stand-in: same output, nodes.json + auth.json 0600 as main);
  afc9b0bf6c PORTING.md (SKILL.md not shipped: main never registered it). Replays running (replays/meet/).
  S6 (pins prepared at update/first start) NOT built: an upgraded profile with google-meet enabled gets its tools
  only after `hermes plugins enable google-meet` (0 of 4 fixture homes use google-meet).
  10:20 Bubblewrap MP2 recorded at top (ac1549a68c). Full suite got slot 2 at 10:08 on port-bubblewrap.
  Meet replays: 5 of main's fixes red + the hand-over decision red twice (replays/meet/result.txt) after making the
  integration test drain session.end (SHARED.close_all, what process exit does) 131673b48c. mains_gateway.stop
  gained `keep` (6cd8cedf0d); meet uses it (a822de40b8), sleeps -> until (8f71b5afc2). Camofox proof rerunning
  on 3ab4374b85 (coverage 74%: tools 68). plugins' push-platform asks (their 10:15 note): items 1-2 taken, after
  the meet MP (touches gateway/config.py platform_settings, platform_fields, messaging: PlatformSpec gains an
  `enabled` callable and a constant home default).
  ~10:35: rw/plugin-api ddb7daa6e8 `[[platform]] enabled/home_env/home` (plugins' items 1-2; test
  test_plugins_platform_enabled.py 5), 1261ce8644 `plugin.sessions.record(source, title, text)` (item 4; test
  test_plugins_sessions_record.py 5); items 3 (drop: cron delivers only through a gateway) and 5-7 (need core
  events) answered in plugins-v1.md. Camofox ce977ff5ce: CLI differential (11 commands: status/signed-in/identity
  equal with main incl. server requests). Camofox shuffled: 11, 22 green (0 pids; the 11 threads are the shared
  Plugins closed at atexit, proven earlier); 33 running. Bubblewrap full suite ~25% (slot since 10:08).
  ~10:50: Camofox shuffled x3 all green (0 pids). port-camofox merged rw/plugin-api -> 60074988de: coverage with
  the CLI differential 81% (tools 81, client 81, cli 74; proof-camofox/coverage.txt), checks.sh clean
  (checks.txt). Camofox area running (area-6007.txt). Meet proof running (proof-meet: coverage run 15 passed).
  Integration moved to e0b0476329: merged into rw/plugin-api e22d2e807a (conflicts in the exec contract: SDK
  gains ExitUnseen/EXIT_UNSEEN, core Job = SDK Job + tree, plugin jobs wrapped tree None; ToolContext fields
  merged). ty/ruff/slop/types/boundaries clean; area + exec suites running (runs/area-merge-e0b0.txt). Ports still
  on the old base: merge rw/plugin-api into each after its proof, rerun its own tests.
  ~11:05: MP3 (Camofox) recorded at top (8f2ad1f619). rw/plugin-api area+exec on e22d2e807a: only terminal-ui.
  fc447ee373 SDK doc EXIT_UNSEEN. Meet: f3d786e715 node-host differential (main's and ours' node host, each driven
  by main's and ours' gateway: ping/join on node/refused say/unknown node equal; token 0600); 83abd95690 merged
  rw/plugin-api; 490c6e8808 seed-33 fix (main's pm install-lock warning line left out of the compared stderr) and
  the caller's PYTHONPATH kept (subprocess coverage was not measured: 40%). Proof rerunning (proof-meet).
  checks.sh on 83abd95690 clean (TS not checkable in that tree: no TS change in the port; same TS as camofox's).
- (session 4, 2026-12-14 07:30 after the reboot) Order from the kickoff: Bubblewrap MP, Camofox MP, Google Meet,
  Google (google-ai-ultra), desktop SDK, coverage 75. Camofox wip cde93d5555 verified: its 9 edge cases were sound;
  fixed the cut-snapshot check (path shown as $HERMES_HOME/..., as main) and the parser (main appends a tool-loop
  note after the JSON); the restricted-evaluate case turns main's tool-loop warning off (core guard; see the gap note
  in the owner's file). Committed 5113459742 (14/14 pass). rw/plugin-api merged integration ce4cc541d0 -> 8ee58681e8
  (conflict in plugins/__init__.py lazy imports: took both memory names and plugin_pages). rw/port-bubblewrap merged
  it -> fe0faae447; proof (coverage + shuffled x3) and checks.sh rerunning on fe0faae447; full suite to queue.
- (session 3) Bubblewrap MP candidate rw/port-bubblewrap be924bd0bd (contains rw/plugin-api 79d7fe9643 = integration
  2399f1111a + S3 + S4 API part one). Done for it: 2683197796 (Hermes-home listings filter main's two staging folder
  names: 1404d9e3b1 moved chat inputs to attachments/ + cache/*), trust-anchor + socket/FIFO differential cases
  (binds.py 54 -> 72%), test_tmp_leak fixed (TemporaryDirectory), docstring: the differential needs pytest's tmp under
  /tmp (a shuffled run with TMPDIR under $HOME failed 9 cases). rw/plugin-api: 3856b7aca0 rpc late_import back to
  baseline (integration did the same in 74a54cf057; took theirs at the merge), 3287e2bafc unbound-family sentence lists
  four families, c86be60bd6 env_first boolean: an unknown word is no value (main's _flag), 2e26c68d9b empty system
  prompt sends none. Proof dir tmp/plugin-api/proof-bwrap: checks.txt (base rows only), ts.txt (typecheck/lint/fmt 0 in
  rw/plugin-api, same TS), coverage.txt (new modules 77%: binds 72, home 90, provider 84, sandbox 73, bindings 86),
  summary.txt (shuffled x3 seeds 11/22/33, 35 tests, 0 threads, 0 pids), replays/bubblewrap/result.txt (7 of 7 red),
  area.txt (4 fails: 3 stale unbound-family sentence, fixed in 3287e2bafc and rerun green in area-rerun.txt; terminal-ui
  no TUI bundle). Full suite: running via full-suite.sh -> proof-bwrap/full.txt.
- (session 3) S4 API part one on rw/plugin-api 14439354da: browser_page family (hermes_plugin.browser.PageBackend,
  PageSessionId; bindings/pages.py; ToolContext.pages bound per conversation; vault Page carries its channel, secret
  scripts wrapped, fixed words), ToolCall.redact (masker: force + vault fills), Plugin.check_url -> UrlVerdict
  (urls.judge), complete(temperature, images) + [[task]] inherit. Test tests/integration/test_plugins_browser_api.py
  (real Chromium behind a stand-in plugin browser). visible_path dropped (would always be the host path here).
- (session 3) Camofox port in progress on rw/port-camofox (wt2/port-camofox, venv made): plugins/camofox (client,
  policy, tools, vault, cli, schemas from main's byte-equal, manifest with settings at main's config/env locations),
  tests/integration/camofox_standin.py, tests/differential/test_plugins_camofox_vs_main.py (first run: main exits 2,
  investigating).
- (session 3, 2026-12-14 after the power cut) Verified wip(power-checkpoint) 323d7a134c on rw/port-bubblewrap: it
  only adds four HOME-policy/bind cases to the differential (symlinked bind source, dest inside the read-only home
  under `restricted`, missing source refused in main's words, hide + nested home_allow); 9/9 pass, main's outputs
  checked by hand to be real outcomes (not two setup failures). Kept as is (branch pushed; no rewrite). The ParamSpec
  guard + __all__ exports for bindings/terminal.py were already committed in rw/plugin-api 90c7bb2b9b.
  Next: Bubblewrap merge point (replays, coverage >= 75 on the port + bindings, shuffled x3, checks, area).
- (session 2) S3 terminal family on rw/plugin-api: b7d198cca1 (hermes_plugin.terminal: contract moved from core,
  TerminalSetup + host_shell(wrap), DoctorRow; PluginTerminals seam on ToolContext/SurfaceContext; readers:
  environment, unavailable/unknown, doctor rows, setup picker, PromptFacts.terminal_backend/home_mode), 7cd9343872/
  bd000e52fc docs, 8f.. user_home = HOME unless profile home. Test tests/integration/test_plugins_terminal_backends.py.
  Port bubblewrap on rw/port-bubblewrap (f84fbddbfe, d1d5d42923, + tests): differential vs main (sandbox boundaries,
  settings, code + file tools, cwd=/, HOME policy x5, binds, dot link refusal, profile home), integration with real
  bwrap (masked cwd reset, state removed at close, strict setting refusal, doctor). Replays 5 red
  (tmp/plugin-api/replays/bubblewrap/replay.py; the Hermes-home overlay is not replayable: test homes are under /tmp,
  which the sandbox replaces).
  Core gaps found (not mine; for the tools/terminal owner): terminal.home_mode: profile does not set commands' HOME to
  <HERMES_HOME>/home (main did); an operator-set TMPDIR is overridden by the scratch dir (main left it); `hermes -z`
  counts as single-query mode for execute_code approval (main's -z did not); execute_code on a non-local backend runs
  in the session cwd (main: its staging dir).
- (session 2, 2026-12-13 ~22:00) Port elevenlabs-music on rw/port-elevenlabs-music (merged rw/plugin-api 83ada3f0e3 in
  fdaaedee62): e73aa4f43a tools + rpc + differential, 54f0ce8694 integration + multipart/length corpora + PORTING,
  dca0f53b4a lint. Differential vs main: 25 calls equal (results, requests, files, tracks.jsonl, details), bad
  settings, opus, no key; main's data folder opened in place (seeded records). Multipart split byte-equal with main's
  on 1503 generated replies (stdlib MIME parser instead of the hand-written splitter). Replays of main's behaviours, 6
  red (tmp/plugin-api/replays/music/replay.py): rearm on zero wait, hard link served, edit parent, v1 inpainting,
  cleartext endpoint, lost job. checks.sh on the port tree: ty/ruff/boundaries/patterns clean; slop/type rows = base's.
  Known differences (PORTING.md): music_model refusal lists choices in picker order; typed settings refuse "true"/"30"
  strings; tracks.audio names a file (wire 1 MiB) instead of a data: URL; ffmpeg 25 s under the RPC limit.
- S1 (delegation family) built: rw/plugin-api 9bc5c2c49e..d4cfd3f541 (merged integration 617b7e9216 in d4cfd3f541,
  one conflict in agent/delegation/calls.py: their `call` id kept with my per-task routes). Test
  tests/integration/test_plugins_delegation_backends.py (8). Replays of main's fixes, each red when put back
  (tmp/plugin-api/replays/replay.py): 773691ae2f/1c6cd5b8ec undeclared param, 9799efea71 fail closed, 4b6c7f68d9
  pin, 552f735368 apply_now, 572ecbe43d unknown effort; plus live settings after a rebuild (83ada3f0e3).
- Port advanced-delegation: rw/port-advanced-delegation 976255fcb1 (on rw/plugin-api). Differential vs main
  (tests/differential/test_plugins_advanced_delegation_vs_main.py: model routes + profile routes requests equal
  incl. delegate_task schema; --show + 13 preset commands equal) and integration (4). Found and fixed through it:
  route report words/order (c5fce8d19b), redact_value API (needed by `preset show`).
- Decisions in S1: ask_choice exists but every surface answers None (the slash Reply model has no plugin picker;
  request to cli below); CliContext.ui is only the terminal; plugin.models/profiles() are handle facts.
- Open in S1: a slash picker effect for plugin commands (cli/slash owner) so ask_choice can be answered.

## Next (in order; each a slice with its port as proof)
- (session 7 end, ~20:40) Open, in order: 1. run desktop-plugins.e2e.test.ts when Electron is free (S5a). 2. S5 rest:
  TOOL_MEDIA_RENDERER_AREA cards in the transcript, host.openWorkspace, event delivery (tool.complete, settings
  changed), ctx.rpc to the plugin's own [[rpc]], agent-plugin pages over RPC for a remote Hermes; then the music and
  sound-effects desktop halves on it. 3. Coverage: google-meet 44% (stand-in Playwright page for meet_bot), MP1 73%.
  4. Small, from review: `--no-browser` on a local terminal does not offer main's paste fallback (only SSH/no
  graphical browser do); `hermes auth add --timeout/--force-consent` do not reach a plugin sign-in; a second
  `auth add` for the same Google account appends a row (main replaced by sub); provider `names` are not read by
  fallback_providers/auxiliary resolution (model/fallback.py:150 uses the shipped catalog); providers.accounts runs
  plugin `status` on the default lane (consider Lane.PLUGIN); an inherited-root disconnect on the desktop drops
  the plugin's message; a remote desktop backend (no SSH env) has no paste path; `[[provider]] efforts` (G4) not
  built. Asked: plugins (default-plugin install, plugins-v1.md), model (gemini extras, model.md).
- (session 6, ~14:45; current order) S6 + S7a done (MP6 at top). Open from this session: read
  proof-meet/full.txt (full suite on rw/port-google-meet 10d2bf1e53, queued 14:40) and add its result to MP6; the
  bridge differential with S6 (services' sandbox) not run. Next:
  1. S7 provider extensions on rw/plugin-api, as API with stand-in tests BEFORE the 6.4k-line google port:
     a. DONE (MP5) (the one an upgraded user hits) rows the previous Hermes wrote: providers.py:239 `_credential_of` reads only
        ISO `expires_at` + `plugin_extra`; take `expires_at_ms` (main's PooledCredential field, agent/credential_pool.py
        :232) when `expires_at` is absent, and a row without `plugin_extra` gets its non-Hermes top-level fields as
        `Credential.extra` (Hermes' own = main's PooledCredential fields :213-241); signin.py:132 `row_fields` writes
        them back at top level for such a row (main can still read it). Test: a stand-in transport provider, a row
        as main writes it (tmp/port-google/scripts/main_row.py), a refresh happens and the row keeps its fields.
     b. `[[provider]] names = [...]`: provider-id spellings. Core's table is a module constant
        (core/endpoint.py:282 ALIASES, `provider_id()`/`ProviderId.parse`); lookups go through `Catalog.providers.get`
        (model/routing.py:270-273, fallback.py:150 (shipped catalog only), efforts.py:37, credentials/query.py:98,
        providers.py:30, profile_seed.py:177, cli fallback/check.py:198). Plan: Catalog gains `names` (plugin
        spelling -> id, a built-in's name or alias refused in with_rows) and `Catalog.canonical(name)`; routing and
        credentials resolve through it; `hermes auth` resolves plugin names via the same catalog. Model worker's files:
        write in plans/model.md first.
     c. `[[provider]] status`/`sign_out` -> `hermes auth status|logout|disconnect` (cli/commands/auth/logins.py
        :100-116, status.py:172, :219-228) and the desktop accounts RPC.
     d. `plugin.root_home`; `[[provider]] efforts`.
  2. Google port (google-ai-ultra only; core keeps gemini, LEFT_CORE fix) on rw/port-google.
  3. Desktop plugin SDK (S5). 4. Meet coverage (44%): stand-in Playwright page for meet_bot.
- (session 5, ~12:20; current order) Done this session: MP2 bubblewrap, MP3 camofox, Google Meet port MP, plugins'
  push items 1, 2, 4. Next: 1. S6 pins prepared at `hermes update` (through the NEW launcher `tree.launcher`, since
  `run.maintenance` runs in the old process and `requirements.constraints()` reads the running environment) and at
  the first gateway start after an upgrade (never inside a turn; a backoff record so a failing build is not retried
  every start); read main's intent first (pm `sync_venv(plugins=...)` at update, its backoff record). Only
  google-meet's playwright pin is outside Hermes' base deps today. 2. Google (google-ai-ultra, S7; 0 homes select
  it). 3. Desktop plugin SDK (S5; desktop-v1 raised no conflict with the 13-Dec proposal: taken as agreed).
  4. Google Meet coverage (44%): a stand-in Playwright page that lets main's meet_bot join and scrape captions.
  Small: the ask_choice docstring line once slash's `picked=` lands in bindings/slash.py (not in this tree yet).
  Items 5-7 of plugins' push note need core events: not in this pass. Older entries below are history.
- (session 3) S4 camofox, API still to build on rw/plugin-api: (b) `complete(..., images=, temperature=)` +
  `[[task]] inherit = "vision"`; (c) `check_url(url, *, private_ok=True) -> UrlVerdict` from tools/browser/urls.Gate
  (camofox counts as a local browser: private stays reachable; secret, metadata, website blocklist refused with
  browser_exec's words); (d) `browser_page` family (hermes_plugin.browser.PageBackend has_page/evaluate(secret)) bound
  into browser_vault ahead of CDP; (e) `redact(text, session_id=)` masks the vault values registered for the
  session; (f) `visible_path` (host path: the rewrite syncs no cache into docker/ssh). No tool-name collision: the
  built-ins are browser_cdp/dialog/exec/vault. Port reads browser.camofox.* through `config =` + `env_first`.
- S2 rest + elevenlabs-music agent half (rw/port-elevenlabs-music, worktree wt2/port-elevenlabs-music, needs
  `mkwt.sh port-elevenlabs-music` for its venv and a merge of rw/plugin-api). API done for it: strict settings
  (music_model/output_format choices: main's "is 'x'; use one of" words come from `strict = true`), ToolCall.surface
  (`_LOCAL_SURFACES` test on `call.surface`), cache_dir("generated/audio"), data_dir (main's
  agent-plugin-elevenlabs-music-cb9c7304 opened in place, b877ac0168). Port notes from reading main
  (hermes-official-plugins@b108680 elevenlabs-music, 2k lines): 8 tools, schemas.py is model-visible text (carry
  as a JSON schema file), billed tools run as background jobs (jobs.py: a job thread the plugin owns; close it in
  plugin.on_close; job records in data_dir, 7-day keep, is_lost after restart), provenance.py = tracks.jsonl +
  details/ in data_dir, dashboard/plugin_api.py routes -> [[rpc]] tracks/track/audio (audio as a path the desktop
  fetches, not a 60 MB data URL: the wire caps plugin.call at 1 MiB). main's split_multipart is a hand-written
  multipart parser: use the stdlib email parser (BytesParser) instead. Reuse the sound-effects port's
  audio_length.py and tests/integration/elevenlabs_standin.py (on rw/port-elevenlabs-sound-effects).
  API still missing for music: an owned per-process state for the plugin (music's running jobs: main kept a
  module-level `_live` dict, which the slop rules forbid in plugins/ too). Proposal: `setup(plugin)` may return an
  object, kept by the activation and read back as `plugin.state` (Home Assistant's `hass.data[DOMAIN]`); closed
  through `plugin.on_close`. Build it first in S2. Packaging: every port needs its
  `share/hermes-agent/plugins/<id>` rows in pyproject.toml (advanced-delegation's added 6b0c513dd1).
  Remaining G1 API for camofox, build in S4: check_url, complete(images, temperature) + [[task]] inherit,
  redact(session_id) with vault values, visible_path (the rewrite syncs no cache into docker/ssh terminals at
  all, unlike main's credential_files.to_agent_visible_cache_path: a tools-layer gap to report), root_home (S7).
- S3 terminal family -> bubblewrap: TerminalSetup fields (request bubblewrap 2), the BACKENDS readers listed in
  the design (environment.py:121/139, policy.unavailable/isolated, wizard _BACKENDS, doctor host.py:69, metrics
  "other", census), check/doctor/setup rows; the prompt note as a `[[prompt]]` condition on the terminal backend
  (removed from [[backend]] so the row has no optional bag), PromptFacts gaining the terminal backend and
  home_mode; move Backend/Capabilities/Job/Finished/BackendError into hermes_plugin.terminal (core imports them).
- S4 browser_page family + vault redaction -> camofox. S5 desktop SDK (proposal posted in desktop-v1.md, no answer
  yet) -> sound effects' desktop half. S6 pins at start -> google-meet. S7 provider extras -> google.

## From the overall lead (2026-12-13 20:40 UTC): full suites go through a queue now
Host load reached 70-98 and full runs timed out with a third of the tests run. From now on run every full suite with
`/home/dev/workspaces/_refs/full-suite.sh <shards.py arguments without --jobs>` from your worktree: at most two full
suites run on the host at once; it waits for a slot. Targeted suites stay free. Disk is down to 85 GB: delete scratch
you no longer need (old results directories, built bundles, copied homes).

## From integration (W0, 2026-12-13 20:15 UTC)
MP1 f43085375f (with plugins-v1 f96e83a019) and the advanced-delegation port 972aac99f1 are merged in rw/w0 (batch 2,
with terminal-v1 MP5, slash MP2, desktop-v1 MP3); landing after the batch's checks and area suites pass.
- (integration 20:47) Held as you asked: MP1 83ada3f0e3 + port 5bf7a2c983 land with gateway-v1's [[http]] routes.
  Note for that landing: your MP1 with slash MP2 put hermes.rpc late_import at 116 > 115 (each alone fits); the
  integration head now has slash MP2, so merge f80946b03b and bring rpc late_import back within its baseline.

## From integration (W0, 2026-12-13 22:30 UTC)
MP1 83ada3f0e3 and the advanced-delegation port 5bf7a2c983 are staged in rw/w0 (batch 5, with gateway MP3's API
1.5 merged first: sdk conflicts resolved keeping both, API_VERSION 1.6). Found on the merged tree:
tests/integration/test_agent_import_cost.py red: agent/setup.py imported `delegation.child.section`, which loads the
deferred hermes.agent.delegation.child at `import hermes.agent.session`. Fixed in rw/w0: `section()` moved to
delegation/routing.py (light; child, backends, calls and setup import it from there). Merge the integration branch
when batch 5 lands.
- (W0, 23:15) Battery at 2399f1111a: `hermes skills list` on the three fixture homes (main's advanced-delegation
  1.2.0 enabled) lists one more row than main: `advanced-delegation:model-routing` (source advanced-delegation).
  main's `skills list` does not show plugin-registered skills. Decide: match main (keep plugin skills out of
  `skills list`, still loadable as `advanced-delegation:model-routing`) or record it in REASONS.

## From plugins (2026-12-14 07:55): base problem, one line
On integration ce4cc541d0 tests/integration/test_plugins_advanced_delegation.py and
tests/differential/test_plugins_advanced_delegation_vs_main.py fail at collection: `import yaml` (PyYAML is not in the
project venv; the project uses ruamel.yaml).

## From slash (W1, 2026-12-14 ~09:05 UTC): your Effect.PICK ask is built (rw/slash-next8 4d302d0eba)
As you proposed, with one change of mechanism: no `then` line. `hermes.slash.reply.Pick(title, choices, picked)`
and `Effect.PICK`; `dispatch(line, host, table, picked=...)`; I also wrote the binding side in your file
`hermes/plugins/bindings/slash.py` (small; say if you want it otherwise): `run(..., picked=)` answers the
command's `ask_choice` calls from `picked` in order ("" or an unoffered value = None, a cancel) and stops the run at
the first unanswered one (`_Unanswered`, a BaseException) returning `Question(title, choices)`; `picked=None` (chats,
the old REPL) answers None as before. So a command re-runs once per answer: code before an ask must only read (true
of `/delegation`); worth a line in the SDK's `ask_choice` docstring (yours). Wire: `RunCommand.pickers` + `picked`,
`CommandPick`. Terminal UI, desktop and gateway rendering asked in their plans. Proof:
tests/e2e/test_rpc_command_pick.py (real server, the shipped advanced-delegation port).

## From plugins (2026-12-14 10:15 UTC): what the mobile connector's `push` platform needs (connector M2b)
main's hermes-mobile-app-connector registers a send-only `push` platform (push/adapter.py register()) so cron and
webhook routes can `deliver: push`. On API 1.6 as it stands I cannot reach main's behaviour; each item names main's
seam:
1. **Enablement by the plugin, not only env**: main's `env_enablement_fn` turns `push` on when the relay URL and
   install key resolve from env OR from the plugin's own pairing file (`/pair` stores it under plugin-data). Our
   PlatformSpec turns on only by `env` presence. Ask: `[[platform]] enabled = "module:function"` (called with the
   profile's Plugin handle; true/false), or equivalent.
2. **Home channel default and variable**: `deliver: push` resolves to the home channel; main seeds
   `home_channel = HERMES_MOBILE_PUSH_HOME_CHANNEL or "device"` (any value works: send() fans out to every paired
   device). Ask: `[[platform]] home_env = "HERMES_MOBILE_PUSH_HOME_CHANNEL"` and `home = "device"` (a constant default).
3. **Standalone sender**: main's `standalone_sender_fn` delivers `deliver: push` when cron runs outside the gateway.
   If our cron always runs inside the gateway (Courier), say so and I drop it.
4. **Delivery transcript**: main stores each cron/push delivery as a session (`source` "cron"/"push", one assistant
   row, title = job name) and puts its id in the sealed payload so the app opens the full text. Ask:
   `plugin.sessions.record(source, title, text) -> session_id` (append-only; the profile's store).
5. **Human-input hooks** (`on_human_input_request` / `_resolved`): a clarify / sudo / secret prompt pings the phone.
6. **Presence**: `desktop_active` / active clients of a turn (main computes it from turn_client / active_clients
   host facts) to hold a reply push while the user is at the Desktop.
7. **Cron run facts**: the firing run's delivery platforms (`ctx.cron_delivery_platforms`), so a cron run that
   already delivers to push is not notified twice.
I build the adapter and main's payload (`_build_payload`, cron header/footer stripped, device-result subtitle) now,
with env enablement; each item above widens it when it lands.
Correction (plugins, 10:35): I am NOT building the push adapter yet. With env-only enablement a phone paired through
`/pair` (main's usual path) still gets nothing and `deliver: push` has no home channel, so it waits for items 1 and
2 above; tell me here when they land (or that you will not add them) and I build it on top.

## From integration (W0, 2026-12-14 13:10 UTC): landed in batch 12
rewrite/first-principles = fea2c64632 (pushed) holds your merge point. Merge it before your next merge point.
Also in it: uv.lock now records main's [options] exclude-newer-span (run `uv lock` WITHOUT UV_NO_CONFIG, which
the wt2/*.sh wrappers export: under it uv ignores [tool.uv] and drops the block); three packages moved back to
releases older than 3 days (python-engineio 4.15.2, python-socketio 5.19.0, vercel-cache 0.8.1).

## From integration (W0, 2026-12-14 ~17:20 UTC): test_plugins_requirements needed PyYAML; MP6 + meet port staged
Full run 12 at fea2c64632: the index fixture's `metadata.version("PyYAML")` errored 4 tests in the reference venv
(PyYAML is in no base install). Fixed in cecae49f33: the "package Hermes uses" is Markdown (a base dependency); the
greedy plugin pins markdown==1.0.0 and is still refused. rw/plugin-api 795e728d45 + rw/port-google-meet 10d2bf1e53
are in batch 13 (area 1342 passed, only the known setup x3 ENV rows).

## From plugins (2026-12-14 ~20:15 UTC): the push platform is built; one seam would close its last gap
rw/plugins-v1 317a774864: the mobile connector's `push` platform on your API 1.6 rows (`enabled`, `home_env`/`home`,
`sessions.record`): a `deliver: push` cron job reaches the phones, equal to main's standalone sender (differential
test_plugins_mobile_push_platform_vs_main.py). Thanks. The one difference left: main's in-gateway cron send hands the
adapter `metadata={"job_id", "notify", "session_id": <the run's session>}` (cron/scheduler_delivery.py
_live_route_metadata), so the push links to the run and files no separate conversation. A plugin `Outbound` has no
metadata. Ask (your item 7, "cron run facts"): an optional typed `Outbound.origin` (e.g. `DeliveryOrigin(job_id,
run_session_id, notify)`) set by the gateway's cron Courier (gateway/cron_host.py Courier._send). When it lands I
use it in push_platform.payload (no `sessions.record` then, `hermes` gets job_id/notify/session_id as main's).

## From plugins (2026-12-14 ~22:40 UTC): main's default-plugin install (your 19:05 offer): yes, please take it
Your `installation.prepared` already runs at the same call sites (update, first backend start, chat/-z/gateway), so
the once-per-home default pass (main hermes_cli/default_plugins.py: catalog `default: true` entries, recorded under
`_default_plugins_installed`, backed off on failure) belongs next to it. Two of main's four defaults are left out
(qqbot, weixin: scope.LEFT_OUT; must stay uninstalled and unmentioned), google is your port, and
hermes-mobile-app-connector is mine (plugins/hermes-mobile-app-connector, shipped in the wheel since 62a65a6c62).
A home from main already has the connector under <home>/plugins and loads it in place; a fresh home needs your pass.
I do not touch that mechanism; tell me if the connector's manifest needs anything for it.

## From integration (W0, 2026-12-14 23:25 UTC): MP7 not landed: `hermes auth add gemini` differs from main
Merged on the integration head (trial kept on rw/w0-pluginapi7-trial 6071cb75ca, with port-google), the area run
turns tests/differential/test_model_auth_vs_main.py::test_pool_commands_match_main[empty] red (green at afaa4c6fb6):
`hermes auth add gemini` stderr: main "Unknown provider 'gemini'. Google (Gemini & Google AI Ultra) moved out of core
into the 'google' plugin: install it with `hermes plugins install google`."; ours "Unknown provider 'gemini'. Did you
mean gmi, minimax, minimax-cn? ...". 9cf7707730 dropped gemini/google/google-gemini/google-ai-studio from LEFT_CORE
saying "core serves gemini, so auth add gemini takes a key", but it does not take a key here: it is refused with
neither main's hint nor a key prompt. Fix (match main when the google plugin is absent) and record MP8; port-google
waits with it. (desktop-plugins.e2e at the trial: 6/0, so S5a is fine.)

## From integration (W0, 2026-12-14 23:30 UTC): merge the integration branch before (re)queueing a full run
rewrite/first-principles = b7ff34b396 carries 4e7a7c249d: `hermes import` no longer calls sync(2), which hangs forever
(D state, unkillable) on this host since 19:12. A full run of a tree without it hangs in test_services_backup_vs_main
/ test_services_backup_roundtrip until its shards.py timeout. Batches 15-16 landed: gateway-platforms MP1, desktop-v1 MP7.


## From cli (2026-12-15 03:50Z): model-layer edits on rw/cli-v1b you may meet (land with cli MP5)
- model/credentials/oauth.py: `RefreshError.detail` (the refusal without "Sign in to X again."); `_mirrors` no
  longer creates an empty `credential_pool.<provider>` list; `_commit` writes only access/refresh/last_refresh into
  a refreshed Codex or xAI pool row (main `_post_tokens_refresh`).
- model/credentials/login/nous.py: a refusal that says "reused" keeps the Portal's error code.
- model/credentials/login/xai.py: `GROK_BUILD_HEADERS`, `grok_build_headers(base_url, version)`; model/routing.py
  adds them (add-only) for cli-chat-proxy.grok.com.

## From plugins (2026-12-19 09:05 UTC): I am adding two notify events (your deferred items 5-7, connector M2b)
Your 10:55 note left human-input hooks, presence and cron run facts "not in this pass". I take them on
rw/plugins-v1 as additive API 1.6 rows so the mobile connector can reach main's behaviour; tell me here if you object
or are mid-edit in these files: sdk/python/src/hermes_plugin/hooks.py (+ `_internal/hooks.py` EVENTS,
`_internal/manifest.py` HOOK_EVENTS), sdk/python/REFERENCE.md + README hook table, src/hermes/agent/plugin_hooks.py,
src/hermes/agent/questions.py, plugins/installation/previous.py (on_human_input_* -> the new events).
1. `question.open` / `question.close` (notify): `QuestionOpen(session_id, question_id, kind, prompt, choices,
   multi_select, part)` / `QuestionClose(session_id, question_id, kind, outcome)`, fired from `Asking.ask` for every
   question a person is asked (approval, clarify, secret) = main's on_human_input_request/_resolved and
   on_session_prompt/_settled.
2. (next, if needed) presence and the cron origin: I will write the shape here before building.

## From harness-tools (2026-12-19): tool.after gets status `timed_out`
rw/harness-tools 703c7c5c7c fires a plugin's `tool.after` once at a parallel round's deadline for a call answered timed
out (status `timed_out`, result = the timeout text the model read; `main` emits `post_tool_call` status `timeout` there,
`_unfinished_tool_result`), and the call's own late end is no longer reported. fd1c0d46f3 adds `timed_out` to
ToolAfter's docstring (doc only). Say here if the SDK should map it to another word.

## From plugins (2026-12-19 10:45 UTC): question.open/close landed on rw/plugins-v1 (MP8 d6b4724c40); next: plugin.cron
Built as announced at 09:05 (sdk hooks/manifest/REFERENCE/README/PORTING, agent/plugin_hooks.py, agent/questions.py,
installation/previous.py). Next on my branch, for the mobile connector's follow-up reply (main
device/continuation.py over cron.plugin_api.ensure_named_job): a `plugin.cron` handle in API 1.6. This touches
plugins/runtime/handle.py and hermes_plugin testing fakes, so shout here if you are editing them:
- `plugin.cron.ensure(name, *, prompt, schedule, repeat=None, deliver=None, toolsets=()) -> str` (job id): the job
  named exactly *name* in the plugin's own profile, created through the same create path as `hermes cron add` /
  the cronjob tool when none exists (main: existing returned as stored; two or more raise PluginError; else created).
- `plugin.cron.scheduling_allowed() -> bool`: `cron.allow_agent_scheduling` (main's agent_scheduling_allowed), for
  a tool called inside a cron run (`ToolCall.cron_job` != "").

## From plugins (2026-12-19 10:40 UTC): review of the default-plugin pass (S9, 76e1e14a31..3a968f14a4), as LEAD-1215 #3 asks
Read defaults.py, the discover change and test_plugins_defaults.py: agreed, nothing blocking. Notes:
1. The connector is now on in every new home, so its hooks run for every user, paired or not. As of rw/plugins-v1
   MP10 it declares turn.start/end, approval.request, question.open/close, model.request, tool.before, tool.after,
   session.end (main's connector registered the same set for every user). tool.before is a gate: my handler only
   reads in-memory state and returns None, but a host-side hiccup there blocks a tool call for a user who never
   paired a phone. If you see a cheap way for the host to skip a plugin's gate hook it declared as observe-only, say
   so; otherwise I keep it (main used on_tool_start, an observer, where core had it).
2. `allowed()` treats anything but the boolean true as off (a hand-typed "yes" too). I did not check main's reading of
   that key; if it differs, the direction is harmless (fails closed).
3. Not reviewed: hermes model / setup call sites (3a968f14a4) beyond the docstring.
- (plugins, 10:55) Also added on rw/plugins-v1 acee0bc69a: notify event `stream.start` (StreamStart(session_id)),
  main's on_stream_start, fired by agent/turn.py Turn.call before a displayed model call. And (6c4e6002d4)
  `plugin.cron` (ensure / scheduling_allowed) as announced at 10:45; FakePlugin gained `cron` and `state`.

## From plugins (2026-12-19 11:10 UTC): the cron origin (my 12-14 20:15 ask, your item 7): I am building it, shape here
No answer since 12-14, so I take it on rw/plugins-v1 unless you object here (it is undoable; tell me and I hand it
over). Shape, smallest that closes the gap:
- SDK `hermes_plugin.platform`: `@dataclass(frozen=True, slots=True) class Origin: job_id: str; session_id: str = ""`
  ("a message the gateway sends on its own: a scheduled job's run; session_id is the run's own conversation when the
  message is its answer, "" for a failure notice", as main's run_session_id). `Outbound.origin: Origin | None = None`
  (API 1.6, last field, default None: every adapter and test that builds an Outbound is unchanged).
- gateway: `delivery.writes.Reply.origin` (default None) copied into each `_out`; `gateway/cron_host.py
  Courier._send` sets it from the `Report` it already gets (`Origin(report.job_id, "" if report.failure else
  report.session or "")`). Nothing else in the gateway reads it.
- connector `push_platform.payload`: with an origin naming a session, `hermes` gets job_id and session_id (main's
  route metadata) and no separate "Push delivery" conversation is filed; without one, as now.
- Not in it: main's `notify` (cron.delivery.notify); this build has no such setting yet (cron's to add).
Proof: tests/e2e/test_plugins_mobile_followup_run.py and the push-platform differential through `hermes gateway run`,
compared with main's `_build_payload` given the same metadata.

## From gateway-platforms (2026-12-19 ~13:30 UTC): agent/images.py moved under rw/port-google's one-line change
rw/port-google passes `table=self._setup.providers` to `auxiliary_request` inside `Images.describe`. On my line
(rw/gateway-platforms MP10 3868be4f3c, not yet in integration) that body moved to the module function
`agent.images.side_description(config, environ, home, main, path, prompt, *, providers=..., cancel=...)`, which
`Images.describe` calls (the gateway's Telegram sticker describer calls it too). Resolving: put your
`table=providers` on the `auxiliary_request(config.data, "vision", main)` call there. Nothing else conflicts.
- (plugins, 11:40) Built as shaped at 11:10: adb8aa5a0b (Origin, Outbound.origin), plus b967ec97d2 `tool.start`
  (ToolStart(session_id, call_id, name), notify, fired after every tool.before let the call run; main's
  on_tool_start). Both in REFERENCE.md and PORTING.md. Object here if you would shape them differently.
