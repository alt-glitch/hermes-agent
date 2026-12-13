# tui-web: the Ink TUI, the web dashboard, the JS toolchain, docs, locales

Baseline: `/home/dev/workspaces/_refs/hermes-baseline` @ 770108ef16. Paths below are relative to it.
Measurements were run on copies under `_refs/tmp/tui-web/` (pnpm 12.18 install, esbuild build, a Python
pty harness `_refs/tmp/tui-web/scripts/ptytime.py`). Wire protocol details (all 268 legacy and 59 canonical
methods, 80 events, framing) are in `notes/arch/persistence-rpc.md` §2.10. Desktop internals are in
`notes/arch/desktop-renderer.md`. This report covers only the client side of both.

## 1. Purpose

- `hermes --tui` opens a full-screen React/Ink terminal chat. It is a thin client: Python owns sessions,
  tools, model calls and most slash commands. The TUI renders the transcript, the composer, overlays
  (approval, clarify, model picker, sessions, agents, billing), and it runs about 68 slash commands locally.
- `hermes dashboard` serves `web/`, a React SPA for config, keys, sessions, skills, cron, channels, plugins and
  logs. Its Chat tab is the real TUI running in a server-side PTY, shown through xterm.js. The dashboard is
  deprecated (0bcab1caa6, 2026-12-03) in favour of the gateway Webapp (the desktop renderer) and Desktop.
- `apps/docs` is the Fumadocs/Next static docs site. `locales/` holds the Python and TUI translations.

## 2. User-facing contracts (must stay 1-to-1)

### 2.1 Launch (Python side, `hermes_cli/main_tui_launch.py`, 605 lines)
- Flags: `--tui`, `--native`/`--tui-native`, `--cli`, `--dev` (`hermes_cli/_parser.py:214-220`). Choosing the TUI:
  `--cli` wins, then `--tui`, then no TTY means classic, then `HERMES_TUI=1`, then config `display.interface: tui`.
  The default is classic (`main_tui_launch.py:581-605`).
- Unsupported pass-through flags exit 2 with "Unsupported --tui options" (`:342-350`). Ctrl+C at a launch notice
  exits 130 (`:403`). A launch notice waits up to 60 s for Enter (`:353-405`).
- Runtime selection: `HERMES_TUI_DIR/dist/entry.js`, then wheel `hermes_cli/tui_dist/entry.js`, then
  `ui-tui/dist/entry.js` after a freshness check, else a build. Always `node --expose-gc` (`:142-221`).
  `--dev` runs `tsx src/entry.tsx` and conflicts with `HERMES_TUI_DIR` (`:149-155`).
- After exit the launcher prints a session epilogue for `hermes --tui`. The session id comes from a temp file
  `hermes-tui-active-session-*.json` `{session_id}` that the TUI writes (`:32-52`, `:441-444`,
  `ui-tui/src/app/useSessionLifecycle.ts:79`).
- Env handed to the TUI (`main_tui_launch.py:445-528`): `NODE_ENV` (production unless `--dev`),
  `HERMES_TUI_NATIVE` (from `display.tui_native`), `HERMES_CWD`, `HERMES_TUI_CWD`, `TERMINAL_CWD`,
  `HERMES_TUI_CLIENT_ENV` (JSON), `HERMES_MODEL`, `HERMES_INFERENCE_MODEL`, `HERMES_TUI_PROVIDER`,
  `HERMES_INFERENCE_PROVIDER`, `HERMES_TUI_TOOLSETS`, `HERMES_TUI_SKILLS`, `HERMES_TUI_QUERY`, `HERMES_TUI_IMAGE`,
  `HERMES_TUI_CHECKPOINTS`, `HERMES_TUI_PASS_SESSION_ID`, `HERMES_TUI_MAX_TURNS`, `HERMES_TUI_TOOL_PROGRESS`,
  `HERMES_ACCEPT_HOOKS`, `HERMES_TUI_RESUME`, `HERMES_TUI_OWNER_PID`, `HERMES_TUI_RESUME_ARGV`,
  `HERMES_TUI_RESUME_SESSION_ONLY`, `HERMES_PYTHON`, `HERMES_PYTHON_SRC_ROOT` (`:307-320`).
- Env the TUI reads itself (rg `process.env` over `ui-tui/src` and `packages`, non-test). Behaviour knobs:
  `HERMES_TUI_THEME`, `HERMES_TUI_BACKGROUND`, `HERMES_TUI_LIGHT`, `HERMES_TUI_DIM`, `HERMES_TUI_TRUECOLOR`,
  `HERMES_TUI_INLINE`, `HERMES_TUI_MOUSE_TRACKING`, `HERMES_TUI_DISABLE_MOUSE`, `HERMES_TUI_DISABLE_MOUSE_CLICKS`,
  `HERMES_TUI_SCROLL_SPEED` (falls back to `CLAUDE_CODE_SCROLL_SPEED`, `src/lib/wheelAccel.ts:70`), `HERMES_TUI_FPS`,
  `HERMES_TUI_FORCE_OSC52`, `HERMES_TUI_COPY_OSC52`, `HERMES_TUI_CLIPBOARD_OSC52`, `HERMES_TUI_TERMUX_MODE`,
  `HERMES_TUI_TERMUX_FAST_ECHO`, `HERMES_TUI_NO_CONFIRM`, `HERMES_TUI_STARTUP_TIMEOUT_MS` (default 15000, min 5000),
  `HERMES_TUI_RPC_TIMEOUT_MS` (default 120000, min 30000; both in `src/gatewayClient.ts:11-12`). Attach:
  `HERMES_TUI_GATEWAY_URL`, `HERMES_TUI_SIDECAR_URL`, `HERMES_TUI_DASHBOARD`. Diagnostics: `HERMES_DEV_PERF*`,
  `HERMES_HEAPDUMP_*`, `HERMES_AUTO_HEAPDUMP*`, `HERMES_INK_DEBUG_ERRORS`. Terminal sniffing: `TERM_PROGRAM`,
  `TMUX`, `WT_SESSION`, `KITTY_WINDOW_ID`, `GHOSTTY_*`, `COLORFGBG` and others. OSC 7577 resume: `OSC7577_TOKEN`.
