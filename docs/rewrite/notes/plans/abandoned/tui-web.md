# Plan: tui-web (Ink TUI, web dashboard front end, docs build, JS workspace toolchain)

Worktree `/home/dev/workspaces/_refs/wt/tui-web`, branch `rw/tui-web`. Survey `notes/arch/tui-web.md`.
Bug classes `notes/bugclasses/desktop-tui-state.md` (T1/T2 client side, T21, T23, plus input/paste/wrap).
A fresh agent resumes from this file and `git log rw/tui-web`.

## Baseline (worktree at 048d63d80b, `scripts/metrics/loc.py`)

| path | source lines | test lines |
|---|---:|---:|
| ui-tui (src + hermes-ink + scripts) | 86,368 | 41,614 |
| web | 59,113 | 12,508 |
| apps/shared | 9,564 (+64,248 data: openrpc json, generated) | 4,349 |
| apps/docs (build code) | 8,869 | 2,997 |

Toolchain wall time before (warm, this host, one run each; re-measured alternating at the end):
ui-tui typecheck (tsrs beta.tsrs2) 0.22 s, the same with tsc 4.42 s; ui-tui lint (oxlint + JS plugins
+ tsgolint) 2.88 s; web typecheck 0.23 s, lint 0.35 s; apps/shared typecheck 0.17 s, lint 1.25 s.
ui-tui tests: vitest 4.79 s wall / 41 s CPU, 148 of 270 files fail to load without `pnpm build:ink`
(the second ink build path); `bun test` on the unchanged suite: 0.6 s, 784 pass / 299 fail (module
mocks leak across files in one bun process).

## Decisions

1. **Ink: keep the fork, trimmed by the module graph.** The fork (8760faf991 "fork ink and make it
   work nicely", 190 commits since) is not upstream Ink with patches: it is a different renderer
   (double-buffered `screen.ts` + `optimizer.ts` diff output, `ScrollBox` virtual scroll, mouse
   selection and `hit-test.ts`, DA1-barriered `terminal-querier.ts`, a `termio` parser, pure-TS yoga
   in `native-ts/`). Upstream Ink 7.1.1 (`node_modules/.pnpm/ink@7.1.1`) has none of these: a patch
   set to rebuild them would be most of the fork. Trim = delete every module the esbuild metafile of
   the TUI entry does not reach, the `text-input` export and the `ink-text-input` peer, the prebuilt
   `dist/` build path (the package resolves to source for bun, esbuild and tsrs alike).
2. **web/: delete a dashboard page only where the Webapp (the desktop renderer the gateway serves)
   has the same feature.** Table below (filled by unit U4). Chat stays: the dashboard embeds the real
   TUI (hard contract). `hermes dashboard` stays.
3. **Wire: canonical (`hermes-gateway-v1`) only.** The TUI calls canonical method names with params
   and results typed from `apps/shared/src/gateway-contract.generated.ts` (owned by the rpc lead).
   No stdio-era names, no `canonicalRequest/Result` translation, no `isCanonical` branches, no legacy
   server-to-client request frames. Results are parsed at the client boundary.
4. **One transcript store keyed by wire ids.** A row's identity is the id the wire carries (message
   id / tool call id / submission id + segment ordinal), never text, position or wall clock. Deltas
   write at their offset; duplicate and replayed events are idempotent by construction.
5. **Feature-owned stores; key and slash dispatch by table.**
6. **Toolchain.** bun runs scripts and tests (`bun test`, replacing vitest and tsx); oxlint and
   oxfmt stay (already replaced ESLint/Prettier; the ESLint JS plugins it loads are replaced by
   native rules where oxlint has them); tsrs 7.1.0-rc.3 type-checks every package it handles, tsc
   only where tsrs fails (apps/docs uses tsc today through `fumadocs-mdx && tsc`: checked in U5);
   strict TS everywhere; fast-check for property tests; pnpm and `pnpm-lock.yaml` stay (release-age
   gate `minimumReleaseAge`, `strictDepBuilds`, overrides, Electron native staging, lock readers):
   no `bun.lock` is committed, so there is no second lockfile to drift. `tsrs@7.1.0-rc.3` was
   published 2026-12-10 and needs a `minimumReleaseAgeExclude` entry (dev-only tool).
7. **Desktop's test runner is not migrated here** (640k test lines, owned by the desktop leads);
   the shared lint/format/type-check config and recipes apply workspace-wide.

## Core types (TS, `ui-tui/src/core/`)

