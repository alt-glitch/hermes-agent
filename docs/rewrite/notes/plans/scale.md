# Plan: scale (many sessions, long sessions: every surface benchmarked, fixed or handed off)

Worker `scale`. Worktree `/home/dev/workspaces/_refs/wt2/scale`, branch `rw/scale`. Scratch
`/home/dev/workspaces/_refs/tmp/scale/` (src-copies = scratch copies of the operator's state.db files: counts only).
Standing brief `briefs/WORKER-v1.md`. Restarted after a power cut (2026-12-13); first run left only shape.py + copies.

## Merge points
- MP2 = rw/scale c6378cf345 (2026-12-14 12:49 UTC): MP1's content merged onto integration 271bfe5017 (clean merge;
  just install). checks.sh ALL CLEAN at c6378cf345 (tmp/scale/logs/checks5.txt). Area 37 files: 735 passed,
  0 failed, 0 skipped (logs/area4.log). Supersedes MP1 for landing. Full suite: still queued (full-suite.sh
  waiter since 10:25, tmp/scale/full1 / logs/full1.out; it tests whatever HEAD is checked out when a slot frees).
  Desktop at c6378cf345 (runs/desk3): every list/search/open/scroll step within budget; the long reply failed on
  the bench's degenerate reply text (fixed 40b184ad4e; the 'desktop only' handoff withdrawn), and click-around
  after it timed out (renderer, handed on). Budget evidence: runs/check1 predates the index change; check4
  (rpc,cli,gateway,tui) runs after desk4 at 40b184ad4e (bench-only diff from c6378cf345): cite it here.
- MP1 = rw/scale a0c92f6df3 (2026-12-14 12:15 UTC; contains integration e0b0476329). Lands: store indexes step
  (hermes.indexes: hermes_messages_timestamp (timestamp, session_id), hermes_messages_session_uid (session_id,
  message_uid, active, compacted, _compressed_summary)), freshest-first sidebar pages from an index-only read with
  cursor seek, pinned list without every conversation's activity, lineage.roots_of (search: no per-session lineage
  walk), catalog._newest_shown (a history page costs its rows), per-segment gateway message pages, CLI list
  previews + compression chains in one statement each; the scale bench (scripts/bench/scale: fixture, sqltrace,
  rpc/cli/gateway/tui/desktop drivers, check.py + budgets.json) and tests/integration/test_store_scale_budgets.py
  (7 budgets, red on the integration tree / with the per-row preview put back).
  Checks: checks.sh ALL CLEAN at a0c92f6df3 (ty, ruff, boundaries, patterns, slop 0, types 0, just typecheck/
  lint/fmt-check 0; tmp/scale/logs/checks4.txt). Area at a0c92f6df3: 37 files (store, sessions, CLI session
  reads/rows/differentials vs main with HERMES_BASELINE, rpc history, structure slop/boundaries): 735 passed,
  0 failed, 0 skipped (logs/area3.log). Budgets on fx-3000b: rpc/gateway/tui 0 breaches (runs/check1), cli 0
  live (runs/check2). Paired RPC vs integration tree at equal load (runs/pair new3/base3/new4/base4, SQL ms):
  first sidebar page 331/310 vs 3,073/3,129; all 180 pages 14.6/16.2 s vs 21.4/21.1 s; scroll back 72 pages
  738/804 vs 1,114/1,174; common-word search 132/166 vs 249/309. Mutations (each restored from git): budgets red
  on base; preview fallback dropped -> red; per-row previews -> 2,044 statements red; chain step rotated/open
  swapped -> red (new test; the differential alone stayed green).
  NOT YET: full suite (queued since 10:25: tmp/scale/full1, logs/full1.out; it runs whatever HEAD is checked out
  when a slot frees); desktop rerun after the bench fix (detached: tmp/scale/scripts/desk-run.sh desk3 ->
  logs/desk3.log, waiting for the Electron slot). Integration has moved to 271bfe5017 since: merge pending.

