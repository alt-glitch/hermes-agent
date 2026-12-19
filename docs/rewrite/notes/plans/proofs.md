# proofs: the operator's proof standard measured per package, the weakest raised, lifecycle models

Worker: proofs. Worktree `/home/dev/workspaces/_refs/wt2/proofs`, branch `rw/proofs` (from rewrite/first-principles
at 87288d4c0f). Wrapper `/home/dev/workspaces/_refs/wt2/proofs.sh`. Scratch `/home/dev/workspaces/_refs/tmp/proofs/`.

## Progress (bars: done/total; updated 2026-12-19 16:45 UTC)
```
formal models (4 asked)        [##########] 4/4 + GatewayRestartGap_Next5 (fails as expected); 19/19 at 733cc3dddf
replays >=5 per package (13)   [##########] 13/13
coverage >= 75% own-set (13)   [####------] CORE 76.0 (2706/3562) = cov core at tmp/proofs/at-0d07600627 (74.5) plus
                               the new core oracle tests measured at head (src identical to 0d07600627; supp/core,
                               combined 16:50). agent 76.2, rpc 75.2 (mp5), cron 82.8 (mp4) pass. Below: gateway 73.2,
                               model 72.4 (mp5; + gemini/responses/chat/bedrock oracles not yet measured), kanban
                               65.0, plugins 64.3 (mp5), tools 63.2*, services 46.4*, slash 44.7* (* mp4 with leak).
                               Own-set undercounts code tested through another surface (core/profiles via test_cli_*).
shuffled x3 (13 pkgs, 39 runs) [###-------] s1 clean: cron, kanban, model, slash, store (mp5), rpc (mp3). Blocked by
                               non-order failures: core (redact linear-cost, load), services (setup differential:
                               extra installed), plugins (bubblewrap probe, host I/O): overall.md 15:54. s2/s3 queued.
raise weakest / test bugs      [########--] 16 test races/harness bugs fixed (Round 4); 1 redact bug fixed
merge points                   [#########-] MP1-MP4 landed; MP5 733cc3dddf (15:34), MP6 1c0a3f5d4a (16:30), MP7 236e4b9f53 (16:42), MP8 a070722c8a (16:52) recorded
```
Method change (11:50): shuffles are per-file (pytest-randomly style: file order and test order inside a file
shuffled, module fixtures kept), not one global shuffle; and runs strip BENCH_CWD/BENCH_HOME (12:25).
Host (19-12): the wall clock steps back ~0.9 s every 30 s (use time.monotonic across processes); ext4 journal
D-state stalls under load. NEVER `git stash` in a worktree (shared stash list; see Round 4 16:0x).

## Round 4 (2026-12-19, from 08:40 UTC, after the weekly limit + host reboot; integration still d2b7a2f0f0)
- runs-wt7 (worktree ~c1a86fd8c9, sigterm + fixed hook; load 100-160, live tree): rpc 75.2 (2805/3730), core 75.6
  (2571/3402), agent 76.0 (2904/3820). Not the verdict: re-measuring on the frozen copy at a quiet host (runs-mp3b).
- [x] aef62aa52b shuffled rpc s2 (mp3 c1a86fd8c9) failed TestTurnClaims.late_stop (FlakyFailure): test race, a turn
  already stopping (interrupting send, input taken back) ended between the rule's read and check. Repro 4/200
  (tmp/proofs/t20), 0/200 after late_stop waits for it. Only late_stop waits (T9 window kept for the other rules).
- [x] 040b0d8e45 formal GatewayRestartGap_Next5.cfg (gateway's cron fix): fail as expected; told gateway-v1.
  formal/run.sh at 040b0d8e45: 19 models as expected (tmp/proofs/formal4.log).
- runs-mp3 (old, c1a86fd8c9, load ~110): agent s1/s2 errors = main's pm workers left (host, 15-12 sync hang); agent s2
  test_a_compaction_and_each_session_end_reach_the_provider_as_in_main FAILED (diff at on_session_end rows): passes
  alone at 09:10 (12 passed); recheck in runs-mp3b shuf agent 2. core s1-s3 never finished (limit). Moved to runs-mp3-old.
- 09:00 mp3 frozen copy moved to aef62aa52b; sets-mp3 regenerated; queue (jobs-mp3b.txt, runs-mp3b, 5 at a time):
  cov agent/core/rpc, shuf core/rpc/agent x3, then cov of the 10 other packages with the fixed method (their
  figures predate the sigterm/hook fixes). Restart: `cd tmp/proofs; JOBS=jobs-mp3b.txt RUNS=runs-mp3b
  SETS=$PWD/sets-mp3 TREE=$PWD/mp3 setsid nohup bash bin/queue5.sh 5 &` (skips jobs with a run.log).
  Totals: `RUNS=runs-mp3b TREE=$PWD/mp3 bash bin/covreport.sh PKG 0`.
- checks.sh on the worktree: tmp/proofs/checks7.log.
- checks.sh at aef62aa52b (checks7.log): ty/ruff/boundaries/patterns clean, slop 0 rose, type counts 0 over,
  typecheck/lint/fmt-check 0; `just types` 3 rows over = integration head's own (renderer casts 45>42, record 15>11,
  jsonParse 9>8: panels/desktop, LEAD-1219 item 3), not mine.
- MP3 candidate = 040b0d8e45 (frozen copy mp3). Full suite queued 09:1x via full-suite.sh (out full/mp3.out, homes
  full/mp3). After it, bin/fullcov3.sh runs the whole suite under coverage on mp3 (fullcov3/perpkg.txt): the
  whole-suite per-package figure next to own-set.
- [x] f5d9a1482f redact idempotence (secret-file mode; counterexample from shuffled core s2 on mp1) pinned + fixed.
  Linear-cost failures in core shuffles = load (every unit linear across 16k/64k/256k; ratios 2.6-6.6 at load 55).
  Told core-v1. Lands in MP4 (after mp3).
- Queue extended: shuffles x3 for the other 10 packages on mp3 (jobs-mp3b.txt lines 23-52).
- runs-mp3b so far: cov rpc 75.3 (2808/3730), core 75.6 (2572/3402), agent 76.0 (2903/3820): all three PASS on
  the frozen copy. shuf rpc s1: 1054 passed, 0 left. shuf rpc s2: 1 F = voice take stopped before any block was read
  (test race) -> fixed e5174264f5 (stand-in mic FAKE_MICROPHONE_SPOKE; told terminal-v1). cov core: 1 F
  test_core_session_in_main (main's resume printed nothing under load; passes alone 34 s) -> f2eb2327aa makes it
  print main's stderr next time. cov agent: 1 E = main's package worker still in `uv sync` at teardown (twice,
  load 70-85) -> 25a6d4b584 differential conftest stops it.
- 10:1x integration moved to 25c222ef28 (211 commits): merged -> 71d3552c0b (MP3, see Merge points). Old mp3 full
  suite + fullcov3 waiters cancelled before they started; mp1 worktree removed; mp4 = 71d3552c0b frozen (uv sync,
  just install, tui build). Full suite + then whole-suite coverage (bin/fullcov4.sh -> fullcov4/perpkg.txt) queued.
- 10:3x QUEUE MOVED TO mp4 (the verdict tree = MP3 71d3552c0b): mp3's queue stopped (its 5 running runs finish into
  runs-mp3b). jobs-mp4.txt: cov of the 10 other packages, then shuffles s1-s3 of all 13, then cov agent/core/rpc.
  Restart: `cd tmp/proofs; JOBS=jobs-mp4.txt RUNS=runs-mp4 SETS=$PWD/sets-mp4 TREE=$PWD/mp4 setsid nohup bash
  bin/queue5.sh 5 &`. Totals: `RUNS=runs-mp4 TREE=$PWD/mp4 bash bin/covreport.sh PKG 0`; missed:
  `python3 bin/missed.py runs-mp4/cov-PKG-0/cov.json 25`.