- Exit codes of `entry.js`: 0 with "hermes-tui: no TTY" when stdin is not a TTY (`src/entry.tsx:28-31`).
  137 on critical heap (`:164`). 1 after 5 consecutive EIO/EPIPE writes (`:104-116`). SIGINT is ignored in
  dashboard mode (`:146`).

### 2.2 Config keys the TUI reads (`config.get full`, `src/app/useConfigSync.ts:330-380`)
`display.{battery, bell_on_complete, bell_on_prompt, busy_input_mode, focus_view, inline_diffs, inline_images,
program_resume, program_status, sections, show_reasoning, status_bar.fields, streaming, timestamps, tui_compact,
tui_status_indicator, tui_statusbar, tui_theme, tui_mouse, mouse_tracking, language, interface, tui_native}`,
`approvals.destructive_slash_confirm`, the voice record key, and the paste-collapse thresholds. The TUI re-reads
config when `config.get {key:'mtime'}` changes; it polls that every 5 s (`useConfigSync.ts:143,450`).

### 2.3 Wire (client side)
- Transport: Ink no longer spawns `python -m tui_gateway.entry`. It runs `ui-tui/scripts/gateway_bootstrap.py`
  (`--start` on first launch, `--recover` within a budget) on `HERMES_PYTHON`. That script prints
  `{url, protocols, profile_id, instance_id}`, and Ink dials an authenticated WebSocket with subprotocol
  `hermes-gateway-v1`. The ticket travels in the subprotocol (`src/localGatewayBootstrap.ts:1-67`,
  `ui-tui/CANONICAL_GATEWAY.md:3-9`, 08f628f9f5 2026-09-08). The helper deadline is 60 s plus 15 s
  (`localGatewayBootstrap.ts:47-48`). Its terminal verdict is the line
  `gateway unavailable: run \`hermes pm repair\`, then restart the TUI` (`gateway_bootstrap.py`).
- Client: `@hermes/shared/gateway-client` (`apps/shared/src/node/gateway-client.ts`, 1,024 lines) over
  `json-rpc-channel.ts` (1,128). Close codes 4513/4514 (`json-rpc-gateway.ts:21-23`). Owner recovery is limited
  to 3 per 60 s (`gateway-client.ts:123-124`). Reconnect backoff, heartbeat, a 200-line log ring and
  a 2,000-event buffer (`:24-27`).
- Methods the TUI calls: about 100 distinct names (rg over the call sites). Grouped: session.* (24, including
  create/resume/activate/mutate/steer/interrupt/undo/compress/branch/export/delete/list/active_list/usage/
  control.read), prompt.{submit,btw,background}, approval/clarify/connection.respond, clarify.lock, config.{get,set},
  commands.catalog, slash.exec, command.{dispatch,observe}, complete/paste/clipboard/image.*/input.detect_drop,
  model.{options,save_key,disconnect}, billing.* (6), subscription.* (6), subagent.* (4), delegation.*, spawn_tree.*,
  rollback.*, process.*, tools.*, skills.*, plugins.manage, browser.manage, connectors.* (7), learning.* (4), pet.* (5),
  voice.*, wake.* (5), setup.*, reload.{mcp,env}, shell.exec, terminal.resize, i18n.catalog, shared_metrics.* (2),
  system.battery.
- Events handled: 55 `case` arms in `src/app/createGatewayEventHandler.ts` plus `gatewayCanonicalEvents.ts`
  (message.{start,delta,interim,complete}, reasoning.*, thinking.delta, tool.{start,generating,complete},
  subagent.* (6), moa.* (4), approval/clarify/connection requests and settles, session.{info,updated,usage,
  replay_gap,control.update}, skin.changed, notification.*, voice/wake, vault.*, free_tier.challenge,
  billing.step_up.verification, and the client-made gateway.{ready,reconnecting,start_timeout,stderr,protocol_error}).
  Legacy server-to-client request frames (approval, clarify, sudo, secret, vault.*) are handled in
  `createServerRequestHandler.ts` (165 lines).
- Slash: the catalog comes from Python (`commands.catalog`, `src/app/slashCatalog.ts:16-38`). Dispatch tries a
  local handler first (68 names in `src/app/slash/commands/*.ts`, 3,898 lines), then `slash.exec`, then
  `command.dispatch` on a 4011/4018 refusal only (`src/app/createSlashHandler.ts:250-275`).

### 2.4 Files on disk the TUI owns
- `$HERMES_HOME/tui-pending-inputs/<submissionId>.json`: the submission journal. Directory mode 0700, written with
  fsync and rename, retired on confirmation (`src/lib/pendingInputs.ts:21,94-134`).
- `$HERMES_HOME/.hermes_history`: prompt history, in the classic CLI's format (`apps/shared/src/node/prompt-history.ts:1-9`).
- `$HERMES_HOME/tui-theme-boot.json`: the theme cached for the first frame (`src/lib/themeBoot.ts:40,113`).
- `$HERMES_HOME/logs/tui_gateway_crash.log`: `[tui-parent] <iso> <msg>` lines (`src/lib/parentLog.ts:21-52`).
- `$HERMES_HOME/tui-widgets/*.mjs`: user widget apps. Each default-exports `register(sdk)` and is executed with
  the TUI's privileges (`src/sdk/userWidgets.ts:20-30`).
