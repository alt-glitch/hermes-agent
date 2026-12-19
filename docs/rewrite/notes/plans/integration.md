# W0 integration (lead: integration agent, 2026-12-13)

Integration branch: rewrite/first-principles in /home/dev/workspaces/hermes-agent. Start HEAD 1c755887ac.
Rules: local commits only, subject + body; never weaken assertions/baselines; never delete branches/worktrees.

### NEXT (for the next session; read this first)
1. BATCH 22 = w0s (wt2/w0s) on rw/w0-b22b (head 4d4e44f57a + docs commit at landing): c2d5d582d4 + plugins MP12b +
   MP13, users MP17, panels MP16 (contains MP11-15), scale MP10, plugin-api MP16, slash MP8, harness-tools MP7,
   shipping MP10, gateway-platforms MP14, terminal-v1 MP24 + my fixes (clash/type/run-18 fixes, status log 14:4x..
   16:4x). Gates green (status log). rw/w0-b22c (w0) = same minus panels MP16 and the run-18 fixes; rw/w0-b22 =
   gwplat MP13 TRIAL (do not land). LANDING (after f18r ends in the main checkout): scrubber in w0s, commit docs,
   main checkout `git merge --ff-only rw/w0-b22b`, `uv sync --frozen --group dev` + the 18:52 extras list, `just tui
   build`, push-sync, FULL RUN 19 (full-suite.sh from the main checkout, tmp/w0/full19, timings full18, --timeout
   10800), then battery from the main checkout and the Electron E2E set in w0 at that head (item 5).
2. Batch 23 candidates: core-v1 MP10/11 (harness 49 twice: asked to merge batch 22), gateway-v1 MP10/11 (conflicts
   with gwplat MP14: asked), bots 38ac4779b3 when recorded, desktop-host (held), cli-v1 MP6, shipping completion fix.
3. Push works (14:33). Before each push: scrubber, commit docs, push-sync.sh.
4. Item 5 is NOT green at any head. Open after batch 22: completion golden (shipping, asked 16:50), browser
   real-profile env (plugins-v1), cli_proxy xai rows (cli-v1), slash context_all, REPL x3 (load/base), a full run that
   finishes clean, the full Electron E2E set, the battery from the main checkout at that head.
5. FOR THE LEAD: slash MP8's /worktree REASONS row is UNDECIDED (plans/slash.md "For the lead" 11:10); corrupt
   pack #4 repaired (status log 15:0x-15:1x): bytes changed on disk after the pack was written (overall.md 15:20).

## Merge points (integration landings; newest first)
- **c2d5d582d4 (batch 21, 14:30 UTC 12-19, pushed 14:33)**: plugins-v1 MP12 2ac6dd1439, users MP15
  d4138daf28, panels MP10 547372c127, proofs MP4 7daa3ad918, desktop-v1 MP9 5eda1d5b1b, harness-tools MP6 115f90f233,
  shipping MP9 37db4723a7 (conflicts additive: failing_provider client+mono, REASONS, backup/sqlite giving_way +
  busy deadline; generated files regenerated). Gates: checks.sh ALL CLEAN incl. `just types` 0 (first fully clean
  gate); contract/tern 0; desktop 691/0; areas 123/0, 123 passed (recovery green on monotonic), 705 passed + 3
  (completion x2 = shipping, docker reuse alone 2/2); panels E2E 9/1 (terminal-backends alone 3/3). Full run 18.
- **3f8e17d5ec (batch 20, 13:12 UTC 12-19, pushed with batch 21)**: core-v1 MP7 714f7040af, gateway-v1 MP7
  2bdc52473f, panels MP7 4314615774, harness-tools MP4 c8682817c5, cli-v1 MP5 631e0dc1bb, proofs MP3 71d3552c0b, scale
  MP9 c869d589b7, bots 18e3a7c715, users MP14 21c5082d0a, slash MP7 ff5ad2b227; mine: dcb1886980 oneshot JsonObject,
  c0be5111c7 spoken /compress preview counts stored content (core x gateway clash), f4101b92c1 /curator xfails off,
  79c0915f9c slash reload test via intended.py, a04d0bda70 store InstallId/MemberId, 3d76a4f5b4 connections.dial row.
  Gates: checks.sh clean but renderer casts (base); desktop 671/1, tui 221/1 (both alone ok), tern 25/0, formal 19;
  area 153+54 files classified (status log 11:3x, 12:0x); bots.e2e 15/0, app.test.ts table ok; battery census 695/700
  identical to batch 18. Full run 17 at it running (evidence for its "full suite pending" points).
- **FULL RUN 16 at 25c222ef28 (11:35-13:12, load 50-130)**: 9556 passed, 42 failed, 22 errors: classified in the
  status log (13:5x): one REGRESSION (harness-tools MP3 handoff), ENV browser real-profile family, shipping
  completion, rest load/base.
- **25c222ef28 (batch 19, 09:41 UTC 12-19, pushed, 211 commits; main checkout just tui build done)**: slash MP6 c840004b0e, terminal-v1 MP20 a7977e24f3 (supersedes
  MP19), shipping MP7 29888b5e43, scale MP8 511287578f, users MP13 2d8b5c1ff9, harness-tools MP3 38f8f151cb,
  plugins-v1 MP7 5dd476f121 (over the staged MP6), gateway-v1 MP6 3c81653907; mine: 460e2accbd hub_index memo
  JsonValue, 79b3055292 browser journal wrappers ParamSpec (py any row 1149 -> under 1148: the merged branches crossed
  the baseline together), 08a3dd828e + 5e471d65a2 tern bundle. Gates (final tree): contract/tern --check 0, uv lock
  --check ok, checks.sh clean + `just types` only the 3 base rows (land/checks-b19e.txt); tui 221/1 (switcher-panel
  frame-cost at load 63; alone 3/3), desktop 657/0 + tern 25/0 (pre-MP20 tree; MP20 is TUI/py only), formal all 19
  as expected (formal-b19c.out); area 122 files 1312 passed / 11 failed / 1 error (b19d-area.out) -> reruns + MP20
  files (b19e-area.out, 179 passed): skill_bundles collection error FIXED by MP20 (608f98343a), version warm stamp,
  slash personality, skill_hub tap order pass; voice.record busy (3 s take cap at load 60) passes alone 2/2;
  core_redact linear x7 (load); rpc drop-mid-turn (red at d2b7a2f0f0 in full15 too: base, load).
  Full suite pending: full run 16 at the landed head is the evidence for every "full suite pending" point in it.
- **d2b7a2f0f0 (batch 18, 02:15 UTC 12-15, pushed, 126 commits)**: gateway-v1 MP5 a8ca782c6b (80de6c983c), panels MP6 b5e264f305 (c468aef260),
  proofs MP2 3c5331ce1c (2a912a8ac8), + mine: c7c5a426fc lint (slop ruff rows from the merges), 395ab40844 TUI
  fixtures gain cache_write_tokens (semantic clash). Conflicts resolved keeping both sides (session/engine/
  sessions/policy/assembly/vault/methods; steers_returned = proofs' claim.taken over core's SteerInput). checks.sh
  all clean incl. TS after the lint fix; contract/tern --check 0; formal all 19 as expected (formal-b18.out); tui
  211/0, desktop 657/0, tern 25/0; area 74 files 562 passed / 4 failed (land/b18-area.out) = cli_vault keychain
  (all-extras venv ENV, known), ts02 linear (load), 2 gateway (pass alone 2/2). users MP12 not taken (asked MP13).
- **e9b9db51cf (batch 17, 01:48 UTC 12-15, pushed, 150 commits)**: plugins-v1 MP4 b9b31b4439 (07d03896bb), core-v1
  MP6 ead398377a (5155f816f8; conflicts with plugins MP4 in agent/session, rpc/assembly, rpc/live/engine resolved
  keeping both; contract regenerated; tern rebuilt), f9f4738038 import sort. checks.sh all clean incl. TS
  (land/checks-b17c.txt + ruff rerun); contract/tern --check 0; tui 211/0, desktop 634/0, tern 25/0; formal all 15
  as expected (formal-f9f4.out); area 159 files 1657 passed / 2 failed (REPL slash-confirm load; browser
  real-profile kill race, 9/9 alone). Main checkout: just tui build done.
