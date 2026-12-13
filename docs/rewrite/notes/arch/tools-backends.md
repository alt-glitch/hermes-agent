# tools-backends — survey of the old code (baseline 770108ef16)

Scope: `tools/` (277 py, 86.7k lines), `terminal_backends/` (50, 18.7k), `approval/` (42, 10.8k), `browser/` (16, 5.8k),
`speech/` (33, 10.1k), `utils/` (10, 2.3k); `skills/`+`optional-skills/` as data. **`session_rules/` (18, 5.3k) is not
this subsystem**: it is persistence's turn-projection/hosted-room policy, imported by 40+ agent/persistence/gateway
modules, nothing here imports it (`session_rules/__init__.py:1`, `session_rules/turns.py:1-4`); its only touch is the
gateway `/yolo` field (`route_entries.py:298-372`). Hand it to the persistence survey.
Slice notes with more detail (all paths `/home/dev/workspaces/_refs/tmp/tools-backends/`): `lead-core.md`,
`part-terminal.md`, `part-approval.md`, `part-mcp.md`, `part-skills.md`, `part-filecore.md`, `part-media.md`.
Measurements: py3.14 venv at `_refs/baseline-home/installs/.../environments/7157f3a74a714911bda81c415b8b479c/venv`
(the baseline has no `.venv`), throwaway HERMES_HOME under `_refs/tmp/tools-backends/run-*`; host load avg was 70 on
24 cores during my runs, so absolute times are inflated ~2-3x; a quieter trace is `_refs/tmp/it/model_tools.txt`.

## 1. Purpose

Everything the model can *do*: a registry of ~68 tools (file I/O, shell, background processes, Python with tool RPC,
web, browser, vision, media generation, TTS, memory/todo/delegation, desktop GUI, MCP server tools, hosted connectors),
the toolset rules that decide which tools a session on a platform carries, the exact JSON schemas sent to the model
(with a 3-tool "tool search" bridge hiding cold tools), the terminal backends commands run on (local, docker, ssh,
modal, daytona, vercel, device, plugins), the approval gate that stops dangerous actions, and the skill loader.

## 2. User-facing contracts (must stay 1-to-1)

### 2.1 The tools[] snapshot (hard contract)
- Source of truth: `tests/fixtures/prompt_surface/` rendered by `scripts/ci/prompt_surface.py render` (382 lines),
  enforced by `tests/ci/test_prompt_surface.py` (stale snapshot fails CI; dir needs hermes-agent-core approval).
- 9 surfaces (`prompt_surface.py:55-65`): `cli.{claude,gpt,gemini,hermes}`, `cli-code.claude`, `desktop.claude`,
  `telegram.claude`, `discord.claude`, `cron.claude`. Files: `prompts/<surface>.txt` (stable/context/volatile tiers),
  `surfaces.json` (tool list + token counts), `tools/<name>.json` (common schema) and `tools/<name>.<surface>.json`
  only where it differs: `patch.cli.gpt.json` (V4A `patch` param, gated on OpenAI-family main model,
  `tools/file_tools.py:1362-1382`) and `tool_search.desktop.claude.json`.
- Render pins clock/OS/network, forces every `check_fn` True (`prompt_surface.py:88`), syncs bundled skills.
- Stock tools[] (22, all CLI/messaging surfaces): browser_cdp, browser_dialog, browser_exec, clarify, delegate_task,
  execute_code, manage_connections, memory, patch, read_file, search_files, skill_manage, skill_view, skills_list,
  terminal, tool_call, tool_describe, tool_search, vision_analyze, web_extract, web_search, write_file. Desktop adds
  react_to_message. ~10.3k tool tokens (desktop 11.0k) (`surfaces.json`).
- Gaps the rewrite should close, not copy: (a) the 40+ deferred/gated tools' schemas (process_manage, todo_list,
  image_generate, text_to_speech, cronjob_manage, session_search, computer_use, browser_vault, kanban_*, desktop_ui
  tools...) are model-visible via `tool_describe` but **not snapshotted**; (b) the snapshot is
  `json.dumps(sort_keys=True)` (`prompt_surface.py:214`), so wire key order is unpinned although
  `tools/deferral.py:524` says key order "is part of the frozen bytes".
- Known-wrong but pinned text the rewrite must keep byte-identical: patch "fuzzy matching (9 strategies)" (chain has
  10, `fuzzy_match.py:312-322`); delegate_task names "cronjob" (`delegate_task_tool.py:31,36`).

### 2.2 Registered tools (68 on a stock home incl. 5 `a2a` plugin tools; measured via `registry.get_all_entries()`)
Registry toolset → tools. Schema `path:line` per tool is in the slice notes (part-filecore §2a, part-media §2,
part-terminal §2, part-skills §2, part-mcp §2).
- `file`: read_file, write_file, patch, search_files (`file_tools.py:1274-1526`). `terminal`: terminal
  (`terminal_tool.py:1800`), process_manage (`process_manage_tool.py:10`). `code_execution`: execute_code
  (`code_execution_tool.py:868`, sandbox stub list rebuilt per session). `skills`: skills_list, skill_view, skill_manage.
- `web`: web_search, web_extract. `vision`: vision_analyze. `video`: video_analyze. `image_gen`: image_generate.
  `video_gen`: video_generate, xai_video_edit, xai_video_extend. `tts`: text_to_speech. `x_search`: x_search.
- `browser-use`: browser_exec; `browser-cdp`: browser_cdp, browser_dialog; `browser`: browser_vault.
- `memory`, `todo` (todo_list), `session_search`, `clarify`, `delegation` (delegate_task), `cronjob` (cronjob_manage),
  `kanban` (15 kanban_*), `computer_use`, `connections` (manage_connections), `discord`, `discord_admin`.
- GUI-only: `desktop_ui` (annotate_preview, close_terminal, desktop_preview, drive_preview, focus_pane, gui_tour,
  react_to_message, read_terminal, read_window_below, set_theme, show_tip), `project` (desktop_project), `catalog`
  (manage_catalog), `onboarding` (setup_beat). `message_agent` is injected by `agent/tool_snapshot.py:445`, not registered.
- MCP: `mcp__<server>__<tool>` (sanitize `[^A-Za-z0-9_]`→`_`, >64 chars cut + `_`+sha256[:8], `tools/mcp/schema.py:163-193`),
  toolset `mcp-<server>` + alias `<server>`; utility tools list_resources/read_resource/list_prompts/get_prompt
  (+event tools with `events: true`). Connectors: `connectors__<app>__<tool>`, batch sentinel `connectors__execute`,
  never registered, reachable only via the bridge (`tools/connectors/gateway/names.py:22-61`).
