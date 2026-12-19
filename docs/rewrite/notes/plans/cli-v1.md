# Plan: cli-v1 (W2: every `hermes` command present and working 1-to-1)

Worker `cli`. Worktree `/home/dev/workspaces/_refs/wt2/cli-v1`, branch `rw/cli-v1` (from rewrite/first-principles
bf52a6ce76), wrapper `/home/dev/workspaces/_refs/wt2/cli-v1.sh`. Scratch `/home/dev/workspaces/_refs/tmp/cli-v1/`.
Brief `briefs/WORKER-v1.md`; spec `SPEC-v1.md` W2 (+ W7 note: egress section in `hermes status`). Older plan
`plans/cli.md` (table, typed `Args`, comparison harness). Audit `tmp/audit-1213/cli_tui.md`. No helper agents.

## Merge points
- AFTER MP6 on rw/cli-v1b (MP7 material): 815b187ca3 `hermes cloud` / `cloud list` (test_cli_cloud_vs_main 17
  cases green; nous_portal renew_on_401 + Refusal.signed_out; cron table on_off dedup keeps module_string at
  baseline; billing suites green after it). transfer/undo NOT built (main cloud_agents transfer.py 369 lines +
  passes/machines/state: backup, create agent w/ idempotency key, eligibility, restore with import --keep-host,
  undo point). recovery files at the tip green (tmp/cli-v1/recovery-tip.txt). Three shuffled runs (11/22/33)
  of cloud + portal info + remote probe at 815b187ca3: 0 failures, 0 threads (tmp/cli-v1/shuffle-cloud/).
- MP6 RECORDED (2026-12-19 16:10Z) = rw/cli-v1b cc5be5cc9c (integration c2d5d582d4 merged at 581af13ff4;
  integration has not moved since). Full suites are integration-only (LEAD-1219 item 11): the batch run is the
  full evidence. checks.sh at cc5be5cc9c clean (tmp/cli-v1/checks-mp6g.txt: ty, ruff, boundaries, patterns,
  slop 0, type counts 0, just typecheck/lint/fmt-check 0, just types 0).
  Targeted at the commits that changed them, all green: portal info/status/tools 68 cases at cc5be5cc9c (the
  coverage run, tmp/cli-v1/cov-portal/run.txt); shim importers (tmp/cli-v1/shim-suites.txt); billing/account
  suites (billing-suites.txt); image tool suites (portal5.txt); version differential + remote probe incl.
  Ctrl+C (version-killpg.txt, c7061762e8); usage + usage oauth (ca437658c4); proxy incl. lapsed benches; model
  credential suites at 38811daa9c (model-lapsed.txt: only core's 2 retry-timing F). Replays red: 605037755a x2
  (timeout, Ctrl+C), db442745f0, the lapsed-bench clearing, ee80282473's harness regression, portal:
  b5d7a7b15d, a18c813bd4, 5ebef93797, the renewal naming an agent key, the pool auth block
  (replay-portal.txt, replay-lapsed.txt, replay-unavail.txt). Portal subsystem: branch coverage 72/86 = 83.7%
  (nous_account 88%, tool_gateway 94%, portal.py 85%; tmp/cli-v1/cov-portal/cov.json); three shuffled runs
  0 failures, 0 threads (shuffle-portal/, at c7061762e8). PENDING: the cli area set in wt2/cli-v1 at
  581af13ff4 (area-mp6e.txt, ~17% at 16:13Z under load 45); recovery files at the tip (recovery-tip.txt).
  Content since MP5 (631e0dc1bb, in integration): b089a3472c/82cb4f18e4's (usage Codex/Claude windows, doctor
  rows: linger, plugins off by update, ssh, container, packaged installs, lightpanda, Kimi, Anthropic
  subscription probe, session reset plugin; env-seeded oauth rows) + today's: lapsed benches saved ok (Pool),
  the remote probe's group killed at its deadline and on Ctrl+C, usage's "cooling down or disabled", the
  recovery-harness tuple fix, the tickets REASONS row (open question below), `hermes portal info|status|tools`
  (hermes.model.nous_account, hermes.services.tool_gateway, nous.ACCESS_SPEC, image managed_gateway shared
  with the dispatch, pool-only logins), the test shim's urllib fix.
- SESSION 2026-12-19 13:30Z (resumed): full suite at b089a3472c FINISHED (tmp/cli-v1/full-mp5/shard-*.log):
  shard0 5F 5E, shard1 10F 1E, shard2 17F 7E, shard3 19F 4E, shard4 3F, shard5 13F 1E. Integration
  3f8e17d5ec merged into rw/cli-v1b = 64d714adff (REASONS conflict only, both sides' rows kept); `just install`
  done. wt2/cli-v1 is free to move. Classification (in progress, rerun of my-area files at 64d714adff:
  tmp/cli-v1/rerun-mp6.txt): model_recovery x5 = core's timing (LEAD-1219 item 10); retention "holder scan
  incomplete" x4 = users'; curator XPASS = gone with f4101b92c1 (merged); test_cli_table/entry[completion bash] =
  integration's --migrate-configs; vault = env (keyring); tui/repl-consent/browser_real_profile/bubblewrap/
  left_out memory = not mine (terminal/plugins/tools). MINE: (a) test_xai_rows_all_benched: the module read its
  clock at import and the 2 h shard let the seeded cooldown lapse (fixed: per-test clock) -- and that exposed a
  REAL gap: main's pool.select() clears every lapsed bench and persists `ok` (credential_pool._available_entries
  clear_expired=True); this build's Pool never writes it (new case test_xai_row_whose_cooldown_lapsed, red).
  (b) console[reads] left `git remote-https` children: _Git.run_program (services/install.py) uses
  subprocess.run(timeout=) which kills only git, not its remote helper (both checkouts share one origin URL,
  so the side is not proven yet; reproduce with a remote that never answers, then run through spawn.run).
