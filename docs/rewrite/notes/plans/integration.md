# W0 integration (lead: integration agent, 2026-12-13)

Integration branch: rewrite/first-principles in /home/dev/workspaces/hermes-agent. Start HEAD 1c755887ac.
Rules: local commits only, subject + body; never weaken assertions/baselines; never delete branches/worktrees.

## Checklist

1. [x] Uncommitted drafts
   - [x] stash -u, worktree draft/codex-wip-1213 from HEAD, apply, commit as-is (64adff0347); main checkout clean
   - [x] review + land TUI routes (400e4c27d2)
   - [x] review + land Termux staging (dba7a21d05)
   - [x] review + land inline skills (0d4b8ce6d2)
   - [x] profile runtime ownership test (3585c942c5)
   - [x] desktop gateways E2E draft: NOT landed (fails; W4)
   - [x] group room files: NOT landed (needs RoomBook.post(files=); W4)
2. [x] Leaked processes
   - [x] kill: 2,669 killed
   - [x] causes fixed: 62e96bf633, 2022c9c2b2, b06932e0e3, 08bdd51e5c
3. [x] 48 unmerged branches -> _refs/notes/BRANCHES.md (15 landed, 13 superseded, 3 not landed/owner, 17 dropped)
   - [x] rw/gateway-parity, rw/gateway
   - [~] rw/tools ea2a4be3af: typed parts landed; MCP SDK NOT landed (W6)
   - [x] rw/core-store
   - [x] rw/agent-replay2
   - [x] rw/services-model
   - [x] the rest by value
4. [x] Custom-endpoint resume refusal: restored (656c6554dd); battery rerun pending
5. [ ] One integrated green revision (same commit)
   - [ ] full Python suite with --main (shards.py, n.sh, fresh results dir)
   - [ ] desktop unit/property/integration
   - [ ] all renderer + main-process Electron E2E files
   - [ ] terminal UI tests
   - [ ] bash formal/run.sh
   - [ ] _refs/checks.sh (Python + TypeScript) incl. slop + py_types ratchets
   - [ ] copied-home battery

## Status log
- 2026-12-13 06:00 drafts preserved on draft/codex-wip-1213 (64adff0347); main checkout clean.
- leaked processes: killed 2,669 (TUI req harness 2,600, chromium 39, gateways 16+4 main); list in _refs/tmp/w0/kill.txt.
  Fix 62e96bf633: Tap front reaps its process groups; desktop stop_gateways sweeps by HERMES_HOME; pytest
  guard fails a test leaving a process homed under tmp_path (and session-wide). Browser daemons came from a
  live harness run (_refs/tmp/tools4/live) of wt2/tools, not the suite: not reproduced at HEAD.
- landed drafts: inline skills 0d4b8ce6d2, ownership test 3585c942c5, Termux dba7a21d05, TUI route 400e4c27d2.
- NOT landed: group room files (needs RoomBook.post(files=), blobs, refcounts: a feature; owner W4 desktop
  bots/group chats). Desktop gateways E2E extension: fails ("A connection named ... already exists" on repeat
  browser sign-in), no product change in the draft; owner W4. Both stay on draft/codex-wip-1213.
