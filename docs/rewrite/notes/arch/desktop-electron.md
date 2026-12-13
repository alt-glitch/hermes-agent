# desktop-electron: survey of the old Electron main process, preload, shared package, build and E2E

Tree: `/home/dev/workspaces/_refs/hermes-baseline` @ 770108ef16. Paths are relative to `apps/desktop/electron/` unless they start with `apps/`, `hermes_cli/`, `scripts/`, `tests/` or `.github/`. Three slices came from sub-surveys run for this report (updater, build/E2E, `apps/shared`); their claims are marked "(updater survey)", "(build survey)" and "(shared survey)".

## 1. Purpose

- A native shell around the React renderer (`apps/desktop/src`). It attaches to or starts the local Python gateway, or dials a remote, SSH or Hermes Cloud gateway, and gives the renderer one backend per profile or connection.
- It owns OS integration: windows (chat, session, HUD, quick entry, pet overlay, popouts), menus, tray, global shortcuts, deep links, notifications, file and clipboard access, git and PTY helpers, spellcheck, zoom, keep-awake and translucency.
- It installs and updates itself (first-run bootstrap, a self-updater per platform and channel) and recovers from GPU and sandbox crash loops.
- The renderer is a `file://` page with no Node, so it reaches everything above through about 260 IPC channels; this process is the trusted side of every one.

## 2. User-facing contracts (must stay 1-to-1)

**Renderer bridge `window.hermesDesktop`** (`preload.ts:33-848`; hand-written type in `apps/desktop/src/global.d.ts:41`, 2,055 lines). Counts are distinct channel names from `rg "ipcRenderer\.(invoke|send|sendSync|on)\('hermes:"`:
- **Renderer→main: 261 channels.** 219 `invoke`, 36 `send`, and 5 `sendSync` pre-paint facts (`hermes:translucency:support`, `hermes:hud:windowing`, `hermes:feature-flags`, `hermes:skin:local`, `hermes:ui-preferences:snapshot`; `preload.ts:17-31`).
- **Main→renderer: 52 `on` pushes** plus the templated `hermes:terminal:${id}:data|exit` (`preload.ts:594,601`). Pushes are sent from 95 sites in 20 files, through 17 hand-rolled `BrowserWindow.getAllWindows()` loops in 10 files.
- **Shared names:** `window:relay`, `pet-overlay:state|control` and `quick-entry:state` are both send and on; `quick-entry:submit` is both invoke and on.
- **Groups (channel count):** git 21, hud 16, updates 10, fs 10, connections 10, user-device 9, quick-entry 8, profile 8, window 7, pet-overlay 7, connection-config 7, cloud 7, terminal 6, screenshot 6, bootstrap 6, pluginFiles 5, connection 5, cloud-signin 5, ui-preferences 4, profile-backend 4, plugin 4, logs 4, hud-modifier 4, context-menu 4. About 80 more groups have 1-3 channels each: zoom, wake-indicator, update-hold, uninstall, setting, preview-*, prepared-submissions, minimize-to-tray, mcp-oauth, gateway-service, desktop-metrics, vscode-theme, presence, power, notify, file/clipboard one-offs.
- **Naming is mixed:** `hermes:readFileText`, `hermes:fs:readDir`, `hermes:context-menu:edit`.
- **Bridge members that are not IPC:** `getPathForFile` (webUtils), `zoom.factor` (webFrame), `windowControls.custom`.
- **Typed contract: none, end to end.**
  - `tsconfig.electron.json` sets `noImplicitAny:false`, so every preload parameter is `any`.
  - The preload object is not checked against `global.d.ts`. Only `hudModifier` and `gatewayService` use `satisfies` (`preload.ts:212,462`), which covers 7 channels.
  - Main handlers take `unknown` or `any` (88 `any` in `main.ts`, 276 in the other sources).
  - `global.d.ts` imports about 16 types from `electron/*`, so those sub-APIs are typed on the renderer side only.
  - The only tagged reply envelope is `unwrapCloudSignInIpc` (`apps/shared/src/cloud-signin-ipc.ts`), used by getConnection[For], getGatewayWsUrl[For] and api.
  - Sender checks are ad hoc: `senderFrame` is checked in only 5 files (`command-screenshot.ts`, `hud-modifier.ts`, `stream-work-clock.ts`, `prepared-submissions.ts`, `main.ts:15778`).
- **Where handlers are registered:** `main.ts` 115; about 150 more across 36 files (git-ipc 21, hud-ipc 13, fs-ipc 13, user-device/ipc 8, pet-overlay-ipc 7, hermes-cloud-runtime 7, terminal-ipc 6, …). Some use injected `ipc`/`deps.ipcMain` or name prefixes (`hermes:screenshot:${name}`, `command-screenshot.ts:166`), so grepping for `ipcMain.handle('` misses them.

**Backend wire contracts (the Python side owns these schemas):**
- **`hermes [--profile P] gateway ensure --json`** (`main.ts:11170-11182`, `local-gateway.ts:16-60`).
  - Verdict fields: `state`, `reason_code`, `detail`, `client_code_sha`.
  - `endpoint{api_origin, runtime_protocol:1, instance_id, profile_id, capabilities⊇'session-authority-v1', code_sha, control_home}` (`local-gateway.ts:192-200,238-282`).
  - `reason_code 'restart_wait'` (`:207`).
  - Client deadline is 60 s plus 15 s grace (`:11-12`).
- **POSIX ticket mint** over the control socket: `{protocol:1,id:1,verb:'session-ticket',params:{profile_id,instance_id,purpose,scope?}}` (`local-gateway.ts:737-797`). Windows uses a resident Python helper over stdio instead (`local-gateway-python.ts:17-50`).
- **WebSocket:** `${api_origin→ws}/api/ws?native_dial=unminted` (`local-gateway.ts:282`).
- **REST:** proxied through `hermes:api` (`main.ts:15359`) with native-grant headers (`local-gateway.ts:622`).
- **Gateway JSON-RPC types** come from `apps/shared` (below).

**Process and launch:**
- **argv:**
  - `--profile <name>` is persisted to `active-profile.json` before boot (`main.ts:16939`).
  - `--close-preview` (`main-window-lifecycle.ts:62`).
  - `--hermes-sandbox-probe` exits 0 before any window opens (`entry.ts:26`).
  - `--local` / `--fresh-install` reach the renderer via `hermes:feature-flags`.
  - Relaunch flags: `--no-sandbox`, `--disable-gpu`, `--use-angle=swiftshader`.
- **Deep links:** scheme `hermes`; dev uses `hermes-dev` and also accepts `hermes` (`main.ts:16780`). Payload is `{kind:host, name:path, params:query}`.
  - Main handles `launch` (`deep-link-protocol.ts:33`), `close-preview` (`main.ts:16844`) and `copilot-key` (only `start` is kept; `:16833`).
  - Every other kind is queued until `hermes:deep-link-ready`, then pushed as `hermes:deep-link` (`:16868-16907`).
  - Delivery paths: macOS `open-url`, second-instance argv, cold-start argv.
  - `HERMES_DESKTOP_SKIP_PROTOCOL_REGISTRATION=1` skips OS registration.