- `<profile>/cache/images/<uuid>.<ext>`: staged attachments (`src/lib/imageAttachments.ts:124`).
- `~/.hermes/heapdumps/` and `~/.hermes/perf.log`: hardcoded, see §7 (`src/lib/memory.ts:151`, `src/lib/perfPane.tsx:24`).
- The editor or terminal `keybindings.json` that `/terminal-setup` writes (`src/lib/terminalSetup.ts:361,429`).
- Terminal protocols: OSC 7501 program status and OSC 7577 program resume. The Python twins live in
  `hermes_cli/terminal_notify.py` (`src/lib/programStatus.ts:1-3`, `src/lib/programResume.ts:1-2`).

### 2.5 TUI UX contracts
- Modes: alternate screen (the default), native/inline (`display.tui_native`, no alternate screen), Termux, and
  dashboard (`src/config/env.ts:50-77`).
- Keybindings: the live-agents dock (Ctrl+T roster, then ↑/↓, Enter, t, g/G, e, x/X) and busy-input modes
  queue/steer/interrupt (`ui-tui/README.md` "Live agents", `src/app/useInputHandlers.ts`, 1,053 lines).
- Inline `!cmd` shell and `{!cmd}` interpolation (`src/app/useSubmission.ts`).

### 2.6 Dashboard (`web/`) contracts
- `hermes dashboard [--port 9119] [--host 127.0.0.1] [--no-open] [--skip-build] [--isolated] [--insecure (no-op)]`,
  the hidden `--tui` (ignored, kept for desktop 0.15) and `--external-supervisor`, and `hermes dashboard register`.
  The deprecation line goes to stderr after the ready sentinel (`hermes_cli/subcommands/dashboard.py:20-60,109-135`).
- Routes: /chat /sessions /analytics /models /config /env /skills /plugins /profiles /cron /channels /mcp /files
  /logs /pairing /webhooks /system /docs, all lazy (`web/src/App.tsx`, 19 `lazy()` imports).
- Dashboard plugin SDK: `window.__HERMES_PLUGINS__.register/registerSlot` and `window.__HERMES_PLUGIN_SDK__`
  (`web/src/plugins/registry.ts:132-142`, `slots.ts:6`). Bundles are served from `/dashboard-plugins/...`. Shipped
  consumers: `plugins/kanban/dashboard/dist/index.js` and `plugins/hermes-achievements/dashboard/dist/index.js`.
  Desktop implements the same globals (`apps/desktop/src/sdk/index.ts`, `runtime.ts`).
- Docker: `HERMES_DASHBOARD=1` turns on the s6 service, with `HERMES_DASHBOARD_{HOST,PORT,BASIC_AUTH_*,OAUTH_CLIENT_ID}`
  (`docker/s6-rc.d/dashboard/run`). The bundle is baked in at `hermes_cli/web_dist` (`Dockerfile:391,490`). Nix
  has a module option to run `hermes dashboard` (`nix/moduleCommon.nix:507`).
- `HERMES_WEB_DIST` names a packaged bundle. Build output goes to `hermes_cli/web_dist` (`web/vite.config.ts:214`,
  `hermes_cli/source_build.py:174`).

### 2.7 Other
- `website/static/api/model-catalog.json`: a byte-identical copy of `apps/docs/public/api/model-catalog.json`
  (verified with `cmp`). Released clients fetch its raw GitHub URL as a fallback (`hermes_cli/model_catalog.py:25-37`),
  so the path is a public contract.
- Docs site: published at `/docs` (`apps/docs/next.config.mjs` `basePath: '/docs'`, `output: 'export'`).
- Locale files: `locales/<lang>.yaml` (Python, nested, `{name}` placeholders), `locales/<lang>.tui.yaml` (flat
  dotted keys, positional `{0}`), and `locales/_keys.{tui,desktop}.json` (committed key lists). User overlays
  live at `$HERMES_HOME/locales/<lang>[.<surface>].yaml`. Plugin packs can supply surfaces (`agent/i18n.py:1-12,118-195`).

## 3. Module map

Sizes are non-test lines from `git ls-files | xargs cat | wc -l`.

| Area | src | tests | notes |
|---|---|---|---|
| `ui-tui/src` | 56,292 | 37,199 (237 files) | the app |
| `ui-tui/packages/hermes-ink/src` | 27,424 | 4,415 | forked Ink: renderer, pure-TS yoga (`native-ts/yoga-layout` 2,393), termio parser, selection, ScrollBox |
| `ui-tui/scripts` | 2,473 | | bootstrap.py, clipboard_image.py, probes, benches |
| `web/src` | 58,694 (15,048 i18n) | 12,508 | dashboard SPA |
| `apps/shared/src` | ~15.9k gateway files + others (78k total incl. 8,053 generated) | | shared by TUI, web, desktop |
| `tests-js` | 13,311 | | tests of `scripts/build`, desktop packaging, pnpm pins; no TUI or web code |
| `apps/docs` | 16,251 code + 8,236 package-lock | | 711 content files, 245,844 lines (447 en, 264 zh-Hans) |
| `locales` | 99,604 data | | 17 Python yaml (68,203), 16 TUI yaml (23,792), key lists |
| `website` | 338 | | one JSON file |

