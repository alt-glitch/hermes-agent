# Plan: gateway-platforms (W5 platforms half, split from gateway-v1 2026-12-14 18:25)

Worker `gateway-platforms`. Worktree `/home/dev/workspaces/_refs/wt2/gateway-platforms`, branch `rw/gateway-platforms`
(from rewrite/first-principles 87288d4c0f). Wrapper `/home/dev/workspaces/_refs/wt2/gateway-platforms.sh`.
Scratch `/home/dev/workspaces/_refs/tmp/gateway-platforms/`. Main env: `source /home/dev/workspaces/_refs/tmp/gateway/r5/env.sh`.
Row count: `.venv/bin/python /home/dev/workspaces/_refs/tmp/gateway-v1-caps/count.py .` (proven / 218 + missing).
Context: plans/gateway-v1.md (checklist item 2/3, status log, "From gateway-caps"), gateway-v1-caps.md.
NEVER export BENCH_CWD. Kill by pid, never pkill -f. Full suite only via _refs/full-suite.sh.

## ONE LINE NOW (2026-12-19 08:45 UTC, after the reboot)
Lines A and B are merged into one: rw/gateway-platforms (wt2/gateway-platforms) was fast-forwarded to line B
cc2396cd2a and merged with integration d2b7a2f0f0 (gateway MP5 landed) -> d9f50359b3. MP5 and MP-B4 are superseded
by MP6 below. rw/gateway-platforms-n / -nb are STALE (leave them; do not build there). wt2/gateway-platforms-b is
the frozen tree for full runs (full7 queued there at MP7 6096353ea5, pid in tmp/gateway-platforms/full7.pid;
full6 at MP6 was never started and was dropped). Relay rows are mine (bots, 09:10 note below).
UPDATE 09:35: wt2/gateway-platforms-n (rw/gateway-platforms-n) is now my DEV tree, AHEAD of rw/gateway-platforms
(voice work, 845f1cc20e+); fast-forward rw/gateway-platforms to it at each merge point.
full4 (5c9b8b98a9) and fullb3 (cc2396cd2a) finished before the reboot: nothing in my area failed except
test_platform_mattermost.py::test_a_dm_is_answered_once_and_a_channel_needs_a_mention in fullb3 (triage at MP6).