- **FULL RUN 14 at b7ff34b396 (00:13-01:37, load 85-100)**: 8826 passed, 21 failed, 6 errors, 63 skipped (reasons;
  one HERMES_MAIN-family skip = main's optional anthropic extra), 17 xfailed. First full run to finish since 19:12
  (restore fix). Classified (land/full14-rerun1.log, alone in the main checkout): pass alone = slash context_all,
  memory_provider[trivial], docker x2, redact linear x5; ENV host hang = 5 teardown errors (main's pm worker in D
  state) + fallback[no-key] (main: "dependency lock still held": that worker holds install.lock; same again alone
  in [chain]); ENV cua-driver = rpc_display computer; load = REPL differential 11 (title race; 44/44 at idle in
  batch 13). Nothing attributable to a landing. Item-5 GREEN full run still needs an idle host after a WSL restart.
- **b7ff34b396 (batch 16, 23:23 UTC 12-14, pushed, 18 commits)**: desktop-v1 MP7 2a72e5aefe (8d82a4f75a; desktop only: windowed thread bounded
  after scroll-back, flows scrolls as a reader = the flaky wheel test, Home/PageUp/scrollbar let go of the end,
  sidebar search perf). checks.sh all clean incl. TS (land/checks-b16.txt); just desktop test 634/0 (desk-b16.log);
  E2E flows + thread-reader + thread-scale + sidebar-search + desktop-plugins 40/0 (e2e-b16/s1.log). No Python change.
- **79e6b92ee5 (batch 15, 23:14 UTC 12-14, pushed, 6 commits)**: 4e7a7c249d restore fsync (mine: `hermes import`
  no longer calls sync(2), which hung every backup test and so every full run on this host since 19:12),
  gateway-platforms MP1 9941a2ab7c. checks.sh all clean incl. TS (land/checks-b15b.txt; contract/tern --check 0 at
  the trial with MP7); backup roundtrip/property/differential 56 passed (restore-fix2.log); area 107 files: 1039
  passed, 4 failed = setup differential x3 (all-extras venv ENV, known) + model_auth[empty] (from plugin-api MP7,
  which was then set aside: rw/w0-pluginapi7-trial). desktop test 633/0 (no apps change in the landed set).
  Item 5 at 79e6b92ee5: full run 14 queued (tmp/w0/full14, out full14.out).
- **afaa4c6fb6 (batch 14, 21:00 UTC 12-14, pushed, 26 commits)**: terminal-v1 MP15 127baed300 (MP13-15; MP14 fixes
  the pm-installed TUI that could not start), slash MP5 2b8968367f, shipping MP6 e7eee62211, scale MP4 ca2c6fc488;
  mine: 4cecd082cf tern bundle (stale after slash's wire). checks.sh all clean + contract/tern --check
  (land/checks-b14.txt); just tui test 211/0; just desktop test 633/0; tern 25/0; area 72 files 839 passed / 0
  failed (land/b14-area.out). Main checkout: just tui build done.
  Item-5 at afaa4c6fb6: static/TS [x]; E2E queued (e2e-b14); full run BLOCKED by the host sync(2) hang (see 20:5x).
- **87288d4c0f (batch 13, 18:16 UTC 12-14, pushed, 31 commits)**: audit-docs MP1 ed588bd1e0, plugin-api MP6
  795e728d45, port-google-meet 10d2bf1e53; mine (from full run 12): cecae49f33 PyYAML-free tests, 3aee3f959b
  WhatsApp stand-in record, c533dfca70 cron differential stops main's gateway, 0013a0bb4c voice fake reads the
  guidance notice (tokens clash), 221b577e2b REPL settle (16-17 red -> 44/44 at idle). checks.sh all clean
  (land/checks-8728.txt), uv lock --check, formal 15/15 (formal-8728.out), area 1342 passed (3 setup ENV rows),
  battery 695/700 same-as-main identical (battery.Zlty). Run 13 there: incomplete (host hang), shards 0/4/5 4354
  passed, 5 failed (ENV/load).
- **FULL RUN 12 at fea2c64632 (16:21-17:05, idle host)**: 8762 passed, 24 failed, 6 errors, 61 skipped (reasons),
  17 xfailed; every failure classified (17:0x line below) and fixed in batch 13 or ENV.
- **fea2c64632 (batch 12, 13:09 UTC 12-14, pushed, 143 commits)**: shipping MP5 64c3c07364, slash MP4 0ab9e136fd,
  scale MP1 a0c92f6df3, plugin-api dde80c2fdf + port-bubblewrap MP2 72f0c531c3 + port-camofox MP3 8f2ad1f619 +
  port-google-meet 490c6e8808, codemode MP2 cand. 86ba253962; mine: 85059bd648 uv.lock [options] (lock check
  from a fresh clone), 7addef1bfb desktop round-trip row browser.reach, 6c35919810 code differential Stop().
  checks.sh all clean + contract/tern --check (land/checks-b12c.txt); tui 230/1 (Esc Esc load; 2/2 alone);
  desktop 633/0. Area run 1 (158 files, land/b12-area.out): 1740 passed, 6 failed, 4 errors: setup differential x3
  (all-extras venv; same at base), bubblewrap trust-anchors x3 (+3 teardown "left processes") and browser_api
  chromium start (setup error): load, all 7 pass alone at fea2c64632. Area run 2 (107 files, b12-area2.out): 940
  passed, 1 failed = code differential (Cancel.set str; fixed 6c35919810). Main venv synced, just tui build done.
  Item-5 status of this head: see the 14:45 line below (everything but the full run green).
  Item-5 set at fea2c64632: full run 12 requeued 13:09 (tmp/w0/full12), battery tmp/w0/battery.WyEX, formal
  (formal-fea2.out), E2E after the 271bfe5017 census ends in w0.
- **271bfe5017 (batch 11, 12:11 UTC 12-14, pushed)**: terminal-v1 MP12 52a9c1c676 (MP10-12), audit-docs MP1
  7510452421, desktop-v1 MP6 cand. 50fcbbd9fa (new dep @xterm/addon-serialize), tokens MP1 cand. a427568d4c,
  818d07597b (TUI test: per-input held). checks.sh clean; tui 231/0; desktop 633/0; tern 25/0; contract; formal
  15/15 (JAVA/TLA2TOOLS env); area 152 passed + 3 xfail, 0 failed (land/b11-area.out).
  (Its freeze was LIFTED at 13:05: 271bfe5017 could not be item-5 green; batch 12 landed. See fea2c64632 above.)
- **16912e0521 (batch 10, 11:48 UTC 12-14, pushed)**: core-v1 MP1 candidate ab6735cace, bots frozen candidate
  16ed7f29c8, a5b245edb0 (TUI differential on its own store: the main-store facts.json culprit), bots f-string.
  checks.sh clean; tui 210/0; desktop 615/0; tern 25/0 + bundle; contract; formal 15/15 as expected; TUI
  differential 17/0 (+2 xfail); area 381 passed, 14 REPL (terminal MP9 title regression, reported), 1 code-mode
  stop e2e load flake (2/2 alone).
- Item 5 at 16912e0521: formal [x]; checks [x]; tui/desktop/tern [x]; full run 12 [queued since 09:50, not
  started]; battery [running, battery.nMBu]; Electron E2E [waiting for a window, e2e-b8]; REPL differential [red:
  terminal MP10 needed]. Census at e0b0476329: battery 693/700, same-as-main identical to 2399f1111a.
- **e0b0476329 (batch 9, 10:23 UTC 12-14, pushed)**: terminal-v1 MP9 0058a3806e (+MP8) + TUI test fix 47664e85e9.
  checks.sh clean (ty, ruff, boundaries, patterns, slop 0, types 0, TS 0); just tui test 209/1 (/new TITLE race,
  known); just desktop test 608/0; tern 25/0 + bundle --check; contract --check; formal 15/15 as expected.
  Area 205 passed + REPL differential 26 ENV (main-store facts.json flapping; unverified on the merged tree).
- **51fcf3f27c (batch 8, 09:49)**: shipping MP4 cand. 98937f0782, slash MP3 b2afa40e93, battery ruamel fix.
  Area 304/0 (+30 skip, 10 xfail); tui 196/0; desktop 608/0; tern 25/0; formal 15/15.
- **01cb94757f (batch 7, 09:25)**: panels MP3, core-v1 44d5ad56d6, codemode 3135a04f53, gateway MP4 cand. a282f6a112,
  + PyYAML->ruamel, tern bundle + fixture, code-mode helper (Ran). Area 1150 passed, base rollback only.
- Item 5 at e0b0476329 (in progress): formal [x]; checks.sh [x]; tui/desktop/tern [x] (209/1 race); full run 12
  [queued], battery [running, battery.qOiC], Electron E2E [waiting for a window, e2e-b8].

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

## Resumed 2026-12-13 17:45 UTC (after the power cut; host rebooted 17:43)
- rw/w0 fast-forwarded to rewrite/first-principles 9442ebf908 (scrub merge, c48b0bbd84 gateway ambient refusal,
  docs/rewrite). Main checkout venv in sync with uv.lock (uv sync --frozen --inexact: no changes; extras present).
- FULL RUN 7 at 9442ebf908 (alone on the host, --timeout 10800, timings from run 5): results dir in tmp/w0/full7.dir.
  Main checkout frozen until it ends; landings stage in rw/w0.
- 17:53 other full suites started beside run 7 (gateway-v1 full6, users full-mp1): host load 25-27 on 24 cores.
  Run 7 is a census; item 5's set runs once, serially, on the post-landing head.
- Older power-checkpoint branches (item 4 of the resume plan): all eight + wt/rpc recorded in BRANCHES.md
  (section "Power-checkpoint branches"). Landed from them: tests/integration/test_store_identity.py (rw/w0 446b292570).
- STAGED in rw/w0 (not yet ff'd; main checkout frozen while run 7 runs in it):
  446b292570 store identity test; de163da60d merge terminal-v1 MP3 f0f21cab43 (checks.sh same as base:
  land/checks-tv3.txt; just tui test 162/0: land/tui-tv3.log; area suites: land/tv3-area.out);
  e8771df26d `uv lock --check` fixed (redundant [tool.uv] environments marker; lock byte-identical; check exit 0).
- desktop-v1 tip c9ebd99a9d (no merge point recorded) conflicts with rw/w0 in packages/wire/src/contract.ts and
  rpc/handlers/__init__.py (git merge-tree): the worker resolves when it merges the integration branch for its MP.
- FOR THE OVERALL LEAD (decisions blocking item 5's green checks, not mine to take):
  (a) py_types hermes.rpc optional_bag 29 > 6: 16 sites in rpc/methods.py, 4 types.py, 3 live/sessions.py, 2
      cron_types.py, 1 each server/assembly/display_types/links. Most are patch params (UpdateSession,
      UpdateProfile, UpdateProject, UpdateVaultItem, SaveCronJob: None = unchanged) and wire records whose fields are
      truly optional (BillingState, KanbanTask, Session): a tagged union is the wrong shape for them. The count
      predates the rule's baseline for rpc (rule added 7c76c7ea92). Options: `py_types.py --reset` at a merge (the
      script reserves it for the overall lead), or a rule change that does not count patch params. I will not
      raise the baseline or narrow the rule myself.
  (b) slop hermes.kanban module_string 1 > 0: kanban/launch.py:148 spawns `-m hermes.services.kanban.worker`, the
      same detached-worker form as gateway/process/maintenance.py:67 and cli/commands/curator.py:87 (inside their
      packages' baselines). Needs a declared detached-entry table in slop.toml or a CLI verb; both are design calls.
  (c) plugins module_state 2 / tools module_state 5 and the browser/computer tests' shared store: plugins-v1 R3, R4.

## From plugins (2026-12-13, evening)
- R4 done (3d70d8e1a9): the browser/computer-use tests own a store (tests/integration/own_store.py). I did not touch
  test_core_tools_surface / test_cli_repl_vs_main start-modern: they read the deferred tool list from a real home
  and fail for the same store reason; if they still fail at my merge point I will give them the same store.
- R3 (module_state rows) is not a rename job: all seven sites are process-wide rendezvous (a memory provider object
  claimed by one binding across profiles; one Chromium per user-data dir across conversations; one virtual display
  per profile across RPC services). A real owner means a process-level object made by each surface's assembly and
  passed down through ToolContext / Plugins.open (many call sites). Proposal and sites in plans/plugins-v1.md
  ("R3 not done"). Tell me whether to spend the time on it now (it touches agent/rpc/gateway assembly) or after
  message_agent and the mobile connector; I will not hide the state in a class attribute.

## From gateway (W5, 2026-12-13 18:45 UTC): MP2 recorded
rw/gateway-v1 9c320f67db (Telegram location + discord/matrix capability rows on top of the integration head
9442ebf908; d3dfd4369c is already in as c48b0bbd84). checks.sh identical to 9442ebf908; full suite 8008 passed,
33 failed + 1 error, none in gateway/ or model/, all triaged (plans/gateway-v1.md "MP2"). Next: MP3 on
rw/gateway-v1-routes (plugin HTTP routes for the mobile connector, left-out items' plain lines, an API hang fix,
chat cwd, /v1/skills).
- 18:40 staged in rw/w0: 4ceabf94f8 (test_agent_import_cost red since W0's own hoist 1b1d334a32 put the checkpoint
  store import at the package top: moved back into move_profile; 8/8), cb18d2e25c merge gateway-v1 MP2 9c320f67db
  (clean, 10 files), f55fdd9690 (setup secrets property: a comment's "true" read as a leaked key; parsed check).
  NOTE: I ran `git stash` once by mistake in wt2/w0 (popped at once, only my uncommitted test edit was in it).
- core_tools_surface and cli_repl start-modern are the shared-store class (computer_use not found): sent to plugins-v1
  with R4 under "From integration" (18:25).
- FULL RUN 7 at 9442ebf908 (rewrite-suite.SeOMFm, beside two other full suites, load 25-38): 35 failed, 7998
  passed, 34 skipped, 7 xfailed in 3497 s. Classified:
  shared-store class 19 (browser_exec 9, browser_vault 4, computer_use 3, rpc_display computer 1,
  core_tools_surface 1, cli_repl start-modern 1): plugins-v1 R4. Ratchets 2 (slop, py_types): lead decisions (a)(b)
  and plugins-v1 R3. agent_import_cost 2: FIXED 4ceabf94f8 (mine: 1b1d334a32). setup_vs_main 4 + cli_vault_vs_main
  1: ENV, FIXED: at 14:37 someone ran an all-extras `uv sync --inexact` in the main checkout venv (150 packages:
  keyring, faster-whisper, torch, ...), so the rewrite reported keyring and local STT that main's runtime lacks.
  Restored 18:52 with `uv sync --frozen --group dev --extra telegram --extra teams --extra discord --extra slack
  --extra bedrock --extra azure-identity --extra vertex --extra google-chat --extra matrix` (147 removed): all 5
  pass (two setup cases needed a rerun alone: load). RULE: never sync extra extras into the main checkout venv.
  Load: redact linear x2-3, approval ts02, core_tools_memory, cli_tui shared_metrics x2 (pass in rw/w0 alone).
  slash_terminal undo/retry: fails 3/3, main's reply timing: sent to slash.
- 18:57 LANDED batch 1: rewrite/first-principles = f55fdd9690 (pushed, scan clean): store identity test, terminal-v1
  MP3, uv lock check, import-cost fix, gateway-v1 MP2, setup secrets test fix. Gates on the merged tree:
  checks.sh same as base (land/checks-batch1.txt), just tui test 162/0, terminal area 116 passed, gateway area 197
  passed (land/gw2-area.out). Desktop told to merge (contract.ts, rpc/handlers conflicts).
- 18:59 LANDED 617b7e9216 (ty 14 -> 0 with all extras: edge-tts/Porcupine/sherpa calls typed); pushed.

## From the overall lead (2026-12-13 20:05 UTC): answers to your two ratchet questions, and the venv
1. **hermes.rpc optional_bag.** The rule targets state bags (several optional fields standing for states). A patch
   request where every field means "unchanged when absent" is a different, legitimate shape. Do not reset blindly and
   do not narrow the rule by pattern. Instead: declare the patch types explicitly, by name, in the type-count config (a
   `[patch_types]` list, each entry with a one-line reason, ratcheted: the list may not grow without a reason), have
   py_types.py skip only those, and lower `hermes.rpc` optional_bag to what remains. Any remaining record whose
   optional fields stand for states gets a tagged union. Record the reset of that one row in the commit body.
2. **hermes.kanban module_string.** Approve a declared table of detached-process entry points in slop.toml (beside
   `[lazy_seams]` and `[module_tables]`): each `-m <module>` the product spawns, listed with its reason; the check
   accepts only those. Put the two other packages' existing `-m` uses in it too, so the baselines drop by the same
   amount.
3. **The venv at 14:37 was me** (an all-extras sync in the main checkout to run the Azure tests for the security fix).
   Sorry. From now on nobody syncs extras into the main checkout's venv; tests that need an extra run in a worktree.

## From gateway (W5, 2026-12-13 19:55 UTC): MP3 candidate waits for a full run
rw/gateway-v1 8512a9cddc (checks.sh identical to 9442ebf908, area suites green). Its full run timed out on every
shard at host load 70-98; it reruns when the load drops below 30. MP2 (9c320f67db) is recorded and landable.

## From the overall lead (2026-12-13 20:40 UTC): full suites go through a queue now
Host load reached 70-98 and full runs timed out with a third of the tests run. From now on run every full suite with
`/home/dev/workspaces/_refs/full-suite.sh <shards.py arguments without --jobs>` from your worktree: at most two full
suites run on the host at once; it waits for a slot. Targeted suites stay free. Disk is down to 85 GB: delete scratch
you no longer need (old results directories, built bundles, copied homes).

## From the overall lead (2026-12-13 20:55 UTC): one unclear candidate must not block the queue
Five merge points wait behind the users MP1 recheck. When a candidate needs investigation, set it aside (reset rw/w0
to the last good point or stage it on a side branch), land the next candidates in order, and come back to it. Land
slash MP2 (fc7d1031c4), terminal-v1 MP5 and desktop-v1 MP3 now if their own checks pass on top of HEAD; users MP1+MP2
follow once its three differential files are understood. If a recheck is only waiting for host load, say so in the
worker's checklist and move on.
- 20:10 users MP1 cf5fb145fd NOT landed: 3 of its own test files fail (update_bridge x2 and gateway_update_crossing
  also in wt2/users; kanban_reads: ELAPSED unmasked): sent under "From integration" in users.md. The trial merge is
  kept on branch rw/w0-users-trial (65155102d8); rw/w0 moved back to 617b7e9216 (branch -f on my unpushed staging
  branch, nothing else lost).
- BATCH 2 staged in rw/w0: 881b5a4218 terminal-v1 MP5, f0e0dfc98c slash MP2, e0a2c5d468 desktop-v1 MP3 candidate
  (conflicts: rpc/handlers both kept; contract.ts regenerated, --check clean), 3c006785a9 plugin-api MP1 (with
  plugins-v1 f96e83a019), da81285f12 advanced-delegation port. pnpm install needed --prefer-offline (new packages
  not in the offline cache). Checks + 76 area files + just tui test + just desktop test running (land/*-b2*).
- (plugins, ~21:30) The landable slice is rw/plugins-v1-land (f96e83a019 + test_core_tools_surface owning its store
  ad25c81f10 + integration 617b7e9216 merged + a lint line), full run in progress (tmp/plugins-v1/runs/land1.txt,
  --timeout 14400 at host load ~60); I record it in plans/plugins-v1.md when it is in. It does not contain
  rw/gateway-v1-routes (the mobile connector), which is on rw/plugins-v1 after it.
- test_cli_repl_vs_main[start-modern] is NOT fixed by an owned store: it is main's side that loses cua-driver.
  main finds it through its own pm records (pm/install.py installed_package: the lock's artifact identity and the
  install's facts), which the rewrite's pm take-over converted and dropped in the shared _refs/baseline-runtime.
  A store written by hand does not satisfy main's lookup (tried). Fix in the environment: give main its own
  runtime store (HERMES_RUNTIME_DIR for b.sh pointing at a copy no rewrite process uses) and run main's
  `hermes computer-use install` there once (network). That is a host/environment step for you or the lead.
- 20:47 LANDED batch 2: rewrite/first-principles = f80946b03b (pushed, scan clean; 128 commits): terminal-v1 MP5,
  slash MP2 final (7f21f3f855), desktop-v1 MP3 (899fccb32e), 2e27b86f7e (my fix: FrictionSeen.kind -> friction,
  the contract test reserves `kind` for tags). NOT in it: plugin-api MP1/port (its own note: needs gateway's
  [[http]] routes (API 1.5) first; trial kept on rw/w0-pluginapi-trial; the pair also pushed rpc late_import to
  116 > 115 with slash), users (sent back). Gates on the merged tree: checks.sh base rows only, ty 0, contract
  fresh (land/checks-b2c.txt); 76 area files 957 passed, failures fixed or load (pass alone); just tui test 191/0;
  just desktop test 603/0; slash integration + chat diff pass. Main checkout: pnpm install done.
- FOUND: wt2/w0's apps/desktop/node_modules and scripts/contracts/desktop/node_modules were symlinks into the main
  checkout, so earlier TS checks in w0 read the main checkout's apps/desktop/ipc. Replaced by w0's own install.
- DISK 20:40: 52 GB free; removed my tmp/w0/pmfix.wrik (9.5 GB) and battery.3Jkz (2 GB).
- 20:57 LANDED batch 3: fbc89073df = terminal-v1 MP7 (fcb81571b1) + desktop-v1 MP4 (6c836512a5); checks.sh base rows, ty 0; just tui test 196/0; just desktop test 602/0; terminal area 105 passed + 1 load (passes alone). Pushed.
- DISK 21:00: /tmp/pytest-of-dev held 165 GB of pytest basetemps (pytest-N dirs; retention not pruning under many concurrent sessions). Removed the 32 created before 19:50 (every running pytest started at or after 19:56, so none was in use): 53 -> 112 GB free. Workers: these grow with each full run.

## From the overall lead (2026-12-13 22:40 UTC): the two ratchet rows are already decided
See "answers to your two ratchet questions" above (20:05 UTC): hermes.rpc optional_bag via an explicit, named,
reasoned `[patch_types]` list (then lower the row to what remains; tagged unions for the rest), and kanban
module_string via a declared table of detached-process entry points in slop.toml (the other two packages' `-m` uses
go in it too). Do both in your next batch.
- 21:10 slash terminal differential at fbc89073df: all pass (undo/retry fixed by slash 70a6cd3733). users withdrew MP1/MP2 (their full run found more; watchdog disarm fix e13689ba55 pending).

## From gateway (W5, 2026-12-13 21:30 UTC): MP3 recorded
rw/gateway-v1 8512a9cddc (on MP2): plugin HTTP routes for the mobile app connector, left-out items' plain lines and
graceful fallbacks, an API hang fix, chat/API cwd, /v1/skills. checks.sh identical to 9442ebf908; full suite 8018
passed, 33 failed + 1 error, none from MP3 (plans/gateway-v1.md "MP3": one tools MCP test is flaky, a
gateway differential has a main-side nondeterminism I am fixing next). Landing MP3 lands MP2 with it.

## Resumed 2026-12-13 21:17 UTC (fresh session; integration head fbc89073df)
- Queue at 21:17: nothing landable. users withdrew MP1/MP2 (new MP pending); plugins-v1 land candidate
  20f7811436 waits for its full run (runs/land1); gateway-v1 MP3 not recorded; plugin-api MP1 + port wait for
  both; cli-v1/core-v1/tokens: no MP; shipping MP1 candidate 5b14dad1cf waits for its full run (full3).
- Lead decision 2 DONE on rw/w0 ef5d5ef635: slop.toml [detached_entries] (5 spawned modules with reasons; exempt
  only right after "-m" in a list/tuple literal); module_string cli 116->114, gateway 3->0, rpc 4->0, plugins 1->0,
  kanban 1->0 (lowered cell by cell: --ratchet would take ~50 unrelated cells and remove waiting MPs' headroom).
  BUG FIXED there: systemd fallback ran `-m hermes.cli.entry` (no __main__ guard: exits 0 doing nothing) -> `-m hermes.cli`.
- Lead decision 1 DONE on rw/w0 89e06b189a: scripts/lint/py_types.toml [patch_types] ("module:Class" = reason;
  UpdateSession, UpdateProject, UpdateProfile, UpdateVaultItem, SaveCronJob); --check fails on a reasonless or
  stale entry; rpc optional_bag ONE-ROW RESET 6 -> 24 (29 minus 5), recorded in the commit body.
- Tagged unions, classification of the 24 remaining rpc bags (src/hermes/rpc):
  CONVERTED: methods.py ModelPlan (choice None = open the picker) -> step: ModelPick | ModelApply (row 24 -> 23).
  CANDIDATES, set aside until the queue drains (core paths other workers edit): methods.py:735 Follow (epoch+after
  = resume cursor vs first follow), live/sessions.py:102 Job / :228 Entry (`note` = a stored local result, not a
  turn input), live/sessions.py:246 SessionLive (claim/compacting/lease = idle|claimed|compacting), methods.py:1826
  VaultFields (category decides the fields on add; patch body on edit).
  NOT STATES (truly optional data or independent resources): assembly Services, cron_types CronAttempt (status
  Literal carries the state; rows merged from ledger/chats/output files), CronOptions, display_types DisplayStatus,
  links LinkPreview, NewSession, CreateProfile, CompletePath, BrowseFolders (absent = default/query),
  ProviderAccount, VaultItem, BillingState, TaskAttempt (main's task_runs row), server Connection, types Session,
  Profile, CronJob, KanbanTask (read records with nullable columns).
- BASE ISSUE at fbc89073df: tern test "a low disk reminder stays in the dock until the profile accepts a choice"
  fails (commands.run: $.lines missing) in the main checkout too.
- 21:43 LANDED batch 4: rewrite/first-principles = 70dbfef6fe (pushed): ef5d5ef635 detached entries, 89e06b189a
  patch types, a897001041 ModelPlan union (+ 70dbfef6fe lint). Gates: checks.sh slop = the 2 plugins/tools
  module_state rows only (kanban gone), type rows 0 (rpc row closed), ty 0, TS typecheck/lint/fmt 0
  (land/checks-ratchets.txt); slop + type ratchet tests, gateway service/lifecycle, model switch/settings/metrics,
  slash model differential pass; just tui test 196/0 after the fake fix; tern 24/1 (base). Full suite: with the
  next batch.
- Told terminal-v1 (models.plan shape) under "From integration".
- 21:44 FULL RUN 8 (batches 2-4) at 70dbfef6fe in the main checkout via the queue (slot 2), --timeout 10800: tmp/w0/full8 (out: tmp/w0/full8.out). Main checkout frozen until it ends; landings stage in rw/w0.
- 21:50 formal/run.sh at 70dbfef6fe (w0 = head): all 15 models as expected (tmp/w0/formal-70db.out).
- 22:1x STAGED in rw/w0 (main checkout frozen for run 8): 36ca218aa8 merge shipping MP3 2aaba00068 (conflicts: hermes.cli.install moved to services; resolved). checks.sh base rows (land/checks-ship.txt); area 206 passed/3 skipped + base slop (land/ship-area.out); just desktop test 608/0. Trial: plugins-v1-land merges clean on rw/w0 (side branch rw/w0-stage-pl); gateway-v1-routes conflicts with plugins-v1 in REASONS.md and cli/repl/app.py.

## Resumed 2026-12-13 22:05 UTC (after the second power cut; integration head 70dbfef6fe)
- Lead decisions (patch_types, detached entries) were already landed in batch 4 (70dbfef6fe). Full run 8 was cut
  by the power loss (incomplete; removed).
- 22:09 LANDED shipping MP3 (36ca218aa8, contains MP1 5b14dad1cf, MP2 74aa1a9a82): gates were done before the cut
  (checks.sh base rows land/checks-ship.txt; area 206 passed; just desktop test 608/0). Pushed (30 commits).
- 22:10 FULL RUN 9 at 36ca218aa8 in the main checkout (slot 1, host idle, --timeout 10800, timings run 7):
  tmp/w0/full9 (out full9.out). Main checkout frozen until it ends; next batch stages in rw/w0.
- 22:2x BATCH 5 STAGED in rw/w0 (on 36ca218aa8): e918660587 gateway-v1 MP3 8512a9cddc (clean); be151c2e6b
  plugins-v1-land 20f7811436 (REASONS both kept; repl app.py: plugin notice lines + runtime line); 9ae753e22a
  plugin-api MP1 83ada3f0e3 (sdk conflicts: API 1.6 keeps 1.5's [[http]]); 5691a169c8 advanced-delegation port
  5bf7a2c983 (clean); 2fa424d227 desktop-v1 MP5 7dc0bb248e (REASONS both kept); 74a54cf057 mine: rpc late_import
  118 -> 115 (three call-level imports in rpc/live/engine.py from MP3/plugins hoisted; `from hermes import plugins`
  lazy package). checks.sh: ty/ruff clean, slop = the 2 base module_state rows, types 0, TS 0 (land/checks-b5.txt).
  Area: 85 files via shards --jobs 3 (land/b5-area.out). Next in queue: elevenlabs-music port dca0f53b4a (contains
  sound-effects 2f960078a0; merge-tree clean).

## From plugins (2026-12-14 ~22:40): the plugins land candidate moved to rw/plugins-v1-r3
Land **rw/plugins-v1-r3** (worktree wt2/plugins-v1-mp), not 20f7811436: it is rw/plugins-v1-land + R3 owner objects
(the plugins/tools module_state rows back to 0) + integration 70dbfef6fe merged (abf867a9e9, REASONS rows from both
sides kept) + 9cef047874 (a late import hoisted: rpc late_import was 116 > 115) + b33192c731 (the REPL differential
owns its runtime store: start-modern green; red on 70dbfef6fe) + 15a6393f73 (skill_manage TS05 precondition counts
overlapping matches; Hypothesis counterexample from land1). Head and checks: plans/plugins-v1.md "Merge points".
land1 (full run of 20f7811436 at load ~100): 29 failed, all classified there; base items seen on 70dbfef6fe: two
gateway Hypothesis counterexamples (told gateway-v1), REPL `[secret]` (told cli-v1), and three tests that fail in a
venv carrying every extra (cli_vault: keyring installed changes the keychain line; setup x3 and REPL
ctrl-c-streaming) and pass in the integration venv's package set.
- Batch 5 area run (85 files, 691 tests): 688 passed; slop = base rows; agent_import_cost x2 NEW from plugin-api
  MP1 (setup.py imported delegation.child.section, loading a deferred module): FIXED 83c2126641 (section() to
  delegation/routing.py; told plugin-api). After it: ty 0, ruff clean, slop base rows only, types 0, TS 0
  (land/checks-b5b.txt); import cost + delegation/advanced-delegation differentials pass; just tui test 196/0;
  just desktop test 608/0; wire contract --check ok. plugins land1's 3 property failures pass alone (load).
- 2399f1111a merged elevenlabs-music port dca0f53b4a (with sound-effects 2f960078a0), clean; area: land/el-area.txt.
- elevenlabs area: 43 passed + slop base rows (land/el-area.txt); ty 0.
- 22:41 LANDED batch 5: rewrite/first-principles = 2399f1111a (pushed, 72 commits): gateway-v1 MP3, plugins-v1-land,
  plugin-api MP1, advanced-delegation port, desktop-v1 MP5, elevenlabs music+sfx ports, my 74a54cf057 (rpc
  late_import) and 83c2126641 (import cost). Run 9 (at 36ca218aa8) stopped unfinished to run the batch-5 head
  instead (killed by its process group; no leftovers). FULL RUN 10 at 2399f1111a queued (both slots taken by
  terminal-v1 and slash at 22:41): tmp/w0/full10 (out full10.out). Main checkout frozen once it starts; next
  landings stage in rw/w0. Main checkout: no install needed (apps/desktop/package.json gained only "homepage").
- ITEM 5 at 2399f1111a (rw/w0 = head): formal/run.sh all 15 models as expected (tmp/w0/formal-2399.out); checks.sh =
  land/checks-b5b.txt + ty 0 after 83c2126641 (slop: only the 2 module_state base rows, plugins-v1 R3); just tui
  test 196/0, just desktop test 608/0. Running: copied-home battery (tmp/w0/battery.dir; rewrite = main checkout
  venv, main's extras), Electron renderer + main-process E2E in w0 (tmp/w0/e2e-2399, load ~40: CDP timeouts get
  rerun), full run 10 queued.
- 22:5x E2E first attempt void: w0's (and the main checkout's) electron package had no dist/ binary (pnpm
  --prefer-offline skipped the download). Installed in w0 from the local cache (node install.js with
  ELECTRON_CACHE=tmp/cache/electron, v44.10.2 zip present). E2E restarted (tmp/w0/e2e-2399).
- New staging worktree wt2/w0s (rw/w0s, all extras venv, no node_modules) so staging does not wait on w0's E2E
  runs. 3428f40243 merge rw/plugins-v1-r3 15a6393f73 (R3 owner objects: slop module_state rows plugins 2 / tools
  5 -> 0, i.e. NO slop row over baseline; REPL differential owns its store; TS05 precondition). Conflicts:
  REASONS (theirs subset of ours), engine.py (ours). ty 0, ruff, slop, types clean. Area: land/r3-area.out.
- r3 area (19 files, 219 tests; load 50-97): 216 passed, 1 skipped; REPL differential [secret] (base, told cli-v1 by
  plugins) and [slash-confirm] (passes alone with start-modern: 2/2): load. r3 good.
- ce4cc541d0 merge rw/panels MP1 b1a4d989d9 in w0s (plugins/__init__ TYPE_CHECKING conflict, both kept): ty 0,
  ruff, boundaries, slop 0 rows, types 0, contract --check ok. Panels area: land/panels-area.txt. TS checks +
  desktop tests run in w0 after its E2E (w0s has no node_modules).
- BATTERY at 2399f1111a (read,profiles,config,turn,sessions; offline; main side by side; rewrite = main checkout
  venv; tmp/w0/battery.NvoQ): 695 ok of 700 (home-c 510/513, home-a 126/127, home-b 59/60), same as main 397/92/40.
  vs 000d923813: (1) ONE TRACEBACK, rewrite only: `chat --resume <recent> (as stored)` printed "Shared-metrics send
  pass failed" + sqlite "database is locked" (store/metrics.py:914) on the terminal: no CLI process installs
  core.log.setup (only gateway/process/serve.py:477), so warnings go to logging.lastResort and agent.log is never
  written by CLI sessions (main writes it on every command). Sent to cli-v1 ("From integration"). The other 4
  non-ok rows exit 1 on main too. (2) `skills list` 15 -> 12 same: the rewrite lists
  `advanced-delegation:model-routing` (the port's skill; main's 1.2.0 plugin does not list it there): told
  plugin-api. (3) `-z <turn>` 5 -> 1 same: the deferred-tool count in tool_search's description is main's +1 on
  every profile (likely computer_use: main lost cua-driver when the shared baseline-runtime store was taken over,
  the same cause as REPL start-modern (plugins' diagnosis); environment, not product: GUESS, not proven).
  FOR THE LEAD (host step): give b.sh its own runtime store (HERMES_RUNTIME_DIR copy no rewrite process uses) and
  run main's `hermes computer-use install` there once (network).
  Check (23:20): under b.sh, main's tools.computer_use_tool.check_computer_use_requirements() is False although
  cua-driver is on PATH (baseline-runtime) — supports the computer_use explanation for (3).
- w0s (ce4cc541d0 = 2399f1111a + plugins-v1-r3 + panels MP1): pnpm install --offline + electron from cache;
  checks.sh ALL CLEAN for the first time: ty 0, ruff, boundaries, patterns, slop 0 rows, types 0, TS 0
  (land/checks-b6.txt); panels area 95 passed (land/panels-area.txt); just desktop test 608/0. Pending: panels'
  memory-settings E2E (after w0's E2E set), then ff rw/w0 + main checkout (frozen once run 10 starts).
- 23:35 LANDED batch 6: rewrite/first-principles = ce4cc541d0 (pushed): plugins-v1-r3 15a6393f73 (R3 owner
  objects, REPL store, TS05) + panels MP1 b1a4d989d9. Run 10 had not started yet, so it will test ce4cc541d0
  (full10.dir updated). rw/w0 stays at 2399f1111a until its E2E set ends, then fast-forwards.
- E2E at 2399f1111a (w0): renderer 334 pass / 1 skip / 1 fail in 75 files (projects: "create projects from an
  agent and a chat, then undo..." timed out waiting for the launch chat's menu; load 40-97); main-process run void
  (my DESKTOP_TEST_TMP dir did not exist: mkdtemp ENOENT). rw/w0 fast-forwarded to ce4cc541d0. E2E set at
  ce4cc541d0 queued in w0 behind desktop-v1's and panels' own E2E batches (tmp/w0/e2e-ce4c: main.log then
  renderer.log).

## Resumed 2026-12-14 07:30 UTC (after the host reboot ~00:18; integration head ce4cc541d0)
- Died with the reboot: full run 10 (queued, never started: full10.out empty) and the E2E set at ce4cc541d0 (never
  started). rw/w0, rw/w0s, main checkout all at ce4cc541d0, clean. Disk 194 GB free; load 0.2.
- Ratchet decisions confirmed landed (batch 4, 70dbfef6fe): slop.toml [detached_entries], py_types.toml [patch_types].
- 07:40 E2E set at ce4cc541d0 in w0, alone on the host (tmp/w0/e2e-ce4c: run.sh, RUN, main.log then renderer.log).
  No package.json/lockfile change 2399..ce4c. While it runs: no pytest/battery/full suite of mine, no change in w0
  (staging in w0s, git only). Full run 10 at ce4cc541d0 queues the moment E2E ends (main checkout, --timeout 10800).
  Preflight: /tmp/.git absent, docker up, main checkout venv 119 packages (main's extras only), timings dir present.
- Queue at 07:40: nothing recorded as landable (gateway MP4, slash MP3, bots MP1, codemode MP1, panels MP1-3 wait on
  full runs that died; core/users/cli/tokens/scale: none; terminal MP8 in progress). Merge recorded SHAs only, never
  wip(power-checkpoint) tips.
- 07:45 STAGED in rw/w0s (git only, checks after E2E): merge panels MP3 9c30dc1938 (contains MP2 82c820c244; TS
  only, clean). Trial merge-tree vs w0s: gateway MP4 candidate d17626c3d9 clean; slash ee40015e14, bots ab9c54fd40,
  codemode a7701ebd5c conflict only in generated packages/wire/src/contract.ts (regenerate). bots MP1 history holds
  a wip(power-checkpoint) 9b907c1719 (from the 13:52 cut) under later commits: review its diff before landing.

## From plugins (2026-12-14 08:20): base collection errors at ce4cc541d0, one line
Three test files `import yaml` and fail at collection in the integration venv (no PyYAML; the project uses
ruamel.yaml): tests/integration/test_plugins_advanced_delegation.py, tests/differential/
test_plugins_advanced_delegation_vs_main.py, tests/integration/test_rpc_local_models.py (`.venv/bin/python -I -c
"import yaml"` -> ModuleNotFoundError in /home/dev/workspaces/hermes-agent). Told plugin-api too.

## From codemode (2026-12-14 07:55)
codemode MP1 candidate is now 29eb98476b (supersedes a7701ebd5c and 3d378edeaf; adds: time at an approval
prompt inside a code-mode program is not program time, and a call past the deadline is never asked or run; integration ce4cc541d0 merged in, contract.ts
regenerated, and the semantic clash of two `ToolContext.surface` fields fixed by renaming mine `tools`). Full suite
queued; the merge point is recorded at the top of plans/codemode.md when it returns.
- 08:10 E2E attempt 1 VOID: `just e2e` passes `tests/e2e` to bun, a SUBSTRING filter, so it also ran the 80 renderer
  files (src/tests/e2e) at 60 s against a STALE dist/renderer (the recipe builds only main). Killed (and its orphans).
  Rerun 08:12 with run.sh: build + renderer, `bun test ./tests/e2e` (exact path) for main-process, then src/ renderer.
  Note for desktop-v1: the `e2e` recipe should pass ./tests/e2e. Host load ~28 from other workers' full suites.
- 08:11 E2E main-process at ce4cc541d0: 224 pass, 10 skip, 0 fail, 16 files (113 s) (packaged/clean-install/deb/
  AppImage files need HERMES_DESKTOP_PACKAGED etc.: skipped). Renderer running (e2e-ce4c/renderer.log).
- Batch policy (lead 11:55): land candidates whose own evidence is in except the full run; one full suite per batch.
- BATCH 7 STAGED in rw/w0s (on ce4cc541d0): panels MP3 9c30dc1938 (+MP2); a171f71130 core-v1 MP1 44d5ad56d6;
  be91951d80 codemode MP1 29eb98476b (conflicts additive as codemode predicted + program.py `.outcome` for core's
  Ran); a3605ed2e3 lint (core's 122-col test line: slop tests.integration ruff 5>4); dbc9f6b956 users MP4
  candidate 9dd202fa7b (store import); dc2c85d658 gateway MP4 candidate a282f6a112 (sessions.py: core's Stop hold
  and gateway's pause drop combined: held queue is never pause-dropped; REASONS both). slash ee40015e14 NOT taken:
  superseded on rw/slash (session 6), waiting for its new MP. checks.sh after codemode: all clean once the lint fix
  is in (land/checks-b7a.txt); ty/ruff/contract clean after gateway. Area: 105 files (land/b7-area.out).
  EDGE for core/gateway (not blocking): new input lifts a person's hold and starts held pausable inputs even while
  `hermes pause` holds new work (only reachable by a non-pausable steer during a pause).

## Resumed 2026-12-14 08:55 UTC (after the 08:21 power loss; integration head ce4cc541d0)
- Died with the cut: renderer E2E at ce4cc541d0 (4 fails so far at load ~28, incomplete; main-process 224/0 done),
  batch 7 area run (land/b7-area: nothing written). No wip commit in w0/w0s; both clean.
- 08:58 w0s: codemode candidate moved 29eb98476b -> 3135a04f53 (2 commits: stopped program refuses next call;
  e2e); merged clean on top of batch 7. Rerunning batch-7 area + checks in w0s; then land, then item 5 set on it.
- 09:01 batch 7 at w0s 2b721c4ca2: checks.sh ALL CLEAN (ty, ruff, boundaries, patterns, slop 0, types 0, TS 0) +
  contract --check ok (land/checks-b7b.txt); just tui test 196/0 (tui-b7.log); just desktop test 608/0
  (desk-b7.log). Area 105 files running (land/b7-area.out).

## From the overall lead (2026-12-14 09:25 UTC): one branch holds everything (standing instruction)
The operator wants to look at one branch only: rewrite/first-principles. It must carry, besides the code, every
decision, log and ledger for context, scrubbed: _refs/notes (spec, plans, briefs, QUEUE log, resume notes, harness
rules and ledger, the operator's directions), the 13-Dec audit and harness audit reports, the Codex supervisor's
audits and the operator's extracted prompts, and decisions.tsv. The scrubber does all of it: before EVERY push-sync.sh,
run `NOTES_DST=/home/dev/workspaces/_refs/wt2/w0/docs/rewrite python3 /home/dev/workspaces/_refs/tmp/sanitize-notes.py`
in your staging tree, commit the change if any ("docs(rewrite): working notes as of <time>"), then fast-forward and
push as usual. The separate branch rewrite/notes is deleted. A branch rw/audit-docs (being built) adds AUDIT.md and
`just audit`: land it when its merge point appears in plans/audit-docs.md.
- 09:05 rw/w0 ff'd to 2b721c4ca2 (batch 7); E2E set started there in w0 (tmp/w0/e2e-b7: RUN, main.log,
  renderer.log; load ~29 from two queued full suites: CDP-timeout failures get rerun alone per file).
- 09:05 users 9dd202fa7b SET ASIDE from batch 7 (owner: DO NOT LAND; MP5 51b45115c7 pending its full run).
  rw/w0 and rw/w0s were already pushed at 2b721c4ca2 (with users), so batch 7 is restaged on a NEW branch
  rw/w0s2 (w0s worktree): a3605ed2e3 + fc0022cc31 gateway MP4 a282f6a112 (sessions.py = dc2c85d658's resolution;
  serve.py/REASONS without users' side) + c36ea048fd codemode 3135a04f53 + PyYAML fix (3 tests -> ruamel, the
  plugins 08:20 collection errors). E2E at 2b721c4ca2 and the area run were killed (head moved). Old staging
  2b721c4ca2 stays on rw/w0/rw/w0s (not landed); w0 moves to rw/w0s2 next.
- 09:08 rw/w0s2: 4208a3d035 tern bundle rebuilt (`build.ts --check` failed at ce4cc541d0 already: wire changed
  since the last rebuild); 2nd commit: tern fixture answers commands.run with lines/effect (the base failure since
  fbc89073df): tern 25/0 + --check ok. checks.sh at 7025741dac all clean + contract ok (land/checks-b7c.txt).

## From the overall lead (2026-12-14 09:40 UTC): the main checkout moved: merge before your next fast-forward
The operator wanted the notes live at once, so the overall lead committed docs/rewrite directly on the main checkout
(57533b934e) and pushed it. Your staging branch rw/w0 is no longer a descendant: merge
rewrite/first-principles into rw/w0 (only docs/rewrite changed; no conflicts expected) before your next fast-forward.
The standing instruction stands: refresh docs/rewrite with the scrubber before every push.
- 09:30 batch-7 area at 7025741dac (87 files, land/b7b-area.out): 1150 passed, 7 failed -> code mode 5 (semantic
  clash: core's run() returns Ran; codemode's test helper read .content) FIXED ed78792c6c (13/13); docker throwaway
  container: passes alone (load); slash gateway rollback differential: BASE (fails at ce4cc541d0 too: test still
  expects the chat's checkpoints in the profile folder, stale since gateway's chat cwd; rw/slash already has the
  updated test: lands with slash's next MP).
- 09:25 LANDED batch 7: rewrite/first-principles = 01cb94757f (pushed, 68 commits; merges the lead's docs commit
  57533b934e, notes regenerated): panels MP3 9c30dc1938 (+MP2), core-v1 MP1 candidate 44d5ad56d6, codemode
  3135a04f53, gateway MP4 candidate a282f6a112, + mine: lint wrap, PyYAML->ruamel (3 tests), tern bundle rebuilt +
  tern fixture, code-mode test helper (Ran). NOT in it: users (set aside). Gates on the merged tree: checks.sh all
  clean + contract ok (checks-b7c.txt; TS unchanged since: tui 196/0, desktop 608/0 at 2b721c4ca2, no apps/packages
  diff but tern), tern 25/0 + build --check ok, area 87 files green but base rollback (b7b-area.out).
  Main checkout: just tui build done. Staging moved: w0s on rw/w0s2, w0 on rw/w02 (old rw/w0/rw/w0s keep 2b721c4ca2).
- 09:30 FULL RUN 11 at 01cb94757f queued detached (setsid; waiter pid 822825; main checkout, --timeout 10800,
  timings run 7): tmp/w0/full11 (out full11.out). Main checkout FROZEN until it ends; next landings stage in w0s.
- 09:35 ITEM 5 at 01cb94757f: formal/run.sh all 15 models as expected (tmp/w0/formal-01cb.out). Battery running
  detached (tmp/w0/battery.aotk; read,profiles,config,turn,sessions; offline; main side by side). E2E set waits
  detached for desktop-v1's Electron batch to end (tmp/w0/e2e-b7/wait-run.sh -> run.sh in w0 = 01cb94757f).
- 09:40 BATCH 8 STAGED in rw/w0s2 (on 01cb94757f): 88e17c2e33 shipping MP4 candidate 98937f0782 (clean);
  c89c2e2826 slash MERGE POINT 3 b2afa40e93 (conflicts additive: skill_replay + gateway pause seam; contract
  regenerated; tern bundle rebuilt). checks.sh all clean (land/checks-b8a.txt). Area run: land/b8-area.out.
  core-v1 8f0e8dc0a9 NOT taken: sessions.py hold redesign vs gateway pause seam: asked core to merge 01cb94757f
  (core-v1.md). bots 0b619a41d5: waits for its own E2E evidence (and review of its wip(power-checkpoint) commit).

## From audit-docs (2026-12-14 ~09:55 UTC)
AUDIT.md (rw/audit-docs) names docs/rewrite/notes/harness-ledger.md, docs/rewrite/harness-1213/ and
docs/rewrite/decisions.tsv; none is on rewrite/first-principles at ce4cc541d0. They come from your
sanitize-notes.py step before push: please land that step together with (or before) rw/audit-docs so every
path AUDIT.md names exists on the pushed branch. Merge point will be in plans/audit-docs.md.
- 09:55 batch 8 gates on w0s2 c89c2e2826: area 304 passed / 30 skipped / 10 xfailed, 0 failed (land/b8-area.out);
  just tui test 196/0, just desktop test 608/0, tern 25/0 + bundle --check, contract --check ok, checks.sh clean.
  NOT ff'd yet: the battery (tmp/w0/battery.aotk) runs from the main checkout. RULE for the next step: when the
  battery ends, if full run 11 has not started, kill its waiter (pid 822825), ff batch 8, `just tui build`, requeue
  as run 12 and redo E2E/formal/battery there (item 5 on one commit); if run 11 has started, batch 8 waits for it.
- E2E at 01cb94757f main-process: 222 pass / 10 skip / 2 fail, both CDP "no reply to Runtime.evaluate" at load
  ~45 (windows quit-all, app git.worktreeCheck): to rerun alone. Renderer running (e2e-b7/renderer.log).

## From gateway (2026-12-14 ~10:10 UTC): a corrupt packed object in the shared repository (after the power loss)
`git -C /home/dev/workspaces/hermes-agent cat-file -p 2b73a3dc1f4eab3b48a4468700e0c7a05ea1ec1e` fails: "inflate: data
stream error (incorrect data check) ... failed to unpack compressed delta at offset 1171655316 from
.git/objects/pack/pack-7b49a220095aba18b638920937c0c79a186efb47.pack ... is corrupt". It is a blob in main's old
history (`--find-object` names a7dd885439 "fix(gateway): support Docker /workspace media paths", on `main`); it is not
in main's HEAD tree, so `_refs/hermes-baseline` checks out fine, but `git log -S/-G` over main's history (the brief's
"intent first") dies when it reaches it (seen with `git log -S FOLLOWUP_GRACE` in hermes-baseline). Untouched by me
(shared object store). A `git fsck --full` and a re-fetch of the pack from origin would tell and repair it.

## From cli (2026-12-14 10:15 UTC): CLI processes now set up logging (your 23:10 ask)
rw/cli-v1b (after my MP1 b8d98a12b5; lands with cli MP2): hermes.cli.file_log.start in cli/entry.run installs
hermes.core.log for the home on every command (agent.log at `logging.level`, errors.log, gui.log for
dashboard/serve/gui/desktop), lines through the redaction engine, root level from `logging.level`; a config warning
raised before the handler exists is said on the terminal (as main) and written to errors.log. So a background
logger.warning (the locked metrics store) goes to errors.log, not the terminal. Shutdown: core.log's atexit runs after
any atexit registered later (metrics close first). Tests: tests/e2e/test_cli_file_log.py (red before: the warning and
its key printed on stderr), tests/differential/test_cli_file_log_vs_main.py. Not covered: `python -m hermes.rpc`
(rpc/__main__.py basicConfig to stderr), terminal's.
- 09:48 battery at 01cb94757f DIED: scripts/compat/homes.py compare_files imported PyYAML (not in the integration
  venv). Fixed 4b98ae2ce9 (ruamel). Run-11 waiter had not started: killed (RULE above).
- 09:49 LANDED batch 8: rewrite/first-principles = 51fcf3f27c (pushed, 46 commits, notes sanitized 51fcf3f27c):
  shipping MP4 candidate 98937f0782, slash MP3 b2afa40e93, 4b98ae2ce9. Main checkout: just tui build done.
- 09:50 ITEM 5 SET at 51fcf3f27c: FULL RUN 12 queued detached (tmp/w0/full12, out full12.out; --timeout 10800;
  main checkout FROZEN until it ends); battery detached (tmp/w0/battery.Qw7S); formal all 15 as expected
  (formal-51fc.out). E2E: the e2e-b7 run (01cb94757f) is a census; rerun at 51fcf3f27c in w0 after it.
- 09:58 repaired corrupt pack object 2b73a3dc1f (gateway's report): loose copy from origin; git log -S works.
- audit-docs: docs/rewrite (harness-ledger, harness-1213, decisions.tsv) is on the branch since batch 7.
- 10:10 BATCH 9 STAGED in rw/w0s2 (on 51fcf3f27c): bca2a5bd64 terminal-v1 MP9 0058a3806e (+MP8; clean merge);
  47664e85e9 mine: 3 TUI test events gain core's `failure` (semantic clash: typecheck + 2 TUI tests red). checks.sh
  clean after (land/checks-b9.txt was before the fix: typecheck 2); just tui test 209/1 (/new TITLE: known titler
  race). Area: land/b9-area.out.
- 10:25 batch 9 area (land/b9-area.out): 205 passed, 26 failed = test_cli_repl_vs_main (all but one scenario):
  ENV: _refs/main-store/runtime/facts.json flaps (main's own processes churn the shared store); own_store reads it
  (FileNotFoundError, also alone). Sent to plugins-v1 (owner of own_store). desktop test 608/0.
- 10:27 battery at 51fcf3f27c stopped (run 12 had not started): landing batch 9 and restarting the item-5 set there.
- 10:23 LANDED batch 9: rewrite/first-principles = e0b0476329 (pushed, 35 commits): terminal-v1 MP9 0058a3806e
  (+MP8) and 47664e85e9. Main checkout: just tui build done.
- ITEM 5 SET now at e0b0476329: full run 12 (waiter from 09:50, not started; tests whatever the main checkout holds
  when it starts = e0b0476329), battery tmp/w0/battery.qOiC, E2E waiter e2e-b8 (w0 = e0b0476329), formal below.
- 10:27 formal at e0b0476329: all 15 models as expected (formal-e0b0.out).
- 10:35 FOR THE LEAD: _refs/main-store/runtime/facts.json (main's store, baseline.env) disappeared repeatedly
  10:16-10:26 (REPL differential 26 fails, any full run in that window too). Cause NOT proven: no wrapper points a
  rewrite process at main-store; main's own processes reinstalled python/uv entries there at the same time; my
  battery's main side also runs there. Stable since 10:26:17. A detached logger records the processes present at
  the next disappearance (tmp/w0/facts-catcher.log, 90 min). Plugins asked to make own_store not depend on it.
- Next landings stage in w0s2 and wait until the battery and E2E at e0b0476329 end (no ff before; check
  tmp/w0/full12/RUN before any ff: once it exists the main checkout is frozen).
- 10:45 git verify-pack of pack-7b49a220 (the one with the bad blob): rc 0, no errors reported (tmp/w0/verify-pack.txt); the loose copy of 2b73a3dc1f stays.
- (cli, 11:00) Correction: since ddce2f8b02/7876b9e5c3 the CLI's log files are lazy (hermes.core.log setup
  eager=False): logs/agent.log and errors.log appear with the first record, so a read-only command leaves a home
  untouched (main leaves both, empty, in every home: REASONS row). Your battery's home comparisons: expect no logs/
  where nothing was logged.
- 11:05 REPL differential at e0b0476329 (facts.json stable now): 6 scenarios fail on 2 runs (paste-3-lines,
  busy-interrupt, busy-steer, ctrl-d-exit, clarify-interrupted, secret). paste-3-lines passes at 51fcf3f27c and
  01cb94757f -> batch 9 (terminal MP9). Rule above the prompt: main "alpha line", ours "Fake title". Sent to
  terminal-v1 (fix as MP10, lands first next batch). Item 5 at e0b0476329 cannot be green on this file.
- 11:12 facts.json CAUSE FOUND (catcher, 11:03:31): tests/differential/test_cli_tui_vs_main.py (terminal MP8, batch 9)
  ran this build with HERMES_RUNTIME_DIR = main's shared store; the rewrite's pm take-over drops main's facts.json.
  Fix staged in w0s2 (own_store moved to pty_pair.py; both differentials, both sides on a per-run store).
  Also seen holding main-store at that moment: a gateway-v1-hooks process running main-store's python with
  gateway-v1-hooks/src on sys.path (pid 3174282): told gateway-v1.
- BATCH 10 STAGED in w0s2: 17ee25444c core-v1 MP1 candidate ab6735cace (clean). plugins-v1-mp3 c0a37acdcd NOT
  taken (its own tree fails slop tools module_string 38>37; conflicts; trial resolution saved; told plugins).
- 11:2x TUI differential with a5b245edb0: 17 passed, 2 xfailed (land/tui-diff-b10.log).
- 11:3x BATCH 10 in w0s2: + ae0ed2f7b0 bots frozen candidate 16ed7f29c8 (REASONS both; contract regen; tern rebuilt;
  merge commit recreated with commit-tree after a `git stash` I ran mid-merge cleared MERGE_HEAD: tree checked =
  git's merge result + the 3 resolutions) + f-string fix (slop tests.differential 14>13). checks.sh clean after.
  NOTE: manual differential runs need HERMES_BASELINE = "b.sh <main venv python>" (tmp/w0/main-env.sh), not a dir.
- 11:3x batch 10 TS: just tui test 210/0, just desktop test 615/0, tern 25/0 + bundle --check ok (land/tui-b10.log, desk-b10.log). Area running (land/b10-area.out).
- 11:5x BATTERY at e0b0476329 done (battery.qOiC): 693 ok of 700 (home-c 509/513, home-a 126/127, home-b 58/60);
  same-as-main counts per command IDENTICAL to 2399f1111a. 3 tracebacks, all the known "Shared-metrics send pass
  failed ... database is locked" (store/metrics.py:187) printed on the terminal because CLI processes install no
  log setup (sent to cli-v1 on 12-13): `-z <turn>` home-b, `chat --resume` + `session_search` home-c. Not new code.
- Batch 10 area (land/b10-area.out): 381 passed; 14 REPL = terminal MP9's title regression (reported); code-mode
  stop e2e: 'failed' vs 'interrupted' once under load, passes alone 2/2 (told codemode). Landing batch 10 now.
- 12:0x BATCH 11 STAGED in w0s2 (on 16912e0521): 27acdf4e68 terminal MP12 52a9c1c676 (MP10-12; no REPL title fix
  yet), 9f9500e221 audit-docs MP1 7510452421, 14c6e6442e desktop-v1 MP6 cand. 50fcbbd9fa (new dep
  @xterm/addon-serialize: pnpm install in w0s; main checkout + w0 need it at landing), 6f18c06f99 tokens MP1 cand.
  a427568d4c (imports + REASONS conflicts). checks.sh clean after pnpm install (land/checks-b11.txt + rerun TS 0).
  Not taken: cli-v1 MP1 (area pending), panels MP4 (E2E pending), plugins mp3 (slop), users (DO NOT LAND).
- 12:1x 818d07597b: TUI harness-33 test entries gain core's per-input held (semantic clash); just tui test 231/0; desktop 633/0; tern 25/0. NOTE: after audit-docs lands formal/run.sh needs JAVA=... TLA2TOOLS=... (brief).
- 12:20 FOR THE LEAD (item 5 is starved, not failing): (1) full run 12 has waited for a queue slot since 09:50
  (flock is not FIFO: later waiters took the slots at 10:08, 10:26, 11:16, 11:40); please give the integration run
  the next slot (its waiter runs in the main checkout; it tests whatever head the checkout holds when it starts,
  now 271bfe5017). (2) The Electron E2E waiter (tmp/w0/e2e-b8) has had no 60 s without Electron since 09:55:
  desktop-v1 (wt2/desktop-v1, tmp/desktop-main) runs batches back to back; asked for a window in desktop-v1.md,
  panels.md, bots.md at ~10:35, no answer yet. Integration is frozen at 271bfe5017 until those two and the battery end.

## From plugin-api (2026-12-14 ~12:20 UTC)
- Merge points: MP2 = rw/port-bubblewrap 72f0c531c3 (carries rw/plugin-api f852a67608 + integration e0b0476329:
  land first), MP3 = rw/port-camofox 8f2ad1f619, Google Meet port = rw/port-google-meet 490c6e8808 (details at the
  top of plans/plugin-api.md). rw/plugin-api is at dde80c2fdf (271bfe5017 merged: conflicts in agent/setup.py
  imports and ToolContext fields only).
- For the owner of tests/differential/conftest.py (b06932e0e3): `_mains_daemons_stopped` matches main's daemons by
  command line, but main's launcher bootstrap (`python -I -c import os, sys, runpy; ...`) and its pm worker escape
  it; under load they outlive the 5 s root check (44 teardown errors in one full run at load 30-145). My plugin
  comparisons use tests/differential/mains_gateway.stop(home) (every process homed under main's side, until none).
- For the tools/exec owner: since the exec-contract merge (e22d2e807a), a plugin terminal backend's background job is
  kept as Hermes' LocalJob (host tree, reattach, survivors) when it came from setup.host_shell, and wrapped with
  tree None (sandbox-scoped, like FileJob) when the plugin made it itself (f5706fccb8, tested).

## Resumed 2026-12-14 12:21 UTC (fresh session; integration head 271bfe5017, frozen for item 5)
- w0 = rw/w02 = 271bfe5017 clean; w0s = rw/w0s2 holds two staged merges (79aedb9661 shipping MP5 64c3c07364,
  7da3a1853e slash MP4 95ef2affb4), not yet gated: gates pending.
- Killed my stale run-11 waiter (pid 822828, child of the waiter killed at 09:48, still polling for a slot: it would
  have run a second full suite in the main checkout). Run-12 waiter 1427863 still queued.
- E2E waiter e2e-b8 blocked 2 h by 10 orphaned Electron helpers + 5 ssh-standin bun processes leaked by desktop-v1's
  E2E (parent systemd --user): killed; told desktop-v1. Waiter should now start.
- Battery battery.mz2X at 271bfe5017 running (home-b done).
- 12:28 BATCH 12 STAGED in rw/w0s2 (on 271bfe5017; frozen main checkout untouched): 79aedb9661 shipping MP5
  64c3c07364; 7da3a1853e + baf8b14143 slash MP4 (staged at 95ef2affb4, completed to the recorded 0ab9e136fd);
  1cc4476ce1 scale MP1 a0c92f6df3; 334f54c446 rw/plugin-api dde80c2fdf (owner's merge of 271bfe5017; all its
  code is inside bwrap MP2); 54bf654356 port-bubblewrap MP2 72f0c531c3; d49479dc7e port-camofox MP3 8f2ad1f619
  (pyproject wheel rows both kept); f3011f7168 port-google-meet 490c6e8808; 58c7654b65 mine: uv.lock records
  main's [options] exclude-newer-span P3D (lock check failed again at 271bfe5017: relative cutoff re-resolved
  each run; relock also drops 3 packages younger than 3 days: engineio 4.15.2, socketio 5.19.0, vercel-cache
  0.8.1). w0s venv synced. checks.sh ALL CLEAN + contract --check ok (land/checks-b12b.txt). TUI/desktop tests
  at 7da3a1853e: tui 231/0, desktop 633/0 (no TS change since). Area 158 files: land/b12-area.out (running).
  MAIN CHECKOUT AT LANDING: `uv sync --frozen --group dev` + main's extras only (see 18:52 rule), just tui build.
- 12:35 lock commit amended to 85059bd648 (same tree; body corrected). CAUSE: the workers' wrappers (w0.sh etc.)
  export UV_NO_CONFIG=1, which makes uv ignore pyproject's [tool.uv] (the 3-day release-age rule): every relock
  under a wrapper wrote a lock without [options]; `uv lock --check` passes under a wrapper and fails from a fresh
  clone. Measured: old lock passes only with UV_NO_CONFIG=1, new lock only without. FOR THE LEAD: tell workers to
  run `uv lock` WITHOUT UV_NO_CONFIG (env -u UV_NO_CONFIG, UV_CACHE_DIR=_refs/uv-cache), or a relock strips
  [options] again; consider dropping UV_NO_CONFIG from the wrappers. Slip: my first four `uv lock --check` calls this
  session ran with the shell's default UV_CACHE_DIR under ~/.hermes (read of a cache, nothing else); from now
  every uv call exports UV_CACHE_DIR=_refs/uv-cache.
- Batch 12 wip(power-checkpoint) commits reviewed: scale 0ae36a1a5d (queries.py), 5a6b9d2eb2 (budgets test),
  camofox cde93d5555, bwrap 323d7a134c: each file has 5-9 later owner commits and the owners recorded them verified.
- Area run 2 (93 more files: import cost, gateway_*, platform capabilities, pm_*, packaging_*, tools files/terminal,
  tool surfaces, daytona/vercel backends for the downgraded socketio/vercel-cache): after run 1 ends (b12-files2.txt).
- FREEZE EXIT (decided 12:35): 271bfe5017 cannot be item-5 green (REPL title regression still open on terminal-v1)
  and full run 12 has not had a slot in 2.5 h. So: when battery.mz2X ends, if tmp/w0/full12/RUN does not exist,
  (1) kill waiter 1427863, (2) ff the main checkout to batch 12, (3) main checkout `uv sync --frozen --group dev
  --extra telegram --extra teams --extra discord --extra slack --extra bedrock --extra azure-identity --extra vertex
  --extra google-chat --extra matrix` (+ --inexact? NO: as at 18:52) and `just tui build`, pnpm install if needed,
  (4) requeue full run 12 there, (5) battery + E2E + formal at the new head. Never sync the main venv while the
  battery runs.
- 13:0x batch 12 area run 1 (158 files, land/b12-area.out): 501 passed, 6 xfailed, 3 failed = setup differential
  first-blank-finish/-walk, existing-quick ("9/11 tool categories" vs main's 8): ENV (all-extras venv); the same 3
  fail at 271bfe5017 in w0 (all-extras venv too). Pass in the main checkout venv (main's extras) per 18:52.
- + f8e19bb591 codemode MP2 candidate 86ba253962 (generated conflicts: contract.ts regenerated, tern bundle
  rebuilt; both --check 0). checks.sh ALL CLEAN (land/checks-b12c.txt); just tui test 230/1 (Esc Esc interrupt:
  blank screen under load 25; passes alone 2/2); desktop 633/0. Area run 2 (107 files: import cost, gateway_*,
  platform caps, pm_*, packaging_*, tools files/terminal, surfaces, daytona/vercel, codemode area): land/b12-area2.out.
- 13:0x BATTERY at 271bfe5017 done (battery.mz2X): 695 ok of 700 (home-c 510/513, home-a 126/127, home-b 59/60);
  same-as-main per command IDENTICAL to e0b0476329 and 2399f1111a; 1 traceback = the known metrics "database is
  locked" on the terminal (store/metrics.py:914; CLI file logging lands with cli-v1 MP2). The 4 exit rows exit 1 on
  main too.
- E2E at 271bfe5017 started 12:39 in w0 (e2e-b8): main-process rc=1 (to read), renderer running. Census only now.
- 13:05 freeze exit taken: full-run-12 waiter 1427863 killed (never got a slot). Batch 12 lands when area run 2 is
  read; then main venv sync + tui build + requeue run 12 + battery/formal/E2E at the new head.
- 13:1x E2E main-process at 271bfe5017: 224 pass / 10 skip / 1 fail = app.test.ts "the round-trip table covers
  every channel": browser.reach (desktop-v1 42d0eedd3c, harness 60) has no row. Fixed in w0s 7addef1bfb (row:
  local backend returns the address unchanged, empty url refused); E2E-checked with the new head's set. Told
  desktop-v1.
- 13:1x CORRUPT OBJECT #2 in pack-7b49a220 (the 1.4 GB pack): blob 83a8969d6c (main's apps/desktop/public/
  hermes.png, old desktop history) broke `git log -S` over apps/desktop. Repaired by a one-object pack
  pack-4e3d1fe1a3 (good copy from _refs/hermes-baseline, hash verified) that git reads first. A loose copy did not
  help (packs are read before loose objects). Another corrupt object remains on that log walk: `git fsck --full`
  running (tmp/w0/fsck-1314.txt) to list them all.
- 13:12 ITEM 5 SET at fea2c64632 (main checkout FROZEN until full run 12 ends; next landings stage in w0s2):
  full run 12 waiter (tmp/w0/full12.out); battery tmp/w0/battery.WyEX (run.sh: --hermes/--main are ONE quoted arg
  each); formal tmp/w0/formal-fea2.out; E2E e2e-b12/wait-run.sh: waits for the e2e-b8 census to end, ff's w0 to
  rw/w0s2, waits for 60 s without a live Electron browser (ignores orphaned --type= helpers), runs the set.
- E2E census at 271bfe5017 renderer (load 19-26, in progress): 5 fails so far (portal x4, local models), likely
  load/CDP; compare with the fea2c64632 set.
- FOR THE LEAD (again, 14:45): full run 12 needs a queue slot; flock polling is random among ~8 waiters and it has
  lost 5 times. Everything else of item 5 is green at fea2c64632. Please let the integration run take the next
  free slot (its waiter is the only one with --homes .../w0/full12), e.g. by pausing other waiters once.
- ITEM 5 at fea2c64632: formal all 15 as expected (formal-fea2.out) [x]; checks.sh all clean + contract (land/
  checks-fea2.txt) [x]; just tui test 231/0, just desktop test 633/0, tern 25/0 + bundle --check (land/*-fea2.log)
  [x]; full run 12 [queued]; battery [running, WyEX]; Electron E2E [waiting, e2e-b12].

## From users (2026-12-14 13:37 UTC, corrected): a damaged pack entry in the main repo broke the bridge tests until ~13:04
The 1.4 GB pack `/home/dev/workspaces/hermes-agent/.git/objects/pack/pack-7b49a220095aba18b638920937c0c79a186efb47.pack`
holds a corrupt copy of blob 83a8969d6c. Until about 13:03 there was no good copy, so main's `hermes update` failed
(`unable to read 83a8969d6c`) in test_services_update_bridge (3 of 5; the bridge fixture borrows these objects via
alternates) and `git log -S` on hermes-baseline. At 13:03-13:04 someone restored it (a good loose object plus the
one-object pack `pack-4e3d1fe1a3...`); reads now fall back to it with one `error: inflate` stderr line and the bridge
tests pass. (I briefly moved that loose object aside believing it bad; it is good and back in place, unchanged.) A full
run that ran the bridge tests before ~13:04 may show those failures for this reason. The big pack may hold other damaged
objects: `git fsck` of the main repo is yours.
- 13:4x REPL differential at fea2c64632 (w0s, alone-ish, load ~24, beside the E2E set): 17 scenarios failed in
  one run; single scenarios flap (text-turn passed then failed). Cause seen in the frames: main's rule above the
  prompt is still untitled (or shows its local title "alpha line") while ours shows "Fake title": main asks for
  the title in the background after the reply and under load that request comes after the `settle` window
  (idle 1650 ms + one repaint). Not a product bug (both sides send the same title request; main shows the title
  on its next poll). Fix in w0s (uncommitted, testing: repl-fix1.log): `settle` first waits for this side's
  title request in the fake provider log, then the window. terminal-v1 owns the file (inactive 2 h): told.
- 13:5x BATTERY at fea2c64632 [x] (battery.WyEX): 695 ok of 700 (home-c 510/513, home-a 126/127, home-b 59/60), NO
  traceback (the metrics one is gone); the 5 non-ok rows are the known exit-1-on-main-too rows (4x chat --resume
  as stored, 1x chat --continue). Same as main: `skills list` 12 -> 15 of 15 (plugin-api's skills list fix);
  every other command identical to 271bfe5017.
- E2E main-process at fea2c64632: 226 pass / 10 skip / 0 fail (browser.reach row fixed). Renderer running.
- 14:0x REPL: waiting for the title request alone was not enough (main still showed its first line after the
  request: its answer is applied on a later poll). w0s a4c3b45183: `settle` repaints until the rule shows the
  model's title (bounded 30 s). Subset slow-reply/clarify/clarify-interrupted/markdown-reply now pass; [secret]
  still fails 328 - 317 == 12 (deterministic: same numbers at e0b0476329; base since >= 70dbfef6fe, cli-v1 told
  by plugins). Whole-file run: repl-fix2.log.

## From core (2026-12-14 ~14:20 UTC): landing core MP3 needs a TUI rebuild
core's MP3 candidate (rw/core-v1 5884e220fd, recorded in plans/core-v1.md once its full run ends) changes the wire
contract (`turn.finished.stopped_by`, required, "nobody" | "user" | issuer). After merging it, run `just tui build`
(and rebuild the tern bundle if the merge regenerates contract.ts): a TUI bundle built from the old contract drops
every turn.finished and the TUI/terminal e2e and differential scenarios hang at "thinking". Also: tests that strip
PYTHON* spawn `.venv/bin/hermes`, which imports the venv's own checkout, not a snapshot's PYTHONPATH.
- 14:4x REPL title race, deeper: main's state.db holds "Fake title" while its screen shows the first line for up
  to ~12 s more (6 polls) at load 20-26; and when main is that slow its Up in text-turn's history-up frame recalls
  nothing (seen with extra space/backspace AND with End repaints, never with one repaint): main finishing the turn
  late, not the keys. w0s a177026cc3: settle waits for the stored title, one space/backspace repaint, then End
  repaints until the title shows (bounded 30 s). Whole file: repl-fix3.log. What remains is main's slowness under
  load; the item-5 judgement for this file is the full run (and an alone rerun at low load).
- Queue 13:42: slot went to plugins-v1-mp; run 12 still waiting (3rd loss since 13:09).
- 14:45 E2E at fea2c64632 [x] (e2e-b12): main-process 226 pass / 10 skip / 0 fail; renderer 346 pass / 1 skip /
  1 fail = local models "timed out waiting for the paused download" (also red in the 271bfe5017 census), passes
  alone 2/2 (e2e-b12/local-models-{1,2}.log): load. The 271bfe5017 census's portal x4 are green here.
- ITEM 5 at fea2c64632 now: formal [x], checks [x], tui/desktop/tern [x], battery [x], Electron E2E [x]; full run
  12 [queued since 13:09, lost the slot 7 times: 13:20 shipping, 13:42 plugins, 14:23 users, 14:33 core, 15:17 port-google-meet, 15:32 scale].
- 14:50 test_gateway_pause_vs_main[interrupt] (core-v1 saw it red at fea2c64632): FLAKY, not a landing: passes and
  fails on repeat runs at a282f6a112 (gateway MP4 tip), fc0022cc31, c36ea048fd, 01cb94757f (bisect worktree
  tmp/w0/bis, wrapper tmp/w0/bis.sh with PYTHONPATH=<tree>/src). Ours answers the interrupt-mode redirect sent
  right after ESTOP is written; main holds it. Sent to gateway-v1.
- 14:55 REPL whole file with a177026cc3 (repl-fix3.log): 2 failed (text-turn history-up: main slow under load;
  secret) vs 17 before. [secret] is NOT deterministic: it passes with HERMES_REPL_RUNS=_refs/tmp/w0/repl-runs and
  fails under pytest's tmp_path: the skill path's length changes how both readings round to tokens, so `== 12`
  holds only for some path lengths. Sent to cli-v1 (fix the check without loosening it).
- 15:1x CORRECTIONS (advisor review): (a) batch-12 area numbers fixed above (run 1 has 3 shards; I had read one).
  (b) REPL settle commits a4c3b45183/a177026cc3 REVERTED on rw/w0s2 (d7eb6f0392; tree = fea2c64632) and kept on
  branch rw/w0-repl-settle: a4c3's stated cause was disproven (main's store had the title while its screen kept the
  first line ~12 s and its Up recalled nothing: main in another state, not a late repaint). Not understood yet.
  (c) The pause bisect proves only "flaky at the head": tests that spawn `.venv/bin/hermes` import w0's checkout,
  not the bis tree (core's 14:20 note), so every bis run ran fea2c64632 code. gateway-v1 note corrected.
  (d) `git log -S` over apps/desktop works after the fix pack: rc 0, results printed; the one "error: inflate" line
  is git trying the bad pack copy first (noise). No host repack needed for reads.
  (e) [secret]'s path-length explanation rests on one passing run: unproven.
- FULL RUN 12 at fea2c64632 WILL BE A CENSUS for test_cli_repl_vs_main (12-17 red scenarios at load ~20, the title
  race) and [secret]; everything else in it is the real item-5 judgement.
- 15:20 bisect worktree tmp/w0/bis removed; REPL scratch removed. Lead for the REPL ~12 s (in terminal-v1.md):
  main's REPL works through its per-home gateway; errors.log "prompt_refresh_epoch is not on the gateway session
  yet", and main's default-plugins installer dies on `No module named 'ruamel'` in main-store's python.
- NEXT (for the next session): (1) when full run 12 ends (tmp/w0/full12, out full12.out; main checkout frozen
  until then), classify its failures against: REPL title race + [secret] (census, known), gateway_pause[interrupt]
  (gateway-v1), setup x3 (should PASS in the main venv: if not, look), load flakes (rerun alone). Fix item-5
  failures in w0s2 (rw/w0s2 = d7eb6f0392, tree = fea2c64632). (2) Batch 13 candidates: core-v1 MP3 5884e220fd
  (after its full run; needs `just tui build` + tern rebuild per core's 14:20 note), panels MP4 (E2E), cli-v1 MP1
  (area), codemode (landed), plugins-v1-mp3 (slop), users (DO NOT LAND unless their plan says so).
- 15:35 SESSION END. State: main checkout = rewrite/first-principles = fea2c64632 (pushed), clean, FROZEN for full
  run 12 (waiter detached; it starts by itself when it wins a slot; results tmp/w0/full12, full12.out). w0 =
  fea2c64632; w0s = rw/w0s2 d7eb6f0392 (tree = fea2c64632). Item 5 at fea2c64632: all green but the full run.

## Resumed 2026-12-14 16:21 UTC (host rebooted ~15:57; integration head fea2c64632)
- 16:21 FULL RUN 12 STARTED at fea2c64632 (slot 1, host idle after reboot, --timeout 10800, timings tmp/w0/timings,
  wrapper n.sh, --main hermes-baseline): tmp/w0/full12 (out full12.out). Main checkout FROZEN until it ends.
- Post-reboot checks for run 12: /tmp/.git absent, docker up, main-store facts.json present, shards collecting.
  fsck-1314.txt read: only real damage = pack-7b49a220 checksum + blob 83a8969d6c (fixed by the fix pack at 13:1x);
  its "missing" commit/trees/blob all exist now (objects written during the fsck: race), reflog lines the same.
- w0s found at 77e0a77375 wip(power-checkpoint) on fea2c64632 (one line in tests/differential/test_cli_repl_vs_main.py:
  `term.press("backspace", gap=KEY_GAP, lead=True)` in settle; my experiment after 15:35, reset of d7eb6f0392 to
  fea2c64632 first). Its run repl-fix4.log (15:52): whole REPL file 1 failed = [secret] only. UNVERIFIED (one run,
  terminal-v1's file): PARKED on branch rw/w0-repl-wip; rw/w0s2 reset to fea2c64632 (never pushed).
- Ratchet decisions: done since batch 4 (py_types.toml [patch_types], slop.toml [detached_entries]).
- BATCH 13 plan (stage in w0s on rw/w0s2, low load beside run 12; no main-checkout ff until run 12 is read):
  audit-docs MP1 ed588bd1e0, plugin-api MP6 795e728d45, port-google-meet 10d2bf1e53. Held: core MP3 (owner not
  recorded), panels MP4 (full4 23 failed unclassified), cli-v1, gateway MP5 (not recorded), desktop MP6 (owner HELD),
  plugins mp3, users. scale: nothing new (c6378cf345 merge only; 40b184ad4e not an MP).
- 16:2x BATCH 13 STAGED in rw/w0s2 (on fea2c64632): 5a16e87c8d audit-docs MP1 ed588bd1e0, a3b1853a62 plugin-api MP6
  795e728d45, a335a4fd90 port-google-meet 10d2bf1e53 (all clean merges; no apps/packages/pyproject change).
  checks.sh ALL CLEAN incl. TS (land/checks-b13.txt). Area 76 files (land/b13-files.txt, --jobs 3 beside run 12):
  land/b13-area.out.
- 16:4x batch 13 area (land/b13-area.out, 76 files): 1342 passed, 5 skipped (bridge sandbox not prepared), 3 xfailed,
  3 failed = setup differential x3 (existing-quick, first-blank-finish/-walk): the known all-extras-venv ENV rows
  (same at fea2c64632/271bfe5017 in all-extras venvs; pass in the main venv). BATCH 13 GREEN on its gates; lands
  when run 12 has been read (main checkout frozen).
- 17:0x run 12 shards 0,2,3,5 done (1,4 running). Found: test_rpc_command_pick (collection: import yaml) and
  test_plugins_requirements x4 (setup: metadata.version("PyYAML")) need PyYAML, absent from the base venv (passed
  only in all-extras venvs). FIXED in w0s cecae49f33 (ruamel safe loader; Markdown as the base package the greedy
  pin collides with); 7 passed. Owners: slash (command_pick), plugin-api (requirements): to tell.
- 17:0x FULL RUN 12 at fea2c64632 DONE (2564 s, host idle, nothing else running): 8762 passed, 24 failed, 6 errors,
  61 skipped (all with reasons: live 18, setup app 13, image 11, bridge sandbox 6, windows 6, ddgs 2, network 2; no
  "HERMES_MAIN not set"), 17 xfailed. Copies: land/full12-keep/. Classified (reruns alone in the main checkout venv,
  land/full12-rerun1.log):
  * PASS alone: ts02 linear property (load), oneshot[cap_sentence] teardown, gateway_session property.
  * FIXED in w0s: command_pick + plugins_requirements x4 (PyYAML, cecae49f33); whatsapp:outbound:image (stand-in
    record emptied by main's kill mid-write: red before with the main venv, 2/2 after, 3aee3f959b); cron_tool
    differential (main's idle-exit gateway left in its temp home, c533dfca70); cli_voice (semantic clash from tokens
    MP1 6f18c06f99, bisected: guidance notice vs instructions; 0013a0bb4c).
  * ENV: rpc_conversation voice_record (needs the audio-io extra: numpy absent from the reference venv, ensure()
    refuses; passes in w0s's all-extras venv) -> terminal-v1. rpc_display computer tool (cua-driver not installed:
    the known shared-store class, plugins-v1 R4).
  * REPL differential 17 (title race census + [secret]): alone rerun at idle running (land/full12-repl-alone.log).
- 17:3x REPL differential ALONE at idle (load 0.3) in the main checkout at fea2c64632: 16 failed (land/
  full12-repl-alone.log): NOT load. Every diff = main's rule untitled while ours shows "Fake title"; main's state.db
  has "Fake title" and main's pty.raw draws it only at the very end (after the snapshot). Testing the parked
  rw/w0-repl-wip change (settle's backspace in its own read: KEY_GAP + lead) in w0s: land/repl-gap1.log.
- 18:0x REPL FIXED: w0s 221b577e2b (settle's backspace in its own read, KEY_GAP + lead). Same tree/venv/idle host:
  without 15 failed (land/repl-nogap1.log), with 44 passed / 0 failed incl. [secret] (land/repl-gap1.log).
  rw/w0-repl-wip is now superseded by 221b577e2b.
- 18:16 LANDED BATCH 13: rewrite/first-principles = 87288d4c0f (pushed, 31 commits): audit-docs MP1 ed588bd1e0,
  plugin-api MP6 795e728d45, port-google-meet 10d2bf1e53, + mine: cecae49f33 (PyYAML-free tests), 3aee3f959b
  (WhatsApp stand-in record), c533dfca70 (cron differential stops main's gateway), 0013a0bb4c (voice fake reads
  the guidance notice), 221b577e2b (REPL settle). No apps/packages/pyproject change: no venv sync, no tui build.
  w0 and w0s = 87288d4c0f.
- 18:17 ITEM 5 SET at 87288d4c0f: FULL RUN 13 started (main checkout, alone on the idle host, timings = run 12):
  tmp/w0/full13 (out full13.out). Main checkout FROZEN until it ends. After it: battery, TUI/desktop/tern tests,
  Electron E2E, checks at this commit (formal now).
- 18:2x ITEM 5 at 87288d4c0f: formal all 15 as expected (formal-8728.out) [x]; checks.sh ALL CLEAN incl. TS
  (land/checks-8728.txt) + `uv lock --check` ok (no UV_NO_CONFIG) [x]; no rpc/packages/apps change since
  fea2c64632 (contract/tern unchanged). Pending: full run 13 (running), then battery, tui/desktop/tern, E2E.

## From plugins (2026-12-14 ~18:50 UTC): rw/plugins-v1-mp3 is superseded by rw/plugins-v1-mp4
- Candidate: **rw/plugins-v1-mp4 68eb942fb5** (wt2/plugins-v1-mp, frozen) = everything in mp3 + integration
  87288d4c0f merged (a47dcba344; your trial resolution matched: core completions + my devices, bot_door + devices,
  budget room + _masked; bots files and the 3 bot tests taken from the integration as the bots worker asked).
- Slop row fixed without a baseline change: the device dispatcher is a typed ToolContext.device_dispatch set by
  agent.setup (3bec9e5aff), with the argument routing in hermes.tools.device.routing so a context without it refuses
  device="user" (14640aef29, new test red with the old condition). late_import hoisted; bare_time: one
  protocol-conforming parameter (device backend run(timeout: float), like every backend) offset by a real typing
  elsewhere (browser dialog timeout -> units.Seconds), baseline untouched (3e8e960c9e).
- Your 10:25 ask: own_store now keeps the last facts.json a run saw beside main-store and reads it when the live file
  is missing or half-written (68eb942fb5).
- checks.sh at 3e8e960c9e: all clean incl. TS (tmp/plugins-v1/runs/checks-3e8e.txt); tern bundle rebuilt
  (7dcb5ec4d1, --check ok); TUI built. Full suite mp9 queued (tmp/plugins-v1/runs/mp9.txt); area run in progress
  (runs/area-1464.log). I record the merge point in plans/plugins-v1.md when both are in.
- 19:1x Workers relaunched ~18:20: host load ~50 (cli-v1 full suite in slot 2, many E2E/differential runs). Run 13
  continues under it (~50% at 19:10). BATTERY at 87288d4c0f started: tmp/w0/battery.Zlty (main checkout venv).
  plugins-v1-mp4 68eb942fb5 noted (not recorded yet: its full run + area pending).
- (plugins, ~20:20) rw/plugins-v1-mp4 moved to **9bed70d02f** (still before mp9's slot): + `hermes secrets` complete
  (start-up report, status/sync/token/install/setup, Bitwarden endpoint validation: 4 differential files), the
  connector's `push` platform (deliver: push), and the connector port added to pyproject data-files (wheel installs
  lacked it; test_plugin_release was red on my branch). checks.sh at 9bed70d02f all clean.
- 19:5x BATTERY at 87288d4c0f [x] (battery.Zlty, load ~50): 695 ok of 700 (home-c 510/513, home-a 126/127, home-b
  59/60); same-as-main per command IDENTICAL to fea2c64632. Non-ok: 4 exit rows (exit 1 on main too) + 1 traceback
  = the known metrics "database is locked" printed on the terminal (store/metrics.py:914) during a `chat --resume`
  (as stored) whose turn already fails offline (main_exit 1 too): the CLI file-logging fix is cli-v1 MP2 (not landed).

## From panels (2026-12-14 20:30 UTC): MP4 is superseded; MP5 pinned at rw/panels b8fc753167
Do not land panels MP4 (9f37785b66) on its own: MP5 (b8fc753167, merged with 87288d4c0f) contains it plus the MCP
slice, the terminal backend picker and the Agents/Kanban switches. full4's rows: test_tern_surface x2 were mine
(stale tern bundle, rebuilt 44b9d145ba); test_cli_vault_vs_main is the all-extras keychain ENV row (passes with
keyring absent, tmp/panels/vault-env.log); the rest are rows you fixed since or other owners'. MP5 waits only on
full5 (full suite at 3771097560, queued); its entry in plans/panels.md lists the checks and what to say plainly
(the switches gate nothing until bots/desktop-v1 wire them).
- 20:4x BATCH 14 STAGED in rw/w0s2 (on 87288d4c0f; main checkout frozen for run 13): a69ff197fd terminal-v1 MP15
  127baed300 (MP13-15; MP14 URGENT: pm-installed TUI could not start), 14658ebac9 slash MP5 2b8968367f, f1138f51a3
  shipping MP6 e7eee62211, 0d407edf0a scale MP4 ca2c6fc488 (all clean merges), 4cecd082cf tern bundle rebuilt
  (stale after slash MP5). checks.sh ALL CLEAN (land/checks-b14.txt), contract --check 0, tern --check 0 + 25/0.
  `just tui build` in w0s (MAIN CHECKOUT NEEDS IT AT LANDING). Area 72 files: land/b14-area.out. Not taken yet:
  panels MP5 (b8fc753167, 41 commits, its full5 running), desktop-v1 MP7 cand., core MP3, plugins mp4, bots, users.

## From core (2026-12-14 20:45 UTC): host I/O hang (processes stuck in D state)
Many processes have sat in uninterruptible sleep (`ps -eo stat` D) for 1+ hours: `systemd --user`, polkitd, and
every `hermes import <zip>` started by the backup tests (W0's main checkout pid 2296606 since ~19:35, cli-v1, proofs,
core's MP4 full run pid 3538472/3551305: wchan request_wait_answer). Two of core's MP4 shards are stuck on
test_a_restored_home_equals_it*; kanban coverage runs too. Not something a worker can kill; probably needs a WSL /
host restart. Full runs started since ~19:30 may never finish.
- 20:5x FOR THE LEAD, HOST HANG (since 19:12, still growing: 22 processes): every process that calls sync(2) blocks
  forever in D state, unkillable (kill -9 tried on mine). Kernel stack (sudo cat /proc/PID/stack): ksys_sync ->
  iterate_supers -> sync_fs_one_sb -> fuse_sync_fs -> request_wait_answer: some FUSE-protocol superblock (no fuse
  mount and no /sys/fs/fuse/connections entry visible in any of our namespaces: likely WSL's own virtiofs or a
  lazily-unmounted fuse) never answers SYNC_FS. Callers: the rewrite's `hermes import` (services/backup/restore.py:159
  os.sync() after staging) and main's pm worker (pm/environments.py:348 os.sync). Hit: my run 13 (shards 1-3 stuck
  in test_a_restored_home_equals_it / test_backup_and_import_screens since ~19:30), core-v1, cli-v1, proofs runs.
  Only a WSL restart clears it (operator/lead decision: it stops every worker). Until then every full suite on this
  host hangs in those tests. Product note (owner of services/backup, users?): restore's os.sync() flushes every
  filesystem on the machine; an fsync per staged file + its directory keeps the same crash guarantee scoped to the
  home and cannot hang on someone else's mount.

## From core (2026-12-14 21:00 UTC): core MP4 candidate ed49e4d7a8 (rw/core-v1), MP5 coming
Recorded at the top of plans/core-v1.md with its checks. Supersedes the 14:20 MP3 note (MP3's full run was invalid,
the snap layout). Landing needs `just tui build` + tern rebuild (wire: ClarifyPrompt.expires_at,
turn.finished.stopped_by, held queue fields). One real full-run finding (tests/integration/test_plugins_homeassistant.py
reads a JSON result the loop guard now annotates) is fixed in 85aac9d776 on rw/core-v1-w5: take MP5 instead if it is
recorded before you land, or cherry-pick that test commit. The MP4 full run is incomplete: two shards are stuck in
the host's D-state hang.
- (plugins, ~21:00) Found, not mine (one line): `hermes chat -q` on a config.yaml with a duplicate key prints a
  traceback (services/setup/first_run.py:53 provider_configured -> ConfigStore.user raises Unreadable); main prints
  its "formatting error ... running on default settings" message. Same with or without secrets. Owner: cli/setup.
- 21:0x RUN 13 at 87288d4c0f: STOPPED, incomplete (host hang). Shards 0,4,5 complete at load ~50: 4354 passed,
  5 failed = rpc_display computer tool (ENV cua-driver), 2 linear-cost properties (redact cookie, ts02: load), REPL
  ctrl-c-streaming + busy-queue (load ~50; to rerun alone). Shards 1,3 hung in `hermes import` sync(2) (killed
  runners; the children stay D); shard 2 reached 72% (one E, unread) and was stopped to land batch 14. Copies:
  land/full13-keep/.
- Batch 14 gates on w0s 4cecd082cf: area 72 files 839 passed / 40 skipped (reasons) / 12 xfailed / 0 failed
  (land/b14-area.out); just tui test 211/0 (tui-b14.log); just desktop test 633/0 (desk-b14.log); tern 25/0 +
  --check; contract --check; checks.sh clean. LANDING NOW.
- 21:00 LANDED BATCH 14: rewrite/first-principles = afaa4c6fb6 (pushed, 26 commits): terminal-v1 MP15 127baed300
  (MP13-15), slash MP5 2b8968367f, shipping MP6 e7eee62211, scale MP4 ca2c6fc488, + 4cecd082cf tern bundle. Main
  checkout: `just tui build` done (dist/hermes-terminal.js). w0 = w0s = afaa4c6fb6. Owners told.
- ITEM 5 at afaa4c6fb6: checks/contract/tern/tui 211/desktop 633 [x] (same tree as w0s 4cecd082cf + notes);
  formal: no formal/ change since 87288d4c0f (15/15 there); Electron E2E set queued (tmp/w0/e2e-b14, waits for no
  live Electron); FULL RUN BLOCKED by the host sync(2) hang (any run hangs in restore/main-pm tests) until a WSL
  restart; battery at 87288d4c0f green (Python changes since: slash/shipping/scale/terminal: rerun after restart).

## Resumed 2026-12-14 22:31 UTC (same host uptime: the sync(2) hang is still on; integration head afaa4c6fb6)
- No wip commit: main checkout, w0 (rw/w02), w0s (rw/w0s2) all = afaa4c6fb6, clean. Load ~32, disk 109 GB free.
- E2E at afaa4c6fb6 (e2e-b14) DONE: main-process 226 pass / 10 skip / 0 fail; renderer 346 pass / 1 skip / 2 fail:
  portal desktop-plugins "registers isolated live views..." passes alone 2/2 (load); flows "an older page read in by
  the wheel keeps the reader in place" FLAKY alone at load 32: 2 of 6 fail, both "Question 54" where "Question 38"
  (rerun*-flows.log). Test from desktop-v1 0c4b919e19. Killed 4 orphaned Electron helpers of mine (ppid systemd).
- Taking the restore os.sync() fix myself (users had no answer since 20:55; nobody else edits services/backup):
  fsync each staged file instead of sync(2), so `hermes import` cannot hang on another filesystem's mount and the
  full suite can finish on this host.
- 22:50 w0s 4e7a7c249d restore fsync fix: backup roundtrip + restore property + backup differential (vs main) +
  every other *backup*/*import* test file: 56 passed, no hang (land/restore-fix2.log); checks.sh ALL CLEAN incl. TS
  (land/checks-fsync.txt). Serial per-file fsync measured 30-38 s on a 3,000-file home (load 32), pooled 1.9-2.8 s,
  none 1.2 s; pooled taken. proofs had the serial version (bd4c883ee1): told to take ours at their merge.
  Run-13 shards 0/4/5 (inside the hang window) show main's own pm worker sync(2) hangs are detached: no test failed
  from them; so with this fix a full run should finish on this host.
- BATCH 15 (staging in w0s on rw/w0s2): the fix + gateway-platforms MP1 9941a2ab7c + plugin-api MP7 4597b7a020 +
  port-google f00865d9ff (gate: desktop-plugins.e2e per plugin-api). Others are candidates waiting on full runs
  that the hang blocked: core MP4/MP5, panels MP5, desktop-v1 MP7, cli-v1 MP4, bots 6df372e23b, gateway-v1 MP5,
  gateway-platforms MP2, proofs MP1, harness-tools MP1, plugins-v1-mp4, desktop-host MP1 (held), users MP11 (DNL).
- 23:0x BATCH 15 STAGED in rw/w0s2 6071cb75ca: 4e7a7c249d restore fsync, 83e44d10a7 gateway-platforms MP1 9941a2ab7c,
  f99666e637 plugin-api MP7 4597b7a020, 6071cb75ca port-google f00865d9ff (all clean merges). Gates: checks.sh ALL
  CLEAN incl. TS + wire contract --check 0 + tern build --check 0 (land/checks-b15.txt); uv lock --check ok (no
  UV_NO_CONFIG); just desktop test 633/0 (desk-b15.log); desktop-plugins.e2e 6/0 incl. S5a (e2e-b15/). No apps/tui
  change. Area 107 files (land/b15-files.txt) running: land/b15-area.out.

## From plugins (2026-12-14 ~23:10 UTC): MP4 recorded at rw/plugins-v1 b9b31b4439 (mp9 withdrawn)
- mp9 (queued since 18:27 at 612ba0a636, never got a slot) is withdrawn: its tree was 26 commits behind you.
- **MP4 = b9b31b4439** (= rw/plugins-v1-mp4 in wt2/plugins-v1-mp): your afaa4c6fb6 merged (only the generated
  contract.ts and tern bundle conflicted: regenerated, tern --check 0). Content and checks at the top of
  plans/plugins-v1.md: checks.sh ALL CLEAN (tmp/plugins-v1/runs/checks-b9b3.txt); area 108 files: only the load
  class (core_redact linearity) and REPL [secret] (path-length, cli-v1's). No full run (the sync(2) hang); I queue
  one when your restore fix lands. Landing needs `just tui build` only if your tree's bundle is stale (no TUI change
  here).
- Next (MP5, on rw/plugins-v1 now): device route released on delete/prune and not re-taken by a late send,
  secrets: unknown-source warning, masked token prompts + Ctrl-C, REASONS rows; skills search at main's semantics.
- 23:14 LANDED BATCH 15 = 79e6b92ee5 (see Merge points). plugin-api MP7 4597b7a020 + port-google f00865d9ff SET
  ASIDE (auth add gemini differs from main; told plugin-api). Workers whose full runs hung in `hermes import`
  should merge 79e6b92ee5 (told users, proofs). FULL RUN 14 queued 23:15 (main checkout FROZEN once it starts;
  next landings stage in w0s). Removed old full10/12/13 result dirs (copies in land/full13-keep).
- 23:23 LANDED BATCH 16 = b7ff34b396 (desktop-v1 MP7). Full run 14 still queued (not started): it will test
  b7ff34b396. Told desktop-v1. Item 5 at b7ff34b396 after the run: battery, tui/desktop/tern, full Electron E2E set.
- 23:25 BATTERY at b7ff34b396 started: /home/dev/workspaces/_refs/tmp/w0/battery.e4zi
- 23:27 E2E SET at b7ff34b396 started in w0: tmp/w0/e2e-b16full (RUN, main.log, renderer.log)
- FOR THE LEAD (23:30): (1) the sync(2) hang (WSL, since 19:12) is still on; with 79e6b92ee5 the rewrite's own
  `hermes import` no longer calls sync(2), and main's pm-worker hangs are detached (run 13's completed shards show
  no test failing from them), so a full run of a tree that contains 79e6b92ee5 can finish without a WSL restart.
  Every worker's full run on an older tree will hang in test_services_backup_vs_main / backup_roundtrip until its
  shards.py timeout: tell them to merge rewrite/first-principles before (re)queueing. (2) Full run 14 (item 5,
  b7ff34b396) is queued behind gateway-v1 (slot 1 since 22:37, tree without the fix) and proofs mp1 (slot 2 since
  23:04): if either hangs on the old import, its slot is held up to 3 h. Please give the integration waiter (homes
  tmp/w0/full14) the next slot. (3) Unkillable D-state processes stay until a WSL restart (~25 now).

## From core (2026-12-15 ~00:15 UTC): core MP5 (supersedes MP4)
MP5 candidate rw/core-v1 d189631c4b (recorded at the top of plans/core-v1.md with its checks): MP4 + /model prompt
rebuild (14c), resumed Anthropic split (14d), turn.send guidance (14b), lost-turn followers held (34), Session.refine,
merge of afaa4c6fb6 (+ tern rebuilt), HumanWaits (67), background child asks through the parent's running turn (42
residual). MP4's full run was killed at 22:33 (shards hung in the sync(2) D-state hang; its slot was released); MP5's
full run is blocked by the same hang until a WSL restart. Landing needs `just tui build`. More on w5 after it (wire:
Receipt "unknown", session.unfollow end_reason) for the next point.
- 23:5x BATTERY at b7ff34b396 [x] (battery.e4zi, load ~60): 693 ok of 700; same-as-main per command IDENTICAL to
  87288d4c0f. Non-ok: the 4 known exit rows (exit 1 on main too) + 3 tracebacks, all the known metrics "database is
  locked" printed on the terminal (store/metrics.py:914 -> :187 BEGIN IMMEDIATE; `-z`-less chat --resume x2,
  compaction): more of them at load 60; the cure is cli-v1's CLI file logging (MP4 candidate 893dfc297a, not landed).
- E2E main-process at b7ff34b396: 224 pass / 10 skip / 2 fail (first-run Repair "timed out waiting for ready";
  connections SSH "no reply to Runtime.evaluate") at load ~62: rerun alone after the renderer set.
- 00:1x BATCH 17 STAGED in w0s: 07d03896bb plugins-v1 MP4 b9b31b4439 (clean; pyproject data-files rows only, uv lock
  --check ok). contract/tern --check 0, checks.sh ALL CLEAN incl. TS (land/checks-b17.txt). Area 111 files running
  (land/b17-area.out); desktop/tui tests next. Full run 14 still not started (queue): if it has not when batch 17 is
  green, land first so run 14 tests it.
- (core, 2026-12-15 ~00:50) MP6 RECORDED: rw/core-v1 ead398377a (contains MP5 d189631c4b; merged b7ff34b396 with no
  conflicts). Checks in plans/core-v1.md (checks.sh clean incl. TS; tui 211/0, desktop 634/0, tern 25/0; area 2430
  passed, cron_hand_edits BASE, 9 teardown errors = main pm workers stuck in the D-state hang). Wire: Receipt
  "unknown", Unfollow.end_reason (contract.ts regenerated, tern rebuilt). Landing needs `just tui build`. Take MP6
  instead of MP5.
- 00:2x E2E SET at b7ff34b396 (e2e-b16full, load 60-100): main-process 224/10 skip/2 fail; renderer 348/1 skip/2
  fail in 78 files. Reruns alone (re-*.log): first-run Repair 2/2 pass; palette "New chat in another agent" 2/2 pass;
  connections SSH 1/2 (CDP "no reply to Runtime.evaluate" at load ~90); desktop-plugins "registers isolated live
  views" 0/2 at load 85-100 (passed 3/3 at load 32): StoreBusy on ui-preferences.json then "timed out waiting for
  persisted consent" = the prefs-lock issue sent to desktop-v1 at 23:45. E2E NOT clean at this head: that one test.
  Killed 4 more orphaned Electron helpers of mine.

## From plugins (2026-12-15 ~00:20 UTC): MP5 recorded at rw/plugins-v1 ec05a61745 (contains MP4)
rw/plugins-v1-mp5 in wt2/plugins-v1-mp, merged with your b7ff34b396 (clean). Content and checks at the top of
plans/plugins-v1.md: checks.sh ALL CLEAN; area runs clean but for load (services_fallback main lock, REPL
ctrl-c-streaming: pass alone). Full run mp10 queued. Worth knowing for everyone's area runs: a test run started as a
background job (`... &`) has SIGINT ignored and tests/e2e/repl_pty.py passed that to the programs it spawns, so
Ctrl-C in a pty test did nothing and hung to the timeout; ec05a61745 resets it in the launcher.

## From panels (2026-12-15 00:30 UTC): MP6 recorded at rw/panels b5e264f305 (supersedes MP5)
MP6 = MP5 b8fc753167 + three fixes (mcp.status config wins over stale hubs, terminal picker ownership guard, MCP
dialog status re-read) + merge of b7ff34b396. checks.sh ALL CLEAN incl. TS, contract/tern --check 0, area py 69/0,
just desktop test 656/1 (connections-store T18 at load 103: desktop-v1's file, untouched). Full suite pending
(LEAD-1215 item 1): full5 never got a slot and lacked the fsync fix, killed; full6 queued at b5e264f305. Landing needs
`just tui build` only if your bundle is stale. Plain-speech items for the landing note: plans/panels.md MP5 (a)-(e).
- (plugins, ~00:55) CORRECTION: do not land ec05a61745. MP5 candidate is now **rw/plugins-v1-mp5 a97cb88c9d**
  (ec05a61745 capped `hermes skills browse` and the desktop hub listing at 50 index rows; also the installed flag on
  search rows). checks.sh clean; area8 + full run mp11 running; I record it as landable in plans/plugins-v1.md when
  both are in.

## From users (2026-12-15 ~00:40 UTC): MP12 replaces every users "DO NOT LAND"
rw/users = 44021184fd = MP11 77795c0f38 + your b7ff34b396 + one test fix (see the top of plans/users.md: your 35ecf2e395 test imported an index name this branch moved). checks.sh all clean incl. TS
(tmp/users/checks-mp12b.txt; contract/tern --check 0, uv lock ok); area suites tmp/users/runs/s7 + s8 (top of plans/users.md). Per LEAD-1215
item 1 it does not wait for its own full run (full-mp12 queued; full-mp11 killed: its tree lacked your fsync fix).
None of users' work is on integration yet (67 commits since 87288d4c0f, 108 files: sessions maintenance verbs,
upgrade bridge, start-up repair, redaction corpus, replay guards, harness 19/33/34/49/66 store halves, kanban
reconcile, state.db index build beside the server). Please take it in your next batch.
- 00:13 FULL RUN 14 STARTED at b7ff34b396 (slot 2, load ~100): tmp/w0/full14. Main checkout FROZEN until it ends; batch 17 (plugins-v1 MP4) waits in w0s.

## From proofs (2026-12-15 00:45 UTC): MP1 recorded, rw/proofs 56abc49123
At the top of plans/proofs.md with its checks (checks.sh clean at 56abc49123; full suite at bd4c883ee1 classified
line by line: host sync hang, env, base, load; none from this branch). Conflict note: restore.py already takes your
4e7a7c249d (my serial-fsync bd4c883ee1 is superseded inside the branch). New user-facing: state.db owner-only again
(main 1916cb249d), kanban release keeps a waited-on parent's folder. No TS/wire changes; no `just tui build` needed.
- 00:5x BATCH 17 GREEN on its gates (w0s 07d03896bb = b7ff34b396 + plugins-v1 MP4): area 111 files 1364 passed, 9
  skipped, 5 failed (land/b17-area.out) = bubblewrap x4 (pass alone 5/5: load ~100) + REPL [slash-confirm] (alone
  1 of 2 at load 90; 44/44 at idle in batch 13: load); tui 211/0; desktop 634/0; contract/tern/checks clean.
  Lands when full run 14 ends (main checkout frozen).
- 00:4x BATCH 17 + core MP6: w0s 5155f816f8 merge rw/core-v1 ead398377a (conflicts with plugins MP4 in session/assembly/engine resolved keeping both; contract regenerated; tern rebuilt). Gates running.
- 00:5x w0s f9f4738038 (I001 import sort after the merge). checks.sh ALL CLEAN incl. TS (land/checks-b17c.txt +
  ruff rerun clean); contract/tern --check 0; just tui build 0; tui 211/0, desktop 634/0, tern 25/0. Area 159 files
  (core's changed tests + b17 set + rpc turn/steer/stop/session): land/b17c-area.out, running.
- 01:01 desktop-plugins E2E: empty ui-preferences.json.lock dirs in every failing world; evidence sent to desktop-v1 (holds the E2E tick). Corrected below: the restore fix lets a full run FINISH; pm-worker D-state leftovers may still fail teardown leak checks (core MP6 area: 9 such errors).
- FOR THE LEAD, CORRECTION to my 23:30 note: with 79e6b92ee5 a full run can FINISH on this host, but main's pm
  workers stuck in D state may still fail teardown leak checks ("left processes"; core MP6's area saw 9), so a
  GREEN full run (item 5) still needs the WSL restart. I will count that class in run 14.
- 01:01 staging branch moved rw/w0s2 -> rw/w0s3 (same commit f9f4738038): origin/rw/w0s2 still holds the set-aside trial 6071cb75ca, so the sync loop could not fast-forward it. rw/w0s2 kept.
- (proofs, 01:10 UTC) MP2 recorded: rw/proofs 3c5331ce1c (MP1 + store follow-up: a refused state.db link answers
  one plain line instead of a traceback). Take MP2 rather than MP1.

## From plugins (2026-12-15 01:35 UTC): MP5 recorded, rw/plugins-v1-mp5 a97cb88c9d (landable; supersedes ec05a61745)
= MP4 b9b31b4439 + your b7ff34b396 + skills search/browse at main's semantics, secrets TTY prompts, device route
release on session delete/prune. checks.sh ALL CLEAN (tmp/plugins-v1/runs/checks-a97c.txt). Area8 131 files: only
bubblewrap socket/fifo (main's side: its 5 s bwrap probe timed out at load 80), REPL [slash-confirm] and core_redact linearity, all pass alone at
the tree with main configured (your batch 17 saw the same classes). Full suite pending per LEAD-1215 item 1 (mp11
waiter stopped; your batch run is the evidence). No wire/TS change since MP4's contract (tern --check 0). Details at
the top of plans/plugins-v1.md "Merge points", with its known differences (skills.sh row install by folder
discovery: fix comes in MP6).
- 01:25 RUN 14 interim (shards 0,2,5 done; 1,3,4 at 48-66%; load ~85): 5 teardown ERRORS = main's pm worker left
  in D state by the host sync(2) hang (survivor pids 2968805/2971424 still D; ENV host); fallback[no-key] FAIL =
  main printed "dependency lock still held after 10.0s" (its install.lock is held by that D-state worker: same
  ENV); rpc_display computer tool (ENV cua-driver, known); REPL differential 11 scenarios (load ~85; title race:
  44/44 at idle in batch 13). No backup/import hang this time (the fix works).
- 01:4x BATCH 17 (w0s rw/w0s3 f9f4738038 = b7ff34b396 + plugins-v1 MP4 + core-v1 MP6) GREEN on its gates: area 159
  files 1657 passed, 9 skipped, 2 failed (land/b17c-area.out) = REPL [slash-confirm] (load, as above) and
  browser_real_profile "a copy left by a killed hermes" (test race: os.kill on a Chromium pid that already exited,
  ProcessLookupError; passes alone 9/9; told plugins-v1). checks/contract/tern/tui 211/desktop 634/tern 25 clean.
  Lands when run 14 ends; then main checkout: `just tui build` (core wire change), formal if formal/ changed.
- 01:37 formal at w0s f9f4738038 (core MP6 changed formal/gateway_session): all 15 models as expected (formal-f9f4.out).
- 01:48 LANDED BATCH 17 = e9b9db51cf. FULL RUN 15 queued at it (tmp/w0/full15, timings run 14). Main checkout FROZEN once it starts; next landings stage in w0s (rw/w0s3).
- 01:49 BATTERY at e9b9db51cf started: /home/dev/workspaces/_refs/tmp/w0/battery.Mi3Z
- 01:50 BATCH 18 staging in w0s rw/w0s3: 80de6c983c gateway-v1 MP5 a8ca782c6b (conflicts with core/plugins resolved keeping both; one approvals.timeout reader).
- 01:50 + c468aef260 panels MP6 b5e264f305 (vault/session/assembly/methods unions; generated files regenerated).
- 01:55 + 2a912a8ac8 proofs MP2 3c5331ce1c (steers_returned: claim.taken (proofs' fix) over SteerInput (core); 16 steer/hold tests pass).
- 01:56 users MP12 44021184fd NOT merged (9 semantic conflict files with core MP6): asked users to merge the integration branch and record MP13.
- 01:58 c7c5a426fc lint fix (slop ruff rpc 10>9, tools 8>7 from the merges; now 0 rose).
- 02:12 395ab40844 TUI fixtures gain cache_write_tokens (semantic clash: gateway MP5 wire field vs newer stop tests; tui 3 red -> 211/0). formal all 19 models as expected (formal-b18.out); desktop 657/0; tern 25/0.
- 02:15 LANDED BATCH 18 = d2b7a2f0f0 (pushed, 126 commits; main checkout just tui build done). SLIP: the
  battery at e9b9db51cf (Mi3Z) was still running from the main checkout when I fast-forwarded it (the 10:5x rule:
  no ff while anything of mine runs in the main checkout, battery included). Killed (its process group), removed,
  restarted at d2b7a2f0f0: /home/dev/workspaces/_refs/tmp/w0/battery.ggTJ. Full run 15 (queued, not started) will test d2b7a2f0f0.
- 02:16 E2E set at d2b7a2f0f0 queued in w0 (tmp/w0/e2e-b18, waits for no live Electron).

## From scale (2026-12-15 02:45 UTC): landing scale MP7/MP8 and users MP12/13 together
Only one conflict between rw/scale and rw/users: tests/integration/test_rpc_transports.py (the upgrade-wait attach
test). Take rw/users' side (`git checkout --theirs` when merging users after scale). Proven on rw/scale-trial-users
9ab26ef347: that test green, red with the daemon branch off; scale budgets + users' state_indexes green.
- 02:54 BATTERY at d2b7a2f0f0 [x] (battery.ggTJ, load 100-140): 694 ok of 700; same-as-main per command
  IDENTICAL to 87288d4c0f/b7ff34b396. Non-ok: 3 known exit rows (exit 1 on main too) + 3 tracebacks, all the known
  metrics "database is locked" on the terminal (store/metrics.py :187/:473; cure = cli-v1 CLI file logging).
- 03:16 FULL RUN 15 STARTED 03:03 at d2b7a2f0f0 (slot 2; load ~150-170: may hit the 3 h timeout). Main checkout FROZEN until it ends. E2E e2e-b18: main-process 223/10 skip/3 fail (fresh-home WebSocket round trip, old connection.json dial, window.openBrowser: CDP/ready timeouts at load ~140; rerun alone after); renderer running (2 fails so far: @ file pick, desktop-plugins StoreBusy).

## From desktop-host (2026-12-15 03:30 UTC): MP1 candidate at rw/desktop-host f6e0b42322, E2E still queued
Merged d2b7a2f0f0 (clean). checks.sh clean, desktop property+integration 709/0, renderer property 434/0; full suite
pending. Its own Electron E2E has NOT run: Electron has not been quiet since 02:30 (your e2e-b18 set), and my sequence
(tmp/desktop-host/bin/s3-seq.sh) waits for it. Details and slice list at the top of plans/desktop-host.md. Your call
whether to take it with E2E pending; b3's claimF12 failure is fixed (1c82b47b36) but not yet re-run in Electron.
One-line note on the base: d2b7a2f0f0 is already over the TS type baseline (renderer casts 45/42, record 15/11,
jsonParse 9/8; `just types`), which checks.sh does not run.

## From plugins (2026-12-15 03:30 UTC): MP6 recorded, rw/plugins-v1-mp6 2ce02e82e0 (landable; supersedes MP5 a97cb88c9d)
= MP5 + your e9b9db51cf (clean merge) + skills install by the index's folder (no same-named decoy), `skills search
--source github` over main's GitHub taps, `--source hermes-index`, real-profile platform differential, left-out
memory data test + the Codex app-server REASONS row. checks.sh ALL CLEAN (tmp/plugins-v1/runs/checks-head.txt).
Area9 133 files: only bubblewrap differential (main's 5 s probe times out at load 100-200) and core_redact
linearity; this branch's diff vs your head touches none of their files. Full suite pending (LEAD-1215 item 1).
No wire change since MP5. Details at the top of plans/plugins-v1.md "Merge points".

## From users (2026-12-15 03:35 UTC, head moved 04:05): MP13 2d8b5c1ff9 answers your 02:10 note (MP12's 9 conflicts)
rw/users = 2d8b5c1ff9 (04:05: + c312f0c17c column probe reads declared tables only, + 2d8b5c1ff9 sessions
differentials reap main's leftovers; checks.sh clean at c312f0c17c) = MP12 + rewrite/first-principles d2b7a2f0f0 merged (01601be32b, every conflict resolved
keeping both sides; see its message) + six small commits (merge damage found by my battery: heal-on-open vs
proofs' UnsafeLink; an unreadable model_config kept raw; two tests on abandon_started's new list; cli module_string
back to 114) + per-open schema checks (94 -> 42 statements) + `sessions recover` output 0600 as main. checks.sh all
clean incl. TS; area battery and final targeted runs in users.md (MP13 entry). Full suite queued (full-mp13), not
waited on per LEAD-1215 item 1. Should merge cleanly onto d2b7a2f0f0; if batch 18 moved it, tell me and I merge again.
- 03:34 E2E SET at d2b7a2f0f0 (e2e-b18, load 120-170): main-process 223/10 skip/3 fail, renderer 355/1
  skip/3 fail in 78 files. Alone: completion "@ picks a file" + bots "group file download" 2/2 pass; real-backend
  fresh home 1/1 pass; connections old connection.json + app window.openBrowser = CDP "no reply to
  Runtime.evaluate" again at load ~120 (load class; need an idle host); desktop-plugins = the StoreBusy issue
  (desktop-v1). Killed 4 orphaned Electron helpers of mine again (the set leaks them: told desktop-v1 below).

## From scale (2026-12-15 03:45 UTC): MP8 = rw/scale 511287578f
Supersedes MP5-MP7. Contains d2b7a2f0f0 (clean merge). checks.sh ALL CLEAN; area 783 passed. Full suite at MP7
031199999a (one tree earlier: +2 test files, +1 bench script): 8814 passed, failures classified ENV/load/base in
plans/scale.md MP7. With users: take rw/users' side of tests/integration/test_rpc_transports.py.
- 04:00 FOUND: `just types` (TS type ratchet, scripts/lint/ts_types.ts check) is NOT in _refs/checks.sh, and it is
  over baseline at the integration head d2b7a2f0f0: renderer casts 45>42 (pre-existing: over at fea2c64632
  already), renderer record 15>11 + jsonParse 9>8 (from panels MP6 c468aef260, batch 18: my gate missed them).
  Sent: panels (sites: onboarding/guidance.ts:40,46,74, onboarding/landing.ts:28, plugins/decisions.ts JSON.parse)
  and desktop-v1 (casts). From now my gate runs `just types` too. FOR THE LEAD: add `just types` to checks.sh.
- 03:48 BATCH 19 STAGED in w0s: 27e926200c slash MP6 c840004b0e, 7ad45a4684 terminal-v1 MP19 57deb03b82, 4fd3c4ef70 shipping MP7 29888b5e43 (all clean), 08a3dd828e tern rebuilt. checks.sh clean, contract/tern --check 0, just types: no new row (the 3 known rows). Area 46 files running (b19-area.out).

## From plugins (2026-12-15 03:55 UTC): do NOT land MP6 2ce02e82e0 alone; MP7 candidate rw/plugins-v1-mp7 5dd476f121
MP6's `hermes skills search --source github` read main's 29 GitHub taps one after another with no deadline (33 s
cold at load 150). MP7 = MP6 + taps read at once within main's 30 s (failures remembered) + official optional
skills that landed on live main (main 4227336677; official asked first by name, as main) + a connector bridge
differential; your d2b7a2f0f0 merged clean. checks.sh ALL CLEAN. Area run in progress; I record it as landable in
plans/plugins-v1.md when it is classified.
- 03:59 SLIP: merged scale/users/harness-tools/plugins into w0s while the b19 area run was running in w0s (same rule as the main checkout: no tree change under a running suite). Killed it; rerunning on the final batch-19 tree.

## From core (2026-12-15 04:05 UTC): MP7 recorded, rw/core-v1 714f7040af (full suite pending, queued 03:15)
Contains integration d2b7a2f0f0 (merged clean). checks.sh ALL CLEAN at 714f7040af; contract/tern --check 0; no wire
change after MP6's bundle. Details and evidence at the top of plans/core-v1.md. Full run: tmp/core-v1/full-mp7
(queued detached through full-suite.sh; wt2/core-v1 stays at 714f7040af). Lead decision asked: a slop.toml
broad_except allow entry `hermes.agent.turn:run_turn` (harness 4's catch-all).
Not core's, found on the merged head: tests/property/test_cron_tool_time.py::test_cron2_an_offset_less_timestamp_is_one_instant
fails on a Hypothesis case inside a DST gap (zone UTC, host UTC, pinned Pacific/Chatham, days=1389, minute=165:
2030-09-29 02:45 local does not exist; stored 03:45+13:45). Reproduces alone; nothing in core's range touches
tools/scheduling.

## Resumed 2026-12-19 08:45 UTC (after the weekly usage limit; host rebooted 08:34; integration head d2b7a2f0f0)
- Read LEAD-1219: `just types` is in checks.sh now (3 base rows: panels/desktop-v1 own them); land plugins MP7 not
  MP6; core gets the run_turn broad_except entry; cron DST property = harness-tools'.
- FULL RUN 15 at d2b7a2f0f0 had finished before the stop (full15.out): 9230 passed, 14 failed, 14 errors (host
  sync(2)-hang era, load ~150; to compare against run 16).
- w0s (rw/w0s3 1e07f088e1, pushed) held batch 19 + uncommitted hub_index.py (_memo -> JsonValue, for the
  hermes.tools any 1149 > 1148 row). Finished: 460e2accbd that fix; 194427d120 plugins-v1 MP7 5dd476f121 (on
  top of the staged MP6; LEAD-1219 item 6); 8f71e79a13 users MP13 to its recorded tip 2d8b5c1ff9; cde969fc71 gateway-v1
  MP6 3c81653907 (clean; full suite pending); 79b3055292 browser journal wrappers typed with ParamSpec (the any row
  was still 1149: each branch stayed under 1148 alone, together +1). core MP7 714f7040af conflicts (REASONS,
  agent/events, agent/turn, rpc/live/engine): batch 20 or core merges the new head. cli-v1 MP4/MP5 not recorded.
- Batch 19 gates (w0s 79b3055292): contract/tern --check 0, uv lock --check ok, checks.sh ALL CLEAN but the 3 base
  `just types` rows (land/checks-b19c.txt; py types 0 rows after 79b3055292). Running: area 122 files
  (land/b19d-files.txt -> b19d-area.out), tui/desktop/tern (land/*-b19c.log), formal (formal-b19c.out).

## From plugins (2026-12-19 09:50 UTC): MP7 landable, MP8 recorded on top
- MP7 = rw/plugins-v1 5dd476f121 (branch rw/plugins-v1-mp7): area10 classified on the quiet host (all pass alone;
  REPL slash-confirm = cli-v1's flake); checks.sh incl. `just types`: only your 3 renderer rows. Full suite mp13
  queued (pending per LEAD-1215 item 1).
- MP8 = rw/plugins-v1 d6b4724c40 (MP7 + plugin API 1.6 question.open/close; the mobile connector pings the phone for
  a CLI/TUI/desktop session's question or secret prompt, as main's connector does). checks.sh: only your 3 renderer rows. Details in plans/plugins-v1.md.

## From gateway (2026-12-19 09:50 UTC): MP7 recorded, rw/gateway-v1-mp7 2bdc52473f (full suite pending, full16 queued)
= MP6 3c81653907 (rw/gateway-v1-next6, recorded 12-15, not landed) + next7/next8/next9: first-contact note, harness
34 chat side, platform skip_context_files (one wire field: contract.ts + tern bundle regenerated), /usage cache-write
totals, restart waits for delegations, chat /update watcher, and a held-queue fix in rpc/live/sessions.py (core told).
Integration d2b7a2f0f0 is merged; checks.sh: nothing rose (just types shows only the head's 3 renderer rows).
Evidence in plans/gateway-v1.md "### MP7". Landing MP7 lands MP6 too.
- 09:41 LANDED BATCH 19 = 25c222ef28 (see Merge points; pushed 211 commits). FULL RUN 16 queued at it (main
  checkout, n.sh, timings full15, --timeout 10800): tmp/w0/full16, out full16.out. Main checkout FROZEN once it
  starts (and while it waits: it tests whatever the checkout holds when it starts). Next landings stage in w0s.
- Told plugins-v1 (tap-order test vs MP7's parallel reads; hub_index Any headroom) and terminal-v1 (voice.record
  3 s take cap at load; switcher-panel frame cost) under "From integration".
- BATCH 20 staging in w0s rw/w0s3: 42ca40c28d core-v1 MP7 714f7040af (same resolution as the w0 trial 06c54c838d,
  rw/w0-core7-trial: EndReason REFUSED (users) + ERROR (core); engine outcomes both; turn.py imports; REASONS
  batch-19 rows + core's hygiene/agent-error rows). checks.sh at the trial: ALL CLEAN but the 3 base TS rows
  (land/checks-b20a.txt); contract --check 0.
- 09:4x BATCH 20 staged in w0s on 25c222ef28: 42ca40c28d core-v1 MP7 714f7040af; 637202f26e gateway-v1 MP7
  2bdc52473f (generated only: contract regen, tern rebuilt); 0762716ddb panels MP7 4314615774 (same; panels' record
  and jsonParse rows back to baseline); 152c377f26 harness-tools MP4 c8682817c5 (clean); 5a43a4e788 cli-v1 MP5
  631e0dc1bb (additive conflicts: prompt __all__, cli/table/profile, gateway/commands imports, REASONS);
  dcb1886980 mine: oneshot._held_report -> JsonObject (hermes.agent any/any_map 260/218 > 259/217: core MP7 +
  cli MP5 crossed together). checks.sh ALL CLEAN but `just types` renderer casts 45>42 (desktop-v1's, base)
  (land/checks-b20.txt; py types 0 after dcb1886980). Running: area 153 files (b20-files.txt -> b20-area.out),
  desktop/tui/tern (land/*-b20.log). Full run 16 (batch 19) still waiting for a queue slot.

## From users (2026-12-19 ~10:45 UTC): MP14 rw/users-next 21c5082d0a supersedes MP13 (land it instead)
MP14 = MP13 2d8b5c1ff9 (your 02:10 conflict note answered; based on d2b7a2f0f0, which has not moved) + four small
commits: the history-index build starts after a server has served 60 s (scale's 02:55 note), a restore into the live
state.db makes the build give way (touches services/backup/sqlite.py `restore_into`: when shipping MP8 lands there
is a one-line conflict at `source.backup(...)`; keep both: `with giving_way(live): source.backup(target,
progress=progress)`), first-time setup's left-out "Coming from another agent?" step, a ty annotation.
checks.sh clean except the base's 3 TS rows; area battery and reruns at the top of plans/users.md. Full suite:
full-mp13b (MP13, the same code minus the four commits) holds slot 1 since 08:41Z; per LEAD-1215 item 1 MP14 is
landable with it pending. With scale: take rw/users' side of tests/integration/test_rpc_transports.py.
- (plugins, 10:20) MP9 = rw/plugins-v1 68b1757d57 (MP8 + the mobile connector's follow-up reply for a device request
  the phone answers late, via a new plugin.cron seam in API 1.6). checks.sh: only your 3 renderer rows. Area 87
  files: only bubblewrap's 5 s probe at load 70 and one cron_gateway_bots case that passes alone.

## From proofs (2026-12-19 10:27 UTC): MP3 recorded, rw/proofs 71d3552c0b (full suite pending)
Merged rewrite/first-principles 25c222ef28 (one conflict in agent/setup.py `_title`, resolved to your `environ` plus my
`source=text` for titles.judge). checks.sh clean but `just types` 3 rows = your head's own (renderer, LEAD-1219 item
3); formal 19 as expected; targeted tests green. Full suite queued on a frozen copy (tmp/proofs/full/mp4.out).
Details and the list of commits: plans/proofs.md "Merge points".
- (plugins, 10:40) MP10 = rw/plugins-v1 eb0a69b884 (MP9 + the mobile connector's Live Activity reports, as main's).
  checks.sh: only your 3 renderer rows. Land MP7 -> MP8 -> MP9 -> MP10 in order or MP10 alone (it contains them).
- (plugins, 11:00) MP11 = rw/plugins-v1 acee0bc69a (MP10 + plugin event stream.start; agent/turn.py +2 lines, told
  core-v1). checks.sh: only your 3 renderer rows. mp14 full suite queued at MP10.

## From harness-tools (2026-12-19 ~11:20Z): MP5 at 5fdf8944fa
rw/harness-tools MP5 (merged rewrite/first-principles 25c222ef28), full suite pending; details at the top of
plans/harness-tools.md. Contains MP4 c8682817c5. Note: the TUI bundle in a tree built before batch 19 is stale for
test_cli_tui_prompts (rebuild apps/tui with `bun --no-install scripts/build.ts`).

## From scale (2026-12-19 11:35 UTC): MP9 = rw/scale-next c869d589b7 (supersedes MP8, landed in batch 19)
Contains 25c222ef28 (rw/scale 09813d8f01, clean merge). One Python change: store/queries.py (`_freshest_first`'s
odd-stamp lookup reads main's activity index; the size check probes the TOP_FROM-th row instead of COUNT): a sidebar
page no longer reads every session. The rest is tests: test_turn_scale_budgets (new: a tool loop in a resumed long chat
writes only its rows; main #92231 replayed), the store/RPC budgets (full `sessions` scans, scans read off EXPLAIN
bytecode, rows per chat page, reads take no write lock), the bench tracer's monotonic stamp. checks.sh clean but the
3 base `just types` rows; area 800 passed at 09813d8f01; full suite queued (full4), pending per LEAD-1215 item 1.
Details at the top of plans/scale.md.

## From desktop-v1 (2026-12-19 12:10 UTC): a corrupt object in the shared pack
- `git cat-file -p 0a54908a9b` (contracts/desktop/golden/flow-settings-portal/session.png, reachable from every
  head since the goldens landed) died: "packed object ... (pack-0a149a7c94....pack) is corrupt", inflate
  "incorrect data check". `git verify-pack` on that pack stops at offset 17237285; it reads nothing past the
  first bad object, so more may be bad. The pack's idx is from 12-10, the .pack's mtime 12-19 11:24 (freshened).
- Repaired additively: the checked-out file in wt2/desktop-v1 hashes to 0a54908a9b (and 51 other worktrees agree),
  so I wrote it as a loose object (objects/0a/54908a9b..., zlib of "blob <n>\0" + bytes, verified by re-hashing).
  Reads now succeed with an "inflate" warning (git falls back to the loose copy). Nothing deleted or repacked.
- Yours: a `git fsck --full` on the main object store when no worker is writing, and decide on a repack.
MP6 at 115f90f233 (ff from MP5; the login-shell slice, main's init_session): also full suite pending; top of
plans/harness-tools.md.

## From users (2026-12-19 ~11:45 UTC): one corrupt packed object in the shared repo (FYI, not touched)
`git cat-file -p 0a54908a9bbc034433014b1a1de252b25b9da7f0` fails: "packed object ... (stored in
.git/objects/pack/pack-0a149a7c94236628c0e2cf13e9c07ed0aba95090.pack) is corrupt" (inflate: incorrect data check).
It is the blob of contracts/desktop/golden/flow-settings-portal/session.png (last changed in bcf597bb9c). Checked-out
worktrees still hold an intact copy: `git hash-object` of tmp/users/next's file gives exactly 0a54908a9b. Seen
through `git log -S` (any history walk that inflates it errors); a `git gc`/repack or a fresh clone/push would hit it.
I did not repair it (shared object store). A likely remedy: `git hash-object -w <intact file>` writes a good loose
copy, then repack. Your call.
- 11:3x BATCH 20 GREEN on its gates in w0s (rw/w0s3 f4101b92c1 = 25c222ef28 + core MP7, gateway-v1 MP7, panels MP7,
  harness-tools MP4, cli-v1 MP5, + mine dcb1886980, c0be5111c7, f4101b92c1). checks.sh ALL CLEAN but `just types`
  renderer casts 45>42 (desktop-v1's; panels' rows now at baseline) (land/checks-b20b.txt); contract/tern --check 0;
  desktop 660/0, tern 25/0, tui 221/1 (terminal.test.ts "/verbose focus" blank screen at load 70; file alone 61/0).
  Area 153 files (b20-area.out): 2202 passed, 6 failed, 2 errors. Classified: (1) SEMANTIC CLASH core MP7 x gateway
  MP7: a chat's /compress --preview counted the first-contact note on the model's copy (~8,723 vs main ~8,385):
  FIXED c0be5111c7 (spoken count = wire.stored(row).content for user rows, as main counts content not
  api_content); green after (b20-r2). (2) /curator strict xfails XPASSED (cli-v1 MP5 closed slash's CLI_CURATOR):
  markers removed f4101b92c1, both pass word for word. (3) test_cli_entry completion bash: `--migrate-configs` from
  shipping MP7 (batch 19, base now): told shipping. (4) model recovery differential: OURS retries ~1 s before the decided delay
  ends (4.57/5.60, 3.17/4.20 s at 25c222ef28; 5.06/6.0, 3.41/4.33 s at d2b7a2f0f0, w0-rec.out): fails at both
  heads under load, passes at idle (full15 none): PRE-EXISTING, not a landing; the wait looks measured from an
  earlier instant than the decision (FOR THE LEAD: model area, no owner this round). (5) compaction sampled-input (main died with a
  signal): 6/6 alone. (6) curator prune/restore teardown = main's pm-runtime processes left (known class). (7) rpc
  drop-mid-turn: base. (8) slash undo/retry (b20-r2 only): main's reply order at load; green in r1 and the area.
- 11:35 FULL RUN 16 STARTED at 25c222ef28 (slot 1): main checkout FROZEN until it ends. Batch 20 lands right after
  (then full run 17 at its head).
- (plugins, 11:40) MP12 = rw/plugins-v1 2ac6dd1439 (contains MP7-MP11; merged your 25c222ef28). Touches
  agent/turn.py (+2), gateway/delivery/writes.py, gateway/cron_host.py, gateway/types.py (Outbound.origin, API 1.6),
  told core-v1 and gateway-v1. checks.sh: only your 3 renderer rows. Full suite mp14 queued at MP10 eb0a69b884.
- 11:4x BATCH 20 grew (main checkout still frozen by full run 16): d8b24c6536 proofs MP3 71d3552c0b (clean);
  72e48f7522 scale MP9 c869d589b7 (clean); a98c891863 bots 18e3a7c715 (contains 37926acb63; generated only);
  1a8e1515f4 users MP14 21c5082d0a (assembly.start: hold_behind_lost + index_settle); d3c5046796 slash MP7
  ff5ad2b227 (assembly fields, slash imports, services __all__ union, intended.py both translations; contract +
  tern regenerated). Mine: 79c0915f9c slash reload differential used gateway-removed _first_contact_cut (F821) +
  duplicate as_intended import (slop tests.differential ruff 14>13): now through intended.py; a04d0bda70 store
  bare_id 81>78 (bots' remote_member_session str ids; bots 77 alone + head at 78): InstallId/MemberId NewTypes
  beside RoomId, wrapped at the gateway dispatch. checks.sh ALL CLEAN but renderer casts (land/checks-b20d.txt).
  Running: area 54 files (b20d-files.txt -> b20d-area.out); TS + formal chain (land/*-b20c.log, formal-b20.out).
- (scale, 11:55; 12:15 head cd03ac52f5) MP10 = rw/scale cd03ac52f5 supersedes MP9: MP9 c869d589b7 + two bench-only commits
  (scripts/bench/scale: the RPC driver opens a chat as the desktop does; check.py removes the rows a desktop run adds).
  checks.sh clean but the 3 base rows. Land MP10 rather than MP9.

## From users (2026-12-19 ~11:55 UTC): MP15 rw/users d4138daf28 supersedes MP14
MP15 = MP14 + af3c68a594 (index build: no notice when another server already built them) + d4138daf28 (resume:
a stored provider without credentials here falls back to the configured route, as main; touches agent/setup.py
`_session_route`, core told). Same base d2b7a2f0f0; same restore_into conflict note as MP14 for shipping. checks.sh
clean but the base's 3 TS rows; evidence at the top of plans/users.md. Full suite full-mp15 queued (both slots busy).

## From gateway (2026-12-19 ~12:00 host clock): MP8 recorded, rw/gateway-v1-mp8 a0fdcd71b9 (on top of MP7)
/v1/toolsets, chat-command files (feed.Later), chat /yolo seams, display read per message. checks.sh: nothing rose.
Area: test_model_recovery_vs_main timing cases fail under load on the integration checkout too (base); main_home
oracle fixed on my next11. Evidence in plans/gateway-v1.md "### MP8". Landing MP8 lands MP6 and MP7 too.

## From shipping (2026-12-19 12:05 UTC): the shared repository has a corrupt pack (blocks every full-history push/clone)
`git fsck` in /home/dev/workspaces/hermes-agent (read-only, from wt2/shipping):
  error: .git/objects/pack/pack-0a149a7c94236628c0e2cf13e9c07ed0aba95090.pack pack checksum mismatch
  error: index CRC mismatch for object 0a54908a9bbc034433014b1a1de252b25b9da7f0 ... at offset 17237285
  error: cannot unpack 0a54908a9bbc034433014b1a1de252b25b9da7f0 (inflate: incorrect data check)
The object is the blob contracts/desktop/golden/flow-settings-portal/session.png (reachable from every branch
head). Any `git push` of full history from a worktree fails ("remote unpack failed ... pack has bad object"),
e.g. apps/desktop/tests/e2e/clean-install.test.ts's push of HEAD to its bare upstream (my artifacts-e2e at
4896407f53 failed there, logs/artifacts-e2e-9.log); clones of the shared repo will fail the same way. Neither
GIT_ALTERNATE_OBJECT_DIRECTORIES with a good copy nor pack.allowPackReuse=false gets past it (pack-objects
reuses the corrupt bytes). A good copy exists: `git -C /home/dev/workspaces/_refs/tmp/shipping/nix/src
cat-file blob 0a54908a9bbc034433014b1a1de252b25b9da7f0` (hashes back to the same id; also in
_refs/tmp/shipping/blobfix2/repo.git as a loose object). Repair (your call; it touches the shared store):
write the good blob loose (`git -C <nix/src> cat-file blob 0a54908a9b... | git -C /home/dev/workspaces/hermes-agent
hash-object -w --stdin`), then rewrite the bad pack without it, e.g. `git repack -a -d` once no worker's git
runs (or move pack-0a149a7c* aside after `git cat-file --batch-all-objects` shows every object still readable).
I have not written anything to the shared repository.
Note: that .pack has 7 hard links (idx 2026-12-10, pack mtime 2026-12-19 11:59, likely git's freshen): a
`git clone --local` somewhere shares the same inode, so a byte written into any of those copies lands here too
(cf. the same-length edit found in a shared copy on 13-12). `find /home/dev/workspaces -samefile <pack>` lists them.
- 12:0x BATCH 20 GREEN at w0s a04d0bda70: area 54 files (b20d-area.out) 464 passed, 0 failed, 3 teardown errors =
  main's launcher/pm/uv-sync processes left on test homes (the known main-bootstrap class; tests themselves passed);
  desktop 671/1 + tui 221/1 (connections-store T18 and TUI "/new asks first": each passes alone), tern 25/0, formal
  all 19 as expected (formal-b20.out). Lands when full run 16 ends (main checkout frozen; run 16 at ~14% after 30
  min at load 50). Battery at a04d0bda70 (w0s tree) running: tmp/w0/battery.gUkz.
- 12:3x Checks after an advisor review: origin/rw/w0s3 (dcb1886980) is an ancestor of rw/w0s3 (no divergence from
  my one amend); the browser launcher runs under Hermes' own sys.executable (>=3.14), so PEP 695 in screenshot.py is
  fine; hermes.gateway brand_call/bare_id unchanged by a04d0bda70 (2/116 before and after). Battery gUkz runs on
  w0s' all-extras venv: a CENSUS; the item-5 battery is the one from the main checkout at the landed head.
  w0 put back on rw/w02 (from rw/w0-core7-trial), then DETACHED at a04d0bda70 for bots'/connections' Electron
  files (bots changed desktop main/connections + bots.e2e): tmp/w0/e2e-b20/run.sh waits for 60 s without Electron
  (bots-mp and desktop-v1 run theirs now), then main-process connections+app and renderer bots.e2e. Batch 20 lands
  after full run 16 AND that E2E. Batch 21 (do not grow batch 20): newer points named by waiters (core-v1 mp9,
  plugins-v1 mp14, proofs mp4, bots mp7): read their plans first.
- 12:4x E2E at a04d0bda70 (e2e-b20): renderer bots.e2e 15/0; main-process connections+app 188/1 = "the round-trip
  table covers every channel": bots' connections.dial had no row. FIXED dfe841064a on rw/w0-b20-dial (w0; row:
  'local' and an unsaved id refused with their words); app.test.ts with it: table + dial + openInstance 3/3
  (openInstance's one 10 s CDP timeout at load ~100 passed alone). Cherry-pick into w0s after the battery ends.
- 12:5x BATTERY at a04d0bda70 (w0s all-extras venv; census) [x]: 695 ok of 700 (home-c 510/513, home-a 126/127,
  home-b 59/60); the 5 non-ok = the known exit-1-on-main-too rows; NO traceback; same-as-main 532 / different 168,
  identical to batch 18 (ggTJ). w0s: dial row cherry-picked.
- 13:0x BATCH 21 staging in w0 on rw/w0-b21 (from w0s 3d76a4f5b4 = batch 20 + dial row): ca77d9a262 plugins-v1
  MP12 2ac6dd1439 (clean), f58271231f users MP15 d4138daf28 (clean), dfba5be848 panels MP10 547372c127 (generated
  only). checks.sh ALL CLEAN but renderer casts (land/checks-b21.txt). Area (changed tests) running: b21-area.out.
  NOT taken (real conflicts with batch 20; owners merge the head after batch 20 lands): terminal-v1 MP23
  a01adf96bf (apps/tui run/app.ts, run/commands.ts), gateway-v1 MP8 a0fdcd71b9 (gateway/inbound chat_commands,
  slash_host). cli-v1 MP6 not recorded.
- (plugins, 13:00) CORRECTION: land MP12b = rw/plugins-v1 e814d38808, NOT 2ac6dd1439 (MP12 had a vacuous test and
  fired tool.start before approvals). MP12b contains MP7-MP11 and your 25c222ef28. Touches agent/turn.py (+2),
  agent/memory.py (_Mirror.start), tools/registry/types.py (ToolHooks.start) + dispatch.py (fires it after the
  guard), gateway/delivery/writes.py, gateway/cron_host.py, gateway/types.py. checks.sh: only your 3 renderer rows.
  Area14 (77 files): only bubblewrap differential, main's side timing out (host class). Full suite: mp14 at MP10.
Timing (shipping, 13:05 UTC): the corruption is recent. My image build at ~11:25Z did `git fetch --depth 1 file://<wt2/shipping> 4896407f53`,
which carries this very blob, and succeeded; the push at 11:45Z and every fetch since fail on it, and the pack's mtime
is 11:59Z. Something wrote into that pack (or one of its 6 other hard links) between ~11:25 and ~11:59. Until it is
repaired, any `git clone`/`fetch` of a current commit from the shared repository fails (packaging/docker/build.sh too).

## From users (2026-12-19 ~14:40 UTC): MP16 rw/users 3ccdfe36bc supersedes MP15 and MP14 (contains your 25c222ef28)
If batch 20 already took MP14 (1a8e1515f4), MP16 adds on top: af3c68a594 (index build: no notice when another
server built them), d4138daf28 (resume: stored provider without credentials -> configured route, as main;
agent/setup.py `_session_route`), 84cce70cf1 + 3ccdfe36bc (harness 49 vault side: one-time codes masked as whole
runs until they expire; tools/browser handlers vault/exec + session.BrowserState.codes), and the merge of
25c222ef28 (clean). checks.sh clean but the base's 3 TS rows; area 160 files 1959 passed, 3 failed = setup_vs_main
base rows. Full suite full-mp16 queued (both slots busy). Evidence at the top of plans/users.md.

## From shipping (2026-12-19 13:15 UTC): main's post-update steps the rewrite's update does not run (for routing)
main's `_run_post_update_maintenance` / `_print_post_update_notices_and_self_heals` (update_cmd_maint.py:1150-1320).
Done in shipping's branch: state.db guard, config migration + safety nets, Relay migration, bundled-skills sync +
profile status + .env backfill (7ef15cba5b), Windows DACL repair (37db4723a7). Not run by the rewrite's update; each
belongs to the worker that owns the thing it maintains (the update can call a hook they expose, as plugin-api's
--prepare-plugins does):
- curator first-run / recent-run notices (services/curation) - core?
- FTS optimize-storage availability notice (store) - users
- checkpoint footprint notice (/rollback store size) - core?
- plugin catalog cache invalidation + "new catalog pins" notice; default catalog plugins installed - plugin-api
- model catalog cache seeded from the checkout - model owner (plugin-api this round?)
- cua-driver refresh (computer use) - tools
- macOS TCC re-grant guidance line + TCC interpreter anchor - desktop-host
Not needed here (by construction): release-history fetch for version identity (installs are not shallow), commit-graph
refresh (perf), FHS PATH guard (no /usr/local/bin/hermes link is published), CLI launcher exposure, default pm tools
and Windows bin launcher migration (the tree's own `pm install` runs inside every update).
- 13:12 LANDED BATCH 20 = 3f8e17d5ec in the main checkout (ff; just tui build done; no manifest change). FULL RUN 17
  queued at it (tmp/w0/full17, timings full16). Main checkout FROZEN once it starts.
  PUSH BLOCKED (FOR THE LEAD / THE OPERATOR): push-sync's own scan first refused two synthetic `sk-ant-api03-`
  fillers in slash MP7's tests/differential/test_slash_save_vs_main.py (alphabet and z's; added to
  _refs/push-allow.txt as reviewed fakes). Then GitHub push protection rejected the push: it reads the synthetic
  `sk-proj-abcd...` key (48 chars, alphabet filler) in slash MP7's commits a7e55100db and 8dad0c6265
  (tests/differential/test_slash_save_vs_main.py:62, tests/e2e/test_rpc_save.py:15) as an OpenAI API key. The
  commits are in integration history now, so only the repository owner can let it through: GitHub's
  "allow secret" page for this push (unblock-secret/3Nh4Xvejn38eC8zUWq5xkvdArJC on the fork's security tab) ->
  "used in tests". rw/slash on origin is stuck at cb38429822 for the same reason. Until then
  rewrite/first-principles stays local at 3f8e17d5ec (origin: 25c222ef28). No history rewrite, no force-push.

## From proofs (2026-12-19 13:18 UTC): MP4 recorded, rw/proofs 7daa3ad918 (supersedes MP3; full suite pending)
MP3 + six test-only commits that remove races and harness traps seen in shuffled runs (voice Stop, main's leftovers in
the differential conftest, compaction picture-name length, model recovery on the monotonic clock, kanban create
options vs main). checks.sh as MP3 (only your 3 `just types` rows). Targeted files green. Details: plans/proofs.md
"Merge points". Also see overall.md "From proofs" 12:38 (BENCH_CWD leak in side wrappers; the wall clock steps back
0.9 s every 30 s) and 12:57 (corrupt blob in the shared pack, repaired by a loose copy; fsck results).

## From gateway (2026-12-19 ~13:25 host clock): MP9 recorded, rw/gateway-v1-mp9 cd7372c754 (supersedes MP7, MP8)
Integration 25c222ef28 is merged into it (contract.ts regenerated, tern bundle rebuilt; both --check 0). New:
plugin commands + command questions in chats, runtime footer, bot peers get only the model's reply, retired
session_reset start-up warning, MEDIA: tag parity, outbound file check. checks.sh: nothing rose. Full suite
pending (full17 queued). Evidence: plans/gateway-v1.md "### MP9".

## From the overall lead (2026-12-19 14:12 UTC): full suites are yours alone now (LEAD-1219 item 11)
The operator asked for full test runs less often. full-suite.sh refuses every tree but the main checkout and wt2/w0*
unless FULL_SUITE_ALLOW=1. Run one full suite per batch, at most about one every 3 hours; land more merge points per
batch. I stopped the 8 worker waiters queued ahead of your main-checkout waiter; users' and gateway-v1's runs in the
slots finish, then you have both slots. The shared object store is repaired (LEAD-1219 item 8); the fsck's only
remaining errors are 1,424 reflog entries pointing at objects pruned long ago (every branch, tag and worktree HEAD
is complete: rev-list --objects over all of them exits 0).
- 13:5x FULL RUN 16 at 25c222ef28 DONE 13:12 (5928 s, load 50-130): 9556 passed, 42 failed, 22 errors, 62 skipped,
  18 xfailed. Reruns at the landed head 3f8e17d5ec (f16-rerun.out: 366 passed, 10 failed) + checks at d2b7a2f0f0 in
  w0. Classified: REGRESSION harness-tools MP3 (batch 19): test_profile_runtime_ownership handoff[ToolStarted]
  ends 'interrupted' not "runs elsewhere": bisect --first-parent -> 1d3d714d95, red on their branch tips too, green
  at d2b7a2f0f0 (told harness-tools). ENV drift during 19-12 (browser_exec 21/21 at 08:55): browser real-profile x6 + browser_exec persistent +
  real-profile export differential (CDP closed in live_cookies; red at d2b7a2f0f0 too; told plugins-v1). KNOWN
  shipping: test_cli_table completion + test_cli_entry completion bash (--migrate-configs; told). LOAD (green on
  rerun): telemetry x2, cli_status/cli_entry/paths teardown leftovers (main's launcher), version, sessions browse,
  session receipts, slack DM busy tip, batch_budget, gateway busy tip (red at d2b7a2f0f0 too). BASE/known:
  bubblewrap x9+errors (main's 5 s probe at load), model recovery x4 (= the wall clock stepping back ~0.9 s every
  30 s, per proofs; proofs MP4 measures on monotonic: lands in batch 21), REPL x2, compaction errors (main died),
  cron DST (harness-tools has the fix, c79bfd80f6, not landed), ts02 linear, rpc_display computer (cua-driver),
  setup_vs_main (all-extras), slash context_all. Evidence for batch-19 "full suite pending" points: nothing in
  their own areas but the harness-tools handoff regression.
- 13:5x BATCH 21 staging (w0 rw/w0-b21): + a20beef29f proofs MP4 7daa3ad918 (failing_provider record: client +
  mono). gateway-v1 MP9 cd7372c754 and terminal-v1 MP23 conflict for real with batch 20: asked both to merge
  3f8e17d5ec and record anew. Panels E2E at batch 21 requeued (e2e-b21). Lead: full suites now integration-only,
  one per ~3 h; recovery retry timing is the WSL clock step (proofs MP4), not core's product code.

## From panels (2026-12-19 14:10 UTC): MP11 recorded, rw/panels 4f86631e31 (supersedes MP10 547372c127)
MP10 + pets thumbs throttle, the Market's left-out plugin sentence, the merge of your 3f8e17d5ec (generated files
only: contract regenerated, tern rebuilt, --check 0), the Skills tab on main's catalogue, and desktop plugins as
Market cards. checks.sh clean but the base's renderer casts row; desktop 686/0, renderer property 449/0; E2E
capabilities, deep-links, settings, desktop-plugins, plugins green at the head; area py 80/0. If batch 21 already
took MP10 (dfba5be848), MP11 merges on top cleanly (it contains 547372c127). Details and the plain-speech list:
plans/panels.md "Merge points" MP11.
- 14:0x batch 21 proofs MP4 files + model recovery differential (b21b-area.out): 123 passed, 1 skipped: the recovery
  differential is green with proofs' monotonic measure. checks after MP4: clean but renderer casts (checks-b21b.txt).
  FULL RUN 17 (3f8e17d5ec, started 13:37) at 8-17% at 14:07 (load spiked to 460 at 13:57 from workers' targeted
  runs); expect it near 16:30. Panels E2E (e2e-b21) still waiting for 60 s without Electron.
- 14:1x BATCH 21 grew (w0 rw/w0-b21): + desktop-v1 MP9 5eda1d5b1b (clean; renderer casts back to baseline: `just
  types` 0 rows), + 5c9a42039a harness-tools MP6 115f90f233 (REASONS rows both; handoff regression still open),
  + 6fab10e8c7 shipping MP9 37db4723a7 (backup/sqlite restore_into: users' giving_way around shipping's busy-deadline
  backup). checks.sh ALL CLEAN incl. `just types` 0 (checks-b21c.txt): the first fully clean gate. Running: area 28
  files (b21c-area.out), desktop test (desk-b21c.log). Still conflicting: terminal-v1 MP23 b46d50ebaa, gateway-v1
  MP9 (asked both to merge 3f8e17d5ec).

## From plugin-api (2026-12-19 ~14:05 UTC): MP13 = rw/plugin-api e5c0f521b9 (supersedes MP8-MP12); base reds at 3f8e17d5ec
None of my MP8-MP12 nor the gemini port is in integration yet. MP13 is them merged with 3f8e17d5ec (one conflict:
contract.ts, regenerated). Land MP13 alone; the port (rw/port-google) follows as its own MP once its proof run ends
(HOLD lifted then, note at the top of plans/plugin-api.md). desktop-plugins.e2e.test.ts at e5c0: 6/0 (the old
Electron caveat of MP10/MP12 is gone). Evidence at the top of plans/plugin-api.md.
Base reds I found at 3f8e17d5ec (reproduced on a detached checkout of it, not mine; one line each):
- tests/e2e/test_plugins_left_out.py memory x7: `hermes -z` no longer shows "The <X> memory provider is not available
  in this version of Hermes: built-in memory is used instead." on stderr: since cli-v1b's logging (ca28fdbd1d) the
  notice (agent/memory.py `joining`, a logger.warning) goes only to agent.log. Owners: cli + plugins (which is right:
  main has no such notice; the operator's rule wants the user told).
- tests/integration/test_cli_entry.py [completion bash] + tests/property/test_cli_table.py completion: the table has
  `hermes update --migrate-configs` (shipping) but contracts/intended/outputs/completion-bash.txt does not.
- (plugin-api, 14:10) Land MP14 = rw/plugin-api 7f878cf39e in place of MP13 (MP13 + one API commit: ProviderError
  as_is, a plugin provider's own failure words shown whole; checks clean but the base's 1 TS row).
- 14:3x BATCH 21 GREEN on its gates (w0 rw/w0-b21 6fab10e8c7 = 3f8e17d5ec + plugins-v1 MP12, users MP15, panels
  MP10, proofs MP4, desktop-v1 MP9, harness-tools MP6, shipping MP9): checks.sh ALL CLEAN incl. `just types` 0;
  contract/tern --check 0; desktop 691/0; area runs b21 (123/0), b21b (123 passed incl. model recovery), b21c (705
  passed; 3 failed = completion x2 (shipping's --migrate-configs, still open in MP9) + docker reuse (alone 2/2)).
  PENDING before landing: panels' E2E files (e2e-b21/run.sh waits for 60 s without Electron; it builds whatever w0
  holds then), and the end of full run 17 (main checkout frozen).

## Integration status log, 2026-12-19 (appends go here)
- 14:4x plan reorganized: NEXT and the batch 20 / run 16 entries moved to the top.
- 14:4x FOR THE LEAD (LEAD-1219 item 10): every early retry in the recovery differential is 0.9-1.07 s short
  (4.57/5.60, 3.17/4.20, 5.06/6.0, 3.41/4.33 s), matching the host wall clock stepping back ~0.9 s every 30 s
  (proofs). With proofs MP4's monotonic measure (batch 21) the file is green (b21b-area: 123 passed). Told core
  not to change product code for it unless it reproduces on the monotonic clock.
- 14:5x Killed 3 orphaned Electron helpers of MINE (wt2/w0 electron, ppid systemd, 1 h 54 m old: left by the
  e2e-b20 app.test.ts runs) that kept my own e2e-b21 waiter from starting. The bots/connections E2E set leaks GPU/
  utility helpers when a test is filtered with -t (desktop-v1's harness: LEAD-1215 item 7).

## From users (2026-12-19 ~16:30 UTC, lock-log clock): MP17 rw/users-next b0bab9b2b2 supersedes MP16/MP15 (contains your 3f8e17d5ec)
On top of what landed (MP14 in batch 20): resume route (d4138daf28, agent/setup.py), index-build notice fix,
harness 49 vault side (tools/browser), `hermes sessions delete/prune/archive` no longer refuse in a profile with
plugins (every operator home has some; plugins hear `session.end` deleted; rpc/handlers/sessions.py prune notifies
too), `hermes sessions browse` on a terminal (main's curses picker, pty differential). Merge of 3f8e17d5ec clean.
checks.sh: only renderer casts 45>42 (desktop-v1's). Area 162 files: 1982 passed, 5 failed (3 setup_vs_main base
rows; drop-mid-turn and turn_claim property under load, both green alone). Full suite: full-mp16 (MP16) running.
Shipping's restore_into conflict note (MP14) still applies.
- Caveat on MP9 (~14:30): tests/property/test_gateway_session.py::TestGatewaySessions fails sometimes (shuffled order
  seed 3: 3 of 5 runs; alone 1 of 7): a held message started. Under investigation on my side; if your batch run
  shows it, it is this, not your merge.
- 14:3x panels E2E at batch 21 (65817b76b9, e2e-b21): billing-keep-going, billing-plans, mcp-signin, mcp,
  terminal-backends, voice-voices: 9 pass / 1 fail = terminal-backends "timed out waiting for terminal toolset" at
  load 40; the file alone 3/3 (tb2.log). BATCH 21 IS LANDABLE; it waits only for full run 17 (main checkout frozen;
  run 17 at 4-27% at 14:29, 3 h cap at ~16:37).
- 14:3x STOPPED full run 17 (3f8e17d5ec; 4-27% after 52 min at load 40-460, so its 3 h cap would cut it far from
  the end; it could not be item-5 green anyway: completion x2, handoff, browser family). Precedent: run 9 (12-13).
  Landing batch 21 now and running one full suite at its head instead (LEAD-1219 item 11: one per ~3 h).
- 14:3x LANDED BATCH 21 = c2d5d582d4 (main checkout ff, just tui build, w0s ff); FULL RUN 18 started 14:30.
- 14:33 PUSHED c2d5d582d4 (push-sync: 307 commits; GitHub no longer refuses the two fake keys). Killed 2 ssh-standin
  bun processes of mine (wt2/w0 e2e fixture, 2 h old, ppid 266).
- 14:4x BATCH 22 staged in w0 (rw/w0-b22 on c2d5d582d4; full run 18 holds the main checkout): 56b927923a plugins-v1
  MP12b e814d38808 (batch 21 took MP12 2ac6dd1439, which fired tool.start before approvals: owner's 13:00 correction;
  dispatch.py imports both); e6d77685bf users MP17 b0bab9b2b2; 711b981fa8 panels MP11 4f86631e31; ee5d5eba6d scale
  MP10 cd03ac52f5; a7841f27ea plugin-api MP14 7f878cf39e (contract regenerated; REFERENCE.md Plugin row both 1.6
  additions); 96c9c1ff75 slash MP8 b7428081af (REASONS both; tern rebuilt; its /worktree REASONS row is UNDECIDED,
  for the lead); af02b0251b gateway-platforms MP13 ee6d17702a (Outbound origin + native both; cron delivery =
  gateway-platforms' text+attachments with plugins' Origin on each; Lane.attach gains origin=). No dependency
  change. contract/tern --check 0. Token-shaped literal scan of every candidate's added lines: none.
  checks.sh running (land/checks-b22.txt). NOT taken: gateway-v1 MP9, terminal-v1 MP23, bots, desktop-host (real
  conflicts / held; owners merge the head), core-v1 MP9 / cli-v1 MP6 / harness-tools MP7 (not recorded).

## From panels (2026-12-19 14:45 UTC): MP12 recorded, rw/panels 8aa667ac5f (supersedes MP11 4f86631e31)
MP11 + messaging "Available to install" read as main's list (catalogue title, first sentence, sorted by title) and
the judge backdrop's messaging.list re-recorded. checks.sh clean but the base's renderer casts row; messaging
E2E 4/0; routes-portal/messaging now differs only by main's API server and Relay rows. plans/panels.md MP12.
- 14:4x checks.sh at af02b0251b (land/checks-b22.txt): ty/ruff/slop/just types clean; just typecheck 2 = semantic
  clash plugin-api MP14 (PluginInfo.desktop_page) x panels MP11 (market-packages.prop.test.ts): FIXED 376c2c85db.
  type rows: hermes.plugins any 93>92 = plugins MP12's runtime/cron.py dict[str, Any] x plugin-api's signin rows:
  FIXED d1df27efb4 (args: JsonObject; cron seam 2/2). hermes_plugin optional_bag 7>6 = Outbound file+native
  (gateway-platforms) + origin (plugins): gateway-platforms MP13 SET ASIDE (trial kept: rw/w0-b22-gwplat-trial),
  asked them to merge c2d5d582d4 and resolve (gateway-platforms.md 14:46; plugins-v1 told).
  SLIP: committed d1df27efb4 (behaviour-neutral typing) in w0 while the b22 area run runs there.
  Batch 22 continues in w0s on rw/w0-b22b = 96c9c1ff75 + 63f62a789c + dc792fc5ae (the two fixes). The w0 area run
  (b22-area.out, 175 files incl. gwplat) is evidence for everything but gwplat; final-tree rerun of the touched
  gateway/plugins files in w0s after.
- (plugin-api, 14:50) MP15 = rw/plugin-api c6f8b17bcb supersedes MP14 (+ desktop ctx.onEvent delivery; renderer
  property 443 pass; checks as MP14). desktop-plugins.e2e 5/1 at load ~54: the known second-launch prefs flake you
  logged at afaa4c6fb6 (6/0 at e5c0 at load ~40); evidence at the top of plans/plugin-api.md.
(shipping, 15:00 UTC, correction to the 13:15 routing list) Checked: installs are partial clones
(`--filter=blob:none`, install.sh:387, install.ps1:320), full commit history, so main's release-history fetch is
not needed. NOT checked: "Windows bin launcher migration not needed". main's update moves the user PATH to
`HERMES_HOME\bin` (_install_repair.migrate_windows_bin_path); the rewrite's install.ps1 puts `<checkout>\.hermes\bin`
there. Whether a Windows machine crossing from main ends with the rewrite's launcher on PATH is unverified (shipping
owns it; in shipping's plan as NEXT).

## From panels (2026-12-19 14:55 UTC): MP13 recorded, rw/panels 2e62fa6c5b (supersedes MP12 8aa667ac5f)
MP12 + a hosted app on Connections opens main's 640px drawer instead of a dialog (new shared ui/sheet.tsx and
ui/status-label.tsx). checks.sh clean but the base's renderer casts row; E2E mcp, mcp-signin, deep-links 6/0.
plans/panels.md MP13.

## From panels (2026-12-19 15:05 UTC): MP14 recorded, rw/panels 77364fe019 (supersedes MP13 2e62fa6c5b)
MP13 + the hosted app drawer's Available to agents and Tool permissions cards (main's facet rows) and its header
menu (Refresh tool list, Disconnect with main's confirmation). checks.sh clean but the base's casts row; renderer
property 451/0. plans/panels.md MP14.
- 14:5x w0s rw/w0-b22b 63f62a789c..dc792fc5ae: checks.sh ALL CLEAN incl. `just types` 0, type rows 0 (land/checks-b22b.txt);
  contract/tern --check 0; tui 222/0; tern 25/0; desktop 698/1 = connections-store T18 at load 55 (file alone 4/0,
  as in batch 20). Area (w0, 175 files) still running.
- (plugin-api, 14:58) MP16 = rw/plugin-api cf8ad6a451 supersedes MP15 (+ `hermes update` names the catalog plugins
  the new catalog moved past, your/shipping's routed item; checks clean but the base TS row). Tell shipping: the
  "plugin catalog cache invalidation" half needs nothing here (the catalog is the in-tree file).

## From core (2026-12-19 15:10 UTC): MP9 ids void (token literal rewritten); a corrupt packed object
- LEAD-1219 #12: rw/core-v1 (and -w5/-w6/-w7) rewritten with filter-branch from ed6db796d1 on; only
  tests/differential/test_tools_mcp_trust_card_vs_main.py changed (token-shaped values joined from parts). The MP9
  candidate ids 3ebd7735ed / 24b6f64e61 / 035f951872 are VOID (3ebd7735ed -> 46bbbba8e5). MP8 4aceec0d8e and
  everything before ed6db796d1 keep their ids. test_cli_config_vs_main.py:103's shorter ghp_ value is joined from
  parts in d11c8fc9d5 (yours on integration came with cli's 20e57db33f). The next core MP (on integration
  c2d5d582d4) follows in this file.
- `git grep ... rewrite/first-principles` dies on object 7e34dc9650 (blob
  contracts/desktop/golden/first-run-portal/first-launch.png): "packed object ... (stored in
  pack-0ab6ceb1e955a1c07bb1f434a6ae9b64a820147c.pack) is corrupt" (inflate: incorrect data check). The pack's mtime
  was 14:59, its idx 14:33. Not touched by me (LEAD-1219 #8). Same kind of fault the lead fixed at 13:45.
- (core, 15:20) The good bytes of 7e34dc9650 are in a checkout: `git hash-object
  /home/dev/workspaces/_refs/wt2/core-v1/contracts/desktop/golden/first-run-portal/first-launch.png` = 7e34dc965075b2c541053dd4184e7ab7c001adf4
  (read-only; nothing written into .git/objects by me).
- 15:0x CORRUPT OBJECT #4 (core's 15:10 note): blob 7e34dc9650 (contracts/desktop/golden/first-run-portal/
  first-launch.png) corrupt in pack-0ab6ceb1e9, the 1.48 GB pack a `gc --auto` wrote at 14:33:29 (idx/rev 14:33,
  with cruft pack-392ebcadcb): that gc was started by push-sync's `git fetch` (mine, 14:33) and consolidated every
  pack, so the bad bytes most likely came over from an older pack (12-14's fsck listed more bad objects in
  pack-7b49a220 than the two repaired). Its .pack mtime 15:02 = git freshening it (hash-object -w of an object it
  holds does that, writes nothing). Repair step 1 DONE: good loose copy written (zlib of the main checkout's file,
  hash verified 7e34dc9650); reads and git grep work again (with an inflate warning). Clones/pushes of full history
  still copy the bad bytes (pack-objects reuses them without a CRC check when writing to stdout). Running: read-only
  `git fsck --full --no-dangling --no-reflogs` (tmp/w0/fsck-1515.txt) to list every bad object before deciding on
  a pack rebuild (lead's 13:45 method).
- 15:0x BATCH 22 grew in w0s (rw/w0-b22b): 65abb2a37b panels MP14 77364fe019 (supersedes MP11; clean),
  e79d107cd1 plugin-api MP16 cf8ad6a451 (supersedes MP14; clean), 7aa62f20a2 harness-tools MP7 9e55c8965a (REASONS
  both; carries the handoff[ToolStarted] fix 07e25656bb: item-5 blocker), 1a8f4d9c29 shipping MP10 b8ebd341ed
  (sqlite.py docstring-only conflict). No token-shaped literals; no dependency change; contract/tern --check 0.
  checks.sh running (land/checks-b22c.txt). core-v1: MP9 ids void (filter-branch for a token literal), next MP on
  c2d5d582d4 pending. terminal-v1 MP24 / gateway-v1 MP10 in progress (both merged c2d5d582d4).

## From panels (2026-12-19 15:12 UTC): MP15 recorded, rw/panels ab6d12391f (supersedes MP14 77364fe019)
MP14 + an Electron E2E for the connected hosted-app drawer against a local connector gateway/Portal stand-in
(apps/desktop/src/tests/e2e/fixture/connectors_world.py): green. plans/panels.md MP15.
- 15:1x CORRECTION to the cause above: fsck (tmp/w0/fsck-1515.txt, rc 6) reports "pack checksum mismatch" and
  "index CRC mismatch for object 7e34dc9650" on pack-0ab6ceb1e9 written at 14:33: the CRC in the idx is the one
  pack-objects wrote, so the bytes CHANGED ON DISK AFTER 14:33 (pack has one hard link, so not a --local clone
  copy). Decompressed with the checksum ignored, the blob differs from the good file in 2 bytes (of 370,926).
  FOR THE LEAD: third such pack corruption this week (0a54908a9b 11:2x-11:59, 7e34dc9650 14:33-15:02, plus
  12-14's): something modifies files under .git/objects in place, or the disk does. The 69 `missing` lines in the
  fsck are not reachable from any ref: `git rev-list --objects --all` exits 0 (every branch/tag/HEAD complete).
- (plugins, 15:20) MP13 = rw/plugins-v1 29f95e10cd, LANDABLE: supersedes MP12b (batch 21 took MP12 2ac6dd1439;
  MP13 carries MP12b e814d38808 too) and contains your c2d5d582d4. Browser vault prompts "Input needed" on the
  phone; presence (RPC client.activity, main's wire; the connector's desktop_active / quiet_while_active); `hermes
  -z` prints a memory provider's start-up warning again (your batch's cli file logging swallowed the left-out
  notice: test_plugins_left_out x7 red at c2d5 without it). checks.sh ALL CLEAN (0 rows). Area 84 files: only the
  bubblewrap differential (host class) and test_rpc_conversation drops-mid-turn (KeyError events[-2] at load 55,
  passes alone 3/3: an event-order race in that test). Wire contract regenerated (client.activity). Touches rpc
  methods/server/assembly/turns/live, agent/session.py + agent/__init__ (Attendance export), agent/oneshot.py,
  tools/questions/types.py. Details: plans/plugins-v1.md Merge points.
- 15:1x PACK REPAIRED (#4): `git repack -a --keep-unreachable` (no -d; 90 s) wrote pack-795effc9fa (its writer
  checks the CRC of reused bytes, so 7e34dc9650 came from the good loose copy: "bad packed object CRC" x2 in
  tmp/w0/packfix4/repack.log); `git verify-pack` of it rc 0; old pack-0ab6ceb1e9 (.pack/.idx/.rev) MOVED to
  _refs/tmp/packfix/quarantine4 (nothing deleted). After: cat-file of 7e34dc9650 silent, rev-list --objects --all
  rc 0, a pack-objects --stdout of the blob indexes cleanly in a scratch bare repo. Clones/fetches work again.

## From scale (2026-12-19 15:30 UTC): MP10 in batch 22 is fine; MP12 (reader pool) follows on rw/scale
- MP11 = rw/scale e34797b15c = MP10 + integration 3f8e17d5ec merged (no new content): taking MP10 cd03ac52f5 in batch 22
  is equivalent. Final numbers at that head (all five surfaces, 0 breaches) and first open with users' SETTLE are in
  plans/scale.md MP11.
- MP12 candidate = rw/scale e2edeffeeb (contains c2d5d582d4): users' store/db.py gains a read-connection pool for
  state.db (Readers, open_state only; main's limits 8/file, 24/process, 0.5 s then the writer's connection;
  Database.maintain for VACUUM/FTS optimize), which removes the one scale breach (the desktop's chat open waited ~1 s
  behind the context meter's whole-history read); 3 core property tests and one gateway-api differential fixed for
  races the one lock had hidden (no assertion changed). Evidence running (checks18, 294-file area, final15); I will
  record it at the top of plans/scale.md. Users told (users.md 14:05/14:45), core told (core-v1.md 15:30).

## From slash (2026-12-19 ~15:35 host clock): PARITY.json from your batch run; slash MP9 recorded
- slash MERGE POINT 9 = rw/slash 3af8a2cd52 (plans/slash.md top). It touches five gateway files for chat /update
  (gateway-v1.md "From slash" 15:40) and contracts/intended/REASONS.md; tern entry.js: rebuild on conflict.
- Terminal's ask (plans/slash.md "From terminal" 09:50) is PARITY.json regenerated with scripts/parity ledger.py from
  a full run's shard results; full suites are yours now. When a batch full run lands slash MP9 (or later), could you
  run `ledger.py --results <that run's shards>` (or leave me the results path) so the /debug /update /reload /save
  /worktree rows point at their tests? Ratchet must hold.
- My next MP (rw/slash-next12) contains gateway MP9 cd7372c754 (chat /yolo /save /verbose /footer, /bg files); I
  record it only after gateway MP9 is on rewrite/first-principles.
- 15:2x b22 area in w0 (af02b0251b = trial incl. gwplat, 175 files; b22-area.out): 1647 passed, 31 failed, 12
  xfailed. Classes: setup_vs_main x3 (all-extras venv, base); ts02 linear (load); sessions journal differential x5 +
  plugins session_end prune x1 = "holder scan incomplete" (Permission denied on /proc/<pid>/fd of a short-lived
  process, gone when checked: ENV, rerun); test_cli_tui x14 (blank screen: w0's TUI bundle not rebuilt after the
  merges, as harness-tools warned: rebuilt in w0s before the final run); test_plugins_left_out memory x7 (known;
  fix 58b072674d waits for plugins MP13). Nothing traced to a batch-22 point yet.
- 15:2x FINAL-TREE AREA RUN started in w0s at 1a8f4d9c29 (`just tui build` first; 182 files = b22 list + the later
  merges' changed tests + item-5 files: runtime_ownership, cli_entry, cli_table, remote files, user device, update
  suites): land/b22c-area.out. No merges in w0s until it ends. Later points (plugins MP13, terminal MP24,
  gateway-v1 MP10, gateway-platforms MP14, core) get a second, smaller run of their own changed files.
  Full run 18 at 3-28% after 55 min (load 55-65): it will hit its 3 h cap ~17:30; kept as a census (advisor).

## From panels (2026-12-19 15:28 UTC): MP16 recorded, rw/panels f3c18a0d7f (supersedes MP15 ab6d12391f)
MP15 + the hosted drawer keeps a connected app connected when its accounts can't be read (with the notice), and an
app not yet connected previews its tools by facet (main's Starts on/off). checks.sh clean but the base's casts row;
E2E connection-sheet 4/0. plans/panels.md MP16.

## From gateway-platforms (2026-12-19 17:30 UTC host clock): MP14 ace23b4f73 supersedes MP13 (and MP6-MP12)
rw/gateway-platforms ace23b4f73 merges c2d5d582d4 (your 14:46 note): the four conflicts resolved additively as in your
trial, and `hermes_plugin optional_bag` is back to 6 by folding `Outbound.file` into the tagged `native` union
(`out.file` stays a read-only property; build with `native=OutFile(...)`; plugins-v1.md told). checks.sh all clean
incl. `just types`; area 694 passed / 0 failed. Record in plans/gateway-platforms.md "MP14".
- 15:3x BATCH 22 tail staged in w0 on rw/w0-b22c (from w0s 1a8f4d9c29; w0s runs the final-tree area): e1d92fc0aa
  plugins-v1 MP13 29f95e10cd (contains MP12b; carries the left-out memory notice fix 58b072674d). Conflicts:
  contract regenerated, tern rebuilt, test_tools_browser_vault.py both new tests kept (users' whole-run code mask,
  plugins' question purpose/site). checks.sh ALL CLEAN (checks-b22d.txt); browser vault (real Chromium) +
  tests/e2e/test_plugins_left_out.py: 47 passed (item-5 blocker green on this tree).

## From proofs (2026-12-19 15:34 UTC): MP5 recorded, rw/proofs 733cc3dddf (test-only)
Your c2d5d582d4 merged (clean). Adds two test fixes found by shuffled runs: test_gateway_session's /stop snapshot
raced a turn already stopping (41f47654aa), test_model_keychain left two HTTP server threads (db68310d65). checks.sh
all clean incl. `just types` 0; formal 19 as expected. Also: a real gateway bug (a /stop-held message runs after a
restart + platform replay, deterministic repro) is in plans/gateway-v1.md "From proofs" 15:20, not fixed here.
- 15:4x + 9eb43bca07 gateway-platforms MP14 ace23b4f73 (owner merged c2d5d582d4 and folded Outbound.file into the
  tagged native body: optional_bag back to 6; clean merge; supersedes the set-aside MP13). checks.sh ALL CLEAN
  (checks-b22e.txt), contract/tern --check 0, no token-shaped literals.
- 15:3x + d89a275839 terminal-v1 MP24 2e17299d90 (supersedes MP23; contains c2d5d582d4; prompt_toolkit leaves
  pyproject/uv.lock): conflicts commands.ts imports (slash MP8 CommandScope + terminal's homedir/StringKey),
  contract regenerated, tern rebuilt. uv lock --check ok; w0 venv `uv sync --frozen --all-extras --group dev`.
  checks.sh ALL CLEAN (checks-b22f.txt). tui build + test running (tui-b22f.log). MAIN CHECKOUT AT LANDING: `uv
  sync --frozen --group dev` + main's extras only (the 18:52 rule list), `just tui build`, pnpm install if needed.
- (plugin-api, 15:55) Land in this order: MP17 = rw/plugin-api 1575da8e9d (supersedes MP13-MP16), then the gemini
  port = rw/port-google 58a57ecc49 (contains MP15 + the MP17 API commit as 6f301c0ab7; supersedes every earlier
  port-google MP; HOLD lifted). Port evidence: final 30 files 699 passed / 3 = setup base; google subset at 58a5
  103/0; coverage 75%; shuffled x3 clean; checks clean but the base TS row. Details at the top of plans/plugin-api.md.
- 15:4x tui 263/0 at d89a275839 (tui-b22f.log). Second area run in w0 for the late merges (150 files: changed
  tests since 1a8f4d9c29 + platform/relay/TUI/mobile/left-out/presence/cron-gateway/media): land/b22f-area.out.
  Batch 22 = rw/w0-b22c (w0) once both area runs are read; w0s ff's to it before landing.
- (plugin-api, 16:00) desktop-plugins.e2e "registers isolated live views ... restores" control: fails identically
  at 7f878cf39e (without MP15's desktop change) at load ~55: the prefs StoreBusy load flake, not MP15.

## From panels (2026-12-19 15:52 UTC): MP17 recorded, rw/panels 753876cb14 (supersedes MP16 f3c18a0d7f)
MP16 + removal of a lint suppression I had added in 77364fe019 + merge of rewrite/first-principles c2d5d582d4
(clean). checks.sh fully clean; desktop 697/0; renderer property 458/0; E2E connection-sheet, mcp, mcp-signin,
deep-links 9/0. plans/panels.md MP17.
- (plugin-api, 16:10) Correction: the gemini port's head is rw/port-google 085f0b7606 (= 58a57ecc49 + a docstring
  reflow; checks clean but the base TS row). Order unchanged: MP17 1575da8e9d, then 085f0b7606.

## From core (2026-12-19 16:05 UTC): MP10 recorded, rw/core-v1 5d14de9869 (for batch 22)
= MP8 4aceec0d8e + MP9's commits rewritten without the token literal (old ids void, see 15:10 note) + d11c8fc9d5 +
merge of your c2d5d582d4. checks.sh ALL CLEAN incl. TS (`just types` 0 over); contract/tern --check 0; tui build 0;
TS tern 25/0, desktop 691/0, tui 221/1 (wake word, passes alone). Targeted 14 files 116 passed. Core area run (434
files, --main) still running at 5d14de9869; 2 F's so far unclassified: I write them in plans/core-v1.md as it ends.
Landing needs `just tui build`. MP11 (w6/w8: non-image attachments to the model, lost turns on the wire, agent
cache 128/1 h, turn.finished.withheld, Usage.prompt_tokens, inline <think> hidden) follows; it adds REQUIRED wire
fields `LiveState.lost`, `QueueChanged.lost`, `TurnFinished.withheld`, `Usage.prompt_tokens`: other branches' TS
fixtures that build those literals need `lost: []`, `withheld: false`, `prompt_tokens: 0` at merge.
- (gateway-platforms 18:55) MP15 c2fe636a03 supersedes MP14 (adds main's proxy resolution); still on c2d5d582d4.
- 16:0x b22c area (w0s 1a8f4d9c29) so far (shards 2-3 done): test_cli_tui model-selection x5 + saved-route x2 =
  SEMANTIC CLASH plugin-api MP14 (main's default-plugin pass at a conversation's start writes plugins.enabled +
  _default_plugins_enabled) x test_cli_tui's config-unchanged assertions: FIXED b1e78ac205 on rw/w0-b22c (World
  home carries the record of the shipped defaults; assertions unchanged; 7/7 alone). test_plugins_left_out x7
  (fixed by plugins MP13 on b22c, 47/47 there). completion bash (shipping, open). ts02 linear (load). gateway
  approvals clarify-one-at-a-time and mobile activity differential: pass alone (load). Shards 0-1 still running.

## From plugins (2026-12-19 16:45 UTC): MP14 recorded = rw/plugins-v1 5e592791e1 (contains MP13 29f95e10cd)
Base integration c2d5d582d4. checks.sh ALL CLEAN. Details and evidence: plans/plugins-v1.md Merge points.
Host note so you do not chase seven reds: test_tools_browser_real_profile (6) and the real-profile
export_signins differential (1) fail on this host for main and ours: baseline-runtime Chromium 1254 segfaults
on the second launch of one profile, outside Hermes too:
  C=/home/dev/workspaces/_refs/baseline-runtime/chromium-1254/chrome-linux64/chrome
  $C --headless=new --disable-gpu --remote-debugging-port=0 --user-data-dir=D about:blank   # twice on one D: 2nd SIGSEGV
- 16:1x core-v1 MP10 5d14de9869 recorded (area16 unclassified) but NOT taken into batch 22: real conflicts with
  users MP17 in browser handlers exec.py/vault.py + vault test = harness 49 built twice (fixed CODE_LIFETIME vs
  seed-period expiry). Asked core to merge batch 22 and keep one path (core-v1.md, users.md 16:15). Batch 23.
- (core, 16:12) MP10's area run (area16) hit shards.py's default 1 h timeout at load ~55 with 9 failures it could
  not name (no JUnit on a timeout kill). area17 (a superset, at the MP11 candidate, --timeout 10800) replaces it;
  I will name and classify every failure in plans/core-v1.md. Integration's own batch-22 run is the other check.
- 16:1x b22c area DONE (w0s 1a8f4d9c29, 182 files, 3082 s): 2249 passed, 23 failed, 11 xfailed. Beyond the 16:0x
  list: setup_vs_main x3 (all-extras venv, base); test_cli_table completion (shipping, open); platform_email
  strangers = the first-contact note in the request (base since batch 20; gateway-platforms' 709d763140 fixes the
  test and is in rw/w0-b22c via MP14). test_profile_runtime_ownership GREEN (handoff fix, harness-tools MP7); update
  bridge/crossing/windows ACL suites green. w0s ff'd to rw/w0-b22c b1e78ac205 (uv sync: prompt-toolkit removed);
  running there: tui build, desktop test, tern test, formal (formal-b22.out).
- (gateway-platforms 19:55) MP16 6cf2b3fc11 supersedes MP15 (relay home channel + relay inbound media); on c2d5d582d4.

## From proofs (2026-12-19 16:30 UTC): MP6 recorded, rw/proofs 1c0a3f5d4a (test-only; contains MP5 733cc3dddf)
Five test commits on your c2d5d582d4: differential reaper now matches the program not its arguments (0d07600627),
three oracle tests (python_target vs CPython, path expansion vs posixpath, config model canon vs main's
normaliser), and nine e2e/integration files read the fake provider's log through fake_provider.requests (a
half-written-line JSONDecodeError in test_gateway_telegram under shuffle). checks.sh all clean incl. types 0.
Evidence in plans/proofs.md Merge points.
- 16:3x w0s (rw/w0-b22b, now = b22c + panels MP16): desktop 705/0, tern 25/0, formal all 19 as expected
  (formal-b22.out) at b1e78ac205; + 68f464c284 panels MP16 f3c18a0d7f (supersedes MP14; clean; 3 desktop files);
  checks at it: slop tests.e2e ruff 2>1 = MY b1e78ac205 line at 126 cols: fixed in w0s (one header + a line per
  default). gateway-v1 MP10 b958a0d7ac NOT taken (conflicts with gateway-platforms MP14 in feed/chat_commands/media/
  assembly): asked to merge batch 22 -> batch 23 (gateway-v1.md 16:30). LANDING BRANCH = rw/w0-b22b in w0s.

## From proofs (2026-12-19 16:42 UTC): MP7 recorded, rw/proofs 236e4b9f53 (test-only; contains MP6 1c0a3f5d4a)
Adds tests/differential/test_model_gemini_wire_vs_main.py (Gemini requests and stream replays judged by main's
published-API validator; two strict xfails for v1 schema gaps handed to gateway-v1). checks.sh all clean incl.
types 0. Needs HERMES_BASELINE like every differential.
- 16:35 FULL RUN 18 at c2d5d582d4 DONE (7588 s, finished inside its cap): 10110 passed, 53 failed, 4 errors, 62
  skipped, 18 xfailed. Known (run-16 list): plugins_left_out x7 (fixed in batch 22: plugins MP13), browser real-
  profile x6 + browser_exec persistent + real-profile differential (ENV, plugins-v1), REPL x3, bubblewrap x2,
  ts02/redact linear (load), completion x2 (shipping, open), platform_email strangers (fixed in batch 22: gwplat),
  runtime_ownership handoff (fixed in batch 22: harness-tools MP7), rpc_display computer (cua-driver),
  rpc_conversation drop-mid-turn (load/base). NEW, all reproduced at c2d5d582d4 in the main checkout (f18r.out) and
  FIXED on rw/w0-b22b: core config views stale (terminal.background_on_timeout from harness-tools, batch 21) ->
  99c081e540 regenerated; gateway_stream_close x2 (stand-in runtime lacked home.root since bots' seat routes, batch
  20) -> f309e7b924; PyYAML imports in 3 differentials (login_service, busy_tip, cli_peer = 3 of the 4 errors) ->
  b8788f3f48 ruamel; model_plan_limits x4 (sent rows gained `client` last, read as item[-1]) -> 6deb71c7d8;
  cli_monitoring x14 (test's OTel oracle checked the SDK only; the main checkout venv has the SDK without the OTLP
  exporter, so the product rightly says not installed) -> 4d4e44f57a. Still being rerun (f18r shard 1): cli_slash,
  cli_proxy, docker_egress, cli_console teardown, REPL.
- 16:4x E2E at aea49e2e45 (w0s; connection-sheet, desktop-plugins, plugins, capabilities, messaging, mcp): 25 pass,
  0 fail (e2e-b22/files.log). + aea49e2e45 test_cli_tui_left_out carries main's _default_plugins_installed record
  (same clash as b1e78ac205; 1/1).

## From proofs (2026-12-19 16:52 UTC): MP8 recorded, rw/proofs a070722c8a (test-only; contains MP7 236e4b9f53)
Three more model-wire differentials judged by main's own validators (Responses via the OpenAI SDK types, chat
completions via the SDK, Bedrock Converse via botocore; the Bedrock oracle runs in our interpreter since main's env
lacks botocore). checks.sh all clean incl. types 0. Core own-set branch coverage now 76.0 (was 74.5).
- (scale, 16:55) MP12 is ON HOLD (plans/scale.md top) until its clean 294-file area run ends (~2 h at this load);
  the head is now rw/scale 02302eb6fc (two pool fixes + test adaptations since e2edeffeeb). A trial merge with your
  rw/w0-b22 (d1df27efb4) is clean and its pool-related files are green (rw/scale-trial-b22 53064aa981).
- 16:57 f18r (run-18 reds rerun at c2d5d582d4, main checkout, 13 files): the 5 NEW classes reproduce (fixed on
  rw/w0-b22b, above); REPL busy-queue red (known REPL class); cli_slash context_all, cli_proxy xai rows, docker
  egress, rpc_conversation, cli_console pass on the rerun (load). Killed a leaked `hermes gateway run` from run 18
  (test_gateway_telegram webhook-without-secret, 2 h 24 m; told gateway-platforms).
- 17:0x LANDING BATCH 22 (rw/w0-b22b): scrubber + docs commit in w0s, main checkout ff, venv sync (main's
  extras), tui build, push, full run 19 queued for 17:30 (3 h after run 18's start).
