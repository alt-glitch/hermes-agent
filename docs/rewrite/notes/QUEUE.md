# Lead queue (overall lead's own notes)

OPERATOR RULES (binding):
- Full rewrite from first principles. Nothing but the end-user experience stays. All code, modules, tests, types
  authored fresh as if written today. Only read hermes-agent `main` (= _refs/hermes-baseline, 770108ef16).
- Every agent: model opus, effort high (never xhigh/max). At most 6 leads at once; each lead at most 2 children.
- Large deletions serialized. Commit often. No push/PR/CI. Work only in hermes-agent and _refs.

## State (clean slate made at d68741675d)
- rewrite/first-principles = src/hermes/{core,store,model,tools,agent,cli} + tests/ + contracts/ + formal/ + scripts/{contracts,metrics}
  + content (skills, optional-skills, locales, docs/content, assets, plugin-catalog, README etc). No old code.
- Judge: scripts/contracts/capture.py check -> "MATCH: n of 497". Clean-slate start: 450 (444 help pages + 6 outputs).
  Golden files = main exactly; deliberate differences in contracts/intended/ + REASONS.md. Fixtures: contracts/fixtures/.
- Briefs: notes/briefs/COMMON.md + FRESH.md; per-lead prompts saved in notes/briefs/fresh/<id>.md (relaunch from these).
- Worktrees: _refs/wt2/<id> (branch rw/<id>), made by _refs/mkwt.sh. Old in-place branches renamed old/* (not references).
- Plans: notes/plans/<id>.md (interface table on top). Old plans in notes/plans/abandoned/.

## Running (launched after clean slate)
core (store/model/tools/agent), cli, pm (+packaging later), rpc (+packages/wire, ACP), desktop-main (+JS workspace), desktop-ui

## Next, as slots free
- After core publishes interface table: model-wires (Anthropic, Responses/Codex, Bedrock, Gemini, credentials, pool, OAuth, aux),
  tools-families (web, MCP, memory, delegation tool, media, the rest), exec (backends + approval; security boundary),
  agent-features (compression, delegation, checkpoints, memory, context files)
- After rpc publishes wire: tui (apps/tui, fresh; Ink fork decision), web dashboard (apps/web)
- gateway runtime, platforms (21+ adapters), cron, services (update incl. taking over installs of main, service managers, kanban, backup, plugins)
- docs app build, AGENTS.md fresh, justfile/dev toolchain, CI workflow files
- End: final measurements vs main, LOC table, DECISIONS.md, decisions.tsv audit, cross-model review, final report.

## To tell the operator in the final report
- Early baseline setup used operator's UV_CACHE_DIR under ~/.hermes/cache/uv.
- A helper downloaded an Electron binary to ~/.cache/electron (outside allowed trees); left in place.
- /tmp/hermes-contract used as temp root by the contract harness.
- Host crash (RAM bit flip) mid-run; first ~day of work was an in-place refactor, abandoned at operator's direction.

## Facts worth keeping (measured on main)
- one-shot hermes -z: ~9 s, 18 metadata probes before first chat request, ~7 s is starting a background gateway.
- --version 175 ms, --help 357 ms, config path 378 ms, status 1249 ms, prompt-size 2637 ms; python floor 10-16 ms.
- list 20 of 2000 sessions 3.94 ms; tools[] build 1234 ms; load_config 63 ms; pm no-op install 2.7 s; gateway boot 11.8-26 s under load.
- formal: 12 models, 42 invariants, 36 counterexamples reproduced on main. formal/run.sh all as expected (52 s).
- Bugs found in main beyond mined classes: fd leak on store close mid-op (5/30), /reload-mcp parks recovered server up to 1 h,
  image resizer thin image -> 64x65536, 404 video URL retried 3x.
- Open product call parked: computer-use drivers < 0.35 support (keep unless told otherwise).

## Round log (after clean slate)
- desktop-main r1 merged (checks rerun by me: just check clean, 15 prop+integration, 46 e2e). 4.1k lines. Launch to first window
  298 -> 162 ms (bare Electron 137). r2 launched: saved connections/SSH/Cloud, first-run install, other windows, feature channels,
  desktop.* config, Windows updates; must add a capability table to its plan. Relaunch prompt pattern for round N: goal + "read FRESH.md,
  briefs/fresh/<id>.md, plans/<id>.md" + what is missing + cross-lead items.
- Deliberate differences to move into contracts/intended/REASONS.md (desktop): quit prompt wording Cancel/Quit; no SingletonLock file on Linux.
- formal/desktop_lifecycle README asks for a layer-5 note in ARCHITECTURE.md (do at docs pass).
- MERGED: rw/cli (454/456 cli+outputs), rw/core (turns 36/36; one-shot 6.49 s -> 0.30 s, 18 -> 0 probes, 1016 -> 316 modules),
  rw/rpc (49 methods, 19 events, packages/wire, ACP; start->first reply 3569 -> 313 ms). Full judge on main: MATCH 491 of 497.
  Missing 6: db cron/kanban/projects, home/layout (home skeleton: SOUL.md, memories/, sessions/, logs/ not created yet),
  outputs cron-list, pm-help.
- Seams I patched at merge: cli imports of skills/prompt modules made private by core (now import _catalog/_settings/_texts:
  NEEDS public exports from package roots, give to tools lead + cli r2); oneshot NotBuilt; store sessions insert_session.
- Running now: pm, desktop-ui, desktop-main r2, rpc r2, agent, model.
- Queue next: cli r2 (status, doctor, tools list, chat -q, REPL + slash registry, home skeleton, --version 30 ms; kernel: drop
  dataclasses import cost in home/scope/paths/fs ~12 ms; entry.py still has HERMES_ASSERT_NEW), tools (remaining stock handlers:
  web, browser, execute_code, delegate_task, skill_manage, session_search, process, cron, tts, vision; MCP; toolset table; public
  exports for skills), exec (backends + approval), tui, store (remaining stores, migrations from older schema versions),
  gateway, platforms, cron, services, web dashboard, docs/AGENTS/CI.
- ruff on main: 476 findings, 474 in hermes.core (E501 mostly: kernel was written under a 140 line length). Give to a kernel pass.
- Tests on main after pm merge (non-rpc): 3 failed; fixed core_fs test precondition (FF FE 00 00 ambiguity); core_home stateful test passed on rerun (watch for flakiness); e2e oneshot --usage-file exit 2 vs 69 -> cli r2. rpc tests hang until rpc r2 rebinds.
- MERGED rpc r2 (real agent, questions, cross-process lease, attach/ensure contract) and desktop-main r2 (13.7k lines, 131 channels,
  164 e2e). desktop-main still not started: translucency/glass (default on mac/win!), in-app browser, screenshot gesture, plugin files,
  MCP OAuth callback, uninstall, metrics, update hold screen/dialogs, start-at-login, Cloud machine discovery. -> desktop-main r3 later.
- Needs from services lead: `hermes update --check --json`, `hermes update --desktop-handoff --desktop-pid P --relaunch EXE`.
- Needs from rpc: remote backends dialed at <base>/api/ws; media route on server. From agent: steer(text, uid=), compaction keeps
  message_uid + marks summary row (history shows kept tail twice after compaction), Compacting event, lease inside Session.run_turn.
- Desktop deliberate differences to record in REASONS.md at the docs pass: file access limited to granted folders; installer ships
  inside the app; hermes-media:// media types only; per-key preference check; wake indicator on every platform.
- Running: tools, cli r2, agent, model, desktop-ui. Free slot -> tui.
- MERGED rw/model r1: wire snapshot judge 110 of 113 (3 unmatched explained: 2 aux cells recorded pre-adapter in main, 1 plugin hook);
  49 providers + 6 URL hosts in providers.toml; Anthropic, Responses, Bedrock (stdlib signing), Gemini wires; errors.toml ladder;
  models.toml; auth.json store + pool + Codex OAuth refresh. 7.2k lines + 935 TOML. No SDK deps.
  model r2 TODO (queue): 401 refresh + key rotation on 429/402 in the client; OAuth refresh/login for Nous, Anthropic, xAI, Qwen,
  MiniMax, Copilot; `hermes auth` handlers; Gemini Interactions API; live context probe; 1h cache lifecycle; Bedrock retries/guardrails/ARNs;
  split wire/responses.py (964 lines); speed measurements. Agent lead must: pass session_id/system_prefix in ChatRequest, store
  reasoning_details, walk Classified.ladder, use fallback_chain/auxiliary_request/context_window.
- baseline-home/installs gained a second install dir (f283885cf0b4766e) when the model lead ran main's CLI path; main still runs.
- Launched gateway lead (runtime + adapter contract + Telegram + loopback). Running: tui, tools, cli r2, agent, desktop-ui, gateway.
- Queue: model r2, platforms (after gateway contract), cron, services (update incl. bridge from main: updater runs `python -m pm.cli`
  from checkout root; desktop needs `update --check --json` and `--desktop-handoff`), store (migrations from older schema versions,
  remaining stores), web dashboard, desktop-main r3 (translucency etc.), kernel lint pass, docs/AGENTS.md/CI.
- MERGED rw/tui r1: judge contracts/tui (44 golden screens, 18 flows; `bun apps/tui/judge/run.ts check --target new|main`), own
  renderer (no React/Ink), 5.3k lines, bundle 108 KB. Screens matching main: 0/41 exactly, 16 match below session panel. Startup:
  first frame 840 -> 43 ms; ready 5678 -> 225 ms (fresh home), 868 -> 201 ms (warm). tui r2 TODO after rpc r3: skins, pickers,
  session switcher, skills hub, queued strip, !cmd, Esc Esc, undo, $EDITOR, mouse, inline mode, title sequences, input journal.
  cli must add the `hermes --tui` launcher (env list in plans/tui.md).
- Launched rpc r3 (client needs: panel facts, titles, shared slash registry, error wording, tool preview, approvals e2e).
- Running: gateway, tools, cli r2, agent, desktop-ui, rpc r3. Queue: model r2, tui r2, platforms, cron, services, store, web,
  desktop-main r3, kernel lint, docs/AGENTS/CI.
- MERGED rw/gateway r1 (4.5k lines; boot 2719 -> 165 ms warm, 3347 -> 196 fresh). gateway r2 launched: restore main behaviour
  (one gateway serves every profile; interrupt redirect; merged queued messages; Telegram rendering proof; sessions.json), shared
  machinery (media, streaming previews, progress, chat commands via shared registry, notices, remaining API routes, launchd/Windows).
  Then platforms lead once gateway plan says the contract is final.
- FRESH.md now says: user-noticeable difference only for a defect with evidence; else match main and list as a suggestion.
  Review earlier leads' "deliberate differences" against this at their next round (desktop: folder grants, installer inside app,
  wake indicator everywhere, per-key prefs; cli: _config_version not stamped, text fields store what was typed; pm list; core:
  compaction simplifications, flags exit 2).
- Running: rpc r3, tools, cli r2, agent, desktop-ui, gateway r2.
- MERGED rw/agent r1 (6.5k lines): ask channel + events, compaction matches main in 3 cases, delegation ledger (AC14), 9 prompt
  surfaces (8 match via intended copies dropping teams-meeting-pipeline; tool lists 8/9), undo, end, personalities, final answer at cap.
  agent r2 TODO (queue): MemoryProvider seam (needs messages.api_content), filesystem checkpoints + /rollback, session titles (needs
  max_tokens/response_format on ChatRequest: model r2), background review fork, delegation leftovers, compaction leftovers (160K
  sampling, skill markers, images), budget_warning_ratio, Session.redirect for gateway, messaging session-context block,
  chat columns at session creation, steer(text, uid=), lease inside run_turn, compaction keeps message_uid.
- Launched model r2 (recovery ladder in client, all OAuth logins + `hermes auth`, read-only status function, probe, etc).
- Running: model r2, gateway r2, rpc r3, tools, cli r2, desktop-ui.
- MERGED rw/rpc r3 (tui judge 0 -> 8 of 41). Seams fixed on main: gateway's platform hook + rpc's surface_of in _agent.py/_app.py
  (Services.engine is always the agent engine; a stand-in engine only replaces Live's); Route field rename in _compacting.py;
  chat-wire test expects provider's argument text; config-yaml property oracle (section emptied by deletion is not a set).
- Launched tui r2 and model r2. Running: tui r2, model r2, gateway r2, tools, cli r2, desktop-ui.
- cli must move the slash registry below rpc (rpc and gateway may not import hermes.cli). tools must land approval detector
  (in progress), tool preview label, `project` toolset on tui, concurrent-safe bundled skills sync, PLATFORM_TOOLSETS for platforms.
- MERGED cli r2 (19k lines; REPL 16/30 scenarios; one slash registry) and gateway r2 (one gateway for all profiles restored,
  redirect hook, merged queue, sessions.json, media, previews, commands; contract FINAL at 7fb3541acc; runtime 6.3k lines).
- Launched platforms (all adapters but telegram/loopback) and cli r3 (registry below surfaces, ask wiring, --tui launcher,
  NotBuilt commands, REPL scenarios). Running: tui r2, model r2, tools (waiting on detector + MCP helpers), desktop-ui, platforms, cli r3.
- OPEN BUG (agent): AC10 TWICE counterexample (second compaction in one turn drops the request). Agent r2 is next in the queue.
- Known red on main: test_core_oneshot exit 69 vs 2 (cli r3); AC10 TWICE (agent r2); tui test sees title side-call (tui r2).
- Queue after a slot frees: agent r2 (AC10, redirect, session-context block, attachments/images to model, memory provider,
  checkpoints, review fork), cron, services (update/kanban/backup/plugins/dashboard routes), store (migrations), web dashboard,
  desktop-main r3, kernel lint pass, docs/AGENTS/CI, speech (STT/TTS for gateway voice notes: tools).
- MERGED rw/platforms (22 adapters, 18.9k lines, no vendor SDK; extras teams + google-chat). DECIDED: session keys are joined raw
  (byte-identical to main for every id); the gateway's `:`/`%` escaping would have orphaned Matrix, Signal-group, SimpleX-group and
  Teams conversations. GD-03 stays possible in principle as on main. Check `main~` namespace for a profile named `main` (gateway r3).
- Product calls for the operator: Matrix E2EE (python-olm has no 3.14 wheel; encrypted rooms lost) ; Google Chat HTTP push not served.
- Packaging must ship scripts/whatsapp-bridge/ and the Photon sidecar. CLI needs `hermes photon setup`, Google Chat --client-secret.
- gateway r3 TODO: the 15 "needs from gateway" in plans/platforms.md (home_env, _home split at ':', stranger policy per platform,
  ChatType room/webhook, bot lock on identity, shared listener routes, only known ! commands, sink returns at ledger admission,
  reactions, Length.UTF8), failing seed in test_gateway_session.py (65381854570146913467269819662698996158), relay/bots/rooms,
  /api/sessions, per-profile logs.
- Launched agent r2. Running: agent r2, cli r3, tui r2, model r2, tools, desktop-ui.
- main env for checks now uses `uv sync --all-extras` (ty needs jwt/cryptography); mkwt.sh updated.
- New red on main: tests/property/test_core_text.py::test_chunks_rebuild_the_input (look at it).
- CORRECTION to the line above: session keys were NOT changed to raw. The escaped key stays (GD-03 properties from the gateway
  and platform leads depend on it); the release blocker is fixed by gateway r3 adopting main's raw key on first lookup and
  re-keying (written at the end of plans/gateway.md). Until then Matrix/Signal-group/SimpleX-group/Teams upgrades orphan chats.
- Fixed on main: int() on non-ASCII digits (webhook, discord). Pinned red: core_text nested-fence chunk (kernel pass).
- Next free slot: gateway r3. Then: kernel pass (ruff E501 in core, core_text chunker, fs/home leftovers), cron, services, store, web.
- 2026-12-11 02:47 UTC: SECOND HOST RESTART (cause unknown from inside WSL). All leads killed. Repo intact (fsck clean), main clean
  at 31de2e17a7 (+ incident log commit). WIP commits saved on rw/cli (doctor), rw/desktop-ui (6h of uncommitted renderer work),
  rw/tui-views (golden screens possibly cut off). Resume note: notes/briefs/RESTART.md. Relaunched six: agent r2, cli r3, tui r2,
  model r2, tools, desktop-ui. Unmerged on branches at restart: tools 74 commits (nothing of tools round merged yet!), agent 43,
  model 24, tui 20, cli 17, desktop-ui 10.
- Main state at restart: suite red only on AC10 TWICE and core_text nested fence (both pinned); contract 492 of 497.
- Tell operator at the end: two host restarts (first RAM bit flip, second unknown).
- Next free slot: gateway r3 (key adoption FIRST), then kernel pass, cron, services, store, web, desktop-main r3.
- OPERATOR OFFER (2026-12-11): an OpenRouter key for live inference tests, saved by the operator with
  `_refs/save-openrouter-key.sh` to `_refs/secrets/openrouter.env` (600). Rules for leads: read it from that file only,
  never print or log it, never copy it into a test home that is kept, never into the repo or a fixture; live tests are
  opt-in (skipped when the file is absent), small prompts, cheap model. Also offered: a test Nous Portal login once Nous
  sign-in works (model r2) to test portal, connectors and other Nous features: ask the operator then.
- OPERATOR DECISIONS 2026-12-11: (1) plugins: CLEAN BREAK, proper plugin API + SDK, port hermes-tern + 2 official plugins;
  brief ready at notes/briefs/fresh/plugins.md (launch at next free slot, BEFORE gateway r3? no: gateway r3 first is a data-loss fix;
  plugins second). (2) desktop opens any folder (desktop-main r3). (3) Matrix E2EE off "for now". (4) differences from main OK
  when intent kept + no regression + logged; git log for intent. (5) before a wave: restate + read refs (in FRESH.md).
  (6) OpenRouter key saved; Nous Portal test login offered once Nous sign-in works. Restart cause was Windows Update (fixed).
- Refs added: hermes-official-plugins, hermes-tern, home-assistant-core (sparse).
- MERGED tui r2 (judge 72 of 82 by lead; 33 of original 41; remaining 10 owned by tools 3, cli 4, model 2, rpc 1).
  rw/tui-views branch can be deleted. app.ts 1,229 lines (debt). Start-up not re-measured.
- Launched gateway r3 (session identity redesign FIRST; 15 platform needs; failing seed).
- Running: gateway r3, agent r2, cli r3, model r2, tools (waiting on its own run), desktop-ui. NEXT FREE SLOT: plugins
  (brief: notes/briefs/fresh/plugins.md). Then kernel pass, cron, services, store, web, desktop-main r3 (open any folder).
- rpc small fix needed: config.get cannot tell an unset key from its default (tui busy-interrupt screen).
- MERGED desktop-ui r1 (judge 177 captures/38 scenarios of main: 8 match exactly; both shells draw at 2.9% / 6.2% pixel diff;
  no chat opens, composer does not send, no menus/dialogs/settings/onboarding; never run inside Electron; 5.7k lines of 150k).
  desktop-ui r2 NEXT FREE SLOT: wire transcript store to live events + conversation view; send/approval/switch flows; pixel gap;
  settings frame; menus; run inside Electron with desktop-main. THE LONG POLE of the project.
- rpc small fixes owed: last_message not updated on turn.started (_streams.py:142); config.get unset vs default; profile display
  names, history rewrite (rewind/edit), ids on notices missing from wire. agent: store failed_turn row.
- Launched plugins lead. Running: plugins, gateway r3, agent r2, cli r3, model r2, tools.
- MERGED cli r3 (slash registry moved below surfaces in 8720459b2a; doctor, dump, skin, bare profile; `hermes --tui` launcher:
  first frame 87 ms vs 832). NotBuilt top-level commands: 58 left. Bare hermes to first prompt 265 ms: MISSES 250 ms budget
  (hermes.tools root imports hermes.model, +46 ms): tools/model leads to make roots lazy. When rw/model merges: auth/login/logout
  table rows need handler= lines again (b394486e17). rpc: read the launcher's pass-through variables for --tui flags.
- cli lead still finishing its own background work; when its slot frees -> desktop-ui r2.
- MERGED model r2 (112/113; sign-in x7; hermes auth; inventory(); Ctrl+C mid-stream; dropped streams). For agent: title stream
  flag on Bedrock, continue-after-drop, on_delta=None in -z. Not built: auth upgrade, v12 providers entries, macOS Keychain.
- LIVE (OpenRouter, _refs/live.sh): one-shot works (2.2 s), tool calls work (gpt-4o-mini, claude-haiku-4.5), error wording ok.
  FOUND: main tree leaks provider keys into the agent's shell + snapshot file (fixed on rw/tools, unmerged -> merge urgent).
  --usage-file not built. Operator's OpenRouter account: openai/gpt-5-mini answers "user blocked for a previous policy
  violation" (tell operator). google/gemini-2.5-flash is retired on OpenRouter (pick a current reasoning model).
- Main suite red: AC10 (agent r2), core_text (kernel), 3 x test_cli_slash_vs_main (slash-report, slash-usage, slash-rewind: cli).
  TUI judge on main after cli merge: 76 of 82 (3 approval screens wait on tools).
- MERGED rw/tools (41.5k lines + 5.2k JSON). Credential leak into shell CLOSED on main (live-verified). Open in tools: MCP
  reload race (test_tools_mcp_surface_pin ~1 in 4), root import pulls hermes.model (+46 ms on REPL start), screenshots as path
  not image (needs agent+model), modal/daytona/vercel/singularity backends never run. Differences: Krea interrupt stops at once,
  .bundled_manifest.lock, expired Codex token in pool reads as "no login" (unchecked vs main).
- Launched rpc r4 (approvals e2e, client asks, plugin/dashboard wire readiness, live turn).
- Running: rpc r4, desktop-ui r2, plugins, gateway r3, agent r2, (cli r3 finishing). Next: kernel pass, cron, services, store,
  web dashboard, desktop-main r3, tools r2.
- BLOCKER FOUND (gateway r3): rewrite cannot open main's state.db (v35; store accepts 36 only). -> core r2 launched (migrations
  first; cron/kanban/projects stores; core_text fix; ruff debt).
- gateway r3 DONE, merge prepared (trial ab816be7a8), ff when main idle. Regression it found and did NOT fix:
  gateway.profile_routes not read (a chat main routed to another profile lands in default). Not done: /api/sessions (11 routes),
  relay, bots, rooms. -> gateway r4 later.
- Launched cron lead. Running: cron, core r2, rpc r4, desktop-ui r2, plugins, agent r2.
- Queue: services (update/backup/kanban/projects commands), web dashboard, desktop-main r3 (open any folder, translucency,
  browser, updates), gateway r4, tools r2, model r3 (auth upgrade, v12 providers, keychain), packaging/installers, docs/AGENTS/CI.
- MERGED gateway r3. Main after tools+gateway merges: contract 492/497; tui judge 76/82; red: AC10, core_text, 3 cli slash
  differentials (report, usage, rewind), ts02 linear (tools, load-sensitive or real), mcp lifecycle (flaky).
- ASKED OPERATOR: permission to copy ~/.hermes (full, or without .env/auth.json) into _refs as the upgrade acceptance test.
  NOT granted yet: do not read ~/.hermes.
- Operator rule: new storage design + compat shim only on a very strong argument (in plans/core.md).
- MERGED plugins r1 (API 1: plugin.toml + hermes_plugin SDK at sdk/python; 14 contribution kinds; ports: plugins/hermes-tern,
  homeassistant, spotify). Decisions for operator: plugin.toml not yaml; no overriding built-ins; in-process only; plugins never
  write config/.env/auth.json; Python requirements declared but NOT installed; main auto-installs 4 default official plugins
  (google, mobile-connector, qqbot, weixin), rewrite does not; `plugins list` empty on fresh home (main shows 56 built-ins);
  tern frontend (87k TS) not ported; trusted inbound for plugin platforms = security call.
  plugins r2 TODO: install Python deps via pm, remaining bindings (agent hooks, model provider rows, backends, pages),
  send-to-chat-later (5 plugins), transcripts (3), terminal environments (2), provider transport+sign-in (2), cron jobs (2),
  25 more official plugins, per-plugin first-use cost 19 ms (budget 10).
- Launched services lead (map of NotBuilt commands; setup/model; update + bridge from main; backup; kanban/projects/memory/insights).
- Running: services, cron, core r2, rpc r4, desktop-ui r2, agent r2.
- agent r2 DONE on branch (6808b3c5f4; AC10 fixed in c8c1ba8ed4, main loses the request too) but 7 files conflict with main
  -> agent r3 launched: land the branch first (merge point at top of plans/agent.md), then bindings, 2 open regressions
  (one-shot session naming local-<sha256>; compaction estimate 20% low), live runs.
- Running: agent r3, services, cron, core r2, rpc r4, desktop-ui r2. Queue: web dashboard, desktop-main r3, gateway r4,
  tools r2, plugins r2, model r3, packaging/installers, docs/AGENTS/CI.
- 06:50 UTC: account hit its WEEKLY USAGE LIMIT; all six leads + helpers killed. Operator logged into another account, said
  continue. WIP commits saved on core, cron, desktop-ui, desktop-ui-menus, rpc. RESTART.md generalised (usage is finite).
  Relaunched: agent r3 (land rw/agent FIRST), core r2, rpc r4, desktop-ui r2, cron. Services NOT relaunched (1 commit only;
  brief notes/briefs/fresh/services.md) -> next free slot.
- OPERATOR GAVE REAL HOMES: _refs/hermes-homes/{home-a,home-b,home-c} (redacted, read-only; cp -a first; private: nothing into
  the repo). Harness scripts/compat/homes.py. First run on main: PASS 149 of 435. All real state.db are schema 34 (!).
  Read-only commands rewrite auth.json. Launched compat lead (plans/compat.md) in the sixth slot.
- New red on main after plugins merge: test_cli_slash_registry x2 (told agent lead to check its seam, else cli).
- Running: agent r3, core r2, rpc r4, desktop-ui r2, cron, compat. Queue: services, web dashboard, desktop-main r3, gateway r4,
  tools r2, plugins r2, model r3, cli r4, packaging, docs/AGENTS/CI.
- rpc r4 DONE on branch (c2c6c8b14c; tui judge 78/82; approvals e2e; live turn ok). Waits for agent merge point, then needs a
  short resume to merge main + regenerate contract.ts + 3 plugin-call limits. Patches for agent in _refs/tmp/rpc/r4/patches/.
  Bug on main: desktop-main backend.ts expects a token from `gateway ensure` (fix 9308227ea1 on rw/desktop-ui).
- MERGED cron r1 (3.5k lines; contract 493/497; cron list 455.7 -> 62.8 ms). Loses for now: jobs with skills/script/
  context_from/no-agent/monitor run without those parts; inbox/room/bot-chat delivery; incidents/doctor/tick; retry ladder;
  JOBS ONLY RUN WHILE A GATEWAY IS UP (main's CLI/desktop start one on demand: not wired) -> cron r2 + cli/desktop.
  Differences: interval jobs keep a fixed schedule; [SILENT] rule narrowed; job starts at its time not next 60 s tick.
- Running: services, compat, agent r3, core r2, desktop-ui r2. One slot free -> next: desktop-main r3 (open any folder,
  gateway ensure token bug, translucency, browser, updates).
- OPERATOR REQUEST 2026-12-11: one designed format for harness-to-model notifications (replacing [ASYNC DELEGATION BATCH
  COMPLETE] / [IMPORTANT: Background process ...] / [System note: ...] etc). Brief ready: notes/briefs/fresh/notices.md.
  Launch at the NEXT FREE SLOT, after agent r3's merge point is on main (it edits hermes.agent emit sites).
- Launched desktop-main r3. Running: desktop-main r3, services, compat, agent r3, core r2, desktop-ui r2 (six; full).
- MERGED on main at 86b55cd9cd: core r2 (state.db v1..35 opens, backup, way back; cron/kanban/projects stores), agent r3
  merge point d34f18a157, compat r1 (10100d91c3), services r1 (0d6af57164: update + bridge, backup/import, hermes model 36/50,
  kanban list). NEVER REMOVE tree-root hermes_bootstrap.py and hermes_cli/update_completion.py (contracts with main installs).
  Re-run the bridge sandbox test at the merged commit (tests/differential/test_services_update_bridge.py docstring).
- Real homes: 9 of 14 profiles use a model provider from an OLD-CONTRACT PLUGIN -> cannot run a turn (plugins r2).
  Config never migrated on load (10 of 14 at v56; config migrate refuses < v57) -> compat r2 / cli. No Copilot provider;
  expired Nous login shows ready (model r3). kanban list needs todo-promotion write; 49 kanban verbs; setup; insights.
- Launching now: notices, rpc r4 landing, plugins r2. Running: agent r3 (remaining items), desktop-ui r2, desktop-main r3.
- Queue: compat r2 (config migration on load + side-by-side with main), gateway r4, tools r2, model r3, services r2 (setup,
  kanban verbs, project, insights), core r3 (overlay removal, ruff debt), web dashboard, tui r3, cli r4, packaging, docs/AGENTS/CI.
- desktop-ui r2 DONE (ac1ba1e1f7) and desktop-main r3 DONE (63c9dec39d, head a4f2888acb): merged together in scratch tree
  _refs/tmp/trial at 078219bd07 (typecheck/lint/fmt clean; 2 seam fixes). FF main to it when the main-tree run finishes,
  then `just install && just check` + tui judge on main. Operator decisions from desktop-main: SSH host install/update lost,
  in-app browser permissions, SSH media.
- Launched compat r2 (config migration, turns on real homes, gateway on a real home) and model r3 (routes on real homes,
  Copilot, auth.json bytes, sign-in flows as functions, Nous test command for the operator).
- Running (6): agent r3, notices, rpc landing, plugins r2, compat r2, model r3.
- Queue: desktop-ui r3 (HUD, classic pages, composer, reply actions), gateway r4, tools r2, services r2, core r3,
  web dashboard, tui r3, cli r4, packaging, docs/AGENTS/CI.
- OPERATOR 2026-12-11: "so many `_` files... no proper python structure". Measured 386/785 underscore modules, flat dirs.
  Rule added to FRESH.md (no new _name.py; app layout like HA/sentry/posthog; SDK like pydantic). Launched structure lead
  (plans/structure.md): layout rules, idempotent codemod scripts/structure/apply.py, boundary check. Other leads run the
  codemod on their branch, commit, then merge main. Apply on main at a quiet point.
- rpc landing DONE (93603840b7): merged in scratch tree _refs/tmp/trial at 59798bfea8 with desktop-ui + desktop-main.
- Running (6): agent r3, notices, plugins r2, compat r2, model r3, structure.
- OPERATOR 2026-12-11: /principle-type-system-discipline + "typescript best practices should also be followed, from ref
  repos". Measured: TS 332 `as` casts, 46 Record<string, unknown>, 0 exhaustive never, 0 satisfies (strict flags all on,
  1 any). Python 3,021 Any, 2,111 dict[str, Any], 10 NewType. Added "Types" section to FRESH.md. Brief ready:
  notes/briefs/fresh/types-ts.md -> LAUNCH AT NEXT FREE SLOT (needs the trial merge on main first).
  Python side: ratchet script scripts/lint/ (overall lead writes after main is free) + each lead's next round.
- OPERATOR 2026-12-11: "u can have 12 leads now". Launched six more, all based on 59798bfea8 (= main + desktop-ui r2 +
  desktop-main r3 + rpc r4, in scratch tree _refs/tmp/trial; main FFs to it when its test run ends):
  types-ts (wire, ipc, tui, desktop main; NOT apps/desktop/src), desktop-ui r3, gateway r4, tools r2, services r2
  (setup, kanban), core r3 (overlay removal, kernel type vocabulary, scripts/lint/py_types.py ratchet, contract 497/497).
- Running (12): agent r3, notices, plugins r2, compat r2, model r3, structure, types-ts, desktop-ui r3, gateway r4,
  tools r2, services r2, core r3.
- Queue: web dashboard, cli r4 (slash differentials x3, slash registry x2 red, unbuilt commands, profiles.create clone
  layer, config migrate), cron r2 (skills/script/context_from jobs, incidents/doctor/tick, retry ladder), tui r3,
  desktop-main r4 (SSH install decision, browser permissions, screenshot gesture), packaging/installers, docs/AGENTS/CI.
- OPERATOR 2026-12-11: WEB DASHBOARD DROPPED (being deprecated). Removed from the queue; rule in FRESH.md; trial tip now has the decisions commit.
- plugins r2 DONE (9cfc2088a0): all 14 real profiles can run a turn (was 7); ports stand in for old plugins (nothing
  installed, user's folder untouched); API 1.1 provider sign-in; adapter measured: 422 names from 143 modules, all of them
  loads 18 of 34 -> ports not adapter. Merged into scratch tree (bfaa6d754e), no conflicts, types clean.
  Not done: Copilot + Morph ports (code not public), Python requirements via pm, mobile connector/qqbot/weixin,
  plugin MCP servers + skills in tools, hermes model listing plugin providers.
- Running leads (11): agent r3, notices, compat r2, model r3, structure, types-ts, desktop-ui r3, gateway r4, tools r2,
  services r2, core r3. One slot free -> cli r4.
- 09:45 UTC THIRD STOP: 5-hour usage window (12 leads + 11 helpers). Reopened 12:00. WIP saved in 18 worktrees.
  Main now 6b35754420+ = bfaa6d754e (desktop-ui r2, desktop-main r3, rpc r4, plugins r2) + core e5f8e9b899 + types-ts
  257d66e0c2 + services ccb822a29e. scripts/test/shards.py added (full suite in shards).
- RELAUNCHED 12 (max ONE helper each now): agent r3, notices, compat r2, model r3, structure, types-ts, desktop-ui r3,
  gateway r4, tools r2, services r2, core r3, cli r4. Resume prompts name each helper branch + wip commit.
- Structure lead told: discard its stale 845-file wip, publish codemod as its own merge point FIRST, converted tree second.
- Queue: cron r2, tui r3 (after types-ts), desktop-main r4 (SSH install, browser permissions, screenshot gesture),
  packaging/installers, docs/AGENTS/CI. Operator decisions pending: SSH host install/update; in-app browser permissions;
  Copilot/Morph source; helper count (12 leads -> ~23 agents).
- OPERATOR 2026-12-11 on the TUI: "no terminal renderer??? why. do u think u can just make smth from scratch by urself?"
  Facts: new term layer 1,209 lines, checked in ONE emulator (xterm headless); main's Ink fork 32k lines, 190 commits,
  100 fixes for real terminals; pi's "from scratch" tui is 20k. Brief ready: notes/briefs/fresh/tui-renderer.md
  (requirements table from the fork's fixes, multi-emulator judge, bake-off: current / hardened / OpenTUI / pi-tui / Ink).
  LAUNCH AT THE NEXT FREE SLOT (12 running: agent, notices, compat, model, structure, types-ts, desktop-ui, gateway,
  tools, services, cli, cron).
- core r3 DONE (4c0964d23e) merged in scratch tree 0c43acabac (contract 497/497, overlay removed, typed config views);
  FF main to it when the suite (with --main) ends.
- OPERATOR 2026-12-11: TUI is LOW PRIORITY ("kinda dont care about the TUI, save ur tokens; screen differences are
  fixable"). Renderer bake-off SHELVED (brief kept as SHELVED-tui-renderer.md). No tui r3. Record in the final report's
  Not checked: one emulator only; Ink fork's ~100 terminal fixes not turned into tests.
- 14:00 UTC first full run WITH comparisons on main 6b35754420: 3,536 passed / 155 failed / 30 skipped; 133 in cli
  comparisons (~5 causes), routed in plans. Kept as tmp/main-suite-6b35754420.{log,failed}.
- MERGED: core r3 (4c0964d23e; contract 497/497), services r2 b4c010855b + model merge point 393bc50dc5 (main at
  02ae2bd8ae+). Full run with comparisons in progress -> tmp/main-suite.log (then contract + homes harness appended).
- Stopped an orphaned services-kanban helper (its lead had finished).
- Launched services r3 (kanban dispatcher loop + 33 verbs, hermes model remaining providers, update leftovers).
- Running (12): agent, notices, compat (waiting on its run), model, structure, types-ts, desktop-ui, gateway, tools, cli,
  cron, services r3. Queue: desktop-main r4, packaging/installers, docs/AGENTS/CI.
- OPERATOR 2026-12-11 14:40 UTC: CLI prompt + TUI DISSOLVE INTO ONE TERMINAL UI. Bare hermes opens it, no --tui, redesigned
  to look better from intent, deps by evidence (opentui, vercel-labs/tui, pi, opencode, codex, operator's own sid/opentui
  branch cloned at _refs/repos/hermes-opentui), benchmark = real state.dbs. Plain commands unchanged; line fallback stays.
  Launched `terminal` lead (plans/terminal.md): owns apps/tui + cli/repl. cli lead told to stop REPL work (24 repl
  comparisons + 3 slash REPL differentials dropped). Desktop = the only surface that must match main exactly.
- types-ts DONE (484e6e4947: main/preload casts 78 -> 3; tui judge 80/82). model r3 DONE (0b4dbd88c5). Both merged in
  scratch tree _refs/tmp/trial (f14cba3b28): ts typecheck/lint/fmt, ty, ruff F clean; TYPE RATCHET RED (model bare_time
  46>39, optional_bag 10>6, bare_id 18>17; agent bare_time 12>11) -> model r4 launched, item 1 = fix not reset.
  FF main to trial when the running full suite ends.
- OPERATOR NOUS TEST COMMAND (after merge): scripts/model/nous_signin_check.sh (prints a portal address + code; stores
  only in a scratch home under _refs/tmp/model/nous-signin-<time>/).
- Running (12): agent, notices, compat, structure, desktop-ui, gateway, tools, cli, cron, services r3, terminal, model r4.
  Queue: desktop-main r4, plugins r3 (12 routes: Copilot x7, morph x5), packaging/installers, docs/AGENTS/CI.
- OPERATOR 2026-12-11 ~13:50 UTC: LIBRARIES = WHAT MAIN USES ("keep using it unless really dumb reason"; dep count same is
  fine; no insane decisions). FRESH.md item 6 rewritten. `deps` lead launched (plans/deps.md): table first, then swaps
  (truststore, gateway HTTP server, httpx, mcp SDK, platform SDKs). Note appended to 12 plans.
- notices DONE (e415c837f7), structure DONE (tool 76464aca21 / c018c4a1f4). Scratch tree _refs/tmp/trial now =
  main@65359fdc64 + types-ts + model 0b4dbd88c5 + notices + structure c018c4a1f4 + MY conversion run (CONV = the commit
  "structure: the layout codemod's output", 7bf3652983) + 01977ea7a3. 0 underscore modules, future import gone + TID251,
  SDK requires-python 3.14. ty/ruff F/boundaries clean. LAND when main-tree run ends; then full run; then tell leads CONV.
- Nous refresh check runs itself at 14:25 UTC -> _refs/tmp/nous-refresh-result.txt.
- tools lead: merge point 0560aff830 (items 1-2) NOT yet merged; backends not yet a merge point.
- OPERATOR ~14:00 UTC: (1) "keep python 3.13 or 3.14 -- use latest uv, ty" -> stay 3.14; uv 0.13.14, ty 1.4.0, ruff 0.17.7 in
  trial (e1f0c7e1b5). TODO after landing: oxlint 1.97, oxfmt 0.82. (2) wants occasional tqdm-style progress bars
  (overall + per area; say which rows are measured vs lead-reported). (3) "hope ur not writing libs for desktop from
  scratch" -> we were (13 runtime deps vs main 84; main renderer 686k lines/2,867 files vs ours 27k). Launched
  `desktop-libs` scout (plans/desktop-libs.md): table + A/B experiment (main's markup+classes on main's libs vs ours) +
  ordered plan for desktop-ui r4. OPEN QUESTION FOR OPERATOR: may the desktop view layer reuse main's markup/class lists.
  (4) "idc about docs, agents.md -- CI we can think about" -> docs/AGENTS/CI lead REMOVED from queue.
- cli r4 DONE: merge point c40c255e3f (carries gateway bee44d098a; merge with/after rw/gateway). rw/cli-live NOT merged
  (offered to terminal lead). Main-tree run at 02ae2bd8ae: 246 failed/3573 passed/25 skipped; contracts 497/497; homes 405/435.
- Trial full run in progress (task baczg74ty) -> _refs/tmp/trial-suite.{log,failed}. Then LAND trial on main, give leads CONV=7bf3652983.
- Running: agent, compat, desktop-ui, gateway, tools, cron, services, terminal, model r4, deps, desktop-libs (11).
- OPERATOR ~14:10 UTC: "I WANT full feature and structural parity. v1.0. shippable, all features, 1-1." + "handwritten CSS
  is not scalable or maintainable w humans" + "idc about assistant-ui too much" + reference t3code (cloned
  _refs/repos/t3code) for transcript rendering. ACTIONS: STOPPED desktop-ui r3 + settings helper + desktop-libs scout
  (WIP saved). LAUNCHED `desktop` lead (plans/desktop.md): find the seam, bring main's apps/desktop in as the base, boot
  on the new core, main's 2,648 vitest files + 154 playwright specs + judge = contract, then clean under tests.
  LAUNCHED `parity` lead (plans/parity.md): generated ledger of every main feature -> PARITY.md bars + ratchet.
  Measured: main desktop renderer 653,148 non-test lines/2,803 files; electron 103,328; ours 27,391 / 12,833.
- Pending merges after landing: agent aa6029bfa8 (11 conflicts vs notices: agent r4 resolves), cli c40c255e3f (+gateway
  bee44d098a), tools 0560aff830. Launch agent r4 after landing (first task: cross CONV, resolve with notices).
- Running (12): compat, gateway, tools, cron, services, terminal, model r4, deps, desktop, parity (+ agent/cli waiting done).
- CORRECTION 14:20 UTC: old CONV 7bf3652983 had (a) by-hand edits mixed in and (b) removed the future import from 108
  SHIPPED SKILL SCRIPTS + isort touched 58 (skills must stay byte-equal to main). REBUILT in _refs/tmp/trial2:
  P=dd8480d7dc (pre: codemod keeps skills, TID251, SDK 3.14) -> CONV=92503f9f90 (pure codemod output) -> a8aebf48d0 ->
  HEAD 3e13ad1319 (tool bumps, isort, ruff extend-exclude skills). Skills differing from main: 0. Tree == tested trial
  tree outside skills except pyproject. LAND 3e13ad1319 (not e1f0c7e1b5). Leads' procedure: merge CONV^ (=dd8480d7dc),
  run tool, commit, merge -s ours 92503f9f90, merge main, run tool again. After landing rerun skills comparisons.
- compat r2 DONE: merge point 3f5a880b7f (homes 435/435 pass, 329 same as main). One conflict vs notices in
  store/sessions.py (drop SKILL_SCAFFOLDS line, keep notice constants).
- LANDED on main 8cec459d75 (14:35 UTC): types-ts + model r3 + notices + conversion (P=dd8480d7dc CONV=92503f9f90) + tool
  bumps + 2 test fixes. Landing run on near-identical tree: 241 failed / 3624 passed / 33 skipped. Note w/ steps in 14 plans.
- OPERATOR ~14:30: pasted the ORIGINAL PROMPT + their SLOP LIST + proof standards + their audit page (saved:
  notes/operator-slop-list.md, notes/operator-structure-findings.txt). "the idea is to NOT port THOSE over ... ground up
  rewrite from first principles". Desktop: rewrite fresh on main's libs; reuse of clean markup/classes OK; do NOT carry
  coupled systems. Counts "just useful as smell". Called out src/hermes/agent/images.py + notices: meaning recovered
  from strings by regex = brittle; wants proper types injected. => TYPED TRANSCRIPT is the fix (agent r4).
- STOPPED desktop lead #1 (port-wholesale method, overruled). Its seam counts KEPT (plans/desktop.md): main desktop uses
  208 RPC methods + 72 events + 202 REST routes + 307 IPC channels; ours 52/21/139 -> ~430 backend operations absent.
  RELAUNCHED `desktop` (fresh on main's libs, inventory first, foundation, then areas; will propose a split).
  LAUNCHED `audit` (plans/audit.md): rewrite vs slop list, checks with ratchets, removal plan per lead.
- Pending merges (leads must cross conversion first, or I do it): compat 3f5a880b7f (prepared in _refs/tmp/trial3 against old
  head: redo), gateway 7c81afd16e, cli c40c255e3f, tools 0560aff830, agent aa6029bfa8, cron 1512f589d2.
- 17:10 UTC. FIFTH STOP (5-hour limit ~15:10; reset 17:00). WIP saved in 6 worktrees. MAIN = f1f9c6375a (stack landed:
  compat+gateway+cli+parity; run: 61 err/89 failed/4065 passed/38 skipped). PARITY.md on main: 301/4398 proven (6.8%).
  Operator answers (15:00): exactness stays (wiggle on prompts ok); old desktop app need NOT talk to new core; wire is
  ours to design; bots plugin IN; TUI/CI low priority; "shippable = I can start using something or at least reading the
  code", order = whatever is most productive. Downgrade question unanswered -> default: main must still read the home.
- KNOWN RED on main: 64 gateway /api/sessions tests (store/session_rows.py uses removed lineage_root_id -> port to
  hermes.store.lineage: gateway r5 first task); 4 cli session-row comparisons (system_prompt_hash differs: notices section
  changed the prompt; intended -> cli/agent); type ratchet (model r4 fixing); compat_doctor_* 28; setup 15; repl 23 (dropped).
- RELAUNCH PLAN (8 at a time, one helper each): agent r4 (typed transcript; crossing first), audit, deps, desktop,
  tools r3 (crossing first), cron r3 (crossing first), model r4, services r3. NEXT when slots free: gateway r5 (lineage
  port), terminal, cli r5, compat r3, core, plugins r3. cross.sh = _refs/cross.sh (5-step tool).
- 17:30 UTC: OPERATOR: TUI still wanted and must 'mog' the old ones on every view; ONE COHERENT PRODUCT across surfaces (typed entities w/ lifecycles designed once). Launched `product` lead (plans/product.md; briefs/fresh/product.md), resumed `terminal`. RUNNING 10: agent, audit, deps, desktop, tools, cron, model, services, product, terminal. try-hermes.sh at _refs/try-hermes.sh. Waiting: gateway r5 (its 64 red tests now product's first slice), cli r5, compat r3, core, plugins r3.
- 18:10 UTC: merged cron r3 933cba5dce (main e27cfa2830+). cron DONE for now (not relaunched). Slot free -> gateway r5 candidate after product fixes session_rows.
- 18:25 UTC: merged desktop 28964173c6 (main 25fddf7a53+). PARITY: 307/6003 proven (5.1%) incl. desktop 6/1605. Desktop lead relaunched (round 2: foundation rest, judge causes, startup, SPLIT PROPOSAL -> I launch area leads). Running 9: agent, audit, deps, desktop, tools, model, services, product, terminal.
- 18:45 UTC: merged audit 8b17aa22a5 (main 630f69e31d): slop ratchets live. Launched core r4 (config-save data-loss bug, unguarded fixes, Background owner, config views). Running 9: agent, deps, desktop, tools, model, services, product, terminal, core. Audit DONE.
- 19:05 UTC: merged model r4 5e73843aaf. Operator's Nous script now ON MAIN: scripts/model/nous_signin_check.sh. Model lead may still be finishing (free tier partly built). Type ratchet still red: store (+12 ids from /api/sessions), services (insights), core, cron, gateway, rpc.
- 19:25 UTC: merged agent r4 b06d51cf54 (typed user message). Agent lead to relaunch next round: debts, compaction on typed rows (assistant+tool rows typed, with tools lead), memory-provider comparison, r3 leftovers. Tools lead should merge agent's f4403e2fae/b06d51cf54.
- 20:30 UTC: merged product MP2-5 + head 4992fe7857 (main 3cf8272b95). /api/sessions green on main. Launched product r2 (callers onto the query service, rest of catalogue on wire, codec/pydantic decision, cancel race) and gateway r5 (typed payloads, python-telegram-bot, platform capability harness for 175 unproven rows, local-chat delivery lane). Running 8: agent r5, desktop r2, tools r3, services r3, terminal, core r4, product r2, gateway r5. PENDING: deps-all be656ef202 merged in scratch (trial at 8f28bd24f5, full run in progress task bd7x5yarx) -> re-merge onto main (now has agent+product) then land. DONE this window: cron r3, model r4, audit, deps, parity.
- 21:10 UTC: CORRECTION: slop rises were under-recorded (I truncated output). Real: model +21, agent +184 (agent module_string 2->139, module_getattr 0->4, late_import 33->57 = r3 lazy roots), product +2. Use /home/dev/workspaces/_refs/checks.sh TREE for every landing (prints all rises). Agent r5's merge is blocked unless hermes.agent late_import<=33, module_string<=2, module_getattr==0. Stacked in scratch: deps merge f19eccb2cf (trial), core merge on top (trial3 HEAD); landing after reruns.
- 22:15 UTC: stack head d29e819d56 = main 3cf8272b95 + deps-all be656ef202 + core r4 3729cc6d2b + fix (Route.bearer: no empty Bearer header). Full run in progress (task b72gcw8al, log _refs/tmp/stack2-suite.log, shards _refs/tmp/shards-stack2); land with ff-merge if nothing new vs deps-suite.failed, then regenerate PARITY.md from shards-stack2, log deps+core in decisions.tsv. Launched cli r5 (brief briefs/fresh/cli-r5.md) and core r5, both told to merge d29e819d56. Running 9: agent r5, desktop r2, tools r3, services r3, terminal, product r2, gateway r5, cli r5, core r5. Known pre-existing: toolsets algebra counterexample (tools plan), config read writes backups (core r5 item 1), ACP cancel race (product r2).
- 23:00 UTC: operator: ACP not required (frozen, out of count); optional skills not counted per file. Main at 1ce9ca094c (2 parity commits on top of 3cf8272b95): the stack d29e819d56 must now be MERGED (not ff) onto main, or main's 2 commits cherry-picked onto the stack.
- 01:00 UTC (12-12): main at b5f0710711 (stack landed: deps, core r4, terminal r1, product r2 + wire collision fix). Services bc42134f90 merged in scratch as ecf0591ea5 (trial), full run in progress (task b87msv18h, shards _refs/tmp/shards-s3): land by ff if nothing new vs stack2-suite.failed, regenerate PARITY from shards-s3, commit, log. Launched: product r3, terminal r2, imports (hoist codemod lead, plan plans/imports.md). Running 9: agent r5, desktop r2, gateway r5, cli r5, core r5, tools r4, product r3, terminal r2, imports. Waiting for a slot: services r4 (debts; secrets, portal, worktree, kanban specify/decompose), model r5, compat r3, plugins r3, cron r4. checks.sh now runs TS checks too.

## 2026-12-13 (handback from Codex; Claude orchestrates)
- Spec: _refs/notes/SPEC-v1.md (work list W0-W9, operator decisions in section 6). Audit of HEAD 1c755887ac in _refs/tmp/audit-1213/.
- Operator decisions 13-12: SSH host install in scope; telemetry matches main; release pipeline deferred; endpoint-change resume matches main; docker-compose handed off later (spec in SPEC-v1 section 6); Hermes-Setup installer in scope.
- Operator: few agents, no big workflows; usage should last. Run 2 now, at most 4.
- Running: W0 integration (plan plans/integration.md, BRANCHES.md), W4 desktop (worktree wt2/desktop-v1, plan plans/desktop-v1.md).
- Next when W0 has landed the gateway, MCP and core-store branches: W1+W3 (typed slash capabilities, the 94 not-built slash commands, one terminal UI) and W5+W6 (gateway, tools, plugins; NoProvisioner first).
- 06:15 13-12: workflow wcl7cbfg1 (small slices: rw/cli-migrate = hermes migrate + egress; rw/telemetry = telemetry matching main), each build -> independent review -> fix, max 2 agents at once. Merge their merge points when it reports. Concurrency now: W0, W4 + 2 workflow agents = 4 (cap).
- 08:27 13-12: operator asked for more parallelism. Launched W1 slash (plans/slash.md), W3 terminal (plans/terminal-v1.md), W5 gateway (plans/gateway-v1.md), W6 plugins (plans/plugins-v1.md); standing brief briefs/WORKER-v1.md. Running 8: W0, W4, W1, W3, W5, W6 + workflow (migrate/egress, telemetry). Next slot: W8 shipping, W2 CLI help-only leaves, W7 store/users. Watch the 5-hour window: at 12 leads it killed everything ~3h in.
- 09:42 13-12: usage window stopped ALL workers at 09:40 (8 workers + ~5 helpers, ~2.5 h). WIP saved (terminal-v1 bd80f5dfd3, gateway-v1 4ba44e48d7, plugins-v1 1de6dc8957). Relaunched 7 with no helpers: W0 (also lands cli-migrate f512802dcd and every worker's merge points), W4 desktop, W1 slash, W3 terminal, W5 gateway, W6 plugins, telemetry fix (review blocked 881576d75b). Workflow wcl7cbfg1 effectively done (migrate slice complete).
- 10:58 13-12: telemetry finished (merge point 044f33e706, W0 lands). Started W7 users (plans/users.md). Running 8: W0, W4, W1, W3, W5, W6, W7 (+ none). Disk 189 GB free after cleanup.
- 12:59 13-12: state page live on tailnet https://build-host.TAILNET.ts.net:8445/ (tailscale serve on Windows -> python http.server 127.0.0.1:8765 in WSL serving _refs/tmp/state-site; turn off: tailscale.exe serve --https=8445 off). Operator: mobile pairing in v1.0 (plugins + gateway told; SPEC 6.6). TUI designer agent paired with W3 (termctrl, _refs/tmp/terminal-design). W1 relaunched fresh. Running 8: W0, W4, W1, W3, W5, W6, W7, designer.
- 13:12 13-12: operator: LSP out, advanced bots in, 'fan off more'. Launched memory (plans/memory.md), W2 cli-v1 (plans/cli-v1.md), W8 shipping (plans/shipping.md), workflow w1pje5hlb (official plugin ports, 3 at a time + batch reviewer; rows in plans/ports.md). Running: W0, W4, W1, W3+designer, W5, W6, W7, memory, cli-v1, shipping + 3-4 workflow agents = ~14. Watch the usage window.
- 13:18 13-12: operator plugin scope: in = elevenlabs x2, google-meet, camofox, bubblewrap, advanced-delegation, google, mobile connector; out = chat-platform plugins (feishu, qqbot, weixin, xchat, teams-pipeline), mcp-serve, agent-importers, hermes-security, snyk, langfuse, creative tools, desktop add-ons, ALL memory providers. Memory worker stopped. Ports workflow restarted as wp9xpzqos with the 7 in-scope ports.
- 13:45 13-12: operator: Codex app-server runtime out. Standing rule: every out-of-scope item keeps its typed seam and degrades gracefully (plain message, fallback, data untouched, one test each). SPEC 6.11 + WORKER-v1 updated.
- 14:25 UTC 13-12: POWER CUT at 13:52; everything checkpointed (wip(power-checkpoint) commits) and pushed: integration ee6dcbafa3 + 51 branches. Resume plan: notes/RESUME-power-1213.md.
- 17:50 UTC 13-12: power and internet back. Relaunched everything from RESUME-power-1213: W0, W4 desktop, W1 slash, W3 terminal, designer, W5 gateway, W6 plugins, W7 users, W2 cli-v1, W8 shipping (10 agents) + ports workflow wp03wu2dh (resumed run wf_b45ccced-29c). State page server restarted.
- 21:00 13-12: batch 3 landed (fbc89073df). Started _refs/prune-pytest-tmp.sh (background loop: deletes /tmp/pytest-of-dev sessions untouched 6h, every 30 min; stop with pkill -f prune-pytest-tmp.sh).
- 21:56 14-12: operator: scale test (3,000 long chats), clicking around, prefetch only last turns, sidebar must not hammer the DB; usage doesn't matter, spawn more; storage audit; Nix best effort. Launched scale (plans/scale.md), storage audit agent, panels (plans/panels.md); earlier bots (plans/bots.md). Running ~16 agents + harness workflow.
- 22:04 14-12: SECOND POWER CUT announced: all agents stopped, wip committed, integration + 63 branches pushed; resume plan notes/RESUME-power-1214.md
- 22:10 13-12 (back from 2nd cut): relaunched 17 agents (integration, desktop-v1, panels, bots, slash, terminal-v1, gateway-v1, plugins-v1, plugin-api, core-v1, users, cli-v1, shipping, codemode, tokens, scale, storage audit) + harness-audit workflow resumed (wheyqs2ih). Removed stray baseline dyn/ (2 gateway-lock files a test wrote). State page + pytest prune loop restarted.
- 22:49 13-12: storage audit done (71 GB reclaimed; Docker ~177 GB on this disk; VHDX at its 1 TB cap). disk-guard.sh --loop 600 running (floor 150 GB, pytest temp idle 45 min + dead lock pid), replacing prune-pytest-tmp.sh. cli worker told to fix the 4 GB/session fixture in test_cli_version_vs_main.py.
- 2026-12-13T23:03:15Z DISK GUARD: / had 144 GB free (floor 150 GB); deleted 67 old pytest temp / full-suite result folders, now 163 GB free. Look at _refs/tmp, /tmp/pytest-of-dev and docker system df.
- 08:54 14-12: Windows lost power 08:21 UTC (Kernel-Power 41). Checkpointed 7 worktrees, restarted state page, disk guard, sync loop; relaunching all workers.
- 2026-12-14T09:25:34Z DISK GUARD: / had 131 GB free (floor 150 GB); deleted 27 old pytest temp / full-suite result folders, now 128 GB free. Look at _refs/tmp, /tmp/pytest-of-dev and docker system df.
- 2026-12-14T10:31:43Z DISK GUARD: / had 82 GB free (floor 150 GB); deleted 47 old pytest temp / full-suite result folders, now 85 GB free. Look at _refs/tmp, /tmp/pytest-of-dev and docker system df.
- 2026-12-14T11:34:54Z DISK GUARD: / had 133 GB free (floor 150 GB); deleted 59 old pytest temp / full-suite result folders, now 133 GB free. Look at _refs/tmp, /tmp/pytest-of-dev and docker system df.
- 2026-12-14T12:37:13Z DISK GUARD: / had 147 GB free (floor 150 GB); deleted 62 old pytest temp / full-suite result folders, now 147 GB free. Look at _refs/tmp, /tmp/pytest-of-dev and docker system df.
- 2026-12-14T13:39:47Z DISK GUARD: / had 142 GB free (floor 150 GB); deleted 66 old pytest temp / full-suite result folders, now 142 GB free. Look at _refs/tmp, /tmp/pytest-of-dev and docker system df.
- 2026-12-14T14:42:18Z DISK GUARD: / had 140 GB free (floor 150 GB); deleted 68 old pytest temp / full-suite result folders, now 139 GB free. Look at _refs/tmp, /tmp/pytest-of-dev and docker system df.
- 2026-12-14T15:45:18Z DISK GUARD: / had 132 GB free (floor 150 GB); deleted 68 old pytest temp / full-suite result folders, now 132 GB free. Look at _refs/tmp, /tmp/pytest-of-dev and docker system df.
- 16:21 14-12: machine restarted ~15:55; relaunching all workers via workflow resume.
- 18:18 14-12: resumed workflow w04dzo7cy only reran integration (15 workers had cached results), so the machine sat idle. Launched round 2 (wbjmao509): 17 workers incl. NEW harness-tools (split from core), gateway-platforms (split from gateway), proofs (coverage/replays/formal per package), desktop-host (Electron main process). Integration still in w04dzo7cy.
- 2026-12-14T18:24:35Z DISK GUARD: / had 147 GB free (floor 150 GB); deleted 1 old pytest temp / full-suite result folders, now 146 GB free. Look at _refs/tmp, /tmp/pytest-of-dev and docker system df.
- 2026-12-14T19:27:08Z DISK GUARD: / had 79 GB free (floor 150 GB); deleted 5 old pytest temp / full-suite result folders, now 79 GB free. Look at _refs/tmp, /tmp/pytest-of-dev and docker system df.
- 2026-12-14T20:31:07Z DISK GUARD: / had 98 GB free (floor 150 GB); deleted 16 old pytest temp / full-suite result folders, now 105 GB free. Look at _refs/tmp, /tmp/pytest-of-dev and docker system df.
- 2026-12-14T21:33:44Z DISK GUARD: / had 103 GB free (floor 150 GB); deleted 24 old pytest temp / full-suite result folders, now 102 GB free. Look at _refs/tmp, /tmp/pytest-of-dev and docker system df.
- 2026-12-14T22:36:38Z DISK GUARD: / had 109 GB free (floor 150 GB); deleted 31 old pytest temp / full-suite result folders, now 111 GB free. Look at _refs/tmp, /tmp/pytest-of-dev and docker system df.
- 2026-12-14T23:40:13Z DISK GUARD: / had 68 GB free (floor 150 GB); deleted 37 old pytest temp / full-suite result folders, now 68 GB free. Look at _refs/tmp, /tmp/pytest-of-dev and docker system df.
- 2026-12-15T00:11:37Z LEAD: 13 round-2 workers ended 19:19-21:10 (sessions done or 5-hour usage limit at ~21:00, reset 22:30); idle ~3 h. Round 3 launched (wcqtlkhha / wf_e9b63338-c5e) with briefs/LEAD-1215.md. cli-v1 reported one `hermes serve --status` at ~19:00Z that probably read the operator's /home/dev/.hermes/config.yaml (read-only, no write); rule restated in LEAD-1215 #5.
- 2026-12-15T00:45:39Z DISK GUARD: / had 63 GB free (floor 150 GB); deleted 46 old pytest temp / full-suite result folders, now 63 GB free. Look at _refs/tmp, /tmp/pytest-of-dev and docker system df.
- 2026-12-15T01:49:45Z DISK GUARD: / had 52 GB free (floor 150 GB); deleted 54 old pytest temp / full-suite result folders, now 52 GB free. Look at _refs/tmp, /tmp/pytest-of-dev and docker system df.
- 2026-12-15T02:50:27Z DISK GUARD: / had 45 GB free (floor 150 GB); deleted 58 old pytest temp / full-suite result folders, now 46 GB free. Look at _refs/tmp, /tmp/pytest-of-dev and docker system df.
- 2026-12-15T03:57:46Z DISK GUARD: / had 32 GB free (floor 150 GB); deleted 65 old pytest temp / full-suite result folders, now 33 GB free. Look at _refs/tmp, /tmp/pytest-of-dev and docker system df.
- 2026-12-15T05:02:52Z DISK GUARD: / had 39 GB free (floor 150 GB); deleted 82 old pytest temp / full-suite result folders, now 40 GB free. Look at _refs/tmp, /tmp/pytest-of-dev and docker system df.
- 2026-12-15T06:07:19Z DISK GUARD: / had 42 GB free (floor 150 GB); deleted 82 old pytest temp / full-suite result folders, now 42 GB free. Look at _refs/tmp, /tmp/pytest-of-dev and docker system df.
- 2026-12-15T10:56:55Z DISK GUARD: / had 112 GB free (floor 150 GB); deleted 21 old pytest temp / full-suite result folders, now 112 GB free. Look at _refs/tmp, /tmp/pytest-of-dev and docker system df.
- 2026-12-15T12:01:14Z DISK GUARD: / had 112 GB free (floor 150 GB); deleted 24 old pytest temp / full-suite result folders, now 112 GB free. Look at _refs/tmp, /tmp/pytest-of-dev and docker system df.
- 2026-12-15T13:06:09Z DISK GUARD: / had 112 GB free (floor 150 GB); deleted 29 old pytest temp / full-suite result folders, now 112 GB free. Look at _refs/tmp, /tmp/pytest-of-dev and docker system df.
- 2026-12-15T14:10:20Z DISK GUARD: / had 112 GB free (floor 150 GB); deleted 32 old pytest temp / full-suite result folders, now 112 GB free. Look at _refs/tmp, /tmp/pytest-of-dev and docker system df.
- 2026-12-15T15:14:52Z DISK GUARD: / had 112 GB free (floor 150 GB); deleted 32 old pytest temp / full-suite result folders, now 112 GB free. Look at _refs/tmp, /tmp/pytest-of-dev and docker system df.
- 2026-12-15T16:19:18Z DISK GUARD: / had 112 GB free (floor 150 GB); deleted 32 old pytest temp / full-suite result folders, now 112 GB free. Look at _refs/tmp, /tmp/pytest-of-dev and docker system df.
- 2026-12-15T17:24:58Z DISK GUARD: / had 112 GB free (floor 150 GB); deleted 33 old pytest temp / full-suite result folders, now 112 GB free. Look at _refs/tmp, /tmp/pytest-of-dev and docker system df.
- 2026-12-15T18:30:19Z DISK GUARD: / had 112 GB free (floor 150 GB); deleted 33 old pytest temp / full-suite result folders, now 112 GB free. Look at _refs/tmp, /tmp/pytest-of-dev and docker system df.
- 2026-12-15T19:30:28Z DISK GUARD: / had 112 GB free (floor 150 GB); deleted 35 old pytest temp / full-suite result folders, now 112 GB free. Look at _refs/tmp, /tmp/pytest-of-dev and docker system df.
- 2026-12-15T20:30:32Z DISK GUARD: / had 112 GB free (floor 150 GB); deleted 38 old pytest temp / full-suite result folders, now 112 GB free. Look at _refs/tmp, /tmp/pytest-of-dev and docker system df.
- 2026-12-15T21:30:37Z DISK GUARD: / had 112 GB free (floor 150 GB); deleted 42 old pytest temp / full-suite result folders, now 112 GB free. Look at _refs/tmp, /tmp/pytest-of-dev and docker system df.
- 2026-12-15T22:30:41Z DISK GUARD: / had 112 GB free (floor 150 GB); deleted 42 old pytest temp / full-suite result folders, now 112 GB free. Look at _refs/tmp, /tmp/pytest-of-dev and docker system df.
- 2026-12-15T23:30:46Z DISK GUARD: / had 112 GB free (floor 150 GB); deleted 43 old pytest temp / full-suite result folders, now 112 GB free. Look at _refs/tmp, /tmp/pytest-of-dev and docker system df.
- 2026-12-16T00:31:08Z DISK GUARD: / had 112 GB free (floor 150 GB); deleted 43 old pytest temp / full-suite result folders, now 112 GB free. Look at _refs/tmp, /tmp/pytest-of-dev and docker system df.
- 2026-12-16T01:32:21Z DISK GUARD: / had 112 GB free (floor 150 GB); deleted 45 old pytest temp / full-suite result folders, now 112 GB free. Look at _refs/tmp, /tmp/pytest-of-dev and docker system df.
- 2026-12-16T02:33:46Z DISK GUARD: / had 112 GB free (floor 150 GB); deleted 47 old pytest temp / full-suite result folders, now 112 GB free. Look at _refs/tmp, /tmp/pytest-of-dev and docker system df.
- 2026-12-16T03:35:13Z DISK GUARD: / had 112 GB free (floor 150 GB); deleted 54 old pytest temp / full-suite result folders, now 112 GB free. Look at _refs/tmp, /tmp/pytest-of-dev and docker system df.
- 2026-12-16T04:36:51Z DISK GUARD: / had 112 GB free (floor 150 GB); deleted 60 old pytest temp / full-suite result folders, now 112 GB free. Look at _refs/tmp, /tmp/pytest-of-dev and docker system df.
- 2026-12-16T05:38:50Z DISK GUARD: / had 112 GB free (floor 150 GB); deleted 60 old pytest temp / full-suite result folders, now 112 GB free. Look at _refs/tmp, /tmp/pytest-of-dev and docker system df.
- 2026-12-16T06:40:58Z DISK GUARD: / had 112 GB free (floor 150 GB); deleted 61 old pytest temp / full-suite result folders, now 112 GB free. Look at _refs/tmp, /tmp/pytest-of-dev and docker system df.
- 2026-12-19T11:28:15Z DISK GUARD: / had 137 GB free (floor 150 GB); deleted 18 old pytest temp / full-suite result folders, now 157 GB free. Look at _refs/tmp, /tmp/pytest-of-dev and docker system df.
- 2026-12-19T12:30:04Z DISK GUARD: / had 117 GB free (floor 150 GB); deleted 30 old pytest temp / full-suite result folders, now 130 GB free. Look at _refs/tmp, /tmp/pytest-of-dev and docker system df.
- 2026-12-19T13:40:23Z DISK GUARD: / had 148 GB free (floor 150 GB); deleted 34 old pytest temp / full-suite result folders, now 148 GB free. Look at _refs/tmp, /tmp/pytest-of-dev and docker system df.
- 2026-12-19T14:32:21Z LEAD: full suites integration-only (LEAD-1219 #11); corrupt pack repaired (#8); batches 20-21 landed locally, push blocked by GitHub push protection on 2 fake keys (operator to unblock); self-relaunching worker workflow at _refs/workflows/loop.js (w0ch4e2j4: integration, desktop, bots, terminal, gateway).
- 2026-12-19T14:43:45Z DISK GUARD: / had 115 GB free (floor 150 GB); deleted 42 old pytest temp / full-suite result folders, now 115 GB free. Look at _refs/tmp, /tmp/pytest-of-dev and docker system df.
- 2026-12-19T15:45:44Z DISK GUARD: / had 110 GB free (floor 150 GB); deleted 53 old pytest temp / full-suite result folders, now 111 GB free. Look at _refs/tmp, /tmp/pytest-of-dev and docker system df.
- 2026-12-19T16:46:41Z DISK GUARD: / had 82 GB free (floor 150 GB); deleted 54 old pytest temp / full-suite result folders, now 82 GB free. Look at _refs/tmp, /tmp/pytest-of-dev and docker system df.