```ts
type SessionId = string & { readonly __brand: 'SessionId' }
type RowKey = string & { readonly __brand: 'RowKey' }        // from wire ids only
type Row =
  | { kind: 'user'; key: RowKey; text: string; segments: Segment[] }
  | { kind: 'assistant'; key: RowKey; parts: string[]; done: boolean }   // parts indexed by offset
  | { kind: 'tool'; key: RowKey; callId: string; name: string; state: 'running' | 'done' | 'error'; summary: string }
  | { kind: 'system'; key: RowKey; text: string; tone: 'info' | 'warn' | 'error' }
type Transcript = { order: RowKey[]; rows: ReadonlyMap<RowKey, Row>; applied: ReadonlySet<string> }
type Segment = { t: 'text'; text: string } | { t: 'chip'; id: string; label: string; body: string }
type Turn = { phase: 'idle' } | { phase: 'submitting'; inputId: string }
          | { phase: 'streaming'; generation: number } | { phase: 'interrupting'; generation: number }
```

## Modules (target, with line budgets)

| module | job | budget |
|---|---|---:|
| `ui-tui/src/core/transcript.ts` | pure reducer `(Transcript, WireEvent) -> Transcript`, idempotent | 500 |
| `ui-tui/src/core/composer.ts` | draft as a segment list; chips by id, never by label | 300 |
| `ui-tui/src/wire/` | canonical-only client over `@hermes/shared` channel, typed by the generated contract | 900 |
| `ui-tui/src/app/keys.ts` | key binding table | 300 |
| `ui-tui/packages/hermes-ink` | trimmed fork | ~18k |
| `web/` | Chat (embedded TUI) plus pages with no Webapp equivalent | U4 |

## Units (ordered; tick as they land)

- [ ] U0 measurements before: toolchain (done above), startup on baseline tree (U6 harness).
- [x] U1 dependency commit: tsrs rc.3, fast-check 4.11.0, @types/bun; drop ink-text-input, undici, tsx.
- [x] U2 one ink build path: `@hermes/ink` resolves to source; delete `index.js`/`dist`/`text-input`.
- [x] U3 ink trim by module graph (proof: metafile inputs before/after; TUI renders in pty).
- [x] U4 web/ feature table and deletion (table below).
- [ ] U5 test runner vitest -> bun test (ui-tui, apps/shared, web, tests-js); tsx -> bun; timings.
- [ ] U6 startup: pty harness, 5 alternating runs on both trees, first frame and ready-for-input,
      limiter named; bundle with production define, minify, no undici, node 22+ target.
- [x] U7 property tests `ui-tui/tests/property/*.prop.test.ts`: chunked input parse; paste order
      (T23); transcript replay/duplicate idempotence; markdown code byte-identity (T21); wrap at any
      width. Each shown red on a broken variant.
- [x] U8 fix the defects U7 confirms (T23 chip order is confirmed in the survey).
- [ ] U9 canonical-only wire client; delete translation layer for the TUI and `isCanonical`.
- [ ] U10 transcript store keyed by wire ids replaces turnController/turnStore message assembly.
- [ ] U11 feature-owned stores; key and slash dispatch tables.
- [ ] U12 subtraction in ui-tui/src: demo widget apps, grid test, hardcoded `~/.hermes` paths,
      comment archaeology, tests of deleted internals.
- [ ] U13 e2e: real TUI in a pty against the real Python backend with `tests/e2e/fake_provider.py`:
      conversation, tool approval, resize, resume; assertions on screen text.
- [ ] U14 docs build check, just recipes to the pm lead, final metrics.

## Contracts kept and how each is tested

Survey §2 is the checklist. Layout, key bindings, slash palette, streaming, tool rendering, approval,
resize, resume: U13 e2e on screen text. Paste: U7 property + U13. Env/flags/exit codes: unchanged
code paths in `entry.tsx` (U13 covers no-TTY exit 0). On-disk files (journal, history, theme boot,
crash log): format unchanged. Dashboard embeds the TUI: web Chat page kept, its PTY route untouched.

## web/ feature table (U4)

Rule: delete only when the Webapp (`apps/desktop/src`, served by the gateway through the browser
bridge `lib/browser-desktop-bridge.ts`) has the same feature. Routes there carry no browser guard
(`isBrowserHostedDesktop` gates only native rows, `app/settings/settings-manifest.ts:39-48`); its
REST goes to the same `/api/...` routes. "No caller" = `rg` over `apps/desktop/src` non-test files.
Commits: 8b4a571fcb (pages), 8e4ddb303f (lazy locales). Paths below: web = `web/src/`, Webapp =
`apps/desktop/src/`.