- Bridge: `tool_search{queries[≤7],limit}`, `tool_describe{names[≤10]}`, `tool_call{calls:[{name,arguments}]}`; legacy
  single `{name,arguments}` accepted; multi-entry batches only for `connectors__*` (`tools/deferral.py:569-626,209-281`).
- Dispatch aliases (old sessions): todo aliases→todo_list, cronjob→cronjob_manage, process→process_manage,
  tour→gui_tour, tip→show_tip (`tools/calls.py:69-72`); legacy toolsets `web_tools, terminal_tools, ...`
  (`toolsets.py:604`) and `hermes`→hermes-cli+hermes-api-server (`toolsets.py:998`).

### 2.3 Result envelope (model contract)
- Handler returns a JSON string or `{"_multimodal": True, "content": [...], "text_summary"}` (`registry.py:997-1012`).
- `tool_error` = `{"error": msg[:2048]+"… [truncated]", **extra}` (`registry.py:50-80,1162`); `"Unknown tool: X"`;
  `"Tool execution failed: {Type}: {e}"` (`registry.py:1042`); `"<name> must be handled by the agent loop"` for
  todo_list/memory/session_search/delegate_task (`calls.py:64,470`); `guardrail_refusal: true` on harness refusals.
- Spill: results over per-tool threshold (100k; mcp 50k; read_file inf; scaled 15% of context, floor 8k) →
  `$HERMES_HOME/cache/spillover/<id>.txt` + `<persisted-output>` block with "Full output saved to: <path>"; per-turn
  budget 200k (`tools/results.py:53,951-1116`). Result key names/order of file tools are a contract
  (`file_operations_common.py:84-178`). Exact read/write/patch/search semantics: part-filecore §2b.

### 2.4 Config keys (defaults in `hermes_cli/config_defaults.py`)
- Toolsets: `toolsets` [hermes-cli] (:31); `platform_toolsets.<platform>` (list or list-literal string);
  `agent.disabled_toolsets` (subtracted last); `known_builtin_toolsets.<p>`, `known_plugin_toolsets.<p>` (written by
  `hermes tools`); `context.engine` (non-compressor adds `context_engine`); `no_mcp` sentinel; `plugins.entries.<id>.allow_tool_override`.
- `tools.tool_search.{enabled auto|on|off, threshold_pct 5, search_default_limit 5, max_search_limit 25, listing auto,
  listing_max_tokens 4000, defer [computer_use, session_search, image_generate, todo_list, process_manage,
  cronjob_manage, browser_vault, text_to_speech, + 12 desktop GUI tools]}` (:1933-1967); `tools.connectors.enabled`.
- `terminal.*` (:285-378; ~40 keys incl. backend, cwd, timeout 180, docker_*, container_*, modal_mode, persistent_shell,
  env_passthrough, lifetime_seconds 300); `code_execution.{mode, timeout 300, max_tool_calls 50, kernel_idle_timeout,
  max_session_kernels}` (:1911). Full list part-terminal §2.
- `approvals.{mode (default "smart"), timeout 300, cron_mode, single_query_mode, unattended_mode, smart_policy,
  denial_breaker_threshold 3, deny[], approvers, approvers_only, mcp_reload_confirm, destructive_slash_confirm}`
  (:1609-1645), `command_allowlist`, `security.approval.*`, `memory.write_approval`, `skills.write_approval`.
- `mcp_servers.<name>.*` (~45 fields: command/args/env/cwd/url/headers/transport/enabled/timeout/protocol/ssl_verify/
  lazy/tools.include|exclude/trust/tool_costs/auth: oauth + oauth.*/sampling.* (on by default)/elicitation.*/events...),
  `mcp.{auto_reload_on_config_change, discovery_concurrency 4}`, `mcp_discovery_timeout 1.5` (:521-541). part-mcp §2.
- `skills.{external_dirs, index_desc_limit 60, create_dir, project_discovery, trusted_project_dirs, auto_load,
  template_vars, inline_shell false, guard_agent_created, write_approval, ledger...}`, `skills.disabled`,
  `skills.platform_disabled.<p>`, `skills.config.<key>`, `curator.*` (:1396-1469).
- `web.*`, `browser.*`, `security.{allow_private_urls, website_blocklist}`, `vision.*`, `image_gen.*`, `tts.*`, `stt.*`,
  `voice.*`, `wake_word.*`, `computer_use.*`, `memory.*`, `delegation.*`, `checkpoints.*`, `file_read_max_chars`,
  `tool_output.*`, `display.{in_app_tips,in_app_tours,message_reactions}`: part-media §2, part-filecore §2e.

### 2.5 Env vars (contract even where they break the ".env is secrets only" rule)
`HERMES_KANBAN_TASK` (forces kanban toolset, `toolsets.py:655`); `HERMES_YOLO_MODE` (read once at import,
`approval/gate.py:50`); `TERMINAL_*` (every `terminal.<k>` maps to `TERMINAL_<K>`, backend→`TERMINAL_ENV`,
`hermes_cli/config.py:1848`; env-only `TERMINAL_LOCAL_PERSISTENT`, `TERMINAL_MAX_FOREGROUND_TIMEOUT`...);
`HERMES_NATIVE_FILE_READ`, `HERMES_DISABLE_FILE_STATE_GUARD`; `HERMES_SAFE_MODE` (MCP off); `HERMES_BUNDLED_SKILLS`,
`HERMES_OPTIONAL_SKILLS`; `BROWSER_CDP_URL` and ~30 browser/web/stt knobs; vendor secrets. Full lists in slice notes.

### 2.6 On-disk (all under `get_hermes_home()`)
- `processes.json`, `logs/process-results/`, `logs/process-output/`, `cache/terminal/` (snapshots, cwd, bg logs),
  `cache/terminal-output/`, `sandboxes/docker/<task>/`, `modal_snapshots.json`, `vercel_sandbox_snapshots.json`;
  docker labels `hermes-agent=1, hermes-task-id, hermes-profile, hermes-egress` (`docker.py:759-772`) — container reuse
  across restarts depends on these and on the env key grammar (part-terminal §4).