- mp3b shuffled agent s1/s2 (040b0d8e45): each 1 F + 1 E. E = main's launcher/package worker/uv sync left on the
  home -> 83fa0fc7f7 conftest stops whatever runs from main's trees on the test's homes (generalises 25a6d4b584).
  F = compaction [picture-on-the-compacting-turn] in both: NOT order, temp-dir LENGTH (repro TMPDIR of 19 chars;
  main names a kept picture upload_<8>.png, ours keeps red.png, the 260-char focus cut fell inside main's name) ->
  e97a88995b picture named as long as main's; passes at 3 lengths. 76bfab27ab: that assertion shows a line diff.
  The 15-12 memory-provider compaction failure (agent s2, old mp3) did not recur and passes at 4 temp lengths.
- 11:50 shuffle plugin changed (tmp/proofs/plug/shuffle_plugin.py; old one .global): files in a random order and
  the tests of each file shuffled among themselves (pytest-randomly's way). The global shuffle rebuilt module-scoped
  fixtures at every file switch: core shuffles were at 17-34% after 1.5-3 h (5 h timeout). Killed mp3b core s1-s3
  (failures mapped from order.txt: test_core_session_in_main x2, linear-cost x5 = load; told core-v1).
- 12:2x HARNESS BUG FOUND (mine, and in other workers' side wrappers): run_one2.sh and mp*.sh put BENCH_CWD (and
  BENCH_HOME) in the tests' environment; b.sh then started `main` with the measured tree as cwd and main's package
  manager built its home venv from the REWRITE ("main" imported our hermes: render differential ImportError 'Layout'
  from pm; takeover "main's gateway never came up"; session-in-main resume printed nothing). Fixed: both pass
  `env -u BENCH_CWD -u BENCH_HOME` after the wrapper (runs started after ~12:25 and the mp4 full suite are clean).
  render, takeover, session-in-main pass on mp4 with the fix. Told the lead (overall.md, 12:38). Every earlier
  "host" classification of a differential failure in my runs is suspect; the mp4 shuffles re-judge them.
- 12:3x HOST CLOCK: the wall clock steps back ~0.9 s every 30 s (measured). test_model_recovery_vs_main's retry gaps
  used time.time() across processes -> 4-6 cases failed per run. Moved to time.monotonic() (failing_provider records
  "mono"; the waits recorder writes monotonic): rerun t27/recovery2.log.
- 7daa3ad918 recovery differential on monotonic intervals: green (t27/recovery2.log).
- 12:5x SHARED REPO: a packed blob (0a54908a9b, a desktop golden png) is corrupt; worktree add failed. Wrote the good
  content (every checkout's file hashes to it) as a loose object; told the lead (overall.md 12:57). fsck running:
  tmp/proofs/fsck.log.
- 12:5x mp5 = frozen 7daa3ad918 (all test fixes so far). Shuffle queue (per-file shuffle, no env leak) moved there:
  jobs-mp5.txt = shuffles s1-s3 x 13 packages, then cov rpc/core/agent. Restart: `cd tmp/proofs;
  JOBS=jobs-mp5.txt RUNS=runs-mp5 SETS=$PWD/sets-mp5 TREE=$PWD/mp5 setsid nohup bash bin/queue5.sh 5 &`.
  mp4 keeps the MP3 full suite (waiting for a slot) and its cov runs (runs-mp4: kanban 64.3, model 72.5,
  gateway 72.9; cli/plugins/services/slash/tools/store running). Some mp4 shuffles started before its queue was
  stopped; they are valid evidence for 71d3552c0b.
- 14:0x bubblewrap differential on mp5 alone: 3 F + 2 E = "Tool 'terminal' does not exist" (the bwrap probe passed
  its 5 s timeout) and two `bwrap --unshare-user --ro-bind / / true` probes left running. The probe takes 0.01 s on
  an idle shell; at that moment 8 processes of other workers sat in D state on the ext4 journal
  (jbd2_log_wait_commit, up to 25 min). Host I/O, not code. Same for the 14-12 "bubblewrap (host)" rows.
- test_telemetry_vs_main: flaky (one case per run, a different one; passed on the 3rd run); handed to telemetry.md.
- mp5 cov agent: 2 F. handoff[ToolStarted] = BASE (integration.md 1618: harness-tools MP3 regression, fails alone).
  test_agent_cron_session_vs_main: main answered with a provider failure instead of its refusal once; passes alone
  (load). cov rpc: 1069 passed, clean. cov core: 1 F linear-cost (load). shuf cron s1 (mp5): 157 passed, clean.
- gateway_session held-message invariant failure (mp4 cov gateway) handed to gateway-v1 (14:02).
- 41f47654aa gateway session test: stop_chat snapshot raced a turn already stopping (logged trace, redirect mode);
  fixed like aef62aa52b. Seeds 1 and 6 still fail chats_run_in_arrival_order (4/4 uninstrumented, 0/9
  instrumented): handed to gateway-v1 with the command (15:17). t30/ has the seed loop and instrumenter.
  Red/green for 41f47654aa (scratch, explicit schedule: boot redirect, burst p0 a 2, stop_chat p0 a, held
  invariant; 15 tries each): parent 6/15 fail, fix 0/15.
- 16:2x mp5 s1 triage: rpc s1 clean (1069 passed). core s1: only redact linear-cost x6 (load, core-v1). gateway s1:
  test_gateway_session (fixed by gateway after 7daa3ad918), pause[queue] (load, seen before), telegram redirect =
  TEST RACE: JSONDecodeError reading the fake provider's log mid-append -> ea60e5a43a (9 files use
  fake_provider.requests; 95 passed). tools s1: browser_real_profile x6 + browser_exec persistent + real-profile
  differential = HOST (Chromium 1254 segfaults on a profile's 2nd launch, integration.md 16:45; red alone too,
  t36.log); docker x2 pass alone (load); ts02 linear (load). Other plain read_text().splitlines() log readers
  (failing_provider.requests, test_cli_tui:148, setup_first_reply, platform tests) are not polled live: left.
- 16:3x 1c0a3f5d4a model-section canon vs main (core config layers); b95d47dcee Gemini wire vs main's published-API
  validator (1500 transcripts; 2 v1 schema gaps = strict xfails, handed to gateway-v1 16:34). robust_order in cov
  gateway: "b/2 never ran" after 20 s under coverage at load 60 (Hypothesis FlakyFailure: passed on rerun): load.
- 16:4x cov gateway (mp5) api_runs[done]: ours had `runtime`, main's retained record had none at that poll (main's
  own record shape race under load; passes 16/16 alone at head, t38.log). Not ours; not chased.
- 16:5x model oracles: 2c89465d68 Responses (SDK), 4571c94271 chat (SDK), a070722c8a Bedrock (botocore), all via main's
  tests/fakes/providers validators (anthropic_messages needs the anthropic SDK: in neither env; vertex needs OAuth
  routing: skipped). d9ebe84552 effort picker: offered levels send distinct requests on 24 routes; fallback
  providers offer no-op levels -> gateway-v1 16:56. Core own-set 76.0 with supplement (supp/, see Progress).
- 16:1x NEW FROZEN COPY tmp/proofs/at-0d07600627 (= MP5 + reaper fix; integration c2d5d582d4 merged). mp5 queue
  stopped (its running s1 cli/core/gateway/rpc/tools finish into runs-mp5). Queue jobs-at0d.txt -> runs-at0d: cov
  core/rpc/model/gateway/agent, shuf agent 1, s2+s3 x 13, then cov of the other 8. Restart: `cd tmp/proofs;
  JOBS=jobs-at0d.txt RUNS=runs-at0d SETS=$PWD/sets-at0d TREE=$PWD/at-0d07600627 setsid nohup bash bin/queue5.sh 5 &`.
  Triage: `bash bin/tri.sh runs-at0d`.
- 0d07600627 differential reaper matches the program (exe + script/module), not arguments: a rewrite process naming
  main's checkout in its args was reaped (scratch proof passed = leak hidden); now its teardown fails. main's
  leftovers still stopped (36 passed, t33.log).
- 15:20 REAL BUG (gateway, deterministic; ALREADY FIXED on integration c2d5d582d4 by gateway f99dbee564/2bdc52473f): a /stop-held message runs after a restart + platform replay in
  interrupt/redirect/steer modes (the resend is admitted as a new input, sessions.py:449, not adopted as the held
  orphan). Repro t31/test_held_survives_restart.py (9/12 fail). Handed to gateway-v1 (their resend/request ids).
- db68310d65 model keychain test's token endpoint shut down (shuffled model s1 left 2 serve_forever threads).
  NEVER `git stash` here: the stash list is shared by every worktree; a no-op stash + pop applied rw/plugins-v1's
  stash@{0} to my tree (conflict, restored with checkout; their stash kept intact).
- mp5 s1 so far clean: cron, kanban, model (after db68310d65 no thread), slash, store. plugins s1: bubblewrap = host
  I/O; services s1: setup differential x3 (env: our venv has the stt extra) + test_services_update_bridge
  (main's update ending on this tree: see below).
- 09:15 harness: bin/run_one2.sh now sets TMPDIR=/tmp/pf-MODE-SET-SEED (deleted after the run) instead of
  runs/.../tmp: the long scratch path pushed tests' AF_UNIX sockets past 108 bytes (gateway notify socket, cli
  uninstall stale socket: "env" failures in every earlier shuffled run). Runs started before 09:15 keep the old path.
  (Never edit a running bash script in place: swap a new file in with mv; old copy bin/run_one2.sh.bak.)

## Round 3 (2026-12-15, from 01:15 UTC): raise agent/core/rpc to 75% own-set branches; finish shuffles
- Re-measure on the worktree (sets-wt5, runs-wt5, jobs-wt5.txt; TREE=worktree): cov agent/core/rpc started 01:25.
  Note: worktree edits landed during those runs (routing, census); the final per-package figure is re-measured.
- [x] 8ce7250db3 model: routing.is_local = main's is_local_endpoint (Compose names, Tailscale 100.64/10,
  host.docker.internal; main 8c3935ebe8, 6513138f26): those routes had the 120 s read timeout, not 1800 s.
  model_options._local_pin's duplicate rule removed. test_model_local_endpoint_vs_main.py red before, green after.
