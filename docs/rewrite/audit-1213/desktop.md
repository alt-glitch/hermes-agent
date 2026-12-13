# Desktop audit (Electron app, Portal layout) — 2026-12-13

Rewrite: `/home/dev/workspaces/hermes-agent` at `1c755887ac` (HEAD, rewrite/first-principles). Main checkout left untouched (`git status --porcelain | wc -l` = 26 before and after).
Reference: `main` = `770108ef16`, the read-only checkout `/home/dev/workspaces/_refs/hermes-baseline`. **This is the newest main.** Both `refs/heads/main` and `origin/HEAD` point at `770108ef16` (`git for-each-ref`). `_refs/tmp/compat/mainwt` is not main: it holds rewrite commit `65359fdc64`. The baseline already has the Portal redesign: 68 files in `apps/desktop/src/app/redesign/`, the `redesign-*.png` captures in `apps/desktop/docs/images/`, and the last Portal fix `e7dc7bed09`. Verified.

Every claim is labelled **V** (verified: I ran it or read the code during this audit), **R** (reported, with its source) or **I** (inferred).

## How I verified (exact commands, all writes under `_refs/tmp/audit-1213/desktop/`)

1. Exported HEAD without touching the checkout: `git archive HEAD apps/desktop packages tests/e2e src sdk package.json pnpm-workspace.yaml tsconfig.base.json justfile pyproject.toml locales skills plugins optional-skills | tar -x -C …/desktop/repo`. I symlinked `node_modules` and `.venv` into the export. `PYTHONPATH` pointed at the exported `src`, so the backend was HEAD, not the dirty working tree.
2. Built HEAD inside the export: `bun --no-install scripts/build.ts && cd src && vite build --config vite.config.ts` → rc 0. I did not rebuild the repo's own `apps/desktop/dist`. That build dates from 2026-12-12 07:39 and 09:52, which is stale against HEAD.
3. **Desktop property and integration tests** (main process, IPC, windows, updates, connections, workspace): `bun --no-install test tests/property tests/integration` → **581 pass, 2 skip, 0 fail, 123 files, 56 s**. V
4. **Portal E2E in Electron against the real HEAD backend and a scripted provider** (`xvfb-run -a bun --no-install test --timeout 120000 tests/e2e/<files>`, with `DESKTOP_UI_TEST_TMP` in scratch):
   - batch 1 (settings, navigation, conversation, bots): **49 pass, 0 fail, 261 s**. V
   - batch 2 (messaging, capabilities, workspace, markdown-table, approval, menus, palette, updates): **89 pass, 0 fail, 419 s**. V
   - Total **138/138** across 12 of the 74 E2E files. The other 62 were not run (see Not checked).
5. **Visual comparison against main's golden captures**: `vite build --mode judge --outDir …/renderer-judge`, then `bun --no-install scripts/contracts/desktop/judge.ts compare --target new --dist …/renderer-judge --out …/judge-out`. Result: **MATCH: 12 of 250**. Portal captures: **6 of 120 match**. All six are the overlay and wake-indicator windows. 9 of 120 are structure-equal, and 5 were never captured (3 drive the retired Classic/Portal switch, 2 time out typing into "Search appearance…"). Portal pixel differences: 11 at 0 %, 39 under 1 %, 36 at 1–3 %, 26 at 3–10 %, 3 at 10 % or more (secondary window and relay pop-out, about 11 %). All 15 Portal routes differ in structure. Diff images and structure diffs are in `…/desktop/judge-out/`. V
6. Most other states below come from reading code under `apps/desktop/{main,preload,ipc,src}` and main's `apps/desktop/{electron,src}`. V (code read)

The latest earlier desktop E2E logs are `_refs/tmp/desktop/e2e-312ffb8e7c.log` and `e2e-918361adba.log` (2026-12-11), plus per-test homes `_refs/tmp/desktop.*` (2026-12-12 15:21) that have no aggregate log. The supervisor's latest route comparison is `.hermes/rewrite-audit/portal-02bddcf34b/`, 503 commits before HEAD. Galleries: `portal-00153e5ae5/` and `portal-gallery-20261212/` (four `*-fail.png`: gateway add, kanban attachment, plugin, review, plus a routines stale editor). R

## Numbers

