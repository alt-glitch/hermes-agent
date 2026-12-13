# Plan: desktop-main (Electron main process, preload bridge, JavaScript workspace)

Worktree `/home/dev/workspaces/_refs/wt2/desktop-main`, branch `rw/desktop-main`. Brief:
`notes/briefs/fresh/desktop-main.md`. Scratch and evidence: `/home/dev/workspaces/_refs/tmp/desktop-main/`.

## Merge point (round 3): `63c9dec39d`

Items 1 (the app connects) and 2 (any folder opens) of round 3 are green at this commit (`just check`
desktop parts, `just desktop e2e` under xvfb): the overall lead can merge it without the rest.

## Round 3 progress log (brief `notes/briefs/fresh/desktop-main-r3.md` is the kickoff message)

- `f2e6fa2bdd` item 1: `gateway attach --start --json` and its single-use `ticket` (same code as
  rw/desktop-ui `9308227ea1`), SSH hosts too; `hermes-media://remote` through `GET <base>/api/files/stream`
  with the connection's bearer (int against the real server: 206 ranges, 401 on a wrong bearer). New e2e
  `tests/e2e/real-backend.test.ts`: fresh home, the real backend (`.venv/bin/hermes`), the fake model, an
  open WebSocket, `hello`, a turn and its stored reply, twice in a row (a ticket opens one handshake); the
  same on the packaged Linux build; a remote backend at `<base>/api/ws` with its token as a subprotocol.
  Broken variants: the run-2 build (ensure + token) fails "Hermes reported no backend token"
  (`evidence/real-backend-broken-ensure-token.txt`); reusing a ticket fails "the WebSocket did not open"
  (`evidence/real-backend-broken-ticket-reused.txt`).
- `63c9dec39d` item 2: grants removed; wake cue back to macOS only; preference writes with `base` are
  rebased as `main` does, never refused. Details in "Round 3 decisions". Gate at this commit: tsrs (desktop,
  renderer) clean, oxlint, oxfmt; `just desktop test` 120/120; `just desktop e2e` 166/166 under xvfb;
  packaged Linux build connects to the real backend. Base problems, not mine: `tsrs -p apps/tui` fails on
  `palette.test.ts` (`shared` missing on `Command`), and the renderer's `routes.prop.test.ts` is flaky.
