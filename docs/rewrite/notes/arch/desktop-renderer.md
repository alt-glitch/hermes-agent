# desktop-renderer: `apps/desktop/src` (baseline 770108ef16)

All paths are relative to `apps/desktop/src`, except `shared/` (= `apps/shared/src`) and `electron/` (= `apps/desktop/electron`).
Line counts come from `wc -l`. Raw tool output is in `/home/dev/workspaces/_refs/tmp/desktop-knip/` (knip JSON) and `/home/dev/workspaces/_refs/tmp/desktop-dup/` (jscpd output and the test classifier `scripts/classify.py`).
History: 10,085 commits touched `src/` between 2026-05-31 and 2026-12-10. 5,837 of them are `fix`, and 4,908 are `fix(desktop)`.

## 1. Purpose

This is the Electron renderer (React 19 + nanostores + assistant-ui) for chatting with a Hermes agent:
- a streaming transcript, a composer with slash commands, voice and attachments, tiled sessions, and a sidebar of sessions, agents and projects;
- pages for settings, capabilities and connectors, messaging, cron/routines, artifacts/library, updates, billing and onboarding;
- a plugin host (Bot Mode, kanban, runtime plugins).

One bundle serves 7 window kinds. It talks JSON-RPC over a WebSocket to the local or remote `tui_gateway`, calls REST (`/api/...`), and uses a large Electron preload bridge (`window.hermesDesktop`).

## 2. User-facing contracts (must stay 1-to-1)

**Routes.** HashRouter (`main.tsx:159`, `useTransitions={false}`, see the comment at `main.tsx:150`).
- `APP_ROUTES` (`app/routes.ts:73-87`) has 15 routes: `/`, `/settings` (`?tab=`), `/command-center`, `/session-import`, `/connections`, `/capabilities`, `/messaging`, `/webhooks`, `/artifacts`, `/cron`, `/inbox`, `/profiles`, `/agents`, `/starmap`, `/design-system`.
- Chat routes are `:sessionId`, `new` (redirects to `/`), legacy `sessions/:sessionId`, `move-to-cloud` and `*` (redirects to `/`). The `<Routes>` element is at `app/contrib/surfaces.tsx:299-366`.
- Overlay routes render as OverlayView cards (`app/contrib/wiring.tsx:1405-1473`, `OVERLAY_VIEWS` `routes.ts:161`).
- Plugin routes are mounted at `surfaces.tsx:344`.
- Session routes carry an owner query (`sessionRoute(id, owner)` in `routes.ts`).

**Windows** (`?win=`, `main.tsx:103-128`, `store/windows.ts:25,52,97`): `main`, `secondary` (session pop-out), `hud`, `browser` (always classic), `overlay` (pet), `quick` (Quick Entry), `wake`.

**Two shells, both shipped.** The redesign ("portal") is the default.
- `resolvePortalPreferred` returns `(forced ?? choice) !== false` (`store/shell-variant.ts:39-45`), with the release flag hard-coded `true` at `shared/portal-shell-flag.ts:11` (db7249dbdc).
- The choice is persisted as `hermes.desktop.agentShell.v1` (`shell-variant.ts:14`), plus a one-load `?shell=classic|redesign` override (`:22-30`).
- The toggle is in Settings › Interface (`app/settings/interface-mode-settings.tsx`). The splashes and boot-failure recovery switch to classic (`shell-variant.ts:67`, `lib/boot-failure.ts:176`).
- The redesign renames five nouns through a wording overlay: Sessions→Chats, Artifacts→Library, Profiles→Agents, Cron→Routines, Gateways→Machines (`DESIGN.md:217-250`, `i18n/redesign/index.ts:1-10`).
- A second axis: `InterfaceMode = 'advanced'|'simple'` (`store/interface-mode.ts:39`), with layout persisted per mode × shell (`:79-82`).

**Feature surface.** Every row is user-reachable; source / test / CSS lines.

| Feature | Entry | Lines |
|---|---|---|
| Chat: transcript, composer, tiles, sidebar, right rail | `app/chat/index.tsx`, `ChatView` at `surfaces.tsx:272` | 79.3k / 76.1k / 4.1k |
| Session logic (resume, submit, slash, rewind, edit, branch) | `app/session/hooks/*` | 32.6k / 63.0k |
| Transcript rendering, tools, embeds | `components/assistant-ui/thread/list.tsx` | 30.9k / 29.2k / 2.6k |
| Settings, 9 `config:*` tabs + 17 tabs | `app/settings/index.tsx:95-113`, `constants.ts:710-848` | 44.8k / 26.7k |
| Agent settings page (redesign, `?agentProfile=`) | `app/agent-settings/entry.tsx:23` | 8.3k / 4.4k / 1.6k |
| Capabilities and Connections (skills, toolsets, MCP, plugins, catalog, connectors) | `app/page-views.tsx:10-11` | 30.7k / 10.9k / 2.7k |
| Messaging, Webhooks, Inbox, Profiles, Agents, Command Center, Starmap, Session import | `app/<name>/index.tsx` | 0.2k to 4.6k each |
| Cron (classic) vs Routines (redesign) | `app/cron/index.tsx:318-321` | 2.8k vs 5.3k |
| Artifacts (classic) vs Library (redesign) | `app/artifacts/index.tsx:91-93` | 1.7k vs 1.8k |
| Command palette (⌘K, 42 `run:` rows) | `app/command-palette/index.tsx` | 2.7k |
| Pane/tile docking layout (persisted tree) | `components/pane-shell/tree/store.ts` | 12.7k / 10.4k |
| Right sidebar: files, git review, terminal (xterm) | `app/right-sidebar/index.tsx` | 9.0k / 7.6k |
| Preview/browser rail (tabs `artifact:`/`file:`/`url:`) | `app/chat/right-rail/preview-pane.tsx`, `store/layout.ts:85` | in app/chat |
| Shell: titlebar, statusbar, model/reasoning menus | `app/shell/*` | 10.5k / 8.9k |
| Discovery splashes, notifications tray; onboarding; updates overlay; billing / free tier | `app/discovery`, `components/onboarding`, `app/updates-overlay.tsx`, `app/settings/billing` | 5.3k, 3.3k, 2.6k, 4.0k |
| HUD, Quick Entry, pet overlay and generator, wake indicator | `app/hud`, `app/quick-entry`, `app/pet-*`, `app/wake-indicator` | 1.5k, 0.3k, 1.5k, 0.1k |
| Bot Mode plugin (bots = profiles, group chats) | `plugins/hermes-bots/plugin.tsx` | 47.0k / 38.0k |
| Kanban plugin (`/kanban`) | `plugins/kanban/plugin.tsx` | 6.3k / 2.2k |
| Radio and hello-runtime plugins | `plugins/*/plugin.js` | runtime JS |