| Metric | Value | Source |
|---|---|---|
| Desktop code, rewrite | src 638 files / 108,132 lines (154 test files, 32,660 lines, are under `src/tests`); main process 109 / 17,210; preload 4 / 207; ipc 23 / 2,590; `tests/` 83 / 12,518 | V `find … \| wc -l` |
| Desktop code, main | src 2,833 non-test files / 657,419 lines (2,206 test files); electron 416 / 103,437 (442 tests) | V |
| Backend operations main's desktop uses | 565 (224 rpc, 249 REST, 20 server requests, 72 events) in 48 groups; plus 307 preload IPC channels in 124 namespaces | R `contracts/desktop/INVENTORY-GENERATED.md`; V `operations.tsv` counts |
| Rewrite wire | 222 typed methods (`packages/wire/src/contract.ts` `METHODS`), 23 event kinds (`Event` union); the renderer calls about 198 distinct methods | V |
| Rewrite IPC | 163 channels in 34 namespaces (`apps/desktop/ipc/channels.ts` and `features/*`) | V |
| Group coverage of main's backend surface | **40 of 48 groups have a working counterpart on the new wire or IPC.** No counterpart: local models (18 ops), shared-metrics telemetry (12), `llm.oneshot`, `actions/{name}/status`, `reload.env`, the device computer-use trio (replaced by `display.*`, a different design), and Hermes cloud agents/machines on the wire (main-process `connections/cloud.ts` covers part of it). Of the 40, about 22 cover only part of the group: bots 13 methods vs main's 47, MCP 8 vs 17, voice 7 vs 17, pets 4 vs 17, vault 4 vs 12, subagents 2 plus events vs 12, toolsets 3 vs 12, billing 1 vs 11, maintenance 2 vs 13, messaging 7 vs 28. Operation-level coverage is not meaningful: the protocol was redesigned, so one new method often replaces several old ones. | V (my mapping, method lists in `…/desktop/new-methods.txt`). The inventory's own figure of "21 of 48 groups mapped" is stale; it uses name matching only and misses mcp, skills and others. |
| Pages | 17 route names; 15 have a view. `design-system` and `move-to-cloud` have none (`app/pages.tsx` `VIEWS`) | V |
| Desktop inventory | 1,605 rows: 6 proven, 571 built, 1,028 absent (a rough detector) | R `INVENTORY-GENERATED.md` |
| E2E tests in the rewrite | 74 files under `src/tests/e2e` (about 292 `test(` sites, 162 of them `portal:`), plus 15 main-process E2E files under `tests/e2e`. Main had 146 Playwright specs. | V grep; R inventory |
| Dead Classic branches | 47 `'classic'`/`=== 'portal'` sites in 25 files, although `lookFrom` always returns `shell: 'portal'` (`app/services.ts:156`) | V |
| Swallowed promise errors | 47 `.catch(() => undefined)` or empty `catch {}` sites in desktop non-test code | V grep |
| Lint suppressions | 49 in desktop non-test code. RELEASE reports 33 host and 19 renderer, over baselines of 20 and 12, at `8b81811b2d`. | V grep; R `RELEASE.md` |
| `as` casts (excluding `as const`) | about 83; `any` 2 | V grep (approximate) |
| Files over 500 lines | 17. The largest are `src/judge/fake-wire.ts` (1,048), `shell/portal/chats-panel.tsx` (788), `panes/tabs.ts` (707), `main/app.ts` (632) | V |
| Locales | 11 catalogs (ar, de, en, es, fr, ja, ko, pt, ru, zh, zh-hant), about 9,055 English leaves | V |

## Capability table (built from main's desktop: routes, redesign components, electron modules, settings sections, operation groups)

State key: verified / built-unverified / partial / stubbed / missing / out of scope / intentionally different. "Visual" is the judge result for the matching Portal capture at HEAD.