- [x] 0714516e9a census: install snapshot fields = main's (provider aliases, local model, prepare_ahead, language;
  core.i18n.profile_language: HERMES_LANGUAGE wins when set). test_agent_census_vs_main.py red before.
  Platform count handed to the lead (overall.md "From proofs" 02:10). Regression set for i18n/metrics running.
- runs-wt5 (worktree, before the new tests): core 72.6 (2470/3402), rpc 73.4 (10 display tests failed under
  coverage at load ~95, pass alone), agent 73.2 (2595/3544; 2 teardown errors = leftovers). Fast loop:
  bin/addcov.sh PKG TESTS adds a test's arcs to the runs-wt5 data. core.i18n's figure is stale (edited mid-run).
- [x] 89eb9bf767 test_core_off_default_vs_main (vocabulary + 100 configs; replay 061c589a01 red both halves).
- [x] 73d1d4a9bc test_core_redact_shapes_vs_main (64 shapes; replays 57f284e700, 99507568f4 red). core -> 75.0.
- [x] 706eb2657b test_agent_checkpoints_size_cap (replay 81bf0e9588 red: flattened to [1,1]).
- [x] 9a43332a43 test_agent_checkpoints_hostile_input (replay 255f59de18: file half red; commit half defence in depth).
- [x] 58f11d445f titles: mojibake restored as main (d9563b9213, 485b8eecd2, b503831e58); differential red before.
  agent after checkpoints tests: 74.4 (2637/3544); + titles + coding workspace: 74.9 (2677/3572).
- [x] c6c0e39732 test_agent_coding_workspace_vs_main (70 marker projects, equal). GAP noted: main's snapshot adds git
  branch/status/recent commits in a repo (agent/coding_context.py:538, workspace_git hardening); ours prints
  "Status: unavailable" (src/hermes/agent/prompt/coding.py render). Feature gap for the agent owner.
- [x] a841cacf8a /btw fallback transcript dropped a multimodal message's text (fork.render); fixed + differential red before.
- Fresh cov runs core+rpc started 02:26 (runs-wt6, sets-wt6) after the core/rpc tests landed; agent fresh run
  after it. Titles regression set: t10-titles.log.
- Shuffle triage so far (mp1 = bd4c883ee1): agent s2 6E = main's pm workers left (host, lead item 11);
  tools s1 = Chromium did not start / ts02 timing at load ~95 (load); plugins s2 = bubblewrap (host) + browser
  setup (load); core s1 rc=139 = CPython segfault inside Hypothesis drawing (test_core_config_migrations) at
  load 85: interpreter/host, rerun pending; gateway s1 7F: pause[queue]/takeover/render = main's gateway hung
  (host), LINE capabilities = network 403 (env), lifecycle notify socket passes alone (load); cli s1: repl
  start-modern passes alone (load), vault = base, uninstall stale socket = AF_UNIX path too long under the
  scratch TMPDIR (env, fails alone too), 3E = main's leftovers at teardown (host).
