# Audit: tools, backends, MCP, media, skills, memory providers, plugins and SDK (key `tools_plugins`)

Rewrite: `/home/dev/workspaces/hermes-agent`, branch `rewrite/first-principles`, HEAD `1c755887ac` (2026-12-12 16:10 UTC). The 26 uncommitted files were left untouched. Reference: `main` at `/home/dev/workspaces/_refs/hermes-baseline` (`770108ef16`). Nothing in this area depends on a newer `main` checkout. The Portal question only affects desktop. Scratch: `/home/dev/workspaces/_refs/tmp/audit-1213/tools_plugins/` (runner scripts `rundiff.sh`, `runint.sh`, `runbase.sh`, `runc.sh`; logs in `runs/`).

Labels: **V** = verified (I ran it or read the code just now), **R** = reported (path given), **I** = inferred.

## Verdict

The tool surface is the strongest part of this area. All 68 of main's registered tool names and all 49 toolsets exist, and every handler imports. 24 tool families have differential tests against main, and the ones I ran pass. The weak parts:

- Any optional dependency used inside an agent session. No client passes a package provisioner, so the Modal, Daytona and Vercel terminal backends, local and Edge TTS, local whisper and skill dependencies all fail or report "not installed" even when the package is installed.
- The LSP diagnostics tier is missing. Main turns it on by default.
- Bot Mode's `message_agent` tool, user-device execution and real-profile browsing are missing or stubbed.
- Plugins: there are 4 ports out of main's ecosystem. That ecosystem is 28 official plugins, 8 memory providers that left core, and 2,972 catalog entries, every one written for the old API and refused. API 1 offers 13 hook events where main had 51 hooks, and about 11 of main's 36 registration kinds.

## Numbers

| Metric | Value | Source |
|---|---|---|
| main registered tool names | 68 | V: `b.sh python -c "...discover_plugins(); import model_tools; registry.get_all_tool_names()"` in scratch home → 68 |
| rewrite tool specs | 68, same names, 0 handlers fail to import | V: `.venv/bin/python -c "from hermes.tools.registry import load; ... resolve_ref(s.handler)"` → 68, unresolved 0 |
| Toolsets | 49 vs 49, identical names | V: main `toolsets.TOOLSETS` vs rewrite `src/hermes/tools/toolsets/table.json` |
| Tool differential test files (`tests/differential/test_tools_*_vs_main.py`) | 24 | V: `ls` |
| Bundled skills | 308 files in main. Only `skills/AGENTS.md` is absent, and 2 files differ on purpose (desktop plugin template and reference rewritten for the new desktop SDK, commit `2d9a386e45`) | V: `diff -rq baseline/skills skills` |
| Optional skills | 820 files, byte-identical | V: `diff -rq baseline/optional-skills optional-skills` → 0 lines |
| main plugin hooks (`VALID_HOOKS`) | 51 | V: `b.sh python -c "from hermes_cli.plugins import VALID_HOOKS"` |
| main `ctx.register_*` kinds | 36 (51+36 = 87, the "about 86" in the brief) | V: grep `def register_` in `hermes_cli/plugins*.py` |
| API 1 hook events | 13 (`session.start/end`, `turn.start/end`, `model.request/response`, `tool.before/after`, `subagent.start/end`, `approval.request/response`, `curator.end`), covering about 21 of the 51 old hooks | V: `sdk/python/src/hermes_plugin/_internal/hooks.py`; R: `sdk/python/PORTING.md` ("the other 30 ... not in API 1") |
| API 1 registration kinds | tool, hook, command, cli, prompt, platform, provider, rpc, env, task, skills, page, mcp, backend. Of the 4 backend families, only `memory` is bound | V: `PORTING.md`, `_internal/backends.py`, grep of host consumers |
| main bundled plugin manifests | 95 (21 platforms, 37 model providers, 8 image, 4 video, 11 web, 3 browser, plus others) | V: `find plugins -name plugin.yaml` |
| Official plugins (`_refs/repos/hermes-official-plugins`) | 28. Ported: homeassistant, spotify, claude-subscription-directsdk. Tern (separate repo) also ported | V |
| Plugin catalog | 2,974 entries, all pinning old-API repos. Installing one is refused | V: `ls plugin-catalog`; refusal exercised below |
| Source lines | rewrite `src/hermes/tools` 57,539 in 324 files; `src/hermes/plugins` 4,454; SDK 2,461. main `tools/` 86,706, `terminal_backends/` 18,683, `browser/` 5,766, `speech/` 10,071, `bots/` 5,516, `agent/lsp/` 4,466, `hermes_cli/plugin*` 40,986 | V: `wc -l`. The scopes differ, so this is not a like-for-like ratio |
| Terminal backend code | rewrite 1,003 lines (8 files) vs main 5,161 in the 8 backend files | V: `wc -l` |
| Bot Mode | rewrite `gateway/bots` 591 lines vs main `bots/` + `message_agent_tool` + `tools/bot_*` 3,822. main had 207 commits there in the 90 days before freeze | V: `wc -l`, `git log --since=2026-09-01` |
| CLI leaves with no handler in this area | moa 3/3, browser 2/2, secrets 13/13, lsp 6/6, skills 1/24 (`publish`), computer-use 4/9 (`screen *`). plugins 21/21, mcp 10/10, tools 4/4, memory 4/4, curator 19/19, hooks 4/4 all have handlers | V: walked `hermes.cli.table` `CommandSpec.handler is None` |

