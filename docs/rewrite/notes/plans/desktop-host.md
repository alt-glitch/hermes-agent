# Plan: desktop-host (the Electron main process at parity with main)

Worker `desktop-host`. Worktree `/home/dev/workspaces/_refs/wt2/desktop-host`, branch `rw/desktop-host` from
`rewrite/first-principles` (87288d4c0f). Wrapper `/home/dev/workspaces/_refs/wt2/desktop-host.sh`.
Scratch `/home/dev/workspaces/_refs/tmp/desktop-host/`. Brief: `briefs/WORKER-v1.md` + kickoff (round 2, 2026-12-14 18:18).
A fresh agent resumes from this file plus `git log rw/desktop-host`.

## STATUS (progress bars, 2026-12-19 17:05 UTC, session 6)
```
IPC ledger rows decided    [####################] 307/307  (kept 149, merged 99, missing 59)
Ledger rows read or tested [#############-------] ~168/307 (+ ~80 only located in main, not read side by side; guess 0)
Missing rows closed        [#########-----------]  48/107 since 14-12 (107 missing at start, 59 left; UNPROVEN_AT_MOST 59)
Item 3 features, E2E done  [########------------]   4/10   (tray, deep links, single instance, HUD + Quick Entry)
Item 3 features, in part   [########------------]   4/10   (native menu: macOS only; notifications; windows; permissions)
Item 3 features, shipping  [....................]   2/10   (auto-update, packaged launches: shipping's, verify on my head)
Merge points recorded      [################----]   MP1-MP3, MP7 at ca2153f393 = LAND THIS (MP4 held; MP5, MP6 superseded)
Subsystem proof (item 4)   [################----]  replays 60+ red; shuffled x3 clean (MP7); branch coverage open (bun has none)
```
- Item 3, E2E green in real Electron (s5d-host 251/0, s5g-app 213/0): tray (tray.test), deep links warm and cold
  (app.test 'second launch', 'deep links at a cold start'), single instance (second launch hands off and exits),
  HUD + Quick Entry (windows.test). In part: notifications (host side E2E in notifications.test; click -> chat focus
  not yet), multiple windows (windows.test, window-size.test; pop-out rows left), permissions (permissions.test for
  the app's pages; guest pages/plugins vs main left), native menu (macOS only, as main; menu.test property; no E2E
  possible here). Outside item 3, also E2E green: F12 claim, clipboard image paste, uninstall, right-click menu,
  Start anyway hold id, zoom guard, user-device quit.
- Ledger CAUTION: ~80 rows moved to read:main in bulk (ffc9fa23df, d97e7cba5d) were LOCATED in main (file:line),
  not read side by side; reading ~15 of them found 4 real gaps (all fixed in MP4). List under Next.