ui-tui source, largest units (lines): `components/textInput.tsx` 1,952, `app/createGatewayEventHandler.ts` 1,925,
`app/useMainApp.ts` 1,638, `components/thinking.tsx` 1,277, `app/turnController.ts` 1,212, `components/markdown.tsx`
1,171, `components/appChrome.tsx` 1,090, `components/agentsOverlay.tsx` 1,084, `app/useInputHandlers.ts` 1,053,
`app/useComposerState.ts` 1,037, `components/billingOverlay.tsx` 1,030, `components/subscriptionOverlay.tsx` 1,002,
`theme.ts` 971. Directories: `app/` 19,661 (55 modules, `app/slash/` 5.8k), `components/` 19,321 (48), `lib/` 8,341,
`i18n/` 2,825 (English in `i18n/en/*.ts`, 2,402), `hooks/` 1,639, `sdk/` 1,386 (widget SDK plus 714 lines of
reference apps), `domain/` 910.

Dependency direction, entry first. The hot startup path is marked with `*`:
```
hermes (Python) -> main_tui_launch._launch_tui -> [source checkout: node scripts/build/freshness.mjs]*  -> node --expose-gc dist/entry.js*
entry.tsx*: forceTruecolor, resetTerminalModes, GatewayClient.start()* -> execFile python gateway_bootstrap.py* -> WS dial*
          -> dynamic import(@hermes/ink, app.tsx)* -> ink.render(<App/>)*
app.tsx -> app/useMainApp (composition hook) -> useSessionLifecycle / useSubmission / useComposerState / useInputHandlers /
           useConfigSync / createGatewayEventHandler -> turnController (singleton) -> turnStore / uiStore / overlayStore (nanostores)
components/* read stores via @nanostores/react; theme.ts; i18n/runtime.ts (catalog via i18n.catalog RPC)
@hermes/shared: gateway-client, gateway-canonical (stdio-era -> hermes-gateway-v1 translation), gateway-types/events, slash*, fuzzy
```
State libraries: React 19 plus nanostores (29 `atom`/`map` stores in `app/` and `lib/`) plus one mutable class
singleton, `turnController` (`app/turnController.ts:181,1210`).

Build: `scripts/build/tui.mjs` (112 lines) runs one esbuild bundle (`target: 'node20'`, `:39`). It aliases
`@hermes/ink` to its source (`:41-51`), stubs react-devtools, strips the shebang, and copies the two .py helpers into
`dist/scripts`. Output: `dist/entry.js`, 4.1 MB unminified. Dev and tests use a second build path: `@hermes/ink` is
prebuilt with esbuild into `packages/hermes-ink/dist`, which `index.js` re-exports (`packages/hermes-ink/package.json`
`build`, `ui-tui/package.json` `dev`/`check`).

Web build: `scripts/build/web.mjs` (161) runs Vite 8/Rolldown with the React Compiler babel pass and Tailwind 4,
into `hermes_cli/web_dist`. `hermes update` builds it for every source install (`hermes_cli/source_build.py:129,
188,280-284`). Its API goes through `hermes_cli/web_routers/` (47 files, 23,929 lines) plus `web_server*.py`. The
gateway mounts the same FastAPI app ("about 690 routes", `gateway/run_api.py:1-12`) to serve the Webapp, with
`web_dist` swapped for the desktop renderer (`gateway/run_api.py:118-121`). Route usage, matched heuristically on
string literals in `_refs/tmp/tui-web/{routes,webcalls,deskcalls}.txt`: 315 `/api` decorator routes; web uses about
122, desktop about 169, both about 74, web-only about 48 (dashboard theme/plugins, `/api/pty`, `/api/events`, sessions
prune/import/stats, gateway migrate, files). About 98 match neither, through dynamic paths or other callers.

JS toolchain: a pnpm 12 workspace (`pnpm-workspace.yaml`: `apps/*` except docs, `ui-tui`, `ui-tui/packages/*`,
`web`, `tests-js`). PM pins pnpm 12.15.0 and node 26.12.1 (`pm/lock.json`). Root `preinstall` refuses other pnpm
versions and npm. oxlint/oxfmt use `oxlint.config.shared.mts` (147 lines) and `.oxfmtrc.json`; typecheck uses
`tsrs` (`scripts/build/run-tsrs.mjs`); tests use vitest 4. `apps/docs` is outside the workspace and uses npm with
its own `package-lock.json` (`pnpm-workspace.yaml:3-4`).

## 4. State and lifecycles

TUI in-memory state, all owned by the TUI process:
- `$uiState` (`app/uiStore.ts`): sid, info, busy, busyInputMode, display prefs and status-bar fields. It is
  patched from 12 or more modules (`patchUiState`: useMainApp 42 sites, turnController 38, createGatewayEventHandler
  25, useSessionLifecycle 23, useInputHandlers 23, slash commands, submissionCore).
- `turnController` (a singleton class): stream buffer, `interrupted`, `sealedInterrupt`, active tools, reasoning
  segments, and timers for stream batching (`STREAM_IDLE_BATCH_MS`), status and notices (`turnController.ts:182-215`).
- `$turnState` (`app/turnStore.ts`, 85 lines): streaming text, tools, todos, subagents, activity trail.
- `$overlayState` (`app/overlayStore.ts`): 25 independent nullable or boolean slots (approval, clarify, confirm,
  billing, connection, secret, vault*, pager, rewind, widget, modelPicker, petPicker, journey, agents, ...).
- Other stores: delegation, spawn history (a ring of 10), paste, backtrack, rewind focus, voice partial, pet flash,
  server requests, viewport, fps, the persisted-session set (`lib/programResume.ts:19`).