## Test runs (all at HEAD, against main, on this host)

Commands: `HERMES_MAIN=/home/dev/workspaces/_refs/hermes-baseline [HERMES_BASELINE="/home/dev/workspaces/_refs/b.sh python"] TMPDIR=<scratch> .venv/bin/python -m pytest -q -p no:cacheprovider --import-mode=importlib <file>`, one file at a time. See the runner scripts in scratch. Counts are passed/failed/skipped.

Differential against main:
- tools_toolsets 7/0/0, tools_image 62/0/0, image_api 1/0/0, video_gen 33/0/0, video_models 1/0/0, video 19/0/0, discord 54/0/0, mcp 20/0/0, browser 9/0/0, code 1/0/0, exec 1/0/0, computer_use 1/0/0, approval 3/0/0, skill_manage 9/0/0, session_search 1/0/0, untrusted 2/0/0, preview 1/0/0, patch_batch 1/0/0, a2a 1/0/0. Two of these needed `HERMES_BASELINE`.
- cli_tools 4/0/0, cli_skills 84/0/0, cli_mcp 3/0/0, cli_hooks 2/0/0.
- core_tools_memory 1/0/0, core_tools_todo 1/0/0, core_skills_sync 1/0/0, gateway_bots 2/0/0.
- **agent_memory_provider_vs_main 4 passed, 8 failed** under my shell's PATH. Each failure is `tools[]` differing at line 304, starting at `browser_exec` on the rewrite side. This is probably host-dependent: browser tool availability differs between my PATH and main's `b.sh` environment. A rerun under the rewrite wrapper's PATH is recorded in "Late results" below. `failures.tsv` also records a compaction case of this file failing on both the d29e819d56 and ecf0591ea5 runs (R: `.hermes/rewrite-audit/failures.tsv`).
- tools_stt 1/0/0 and tools_tts 2/0/0 with the runtime's ffmpeg on PATH (both skipped without it).
- tools_vision 16/0/0, tools_web 33/0/0, tools_x_search 19/0/0.

Integration (no main):
- tools_exec_backends 18/0/0 (stand-ins for managed Modal and apptainer)
- tools_exec_docker 6/0/0 (real docker daemon, 141 s)
- tools_exec_ssh 5/0/0 (real loopback sshd)
- plugins_tern 8/0/0, plugins_homeassistant 7/0/0, plugins_spotify 12/0/0, plugins_lifecycle 7/0/0, plugins_upgrade 2/0/0, plugin_memory 24/0/0, agent_plugin_hooks 2/0/0
- skill_hub 14/0/0, skills_bundled 3/0/0
- tools_mcp_session_e2e 6/0/0, cli_mcp_oauth 2/0/0
- tools_browser_exec 19/0/0, tools_computer_use 4/0/0

