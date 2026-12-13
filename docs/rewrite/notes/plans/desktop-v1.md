# W4 desktop-v1: Portal at parity (worker checklist and memory)

Worktree `/home/dev/workspaces/_refs/wt2/desktop-v1`, branch `rw/desktop-v1` from `rewrite/first-principles`.
Wrapper `/home/dev/workspaces/_refs/wt2/desktop-v1.sh`. Scratch `/home/dev/workspaces/_refs/tmp/desktop-v1/`.
Gallery `/home/dev/workspaces/_refs/tmp/desktop-v1/gallery/`.

## Merge points (newest first)

- MP2 candidate: H = 24d4bf5241 (merges rewrite/first-principles 000d923813). Full suites at H:
  - checks.sh: ty 15 diagnostics (base 000d923813: 15), ruff clean, slop 4 counts over baseline (base: the same
    4), py types 1 row over baseline (hermes.rpc optional_bag 29 > 6, base: the same); just typecheck, lint,
    fmt-check exit 0. Log _refs/tmp/desktop-v1/checks-H.log.
  - desktop host property+integration 603 pass / 0 fail; renderer property 373 / 0.
  - renderer E2E (all 75 files, 335 tests): 329 pass, 5 fail, 1 skip (MP1 290/37, mp2b 299/35). Each failure run
    alone at H's build: desktop-plugins "persisted consent" passes alone (5/5) and pages "unsent draft follows a
    renamed agent" passes alone: load flakes (host load 30-50). Real, fixed after H: session-order (the test
    expected Reset to undo a drag; main's menu never does: 60a5744cb1), session-model "collapsed lab group" (the
    fold did not redraw in the same window: dd28e525ab), gateways "remote agent Screen" (no body for an agent
    without chats: 45cabc1ad1).
  - main-process E2E (all files): 222 pass, 1 fail, 4 skip; the failure (windows "a chord another program
    holds", 60 s test timeout) passes alone (8/8): load flake.
  - judge (all Portal scenarios, renderer built from H): 140 captures, structure-equal 43 (MP1 36, y2 37), pixel
    match 6, 21 more at <= 0.001 %; routes-portal 9/15 structure-equal (profiles lost to the fake's new saved
    list naming the machine "This device"; fixed d331e0b88e). Log _refs/tmp/desktop-v1/judge/mp2h.log.
  - Python full suite (shards.py --jobs 6 --main baseline): RUNNING at H (Python unchanged after H); result below.
  - H2 = 38f2232e16 = H + 45cabc1ad1 225ea295ce 60a5744cb1 d331e0b88e dd28e525ab 38f2232e16 (desktop and judge
    only; no Python). Re-runs at H2's build (mp2h2), while the Python suite loaded the host (load 35-40):
    renderer E2E session-order, session-model, gateways, menus, pages, profiles, agent-controls: 135 pass, 4 fail,
    all four "no reply to Runtime.evaluate" (the renderer did not answer for 15 s) in tests that passed in H's
    full run and whose code H2 does not touch (folderless project chat, activity notifications, terminal restore,
    workspace layout). The three real H failures pass at H2, as do Managed updates and the detached-update tests.
    Main-process E2E (all files): 222 pass, 2 fail ("no reply": tray host, window.openBrowser round trip;
    both passed at H), 4 skip.
- MP1 candidate at 39c93e22a5 (merged rewrite/first-principles bf6fb23023 and rw/desktop-v1-local f2a7457fda).
  Static: just typecheck 0, fmt-check 0, lint only base's 14 errors in apps/tui/scripts/package.mjs; checks.sh: ty 14
  diagnostics (base 18), ruff clean, slop 27 rows == base 27, py types 22 == base 22; ts_types: desktop-main
  jsonParse 1 / lintDisable 32 come from base (apps/desktop/main identical to base). E2E/judge: see below when done.

## Left after MP2 (with pointers)

- Routes not structure-equal (judge mp2h): connections (main's grouped connectors catalog; apps/desktop/src/
  capabilities/capabilities-page.tsx ConnectionsPage), capabilities = Hermes Market catalogue (main app/
  capabilities/catalog/*, 11k lines), messaging (needs MessagingChannel enrichment in src/hermes/gateway/
  messaging.py + main's portal-list markup), design-system (route exists, no page: apps/desktop/src/app/
  routes.ts:25,56; main app/redesign/design-system, 3.2k lines), command-center (intended: REASONS System row).
- Chat captures: titlebar "Chat items" button in advanced mode (workspace/panel.tsx:63-78; main reaches items
  from its tool rail and shows the button only in Simple mode with items); timeline lists fewer entries than
  main; markdown/code/math rendering structure in reply-* captures.
- YOLO per session (palette "Toggle yolo" disabled): needs sessions.set_yolo on the wire (checklist section above).
- Session-row menu extras (Open in split, Export Markdown) until main's pointer drag (session-drag.ts) is ported.
- Feature gaps by op count: vault 4/12 (password-manager sources: settings/pages/vault.tsx:353 hard-codes
  1Password/Bitwarden), billing 1/11, pets 4/17, voice 7/17, MCP 8/17, bots/groups 13/47; onboarding 0/39 rows.
- Memory provider select (main lists discovered providers; needs a backend list): settings/pages/config-rows.tsx.
- "Update all" fan-out and the managed-update recovery journal (SSH item above).
- Structure: ipc/schema.ts -> zod; error kinds as types.
- E2E flakes under host load: "no reply to Runtime.evaluate" (renderer silent 15 s) in tests that pass alone.

## Environment notes

- venv: `uv sync --frozen --all-extras --no-extra silk --group dev` (pilk needs clang, absent; main checkout lacks it too).
- JS: `PNPM_STORE_DIR=/home/dev/workspaces/_refs/tmp/pnpm-store just install`; judge deps: `cd scripts/contracts/desktop && bun install --frozen-lockfile`.
- Judge: `apps/desktop/src/node_modules/.bin/vite build --config src/vite.config.ts --mode judge` (in apps/desktop), then
  `bun --no-install scripts/contracts/desktop/judge.ts compare --target new --dist apps/desktop/dist/renderer-judge --out <dir>`.
  Logs under `_refs/tmp/desktop-v1/judge/`.

## Judge numbers (Portal captures)

| when | commit | Portal match | Portal structure-equal | log |
|---|---|---|---|---|
| audit | 1c755887ac | 6/120 | 9/120 | _refs/tmp/audit-1213/desktop/judge-compare.log |
| branch start | dba7a21d05 | 6/120 | 9/120 (routes 0/15) | _refs/tmp/desktop-v1/judge/base.log |
| after d21e7a8740-amend | (routes only) | - | routes 7/15 | _refs/tmp/desktop-v1/judge/r9.log |
| ed7cd3e8e6 | routes | - | routes 11/15 (chat structure-equal, 2.0 % px) | judge/r28 |
| c3e62bde6d | routes+settings | 0 (status-bar 'Home' glyph edge on all) | routes 10/15, 9 routes at 0.001 % | _refs/tmp/desktop-v1/judge/r16..r19 |

## Checklist

### 1. Fidelity (page by page)
- [x] baseline judge at branch start (6/120 match, 9/120 structure-equal, routes 0/15)
- [x] judge fake backend: messaging.list, connectors.list, mcp.list, sessions.foreign.list recorded from our backend (judge/record.ts), cron.profile
- [ ] flow-shell-portal scenarios off the retired toggle; settings-pages search timeouts
- [x] judge fixtures out of product source (apps/desktop/judge)
- [x] non-chat pages full area beside the rail (routes.ts Placement)
- [ ] routes-portal (15): DONE to 0.001 %: settings, session-import, webhooks, artifacts, cron, inbox, profiles,
      agents, starmap. TODO: chat (sidebar port), command-center, connections, capabilities, messaging, design-system.
- [~] Chats panel (head, sections, machine gateway-group, agent cards DONE ed7cd3e8e6; TODO chat rows, new-chat row,
      tab strip/titlebar tools, composer pixels): port main's portal-sidebar markup + carry portal-sidebar.css/indicators (machine heading
      data-slot gateway-heading with status button + live span, agent cards with artwork, Agents count badge).
      Split chats-panel.tsx (788 lines) along ownership while porting.
- [ ] Webhooks feature gap: wire has no subscription list/create/delete or gateway restart (page draws disabled).
- [ ] Hermes Market catalogue layout (Discover hero, Official grid, All/Installed filter)
- [ ] Messaging page parity: needs backend enrichment of MessagingChannel (description, docs URL, field prompt/
      description/url/advanced, quick setup kind, gateway-stopped state) + "Available to install" plugin platforms
      (main /api/messaging/platforms `available`), then main's index.tsx/portal-list.tsx markup + messaging.css.
      Good helper task (separable: messaging/*, src/hermes/gateway/messaging.py, rpc messaging types).
- [ ] Connections page: main groups the connectors catalog (Google, Suggested, Model providers, Engineering, ...),
      tabs Apps/Messaging with counts, search, filter, add, Configuring agent select; port main's connections view.
- [x] command-center: redirects like main (bfc171c902).
- [ ] onboarding / first run (0 of 39 inventory rows)
- [ ] gallery screenshots beside goldens

### 2. Features end to end
- [x] minimize-to-tray control (merge 64030f05ed, plan desktop-v1-feat.md)
- [x] telemetry consent and settings as main (merge e9fd6ec026: offer strip, Privacy switch, crash/startup reports; round trips e7e1302401)
- [x] local models (hardware probe, catalogue, downloads, runtime) (rw/desktop-v1-local merged; leftovers in Notes)
- [ ] bots and group chats (sections, remote seats, role changes, relay)
- [ ] MCP 8/17 -> 17
- [ ] vault 4/12, billing 1/11, pets 4/17, voice 7/17
- [ ] toolset panels (terminal backend, computer use)
- [x] Starmap graph read on the wire (64030f05ed)
- [x] move-to-cloud page (64030f05ed: redirect like main)
- [x] SSH host install and update: 52826820d9 (managed update: Settings > Gateways > Managed updates,
      connections.updateManaged, versions, re-attach with --recover, join, refusals; main's locateHermes order;
      host-not-installed is a remote failure with main's install.sh copy) + 225ea295ce (the update runs detached
      under nohup with a correlated exit file, polled 1 s / 1 h; attaches refused "is updating" meanwhile; E2E:
      quit mid-update, the host finishes). Left: main's "Update all" fan-out (store/updates.ts runEverythingUpdate,
      connections-registry.tsx updateAll) and main's recovery journal for a restore that failed before a quit.

### 3. Structure
- [x] Classic branches: 40 sites -> 0 (c884317d35); only data/migration values remain (layout key, skins, pixel 'classic' marker, tokens generator)
- [~] swallowed promise errors: user actions handled (0940d8f718, 1d2737edfd): 55 -> 39 pattern matches; the rest are best-effort cleanups (audio close, unlink staged, cancel pending) + a few to review (telegram cancel, provider cancel, inbox follow, kanban notices, terminal cwd probe)
- [ ] ipc/schema.ts -> zod 4.6.7 (main's tests-js/docs use zod; main's desktop has none): ~700 uses in 34 files: HELPER TASK next
- [ ] error kinds as types
- [ ] split oversized components along ownership

### 4. Proof per merge point
- just typecheck, lint, fmt-check; checks.sh for Python; desktop unit/property/integration; all renderer + main E2E; judge.

## Notes (running)
- Helper 1 DONE: local models on rw/desktop-v1-local head f2a7457fda (18 local_models.* methods, src/hermes/model/local,
  settings/local-models, e2e local-models.e2e, 13 py integration + 5 differential vs main). Merge into rw/desktop-v1.
  Left: per-model launch presets, engine update, AMD/Intel probe, picker Local row, status-bar GPU readout.
- Helper 2 RUNNING: rw/desktop-v1-feat (Starmap graph read, minimize-to-tray control, telemetry as main, move-to-cloud),
  plan plans/desktop-v1-feat.md.
- Approach that works: carry main's CSS files as is (ui/page/*.css: page header, pages, sections, hero, typography;
  shell/portal/status-bar.css) and adopt main's markup/data-slots; delete the rewrite's hand-written copies.
- Status bar 'Home' chip: 12 px subpixel difference on the final glyph, cause unknown (boxes and styles equal). Costs
  pixel-match on every capture with the bar; revisit.
- no-provider-portal golden shows main's "Hermes got a new look" tour with "Switch back to classic": cannot be equal by
  design (Classic retired) -> intended difference, record in REASONS.
- Base lint already red in apps/tui/scripts/package.mjs (14 errors, not mine).
- Tools: _refs/tmp/desktop-v1/bin/{judge.sh,summ.sh,hot.py,crop.py,e2e.sh}.

## Chats panel port plan (main chat/sidebar/portal/* + portal-sidebar.css)
Carry main's portal-sidebar.css + portal-sidebar-indicators.css into shell/portal/, then rename markup:
- root section.portal-chats-panel -> div[data-slot=sidebar].portal-sidebar > .portal-sidebar-content
- head: .portal-sidebar-head[data-window-drag] > .portal-sidebar-brand > span.portal-sidebar-wordmark "Chats";
  actions div[data-slot=portal-sidebar-head-actions] with Button ghost icon .portal-sidebar-search-toggle (filter
  data-slot=portal-sidebar-filter-toggle, list-filter codicon 1rem; search pixel Search)
- machine heading: div[role=group][aria-label=machine][data-slot=gateway-heading][data-tone] >
  RowButton.portal-machine-row(aria-expanded, aria-label collapse/expand){span.portal-machine-name} +
  button.portal-machine-status(aria-label "Device details and actions: X"){span.portal-status-value, span.portal-status-more}
  + span.sr-only[aria-live] status + Button.portal-section-action.portal-device-add + button.portal-device-caret>span.portal-caret-flip
  (wrapped by data-slot=gateway-group)
- agent: div[data-slot=agent-group][role=group][aria-label="name · machine"] > div[data-slot=agent-heading] >
  svg.portal-agent-outline>rect + RowButton.portal-agent-chat{AgentOrb.portal-agent-avatar, span.portal-agent-text>
  span.portal-agent-name + span.portal-agent-subtitle} + agent menu + Button.portal-agent-new + Button.portal-agent-collapse;
  body .portal-agent-body-clip
- main files to read per piece: simplified-gateway-header.tsx, portal-agent-groups.tsx, simplified-bot-chat-row.tsx,
  portal-sidebar-head.tsx, simplified-new-session.tsx, portal-section-header.tsx, simplified-pinned-sessions.tsx,
  session-row.tsx (portal rows).

## From telemetry

Written by the telemetry worker (branch `rw/telemetry`, plan `_refs/notes/plans/telemetry.md`). The backend side is
built; the desktop UI is yours. Wire (in `packages/wire/src/contract.ts` once `rw/telemetry` lands):

| Method | Params | Result | Use |
|---|---|---|---|
| `shared_metrics.status` | `{}` | `MetricsConsent {enabled, send, decided, reask}` | read the profile's answer (raw config.yaml, defaults are not an answer) |
| `shared_metrics.set` | `SetMetricsConsent {enabled, send?, first_run?}` | `MetricsConsent` | write the answer: both opt-ins + `offer_version: 2` in one locked write; `send` is forced off when `enabled` is off; reconciles the send window at once; `first_run: true` also counts `hermes.setup.completed {surface: desktop}` |
| `shared_metrics.slash_command` | `SlashCommandTyped {command}` | `Ok` | once per slash command a person types, a locally handled one too (only the registry name, else `unknown`, is counted) |
| `shared_metrics.startup_latency` | `ClientReady {surface: "desktop"\|"desktop_attach"\|"tui", elapsed_ms, launch_id?}` | `Ok` | app start to backend attached, once per launch (`launch_id` latches it) |

What the settings page needs (main: `apps/desktop/src/app/settings/shared-metrics-settings.tsx`, `store/shared-metrics.ts`):
- Settings › Safety › Privacy: ONE switch. Read `shared_metrics.status`; on = `shared_metrics.set {enabled: true, send: true}`,
  off = `{enabled: false, send: false}`. Show it on only when `enabled && send` (a collect-only answer reads off).
  Optimistic, rolled back on failure. Today `apps/desktop/src/settings/pages/safety.tsx` writes `telemetry.shared_metrics.send`
  alone through `config.set`: that leaves `enabled` and `offer_version` unwritten and opens no send window. Replace it.
- The first-run offer (main: `components/shared-metrics/consent-strip.tsx`, `app/discovery/usage-stats-offer`): shown while
  `decided` is false (with the "asking once more" note when `reask`); "Share with Nous" = `set {enabled: true, send: true,
  first_run: true}`, "No thanks" = `set {enabled: false, send: false, first_run: true}`. Esc on a first ask leaves it open;
  on a re-ask it keeps "No thanks". Copy and the docs link are main's (`sharedMetrics.*` keys are in `apps/desktop/locales`;
  docs URL `https://hermes-agent.nousresearch.com/docs/developer-guide/relay-shared-metrics`).
- A desktop-spawned terminal sets `HERMES_DESKTOP`; the terminal then never asks (the app's strip does).
- Main's calls carried a `profile` param (profile-scoped requests); the rewrite's RPC server is per profile home, so none.

Desktop-only metrics main records and this build does not yet (no backend methods): `shared_metrics.desktop_feature_use`,
`.desktop_friction`, `.desktop_onboarding`, `.desktop_dislike`, `.desktop_daily`, `.desktop_long_frames`,
`.desktop_connections`, `.update_run` (rows `hermes.desktop.*`, `hermes.update.run` kind desktop). They are listed in the
telemetry plan's "Not built" table; ask there before adding client calls.

## E2E status notes
- mp2b (10:00-, at merge 1e6eaad09d-ish build from 09:45): host prop+int 602/0, renderer prop 373/0. Renderer e2e
  failures being fixed: selectors after ports (draft tab title, .portal-sidebar-wordmark, gateway-heading,
  model-pill, settings-page-search, inbox markup, session-import refresh, rail shortcut), sidebar scroller measure
  + reveal (b8a5d5cb1b), palette sub-page search (69ed7e54fe), agent list hidden without chats (0d4408d9dd: main's
  CSS hides .portal-agent-sessions without [data-session-key]/[data-slot=portal-project-group]).
  mp2b final: renderer e2e 299 pass / 35 fail / 1 skip (mp1 290/37). mp2c aborted (parallel debug load).
  Measure fix: .portal-sidebar-sections is flex:1 -> count natural content (commit after 0d4408d9dd).
  mp2d = rerun of 22 files + all main e2e on that build.
  Flaky-under-load: "no reply to Runtime.evaluate" (renderer blocked 15 s) in menus project tests; pass alone.
- Pending after mp2d: keys rows aria-label=name -> main has placeholder name (settings-portal/keys); test
  provider-settings.e2e:176 uses input[aria-label=LAB_TEST_KEY]. Judge fake-bridge connections.list (uncommitted).
- s7 (after ed7cd3e8e6): sidebar-search session-order menus chat-tabs bots agent-controls profiles history-reminder.
  Earlier s6 failures: filter-menu dependent tests (status filters, Idle, row figures "Show" submenu = Classic details,
  removed), chat-tabs drag New chat tests, failed agent listing, agent search, reorder by dragging, expanded agents height.

## Status 2026-12-13 late
- Full Portal judge at 39c93e22a5 (mp1.log): 120-set structure-equal 36 (was 9), match 6, 22 at <=0.001 % (Home glyph).
  Plus 20 new reply/tool-states captures from the integration branch.
- Full E2E mp1 (39c93e22a5 build): host prop+int 583/583, renderer prop 357/357, renderer e2e: ~19 failures from the
  sidebar port (fixed many since in 963dc92fbc, 0ba1c4ef21); rerun needed: menus, sidebar-search, session-order,
  chat-tabs, pinned, pages, gateways, profiles, agent-controls, bots, notifications? (welcome guide), cron-runs.

## Feature: session YOLO (found via palette golden: "Toggle yolo" enabled in main)
Rewrite has no /yolo (slash dispatch not_built) and no session yolo toggle; only create.yolo at session start.
Main: lib/yolo-session.ts, tui_gateway/methods_config_set.py _set_yolo, hermes_cli/cli_session_mixin.py.
Edge cases (each a test):
- [ ] scope session (default): toggles only this session's flag; persisted on the session row (sessions.set_yolo), restored on resume.
- [ ] row id prefers the agent's current session id (after compression the key can name the ended parent, #20001).
- [ ] no session yet (draft): flag armed locally, applied on the first message (create.yolo).
- [ ] scope global (Shift+click zap): approvals.mode off <-> manual (binary, never restores smart); every live indicator refreshes.
- [ ] HERMES_YOLO_MODE frozen at process start: toggling OFF says locked, never claims off.
- [ ] palette row shows live on/off; status-bar zap shows when active.
- [ ] request routed to the session's owner (fd2197ba78).

## Palette (dialogs-portal/command-palette)
- [x] rows main lacks removed (2026-12-13, commit after e059b3bf26)
- [ ] Toggle yolo runnable (needs the YOLO feature above)

## Environment lessons
- After a merge that changes uv.lock, run `uv sync --frozen --all-extras --no-extra silk --group dev`: the
  MP2 Python suite failed test_cli_migrate_vs_main on a missing tomli_w until the venv was synced.
- NEVER edit Python source (or merge) while an E2E run is going: the E2E worlds run the worktree's live src
  (mp2b lost ~8 tests to conflict markers in src/pm/api.py during a merge at 10:00).
- Disk was full at 09:40 (0 bytes): mp2 logs truncated. Check `df -h /` before long runs.
- JS deps are pnpm (pnpm-lock.yaml, store /home/dev/workspaces/_refs/tmp/pnpm-store/v11). NEVER `bun install`.
  Restore: pnpm install --frozen-lockfile --offline --store-dir <store>; then node apps/desktop/node_modules/electron/install.js with ELECTRON_CACHE.
- mp1 full run was disturbed by a mid-run bun install (electron binary removed) and main E2E path `tests/e2e` also matched
  src/tests/e2e; full.sh now uses ./tests/e2e. mp1 numbers: host 583/0, renderer prop 357/0, renderer e2e 290/37 (partly disturbed).

## 2026-12-13 progress (after compaction)
Commits: 0940d8f718 1d2737edfd (swallowed errors), e059b3bf26 (effort levels), palette rows, 336ce797a9 + next (REASONS),
64030f05ed (merge feat: starmap/tray/move-to-cloud), 28682d16bd (merge integration 697513e950), e9fd6ec026 (merge telem),
1ed5ede098 (model menu filter row), 4118f1d89a (composer port).
- [x] dialogs: effort-menu, model-menu structure-equal; palette rows; REASONS for terminal item, recent session, mid-load pill.
- [x] composer = main's card/markup/CSS (portal-composer.css whole), cycling placeholder, grown row.
- [ ] palette Toggle yolo (needs YOLO feature)
- [ ] session-row-menu: Open in split + Export Markdown are rewrite extras. main splits a chat by DRAGGING the row
      (app/chat/session-drag.ts: strip=tab, edge=split, center=@session chip, project row=move, pinned=pin, list=unpin).
      Port that pointer drag, then drop the two extra items.
- [ ] remaining swallow sites: 43 matches, all best-effort cleanups/background (audio close, unlink staged, cancel pending,
      queue chaining, refill, prefs write) -- review voice/conversation interrupt and tour-host writePrefs.
Feature gap audit (rewrite wire vs main ops, operations.tsv):
- pets: has list/read/select/studio; main 17 (generate/hatch progress, cancel, disable, export, remove, rename, scale, thumb, gallery)
- vault: has add/list/remove/update; main 12 (+lock/unlock/unlock_prompt, sources/source.set, preview.fill, code, save_login)
- billing: has state; main 11 (auto_reload, charge(+status), keep_going_on_credits, step_up(+verification), subscription.*)
- mcp: has 8; main 17 (OAuth flows start/callback/status/cancel, test, tools set, servers set)
- voice: has 6 + wake.control; main 17 (elevenlabs voices, voice-config, stt/tts leases, wake feed/pause/resume)
- bots: groups 10 + display 10 + bots 3; main 47 (bot_relay.*, bot_delivery.list, cli.exec, display.install/observe/switchSandboxImage, groups.approve...)

## From integration (W0, 2026-12-13 09:55)
- ts_types is over baseline on the integration branch: desktop-main lintDisable 32 > 20 (main/downloads.ts:56,60,95,108;
  main/connections/transfer.ts 5 sites; workspace/save-text.ts, workspace/recovery.ts, workspace/git/branches.ts,
  workspace/git/review.ts: no-await-in-loop disables) and jsonParse 1 > 0. These are in your tree: please bring them
  to baseline by fixing the loops (not by moving the disables) in a merge point.

## From the overall lead (2026-12-13 11:30 UTC): library check and stress testing
The operator asked to verify the desktop uses proper libraries, not hand-rolled replacements. The rewrite has
main's rendering stack at main's versions (streamdown, shiki, katex, remark-math, CodeMirror, xterm with fit and
unicode11, radix-ui, tailwindcss, lucide-react, cmdk, electron-updater). Main also has these, which the rewrite
lacks; for each, either adopt it at main's pin or write a REASONS row that names what replaces it and shows it is
not a hand-rolled copy:
- `@tanstack/react-virtual`: what virtualizes the transcript and long lists today? Do not hand-roll virtualization.
- `dompurify`: what sanitizes rendered HTML, artifacts and previews? This one is a security boundary: adopt it.
- `@xterm/addon-web-links`, `addon-webgl`, `addon-serialize`: clickable links, GPU rendering and scrollback restore in
  the terminal pane are user-visible features.
- `remark-gfm`, `remark-parse`: confirm tables, task lists and strikethrough render as main's (streamdown may bundle
  GFM; prove it with the judge's rich-reply scenarios).
- `motion`: main's animations and transitions (part of visual parity).
- `@tanstack/react-query`: acceptable to replace with the typed wire stores, but say so.
- `@assistant-ui/*`: the operator does not care much about assistant-ui itself; the transcript's behaviour must
  match.
Stress testing: the operator's longest stored session has 3,595 messages (others 899 and 883), the largest single
message is about 200,000 characters, one profile holds 1,955 sessions. Exercise the transcript, the chats panel,
search and the workspace panes at those sizes and in every state (huge streaming message, long tool output, many
tool calls, mixed delegation and process states, interrupt, restart mid-stream), and record frame times and memory
against main.

## From the overall lead (2026-12-13 11:45 UTC): the transcript's template is t3code
The operator: assistant-ui can go; they pointed at t3code's renderer for chat transcripts. Use
`_refs/repos/t3code/apps/web` as the template for how the transcript is structured and rendered:
`src/components/chat/` (ChatCanvas, the message and work-log components, ChatMarkdownMedia), `src/components/ChatView.tsx`
and `ChatView.logic.ts`, its incremental timeline entries, and its list virtualization with `@legendapp/list`
(`src/hooks/useLegendListRef.ts`). t3code also uses `dompurify` and `katex`. So the virtualization question in the note
above is answered: adopt t3code's approach (`@legendapp/list`, or `@tanstack/react-virtual` as main uses, whichever
fits; not a hand-rolled virtualizer), and record which in your decision log. The look stays main's Portal (markup,
Tailwind classes, streamdown, shiki); t3code shapes the structure, data flow, incremental updates and scroll behaviour
(stick to bottom while streaming, keep position when older pages load, jump to a message).

## From the overall lead (11:50 UTC): correction to the note above: the list library is already decided
An earlier desktop round measured this (`_refs/notes/plans/desktop.md`, "F4 result: the transcript stack", benchmark
`scripts/bench/desktop-transcript/`): `@legendapp/list` cost 5-7 points more main-thread time while a reply streams and
gained nothing on open or scroll, so **the list is `@tanstack/react-virtual` (main's) and the Markdown renderer is
`streamdown` (main's)**; t3code's block splitter is the candidate for streamdown's `parseMarkdownIntoBlocksFn`, and
t3code's structure (ChatView logic, incremental entries, per-chunk memo, scroll behaviour) is the template. HEAD no
longer depends on `@tanstack/react-virtual` (it uses `use-stick-to-bottom` only): find out what replaced it and
restore the decided stack, with the F4 benchmark rerun at your merge point.

## From the overall lead (2026-12-13 13:20 UTC): advanced bot features are definitely in v1.0
The operator: "the advanced bot features: def need this in." Bots and group chats at main's depth (sections, remote
seats, role changes, relay; main has 47 wire methods, the rewrite 13) are required. The plugins worker builds Bot
Mode's message_agent tool; agree the shared group/room model and wire methods with it in plans/plugins-v1.md.

## From the overall lead (2026-12-13 14:10 UTC): rule for everything left out of v1.0
The operator: "for anything and everything that I am saying that I don't care about and you don't need to implement,
make sure that the proper structures around it are still there and that things fail and degrade gracefully." For each
out-of-scope item that touches your area (list: SPEC-v1.md section 6), keep its typed seam (plugin kind, provider row,
platform slot, runtime interface, command row, config key), give the user one plain message saying it is not available
in this version and what happens instead, never a crash, hang, silent loss or silent behaviour change, leave its stored
data untouched, and prove it with one test. Also added to briefs/WORKER-v1.md.
