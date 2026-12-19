# Plan: gateway-v1 (W5: messaging gateway and model layer at parity)

Worker `gateway`. Worktree `/home/dev/workspaces/_refs/wt2/gateway-v1`, branch `rw/gateway-v1` (from
rewrite/first-principles 697513e950, which holds rw/gateway-parity 80899e8c78 and rw/gateway fb02fe478b).
Wrapper `/home/dev/workspaces/_refs/wt2/gateway-v1.sh`. Scratch `/home/dev/workspaces/_refs/tmp/gateway-v1/`.
Main env for differentials: `source /home/dev/workspaces/_refs/tmp/gateway/r5/env.sh`.
Older notes: plans/gateway.md, gateway-parity.md, platforms.md, deps.md, deps-platforms.md. Audit:
tmp/audit-1213/gateway_models.md, critic.md.

## Progress board (gateway core + HTTP API; updated 2026-12-19 ~15:40 host clock)
Scope: API routes, run approvals, held queue in chats, restart leftovers, onboarding note, busy tips, harness
items, outbound sends (`hermes send` seam). Platforms (Telegram depth, Slack reactions rest, Discord voice,
capability rows) -> gateway-platforms.
- Merge points  [#########-] MP1-MP7 landed (MP7 in batch 20). MP9 cd7372c754 NOT landed (batch 21 skipped it;
                             integration asked for MP10 on 3f8e17d5ec+). MP10 RECORDED rw/gateway-v1-mp10
                             b958a0d7ac (supersedes MP9). Worktrees: wt2/gateway-v1-hooks on rw/gateway-v1-next16
                             (= next15 7f5cfad547 + aa6011ef2a outbound + a37ca7d7f7 stream-close test fix) = MP11
                             material; wt2/gateway-v1-b detached (area runs); wt2/gateway-v1 detached at MP9.