- `config.yaml command_allowlist` (pattern-key descriptions ARE the keys; `approval/detection/patterns.py:926-955`
  legacy aliases), `pending/{memory,skills}/<8hex>.json`, `cache/blocked-scripts/`.
- `mcp-tokens/<name>.{json,client.json,meta.json,...}` (0600), `cache/mcp_schema_cache.json`, `cache/osv_check.json`,
  `logs/mcp-stderr.log`, `.mcp-discovery.lock`, `mcp_event_subscriptions.json`, `cache/connectors/...`.
- `memories/MEMORY.md`, `memories/USER.md` (entries joined `"\n§\n"`, limits 2200/1375), `checkpoints/store/`.
- `skills/.bundled_manifest` (`name:md5`), `skills/.usage.json`, `skills/.hub/{lock.json,taps.json,audit.log,quarantine/}`,
  `.skills_prompt_snapshot.json` (v5), `skill-bundles/*.yaml`, `cache/spillover/`, `cache/pruned/`, `cache/web/`,
  `cache/browser*/`, `browser-profile/`.

### 2.7 Commands, RPC, visible strings
- Slash: `/tools [list|disable|enable]`, `/toolsets`, `/mcp`, `/reload mcp`, `/skills ...`, `/skill <n>`, `/<skill-slug>`,
  `/bundles`, `/approve [all] [session|always]`, `/deny [all] [reason]`, `/yolo`, `/approvals [manual|smart|off]`,
  `/browser connect|disconnect|status`, `/voice`, `/wake` (`hermes_cli/commands.py:134-294`).
- CLI: `hermes tools`, `hermes mcp add|remove|list|get|test|configure|login|logout|enable|disable`, `hermes skills ...`
  (25 subcommands), `hermes approvals test <cmd>` (exit 0 allow/1 usage/2 ask/3 deny), `hermes computer-use ...`, `--yolo`.
- RPC: `approval.respond`, `approval.received`, server request kind `approval`; `connectors.*`, `mcp.*`, `skills.changed`;
  `voice.*`, `wake.*`; desktop `terminal.read.request/respond`, `preview.*`, `tour.*`. Plugin API names published in
  `hermes_cli/data/plugin_api.json:159-172` (`tools.approval:*`, `tools.clarify_gateway:*`, `tools.url_safety`), and
  private names catalog plugins import (`scripts/ci/catalog_core_imports/*.json`).
- Visible CLI prints: "✅ Enabled toolset 'x': ...", "⚠️  Unknown toolset: x", "🛠️  Final tool selection (N tools): ...",
  "🔎 Tool Search (tier N): ..." (`toolsets.py:618-645`, `schemas.py:352,372`); approval prompts
  "⚠️  DANGEROUS COMMAND: ...", "[o]nce | [s]ession | [a]lways | [d]eny" (`locales/en.yaml:1-46`); skills index header
  and `<available_skills>` block (`agent/prompt_builder.py:1308-1372`); terminal exit codes 124/126/130/-1/-15.

### 2.8 Skill loader contract (data)
- Layout `<root>/[<cat>/[<sub>/]]<name>/SKILL.md` + `references/ templates/ scripts/ assets/`; optional category
  `DESCRIPTION.md`. Data: 185 SKILL.md (44 `skills/`, 141 `optional-skills/`), all have name==dir, description ≤60,
  name/description/version/author/license/platforms.
- Roots by precedence: project (`<git root>/.hermes/skills`, `.agents/skills`, only if in `skills.trusted_project_dirs`)
  < `$HERMES_HOME/skills` < `skills.create_dir` < `skills.external_dirs`; same-tier duplicate → "Ambiguous skill name"
  (`agent/skill_utils.py:363-469`). Plugin skills `namespace:skill`.
- Frontmatter read: name, description, platforms (hard gate), environments, requires_apps, metadata.hermes.{tags,
  related_skills, fallback_for_*/requires_*, session_platforms, config[]}, required_environment_variables, setup.*,
  prerequisites.env_vars, required_credential_files, deps, compatibility (part-skills §2 with lines). Ignored though
  present: dependencies, triggers, required_commands, metadata.hermes.category.
- Progressive disclosure: system-prompt index rows `- <name>: <desc clipped to index_desc_limit>` grouped by category
  → `skills_list` `{success, skills[{name,description,category}], categories, count, hint}` → `skill_view`
  (full body + linked_files, fixed key order, `file_path` for one file, dedup stub on repeat) → `/slug` injection
  (`[IMPORTANT: The user has invoked the "<n>" skill ...]`). Mid-session changes arrive as a per-turn user note, never a
  system-prompt rebuild (`agent/skills_index_delta.py:26-30`).
- Indexing cost (measured, part-skills §8): `sync_skills` cold 286 ms, warm 77 ms (MD5s every bundled file on every
  gateway/TUI start); first `build_skills_system_prompt` 2.7 s of which `discover_plugins()` 1.27 s; at 44 skills
  rescan 107 ms, snapshot 10.8 ms, LRU 2.9 ms; at 185 skills cold 682 ms, per-turn 24 ms (index 15.4k chars).

## 3. Module map

Entry points: `tools/schemas.py:get_tool_definitions` (tool list), `tools/calls.py:handle_function_call` (one call),
`tools/registry.py:registry` (singleton). `model_tools.py` (20) is a re-export kept "until v0.27.0" for live-updated
processes and pinned plugins; nothing in-tree imports it (`model_tools.py:1-8`).

Core (lead-core.md), ~6.0k lines:
| module | lines | owns |
|---|---|---|
| tools/registry.py | 1183 | `ToolEntry`, `_TOOL_MODULES` (38 modules, fixed import order :87), register/deregister with plugin-override policy + profile overlays + session overlay, check_fn TTL/grace/in-flight cache (:199-529), `get_definitions`, `dispatch` |
| tools/toolsets.py | 1145 | `_HERMES_CORE_TOOLS` (:33), static `TOOLSETS` (:91), resolve/validate, `_select_tool_names` (:648), platform resolver `_get_platform_tools` (:977) with default-off, known-*, recently-shipped, native-recovery, plugin, MCP merge |
| tools/schemas.py | 405 | import-time `discover_builtin_tools()` + `discover_plugins()` (:31,44), pipeline, 9 name-keyed rewriters (:312), memo FIFO 8 keyed on 12 fields (:148) |
| tools/deferral.py + tool_search_catalog.py | 1015+336 | bridge schemas, BM25 catalog, budgeted listing tiers, tool_call validation via jsonschema, context-length resolution |
| tools/calls.py | 506 | coerce → alias → hosted refusal → bridge → middleware → plugin pre_tool_call → ACP edit approval → registry/device dispatch → post hooks |
| tools/arg_coercion.py, arg_validation.py, schema_sanitizer.py, context.py | 295, 158, 442, 548 | string→type repair, required/unknown arg refusal, provider-safe schema rewrite, interrupts/hosted allowlist/run_async |