- Gateway client: `isCanonical`, `ready`, `attachUrl`, `sidecarUrl`, the creation contract, reconnect attempts,
  owner-recovery timestamps, the log ring and the event buffer (`apps/shared/src/node/gateway-client.ts:131-160`).

State machines, as reconstructed:
1. Connection (`gateway-client.ts`): idle, then bootstrapping (python helper), then dialing, then (on `gateway.ready`
   after `runtime.describe`) ready, then on drop reconnecting (backoff; a fresh ticket each time; `--recover` at most
   3 per 60 s), with failure states terminal-failure ("gateway unavailable") and start-timeout (15 s). Guarded by a
   `localGeneration` counter that drops stale bootstrap results (`:580-600`). An explicit `HERMES_TUI_GATEWAY_URL`
   never falls back to local (`:770-790`).
2. App-level recovery (`app/gatewayRecovery.ts`, used at `useMainApp.ts:1148-1150`): on gateway exit, resume the
   live or pending sid when there were fewer than 3 attempts in 60 s; otherwise go to an inert "gateway exited"
   state. This was written for the stdio child (its comments say "respawn"). It now sits on top of state machine 1.
3. Turn: idle, then submitting (journal written, `prompt.submit` sent), then streaming (`message.start`, deltas),
   then complete (`message.complete`) or interrupted (`session.interrupt`, `sealedInterrupt`) or error. Turn events
   are fenced by `execution_epoch` and `execution_generation`; older generations are dropped
   (`app/gatewayCanonicalEvents.ts:30-51`). The phase is not one value. It is spread over `uiState.busy`,
   `turnController.interrupted` and `sealedInterrupt`, `turnState.streaming`, and the pending-input journal.
4. Busy input: queue, steer or interrupt (`display.busy_input_mode`). Steer and redirect target the active
   generation, and an ambiguous control reply is never replayed (`CANONICAL_GATEWAY.md` "Input recovery").
5. Submission journal (`lib/pendingInputs.ts`): a file is written before the composer clears. It is retired once
   the receipt confirms admission. After a reconnect it is replayed only to the captured destination, with the
   original id. Unknown executions are discarded with Ctrl+X.
6. Overlays: the slots are independent. Which one is drawn is decided by render order in
   `components/appOverlays.tsx`.

Implicit invariants that are not enforced in one place:
- At most one modal overlay is active. 25 nullable slots allow any combination (`overlayStore.ts:21-40`).
- `uiState.sid` equals the session of the events being rendered. This is checked per handler
  (`slashCatalog.ts:20`, `useConfigSync.ts:448` `scope.isCurrent`, and the turn fences) rather than at one gate.
- An RPC result matches its TS type. `asRpcResult` casts without validating (`src/lib/rpc.ts:6-7`, `value as T`),
  although a generated contract exists (`apps/shared/src/gateway-contract.generated.ts`).
- `Msg` (`src/types.ts:143`) is an optional-field bag (`kind?`, `images?`, `panelData?`, `thinking?`...), not a
  discriminated union. Each renderer re-derives the variant.
- The English TUI strings in `i18n/en/*.ts` and `locales/_keys.tui.json` stay in sync through
  `pnpm run i18n:keys:check`, not by construction.

Web dashboard state: React contexts (profile, page header, system actions), a theme context, and plugin registries
held on `window` globals. The server holds the session token, dashboard plugins and themes.

## 5. Bloat map (ranked by lines saved)

1. **`web/` dashboard: about 71k lines (58.7k src + 12.5k tests), plus about 5k Python of PTY chat and dashboard
   plumbing.** It is deprecated (`subcommands/dashboard.py:20-25`, 0bcab1caa6/2776d1c59d). The Webapp is the
   desktop renderer served by the gateway (`hermes_cli/webapp.py:1-8`, `scripts/build/webapp.mjs`), and Desktop
   covers the same pages (`apps/desktop/src/app/{cron,profiles,messaging,webhooks,settings,...}`). Inside `web/`:
   15k lines of TS locale tables (`web/src/i18n/*.ts`, 17 files of about 815 lines each), 4.5k lines of
   dashboard-to-gateway migration UI (`grep -iE 'migrat|deprecat|moving|multiplex'`), and 3.7k lines of PTY/xterm
   chat. The Python side that only the dashboard uses: `pty_bridge.py` 432, `web_server_chat.py` 684, the `/api/pty`
   part of `web_routers/chat_ws.py` (794 total), `main_web_build.py` 210, parts of `web_server_dashboard.py` 1,487
   and `main_dashboard.py` 1,340, plus about 48 web-only routes. Removing it changes what users see. That is the
   lead's call (see §9).
2. **Parallel client implementations, TUI vs desktop: an estimated 6-9k lines collapsible into one headless core.**
   - Event-to-transcript reducer: TUI `createGatewayEventHandler.ts` 1,925 + `turnController.ts` 1,212 +
     `turnStore.ts` 85 + `gatewayCanonicalEvents.ts` 160, against desktop `app/session/hooks/use-message-stream/`
     7,257. They consume the same event vocabulary and fence the same epoch and generation (desktop
     `lib/execution-authority.ts`).
   - Local slash commands: TUI `app/slash/` 5,816 against desktop slash files 4,493 (`git ls-files | grep -i slash`),
     both layered over Python `slash.exec`.
   - Billing, subscription and top-up flows: TUI 2,780 against desktop 4,110. Only the types and policy are shared
     (`@hermes/shared` billing-*).
   - Gateway clients: `node/gateway-client.ts` 1,024 (TUI) against `json-rpc-gateway.ts` 1,253 (desktop and web),
     both on `json-rpc-channel.ts`.
   - Markdown cannot be shared as a renderer (ANSI vs DOM). The TUI hand-rolls a parser (`components/markdown.tsx`
     1,171 + `lib/mathUnicode.ts` 783 + `lib/syntax.ts` 117); desktop uses streamdown, remark and shiki.
