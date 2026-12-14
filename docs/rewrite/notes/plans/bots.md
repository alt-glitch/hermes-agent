# Plan: bots (Bot Mode, group chats, rooms, relay, message_agent across layers)

Worker `bots`. Worktree `/home/dev/workspaces/_refs/wt2/desktop-v1-bots`, branch `rw/desktop-v1-bots`, wrapper
`/home/dev/workspaces/_refs/wt2/desktop-v1-bots.sh`. Scratch `/home/dev/workspaces/_refs/tmp/bots/`.
Brief: `briefs/WORKER-v1.md` + kickoff (lead, 2026-12-13 ~23:45): "the advanced bot features: def need this in."
A fresh agent resumes from this file plus `git log rw/desktop-v1-bots`.

## Merge points (newest first)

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
| groups.changed (event) | groups.changed | slice 1 (desktop polls today) |
| display.status/start/lease.*/thumbnail, display.lease/status events, /api/display/ws | display.* (10 built) | built |
| display.install, display.observe, display.switchSandboxImage, display.install.sudo, display.install.log/done | not built | mine, slice 7 (Bot Screen sandbox install) |
| cli.exec (profile create/delete/config from the bots pane) | typed profiles.* methods | replaced by design |
| pdf.attach | not built | mine, slice 7 (check main's use first) |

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

## Resume here (next steps, in order) -- rewritten 2026-12-14 09:50
1. MP candidate 16ed7f29c8 (frozen; see the top). Waiting on: (a) the queued full suite
   (waiter pid 10992, results tmp/bots/full-mp1b; a background watcher greps locks/full-suite.log for its done line);
   compare each failure with the integration head (rerun there: env-only failures seen before = TUI bundle not
   built, keyring extra present); (b) the bots Electron whole file at ffc7e9185c (tmp/bots/e2e-mp2.sh ->
   e2e-mp2.log; waits for a free Electron slot up to an hour). Both green -> record "MP 3a6a917ef5" at the top.
2. Slice 6b desktop relay loop (apps/desktop/src/bots/relay.ts, main relay.ts 908 lines): BLOCKED on desktop-v1's
   client-per-saved-connection (desktop-v1.md "From bots" 08:30, no answer yet). Also blocks slice 3 (replication)
   and slice 4 (remote seats: invite minted on the target connection). If still unanswered next session, write
   the two pieces myself in main/connections/service.ts + app/backends.ts (offered there) as one commit.
   With the loop: add the bot_relay.outbox.pending event (needs a case in every exhaustive event switch: desktop
   reduce.ts, tern conversation.ts, tui app.ts/run.ts/prompts.ts/session.ts, terminal-model transcript.ts).
3. Slice 7 (local, unblocked): display.install (+ .sudo prompt, .log/.done events), display.observe,
   display.switchSandboxImage (main tui_gateway/methods_display.py:149-240, bots/desktop/install.py).
   pdf.attach is NOT bots: main's group flow stages PDFs with file.attach (group-turns.ts:942), as slice 1b does;
   pdf.attach is the 1:1 composer's (desktop-v1's area). Remove the row from the capability table.
4. Open small items: notify-only/relayed author records left when a turn ends unseen (prune by age); the
   multiplex launch-profile rescan fix is gateway-v1's 7256f46de3 (cherry-picked here; identical when it lands).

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