Slices (lines; see slice notes for internals):
- Terminal (part-terminal): `tools/terminal_tool.py` 1967 + 7 satellites; `terminal_backends/` 18.7k: `environment.py` 898
  (ABC `BaseEnvironment`), backends local 1792, docker 1437, ssh 403, modal 444, managed_modal 204, daytona 218,
  vercel_sandbox 505, device 158; `backends.py` 462 (name table `_ENV_BUILDERS` :322); `process_registry.py` 2184 + 9
  mixin files; `hosted_scope` 366, `conformance` 608 (test-only importer); execute_code 3,318 (`code_execution*`, `code_kernel*`).
- Approval (part-approval): `approval/gate.py` 1634, context 510, floors 281, prompt 376, gateway_wait 312, smart 248,
  write_approval 416, threat_patterns 270, clarify_gateway 301; `detection/` 5,791 (patterns.py 1897: 19 hardline +
  138 dangerous regexes).
- MCP + connectors (part-mcp): `tools/mcp/` 14.5k (connection 1584, transport 1533, handlers 1716, manager 1121,
  runtime 915, auth/{coordinator 1592, flows 1217, storage 618}); `tools/connectors/` 7.4k; managed gateway 393.
- Skills (part-skills): `tools/skill*.py` 11.7k (skills_tool 933, skill_manager_tool 989, skills_sync 500, hub 3,952,
  skills_guard 1215, skill_usage 791, skill_ledger 635) + `agent/skill_utils.py` 918, `agent/skill_commands.py` 1074,
  index builder `agent/prompt_builder.py:1082-1473`, curator 1749.
- File + core tools (part-filecore): file stack ~9.7k (file_tools 1527, file_operations 1744, _search 1639, fuzzy 856,
  patch_parser 585, read_extract 632), memory 1231, results 1255, kanban 1946, cronjob 1328, session_search 1210, desktop GUI ~1.1k.
- Media (part-media) ~35k: browser/ 5.8k + tools/browser_* 4.1k, web 1.8k, vision/image/video 4.4k, tts 0.9k, speech/ 10.1k,
  computer_use 4.5k, user_device 0.6k, discord 0.7k, utils 2.3k.
- Shims: **67 generated re-export files in `tools/` (2,278 lines)** (`rg -l 'Generated by scripts/move/generate_shims.py' tools`),
  e.g. `tools/environments/*`, `tools/approval*.py`, `tools/process_registry.py`, `tools/tool_search.py`,
  `tools/bot_*`, `tools/bot_desktop/*`. Why: an agent process started on v0.21.6–v0.23.5 imports old paths after an
  in-place update, and plugins import them (commit b85ac0f579 body; `hermes_agent/compat/required_names.py`).

Dependency direction (intended): tool modules → registry; schemas → registry + toolsets + every tool module. Actual
cycles: `terminal_backends/{lifecycle,backends,sudo}` read cache dicts from `tools.terminal_tool` at call time
(`lifecycle.py:120-256`); approval leaves reach back into `approval.gate` (`gate.py:10-11`); speech/synthesis calls
back into `tools.tts_tool` for test seams (`speech/synthesis/delivery.py:32`); `file_tools` reads terminal_tool
privates (`file_tools.py:268-380`); `registry.core_tool_names` is assigned as a side effect of importing toolsets (`toolsets.py:61`).

Hot startup path: entry points import `tools.schemas` lazily (`cli.py:395`, `gateway/run.py:955`), but the first agent
build imports it, which imports all 38 `_TOOL_MODULES` whether or not their toolset is enabled, then runs plugin
discovery (`schemas.py:31,44`). MCP servers connect eagerly on a background thread at process start; the first agent
build joins discovery ≤1.5 s (`hermes_cli/mcp_startup.py:260`).

## 4. State and lifecycles

Process-global in-memory state (one process serves many profiles and sessions):
- Registry: `_tools` (global), `_scoped_tools[home]` (plugin/MCP overlays), session overlay via ContextVar
  `session_tool_scope`, `_toolset_aliases`, `_plugin_override_policy`, `_generation` counter bumped on every mutation
  (`registry.py:534-550`). Writers: tool module import, plugin load/unload, MCP discovery/refresh (from the MCP loop thread).
- Caches over availability/tool lists (four layers): check_fn verdicts keyed (fn, profile) TTL 30 s + 60 s grace for
  flakes + 10 s probe timeout on a daemon thread + epoch (`registry.py:199-529`); `get_tool_definitions` memo FIFO 8
  with expiry = earliest verdict consulted (`schemas.py:69-145`); `resolve_toolset` memo ≤256 keyed on registry
  generation + profile (`toolsets.py:377`); per-session pinned tools[] bytes in `agent/tool_snapshot.py` (≤4096).
- `schemas._last_resolved_tool_names` (`schemas.py:57`): process-global "current session's tools" used as execute_code
  fallback; subagent spawn saves/restores it around child runs (`tools/AGENTS.md`), so concurrent gateway sessions race.
- Terminal: env cache `_active_environments[key]` + `_last_activity`, `_creation_locks`, `_calls_in_flight`,
  `_session_cwd`, `_task_env_overrides`, `_container_aliases` (`terminal_tool.py:195-272`), 60 s reaper thread;
  `ProcessRegistry` singleton built at import (`process_registry.py:2147`); code kernels LRU 4.
- Approval: `_session_approved`, `_session_yolo`, `_permanent_approved(_by_home)`, `_gateway_queues`, `_denial_tally`
  under one RLock (`approval/gate.py`); clarify and slash-confirm keep their own locks/registries.
- MCP: one `MCPRuntimeStore` (22 dicts, one lock, `tools/mcp/models.py:27-57`), one `mcp-event-loop` thread for all
  profiles, PID ledgers (`runtime.py:39-43`).
- File: per-task read tracker (dedup, coverage, write baselines), `FileStateRegistry` (cross-agent stamps + path
  locks), `_file_ops_cache`. Skills: ~10 caches over one tree (part-skills §4). Browser: session cache + janitor
  thread + per-task CDP supervisor threads.