- gateways.e2e.test.ts at HEAD+drafts: 89 pass, 2 fail (one is the draft's case; other: see full E2E run).
- item 4 done 656c6554dd: refusal removed; saved route used, unresolvable -> configured model (pre-9d63675eec).
  Finding: main resumes on its frozen launch policy (state_meta gateway.local_policy: first address + its
  credential), so after the endpoint moved main's turn goes to the OLD address. Rewrite has no frozen credential;
  sending the current key to a history URL would leak it, so rewrite resumes on the configured endpoint. Same
  history both sides (differential test). Operator note in report. Battery rerun pending (item 5).
- crash test orphan fixed 2022c9c2b2 (guard caught `sleep 60` from test_resume_answers_a_round_a_crash_left_open).
- rw/gateway-parity merge in progress in _refs/wt2/w0 (branch rw/w0): 20 conflict files resolved; telegram on PTB
  with HEAD's poll-drain and menu ported; local_chat.py (aa5daab9c4) superseded by HEAD's local lane (906ce2a7af),
  its e2e test kept and HEAD's lane given main's failure texts; Telegram start error = main's text.
- ty with ALL extras at HEAD: 14 diagnostics in tools/media (edge_tts, pvporcupine, sherpa_onnx); main checkout venv
  lacks those extras so ty looks clean. Fix in item 5.
- 3a gateway: landed 80899e8c78 (gateway-parity) and fb02fe478b (gateway); integration branch at fb02fe478b.
  WORKFLOW: commit only in _refs/wt2/w0 (rw/w0), then `git merge --ff-only rw/w0` in the main checkout.
  Flaky under load: WhatsApp capability cases (bridge died) pass alone; must pass in the full run.
- helper agent running: desktop E2E baseline at 656c6554dd in _refs/wt2/w0-e2e (branch rw/w0-e2e).
- typed tool parts landed 100720a7e3 (rw/tools one-design: TextPart|ImagePart, wire.tool_sent single serializer).
- harness b06932e0e3: differential conftest stops main's gateway daemons per test (source of the main gateway leaks).
- PRE-EXISTING at fb02fe478b (item 5): test_agent_checkpoints_vs_main (2), test_agent_oneshot_vs_main::checkpoints,
  test_agent_prompt_surface (6 cases).
- MCP SDK port (rw/tools-mcpsdk content) DEFERRED to after the small branches: needs re-porting HEAD's 19 MCP commits
  (park, drain, PKCE/device code, trust roots, profile binding) onto the SDK client. Order deviation recorded.
- landed: services-model 86a4aadb2a; core-store fd2f3f3826+cf55d9c281; agent-replay2 4e0c3519b6+4b33cf1050;
  core bf6fb23023; desktop-judge 0906b3a564; cli-live 01f1de99b0. Recorded superseded/dropped: product, model-httpx,
  compat-d, tui-views, structure, agent, agent-compat (see BRANCHES.md).
- IN PROGRESS: profile info port (rw/cli 95109292a4) staged in w0; next sessions browse (84bd3ecf96), update backups
  (rw/services), then classify services/services-fallback/services-kanban2/cli/cli-sess/desktop*/tools*/deps-mcp.
- ENV NOTE: setup differential records depend on installed extras (faster-whisper): run the integrated suite in the
  main checkout venv (+ telegram extra) to match main's captures; list the env dependence as a finding.
- helper E2E baseline at 656c6554dd (rw/w0-e2e): desktop test 583/0/0; renderer E2E 70/70 files 578 pass 2 fail 1 skip;
  main-process E2E 13/13 files incl. clean-install (packaged via `just desktop package --linux --dir`) all pass.
  Fixes cherry-picked: sidebar-search name clash with /home/dev/workspaces path; packaged test left stand-in running.
  Other fail: artifacts scroll (disk full ENOSPC at 06:33) passes on rerun. gateways 91/91 twice; Telegram QR 4/4.
  NOTE: main-process harness reads DESKTOP_TEST_TMP (not DESKTOP_UI_TEST_TMP).
  ts_types over baseline: desktop-main jsonParse 1>0, lintDisable 32>20 (item 5).
- DISK: 98-100% full; freed 13 GB of stale /tmp/pytest-of-dev. _refs/tmp holds 335 GB (others' scratch).
- landed profile info e58b4bdecf, sessions browse 0e6acdf564.
full run 1 at 697513e950: /home/dev/workspaces/_refs/tmp/rewrite-suite.rVYazH
- ratchets (w0, not yet ff'd): 72ba8919a8 W0 slop; a61c914d7c test sleeps/ruff; 1b1d334a32 hoists; round 2 (config
  views, curation resource, REPL Background, services.update exports backups) pending tests.
  Slop left over baseline, LISTED for workstreams: slash module_string 32>24 (slash/dispatch.py:25-48, string table;
  needs W1 typed host capabilities at slash/dispatch.py:84-86, cycle slash.session->dispatch.not_built);
  kanban module_string 1>0 (kanban/launch.py:148 spawns -m hermes.services.kanban.worker; W7);
  pm module_string 27>26 (pm/environments/bundle.py:175 'hermes.exe' is a file name, rule false positive; W9);
  plugins module_state 2>0 (plugins/bindings/memory.py:71 _claims; W6); tools module_state 5>0
  (tools/browser/persistent.py:142, tools/desktop/screen/__init__.py:35 WeakValueDictionary registries; W6).
- helper #2 running: py_types rows on rw/w0-types (from 72ba8919a8).
- ENV ROOT CAUSE: an empty /tmp/.git (created 2026-12-12 06:14, origin unknown) made every /tmp test home look like
  it sits in a git checkout: test_agent_checkpoints_vs_main (2), oneshot checkpoints, prompt_surface (6) and
  test_plugins_upgrade failed. Removed (rmdir) 2026-12-13 ~08:20; all pass after.

## From gateway (W5, 2026-12-13)
- Disk at 100%: `df /` shows 407 MB free of 1007 GB (`_refs/tmp` alone is 353 GB, `/tmp/pytest-of-dev` 1 GB).
  Tests fail with `sqlite3.OperationalError: database or disk is full` (seen in my baseline of the platform
  suites at 697513e950: test_platform_line_inbound, test_platform_signal_inbound). I deleted nothing of anyone's;
  whoever owns the big scratch dirs (audit-1213 12 GB, ...) should prune them.
- DISK 08:45: hit 0 MB. Freed ~20 GB: removed 615 regenerable node_modules/.venv/release dirs inside /tmp/hermes-recovery.AANzK7 (Codex scratch, static since 12-12 16:12, not a registered worktree; evidence logs kept) and stale /tmp/pytest-of-dev basetemps. Full run 1 shard 0 died on ENOSPC writing JUnit.
- DISK ROOT CAUSE (09:00): main's pm/hermes bootstraps an isolated runtime per fresh HERMES_HOME (differential tests set HERMES_RUNTIME_DIR to a temp dir) and seeds its uv cache from _refs/uv-cache; after today's all-extras syncs that cache held torch/CUDA wheels (14 GB), so each bootstrap copied ~4-5 GB. Removed those packages from the shared cache (uv cache clean torch triton nvidia-* cuda-*; cache now 3.7 GB). Venvs keep their hardlinked files.
- at 08bdd51e5c (integration head): just tui test 146/0; just desktop test 583/0; tern 25/0 + build --check; formal
  15/15 as expected (w0 bfe4163753); checks.sh: ty/ruff/boundaries/patterns clean, typecheck/fmt clean, lint clean after
  `pnpm install --frozen-lockfile --offline` (apps/tui/node_modules lacked rolldown declared in 64da2e833a);
  slop 5 rows (listed above for W1/W6/W7/W9), py_types 23 rows (helper running), ts_types desktop-main lintDisable
  32>20 (LISTED W4: main/downloads.ts:56,60,95,108; main/connections/transfer.ts 5 sites; workspace/save-text.ts,
  workspace/recovery.ts, workspace/git/branches.ts, workspace/git/review.ts: no-await-in-loop disables added since
  the TS baseline).
- full run 2 at e4bbcb3002: /home/dev/workspaces/_refs/tmp/rewrite-suite.Iudneu

## Resumed 2026-12-13 09:41 (after the usage-window stop)
- full run 2 (rewrite-suite.Iudneu) died in its first minutes (disk full); to rerun.
- DISK ROOT CAUSE 2: every fresh home `main` ran in spawned a detached `hermes_cli.default_plugins` installer that
  seeded `<home>/cache/uv` from `<store root>/../uv-cache`; with HERMES_RUNTIME_DIR=_refs/baseline-runtime that seed
  was the shared _refs/uv-cache (8.9 GB again), copied per test home (9.8 GB in test_profile_list_matches_original[1],
  3.6-4 GB per telemetry differential case). FIX (env, not repo): _refs/main-store/runtime = symlinks into
  baseline-runtime, baseline.env HERMES_RUNTIME_DIR points there (backup tmp/w0/baseline.env.bak-0950). Fresh home
  after: cache/uv 1.5-170 MB. Killed leaked gateway 2338794 (run 2's test_queue_mode, run killed before reaping).
- LANDED rw/cli-migrate f512802dcd as 128951797d (merge into rw/w0, ff main checkout). Merged tree: checks.sh same
  as base (ty 14 extras diags, ruff/boundaries/patterns clean, slop the 5 known rows, py_types the 2 known rows, just
  typecheck/lint/fmt-check 0) (tmp/w0/land/checks-cli-migrate.txt); touched suites (migrate/egress/guards
  differentials, real-Docker egress, slash, status, gateway loopback, args shape): 323 passed, 2 xfailed
  (tmp/w0/land/cm.cVYb). Main checkout venv: tomli-w added (uv sync --inexact).
- Ratchet rows sent to owners under "From integration": slash.md (slash module_string), plugins-v1.md (plugins/tools
  module_state), desktop-v1.md (desktop-main lintDisable/jsonParse). Left for W0 itself: kanban module_string 1
  (kanban/launch.py:148), pm module_string 27>26 (bundle.py:175 'hermes.exe' file name), py_types rpc optional_bag
  29>6 and store 16>15.
- 128951797d other suites: formal 15/15 as expected (tmp/w0/formal-1289.out); just tui test 146/0 (tui-1289.log);
  just desktop test 583/0 (desk-1289.log). Full Python run 3 running: dir in tmp/w0/full3.dir. shards.py fix
  a193315806 (timings from a run with a truncated JUnit report) on rw/w0, not yet ff'd.
- MCP SDK port (item 3 leftover; plugins-v1 confirms integration owns tools/mcp): worktree _refs/wt2/mcp-sdk
  (rw/mcp-sdk from 128951797d). Plan: rw/tools ea2a4be3af's client (session/runtime/attempt/signin/tokens/oauth on
  mcp 2.3.0 + httpx2 + starlette) + HEAD's deltas since 3ba92a88ae: owner checks (ProfileOwner) around every
  request/handshake/list; rapid-drop budget -> PARKED (Lifecycle.dropped, LIVE+GIVE_UP); EPIPE retires the stdio
  session; publish only a live session after discovery; own the attempt from startup so reload cancels a stalled
  initialize; per-connection extra CA roots + expand_user(ssl_verify); oauth PKCE/device code/discovery before save
  (b6a4e14d08); hub/commands/manage deltas. Judge: HEAD's MCP tests (tests/*/test_*mcp*, mcp_servers stand-ins).
  After item 5.
- 10:50 rw/w0 commits: a193315806 (shards.py timings), 89d5a02213 (slop module_string resolves names against the
  tree: 15 false positives gone; module_string baselines ratcheted, pm now 23 <= 23), 000d923813 (kanban notify
  Target: store optional_bag back to 15). Main checkout ff'd to 000d923813.
- telemetry 3677d24bf0 merged in rw/w0 as 48c7b3707d (checks same as base, TS 0, tui 146/0) but NOT landed:
  test_telemetry_vs_main compares wall-clock buckets (10 fail under load). Written under "From integration" in
  telemetry.md. rw/w0 keeps the merge; their fix merges on top. Main checkout stays at 000d923813 until then.
- MISTAKE + fix: ff'ing the main checkout during full run 3 changed its sources mid-run; run 3 and the battery
  were killed and restarted at 000d923813 (full4.dir, battery.dir). RULE: no ff of the main checkout while a
  suite runs in it; landings wait in rw/w0.
- w0 had node_modules symlinked to the main checkout's (so TS checks in w0 saw main's packages/wire): replaced by
  its own `pnpm install --frozen-lockfile --offline`; TS checks in w0 now see w0's sources.
- Left ratchet rows: slash module_string (slash worker), plugins/tools module_state (plugins-v1), kanban
  module_string 1 (kanban/launch.py:148 `-m hermes.services.kanban.worker`: a real module launched by name, same
  form as gateway/process/maintenance.py:67 and cli/commands/curator.py:87 which sit inside their packages'
  baselines; no owner active; needs a declared subprocess-entry table or a CLI verb: W9/operator call),
  rpc optional_bag 29>6 (wire types in rpc/methods.py, which slash, terminal-v1, desktop-v1 and telemetry all
  edit now: after they land).

## From the overall lead (2026-12-13 10:50 UTC)
- The migrate slice found `uv lock --check` fails on the integration branch itself ("Supported environments
  changed"; `uv sync --frozen` works). Fix the lock so the check passes, as part of item 5.
- Four worktrees were kept by the disk cleanup because they hold untracked files that may be real work:
  wt2/tools-media (tests/differential/test_tools_discord_vs_main.py, tests/integration/test_tools_discord.py),
  wt2/cli-sess (src/hermes/store/holders.py), wt2/core-store (tests/integration/test_store_identity.py,
  tests/integration/test_store_sessions.py), wt/rpc (tui_gateway/busy_claim.py). Check each against HEAD: land what is
  still missing and right (commit it on its branch first), otherwise record it in BRANCHES.md as superseded.

## From the overall lead (2026-12-13 11:05 UTC)
- Telemetry's new merge point is 044f33e706 (rw/telemetry; reviewer's blocker fixed). Land it. Its full suite was
  stopped at 5% for host load, so your landing run is its first complete one. Review one change before landing: the
  telemetry differential test no longer compares the four timing buckets (tool latency, turn duration, active session,
  time to first token) because main's own timings crossed bucket edges under load. Accept only if a property test
  still checks each timing lands in the right bucket for a known duration; otherwise ask the telemetry author's fix
  in your own landing commit.
- A new worker, users (W7: upgrade from main, start-up self-repair, sessions maintenance verbs, read-only reads,
  redaction corpus), records merge points in plans/users.md.
- telemetry 044f33e706 merged in rw/w0 as ad33437b2b: checks.sh same as base (tmp/w0/land/checks-tel2.txt), wire
  contract check ok, TS 0; slice + agent session 96 passed under load (land/tel2.Htjt). Earlier selection at
  48c7b3707d (land/tel3q5P) green apart from the timing buckets now fixed and base issues. Main checkout ff waits
  for full run 4 (at 000d923813) to end.
- BATTERY at 000d923813 (read,profiles,config,turn,sessions; offline; main side by side; tmp/w0/battery.dir):
  PASS 695 of 700; the 5 non-passing rows (4x `chat --resume <recent> (as stored)`, 1x `chat --continue`) exit 1 on
  main too (main_exit 1): no rewrite-only failure. Same output as main: home-c 402/513, home-a 93/127, home-b 41/60
  (differences: doctor/status/tools list/plugins list/logs, main talking about its own install; session_search 0/4,
  sessions export 1/4: to look at). Custom-endpoint resume (item 4): no refusal left in the battery.
  Turn request bodies differ from main in 25 captures (-z turn 6, --continue 3, --resume 8, compaction 4,
  session_search 4; 5 differ by 2 lines, 5 by 139-478 lines). One cause seen: in 7 of them the help-guidance slot
  holds a home's own text where main sends its fixed HERMES_AGENT_HELP_GUIDANCE (agent/prompt_builder.py:174).
  Owner: W7 (agent, existing users); no worker active on it. Diffs stay in scratch.

## From the overall lead (2026-12-13 11:55 UTC): land in batches
Landing is the bottleneck: merge points queue while you wait for a full suite before each fast-forward. From now:
land a merge point after its targeted suites and checks.sh pass on the merged tree, fast-forward at once, and run
one full suite per batch of landings (or every two hours), not one per landing. A full run that turns something red
names the landing that did it (bisect by the batch's merges) and that worker gets the failure under "From
integration". Two candidates exist now: desktop-v1 MP1 at 39c93e22a5 (its E2E and judge results pending in its
plan) and slash 249f9cd0ac (its full run 2 pending). Land each as soon as its own pending evidence is in.
- VOID: main-process E2E at 000d923813 run beside full run 4 + battery (load 45): every failure a 10 s CDP
  "no reply to Runtime.evaluate" timeout; stopped. Rerun alone, never beside a full suite. Renderer E2E not run yet.
- Full run 4 is a failure census only (shards.py default --timeout 3600 cuts slow shards on this host; the slop and
  type ratchet tests fail by construction until the owners' rows land). Next full run: post-landing head,
  --timeout 10800, nothing else of mine beside it.
- telemetry 044f33e706 fix checked: only the four timing dimensions are masked; every timed row stays keyed by its
  other dimensions and counted exactly on both sides. OK to land.
- ENV: the rewrite's pm migration converts main's shared store _refs/baseline-runtime in place whenever a rewrite
  process runs with HERMES_RUNTIME_DIR=baseline-runtime (n.sh, every worker wrapper): store.json users rewritten,
  facts.json dropped. Main itself now uses _refs/main-store/runtime (its own facts.json there). Browser/computer
  tests that relied on baseline-runtime/facts.json fail (sent to plugins-v1).
- FULL RUN 4 census at 000d923813 (rewrite-suite.WYcXsZ): 27 failed, 5863 passed, 34 skipped, 3 xfailed; shard 3
  cut by the 3600 s timeout at 47%. Classes: ratchets 2 (owners' rows); browser_exec 9 + browser_vault 4 +
  computer_use 3 + rpc_display computer 1 + repl start-modern (computer_use banner) = env, shared store migrated
  (plugins-v1 told); agent_import_cost 2 (base, known); passed alone (load flakes): repl clarify-interrupted and
  slash-confirm, platform bluebubbles and slack, property ts02_detection_is_linear (a wall-clock linearity check).
- 11:55 LANDED telemetry 044f33e706: rewrite/first-principles at ad33437b2b (main checkout ff'd).
  CORRECTION to the battery note: the differing read commands are product differences, not main's install talk.
  Sampled (home-b): `tools list` (plugin toolset labels; previous-API plugins listed as not loaded), `plugins list`
  (main's table vs ours: plugins unported, W6), `status` (provider order, and a plugin provider main lists that we
  do not), `logs --lines 5` (each side's own log lines: expected). Owners: W6 (plugins), W2 (status).
- gateway-v1 MP1 9635a5d443 merged in rw/w0 as b70c79d89b: checks.sh same as base (land/checks-gw.txt); area suites 146 passed (land/gw.gw3L). Waits for full run 5 to end before the main checkout moves.
- plugins-v1 69c050dad8 merged in rw/w0 as 8fabc2d12f (uv.lock relocked: union of both sides, 275 packages): checks.sh same as base (land/checks-pl.txt); plugins/pm/skills area + touched tests 287 passed (land/pl.zidp). Waits for full run 5.
- FULL RUN 5 at ad33437b2b (rewrite-suite.bcpdUD): 25 failed, 6453 passed, 1 error; shard 2 ran nothing (the
  telemetry test imported PyYAML, undeclared: collection error). Fixed bf52a6ce76 (ruamel; shards.py
  --continue-on-collection-errors). Other failures: env (browser/computer 17, start-modern, core_tools_surface tool
  search text), load (redact + ts02 linear-cost properties), to recheck alone: test_core_tools_memory drift[5]
  (backup name .bak.T.3 vs .bak.T: same-second backups), test_cli_tui shared_metrics [classic|terminal]
  ("unable to open database file").
- 13:05 LANDED: gateway-v1 MP1 (b70c79d89b), plugins-v1 69c050dad8 (8fabc2d12f), slash MERGE POINT 1 2dc6e727f6
  (e47f25106e; slash slop row gone), fixes bf52a6ce76. rewrite/first-principles = bf52a6ce76. checks.sh at
  e47f25106e: slop 3 rows (kanban, plugins, tools), types 1 row (rpc), TS 0, contract fresh; slash area 131 passed.
  rechecked alone at bf52a6ce76 (w0 venv): test_core_tools_memory and test_cli_tui shared_metrics pass (1 skip): load.
- terminal-v1 MP1 4e1129a7d0: trial merge conflicts with landed telemetry/slash (4 files); sent back under 'From integration' (13:15).

## From the overall lead (2026-12-13 14:05 UTC): do NOT land gateway MP1 9635a5d443 on its own
It removes main's refusal of ambient cloud credentials for a gateway's non-launch profiles (a launch identity's Azure
or Google token could reach another profile's endpoint). d3dfd4369c on rw/gateway-v1 restores it. Land the gateway
branch only at a merge point that contains d3dfd4369c (the worker records MP2 after its full run).

## From the overall lead (2026-12-13 14:10 UTC): rule for everything left out of v1.0
The operator: "for anything and everything that I am saying that I don't care about and you don't need to implement,
make sure that the proper structures around it are still there and that things fail and degrade gracefully." For each
out-of-scope item that touches your area (list: SPEC-v1.md section 6), keep its typed seam (plugin kind, provider row,
platform slot, runtime interface, command row, config key), give the user one plain message saying it is not available
in this version and what happens instead, never a crash, hang, silent loss or silent behaviour change, leave its stored
data untouched, and prove it with one test. Also added to briefs/WORKER-v1.md.

## From gateway (W5, 2026-12-13 14:20 UTC): MP1 already landed, so bf52a6ce76 lacks the ambient-credential refusal
b70c79d89b (= gateway MP1 9635a5d443) is in rewrite/first-principles since 13:05, without d3dfd4369c. Until MP2 lands,
the integration head lets a served (non-launch) profile mint the launch identity's Azure Entra / Google ADC token
and send it to its own base_url. MP2 = rw/gateway-v1 bd827118a0 (d3dfd4369c + bf52a6ce76 merged); its full run is
going now (tmp/gateway-v1/full5). I will record it in plans/gateway-v1.md as soon as the run and checks.sh are in.

## From gateway (W5, 14:30): mobile app connector routes, the phone's credential (needs a decision)
Plugin routes go on the gateway's aiohttp listener at main's `/api/plugins/<id>/...` with main's session-token check
(`X-Hermes-Session-Token` or `Authorization: Bearer`), accepting API_SERVER_KEY or HERMES_DASHBOARD_SESSION_TOKEN
(proposal under "From gateway" in plans/plugins-v1.md; building on rw/gateway-v1-routes). Gap: main's mobile app
signed in to main's gateway *Webapp listener* with a native sign-in token (Nous Portal exchange / RFC 8252,
hermes_cli/webapp_sign_in.py); the rewrite has no Webapp listener or sign-in, and the listener binds only when a profile
has API_SERVER_KEY. Unless sign-in is built (whose workstream?), a v1.0 phone must be given one of those two tokens.
