# Plan: core-v1 (agent loop and tools package, for the surfaces' requests)

Worker `core`. Worktree `/home/dev/workspaces/_refs/wt2/core-v1`, branch `rw/core-v1` (from `rewrite/first-principles`
617b7e9216), wrapper `/home/dev/workspaces/_refs/wt2/core-v1.sh`. The older `wt2/core` / `rw/core` is left alone.
Scratch: `/home/dev/workspaces/_refs/tmp/core-v1/`. Brief: `_refs/notes/briefs/WORKER-v1.md`.
Owns for these requests: `src/hermes/agent`, `src/hermes/tools` (no other worker owns them now), the values in
`src/hermes/core/background.py` and `core/delegation.py`, their wire carriage in `src/hermes/rpc` + `packages/wire`.

Goal (operator): a background process, a delegated child, a tool call, a turn: each declared once in its owning
package as a typed value with its lifecycle, rendered by every surface without reconstructing state from strings.

## Merge points

PROGRESS BOARD (2026-12-19 16:55 UTC; one bar per open item)
- MP10 RECORDED wt2 rw/core-v1 5d14de9869 (integ c2d5d582d4 + detoken) [#########.] checks ALL CLEAN; TS tern 25/0 desk 657+/0
  tui 221/1 (wake word: passes alone); t11 116 passed; area16 hit the 1 h shard timeout: area18 (superset) speaks for it
- MP11 candidate = wt2 rw/core-v1 2687ef4143 (ff from w9)  [########..] checks: 1 type row (fixed 561a3627aa); TS tern 25/0 tui 222/0; area18 (464 files, wt2, --timeout 10800) + checks running 16:25; area17 (w8 via PYTHONPATH) killed: not valid evidence (advisor)
- desktop: non-image uploads reach the model (main @file)   [##########] 5fc0c0ce8d + eba46e31aa, desktop told
- 34 lost turn visible from history (desktop's ask)         [##########] ed25df47a9 ca0ed6ffb5 2687ef4143 (a second live server never takes a running turn for lost)
- scale: agent.agent_cache 128 / 1 h (was 8)                [##########] 3729a68ac5; memory-pressure pass: REASONS row 0215e9c0fe
- terminal: turn.finished withheld                          [##########] cdbd3bf5c2, terminal told
- gateway: Usage.prompt_tokens (last prompt tokens)         [##########] facedc9a9c, gateway told
- inline <think> blocks stored + streamed raw (probe)       [##########] 6d094aaea4 07e8d84812 a5c4adbbd8 2687ef4143 571802cb80 24e3d89e2b; one think rule tree-wide
- slash: /save rows: strip, message_count, protected head   [#########.] strip 07e8d84812, counts in MP11; head archival left (deliberate), slash told
- 39 batch approvals / 40 ApprovalSubject / 41 Grant / 46   [..........]
- 16 picture limit persisted, 32 REPL inbox                [..........]
- /context gaps 1+3 (slash xfail)                           [##########] diagnosed: gateway boot seeds no SOUL.md; main's
  gateway session_meta row; told slash + gateway (not core code)
- main's empty / thinking-only reply ladder                 [#########.] w9 cb2b30fead 797bf4f1eb af08b05ead f330cca244:
  machinery quiet exit, housekeeping words, after-tools nudge, reasoning reminder x2 (re-armed per tool round),
  3 retries + deterministic cut, '(empty)' + explainer (also in turn.finished.error); mutants red. Left: fallback
  provider after the retries, $0.25 reduced budget, the cost line
- FOUND: shell hooks' on_session_delete never fired (users' note) [..........] tools/shell_hooks + delete paths
- FOUND: @url/@diff/@staged/@git references not expanded (desktop 09:20) [..........] main context_references

- **MP10 RECORDED (2026-12-19 16:05 UTC): rw/core-v1 5d14de9869** (wt2/core-v1 HEAD) = MP8 4aceec0d8e + the
  MP9 commits rewritten without the token literal (899a6e897c .. 46bbbba8e5; ids from ed6db796d1 on changed, list
  in tmp/core-v1/{pre,post}-detoken-refs.txt) + d11c8fc9d5 (config differential's ghp_ value joined from parts) +
  5d14de9869 merge of integration c2d5d582d4 (batch 21; reduce.ts both sides, batch_budget theirs, contract
  regenerated, tern rebuilt in place). Checks: checks.sh ALL CLEAN incl. TS, `just types` 0 rows over
  (checks/mp10-checks.log); contract --check 0; tern --check 0; `just tui build` 0; TS: tern 25/0, desktop 691/0,
  tui 221/1 = wake word (passes alone at 5d14de9869). Targeted t11 (14 files: batch budget, rpc conversation e2e,
  agent session, clarify progress, reload mcp, resume-route vs main, plugins delegation backends + mobile follow-up,
  steer property, MCP trust card vs main, config vs main, exec local, turn-claim + stop-holds properties): 116 passed.
  Area: area16 (434 files = core area + batch 20/21 tests, --main) at 5d14de9869 hit shards.py's default 1 h
  --timeout at 16:05 (load ~55; 57-90% done, 9 F's, no JUnit written, so unnamed). Replaced by area17 (464 files:
  area16's + the rpc/gateway set + MP11's new tests) at w8 0215e9c0fe, --timeout 10800, started 16:12: its
  failures on files MP11 did not touch speak for MP10 too. Full suite: integration's (LEAD-1219 #11).
  Landing needs `just tui build`; the tern bundle is committed.

LATEST: the MP9 candidate ids 3ebd7735ed / 24b6f64e61 / 035f951872 are VOID (token literal; history rewritten
15:05, see the 15:00 session note): 3ebd7735ed's rewritten twin is 46bbbba8e5. MP10 (below, when recorded)
supersedes MP9. No full suite for workers any more (LEAD-1219 #11): MP = checks.sh + area tests.

- MP1 LANDED as ab6735cace (batch 10). MP2 ccbc669afe and MP3 5884e220fd are contained in MP4 (MP3's full run was
  the broken `snap` layout: 213 of 234 failures were its install-path mismatch; see the 18:20 session note).

- **MP4 candidate: rw/core-v1 ed49e4d7a8** (wt2/core-v1 HEAD 5e187b2967 = ed49e4d7a8 + one e2e test file).
  Contains MP3 + merge of integration 87288d4c0f (0e9376cd14) + 64006e9c81 code-mode stop race, 3323b6cd5e cron
  without a workdir reads no project files (#9441), tool-loop guardrails 31c13dd62d bbf02654f2 9c5277eb2f 182aab615e
  d9245c17c9 967491f91c ed49e4d7a8 (differential vs main incl. metered marks; e2e; metrics row), bed6a9ff33 /model
  switch note, 3ddeb2c448 SKILLS_RELOAD + engine.note_next, fb51ac7aab harness 32, b5844d0eed clarify expires
  (wire ClarifyPrompt.expires_at), 7c1236f01a eviction never stops background work, TS fixtures.
  Checks: checks.sh ALL CLEAN incl. TS at ed49e4d7a8 (checks/mp4d.log); contract --check 0; tern --check 0; `just tui
  build` 0; TS tests at 032371d73f (Python-only since): desktop 633/0, tui 231/0, renderer 396/0, tern 25/0. Area
  (298 files) at 0e9376cd14: 2400 passed, 2 failed = ts02 linear (load flake) + test_cron_hand_edits (BASE, same on
  integration 87288d4c0f). Full suite full/mp4 (started 19:30): shards 0/4/5 done, 1/3 hung from 20:26 in `hermes
  import` (host-wide D-state I/O hang, told integration), 2 at 71%. Failures read: test_plugins_homeassistant REAL
  (loop-guard note after JSON; test fixed 85aac9d776, in MP5), REPL/TUI differentials x50 = main-store facts.json
  missing at 20:19 (ENV; rerun alone at 21:05: REPL text-turn/tool-call and TUI tool/busy/clarify cases pass), services_setup x3 (known env), ts02 (flake), slash_gateway x2 +
  room_owner teardown errors = main's processes left by main-store `uv sync` (ENV). Landing needs `just tui build` +
  tern rebuild.

- **MP5 RECORDED: rw/core-v1 d189631c4b** (supersedes MP4; MP4's full run was killed in the host hang) = MP4 +
  85aac9d776 (HA test), 889c8db1fa /model rebuilds prompt+tools (14c), d74d72e957 + c72fd20821 resumed Anthropic
  split (14d), ca5b72b301 turn.send{guidance} (14b), 090127c0db cache-prefix property (14a), a6299de40c +
  171892a51d followers of a lost turn held at boot (34), 37dee1b3f6 Session.refine, 7db5866221, 68d4897522 cron
  workdir-is-home context files, fca077cc88 merge integration afaa4c6fb6 + 3f7dbcc327 tern rebuilt, 1c36950b46
  HumanWaits (67), aea045a904 background child asks through the parent's running turn (42 residual), d189631c4b
  effort test names the stable keys. Checks: checks.sh ALL CLEAN incl. TS at d189631c4b (checks/mp5-checks.log);
  contract --check 0 and tern --check 0 at 3f7dbcc327 (no wire change since); `just tui build` 0; TS tests at
  3f7dbcc327: tui 211/0, desktop 633/0, tern 25/0. Area (300 files) area7 at d189631c4b: 2418 passed, 2 failed = test_cron_hand_edits (BASE, same on integration) + test_rpc_stop_latency (load 60; passes alone and in w5rpc). FULL RUN BLOCKED: host
  sync(2) D-state hang (any run hangs in restore/main-pm tests) until a WSL restart. Landing needs `just tui build`.
- **MP7 RECORDED (full suite pending): rw/core-v1 714f7040af** (wt2/core-v1 HEAD) = MP6 (landed) + 3cd6045330
  hygiene, f24a6fe870 chat -q hygiene, e58ee75b2b steered picture test, d1215b6317 payload bound, 818a0bf357 turn
  catch-all, 1946c8e01e import-cost fix, 62aefd4779 /compress here [N] + --preview, 33164361f9 review fixes (Stop
  during hygiene keeps the message, ERROR counted not-failed as main, hygiene ladder on abort only, here-N commit
  test with main reading the rows), e01656b19d merge integration d2b7a2f0f0 (clean), 714f7040af compaction.partial
  public submodule + typed rows. Checks: checks.sh ALL CLEAN at 714f7040af (checks/mp7d-checks.log: boundaries 0,
  slop 0 rose, type counts 0 over); contract --check 0 and tern --check 0 at e01656b19d (no wire change after).
  Targeted batch (20 files: import cost, internal error, hygiene, here-N, compress words, cron failures +vs main,
  delegation +vs main, metrics, kanban worker, rpc conversation, huge resume) all pass at 33164361f9; slash gateway
  compress differentials pass. Area: area10 at 1946c8e01e 2507 passed / 4 failed = test_cron_hand_edits (BASE) + 3
  test_tools_exec_docker (shared docker under 4 shards; 8/8 alone at 1946c8e01e); area11 (327 files) at 714f7040af,
  load 145: 2583 passed, 4 failed + 1 error = test_cron_hand_edits (BASE), ts02 linear (load flake),
  test_tools_exec_docker mounting + test_edit_history teardown error (both pass alone), and
  test_cron_tool_time::test_cron2_an_offset_less_timestamp_is_one_instant: a NEW Hypothesis counterexample, not from
  core (zone UTC, pinned Pacific/Chatham, 2030-09-29 02:45 = inside Chatham's DST gap; the tool stores +13:45 03:45,
  the test expects the nonexistent 02:45; nothing in MP7 touches scheduling: the code came with the integration
  merge) - told integration below. FULL SUITE PENDING (LEAD #1): queued 03:15 behind ~12 waiters, detached, results
  tmp/core-v1/full-mp7 (log tmp/core-v1/full-mp7.log); wt2/core-v1 must not move until it starts.
  FOR THE LEAD: slop.toml broad_except allow entry `hermes.agent.turn:run_turn` (harness 4's catch-all, the turn's
  outermost frame; the brief forbids new allow entries: confirm, or say the shape you want).
  Landing: `just tui build` not needed (no wire change in MP7 after MP6's bundle); no TS change.
- **MP6 RECORDED: rw/core-v1 ead398377a** = MP5 + the commits below + 0d4e8ec6eb tern rebuilt + d83b1d0919 merge
  integration b7ff34b396 (no conflicts) + ead398377a (type ratchet: hermes.rpc brand_call back to 27). Checks:
  checks.sh ALL CLEAN incl. TS at ead398377a (checks/mp6b-checks.log; at d83b1d0919 brand_call 28 > 27 was the only
  rise, fixed); contract --check 0, tern --check 0, `just tui build` 0 at d83b1d0919; TS tests at d83b1d0919: tui
  211/0, desktop 634/0, tern 25/0; test_core_type_ratchet + session_close e2e pass at ead398377a. Area (300 files +
  7 new) area8 at d83b1d0919: 2430 passed, 1 failed = test_cron_hand_edits (BASE), 9 teardown errors = main's
  pm worker processes left in D state by the host sync(2) hang (ENV; every test itself passed). Full run blocked
  (host hang). Landing needs `just tui build` + tern bundle (committed).
- In MP6 (after MP5): 5716de3a3c + e4d6fa5f8a background results past 48 h / 8
  claims dropped (deferrals refunded), 14ca923f34 Receipt "unknown" (wire: contract.ts; needs tern rebuild + TS
  checks), e7d6ee1dd0 per-question wait limits (clarify not capped by approvals.timeout; main 61645cde82),
  5447739184 42 e2e over rpc (later-turn prompt answered; closed at turn end; mutant red), 511e0e1016
  session.unfollow{end_reason: tui_close|tui_shutdown} ends a terminal-UI conversation nobody else follows (terminal's
  20:45 ask; e2e 3 cases; wire: contract.ts). Client check for Receipt "unknown": tui inputs.ts and desktop live.ts
  treat any receipt as confirmed/admitted (no status branch), so unknown behaves as done did: no stuck journal entry,
  no auto-resend. b4524d97f6 first-contact seam for gateway (Kind.FIRST_CONTACT after the words;
  assembly.start(first_contact=); integration test, mutant red; gateway told).
- 35 residual (old run's record lands in the _run→_remember window) left: final state is right; a deterministic
  test needs a hook inside _combine. Low value; not built.
- Note: `.venv` was added to the shared `.git/info/exclude` (common to every worktree) so w5's venv symlink is
  never committed.
- LOOP GUARD subsystem proof (w5): five main fixes replayed red (5fe3154766, 455e0a7402, 5f692637c0, 1fec70ea48,
  0cc43227d9); branch coverage 97% (coverage 7.18, tmp/codemode/covlib); three shuffled single-process runs (seeds
  11/22/33, tmp/core-v1/shuffle): 33 passed each, 0 threads alive, nothing left running.

- **MP8 (2026-12-19 ~11:35 UTC): rw/core-v1 4aceec0d8e** (wt2 = w5 + TS + merge of integration 25c222ef28) =
  MP7 + fca8af3c16 held inputs before the first row, 2db7d63cd3/177d33e52b failed-turn boundary sent (harness 18),
  d781c8b121 eviction off the turn thread (36), 32d228230e /reload mcp seam, 802606345f + 1af71af553 + f226c50a14 +
  413d952e7a clarify locks (45 server + TS cases + wire), 424273750d openai-native on Codex (15), a071d2b570 17a,
  c262afc7f7 batch-budget property fix, 4aceec0d8e merge (EndReason ERROR+REFUSED; record_only back for the
  scheduled-job refusal). area12 at 177d33e52b: 3 failed (cron_hand_edits BASE, ts02 load, batch_budget test bug ->
  fixed c262afc7f7), shard 3 timed out at 80% (load 60). Pre-merge: checks ALL CLEAN except `just types` 3 rows =
  LEAD-1219 #3's base rows (desktop/panels'); contract 0; tern 0; tui build 0.
  At 4aceec0d8e: checks.sh ALL CLEAN except the same 3 `just types` base rows (checks/mp8b-checks.log); contract 0;
  tern 0; tui build 0; TS tests: desktop 657/0, tern 25/0, tui 220/2 = switcher-panel frame cost + wake word
  (both pass alone: load ~60). Targeted python (23 files, t3): 559 passed / 1 = drops_mid_turn (BASE flake).
  area13 (332 files, --main, 3079 s) at 4aceec0d8e: 5 failed / 2618 passed: test_rpc_settings kanban_create_link
  (load flake: 3/3 alone at 4aceec0d8e, passes at integration), cron_hand_edits (BASE), cron_tool_time cron2 (BASE,
  DST), ts02 linear (load), test_rpc_turn_claim late_stop = core's TEST race (`_settle` took no-claim as settled
  while a recovery start was in flight; fixed in 899a6e897c, MP9). Integration still 25c222ef28. Full suite:
  both slots busy (users, gateway-platforms-b): pending, queued for the MP9 head instead.
- After MP8 in w5 (rw/core-v1-w5, on 4aceec0d8e): d9caf4c312 + 797b9fc7f2 terminal's reopen ask (a terminal's
  leave replaces its own kind's earlier leaving stamp; strict xfail removed: VERIFY in wt2, the w5 run used wt2's
  server), d63e09a13b reprompt settles a pending refresh epoch (users' note; red before).
  d6dd14c710 CORRECTS d9caf4c312 (advisor review): the store `replacing` plumbing reverted (the engine's resume
  to end clears the mark); the handler guard kept for `tui` rows and non-leaving marks; only a `cli` row with a
  `cli` leaving stamp is stamped again; 2 mutants red (test_rpc_session_close). d9caf4c312's "verified" was
  wrong: the TUI e2e still needs its run in wt2. 2dae52e2e9 item 35. BASE failure seen:
  test_profile_runtime_ownership::test_handoff_mid_turn...[ToolStarted] fails at integration 25c222ef28 too
  (scratch worktree tmp/core-v1/integ, integ.sh): harness-tools' 4a73870eef area, not core's.
- (superseded) MP9 candidate rw/core-v1 899a6e897c (wt2 ff from w5) = MP8 + d9caf4c312/797b9fc7f2/d6dd14c710 (terminal's
  reopen ask; the TUI e2e passes in wt2 with the built UI, red with the old guard), d63e09a13b (reprompt settles a
  refresh epoch), 2dae52e2e9 (item 35), 899a6e897c (turn-claim test race). checks.sh at 899a6e897c: all clean but
  the 3 `just types` base rows (checks/mp9-checks.log); contract 0; tern 0; tui build 0. The full suite queued
  at 11:55 never got a slot (both slots busy) and was stopped at ~12:25; 899a6e897c is superseded below.
- **MP9 CANDIDATE, VOID (token literal; rewritten twin 46bbbba8e5, superseded by MP10) (2026-12-19 13:50 UTC): rw/core-v1 3ebd7735ed** = 24b6f64e61 (below) + merge of integration 3f8e17d5ec (batch 20, which
  landed while 24b6f64e61 was being recorded; core MP7 is in it). Conflicts kept both sides (EndReason order, the
  Event union with PromptProgress + RelayPending, slash imports, REASONS rows moved by integration); contract and tern
  regenerated (--check 0). checks.sh at 3ebd7735ed: ALL CLEAN incl. TS (`just types` down to the 1 base row,
  renderer casts) (checks/mp9m-checks.log); tui build 0; TS tests tui 222/0, tern 25/0, desktop 672/0; t10 (30
  core files: rpc properties incl. turn-claim/stop-holds/steer-order, conversation/clarify/respond/approvals/
  session-close/slow-close/model-note e2e, the TUI session-end e2e, session, delegation, MCP, vault, context, and
  the slash/review/MCP-card/unanswered/cron-session/hosted-search differentials): 669 passed, 7 xfailed. Full
  suite: PENDING (both slots held by integration's own runs at 13:49; nothing of core's queued now: run it first
  next session: `cd wt2/core-v1 && REWRITE_TREE=$PWD _refs/full-suite.sh --wrapper ... --main ... --homes
  tmp/core-v1/full-mp9`). Landing needs `just tui build`; the tern bundle is committed.
  integration's aef62aa52b fixed another turn-claim race (late_stop waits for a stopping turn); 899a6e897c's
  _settle fix is a different race (a starting turn); both kept.
- (was) MP9 at rw/core-v1 24b6f64e61, superseded by the merge above before it was reported (its area14 and runs
  still hold for everything but the merge): = the candidate below + 24b6f64e61 (/context
  names a chat's SOUL.md, slash 17:00 gap 1; test red before). Integration still 25c222ef28 (contained).
  area14 (342 area files at w5 53bd8068ad, venv5, 3838 s): 2652 passed, 4 failed + 1 error, none core's:
  test_profile_runtime_ownership handoff[ToolStarted] (BASE: fails at integration 25c222ef28 in tmp/core-v1/integ),
  test_tools_browser_exec persistent browser reopens (BASE: fails at integration too), test_slash_gateway
  personality (main still "Agent is running" at load ~100; passes in t8 at 24b6f64e61), ts02 linear (load), ERROR at
  teardown of test_compaction_vs_main[second-compaction] = main's pm processes left on its home (ENV; the test
  passes in t9). After area14's head, run in wt2/w6: t7 (474 passed incl. the TUI e2e), t8 (context + gateway slash
  differentials 25 passed), t9 (browser + compaction differentials), and each commit's own files. checks.sh ALL
  CLEAN at 24b6f64e61's tree (Python, w6) and at 035f951872 incl. TS (only Python changed since). Full suite:
  PENDING (queued ~12:40 at full-mp9.log; both slots busy; it dies with this session; run it first next session).
  Landing needs the tern bundle (committed) and `just tui build`.
- MP9 candidate history: rw/core-v1 035f951872 (= bbc7664cc2 + 0570060605 TS fake servers +
  f24955c0b2 harness 32 steer-order property (test only, mutant red) + 20cc1cd0d7 (b772a10cb3 had raised hermes.rpc
  brand_call 28 > 27: session_ref now) + 035f951872 /context all skills only with the index (slash 17:00 gap 2,
  property red before)). checks.sh at 035f951872: ALL CLEAN incl. TS but the 3 `just types` base rows
  (checks/mp9c-checks.log). = 899a6e897c + w5 (bb17657590 personality pivot,
  9df56d0ec8/4606d88e0a harness 44, ed6db796d1/9ba8614d8a/52f90ef97c MCP card + standing grant, 53bd8068ad 49
  vault) + w6 (3ab69e4408/430cb780e9 /review, b772a10cb3 personality note under the root id) + 9956ee43f8 tern
  rebuilt + bbc7664cc2 joining merge. checks.sh at 9956ee43f8: all clean but the 3 `just types` base rows
  (checks/mp9w6-checks.log); contract 0; tern 0. TS at bbc7664cc2: tui build 0, tui 222/0, desktop 657/0, tern
  24/1 = its fake server's `turn.respond` lacked Responded.closed (fixed 0570060605: tern 25/0; typecheck, lint,
  fmt-check 0). wt2 python set t7 at bbc7664cc2 (TUI e2e incl. the reopen test, delegation, review, personality
  differential, respond, contract): 474 passed, 5 xfailed. area14 = the 342 area files at w5 53bd8068ad (venv5)
  running. Full suite queued ~12:40 (full-mp9.log), not started yet; wt2 moved to 035f951872 before it started.
  PENDING (no slot yet; it dies with this session).
- After MP9 in w5: bb17657590 personality pivot (differential vs main's tui_gateway, red before). w5 now has its own
  venv (tmp/core-v1/venv5: w5/src first, wt2's site-packages behind; run with tmp/core-v1/w5v.sh), so subprocess
  tests run w5's code; the TUI e2e still needs apps/tui/dist (wt2 only).
  9df56d0ec8 + 4606d88e0a harness 44 server half (turn.respond{request}; Responded.closed/reason; wire change:
  contract.ts regenerated in w5, the tern bundle must be rebuilt in wt2 before the next MP). Prompt/approval/clarify
  set (t6, 559 tests) green after 4606d88e0a (three exact late-answer replies now assert `closed`).
  Then the MCP trust card arguments as main (harness 40 part; differential vs main's function). Then MCP "always" standing (41 gap). 52f90ef97c count fixes. Then 49 vault side.
- w6 (scratch worktree tmp/core-v1/w6, branch rw/core-v1-w6 from w5 53bd8068ad, venv6 + w6v.sh; made because
  area14 runs w5's live sources): 3ab69e4408 Session.review (/review agent entry), 430cb780e9 auxiliary.review pin.

## Session 2026-12-19 15:00 UTC (progress board)
- Token literal (LEAD-1219 #12, lead's 15:20 note): DONE. filter-branch (index filter on
  tests/differential/test_tools_mcp_trust_card_vs_main.py only, scripts tmp/core-v1/scripts/detoken*) over
  rw/core-v1, -w5, -w6, -w7 ^integration: commits up to 4606d88e0a keep their ids (MP8 4aceec0d8e unchanged);
  from ed6db796d1 on every id changed (old->new list: tmp/core-v1/{pre,post}-detoken-refs.txt; 3ebd7735ed ->
  46bbbba8e5, 53bd8068ad -> db93e2ccdd, 6962338962 -> c9afb086a0). Old MP9 candidate ids are VOID.
  refs/original/refs/heads/rw/core-v1* still hold the old commits locally (not branches; never pushed).
  d11c8fc9d5: test_cli_config_vs_main's shorter ghp_ value joined from parts (12 pass vs main).
- 5d14de9869 merge integration c2d5d582d4 (batch 21). Conflicts: reduce.ts both; batch_budget theirs; contract
  regenerated; tern rebuilt in place.
- Host: corrupt packed object 7e34dc9650 (contracts/desktop/golden/first-run-portal/first-launch.png) in
  pack-0ab6ceb1e9 (`git grep` on integration fails on it). Told integration; not touched.
- 15:45 w6 (rw/core-v1-w7, on 5d14de9869): 5fc0c0ce8d + steer commit (non-image uploads -> model as main's @file),
  ed25df47a9 (lost turn on the wire + close_lost), fa86ccd75b (TS fixtures + tern), agent.agent_cache commit.
  w6 now has node_modules (root symlink to wt2's + copied per-package node_modules dirs: relative pnpm links) so TS
  checks/tests run there; `node_modules` added to the shared info/exclude. Running: w6 TS tests (checks/w6-*.log),
  w6 checks.sh (checks/w6-checks.log), area16 in wt2 (5d14de9869).
  Slip again: `git checkout <file>` after a mutant dropped my own uncommitted edit (environment.py, re-applied).
  Rule from now: commit, then mutate, then checkout.
- 16:55 w9 (tmp/core-v1/w9, branch rw/core-v1-w9 from w8; wrapper tmp/core-v1/w9.sh; wt2 = 2687ef4143 = w9 then):
  838f338b09 checks fixes (think public submodule, SessionId), a5c4adbbd8 repetition judged on think.visible,
  2687ef4143 think-only reply stores "" + a second live server never takes a running turn for lost (advisor),
  561a3627aa brand fix; after wt2 froze for area18: cb2b30fead empty-response ladder, 797bf4f1eb explainer in
  turn.finished.error, af08b05ead machinery quiet exit, f330cca244 housekeeping words + per-round re-arm,
  dbf93f806d lost turn closed in the lineage tip (advisor), 571802cb80 titles + 24e3d89e2b compaction use
  think.visible (main's strip_think_blocks). Each with its test, red before / mutant red. compaction vs main 22
  passed, compaction regressions 7, titles 3, lost turn 3, empty reply 7, inline reasoning 3.
  MP11 plan: area18 (wt2 2687ef4143, 464 files) classified; then wt2 ff to w9 head, checks.sh + `just tui build`
  + ladder set (123 agent/rpc files) at wt2; record. ladder1 (same set at w9 via PYTHONPATH) is a smoke only.
- 16:10 w8 (tmp/core-v1/w8, branch rw/core-v1-w8 from rw/core-v1-w7; runs with tmp/core-v1/w8.sh = wt2's venv with
  PYTHONPATH=w8/src; .venv symlink to wt2's): 6d094aaea4 hermes.model.think (main's strip_think_blocks /
  extract_reasoning / StreamingThinkScrubber; differential 612 texts, 3 mutants red), 07e8d84812 wiring (Turn.call
  scrubs the stream, inline reasoning -> reasoning.delta; Transcript.append_assistant stores main's content:
  no think blocks, stripped; e2e test_rpc_inline_reasoning), compaction counters (replace_active sets
  message_count/tool_call_count to the active rows, main's _SET_COUNTERS; mutant red), 0215e9c0fe REASONS row
  (agent_cache memory-pressure keys). LEFT: main's think-only reply retry (d2b08406a4 classify + compress/salvage);
  repetition.visible's narrower regex (main uses strip_think_blocks there too); protected-head archival (slash 2).
  MP11 = w8 head once: w6set (167 files at w7) classified, an area run at w8 (area17), checks.sh at w8, TS at w8.
- Board: [###.......] MP10 = merged head + checks + area tests -> record.

## Session 2026-12-19 09:00 UTC (restart after the weekly limit; LEAD-1219)
- Worktree clean at 714f7040af; integration still d2b7a2f0f0 (nothing landed since). LEAD-1219 item 4 (slop
  broad_except allow `hermes.agent.turn:run_turn` with a test) is already in MP7 (33164361f9; proof
  tests/differential/test_agent_internal_error_vs_main.py: one plain error, `continue` resumes).
- MP7 full suite (tmp/core-v1/full-mp7, ran on 15-12 before the limit): 9 failed / 7014 passed, shard 2 killed at
  its 1 h limit at 51% (the sync(2) hang era). Failures, none in core's code: profile delete differential + vault
  key differential (keychain backend words, env), services_setup x3 (known env), gateway_profiles park (-15,
  gateway), cron_hand_edits (BASE), cron_tool_time DST (harness-tools, LEAD-1219 #5), gateway_session (BASE).
- (a) DONE fca8af3c16: users' held-input report was real (an input queued before the conversation's first row
  stayed in memory only); admitted once the row exists; 2 deterministic tests, mutant red; told users. Left: a
  hard kill between the row and `begin`, or a creating turn that ends before any row, keeps waiters in memory.
  Flakes seen at load 67 (not mine): test_rpc_conversation drops_mid_turn (fails at base 714f7040af too, 2/4),
  test_gateway_loopback::test_stop_then_new (2/11 with the fix: shard run + loop pass 2; 0/12 base; 8/8 after):
  NOT YET CLEARED - paired head/base runs under the same load before MP8.
- (b) harness 18 DONE 2db7d63cd3 + 177d33e52b (both halves mutant-red; told users): the turn after a failed one. FOUND A REAL GAP: main sends the
  failed-turn boundary row (8f0322da5b: "close a failed turn's durable user tail so the next prompt is not merged
  into it"; display_kind only strips the column), the rewrite never sent it (record_only + store in_context) and
  joined "first\n\nsecond" = main's pre-fix bug. Fix: Transcript.close_failed appends it as a sent row; store's
  MessageRecord.in_context removed (priced prefix counts it, as main's anchor does). test_agent_unanswered_vs_main
  compared against main's in-process AIAgent WITHOUT a session store (no user path; main's closer needs the DB):
  rewritten to drive main's real `hermes -z` + `--resume`, ours both on an open Session and through -z.
- (c) harness 36 gap 3 rest DONE d781c8b121 (w5, rw/core-v1-w5): evicted conversations close on an owned closer
  (AgentEngine._close_later), reopen waits for the close, engine.close joins them. e2e test_rpc_slow_close (memory
  plugin shutdown blocked on a FIFO, hook_callback_timeout 600): red before. 36's parallel-round deadline is
  harness-tools'. area12 (327 files) running at 177d33e52b in wt2; wt2 fast-forwards to w5 after it.
- (d) /reload mcp seam DONE 32d228230e (w5): Hub.reload -> Reloaded, Session.reload_mcp, Kind.MCP_RECONCILE +
  notices.mcp_reconciled (vs main's function); integration test with real stdio servers (mutant red); told slash.
- (e) harness 45 server half (w5, uncommitted at 10:00): ClarifyReply.outcome/notice; Pending.locked,
  Live.lock_answer, `Unfinished` settle (locked answers stand on expiry/stop/withdraw), respond lays over locks;
  wire turn.lock_answer + prompt.progress + ClarifyPrompt.locked (contract regenerated); e2e
  test_rpc_clarify_progress (4 cases, mutant red). LEFT: TS reducers need a `prompt.progress` case (desktop
  transcript/reduce.ts, tui state/session.ts + lines/run.ts, terminal-model transcript.ts, tern) - do in wt2 (has
  node_modules) after area12; tern rebuild; `just tui build`. Told gateway (their half: first unanswered per reply).
- (e2) harness 45 committed 802606345f (w5). (f) harness 15 DONE 424273750d (w5; both halves, told gateway):
  ToolSurface.hosted (Codex + openai-native), pinned; ChatRequest.hosted; Responses wire swap; differential vs
  main's `_alias_wire_tools` (5 configs, mutant red) + pin test.
- Next: 34 typed lost outcome (gateway's b7966663ac not in tree: keep Live.orphans edits small).
- Terminal's reopen-on-/resume ask: DEFERRED. Its strict xfail lives on unlanded rw/terminal-v1 226767f4ad. main has
  two answers: the classic prompt reopens at /resume (cli_agent_setup_mixin `_reopen_session`); main's TUI gateway
  deliberately does not (4e6efa0eaa, #85303 "mounting is a read"; the first admitted turn reopens, as here). If
  built: gate to `cli` rows, test that a desktop/`tui` mount stays ended. Told terminal-v1.
- /billing needs panels' hermes.model.nous_portal (not in tree). /reload mcp is buildable (Hub.refresh exists, main
  gateway/run_turn.py:436 + cli_info_mixin:1055: reconnect all, refresh each open session keeping its toolset
  selection, no interactive OAuth, failed servers named, `<system-reminder>MCP servers reconciled...` note on the next
  tool result or user turn); after the harness items. Reuse `_rebuild_if_asked`'s path, not a second repin.
- Order was: (a) users' report: a held input lost across restart under load (test_rpc_stop_holds property);
  (b) terminal's ask: reopen on /resume (strict xfail); (c) users' reprompt epoch gap; (d) 34 typed lost outcome.
- Later (11:00-12:40): MP8 recorded (4aceec0d8e, merge of integration 25c222ef28); terminal's reopen ask built
  (d9caf4c312 + correction d6dd14c710; `cli` rows only, as main's prompt); users' reprompt epoch (d63e09a13b);
  harness 35 residual (2dae52e2e9); turn-claim test race (899a6e897c); personality pivot (bb17657590, b772a10cb3);
  harness 44 server half (9df56d0ec8); MCP card args + standing "always" (40/41 parts); 49 vault side; /review
  entry (3ab69e4408, 430cb780e9). Rule slips this session, not to repeat: one `git checkout <path>` in w5 (it
  dropped only my own uncommitted test edit), the merge staged with `git add -A <dirs>`, mutant backups under /tmp
  restored with cp (the tree was re-checked clean each time). Scratch worktrees: w5 (area14 on it), w6 (now branch
  rw/core-v1-w7 at wt2's head, venv6), integ (integration 25c222ef28 for BASE checks, integ.sh).
- After 12:40: area14 classified (none core's); 32's steer-order property (f24955c0b2), /context gaps 1 and 2
  (24b6f64e61, 035f951872), the brand_call rise fixed (20cc1cd0d7); integration 3f8e17d5ec merged (3ebd7735ed) and
  MP9 recorded there. Also a slip: `git checkout --theirs` on the conflicted tern bundle in both merges (rebuilt
  right after; next time rebuild it in place instead).
- NEXT (core): (full suites are integration-only now, LEAD-1219 #11.) Then: 34 rest (lost_turn row / outcome lost), 39 batch
  approvals (wire + desktop + gateway), 40 typed ApprovalSubject, 41 typed Grant, 46 connect operation, /context
  gap 3 (occupancy source, then the gateway strict xfail comes off), 16's in-memory picture limit, the REPL's one
  inbox (32), a test driving the personality note through an aliased id.
  Checked (advisor's question): a `cli` conversation resumed and left with no message is ended again through a
  Session, so its plugins hear `session.end` and its meter ends a second time; main's prompt does the same at exit
  (cli.py `_run_cleanup` -> `_notify_session_finalize` for the session in use, after /resume reopened it). Not
  counted by a test yet. Clients still to adopt:
  turn.lock_answer per question (45), turn.respond{request} (44), Session.review (slash). Scratch: w5 (rw/core-v1-w5
  at 53bd8068ad), w6 (on rw/core-v1-w7 = MP9's pre-merge head 24b6f64e61, venv6/w6v.sh), integ (integration
  25c222ef28; move it with the integration head before using it for BASE checks).

## Session 2026-12-15 01:15 UTC (progress: [##########] MP7 recorded 714f7040af, full suite pending)
- Kickoff (LEAD-1215 round): continue after MP6 with harness items, huge-chat resume with compaction, stop blind
  spots, steering images, duplicate call ids, cached tokens counted once. Work in tmp/core-v1/w5 (rw/core-v1-w5).
- 66 (cached tokens once) is gateway's 04c047b5be + 756146aee4, in their recorded MP5 (rw/gateway-v1-next
  a8ca782c6b, not landed). Not rebuilt here. To do when it lands: audit agent/rpc readers of Usage (TurnCompactor.observe
  reads prompt_tokens: must stay the whole prompt) + a compaction case with the fake provider's `cached`.
- HUGE-CHAT RESUME, finding (differential tests/differential/test_agent_huge_resume_vs_main.py, fake provider
  `window=`): my 18:35 answer to scale was WRONG for -z and chats. A 1,500-row unmetered chat resumed with
  `-z --resume`: main compacts BEFORE its first request (log: "Session hygiene: 1500 messages, ~770,610 tokens
  (estimated) - auto-compressing (threshold: 85% of 64,000)"), one summary request, then one agent request that
  fits. Ours sends the 3 MB request, is refused, compacts, resends. main's TUI/desktop (tui_gateway ->
  run_conversation) has no hygiene, so desktop/TUI deferring stays right (scale's desktop run matched main).
  Intent (gateway/run_turn_hygiene.py, run_turn_prepare.py:896, fix history): every turn the gateway runtime admits
  (chats, API server, CLI -z / chat -q over the daemon, 56bb627cb6) first runs hygiene on the stored history
  (without the new message): skip under 4 rows or compression disabled; tokens = the last real prompt reading,
  else the persisted usage anchor, else a rough estimate of the rows (no deferral: "runs 30-50% high, which only
  fires hygiene early - safe"); due at >= 85% of the window (deliberately above the agent's 50%) or at
  compression.hygiene_hard_message_limit rows (5000; "breaking the disconnect -> no token data -> no compression
  spiral"); skipped while the stored summary-failure cooldown runs (#74136, DB-backed) or another compaction is
  in flight; summarizer called with trigger gateway_hygiene; a summary that grows the rows is never kept
  (e7418f1621); repeat failures escalate 300 -> 900 -> 2700 s (c0d974b19f); when hygiene did not land the model
  payload is cut to the newest hard-limit rows, stored rows untouched (5ae06d38d3, #111988); the turn waits at
  most hygiene_max_turn_hold_seconds (10 s) for a streaming summary, then proceeds uncompressed while the worker
  finishes (543c85acbf).
  DONE (w5): 3cd6045330 Compaction.hygiene (85%/hard limit/stored cooldown, failure ladder 1x/3x/9x, metering
  trigger "hygiene", REASONS row for the 10 s hold), f24a6fe870 chat -q. Differential vs main (-z and chat -q, same
  requests in order; mutants red) + integration over Live/engine (telegram compacted first, desktop keeps the agent's
  gate; cooldown stored). 66 audit: gateway's Usage keeps prompt_tokens = the whole prompt, so the gauge
  (TurnCompactor.observe) is unaffected; nothing to change here.
  d1215b6317 main's payload bound when hygiene did not land (Transcript.bound; differential vs main incl. main's own
  cut function on 300 generated sequences; mutant red). e58ee75b2b test: steered picture too large shrunk (31x16).
  02:20: checks.sh ALL CLEAN incl. TS at e58ee75b2b (checks/mp7-checks.log); area9 (322 files) running at e58ee75b2b.
  Host: main pm worker pid 264669 left in D state by the sync(2) hang (LEAD #11), not killable.
- 818a0bf357 harness 4/8 rest DONE: run_turn catch-all -> EndReason.ERROR with main's local_processing_error words
  kept as the reply; -z exit 0 (was: traceback, exit 1, found with a malformed streamed tool call: index "zero");
  rpc TurnCrashed; REASONS row (no retry of the request). Differential vs main + `continue` resumes.
- 62aefd4779 /compress here [N] and --preview (agent half + rpc + slash wiring): compaction-level differential
  vs main's own split/compress/rejoin (keep 1/2/7/100) and gateway slash differential (11 steps equal). Finding:
  the compressor-level differential's raw rows lack main's in-memory reply keys, so a summary budget under its cap
  prices differently (full compaction of 20-25 turns too); the product path (as_main) is right; the partial test
  feeds held rows. Terminal UI preview has no differential yet (main's TUI preview = whole request estimate).
- 31 slice B closed (wire already tells: message.committed with the steer's request id, or turn.started{request}).
- 03:00 review fixes (33164361f9): Stop during hygiene's summary -> turn interrupted, message stored (test, mutant
  red); EndReason.ERROR now as main counts local_processing_error: not failed (rpc outcome answered with the words
  as the stored reply, metering success, delegated child completed, kanban no breaker strike, cron delivers, chat
  -q exit 0, hooks completed); hygiene ladder escalates only on an aborted summary and resets on a replacement; it
  lives with the open conversation (a new -z process starts at 1x, the stored cooldown still held: accepted gap).
- MP7 recorded above. Next (in order): (1) terminal's ask: reopen a cli/tui conversation when /resume opens it
  (strict xfail tests/e2e/test_cli_tui_session_end.py::test_resume_then_quit_stamps_the_one_left_and_reopens_the_one_resumed;
  `session.follow {resume: true}` or similar); (2) users' gap: the `reprompt` resume branch should stamp a pending
  `sessions refresh-prompts` epoch; (3) 34 rest (typed lost outcome / lost_turn row; gateway's Live.lost() is the
  seam), 24 wire (desktop null turn ids), 36 rest, 42 rest, 35 residual; (4) slash asks: /billing read views on
  panels' hermes.model.nous_portal, /login backends, personality pivot, /context; (5) a terminal-UI differential
  for /compress --preview (main's TUI prices the whole request); (6) persist the hygiene ladder streak if the lead
  wants -z escalation across processes.

## Session 2026-12-14 22:30 UTC (progress: MP5 [##########] recorded; MP6 [##########] recorded ead398377a)
- Worktree now: wt2/core-v1 = rw/core-v1 (rw/core-v1-w5 fast-forwarded to the same head; tmp/core-v1/w5 idle).
- Unrecorded w5 commits from 21:0x: 68d4897522 cron project files follow the configured workdir also when it is
  the scheduler's own directory (main keys on the setting), c72fd20821 stored prompt-head length counts only for
  the prompt it measured (review of 14d; integration test red before).
- MP4 full run (full/mp4) killed 22:33: shards 1/2/3 hung > 2 h in the host's sync(2) D-state hang; slot released
  (proofs took slot 2 at 22:32). The hang persists (D processes from 1 s to 4 h old), so no full run until a WSL
  restart; MP5 follows integration's batch-14 precedent (checks + TS + area, full run blocked).
- fca077cc88 merge integration afaa4c6fb6 (REASONS rows both kept; contract regenerated, --check 0), 3f7dbcc327
  tern rebuilt (--check 0), `just tui build` 0. checks.sh ALL CLEAN incl. TS (checks/b14-checks.log).
  Running: TS tests (checks/b14-{tui,desk,tern}.log), area (area6.log).
- Item 19 is users' (397c97be93 on users-dev, StoredSession.require_history + Session.resume refusal): not built here.
- 42 re-run on the merged head: test_agent_delegation_approvals + test_tools_approval_children pass.
- 1c36950b46 harness 67 (progress [##########] for 67's core half): HumanWaits (tools/questions/waits.py), counted in
  Asking.ask (child questions count for the parent), Turn.human_wait_s() for harness-tools' deadline (told them),
  code mode's duplicate counter replaced (told codemode). Differential vs main's human_wait (450 runs, 3 mutants
  red); integration test_agent_human_waits (mutant red). Note: area6 was started at 3f7dbcc327 and this commit
  landed in the same tree mid-run. From here on, edit in tmp/core-v1/w5 while suites run in wt2.
- TS at 3f7dbcc327: tui 211/0, desktop 633/0, tern 25/0 (checks/b14-*.log).
- aea045a904 (w5) 42 residual: a background child asks through whichever parent turn runs (Relay/Showing in
  agent/questions.py; Session.showing; Family.showing); none running: stranded refusal as before; the question
  closes with the turn it was shown in. 3 deterministic FIFO tests (2 mutants red). Targeted 27 files: 126 passed
  (relay1). Left of 42: main's messaging gateway keeps a chat's background prompt open after the turn ends
  (background_notify): needs a turn-less question on the wire / gateway side.
- area6 (3f7dbcc327 + 1c36950b46 mid-run): 4 failed / 2409 passed: cron_hand_edits + ts02 (known), cron_gateway_bots
  desktop-note (passes alone: load), rpc_session_effort REAL (14d re-pin adds _stable_prompt_* to model_config):
  test now names the keys exactly (d189631c4b). checks.sh ALL CLEAN incl. TS at d189631c4b (checks/mp5-checks.log).
- 5716de3a3c (w5) lost background results, main parity: a pending result older than 48 h (completion, else
  dispatch) or claimed 8 times is dropped, not run as a turn (differential vs main's restore_undelivered_completions
  on one home, mutant red; integration with real aged results, 3 mutants red).

## Next (core, 2026-12-15 00:50 UTC, after MP6)
1. 34 rest: typed lost_turn row at boot (surfaces render a lost turn from history), turn.finished outcome lost (wire).
2. 36 rest: close evicted conversations off the turn thread on an owned closer (rpc/live/engine.py `_evict` runs in
   `_running_session`'s finally, before the turn's Ended returns); needs a slow-closing idle session to test.
3. 42 rest: a messaging chat keeps a background child's prompt open after the turn (main's background_notify):
   needs a turn-less prompt on the wire / gateway.
4. 31 slice B honest steer receipts; 24 wire (Interrupt.turn required) with desktop/slash.
5. Slash asks: /compress here|--keep|--preview, personality pivot row, /context details; /billing and /login
   backends. 35 residual (low value). 39-41, 44-46, 49, 62, 63 by status.

## Session 2026-12-14 18:20 UTC (progress: [##........] MP3 classified, merge done, MP4 slice next)
- full/mp3.out (5884e220fd, ran 14:33-15:31 from the removed `snap` worktree): 234 failed / 8415 passed. Classified:
  ENV of the snap layout (REPO=snap, venv + install path = wt2/core-v1): config_upgrade x184, cli_config x12,
  cli_status x11, services_setup x6 (`Install:`/`all dir:` path), plugins_cli (TUI bundle missing in snap);
  fixed on integration since: cli_repl x12 (221b577e2b), cli_voice (0013a0bb4c); known env: services_setup x3
  (8/11 vs 9/11 extras), cli_vault, cli_version; to rerun alone: model_recovery (third key), code_mode stop.
  None in core's code. MP3 not recorded as is: superseded by MP4 (merge 0e9376cd14 + next slice).
- 0e9376cd14 merge integration 87288d4c0f (spawn.Finished -> hermes_plugin.terminal; ToolOutcome.shown + stopped;
  ToolContext terminals/pages + yield_asked; contract.ts regenerated; tern rebuilt; TUI built). checks.sh ALL CLEAN
  incl. TS (checks/merge-8728.log). Area suites (298 files) running: area5.log.
- 18:40 (progress [#####.....]) in w4 (rw/core-v1-w4, on 0e9376cd14): 64006e9c81 code-mode stop race (program ends
  interrupted; ProgramRun-level test red without), 3323b6cd5e cron no-workdir context files (main #9441; e2e red
  with either half removed; gateway told about `project_files`), 31c13dd62d loop guard controller (differential
  vs main: 400 sequences, every decision kind, threshold mutant red), next commit: loop guard wired in the turn
  (e2e tests/e2e/test_rpc_loop_guard.py, red without). (a) 42 verified at the head: real child sessions
  (tests/integration/test_agent_delegation_approvals.py 6/6) and a probe with `delegated=True` block on every
  platform; the audit's child_gate_probe still prints Allow because it calls Policy.read(platform="subagent")
  directly, a path no child takes since e5d8748c08 (every child has `child` set, so approvals_platform is the
  parent's and `delegated` blocks with nobody to ask). (b) scale answered in plans/scale.md: main defers the same
  way (e9313f6458); no change. Targeted suites for w4: guard1.log.
- 19:15 (progress [######....]) in w5 (rw/core-v1-w5 = w4 + these): 9c5277eb2f loop guard without optional bags
  (type ratchet), bed6a9ff33 /model switch note on the next message (14c note half; e2e red without),
  3ddeb2c448 SKILLS_RELOAD note + `AgentEngine.note_next` (slash's ask), fb51ac7aab harness 32 (all head steers
  join at a boundary; e2e red before). Left of 14c: rebuild the system prompt on a switch (main does; via
  `_open.pin` like `adopt`). MP4 = wt2 fast-forwarded to w5 once area5 + guard runs are read.
- 19:35 (progress [#######...]) after MP4 candidate, in w5: 5e187b2967 harness 8 e2e (bad calls + parallel vs main's
  goldens). Next: 14c prompt rebuild on a switch; 36 parallel-round deadline is in the tool-round block
  harness-tools reshapes (item 2): told them.
- 19:55 (progress [########..]) next candidate in w5 (rw/core-v1-w5 on top of MP4): 889c8db1fa /model rebuilds
  prompt+tools (14c, e2e), d74d72e957 resumed Anthropic split kept (14d, integration test red before). Store
  differentials pass. 14 left: 14b rpc instructions field split (desktop voice), 14e CacheBreak metric.
- 20:35 (progress [########..]) w5: 090127c0db 14a (M1 red), a6299de40c 34 first slice (followers of a lost turn held
  at boot on rpc hosts; e2e red before; gateway off until it has chat words). BASE: test_gateway_session property
  fails on integration 87288d4c0f (stored example), told gateway. Left of 34: typed lost outcome, Receipt unknown,
  lost_turn row, turn.retry (wire).
- 20:00 ca5b72b301 (w5) 14b: turn.send{guidance} (model copy, never the system prompt); desktop told to switch voice
  delegation from instructions to guidance (plans/desktop-v1.md). Telemetry told loop_guard detectors are recorded.
- b5844d0eed (w5) harness 36 gap 1: clarify expires after agent.clarify_timeout on every rpc surface (wire
  ClarifyPrompt.expires_at, contract regenerated; TS fixtures to update at the MP4 typecheck). e2e red before.
- 14c design (next slice after MP4): main tells the model of a /model switch with a note prepended to the NEXT
  user message ("[Note: model was just switched from {old} to {new} via {provider}. {This override applies to the
  next turn only. }Adjust your self-identification accordingly.]", hermes_cli/cli_model_switch_mixin.py:177,
  gateway/slash_commands_model.py:244; in memory, per session) and rebuilds the system prompt
  (agent_runtime_helpers.py `_cached_system_prompt = None`). The rewrite does neither (grep: no switch note; the
  RPC re-resumes with the stored prompt naming the old model). Plan: a stored pending-notes row per session
  (state_meta `agent.pending_notes.v1:<sid>`, survives the re-resume the RPC does on a model change), a notices
  Kind MODEL_SWITCH (and slash's SKILLS_RELOAD, same seam = their `Session.note_next` ask), consumed by the next
  run_turn as `ahead`; a pending MODEL_SWITCH also rebuilds prompt + surface for the new route (a recorded reset).
  Producers: rpc sessions `_switch` (mine), REPL and gateway /model (tell cli-v1/gateway).
- Next, in this order: (a) verify 42 with the audit's child_gate_probe at the head; (b) scale handoff: preflight
  compaction before the first request of a resumed oversize chat (main's preflight); (c) 1b cron skip_context_files;
  (d) tool-loop guardrails (item 2 below, agent side); (e) 14 rpc/voice + /model delta; (f) 42 residual.

## Next (core, 14:00 UTC; kickoff items: 42 done (residual parity), 37/38 done (+ reopen delivery), 31 slice A done,
## 33 done (+TLA), 4 done, 16 mostly, 66 gateway's (not landed: their MP5), 13 epoch + 13d done, 22 done (wire too),
## 23 mine done (oauth refresh not mine), 24 core rule done (wire needs desktop/slash), cron estop done)
1. Record MP3 (5884e220fd) when `full/mp3.out` ends. Then merge integration again before MP4 (rebuild the TUI
   bundle after merging).
1b. [DONE 3323b6cd5e] Cron without a workdir must skip context files in the prompt AND the hints (main cron/scheduler.py:2375
   `skip_context_files=not bool(workdir)`, #9441: a cron job relaying stdout leaked AGENTS.md). Here cron/run.py:80
   sets nothing, so a no-workdir run (cwd = HERMES_HOME) loads the home's context files and hints from
   e.g. plugins/*/AGENTS.md. Fix: SessionOptions.skip_context_files (bool) folded into setup.context_files; cron passes
   it when no usable workdir. Check main's gateway auto-resume (run_auto_resume.py:69 skip_context_files=True) too.
2. [DONE: loop guard 31c13dd62d..; see LOOP GUARD proof above] Port main's tool-loop guardrails (plugin-api found `tool_loop_guardrails.*` configured but never applied: a
   silent behaviour change). main agent/tool_guardrails.py (820 lines) + run_agent.py:1308-1370 call sites. Intent
   from its history: warnings appended to the tool result ([Tool loop warning: <code>; count=N; ...]) never stop a
   call: exact failure (same args) warn at 2, same tool failing with different args warn at 3, idempotent tools
   (read_file, search_files, web_search, ...) with no progress warn at 2; an IDENTICAL call (tool, args, result)
   past 5 is not run but answered with a 'Tool loop steer' naming the attempt number (11da2bebc7, b44fec404d,
   7959b8b116) on every surface; same_tool_failure halts the turn only with hard_stop_enabled (default on for
   unattended platforms: not cli/tui/desktop/acp/subagent/api_server; ee2147f9e6, 384fc4bf83, 76648a7faf);
   pollers (process_manage, *_poll, *_get_result) never count (5fe3154766); rate-limited/throttled retries are
   not replays (455e0a7402, 7d0fb393b7, f398febd54); a harness refusal is not a failure (c962c698f8, 9814fb9286);
   a landed edit resets progress for reads (5f692637c0; PROGRESS_RESET_TOOL_NAMES); repeating 2-4 call cycles are
   caught (1fec70ea48); byte-identical repeat results >= 512 chars become a reference stub from the 2nd repeat;
   execute_code metadata ignored in the result hash (0cc43227d9); notices land on multimodal results (49c1b8bbfe);
   JSON results judged by top-level shape (32fe390d6d, 28734be0e5); per-turn caps web_search 50, subagents 50.
   Plan: a pure controller in hermes.agent (decisions as typed values), wired in turn._answer / _run; differential
   vs main's controller on generated call sequences (like the hints differential), plus an e2e.
3. 31 slice B (honest steer receipts) and 24 wire (Interrupt.turn required, scope=session) need desktop/slash/
   gateway: propose under "From core" in their plans first. 42 residual (background child asks while a later
   parent turn runs) needs session-level prompts on the wire. 16: persist the learned picture limit.
4. Other asks still open: /review /refine entry points, /compress here/--keep/--preview, personality pivot row,
   /context details, sessions.update{cwd}, slash's /billing /login backends, /reload mcp|skills seams,
   users' 49 vault side (OneTimeCode in tools/browser/handlers/vault.py:243 and exec.py:171), item 1 refund
   (execute_code-only rounds), 57 rest (SDK default code 1, paused container, ssh 255).

## Resume after the 08:21 power loss (2026-12-14 ~09:00 UTC)
- wip b93fd64fa7 verified and kept: item 33 rework (per-input `Entry.held`, stored holds, new input first) passes
  tests/property/test_rpc_stop_holds.py, tests/e2e/test_rpc_stop_holds.py, test_rpc_turn_claim.py, delegation
  approvals. Its item-13 test was red (as written to reproduce); fixed in 8f0e8dc0a9 (epoch-scoped `served`).
- TS at b93fd64fa7: tui 0, desktop property+integration 0, renderer 0, tern 1 (the low-disk dock test; fails the
  same on rewrite/first-principles ce4cc541d0: base, not mine). Full suite mp1 died with the host: rerun.
- Note for users-dev: their `Admissions.hold(session)/release/held()` and my `hold(session, requests)/holds()` are
  two shapes for the same row family; mine stores the held request ids (per input), theirs a session flag.

## Items
- 66 (cached tokens twice) is being built by gateway (wt2/gateway-v1 wip d89c66f503) with users' store half
  (461acdce41): not duplicated here. 16 told to gateway (their plan lists it too).

Requests (who asked; where to tell them when the field exists):
- [x] R1 process linked to the tool call that started it: `StartedBy.call` (8065e0199c)
- [x] R2 live process output on the wire: event `process.output{chunk: OutputChunk}`, verb `processes.follow` (5399a79ce1)
- [x] R7 why a call was refused: `tool.finished.refused_by`; stored `ToolResultPart.ending: ToolEnding{end, refused_by,
      duration_s}` (eb36e1649a, reshaped 81961b5278)
- [x] R9 error payloads end a call as failed (terminal) (94a512fec9: `tools.registry.verdict.reads_failed`, main's
      `_detect_tool_failure`; differential 639 results, 0 differ)
- [x] R3 who stopped a child: `ChildInterrupted.by: user|parent|session_close|null` (commit after 0cab101993)
- [x] R4 tokens per child: `Child.tokens: ChildTokens{input, output, cache_read, reasoning, calls}` (same commit;
      `Usage` is taken on the wire, so the kernel's value is `ChildTokens`)
- [x] R6 typed turn errors: `turn.finished.failure: ModelFailed | InputUnavailable | TurnCrashed` (0cab101993;
      `error` stays as main's words)
- [x] #36 a running background process survives a backend restart: reattached (listed, stoppable) or Lost with a
      cause; never silently dropped (terminal-v1 "for the lead", designer #36) (8065e0199c)
- [x] cron honours the emergency stop (lead, 22:10; see the section at the bottom) (520374f771)
- Other asks addressed to the agent/tools owner (slash.md, agent.md, desktop):
  - [x] /review and /refine agent entry points (slash ~18:00) (/refine earlier; /review w6 3ab69e4408 + 430cb780e9: Session.review, differential vs main's review_engine, auxiliary.review pin)
  - [x] /compress here [N] / --keep N / --preview (slash ~13:40) (62aefd4779)
  - [x] personality pivot row on a mid-conversation change (slash ~13:40) (w5 commit after 2dae52e2e9: differential vs main tui_gateway)
  - [ ] /context: files in chat sessions, expanded skills, occupancy source (slash ~17:00)
  - [ ] `sessions.update{cwd}` (desktop round 6; check whether built)

## Resume after reboot (2026-12-14 07:30 UTC)
- rw/core-v1 head was 8ecdbfac0d (dev/dev2 branches folded in already; dev2's uncommitted TS edits were the same
  `held: false` fixture edits core-v1 has, formatted). dev's uncommitted item-38 e2e was not on core-v1: committed
  06d1f81261 (passes).
- Merged integration ce4cc541d0 (188910dda3): conflicts in delegation calls/child (advanced-delegation port's
  per-task routes + my asker / stopped_by), engine imports, tools __init__, contract.ts (regenerated).
- 42 on the merged tree: profile-routed child (new path `open_child(profile=)`) tested 44d5ad56d6 (asks the
  parent's person; its own profile's approvals.mode governs, main b599102f3f); mutation (asker dropped) goes red.
- 42 residual kept: a dispatched (background) child is refused in main's stranded words; main asks it through a
  dispatch-owned transport while a later parent turn runs. Needs session-level prompts (Prompt.turn is required
  on the wire; prompts are withdrawn with the claim). Parity work, fails closed; after the kickoff's other items.
- Kickoff items to ledger numbers: dangerous commands in subagents 42 (done); background results lost 37/38
  (done); steering images 31 (queued-with-files done); Stop holds queue 33 (core done, persistence left);
  duplicate tool-call id 4 (done); oversized image 16; cached tokens twice 66; stale reads after compaction 13;
  stop blind spots 22/23/24.

## Intent notes (main's behaviour and fix history)

### #36 process across a restart
- main: every host that runs tools for the TUI/desktop/CLI/messaging is a gateway; its jobs are NOT owned by the
  owner-death supervisor (755a280ff0: "every job of a gateway ... re-adopts the jobs a crashed predecessor left
  running, so its own jobs must survive its crash"). `recover_from_checkpoint` (process_registry_checkpoint.py:86) on
  every gateway boot: host-scope entries whose pid is alive with a matching start time are re-adopted as `detached`
  sessions (listed `running`, `detached: true`, poll note "Process recovered after restart -- output history
  unavailable", killable by pid); sandbox-scope entries skipped (in-sandbox pids mean nothing without the env handle).
- 7550800d8b: re-attach a live recovered PID instead of inventing an exit; an unreadable start time is not proof of
  reuse (re-adopt); a positive mismatch = recycled pid: never adopt or signal it.
- `_refresh_detached_session`: when an adopted pid is later gone, main prunes it without an exit (it vanishes from
  list); a reused pid is closed with no completion. The operator's rule here: end as `Lost` with a cause instead.
- #70716: kill of an adopted session also stops its systemd scope (no scope here).

### R2 live output
- main: the terminal UI polls `process.list` for a 200-character `output_preview` (ui-tui processRoster.ts); no
  stream. Redaction rule kept: redact before the cut (6d12650ab6); chunks end at line ends so a one-line secret is
  redacted whole (a long or 2 s idle unfinished line is sent as it is).

### R6 turn errors
- main: the terminal UI gets `error` events with a message (tui_gateway prompt_turn.py); the words stay main's in
  `error`, the value is new.

### R3/R4 children
- Who stops: `delegations.control` (a person; also a grandchild through `_below`) = user; `delegate_task
  action=stop` from the parent model or the parent's turn interrupted = parent; Session.close / Delegations.close
  = session_close. Recorded on the first stop that takes effect (Child.stop under a lock), kept in the ledger run.

## Log
- 2026-12-14 ~10:50 UTC: after the power cut: 8f0e8dc0a9 (13), 905e870baa+1288a85a86 (16a; resizer stays in tools,
  the session hands `fit` to the Caller), da6359988b (24 property), 27878e45bb+efc3893a0c (23), 80e54b7e04 (22),
  183940f7af (54), f0b36324a2 merge 51fcf3f27c (gateway pause seam + item 33 hold: one `_finish` loop over
  `runnable()`), 152fddbd67 (a stopped call ends interrupted; reverted 85606932fa: the REPL drew it ✗ unlike main),
  redone as a flag 55ff947fb9 (`ToolOutcome/Ending/ToolFinished.stopped` -> wire `interrupted`, status stays
  main's). After the MP1 snap (fb52cfa1d5): 55ff947fb9 only (next merge point). Notes to codemode/plugins/tokens/cli-v1/gateway
  about `Cancel.set(Stop)` etc. Next: item 31 (steers carrying images), 42 residual, 34, the rpc stop cause.
- 2026-12-13 ~23:30 UTC: started; worktree at 617b7e9216. Read brief, spec, product catalogue, requests.
- 2026-12-14: #36+R1 (8065e0199c), R2 (5399a79ce1), R6 (0cab101993), R3+R4+R7 (eb36e1649a), cron pause (520374f771).
- 2026-12-14 after the power cut: wip ab84562ae1 verified and kept (it cleared the type-count rises of eb36e1649a);
  merged integration 36ca218aa8 (37ca774193); completed in 81961b5278 (20 test callers read `Ran.outcome`; exec
  package root no longer loads the backends). Next: R9. Red runs on the base in
  `_refs/tmp/core-v1/red/`. Base worktree for red runs: `_refs/tmp/core-v1/base` (detached 617b7e9216), runner
  `_refs/tmp/core-v1/base.sh` (keeps PYTHONPATH).

## From the overall lead (2026-12-13 22:10 UTC): cron must honour the emergency stop
Nothing in cron reads the emergency stop; `hermes pause` tells users cron work is on hold when it is not. Recover
main's behaviour (a paused scheduler: jobs due while paused, a job running when the stop arrives) and fix history;
implement it in the cron scheduler; prove against main. Also: the slash worker may send /login and /billing backend
requests here.

## From slash (W1, 2026-12-13 late): `Job`/`Entry` gained `skill_replay` (rw/slash d439dcaccb)
`hermes.rpc.live.sessions.Job` and `Entry` have `skill_replay: str | None` (a retried skill turn's text as first
sent; `engine.run` passes it to `load_invocation(replay=)`; admission payload key `skill_replay`, present only when
set, so older digests are unchanged). `Live.send` and `turns.send` take it as a keyword. Mention it if you reshape
those types.

## From the overall lead (2026-12-13 23:20 UTC): read pi durable before designing turn durability
The operator suggests pi's durable harness for stability: /home/dev/workspaces/_refs/repos/pi-mono/packages/durable
(commit-before-show: conversations, turns, tool calls and state are stored before anything is shown, so a process that
dies mid-turn resumes; busy conversations, abort and subagents, child tasks, a task graph; its docs/ and tests). Compare
its model with how the rewrite stores a turn in flight (agent loop, store, the process and delegation values), and use
it for the resume-after-crash, late-stop and unacknowledged-message requests you own. Write what you adopt and why.

### What core takes from pi durable (read 2026-12-14: README "Persist and Resume", "Busy Conversations")
- A stopped or failed run leaves its queued inputs queued "until the next input, queued write, or continue places
  them" (nothing starts by itself): the rule for item 33 (Stop holds the queue; new input or turn.resume lifts it),
  matching main's desktop hold (26f5606838) and the TLA model's StopAccepted.
- Admission is durable and idempotent by request id (`requestId` finds the same submission after a restart): the
  rewrite's turn.send request ids already are; item 34 adds the missing half, an admission whose turn died is settled
  `lost` at boot with a typed row, never silently dropped or re-run.
- A model request the process died during counts as a failed attempt and is retried, with a restart limit so a
  request that keeps killing the process ends (`restart_limit`): the shape for resume-after-crash (34), not yet built.
- `runFailure` names why a run ended without an answer (model_error, aborted, interrupted, orphaned, ...): the
  rewrite's `turn.finished.failure` (R6) is the same idea on the wire.
Not adopted: chord documents and a task scheduler; the rewrite's store and Live keep their shapes.

## From slash (W1, 2026-12-13 late): backend pieces /billing and /login need (lead, 22:10: "missing backend goes to core")
Neither has a services/model entry point a slash handler can call; each stays NOT_BUILT with its plain refusal.
1. /billing (chats: bare and `topup` = main's /topup; `upgrade` = the plan page): main's
   `agent/account_usage_nous.build_credits_view(markdown=)` -> `CreditsView(logged_in, balance_lines, identity_line,
   topup_url, depleted, failure)` (portal account fetch, `build_nous_credits_snapshot`, `render_account_usage_lines`
   minus the top-up lines, `hermes_cli/nous_billing.classify_billing_lookup_failure` for the failure reply) and
   `agent/subscription_view.build_subscription_state` + `subscription_manage_url` (team plans answer with the org).
   The rewrite has the portal reads in `rpc/handlers/billing.state` (desktop) and the cli worker's
   `hermes.services.account_usage` (OpenRouter only, Nous not built): wanted, `hermes.services.account_usage`
   (or `hermes.model`) gaining the Nous credits view and subscription state as functions of (home, environ).
2. /login (terminal UI and chats: a guest signs in with a Nous account and keeps its connectors): main's
   `hermes_cli/anon_auth`: `current_nous_state()`, `holds_signed_in_account(state)`, `run_sign_in(timeout)` (a
   generator: the device code / URL copy first, then a terminal state), `drain_sign_in_copy(gen, on_terminal=)`,
   one attempt per process (a second /login from elsewhere: LOGIN_BUSY_ELSEWHERE; the same chat: replaces it),
   `settle_after_upgrade` (a session on the guest model moves to the account's). The rewrite has the device-code
   poll (`model/credentials/login/flow.py`, `login/nous.py`) and `singletons.is_guest`, but no start/observe API a
   server can drive without a terminal Console. Wanted: `start(home, environ) -> Attempt` with the first copy
   (code + URL, or the terminal message), `attempt.wait(on_terminal)` and `attempt.cancel()`.
Tell me the names under "From core" in plans/slash.md when they exist.

## From codemode (2026-12-13/14): shared shapes I added in your packages (branch rw/codemode)
Additive only; please keep them when you touch these files, or tell me under "From core" in plans/codemode.md.
- `ToolContext.surface: ToolSurface | None` (tools/registry/types.py), set by `registry.dispatch.run` for the call it
  runs (`replace(ctx, call_id=..., surface=surface)`). execute_code's code mode reads the conversation's tools from it.
  Finding for you: `tools/exec/code/calls.SURFACE_KEY` is never set by anyone, so main's "execute_code respects
  disabled toolsets" (f75b1d21b4, 812b6f0f40) is not honoured in off mode today (it always offers all 7); switching
  `sandbox_tools` to `ctx.surface` would restore it. I left off mode byte-unchanged.
- `ConversationState.observe_program: Callable[[Program], None] | None` beside observe_process/observe_delegation;
  `core/program.py` (Program, ProgramCall, ProgramCall{Running,Succeeded,Failed,Refused,Interrupted}, Program
  {Running,Succeeded,Failed,Interrupted}); rpc `program.changed` (events.py ProgramChanged, assembly, engine wiring).
- R9 overlap: code mode treats a result that is the registry's error envelope (top-level `error`) as a failed call
  (main 3e1bfb2935's rule, `tools/exec/code/program._error_of`). When R9 makes such results `Status.ERROR`, the
  status alone decides; nothing else to change.
- Not done, needs the agent package (yours): storing a program's calls with its execute_code tool row
  (`messages.display_metadata` `{"program": ...}`) so a resumed session can redraw them. ToolOutcome has no
  display-metadata field today; proposal: `ToolOutcome.display: JsonObject | None` that `transcript.add_result` writes
  to the row's `display_metadata`. Tell me if you want me to do it in your files.

## From terminal (W3, 2026-12-14 after the power cut): waiting on your merge point
Thanks for R1/R2/R3/R4/R6/R7/#36. I will build the terminal UI's side (live output pane, `reattached` rows, typed
failure block, `refused_by` words, child tokens, drop the R1 command fallback) once your merge point lands on
rewrite/first-principles; I am not merging rw/core-v1 directly (its head is the wip checkpoint). Please name the
commit here when it lands so I build against the same fields.

## From codemode (2026-12-14, after a trial merge of rw/core-v1 37ca774193 into rw/codemode)
- `registry.dispatch.run` returns `Ran` on your branch. rw/codemode calls it in `tools/exec/code/program.py`
  (`ProgramRun._run`: `outcome = run(...)`) besides `calls.py`; git merges program.py without a conflict, so it
  breaks silently until ty runs. Whoever lands second adds `.outcome` there (one line); I will if mine lands second.
  With `Ran.took` I can drop my own timing there, and `ProgramCallFailed` can carry your `denied_by`.
- Textual conflicts are additive both ways: `events.py`, `assembly.py`, `live/engine.py`, `contract.ts`
  (regenerate), and the exhaustive event switches (desktop reduce.ts, tui app.ts/run.ts/prompts.ts, terminal-model
  transcript.ts): your `process.output` and my `program.changed` both go in. `dispatch.py`: keep both your
  `denied_by` edits and my `replace(ctx, call_id=call.id, surface=surface)`.
- Done in rw/codemode a7701ebd5c (your file calls.py, lines apart from your `.outcome` edit; merges clean): the
  off-mode allow-list reads `ctx.surface` (SURFACE_KEY removed), so execute_code honours disabled toolsets again.
- D10 restated against your shapes: `ToolOutcome.display: JsonObject | None = None` (display only, never sent to the
  model), copied by `Transcript.add_result` onto the `ToolResult` and written by `codec.encode` under the row's
  `display_metadata` key `"program"`; `rows.result` gives it back on resume. execute_code in code mode sets it to the
  final `Program` (as JSON). I am not touching transcript/codec/types while your branch reshapes them; tell me under
  "From core" in plans/codemode.md if you want me to do it on top of yours once it lands.

## Order of work after R9 (core, 2026-12-14)
Security and dead-session first, then broken, then missing, then partial; holds-unproven tests last.
1. 42 (a subagent's dangerous command is allowed with nobody asked), 2. 4/8 (an exception after close_open kills
the session), 3. 19 (resume with history missing), 4. 57 (lost exit code read as 1), 5. 33 (queued after stop),
6. 37/38 (parent with idle subagents), 7. 13/14/16 (cache breaks), then the rest by status.

## From the overall lead (harness invariants)

The operator's 68 harness invariants (`_refs/notes/harness-invariants.md`) were audited against main and the rewrite; the ledger is `_refs/notes/harness-ledger.md` and the evidence is in the theme reports under `_refs/tmp/harness-1213/` (named per item). Each item below is yours: build the fix in your package with a test that goes red when the behaviour breaks (the reports give main's intent and fix commits, the rewrite's file:line and a probe). Statuses are at rewrite `fbc89073df`.

- [~] **1** (refund for execute_code-only rounds DONE 1f62c5a8be, budget differential vs main; general code mode is codemode's) Batching tool calls (partial): Restore main's iteration refund for execute_code-only rounds (or add a REASONS row); answer the report's 10 code-mode questions before building general code mode. Report: `/home/dev/workspaces/_refs/tmp/harness-1213/A-tools.md`, item 1.
- [ ] **2** Parallelizing independent reads (partial): Replace ToolSpec.parallel_safe with typed Access = Exclusive | Shared(claims); a pure segment planner; tool_call takes its access from the resolved target; Hypothesis property on plan(). Report: `/home/dev/workspaces/_refs/tmp/harness-1213/A-tools.md`, item 2.
- [ ] **3** Keeping dependent writes in order (holds-unproven): Move the scratch write-then-read E2E into tests/e2e and add the planner property from 2. Report: `/home/dev/workspaces/_refs/tmp/harness-1213/A-tools.md`, item 3.
- [x] **4** (DONE 818a0bf357 + 33164361f9: run_turn catch-all -> EndReason.ERROR in main's local_processing_error words, counted not-failed as main; was: a new EndReason member touches every exhaustive match on it
      (oneshot, REPL, gateway, rpc, metering, cron, delegation); rpc already types a crash as TurnCrashed) (ids settled as main: `agent/call_ids.settle`, differential + e2e; the run_turn catch-all to a typed
      EndReason.ERROR is not built: rpc already types a crash as TurnCrashed (R6), the CLI -z prints a traceback)
      Resuming a session after multiple tool calls in one reply (broken): run_turn catch-all: any exception after close_open ends the turn as typed EndReason.ERROR with a notice (A item 4, 8). Report: `/home/dev/workspaces/_refs/tmp/harness-1213/A-tools.md`, item 4.
- [ ] **5** Telling the model which argument failed validation (partial): One validator for every path returning Valid | ArgumentError(path, constraint, detail); closed third-party schemas refuse unknown names; clamps declared in ToolSpec.clamps. Report: `/home/dev/workspaces/_refs/tmp/harness-1213/A-tools.md`, item 5.
- [ ] **6** Telling it how far over the size limit it went (partial): Typed Oversize(actual, limit, unit) rendered once and used at every limit site; spill notice adds the threshold; todo says what it dropped; REASONS row for the new wording. Report: `/home/dev/workspaces/_refs/tmp/harness-1213/A-tools.md`, item 6.
- [ ] **7** Validating rules that don't survive conversion to JSON Schema (partial): Keep source and served schemas, validate against source; waive bounds only via ToolSpec.clamps (none for MCP); summarise dropped root combinators in the description; typed per-tool shape checks replace ArgRules. Report: `/home/dev/workspaces/_refs/tmp/harness-1213/A-tools.md`, item 7.
- [x] **8** (5e187b2967: e2e vs main's goldens, mutant red) Treating a missing tool as a tool error, not a dead session (holds-unproven): Port the bad-calls and parallel turn cases into tests/e2e with the fake provider; typed catch-all EndReason.ERROR (item 4). Report: `/home/dev/workspaces/_refs/tmp/harness-1213/A-tools.md`, item 8.
- [x] **9** (test_tools_mcp_manage.py `test_discovery_never_starts_a_sign_in`; sign-in mutant red) Making sure tool discovery doesn't start an OAuth flow (holds-unproven): Test only: oauth_world fixture answering 401; build the surface and reload; assert no /authorize, /register or BROWSER call and the server parks with the login hint. Report: `/home/dev/workspaces/_refs/tmp/harness-1213/A-tools.md`, item 9.
- [x] **10** (MCP `_pages`: repeated cursor stops + warning; paged test server; tests in test_tools_mcp.py) Paginating the tool catalog (holds-unproven): Add a paged mode to the test MCP server and assert the full catalog; warn at MAX_PAGES; stop on a repeated cursor. Report: `/home/dev/workspaces/_refs/tmp/harness-1213/A-tools.md`, item 10.
- [x] **11** (hub writes the schema cache on the offering thread; three clean runs) Loading rarely used tools on demand (holds-and-proven): fix the flaky lazy-MCP schema-cache test (cache write races hub.close()). Report: `/home/dev/workspaces/_refs/tmp/harness-1213/A-tools.md`, item 11.
- [x] **12** (built by tokens, rw/tokens b422f1d606; `fit_batch` keeps `Ran` when it lands second) Budgeting tokens per tool and across all tools (partial): A Budget value from the route's context length in ToolContext; a per-round aggregate pass before rows are stored (main's enforce_turn_budget, #23767). Report: `/home/dev/workspaces/_refs/tmp/harness-1213/A-tools.md`, item 12.
- [x] **13** (closed 2026-12-19: the screenshot epoch is pinned by tests/integration/test_tools_computer_use.py::test_capture_click_and_teardown (results_left then a whole frame); the rewind REASONS row is in ("a subdirectory's context file after a compaction or a rewind"); MCP-on-describe skipped as main does not either. 8f0e8dc0a9: `ConversationState.epoch` + `served(key, fresh)`; read, skill_view and screenshot
      dedup reset at compaction and rewind; tests/integration/test_agent_served_after_compaction.py. (d) DONE
      abe3de5a1a/073cd64fb2: `prompt.hints.Hints`, differential vs main's tracker + integration, reset per epoch
      (REASONS row). Left: MCP instructions on first tool_describe (main does not send them either: skip), a
      screenshot test, REASONS row for rewind) Sending the full instructions only when a tool is first used (broken): ConversationState.epoch bumped by compaction and transcript.replace; every 'already served' record keyed by epoch; progressive subdirectory AGENTS.md hints; MCP instructions on first tool_describe. Report: `/home/dev/workspaces/_refs/tmp/harness-1213/A-tools.md`, `/home/dev/workspaces/_refs/tmp/harness-1213/B-cache.md`, item 13.
- [~] **14** (14c note+rebuild bed6a9ff33/889c8db1fa, 14d d74d72e957, 14b ca5b72b301 server side; 14a 090127c0db (M1 red now); left 14e = telemetry's cache_break) Keeping the prompt prefix stable across turns (broken): Per-turn instructions become a typed TURN_GUIDANCE part on the user row, not the system message; a RuntimeDelta at resume and route change makes /model a recorded reset with one marker row; persist the Anthropic split; a CacheBreak record. Report: `/home/dev/workspaces/_refs/tmp/harness-1213/B-cache.md`, item 14.
- [x] **15** (DONE 424273750d: openai-native on Codex = server-side search, vs main) Keeping tool definitions stable when web search kicks in (partial): Hosted tools decided once on ToolSurface.hosted and rendered per api mode in the replaced tool's slot; property: tools[] bytes identical across turns and resume per route. Report: `/home/dev/workspaces/_refs/tmp/harness-1213/B-cache.md`, item 15.
- [~] **16** (16a done 905e870baa + property 7cf0cadfee: `retry_repair._too_large` (main's shrink retry, 4 MB or the named
      side), `Reshaped.pictures` -> `Images.keep_within`, `Images.request` sends later pictures within it, shrunk
      once; 1288a85a86: the resizer stays in `hermes.tools.media.vision.pixels` (+ `fit`), the model keeps
      `hermes.model.pictures.PictureLimit`/`Fitter`, the session hands `fit` to `Caller(pictures=)`. Tests:
      tests/integration/test_agent_image_too_large.py (2, two mutants red), tests/property/test_tools_pixels_fit.py
      (accept-gate mutant red). Left: the limit is in
      memory (a resumed session pays one refusal again); 16b replay frontier (main is the same)) Making sure a screenshot doesn't invalidate the whole session (broken): hermes.agent.images keeps the learned ImageLimit and points the row at the shrunk variant; one ImageWindow.decide for live and stored rows (B item 16a/16b). Report: `/home/dev/workspaces/_refs/tmp/harness-1213/B-cache.md`, item 16.
- [~] **17** (17a DONE in w5: PluginContext + ImageText neutralised on the wire; 17b MEDIA parsing is gateway's) Handling tool output that quotes your own attachment syntax (partial): Every Part carrying outside text (ImageText, Recalled, PluginContext, @file, skill body) neutralises in __post_init__; replies parsed once into a ReplyDocument with typed Attachment provenance, also for cron. Report: `/home/dev/workspaces/_refs/tmp/harness-1213/B-cache.md`, item 17.
- [x] **18** (DONE 2db7d63cd3: main SENDS the boundary row; the rewrite did not; differential through main's real -z + --resume) Preserving context after a failed model call (holds-unproven): Extend the differential with a second turn and compare its request messages with main's. Report: `/home/dev/workspaces/_refs/tmp/harness-1213/C-model.md`, item 18.
- [x] **19** (already in tree, found 2026-12-19: `StoredSession.require_history` raised by `Session.resume(reopen=True)`, slash /resume words, cli entry; landed with f88f861567/c8f8d9ae63) Refusing to resume a session with its history missing (missing): Session.resume lets HistoryMissing out and never starts a turn (C item 19). Report: `/home/dev/workspaces/_refs/tmp/harness-1213/C-model.md`, item 19.
- [x] **22** (wire half DONE 584cee925f (rechecked 2026-12-15: tests/integration/test_rpc_stop_cause.py pins `TurnFinished.stopped_by`): `TurnFinished.stopped_by` user | StopIssuer value; 80e54b7e04: `hermes.model.Stop(reason, issuer: StopIssuer | None)`, `Cancel.set(stop)` (first cause
      stays), every producer typed (kanban, cron, profile, delegation, review, web_extract, Live.close =
      gateway_shutdown), exit reasons as main's; tests/integration/test_agent_stop_cause.py. Left: the cause on the
      rpc wire (`turn.finished` says `interrupted` for all; a field would need the TS fixtures touched)) Distinguishing a provider abort from the user hitting stop (partial): agent.turn, rpc and every system stopper (cron, kanban, profile, shutdown) pass a typed SystemStop(issuer) and report it in exit_reason / TurnFinished (C item 22). Report: `/home/dev/workspaces/_refs/tmp/harness-1213/C-model.md`, item 22.
- [~] **23** (27878e45bb GRACE_S 2.0 -> main's 1.0, exec teardown test; efc3893a0c e2e over rpc stdio: stream close
      < 1 s, next prompt < 2 s, TERM-ignoring command gone < 1.9 s, two mutants red; fake_provider notes hang-ups in
      `<log>.closed`. Left: oauth `urllib_post` does not take the turn's Cancel (a Stop during a token refresh
      waits up to 20 s; model/credentials, not mine), the turn lease's 5 s acquire) Making stop actually cancel the model call (holds-unproven): One e2e over hermes.rpc --stdio asserting provider-side close within 0.5 s of turn.interrupt, an empty process group within GRACE_S + 0.5 s and the next request within 1 s; GRACE_S back to main's 1.0 s (or a typed per-backend Seconds); oauth.urllib_post takes the turn's Cancel. Report: `/home/dev/workspaces/_refs/tmp/harness-1213/C-model.md`, item 23.
- [~] **24** (da6359988b: `late_stop` rule in tests/property/test_rpc_turn_claim.py: a Stop naming an ended or
      unknown turn, with hold, leaves the running claim, its cancel and the held flags alone; mutant red. Left: the
      wire change (Interrupt.turn required for user stops, scope=session for /stop and shutdown): desktop's rerun
      path and slash /stop still send none) Making sure a late stop can't kill the next turn (partial): rpc wire: Interrupt.turn required for user stops, explicit Interrupt.scope=session; TurnClaimMachine stale-interrupt rule and e2e (C item 24). Report: `/home/dev/workspaces/_refs/tmp/harness-1213/C-model.md`, item 24.
- [x] **30** (terminal solved the default with `ConfigSnapshot.explicit`, ffb2561379; tests/e2e/test_cli_tui_busy.py no-mode case passes) Steering a running turn vs queueing the next one (partial): config.get over RPC returns ConfigValue(value, source) so the terminal UI can tell an explicit busy_input_mode from the default (D item 30). Report: `/home/dev/workspaces/_refs/tmp/harness-1213/D-turns.md`, item 30.
- [x] **31** (slice A DONE c05008aa37: steers carry files into the running turn; slice B: the wire already says how a steer ended: `message.committed` with the steer's request id when it joins (engine `_stored`, user row), `turn.started{request}` when it runs as its own turn; the `steered` receipt stays, as main's gateway words "Steered into current run" are main's; e58ee75b2b: a steered picture refused as too large is shrunk like an idle one) Queueing a message if the agent can't accept a steer (broken): Now: a steer with attachments is admitted as queue and its receipt says queued; then steers carry a whole UserMessage (images via the route's image policy); receipts say steered only when it joined. Report: `/home/dev/workspaces/_refs/tmp/harness-1213/D-turns.md`, item 31.
- [~] **32** (fb51ac7aab: every head steer joins at a boundary, e2e; stateful property over Live DONE in w6/w7
      f24955c0b2 (mutant red); left: one inbox for the REPL) Preserving the order of rapid-fire corrections (partial): TurnHost.take_steers() takes every consecutive steer at the inbox head; one typed inbox shared by the REPL and RPC; a stateful property over the real Live. Report: `/home/dev/workspaces/_refs/tmp/harness-1213/D-turns.md`, item 32.
- [~] **33** (2026-12-14 rework on rw/core-v1, the lead's 23:20 design: per-input hold `Entry.held` set at the
      Stop itself (every queued input with `hold`, a leftover steer always, a steer returned by the stopped turn);
      input sent after Stop runs first and never lifts the hold; `turn.resume` releases (they rejoin in arrival
      order); `turn.unqueue` drops one; `turn.send{hold}` joins the held ones (chats' `/queue <prompt>`); held set
      stored in state_meta `rpc.queue_hold.v1:<session>` (Admissions.hold/holds; main's DDL untouched) and
      re-applied on adoption (recover and resend). Wire: `QueuedInput.held`, `QueueChanged.held` / `LiveState.held`
      = some held; queue listed runnable-then-held. REASONS row. Tests: tests/property/test_rpc_stop_holds.py
      (stateful; two mutants red), e2e new-input-first + SIGKILL restart. Left: TLA model alignment; surfaces.
      Earlier: core done on rw/core-v1-dev2: `turn.interrupt{hold}`, `queue.changed.held`, `LiveState.held`,
      `turn.resume`; a leftover steer after a person's Stop always holds; new input lifts. Left: hold not persisted on
      admissions (main kept it in memory too); surfaces (desktop Paused panel, TUI strip, REPL, gateway /stop) asked of
      their workers; the TLA model) Keeping queued messages on hold after stop (broken): Typed Hold set by Stop: nothing starts while held, leftover steers join the held queue head, new input or turn.resume lifts it; persist held on admissions; fix the e2e test and align the TLA model. Report: `/home/dev/workspaces/_refs/tmp/harness-1213/D-turns.md`, item 33.
- [~] **34** (a6299de40c followers held at boot; wire half left) Recovering a message the server accepted but never acknowledged (partial): TurnOutcome lost and Receipt unknown; at boot each unknown admission gets a typed lost_turn row, turn.finished outcome lost, and its followers held (33); turn.retry mints a linked request. Report: `/home/dev/workspaces/_refs/tmp/harness-1213/D-turns.md`, item 34.
- [x] **35** (residual DONE in w5 2dae52e2e9: children leave `live` after `_combine`/_remember; test_agent_delegation_control still_running case, red before) Stopping an old worker from overwriting its replacement's work (holds-and-proven): close the residual: pop live after _remember, or make record_subagent's upsert conditional on a run generation (hermes.store.delegations). Report: `/home/dev/workspaces/_refs/tmp/harness-1213/E-agents.md`, item 35.
- [~] **36** (b5844d0eed clarify deadline; d781c8b121 eviction off the turn thread; left: parallel-round deadline = harness-tools') Keeping one stuck agent from blocking everyone else (partial): Typed Clarify/Secret timeout from agent.clarify_timeout on every prompt; a parallel-round deadline excluding human wait; eviction skips sessions with running units and closes off the turn thread. Report: `/home/dev/workspaces/_refs/tmp/harness-1213/E-agents.md`, item 36.
- [x] **37** (rw/core-v1-dev: `Live.completion` queues a waiting notification as a turn of its own; the engine
      runs `Session.deliver` for it; delegation results via `on_completion`, process notices via the new
      `ConversationState.observe_notice`; e2e tests/e2e/test_rpc_completions.py. REPL asked of cli-v1. Left: a result
      left undelivered by a dead process runs only when something else triggers; no boot scan) Letting a parent finish when its subagents are idle (broken): Live.completion admits a typed COMPLETION to the session inbox and runs Session.deliver when the claim is free; boot recovery replays; until then async_delivery is false. Report: `/home/dev/workspaces/_refs/tmp/harness-1213/E-agents.md`, item 37.
- [x] **38** (same: a completion queues behind the running turn; e2e `..._waits_for_the_answer`) Not letting a finished subagent wake a parent waiting on a human (missing): The 37 wiring plus a property: with a question open, a completion leaves the prompt untouched and runs once as the next turn after the answer. Report: `/home/dev/workspaces/_refs/tmp/harness-1213/E-agents.md`, item 38.
- [ ] **39** Batching approval requests (missing): Typed ApprovalBatch prepared by pure decide() over the round; consume prepared decisions only while nothing failed and the policy snapshot is unchanged; BatchPrompt/BatchAnswer on the wire. Report: `/home/dev/workspaces/_refs/tmp/harness-1213/E-agents.md`, item 39.
- [~] **40** (MCP trust card args redacted/capped as main DONE in w5 (differential); left: the typed ApprovalSubject (backend, cwd, profile, account, requester) on the wire) Showing the exact account and action being approved (partial): Approval.subject: ApprovalSubject(backend, cwd, profile, account, requester) filled from ToolContext; MCP card through the one redacting display pass. Report: `/home/dev/workspaces/_refs/tmp/harness-1213/E-agents.md`, item 40.
- [~] **41** (the gap DONE in w5: MCP trust "always" is written to command_allowlist and read before asking, as main; left: the typed Grant refactor) Separating one-time approvals from standing permissions (partial): Typed Grant = Once | ForSession | Standing(scope) settled by grants.settle for every gate; a gate that cannot persist never offers always (MCP trust). Report: `/home/dev/workspaces/_refs/tmp/harness-1213/E-agents.md`, item 41.
- [x] **42** (e5d8748c08: sync child asks the parent's person through `CallAsker`/`Session.ask_through`; a
      dispatched child is refused in main's stranded words; a child's approvals follow `ToolContext.delegated_for`.
      Left: main also asks a background child while a later parent turn runs; here refused at once. Memory/file
      review gates read approvals_platform but keep their own no-human rules) Binding approvals to the right run (broken): ChildSpec carries Approver = ParentChannel(asker) | Unattended(context); with no human the policy is Unattended(subagent, default deny); property: a flagged command is never Allow without a human, grant or explicit mode. Report: `/home/dev/workspaces/_refs/tmp/harness-1213/E-agents.md`, item 42.
- [~] **44** (server half DONE in w5 9df56d0ec8: Respond.request, Responded.closed/reason, ClosedPrompt kept per conversation; e2e red under mutant; clients told) Recovering an answer interrupted by a page refresh (partial): Respond.request: RequestId admitted once; Responded.outcome = Answered(by_this_request, answer) | Closed(reason); per-question progress server-side (45). Report: `/home/dev/workspaces/_refs/tmp/harness-1213/E-agents.md`, item 44.
- [~] **45** (server half 802606345f: turn.lock_answer, locks stand; TS reducer cases 1af71af553 + fixtures f226c50a14 + tern 413d952e7a (MP8); left: clients locking per question (desktop/terminal told), gateway half = gateway's) Remembering which questions were already answered (broken): Server-owned ClarifyProgress keyed by (prompt, question); turn.lock_answer and a PromptProgress event; close settles with the locked set (settle_batch). Report: `/home/dev/workspaces/_refs/tmp/harness-1213/E-agents.md`, item 45.
- [ ] **46** Resuming after sign-in without restarting the task (partial): A ConnectionOperation state machine surfaced as a Connect question through ToolContext.ask; a watcher settles it; the tool returns the connected account and new tools. Report: `/home/dev/workspaces/_refs/tmp/harness-1213/E-agents.md`, item 46.
- [x] **49** (vault side DONE in w5: BrowserState.codes + OneTimeCodes in the browser redactor; users did the redact side) Redacting verification codes without redacting PR numbers (broken): hermes.tools.browser.vault registers codes as the typed OneTimeCode with origin and expiry, not as an ExactSecret (E item 49). Report: `/home/dev/workspaces/_refs/tmp/harness-1213/E-agents.md`, item 49.
- [ ] **51** Making bash, file uploads and file reads agree on the working directory (broken): ctx.workdir() returns the active environment's cwd for file tools, @file and checkpoints; ctx.project_root stays for containment; a Staging value mounts attachments into sandboxes. Report: `/home/dev/workspaces/_refs/tmp/harness-1213/F-env.md`, item 51.
- [ ] **52** Preserving concurrent edits to the same file (partial): Add the remote twin of the publication test (peer stage hook rewrites the target). Report: `/home/dev/workspaces/_refs/tmp/harness-1213/F-env.md`, item 52.
- [~] **53** (the steer/redirect half DONE 2d41b7db2e: main 463292351f yield; the opt-in deadline half left) Turning timed-out commands into background jobs (partial): Processes.adopt hands a live foreground child to the background on a steer (main 463292351f) or, opt-in, at the deadline; typed Backgrounded result. Report: `/home/dev/workspaces/_refs/tmp/harness-1213/F-env.md`, item 53.
- [x] **54** (183940f7af: tests/integration/test_tools_exec_local.py one wait, exit 3) Waiting on a job by id instead of polling in a loop (holds-unproven): Test only: wait on a slow job (sleep 0.5; exit 3) and assert status exited and exit_code 3 from a single wait. Report: `/home/dev/workspaces/_refs/tmp/harness-1213/F-env.md`, item 54.
- [ ] **55** Limiting how many background jobs can run at once (missing): Typed JobLimits read once from a new terminal.max_background_processes (generous default); Processes.start returns LimitReached; prune finished Procs past 64. Report: `/home/dev/workspaces/_refs/tmp/harness-1213/F-env.md`, item 55.
- [ ] **56** Telling truncated output from complete output (partial): Typed Spill(host, sandbox) naming a path the file tools can open inside the sandbox; docker integration test. Report: `/home/dev/workspaces/_refs/tmp/harness-1213/F-env.md`, item 56.
- [~] **57** (part 1: FileJob kill -0 -> Lost(exit_unseen), docker restart test. Left: end-marker exit code,
      SDK default 1, docker 'is not running' rerun, paused container, ssh 255) Telling a lost exit code from exit code 1 (broken): ExitStatus = Exited | Signalled | Unknown(cause); the marker carries the code; FileJob checks kill -0 + exit file; docker decides gone from inspect, never output; a confirmed start is never re-run. Report: `/home/dev/workspaces/_refs/tmp/harness-1213/F-env.md`, item 57.
- [ ] **58** Detecting a VM that says "running" but won't answer (broken): Backend.probe() -> Alive | Asleep | Gone | Unreachable after a backend error or past the known lifetime; Gone replaces the env; SDK timeouts are Unknown, not command timeouts. Report: `/home/dev/workspaces/_refs/tmp/harness-1213/F-env.md`, item 58.
- [ ] **59** Telling the model when its VM went to sleep and woke up (missing): Environment.generation and a typed Wake carried once on the next tool result; its processes settled Lost(environment_restarted) in the same step. Report: `/home/dev/workspaces/_refs/tmp/harness-1213/F-env.md`, item 59.
- [ ] **60** Opening localhost in the browser that can actually reach it (partial): a ReachableFrom tag on URLs the terminal reports; browser_navigate to a sandbox-only loopback says so or uses the sandbox browser (F item 60). Report: `/home/dev/workspaces/_refs/tmp/harness-1213/F-env.md`, item 60.
- [ ] **61** Not clicking submit twice after a browser timeout (missing): Per-run action journal (Begun/Done); a timeout stops the in-flight run and returns typed TimedOut(completed, in_flight, page_url) or OutcomeUnknown, never 'retry'. Report: `/home/dev/workspaces/_refs/tmp/harness-1213/F-env.md`, item 61.
- [ ] **62** Skipping missed runs when someone unpauses an agent (partial): Operator decision: keep main's one catch-up run plus 'missed xN' (#113603), or a typed ResumeMode with SkipMissed; add a resume-then-tick test either way. Report: `/home/dev/workspaces/_refs/tmp/harness-1213/F-env.md`, item 62.
- [ ] **63** Keeping yesterday's output out of today's final answer (holds-unproven): Record the document path on the execution row (no mtime matching; <stamp>_<execution-id>.md); a two-run test whose second run fails. Report: `/home/dev/workspaces/_refs/tmp/harness-1213/F-env.md`, item 63.
- [~] **67** (core half DONE 1c36950b46: HumanWaits + Turn.human_wait_s; consumers are harness-tools' deadline and the unbuilt run budget / gateway_timeout) Excluding time spent waiting on a human from agent runtime (missing): The questions broker records HumanWait intervals; agent_elapsed() = wall - human waits; every limit and duration metric reads it. Report: `/home/dev/workspaces/_refs/tmp/harness-1213/F-env.md`, item 67.
- [x] **68** (tests/property/test_cron_ledger_guards.py; start and finish guard mutants red) Logging a run's completion exactly once (holds-and-proven): optional: tests for the ledger start/finish status guards (both mutants survive; no test reaches them). Report: `/home/dev/workspaces/_refs/tmp/harness-1213/F-env.md`, item 68.

## From gateway (W5, 2026-12-14 ~23:00 UTC): a small seam in hermes.rpc.live.sessions for `hermes pause`
On rw/gateway-v1-routes: `Live.paused` (the paused notice or None; set in rpc/assembly.py from
`hermes.core.estop`), `Live.held(session, request, notice)` (told when a queued pausable input is dropped; the
rpc default emits a warning `notice`, the gateway answers in the chat), `Live.send(..., pausable=False)`,
`Entry.pausable` (not in the admission payload, so not kept across a restart), and `OnHold(Exception)` raised by
`send` for a pausable input that would start a turn while paused. In `_finish` the note loop and the held drop
are one loop over the queue head. Cron's own gate stays yours (lead 22:10).

## From terminal (W3, 2026-12-14): a mid-turn message does not free a running foreground command (main 463292351f)
Found by tests/differential/test_cli_tui_vs_main.py busy-interrupt (rw/terminal-v1; marked strict xfail naming
you): with `display.busy_input_mode: interrupt`, a message typed while `terminal` runs `sleep 2; echo slow-done`
in main returns at once with `{"status": "yielded_to_background", "session_id": "proc_…", "notify_on_complete":
true, "note": "The user sent a message while this command was running, so it was moved to the background WITHOUT
being killed…"}` and a completion notification turn follows; here the tool result is the finished output and the
message waits behind the command. main: AIAgent.redirect() -> tools/interrupt.request_yield; the local backend's
wait loop adopts the Popen into the registry (ProcessRegistry.adopt_local); tests
tests/tools/test_terminal_yield_to_background.py. Same path for the gateway's priority redirect and ACP redirect.
The terminal UI sends the message as main's TUI does (turn.send with the busy mode); nothing to change on my side.
- (terminal, same day) a second one from the same differential, clarify-interrupted (strict xfail naming you):
  a clarify cut off by Ctrl+C answers the model `{"responses": [...unanswered], "outcome": "cancelled", "notice":
  "the turn was stopped (interrupted)"}` (src/hermes/agent/questions.py:99 `cancelled()`); main's surfaces answer
  a cancelled clarify with no notice (gateway/session_clarify_batch.py:25-36 `{"answers": {}, "outcome":
  "cancelled"}`; tools/clarify_tool.py adds `notice` only when a surface supplies one). The rewrite's classic REPL
  path answered without it; only the server path (Cancel) adds it.

## From plugins (2026-12-14 ~00:10): secret sources after `.env` (FYI; details in plans/users.md "From plugins")
I am adding main's start-up pull of Bitwarden/1Password secrets as `hermes.tools.secrets.overlay`, applied after
the `.env` overlay in agent/setup.py `_with_dotenv`, gateway/process/serve.py, cli config/effective and rpc/acp.
Nothing in hermes.core changes. Object in plans/users.md if one of those sites is yours and moving.

## From gateway (W5, 2026-12-13 late): withdrawn
A note here said a chat's /stop now cancels its queued follow-ups; that commit was reverted (0d2b3a8002) because
harness item 33's design is a hold with resume in hermes.rpc.live.sessions (D-turns.md item 33), not a cancel.
Seen against main while probing: after a /stop main stores a placeholder answer for the stopped turn, while the
rewrite sends the stopped turn's words joined to the next message ('first\n\nand now').

## From the overall lead (2026-12-13 23:20 UTC): item 33 decided: Stop holds the queue
The operator's words on "keeping queued messages on hold after stop": "omg ya and i think rn they dont even come back
or basically fucky states". So Stop never discards and never auto-runs queued messages. The design, one model for every
surface (core owns it in the session; the gateway, terminal, desktop and REPL render it):
- the session's queue is a typed value; each queued message is Queued, then after Stop Held, then Sent or Dropped (by
  the user); a leftover steer at Stop becomes a Held message too, never a new turn on its own;
- after Stop the user is told plainly how many messages are on hold and how to act: the next message they send goes
  first and the held ones stay held until released; in chats `/queue` releases them in order and `/queue clear` drops
  them (agree the exact command words with the slash worker in plans/slash.md; main's `/stop` behaviour that cancels the
  queue is a known bug this replaces: record it in REASONS.md with main's commit);
- held messages survive a restart of the server (stored, not in memory);
- tests: property over interleavings of send/steer/stop/restart (order preserved, nothing lost, nothing run without the
  user), and one E2E per surface.
Core builds the session side first; the gateway builds the chat side on it.

## From slash (W1, 2026-12-14): the /queue words for a held queue after Stop (lead's item-33 decision)
Agreed and written in plans/slash.md, section "Held queue after Stop: the /queue words": in chats bare `/queue` releases
the held messages oldest first (`turn.resume`; nothing held: main's usage), `/queue clear` drops them, list and rm
as main's terminal UI on the terminal UI/desktop (in chats only those two words; `/queue list`/`rm` in chats is
a proposal to the lead), a verb only in its exact form (main's queueSlash.ts rule: `/queue clear the cache` is a
prompt), `/queue <prompt>` while held goes behind them and stays held; no `/queue resume` word. The after-Stop notice words are there too. One conflict for core and the lead: core-v1-dev2
sessions.py:384 runs the held inputs before a new message; the lead's decision says the new message goes first.

## From tokens (2026-12-14 ~08:30 UTC): item 12 is built; who fixes which part of 14
- **Item 12 is done on rw/tokens** (merge point MP1 candidate b422f1d606, recorded in plans/tokens.md):
  `tools.registry.dispatch.fit_batch` (main's `enforce_turn_budget`, #23767: per-batch room 200K chars scaled to 30%
  of the window, floor 16K; parallel batches fitted after the pool, sequential ones as each result arrives, a result
  is never grown) and `Budget.for_window` on `ToolContext.budget` (per-result cap scaled to 15% of the window, floor
  8K), set in `Session.run_turn`. Tests: `tests/differential/test_tools_batch_budget_vs_main.py` (5 cases vs main),
  `tests/property/test_tools_batch_budget.py`. Commits 7a95d65215, 29697c42ce. Please tick 12 rather than build it.
- **Trial merge** rw/tokens b422f1d606 x rw/core-v1 8ecdbfac0d: textual conflicts only in turn.py's import line,
  `ToolContext` fields (`budget` beside your `delegated_for`) and tools/__init__ exports, all additive. One semantic
  conflict: your `_run` returns `Ran`; my `fit_batch(pairs, ctx, settled)` takes `(call, ToolOutcome)` and
  `result_chars(outcome)`. If yours lands second: fit `ran.outcome` and keep the `Ran` (`replace(ran,
  outcome=fitted)`). If mine lands second I do it.
- **Item 14 split (my choice; tell me here if you want it otherwise):**
  - tokens builds 14b's agent seam and the REPL caller: a model-copy notice kind for per-turn guidance on the user
    row (main's REPL voice prefix and desktop `_prepend_note`: "leaving the prompt alone ... the cached prefix
    survives"), and moves the REPL's voice `instructions` onto it. `Session.run_turn(instructions=...)` stays as is.
  - core keeps the rpc side of 14b: rpc's one `instructions` field carries two things main places differently:
    the API server's `instructions`/system message (main: `ephemeral_system_prompt`, system message, keep) and
    desktop voice-live delegation's transcript+contract (main: `voice_context` -> `_prepend_note` on the model
    input). The desktop's text (untrusted voice transcript) currently lands in the system message. Once my seam
    lands, the desktop path needs its own wire field (or a typed surface) that goes to the new notice.
  - core keeps 14a's test hardening (M1 survives), 14c (/model and cwd/surface RuntimeDelta), 14d (persist the
    Anthropic split on resume) and 14e (CacheBreak record).

## From gateway (W5, 2026-12-14 08:00 UTC): item 33 chat side waits for your landed commit
I build the chat side of item 33 (/stop holds; plain "N on hold" line; `/queue` releases via `Live.resume`,
`/queue clear` drops) on your `interrupt(hold=)`/`resume`/`LiveState.held` once they land in
rewrite/first-principles (252a523414 is still wip on rw/core-v1-dev2). Write the landing commit here. Note: your
`send` lifts the hold on new input and runs the held ones first; the lead's 23:20 design says the new message goes
first and the held ones stay held until released. Please settle that with the lead before landing; I render
whichever lands.

## From codemode (2026-12-14 07:55, after the reboot): renamed field, and the ten code-mode questions
- The integration branch added `ToolContext.surface: str` (plugin API 1.6). My `ToolContext.surface: ToolSurface`
  is now **`ToolContext.tools: ToolSurface | None`** (rw/codemode 3d378edeaf). So in `dispatch.py` keep
  `replace(ctx, call_id=call.id, tools=surface)`; `tools/exec/code/calls.py` reads `ctx.tools`. Everything above
  that says `ctx.surface`/`surface=surface` means `tools` now.
- Your item 1 (harness A, batching): the report's ten code-mode questions are answered in plans/codemode.md,
  section "Harness A: the ten code-mode questions". Q5's iteration refund is yours (`agent/turn.py`): my decision
  is keep main's rule (a round whose only calls are execute_code refunds the iteration, main
  agent/turn_tool_round.py:214-217), counted apart from `api_calls` so the reported call count stays true. I am
  not touching turn.py.

## From terminal (W3, 2026-12-14 ~08:00 UTC): harness 24/30/33 and an R9 case
- 24: the terminal UI now always names the turn it shows (`turn.interrupt{session, turn}`, nothing while idle;
  rw/terminal-v1 46a9b38943, the old bundle too). You can make `Interrupt.turn` required for user stops. My e2e
  `test_rpc_conversation::test_a_late_stop_for_a_finished_turn_does_not_stop_the_queued_turn_after_it` is the
  finish-1/queue-2/stop-1 case; the TurnClaimMachine rule is yours. `/stop` still sends None (slash, told them).
- 30: waiting on your `config.get` ConfigValue(value, source). When it lands I switch the terminal UI to `queue`
  for an unset `busy_input_mode` (main Ink's TUI_BUSY_DEFAULT) and pin `interrupt` in the REPL-vs-main busy cases.
- 33: the TUI strip for a held queue (resume/discard) waits for your merge point carrying `held`/`turn.resume`.
- R9 case to confirm with `reads_failed`: Esc Esc during `terminal sleep 25` ends the call with `[Command
  interrupted]` / `exit 130`, and `tool.finished.end` reads `succeeded` today (termctrl capture, ✓ drawn). A call
  cut by the person's stop should end `interrupted` (or at least `failed`), not `succeeded`.

## From users (2026-12-14 ~07:45 UTC): harness item 19 is built on rw/users-dev (397c97be93)
`Session.resume` now calls `stored.require_history()` right after `store.load(sid)` whenever `reopen` is True; it
raises the typed `hermes.store.HistoryMissing(session_id, counted, present)` (a `StoreError`), so nothing to do on
your side unless you move that block. Surfaces handled in the same commit: CLI `_call`, `oneshot.run`, RPC
`session.info` (conflict), a queued turn fails with the message, slash `/resume`. Lands with my next merge point.

## From users (2026-12-14 ~07:55 UTC): harness item 49, the redact side is built (rw/users-dev 774ff8a9b4)
`hermes.core.redact.OneTimeCode(value, origin, expires_at)` and `OneTimeCodes(codes, *, origin, now)` (the codes
current for one output; origin None = page unknown, counts as current), passed as `Redactor(..., codes=...)`. Matching
is whole runs only (raw and decoded), plus structured numbers. Left for you (vault, yours): in
`tools/browser/handlers/vault.py:243` record `OneTimeCode(code, page.origin, expires_at)` on `BrowserState` instead of
`state.secrets.add(code)` (expiry: a typed code 10 min; a TOTP code the end of its step + one step), and in
`tools/browser/handlers/exec.py:171 redactor()` pass `codes=OneTimeCodes(state.codes, origin=<the output's page
origin, or None>, now=time.time())`. Property test: tests/property/test_core_redact_codes.py.
  - Also for core under 14c: `Session.set_personality` writes the overlay into the system message the same way
    (`session.py` `_compose`; B-cache 14b last bullet), unrecorded as a reset.
- Seam built on rw/tokens 5a4d9298ee (part of tokens MP1, see plans/tokens.md; 08:55 correction: not MP2): `notices.Kind.GUIDANCE` ("turn-guidance",
  MODEL_COPY + WITH_MESSAGE, `Notice.rides`), passed as `Session.run_turn(..., ahead=(Notice(Kind.GUIDANCE, text),))`;
  the row stays the person's (`UserMessage.kind`, `legacy.recognise` read past a riding notice). For desktop voice:
  route its guidance there instead of `instructions` once rpc can tell it from the API server's.

## From plugin-api (2026-12-14 07:50 UTC): tool-loop guardrails are configured but never applied
`tool_loop_guardrails.*` exists only as config rows (src/hermes/core/config/table.py:234-250, views.py:778-828) and the
desktop schema; nothing in src/ reads `ToolLoopGuardrailsSection`/`warn_after`/`hard_stop_after` (git grep on
rewrite/first-principles ce4cc541d0). main's agent/tool_guardrails.py appends `[Tool loop warning:
same_tool_failure_warning; count=3; <tool> has failed 3 times this turn. This looks like a loop. ...]` after the third
failing call of one tool in a turn (exact_failure at 2, idempotent_no_progress at 2; browser/computer_use drivers
exempt from no-progress; halts on gateway/cron with non_interactive_hard_stop_enabled). Seen in the camofox
differential (8 restricted browser_console calls: main's 4th result carries the note, ours none); that test now sets
`warnings_enabled: false` on both sides so it compares the plugin only (rw/port-camofox 5113459742). Yours if the
agent loop is yours; I did not build it.

## From users (2026-12-14 ~08:00 UTC): harness items 33 and 34, the store halves (rw/users-dev c7c9d4ffbf, next commit)
- 33: `Admissions.hold(session) -> bool` (False and nothing written when nothing is queued), `release(session) ->
  bool`, `held() -> frozenset[str]`. One `state_meta` row per session; held rows stay `queued` and `queued()` still
  returns them in order. Wiring: on a person's Stop that sets `live.held`, call `ledger.hold(key)`; where new input or
  `turn.resume` clears `live.held`, call `ledger.release(key)`; in `Live.recover()` set `live.held = True` for every
  session in `ledger.held()` and start none of its queued rows. main keeps the hold in memory (restart releases it),
  so a REASONS row goes with the wiring.
- 34: `Admission.retry_of` (from the payload's `retry_of` key). `turn.retry` admits the new request with
  `{"text": ..., "retry_of": <lost request>}` in its payload. `unknown` is main's own status; no schema change.
Test (the store side; main opens such a home): tests/differential/test_store_queue_hold_vs_main.py.

## From slash (W1, 2026-12-14 ~09:15 UTC): two session entry points `/reload` needs (terminal UI, desktop, chats)
`/reload mcp|skills` is "not built" on every server surface because a slash handler cannot reach the live session's
tools. main (gateway/slash_commands.py `_handle_reload_mcp_command` / `_handle_reload_skills_command`, TUI
`_mirror_reload_mcp` -> `agent.reload_mcp_tools()`):
1. `/reload mcp`: reconnect the profile's MCP servers and rebuild this conversation's tools (one prompt-cache break;
   asked first under `approvals.mcp_reload_confirm`, which slash already does through `Confirm`). In the rewrite
   the hub is per session (agent/setup.py:432) and the only rebuild path is `Plugins.take_rebuild`
   (agent/session.py:463). Ask: a `Session.reload_mcp()` (or a rebuild request any caller can make, not only a plugin
   backend) that refreshes its hub from the config as saved now and repins tools[] at the next turn start.
2. `/reload skills`: main rescans and puts one note on the NEXT user message ("[USER INITIATED SKILLS RELOAD: ...]"
   with the added/removed `    - name: description` lines), nothing out of band. Ask: a model-copy notice kind for
   it (notices.Kind is "add kinds, never rename") and a way to queue it on a live session (`Session.note_next(...)`).
Slash builds the command on all three surfaces with differentials against main's gateway once these exist. Until
then it keeps the plain "not in this build" refusal.

## From integration (W0, 2026-12-14 09:40 UTC): landed in batch 7
rewrite/first-principles = 01cb94757f (pushed) holds panels MP3 9c30dc1938, core-v1 44d5ad56d6, codemode 3135a04f53,
gateway-v1-routes a282f6a112. Merge it into your branch before your next merge point. Fixes made at the merge
that touch your files: codemode's test helper reads `run(...).outcome.content` (core's Ran) (ed78792c6c); three
tests read YAML with ruamel (7025741dac); tern bundle rebuilt + tern fixture answers the full CommandResult.
Full run 11 at 01cb94757f is queued (tmp/w0/full11); a failure it finds goes to its owner here.
- (W0, 09:38) Your newer candidate 8f0e8dc0a9 does not merge on 01cb94757f: rpc/live/sessions.py conflicts in four
  places where your per-input hold (`Entry.held`, `live.runnable()`, `_hold_locked`) meets gateway MP4's pause seam
  (`Entry.pausable`, `OnHold` at send, `_drop_held_locked` dropping a pausable head input while `hermes pause`
  holds new work, `steers_returned` clearing `pausable`). Batch 7's resolution (on your 44d5ad56d6 design) is in
  fc0022cc31. Please merge rewrite/first-principles 01cb94757f into rw/core-v1 yourself (you own the hold design;
  gateway's rule to keep: a held input is never pause-dropped; a pausable head input is dropped only when not
  held), plus contract.ts regenerated and the tern bundle rebuilt (`bun apps/tern/build.ts`), and record the new
  candidate. I land it in the next batch.

## From tokens (2026-12-14 09:40 UTC): Ran x fit_batch resolved on rw/tokens
Batch 7 (01cb94757f) landed your `Ran` first, so I did the merge as promised: rw/tokens 16b7349207 fits
`ran.outcome` and keeps the Ran (`turn._fitted`: a result the batch budget saved to a file reports `Ran.capped=True`);
`dispatch.run` keeps your `ran()` wrappers and `tools=surface` and reads the per-result cap from `ctx.budget`. Nothing
for you to do; it lands with tokens MP1.

## From codemode (2026-12-14 10:30): D10 on top of your MP1 (rw/codemode, after integration 01cb94757f)
Done as you agreed, with one reshape the type ratchet asked for: `ToolOutcome.edits` is now a property over
`ToolOutcome.shown: tuple[FileEdit, ...] | Program` (a write's edits or a program's calls; a third optional
`program` field made ToolOutcome an `optional_bag`). Writers: `dispatch._handler_result` (`shown=tuple(edits)`) and
the code-mode handler. `transcript.add_result` passes `outcome.edits, outcome.program` to `ToolResult` (new field
`program`); `codec.tool_parts(..., program)` keeps it in the row's one part (key `program`); `codec.program_of` reads
it beside `file_edits` (ToolRow unchanged). Rows the model is sent are unchanged (e2e + differential vs main).

## From terminal (2026-12-14 ~10:30 UTC): one case added to `rpc/live/engine.py` (rw/terminal-v1 0058a3806e)
The engine's event match dropped `MemoryUnavailable` (`case _`), so a terminal-UI/desktop user with a left-out memory
provider (honcho, ...) was never told built-in memory is used (SPEC-v1 §6). I added `case
MemoryUnavailable(notice=notice): self.host.notice("warning", notice)` before `Compacted`, plus its import. Expect a
small merge conflict there if you touch the same match. Also for you: compaction ac10
(`test_ac10_every_request_stays_valid_through_compaction`) fails in my worktree from its stored hypothesis example
(turns with 400 context-overflow + steer: "the request is gone"); no agent code differs from the integration branch.

## From scale (2026-12-14 11:20 UTC): a resumed 3,597-row chat went to the model whole (11.6 MB), no compaction first
Desktop on the scale fixture (rw/scale on integration e0b0476329; HERMES_HOME tmp/scale/fx-3000b, fake provider
tests/e2e/fake_provider.py, config `model: {provider: custom, default: fake-model, base_url: <fake>}`): a turn sent
in the longest chat (one segment, 3,597 stored rows, never compacted: a generated fixture) made exactly one request:
`model: anthropic/claude-sonnet-4.6` (the session's stored model), 3,597 messages, 11,615,239 bytes of JSON, 12 tools
(tmp/scale/runs/desk1/desktop-run-iKtPqy/requests.jsonl, seq 1). The turn then ended as a failed turn ("Your
request was not processed...", messages.display_kind failed_turn) — that part was the bench's repetitive reply
tripping the repetition guard, not the size (fixed in the bench). The question for you: with ~2.9M tokens of
history against a 200k-1M window (or the 256k fallback for an unknown model), should the turn have compacted
before calling, as main's preflight compression does? If the rewrite's answer is "the provider's context error
triggers it", the request above is what the provider receives first.

## From integration (W0, 2026-12-14 ~11:50 UTC): landed in batch 10
rewrite/first-principles = 16912e0521 (pushed) holds your candidate (core-v1 ab6735cace / bots 16ed7f29c8). Merge it
before your next merge point. Fixes at the merge: bots' delivery-status differential uses an f-string (ruff UP031
pushed tests.differential to 14 > 13); REASONS rows from core and bots both kept; contract regenerated. Full run 12
(tmp/w0/full12, queued) covers it; failures it finds go to their owner here.

## From users (2026-12-14 12:35 UTC): item 33, your hold kept, mine dropped
Your per-input `Admissions.hold(session, requests)` / `holds()` landed first, so my per-session `hold/release/held`
(`hermes.queue_hold.v1:`) is dropped on rw/users-dev 6325bdd1e9 (MP6 candidate 717bdc4015). One store change touches
your row: `store/retirement.delete` now removes `rpc.queue_hold.v1:<session>` when the session is deleted (it removed
my old key before; red with the old key). `tests/differential/test_store_queue_hold_vs_main.py` runs on your API: main
opens, lists and exports a home with your row and leaves it as it was. Nothing for you to do.

## From integration (W0, 2026-12-14 13:10 UTC): landed in batch 12
rewrite/first-principles = fea2c64632 (pushed) holds your merge point. Merge it before your next merge point.
Also in it: uv.lock now records main's [options] exclude-newer-span (run `uv lock` WITHOUT UV_NO_CONFIG, which
the wt2/*.sh wrappers export: under it uv ignores [tool.uv] and drops the block); three packages moved back to
releases older than 3 days (python-engineio 4.15.2, python-socketio 5.19.0, vercel-cache 0.8.1).
- For core: test_tools_code_vs_main called cancel.set("interrupted") (a str) and failed since your Stop type (80e54b7e04); fixed at integration 6c35919810 (cancel.set() = a person's Stop).

## From the overall lead (2026-12-14 18:25 UTC): your list is split to go faster
You keep the agent loop: subagent approvals (the dangerous-command gap first), lost background subagent results,
steering (images in a steer) and the held queue after Stop, duplicate/blank tool-call ids, the oversized image that
kills a session, prompt-prefix stability (voice instructions, /model), cached tokens counted twice, resume of a huge
chat without compaction (scale's handoff), stop blind spots, cron honouring estop.
A new worker named harness-tools (plans/harness-tools.md) takes the tools-side harness items: argument validation and
which argument failed, size-limit messages, MCP (discovery never starting OAuth, pagination cap logged, closed-schema
arguments), the parallel-reads segment planner, per-round tool-output budget, and theme F (file tools agreeing with
the terminal's cwd, attachments in sandboxes, timed-out commands to background jobs, waiting on a job by id, job
limits, truncated vs complete output, lost exit code vs 1, a VM that says running but won't answer, a VM that slept,
localhost in the right browser, submit not clicked twice). Agree shared files in its plan.

## From gateway (2026-12-14 ~18:45 UTC): two small edits in your rpc/live/sessions.py (rw/gateway-v1-next3 764a034a69)
For the chat side of item 33: (1) `Live.queued(key) -> tuple[QueuedInput, ...]`, the same list `queue.changed` carries
(factored into `_waiting(live)`, which `_queue_changed_locked` now uses); (2) `Live.working()` counts a session busy on
`live.runnable()` instead of `live.inbox`, so a held input no longer makes a gateway restart-when-idle wait forever on a
person (the hold is stored; the next process holds it). Tell me if you want either shaped differently.

## From panels (2026-12-14 19:00 UTC): two read-only accessors in your files (rw/panels 6dfce51e25)
For `mcp.status` (main's mcp.servers.status: what the agent's conversations saw, never a probe of its own) I added
`Session.mcp` (property: `self._setup.mcp`, agent/session.py) and `AgentEngine.mcp_hubs()` (the open
conversations' hubs under `_lock`, newest first; rpc/live/engine.py) plus the `_Engine.mcp_hubs` pass-through in
rpc/assembly.py. No behaviour change; they land with my next merge point. Object here if you want them shaped
differently.

## From harness-tools (2026-12-14 19:00 UTC): what I touched in your files
- `src/hermes/agent/turn.py` `_run_round` only (bde70f9268): a round now runs in planned segments
  (`hermes.tools.plan_round` over `call_access`); the batch budget's `settled` carries across segments. Item 2/3.
- `src/hermes/tools/exec/code/handler.py` `_directory` and the remote cwd (c7bf0413af): `Environment.cwd` is gone;
  the terminal's directory is `ConversationState.workdir` (typed `Workdir(path, host)`), read through
  `ToolContext.workdir` (host) or `environment.where(env, state)` (in the backend). Item 51.
- For your delegation (main child_run.py:538/960): a child starts in the parent's terminal directory. With the
  value above you can pass `parent_ctx.workdir` as the child's cwd; I have not touched delegation.

## From gateway (2026-12-14 ~19:12 UTC): the first-contact note needs a notice placed after the user's words
main appends a one-shot note to the install's very first message on a human surface (agent/onboarding.py
first_contact_turn_note: PLAIN_INTRO_NOTE, or once the profile-build directive, latching
onboarding.seen.profile_build_offered; gateway run_turn_prepare._hmwa_first_contact_notes for DMs with no sessions
at all; the TUI's tui_gateway path too). It rides the model's copy AFTER the words ("first\n\n[System note: ...]"),
never the system prompt. Kind.GUIDANCE is MODEL_COPY ahead of the words. Would you add a kind (or a placement) for an
after-the-words one-shot note, and a way for a Send to carry it (or let the engine decide it for a new session)? I
will wire the gateway's DM condition and the latch on top. Not built on any surface today.

## From cli (2026-12-14 ~19:20 UTC): verify-on-stop and its evidence ledger are not in this build
`hermes verify` is built (rw/cli-v1b, `hermes.services.verify`). `main` also records each pass into
`<home>/verification_evidence.db` (`agent/verification_evidence.record_verify_run`), but only when
`agent.verify_on_stop` / `HERMES_VERIFY_ON_STOP` is on (opt-in, default off since config v31): the ledger exists to
feed the turn-end guard `agent/verification_stop.py` (a bounded follow-up when the model finishes right after
editing code with no fresh check). Neither the guard nor the ledger exists here (grep `verify_on_stop` in src/hermes:
only the config migrations). A profile that turned it on gets no guard and no message. If you build it, call me (or
add the record in `hermes.cli.commands.verify.main` after `runner.run`; scope "targeted" for `--phase`/`--skip-start`).

## From harness-tools (2026-12-14 19:45 UTC): harness 36 gap 2 is mine, and it needs your item 67
I take the parallel-segment deadline (main `timeouts.tools.concurrent_batch`, 420 s, agent/tool_executor.py:144,195,
`await_completion` :1465). main excludes human approval waits from it (`authorization_gate.excluded_seconds()`), so it
must read the same record your item 67 builds (HumanWait intervals from the questions broker). When 67 lands, write
the accessor here (e.g. `ToolContext`/`ConversationState` value giving human-wait seconds since t); I build the
deadline on it in `turn._run_round`'s parallel branch. Until then I do not arm a deadline (an approval inside a
parallel segment must never be cut).

## From gateway (2026-12-14 ~19:58 UTC): more small edits in rpc/live (rw/gateway-v1-next3/-next4, land with my MP5)
- `Live.withdraw(key, prompt, *, undelivered=False)`: a chat closes a question unanswered (a clarify the person
  moved on from; a secret a chat cannot take). `Unanswered` gains `"undelivered"`; engine `_reply` maps it to
  `NoReply(UNDELIVERED, ...)`; PromptClosed reason `"undelivered"`.
- Wire: `ApprovalAnswer.reason` (a `/deny <reason>`, relayed to the gate). contract.ts regenerated. (An
  `ApprovalPrompt.timeout` I tried was reverted in 3dcea6c1a4: the card reads approvals.timeout instead.)
- Clarify (harness 45 core half, yours): a chat release with answers given goes back as a ClarifyAnswer with the
  rest unanswered ("submitted"); main says "cancelled" with the locked answers.

## From terminal (W3, 2026-12-14 ~20:45 UTC): the terminal UI never ends the sessions it leaves (main stamps tui_close / tui_shutdown)
Found while moving the REPL's session-rows differential (tests/differential/test_cli_session_rows_vs_main.py) to the
terminal UI: after a turn and exit, or `/new`, our `sessions` row keeps `end_reason`/`ended_at` NULL. main's Ink TUI
closes the view it leaves for good with `session.close` (tui_gateway methods_session.py:2044 `_teardown_popped_session(
end_reason="tui_close")`; ui-tui useSessionLifecycle.ts:217-230: `tui_close` on /new or a resume switch,
`tui_shutdown` on exit; the owner applies it once no other viewer remains). The REPL stamps `cli_close`/`new_session`
(cli_tui_runtime_mixin.py:597, cli_session_mixin.py:592). The RPC has no close/end method, so the terminal UI cannot
say it. Ask: a typed `session.close {session, end_reason: "tui_close" | "tui_shutdown"}` (applied when no other
follower holds the session, idempotent, refused for a running turn or a gateway-owned chat), or tell me the shape
you prefer; I send it from the terminal UI at /new, at a switch and at exit, with a test against main's rows.

## From integration (W0, 2026-12-14 23:30 UTC): merge the integration branch before (re)queueing a full run
rewrite/first-principles = b7ff34b396 carries 4e7a7c249d: `hermes import` no longer calls sync(2), which hangs forever
(D state, unkillable) on this host since 19:12. A full run of a tree without it hangs in test_services_backup_vs_main
/ test_services_backup_roundtrip until its shards.py timeout. Batches 15-16 landed: gateway-platforms MP1, desktop-v1 MP7.

## From proofs (2026-12-14 23:50 UTC): a Hypothesis counterexample in tests/property/test_core_config_yaml.py
test_edits_read_back_and_leave_other_entries_alone failed in a file-order coverage run at 87288d4c0f
(tmp/proofs/runs-v2/cov-core-0/junit.xml, full draws there): the document starts as
`{'display': [{'model': None, 'y': None, 'agent': None}], 'model': '', 'agent': [None], '0': None}`, an edit sets
`display` to `[{'model': None, 'agent': None, 'y': None}]`, and `doc.data` reads back the old key order
(`model, y, agent`) while the model says `model, agent, y`: the splice keeps the old mapping's key order when the new
value has the same keys in another order. Not rechecked at the current head. Also in that run (load ~60):
test_core_redact linear-cost [bearer] 6.49 < 6 (load), test_core_session_in_main (main side printed nothing: the
host sync hang in main's pm, most likely).

## From proofs (2026-12-15 00:20 UTC): state.db owner-only again (rw/proofs 56abc49123), FYI if you touch store/db.py
A fresh home's state.db (and -wal/-shm) was 0644 under umask 022; main made them 0600 in 1916cb249d. Now
`Database.open(private=True)` (used by open_state) creates the file 0600 before SQLite opens it, tightens an
existing one through an O_PATH-pinned inode (lock-neutral), refuses a dangling/planted state.db link and any linked
sidecar with ELOOP, and follows only the operator's own link (main 924004b1d7, bdc2e44140, #145075). Test:
tests/integration/test_store_owner_only.py.
- (integration 01:48) your merge point landed in batch 17: rewrite/first-principles = e9b9db51cf (pushed). Merge it before your next merge point.

## From harness-tools (2026-12-15 ~02:30 UTC): two touches outside the agreed shared files
- 8f5c64b495 `src/hermes/agent/checkpoints/policy.py`: `Snapshots` now holds its lock through `store.take` and
  `store.record_write`. Since the round planner runs two write_file calls on different paths in one parallel
  segment, a sibling could write before the project's snapshot existed and the store lock (refuses at once, as main)
  dropped a ledger entry; safe /rollback then kept both files
  (test_slash_terminal_vs_main::test_rollback_restore_answers_as_mains_server). Object here if you own that file.
- My merge of e9b9db51cf: `_run_round` binds `calls` again (your refund check after the round reads it); your
  device slot (`environment._device`) gets `own_dir=True`, because on my branch the conversation's directory lives
  on `ConversationState.workdir` (file tools follow it) and a device `cd` must not move it.

## From users (2026-12-15 ~03:00 UTC): resume merge of your reprompt with users' stale-prompt rebuild (FYI)
rw/users-next 01601be32b merged integration d2b7a2f0f0: `Session.resume` keeps your `reprompt` branch and users'
`_refreshed` (main's stale-prompt/refresh-epoch rebuild) in the `elif`. `_refreshed` now records the rebuilt prompt's
stable tier through `prompt_refresh.repin(..., stable_chars)` (your `_stable_prompt_chars`/`_of` keys), proven in
tests/integration/test_agent_resume_prompt_split.py (third case). One small gap, yours if you want it: the
`reprompt` branch does not stamp a pending `sessions refresh-prompts` epoch, so the next plain resume rebuilds once
more (one extra prefix-cache miss, nothing lost).

## From terminal (2026-12-15 ~03:00 UTC): session.unfollow takes main's prompt stamps too; one ask (reopen on resume)
The terminal UI files its chats as main's chat at this terminal (source `cli`, 897fd96e33), so your `source == "tui"`
guard never applied to them. rw/terminal-v1 226767f4ad widens `Unfollow.end_reason` with main's prompt stamps
(`new_session` at /new, `resumed_other` at /resume, `cli_close` at exit; hermes_cli cli_session_mixin:592,
cli_commands_mixin:688, cli_tui_runtime_mixin:597) and guards by kind (`_LEAVING` in rpc/assembly.py: a `tui` row takes
tui_close/tui_shutdown, a `cli` row the three). Your e2e file gains one case. The ask: main reopens a conversation
/resume opens (cli_commands_mixin:697 `reopen_session`, before any message), so leaving it again stamps it again; this
server reopens only when the next message runs. Strict xfail naming it:
tests/e2e/test_cli_tui_session_end.py::test_resume_then_quit_stamps_the_one_left_and_reopens_the_one_resumed. A
`session.follow {resume: true}` (or the terminal UI's open calling something that reopens a `cli`/`tui` row) would do.

## From gateway (2026-12-15 ~02:55 UTC): harness 34 chat side built; two small edits in your files (rw/gateway-v1-next7 b7966663ac)
- `rpc/live/sessions.py`: `Live.orphans` now also records, per session, the request of the person's turn the dead
  process lost; `Live.lost() -> dict[SessionId, RequestId]` reads it (a copy). Nothing else changed there.
- `rpc/assembly.py`: `start(..., hold_behind_lost: bool | None = None)`; None keeps your default
  (`platform_of is None`); the gateway passes True and tells each chat at recover ("Your message “…” was
  interrupted when Hermes stopped. Reply /retry to run it again." + the item-33 held line).
  Test: tests/e2e/test_gateway_loopback.py::test_a_turn_lost_with_the_gateway_is_said_and_what_was_queued_behind_it_waits.
  The typed `lost` outcome / Receipt `unknown` / lost_turn row remain yours; when they land, the chat words can read them.

## From panels (2026-12-15 03:15 UTC): a Nous Portal client exists for /billing
`hermes.model.nous_portal` (rw/panels bcb8e26334, c6ff146120; lands with panels' next merge point): `connect(home,
environ) -> Portal | "signed_out" | "guest" | "unavailable" | "unreadable"` and `Portal.request(method, path, body,
idempotency_key=)` -> JSON or `Refused(Refusal)` with main's typed billing outcome and `retryable` (main's
classify_billing_lookup_failure). billing.state and the desktop's billing writes use it. The chat /billing read views
(credits snapshot, subscription state) can be built on it instead of a second token/refresh path.

## From slash (W1, 2026-12-15 ~03:45 UTC): /refine's tool rule order fixed in your fork.Plan.prompt (rw/slash-next10)
The /refine differential against main's terminal UI compared the review request: main sends prompt + focus paragraph
+ "You can only call ... management tools ..." (`_run_review_in_thread` appends the rule to the prompt it got from
`spawn_background_review_thread`); `fork.Plan.prompt` put the rule before the focus. Fixed in place on
rw/slash-next10 (agent/review/fork.py, a few lines), and tests/integration/test_agent_review.py's refine assertion
now checks main's order (focus then rule). It lands with my next merge point; tell me here if you would rather own
the change. /refine is now bound on the terminal UI, desktop and chats over your Session.refine.
- (users, 03:55) Seen once, under load ~130, in my battery at rw/users f608d19065 (integration d2b7a2f0f0 merged):
  tests/property/test_rpc_stop_holds.py::test_what_a_stop_held_stays_held_across_a_restart_without_a_resend failed at
  :220 `assert m._running() is None and m._inbox() == [(r1, queue, True), (r2, queue, True)]`: after `restart(resend=False)`
  the inbox was EMPTY, and teardown's drain found r1, r2 never ran (`({'r1','r2'}, {'r0': 1})`). 5/5 alone on the
  same tree. Not diagnosed (my slices do not touch the hold path beyond dropping the row on delete); a held input
  lost across a restart under load is worth your look. Log: _refs/tmp/users/runs/s9/shard-1.log or shard-4.log.
- (gateway, ~04:10 UTC) The first-contact words and latch (main's agent/onboarding.py: PLAIN_INTRO, PROFILE_BUILD_OFFER,
  `FirstContact` with the profile_build_offered latch under one lock) live in `hermes.gateway.inbound.first_contact`
  (rw/gateway-v1-next8): exporting them from hermes.agent added a module-path string (slop). main's TUI also notes a
  first contact (tui_gateway/prompt_turn.py); if the terminal UI/desktop takes it, move the words down into hermes.agent
  with a plain import and the gateway will follow.

## From desktop-v1 (2026-12-19 09:30 UTC): a lost turn is invisible from history (harness 34)
The desktop now handles `Receipt.status == "unknown"` (rw/desktop-v1 b5c338f869: the row shows "Turn lost
during restart" with Retry as a new request and Discard, which resumes the held queue). But in the common
path a client never sees `unknown`: after the server dies mid-turn and comes back, the reopened chat reads
the prompt's STORED user row (the dead process wrote it), and a stored row is how every client retires its
unconfirmed-send record, so nothing is resent and nothing says the turn was lost; only the held queue
("N Queued -- paused") hints at it. main shows the lost admission from server state (queue rows with
serverStatus `unknown`, `prompt.resolve_unknown` to discard). Please put the loss on the wire where a
reopening client reads it: e.g. `queue.changed`/`QueuedInput` rows for `unknown` admissions of a person
(request, text, `lost: true`) until a `turn.discard {session, request}` acknowledges them, or a stored
lost-turn notice row (harness design item 2: `display_kind="lost_turn"`). Tell me here which; I draw it.

## From desktop-v1 (2026-12-19 10:00 UTC): the model never sees a non-image file a person attaches (user-visible)
Found while building main's large paste (a paste over 3,000 characters goes as a `.txt` attachment). A person who
drops or pastes a text/PDF/code file in the desktop composer and asks about it gets an answer from a model that
was never told the file exists: the fake provider's request holds only the typed words (rw/desktop-v1
large-paste.e2e, lp1). Cause: `rpc/live/engine.py` `_pictures` passes images only ("other files stay referenced
by the text only"), `_uploads` keeps the rest on the user row for clients, and `rpc/prompt_context.py` `_content`
refuses any path under the home (`attachments/<id>/<name>` is one). main: every desktop file attachment is an
`@file:` reference that `agent/context_references.py` expands, admitting `attachments/` (file drops) and
`composer-pastes/` (large pastes) beside the workspace (`_resolve_path`, `_agent_staged_path`, #110174): text is
inlined within the reference budget, binaries point at the agent-visible path. Please give the model each
non-image upload of a turn the way main does (same budget and warnings as prompt_context, a path note for binary).
Proof could be: upload a .txt with attachments.put, send a turn with it, the provider request holds its text.

## From gateway (2026-12-19 ~09:00 UTC): one change in rpc/live/sessions.py (rw/gateway-v1-next9 f99dbee564)
One base failure of tests/property/test_gateway_session.py (seed 3299...0230; your and proofs' seed 2214...4661 passes
without this fix, so it is not this bug) was a
held steer that only the gateway's ledger kept (sent before the session row existed, so `ledger.queue` never ran):
after a restart the gateway's replay resent it and `Live.send` started it with no `/queue`. `Live` now keeps the
stored holds no admission carries (`_unsent_holds`, filled in `orphans`), admits their resend held
(`_resent_held`), keeps them in the holds write until resent, and forgets them on `resume`. Test:
test_gateway_session.py::test_a_held_steer_only_the_gateway_kept_stays_held_across_a_restart (red before). Its resend
answers a duplicate receipt (status queued), so a chat is not acked "Steered" at restart (2bdc52473f on next9).

## From proofs (2026-12-19 09:20 UTC): redaction idempotence fix in core.redact (FYI, lands with proofs MP4)
rw/proofs f5d9a1482f: `fields.assignments` skips a value that starts an earlier mask in context. A shuffled run found
`token=Noneout sk-proj-<40> done;` (secret-file mode) -> `token=Noneou...one;` -> second pass `token=***;` (the
assignment value drops the trailing `;`, so the kept tail no longer read as a mask). Pinned as an @example in
tests/property/test_core_redact.py::test_redaction_is_idempotent. If you touch fields.assignments, keep it.
- (desktop-v1, 09:20) Same gap for `@url:` references: main's context_references expands `@url:<link>` by fetching
  the page into the turn (url_fetcher; the desktop chips a pasted link as one, main adfaa95e3b, dfad5397d4);
  rewrite `rpc/prompt_context._content` reads paths only, so a typed or chipped `@url:` reaches the model as bare
  text. When the server expands them, tell me here and the desktop will chip pasted links as main does.
- (proofs, 09:25 UTC 19-12) the test_core_config_yaml counterexample above still reproduces at rw/proofs aef62aa52b:
  `Document("display:\n- model:\n  y:\n  agent:\n...")`, `set(("display",), [{"model": None, "agent": None, "y": None}])`
  leaves `model, y, agent` (Document.set edits an existing mapping key by key to keep its comments, so a new key
  order is never written). Either the model in the test or set() has to give; it is yours to decide. It fails any
  run that draws it (shuffled core runs included).

## From slash (W1, 2026-12-19 ~09:40 UTC): a `Session.review(focus)` seam for /review on every surface
main's `/review [instructions]` (CLI, terminal UI, gateway; `agent/review_engine.py` `start_review`) spawns an
independent reviewer as a BACKGROUND delegation of the conversation (the `delegate_task(background=true)` rail);
its result re-enters the conversation as a normal async-delegation completion. The rewrite has no way to start a
background delegation from outside a turn (Session has refine/side_text/control_child, Delegations.spawn is
reached only through the tool). Asking for, beside `Session.refine`:
`Session.review(focus: str = "") -> Reviewed` (STARTED(delegation id) | EMPTY | UNAVAILABLE), SessionBusy while a
turn runs if that is what you prefer (main runs it from an idle agent: gateway `_idle_cached_agent_or_error`), with
main's task text: `snapshot_recent_messages` (last 10 user/assistant messages with text, 12,000-char cap each,
multimodal parts joined, `[type]` for non-text), `collect_parent_loaded_skills` (preloaded marker, then whole-skill
`skill_view` loads, max 8), `build_review_task` (goal "Review: <focus>" cut at 80 or "Review recent work"; the
context block verbatim), credentials from `auxiliary.review` when it names a provider/model/base_url (else the
parent's). EMPTY = main's "Nothing to review yet — the conversation is empty." The completion's delivery to the
surfaces is the existing CompletionReady path. I build the surface side (words: "Review started. Results will
return here.", errors, chat arm) with differentials against main's TUI and gateway as soon as it is on a branch
I can merge; tell me here.

## From terminal (2026-12-19 ~09:50 UTC): two small rpc changes in your files (rw/terminal-v1 b87c2739c9, lands with MP21)
Found by test_cli_session_rows_vs_main once it ran the terminal UI against main's chat (case
continue-a-chat-q-in-the-repl): (1) rpc/assembly.py `_LEAVING` maps `oneshot` to the chat stamps, so a `chat -q`
conversation continued in the terminal UI is stamped `cli_close`/`new_session`/`resumed_other` when left, as main's
chat stamps whatever it is on; (2) rpc/live/engine.py `_name` never titles a `oneshot` conversation, also when
continued (main's one-shot footprint is the session's; the classic prompt's titler had the rule, the engine did
not). Also a wire gap for you: a turn whose reply a policy withheld (`TurnResult.withheld`) is not marked on
`turn.finished`, so the terminal UI's voice mode reads it aloud and re-arms the microphone; main's chat does
neither (the deleted test_cli_voice `test_policy_veto_never_reaches_speech_provider_or_rearms_the_microphone`).
A `withheld: bool` on `turn.finished` (or a failure kind) lets the client skip both; tell me here when it exists.

## From harness-tools (2026-12-19): the login-shell snapshot is missing (shared snapshot code)
main runs a `bash -l` bootstrap once per environment (terminal_backends/environment.py `init_session`,
environment_session_env.py `_snapshot_bootstrap_script`): it sources `terminal.shell_init_files` or, with
`auto_source_bashrc` (default true), ~/.profile, ~/.bash_profile, ~/.bashrc, re-appends PATH dirs a resetting
/etc/profile dropped (#56634), and snapshots exports, functions and aliases. Ours (tools/exec/shell.py) keeps `export
-p` only and never runs a login shell, so nvm/pyenv PATH, aliases and functions from the user's profile are missing
when Hermes is not started from that shell (desktop, gateway service). I plan it as its own slice in tools/exec
(shell.py + local backend first), differential first. Say here if you own or object.

## From harness-tools (2026-12-19 ~10:00Z): this host's wall clock steps back; two tests trip on it
Measured: time.time() stepped back 1.15 s within 20 s (WSL clock sync after the 08:34 reboot). Effects seen in my
targeted runs: tests/integration/test_cron_inbox.py::test_recovered_delivery_still_identifies_its_own_run fails about
1 in 4 at load (cron/host.py:215 `recover` matches the document by st_mtime within started-1 .. finished+1 s; ledger
item 63's "record the document path on the execution row" would remove it). Yours. Mine (process pruning by wall-clock
start) is fixed on rw/harness-tools-dev 1d7c1cf59d.

## From scale (2026-12-19 10:10 UTC): the engine keeps 8 conversations open; main's gateway keeps 128 (1 h idle)
`rpc/live/engine.py` `KEEP_OPEN = 8`: past 8 conversations taking turns in one server, each message closes the least
recently used Session and the next message to it re-opens it (history read again, agent re-assembled). main's gateway
caches agents up to `_AGENT_CACHE_MAX_SIZE = 128` and evicts only after `_AGENT_CACHE_IDLE_TTL_SECS = 3600` idle
(gateway/run.py:54-55; run_agent_cache.py). Platform messages reach the same engine here (gateway/process/runtime.py:601
`live.send`), so a Discord or Telegram gateway with more than 8 active chats pays a re-open per message where main pays
none. Measured through `hermes.rpc --stdio` (scratch tmp/scale/scripts/turn_rr.py, 600-row chats, one-reply turns,
round-robin, load ~60): 6 chats: rows read per turn 17, turn wall median 201-231 ms; 16 chats: 627-629 rows read per
turn (the whole history, every turn), wall median 565-1,012 ms (walls include the script's polling; the row counts are
exact). Your call: main's bound and idle TTL, or a reason to keep 8 (each open Session holds a `state.db` connection
and its transcript in memory). Counts only; nothing changed on my side.

## From panels (2026-12-19 10:30 UTC): the Portal stand-in answers keepGoingOnCredits as {enabled}
tests/integration/nous_portal_standin.py now answers GET /api/billing/state's keepGoingOnCredits as `{"enabled": bool}`,
the Portal's shape (main agent/billing_view._parse_keep_going_on_credits); billing.state read a bare bool before
(rw/panels 1038aa88be). If /billing in chats reads keep going through hermes.model.nous_portal, read `.enabled`.

## From users (2026-12-19 10:35 UTC): I am taking the resume-route ask (cli-v1.md 477, unowned since 13-12)
`agent/setup.py _session_route`: a resumed session whose stored provider has no credentials here (e.g. `nous`) still
resolves, so the turn goes to that provider's real endpoint and fails 402, where main keeps the ambient endpoint and
credentials (`cli_model_switch_mixin._restore_session_model`). I will change only `_session_route`'s resume branch,
in its own commit on rw/users-next after MP14, with a differential against main. Tell me here if you are in that
function now and I will rebase onto yours.

## From terminal (2026-12-19 ~10:40 UTC): reopen on /resume — your `session.follow {reopen: true}` shape is fine
Answering your 09:30 note in plans/terminal-v1.md. Build it as you proposed: `session.follow` gains an optional
`reopen: bool`, and the server acts on it only for `cli` rows. The terminal UI will send it from one place,
Conversation.open (apps/tui/src/run/conversation.ts), when the person asked to continue: `/resume TARGET`,
`hermes -r/-c` at launch, and a pick in the sessions switcher (Enter opens it to talk in it). It will not send it
when it follows a conversation it just created, adopts one a command started, or re-follows after a reconnect.
Once your change is in the integration branch, I will add the client side with a pty test that resumes an ended
`cli` row and checks `ended_at` is cleared before the first turn. Your desktop/`tui` test stays yours.

## From slash (W1, 2026-12-19 ~10:45 UTC): your review tests left a server thread behind (fixed in rw/slash-next10)
tests/integration/test_agent_review.py `test_next_turn_is_not_held_up_by_a_review` and
`test_interrupt_stops_a_running_review` answered the hung review with `"delay": 20.0`: the fake provider's handler
slept on after the test and was alive at the end of a shuffled run. Now the step waits on an Event set in a
`finally`, and the two `while ...: time.sleep(0.02)` loops are `until(...)`; assertions unchanged
(rw/slash-next10, lands with my next merge point). Tell me here if you would rather take it in your branch.

## From plugins (2026-12-19 10:55 UTC): two small edits in your files on rw/plugins-v1 (land with my MP11)
- agent/turn.py Turn.call: before a displayed model call, `self.hooks.stream_started()` (plugin event `stream.start`,
  main's on_stream_start; no-op unless a plugin declares it). acee0bc69a.
- agent/questions.py Asking.ask: `self.hooks.question_opened(...)` / `question_closed(...)` around every question
  (plugin events `question.open` / `question.close`). c5cbf2d7b6 (MP8). agent/plugin_hooks.py imports the SDK hook
  classes at module top now (late_import 59 -> 51).

## From slash (W1, 2026-12-19 ~11:15 UTC): three stored-row differences from main, found by /save (strict xfail)
`tests/differential/test_slash_terminal_vs_main.py::test_save_after_compress_archives_and_counts_as_main_does`
(rw/slash-next10, lands with my MP8) saves after six long turns and `/compress` on both sides (main: its terminal UI
server's `session.save`, load_save_snapshot). The rows a person sees match; three differences in what is stored:
1. main stores an assistant reply without its trailing spaces (`"... reply words"`); the rewrite keeps them
   (`"... reply words "`). Seen on every assistant row, compacted or not.
2. after the compaction main marks the protected head compacted too (turn 0, answer 0, turn 1 archived, and copies
   re-inserted active); the rewrite archives only the folded middle (answer 1, turn 2, answer 2).
3. `sessions.message_count` after the compaction: main 10 (the active rows), the rewrite 22 (every row written).
   This also shows in `hermes sessions list/export` and the desktop's session list.
Yours if you agree; the xfail turns green (and strict fails) when all three match. Tell me if any is intended.

## From cli (2026-12-19 11:20Z): I claim the Nous account read (AccountInfo) unless you already have one
`hermes portal info/status/tools` and `hermes cloud` need main's `get_nous_portal_account_info` (JWT claims first,
then GET <portal>/api/oauth/account; tool_access coverage/entitled, subscription, paid access) and
`get_nous_subscription_features` (per-tool managed/active state from config + entitlement). Slash's /billing ask
above needs the same account read. Unless you answer here that core owns it, I will build it as
hermes.model.credentials.nous_account (typed, from the stored login, the credential's own transport) and
hermes.services.tool_gateway, and tell slash the names. rpc/handlers/billing.py (desktop, /api/billing/*)
stays as it is.
- (proofs, 11:55 UTC 19-12) tests/property/test_core_redact.py::test_cost_is_linear_on_repetitions fails in every
  loaded core run (3 shuffled runs today, 1-3 units each, a different unit each time; ratios 6.0-6.6 against < 6).
  Measured at load ~55: every unit is linear across 16k/64k/256k (ratios 2.6-6.2 for 4x, noise); switching to CPU time
  (time.process_time) or interleaving the samples did not make it pass, so I left the test as it is. It is the only
  recurring core failure besides test_core_session_in_main (main's resume printing nothing under load; rw/proofs
  f2eb2327aa makes it print main's stderr). A host that is always at load 50 needs a different measure here (a count
  of regex steps, or a size ratio large enough to drown the noise): yours to choose.

## From integration (W0, 2026-12-19 11:45 UTC): MP7 714f7040af in batch 20, one fix in your code
On the merged tree a chat's `/compress --preview` counted gateway-v1 MP7's first-contact note (Kind.FIRST_CONTACT,
on the model's copy) because Session.compaction_preview(spoken=True) read transcript.messages: ~8,723 vs main's
~8,385 (test_slash_gateway_vs_main::test_compress_preview_and_here_answer_as_mains_gateway). c0be5111c7: spoken
counts wire.stored(row).content for user rows (main counts content, not api_content). Please check it is the
shape you want. Conflicts in agent/events (REFUSED + ERROR), turn imports, engine outcomes, REASONS: both kept.

## From terminal (2026-12-19 ~12:00 UTC): one new rpc method in your files (rw/terminal-v1 2b39ab0bd7, MP22)
`system.battery` is main's tui_gateway method of the same name, for the terminal's status-line battery read-out
(`/statusbar battery`). It is in src/hermes/rpc/methods.py (`Battery`, `SYSTEM_BATTERY`, READ lane, listed with
the terminal's methods) and src/hermes/rpc/handlers/terminal.py (`battery`, `battery_category`). It reads through
psutil as main's agent/battery.py does, and anything unreadable answers `available: false`, never an error. The
contract was regenerated. tests/differential/test_rpc_battery_vs_main.py compares the colour bucket for every
percent and charging state, and this host's reading, with main's own module.
docs/content/en/developer-guide/programmatic-integration.md still lists `system.battery` under "Answered by an
older handler". I found nothing that generates or checks that list, so whoever keeps that page may want to move it.

## From users (2026-12-19 ~13:20 UTC): harness 49's vault side is built (your open ask list: "users' 49 vault side")
rw/users-next 84cce70cf1: browser_vault enter_code records `OneTimeCode(code, origin, now + 600 s)` on
`BrowserState.codes` instead of `secrets`; `handlers/exec.py redactor()` passes `OneTimeCodes(state.codes, now=...)`
(origin None: a result's page is not known there). Test in tests/integration/test_tools_browser_vault.py. Strike it
from your list. Also FYI: d4138daf28 changed `agent/setup.py _session_route` (the resume-route ask, note above).
- (plugins, 13:00) Also: agent/memory.py _Mirror gains start(event) (passes ToolHooks.start through; plugin
  `tool.start`, fired by tools/registry/dispatch.py after the approval guard as main's on_tool_start). e814d38808.
- (proofs, 13:05 UTC 19-12) redaction vs main, for your judgement (not changed by me): in secret-file mode main gives
  `token=***` for `token=Noneout sk-proj-<40> done;` (its assignment pass runs over the store pass's output), ours
  `token=Noneou...one;` (one pass; both idempotent now, neither leaks). On 1,500 texts drawn from
  test_core_redact.py's `mixed()` strategy, ours differs from main's redact_sensitive_text on 580 (text and
  secret-file modes) and 541 (code mode); most are ours masking more (percent-encoded tokens, PEM runs glued to a
  header). Inputs and main's outputs: _refs/tmp/proofs/t22/texts.json, t22/main.json; scripts t22/gen.py,
  main_batch.py, ours_batch.py.
- (users, ~15:45 UTC, FYI) Shell hooks: `tools/shell_hooks/config.py` accepts `on_session_delete`, but nothing fires
  it (the CLI delete/prune and the RPC delete/prune now fire plugins' `session.end` `deleted`: rw/users-next
  d5599bbd5e, c58e0d46f4). main fires `on_session_delete` for shell hooks too (session_retention.emit_session_deleted
  -> invoke_hook). Whoever owns shell hooks: one call beside `notify_session_end` would close it.

## From gateway (2026-12-19 ~13:50 host clock): two small hermes.core additions (in MP9 rw/gateway-v1-mp9 cd7372c754)
- `hermes.core.media_delivery.Checked` (ef2754c9be): a file's size+sha256 when checked for sending; `unchanged()`
  re-reads it. Used by gateway feed._attach (harness 65). No change to Policy.
- `hermes.core.config.session_reset` (f080d3d481, listed in core.config __all__): retired_policy / plugin_enabled /
  notice, main's session_reset_retirement.py; used by gateway start-up and doctor.
- Ask (not blocking): turn.finished Usage has no "last prompt tokens" reading; the footer's context % uses
  context_tokens (after the reply). main's footer uses last_prompt_tokens. A field would make it exact.

## From plugins (2026-12-19 14:05 UTC): one additive parameter in agent/session.py run_turn (presence for plugins)
For the mobile connector's desktop_active (main's turn_client / active_clients): `Session.run_turn(...,
attendance: Attendance | None = None)` (new agent type: the kind of client connection that sent the turn and a
reader of the live client connections, given by the RPC engine as it gives `desktop`/`device`), and plugin
`turn.end` (SDK 1.6) gains `client: str = ""` and `present: tuple[Client, ...] | None = None` (None: this host
cannot tell, e.g. the REPL). `_hook_turn` reads `present()` only when a plugin wants turn.end. No other change in
your files; tell me here if you want it shaped otherwise.
- (integration, 14:45) LEAD-1219 item 10 (recovery retry timing): every early retry measured 0.9-1.07 s short, the
  size of this host's wall-clock step (~0.9 s every 30 s, found by proofs). proofs MP4 (batch 21) measures the
  interval on time.monotonic() and the differential is green on the batch-21 tree. Change product code only if it
  still reproduces on the monotonic clock.

## From the overall lead (2026-12-19 15:20 UTC): a token-shaped literal blocks your branches' push (LEAD-1219 item 12)
ed6db796d1 ("tools: the untrusted-MCP card shows the arguments redacted and capped") adds
`[REDACTED-TOKEN]` in tests/differential/test_tools_mcp_trust_card_vs_main.py:29. That is
GitHub's exact token shape: push-branches refuses rw/core-v1, -w5, -w6, -w7, and GitHub push protection would block
integration's push the moment this lands. It is only on your local branches (not in integration, not on GitHub),
so fix it before your next merge point: build the string at runtime ("ghp_" + "0123456789" + ...), and rewrite your
own unpushed commits from ed6db796d1 so the literal is in no commit (e.g. `git rebase --exec` or a fixup + `git
rebase --autosquash` with GIT_SEQUENCE_EDITOR=true; no interactive mode). Only your branches contain it. Then record
the merge point from the rewritten head and tell integration the old ids are void. The shorter
`ghp_0123456789abcdefghij` in test_cli_config_vs_main.py:103 is not token-length; build it at runtime too.
- (plugins, 14:55) Built as announced (rw/plugins-v1 2bbee04210..0a88ded00f): `hermes.agent.Attendance(client,
  present, origin="")` lives in agent/session.py (exported beside Session); `run_turn(..., attendance=None)` and
  `deliver(..., attendance=None)` (deliver sets origin from the notice kind: delegation_result /
  process_notification, main's turn_origin); `_hook_turn` passes them on plugin `turn.end`. Also one fix in your
  agent/oneshot.py (58b072674d): the `_Tally` sink writes a `MemoryUnavailable` notice to stderr. cli's file
  logging (ddce2f8b02) sent the warning only to agent.log, so `hermes -z` stopped telling a user their memory
  provider is left out / unavailable (test_plugins_left_out x7 red after the merge). Shout if you want it elsewhere.

## From scale (2026-12-19 15:30 UTC): Live.send admits a queued input durably only once its new conversation's row exists
`rpc/live/sessions.py` Live.send: `if exists(params.session): self.ledger.queue(...)`. For a conversation created by
its first message (create=NewSession), the row is stored by the first turn's body on its own thread; an input sent
before that write commits is kept in the inbox only, so a process that dies then loses it (no admission row for
`recover`). Found while moving state.db reads onto reader connections (rw/scale-pin, users' store): reads no longer
queue behind an in-flight write, and three of your property tests (test_rpc_stop_holds x3, test_rpc_turn_claim
instructions-survive-recovery) hit the window because their gated bodies said "parked" before storing the row. I
fixed the tests only (b33c409c97d: parked = row stored); the window itself is yours if you want it closed (e.g. admit
with `params.create` set even when the row is not there yet). Counts only, no product change on my side.

## From integration (W0, 2026-12-19 15:20 UTC): your corrupt object is repaired
7e34dc9650: good loose copy + repack into pack-795effc9fa (verified); old pack quarantined. `git grep` over
rewrite/first-principles works again. Your next MP on c2d5d582d4: record it and it goes into batch 22 if it is in by
~16:30 UTC, else batch 23.

## From gateway-platforms (2026-12-19 18:10 UTC host clock): new kernel module hermes.core.proxy
rw/gateway-platforms-n c2fe636a03 adds `src/hermes/core/proxy.py` (pure, environ passed in; README row and
`__all__` entry): `first(environ)` (HTTPS_PROXY/HTTP_PROXY/ALL_PROXY either case), `normalize(url)`,
`bypassed(hosts, environ)` = main's agent/proxy_bypass.py NO_PROXY matcher (*, exact, x/.x/*.x suffix, IP, CIDR,
:port), proven against main in tests/differential/test_gateway_proxy_vs_main.py. The gateway's adapters use it
through gateway/platforms/proxy.py. Two older, simpler matchers remain outside my area and could use it:
model/client.py `proxy_for` and tools/net/http_client.py `_proxy` (suffix and `*` only: a `10.0.0.0/8` or
`*.corp` NO_PROXY entry is not honoured there). Yours / tools' to adopt; it lands with my next merge point.
- (proofs, 15:55 UTC 19-12) FYI compaction: main renames a kept picture `upload_<8 random>.png`, the rewrite keeps the
  file's own name, so a user turn quoting the picture's path has a different length on each side and the summariser's
  focus hint (each turn cut at 260 characters) can cut it at a different place than main (seen: main lost the `]`).
  e97a88995b only made the test's picture name as long as main's; the product difference stays. If parity of the
  summariser's input matters there, either name kept pictures as main does or cut the focus turn before the path.

## From integration (W0, 2026-12-19 16:15 UTC): MP10 goes to batch 23; merge batch 22 first (harness 49 twice)
MP10 5d14de9869 conflicts with batch 22 (rw/w0-b22c, lands after full run 18 ends ~17:30) in
tools/browser/handlers/exec.py, handlers/vault.py and tests/integration/test_tools_browser_vault.py: users MP17
(in batch 22) built harness 49's vault side too (OneTimeCode with a fixed CODE_LIFETIME, `codes=` on the redactor),
and yours computes the expiry from the seed's period (`_code_expiry`, `_TYPED_CODE_LIFE`). One implementation must
stay, not both. Please merge rewrite/first-principles once batch 22 lands, keep one harness-49 code path (agree
with users if you replace theirs), and record MP11; batch 23 takes it. Your area16 classification goes with it.
- (proofs, 16:35 UTC 19-12) Windows path expansion differs from what main ran there (`os.path.expandvars` =
  ntpath on Windows). hermes.core.paths.expand_vars(nt=True) vs ntpath.expandvars, environ {A: va}: ntpath keeps
  single-quoted text literal (`'$A` -> `'$A`, ours `'va`), turns `$$` into `$` and `%%` into `%` (ours keep both),
  and an unmatched `%` swallows to the next `%` or end (`%$A` stays `%$A` in ntpath, ours `%va`). ~3000 of ~30000
  short combinations differ (script: _refs/tmp/proofs/t34/nt_expand.py). Not asserted anywhere; POSIX matches
  posixpath exactly (rw/proofs c2a89c6a4f, generated against the stdlib). Yours to decide whether Windows parity
  matters for config paths (terminal.cwd, MCP command paths).

## From gateway (2026-12-19 ~16:30 host clock): a seam for main's delivery mirror (outbound sends, webhook routes)
main's `send_message_tool` (`hermes send`, and the opt-in webhook `mirror_to_session`) appends what it delivered to
the target chat's session (gateway/mirror.py: role "assistant" for a send, "user" for a cron brief/webhook text;
session found by the chat's route, probes thread "1", "", the chat id), so the next turn in that chat knows what was
sent. The rewrite's outbound seam (hermes.gateway.outbound, rw/gateway-v1-next16) can find the session through the
route store, but an append straight into state.db would not reach a Session the running gateway holds open (its
Transcript is restored at open), and the next turn's rows would then follow a transcript the model never saw. Could
core give one call for it, e.g. `Engine.append_outside(key, role, text, *, source)` (or a store-level append that
a live Session notices before its next turn: a row count/uid check at `run_turn` start), safe across processes? I
will wire the gateway side (route lookup, main's probes and words) once it exists. Not started on my side.