| feature | web files | Webapp equivalent | decision | reason |
|---|---|---|---|---|
| Chat (embedded TUI, `/api/pty` + xterm) | pages/ChatPage.tsx, components/Chat*, lib/pty-* | none (Webapp chat is the React renderer) | keep | hard contract |
| Sessions list/search/rename/delete/export | pages/SessionsPage.tsx | app/command-center/index.tsx (search, delete, lib/session-export), api/sessions.ts | keep | page also hosts the next row |
| Sessions prune / import / stats / bulk delete / delete empty | SessionsPage.tsx, SessionsPage_sources.tsx, lib/session-mutations.ts | none: no caller of `/api/sessions/{prune,import,stats,bulk-delete,empty}` | keep | no equivalent |
| Files (managed files: list, read, upload, mkdir, delete) | pages/FilesPage.tsx | lib/browser-files.ts: readDir/read/rename/mkdir only | keep | no upload-to-folder, no delete |
| Analytics (totals, daily, per model, top skills) | pages/AnalyticsPage.tsx | app/settings/usage/index.tsx + aggregate.ts (`/api/analytics/usage`: totals, daily, by_model, skills); app/command-center/index.tsx:600 | **delete** | same data, same route |
| Models (main/aux assignment, MoA, per-model stats) | pages/ModelsPage.tsx | app/settings/model-settings.tsx, aux-task-rows.tsx (assignment, MoA) | keep | per-model capabilities, cache/reasoning tokens, actual cost, tool calls (`/api/analytics/models`) have no caller |
| Logs viewer | pages/LogsPage.tsx | app/command-center/index.tsx:53,228; app/settings/system/index.tsx:35,270 (file, level, search; fixed 200 lines) | keep | no component filter or line count; System page deep-links `/logs?file=gateway` |
| Cron | pages/CronPage.tsx, components/{ScheduleBuilder,AutomationBlueprints}.tsx, lib/{cron-job,schedule}.ts | app/cron/index.tsx, app/routines/*, api/cron.ts (CRUD, pause/resume/trigger, blueprints) | keep | per-job enabled_toolsets, workdir, script, skills: absent from app/cron/cron-job-model.ts and app/routines/routine-draft.ts |
| Skills (list, toggle, hub, edit) | pages/SkillsPage.tsx, components/SkillEditorDialog.tsx | app/capabilities/skills/skills-tab.tsx, api/skills.ts | keep | manual create (`POST /api/skills`) has no caller |
| Toolset config (provider, env, post-setup) | components/ToolsetConfigDrawer.tsx | app/capabilities/toolsets, api/toolsets.ts | keep | lives in the kept Skills page |
| Plugins (install/enable/update/remove, hub, catalog, auto-update, memory provider, tab visibility, rescan) | pages/PluginsPage.tsx, PluginsPage_updateAll.tsx | app/capabilities/plugins, store/agent-plugins.ts (`plugins.manage` RPC) | keep | dashboard tab visibility and rescan exist only for the dashboard; `/api/dashboard/plugins/{hub,catalog,auto-update}` have no caller |
| MCP servers (add, remove, enable, test, OAuth) | pages/McpPage.tsx, lib/mcp-dashboard-oauth.ts | app/capabilities/mcp/mcp-editor.tsx, api/mcp.ts (GET/PUT list, test, enabled), lib/mcp-oauth-host.ts:249-376 (OAuth) | **delete** | equivalent; the bearer-token form (token saved to `.env`, `hermes_cli/mcp_config.py:340`) maps to Keys + a `${VAR}` header in the editor |
| Pairing | pages/PairingPage.tsx | app/messaging/index.tsx:392,735,760 (list, approve, revoke) | keep | "clear pending" (`/api/pairing/clear-pending`) has no caller |
| Channels (platforms, catalog, relay link, Telegram + WhatsApp onboarding, test) | pages/Channels{Page,Catalog,RelayLink}.tsx | app/messaging/* | keep | WhatsApp QR onboarding (`/api/messaging/whatsapp/onboarding/*`) has no caller |
| Webhooks | pages/WebhooksPage.tsx | app/webhooks/index.tsx, api/messaging.ts:227-259, types/webhooks.ts:29 (same routes and fields, signature included) | **delete** | equivalent |
| System: doctor, security audit, backup, debug share, curator, memory reset, restart, update | pages/SystemPage.tsx | app/command-center/maintenance.tsx, api/system.ts | keep (page) | page kept for the next row |
| System: credential pool, shell hooks, checkpoints, prompt size, dump, config migrate, gateway start/stop, system stats, console | SystemPage.tsx, components/HermesConsoleModal.tsx | none: no caller of `/api/credentials/pool`, `/api/ops/{hooks,checkpoints,prompt-size,dump,config-migrate}`, `/api/gateway/{start,stop}`, `/api/system/stats`, `/api/console` | keep | no equivalent |
| Gateway-migration UI | components/{BackendMigrationCard*,MultiplexStandaloneBanner,DashboardMovingModal}.tsx, lib/backend-migration.ts | none (no `/api/gateway/migrate*` caller); it moves a user off the dashboard, so it belongs here | keep | no equivalent |
| Profiles + builder | pages/Profile{s,Builder}Page.tsx | app/profiles/index.tsx (create, rename, delete, SOUL, setup command), api/profiles.ts | keep | description edit, auto-describe, per-profile model, sticky active profile (`POST /api/profiles/active`) have no caller |
| Config (schema form, raw YAML) | pages/ConfigPage.tsx | app/settings/config-settings.tsx, config-transfer.tsx | keep | raw YAML (`/api/config/raw`) has no caller |
| Keys (env vars, OAuth providers) | pages/EnvPage.tsx, components/OAuth{ProvidersCard,LoginModal}.tsx | app/settings/{keys-settings,env-credentials,providers-settings}.tsx | keep | equivalent, but the kept Chat page sends users to `/env` (components/ModelPickerDialog.tsx:548, ChatSidebar.tsx:672) |
| Docs (iframe of the public docs) | pages/DocsPage.tsx | app/settings/settings-home.tsx:266, settings/index.tsx:754 open `DOCS_URL` (lib/docs.ts:10), the same URL | **delete** | equivalent |
| Themes, fonts | themes/*, components/ThemeSwitcher.tsx | app/settings/appearance-* | keep | they theme the dashboard shell itself |
| Language switcher | i18n/*, components/LanguageSwitcher.tsx | own catalogs | keep | now lazy per language (below) |
| Plugin SDK, slots, plugin tabs | plugins/* | sdk/index.ts (same globals) | keep | kanban and achievements mount as dashboard tabs (`plugins/*/dashboard/manifest.json`) |
| Shell: auth, profile switcher, deprecation / memory-pressure / shared-metrics notices | components/{AuthWidget,ProfileSwitcher,ShellNotices,DashboardDeprecatedBanner,MemoryPressureBanner,SharedMetricsConsentBanner}.tsx | n/a | keep | shell of the kept pages |
| ModelInfoCard | components/ModelInfoCard.tsx | n/a | **delete** | no importer before U4 |

Counts: 5 deleted (4 pages + 1 dead component), 22 kept. web lines (`git ls-files web | xargs cat`, test
= `*.test.*`/fixtures, binary fonts excluded): src 57,671 -> 55,145, test 14,241 -> 14,092.

Also removed: the deleted pages' slots (`analytics:*`, `docs:*`), their page titles and nav, 22 dead
i18n keys x 18 files, the `dashboard.show_token_analytics` fetch in App.tsx (ModelsPage still reads the
key). Kept on purpose: `SDK.api.{getAnalytics,getMcpServers,addMcpServer,authMcpServer,getMcpOAuthFlow,
removeMcpServer,testMcpServer,setMcpServerEnabled,getWebhooks,enableWebhooks,createWebhook,
deleteWebhook,setWebhookEnabled}` in `web/src/lib/api.ts`: no in-tree caller left, but
`window.__HERMES_PLUGIN_SDK__.api` hands the whole object to dashboard plugins
(`plugins/registry.ts:173`, documented in `extending-the-dashboard.md:538`).

Survey 7.5 fixed (8e4ddb303f): English stays in the shell (en chunk 33 KB); each other locale is its
own 25-30 KB chunk loaded on selection. `index.html` modulepreloaded `i18n-*.js` 519 KB before; now
`en-*.js` 33 KB + `i18n-*.js` 2.6 KB.

Routes for cli-services (called in-tree only by deleted web code): `POST /api/mcp/servers` and
`DELETE /api/mcp/servers/{name}` (`hermes_cli/web_routers/mcp.py:95,167`; the Webapp uses
`PUT /api/mcp/servers`). Dropping them also drops `SDK.api.addMcpServer/removeMcpServer`, a plugin
SDK change. All other routes the deleted pages used are Webapp routes: `/api/analytics/usage`,
`/api/webhooks*`, `/api/mcp/{servers GET/PUT, test, enabled, auth, oauth/flows}`.

Docs follow-ups (outside web/): `apps/docs/content/en/user-guide/features/extending-the-dashboard.md:605,611,668`
lists the dropped `analytics:*` / `docs:*` slots; `web-dashboard.md:347,390,403` describe the dropped
Analytics / MCP / Webhooks pages; the
achievements manifest's `"position": "after:analytics"` now falls back to the end of the nav (handled
by `buildNavItems`).

## Misaligned behavior fixed

- T23 paste chips (c2369d30b1): two pastes with the same line count got the same label; the sent
  prompt paired labels with bodies by insertion order, so reordering/expanding swapped bodies.
  Labels are now unique (` #n`) and are the identity.