### Portal shell and navigation
| # | Capability | State | Evidence |
|---|---|---|---|
| 1 | Navigation rail (Chats, Agents, Connections, Hermes Market, Library, Routines, Inbox, Notifications, Settings, search, collapse) | verified (function); visual differs | V navigation e2e (4 tests) passed. The rail's aria matches main in `routes-portal/*`; the pixel differences are elsewhere. |
| 2 | Chats panel (pinned, agents by machine, chat rows, filters, search, New chat with agent picker) | verified (function); visual differs | V conversation, bots and navigation e2e passed. `routes-portal/chat` is 2.4 % off with a structure difference: the rewrite adds a per-agent date group ("Earlier this week") and an agent overflow `…`. |
| 3 | Non-chat pages use the full stage beside the rail (Messaging, Hermes Market, Connections, …) | **partial / different** | V `judge-out/routes-portal/messaging.structure.diff`: the rewrite keeps the Chats panel and conversation tabs where main draws the page across the whole area. The market page uses a native `<select>` for "Configuring", has no Discover/Official catalogue hero and no "Installed n" filter (compare `capabilities.png` with `capabilities.actual.png`). Also reported in `RELEASE.md` "Desktop checks". |
| 4 | Conversation tabs, tab overflow, new tab, split/zones, layout editor | built-unverified (reported verified) | V code `panes/*` (tabs, zones, zone-editor, tab-overflow). `chat-tabs.e2e.test.ts` exists; I did not run it. Navigation e2e covers the docked layout and divider. |
| 5 | Status bar (Home, Smart/approval mode, version, panel toggle), context meter | built; visual differs | V `shell/portal/status-bar.tsx`. The judge shows the same items with different glyphs and spacing. |
| 6 | Starmap (memory graph) | **stubbed** | V `src/starmap/starmap-page.tsx` always draws main's empty state: "The wire has no graph read yet (waiting on rpc)". |
| 7 | Design System page | missing | V no view in `app/pages.tsx`. It is a design-reference page in main, so user impact is low. |
| 8 | Onboarding / first run (splash, provider setup, starter ideas, tray tour) | partial | V judge `first-run-portal/first-launch` is 4.7 % off with a structure difference. `setup.e2e.test.ts` and the `tests/e2e/first-run.test.ts` and `clean-install.test.ts` files exist and were not run. The inventory finds 0 of 39 onboarding rows (R). |
| 9 | Classic retired; Classic preference migrates to Portal with other preferences intact | verified | V `settings.e2e` "a saved legacy layout preference migrates without changing other preferences" passed. Classic shell files were deleted in `b0569fc5e7`. Quality debt: 47 dead Classic branches remain (see quality issues). |

### Conversation and transcript
| # | Capability | State | Evidence |
|---|---|---|---|
| 10 | Send, stream reasoning, tool call, settle the answer | verified | V conversation e2e passed. |
| 11 | Markdown (GFM, streaming repair), code highlighting, math | verified (tables); built (math, highlight) | V `conversation/markdown.tsx` uses `streamdown`; `highlighter.ts` uses `shiki`; `math.ts` uses `katex` and `remark-math`. These are mature libraries with no hand-rolled replacement. `markdown-table.e2e` passed. Math and highlighting are covered only by the judge's `flow-send` captures, which mismatch. |
| 12 | Tool-call rows, approvals and clarify questions (Enter/Space semantics, session/persistent grants) | verified; intentionally different shortcut rules | V approval e2e passed. Intentional difference: REASONS.md row "Desktop approval shortcuts". |
| 13 | Images, attachments, artifacts, media embeds, PDF preview | built-unverified | V code `artifacts/*`, `composer/attachments.tsx`, `workspace/pdf-preview.tsx`. The `artifacts`, `media-embed` and `references` e2e files exist and were not run. REASONS.md line 61 ("attachments reach the backend but not the model yet") looks stale: `rpc/assembly.py:176` passes `attachments.resolve` into `Live` (I). RELEASE reports an image round trip as verified. |
| 14 | Composer: model/effort pills, @ files, / commands, queue/steer, dictation, drafts | built; visual differs | V code `composer/*`. Judge `composer-at-portal` and `composer-slash-portal` mismatch. Queue, completion and voice e2e exist and were not run. The intentional difference on dictation runs commands only on explicit Send (REASONS 193). |
| 15 | Branch, edit, refresh, rewind and checkpoint restore; timeline | built-unverified (R verified) | `rewind.e2e.test.ts` was not run. RELEASE "Chat and history" lists it as verified (R). Intentional: one timeline tick per prompt (REASONS 57). |
| 16 | Tool durations on history rows; per-code failure titles | partial (interim) | R REASONS rows 58 and 59: the wire does not carry tool timings or the failure classification yet. |