- **Single instance:** `requestSingleInstanceLock` plus a Linux stale-SingletonLock zombie break (`singleton-lock.ts`, `bundle-launch-handoff.ts:198-257`). A second launch focuses or recreates the main window and never exits silently (#130810, `main-window-lifecycle.ts:56`).
- **Env vars:** 38 distinct `HERMES_*` are read (`rg -o "env\.HERMES_[A-Z0-9_]+"`).
  - Load-bearing: `HERMES_HOME`, `HERMES_DATA_DIR_SUFFIX`, and `HERMES_DESKTOP_` + `DEV_SERVER`, `IS_PACKAGED`, `USER_DATA_DIR`, `HERMES_ROOT`, `HERMES`, `PYTHON`, `REMOTE_URL`, `REMOTE_TOKEN`, `IGNORE_EXISTING`, `ISOLATED_BACKEND`, `DISABLE_GPU`, `PASSWORD_STORE`, `RENDERER_ACCESSIBILITY`, `CDP_PORT`, `SKIP_QUIT_CONFIRM`, `SKIP_PROTOCOL_REGISTRATION`, `TMPDIR`, `CWD`, `TERMINAL`, `SHELL`, `WEB_DIST`, `APP_NAME`.
  - Dead or test-only: `BOOT_FAKE*` (§7.4), `PORT_ANNOUNCE_TIMEOUT_MS` (§7.8).
- **`config.yaml` keys** that Electron reads itself, with a hand-rolled line parser rather than a YAML library (`renderer-heap-flags.ts:26-36`; called from `entry.ts:44` and `main.ts:1259-1282`): `desktop.electron_flags`, `desktop.renderer_max_old_space_mb`, `desktop.renderer_accessibility`, `desktop.ssh_path`, `desktop.ssh_connect_timeout`, `desktop.ssh_forward_timeout`. The `hermes desktop` launcher bridges `desktop.password_store` and `desktop.ozone_platform_hint` through env.

**On-disk state.** userData is "Hermes" for stable builds (`electron-builder.config.cjs:136-142`).
- **About 30 single-preference JSON files in userData:** active-profile, connection (v1 routes, 0600), desktop-installation, updates, window-state, zoom-state, hud-state, quick-entry, keep-awake, minimize-to-tray, native-theme, translucency, disable-f12, data-url-read-max, project-dir, secure-token-storage, screenshot, hud-modifier, user-device, preview-signins, favicon-cache, `prepared-submissions-<sha>`, pending-update-relaunch, update-metric-pending, renderer-crash-pending, backend-ownership, managed-ssh-update-recovery, mac-applications-guard, source-migration-guard, hermes-cloud-agents.
- **Crash-ladder markers:** windows-sandbox-fallback, windows-gpu-stack-cookie-fallback, linux-gpu-fallback, nvidia-egl-fallback.
- **Machine root (beside the root Hermes home), shared with Python twins:**
  - `ui-preferences.json` (`{version:1,generation,revision,values}`, `ui-preferences.ts:1-16`).
  - `gateway-connections.json` (the v2 registry plus `revision/importedFrom/importNotices`).
  - `gateway-connection-tokens.json` (`gateway-connections-store.ts:1-40`).
  - All three use a `<file>.lock` mkdir lock, temp+rename writes, and keep a `.corrupt-<ms>` copy of an unreadable file.
- **`HERMES_HOME`:**
  - `logs/desktop.log`, rotated (`main.ts:1340`).
  - `hermes-agent/` (the active install) and `hermes-agent/.hermes-bootstrap-complete` (schema 1, `main.ts:1311`).
  - `logs/update_receipts/latest.json`, read only.

**Visible behaviour:**
- Main window title is `Hermes`.
- Menus (`main.ts:6183-6321`):
  - App: About, Check for Updates….
  - File: New Window, Open Folder…, Close.
  - Edit: the standard roles plus Paste and Match Style.
  - View: renderer-routed Reload, Force Reload, Toggle Developer Tools (Alt+Cmd+I / Ctrl+Shift+I), Actual Size/Zoom In/Zoom Out (CmdOrCtrl+0/+/-), Full Screen.
  - Help.
- A quit prompt appears when a turn is live (`main.ts:17231-17290`).
- Renderer error pages carry the hint `hermes desktop --force-build` (`main.ts:13116-13241`).
- Boot-progress phases the renderer keys on: `idle`, `backend.resolve`, `backend.runtime`, `runtime.external`, `backend.default-plugins`, `backend.starting`, `backend.remote`, `backend.ready`, `backend.error`, `backend.update-wait|update-held|update-restart`, `bootstrap.choice`.
- Boot-progress extra fields: `retryable`, `errorKind`, `isCloudBackendDown`, `statusCode`, `updateHold` (`main.ts:1963-1978,11336-11360`).

**Self-update contracts** (updater survey). The strategy comes only from the stamp's `updateMechanism` (`updater/index.ts:36-46`, `scripts/write-build-stamp.mjs:257-266`).
- **Mechanism by build:**
  - bootstrap → `self`; store → `microsoft-store`.
  - bundled → `app-installer` on win32, `electron-updater` on mac and linux.
  - light → `electron-updater` on mac, `external` elsewhere.
  - commit builds → `external`.
- **IPC:**
  - `hermes:updates:check({force})` → `UpdaterStatusWire`; `:apply` → `UpdaterApplyResultWire` (`updater/index.ts:51-99`).
  - `:channel:set` and `:prestage:get|set` → `{enabled,supported}`.
  - Pushes: `:status` (prestage patch) and `:progress {stage,message,percent,error,at}` (`main.ts:3347`).
  - `:metric:take|ack|pending`; `hermes:update-hold:recheck|quit|start-anyway{holdId,confirmed}`.
  - `hermes:version` (`bundleOutOfSync`, `bundleCommitsBehind`, `bundleSwapPending`, `installId`); `hermes:app:relaunch`.
  - Error codes the renderer matches: `check-failed`, `apply-failed`, `commit-build`, `retirement-blocked`.
- **Feeds** (`update-feed.cjs`, `app-updater.ts:32-37`):
  - mac `<R2>/releases/darwin/[light/]<ch>/<ch>-mac.yml`.
  - linux `releases/linux/<ch>/<ch>-linux[-arm64].yml`.
  - win `win32/[light/]<ch>/<ch>.appinstaller`.
  - channels `releases/channels/<ch>.json`.
  - Config keys: `updates.desktop_feed_base_url`, `updates.pre_update_backup`.
- **Helper CLIs:**
  - `scripts/desktop-update/posix.sh --install-root --channel|--branch --desktop-pid --no-gateway --handoff-run --relaunch-target --relaunch-cwd --sandbox-fallback`.
  - `windows.ps1 -InstallRoot -Channel|-Branch -DesktopPid -RelaunchExe -NoGateway -HandoffRun -MarkerOp`.
  - Header `# hermes-handoff-protocol: 2`.
  - Marker-helper words: `absent|reclaimed|held|busy|live <pid>|withdrawn|taken <pid>|foreign`.
  - `hermes_cli.source_check` flags (`updater/checkout-source.ts:44-56`).
- **Files shared with Python, Rust and shell writers:**
  - `HERMES_HOME/.hermes-update-in-progress` (marker v2 plus `.lock`; corpus `tests/fixtures/update_marker_corpus.json`).
  - `.hermes-update-result.json`.
  - `logs/update_receipts/{latest,latest-update}.json`.
  - `userData/updates.json {branch,backgroundPrestage}`.
  - `pending-update-relaunch.json`.
  - `<root>/apps/desktop/release/.close-holders-consent.json`.
- **Helper env:** `HERMES_INSTALL_ROOT`, `HERMES_UPDATE_STARTED_AT`, `HERMES_UPDATE_CORRELATION_ID` (`desk-<pid>-<b36>-<hex4>`), `HERMES_UPDATE_SYSTEM_PROXY`.

**`apps/shared` contracts** (shared survey):
- **Generated contract.** Generated from Pydantic (`tui_gateway/contracts/*.py`) by `scripts/gen_gateway_contracts.py`; drift is checked by `tests/tui_gateway/contracts/test_generated.py`. It has 268 methods, 59 canonical methods, 80 events and 20 server requests (`gateway-contract.generated.ts`), plus 10 client-local events (`gateway-events.ts:31-50`).
- **Codes and subprotocols:** WebSocket close 4513/4514; device codes 4403/4404/4500; subprotocols `hermes-gateway-v1` and `hermes-gateway-ticket.<t>`.
- **IPC envelope:** `{hermesIpc:'ok'|'cloud-signin'|'not-found'}`. The preload turns `cloud-signin` into a thrown `{__hermesCloudSignIn__, name:'CloudSignInRequired'}`.
- **SSH errors** are tagged `[ssh-gateway-attach:<kind>]` (8 kinds).
- **Profile id** pattern: `/^[a-z0-9][a-z0-9_-]{0,63}$/`.
- **Types only:** there is no runtime schema library, and requests are `request<T>(method: string)`, so the generated `RpcMethods` map goes unused (`json-rpc-channel.ts:459`, `json-rpc-gateway.ts:626`).

**Build and package contracts** (build survey):
- **appId:** `com.nousresearch.hermes`, `hermes-bundled`, `hermes-light`, each with an optional `-canary` or `-<sha7>` suffix.
- **Names:** Hermes / Hermes Agent / Hermes Light; DMG title "Hermes Agent Installer".
- **MSIX identities:** `NousResearch.HermesBundled[Canary|Commit<sha>]` and Store `NousResearchInc.HermesAgent[Canary]` (`scripts/msix-shared.mjs`).
- **Artifact names:** `[Store-]<Pascal>-<ver +→_>-<os>-<arch>.<ext>` (`electron-builder.config.cjs:120`).
- **`asar.unpack` must include `dist/**`.** `hermes_cli/main_desktop.py:39-45` reads `resources/app.asar.unpacked/dist`, and `e2e/core/packaged-smoke.spec.ts` asserts it (#121097).
- **Other paths `hermes_cli` reads:** `resources/install-stamp.json` (its `updateMechanism`), `resources/agent-payload`, `release/<plat>[-arch]-unpacked`.

## 3. Module map

**Size.** `apps/desktop/electron/` holds 875 files:
- 438 test files (`*.test.ts|mts`, 95,016 lines).
- 418 source files (103,659 lines).
- 9 native helpers (`native/*.m|cs|c|h|py`), 2 plists, 2 fixture JSON files.

Approximate clusters, by file-name glob (source/test lines):

| cluster | src | test | largest files |
|---|---|---|---|
| `main.ts` | 17,489 | 0 | the god file (below) |
| connections, remote, SSH, registry, routing | 19,400 | 22,341 | connection-registry 1,992, profile-session-routing 1,911, remote-lifecycle 1,864, ssh-connection 1,494, managed-ssh-update 1,329, connection-config 1,325 |
| self-update and install guards | 18,616 | 18,881 | updater/checkout 801, mac-applications-guard 914, linux-appimage-guard 881, update-marker 840 |
| local backend and bootstrap | 10,407 | 11,739 | bootstrap-runner 1,050, local-gateway 797 |
| Cloud and OAuth | 5,588 | 6,934 | cloud-agent-auth 601 |
| HUD, pet, quick entry, screenshot | 3,832 | 2,614 | quick-entry 501 |
| GPU/sandbox crash ladders | 2,844 | 3,270 | wired at `main.ts:822-1205,12898-13211` |
| rest (git 2.2k, fs/plugin files, preview/link, terminal, user-device, prefs, logs) | ~25k | ~29k | git-review-ops 1,021, hardening 881, preload 848 |

**Entry and hot startup path:**
1. **`entry.ts` (85 lines).** Restores the proxy env, answers `--hermes-sandbox-probe`, releases the packaged cwd, may relaunch under WSLg/Wayland, then runs `await import('./main')`.
2. **`main.ts` top level, all before `ready`:**
   - 301 static imports (lines 1-757).
   - Identity, the userData override, then the single-instance lock (`:744-757`).
   - Four crash ladders, each reading a marker and appending switches (`:822-1205`).
   - The CDP and password-store switches.
   - A synchronous `config.yaml` read (`:1259-1282`).
   - About 100 inline `ipcMain` registrations. These also run in a second instance before it exits (`:16929`).
3. **`app.whenReady`** (`:16966-17164`), in order:
   - Bundle guards (mac /Applications move, AppImage, stable bundle) and the post-update relaunch marker.
   - Login-shell PATH warmup, which spawns a shell.
   - System CA trust, secret migration, a legacy cookie purge.
   - Permissions, downloads, the `hermes-media` protocol, the embed referer, remote header rules.
   - Deep-link registration, preview guest preload, spellcheck, power listeners, keep-awake, tray, lag watchdog.
   - Profile-preference cleanup, the quick-entry shortcut, the screenshot and HUD-modifier taps, display listeners, managed-SSH recovery.
   - The application menu, then `createWindow`.
4. **`createWindow`** (`:12839-13266`). Builds the BrowserWindow and starts the backend in parallel with the renderer load (`:13257`).

**What `main.ts` holds.** About 35 concerns; line ranges are approximate.

| lines | concern | lines | concern |
|---|---|---|---|
| 1-757 | imports | 5310-5915 | images, preview targets, file watchers, readiness probes |
| 758-1300 | pre-ready switches, 4 crash ladders | 5915-6183 | window-state and power broadcasts |
| 1300-1430 | paths, log config, BOOT_FAKE | 6183-6671 | menu, DevTools/preview/zoom shortcuts, context menu, downloads, media permissions |
| 1430-1838 | translucency/theme/chrome, `hermes-media` | 6671-7547 | OAuth partitions/login windows, native tokens, gateway files, WS tickets |
| 1838-1984 | about 70 `let` and 21 Map/Set module globals | 7547-7985 | opt-in safeStorage, remote header rules |
| 1984-2372 | desktop.log, Chromium log, open-external | 7985-8591 | v1 `connection.json` and v2 registry I/O, profile prefs |
| 2372-2833 | boot progress, bootstrap snapshot, first-run gate, update hold | 8591-10990 | SSH, `resolveRemoteBackend`, `ensureBackend`/registry/pool, managed-SSH update, shutdown |
| 2833-3241 | python/git/gh/PATH discovery | 11045-11367 | `startHermes` |
| 3241-3337 | window/zoom persistence | 11380-12839 | session/browser/instance/pet/HUD/quick-entry windows |
| 3337-4380 | update check/apply, Windows kills, owned-backend reap | 12839-13266 | `createWindow`, crash hooks, error pages |
| 4380-4720 | bootstrap marker, renderer bundle choice, cwd | 13268-15420 | connection/roster/ws-url IPC, session interception, `hermes:api` |
| 4722-5058 | `resolveHermesBackend` (6 rungs), `ensureRuntime` | 15420-16770 | notifications, file IPC, active work, throttle, keep-awake, find, terminal, version, uninstall |
| 5063-5310 | `fetchJson`, multipart | 16770-17489 | deep links, lock, `whenReady`, quit |

`main.ts` has 1,173 commits since 2026-06-29; `electron/` took 399 commits in the last month.

**Dependency direction.**
- `main.ts` imports nearly everything. Most leaves are dependency-injected helpers.
- Some leaves import `electron` and register IPC themselves: `minimize-to-tray`, `ui-preferences`, `hud-ipc`, `terminal-ipc`, `user-device/ipc`.
- The renderer imports types from `electron/*` (`global.d.ts:5-17`).
- Main reaches `apps/shared/src/*` by relative path, because esbuild ignores tsconfig paths (`ui-preferences.ts:19`).

**Build, package, sign** (build survey):
- **Compilation.**
  - Renderer: Vite 8 with the React Compiler and `base:'./'`, output to `dist/`, loaded from `file://…/dist/index.html`.
  - Main and preloads: esbuild (`scripts/bundle-electron-main.mjs`). `entry.ts`→`dist/electron-main.mjs` (ESM, split); `preload.ts`→`dist/electron-preload.js` (CJS, sandboxed); `preview-guest-preload-entry.ts`→`dist/preview-guest-preload.js`.
  - Externals: electron, node-pty, get-windows, fs. Defines: `__HERMES_INSTALL_STAMP__`, `__HERMES_PRODUCT_IDENTITY__`.
  - tsc only type-checks.
  - Dev: Vite on port 5174 plus `HERMES_DESKTOP_DEV_SERVER=… electron .`.
- **Targets.** electron-builder 27.0.0-alpha.6, always `--publish never`; CI uploads to R2.
  - mac: dmg + zip, arm64 only, macOS ≥13; the zip is the update artifact.
  - win: MSIX only, min 10.0.22621; the msixbundle and appinstaller are built outside the builder.
  - linux: AppImage (deb/rpm only via `dist:linux`, and no release leg builds them).
- **extraResources:** `install-stamp.json`, `icon.ico`; `agent-payload` for bundled/store builds (Python, uv, Node, source); on win, `update-relaunch-waiter.ps1` and `stage-msix-update.ps1`.
- **Native code.**
  - node-pty 1.1.0 (prebuilds, or `@electron/rebuild` for the same OS) and get-windows 9.3.0.
  - Host-built helpers: mac `.m` (clang universal), win `.cs` (csc), linux X11 `.c`.
  - `before-build.mjs` returns false, so the builder never touches node_modules.
- **Hooks and signing.**
  - Hooks: `afterExtract` (rcedit); `afterPack` (payload digest, nested Chromium signing, PE sanitize, batch sign); mac `afterSign` (`notarize.mjs`) and DMG notarization.
  - mac signing: custom `scripts/mac-sign.mjs`, hardened runtime, `entitlements.mac*.plist`.
  - win signing: Azure Trusted Signing when `AZURE_SIGN_ENDPOINT`/`AZURE_CLIENT_ID` are set. The Store MSIX ships unsigned.
  - No Electron fuses. In-memory monkey-patches of electron-builder.
- **pnpm.**
  - Node ≥26 and pnpm ^12, pinned through `pm/lock.json` and enforced by the root `preinstall`.
  - `strictDepBuilds` plus `allowBuilds` (esbuild, node-pty, electron-winstaller, fsevents, lefthook); `sideEffectsCache:false`.
  - 14-day `minimumReleaseAge` (electron@44.10.2 exempt); 19 overrides; no hoisting needed.
- **Variants** (`product-identity.cjs`): source, bundled, store, light (light has no release leg), each with a canary or commit suffix.

**E2E** (build survey). Every suite launches Playwright `_electron.launch` on the pm-prepared binary.
- **`e2e/core`.** 99 specs, 31k lines; required in CI on 3 xvfb shards.
  - Runs against a real `hermes serve`, a temp HOME/HERMES_HOME and a scripted loopback LLM, with a transcript oracle and a /proc orphan census.
  - Launch env: `HERMES_DESKTOP_HERMES_ROOT`, `_USER_DATA_DIR`, `_IGNORE_EXISTING`, `_SKIP_QUIT_CONFIRM`, `_SKIP_PROTOCOL_REGISTRATION`, `CDP_PORT=off`.
  - 32 specs exercise Electron: transcript, reconnect, quit census, onboarding, remote topology, local-gateway attach, and a packaged smoke test on `release/linux-unpacked`. The other 66 `webapp-*` specs drive a browser.
- **`e2e/update`.** 5 specs: a real install, then "Update now". Runs only when the change classifier flags update code.
- **Root `e2e/*.spec.ts`.** Not run by anything (§7.4).

## 4. State and lifecycles

**Owners.**
- **`main.ts` module globals** (`rg -o "^let \w+" main.ts`): `mainWindow`, `hudWindow`, `petOverlayWindow`, `quickEntryWindow`, `bootProgressState`, `bootstrapState`, 3 failure latches, the quit flags, the deep-link queue.
- **Factories:** `backendConnectionState`, `localBackendLifecycle`, `backendPool` (scope → `{connectionPromise, remoteBaseUrl}`), `sshConnections`, `remoteLiveness`, `backendDialClaims`, `windowConnectionRoutes`, `activeWorkByWebContents`, and the chat/browser/session/instance window sets.
- **Other writers:**
  - Python: `hermes_cli/ui_preferences.py` and `hermes_cli/gateway_connections*.py` write the same files under the same lock; `hermes_cli/update_receipt.py` and `pm/receipt.py` write receipts.
  - The `hermes desktop` launcher (`hermes_cli/main_desktop.py`) sets env and argv and builds the app.

**State machines.** All implicit; none is a typed machine.
1. **Primary boot** (`startHermes`, `main.ts:11045-11367`).
   - Flow: idle → attempt(gen N) → {remote resolve | runtime resolve → bootstrap? → plugin preflight → `gateway ensure`} → ready | failed.
   - Only the lock holder may start (`:11050`).
   - Three latches short-circuit retries: `bootstrapFailure`, `backendStartFailure`, `remoteReauthFailure` (`:11041`). They are cleared only by reset, repair, apply-config or sign-in.
   - Generation is checked after every await (`backend-connection-state.ts:92`), and `waitForUpdateToFinish` excludes a concurrent update.
   - Local failures latch. Remote failures do not, except host-key-changed, SSH auth failure and a dead SSH client (`:11300-11334`).
   - The renderer joins the shared promise through `hermes:connection`.
2. **Local gateway attach.** Electron never owns the gateway (9c40ddcfc2).
   - `gateway ensure` attaches to a detached owner or starts one.
   - A stale code SHA triggers one owner restart, then re-ensure (`local-gateway.ts:238-282`).
   - A dead control socket counts as stale: the descriptor is forgotten once and ensure runs again (`:286`).
3. **Pool backends** (`dialPoolBackend`, `main.ts:10741-10812`).
   - Keyed by scope.
   - `assertPoolEntryStillOwned` after each await; a profile-deletion gate; a wait for update clearance.
4. **Remote, SSH and Cloud.**
   - Liveness: 3 failures within 60 s marks the remote dead (`remote-liveness.ts:23-27`); resume triggers revalidation (`:654`).
   - SSH: coordinator → ControlMaster → remote serve or attach → forward → teardown. The coordinator is sealed at quit (`main.ts:17392`).
   - The managed-SSH update journal is resumed on ready (`:17137`).
5. **Main window.**
   - Created hidden, then revealed on first paint. Reveal clears the crash markers and arms the silent-GPU check.
   - Close: either the tray absorbs it (that handler is registered first) or the active-work guard runs; on non-mac, closing quits.
   - `closed` nulls `mainWindow` and resets deep-link readiness. `activate` recreates or activates the window (`:17152`).
   - Renderer crash or load failure: a bounded reload budget, then an error page or a `--no-sandbox`/`--disable-gpu` relaunch (`:13065-13211`).
6. **Quit.** Spread over 9 flags: `appQuitting`, `quitInProgress`, `isQuittingForHandoff`, `quitPromptOpen`, `quitConfirmedWithActiveWork`, `managedUpdateQuitWait`, `managedUpdateQuitWaitDone`, `petOverlayClosing`, `backendShutdown`/`quitTeardown`.
   - `before-quit` can prevent quitting up to 3 times (active-work prompt, managed-update wait, teardown wait), each re-entering `app.quit()` (`:17340-17477`).
   - `appQuitting` is also set by a non-mac primary close (`:13039`) and cleared when a quit is held (`:17345`).
7. **Deep links.** Not ready: queue one link (the last one wins). Ready: deliver. Closing the main window resets to not ready (`:16783-16907,13052`).
8. **Crash ladders.** Four parallel machines: Windows sandbox, Windows stack-cookie, Linux GPU, NVIDIA EGL.
   - States: clean → booting → fallback (sticky, per app version) → re-probe after an update.
   - Events: `child-process-gone`, renderer crash loop, reveal, clean quit.
   - Rule: "one event must not schedule two relaunches" (`:1149`).
9. **Tray** (`minimize-to-tray.ts`). States: enabled/available. On Linux, available needs a live StatusNotifierWatcher (`tray-host.ts`). Dock visibility is synced.
10. **Single instance.** primary | secondary-exit | secondary-bundle-handoff (`bundle-launch-handoff.ts:198-257`).
11. **Self-update** (updater survey).
    - Five latches, not one machine: `UpdateOperation.applying` (`updater/operation.ts:24`), `updateInFlight` (`main.ts:3380`), `ChannelStrategy.busy`/`selection` (`channel-strategy.ts:30-42`), per-strategy `applying|prepared|preparing`, and `isQuittingForHandoff`.
    - The boot gate folds these into `marker|update-in-flight|handoff|null` and waits up to 20 min (`update-gate.ts:40-77`). Hold verdict: `held|busy|live|error`. Prestage: `idle|staging|ready|failed`.
    - mac: `MacUpdater`, subclassed for the canary floor (`mac-client.ts:17-61`).
    - AppImage: `AppImageUpdater` subclass that moves the new file in before deleting the old one and relaunches after exit (8f4a2917b4).
    - MSIX, App Installer and Store: hand-written, via payload Python winrt plus PowerShell waiters.
    - Checkouts hand off to `posix.sh`/`windows.ps1` and quit.

**Implicit invariants not enforced in one place:**
- Every await in a boot or dial re-checks its generation: about 30 hand-placed `assertCurrentAttempt`/`assertPoolEntryStillOwned`/`profileDeletionGate.assertCanStart` calls (`main.ts:10741-10812,11184-11248`).
- A renderer wait outlasts the main work inside it: `POOLED_REMOTE_DISPATCH_BUDGET_MS=17_000` (`remote-liveness.ts:21`) vs `RECONNECT_ATTEMPT_TIMEOUT_MS=20_000` (`src/lib/with-timeout.ts:20`). This pair is kept by a comment only; two other budgets do live in `apps/shared/src/desktop-wait-budgets.ts`.
- Only the lock holder writes markers or spawns: 6 separate `isPrimaryInstance` checks (`main.ts:844,979,1083,1285,11050,16929`).
- The tray close handler must be registered before the active-work guard (`main.ts:17303-17308`).
- Lists mirrored by comment: the profile-id grammar vs Python `_PROFILE_ID_RE` (`main.ts:1330`); the credential deny list (`hardening.ts:40-60`) vs `hermes_cli/home_data_layout.py`.

## 5. Bloat map (ranked by lines saved)

Every estimate keeps all §2 contracts. Where tests are named, the matching `*.test.ts` files go too.

1. **Tests that pin the god file's glue: about 60k of 95k.** Mostly DI unit tests of helpers that exist only because `main.ts` could not be tested, plus 4-6k of change-detector script tests (build survey). Replace them with behaviour tests on typed modules plus `e2e/core`. Scale is a guess based on the §3 clusters.
2. **`apps/shared/src/gateway-contract.openrpc.json`: 55.8k.** No runtime reader; only 4 desktop tests parse it (shared survey).
3. **Unrun E2E and dev scripts: about 21k.** Root `e2e/*.spec.ts` 11.0k (§7.4), `scripts/perf` 4.7k, 16 `diag-*.mjs` 1.8k, `run-short-session-hang-repro.mjs` 1.7k, other uncalled scripts about 2k. The 66 `webapp-*` specs (about 20k) move to a browser lane rather than being deleted.
4. **Self-update and install guards: about 12k of 18.6k** (updater survey; target about 7k).
   - The install guards are a second "replace the installed copy" engine (about 2.5k), e.g. `mac-applications-guard.ts` is 914 lines around stock `app.moveToApplicationsFolder` (`:661`).
   - Protocol-1, Tauri and pre-script checkout compatibility: about 1.2k.
   - The marker judge is reimplemented 7 times, including Python and PowerShell embedded in `remote-update-marker-programs.ts`: about 500 lines of TS.
   - `mac.ts` and `appimage.ts` run in parallel: about 250.
   - Five separate "in progress" latches.
   - Uninstall-only process killers filed under update (`main.ts:3641-3800,4126-4230`): about 450 to move.
5. **SSH remote lifecycle duplicated in TS and Python: about 5-6k TS plus about 8k tests** (§6.1). Keep only an ssh tunnel/dial client (about 800); drop `remote-lifecycle.ts`, `windows-remote-lifecycle.ts`, most of `ssh-connection.ts` and `managed-ssh-update.ts`.
6. **v1 `connection.json` routing next to the v2 registry: about 2.5k.** Covers the `connection-config.ts` sanitize/override helpers, `main.ts:7985-8591`, the 4-source precedence in `desktop-remote-route.ts`, `forgetDesktopGlobalRouteIfRemoved`, `migrateActiveProfileIfMissing`, and the v1 importer. Replace with one migrator of about 150 lines.
7. **Vestigial owned-backend model: about 1.6k source plus about 2k tests.** `backend-ownership.ts` 355, `backend-claim.ts` 124, `backend-child.ts` 145, `close-stop-kill.ts` 125, the process halves of `backend-connection-state.ts`/`local-backend-lifecycle.ts` (about 150), `main.ts:3862-4113` (about 250), `windowsCloseStopOwnedBackends`. Proof in §7.1. Keep a one-release orphan reaper.
8. **Hand-copied bridge: about 2.3k.** `preload.ts` (848) plus `global.d.ts` (2,055) collapse into one typed channel table (about 600) that both derive from.
9. **Four crash ladders: about 1.5k of 2.8k.**
   - Modules: `windows-sandbox-fallback` 429, `windows-stack-cookie-fallback` 322, `linux-gpu-fallback` 464, `linux-nvidia-egl-fallback` 343, `linux-nvidia-egl-recovery` 128. Each has its own marker and its own decide/after-boot/fallback logic.
   - `main.ts` repeats the same "set 3 flags, write marker, log, relaunch, exit" block 6 times (`1092-1124`, `1154-1177`, `1180-1203`, `13088-13113`, `13146-13164`, `936-940`).
   - Replace with one remedy table and one marker.
10. **About 30 single-preference JSON files, each with its own read/write: about 1k.** For example `main.ts:1444-1466,3262-3335,12115-12175,12638-12656,15433-15445,16055`, plus 4 atomic-write copies (`main.ts:3254`, `prestage-controller.ts:35`, `mac-applications-guard.ts:185`, `source-migration-guard.ts:221`). Replace with one schema'd device-preferences store.
11. **`main.ts` wiring: about 1.5k.** 757 lines of imports, about 100 inline registrations, 17 copied broadcast loops, and 8 near-identical `send*` helpers (`main.ts:5941-6163`).
12. **Hand-written wire types and a duplicate translator: about 2k** (shared survey).
    - `gateway-types.ts` (684) and `billing-types.ts` (367) re-declare types the generator already produces.
    - `apps/desktop/src/api/canonical-protocol.ts` (808) duplicates `gateway-canonical.ts`.
    - The legacy `client.capabilities` and `session.events.since` paths go with them.
13. **Build glue: about 10k** (build survey). 13.4k of non-test `scripts/` plus about 9.8k in root `scripts/bundles` and `scripts/build` could come down to about 3k.
14. **Small dead items: about 600.**
    - `backend-ready.ts` waiters, about 320 lines (only the regex at `:12` is used, by `remote-lifecycle.ts:29`).
    - `backend-discovery.ts`, 108 lines: no importer, listed only in `tsconfig.e2e.json:9` (pool era, fad246a910).
    - `update-api-proxy.ts`: imported only by its test.
    - The `hermes:sync-status` and `hermes:hud:native-drag` handlers, `checkAppInstallerUpdate`, and the BOOT_FAKE branches (`main.ts:1369-1376,11081-11087`).

## 6. Conflicts

1. **SSH remote lifecycle exists in two languages.** TS has `remote-lifecycle.ts` 1,864, `windows-remote-lifecycle.ts` 1,005, `ssh-connection.ts` 1,494, `ssh-gateway-attach.ts` 654, `managed-ssh-update.ts` 1,329. Python has `hermes_cli/gateway_connections_ssh*.py`, about 1.85k lines, whose docstring calls itself a "server-side port of `apps/desktop/electron/remote-lifecycle.ts`" (`gateway_connections_ssh_remote.py:1-5`). Both implement the serve lockfile schema v2, the ownership proof and the marker mutex.
2. **Two writers in two languages for one file each.**
   - `gateway-connections-store.ts` (1,043) and `hermes_cli/gateway_connections*.py` (about 2.7k) both write `gateway-connections.json` and the tokens file.
   - `ui-preferences.ts` (387) and `hermes_cli/ui_preferences.py` (339) both write `ui-preferences.json`.
   - Same mkdir lock on both sides; each side polls for the other's changes.
3. **Four sources of truth for "which backend serves profile P".** `DesktopRemoteRoute.source` is `'env'|'profile'|'registry'|'settings'` (`desktop-remote-route.ts:11`), and plugin profile backends add a fifth (`main.ts:9730`). `startHermes` re-reads the registry because "v1 mode=local winning the first read" can miss a registry primary (`main.ts:11203-11210`). `forgetDesktopGlobalRouteIfRemoved` exists only because v1 outranks v2 (`main.ts:8082`).
4. **The active profile is stored three times.** `active-profile.json`, `primaryProfilePin` (`main.ts:11119`), and the per-connection last-used profile (`desktop-profile.ts:122-127`). Python's own sticky `active_profile` is bypassed with `--profile` (`main.ts:1323-1328`).
5. **Desktop config arrives by two routes.** `config.yaml` `desktop.*` keys come through launcher env and through Electron's own config read (#77311, `main.ts:1248-1282`, `entry.ts:36-52`). Renderer accessibility needs a special merge of the two (`main.ts:1274-1279`).
6. **TS/Python mirrors kept in step by comment:** profile id, the credential deny list, endpoint validation (`local-gateway.ts:192`), restart-wait (`:207` vs `gateway/drain_control.py`).
7. **The bridge is declared twice, and the copies already disagree.** `getSyncStatus` is declared non-optional (`global.d.ts:844`) but not exposed (§7.2). `cloud.machines?` is declared (`global.d.ts:323`) but only the Webapp provides it.
8. **Two process-ownership models.** Desktop attaches to a gateway it does not own (9c40ddcfc2; `main.ts:11230`), yet quit and update still branch on the never-attached owned child (§7.1).
9. **Gateway typing is split.** JSON-RPC over WS is typed by `apps/shared`; REST through `hermes:api` is typed nowhere. Canonical translation is implemented twice and disagrees: `submission_id`→`input_id` in `apps/shared/src/gateway-canonical.ts:63-66`, kept as is in `apps/desktop/src/api/canonical-protocol.ts:220,699`. `BillingPaymentMethod` and 4 other names differ between generated and hand-written types, and the barrel's named export silently wins (shared survey).
10. **Update state** (updater survey). `userData/updates.json` has two unlocked writers (`prestage-controller.ts:117`, `source_check.py:556`). The install root has two sources (`resolveUpdateRoot` at `main.ts:3337` vs hard-wired `ACTIVE_HERMES_ROOT` at `:16687,4440`). The version has four sources, compared by four separate comparators.

## 7. Misaligned execution

1. **The owned backend process is never attached.**
   - `attachProcess`/`claimProcess` (`backend-connection-state.ts:98-125`) have no non-test caller (`rg "attachProcess|claimProcess" --glob '!*.test.*'` finds only the definition).
   - `newPoolEntry()` has no `process` field (`main.ts:10718`).
   - So `getProcess()`/`entry.process` are always null, and the code that reads them never fires: `quitStopsBackendWork` (`:17217-17220`), `processAttached` (`:17396`), `collectOwnedBackendChildren` (`:3862`), `releaseBackendLock` (`:4133-4180`).
   - `backendOwnership.claim` is never called, so `backend-ownership.json` is only reaped for records written by builds before 2026-09-08.
2. **Sync status never reaches the renderer.** Main handles `hermes:sync-status` (`main.ts:16466`) and the card calls `window.hermesDesktop?.getSyncStatus?.()` (`src/components/sync-status-card.tsx:34`), but the preload never exposes it, so the card always gets `undefined`. Commit cd3c8f3090 says "preload: getSyncStatus bridge", but its diff does not touch `preload.ts`. `global.d.ts:844` types the method as non-optional, which hides the gap.
3. **`hermes:hud:native-drag` (sync) is registered but never sent** (`hud-ipc.ts:41`). It was superseded by `hermes:hud:windowing` (d7202d64ef).
4. **The root Playwright suite never runs.** 42 specs (about 11k lines) have been unrun since 3fb4f802bd deleted `e2e-desktop.yml`. It is the only consumer of `HERMES_DESKTOP_BOOT_FAKE*`, which still gates live branches in `main.ts:1369-1376,11081-11087`.
5. **`HERMES_DESKTOP_TEST_MODE`** is set by `scripts/test-desktop.mjs:254` and read nowhere (build survey).
6. **The `prebuilder` pin check never runs in release**, because release calls `run-electron-builder.mjs` directly (build survey).
7. **`tsc --build tsconfig.electron.json`** in `dev:electron` emits declarations that nothing reads; esbuild does the real build.
8. **`HERMES_DESKTOP_PORT_ANNOUNCE_TIMEOUT_MS`** is honoured only by `backend-ready.ts:57-64`, whose waiters have no caller.
9. **A second instance runs the whole of `main.ts`'s top level.** That includes about 100 registrations and crash-ladder setup. `app.exit(0)` is called twice (`bundle-launch-handoff.ts:235,253`; `main.ts:16929-16931`). It is safe only because 6 `isPrimaryInstance` guards protect the marker writes.
10. **"Phase 1D/1E" comments are stale.** They say bootstrap events go "to desktop.log only … until 1E lands" (`main.ts:4871-4875,4936-4940`), but the overlay exists (`preload.ts:774`).
11. **Update `dirtyStrategy` is ignored.** The renderer sends it (`src/store/updates.ts:921`); the apply handler drops its payload (`main.ts:16331`; updater survey).
12. **The update UI expects values main never sends.**
    - Apply fields `guiSkew`, `manualRestart`, `backendUpdated`, `sandboxBlocked`, `guiUpdated` are handled at `src/store/updates.ts:950-964` and never set.
    - Progress stages `pull|pydeps|update|rebuild|done|guiSkew` (`global.d.ts:1176-1190`) are never emitted; main only emits `idle|prepare|fetch|restart|manual|error`.
    - These are leftovers of the removed in-app POSIX updater (`updater/checkout.ts:481-487`).
13. **Receipt path rules differ.** `readLatestSyncReceipt` reads `HERMES_HOME/logs/update_receipts` (`main.ts:16453`), so a profile home misses the root receipts Python writes. `receiptDirectory` climbs to the root (`update-stop-remedy.ts:30-35`).
14. **Update code that cannot act.** `checkAppInstallerUpdate` has no caller (`app-updater.ts:70`). `repairMacUpdaterHelper` needs an `updater` that is only non-null on Windows (`updater-process.ts:623,672`). Mechanism `'manual'` is never produced (`updater/index.ts:23`).
15. **The R2 range workaround is Linux-only.** `useMultipleRangeRequest:false` is set for Linux (`appimage-client.ts:222`) but not for mac `setFeedURL` (`mac-client.ts:127-130`). Whether mac delta downloads are affected is not verified.

## 8. Performance

Nothing was measured: running the app needs a display and a built bundle. The figures below are counted from code.

- **Module load.** esbuild produces one ESM entry with split chunks. All 301 static imports of `main.ts` evaluate before `ready`. Only 4 sites import lazily: the updater clients (`main.ts:3405-3407`), `bootstrap-runner` (`:4993`) and `vscode-marketplace` (`:16760`). Roughly 250 of 418 modules (60k+ lines) load eagerly. Lazy candidates: git, terminal, SSH, cloud, HUD, quick entry, uninstall, plugin install.
- **Sync I/O before the first window:**
  - About 6 crash-marker reads/writes (`main.ts:831-1205`).
  - `/proc/driver/nvidia/version` and `existsSync('/dev/dxg')`.
  - `config.yaml`, read twice (`entry.ts:44`, `main.ts:1263`).
  - On Windows after an aborted boot, `icacls /T` via `execFileSync` (`main.ts:1050-1059`).
  - In total, `main.ts` has 48 sync fs/exec call sites.
- **Child processes on the boot path:**
  1. Login-shell PATH probe (`shell-path.ts`, bounded; not on win32).
  2. `--version` probes for candidate CLIs and python discovery (`main.ts:2956`).
  3. Default-plugins preflight, `<python> -m hermes_cli.default_plugins ensure --json --timeout 120`, awaited on every local boot and fail-open (`default-plugins-preflight.ts:1-13`).
  4. `hermes gateway ensure --json`, a Python cold start bounded at 75 s.
  5. On Windows, a resident Python ticket helper.
  6. git/gh probes, cached (`main.ts:3125-3240`).
  7. On WSL, `fc-cache`.

  So cold boot runs 2-4 sequential Python interpreter starts. This is a guess at the dominant cost, not a measurement.
- **Hot paths.** Every REST call is an IPC hop into main, then a node http request (`main.ts:15359`). Each call evaluates `profileRouteOptions` (`:9741`) → `readDesktopConnectionConfig()`, which stats a file every time (`:7985-7997`; 30 call sites). The registry read stats `gateway-connections.json` every time (`gateway-connections-store.ts:734-842`; 44 call sites). The stores poll every 1.5 s, and the Chromium log watcher polls too.
- **Idle cost.** Process-wide timer-throttle disabling once cost about 20% CPU at idle and was removed (`main.ts:1210-1227`); throttling is now per-window (`stream-throttle.ts`). Running timers: the lag watchdog, presence, keep-awake, liveness probes, and 4 `powerMonitor` `resume` listeners (`hud-modifier.ts:151`, `remote-liveness.ts:654`, `main.ts:6091,6093`).

## 9. Proposed shape

**Goal.** Keep every §2 contract byte-for-byte: channel names and payloads, files, helper CLIs, identities, paths. Rebuild the internals on stock Electron mechanisms, with one owner per piece of state. The IPC boundary needs a runtime schema library; the repo has none today.

```ts
type ProfileId = string & { readonly __brand: 'ProfileId' }        // apps/shared profile-id grammar
type ConnectionId = string & { readonly __brand: 'ConnectionId' }
type BackendTarget =                                                  // replaces 4 route sources (§6.3)
  | { kind: 'local'; profile: ProfileId }
  | { kind: 'remote' | 'cloud'; id: ConnectionId; url: URL; auth: 'token' | 'oauth'; org?: string }
  | { kind: 'ssh'; id: ConnectionId; host: string; user?: string; port?: number; remoteProfile?: string }
  | { kind: 'plugin'; profile: ProfileId; plugin: string }
type GatewayDescriptor = { baseUrl: URL; wsUrl: URL; endpoint: GatewayEndpoint; profile: ProfileId }
type BootFailure = { kind: 'bootstrap' | 'local-start' | 'remote-transient' | 'reauth' | 'host-key-changed'
                         | 'ssh-auth' | 'ssh-client' | 'cloud-down'; message: string; statusCode?: number }
type Dial = { s: 'idle' } | { s: 'dialing'; gen: number } | { s: 'ready'; d: GatewayDescriptor }
          | { s: 'failed'; f: BootFailure; latched: boolean }          // latched derived from f.kind
type AppPhase = { s: 'booting' } | { s: 'running' } | { s: 'quit-held'; why: 'active-work' | 'managed-update' }
              | { s: 'tearing-down' } | { s: 'handoff'; to: 'updater' | 'uninstall' | 'relaunch' }
type WindowKind = 'main' | 'session' | 'instance' | 'browser' | 'hud' | 'quick-entry' | 'pet' | 'wake'
                | 'challenge' | 'oauth' | 'link-title'
type Channel = { kind: 'invoke' | 'send' | 'sync' | 'push'; req: Schema; res?: Schema; trust: 'app' | 'any' }
type LaunchRemedy = { signal: 'gpu-sandbox' | 'stack-cookie' | 'gpu-init' | 'nvidia-egl' | 'renderer-loop';
                      remedy: '--no-sandbox' | '--disable-gpu' | '--use-angle=swiftshader'; sticky: 'per-version' }
// UpdatePhase / Owner / Marker unions: see the updater survey design (one UpdateController, one broadcast).
```

**Modules** (name: job, rough lines):

App and IPC:
- `app/lifecycle.ts` (600): one `AppPhase` machine for the single-instance lock (keeping the stale-lock break), second-instance, open-url, activate, before-quit, window-all-closed and the deep-link queue. Replaces the 9 quit flags.
- `app/launch-recovery.ts` (700): one `LaunchRemedy` table and one marker, covering pre-ready switches, gone and crash-loop handlers, and clear-on-reveal. Replaces 4 ladders and 6 inline blocks.
- `ipc/contract.ts` (1,200): the channel table, 261 inbound and 54 push channels, names unchanged.
- `ipc/host.ts` (200): typed handle/on/push/broadcast, central `senderFrame` trust, schema parse on every input.
- `preload.ts` (150), generated from the table. `global.d.ts` becomes `type HermesDesktop = BridgeOf<typeof contract>`, which removes §6.7 and §7.2 by construction.

Windows and native:
- `windows/manager.ts` (2,500): a `WindowKind` registry with one `webPreferences` policy (sandbox, contextIsolation, no node), a navigation and open-handler policy, reveal on first paint, geometry persistence, and the renderer crash budget. HUD, quick entry and pet become kinds.
- `native/` (3,500): menu (300, the same items as §2), tray (350, keeping the Linux SNI check), shortcuts (200), notifications (250), permissions (200, one request/check handler pair), power/presence/keep-awake (500), theme/translucency/zoom (600), spellcheck and context menu (300), find-in-page (150), screenshot and HUD-modifier taps (650).

Backend:
- `backend/local.ts` (1,200): the same 6 resolution rungs (`main.ts:4722-4896`), ensure plus stale-owner restart, ticket mint, and plugin preflight. It never owns a process.
- `backend/bootstrap.ts` (900).
- `backend/boot-progress.ts` (250): a `BootFailure`-typed snapshot that keeps the same phase strings.

Connections:
- `connections/store.ts` (900): the registry, with v1 imported once.
- `connections/dial.ts` (1,800): one `Dial` per target scope; the generation guard in one place; liveness and resume handling; the 17 s/20 s budget moves into `desktop-wait-budgets`.
- `connections/ssh.ts` (1,500): tunnel and attach only. The remote serve lifecycle stays in Python.
- `connections/cloud-oauth.ts` (2,500).
- `api-proxy.ts` (700): routes from the in-memory store, with no stat per call.

Updater:
- `updater/` (about 7,000, from the updater survey).
  - electron-updater for mac and AppImage, using `autoDownload` and `quitAndInstall`.
  - Custom MSIX, App Installer and Store support.
  - The checkout hand-off, the marker gate and the channel resolver.
  - Guards reduced to `app.moveToApplicationsFolder` plus the AppImage/bundle hand-off.

Features and state:
- `features/` (7,000): git 2,000, fs/plugin files 1,500, terminal 500, preview/link/favicon 1,500, desktop plugins 900, user-device 900.
- `prefs.ts` (400): one schema'd store that writes the existing file names.
- `log.ts` (300).

**Target sizes:**

| area | old | new |
|---|---|---|
| Electron source | 103.7k | about 40k |
| `apps/shared` | 9.5k hand-written + 64k generated/JSON | about 3.5k + 8k generated |
| build scripts | 13.4k | about 3k |
| tests | 95k + 8.9k | about 25k behaviour tests, about 30 `e2e/core` Electron specs, a packaged smoke test per OS |

**What constrains the target:**
- The unchanged renderer fixes all 315 channel names and payloads, including `unwrapCloudSignInIpc` and the `[ssh-gateway-attach:<kind>]` tag.
- The Python-owned `gateway ensure`, control-socket and WebSocket ticket protocols.
- Update helper CLIs, marker and result files, and receipts.
- userData file names, plus machine-root store formats and lock protocol while the Python twins exist.
- appIds, MSIX identities, artifact names, and `app.asar.unpacked/dist`.
- `hermes://` kinds and the `--profile`/`--close-preview` flags.

**Biggest lever outside this slice.** Make the Python gateway the only owner of the saved-connection store and the SSH remote lifecycle, with Desktop as an API client. That deletes about 8k TS plus its tests and resolves §6.1-6.2. It is the lead's call, because it moves an offline local-file path behind the local gateway.