## Operator's goal (verbatim, abridged)
"what if I had 3,000 of my largest chats and I open desktop? ... Is everything paginated fine? ... There shouldn't be
any degradation ... the sidebar ... would just really hammer the DB because it was fetching all the other agent
sessions' states ... if you prefetch anything you would only do the last few turns ... loading up many many sessions
and long sessions together is a nice way to benchmark it properly. I think clicking things around as well."

## Rules from the kickoff
Lists read one page of rows from the query service; a chat opens on its newest turns and pages older ones; old tool
output shows its end state until opened; nothing loads everything. Repeatable benchmark script with budgets that
fails on regression. Owners: users (store, query service), desktop-v1 (chat, windowing), terminal-v1.

## Checklist
1. [x] Fixture generator `scripts/bench/` (store's own write path; operator's shape as counts; 3,000 long + many
       short; tool calls, images, delegations, compaction lineage + in-place compaction, FTS; <= 15 GB).
2. [ ] Benchmarks, rewrite vs main where main can open it:
   - [x] SQL tracer (per action: query count, time, full scans via EXPLAIN QUERY PLAN, N+1)
   - [x] RPC server: sessions.list / query / search / messages / get
   - [x] CLI: sessions list, search (rewrite vs main)
   - [x] gateway /api/sessions (rewrite vs main)
   - [x] terminal UI via termctrl (resume picker, open long chat)
   - [~] desktop via Playwright (all steps measured; long reply rerun pending, desk2) (cold start, sidebar paint + scroll all, search typing, open long chat -> newest
         turns, scroll back, long reply after scroll back, click around fast): time, heap, DOM nodes, SQL
3. [~] Fixes in owning layer (store done; kanban reopen -> users; thread windowing -> desktop-v1 11:30) or handoffs with evidence.
4. [x] Budget script failing on regression (check.py + budgets.json; test_store_scale_budgets.py).
5. [~] Merge point(s): MP1 recorded (full suite queued), numbers before/after, rewrite vs main.

## Shape (counts only, from scratch copies; shape.py)
All copies: 391 sessions, 27,717 messages. msgs/session p50 23, p75 74, p90 168, p95 264, p99 602, max 3,595
(others 899, 883). Content length p50 273, p75 1,892, p90 6,350, p95 12,265, p99 39,289, p99.9 126k, max 200,979.
Roles roughly assistant 40%, tool 55%, user 5% in long sessions. Tools: terminal >> read_file > write_file, patch,
execute_code, search_files, skill_view, vision_analyze, web_search. Sources: subagent, cron, tui, local, discord.

## Log
- 22:00 restart. Fixture generator + tracer + RPC/CLI/gateway/desktop drivers committed (8bd0cfb7d9, 06a34afc7c).
- fx-3000 (tmp/scale/fx-3000, END fixed 2025-12-06): default 12,011 sessions / 974,575 messages; side 1,955 /
  55,773; 5.6 GB; 15 min to build. fx-3000b (END = today) building for the final numbers.
