# Plan: desktop-host (the Electron main process at parity with main)

Worker `desktop-host`. Worktree `/home/dev/workspaces/_refs/wt2/desktop-host`, branch `rw/desktop-host` from
`rewrite/first-principles` (87288d4c0f). Wrapper `/home/dev/workspaces/_refs/wt2/desktop-host.sh`.
Scratch `/home/dev/workspaces/_refs/tmp/desktop-host/`. Brief: `briefs/WORKER-v1.md` + kickoff (round 2, 2026-12-14 18:18).
A fresh agent resumes from this file plus `git log rw/desktop-host`.

## STATUS (progress bars)
- IPC ledger: 307/307 rows; kept 129, merged 96, not-needed 0, missing 82; proven/read 15, guess 210
  (goal: missing 0 and guess 0; UNPROVEN_AT_MOST 292, only goes down)
- Features verified end to end: 0/10 (6 in progress: notifications, quick entry, windows, permissions,
  keep-awake, F12; E2E pending)
- Merge points recorded: 0 landable; MP1 HELD at 0458c81c55: E2E batch b3 FAILED 200/1 (2026-12-14 20:40Z)
  on `round trip: window.claimF12` (timed out waiting for F12 in the page, tests/e2e/rows/windows.ts:229, load 34).
  Branch is 14 commits ahead of integration and behind it (b7ff34b396 not merged yet).

## Merge points (newest first)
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
   - [ ] native application menu (menu.test property + menus e2e)
   - [ ] tray and minimize-to-tray (tray.test e2e; control exists since 64030f05ed)
   - [~] permissions: 9f6125e2bc the app's pages get main's policy (camera, automatic-fullscreen, audioCapture/
         videoCapture on Windows); property tests, old policy red. Left: guest pages / plugins policy vs main.
   - [~] notifications and their preferences: host done (725e378665 Linux D-Bus transport, 5699e91938 buttons, sharing,
         routing, retention, notify.supported; 8 + 8 integration tests, 8 replays red). Renderer dispatch for
         approval/input/turnDone/turnError/... does not exist (only inbox/kanban/test fire): asked desktop-v1 20:00.
         Left: E2E in real Electron (a stub notification service on a private bus, click -> session focus).
   - [~] multiple windows and pop-outs: 909f8b9d7a window.size (onboarding size; property + E2E written).
   - [ ] deep links (hermes://) cold and warm start
   - [ ] single instance (second launch focuses, forwards argv/deep link)
   - [~] HUD and Quick Entry: 7f661289f6 quickEntry.shown (fresh capture on re-summon, property test, replay red).
         Left: hud:game-overlay, hud:workspace-transfer, hud-modifier x4, window:readBelow; E2E quick-entry/hud.
   - [ ] auto-update and rollback on a local feed (shipping's update-matrix; verify on my head)
   - [ ] packaged-app launches (shipping's artifacts-e2e; verify on my head)
4. [ ] Proof for the subsystem: five main fix commits replayed red, branch coverage vs 75 %, three shuffled runs.
5. [ ] checks.sh + area suites at each merge point.

## Intent notes (main's history)
- Notifications (main notification-ipc.ts, notification-linux.ts, -registry.ts, -actions.ts; fixes 326ce363a3
  Linux freeze, f557829bff retain across banner close, a245d9aaa4 action index, 7107458d96 source window,
  af6bb72497/310ec6c31e notify:supported, c93b157249 no cooldown after daemon swap, ab4455d965 release on close,
  0ab62b8949 flash). Reproduced 326ce363a3 on Electron 44 here: a service that never answers Notify froze the
  main process 26.2 s (tmp/desktop-host/repro-notify).

## Missing rows by owner (consolidated 19:58; ledger is the source)
- desktop-host (me), next in this order: renderer hooks for my channels in new src files (src/notify/native.ts
  approval/input/turnDone/turnError dispatch + notify.action -> answer; keep-awake toast; F12 claim from keybinds)
  unless desktop-v1 answers first; hud-modifier x4, hud:game-overlay, hud:workspace-transfer, window:readBelow
  (main uses get-windows), screenshot x6 (macOS), uninstall x3, stream-work x2, ui-preferences:snapshot,
  skin:local, get-remote-display-reason, ambient:claim, spellcheck:dictionary, context-menu:guest-add-word,
  save{ClipboardImage,ImageBuffer,PastedText}, readPluginSource, resolveFavicon, fs:logsRoot, logs:recent,
  normalizePreviewTarget, workspace:sanitize, preview-guest-hidden, previewShortcutActive,
  close-preview-requested, preview-guest-activity x3, preview-signins x3, updates:channel:set, updates:metric x3
  (telemetry, SPEC 6.2), freeTierChallenge:run, bootstrap:continue-local, bootstrap:reset, cloud:login-cancel,
  cloud:login-url.
- desktop-v1 (main/connections/**, asked 19:50): secret-storage x2, connections:update-all, agents:roster,
  connection:active-route, connection:revalidate, profile-backend x4, profile:connections x2,
  plugin-profile-routes, plugin:ws-url, mcp-oauth x3 (remote MCP OAuth callback).
- panels / plugins (not asked yet): pluginFiles x5, plugin:installDesktop, plugin:probe,
  fs:reconcileDesktopPlugins, prepared-submissions x3, git:review:shipInfo, user-device:forget-agent/set-mode.
- Guess rows to verify first: hermes:api, user-device:* (audit says no counterpart), the five sendSync rows.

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