**Bot Mode identity contract.** A bot's chat is the session titled exactly `Bot Chat` in that profile. There is no stored session-id pin. Canonical chats are hidden from the sidebar (`src/AGENTS.md` § Bot Mode). Contract tests: `plugins/hermes-bots/canonical-chat-*.test.ts`, `hide-bot-chats.test.ts`.

**Keybinds.** 63 rebindable actions (`lib/keybinds/actions.ts`, 541 lines) in the groups `composer.*`, `profile.*`, `session.*`, `nav.*`, `view.*`, `conversation.*`, `workspace.*`, `appearance.*`, `hud.*`. They persist under `hermes.desktop.keybinds` (`store/keybinds.ts:19`). Plugins add keybinds via `lib/keybinds/plugin-actions.ts`.

**Deep links** (`hermes://`). Parsed in `electron/deep-link-protocol.ts` and handled at `app/contrib/hooks/use-desktop-integrations.ts:762`:
- `mcp/install` (`:767`), `skill` (`:832`), `open/<route>` (`lib/hermes-open-target.ts:163`), `plugin/install`, `blueprint/<id>`, `connections/done`;
- any non-reserved host becomes a plugin route. The reserved list is at `hermes-open-target.ts:20`.

**Slash commands.**
- `lib/desktop-slash-commands.ts` (`DESKTOP_COMMAND_SPECS`, `TS_ONLY_NO_DESKTOP_SURFACE`) and the generated offline fallback `lib/desktop-slash-registry.json` (109 lines, from `scripts/dump_desktop_slash_registry.py`).
- `isDesktopSlashExtensionCommand` must keep skill and quick commands visible in completions (`src/AGENTS.md`).
- Dispatch is `runSlash` in `app/session/hooks/use-prompt-actions/slash.ts`: local first, then `slash.exec`, then a `command.dispatch` fallback.

**JSON-RPC wire.**
- `HermesGateway extends JsonRpcGatewayClient` (`api/client.ts:140`, `shared/json-rpc-gateway.ts:217`) dials `/api/ws` with the subprotocols `hermes-gateway-v1` and `hermes-gateway-ticket.<t>` (`api/canonical-protocol.ts:8-22`).
- The source of truth is the generated `shared/gateway-contract.openrpc.json` and `shared/gateway-contract.generated.ts` (8,053 lines, from `scripts/gen_gateway_contracts.py`): 268 methods, 80 events, 21 server→client requests.
- The renderer sends about 164 method names: approval.*, billing.*, bot_relay.*, clarify.*, commands.catalog, complete.{path,slash}, config.{get,set}, connectors.*, free_tier.*, groups.*, i18n.{catalog,languages}, image.*, onboarding.*, pet.*, profiles.*, projects.*, prompt.{submit,background,btw}, 30 session.* verbs, shared_metrics.*, slash.exec, subagent.*, vault.*, wake.*, and more. The full list is in the fork notes; regenerate it with `rg` over `request*('ns.verb'`.
- It consumes all 77 `BackendGatewayEventMap` events (message.start/delta/complete, thinking/reasoning.delta, tool.*, session.info/title/usage, sessions.changed, …) and 10 client-synthetic events (`shared/gateway-events.ts:31-50`, e.g. `session.replay_gap`, `gateway.reconnecting`).
- Server→client requests: `device.*`, `preview.act/read`, `terminal.read`, `theme.apply/pick`, `vault.*`, `window.read`, `display.install.sudo`.
- Mapping: `api/canonical-protocol.ts:245-325` maps desktop method names onto canonical ones, for example `session.title|archive|compress|rewind|model|branch*` become `session.mutate` and `session.activate` becomes `session.resume`.

**REST.** `hermesApi`/`hermesApiAs` (`api/client.ts:1074,1145`) call 191 distinct `/api/...` literals in 47 prefixes (local-models 18, skills 13, ops 10, audio 10, profiles 9, cron 8, …). Every lifecycle, status or settings call carries `?profile=` (`src/AGENTS.md`).

**Preload bridge.** `window.hermesDesktop`, declared at `global.d.ts:41-896`, has 188 top-level and about 233 nested members. 150 of them are used directly, with 1,109 references. The real source is `electron/preload`, which is outside this subsystem.

**Plugin SDK** (public API for third-party plugins).
- `@hermes/plugin-sdk` is `sdk/index.ts` (1,992 lines, 145 exports), also exposed as `window.__HERMES_PLUGIN_SDK__` (`sdk/index.ts:9`).
- `host.*` is defined at `sdk/index.ts:559-933`. The registry areas are in `sdk/areas.ts` and `app/routes.ts`.
- Runtime plugins load from `$HERMES_HOME/desktop-plugins/<name>/plugin.js` (`contrib/runtime-loader.ts`). Bundled plugins are found by glob (`contrib/plugins.ts:21`).