- 02:45 merged rewrite/first-principles d2b7a2f0f0 -> 22020e3eea; just install; fresh cov agent/core/rpc
  (runs-wt6, sets-wt6: agent 106, core 75, rpc 103 files) started 02:47; checks.sh (checks6.log): clean but
  slop tests.differential ruff 21>13 = 8 rows of mine (fixed in the next commit; slop --check clean after);
  the 9 new test files pass on the merged tree; formal/run.sh running (formal3.log).

- 03:2x runs-wt6 (merged 22020e3eea, old hook, no sigterm): core 75.2 (2559/3402) PASSES; rpc 74.1
  (2763/3730); agent running. formal/run.sh on 22020e3eea: 19 models as expected (formal3.log).
- MEASUREMENT FIXES (03:3x), both in my tooling, not the product:
  1. A child a test stops with SIGTERM (every rpc/gateway server fixture) never saved its coverage:
     rpc/transport/media.py measured 0 lines though test_rpc_transports streams media through it (56 lines
     with coverage's run:sigterm). bin/run_one2.sh + bin/queue5.sh write `sigterm = True`.
  2. The .pth hook copied COVERAGE_PROCESS_START into a child's os.environ; the private-display worker
     refuses any environment but its own (screen/worker.py:182), so all 10 test_rpc_display tests failed
     under coverage in every cov run (they pass without it). Hook now sets the variable only for
     coverage.process_startup() and removes it again (copy of the old one: tmp/proofs/zz_proofs_coverage.pth.v2).
  runs-wt7 (sigterm + fixed hook, same tree and sets as wt6) started for rpc, core, agent: the figures to record.
- 03:2x killed (not results, dirs deleted): runs-wt4/shuf-store-1..3 (the worktree had been merged under them;
  at load 150-280 they were at 13-27% after 2 h, each at a different test: slow, not a hang) and the old-method
  runs-wt6/cov-agent-0. Store x3 shuffles need a quieter host: requeue on the MP commit.
- 03:24 STOPPED the mp1 shuffle queue (queue4 pids, load 280; running ones finish). Restart:
  `cd tmp/proofs; JOBS=jobs-shuf-mp1.txt RUNS=runs-mp1 SETS=$PWD/sets-mp1 TREE=$PWD/mp1 setsid bash bin/queue5.sh 5`
  (queue5 counts run_one and run_one2). Better: move mp1 to the MP commit and shuffle agent/core/rpc x3 there.
- c1a86fd8c9 e2e title test (Session.title over HTTP, mojibake replies); red when setup.py drops source=.
- foreign.py (agent, 0/72 own) is driven by tests/integration/test_rpc_foreign.py (rpc set) and
  test_foreign_vs_main.py (imports no hermes package: `none` set). Left as is: no set reassignment.
- Model/CLI-fallback regression for routing.is_local at HEAD running: tmp/proofs/t13-model.log.

## Merge points
- **MP8 RECORDED (2026-12-19 16:52 UTC): rw/proofs a070722c8a** = MP7 236e4b9f53 + three test-only oracle differentials
  on the model wires, each judged by main's own validator: 2c89465d68 Responses (OpenAI SDK ResponseCreateParams,
  1200 transcripts, 6 backends), 4571c94271 chat completions (SDK streaming CompletionCreateParams, 1000, 4
  routes), a070722c8a Bedrock Converse (botocore ParamValidator + Converse rules, >500 bodies). Integration still
  c2d5d582d4. Evidence: checks.sh ALL CLEAN incl. `just types` 0 (checks15.log); the four model oracle files 5
  passed 2 xfailed (supp/model.log, run under coverage); red mutants in each commit body.
  Known at c2d5d582d4, not mine: test_core_config_views cv3 x2 (views.py stale for terminal.background_on_timeout;
  integration fixed it on rw/w0-b22b, integration.md 1986).
- **MP7 RECORDED (2026-12-19 16:42 UTC): rw/proofs 236e4b9f53** = MP6 1c0a3f5d4a + b95d47dcee + 236e4b9f53 (test-only;
  integration still c2d5d582d4). tests/differential/test_model_gemini_wire_vs_main.py: 1500 generated transcripts
  and 400 streamed-and-replayed conversations judged by main's published-API validator (2 passed), plus 2 strict
  xfails for v1 schema shapes the wire still sends (handed to gateway-v1 16:34; they XPASS-fail when fixed).
  Evidence: checks.sh ALL CLEAN incl. `just types` 0 (checks14.log); the file 2 passed 2 xfailed; mutants in the
  commit bodies (red and surviving both listed). Full suite: integration's batch.
