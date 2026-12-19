# Plan: panels (Portal fidelity routes, Hermes Market, onboarding, settings panels end to end)

Worker `panels`. Worktree `/home/dev/workspaces/_refs/wt2/panels`, branch `rw/panels` from `rewrite/first-principles`
(70dbfef6fe). Wrapper `/home/dev/workspaces/_refs/wt2/panels.sh`. Scratch `/home/dev/workspaces/_refs/tmp/panels/`.
Gallery `/home/dev/workspaces/_refs/tmp/panels/gallery/` (each finished screen beside main's golden).
Judge: `_refs/tmp/panels/bin/judge.sh NAME [scenario...]` (logs `_refs/tmp/panels/judge/NAME.log`).
Brief: `briefs/WORKER-v1.md` + kickoff (lead, 2026-12-14). A fresh agent resumes from this file plus `git log rw/panels`.

## Progress board (updated each slice; 2026-12-19 14:00 UTC)
- Merge points     MP1-MP3, MP6, MP7 landed; MP10 staged in batch 21. MP17 RECORDED at 753876cb14 (supersedes MP16-MP10).
                   No worker full suites (LEAD-1219 11): checks + area + E2E of my files are the evidence.
- Routes fidelity  [########--] connections, messaging equal; capabilities 0.18% px; Market shows left-out plugins'
                               sentence (51be3283b1); Skills tab on main's catalogue (9c33e81b53); desktop plugins
                               as Market cards (4f86631e31); hosted app drawer (2e62fa6c5b, partial). Left: drawer
                               menu/availability/local mode, design-system (gallery route; low value).
- Onboarding       [######----] splash cover + newcomer landing done; onboarding run + setup guide SIZED (see task list).
- MCP              [#########-] live-first test + refresh, OAuth-without-token, oauth relay backend (547372c127);
                               desktop relay half waits on desktop-host's receiver (asked desktop-host.md 10:55).
- Vault            [#######---] 8/12; manager fill/unlock_prompt/code/save_login are tools'.
- Billing          [##########] backend 11/11; desktop Plans view, bview=plans, Keep going, monthly cap row; keepGoing
                               {enabled} fix; branch cov 92%, 3 shuffled runs green. Left: terminal UI's screens (not mine).
- Pets             [#########-] pets.thumb + gallery frames (queued 3 at a time); branch cov 85%, 3 shuffled runs green.
                               Left: info revision (reproduce first), 5 main pet fix replays.
- Voice            [########--] audited: the 7/17 is a wire artefact; ElevenLabs account voices built (0ee1b59072).
                               Left: stt/tts warm-up leases (asked tools-speech.md 10:30).
- Toolsets         [######----] terminal picker + Execution backend done; left: computer use, toolset config panel.
- Memory settings  [##########] done (MP1).
- SSH Update all   [#---------] sized (needs desktop-v1 main process + shipping's local apply + a remote update RPC).
- Telemetry        owned by desktop-v1-telem; nothing left for panels beyond the ledger reader (8d362cd707).

## Resume 2026-12-19 13:33 (session 7; LEAD-1219 item 11: NO full suites for workers, ever; E2E own files only)
- MP10 547372c127 is staged in integration batch 21 (dfba5be848). full8 died with the last session (never ran): moot
  now (item 11). Merged rewrite/first-principles 3f8e17d5ec -> 5b38e76d22 (contract regenerated, tern rebuilt,
  --check 0). checks-s21 at 5b38e76d22: ALL CLEAN but renderer casts 45>42 (desktop-v1's).
- pm1 (post-merge E2E at 51be3283b1) 30/2: capabilities "Skill Hub search" = fixture used resolved_github_id rows
  that plugins-v1's 78bfd3d246 (main's HermesIndexSource) no longer reads -> network + timeout. Fixed 554d479bb3
  (identifier rows, offline seeds, main's order: builtin optional first). plugins.e2e "official catalogue shelf":
  backend answers directsdk on official (scratch RPC, 1.1 s): rerunning (c1.out: capabilities + plugins).
- c1 (capabilities+plugins at 554d479bb3) 10/1: plugins "official catalogue shelf" = MY test bug from 51be3283b1
  (claude-subscription-directsdk is a curated pick: it sits in the featured slider, never on the Official shelf).
  Test now uses singularity. c2 at 9c33e81b53: plugins + deep-links green.
- 9c33e81b53 Skills tab on main's catalogue: market/skills-market.tsx (CatalogToolbar + CatalogCard +
  CatalogDiscovery, kind skills: curated featured slider, category shelves), entries.ts mergeSkillEntries (main
  installedSkillCatalog rules) + featuredPicks(kind), tab row: Hub search (+), Update installed (refresh icon),
  bulk menu (All switch, Disable unused; whole agent as main, essential excluded). SkillDialog: usage line +
  "Changes apply to new sessions." skills.tsx deleted. prop skill-catalog 3 (installed-name rule mutation red).
  NOT built (say when landing): main's public ~100k-skill docs snapshot feed; Hub reached via Hub search.
  e883ba94aa E2E fixes (bulk menu by keyboard; search for the restored offer). c3 = capabilities rerun.
- c3 capabilities 9/0 at e883ba94aa. 4f86631e31 desktop plugins as Market cards (entries.desktop, mergeEntries joins
  a desktop half to the agent plugin of the same id, else row desktop:<id>; card state + problem; switch on = review
  dialog; plugins/inventory.tsx = DesktopPluginDialog with review inside; options menu names the folder). prop
  market-packages 1 (mutation: no join -> red). E2E desktop-plugins rewritten to cards: c4 running.
- MP11 RECORDED 14:10 at 4f86631e31 (see Merge points; told integration.md). Judge s11 routes-portal = s10 (11/15;
  capabilities differs only by Radio + catalog error text, messaging by api_server/relay + Available order).
- 3be28202f5 messaging Available to install = main's available_catalog_platforms (catalogue title else name, first
  sentence, sorted by title; an included port reads as the catalogue lists it). test_messaging_page_vs_main +1
  (through the dispatcher vs main's recording; dropping the sort goes red). 8aa667ac5f judge backdrop
  messaging.list re-recorded (connectors.list kept). Judge s12 running.
- Not mine after reading: STT/TTS leases' desktop half is the composer's voice hooks (desktop-v1) and the backend
  is tools-speech's (no answer since 10:30); toolset config panel needs main's TOOL_CATEGORIES provider matrix
  (hermes_cli/tools_config.py, readiness/managed Nous rows) that the rewrite's services/setup/tool_providers.py does
  not model: a services-setup slice first.
- Judge s12 routes-portal 11/15: messaging now differs ONLY by main's API server and Relay rows (gateway-v1's).
- Subsystem proofs (WORKER brief; tmp/panels/cov/run.sh RC TESTS = coverage incl. the stdio server subprocess via
  cov/site/sitecustomize.py; cov/shuffle.sh SEED TESTS = one process, shuffled ids):
  * Billing: branch coverage 92% (nous_portal.py 93%, rpc/handlers/billing.py 91%); 3 shuffled runs (11/22/33)
    18/18 each, nothing left running (shuffle-billing.log); replays: plans view 5 main rules + keep-going bare bool.
  * Pets: branch coverage 85% (pet_studio 91%, pets handler 84%, store/pets.py 80%, petdex 86%); 3 shuffled runs
    13/13 each, nothing left running (shuffle-pets.log). Main fix replays for pets: NOT done yet (mutations only).
  CAUTION: `pytest -q` with an empty id list runs the WHOLE suite; shuffle.sh now refuses an empty list.
- 2e62fa6c5b Connections: a hosted app opens main's 640px drawer (ui/sheet.tsx + ui/status-label.tsx new; main's
  connections-sheet.css was carried but unused): header (close, mark, name, CONNECTED, line), Sign in with <app>
  card while no account, Account(s) + Tool permissions cards. AppDetails dialog body removed. Checked by a judge
  SHOOT (scratch scenario zz-sheet-portal, not committed: navigate /connections, click Airtable; the recorded
  public catalogue): tmp/panels/judge/shoot2. No E2E reaches hosted apps (needs Portal connector API).
  LEFT (main has): header menu (disconnect/refresh tools), Available to agents card (our app switch still sits in
  HostedTools), local-server drawer mode (local MCP keeps McpDialog), Review all N count, facets summary rows.
  c7 = mcp + mcp-signin + deep-links E2E after it: 6/0. MP13 recorded.
- f4b1d655ed drawer: Available to agents card (connector toggle) + Tool permissions as main's facet rows (Read/
  Write/Destructive, N tools, a switch per facet; Review all N opens the per-tool list). connections/tool-facets.ts
  (main facetSummary + facet switch), hosted-tools.tsx useConnectorPolicy shared. prop tool-facets 2 (mutation:
  writing locked tools -> red). NOT visually checked connected (the judge's fake answers no connectors.tools).
  Still LEFT: header menu (disconnect, refresh tools), local-server drawer mode, not-connected facet preview
  (main shows 'Starts on/off' rows before connecting; ours shows only the sign-in card).
- 8e89b50723 drawer: a connected app with unreadable accounts stays connected (Accounts card + the directory notice);
  reproduced by c8 (CONNECTED + "Sign in with Docs"). E2E c10 connection-sheet 3/0.
- f3c18a0d7f drawer: not-connected app previews facets (Starts on / destructive Starts off, changeAfterConnect, no
  switches, no availability card). E2E c11 connection-sheet 4/0. MP16 recorded.
- E2E waiter is now bin/wait-e2e.sh NAME files...: waits for no xvfb-run / bun test runner (every Electron on the
  host at 13:35 was a leaked ssh-standin window of w0 (12:2x) and desktop-host, reparented to systemd).

## Resume 2026-12-19 08:40 (session 6, after the weekly usage limit + reboot; LEAD-1219)
- Worktree clean at 5f3b38239f; integration still d2b7a2f0f0 (already merged).
- Runs that finished on 15-12: sb2 (billing-keep-going, billing, settings on mpwt at 326c76bf41) 12/0; sb3 (mcp-signin,
  live tree 5f3b38239f) 2/0; judge s7 settings-portal+routes-portal: 39 captures, structure-equal 24 (to compare per
  capture against rp8/vt2: 14+11=25 expected). full7 (326c76bf41): NOT evidence: shard 2 killed at 3600 s, 5 errors +
  6 failed (profile x2, compaction, agent_patterns, core_optional_native; vault + setup x3 = known ENV), homes gone.
- 8d362cd707 type rows back to baseline (LEAD-1219 item 3): guidance ledger decoded once (s.looseObject of main's
  TOPIC_MARKS + finishedTaskChats) for splashes, landing and telemetry consent; decisions.ts via s.parseJsonText.
  just types: record 11, jsonParse 8; only renderer casts 45>42 (desktop-v1's). Behaviour = main's sanitize (unknown
  keys and off-list marks dropped on write, `seen` final); telemetry.prop asserts that instead of "kept verbatim".
- MP7 recorded below at 4314615774 (full suite pending: full8 queued, rows7 = full7's failing rows alone, both
  detached: tmp/panels/full8.out, rows7.log).
- 1038aa88be billing overview fixes vs main: keepGoingOnCredits is `{enabled}` (we read a bare bool: the switch never
  showed against the real Portal; stand-in fixed to main's shape; main's 6-row table, mutation red); grandfathered
  current tier kept; org_id on billing.state. Contract + tern regenerated, backdrop billing.state re-recorded.
- 3c5617f952 desktop Plans view (main plans-view + use-subscription-change + CurrentPlanRow): billing-plans.ts
  (pure), billing-plans-view.tsx, billing-step-up.tsx (approval shared with Keep going; RefusalLine offers
  "Verify to continue"). prop billing-plans 10; 5 main rules replayed red (scheduled inert, free stand-in, org_id,
  dead button, downgrade-over-cancellation precedence). E2E bp3: billing-plans + billing-keep-going + billing 4/0.
  GAP: deep link bview=plans.
- 52d7d0fad1 MCP: mcp.probe live-first via
  Hub.live(name) (same url/command/args), `refresh` param, OAuth server without a stored token = not signed in
  (main #34807). py +2, both mutations red. 602d8a802e Plans view at bview=plans (deep link). de68b3ff29 monthly
  cap row spent/limit/default + meter (main monthly_cap row). E2E bp5 billing-plans/billing/keep-going 4/0.
- rows7 (full7's failing rows alone, load 80): agent_patterns 2/0, core_optional_native 3/0; cli_profile_vs_main
  ERROR at teardown "left processes" = main's own python children on its home at load 80 (cli's file, not this
  slice); compaction/vault/setup still running.
- 5bea207654 lint (slop hermes.rpc ruff 11>9 from my long lines, back to 9). 87d50069ab pets.thumb (main pet.thumb:
  idle frame data URI, pets/.thumbs cache, Petdex-only fetch) + gallery cards draw it; py test_rpc_pets +2.
- mp8.sh (detached, mp8.out): checks-s16 at de68b3ff29 clean but slop (fixed 5bea207654) + casts (desktop-v1's);
  desktop 670/0; py area suites running.
- 0ee1b59072 voice.elevenlabs_voices (main /api/audio/elevenlabs/voices) + the ElevenLabs voice ID combobox lists
  the account's voices. py test_rpc_voice +1 (stand-in), E2E voice-voices vv1 pass. NOTE: vv1 ran while another
  worker's Electron was up (7 processes): check `pgrep -f electron/dist/electron` is 0 BEFORE each E2E batch.
- After MP10 (review): 55ce299857 pets thumbs queued 3 at a time + refused folder answers no thumb + list
  assertion after a cached thumb; 51be3283b1 Market card shows plugins-v1's `unavailable` sentence and no install
  (plugins.e2e moved its review step off accent-picker, which is now left out). PENDING evidence: post-merge E2E
  batch (bin/post-merge-e2e.sh, detached, waits for no Electron: pm1 plugins capabilities deep-links
  desktop-plugins built-in-features billing-plans mcp mcp-signin pets settings; pm2 flows) -> post-merge-e2e.out,
  e2e/pm1.log, pm2.log; cli_profile_vs_main whole file -> rows9.log (full7's "delete, the root's state.db" rows
  were never rerun). Until pm1 passes, MP10 has NO Electron E2E after the 25c222ef28 merge.
  DUE: per subsystem (billing, pets): branch coverage against 75% and three shuffled single-process runs.
- NEXT (in order, 2026-12-19 15:20; DONE since 10:40: Skills tab, desktop plugins as cards, hosted app drawer):
  (2) Drawer, rest of main's: local-server mode (main shows a local MCP server in the same drawer: LocalServerCard,
  agent-scope availability = server enabled, probe tools as facets; ours opens McpDialog; mcp/mcp-signin/deep-links
  E2E select [data-app] .conn-app-trigger + [role=dialog]: move them in the same commit), Reconnect in the menu,
  account rename inline (main AliasEditor) vs our HostedAccounts form.
  (3) The desktop half of the MCP relay once desktop-host names its receiver (desktop-host.md "From panels" 10:55).
  (4) Pets: 5 main fix replays (most of main's pet fixes are file leaks our in-memory studio avoids by
  construction: say so per fix), info revision (sheet reload when the slug's file changes; reproduce first).
  (5) Onboarding sessionless guide (sized above; needs welcome-trial/anon-auth owners). (6) SSH Update all (needs
  desktop-v1 + shipping). (7) STT/TTS leases (tools-speech + desktop-v1's composer hooks). (8) toolset config panel
  (needs main's TOOL_CATEGORIES matrix in services/setup first), computer use.
- TODO for MP7: checks-s15, just desktop test, E2E first-splash/introduction/usage-stats/built-in-features/settings,
  judge s7 per-capture, rerun full7's non-ENV rows alone, full8 (setsid) at the MP7 head.

## Resume 2026-12-15 02:20 (session 5: build)
- MP6 landed in integration (c468aef260); rw/panels fast-forwarded to rewrite/first-principles d2b7a2f0f0. full6 (queued
  for MP6, never got a slot) killed by its own PIDs; MP6's evidence is the integration batch run.
- uv sync rewrites uv.lock's [options] block (local uv version): `git checkout uv.lock` after every sync.
- a05901dd07 Settings > Advanced > Terminal "Execution Backend" = main's TerminalBackendField (447ca80288): probes dim an
  unavailable backend with "Label: reason", in-use never dimmed, main's schema list + plugins + saved value. E2E
  terminal-backends tb2 3/0 (container stand-in: KUBERNETES_SERVICE_HOST + a docker that exits 1).
  Decision: singularity is NOT in the dropdown (main: a catalogue plugin, left core, 447ca80288 dropped it from the
  static list); the rewrite still runs it natively, and the dropdown offers it when saved, as the toolset picker does.
  A user sets it with `hermes config set terminal.backend singularity` as main's docs say.
- 2d9e28f039 property test terminal-backend-options (3) + probe-read errors reported except `unsupported`.
- ed01f18b5b MCP sign-in held by id: mcp.login -> {url, session}; mcp.login.poll pending/approved/error(reason);
  mcp.login.cancel closes the listener (main mcp_oauth_sessions: 1 per server, 12 max, 15 min TTL, "OAuth cancelled
  by user"). py test_rpc_mcp_signin 4; 3 mutations red (cancel no-op, no one-per-server, done before listener close).
  NOT built: oauth.callback client_redirect_uri relay (remote gateway whose loopback the browser cannot reach).
- c23f3a7946 MCP dialog polls the session (1 s), refusal reason shown, Cancel / close cancels. E2E mcp-signin (stand-ins
  from the integration suite via fixture/mcp_oauth_world.py, xdg-open stand-in on PATH).
- c12ea46913 Execution backend silent on method_not_found (main's row is silent on any failed probe read).
  vercel_sandbox write via config.set accepted (checked by RPC, 03:00).
- E2E now runs on mpwt (detached at the candidate) so the live worktree is never built or mutated by a batch.
- bcb8e26334 hermes.model.nous_portal: one Portal client (connect -> Portal | signed_out/guest/unavailable/unreadable;
  request -> JSON or Refused(Refusal) with main's typed outcome). billing.state moved onto it (answers unchanged).
- c6ff146120 billing.charge / charge_status / auto_reload / keep_going_on_credits. py test_rpc_billing_writes 5;
  differential test_rpc_billing_vs_main 18 steps equal (stand-in Portal tests/integration/nous_portal_standin.py, never
  the real one); 3 mutations red (key not reused, transient not rate_limited, id unquoted). Deliberate difference:
  main joins a relative portalUrl to its default Portal, ours to the account's Portal.
  Asked core/slash: /billing in chats can use hermes.model.nous_portal (written in core-v1.md "From panels").
- ffe79ece77 + 51dae8bff3 billing step-up: providers.login {id: nous, step_up: true} (main step_up_nous_billing_scope via
  signin.begin; scope = prior + billing:manage through install_scope; same Portal/client/inference URL); LoginDone
  remote_spending (granted). py test_rpc_billing_writes +3 (8 total); mutation (billing:manage dropped) red after the
  fixture login stopped holding it. providers.py is not in my ownership list: additive (step_up param, _step_up,
  _remote_spending); say so when landing.
- 824ed5c614 desktop Keep going switch (main KeepGoingOnCreditsRow) + billing-refusal.tsx (main resolveRefusal) +
  page pauses background reads during an approval. E2E billing-keep-going (fixture/billing_portal_world.py).
- 1b76f9bfc2 type counts back to baseline (checks.sh s13 at 824ed5c614 had 4 rows over: Seconds timeout, path-named
  str params, two optional bags): refusal strings "" when absent; charge_status = {charge: tagged outcome}.
- e397e07867 subscription.preview/change/resume/upgrade; differential 27 steps equal (9 new); mutation (cancel body)
  red. Deliberate difference: an unknown quote effect reads blocked.
- 326c76bf41 billing.state: tier_id, tier_order, can_change_plan (main OrgRoleCapability), team, pending downgrade,
  cancellation_effective_at (what the plans view needs). py overview case.
- NEXT (billing): desktop plans view = main plans-view.tsx (254) + use-subscription-change.ts (177) + current-plan
  card: tiers sorted by tier_order, Choose on a higher tier -> portal manage-subscription?org_id=&plan= link (main's
  upgrade is a Portal link on desktop), lower tier -> preview then confirm -> subscription.change, pending banner with
  Undo -> subscription.resume, step-up on insufficient_scope (reuse KeepGoingRow's approve()).
- Checks at c23f3a7946: checks.sh s12 ALL CLEAN (checks-s12.log); contract --check 0; tern --check 0; just desktop test
  658/2: T18 stale-lock (desktop-v1's, known at load) + T20 workspace-children (1500 ms deadline at load 126; passes
  2/2 alone; not touched here); area py 73 passed 0 failed with main set (py-s12.log).

## Resume 2026-12-15 00:25 (session 4, short: the operator asked for status)
- No wip(power-checkpoint). Merged rewrite/first-principles b7ff34b396 (restore fsync fix 4e7a7c249d, gateway-platforms
  MP1, desktop-v1 MP7) -> b5e264f305 (only generated files conflicted: contract.ts regenerated, --check 0; tern
  rebuilt, --check 0).
- full5 (queued 19:06 at 3771097560, never got a slot in 5.5 h, and its tree lacked the sync(2) fix so it would have
  hung) KILLED by its own PIDs. full6 queued at b5e264f305: mpwt moved there (uv sync --all-extras --group dev, just
  install), detached bin/full6.sh -> tmp/panels/full6.out (ends "rc=N"; results tmp/panels/full6/homes). A resumed
  agent reads it, classifies failures against the integration's full run 14 and the known ENV rows, records the
  result in MP6 below, deletes full6/.
- Next, in order: Settings > Execution backend dropdown (main reads the same probes); MCP oauth session flows +
  status pills; onboarding chat run (needs an RPC; size first, then wire desktop-host's window.size); Skills tab on
  main's catalogue; billing 1/11; voice 7/17; pet.thumb url; toolset config panel; SSH Update all; telemetry check.

## Resume 2026-12-14 18:20 (session 3)
- MP4 held by W0 (integration.md 16:2x: "full4 23 failed unclassified"). full4 (9f37785b66 on base 01cb94757f) is
  UNCLASSIFIED pending full5 vs W0's full13 (both at 87288d4c0f-based heads). Rows proved so far:
  * test_cli_vault_vs_main = ENV: red in an all-extras venv (keyring installed: ours says "keyring.backends.fail",
    main's venv "feature is not installed"); with keyring uninstalled the 3 vault/messaging differentials pass
    6/6 (tmp/panels/vault-env.log), main set via tmp/panels/bin/mainenv.sh (HERMES_MAIN etc. as shards.py).
  * test_tern_surface x2 = MINE: the tern bundle embeds the wire contract; my rpc additions left entry.js stale
    (build.ts --check rc=1). Rebuilt 44b9d145ba (--check 0).
  E2E mp6: 86/1, the 1 = desktop-plugins live views: rerun in mp7; if red, rerun on a build of 87288d4c0f.
- Merged rewrite/first-principles 87288d4c0f -> 9c6e832b20 (assembly.py imports both kept; contract regenerated).
  checks.sh s7: all clean but hermes.tools bare_time 80>79 (mine: _daemon_timer delay) -> fixed 1aeb0587e9
  (Seconds via seconds()). checks.sh s8 at 44b9d145ba: tmp/panels/checks-s8.log.
- MP4 is SUPERSEDED by MP5 (do not land 9f37785b66 on its own; MP5 contains it). full5 runs at 3771097560 (mpwt
  moved there before it got a slot), see the MP5 entry. mpwt may be moved again only after full5.out ends "rc=".
- Session 3 slices: MCP key/status/health/bearer, terminal backend picker, Agents/Kanban switches; MP6 started
  after the MP5 pin with three fixes from a review (c48a2198f9, abe569159e, 06806c856d).

## Resume 2026-12-14 08:55 (power loss 08:21): done
- wip(power-checkpoint) 93e6ea82e8 (vault manager backend) verified (contract regenerates equal, checks clean, its
  tests pass; scratch sources.bak == sources.py, nothing planted) and completed in 7f56d92687. The full suite that
  died (full3, 07:38, waiting for a slot) is requeued at the MP4 candidate. E2E first-splash/introduction rerun
  (two test-timing fixes fa176f92b8, c1cafbe361; app unchanged).

## Merge points (newest first)

- MP17 RECORDED 2026-12-19 15:52, head 753876cb14 = MP16 f3c18a0d7f + cbb415ead3 (drawer disconnect without the
  oxlint-disable that 77364fe019 had added: recursive helper, same behaviour) + merge of rewrite/first-principles
  c2d5d582d4 (batch 21; no conflicts, contract + tern --check clean). SUPERSEDES MP16-MP10. Evidence at 753876cb14:
  checks.sh s27 ALL CLEAN (incl. `just types`: 0 rows over, the base's casts row is gone); just desktop test 697/0;
  renderer property 458/0; E2E c12 connection-sheet + mcp + mcp-signin + deep-links 9/0; py connectors rpc/tools,
  messaging vs main, pets, plugins rpc all pass. Mutation m1 (signedIn back to live.length) -> the no-accounts
  test red, restored.
  Say when landing: MP13's list, plus (21) the not-connected preview says destructive tools "Start off" exactly as
  main's (connection-sheet-parts.tsx hardcodes it by facet); neither main's desktop nor ours writes that default
  after the first sign-in: it is the Portal's.

- MP16 RECORDED 2026-12-19 15:28, head f3c18a0d7f = MP15 ab6d12391f + 8e89b50723 (connected app with unreadable
  accounts stays connected; drawer shows the directory notice) + f3c18a0d7f (not-connected app previews its facets:
  Starts on / destructive Starts off, no switches). SUPERSEDES MP15. Evidence at f3c18a0d7f: checks.sh s26 ALL
  CLEAN except `just types` renderer casts 45>42 (desktop-v1's); E2E c11 connection-sheet 4/0; renderer property
  451/0 at 77364fe019 (no property-tested module changed since).

- MP15 RECORDED 2026-12-19 15:12, head ab6d12391f = MP14 77364fe019 + ab6d12391f (E2E connection-sheet with
  fixture/connectors_world.py: a local connector gateway + Portal connector API). SUPERSEDES MP14. Evidence: E2E c9
  connection-sheet 2/0 at ab6d12391f (connected drawer: CONNECTED, account, facet rows; Write off saves exactly the
  write tools; Review all; Available to agents off; Disconnect asks, removes, closes); checks as MP14 (s25; only
  test files since). (20) of MP14 is answered: the connected drawer now has an Electron E2E.

- MP14 RECORDED 2026-12-19 15:05, head 77364fe019 = MP13 2e62fa6c5b + f4b1d655ed (drawer: Available to agents +
  Tool permissions facet rows, tool-facets.ts, useConnectorPolicy) + 77364fe019 (drawer header menu: Refresh tool
  list, Disconnect with main's confirmation layer). SUPERSEDES MP13. Evidence at 77364fe019: checks.sh s25 ALL
  CLEAN except `just types` renderer casts 45>42 (desktop-v1's); renderer property 451/0 (incl. tool-facets 2,
  mutation red); E2E as MP13 (c7: the Connections page; no E2E reaches a hosted app). Connected-state drawer not
  visually checked (the judge fake answers no connectors.tools).
  Say when landing: MP13's list, plus (20) the connected drawer's cards and menu have no Electron E2E: they rest on
  the property test and the existing connectors RPC tests (test_rpc_connectors).

- MP13 RECORDED 2026-12-19 14:55, head 2e62fa6c5b = MP12 8aa667ac5f + 2e62fa6c5b (a hosted app opens main's 640px
  drawer: ui/sheet.tsx, ui/status-label.tsx, connections/connection-sheet.tsx; AppDetails dialog body removed).
  SUPERSEDES MP12. Evidence at 2e62fa6c5b: checks.sh s24 ALL CLEAN except `just types` renderer casts 45>42
  (desktop-v1's); E2E c7 mcp + mcp-signin + deep-links 6/0 (the Connections page they open); judge shoot of the
  drawer (tmp/panels/judge/shoot2/zz-sheet-portal/sheet.png). No E2E reaches a hosted app (Portal connector API).
  Say when landing: MP12's list, plus (18) the hosted drawer is partial: no header menu, no Available to agents
  card, no local-server mode (a local MCP server still opens its dialog); (19) ui/sheet.tsx and
  ui/status-label.tsx are new shared ui files (desktop-v1 may want them for its own sheets).

- MP12 RECORDED 2026-12-19 14:45, head 8aa667ac5f = MP11 4f86631e31 + 3be28202f5 (messaging Available to install =
  main's: catalogue title else name, first sentence, sorted by title) + 8aa667ac5f (judge backdrop messaging.list
  re-recorded). SUPERSEDES MP11. Evidence at 8aa667ac5f: checks.sh s23 ALL CLEAN except `just types` renderer casts
  45>42 (desktop-v1's); test_messaging_page_vs_main 5/0 (+1 vs main's recording; sort mutation red),
  test_gateway_messaging + test_rpc_plugins green (18 passed); E2E c6 messaging 4/0; judge s12 routes-portal
  messaging differs ONLY by main's API server + Relay rows (gateway-v1's). Everything else as MP11.
  Say when landing: MP11's list, plus (17) an included port (homeassistant, hermes-mobile) is named and summed up
  under Available to install as the catalogue lists it, as main's list does.

- MP11 RECORDED 2026-12-19 14:10 (no full suite: LEAD-1219 item 11), head 4f86631e31 = MP10 547372c127 + 55ce299857
  (pets thumbs 3 at a time) + 51be3283b1 (Market: left-out plugin's sentence, no install) + 5b38e76d22 (merge of
  rewrite/first-principles 3f8e17d5ec: only contract.ts/tern bundle conflicted, regenerated, --check 0) + 554d479bb3
  (Skill Hub E2E on main's index rows, offline) + 9c33e81b53/e883ba94aa (Skills tab = main's catalogue) +
  4f86631e31 (desktop plugins as Market cards). SUPERSEDES MP10 (batch 21 may take this instead, or MP10 then this).
  Evidence at 4f86631e31: checks.sh s22 ALL CLEAN except `just types` renderer casts 45>42 (desktop-v1's);
  just desktop test 686/0; renderer property 449/0 (incl. skill-catalog 3, market-packages 1; both mutations red);
  E2E c3 capabilities 9/0 (e883ba94aa), c4 desktop-plugins + plugins 7/0, c5 capabilities + deep-links + settings
  19/0 (4f86631e31); area py 80 passed 0 failed with main set (billing + differential, mcp x3, pets, plugins, vault
  x2, voice, skill hub; py-s22.log). pm1's 2 reds after the 25c222ef28 merge are fixed (one was plugins-v1's
  index-row change vs my fixture, one my own 51be3283b1 test using a featured plugin).
  Say when landing: MP10's (1)-(13), plus (14) the Skills tab lists installed + official optional skills; main's
  public ~100k-skill docs snapshot is not browsed (Hub search reaches the registries); (15) Skills bulk (All, Disable
  unused) acts on the whole agent as main's, not the filtered view (the old rewrite page did the filtered view);
  (16) the skill card no longer shows "used N x": the skill's detail does, as main's.

- MP10 RECORDED 2026-12-19 10:37 (full suite pending), head 547372c127 = MP9 + 547372c127 MCP OAuth relay for remote
  backends (mcp.login client_redirect_uri + mcp.login.callback; one acceptance rule for the backend listener and
  the relay). SUPERSEDES MP9/MP8/MP7: land MP10. Integration unchanged since the MP9 merge (25c222ef28).
  Evidence at 547372c127: checks.sh s20 ALL CLEAN except `just types` renderer casts 45>42 (desktop-v1's);
  contract/tern --check 0; MCP area py 88 passed 0 failed with main set (signin incl. relay, keys/status, rpc,
  manage, cli, cli oauth, tools mcp, key differential). Everything else as MP9 (no desktop/renderer change since
  c0b01c3f33: the desktop does not send client_redirect_uri yet). NO Electron E2E has run after the 25c222ef28
  merge yet (m9/bp5 were before it): post-merge batch pending (see the review note above NEXT); the
  cli_profile_vs_main base claim rests on full15 failing other rows of that file, rows9 reruns it whole. full8 re-queued 10:37 at 547372c127.
  Say when landing: MP9's (1)-(12), plus (13) the desktop half of the relay waits on desktop-host (asked in
  desktop-host.md 10:55).

- MP9 (SUPERSEDED by MP10) RECORDED 2026-12-19 10:40 (full suite pending), head e0d0afb803 = MP8 + 0ee1b59072 ElevenLabs account voices +
  c0b01c3f33 MCP dialog (live tools on open when a chat holds the server; Test sends refresh: true = main's explicit
  refresh) + merge of rewrite/first-principles 25c222ef28 (14a3c29b9f; only contract.ts/tern bundle conflicted:
  regenerated, --check 0) + d4cfee63ed (boundaries + any_map from the voices read, back to baseline) + e0d0afb803
  (pets.thumb on the read lane: the plugin pool is 2). SUPERSEDES MP8 and MP7: land MP9.
  Evidence: checks.sh s19 at e0d0afb803 ALL CLEAN except `just types` renderer casts 45>42 (desktop-v1's, LEAD-1219 3);
  contract/tern --check 0; just desktop test 670/0 + renderer 669-670/0-1 (settings.test.ts concurrency timeout at
  load 73 once, 3/3 alone; 670/0 at 14a3c29b9f); tern tests 25/0; just tui test 210/1 = "/verbose focus" (the
  terminal UI's; integration's own tui-b20.log at 10:00 has the same failure: base); area py 112 passed 0 failed
  with main set at 14a3c29b9f (billing + differential, mcp x6 + key differential, pets + studio, voice, memory
  status, terminal backends; py-s18.log), voice/tts + pets re-run green after d4cfee63ed/e0d0afb803; judge s10 at
  14a3c29b9f: settings 14/24 + routes 11/15 structure-equal (= s9; billing equal), first-launch/no-provider differ
  only by main's Classic switch; E2E m9 at c0b01c3f33: mcp (incl. live-tools test) + mcp-signin + pets + pet-studio
  + settings + voice + voice-voices 63/1, the 1 = flows.e2e "resume after the app restarts" (desktop-v1's file,
  pulled in by voice.e2e's import; "timed out waiting for the first window" at load ~80); bp5 billing 4/0.
  setup differential alone: exactly the 3 known ENV rows (existing-quick, first-blank-finish, first-blank-walk);
  cli_profile_vs_main rows are in integration's own full15 (base). full8 re-queued at e0d0afb803.
  Say when landing: MP8's (1)-(10), plus (11) Hub.live in tools/mcp/hub.py, tts/voices.py + handlers/voice.py,
  tools/media/petdex.py are outside my ownership list (additive; notes in deps-mcp.md, tools-speech.md);
  (12) the Portal stand-in's keepGoingOnCredits shape changed (told core-v1.md, slash.md).

- MP8 (SUPERSEDED by MP9) RECORDED 2026-12-19 09:52 (full suite pending), head 87d50069ab on integration d2b7a2f0f0 (unchanged since). =
  MP7 + 1038aa88be billing overview fixes (keepGoingOnCredits {enabled}, grandfathered tier, org_id) + 3c5617f952 /
  602d8a802e desktop Plans view (Choose / in-app downgrade with quote / Undo / Verify-to-continue step-up /
  bview=plans) + 52d7d0fad1 mcp.probe live-first + OAuth-without-token + de68b3ff29 monthly cap row +
  5bea207654 lint + 87d50069ab pets.thumb. SUPERSEDES MP7 (land this one).
  Evidence at 87d50069ab: checks.sh s17 ALL CLEAN except `just types` renderer casts 45>42 (desktop-v1's, LEAD-1219 3)
  (checks-s17.log); contract/tern --check 0; just desktop test host 670/0, renderer 669/1 = settings.test.ts
  "concurrent settings changes" 5 s timeout at load 73 (not touched here; 3/3 alone); renderer property incl.
  billing-plans 10, telemetry/first-splash/landing; area py 99 passed 0 failed with main set (py-s16/s17: billing
  writes + differential vs main, mcp keys/status/signin/rpc/manage/cli + key differential, pets + pet studio);
  E2E bp5 billing-plans + billing + billing-keep-going 4/0; s15 (first-splash, introduction, usage-stats,
  built-in-features, settings, plugins) 20/0 at 8d362cd707; replays red: 5 plan rules, keep-going bare bool, MCP
  live path dropped, token check dropped. Full suite: full8 re-queued at 87d50069ab (09:56), no slot yet;
  integration's batch run is the evidence (LEAD-1215 1). full7 rows alone: agent_patterns, core_optional_native,
  compaction pass; vault + setup = known ENV rows; cli_profile_vs_main teardown "left processes" = main's own
  python children at load 80 (cli's file).
  Say when landing: as MP7 (1)-(6), plus (7) RefusalLine now offers "Verify to continue" for insufficient_scope
  anywhere it is used; (8) the Plans view keeps its back arrow on direct entry (main hides it for a breadcrumb we
  do not have); (9) mcp.probe compares url/command/args before trusting a live connection (stricter than main);
  (10) the gallery pet thumbnail has no Electron E2E (online gallery needs petdex.dev).

- MP7 (SUPERSEDED by MP8) RECORDED 2026-12-19 (full suite pending), head 4314615774 on integration d2b7a2f0f0 (merged; integration has not
  moved). = c12ea46913 (Execution backend row, MCP sign-in sessions) + billing (nous_portal client, billing writes,
  step-up, subscription routes, overview plan fields, Keep going switch) + 5f3b38239f e2e fix + 8d362cd707 TS type rows
  back to baseline (LEAD-1219 item 3) + 4314615774 judge backdrop billing.state re-recorded.
  Evidence at 4314615774/8d362cd707: checks.sh s15 ALL CLEAN except `just types` renderer casts 45>42 (desktop-v1's,
  LEAD-1219 item 3; record 11, jsonParse 8 = baseline) (checks-s15.log); just desktop test 660/0 (desk-s15.log);
  renderer property 423/0; E2E s15 first-splash, introduction, usage-stats, built-in-features, settings, plugins 20/0;
  E2E sb2 billing-keep-going/billing/settings 12/0 (326c76bf41), sb3 mcp-signin 2/0 (5f3b38239f); judge s9
  settings 14/24 + routes 11/15 structure-equal (billing equal again after the backdrop; = rp8/vt2), first-launch and
  no-provider differ only by main's "Switch back to classic"; area py 125/0 at 326c76bf41 (py-s14.log);
  contract/tern --check 0 (s14; no wire change since). full7 at 326c76bf41: shard 2 hit 3600 s, not evidence; its
  failing rows rerun alone (see below). full8 queued at 4314615774 (bin/full8.sh, setsid -> full8.out).
  Say when landing: (1) providers.py (not mine) gains step_up/_step_up/_remote_spending, additive; (2) singularity
  not offered in the dropdown (main); (3) no oauth.callback relay for remote gateways; (4) the plans view is not built
  (backend ready); (5) the guidance ledger now drops unknown keys and off-list marks on write, as main's sanitize does,
  and telemetry.prop asserts that instead of "every other key verbatim" (consent.ts + its test touched: told
  desktop-v1); (6) connectors.list in the judge backdrop kept as recorded (the hosted directory gained Google Sheets).

- MP6 LANDED (integration c468aef260), head b5e264f305 = MP5 b8fc753167 + c48a2198f9 mcp.status:
  config.yaml wins over a conversation's stale hub (config disabled/removed no longer read as connected/plugin) +
  abe569159e terminal picker neither probes nor changes a profile run elsewhere + 06806c856d MCP dialog status re-read
  after a switch or edit + merge of rewrite/first-principles b7ff34b396. SUPERSEDES MP5 (land this, not b8fc753167).
  Checks at b5e264f305: checks.sh s11 ALL CLEAN (ty, ruff, boundaries, patterns, slop 0 rose, types 0 over,
  just typecheck/lint/fmt-check 0; tmp/panels/checks-s11.log); contract --check 0; tern build --check 0; area py
  69 passed 0 failed with main set (mcp, mcp keys/status, memory status, terminal backends, vault, vault sources +
  4 differentials vs main; tmp/panels/py-m9.log); just desktop test 656/1, the 1 = connections-store T18 stale-lock
  property (desktop-v1's file, untouched here; 1 of 3 alone fails at host load 103, same row seen at MP5 at load 60).
  Electron E2E: none rerun at this head (MP5's tb1/st1/fe2/mp7 sets stand; MP6's three commits are a backend status
  merge, a backend guard and a dialog re-read, each with its own test). Full suite: full6 queued (see Resume).
  The plain-speech list (a)-(e) under MP5 still applies; (f) is fixed here.

- MP5 (SUPERSEDED by MP6, do not land alone), was PINNED at b8fc753167 (session 3; supersedes MP4): MP4 re-cut + MCP slice (key, status, health toasts, bearer field, dialog
  status) + terminal backend picker + Agents/Kanban switches. HEAD 3771097560 (merged 87288d4c0f = integration
  head at 19:20). At 3771097560: checks.sh s10 ALL CLEAN (ty, ruff, boundaries, patterns, slop 0, types 0,
  typecheck/lint/fmt-check 0); contract --check ok; tern build --check ok; just desktop test 656/0; just tui
  test 231/0; tern tests 25/0. full5 now runs THIS head (mpwt moved to 3771097560 before its slot; synced
  --all-extras --group dev, just install, tui build). Earlier evidence:
  checks.sh s9 + fixes 764ff74a60 (ty/ruff/boundaries/patterns/slop/types clean after the fix; re-run at the final
  head), just typecheck/lint/fmt-check 0, just desktop test 655/1 (the 1 = connections-store T18 stale-lock
  property at host load 60, passes alone: not mine), area py 156 passed 0 skipped with main set (py-m8.log).
  E2E mp7 (all 20 of my files at 44b9d145ba = MP4 re-cut): 111 pass / 0 fail (the mp6 desktop-plugins red is
  gone). mcp1 (mcp, deep-links, settings at ~03f13e745f): 11/2: bearer test asserted YAML layout (fixed
  fea8493563, value matched), settings "one guidance switch" timed out (desktop-v1's setting; passed in mp7;
  host load 60): rerun st1 below.
  Judge rp8 at 43bfbfe564: routes-portal/settings-portal/first-run/no-provider unchanged vs rp6/vt2 (14/24
  settings equal) except capabilities; cap10 at 7053e3da24: capabilities 0.177% px, differs only by main's
  Radio card (not built) and the catalogue error text.
  E2E after the cut (worktree builds): tb1 terminal-backends + capabilities 10/0; st1 settings + mcp + plugins
  14/0 (the guidance timeout in mcp1 was load: passes here; bearer test passes); fe1 built-in-features 1/1 ->
  test quits before relaunch b8fc753167 -> fe2 2/0. Branch head b8fc753167 (3771097560..b8fc753167 = desktop/TS
  and e2e only: feature card dialog, MCP sign-in poll, e2e fixes; typecheck/lint/fmt-check 0 at each).
  Say plainly when landing: (a) the Agents/Kanban switches store main's choice but gate nothing yet (Kanban reads
  Off while it is still in the rail; the gates are bots'/desktop-v1's, asked 19:05) - the lead decides whether
  this lands before the gates; (b) mcp.set_key keeps other headers where main replaced the block (deliberate);
  (c) the container `unavailable` docker path (447ca80288) has no red test on this host; (d) the MCP health toast
  and the sign-in poll (5a2811df91) have no Electron E2E; (e) main's Settings "Execution backend" dropdown that
  reads the same probes is not built; (f) MCP status merge bug (config disabled/removed read as connected/plugin)
  found after the pin: fixed in MP6 c48a2198f9, plus the terminal picker's ownership guard abe569159e.
  ONLY PENDING: full5 = full Python suite at 3771097560 (detached bin/full5.sh -> tmp/panels/full5.out, ends
  "rc=N"; mpwt is that tree; ~3rd in the queue at 20:10, behind gateway-v1 and plugins-v1). When it ends:
  classify every failure against W0's full13 at 87288d4c0f (tmp/w0/full13.out) and the known all-extras ENV rows
  (setup x3, test_cli_vault_vs_main keychain), rerun mine alone, then mark this MP5 RECORDED with head
  b8fc753167 (run checks.sh once more there; delete tmp/panels/full5/ after reading).

- MP4 (SUPERSEDED by MP5, do not land alone) (vault password managers + first-run splash/newcomer landing + messaging fix), head 9f37785b66 (=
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
  - [~] 43bfbfe564 (session 3): plugins/decisions.ts = main's pluginDecisions.v2 store (v1 migrated; Agents default
        on, Kanban/Radio default off as main), services.features, Market rows Agents + Kanban with switches
        (plugins/built-in-features.tsx); prop feature-switches 4. Gates are the owners' (told bots.md, desktop-v1.md
        19:05). Judge capabilities to re-run (rows added above the desktop plugins).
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
  - Sized 2026-12-19: main tui_gateway/methods_onboarding.py (386 lines: onboarding.state/set_run/start/skip/ended;
    run flag + first-chat flag in the ROOT profile's config.yaml whatever profile the backend runs; `eligible` = the
    desktop's local backend with something to carry the first chat; main is mid-migration from the conversational
    run to a sessionless setup guide: _retire_conversational_runs, guide_progress) + hermes_cli/onboarding_run.py,
    install_state.py, onboarding_due + desktop components/onboarding/* (4.4k lines) + first-run/* (711: kickoff,
    intro, assembly with window.size from desktop-host 909f8b9d7a). Touches core sessions (the opening turn),
    services-setup (provider), desktop-v1 (composer/chat). A slice of its own (several sessions); start with the
    sessionless guide state (onboarding.state {run, eligible, guide progress} + set_run) as main is heading there.
- [ ] settings captures that differ and are mine: config-memory (equal since MP1), config-voice (only the gpt-live
      voice combobox name: main's is its placeholder "Not set", ours the setting's label; kept, accessibility),
      vault (above), plugins (bundled security-guidance declares settings). about (trailing period) and system
      (background-setting alert) are desktop-v1's pages.
- [ ] gallery screenshots of each finished screen beside main's golden
### 2. Settings panels end to end (main behaviour + FIXES.md, main's markup, Electron E2E + judge, backend in owning pkg)
- [~] MCP 8/17 -> 11/17 (OAuth flows start/callback/status/cancel, test, tools set, servers set, set_api_key, reload)
  - SLICE 5 (2026-12-14 session 3): backend 6dfce51e25 + e4b0d7caf5: mcp.set_key (main set_api_key: .env first,
    config gets Bearer ${VAR} header / env ${VAR}; Bearer prefix stripped #37792; empty/bare refused, nothing
    written; other headers KEPT = deliberate difference from main) and mcp.status (config rows + open
    conversations' hubs via AgentEngine.mcp_hubs/Session.mcp; never connects; rows carry `local`). One
    implementation of MCP_<NAME>_API_KEY + bearer rule (tools.mcp.commands, CLI uses it). py:
    test_rpc_mcp_keys_status.py 9 (3 mutations red: probe in status, hub merge dropped, bearer rule dropped);
    differential test_rpc_mcp_key_vs_main.py (7 steps equal to main's handler; red when ${} braces drop).
    Desktop 5d0dad3de9 + 776de32efc: capabilities/mcp-health.ts (main store/mcp-health.ts), Add server Auth
    None/OAuth/Bearer token -> mcp.set_key after add, toast secondary action, Connections ?server= opens it.
    Renderer tests mcp-health.test.ts 8; FIVE main fixes replayed red (c9277d25b9 snooze after restart,
    42f2067092 coalesce, d2b3465bf6 local never nags, fd267bb324/epoch one source, 68eb059863 daily re-nudge).
    just desktop test 652/0. E2E mcp (bearer test added) queued: bin/mcp-e2e.sh -> mcp-e2e.out, e2e/mcp1.log.
    Ask core-v1/rpc owners: AgentEngine.mcp_hubs + Session.mcp are 2 small read-only additions (noted below).
  - Left (main): oauth.start/poll/cancel/callback session flows (ours: mcp.login opens the browser + local
    callback), mcp.servers.test cached-tools path, reload; status pills on the MCP dialog.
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
    (empty row + Add as the card's last row: already as main's RedesignVault, checked session 3.)
- [ ] billing 1/11 (auto_reload, charge(+status), keep_going_on_credits, step_up(+verification), subscription.*)
- [ ] pets 4/17 (generate/hatch + progress, cancel, disable, export, remove, rename, scale, thumb, gallery, info.meta)
  - Audit (session 3): the count is an artefact of the redesigned wire. disable/scale = config writes of
    display.pet.enabled / display.pet.scale (pet-settings.tsx useConfigValue; CHECK main's scale clamp
    hermes_cli/pets.set_pet_scale is applied by the settings schema); export/remove/rename/select/install =
    pets.select/pets.read; generate/hatch/cancel = pets.studio. Real gaps: main's pet.thumb with `url` (idle frame
    of a NOT-installed gallery pet in the picker), pet.info send-once revision (desktop sprite reload), pet.cells
    (terminal UI's, not mine).
- [ ] voice 7/17 (elevenlabs voices, voice-config, stt/tts leases, wake feed/pause/resume/start/stop/status)
- [~] toolset panels: terminal backend (backends list/set), computer use (status, permissions grant), toolset config/
      models/provider/post-setup
  - SLICE 6 terminal backend DONE (session 3): 52417a44fb hermes.tools.exec.picker (main's rows + probes) + RPC
    tools.terminal.backends (Lane.PLUGIN) / tools.terminal.select; py test_rpc_terminal_backends.py 7 (stand-in
    docker/podman on an own PATH); differential test_rpc_terminal_backends_vs_main.py 4 scenarios equal to main's
    dashboard handlers (8167059831; red on 2 mutations). Desktop 3ea0ca3601 capabilities/terminal-backends.tsx in
    the terminal toolset dialog (asks before a needs-setup pick; unavailable dimmed); E2E
    terminal-backends.e2e.test.ts written, TO RUN after mcp1.
  - Left: computer use (main: macOS TCC grant + status; ours display.* design), toolset config panel (main
    toolset-config-panel.tsx 986 lines: provider/model/post-setup per toolset).
- [~] memory settings (slice 1): memory.status (rpc, Lane.PLUGIN) over hermes.plugins.memory_backends (moved down
      from services.memory.providers.backends, one implementation for CLI/doctor/RPC); desktop MemoryLayers reads it
      (status pill, "not available in this version ... built-in memory is used; settings kept"), provider select as
      main ("Built-in only" + runnable providers + the saved one). py tests/integration/test_rpc_memory_status.py 9
      pass; e2e memory-settings.e2e (written, to run); judge config-memory structure differs -> equal.
- [ ] SSH host install and update (desktop-v1 built 52826820d9 + 225ea295ce; left: Update all fan-out, recovery journal)
  - Sized 2026-12-19: main's Update all (connections-registry.tsx updateAll -> ipc hermes:connections:update-all ->
    electron/update-order.ts updateAllConnections) confirms naming every machine by kind, then runs remotes before
    the local handoff: ssh -> managed SSH update (ours: connections.updateManaged exists), remote gateway -> POST
    /api/hermes/update on that backend (no rewrite equivalent found), local -> applyUpdates (app self-update:
    shipping's), cloud skipped (platform updates it); onlyTargets binds each listed id to its endpoint (a row since
    pointed elsewhere = skipped 'target-changed'); one toast per row. Needs a main-process channel (desktop-v1's
    main/connections) + a remote-gateway update RPC + shipping's local apply: not renderer-only. Next owner talk:
    desktop-v1 + shipping.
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
(panels, session 3: not in rewrite/first-principles 87288d4c0f yet; the card shows `unavailable` once it lands.)
`plugins.search` offers also carry `unavailable`: the plain sentence when this version leaves the plugin out
(feishu, qqbot, the importers, accent-picker, ...), "" otherwise; `plugins.inspect` / `plugins.install` refuse such
a name with that sentence (kind invalid_params) before fetching anything. Show the sentence on the card instead of
an install button. rw/plugins-v1 1450e0f381.

## From integration (W0, 2026-12-14 ~10:35 UTC): one Electron window for the integration E2E set, please
Item 5 needs the whole desktop E2E set (main-process + renderer, ~40 min) at the integration head e0b0476329, alone.
My waiter (tmp/w0/e2e-b8/wait-run.sh) starts when no Electron has run for 60 s. When your current Electron batch
ends, please hold the next one until tmp/w0/e2e-b8/RUN shows "renderer rc=" (or ~45 min).

## From desktop-host (2026-12-14 19:40 UTC): file boundaries for the Electron main process
New worker desktop-host (plan plans/desktop-host.md) takes the main process at parity: native menus, tray,
permissions, notifications, windows and pop-outs, deep links, single instance, HUD and Quick Entry, the IPC ledger
(each of main's 307 channels kept, merged or not needed with a reason: contracts/desktop/ipc-ledger.tsv).
Files I will edit: apps/desktop/main/** (not main/updates/**, appimage.ts, install.ts, mac-install.ts: shipping;
not main/connections/** or group-journal.ts: desktop-v1 / bots keep those), apps/desktop/preload/**,
apps/desktop/ipc/** (not ipc/group.ts: bots), the main-process tests under apps/desktop/tests (not the artifact
E2E: shipping). New channels go in new ipc/features/<name>.ts files to keep merges small; shared hot files
(ipc/channels.ts, ipc/index.ts, main/app.ts, main/windows.ts, ipc/types.ts) get one-line additions only.
I do not edit apps/desktop/src/**: a renderer hook a host channel needs is asked under "From desktop-host" here.
From desktop-host (19:46 UTC): rw/desktop-host 909f8b9d7a adds `window.size` (send {mode: 'onboarding'|'normal'}),
main's `chatOnboarding.size`: first-run onboarding's setup chat size, and back. main's renderer calls it in
components/onboarding/first-run/assembly.ts (lines 53, 76, 88, 148): 'onboarding' when the setup chat opens,
'normal' when it ends, is skipped or replayed from Settings. Your onboarding code: wire those calls when my merge
point lands (until then the channel does not exist on integration).

## From integration (W0, 2026-12-14 23:30 UTC): merge the integration branch before (re)queueing a full run
rewrite/first-principles = b7ff34b396 carries 4e7a7c249d: `hermes import` no longer calls sync(2), which hangs forever
(D state, unkillable) on this host since 19:12. A full run of a tree without it hangs in test_services_backup_vs_main
/ test_services_backup_roundtrip until its shards.py timeout. Batches 15-16 landed: gateway-platforms MP1, desktop-v1 MP7.
- (integration 02:15) your merge point landed in batch 18: rewrite/first-principles = d2b7a2f0f0 (pushed). Merge it before your next merge point.

## From integration (W0, 2026-12-15 04:00 UTC): MP6 raised the TS type ratchet; fix first in MP7
`bun scripts/lint/ts_types.ts check` (= `just types`; NOT part of _refs/checks.sh, so neither of us saw it) at
integration d2b7a2f0f0: renderer record 15 > 11 and renderer jsonParse 9 > 8, both from MP6 (c468aef260 vs
e9b9db51cf). Sites: untyped records apps/desktop/src/onboarding/guidance.ts:40, :46, :74 and
onboarding/landing.ts:28 (`Record<string, unknown>` ledgers: decode with the s.* schema helpers into a typed
ledger); JSON.parse in apps/desktop/src/plugins/decisions.ts (read through s.parseJsonText like the other app
files). Please fix and record MP7; I land it first in the next batch. (renderer casts 45 > 42 predates you:
already over at fea2c64632; sent to desktop-v1.)

## From desktop-host (2026-12-19 15:35 UTC): the MCP OAuth redirect receiver is in rw/desktop-host 5ae2d95c77
Answer to your 10:55Z ask. Three invoke channels, main's shape (ipc/features/mcp-oauth.ts, types exported from
@hermes/desktop-ipc as McpOAuthListener / McpOAuthRedirect):
- `mcpOAuth.listen` () -> `{ id, redirectUri }` (`http://127.0.0.1:<port>/callback`; at most 8 pending)
- `mcpOAuth.wait` `{ id, timeoutMs? }` -> `{ code, state, error, iss }` (each string | null; error is the provider's
  or 'cancelled' / 'timeout waiting for OAuth callback' / 'listener not found'; held to 1 s..15 min, 5 min default;
  the listener is gone after it answers)
- `mcpOAuth.cancel` `{ id }` -> null (call it from your finally when the flow fails or the person cancels)
Every listener also closes at quit. It lands with my next merge point (MP5).