### Workspace
| # | Capability | State | Evidence |
|---|---|---|---|
| 17 | Files: tree, open/edit (CodeMirror), outside-edit detection, rename, conflicts | verified | V workspace e2e passed. Libraries are `react-arborist` and `@codemirror/*`. |
| 18 | Terminal (xterm 6 + node-pty in a utility process), persistence, links, keys, drop-to-shell | built-unverified (partly verified) | V code `main/workspace/terminal.ts`, `pty-host.ts`, `workspace/terminal-view.tsx`. Workspace e2e passed. The `terminal-keys`, `terminal-reconnect` and `terminal-links` e2e files were not run. Main's xterm `addon-webgl`, `addon-serialize` and `addon-web-links` are not dependencies. |
| 19 | Git: status, review, branches, worktrees, GitHub | built; RELEASE partial | V `main/workspace/git/*` (6 modules, 20 IPC channels); `tests/integration/workspace-git.test.ts` passed in my 581-test run. RELEASE: "Git review … partial" (R). |
| 20 | Previews and browser pane (guest webContents, tabs, pop-out, sign-ins) | built-unverified | V `main/browser.ts`, `src/browser/*`. `browser-pane.e2e` and `tests/e2e/browser.test.ts` were not run. The judge's `window-browser-portal` mismatches. |
| 21 | Remote screen / computer use (`display.*`) | intentionally different design, unverified | V `workspace/screen*.ts` and the backend `display.py`. Main used a noVNC viewer and `device.*`. No REASONS row found. |

### Sessions, agents, bots
| # | Capability | State | Evidence |
|---|---|---|---|
| 22 | Session search (older than first page), open, pin, archive, export, import from other tools | built-unverified (R verified) | `sidebar-search`, `pinned`, `session-import` and `session-order` e2e exist and were not run. Judge `chat-search-portal` mismatches. |
| 23 | Agents/profiles: create, rename, default, delete, export/import, avatar, soul, per-agent settings | built-unverified (R verified) | `profiles.e2e` and `pages.e2e` were not run. RELEASE marks clone and onboarding partial and full transfer settings missing (R). |
| 24 | Bot Chat and group chats (mentions, lead assignment, pause/resume, refusal, file access) | verified (core); partial overall | V bots e2e passed. Missing per RELEASE: sections, remote seats, role changes, relay (R). The wire has 13 methods against main's 47-op `hermes-bots` group (V). |
| 25 | Delegation spawn tree, child sessions, background processes, worker details | built-unverified (R verified) | V code `agents/*`, `shell/portal/worker-details.tsx`, `processes.*`, `delegations.*`. `agent-controls.e2e` was not run. |

### Capabilities and automation
| # | Capability | State | Evidence |
|---|---|---|---|
| 26 | Skills (launch, lock/edit, Hub search, optional installs, updates) | verified | V capabilities e2e passed (several skill tests). |
| 27 | Tools / toolsets (enable, per-agent switches) | partial | V tool switches persist (capabilities e2e). Main's toolset config panels (terminal backend, computer use) have no counterpart: there is no `terminal-backend` or `computer-use` panel in `src/settings` (V grep). |
| 28 | MCP servers (add, enable, filter, probe, OAuth login/logout) | built-unverified | V 8 `mcp.*` methods and `capabilities/mcp*.tsx`. `mcp.e2e` was not run. Main had 17 ops. |
| 29 | Plugins and Hermes Market (catalog, install, settings, sandboxed desktop plugin pages) | built-unverified; visual differs | V `plugins/*` (iframe sandbox, `frame.tsx`), `capabilities/plugin-catalog.tsx`. `plugins.e2e` and `desktop-plugins.e2e` were not run. The `portal-gallery-20261212/plugin-portal-fail.png` capture failed (R). |
| 30 | Connectors / hosted apps | built-unverified | V 7 `connectors.*` methods; `capabilities/hosted-*.tsx`. |
| 31 | Kanban (boards, move under policy, attach, comments, dependencies, import/export) | built-unverified (R verified) | V 24 `kanban.*` methods. `kanban.e2e` was not run. RELEASE: "Full routines management and board UI missing" (R). |
| 32 | Routines / cron (create, pause, run, history, blueprints, Inbox continuation) | built-unverified (R verified) | `cron-runs.e2e` and `inbox.e2e` were not run. Judge `routes-portal/cron` is 0.97 % off. |
| 33 | Messaging platforms (setup, QR pairing, access, relay) | verified (function); visual differs | V messaging e2e passed. The layout is wrong (row 3). The judge cannot load content because its fake backend has no `messaging.list` (V capture). |
| 34 | Webhooks page | built; visual differs | V `webhooks/webhooks-page.tsx`; judge 2.2 % off. |
| 35 | Voice: dictation, read aloud, live voice, wake word | built-unverified (R verified) | V `voice/*` (19 modules). `voice.e2e` was not run. Physical microphones are unverified (R). |
| 36 | Pets (gallery, studio, overlay window) | partial | V 4 `pets.*` methods against main's 17 (hatch, generate, rename, export). `pet-studio.e2e` exists and was not run. |
| 37 | Local models (hardware probe, catalog, downloads, runtime) | **missing** | V no `local-models` code in `apps/desktop` (grep). Main: `settings/local-models-*.tsx`, 18 REST ops. |