3. **The legacy/canonical double wire in the TUI: an estimated 1.5-2.5k lines (guess).** There are 88 `isCanonical`
   references across `ui-tui/src` and the client, plus `createServerRequestHandler.ts` 165, the translation layer
   `apps/shared/src/gateway-canonical.ts` 137, and `canonicalResult` row reshaping. The legacy branch stays live only
   through the dashboard's embedded TUI, which attaches to the dashboard's in-process `/api/ws`
   (`web_server_chat.py:575-580`, `chat_ws.py:669`), and through explicit attaches to older listeners.
4. **Four i18n systems: about 15k of web tables, plus restructuring.** Python YAML (`locales/<lang>.yaml`); TUI
   English in TS with translations in YAML served over RPC; desktop TS (82k, see desktop-renderer.md); web TS (15k,
   all bundled eagerly). There are two placeholder syntaxes, `{name}` and `{0}` (`locales/de.tui.yaml:1-3`).
5. **Comments: 12,437 comment lines and 13,241 blank lines out of 83,716 TUI source lines (ink included).** Most
   are incident archaeology (`#28419`, `#31227` in `entry.tsx:40-52`). One duplicated "# 1." block sits in
   `main_tui_launch.py:158-165`. A rewrite keeps the WHY in a few lines.
6. **Reference and demo widget apps shipped in production: about 1.4k lines.** `sdk/apps/{dialogTest,gridTest,
   gridTestState,ticker,weather}` (714) plus `components/gridStreamsDemo.tsx` 364 and `gridTestOverlay.tsx` 318.
   They are registered at import (`sdk/apps/index.ts:1-13`); `/grid-test` is in help (`slash/commands/core.ts:115`).
   `weather` calls ipwho.is and open-meteo when opened (`sdk/apps/weather.tsx:121-191`).
7. **Dead dependency and second ink build path: about 100 lines plus an npm graph.** `@hermes/ink/text-input` and the
   `ink-text-input` peer have no importer (`rg "@hermes/ink/text-input" ui-tui/src` returns nothing). They pull
   upstream `ink` into installs. The prebuilt `packages/hermes-ink/dist` exists only for tsx dev and for vitest
   resolving `index.js`.
8. **Clocks: small, but a render cost.** `components/appChrome.tsx:179,446,469,489` runs four independent 1 s
   `setInterval` clocks. `thinking.tsx`, `agentsPanel.tsx` and `agentsOverlay.tsx` add more, although
   hermes-ink ships a `ClockContext` (`packages/hermes-ink/src/ink/components/ClockContext.tsx`).
9. **The `website/` duplicate JSON: 338 lines. It must stay** (public raw URL, §2.7).

The rest is not bloat but should not be mistaken for it. `hermes-ink` (27k) carries virtualised scroll, mouse
selection, a DA1-barriered terminal querier (`terminal-querier.ts:1-12`) and incremental output diffing.
`streamingMarkdown.tsx` is already O(tail) per delta (`:1-26`). tests-js tests release tooling, not this subsystem.

## 6. Conflicts

1. **Transport docs against code.** `ui-tui/README.md:13-35` says GatewayClient spawns `python -m
   tui_gateway.entry` over stdio. The code dials a WebSocket to the profile's gateway daemon (`localGatewayBootstrap.ts`,
   `CANONICAL_GATEWAY.md:3-9`). No production code launches `tui_gateway.entry` (rg outside tests: comments only).
2. **Two recovery budgets for one failure.** `app/gatewayRecovery.ts` (3 per 60 s, resume) and the client's
   `OWNER_RECOVERY_LIMIT` (3 per 60 s, re-ensure) both react to a lost gateway. The combined behaviour is not modelled.
3. **Two wire vocabularies in one client.** The stdio-era method names are translated to `hermes-gateway-v1` per call
   (`gateway-canonical.ts:24-80`). Snapshot rows are reshaped from `content` to `text` (`:82-110`). Pending FIFOs are
   re-projected (`pendingSubmissions`). The gateway serves both catalogs from one handler table
   (`gateway/session_controls.py:408-450`).
4. **Profile paths.** Most TUI files honour `HERMES_HOME` (§2.4). Heapdumps and perf logs use `homedir()/.hermes`
   (`lib/memory.ts:151`, `lib/perfPane.tsx:24`). The Python HX001 lint does not cover TS.
5. **Change detection.** The server pushes `skin.changed` and `*.changed` from `tui_gateway/change_watcher.py:1-3`.
   The TUI also polls `config.get mtime` every 5 s (`useConfigSync.ts:143`). These are two mechanisms for one fact.
6. **The API server has three clients.** `hermes_cli/web_routers` serves the dashboard SPA, the gateway Webapp
   (the same FastAPI app mounted by `gateway/run_api.py`) and Desktop. The web-only and desktop-only splits are
   implicit (§3).
7. **Types against runtime.** The generated contract has 8,053 lines, and `gateway-types.ts` (684) hand-extends it
   with canonical fields "the legacy contract does not carry yet" (`gateway-types.ts:14-16`). TUI results are cast,
   never parsed (`lib/rpc.ts:6`).
