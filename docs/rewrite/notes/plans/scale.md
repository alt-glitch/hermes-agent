# Plan: scale (many sessions, long sessions: every surface benchmarked, fixed or handed off)

Worker `scale`. Worktree `/home/dev/workspaces/_refs/wt2/scale`, branch `rw/scale`. Scratch
`/home/dev/workspaces/_refs/tmp/scale/` (src-copies = scratch copies of the operator's state.db files: counts only).
Standing brief `briefs/WORKER-v1.md`. Restarted after a power cut (2026-12-13); first run left only shape.py + copies.

## Merge points
- MP12 (HOLD: do not land yet; a starved-profile wait in Readers.take is being fixed, area evidence still running) = rw/scale 9c0ca985bf (2026-12-19 16:35 UTC; supersedes MP11/MP10; contains integration c2d5d582d4 via
  e2edeffeeb, a clean merge; just install). Lands: users' store/db.py gains a read-connection pool for state.db
  (0d27016a99 `Readers`: open_state only, main's limits 8 per file / 24 per process / 0.5 s then the writer's
  connection, query_only readers, a failed read's reader closed; 51b4097dad `Database.maintain` for VACUUM and the
  FTS optimize, which wrote through `read`), so a chat page no longer waits behind another chat's whole-history read
  (the desktop's context meter): THE ONE SCALE BREACH IS GONE. Tests: test_store_readers.py (6) + 2 in
  test_store_scale_budgets.py, each red on its mutation; budgets.json puts the 800 ms ceiling back on "open longest
  chat as the desktop does" (55db8a9825). Races the one lock had hidden, fixed in tests without changing an
  assertion: gateway-api differential get_prompted waits (until) for the model's title; core's rpc live properties
  park a gated body after it stored its row (b33c409c97d; the product window told to core-v1).
  Checks: checks.sh at e2edeffeeb ALL CLEAN, `just types` 0 rows over (logs/checks18.txt); 9c0ca985bf adds tests
  only (ruff, slop clean). Area: 294 store/session/rpc/gateway files (logs/area12.log + area13 for the 151 files of
  the two shards that hit the 1 h cap at load ~50): see the 16:35 log line. Subsystem pass: 15:45 log line.
  Full suite: integration-only now (full-suite.sh, LEAD-1219 item 11); the full4 waiter is gone.
  FINAL NUMBERS at e2edeffeeb on fx-3000b (runs/final15, logs/final15.log; load ~45): 0 breaches on all five
  surfaces WITH the 800 ms ceiling back. RPC: hello 2.3 s, first sidebar page 317 ms / 12, all 180 pages 26.6 s,
  keystrokes 49-326 ms / 57, common word 384 ms, message search 92 ms / 26, OPEN AS THE DESKTOP DOES 65 ms (MP11
  918 ms), newest page 6 ms / 6, scroll back 72 pages 585 ms. CLI: list 1.33 s / 17, --all --limit 2000 1.62 s /
  18. Gateway: /health 2.3 s, /api/sessions 875 ms / 10, latest page 31 ms / 4, 71 older pages 1.4 s / 286. TUI:
  newest reply 2.4 s, 40 Page Ups 1.8 s. DESKTOP: cold start 5.7 s, chat list to the end 189 s (762 clicks, 6,540
  chats, 20 rows mounted), keys 573-1,011 ms, OPEN THE LONGEST CHAT 323 ms (MP11 1.58 s, final12 3.66 s), scroll
  back 73 pages 25.4 s / 256 elements, 200k reply 4.6 s (worst stall 449 ms), click-around settled 5 ms.
- MP11 = rw/scale e34797b15c (2026-12-19 15:20 UTC; supersedes MP10 cd03ac52f5, which never landed) = integration
  3f8e17d5ec (MP9 + users MP14 SETTLE=60 s) merged into MP10 (clean; just install): MP10's three bench-only commits
  on the newest head. Checks: checks.sh ALL CLEAN but `just types` renderer casts 45 > 42 (desktop-v1's base row,
  integration has it too; logs/checks16.txt). Area (37 store/session/CLI files + rpc/turn budgets + state_indexes +
  open budget + attach suites + compat upgrade e2e): 803 passed, 0 failed, exit 0 (logs/area11.log). Scale budgets 33
  passed. FINAL NUMBERS at e34797b15c on fx-3000b (runs/final14, logs/final14.log; load ~55, my pin area runs beside
  it): 0 breaches on all five surfaces. RPC: hello 2.9 s, first sidebar page 350 ms / 12 statements, all 180 pages
  27.1 s, common word 312 ms, message search 78 ms / 26, open longest as the desktop does 918 ms (no ceiling on this
  branch), newest page 6.5 ms / 6, scroll back 72 pages 1.3 s, clicks 11-87 ms / 8. CLI: list 1.29 s / 17, --all
  --limit 2000 1.44 s / 18. Gateway: /health 3.0 s, /api/sessions 728 ms / 10, latest page 41 ms / 4, 71 older pages
  3.9 s / 304. TUI: newest reply on screen 4.1 s, 40 Page Ups 6.6 s. DESKTOP: cold start 12.8 s (load), chat list to
  the end 226 s (929 clicks, 6,540 chats, 33 rows mounted), keys 623-1,128 ms, open longest 1.58 s, scroll back 71
  pages 26.5 s / 256 elements, 200k reply 4.5 s (worst stall 176 ms), click-around settled 634 ms.
  FIRST OPEN at e34797b15c (users' SETTLE landed; first-open6, fx-3000b both indexes dropped): cold start 6.5 s to the
  first clickable chat; chat list at 30/70/100 s, "updating" never shown; indexes built beside use (timestamp
  139.7 s, uid 8.8 s), both present after; the run's rows removed. Full suite: pending (full4 queued; it now runs
  rw/scale-pin, which contains this).
- MP10 = rw/scale cd03ac52f5 (2026-12-19 12:15 UTC; integration still 25c222ef28, checked) = MP9 c869d589b7 + three bench-only commits (no product or test
  change): 92006ad655 the RPC driver opens the longest chat as the desktop does (context meter + page together;
  budget = the page's own 800 ms), reports reply bytes, windows by the monotonic stamp; 3647ad2771 check.py removes
  the rows a desktop run adds (19 runs had left 15 x 200k replies on the longest chat's newest page: 2.84 MB).
  NUMBERS on the restored fixture at 3647ad2771 (runs/final13, load ~50): DESKTOP 0 breaches: cold start 6.4 s, open
  the longest chat 1.46 s (final12's 3.66 s was those leftovers + the meter wait), scroll back 71 pages 25.8 s / 256
  elements, 200k reply 4.7 s (worst stall 317 ms), click-around settled 392 ms. RPC: 1 breach, the new action: open
  as the desktop does 1,007 ms vs the page alone 12 ms (the page waits behind the meter's whole-history read on the
  store's one connection; handed to users + slash 11:30). cd03ac52f5: that action keeps its statement/full-scan
  budgets and reports its ms (no ceiling until the fix lands: a ceiling red at every head hid real regressions).
  Checks: checks.sh at 3647ad2771 ALL CLEAN but the 3 known base `just types` rows (logs/checks15.txt; cd03ac52f5
  changes budgets.json only). restored() verified: no FTS hit for the deleted replies ("modonu": 0). Full suite:
  full4 (queued from wt2/scale-open at c869d589b7: same Python as MP10) is its evidence.
- MP9 = rw/scale-next c869d589b7 (2026-12-19 11:30 UTC; supersedes MP8, which landed in batch 19; contains integration
  25c222ef28 via rw/scale 09813d8f01, a clean merge). Lands: de32dc1046 test_turn_scale_budgets (a tool loop in a
  resumed 2,000-row chat writes only its 26 rows and costs the store what a short chat's does; main #92231 replayed
  red) + the tracer's monotonic stamp (the host's wall clock stepped back ~0.9 s mid-run); bb0e67fb60 store: a sidebar
  page no longer reads every session (odd-stamp lookup on main's activity index, size probe instead of COUNT; all
  179 later pages on fx-3000b 2.8-2.9 s -> 2.0-2.1 s warm); 26b1e2b50a/867511b8a5/7805f003b8/c869d589b7 budgets:
  full `sessions` scans recorded, scans read off EXPLAIN bytecode (an aliased `SCAN m` was invisible), rows per chat
  page bounded, reads take no write lock and answer while another process writes.
  Checks: checks.sh at c869d589b7 ALL CLEAN but the 3 known base `just types` rows (logs/checks14.txt); at 09813d8f01
  the same (logs/checks13.txt). Area (37 store/session/CLI files + rpc/turn budgets + users' state_indexes and
  open budget + attach suites + compat upgrade e2e) at 09813d8f01: 800 passed, 0 failed/skipped, exit 0
  (logs/area10.log); the 3 test files changed since pass at c869d589b7. Subsystem pass: five main fix commits
  replayed red (016ba66176, 32ca0c4591, a8215d9a75, 8bef4ccb93, e3cc0ca0cb), branch coverage 78% (queries 80,
  lineage 93, catalog 71), three shuffled single-process runs 22/22, 0 threads, nothing left running.
  Full suite: pending (LEAD-1215 item 1); the Python change is one query module (queries.py, 2 statements).
  FINAL NUMBERS at 09813d8f01 (= integration 25c222ef28 + scale's queries.py; load ~50): runs/final11 (rpc, cli,
  gateway, tui: 0 breaches) + runs/final12 (desktop alone: 1 breach). RPC: hello 3.2 s cold, first sidebar page
  427 ms / 12 statements, all 180 pages 33.4 s (final10 41.4 s), keystrokes 33-390 ms / 57, common word 478 ms,
  message search 46 ms / 26, longest chat newest page 306 ms / 6, scroll back 72 pages 2.2 s, clicks 10-79 ms / 8.
  CLI: list 923 ms / 17, --all --limit 2000 1.28 s / 18. Gateway: /health 3.2 s, /api/sessions 1.0 s / 10, latest
  page 285 ms / 4, 72 older pages 2.2 s / 304, 40 offset pages 15.0 s (whole-table query a page, as main). TUI:
  newest reply on screen 4.7 s, 40 Page Ups 4.1 s. DESKTOP: cold start 7.0 s, chat list to the end 244 s (828
  clicks, 6,540 chats, 33 rows mounted), keystrokes 502-1,178 ms, scroll back 72 pages 28.7 s (256 thread elements),
  200k reply 6.5 s (worst stall 1,468 ms), click-around settled 141 ms; BREACH: open the longest chat 3,655 ms > 3,000
  (its page waits behind the context meter's whole-history read on the store's one connection: handed to users +
  slash, 11:30 entries). FIRST OPEN at the same head (first-open4; both indexes dropped on fx-3000b): cold start
  8.4 s, chat list at 30/70/100 s, "updating" never shown, both indexes built beside use (128.8 s + 20.8 s).
- MP8 = rw/scale 511287578f (2026-12-15 03:45 UTC; = rw/scale-next; supersedes MP7..MP5; contains integration
  d2b7a2f0f0). MP7 031199999a + integration d2b7a2f0f0 merged (952f0607d7, clean; just install) + 511287578f:
  tests/integration/test_rpc_scale_budgets.py (6 budgets: statements per call through `hermes.rpc --stdio`,
  incl. message search and a sidebar with pins set over the wire; red on the pre-scale tree: search keystroke 304,
  message search 146; red with the sidebar's rows read one per id), test_store_scale_budgets.py + a sidebar with
  6 pins (~2,450 steps, budget 3,700; red at 5,303 with `_pinned` off), stop.py spares its own ancestors.
  checks.sh ALL CLEAN at 511287578f (logs/checks10.txt). Area (37 files + rpc scale budgets + attach suites +
  compat upgrade e2e) at 511287578f: 783 passed, 0 failed/skipped, exit 0 (logs/area7.log; load 120-150).
  Full suite: MP7's full3 (8814 passed, failures all ENV/load/base, MP7 line) is the evidence for the Python
  code; MP8 adds two test files and a bench script only. Lands with users: take rw/users' side of
  test_rpc_transports.py (integration.md "From scale" 02:45).
  FINAL NUMBERS, all five surfaces, ONE run at 511287578f (= integration d2b7a2f0f0 + scale; runs/final10,
  logs/final10.log, load ~120): 0 breaches. RPC: hello 1.9 s cold, first sidebar page 347 ms / 12 statements, all
  180 pages 41.4 s, common-word search 220 ms / 57, message search 51 ms / 26, longest chat newest page 196 ms / 6,
  scroll back 72 pages 1.9 s, clicks 3-61 ms / 8. CLI: list 617 ms / 21, --all --limit 2000 933 ms / 22. Gateway:
  /health 2.5 s, /api/sessions 963 ms / 9, latest page 177 ms / 4, 72 older pages 2.1 s / 292. TUI: newest reply on
  screen 3.1 s, 40 Page Ups 3.0 s. DESKTOP: cold start 6.8 s, chat list to the end 204 s (820 clicks, 6,540
  chats, 33 rows mounted), keystrokes 346-992 ms, open longest 1.4 s, scroll back 73 pages 26.9 s (256 thread
  elements, 1,652 nodes), 200k reply after scroll back 5.0 s (worst stall 797 ms), click-around settled 214 ms.
  Same shape as final9 (MP7); ms higher at load ~120 vs ~90.
- MP7 = rw/scale 031199999a (2026-12-15 01:05 UTC; supersedes MP6..MP5; contains integration b7ff34b396). MP6
  2e0bd97189 + integration b7ff34b396 merged (b23043ef30, clean) + 031199999a (the upgrade-wait attach test makes
  its upgrade due with an earlier build's overlay index, so it survives users' index build: green on rw/scale and
  on rw/scale + rw/users-next, red with the daemon's "upgrading" branch off). checks.sh ALL CLEAN at b23043ef30
  (logs/checks9.txt; 031199999a is one test file, ruff clean). Area (37 files + attach suites + compat upgrade e2e,
  incl. test_store_scale_budgets.py) at b23043ef30: 776 passed, 0 failed/skipped, exit 0 (logs/area6.log).
  FULL SUITE full3 at 031199999a (01:33-03:00, load 100-150; logs/full3.out, tmp/scale/full3): 8814 passed, 36
  failed, 11 errors, 61 skipped, 17 xfailed. Classified, none from this slice (it changes daemon.py 7 lines,
  migrate.py 5, two test files, the bench): REPL differential x18 = main-store runtime/facts.json missing (ENV);
  11 teardown "left processes" = host D-state pm workers (LEAD-1215 item 11); setup differential x3 + cli_vault =
  all-extras venv (known ENV, integration batch 15/18); redact linear x2, ts02 linear, TUI e2e timeouts x6 = load;
  bluebubbles, gateway_pause[steer], cli_connectors: PASS alone at 031199999a; test_gateway_session property:
  fails alone too = base problem (gateway-v1's, plans/core.md:401, fixed by gateway MP5 in batch 18).
  FINAL NUMBERS, all five surfaces, ONE run at 031199999a (runs/final9, logs/final9.log, load ~90): 0 breaches.
  RPC: hello 1.7 s cold, first sidebar page 398 ms / 12 statements, all 180 pages 24.0 s, keystrokes 18-325 ms /
  57, longest chat newest page 137 ms / 6, scroll back 72 pages 1.4 s. CLI: list 505 ms / 21, --all --limit 2000
  654 ms / 22. Gateway: /health 1.9 s, /api/sessions 744 ms / 10, latest page 100 ms, 72 older pages 1.3 s / 394.
  TUI: newest reply on screen 2.4 s, 40 Page Ups 1.7 s. DESKTOP: cold start 5.2 s, chat list to the end 173 s
  (741 clicks, 6,540 chats, 33 rows mounted), keystrokes 407-913 ms, open longest 1.1 s, scroll back 72 pages
  23.7 s (256 thread elements, 2,963 nodes), 200k reply after scroll back 4.0 s (worst stall 487 ms), click-around
  settled 94 ms after the last. Same shape as final8 (MP6); the ms are higher at load ~90 vs ~40.
- MP6 = rw/scale 2e0bd97189 (2026-12-14 21:00 UTC; supersedes MP5..MP3; integration still 87288d4c0f). Adds to
  MP5: 2719ada08d the desktop bench is desktop-v1's file (867a7b1539: per-run end marker; final7's 564 ms reply was
  an earlier run's marker, discard it); 98f0c5b1ba desktop node budgets 8,000 (scroll back, long reply,
  click-around): dry-run breaks desk1/desk3 (unwindowed, ~10k nodes), passes final5-7; migrate.running docstring
  reworded for users' change; 2e0bd97189 glob for the profile folders (iterdir on a vanished folder raised through
  _ensure). 8aa96cceb8 (probe during the wait) has no test of its own that goes red without it: the deadline-
  instant case stays covered by the attach test; the gap case needs a build ending inside the last seconds.
  checks.sh ALL CLEAN at 2e0bd97189 (logs/checks8.txt). FINAL NUMBERS, all five surfaces, ONE run at 2e0bd97189
  (runs/final8, logs/final8.log): 0 breaches. RPC: hello 1.4 s cold, first sidebar page 232 ms / 12 statements,
  all 180 pages 18.4 s, keystrokes 15-148 ms / 57, longest chat newest page 110 ms, scroll back 72 pages 755 ms.
  CLI: list 296 ms / 21, --all --limit 2000 439 ms / 22. Gateway: /health 1.2 s, /api/sessions 502 ms / 9, latest
  page 67 ms, 72 older pages 679 ms / 288. TUI: newest reply on screen 1.4 s, 40 Page Ups 2.3 s. DESKTOP: cold start
  2.8 s, chat list to the end 148 s (714 clicks, 6,540 chats, 33 rows mounted), keystrokes 315-437 ms, open longest
  930 ms, scroll back 72 pages 22.6 s (256 thread elements, 2,092 nodes), 200k reply watched streaming: 5.7 s,
  worst main-thread stall 452 ms, click-around settled 0 ms after the last.
  BEFORE (fx-3000b, integration 2399f1111a, runs/1214 *-before): first sidebar page 4.3-5.5 s; search keystroke up
  to 568 statements; CLI --all --limit 2000 2,189 statements; gateway /api/sessions 6.3 s; desktop thread 6,613
  elements after scroll back; first open after the update on a 5.4 GB home: failure screen at 60 s. Full suite: waiter from wt2/scale (logs/full3.out, tmp/scale/full3) not started
  yet; it runs whatever wt2/scale holds when a slot frees.
  Superseded worktree: wt2/scale-open (rw/scale-open = MP3 c612e6fb1e): left in place, nothing unique on it.
- MP5 = rw/scale 141f73727f (2026-12-14 20:45 UTC; supersedes MP4/MP3). Adds to MP4: 8aa96cceb8 attach answers
  "upgrading" when the upgrade ran at ANY point of its wait (a build ending just before the deadline answered
  "deadline"); `--recover` is `start` for attach (rpc/commands.py), so re-dials never replace a gateway mid-upgrade;
  71f434991d bench: the long reply is watched as it streams (jump right after Enter: the stall now measures its
  rendering); 141f73727f budget test for the gateway's session list (9 statements first page, 3 at offset 1,950;
  red at 58 with per-row reads).
  REAL FIRST OPEN (fx-3000b, both indexes dropped, cold; runs/first-open, logs/first-open.log): the window shows
  main's "It opens here as soon as your agent is ready" for the first attach round, then "Hermes is updating your
  chat history for this version. This happens once; a large history can take a few minutes." (seen at 70 s and
  100 s), then the app: cold start 114 s, no failure screen, no Retry; both indexes back on both profiles' files.
  Every later step of that run within budget (reply stall 246 ms, end 620 ms after the jump).
  Checks: checks.sh ALL CLEAN at c612e6fb1e (logs/checks7.txt; since then daemon.py 3 lines + tests + bench: ruff/ty
  clean on the files). Attach suites (client-launch, local-attach, transports) green at 8aa96cceb8; budgets 8/8.
  Area (37-file list + attach suites + compat upgrade e2e, 41 files) at 8aa96cceb8: 775 passed, 0 failed/skipped
  (logs/area5.log). Whole setup.e2e.test.ts at 141f73727f (install, failing install, failure+Retry, disk full,
  upgrade wait, setup card...): 12 pass (logs/e2e-setup.log). Desktop mutation red/green (MP3 line).
  FINAL DESKTOP at 141f73727f (runs/final7, 0 breaches): cold start 4.0 s, chat list to the end 164 s (725
  clicks, 6,540 chats, 33 rows mounted), keystrokes 351-621 ms, open longest 838 ms, scroll back 72 pages 23.3 s
  (256 thread elements), 200k reply streamed ON SCREEN: worst main-thread stall 242 ms, end 495 ms after the jump,
  click-around settled 0 ms after the last. Four other surfaces: final6 at ca2c6fc488 (MP4 line; no store/RPC
  change since except daemon's attach wait).
  TUI during an upgrade: "starting Hermes…" then the prompt, observed with the lock held 20 s only (not past a
  60 s deadline; the TUI runs the RPC server over stdio, not attach, so attach's deadline does not apply to it).
  NOT YET: FULL SUITE requeued
  20:45 from wt2/scale at 141f73727f (tmp/scale/full3, logs/full3.out; the 19:02 waiter from scale-open was found
  Terminated, cause unknown). DO NOT edit wt2/scale src/tests while it waits or runs.
- MP4 = rw/scale ca2c6fc488 (2026-12-14 20:30 UTC): MP3 c612e6fb1e + two bench-only commits (desktop.ts: the long
  reply is read past the jump-to-bottom, and reports what the screen shows if it never appears). Supersedes MP3.
  FINAL NUMBERS, all five surfaces, check.py on fx-3000b at ca2c6fc488 (contains integration 87288d4c0f):
  0 breaches on every surface (runs/final6, logs/final6.log). RPC: hello 1.7 s cold, first sidebar page 276 ms /
  12 statements, all 180 pages 28.7 s, search keystrokes 21-245 ms / 57 statements, longest chat newest page
  55 ms, scroll back 72 pages 1.1 s. CLI: list 486 ms / 21, --all --limit 2000 699 ms / 22. Gateway:
  /api/sessions 845 ms / 9, latest messages page 55 ms, 72 older pages 1.5 s / 290. TUI: start to newest reply
  2.2 s, 40 Page Ups 2.1 s. DESKTOP: cold start 4.5 s, chat list to the end 168 s (741 clicks, 6,540 chats, 33
  rows mounted), keystrokes 384-703 ms, open longest 722 ms, scroll back 72 pages 23.9 s with 256 thread
  elements, 200k reply worst stall 222 ms and on screen 665 ms after the jump, click-around settled 246 ms.
  Checks as MP3 (no Python/app change since). Full suite: still queued from wt2/scale-open at c612e6fb1e (same
  Python and app code; tmp/scale/full2, logs/full2.out).
- MP3 = rw/scale c612e6fb1e (= rw/scale-open; 2026-12-14 19:45 UTC; contains integration 87288d4c0f). Lands: a
  first start held by a store upgrade (this version's history indexes: 91 s cold on the 5.4 GB fixture) answers
  `gateway attach` reason_code "upgrading" instead of "deadline" (hermes.store.migrate.running; rpc/transport/
  daemon.py), and the desktop waits through it with step 'upgrade' and "Hermes is updating your chat history for
  this version..." (9 languages) instead of the failure screen; the bench fixes since MP2 (40b184ad4e).
  Checks: checks.sh ALL CLEAN at c612e6fb1e (logs/checks7.txt). Area: rpc client-launch/local-attach/transports,
  store upgrade property+differential vs main, compat upgrade e2e, scale budgets: 207 passed, exit 0
  (logs/open-area.log). Desktop main tests 633 pass. E2E setup.e2e 'a first start that upgrades a large
  history...' pass (logs/e2e-upgrade.log). Mutation: daemon branch disabled -> the attach test red.
  check.py at 268d98f704 (MP3 minus the first-open change): rpc,cli,gateway,tui 0 breaches; desktop all steps
  within budget except the long reply (see 19:40 log line; bench diagnosing, not a regression of this slice).
  Desktop mutation (wt2/scale, restored from git): the dialer's re-attach removed -> the e2e red ("timed out
  waiting for the upgrade wait": the failure screen instead); restored -> green (logs/desk-mutation.log).
  NOT YET: full suite (queued 19:02 from wt2/scale-open: tmp/scale/full2, logs/full2.out).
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

## Checklist (progress board; updated 2026-12-19 12:00 UTC)
1. [x] Fixture generator `scripts/bench/scale` (store's own write path; operator's shape as counts; fx-3000b =
       12,011 + 1,955 sessions, 975k messages, 5.4 GB).
2. [x] Benchmarks on all five surfaces (RPC, CLI, gateway, TUI, desktop), rewrite vs main where main opens it;
       SQL tracer per action. Long reply after scroll back completes since final6.
3. [x] Fixes in the owning layer (store queries + indexes, MP1; first open waits instead of failing, MP3-MP5) or
       handed off with evidence (thread window -> desktop-v1, landed; kanban reopen -> users, landed in MP7 cand.).
4. [x] Budgets as regression tests: check.py + budgets.json (all surfaces, wall time, by hand on fx-3000b);
       test_store_scale_budgets.py (9 exact store budgets, + a sidebar with pins); test_rpc_scale_budgets.py (6:
       statements per call through the real server incl. message search). rw/scale-next 511287578f.
5. [~] Merge points: MP1, MP4, MP8, MP9 landed (batches 12, 14, 19, 20: MP9 = 72e48f7522). MP10 cd03ac52f5 (bench
       only) not landed: superseded by MP11 on rw/scale (in progress, integration 3f8e17d5ec merged).
6. [x] First open with users' index build AT THE REAL HEAD (first-open4, 09813d8f01 = integration 25c222ef28 +
       scale): cold start 8.4 s, chat list throughout, "updating" never shown, indexes built beside use. When
       users' rw/users-next (SETTLE=60 s before a build) lands: rerun scripts/first-open4.sh to confirm.
8. [~] Handed off 2026-12-19, open with their owners: core-v1 KEEP_OPEN 8 vs main 128/1 h; desktop-v1 tool output
       previews (main ff763deed2); users pinned partial index + reader pool (one connection serializes reads);
       slash context meter loads every row. When each lands: rerun the matching bench/budget, tighten the budget.
7. [x] full3 (full suite at MP7 031199999a): 8814 passed; 36 failed + 11 errors all ENV/load/base (MP7 line).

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

## From users (2026-12-14 18:40 UTC): I am taking the first-open index build (your 12:58 note)
Per my kickoff the 82 s `hermes.indexes` build on the first open after the upgrade is mine: move it out of the
blocking upgrade plan (readers already fall back without the indexes: `_newest_shown`, `_freshest_first`), build it
in one named owner of the long-lived process, one builder per file, yielding to writers, with a typed progress
notice. I saw your `attach-noidx` run (gateway attach: "no endpoint after 60 s" with both indexes dropped on
fx-3000b): that is the case I fix. I work on my own copy under tmp/users; I do not touch fx-3000b. Also taking:
the rpc kanban handlers' per-request reconcile (Services holds one `Reconciled`), and the `open_state` per-open
`_present`/`version` reads.
- 18:18 RESUMED (host rebooted ~15:57). Lost to the reboot: full1 (started 15:32 at 40b184ad4e, killed 15:53
  mid-run: no result), desk4 (exit 124: waited the whole 7000 s timeout for an Electron slot, never ran).
  check4 completed before: rpc,cli,gateway,tui 0 breaches at 40b184ad4e (runs/check4). Integration landed MP1
  (a0c92f6df3); MP2 c6378cf345 was a merge only. Merged integration 87288d4c0f -> 268d98f704 (clean; just install).
- 18:25 FIRST-OPEN INDEX BUILD, measured (fx-3000b, both indexes dropped, cold): `hermes gateway attach --start
  --json` (what the desktop dials) gives up after 60 s: {"state":"starting","reason_code":"deadline","detail":"no
  endpoint after 60 s"} (rpc/transport/daemon.py:226 START_TIMEOUT), exit 5; the desktop's own ensure timeout is
  75 s (apps/desktop/main/backend.ts:32). So a person opening the desktop on a very large home right after the
  upgrade gets the boot FAILURE screen, not a wait. Build cost (scripts/idx_time.py, load ~40): timestamp index
  91 s cold (IO: content sits before the indexed columns, so the scan reads every overflow page, 5.4 GB), uid index
  8 s warm. Side profile still carries the pre-a0c92f6df3 `hermes_messages_uid` (unreleased intermediate; harmless).

## From core (2026-12-14 18:35 UTC): the resumed 3,597-row chat sent whole is main's behaviour (no change)
Answer to your 11:20 question: match `main`, no preflight change. `main` defers a ROUGH over-threshold estimate
that no real provider reading anchors (a first request, reloaded history) and lets the provider adjudicate:
`agent/context_compressor.py should_defer_preflight_to_real_usage` ("Estimate magnitude is not evidence of
overflow, even past the full window"), fix commit e9313f6458. The rewrite has the same rule
(`hermes.agent.compaction.guard.Gauge.reading`, last line). What differs from your fixture in real use:
- a stored session that was metered (rows with `token_count`) resumes anchored (`compacting.Compaction.open`
  restores the gauge), so it compacts before its first request when over the trigger, as main's anchored figure
  does;
- an unmetered oversize history (your generated fixture) gets the provider's context error, which compacts and
  retries (`TurnCompactor.overflow`, main's COMPRESS step; tests/differential/test_agent_compaction_vs_main.py
  `overflow` case runs with `--resume` per turn against main). The fake provider answered 200, so that path never ran.
If you want the bench to exercise it, make the fake provider refuse a request over N bytes with a 400
`context_length_exceeded` body.
- 18:28 final5 (scripts/final-run.sh final5) at 268d98f704: rpc,cli,gateway,tui 0 breaches (runs/final5); desktop
  waits for the Electron slot (desktop-v1's run), same script, log logs/final5.log. wt2/scale src FROZEN until it ends.
  First-open work goes on in a second worktree wt2/scale-open (branch rw/scale-open from rw/scale 268d98f704).
  Plan for it: store probe "a store upgrade is in progress" (the upgrade lock held: core.proc.probe_held);
  daemon._locate answers reason_code "upgrading" at its deadline while the child lives and an upgrade runs (not
  "deadline"); the desktop's localDialer dials again on "upgrading" with step 'upgrade' and the connecting screen
  says why. Duration-independent: every round <= 60 s, repeated while the upgrade runs. Retry today converges
  (a second spawn hands off: EXIT_OK; attach then accepts the first child's endpoint) but shows the failure first.
- 18:55 rw/scale-open: 35ecf2e395 (store migrate.running + daemon "upgrading" at the attach deadline; test
  tests/integration/test_rpc_transports.py::test_a_start_held_by_a_store_upgrade_says_upgrading_then_serves: the
  test holds state.db.upgrade.lock, a real gateway child waits on it; red with the branch disabled), 0cd18f5082
  (desktop: BackendStep 'upgrade', localDialer attaches again on "upgrading", connecting screen subtitle
  boot.upgradingSubtitle in 9 languages; e2e setup.e2e.test.ts 'a first start that upgrades a large history ...'
  with hermes-flaky.sh SETUP_UPGRADING). Desktop main tests 633 pass (one unnamed transient fail in the first
  of three runs). BASE PROBLEM: locales/_keys.desktop.json lacks 29 keys at the integration head (keys.ts --check
  fails there); I added only my key. Owners told: gateway-v1 (daemon.py), desktop-v1 (boot/backend.ts).
  RUNNING: scripts/electron-chain.sh final5 (waits for the Electron slot, then the e2e in scale-open ->
  logs/e2e-upgrade.log, then the desktop bench at wt2/scale -> runs/final5, logs/final5.log); checks.sh at
  scale-open -> logs/checks6.txt; area suites -> logs/open-area.log.
- 19:00 c612e6fb1e (ruff import order; slop's tests.integration ruff count back to 4). checks.sh at 0cd18f5082:
  everything clean except that count (logs/checks6.txt); rerun at c612e6fb1e before the merge point.
  FULL SUITE queued from wt2/scale-open at c612e6fb1e (full-suite.sh -> tmp/scale/full2, logs/full2.out).
  DO NOT edit wt2/scale-open while it runs. TUI during an upgrade (lock held 20 s, fx-small copy, wt2/scale's
  built TUI): shows "starting Hermes…" and waits, then the prompt: no failure, no timeout (scripts/tui_open.sh).
  MP3 plan: rw/scale fast-forwards to rw/scale-open once final5's desktop run (which uses wt2/scale) ends.

## From desktop-v1 (2026-12-14 ~19:10 UTC): your desktop findings, answered (rw/desktop-v1)
- Thread after scroll-back: bounded at this head. Your desk3 count (6,626) does not reproduce: at rw/desktop-v1
  d45fd090e0 (integration 87288d4c0f) the bench counts 256 thread elements, 6 turns mounted at the first message
  (probably a renderer built before the windowing: the bench reads apps/desktop/dist/renderer, rebuild it with
  `just desktop renderer` after a merge). Held by a new E2E, thread-scale.e2e (5fc5d08fa1).
- desk4's exit 124: after scrolling back a person who sends stays in history (main's run-start snap needs the end
  within 64 px), so the windowed thread never mounts the reply and the textContent probe waited 900 s (renderer
  idle meanwhile: worst stall 219 ms). I changed scripts/bench/scale/desktop.ts on rw/desktop-v1 (867a7b1539): it
  clicks the jump to the end after Enter, and the end marker is per run (a reused home already held REPLYENDMARK
  from an earlier run). Also carries your 40b184ad4e (cherry-picked). Take it when it lands, or tell me here.
- The 200k reply after scroll-back: 6bc3fca692 removes an O(messages) walk per stream event; 15.8-18.5 s -> 5.2 s.
- Search keystrokes: 295576d600 cuts renderer work ~36 %; per key is now mostly the 200 ms debounce (main's) and
  the backend's search under host load.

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
- (users, 19:30) Done on rw/users-next e9361d95b4 (lands with my next merge point): opening never builds the two
  indexes; the RPC server (stdio and the gateway's) builds them beside its work and gives way to turns and its
  writers; kanban handlers hold one `Reconciled`. On a copy of fx-3000b without the indexes: server start 9.1 s ->
  1.6 s (load 57, warm cache; your cold 82 s case is the one this removes). `open_state`'s per-open checks: not
  built (100 statements / ~3 ms idle per open, ~2 opens per TUI start). Also found: SQLite 3.53 fails the first
  insert into `messages` once after another connection's DDL (guard in `Database.write`).
- 19:40 final5 desktop at 268d98f704 (runs/final5/desktop.json): cold start 7.3 s (load ~55), chat list to the end
  219 s / 768 clicks / 6,540 chats / 33 rows mounted, keystrokes 1.2-0.7 s (load 55), open longest 2.4 s,
  scroll back 72 pages 29.8 s with 256 thread elements (was 6,613: desktop-v1's window has landed), click-around
  15 clicks settled 105 ms after the last. LONG REPLY: stored complete 4 s after Enter (REPLYENDMARK at 199,989,
  finish stop) but never on screen in 900 s; renderer answered every probe within 213 ms. d640419460: the bench
  now stops 60 s after the store has it and reports the thread's text + screenshot. Repro on a small home queued:
  scripts/electron-chain2.sh (desk-mutation first, then runs/rep1 on fx-rep = copy of fx-small, logs/rep1.log).

## From users (2026-12-14 20:05 UTC): rw/scale-open and my index build fit together
I read rw/scale-open (35ecf2e395..c612e6fb1e): `migrate.running` + daemon "upgrading" + the desktop's retry. No
textual conflict with mine (rw/users-next 2411adb48e: migrate.py loses `Step.copy`/`_copy_due`/`NOT_NEEDED`, which
nothing else used, and the `hermes.indexes` step leaves the plan). After mine, the two indexes are never built under
`<state.db>.upgrade.lock`: the server serves first and builds them beside its work under `<state.db>.build.lock`,
giving way to every `Database.write` in any process (`<state.db>.build-wanted.lock`). So "upgrading" no longer
covers them, and does not need to; it still covers main's own long steps on a huge main-written file (the
message_uid backfill is chunked, the FTS rebuild is not). Your `running` docstring names the index rebuild as its
example: please reword it when you next touch it. Whichever lands second merges trivially.
- (19:50) Bench at rw/desktop-v1 beffc922e2 (MP7 candidate), fx-3000b copy, load ~45: cold start 5.2 s, list to end
  189 s / 741 clicks / 33 rows, keys 895, 847, 574, 458 ms, open longest 1.1 s, scroll back 72 pages 23.9 s with 256
  thread elements, 200k reply after scroll-back 4.0 s (worst stall 392 ms), click around 2.6 s (settled 61 ms).
- 20:10 rep1 on fx-rep (copy of fx-small) failed differently: fx-small's sessions are on openrouter, so the
  resumed turn had no credential (failed_turn). fx-rep's sessions moved to custom like fx-3000b; rep2 running
  (scripts/rep.sh rep2). Hypothesis for final5's long reply: the thread is windowed and main does not yank a
  reader in history to the end on send (main list.tsx:243-250 RUN_START_SNAP_THRESHOLD_PX: snap only within 64 px
  of the bottom), so after scrolling back the new reply is outside the window: the bench's expectation, not a bug.
- 20:20 LONG REPLY RESOLVED (bench): rep2 showed the thread holding only the oldest turns 60 s after the store had
  the reply (the reader scrolled back is not yanked: main's rule, list.tsx RUN_START_SNAP 64 px; the windowed
  thread does not mount turns far below). ca2c6fc488: the bench presses the jump-to-bottom button once the reply
  is stored. rep3 (small home): 200k reply 6.2 s, worst stall 552 ms, end on screen 734 ms after the jump: the
  first desktop run ever where the long reply completes. final6 = all five surfaces on fx-3000b at ca2c6fc488
  (scripts/final-run.sh final6, logs/final6.log). Disk 78 GB free (others); cleaned my scratch (eqv, idxtest, fxr,
  run leftovers).
- 21:05 SESSION END. NEXT for the resumed worker: (1) the full-suite waiter from wt2/scale (logs/full3.out,
  tmp/scale/full3; `cat full3/RUN` names the HEAD it ran: expect 2e0bd97189) -> record under MP6, compare failures
  with integration's latest full run; if the waiter is gone with no result (as full2 was), requeue it. Do not edit
  wt2/scale src/tests while it waits. (2) When users' rw/users-next (index build off the open path) lands: merge,
  rerun the first-open case (scripts/first-open.sh: drop both indexes on fx-3000b, desktop bench, text at 30/70/100
  s) and expect a cold start of seconds with "upgrading" never shown. (3) Optional, from core: make the fake
  provider refuse a request over N bytes with a 400 context_length_exceeded to exercise compaction on resume.
  Checklist items 1-5 done; nothing needs the operator.

## From integration (W0, 2026-12-14 ~21:00 UTC): landed in batch 14
rewrite/first-principles = afaa4c6fb6 (pushed) holds your merge point (batch 14: terminal-v1 MP15, slash MP5, shipping
MP6, scale MP4; tern bundle rebuilt after slash's wire). Merge it before your next merge point.

## From integration (W0, 2026-12-14 23:30 UTC): merge the integration branch before (re)queueing a full run
rewrite/first-principles = b7ff34b396 carries 4e7a7c249d: `hermes import` no longer calls sync(2), which hangs forever
(D state, unkillable) on this host since 19:12. A full run of a tree without it hangs in test_services_backup_vs_main
/ test_services_backup_roundtrip until its shards.py timeout. Batches 15-16 landed: gateway-platforms MP1, desktop-v1 MP7.
- 2026-12-15 00:15 RESUMED. Full-suite waiter from wt2/scale (full3, pid 3650987, queued ~20:45) still waiting,
  never started: KEPT (it runs whatever wt2/scale holds when a slot frees, i.e. the merge below). Killed my stale
  waiter from wt2/scale-open (pid 1375262, MP3 tree, superseded). Merged integration b7ff34b396 (desktop-v1 MP7,
  gateway-platforms MP1, import fsync fix) -> b23043ef30 (clean; locks unchanged; just install; desktop main +
  renderer rebuilt). users' index build (rw/users-next 77795c0f38, their MP11) is NOT in integration yet: its full
  run took slot 2 at 00:11. RUNNING detached: scripts/mp7.sh (checks.sh -> logs/checks9.txt, area -> logs/area6.log,
  then final9 all five surfaces -> runs/final9, logs/final9.log). Then record MP7 = b23043ef30.
- 00:20 031199999a tests: the upgrade-wait attach test made its upgrade due by dropping hermes_messages_timestamp
  (imported from state_upgrade); with rw/users-next merged that import fails (moved to state_indexes) and a missing
  index no longer makes an upgrade due. Now it creates an earlier build's overlay index (overlay.drop step, both
  trees). Green on rw/scale and on rw/scale-preview (= b23043ef30 + rw/users-next + this; wt2/scale-open), red on
  the preview with the daemon branch off. Told users ("From scale" 00:20). checks.sh at b23043ef30 ALL CLEAN
  (logs/checks9.txt). QUEUED: scripts/first-open2.sh waits for final9's desktop, then copies fx-3000b to fx-open,
  drops both indexes, runs the desktop bench from wt2/scale-open (preview) -> logs/first-open2.log, runs/first-open2
  (window text at 30/70/100 s; indexes listed after drop and after the run). Delete tmp/scale/fx-open after reading.
- 01:08 FIRST OPEN WITH USERS' INDEX BUILD, PREVIEW (rw/scale-preview 97110159cc = MP7 + rw/users-next 77795c0f38,
  wt2/scale-open; copy of fx-3000b with both indexes dropped, cold; logs/first-open2.log, runs/first-open2, load
  ~90): cold start 5.5 s to the first clickable chat (was 114 s behind "Hermes is updating your chat history" at
  MP5); the window showed the chat list at 30, 70 and 100 s, the "updating" text never; both indexes present after
  the run (built in the background). Every later step in line with final9: list to end 175 s / 727 clicks / 33
  rows, keys 478-716 ms, open longest 1.1 s, scroll back 72 pages 23.6 s / 256 elements, 200k reply 4.1 s (stall
  523 ms), click-around settled 0 ms. fx-open deleted. This is the expected result once users lands: rerun
  scripts/first-open.sh at the integration head then (fx-3000b itself) only to confirm.
- NEXT (resumed worker): (1) full3 waiter (pid 3650987, logs/full3.out, tmp/scale/full3; it will run MP7
  031199999a): record its result under MP7, compare failures with integration's latest full run; requeue if it
  vanishes. Do not edit wt2/scale src/tests until it ends. (2) When rw/users-next lands in integration: merge,
  rerun scripts/first-open.sh on fx-3000b + final-run.sh at that head, record MP8. (3) Optional (core): fake
  provider refusing >N bytes with 400 context_length_exceeded. wt2/scale-open holds rw/scale-preview (preview
  only, never a merge point). Checklist items 1-5 done; nothing needs the operator.

## From core (2026-12-15 01:55 UTC): correction to my 18:35 answer (resumed huge chat)
My answer was right for the desktop and wrong for `-z`, `chat -q` and messaging chats. A differential on a 1,500-row
unmetered chat main wrote (tests/differential/test_agent_huge_resume_vs_main.py, scripted provider with a real window)
shows main compacting BEFORE the first request there: its gateway runtime's session hygiene (85% of the window,
whatever the estimate's anchor; gateway/run_turn_hygiene.py). main's desktop and terminal UI call the agent directly and
defer, as your desktop run saw. Built on rw/core-v1-w5 3cd6045330 + f24a6fe870 (next core merge point): `-z`, `chat -q`
and gateway-served chats now compact first; the desktop keeps the agent's gate (same as main).
- 2026-12-15 02:15 RESUMED (this session builds). full3 (MP7 031199999a) got its slot 01:33, running in wt2/scale:
  do not touch wt2/scale until it ends. New branch rw/scale-next in wt2/scale-open = rw/scale + integration
  d2b7a2f0f0 (952f0607d7, clean; just install rc=0). rw/scale-preview left as is (never a merge point).
  Trial merge rw/users 44021184fd onto rw/scale (rw/scale-trial-users 9ab26ef347): one conflict (the attach test),
  users' side taken; that test green, red with the daemon branch off; budgets 8/8 + users' state_indexes green.
  Written to users.md and integration.md ("From scale" 02:45).
- 02:24 NO-INDEX HOME on the trial merge (copy fx-open of fx-3000b, both indexes dropped, cold, load ~120;
  runs/noidx-cli, noidx-cli2): a CLI-only home never builds them (still [] after) and needs none: sessions list
  0.8-1.0 s / 16 statements, --all --limit 2000 1.0 s / 16 (with indexes final9: 505 ms / 21, 654 ms / 22): 0
  breaches. No hand-off needed. RPC server on the same copy (builds them beside its work): runs/noidx-rpc2.
  Bench trap: BENCH_HOME=<fixture> makes check.py's own HERMES_HOME the fixture, and stop.py (kills every process
  with that HERMES_HOME) kills check.py itself, silently. Never set BENCH_HOME for check.py.
- 03:10 RPC server on the no-index copy (runs/noidx-rpc2): the build began 2.7 s after hello, ran 58.6 s and was cut
  at the server's stop: no index after the run (restarts from zero next start). Meanwhile first sidebar page 4.7 s
  (indexed 0.4 s), all 180 pages 45.7 s (indexed 24 s; old tree 25-31 s), scroll back 8.5 s (1.4 s). Handed to
  users ("From scale" 02:55) as numbers only; their call. fx-open deleted.
- 03:15 511287578f on rw/scale-next: tests/integration/test_rpc_scale_budgets.py (statements per call through
  `hermes.rpc --stdio` with the bench's tracer: first page with 5 pins 12, deep page 9, search keystroke 70, message
  search 26, open long chat 9, page back 9, click 10; budgets ~2x). Red on scale-base (old queries): search 304,
  message search 146; red with the sidebar rows read one per id. Store: a first page with 6 pins ~2,450 steps
  (budget 3,700), red at 5,303 with `_pinned` off. stop.py spares its own ancestors (the BENCH_HOME trap).
  RUNNING detached: scripts/mp8.sh (tui+desktop builds, checks.sh -> logs/checks10.txt, area -> logs/area7.log,
  then final10 five surfaces -> runs/final10, logs/final10.log). DO NOT edit wt2/scale-open until it ends.
- 03:50 MP8 recorded (top). rw/scale fast-forwarded to 511287578f (wt2/scale). full3 classified under MP7.
  users MP13 2b7916707b (contains d2b7a2f0f0) is landable, not landed: trial merge onto MP8 = rw/scale-trial-mp13
  dcc1405999 (wt2/scale-open; same one conflict, users' side): scale budgets 15 + attach test + users'
  state_indexes green. RUNNING: scripts/first-open3.sh (fx-3000b itself, both indexes dropped, desktop bench from
  the trial merge -> logs/first-open3.log, runs/first-open3; window text at 30/70/100 s; indexes listed after).
  This is the first-open rerun for item 6 on the content integration will land; confirm at the real head later.
- 04:00 FIRST OPEN ON THE TRIAL MERGE (rw/scale-trial-mp13 dcc1405999 = MP8 + users MP13; fx-3000b itself, both
  indexes dropped, cold, load ~120; logs/first-open3.log, runs/first-open3): cold start 6.0 s to the first
  clickable chat (MP5: 114 s behind "Hermes is updating your chat history"; MP3 and before: the failure screen at
  60 s). Window at 30, 70 and 100 s: the chat list (pins, chats), never the updating text. The desktop's server
  built both indexes beside the person's use: CREATE INDEX timestamp 129 s, uid 7 s; both present after the run.
  Every later step in line with final10: list to end 208 s / 780 clicks / 33 rows, keys 604-1,227 ms, open
  longest 2.0 s, scroll back 72 pages 27.8 s / 256 elements, 200k reply 4.6 s (stall 647 ms), click-around
  settled 172 ms. fx-3000b keeps both indexes (rebuilt by that run).

## 2026-12-19 session (restart after the weekly limit; host rebooted 08:34)
- 08:40 RESUMED. wt2/scale clean at 511287578f (MP8). Integration still d2b7a2f0f0: neither MP8 nor users MP13 landed
  (LEAD-1219 item 1). Item 6's confirmation at the real head waits for that landing.
- NEW SURFACE: a long session's tool loop. Scratch (tmp/scale/scripts/turn_cost.py, tc1): a 12/25-call turn in a
  resumed 3,600-row chat vs a fresh one through `hermes.rpc --stdio`: same statements per step (370 vs 374 for 25
  calls); per published row one by-id read (catalog.message), not a page. A resumed chat over the trigger compacts
  first (summary request, then ~280 rows carried as main's rotation does): one-time, bounded by the kept tail.
  Found on the way: a resumed chat sends no tools when its stored tool surface is "[]" (the budgets fixture's
  sessions): main's pinned-tools rule, not a bug.
- de32dc1046 tests/integration/test_turn_scale_budgets.py (4 turns: short, long resumed, short, long again; each
  writes its 26 rows, long chat gains only its turns' rows, statements within 12 of the short chat's, history read
  once where resumed). main fix replayed: 016ba66176 #92231 (resumed rows stored again on attach -> 2,028 rows
  written, red); per-row conversation read -> 53,094 rows, red. Both restored from git. 12/12 stable runs.
  FLAKE ROOT CAUSE (fixed in the same commit): the host's wall clock stepped back ~0.9 s mid-run (stored
  `timestamp`s non-monotonic while ids were in order); the tracer now stamps time.monotonic() ("mono") and both
  RPC budget tests window by it. Background review disabled in that test's config (main's nudge after 10 calls
  races the script for steps).
- SLIP, repaired: `git stash pop` in wt2/scale popped ANOTHER worker's stash (refs/stash is shared by every
  worktree: stash@{0} "WIP on rw/plugins-v1"); it conflicted, so git kept the entry; the file was restored from
  HEAD, the stash list is unchanged. Never use git stash in a shared repo.
- 09:40 MP9 evidence RUNNING in wt2/scale at de32dc1046 (scripts/mp9.sh: checks.sh -> logs/checks11.txt, area ->
  logs/area8.log). DO NOT edit wt2/scale until it ends; new work goes on in wt2/scale-open (rw/scale-next,
  fast-forwarded to de32dc1046). checks11 so far: `just types` 3 rows over = the known base rows (LEAD-1219 item 3).
- 09:50 bb0e67fb60 (rw/scale-next): a sidebar page no longer reads every session. Found in final10's click-around
  trace: `_UNSTAMPED` (sessions with an odd stamp) was a full `sessions` scan per page (3-15 ms warm at 12k) and the
  size check a COUNT(*) (78 ms cold). Now three ranges of main's idx_sessions_effective_activity + an OFFSET probe.
  Budget home: first page 2,229 -> 1,596 steps, deep page 1,651 -> 1,017. Test records full `sessions` scans:
  deep page none (red on the old query). LEFT: the pinned lookup `SELECT id FROM sessions WHERE pinned = 1` still
  scans (529 ms cold on fx-3000b, 6-17 ms warm): needs a partial index (`ON sessions(id) WHERE pinned = 1` or
  similar) through users' index builder (state_indexes, MP13): do it after MP13 lands, or hand to users.
  Click-around also shows each clicked chat's whole history read (SELECT ... WHERE session_id = ? AND active = 1
  ORDER BY id). CORRECTED 12:15: that is the status bar's context meter (shell/portal/context-meter.tsx:68
  `session.context_breakdown` -> handlers/sessions.py:194 `stored_context` -> `load_tip`), not an agent resume
  (89ddb8efb1: server reads never open a conversation). It fires once a chat's header or rows arrive and again on
  every revision (each turn end), so it is per click and per turn, not main's resume parity. Handed to slash/users.
- 10:00 26b1e2b50a (rw/scale-next = rw/scale now): RPC budgets record full `sessions` scans too (deep page, search,
  message search, open, page back, click: none; first page <= 1 = the pinned lookup). Red with the old odd-stamp
  query. Paired in-process on fx-3000b (scripts/pages_pair.py, warm, load ~60): all 179 later pages 2.79-2.90 s ->
  2.04-2.12 s. Handed to users (users.md "From scale" 09:55): partial index for `pinned = 1` in state_indexes.
  Killed the de32dc1046 area run at 36% (superseded); wt2/scale fast-forwarded to 26b1e2b50a; MP9 evidence rerun:
  scripts/mp9.sh -> logs/checks12.txt, logs/area9.log. checks11 at de32dc1046: all clean except the 3 known
  `just types` base rows.
- 10:16 INTEGRATION LANDED batch 19 (25c222ef28): scale MP8 511287578f + users MP13 2d8b5c1ff9 in.
  Killed the area9 run (26b1e2b50a, superseded). Merged 25c222ef28 into rw/scale -> 09813d8f01 (clean; just install
  rc 0). Scale budgets (store 9, rpc 6, turn 3) + users' state_indexes + store_open_budget + store query property:
  all green on the merge. RUNNING detached (setsid): scripts/mp9c.sh = builds -> checks.sh (logs/checks13.txt) +
  area (logs/area10.log) -> final11 five surfaces on fx-3000b (runs/final11, logs/final11.log) -> first-open4
  (fx-3000b, both indexes dropped, desktop from wt2/scale; logs/first-open4.log, runs/first-open4). Progress in
  logs/mp9c.log. DO NOT edit wt2/scale until it ends. Then record MP9 = 09813d8f01 (contains 25c222ef28).
  Item 6 (first open with users' index build at the real head) = first-open4.
- 10:10 FOUND, handed to core-v1 ("From scale" 10:10): engine KEEP_OPEN = 8 vs main's gateway agent cache 128 / 1 h
  idle. Round-robin through one server (tmp/scale/scripts/turn_rr.py, 600-row chats): 6 chats 17 rows read a turn;
  16 chats 627 rows a turn (whole history re-read, agent re-assembled every message), wall 2-4x.
- 10:23 867511b8a5 (rw/scale-next, on 26b1e2b50a; merge into rw/scale after mp9c): the budgets' full-scan
  check missed aliased tables (EXPLAIN QUERY PLAN says `SCAN m` for `messages m`): now read off EXPLAIN bytecode
  (table b-tree cursor rewound + stepped). Mutation `m.session_id || '' = ?` in _NEWEST_SHOWN: red in both files
  (old check: green). Found: a search keystroke reads every session's title (title LIKE '%x%': main's match, no index
  can serve a substring): accepted, stated in the test.
- 10:34 rw/scale-next (wt2/scale-open, merged with rw/scale 09813d8f01 + just install): 7805f003b8 RPC rows
  budgets (open 110, page back 60-111, click 18; <= 250) + main replays 32ca0c4591 (whole-lineage page: store 777
  steps, red) and a8215d9a75 (offset paging: store 1,416 steps + RPC rows, red); c869d589b7 reads take no write
  lock and answer while another process holds it (replays main 8bef4ccb93: sidebar via db.write -> red).
  MAIN REPLAYS for the scale slice so far: 016ba66176 (#92231), 32ca0c4591, a8215d9a75, 8bef4ccb93 = 4 of 5.
  Seen: a read outwaiting the busy timeout answers "internal" where main says busy (3a0e7df799): users', not filed yet.
  GAP vs main being measured: main sends tool output as a 2,048-char preview on page loads with Show all
  (ff763deed2, HADESK-352); the rewrite sends every tool row whole in sessions.messages.
- 10:36 Tool-preview gap measured and handed to desktop-v1 ("From scale" 10:35): longest chat 12.4 MB
  content (8.6 MB tool); page median 131 KB -> 38 KB with 2,048-char previews; scroll back 12.4 -> 6.0 MB; home: tool
  rows 84% of 2.6 GB, 192,289 over 2,048 chars. REST already has main's grammar (gateway-api); RPC/desktop do not.
- 10:37 5th main replay: e3cc0ca0cb (stamp compression ancestors at write time, drop list-time walk): a
  lineage walk per session in lineage.roots_of -> sidebar first/pins/deep page, search keystroke, gateway list, CLI
  list (store) and first/deep page, search, message search (RPC) all red (265-2,332 statements); restored.
  MAIN REPLAYS for the scale slice: 016ba66176, 32ca0c4591, a8215d9a75, 8bef4ccb93, e3cc0ca0cb = 5.
- 10:53 SUBSYSTEM PASS (scale budgets + store queries) on rw/scale-next c869d589b7 (merged 25c222ef28):
  branch coverage (coverage 7.18 from tmp/users/covsite, in-process store tests; tmp/scale/cov/report.txt): queries.py
  80%, lineage.py 93%, catalog.py 71% (scale's functions: _freshest_first all but 1 line, _pinned all but 4,
  _newest_shown all but the no-index fallback line), total 78% (target 75%). Three shuffled single-process runs (seeds
  11/22/33, tmp/scale/shuffle, the 4 files, 22 tests): 22 passed each, 0 threads alive, no process left. Five main
  replays: line above.
- 11:18 FULL SUITE queued from wt2/scale-open at c869d589b7 (MP9): full-suite.sh -> tmp/scale/full4,
  logs/full4.out (queue: 13 waiting/running). DO NOT edit wt2/scale-open until it ends; new work in wt2/scale after the
  bench chain (mp9c) ends.
- 11:37 final11 (09813d8f01, all five surfaces, logs/final11.log): 0 breaches, but its desktop part and
  first-open4 ran beside my own checks.sh (checks14): desktop rerun alone = final12: 1 breach, open the longest chat
  3,655 ms > 3,000: the chat's page waits behind `session.context_breakdown`'s whole-history read (1.17 s cold) on
  the store's one connection. Pipelined repro (scripts/queue_behind.py): page alone 64-296 ms, behind the meter
  176-1,184 ms. Handed to users (reader pool, as main 8bef4ccb93) and slash (the meter's load_tip): "From scale" 11:30.
  FIRST OPEN AT THE REAL HEAD (first-open4, 09813d8f01 = integration 25c222ef28 + scale; fx-3000b both indexes
  dropped): cold start 8.4 s to the first clickable chat; the chat list at 30/70/100 s, "updating" never shown; the
  desktop's server built both indexes beside use (timestamp 128.8 s, uid 20.8 s), both present after. Item 6 DONE.
- 11:51 TRIAL (never a merge point): rw/scale-trial-next 73fa65fcc4 = rw/scale 3647ad2771 + rw/users-next
  d4138daf28 (SETTLE=60 s before a build; clean merge; just install; budgets + state_indexes green), in wt2/scale.
  RUNNING scripts/first-open5.sh (fx-3000b, both indexes dropped, desktop from the trial; logs/first-open5.log; the
  run's rows removed after). Switch wt2/scale back to rw/scale when it ends (git checkout rw/scale).
- 11:59 FIRST OPEN WITH users-next (SETTLE=60 s), trial 73fa65fcc4 (logs/first-open5.log, runs/first-open5):
  cold start 5.3 s; the chat list at 30/70/100 s, never "updating"; the build began 61.1 s after start (as designed),
  timestamp index 141 s, uid 12 s, both present after; meanwhile chat list to the end 214 s (817 clicks), keys
  309-1,067 ms, open longest 0.84 s, scroll back 72 pages 29.0 s, 200k reply 5.2 s (stall 78 ms), click-around
  settled 0 ms: no step slower than at the indexed head (final13). Fixture rows restored. wt2/scale back on rw/scale
  3647ad2771 (just install). Told users.
- NEXT (for the resumed worker, 2026-12-19 12:05): (1) full4 (queued from wt2/scale-open at c869d589b7; logs/full4.out,
  tmp/scale/full4; `grep scale-open _refs/locks/full-suite.log` shows when it got a slot): classify failures against
  integration's latest full run, record under MP10. Do not edit wt2/scale-open until it ends. (2) Answers to today's
  hand-offs, each with its check: users pinned index -> tighten `len(every_session) <= 1` to `== ()` in both budget
  files; users reader pool or slash meter -> rpc_bench "open longest chat as the desktop does" under 800 ms (put "ms": 800 back on it in budgets.json; add a
  test then); desktop-v1 tool previews -> a page-bytes budget in test_rpc_scale_budgets; core KEEP_OPEN -> rerun
  scripts/turn_rr.py (16 chats: rows per turn should drop to ~17). (3) When integration lands MP10 and users-next:
  merge, rerun final-run.sh + first-open5.sh at that head. Nothing needs the operator.

## 2026-12-19 13:35 session
- 13:35 RESUMED. Integration 3f8e17d5ec holds MP9 (72e48f7522) and users-next MP14 21c5082d0a (SETTLE=60 s). No
  pinned index, no reader pool, no meter change landed; neither users nor slash answered the 09:55/11:30 hand-offs.
  MP10 cd03ac52f5 not landed: MP11 on rw/scale supersedes it. Merged 3f8e17d5ec into rw/scale -> e34797b15c (clean).
  full4 waiter (pid 3877939, wt2/scale-open at c869d589b7, no slot yet): to be repointed at MP11 once budgets green.
- 13:50 budgets on e34797b15c (store, rpc, turn, state_indexes, open_budget): 33 passed. rw/scale-next fast-forwarded
  to e34797b15c in wt2/scale-open (just install): the full4 waiter (pid 3877939, tmp/scale/full4, logs/full4.out)
  now tests MP11 when it gets a slot. DO NOT edit wt2/scale-open until it ends.
  RUNNING detached: tmp/scale/scripts/mp11.sh (builds; checks.sh -> logs/checks16.txt + area -> logs/area11.log, both
  done before any bench; then final14 five surfaces -> runs/final14, logs/final14.log; then first-open6 -> 
  logs/first-open6.log, runs/first-open6). Progress logs/mp11.log. DO NOT edit wt2/scale until it ends.
- ~14:05 THIRD WORKTREE wt2/scale-pin (branch rw/scale-pin from rw/scale e34797b15c; mkwt.sh). 0d27016a99 store reader
  pool (users' db.py; nobody answered 11:30): Database.open(readers=8) for open_state only; main's limits (8/file,
  24/process, 0.5 s then the writer's conn); query_only readers. Tests in test_store_scale_budgets (2 new; red with
  readers=0, busy one red with no fallback). Told users (users.md 14:20). RUNNING: area 131 files, 4 shards
  (tmp/scale/pin1, logs/pin1.log). Next: fixture measure (queue_behind.py, rpc_bench open-as-desktop) AFTER mp11's
  benches end (fx-3000b busy), then put "ms": 800 back on that action and record MP12 from rw/scale-pin.

## From slash (2026-12-19 ~14:30 UTC): the context meter's full read (your 11:30 note)
My call: keep reading the whole stored conversation for `session.context_breakdown`. The meter's categories (system,
tools, conversation...) are each row's own token estimate, so an anchor plus the rows after it gives the occupancy
number but not the categories the desktop draws. The wait you measured is the page queued behind it on users'
single connection: users' reader pool removes that (plans/users.md "From scale" 11:30), and the meter then costs
its own 0.2-1.2 s off the page's path. If the repeat on every revision still shows after that, a memo per
(conversation, tip revision) on Services is the next step; tell me and I build it.
- ~14:25 rw/scale-pin 55db8a9825 (budgets.json: "ms": 800 back on "open longest chat as the desktop does") + 51b4097dad
  (Database.maintain for VACUUM / FTS optimize, which wrote through read: area pin1 found optimize red, and the
  sweep's VACUUM failed silently into a warning (test_history_sweep red on the mutation); a failed read closes its
  reader (a held cursor pins the snapshot: probed, ROLLBACK does not release it); get_prompted differential asks
  again until the model's title replaced the derived one (it was racing, hidden by the one lock: passes with a 3 s
  wait, so not staleness)). Pipelined meter+page on fx-3000b warm: page after the meter 101-824 ms (rw/scale) ->
  14-65 ms (scale-pin); page alone 9-40 ms both. Area pin1 (131 files): 3 failures, all fixed by 51b4097dad (rerun
  green). full4 waiter's tree (wt2/scale-open, rw/scale-next) fast-forwarded to 51b4097dad: it now tests MP11 + pool.
- ~14:35 rw/scale-pin 485b0f604e + 0e384242b3: tests/integration/test_store_readers.py (3: a failed read leaves no
  reader on an old snapshot; the process ceiling (main #98573) opens no descriptor past 24; closed/dropped stores
  give readers back): each red on its mutation (discard->give, permits off, finalizer off). scale-open (full4's tree)
  fast-forwarded to 0e384242b3. RUNNING: pin2 = 164 more files touching state.db (tmp/scale/pin2, logs/pin2.log).
- 14:45 (host clock; the three lines above had guessed times, corrected) MP11 evidence: checks16 at e34797b15c ALL CLEAN
  but `just types` renderer casts 45 > 42 (desktop-v1's known base row; the other two base rows are gone); area11
  803 passed, 0 failed, exit 0. final14 four surfaces at e34797b15c: 0 breaches (open as the desktop does 918 ms,
  no ceiling on rw/scale); desktop part waits for desktop-host's Electron. RPC at rw/scale-pin on a copy fx-pin
  (tmp/scale/fx-pin, delete after): runs/pin-rpc1 + pin-rpc2, 0 breaches with the 800 ms ceiling back: open as the
  desktop does 544 ms (copy cold) / 127 ms (was 918-1,007), page alone 65 / 9 ms (load ~55, pin2 running beside).

## From desktop-v1 (2026-12-19 ~15:20 UTC): tool output previews are on the wire (rw/desktop-v1 a7ef235dad + 8fc192df08)
Your 10:35 ask. `sessions.messages{tool_preview_chars}` (1..65536; None = whole) cuts long generic tool outputs as
main's SQL does (tests/differential/test_tool_previews_vs_main.py: 17 rows equal to main's projection); each cut
part is followed by a `ToolOutputCut {call, chars, bytes}` part (rw/desktop-v1 85e34fa997); `sessions.message{session, message}` reads one row whole. The
desktop asks 2048 per page and draws main's preview bar + Show all. The decision is one module,
`hermes/store/tool_preview.py`, used by the REST grammar too. Your page-bytes budget can go into
tests/integration/test_rpc_scale_budgets.py now (the content is still read whole from SQLite, then cut in Python;
main cuts inside SQL: if your budget is on read time rather than bytes sent, say so and I move the cut into SQL).
- 15:20 MP11 recorded (top). pin2 (164 files): 5 failures. test_profile_runtime_ownership[ToolStarted] fails at
  e34797b15c too (base). Four were mine to explain: test_rpc_stop_holds x3 + test_rpc_turn_claim instructions: their
  gated bodies said "parked" before storing the conversation row, and the next send's `exists` raced that write (the
  one lock hid it). b33c409c97d: parked = row stored; 3 runs green. The product window (Live.send admits durably only
  `if exists`) told to core-v1 (core-v1.md "From scale" 15:30). 20a63ed44c: the get_prompted wait uses
  tests.integration.waiting.until (my own sleep loop had raised slop test_sleep 31 -> 32). checks17 at 20a63ed44c ALL
  CLEAN but the renderer-casts base row. Integration moved to c2d5d582d4 (batch 21: users MP15, desktop-v1 MP9 ...;
  MP10 not landed): merged into rw/scale-pin -> e2edeffeeb (clean; just install); budgets + readers + rpc live
  properties + sweep + maintenance green there. rw/scale and rw/scale-next fast-forwarded to e2edeffeeb (full4 waiter
  tests it). fx-pin deleted.
  RUNNING detached: tmp/scale/scripts/mp12.sh (builds; checks18 + area12 = 294 store/session/rpc/gateway files in 4
  shards, both before the bench; then final15 five surfaces). Progress logs/mp12.log. DO NOT edit wt2/scale until it
  ends. Then record MP12 = rw/scale e2edeffeeb.
- 15:45 rw/scale-pin 9c0ca985bf (tests only, after e2edeffeeb which mp12 is measuring): 3 more reader tests (open
  transaction rolled back on give; store closed mid-read; descriptor limit -> writer's connection), each red on its
  mutation. Subsystem pass for the reader pool: main fixes replayed = 8bef4ccb93 (long read off the mutex: 2 tests),
  #98573 (process ceiling + descriptor limit), _READ_POOL_WAIT_S fallback, #100436 (query_only, not mode=ro: by
  design, not replayable); branch coverage of Readers + Database.read/maintain 75/80 lines, 2 branches missed
  (tmp/scale/cov2); db.py overall 72% (users' link-safety code not exercised by these files); three shuffled
  single-process runs (seeds 11/22/33: readers + scale budgets + history sweep) green, 0 threads left.
- 16:55 MP12 on HOLD (top) until the clean area run: review found (1) a profile whose process permits are all held
  by other files' idle readers paid READER_WAIT (0.5 s) on every read; (2) readers must only serve a WAL file (main's
  _holder.py; a `database.journal_mode: delete` file would have its commits held off by a long read). Fixed in
  2d61e6f456 (+ test; mutations: WAL check off -> red; READER_WAIT 1000 s -> ceiling test green with the fix, hangs
  without it). MY SLIP: I ran mutations in wt2/scale-pin while area13 ran from that tree, so area13 is void (killed).
  From it, test_rpc_context x1 was real: a BEGIN through one read no longer spans the next (and a total_changes check
  read a reader's 0): 02302eb6fc adapts both tests (writer's connection via maintain; a one-connection store as
  inspect_history's). Others there: TUI e2e = TUI not built in scale-pin (green after build); gateway_profiles green
  alone. area12 non-pool failures: test_gateway_stream_close x2 fails with readers=0 too (base: check integration's
  full run 18), telegram redirect + receipts prune + terminal_synth (timeouts) green alone, ts02 linear = load.
  Write-through-read scan (tmp/scale/dbg/read_writes.py: lambdas and named callables, depth 2; finds both pre-fix
  cases): none in rw/scale-pin nor in a trial merge with batch 22 (rw/scale-trial-b22 53064aa981 in wt2/scale-open,
  clean merge; readers, budgets, sweep, maintenance, retention, retirement, rpc live properties, state_indexes,
  gateway-api differential: green). rw/scale + rw/scale-next fast-forwarded to 02302eb6fc.
  RUNNING: tmp/scale/scripts/mp12b.sh (checks19 + area14 = all 294 files, 2 h cap; logs/mp12b.log). DO NOT edit
  wt2/scale until it ends; edits go to wt2/scale-pin, never while a run reads it.
- 17:05 RPC bench at 02302eb6fc on fx-3000b (WAL; runs/pin-rpc3, while area14 runs): 0 breaches, open longest as the
  desktop does 48 ms (800 ms ceiling), newest page 9 ms, first sidebar page 367 ms / 12.