**Persisted client state.**
- About 190 to 235 distinct localStorage keys under 4 naming schemes: `hermes-desktop-*-v1`, `hermes.desktop.*`, `hermes:*` and `hermes.*`.
- They are read and written through `lib/storage.ts` `readKey/writeKey` and `persistentAtom` (`lib/persisted.ts:72`).
- 69 keys sync to the backend via `/api/ui-preferences` and the `uiPreferences` IPC (`lib/ui-preferences/{keys,sync,outbox}.ts`, 2,638 lines).
- Versioned twins are still read: `sessionTiles.v1`+`v2`, `composer-drafts:v3`+`v4`, `translucency.v1`+`v2`, `inflightTurnJournal.v1`+`v2`.
- Losing these keys loses user layout, drafts and preferences, so they are a migration contract.

**Locale catalog** (§3 i18n).
- 9 bundled locales (`en zh zh-hant ja ar ru fr de es`) with 6,140 dotted keys.
- `locales/_keys.desktop.json` at the repo root is generated from `en.ts` by `scripts/i18n-keys.mjs`. Language packs (`<lang>.desktop.yaml`) are validated against it, and the backend serves them via `i18n.catalog {surface:'desktop'}` (`i18n/backend-packs.ts:1-12`).
- Precedence: base, then redesign overlay, then backend/plugin packs (`DESIGN.md:226-233`).
- Locked strings: `Bot Chat`, and the free-tier copy ban on "guest/anonymous/claim" (`src/AGENTS.md`).

**Design tokens.**
- `app/redesign/tokens/*.css` (11 files, about 860 custom properties, e.g. `color.css` 266, `sidebar.css` 160, `raw.css` 127).
- `styles.css` (4,515 lines, 396 `--ui-*`/`--dt-*`/`--theme-*` properties), plus `bridge.css` mapping portal roles onto the classic names.
- The in-app `#/design-system` page renders them (`DESIGN.md:25-50`). Skins come from the backend (`themes/backend-sync.ts`, `skin.changed`), along with accents and VS Code theme import (`themes/vscode.ts`).

## 3. Module map

**Size table** (`src/`). Source is non-test `.ts/.tsx`; test is `*.test.ts(x)`.

| Dir | Src lines (files) | Test lines (files) | Notes |
|---|---|---|---|
| app | 281,214 (1,145) | 247,456 (992) | features; chat 79k, settings 45k, session 33k, capabilities 31k |
| store | 79,243 (322) | 75,539 (298) | flat nanostores modules, 664 atoms |
| i18n | 77,403 (367) | 2,369 (16) | locale data in TS (below) |
| components | 77,110 (394) | 58,828 (323) | assistant-ui 31k, pane-shell 13k, ui 12k |
| lib | 62,441 (334) | 49,515 (282) | 48.5k flat files plus subfolders |
| plugins | 53,327 (141) | 40,233 (185) | hermes-bots 47k, kanban 6.3k |
| api | 6,255 (17) | 6,760 (48) | REST and RPC wrappers, canonical-protocol |
| test | 3,935 (28) | 217 | harnesses |
| themes | 3,484 | 2,500 | |
| contrib | 3,270 | 3,600 | plugin host |
| sdk | 3,042 | 3,105 | public plugin SDK |
| types | 2,195 | 0 | hand-written wire types (`types/hermes.ts` 1,979) |
| hooks, debug | 1,116; 973 | 691; 0 | |
| root files | 2,411 | 1,831 | `global.d.ts` 2,055, `main.tsx` 170, `hermes.ts` 150 |
| **Total TS** | **657,419** | **492,644** | |
| CSS | 35,543 (81 files) | | 18.3k of it is redesign/portal |
| JSON/JS/other | 4,333 | | `overlay-gaps.json` 2,378, fixtures, runtime plugin JS |
| Assets | 4.9 MB binary | | 34 avif, 5 png, 7 svg, fonts 820 KB |

Across all of `apps/desktop`, test lines total 635.6k: src 492.6k, `electron/` 95.5k, `e2e/` 38.6k, `scripts/` 8.9k.

**i18n: data, not code, but stored as code, with three sources of truth.**
- Each locale's base is 5.3k to 7.6k lines (en 7,354 including 45 `en_*.ts` split files). In `en.ts`, 3,246 of 5,215 lines are plain string literals and 613 are function-valued entries (plural and interpolation).
- `en.ts:2` imports `FIELD_LABELS` from `app/settings/constants`, a code dependency inside the data.
- Source 1: key shape and English values live in `en*.ts`.
- Source 2: the same shape is restated by hand in `types*.ts` (6,213 lines, 635 function signatures). It is derivable as `typeof en`.
- Source 3: `_keys.desktop.json` is generated from `en.ts`.
- Overlays on top:
  - the redesign wording overlay `i18n/redesign/*` (9,300 lines);
  - 50 feature-local copy modules outside `i18n/` (21,193 lines). 42 of them carry their own 9-locale tables, e.g. `app/routines/routines-copy.ts:156-1469`, `plugins/hermes-bots/i18n.ts` 1,793, `redesign-wording.ts` 1,813, `plugins/kanban/i18n.ts` 1,193.
- `overlay-gaps.json` ratchets 2,376 keys (7,518 locale×key pairs) that are known to be untranslated and render English.
- Desktop copy totals about 98.6k lines.

**Dependency direction** (intended): `main.tsx` → `app/*` → `store/*` + `lib/*` → `api/*` → `shared/*`.
Reality: `store/shell-presentation.ts:1-12` exists only to break a cycle between i18n, icons and the app stores. `en.ts` imports from `app/settings`. Plugins import `@/store/*` directly as well as `@hermes/plugin-sdk`.