State machines (states → guarded transitions; detail in slice notes):
1. **Session tool surface** (core): selection → registry filter (check_fn) → 9 rewriters → sanitize → deferral
   (tier 0 passthrough | tier 1 bridge+listing full/names/mixed | tier 2 bare bridge/groups) → hosted allowlist →
   `agent_tool_surface` drops → pin. Between turns, MCP changes may **append/drop** entries; existing entries keep the
   bytes already sent (`agent/tool_snapshot.py:409-438`); ACP freezes instead.
2. **check_fn verdict**: unknown → probing (shared worker, ≤10 s) → True (cached 30 s) | False (cached 30 s) |
   grace-True (failure within 60 s of a success, not cached, reuse ≤5 s) | timed-out (parked; later calls False at once).
3. **Approval consent** (part-approval §4): floors (hardline, runtime self-delete, sudo -S, `approvals.deny`; never
   bypassable) → container skip → batch verdict → yolo/off → allowlist (non-compound) → presence/unattended policy →
   session/permanent grants → smart guardian (approve|deny|escalate) → human (plugin transport | gateway queue | CLI).
   Answers {once, session, always} persist per scope; one-shot cases hide session/always. Gateway entry:
   pending → RESOLVED | TIMEOUT | CANCELLED(cause) | NOTIFY_FAILED; coalescing followers adopt leader's grant.
4. **Terminal env**: absent → creating (per-key lock) → cached → in-flight refcount → idle-expired | evicted | cleanup | atexit.
5. **Process session**: running → exited(exited|killed|lost) with first-observer-wins `mark_exited`; kill must prove the
   tree died; watch-pattern breaker; heartbeat; consumption flags suppress the notification turn (`process_registry.py:127-370`).
6. **MCP connection** (implicit, ~15 booleans, `connection.py:122-180`): connecting → connected → degraded → parked
   (self-probe 300→3600 s) | recycled | shutdown; 3 initial retries, 5 after success; SSE fallback latch.
7. **Connector operation**: pending → initiated → connected|failed|expired|skipped (`connectors/contract.py:52-71`).
8. **File write baseline**: none → baseline(version) via full read/own write → carried by patch | blind_patch; write_file
   on an existing file requires baseline. **Dedup**: served → stub → BLOCKED.
9. **Skill sync** per bundled skill (copy | skip pristine-equal | replace pristine | keep user-modified | keep user-deleted),
   **usage** active → stale → archived, **hub install** fetch → quarantine → scan → policy → install.
10. **CDP supervisor**: init → connecting → attached → reconnect (0.5→10 s) → deregister after 5 failures.

Implicit invariants not enforced in one place:
- A tool's toolset membership is declared twice (registry `toolset=` and static `TOOLSETS`/`_HERMES_CORE_TOOLS`) plus
  its module in `_TOOL_MODULES` ("3 edits", `tools/AGENTS.md`); `scripts/check_tool_discovery.py` guards only the last.
- `registry.core_tool_names` is empty until `tools.toolsets` is imported (`registry.py:550`, `toolsets.py:61`).
- check_fns must be cheap and profile-scoped (read secrets via `agent.secret_scope`), yet terminal's spawns
  `docker version` and image_gen imports fal_client (part-media §7.5).
- Hardline runs before every bypass: re-implemented in `_floor_verdict`, `check_preconfirmed_command_guards` and
  `hermes approvals test`. Every `TERMINAL_*` read must go through `_tenv`. Every safety gate must precede cache hits (web).
- Memory snapshot and system prompt never change mid-session; skills changes go via the delta note.

## 5. Bloat map (ranked by estimated lines saved; evidence in slice notes)

| # | item | est. lines | evidence |
|---|---|---|---|
| 1 | Comment/docstring archaeology across the subsystem (issue narratives, duplicated paragraphs) | ~2,500 | approval 27-29% comments (~1,200 deletable); terminal ~300; file ~300; skills ~60; e.g. `toolsets.py:991-997`, `registry.py:885-890`, `gate.py:1241-1269` |
| 2 | 67 generated shims in `tools/` + compat getattrs for live-updated old processes | 2,278 + ~150 | `rg -l generate_shims tools`; `calls.py:28-43` (v0.23.6), `model_tools.py`, skill_linter.py:20-27, curator.py:28-36. Only needed if the rewrite supports in-place update of a running old process |
| 3 | Two implementations of every file op (in-process + shell + sequential fallback) | ~1,500 | `file_operations.py:851-1206,1417-1540`, `file_operations_search.py:596-1639` |
| 4 | MCP OAuth stack (subclass with vendor quirks + 3 flow drivers) | ~1,500 | `auth/coordinator.py:479-1410`, `flows.py`, `connectors/mcp_oauth.py`, `tui_gateway/mcp_oauth_sessions.py` |
| 5 | Browser state over 8 late-importing modules, env sentinels, 3 pid-record cases | ~1,500 | part-media §5.2 |
| 6 | Three audio I/O stacks in speech | ~1,200 | `speech/voice/mode.py:45,116` vs `wake_word/listener.py:221,227`, `synthesis/speaker.py` |
| 7 | Hosted-scope machinery with no in-tree consumer (keep only if an external plugin needs it) | ~1,100 | `hosted_scope.py` 366, `conformance.py` 608 (0 non-test importers), ~38 call sites; 54 `hosted` refs in file stack |
| 8 | Core registry/toolset/deferral collapse (below) | ~3,500 of ~6,000 | lead-core.md |
| 9 | Process registry as 5 mixins + 9 files; duplicate finish paths | ~600 | `process_registry.py:267,1795` |
| 10 | MCP cross-profile connection adoption (3 fixes in 4 days) | ~600 | `handlers.py:1397-1690`, commits b640a93840, 84bd14c537, 7dc5d2355a |
| 11 | Skills: 10 caches + 6 scanners + 4 frontmatter parsers + test indirection | ~1,170 | part-skills §5.2-5.6 |
| 12 | computer_use cua backend as 8 mixin/helper files | ~600 | part-media §5.5 |
| 13 | Approval: 4 copies of "ask a human", 3 pending-prompt registries, templates spread out, `approvals test` re-impl | ~850 | `gate.py:1079-1235`, `prompt.py:296-376`, `file_tools_write_guards.py:274-354`, `write_approval.py:222-251` |
| 14 | File staleness: three overlapping trackers | ~500 | `file_state.py`, `file_tools_read_tracking.py`, `write_guards.py` |
| 15 | FAL in tools/ looping through its plugin | ~500 | `plugins/image_gen/fal/__init__.py:1-3` |
| 16 | MCP OSV preflight, PID ledger duplicating `hermes_cli.process_identity`, 240 defensive `getattr`, connectors re-validating `mcp_config` | ~1,100 | part-mcp §5.3-5.10 |
| 17 | Terminal back-compat seams so tests patch `tools.terminal_tool.*` (causes the import cycle) | ~400 | `config.py:5`, `lifecycle.py:1-8` |
| 18 | Web backend autodetect written twice with different orders | ~250 | `tools/web_tools.py:114` vs `agent/web_search_registry.py:62` |
| 19 | Registry handlers of agent-loop tools duplicated by `agent/inline_tool_executors.py` (unreachable via calls.py) | ~120 | `calls.py:470`, `inline_tool_executors.py:341-392` |