### Settings, providers, accounts
| # | Capability | State | Evidence |
|---|---|---|---|
| 38 | Settings shell: home, search, 23 tabs (model, chat, appearance, workspace, safety, browser, memory, voice, advanced, providers, gateway, web-access, keybinds, keys, vault, notifications, billing, usage, system, sessions, backup, plugins, about) | verified (core) | V settings e2e (9 tests) passed. Main's Portal has 11 top destinations plus Advanced (`redesign-navigation.ts`). Judge `routes-portal/settings` is 0.16 % off. |
| 39 | Providers, custom endpoints, OAuth sign-ins, API keys | built-unverified (R verified) | `provider-settings`, `model-routes` and `settings-fallbacks` e2e were not run. |
| 40 | Vault | partial | V 4 methods against main's 12. `vault.e2e` was not run. RELEASE reports vault edits timing out in one batch, then passing on rerun (R). |
| 41 | Billing / usage | built-unverified | V `billing.state` only, against main's 11 billing ops (auto-reload, plans, charge). |
| 42 | Minimize to tray | **partial (no control)** | V `main/tray.ts` and `settings.set {minimizeToTray}` exist, but no renderer code reads or sets `minimizeToTray`. Only `judge/fake-bridge.ts` mentions it. Users cannot turn it on. |
| 43 | Shared metrics / telemetry settings | missing (no decision found) | V no counterpart; no REASONS or DECISIONS row found. |
| 44 | Keychain encryption, personalities, screenshot settings, HUD modifier, uninstall | mostly missing or unverified | V grep: `keychain` 0 hits. The others were not traced individually. |

### Electron host mechanisms
| # | Capability | State | Evidence |
|---|---|---|---|
| 45 | Window lifecycle, saved geometry, multiple windows, secondary chat windows, relay between windows | verified (property/integration); visual differs | V `tests/property/windows-*`, `lifecycle.test.ts` and `windows-relay` passed. Judge: secondary window and relay pop-out are about 11 % off. |
| 46 | HUD, Quick Entry, wake indicator, pet overlay windows | verified (partly) | V judge overlay/wake windows are pixel-identical (0 %), HUD 0.2–0.6 %. `quick-entry`/`hud` e2e were not run (R verified in RELEASE). |
| 47 | Native application menu | verified | V menus e2e passed; `main/menu.ts`. |
| 48 | Tray | partial | See row 42. RELEASE also lists tray as awaiting verification (R). |
| 49 | Permissions (media, guest pages, plugins) | built-unverified | V `main/guard.ts` `setPermissionRequestHandler`, `media-session.ts`. RELEASE: awaiting (R). |
| 50 | Deep links (`hermes://`), protocol registration | verified (property) | V `tests/property/deep-links.test.ts` passed; `main/app.ts` registers `setAsDefaultProtocolClient('hermes')`. |
| 51 | Single instance | verified | V `tests/integration/instance.test.ts` passed; `main/entry.ts` `requestSingleInstanceLock`. |
| 52 | Auto-update (electron-updater, hold/prestage, Windows App Installer, source-install handoff) | verified (integration, Linux); different by design for source installs | V `tests/integration/updates*.test.ts` and `update-*.test.ts` passed. `updates.e2e` passed. REASONS 141 and 142 record the mechanism changes. Native macOS/Windows not run. |
| 53 | Notifications (OS notifications, in-app tray, sounds, test notification) | built-unverified | V `main/handlers.ts` `Notification`, `menus/notification-tray.tsx`. `settings-sounds.e2e` was not run. Phone presence is unsupported (`settings/pages/notifications.tsx:113`). |
| 54 | Remote machines: saved gateways, SSH, cloud machines, connection switching | partial | V `main/connections/*` (16 modules); `tests/property/connection-*` passed. REASONS 143: installing or updating Hermes on an SSH host from the desktop was **not kept; "Operator decision wanted"**. |
| 55 | Themes: light/dark/system, skins, theme gallery, marketplace themes | built-unverified | V `main/themes/*`, `settings/pages/theme-gallery.tsx`. Judge `theme-dark-portal/*` mismatches. `theme-settings.e2e` was not run. |
| 56 | Keyboard shortcuts (rebindable keymap, profile/session slots, fixed keys) | verified | V `settings/keymap.ts` covers main's `KEYBIND_ACTIONS` ids. The settings e2e "Shortcuts search … reveal fixed shortcuts" passed. |
| 57 | Command palette (cmdk) | verified | V palette e2e passed; library `cmdk`. Judge `dialogs-portal/command-palette` is 2.1 % off. |
| 58 | Localization (11 languages, RTL) | built; visual differs | V catalogs present. Judge `locale-ar-portal` and `locale-ja-portal` mismatch. |
| 59 | Linux GPU/sandbox crash remedies; WSL and Windows host glue (WSLg launch, WSL clipboard, msys bash env) | partial / missing | V `main/launch-remedy.ts` merges main's four crash markers (REASONS 140). No WSL code in `apps/desktop` (grep `wsl`: 0). |
| 60 | Packaging (electron-builder, DMG/MSIX/AppImage config, install stamp, shipped installer) | built-unverified | V `scripts/package.ts`, `packaging/config.ts`. `tests/e2e/packaged.test.ts` was not run. RELEASE: native macOS and Windows checks outstanding (R). |