**Entry and hot startup path.**
1. `index.html:54` loads `entry.ts`.
2. `entry.ts:9` runs `bootRenderer` (`lib/ui-preferences/boot`), which hydrates prefs before any store module evaluates (#145213), then calls `import('./main')`.
3. `main.tsx:1-10` imports 10 side-effect modules. `main.tsx:42-55` runs 11 `install*`/`start*` calls.
4. `main.tsx` mounts `HashRouter > App`, then `app/contrib/surfaces.tsx` and `wiring.tsx`, then `use-gateway-boot.ts` (1,998 lines), which dials the socket.
5. Pages are lazy via `lazyView` (`app/page-views.tsx:8-50`). There are 20 `lazy()` sites in total: shiki, mermaid, embeds, Bot Mode dialogs.

**Biggest units.**
- 101 source files have ≥1,000 lines (184k lines in total).
- 18 files sit at 1,900 to 2,000 lines, packed against the 2,000-line ratchet: `store/session.ts` 1,995, `sdk/index.ts` 1,992, `store/updates.ts` 1,989, `thread/list.tsx` 1,985, `store/projects.ts` 1,984, `app/chat/sidebar/index.tsx` 1,984, …
- The largest:
  - `use-session-actions/index.ts` 3,265: one hook, 17 callbacks. `resumeSession` alone spans `:1106-2471`, 1,365 lines with 21 `isCurrentResume()` re-checks.
  - `store/session-states.ts` 2,999
  - `store/gateway.ts` 2,305
  - `use-session-actions/utils.ts` 2,273 (the transcript merge engine)
  - `pane-shell/tree/store.ts` 2,257
  - `use-gateway-boot.ts` 1,998
- `use-session-actions/` holds 37 helper modules (15.0k lines). `use-prompt-actions/` is 9.5k source against 15.9k test.

**Component library.**
- `components/ui/` has 132 files (11.9k source), radix-based: one `Button`, `Dialog`, `Sheet`, `ConfirmDialog`, `Loader`, `ErrorState`, …
- `DESIGN.md` (2,308 lines) is the contract. It tracks known drift as rows U6 to U20 (`DESIGN.md:1611-1633`).
- Icon sets: tabler, lucide, pixelarticons, simple-icons, plus a codicon component. 84 runtime dependencies (`package.json`).

## 4. State and lifecycles

**Three state systems side by side:**
- nanostores: 664 atoms in `store/`, 187 elsewhere;
- React ref Maps: 210 `new Map`/`useRef<Map>` in `app/session` + `store`;
- react-query: 171 sites and 78 query keys, e.g. `['session-picker','sessions']` beside `['command-palette','sessions']`.

**Session state owners.**
- `store/session.ts:986-1194` holds the global and draft atoms: `$connection`, `$gatewayState`, `$sessions`, `$cronSessions`, `$messagingSessions`, `$activeSessionId`, `$messages`, `$busy`, `$awaitingResponse`, and the draft model and cwd.
- `store/session-states.ts:125`: `$sessionStates: Record<runtimeId, ClientSessionState>`, a "view mirror" (`:1-17`) of `sessionStateByRuntimeIdRef` in `app/session/hooks/use-session-state-cache.ts`. The same file owns tiles (`$sessionTiles` `:1382`, key `hermes.desktop.sessionTiles.v2` `:1258`) and runtime→owner routing (`:1578-1830`).
- `store/gateway.ts`: the socket registry, a primary plus one secondary per (connectionId, profile), held in an HMR-survivor container (`:95-101`).

**Streaming path for one assistant delta, wire to pixels:**
1. `shared/json-rpc-channel.ts:282` `handleFrame`
2. `shared/json-rpc-gateway.ts:645` `handleEvent`: replay hold and seq watermark
3. `api/client.ts:170`: canonical prompt adaptation
4. `use-gateway-boot.ts:1335` `onEvent`: owner stamp, cross-socket dedupe (`app/gateway/gateway-event-dedupe.ts`)
5. `wiring.tsx:937`: plugins first (`contrib/events.ts:50`)
6. `use-message-stream/gateway-event/index.ts:162`: session routing, execution-authority fence (`:105`, `lib/execution-authority.ts`), straggler drop (`:241-262`), 13 ordered handlers
7. `message-stream.ts:283`
8. `use-message-stream/index.ts:573` `appendAssistantDelta`: segment-cursor dedupe, then `queueDelta` (`:494`), then an adaptive flush (`:399`, 40 ms base, 3× measured cost), then `mutateStream` (`:186`)
9. `use-session-state-cache.ts:532` `updateSessionState`: ref Map, then `persistInFlightTurnState` (localStorage journal, ≤ every 400 ms, `lib/inflight-turn-journal.ts:1499`), then `publishSessionState` (`session-states.ts:943`), then an rAF `flushPendingViewState` (`:366`) into `$messages`
10. `app/chat/session-view.tsx:84-95`: the slice wins once one exists
11. `app/chat/runtime-repository.ts:27`
12. `lib/incremental-external-store-runtime.ts:260`, a fork of assistant-ui internals from `@assistant-ui/core/internal`
13. `components/assistant-ui/thread`

That is about 13 hops and 6 dedupe/fence layers.

**Persisted state:**
- the localStorage keys above;
- the in-flight turn journal (`lib/inflight-turn-journal.ts`, 1,801 lines, 8d8d1d61fe "crash-survivable in-flight turn journal"; it covers "backend died too", `:14-27`);
- the transcript tail cache (`store/transcript-tail-cache.ts`) and the sidebar snapshot (`store/sidebar-snapshot.ts`);
- the layout tree (`pane-shell/tree/store.ts:69`, which deletes the `layoutTree.v1` key at import, `:65`).
Nothing goes to SQLite. The backend owns sessions.

**State machines.**
- **Socket** (`shared/json-rpc-gateway.ts:18`): `idle → connecting → open → closed|error`. `connect` is a no-op when open or connecting (`:396`). A connect timeout closes the half-open socket.
- **Reconnect, two ladders:**
  - primary: closure variables in `use-gateway-boot.ts` (`scheduleReconnect` `:719`, guarded by reauth error, wake recovery, an existing timer, already open, and `$gatewaySwitching`);
  - secondary: `Secondary` entries in `store/gateway.ts:733`, with cooldowns and Cloud sleep gating;
  - both use `shared/reconnect-backoff.ts` (300 ms base, 15 s cap, jitter, reset after 5 s open, `:32`).
- **Resync, both strategies always run:**
  - (a) lossless seq replay: `client.hello` resumed handshake or `session.events.since`; a gap emits `session.replay_gap`, handled at `gateway-event/lifecycle.ts:303`; cursors are capped at 256 (`json-rpc-gateway.ts:187`);
  - (b) a renderer reset on every primary reconnect (`use-gateway-boot.ts:631-715`): drop tile bindings, clear busy flags, refetch config and sessions. The secondary equivalent is `store/gateway.ts:574-579`.
- **Turn lifecycle:** there is no explicit machine. `ClientSessionState` (`app/types.ts:153-235`, 36 fields) encodes it in 13 flags: `busy`, `awaitingResponse`, `streamId`, `sawAssistantPayload`, `adoptedRunningTurn`, `interrupted`, `interimBoundaryPending`, `needsInput`, `turnLive`, `heartbeatSettledStreamId`, `streamTurnId`, `turnAdmissionId`, `turnAnchorId`. A turn settles by any of:
  - `message.complete`
  - `session.info busy:false` ("the ONLY settle signal when message.complete never fires", `gateway-event/session-info.ts:616-760`)
  - a 45 s silence probe or a 5 min watchdog (`session-states.ts:361-370`)
  - the reconnect reset
- **Shell:** `$shellChoice` ∈ {null, true, false} × `$shellForced` ∈ {null, true, false} × release flag (`shell-variant.ts:39-64`).

**Implicit invariants that are not enforced in one place:**
- A new `ChatMessage` object per change, because the runtime repository caches by identity in a WeakMap (`store/reactions.ts:33-36`).
- Runtime id equals stored id on the canonical wire only (381876c642, `session-states.ts:2026-2034`). Elsewhere 2,140 references to `runtimeId`/`storedSessionId` keep the mapping.
- Every profile-scoped REST call must carry `?profile=`; 9 different request helpers each enforce this (§5).
- Stores must not read localStorage before `bootRenderer` hydrates (`entry.ts:1-5`). This is enforced only by import order.
- Busy flags must be re-asserted after reconnect (comment cites #53902/#73082).

## 5. Bloat map (ranked by estimated lines saved)

1. **Two shells (classic + portal/redesign): about 30-50k source, about 29k test, about 18k CSS.**
   - 186 non-test files have portal or redesign in the name (67.2k source lines, 28.7k test). 164 files branch with 309 checks of `usePortalShell`/`$portalShell`/`rendersPortalShell`. 50 CSS files key on `[data-shell]`.
   - Pairs (classic → redesign):

     | Area | Classic | Redesign |
     |---|---|---|
     | Sidebar | `app/chat/sidebar/index.tsx` + `profile-switcher.tsx` | `app/chat/sidebar/portal/` (9.3k to 12.8k) |
     | Projects | `store/projects.ts` + `sidebar/projects/` (6.4k) | `store/portal-projects*.ts` (5.7k) |
     | Connectors | classic directory (about 7.9k) | `capabilities/connectors/redesign/` (10.3k) |
     | Scheduling | Cron (2.8k) | Routines (5.3k) |
     | Artifacts | Artifacts (1.7k) | Library (1.8k) |
     | Settings | classic Settings | agent-settings (8.3k) |
     | Wording | base catalog | overlays (10.7k) |

   - Keeping one shell is a product decision; both are reachable today (§2).
2. **Transcript held in 8 copies and the merge engine they need: about 15-20k.** This is a guess based on file sizes.
   - The copies: ref Map, `$sessionStates`, `$messages`, the assistant-ui repository, `store/transcript-tail.ts`, `transcript-tail-cache.ts` (its own comment says the two "are never cross-read", `:20-25`), the inflight journal, and the history window.
   - The merge engine: `use-session-actions/utils.ts` (2,273), about 12 reconcile helpers in `use-session-actions/` (part of 15.0k), `lib/chat-messages/reconciliation.ts` (827), and most of `resumeSession` (1,365 lines).
3. **Legacy-wire compatibility: about 5-10k.**
   - `GatewaySessionWire = 'canonical'|'legacy'` (`api/client.ts:131`).
   - `api/canonical-protocol.ts` (808 lines) translates desktop names to canonical ones (`:245-325`).
   - The runtime↔stored id mapping is needed only by the legacy wire.
   - 752 "legacy/older backend" mentions in 154 files. One example: `i18n/backend-packs.ts:9-11`, "older gateways predate both methods".
4. **i18n restated: about 6k deletable plus about 21k foldable.**
   - `types*.ts` (6.2k) can be derived from `en`.
   - The 42 feature-local 9-locale tables (20.6k) move into the catalog. The data survives; the per-module boilerplate and duplicate `Record<BundledLocale,…>` scaffolding go.
   - If one shell wins, the redesign overlay system (`i18n/redesign` 9.3k + `redesign-wording.ts` 1.8k) collapses into the base catalog.
5. **Session rows in 11 caches: about 3-5k.**
   - `$sessions`, `$cronSessions`, `$messagingSessions`, `$unlistedSessionOwnerRows` (`session.ts`), `$projectTree`, 5 `$portal*Sessions` atoms, the sidebar snapshot, and 2 react-query caches.
   - `ownerLookupSessionRows` (`session.ts:1124`) and `knownOwnerForSession` (`session-states.ts:1654`) union them.
6. **Nine request-routing helpers: about 1-2k.**
   - `requestGateway` is redefined locally 15 times, e.g. `use-gateway-request.ts:156`, `slash.ts:260`, `plugins-tab.tsx:655,879`.
   - The others: `requestGatewayForAgent` (`store/gateway.ts:1067`), `requestForBot` (`hermes-bots/routing.ts:244`), `requestForOwnedSession` (`session-states.ts:1756`), `requestForSessionProfile` (`session-request-router.ts:232`), `requestGatewayForProfile` (`gateway.ts:999`), `requestGatewayForActiveRoute`, `requestOnboardingGateway`, `requestPluginProfile`.
   - Plus 73 raw `.request(` calls and 19 `fetch(` calls.
7. **Hand-written wire types next to the generated contract: about 2k.** `types/hermes.ts` (1,979 lines, 144 exported types) restates payloads that `shared/gateway-contract.generated.ts` defines. 7 names collide (`ProjectInfo`, `SessionResumeResult`, `McpServerSummary`, …: `comm` of the two export lists). The generated file is used only inside `shared/`.
8. **Dead and test-only code (knip 6, real import graph; config in `_refs/tmp/desktop-knip/repo/apps/desktop/knip.json`):**
   - With tests as entries: 9 files (692 lines) are unreferenced. Examples: `app/chat/short-session-hang-repro.tsx` 388, `components/chat/terminal-output.tsx` 65, `app/right-sidebar/review/churn-bar.tsx` 59, `components/overlay-error-boundary.tsx` 44. (`debug/dev-only.noop.ts` is a false positive: it is a vite alias, `vite.config.ts:88`.)
   - In production mode: 38 non-test files are unreachable from `entry.ts` (4,947 lines). About 3.3k of those are test harnesses in non-test filenames (fork count: 43 helpers, 6,736 lines in total). About 1.6k is production code only tests import:
     - `app/settings/billing/use-charge-poller.ts` 358, orphaned by ae2c82d1a4;
     - `app/capabilities/plugins/plugin-settings-form.tsx` 299, superseded by `app/settings/plugin-settings-form.tsx` in ea0e4299ec;
     - `plugins/hermes-bots/pet.tsx` 269;
     - `lib/quick-entry-submission.ts` 208;
     - `app/overlays/page-toolbar.tsx` 123;
     - `app/shell/portal-session-tab.tsx` 113.
   - 821 unused exports and 388 unused types even with tests counted; 1,807 exports are unused by production code. `sdk/index.ts` accounts for 132, and those are public API, not dead.
   - Real dead mass is small, because the code is wired; the bloat is parallelism.
9. **Smaller duplicates, about 2k combined** (jscpd: copy-paste is only 0.24 to 0.88% of 541k lines):
   - `assistant-ui/github-pr-link.tsx` (526) and `linear-issue-link.tsx` (620) are the same card.
   - 4 Streamdown setups: `markdown-text.tsx:875`, `compact-markdown.tsx:110`, `right-rail/preview-file.tsx:509`, `group-chat-view.tsx:1530`.
   - 7 duration formatters with *different visible output*: "1m05s" `group-room-status.ts:159`, "1:05" `activity-timer.ts:31`, "1m 5s" `turn-work-fold.tsx:222`, `lib/statusbar.tsx:8`, … The rewrite must pick one per surface deliberately.
   - Dialog shells: `ui/dialog`, `sheet` + `sheet-motion` (1.1k), `overlay-view`, plus 5 direct radix users.
   - Icon libraries: 4.
   - DnD stacks: 2 (`@dnd-kit` in 10 files, `react-dnd` via `react-arborist`).
   - YAML libraries: 2 (`js-yaml`, `yaml`).
10. **Comment archaeology.** 1,488 issue references (`#NNNNN`) in non-test comments. Patch-vocabulary counts: "stale" 342, "fence" 115, "latch" 77, "race" 64.

**Tests: 626k lines in `apps/desktop`, 2,797 files, 22,046 cases, no snapshots.**
Classified per file by `scripts/classify.py` from the vi.mock, vi.fn, render and readFileSync counts:

| Bucket | Lines | Share |
|---|---|---|
| pure (no `vi.mock`, ≤3 `vi.fn`) | 177.7k | 28.4% (src 100k, electron 70k) |
| mock-heavy + render | 145.1k | 23.2% |
| render, light mocks | 124.9k | 19.9% |
| light mocks, no render | 82.1k | 13.1% |
| mock-heavy, no render | 57.6k | 9.2% |
| e2e playwright | 31.4k | 5.0% |
| source-reading change-detectors | 7.6k | 1.2% (e.g. `app/redesign/portal-status-bar.test.tsx:595`) |

- Mock-heavy totals 203k lines (32%), or 40% of the 493k test lines in `src`.
- The most-mocked modules: `@/hermes` 243, `@hermes/plugin-sdk` 156, `@/store/gateway` 127.
- In 377 files (82k lines), ≥40% of `expect`s check mock calls.
- Worth porting as behaviour contracts (about 46%): `store/session-delta-patch.test.ts`, `store/session-states.test.ts`, `lib/inflight-turn-journal.test.ts`, `lib/desktop-slash-commands.test.ts`, `use-session-actions/utils.test.ts`, `electron/connection-registry.test.ts`, and the Bot Mode `canonical-chat-*` trio (keep the scenarios and re-host them on a real store).
- `use-session-actions.test.tsx` (7,244 lines, 134 cases) mocks only 4 modules. Its `it(...)` names are a catalogue of the transcript bug classes and the best seed for property tests.
- Delete examples:
  - `app/contrib/wiring-background-queue-drain.test.tsx`: 57 `vi.mock` for 2 cases;
  - `app/contrib/surfaces*.test.tsx`: 17 to 19 mocks, 1 case each;
  - `use-composer-voice.test.tsx`: 18 mocks, 1 case.

## 6. Conflicts

- **Active profile, two atoms.** `$activeGatewayRoute` (`store/gateway.ts:113`, whose comment at `:107-112` claims it is the single writer) and `$activeGatewayProfile` (`store/profile.ts:345`) are synced by `use-gateway-boot.ts:1240-1250`. That sync exists because they diverged before (#89206). `$activeGatewayProfile` still has 9 `.set(` sites (`rg` count).
- **Projects, two stores.** Classic `$projects`/`$projectTree` come over RPC `projects.*`. Redesign `$portalAgentProjects` lives in localStorage (`hermes.desktop.portalSidebar.agentProjects.v1`) and is synced to the backend by `portal-projects-sync.ts` (1,754 lines; 3f8fc885c4). There are two truths for one concept.
- **Busy/turn state, two copies.** The globals `$busy`/`$awaitingResponse`/`$turnStartedAt` and `ClientSessionState.busy/…` are mirrored by `flushPendingViewState` (`use-session-state-cache.ts:447-455`).
- **Tiles, two copies.** `$sessionTiles` (`sessionTiles.v2`) and the pane layout tree (`TILE_PANE_PREFIX` ids) are persisted separately. Order is derived from the tree (`session-tile-order.ts`).
- **Reactions, four layers.** Slice `message.reactions`, `$messages` writes (`store/reactions.ts:38`), `$localReactions`, and `$agentReactions` (`store/reactions-local.ts`).
- **Resync, two strategies.** Shared seq replay (`shared/json-rpc-gateway.ts:750-1100`) and the renderer reset on reconnect (`use-gateway-boot.ts:631-715`). Neither checks whether the other already covered the gap.
- **Push and poll for the same lists.** `sessions.changed`/`cron.changed` events and backstop polls (`app/contrib/hooks/use-background-sync.ts:827-858`): cron 30 s / 5 min, messaging 10 s, live status 1.5 s. 67 `setInterval` sites.
- **Wire types, two sources.** Hand-written `types/hermes.ts` and the generated `shared/gateway-contract.generated.ts`.
- **Preferences, two homes.** localStorage and backend `/api/ui-preferences` (69 synced keys, `lib/ui-preferences/outbox.ts`). The rest of the keys live only on the machine.
- **Locale truth, three places.** `en.ts`, `types.ts`, and the generated `_keys.desktop.json`, plus backend packs layered at runtime.
- **Session identity, two ids.** runtime id and stored id, with `rekeySessionTile`, `$activeSessionStoredIdRotation` and lineage aliases. The canonical wire has already unified them.

## 7. Misaligned execution

- **`$messages`-only writes never paint for a live session.**
  - Since c489480cbb the primary pane reads the slice whenever one exists (`app/chat/session-view.tsx:80-95`, "Once a session HAS a slice, that slice is authoritative"). `setMessages` writes only `$messages` (`store/session.ts:1664`).
  - Callers that therefore no-op visually on a live session: optimistic reactions (`store/reactions.ts:38`, verified), agent reactions (`gateway-event/desktop-bridge.ts:93`), stop with no id (`use-prompt-actions/index.ts:871`), `clearErrorIn` (`wiring.tsx:905`), and the view-only error path (`use-session-state-cache.ts:400-439`).
  - Reactions were patched with a separate overlay (`reactions-local.ts`) rather than fixed at the write. The others are inferred from code, not reproduced.
- **A fix with no caller.** ee82f20474 "fix(desktop): prove quick entry prompt acceptance" added `lib/quick-entry-submission.ts` (206 lines) plus its test and no import. Today `rg -l quick-entry-submission apps/desktop` lists only the test.
- **Orphaned feature code.** `use-charge-poller.ts` (358 lines) lost its last importer in ae2c82d1a4, when billing moved to the Portal, but the hook and its test still ship. `app/capabilities/plugins/plugin-settings-form.tsx` is a stale fork of `app/settings/plugin-settings-form.tsx` (230-line diff); only its own test imports it.
- **Reset on every reconnect regardless of replay.** `use-gateway-boot.ts:631-662` clears busy flags and drops bindings even on a same-process reconnect that lossless replay already covered. 381876c642 had to carve out canonical bindings after the reset caused status-stack flicker.
- **The single-writer comment is false** (`store/gateway.ts:107-112`; see §6).
- **A "dev hot-reload" shape guard in the production store** (`store/gateway.ts:95-101`, `app/gateway/hooks/gateway-hmr-survivor.ts`).
- **A stale comment.** `SpawnPriority` (`store/gateway.ts:84-90`) says it changes "nothing about the dial", but it gates cooldowns and reauth rethrow (`:687-727`).
- **Ratchet gaming.** 18 files sit at 1,900 to 2,000 lines and 18 `health: allow` waivers exist. File boundaries follow the lint cap, not the domain: `use-session-actions/index.ts` vs `utils.ts`, and `en.ts` split into 45 `en_*.ts`.

## 8. Performance

Shipped baseline: `apps/desktop/scripts/perf/baseline.json`, darwin-arm64, production renderer, median of 5, 2026-07-27.

| Scenario | Numbers |
|---|---|
| Cold start (warm V8 cache) | `spawn_to_cdp` 606 ms, `dom_interactive` 324 ms, `dom_content_loaded` 574 ms, `nav_to_read` 721 ms; a fresh profile adds about 400 ms |
| Stream | frame p95 22 ms, 1 long task (67 ms) |
| Keystroke | p50 2.1 ms, p95 8.7 ms, p99 16.9 ms |
| Transcript mount | 145 ms (82 ms long task) |
| Render churn | 1,704 wasted of 8,221 renders (21%), 1,352 commits |

I could not re-measure: there are no `node_modules` in the baseline, and the brief forbids installing there.

**Startup work:**
- `entry.ts` hydrates preferences, then imports `main.tsx`.
- `main.tsx` evaluates 10 side-effect imports and 11 installers: clipboard shim, cloud sign-in listener, IME guard, selection colours, tab title, ui-preferences sync, shell attribute, sidebar snapshot, portal boot attributes, visitor access, titlebar band.
- It also starts the terminal font prewarm and the terminal workspace preload (`main.tsx:42-55,129-131`).
- Both token systems load: `styles.css` (4,515 lines) and `app/redesign/tokens/index.css`.

**Hot paths:**
- Each delta passes 6 dedupe/fence layers and 13 hops (§4), plus a localStorage journal write at most every 400 ms per running session (`inflight-turn-journal.ts`).
- Owner lookup unions 11 row lists (`session.ts:1124`).
- `resumeSession` reconciles up to 7 transcript sources.
- Background polls total 67 `setInterval` sites (§6).

**Heavy dependencies:** shiki (lazy), mermaid (lazy), xterm + webgl, codemirror, katex, `@novnc/novnc`, d3-force (starmap), 4 icon packs, `motion`, react-query.

**Subprocess spawns:** none in the renderer; they live in electron main (another subsystem).

## 9. Proposed shape

**Core types first** (branded, discriminated):
- `SessionId` (one id; drop the runtime/stored split with the legacy wire), `ProfileId`, `ConnectionId`, `Owner = {connection, profile}`.
- `Message = {id, role, parts: Part[]}`, where `Part` is a union over `kind`: text, reasoning, tool{call, result, status}, image, embed, notice.
- `Turn`, a union over `phase`:
  - `idle`
  - `submitting{requestId}`
  - `streaming{turnId, seq}`
  - `awaiting{request: Approval|Clarify|Secret}`
  - `settling`
  - `failed{error}`
  - This replaces the 13 flags in `ClientSessionState`.
- `Link`, a union over `phase`: `idle | dialing | open{epoch} | backoff{attempt, at} | reauth`. One machine is used for every socket.
- `SessionRow`: one normalized map keyed by `SessionId`. Every list (sidebar, cron, messaging, project, palette) is a selector over it.
- `Route` as a union of the 15 routes plus plugin routes.

**Modules** (rough lines):

| Module | Job | Lines |
|---|---|---|
| `transport/` | rpc client generated from `gateway-contract.openrpc.json` (typed method→params→result), one reconnect ladder, seq replay as the only resync, owner-routed `request(owner, method, params)` replacing all 9 helpers | 3k |
| `state/sessions.ts` | normalized rows plus selectors; push-driven, with one backstop poll | 1.5k |
| `state/transcript.ts` | **pure** `reduce(Transcript, GatewayEvent) → Transcript`, one store per `SessionId`; resume = paint durable tail, then `session.resume` snapshot, then replay | 3k (merge engine gone) |
| `state/turn.ts` | the `Turn` machine with exhaustive transitions (TLA+/fast-check target) | 0.8k |
| `state/prefs.ts` | one `persisted(key, schema)` helper, one key scheme, a migration table for the old keys (§2), ui-preferences sync | 1.5k |
| `api/` | REST via one `hermesApi(owner, path)` plus generated types | 2k |
| `ui/` | primitives from `components/ui` (one Dialog, one Button, one Markdown, one duration formatter per surface) | 9k |
| `features/*` | chat, composer, settings, capabilities, messaging, routines, library, palette, panes, right sidebar, HUD/quick/pet/wake windows, onboarding, billing, updates | about 180-220k (today about 380k incl. both shells) |
| `plugins/` | SDK (keep `sdk/index.ts` surface 1-to-1) plus Bot Mode plus kanban | 40k (Bot Mode loses its private request/i18n layers) |
| `i18n/` | JSON (or TS `as const`) catalog per locale, `en` as the single source; types via `typeof en`; feature copy folded in; `_keys.desktop.json` still generated | about 55-65k data, about 1k code |

**Target:** about 280-320k lines of TS code plus about 60k lines of locale data, against 657k today, i.e. -50% or more.
- This assumes one shell ships. Keeping both adds about 30-50k.
- Tests: about 120-150k, from the behaviour-contract half plus property tests over `reduce` and the `Turn`/`Link` machines, seeded from the `it(...)` names in `use-session-actions.test.tsx` and `use-prompt-actions/index.test.tsx`.

**Contracts that constrain the design:**
- the route paths and `?tab=`/`?win=`/`?shell=` params;
- the localStorage keys, which need migration and not loss;
- the `window.hermesDesktop` bridge;
- the plugin SDK surface and registry areas, plus the runtime plugin path;
- the deep-link grammar;
- the 6,140 locale keys (language packs validate against them);
- Bot Mode identity by `Bot Chat` title;
- slash dispositions;
- keybind action ids (persisted user rebinds);
- the generated wire contract.

**Decisions for the lead:**
- (a) Drop classic or keep it. Classic is user-selectable today.
- (b) Drop the legacy wire. This requires canonical gateways everywhere.
- (c) Keep the crash journal, or rely on the backend `inflight` snapshot. The journal exists only for "backend died too".