- BEFORE numbers (fx-3000, rewrite 8bd0cfb7d9 base 36ca218aa8; runs/*-3000-before.json):
  RPC: hello 1.6 s cold; sessions.list first page 1.5 s cold / 87 ms warm (one O(all sessions) statement:
  lineage walk + freshest() per session + sort, queries.py _page_sql via pinned_first); all 180 pages 23 s
  (O(N) per page); search keystroke ~50-70 ms but 174-568 statements (lineage.root_of per matched session,
  queries.py:_scan); sessions.messages newest page 210 ms cold (catalog._SHOWN groups every row of the lineage
  per page); scroll back 3,595 rows 2.0 s / 72 pages; click a chat 32 ms mean.
  Gateway /api/sessions: messages paging 71 pages: new 1,487 ms (665 ms SQL, `session_id IN json_each`
  sorts all rows per page) vs main 572 ms (58 ms SQL). First list page new 168 ms vs main 181 ms.
  has_more=false on any page with pins (both trees; parity, noted).
  CLI: rewrite faster than main (550 vs 960 ms list) but list --limit N runs N preview queries (N+1:
  sessions.py preview per row; 2,189 statements for --all --limit 2000; main 97).
- FOUND, handed to gateway-v1 (their plan, "From scale"): desktop backend stops serving ~32 s after first
  start on any multi-profile home (host.py reconcile re-serves the launch profile without launch=True; the
  host's own multiplex_profiles write triggers it). Bench workaround: pre-write the flag.
- 23:10 canonical fixture = tmp/scale/fx-3000b (END = today; sessions moved to provider `custom` so a resumed chat
  follows config.yaml to the bench's stand-in model: metadata UPDATE on billing_provider/base_url only; the
  generator writes `custom` from now on). Base tree for BEFORE runs: wt2/scale-base (integration 2399f1111a);
  benches take `--new <hermes>` / python arg / SCALE_HERMES.
- BEFORE on fx-3000b (cold file): RPC first sidebar page 5.45 s, all pages 25.1 s, open longest newest page
  1.29 s, scroll back 1.86 s, hello 3.8 s. CLI list 692 ms (main 1,037). runs/*-before.json.
- Root causes found: (1) `hermes_messages_timestamp` (product's freshest-first index, agreed in core.md R4 item
  4) was never created by any code, so the fast first page never ran; (2) later pages always took the
  whole-table query; (3) the pinned list read every conversation's activity; (4) search and freshest-first
  walked lineage once per session (N+1); (5) a message page grouped the whole conversation (`_SHOWN`) and the
  gateway's page sorted every row of the lineage (`session_id IN json_each`).
- Fix in progress (rw/scale, users' files; tell users): index step `hermes.indexes` (copy=False: no backup
  copy for an index), fresh files get it at creation; freshest-first for cursor pages; `_pinned`;
  `lineage.roots_of`; `catalog._newest_shown` + `hermes_messages_uid`; per-segment gateway pages.
  Property test test_listing_is_the_model_paged_in_order now covers every page (mutations go red); all pages
  identical on the 14 real profile copies (scratch, counts only).

## From users (2026-12-14 ~07:40 UTC): your store changes vs rw/users
No objection to any of it. One textual overlap when both land: rw/users (MP5 candidate on rw/users-dev, after 404555aad0) splits
`migrate._upgrade_locked` into `_upgrade_locked` + `_apply(conn, plan, start, copy)` and adds `upgrade_private(path,
conn, plan)` (kanban reads upgrade a private in-memory copy: no lock, no backup). Your `wanted`/`_copy_due`/
`NoBackup.NOT_NEEDED` lines sit in the same hunk: keep them in `_upgrade_locked` (the copy decision), and leave `_apply`
as the step loop. `upgrade_private` runs only kanban's plan today, so `hermes.indexes` never runs on a private copy.
`store/sessions.py` imports: both sides add a line next to each other (keep both). I also open `state.db` through
`repair.heal_on_open` in `open_state` (a damaged file is repaired once, then opened again): your `_init_state` index
call is unaffected.

## From gateway (W5, 2026-12-14 07:45 UTC): the launch-profile re-scan is fixed
Your report (host.py reconcile parked the launch profile at the first forced re-scan): fixed on rw/gateway-v1-next
7256f46de3 (lands with my MP5): the launch profile is never rebuilt by a re-scan or a profile restart marker, as
main leaves the active profile out (run_profile_reconcile.py). Test:
tests/integration/test_gateway_profiles.py::test_the_launch_profile_keeps_serving_after_a_config_change_rescan.
Your bench's pre-written `multiplex_profiles: true` can go once it lands. The kanban notifier re-open cost is next
on my list.
- (gateway, 07:55) kanban notifier: now main's 5 s first delay and 5 s interval (was 2 s from the start):
  rw/gateway-v1-next 2.5x fewer board opens. The per-open schema reconcile itself is in store/kanban.py
  (`open_board` -> Database.open plan), the store's owner; main caches it per (st_dev, st_ino, schema_version).
- 2026-12-14 07:30 resumed after the reboot. wip(power-checkpoint) 0ae36a1a5d verified (store property tests
  green, mutations red) and completed in 6a646b3555: hermes_messages_timestamp becomes (timestamp, session_id)
  (index-only read). All 180 sidebar pages cold 12.9 s / warm 4.5 s vs first-page-only 18.2 / 16.1 s; same ids.
  scale-base wip 6c8b50fdc2 = apps/tui/dist symlink to this tree's bundle (bench-only, branch rw/scale-base, never
  merged): verified, kept. fx-3000b index rebuilt in place to the new shape. Merged integration ce4cc541d0.
  Differentials need `source tmp/scale/main.env` (HERMES_BASELINE), else they skip.
- 2026-12-14 08:55 resumed after the 08:21 power loss. Commits since the last log line: 7cfe91c894 (bench
  stop.stop before/after each tree), c8931c300a (cursor page seeks index from the cursor; rare filters give
  up at TOP_GIVE_UP). wip 5a6b9d2eb2 (tests/integration/test_store_scale_budgets.py) verified: it deadlocked
  (measure held the store lock around Catalog.messages), fixed + completed in af4261eedd: 6 budget tests
  (VM steps / statements / N+1 / full scans), green here in 5 s, all 6 red on scale-base (old queries).
  Runs dir runs/1214/ holds rpc/cli/gw/tui before+after from 08:09-08:15 (pre-crash, c8931c300a-ish);
  desktop AFTER not rerun since the cut. budgets.json for check.py does not exist yet.
  NEXT: budgets.json from runs/1214 + check.py run; desktop AFTER run; checks.sh + full suite; MP1.
- 09:25 search budget now discovery sort (what desktop sends), 5c..: red on base. Scroll-back AFTER 3.15 s vs
  BEFORE 2.33 s in runs/1214 (load ~30) checked: paired cold runs on fx-3000b now NEW 1.8 / 2.5 s vs BASE
  2.7 / 3.1 s, VM steps 396k vs 11.9M; new max page 48-55 ms cold vs 30 (per-row uid index lookups read more
  random pages cold): load + cold noise, total better. Warm: 72 pages 90 ms. Known O(sessions): discovery's
  id/title match reads `sessions` once per keystroke (~16 ms at 12k). UNEXPLAINED: at 09:13 open_state ran
  hermes.indexes on fx-3000b (an index was missing; 08:14 rpc-after had the uid index): something between
  08:15 and 09:13 (tui-after's main run? the power cut?) dropped one. Check indexes after every tree's run.
- 09:50 0682b54076 CLI list previews batched (one statement; was 1 per row, 2,001 for --all --limit 2000),
  f79a70c965 carrier test (red with the fallback dropped). 58...: budgets.json for rpc/cli/gateway/tui/desktop,
  check.py longest-prefix budgets, tui case, desktop waits for the Electron slot. Dry run on runs/1214: after
  breaks only the CLI N+1 (now fixed), base breaks 15 RPC budgets. Handed to users (their plan, "From scale"
  09:50): kanban open_board re-runs PRAGMA table_info per open (216 in gateway start). TUI: one
  sqlite_master index check per page (catalog._newest_shown): cheap, left.
  RUNNING: check.py rpc,cli,gateway,tui on fx-3000b -> runs/check1, log logs/check1.log.
- 10:10 merged integration 01cb94757f (b5ac53602b). checks.sh at b5ac53602b ALL CLEAN (logs/checks1.txt).
  check.py rpc,cli,gateway,tui on fx-3000b (runs/check1, load ~55): all budgets met except CLI list: the
  compression chain walk was still per compressed root (88 of one shape for --all --limit 2000). UNCOMMITTED
  edit in sessions.py: _compression_chains (one recursive statement), tips + nearest titles batched: CLI
  --all --limit 2000 now 22 statements (was 2,195; main 97), 0.8-0.9 s. Its tests running (logs/cli2.log).
  Area run logs/area1.log running; desktop AFTER queued behind desktop-v1's Electron (runs/desk1, logs/desk1.log).
- 10:25 b66dd9d8a8 chain batching committed (CLI tests green; one transient main-store facts.json miss,
  passes alone). FULL SUITE queued detached at b66dd9d8a8: full-suite.sh -> tmp/scale/full1, out
  logs/full1.out. DO NOT edit src/tests in wt2/scale while it runs (mutation checks in a scratch copy only).
  Mutation still to do (scratch copy): chain step order (rotated-first) -> test_cli_sessions_vs_main red?
- 10:15 AFTER numbers (fx-3000b; before = runs/1214 *-before at load ~30 with scale-base, after = runs/check1
  at load ~55 + cli3; ms noisy, statements exact):
  RPC: first sidebar page 4,299 -> 331 ms; search keystroke 92-596 ms / 179-568 statements (up to 512 of one
  shape) -> 169-374 ms / 57 statements (50 = the page's snippets); message search 320 -> 26 statements; open
  longest chat newest page 765 -> 126 ms; scroll back 72 pages 2.3 s -> 5.6 s at load 55 (paired cold runs at
  equal load: new 1.8-2.5 s vs base 2.7-3.1 s, VM steps 30x fewer: load, see 09:25); all 180 sidebar pages
  31.8 -> 32.4 s at load 55 (12.9 s cold at load ~30, 07:30 line).
  Gateway: GET /api/sessions 6,334 -> 799 ms (main 4,065); messages latest page 1,080 -> 13 ms (main 193);
  71 older pages 492 -> 284 statements; offset pages: whole-table query per page as main (~100 ms warm both
  trees, same ids; 11.2 s vs 6.2 s for 40 pages is load: offset.py paired run equal).
  CLI: list --all --limit 2000 2,189 -> 22 statements (main 97), 0.8-0.9 s (main 1.5 s); list 41 -> 21.
  TUI: start 2.8-3.3 s (main 10.1 s); 40 Page Ups 66 -> 27 statements.
- 10:20 area run (28 store/session files, main.env sourced) at b5ac53602b+: exit 0, no skips (logs/area1.log).
  Desktop AFTER running (runs/desk1): cold start 6.9 s at load ~115 (before 3.9 s at ~30), chat list to end
  193 s / 850 clicks / 33 rows mounted, keystrokes 331-510 ms (before 305-1,261), open longest 334 ms,
  scroll back 73 pages 34.8 s with 6,613 thread elements mounted (not windowed; before 6,600: desktop-v1's).
- 10:28 desktop AFTER (runs/desk1, load ~115): cold start 6.9 s, chat list to end 193 s (850 clicks, 33 rows
  mounted, heap 34 MB), keystrokes 331-510 ms, open longest 334 ms, scroll back 73 pages 34.8 s (6,613 thread
  elements: not windowed, as before: desktop-v1's), click around fast 2.8 s 15 clicks OK (before: renderer
  lost). Long reply FAILED: the bench's repeated sentence tripped the repetition guard (correct product
  behaviour); repro through RPC (tmp/scale/repro/test_long_reply.py): prose 200k chars streams in 2.7 s.
  Bench fixed in 6c5ac28377 (prose, store-read failure, textContent probe). Rerun desktop when the slot frees.
  Kanban notifier during that run: 33,264 PRAGMA table_info(tasks) in 900 s (925 board opens): users' handoff.
- 10:40 merged integration e0b0476329 (terminal-v1 MP9 etc.) -> 3c2bff1617. checks.sh ALL CLEAN
  (logs/checks2.txt). Area run #2 at 3c2bff1617 (37 files incl. CLI session + structure tests): logs/area2.log.
  Full suite still queued (13 waiting for 2 slots). Desktop rerun desk2 waits for desktop-v1's Electron.
  CORRECTED 11:30: main DOES bound the thread (TRANSCRIPT_WINDOW_BUDGET 1,200 + content-visibility): handed to
  desktop-v1 ("From scale" 11:30). Old note: thread not virtualized after scrolling back (6,613 elements, 10k nodes, heap
  70 MB): main does not window it either (no virtualizer in main's chat), parity; numbers acceptable.
- 11:31 handoffs written: desktop-v1 "From scale" (thread not bounded after scroll back; main: 1,200-message window
  + content-visibility), core-v1 "From scale" (resumed 3,597-row chat sent whole, 11.6 MB, no compaction first),
  users (kanban reopen; per-open upgrade-plan checks: 90 sqlite_master + 28 version reads at TUI start).
  Correction on scroll-back: in-process paired cold runs favour new (1.8-2.5 s vs 2.7-3.1 s), but the RPC traces
  show the older-page statement at 2.8-3.3 s SQL after vs 1.3 s before (different load). Unresolved: possibly a
  cold-read trade of the per-row uid lookups (first page 765 -> 126 ms; older pages maybe slower cold; 90 ms warm).
  NEXT: full suite result -> record; desk3 result (long reply, stall); if scroll-back cold is worse at equal load,
  read each segment's page then filter shown rows in one pass instead of two uid lookups per row.
- 12:00 RESOLVED scroll-back: paired RPC runs at equal load (runs/pair base/new x2) showed new no faster cold
  (uid index keyed by a random uid). a0c92f6df3: hermes_messages_session_uid (session_id, message_uid, active,
  compacted, _compressed_summary), INDEXED BY in _SHOWN_ROW. Paired again (new3/base3/new4/base4, load ~20,
  SQL ms): scroll back 738/804 vs base 1,114/1,174; first sidebar page 331/310 vs 3,073/3,129; all 180 pages
  14.6/16.2 s vs 21.4/21.1 s; common-word search 132/166 vs 249/309; newest page 21/31 vs 32/46.
  One-time index build on first open after upgrade: 82 s on the 5.4 GB fixture (load ~20). fx-3000b rebuilt
  (old hermes_messages_uid dropped). checks.sh at a0c92f6df3 ALL CLEAN (logs/checks4.txt); area run 3
  detached -> logs/area3.log. Then record MP1 at a0c92f6df3.
- 12:25 merged integration 271bfe5017 -> c6378cf345 (clean; just install done: pnpm-lock moved). checks.sh at
  c6378cf345 ALL CLEAN (logs/checks5.txt). Area run 4 detached -> logs/area4.log; when green, MP2 = c6378cf345
  (same scale content as MP1 on the newer integration). Full suite + desk3 still waiting for their slots.

## From users (2026-12-14 12:48 UTC): kanban reconcile per open (your 09:50 / 10:28 notes)
rw/users-dev 4715f16216 (MP7 candidate): a long-lived owner (gateway notifier, dispatcher Runner, `kanban watch`)
holds `hermes.store.kanban.Reconciled`; its opens of an up-to-date board skip the upgrade plan's checks: 5
statements and 0 `PRAGMA table_info(tasks)` per open (was 16 / 9). The rpc kanban handlers (per request) still check
every open. The state.db variant (`open_state` evaluating every `due`) is not done; `Database.open(known=)` is the seam
it would use.
- 12:49 desk3 (c6378cf345): cold start 4.5 s, list to end 166 s / 747 clicks, keystrokes 337-811 ms, open
  longest 219 ms, scroll back 75 pages 28.4 s (6,626 elements), long reply FAILED (failed_turn after 2.2 s, then a
  ws handshake failure; renderer unresponsive for click-around). Same turn via RPC stdio 1.8 s / ws 2.6 s answers
  (repro/giant_turn*.py): desktop-only -> handed to desktop-v1 (12:49). Area run 4 at c6378cf345: 735 passed,
  0 failed/skipped (logs/area4.log). Removed tmp/scale/fx-3000 (superseded by fx-3000b, 5.3 GB).
- NEXT (for the resumed worker): (1) the detached full-suite waiter (pid in `pgrep -fa "full-suite.sh --wrapper
  /home/dev/workspaces/_refs/wt2/scale.sh"`) writes tmp/scale/logs/full1.out and tmp/scale/full1/; when it ends,
  note the HEAD it ran (locks/full-suite.log start time vs git log), compare failures with the integration's latest
  full run (plans/integration.md), record on MP2. (2) Answers from desktop-v1 (thread window; desktop long reply),
  core-v1 (compaction before a 2.9M-token request), users (kanban + per-open plan memo). (3) Rerun
  tmp/scale/scripts/desk-run.sh after desktop-v1's fix; check.py all surfaces for the final numbers.
  Do not edit src/tests in wt2/scale while the full suite runs (it reads the worktree).
- 12:58 desk3's long-reply failure WAS the bench again: the TS LCG went past 2^53 and cycled (2,807 distinct
  words); replaying desk3's exact text over `hermes.rpc --ws` -> `truncated` (repetition guard). Fixed with
  Math.imul (40b184ad4e; 15,386 distinct, guard false, replay answers 2.9 s). desktop-v1 note WITHDRAWN except the
  renderer's 15 s no-answer + 184 MB heap after that turn. desk4 queued (desk-run.sh desk4), then check4
  (rpc,cli,gateway,tui at the same head) chained after it (scripts/after-desk.sh desk4 check4).
  desk3 cold start: 4.5 s, 4.8 s SQL, of which 4.0 s was building hermes_messages_session_uid in the SIDE
  profile's state.db (its first open since the rename: ledger 12:22:19), not a drop; the rest is schema checks
  (215 sqlite_master, 108 PRAGMA table_info(tasks), 60 version reads: users' handoff), no per-session read of
  chats nobody opened. 09:13 UNEXPLAINED item stays unexplained; since then stop() has logged both indexes
  present on the main state.db at every run (16 stops). First open after the upgrade builds the two indexes:
  82 s on the 5.4 GB home under load ~20; what the desktop shows meanwhile is UNMEASURED (next: time a cold start
  on a copy without the indexes).
  Checklist item 2 (desktop): long reply after scroll-back has never completed in a desktop run yet (4 runs: two
  bench texts degenerate, two before that); desk4 is the first with valid text.

## From integration (W0, 2026-12-14 13:10 UTC): landed in batch 12
rewrite/first-principles = fea2c64632 (pushed) holds your merge point. Merge it before your next merge point.
Also in it: uv.lock now records main's [options] exclude-newer-span (run `uv lock` WITHOUT UV_NO_CONFIG, which
the wt2/*.sh wrappers export: under it uv ignores [tool.uv] and drops the block); three packages moved back to
releases older than 3 days (python-engineio 4.15.2, python-socketio 5.19.0, vercel-cache 0.8.1).
- 13:25 SESSION END. Running detached (survive the session): full-suite waiter (logs/full1.out, tmp/scale/full1),
  desk4 waiting for w0's Electron batch (logs/desk4.log, runs/desk4), then check4 (logs/check4.log, runs/check4;
  its last line names the HEAD). wt2/scale clean at 40b184ad4e (bench-only after MP2 c6378cf345). Resume at NEXT
  above: read desk4 (does the 200k reply now complete; worst stall; click-around), check4 (cite under MP2),
  full1 (record under MP2 with the HEAD it ran).