### Counts
Capability rows: 60. Verified (the core path at least): 22. Built-unverified: 21. Partial: 12. Stubbed: 1 (Starmap). Missing: 4 (local models, telemetry settings, Design System page, WSL/Windows glue). Intentionally different with a record: covered inside rows 12, 14, 52 and 54; none is a whole capability. Out of scope: 0 (Classic is retired by operator decision, but its migration is in scope and verified). Several rows carry a visual difference on top of their state. **Visual parity with Portal is not met on any route** (0 of 15 routes, 6 of 120 Portal captures).

## Gaps ordered by user impact

1. **Portal visual and structural parity.** 114 of 120 Portal captures differ, and all 15 routes differ in structure. Most are close (75 of 115 are under 3 % of pixels), but non-chat pages keep the Chats panel and tabs where main uses the full stage, and Hermes Market lacks main's catalogue layout. Size L.
2. **Local models settings and runtime are missing** (hardware probe, catalog, downloads, activation). This is a whole user feature in main's settings. Size L.
3. **Bots/group chats beyond the core**: sections, remote seats, role changes, relay; 13 wire methods against 47. Size L. (R RELEASE plus V counts)
4. **62 of 74 renderer E2E files were not rerun at HEAD**. There is no single integrated run on record for HEAD. My 12 files passed 138/138. Size S to run, M to fix whatever fails.
5. **SSH host install/update dropped**, waiting on an operator decision (REASONS 143). Size M if restored.
6. **Partial groups**: MCP (8 vs 17 ops), vault (4 vs 12), billing (1 vs 11: plans, auto-reload, charge), pets (4 vs 17), toolset panels (terminal backend, computer use), voice (7 vs 17). Size L combined.
7. **Starmap is stubbed**: no graph read on the wire. Size M.
8. **Minimize to tray cannot be enabled**: it is implemented in main but has no control. Size S.
9. **Onboarding parity**: first-run capture differs; the inventory finds 0 of 39 onboarding rows. Size M.
10. **Packaged launches on macOS/Windows and signing are unverified**, and WSL glue is missing. Size M to L (needs hardware).
11. **Telemetry/shared metrics have no scope decision**: either record a decision or build it. Size S to decide, M to build.
12. **Judge infrastructure**: the fake backend lacks `messaging.list`, `connectors.list` and `mcp.list`; two settings-search captures time out; the `flow-shell-*` scenarios still drive the retired toggle. Size S.

## Code-quality problems (by the operator's list)

