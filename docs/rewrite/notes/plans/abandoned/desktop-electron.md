# Plan: desktop-electron (Electron main, preload, IPC, lifecycle, packaging)

Lead: `desktop-electron`. Worktree `/home/dev/workspaces/_refs/wt/desktop-electron`, branch
`rw/desktop-electron`. Scope: `apps/desktop/` outside `src/` (electron/, scripts/, e2e/, build and
packaging config). Survey: `notes/arch/desktop-electron.md`. Bug classes: T17-T20 in
`notes/bugclasses/desktop-tui-state.md`.

## For the desktop-renderer lead (read this first)

- **Committed** on `rw/desktop-electron`: 12dec93b4a (table, preload, `global.d.ts` swap) and
  a5bf39da62 (every main registration typed through `ipc/host.ts`). Files:
  `apps/desktop/electron/ipc/{contract,wire,schema,bridge,host,channels,preload-locals}.ts`.

- The IPC contract lives in `apps/desktop/electron/ipc/`. `contract.ts` is the one table; the
  preload, the main-side handler types and `window.hermesDesktop`'s type are derived from it.
- `src/global.d.ts` keeps its exported type names (`HermesConnection`, `DesktopBootProgress`, ...)
  but re-exports them from `electron/ipc/wire.ts`, and `Window['hermesDesktop']` is the derived
  `HermesDesktop` type. I make that one edit to `global.d.ts` (commit named `feat(desktop-ipc)`);
  do not hand-edit bridge member signatures there afterwards: add or change the channel in
  `electron/ipc/contract.ts` instead (ask in this file's "Requests" section, or edit it yourself
  and tell me in your plan).
- The bridge's observable shape (`window.hermesDesktop.*` names, argument lists, results, which
  members are optional) is unchanged. Wire channel names are unchanged except the terminal
  per-id channels, which become one keyed channel (preload filters by id).
- `fast-check@4.11.0` is a devDependency of `apps/desktop` (lockfile updated on my branch).

## Toolchain (chosen)