- T21 markdown (8b25fb5311, 4bfa600af2): (a) a code span whose content started after an earlier
  `$`/`*` opener was eaten by math/emphasis; (b) the streaming renderer toggled fences on any
  ``` line (a shorter or info-string marker inside a fence closed it); (c) the whole-text emoji
  pass added VS16 inside code. Code is masked first, fences follow CommonMark length/char rules.
- Wrap (88e1ffd231): wrap-ansi (node) and Bun.wrapAnsi split grapheme clusters (skin tones, ZWJ,
  flags; Bun also combining marks) and wrap-ansi NFC-normalized, desyncing style re-application by
  index. Own grapheme-aware wrapper, same layout as wrap-ansi on 30k plain cases, ~7x faster.
- T1/T2 client side (169bcba51e): the TUI ignored the wire identity (turn_id/segment/offset,
  tool_id) and appended every delta: a re-sent chunk painted "HelloHello world", a second
  tool.complete a second trail row, a replayed interim a second seal.
- Profile leak (605f24137e): heap dumps and perf.log went to ~/.hermes regardless of HERMES_HOME.
- Ink (26b9598495..d376e32152): ScrollBox dropped onClick into style (alt-screen transcript click
  never fired); `onPaste`/`onResize` event classes never fired (deleted).

## Facade kept for other subsystems

`apps/shared` exports used by `apps/desktop` stay (desktop imports `json-rpc-gateway`,
`gateway-canonical`, `gateway-types`, ...); only TUI-only modules (`node/gateway-client.ts`) change.

## Outside my paths

- `tests-js/` and `apps/shared` tests moved to bun (U5) — tests-js is the root JS workspace.
- Broken by U2 (deleted ink build), need their owners: `justfile:110` (pm), `hermes_cli/main_tui_launch.py:208-213`
  `--dev` runs the deleted `packages/hermes-ink` build (cli-services), docs `CONTRIBUTING.md:177`,
  `apps/docs/.../contributing.md:196`.
- MCP routes `POST /api/mcp/servers`, `DELETE /api/mcp/servers/{name}` now unused by web (cli-services).

## Not done / blocked

- U9 canonical-only: blocked by a live server road. An explicit `HERMES_TUI_GATEWAY_URL` attach to a
  backend without session authority is served by legacy `server.dispatch`
  (`tui_gateway/ws.py:416-424`, `_authority_connection` returns None), and the client negotiates
  that wire from the listener's ready frame (`apps/shared/src/node/gateway-client.ts:211`). Deleting
  `isCanonical` breaks that launch mode until the rpc lead retires authority-less listeners.
- U10 full transcript-store replacement: identity is enforced at the wire boundary instead
  (`ui-tui/src/app/streamCursor.ts`, tool claims), guarded by the replay property.
- U12 demo widget apps (`/grid-test`, `/dialog-test`, `/weather`, `/ticker`) are slash-palette
  entries (hard contract): kept.

## just recipes for the pm lead

```just
# Run every JS workspace's tests (bun test; the ink package needs no build step any more)
[group('test')]
test-js:
    pnpm -r test

# Start the TUI from source with bun, restarting on change
[group('dev')]
tui:
    pnpm --dir ui-tui run dev

# Startup: process start -> first frame / ready under a pty, trees alternating (ui-tui dirs with a built dist/)
[group('bench')]
[positional-arguments]
bench-tui-startup runs="5" *trees:
    scripts/hermes-python ui-tui/scripts/startup_bench.py {{runs}} "$@"
```
`justfile:110` (`pnpm --dir ui-tui run build:ink`) must go: the ink build was deleted in 26b9598495.