1. **Dead Classic branches after retirement** (rewrite problem). `app/services.ts:156` hard-codes `shell: 'portal'`, yet 47 sites still branch on Classic. Examples: `hud/hud-window.tsx:230` (`t.shell === 'classic'`), `capabilities/capabilities-page.tsx:49`, `menus/session-options.tsx:126-130`, `profiles/profile-dialogs.tsx:185`, `ui/pixel-icon.tsx:21` (default context `'classic'`), `i18n/load.ts:12` (`Shell = 'classic' | 'portal'`). The empty `src/shell/classic/` and `src/settings/classic/` folders remain.
2. **Swallowed errors on user actions** (rewrite problem). There are 47 `.catch(() => undefined)` sites. Some hide user-visible failures: Stop on a running turn (`conversation/thread.tsx:551`, `conversation/chat-view.tsx:214`), the header refresh (`chat-view.tsx:164`) and every desktop setting write (`settings/machine.ts:52`, `bridge.invoke('settings.set', change).then(setValue, () => undefined)`), so a refused setting silently does nothing.
3. **A hand-rolled schema library instead of a mature one** (rewrite choice). `apps/desktop/ipc/schema.ts` (326 lines) is a home-grown parser used for IPC, files and JSON from tools. Zod, Valibot or Effect Schema are not used anywhere. The operator's list names "missing Zod parsing at I/O". It does parse at the boundary, but it is the kind of replacement for a mature library the operator ruled out.
4. **Strings standing in for types in error handling.** The renderer branches on lists of error kinds, e.g. `bots/group-send.ts:67` and `conversation/tracked-links.ts:89` (`['not_found','unsupported','invalid_params'].includes(error.kind)`), and `shell/portal/context-meter.tsx:129`. The backend classifies errors by message text: `src/hermes/rpc/handlers/automation.py:268` (`"not_found" if "not found" in message`). This last one is main's habit leaking in.
5. **Oversized React components / god files.** `shell/portal/chats-panel.tsx` (788 lines), `panes/tabs.ts` (707), `conversation/thread.tsx` (616), `commands/table.ts` (616), `workspace/review.tsx` (597). In main the Chats panel was split across many files; the rewrite concentrated it.
6. **Lint suppressions over baseline**: 49 in desktop non-test code (V). RELEASE reports host 33/20 and renderer 19/12 over baseline at `8b81811b2d` (R). Most are documented `SAFETY` casts in `ipc` and `main/ipc.ts`, plus 4 `no-await-in-loop`.
7. **`as` casts**: about 83 non-`const` `as` assertions in desktop non-test code (approximate grep). The operator's list flags `as` casts at boundaries.
8. **Test fixtures inside the product source tree.** `src/judge/fake-wire.ts` (1,048 lines, the largest file) and `fake-bridge.ts` sit in `src/`; they are only for the judge build. This is minor but inflates source counts.

Positive notes (V): main/preload/renderer are separated by one typed channel table (`ipc/channels.ts`) with parsing in main, a typed generated wire (`packages/wire`), and mature libraries for editor (CodeMirror), terminal (xterm, node-pty), markdown (streamdown), highlighting (shiki), math (KaTeX), palette (cmdk), tree (react-arborist) and update (electron-updater). There is no module mocking in the desktop tests I ran; they use real Electron, a real backend and a scripted provider.

## Open questions for the operator
- SSH: must the desktop install or update Hermes on a remote host again? (REASONS 143 asks.)
- Telemetry / shared metrics: is it dropped for v1.0? There is no record either way.
- Local models: in scope for v1.0? It is in main's Portal settings, and I found no scope decision.
- Design System page: required, or treated as an internal page?

## Not checked
- 62 of the 74 renderer E2E files (for example chat-tabs, sidebar-search, profiles, kanban, cron-runs, voice, plugins, mcp, terminal-*, browser-pane, vault, quick-entry, hud, theme-settings). This was a time budget choice; running all of them takes roughly 40–50 minutes.
- The 15 main-process E2E files under `apps/desktop/tests/e2e` (launch, packaged, first-run, clean-install, windows, browser). They need a packaged build or longer runs.
- `tests/differential/identity.test.ts` (needs `HERMES_MAIN`).
- Type check and lint (`just check`) on the desktop at HEAD. I did not run them; the suppression and cast counts are greps.
- Real copied homes in Electron. I did not copy any `_refs/hermes-homes` fixture; RELEASE reports six passing runs on redacted copies.
- macOS and Windows behaviour, signing, native notifications on those platforms, tray on a desktop with a StatusNotifier host, physical microphones.
- Interaction-level comparison with main's running app: I compared golden captures only and did not drive main's build.
- Whether the visual differences are pixel-tolerable or meaningful, per capture. I opened chat, capabilities and messaging only.