- Type check: `tsrs` (7.1.0-beta.tsrs2, already the repo's checker via `scripts/typecheck.mjs`):
  0.34 s for `tsconfig.electron.json` vs 6.4 s for `tsc`, same diagnostics on a planted error.
  New modules (`electron/ipc`, `electron/app`, `electron/store`) are checked under
  `tsconfig.electron.strict.json` (strict + noImplicitAny + noUncheckedIndexedAccess +
  exactOptionalPropertyTypes); legacy files stay on `tsconfig.electron.json` until rewritten.
- Lint/format: `oxlint`, `oxfmt` (repo configs).
- Tests: `bun test` for `apps/desktop/tests/property/*.prop.test.ts` (fast-check);
  Playwright `_electron` under `xvfb-run` for `apps/desktop/tests/e2e/*.e2e.ts`.
- Electron starts on this host under `xvfb-run -a` (Ubuntu/WSL2, Electron 44.10.2 from the pnpm
  install); verified 2026-12-10: reaches `bootstrap.choice`, writes userData and desktop.log.

## Core types (data first)

```ts
// ipc/schema.ts: runtime validator with an inferred static type
interface Schema<T> { parse(v: unknown, at: string): T }          // throws IpcInputError
// ipc/contract.ts: one entry per bridge member
type Entry =
  | Invoke<Params, Result>  // renderer -> main, reply           ipcRenderer.invoke / ipcMain.handle
  | Send<Params>            // renderer -> main, no reply        ipcRenderer.send / ipcMain.on
  | Push<Args>              // main -> renderer                  webContents.send / ipcRenderer.on
  | KeyedPush<Key, Args>    // main -> renderer, filtered by key in preload (terminal data/exit)
  | Local<T>                // preload-local member (webFrame, webUtils, platform facts)
type Fact = Sync<Result>    // renderer -> main, sendSync, read once before first paint
type HermesDesktop = BridgeOf<typeof bridge> & LocalMembers        // the renderer's type
type Handlers = HandlersOf<typeof bridge>                           // what main must register
// app/lifecycle.ts: one machine for the whole app
type Phase = 'starting' | 'secondary' | 'booting' | 'running' | 'quit-held' | 'tearing-down'
           | 'handoff' | 'exited'
type Event = LockResult | Ready | BackendEnsured | BackendFailed | WindowOpened | WindowClosed
           | QuitRequested | PromptAnswered | UpdateRequested | UpdateWaitDone | TeardownDone ...
// store/json-file.ts: the one read-modify-write
update<T>(file, parse, change: (current: T) => T): Promise<T>     // under the file's lock
```

## Modules (job, line budget)

| Module | Job | Budget |
|---|---|---|
| `ipc/schema.ts` | validator combinators with type inference, `IpcInputError` | 250 |
| `ipc/wire.ts` | wire types shared with the renderer (moved out of `global.d.ts`) | 1,100 |
| `ipc/contract.ts` | the channel table: bridge path, channel, kind, params schema, result type | 1,200 |
| `ipc/bridge.ts` | `BridgeOf`, `HandlersOf`, preload builder walking the table | 200 |
| `ipc/host.ts` | typed `handle`/`on`/`sync`/`push`/`broadcast`; sender trust; validation; completeness | 250 |
| `preload.ts` | facts, locals, `exposeInMainWorld(buildBridge(...))` | 100 |
| `app/lifecycle.ts` | one-way `Phase` (running/asking/quitting/quit), hand-off, update gate; pure `step` + driver | 300 |
| `app/children.ts` | `ChildRegistry`: spawn/adopt refused once quit began, drain SIGTERM->SIGKILL | 130 |
| `app/instance.ts` | Linux abstract-socket instance lock, stale `SingletonLock` break under it, argv hand-over | 260 |
| `app/deep-links.ts` | parse, queue-until-ready, deliver | 200 |
| `app/active-work.ts` | per-window active work (no global fallback) | 120 |
| `store/json-file.ts` | atomic write, locked read-modify-write, corrupt-copy | 200 |
| `windows/*`, `native/*`, `backend/*`, `connections/*`, `updater/*`, `features/*` | survey section 9 shape | see survey |

## Units of work (ordered; tick as they land)

- [x] U0 plan, toolchain check, Electron-starts check, fast-check dependency
- [x] U1 (12dec93b4a) IPC contract: `ipc/schema.ts`, `ipc/bridge.ts`, `ipc/host.ts`, `ipc/wire.ts`, `ipc/contract.ts`;
      preload derived from the table; `global.d.ts` swapped to the derived type. Replaces
      `preload.ts` (848) and the bridge half of `global.d.ts`. Check: renderer, electron and e2e
      typecheck clean; app boots under xvfb.
- [x] U2 (a5bf39da62) Main-side registration through `ipc/host.ts` for every channel (about 265 sites in 37
      files), params validated at the boundary, central sender-frame check, completeness asserted
      at ready. Deletes the dead `hermes:sync-status` / `hermes:hud:native-drag` handlers or wires
      them (sync-status: wire, it is a shipped card that never got data).
- [x] U3 (12dec93b4a property half, a5bf39da62 E2E half `tests/e2e/shell.e2e.ts`) Property tests for the contract (`tests/property/ipc-contract.prop.test.ts`): every entry has a
      validator and a preload binding; channel names unique; validators accept every value of their
      declared shape and reject generated wrong shapes. E2E half: every contract channel has a
      registered main handler and main registers no `hermes:` channel outside the table.
Remaining order (structure first; owner in brackets; main.ts has one owner at a time):

- [x] D1 [child-dead] (6c5373915e perf, e0eee9aee6 scripts, a154c6ef50 root e2e, 2920e89295 tray probe; main.ts free) delete unrun code, one directory/group per commit: `scripts/perf/`, `scripts/diag-*`,
      repro and uncalled scripts, root `e2e/*.spec.ts` (keep `e2e/core`, `e2e/update` and the helpers
      `tests/e2e` imports), then U6 and U7 below. Owns `main.ts` until done.
- [x] U4 [lead] (4a2405af9e modules + tests, d7e3c2b2a7 wired, flags and quit-guard/quit-teardown deleted) Lifecycle machine `app/lifecycle.ts` replacing the quit/handoff/prompt flags
      (`appQuitting`, `quitInProgress`, `isQuittingForHandoff`, `quitPromptOpen`,
      `quitConfirmedWithActiveWork`, `managedUpdateQuitWait(Done)`, `updateInFlight`) and the
      `isPrimaryInstance` checks; per-window active work (T19 counterexample). Property test
      `tests/property/lifecycle.prop.test.ts` with `fc.commands`.
- [x] U5 (157f8565b5; the single-preference files are U12) One read-modify-write for settings files (`store/json-file.ts`) and the deep 3-way merge for
      `ui-preferences.json` (T18). Property test `tests/property/settings-rmw.prop.test.ts`.
- [x] U6 (fde08584a8; no orphan reaper kept) Delete the dead owned-child backend model (`backend-ownership`, `backend-claim`,
      `backend-child`, `close-stop-kill`, process halves of `backend-connection-state` and
      `local-backend-lifecycle`, `main.ts:3862-4113`), proven unreachable with `rg` + `git log`.
- [x] U7 (0b67b19d9e + a154c6ef50; `backend-discovery.ts`, `waitForDashboardPort` and BOOT_FAKE/STEP_MS kept: live consumers) Delete other dead code: `backend-discovery.ts`, `backend-ready.ts` waiters,
      `update-api-proxy.ts`, `checkAppInstallerUpdate`, BOOT_FAKE branches, `HERMES_DESKTOP_TEST_MODE`,
      root `e2e/*.spec.ts` (unrun since 3fb4f802bd), `scripts/diag-*`, `scripts/perf`, unrun repro
      scripts. Old `*.test.ts` files whose module is gone go with it.
- [ ] U8 E2E (`tests/e2e/`, Playwright `_electron` + xvfb): launch the real app against a fake
      `hermes` CLI and fake gateway; window creation, IPC round trips on several channels,
      second-instance focus, quit (clean and held-by-active-work).
- [ ] U9 `main.ts` broadcast/push loops -> `host.broadcast` (17 loops, 8 `send*` helpers).
- [ ] U10 Split `main.ts` concerns into modules with state in objects: windows, menus, tray,
      deep links, permissions, backend supervisor, updater, settings store, logging.
- [ ] U11 One launch-remedy table + one marker for the four crash ladders (survey 5.9).
- [ ] U12 One schema'd device-preferences store for the ~30 single-preference JSON files, same
      file names and formats (survey 5.10).
- [ ] U13 v1 `connection.json` routing folded into one importer (survey 5.6).
- [ ] U14 Updater consolidation (survey 5.4); build-script reduction (survey 5.13).

## Contracts to preserve and how each is tested

| Contract | Test |
|---|---|
| `window.hermesDesktop` shape | renderer typecheck against the derived type; contract property test |
| channel handlers exist for every bridge member | E2E `ipc-completeness` (main-process `ipcMain` introspection) |
| window title `Hermes`, menu items, shortcuts | E2E reads `Menu.getApplicationMenu()` labels/accelerators vs baseline |
| single instance: second launch focuses, never silent exit | E2E second launch |
| quit prompt when a turn is live; clean quit otherwise | E2E + lifecycle property test |
| deep links queued until ready, delivered once | lifecycle property test (deep-link model) |
| userData file names and formats | settings-rmw property test reads/writes real files; E2E inspects userData |
| packaging config (appIds, artifact names, asar.unpack dist/**) | unchanged files; `electron-builder --dir` on Linux |

## Bug classes encoded

- T18 lost update on shared settings files: `settings-rmw.prop.test.ts` (confirmed counterexamples
  from `forkC/rmw.ts` as explicit examples).
- T19 quit/close/tray/relaunch ordering: `lifecycle.prop.test.ts` (the `lastActiveWorkSeen`
  counterexample as an explicit example).
- T17 (desktop side) closed wire contract: `ipc-contract.prop.test.ts` (every channel validated).
- T20 children outlive owner (desktop half: PTYs, timed git at quit): E2E quit census if time allows.

## Decisions

- Own validator module instead of zod: the preload is bundled per window and sandboxed; a 250-line
  module with inferred types costs nothing at preload start and keeps one dependency out of every
  window. (zod 4.6.7 is in the lockfile for docs/tests-js only.)
- Object schemas keep unknown keys (passthrough): handlers read only declared fields, and a strict
  schema would turn a harmless extra field into a broken feature.
- Wire format between preload and main is internal: bridge arguments are sent as-is (no
  `{op, word}` repacking), except where a value cannot cross IPC (AbortSignal), handled by a
  per-entry `toWire` adapter in the table.
- "No window before backend-ensure resolves or fails" is read as: no window is created before the
  single-instance lock is held, and no window reaches `ready` (a connection handed to the renderer)
  before ensure resolves; a failed ensure yields `backend.error`, never a connection. The window
  itself opens early and shows boot progress, which is the shipped UX.

## Requests

- (lead -> updater child) `bundle-launch-handoff.ts` `acquirePrimaryOrSecondaryLock` and
  `singleton-lock.ts` have no caller since d7e3c2b2a7 (`app/instance.ts` replaced them): delete
  them with their tests.
- (lead) `contract.ts` `hermes:backend-exit` push is no longer sent (U6); remove it with the
  renderer lead if the renderer still subscribes.

## Facade kept for other subsystems

- `src/global.d.ts` exported type names (re-exported from `electron/ipc/wire.ts`).

## Outside my paths

- `pnpm-lock.yaml` (fast-check entry), `src/global.d.ts` (type swap, U1),
  `apps/shared/src/ui-preferences-merge.ts` (U5 deep merge).

## Method change (2026-12-10, resume after host crash)

`main.ts` is not carved up in place. Each concern is written as a new module in its final shape
(`electron/app/`, `electron/windows/`, `electron/native/`, ...), the entry switches to it, and the
matching part of `main.ts` is deleted in the same commit: the old file only shrinks, then goes.
Order: lifecycle (formal model `formal/desktop_lifecycle/`: one-way quit phase + ChildRegistry,
instance lock with kernel-released liveness) -> windows -> menus -> tray -> deep links ->
permissions -> backend supervisor -> updater -> settings store -> logging. Dead code goes first,
one directory at a time, a commit after each.

LOC (source kind, `apps/desktop` outside `src/`, `loc.py`'s kind(), helper
`_refs/tmp/desktop-electron/bin/myloc.py`): base 77874782e2 = 124,122 (electron 95,881);
after U1-U3 = 126,957 (electron 95,092, electron/ipc 3,622, scripts 18,161, updater 6,537).
Target about 40k electron + 3k scripts.

## Log

- 2026-12-10 U0: Electron 44.10.2 starts under xvfb-run; build 40 s; tsrs chosen.
- 2026-12-10 resume: U1-U3 confirmed (typecheck clean, 388 property cases, shell.e2e 1 pass in
  21 s); merged rewrite/first-principles (41143c8a7d, clean); venv rebuilt (hermes_core imports).
- 2026-12-10 U4a 4a2405af9e: `app/{lifecycle,children,instance,active-work}.ts`;
  `tests/property/lifecycle.prop.test.ts` (8 tests: pure machine 3000 runs, driver fc.commands
  1500 runs, 3 formal counterexamples + T19 lastActiveWorkSeen as explicit cases);
  `tests/integration/instance-lock.int.test.ts` (6 launches x 5 rounds over a real zombie lock).
  Broken variants caught: re-entered quit asks again; registry accepts after close; teardown not
  waiting for children; global last active-work report; claim without the instance socket.
  Wiring plan: claim in `entry.ts` before `import('./main')` (secondary never evaluates main.ts,
  removes the 6 `isPrimaryInstance` guards); main.ts `before-quit`/close guard/window-all-closed/
  `quitIfNoSurfaceLeft` call the driver; delete `quit-teardown.ts`, `quit-guard.ts`,
  `singleton-lock.ts`, `acquirePrimaryOrSecondaryLock`, `shouldQuitOnLastChatClosed` and the flags.
- 2026-12-10 U5 157f8565b5: `apps/shared/src/ui-preferences-merge.ts` merge is recursive with
  key-sorted comparison (outside my paths: shared with the renderer outbox).
  `tests/property/settings-rmw.prop.test.ts` 4 tests; broken variants caught: key-order-sensitive
  comparison, one-level record rebase (the old code).
- 2026-12-10 D1/U6/U7 (child-dead): source 126,957 -> 116,130; scripts 18,161 -> 8,258; electron
  95,092 -> 93,549 (working tree, includes the lead's new electron/app 818). Kept with evidence:
  `backend-discovery.ts` (tests-js/scripts/desktop-smoke-process.ts imports it), `waitForDashboardPort`
  (tests/e2e/core/parity drives it), BOOT_FAKE + STEP_MS (`hermes desktop --fake-boot`),
  `scripts/perf/lib/cdp.mjs` (inspecting-hermes-desktop-dom skill).
- 2026-12-10 U4b d7e3c2b2a7: entry claims the instance before main.ts; lifecycle wired; ensure and
  preflight spawn through `appChildren`. Typecheck clean, build ok, property+integration 402 pass,
  shell.e2e 1 passed (17.7 s). main.ts 17,089 -> 16,888. Source (my paths) 115,731; electron 93,066.
- 2026-12-10 ed8e28f69a: terminal shells adopt into `appChildren`; shell.e2e opens a terminal
  before quit and checks the shell is gone (passes; not discriminating: the PTY hangup alone
  kills the shell, so the registry's evidence is the property tests).
- 2026-12-10 STOPPED: both children were stopped from outside this lead mid-unit.
  Updater child: committed 13d6a5272c (`tests/property/updater.prop.test.ts`, marker judge corpus
  + TS/Python agreement); left an UNCOMMITTED, unverified rewrite of
  `apps/desktop/electron/stable-bundle-guard.ts` (105+/158-; breaks typecheck in mac-applications-guard.ts:432,805; copy of the diff at `_refs/tmp/desktop-electron/stable-bundle-guard.inflight.diff`) and had not yet edited main.ts.
  Next run: read that diff, finish or drop it, then resume U14 (updater) from the child brief
  (consolidate `electron/updater/**` + guards into one UpdateController; main.ts update section).
  Build-script child: no commits (it was still reading). Resume U14 build half from scratch.
  Next units for the lead after those: windows/menus/tray module (main.ts ~11.4k-13.3k),
  crash ladders -> one remedy table (U11), single-preference store (U12), v1 connection
  importer (U13), remaining spawn sites -> appChildren (timed git with group kill, SSH, bootstrap).