8. **The same file built two ways.** `@hermes/ink` is built from source in production (`tui.mjs:41-51`) and as a
   prebuilt dist in dev and tests. The comment there records a startup hang (#31227) caused by the difference.
9. **Translations split across languages.** English TUI strings are TS. Translations are YAML read by Python and
   sent over RPC (`i18n/loader.ts:1-5`, `agent/i18n.py:189-195`). A TUI attached to a gateway without
   `i18n.catalog` stays English.
10. **OSC 7501/7577 emitters exist twice** (TS and `hermes_cli/terminal_notify.py`). This is inherent while both the
    classic CLI and the TUI write to terminals.

## 7. Misaligned execution

1. **Heapdumps and perf logs escape the profile.** `memory.ts:151`: `join(homedir() || tmpdir(), '.hermes',
   'heapdumps')`. `perfPane.tsx:24`: `join(homedir(), '.hermes', 'perf.log')`. Under `-p <profile>` they land in the
   default home, against the repo rule "never hardcode ~/.hermes".
2. **The TUI bundle ships React's development reconciler and depends on an env var to avoid running it.**
   `tui.mjs` has no `define` for `process.env.NODE_ENV`. The esbuild metafile shows react-reconciler at 1,080 KB with
   both `react-reconciler.development.js` and `.production.js` included (`_refs/tmp/tui-web/scripts/meta.mjs`). Only
   the launcher sets `NODE_ENV=production` (`main_tui_launch.py:445`, `web_server_chat.py:549`). Running
   `node dist/entry.js` directly, as the README's flow does, runs dev React: a CPU profile without the env showed
   `runWithFiberInDEV` and `logComponentRender` frames.
3. **The undici WebSocket fallback is dead weight.** It is 770 KB, 18% of the bundle (metafile). It is used only when
   `typeof WebSocket === 'undefined'` (`gateway-client.ts:809`). PM pins node 26.12.1 and root `engines.node` is
   `>=26`; Node 22+ always has a global `WebSocket`. `target: 'node20'` (`tui.mjs:39`) contradicts `engines`.
4. **A deprecated surface is still built for everyone.** Every source `hermes update` runs `pnpm install` for `web`
   and rebuilds `hermes_cli/web_dist` when its inputs changed (`source_build.py:129,280-284`), including for users
   who never run `hermes dashboard`. Measured Vite build: 16.2 s wall, of which the React Compiler babel pass is
   12.3 s over 87 modules.
5. **The web i18n chunk loads every locale on every page.** `web/src/i18n/context.tsx:4-20` imports all 17 locales
   statically. The built `i18n-*.js` is 519 KB (156 KB gzip) and is `modulepreload`ed by `index.html`.
6. **`ink-text-input` is declared but has no importer** (§5.7).
7. **Stale docs:** README transport (§6.1); `gatewayRecovery.ts:1-5` says "respawn".

## 8. Performance

Startup, measured on 24 cores under WSL2. Quiet box (load average about 4):

| Measurement | Result |
|---|---|
| `node -e 0` | 0.01-0.02 s |
| `node dist/entry.js </dev/null` (evaluates the 4.1 MB bundle's static graph, exits at the no-TTY check) | 0.18-0.25 s |
| First banner frame (2 KB of output) under a pty, no gateway reachable (`HERMES_PYTHON=/bin/false`), node | 0.19-0.23 s |
| Same, bun 1.4.5 on the same bundle | 0.15-0.18 s |
| Same, bun on TS source with no build (`bun src/entry.tsx`, ink prebuilt) | 0.16-0.18 s |
| Minified bundle with a production define and undici stubbed (4.26 MB to 1.15 MB) | 0.17-0.22 s |

The slim bundle is within noise of the original, so bundle size is a packaging cost, not a startup cost. Under load
average 50-73 the same node runs took 0.4-1.5 s.

Other startup measurements:
- CPU profile of the first 1.2 s: about 230 ms of CPU, of which 41 ms is module compile. The rest is idle while
  waiting on the bootstrap.
- A launch from a source checkout spawns `node scripts/build/freshness.mjs` first. It hashes the tui inputs:
  0.21-0.26 s per launch (`source_build.py:11-27`).

Not measured, because no Python env exists in the baseline: Python `hermes` startup before the spawn, and
`gateway_bootstrap.py` (imports `hermes_cli.gateway_runtime_attach`; may cold-start the daemon within a 60 s budget).
These are likely the dominant real costs (guess); see the cli and gateway reports.

Steady-state per open TUI:
- An RPC every 5 s (config mtime).
- An RPC every 2.5 s for the pet, when one is enabled (`usePet.ts:83`).
- A battery RPC every 30 s, when enabled.
- 1.5 s polls while the session switcher or agent controls are open (`activeSessionSwitcher.tsx:482`,
  `agentControls.tsx:140`).
- At least four 1 s clocks re-rendering chrome.
- `git rev-parse` per cwd change (`hooks/useGitBranch.ts:15`).
- `defaults read` on macOS for the appearance (`createGatewayEventHandler.ts:411`).

Bundle composition (metafile): react-reconciler 1,080 KB, undici 770 KB, hermes-ink 506 KB, `app/slash` 128 KB,
English i18n 113 KB, `@hermes/shared` 90 KB, react 80 KB, semver 63 KB.

Web: `dist` is 2.8 MB in 41 assets. Preloaded on every page: react-vendor 258 KB, ui 292 KB, i18n 519 KB. xterm is
473 KB and loads lazily with Chat.

Install: `pnpm install --frozen-lockfile --ignore-scripts --filter hermes-tui... --filter web...` took 11.6 s on a
warm store. `bun install` on a copy trimmed to ui-tui, web and shared migrated `pnpm-lock.yaml` to `bun.lock` and
installed 494 packages in 4.5 s. The esbuild TUI build from that tree worked, and the TUI rendered its banner. The
migrated lock also lists `react-reconciler@0.34.0` beside 0.33.0, so lock fidelity needs checking before any switch.

## 9. Proposed shape

**Decision for the lead: web/.** `hermes dashboard` is shipped and reachable (CLI, Docker `HERMES_DASHBOARD=1`, Nix
option) but deprecated, and the Webapp and Desktop replace it. My recommendation: delete `web/` and the dashboard-only
Python (§5.1). Keep `hermes dashboard` as a thin alias that starts the same server with the Webapp bundle, keeping
its flags, port 9119 and the deprecation line. The dashboard plugin globals (`window.__HERMES_PLUGINS__`,
`__HERMES_PLUGIN_SDK__`) are already implemented by desktop, so kanban and achievements keep working. If the lead
reads "same behaviour" literally, `web/` instead shrinks to about 30k: one lazy JSON catalog per locale, the
migration UI dropped once the migration window closes, and the shared core below for chat.

**Core data types** (TS, in one headless package `@hermes/client-core` used by the TUI and desktop):
```ts
type Row =
  | { kind: 'user'; id: RowId; text: string; images: ImageRef[]; pastes: Paste[]; at: number }
  | { kind: 'assistant'; id: RowId; text: string; reasoning?: string; at: number }
  | { kind: 'tool'; id: RowId; name: string; labels: ToolLabel[]; state: 'running' | 'done' | 'error'; summary: string }
  | { kind: 'system' | 'diff' | 'image' | 'panel'; id: RowId; ... }
type Turn =
  | { phase: 'idle' }
  | { phase: 'submitting'; inputId: InputId }
  | { phase: 'streaming'; epoch: string; generation: number; buffer: string; tools: ActiveTool[] }
  | { phase: 'interrupting'; generation: number }
  | { phase: 'settled'; outcome: 'done' | 'error' | 'interrupted'; message?: string }
type Connection = { s: 'bootstrapping' } | { s: 'dialing'; attempt: number } | { s: 'ready'; describe: RuntimeDescribe }
                | { s: 'reconnecting'; attempt: number; delayMs: number } | { s: 'failed'; reason: string; terminal: boolean }
type Overlay = { kind: 'approval'; prompt: ApprovalPrompt } | { kind: 'clarify'; ... } | ... // a stack, top is modal
```
RPC results are parsed with schemas generated from `tui_gateway/contracts` (zod or valibot emitted by the existing
generator) at the client boundary. Branded `SessionId`, `InputId`, `PromptId`.

**Modules:**

| Package / module | Job | Rough lines |
|---|---|---|
| `client-core/wire` | one canonical-only WS client: ticketed dial, describe, reconnect, one recovery budget, heartbeat | 900 |
| `client-core/transcript` | pure reducer `(State, Event) -> State` with epoch/generation fences; also used for replay | 1,500 |
| `client-core/submit` | journal (fsync+rename, same file format), busy-mode queue/steer/interrupt | 500 |
| `client-core/slash` | dispatch table: local command, then `slash.exec`, then `command.dispatch` | 600 |
| `client-core/i18n` | catalog runtime; English as data | 200 |
| `ui-tui/ink` | the hermes-ink fork, trimmed: one build path, no devtools stub, no text-input | 18,000 |
| `ui-tui/app` | shell, input routing, composer, session lifecycle, config sync (push, not poll) | 12,000 |
| `ui-tui/components` | transcript view, markdown (keep the incremental scanner), overlays, chrome with one clock | 14,000 |
| `ui-tui/commands` | local slash commands as table entries | 3,000 |
| `ui-tui/launch` | env contract (§2.1) parsed once into a frozen config object | 300 |

Target: `ui-tui` about 48k source (from 83.7k with ink), plus a shared `client-core` of about 3.7k that also replaces
about 6-9k in desktop. Tests: about 15k of behaviour and property tests (the reducer and journal suit fast-check).

**Build and toolchain.** One `bun build` (or esbuild) with a `NODE_ENV=production` define, minify, no undici, and
target node 22+. Bun can replace `tsx` (dev watch, and running TS directly worked at 0.17 s to banner) and the
esbuild step now. Keep vitest unless the suite ports cleanly. Keep pnpm where it is load-bearing until each is proven
on bun:
- `minimumReleaseAge` and its exclusions, `strictDepBuilds`/`allowBuilds`, `overrides`;
- the custom `pnpm-lock.yaml` readers (`scripts/build/pnpm-lock.mjs`, `node-deps.mjs` reading `node_modules/.pnpm`,
  `apps/desktop/scripts/prepared-native-deps.mjs`);
- freshness hashing of `pnpm-lock.yaml`;
- desktop native staging (node-pty, get-windows, `@electron/rebuild`, electron-builder).

Running the shipped TUI on bun is a separate compat question (raw mode, signals, stdin recovery). The banner
rendered, and nothing deeper was tested.

**Constraints that cannot move:**
- launch flags and env (§2.1);
- the config keys (§2.2);
- on-disk files: the journal format, `.hermes_history`, crash log, theme boot, `tui-widgets` (§2.4);
- the slash catalog semantics and the three-tier dispatch fallback codes (4011/4018);
- the OSC 7501/7577 sequences;
- exit codes 0, 1, 2, 130 and 137;
- the dashboard plugin globals and `/dashboard-plugins` paths;
- the public `website/static/api/model-catalog.json` URL;
- `locales/` file names and formats, which plugin packs and user overlays use;
- the docs `/docs` base path.