- 14:15Z commits on rw/cli-v1b after the merge 64d714adff: 07cfdc94ef REASONS tickets row names the left-out
  item it serves (main redeems the tickets in its web dashboard server, dashboard_auth/native_http.py, and on its
  desktop's WebSocket wire; main's desktop reads a failing probe as an older Hermes and falls back to `serve
  --isolated`, also a plain sentence here) = my answer to LEAD-1219 item 9, behaviour unchanged; 5a585e6170
  Pool.select/reserve/rotation save lapsed benches as ok (main's clear_expired; replay red
  tmp/cli-v1/replay-lapsed.txt); 38811daa9c recovery harness keeps status last (MY regression from ee80282473:
  test_model_plan_limits_vs_main x4 compared {} with 400/402); 0ea4aa8d48 _Git.run_program kills the whole
  group at the deadline (main 605037755a; test_services_install_remote_probe red before, green after;
  version differential green). Rerun at 64d714adff (tmp/cli-v1/rerun-mp6.txt): profile delete flakes under
  load (passes 14/14 alone; not in my delta), setup x3 = env (the wt2 venv has faster_whisper: ours "Local
  Whisper" available, main's env not), cli_slash context_all = slash's (not in my delta). My branch's delta vs
  integration is 29 files (git diff --stat rewrite/first-principles): MP5 631e0dc1bb is IN integration.
  RUNNING: model suites at 38811daa9c (tmp/cli-v1/model-lapsed.txt). For shipping (not changed by me):
  services/update/checkout.py Tree.git("fetch", timeout=300) has the same timeout-kills-only-git leak.
- 15:00Z: 40cc8cb845 `hermes usage` Codex pool all benched/dead -> main's "every configured credential is cooling
  down or disabled" (db442745f0 replayed red; the 429 cooldown case is a strict xfail = the quota probe, item 3b).
  checks.sh at 40cc8cb845 clean (tmp/cli-v1/checks-mp6d.txt; `just types` 1 row = desktop-v1's renderer casts).
  Model suites at 38811daa9c (tmp/cli-v1/model-lapsed.txt): only 2 recovery timing F (core's, LEAD-1219 item 10).
  IN PROGRESS (uncommitted, rw/cli-v1b): the Nous account layer + `portal info/status/tools`:
  src/hermes/model/nous_account.py (Account from the stored login: JWT claims when >60 s left, else GET
  /api/oauth/account via nous_portal; pool oauth row / inference key / none), src/hermes/services/tool_gateway.py
  (main's get_nous_subscription_features: 7 feature rows, Probes for harness/chromium/faster-whisper/modal login;
  image_partner), cli/commands/portal.py info/tools (main's _cmd_status/_cmd_tools words), paint.MAGENTA;
  nous.ACCESS_SPEC (a Portal-account renewal names no agent_key, as main's resolve_nous_access_token; used by
  nous_portal.request = desktop billing too); test SHIM (test_model_auth_vs_main) now connects urllib hops
  underneath instead of rewriting the URL (main's credentialed opener had been dropping Authorization and
  X-Original-Host on the shim's origin change). tests/differential/test_cli_portal_info_vs_main.py: 39 home
  cases x info/status/tools + 6 expiring-token (account API) cases, all green. RUNNING: shim suites
  (tmp/cli-v1/shim-suites.txt). Then: billing suites (test_rpc_billing_vs_main, test_rpc_billing_writes,
  test_model_nous_owner, test_profile_accounts, test_cli_status_full), commit, replays.
- `gateway tickets` (LEAD-1219 item 9): OPEN QUESTION FOR THE LEAD (see "For the overall lead", item 0).
- MP6 NOT RECORDED. CANDIDATE = rw/cli-v1b 82cb4f18e4 (the tip, 2026-12-19 12:45Z). DO NOT MERGE b089a3472c: it
  holds 27e9db42e8's seed change without 553f4ebe93 (an env CLAUDE_CODE_OAUTH_TOKEN stops resolving, for usage
  and turns, once its row is written; MP5 does not have that fault) and the container rows without 667d308dec.
  Evidence: checks.sh at c7e2999b05 clean (tmp/cli-v1/checks-tip-c7e2999b05.txt; `just types` 3 rows = base's);
  each commit's differential + replays (below); the doctor/status/probes/entry/credentials/auth/logins/usage
  suites at c7e2999b05 (tmp/cli-v1/tip-c7e2999b05.txt, 297 tests): 6 F = the lightpanda differential (main
  found a Chromium in two short runs and none in the long run minutes later; CAUSE NOT FOUND: something changes
  what main sees in the shared baseline store; the test now pins Chromium on both sides and main's "not needed:
  browser.engine is lightpanda" row is built, 82cb4f18e4, 8 cases green at 82cb4f18e4), 1 F = test_cli_entry[completion bash]
  (integration's --migrate-configs, lead item 6), 3 E = teardown "left processes" that are main's own python
  (baseline-home venv) under load, each passes alone. The full suite at b089a3472c (below) covers the merge
  and everything before it; full suite at the tip pending.
  Full suite at b089a3472c, read 12:50Z (in flight; shard 0 done: 1407 tests, 5 F, 5 E): repl secret/slash-confirm,
  repl consent [terminal-ui] x3 (the UI exits 1 at the consent prompt), tui_busy x2 setup: REPL/terminal UI,
  not mine; teardown leftovers in test_agent_images_vs_main x2. UNEXPLAINED IN MY AREA:
  test_cli_console_vs_main::test_console_piped_matches_main[reads] left a git process at teardown (which side
  started it is not in the log): MP6 stays unrecorded until this is read. Shards 1-5 had ~47 F/E at 12:50Z,
  positions in the shard logs, names not yet mapped (their file lists are in the running pids' cmdlines; or
  read shard-N.xml when each ends).
  b089a3472c (integration 25c222ef28, batch 19, merged into rw/cli-v1b at 10:54Z; conflicts
  in REASONS, agent/prompt __all__, cli/table/profile.py, gateway/commands.py imports, doctor/host.py: both
  sides kept, _wal_reset_vulnerable now hermes.store.maintenance's). Content on top of MP5: usage Codex +
  Claude OAuth windows (usage finished: replays, 90.2% branches, 3 shuffles), auth refresh pool reason,
  gateway tickets left out, console memory-reset pty test, Codex header function, doctor: Gateway Service
  linger, plugins turned off by an update, ssh backend, inside a container (each was a refusal), seed env
  Claude OAuth as oauth rows.
  checks.sh at b089a3472c (tmp/cli-v1/checks-mp6c.txt): ty, ruff, boundaries, patterns, slop 0, type counts 0,
  just typecheck/lint/fmt-check 0; `just types` 3 rows = base's (panels/desktop). mp6-targeted was stopped
  (the dev tree changed under it). THE FULL SUITE IS RUNNING AT b089a3472c: the queued full-mp5 took slot 2
  at 11:09:23Z, after wt2/cli-v1 moved to b089a3472c at 10:54:49Z (reflog; tmp/cli-v1/full-mp5/RUN names
  b089a3472c); results in tmp/cli-v1/full-mp5/shard-*.log + junit. The area set (area-mp6b, same commit) was
  stopped at 24% (0 F, 1 E around 9%) to halve the load: the full suite covers it. MP6 waits on the full
  suite's summary (classify every F/E: mine, environment, or main's), then the parity ledger over its
  results. Do not move wt2/cli-v1 until the full suite ends.
  After b089a3472c on rw/cli-v1b (MP7 material, each with its differential): 667d308dec doctor for a packaged
  install (image/Nix/Termux: "Hermes command managed by <method>" + the method's repair step; 4 cases);
  553f4ebe93 an env-seeded oauth row is not looked up as a stored grant (the 27e9db42e8 seed change had made
  CLAUDE_CODE_OAUTH_TOKEN stop resolving once `auth list` wrote its row; replay red); 504d2414a6 usage with a
  pool-only Codex login (2 cases). Recovery "refresh is refused" scenarios (Nous, Codex) green at the tip with
  the pool-reason branch (tmp/cli-v1/recovery-refused.txt). 0ca052a4d7 doctor with browser.engine: lightpanda
  (main's shadow/binary rows; 7 cases); 4e3ebbe8fe doctor's Kimi Code probe (new file
  test_cli_doctor_probes_vs_main.py: 8 cases, requests compared through the shim; UA replay red); 924014fde7 +
  25f5408093 doctor's Anthropic probe for a subscription/setup token (Bearer + main's betas, the long-context
  retry; model.wire.anthropic.oauth_key split out of oauth(route); 16 cases; beta replay red;
  tests/property/test_model_anthropic_wire.py green); d642a0bdeb doctor: a session reset plugin only named in
  plugins.enabled gets main's notice (5 cases; still refuses when it is installed and on); 82cb4f18e4 Chromium
  "not needed" under the lightpanda engine + the lightpanda differential pins Chromium.
  Ledger `--check` at the dev tip: ratchet holds. test_cli_table: 1 F = integration's (lead item 6).
- INCIDENT 11:35-11:45Z (mine): a `t.sh` call whose file glob matched nothing ran pytest over the whole tree
  in wt2/cli-v1b, outside full-suite.sh, for ~10 min; killed by my worktree path, no processes left. Guard: check
  a computed file list is non-empty before calling t.sh.
- MP5 RECORDED (2026-12-19 09:50Z) = rw/cli-v1b 631e0dc1bb, FULL SUITE PENDING (LEAD-1215 item 1; integration
  d2b7a2f0f0 merged, it has not moved). Contains MP1-MP4 + everything below + since 8c5d844e03: cron
  pause/resume/run in main's console words (4a3fa42a86); console `sessions list`/`stats` in main's console words
  (SessionFilter +include_hidden/+local_rows; REASONS row: no state.db answers empty where main tracebacks); the
  secret-source start-up report runs before the CLI log files exist (main applies sources before setup_logging:
  its warnings reach the terminal; 4 secrets_report + 1 secrets_status cases were red since the CLI file logging);
  test_cli_entry `_unbuilt` skips leaves with a required flag group (it had picked `gateway tickets`, exit 2).
  Checks: checks.sh at 631e0dc1bb tmp/cli-v1/checks-mp5c.txt (at 4a3fa42a86+entry fix checks-mp5b.txt: ty, ruff,
  boundaries, patterns, slop 0, type counts 0, just typecheck/lint/fmt-check 0; `just types` 3 rows over =
  base's, panels'/desktop's per LEAD-1219 item 3, none mine). area-mp5 (8c5d844e03, killed by the 15-12 stop,
  no summary): its F/E all classified: 9 teardown "left processes" = main's own children under the sync(2)
  hang; secrets x5 + test_cli_entry = mine, fixed in 631e0dc1bb (tmp/cli-v1/rerun-mp5.txt green);
  slash-confirm passes; test_cli_vault_vs_main fails on the venv (keyring installed in wt2 venvs: ours says
  "no OS keychain reachable", main's env lacks keyring: "feature not installed"): environment, not code.
  Console differential 16 seeds + no-history + the 4 earlier cases green (tmp/cli-v1/console-sess.txt).
  MP5 = 631e0dc1bb IS THE LAST RECORDED MERGE POINT (full suite pending). Its area rerun (area-mp5b) never
  completed (stopped at 47%); its full suite was never run at 631e0dc1bb (the queued run took b089a3472c).
- MP5 CANDIDATE details (superseded by the line above): tip was rw/cli-v1b 8c5d844e03 (64761ad151 + Windows
  Ctrl+C kept for `proxy start`, the logins harness back to its own defaults, the 401 resend with a second
  token, the wildcard-bind proof b7ea7a7759, strict xfails for the tls normalization and console cron lines).
  (was: 2026-12-15 03:35Z) = rw/cli-v1b 64761ad151 (integration d2b7a2f0f0 merged; it has not moved
  since). Content on top of MP4: `hermes proxy` (providers, status, start; Nous Portal + xAI Grok OAuth
  upstreams, hermes.services.proxy); the model fixes its differentials found, each as main: xai-oauth chat
  requests to cli-chat-proxy.grok.com now carry the Grok Build client headers (main de18c4b415; without them
  an xai-oauth chat could not run), a Nous refusal that says "reused" keeps the Portal's own code, a refused
  refresh writes no empty credential_pool list, a refreshed Codex/xAI pool row takes only the new pair;
  `hermes console` (the curated command REPL); repl/modals import lifted; profile table strings deduped.
  Checks at 64761ad151: checks.sh all clean (tmp/cli-v1/checks-mp5.txt: ty, ruff, boundaries, patterns, slop
  0 rose, type counts 0 over, just typecheck/lint/fmt-check 0). Targeted, all passed: test_cli_proxy_vs_main
  (16) + test_cli_proxy_start_vs_main (6), test_cli_console_vs_main (4), test_model_recovery_vs_main +
  tests/integration/test_model_recovery.py (tmp/cli-v1/recovery-px.txt, the new xAI scenarios included),
  model credential suites (test_model_auth_logins/auth/login_states/free_tier_vs_main, integration
  model_credentials/nous_refresh/tools_connectors, property model_credentials_refresh: tmp/cli-v1/model-px.txt,
  240, 0 failed), test_cli_repl_modals, test_cli_table property. Fix replays red: proxy 5 (ce7f805869,
  4b1ff38e51, 93591eccb5, 4acad5db4f, c30ec25ec7; tmp/cli-v1/replay-proxy.txt), de18c4b415 (headers dropped:
  both xAI recovery scenarios red), console 3 mutations (tmp/cli-v1/replay-console.txt). Three shuffled
  single-process runs (seeds 11/22/33) of the proxy files + modals: 0 failures, 0 threads left
  (tmp/cli-v1/shuffle-px/). Branch coverage services/proxy + cli/commands/proxy.py: branches 75/98 = 76.5%,
  statements 377/441 = 85.5% (tmp/cli-v1/cov/). FULL SUITE PENDING (LEAD-1215 item 1): queued since 02:35Z in
  wt2/cli-v1, now fast-forwarded to 64761ad151 (scripts/full.sh full-mp4c, log tmp/cli-v1/full-mp4c.txt); both
  host slots busy. The cli area set ran in the dev tree while it moved (tmp/cli-v1/area-mp4c.txt, F/E to read
  when it ends; not evidence for either tip).
- MP4 (superseded by MP5, which contains it; 2026-12-15 02:40Z) = rw/cli-v1b d257de6a7c (integration d2b7a2f0f0 merged; conflicts
  table/browser.py and tools/exec __all__, both sides kept). Content: everything of MP1/MP2 (curator parity,
  debug/doctor fix+live/usage/portal, version fixture, CLI file logging, pause holds -z/-Q/-q, stream-json
  Session line) + journey, verify, serve, webapp, peer, hermes.core.silence, table module-string dedup, gateway
  start-at-login (service-status, install/uninstall --decline, --keep-running), gateway migrate-legacy, the
  `(check .env)` wording fix. Checks: checks.sh clean at d257de6a7c (tmp/cli-v1/checks-mp4c.txt: ty, ruff,
  boundaries, patterns, slop 0, type counts 0, just typecheck/lint/fmt-check 0); browser real-profile
  differential 9 passed (plugins' two leaves on my hand-resolved table); area set: tmp/cli-v1/area-mp4c.txt
  (RUNNING). Shuffled runs (3 seeds) were done at 893dfc297a (see the older entry below). FULL SUITE PENDING
  (LEAD-1215 item 1): queued 02:35Z detached in wt2/cli-v1 at d257de6a7c (scripts/full.sh full-mp4c, log
  tmp/cli-v1/full-mp4c.txt); both host slots busy.
- (old) MP4 CANDIDATE 893dfc297a: its queued full suite waited 6 h for a slot and never ran; I stopped it at 02:16Z
  (its tree also lacked the sync(2) fix). Shuffled runs at 893dfc297a (seeds 11/22/33, scripts/shuffle.sh, logs
  tmp/cli-v1/shuffle/s*/): journey+verify+peer+gateway_login_service+left_out+gateway_service, 0 failures, 0
  threads left; s11 had 2 teardown errors "left processes running" = main's own detached re-exec child.
- Host leftovers, not mine to kill (LEAD-1215 item 11): pids 2131429 (`hermes import` of an old suite run) and
  2371115 (`hermes gateway run`) from wt2/cli-v1, in D state since ~19:40Z on 14-12 (the sync(2) hang).
- MP3 NOT RECORDED (its suite could not finish under load).

## Progress board (cli, 2026-12-19 15:50Z) -- the lead reads this
- Recorded: MP5 = 631e0dc1bb (in integration). MP6 = rw/cli-v1b cc5be5cc9c (16:10Z; area set still running).
- New since MP5 (user-visible): `hermes usage` for Codex/Claude OAuth/OpenRouter/Anthropic key incl. "every
  configured credential is cooling down or disabled"; `hermes portal info|status|tools` (was NotBuilt: the
  account's Tool Gateway routing, as main's); doctor no longer refuses 11 situations (list in MP6 entry);
  `proxy status` and turns save lapsed benches as ok; `hermes --version` never leaves git helpers behind.
- Built after MP6: `hermes cloud` / `cloud list` (815b187ca3). Not built (mine): `cloud transfer|undo` (main
  hermes_cli/cloud_agents transfer.py + passes/machines/state: backup + import --keep-host on the agent), send (gateway's outbound seam), computer-use screen (persistent Display
  hold: bots/desktop), gateway migrate/enroll (owner questions), `chat -q` linger (core session flag), Codex
  quota probe (model, lead item 3b), remaining doctor refusals (list under Since MP5).

## Since MP5 (dev tree rw/cli-v1b, not yet a merge point)
- 1ea8a6395a: `hermes usage` Codex windows (test_cli_usage_codex_vs_main 13; replays red: no workspace headers,
  positional labels #65387, tmp/cli-v1/replay-usage.txt); `auth refresh` refusal as main's pool
  (credential_pool_refresh_failure, active_provider set, no tls normalization; test_nous_refresh_refused x3);
  `gateway tickets` left out (REASONS row, test_cli_left_out). Model suites with the oauth change running:
  tmp/cli-v1/model-pool.txt (2 F seen in test_model_recovery_vs_main so far: read and classify).
- Found (model layer, not fixed): an openai-codex route with model.base_url off chatgpt.com gets no ChatGPT
  token here (route Binding keeps a sign-in's token on its host); main sends it (chat and usage). No REASONS row
  names it: for the lead.
- 27e9db42e8: `hermes usage` Claude OAuth windows (4 cases in test_cli_usage_oauth_vs_main, the renamed file);
  seed types an env `sk-ant-oat` token as an oauth row (main's _normalize_pool_auth_type). No NotReady path
  left for the four usage providers (not complete: see the cooling-down pool under lead item 3b).
- 8301013390: console pty test of a confirmed family command (memory reset --yes injected).
- RUNNING: tests/differential/test_model_recovery_vs_main.py at 27e9db42e8 (tmp/cli-v1/recovery-1219.txt): 3 F
  so far; suspect the pool-reason branch in oauth._sign_in_again (active_provider set / settle skipped) for the
  turn's recovery. Read, fix or narrow to `auth refresh`, then rerun the model suites (list in MP5 line).
- computer-use screen: the RPC has display.status/start/stop, but a Display is held only while a connection
  uses it (tools/desktop/screen `_Displays`), so a CLI `screen start` would end with its connection; main's
  screen outlives the command. Needs the bots/desktop owners' decision (persistent hold) before building.
- 071a6d4027: the model wire/image copies of the Codex workspace headers now call login.codex.account_headers.
- c7e58bb227: `hermes doctor` with a gateway systemd unit no longer refuses: main's "Gateway Service" linger
  section (8 differential cases); account_usage.NotReady and usage's NotBuilt branch removed.
- Model/usage suites at 27e9db42e8: all pass (tmp/cli-v1/model-mp6.txt). Recovery file alone: 5 retry-timing
  cases fail under load ("retried after 1.75s of a 2.9s delay"), each passes alone at the tip and at MP5: a
  load flake of the timing assertion, not the oauth change.
- Gateway answered "From gateway (2026-12-19 ~11:00)": the outbound send seam is theirs; `hermes send` waits on it.
- Answered harness-tools (plans/harness-tools.md "From cli"): `terminal.oneshot_completion_wait_seconds` = main's
  `chat -q` linger for notify_on_complete/async results (follow-up turns). This build opens `chat -q` with
  oneshot=True (no async delivery). Mine to build once core gives a session flag apart from `oneshot`.
- Doctor refusals still open at c7e2999b05 (`grep -n "raise NotBuilt" src/hermes/cli/commands/doctor/*.py`):
  macOS, Windows, a WAL-reset SQLite, other terminal backends, s6, managed scope key counts, OIDC dashboard
  sign-in, quoted lists in config.yaml, the session reset plugin installed AND on, stuck scratch prune,
  serve/dashboard units (main's serve_cutover rows: depends on the left-out Webapp), a plugin in both lists
  (main judges discovered manifests by its loader's keys; needs a plugin both builds discover), a WAL database
  to convert, a command off PATH named in a startup file, the Bedrock and Azure Entra probes, an Anthropic
  gateway, /anthropic-Azure-Google probe surfaces (main's dual-surface host lists), unreadable config.yaml (main
  runs on defaults, backs the file up, prints ruamel's parse error in two rows), resolver-refused model section.
- b6cd9b68c4: the linger row asks hermes.gateway.commands.unit_installed (boundaries flagged the reach into
  gateway.service.systemd). checks.sh at c7e58bb227 (tmp/cli-v1/checks-mp6.txt): all clean but that boundary
  row, now fixed; `just types` 3 rows = base's (panels/desktop).
- `hermes usage` subsystem (all but the cooling-down Codex pool): 5 of main's fixes replayed red (9cec4acdd8 Anthropic 401 retry, 8cfff4b801
  never bench what usage cannot refresh, 8ed3b61e29 reason phrase, 5685b4ea9e windows by duration, 5cccd1f329
  stdout empty on failure; tmp/cli-v1/replay-usage2.txt); branch coverage services/account_usage +
  cli/commands/usage 74/82 = 90.2% (statements 280/298; tmp/cli-v1/cov-usage/cov.json, measured through a
  removed .pth hook in the dev venv; coverage 7.18 stays installed there); shuffled runs s11/s22/s33
  (usage files): 0 failures, 0 threads left (tmp/cli-v1/shuffle-usage/).
- e5e6b436c2: doctor's "Plugins Turned Off by an Update" section (was a refusal); ca541eea76: doctor's SSH
  backend rows (was a refusal); 7c5edf44f5: doctor inside a container (was a refusal). All differential
  (test_cli_status_vs_main: 2 + 3 + 3 cases).
- area-mp5b stopped at 47% (one F seen, not named): superseded. wt2/cli-v1 fast-forwarded to b6cd9b68c4; area
  set for MP6 running there (tmp/cli-v1/area-mp6.txt); the queued full suite (full-mp5.txt, still waiting for a
  slot) will read wt2/cli-v1 at b6cd9b68c4, so it is MP6's evidence when it runs. Do not move wt2/cli-v1.
- area-mp6 at b6cd9b68c4 stopped at 15% (3 E at the start, in test_cli_approvals_vs_main by its order: rerun in
  mp6-targeted) when integration moved; superseded by the MP6 candidate above.

## DONE 5b2aa796b5/e92beacb69: the Nous account layer (portal info/status/tools). Design notes kept below
main: hermes_cli/nous_account.py (794) `get_nous_portal_account_info()` -> NousPortalAccountInfo (source jwt |
account_api | inference_key | none | error; tool_access {coverage, entitled}, subscription, paid_service_access,
usage windows), 60 s cache keyed by portal+token; reads the access JWT's claims first (min 60 s TTL), else GET
<portal>/api/oauth/account; inference-key pool rows; hermes_cli/nous_subscription.py (727)
`get_nous_subscription_features(config)` -> per feature (web, image_gen, video_gen, tts, stt, browser, modal)
managed_by_nous / active / current_provider from config selections (`use_gateway`, `<section>.provider`), env
keys and entitlement coverage (TOOL_COVERAGE_CATEGORIES). portal_cli `_cmd_status` (auth block from the
refresh-free local snapshot + Tool Gateway rows), `_cmd_tools` (static _CATALOG x feature state). Nothing in this
tree reads /api/oauth/account or the JWT's tool_access (rpc/handlers/billing.py reads /api/billing/* for the
desktop). Plan: hermes.model.credentials.nous_account (typed AccountInfo, from the stored login: JWT first, then
the account API over the credential's own transport), hermes.services.tool_gateway.features(config, environ,
account) shared by portal and setup; differential vs main with the StandIn shim (JWT-only, account API,
signed out, guest). core-v1.md's /billing ask (slash) needs the same AccountInfo: tell core/slash when it lands.

## State (2026-12-19 15:55Z, for a resumed session)
- Worktrees: wt2/cli-v1b = dev tree (tip e92beacb69, clean); wt2/cli-v1 = suite tree at 581af13ff4 (the area
  set for MP6 runs there: tmp/cli-v1/area-mp6e.txt). When it ends: classify F/E (mine / env / others'), ff
  wt2/cli-v1 to the tip. MP6 = cc5be5cc9c is recorded. No full suites (integration-only, LEAD-1219 11).
- Commit gate: `ruff check <files> && slop.py --check && py_types.py --check && boundaries.py && git commit`.
- Fake secrets: never a token-shaped literal in a test (LEAD-1219 item 12).
- NEXT: (1) read area-mp6e.txt when it ends; classify; note it under MP6. (2) portal subsystem pass DONE
  (replays, 83.7% branches, shuffles). (3) `hermes cloud list` then transfer/undo (main hermes_cli/cloud_agents: read accounts.py
  session_for (Cloud-scope token exchange), portal.py discover, transfer.py) -- build list first.
  (4) Codex quota probe if the lead says yes (item 3b).
- (older) - NEXT: wait for full-mp4 and record MP4; then proxy (design note under MP-D) or console; ask the lead the MP-C
  owner questions. DONE (fd4c7cc8d6): MP-C start-at-login slice. Was: MP-C as ONE slice (advisor): `gateway service-status --json` (desktop apps/desktop/main/gateway-service.ts
  calls it; today exit 69 = "unsupported", safe) TOGETHER WITH `install --decline` (today it INSTALLS a unit:
  gateway/commands.install never reads decline), `uninstall --decline`, recorded gateway.service_install_choice,
  `_uninstall_other` honouring keep_running, main's "Start at login is off" wording. main:
  hermes_cli/gateway_setup_service.py (service_status, with_service_choice, disable_login_service,
  record_installed_choice, service_unavailable_reason incl. WSL `_wsl_systemd_operational`). Test with a stand-in
  systemctl on PATH (both sides), HERMES_MANAGED, no systemctl; one JSON line; tree unchanged; probe failure exit 1.

## For the overall lead (cli, 2026-12-19 16:00Z) -- read first
0. `hermes gateway tickets`, an open question (your item 9 said build unless it only serves a left-out item).
   Evidence: no client in this build calls it (this desktop runs `gateway attach --start --json` per connect,
   over SSH too). Only main's desktop does, against an upgraded host: its `tickets --serve` mints
   `native-http`/profile grants that main redeems in its web dashboard's server (dashboard_auth/native_http.py)
   and an `interactive` ticket for main's WebSocket wire; this gateway serves neither. A failing `--probe` makes
   main's desktop fall back to `serve --isolated`, which this build also answers with one plain sentence.
   Against: SPEC keeps "the desktop's use of [the dashboard's] REST features", which is what native-http serves
   for main's desktop. Today: one plain sentence, exit 1, REASONS row 07cfdc94ef (behaviour unchanged). Decide:
   keep as left-out (main's desktop against an upgraded host gets a plain refusal), or build a ticket channel
   for a client this build does not ship.
1. Found this session, not mine (each one line): (a) services/update/checkout.py Tree.git("fetch", timeout=300)
   uses subprocess.run(timeout=): a timeout kills git, not its remote helper (shipping; same fix as 0ea4aa8d48 /
   main 605037755a). (b) test_model_auth_logins_vs_main reads its clock at import (NOUS_TOKEN exp NOW+7200, a
   qwen expiry +1 h): a shard over 1-2 h lets them lapse, the class of the xAI flake I fixed in the proxy test.
   (c) test_cli_profile_vs_main delete cases fail under load (a different case each run; 14/14 pass alone; not
   in my delta). (d) test_services_setup_vs_main x3: wt2 venvs have faster_whisper, main's env not (env, like
   keyring for vault). (e) test_cli_table completion + test_cli_entry[completion bash]: update's
   --migrate-configs/--complete-from-main/--sync-skills still leak into bash completion (integration's).
2. Model-layer edits made for W2 this session (each with its differential): Pool saves lapsed benches as ok on
   select/reserve/rotation (main's clear_expired); nous.ACCESS_SPEC (an account renewal names no agent key);
   Portal.request(renew_on_401=False) + Refusal.signed_out; hermes.model.nous_account (new).
## For the overall lead (cli, 2026-12-19 11:20Z, updated 12:50Z)
0. MOST URGENT: item 5, a damaged pack in the shared repository (the loose object I wrote must stay until a repack).
1. Three REASONS rows added on my authority (please confirm or overrule): console `sessions list/stats` with no
   state.db answers as an empty history (main: traceback); `hermes gateway tickets` left out with one sentence
   naming `gateway attach` (not on SPEC section 6's left-out list: this one needs your yes); Codex usage after a
   refused renewal records the refusal as a turn does (main keeps the dead pair and seeds a pool row).
2. Model-layer edits made for W2 (each differential-tested): oauth.POOL_REFRESH_FAILURE branch in _sign_in_again
   (active_provider set, no settle; used by `auth refresh` and the turn's recovery, whose refused-refresh
   scenarios stay green); seed.pool_auth_type (an env `sk-ant-oat` token is an oauth row) and query._from_row
   (an env-seeded row carries no stored grant: 553f4ebe93 fixed my own regression); login.codex.account_headers
   (the wire's and image tool's copies call it); store.sessions.SessionFilter +include_hidden/+local_rows;
   gateway.commands.unit_installed; services.install.method_update_command/NIX_METHODS;
   model.wire.anthropic.oauth_key (split out of oauth(route)); tools.browser re-exports LIGHTPANDA_INSTALL;
   credentials.query._from_row (an env-seeded row carries no grant).
3. Gaps found, not mine to close alone: (a) an openai-codex route with model.base_url off chatgpt.com gets no
   ChatGPT token here (route Binding keeps a sign-in's token on its host); main sends it, for chat and usage.
   (b) main's Codex "quota restored upstream" probe (auth_codex._probe_codex_pool_entry_quota_restored +
   clear_codex_pool_quota_cooldowns): with every pool row cooling down main asks the usage endpoint and resumes
   when the quota came back early (banked reset, upgrade); this build waits for last_error_reset_at, for turns
   and `usage` ("no credential is configured" where main shows the windows). No REASONS row names either.
4. Environment, not code: test_cli_vault_vs_main fails in wt2 venvs (keyring installed; main's env lacks it);
   test_model_recovery_vs_main's retry-timing cases fail under host load and pass alone.
5. SHARED REPO (found 11:48Z): pack-0a149a7c94236628c0e2cf13e9c07ed0aba95090.pack (42 MB, mtime 11:47Z today)
   holds a corrupt entry at offset 17237285: blob 0a54908a9b... = contracts/desktop/golden/flow-settings-
   portal/session.png, the version both rewrite/first-principles and rw/cli-v1b point at ("inflate: data stream
   error"; `git cat-file -p` and checkouts of that path failed). I wrote the same bytes back as a loose object
   (hash checked against the id from wt2/cli-v1b's working copy; atomic rename; additive only). Every one of
   the pack's 5957 objects reads now (git falls back to the loose copy after an error line). The pack itself is
   still damaged, and the loose object .git/objects/0a/54908a9b... MUST STAY until someone repacks (a repack
   then drops the bad copy). The mtime says nothing about when the pack was written: git bumps it whenever an
   object it holds is written again (my `hash-object -w` attempt did that). Whoever owns repository
   maintenance: repack when no worker is running git; the cause is unknown.
6. test_cli_table::test_completion_is_a_function_of_the_table_alone (bash only) fails since b7b6e3bb2b (update,
   in integration): it added the hidden `--migrate-configs` to `hermes update`'s table row. The bash golden is
   main's completion, which lists every option string of a flag-only command, suppressed ones included (main's
   hermes_cli/completion.py), and main's update has no such flag; zsh/fish list no flags, so they still match.
   An internal handshake flag is leaking into the user-facing completion. For update's owner: keep the
   handshake out of the table (an environment variable, or a separate internal entry point), or regenerate the
   golden with a REASONS row. Not changed by me: completion.py, table/update.py and both completion goldens are
   identical between rewrite/first-principles and rw/cli-v1b. Also fails test_cli_entry[completion bash].
7. Something changes what main's doctor finds in the shared baseline runtime store between runs minutes apart
   (Chromium found, then not): differentials that read main's pm store are not hermetic.

## For the overall lead (cli, 2026-12-14 19:40 UTC)
- REASONS rows added this session on my authority: journey labels printed as written (main: MarkupError on `[/x]`);
  journey `--reveal 0` reveals none (main: 0 read as unset); verify stops a timed-out phase's whole tree (main
  leaves make/sleep running); `hermes serve` and `hermes webapp` (+register/password) print one plain sentence
  and exit 1.
- To decide (operator): serve and webapp. SPEC section 6 drops the web dashboard, not the Webapp by name; W2 lists
  `serve` as to-build. My call: both go with the dashboard (main's serve IS its dashboard server run headless; the
  Webapp sits behind the dashboard's sign-in; plans/compat.md already records webapp-not-served; this build's
  desktop attaches to the gateway, so nothing needs either). Reversible: the rows and flags stay. `gateway migrate
  --backends --apply` (moves a dashboard/serve backend to the gateway's Webapp) follows the same answer.
- Public surfaces I widened: `hermes.tools.exec.spawn` (services.verify runs phases through it),
  `hermes.agent.prompt.coding.verify_commands` (public, same list the workspace block shows), `hermes.core.silence`
  (main's response_filters silence rule; the gateway lacks it: note in plans/gateway-v1.md).
- Gaps found in others' areas (notes left): gateway delivers silence markers as text (gateway-v1.md); the
  verify-on-stop guard + evidence ledger are missing (core-v1.md); no send_message tool exists (blocks `hermes send`).
- Slip to report (2): at ~19:05Z I ran `pkill -f 'sleep 30'` host-wide (meant for my own verify test's leftover);
  it matched 21 processes including my own shell (exit 144): any other worker's process with "sleep 30" in its
  command line got SIGTERM. Since then every kill goes by exact pid or a bracketed pattern of my own paths.
- Slip to report: at ~19:00Z I ran `.venv/bin/hermes serve --status` once without HERMES_HOME (read-only command,
  it printed the left-out sentence; it may have read ~/.hermes/config.yaml). Since then every run goes through
  the wrappers.

## For the overall lead (cli, 2026-12-14 11:05 UTC)
- REASONS rows added on my authority (rw/cli-v1b): `curator usage` with a text counter prints where main stops
  with a ValueError; CLI log files are lazy (a read-only command leaves the home untouched; main leaves empty
  agent.log/errors.log); a turn held by `hermes pause` stores nothing (main stores the person's message).
- To decide: compat row log-lines-are-the-implementations: `hermes logs` on a display-only profile says not found
  where main shows its own boot INFO line.
- Handed back: users' resume-route ask (2026-12-13 20:05): agent/setup.py `_session_route` resolves a stored
  provider that has no credentials (nous) and the resumed turn fails 402; main keeps the ambient credentials.
  Route selection, not CLI code.
- Base, one line: tests/e2e/test_plugins_cli.py::test_a_plugin_slash_command_in_the_chat_repl[terminal-ui] fails at
  b8d98a12b5 too (pty timeout); not yet checked at the integration head alone.

## For the overall lead (cli, 2026-12-14 after the power cut): push protection fixed, both branches ready to push
- tests/integration/test_debug_diagnostics.py builds its fake credentials at run time ("-".join(("xoxb", ...)), same
  for the sk-proj and ghp_ ones). Rewrote the never-pushed commits with git filter-branch (8b83c43534..rw/cli-v1b):
  d27a2aa7b1 -> 213cbe97bd, d1256621f8 -> 5c3d6caf0e, dd286d84b0 -> 7e8e7ef273, 2783b42a33 -> 424137472f, the wip
  78e95a419a -> 0c61102899 (verified and reworded). Each new tip differs from its old one only in those fixture lines.
  `git log -p rewrite/first-principles..rw/cli-v1b | grep -P 'xoxb-\d'` finds nothing. rw/cli-v1 moved to
  424137472f (its worktree was clean). The filter-branch backup ref was deleted; old heads in
  tmp/cli-v1/pre-rewrite-heads.txt. I did not push (briefs: local commits only): please push rw/cli-v1 and rw/cli-v1b.
- test_debug_diagnostics 5 passed at 0c61102899.

## Scope (from the kickoff, 2026-12-13)
Recount at bf52a6ce76 (`new_tree.py` -> `tmp/cli-v1/out/new_tree.json`): 98 help-only leaves + 10 handlers with a
NotBuilt branch; 74 `raise NotBuilt` sites. Owned elsewhere: sessions maintenance 12 + `sessions browse/delete`
branches and `profile install|update|info` (users), secrets 13 (plugins-v1), uninstall + update (shipping), lsp 6
(out of scope, operator decision 7), tui/repl/chat/oneshot NotBuilt (terminal). Mine: 44 leaves below.

Each item: recover main's behaviour + fix history (notes below), build with typed `Args` (no getattr on args;
config through kernel views), differential vs main on generated scratch homes, ledger row proven.

Correction (advisor): 77 help-only leaves at base (44 mine) + 21 group rows with no handler; group rows count
(main runs something for bare groups). Ledger = `contracts/parity/proofs.toml` + `scripts/parity/ledger.py`
(a differential test whose docstring/argv names the leaf proves it).

### MP-A1 (local, deterministic)
- [x] `clipboard image` (b13da376d9; test_cli_clipboard_vs_main 28 cases)
- [x] `monitoring`, `monitoring status` (b13da376d9; test_cli_monitoring_vs_main 21)
- [x] bare groups: kanban, kanban boards, skills snapshot, skills tap, browser, codex-runtime, security (b13da376d9;
      test_cli_bare_groups_vs_main 7)
- [x] egress section in `hermes status`: nothing to add. main's `hermes status` has no egress section (only `/status`,
      cli_session_mixin.py:373), and `/status` has it already (cli-migrate, hermes.tools.exec.egress.report).
- [x] `journey`, `journey list|edit|delete` (5065842651 on rw/cli-v1b; test_cli_journey_vs_main 8 cases; renderer
      typed once as hermes.tools.knowledge.journey.timeline for /journey on any surface; REASONS rows: markup labels
      printed as written (main: MarkupError on `[/x]`), `--reveal 0` reveals none (main: 0 read as unset)).
- plugins pack bare: plugins-v1's (`plugins pack` refuses "not part of this build" in plugins/commands.py:320).
- [x] `curator` status/usage/pin/unpin/lock/unlock/adopt/archive/restore/prune/list-unmanaged/list-archived as main
      (slash's ask 2; c6b544221a; test_cli_curator_vs_main 21 cases + text-counter REASONS row). Intent: main
      hermes_cli/curator.py + tools/skill_usage.py: status block `_print_curator_config`; a person's archive/restore
      ignores `locked` (the lock binds the agent and curator); lock resolves by folder, categorized path or
      declared name in any skills dir and is kept under the folder name; archive goes under the skill NAME, a
      collision gets "<folder>-<UTC second>"; restore takes the exact name or "<name>-<14 digits>" only; counts
      below 1 read as defaults (`_bounded_count`); prune idles from last activity else created_at.
### MP-A2 network leaves
- [~] `usage`: Codex windows built 1ea8a6395a; OpenRouter + every no-account answer + Anthropic API-key snapshot built (dd286d84b0, rw/cli-v1b;
      test_cli_usage_vs_main 13); Codex and Anthropic OAuth raise NotBuilt (need the model layer's per-row refresh
      on 401 and Codex identity headers: asked in plans/model.md). OpenRouter mirror base_url gets no key (model).
- [x] `proxy` (see the proxy entry below)
- [ ] `send` (needs the outbound send_message path without a gateway: gateway's)
- [x] `debug`, `debug share`, `debug delete` (d27a2aa7b1 on rw/cli-v1b; test_cli_debug_vs_main 14,
      test_debug_diagnostics 4)
- [x] `verify` (561558ee49 + c2a923b610 on rw/cli-v1b; test_cli_verify_vs_main 25 cases; hermes.services.verify;
      REASONS row: a timed-out phase's tree is stopped (main leaves make/sleep running); evidence ledger only with
      opt-in verify_on_stop, which this build lacks: note in plans/core-v1.md)
- [~] `console` BUILT (rw/cli-v1b 4b4610c0f3..64761ad151): engine, families, builtins, blocks, confirmation;
      tests/differential/test_cli_console_vs_main.py 4 cases (piped reads, refusals, off-tty confirmation, pty
      y/n); mutations red (tmp/cli-v1/replay-console.txt). 4a3fa42a86: cron pause|resume|run in main's console
      words ("<Action> job: <name> (<id>) [<state>]") through hermes.cli.commands.cron.manage (pty test vs main).
      DONE 631e0dc1bb: `sessions list`/`stats` in main's console words (16 generated homes). LEFT: a confirmed family command with --yes injected has no test yet (e.g. memory reset);
      main crashes (traceback) on sessions list/stats without state.db: ours prints the CLI's answer (REASONS
      row to add when those builtins get their own text). Found: `hermes bundles list` prints its long
      directory unwrapped where main's Rich wraps it (CLI drift, owner: whoever owns bundles).
      Intent notes (was: NEXT, started 2026-12-15 03:30Z). Intent (main hermes_cli/console_engine.py 890 lines,
      run_console_repl; fixes 69b049bc4a/9e9a401a6a/69f4da5f24/b7ee21c14e cron run gated on the stored record,
      050963f581 stopped migration says why, #78293/#83934 backslashes kept by the line splitter, 76d6b8226a
      export projection): a curated line REPL, not a shell. Prompt + banner only on a tty; EOF -> exit 0;
      `hermes` prefix dropped; shell syntax ($(, `, | < > ; tokens) refused; builtins help [cmd], history,
      clear (ESC[2J ESC[H), exit/quit; blocked tops (acp chat claw completion dashboard desktop fallback
      gateway gui login logout model moa oneshot proxy serve setup uninstall update whatsapp whatsapp-cloud)
      and pairs (config edit, profile alias, skills config/publish, portal login/open, kanban
      tail/watch/daemon/dispatcher/swarm/decompose/specify/gc, sessions delete/prune) with main's sentences;
      longest-prefix resolution (3..1 tokens), else "Unsupported Hermes Console command: <probe>. Did you
      mean: ...?" (difflib n=3 cutoff .45); mutating paths ask "<msg> [y/N] " on a tty, off a tty print
      "Confirmation required: <msg>" on stderr and exit 1; after a yes, nested prompts are skipped
      (--yes, import --force, checkpoints --force, plugins install --no-enable, skills install/reset/opt-out/
      repair-official --yes, memory reset --yes; auth add --type api-key needs --api-key); a command's
      output (stdout then stderr) capped at 20000 chars with "... output truncated (N bytes omitted)"; a
      non-zero exit is an error line on stderr (its message, else its text, else "Command exited with
      status N"). Families: _CLI_FAMILIES (dump debug prompt-size insights security backup import config
      tools plugins skills mcp memory auth pairing webhook hooks slack profile cron portal project kanban
      bundles checkpoints curator pets) + send; builtins status (footer stripped) version doctor logs
      sessions list/stats/export/rename/optimize/repair config show/path/set/migrate cron list/status/pause/
      resume/run profile. Plan: hermes.cli.commands.console, each command run as `hermes <argv>` for this
      profile (as slash/subcommands does through rpc.handlers.maintenance.perform), builtins mapped to their
      CLI command where main's text is the CLI's, own text where main formats it (sessions list/stats, cron
      pause/resume/run lines). Differential: piped stdin scripts both sides; pty for the confirmations.
- [x] `webapp`, `webapp register|password` left out with the dashboard (10961ad667: plain message, exit 1, REASONS row,
      test_cli_left_out); `serve` likewise, pointing at the gateway (0e188ebc57): the desktop attaches to the gateway.
- [x] `codex-runtime migrate`: left out with the Codex app-server runtime (SPEC 6.11): one plain sentence, exit 0, ~/.codex/config.toml untouched (checked 2026-12-19)
- [x] `portal`: bare/login, `open` (d1256621f8); `info`/`status`/`tools` (5b2aa796b5..cc5be5cc9c: Nous account
      layer + Tool Gateway routing, test_cli_portal_info_vs_main 68 cases). One-shot setup vs main: strict xfail
      (two wizard differences reported in plans/services-setup.md).
### MP-B peer (7): add, dm, list, remove, run, status, stop
- [x] all 8 rows (bare peer = list) built (f2188a2ff7, test_cli_peer_vs_main 16 cases vs a scripted peer gateway);
      hermes.core.silence = main's response_filters silence rule (gateway lacks it: note in plans/gateway-v1.md).
### MP-C gateway service (5): enroll, migrate, migrate-legacy, service-status, tickets
- [x] service-status + install/uninstall --decline + uninstall --keep-running (fd4c7cc8d6;
      test_gateway_login_service_vs_main 9; note in plans/gateway-v1.md). Left: tickets (main's desktop SSH
      tickets; this desktop uses `gateway attach`), migrate (multiplex convergence + --backends: Webapp question),
      enroll (relay connector creds).
- [x] migrate-legacy (f6368a30e4; 7 more cases in test_gateway_login_service_vs_main).
- [ ] migrate (main gateway_migrate*.py 7.5k lines): converges a main install's per-profile gateways (units,
      pids) onto the one host gateway, plus `--backends` (dashboard/serve backend -> gateway Webapp). This
      build's gateway is one host gateway by design, so what is left is the UPGRADE of a main host that still has
      per-profile units: that belongs with the upgrade bridge (W7/W8, plans/users.md / shipping.md). Ask the lead
      who owns it before building; `--backends` follows the serve/webapp decision.
- [ ] tickets: main's desktop-over-SSH ticket protocol; this desktop uses `gateway attach` (no caller here). Only
      an old main desktop against an upgraded host would call it. Candidate for a plain "not used by this
      version's desktop" message + REASONS row (ask the lead).
- [ ] enroll: relay connector enrollment (POST /relay/enroll with a Nous Portal or OIDC client-credentials
      identity token; writes GATEWAY_RELAY_ID/SECRET/DELIVERY_KEY [+URL, WAKE_URL] to .env). The rewrite's relay
      ("Team Gateway", gateway/relay_links.py) reads an identity+secret; check with gateway how it is provisioned
      here before building; the Nous token can come from hermes.model.credentials.connectors (Access, refresh).
### proxy (2026-12-15, BUILT on rw/cli-v1b e7687fccaa..6b7311511b; verifying for MP5)
- [x] `proxy` bare (usage on stderr, exit 0), `providers`, `status`, `start` (+ `list` is exit 2 on both: no row).
  hermes.services.proxy {upstream, server, sse}; cli/commands/proxy.py; table/proxy.py typed Args.
  Intent from main (hermes_cli/proxy + fix history): status resolves each login as a request would (Nous due ->
  one refresh POST, rotated pair stored, pool mirror seeded; refusal -> "credentials need attention (<Portal's
  words>)", recorded in the store's own transaction, nothing written back: 49ef0e9772); a profile borrows the
  root's Nous login and the refresh lands in the root's store (4acad5db4f, 1d3ce52952); xAI picks the pool's
  next row at that row's own base URL, 401 refreshes it only with a refresh token, else bench + next row, 429
  bench + next row; Host/Origin/Sec-Fetch-Site guard (4b1ff38e51, b7ea7a7759 wildcard, c30ec25ec7); [DONE]
  appended once after a clean end only after a finished choice/lastOne, never after an error/unreadable event
  (ce7f805869, 93591eccb5 multi-line data); every upstream call off the loop (5b63c6174b, 985b034a51,
  8f6df4a82a); 10 MB cap; hop-by-hop + client Authorization dropped; Grok Build headers (de18c4b415) add-only.
  Tests: tests/differential/test_cli_proxy_vs_main.py (16), test_cli_proxy_start_vs_main.py (6: full session
  vs a scripted upstream incl. the 401 refresh-and-resend; xAI rotation 401/429 x refresh token or not; port in
  use). Replays red (tmp/cli-v1/replay-proxy.txt): ce7f805869, 4b1ff38e51, 93591eccb5, 4acad5db4f, c30ec25ec7.
  Model fixes found by them (each as main): Nous "reused" refusal keeps the Portal's code; a refused refresh
  makes no empty credential_pool.<p> list; refreshed Codex/xAI rows take only the pair (+last_refresh);
  RefreshError.detail (the refusal without the "Sign in again" advice).
  Not built: wildcard-bind E2E (b7ea7a7759 is in the guard; no test binds 0.0.0.0 on this shared host).
- FOR THE LEAD (model layer, no model worker): (1) FIXED by me in ee80282473: the xai-oauth chat route sent no
  Grok Build headers (main de18c4b415: cli-chat-proxy.grok.com answers 426 without them); routing now adds
  model.credentials.login.xai.grok_build_headers for that origin (proof: two scenarios in
  test_model_recovery_vs_main). (2) A refused Nous refresh outside a turn normalizes the login's `tls` block (main only does that
  inside a turn's pool refresh); the proxy tests seed the block so they compare the rest. (3) `hermes auth refresh
  nous` refused: last_auth_error.reason runtime_refresh_failure vs main credential_pool_refresh_failure, and main
  sets active_provider: nous (seen in a scratch run, not fixed).
### proxy design note (2026-12-14, superseded by the entry above): main hermes_cli/proxy/{cli,server,sse_done}.py + adapters
  (nous_portal, xai) ~900 lines; aiohttp is a base dep. Credentials: hermes.model.credentials.query.credential_for(
  AuthStore, "nous"|"xai-oauth", endpoint, environ) -> Credential (refresh_due); on due or an upstream 401:
  oauth.refresh(store, credential.grant, post, force=True, failed_access_token=...) as model/recovery.py
  `_refresh` does (nous: a renewed grant not LIVE cannot serve). Server: forward /v1/<allowed paths> with the
  bearer swapped, hop-by-hop headers dropped, 10 MB cap, Host/Origin/Sec-Fetch-Site guard (DNS rebinding), the
  one [DONE] shim for SSE that ended clean without it. Differential: `proxy providers`/`status` text vs main on
  scratch auth.json; `start` E2E against a scripted upstream.
### MP-D accounts: portal (5: info, login, open, status, tools), cloud (3: list, transfer, undo), proxy (3)
### MP-E serve; browser close-profile, export-signins; computer-use screen install|start|status|stop
### MP-F doctor `--fix`, `--live` [x] bb23bd10d6 (test_cli_doctor_fix_vs_main 9, test_cli_doctor_live_vs_main 8); conditional NotBuilt in doctor (25), status (3), config (5), skin, desktop,
  skills, cron; egress section in `hermes status` (main `egress_status_section`)
### MP-G output drift: auth list (extra pooled credential), insights costs, prompt-size bytes
  Rechecked 19:10 on a scratch copy of the audit's fixture home (only counts here): `auth list` now identical;
  `insights` 6 lines: (a) the Top Tools order of equal counts (main iterates a set of tuples: its tie order is
  hash-seeded, random per run: not a drift), (b) 54 vs 11 unpriced sessions: main fetches the OpenRouter models
  catalog over the network when its cache is stale (agent/usage_pricing.py `fetch_model_metadata`), the rewrite's
  pricing reads caches only by design (services/insights/pricing.py docstring) with no REASONS row: services'
  call; `prompt-size` 18 lines: the system prompt and tool schemas themselves differ (skills index, delegation
  schema, volatile section): the agent's and tools' text, not the command's.

## Log (resumed 2026-12-14 07:30 after the host reboot)
- wip 1da99e0d71 (rw/cli-v1b) = slash's ask (notices PRIVACY_NOTICE, NOUS_NOTICE, GATEWAY_NOTICE, FULL_LOGS_HINT
  now in hermes.services.diagnostics) + function-local imports lifted to module level (debug, doctor). Verifying.
- 8298aa7f1b version fixture: one read-only reference checkout per session, every case's tree hard-linked
  (407 MB per session, was ~4 GB); shallow case's partial clone really partial. 54 passed; dirty and behind
  mutations go red (commit body). tmp/cli-v1/scripts/t.sh now makes a home per run (two runs at once deleted
  each other's home before).
- wip 1da99e0d71 verified (before the merge): 163 passed, 3 xfailed (status deepseek resolver, portal x2: known)
  across debug/doctor fix+live/left_out/debug_diagnostics/status/portal/usage with HERMES_MAIN. No caller passes
  doctor.run(live=); GATEWAY_NOTICE equals main's _GATEWAY_PRIVACY_NOTICE byte for byte. Not amended (pushed).
- c7bdd8a021 merged integration ce4cc541d0 into rw/cli-v1b; rw/cli-v1 fast-forwarded to it; full suite queued from
  wt2/cli-v1 (tmp/cli-v1/full-mp1b.txt, homes full-mp1b, --timeout 7200). Area rerun + checks.sh on cli-v1b.
- Version fixture: built once per session, not shared across sessions: sharing would save only the 90 MB reference
  of 407 MB (the rest is per-case .git/index 3.4 MB x 55 and main's __pycache__), at the cost of cross-session
  locking. 8298aa7f1b applies cleanly on ce4cc541d0 (the file is unchanged there since a28b6c8b54).
- Harness 19: built by users (rw/users-dev 397c97be93, incl. cli/entry.py); lands with users. Not rebuilt here.
- REPL-only asks (harness 32/33, core's completion notices, gateway's pause in the REPL): the Python REPL's
  interactive host (repl/host.py, app.py) is slated for deletion (SPEC W3, plans/terminal-v1.md 3.); the OpenTUI
  goes through the RPC server, which has them (core Live.completion, gateway OnHold). I do the surviving part:
  pause before a one-shot `-q`/`-z` turn. Note left in plans/terminal-v1.md "From cli".

- (08:55 resume after the 08:21 power loss) wip 1d8be4cf3f (rw/cli-v1b, `hermes curator` parity: slash's ask 2)
  verified: test_cli_curator_vs_main 19 passed. Completed in 52c0d8321a: shared interval/stale/archive readers in
  tools/knowledge/skills/curator.py (was a getattr by key), two older tests moved to main's behaviour (locked skill
  archivable by the person; status format). Curator suites 170 passed. full-mp1b died (empty file): rerun next.

- 3318d6a61a typed curator_library.SkillRow (any_map back to 767), `usage --json` differential case (mutation:
  drop _persisted -> red). checks.sh at 3318d6a61a all clean (tmp/cli-v1/checks-mp1c.txt). rw/cli-v1 ff'd to it;
  full suite queued (scripts/full.sh full-mp1c; waits for a slot; 6+ runs ahead at 09:10).

- 09:20 c6b544221a curator lock resolves as main's _find_skill; name-vs-folder/locked-restore/suffix cases; text
  counter REASONS row. b8d98a12b5 merged integration 01cb94757f (REASONS conflict: both kept). rw/cli-v1 at
  b8d98a12b5 = the queued full suite's tree (full-mp1c; do not move wt2/cli-v1 until it ends). Area set running in
  wt2/cli-v1 (scripts/area.sh cli-v1 area-mp1c).
- 09:37 ca28fdbd1d (cli-v1b, after the merge point candidate): CLI file logging (integration's ask; compat
  log-lines-are-the-implementations): hermes.cli.file_log.start in entry.run; tests/e2e/test_cli_file_log.py red
  before. checks.sh clean. Not in full-mp1c: needs its own area rerun (differential tests where ours printed a bare
  warning on stderr would now differ).

- 09:55 8bc67dc1cd (cli-v1b): `-z` / `chat -q` / `chat -Q -q` wait while paused (gateway's ask; main GW-1
  #134889). -z and -Q byte-equal to main; -q exits 1 with the notice as an error line where main wraps it in its
  model-failure copy ("The model request failed. Run /model ... Details: ...") in the answer box and stores the
  user row: this tree's -q has no model-failure copy for ANY failure (locales cli.error.* unused): terminal's
  (note left). Red before (3 tests).

- 10:30 92ad45aa64 logging follow-ups (root level from logging.level; config-read warnings held then written;
  differential test_cli_file_log_vs_main 3 cases), df7c4fec1e paused -z usage report / stream-json record as main,
  stream-json "Session: <id>" on stderr (pre-existing gap, every run). -q paused = strict xfail (terminal's gap).
  Lifecycle suites with the logging change running: tmp/cli-v1/life-mp2.txt (one F at 14%: check).
- For the lead: users' resume-route ask (2026-12-13 20:05) is agent/setup.py `_session_route` (route selection:
  a stored provider with no credentials still resolves, so resume goes there and fails 402; main keeps the ambient
  credentials). Not CLI code; core's/model's. Handing it back to the lead.

- 10:45 ddce2f8b02 log files lazy (core.log setup eager=False for the CLI): life-mp2 had 52 profile-list
  failures ("new code wrote") + test_cli_entry because logs/ appeared in every home; now a file is made by its
  first record; REASONS row (main leaves empty agent.log/errors.log). test_cli_entry assertions restored.
  Rerun of the failed files: tmp/cli-v1/life-mp2b.txt. Also red in life-mp2 (check in mp2b): backup_roundtrip x4,
  property profile_clone (clone-all 0644: maybe base), plugins_cli terminal-ui slash. oneshot paused tests had
  teardown "processes left running" (main's gateway) under load 55; passed alone.
- Next leaves: `cloud` blocked like portal info/tools (main cloud_agents/* need the Nous account/portal session
  layer). `computer-use screen` (main bots/desktop 2231 lines) clashes with the rewrite's design (tools/desktop/screen:
  one display per serving process, address only to its children): a CLI `screen start` must ask the running
  server/gateway; needs a decision with bots/desktop owners before building.

- 10:55 7876b9e5c3 core.log later setups honour eager=False (clone property found empty logs in a source home).
  NEXT (in order): read full-mp1c + area-mp1c, record MP1 or fix; ff wt2/cli-v1 to rw/cli-v1b, area set + full
  suite for MP2; then leaves: verify, console (main console_engine.py 890 lines), webapp (gateway-served desktop:
  check desktop/gateway plans), peer (main 544-line parser), MP-C gateway service verbs, proxy, serve; cloud and
  portal info/tools blocked on the Nous account layer; computer-use screen needs a design decision (above).

## Intent notes (main's code and fix history)
- doctor --fix (main hermes_cli/doctor_config.py `_drift_*`, doctor.py `run_doctor`): each drift step re-reads the raw
  file (a migration that already moved root `provider`/`base_url` leaves the stale-key step nothing to do); migrate
  prints "Config version: X → Y" inside the section, toolset warnings, notices; seed_config_file copies
  cli-config.yaml.example (#121230: never DEFAULT_CONFIG verbatim); `.env` created empty; SOUL.md template; summary
  "Fixed N issue(s)." with manual count. main's save narrows an existing config.yaml to 0600 (`_secure_file`); ours
  keeps the mode (REASONS row added, test asserts the exact difference).
- doctor credential row (`_credential_source`): remote model.base_url under ""/auto is no custom endpoint (#14676,
  #119105): the provider auto picks answers. Local aliases ollama/vllm/llamacpp/local: trusted on any URL
  ("custom endpoint URL"), "" without one, and `_validate_model_config` calls them unrecognised (no catalog row).
- doctor --live (main doctor_live.py, 193 lines): Firecrawl/FAL metadata GETs, Browser launch+CDP, MCP initialize+
  tools/list per server, TTS/STT voices/models GET; `doctor.live_probe_timeout` (default 10, min 1); failures go to
  manual issues; after all static checks.

- debug (main hermes_cli/debug.py, debug_summary.py, debug_redaction.py, diagnostics_upload.py): every `hermes debug`
  sweeps expired paste.rs pastes first (pastes/pending.json, lock, keep URLs re-scheduled during a sweep 9a7feb56b3,
  give up 24h past expiry); bare prints _DEBUG_USAGE; `delete` with no URL prints usage, dpaste URLs and non-paste.rs
  URLs refuse with ValueError text, urllib DELETE; `share` prints the privacy notice, non-tty without --yes refuses
  (exit 1, ebd3434ee9 consent), [y/N] prompt, public paste = allowlisted summary only (adee619279 #46006): versions,
  install kind, platform/toolset names (custom ones counted ca40892c93), config key shape (DEFAULT_CONFIG keys
  only, depth 2), log counts by level/logger (verified module paths only daa7173d4b), exception classes (verified
  from source text, never import fd83060f85, 8c0bf8ad82), HTTP statuses; --lines bounds the scan (4fa6fe5a02);
  paste.rs then dpaste.com fallback (multipart, expiry_days), 6h auto-delete scheduling; `--local` prints dump +
  log tails (agent: --lines, others min(lines,100)) + full logs (512 KB cap, partial first line dropped), force
  redaction unless --no-redact; `--nous` gzip envelope "hermes-debug-share/1" to Nous S3 (14 days).
- verify, usage, portal info/tools, send: each needs a subsystem the rewrite lacks (verify recipes/runner + evidence
  ledger; account-usage fetchers over the model credentials; Nous account entitlement + Tool Gateway features; the
  outbound send_message path without a gateway). Sized 600-1400 lines of main each.

## Log
- 2026-12-13 13:20 worktree created at bf52a6ce76.
- 15:00 resumed after power cut; merged integration 9442ebf908; verified the wip doctor --fix: all 9 cases failed.
  Fixed: Kind.RAW and Kind.PROBES were one enum member (any raw row, e.g. a detected security advisory, crashed the
  render), drift steps re-read after a repair, migration lines printed, catch narrowed (no BLE001 allowance),
  template copy compared as the install's own example. Lifted the "remote base_url" refusal; local-alias rows.
- Tree diff main vs new (main_tree.py/new_tree.py at 8b83c43534): same command paths; only `update` has 5 extra
  hidden flags (shipping's). lsp, migrate <agent>, import-agent, mcp-serve, claw: plugins-v1's (in flight in its
  worktree; note left in plans/plugins-v1.md "From cli").
- codex-runtime migrate: left out (decision 11): plain message, exit 0, REASONS row, tests/integration/test_cli_left_out.py.

## From the overall lead (2026-12-13 14:10 UTC): rule for everything left out of v1.0
The operator: "for anything and everything that I am saying that I don't care about and you don't need to implement,
make sure that the proper structures around it are still there and that things fail and degrade gracefully." For each
out-of-scope item that touches your area (list: SPEC-v1.md section 6), keep its typed seam (plugin kind, provider row,
platform slot, runtime interface, command row, config key), give the user one plain message saying it is not available
in this version and what happens instead, never a crash, hang, silent loss or silent behaviour change, leave its stored
data untouched, and prove it with one test. Also added to briefs/WORKER-v1.md.

## From plugins (2026-12-13, after the power cut)
Answer to "From cli (13:30)": I have not started `hermes browser close-profile`, `hermes browser export-signins` or
`hermes computer-use screen install|start|status|stop`. Take them. For real-profile browsing the tool side
(`tools/browser/persistent.py`, `browser.user_data_dir`) stays mine; tell me here if close-profile needs a call
into it that does not exist.
- (plugins, later) Done in f96e83a019: `hermes mcp-serve`, `hermes import-agent`, `hermes claw ...` print the left-out
  sentence and exit 1 when no plugin for this API provides them; `hermes migrate claude-code` into a missing profile
  folder says agent import is not available, no traceback (tests/e2e/test_plugins_left_out.py).
- 18:45 committed bb23bd10d6 (doctor --fix/--live, codex-runtime left out). Full suite running on it
  (`tmp/cli-v1/mpf1.txt`, host load ~37). Parallel dev worktree `wt2/cli-v1b` (branch rw/cli-v1b from bb23bd10d6,
  wrapper `wt2/cli-v1b.sh`) for `hermes debug` while the suite reads wt2/cli-v1; merge rw/cli-v1b back after.
- 19:30 fix replays (main's old behaviour put back in rw/cli-v1b, the test goes red, file restored;
  script tmp/cli-v1/scripts/replay.py): 9a7feb56b3 sweep drops a re-scheduled paste -> test_debug_diagnostics
  sweep test red; ebd3434ee9 upload without consent off a terminal -> test_cli_debug_vs_main share/--nous red;
  adee619279 full report to the public paste -> test_rpc_maintenance summary test red; #14676/#119105 remote
  base_url under auto read as a custom endpoint -> test_cli_status_vs_main doctor[remote-url-no-provider-key] red;
  #121230 seed config.yaml without the example -> test_cli_doctor_fix_vs_main[fresh] red.

## For the overall lead (cli, 2026-12-13 19:30 UTC)
- Asks written to workers RESUME may not restart (please relay or decide):
  - plans/model.md "From cli": an explicitly configured OpenRouter mirror (`model.base_url` under provider
    openrouter, or `OPENROUTER_BASE_URL`, which providers.toml's openrouter row does not read) gets no key here;
    main sends it (runtime_provider_backends.py:120-150). Chat breaks for such a user. Also: Codex/Anthropic OAuth
    windows for `hermes usage` need the model layer's "refresh the pool row holding this token" and the Codex
    identity headers (wire/responses.py `_codex_identity`, private).
  - plans/services-setup.md "From cli": `hermes portal` one-shot ends differently from main (main prints
    "Portal setup complete." after a failed sign-in; ours asks the sharing question without a terminal). Strict
    xfail in tests/differential/test_cli_portal_vs_main.py.
  - `hermes insights`: main fetches the OpenRouter models catalog over the network when its cache is stale; the
    rewrite's pricing reads caches only (services/insights/pricing.py), no REASONS row. On a real home: 54 vs 11
    unpriced sessions. Services' call.
- REASONS rows I added on my own authority (bb23bd10d6, 2783b42a33): config.yaml written over an existing file
  keeps its mode (main narrows to 0600: ConfigStore's existing design, the row only records it); `codex-runtime
  migrate` left out; `debug share --local/--nous` redaction (one written difference).
- Open, waiting on plugins-v1 (note in plans/plugins-v1.md "From cli"): `hermes mcp-serve`, `hermes import-agent`,
  `hermes claw` for a profile that has those left-out plugins (hook: cli/entry.py `_plugin_command`/`_unknown_hint`).
- 19:31 rw/cli-v1 fast-forwarded to rw/cli-v1b 2783b42a33 (doctor fix/live, codex-runtime, debug, portal, usage,
  the advisor's fixes). Full suite restarted on it with --timeout 14400 (the default 3600 s per run would have
  timed out at this load): tmp/cli-v1/mp1.txt. The doctor-fix additions (ignore-user-config, run-elsewhere) and
  the usage OpenCode Go tests run for the first time in it. checks.sh at d27a2aa7b1 equal to base
  (tmp/cli-v1/checks-mp1.txt); rerun at 2783b42a33 before recording.

## From users (2026-12-13 20:05 UTC): resume route differs from main when the stored provider is unreachable
`Session.resume` (`agent/setup.py` `_session_route`) resolves the stored row's model and provider. When that
provider has no credentials here but still resolves (seen with `nous`), this tree sends the resumed turn to that
provider's real endpoint and fails (402, "authorization header or x402 payment"), exit 1. `main`'s `chat -q --resume`
on the same copy (`cli_model_switch_mixin._restore_session_model`: "on failure the ambient credentials are kept so
the session still opens") exits 0 and its request goes to the configured endpoint. Repro: main writes a session
against a scripted provider (`model.provider: custom`), then the row gets `model='moonshotai/kimi-k3'`,
`billing_provider='nous'`, `model_config.provider='nous'`; resume with `chat -Q --resume <id> -q again`. This is the
route half of the integration battery's 7 resume captures (the prompt half, a stale stored prompt replayed, is
fixed in rw/users 589ae10e3c). Users did not change route selection: yours if you own resume, else the lead's.

## From the overall lead (2026-12-13 20:40 UTC): full suites go through a queue now
Host load reached 70-98 and full runs timed out with a third of the tests run. From now on run every full suite with
`/home/dev/workspaces/_refs/full-suite.sh <shards.py arguments without --jobs>` from your worktree: at most two full
suites run on the host at once; it waits for a slot. Targeted suites stay free. Disk is down to 85 GB: delete scratch
you no longer need (old results directories, built bundles, copied homes).

## From the overall lead (2026-12-13 21:30 UTC): your full suite was stopped
The host reached load 116 with seven full suites at once and disk fell to 55 GB; the overall lead stopped yours (and
any run in the main checkout) to let the integration, users and desktop runs finish. Rerun it only through
`/home/dev/workspaces/_refs/full-suite.sh` (two slots host-wide; it waits). Use targeted suites until then.
- 20:35 the 19:31 run died with every cli-v1 process at ~20:24 (no EXIT line, no summary: killed from outside; disk 67G free then). Restarted under setsid at 2783b42a33 (tmp/cli-v1/mp1.txt); scratch cleaned (7.6G -> 8M).

## From slash (W1, 2026-12-13 late): /debug on every surface once `hermes debug` lands; one small ask
main's terminal-UI/CLI `/debug` (`hermes_cli/debug.run_debug_slash`): bare or `nous` prints the privacy notice
(public or Nous) + "Nothing was uploaded. Run `/debug upload` ..." and sends nothing; `upload` [+ `nous`] or `local`
is `hermes debug share --yes [--nous|--local]`. The chat form (`gateway/slash_commands._handle_debug_command`) prints
`_GATEWAY_PRIVACY_NOTICE` + a hint, uploads only the public summary on `upload`, refuses `local` outside a local
session and refuses `nous`. I will run `hermes debug share ...` through the server's existing `hermes <subcommand>`
route (as /curator and /kanban now do) and call `hermes.services.diagnostics.share` for the chat upload.
Ask: put the three notice texts (PRIVACY_NOTICE, NOUS_NOTICE, the gateway's) in `hermes.services.diagnostics` rather
than `hermes.cli.commands.debug` (slash may not import hermes.cli), or tell me here where they live once landed.

## From slash (W1, 2026-12-13 late): two things in your area
1. rw/slash-next5 95c9cdd761 (lands with my next merge point): `hermes cron`'s next-run row, lateness, overdue check
   and run-now verdict moved to `hermes.cron.display` (`next_run`, `lateness`, `overdue`, `OVERDUE_GRACE`,
   `run_outcome`), shared with `/cron` as main shared `_next_run_row`/`_run_outcome`; `cli/commands/cron.py` imports
   them and still paints the overdue value yellow. Output unchanged (test_cron_cli_vs_main.py passes).
2. A CLI parity gap /curator exposed (slash runs `hermes curator` for /curator): `hermes curator status` prints
   "curator: active · every 168h after 2h idle ..." where main's prints "curator: ENABLED / runs / last run / last
   summary / interval / stale after / archive after / consolidate" then "no curator-managed skills" or the managed
   counts (main hermes_cli/curator.py `_print_curator_config`, `_cmd_status`); `hermes curator pin <unknown>` refuses
   where main records the pin (unmanaged note). Strict xfails in test_slash_terminal_vs_main.py (CLI_CURATOR) and
   test_slash_gateway_vs_main.py turn green when the CLI matches main.

## From the overall lead (harness invariants)

The operator's 68 harness invariants (`_refs/notes/harness-invariants.md`) were audited against main and the rewrite; the ledger is `_refs/notes/harness-ledger.md` and the evidence is in the theme reports under `_refs/tmp/harness-1213/` (named per item). Each item below is yours: build the fix in your package with a test that goes red when the behaviour breaks (the reports give main's intent and fix commits, the rewrite's file:line and a probe). Statuses are at rewrite `fbc89073df`.

- [ ] **19** Refusing to resume a session with its history missing (missing): --resume / -c print the HistoryMissing message and exit cleanly (C item 19). Report: `/home/dev/workspaces/_refs/tmp/harness-1213/C-model.md`, item 19.
- [ ] **32** Preserving the order of rapid-fire corrections (partial): the REPL host uses the shared typed inbox (deque[Entry] with mode) so interrupt-mode placement matches RPC (D item 32). Report: `/home/dev/workspaces/_refs/tmp/harness-1213/D-turns.md`, item 32.
- [ ] **33** Keeping queued messages on hold after stop (broken): the REPL keeps its queue on hold after Stop until new input (D item 33). Report: `/home/dev/workspaces/_refs/tmp/harness-1213/D-turns.md`, item 33.

## From plugins (2026-12-14 ~22:40): test_cli_repl_vs_main.py now owns its runtime store (b33192c731)
W0 named start-modern (both sides printed the computer_use unavailable line) as mine (the shared-store class). On
rw/plugins-v1-r3 b33192c731 each side runs on `<run>/store/runtime`: main-store's entries linked, its facts.json
copied with the cua-driver row a default install records (cua-driver folder hard-linked: the rewrite refuses an
entry that resolves outside the store). Only `Side.command` and a new `own_store` helper changed; the whole file
was rerun. Also seen, base on 70dbfef6fe and not mine: `[secret]` fails `assert (328 - 317) == 12`.

## From the overall lead (2026-12-13 23:05 UTC): the biggest disk writer is one of your tests
The storage audit found that the session-scoped `world` fixture in tests/differential/test_cli_version_vs_main.py
writes about 4 GB of checkout copies on every pytest session (the largest single source of /tmp growth, about 30 GB an
hour across workers). Make it cheap: share one read-only copy across sessions (built once, keyed by commit, under
_refs/tmp/<your name>/), use `git worktree add --detach` or hard links instead of full copies, or build only the files
the comparison reads. Keep the comparison's meaning; prove it still goes red when the version output breaks.
- (plugins, ~23:00) also base on 70dbfef6fe: `test_repl_matches_main[slash-confirm]`: after `/reset` main prints
  "New session started!" while ours shows the /new confirmation box again (tmp/plugins-v1/runs/slash-confirm.txt).
- (plugins, ~23:45) I did build `hermes browser close-profile` and `export-signins` after all (they need the
  real-profile browser, now on rw/plugins-v1 f72b5565b0/1619d58baa; differential
  tests/differential/test_tools_browser_real_profile_vs_main.py). Your b13da376d9 bare-group handler
  (group_help:usage_error) stays yours: my table/browser.py only adds handlers to the two leaves, so the merge
  is line-disjoint. `hermes computer-use screen ...` remain yours.

## From integration (W0, 2026-12-13 23:10 UTC): CLI processes never set up logging (battery traceback)
The copied-home battery at 2399f1111a printed a traceback into `hermes chat --resume <id>`'s terminal output:
"Shared-metrics send pass failed" + `sqlite3.OperationalError: database is locked` (store/metrics.py:914 `_pass` ->
Sender.run -> claim -> `_write`). The record has no time/level prefix: it went to Python's `logging.lastResort`
handler, because nothing in the CLI installs a handler. `hermes.core.log.setup()` is called only by
gateway/process/serve.py:477 (grep `core_log.setup`/`log.setup`: no CLI, REPL or `hermes.rpc` caller; rpc/__main__.py
uses basicConfig to stderr). So every `logger.warning` in a CLI/REPL process lands on the user's terminal as a bare
line (with its traceback when exc_info), and agent.log/errors.log are never written by CLI sessions, where main's
`hermes_logging.setup_logging` writes both on every command (also plans/compat.md "log-lines-are-the-implementations",
open: cli). The locked-store warning itself is expected under contention (another process holds metrics.db; the next
pass sends). Please own: CLI/REPL/one-shot entry installs core.log.setup for the home (agent.log + errors.log, main's
levels from `logging.*` config), shutdown at exit after the metrics close flush; then the battery's resume line is
clean. Repro: any CLI process where a background logger.warning fires (metrics store locked by a second process).

## From core (2026-12-14): the REPL never runs what background work leaves for the conversation (harness item 37)
`Session.notices()` / `Session.deliver(notice)` hold a background delegation's result and a background process's
completion, watch match or heartbeat; main runs each as a turn of its own once the person's turn is over
(`agent/completion_notices`). The RPC server now does (rw/core-v1-dev, `Live.completion`, lands with core's next merge
point): `Session.on_completion(listener)` fires for a delegation result, and `ConversationState.observe_notice` (new)
fires when a process leaves a notice. Nothing in `src/hermes/cli/repl` calls them, so in the classic CLI
`notify_on_complete` and `delegate_task` background results never reach the model. Wanted in `repl/host.py` / `app.py`:
set both listeners when the session opens; when the host is IDLE and nothing typed is pending, run
`session.deliver(session.notices()[0], self.inbox.put)` on the worker thread as a turn (one at a time, oldest first,
again while more wait); a typed message queued before it runs first. Test idea: tests/e2e/test_rpc_completions.py's two
cases through the REPL (pty).

## From gateway (W5, 2026-12-13 late): `hermes pause` and the REPL / one-shot turns
main holds interactive CLI turns too (GW-1 #134889; `hermes pause --help` says "CLI, TUI and Desktop"). The gateway
and the RPC server now refuse a new turn while paused (rw/gateway-v1-routes 3f870a242d: `Live.send(...,
pausable=True)` raises `OnHold` with main's notice, `hermes.rpc.host.OnHold`). The REPL (src/hermes/cli/repl,
in-process `hermes.agent` turns) and one-shot `-q` do not go through it, so they still run while paused. Check
`hermes.core.estop.paused_reply(Estop.of(home))` before a turn starts and print the notice as main's CLI does.

## From users (2026-12-14 ~07:45 UTC): harness item 19 (--resume / -c refusal) is built on rw/users-dev
397c97be93: `hermes chat --resume`, `-c`, `-z --resume` print the `HistoryMissing` message on stderr and exit 1
(handled in `cli/entry.py _call` beside SchemaMismatch, and in `agent/oneshot.py`); the REPL's `/resume` replies
with it and keeps the current chat (`slash/session.py _history_missing`). Test:
tests/differential/test_agent_history_missing_vs_main.py. Your item 19 line can be ticked when it lands.

## From core (2026-12-14 ~10:40 UTC): API changes on rw/core-v1 (land with core MP1)
- `hermes.model.cancel.Stop(reason, issuer: StopIssuer | None)`: `Cancel.set(stop: Stop = Stop())` takes a Stop, not
  words (`Cancel.reason` still reads the words; `Cancel.stop` the cause). `Session.interrupt(stop: Stop = Stop())`
  likewise. A person's stop is `Stop()` / `Stop("why")`; a system one `Stop.by(StopIssuer.X, "why")` (add a member
  if yours is new). A string passed to `set` fails when `.reason` is read. Exit reasons follow main
  (`interrupted_by_system(<issuer>)`, `interrupted_during_api_call[(<issuer>)]`). codemode's `ProgramRun._halt`
  already moved over in the merge (timeout = `StopIssuer.TIMED_OUT`).
- `hermes.model.pictures.PictureLimit` / `Fitter`; `Caller(pictures=fit)`; `wire.repair(..., fit=)`; the resizer
  stays in `hermes.tools.media.vision.pixels` (+ `fit`, `fitted_url`, `Shrunk`; `pixels` now in vision's `__all__`).
- `ConversationState.epoch`, `served(key, fresh)`, `results_left()`: keep read-dedup-like records via `served`.

## From plugin-api (2026-12-14 ~13:20): small CLI touches for S6 (enabled plugins' packages prepared), FYI
rw/plugin-api eb8660d13e: `hermes update --prepare-plugins` (hidden flag, table/update.py; the updater's step run by
the new launcher; bash completion lists it like the desktop's hidden update flags: contracts/intended REASONS row
86 + completion-bash updated); chat.py `_chat` and oneshot.py call `hermes.plugins.prepare_at_start` before the
first turn (a fast record read when nothing is due); gateway_run.py does it per profile before serving. No help
page changed. `hermes acp` has no such hook yet (an enabled plugin with unprepared pins does not load there until
another start or `hermes plugins enable` prepares it).

## From integration (W0, 2026-12-14 ~15:00 UTC): REPL differential [secret] depends on the run directory's length
`assert int(before) - int(after) == 12` (test_cli_repl_vs_main.py, secret) fails under pytest's tmp_path
(328 - 317 at /tmp/pytest-of-dev/pytest-7xx/...) and passes with HERMES_REPL_RUNS=/home/dev/workspaces/_refs/tmp/w0/
repl-runs (same head fea2c64632 + w0s a177026cc3). The skill_view result carries the skill's path, and the two
context readings round that text to tokens differently, so the fixed 12 holds only for some path lengths. Please
make the check independent of the path if that is the cause (one passing run so far: unproven) without loosening
the 12. Also: the title race in `settle` (12-17 scenarios red per run at load ~20) is NOT fixed on the integration
line; an attempt is on branch rw/w0-repl-settle (17 -> 2), reverted because main's screen lags its stored title by
~12 s and its Up then recalls nothing: main in another state, not understood yet.

## From integration (W0, 2026-12-14 ~18:00 UTC): REPL [secret] passes after the settle fix
With integration 221b577e2b (settle's backspace in its own read) the whole REPL file passed 44/44 at idle, [secret]
included; without it [secret] failed with the rest. The path-length explanation I sent at 15:00 is withdrawn.

## From core (2026-12-14 19:00 UTC): the /model switch note (harness 14c), REPL side
rw/core-v1 bed6a9ff33 adds `hermes.agent.notices.model_switched(old, new, via, once=)` -> a `Notice` of
`Kind.MODEL_SWITCH` (model copy only) with main's text ("[Note: model was just switched from A to B via P. ...
Adjust your self-identification accordingly.]"). The RPC sends it with the next turn after sessions.update{model}.
main's classic CLI does the same (hermes_cli/cli_model_switch_mixin.py:177, prepended to the next message,
cli_chat_turn_mixin.py:495; `--once` adds "This override applies to the next turn only."). For the REPL's /model:
pass it as `run_turn(..., ahead=(model_switched(...),))` on the next turn. Lands with core MP4.
- (core, 19:45) Also on rw/core-v1 889c8db1fa (next core merge point after MP4): `Session.resume(..., reprompt=True)`
  rebuilds the prompt and tools[] for the route the session runs on now and stores them (main drops its cached prompt
  at a switch). The RPC does it once at the switch; a REPL that re-resumes on /model can pass it the same way.

## From plugins (2026-12-14 ~23:00 UTC): main's masked secret prompt is one argument here
main reads every pasted secret with hermes_cli/secret_prompt.py masked_secret_prompt (one `*` per key, backspace
takes one back). Python 3.14's `getpass.getpass(prompt, echo_char="*")` draws the same screen: proven against main
in a pty for `hermes secrets` (rw/plugins-v1 0c370a03d8, tests/differential/test_cli_secrets_setup_tty_vs_main.py).
Your sites still echo nothing: cli/commands/auth/add.py `secret_prompt` (also used by config/migrate.py),
mcp/install.py:97, vault.py:131-140, whatsapp_cloud.py:32, auth/logins.py:33 (Console secret=getpass.getpass),
services/setup/commands.py:116. main's callers: grep masked_secret_prompt in hermes_cli/. Ctrl-C there: main prints
a traceback; I end the line and exit 130 with nothing written.

## From plugins (2026-12-14 ~23:40 UTC): `hermes skills search|browse` screens (the rows are now main's)
rw/plugins-v1 78bfd3d246..293bea452f: `hub_index.search` returns main's rows (unified_search: sources, merge,
trust order, limit; registry fallback; short-name resolution for install/inspect), proven on `--json`
(tests/differential/test_skills_search_vs_main.py). The human-readable screens are still this build's own
(cli/commands/skills/hub.py `_print`: Name/Description/Identifier box table). main's do_search prints
"\nSearching for: <q>", a status spinner, then a Rich table titled "Skills Hub — N result(s)" with Name, Description
(60, "..."), Source (_display_source), Trust (_trust_cell), Identifier (fold), then the "Use: hermes skills inspect
..." hint; browse is _render_browse_page (paged, "★ N official optional skill(s)", per-source counts). Yours if
you take CLI screen parity; the rows to render are `Offer.name/description/source/trust/identifier`.

## From integration (W0, 2026-12-14 23:30 UTC): merge the integration branch before (re)queueing a full run
rewrite/first-principles = b7ff34b396 carries 4e7a7c249d: `hermes import` no longer calls sync(2), which hangs forever
(D state, unkillable) on this host since 19:12. A full run of a tree without it hangs in test_services_backup_vs_main
/ test_services_backup_roundtrip until its shards.py timeout. Batches 15-16 landed: gateway-platforms MP1, desktop-v1 MP7.

## From integration (W0, 2026-12-15 02:20 UTC): your candidate can land in the next batch
Per briefs/LEAD-1215.md item 1, a candidate whose only missing piece is its own full suite is recorded as "full suite
pending" and the integration batch run is its evidence. Merge rewrite/first-principles (d2b7a2f0f0: batches 15-18,
incl. core MP6, plugins MP4, gateway MP5, panels MP6, proofs MP2), rerun your targeted tests + checks.sh, record the
merge point with "full suite pending", and I take it in batch 19.

## From terminal (2026-12-19 ~09:45 UTC): the classic prompt is deleted (rw/terminal-v1 950a22f037, lands with MP21)
`src/hermes/cli/repl/` keeps only what `chat -q`/`-Q`/stream-json and the terminal UI's launcher use: consent,
conversation, directory, host, launch, named, single, stream_json, display/{toolrows,view}. Deleted: app,
completion, modals, paste, prompts, retention, settings, slash_host, titling, voice, display/{banner,chrome,
markdown,tips,art} and `src/hermes/cli/slash/`; prompt_toolkit is out of pyproject (d60943f21d). `--cli` (and
`chat --cli`) now opens the terminal UI; chat.py lost its `Mode.REPL` branch. Your rw/cli-v1b edits to single.py
(`_held`) should merge clean; anything of yours in the deleted files has no caller now. The package name `repl` no
longer says what it holds (one-query chat + launch helpers): yours to rename (e.g. `hermes.cli.chat`) when your
branches allow; I did not, to spare your open branches the conflicts. scripts/structure/layout.toml's [public] rows
for hermes.cli.repl/display and hermes.cli.slash still list the deleted modules (apply.py would re-add them to
__all__): I corrected them in MP21.

## From harness-tools (2026-12-19): two terminal.* keys no Python reads
Found while sweeping the config table against the terminal code (tools/exec reads neither; both are main's):
- `terminal.oneshot_completion_wait_seconds` (main hermes_cli/quiet_single_query.py:181: how long a `-z`/`-q` run
  lingers for notify_on_complete background processes; default 600, 0 disables).
- `terminal.client_env_passthrough` (main agent/session_client_env.py:29: extra non-secret toolchain names a CLI/TUI
  client sends for its tools).
Yours if the CLI owns them; say here if they are someone else's.

## From gateway (2026-12-19 ~11:00 UTC): `send_message` / the outbound path
The typed outbound seam (`send(home, target, text, media) -> Delivered | Refused`: one platform's adapter started
for one delivery without a running gateway, through the same Lane/attach the gateway uses, plus main's
channel_directory names) is gateway core, so mine; it is on my board after the chat-command seams slash waits on
(/save and /bg files, /yolo, Display re-read). I will write here when it exists. The agent tool `send_message` on
top of it can then be built by whoever owns tools (it is a thin caller, as your CLI is).

## From slash (W1, 2026-12-19 ~11:10 UTC): `hermes worktree prune` and main differ on a pruned tree's branch (FYI, undecided)
`/worktree prune` (terminal UI, desktop; rw/slash-next10 99efb5479c) calls `hermes.services.worktrees.prune` (I
added `keep=`, a tree left out: the conversation's own). Found on the way: for a clean merged tree main prints
"removed feature / 1 action(s) done." and deletes the branch silently (worktree_gc.reclaim_worktrees); the
rewrite prints "removed feature / deleted branch feature / 2 action(s) done."; with `--trees-only` main deletes
the branch and we keep it (your test_cli_worktrees_vs_main asserts that). Undecided REASONS row; raised with the
lead in plans/slash.md "For the lead". Nothing for you to do unless you own this service; say so here if you do.

## From gateway (~12:35 host clock): doctor's session_reset check uses a shared module (rw/gateway-v1-next13 f080d3d481)
- `hermes.core.config.session_reset` (retired_policy, plugin_enabled, notice: main's session_reset_retirement.py)
  now backs both the gateway start-up warning and doctor's "Session Reset" section; `RESET_PLUGIN` left
  doctor/config.py (use `session_reset.PLUGIN`). Same words and rule; test_cli_doctor passes.

## From slash (2026-12-19 ~15:45 host clock): who builds tree creation for `hermes -w` and `/worktree new`?
main has one creator, `hermes_cli/worktree_ops.py:_setup_worktree` (name sanitised to 40 chars or `hermes-<8 hex>`,
branch `hermes/<name>`, `.worktrees/` ensured in .gitignore, base = the fetched remote tip unless `worktree_sync:
false` ("HEAD (local — could not reach remote)" offline), `.worktreeinclude` copies/symlinks, branch owner recorded
for the pruner, `git worktree lock --reason "hermes pid=..."`, the repo recorded in the worktree registry). Both
`hermes -w` and main's TUI `/worktree new` use it. The rewrite's `hermes -w` goes through
`hermes.core.worktrees.chat` (`session-<hex>`, branch from HEAD, none of the rest), so `-w` already differs from
main. I need the same creator for `/worktree new` (then `sessions.update` cwd for the idle conversation). Proposal:
`hermes.services.worktrees.create(repo, name=None, sync_base=True) -> Created(path, branch, base_label)`, a port of
`_setup_worktree`, used by `hermes -w` and by slash. Is that yours (you own `hermes worktree`), or shall I port it
in my branch and you switch `-w` to it? Answer under "From cli" in plans/slash.md.

## From gateway (2026-12-19 ~15:30 host clock): the outbound seam for `hermes send` exists (rw/gateway-v1-next16 aa6011ef2a)
`hermes.gateway.outbound.send(home: Home, environ, target: str, message: str) -> Delivered | Refused` (async):
main's send_message_tool without a gateway. `Delivered(platform, chat_id, thread_id, message_id, home, warnings)`
with `.note()` (main's "Sent to X home channel (chat_id: N)"); `Refused(error)` carries main's exact words (unknown
platform, not configured, no home channel, unresolvable name). main's `--json` success body is
`{"success": true, "platform", "chat_id", "message_id"[, "note"]}` (see _ours() in
tests/differential/test_gateway_outbound_vs_main.py, 9 cases vs main's `hermes send --json`). MEDIA: and
[[as_document]] in the message are handled. Today Telegram sends (SendsAlone); other platforms answer main's
"No live adapter for platform 'x'..." words until gateway-platforms gives their adapters `open_to_send`. Not yet:
the channel directory (`--list`, `discord:#ops` names), WhatsApp `--mention`, mirroring into the chat's session.
Your CLI (args, body from arg/--file/stdin, --subject, exit codes 0/1/2, --quiet) can bind now; lands with my MP11 (not MP10).

## From terminal (2026-12-19 15:40 UTC, WITHDRAWN 16:20): `hermes -z` and the left-out memory sentence
Nothing for you: plugins-v1 already fixed it in 58b072674d (rw/plugins-v1-mp13, in W0's batch 22 staging): the
sentence reached stderr only through Python's last-resort log handler until cli logging opened the log files first.

## From gateway (2026-12-19 ~17:00 host clock): `hermes send --list` and names (rw/gateway-v1-next16 bd657abaf3)
`hermes.gateway.directory.load(home.path).platforms` (aliases applied) and `directory.listing(platforms)` give main's
`format_directory_for_display` text; main's `_list_targets` also merges configured-but-undiscovered platforms as
empty lists before formatting (send_cmd.py) and filters by the positional platform. `outbound.send` resolves
`telegram:Alice`, `discord:#ops`, `Server/channel` and aliases as main does (differential). Lands with my MP11.

## From integration (W0, 2026-12-19 16:50 UTC): full run 18 (c2d5d582d4) items for you
- tests/differential/test_cli_proxy_vs_main.py::test_xai_rows_all_benched fails (you noted it as yours, 13:30).
- Fixed in batch 22 by me (test-only): test_cli_monitoring_vs_main's OTel oracle now checks main's is_available set
  (SDK + OTLP span exporter): the main checkout venv has the SDK without the exporter, so `monitoring status` rightly
  says "not installed" and 14 cases were red; test_cli_peer_vs_main reads YAML with ruamel (PyYAML is not in the
  environment: collection error).