Core detail (item 8), from my own reading:
- **Two dynamic-schema mechanisms**: `ToolEntry.dynamic_schema_overrides` (`registry.py:167`) and the name-keyed
  `_DYNAMIC_SCHEMA_REWRITERS` (`schemas.py:312`, 9 entries, ~170 lines). One per-entry `render(schema, ctx)` suffices.
- **check_fn machinery** ~330 lines (`registry.py:199-529`: TTL, grace, verdict windows, in-flight probe sharing,
  parked timeouts, core-drop warnings) exists because check_fns do I/O. Make availability a pure, cheap function of
  (config, secrets, platform) and move reachability probes (docker daemon, SDK import) to call time/doctor → ~60 lines.
- **Plugin override/ownership policy** in the registry (`registry.py:185-197,653-910`, ~300 lines incl. frame
  inspection `_caller_module`) — keep the rule, express it in the plugin loader with one (plugin_id, scope) record.
- **Platform resolver** `toolsets.py:687-1146` (~460): default-off, known-builtin/known-plugin, recently-shipped
  (empty set `:835`), native-toolset recovery, plugin projection for classic CLI on a gateway — table-drive (~200).
- **Compat/dead**: `TOOLSET_REQUIREMENTS`/`get_toolset_requirements` ("backward compat", `schemas.py:53`,
  `registry.py:1117`; one reader `hermes_cli/banner.py:496`); `create_custom_toolset` (only tests:
  `rg -l create_custom_toolset --glob '!tests/**'` → toolsets.py only); `_LEGACY_TOOLSET_MAP`; `RETIRED_CORE_BUNDLES` +
  `_left_core_bundle`; `should_activate(context_length)` unused param (`deferral.py:502-511`).
- **Facade-level wrappers**: `schemas.get_all_tool_names/get_toolset_for_tool/get_available_toolsets/...` forward to the
  registry (`schemas.py:385-405`); `_registry()`/`_registry_call` try/except wrappers around an always-importable
  module (`toolsets.py:263-277`).

## 6. Conflicts

- **Toolset membership, two truths** (core): built-in `browser_cdp`/`browser_dialog` register under `browser-cdp`,
  `browser_exec` under `browser-use` (`browser_cdp_tool.py:511`, `browser_use_cli.py:1126`), while static `TOOLSETS`
  puts them in `browser`. Result (measured): `get_toolset_names()` lists `browser-cdp`, `browser-use` and
  `get_toolset('browser-cdp')` says `"Plugin toolset: browser-cdp"`. `kanban_schedule` is registered but absent from
  `_HERMES_CORE_TOOLS` (`kanban_tools.py:1338`, `toolsets.py:48-54`), so deferral/core rules treat it unlike its 14 siblings.
- **tools[] freeze ownership**: the registry generation counter and `get_tool_definitions` memo live here, the pin and
  append-only refresh live in `agent/tool_snapshot.py` (495) and `agent/turn_context.py:627-643`; MCP `list_changed`
  re-registers immediately on the MCP loop thread (`connection.py:284-328`) and `adopt_late_connections` appends to
  `agent.enabled_toolsets` mid-session (`connectors/mcp.py:237`). Root rule says mid-conversation tool changes break the
  cache; only ACP enforces a freeze (`handlers.py:1378-1387`).
- **Process-global vs per-profile**: values frozen at import from the launch profile: `HERMES_YOLO_MODE`
  (`gate.py:50`), `BROWSER_SESSION_INACTIVITY_TIMEOUT` (`browser/session.py:49`), vision timeouts (`vision_tools.py:85,113`);
  bypasses of the scope-aware `_tenv`: `process_registry_wait.py:14`, `terminal_tool.py:64`, `environment.py:145`,
  `workspace_paths.py:120`. Permanent allowlist saved by whole-file `save_config` with no cross-process lock.
- **Config read styles**: `load_config` vs `load_config_readonly` vs `load_user_config_effective` vs raw
  `read_config_doc` vs managed-overlay reader, all inside this subsystem (part-media §5.8); `tool_output.*` cached for
  process life while `file_read_max_chars` hot-reloads (`results.py:184-204` vs `file_tools.py:61-71`).
- **Two config→env tables for terminal**: `hermes_cli/config.py:1848` vs `cli_config_load.py:84-99`;
  `terminal.sudo_password` honoured only by the CLI path. **Three backend tables**: `backends.py` `_ENV_BUILDERS`/
  `_BACKEND_SPECS`, `config.py:155` `_CONTAINER_BACKENDS`, `terminal_tool.py:708,903`.
- **Lock/ledger duplication**: MCP PID ledger vs `hermes_cli.process_identity`; three MCP discovery locks; two
  discovery-thread owners (`hermes_cli/mcp_startup.py:18-20`, `tui_gateway/entry.py:30`); skills three lock schemes;
  file writes guarded by an in-process lock only (cross-process by atomic rename).
- **Sync vs async**: MCP runs blocking `load_config`/dotenv/`discover_plugins` on the shared MCP loop
  (`connection.py:571,674`); three independent loop-thread schemes in browser/cua/vision.
- **Core→plugin crossings**: `tools/web_tools.py:18` imports `plugins.web.firecrawl`; `browser/session_cloud.py:200`;
  `tools/computer_use/tool.py:159,324`; boundary baseline still names the old shim path (part-media §6).
- **Approval defaults**: `approvals.mode` "smart" in defaults (`config_defaults.py:1620`) vs "manual" code fallback
  (`approval/context.py:426`); CLI panel reads an unclamped timeout (`cli_modal_mixin.py:1251`).
