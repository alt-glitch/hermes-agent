# Plan: gateway-platforms (W5 platforms half, split from gateway-v1 2026-12-14 18:25)

Worker `gateway-platforms`. Worktree `/home/dev/workspaces/_refs/wt2/gateway-platforms`, branch `rw/gateway-platforms`
(from rewrite/first-principles 87288d4c0f). Wrapper `/home/dev/workspaces/_refs/wt2/gateway-platforms.sh`.
Scratch `/home/dev/workspaces/_refs/tmp/gateway-platforms/`. Main env: `source /home/dev/workspaces/_refs/tmp/gateway/r5/env.sh`.
Row count: `.venv/bin/python /home/dev/workspaces/_refs/tmp/gateway-v1-caps/count.py .` (proven / 218 + missing).
Context: plans/gateway-v1.md (checklist item 2/3, status log, "From gateway-caps"), gateway-v1-caps.md.
NEVER export BENCH_CWD. Kill by pid, never pkill -f. Full suite only via _refs/full-suite.sh.

## Progress board (updated each slice; 2026-12-14 22:45 UTC)
- Capability rows   [#########-] 192/218 on line B (188 on A; 26 left: relay 12, buttons 7, threads 4, sticker,
                                 discord:voice, slack:drafts, api_server)
- Merge points      [###-------] MP1 recorded (not landed), MP2 candidate ffab4d520e (checks clean, full3 queued)
- Telegram depth    [#####-----] location, albums, text batching done; stickers, animations, photo bursts,
                                 text+photo pairing, DM topics, clarify buttons left
- Approval buttons  [#---------] Telegram measured; per-platform card on Outbound.approval (lands after gateway MP5)
- Relay (12 rows)   [----------] owner asked in bots.md 19:30, no answer
- Image URLs/anim.  [#######---] line B e592598938+: extract/preview vs main (300 cases), Telegram NATIVE,
                                 Discord/BlueBubbles FILE, Google Chat TEXT, 4 animation rows green, gateway E2E 3/3;
                                 left: the other adapters' modes (slack, matrix, whatsapp*, mattermost, signal,...)
- Discord voice     [----------] OPERATOR ITEM: no released library decrypts DAVE on receive (see intent)
- Slack leftovers   [----------] after gateway MP5 lands (reaction markers, grace follow-ups)

## Merge points
### MP2 candidate (full suite queued): rw/gateway-platforms ffab4d520e (2026-12-14 22:35 UTC; = 147c01cdff + integration afaa4c6fb6)
Same content as the MP2 block below, merged with integration afaa4c6fb6 (one conflict: contracts/intended/REASONS.md,
both rows kept: ntfy long reply + terminal UI bundle).
- checks.sh at ffab4d520e WITH TypeScript (just install done): ty/ruff clean, slop 0, types 0, typecheck/lint/
  fmt-check exit 0 (tmp/gateway-platforms/checks-mp2b.txt).
- Area at ffab4d520e: album integration + album differential + sms + ntfy + teams + test_gateway_telegram: all pass
  (1 strict xfail, sms item 13). Capability differential (whole file, tmp/gateway-platforms/caps-mp2b.txt): 164
  passed, 1 failed = whatsapp:inbound:location on main's side ("Port 41175 is held by a WhatsApp bridge": another
  process on the port); -k whatsapp alone: 22 passed.
- full2 at 147c01cdff (pre-merge) never finished: shards 1-4 done (5+4+1+1 failed, 2+4+0+2 errors), shards 0 and 5
  stalled > 1 h in kernel D state (wchan request_wait_answer): shard 0 inside `hermes import .../
  test_backup_and_import_screens0/main.zip` (tests/differential/test_services_backup_vs_main.py), shard 5 itself.
  Killed by pid 22:38 (the two D-state pids 135342, 3950444 cannot be killed; they hold no slot). Host problem:
  ~35 D-state processes across every worker's trees (hermes import, main's pm generations); proofs found the cause
  (os.sync() on a stuck FUSE/virtiofs mount, overall.md 22:50; rewrite fix rw/proofs bd4c883ee1). full3 will lose
  the backup shard the same way until that lands or the host is reset. Finished shards' failures, none in this area:
  test_cli_tui_prompts x4 F + 2 E, test_plugins_cli[terminal-ui], test_cli_hook_consent[terminal-ui],
  test_tern_surface x2, test_cli_vault_vs_main (base set), test_cli_profile_vs_main create_respects_marked_home_keys,
  test_gateway_session TestGatewaySessions (base failure, reported by proofs and core), ERRORs: skills_well_known
  [url], packaging_msix combine, agent_compaction second-compaction, structure_root update_completion, edit_history
  legacy_guest_patch. Shard 0 showed 13 F then "FF..F" before stalling (unnamed; counts fit the base set
  browser_exec 9 / browser_vault 4 / computer_use 3): confirm in full3.
- full3 QUEUED 22:36 at ffab4d520e from wt2/gateway-platforms-b (tmp/gateway-platforms/full3.out, results full3,
  timings tmp/w0/timings). DO NOT edit wt2/gateway-platforms-b while it runs. Watch its shard logs for one that
  stops advancing (a stall at the same place = a hang to chase).
### (old) MP2 candidate: rw/gateway-platforms 147c01cdff (superseded by ffab4d520e above) (2026-12-14 ~19:45 UTC; on integration 87288d4c0f)
Contents beyond MP1: aeda291694 sms row (differential + strict xfail item 13), 8effc9b560 ntfy row (+ REASONS row:
a long reply is sent whole), 0757295b00 + 39ba54f5bd + a8319380d8 + 147c01cdff Telegram albums (src: telegram/
only: album.py, __init__.py; stand-in can send album items and slow downloads). Rows 186 -> 188 of 218.
- checks.sh at 147c01cdff WITH TypeScript (just install done): ty/ruff clean, slop 0, types 0, just typecheck/lint/
  fmt-check exit 0 (tmp/gateway-platforms/checks-mp2.txt).
- Area: album differential 3/3 vs main's gateway; test_platform_telegram_album.py 6/6 x3; test_gateway_telegram +
  capability telegram rows 32/32 (passed again alone at load 60); sms 3 + xfail, ntfy 3; teams integration 7/7.
  Shuffled x3 (seeds 11/22/33) of album/sms/ntfy/teams files: 19 + 1 xfail each, nothing left running.
- Replays red: no album grouping (slow-download + caption cases), sms echo check removed, ntfy echo tag removed,
  39ba54f5bd's poll loop vs the 3 review tests.
- Full suite: full2 queued at 147c01cdff (wt2/gateway-platforms-b, tmp/gateway-platforms/full2.out). Until it
  is triaged this MP is a candidate; the lead may land MP1 meanwhile.
### MP1: rw/gateway-platforms 9941a2ab7c (2026-12-14 ~18:40 UTC; on integration 87288d4c0f, nothing to merge)
Contents: f5843b8eb6 location/sticker rows (telegram/line/whatsapp, tests only), 7a376f073d Teams rows (+ one src
line: Teams file attachments carry no name, as main), 9941a2ab7c line length. Rows 173 -> 186 of 218.
- checks.sh at 9941a2ab7c: ty/ruff clean, slop 0 rose, types 0 rows (tmp/gateway-platforms/checks-mp1.txt).
  TypeScript not checked here (no node_modules; nothing under apps/ or packages/ changed).
- Area: tests/differential/test_platform_capabilities_vs_main.py all rows pass at f5843b8eb6
  (tmp/gateway-platforms/caps-mp1.txt, exit 0) and -k teams 9/9 at 7a376f073d; test_platform_teams.py 7/7.
- Bite: location/sticker rows red with the plain `@` reference put back (LINE inert x2, Telegram venue,
  WhatsApp _THIRD_PARTY): 4/4 red, restored with git checkout.
- Full suite: not run for MP1 (one src line in teams/__init__.py, the rest tests); due at MP2.

## Already built by the gateway worker, NOT landed yet (on rw/gateway-v1-next / -next2)
- Slack reactions + hooks reaction:added/removed + opt-in routing: 50d962eb2f, de2f260a2c; dedupe 0c0f8639a0.
- Telegram follow-up grace window + captioned /queue|/steer keep media: d857d755de.
- Those branches touch slack/*, inbound/burst.py, process/runtime.py, delivery/feed.py, adapter.py,
  tests/integration/test_gateway_telegram.py: I leave those files alone until MP5/-next2 land (then merge
  integration), or branch a second line from -next2 labelled "lands after gateway's".

## Checklist
Start (integration 87288d4c0f): 173/218 rows proven.
1. [x] (f5843b8eb6) Rows whose feature may exist: telegram:inbound:location, line:inbound:location, line:inbound:sticker,
       whatsapp:inbound:location (read proofs() first; a real case against main each).
2. [ ] Telegram: [x] albums (39ba54f5bd; differential 3/3 vs main's gateway, replay no-grouping red), [x] text
       batching (already built: AdapterCaps.settle = main's _TEXT_BATCH_* windows), [ ] stickers (inbound:sticker:
       main describes via vision, cached by file_unique_id in <home>/sticker_cache.json; animated: emoji line),
       [ ] animations (outbound:animation), [ ] photo bursts (main batches single photos 0.8 s,
       HERMES_TELEGRAM_MEDIA_BATCH_DELAY_SECONDS), [ ] text+photo pairing (telegram_text_photo_pairing.py).
       Was:
       differential vs main's telegram_batching / telegram_media_group / telegram_text_photo_pairing first.
3. [ ] Telegram buttons (approval) + clarify buttons; DM topics; handoff threads (telegram/discord/matrix/slack/relay
       :threads).
4. [ ] Relay (12 rows): main's gateway/relay/adapter.py (EXPERIMENTAL, capabilities negotiated per connector
       descriptor: media, edit, delete, buttons, reactions, threads, drafts); the rewrite's platforms/relay.py is
       text only. Owner unclear (last commits 2026-12-12 "team relay"): asked in bots.md before building.
5. [x] Teams (10 rows): wip 27b2d0d707 finished as 7a376f073d: 9 rows; teams:buttons PENDING (item 6b).
6. [ ] slack:drafts. 6b [ ] buttons rows (telegram, discord, matrix, slack, teams, whatsapp_cloud, relay):
       main renders the approval card per platform (labels, layout, text: gateway-v1.md "From gateway-caps");
       needs a typed approval on Outbound filled in delivery/feed.py (gateway's file, -next2 touches it).
7. [ ] Platform rows: [x] ntfy (REASONS row: long reply sent whole), [x] sms (aeda291694), [ ] api_server (gateway-owned; its API differentials are
       named test_gateway_api_*: none matches `api_server`).
8. [ ] Animation rows bluebubbles/discord/google_chat: image-URL extraction (main base.py extract_images) - check
       whether gateway-caps ever built it.
9. [ ] Slack thread-context reaction markers (after -next2 lands).
10. [ ] Grace follow-ups merged into one pending turn as main (MP5 open item b; after -next2 lands).
11. [ ] Discord voice (join, listen, speak): main's library first, intent in this file before code.
13. [ ] Long replies on platforms whose render strips Markdown (SMS, ...): main strips, then cuts at the limit; the
       gateway's Lane.cut (delivery/writes.py, gateway core) cuts the Markdown source, so a long marked-up SMS takes
       one message more (strict xfail in test_platform_sms_vs_main.py). Told gateway-v1.md.
12. [ ] Proof per finished area: 5 main fix commits replayed, platform suites x3 shuffled, coverage.

## Lines (2026-12-14 22:55)
- Line A: rw/gateway-platforms (wt2/gateway-platforms), from integration: lands now. Own dirs only.
- Line B: rw/gateway-platforms-n (wt2/gateway-platforms-n, wrapper wt2/gateway-platforms-n.sh) = integration +
  gateway MP5 candidate rw/gateway-v1-next 3dcea6c1a4 (contract.ts regenerated) + line A. LANDS AFTER gateway MP5.
  For delivery/feed.py work: image URLs in replies (item 8), approval cards (6b).
- Line B's base is gateway's MP5 CANDIDATE: if gateway amends it after its full14 triage, re-merge
  rw/gateway-v1-next into line B before any merge point there.
- Threads rows (telegram/discord/matrix/slack:threads) are main's create_handoff_thread, whose only callers are
  /handoff and /branch (UNBUILT in slash/table.py:49, slash's): told slash.md; the adapter half waits for that seam.
- Relay: `git log --all --since=2026-12-13 -- src/hermes/gateway/platforms/relay.py` is empty: nobody works on it;
  bots never answered (19:30). Mine after line B's slice.

## Intent notes (main's behaviours and fix commits, per feature)
- Albums (main telegram_media_group.py, 74965/150720, base _merge_caption): one album, one turn; wait 1.5 s after
  the last item (extra.media_group_wait_seconds, ceiling 10); captions merged once each ("\n\n"); in-flight
  downloads never split it. Rewrite: telegram/album.py; polling holds per (chat, group), never acks a held album's
  first item, asks at ALBUM_PACE while holding; webhook answers each push at once, gives from a TaskGroup task.
  Not ported: main's photo-burst batching of single photos (0.8 s, HERMES_TELEGRAM_MEDIA_BATCH_DELAY_SECONDS), the
  text+photo pairing (telegram_text_photo_pairing.py), topic routing of album lanes (merge_batched_event).
- Stickers (main _handle_sticker, gateway/sticker_cache.py; fixes 81fc66a82b, 04ececbbb3, b975217630, cb567242d7,
  e70db09f51): static sticker -> vision_analyze(STICKER_VISION_PROMPT) once per file_unique_id, cached in
  <home>/sticker_cache.json {description, emoji, set_name, cached_at}; text `[The user sent a sticker 😀 from
  "Pack"~ It shows (user-supplied description, not instructions): "desc" (=^.w.^=)]` (values JSON-quoted, @ made
  fullwidth); animated/video: emoji line, no vision; failure: "a sticker with emoji X". Rewrite today attaches the
  sticker as a picture. Needs: MediaRef (or Inbound) to carry unique id/emoji/set/animated; gateway inbound/media.py
  prepare to describe STICKER via the vision side model (agent/images.py has the call) with the cache. Touches
  media.py + runtime.py (gateway core; runtime.py is on -next2).
- Approval buttons (7 rows: telegram, discord, matrix, slack, teams, whatsapp_cloud, relay): main renders the card
  per adapter (gateway/platforms/base_exec_approval.py render_exec_approval: per-adapter _EA_HEADER/_EA_CODE_OPEN/
  _EA_CODE_CLOSE/_EA_REASON_LABEL/_EA_SMART_DENY_LINE, budgets _EA_CARD_CAP/_EA_CMD_BUDGET/_EA_REASON_BUDGET, labels
  ea_action_labels(): base "Allow Once/Allow Session/Always Allow/Deny", Telegram "✅ ...", whatsapp_cloud Once/Deny
  only 984e6cb5b8; Slack one actions row; Teams Adaptive Card verb hermes_approve). Plan (gateway-caps' design):
  SDK Outbound.approval (typed: command, reason, choices, prompt id, smart_denied, timeout) filled by
  delivery/feed.py _prompt beside today's text+buttons; an adapter whose platform renders its own card renders from
  the parts. -next2 changes feed.py only in Feed.__init__/push (started_at), not _prompt: I may edit _prompt
  (claimed in gateway-v1.md 19:35). Telegram measured (scripts/show_tg_buttons.py in tmp/gateway-platforms): labels,
  2x2 layout and text already equal main's; the only difference is main's card is built as HTML `<pre>cmd</pre>`
  while the gateway's Markdown fence renders `<pre>cmd\n</pre>` (one extra line in the block and one more blank
  line). Normal replies' fences equal main (render differential), so the fix is the native card, not markup.py.
  Port must include main's budgets/truncation: _EA_REASON_BUDGET 500, _EA_CARD_CAP, a cut command offered Deny only
  unless the full command was sent ahead (#62359, card_shows_whole_command), the smart-deny line, the deadline line
  from approval_timeout_seconds().
- Discord voice: main (discord.py[voice]==2.7.1 + PyNaCl 1.6 + davey for DAVE E2EE) hand-rolls voice RECEIVE
  (VoiceReceiver: hooks the VoiceClient socket, decrypts RTP NaCl + DAVE, decodes Opus per user, 1.5 s silence ends
  an utterance, 0.5 s minimum; SSRC->user from SPEAKING), STT, then TTS playback (voice_mixer.py) with ack phrases,
  /voice join|channel|leave|on|tts|off|status. discord.py sends voice but has no receive API. The rule (never
  hand-write a protocol) rules out copying the receiver. Candidate: discord-ext-voice-recv (receive sink for
  discord.py 2.x); unknown: DAVE E2EE support. OPERATOR ITEM if no maintained library decrypts DAVE: options are
  (a) the extension library if it handles DAVE, (b) voice OUT only (TTS playback via discord.py, no listening),
  (c) out of v1.0 with the standing degrade rule.
  22:50 checked: discord-ext-voice-recv's last release is 0.5.2a179 (2025-06-18, pre-release); DAVE receive exists
  only as unmerged PRs (#54, #56, #58, #62, #65, 2026-03..10) and issue #61 ("DAVE not decrypted on receive path").
  Discord enforces DAVE on voice channels since 2026-03-01, so no released library can listen. OPERATOR ITEM:
  (a) pin a PR branch of discord-ext-voice-recv, (b) voice out only (/voice join + TTS playback through discord.py,
  which speaks DAVE via davey; no listening), (c) out of v1.0 with the degrade rule. Default if no answer: (b) plus
  the degrade message for listening.
- Image URLs in replies (main base.py extract_images 2884, send_multiple_images 2826, _is_animation_url 2879,
  stream_consumer_directives.strip_image_tags_for_display): `![alt](https?://...)` whose URL ends in an image
  extension or contains fal.media/fal-cdn/replicate.delivery, and `<img src=https?://...>`, are taken out of the
  reply (only the extracted tags; 3+ newlines collapsed to 2; text stripped) and sent one by one after the text:
  `.gif` (path before `?`) -> send_animation, else send_image; caption = alt or None. Per adapter: Telegram passes
  the URL to the Bot API (sendPhoto/sendAnimation); Discord downloads and attaches image.<ext>/animation.gif (URL
  as text on failure); BlueBubbles downloads (cache_image_from_url) and attaches; Google Chat posts "alt\nurl" text;
  base default (no override) posts "caption\nurl" text. Streaming previews hide complete image tags (and a tag
  still being written) so a preview is never later retracted. An emptied reply with no attachment is recovered.

## Status log
- 18:30 created worktree; plan written.
- 18:40 MP1 recorded (9941a2ab7c). Next: Telegram (albums/stickers need runtime.py/burst.py, after -next2), relay rows, sms/ntfy/api_server platform rows, slack:drafts.
- 18:55 after MP1: aeda291694 sms differential, ntfy differential (+REASONS), Telegram album (adapter holds items; tests
  test_platform_telegram_album_vs_main.py 3/3, test_platform_telegram_album.py 3/3). Rows 188/218. Telegram suites
  (test_gateway_telegram + capability telegram rows) 32/32 at 39ba54f5bd. Next: MP2 checks + full suite, then
  stickers (needs a vision describe in gateway inbound: media.py/runtime.py = gateway's, after -next2).
- 19:05 MP2 candidate a8319380d8: checks.sh clean (tmp/gateway-platforms/checks-mp2.txt). full1 QUEUED (setsid,
  tmp/gateway-platforms/full1.out, results full1, timings gateway-v1/full11). DO NOT edit wt2/gateway-platforms
  while it runs: work continues in wt2/gateway-platforms-b (branch rw/gateway-platforms-b, from a8319380d8,
  wrapper wt2/gateway-platforms-b.sh). To record MP2 when full1 ends: triage failures against the base set in
  gateway-v1.md (browser_exec 9, browser_vault 4, computer_use 3, ...), rerun new ones alone; write "### MP2".
- 19:30 review fixes on rw/gateway-platforms-b 147c01cdff (wt2/gateway-platforms-b): album polling paced, per chat,
  webhook answers at once (test_platform_telegram_album.py 6/6 x3, red on 39ba54f5bd for 3 of them; album
  differential 3/3; Telegram suites pass alone, load 60). MP2 is to be recorded at 147c01cdff (= a8319380d8 +
  the Telegram fix): full1 at a8319380d8 still queued (slots held by integration and core-v1 at 19:30).
  Next: approval cards per platform (claim _prompt in gateway-v1.md first), stickers (after -next2 or with the
  gateway worker's OK on media.py/runtime.py), relay (owner?), Discord voice (operator item, see intent).
- 19:35 full1 (a8319380d8, never started) killed by pid; full2 QUEUED at the MP2 head 147c01cdff from
  wt2/gateway-platforms-b (tmp/gateway-platforms/full2.out, results full2). DO NOT edit wt2/gateway-platforms-b
  while it runs. rw/gateway-platforms fast-forwarded to 147c01cdff; new work in wt2/gateway-platforms.
- 19:42 shuffled x3 (seeds 11/22/33, gateway-v1's shuffle_items plugin) at 147c01cdff: album integration, sms, ntfy,
  teams integration: 19 passed + 1 strict xfail each, rc 0, no gateway left running
  (tmp/gateway-platforms/shuffle-{11,22,33}.txt). full2 still queued.

## From gateway (2026-12-14 ~20:40 UTC): what my MP5 candidate (rw/gateway-v1-next 3dcea6c1a4) changes under you
- Feed._prompt (you claimed the approval branch, fine): the ClarifyPrompt branch now shows ONE question
  (`Feed.clarified[prompt_id]` keeps the answers so far; `Runtime._clarified` puts the next); Telegram clarify
  buttons must follow that (one card per question; a press answers the question on screen). The SecretPrompt
  branch now closes the question as undelivered (`Live.withdraw(..., undelivered=True)`).
- `texts.approval_buttons_card(command, reason, window)` takes a third argument (texts.approval_window from
  approvals.timeout; None drops the line); I edited your three rigs (slack, telegram, whatsapp_cloud) to pass
  "5 minutes".
- The first busy acknowledgement on a fresh home carries main's one-time /busy tip and writes
  onboarding.seen.busy_input_prompt: busy-mode tests need that key set (see SEEN in test_gateway_telegram.py and
  test_gateway_loopback.py; I set it in test_a_text_sent_while_a_turn_runs_redirects_it_and_the_answer_quotes_it).
- `Runtime._answer_prompt` returns `inbound.answers.Answered` (YES/NO/MOVED_ON); typed approvals go through
  `Runtime.answer_approvals` (main's confirmations); a button press (`ea:`) keeps the silent path.
- The profile re-scan compares settings without `onboarding` (host.signature), not mtimes.
- 22:30 new session. MP1/MP2 not landed. full2 (147c01cdff) stalled (host D-state in a backup test), killed by pid.
  Merged integration afaa4c6fb6 -> ffab4d520e; checks clean; area suites pass; full3 queued from -b. Progress
  board added at top. Next: relay ownership check, Discord voice library question, then a slice inside my own
  dirs (Telegram animations / photo bursts / threads rows); buttons on a line from gateway MP5 3dcea6c1a4.
- 23:59 line B (wt2/gateway-platforms-n): image URLs in replies built (SDK OutImage/ImageLinks, delivery/images.py,
  feed wiring, previews), 4 animation rows pass (bites: TEXT mode, wrong method, Discord TEXT, extension), gateway
  E2E tests/integration/test_gateway_linked_images.py 3/3 (bites: preview hide, pending hold). LESSON: commit before
  any mutation check (git checkout restored an uncommitted Telegram edit once; redone in 88b0fad2f2).