- **MP6 RECORDED (2026-12-19 16:30 UTC host clock): rw/proofs 1c0a3f5d4a** = MP5 733cc3dddf + five test-only commits
  (integration still c2d5d582d4, nothing to merge): 0d07600627 differential reaper matches the program, not its
  arguments (a rewrite leak naming main's checkout was hidden; proof in commit body); 292782bbd9 python_target vs
  CPython (generated argv); c2a89c6a4f expand_vars/expand_user vs posixpath; ea60e5a43a nine e2e/integration files
  read the fake model's log via fake_provider.requests (half-written line race, seen in shuffled gateway s1);
  1c0a3f5d4a config model-section canon vs main's _normalize_root_model_keys (4000 trees + warnings).
  Evidence: checks.sh ALL CLEAN incl. `just types` 0 (checks12.log); new files 5 passed (t37.log); the nine log
  reader files 95 passed (t35.log); differential conftest via 4 differentials 36 passed (t33.log); mutants red for
  each new oracle (commit bodies). Formal unchanged since MP5 (19/19). Full suite: integration's batch.
- **MP5 RECORDED (2026-12-19 15:34 UTC): rw/proofs 733cc3dddf** = merge of rewrite/first-principles c2d5d582d4 (283
  commits; MP3 and MP4 had landed; no conflict) + 41f47654aa (gateway session test: /stop snapshot waits for a
  stopping turn) + db68310d65 (model keychain test stops its token endpoint). Test-only.
  Checks at 733cc3dddf: checks.sh ALL CLEAN incl. `just types` 0 (checks11.log); formal/run.sh 19 models as
  expected (formal6.log); keychain + turn-claim files: 8 passed, rc 0 (t32-mp5.log); test_gateway_session seeds 3
  and 1: 6 passed each (t32-gs-*.log; seed 1 failed at 7daa3ad918, fixed by gateway's f99dbee564/2bdc52473f that
  came in with this merge). Full suite: integration's batch.
- **MP4 RECORDED (2026-12-19 13:18 UTC): rw/proofs 7daa3ad918** = MP3 + test-only fixes for races and harness traps
  every worker's runs hit: voice Stop waits for voice (e5174264f5); differential conftest stops whatever runs from
  main's trees on a test's homes (83fa0fc7f7); compaction differential line diff + picture named as long as main's
  (76bfab27ab, e97a88995b); kanban create options one at a time vs main (138e8e4e5e, 24 cases); model recovery
  intervals on the monotonic clock (7daa3ad918). rewrite/first-principles still 25c222ef28 (merged in MP3).
  Checks at 7daa3ad918: checks.sh (checks10.log) clean except `just types` 3 rows = integration's own (as MP3).
  Touched files: voice terminal, rpc conversation, compaction, oneshot, kanban create, session-in-main, render,
  takeover differentials: all passed (t29-mp4.log); model recovery + e2e recovery passed (t27/recovery2.log).
  Full suite: integration's batch (LEAD-1219 item 11: workers no longer run full suites).
- **MP3 RECORDED (2026-12-19 10:27 UTC): rw/proofs 71d3552c0b** = merge of rewrite/first-principles 25c222ef28
  (one conflict, agent/setup.py `_title`: integration's `environ` + my `source=text`). Adds since MP2:
  model routing.is_local = main's (8ce7250db3); census install fields (0714516e9a); titles mojibake restored
  (58f11d445f, c1a86fd8c9); /btw multimodal text (a841cacf8a); differentials: core off-default, redact shapes, coding
  workspace, census, local endpoint, titles; checkpoints size-cap + hostile-input tests; turn-claim late-Stop race
  fixed in the test (aef62aa52b); formal GatewayRestartGap_Next5 (040b0d8e45); redact idempotence (f5d9a1482f);
  session-in-main diagnostics (f2eb2327aa); differential conftest stops main's package worker (25a6d4b584).
  Checks at 71d3552c0b: checks.sh (tmp/proofs/checks9.log) ty/ruff/boundaries/patterns clean, slop 0 rose, type
  counts 0 over, typecheck/lint/fmt-check 0; `just types` 3 rows over = integration's own (renderer casts 45>42,
  record 15>11, jsonParse 9>8; LEAD-1219 item 3, panels/desktop). formal/run.sh: 19 models as expected
  (formal5.log). Targeted: my 13 changed test files, 0 failed (t25.log). Frozen mp3 (040b0d8e45, same product code
  but the redact fix): cov agent 76.0, core 75.6, rpc 75.3 branches; shuffled rpc s1 1054 passed, nothing left.
  Full suite: integration's batch (LEAD-1219 item 11; my queued waiter on mp4 was stopped by the lead at 14:10Z).
- **MP2 RECORDED (2026-12-15 01:10 UTC): rw/proofs 3c5331ce1c** = MP1 + the store follow-up (refused link is
  an ordinary open error, one plain CLI line; operator's linked store tightened as main's registry does).
  rewrite/first-principles had not moved. checks.sh at 3c5331ce1c clean (tmp/proofs/checks5.log); store own set
  + test_store_owner_only + session_holders + session_maintenance: 516 run, 0 failed (t7/store.log, rc=0).
  The change is store/db.py + its test only; MP1's full-suite classification stands for the rest.
- **MP1 RECORDED (2026-12-15 00:40 UTC): rw/proofs 56abc49123** (rewrite/first-principles b7ff34b396 merged in,
  nothing newer). What it adds: formal models held_queue, background_process, delegation_child, gateway_restart
  (+INVARIANTS rows); held-queue fixes (taken steers held, orphans' holds kept, recover per orphan); kanban: 11
  parity fixes, 2 generative differentials vs main, workspace-cleanup property test + the bug it found
  (394e8fe13b), verbs differential clock mask (50af0bf2d2); store: state.db/-wal/-shm owner-only + planted links
  refused (56abc49123), attachments test; model vertex test; replays (kanban 5, model 5, rpc 5, store 1).
  Checks: checks.sh at 56abc49123 clean (slop 0 rose, type rows 0 over, typecheck/lint/fmt-check 0;
  tmp/proofs/checks4.log). formal/run.sh: 19 models as expected (formal/ unchanged since bd4c883ee1).
  Full suite (full-suite.sh, tmp/proofs/full/mp1b) on bd4c883ee1 = this branch before the second merge and the
  kanban/store commits: 8833 passed, 13 failed, 10 errors in 3818 s at load ~60. Every one classified:
  host sync(2) hang (main's pm/gateway hung or left running: all 10 errors, takeover, render, session_in_main);
  env (setup differential x3: faster_whisper in our venv, told services-setup); base (vault differential,
  gateway_session Hypothesis = gateway-v1's, fixed on their branch); fixed here since (kanban workspace cleanup,
  394e8fe13b); load (rpc_code_mode stop, tools_mcp lazy server, gateway_robust_fleet, repl[secret]: all 6 pass
  alone at 56abc49123, t6). Area suites at 56abc49123: store area set 937 -> 930 passed (2F/5E main's side hung
  in sync), kanban area + verbs differential 98 passed, test_store_owner_only 6 passed.
- 23:50: rw/proofs merged rewrite/first-principles again -> e2a67b2200; restore.py takes integration's 4e7a7c249d
  (the same sync(2) fix, concurrent fsyncs, faster than my serial bd4c883ee1). Also 50af0bf2d2 (verbs differential
  clock mask). checks.sh on e2a67b2200: running (tmp/proofs/checks3.log). MP1 will be recorded at e2a67b2200 with
  the full suite from bd4c883ee1 (same proofs content, older base) once it finishes.
- MP1 candidate (not recorded until its full suite finishes): rw/proofs at bd4c883ee1 = merge of
  rewrite/first-principles (88515afed6, clean) + the backup import fix. Frozen copy tmp/proofs/mp1 moved there
  22:45. Its first full run had in fact taken a slot at 22:32 on the old tree (92604c0533), so moving the tree
  and building the TUI under it made that run invalid: stopped (one shard is stuck in the host sync hang). Rerun
  on bd4c883ee1 with the TUI built: slot 2 from 23:04, out tmp/proofs/full/mp1b.out, homes full/mp1b. mp1 frozen.
  checks.sh at bd4c883ee1 (22:50): ty/ruff/boundaries/patterns clean, slop 0 rose, type counts 0 over, just
  typecheck/lint/fmt-check exit 0. formal/run.sh: running (tmp/proofs/formal2.log). Area suites: backup roundtrip
  11 passed (hung before the fix); earlier at 92604c0533: rpc stop/turn claim/e2e, kanban sets + differentials,
  model vertex, store attachments green.

## Task (from the overall lead's kickoff, 2026-12-14)
Bar per package of src/hermes: five of main's real fix commits replayed (old behaviour put back, a test goes red);
branch coverage of the package under its own tests >= 75%; three shuffled single-process runs, nothing failing,
nothing left running; formal models (TLA+, formal/) for critical state machines.

## Checklist
- [ ] 1. Measure every package of src/hermes against the bar now (table below): replays (from existing evidence
      in other plans + own), branch coverage under own tests, 3 shuffled runs.
- [ ] 2. Raise the weakest packages with behaviour tests and replays (no implementation-coupled unit tests, no
      patching the project's own code, no sleeps).
  - kanban (weakest: own-prefix branch cov 42.6%, wide set 56.4%, no replays recorded):
    - [x] b2d272314b property test: workspace release on archive (real kanban.db, move_task) + diagnostics on a
          finished card (CLI, incl. a board main left). Replays RED: b8a149cf48, 37e89a7abe, 695d53981f,
          9405cd0812, 5829fe1378 (tmp/proofs/replay/kanban-*.diff|log). Not red (defence in depth, other layer
          guards): 0e21933114 alone, symlink check alone.
    - [x] cd8156b7fe generative differential `kanban diagnostics --json` vs main; found + fixed 9 findings' wording
          and the card order (main: insertion order).
    - [x] after-coverage on the worktree: 61.3 -> 65.4 branches (runs-wt2); shuffled 22/33/44/55/66 clean (runs-wt2,
          runs-wt3): 0 failed, nothing left running. Kanban again on mp1 in the shuffle queue.
  - kanban (again, 23:55): [x] 394e8fe13b the workspace-cleanup property test found a counterexample in a
    shuffled mp1 run: archiving a card whose scratch folder holds an archived parent's folder (child still working)
    removed the parent's folder. cleanup._live counts waited-on parents; counterexample pinned as @example; red
    before, green after; kanban area + verbs differential 98 passed.
  - store (00:20): [x] 56abc49123 state.db, -wal, -shm owner-only (main 1916cb249d; ours were 0644 under umask 022, every
    conversation readable by other local users); planted/dangling links refused with ELOOP (main 924004b1d7,
    bdc2e44140); the operator's own link followed and left alone (main #145075). tests/integration/
    test_store_owner_only.py: 5 red before, 6 green after. Store area set 937: 930 passed, 2F/5E = main's side
    hung in the host sync (t5/store-area.log). Told core-v1, users.
    [x] 3c5331ce1c follow-up: a refused link is store.db.UnsafeLink (an sqlite3.OperationalError), so the CLI
    answers one plain line (it printed a traceback); the operator's linked store is tightened to 0600 as main's
    registry does (main probed: 0644 target read 600); unwritable folder / another user's file open as before.
    7 tests. Store own set + checks.sh at 3c5331ce1c running (tmp/proofs/t7/store.log, checks5.log): then MP2.
  - model: [x] 8a8f28568e vertex rotation test; 5 replays red.
  - rpc: [x] 5 replays red (existing tests; no new code).
- [x] 3. Formal model: held message queue -> `formal/held_queue` (503e35ab5e). Found 2 gaps in Live at 87288d4c0f,
      reproduced red on real code, fixed (taken steers held via Claim.taken; holds write keeps un-adopted orphans'
      holds; recover pops per orphan). Each test red when its half is undone (tmp/proofs/replay/heldq-m{1,2}.*).
- [x] 4. Formal model: background process value -> `formal/background_process` (643a3d474c). New passes; 3 main
      designs fail (b730652c3b overwrite, 7550800d8b invented exit, silent recover_from_checkpoint).
- [x] 5. Formal model: delegation child states -> `formal/delegation_child` (4db1e1b49e). New passes; main before
      92ede4c93e fails StoppedBeforeStartNeverRuns; 2 model-only variants. Also run.sh: TLC 1.8 temporal wording.
      StoppedBeforeStartNeverRuns has no real-code test: a call's task count is capped by max_concurrent_children,
      which is also its pool size, so a child is Queued only for the milliseconds before the pool starts it
      (tried 20:10: "Too many tasks" refusal). Guarded by design (children registered under the lock at dispatch).
- [x] 6. Formal model: gateway restart -> `formal/gateway_restart` (b9dd3af9f8). FAILS for the tree: cron runs and
      background delegations not counted by Runtime.work (reproduced on a real gateway:
      tmp/proofs/restart-cron-repro.diff, red), app-server sends not gated at the verdict. Handed to gateway-v1
      ("From proofs" in plans/gateway-v1.md). INVARIANTS.md rows 84d6224ae1.
- [ ] 7. Merge rewrite/first-principles before each merge point; checks.sh + area suites; record merge point.

## Verdict table (STALE, 2026-12-15 00:50 UTC; the 19-12 figures are in Progress; own set, branches only)
| pkg | replays >= 5 | own-set branch cov | shuffled x3 (mp1 unless noted) | verdict |
|---|---|---|---|---|
| agent | yes (agent.md) | 73.1 [82.9] | snap s1 clean; mp1 s2: 461 passed, 6 teardown errors = host sync leftovers | cov 1.9 short |
| cli | yes (cli-v1.md) | 56.2 [65.9] (copied-source runs remapped) | snap s1 env-only failures; mp1 queued | BELOW |
| core | yes (core.md) | 73.2 [82.0] (v2, children counted) | snap s1 running when stopped; mp1 queued | cov 1.8 short; yaml counterexample -> core-v1 |
| cron | yes (cron.md) | 81.1 [87.7] | mp1 s1 clean | cov passes; s2/s3 queued |
| gateway | yes (gateway-v1.md, bots.md) | 71.9 [81.9] lower bound; v2 running | snap s1: base/env/host only | short |
| kanban | yes (proofs) | 65.4 [78.1] | 5 clean on wt; mp1 s1 found a real bug (fixed 394e8fe13b) | BELOW |
| model | yes (proofs) | 69.0 [79.9] | snap s1 clean; mp1 s1 clean (816 passed) | BELOW |
| plugins | yes (plugins-v1.md) | 63.8 [75.2] | mp1 s1: 335 passed; 3F/8E = browser setup timeouts at load ~95, bubblewrap host/env, AF_UNIX; recheck test_plugins_bubblewrap doctor rows | BELOW |
| rpc | yes (proofs) | 74.2 [84.8] | snap s1 clean; mp1 s1 clean (975 passed) | cov 0.8 short |
| services | yes (shipping.md) | 50.7 [61.9] (mp1) | mp1 s1-s3: setup differential env/timing only, 0 left | BELOW |
| slash | yes (slash.md) | 45.5 [59.1]; wide 64.3 [75.2] | snap s1 clean; mp1 s1: 2 teardown errors = host sync hang | BELOW |
| store | yes (core5 + proofs) | 54.2 [67.2]; wide 78.6 [88.0] (mp1, 132 files) | s1-s3 queued on the worktree at 56abc49123 (runs-wt4) | own BELOW, wide passes |
| tools | yes (tools.md) | 62.4 [72.4] | snap s1 clean; mp1 queued | BELOW |
Own-set figures undercount surface-tested code (see the second-pass notes and overall.md "From proofs" 23:40).

## Measurement table (snapshot 87288d4c0f unless marked; updated as runs finish)
Coverage = coverage.py branch measurement of `hermes.<pkg>` in the pytest process and every Python child, under
the package's own tests (file prefix; `platform` -> gateway; else the most-imported package). Shown as
branches-only % / coverage.py's combined % (its headline figure with --branch). Bar: 75%.
Replays = main fix commits put back in the rewrite with a test going red; evidence named.
*lower bound: measured before 20:35, when the coverage hook started only in children that kept the test's
environment; differential tests that run `hermes` in a clean environment were not counted. From 20:35 the hook
reads the setting from the nearest ancestor (runs-v2, runs-wt2, runs-b2 use it).

| pkg | replays red (>=5) | cov own tests: branch / combined | shuffled x3 | notes |
|---|---|---|---|---|
| agent | 5: plans/agent.md step 4 (c1b4b62a49 ...; _refs/tmp/agent2/r4/replay) | 73.1 / 82.9 | pending | 461 passed |
| cli | 5: plans/cli-v1.md 19:30 (9a7feb56b3, ebd3434ee9, adee619279, #14676, #121230) | 36.7 / 48.6 (lower bound*) ; re-run v2 queued | pending | |
| core | 5: plans/core.md R4 MP1 (5a75ee30e4, 9a4c2892b6, 714013c493, b1e452e566, 770108ef16; _refs/tmp/core5/replay) | 72.6 / 81.5 (lower bound*) | pending | |
| cron | 5: plans/cron.md item 3 (a7702ffd76, 480722fe98, c84ef16384, 0c05be59f7, 3996bf7b3c) | 81.1 / 87.7 | pending | 152 passed |
| gateway | >5: plans/gateway-v1.md (718e4e2e7e, 1314b4b541, e3b8b6d32c, 51ca575994...), bots.md 5/5 + 6/6 | 71.9 / 81.9 (lower bound*) | pending | 7 failed under coverage incl. a real Hypothesis counterexample (test_gateway_session, seed in gateway-v1 "From proofs"); restart-when-idle gap handed to gateway-v1 |
| kanban | 5 (proofs): b8a149cf48, 37e89a7abe, 695d53981f, 9405cd0812, 5829fe1378 | before 61.3 / 74.7 (snap, runs-b2); after 65.4 / 78.1 (wt cd8156b7fe, runs-wt2; the create differential adds more) | 5 clean runs on the worktree (runs-wt2 22/33, runs-wt3 44/55; 66 running): 0 failed, 0 processes, 0 threads left | 2 differentials vs main added; 11 parity fixes |
| model | 5 (proofs): 027f587ea4, 6a99766424, f31621bf0a, b085de8e3c, 913b910434 (tmp/proofs/replay/model-*) | 69.0 / 79.9 | pending | 815 passed |
| plugins | >5: plans/plugin-api.md, plugins-v1.md (17d55a2032, 3b6b0e24e4, 33f3d96b99, b3946bb032, 0631710ae4 ...) | 63.8 / 75.2 | pending | 4 failed under coverage (bubblewrap differential x3, plugin slash in terminal UI): recheck in shuffled runs |
| rpc | 5 (proofs): 01c3262c4e, 34f2ce4cbd, 26f5606838, 0d9b67236a, 6d50abc580 (tmp/proofs/replay/rpc-*) | 74.2 / 84.8 | pending | 967 passed; + 2 own gaps fixed (formal/held_queue) |
| services | 10: plans/shipping.md (update 5, uninstall 5) | run 1 hung 77 min: `hermes import hand.zip` (test_a_hand_zipped_hermes_fold...) stuck in D state, kernel wait `request_wait_answer` (FUSE); killed; v2 queued | pending | host issue, see Log 20:30 |
| slash | 5: plans/slash.md session 5 | 45.5 / 59.1 (v2: children counted) - BELOW | pending | below the bar under its own tests; terminal-UI probes vs main found /steer and /insights differences + a /queue hang: handed to slash ("From proofs" in plans/slash.md) |
| store | 5: core5/replay s1 41eaac0771, s2 033c9f1baa, s3 5e0384bcda, s5 15b0786ecf (s4 10403e9e52 GREEN) + proofs 08946095d0 | 54.2 / 67.2 (v2) - BELOW | pending | 0% own-test coverage: approval_history, kanban_graph, routes; <20%: delegations, pets, room_files, kanban_transfer, profile_moves (tested only under other packages' names) |
| tools | >10: plans/tools.md (tools5/replay/results.txt), codemode.md 5, cli-migrate 3 | 62.5 / 72.3 (lower bound*); re-run v2 queued | pending | 1 failed under coverage (linear-time test) |

### Second pass on the merge-point copy (tmp/proofs/mp1 at bd4c883ee1, TUI bundle built), from 22:55
- Why: the snapshot had no `just tui build`, so ~12 terminal-UI tests failed there for that reason alone (cli,
  plugins); services could not be measured (the import hang, now fixed). Every remaining run goes on mp1.
- Two sets per package: own (prefix, else most-imported; as above) and wide = own + every test file that
  imports the package directly (`sets-mp1/<pkg>-wide.txt`). Many packages' behaviours are tested under the user
  surface's name (store's ledger under agent, pet studio under tools, approval history under cli), so "own" alone
  undercounts. Both are reported; the verdict uses branches-only.
- Queues (detached, `bin/queue4.sh`, at most 6-7 runs at once on a 24-core host at load ~32):
  jobs-mp1.txt (services cov + 3 shuffles), jobs-wide.txt (8 wide coverage runs), jobs-shuf-mp1.txt (36 shuffled
  runs, 12 packages x seeds 1-3). Bars: `bash tmp/proofs/bin/bars.sh`. Results in tmp/proofs/runs-mp1/.
- Shuffled triage of the snapshot's seed-1 runs (no order-dependent rewrite failure found):
  cli 13F/6E = terminal UI missing (env), AF_UNIX path too long (scratch path length, env), vault differential
  and slash differentials (also in file order: base), retention dry-run (clock minute boundary between sides),
  profile clone (main's pm worker hung in sync: host). gateway 8F/1E = Hypothesis counterexample (base, handed
  to gateway), pause differential [interrupt] (main's side answered late: load), LINE 403 (network), takeover/
  render (main's gateway could not start: host sync hang), AF_UNIX (env). plugins 3F = bubblewrap trust anchors
  (host), AF_UNIX, terminal UI missing.
- services shuffled seed 1 on mp1: 312 passed, 3 failed = test_services_setup_vs_main [existing-quick,
  first-blank-walk, first-blank-finish]: "Speech-to-Text (Local Whisper) ✓" vs main's "not installed": this
  worktree's venv has faster_whisper (the stt-whisper extra), main's environment and the main checkout's venv do not.
  Environment, not code; the differential assumes both sides have the same optional packages. Told services-setup.
- Results on mp1 so far: slash wide (24 files) 64.3 / 75.2 (branches / combined); cron shuffled s1 clean;
  services s1-s3: 3/4/5 failed, all in the setup differential (env + timing, told services-setup) and one
  kanban verbs clock-minute flake (fixed in the test, 50af0bf2d2); nothing left running.
- Finding about the measure itself: the project tests most behaviour through a surface (rpc `commands.run`, the
  CLI, the gateway), so a module is usually covered by tests named after another package. slash's automations
  (12.5% in its wide set) is driven end to end by tests/integration/test_cron_blueprints.py through rpc; store's
  delegation ledger by test_agent_delegation_delivery; store.approval_history by test_cli_approval_suggestions.
  So own/wide figures are lower bounds. A whole-suite coverage run (every package at once, every Python child)
  is armed to start through the host queue right after the MP1 full suite: bin/fullcov.sh -> fullcov/perpkg.txt.


## Measurement setup (scratch /home/dev/workspaces/_refs/tmp/proofs)
- Frozen snapshot worktree `snap` (detached at 87288d4c0f, own venv + node_modules) so commits here do not move
  the measured tree. `.pth` hook in snap's venv starts coverage in every Python child when COVERAGE_PROCESS_START
  is set (covlib = coverage 7.18.0 in scratch). Remove snap with `git worktree remove` when done.
- Sets: `bin/sets.py` -> `sets/<pkg>.txt`: file prefix names the package (`platform` -> gateway), else the
  package the file imports most; `none` (pm/, packaging, compat, shards: import no src/hermes package) left out.
- `bin/queue.sh 5` (detached, setsid) runs `jobs.txt` through `bin/run_one.sh MODE PKG SEED` (cov: branch
  coverage of hermes.PKG incl. subprocesses; shuf: seeded shuffle + leak checks). Results `runs/<mode>-<pkg>-<seed>/`
  (run.log, junit.xml, rc, procs-left.txt, threads.txt, docker-diff.txt, git-diff.txt). `bin/progress.sh` = bars.
  `bin/covreport.sh PKG [N]` combines and prints totals. A job with `rc` is skipped on re-run of queue.sh.

## Next (for whoever resumes this plan; updated 2026-12-19 16:45 UTC)
1. Triage `bash tmp/proofs/bin/tri.sh runs-at0d` (cov core/rpc/model/gateway/agent first, then s2/s3 x 13, then
   cov of the other 8). Map shuffle failures with order.txt (bin/replay via plug/order_plugin.py). Known non-order
   failures: see overall.md 15:54; do not chase them.
2. Record MP7 = rw/proofs head after merging rewrite/first-principles if it moved: checks.sh, formal if formal/ or
   merged product code changed, touched files. No full suite.
3. Coverage: core is the cheapest (proc.py/platform.py/fs.py/log.py parsers: oracle tests like 292782bbd9);
   model then gateway. Ask the lead (overall.md) whether own-set or whole-suite attribution is the bar.
4. Cleanup when done: `git worktree remove --force` tmp/proofs/mp4, mp5, at-0d07600627; runs-* raw coverage data;
   zz_proofs_coverage.pth in the frozen copies only (never in wt2/proofs).

## Log
- 18:20 worktree made; plan created; measurement queue started 18:24 (51 jobs, 5 at a time).
- 18:50 held_queue model + fix committed 503e35ab5e.
- 19:00-19:15 background_process, delegation_child, gateway_restart models; INVARIANTS rows; handoff to gateway-v1.
- 19:55 checks.sh clean on 8a8f28568e; formal/run.sh 19 models as expected (128 s). Frozen copy tmp/proofs/mp1
  at 8a8f28568e; full suite queued (full-suite.sh, homes tmp/proofs/full/mp1, out full/mp1.out).
  Measurement queue: old xargs queue stopped 20:00 (jobs kept running); bin/queue2.sh 4 starts the rest.
- 20:35 coverage hook reads COVERAGE_PROCESS_START from the nearest ancestor (clean-env children counted).
  kanban before (snap, new hook, runs-b2): 61.3 / 74.7; after (wt, runs-wt2): 65.4 / 78.1.
- 20:40 b1a97e3818 store attachments test (08946095d0 red); 33c342ffe2 create differential (+2 parity fixes).
- 20:50 kanban shuffled seed 11 on the worktree: 1 error = the run's leak check: main's pm workers left by my
  create differential (fresh main home per example). Fixed 92604c0533 (3 homes per module, main's helpers stopped).
  HOST NOTE: main's `pm/worker.py` processes hang in D state (uninterruptible IO) for an hour+, unkillable, also
  from other workers' tests (/tmp/pytest-of-dev/...): any test whose leak check sees them fails at teardown.
  Fresh kanban shuffles 44/55/66 on 92604c0533 -> runs-wt3.
- 20:30 HOST NOTE 2: processes hang in D state on `request_wait_answer` (a FUSE wait; WSLg's /mnt/wslg/doc is
  the only overlay/FUSE-backed mount visible): main's pm workers (10+, from many workers' tests) and the services
  run's `hermes import`. Any test whose leak check meets them fails at teardown (seen: 2 slash differentials, 3
  bubblewrap differentials). Lead: worth a host check; not a code bug in the rewrite as far as proofs can tell.
- 20:50 slash probes vs main (not committed) handed to slash.
- Replay evidence per plan (rough: main SHAs cited near "replay"): agent, cron, core(audit-measure), store (core.md),
  gateway (bots, gateway-v1, gateway), plugins (plugin-api, plugins-v1, ports), slash, tools (codemode, tools),
  cli (cli-v1 4 + cli-migrate 3), rpc 4, model 4; services 0 (shipping 5 touch services/update), kanban 0.
  Next: kanban is weakest (own-prefix branch cov 42.6%, no replays) -> raise it first.

## From gateway (2026-12-14 ~20:40 UTC): your two gateway notes
- test_gateway_session seed 221489006623585875148046723546042124661: passes at rw/gateway-v1-next 3dcea6c1a4 (the
  chat side of the held queue, harness 33, plus the teardown releasing held messages with /queue and a new
  held-waits invariant). Re-check after my MP5 lands.
- restart when idle vs cron runs / delegations / admissions (your 19:10 note): accepted, next on my list.

## From integration (W0, 2026-12-14 22:55 UTC): restore fsync, take the integration's version when you merge
Integration batch 15 carries 4e7a7c249d (same fix as your bd4c883ee1, made before I saw yours): restore.stage fsyncs
the staged files 32 at a time after staging. Measured on a 3,000-file home at load ~32: serial per-file fsync (your
version) 30-38 s, the pooled one 1.9-2.8 s, no flush 1.2 s. When you merge rewrite/first-principles, resolve
restore.py to the integration's side.

## From gateway (W5, 2026-12-15 00:35 UTC): restart when idle now waits for running cron jobs
Your 19:10 item 1 (cron half) and item 2 (cron half) are on rw/gateway-v1-next5 7a6612746b: `Host.work` names each
running cron job of every served profile (`cron(job=<id>)`, from `hermes.cron.scheduler.Inflight`, start to last
write); a run past main's allowance (max(cron.inflight_max_minutes or 30 min, 2 x interval), 69266ecb42) is not
waited for; the idle verdict stops the profile's scheduler from claiming more. Your repro test is in
tests/integration/test_gateway_restart_when_idle.py (red before). f1a3d0688c: a run counts from its claim and the
verdict closes cron claims before its last read (tests/integration/test_cron_restart_claims.py). I have not run
formal/gateway_restart against it (not in my tree): please do. Not yet: background delegations and refusing
app-server `turn.send` after the verdict. Lands with my MP6.
- (integration 02:15) your merge point landed in batch 18: rewrite/first-principles = d2b7a2f0f0 (pushed). Merge it before your next merge point.