- Session 5 (15:00Z): worktree was clean. Merged integration c2d5d582d4 at 1c7e9337d2 (5 renderer conflicts, both
  sides kept: commands.tsx INPUT_SAFE + integration's typeToComposer/paging; services.ts; attachments.tsx;
  conversations.ts/live.ts imports). tsrs clean; `just types` now UNDER baseline everywhere (renderer casts 37/42).
  Host property+integration 776/0, renderer property 475/0 (host-suite-s5.log, renderer-prop-s5.log).
  Reaped my 6 orphans (4 Electron helpers + 2 ssh-standin, from e2ewt, by PID) for integration's 14:55 note; the
  E2E wrappers now reap anything under tmp/desktop-host/{e2e-tmp,e2ewt}/ after each run (a timeout-killed bun runs
  no finally). The merged harness has desktop-v1's group kill (30b4c7f474). Removed my fswt worktree (full suites
  are integration-only now, LEAD-1219 item 11). Wanted to clear tmp/desktop-host/e2e-tmp/* (536 MB): the safety
  check refused the rm; left for the operator or a later session (not retried).
  PID 107851 (`hermes.gateway --ensure` from my venv, HERMES_HOME under tmp/desktop-ui) is NOT mine: left alone.
  THE FLAKE IS FOUND (harness race, not product): 0e0aec67ae made a page call fail at once when the DevTools socket
  closes and name its expression; run 3 of the loop (e2e/s5-quit3.log) failed with "the page closed before replying
  to Runtime.evaluate of window.hermes.send('app.quit')". dbd399f2c4: Page.evalEnding / Driver.quit accept a reply
  or a typed PageClosed; every caller still asserts the exit code and no leftovers. The throttle experiments only
  moved the race's timing. Verification queued: bin/s5b-seq.sh (snapshot e2ewt at dbd399f2c4): host set incl.
  connections/tray/window-size/appearance (e2e/s5b-host.log), renderer set (s5b-r.log), quit tests x10 (s5b-quit*).
  checks.sh at dbd399f2c4 -> checks-s5.log.
  Slices this session: 5ae2d95c77 mcpOAuth.listen/wait/cancel (panels' 10:55 ask, answered in panels.md; 10
  integration tests, 3 replays red, E2E rows); ba846ae2a5 savePastedText -> merged (desktop-v1's large paste).
  Ledger unproven 72 -> 68.
  3237c9e34c cold-start deep link E2E (app.test 'deep links at a cold start'); workspace:sanitize -> merged (unproven
  67). NOTE for desktop-v1: main silently swaps a chat folder that no longer exists for the default; here the
  backend refuses it by name (rpc/handlers/projects.py directory) - check what the page shows then.
  37db39957f zoom re-assert as main (main/zoom-reassert.ts: in-page hash navigation, show/restore/focus, Windows
  maximize, Linux debounce + 3 settle checks, drift guard; 6 property tests, 4 replays red); E2E zoom.test.ts
  written (devicePixelRatio across hash routes): run it on the OLD snapshot first (reproduce), then the new one.
  s5b-host: windows.test 'the HUD ... moves' failed once ("timed out waiting for the HUD to follow", the xdotool
  pointer drag; passed in s4i/s4j): rerun alone before MP5.
  Found, not mine: main's Windows-desktop + WSL-backend mode (wsl-path-bridge.ts: /mnt/c and /c/ paths to C:\,
  other POSIX paths to \\wsl$\<distro>; native dialog defaultPath) has no counterpart in the rewrite's
  connections (desktop-v1's main/connections/**). The readFileText/readFileDataUrl ledger rows depend on it.
  1d50f5a4f4 user-device main-process half (userDevice.* x9: settings in main's user-device.json, authority,
  executor, descriptor; 23 tests, 7 replays red; ledger unproven 58). Renderer half + connection-eviction hook asked
  of desktop-v1 (desktop-v1.md 15:45). E2E rows written (rows/user-device.ts), not yet run in Electron.
  Earlier in s5: aec84e6fae (window close race, the s4e failures) and 523825f5ef (stand-in state file torn read).
  Zoom: the E2E zoom.test.ts did NOT reproduce the hash-route drop on the old build (s5d-zoom-old.log: 1/0 on
  dbd399f2c4, Linux, Electron 44); main verified it on win32/Electron 40. The fix stays (drift-guarded, a no-op when
  the level holds; property tests bite), the E2E is a guard only, not proof of the bug on this host.
  Shuffled runs (SPEC 2.6): first three (seeds 11/2024/90210) failed on order-coupled workspace-fs/-git tests
  (fixed 5f11e61368), T18 connections-store (load race in the lock protocol at staleMs 2; told desktop-v1 15:50)
  and once settings.test 'concurrent settings changes' (5 s timeout at load 60; passes alone 2.8 s). Rerun queued.
  Coverage (16:00Z, host property+integration at 77f6c542a7, bun --coverage lcov, tmp/desktop-host/coverage/):
  apps/desktop/main lines 8752/9893 = 88.5%, functions 1213/1377 = 88.1%; ipc lines 99.2%. Bun's lcov has NO branch
  records (BRDA 0), so branch coverage against 75% cannot be reported with bun; it needs V8 coverage under node
  (c8) - not done. Lowest main files: connections/remote.ts 46% (desktop-v1's), windows/kinds.ts 60%,
  user-device/index.ts 61%, connections/ssh.ts 64%, backend.ts 66% (E2E covers these; not counted).
  77f6c542a7: removing a connection forgets its agents' user-device settings (main onConnectionEvicted; re-pointing
  a connection id at another machine is not covered yet).
  Native menu (checklist 3): macOS only (Linux/Windows ship none, as main); menu.test property covers the
  template; no E2E possible on this host.

- SESSION 4 (2026-12-19, after the reboot): integration still d2b7a2f0f0 (merged). a4785ae564 fixes the claimF12
  E2E row (cause: earlier rows leave a session window focused, so F12 went to it; alone, a DevTools toggle sent
  before DevTools loaded re-opened it): app.test.ts 192/0, host set windows/notifications/window-size/tray 13/0
  (e2e/s4-app.log, s4-host.log). b584ee34f7 Settings > About > Uninstall (3 channels, main/uninstall.ts +
  uninstall-host.ts, src/settings/uninstall.tsx + hook in simple.tsx; 5 main fixes replayed red; ledger unproven
  279); desktop property+integration 718/0. E2E queued: e2e/s4-uninstall.log (uninstall.test + app.test) and
  s4-renderer.log (f12, clipboard-paste) via bin/s4-renderer.sh; src uninstall.e2e not yet run.
  Then: 69c8dc6c81 hermes://launch handled in main (never reaches the page; malformed tail still brings the
  app up; restores only a revealed main window); 5f484d1042 remote display reason as main (differential vs
  main's detectRemoteDisplay; boot fact remoteDisplay; persistent toast in the main window; ledger unproven 278).
  9443fb195b ambient.claim (automatic read-aloud claimed once across windows; ledger unproven 277).
  48389ec9e3 app-wide right-click menu (src/menus/edit-context.tsx, mounted in entry/root.tsx; property test, replay
  #91553 red; E2E written); b29dda3098 the browser pane's page gets it too (webview params; inspect element;
  guest add-word and copy image NOT drawn yet: need a host channel, ledger row context-menu:guest-add-word).
  s4d (snapshot b29dda3098): host 206/1 (windows.test 'quitting with every kind open' timed out on a
  Runtime.evaluate under load 62; passed at a4785ae564; rerun in s4e), renderer 3/2: edit-context waited for
  spelling rows (no Chromium dictionaries offline: E2E no longer expects them) and F12 binding (cause: the
  keyboard layer dropped plain chords while the composer had focus; main's INPUT_SAFE_ACTIONS fixed in
  53ba700520, desktop-v1 told). s4e (snapshot 53ba700520) queued: bin/s4e-seq.sh -> e2e/s4e-host.log,
  s4e-r.log (adds browser.test.ts for guest Copy image).
  s4e (snapshot 53ba700520, load 104): host 212/4: window.openBrowser, window.openInstance, git.worktreeCheck
  rows and (s4d) windows 'quitting with every kind open' all "no reply to Runtime.evaluate" on a NEW window's
  page; all passed at a4785ae564 under low load. Suspect load, but stream-throttle (8ac17c751c registers every
  app window and calls setBackgroundThrottling at creation) and the disable-renderer-backgrounding switch are
  the changes since: rerun these alone at low load BEFORE recording MP3; if they still fail, bisect
  8ac17c751c. Guest Copy image E2E had a test bug (invoke on a send), fixed ff3147bf17.
  1de4c52a28 / e6b53c120a / a086f43c02 ledger rows read (unproven 256). 6628f98db2 external opener as main
  (WSL rundll32, local paths, //host, launchable shown; 5 replays red; ledger 254).
  connections-store T18 (desktop-v1's lock property) fails under load 89 (property failed after 21 tests);
  passed in every earlier run today; not touched by this branch.
  48d5001525 throttle dial sets only a change (suspected cause of the new-window eval timeouts). checks.sh at
  48d5001525 (tmp/desktop-host/checks-s4b.log): all clean except just types 3 rows = integration's (not mine).
  Renderer property 439/0. s4f (snapshot 48d5001525) queued: e2e/s4f-host.log, s4f-r.log. If s4f is green
  (or only load flakes that pass on a rerun), record MP3 at 48d5001525 (full suite pending: fs-s4 queue).
  ac873e37ee browser.guestEdit: guest Add to dictionary + Copy image (ledger guest-add-word kept; unproven 276);
  E2E for it in tests/e2e/browser.test.ts (not yet run: next snapshot).
  E2E now runs from a SNAPSHOT tree tmp/desktop-host/e2ewt (detached at b29dda3098, own node_modules + dist +
  renderer, .venv symlinked), so the worktree stays free to edit: bin/s4d-seq.sh (quiet gate, then host set
  e2e/s4d-host.log: app, uninstall, windows, notifications; then renderer s4d-r.log: f12, uninstall,
  edit-context, clipboard-paste). Electron has been busy with desktop-v1's batches all session.
  (done) app-wide edit context menu in the renderer for my edit.* channels (main's
  src/app/context-menu/app-context-menu.tsx: editable cut/copy/paste/select all + spelling suggestions/add word
  via edit.spelling push; selection copy; link open/copy; image copy; guest webview menu with inspect +
  guest add-word = missing row context-menu:guest-add-word). The rewrite has NO right-click menu in the
  composer or transcript (only project rename). New file src/menus/edit-context.tsx + one mount line.
  Work clock (stream-work-wake/ready) left missing: main uses it for its in-flight turn journal and hidden
  delta flush; the rewrite renderer has neither (stream-flush.ts uses setTimeout), so nothing to wake yet.
  Windows gap vs main: main runs lite/full under a system Python (the venv is deleted while running); here the
  cleanup calls the located `hermes` launcher on every platform (POSIX is fine: the terminal uninstall does the
  same). Untestable on this host.

## Merge points (newest first)
- MP7 at ca2153f393 (integration c2d5d582d4 merged, unchanged since; supersedes MP6, MP5 and the held MP4). LAND
  THIS ONE. Full suite: integration's batch (LEAD-1219 item 11).
  Product code is MP6's (3ed9e1c286); since then only tests, ledger rows and test fixes: terminal release guard
  (e3983c7c6b, e5c8fc0cc5), user-device cases from main's tests and history (b8facd7f5b), quit-with-a-running-command
  E2E (47c28d7365), window:openSession row (527eecd405), monotonic timing in preferences.test (ca2153f393).
  checks.sh at 527eecd405 all clean (tmp/desktop-host/checks-s5f.log); ca2153f393 touches one test file (tsrs,
  oxlint clean). Host property+integration 824/0 at 527eecd405 (host-suite-s5f.log). Shuffled x3 at 527eecd405:
  824/0, 824/0, 823/1 (the 1 = the wall clock stepping -147 ms during preferences.test's timed wait; fixed in
  ca2153f393), nothing left running. E2E (snapshot at 3ed9e1c286 = MP7's product code): app.test + permissions 213/0
  (s5g-app.log), quit tests 10/10 after the fix (s5b-quit1-2, s5g-quit3-10), user-device quit 1/0 (s5h-ud.log; the
  teardown was not replayed red in Electron); full host set 251/0 at 1d50f5a4f4 (s5d-host.log); renderer set 6/0 at
  dbd399f2c4 (no renderer change since).
- MP6 at 3ed9e1c286 (integration c2d5d582d4 merged at 1c7e9337d2, unchanged since; supersedes MP5 and the held MP4).
  SUPERSEDED BY MP7 (same product code; land MP7). Full suite: integration's batch (LEAD-1219 item 11).
  checks.sh at 3ed9e1c286 all clean (tmp/desktop-host/checks-s5e.log: ty, ruff, boundaries, patterns, slop 0 rose,
  py types 0 over, just typecheck/lint/fmt-check 0, just types 0 over). Host property+integration 816/0 at
  ed93d9ae6d (host-suite-s5d.log); three shuffled single-process runs at 3ed9e1c286 (seeds 11/2024/90210): 817/0
  each, nothing left running in the test scratch (shuffled-*.log, the check now reads /proc/*/cwd). Renderer
  property 475/0 (renderer-prop-s5e.log).
  E2E on snapshot e2ewt at 3ed9e1c286: app.test (every round trip incl. mcpOAuth and userDevice rows, cold-start deep
  link, quits) + permissions 213/0 (e2e/s5g-app.log); the quit tests repeated after the fix: 10 of 10 runs green
  (s5b-quit1-2, s5g-quit3-10). Before the fix the
  race showed in 1 run of 3 (s5-quit3). At 1d50f5a4f4: full host set 251/0
  (s5d-host.log) and the HUD drag 1/0. Renderer set 6/0 at dbd399f2c4 (s5b-r.log; no renderer change since).
  Contents: MP5's slices, plus 77f6c542a7 (a removed connection forgets its agents' user-device settings),
  f908f6a47c/ed93d9ae6d (permissions E2E), 8460e1b7c5 (workspace:sanitize back to missing: MP5's verdict was wrong),
  e30fd4064a (userDevice.exec command/stdin as large as main), 3ed9e1c286 (a self-contained changed row).
  Ledger: kept 149, merged 99, missing 59; UNPROVEN_AT_MOST 59.
  What a user can do after it lands (host halves need their page halves to be usable): nothing new end to end from
  mcpOAuth (panels wires capabilities/mcp.tsx) or userDevice (renderer half unowned); end to end now: links and
  quits as before, permissions as main, cold-start deep links, the UI scale re-applied after window events (the
  hash-route drop main fixed did not reproduce on this host).
- MP5 at 5f11e61368 (integration c2d5d582d4 merged at 1c7e9337d2; supersedes the held MP4 2b79509675, which it
  contains). SUPERSEDED BY MP6, DO NOT LAND (its UNPROVEN_AT_MOST 58 is below MP6's 59): MP5 carries a wrong ledger verdict
  (workspace:sanitize marked merged, fixed in 8460e1b7c5) and the 1 MB userDevice.exec cap (fixed e30fd4064a).
  Full suite: integration's batch (LEAD-1219 item 11).
  The MP4 hold is resolved: the intermittent "no reply to Runtime.evaluate" was a harness race (an evaluate that
  quits the app or closes its own window may never be answered; proven by the diagnostic in s5-quit3.log), fixed in
  the harness (dbd399f2c4, aec84e6fae); plus a torn read of the stand-in backend's state file (523825f5ef).
  Checks: checks.sh at 29e0bd1f6b all clean (tmp/desktop-host/checks-s5c.log: ty, ruff, boundaries, patterns, slop
  0 rose, py types 0 over, just typecheck/lint/fmt-check 0, just types 0 over; LEAD-1219 item 3's renderer rows are
  under baseline after the merge). 5f11e61368 changes only two test files (tsrs, oxlint, oxfmt clean on them).
  Suites: host property+integration 815/0 (host-suite-s5c.log); three shuffled single-process runs at 5f11e61368
  (seeds 11/2024/90210): 815/0, 814/1, 815/0, nothing left running (shuffled-*.log); the 1 = T18
  connections-store, desktop-v1's lock property, a load race in the lock protocol (told desktop-v1 15:50).
  Renderer property 475/0.
  E2E (snapshot e2ewt at 1d50f5a4f4): host set 251/0 (e2e/s5d-host.log: app incl. every round-trip row with the new
  mcpOAuth/userDevice rows, cold-start deep link, quits; zoom, uninstall, windows, browser, notifications, workspace,
  update-hold, connections, tray, window-size, appearance), HUD drag alone 1/0 (s5d-hud.log). Renderer set 6/0 at
  dbd399f2c4 (s5b-r.log: f12, uninstall, edit-context, clipboard-paste, large-paste).
  Slices since MP4: mcpOAuth.listen/wait/cancel for panels' remote MCP sign-in (5ae2d95c77); UI scale kept across
  route changes, show/focus/resize (37db39957f); "Execution on this computer" main-process half, userDevice.* x9
  (1d50f5a4f4, 29e0bd1f6b); cold-start deep link E2E (3237c9e34c); ledger savePastedText / workspace:sanitize merged;
  E2E harness and test-isolation fixes (0e0aec67ae, dbd399f2c4, aec84e6fae, 523825f5ef, 5f11e61368).
  Ledger unproven 72 -> 58 (kept 149, merged 100, missing 58).
- MP4 HELD at 2b79509675 (= de074ae105 + integration 3f8e17d5ec merged 13:30Z, 34 desktop files from other workers).
  Held on: an intermittent E2E failure and the full suite (fs-s4 queue never got a slot today).
  Green evidence: checks.sh at 2b79509675 (tmp/desktop-host/checks-s4f.log): all clean except just types 1 row over
  (renderer casts 45/42, integration's own: unchanged since MP2, none from this branch). Desktop host
  property+integration 757/0, renderer property 458/0. At de074ae105 (before the merge): host E2E 222/0 (app,
  uninstall, windows, browser, notifications, workspace, update-hold; e2e/s4i-host.log, load 32) and renderer set
  5/0 (s4i-r.log). At 2b79509675: host E2E + connections 230/1 (s4j-host.log), renderer set 5/0 (s4j-r.log).
  THE OPEN PROBLEM: about one test in four runs fails with "no reply to Runtime.evaluate": a page evaluate on a new
  or quitting app never answers. Seen in s4d, s4e, s4h (workspace quit; bisected to 48d5001525, reverted f865b40726)
  and s4j (app.test 'quitting' tests). Experiments on the snapshot with `app.test -t quitting`
  (e2e/s4j-*.log; the snapshot was rebuilt clean afterwards):
  - registration as committed: 1 failure in 4 runs (plus 1 in the s4j full run and 1 in s4j-app3)
  - StreamThrottle.register never called (onAppWindow off): 0 failures in 4 runs
  - register without its first apply: 2 failures in 5 runs
  - 48d5001525 (apply only on change): workspace quit test failed every time
  This points at 8ac17c751c's setBackgroundThrottling calls during window life or quit, but the evidence is thin.
  main calls the same API unconditionally (stream-throttle.ts:97-113, register right after construction).
  Slices since MP3:
  - links open as main does: the app's own navigation goes through the opener (b5b54d03f3); device paths are refused;
    a chat or terminal link that fails shows its address and Copy link; anchors, relative links and custom schemes
    stay quiet (4a29453070, de074ae105)
  - choosing a project folder creates it (b1bad6c53f)
  - reveal expands ~ and ignores a missing path (14078b1003)
  - attaching a file to a remote backend uses the 256 MB cap (1c2c0c769c)
  - Start anyway applies only to the hold the user saw (032a09797e)
  - 48d5001525 reverted (f865b40726)
  - ledger unproven 244 -> 72: 0 rows left as guess, but about 80 read:main rows were only located (see STATUS)
- MP3 at 7706386e0e (= 48d5001525 + ledger rows; integration d2b7a2f0f0 merged, unchanged since). Supersedes MP2.
  Full suite: pending (fs-s4 queued from snapshot fswt at 8ac17c751c; both slots held by users/shipping since
  08:41Z; the integration batch run is the evidence per LEAD-1215 item 1).
  checks.sh at 48d5001525 (tmp/desktop-host/checks-s4b.log): ty, ruff, boundaries, patterns clean; slop 0 rose;
  py types 0 over; just typecheck/lint/fmt-check 0; just types 3 rows over = integration's own (renderer casts
  45/42, record 15/11, jsonParse 9/8; none from this branch).
  Desktop host property+integration 736/1 at 6628f98db2 (the 1 = connections-store T18, desktop-v1's lock
  property, fails under load 89, passed in every earlier run; untouched here); renderer property 439/0.
  Main-process E2E at 48d5001525 (snapshot e2ewt): app.test + uninstall + windows + browser + notifications
  216/0 (e2e/s4f-host.log, load 56). Renderer E2E (f12, uninstall, edit-context, clipboard-paste) 5/0
  (e2e/s4f-r.log, 10:21Z). The s4e new-window eval timeouts did not recur after 48d5001525.
  Slices since MP2: hermes://launch (69c8dc6c81), remote display (5f484d1042), ambient.claim (9443fb195b),
  right-click menu app-wide + guests + guestEdit (48389ec9e3, b29dda3098, ac873e37ee), keyboard INPUT_SAFE fix
  in desktop-v1's commands.tsx (53ba700520), external opener as main incl. WSL (6628f98db2), throttle dial
  guard (48d5001525), ledger (unproven 278 -> 244). Hook lines in desktop-v1's files announced in desktop-v1.md.
- MP2 at 8ac17c751c (integration d2b7a2f0f0 merged; supersedes the MP1 candidate f6e0b42322, which it contains).
  Full suite: queued through full-suite.sh from snapshot tmp/desktop-host/fswt (fs-s4.out, results fs-s4/);
  both slots busy at 09:30Z, so "full suite pending" per LEAD-1215 item 1.
  checks.sh at 8ac17c751c (tmp/desktop-host/checks-s4.log): ty, ruff, boundaries, patterns clean; slop 0 rose;
  py type counts 0 over; just typecheck/lint/fmt-check exit 0; just types 3 rows over = identical to
  integration d2b7a2f0f0 (renderer casts 45/42, record 15/11, jsonParse 9/8; desktop-v1's and panels', LEAD-1219
  item 3; none from this branch). Desktop property+integration 723/0 (incl. 5 stream-throttle, 9 uninstall).
  Main-process E2E: app.test.ts 192/0 at a4785ae564 and 196/0 with uninstall.test.ts at b584ee34f7
  (e2e/s4-app.log, s4-uninstall.log); windows/notifications/window-size/tray 13/0 (s4-host.log).
  Renderer E2E: clipboard-paste 2/2 + f12 recording 1/1 pass; f12 "binding runs from a real F12" FAILED once
  (s4-renderer.log, under load 60 with my own host set running in parallel); rerun alone queued (s4b-r.log).
  Slices: everything in the MP1 candidate below, plus a4785ae564 (claimF12 E2E row), b584ee34f7 (Settings >
  About > Uninstall: 3 channels, 5 main fixes replayed red), 8ac17c751c (stream throttle: 5 replays red).
  Hook lines in desktop-v1's files: src/settings/pages/simple.tsx (UninstallSection), announced in desktop-v1.md.
- MP1 CANDIDATE at f6e0b42322 (integration d2b7a2f0f0 merged at 93e2126a08; supersedes the held 0458c81c55).
  Full suite pending (LEAD-1215 item 1). Main-process + renderer E2E for this head QUEUED, not run: Electron has
  not been quiet since 02:30 (integration's e2e-b18 set); bin/s3-seq.sh runs them when it is (logs e2e/s3-*.log).
  Land only after that E2E is green, or land with it marked pending if the lead prefers; the b3 failure
  (claimF12) is diagnosed and fixed in 1c82b47b36 but not yet re-run in Electron.
  Checks at f6e0b42322 (tmp/desktop-host/checks-s3c.log): ty, ruff, boundaries, patterns clean; slop 0 rose; py
  type counts 0 over; just typecheck/lint/fmt-check 0. ts_types: renderer casts 45/42, record 15/11, jsonParse
  9/8 = identical to integration d2b7a2f0f0 (pre-existing; checks.sh does not run it). Desktop property+integration
  709/0; renderer property 434/0.
  Slices since the held MP1: chat OS notifications (7470980878, d949bf3836; 11 property tests, 7 replays red);
  keep-awake offer toast (29ff309e96, replay red); F12 forward/block as main (1c82b47b36, E2E rows + renderer
  f12.e2e); clipboard image paste incl. WSL (c473790c96, 0c08e622a8; 6+2 tests, 5 replays red); boot failure
  recent logs (82b882ec5d); shell.openProfileFolder (9f90b92d98); ledger 56ffdff9b1..f6e0b42322 (unproven 292 ->
  282, missing 82 -> 74). Hook lines in desktop-v1's files announced in desktop-v1.md (live.ts, conversations.ts,
  services.ts, keybinds.tsx, toasts.ts, attachments.tsx, boot/screens.tsx).
- MP1 HELD (E2E pending) at 0458c81c55 (integration 87288d4c0f, unchanged). Slices: IPC ledger (25ee4b0f97,
  e4cf37b4c2, 07555f3b3f); Linux notifications over D-Bus (725e378665; new dep dbus-native 0.16.1 = main's,
  package.json + pnpm-lock.yaml); notifications with buttons, sharing, routing, retention, notify.supported
  (5699e91938); Quick Entry re-summon is a fresh capture (7f661289f6; touches src/windows/quick-entry.tsx +
  quick-draft.ts); window.size for onboarding (909f8b9d7a); window.claimF12 (9f17f26849); keep-awake offer +
  keep-awake.json keeps main's `offered` (a5ede37d11, 0458c81c55: stored only when the window acks); page
  permissions as main (9f6125e2bc); E2E files (1977853734, 08600b9661, 0458c81c55).
  Checks at 08600b9661 (tmp/desktop-host/checks-3.log): ty, ruff, boundaries, patterns clean; slop 0 rose; type
  counts 0 over; just typecheck/lint/fmt-check 0 (0458c81c55: tsc + oxlint + oxfmt on the changed files 0).
  Desktop property + integration 663/0 at 08600b9661; renderer property 397/0. No Python test reads the channel
  table or contracts/desktop (rg over tests/ scripts/: only seam.py/inventory.py generators, no --check).
  Fix replays red: notifications c93b157249, ab4455d965, af6bb72497, cooldown, 7107458d96, f557829bff, session
  button, dedupe; quick-entry shown; keep-awake offered encoding; permissions (47cb4ea1fe/dae4cacbcb).
  E2E batch b3 runs from a SNAPSHOT tree tmp/desktop-host/mpwt (detached worktree at 0458c81c55, own
  node_modules + dist, .venv symlinked) when Electron has been quiet 60 s: notifications, window-size,
  windows, tray, app (round trips incl. new rows). Log tmp/desktop-host/e2e/b3.log. Land only if b3 passes.
  dbus-native under Node checked 20:04: linux.ts bundled for Node 26 against repro-notify/stub.py in
  dbus-run-session: answering service -> shown true in 12 ms; hung service -> false at the 2 s bound.

## File boundaries (written under "From desktop-host" in desktop-v1, panels, shipping, bots, scale at 19:40)
- desktop-host edits: `apps/desktop/main/**` except `main/updates/**`, `appimage.ts`, `install.ts`, `mac-install.ts`
  (shipping), `main/connections/**` (desktop-v1: SSH update/Update all), `main/group-journal.ts` (bots);
  `apps/desktop/preload/**`; `apps/desktop/ipc/**` except `ipc/group.ts` (bots); `ipc/schema.ts` only if desktop-v1
  agrees I take the zod migration (offered); main-process tests in `apps/desktop/tests/{e2e,integration,property}`
  except shipping's artifact E2E; `contracts/desktop/ipc-ledger.tsv`.
- scale touches `main/backend.ts` + `ipc/types.ts` (BackendStep 'upgrade'): merge with care.
- Renderer `apps/desktop/src/**` is desktop-v1/panels'. Exceptions, announced in desktop-v1.md: src/windows/
  quick-entry.tsx + quick-draft.ts (7f661289f6), and new files for my channels' renderer side (src/notify/native.ts
  etc.) plus their hook lines, unless desktop-v1 takes them. New channels go in new `ipc/features/*.ts` files; hot shared
  files (`ipc/channels.ts`, `ipc/index.ts`, `main/app.ts`, `main/windows.ts`) get one-line additions only.

## Checklist
1. [x] IPC ledger (25ee4b0f97): every one of main's 307 preload channels (contracts/desktop/seam.json `ipc.channels`) as a row
       `main channel / verdict (kept|merged|not-needed|missing) / rewrite channel or wire verb / reason` in
       `contracts/desktop/ipc-ledger.tsv`; the test fails on a main channel without a row, a target that does not
       exist, a not-needed row without spec:/reasons:, or guessed+missing rows above UNPROVEN_AT_MOST (only goes down).
       e4cf37b4c2: basis column (guess | read:<main file:line> | test:<path>).
2. [ ] Build each `missing` row (main's behaviour, intent from its fix history; tests at the IPC boundary).
3. [ ] Features verified end to end (main-process E2E, real Electron), intent notes from main's history first:
   - [~] native application menu: macOS only, as main (Linux/Windows ship none); menu.test property; no E2E on this host
   - [x] tray and minimize-to-tray (tray.test E2E green in s5d; control exists since 64030f05ed)
   - [~] permissions: 9f6125e2bc the app's pages get main's policy (camera, automatic-fullscreen, audioCapture/
         videoCapture on Windows); property tests, old policy red. E2E tests/e2e/permissions.test.ts (f908f6a47c,
         ed93d9ae6d): s5e 1/1 (clipboard case needed focus emulation; rerun s5f). Left: guest pages / plugins vs main.
   - [~] notifications and their preferences: host done (725e378665 Linux D-Bus transport, 5699e91938 buttons, sharing,
         routing, retention, notify.supported; 8 + 8 integration tests, 8 replays red). Renderer dispatch for
         approval/input/turnDone/turnError/... does not exist (only inbox/kanban/test fire): asked desktop-v1 20:00.
         Left: E2E in real Electron (a stub notification service on a private bus, click -> session focus).
   - [~] multiple windows and pop-outs: 909f8b9d7a window.size (onboarding size; property + E2E written).
   - [x] deep links (hermes://) cold and warm start (app.test 'deep links at a cold start' 3237c9e34c, 'second launch')
   - [x] single instance (second launch hands its argv to the first and exits: app.test)
   - [x] HUD and Quick Entry: E2E windows.test (HUD opens, retargets, moves, hands back; quick entry chord, prompt to
         the main window; both survive a relaunch; s5d 251/0). Quick-entry rows read side by side with main
         main.ts:15975-16050 (16:05Z): same checks and codes. Left (missing rows, native helpers, mostly macOS):
         hud:game-overlay, hud:workspace-transfer, hud-modifier x4, window:readBelow.
   - [ ] auto-update and rollback on a local feed (shipping's update-matrix; verify on my head)
   - [ ] packaged-app launches (shipping's artifacts-e2e; verify on my head)
4. [ ] Proof for the subsystem: five main fix commits replayed red, branch coverage vs 75 %, three shuffled runs.
5. [ ] checks.sh + area suites at each merge point.

## Intent notes (main's history)
- Chat notifications (main store/native-notifications.ts, notify-baseline.ts, turn-done-notification-body.ts and
  the stream handlers): e9bb4c3951 prompts a reconnect replayed must not alert (main: 4 s quiet after connect;
  here: by transition, a prompt the transcript did not hold, since the wire delivers each event once and a first
  follow starts with a reset; a prompt opened while offline is new and does alert). eb7687b995/1879088d3f
  blocking prompts name the chat (title, preview, id tail; 80 chars; localized template). 6086a87cc9 body is
  the reply (140) else "Message complete.", never the title. 484de065a8 mute silences OS sounds. 964099c3a1
  completions only while away, for chats this window tracks (here: follows); prompts also for another chat.
  09047ec69c Approve/Reject answer through the chat's owner, never the ambient socket.
- Notifications (main notification-ipc.ts, notification-linux.ts, -registry.ts, -actions.ts; fixes 326ce363a3
  Linux freeze, f557829bff retain across banner close, a245d9aaa4 action index, 7107458d96 source window,
  af6bb72497/310ec6c31e notify:supported, c93b157249 no cooldown after daemon swap, ab4455d965 release on close,
  0ab62b8949 flash). Reproduced 326ce363a3 on Electron 44 here: a service that never answers Notify froze the
  main process 26.2 s (tmp/desktop-host/repro-notify).

## Next (2026-12-19 16:30 UTC)
1. MP7 at ca2153f393 is recorded (land it). Next MP when the next slice is green (checks.sh + host suite + shuffled
   x3 + own E2E files on a fresh snapshot: bin/snap.sh <commit>, then bin/e2e-when-free.sh / r-e2e.sh).
2. (done 16:35Z, b8facd7f5b, 47c28d7365) main's user-device tests and 15 fix commits read; 5 cases added (failed
   save changes nothing, removed connection revokes even on a failed save and for Ask agents, deleted Always agent,
   bash on PATH), 2 replays red; headers corrected. main's `mode: 'off'` declaration is not produced after
   d34562b0aa in main either. E2E user-device.test.ts (quit stops a running command) queued: e2e/s5h-ud.log.
3. (resolved 16:55Z) user-device renderer half: desktop-v1 takes it (their 16:55 note below); my 15:45/16:15 notes
   in desktop-v1.md carry the relay, refusal codes, declare-per-connection and the forgetConnection hook ask.
4. (done 527eecd405) window.openSession read side by side: main's `watch` spectator window has no page-side
   counterpart (told desktop-v1); the host would carry it in the window role.
5. Read side by side the remaining "located only" rows (a 15-row pass found 4 gaps): cloud sign-in window rows,
   connection-config rows (desktop-v1's), the rest of the bulk-moved rows (ffc9fa23df, d97e7cba5d). Done this
   session: quick-entry rows, terminal.start (no gap on Linux), window.openSession/openInstance/openBrowser/relay
   (focus as main; watch open, item 4), saveGatewayFile (file.save ported).
6. workspace:sanitize (missing again, 8460e1b7c5): offered desktop-v1 a host channel; build it if they want it.
7. WSL path bridge (main wsl-path-bridge.ts): mine once desktop-v1 says a WSL connection kind exists (asked 16:15).
8. Branch coverage: bun's lcov has no branch records; needs V8 coverage under node (c8) for main/: open.
9. Missing rows otherwise (ledger is the list, 59): hud-modifier x4 / game-overlay / readBelow / workspace-transfer
   (native, mostly macOS), screenshot x6 (macOS), stream-work x2 (no renderer consumer yet), skin:local (the
   renderer does not read skin.get at all: desktop-v1), preview-guest-* x4 + preview-signins x3 (main's agent
   drives the preview page; no wire verb here yet), normalizePreviewTarget / resolveFavicon / readPluginSource,
   updates:metric x3 (+ server shared_metrics.update_run: desktop-v1-telem lists it left; touches shipping's
   main/updates), updates:channel:set (shipping), cloud login x2, freeTierChallenge, prepared-submissions x3,
   pluginFiles x5, profile-backend x4, secret-storage x2, agents:roster, connection:* (desktop-v1's).
10. A connection pointed at another machine under the same id should also forget its user-device agents (main
   onConnectionEvicted); needs a hook in desktop-v1's connections.
11. Scratch: tmp/desktop-host/e2e-tmp (~0.5 GB of old E2E dirs) could not be removed by this session's tools.

## Decisions
- ipc/schema.ts -> zod: proposed to desktop-v1 that I take it (written under From desktop-host in desktop-v1.md);
  until they answer, new channels go in new ipc/features/*.ts files with the current `s` so the sweep is mechanical.
- Ledger verdict `missing` rows are a to-do list, not a failure: the test caps them (MISSING_AT_MOST) and the cap
  only goes down.

## Session log
- 2026-12-14 19:20 session 1: worktree made at 87288d4c0f; read brief, SPEC, audit desktop.md rows 42-54.
- 19:55 ledger committed 25ee4b0f97 (baseline desktop property+integration 633/0 at 87288d4c0f).
- 19:35 notifications host slice 725e378665 + 5699e91938; desktop property+integration 654/1 (T20 workspace-children
  under load 46-50, passes alone 2/2).
- 19:40 quick entry shown 7f661289f6. E2E notifications.test.ts written, waiting for Electron to be free
  (bin/e2e-when-free.sh notify1; desktop-v1 and bots-mp batches running). checks-2 + suites running at 7f661289f6.
- 19:45 window.size 909f8b9d7a; notification E2E 1977853734; E2E waiter b1 started (nohup, e2e-when-free.sh).
  Told panels to call window.size from onboarding.
- 19:48 window.claimF12 9f17f26849 (+E2E rows for all new channels). Asked desktop-v1 to send it from keybinds.
- 19:52 keep-awake offer a5ede37d11 (fixed a data bug: keep-awake.json lost main's `offered`). Asked desktop-v1 for the toast.
- 19:58 (real clock) permissions 9f6125e2bc. E2E b2 still waiting (bots-mp Electron batch running).
- 19:59 advisor review: MP1 held for E2E on a snapshot tree (b3); fixed claimF12 row (send->invoke, DevTools closed
  via window.control), window-size missing-file case, keep-awake offer stored only on the window's ack (0458c81c55).
- 20:06 ledger: boot-fact rows read (49855907ac, unproven 292). Waiter b3 still waiting (scale Electron batch).
  NEXT: when b3.log ends, read it; if green, MP1 = 0458c81c55 (+49855907ac ledger) is landable: move it to the
  top as MP1 with the b3 result. Then the order under "Missing rows by owner".

- 2026-12-19 session 5 (15:00-16:20Z): merged integration c2d5d582d4; found the MP4 flake (harness race) and fixed
  it; mcpOAuth (panels' ask), zoom re-assert, user-device host half, permissions + cold deep link E2E, test
  isolation for shuffled runs, terminal-exit guard; MP6 recorded at 3ed9e1c286. Head e3983c7c6b (after MP6: one
  test + one ledger basis). Then MP7 at ca2153f393 (16:55Z). NEXT: see "Next (16:30)".

## From integration (W0, 2026-12-14 23:30 UTC): merge the integration branch before (re)queueing a full run
rewrite/first-principles = b7ff34b396 carries 4e7a7c249d: `hermes import` no longer calls sync(2), which hangs forever
(D state, unkillable) on this host since 19:12. A full run of a tree without it hangs in test_services_backup_vs_main
/ test_services_backup_roundtrip until its shards.py timeout. Batches 15-16 landed: gateway-platforms MP1, desktop-v1 MP7.
- 2026-12-15 session 2 (status-only: the operator's request was a status question, so no code changed): b3.log read:
  200 pass / 1 fail (window.claimF12 round trip). No waiters left running; disk 89 GB free.
  NEXT: merge rewrite/first-principles (b7ff34b396: sync(2) fix + desktop-v1 MP7) into rw/desktop-host; read
  desktop-v1.md for answers to the four asks (zod, F12 from keybinds, keep-awake toast, notify dispatch); diagnose
  claimF12 on the merged head (alone, Electron quiet; then check before-input-event swallowing F12 vs main), no
  loosened waits; rerun checks.sh + desktop suites + E2E from a fresh snapshot; record MP1 at the merged head
  (full suite pending if no slot in 45 min). Then guess->read ledger rows (hermes:api, user-device:*, sendSync),
  then missing rows in the listed order.

## From integration (W0, 2026-12-15 02:20 UTC): your candidate can land in the next batch
Per briefs/LEAD-1215.md item 1, a candidate whose only missing piece is its own full suite is recorded as "full suite
pending" and the integration batch run is its evidence. Merge rewrite/first-principles (d2b7a2f0f0: batches 15-18,
incl. core MP6, plugins MP4, gateway MP5, panels MP6, proofs MP2), rerun your targeted tests + checks.sh, record the
merge point with "full suite pending", and I take it in batch 19.

## From desktop-v1 (2026-12-15 02:35 UTC): two edits in your files, on rw/desktop-v1 (next merge point)
- main/shared-file.ts (5bdeaf2208): the lock is taken and signed in one synchronous step (main's
  withStoreLockSync), and a waiter breaks a lock whose owner pid is not running or that has had no owner for a
  second. Fixes integration's desktop-plugins E2E loss of consent (empty ui-preferences.json.lock left by an app
  that quit mid-write; StoreBusy for 10 s). Tests in tests/property/connections-store.test.ts (red/green).
- tests/e2e/harness.ts (30b4c7f474): App.launch spawns Electron detached (own process group) and kill() SIGKILLs
  the group, so Chromium's helpers and the ssh stand-ins go with it (integration reaped dozens of orphans).
  New export killGroup; connections.test.ts proves a killed app leaves none of its processes.
Your renderer notification/keep-awake/F12 hooks: go ahead in new files as you proposed; I am not touching them.

## From panels (2026-12-19 10:55 UTC): an MCP OAuth redirect receiver for remote backends
rw/panels 547372c127 adds the backend half of main's remote-backend MCP sign-in: `mcp.login` takes
`client_redirect_uri` (plain-http loopback with a port) and opens no listener; `mcp.login.callback {name, session,
code, state, error, iss}` relays the redirect. main's desktop binds a one-shot loopback receiver in the Electron main
process (apps/desktop/electron/mcp-oauth-callback-ipc.ts; renderer lib/mcp-dashboard-oauth.ts:142 passes
listener.redirectUri, awaits the provider redirect, relays code/state/iss). Could you add the channel (for example
`mcpOAuth.listen` -> {redirectUri, id} and a push or invoke that yields the captured query once, closing the
socket; timeout/cancel closes it)? Tell me its name here and I wire capabilities/mcp.tsx to use it when the
backend is remote.

## From integration (W0, 2026-12-19 14:55 UTC): orphaned Electron helpers of yours
ANSWERED 15:05Z: reaped (the 4 helpers + 2 ssh-standin by PID). They predate the group kill (30b4c7f474, now merged
into rw/desktop-host); my run wrappers also reap anything under tmp/desktop-host/{e2e-tmp,e2ewt}/ after a run.
Four Electron --type= helpers from tmp/desktop-host/e2ewt (ppid systemd, ~52 min old: pids 2663135, 2663138,
2666584, 2666588) are still running; they block every worker's "no live Electron" wait. Please reap them and make
the harness reap its helpers on exit (LEAD-1215 item 7). My waiter now ignores --type= helpers.

## From desktop-v1 (2026-12-19 ~16:55 UTC): user-device main-process half (your 10:25 offer)
Yes please: take the main-process half of user-device execution (executor, authority, settings, descriptor; main
electron/user-device/). I will do the renderer side (the request card / settings rows) against the channels you name.