Exercised by hand (V):
- `hermes plugins install <old plugin.yaml dir> --yes` in a scratch home prints "Error: this plugin is written for the previous plugin API (plugin.yaml) and does not load in this Hermes; it needs porting to plugin.toml". With the folder copied into `<home>/plugins/`, `hermes plugins list` shows it as `previous API` with the same reason.
- `PYTHONPATH=<scratch>/fake .venv/bin/python -c "...sdk(NoProvisioner(),'modal','modal')"` with an importable `modal` module on the path raises `BackendMissing: modal is not installed and could not be installed: cannot install modal: package provisioning is not in this build yet`.

## Differential coverage by tool (which tools are compared against main)

- **Compared against main by running main**: terminal and process_manage (local backend only), execute_code (local), image_generate (8 providers), video_generate, xai_video_edit, xai_video_extend, video_analyze, vision_analyze, web_search, web_extract (by vendor), x_search, discord, discord_admin, browser_vault (vault file both ways), browser_exec, browser_cdp (partial: what runs headless), computer_use (blocks, approval summary, verdicts; no display), skill_manage, session_search, memory, todo_list, a2a_* (fixture messages, no peer), toolset resolution and `hermes tools`, the approval detector, MCP tool names, schemas and results (real stdio servers), untrusted-output wrapping, tool previews. text_to_speech and STT: see "Late results".
- **Compared against recorded main output, not a live run**: the 15 desktop tools (`tests/integration/test_tools_desktop.py`: schema byte-equal to main's snapshot, handler against an in-process desktop stand-in), and contract turns `contracts/turns/{files,terminal,skills,parallel,bad-calls,text}` for read_file, write_file, patch, search_files, skills_list and skill_view in a scripted turn.
- **No differential found**: kanban_* (15 tools; integration only, `test_kanban_workers.py`), clarify (agent-level tests), delegate_task (agent delegation differentials are another area), cronjob_manage (`test_cron_tool_vs_main.py`, cron area), manage_connections, manage_catalog, browser_dialog.
- **Backends**: only local has a differential. docker and ssh have real-daemon integration tests. singularity and managed Modal run against stand-ins. Direct Modal, Daytona and Vercel have stand-in or settings tests only, and the real path is broken in sessions (gap 1).

## Capability table (built from main)

| # | Capability (from main) | Rewrite state | Evidence |
|---|---|---|---|
| 1 | Tool registry: 68 names, schemas, availability gating, legacy aliases, argument coercion, result spillover, tool_search deferred catalog | **verified** | V: names and handlers above; tools_toolsets and cli_tools differentials pass; `registry/{arguments,spillover,tool_search}.py` |
| 2 | Toolsets (49), platform toolsets, enable/disable, `hermes tools` | **verified** | V: tools_toolsets 7/0, cli_tools 4/0 |
| 3 | File tools (read/write/patch/search, document extraction, write guards) | **verified** (contract turns, patch_batch) | V/R: `contracts/turns/files`; patch_batch 1/0 |
| 4 | Post-write LSP diagnostics tier (`agent/lsp`, 4,466 lines; `lsp.enabled: True` by default in main `hermes_cli/config_defaults.py:2329`) and `hermes lsp` (6 commands) | **missing** | V: no LSP client in `src/hermes`. `tools/files/lint.py` only points at "the LSP tier". The 6 `lsp` leaves have no handler |
| 5 | terminal + process_manage, local backend (background processes, notify, watch patterns, sudo) | **verified** (local) | V: tools_exec 1/0 (scripted conversation through both sides) |
| 6 | docker backend | **verified** (integration, real daemon) | V: test_tools_exec_docker 6/0. No differential |
| 7 | ssh backend | **verified** (integration, real sshd) | V: test_tools_exec_ssh 5/0 |
| 8 | singularity/apptainer | **built-unverified** (stand-in apptainer only) | V: `backends/singularity.py` (66 lines); test_tools_exec_backends |
| 9 | Modal (direct SDK), Daytona, Vercel sandbox | **partial, broken in real sessions**: SDK import goes through `ctx.packages`, which is always `NoProvisioner` | V: `exec/backends/contract.py:160-175`; `agent/session.py:230,286` default `NoProvisioner()`; no caller passes `packages=` (`rpc/live/engine.py:412`, `cli/repl/conversation.py:108,118`, `cron/run.py:85`, `services/kanban/worker.py:189`). Reproduced above |
| 10 | Managed Modal (Nous tool gateway) | **built-unverified** (HTTP stand-in) | V: test_tools_exec_backends |
| 11 | `device` backend: execution on the user's own computer from a remote desktop (`tools/user_device`, main d34562b0aa "on by default") | **missing** | V: no `user_device`, `DeviceRoute` or `device="user"` in `src` or `apps/desktop/src` |
| 12 | execute_code (local, remote RPC) | **verified** (local) | V: tools_code 1/0 |
| 13 | Browser: local Chromium, Lightpanda, Browserbase, Firecrawl, Browser Use (direct and Nous), CDP override, supervisor dialogs | **verified** for what runs headless; cloud vendors built-unverified | V: tools_browser 9/0, test_tools_browser_exec 19/0; `browser/cloud.py` |
| 14 | Real-profile browsing with the user's logins (`browser/session_real_profile.py`, `real_profile_logins.py`) | **stubbed**: "Real-profile browsing is not available in this build. Using a fresh browser..." | V: `src/hermes/tools/browser/handlers/exec.py:120-122` |
| 15 | `hermes browser close-profile` / `export-signins` | **missing** (no handler) | V: CLI table walk |
| 16 | browser_vault: local vault | **verified** (file read both ways) | V: tools_browser |
| 17 | browser_vault 1Password and Bitwarden backends; `hermes secrets bitwarden/onepassword` (13 commands) | **missing** | V: `browser/handlers/vault.py:4` ("not in this build"); 13 secrets leaves have no handler |
| 18 | computer_use (cua-driver) | **verified** headless parts | V: tools_computer_use_vs_main 1/0, test_tools_computer_use 4/0 |
| 19 | Bot Desktop (per-profile Xfce/RFB screen) and `hermes computer-use screen *` | **partial**: `tools/desktop/screen` exists (private Linux screen and lease), but the 4 `computer-use screen` CLI leaves have no handler | V: CLI walk; `src/hermes/tools/desktop/screen/__init__.py` |
| 20 | MCP client: stdio/HTTP/SSE, tool discovery, schema sanitizing, result images, elicitation, sampling, `manage_connections` | **verified** for tools over real stdio servers; sampling and elicitation built | V: tools_mcp_vs_main 20/0, mcp_session_e2e 6/0; `mcp/hub.py:201` sampling, `client/elicitation.py` |
| 21 | MCP OAuth (`hermes mcp login`) | **verified** (integration) | V: test_cli_mcp_oauth 2/0. Hand-written OAuth client (quality issue 3) |
| 22 | `hermes mcp` CLI (10 commands) | **verified** | V: cli_mcp 3/0, all 10 leaves have handlers |
| 23 | Vision: image and video analyze | **verified** | V: tools_video 19/0; vision: see "Late results" |
| 24 | Image generation: 8 providers (openai, openai-codex, openrouter, fal, krea, xai, deepinfra, meta-ai) | **verified** | V: tools_image 62/0, image_api 1/0; `media/image/*.py` |
| 25 | Video generation (fal 21 families, xai, openrouter, deepinfra) and xAI edit/extend | **verified** | V: video_gen 33/0, video_models 1/0 |
| 26 | TTS cloud vendors (openai, elevenlabs, xai, minimax, mistral, gemini, deepinfra, command providers) | **verified** with a request-level differential, see "Late results" | V: `tts/vendors.py:437`; tools_tts |
| 27 | TTS local and free (Edge default, NeuTTS, KittenTTS, Piper) inside agent turns | **partial, broken**: `ctx.packages.available()` is always False in sessions, so the tool says "No TTS provider available" even with edge-tts installed | V: `media/tts/handler.py:325-344` plus row 9's wiring |
| 28 | STT cloud (openai, groq, mistral, xai, elevenlabs, deepinfra, nous, command) | **verified** if the late run passes | V: `media/stt/*.py`; tools_stt |
| 29 | STT local: faster-whisper, and main's managed whisper.cpp with model download (`speech/transcription/whisper_cpp.py`) | **partial**: whisper.cpp missing; faster-whisper gated on `packages.available("stt-whisper")`, so always unavailable in agent sessions | V: grep finds no whisper_cpp; `media/stt/settings.py:139` |
| 30 | Streaming TTS provider half (sentence-by-sentence PCM, `speech/synthesis/streaming.py`) | **partial / not located** in the tools layer (voice mode belongs to another audit) | I: only the `optimize_streaming_latency` field found in `tts/vendors.py` |
| 31 | Web search and extract: 11 vendors | **verified** for 10. `openai-native` (server-side Responses tool) is only a refusal message in the client path | V: `web/vendors.py:35,416`; tools_web (late). I: whether the model layer declares the server-side tool was not traced |
| 32 | x_search | **verified** (see late) | V: tools_x_search |
| 33 | Discord tools | **verified** | V: 54/0 |
| 34 | Kanban tools (15) | **built-unverified** against main (integration only) | V: `test_kanban_workers.py` mentions them; no differential |
| 35 | Desktop UI tools (15) | **verified** against recorded main schema plus an in-process stand-in | R/V: `tests/integration/test_tools_desktop.py` docstring (not run by me) |
| 36 | Memory (built-in MEMORY.md/USER.md tool) | **verified** | V: core_tools_memory 1/0 |
| 37 | todo_list, session_search, clarify | **verified** (todo, session_search); clarify built-unverified here | V: core_tools_todo 1/0, tools_session_search 1/0 |
| 38 | External memory provider host contract (prefetch, prompt block, tool, hooks, compaction, unavailable notice) | **verified** | V: 12/12 passed under the rewrite wrapper's PATH (4 passed, 8 failed under my shell PATH, which is host-dependent); plugin_memory 24/0 |
| 39 | External memory providers users actually run: honcho, hindsight, mem0, supermemory, openviking, retaindb, byterover, holographic (catalog plugins main auto-installs: `hermes_cli/memory_provider_migration.py`) | **missing**: no ports. Installing from the catalog is refused (old API). A home with `memory.provider: honcho` falls back to built-in memory with a notice | V: no ports in `plugins/`; refusal path exercised; R: `contracts/intended/REASONS.md:82,111` |
| 40 | Bundled skills byte-equal | **verified** (2 intentional edits) | V: diff above |
| 41 | Optional skill installation (official, GitHub, skills.sh, URL), guard scan, update/audit/uninstall | **verified** | V: test_skill_hub 14/0, cli_skills 84/0 |
| 42 | Skills hub sources ClawHub, LobeHub and others listed in `--source` choices | **partial**: the fetcher only knows official, github and skills-sh (`hub_sources.py:186-206,264` raises "Unsupported skill source"). ClawHub appears only in help and check text | V: grep; main `tools/skills_hub_clawhub.py` 587 lines |
| 43 | `hermes skills publish` | **missing** (no handler) | V |
| 44 | Skill dependencies auto-install on `skill_view` | **broken** in sessions (NoProvisioner) | V: `knowledge/skills/tools.py:111` → `view.ensure_deps(..., ctx.packages)` |
| 45 | Curator (skills) | **built** (19/19 handlers) | V: CLI walk; not otherwise exercised |
| 46 | Plugin lifecycle: install (dir, git, catalog), enable/disable, list, show, doctor, validate, update, remove | **verified** for API 1 plugins | V: plugins_lifecycle 7/0, plugins_upgrade 2/0; 21/21 leaves |
| 47 | Plugin Python dependency install | **stubbed**: "Installing plugin packages is not in this build yet; --no-deps installs it disabled." | V: `src/hermes/plugins/installation/commands.py:73-76` |
| 48 | Plugin hooks (51 in main) | **partial / intentionally different**: 13 events cover about 21 hooks. Not in API 1: stream deltas, gateway dispatch and admission, transform_llm_output, transform_terminal_output, kanban (8), human input, room activity, rate limit, pre_command, pre_transcription and others (30) | V: SDK hooks; R: PORTING.md; GOAL.md allows "the plugin SDK can make a clean break" |
| 49 | Plugin registration kinds (36 in main) | **partial**: about 11 bound. Missing: image/video/web/tts/STT/browser/terminal-env/secret-source/delegation/login/dashboard-auth providers, context engine, middleware, approval transport, idle task, locales, redaction patterns, telegram/slack handlers | V: PORTING.md table; `_internal/backends.py` |
| 50 | `[[backend]]` web_search, image, speech families | **stubbed**: the manifest accepts them, no host code binds them, and the documented refusal (`_internal/backends.py:4`) is not implemented | V: only `plugins/bindings/memory.py:42` reads `manifest.backends` |
| 51 | Existing third-party (old API) plugins | **intentionally different**: never imported; diagnosed in `plugins list`, status, tools list, config check, routes; catalog install refused; a shipped port stands in for the same id | V: exercised above; R: `contracts/intended/REASONS.md:73,104,107` |
| 52 | main's default plugins (google, hermes-mobile-app-connector, qqbot, weixin), installed unattended | **intentionally different, lost until ported** | R: `contracts/intended/REASONS.md:75` |
| 53 | Ports: Tern, homeassistant, spotify, claude-subscription-directsdk | **verified** (Tern, HA, Spotify integration; claude-subscription not run by me) | V: 8/0, 7/0, 12/0 |
| 54 | Other 25 official plugins (accent-picker, advanced-delegation, agent-importers, bubblewrap, camofox, elevenlabs-music, elevenlabs-sound-effects, feishu, google, google-meet, mobile connector, hermes-security, langfuse, mcp-serve, memory-wiki, qqbot, singularity [now built in], teams-pipeline, weixin, xchat, ...) | **missing** (1 covered by the built-in singularity backend) | V: dir listing |
| 55 | Bundled non-platform plugins: disk-cleanup (hooks), security-guidance (25 write-time warnings), cron_providers/chronos, config_backends/remote, delegation/default backend | **missing**. Chronos and remote exist only as config views | V: grep finds 0 hits for disk_cleanup, security_guidance, config_backends; `tools/specs/agent.py:120` "not in this build" for delegation backends |
| 56 | Bundled plugins tied to the dashboard (dashboard_auth ×5, hermes-achievements dashboard, kanban dashboard) | **out of scope** (web dashboard retired) | R: operator note, rule "Non-goals" |
| 57 | Bot Mode ("bots plugin", required by the operator): `message_agent` tool (fan-out, wait-reply, chain gate, outcomes), roster prompt section, live delivery receipts, relay mailbox, failure reasons | **partial**: Bot Chat find/create/admit, cron delivery into Bot Chat, Inbox and group-chat posts, relay links and rooms exist; the agent-to-agent `message_agent` tool is absent | V: `src/hermes/gateway/bots/__init__.py` docstring; grep finds `message_agent` only in comments and a name list; gateway_bots differential 2/0 covers cron delivery. Desktop bot UI belongs to the desktop audit |
| 58 | `hermes moa` (Mixture of Agents slots) | **missing** (3/3 no handler; may belong to the model audit) | V |
| 59 | Shell hooks (`hooks:` in config) and consent | **verified** | V: cli_hooks 2/0 |

Totals across 59 capability rows: verified 31, built-unverified 4, partial 10, stubbed 3, missing 9, out of scope 1, intentionally different 1 (row 51; rows 48 and 52 are counted under partial and missing). Some rows are borderline, for example rows 35 and 38, so read the table rather than the totals.

## Gaps by user impact

1. **Optional packages never reach agent sessions** (S to M). Every `Session.open`/`resume` gets `NoProvisioner` (`agent/session.py:230,286`). Effects: direct Modal, Daytona and Vercel terminals fail even when the SDK is installed; local and Edge TTS report no provider; local faster-whisper is unavailable to tools; skill `deps` cannot install; `silk` audio cannot decode. `pm.Extras` exists (`src/pm/api.py:64`) and is already used by the voice RPC and the gateway. The fix is to pass it from the five session openers. There is no test for this because the tests inject fakes.
2. **External memory providers lost** (L). Users on honcho, mem0, hindsight, supermemory and the others drop to built-in memory after upgrade. REASONS.md notes that 9 of 14 real profiles depend on an old provider plugin. That case is covered by the claude-subscription port; memory providers are not.
3. **LSP diagnostics after writes** (L). On by default in main; nothing in the rewrite. The model loses type and diagnostic feedback on every edit.
4. **Bot Mode `message_agent`** (M to L). The operator required the bots plugin. Agents cannot message teammates, fan out or wait for replies.
5. **Plugin ecosystem** (XL overall). 25 of 28 official plugins are unported, the 4 default plugins are gone, all 2,972 catalog entries are uninstallable, and plugins cannot declare Python dependencies (row 47). API 1 cannot express providers for image, video, web, TTS, STT, browser or terminal, nor stream hooks or gateway hooks. Several official plugins need those (`PORTING.md` "What does not port yet").
6. **User-device execution** (M). The desktop connected to a remote backend cannot run commands on the user's machine.
7. **Real-profile browsing and password managers** (M). The browser cannot use the user's signed-in profile (stubbed), and there is no 1Password or Bitwarden vault or secret source (13 CLI leaves).
8. **Hub sources** (S to M). ClawHub, LobeHub, well-known endpoints and the other `--source` choices are accepted by the parser but not fetched. `skills publish` is missing.
9. **disk-cleanup and security-guidance plugins** (S each). Both are small hook plugins; security-guidance appends safety warnings after file writes.
10. **`[[backend]]` families declared but unbound** (S to make them refuse, M to bind). A plugin author gets a validated manifest that silently does nothing.
11. **whisper.cpp managed STT, streaming TTS provider half, `computer-use screen` CLI, `browser close-profile/export-signins`** (S to M each).
12. **Chronos cron provider, remote config backend, delegation backends** (M; mostly hosted or enterprise).

## Quality problems (operator's list)

1. **Reflective probing on a typed protocol**: `src/hermes/tools/exec/backends/contract.py:165-167` calls `getattr(packages, "available")` and `getattr(packages, "ensure")` on an object typed `object`, although a `Provisioner` Protocol exists (`registry/types.py:38`). It also calls `ensure()` before trying the import, which turns "installed but no provisioner" into a refusal (gap 1). New in the rewrite.
2. **Module paths in strings**: every tool handler is a `"module:function"` string resolved with `importlib` (`registry/types.py:31` `resolve_ref`; `registry/__init__.py:72` `importlib.import_module(f"hermes.tools.specs.{family}")`). Backends do the same (`exec/policy.py:284-291` `_M + "local"`). This is a deliberate lazy-load design (documented), but it is the "string-named internals" smell and it blinds static test selection. main's habit, kept in another form.
3. **Hand-written protocol clients instead of the planned SDKs**: MCP JSON-RPC and transports on `http.client` (`tools/mcp/client/transports.py:15,149-156`) and OAuth on `urllib.request` (`tools/mcp/client/oauth.py:226-233`). `_refs/notes/plans/deps.md:201` marks restoring the `mcp` SDK as **restore**, not done. Rewrite-introduced.
4. **Unowned daemon threads**: one per JSON-RPC server request (`tools/mcp/client/jsonrpc.py:186`), one per HTTP POST (`transports.py:222`), plus ping, close and relist threads (`client/connection.py:271,279,458`), the OAuth callback server (`client/oauth.py:352,369`) and the code runner reader (`exec/code/runner.py:252`). Nothing joins or cancels them. Rewrite-introduced.
5. **Swallowed errors**: `tools/browser/handlers/exec.py:54-55` (`except Exception: pass` around tab creation), `tools/mcp/client/oauth.py:232-233` (metadata fetch failure becomes `None`), `tools/media/tts/handler.py:339-343` (`_installed` swallows every `ensure` error and so hides gap 1).
6. **Docs promise behaviour the code lacks**: `sdk/python/src/hermes_plugin/_internal/backends.py:4` says the host refuses unbound families; it does not. The `NoProvisioner` docstring (`registry/types.py:58-60`) calls it the state "while pm is not wired in", yet it is the production default.
7. **Stale intended-difference row**: `contracts/intended/REASONS.md:123` says this build lacks the kanban, video, video_gen, x_search, a2a and discord toolsets, but all now exist (V: table.json). The doctor rows may be wrong.
8. **Untyped data at depth**: `Any` appears 1,094 times in `src/hermes/tools` and `except Exception` 115 times (V: grep counts). Examples: `media/tts/handler.py` passes `Mapping[str, Any]` config sections down to vendors; `todo/handler.py:154,163` repeats `isinstance` checks inside the tool. Partly main's habit, reduced in size.

## Open questions for the operator

- Are memory-provider ports (honcho, mem0, hindsight, supermemory, openviking, holographic) v1.0 scope? Their users lose memory on upgrade.
- Is LSP in scope? It is not in any exclusion I found.
- Should the "bots plugin" requirement include `message_agent` and the Bot Desktop, or only Bot Chat and groups?
- Which official plugins must be ported for v1.0, especially the four `default: true` ones?

## Not checked

- Live vendor APIs (all media, web and cloud browser vendors, Modal, Daytona, Vercel, Browserbase): no credentials, and only stand-in differentials exist.
- Real MCP OAuth against a hosted server, and sampling end to end with a model.
- Desktop and TUI surfaces for plugins (`[[page]]`), the skills and MCP settings pages, and Bot Mode UI: other audits.
- `test_tools_desktop.py`, `test_plugins_*` beyond the ones listed, the claude-subscription port tests, and the property suites: not run, for time.
- Copied real homes: not used. No claim here depends on private data.
- Whether `openai-native` server-side web search is declared by the Codex Responses wire (row 31): not traced.
- Main's 90-day fix-commit replay for this area: not done in the time budget.
- Late results for stt, tts, vision, web, x_search and the PATH-matched memory-provider rerun: see below. If a line is missing, it was not finished when the report was written.

## Late results
- `test_agent_memory_provider_vs_main` rerun with the rewrite wrapper's PATH and runtime (`runc.sh`): **12 passed, 0 failed**. The earlier 8 failures came from my shell's PATH exposing browser tools to the rewrite side only. Not a product regression, but the test is sensitive to the host PATH.
- `test_tools_stt_vs_main` 1/0/0 and `test_tools_tts_vs_main` 2/0/0 with the runtime's ffmpeg (`runbase.sh`).
- `test_tools_vision_vs_main` 16/0/0, `test_tools_web_vs_main` 33/0/0, `test_tools_x_search_vs_main` 19/0/0 (`rundiff.sh`).

All 33 differential files I ran in this area pass at HEAD under matched environments: 408 cases, 0 failures.