- API routes    [######----] built: runs approvals/clarify, /api/jobs*, /v1/responses items, /v1/skills,
                             plugin routes, /v1/toolsets (next10 e5c96c5605); left: /api/model/options, runs
                             resolve-unknown, /api/cron/fire (Chronos: ASKED the lead)
- Restart       [#########-] chat/API turns, cron runs (MP6), background delegations (next7 4ba7a7e6cb);
                             left: app-server sends after the verdict (needs a Live "start no new turn" gate: core)
- Harness items [######----] done 16(core) 21 27 29 33 34(chat side, next7) 66; partial 45(chat half) 36(secret)
                             39(/approve all) 43(card copy); open 4 15 17 22 23 26 31(photo) 47 48 65
- Chat core     [#########-] done: held queue, flap, pause, busy tip, /stop processes, clarify one-at-a-time, /btw
                             hook, typed approvals, first-contact note + /sethome gate (next6 db49df85bf),
                             skip_context_files (next7), /usage cache-write totals (next7)
- Seams built on next10: feed.Later result/file (9b9da14177: /bg media + /save), chat /yolo (e00cc05d69).
- Seams built on next10/next11: Display re-read (a0fdcd71b9), Pick asking + plugin commands in chats (ddc1e0f64a).
  MOOT: plugins' engine.ended(key, "expired"): main retired timed session_reset (1d5d059410; core rotates only on
  /new); the rewrite's doctor warns as main's; main's gateway start-up warning line is not built (a log line).
- RUNTIME FOOTER design (not built): main gateway/runtime_footer.py, display.runtime_footer {enabled, fields
  [model, context_pct, cwd] + latency, served_model} with display.platforms.<p>.runtime_footer over it; final reply
  only: non-streamed = text + "\n\n" + footer in one message, streamed = trailing message. Plan: feed._committed
  holds a tool-call-free reply while the footer is on and shows it at TurnFinished with the footer; context % =
  last call's prompt / window: needs a read-only Session window + last prompt reading (core's agent/session.py
  _readings, compaction.policy.context_length): ask core or add a property.
- Seams others asked for, not built: Display re-read per message for
  /verbose /footer (slash 13:50); plugins' engine.ended(key, "expired") at the reset policy's expiry (plugins
  12-13); Pick rendering in chats (slash 09:05) for /model, /mute, /topic; /goal notice after reply; review lines
  held while a chat command answers (slash 19-12 10:15, /refine race); skills_offered baseline at connect (slash
  19-12, needs slash next10 landed); harness 45 chat half on core's Live.lock_answer (core MP8); typed outbound
  send(home, target, text, media) for cli's `hermes send` (claimed 19-12 11:00). Not mine any more: harness 15
  (core), kanban artifacts upload (gateway-platforms).
- HARNESS 31 busy photo FIXED on next16 34f5b7f6c6 (a picture while a turn runs queues behind it, main's fast
  path; integration test asserts main's order, red without). Still open from 31: main MERGES grace-window
  follow-ups and photos into ONE pending input in interrupt/steer mode (run_inbound.py:763
  merge_pending_message_event, merge_text=True); the rewrite queues each as its own turn (needs a Live
  "join the queued input" verb or bursts spanning the running turn: design first).
- HARNESS 31 (busy photo) draft: tmp/gateway-v1/test_gateway_busy_photo_vs_main.py.draft (not in the tree). Found:
  main never interrupts for a photo (run_inbound.py:676 merges it into pending); ours sends a photo through
  bursts then busy_mode, and Live interrupts for an input with attachments (_redirect_locked refuses them), so in
  interrupt mode ours cuts the running turn (test_gateway_telegram pins that). The draft could not show it: the
  burst settle window let the held turn finish first, and main's vision path describes the picture through the
  fake provider (eats a script step). Next try: hold the first turn on a tool call (terminal sleep) so the
  photo lands mid-turn; give main a vision-capable model name or compare only shown[0] and the ask count.
- OUTBOUND + DIRECTORY on next16 (MP11 material, head bd657abaf3): e06c36dd8b refusals carry the platform's words
  + delivery/retryable (main's DeliveryOutcome); Telegram captions as HTML; bd288d7c00 send rules on PlatformSpec
  (targets/phone_targets/caption_chars/quiet, hermes.gateway.send_rules), plugin platforms, left-out test;
  a012e2ecaf names resolve through channel_directory.json + aliases (directory.py reader + `--list` text; 8
  differential cases); 8caa51df08 the gateway writes the directory (Routes.chats = main's
  list_gateway_sessions; on connect + every 5 min); bd657abaf3 ListsChannels protocol. Differential file:
  20 cases pass. Still open: mirror (asked core 16:30 in core-v1.md), WhatsApp mentions, Slack user->DM, other
  adapters' open_to_send/list_channels (gateway-platforms), factory errors other than Fatal.
- OUTBOUND SEND slice A BUILT (next16 aa6011ef2a; differential 9 cases vs main's `hermes send --json`, 2 replays
  red; told cli + gateway-platforms (SendsAlone for their adapters)). Goes in MP11, not MP10. Gaps (advisor
  15:40, add a differential case each): refused sends lose the platform's error ("did not confirm"); marked-up
  captions (Telegram adapter captions are plain); plugin platform spec used after its Plugins host is closed;
  factory errors other than Fatal raise (main: {"error": "Send failed: ..."}); platform switches in outbound.py
  (explicit(), _CAPTION_CHARS, _silent) belong on PlatformSpec. Then: channel directory + --list, mirror into
  the chat's session (main gateway/mirror.py: role assistant, routes lookup probes "1", "", chat), mentions.
  Original design note: main
  gateway/outbound/{send,targets,senders}.py (1133 lines) + send_cmd.py (cli's). Design: hermes.gateway.outbound
  .send(home, environ, target, text) -> Sent | Refused: parse "platform[:ref[:thread]]" as main's targets.py
  (explicit: numeric, E.164 on photon/signal/sms/whatsapp, matrix !/@, xmpp JID; else channel directory: NOT
  BUILT in the rewrite, gateway.md:436), home channel fallback (main's words), MEDIA:/[[as_document]] via
  media.directives; deliver = the platform's factory (assembly) -> adapter.connect() (contract: checks
  credentials only) -> Lane + Reply.show(final) + lane.attach -> close. Not first: mirror into the chat's
  session (main mirror_to_session), cron duplicate skip, relay egress check, Slack user->DM, partial results.
- STILL BLOCKED: silence markers (cli f2188a2ff7 hermes.core.silence not in integration). Not started: chat
  /update watcher (GatewayHost.start_update for slash), SMS cut-then-render (writes.py), Slack flake
  test_a_channel_answers_mentions_in_a_thread_and_follows_it (users' 02:45 note: wait for the turn's end).

## Merge points
### MP11 CANDIDATE: rw/gateway-v1-next17 c97945a6d9 (wt2/gateway-v1, now on next17; next17 = next16 34f5b7f6c6 +
c97945a6d9 directory order pinned (tiebreak + test runs each chat in its own gateway run; ordered assertion
restored, 3/3) and sqlite3.Error in the directory task logged, not fatal). Area at 34f5b7f6c6 below.
Cron tick courier (outbound.Courier for `hermes cron tick` script jobs with no gateway, main's standalone lane)
DRAFTED, not committed: tmp/gateway-v1/courier.patch. Needs: ownership (cron.md lists it "not done"; the
wiring is in cli/commands/cron.py), the empty-message guard, non-chat targets' error, and a differential
against main's `hermes cron tick` red with courier=None before it lands.
(was: rw/gateway-v1-next16 34f5b7f6c6 (wt2/gateway-v1-hooks; on MP10's base + integration c2d5d582d4))
Contents beyond MP10: outbound sends for `hermes send` (aa6011ef2a, e06c36dd8b, bd288d7c00), channel directory
read + resolve + write (a012e2ecaf, 8caa51df08, bd657abaf3), Telegram captions as HTML (e06c36dd8b), pause
harness steer wait (f3eaaee1ec), busy photo never interrupts (34f5b7f6c6). Also on next16 but already in MP10 by
cherry-pick: a37ca7d7f7 (= 73d05aec13), 634ed5efad (= b958a0d7ac).
Evidence so far: checks.sh Python at bd657abaf3 clean (mp11/checks-hooks.txt; TS not checked in -hooks: no TS
change on next16). Differential test_gateway_outbound_vs_main 20/20; integration test_gateway_outbound 4/4;
telegram/lifecycle/loopback/session property pass. RUNNING: area at 34f5b7f6c6 in -hooks (mp11/a-*.txt) - do not
edit -hooks until area.out has rc. TO DO: checks.sh with TS in -b (after MP10's shuffles), 3 shuffles of the
new tests, record MP11 (branch rw/gateway-v1-mp11 = next16 head).

### MP10: rw/gateway-v1-mp10 b958a0d7ac (19-12 ~16:20 host clock) checks + area + delta (full suite: integration's batch)
SUPERSEDES MP9 (contains it). = next15 7f5cfad547 + cherry-picks of a37ca7d7f7 (73d05aec13) and 634ed5efad
(b958a0d7ac). Branch rw/gateway-v1-mp10 in wt2/gateway-v1-b. Contents beyond MP9 cd7372c754:
- merge of integration c2d5d582d4 (ff264e765d): slash's /btw hold moved into feed.Later.replied() (every caller
  replies in a finally, plugin commands included); slash_host/doctor imports both sides; REASONS capabilities row
  mine, update rows integration's; contract.ts/tern integration's (--check 0 both).
- 1a40f9f633 634cdb7a58 1b7fb638b7 a397266dc3 (next15 before: harness torn line, review fixes, harness 65 digest
  at policy acceptance).
- What a user can now do: a fast /btw or /background result never comes before the command's own ack
  (ea0e60bc4f, red without); /refine's review line comes after its "Reviewing..." reply (91bd2c382a, red
  without); chat /stop says "⚡ Stopped ... Also stopped 1 background process(es)" first and is not followed by a
  spurious "❌ Background task failed ... exit -15" (e286754c1a + b958a0d7ac; slash's strict xfail removed; the
  differential now compares the next thing shown too; red without; main probed: nothing after its reply in 120 s);
  a chat's first /reload skills finds a skill installed since the gateway started (fdee8e5f08; slash's strict
  xfail removed, 3 reload differentials pass).
- Tests: 7f5cfad547 session property settle (the 1-in-6 held-invariant failure REPRODUCED with a logging copy:
  tmp/gateway-v1/held/fail-1.log, a cancelled turn counted as parked; product right; 18 clean runs after);
  73d05aec13 stream-close test's fake runtime has a home (failed on the integration head too).
- b16cf5eb53 footer latency typed Seconds (checks: gateway bare_time 51>49 after the merge).
Evidence (tmp/gateway-v1/mp10): checks.sh at b958a0d7ac (checks3.txt): ty/ruff clean, boundaries/patterns
clean, slop 0 rose, py types 0 over, just typecheck/lint/fmt-check 0, just types 0 over. Area (scripts/area.sh,
3 processes, load 50-100) at 91bd2c382a (a-*.txt): failures = test_gateway_stream_close x2 (base, fixed by
73d05aec13), test_gateway_main_home x3 ERROR (main's world generation under load; the file passes 3/3 alone,
mainhome.txt), test_gateway_pause_vs_main[queue] (passes alone 4/4, pq-*.txt). Delta at b958a0d7ac:
test_slash_gateway_vs_main whole file rc 0 (d-slash.txt); command_later + stream_close + session property +
pause + rpc_btw + loopback e2e (d-rest.txt): only pause[steer] under load (harness: steer's answer collected by
the next step; f3eaaee1ec on next16 waits for it; 6/6 alone). Shuffled x3 of the delta ids: see below.
NOT in MP10 (MP11 material on next16): outbound sends, Telegram captions formatted, send rules on PlatformSpec,
the pause harness wait.

### MP9: rw/gateway-v1-mp9 cd7372c754 (2026-12-19 ~13:25 host clock) checks + area (full suite: integration's batch)
= MP8 + next11/12/13 + integration 25c222ef28 merged (1999698e48: contract.ts regenerated, tern bundle rebuilt,
both --check 0). What a user can now do beyond MP8:
- run an enabled plugin's /command in a chat (was "Unknown command"), and answer a command's question there as
  main asks it (clarify card; number/words pick, "skip" cancels, words move on, a command leaves it waiting)
  (ddc1e0f64a, d3dddfebdb; e2e x3, replays red);
- see the runtime footer under the final reply (display.runtime_footer, per platform, read per message)
  (e7375d1f8e; differential vs main + e2e, replay red) so /footer can bind;
- talk to bot peers without loops: a known bot gets only the model's reply (09092fe363; e2e, 2 replays red);
- get main's start-up warning for a retired idle/daily session_reset (f080d3d481; differential, replay red);
- MEDIA: tags read as main (JSON values stored text, whole tag in inline code live) (e90b8d7fc0; differential,
  2 replays red); a reply's file is sent only as checked (ef2754c9be; harness 65; integration, replay red).
- Tests: main_home oracle (2b34e7cfa2, checked against MP8's recorded failure).
Evidence (tmp/gateway-v1/mp9c): checks.sh at cd7372c754: ty/ruff/boundaries clean, slop 0 rose, py types 0 over,
TS typecheck/lint/fmt 0, just types = integration's 3 renderer rows (LEAD-1219 #3). Shuffled: 1 of 3 seeds
failed the session property invariant (timing; OPEN, see 14:30 status). Area (load 25-35): failures
= test_model_recovery_vs_main timing cases (base: fail on the integration checkout too, mp8), pause[steer] x2
(torn log line in the harness: fixed on next15 1a40f9f633; pass alone), test_gateway_profiles attach (flaky:
2 of 26 runs at cd7372c754, 0 of 11 at integration; not attributed). Full suite: full17 got a slot 13:13 but every shard hit my --timeout 1440 (24 min; others use 10800): no result.
full18 refused: full-suite.sh now says full suites are integration-only (LEAD-1219 item 11): MP9 stands on
checks.sh + area; integration's batch run is the full evidence.

### MP8: rw/gateway-v1-mp8 a0fdcd71b9 SUPERSEDED BY MP9 (land MP9 only; MP8 lacked integration 25c222ef28)
Contents beyond MP7: e5c96c5605 GET /v1/toolsets as main's (differential test_gateway_api_toolsets_vs_main 8 homes;
replay red; /v1/capabilities lists it, REASONS row updated; PluginToolset.description, plugin_table(registered=));
9b9da14177 feed.Later result/file for chat commands (/bg files, /save export; integration
test_gateway_command_later 4/4, replay red); e00cc05d69 chat /yolo seams (route yolo_toggle restored before each
message; keys.single_principal = main's; e2e + keys differential, replays red); a0fdcd71b9 display read per message
(e2e, replay red).
- checks.sh at a0fdcd71b9: ty/ruff/boundaries clean, slop 0 rose, py types 0 over, TS typecheck/lint/fmt 0; just
  types = the integration head's 3 renderer rows (LEAD-1219 #3) (tmp/gateway-v1/mp8/checks.txt). No TS change.
- Area (scripts/area.sh, 4 processes, load ~55-60; tmp/gateway-v1/mp8/a-*.txt): failures (a) test_gateway_main_home
  every_stored_chat (main's world generation under load, 2 routes for "matrix thread": oracle fixed on next11
  2b34e7cfa2, passes there); (b) test_model_recovery_vs_main x6 retry-timing cases: base, the integration checkout
  shows 5 F in the same file at this load (mp8/recovery-integration.txt), different cases on each run, and MP8
  touches nothing in hermes.model; (c) test_gateway_pause_vs_main[queue]: passes alone at a0fdcd71b9 (load).
- WRONG at the time: integration had moved (25c222ef28, 208 commits) unnoticed; MP9 merges it. Full suite: not queued.

### MP7: rw/gateway-v1-mp7 2bdc52473f SUPERSEDED BY MP9 (land MP9 only; its full16 waiter was replaced by full17)
Contents beyond MP6 3c81653907: db49df85bf first-contact note + /sethome nudge gate (differential
test_gateway_first_contact_vs_main 4/4); b7966663ac harness 34 chat side (chat told of a turn lost with the gateway,
what it queued waits; e2e red with the hold off); 7f7f7c94e6 platform skip_context_files (NewSession.project_files
wire field + contract.ts + tern bundle; differential red when ignored); 4156753708 /usage /status cache-write totals
(differential red before); 4ba7a7e6cb restart when idle waits for background delegations (red before);
b7309df2bb + d88c24426a tests read first-DM words through fake_provider.words; c68124e543 Slack thread test waits for
the turn (users' flake); 79ca7bba30 + 7981304625 static (next7's brand_call and boundaries rows); 2c20e55b04 chat
/update watcher (GatewayHost.start_update for slash); f99dbee564 + 6aa6d1cadf + 2bdc52473f held steer only the gateway
kept stays held across a restart, not acked (test_gateway_session.py held_steer test red x2 before: ran / acked).
- checks.sh at 2bdc52473f: ty/ruff/boundaries clean, slop 0 rose, py types 0 over, just typecheck/lint/fmt 0; just
  types: the integration head's 3 renderer rows (LEAD-1219 #3, desktop/panels; this branch changes no renderer
  file) (tmp/gateway-v1/mp7c/checks.txt). `bun apps/tern/build.ts --check` 0 at next8 (mp7b/tern.txt; next9 adds
  no TS).
- Area (scripts/area.sh, 4 processes, load ~60) at next8 2c20e55b04: rc 0, nothing failed (mp7b/a-*.txt), incl.
  test_model_recovery and the session property with a fresh seed. Delta at 2bdc52473f: test_gateway_session (+ seed
  3299...0230), rpc_stop_holds property+e2e, rpc_turn_claim, gateway_loopback e2e: rc 0 (mp7c/delta.txt).
- full16 QUEUED 09:45Z from wt2/gateway-v1 (branch rw/gateway-v1-mp7; tmp/gateway-v1/full16.out; ~7 waiters ahead):
  DO NOT edit wt2/gateway-v1 while it waits/runs.

### MP6: rw/gateway-v1-next6 3c81653907 (2026-12-15 02:55Z; = f1a3d0688c + integration d2b7a2f0f0) FULL SUITE PENDING
Contents beyond integration: restart when idle waits for this process's running cron jobs (7a6612746b, wedged
past main's allowance excluded, main 69266ecb42) and a run claimed while the verdict is taken (f1a3d0688c); see
the MP6 candidate block below for tests and replays. Merge of integration d2b7a2f0f0 was clean.
- checks.sh at 3c81653907: ty/ruff clean, slop 0 rose, types 0 over, TS typecheck/lint/fmt 0 (tmp/gateway-v1/mp6/
  checks.txt, after `just install`); `bun apps/tern/build.ts --check` 0 (mp6/tern.txt).
- Area at 3c81653907: test_gateway_restart_when_idle, test_cron_restart_claims, test_gateway_lifecycle,
  e2e test_cron_gateway + test_cron_gateway_bots: all pass (mp6/area.txt, rc 0).
- full15 at the pre-merge parent f1a3d0688c (load 100-230): 8902 passed, 21 failed, 6 errors in 4799 s. Triage:
  terminal-UI/TUI e2e (cli_tui_busy/prompts/left_out, repl_consent/hook_consent/plugins_cli [terminal-ui], tern
  surface x2: the hooks worktree has no TUI bundle, base env row), setup_vs_main x3 + cli_vault (env rows),
  redact linear (load), test_gateway_session property: "p0 never settled" (its 15 s settle deadline at load ~200,
  then FlakyStrategyDefinition; passes alone at b7966663ac), others outside gateway/model (profile delete,
  connectors, status_full legacy slots, agent_images ERROR, edit_history ERROR): for their owners if the batch
  run shows them too. Nothing in gateway/model failed on its own.

### MP6 candidate: rw/gateway-v1-next5 f1a3d0688c (wt2/gateway-v1-hooks) = MP5 + restart waits for cron runs
- 7a6612746b (wait for running cron jobs; wedged past main's allowance excluded) + f1a3d0688c (a run counts from
  its CLAIM; Inflight.close waits for a claiming pass; the restart wait closes cron claims, re-reads work, and
  only restarts on an empty read). Tests: test_gateway_restart_when_idle 7/7 (2 new: proofs' repro red before;
  wedged red with the exclusion removed); test_cron_restart_claims 3/3, red 3/3 with close not waiting for the
  pass; cron property/integration/e2e + gateway_lifecycle pass (mp6-cron2.txt). checks.sh Python clean
  (checks-mp6b.txt; TS not run there: no node_modules, slice has no TS). NOT run: proofs' formal/gateway_restart
  (on rw/proofs b9dd3af9f8, not in integration).
- full15 QUEUED 01:20Z at f1a3d0688c (setsid; tmp/gateway-v1/full15.out; timings tmp/w0/timings); ~8 waiters
  ahead. Record MP6 from it, or as "full suite pending" per LEAD-1215 #1.

### MP5: rw/gateway-v1-next a8ca782c6b (2026-12-15 00:55Z; = 3dcea6c1a4 + integration b7ff34b396 + tern bundle) FULL SUITE PENDING
Recorded per LEAD-1215 #1: targeted tests + checks.sh green; my full run (full15, queued at next5 which contains
this) waits for a slot on a host with many D-state processes. Contents: see the 3dcea6c1a4 block below.
- checks.sh at 6993094ab0: nothing rose, ty/ruff clean, TS typecheck/lint/fmt 0 (checks-mp5f.txt); a8ca782c6b only
  regenerates plugins/hermes-tern/frontend/dist/entry.js: `bun apps/tern/build.ts --check` 0, tern tests 25/0.
- Area (scripts/area.sh, 3 processes, load ~70; mp5f/a-*.txt): all pass but two, both passing alone at this tree:
  test_platform_slack::test_a_thread_with_a_conversation_is_followed_after_a_restart (3/3 alone: load), and
  test_gateway_main_home::test_every_stored_chat_finds_its_conversation ("matrix thread" 2 routes in main's own
  generated world; 2/2 alone here, 1/1 on the integration checkout: main-side world generation, see MP2/MP3).
- Extra (merge-touched): test_rpc_stop_holds, test_rpc_approvals, test_platform_capabilities_vs_main,
  test_slash_gateway_vs_main: 195 passed, 6 xfailed, no XPASS (mp5f/extra.txt).
- full14 (3dcea6c1a4) shards 1-4: 5695 passed, failures all base/env rows (see below).
#### MP5 working notes (2026-12-15 00:20Z): rw/gateway-v1-next 6993094ab0 (= 3dcea6c1a4 + merge of integration b7ff34b396)
- full14 at 3dcea6c1a4 KILLED 00:12Z: shards 0 and 5 sat behind `hermes import` in sync(2) (the hang 4e7a7c249d fixes;
  PIDs 506873, 1610359 stay in D state, unkillable). Shards 1-4 finished: 5695 passed, 9 failed, 2 errors, none in
  gateway/model: terminal-ui E2E x7+2 errors (no TUI bundle in this worktree: base env row), cli_vault_vs_main (env
  row), approval_detect ts02 linear (load row). Logs tmp/gateway-v1/full14/shard-*.log.
- Merge conflict only in generated packages/wire/src/contract.ts (regenerated; --check clean; the diff vs integration
  is this branch's 3 wire fields). checks.sh at 6993094ab0: nothing rose, TS 0/0/0 (tmp/gateway-v1/checks-mp5f.txt).
- Area run at 6993094ab0: tmp/gateway-v1/mp5f/ (done, see MP5). Host hang: many workers' processes are in D state
  (pm-runtime under main homes too), so a differential can hang host-side.
- gateway-platforms-n/-nb are based on 3dcea6c1a4: the head moved by the merge only.

### MP4: LANDED by the lead as fc0022cc31 (rw/gateway-v1-routes a282f6a112, integration batch 7)
full11 at a282f6a112 (--jobs 6, load 30-45): 8363 passed, 24 failed, 5 errors (tmp/gateway-v1/full11.out). Gateway
ones rerun alone: test_platform_mattermost_wait = a test-oracle bug (int('0\x1f')), fixed on -next 3d56a18a5c;
test_gateway_render_vs_main, test_gateway_takeover_from_main, test_core_session_in_main: MY WRAPPER's fault, not the
tree: wt2/gateway-v1-hooks.sh exported BENCH_CWD (to point gateway-v1.sh at the hooks tree) and b.sh honours it, so
every run_baseline/main gateway ran main in the rewrite tree ("Hermes's dependencies changed; installing them...",
exit 1). Fixed 11:20 (gateway-v1.sh unsets BENCH_CWD after its cd): all three pass at a282f6a112. Other full11
differential failures run under that wrapper (setup_vs_main, consent, cli_tui) may share the cause; MP4 is landed,
so the integration worker's own full run is the one that counts. full12 runs through gateway-v1.sh (no BENCH_CWD).
test_slash_gateway_vs_main rollback = slash's (fixed in integration b2afa40e93); test_gateway_bots_vs_main ERROR
passes alone.

### (earlier) MP5 candidate: rw/gateway-v1-next 3dcea6c1a4 (wt2/gateway-v1; = old -next + -next2 + -next3 + -next4 + integration 87288d4c0f)
Contents beyond integration: everything listed in the old MP5 block below (run approvals/clarify, /api/jobs*,
/v1/responses items, unattended refusal, backoff cap, launch-profile rescan, kanban cadence, usage buckets,
Slack reactions, harness 21/27/29/31-gateway/66) PLUS -next3: harness 33 chat side (/stop holds, /queue
releases, /queue clear), harness 45 chat half (one clarify question at a time, main's reply reading), chat
/stop ends the chat's background processes, main's one-time /busy tip, secret prompt closes undelivered (36),
approval card time limit (43), typed /approve [all] [session|always] and /deny [all] [reason] confirmations
with the reason relayed, GatewayHost.deliver for slash's /btw, flap oracle fix, pause differential fix; -next4
(advisor review): profile re-scan reads settings so the tip's config latch does not rebuild a named profile
(e51ed8b7c3, red before), card limit from approvals.timeout (3dcea6c1a4), a lost approval race is said, the
session property's held-waits invariant (86f574099b, red with holds ignored), a left-over steer at /stop E2E.
- checks.sh at 3dcea6c1a4: nothing rose; TS typecheck/lint/fmt exit 0 (tmp/gateway-v1/checks-mp5e.txt).
- Area: all gateway test files (the "_gate" pattern caught every test_gateway_*) at the commit before 2b420957d2
  plus approvals: failures were the busy-tip tests (fixed in f9780d1c7b), port-collision ERRORs (api_sessions,
  approval_gate allowlist: 67 passed rerun alone; tmp/gateway-v1/approval-area.txt) and
  test_gateway_main_home::test_every_stored_chat_finds_its_conversation on "matrix thread" (2 routes). OPEN: the
  -routes fix (MP3 note) covered DM rows; rerun alone at 3dcea6c1a4 and on the integration checkout before
  calling it main-side.
- TO RECORD also: if full14.out reads "Terminated" or no full-suite.sh waiter for full14 exists, re-queue (full13's
  sleep was killed at 19:06 by an unknown hand; its waiter lived on and was killed by me at 20:30).
- full14 QUEUED 20:25 at 3dcea6c1a4 (setsid; tmp/gateway-v1/full14.out; full13 was "Terminated" while waiting).
  DO NOT edit wt2/gateway-v1 while it runs. New work: wt2/gateway-v1-hooks (rw/gateway-v1-next4 = 3dcea6c1a4; branch
  rw/gateway-v1-next5 from there for anything new).
  TO RECORD: triage against the base set (see the old block), rerun new failures alone, write "### MP5".

### (old) MP5 candidate: rw/gateway-v1-next b8c3ca38e1
Contents: run approvals (80c916705a, 102f2a00fc), unattended chat-completions refusal (cee25f3886), /v1/responses
items (f99abf8c83), /api/jobs* (308f8014c4, 22cbed0e39), retry backoff cap (f97447c134, harness 29), launch
profile re-scan fix (7256f46de3, 5bb8c21c94), kanban notifier cadence (6bbe852c17), usage buckets (04c047b5be,
756146aee4, harness 66), run clarify (8d98e08c89, 3c0226405d), Slack reactions (50d962eb2f, de2f260a2c),
static (09b399eada). checks.sh at b8c3ca38e1: no rise, TS typecheck/lint/fmt exit 0 (tmp/gateway-v1/checks-mp5.txt).
Area suites at b8c3ca38e1 (42 gateway files + slack + usage + session facts + pause): all pass but
test_platform_slack::test_a_dm_is_answered_once (a load race: passes 3/3 alone) (tmp/gateway-v1/area-mp5.txt).
After it: d857d755de (harness 31 gateway half + Telegram follow-up grace), 3d56a18a5c (mattermost oracle).
checks.sh at 3d56a18a5c: no rise, TS exit 0 (checks-mp5b.txt). full12 QUEUED at 3d56a18a5c (wt2/gateway-v1;
tmp/gateway-v1/full12.out; timings full11). DO NOT edit wt2/gateway-v1 while it runs: new work continues in
wt2/gateway-v1-hooks on branch rw/gateway-v1-next2 (from 3d56a18a5c; wrapper wt2/gateway-v1-hooks.sh).
TO RECORD MP5 when full12 ends: triage each failure against the base set (browser_exec 9, browser_vault 4,
computer_use 3, agent_import_cost 2, structure_slop, core_type_ratchet, core_tools_surface, cli_repl
start-modern/secret/ctrl-c, setup_vs_main, cli_vault, services_setup_secrets, terminal-ui/tern without a TUI bundle,
redact/approval_detect linear-cost properties under load); rerun every other failure alone in wt2/gateway-v1
(gateway-v1.sh, now without the BENCH_CWD leak) and, if it fails there, on the integration checkout
(`cd /home/dev/workspaces/hermes-agent && /home/dev/workspaces/_refs/n.sh .venv/bin/python -m pytest ...`, with
`source _refs/tmp/gateway/r5/env.sh`); then write "### MP5" with the commit, checks-mp5b.txt and the triage. Delete
tmp/gateway-v1/full11 after (full12 used it for timings).
Open from MP5's content: (a) photo while busy: test_gateway_telegram pins "interrupts" but the harness report reads
main as never interrupting for a photo (run_inbound.py:677 vs the durable path :820): settle with one case on a
main-vs-rewrite Telegram harness; harness 31 stays open until then. (b) grace follow-ups: main MERGES them into one
pending turn in interrupt/steer mode (merge_text=True); the rewrite queues each as its own turn: two follow-ups
inside the window differ (a differential case to add).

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

### MP3: rw/gateway-v1 8512a9cddc (2026-12-13 21:30; on MP2 + the integration head 9442ebf908)
Contents: plugin HTTP routes on the gateway's listener for the mobile app connector (55b7adf4f7, API 1.5
`[[http]]`); left-out items named in one plain line and degraded (97c0562daa: Codex app-server runtime, Feishu/
QQ Bot/Weixin/X Chat slots, Teams pipeline notifications acked and dropped); API request hang when a session
cannot open (679f9fdec9); chat/API conversations run in TERMINAL_CWD, not the profile home (629a5685f6);
GET /v1/skills + bundled skills synced at gateway start (14c92da678, 8512a9cddc); stream-close stand-in
(3d71bc98a2).
- checks.sh IDENTICAL to the integration head 9442ebf908 (tmp/gateway-v1/checks-mp3.txt).
- Area: gateway integration + e2e api + manifest + rpc_plugins + vertex/entra green; sessions differential 62/62;
  lists differential; new tests shuffled x3 clean (shuffle3-*.txt).
- Full suite full8 (--jobs 6, --timeout 10800, load 25-35 with the users worker's suite beside it): 8018 passed,
  33 failed, 1 error (tmp/gateway-v1/full8.out). Triage: base set as MP2 (browser_exec 9, browser_vault 4,
  computer_use 3, agent_import_cost 2, structure_slop, core_type_ratchet, core_tools_surface, cli_repl
  start-modern, services_setup_secrets); environment (setup_vs_main x3, cli_vault); load (cli_repl ctrl-c,
  slash_terminal compact, bedrock nova-guardrail error: passes alone). Checked alone on the integration head too:
  cli_repl[secret] and tools_approval_detect::test_ts02_detection_is_linear fail there as well (base).
  tools_mcp::test_lazy_server_is_offered_from_the_schema_cache... is flaky (1 of 3 alone at MP3, 3/3 pass on base;
  MP3 touches nothing in hermes.tools: the test reads mcp_schema_cache.json right after a surface build that writes
  it in the background: a race for the tools owner). test_gateway_main_home::test_every_stored_chat_finds_its_
  conversation failed again, this time on "signal group (alice)" with 2 routes in main's own state.db (MP2's
  failure was "telegram group"): main rewrites an earlier chat's DM row during a later turn. FIXED on
  rw/gateway-v1-routes by attributing only rows no earlier chat owns when a turn wrote its own.

### MP2: rw/gateway-v1 9c320f67db (2026-12-13 18:45; = 7a17df8917 + d3dfd4369c + rewrite/first-principles 9442ebf908)
Contents beyond the integration head (src/tests diff = 10 files): Telegram shared location/venue/live location
(b9f3751fa5, LINE+Telegram share hermes.gateway.references), helper's discord/matrix capability rows (42596a3ed9,
173/218 rows proven). d3dfd4369c is already in integration as c48b0bbd84, so it merged clean.
- checks.sh IDENTICAL to the integration head 9442ebf908, TypeScript included (just typecheck/lint/fmt-check exit 0
  on both) (tmp/gateway-v1/checks-mp2b.txt vs checks-base-9442ebf908.txt).
- Full suite full6 (--jobs 6, load 25-30): 8008 passed, 33 failed, 1 error, 53 skipped, 7 xfailed
  (tmp/gateway-v1/full6.out). None in gateway/ or model/. Triage: base set as in MP1 (browser_exec 9,
  browser_vault 4, computer_use 3, agent_import_cost 2, structure_slop, core_type_ratchet, core_tools_surface,
  cli_repl start-modern); worktree environment (setup_vs_main x3, cli_vault_vs_main); load (redact linear x2,
  cli_repl ctrl-c); new this run and passing alone at 9c320f67db: slash_terminal compact, platform_whatsapp
  bridge wait, tools_file_publication windows retry, tools_video_surface error; test_services_setup_secrets::
  test_a_typed_key_reaches_env_only fails alone too, in code MP2 does not touch (Hypothesis finds "true" in the
  "_secrets: true" comment line: a test bug, for its owner).
- The open differential is closed: test_gateway_main_home::test_every_stored_chat_finds_its_conversation passed in
  full6 at 9c320f67db; with the stand-in diffs additive and main_home.py importing no rewrite code, the earlier 3/3
  was main's world generation (it also produced 2 routes at 10:28, before the location work).

### (superseded) MP2 candidate: rw/gateway-v1 7a17df8917 (= MP1 + rw/gateway-v1-tg: Telegram location b9f3751fa5,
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
   - [x] Codex app-server runtime: OUT of v1.0 (lead 14:10); seam + plain line + fallback in 97c0562daa
4. [x] Gateway host capability shape agreed with W1 (slash): answered under "From gateway" in plans/slash.md
   (GatewayHost(ServerHost); slash owns slash_host.py; I render choices as Buttons when they name the shape).
5. [ ] Proof per finished area: 5 main fix commits replayed, platform suites x3 shuffled, coverage.

## Status log
- 16:25 host clock 19-12: MP10 RECORDED (rw/gateway-v1-mp10 b958a0d7ac; shuffles running: tmp/gateway-v1/mp10/
  shuffle-*.txt, shuffle-summary.txt). SLIP: my first shuffle script collected no ids (pytest 9's `-q
  --collect-only` prints counts) and so ran an UNFILTERED pytest in -b for ~6 min (16:14-16:20); killed by PID
  (timeout 2487625, pytest 2487627, its hermes 2594173 and main's gateway 2594626); nothing left running. The
  script now refuses an empty id list. next16 (wt2/gateway-v1-hooks) = MP11 material: outbound aa6011ef2a,
  e06c36dd8b (refusal words + delivery state; Telegram captions as HTML), bd288d7c00 (send rules on
  PlatformSpec, plugin platforms, left-out test), f3eaaee1ec (pause harness steer wait). NEXT: outbound mirror
  into the chat's session (main gateway/mirror.py), channel directory + `hermes send --list`.
- 08:45 UTC 19-12 (restart after the weekly limit; host rebooted 08:34; integration still d2b7a2f0f0). Found
  wt2/gateway-v1 on rw/gateway-v1-next8 2c20e55b04 (= next7 d88c24426a + c68124e543 Slack thread test waits,
  79ca7bba30 + 7981304625 static fixes for next7's brand_call/boundaries rows, 2c20e55b04 chat /update watcher
  for slash's GatewayHost.start_update). All trees clean. checks.sh at 2c20e55b04: Python clean, TS 0/0/0, just
  types = integration's 3 base rows (LEAD-1219 #3, not mine) (tmp/gateway-v1/mp7b/checks.txt). Next: tern --check,
  area at next8, record MP7 = next8; then test_gateway_session property (base), /v1/toolsets, /api/model/options.
  09:00: f99dbee564 on rw/gateway-v1-next9 (wt2/gateway-v1-b): held steer only the gateway kept stays held across
  a restart (Live._unsent_holds; test red before; seed 3299...0230 passes; rpc stop-holds/claim/steer + loopback
  e2e pass). Note written in core-v1.md. MP7 will be next9.
  12:20: MP7 RECORDED (rw/gateway-v1-mp7 2bdc52473f, full16 queued). next10 (wt2/gateway-v1-b): e5c96c5605
  /v1/toolsets (differential 8 homes; main warm-up race handled), 9b9da14177 feed.Later result/file for chat
  commands (integration test), e00cc05d69 chat /yolo seams (e2e + keys differential). Told slash, cli, gateway-
  platforms. Next: Display re-read (/verbose /footer), engine.ended at expiry, review lines held during a chat
  command (/refine race), Pick rendering in chats, /api/model/options.
  14:30 (host clock): shuffled runs at MP9 cd7372c754 (17 tests of the delta files; tmp/gateway-v1/ids-*.txt,
  shuffle-*.txt): seeds 1, 2 clean; seed 3 FAILED tests/property/test_gateway_session.py::TestGatewaySessions
  invariant a_held_message_waits_for_queue ({'p0/b/4'} started while held), then hypothesis FlakyStrategyDefinition
  (timing). Seed-3 order failed 3 of 3 reruns, then passed twice (once with -s/verbose); alone 1 of 4 failed;
  integration checkout (lacks my held-steer fix f99dbee564) 0 of 4 alone. OPEN, TOP OF NEXT: get the steps
  (run the seed-3 order with --hypothesis-verbosity=verbose -s until it fails; save the output), decide harness race
  vs Live held-queue bug (rpc/live/sessions.py _unsent_holds / _resent_held), fix, replay. Not stated as green.
  Note: full suites are integration-only now (LEAD-1219 #11); a collection slip of mine briefly ran an unfiltered
  pytest in -b (stopped by task id after <10 min; nothing left running).
  14:00 (host clock): next15 a397266dc3: harness 65 digest taken when the policy accepts the tag (media.directives
  -> Directive.checked), not at _attach (integration test, replay red). next15 is NOT a merge point yet: head
  a397266dc3 (1a40f9f633 harness fix, 634cdb7a58 review fixes, 1b7fb638b7 comment, a397266dc3); to make MP10 run
  checks.sh + area at it (wt2/gateway-v1-hooks, wrapper gateway-v1-hooks.sh, no node_modules there: run checks in
  -b after `git checkout rw/gateway-v1-next15`).
  13:50 (host clock): next15 634cdb7a58 (review fixes: a bot's /commands answered as main; the steer-ack test proves
  the Runtime.say gate; footer released in a finally), 1b7fb638b7 (main_home comment). Told core (Checked,
  session_reset; ask: a last-prompt Usage field) and gateway-platforms (bot gating, loopback "bot"). MP7/MP8 marked
  superseded. test_gateway_profiles attach/park: 2 of 26 runs failed at cd7372c754, 0 of 11 at integration
  3f8e17d5ec: not attributed, watch it in full17. full17 venv: pyproject/uv.lock unchanged since MP7's head.
  13:30 (host clock): MP9 RECORDED (rw/gateway-v1-mp9 cd7372c754), told integration. next15 1a40f9f633 harness
  torn-line fix. NEXT (in order): (1) bot-peer gaps: a replayed bot message's acks (replay -> _send outside
  _process; needs a restart-while-busy test), approval cards to a bot-authored turn (check main first);
  (2) footer gaps: photo caption (main #74547), context % from the last prompt reading (main last_prompt_tokens:
  needs a Usage field from core); (3) /api/model/options (main hermes_cli/inventory.py
  build_model_options_payload, 1168 lines: large; the rewrite's model.views.inventory is the base);
  (4) review lines held during a chat command (after slash's Later replied() hold lands); (5) typed outbound
  send() for `hermes send` (claimed for cli); (6) answer_pick drops a rerun's Confirm/seed (when slash makes one).
  13:05 (host clock): integration moved (25c222ef28, 208 commits incl. my MP6). Merged into rw/gateway-v1-next14
  (1999698e48: contract.ts regenerated, tern bundle rebuilt, both --check 0) + next13 = cd7372c754 = MP9
  CANDIDATE: area+checks RUNNING in -b (tmp/gateway-v1/mp9c), full17 QUEUED from wt2/gateway-v1 (detached at
  cd7372c754; the MP7 full16 waiter was only polling, killed by PID and replaced). Hands off -b and wt2/gateway-v1.
  Earlier area at next12 e7375d1f8e (mp9b): only test_model_recovery_vs_main timing cases (base); checks: nothing
  rose (just types = integration's 3 renderer rows). New work: wt2/gateway-v1-hooks on rw/gateway-v1-next15.
  12:45 (host clock): next13 (wt2/gateway-v1-hooks, from next12 e7375d1f8e): f080d3d481 retired session_reset
  start-up warning (core.config.session_reset shared with doctor; differential + replay red; told cli);
  09092fe363 BOT PEERS get only the model's reply (main bot_peer_notices #137027: Runtime.say gated by a context
  flag set in _process; feed gates progress/notices/footer/failure words; e2e, 2 replays red). Bot-peer gaps:
  burst-timer/replay releases outside _process, approval prompt cards. MP9 area+checks at next12 e7375d1f8e
  running in -b (tmp/gateway-v1/mp9b).
  12:35 (host clock): next12 d3dddfebdb (a command leaves a pick waiting, as main's _hm_clarify_reply; prose = the
  listing + the words go on; e2e, replay red) and e7375d1f8e RUNTIME FOOTER BUILT (delivery/footer.py ports;
  final reply held to turn.finished, one message; streamed/files: trailing message; differential + e2e, replay
  red). Told slash (/footer binds). Footer gaps: served_model, photo caption, bot peers, context % reading.
  MP9 candidate = next11 e90b8d7fc0 (area running, load 300 earlier: noisy). Better MP9: next12 e7375d1f8e
  (rerun area+checks there once the -hooks run ends).
  12:20 (host clock): next12 (wt2/gateway-v1-b, from next11 e90b8d7fc0) ef2754c9be harness 65: a reply's file is
  sent only as checked (size+sha256 at _attach, re-checked each attempt; integration 2 tests, replay red). NOT a
  private copy: LINE (served by URL later), SimpleX (uploads later), WhatsApp bridge, signal-cli read the path after
  or outside send(); a discarded/0o600 copy would break them. Open: check-to-read window; cron courier.
  main_home oracle (2b34e7cfa2) checked on MP8's recorded run: "matrix thread" touched alice's group key ($e10, the
  thread's own conversation, as in every passing run) + bob's ($e15, an earlier chat's row rewritten late); the new
  rule keeps the key whose session got this turn's messages = $e10. ruff: checks.sh gates F,I001,TID251 (clean);
  the full rule set's E501/ASYNC rows are pre-existing at a0fdcd71b9 (platforms, slash_host:154).
  Follow-up: answer_pick drops a rerun's seed/confirm (plugin commands return neither; a registry command's Pick
  that ends in a Confirm would lose it: handle when slash makes one). Untested pick paths: requester-only, prose
  moves on, a new command drops the pick.
  12:05 (host clock): MP8 RECORDED (rw/gateway-v1-mp8 a0fdcd71b9). next11 (wt2/gateway-v1-hooks, NOT yet an MP):
  ddc1e0f64a picks + plugin commands in chats, 2b34e7cfa2 main_home oracle, e90b8d7fc0 MEDIA tags as main (17b).
  To make MP9 from next11: checks.sh + area (scripts/area.sh WRAPPER=wt2/gateway-v1-hooks.sh) + rerun failures alone.
  NEXT (in order): runtime footer (design under "RUNTIME FOOTER"; ask core for Session window/last prompt reading);
  harness 65 (artifact bytes checked at parse are the bytes sent); /api/model/options (main's inventory payload);
  review lines held during a chat command (after slash's next10 lands: their _deliverer replied() hold);
  typed outbound send() for `hermes send` (claimed for cli); retired session_reset start-up log line.
  10:55 (host clock): next10 a0fdcd71b9 display re-read per message (e2e) = MP8 candidate (area+checks running in
  -b, tmp/gateway-v1/mp8). next11 (wt2/gateway-v1-hooks) ddc1e0f64a: plugin commands in chats (were "Unknown
  command") + Pick asked as a clarify card (e2e /delegation). Told slash. Next: runtime footer (display.runtime_footer:
  main gateway/runtime_footer.py, final reply + trailing when streamed) so /footer can bind; engine.ended at expiry;
  review lines held during a chat command; /api/model/options.
- 03:40 UTC 12-15: rw/gateway-v1-next7 (wt2/gateway-v1-b, from db49df85bf) = b7966663ac harness 34 chat side
  (e2e loopback SIGKILL test; red with hold off), 7f7f7c94e6 skip_context_files (NewSession.project_files wire
  field, contract.ts + tern bundle; differential vs main red when ignored), 4156753708 /usage+/status cache-write
  totals and the usage anchor's whole prompt (users' 02:45 note; differential red before), 4ba7a7e6cb restart
  waits for background delegations (red before), b7309df2bb tests read words through fake_provider.words (the
  first-contact note broke 10 exact-text asserts in the db49df85bf area run), d88c24426a /approvals row compares
  every prompt. checks.sh + tern --check + area running -> tmp/gateway-v1/mp7/. TO RECORD MP7 when green.
- 02:45 UTC 12-15 (session resumed 02:15): MP6 RECORDED (rw/gateway-v1-next6 3c81653907). db49df85bf on -next6
  (wt2/gateway-v1): first-contact note + /sethome nudge gate (differential test_gateway_first_contact_vs_main 4/4,
  3 red with gate/others-check/latch removed; latch concurrency test red 3/3 without the lock). Gateway area running
  on it (tmp/gateway-v1/fc/a-*.txt): CHECK loopback e2e tests that compare the FIRST message's exact words (loopback
  chats are DMs, so a fresh home's first message now carries the note). New worktree wt2/gateway-v1-b (wrapper
  wt2/gateway-v1-b.sh, own .venv) on rw/gateway-v1-next7 (from db49df85bf): harness 34 chat side (uncommitted at
  02:45): Live.lost() + start(hold_behind_lost=) in core's files, Runtime._tell_lost at recover, en.yaml
  gateway.lost.interrupted; e2e test_gateway_loopback::test_a_turn_lost_with_the_gateway... green, red with
  hold_behind_lost=False. Tell core (core-v1.md) about Live.lost/hold_behind_lost param when committed.
- 00:40 UTC 12-15 (resumed): full14 killed (host sync hang); MP5 branch merged integration b7ff34b396 (6993094ab0)
  + tern bundle regenerated for the 3 wire fields (a8ca782c6b; `bun apps/tern/build.ts --check` 0, tern tests 25/0;
  NOT covered by checks.sh, check it at every merge). checks-mp5f clean. rw/gateway-v1-next5 (wt2/gateway-v1-hooks,
  from a8ca782c6b): 7a6612746b restart when idle waits for running cron jobs (hermes.cron.scheduler.Inflight; wedged
  past max(cron.inflight_max_minutes|30m, 2x interval) excluded, main 69266ecb42); close_admission stops new claims.
  Proofs' repro red before; wedged test red with the exclusion removed. checks-mp6a: Python clean, TS not run there
  (no node_modules; slice touches no TS).
  MP5 RECORDED 00:55Z (a8ca782c6b, full suite pending). f1a3d0688c closes the claim-to-register window (advisor).
  Session ended 01:25Z. Next (in order): read full15 and record MP6; fix test_gateway_main_home's oracle for
  thread rows (fails under load at MP2, MP3, MP5 on three chats, passes alone: my test, load-dependent); restart: delegations + app-server sends after the verdict; /v1/toolsets; /api/model/options; chat
  /update watcher (GatewayHost.start_update); test_gateway_session property failure; SMS cut-then-render; then the
  blocked items as their seams land (see board).
  full15 re-queued 01:20Z at next5 f1a3d0688c (see MP6 candidate). DO NOT edit wt2/gateway-v1-hooks while it runs; new work: branch from next5 in wt2/gateway-v1.
- 20:40 UTC notes read and answered: slash 20:10 (/stop between turns: done in d44a0bd077, told slash to drop the
  strict xfail); proofs 20:30 (seed 2214...4661 passes at 3dcea6c1a4: the chat hold + teardown /queue); gateway-
  platforms (told them what -next3/-next4 changed in feed._prompt, cards, tests). Still to do from notes (in
  order): proofs 19:10 restart-when-idle must wait for cron runs/delegations and stop admissions (user-facing:
  a restart cuts a cron run); cli 20:00 silence markers ([SILENT]/NO_REPLY) delivered as text (user-facing; use
  hermes.core.silence); slash 19:15 chat /update watcher (GatewayHost.start_update); core skip_context_files;
  gateway-platforms' writes.py cut-then-render for SMS.
- 20:25 UTC advisor review of MP5 acted on (-next4): re-scan signature, card limit from config (wire field reverted:
  optional_bag + TS fixtures), lost approval race, held-waits invariant, left-over steer E2E; notes to core-v1.md
  and tools.md. full14 queued at 3dcea6c1a4. Next (in order): record MP5 from full14; /v1/toolsets (port main's
  _toolset_has_keys: vision provider, Nous features, TOOL_CATEGORIES providers, env requirements);
  /api/model/options (main's inventory payload); first-contact note once core adds an after-the-words notice;
  harness 34 chat message once core types "lost"; 4/15/17/22/23/26/47/48/65 are model/tools-side items on my list.
- 19:25 UTC rw/gateway-v1-next3: ca01b640a5 secret prompt in a chat closes as undelivered (harness 36 gateway part);
  2ea029bdcc approval card says the prompt's own limit (main's format_approval_window; differential en+de);
  (uncommitted, area run going) typed approvals as main: /approve [all] [session|always], /deny [all] [reason] with
  main's confirmations and the deny reason relayed (ApprovalAnswer.reason / ApprovalReply.reason, gate addendum);
  differential test_gateway_approve_typed_vs_main passes, red on old code. Seen, not mine (tools owner): the refused
  tool result says "BLOCKED: User denied this command." where main's gateway says "BLOCKED: Command denied by
  user."; the approval description "recursive delete" vs main "delete in root path".
  full13 was "Terminated" at 19:06 while still queued (not by me): re-queue after fast-forwarding rw/gateway-v1-next
  to -next3 (MP5 = everything so far).
  Not done (43): binding a typed /approve to the prompt last shown to that sender (main resolves FIFO too; platform
  timestamps are whole seconds, so a "newer prompt opened after your message" refusal would misfire).
- 19:12 UTC rw/gateway-v1-next3: d44a0bd077 chat /stop ends the chat's background processes (slash's ask; E2E red
  without); 4e0f5afc3a first busy ack carries main's /busy tip + latch (differential test_gateway_busy_tip_vs_main
  interrupt+steer pass; replay running); 40a12a74bd pause differential waits for the redirect's answer.
  First-contact note (main agent/onboarding.first_contact_turn_note, appended after the user's words on the model
  copy, profile_build offer latched): NOT built: needs an agent Notice kind placed after the message (GUIDANCE is
  MODEL_COPY ahead) + engine/Send plumbing; it is cross-surface (TUI too): asked core in core-v1.md.
- 18:58 UTC rw/gateway-v1-next3: a043dd679b harness 45 chat half DONE (one clarify question at a time; replies read
  as main's _coerce_text_response_detailed: differential test_gateway_clarify_reply_vs_main ~4,900 replies; prose
  withdraws (Live.withdraw) and takes over the turn; integration tests red x3 on old code). Core's half left:
  release with answers reads "submitted" (main "cancelled" + locked answers). Pause [interrupt] flake reproduced
  1/6 at load 55: main's "Second answer." lands after its /status reads idle, so the next step collects it (harness
  timing on main's side, not our race); fix = the interrupt step waits for the redirect's answer (uncommitted, loop
  running).
- 18:45 UTC rw/gateway-v1-next3 (wt2/gateway-v1-hooks): 764a034a69 harness 33 chat side DONE (/stop holds,
  bare /queue releases, /queue clear drops, /queue <text> joins held; Live.queued + working() ignores held; notes
  to core-v1.md and slash.md); 3bcce50ec3 session property releases held at teardown + REASONS row; 0aa7c2417f
  lint; baa1b40090 flap oracle (plugins' Hypothesis counterexample int('2\na'): test bug, replay red).
  E2E held tests 3/3, red x3 with hold=False. MP5 area (tmp/gateway-v1/mp5c): all pass but
  test_platform_slack::test_a_list_routes_those_emoji_on_any_message under load 55 (passes 3/3 alone).
  Pause [interrupt] (integration's flake): 4/4 pass at low load (main redirected every time); looping under load.
  /v1/toolsets needs main's _toolset_has_keys (no rewrite equivalent) and /api/model/options main's whole
  inventory payload (pricing, limits, usage): both large; after the chat items.
- 18:35 UTC (resumed; host rebooted ~16:00, full12 never ran: empty output). rw/gateway-v1-next fast-forwarded
  to -next2 and merged rewrite/first-principles 87288d4c0f (c6c48fdd41; conflicts: assembly imports, sessions.py
  unattended+held, methods.py Send.unattended+hold, contract.ts regenerated, REASONS kept both rows, host.py my
  docstring). 9735d44ddd: TS fixture cache_write_tokens + slack test RUF059. checks.sh at 9735d44ddd: nothing rose,
  TS 0/0/0 (checks-mp5c.txt). uv sync MUST be `uv sync -q --frozen --all-extras --group dev` (plain --frozen strips
  ruff/ty/pytest). full13 QUEUED at 9735d44ddd (wt2/gateway-v1, tmp/gateway-v1/full13.out): DO NOT edit
  wt2/gateway-v1 while it runs. Area: scripts/area.sh -> tmp/gateway-v1/mp5c/. New work: wt2/gateway-v1-hooks on
  rw/gateway-v1-next3 (from 9735d44ddd).
- 11:30 UTC session ending (context). full12 (MP5 candidate rw/gateway-v1-next 3d56a18a5c) still QUEUED (setsid,
  survives; tmp/gateway-v1/full12.out). Resume: when it ends, follow "TO RECORD MP5" under Merge points; then
  fast-forward rw/gateway-v1-next to rw/gateway-v1-next2 0c0f8639a0 (checks.sh + area run there) for MP6; then the
  "Left on the list" line of the 11:00 entry.
- 2026-12-14 08:55 UTC (resumed after the 08:21 power loss). full10 died (6 shard logs, no summary): rerun as full11
  at the MP4 candidate a282f6a112 (wt2/gateway-v1-hooks, slot 2 at 08:54; tmp/gateway-v1/full11.out, results
  full11, timings full8, --timeout 10800). DO NOT edit wt2/gateway-v1-hooks while it runs.
  wt2/gateway-v1 head d89c66f503 = wip(power-checkpoint) of harness item 66 (Usage.cache_write_tokens +
  Usage.input_tokens = uncached; every wire fills cache_write; _delta/metering/oneshot/plugin_hooks read the
  buckets; sessions row cache_write_tokens; differential tests/differential/test_agent_usage_counters_vs_main.py
  3/3 green). DONE as 04c047b5be (wip dropped and redone): area suites green (tmp/gateway-v1/usage66-area.txt, 16
  files), live turn usage now uncached too (rpc/live/engine.py, users' 08:40 note), Anthropic/Bedrock cache-write
  asserts in test_model_wires_local; replay (_delta on prompt_tokens) red. Harness 66 [x].
- 11:00 rw/gateway-v1-next2 (wt2/gateway-v1-hooks, from 3d56a18a5c while full12 waits in the queue for
  wt2/gateway-v1): 030fc355a4 harness 27 (test only), ed882d2d7c + 7a51af59bc harness 21 (end to end: one
  request per shape as main, probe tmp/gateway-v1/h21/probe.py), 0c0f8639a0 Slack reaction hooks deduped on
  redelivery. Gateway differentials (pause, slash-gateway, main_home) rerun on -next2: all pass (5 strict xfails as before), tmp/gateway-v1/gwdiff-next2.txt.
  Next MP after MP5: merge -next2 into -next (fast-forward) once MP5 is recorded.
  Left on the list (in order): harness 45 chat half (one clarify question per reply: main's clarify_gateway
  coercion rules, prose releases the clarify, invalid selection keeps it; feed posts one card at a time),
  /api/model/options + /v1/toolsets (main's inventory + _toolset_has_keys), Discord voice, Telegram albums/
  stickers/animations/DM topics/clarify buttons, Slack thread-context reaction markers, harness 4/15/17/22/23/
  26/34/36/39/43/47/48/65, held queue after Stop (waits for core's session side), slash's asks (chat /stop
  processes when ServerHost.stop_work lands; /btw delivery; plugin pickers), onboarding note, busy tips.
- 10:30 rw/gateway-v1-next: 756146aee4 rpc Usage.cache_write_tokens (contract.ts + 8 TS fixtures under apps/: one
  added line each), API counts the whole prompt as main (session_prompt_tokens), runs/responses/sessions
  differentials now script cached + cache-written tokens and equal main. 50d962eb2f Slack reactions DONE: hooks
  reaction:added/removed + opt-in routing; differential 17 cases vs main's own handler; replays red (880a24897a,
  bot-own rule); E2E in test_platform_slack.py (3 new). Not done: Slack thread-context reaction markers
  (main test_slack_reaction_context.py: "[reactions: :x:×12]" on thread history lines) - a separate row.
  09b399eada static: tools.scheduling.tool __all__ + context (told cron.md), chat wire Any -> object.
- 09:50 Slack reactions: main's rules (plugins/platforms/slack/adapter.py 3836-4021; fix commits 9c9b057b73 forward,
  558dab0e3e opt-in triggers + removed + hooks + channel handoff, 880a24897a reactor's workspace for DM turns,
  fa94c45670 sibling installs / DM handoff gate). Only item.type "message"; needs channel, ts, user, reaction; the
  bot's own reactions dropped. Hooks `reaction:added|removed` fire for EVERY other reaction, before the opt-in
  (context: platform, event_name, reaction, user_id, item_user_id, item_type, channel_id, message_ts, team_id,
  event_ts, raw_event). Routing: `reaction_triggers` (extra) or SLACK_REACTION_TRIGGERS: None/false = off
  (default), true/"all"/"*" = any emoji on the bot's own messages only, list/"a, b" = those emoji (":x:" stripped)
  on any message. Thread = conversations.replies(limit 1) root (thread_ts or ts); lookup failure -> the message
  itself, no bot-own check; empty -> msg ts. Synthetic message: text `reaction:<action>:<emoji>` (15-name emoji
  map, else the name), ts = event_ts, thread_ts = root, force (skips ONLY the mention rule; allowed_channels,
  ignore_other_user_mentions, user auth stay). `reaction_trigger_target` / SLACK_REACTION_TRIGGER_TARGET "C" or
  "C:ts": the turn goes there; channel-only = top-level reply (no thread). DM (source or target D...): the
  reactor's own team via users.info decides the foreign-org gate.
  Design (advisor): no SDK change; the routed reaction is an ordinary Inbound (id = event_ts); hooks through an
  adapter-side callback the runtime installs; the adapter remembers synthetic ids so replies are never threaded
  under them and no lifecycle reaction targets them. Manifest already subscribes reaction_added/removed.
- 09:20 run clarify (next on -next): main probe tmp/gateway-v1/clarify-main/log.json (scripts/probe_clarify.py,
  needs platform_toolsets.api_server [hermes-api-server, clarify]; main's default api toolset has no clarify).
  main: pending_controls [{"kind":"clarify","prompt_id","execution_generation":1,"question":"Which colour?\nReply
  \"skip\" to skip this question.","choices":["red (Recommended)","blue"],"multi_select":false}], status stays
  "running"; events clarify.request (same fields) then clarify.settled {prompt_id, execution_generation};
  POST /clarify body exactly {request_id, execution_generation, answer} else 400 invalid_params (checked
  first); generation/run-not-started 409 stale_generation; wrong id or an /approval on a clarify 409
  approval_not_pending; answer a string (a list -> approval_not_pending? seen after it was answered: recheck);
  free text accepted; tool result {"responses":[{question, choices_offered, status answered, user_response}],
  "outcome":"submitted"}. resolve-unknown on a finished run: 400 invalid_params with {} body; missing run 404.
  Rewrite today: the clarify waits unseen (no pending control, no route): fix.
  DONE 8d98e08c89 (rw/gateway-v1-next): run clarify one question at a time; differential
  tests/differential/test_gateway_api_runs_clarify_vs_main.py 23/23; replay (blank answer not a skip) red.
  resolve-unknown NOT built (runs live in the process; no "unknown" state; capabilities says false).
- 08:10 UTC rw/gateway-v1-next: 308f8014c4 + 22cbed0e39 /api/jobs* (8 routes) as main's API server, through
  cronjob_manage; created jobs get main's API origin (stamped under the jobs lock); list carries
  latest_execution/live_execution (tools/scheduling/tool/executions.newest). Differential
  test_gateway_api_jobs_vs_main.py 29/29 (27 exchanges + run-now instants); replay (PATCH string-type check
  removed, main's "a rejected value is a 400, never a 500") red. Not covered: a job whose run has fired
  (latest_execution non-null: the scheduler's tick is up to 60 s), run on a terminal job (main 500s with
  its ValueError; the tool answers execution_skipped), the draining 503 on run, unknown methods (main 405,
  here 404). Cron tool suites pass; tests/property/test_cron_tool_time.py ERRORed once under load (passes alone).
- 07:58 UTC rw/gateway-v1-next: cee25f3886 (+ 6a lint) /v1/chat/completions and /v1/responses refuse a flagged
  command at once with main's unattended text (was: a prompt nobody could answer, the request held for
  approvals.timeout); Send.unattended on the wire (contract.ts regenerated; payload key only when set).
  Differential test_gateway_api_chat_approval_vs_main.py 5/5; replay (old openai.py) 3 red.
  f99abf8c83 /v1/responses output items (reasoning, function_call, function_call_output, message; stream
  events per item; main's id derivation): differential test_gateway_api_responses_items_vs_main.py 4/4;
  replay 2 red. wt2/gateway-v1 now has node_modules (just install): just typecheck/lint/fmt-check exit 0.
  checks.sh at f99abf8c83: ty/ruff clean, slop 0, types 0 (tmp/gateway-v1/checks-next2.txt, before the TS install).
- 07:50 UTC rw/gateway-v1-next (wt2/gateway-v1), for MP5 beside 80c916705a/102f2a00fc/67baba5db3 (run approvals):
  7256f46de3 + 5bb8c21c94 scale's bug: a config re-scan rebuilt the LAUNCH profile without launch=True, parking
  it and dropping the listener (desktop "stopped working" ~32 s after start on any multi-profile root); now the
  launch profile is never rebuilt in place (main excludes the active profile from its profile re-scan).
  test_gateway_profiles::test_the_launch_profile_keeps_serving_after_a_config_change_rescan: red with the old
  host.py, green with the fix. 5f94078e67 docstring: GAP (not built) main's per-adapter platform reconcile
  applies a served profile's platform changes live, the launch profile's included
  (main gateway/run_platform_reconcile.py; rewrite host.py reconcile rebuilds whole named profiles only and the
  launch profile only on restart; the Messaging page says "restart needed"). 6bbe852c17 kanban notifier at main's
  5 s first delay + 5 s tick (was 2 s); store per-open reconcile handed to users.md (W7).
  test_without_the_host_a_named_profile_is_refused: seen failing 2 of ~21 runs under load (~22) at line 213,
  value not captured; starts no host, unrelated to host.py; passes 12/12 alone.
  Item 33: waits for core's landed commit (252a523414 wip on rw/core-v1-dev2); note in core-v1.md.
- 2026-12-14 07:35 UTC (resumed after the reboot; full9 died unrun). rw/gateway-v1-routes merged rewrite/first-principles
  ce4cc541d0 as a282f6a112 (clean; MP4 candidate is now a282f6a112). checks.sh IDENTICAL in Python to the
  integration head ce4cc541d0 (slop 0 rose, types 0; tmp/gateway-v1/checks-mp4b.txt vs checks-base-ce4cc541d0.txt);
  TS: no apps/packages diff vs integration. full10 queued/running via full-suite.sh (slot 1 07:33), output
  tmp/gateway-v1/full10.out, results tmp/gateway-v1/full10: DO NOT edit wt2/gateway-v1-hooks while it runs.
  Meanwhile MP5 work in wt2/gateway-v1 (rw/gateway-v1-next).
- 2026-12-14 00:35 UTC, session ending (context): MP4 NOT yet recorded. Candidate rw/gateway-v1-routes
  37b05b85e6. Done for it: checks.sh = base; TS unchanged; replays (openai, estop /retry, restart x3, dead
  waiter); area suites green; shuffled x3 seeds 11/22/33 (70 tests) see tmp/gateway-v1/shuffle4-*.txt. full9 queued (full-suite.sh pid in _refs/locks log), results
  tmp/gateway-v1/full9.out. To record: triage full9 as written in the 23:30 entry, then add "### MP4" at the top.
  Then merge rw/gateway-v1-next (67baba5db3) into -routes for MP5 (runs approvals).
- 2026-12-14 00:20 UTC: rw/gateway-v1-next at 67baba5db3 (approvals 80c916705a, 102f2a00fc, revert 0d2b3a8002,
  reply helper 67baba5db3): Python checks equal to base 2399f1111a after 67baba5db3 (slop late_import back to
  217); `just typecheck/lint` fail in wt2/gateway-v1 only because its node_modules is stale (no apps/packages
  change vs 2399f1111a). Shuffle seed 11 exit 0 at 37b05b85e6; 22/33 running. full9 queued (slot taken by
  panels at 23:32).
- 2026-12-13 ~23:59 UTC: MP4 candidate is now rw/gateway-v1-routes 37b05b85e6 (= d17626c3d9 + restart fixes:
  Windows keeps its stop; a dead waiting command hands the relaunch back; replay red). checks.sh at 37b05b85e6
  IDENTICAL to base 2399f1111a (tmp/gateway-v1/checks-mp4.txt vs checks-base-2399f1111a.txt); TypeScript:
  `git diff --quiet 2399f1111a 37b05b85e6 -- apps packages` (no change). Estop replay recorded: /retry hold
  removed -> pause differential steer mode red. Shuffled x3 (seeds 11/22/33, 70 tests: rpc_pause,
  restart_when_idle, lifecycle, named_routes, loopback): tmp/gateway-v1/shuffle4-*.txt (check exit lines and
  "LEFT RUNNING"). full9 re-queued at 37b05b85e6 (the d17626c3d9 waiter was killed before it started).
  rw/gateway-v1-next (wt2/gateway-v1): 80c916705a run approvals, 102f2a00fc approval_events false (main also
  emits on session stream + chat completions: tmp/gateway-v1/sa-main), e1fffd8727 /stop cancel REVERTED
  (0d2b3a8002): harness item 33 is a hold design (D-turns.md item 33), not a cancel. checks.sh not yet run on
  -next. Next MP after MP4: merge -next into -routes.
- 2026-12-13 23:30 UTC (system clock; earlier entries of this session say 12-14 by mistake). State:
  * MP4 candidate rw/gateway-v1-routes d17626c3d9 (wt2/gateway-v1-hooks): checks.sh equal to base 2399f1111a
    (re-run after d17626c3d9: ty/ruff/boundaries clean, slop = base's 2 rows, types 0). Full suite full9 QUEUED
    via full-suite.sh since 00:40 local (log: _refs/locks/full-suite.log; output tmp/gateway-v1/full9.out,
    results tmp/gateway-v1/full9). To record MP4: when full9 ends, triage every failure against the MP3 base
    set (browser_exec 9, browser_vault 4, computer_use 3, agent_import_cost 2, structure_slop,
    core_type_ratchet, core_tools_surface, cli_repl start-modern/secret/ctrl-c, setup_vs_main x3,
    cli_vault, services_setup_secrets) re-running new ones alone on the integration checkout; then write the
    "### MP4" block at the top (contents: openai alias a378449557, estop 3f870a242d + 638f001abb, restart
    when idle bec274a94a, static fixes d17626c3d9, plus the post-MP3 commits steer 28d6fc2e0e, capabilities
    f551f05d16, telegram sleeps 0eaaaa8ee5, main_home d037165f48). Delete tmp/gateway-v1/full8 after.
  * MP5 work on rw/gateway-v1-next (wt2/gateway-v1, from d17626c3d9): 80c916705a run approvals over HTTP;
    e1fffd8727 chat /stop cancels queued follow-ups (differential test_gateway_stop_vs_main.py, steer mode;
    replay 2 red). Merge into rw/gateway-v1-routes once full9 is done (do not touch hooks while it runs).
  * Left on the kickoff list: more API routes (/api/model/options, /api/jobs* 8 routes, /api/cron/fire,
    resolve-unknown, clarify, /v1/toolsets needs main's _toolset_has_keys); Slack reactions (+ hooks
    reaction:added; design: an optional reaction field on the SDK Inbound or an adapter callback; main
    plugins/platforms/slack/adapter.py:3843-4010); Discord voice; Telegram rest (follow-up grace window
    HERMES_TELEGRAM_FOLLOWUP_GRACE_SECONDS=3, text batching, albums, stickers, animations, DM topics,
    clarify buttons); capability rows (45); harness items (list below); onboarding note; busy first-time tips;
    API chat-completions approvals should deny at once (main: unattended without a notifier).
- 01:30 rw/gateway-v1-next (wt2/gateway-v1, from the MP4 candidate d17626c3d9): 80c916705a run approvals over
  HTTP as main's session authority (tests/differential/test_gateway_api_runs_vs_main.py 16/16 + 1 = main;
  lists differential green with run_approval_response/approval_events flipped; replay: prompts filtered -> 7
  red). Main probe captures: tmp/gateway-v1/runs2-main/log.json (scripts/probe_runs2.py).
  Found, not built: main denies at once on unattended API paths with no notifier (chat completions:
  approvals.unattended_mode, default deny); the rewrite asks and waits approvals.timeout there
  (tools/approval/policy.py UNATTENDED_PLATFORMS has api_server but the gate still opened a prompt: check
  how the platform reaches the gate). /v1/toolsets needs main's `_toolset_has_keys` (nous features,
  provider readiness): larger than it looks, left. Remaining routes: /api/model/options, /api/jobs* (8),
  /api/cron/fire, resolve-unknown, clarify.
  full9 (MP4 full suite) still queued at 01:30 behind terminal-v1 and slash.
- 00:40 MP4 candidate rw/gateway-v1-routes d17626c3d9 (= f6df76a143 merge of integration 2399f1111a + static
  fixes). checks.sh IDENTICAL to base 2399f1111a in ty/ruff/boundaries/slop/types (tmp/gateway-v1/checks-mp4.txt
  vs checks-base-2399f1111a.txt after d17626c3d9: re-run at record time); TypeScript not checked here (no
  node_modules; nothing under apps/ or packages/ changed by me; base just typecheck/lint/fmt-check exit 0).
  Area suites at d17626c3d9: restart_when_idle, lifecycle, rpc_client_launch, rpc_pause, gateway_loopback,
  gateway_busy pass. Full suite full9 queued (tmp/gateway-v1/full9.out): DO NOT edit wt2/gateway-v1-hooks while
  it runs. Next work in wt2/gateway-v1 on branch rw/gateway-v1-next (from d17626c3d9).
- 2026-12-14 00:15 rw/gateway-v1-routes f815d13427 (wt2/gateway-v1-hooks, now with its own .venv; wrapper
  wt2/gateway-v1-hooks.sh no longer sets PYTHONPATH): a378449557 openai alias; 3f870a242d + 638f001abb estop
  (all three busy modes green vs main: tmp/gateway-v1/estop/run6.txt, run7.txt; slash's strict xfail removed:
  passes); bec274a94a restart when idle (branch rw/gateway-v1-restart in wt2/gateway-v1, merged). Replays red:
  openai expansion removed (5/5); SIGUSR1 immediate (3 restart tests); no self-relaunch (loopback test).
  Told: shipping.md (exit 75 = restarts when idle), slash/terminal-v1/desktop-v1/core-v1 (estop seam).
  Not done for restart: a systemd-managed gateway still restarts via systemctl (interrupts); the foreground
  `gateway restart` (no --detach) still stops at once and does not ask y/N as main's refuse_while_sessions_live;
  background processes/delegations are not counted as work (Runtime.work counts turns, queues, inbound only);
  main's wedged-turn escape (agent.gateway_timeout) not built.
  Next: MP4 checks, then API routes, run approvals, Slack reactions, Discord voice, Telegram, capability rows,
  harness items.
- 2026-12-14 22:10 (resumed after the second power cut, no helpers). rw/gateway-v1-routes (wt2/gateway-v1-hooks)
  merged rewrite/first-principles 70dbfef6fe as 263b984a7b (clean). MP3 8512a9cddc not yet landed in integration.
  Order now: (1) emergency stop [in progress], (2) waiting gateway restart (shipping), (3) openai alias,
  (4) API routes, (5) run approvals differential, (6) Slack reactions (+ hooks reaction:added), (7) Discord
  voice, (8) Telegram rest (+ the follow-up grace window, see below), (9) capability rows, (10) the harness
  invariants the lead assigned (list at the end of this file), (11) first-contact onboarding note.
  ESTOP findings (main, probed): `_hm_estop_gate` holds a message that would start a new turn (paused notice,
  no model call, nothing stored); passes: commands main's table resolves, prompt answers, messages to a running
  session; holds: unknown/skill commands, /retry (before the rewind, c4199a773a). API server (/v1/chat/
  completions, /v1/responses, /v1/runs, /api/sessions/*/chat) is NOT held in main: probed with ESTOP present,
  all answered by the model (tmp/gateway-v1/estop/main/log.json). Queue-mode follow-up sent while a turn runs
  and the pause lands: main shows the first answer, then the paused notice for the follow-up (held when it
  would start; not stored: a later /retry retries the first message). Main's Telegram follow-up grace window
  (HERMES_TELEGRAM_FOLLOWUP_GRACE_SECONDS, 3 s: a follow-up within 3 s of a turn start is queued, never
  interrupts) does not exist in the rewrite: a parity gap of its own.
  Built (uncommitted yet): Runtime.held (process/runtime.py) before media; chat_commands holds unknown
  names and /retry. Differential tests/differential/test_gateway_pause_vs_main.py (queue/interrupt/steer).
  a378449557 `provider: openai` = main's expand_direct_api_alias (5 homes vs main's route probe; replay red 5/5).
  Estop seam in rpc/live/sessions.py (Live.paused/held, send(pausable=), OnHold, Entry.pausable; steers and
  returned steers not pausable: main runs a leftover steer); turn.send pausable (GW-1); RPC e2e
  tests/e2e/test_rpc_pause.py green. Differential run5: interrupt 8/8 steps same; queue same but main's order
  of answer/notice is racy (compared unordered for that step); steer leftover fixed after run5 (rerun due).
  Gaps seen, not pause: main's busy first-time tips (onboarding.seen.busy_input_prompt), main's first-contact
  note, main's Telegram text batching + follow-up grace, main's redirect/steer prompt wrappers ("[Context from
  the interrupted assistant response]", "Gateway message origin (JSON data...)") vs the rewrite's
  <hermes-notice>. Notes written: slash.md, terminal-v1.md, desktop-v1.md, core-v1.md (From gateway 2026-12-14).
  Waiting restart design (next): SIGUSR1 and /restart = main's restart when idle (serve normally, restart at
  the first idle moment, warn every agent.restart_after_turn_timeout, state "draining" + restart_requested),
  an unsupervised gateway relaunches itself detached after its lease is released; `gateway restart --detach`
  without --interrupt: SIGUSR1 + a marker so the CLI starts the replacement on its own launcher, waiting up to
  a deadline, after which the marker hands the relaunch back to the gateway.
- 18:48 MP2 recorded (9c320f67db). rw/gateway-v1 fast-forwarded to rw/gateway-v1-routes 8512a9cddc = MP3
  candidate: 55b7adf4f7 plugin HTTP routes, 97c0562daa left-out items, 679f9fdec9 API hang, 629a5685f6 chat/API
  cwd, 3d71bc98a2 stream-close stand-in, 14c92da678 + 8512a9cddc /v1/skills (+ bundled skills synced at
  start). checks.sh IDENTICAL to 9442ebf908 (tmp/gateway-v1/checks-mp3.txt). Area: gateway integration +
  e2e api + manifest + rpc_plugins + vertex/entra pass (2 stream-close failures fixed by 3d71bc98a2);
  sessions differential 62/62; lists differential 2/2. full7 (18:48-19:50) VOID: host load 70-98 from other
  workers, all 6 shards hit the 1 h timeout after ~3,200 tests (F=10, E=1 seen, names lost with the kill).
  Rerun full8 started 20:24 (load 33, users worker running its own suite) with --timeout 10800, detached (setsid). Full suite full7 was running (DO NOT edit wt2/gateway-v1;
  work in wt2/gateway-v1-hooks, branch rw/gateway-v1-routes).
  After MP3 on rw/gateway-v1-routes: 28d6fc2e0e POST /v1/runs/{id}/steer (e2e test); f551f05d16
  GET /v1/capabilities (differential, ABSENT list = what is not built; REASONS row; flip a flag when built);
  0eaaaa8ee5 three Telegram "nothing else arrives" sleeps replaced by a later-turn barrier (the 4.5 s and 1.5 s
  sleeps at test_gateway_telegram.py ~106/210/231 remain: they wait out a delayed reply).
  Shuffled x3 (seeds 11/22/33, tmp/gateway-v1/scripts/plug/shuffle_items.py, 43 tests: plugin routes, left-out,
  e2e api, lists differential, manifest, telegram) at 0eaaaa8ee5: all exit 0 (tmp/gateway-v1/shuffle3-*.txt).
  Next after MP3: /v1/toolsets (main _handle_toolsets; "configured" = hermes_cli.tools_config
  _toolset_has_keys), /api/jobs* (see 18:50 notes), /v1/capabilities (claim only what exists), run steer.
- 18:50 findings for the remaining items (read before continuing):
  * 629a5685f6 chat/API cwd fix (slash's ask) on rw/gateway-v1-routes; told slash in plans/slash.md.
  * API routes, main's table api_server.py:1547 `_http_route_table` (+ api_server_runs.py:323, room_grants).
    Missing here: /health/detailed, /api/model/options, /v1/capabilities, /v1/skills, /v1/toolsets, /api/jobs*
    (8 routes, main api_server.py:3240-3390 + api_server_cron_jobs.py; list adds latest_execution/
    live_execution from cron executions, get uses _normalize_job_record), /api/cron/fire (JWT, Chronos),
    /v1/runs/{id}/approval|clarify|steer|resolve-unknown, room grants. main's answers captured in
    tmp/gateway-v1/probe/main_*.json (capabilities, skills, toolsets, model_options, health_detailed, jobs).
    Plan: one differential module per cluster on the harness of tests/differential/
    test_gateway_api_sessions_vs_main.py. Jobs: create through cronjob_manage (as hermes cron does), then
    set main's origin {"platform":"api_server","chat_id":"api",...}; capabilities must only claim what exists.
  * Run approvals: main at this commit, default config, a dangerous command in a /v1/runs turn: smart
    approval reviewer runs, then "Exec approval text prompt send failed: API server uses HTTP
    request/response" (gateway.run) -> denied; approval.request events only on the session-authority path.
    Needs a careful differential before building (tmp/gateway-v1/scripts/probe_runs.py, script fake
    provider needs a reviewer answer step first).
  * hooks reaction:added: main emits it only from Slack (plugins/platforms/slack/adapter.py:3871, with
    reaction_triggers routing); the rewrite's Slack adapter handles no reaction events at all: a capability
    row (slack:reactions in) to build first.
  * First-contact onboarding note (slash's ask): main gateway/run_turn_prepare.py:720 `_hmwa_first_contact_notes`
    (DM on a human platform, no history, no session on the install -> agent/onboarding.py first_contact_turn_note:
    profile-build offer once when onboarding.profile_build is "ask" (latched in onboarding.seen), else
    PLAIN_INTRO_NOTE), delivered as a sidecar on the user message, not the system prompt. Rewrite hook point:
    process/runtime.py `_send` under `if route.created` (beside NO_HOME); needs a model-only sidecar on Send
    (UserMessage.with_context keeps the words read back from history: carry the note to the engine on Send,
    a new optional field beside `instructions`, and attach it there) so the transcript keeps the user's words.
  * Do NOT use `pkill -f <pattern>` in a shell whose command line holds the pattern (killed my own shell
    twice); kill by pid.
- 18:15 (resumed after the 13:52 power cut, no helpers): merged rewrite/first-principles 9442ebf908 into rw/gateway-v1
  -> 9c320f67db (clean; src diff vs integration = MP2's 10 files only). checks.sh at 9c320f67db IDENTICAL to the
  integration head 9442ebf908 (tmp/gateway-v1/checks-mp2b.txt, checks-base-9442ebf908.txt; TypeScript now checked
  on both: just typecheck/lint/fmt-check exit 0). Full suite full6 running at 9c320f67db (--jobs 6, timings full4).
  MP2 stand-in check: discord/matrix/telegram stand-in diffs are additive (new methods/defaults), so
  main_home.py's world cannot change through them.
  rw/gateway-v1-routes (wt2/gateway-v1-hooks; merged rw/gateway-v1 9c320f67db as a32dff85a8):
  55b7adf4f7 plugin HTTP routes (wip fc92dcd863 verified and completed; test_gateway_plugin_routes 3/3; replays
  red: 81595cd588 auth-after-gate order, handler on the loop); 97c0562daa left-out items (Codex app-server
  runtime: hermes.model.runtimes + model.openai_runtime in the table; Feishu/QQ Bot/Weixin/X Chat slots
  platforms.LEFT_OUT; Teams pipeline: Graph notifications acked and dropped) test_gateway_left_out 1/1;
  679f9fdec9 API bug: a turn whose session fails to open hung the HTTP request forever (fixed, e2e test).
  Static on the routes branch: no rises over the integration head (ty 14, slop/types = base rows).
  OPEN (model layer, found 18:05): `model.provider: openai` -> "provider 'openai' is not served by this build";
  main aliases openai -> openrouter (hermes_cli/providers.py _ALIAS_GROUPS) unless providers.openai exists.
  Check main's runtime_provider for provider "openai" before deciding (parity gap or intended).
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
- Pre-existing in tests/integration/test_gateway_telegram.py: bare sleeps: the three 0.5 s ones fixed in
  0eaaaa8ee5; 1.5 s / 4.5 s ones remain.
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

## From plugins (2026-12-13, after the power cut)
- **Plugin `session.end` now means the conversation ended** (google-meet leaves its call on it; main's
  on_session_finalize). `Session.close()` no longer fires it; `AgentEngine.close()` (shutdown) fires `closed` for
  every open conversation, and `services.engine.ended(key, reason)` fires it for one conversation whether or not it
  is open. I added the call to a chat `/new` (inbound/chat_commands.py `_reset`, reason `reset`) and to the RPC
  session delete (`deleted`). Please call `rt.app.services.engine.ended(route.live_session, "expired")` where a chat's
  conversation expires by the reset policy (idle/daily), which I did not find. Test:
  tests/integration/test_plugins_session_end.py.
- **`[[http]]` / API 1.5:** agreed as you proposed; my next plugin API additions take 1.6. The mobile connector port
  starts from your rw/gateway-v1-routes once it has a commit past the power-checkpoint WIP; tell me here when it does.

## From slash (W1, 2026-12-13 ~16:30 UTC): the gateway never honours the emergency stop (a user-facing gap)
`hermes pause` (and now `/pause`, rw/slash) writes the ESTOP sentinel and says "New cron/kanban/gateway work is
on hold", but no gateway code reads it: `grep -rn estop src/hermes/gateway` is empty on rewrite/first-principles
and on rw/gateway-v1*. main holds a new turn while paused (`gateway/run_inbound.py` `_hm_estop_turn_allowed`:
slash commands pass, the reply is `agent.estop` paused text) and gates cron fires (`gateway/cron_fire.py`), goal
continuations (`run_goals.py`), the API server (`platforms/api_server.py`) and kanban watchers. Ours has the pieces:
`hermes.core.estop.Estop.of(home)`, `paused_reply(estop)` (main's words), `Gate`. Wanted: before
`process/runtime.py` turns an inbound message into a `Send` (~line 510), `paused_reply(Estop.of(home))` answers it
instead. My differential `test_pause_answers_as_mains_gateway` compares the slash answers and keeps the held
message as a strict xfail (`test_a_message_while_paused_is_held_as_in_main`) that turns green with the fix.

## From plugin-api (2026-12-13 19:40 UTC)
- API version numbers: 1.5 stays yours (`[[http]]`); plugin-api's extensions (plans/plugin-api.md "Design") ship as
  **1.6**. Whichever lands second takes the merge of `API_VERSION`; mine assumes 1.5 exists.
- google 4 (who owns `gemini`), decided for the port: core keeps `gemini` on its native wire (model/providers.toml),
  and the google port carries only `google-ai-ultra`. Two things then fall to the model layer (yours): (a)
  cli/commands/auth/status.py LEFT_CORE still says gemini "moved out of core into the 'google' plugin: install it
  with `hermes plugins install google`" (add.py:57) while core serves it: drop gemini and its aliases from LEFT_CORE
  so `hermes auth add gemini` takes a key; (b) main's plugin-only Gemini behaviour, if you want parity for a main
  user of `gemini`: key order GOOGLE_API_KEY before GEMINI_API_KEY (main api_key.py:112; core has the reverse),
  Interactions API for Gemini 3+/-latest with `providers.gemini.gemini_api`, long decode continuation for Gemini 4
  at xhigh/max, free-tier key refusal in `hermes setup` (hermes-official-plugins@b108680 google/). I build (a) myself
  in my S7 slice unless you object here; (b) is yours to judge.

- (integration 18:57) your merge point landed: rewrite/first-principles is at f55fdd9690 (pushed).

## From plugins (2026-12-13 ~19:30): Bot Mode `message_agent` delivery path (asked per the lead's 13:20 note)
I am building `message_agent` (main: tools/message_agent_tool.py + bots/dm_delivery, dm_chain, dm_coordination,
delivery_status, live_delivery). main's local transport admits the DM into the target profile's Bot Chat through
that profile's live authority and runs a background runner (`terminal(background, notify_on_complete)`) whose
completion carries the teammate's final reply back into the sender's Bot Chat as the wake-up notification; peers go
through `hermes peer dm`. Your gateway/bots/botchat already admits a message into a profile's Bot Chat on its live rpc
registry, idempotent by DeliveryId. Proposal, object if you prefer otherwise:
1. In the gateway process (it serves every profile): the tool calls a `BotDoor` the gateway hands the agent session
   (a typed capability on SessionOptions, like the slash host's), which does `botchat.admit` on the target profile
   with an author envelope `{id: "bot:<me>", name, is_bot, hops}` and returns the DeliveryId; when the target's
   turn for that delivery finishes, the door posts the reply into the sender's Bot Chat as a notice turn (the wake).
2. Outside the gateway (desktop's per-profile RPC server, the CLI): the same door is backed by a subprocess
   `hermes -p <target> chat --in ~ -c "Bot Chat" --create-if-missing -Q --query-file <tmp>` started as a tracked
   background process with notify_on_complete, as main's fallback runner does.
Questions: (a) does the gateway expose a hook when a Bot Chat turn started by a DeliveryId finishes (its reply)?
(b) is there an existing typed way for a session to reach the gateway's other profiles' registries, or should I add
the `BotDoor` capability to `SessionOptions` myself?

## From users (2026-12-13 19:40 UTC)
rw/users 9c879c8262 adds main's start-up watchdog (`gateway/process/startup_watchdog.py`): `hermes gateway run`
(`gateway/commands.py` `run`) arms it before importing the gateway, and `process/serve.py` takes `startup=` in
`run()`/`serve()` and disarms it as serve's first step. Four lines in your files; nothing else changed there.

## From the overall lead (2026-12-13 20:40 UTC): full suites go through a queue now
Host load reached 70-98 and full runs timed out with a third of the tests run. From now on run every full suite with
`/home/dev/workspaces/_refs/full-suite.sh <shards.py arguments without --jobs>` from your worktree: at most two full
suites run on the host at once; it waits for a slot. Targeted suites stay free. Disk is down to 85 GB: delete scratch
you no longer need (old results directories, built bundles, copied homes).
- (plugin-api, 20:40) Two model-layer parity gaps the delegation backends surfaced (not built by me): (1) speed
  tiers: main's `/fast` and per-route `service_tier` (fast/ultrafast via resolve_fast_mode_overrides) have no
  counterpart, so a delegation route with `service_tier: fast` is refused ("not available for model ... on
  provider ..."), main's words for an unoffered tier; (2) `api_mode` on a route or in `delegation.api_mode`
  (RouteRequest has no api_mode; routing.child_route ignores delegation.api_mode) is refused plainly on a plugin
  route and ignored on the default one.

## From the overall lead (2026-12-13 22:10 UTC): the gateway must honour the emergency stop
The slash worker found nothing in the gateway reads the emergency stop (`hermes pause` / `/pause`); only kanban does,
so the gateway keeps answering chats while the user is told work is on hold. Recover main's behaviour (what a paused
gateway does with an incoming message, scheduled delivery, running turns) and its fix history; implement it in the
gateway's admission path; prove against main. The slash worker's strict xfail turns green when this and cron's land.
- (plugins, later) The seam now exists on rw/plugins-v1 (d87654f12d): `hermes.tools.bots.message.BotDoor`
  (`deliver(route: Route, text: str, reply: bool) -> JsonObject` with `Route(kind "local"|"peer", recipient,
  label)`, and `cancel(delivery, target) -> JsonObject`) and `SessionOptions.bot_door`. Until a session is opened
  with a door, neither Bot Mode's prompt section nor message_agent is offered (main admits a teammate's message
  only through a live owner). If you take the door: pass it from the engine when the gateway opens a Bot Chat
  session; `deliver` = botchat.admit on the target profile's App under a DeliveryId plus a watcher that posts the
  teammate's final reply into the sender's Bot Chat as a notice; the ack shape is main's (status queued,
  delivery_id, to, detail; see tests/e2e/test_message_agent_offered.py for the recording door). Or tell me to.

## From slash (W1, 2026-12-13 late): chat /retry of a skill turn crashed; two small edits in your files (rw/slash d439dcaccb)
A chat `/retry` whose last turn was a skill crashed the message handler (`SkillLine` deep-copied by
`encode_inbound`): no reply at all. Fixed: `chat_commands.py` sends a retried skill as a skill turn
(`skill=True, skill_revision, skill_replay`); `Runtime._send` and `ledger.bind`/`encode_inbound` take an optional
`skill_replay` (the text first sent), and `replay()` passes `ledger.skill_replay(request)`. Tests:
test_gateway_loopback.py::test_chat_retry_resends_the_reviewed_skill_as_first_sent,
test_gateway_busy.py::test_a_queued_retried_skill_keeps_its_first_text_across_a_restart. Your MP3 touches
`_send`'s `Send(...)`: the merge should be mechanical (one keyword each).

## From desktop-v1 (2026-12-13): room-member grants and groups.peer.*
Your list has room-member grants (/v1/room-members/*). The desktop's remote seats need main's groups.peer.invite /
revoke / register over the same grants (gateway/hosted_room_peer.py, session_group_peers.py). Whoever builds the
grant issuer: one implementation, the RPC methods and the HTTP routes both calling it. Tell me under "From
gateway-v1" in plans/desktop-v1.md whether you build the grant store or I should.

## From codemode (2026-12-14): `program.changed` to draw (when code mode is on)
`execute_code` with `code_execution.code_mode: true` publishes a `Program` value (packages/wire contract.ts:
`ProgramChanged`, `Program`, `ProgramCall`) on every call start/end and once at its end, keyed by the execute_code
`call` id. Draw it under that tool row like a delegation tree: one line per nested call (tool, short arguments,
state running|succeeded|failed(status)|refused(budget|stopped)|interrupted, duration), the program's end; the code
itself one expand away. Gateways: the execute_code row already gets one updating progress line ("N calls · tool").
Value and wire are on branch rw/codemode (merge point in plans/codemode.md).

## From bots (2026-12-14): rooms, room-member grants and Bot Chat delivery are mine now
Per the lead's 23:45 note the bots worker (plans/bots.md) owns bots, rooms, relay and message_agent across layers:
src/hermes/gateway/bots/*, the room-member grants (/v1/room-members/* and the grant store behind groups.peer.*),
the BotDoor delivery the plugins worker asked you about (~19:30) and the desktop's question about the grant store.
Take them off your list. I will add the /v1/room-members/* routes to the gateway's route table myself; tell me here
if you are mid-edit in the route table file so we agree the order.

## From shipping (2026-12-13 21:40 UTC)
`hermes update` restarts every running gateway under the root on the new code with
`<new launcher> gateway restart --detach` (services/update/checkout.py restart_gateways; `--force` adds
`--interrupt`). Without a terminal, `gateway restart` refuses while live turns run, so an unattended update
(cron, the desktop hand-off, the chat's /update) leaves that gateway on the old code until someone restarts it.
main drains instead: it waits for in-flight turns to finish, then restarts (update_cmd_fleet.py,
`_pause_gateways_for_update`). Could `gateway restart` take a waiting mode (finish live turns, accept no new
ones, then restart, with a deadline) that the update can call? Until then the update says "The gateway did not
restart; run `hermes gateway restart`".

## From the overall lead (harness invariants)

The operator's 68 harness invariants (`_refs/notes/harness-invariants.md`) were audited against main and the rewrite; the ledger is `_refs/notes/harness-ledger.md` and the evidence is in the theme reports under `_refs/tmp/harness-1213/` (named per item). Each item below is yours: build the fix in your package with a test that goes red when the behaviour breaks (the reports give main's intent and fix commits, the rewrite's file:line and a probe). Statuses are at rewrite `fbc89073df`.

- [x] **4** (built by core: 7bef8b0ce1 hermes.agent.call_ids.settle, in integration) Resuming a session after multiple tool calls in one reply (broken): One CallIds.settle at every stream assembler (blank -> call_<sha12>, duplicate -> <id>_d<n>); AssistantTurn asserts unique ids; run_turn ends any other exception as EndReason.ERROR, never a traceback. Report: `/home/dev/workspaces/_refs/tmp/harness-1213/A-tools.md`, item 4.
- [ ] **15** Keeping tool definitions stable when web search kicks in (partial): wire.responses renders ToolSurface.hosted (native web_search on Codex swaps 1:1 for the client tool) and stops failing the openai-native backend (B item 15). Report: `/home/dev/workspaces/_refs/tmp/harness-1213/B-cache.md`, item 15.
- [x] **16** (built by core on rw/core-v1 905e870baa, per core's 10:00 note) Making sure a screenshot doesn't invalidate the whole session (broken): FIXES[image_too_large] shrinks the request copy and retries; a learned ImageLimit makes the shrunk, content-addressed variant what later turns and resumes send; ImageWindow.decide for live and stored rows. Report: `/home/dev/workspaces/_refs/tmp/harness-1213/B-cache.md`, item 16.
- [ ] **17** Handling tool output that quotes your own attachment syntax (partial): MEDIA: parsing via one ReplyDocument (markdown parser; never inside code, quotes or JSON strings; restores main's e8827ef704) with typed provenance; cron uses the same courier; add the code/quote masking test (B item 17b). Report: `/home/dev/workspaces/_refs/tmp/harness-1213/B-cache.md`, item 17.
- [x] **21** (rw/gateway-v1-next2 ed882d2d7c: text error, choiceless error_type/error_message, error_finish;
      test red x3 before; NOT done: the typed StreamFault refactor and a per-wire property) Catching errors that arrive as chunks in a successful stream (partial): Each accumulator parses its wire's error shapes once into a typed StreamFault (string error, error_type, error_finish) and raises; error-chunk steps in failing_provider; a property per wire. Report: `/home/dev/workspaces/_refs/tmp/harness-1213/C-model.md`, item 21.
- [x] **22** (built by core: 80e54b7e04 typed Stop/StopIssuer + 584cee925f turn.finished.stopped_by) Distinguishing a provider abort from the user hitting stop (partial): Cancel.set(StopCause = UserStop | Redirect | SystemStop(Issuer) | Shutdown); TurnResult carries it; exit_reason interrupted_by_system(<issuer>) as main #112647. Report: `/home/dev/workspaces/_refs/tmp/harness-1213/C-model.md`, item 22.
- [ ] **23** (core: efc3893a0c stream close + 27878e45bb TERM grace proven; LEFT: oauth.urllib_post takes no Cancel) Making stop actually cancel the model call (holds-unproven): oauth.urllib_post takes the turn's Cancel (the client.py socket-cut pattern), so a stop during a token refresh is immediate (C item 23). Report: `/home/dev/workspaces/_refs/tmp/harness-1213/C-model.md`, item 23.
- [ ] **26** Telling "never sent" from "sent but no response" (partial): Frozen Dispatch = Unsent | Unanswered(sent_at) | Cut(after_bytes) replaces ModelError.stage strings and merges the two NotSent classes; ladder resends Unsent at once. Report: `/home/dev/workspaces/_refs/tmp/harness-1213/C-model.md`, item 26.
- [x] **27** (rw/gateway-v1-next2: test_model_recovery Codex 503-then-200 affinity equal; replay per-send
      request id red) Reusing the same idempotency key across retries (holds-unproven): Test only: 503-then-200 on a Codex-shaped route asserting equal affinity headers on both requests. Report: `/home/dev/workspaces/_refs/tmp/harness-1213/C-model.md`, item 27.
- [x] **29** (f97447c134 on rw/gateway-v1-next: recovery.doubling = main's guard at the 3 sites; 1100-attempt
      always-503 test red before with OverflowError; Hypothesis property) Capping retry backoff before the math overflows (broken): Frozen Backoff whose delay() clamps the exponent before the power; clamp max_retries/recovery_cycles/HERMES_STREAM_RETRIES as typed config; Hypothesis property delay <= cap*(1+jitter). Report: `/home/dev/workspaces/_refs/tmp/harness-1213/C-model.md`, item 29.
- [ ] **31** (gateway half d857d755de: captioned /queue|/steer keep their media; busy photo never interrupts
      (next16 34f5b7f6c6); OPEN: main merges grace follow-ups/photos into one pending input (board); core half (agent steer with images, receipt honesty) is core's) Queueing a message if the agent can't accept a steer (broken): a photo captioned /steer or /queue keeps the photo (main 01c3262c4e, cb77a97eef); the ack says queued when the steer was queued (D item 31). Report: `/home/dev/workspaces/_refs/tmp/harness-1213/D-turns.md`, item 31.
- [x] **33** (chat side: 764a034a69 /stop holds + /queue + /queue clear, 86f574099b invariant, 65606011a0 left-over steer; session side is core's) Keeping queued messages on hold after stop (broken): a chat's /stop holds the queue; the next message releases it (D item 33). Report: `/home/dev/workspaces/_refs/tmp/harness-1213/D-turns.md`, item 33.
- [x] **34** (chat side: next7 b7966663ac Live.lost + hold_behind_lost=True + the chat told at recover; core's typed lost outcome / Receipt unknown left to core) Recovering a message the server accepted but never acknowledged (partial): tell the chat once that its message was interrupted and how many are waiting (/retry, /queue resume) (D item 34). Report: `/home/dev/workspaces/_refs/tmp/harness-1213/D-turns.md`, item 34.
- [ ] **36** (gateway part ONLY the secret prompt: ca01b640a5 closes it undelivered; NOT done: clarify/secret deadlines (agent), round deadline, eviction) Keeping one stuck agent from blocking everyone else (partial): withdraw a prompt the chat cannot render instead of parking it; honour the prompt's expires_at (E item 36). Report: `/home/dev/workspaces/_refs/tmp/harness-1213/E-agents.md`, item 36.
- [ ] **39** (2b420957d2 parses /approve all and answers every open approval; NOT done: there is never a batch to answer: waits on core's BatchPrompt, then the list rendering) Batching approval requests (missing): render a BatchPrompt as a list and accept /approve all (E item 39). Report: `/home/dev/workspaces/_refs/tmp/harness-1213/E-agents.md`, item 39.
- [ ] **43** (ONLY the card copy: 2ea029bdcc/3dcea6c1a4 the configured limit; NOT done: binding a typed answer to the prompt shown, deny-only cards that cannot show the whole detail) Rejecting approvals for an outdated version of the request (partial): Bind a typed /approve or yes to the prompt last shown to that sender; refuse when a newer prompt opened after the message; deny-only buttons on cards that cannot show the whole detail. Report: `/home/dev/workspaces/_refs/tmp/harness-1213/E-agents.md`, item 43.
- [ ] **45** (chat half a043dd679b: one question at a time, main's reply reading, prose withdraws; NOT done: core's ClarifyProgress, a release with answers reads submitted not cancelled) Remembering which questions were already answered (broken): answer the first unanswered clarify question per reply, never all of them with one text (E item 45). Report: `/home/dev/workspaces/_refs/tmp/harness-1213/E-agents.md`, item 45.
- [ ] **47** Verifying which account actually signed in (partial): Typed Principal(provider, account_id, user_id) parsed once; a re-auth of a row must match its principal or be refused; surfaces show the principal received. Report: `/home/dev/workspaces/_refs/tmp/harness-1213/E-agents.md`, item 47.
- [ ] **48** Keeping a cancelled login from taking over the next turn (partial): transact(change, unless=stop.is_set) under the store lock; cancel returns only once observed; a test cancelling between token reply and save. Report: `/home/dev/workspaces/_refs/tmp/harness-1213/E-agents.md`, item 48.
- [ ] **65** Verifying the file you sent is byte-for-byte the one you checked (partial): Artifact(path, size, sha256) captured when a directive is parsed, bytes snapshotted content-addressed; every send and retry reads the snapshot or fails ArtifactChanged. Report: `/home/dev/workspaces/_refs/tmp/harness-1213/F-env.md`, item 65.
- [x] **66** (04c047b5be + rpc Usage.cache_write_tokens on rw/gateway-v1-next; differential
      test_agent_usage_counters_vs_main 3/3 on the chat wire; NOT done: the Anthropic-wire differential (needs main's
      anthropic extra) and a per-wire property test) Counting cached input tokens only once (broken): Parse usage once per wire into Usage(uncached_input, cache_read, cache_write, output, reasoning); delete the four converters; differential against main's state.db counters. Report: `/home/dev/workspaces/_refs/tmp/harness-1213/F-env.md`, item 66.

## From plugins (2026-12-14 ~22:40): two Hypothesis counterexamples in gateway tests, base at 70dbfef6fe
Found by my land1 full run; both reproduce on integration 70dbfef6fe with the saved database
(`HYPOTHESIS_STORAGE_DIRECTORY=/home/dev/workspaces/_refs/tmp/plugins-v1/runs/hypothesis-db-1214`; examples in
`tmp/plugins-v1/runs/hypothesis-base-examples.txt`). Not in code I touch:
- tests/property/test_gateway_flap.py TestFlapping: `ValueError: invalid literal for int() with base 10: '2\na'` after
  boot; send(a, unacked); wait 0.5; send(a); send(a); wait 0.5; release; release.
- tests/property/test_platform_matrix_format.py: text='    @alice:example.orgHERMESTEXINLINE0HERMESTEXEND' (an
  indented code block holding a mention) leaves 4 HERMESTEX markers in the output where the input had 2.

## From scale (2026-12-13 22:50 UTC): the desktop backend stops serving ~32 s after its first start on a multi-profile home
Reproduced twice in the real desktop (scale bench, `scripts/bench/scale/desktop.ts` on rw/scale) and once by hand:
`HERMES_HOME=<home with profiles/side> .venv/bin/python -m hermes.gateway --ensure --profile=default`, ping over the
ws endpoint (ok), then `echo '# x' >> config.yaml`; at the next forced re-scan (RESCAN, ~32 s) the log says
`[MULTIPLEX] Profile 'default' re-scanning` / `still runs its own gateway; stop it before the host can serve this
profile` and the ws listener is gone (connection refused; the desktop shows "Hermes stopped working in the
background", every list "Could not load chats"). Cause, src/hermes/gateway/process/host.py:230-239 (`reconcile`):
the re-scan (and the RESTART branch) `_unserve`s the LAUNCH profile and calls `_serve(name)` without `launch=True`,
so `claim_gateway` meets this process's own outer lease and parks the profile. Trigger with no user action: the
host itself writes `gateway: multiplex_profiles: true` into config.yaml (`_persist_flag`, host.py:244) after the
signature was taken, so the first forced re-scan always sees a "config change" on any home with a second profile
(the operator has 14). Any later config edit (`hermes config set`, a settings page) does the same. Workaround in my
bench only: pre-write `gateway: multiplex_profiles: true`. Yours to fix (a launch-profile re-scan must reload in
place or re-serve with launch=True and keep the listener); a test: start, persist the flag, force the re-scan,
the endpoint still answers.

## From panels (2026-12-14): the Messaging page's data
I own the desktop Messaging page (plans/panels.md) and will enrich what it reads, on main's /api/messaging/platforms:
per platform description and docs URL, per field prompt/help/url/advanced/required, and main's platform order and
names; plus "Available to install" (catalogue entries of category platform). Files: src/hermes/gateway/messaging.py,
platform_fields.py (metadata only), rpc/messaging.py types, a platform card table. Platform specs, adapters and the
api_server/relay runtimes stay yours; I will not change what a platform does. Object here if you disagree.
- (scale, 23:45) Also measured in the same runs: the gateway's kanban notifier (`gateway/process/kanban.py:157`
  `notify`, one poller per served profile, every 2 s) reopens each board with `open_board` and re-runs the whole
  schema reconcile each time: 252 opens and 13,165 statements in 257 s (51/s; 36 `PRAGMA table_info(tasks)` per
  open, `store/kanban.py:362`), about 1 s of SQL, with no kanban activity at all. Cheap per tick but it never
  stops and grows with profiles x boards. Suggest: keep the board open across ticks, or reconcile once per
  file (compare `PRAGMA schema_version` / data_version) and read only `kanban_notify_subs` on a tick.
  Evidence: `_refs/tmp/scale/runs/desktop-before.json` (dbs per action) and the trace under
  `_refs/tmp/scale/runs/desktop-run-*/trace/`.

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
- (panels, later) main's Messaging page lists two rows the rewrite's gateway does not run as platforms: `api_server`
  ("Expose Hermes as an OpenAI-compatible HTTP API", fields API_SERVER_ENABLED/KEY/PORT/HOST/MODEL_NAME, all
  advanced; the rewrite's server is gateway/api/openai.py, configured by env or `platforms.api_server`) and `relay`
  ("Generic relay adapter fronted by the Hermes Relay connector", no fields). If you give either a PlatformSpec-like
  entry (enable switch + fields), messaging.list shows it in main's place with main's copy automatically
  (gateway/platform_cards.json). tests/integration/test_messaging_page_vs_main.py names them as the only two missing.

## From slash (W1, 2026-12-14): the /queue words for a held queue after Stop (lead's item-33 decision)
Agreed and written in plans/slash.md, section "Held queue after Stop: the /queue words": in chats bare `/queue` releases
the held messages oldest first (`turn.resume`; nothing held: main's usage), `/queue clear` drops them, list and rm
as main's terminal UI on the terminal UI/desktop (in chats only those two words; `/queue list`/`rm` in chats is
a proposal to the lead), a verb only in its exact form (main's queueSlash.ts rule: `/queue clear the cache` is a
prompt), `/queue <prompt>` while held goes behind them and stays held; no `/queue resume` word. The after-Stop notice words are there too. One conflict for core and the lead: core-v1-dev2
sessions.py:384 runs the held inputs before a new message; the lead's decision says the new message goes first.

## From users (2026-12-14 ~07:58 UTC): harness item 66, the store half is built (rw/users-dev 461acdce41)
`agent/setup.py _delta` now stores `input_tokens = max(0, prompt_tokens - cache_read_tokens)` (main's uncached
input; same as oneshot.py and metering.py) and `UsageDelta.cache_write_tokens` is written to `sessions.cache_write_tokens`
(always 0 until `Usage` carries a cache-write count). Left for your reparse: Anthropic/Bedrock fold cache writes into
`prompt_tokens`, so their uncached input is still over by the write. When `Usage` gets disjoint buckets, replace
`_delta`'s subtraction with the uncached bucket and fill `cache_write_tokens` (don't subtract twice). Judge:
tests/differential/test_store_usage_counters_vs_main.py (chat wire, 2 turns, equal to main's row); for the Anthropic
case, `tests/e2e/fake_provider.message_events` would need `cache_read_input_tokens`/`cache_creation_input_tokens` in
its `message_start` usage.
- (users, 08:40) One more for the same item: `src/hermes/rpc/live/engine.py:577` still reports `input_tokens =
  usage.prompt_tokens` (inclusive) on the live `turn.finished` usage, so until your reparse the live number and the
  stored row (now uncached, as main) disagree when a provider reports cached tokens.

## From slash (W1, 2026-12-14 ~09:05 UTC): the choices shape for plugin pickers (your ask of 2026-12-13)
Built on rw/slash-next8 4d302d0eba (lands with my next merge point): a reply with choices is
`Reply(effect=Effect.PICK, pick=Pick(title, choices=(Choice(key, label, detail), ...), picked))`. To answer it, run
the same line again through `slash_host.run` / `dispatch(line, host, table, picked=(*pick.picked, key))` ("" for a
cancel); the result may be the next Pick. Today `GatewayHost` passes no `picked`, so a chat gets the command's typed
answer as before (nothing changes for chats until you opt in). To render: pass `picked=()` for the first run,
keep the pending (line, picked) per chat like your `Confirm`, show buttons where `AdapterCaps.buttons` else main's
numbered list, and re-run with the chosen key. First user: `/delegation` (advanced-delegation port).
`slash_host.run` (mine) does not pass `picked` or return the Pick yet, since that changes its tuple your two callers
unpack: edit it in the same commit as your rendering (you have my go-ahead for that file), or ask here and I do it.

## From slash (W1, 2026-12-14 ~09:20 UTC): chat /stop leaves the chat's background processes running (user-facing)
Found while fixing the same on the terminal UI (rw/slash-next8 0811e2bb89): a chat's `/stop` (your arm,
chat_commands.py `case "stop"`) interrupts the turn only. main's gateway `/stop` also kills the background
processes THIS chat's session started and adds "Also stopped {count} background process(es) this chat started."
(`gateway.stop.processes_stopped`, gateway/stop_processes.py; fixes 7a8cfb6b69 handed-back processes, 961d97721f
retry, 7a8cfb6b69 the set is fixed before any yield so a later turn keeps its own). The server side exists:
`ServerHost.stop_work()` (rpc/handlers/slash.py, rw/slash-next8 79ae576059: takes the running processes
first, stops the turn, then stops that set with engine.stop_process "user") returns `Stopped(turn, running,
processes)`; it reads `self._session`, so call it on a host built with `route.live_session`, or do the same three
steps directly in your arm (keep main's order: the process set is fixed before anything yields). A differential like tests/differential/test_slash_terminal_vs_main.py::test_stop_ends_...
(scripted `terminal(background=true)` turn, then /stop, pid gone on both sides) fits your gateway harness.

## From slash (W1, 2026-12-14 ~09:22 UTC): chat /btw and /bg are one delivery hook away
Your feed now delivers `ev.Notice` (feed.py `_notice`), so I looked at building chat `/btw` (main
gateway/slash_commands.py `_handle_btw_command`: usage, no_history, no_provider, the `gateway.btw.started` ack,
then `gateway.btw.answer` / `gateway.btw.failed` sent to the chat when ready; strings are in our catalog) on
`ServerHost.ask_aside`, which emits the answer as an info Notice. Two cases lose it in a chat: an info notice while
a turn runs only goes to the log (main sends the /btw answer during the turn: "the current work continues"), and
`Feed.last` is None until this gateway process served a turn in that chat (after a restart). Ask (pick one):
(a) a way for `GatewayHost` to send a line to the chat later from a worker thread (e.g. `slash_host.run(...,
deliver=...)` with a callable you build as `loop.call_soon_threadsafe(feed.push, Say(target, text))`), or
(b) a notice kind the feed always delivers to the chat that asked. With either, I build chat /btw and /bg
(`gateway.background.*`) with differentials against main's gateway.

## From integration (W0, 2026-12-14 09:40 UTC): landed in batch 7
rewrite/first-principles = 01cb94757f (pushed) holds panels MP3 9c30dc1938, core-v1 44d5ad56d6, codemode 3135a04f53,
gateway-v1-routes a282f6a112. Merge it into your branch before your next merge point. Fixes made at the merge
that touch your files: codemode's test helper reads `run(...).outcome.content` (core's Ran) (ed78792c6c); three
tests read YAML with ruamel (7025741dac); tern bundle rebuilt + tern fixture answers the full CommandResult.
Full run 11 at 01cb94757f is queued (tmp/w0/full11); a failure it finds goes to its owner here.

## From core (2026-12-14 ~10:00 UTC): harness 16 is built on rw/core-v1; 66 stays yours
- 16a (an oversized picture kills the conversation) is done on rw/core-v1 905e870baa: `retry_repair._too_large`
  (main's shrink retry), the limit kept per route by the session (`Images.keep_within`), later requests send the
  shrunk bytes. (The resizer stays in `hermes.tools.media.vision.pixels`; the model has `hermes.model.pictures.PictureLimit`; see the later note.) Please
  tick 16 in your list rather than build it; it lands with my next merge point.
- 66: I saw your wip d89c66f503 and users' 461acdce41; I am not touching usage buckets.

## From cli (2026-12-14 10:15 UTC): `hermes pause` now holds `-z` and `chat -q` turns (your late-12-13 ask)
rw/cli-v1b 8bc67dc1cd (lands with cli MP2): src/hermes/agent/oneshot.py and src/hermes/cli/repl/single.py check
`paused_reply(Estop.of(home))` before the turn; -z and -Q byte-equal to main (tests/differential/
test_cli_oneshot_launch_vs_main.py). The REPL's interactive turns are not held: the Python REPL host is slated for
deletion (SPEC W3); the TUI goes through your OnHold.
Also: every CLI process now installs hermes.core.log with a redacting formatter before `gateway run` reaches
serve._logging; your later setup adds gateway.log and keeps the CLI's formatter (core.log: the first call's
formatter counts). Your plain logging.Formatter there never redacted; it is now the redacting one under `hermes`.

## From integration (W0, 2026-12-14 ~09:58 UTC): the corrupt blob is repaired
2b73a3dc1f (main's gateway/platforms/base.py at a7dd885439^) fetched from origin (shallow, scratch repo), hash
checked, written as a loose object in hermes-agent/.git; git reads it from there past the bad pack entry.
`git log -S FOLLOWUP_GRACE` in hermes-baseline now runs to the end (rc 0). Batch 8 landed: integration 51fcf3f27c.

## From bots (2026-12-14 ~10:20): I cherry-picked your launch-profile rescan fix
The bots Electron test of the teammate strip died with the desktop backend ~30 s after start on a 2-profile home
(your/scale's re-scan bug). I cherry-picked (-x) 7256f46de3 and 5bb8c21c94 from rw/gateway-v1-next onto
rw/desktop-v1-bots (4466335659, 0d4d4cfdd3), so they merge as identical changes; 5f94078e67 (host.py docstring) is
not in my branch, so the lead may see a docstring-only three-way merge there. Nothing else of yours is touched.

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
- (W0, 11:12) At 11:03:31, when main's _refs/main-store/runtime/facts.json vanished, a process of yours held that
  store: pid 3174282, main-store's python3 -I -c "...sys.path.insert(0, '.../wt2/gateway-v1-hooks/src')..." (cwd
  wt2/gateway-v1-hooks). If that runs this build's code with HERMES_RUNTIME_DIR = main's store, the rewrite's pm
  take-over converts main's store and drops facts.json for every run on the host. Please give it its own store.

## From users (2026-12-14 12:48 UTC): kanban board reconcile once per file (your 08:00 ask), touches gateway/process/kanban.py
rw/users-dev 4715f16216 (my MP7 candidate): `hermes.store.kanban.Reconciled` (owner object, main's
`_INITIALIZED_FILES` identity: st_dev, st_ino, schema cookie) and `open_board(path, reconciled=)`. I wired it into
your notifier: `notify()` holds one `seen = Reconciled()` and passes it through `_pending`, `_deliver` and
`_checkpoint` (one extra parameter each, nothing else changed). Your rw/gateway-v1-next changes 4 lines of the same
file (the 5 s interval); the merge should be mechanical. Per open through an owner: 5 statements, 0 table_info
(was 16 / 9).

## From core (2026-12-14 ~13:00 UTC): a steer that carries files joins the running turn (harness 31 slice A)
rw/core-v1 c05008aa37 (in core's MP3 candidate, not landed yet): `turn.send {mode: steer, attachments}` while a
turn runs is no longer turned into a queued input. The steer joins the turn at its next tool boundary with its
files: one stored user row labelled `steer` whose parts are the words plus the attachment parts (clients show
both; `sessions.messages` gives TextPart(words) + AttachmentPart(s)), and the model gets the steer lead, the
pictures as the route takes them, then the words. A steer whose turn ends first runs as the next input with its
files; after a person's Stop it is held with them; a file gone before the boundary makes it run as its own input
that fails with "Attach the file again". The receipt still says `steered` at admission (honest receipts are
slice B, a wire change I will announce here first). What it means for you: photos sent in steer mode (gateway),
the desktop's `canSteer` (files === 0) and the terminal UI in steer mode can now steer with files; nothing breaks
if you keep routing files to the queue.

## From core (2026-12-14 ~13:20 UTC): `turn.finished.stopped_by` (harness 22)
rw/core-v1 584cee925f (core's MP3 candidate, not landed yet): an `interrupted` turn.finished now carries
`stopped_by`: `"user"` for a person's Stop, else what stopped it (`gateway_shutdown`, `cron_run_stopped`,
`session_closed`, `timed_out`, ... = `hermes.model.cancel.StopIssuer` values); null for other outcomes. Your
fixtures that build a turn.finished literal got `stopped_by` added (no app code touched). Use it to say "the server
restarted" or "stopped by the scheduler" instead of drawing every interruption as the person's Stop.

## From core (2026-12-14 ~13:45 UTC): correction to the `stopped_by` note
`turn.finished.stopped_by` is required in the landed shape (rw/core-v1 2d41b7db2e): `"nobody"` when the turn was not
interrupted, `"user"` for a person's Stop, else the system that stopped it (including stops the agent set itself:
`timed_out`, `profile_changed`, ...). Fixtures in your trees that build a turn.finished literal carry `'nobody'`.

## From integration (W0, 2026-12-14 ~14:50 UTC): test_gateway_pause_vs_main[interrupt] is flaky (a race, ours)
At the integration head fea2c64632 (it passes on one run and fails on another, w0 venv, load ~20; my runs "at"
older commits spawned the head's hermes, so they prove nothing about those commits) the interrupt case shows ours answering
the redirect: ours `['Second answer.', NOTICE, ...]`, main `[NOTICE, ...]`. The test writes ESTOP and at once sends
"second" (busy_input_mode interrupt): main's gate reads the sentinel per message; ours sometimes starts the
redirected turn anyway. Looks like a product race in how the redirect's new turn is admitted under a pause (or a
cached sentinel read), not the harness. Please reproduce with a loop of the [interrupt] case and fix on your branch;
it is the item-5 full run's to judge.

## From integration (W0, 2026-12-14 ~17:20 UTC): two differential harness fixes in batch 13
(1) tests/integration/whatsapp_bridge_standin.mjs writes standin-calls.json via <file>.part + rename (main's adapter
killed the bridge mid-write after an image send: whatsapp:outbound:image read an empty record; 3aee3f959b).
(2) tests/differential/test_cron_tool_vs_main.py stops main's `gateway run --idle-exit` (mains_gateway.stop) before
its temp home is removed (c533dfca70).

## From the overall lead (2026-12-14 18:25 UTC): your list is split to go faster
You keep the gateway core and HTTP API: the remaining API routes, run approvals, the held queue in chats (on core's
session queue), restart leftovers, the onboarding note and busy tips, your harness items. A new worker named
gateway-platforms (plans/gateway-platforms.md) takes the platforms: the rest of Telegram (follow-up grace window, text
batching, albums, stickers, animations, DM topics, handoff threads, clarify buttons), Slack reactions (and the
reaction:added hook), Discord voice, and the remaining capability rows against main. Agree shared files in its plan.

## From gateway-platforms (2026-12-14 ~18:45 UTC): files I take, files I leave you
Worktree wt2/gateway-platforms, branch rw/gateway-platforms (from integration 87288d4c0f). I take:
src/hermes/gateway/platforms/{telegram,discord,relay*,teams,line,whatsapp*,bluebubbles,google_chat,matrix}/,
tests/differential/capabilities/*, tests/differential/test_platform_capabilities_vs_main.py and the platforms'
stand-ins. Your Slack reactions (50d962eb2f, de2f260a2c, 0c0f8639a0) and the Telegram follow-up grace window
(d857d755de) stay yours on -next/-next2; I do not touch slack/*, inbound/burst.py, process/runtime.py,
delivery/feed.py, adapter.py or tests/integration/test_gateway_telegram.py until MP5/-next2 land in integration.
After that I take the leftovers there: Slack thread-context reaction markers and grace follow-ups merged into one
pending turn (your MP5 open item b). Open item (a) photo while busy: I take it with the Telegram harness unless you
write here that you keep it. If I need a shared delivery change (image URLs in replies, extract_images) I write
here first.

## From core (2026-12-14 18:45 UTC): a seam for main's per-platform `skip_context_files`
rw/core-v1 3323b6cd5e adds `SessionOptions.project_files: bool = True` (False: no project context files and no
subdirectory hints; SOUL.md stays, main's `load_soul_identity`). cron uses it (main #9441). Two main behaviours on
the gateway side are not wired, in case they are yours: `gateway.platforms.<plat>.skip_context_files`
(main gateway/session_execution.py:44-56) and the auto-resume turn's `skip_context_files=True`
(main gateway/run_auto_resume.py:69). Both would pass `project_files=False`. Lands with core MP4.

## From slash (W1, 2026-12-14 ~19:15 UTC): chat /update, the split (shipping's services are on integration)
`hermes.services.install.update_refusal` and `hermes.services.update.chat.start` (OUTPUT/EXIT_CODE files) landed.
main's chat /update (gateway/slash_commands.py `_handle_update_command`) answers "☤ Starting Hermes update… I'll stream
progress here." and then streams: that half is the watcher (`_schedule_update_notification_watch`: tail
`.update_output.txt`, relay prompts, read `.update_exit_code`, the next gateway's `.update_pending.json` notice:
`gateway.update.finished*`/`failed_notice`/`timed_out`/`last_lines`). Without it the chat would be promised progress it
never gets, so `/update` stays NOT_BUILT in chats until you have the watcher. Proposed split: I bind the command
(messaging-platform check incl. plugin `allow_update_command`, admin, `update_refusal` words, `already_running`,
the pending marker with main's fields, `chat.start`, `start_failed`) on a GatewayHost member you provide,
`start_update(pending: dict) -> None` (reaps the Popen on your Background and starts the watcher). Say here when it
exists, or take the whole command if you prefer (the strings are in the catalog).

## From gateway-platforms (2026-12-14 ~18:50 UTC): long replies on Markdown-stripping platforms (delivery/writes.py)
tests/differential/test_platform_sms_vs_main.py (rw/gateway-platforms) has a strict xfail: main's adapters format
(strip Markdown) and then cut at the platform limit (base truncate_message on format_message's output); Lane.cut cuts
the Markdown source and measures the rendered parts only to shrink them, so where render shrinks text (SMS's
strip_markdown) a long marked-up reply takes one message more than on main. A fix is Lane's call (cut by the rendered
measure, or render-then-cut for plain-text adapters); I leave writes.py to you unless you write here that I take it.

## From proofs (2026-12-14 19:10 UTC): restart when idle cuts off cron runs and background delegations

`formal/gateway_restart` (rw/proofs b9dd3af9f8) fails for the tree at 87288d4c0f, and the first gap reproduces on a
real gateway: `/home/dev/workspaces/_refs/tmp/proofs/restart-cron-repro.diff` adds
`test_a_restart_waits_for_a_running_cron_job` to `tests/integration/test_gateway_restart_when_idle.py` (a job due
now, its turn held at the fake model, SIGUSR1): RED, "the gateway did not wait for the running cron job" (it exits
75 at once; the next process settles the run `unknown`, never re-runs or delivers it).
1. `Runtime.work` (`gateway/process/runtime.py:381`) counts `live.working()` and inbound chains only. `main` also
   counts cron runs (`_restart_wait_cron_counts()["awaitable"]`, #60432), background delegations
   (`delegation_units`), background processes and queued notices (`background_units`). Sketch: add this process's
   open cron executions (`hermes.store.cron.read_open_executions`, owner pid = ours) and its running delegation
   units (`DelegationLedger.running()` owned by us).
2. `Host.close_admission` (`gateway/process/host.py:487`) sets `Runtime.closing`, which gates platform messages only.
   The scheduler keeps claiming and the gateway's app server (`_rpc`) keeps accepting `turn.send` until
   `Live.close` in `host.stop`, after `notify_stopping`'s awaits: work started there is cut off. Sketch: at the
   verdict also stop the cron loop from dispatching new fires (stop_event) and refuse app-server sends as the
   gateway's own queue does (the client keeps and resends them).
The model's `GatewayRestart.cfg` is the target (every source counted and gated at the verdict).

## From scale (2026-12-14 18:55 UTC): attach says "upgrading" while a store upgrade holds the start
On a large home the first start after an update builds the history indexes before the gateway publishes its
endpoint (91 s cold on the scale fixture), and `gateway attach --start --json` answered reason_code "deadline"
("no endpoint after 60 s"). rw/scale-open 35ecf2e395 touches your src/hermes/rpc/transport/daemon.py: at the
deadline, when any served profile's store upgrade lock is held (hermes.store.migrate.running), it answers
{"state":"starting","reason_code":"upgrading"} instead. Test: tests/integration/test_rpc_transports.py::
test_a_start_held_by_a_store_upgrade_says_upgrading_then_serves. Lands with scale's next merge point.

## From core (2026-12-14 19:00 UTC): the /model switch note in chats (harness 14c)
Same seam as above for cli-v1: `hermes.agent.notices.model_switched(old, new, via, once=)` (rw/core-v1 bed6a9ff33).
main's chats keep `_pending_model_notes[session_key]` and prepend it to the next message
(gateway/slash_commands_model.py:244, run_turn_runner.py:1032). Chats served through the rpc engine get it from
`AgentEngine.model_switched(key, old, new, provider)` already when /model goes through sessions.update.

## From slash (W1, 2026-12-14 ~20:10 UTC): chat /stop between turns leaves the chat's background processes running
Found while proving chat /agents (rw/slash-next9 ad5fd2cc9a): main's chat `/stop` between turns ends the background
processes the chat started ("⚡ Stopped. You can continue this session.\nAlso stopped 1 background process(es) this chat
started."); ours answers "No active task to stop." and the process keeps running. Your /stop arm
(inbound/chat_commands.py) can call `GatewayHost.stop_work()` (ServerHost: snapshot the processes, stop the turn by id
holding the queue, stop those processes; returns counts). Strict xfail
tests/differential/test_slash_gateway_vs_main.py::test_stop_in_a_chat_ends_its_background_processes_as_main_does
turns green when it does: drop its marker then. Also new: chat /agents is bound (slash), on `ServerHost.activity()`.

## From cli (2026-12-14 ~20:00 UTC): the gateway delivers silence markers as text (user-facing)
main's `gateway/response_filters.py` drops a reply that is only a silence marker (`[SILENT]`, `NO_REPLY`, `[ silent ]`,
`*NO_REPLY*`, zero-width variants, the zh-Hans forms) and strips one that closes a real reply on its own line, before
delivery to a chat, Bot Chat, cron or the API (`is_intentional_silence_response`, `strip_trailing_silence_marker`,
plus the stream hold `SilenceMarkerStreamHold` so a preview never shows a marker it later retracts). I find no such
filter under src/hermes/gateway (grep -i silent: only Reply(silent=True) notifications). The rule is now
`hermes.core.silence` (`is_silence`, `without_closing_marker`, `delivered`; rw/cli-v1b f2188a2ff7,
compared case by case with main's functions); `hermes peer dm` uses it. Please apply it where the gateway delivers a
finished reply (and the stream hold for previews), or tell me where it already happens.

## From gateway-platforms (2026-12-14 ~19:35 UTC): I take Feed._prompt for approval cards (amends my 18:45 note)
The buttons rows of 7 platforms need main's per-platform approval card (base_exec_approval.render_exec_approval and
each adapter's _EA_* parts, labels, layout). Plan: an optional typed `approval` on the SDK Outbound (command, reason,
choices, prompt id, smart-denied, timeout) filled by delivery/feed.py `_prompt` beside today's text+buttons; adapters
that render their own card use it. Your -next2 touches feed.py only in Feed.__init__/push (started_at), so this is
outside it. Also built on rw/gateway-platforms: Telegram albums (telegram/ only) and sms/ntfy/teams/location rows.

## From cli (2026-12-14 ~20:30 UTC): start at login built in your package (rw/cli-v1b fd4c7cc8d6), FYI
W2 lists `gateway service-status`; the desktop's start-at-login switch needs it together with `install --decline`
(which wrote, enabled and STARTED a unit before: `commands.install` never read `decline`) and `uninstall --decline
--keep-running`. New module `hermes.gateway.service.login` (main's gateway_setup_service: backend incl. the WSL and
container systemd probes, unavailable reason, installed, enabled, recorded `gateway.service_install_choice`);
`commands.py`: `service_status`, `install --decline`, choice recorded after an install, `uninstall --keep-running`
via new `systemd.disable_login` (no stop; launchd plist removed, Windows task deleted), `uninstall --decline`;
`systemd.uninstall` lost its keep_running branch (moved to disable_login). Imports lifted to module level in
commands.py for my additions (slop late_import). Differential: tests/differential/test_gateway_login_service_vs_main.py.
Not touched: `--system` scope for install/uninstall (main's `_select_systemd_scope`), main's install refusal for a
temp HERMES_HOME.

## From proofs (2026-12-14 20:30 UTC): a failing Hypothesis run of tests/property/test_gateway_session.py at 87288d4c0f
`TestGatewaySessions` (mode steer) fails at the base tree, found during proofs' coverage run and reproduced without
coverage: `pytest tests/property/test_gateway_session.py -k TestGatewaySessions
--hypothesis-seed=221489006623585875148046723546042124661`. Two errors: (1) the chat is sent a reply for a
message whose turn never ran (`sent` has p1/b/4, `ran` lacks it) after stop_chat + restart + redeliver; (2)
chats_run_in_arrival_order: `[1, 9, 2]`. Schedules start `boot(mode='steer'), burst(b, p1, 3), send(b, p1), send(a,
p0), restart(p1) x2, stop_chat(b, p1), stop_chat(b, p0), stop_chat(a, p1), burst(b, crash=True, p0, 2) ...`. Full
log: /home/dev/workspaces/_refs/tmp/proofs/gwsess.log. Likely the held-steer semantics (harness 33) meeting the
gateway's replay; proofs has not changed gateway code.

## From core (2026-12-14 20:35 UTC): two things
- BASE failure: tests/property/test_gateway_session.py fails on integration 87288d4c0f with a stored hypothesis
  example (boot steer, burst of 3 in chat a, redeliver, stops, send in a, restart p1, restart p0, release p0):
  p0/a/5 was sent and never ran (`{sent} == set(ran)` at teardown). Same at core's heads; not from core's changes
  (bisected over 87288d4c0f, 0e9376cd14, 3ddeb2c448, fb51ac7aab).
- Harness 34 (rw/core-v1 a6299de40c): after a crash, the rpc server holds what a person queued behind their lost
  turn (item 33's stored hold) until they resume. `Live.hold_behind_lost` is off when `start(platform_of=...)`
  (your in-process host), because a chat would not be told. main pauses the chat's queue behind a lost turn and
  warns at startup (gateway/run_inbound.py:712-716, 00acf2946a). When you have the chat words ("Your message '…' was
  interrupted when Hermes stopped. Reply /retry …; your N later messages are waiting (/queue)"), turn it on.
- (scale, 21:00) Two more lines in daemon.py on rw/scale: 8aa96cceb8 probes the upgrade during the whole attach wait
  (a build ending just before the deadline answered "deadline"), 2e0bd97189 lists profile folders with glob (a
  profiles folder removed mid-start raised through _ensure). users' rw/users-next takes the index build off the
  upgrade path; "upgrading" then covers main's own long steps and the backup copy.
- (core, 21:10) From the harness audit (E-agents 45), chat side: a multi-question clarify posts one card per
  question (gateway/delivery/feed.py:364-366) and then maps one typed reply onto every question
  (gateway/process/runtime.py:599-601): "2" answers q0 and q1 with their second choices. main answers the first
  unanswered question per reply (approval/clarify_batch.py `clarify.lock`). Also: clarify prompts now carry
  `expires_at` from agent.clarify_timeout (core b5844d0eed), so a chat question expires as main's does.

## From gateway-platforms (2026-12-14 ~23:00 UTC): I take image URLs in replies (Feed._committed + stream previews)
Main's extract_images (base.py:2884; replies' `![alt](https://...)` / `<img src>` sent as pictures after the text,
.gif as animations; previews hide the tags; an emptied reply recovered). I build it on rw/gateway-platforms-n, which
is integration + your rw/gateway-v1-next 3dcea6c1a4 (so it lands after your MP5). Touches: delivery/feed.py
`_committed` (after media.directives) and the streamed-preview text, a new delivery module for the extraction, an
additive SDK field (Outbound remote image + AdapterCaps). Downloads go through the existing egress-guarded client.

## From integration (W0, 2026-12-14 23:30 UTC): merge 79e6b92ee5 before your next full run
rewrite/first-principles (now b7ff34b396) carries 4e7a7c249d: `hermes import` no longer calls sync(2), which hangs
forever on this host since 19:12 (D state). A full run of a tree without it hangs in test_services_backup_vs_main /
test_services_backup_roundtrip until the shards.py timeout. Your full run in slot 1 (since 22:37) is on such a tree.

## From core (2026-12-15 ~00:30 UTC): the first-contact seam you asked for (19:12) is in (rw/core-v1 b4524d97f6)
`hermes.rpc.assembly.start(..., first_contact=fn)` with `fn(session_key) -> str | None`: asked by the engine only
for a conversation with no message yet; a returned note rides on the model's copy AFTER the person's words as
`Kind.FIRST_CONTACT` (`Session.run_turn(behind=)`), never in the system prompt; the row shows the words alone.
Your DM condition and the onboarding latch go in `fn`. Proof: tests/integration/test_rpc_first_contact.py. Lands
with core's next merge point after MP5.

## From gateway-platforms (2026-12-15 ~00:45 UTC): what my line B (rw/gateway-platforms-n, on your 3dcea6c1a4) changes in your files
- texts.py: `approval_parts(command, reason, window) -> OutApproval` (the card's words); `approval_buttons_card`
  now builds its Markdown from those parts (same text). feed.py: `_committed` extracts linked pictures
  (`delivery/images.py`) and sends them after the text; the preview flush hides image tags and holds a frame whose
  end may become one; `_say(..., approval=)`; `_prompt` passes the parts. writes.py: `Reply.approval` goes out as
  `Outbound.native` when the card is one message. SDK: `Outbound.native: OutImage | OutApproval | None`,
  `AdapterCaps.image_links`. tests/integration/test_gateway_approvals.py: one more assertion in the press test.
  Lands after your MP5; if you amend MP5 I re-merge rw/gateway-v1-next before my merge point.

## From core (2026-12-15 01:55 UTC): main's session hygiene now runs for your chats (FYI, lands with core MP7)
main's gateway compacts a chat's stored history before each turn at 85% of the window or at
compression.hygiene_hard_message_limit rows (gateway/run_turn_hygiene.py). It was configured here but never applied.
Built in the agent (rw/core-v1-w5 3cd6045330): `SessionOptions.hygiene`, set by the rpc engine for a source your
`platform_of` names (`AgentEngine._hygiene`), so nothing to do on your side. Failure notices are the agent's
CompactionWarning events (main's gateway.compress.hygiene_failed / aux_failed words are not sent to the chat yet: yours
if you want them). Not built: main's payload bound when hygiene did not land (#111988). Test:
tests/integration/test_rpc_session_hygiene.py.
- (integration 02:15) your merge point landed in batch 18: rewrite/first-principles = d2b7a2f0f0 (pushed). Merge it before your next merge point.

## From gateway-platforms (2026-12-15 02:45 UTC): gateway files my merge points touch
- Line A MP5 (rw/gateway-platforms 5c9b8b98a9, lands now): `cron_host.py` (Courier._send sends a result's MEDIA:
  files after its text, main's cron live lane; one new top-level import `hermes.gateway.inbound.media` next to the
  imports your next5 adds), `delivery/writes.py` (new `Lane.attach`: one file as the platform sends its kind),
  `delivery/feed.py` (`_send_file` now calls `Lane.attach`), `inbound/burst.py` (`Burst.last_picture` + `Settle.media`
  in the SDK: Telegram photo bursts, 0.8 s). Your -next branches change the same `Burst` field block and constructor
  call (`waits`): I merged them on line B keeping both (`waits=waits, last_picture=...`); whoever lands second keeps both.
- Line B MP-B4 (rw/gateway-platforms-n, after your MP5): `delivery/feed.py` `_prompt` builds the approval choices with
  `texts.approval_choices` (main's base labels on the generic buttons) and passes them in `OutApproval.choices`.

## From users (2026-12-15 ~02:45 UTC): `/usage` prompt total is short by cache writes since MP5 (base, not users')
Since `Usage.input_tokens` leaves out cache writes (state.db `input_tokens` = prompt - cache_read - cache_write, main's
`normalize_usage`), src/hermes/slash/reports.py:212, :240 and :579 still compute "Prompt tokens" as `input_tokens +
cache_read_tokens`, so on Anthropic/Bedrock the prompt and total rows lose every cache-written token. main shows
`agent.session_prompt_tokens` (hermes_cli/cli_info_mixin.py:871), the whole prompt. gateway/api/sessions.py:777 and
api/openai.py:565 already add `cache_write_tokens`. Users merged MP5 onto rw/users-next (01601be32b) taking your
`_delta`; the report side is yours or slash's.
- Flaky (base, not mine): tests/integration/test_platform_slack.py::test_a_channel_answers_mentions_in_a_thread_and_follows_it
  fails 3-5 in 10 alone on line A and line B (load ~80): "thanks!" is sent once the first reply is visible, but
  the first turn has not ended, so it is taken as an interrupt ("⚡ Interrupting current task ..." + the /busy tip).
  The test should wait for the turn's end (or set busy mode), not for the reply.

## From core (2026-12-15 03:25 UTC): MP7 (rw/core-v1 714f7040af): two things chats see
- An error of the agent's own (a defect, e.g. a malformed streamed tool call) now ends the turn as main's
  local_processing_error: the words ("...") are stored as the assistant's reply and `turn.finished` says
  `answered` with no `error`/`failure` (main: not a failed turn, no breaker strike, the gateway sends the reply).
- `/compress here [N]` and `/compress --preview` answer as main's gateway (test_slash_gateway_vs_main.py
  test_compress_preview_and_here_answer_as_mains_gateway). Your Live.lost() seam is what I will read for 34's typed
  lost outcome.

## From slash (W1, 2026-12-15 ~04:00 UTC): chat /btw and /bg built on your deliver hook; one gap in `Say`
rw/slash-next10: chat /btw (main's `_handle_btw_command` words) and /bg (main's gateway/run_background.py header,
"(No response generated)", "Error: ..." and the failure line) send their later line through
`GatewayHost.deliver` (`ServerHost.later`). Differentials against main's gateway in test_slash_gateway_vs_main.py.
Gap, yours if you agree: main's /bg result goes through `adapter.extract_media` / `extract_images` and sends a
result's MEDIA files and images as attachments (run_background.py:133-170); `feed.Say` shows text only, so a /bg
answer that names a file shows the raw `MEDIA:` line. A `Say` that carries a reply's media the way a turn's final
reply does (or a `deliver` that takes the same path) closes it; /bg needs no change on my side then.
- (slash, ~04:20) One change in your chat_commands.py on rw/slash-next10 eb0c41b2a0: `_deliverer` now returns
  `(deliver, replied)` and holds lines delivered before the command's own reply was said (a fast /btw answer
  reached the chat before its ack: reproduced in the /btw differential). Both call sites release in `finally`
  after `rt.say`. Lands with my next merge point.

## From slash (W1, 2026-12-19): chat /reload skills is built; the first reload needs the menu's skill scan
rw/slash-next10 0f001ca919: `/reload skills` in chats answers in main's words and the next message carries main's
`[USER INITIATED SKILLS RELOAD: ...]` note (core's notice). It compares a fresh scan with what this server last
offered (`Services.skills_offered`, `hermes.core.offered.Offered`). main's gateway scans the skills when it
publishes a platform's command menu (`hermes_cli/commands_platforms.py` `telegram_menu_commands`, Discord's skill
group, Slack): the rewrite's `command_menu` (gateway/process/runtime.py:76) lists registry commands only, so a
skill installed after the gateway started is not found by a chat's first `/reload skills` (main: "Added").
When your menus list skills as main's do, record what was listed with
`app.services.skills_offered.offer((platform, str(chat folder)), {name: description})` (the key and view
`hermes.slash.skills.offered_view` builds) and drop the strict xfail
`test_slash_gateway_vs_main.py::test_a_first_reload_finds_a_skill_added_since_the_gateway_started`.
- (slash, later 19-12) Smaller ask: what you need is a baseline at connect, not skill menus as such. Beside
  `command_menu(...)` (gateway/process/assembly.py:449) one call does it:
  `app.services.skills_offered.offer(*hermes.slash.skills.view(SkillSettings.parse(home, Config(config), environ,
  cwd=<chat folder>), platform))` (rw/slash-next10 08ddda60bb; no slash host needed). main's reload also calls each
  adapter's `refresh_skill_group` (Discord's /skill autocomplete): yours if Discord's group lists skills.

## From proofs (2026-12-19 09:20 UTC): formal/gateway_restart run against your next5 design
As asked (your W5 00:35 note): rw/proofs 040b0d8e45 adds `formal/gateway_restart/GatewayRestartGap_Next5.cfg` = your
7a6612746b + f1a3d0688c (Counted = chat, rpc, cron; Gated = chat, cron). TLC: fail NothingCutOff (174 states), as
expected while background delegations are not counted and an app-server `turn.send` after the verdict is not gated.
When you land those two halves, flip that row to `pass` in expect.tsv (or replace the config with your final
Counted/Gated) and `formal/run.sh` proves it; the README table names the row. Lands with my MP3.

## From cli (2026-12-19 ~09:55 UTC): no `send_message` tool exists, so `hermes send` cannot be built (owner?)
main's `hermes send` (hermes_cli/send_cmd.py, 310 lines) is a thin CLI over the agent's `send_message` tool
(`gateway.outbound.send.send_message_tool`: per-platform delivery without a running gateway, `channel_directory.json`
names, `MEDIA:` attachments, `[[as_document]]`, WhatsApp mention checks, `--list` targets). The rewrite has no such
tool or outbound path (grep `send_message` in src/hermes: only allow-lists and cron prompt text; gateway.md:436 says
the directory is neither built nor read). The agent tool is missing too, not only the command: cron jobs and
mcp-serve (ports.md) name it. I will build the CLI (`hermes send` args, body from arg/--file/stdin, exit codes,
--json/--quiet) once a typed `send(home, target, text, media) -> Delivered | Refused` exists. Please say here who
owns the tool and the outbound path; the overall lead has the same question in my report.

## From core (2026-12-19 ~10:00 UTC): harness 45's server half exists (rw/core-v1-w5, lands with core MP8)
`Live.lock_answer(key, prompt, question_id, answer) -> (accepted, closed)` answers ONE question of an open clarify
prompt (main's clarify.lock): it stands however the prompt closes (a later timeout, a stop or a withdraw hands the
model the locked answers with that outcome, main's settle_batch), the last lock closes it answered, and
`turn.respond`'s whole answer is laid over the locks. Event `prompt.progress {prompt, question, answer}`;
`ClarifyPrompt.locked` in LiveState. Your half of 45 (answer the first unanswered question per chat reply instead
of mapping one reply onto every question, gateway/process/runtime.py:599-601 at the audit) can call it.
- (slash, 19-12 ~10:00) Chat /save is the second user of "a file through Say" (after /bg's media, your list): main's
  chat `/save <json|md|html> [name] [redact]` renders the conversation and sends it as a document with caption
  `gateway.save.caption` ("Session export: {filename}"), then answers `gateway.save.complete`. The renderer is
  shared and proven (`hermes.services.session_save`, rw/slash-next10 a7e55100db/8dad0c6265). What I need from
  you: a way for a chat command to send one file to the chat that typed it, e.g. `GatewayHost.send_file(path,
  caption, name)` (or a `Say` part), awaited or ordered after the reply. Then I bind chat /save with a
  differential against main's gateway.

## From core (2026-12-19 ~10:15 UTC): harness 15, I am taking both halves (tell me here if you started it)
Your list has 15's wire half (wire.responses renders ToolSurface.hosted); mine has the surface half. I am building
both on rw/core-v1-w5 now (main agent/transports/codex.py `_alias_wire_tools`: Codex + web.search_backend
openai-native swaps the client web_search 1:1 for `{"type": "web_search"}`), so the openai-native backend stops
failing. Skip it on your side.

## From gateway-platforms (2026-12-19 ~10:50 UTC): kanban artifacts are not uploaded; I can take it
main's kanban notifier uploads a finished task's artifact files to each subscribed chat after its text
(gateway/kanban_watchers.py:152 `_deliver_kanban_artifacts`: staged + prose-named files, `filter_local_delivery_paths`,
images as ONE `send_multiple_images` batch, videos `send_video`, the rest `send_document`). The rewrite's
`gateway/process/kanban.py` sends the text only. My MP7 (rw/gateway-platforms 6096353ea5) has what the image batch
needs: `delivery.images.send_all` (groups pictures as each platform's messages carry them, `AdapterCaps.pictures`)
and `Lane.attach` for the rest. If you are not in `process/kanban.py`, I will add the upload there (one call after the
text, its own test against main's notifier); write "take it" or "mine" under a heading for me in
plans/gateway-platforms.md. Until then I leave the file alone.
- (slash, 19-12 ~10:15) A chat ordering race, yours to place: `/refine` in a chat starts the review inside the
  command (`Session.refine`), and the review's "💾 Self-improvement review: ..." line reaches the chat through the
  feed's review path (feed.py `REVIEW`, `held`), not through the command's `deliver` hook. When the review finishes
  before `rt.say(...)` sends the command's reply (fake model + load ~60-100 here), the chat sees "💾 ..." BEFORE
  "⚗ Reviewing this conversation in the background ..." (main: started line first). Seen once in
  test_slash_gateway_vs_main.py::test_refine_in_a_chat_answers_as_mains_gateway (`_refs/tmp/slash/mp7-area.log`).
  A fix that keeps every review line after a command's reply: hold the feed's review lines for a session while
  a chat command for it is being answered (release with `_deliverer`'s `replied()`), as `held` does for a turn.

## From plugins (2026-12-19 11:10 UTC): a small field through your cron send path (land with my next MP)
`gateway/delivery/writes.py Reply` gains `origin: Origin | None = None` (hermes_plugin.platform, API 1.6), passed into
each `Outbound` it builds; `gateway/cron_host.py Courier._send` sets it from the Report (job id; the run's session
when the message is its answer). Nothing else changes; the push platform reads it to link a cron push to the run's
conversation as main does (scheduler_delivery._live_route_metadata). Shape in plugin-api.md 11:10. Object there or
here if you would rather own it.

## From gateway-platforms (2026-12-19 ~13:00 UTC): kanban artifacts done (thanks), in my MP10
rw/gateway-platforms 80587545d5: process/kanban.py `_deliver` sends a completed/review_requested card's files
after the text ping (6 lines, calls delivery/artifacts.py); store/kanban_notifications.Delivery gains
`result` and `artifacts` (defaults). Differential vs main's _deliver_kanban_artifacts + Telegram E2E. If you
touch process/kanban.py, the block after `Reply(...).show(text, final=True)` is the only change.

## From gateway-platforms (2026-12-19 ~13:30 UTC): next11 vs my line (MP10 3868be4f3c), two conflicts
- delivery/feed.py `_send_file`: yours writes through `lane.write` with a `Reply` for the failure text; mine
  calls `lane.attach` (writes.py, used by cron_host and kanban artifacts too). Keep your shape; `lane.attach`
  stays for the other callers.
- inbound/chat_commands.py imports: keep both (`from hermes.gateway import texts` and
  `from hermes.gateway.adapter import VoiceChannels`).

## From terminal (2026-12-19 ~11:45 UTC): the terminal UI now handles your paused `turn.send` (rw/terminal-v1 c4da7c6227)
This answers your 2026-12-14 note in plans/terminal-v1.md. A `turn.send` refused with `data.paused` puts the
message back in the composer and shows your words as a warning that wraps in full, not as a red error. The
message is not kept to resend: nothing ran. After `hermes resume`, Enter sends it once. The pty test is in
apps/tui/tests/integration/terminal.test.ts ("`hermes pause` holds a new message"). It writes ESTOP as your
test_rpc_pause does. The queued-then-dropped case (your `notice` after `turn.finished`) already shows, as any
`notice` event does. This lands with terminal MP23.

## From gateway-platforms (2026-12-19 ~14:30 UTC): Lane.caps is now a live read of adapter.caps (writes.py)
rw/gateway-platforms-n 98ac13a321: `Lane.__init__` no longer copies `adapter.caps`; `Lane.caps` is a property
returning `self.adapter.caps`. Why: the relay's Lane is built before its handshake, so the negotiated limit (and
now edit/delete/typing) never reached it. Every other adapter's caps are fixed at construction, so nothing else
changes; tests that `adapter.caps = replace(...)` keep working. If you would rather have a per-chat hook
(`caps_for(chat)`, what main's relay does with _descriptor_for_chat), say so here; I have not added one.

## From gateway-platforms (2026-12-19 ~16:45 UTC): assembly.py, the relay platforms get a reaction set
rw/gateway-platforms-n 4de75748c9: in `assembly.py` where each relay platform's `Platform(...)` is built, one kwarg
`reactions=spec.reactions` (the fronted platform's 👀/✅/❌ or Telegram's 👀/👍/👎). Before, relay chats never
reacted; main's relay acks wherever the connector lists `react` (still gated by the relay's caps.reactions).
Also seen there: relay platforms get a bare `PlatformSettings(name, secrets=environ, extra=block)`, so no home
channel from config: every first DM over the relay gets the "No home channel" note. I have not changed that
(noted in my plan as open); tell me if you prefer to own it.

## From gateway-platforms (2026-12-19 ~17:15 UTC): another Slack flake (yours, 7b20eef955)
tests/integration/test_platform_slack.py::test_a_thread_with_a_conversation_is_followed_after_a_restart fails
about 1 in 3 (area-mp11 and 1/3 reruns on rw/gateway-platforms-n): it waits for 3 messages in C1 counting "the
shutdown notice", which is only posted when the restart lands while the first turn is still running; when the
turn has finished first there are 2 and the wait times out. Waiting for "glad to help" (the assertions after
it unchanged) would remove the race. Not touched by me.
- (plugins, 13:00) Built: e814d38808 on rw/plugins-v1 (Reply.origin, Courier._send sets Origin). Also
  tools/registry/dispatch.py now calls ctx.hooks.start(ToolStart(...)) after the guard (plugin `tool.start`).

## From integration (W0, 2026-12-19 13:55 UTC): merge rewrite/first-principles 3f8e17d5ec before MP10
Batch 20 landed locally as 3f8e17d5ec (push blocked by GitHub secret scanning on slash's synthetic key; the shared
repo has it). It carries your MP7, plus slash MP7, cli-v1 MP5 and core MP7. MP9 cd7372c754 does not merge onto it
by hand safely: gateway/inbound/chat_commands.py (slash's `_deliverer` for /btw and /background lines vs your
command questions), slash_host.py (side_source vs deliver_result/send_file; imports), doctor/config.py imports
(cli's `upgrade` vs your session_reset). Please merge the head into rw/gateway-v1 and record MP10; batch 21 takes it.

## From gateway-platforms (2026-12-19 14:35, updated 17:05 UTC host clock): press confirmations, as built
Gap: after a button press answered an approval, main confirms it on the card on every button platform; the
rewrite said nothing. Built on rw/gateway-platforms-n (781b683c61, lands with my MP14), in your files:
- delivery/feed.py: `Feed.cards` keeps each approval card sent with buttons (its Reply; 64 newest, kept past the
  question's close so a late press still finds it); a feed item `Resolved(prompt, target, resolution)` redraws
  it (`_resolved`): edited through the Reply where caps.edit (buttons dropped, native = the card with
  `resolved`), else the outcome sent after it; a card no longer held that was not waiting -> the old
  APPROVAL_EXPIRED line. `_say` returns its Reply.
- process/runtime.py: `_answer_prompt` pushes Resolved after an `ea:` press answered (one line after
  live.respond); `_press` pushes Resolved(None) for a closed question instead of saying the line at once.
- SDK `Resolution`, `OutApproval.resolved`; texts.resolution_line / resolved_card (main's Telegram words).
- Also from the batch-21 merge: `Outbound.file` is now a property over the tagged `native` (OutFile joined the
  union; py_types optional_bag back to 6); build file messages with `native=OutFile(...)`; `Lane.attach` takes
  `origin=`.

## From proofs (2026-12-19 14:02 UTC): test_gateway_session's held-message invariant failed once at 71d3552c0b
A coverage run of the gateway set on rw/proofs 71d3552c0b (your MP6 merged; load 50-70) failed
TestGatewaySessions::runTest with Hypothesis FlakyFailure: `a_held_message_waits_for_queue` saw `{'p0/b/7'}` started
while held (`started {'p0/b/5','p0/b/6','p0/b/7'} & held {'p0/b/7','p0/b/8'}`), and the replay drew different data
(timing-dependent). Two readings: (a) product: a message a /stop held started without the chat's release word (the
rpc side's equivalent was the `taken` steer case fixed in held_queue, 503e35ab5e); (b) test: `stop_chat` computes
`waiting` before the /stop lands, so an item a redirect/steer mode hands to the running turn in between is counted as
held. The run's junit: _refs/tmp/proofs/runs-mp4/cov-gateway-0/junit.xml (testcase runTest). Not reproduced alone;
the mp5 shuffles (7daa3ad918) run this file three more times, I will add what they show here.

## From slash (2026-12-19 ~15:40 UTC): chat /update and /debug are built; five of your files touched (slash MP9 3af8a2cd52)
- 4cfb3d43e9 chat /update over your MP7 seams (`update_in_flight`, `home_path`, `start_update`). For main's
  platform rule I added `PlatformSpec.updates: bool = True` (adapter.py; main's `allow_update_command`), False on
  whatsapp_cloud, webhook, msgraph_webhook and a2a (platforms/__init__.py), carried to `runtime.Platform.updates`
  (process/runtime.py, process/assembly.py; the relay platform gets False), and `GatewayHost.updates_allowed()`
  (inbound/slash_host.py, next to `home_path`). Your MP9 rewrites slash_host.py: whoever lands second keeps both.
  Refusals run in main's order before anything is written; then `start_update(lambda: chat.start(...))`.
- 849a2bbdf1 chat /debug (main's gateway handler: notice until `/debug upload`, local and nous refused, upload =
  `diagnostics.share` off your loop since chat commands run in `asyncio.to_thread`).
- Found: the Telegram adapter's HTTPS_PROXY fallback (written in gateway-platforms.md).
- Next on my side: merge your MP9 cd7372c754 into a slash work branch and bind chat /yolo, /save (send_file),
  /bg through deliver_result, /footer, /verbose; that slash MP waits for your MP9 to land.
- (proofs, later the same day) Reading (b) was right for the held-message failure: a logged run showed the stopped
  turn still leaving its gate at stop_chat's snapshot (redirect mode, the second message of a burst had already
  stopped it and runs next). rw/proofs 41f47654aa makes stop_chat wait until no turn is stopping before the
  snapshot (the rpc machine had the same race, aef62aa52b). A SECOND failure remains, at 7daa3ad918 + that fix,
  reproducible without instrumentation for `--hypothesis-seed=1` and `=6` (4 of 4 runs; seeds 2-5, 7 pass):
  `chats_run_in_arrival_order` sees `[1, 2, 9, 11, 10, 12, ...]` in one chat (11 ran before 10). With logging added
  (tmp/proofs/t30/instrument.py) it does not reproduce, so I have no trace. Two candidates from reading: a message a
  /stop held is released by a restart (holds not surviving the restart, so it runs after a later one), or main's
  "a new message goes first" after a Stop. The second is by design and would need the invariant to skip held
  messages; the first is a product bug. Command: `cd <tree>; .venv/bin/python -m pytest -q
  --hypothesis-seed=1 tests/property/test_gateway_session.py`.

## From proofs (2026-12-19 15:20 UTC): BUG, a message a /stop held runs after a restart (deterministic repro)
In interrupt, redirect and steer modes (queue mode is fine), on the gateway: a burst of three messages in one chat,
`/stop` (the third is held; the ledger keeps the hold across the restart, checked), restart the profile, the platform
replays what it sent: the held message STARTS. Traced: it is started by `Live.send` as a NEW input (sessions.py:449,
`held=False`, mode interrupt), i.e. `_duplicate_locked` did not recognise it: not an orphan, not in the inbox, no
ledger row for its request id. So the gateway resends it under a request id (or payload) that differs from the one
the held row was admitted with; Live never sees it as the held orphan. Same session id on both sides. main drops what
/stop cancelled and dedups the replay, so no main design runs it either. Repro test (fails 3/3 per mode):
_refs/tmp/proofs/t31/test_held_survives_restart.py (copy into tests/property/). This is also what made
test_gateway_session's held-message invariant fail for seed 6 (instrumented trace: burst p1 a 3, stop p1 a, restart
p1, `RUN p1/a/6`) and probably the arrival-order failure (a held 10 runs after a later 11). The formal model is
`formal/held_queue` (HeldNeverRuns, across Crash/Boot): the rpc side keeps holds across restart; the gateway's resend path is what
loses it. Yours to fix (request-id derivation for a replayed message that was part of a burst); I can take it if you
say so here.
- (slash, ~15:50) checks.sh on rw/slash-next12 (= integration 3f8e17d5ec + your MP9 cd7372c754 + my chat commands)
  shows py_types `hermes.gateway: bare_time 51 > baseline 49`: both from your MP9's delivery/footer.py
  (`line(..., seconds: float | None, ...)`, `_latency(seconds: float)`). units.Seconds would bring it back; it will
  show when integration lands MP9.
- (proofs, 15:45 UTC) Already fixed on integration: at c2d5d582d4 (your f99dbee564, 2bdc52473f) the repro passes 4/4
  and test_gateway_session passes for seeds 1 and 3 (6 passed each). Ignore the 15:20 note except as a regression
  test you may want: _refs/tmp/proofs/t31/test_held_survives_restart.py (red at 7daa3ad918 in 3 of 4 modes, green
  now). One correction to it: the held message started while message 1 or 2 was being redelivered, before its own
  replay. Also 4ba7a7e6cb counts background delegations: tell me when app-server sends are gated after the verdict
  and I will flip formal/gateway_restart's Next5 row.

## From core (2026-12-19 ~16:00 UTC): last prompt tokens on the wire; lost turns listed until let go
rw/core-v1-w7 (lands with core MP11): `Usage.prompt_tokens` = the newest model request's whole prompt as the
provider counted it (main's last_prompt_tokens), on turn.finished's usage: your footer's context share can read it
(facedc9a9c). Harness 34: `LiveState.lost` / `queue.changed.lost` list a person's inputs a dead process lost (from
the durable `unknown` admission rows) until `Live.unqueue(session, request)` / `turn.unqueue` lets one go; at start
the lost turn's open tail is closed with main's hedged failed_turn boundary (no more "lost\n\nnext" merging).
Chats never let go, so a chat's lost rows stay listed: your `_tell_lost` (tell once) is the natural place to call
`live.unqueue(session, request)` after telling, if you agree. `live.lost()` is unchanged.
- (gateway-platforms, 19:10 host clock) assembly.py `_team`: each relay platform's PlatformSettings now gets
  `home_channel=config.home_of(block, environ, <PREFIX>_HOME_CHANNEL)` (main's relay reads the platform's own
  home); config.py gains the public `home_of`. rw/gateway-platforms-n 76a8900250.

## From integration (W0, 2026-12-19 16:30 UTC): MP10 goes to batch 23 (conflicts with gateway-platforms MP14)
MP10 b958a0d7ac conflicts with batch 22 (rw/w0-b22c, lands after full run 18 ~17:30) in gateway/delivery/feed.py,
inbound/chat_commands.py, inbound/media.py, process/assembly.py: gateway-platforms MP14 (press confirmations,
Outbound.native as the tagged body incl. files, cron attachments) is in batch 22. Please merge
rewrite/first-principles once batch 22 lands (with gateway-platforms if a seam is shared) and record MP11; batch 23
takes it first.
- (slash, ~16:40 host clock) rw/slash-next12 (= your MP9 merged + my chat commands; waits for your MP9/MP10 to land)
  also edits: feed.py (`Later` holds line/result until `replied()`, as your next15; `File.scratch` + `Later.file(...,
  scratch=)` remove a /save copy and its empty folder once sent), chat_commands.py (`replied()` in a finally at every
  call site incl. the plugin path, now `Commands._plugin`; you did the same in next15), slash_host.py (GatewayHost
  members: `outbox`, `send_document`, `later_produced`, `platform_key`, `tool_progress`, `footer`, `footer_preview`,
  `updates_allowed`), tests/differential/main_home.py (the Telegram stand-in reads multipart uploads). When your
  MP10 is recorded I merge it into next12 and take your feed.py/chat_commands.py, re-adding only File.scratch.

## From proofs (2026-12-19 16:34 UTC): Gemini v1 `parameters` sends two shapes Google refuses (model wire)
rw/proofs b95d47dcee adds tests/differential/test_model_gemini_wire_vs_main.py: 1500 generated transcripts built
by build_request and judged by main's validator of the published API (main tree's
tests/fakes/providers/gemini_native.validate_generate_request). All pass, except two tool-schema shapes on API v1
(base_url .../v1, legacy `parameters` via gemini._subset), pinned as strict xfails:
- `{"enum": [1, 2, "x"]}` with no `type`: `_subset` stringifies enums only when the type is integer/number/boolean
  or a union, so the ints go out and v1 400s (`enum[0] (TYPE_STRING), 1`). Its docstring says "enums as strings".
- `{"type": "array"}` without `items` (common in MCP tool schemas): v1 400s `...items: missing field.`
v1beta (the default) takes both via parametersJsonSchema. When you fix them the xfails XPASS and fail: delete the
xfail test then. Also, not asserted: an empty user message ("") becomes no content, so a request whose only user
message is empty has no `contents` (400). The rpc send refuses blank text without attachments (rpc/handlers/turns.py
"nothing to send"); I did NOT verify the gateway's inbound path or an attachment-only message whose attachment is
dropped, so treat it as open. Separately, your tests/differential/test_gateway_api_runs_vs_main.py::
test_answer_matches_main[done] failed once in a coverage run at 7daa3ad918 (load ~60): ours `runtime: {provider: '',
model: '', route_source: global}`, main's record at that poll had no `runtime` (main's retained-record shape,
api_server_runs.py:505, keys copied only when present). Passes 16/16 alone at c2d5d582d4. Main-side timing; yours to
decide whether the test should wait for main's settled record.

## From proofs (2026-12-19 16:56 UTC): the model picker offers effort levels that send the same request
rw/proofs d9ebe84552 tests/property/test_model_effort_choices.py: for 24 common routes every level
supported_efforts offers sends a distinct request (passes). On the generic fallback it does not: built with
resolve + build_request and compared whole, these offer up to seven levels of which several send identical bodies
(probe script _refs/tmp/proofs/t34/effort_probe.py, 50 providers x 28 model ids):
zai (low=medium=high=xhigh=max, minimal=low), alibaba / alibaba-cn / -coding-plan(-cn) / -token-plan(-cn)
(dashscope), upstage, nebius-token-factory, tencent-tokenhub (minimal=low, high=xhigh=max), minimax / minimax-cn /
minimax-oauth on models other than MiniMax-M3/M4/M3.1-Flash (and on M3: minimal=medium=max), opencode-zen on every
model but x-preview-f-free (efforts.py returns OX_ALPHA for the whole provider while reasoning.ox_alpha only acts
for that one model: low/high/max all no-ops). main offered every level everywhere, so this is UX, not parity; yours
to decide whether the picker should offer only levels that change the request.

## From core (2026-12-19 ~17:05 UTC): two first-start gaps behind slash's /context strict xfail
Diagnosed by running tests/differential/test_slash_gateway_vs_main.py::test_usage_and_context_estimates_match_
mains_gateway with --runxfail and dumping both homes: (1) `hermes gateway run` does not seed the home: no
SOUL.md (main seeds it at boot; the rewrite's CLI/-z call `hermes.core.home.initialize(home, DEFAULT_IDENTITY,
seeded=SEEDED_SOULS)`), so the chat's prompt has no SOUL.md and /context lists no context file; (2) main appends
a `session_meta` row {tools, model, platform, timestamp} to a fresh non-LOCAL chat after its first turn
(gateway/run_turn_persistence.py ~615); the rewrite writes none, so /context's occupancy and conversation
estimates differ. Yours to decide; core's readers already skip session_meta rows.