- `3848fd073a` item 3a, translucency (section "Slice 24" below).
- Helpers started (opus, high): `rw/desktop-main-svc` (gateway start-at-login toggle, against `main`'s
  `gateway service-status --json` contract with a stand-in: the rewrite's CLI does not build that command yet)
  and `rw/desktop-main-browser` (`<webview>` hardening, guest preload, mouse back/forward; its plan
  `plans/desktop-main-browser.md`). The lead does the update flow, backend-exit and recycle, userData prefs,
  bootstrap repair.
- `d11faedc6b` update flow, main side: the local dial holds while `.hermes-update-in-progress` names a live
  owner (status `held` with `main`'s line, `backend.startAnyway`), and the next launch after a hand-off reports
  its receipt (`main`'s failure dialog). Contract agreed in `plans/services.md` ("From desktop-main").
  Int (real processes) + e2e (held, then connects; Start anyway logged).
- `c49424aa43` backend stopped: liveness probe, `backend.exited` (main's toast payload), `backend.recycle`
  (`gateway attach --recover`); e2e on the real backend: kill, push, recycle, turn (broken: no watch fails).
- `cfeac5b70f` merged helper `rw/desktop-main-svc` (`45cb5a27ca`, `09e7fa0a59`): `gatewayService.status|set|changed`.
- `43ba1e66b1` `project-dir.json`, `data-url-read-max.json` as settings fields.
- `387748de81` Repair (`runtime.repair`); reset = `backend.retry`, continue-local = `runtime.install`.
- `b821b00364` opt-in clean-machine e2e; ran green on the packaged build at that commit (pm install 71 s).
- `62cc90043a` merged helper `rw/desktop-main-browser` (`1587b8a619`, `19a1c30042`); `fbc875f944` the app's own
  `window.open` denied with no side effect (`main` 77ca6a6d12).
- `7efd1ac998` a registry race in a run-2 integration test; `a4f2888acb` Save for next restart.
- Gate at `a4f2888acb`: tsrs desktop + renderer clean (tui: the base's 2 errors), oxlint, oxfmt, `just desktop
  test` 135/135, `just desktop e2e` 189 pass 1 skip (the opt-in clean install), tui 47/47.
- Not done this round: the screenshot gesture (needs a macOS native helper), link titles/favicons, sign-in
  import, the rest of "Not done". Inventory: 113 rows; before the round 64 tested, 9 done untested, 34 not
  started, 3 partial, 3 dropped; after 73 tested, 9 done untested, 25 not started, 3 partial, 3 dropped.

## Ready for desktop-ui (first hour)

**In since `9eec09e55a` (skeleton + contract); current head adds the main process behind it.** Merge `rw/desktop-main`.

- Install: `PNPM_STORE_DIR=<store> just install` at the root (pnpm 12.15 from the wrapper's PATH;
  it also fetches Electron's binary, which Electron 44 no longer does at install). `just --list`;
  `just check` runs tsrs, oxlint, oxfmt and the property and integration tests.
- Your package: create `apps/desktop/src/package.json` (`"name": "@hermes/desktop-ui"`); the
  workspace already lists `apps/desktop/src`. Add your deps there, plus
  `"@hermes/desktop-ipc": "workspace:*"`. Your tsconfig extends `../../../tsconfig.base.json`
  and adds `"lib": ["ES2024", "DOM", "DOM.Iterable"]` and your JSX setting.
- Build output the main process loads: `apps/desktop/dist/renderer/index.html` (relative asset
  paths, `base: './'` in Vite terms). Dev: `HERMES_DESKTOP_DEV_SERVER=<url>` loads that instead
  (a `file://` URL works too). `just desktop start` runs the app from the tree.
- Types for the bridge: `import type {} from '@hermes/desktop-ipc/window'` once, then
  `window.hermes` is a `Bridge`. Which window you are and the pre-paint facts are
  `window.hermes.boot` (synchronous, no IPC). There is no `sendSync`.
- Backend: `await window.hermes.invoke('backend.connect', {})` gives `{ok, connection: {wsUrl,
  httpOrigin, token, profile}}` or `{ok:false, failure:{kind, message, retryable}}`; dial the
  WebSocket yourself; on a drop, call `backend.connect` again (main re-ensures a dead backend).
  `backend.changed` pushes the status for a boot screen; `backend.retry` clears a failure.
- Things main does for you, by push `app.command`: `close-tab` (Cmd/Ctrl+W), `reload` (Cmd/Ctrl+R),
  `find` (Cmd/Ctrl+F), `open-folder` and `open-updates` (macOS menu). Zoom, DevTools and F12 are
  handled in main. Send `app.activeWork {count, titles}` whenever live turns change (quit prompt,
  keep-awake), and `app.deepLinkReady` once the main window can take `app.deepLink` pushes.
- Run 2 serves the rest of your `Shell` list: synced UI preferences are `prefs.read`/`prefs.write`
  (per-key `base`: main rebases a stale edit, as `main`; await `prefs.read` before first paint, there is no
  `sendSync`), window kind is `boot.window.kind` (8 kinds, never a `?win=` query), and the
  feature tables listed under the interface table. First run: on `not-installed` offer
  `runtime.install` and show `runtime.changed`/`runtime.line`; main retries the backend itself.
- Asking for a channel: add a row to `apps/desktop/ipc/channels.ts` in your branch and say so in
  your plan; I add the main handler (the type check and the e2e coverage test fail until I do).

## Slice 24: window translucency and vibrancy (`3848fd073a`)

**Restatement.** On macOS and Windows 11 `main`'s windows show the desktop through a frosted sidebar by
default (glass, tint 29, `main.ts:1433-1580`, `apps/shared/src/translucency.ts`); a user can switch to
clear (the whole window fades) or move the levers in Settings. The renderer owns the setting and thins its
surfaces; main owns what only a window can do: the platform material (vibrancy, Windows backdrop), the page
backing (none under glass, or the material never shows), the native opacity, and persisting the resolved
state so the next cold launch creates windows right before any page reports. Inputs: the renderer's
resolved state per appearance, the platform and OS build, the OS dark mode. State: `translucency.json`,
`native-theme.json`. It must never fade a Linux window, never make a Windows window layered when it does
not fade (it loses its backdrop for good), never restart the macOS material animation on a tint drag.
Hard: a backing swapped at run time is lost on a young macOS window, so the first window must be born right.

**References.** Electron `docs/api/structures/base-window-options.md` (`vibrancy`, `visualEffectState`,
`backgroundMaterial`) and `docs/api/browser-window.md` (`setVibrancy` animates only fades,
`setBackgroundMaterial`); `main`'s measured notes (macOS 26 material census, Windows layered windows).
Taken: options at creation, diffed live setters, one pure model shared with the renderer
(`ipc/features/appearance.ts`, as `main` shares `apps/shared`). Rejected: `transparent: true` on app
windows (Electron documents resizable transparent windows as unsupported).

**Judge.** Property (`tests/property/translucency.test.ts`: parse bounded and stable; creation options per
platform; live sequences on a stand-in window: last state shown, Windows never layered for nothing; broken
unconditional `setOpacity` fails, `evidence/translucency-broken-layered.txt`). e2e on Linux
(`tests/e2e/appearance.test.ts`: boot facts, no `_NET_WM_WINDOW_OPACITY` whatever the state, broken variant
that fades Linux fails, `evidence/appearance-broken-linux-fades.txt`; `main`-shaped v1 file loads; pinned
theme survives a relaunch).

**A person on macOS must check** (fresh user-data folder, `just desktop package --mac`, open the app): the
sidebar is frosted on first launch in light and dark; with the renderer's Settings (once desktop-ui builds
it) the four frost levels look different; Clear at 100 fades the whole window to about 30%; switching
light/dark keeps the material; an unfocused window keeps its frost; the HUD band is frosted with the chosen
material and not when glass is off. **On Windows 11 22H2+**: the sidebar shows acrylic on first launch; the
frost picker offers three distinct backdrops; Clear fades; returning from Clear to Glass keeps acrylic only
after a restart (`main` has the same limit). **On Windows 10**: no glass; Clear works.

## Interface table

`@hermes/desktop-ipc` (`apps/desktop/ipc/`):

| Name | What |
|---|---|
| `channels` | the one table: `name -> invoke(params schema, result type) / send(params schema) / push(payload type)` |
| `Bridge` | `window.hermes`: `boot`, `invoke(ch, params?) -> Promise<result>`, `send(ch, params?)`, `on(ch, fn) -> off`, `pathForFile(blob)` |
| `Handlers` | main's map: every invoke and send channel to `(params, caller) -> result`; a missing one is a type error |
| `InvokeName`, `SendName`, `PushName`, `ParamsOf<K>`, `ResultOf<K>`, `PayloadOf<K>`, `ArgsOf<K>` | derived per-channel types |
| `wireName(ch)` | `hermes:<ch>`, the Electron channel string |
| `BootFacts` | window role (`main` or `session` + id + profile), platform, arch, version, packaged, locale, dark, title bar kind, `--local`/`--fresh-install` |
| `BackendStatus` | `idle / starting(step: locate, ensure, connect) / ready(profile, target) / failed(BackendFailure)` |
| `ConnectResult`, `Connection`, `BackendFailure` | `{ok, connection}` or `{ok:false, failure: {kind: not-installed, start-failed, timeout, unreachable, unauthorized, incompatible; message; retryable}}` |
| `DesktopSettings` | `minimizeToTray, keepAwake (off, while-working, always), zoomLevel (-9..9, step 0.1), backgroundPrestage` |
| `UpdateStatus` | `unsupported(reason) / idle / checking / available(next, notes) / downloading(percent) / ready(next) / failed(check-failed, apply-failed)` |
| `AppCommand`, `WindowState`, `DeepLink`, `FindResult`, `PickedFile`, `FileContent`, `NotificationClick` | payloads |
| `ProfileId`, `PROFILE_ID_PATTERN` | `/^[a-z0-9][a-z0-9_-]{0,63}$/` |

Channels (38): `backend.{status,connect,retry,changed}`, `app.{activeWork,quit,relaunch,deepLinkReady,deepLink,command}`,
`window.{control,openSession,setAppearance,find,stopFind,changed,found}`, `shell.{openExternal,reveal}`,
`dialog.{open,save}`, `file.{read,write}` (only paths the user picked or chose to save),
`clipboard.{writeText,readText,writeImage}`, `notify.{show,clicked}`, `permission.microphone`,
`settings.{get,set,changed}`, `updates.{status,check,apply,changed}`, `log.{write,reveal}`.

Feature tables (run 2, `ipc/features/*.ts`, 93 more rows; each file's docstring is the reference):
`runtime.*` (first-run install), `prefs.*` (machine UI preferences, per-key compare-and-set),
`edit.*` (context menu, spell checker), `power.*`, `window.*`/`overlay.*`/`hud.*`/`quickEntry.*`/
`pet.*`/`wake.*` (secondary windows, `features/windows.ts`), `connections.*`/`cloud.*` (saved
connections, SSH, sign-in), `workspace.*`/`fs.*`/`watch.*` (granted folders), `terminal.*`, `git.*`.
`BootFacts.window` (`WindowRole`) now has 8 kinds: main, session, instance, browser, hud,
quick-entry, pet, wake.

Round 3 rows (139 channels now: 76 invoke, 32 send, 31 push; the table file of each is its reference):
- core: `backend.startAnyway` (an update holds the local dial: status `held {pid, message, since}`),
  `backend.recycle {profile?}` ("Restart Hermes": `gateway attach --recover`), push `backend.exited
  {profile, code: null, signal: null}` (a ready backend stopped answering: `main`'s toast);
  `settings.*` gain `projectDir` (`project-dir.json`) and `dataUrlReadMaxMb` (`data-url-read-max.json`).
- `appearance.translucency` (send, the resolved state), `boot.translucency {supported, glass, state}`
  (`ipc/features/appearance.ts` holds the shared model: `parseTranslucency`, `glassActive`, `windowOpacity`).
- `runtime.repair` (installer over the install; `bundled-immutable` on a bundled build).
- `gatewayService.status|set|changed` (start at login; `ipc/features/gateway.ts`).
- `browser.navigate` (push, mouse back/forward), `browser.capture`, `browserPartition(profile)`
  (`ipc/features/browser.ts`).
- Removed: `workspace.grant`, `workspace.roots`, the `outside` error kind, `fs.readDataUrl`'s `purpose`,
  `PreferencesWritten.conflicts`.

Main-process modules (`apps/desktop/main/`, internal; listed so a reader can find things):

| Module | Job |
|---|---|
| `entry.ts` | identity and user-data dir, no default menu, instance claim; only the primary loads `app.ts` |
| `startup.ts` | argv and env parsed once into a frozen `Startup` |
| `app.ts` | composition root: builds every module, wires Electron's app events to the lifecycle |
| `lifecycle.ts` | `transition()` table: `running -> (asking) -> quitting -> quit`, one way; `Lifecycle` runs it |
| `children.ts` | `ChildRegistry`: every child process; closed in the step that enters `quitting`; drained before exit |
| `instance.ts` | one instance per user-data dir: abstract Unix socket (Linux) / named pipe (Windows), argv handoff; macOS uses Electron's lock |
| `ipc.ts`, `handlers.ts` | registration with sender trust and parameter parsing; one handler per channel |
| `windows.ts`, `geometry.ts`, `shortcuts.ts`, `menu.ts` | windows, where they open, window chords, the macOS menu |
| `settings.ts`, `json-file.ts` | the old user-data files under their old names; one queued read-modify-write per file |
| `backend.ts`, `backends.ts` | locate `hermes`, `gateway ensure --json` through the registry, per-profile state |
| `deep-links.ts`, `files.ts`, `guard.ts`, `tray.ts`, `keep-awake.ts`, `quit-prompt.ts` | one concern each |
| `updater.ts`, `update-plan.ts`, `update-feed.ts` | status machine; mechanism from the install stamp; electron-updater on the generic feed |
| `log.ts` | `HERMES_HOME/logs/desktop.log`, Python `asctime` stamps, 10 MB x 3 rotation |
| `locate.ts`, `install.ts` | where `hermes` is (pm's layout); the first-run installer, stage by stage |
| `shared-file.ts`, `preferences.ts` | the machine-root lock protocol shared with Python; `ui-preferences.json` |
| `desktop-config.ts`, `launch-remedy.ts` | `config.yaml` desktop keys and switches; the GPU/sandbox relaunch ladder |
| `update-mechanism.ts`, `update-windows.ts`, `update-handoff.ts` | mechanism per plan; App Installer and Store; `hermes update` hand-off |
| `edit.ts`, `power.ts`, `media.ts`, `os-integration.ts`, `error-page.ts`, `cli-link.ts`, `mac-install.ts` | one concern each |
| `windows/` | window kinds, registry, HUD, quick entry, pet, wake, chords, relay |
| `connections/` | registry and store, legacy import, targets, SSH, OAuth, tokens, `wire.ts` builds `Backends` |
| `workspace/` | path canonicalisation (`paths.ts`), files, watches, git, the PTY utility process |
| `translucency.ts` | the window look: material, backing, opacity, `translucency.json`, `native-theme.json` |
| `update-hold.ts`, `update-report.ts` | wait for a running `hermes update`; report a handed-off update on the next launch |
| `preferences-merge.ts` | a stale preference edit rebased onto what another writer stored (`main`'s semantics) |
| `gateway-service.ts`, `browser.ts` | start at login; `<webview>` hardening, guest preload wiring, back/forward |

Packaging (`apps/desktop/packaging/`): `identity.ts` (variant/canary/commit -> ids, user-data folder, channel, MSIX identity),
`feed.ts` (feed paths), `config.ts` (electron-builder config as data, `updateMechanism` table), entitlements plists.
`bun scripts/package.ts [--stand-in-renderer] --linux --dir` packages.

## Interfaces I need from rpc (round 3: rpc's start contract, D13)

- Local: `hermes --profile P gateway attach --start --json` (`main/backend.ts` `localDialer`), on SSH hosts
  the same over `ssh` (`connections/ssh.ts`). One JSON line: `{"state":"ready","endpoint":{"ws_url",
  "http_origin"},"ticket","protocols","url"}`, or another `state` with `reason_code`/`detail` (exit 5/7).
  `parseEnsure` takes `ticket` (single use: every `backend.connect` dials again) and falls back to `token`
  (the stand-in, older backends). "Restart Hermes" (`backend.recycle`) runs `attach --recover`.
  **Asked of rpc:** `--recover` should replace a server running older code than the CLI (its help says so;
  today it behaves as `--start`).
- Liveness: `GET <http_origin>/health` (no token): a ready backend is probed every 5 s; three misses push
  `backend.exited`.
- The renderer dials `ws_url` with subprotocols `hermes.wire.v1`, `hermes.token.<ticket>`. A remote
  backend is dialed at `<base>/api/ws` with its token as the subprotocol (checked against the real server).
- Remote media: `GET <base>/api/files/stream?path=` with `Authorization: Bearer <token>` (int against the
  real server). An SSH host has only tickets, so its media is not served (asked: a ticket for HTTP, or
  `/api/ticket` reachable with a ticket).

## Interfaces I need from pm (checked against pm's plan and code in run 2)

- `main/locate.ts` looks for `hermes`, first hit wins: `HERMES_DESKTOP_HERMES` (taken as given);
  `<resources>/agent-payload/bin/hermes[.cmd]` (pm bundle layout, `_bundle.py`);
  `HERMES_DESKTOP_HERMES_ROOT/{.hermes/bin/hermes[.cmd], .venv/bin/hermes}`; the tree the app runs
  from (unpackaged only); `HERMES_HOME/hermes-agent/.hermes/bin/hermes[.cmd]` (pm's launcher,
  `_commands.py:launcher`), then `HERMES_HOME/hermes-agent/venv/bin/hermes` (an install `main` made);
  `~/.local/bin/hermes`, `HERMES_HOME/bin/hermes` (Windows `HERMES_HOME\bin\hermes.exe|.cmd`).
  PATH is never searched (as in `main`). `HERMES_DESKTOP_IGNORE_EXISTING=1` skips the tree and the
  published launchers.
- First run runs pm's installer (`packaging/install.sh`, `install.ps1` on Windows) through its stage
  protocol: `--manifest` -> `{"protocol_version":1,"stages":[{name,title,category,needs_user_input}]}`,
  then `--stage NAME --json --non-interactive --dir <HERMES_HOME>/hermes-agent --hermes-home <home>
  [--branch main --commit <stamp sha>]` each ending with `{"ok","stage","skipped","reason"?}`.
  The packaged app ships both scripts in `resources/` (`packaging/config.ts`). Checked against pm's
  real `install.sh` by `tests/integration/runtime.test.ts` (manifest and a skipped stage).
  pm has no `install.ps1` yet (its S7): the Windows first run has nothing to run until it lands.

## Interfaces I need from the `hermes update` owner (services; agreed in `plans/services.md`, "From desktop-main")

- `hermes update --check --json`: last line `{"available": bool, "current": str, "latest": str|null}`.
- `hermes update --desktop-handoff --desktop-pid PID --relaunch EXE [--relaunch-arg A]...`, started detached
  with its output appended to `<home>/logs/desktop-update-handoff.log`; waits for PID, updates, starts EXE.
  rw/services `ce6cb4f555` builds it (not merged into this branch: tested against a stand-in).
- While it runs, `<root>/.hermes-update-in-progress` (pid; `ct:` creation or write time): the local dial
  holds (`main/update-hold.ts`). The receipt `logs/update_receipts/update_*.json` (`argv` with
  `--desktop-handoff`, `started_at`, `outcome`, `steps[].detail`) is what the next launch reports.

## Slices

| # | Slice | Judge | Budget | Commit |
|---|---|---|---|---|
| 0 | Workspace skeleton, `@hermes/desktop-ipc` table, preload bridge, main registration, log | tsrs, oxlint, oxfmt clean; property: every channel has handler + binding + validator | 1.0k | `9eec09e55a` |
| 1 | Lifecycle machine, child registry, instance lock | property (T19/T20, 1000 generated runs + both replayed counterexamples); Linux integration: 6 simultaneous launches over a zombie-held SingletonLock -> 1 primary | 1.2k | `913dc10cb3` |
| 2 | Entry, windows, boot facts, menu, shortcuts, settings, backend ensure, all handlers | e2e: first window, round trip on every channel, second launch hands off, quits leave no child | 2.5k | `85493f6747`, `850fe6accf` |
| 3 | Settings store over the old user-data files | property: concurrent writes lose nothing; old files load; garbage reads as defaults | 0.8k | `85493f6747` |
| 4 | Backend supervisor: locate, ensure, connect, status, retry, remote URL | e2e: connect + WebSocket round trip on the stand-in; failure reaches the page | 1.5k | `85493f6747` |
| 5 | Tray, keep-awake, deep links, notifications, permissions, dialogs, files, clipboard, find | e2e round trips; tray-without-host never strands the app | 2.0k | `ee6a3cc3b4` |
| 6 | Updater (electron-updater on mac zip and AppImage, feed paths, prestage, install on quit) | e2e: check against a local feed reports the newer version | 1.5k | `cbd824aaa9` |
| 7 | Packaging: identity table, builder config, entitlements | differential vs `main`'s `product-identity.cjs` (16 cases); Linux `--dir` package boots under xvfb | 0.8k | `cbd824aaa9` |
| 8 | Launch to first window vs `main` | 5 alternating runs each, see Measurements | - | `cbd824aaa9` |
| 9 | Feature channel tables (`ipc/features/*.ts`) spread into the one table; `HandlersOf<T>`; e2e rows per feature | type check fails on a missing handler; e2e coverage test over the merged rows | 0.1k | `81c76d52ca` |
| 10 | First run: locate where pm puts `hermes`; install with pm's installer stage by stage; cancel kills the stage's process group | e2e stand-in installer (done, failed stage, cancel leaves no grandchild); int: rung order on real trees, pm's real manifest | 0.5k | `20e8400445` |
| 11 | DevTools port only on dev-server runs (as `main`); packaged smoke via Chromium's own switch; rpc handshake + `/health` | e2e: packaged build refuses the env port, boots `packaged` | 0.1k | `d944cca016` |
| 12 | Machine UI preferences (`ui-preferences.json`, shared lock protocol, per-key compare-and-set) | prop T18 (broken: no lock, no CAS both fail); int: main-shaped file, corrupt, seed, stale lock; e2e incl. outside writer | 0.4k | `8b1e232a25`, `87febcf7f0` |
| 13 | `config.yaml` `desktop.*` and `updates.desktop_feed_base_url` (YAML parsed with `yaml` 2.9.1, main's pin) | int: every shape, wrong types, broken file; e2e: flags and heap ceiling reach Chromium | 0.2k | `6b7256c21d` |
| 15 | One launch-remedy ladder (GPU, sandbox, unrevealed launches; sticky per version; one relaunch per process) | prop over histories (broken: two relaunches, late GPU death pins: both fail); e2e: `Browser.crashGpuProcess` relaunches with `--disable-gpu` | 0.3k | `6b7256c21d` |
| 16 | Windows App Installer + Store updates; `hermes update` hand-off for `self` installs | int: local `.appinstaller` feed, PowerShell script; hand-off outlives the caller and waits for its pid | 0.4k | `fb264efbff` |
| 17 | Context-menu edit commands, spell checker, copy image | e2e round trips (spelling push needs a Hunspell download) | 0.1k | `f6da84eee9` |
| 18 | Downloads to Downloads, login-shell PATH, taskbar flash, `--hermes-sandbox-probe` | int: real shells (answering, hanging); e2e probe | 0.1k | `a9ca2ec7c8` |
| 19 | Windows: HUD, quick entry + global chord, pet, wake, instance, browser pop-out, relay (agent, merged) | prop: placement, relay, submit once (T10), chords; e2e every kind, persistence, real chords, quit census | 1.9k | `3585b578ed`, `aee49e7cdd`, merge `4b40996be8` |
| 20 | Power: battery, presence, resume | e2e row | 0.1k | `0474dc654a` |
| 21 | Saved connections, SSH via remote ensure + forward, remote OAuth, Hermes Cloud sign-in (agent, merged); one shared-file lock module | prop T18 two processes (broken: no lock, no ownership check), registry invariants (broken: dangling primary); int main-shaped files, OAuth refresh once, SSH; e2e incl. quit census | 2.5k | `95e20f4218`, `d435dc55a2`, `52364bbc2a`, `e565079c5d`, merge `9602d0c3b5`, `70fe8aa4d8` |
| 22 | Terminal (node-pty in a utility process), git (reads with the repo's programs off), file system inside granted folders, coalesced watches (agent, merged) | prop T20 on real processes (broken: shell pid only, git without group), T22 grants vs `realpath -m` (broken: string prefix, no symlink resolution), watch storms (broken: leading-edge throttle); int on real repos incl. a hostile one; e2e every channel, quit with live terminal and held push; packaged Linux terminal | 2.9k | `f4c43ef852`, `f343696951`, `62e9c2df8f`, `f5360bef25`, merges `b275791b2a`, `96027d0043` |
| 23 | Error page for a page that cannot load or keeps crashing; Disable F12; `hermes-media://stream`; bundled CLI link; macOS Move to Applications; resume re-check | int + e2e as listed in the table | 0.4k | `8f204c33ec`, `5ee002f677`, `8c15c7247d`, `3904a3bc0a`, `e6a1cb5ab3`, `399c9746f8` |
| 24 | Round 3: connect with `gateway attach --start` (single-use ticket), SSH too; remote media; real-backend e2e | e2e real backend + fake model, packaged too; broken: ensure+token, ticket reused | 0.2k | `f2e6fa2bdd` |
| 25 | Any folder opens (operator); wake cue macOS only; preference writes rebased as `main` | prop T22 canonical paths (broken: no symlinks), T18 rebase (broken: base ignored); e2e | -0.1k | `63c9dec39d` (merge point) |
| 26 | Translucency and vibrancy; pinned theme persisted | prop (broken: layered windows); e2e Linux X property (broken: fades) | 0.3k | `3848fd073a` |
| 27 | Update hold, hand-off report; backend stopped and Restart Hermes; Repair; project dir and data-URL cap | int real processes; e2e real backend (broken: no watch) | 0.6k | `d11faedc6b`, `c49424aa43`, `43ba1e66b1`, `387748de81` |
| 28 | Start at login (helper) | int stand-in, e2e rows | 0.3k | `45cb5a27ca`, `09e7fa0a59`, merge `cfeac5b70f` |
| 29 | In-app browser: hardened `<webview>`, guest preload, capture, mouse back/forward (helper); side-effect-free window.open | e2e, 10 broken variants (`tmp/desktop-main-browser/broken/`) | 0.35k | `1587b8a619`, `19a1c30042`, merge `62cc90043a`, `fbc875f944` |
| 30 | Clean-machine packaged install with pm's installer (opt-in e2e) | packaged Linux build, fresh HOME, PATH `/usr/bin:/bin`, pinned Python downloaded | - | `b821b00364` |

## Measurements

Launch to first shown window (spawn until the page is `complete` and `visible`), both apps on the
same stand-in page with fresh user-data dirs, 5 alternating runs after one discarded warm-up each,
xvfb, 24 cores (`scripts/bench-launch.ts`; raw: `tmp/desktop-main/bench/launch-{1,2}.json`):

| | run 1 (head `cbd824aaa9`), load 6.0 | run 2 (head `96027d0043`), load 10.9-11.5 |
|---|---|---|
| `main` (dev bundle, source maps removed) | 298 ms (277-318) | 280 ms (271-285) |
| rewrite | 162 ms (155-177) | 161 ms (158-195) |
| bare Electron, one window (`bench/floor.json`) | 137 ms (132-157) | not re-measured |

Round 3 (head `fbc875f944`, `bench/launch-3.json`), same method, load 4.2-6.1, 24 cores: `main` 275 ms
(244-283), rewrite 152 ms (136-159). The rewrite's number is still Chromium's own start plus one window;
translucency's file read and the update-hold check add nothing measurable. Neither includes the backend.

Run 2 carries 2.8x the main-process code of run 1 at the same launch time: feature modules
construct cheaply and the YAML parser loads only when `config.yaml` has a desktop key. Chromium's
own start still limits the number. Neither app's number includes the backend.

## Evidence for property tests (broken variants)

`tmp/desktop-main/evidence/`: `lifecycle-broken-oneway.txt` (a re-entered quit asks again: fails,
counterexample `[quit(), work(1,1)]`), `lifecycle-broken-drain.txt` (exit without draining: fails
on `[dial(ensure)]`), `lifecycle-broken-nospawn.txt` (registry closed late: fails),
`settings-broken-noqueue.txt` (unqueued read-modify-write: fails on `["a","a"]`),
`instance-broken-fs-socket.txt` (a filesystem socket outlives a crash: the next launch is not primary).
Run 2: `preferences-broken-nocas.txt` (T18: a stale view overwrites), `launch-remedy-broken-{tworelaunches,latepin}.txt`,
`connections-broken-{nolock,nocheck,primary}.txt` (T18 across processes; registry), `windows-broken-*.txt` (6:
placement, relay, submit once, chords), `feat-t20-broken-{session,group}.txt`, `feat-t22-broken-{prefix,symlink}.txt`,
`feat-watch-broken-leading.txt`, `feat-git-broken-{unpinned,nodiscovery}.txt`, `feat-e2e-quit-broken-group.txt`.
Round 3: `real-backend-broken-{ensure-token,ticket-reused}.txt`, `feat-t22-broken-nosymlink-r3.txt`,
`preferences-broken-norebase.txt`, `translucency-broken-layered.txt`, `appearance-broken-linux-fades.txt`,
`backend-exit-broken-nowatch.txt`, `guard-window-open-before.txt`; the browser helper's ten under
`tmp/desktop-main-browser/broken/`.

## Capability inventory: `main`'s Electron main process against the rewrite

Every user-visible capability of the old main process (built in run 2 from `main`'s
`apps/desktop/electron/` and `arch/desktop-electron.md`; `main` paths are relative to
`apps/desktop/electron/`). Status: **tested** = done with a test that exercises it (`e2e`,
`prop`, `int`); **untested** = done, no test reaches it here; **not started**; **dropped** = left
out on purpose (reason given). Run 2 status as of the head named in the slice table.

| Area | Capability | `main` | Status |
|---|---|---|---|
| Lifecycle | One instance; second launch focuses/recreates the main window, hands argv over | bundle-launch-handoff.ts:207, main.ts:16946 | tested (int, e2e) |
| Lifecycle | Linux stale `SingletonLock` never blocks a start | singleton-lock.ts:14 | tested (int: abstract socket, no lock file) |
| Lifecycle | DMG/AppImage launched while the installed copy runs hands off to it | bundle-launch-handoff.ts:1 | not started |
| Lifecycle | Quit prompt while a turn is live; quit held for teardown | main.ts:17231,17340 | tested (prop T19, e2e) |
| Lifecycle | Last window closed quits on Win/Linux; macOS stays, `activate` reopens | main.ts:17479,17152 | tested on Linux (e2e); macOS untested |
| Lifecycle | App name, AppUserModelId, About panel | main.ts:1739,16377 | untested (About is macOS menu) |
| Lifecycle | `--profile`, `--local`, `--fresh-install` argv | launch-profile.ts:22, feature-flags.ts:9 | tested (e2e boot facts) |
| Lifecycle | `--hermes-sandbox-probe` argv exits 0 before any window | entry.ts:27 | tested (e2e) |
| Lifecycle | `--close-preview`, `--no-ssh-gateway-attach` argv | main-window-lifecycle.ts:62, feature-flags.ts:18 | not started |
| Lifecycle | WSLg/Wayland ozone relaunch; packaged cwd release; proxy env restore | entry.ts:22-82 | not started |
| Lifecycle | userData override, `HERMES_DATA_DIR_SUFFIX` | main.ts:748 | tested (e2e uses the override) |
| Lifecycle | Login-shell PATH for GUI launches (packaged macOS/Linux), merged into every Hermes child's env | shell-path.ts:203 | tested (int: answering and hanging shells); the packaged path untested |
| Windows | Main window: hidden until painted, geometry persisted and restored on screen | main.ts:12839,3262 | tested (e2e, prop geometry) |
| Windows | Session pop-out | main.ts:11630 | tested (e2e) |
| Windows | New instance window (File > New Window, per profile) | main.ts:11750 | tested (e2e) |
| Windows | Browser/preview pop-out; cross-window relay; state published to pet/quick entry | main.ts:11713,13496 | tested (e2e, prop relay) |
| Windows | HUD overlay (move, bounds, frost, click-through, session hand-off, cursor follow, `hud-state.json`) | main.ts:12552; hud-ipc.ts:137 | tested (e2e, prop placement); macOS panel/vibrancy and Wayland cursor feed untested |
| Windows | HUD workspace transfer, Hyprland rules, game-overlay detection | hud-ipc.ts:55, hud-game-overlay.ts:26 | not started |
| Windows | Quick entry window + global chord (Cmd/Ctrl+Shift+Space, rebindable, "taken"), late result | quick-entry.ts:19,456 | tested (e2e real chords via XTEST, XGrabKey "taken"; prop T10 submit once) |
| Windows | Pet overlay window | main.ts:11877; pet-overlay-ipc.ts | tested (e2e, prop placement); re-home on display change not started |
| Windows | Wake indicator window (macOS only, as `main`: a notch cue) | wake-indicator-window.ts:65 | tested on Linux: never opens off macOS, as `main` (e2e); macOS untested |
| Windows | OAuth login windows (remote gateway, Hermes Cloud), own session partition | main.ts:6944; portal-oauth.ts | tested (e2e against a stand-in identity provider) |
| Windows | Free-tier challenge window; hidden link-title window | challenge-window.ts:6; link-title-window.ts:44 | not started |
| Windows | Custom caption buttons Win/Linux; title bar colour follows theme | window-controls.ts:78; main.ts:15785 | tested (e2e `window.control`, `window.setAppearance`) |
| Windows | Renderer-driven window resize | window-growth.ts:15 | not started |
| Menu/keys | macOS app/File/Edit/View/Window/Help menus, installed after the first window | main.ts:6186-6321 | untested (built on darwin only) |
| Menu/keys | Cmd/Ctrl+W close tab, Cmd/Ctrl+R reload, Ctrl+F find, F12/DevTools, zoom keys | main.ts:6335-6560 | tested (e2e real key chords) |
| Menu/keys | F12 opens DevTools; "Disable F12" (`disable-f12.json`) gives the key to the page | main.ts:16053 | tested (prop settings, e2e settings) |
| Menu/keys | Mouse back/forward drive the in-app browser | main.ts:6009 | tested on Linux (e2e real buttons 8/9 via XTEST; the app page's own history never moves); macOS swipe untested (helper `1587b8a619`) |
| Menu/keys | HUD snap chord Cmd/Ctrl+Shift+G | hud-snap-shortcut.ts:12 | tested (e2e) |
| Menu/keys | Native modifier-key HUD gesture (mac/Win/X11 helpers) | hud-modifier.ts | not started |
| Menu/keys | Tray Show/Quit; minimize to tray; Linux tray only with a StatusNotifier host | minimize-to-tray.ts:180; tray-host.ts:16 | tested (e2e: no host never strands); real tray untested |
| Backend | Find `hermes`: bundle, override, checkout, tree, active install, published launcher | main.ts:4722-4896 | tested (int, pm's layout) |
| Backend | `gateway attach --start --json`, failure reaches the boot screen, retry | main.ts:11170; local-gateway.ts | tested (e2e on the real backend and the fake model: `gateway attach --start`, single-use ticket, WebSocket open, a turn round-trips; packaged too; stand-in for failures) |
| Backend | Default-plugins preflight before boot | default-plugins-preflight.ts:20 | dropped: the backend's own start owns its plugins |
| Backend | Boot progress phases | main.ts:2372-2833 | tested (`backend.changed`: locate/ensure/connect/ready/failed) |
| Backend | Recycle after code skew; backend-exit toast | main.ts:13614,5958 | tested: liveness probe pushes `backend.exited`, `backend.recycle` dials with `--recover` (e2e real backend); skew detection is the renderer's; rpc's `--recover` does not yet replace an older server |
| Backend | Per-profile backends; agent roster across backends | main.ts:10741,14264 | partial: per-profile ensure tested; roster not started |
| Backend | REST proxy `hermes:api` | main.ts:15359 | dropped: the renderer talks to the backend itself |
| Backend | Gateway start-at-login service toggle | gateway-service.ts:42 | tested against `main`'s contract with a stand-in (int, e2e rows; helper, `45cb5a27ca`); the rewrite CLI has no `gateway service-status` yet |
| Backend | WSL path bridge | wsl-path-bridge.ts:128 | not started |
| First run | Install choice; staged installer with live log, pinned to the stamp; cancel, retry | first-run-setup-gate.ts; bootstrap-runner.ts:857 | tested (e2e stand-in installer; int: pm's real manifest) |
| First run | Bootstrap repair / reset / continue-local | main.ts:13631-13741 | tested: `runtime.repair` (e2e), reset = `backend.retry`, continue-local = `runtime.install`; the bundled refusal untested |
| First run | `~/.local/bin/hermes` linked to a bundled build's launcher (never over a foreign one; not from an AppImage) | cli-provision.ts:100 | tested (int); packaged path untested |
| Remote | Remote URL connection; `HERMES_DESKTOP_REMOTE_URL` wins, `--local` overrides saved remotes for one launch | main.ts:13749,8306 | tested (e2e; and against the real server: `<base>/api/ws`, token as a subprotocol) |
| Remote | Saved connections (`gateway-connections.json`, tokens file), one-time import of `connection.json` v1/v2 and `native-oauth-tokens.json` | gateway-connections-store.ts | tested (prop T18 across processes, registry invariants; int on main-shaped files; e2e) |
| Remote | Saved access-proxy headers (Cloudflare Access) sent with the dial | connection-config.ts | not started (kept on disk; the renderer dials itself) |
| Remote | Remote OAuth login/logout; refresh tokens sent at most once | native-oauth-login.ts:294 | tested (int: racing refreshes, crash after POST asks to sign in; e2e) |
| Remote | Liveness (3 failures), revalidate on resume | remote-liveness.ts:3 | partial: health probe on each connect; resume not started |
| SSH | `~/.ssh/config` hosts (with Include); remote `gateway ensure` over ssh plus one forward; host-key/auth failures latched and named | ssh-config.ts:72; ssh-connection.ts | tested (int and e2e with a stand-in ssh; quit leaves no ssh); real sshd and ControlMaster not used |
| SSH | Managed remote serve, crash-resumed update of SSH hosts | main.ts:10224; managed-ssh-update.ts | dropped as a TS port: remote `gateway ensure` over ssh replaces it |
| Cloud | Hermes Cloud sign-in/out; cloud-down failure kind | hermes-cloud-runtime.ts:194 | tested (e2e stand-in portal) |
| Cloud | Cloud machine discovery, `hermes-cloud-agents.json` | cloud-gateway-machines.ts | not started |
| Plugins | Plugin profile backends | profile-backend-ipc.ts | not started |
| Profiles | Active/default profile, per connection, import | main.ts:14721 | partial: `--profile` and `active-profile.json` tested; the rest not started |
| Files | userData prefs: window-state, zoom-state, keep-awake, minimize-to-tray, updates, active-profile | main.ts | tested (prop: concurrent writes, garbage reads as defaults; e2e) |
| Files | userData prefs: hud-state, quick-entry, disable-f12, launch-remedy, mac-applications-guard | main.ts | tested (e2e relaunch persistence, prop settings) |
| Files | userData prefs: native-theme, translucency, data-url-read-max, project-dir, screenshot, user-device | main.ts | native-theme, translucency, project-dir, data-url-read-max tested (e2e, prop); screenshot, user-device not started |
| Files | Machine root `ui-preferences.json` (shared with Python, lock + rename) | ui-preferences.ts:24 | tested (prop T18, int, e2e) |
| Files | `logs/desktop.log` rotated | log-rotation.ts:15 | tested (e2e writes, rotation in code) |
| Config | `desktop.electron_flags`, `renderer_max_old_space_mb`, `renderer_accessibility` | renderer-heap-flags.ts:78-89 | tested (int; e2e flags and heap reach Chromium); accessibility untested |
| Config | `desktop.ssh_path`, `ssh_connect_timeout`, `ssh_forward_timeout` | desktop-ssh-budgets.ts:56 | done (int: read; wired into the tunnels); untested end to end |
| Config | `updates.desktop_feed_base_url` | main.ts:3516 | done (int: read); untested end to end |
| Config | Opt-in OS keychain for saved secrets (safeStorage) | main.ts:7714 | not started |
| OS | Notifications, click focuses the session | notification-ipc.ts | tested (e2e show; click needs a server) |
| OS | Taskbar flash / Dock bounce until focus | notification-ipc.ts:23 | untested (needs a window manager) |
| OS | Notification action buttons, Linux D-Bus notifications | notification-linux.ts:5 | not started |
| OS | Open/save dialogs, read/write only picked files | main.ts:15578 | tested (e2e refusals) |
| OS | Downloads offer the Downloads folder, with an extension from the type | main.ts:6599 | tested (int naming); dialog untested |
| OS | Clipboard text/image | clipboard-ipc.ts | tested (e2e) |
| OS | Save pasted image/text to a file; WSL clipboard bridge | main.ts:15643,15678 | not started |
| OS | Microphone permission (macOS prompt) and media permissions | main.ts:6624,14772 | tested on Linux (e2e); macOS untested |
| OS | Keep awake (off / while working / always) | power-save.ts:14 | tested (e2e settings) |
| OS | Battery, resume and presence pushes | presence.ts:156 | tested (e2e state); pushes need a battery or a suspend |
| OS | Theme pinned | main.ts:15794 | tested (e2e) |
| OS | Translucency (clear = opacity, glass = vibrancy/acrylic, on by default on macOS/Windows in `main`) | main.ts:1442-1530 | done to `main`'s settings (glass on by default on macOS/Windows 11); tested on Linux (never faded, persisted; prop for every platform's options and live changes); macOS/Windows untested, checklist in Slice 24 |
| OS | Zoom persisted | main.ts:6454 | tested (e2e) |
| OS | Edit context-menu commands, spellcheck languages, add/remove word, copy image | main.ts:17170,15627 | tested (e2e); suggestions push needs a Hunspell download |
| OS | Find in page | find-in-page.ts:152 | tested (e2e) |
| OS | `hermes://` deep links (queued until ready, second launch, macOS open-url) | main.ts:16782-16907 | tested (e2e argv path); open-url untested |
| OS | `hermes-media://stream` local media with Range, media types only | media-protocol.ts:23 | tested (int ranges and refusals, e2e image) |
| OS | `hermes-media://remote` (media on a remote backend) | media-protocol.ts | tested (int against the real server's `/api/files/stream`: ranges, wrong bearer); SSH hosts serve none (a ticket is not a bearer) |
| OS | Open external URL (http/https/mailto only) | main.ts:2176 | tested (e2e refusal) |
| OS | YouTube embed referer; system CA trust; forced accessibility tree; WSL fonts | embed-host.ts; system-ca.ts; renderer-accessibility.ts | not started |
| Features | Terminal (PTY) start/write/resize/attach/cwd/dispose, output held until attach | terminal-ipc.ts:369 | tested on Linux (prop T20, e2e, packaged); ConPTY/macOS untested; remote (SSH) terminals not started |
| Features | Open a session in the user's own terminal | external-terminal.ts:54 | not started |
| Features | Git: status, diff, branches, worktrees, scan, stage/unstage/revert/commit/push, PRs via `gh` | git-ipc.ts | tested (int on real repos, e2e round trips) |
| Features | File system: list, git root, read text/data URL (Settings cap), write, rename, trash: any folder, as `main` | fs-ipc.ts | tested (prop T22 path canonicalisation, int, e2e): any path, as `main` (operator, round 3) |
| Features | File and directory watchers, storms coalesced (falls back to polling) | preview-file-watch.ts | tested (prop, int, e2e) |
| Features | In-app browser guest: hardened attach, guest preload, capture; sign-in import, link titles, favicons | preview-guest-ipc.ts; preview-signins.ts; link-metadata.ts | `<webview>` in app windows, every attach hardened (sandbox, no Node, our guest preload, http/https/file only, preview partitions under `main`'s names), `_blank` clicks to the system browser, capture: tested (e2e, 10 broken variants, helper `1587b8a619`); sign-in import, link titles, favicons not started |
| Features | Screenshot gesture and capture | command-screenshot.ts | not started |
| Features | User-device: agent runs commands on this computer | user-device/ | not started |
| Features | Plugin folder grants; desktop plugin install | plugin-files-ipc.ts; fs-ipc.ts:158 | not started |
| Features | MCP OAuth loopback callback | mcp-oauth-callback-ipc.ts | not started |
| Features | Metrics (crash, update, startup latency) | renderer-crash-metrics.ts | not started |
| Features | Logs: reveal, renderer lines | main.ts:16201 | tested (e2e `log.write`, `log.reveal`) |
| Features | Uninstall (GUI, lite, full) | desktop-uninstall.ts | not started |
| Features | VS Code theme import; local skin pre-boot; prepared-submission journal; stream wake timers | main.ts:16759; local-skin.ts; prepared-submissions.ts | not started |
| Updates | Check / apply / status pushes; Check for Updates menu item | main.ts:16320 | tested (e2e local feed) |
| Updates | Mechanism from the install stamp | updater/index.ts:36 | tested (e2e dev = unsupported; plan table in code) |
| Updates | macOS electron-updater (zip feed) | updater/mac-client.ts | untested (cannot run macOS) |
| Updates | Linux AppImage updater | updater/appimage-client.ts | tested (e2e download against a local feed) |
| Updates | Windows MSIX App Installer (descriptor check, `Add-AppxPackage -AppInstallerFile` hand-off), Store (opens Downloads and updates) | updater/app-installer.ts; store.ts | done; int test of feed and script; cannot run here |
| Updates | Bootstrap-install hand-off (`hermes update --desktop-handoff`) | updater/checkout.ts:172 | tested (int with a stand-in `hermes update`); needs the CLI side |
| Updates | Background prestage | prestage-controller.ts | tested (setting); download path tested with the feed |
| Updates | Update hold screen; pre-update backup; close holders; post-update result dialog | update-hold-wiring.ts; relaunch.ts | hold (`held` status, Start anyway) and the post-update result dialog tested (int, e2e); pre-update backup and close-holders (Windows) not started |
| Updates | macOS Move to Applications (offered once; `main`'s wording) | mac-applications-guard.ts | untested (macOS) |
| Updates | AppImage upgrade/downgrade dialogs; source-to-bundled migration | linux-appimage-guard.ts; source-migration-guard.ts | not started |
| Crash | Remote display (SSH X forwarding, xrdp, RDP) turns the GPU off | main.ts:801 | done (prop covers the plan); detection untested |
| Crash | GPU / sandbox / unrevealed-launch ladders, NVIDIA SwiftShader, `--no-sandbox` relaunch | main.ts:925-1284 | tested (prop, broken variants; e2e GPU crash relaunch on Linux); Windows codes untested |
| Crash | Renderer reload budget (3 per minute), then an error page; load failure page with the repair hint | main.ts:13060-13211 | tested (e2e load failure page); crash loop untested |
| Packaging | Identities, artifact names, scheme, mac dmg/zip + entitlements, MSIX identities, AppImage | electron-builder.config.cjs | tested (differential, 16 cases); Linux `--dir` boots (e2e packaged) |
| Packaging | Signing, notarization, MSIX build, App Execution Aliases | scripts/ | not started / cannot run here |

## Not done (in priority order; the capability table has every row)

Round 3 closed: translucency, the update hold and result dialog, the in-app browser's hardened guests and
mouse back/forward, start-at-login, backend stopped and Restart Hermes, Repair, the remaining userData
preferences but two, remote media, any-folder file access. Left, in the order a user would notice:
- The screenshot gesture (macOS only in `main`: a native Swift monitor binary, `command-screenshot-monitor`,
  that cannot be built or run on this host) and its `screenshot.json`; user-device (the agent running
  commands on this computer).
- In-app browser: sign-in import, link titles and favicons (`link-metadata.ts`, ~1.5k lines with fetch
  guards), loopback reach, guest activity leases, `--close-preview`. Previewed pages keep Electron's default
  permissions, as in `main` (operator decision wanted: deny list or per-origin prompt).
- Update: pre-update backup, close-holders consent (Windows), AppImage upgrade/downgrade dialogs, the
  source-to-bundled migration, bundle hand-off between two installed copies.
- Connections: access-proxy headers, Cloud machine discovery, per-profile routes and the agent roster,
  the `[ssh-gateway-attach:<kind>]` tags.
- Plugin folder grants and desktop plugin install, MCP OAuth loopback, uninstall, metrics.
- Notification action buttons and Linux D-Bus notifications; WSL path bridge and clipboard; WSLg/Wayland
  ozone relaunch.
- Native modifier-key HUD gesture helpers, HUD workspace transfer, Hyprland rules.

## Packaging on this host (round 3, item 5)

- Linux unpacked build (`just desktop package --stand-in-renderer --linux --dir`) at `b821b00364`, on a
  machine state as close to clean as this host allows (`tests/e2e/clean-install.test.ts`, opt-in with
  `DESKTOP_CLEAN_INSTALL=1`): fresh HOME, PATH `/usr/bin:/bin`, system Pythons ignored, no override saying
  where Hermes is, upstream = a bare copy of HEAD as `main` (`HERMES_REPO_URL`, standing in for GitHub). The
  app reports `not-installed`, runs the `install.sh` it ships stage by stage (prerequisites, repository,
  config, python-deps, command, complete; setup and gateway skipped as needing input) in 71 s with pm
  downloading its pinned Python, uv and wheels, then finds pm's launcher, starts the backend with `gateway
  attach --start`, and a turn round-trips on the fake model. Log:
  `tmp/desktop-main/evidence/clean-install-packaged-b821b00364.log`. Not exercised: an AppImage, a stock
  distro without developer tools, a real desktop session (xvfb only), the real renderer in the package.

What a person must run and look at on each platform:
- **macOS (arm64 and x64)**: `just install && just desktop renderer && just desktop package --mac` with
  `CSC_LINK`/`CSC_KEY_PASSWORD` and `APPLE_ID`/`APPLE_APP_SPECIFIC_PASSWORD`/`APPLE_TEAM_ID`; then
  `codesign --verify --deep --strict --verbose=2` on the app, `spctl -a -vv` on it, `xcrun stapler validate`
  on the DMG. Open the DMG on a second Mac (no Gatekeeper warning), drag to Applications, launch: the
  first-run installer runs; the sidebar is frosted (the translucency checklist in Slice 24); the menu has
  the app/File/Edit/View/Window/Help menus; Cmd+Q with a live turn asks first; the wake cue shows in the
  notch; `hermes://` links open the app; Move to Applications is offered when launched from Downloads.
  Updates: serve the zip and `latest-mac.yml` over HTTPS at `updates.desktop_feed_base_url`, bump the
  version, Check for Updates: it downloads, and Restart installs.
- **Windows x64 and ARM64**: `just desktop package --win` (NSIS) and the MSIX targets with the signing
  certificate (`WIN_CSC_LINK`); `signtool verify /pa /v` on the exe and the msix; install the MSIX from its
  `.appinstaller` on Windows 11 22H2+: acrylic sidebar on first launch, Ctrl+Shift+Space quick entry, the
  tray, one instance over the named pipe (launch twice), the App Installer update on quit; on Windows 10 no
  glass but Clear works; pm's `install.ps1` first run.
- **Linux AppImage**: `just desktop package --linux AppImage` on a stock Ubuntu and Fedora desktop: first
  run, the tray with a StatusNotifier host, the AppImage updater against a feed (`latest-linux.yml`).

## Could not run here

DMG building, signing and notarization; MSIX packaging, signing, App Installer and Store updates
(the PowerShell hand-off is checked as text only); macOS and Windows boot (the macOS
`requestSingleInstanceLock` path, the Windows named-pipe lock, Move to Applications, the Dock
bounce, Windows stack-cookie and sandbox crash codes); Windows ARM64; the macOS menu; a Linux tray
with a real StatusNotifier host; maximize and taskbar flashing (no window manager under xvfb);
a real `ssh` server and ControlMaster; real identity-provider pages and the OS keychain; Hunspell
dictionaries (spelling suggestions); battery and suspend/resume events; the login-shell PATH and
the `~/.local/bin` link in a packaged build; pm's installer running for real (only its manifest
and a skipped stage ran); `install.ps1` (pm has not written it).

Round 3 adds: translucency, vibrancy and the Windows backdrop as a user sees them (only Linux's "never
faded" is checked, on the X property); the wake cue in the notch; the macOS swipe; the screenshot gesture's
native helper; the bundled build's Repair refusal; Windows close-holders. The update hand-off ran against a
stand-in `hermes update` and receipts written in the services schema, not against rw/services' real code
(not merged into this branch).

## Decisions

- Workspace is pnpm (lockfile, `minimumReleaseAge` 14 days with named exemptions, `strictDepBuilds`
  with reviewed `allowBuilds`); bun runs scripts, bundles and tests (`bun --no-install`). No
  `packageManager` field: pnpm 12 then writes a second YAML document into the lockfile that
  scanners stop at; `engines.pnpm` pins instead.
- Electron 44.10.2 and electron-builder 27.0.0-alpha.6 / electron-updater 6.8.10 (`main`'s pins).
  Everything is bundled by `bun build`, so they are all devDependencies and the package has no node_modules.
- tsrs 7.1.0-rc.3 checks the whole tree; no `tsc` fallback was needed.
- Own 120-line schema module instead of zod/valibot: closed objects, bounded strings and a
  describable shape the property tests turn into generators; nothing else is needed.
- Pre-paint facts travel as a renderer argument (`additionalArguments`), not `sendSync`.
- The quit prompt says "Cancel / Quit" and that the agent keeps running on the gateway: the app
  never owns the gateway (as in `main`, where the owned-backend branch never fired).
- On Linux the instance lock is an abstract socket, so `SingletonLock` is never created or broken.
  Known limit: another local user who knows the user-data path could squat the socket name.

- Run 2: feature tables live in `ipc/features/*.ts` and are spread into `channels`; each feature's
  main module exports `HandlersOf<typeof table>`; e2e rows per feature in `tests/e2e/rows/`. The
  stand-in page records every push channel (`pushes.js`, written from the table by the harness).
- PATH is no longer searched for `hermes` (as in `main`): an unrelated `hermes` there must not
  become the backend. `HERMES_DESKTOP_HERMES` is taken as given and comes first.
- The first-run installer ships in the app's resources (pm's `install.sh`/`install.ps1`) instead of
  being downloaded from GitHub raw at run time, as `main` did.
- DevTools port: as `main` (closed when packaged or without a dev server, 9222 by default on a
  dev-server run); a packaged smoke test passes Chromium's `--remote-debugging-port` itself.
- UI preferences: per-key compare-and-set (`base`) instead of `main`'s three-way JSON rebase; a
  stale view gets a conflict and re-applies its edit. No pre-paint `sendSync`: the renderer awaits
  `prefs.read` before its first paint.
- `config.yaml` is parsed with a YAML library (`yaml` 2.9.1, `main`'s pin), imported only when the
  file has a `desktop:` or `updates:` key, instead of `main`'s line parser.
- One launch-remedy record (`launch-remedy.json`) replaces `main`'s four crash markers; `main`'s
  markers are not imported, since by `main`'s own rule a new version re-probes.
- F12 opens DevTools again (run 1 swallowed it), as in `main`; Disable F12 hands it to the page.
- Windows updates: `Add-AppxPackage -AppInstallerFile` in a detached PowerShell instead of `main`'s
  payload-Python winrt staging; the descriptor version is read from the feed directly.
- Bootstrap installs update through `hermes update --desktop-handoff` (an interface asked of the
  CLI side) instead of `main`'s `posix.sh`/`windows.ps1` helpers, which the rewrite no longer has.
- SSH: `gateway ensure` runs on the remote host over ssh and one forward carries the wire, instead
  of `main`'s TypeScript port of the remote lifecycle.
- `hermes-media://stream` serves media file types only; the old app read any readable path.
- One shared-file lock module (`main/shared-file.ts`) for every machine-root file shared with Python.

## Round 3 decisions

- **Any folder opens (operator, 2026-12-11).** `workspace.grant`, `workspace.roots`, the "Let Hermes open
  files in ..." prompt, `workspace-grants.json` and the `outside` error kind are gone; `fs.*`, `watch.*`,
  `git.*`, `terminal.start` and `file.read`/`file.write` take any path (`file.*` no longer needs a dialog to
  have named the path: with `fs.*` open, that rule protected nothing). An existing `workspace-grants.json`
  is left on disk unread. Hardening kept, none of which a user can see:
  1. every path is made canonical once (`~`, absolute, `.`/`..`, symlinks of the existing part resolved;
     `main/workspace/paths.ts`) and the operation runs on that string, so a result names what was touched
     (T22 property against `realpath -m`; broken variant without symlink resolution fails,
     `evidence/feat-t22-broken-nosymlink-r3.txt`). A user names paths; they never see the canonical form
     except where `main` also shows a resolved path.
  2. only the app's own pages reach any channel (`main/ipc.ts` checks the sender frame; the browser
     window's web content and the sign-in windows get no preload), so a web page cannot read files. A user
     never sees a refused sender: the app's own pages are always trusted.
  3. `hermes-media://` serves media types only; `main` checks the same list (`media-protocol.ts`
     `isStreamableMediaPath`, 415 there, 404 here), so a transcript shows the same media either way.
- **Wake cue: macOS only again**, as `main` (53b8f44e75 "add notch wake indicator": the window sits in the
  notch of a Mac's built-in display; `setState` returns early elsewhere). Round 2 had it on every platform.
- **Preference writes are rebased, not refused**, as `main` (1ebd4e0f39, ce41835e22): a change with `base`
  stores `rebase(base, stored, mine)` (`main/preferences-merge.ts`: lists keep what either side added and
  drop what either removed, records keep fields only the other side changed, scalars are the writer's).
  `PreferencesWritten.conflicts` is gone. The renderer must send `base` for JSON list/record keys (told in
  the desktop-ui section below). T18 property (broken variant that ignores `base` fails,
  `evidence/preferences-broken-norebase.txt`).
- **Installer inside the app: kept**, REASONS row (main's intent, 82cff2ed43, is the script of this build's
  commit; shipping it gives exactly that). Also REASONS rows for one launch-remedy record, the update
  hand-offs (bootstrap and Windows), and SSH (`gateway attach` on the host; installing Hermes on an SSH host
  from the app is not kept: operator decision wanted).
- **Connect:** the local and SSH dialers run `gateway attach --start --json` and mark the ticket single-use,
  so every `backend.connect` dials again (rpc D13). The stand-in answers `ensure` and `attach` alike.

## Line count

After round 3 (head `7efd1ac998`): source 15,247 lines (`main` 12,805, `ipc` 1,705, `preload` 88, `packaging`
and `scripts` the rest); tests 9,070. Channels: 139 rows (76 invoke, 32 send, 31 push). Against the 40k
ceiling; `main`'s Electron main process is 103k.

After run 2 (head `96027d0043`): source 13,720 lines (`ipc` 1,454, `preload` 45, `main` 11,582,
`packaging` 327, `scripts` 312); tests 7,281. Against the 40k ceiling. Channels: 131 rows
(`main`: 261 requests + 52 pushes).

## Round 3 answers to desktop-ui's plan (`plans/desktop-ui.md`)

| What the renderer assumes or asks | Answer (rw/desktop-main) |
|---|---|
| Any folder opens without a grant prompt; the renderer has no grant UI | Done: no grant, no prompt; `workspace.grant`/`roots` are gone; `fs.*`, `git.*`, `watch.*`, `terminal.start`, `file.*` take any path |
| `dialog.open` returns picked paths for rpc `attachments.add_path` | Unchanged: `PickedFile {path, name, size}`; `mode: 'directory'` picks a folder |
| `bridge.pathForFile` for dropped files | Unchanged (`webUtils.getPathForFile`) |
| Translucency is a main-process concern; the renderer paints opaque | Main does the window half (material, backing, opacity) from `boot.translucency.state`; the renderer owns the setting: send `appearance.translucency` with the state resolved for the appearance on screen, thin the surfaces under glass (`glassActive`, scope sidebar/window), hide the Settings row when `!boot.translucency.supported` |
| Updates: status, dialogs, hold screen (row 22) | `updates.*` as before; the result of a handed-off update is a main-process dialog on the next launch; the hold screen is the renderer's: show `backend.changed` `held` (`hold.message` is `main`'s line), offer Start anyway (`backend.startAnyway`) and Quit (`app.quit`) |
| In-app browser (row 24) | `<webview>` with `partition = browserPartition(profile)` and an http/https/file `src`; handle the `browser.navigate` push; `browser.capture` |
| Backend stopped toast, Restart Hermes | Push `backend.exited`; the toast's action is `backend.recycle` |
| Synced UI preferences | Send `base` for JSON list/record keys: main rebases a stale edit as `main` does; there are no conflicts any more (`conflicts` is gone from the result) |
| Boot screen's Repair / Reload and retry / Continue on this computer | `runtime.repair` / `backend.retry` / `runtime.install` |
| Settings > Sessions default project directory; Settings > Chat data-URL cap | `settings.set {projectDir}` / `{dataUrlReadMaxMb}` |
| Start at login | `gatewayService.status|set|changed` (hidden until the CLI builds `gateway service-status`) |
| `settings.defaultProjectDir` get/set/pick (round 2 resumed) | `settings.get`/`settings.set {projectDir}` (`project-dir.json`, `main`'s file); Choose = `dialog.open {mode: 'directory', multiple: false}` then `settings.set` |
| `connections.setPrimary` without re-dialing ("Save for next restart") | `connections.setPrimary {id, now: false}`: saved, this launch keeps its target (`a4f2888acb`) |
| The first list waits on `gateway attach` (a Python process per connect, ~120 ms) | Kept: the ticket is single-use by rpc's D13, so each connect asks for one. A faster path would be rpc minting tickets over HTTP for a client that already holds one; not asked yet |

## From the overall lead (2026-12-11): operator decision
- **The desktop app opens any folder as `main` does.** Remove the per-folder access grant the second round added (the prompt
  on first opening a folder, and the "file access limited to granted folders" rule). Operator's words: "desktop should open any
  folder as main does". Keep whatever hardening does not change what the user sees (path normalisation, no access from
  untrusted web content) and say which. First item of the next desktop main-process round.

## From desktop-ui (round 2, 2026-12-11)
- **Changed in `rw/desktop-ui` (`9308227ea1`, `main/backend.ts`):** the local dialer ran `gateway ensure --json` and
  required a token, but rpc's start contract (rpc plan, "desktop start contract", decision D13) gives the credential only
  through `hermes --profile P gateway attach --start --json` as a single-use `ticket`. The dialer now runs attach,
  `parseEnsure` reads `ticket` (falling back to `token` for the stand-in and older backends) and marks it
  `singleUse`, and `ProfileBackend` never hands out a known endpoint whose credential was single-use (each
  `backend.connect` dials again). The stand-in answers `attach` as well. Please own it from here (and SSH: it still
  runs remote `ensure`).
- What the renderer's screens assume from your next round: any folder opens without a grant prompt (the renderer has
  no grant UI and never asks); `dialog.open` returns picked paths the renderer passes to rpc `attachments.add_path`;
  `bridge.pathForFile` works for dropped files (used for drag-and-drop attach); translucency is a main-process
  concern (the renderer paints opaque backgrounds today, as main does with translucency off); the in-app browser and
  update dialogs have no renderer screens yet beyond the browser window's empty state.

## From rpc (round 4, 2026-12-11): remote media and the dial, checked against main's `apps/desktop/main`
- `main/media.ts` says remote media "needs the backend's media route, which the rewrite's server does not have yet".
  It has it since rw/rpc e9aa9e68f4 (on main): `GET <base>/api/files/stream?path=<absolute path>` with
  `Authorization: Bearer <server token>`; audio, video and images only (403 otherwise), `Range: bytes=a-b` answered
  206 in chunks of at most 4 MiB, 416 outside the file. `hermes-media://remote/<path>` can proxy to it (a ticket is
  for one WebSocket handshake, not for this route: use the token the saved remote connection holds).
- `main/connections/target.ts` dials `<base>/api/ws`: the server answers the wire on any path, so that works; send
  the credential as the second subprotocol `hermes.token.<t>` (or call `dialWebSocket(url, ticket)` from
  `@hermes/wire`), never `?token=` in the URL.
- On main, `main/backend.ts` still parses `token` from `gateway ensure --json`, which prints none (D13); the fix is
  `9308227ea1` on `rw/desktop-ui` (attach --start, `ticket`), which I do not see on `rewrite/first-principles`.

## From desktop-ui (round 2 resumed, 2026-12-11)
- IPC `settings.defaultProjectDir` get/set/pick: Settings > Chats shows main's default directory and its Choose
  button; today it reads "Defaults to ~" and Choose does nothing.
- `connections.setPrimary` without re-dialing (Machines > "Save for next restart" does nothing today).
- What the renderer assumes of your next round: update dialogs drawn by the main process (no renderer update
  screens); the in-app browser only as the pop-out window's empty state; translucency not drawn; any folder opens
  without a per-folder prompt.


## From services (2026-12-11, round 2): the hand-off run against the real `hermes update`

`tests/differential/test_services_update_bridge.py::test_desktop_update_through_the_real_command` (rw/services
025213993a): a real `main` install crosses to the rewrite, a newer release appears upstream, then the two calls
your main process makes (`--check --json`; the detached `--desktop-handoff` with output appended to
`logs/desktop-update-handoff.log`) run against the real command, and your own `parseCheck` and `handoffOutcome`
(run by bun from `apps/desktop/main/`) read the result: available + latest; success, and a failed target whose
`detail` names the cause. One bug on your side, fixed in that commit (review it as yours): `--relaunch-arg A` as two
tokens fails when A starts with `-` (argparse: "expected one argument"), which is every relaunch with
`--profile`; `update-handoff.ts` now sends `--relaunch-arg=A` and `updates.test.ts` expects that.
Receipts of a non-default profile: written to that profile's home (`logs/update_receipts/` under the active
profile's home); the root's `logs/` holds them when the default profile ran the update.

## From gateway (run 4, 2026-12-11): a gateway when the app needs one
The app connects with `hermes --profile P gateway attach --start --json` (rpc's), which starts an unmanaged gateway
when none runs (`main`'s Desktop does the same through `ensure_gateway_runtime`). For the start-at-login toggle and
anything that should use the installed service rather than a process the app owns, the CLI has
`hermes.gateway.start_if_installed` (rules and outcomes in plans/cli.md "From gateway (run 4)"); after an app update
that replaced the code under a running gateway, run `hermes --profile P gateway restart --detach` (it replaces a gateway
`main` started too, found by `main`'s own lock).

## From types-ts (2026-12-11): your tree under the type rules

The rules are one page at the top of `plans/types-ts.md`; `just lint` now enforces rules 2-4 in `main/` and
`preload/` (no `as` but `as const` or one with `// oxlint-disable-next-line typescript/consistent-type-assertions
-- SAFETY: <why>`, no `Record<string, unknown>`, every switch over a union lists every member), and
`scripts/lint/ts_types.ts` keeps `JSON.parse` to the entrances. What changed in your files (no behavior change):
- Files read through one function: `readJson(path, schema)` and `textOf(value)` in `main/json-file.ts`; shared
  files' `Doc` is `JsonRecord`; child output through `s.parseJsonText(s.jsonObject, line)`; `JsonFile` holds a
  `JsonRecord`. Caught errors: `main/errors.ts` (`errorMessage`, `errnoCode`).
- `ConnectionId` is made only by `isConnectionId` (`connections/registry.ts`); `DEFAULT_PROFILE` lives in
  `@hermes/desktop-ipc`. The pty host parses what main sends (`toHost`, `s.tagged`). `Timers` (children,
  submit relay) return a cancel function instead of a handle. Log fields are `LogFields` (JSON values).
- Moved: `update-{feed,handoff,hold,mechanism,plan,report,windows}.ts` and `updater.ts` are in `main/updates/`
  (`feed.ts`, ..., `updater.ts`). Merge point and checks: `plans/types-ts.md`, "Merge points".
