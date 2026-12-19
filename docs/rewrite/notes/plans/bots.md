# Plan: bots (Bot Mode, group chats, rooms, relay, message_agent across layers)

Worker `bots`. Worktree `/home/dev/workspaces/_refs/wt2/desktop-v1-bots`, branch `rw/desktop-v1-bots`, wrapper
`/home/dev/workspaces/_refs/wt2/desktop-v1-bots.sh`. Scratch `/home/dev/workspaces/_refs/tmp/bots/`.
Brief: `briefs/WORKER-v1.md` + kickoff (lead, 2026-12-13 ~23:45): "the advanced bot features: def need this in."
A fresh agent resumes from this file plus `git log rw/desktop-v1-bots`.

## Progress board (updated each slice; 2026-12-19 15:30 UTC)
- Merge points    [########--] MP1+MP2 (batch 10), 37926acb63 + 18e3a7c715 (batch 20) landed. CANDIDATE 38ac4779b3
                               (slices 2, 3, 4 + clock fence + Retry = main) evidence running (top entry). Next MP:
                               slice 7 (a) + groups.changed (301f1baad2..c38553ae52).
- Slice 1 controls [##########] + groups.changed push c38553ae52 (replays tmp/bots/replays-changed.txt)
- Slice 2 roles    [##########] sections + role edit; Electron test 'an agent's role is edited from its page'
- Slice 3 replicate [##########] differential 8 seeds, e2e, formal/room_authority
- Slice 4 seats    [#########-] + Retry = main 327a3dc275 (38ac4779b3). Left: cross-connection roster rows
- Slice 5 message_agent [##########] landed
- Slice 6 relay    [##########] landed
- Slice 7 display  [########--] (a) display.installPlan/install/installLog + pane (301f1baad2, 9f3f3cd6f1; replays 6/6
                               red tmp/bots/replays-s7.txt). (b) Screen in a sandbox and (c) switchSandboxImage: not
                               built, plain refusal + REASONS rows (operator to decide). No Electron test (host has Xvfb).
- Wire ops (main 47) [#########-] ~44 of 47 (display.install* built; display.observe, switchSandboxImage, cli.exec not)

## Merge points (newest first)

- 2026-12-19 16:40 MP CANDIDATE 48cd53c2c3 (supersedes 38ac4779b3; everything since the merge 068a1bfac9: clock
  fence, stop() reap, Retry = main 327a3dc275 incl. lost runs and away members, rpc_transports test shapes, slice 7
  (a) Screen install backend + pane + store, groups.changed push incl. cron posts, member runs after restart =
  main's 'cancelled', e2e file-test columns, REASONS rows). Evidence running in wt2/bots-mp: tmp/bots/mp-all4.sh
  48cd53c2c3 -> mp-all5.out (area-all2 (36 files) + checks, replay4..7, shuffled x3 (shuffle/s9-*), coverage cov7,
  desktop + tui + tern tests, build, bots Electron file, app.test.ts). Already at the head in the worktree:
  checks.sh clean, no rows (checks-wt-head.txt); just desktop test 694/0; tern 25/0; bots Electron 19/19 + the
  new push test; slice 7 shuffled x3 clean (s8), install.py branch coverage 92% (cov8). Known: TUI clarify-number
  and browser_exec persistent-browser fail at the base c2d5d582d4 too; app.test 2 load timeouts pass alone.
  When mp-all5.out ends green: record MERGE POINT 48cd53c2c3 (full suite = integration's batch, LEAD-1219 item 11).

- 2026-12-19 15:05 MP CANDIDATE 38ac4779b3 = 068a1bfac9 (merge) + 02955dc71f (clock-step fence: RoomGrants.revoke
  fences max(now, issued_at), new grants dated after the fence; REASONS row) + b93c43d090 (API differentials' stop()
  ends every process on the gateway's home: main's pm worker) + 38ac4779b3 (Retry of a held peer turn = main 327a3dc275:
  reopen the same attempt after the member's gateway answers; closed key -> discarded; REASONS row updated).
  Retry replays 4/4 red in the worktree (tmp/bots/replays-retry.txt). Evidence running in wt2/bots-mp:
  tmp/bots/mp-all2.sh 38ac4779b3 -> mp-all3.out (area + checks, replay4 + replay5, shuffled x3, coverage, desktop
  tests, build, bots Electron file, app.test.ts). Record the MERGE POINT when it is green.
- 2026-12-19 14:35 round 5 start. Integration c2d5d582d4 merged = 068a1bfac9 (conflicts: store/rooms.py takes
  integration's InstallId/MemberId; HostedSeat carries them; contract.ts regenerated, tern bundle rebuilt). Full
  suites are integration-only now (LEAD-1219 item 11): the waiter pid 2480305 / full-mp7 died with the 14:10 stop,
  nothing queued. A merge point is recorded on checks.sh + area + replays + shuffled x3 + desktop evidence; the
  integration batch run is its full suite. The desktop evidence must be redone (desktop-v1 MP9 came in).
  Shuffled-run flake (test_main_verifies_the_grant_catalog...): CAUSE STILL UNKNOWN. Found on the way: this host's
  wall clock steps back ~0.7 s about every 30 s under load (largest seen -0.735 s, tmp/bots/clock/steps.log), and a
  revoke made right after such a step fenced only up to its clock, below the presented grant's issued_at, so a
  re-invitation made the revoked grant live again (main's writer has the same hole). That store hole is closed
  (02955dc71f, test_room_grants_vs_main.py::test_a_revoked_grant_stays_fenced_when_the_clock_stepped_back, red
  before). It does NOT explain the e2e flake: a main subprocess (> 1 s) runs between mint and revoke there. The
  673488f80d diagnostic names the fence/reservation rows and clock on the next red.

- 2026-12-19 13:05 MP CANDIDATE 1cf1686bb9 (slices 2, 3, 4 d1-d4 + e; NOT a merge point yet: shuffled bar open, one
  test red under load and one leftover main process, see below; full suite queued). Bots Electron file 19/19 at 1cf1686bb9 from the worktree build (e2e-wt.log, 13:00). = c3f9e235ca +
  66c5a5d3cf (Agents switched off in the Market hides group chats and stops the relay loop; Electron test) +
  1cf1686bb9 (REASONS relay row). Desktop-only after a35408e4d7, so the Python evidence below carries; checks.sh
  at 1cf1686bb9 rc=0, rows 45/15/9 only (checks-1cf1686bb9.txt). Full suite waiter (pid 2480305) on wt2/bots-mp2,
  moved to 1cf1686bb9 before its slot.
  History of the candidate: 10:45 a35408e4d7 (slices 2, 3, 4 d1-d4 + e), FULL SUITE QUEUED (wt2/bots-mp2 at a35408e4d7,
  waiter pid 2480305 -> tmp/bots/full-mp7; 8 waiters ahead, so LEAD-1215 item 1 applies). 30157b50b3 was dropped as
  a candidate: 5b1d681b95 committed a property test that failed typecheck (fixed in a35408e4d7). = 18e3a7c715 + 064961a6fa..b34cd69bf9 (peer seat, register,
  peer turns, Discard/Disband/owed revokes, desktop member ids + invite flow) + 3cccc4aeb6 (slice 2 Electron) +
  72b54337be/0c1b0c1458 (slice 3) + 4f97afcf04 (integration 25c222ef28 merged: tern bundle and contract regenerated)
  + 89a051bfa4 (HostedSeat: store bare_id back to the lowered 78) + 7bac11f9b5/859b895492 (formal/room_authority)
  + e2f0d472cf (review: peer failures hold, revokes off the driver path, Retry/Stop close the earlier attempt,
  promote never takes another owner's key, agent-groups local-only) + 5b1d681b95 (groups.read peers, desktop renewal
  with main's lifetimes and Retry rows) + d756c8eff9 (3 REASONS rows) + 30157b50b3 (a turn + approval on main's
  gateway as member: differential green) + a35408e4d7 (Start again without, away = unavailable, Electron test).
  Evidence in wt2/bots-mp (tmp/bots/mp-all.sh -> mp-all.out): area + checks, replays (replays-s4d.txt: 8 slice 4
  + 5 slice 3; 2bca97130a's mutation fixed to `pass` so it no longer reads a syntax error as red), shuffled x3
  (shuffle/s7-*), branch coverage of peer_client/peer_seats/peer_turns/room_links/room_replicas (cov7/report.txt),
  desktop tests, bots Electron file (e2e-mp.log). Results appended below when done.
  + c3f9e235ca (peer row split into group-peer-state.tsx: group-page.tsx was 828 lines, filesOver800 1 > 0; a move
  only). FINAL CANDIDATE c3f9e235ca: checks.sh rc=0, just types rows 45/15/9 = the integration head's only
  (tmp/bots/checks-c3f9e235ca.txt); full suite waiter on wt2/bots-mp2 moved to c3f9e235ca before its slot.
  At a35408e4d7 (wt2/bots-mp): area 31 files rc=0 (area-a35408e4d7.log); replays 13/13 red, each on its own
  assertion (replays-s4d.txt: f319fa6419 route identity, b0ab988067 peer approval, 8eb5ea845a owed revoke,
  2bca97130a in-flight grant, b97ac0415f files, endpoint pin, Retry closes first, reauth route, 5802a9b454
  snapshot rewind, e730 epoch/gap/conflict/idempotent demote); tree clean after. Bots Electron file 18/18
  (e2e-mp.log, 12:28). Desktop: just desktop test 670/0, renderer property 433/0 (desktop-test-wt2.log; mp-all's
  second bun run ran from the repo root, so its 71 "fails" are the terminal app's tests in the wrong dir: ignore).
  Branch coverage (cov7/report.txt, from the worktree venv, gateways included via a .pth-free sitecustomize and
  `include` paths): peer_client 82, peer_seats 75, peer_turns 76, room_links 80, room_replicas 87, total 80 (>= 75).
  (rc with `source_pkgs` made every gateway crash parsing config.yaml: coverage's find_spec imports
  hermes.gateway.bots early, and core/config/yaml.py's _construct then got a tuple as a node. Import-order
  fragility in core config, not mine; noted for core.)
  SHUFFLED x3: seed 11 pass; seeds 22 and 33 FAIL test_main_verifies_the_grant_catalog_and_seat_this_gateway_minted
  (main reads our revoked grant as current False, revoked False: the reservation's revoke landed, the fence row did
  not match), also failed once in the coverage run; passes alone x7, with coverage alone x3, and replaying seed 22's
  exact order up to it. Load-dependent, cause unknown (suspects: the fence's revoked_before vs the grant's
  issued_at under a WSL clock step; main's first read running ROOMS_STEP on the rewrite-created shared-state.db
  while our gateway holds it). Seed 33 also: main's pm worker from test_room_member_turns_vs_main left running at
  teardown under load. So the shuffled bar is NOT met: open item 0 below.
  13:40 follow-up: the assertion now names the fence/reservation rows, clock and claims on failure (673488f80d).
  The reproducing set (grants e2e + store_groups + the room differentials, -x) looped 3x at 18e3a7c715 (bots-mp)
  and 3x at 673488f80d (worktree), side by side: all 6 green (tmp/bots/flake-old.out, flake-new.out). Not yet
  shown to predate this slice; the next red run will say which case it is.
  After the candidate: b97d5c6c35 (REASONS: main's Retry of a deferred peer turn replays the same generation;
  ours closes and starts the next) and 673488f80d (diagnostic message only).

- 2026-12-19 08:50 round 4 start (after the 15-12 usage stop + 19-12 reboot): worktree clean at 18e3a7c715,
  integration unmoved (d2b7a2f0f0, merged). MP 18e3a7c715 re-validated with the new checks.sh (just types added,
  LEAD-1219 item 3): area 29 files rc=0, checks rc=0; type rows 45/15/9 = the integration head's (desktop-v1's and
  panels' rows, none mine) (tmp/bots/area-mp-18e3-r2.out, checks-18e3a7c715.txt). Full suite: both slots busy.
  Answered gateway-platforms: platforms/relay.py is theirs.

- 2026-12-15 04:10 MERGE POINT (slice 4 c1-c3: the member side of RoomLink) = 18e3a7c715, FULL SUITE PENDING
  (LEAD-1215 item 1; the integration batch's run is the evidence). = MP 37926acb63 + integration d2b7a2f0f0 merged
  (5565be504a; conflicts: gateway/api/openai.py kept both the Jobs/Items and room-member routes; contract.ts
  regenerated; tern bundle rebuilt) + f5e0770404 (grant routes) + 78205bd94a (member turns under a grant) +
  97386d0740/18e3a7c715 (groups.roomLink, groups.peer.invite/revoke).
  At 18e3a7c715 in the frozen tree wt2/bots-mp: checks.sh clean, nothing rose (tmp/bots/checks-18e3a7c715.txt);
  bots area suites 29 files, 181 passed, 0 skipped, rc=0 (tmp/bots/area-18e3a7c715.log, with main.env: the
  differentials ran). The merge alone (5565be504a): area 27 files rc=0; checks showed the slice's own rows (broad_except, bare_path, 2 boundaries), fixed in 97386d0740.
  New proof: tests/differential/test_room_member_turns_vs_main.py 24/24 equal (main's own home client drives main's
  and our real gateways); replays 5/5 red (tmp/bots/replays-c2.txt: adf8ecd5d4 a closed key starts the turn, room
  approvals widened to session/always, the API key sees a seat's runs, a revoked grant dispatches, any idempotency
  key admits); tests/e2e/test_room_member_grants_gateway.py 6/6 (lend, take back, refusals over RPC).
  A user can now: lend an agent on this computer to a group chat hosted on another install (its gateway mints the
  grant, runs the member's turns, asks its approvals once/deny, and takes the seat back); main's home seats it.
  Not yet: this install as the HOME of such a group (slice 4 d) and the desktop flow (4 e).
  Bar (slice 4 c, the four slice 4 files, frozen tree): shuffled seeds 11/22/33: 37/37, 37/37, 37 pass + 1 teardown
  ERROR naming main's pm worker pid 2389282 in D state on request_wait_answer (the host FUSE/sync(2) hang,
  LEAD-1215 item 11, not this slice); 0 threads left; no gateway of mine left (tmp/bots/shuffle/s4-*). Branch
  coverage: grants.py 79% (in-process differentials). room_members.py / api/runs.py run only inside real gateway
  subprocesses; coverage's subprocess patch did not record them (and under it the rewrite gateway's YAML read
  failed: AttributeError 'tuple' has no 'value' in core/config/yaml.py _construct, tmp/bots/cov4; only under the
  coverage tracer, not seen in any normal run; NOT investigated) -- their proof is the 24-case differential + 5
  replays + 6 e2e.
- 2026-12-15 00:50 MERGE POINT (slice 6b, desktop relay loop + slice 4 foundations) = 37926acb63, FULL SUITE PENDING
  (LEAD-1215 item 1: my waiter sat 4.5 h without a slot; the integration batch's full run is the evidence).
  = 6df372e23b + integration b7ff34b396 merged (old TUI files deleted upstream; the new TUI already ignores
  bot_relay.outbox.pending; contract.ts regenerated; tern bundle rebuilt, build.ts --check clean).
  At 37926acb63: checks.sh rc=0, ty/ruff/boundaries/patterns clean, slop 0 rose, type rows 0, just
  typecheck/lint/fmt-check 0 (tmp/bots/checks-37926acb63.txt); bots area suites 27 files rc=0
  (tmp/bots/area-37926acb63.log, now incl. the two grants differentials); just desktop test 646/0 at f5e0770404
  (tmp/bots/desktop-unit-f5e07.log; no desktop file differs from 37926acb63). Carried from 6df372e23b (no bots file
  changed by the merge): bots Electron file 15/15, relay property 12/12, replays 8/8 red, shuffled x3 clean.
  A user can now: message an agent on another saved machine from Bot Chat and be woken with its answer.
  Optional ride-along (test only, no source): 827c21bfaa main takes over a shared-state.db the rewrite created.
- 2026-12-15 00:15 session start (round 3): stopped my stale full-suite waiter (pid 2471198; its tree lacked
  4e7a7c249d, the sync(2) hang); merged integration b7ff34b396.
- 2026-12-14 20:15 MP CANDIDATE (slice 6b) = 6df372e23b, wt2/bots-mp re-pointed and rebuilt (the detached full-suite
  waiter, tmp/bots/full-mp6b.sh -> full-mp6b.out, runs there when it gets a slot; ~10 workers queued). At 6df372e23b:
  checks.sh clean (tmp/bots/checks-mp-6df372e23b.txt); bots Electron file 15/15 (tmp/bots/e2e-mp6b.log, 20:14);
  relay property tests 12/12. gateways.e2e at bb2aa926c8 (same relay except the single-machine skip): 106 pass,
  4 fail = flows.e2e scroll/paging tests imported into that file, which fail at the base 87288d4c0f too under the
  host's load (base 1/4, candidate 2/4 on reruns; tmp/bots/e2e-flows-*.log). Everything else as listed below.
  ONLY PENDING: the full suite. Report it as a candidate, not a merge point, until that run is read.
- 2026-12-14 19:50 candidate MOVES to bb2aa926c8 (wt2/bots-mp re-pointed and rebuilt; the queued full-suite waiter
  runs there): + connections.dial answers the main window only, relay peers run no /health probe, REASONS rows for
  the relay loop, + slice 4 foundation modules (grants.py, room_grants.py: unwired, differential-tested).
  At bb2aa926c8 in wt2/bots-mp: checks.sh clean (tmp/bots/checks-mp-bb2aa926c8.txt); desktop property+integration
  645/0, src property 408/0; test_rpc_contract + test_rpc_settings green. Running: bots + gateways Electron files
  (tmp/bots/e2e-mp6b.log). SSH note: main's relay also dials undialed SSH sources (electron/main.ts SSH seed
  routes), so ours matches.
- 2026-12-14 19:15 MP CANDIDATE (slice 6b, desktop relay loop) df7b67ddab, frozen in wt2/bots-mp (detached).
  = integration 87288d4c0f + 7d134e06a2..df7b67ddab. A user can now: message an agent on another saved machine
  from Bot Chat (message_agent target on another connection) and be woken with its answer, through the desktop.
  At this SHA: checks.sh clean after 30f569d63e (tern exhaustive switch + bundle rebuilt); just desktop test
  645/0 + src property 408/0; just tui test 231/0; tern 25/0 + build --check; area Python suites 25 files rc=0
  (tmp/bots/area-30f569d63e.log); bots Electron whole file 15/15 incl. the new two-install relay test
  (tmp/bots/e2e-wt.log, 19:12); replays 8/8 red (tmp/bots/replays-s6b.txt); bun shuffled x3 clean
  (shuffle/s6b-bun.txt); coverage (bun, lines): relay.ts 97, relay-rules.ts 91 (bun reports no branches).
  Python area shuffled x3 (seeds 11/22/33, 25 files): pass, 0 threads, no process of mine left (shuffle/s6b.out;
  its "left: 3" are other workers' fake providers). PENDING: full suite only. Waiter detached 19:36 (setsid,
  tmp/bots/full-mp6b.sh -> full-mp6b.out, results tmp/bots/full-mp6b); ~10 workers queued for 2 slots. Base
  failures to expect (full-mp1b.out): vault, version, setup differential x5, TUI metrics, kanban, approval-detect
  timing. Lead: land on the other gates if the slot does not come.
- 2026-12-14 18:20 LANDED: 16ed7f29c8 in integration 16912e0521 (batch 10). Branch fast-forwarded to 87288d4c0f.
  The candidate's full suite finally ran (tmp/bots/full-mp1b.out): 10 failed, 6040 passed; none in my area (vault,
  version, setup differential x5, TUI metrics, kanban, approval-detect timing). Next merge point: slice 6b below.
- 2026-12-14 ~10:20 FROZEN CANDIDATE 16ed7f29c8 (wt2/bots-mp and wt2/bots-mp2 both here; nothing else moves them).
  = integration 01cb94757f merged + slices 1/1b/5a/5b/5c + slice 6a (relay backend) + gateway-v1's launch rescan fix
  (cherry-picked 7256f46de3/5bb8c21c94). At this SHA: checks.sh clean, no rows (tmp/bots/checks-mp3.txt); area
  suites 144 passed, 25 files, from the frozen tree (tmp/bots/area-mp3.log); relay replays 6/6 red
  (tmp/bots/replays-s6.txt); slice 6 shuffled x3 clean (before the last two commits). Bots Electron whole file
  14/14 at this SHA (10:56, tmp/bots/e2e-mp2.log). ONLY PENDING: the full suite. It has been queued since 08:55
  and has not had a slot (flock is not FIFO: workers who queued later got slots at 09:28, 10:08 and 10:26). The
  waiter is pid 10992 and writes to tmp/bots/full-mp1b. Lead: land on the other gates, or give this run a slot.
- 2026-12-14 09:45 candidate moves to ecf59d9016 (+ bot_mode.envelope_ttl_seconds read at each drain, e2e 3/3).
  Area suites at the merge 140 green (tmp/bots/area-merge2.log). wt2/bots-mp at ecf59d9016 for the queued full
  suite; bots Electron file running at ffc7e9185c (wt2/bots-mp2; ecf59d9016 changes no desktop file).
  plugins' b2a15d72cd copy of my relay edits checked: older than mine (Sender.relay/taken), nothing to take.
- 2026-12-14 09:40 MP CANDIDATE ffc7e9185c = f65f7ca306 + integration 01cb94757f merged (096934b377; conflicts: engine/
  assembly/tool context carry both completions and bot_door; contract.ts regenerated) + ffc7e9185c (slop late_import
  hoist). checks.sh at the merge: clean after ffc7e9185c (tmp/bots/checks-merge2.txt showed the one late_import).
  wt2/bots-mp and wt2/bots-mp2 at ffc7e9185c. Running: area suites (tmp/bots/area-merge2.log), bots Electron whole
  file (tmp/bots/e2e-mp2.log). Full suite: waiter pid 10992 still queued (slots: gateway-v1-hooks, shipping).
- 2026-12-14 09:30 MP CANDIDATE f65f7ca306 = 0b619a41d5 + relay tests only (c3349a95ad, f65f7ca306); wt2/bots-mp moved
  there (full suite still queued, slot not started). Bots Electron whole file 14/14 at 0b619a41d5
  (tmp/bots/e2e-mp2.log, 09:33; the teammate-waits test green after 0b619a41d5). Slice 6a bar: replays 6/6 red
  (tmp/bots/replays-s6.txt: #103731 re-stamp, 35ea64a2fc own folder, #111021 claimed replay, first reply stands,
  exact id beats title slug (needed an explicit case, added f65f7ca306), one admission per id); branch coverage
  relay.py 96, relayed.py 90, handlers/bots.py 75, terms 100 (91% total, tmp/bots/cov6.log); shuffled seeds
  11/22/33 pass, 0 threads, no process of mine left (tmp/bots/shuffle/s6-*).
- 2026-12-14 09:20 MP1+MP2 CANDIDATE 0b619a41d5 (one candidate now: MP1 cb4c7a31ac never got a full-suite slot, so
  the queued run covers both). wt2/bots-mp moved to 0b619a41d5 before its slot (waiter pid 10992 ->
  tmp/bots/full-mp1b). checks.sh at 0b619a41d5 clean, no base rows (tmp/bots/checks-mp2.txt). Area suites 135
  green (22 files). Relay e2e 2/2, relay differential 2/2. Bots Electron whole file running on wt2/bots-mp2 at
  0b619a41d5 (tmp/bots/e2e-mp2.log). Includes gateway-v1's 7256f46de3+5bb8c21c94 (cherry-picked).
- 2026-12-14 09:00 resumed after the 08:21 power loss. At cb4c7a31ac (wt2/bots-mp): bots E2E whole file 13/13
  (tmp/bots/e2e-mp.log, 08:10), checks.sh clean (tmp/bots/checks-mp1f.txt). Full suite died at 08:21 (one shard of
  six had finished: 3 failed + 5 errors, tmp/bots/full-mp1-died-shard5.txt); requeued 08:55 -> tmp/bots/full-mp1b.
  Worktree head 959102b867 = wip(power-checkpoint) of slice 6 backend (relay.py etc.): verified and completed.
- 09:10 slice 6a (relay backend) on rw/desktop-v1-bots: 1807218bdb bot_relay.* doors + target deliver, 9608ae7a82
  differential vs main's bots/relay.py (roster/resolve/forms/stamp/drain; green), 01b316f2c1 wake = main's reply
  waiter text + tests/e2e/test_bot_relay_gateway.py (two real installs, test plays the desktop; green 2/2).
  MP2 teammate-waits Electron test failed twice at adf28648a8 (tmp/bots/e2e-mp2.log): the desktop backend dies
  ~30 s after start on a 2-profile home = gateway-v1's launch-profile re-scan bug, fixed on rw/gateway-v1-next
  7256f46de3 + 5bb8c21c94; cherry-picked (-x) as 4466335659, 0d4d4cfdd3. MP2 candidate moves to the head.
- 2026-12-14 07:35 resumed after reboot: integration ce4cc541d0 merged (cb4c7a31ac; contract.ts regenerated). wt2/bots-mp
  moved to cb4c7a31ac; full suite (slot 2, tmp/bots/full-mp1), checks.sh (tmp/bots/checks-mp1f.txt) and bots E2E
  whole file (tmp/bots/e2e-mp.log) started there. MP1 candidate = cb4c7a31ac once those are green.
- MP1 CANDIDATE ab9c54fd40 (was aa12177c3c; + d67906b490 documents to members, f8123ee4a3, ab9c54fd40; integration
  2399f1111a merged; checks.sh at f8123ee4a3 + slop at ab9c54fd40: base rows only, tmp/bots/checks-mp1e.txt): slice 1 + 1b (held turns Retry/Discard/Stop,
  live activity + approvals once|deny, group files) and slice 5a/5b (message_agent through the gateway door,
  wakes, fan-out, chain gate), with the message_agent seam cherry-picked from rw/plugins-v1.
  Frozen tree wt2/bots-mp (detached at aa12177c3c). checks.sh: clean except the base's 2 slop rows
  (tmp/bots/checks-mp1d.txt). Area suites green with main.env (group + bots + differentials). Replays: slice 1
  5/5 red (tmp/bots/replays.txt), slice 5 5/5 red (tmp/bots/replays-s5.txt). Shuffled area runs (slice 1 set):
  seeds 11/22/33 pass, 0 threads (tmp/bots/shuffle). Area branch coverage 82% (slice 1 set).
  Pending: full suite (queued since 22:5x, tmp/bots/full-mp1), bots E2E whole file (tmp/bots/e2e-mp.log; the
  first run of the 3 new tests failed: Send was no longer the composer's first button, fixed 6fe4fb2ecc).

## Ownership (agreed in other checklists, 2026-12-14)
Mine across layers: bots, rooms (group chats), relay (bot relay between desktops), message_agent and its delivery.
- desktop-v1 keeps everything else in apps/desktop; shared desktop files: see "Shared files" below.
- plugins-v1 keeps everything else; its message_agent commits on rw/plugins-v1 (src/hermes/tools/bots/*,
  tests/{differential,e2e}/*message_agent*, *bot_roster*) become mine once landed; I build on them.
- gateway-v1 keeps everything else; room-member grants (/v1/room-members/*), the grant store and
  gateway/bots/* are mine.

## Shared files
- apps/desktop/src/composer/portal-composer.tsx: one line, `<TeammateWaits>` above the QueuePanel (01876ea07a).

## Task (from the kickoff)
- [ ] Design the room and member model once: typed values with lifecycles (room, members, roles, seats, relay,
      message delivery and receipt), on the typed wire.
- [ ] Desktop Bot Mode and group chats at main's depth: sections, remote seats, role changes, single-gateway
      controls, replication with promote/demote, relay. main 47 wire methods in group hermes-bots
      (contracts/desktop/operations.tsv), the rewrite 13 + display 10.
- [ ] Backend room model and grant store (main gateway/hosted_room*.py, tui_gateway/hosted_room*.py,
      session_group_*.py, methods_groups*.py, methods_bot_relay.py).
- [ ] Bot Mode message_agent: fan-out, wait-reply, chain gate, receipts (main tools/message_agent_tool.py,
      bots/*.py 3.3k, agent/bot_chain.py, gateway/bot_loop_guard.py).
- [ ] Desktop UI on main's Portal markup and libraries (main apps/desktop/src/plugins/hermes-bots/*).
- [ ] Proof: differential vs main where observable; Electron E2E for UI; property tests for delivery order and
      the chain gate; edge cases mined from contracts/desktop/FIXES.md (483 bot fixes) and git log -S.
- [ ] Merge point per green slice.

## Baseline
- checks.sh at 70dbfef6fe (tmp/bots/checks-base-70dbfef6fe.txt): ty/ruff/boundaries/patterns clean, slop 2 rows
  over (hermes.plugins module_state 2>0, hermes.tools module_state 5>0: base, not mine), type rows 0, just
  typecheck/lint/fmt-check 0.

## Decisions (2026-12-14)
- Storage: rooms stay in the hosting profile's state.db on main's tables (hosted_rooms, hosted_room_events,
  state_meta owner/queue keys), as the rewrite already does (gateway-bots capture c2: main's cron room post lands in
  the profile state.db). main's shared-state.db placement + hand-off is not reproduced; recorded as a REASONS row
  when the slice touching it lands.
- One model: extend store/rooms.py (split it as it grows: rooms.py core/log, room_turns.py driver plan,
  room_seats.py members/targets), no second model. Targets of change: `Group.local: bool` -> a typed seat target
  (`LocalSeat(profile)` | `RemoteSeat(url, target_install, target_profile, grant)`), `roster()` writing only local
  targets, `GroupEvent.kind: str` -> a closed Literal of main's kinds, the "needs a gateway with peer support"
  refusals.
- Peer protocol (remote seats): byte-compatible with main (grant token format, RoomLink HTTP routes and catalog,
  /v1/room-members/*), because a seat's grant is signed by the target install and survives the upgrade of either
  side; main under b.sh is the peer in the differential.
- "Role changes" (RELEASE row) = a bot's role: `title`/description in its hermes-bots metadata ("**Role:**" in
  main's soul.ts composeSoul, edit-profile-dialog) and the group lead role (canonical-group-lead.tsx). Both checked;
  promote/demote is "replication", a separate item.
- Sections: already built (profiles/section-model.ts, shell/portal/agent-sections.tsx, e2e "organize agents in
  sections"); verify against main's user-sections.ts fixes, do not rebuild.

## Capability table: main's hermes-bots group (47 ops) -> rewrite
| main op(s) | rewrite | status |
|---|---|---|
| groups.list/create/rename/members.update/log/disband/send/stop | same names | built |
| groups.context | groups.configure | built |
| groups.continue | groups.resolvePause(continue) | built |
| groups.attachment.download | groups.download | built |
| groups.capabilities, groups.state | groups.capabilities (driver, seatable profiles, room link), state folded into groups.log (activity, approvals, holds) | slice 1 |
| groups.approve | groups.approve (member approval proxied to the member profile's live prompt; once/deny as main) | slice 1 |
| groups.retry, groups.discard | groups.retry / groups.discard (indeterminate member turn after a restart) | slice 1 |
| groups.attachment.upload | groups.upload (composer file for the next send) | slice 1 |
| groups.replicate, groups.replica_state, groups.promote, groups.demote | same | slice 3 |
| groups.peer.invite/revoke/register | same + /v1/room-members/* + RoomLink HTTP | slice 4 |
| bot_delivery.list | bots.deliveries | slice 5 |
| bot_relay.roster.sync/outbox.drain/deliver/reply, event bot_relay.outbox.pending | same | slice 6 |
| groups.changed (event) | groups.changed {room_ids} on the server stream | built c38553ae52 |
| display.status/start/lease.*/thumbnail, display.lease/status events, /api/display/ws | display.* (10 built) | built |
| display.install, display.install.sudo, display.install.log/done | display.installPlan / display.install {password} / display.installLog {after} | built 301f1baad2 (slice 7 a) |
| display.observe (RFB ticket for /api/display/ws) | display.frame (frames over the socket) | replaced by design (Screen owner's) |
| display.switchSandboxImage | not offered: Screen in a sandbox is not built | REASONS row, operator to decide |
| cli.exec (profile create/delete/config from the bots pane) | typed profiles.* methods | replaced by design |

## Slice 1 progress (resumed 2026-12-14 after the power cut)
- wip(power-checkpoint) 9b907c1719 verified and completed in c60fdd7224 (held turn: Retry/Discard).
- main's behaviour (read, gateway/session_hosted_controls.py + tui_gateway/hosted_room_driver.py):
  an attempt whose run ended with the gateway is `indeterminate`, then after 60 s `deferred`
  (`turn.deferred` event, reason member_unavailable, execution_generation); owning gateway offers
  Discard on indeterminate, Retry on deferred (new generation); stale generation refused; Discard of a
  local turn publishes a retained answer if the member captured one, else `turn.cancelled`; Stop
  cancels a deferred task; events have exact fields (validator `_TERMINAL_FIELDS`).
- Rewrite: held = `turn.deferred` at the current attempt; both actions at once (member is in-process,
  known not running); Retry = new member request `<task>.N`; BusyElsewhere (old process still holds the
  member conversation) holds too. Not reproduced: publishing a retained answer on Discard (the rewrite's
  ledger marks unknown before any reply is recorded as the answer; revisit if a test shows otherwise).
- Done since: desktop held card 0fd2257a3d; live activity + approvals (groups.approve, once|deny) dcb4d0dcd3,
  86ab72457e; wire-level kill/restart test 906fed5fb0. Proof so far: 5 replays red
  (tmp/bots/replays.txt: 3cde009274, ed27bcebf6, 93c7089f70, 2a519923e2, 159f771193); area branch coverage
  82% (rooms.py 91, discussion 79, gateway/bots/rooms 78; handlers/groups.py 30% from this set, the
  wire tests + e2e cover the rest); fixed a leaked fake-provider thread in test_gateway_bots_once.py.
- Slice 1b done: group files backend 338a526322 (main's tables/byte store; member's first turn on the
  message gets the files), desktop attach + journal keeps files for a retry 5b1b4f66d3.
- Slice 2 check (read): main's role change = the bot's `title` in its meta, shown as its display name
  (edit-profile-dialog.tsx saveBotMeta; composeSoul only at creation). Rewrite: profiles.update
  display_name/description; chats.ts composes **Role:** at creation. Looks at parity; e2e still to confirm.
- (old note) Slice 1b: composer attachments (groups.attachment.upload -> groups.send manifest -> member input;
  main gateway/hosted_room_attachments.py 370 + persistence 956, session_hosted_attachments.py), then
  groups.changed push (main cfe09695de; the page polls 450 ms / 3 s today), groups.capabilities (with slice 4).
- Not reproduced: Discard publishing a retained answer (main a710172509/20b3d47732): the rewrite's ledger
  has no stored result for an `unknown` input (its outcome is written with the terminal status), so there is
  no captured answer to publish; history is not trusted for it (main's own rule, _inspect_local_recovery).
- Known base issue (not mine yet): a member input `queued` by a dead process fails the turn if the
  driver reaches it before `live.recover()` adopts it (discussion._reply QUEUED -> error).

## Slices (one merge point each)
1. Single-gateway controls: approvals in member turns, Retry/Discard of an indeterminate turn, capabilities, live
   activity in groups.log, composer attachments, groups.changed push. Desktop UI + e2e.
2. Sections and roles: verify sections vs main fixes; role (title) edit; lead role.
3. Replication: replicate/replica_state/promote/demote; property tests + TLA model of epoch fencing (formal/).
4. Grant store and remote seats (peer invite/revoke/register, RoomLink, /v1/room-members/*), differential with main.
5. message_agent delivery (BotDoor in the gateway, fan-out, wait-reply, chain gate, receipts, bots.deliveries).
   Needs rw/plugins-v1's seam (tools/bots/*): landed by then, or cherry-pick only those commits.
6. Relay between desktops (bot_relay.*).
7. Bot Screen leftovers (display.install/observe/switchSandboxImage), pdf.attach.
Subsystem bar per slice: 5 fix replays, branch coverage vs 75%, 3 shuffled runs.

## From panels (2026-12-14): file boundaries
I (worker panels, plans/panels.md) write apps/desktop/src/{capabilities,messaging,onboarding,design-system}/*,
settings panels (MCP, vault, billing, pets, voice, toolsets, memory) and their rpc handlers. I do not touch
apps/desktop/src/bots/*, ipc/group.ts, main/group-journal.ts, shell/portal/agent-group.tsx or groups/rooms/relay
backends. Messaging (src/hermes/gateway/messaging.py enrichment, messaging page) is mine; bot relay is yours. Shared:
judge/fake-wire.ts append-only rows; contract.ts regenerated only.

## Slice 5 design (message_agent delivery), written 2026-12-14 while MP1 waits for its full suite and E2E
Seam cherry-picked from rw/plugins-v1 onto rw/desktop-v1-bots (-x, 9 commits, 7bf8afd6ff..367ef31ce6; tests
green with main.env: test_message_agent_offered, *_message_agent_vs_main, *_bot_roster_vs_main). When
plugins-v1 lands they merge as identical changes.
main's behaviour (read): tools/message_agent_tool.py -> bots/dm_chain.send_gated (agent/bot_chain.admit_send:
hop cap gateway.bot_loop_guard.max_hops, identical ask twice in one chain refused, a reply to the bot whose
message started this turn goes notify-only `[no reply needed]` unless bot_replies_expect_reply, a turn started
by such a message cannot message that bot back, "one reply path" refusal) -> bots/dm_delivery._dispatch ->
local: _admit_live_dm (owner = gateway, durable receipt queued/claimed/settled/failed/cancelled, target_state
working/waiting_approval/waiting_clarify/paused) then a runner waits (_wait_live_dm, 300 s windows, 30 min max)
and prints {"outcome": dm_outcome.outcome_line(...), status, reply|error|reason, delivery_id}; that output is the
sender's wake (terminal notify_on_complete). Fan-out (dm_coordination.fan_out): one runner joins all targets,
lead line combined_summary. Acks: {status, delivery_id, to, detail "Durably queued for the live Bot Chat
owner. Do NOT wait or resend; finish your turn.", target_state?}; notify-only ack detail _NOTIFY_ONLY_DETAIL.
Rewrite plan:
- 5a gateway/bots/door.py GatewayDoor (one per Bot Chat session; AgentEngine gets a door factory from the
  gateway assembly, SessionOptions.bot_door): local route -> botchat.admit(target app, DeliveryId, text) with
  an author envelope; a receipt row in the sender profile's state.db (main's statuses); a watcher (gateway task,
  resumed at start from open receipts) settles it from the target ledger + catalog.reply_to and admits the
  wake into the sender's Bot Chat as a notice turn carrying main's outcome JSON. Peer routes refuse plainly
  until slice 6.
- 5b chain gate: needs a turn author on Send/Job (bot:<profile>, hops) written only by the door; port
  bot_chain rules; property tests (hop cap, dedupe, reply rule) mined from #137027/#144789/#95074.
- 5c receipts on the wire: bots.deliveries (main bot_delivery.list) + desktop "Waiting on teammates" panel
  (strings plugins.hermesBots.waiting.* already in locales); cancel (dm_coordination.cancel_own_delivery).
- 5a DONE 972be9a79a: GatewayDoor + receipts + watch; tests test_gateway_bot_door.py (5), e2e
  test_message_agent_gateway.py (real gateway round trip, green).
- 5b design (next): chain gate needs, per Bot Chat conversation, main's agent/bot_chain state (hops, sent, asks,
  no_reply_from; turn start = bot-authored delivery -> hops max(+1, envelope); a wake -> +1 if sent > hops; a person
  -> reset). Plan: the door writes an author record into the TARGET's state_meta (`hermes.bots.author.v1:<delivery>`
  = {id bot:<sender>, is_bot, hops}); the target's door reads it for its running request (`bot:` prefix = bot turn,
  `wake:` = machinery, else a person). Chain state lives on a `Chains` object per gateway profile (not module
  state: slop module_state). Gate before signing: extend BotDoor with `gate(routes, body)` (refusal, per-route
  refusals, notify-only routes, hop) called by tools/bots/message.message_agent before `sender.signature(reply)`,
  as main's send_gated(content_for). Also main's "one reply path" refusal (#95074) for a local target that
  authored this turn. Settings: gateway.bot_loop_guard (enabled, max_hops 4, bot_replies_expect_reply, cooldown
  600) via GatewayBotLoopGuardSection.parse. Property tests from #137027 / #144789 / #95074.
- 5b DONE 956a1181b2 + 78432e12e4: chain gate (gateway/bots/chain.py; door gate before signing; author
  records in the teammate's store), admission race fixed (found on the real gateway: 1 run in 4 woke the
  sender with "never reached" while the teammate had the message). Replays 5/5 red (tmp/bots/replays-s5.txt:
  #137027 hop cap, #95074 one reply path, identical-ask dedupe, the admission race, on_turn_start reset).
  Known gap: chain transitions are applied when a conversation sends (lazy), so a bot turn that sends
  nothing does not move its chain (main moves it at every turn start); only matters for a later wake turn.
  Not covered by a test: #144789 notify-only reply (a local reply to the author is refused by the one reply
  path first; it applies to peer routes, which come with slice 6).
- 5c next: bots.deliveries (receipts on the wire) + desktop "Waiting on teammates"; cancel.
- MP2 candidate after MP1 lands: 972be9a79a..78432e12e4 (+ 4040c478a8).
- (panels, 2026-12-14) Request, also in desktop-v1.md: main's Hermes Market lists Agents (Bot Mode) as a bundled
  desktop plugin with an off switch ("Ships with the app; disable here if unwanted"). If you agree to a desktop
  preference that hides Bot Mode's surfaces, I draw the Market row and switch.
- After review (2026-12-14 ~23:20): 206f7cb427 (call receipts recorded at the gate; any delivery failure cleans
  up; reused wake terminal; admitting wait bounded), 1eb1cf6065 (queued member input after a restart waited on,
  not failed; NO TEST yet: needs a member conversation busy at the kill), 685c59eb34 (groups.log reads when the
  turn cannot be planned). Open small items: a non-Bot-Chat session on a Bot Mode install must offer neither
  the tool nor the section (assert it); a held turn's card has no Stop button (main: Stop cancels a deferred
  task; backend supports it, UI to add); a held routing turn shows an empty name; notify-only author records in
  the teammate's store are never deleted (kept on purpose: the teammate's turn reads them; prune by age later);
  group upload `stage` deletes expired rows without decrementing blob ref_count or removing the blob, and
  disband leaves attachments (the 2 GB blob quota only fills): fix with a sweep.
- E2E starvation: `pgrep -fc electron` never reaches 0 on this host (other workers' waiters and a zombie match);
  the runner now counts live `electron/dist/electron` binaries and runs anyway after an hour
  (tmp/bots/e2e-mp.sh). Four to five workers run Electron at once most of the time.
- 2026-12-14 ~23:50: bots E2E whole file at aa12177c3c: 12 pass, 1 fail (file test: a member never learned of a
  text file; fixed d67906b490: documents named as main's '[Shared attachment] file: <path>' lines). Held-turn
  Retry and approval E2E green. Shuffled runs of the 14-file area on the MP tree: seeds 11/22/33 pass; seed 33
  left one fake-model request thread (the controls test's delayed answer), joined since d67906b490.
  f8123ee4a3: a non-Bot-Chat conversation with a door gets neither tool nor section.
  MP1 candidate moves to the head once the file E2E is green on it; the full suite has not had a slot yet
  (queue: 8+ workers waiting since 22:5x).

## 5c progress (2026-12-14 morning)
- 280fc2e845 backend: bots.deliveries (rpc/bot_types.py, gateway/bots/waits.py, Services.bots seam set by the gateway
  assembly; LIGHT). Failures kept a day (store/bot_deliveries FAILED prefix), notify-only receipts kept until done.
  Tests: integration test_gateway_bot_waits.py (4), differential test_bots_delivery_status_vs_main.py (grid +
  Hypothesis previews; 2 mutations red), e2e test_message_agent_gateway.py (wire: working then gone).
- 01876ea07a desktop strip (bots/teammate-waits.tsx + teammate-waits-rules.ts, property test). E2E test written
  ("the asking agent shows its teammate waiting on you"), NOT RUN yet (waits for an Electron slot).
- Not reproduced: a request whose 30 min wait ran out stays on main's strip until settled; here it goes with the wake.
- 4a3bd451ee cancel (message_agent cancel=<id>): queued withdrawn / running stopped; interrupted reads cancelled.
- 14a29eee53 disband sweep (15 min grace, main _prune; at upload and once per gateway run).
- 90140513d6 test for 1eb1cf6065 (queued member input after a stop runs after restart; red with the fix reverted).
- MP2 candidate = 972be9a79a..90140513d6 once MP1 lands (needs: area suites, checks.sh, full suite, the new
  teammate-waits Electron test).

## Slice 6 design (bot relay between connections), 2026-12-14 08:40
main: bots/relay.py (671), tui_gateway/methods_bot_relay.py, bots/dm_delivery._try_relay_delivery, desktop
plugins/hermes-bots/relay.ts (908). The desktop holds a socket to every saved connection; per (connection, profile)
gateway: roster.sync (agents of the OTHER connections), outbox.drain (claimed + claimed-unanswered replayed every
drain, oldest first, TTL 900 s -> queued_expired reply, REPLY_WAIT -> delivery_timeout), deliver on the target's
socket (admit once per id; answers the receipt: queued/claimed/settled/failed/ambiguous; desktop posts back only
settled/failed), reply on the sender (waiter wakes it). Liveness: fresh roster (600 s) without the row or online
false -> runtime_offline, nothing queued. Sender stamp re-qualified on the target (#103731).
Rewrite plan: relay state per profile in its state.db (roster, envelopes, replies under state_meta keys); message.py
resolves relay rows as main's _dispatch (qualified '@' first, then local, then relay when unresolved or self); the
door queues an envelope + a receipt (target `relay:<conn>/<profile>`), settle reads the reply; rpc
bot_relay.roster.sync/outbox.drain/deliver/reply + event bot_relay.outbox.pending through the Services.bots seam.
Deviation: a relayed turn that ends cancelled answers `failed` reason `cancelled` (main answers `cancelled`, which its
desktop never posts back, so the sender waited for delivery_timeout).
Blocked on desktop-v1 for the desktop loop: a client per saved connection (asked in desktop-v1.md "From bots" 08:30).
Storage decision (09:20, replaces the state.db line above): plain files under the SENDING profile's own home,
`<profile home>/bot_relay/{roster.json,outbox,claimed,replies}`, main's layout and main's sender folder (35ea64a2fc
"a named bot relays ... through its own folder"; dm_delivery passes sender.home; _remote_paragraph(home)). For the
default profile this is main's `<root>/bot_relay` byte for byte. Deviation: main's tui_gateway handlers read the
install root (`_relay_root`) for every profile, which strands a named bot's envelopes in its own outbox; here every
bot_relay.* handler reads the serving profile's folder. REASONS row with the slice.
Checkpoint 959102b867 verified 09:15: ruff/ty clean, area suites 131 green (tmp/bots/area-wip.log). Missing then:
bot_relay.* methods + handlers, target-side deliver (author record bot:<from_connection>/<from_profile>, #103731
re-stamp, unknown profile refusal), contract.ts, tests (wire round trip with two installs as the desktop;
differential of resolve/forms/qualify_stamp/drain vs main's bots/relay.py), gate key for relay = bot:<conn>/<profile>
(main recipient_key/_relay_row) so #144789 notify-only applies to a relayed author.

## Slice 6b design (desktop relay loop), 2026-12-14 18:40
main (apps/desktop/src/plugins/hermes-bots/relay.ts 908, relay.test.ts, git log): behaviours the fixes reveal
1. push drain (#93091): `bot_relay.outbox.pending` bursts collapse to one drain (250 ms); a push while a drain runs
   re-schedules it (drainRerun) instead of being lost. 30 s interval is a backstop only.
2. #118856 / ea3478d520: the tick opens no socket for a route that did not signal work.
3. #93594 / 9cbc6a5ac0: one retained socket per route; the non-primary local source of a remote-primary desktop is not
   a peer (no local gateway started to relay). 0731a22eb9: two profiles of one connection are not peers.
4. roster loop (60 s): each gateway gets the union of the OTHER connections' agents (label from the registry,
   bfaa0492d2); a failed fetch reuses the last good rows (#93091 item 2: absent from a fresh roster = offline);
   rows of a connection that left are dropped; one sole connection gets `agents: []` once, retried while it fails
   (2cf241210a, ee6fb0ed22, c02a269351 empty route list does not spend it); a stopped run cannot free a restarted
   run's busy flag (8dc8292883).
5. drain: claim every outbox first, then deliver per target lane (1eb771e2ff); a push mid-delivery claims now, the
   same target queues behind (b469be8cc3); envelopes stay pinned until the reply is acknowledged (e1734e7de6).
6. deliver on the TARGET profile's socket (4f75b6aae4) with from_connection = sender connection id (d3c8bacbe3,
   3db4defcc1); budget 1 620 s (10f1c30768, 544ad1aa61). Post back only settled/failed whose delivery_id matches
   and that names an admission or is refused (fe0588bedc); ambiguous retained; a thrown error with reason other
   than runtime_unavailable posts {error, reason}; no reason / runtime_unavailable retained; target connection gone
   -> post "connection 'X' is not connected to this Desktop right now". An older backend rejecting drain skipped.
Rewrite: main process `backend.peer`-like channel (connections.dial {id, profile}) + PeerBackends (no status push,
no exit toast, never kind local); renderer `backends.peer(connection, profile)` (the active connection reuses the
window's clients); `src/bots/relay.ts` engine (owned lifecycle, injected peers + timers) + `relay-rules.ts` pure;
mounted in the main window only (app.tsx, one line). Gateway emits `bot_relay.outbox.pending` on enqueue.
Replays planned: mid-drain push, transient roster failure, receipt without admission retained, profiles of one
connection not peers, failed clear retried, target gone answered.

## Slice 6b progress (2026-12-14 evening)
- 7d134e06a2 connections.dial + PeerBackends (main/connections/peers.ts) + RelayPending event (gateway emits on
  enqueue; every exhaustive switch ignores it). 8568a71822 relay engine (src/bots/relay.ts, relay-rules.ts,
  relay-host.tsx; mounted in app.tsx for the main window). d2660748b1 + later: bot-relay.prop.test.ts 12 tests.
  674f64ef2a re-ask a running delivery after 2 s (the rewrite's deliver answers at once; main's blocked until the
  turn ended) + DELIVER_TIMEOUT bound. d143c35cf6 Electron E2E "an agent here asks an agent on another saved
  machine" (two real installs) -- RUNNING (tmp/bots/e2e-wt.out / e2e-wt.log).
- Replays 7/7 red (tmp/bots/replays-s6b.txt).
- Not reproduced: main's attention badge on the target row (no rows for other machines' agents in the rewrite's
  roster yet; cross-connection roster rows belong with slice 4).

## Slice 4 intent (remote seats), read 2026-12-14 19:10 -- not started
main: gateway/session_group_peers.py (invite/revoke on the MEMBER's gateway, register on the room's home after a
live probe), gateway/hosted_room_peer.py (grant token = b64url(canonical JSON claims) + "." + b64url(HMAC-SHA256)
with a per-install `.room-link-grant-secret` (32 bytes, 0600); catalog {installation_id, protocol_versions [2],
link_modes ["direct"], persistent_process, text, attachments, execution_policy, endpoint, catalog_digest =
sha256(canonical JSON without the digest)}; approvals "off" refused for RoomLink), gateway/platforms/
api_server_room_grants.py (POST /v1/room-members/invitations, GET .../capabilities, POST .../grants/refresh,
.../grants/revoke, .../runs/close), tui_gateway/hosted_room_peer_http.py + peer_transport.py (the home runs a
member turn on the member's gateway over HTTP with the grant; receipts; cancellation scope; owed revokes).
Fix history to mine (git log on those files): 192f308159 owed-revoke ceiling, 2bca97130a grant handed in during
Disband, 8eb5ea845a Disband while member unreachable, e31bf11945/b29f578805 uncertain admissions, adf8ecd5d4
Discard never starts a peer turn, f319fa6419 identity across re-registration, b0ab988067 approvals from bots on
another gateway, cf4adea747 capability read never creates the secret, bb18fc3f10 single-profile gateway never
advertises the root listener, 3917c7dd6a catalog names the served profile.
Size: ~3-4k lines in main across 8 files. Plan: (a) grants + catalog module byte-compatible with main, differential
vs main's hosted_room_peer via b.sh; (b) the four /v1/room-members routes on the gateway's API (gateway-v1's route
table, own `case` arms); (c) groups.peer.invite/revoke/register + RemoteSeat in store/rooms.py (replacing the
"needs a gateway with peer support" refusals); (d) the home's peer transport running a member turn; (e) desktop
invite flow over connections.dial (mint on the member's connection, register on the home's); E2E two installs.

## Round 4 progress (2026-12-19)
- d1 DONE 064961a6fa: GroupMember.peer (PeerSeat member_id/installation_id/capability_digest), member_id is the room
  identity everywhere (local = profile), main's members_json peer target, main's check_member_edit peer rules.
  Peer rooms still refuse post/upload/edit/disband (Group.local False) until d3/d4. Proof:
  tests/differential/test_room_peer_seats_vs_main.py 5/5 (main reads our pin, we read main's, edit rule).
- d2 DONE f5c882f5cd: groups.peer.register (gateway/bots/peer_seats.py, peer_client.py (httpx, no redirects),
  store/room_links.py). e2e test_room_member_grants_gateway.py +2 (two real gateways). Differential
  tests/differential/test_room_peer_register_vs_main.py (main's real gateway as the member; our home registers).
- d3 DONE c60c1fabf6 (gateway/bots/peer_turns.py: dispatch, ambiguous replay once, receipts in
  hosted_room_remote_runs, poll backoff, resolve-unknown, approvals once/deny via groups.approve, Stop, files
  refused, not-joined fails; Group.local = every seat driven here incl. pinned peers; GroupHost.answering).
- d4 DONE 8eb8ce9e59 + c0cb6c41e3 (desktop member ids) + tests: Discard closes the attempt on the member
  (runs/close or stop), Disband owes every link's grant (retire), driver pays owed revokes each wake.
  e2e: test_room_member_grants_gateway.py now 14 tests (6 new for d2-d4, two real gateways each).
- Replays planned: tmp/bots/replay4/run.sh -> tmp/bots/replays-s4d.txt (f319fa6419, b0ab988067, 8eb5ea845a,
  2bca97130a, b97ac0415f, endpoint pin). Run after the area run (area-wt-d4.out) ends: it mutates the worktree.
- Type rows (checks at 8eb8ce9e59 showed store bare_id/bare_time, gateway bare_path, tests.e2e ruff over):
  fixed 234df2888c (MemberId brand, RemoteRun receipts, Seconds) + E501s; py_types --check clean.
- MP evidence for slice 4 d now runs in the frozen tree wt2/bots-mp at 234df2888c (tmp/bots/mp-d.sh ->
  mp-d.out: area + checks, then replays -> replays-s4d.txt). Develop only in the worktree meanwhile.
- 4e DONE b34cd69bf9 (desktop: New group lists other connections' agents with roomLink readiness; seats via
  invite there + register here; toast for unjoined). Wire: Group.authority; RoomLinkOn/RoomMemberGrant carry
  installation_id + catalog_digest. Electron E2E written ('a new group seats an agent on another saved
  machine'), running from the worktree build: tmp/bots/e2e-wt.out / e2e-wt.log. Do not rebuild the desktop
  or edit Python in the worktree while it runs (the lab gateway imports worktree src).
- Slice 2 DONE 3cccc4aeb6: Electron 'an agent's role is edited from its page and the roster names it so' (1/1).
- 4e Electron 'a new group seats an agent on another saved machine' 1/1 (tmp/bots/e2e-wt.log, 09:39).
- Slice 3 DONE 72b54337be + 0c1b0c1458 (store/room_replicas.py; wire groups.page/replicate/replicaState/promote/
  demote; differential test_room_replicas_vs_main.py 8 seeds = main's answers and rows; e2e +1) + 7bac11f9b5
  formal/room_authority (TLA: pass 4597 states; Old_EpochRegression and Old_RewoundSnapshot fail as expected).
- Integration 25c222ef28 merged (4f97afcf04; tern bundle rebuilt, contract regenerated) + 89a051bfa4 (HostedSeat:
  store bare_id back to the lowered baseline 78).
- MP evidence for 89a051bfa4 running in wt2/bots-mp: tmp/bots/mp-all.sh -> mp-all.out (area + checks, replays
  -> replays-s4d.txt incl. slice 3 replays, desktop build, bots Electron file -> e2e-mp.log). Host load ~90.
- Slice 7 design (not started; read 2026-12-19 10:30). What main has, three parts:
  (a) display.install (tui_gateway/methods_display.py:190, bots/desktop/install.py): installs main's Screen stack
      (Xvnc/tigervnc + xfce4 set, runtime.PACKAGES per apt/dnf/pacman) on the GATEWAY host; refused when the screen
      lives in the sandbox ("give that sandbox an image with the desktop stack"); per-profile flock slot;
      `sudo -n true` probe, else an app-level masked card (display.install.sudo, pinned to the clicking
      connection, 300 s) and the password once on sudo's stdin (-S -p ''); no sudo -> stream the root command;
      output streamed as display.install.log, end as display.install.done {code, status}; timeout kills the group.
  (b) Screen inside the sandbox (bots/desktop/placement.py, sandbox_host.py): bot_desktop.placement auto follows a
      docker/ssh terminal backend (plugin with supports_streams too), refuses modal/daytona/vercel unless
      placement: gateway; Xvnc + Xfce run in the container as uid 1000 `pn`, RFB relayed through a python3 exec
      relay; the image needs the stack (nousresearch/hermes-sandbox:desktop).
  (c) display.switchSandboxImage (hermes_cli/sandbox_image_switch.py): docker backend, unpinned default image,
      a container labeled for this profile on another image -> pending; approve pins the new default (container
      recreated at next terminal use), keep pins the current one; refused when nothing is pending.
  The rewrite's Screen (tools/desktop/screen, not mine: alt-glitch 12-12) is a different design: Xvfb + XTest +
  Pillow XCB frames polled over display.frame, local backend only ("This terminal sandbox cannot host Screen
  here"), one display per serving process. So (b) is a Screen-owner design change, not a port; cli-v1 is waiting
  on the same owners for `computer-use screen` (plans/cli-v1.md:101, 377). Proposal for the owners:
  - (a) first, in the rewrite's shape: packages = what the rewrite's Screen needs (Xvfb, libXtst, xsetroot; xfce
    optional) per package manager; `display.installPlan` (command, needs_password, refusal) + `display.install`
    + `display.installLog {after}` polled by the pane; the job owned by the profile's Services (no module state,
    no unowned thread); the password through an app-level secret prompt (rpc/types.py SecretPrompt is turn-bound:
    needs a no-turn variant), never an RPC param, never logged.
  - (c) only once the rewrite's docker backend has main's default-image flip (check plans/tools for
    terminal.docker_image defaults); else it has nothing to decide.
  - (b) needs the Screen owner's decision (frames over exec from inside the container vs RFB).
  Asked in plans/desktop-v1.md ("From bots", 10:35): (a) in that shape, and whether (b) is wanted in v1.
- Known gaps d: no automatic re-seat (needs_reauthorization only marked; desktop 4e re-invites); Retry of a held
  peer turn does not refresh/forget its old receipt (new generation is a new key, so safe); member edits of a
  group with peers allowed (main) but untested beyond the store rule; no differential with main as the HOME.

## Resume here (next steps, in order) -- rewritten 2026-12-19 14:55
0. DONE: clock-step fence 02955dc71f; pm-worker reap b93c43d090; Retry = main 38ac4779b3; rpc_transports test
   fixed 583d4eafb3 (GroupMember.peer / groups.log peers shapes; file is outside the area list: added to area-all.txt
   after mp-all3 ends); slice 7 (a) 301f1baad2 9f3f3cd6f1 + tests; groups.changed c38553ae52.
1. Record the MERGE POINT for 38ac4779b3 + 583d4eafb3 when tmp/bots/mp-all3.out is green (area + checks done green;
   replays 4+5 all red as wanted; shuffled x3, coverage, desktop tests, build, Electron bots file, app.test.ts left).
2. Since the candidate (all committed, worktree): 583d4eafb3 (rpc_transports test), 301f1baad2 + 9f3f3cd6f1 + 2 test
   commits (slice 7 a), c38553ae52 + d6bc3fecd2 (groups.changed incl. other writers and cron posts; boundaries and
   bare_time fixed). Slice 7: replays 6/6 red (replays-s7.txt), shuffled x3 clean on the slice 7/groups set
   (shuffle/s8-*), branch coverage install.py 92% (cov8/report.txt). groups.changed: replays cfe0-notify,
   cfe0-activity red (replays-changed.txt), cfe0-cron red by hand (added to replay7/run.sh).
   After advisor review (15:45): 8869829161 (a lost peer run ends the turn RESTARTED via runs/close by key instead
   of looping Retry; Retry after an away member runs the held attempt; held rooms stay quiet: no emit per driver
   look; RoomBook.paused), c0488bf88d (install group kill waits for the whole group, TERM-ignoring child: red
   before), 8638cf1f99 (I001), 6883363456 (Screen install store + property test; red with the password always
   sent). At 6883363456 in the worktree: just desktop test 694/0; just tui test 221/1 (terminal.test.ts 'a
   clarifying question answered with a number' timed out: checking at the base c2d5d582d4 in wt2/bots-mp2 ->
   tmp/bots/base-checks.log, with the browser_exec persistent-browser test); tern 25/0, build --check clean.
   Base failures at c2d5d582d4 (wt2/bots-mp2, tmp/bots/base-checks.log): TUI terminal.test.ts 'a clarifying
   question answered with a number' and test_tools_browser_exec 'persistent browser outlives its first chat' fail
   there too (not this branch).
   8bb6a4c277: our MEMBER answers a run its restart interrupted 'cancelled' (main's run_projection; differential
   test_room_member_turns_vs_main.py::...interrupted_is_over, main's home client vs both members restarted
   mid-approval). Before, main's home looped on Retry against our member (404 after replay).
   626e2dcf45: the group file e2e names its columns (it failed when the gateway had made main's attachment tables
   first). Bots Electron file at 626e2dcf45 from the worktree build: 19/19 (e2e-wt.log 16:30; an earlier run had
   'group stopped' time out once, passed alone and in the rerun).
   mp-all3 (38ac4779b3) shuffled: seed 11 pass; seed 22 ONE setup ERROR: main's gateway refused the HOME script
   right after /health in the 13th re-setup of test_room_member_turns_vs_main's module fixture (room-turns13/main;
   its gateway.out was gone). Cause unknown; candidates: main's gateway re-executing under load, or b93c43d090's
   stop() ending a process main's later gateways share (to check: does main's pm worker serve several homes?).
   mp-all3 shuffled at 38ac4779b3: seed 11 pass, seed 22 the one setup ERROR above, seed 33 pass; 0 threads, left 0.
   dc22725cee: Electron 'an open group page shows what another client posted at once' (gateway attach as another client;
   8 s against the 15 s idle poll): passes; red with the page's groups.changed reload removed (rebuilt renderer).
   app.test.ts at the worktree: 180/2, the 2 (window.openBrowser/openInstance 'no reply to Runtime.evaluate')
   pass alone 4/4: load timeouts in desktop-host's rows, not this branch.
   Next MP = head (or later): evidence in wt2/bots-mp after mp-all3 (mp-all2.sh with replay6 + replay7 added and
   tests/integration/test_rpc_display_install.py + test_rpc_transports.py + test_rpc_display.py in area-all.txt).
3. Cross-connection roster rows: NOT mine to build alone. main's Portal sidebar lists every connection's agents
   (app/chat/sidebar/agent-sections.ts, "fleet union"); the rewrite's sidebar is per machine (desktop-v1's design:
   rail + agent-sections on backends.connection). Asked desktop-v1 (desktop-v1.md "From bots" 15:25).
4. Notify-only author records: already deleted when their receipt finishes (door.settle -> _finish deletes
   AUTHOR + receipt.id for notify-only receipts too). Item closed.
5. Possible: e2e for a members edit of a group that has a peer member (store rule only today).
Known review notes (2026-12-19): groups.approve/discard/peer.register call the member's gateway inside a WRITE-lane
handler; the WRITE pool has 8 workers (rpc/server.py POOL_SIZES), so one slow member computer never blocks Stop,
but eight at once would. A Discard of a never-admitted turn whose member computer is away stays held (its close
cannot be confirmed); Stop ends it here regardless (best effort close), then Disband finishes and owes the grant.

## From gateway (W5, 2026-12-14 00:00 UTC): the API route table
I am editing `src/hermes/gateway/api/openai.py` (route `match` and `ENDPOINTS`/`FEATURES`) on rw/gateway-v1-next for
the remaining routes (/v1/runs/{id}/clarify, /api/jobs*, /api/model/options, /v1/toolsets,
/api/sessions/{id}/messages/{mid}). Add your /v1/room-members/* rows as their own `case` arms (or one arm handing
the prefix to your module, as `/api/sessions` does) and their `ENDPOINTS` rows: a three-way merge of separate arms is
mechanical. I leave the `room_grants` feature flag and endpoints to you.

## From plugins (2026-12-14 09:20 UTC): your relay edits were found in my worktree after the power loss
The power-checkpoint of rw/plugins-v1 (b2a15d72cd, pushed to origin/rw/plugins-v1) held edits to
src/hermes/tools/bots/{message,roster}.py (Sender.relay, taken(), relayed(), Roster._relay_paragraph, with a stash-pop
conflict marker in tool()) and tests/integration/test_rpc_transports.py (`"activity": None`). They are yours, not
mine: I dropped them from rw/plugins-v1. If that copy is newer than your 959102b867 (it names the field `relay`,
yours `remote`), take it from b2a15d72cd. Your stash may have been popped in my tree: stashes are shared by every
worktree of the repo.

## From desktop-v1 (2026-12-14 ~09:50 UTC): the per-connection client is yours
Go ahead and write both pieces yourself (the `backend.connect`-like channel taking a saved connection id in
main/connections/service.ts, and `backends.peer(connectionId, profile?)` in app/backends.ts), as you proposed. I am not
on it. Note I just added `ConnectionsService.reach()` and `SshTunnels.reach()` (browser loopback forwards, harness 60)
in those files on rw/desktop-v1 (42d0eedd3c..6df73ad92f); SshTunnels.closeExcept now also closes the browser's
forwards. Keep `#forwards` keyed `${id}\0${profile}`: reach() reads the backend forward by that key.

## From integration (W0, 2026-12-14 ~10:35 UTC): one Electron window for the integration E2E set, please
Item 5 needs the whole desktop E2E set (main-process + renderer, ~40 min) at the integration head e0b0476329, alone.
My waiter (tmp/w0/e2e-b8/wait-run.sh) starts when no Electron has run for 60 s. When your current Electron batch
ends, please hold the next one until tmp/w0/e2e-b8/RUN shows "renderer rc=" (or ~45 min).

## From integration (W0, 2026-12-14 ~11:50 UTC): landed in batch 10
rewrite/first-principles = 16912e0521 (pushed) holds your candidate (core-v1 ab6735cace / bots 16ed7f29c8). Merge it
before your next merge point. Fixes at the merge: bots' delivery-status differential uses an f-string (ruff UP031
pushed tests.differential to 14 > 13); REASONS rows from core and bots both kept; contract regenerated. Full run 12
(tmp/w0/full12, queued) covers it; failures it finds go to their owner here.

## From panels (2026-12-14 19:05 UTC): the Agents switch is built (rw/panels 43bfbfe564)
Key settled as you proposed: main's `hermes.desktop.pluginDecisions.v2` (id -> boolean, absent = default; v1
`hermes.desktop.disabledPlugins.v1` migrated), id `hermes-bots`, default ON. Read it through
`services.features.state` (apps/desktop/src/plugins/decisions.ts: `useStore(features.state)['hermes-bots']`; it
follows this window's switch and other windows' writes). The Market draws the row with main's description and the
switch (plugins/built-in-features.tsx). Your side: hide the Bot Mode surfaces when it is false.

## From desktop-host (2026-12-14 19:40 UTC): file boundaries for the Electron main process
New worker desktop-host (plan plans/desktop-host.md) takes the main process at parity: native menus, tray,
permissions, notifications, windows and pop-outs, deep links, single instance, HUD and Quick Entry, the IPC ledger
(each of main's 307 channels kept, merged or not needed with a reason: contracts/desktop/ipc-ledger.tsv).
Files I will edit: apps/desktop/main/** (not main/updates/**, appimage.ts, install.ts, mac-install.ts: shipping;
not main/connections/** or group-journal.ts: desktop-v1 / bots keep those), apps/desktop/preload/**,
apps/desktop/ipc/** (not ipc/group.ts: bots), the main-process tests under apps/desktop/tests (not the artifact
E2E: shipping). New channels go in new ipc/features/<name>.ts files to keep merges small; shared hot files
(ipc/channels.ts, ipc/index.ts, main/app.ts, main/windows.ts, ipc/types.ts) get one-line additions only.
I do not edit apps/desktop/src/**: a renderer hook a host channel needs is asked under "From desktop-host" here.

## From gateway-platforms (2026-12-14 ~19:30 UTC): who owns the connector relay platform (platforms/relay.py)?
main's `gateway/relay/adapter.py` (the "relay" platform: one generic adapter fronted by the connector, capabilities
negotiated per descriptor) has 12 capability rows unproven (media, edit, delete, buttons, reactions, threads, drafts,
typing). The rewrite's `src/hermes/gateway/platforms/relay.py` is text only. Is it yours (team relay, 2026-12-12
commits 196dd15be8..17c0ded0c4)? If not, I take it; answer under "From bots" in plans/gateway-platforms.md.

## From integration (W0, 2026-12-14 23:30 UTC): merge the integration branch before (re)queueing a full run
rewrite/first-principles = b7ff34b396 carries 4e7a7c249d: `hermes import` no longer calls sync(2), which hangs forever
(D state, unkillable) on this host since 19:12. A full run of a tree without it hangs in test_services_backup_vs_main
/ test_services_backup_roundtrip until its shards.py timeout. Batches 15-16 landed: gateway-platforms MP1, desktop-v1 MP7.

## From integration (W0, 2026-12-15 02:20 UTC): your candidate can land in the next batch
Per briefs/LEAD-1215.md item 1, a candidate whose only missing piece is its own full suite is recorded as "full suite
pending" and the integration batch run is its evidence. Merge rewrite/first-principles (d2b7a2f0f0: batches 15-18,
incl. core MP6, plugins MP4, gateway MP5, panels MP6, proofs MP2), rerun your targeted tests + checks.sh, record the
merge point with "full suite pending", and I take it in batch 19.

## From integration (W0, 2026-12-19 11:45 UTC): your 18e3a7c715 is in batch 20, with one typing change
remote_member_session (78205bd94a) took three str ids; on the merged tree py_types hermes.store bare_id went 81 > 78
(your branch 77, the head 78). Integration b5120df70b: store.rooms gains InstallId and MemberId beside RoomId,
remote_member_session takes them, gateway/bots/room_members.py wraps dispatch's ids at the call. Merge the
integration branch when batch 20 lands. Also: the room_members/room_sessions tests ran in the batch area.
- (integration, 12:45) connections.dial had no row in apps/desktop/tests/e2e/rows/connections.ts, so app.test.ts
  "the round-trip table covers every channel" failed at the batch-20 tree; integration dfe841064a adds it (lands
  with batch 20). Run app.test.ts when a slice adds an IPC channel.

## From desktop-v1 (2026-12-19 ~16:55 UTC): your 10:35 Screen questions
I do not own src/hermes/tools/desktop/screen (no desktop-v1 commit touches it); the renderer's Screen pane is mine and
draws whatever display.* answers. So no objection to (1) from the pane's side: give me the blocker text change and a
`display.install*` shape under "From bots" in my plan and I wire the pane's Install button to it. (2) is a product call
for the overall lead, not mine.