- **Skills resolution**: `skill_view` uses 4 tiers + ambiguity refusal, `skill_manage._find_skill` skips the project tier
  and takes first match (`skill_manager_tool.py:310-312`), so the agent can edit a different copy than it viewed;
  three definitions of "category".
- **Read-before-write on remote backends**: `_on_host` (`file_tools_read_tracking.py:329`) vs `_writes_host_filesystem`
  (`file_tools_write_guards.py:101`) — see §7.

## 7. Misaligned execution

1. **The mcp SDK and fastapi load at tool discovery** despite lazy facades claiming otherwise (`tools/mcp/__init__.py:3`,
   `connection.py:1469`): `tools.connectors.tool` → `connectors.mcp` → `mcp_ops` (imports `hermes_cli.web_routers._common`
   → fastapi, `mcp_ops.py:25`) → `mcp_oauth` → `tools.mcp.auth.coordinator` → `mcp.client.auth.oauth2`. Measured:
   `mcp` 0.41 s + fastapi 0.13 s of 1.39 s in `_refs/tmp/it/model_tools.txt`; on my loaded run `tools.connectors.mcp`
   2.1 s of 5.1 s (`run-lead/it-schemas-warm.txt`). The guard test checks only `tools.mcp.connection`.
2. **Built-in browser toolsets advertised as plugin toolsets** (verified output in §6).
3. **Stale docstrings that steer readers wrong**: `schemas.py:363` "Core tools are never deferred" while the default
   `defer` list holds 8 core tools; `toolsets.py:56` "Service-gated" manage_connections has no check_fn since 322b7d71e5;
   `tools.tool_search.enabled: auto` is identical to `on` and `threshold_pct` never gates activation (`deferral.py:502-519`).
4. **Read-before-write guard inert on docker/ssh/modal**: tracker and `_stale_overwrite_blocker` stat the remote path
   on the host (`write_guards.py:610-617`); normally missing → overwrite allowed; if it exists on host, an unrelated file is judged.
5. **Managed Modal drops the shell contract**: `execute` override skips `_wrap_command` (`managed_modal.py:81-90`), so
   env and `cd` do not persist though the terminal description promises they do (`terminal_tool.py:183`);
   `env_passthrough` never reaches modal/daytona/vercel.
6. **Model text that cannot be followed**: PTY-disabled note says write then close stdin, but stdin is /dev/null
   (`terminal_tool.py:1626` vs `process_registry.py:825`); `close_terminal` names `process(...)`; execute_code says
   "5-minute timeout, max 50 tool calls" regardless of config (`code_execution_tool.py:906`).
7. **Sessionless TUI `/yolo` is a no-op**: it sets `os.environ["HERMES_YOLO_MODE"]` (`tui_gateway/methods_config_set.py:370`)
   after the gate froze it at import. Dead stale-approval branch: `PersistentState.approvals` is never non-None
   (`gateway/slash_commands.py:1394`). `hermes approvals test` omits the runtime self-delete floor.
8. **Approval scan budget does not bound a pass**: fresh budget per detector; a benign 60 KB script spent ~10.6 s in
   detection (part-approval §7.6).
9. **Skills**: a disabled essential skill is listed but unloadable; JSON-string `skills.disabled` matches substrings
   (`skills_tool.py:312`), both reproduced; prompt LRU never saves work (digests every SKILL.md before the lookup,
   `prompt_builder.py:1393-1411`); `required_commands` always `[]`; `skill_view` runs `pm.ensure` per view.
10. **Browser**: per-profile `browser.inactivity_timeout` ignored (frozen at import); cloud-browser dialogs captured with
    no `browser_dialog` to answer (likely; `browser_cdp_tool.py:499`); web_extract "fail closed" branches cannot fire.
11. **MCP**: `cost_unit` edit forces a full reconnect instead of hot swap; `required: true` parsed and ignored; deprecated-
    but-documented keys; `enabled` checked differently in `connectors/mcp.py:309`; PID misattribution under concurrent
    spawn (static guess); import-time side effect `handlers.py:61`.
12. **Spill pin bypass**: read_file is exempt from per-result spill but not from the per-turn budget
    (`results.py:1083-1116`), so a big read can be spilled and re-read.

## 8. Performance

Import / first build (measured; see header for env caveats):
- `import tools.registry` 0.08 s, `tools.toolsets` 0.14 s, **`tools.schemas` 4.0 s best-of-5 on a loaded host, 1669
  modules**; quiet trace 1.39 s. Biggest children (quiet trace): `tools.connectors.mcp` 0.59 s (mcp SDK 0.41, fastapi
  0.13), `terminal_backends.process_registry` 0.18 s, `tools.terminal_tool` 0.15 s. Loaded run adds `tools.results`
  0.26 s, `tools.context` 0.17 s, `tools.skills_guard` 0.085 s (134 regexes compiled at import).
- `tools.schemas` module body also runs `discover_plugins()` (32 plugins; 1.27 s inside the skills index build,
  part-skills §8) and builds `TOOLSET_REQUIREMENTS`.
- First `get_tool_definitions(['hermes-cli'], quiet)` 0.83–1.16 s (check_fn probes on threads + active context-length
  resolution, which may hit `/models`, `deferral.py:970-1012`); memo hit 0.1 ms.
- `import approval.gate` 764 ms (hermes_cli.config 310 ms, 157 regexes 254 ms, reads config at import); first
  `check_all_command_guards("ls -la")` 812 ms (+297 modules; runtime self-delete floor 462 ms). Steady ~10 ms/command.
- Eager at startup though unused: all 38 tool modules incl. `agent.subagents.spawn`, `cron.*`, `persistence.*`, kanban,
  terminal backends local/docker/ssh/modal/managed_modal/device + `requests`, `psutil`; `ProcessRegistry()` built at
  import; execute_code schema reads config at import; browser/vision read config at import; atexit registered by 3 modules.
- Lazy today (keep): modal/daytona/vercel SDKs, fal_client, websockets, PIL, sounddevice/numpy, faster_whisper, playwright (never in-process).

Per turn / per call:
- Skills index 24 ms per turn at 185 skills (10.8 ms at 44) via `stage_skills_index_note`; `sync_skills` 77 ms warm on
  every gateway/TUI start; each `skill_view` re-parses every SKILL.md and does two locked writes to `.usage.json`.