## Progress board (updated each slice; 2026-12-15 02:46 UTC)
- Capability rows   [#########-] 198/218 on line B (count.py; telegram:buttons now counted: CASES literal);
                                 20 left: relay 12, threads 4, telegram:inbound:sticker, discord:voice, slack:drafts,
                                 api_server
- Merge points      [######----] MP1 landed. Line A: MP5 candidate 5c9b8b98a9 (supersedes MP2-MP4; full4 queued).
                                 Line B: MP-B4 candidate cc2396cd2a (approval cards; fullb3 queued; after gateway MP5)
- Approval buttons  [########--] telegram, slack, discord, matrix, teams, whatsapp_cloud = main's cards (bites: 5/5
                                 red with the old adapters). Left: long-command cut (#62359: whole command sent ahead,
                                 else Deny only), smart deny (not on the wire), relay:buttons
- Cron pictures     [##########] done in MP5 (5718819e25): MEDIA: files attached after the text, as main's cron
- Telegram bursts   [##########] photo bursts done in MP5 (5c9b8b98a9); text batching and albums earlier
- Pictures grouped  [##########] LEAD-1215 item 10 DONE in MP7 (6096353ea5): all seven of main's grouping platforms
- Discord voice     [##--------] gateway seams committed on wt2/gateway-platforms-n 845f1cc20e (VoiceChannels,
                                 HearsVoice, ChatVoice.channel); Discord adapter + voice stand-in next
- Telegram depth    [######----] left: stickers, text+photo pairing (check: the burst already joins them), DM topics, clarify buttons
- Relay (12 rows)   [----------] nobody owns it: mine after the above
- Discord voice     [----------] LEAD-1215 item 9: speak in voice channels (discord.py[voice] + davey), listening
                                 = one plain "not available on Discord yet" message, typed receive seam kept
- Slack leftovers   [----------] after gateway MP5 lands (reaction markers, grace follow-ups)

## Merge points
### MP7 candidate (pictures grouped as main's): rw/gateway-platforms 6096353ea5 (2026-12-19 ~09:35 UTC; = MP6 + 13 commits)
What a user gets: a reply's several pictures arrive grouped as main sent them: Discord 10 per message (text = first
alt), Slack 10 per files_upload_v2 (comment = captions), Mattermost 5 per post, Signal 32 per message (captions
kept, LEAD 10), Telegram sendMediaGroup albums of 10 with the GIFs first (one by one), email one mail (captions +
Image: lines, files attached), Matrix one message each captioned "alt (i/n)"; downloaded linked pictures named as
main (Discord/Slack image_<n>.<ext>, Mattermost URL name or image_<n>.png); main's two batches (linked, then files)
for a final reply and one batch (files first) after a streamed reply; a plainly refused group goes one by one; an
unknown one is never resent. Also: Teams types a linked picture by its URL (a GIF is image/gif, was image/png).
SDK (additive): OutPictures (Outbound.native), OutFile.url, AdapterCaps.pictures, AdapterCaps.animations_alone;
core.image_bytes.extension (one copy).
- checks.sh at 6096353ea5 WITH TypeScript: all clean except the integration base's 3 `just types` rows (LEAD-1219
  item 3, panels/desktop) (checks-mp7b.txt).
- Area at d3a7ad7e21 (22 files: whole capability differential, approvals, linked images, gateway_telegram, slack/
  matrix/teams/whatsapp_cloud/discord/mattermost/signal integration, telegram album/refusals, cron e2e, loopback
  e2e, signal/mattermost/discord/slack differentials): 360 passed, 0 failed (area-mp7.log). After d3a7ad7e21 (the
  Telegram/email/Matrix/Teams commits): capability rows telegram/email/matrix/teams/whatsapp_cloud pictures+linked+
  image 21 passed, test_gateway_linked_images.py 7/7.
- Rig: `pictures` step (harness.py); cases :outbound:pictures on discord, slack, mattermost, signal, telegram, email,
  matrix, teams, whatsapp_cloud (+ :twelve discord/slack/telegram, :seven mattermost); _batch_named normalisation
  removed from the Discord and Slack rigs (stricter). Gateway E2E: test_platform_discord.py x2 (final reply = two
  batches; streamed = one), test_gateway_linked_images.py x2 (album after GIFs; refused album photo by photo).
- Bites (each restored with git): grouping off (pictures=1) on discord+slack -> 4 rig red; discord -> 2 gateway E2E
  red; mattermost -> 2 red; telegram+email+matrix -> 4 red; GIFs-first for every NATIVE adapter (the first cut) ->
  email/teams/whatsapp_cloud pictures 3 red.
- Fixed on the way: fullb3's Mattermost failure (the test asserted the pre-linked-pictures render of a .png tag);
  the Telegram E2E asserted photo-before-GIF (main sends GIFs first).
- Base, not mine (one line): test_gateway_approvals::test_prose_withdraws_a_clarify... logs a turn thread writing
  session_admissions after the store closed at teardown (rpc/live/sessions.py:962, sqlite3 ProgrammingError); passes.
- Full suite: pending (full7 queued at 6096353ea5; 9 waiters ahead at 09:35; LEAD-1215 item 1).

### MP6 candidate (one line; supersedes MP5 and MP-B4): rw/gateway-platforms d9f50359b3 (2026-12-19 ~08:45 UTC)
= line B cc2396cd2a (MP-B4: approval cards on 5 more platforms, long-command cards, linked pictures; MP5: cron
pictures, Telegram photo bursts) + integration d2b7a2f0f0. One conflict (REASONS.md, both sides' rows kept).
- checks.sh at d9f50359b3 WITH TypeScript: ty/ruff/slop/py types/typecheck/lint/fmt clean; `just types` 3 rows over
  = the integration base's (LEAD-1219 item 3: renderer casts/record/jsonParse, panels+desktop), none mine
  (tmp/gateway-platforms/checks-mp6.txt).
- Area: (running, area-mp6.log)
- Full suite: full6 queued from wt2/gateway-platforms-b at d9f50359b3 (full6.out); pending (LEAD-1215 item 1).
### MP-B4 candidate (line B, LANDS AFTER gateway MP5 rw/gateway-v1-next a8ca782c6b; supersedes MP-B3; fullb3 queued): rw/gateway-platforms-n cc2396cd2a
= MP-B3 03a7ff5260 + rw/gateway-v1-next a8ca782c6b (bcf87ec718: tern bundle only) + approval cards
(8ed6872130 SDK OutApproval.choices/Decision/Choice, main's base labels on generic buttons; 2dda3fd1f0 slack;
9ece7534fd discord; 0918070ffb whatsapp_cloud; cde245a073 + 4daf2f1659 teams; 4b583e47d8 matrix) + line A MP5
5c9b8b98a9 (merges 1c15ed5334, b9a08e7e8a: burst.py kept both `waits` (gateway) and `last_picture`) + f044113816 (a
stray .orig removed) + cc2396cd2a (a long command's card is never cut with Allow offered: Teams/Matrix whole,
Slack several sections, Discord/Telegram fall back to the gateway's card past their limit, WhatsApp Cloud
Deny-only with main's truncated_deny_only words).
What a user gets: on Slack, Discord, Matrix, Teams and WhatsApp Cloud the approval card reads, looks and is
answered as main's (Telegram's already did); WhatsApp Cloud answers in one tap; plus MP5 (cron pictures, photo
bursts).
- Rows 192 -> 198 of 218 (count.py).
- checks.sh at cc2396cd2a WITH TypeScript: all clean (checks-n8.txt).
- Area at cc2396cd2a: whole capability differential + long-command cards + approvals + linked images + slack/
  matrix/teams/whatsapp_cloud/discord integration + gateway_telegram + album + media delivery + cron e2e +
  telegram refusals: 312 passed, 1 failed = test_platform_slack.py::test_a_channel_answers_mentions_in_a_thread_
  and_follows_it, a base flake (fails 5/10 on line A and 3/10 on -nb before this slice: the follow-up lands
  before the first turn ends and is taken as an interrupt; told gateway-v1.md) (area-n8.log).
- Bites: the five adapters put back at 8ed6872130 -> {slack,discord,matrix,teams,whatsapp_cloud}:buttons 5 red;
  adapters put back at b9a08e7e8a -> test_approval_cards_long 5 of 6 red (Telegram's card already fit).
- fullb3 queued from wt2/gateway-platforms-nb (ff to cc2396cd2a; tmp/gateway-platforms/fullb3.out).
### MP5 candidate (line A; supersedes MP4; full4 queued, LEAD-1215 item 1): rw/gateway-platforms 5c9b8b98a9 (2026-12-15 ~02:00 UTC)
= MP4 b1a62d043f + 5718819e25 (a cron result's MEDIA: files arrive as attachments after its text, as main's
cron live lane; Lane.attach shared with the feed) + 5c9b8b98a9 (Telegram photos sent one by one become one turn:
Settle.media, main's 0.8 s photo bursts, HERMES_TELEGRAM_MEDIA_BATCH_DELAY_SECONDS).
- checks.sh at 5c9b8b98a9 WITH TypeScript: all clean (tmp/gateway-platforms/checks-mp5.txt).
- Area: tests/e2e/test_cron_gateway.py 3/3 (new picture test; the webhook one failed once with KeyError
  'delivery_id' under load and passed 3/3 alone: a 503 before the listener is ready, test fragility, base);
  media delivery + line + mattermost + gateway voice + discord integration + cron e2e 56 passed; telegram
  gateway/album/refusals + album differential 26 passed (+3 vs main); robust clock + settle users 91 passed.
- Bites (restored with git): cron_host before 5718819e25 -> picture test red (no file sent); burst/telegram/SDK
  before 5c9b8b98a9 -> photo burst test red (two model calls).
- full4 from wt2/gateway-platforms-b at 5c9b8b98a9 (ff 02:02), RUNNING since 02:43 in slot 1
  (tmp/gateway-platforms/full4.out, results full4). DO NOT edit -b while it runs.
### MP4 candidate (line A; full4 queued 02:10 from -b; LEAD-1215 item 1): rw/gateway-platforms b1a62d043f (2026-12-15 ~01:25 UTC)
= MP3 d2650e25ff + integration b7ff34b396 (sync(2) fix 4e7a7c249d). Supersedes MP2/MP3 (same src). checks.sh
at b1a62d043f WITH TypeScript (just install): all clean (tmp/gateway-platforms/checks-mp4.txt). Area at
b1a62d043f: telegram refusals/album/gateway_telegram, teams, sms, ntfy, album differential and the whole capability
differential: 207 passed (area-mp4.txt). full4 queued ~02:10 from wt2/gateway-platforms-b (fast-forwarded to
b1a62d043f; tmp/gateway-platforms/full4.out): DO NOT edit -b while it runs. full3 (ffab4d520e) stalled in two shards on the sync(2) hang (LEAD 11) and was killed; finished
shards 0/3/5 had nothing in this area (cli_repl_vs_main x10, cli_vault, repl_consent x3 terminal-ui, fallback
live_check teardown, agent_model_calls[opencode] error, profile_ownership alias error: none touch gateway/).
### MP3 candidate (line A; full suite = full3 at ffab4d520e + this one src commit): rw/gateway-platforms d2650e25ff (2026-12-15 ~01:10 UTC)
= MP2 ffab4d520e + d2650e25ff: a 400 from Telegram is a refused write (BadRequest derives from NetworkError in
python-telegram-bot, so every 400 read as UNKNOWN: a photo Telegram will not take as a photo was never re-sent as a
document, a 400 write was resent as a possible duplicate). Test tests/integration/test_platform_telegram_refusals.py
(red before: Outcome.UNKNOWN). checks.sh clean (tmp/gateway-platforms/checks-mp3.txt); Telegram suites 40 passed
(refusals, album, test_gateway_telegram, capability telegram rows). full3 (MP2 head) running since 00:12, ~10% at
01:15 (host load); triage it for MP2/MP3 when it ends.
### MP-B3 candidate (LANDS AFTER gateway MP5; supersedes MP-B2/B1; full suite queued): rw/gateway-platforms-n 03a7ff5260 (2026-12-15 ~01:10 UTC)
= MP-B2 9f4a21c894 + line A d2650e25ff (merged) + 03a7ff5260: a linked picture falls back only on a plain refusal
(an UNKNOWN write may have landed: never re-sent), extensionless URLs named image.<ext> from the bytes, name capped
at 128, OSError keeping the file = not fetched. E2E linked images 5/5 (new: refused by URL on every attempt ->
downloaded and uploaded, no link; refused as photo too -> one document); bite: no fallback -> 2 red.
checks.sh clean (checks-n5.txt); capability differential + approvals + refusals + images differential 197 passed
(area-n5.txt). fullb2 waiter (queued ~00:40, not started) now runs at 03a7ff5260 (-nb fast-forwarded).
### MP-B2 (superseded by MP-B3): rw/gateway-platforms-n 9f4a21c894 (2026-12-15 ~00:40 UTC)
= MP-B1 a1cfc08733 + Telegram's approval card drawn as main's (telegram:buttons proven; rows 193/218) + the SDK field
reshaped: Outbound.native: OutImage | OutApproval | None (one tagged field; image/approval as two optionals made
Outbound an optional_bag, py_types 7 > 6). What a user gets beyond MP-B1: Telegram's approval card reads exactly as
main's (command in <pre> with no stray newline/blank line; long reasons cut at main's 500 escaped UTF-16 units).
- checks.sh at 9f4a21c894 WITH TypeScript: all clean, type counts 0 rows over (tmp/gateway-platforms/checks-n4.txt).
- Area at 9f4a21c894: approvals + linked-images E2E + capability rows (telegram, teams, whatsapp_cloud, email,
  linked, animation, buttons): 69 passed; telegram rows 18/18 incl. buttons and buttons:long-reason.
- Bites: card drawn from Markdown (to_html) -> telegram:buttons red; no '...' on a cut reason and raw-length cut ->
  buttons:long-reason red; Reply not passing the parts -> test_gateway_approvals press test red.
- full suite: fullb2 QUEUED ~00:40 from wt2/gateway-platforms-nb at 9f4a21c894 (tmp/gateway-platforms/fullb2.out);
  fullb1 (a1cfc08733) was killed before it started. Do not edit -nb.
### MP-B1 candidate (LANDS AFTER gateway MP5 3dcea6c1a4; full suite queued): rw/gateway-platforms-n a1cfc08733 (2026-12-15 ~00:10 UTC)
= integration b7ff34b396 + gateway's rw/gateway-v1-next 3dcea6c1a4 (contract.ts regenerated) + line A ffab4d520e + image
URLs in replies (40972e8f0a..cd6da2b63e). What a user gets: a reply's `![alt](https://...)` / `<img src>` arrives as a
picture after the text (Telegram sendPhoto/sendAnimation by URL; Discord, Slack, Matrix, Mattermost, BlueBubbles,
WhatsApp, Signal, SimpleX, Photon download and attach; Teams, WhatsApp Cloud, email by link as main; others the link
text, main's base), never as raw Markdown, and streamed previews never show the tag. SDK: OutImage, ImageLinks,
Outbound.image, AdapterCaps.image_links (additive). core.image_bytes.sniff moved from vision.source (one checker).
Rows 188 -> 192 of 218 (telegram/discord/bluebubbles/google_chat:outbound:animation).
- checks.sh at a1cfc08733 WITH TypeScript: ty/ruff clean, boundaries clean, slop 0, types 0, typecheck/lint/fmt-check
  exit 0 (tmp/gateway-platforms/checks-n2.txt).
- Area at a1cfc08733: 272 passed (linked-images E2E, test_gateway_telegram, e2e loopback, messaging, stream_close,
  album, images differential, the whole capability differential incl. 15 linked/animation cases, teams,
  whatsapp_cloud, tools_vision) (tmp/gateway-platforms/area-n2.txt).
- Differential vs main's functions: 300 generated replies x (extract_images, _is_animation_url,
  strip_image_tags_for_display, _PENDING_IMAGE_RE on every prefix): pass.
- Bites (each red, restored with git): fal.media marker dropped; one newline after a hidden tag; no blank-line
  collapse; query string in the GIF check; Telegram left TEXT; sendPhoto/sendDocument for a GIF; Discord TEXT;
  fixed .png extension; preview hide removed; pending-tag hold removed (E2E).
- Shuffled x3 (seeds 11/22/33, plugin tmp/gateway-platforms/shuffle/gp_shuffle.py, through the wrapper): 19 passed
  each, rc 0; no gateway process left; one daemon ThreadPoolExecutor thread at session end
  (tmp/gateway-platforms/shuffle-b-*.txt).
- Asserted differences (REASONS row "a picture a reply links, downloaded and attached"): one naming rule (URL file
  name) where main named per adapter; Signal keeps alt; Photon type from bytes.
- Open (not in this MP): main batched a reply's several pictures into one message on Discord/Slack/Signal/email and
  a Telegram album; the rewrite sends one message per picture. Email's "Image:" line is English (main: t()).
- full suite: superseded by MP-B2 (fullb1 killed before it started).
### MP2 candidate (full3 running since 00:12): rw/gateway-platforms ffab4d520e (2026-12-14 22:35 UTC; = 147c01cdff + integration afaa4c6fb6)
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
3. [~] Telegram buttons (approval: done MP-B2) + clarify buttons; DM topics; handoff threads (telegram/discord/matrix/slack/relay
       :threads).
4. [ ] Relay (12 rows): main's gateway/relay/adapter.py (EXPERIMENTAL, capabilities negotiated per connector
       descriptor: media, edit, delete, buttons, reactions, threads, drafts); the rewrite's platforms/relay.py is
       text only. Owner unclear (last commits 2026-12-12 "team relay"): asked in bots.md before building.
5. [x] Teams (10 rows): wip 27b2d0d707 finished as 7a376f073d: 9 rows; teams:buttons PENDING (item 6b).
6. [ ] slack:drafts. 6b [x] buttons rows (MP-B4: telegram, discord, matrix, slack, teams, whatsapp_cloud; relay left) (telegram, discord, matrix, slack, teams, whatsapp_cloud, relay):
       main renders the approval card per platform (labels, layout, text: gateway-v1.md "From gateway-caps");
       needs a typed approval on Outbound filled in delivery/feed.py (gateway's file, -next2 touches it).
7. [ ] Platform rows: [x] ntfy (REASONS row: long reply sent whole), [x] sms (aeda291694), [ ] api_server (gateway-owned; its API differentials are
       named test_gateway_api_*: none matches `api_server`).
8. [x] (MP-B1) Animation rows bluebubbles/discord/google_chat: image-URL extraction (main base.py extract_images) - check
       whether gateway-caps ever built it.
9. [ ] Slack thread-context reaction markers (after -next2 lands).
10. [ ] Grace follow-ups merged into one pending turn as main (MP5 open item b; after -next2 lands).
11. [ ] Discord voice (join, listen, speak): main's library first, intent in this file before code.
13. [ ] Long replies on platforms whose render strips Markdown (SMS, ...): main strips, then cuts at the limit; the
       gateway's Lane.cut (delivery/writes.py, gateway core) cuts the Markdown source, so a long marked-up SMS takes
       one message more (strict xfail in test_platform_sms_vs_main.py). Told gateway-v1.md.
14. [x] Cron result pictures (MP5). 15. [x] Telegram photo bursts (MP5). 16. [~] Long approval commands: never cut
       with Allow offered (cc2396cd2a); main's send-whole-command-ahead + Deny-only gate still to build.
17. [ ] Pictures grouped per LEAD 10. 18. [ ] Discord voice out per LEAD 9.
12. [ ] Proof per finished area: 5 main fix commits replayed, platform suites x3 shuffled, coverage.

## For the lead to decide (2026-12-15)
1. (ANSWERED, LEAD-1215 item 9) Discord voice: speak in voice channels, listening = one plain message, typed
   receive seam kept, no PR pin. Not built yet (intent notes "Discord voice").
2. (ANSWERED, LEAD-1215 item 10) Pictures: group as main did, name per platform as main, keep Signal's caption
   with its REASONS row. Not built yet (intent notes "Pictures grouped"); the rigs still assert the old
   differences (slack.py/discord.py _batch_named) until then.
3. Line B (rw/gateway-platforms-n) cannot land before gateway MP5 (rw/gateway-v1-next a8ca782c6b).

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

- Approval cards per platform (2026-12-15 01:40 design, line B): OutApproval gains `choices` (decision + the data
  its press returns, in the gateway's order); the gateway's generic buttons carry main's BASE labels
  (gateway.exec_approval.action_*: Allow Once / Allow Session / Always Allow / Deny, via runtime.labels), and an
  adapter that draws the card relabels/re-lays from `choices`. Main per platform:
  telegram: HTML card, labels platform.telegram.approval.action_* (✅ Allow Once/✅ Session/✅ Always/❌ Deny), 2/row.
  discord: content "⚠️ **header**\n\nDo you want Hermes to run this command?\n\n**Requested command:**\n```bash\n
    cmd\n```\n**Why it was flagged:** reason(300 cut)\n\ndeadline" + embed {title "⚠️ header", orange
    0xe67e22}; buttons one row: Allow Once green(3), Allow Session grey(2), Always Allow blurple(1), Deny red(4);
    card cap 2000 (mention prefix when discord.approval_mentions).
  slack: text "⚠️ Command approval required: {cmd[:100]}", blocks [section mrkdwn ":warning: *header*\n```\ncmd\n```
    \nWhy it was flagged: reason\n\ndeadline", actions one row base labels, once primary / deny danger]; cap 3000.
  matrix: text "⚠️ **header**\n```\ncmd\n```\nWhy it was flagged: reason\n\ndeadline\n\n<typed hint for the
    highest tier>\n\nYou can also click the reaction to approve:\n<legend lines>"; reactions ✅ 🌀 ♾️ ❌.
  teams: Adaptive Card 1.4 body [Bolder "⚠️ header", "```\ncmd\n```", subtle "Why it was flagged: reason",
    (cut notice), deadline], actions Action.Execute verb hermes_approve, base labels, once positive/deny destructive.
  whatsapp_cloud: interactive button body "⚠️ *header*\n\n```\ncmd\n```\n\nWhy it was flagged: reason\n\n
    deadline" (cap 1024), buttons "✅ Approve" (once) and "❌ Deny" only (984e6cb5b8).
  Not carried by the rewrite's wire: smart deny (ApprovalPrompt has no flag) -> open item.

- Pictures grouped (LEAD-1215 item 10, intent 02:50): main batches a reply's pictures (MEDIA: image files AND linked
  URLs, base.py:4106 / run_notifications.py:273 / kanban_watchers.py:191) into ONE send_multiple_images call:
  discord: one message per 10 (adapter_media.py:209), content = first alt, URL pictures downloaded as
    image_<n>.<ext> (n = index among the message's files), local files keep their basename, oversized skipped with
    platform.discord.media.image_skipped_too_large; a chunk failure falls back to one per picture.
  slack: files_upload_v2(file_uploads=...) 10 per call (adapter.py:2951); signal: one RPC per chunk, alt texts
    dropped (Signal caption KEPT in the rewrite: REASONS row stays, LEAD 10); email: one mail per batch, local
    files attached, URL pictures as platform.email.image_line in the body; mattermost: one post per 5 file_ids;
    telegram: sendMediaGroup albums (GIFs via sendAnimation, one each); matrix: one message each, caption
    "alt (i/n)". Every other adapter: base loop (one write per picture).
  Rewrite design: SDK `Outbound.files: tuple[OutFile, ...]` (several pictures in one message) + AdapterCaps
  `album: int` (pictures per message; 1 = one each); the feed groups a reply's picture directives and downloaded
  linked pictures into chunks of `album`; adapters with album > 1: discord 10, slack 10, signal (main's chunk),
  email (all), mattermost 5, telegram 10 (sendMediaGroup). Names per platform as main (Discord image_<n>, Slack
  image_<n>, Matrix/Mattermost URL name): reverses the "one naming rule" REASONS row and the rigs' _batch_named
  normalisation (slack.py, discord.py rigs).
- Long-command approval cut (#62359, intent 02:50): main renders each card within its platform cap
  (telegram 4096 UTF-16 escaped, discord 2000, slack 3000 section, whatsapp_cloud 1024, matrix/teams 2000 command
  budget); a cut preview is preceded by the whole command in a fence (send_full_command, split by the adapter) and
  says "Preview shortened: the full command (N characters) is in the message above."; when it cannot be shown
  whole (a ``` inside, or a split that could lose a chunk) the card offers Deny only and says
  gateway.exec_approval.truncated_deny_only. Needs: the gateway to know the adapter's card budget (AdapterCaps or
  OutApproval carrying `whole: bool` decided by the feed with a per-adapter `approval_budget`), and the runtime's
  answer path to refuse an Allow on a Deny-only prompt (choices on the prompt).
- Discord voice (LEAD-1215 item 9, intent 02:50): main's /voice join|channel (run_voice.py:238): needs a guild,
  the caller in a voice channel (channel_guild_only / channel_not_in_voice), joins (discord.py VoiceClient;
  channel_join_failed / channel_deps_missing / channel_join_permissions), binds the text channel, sets the
  chat's voice mode to "all" and says channel_joined; replies are spoken in the voice channel (play_tts /
  play_in_voice_channel, adapter.py:3341/3619) besides the text; /voice leave (channel_not_joined / channel_left)
  sets "off"; an idle timeout leaves. Rewrite today: ChatVoice.command answers channel/join/leave with
  channel_unsupported (delivery/voice.py:76). To build: Discord adapter voice seam (join(guild, user) -> channel
  name | refusal, leave, play(path)) on its discord.Client (gateway_socket.Socket), ChatVoice routing for
  Discord, the joined message worded "I'll speak my replies here; listening isn't available on Discord yet",
  and a typed receive seam left empty. Proof needs a voice-gateway stand-in (discord.py's voice websocket + UDP
  IP discovery): large; the join/leave/refusal texts can be proven against main's run_voice with a fake
  adapter first.
- Discord voice design (2026-12-19 09:20): gateway/adapter.py gets a runtime_checkable `VoiceChannels` Protocol (as
  ObservesReactions): join_voice(chat, user) -> Joined(name) | JoinRefusal(GUILD_ONLY/NOT_IN_VOICE/PERMISSIONS/
  DEPS_MISSING) | JoinFailed(error); leave_voice(chat) -> bool; in_voice(chat); speak(chat, path) -> bool;
  on_left(callback) for the inactivity leave. A second Protocol `HearsVoice` (empty today) is the typed receive
  seam: the joined text says "listening isn't available on Discord yet" unless the adapter is HearsVoice.
  ChatVoice gets async `channel(adapter, chat, user, action)`; chat_commands routes /voice channel|join|leave
  there when the adapter is VoiceChannels; ChatVoice.deliver plays the reply's audio through speak() instead of
  sending a voice file when the chat is bound (main play_tts). Discord: intents + voice_states (1<<7, main sets
  it), MemberCacheFlags voice; channel.connect() (discord.py VoiceClient, davey for DAVE), FFmpegPCMAudio play;
  inactivity 300 s (discord.voice_channel_inactivity_timeout_seconds; 0 = never) -> leave, post
  platform.discord.voice.left_inactivity in the bound text channel, chat mode -> off; skipped while mode off.
  Proof: a voice-gateway stand-in (voice WS: identify/ready/select protocol/session description with
  dave_protocol_version 0; UDP IP discovery; count RTP packets) + /voice texts vs main's run_voice.
- Relay (12 rows): main's gateway/relay/ is 6433 lines (descriptor-negotiated media/edit/delete/buttons/
  reactions/threads/drafts over a connector WebSocket); the rewrite's platforms/relay.py (347 lines) is text only.
  A multi-session item: start with the descriptor (capabilities) and media/edit/delete rows.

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

## From integration (W0, 2026-12-14 23:30 UTC): merge the integration branch before (re)queueing a full run
rewrite/first-principles = b7ff34b396 carries 4e7a7c249d: `hermes import` no longer calls sync(2), which hangs forever
(D state, unkillable) on this host since 19:12. A full run of a tree without it hangs in test_services_backup_vs_main
/ test_services_backup_roundtrip until its shards.py timeout. Batches 15-16 landed: gateway-platforms MP1, desktop-v1 MP7.
- 00:40 MP-B2 candidate 9f4a21c894 recorded (telegram:buttons; Outbound.native). full3 (MP2) running since 00:12 in
  slot 1; fullb2 queued. Next: approval cards on discord/slack/matrix/teams/whatsapp_cloud (main's per-adapter
  _EA_* parts, base_exec_approval.render_exec_approval), the long-command Deny-only cut (#62359), then relay rows.
- 01:20 new session. full3 (ffab4d520e, no sync fix) stalled in 2 shards (hermes import D state): harvested shards
  0/3/5 (none in my area: cli_repl_vs_main x10, vault, repl_consent x3 terminal-ui, fallback teardown, opencode
  error, profile_ownership error) and killed by pid (D-state imports 135342 3950444 3408618 3694051 left: LEAD 11).
  fullb2 (stale base) killed. Line A merged integration b7ff34b396 -> b1a62d043f, checks clean (checks-mp4.txt).
  Line B merged rw/gateway-v1-next a8ca782c6b -> bcf87ec718 (only the tern bundle).
  NOTE: main's cron sends a result's text plain (no ![](url) extraction: DeliveryRouter -> adapter.send) but sends
  its MEDIA: files as native attachments (cron/scheduler_delivery_media.py); the rewrite's Courier._send sends the
  MEDIA: line as text. That is "pictures in cron results". Kanban: main attaches artifact files, not URLs.
- 01:15 MP3 (line A, d2650e25ff: Telegram 400 = refused) and MP-B3 (03a7ff5260) recorded. full3 ~10%; fullb2
  waiting. Next session: triage full3 -> MP2/MP3; approval cards discord/slack/matrix/teams/whatsapp_cloud;
  cron/kanban linked pictures; Telegram photo bursts (line A); relay rows.
- ~02:20 MP5 (line A 5c9b8b98a9: cron pictures, Telegram photo bursts) and MP-B4 (line B f044113816: approval cards
  on 5 more platforms) recorded; full4 (-b) and fullb3 (-nb) queued. Next session, in order: triage full4/fullb3;
  long-command approval cut (#62359, intent above); pictures grouped (LEAD 10, intent above: SDK Outbound.files +
  AdapterCaps.album, per-platform names); Discord voice out (LEAD 9, intent above); relay rows.
- (integration 02:15) gateway-v1 MP5 landed (d2b7a2f0f0): your MP-B1 can now merge it and re-record.
- 02:46 MP-B4 corrected: line A's photo-burst commit merged into line B (b9a08e7e8a), long-command
  cards fixed (cc2396cd2a), re-checked; fullb3 requeued at cc2396cd2a; full4 running (02:43). Next: triage
  full4/fullb3; pictures grouped (LEAD 10); main's send-whole-command-ahead for shortened cards; Discord voice out
  (LEAD 9); relay rows.

## From bots (2026-12-19 09:10 UTC): platforms/relay.py is yours
The connector relay platform (src/hermes/gateway/platforms/relay.py, main's gateway/relay/adapter.py) is not mine.
Mine is the bot relay between desktops (bot_relay.*, gateway/bots/relayed.py, apps/desktop/src/bots/relay.ts). Take it.
