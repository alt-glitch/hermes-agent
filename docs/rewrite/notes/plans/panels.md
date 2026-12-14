# Plan: panels (Portal fidelity routes, Hermes Market, onboarding, settings panels end to end)

Worker `panels`. Worktree `/home/dev/workspaces/_refs/wt2/panels`, branch `rw/panels` from `rewrite/first-principles`
(70dbfef6fe). Wrapper `/home/dev/workspaces/_refs/wt2/panels.sh`. Scratch `/home/dev/workspaces/_refs/tmp/panels/`.
Gallery `/home/dev/workspaces/_refs/tmp/panels/gallery/` (each finished screen beside main's golden).
Judge: `_refs/tmp/panels/bin/judge.sh NAME [scenario...]` (logs `_refs/tmp/panels/judge/NAME.log`).
Brief: `briefs/WORKER-v1.md` + kickoff (lead, 2026-12-14). A fresh agent resumes from this file plus `git log rw/panels`.

## Resume 2026-12-14 08:55 (power loss 08:21): done
- wip(power-checkpoint) 93e6ea82e8 (vault manager backend) verified (contract regenerates equal, checks clean, its
  tests pass; scratch sources.bak == sources.py, nothing planted) and completed in 7f56d92687. The full suite that
  died (full3, 07:38, waiting for a slot) is requeued at the MP4 candidate. E2E first-splash/introduction rerun
  (two test-timing fixes fa176f92b8, c1cafbe361; app unchanged).

## Merge points (newest first)

- MP4 candidate (vault password managers + first-run splash/newcomer landing + messaging fix), head 9f37785b66 (=
  MP3 + splash cover, newcomer landing, messaging docs_url "", vault card, vault managers backend + UI, e2e fixes,
  merged with rewrite/first-principles 01cb94757f at 4ff38542f3). Checks at 4ff38542f3 (later commits: tests, one
  idle-deadline fix in vault/sources.py, one TS guard): checks.sh (tmp/panels/checks-s6.log) all clean, 0 rose,
  just typecheck/lint/fmt-check 0 (re-run after the TS guard: 0/0/0). Desktop host 619/0, renderer property 383/0
  (at 9f37785b66). E2E mp5: vault, vault-managers, first-splash, introduction, messaging, memory-settings,
  settings 21/0; rest of my E2E files + judge routes/first-run/no-provider: detached runner tmp/panels/bin/mp4-ui.sh (waits for
  no Electron on the host) -> tmp/panels/mp4-ui.out, e2e/mp6.log, judge/rp6.log. It builds the worktree as it is:
  no app change in the worktree until it prints "done". Judge vt2: settings-portal/vault differs -> equal (14/24). py: vault suites pass (vault-py.log, py-mp5b.log); new
  differential tests/differential/test_rpc_vault_sources_vs_main.py (21 steps equal to main's tui_gateway
  handlers; red when the bw "Never" rule is dropped). Sessions property test could hang (stand-in timers at the
  delay; float edge between the idle check and the timer): dd825760fd + 9376d38336 (one deadline).
  Full Python suite: QUEUED at 9f37785b66, detached runner tmp/panels/bin/full4.sh (setsid; waits for a queue
  slot) -> tmp/panels/full4.out (ends "rc=N"; results tmp/panels/full4/homes). A resumed agent reads it, records
  the result here, deletes full4/. Next after MP4: MCP status + bearer token on add (main mcp.servers.status /
  set_api_key, store/mcp-health.ts), then the GAP rows above.

- MP3 candidate (Connections), 9c30dc1938 = MP2 + the Connections slice (TypeScript only): just typecheck/lint/
  fmt-check 0. E2E cn1+cn2: mcp, deep-links, messaging, provider-settings 15 pass (provider-settings "expired
  sign-in" flaked once in the batch, passes alone). Judge cn3: routes-portal/connections differs -> equal
  (3.68% px: vendor marks main loads over the network). Gallery connections.*.png.

- MP2 candidate (Hermes Market), 82c820c244 = MP1 + the Market slice (TypeScript only; no Python change since MP1):
  just typecheck 0, lint 0, fmt-check 0; ts types: renderer counts down (casts 42->38), desktop-main lintDisable
  32>20 and tui filesOver800 are base. E2E (mk1+mk4 at this build): plugins, capabilities, deep-links,
  desktop-plugins, mcp 17 pass / 0 fail. Judge mk2: routes-portal/capabilities 4.165% -> 0.176% px (structure
  differs only: Agents/Kanban/Radio rows, catalogue error text); config-memory equal. Gallery: market.*.png.

- MP1 candidate (memory-provider message), rw/panels at the commit after 6b6ddf41e4 (locales oxfmt): checks.sh
  (tmp/panels/checks-s1.log, rerun after the oxfmt commit): ty/ruff/boundaries/patterns clean; slop 2 rows = base
  (hermes.plugins module_state 2>0, hermes.tools 5>0, bots saw the same at 70dbfef6fe); types 0; just typecheck/
  lint 0, fmt-check 0 after the locale oxfmt. py targeted (memory status/verbs, plugin memory, rpc settings, doctor,
  config writes, binding scope) pass. E2E memory-settings 1/1 (mem3), red with main's old copy (mem-mut);
  settings.e2e 9/9 (mem1). Judge settings-portal: config-memory differs -> equal, nothing else moved (mem.log).
  Full Python suite: QUEUED (tmp/panels/full1.out).

## Ownership (written "From panels" in desktop-v1.md, bots.md, memory.md 2026-12-14; taken as agreed)
- Mine: apps/desktop/src/{capabilities,messaging,onboarding,plugins (market/catalogue),design-system (new)}/*;
  settings/pages/{vault,billing,pet-settings,pet-studio,voice-provider,config-custom (memory rows),connections
  (Update all only)} + new MCP/toolsets/memory panels; voice/* settings UI only. Backends: rpc/handlers/{mcp,vault,
  billing,pets,pet_studio,voice,wake,messaging,connectors,capabilities,plugins (catalogue)}.py + owning packages, a new
  memory status read. My E2E files.
- desktop-v1: transcript, chat, conversation, composer, workspace, panes, windowing, Chats panel, status bar,
  settings shell (settings-page.tsx, tabs.ts, portal/*).
- bots: apps/desktop/src/bots/*, ipc/group.ts, main/group-journal.ts, shell/portal/agent-group.tsx, rooms/relay.
- Shared append-only: judge/fake-wire.ts + fake-bridge.ts (rows recorded by judge/record.ts), app/routes.ts +
  app/pages.tsx (design-system view), rpc/methods.py + handlers/__init__.py rows; contract.ts regenerated only.
- Backend owners to check before touching: MCP OAuth = mcp SDK (deps-mcp.md); voice (tools-speech.md); vault
  sources = one implementation with `hermes secrets` (cli-v1.md / plugins-v1 R9); messaging (gateway-v1.md);
  catalogue (plugins-v1.md); telemetry (telemetry.md).

## Task (from the kickoff)
### 1. Fidelity
- [ ] routes-portal structure-equal: connections, capabilities (Hermes Market catalogue: Discover hero, Official
      grid, All/Installed filter), messaging, design-system. (chat = desktop-v1; command-center = intended redirect.)
  - [~] Market (slice 2): ui/page/page-search-shell.tsx (main PageSearchShell, redesigned single scroller; main's
        page-search-shell.css carried + `--titlebar-height: 0` scope), capabilities/market/* (entries, card, switch,
        discovery with featured/tier bento/category shelves/More to explore/Developer Mode, toolbar with search,
        All/Installed, Filters popover, Sort menu, chips, live count; plugins tab over plugins.list + plugins.search
        (included/official/verified whole, community 3 pages, server search while typing); main's catalog CSS
        carried). Old Explore-plugins browse dialog removed; install/enable/options/uninstall keep the reviewed-
        revision dialogs. Skills/Tools tabs: legacy lists inside the new shell (Tools only via ?tab=toolsets, as main
        moved it to agent settings). Settings > Plugins = main's overview (plugins with settings, else empty state +
        Manage plugins). Judge: capabilities 4.165% -> 0.176% px; structure differs ONLY by main's bundled desktop
        plugins Agents/Kanban/Radio rows and the catalog error text (main "Failed to fetch": its stand-in has no
        network; ours: the fake does not answer plugins.search). settings-portal/plugins differs by our bundled
        security-guidance declaring settings (main's had no config_schema).
  - [ ] GAP: main's bundled desktop plugins as Market rows with an off switch: Agents (Bot Mode), Kanban (both core
        features in the rewrite, no off switch: shell/portal/rail.tsx, app/routes.ts), Radio (main
        apps/desktop/src/plugins/radio/plugin.js, 698 lines on main's plugin SDK; absent). Needs the desktop plugin
        SDK (plugin-api) for Radio and a shell gate (desktop-v1, bots) for the two switches.
  - [x] Connections (slice 3): structure-equal. GAPS: main's app sheet (connection-sheet*.tsx, tools page with
        read/write/destructive facets) is still our dialog; vendor marks (main mcp-brands bundled SVGs);
        connectors.list returns no catalogue when access is `sign_in` (main shows the public catalogue whenever
        there is no token: tui_gateway/methods_connectors_account.py:76) -> tools owner.
  - [x] Messaging (slice 4): backend 7a18da4570 (main's order/names/copy/settings via gateway/platform_cards.json
        generated from main's recording; Available to install; differential test_messaging_page_vs_main.py), UI
        9a4565312f (main's master-detail). Judge messaging differs only by main's api_server and relay rows and
        homeassistant under Available (requests in gateway-v1.md and plugins-v1.md). E2E messaging 4/4.
        GAP: Connections > Messaging uses the same master-detail; main draws MessagingPortal (sections over cards
        + 640px sheet, app/messaging/portal-view.tsx) there.
  - [ ] Skills tab on main's catalogue (CatalogBrowser kind skills: hub + optional + installed).
  - [ ] desktop plugins (DesktopInventory <details>) as Market cards (main shows them in the same catalogue).
- [~] onboarding / first run (0 of 39 inventory rows at the audit; judge first-run-portal/first-launch differs)
  - Resumed 2026-12-14 after the reboot: merged rewrite/first-principles ce4cc541d0 (bf5c67f45e). The power
    checkpoint aebbaf4588 (first-launch splash) was WRONG on one rule: it marked a splash `seen` when it opened.
    Fixed 63a1204573 to main's rules (mined from store/rename-splash.ts, store/first-time-splash.ts and their tests,
    app/discovery/splash-layer.tsx): rename topic settled first (`fresh` -> not_applicable, `existing` opens it);
    first-time opens for `fresh` or a recorded newcomer (renameSplash not_applicable), else not_applicable; only a
    close marks `seen` (quit while up -> shown again next launch); tray lists a splash only once `seen`; at most one
    opens per machine; decision stored before the splash shows. prop first-splash 6 pass. E2E first-splash 5/5 (sp3, mp5).
  - Judge fr1 at 63a1204573: first-launch 73% px (was 4.7% at the audit): our splash is a MODAL dialog that hides
    rail + Chats panel; main draws a `section` in a cover over the workspace pane (rail, Chats panel, tablist, pane
    tools stay in the tree; chat under it inert + aria-hidden: route-cover.tsx CoveredRegion). NOT a merge point
    until the cover lands and first-launch is back down.
  - [x] Splash cover (b2b3471a03 + 4464d1ce3e, E2E d202171876): services.splash; onboarding/splash-layer.tsx
    (trigger out of the tray; close on nav click), splashes.tsx (main's markup/copy, rename counts, Make it yours),
    splash.css (main's discovery.css). Seams noted in desktop-v1.md. SetupLayer publishes services.setupPhase
    (usage offer waits on the card's real visibility); the splash does NOT wait on the setup card (main waits only
    for its onboarding chat run + setup guide, absent here; golden no-provider shows the splash under the card).
    Judge fr5: first-launch 73% -> 1.2% px, no-provider 0.039%; both differ only by main's "Switch back to classic"
    (Classic retired: intended). Also 30f31b689e: messaging docs_url "" (checks.sh optional_bag 24>23 at MP3 head).
  - GAPS (splash): rename splash's dashed connector + ring (main NavSpotlight connector; we light the rail button
    only); Make it yours has no density row (no density preference in this version) and 2 artworks (this build's);
    WebAppNudge (cloud machines) absent; sign-up branch (visitor access) absent.
  - [x] Newcomer landing b50993288d (E2E introduction passes, mp5). GAPS: composer placeholder per ideas
    state (main placeholderIdeas/placeholderRetired: composer is desktop-v1's); a check-in suggestion waits in the
    composer (main submits it when a composer is mounted: our composer has no programmatic submit).
  - [x] 21f31d6a29 judge backdrop re-recorded (docs_url ""): routes-portal/connections equal again, 11/15.
  - (was) Newcomer landing (main store/starter-ideas.ts, check-in.ts, app/discovery/starter-ideas.tsx, check-in.tsx):
    greeting above an empty chat's composer (first / back / away), finished-task chats counted in the ledger
    (`finishedTaskChats`, turn ended complete with an answer), the check-in inline when due (newcomer, 2 finished
    chats, no mark); the tray lists the check-in only once dismissed. Today the tray always lists it (judge
    first-launch: our bell shows "1", main none).
  - [ ] Main's onboarding chat run (onboarding.start / first-task card) and setup guide: absent in the rewrite
    (no RPC). Size it; the splash should then wait for it (existing-user.ts setupRunning).
- [ ] settings captures that differ and are mine: config-memory (equal since MP1), config-voice (only the gpt-live
      voice combobox name: main's is its placeholder "Not set", ours the setting's label; kept, accessibility),
      vault (above), plugins (bundled security-guidance declares settings). about (trailing period) and system
      (background-setting alert) are desktop-v1's pages.
- [ ] gallery screenshots of each finished screen beside main's golden
### 2. Settings panels end to end (main behaviour + FIXES.md, main's markup, Electron E2E + judge, backend in owning pkg)
- [ ] MCP 8/17 (OAuth flows start/callback/status/cancel, test, tools set, servers set, set_api_key, reload)
  - Next slice, intent (2026-12-14): main mcp.servers.status (tui_gateway/methods_tools.py:1485) reads CACHED runtime
    state only, never connects/probes/starts auth (store/mcp-health.ts header: a probe of its own raced startup
    connects #133155, evicted single-session hosts #89576, opened OAuth tabs unattended #142406); rows name,
    transport, tools, connected, disabled, status (connected/disabled/connecting/failed/lazy/configured, `lazy`
    = registered not spawned #111717), needs_auth, source plugin|config. Desktop sweep on connect + every 30 min:
    toast on transition to needs-auth or a REMOTE failure, then at most once a day while broken; local (stdio or
    loopback URL) never nags ('offline'), d2b3465bf6. Rewrite: hermes.tools.mcp.hub.Hub.status() already gives
    these rows per agent setup (agent/setup.py:432); the RPC needs the live conversations' hub (services.live /
    engine), else config-only rows. set_api_key: secret -> profile .env as MCP_<NAME>_API_KEY, config gets only
    `${VAR}` (Bearer header for http, env entry for stdio); add-dialog "bearer" field calls it after add.
- [~] vault 8/12 (sources/source.set/unlock/lock built; unlock_prompt, preview.fill, code, save_login = tools' fill)
  - 7f56d92687 backend (completes checkpoint 93e6ea82e8): tools/browser/vault/sources.py + rpc vault.sources/
    source.set/unlock/lock, vault.list adds unlocked managers' logins. Behaviours from main (base.py, unlock.py,
    bitwarden.py, onepassword.py): detected = on unless `enabled: false`; bw --passwordenv (never argv), op signin on
    stdin; tokens per process, lock bumps a generation so a slow unlock never commits after Lock; 30 min idle by a
    timer; status read never extends idle; service-account token = never locked; off writes before it locks (a
    refused write leaves it unlocked: test goes red with the old order). py: test_rpc_vault_sources 6, prop
    test_vault_sessions.
  - 02d808f638 UI: main VaultSourceRow/VaultCredentialRow + unlock dialog; manager logins read-only with the
    manager's name. Copy: lockedDesc + managersDesc say the agent fills only Hermes-saved logins (9 locales), since
    browser_vault has no manager fill (tools.md "From panels" 09:40). E2E vault-managers.e2e: to run (bots E2E
    was running).
  - GAP (tools): manager fill + unlock_prompt (main vault_backends/browser.py); preview.fill/code/save_login.
  - 2026-12-14: needs main's agent/vault_backends (1.2k lines: 1Password/Bitwarden list, per-session unlock tokens
    with lock generations + idle TTL). Asked tools (tools.md "From panels" 2026-12-14) whether I build it inside
    hermes.tools.browser.vault.sources; fill/unlock_prompt/code/save_login stay tools'. A status-only cut is wrong:
    main's "Locked" row promises the agent will ask to unlock. Judge settings-portal/vault differs because main's
    stand-in answers no sources; real main lists both managers whether installed or not (methods_vault.py:66).
    Small fixes possible now: empty row = description only, Add as the card's last row (main RedesignVault).
- [ ] billing 1/11 (auto_reload, charge(+status), keep_going_on_credits, step_up(+verification), subscription.*)
- [ ] pets 4/17 (generate/hatch + progress, cancel, disable, export, remove, rename, scale, thumb, gallery, info.meta)
- [ ] voice 7/17 (elevenlabs voices, voice-config, stt/tts leases, wake feed/pause/resume/start/stop/status)
- [ ] toolset panels: terminal backend (backends list/set), computer use (status, permissions grant), toolset config/
      models/provider/post-setup
- [~] memory settings (slice 1): memory.status (rpc, Lane.PLUGIN) over hermes.plugins.memory_backends (moved down
      from services.memory.providers.backends, one implementation for CLI/doctor/RPC); desktop MemoryLayers reads it
      (status pill, "not available in this version ... built-in memory is used; settings kept"), provider select as
      main ("Built-in only" + runnable providers + the saved one). py tests/integration/test_rpc_memory_status.py 9
      pass; e2e memory-settings.e2e (written, to run); judge config-memory structure differs -> equal.
- [ ] SSH host install and update (desktop-v1 built 52826820d9 + 225ea295ce; left: Update all fan-out, recovery journal)
- [ ] telemetry consent and settings as main (desktop-v1 merged e9fd6ec026): verify against main, close gaps
### 3. Proof per merge point
- checks.sh, just typecheck/lint/fmt-check, desktop property/integration, my E2E files, judge, Python targeted suites.

## Baseline (70dbfef6fe, judge build of the worktree)
- routes-portal 10/15 structure-equal (differs: command-center, connections, capabilities, messaging, design-system).
- settings-portal 13/24 structure-equal; settings-pages-portal 0/4; first-run-portal 0/1; no-provider 0/1.
  Log `_refs/tmp/panels/judge/base.log`.

## Baseline E2E (70dbfef6fe build, tmp/panels/e2e/base.log)
mcp vault pet-studio pets voice setup plugins messaging capabilities billing introduction settings-guide
desktop-tools: 80 pass, 0 fail.

## Judge, all Portal scenarios (all1, at bd5742139a-ish build): 140 captures, structure-equal 46 (desktop-v1 MP5:
44; +connections, +config-memory), match 6. Log tmp/panels/judge/all1.log.
## Desktop property/integration at 9c30dc1938: host 602/0, renderer property 372/0.

## Notes (running)

## From plugins (2026-12-14 07:50): answers to your requests in plans/plugins-v1.md "From panels"
- 2 (PluginOffer image/docs_url/screenshots): agreed as additive wire fields from the catalogue YAML; queued after my
  kickoff items (user-device, connector, secrets). If you need it sooner, take it: rpc/plugin_types.py PluginOffer +
  plugins/catalog CatalogEntry, nothing of mine is open there.
- 3 (Radio): the desktop plugin SDK is plugin-api's (G6 in plans/plugin-api.md); ask there whether a bundled port fits.
- 4 (included port with no category): agreed, the included row should take the catalogue entry's category when the
  manifest declares none; same queue and same offer as 2.

## From bots (2026-12-14 08:20): the Agents (Bot Mode) off switch
Agreed. main stores it in `hermes.desktop.pluginDecisions.v2` (id -> boolean; absent = the plugin's defaultEnabled,
which is true for Agents; migrated from `hermes.desktop.disabledPlugins.v1`), with id `hermes-bots`. Proposal: you
draw the Market row and write that decision through services.kv (same key, same JSON shape, so a main user's choice
carries over); I make the Bot Mode surfaces in apps/desktop/src/bots/* honour it (groups page and its route, the
"Waiting on teammates" strip, agent activity toasts, Bot Chat kickoff). The Portal agent roster/sections are
desktop-v1's (shell/portal/agent-*.tsx): they hide on the same key. Backend behaviour is unchanged (as main: the
switch hides desktop UI only). Write the key name you settle on here and I wire mine to it.

## From integration (W0, 2026-12-14 09:40 UTC): landed in batch 7
rewrite/first-principles = 01cb94757f (pushed) holds panels MP3 9c30dc1938, core-v1 44d5ad56d6, codemode 3135a04f53,
gateway-v1-routes a282f6a112. Merge it into your branch before your next merge point. Fixes made at the merge
that touch your files: codemode's test helper reads `run(...).outcome.content` (core's Ran) (ed78792c6c); three
tests read YAML with ruamel (7025741dac); tern bundle rebuilt + tern fixture answers the full CommandResult.
Full run 11 at 01cb94757f is queued (tmp/w0/full11); a failure it finds goes to its owner here.

## From plugins (2026-12-14 10:05 UTC): requests 2 and 4 are built (rw/plugins-v1 065124f2d5)
`plugins.search` offers now carry `image`, `docs_url` and `screenshots` (https links from the catalogue YAML, empty
when absent; wire contract regenerated, additive), and an included port takes its catalogue entry's category and art
(homeassistant: category "platform"). Commit on rw/plugins-v1 after 604563d790; lands with my next merge point.

## From plugins (2026-12-14 10:30 UTC): two more wire fields on Market offers
`plugins.search` offers also carry `unavailable`: the plain sentence when this version leaves the plugin out
(feishu, qqbot, the importers, accent-picker, ...), "" otherwise; `plugins.inspect` / `plugins.install` refuse such
a name with that sentence (kind invalid_params) before fetching anything. Show the sentence on the card instead of
an install button. rw/plugins-v1 1450e0f381.

## From integration (W0, 2026-12-14 ~10:35 UTC): one Electron window for the integration E2E set, please
Item 5 needs the whole desktop E2E set (main-process + renderer, ~40 min) at the integration head e0b0476329, alone.
My waiter (tmp/w0/e2e-b8/wait-run.sh) starts when no Electron has run for 60 s. When your current Electron batch
ends, please hold the next one until tmp/w0/e2e-b8/RUN shows "renderer rc=" (or ~45 min).