- Terminal: `_get_env_config()` ~30 `_tenv` reads + json per call, called from several planners; a directory scan of
  `cache/terminal-output` per bounded command; two worker threads per foreground command; `processes.json` rewritten in
  full on every spawn/finish/kill; docker check_fn spawns `docker version` (cached 30 s).
- Files: sha256 of the whole file per read for dedup/baseline; remote write = 3 shell spawns; every untruncated
  content search runs `rg` twice; fuzzy chain up to 10 O(lines×window) strategies.
- MCP: full `json.loads` of results up to 2 MB twice per call; 100 ms polling bridge to the loop; `_load_mcp_config`
  (config + dotenv + `discover_plugins`) at 19 call sites; `sys.setswitchinterval(0.0005)` process-wide during discovery.
- Web/browser: DNS resolve per URL (twice for browser routing); each `browser_exec` spawns a fresh Python interpreter.

## 9. Proposed shape

Principle: tools are **data plus a lazily imported handler**. Building tools[] must not import any handler module,
SDK, or plugin; availability is a pure function; the session surface is computed once and pinned.

Core types (frozen dataclasses / Enums):
- `ToolSpec(name, toolset, schema: Mapping, handler_ref: "module:function", availability: AvailabilityRule,
  render: Callable[[schema, SurfaceCtx], schema|None] | None, defer_default: bool, agent_loop: bool,
  max_result_chars, deadline_floor_ref, compat_args, self_checked_args, aliases)`. One spec per tool; toolset membership
  lives ONLY here (removes the 3-place declaration and the browser-cdp/kanban_schedule drift).
- `AvailabilityRule` = conjunction of cheap predicates: config flag, secret present (via secret scope), platform,
  binary/module present (cached per process via `hermes_platform`), never network or subprocess.
- `Toolset(name, tools, includes, platforms, posture, default_off)`; `ToolsetSelection(enabled, disabled)` parsed once
  from config with legacy names folded in at parse time.
- `SurfaceCtx(platform, model_family, available_names, config_view, oneshot, device_bound)`.
- `SessionSurface(visible_defs: tuple[bytes-stable dict], deferred: Catalog, bridge_active, selection_key)` — the
  pinned artifact; mid-session changes produce an append-only delta (one owner, replaces registry generation + tool_snapshot pins).
- Terminal: `TerminalPolicy`, `BackendSpec`, `Capabilities`, `EnvKey`, `ProcessSession(state∈{running, exited(reason)})`.
  Approval: `Finding`, `Floor`, `Presence`, `Request`, `Decision`. MCP: `ServerConfig`, `ServerKey=(home,name)`,
  `ConnState` + transition table. Skills: `SkillMeta`, `SkillRoot`, `Catalog`. File: `FsBackend`, `FileLedger`.

Modules (target lines):
| package | job | target | today |
|---|---|---|---|
| `tools/core/specs.py` | all built-in `ToolSpec`s with schema literals (or `schemas/*.json`) + render fns | 1,600 (schema text dominates) | spread over 38 modules |
| `tools/core/registry.py` | spec table + plugin/MCP overlays per profile, lookup, dispatch by `handler_ref` (import on first call) | 300 | 1,183 |
| `tools/core/toolsets.py` | static table, resolve, selection, platform resolver as tables | 450 | 1,145 |
| `tools/core/surface.py` | build `SessionSurface`: select → availability → render → sanitize → defer → hosted filter; memo by (selection, config version, registry version, profile) | 300 | 405 + 170 rewriters |
| `tools/core/deferral.py` | bridge schemas (byte-identical), BM25 catalog, listing tiers, tool_call validation | 800 | 1,351 |
| `tools/core/calls.py` + `args.py` + `sanitize.py` | call pipeline, coercion/validation, schema sanitizer | 800 | 1,401 |
| `terminal/` (policy, keys, cache, tool, backends/*, process/*, code_exec/) | part-terminal §9 | 12,500 | 26,500 |
| `approval/` (policy, state, pending, ask, gate, messages, detection with one budgeted lexer pass) | part-approval §9 | 6,300 | 11,400 |
| `mcp/` + `connectors/` + `managed_gateway.py` (SDK imported on first connect only) | part-mcp §9 | 7,500 | 22,450 |
| `skills/` core (model, roots, catalog, index, tools_view, tools_manage, commands, sync, usage) | part-skills §9; guard 1,100 and hub 3,000 as lazy packages | 4,300 | 9,200 |
| `tools/file/` + results + memory + todo + delegate surface + desktop GUI | part-filecore §9 | 10,000 | 21,000 |
| browser/web/media/speech/computer_use/utils | part-media §9 | 19,000 | 35,000 |

Total target ≈ 65–70k lines vs ≈134k in scope today (≈ −50%), excluding `session_rules/` (other survey). Expected
startup: tools[] build should import only `tools/core/*` + config (~tens of ms) instead of 1.4–4 s; MCP, approval
regexes, skills guard, terminal backends, browser, speech load on first use.

Contracts that constrain the shape:
- Byte-identical stock schemas and prompt tiers for all 9 surfaces (`tests/fixtures/prompt_surface/`), including the
  per-session renders (terminal file-tool hint, execute_code stub list, browser_exec/vault/cdp hints, delegate_task
  trimming, patch V4A variant, skill_manage desc-limit override, discord dynamic schemas). Extend the snapshot to every
  registered tool and to wire key order before rewriting, so drift is caught.
- Bridge names, argument shapes, limits (7 queries / 10 names), error strings, deferral default list and tiers.
- Tool names, legacy aliases, toolset names (static + `mcp-<server>` + aliases + `all`/`*`), platform resolution
  semantics (saved lists, default-off, known-*, `agent.disabled_toolsets` last, `no_mcp`), `HERMES_KANBAN_TASK`.
- Result envelope, spill block text, file-tool result key order, BLOCKED/refusal wording, exit codes.
- On-disk formats (§2.6), docker labels and env key grammar, allowlist pattern-key strings, MCP token files, skill manifests.
- Plugin API (`ctx.register_tool(name, toolset, schema, handler, check_fn, requires_env, is_async, description, emoji,
  override, default_platforms)`, `hermes_cli/plugins_context.py:302`), `plugin_api.json` names. Old-path shims only if
  in-place update of a running pre-rewrite process must keep working (decision for the lead).
- Prompt-cache invariant: no mid-session change to existing tools[] entries; decide whether MCP/connector additions may
  append (today) or defer to the next session (ACP behaviour).
