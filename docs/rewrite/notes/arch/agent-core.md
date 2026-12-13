# agent-core: architecture survey (baseline 770108ef16)

Scope: `run_agent.py` 1627, `agent/` 532 py files / 182,859 lines, `model_tools.py` 20, `toolsets.py` 34,
`toolset_distributions.py` 106, `providers/` 2,197, `hermes_agent/` 700. Paths are relative to
`/home/dev/workspaces/_refs/hermes-baseline`. Abbreviations: `cc` = `agent/context_compressor.py`,
`cc2` = `agent/conversation_compression.py`, `cl` = `agent/conversation_loop.py`, `aux` = `agent/auxiliary_client.py`.
Method: six parallel slice surveys (turn loop, prompt/tools, compression, model calling, credentials/redaction,
delegation/memory/long tail), each claim carrying a pointer. I re-checked the load-bearing ones myself. Anything
not proven is marked *guess*.

## 1. Purpose

- Runs one conversation turn for every Hermes surface (CLI, TUI, desktop, gateway, ACP, cron, subagents): it builds the system prompt and the tool list, calls the model, runs tools, and loops until a final answer.
- Keeps long sessions alive: context compression, retries, credential rotation and provider fallback.
- Holds the prompt-cache prefix byte-stable within a conversation, to keep the cost down.
- Persists every message to the session DB, redacts secrets, takes file checkpoints, and delegates to child agents.
- Runs side LLM tasks (titles, summaries, vision, review, curator) through the auxiliary client.

## 2. User-facing contracts (must stay 1-to-1)

**Entry points and the Python API**
- `hermes-agent` console script → `agent.legacy_cli:main` (`pyproject.toml:611`). Flags: `prompt…`, `--query/-q`, `--model`, `--api-key`, `--base-url`, `--max-turns` (default 10), `--enabled-toolsets`, `--disabled-toolsets`,
  `--list-tools`, `--save-trajectories`, `--save-sample`, `--verbose`, `--log-prefix-chars`, `--version`. Each has an underscore alias (`agent/legacy_cli.py:36-55`). `python run_agent.py` routes through the same parser.
- `from run_agent import AIAgent` is a documented library API (`apps/docs/content/en/guides/python-library.md:36-297`).
  - Constructor: about 90 keyword parameters (`run_agent.py:238-283`). `tool_delay` is accepted, ignored, and raises a DeprecationWarning (`:289`).
  - Methods: `chat(message, stream_callback)` (`agent/turn_facade.py:249`; documented, no non-test caller in tree) and `run_conversation(user_message, system_message, conversation_history, task_id, stream_callback,
    persist_user_*, moa_config, turn_author, relay_metadata, title_user_message, prelude)` (`turn_facade.py:41-52`; 30+ callers in gateway, tui_gateway, acp_adapter, cli, cron, subagents, review).
  - Control and lifecycle: `interrupt`/`hard_interrupt`/`clear_interrupt`/`steer`/`redirect`/`withdraw_steer` (`agent/interrupt_control.py:218-479`), `switch_model` (`run_agent.py:501`), `reset_session_state` (405),
    `get_activity_summary` (895), `shutdown_memory_provider`/`commit_memory_session` (911/925), `release_clients`/`close` (965/984).
- **24 callbacks**, the host-to-core contract (`agent/agent_init_params.py:23-32`):

  | Group | Callbacks |
  |---|---|
  | Tools | tool_progress, tool_start, tool_complete, tool_gen, tool_result_metadata (TUI only) |
  | Model output | thinking, reasoning, stream_delta, interim_assistant |
  | Turn status | step, status, notice, notice_clear, event (gateway only), reaction |
  | Interaction | clarify, connection |
  | Desktop only | read_terminal, read_preview, drive_preview, read_window_below, tour, theme, setup_beat |

  `stream_delta_callback(None)` marks the end of a block (`turn_tool_round.py:171`).
- **Result dict**: about 30 keys (`agent/turn_finalizer.py:839-872`). The epilogue adds `user_intervened`, the turn boundary and the tool tally (`cl:1877-1880`). Hosts read `final_response`, `messages`, `completed`, `api_calls`,
  `interrupted`, and so on. 15 other sites build partial result dicts by hand (`rg -c '"final_response":'`).

**Config keys** (defaults in `hermes_cli/config_defaults.py`)
- Model routing:
  - `model` (string or dict: `default|model, provider, base_url, api_key, api_mode, auth_mode, openai_runtime, entra, default_headers, extra_headers`; `hermes_cli/runtime_provider.py:594-619`)
  - `providers.<name>.*` (including `enabled`, `api_key`, `key_env|api_key_env`, `key_cmd`), `custom_providers`
  - `fallback_providers` and legacy `fallback_model` (`hermes_cli/fallback_config.py:208-225`), `fallback.min_switch_reset_seconds` (`:28`), `credential_pool_strategies.<p>` with values fill_first,
    round_robin, random, least_used (`:29`; `agent/credential_pool.py:120-129`)
  - `agent.reasoning_effort` (`:268`), `agent.service_tier`, `fast_auto_seconds` (`:145`),
    `openrouter.{response_cache,response_cache_ttl,min_coding_score}` (`:696`), `nous.anthropic_wire` (`:2632`), `models_dev.url`, `moa.presets.*` (`:1367`)
- Auxiliary tasks: `auxiliary.<task>.{provider, model, base_url, api_key, api_mode, key_env, api_key_env, reasoning_effort, timeout, no_progress_timeout, extra_body, fallback_chain, max_concurrency}`, plus globals
  `transient_retries, free_only, openrouter_model, stream_only_base_urls` (`:725-800`). Task names: vision, compression, approval, review, mcp, title_generation, memory_query_rewrite, tts_audio_tags, voice_chat,
  triage_specifier, kanban_decomposer, profile_describer, goal_judge, group_router, curator, monitor, background_review, moa_reference, moa_aggregator, and plugin tasks (`agent/auxiliary_task_config.py:45-80`).
- Prompt:
  - `context_file_max_chars`, `context_file_read_timeout`
  - `agent.{environment_hint, tool_use_enforcement, execution_guidance, stall_guards, task_completion_guidance, parallel_tool_call_guidance, environment_probe, bot_mode_protocol, coding_context, coding_instructions, disabled_toolsets}`
  - `platform_hints.<p>.{append,replace}`, `platforms.telegram.extra.rich_messages`, `platform_toolsets`
  - `skills.{auto_load, disabled, platform_disabled, external_dirs, create_dir, trusted_project_dirs, index_desc_limit, template_vars, inline_shell, inline_shell_timeout, creation_nudge_interval}`
  - `prompt_caching.{cache_ttl: auto|5m|1h|off, route_ttl_ceilings}` (`:689`)
- Compression: `compression.*`, 35 keys (`:564-662`, parsed at `agent/agent_init.py:1330-1409`):
  - `enabled, checkpoint_required, progress_notices, abort_on_summary_failure`
  - Thresholds: `threshold, threshold_tokens, model_thresholds, target_ratio`
  - Tail and head: `tail_mode, protect_last_n, protect_first_n, min_tail_user_messages, max_attempts`
  - `proactive_prune_*` ×3, `micro_compact*` ×3, `hygiene_*` ×5
  - Deadlines and modes: `context_timeout_seconds, context_total_ceiling_seconds, in_place, idle_compact_after_seconds, prepare_ahead`
  - Codex: `codex_gpt55_autoraise[_notice], codex_app_server_auto, codex_responses_native, codex_responses_compact_threshold`
  - Also `context.engine` (`:1249`).
- Delegation: `delegation.*` (`:1276-1343`):
  - Routing: `backend(s), model, provider, fallback_providers, base_url, api_key, api_mode, request_overrides, reasoning_effort`
  - Child limits: `compression_threshold_tokens, inherit_mcp_toolsets, max_iterations, max_summary_chars, child_timeout_seconds`
  - Concurrency and depth: `max_concurrent_children, prefix_stagger_seconds, independent_completions, gateway_mode, max_spawn_depth, orchestrator_enabled, oneshot_max_children`
  - Behaviour: `subagent_auto_approve, surface_child_process_notifications`
  - Resume: `resumable_ttl_hours, max_resumable, auto_resume, auto_resume_deadline_minutes`
  - Undocumented and missing from the defaults: `worktree_isolation` (`agent/subagents/config.py:162`).
- Other sections:
  - `checkpoints.{enabled, max_snapshots, max_total_size_mb, max_file_size_mb, auto_prune, retention_days, min_interval_hours}` (`:483-504`)
  - `memory.{memory_char_limit, user_char_limit, provider, write_approval, nudge_interval}` (`:1267-1273`)
  - `curator.*` (`:1445`), `lsp.*` (`:2329`), `monitoring.*` (`:2023`), `display.pet`
  - `security.{redact_secrets, redact_phone_numbers}` (`:1717`), `auth.{adopt_external_logins, codex_login_flow}` (`:1702`)
  - `secrets.{sources, bitwarden.*, onepassword.*, command.command}` (`:2408-2448`), `vault.*` (`:2394`), `proxy.*` (`:2537`)

**Env vars**
- Provider keys: about 46 (the `PROVIDER_REGISTRY` rows at `hermes_cli/auth.py:178-240` plus each `plugins/model-providers/*` `env_vars`), with numbered siblings `<VAR>_2…` (`credential_pool.py:2638`).
- Base-URL overrides: each provider's `*_BASE_URL`, plus `OPENAI_BASE_URL`, `CUSTOM_BASE_URL`, `HERMES_CODEX_BASE_URL`, `HERMES_XAI_BASE_URL`, `NOUS_INFERENCE_BASE_URL`.
- Behaviour vars (some of these break the "`.env` is secrets only" rule, yet users may already set them): `HERMES_INFERENCE_PROVIDER` (`runtime_provider.py:633`), `HERMES_OPENROUTER_CACHE[_TTL]`, `HERMES_REDACT_SECRETS`,
  `HERMES_API_CALL_STALE_TIMEOUT`, `HERMES_CODEX_TTFB_STRICT`, `HERMES_NOUS_MIN_KEY_TTL_SECONDS`, `HERMES_ENVIRONMENT_HINT`, `HERMES_LANGUAGE`, `HERMES_IGNORE_RULES`, `HERMES_KANBAN_*` (9 names),
  `CLAUDE_CONFIG_DIR`, `BWS_ACCESS_TOKEN`, `OP_SERVICE_ACCOUNT_TOKEN`. Agent-core reads 32 distinct `HERMES_*` names directly (`rg os.environ.get|getenv`).

**Files on disk** (all under `get_hermes_home()` unless noted)
- `auth.json`, mode 0600: keys `version=1, providers.<id>, active_provider, credential_pool.<key>[], suppressed_sources, updated_at` (`hermes_cli/auth.py:481-788`). Rows from borrowed sources store only a `secret_fingerprint`
  (`agent/credential_persistence.py:16-22`). Its lock is `auth.lock`.
- External credential files, read and refreshed:
  - `.anthropic_oauth.json`
  - `~/.claude/.credentials.json` and the macOS Keychain item "Claude Code-credentials" (`anthropic_credentials.py:49,369`), plus a `.hermes-spent-rotations.json` sidecar
  - `~/.codex/auth.json`, `<root>/shared/nous_auth.json`
- Inputs to the prompt: `SOUL.md`; project context files, first match wins: `.hermes.md`/`HERMES.md` (walking up to the git root), then `AGENTS.override.md|AGENTS.md|agents.md`, then `CLAUDE.md|claude.md`, then `.cursorrules` and
  `.cursor/rules/*.mdc` (`agent/prompt_builder.py:1617-1806`). Caches: `.skills_prompt_snapshot.json`, `cache/prompt_cache_routes.json`.
- Memory: `memories/MEMORY.md` and `USER.md`, entries separated by `"\n§\n"`, each with a `.lock` sidecar (`tools/memory_tool_store.py:25,262`).
- Checkpoints: `checkpoints/store/` is a shared shadow git dir (`refs/hermes/<hash16>`, `indexes/`,
  `projects/<hash16>.json`, `.last_prune`, `legacy-<ts>/`) with lock `.checkpoints.lock` (`agent/checkpoints/manager.py:13-39`, `pruning.py:18`).
- Delegation: `cache/delegation/live/<id>/task-<n>.log` and summary spill files; `<repo>/.worktrees/subagent-<id>` on branch `hermes-subagent/<id>`.
- Secrets and vault: `bws_cache.json`, `op_cache.json`, `vault/vault.json.enc`, `vault.key|vault.keyref`.
- Skills (curator): `skills/.archive`, `.curator_state`, `.curator_backups/<iso>/skills.tar.gz`.

**SQLite (`state.db`)**
- `sessions`:
  - `system_prompt`: the exact prompt bytes (`persistence/sqlite/_schema_ddl.py:205`)
  - `tool_names`: the tool pin `{"version": sha, "tools": [defs]}` (`agent/tool_snapshot.py:218`)
  - `model_config`: refresh epoch and prune rearm state
  - `parent_session_id`, `end_reason='compression'` (lineage)
  - six `compression_*` breaker columns (`_schema_ddl.py:239-244`)
- `messages.{active, compacted, _compressed_summary}` (`:280-282`).
- Tables: `compression_locks` (`:434`), `async_delegations` (`:448`), `resumable_subagents` (`:482`), `worker_executions`, `worker_receipts` (`:348,362`).

**Tools and wire**
- `delegate_task` schema (`tools/delegate_task_tool.py:122-206`). `maxItems` and `group` are rewritten from config on every build. A one-shot variant drops `action`, `subagent_id`, `message`, `group`.
- `memory` schema (`tools/memory_tool.py:376-441`).
- Tool order is first-build alphabetical, then append-only (`tools/registry.py:960`, `tool_snapshot.py:359-438`).
- 49 toolset names and the `hermes-<platform>` bundles live in `tools/toolsets.py`, which that subsystem owns. `toolset_distributions.DISTRIBUTIONS` is used by `batch_runner.py`.
- HTTP headers services depend on:
  - OpenRouter: `HTTP-Referer: https://hermes-agent.nousresearch.com`, `X-Title: Hermes Agent`, `X-OpenRouter-Categories`, `X-OpenRouter-Cache[-TTL]` (`aux:876-924`)
  - Codex: `User-Agent: HermesAgent/<v>`, `originator`, `ChatGPT-Account-ID` (`agent/codex_headers.py:38-70`)
  - Others: `anthropic-beta`, Kimi `User-Agent: claude-code/0.1.0` (`agent_init.py:939`), NVIDIA `X-BILLING-INVOKE-ORIGIN`
- Cache markers: at most 4 `cache_control` breakpoints, in layout A (default) or layout B (native Anthropic only) (`agent/prompt_caching.py:471-540`).

**Byte contracts** (persisted strings and the prompt snapshot)
- The stock prompt plus `tools[]` for 9 surfaces must match `tests/fixtures/prompt_surface/` byte for byte (`tests/ci/test_prompt_surface.py:42-52`).
- Section order: stable tier, then context tier, then volatile tier (`agent/system_prompt.py:774-849`).
- Markers code parses back: `# Hermes runtime environment` … `<!-- End Hermes runtime environment -->`,
  `Conversation started:`, `Model:`/`Provider:`/`Session ID:`/`Platform:`, `<available_skills>`, the plugin section frame (`system_prompt.py:35`), `- Root:`.
- Compression text: `SUMMARY_PREFIX`, `LEGACY_SUMMARY_PREFIX "[CONTEXT SUMMARY]:"`, `_SUMMARY_END_MARKER` (`session_rules/turns.py:349-465`), `_COMPRESSION_NOTE` (`cc:4771`), `COMPRESSION_CONTINUATION_USER_CONTENT`.
- `_TOOL_CALL_ARGUMENTS_CORRUPTION_MARKER` (`run_agent.py:223`).

**Slash commands and CLI backed here** (`hermes_cli/commands.py`)
- Slash: `/compress|/compact [here [N] | focus <topic> | --preview|--dry-run]` (118), `/context` (171), `/rollback [n|hash] [--all]` (120), `/undo` (106), `/btw` (140), `/agents|/tasks` (142), `/refine` (157),
  `/review` (159), `/memory pending|approve|reject|approval` (258), `/moa` (167), `/curator` (279), `/usage` (309), `/billing` (313), `/insights` (315), `/pet` (263), `/journey` (145), `/skills … --now`, `/delegation <b> --now`.
- CLI: `hermes checkpoints|auth|secrets|vault|curator|sessions refresh-prompts`.

**Events, hooks and plugin API**
- `hermes.compaction` v1 events with closed trigger enums (`agent/compaction_events.py:27-60`).
- Hooks: `post_compaction` (`hermes_cli/plugins.py:216`), `pre_llm_call` veto, `ContextEngine` ABC (`agent/context_engine.py:60`), `MemoryProvider` ABC (`agent/memory_provider.py:84-274`), `on_pre_compress`.
- Registration: `register_transport` (`agent/transports/__init__.py:21`), `register_auxiliary_task`, `ctx.register_redaction_patterns` (`agent/redact.py:1921`), `PluginContext.subagent_lifecycle`,
  `ctx.side_question`/`fork_session`, `ProviderProfile` (`providers/base.py:176`).
- Published names are in `hermes_cli/data/plugin_api.json`.
- Status-bar cache clock `● live 4m` and the keep-alive spend line in `/usage` (`apps/docs/.../configuration.mdx:1614`).
- User-visible strings: compaction progress and warnings (`cc2:82-146`), fallback notice
  (`chat_completion_helpers.py:2004`), auth fallback (`turn_recovery.py:1927`), credential pool ingest and DEAD warnings (`credential_pool.py:2606,2129`).

## 3. Module map

Measured totals by concern (`wc -l`; groups overlap slightly):

| Concern | Lines | Files | Main modules (lines) | Owns |
|---|---|---|---|---|
| Facade and init | 6.0k | 12 | run_agent 1627, agent_init 2174 (+7 siblings 626), lazy_forward 29, legacy_cli 94 | `AIAgent`: 14 mixins (`run_agent.py:216-220`), 27 `_forward` methods, about 380 agent attributes |
| Turn loop | 23.6k | 56 | cl 1986, turn_recovery 1979, tool_executor 1996, turn_context 1630, turn_truncation 844, tool_guardrails 820 | Phases, retry, recovery, tool execution |
| Runtime grab-bag | 11.8k | 27 | agent_runtime_helpers 3209 (101 defs), client_lifecycle 1283, message_sanitization 1129, session_persistence 615, runtime_session_* 944 | Clients, sanitizers, persistence cursor |
| Model calling | 29.3k | 76 | chat_completion_helpers 3918, model_metadata 2581, error_classifier 2000, bedrock_adapter 1774, codex_runtime 1530, codex_responses_adapter 1463, transports/ 3764 | Routing, adapters, streaming, failover |
| Auxiliary client | 10.6k | 25 | aux 8143 plus 23 single-importer siblings | A second, complete model stack for side tasks |
| Relay and MoA | 4.5k | 8 | moa_loop 1628, relay_runtime 1440, relay_llm 963 | NeMo Relay wrapper; `/moa` |
| Prompt and cache | 13.2k | 33 | prompt_builder 1806, system_prompt 919, prompt_cache_lifecycle/ 1973, prompt_cache_clock 904, skill_commands 1074, tool_snapshot 495 | System prompt, tool pin, cache markers, warmer |
| Compression | 18.4k | 38 | cc 5099 (+11 siblings 1.8k), cc2 4165 (+12 siblings 2.3k), micro/native/prepared/relay compaction 1.7k | Engine, orchestration, variants |
| Credentials and secrets | 13.3k | 38 | credential_pool 2856, anthropic_credentials 1023, secret_sources/ 1594, vault_* 2.8k, iron_proxy 966 | Pool, OAuth refresh, secret sources, vault |
| Redaction and safety | 5.3k | 25 | redact 1996 (+18 `redact_*` 2.0k), redaction/ 515, file_safety 731 | Pattern engine, stream engines |
| Delegation | 12.5k | 34 | subagents/ 9489, side_question* 670, plugin_session_fork 614, managed_worker 599 | `delegate_task`, background, resume |
| Memory, review, curator | 6.7k | 16 | background_review 1503, curator 1220, memory_manager 994 | Memory provider, post-turn review |
| Checkpoints | 3.0k | 7 | checkpoints/manager 1877 | Shadow-git snapshots |
| Long tail that belongs elsewhere | ~25k | ~90 | lsp/ 4466, pet/ 2141, monitoring/ 1581, display 1349, credits/billing/account_usage 3.1k, title_generator 980, shell_hooks 863, registries/providers 2.6k, onboarding 988, verify 632 | UI, tool backends, billing, hooks |
| `providers/` | 2.2k | 3 | `__init__` 1054, base 835 | `ProviderProfile` ABC and registry (46 plugin profiles live in `plugins/model-providers`) |
| Compat | 3.3k | 75 | hermes_agent/compat 700 plus 69 generated shims tree-wide; model_tools.py and toolsets.py are shims | Old module names for pre-update processes and pinned plugins |

**Dependency direction: there is none.**
- `agent/` is a library of 770 free functions whose first parameter is `agent` (`rg -c '^\s*def \w+\(\s*agent\b'`). They read and write 978 distinct `agent.<attr>` names, 1,426 of them through `getattr(agent|self, "...")`.
- 13 agent modules import `run_agent` back through `_ra()` so that test patches on `run_agent.*` still intercept. 73 calls, 49 of them only for `_ra().logger` (`cl:473`, `chat_completion_helpers.py:99`, `tool_executor.py:261`).
- The engine late-imports orchestration 12 times (cc:433…5036); orchestration imports the engine 35 times.
- `agent.*` is imported by 289 hermes_cli files, 152 gateway files, 86 tools files and 74 plugins files. `tools` imports `agent.subagents.spawn` while `agent.subagents.batch` imports `tools.delegate_task_tool` (`batch.py:546`).

**Entry points**
- `AIAgent.__init__` → `agent_init.init_agent`.
- `AIAgent.run_conversation` (`turn_facade.py:41`) → `cl.run_conversation` (`cl:1812`) → `_run_conversation_turn` (`cl:1649`).
- `agent.legacy_cli:main`.
- Aux: `call_llm` / `resolve_provider_client` in aux, which the main agent also uses (`agent_init.py:756`).

**Hot startup path**
- `import run_agent` runs `hermes_bootstrap` and `_early_recovery` (`run_agent.py:9-23`), then loads `.env` at import (`:96-102`).
- It then imports `tools.schemas` (`:104`). That registers every tool and runs plugin discovery, which pulls in the MCP SDK, uvicorn, fastapi, click and `gateway.platforms.base`.
- It also imports 14 mixin modules, `agent.lsp.*` and `agent.display`.

## 4. State and lifecycles

**State inventory**

| State | Where | Owner | Other writers | Lifecycle |
|---|---|---|---|---|
| About 380 `AIAgent` attributes | memory | `agent_init._set_defaults` (`agent_init.py:419-556`) | any of 770 free functions | agent lifetime; 21 reset per turn (`turn_context.py:678-694`) plus ad-hoc resets (`cl:1683-1741`) |
| `_LoopState`, 50 fields | memory | `cl:1463-1543` | 27 Verdict classes copied back by reflection (`cl:1559-1577`) | one turn |
| `TurnRetryState`, about 30 bools | memory | `turn_retry_state.py:10-62` | restart flags set in 6 files | one iteration (`cl:1771`) |
| `messages` list | memory plus `messages` table | loop | compression replaces it; 9 repair sites mutate it | session; persisted per step (`session_persistence.py:558-588`) |
| `_cached_system_prompt` | memory plus `sessions.system_prompt` | `system_prompt.build_system_prompt` | `/model` (TUI), refresh epoch, compression, `/undo` | session; rebuilt only at compression or an explicit trigger |
| Tool pin | `sessions.tool_names` plus a 4096-entry process LRU | `tool_snapshot.py` | MCP refresh, plugin enable, `/reload mcp` | session; append-only |
| Compression engine state, about 95 attributes | memory, 6 session columns, `model_config` | `ContextCompressor` | orchestrator snapshots and restores 35 fields per attempt (`cc2:184-197`) | session |
| `compression_locks` row | SQLite | `cc2:2608` | gateway hygiene, `session.mutate` | per attempt, with lease refresh |
| Credential pool | `auth.json` plus a pool object | `CredentialPool` | 22 files write `auth.json`; the Photon plugin writes without the lock (`plugins/platforms/photon/auth.py:127`) | process; re-read on cooldown checks |
| Fallback state (`_fallback_chain/_index/_activated`, `_rate_limited_until`, `_primary_runtime`) | memory | `chat_completion_helpers.try_activate_fallback` | `restore_primary_runtime` | turn-scoped; primary retried every turn |
| Aux client cache (64-entry LRU), unhealthy-provider TTL, runtime main | module globals | aux | — | process |
| Subagent state | memory registry, `async_delegations`, `resumable_subagents`, plugin `SubagentState` | `agent/subagents/*` | gateway auto_resume tick | five vocabularies (below) |
| Memory snapshot | memory, frozen at load | `tools/memory_tool_store.py:178` | tool writes go to disk only | session |
| Checkpoint store | shadow git | `CheckpointManager` | gateway prune sweep, `hermes checkpoints` | persistent; pruned |
| Prompt cache clock and warmer | memory, `prompt_cache_routes.json` | `prompt_cache_lifecycle/` | gateway and TUI reapers poll `claim_edge` every 30 s | per session; timers |
| Redaction switch | module global `_REDACT_ENABLED` | `redact.py:76` (import time) | per-profile override (`:88-130`) | process |

**State machines**

**SM1, turn loop** (`cl:1649-1809`). Phases:

| Phase | Owner |
|---|---|
| Admit (durable lease) | `turn_facade_lease` |
| Prologue: persist user row, restore or build prompt, preflight compression | `turn_context.py:1224` |
| No-loop paths: `pre_llm_call` veto, codex_app_server | `cl:1620` |
| Prelude | `turn_scripted_prelude` |
| IterationStart: interrupt → break; budget → break | `turn_iteration_prep.py:354-417` |
| Prepare | `turn_iteration_prep.py:144` |
| Assemble | `turn_request_assembly.py:133` |
| PreflightGate (compression → continue) | |
| AttemptLoop | `cl:1580` |
| RestartArbiter | `turn_iteration_prep.py:442` |
| Intake | |
| ToolRound or TextFinish (stop gates, empty-response nudges) | |
| Finalize | `turn_finalizer.py:667` |
| Export, Release | |

- Outcomes are `fallthrough|continue|break|return`.
- Arbiter priority: redirect > interrupted > compressed > rebuilt (fallback) > length continuation > retries exhausted.

**SM2, attempt** (`turn_api_error.py:54`). `recover_before_classification` → classify (33 `FailoverReason`,
`error_classifier.py:37-73`) → `recover_after_classification` (refresh, rotate, format repair) → `retry_count++` →
`route_classified_error` (fallback) → `recover_from_overflow` (compress and restart) → `settle_unrecovered_error`
(backoff, or return).

**SM3, provider failover**

| From | Event | To | Where |
|---|---|---|---|
| PRIMARY | rate-limit/billing, or timeout/overload after 2 retries, and the pool can't recover | FALLBACK[i] | `turn_recovery.py:1903` |
| PRIMARY | auth with `should_fallback`, once per turn | FALLBACK[i] | `turn_recovery.py:1920` |
| FALLBACK[i] | chain walk | FALLBACK[i+1] or EXHAUSTED (5 s cooldown) | `fallback_cooldown.py` |
| FALLBACK | next turn, gated by `_rate_limited_until`, entitlement and pool reset | PRIMARY | `agent_runtime_helpers.py:947-1010` |

There are four separate chain walkers (§5).

**SM4, compression guard** (`cc` and `cc2`):

| State | Enter | Exit |
|---|---|---|
| IDLE | — | `tokens >= threshold` |
| DEFER_USAGE | commit | next real usage reading (`cc:2780`) |
| COOLDOWN (durable) | summary failure: 600 s, or 60/300/900 s on timeouts | lapse; `force` clears it |
| STRUCTURAL_BACKOFF | nothing compressible | 300 s, or the transcript grew |
| TRIPPED | 2 ineffective passes | 300 s recovery probe (`cc:2901-2985`) |
| LEASED → COMMITTING (cannot be cancelled once committing) | fence (`cc2:517`) | commit |
| VERIFYING | commit | next real usage |
| Prepared pass | pending → prepared → spliced, discarded or failed (60 s backoff) | `prepared_compaction.py:56-140` |

The guard is evaluated three times per automatic attempt (`cc:2880`, `cc2:3959`, `cc2:4026`).

**SM5, credential entry**: OK → COOLING (`exhausted`) → OK lazily on `select`; OK → DEAD (terminal auth) → pruned
after 24 h for `manual:*`; a transient REFRESHING state; a per-model cooldown that does not change the row; a cross-process
reset when `status_cleared_at > last_status_at` (`credential_pool.py:1145-2141`, `credential_pool_errors.py:121`).
Bench length: provider `reset_at`, else 401 = 5 min, transient = 30 s/2 min/5 min, quota = 1 h, a sole credential
capped at 60 s.

**SM6, subagent**: five vocabularies.

| Vocabulary | Values | Where |
|---|---|---|
| Live registry | running → stopping → resumable | `registry.py:86` |
| Background unit | running, stalling, finalizing; delivery pending → claimed → delivered | `background.py:105` |
| Result entry status | completed, interrupted, failed, timeout, error | `child_run.py:706` |
| Durable record (CAS) | running, claimed, resumable, completed, stopped, superseded, expired | `persistence/authority/subagents.py:51` |
| Plugin `SubagentState` | PENDING … UNKNOWN | `subagent_lifecycle.py:36` |

**SM7, prompt cache TTL tier**: `auto` gives human chats 5m, upgrading to 1h after the first 5m expiry; machine
sources get 5m (`prompt_caching.py:151-206`, `lifecycle/tier.py`). The warmer sends at most 3 keep-alives per user
message at 5/6 of the TTL and stops at the first miss.

**SM8, prompt and tool snapshot**: BUILT (first turn) → PERSISTED → RESTORED, if `_stored_prompt_matches_runtime`
passes on model, provider, session id, cwd and device parsed from the text (`cl:976-1006`) → REBUILT on compression
or an explicit trigger (§7 of `agent-core-parts` notes; list in §6 below).

**Implicit invariants (enforced in many places or none)**
- **I1.** Every assistant `tool_call` has exactly one tool result, ids unique, roles alternate. This is repaired in 9+ places: `message_sanitization.close_interrupted_tool_sequence` (5 callers), `tool_executor._append_skipped_tool_results`,
  `turn_loop_errors.py:129`, `turn_tool_round.py:125`, `agent_runtime_helpers.sanitize_api_messages`, `anthropic_message_convert._strip_orphaned_tool_blocks:493`, `cc._sanitize_tool_pairs:4099`,
  `session_rules/turns.repair_message_sequence` (per iteration, at DB load, after compression), and `uniquify_tool_call_ids` ×4. No single owner.
- **I2.** The cached prefix (tools[] then system) is byte-stable between compressions. This is guarded by restoring stored bytes, by the append-only tool merge, by freezing check_fn flaps, and by sending skill and surface changes
  as per-turn notes (`skills_index_delta.py`). Nothing checks it at send time; only the snapshot test and observability `divergence.py` watch it.
- **I3.** The assistant row with `tool_calls` is persisted before any tool runs (`turn_tool_round.py:139-162`). Each tool result is flushed before the UI sees it (`tool_executor.py:207`).
- **I4.** One compaction per session at a time across processes: the `compression_locks` row plus an in-process fence. The gateway's `session_mutation_compress.py:86` builds its own compressor outside the orchestrator.
- **I5.** A single-use OAuth refresh token is POSTed once per generation across processes and profiles. This rests on 4 lock layers (`credential_pool_selection.py:91-127`).
- **I6.** Code that runs off-turn binds the profile scope. The credential pool re-resolves `get_hermes_home()` on
  every persist and stores no home of its own. It is correct only if every thread propagates context (`hermes_cli/auth.py:481`). Latent; no instance found.
- **I7.** Redaction is applied before text leaves for the model, the DB, a chat platform or a log. There is no choke point: 115 `redact_sensitive_text(` calls in 87 files, and MCP, web and plugin tool results go unredacted (probe:
  `make_tool_result_message('mcp_…','ghp_… sk-proj-…')` returned both keys raw).

## 5. Bloat map (ranked by lines saved; estimates are judgement unless marked measured)

| # | Item | Evidence | Saved |
|---|---|---|---|
| 1 | **Long tail that is not agent-core** (moves, does not vanish): lsp 4.5k, billing/credits/account_usage 3.1k, pet 2.1k, monitoring 1.6k, display 1.3k, registries/providers 2.6k, title_generator 1.0k, shell_hooks/webhooks 1.2k, onboarding 1.0k, verify 0.6k, learning_graph 0.9k, insights/trace/trajectory 0.9k, completion_notices 0.7k, managed_worker 0.6k, vault_login_classifier 0.6k, iron_proxy 1.0k | importers are hermes_cli, gateway or tools only (slice 6 table) | ~25k out of core |
| 2 | **The auxiliary client is a second model stack**: its own resolver (`aux:2232-3020`, `4611-5245`), SDK adapters (`1087-1873`), credential refreshers (twin of `client_lifecycle.py:663-1022`), pool recovery, 2 fallback walkers (`4130-4274`), recovery ladder (`7272-7760`), stream accumulator (`6714-7106`), client cache. 23 siblings each with one importer. 10 commits titled parity/mirror/drift fixes (e.g. 6ba3ead61c) | slice 4 §3 | ~6.5k |
| 3 | **Turn-loop plumbing from a mechanical extraction**: `_LoopState` plus `_run_phase` reflection plus 27 Verdict classes (commit 0530252384 moved a 3,877-line body and kept the `_ra()` patch surface); 14 mixins; 49 forwarders; `agent_runtime_helpers` grab-bag; 221 defensive getattr calls on the agent's own attributes | `cl:1463-1577`, `run_agent.py:216` | ~8–10k of 33.6k |
| 4 | **Compression tangle**: attempt snapshot, generation and fence for a shared mutable engine (~450, `cc2:184-652`); retry ladders ×3 (~450 → 120); tail anchor enforced twice (~400, `cc:4200-4500` vs `conversation_compression_reply_anchor.py`); legacy rotation write path (~350); telemetry from 4 modules (~1,000); would-grow guard ×3; 7 is-real-user predicates; constants duplicated from `session_rules/turns.py` (~65); ~1,900 comment lines | slice 3 §6 | ~4k (18.4k → 2.4k target) |
| 5 | **Delegation**: `background.py` delivery protocol (1,425), resumable + auto_resume + continuation 1,641 for an opt-in feature, five state vocabularies, three stores, three thread pools, delegation backend registry with one 38-line in-tree backend | slice 6 §1, §7 | ~10k (13.3k → 2.5k) |
| 6 | **Seven provider tables**: `ProviderProfile` (46), `PROVIDER_REGISTRY` rows (34 → 75), `HERMES_OVERLAYS` (40), models.dev, transport registry, two host→api_mode tables that disagree (`runtime_provider.py:130` vs `hermes_cli/providers.py:428`), aux branches; five alias tables that disagree (`qwen` → `qwen-oauth` vs `alibaba`); attribution header literal ×7; host→headers ×3 | slice 4 §1, §5 | ~1.2k here plus ~4k in hermes_cli |
| 7 | **Prompt text round-tripping**: only the finished string is persisted, so code re-parses identity lines, plugin frames, the workspace block and the skills index, and `reconstruct_static_prefix` rebuilds the whole prompt to recover one tier (`system_prompt.py:873-899`). Tool pin machinery ~400 of `tool_snapshot.py` 495 | slice 2 §6 | ~1k |
| 8 | **OAuth grant stored 2–3 times** (`providers.<id>.tokens`, pool row, external file) with two-way sync: seeding ~215 (`credential_pool.py:2354-2570`), sync ~235 (`:1210-1445`), merge ~160 (`auth.py:952-1113`); one-time heal that runs every load (~300, `auth_oauth_grants.py:550`); legacy format paths ~450 | slice 5 §1, §5 | ~1.3k |
| 9 | **Prompt-cache warmer, route learning, edge compaction, divergence telemetry**: an optional cost optimisation, ~2.5k of 3.1k (the status-bar clock needs ~300) | `prompt_cache_lifecycle/__init__.py:1-60` | ~2.5k if demoted to a plugin |
| 10 | **Compat**: `hermes_agent/compat` (700) plus 69 generated shims (2,574 measured) plus `model_tools.py` ("Nothing in this repository imports it", `model_tools.py:1-8`) plus `toolsets.py` plus `interrupt_compat` 68, `stream_single_writer` 38, `ToolCall` property shims ~25, `copilot_acp_client` alias 157 | `hermes_agent/compat/moves.py:13` | ~3.6k (depends on the update tradeoff, §6) |
| 11 | **Redaction duplication**: 8 structured walkers (~400), 92 local `_redact*` wrappers (~300), 2 stream engines (506: `redaction/exact_stream.py`, `gateway/stream_consumer_redact.py`), 10 `redact_*` files created only to dodge the 2,000-line cap | slice 5 §3 | ~1.3k |
| 12 | **Relay (NVIDIA NeMo) in core**: `relay_*` 2,695 plus ~250 in aux plus a hook in every attempt; moved into core from a plugin (`relay_runtime.py:1`). Third-party product, so plugin | slice 4 §6 | ~2.9k out of core |
| 13 | **MoA** (user-visible `/moa`, provider `moa`): 1,807 plus ~150 of special cases in classifier, metadata and aux | `moa_loop.py:1-22` | plugin candidate |
| 14 | **Half-built second persistence path** `runtime_session_*` 944: "No existing consumer is switched" (`runtime_session_store.py:1-4`) | — | ~0.9k |
| 15 | **Secret-source and vault duplicates**: three subprocess runners, two registries, three command-secret runners (`command_token_source.py`, `secrets.command`, vault), a hand-written flock with no timeout | slice 5 §2 | ~0.6k |
| 16 | **Dead or test-only code** (no production caller by `rg -w`): `chat()` (in tree; keep for the library API), `_flatten_exception_chain`, `_summarize_background_review_actions` (`run_agent.py:523,791`), `_should_parallelize_tool_batch`, `_extract_parallel_scope_path` (`tool_dispatch_helpers.py:264,302`), `_budget_exhausted_injected`, `_find_latest_context_summary`, `_get_tool_call_id` (`cc:4069,4084`), the `summary_model` branch (`context_compressor_summary.py:77`), the `"builtin"` provider branches in `memory_manager.py` (9 sites), `lock_all_profiles` (`vault_backends/unlock.py:245`), `clear_vault_redaction_values`, ~12 aux/bedrock/model_metadata reset helpers, `MEMORY_GUIDANCE`/`USER_PROFILE_GUIDANCE`, `_MAX_TOOL_WORKERS` copy (`run_agent.py:144`) | slices 1–6 | ~0.5k |
| 17 | **Duplicate small helpers**: `_positive_int` ×4, the Anthropic/Bedrock block helpers (`_safe_text`, `_parse_tool_args`, `_tool_use_block`, `_replay_ordered_blocks` ×2), 4 chat stream accumulators, the summary-request "mirror" of `assemble_api_request` (`chat_completion_helpers.py:2041-2115`), remote-backend set ×2 | — | ~0.5k |
| 18 | **Comment archaeology**: ~24% of compression is comment or docstring; `#NNNNN` references everywhere; condensed comments stacked on the original paragraph | `cc2:404-424`, `system_prompt.py:182-199` | several k, folded into the targets above |

Code that exists only because of test patching (`_ra()`, `lazy_forward`, `isinstance(x, unittest.mock.Mock)` at
`turn_api_call.py:66` and `client_lifecycle.py:243,520`, `PYTEST_CURRENT_TEST` at `credential_pool.py:708`,
`auth.py:485,522`, the import-time `_AUTH_JSON_PATH` at `aux:957`) is spread across the items above. Delete it as a
class.

## 6. Conflicts

1. **Two model-routing resolvers.** `hermes_cli/runtime_provider.resolve_runtime_provider` (a 9-rung ladder, `:1311-1420`) vs aux `_EXPLICIT_PROVIDER_BRANCHES` (`aux:5142`). AIAgent uses both: it builds its client through aux
   (`agent_init.py:756`, `route_binding.py:36`) and scrapes the SDK's private `_custom_headers` off it (`agent_init.py:956`). Aux calls back into the runtime resolver for `custom` (`aux:2740`).
2. **Four fallback walkers**: resolution time (`runtime_provider.py:1427`), init time (`agent_init_fallback.py`), turn time (`chat_completion_helpers.py:1969`), aux (`aux:4130-4274`). Error classification is shared; the action
   policies are separate (`auxiliary_error_policy.py` vs `turn_recovery.route_classified_error`).
3. **Compression ownership.** The engine (`ContextCompressor`) owns state that the orchestrator (`cc2`) reads privately (40 private attributes) and snapshots and restores. The gateway `session_mutation_compress.py:86` is a
   third orchestrator, with `abort_on_summary_failure=True` hard-coded and `tail_mode` dropped. The CLI `/compress` and the gateway mutation therefore behave differently.
4. **`auth.json` has many writers and three sources of truth for one grant.** 22 files write it. Photon writes outside `auth.lock` and imports the private `_auth_store_lock` (`plugins/platforms/photon/auth.py:106,127`). The singleton
   `providers.<id>`, the pool row and the external file are synced both ways. Named profiles read root's rows and, for single-use providers, write back to root (`credential_pool.py:810-891`).
5. **Lock schemes**: `auth.lock` (reentrant flock, 15 s), root `auth.lock`, `_nous_shared_store_lock`, `~/.claude/.credentials.lock` (only Hermes takes it), `.vault.lock` (no timeout), `.checkpoints.lock`
   (non-blocking, silently skips), memory `.lock` sidecars, `compression_locks` (DB lease), CAS on `resumable_subagents`, owner-pid fence on `async_delegations`, 145 `Lock()` objects in agent/.
6. **Subagent identity and state**: five vocabularies, three stores (memory registry, `async_delegations`, `resumable_subagents`), each with its own fence; three thread pools.
7. **Prompt facts recorded twice.** `sessions.system_prompt` text is the record, and code re-derives structured facts
   from it with regexes. `/undo` invalidates the in-memory prompt, but the next turn restores the DB bytes anyway (`turn_context.py:1350`).
8. **Redaction config**: `security.redact_secrets` is bridged to `HERMES_REDACT_SECRETS`, which is read at import (`redact.py:76`), while `redact_phone_numbers` is read with `load_config_readonly()` on every call
   (`redact_phone_policy.py:26`). `gateway/run.py:1938` and `cli_config_load.py:194` set the env var after import and invert the `.env`-over-config precedence of `hermes_cli/main.py:553-573`.
9. **Iteration budget**: the docstring says the budget is "shared with subagents" (`run_agent.py:243`); `iteration_budget.py:3-6` says each agent has its own; `turn_context.py:736` replaces the constructor's budget every turn.
10. **Platform identity**: the prompt's skills index uses `HERMES_PLATFORM`/`HERMES_SESSION_PLATFORM` env
    (`prompt_builder.py:1233`). The agent holds `agent.platform`. CLI, TUI and desktop bind only `HERMES_SESSION_SOURCE` (`gateway/session_context.py:260`).
11. **Compat vs a clean break**: the finder plus shims exist because a process from an older release imports old names from the new tree after `hermes update` (`hermes_bootstrap.py:666`, `pyproject.toml:625-633`). A rewrite shipped
    through `hermes update` inherits that constraint unless it forces a fresh process.
12. **Async/sync**: the loop is fully synchronous. Async hosts (ACP, gateway) run it in an executor (`gateway/run_turn_runner.py:1200`). Each API call adds 1–3 threads; each sequential tool adds a new single-worker
    pool plus a heartbeat thread (`tool_executor.py:622,968`).

## 7. Misaligned execution

| # | What | Evidence |
|---|---|---|
| 1 | The compression-restart retry bound is dead. `retry_count += 1` "so a compression … can't loop forever" (`turn_iteration_prep.py:504-506`) is reset to 0 at the loop top (`cl:1771`) before anything reads it; only `max_compression_attempts` bounds it | verified by reading both lines |
| 2 | The `execute_code` iteration refund never extends a turn: the loop also checks `api_call_count < max_iterations` (`cl:1755`) and the budget is rebuilt from `agent.max_iterations` every turn (`turn_context.py:736`) | reading |
| 3 | The `iteration_budget` constructor parameter is overwritten every turn (`turn_context.py:736`); its only caller passes `None` (`subagents/spawn.py:328`) | reading |
| 4 | `compression.target_ratio` is ignored under the default `tail_mode: lean` (`cc:2140-2144`; only clamped and logged). `protect_last_n` default 20 acts as 8 for the tail cut (`_MAX_TAIL_MESSAGE_FLOOR`, `cc:1072`) while prune uses 20. The `tail_mode` doc promises chunked digests; there is one aux call since #96603 | verified `cc:1072,2140` |
| 5 | `_automatic_compression_blocked_locally`, a check, writes the durable recovery deadline to the DB (`cc:2955-2985`) | slice 3 |
| 6 | `/skills … --now` is a no-op: it clears only the index cache (`hermes_cli/skills_hub.py:113-131`). Without `--now` the change shows anyway the next turn via the delta note, so both messages mislead | slice 2 |
| 7 | `/undo`'s `_invalidate_system_prompt` does nothing when a session DB exists: the next turn restores the stored bytes (`cl:844-911`) | slice 2 |
| 8 | `skills.platform_disabled.cli|tui|desktop` probably never reaches the skills index (conflict 10) | reading, not run |
| 9 | `security.redact_secrets: false` set after import is ignored | probe, slice 5 |
| 10 | Redaction is not idempotent: `Bearer <32 chars>` becomes `Bearer abcdef...3456` on the first pass and `Bearer ***` on the second; the log formatter applies it twice (`redact.py:1979,1981`) | probe |
| 11 | Checkpoints: the docs say "once per turn", but dedup resets every iteration (`turn_iteration_prep.py:384`) and terminal commands also snapshot. While another holder has the store lock, `ensure_checkpoint` marks the dir done, then swallows `PruneError` at debug level, so the snapshot is dropped silently (`manager.py:1060-1068`, `pruning.py:32`) | slice 6 |
| 12 | `delegate_task` accepts and ignores the model's `max_iterations`, `role` and `background` (`spawn.py:226,658`; `delegate_task_tool.py:254`). `run_agent._dispatch_delegate_task` drops the legacy top-level `output_schema`, which the registry handler forwards (`run_agent.py:1409` vs `delegate_task_tool.py:278`) | slice 6 |
| 13 | Streaming turns off when the client is a `unittest.mock.Mock` (`turn_api_call.py:66-68`). `request_char_count` given to plugin hooks is `approx_tokens*4` (`turn_request_assembly.py:302`) | slice 1 |
| 14 | `_run_phase` copies back every verdict field, so a stale echo overwrites state. `_LATCHED_VERDICT_FIELDS` (`cl:1556`) patches that one hazard | slice 1 |
| 15 | Kimi Code loses its `User-Agent: claude-code/0.1.0` after a credential re-apply: `client_lifecycle.py:54` installs the gateway headers instead (*guess*, from reading) | slice 4 |
| 16 | `determine_api_mode` can do a foreground models.dev fetch on a cold cache (`hermes_cli/providers.py:507`, default `allow_network=True`); its sibling passes False (`runtime_provider.py:213`) | slice 4 |
| 17 | `credential_pool_strategies` is read once per pool (`credential_pool.py:955`). `_max_concurrent` is a hard-coded 1. `xai` proxy rotation passes no identity, so the pool benches whichever entry is current (`hermes_cli/proxy/adapters/xai.py:77`; suspected) | slice 5 |
| 18 | `summary_model` is always None or ""; its branch never fires (`agent_init.py:1811`, `cc:3450`) | slice 3 |
| 19 | The legacy chat-transport flag path (`transports/chat_completions.py:511-575`) runs only for providers with no profile; the only such chat providers are out of core (*guess*: live only for out-of-tree plugins) | slice 4 |

## 8. Performance

**Import and startup** (baseline Python 3.14, `/home/dev/workspaces/_refs/b.sh`, fresh `HERMES_HOME`; the machine
was loaded by parallel agents, so wall times are noisy and user CPU is the stable number)
- `import run_agent`: `-X importtime` cumulative 1.60 s, 1,723 imports; hyperfine 5 runs: 4.15 s ± 0.41 wall,
  2.35 s user.
  - 1.48 s of the 1.60 s is `tools.schemas` (`run_agent.py:104`, imported for one function, `get_toolset_for_tool`).
  - Inside that, the MCP SDK via `tools.mcp.auth.coordinator` takes 0.51 s, plus uvicorn, fastapi, click and `gateway.platforms.base`.
- `agent.conversation_loop`: 1.12 s wall, 0.57 s user. Aux: 0.32–0.6 s, mostly `codex_runtime` (pulled in for one helper, `aux:53`) → display → tools.results → model_metadata, and `credential_pool` 0.14–0.37 s.
- `agent.system_prompt`: 0.7–1.1 s, 581 ms of it from `from agent.model_metadata import CHARS_PER_TOKEN` (the constant 4, `prompt_builder.py:22`).
- `agent.redact`: 0.1–0.24 s; 294 module-level `re.compile` across agent/, 142 in redact.
- SDKs are lazy: openai, anthropic, boto3 and httpx do not load on import (`aux:59-95`, `bedrock_adapter._require_boto3`).
- Import-time side effects: `.env` load (`run_agent.py:96`), `_early_recovery`, `_REDACT_ENABLED`, `_AUTH_JSON_PATH`.

**Per session**
- Full prompt build: SOUL and context-file reads with a 5 s timeout each, a skills scan, a git workspace probe, env-probe subprocesses (~0.5 s, warmed off-thread, `agent_init.py:1236`), and a remote-backend probe.
- `reconstruct_static_prefix` repeats the full build on every restore (fresh gateway agents, failover).
- `get_tool_definitions`: 1.23 s cold, 0.14 ms memoised.

**Per iteration and per call** (n = len(messages))
- About 12 O(n) passes per iteration: echo-ghost neutralise, `repair_message_sequence` (two id sets), a recursive clone of every message (`cl:1054`), sanitize, image eviction, merge, canonicalise tool calls, surrogate strip,
  cache plan, rough token estimate, anchored tokens, reasoning drop (`turn_request_assembly.py:151-299`).
- Each tool round scans history for used ids (`turn_tool_round.py:106`). Each persist flush copies `messages[:]` and rebuilds the id set (`session_persistence.py:285,587`), O(n·k) per round of k tools.
- Compression: about 12 rough-estimate passes per attempt (memoised per message), and the guard runs 3 times.
- **`CredentialPool.select()` rewrites `auth.json` on every model call**: 3 reads plus 1 atomic write with fsync, ~14 ms measured. Cause: `_record_pick` persists `request_count` (`credential_pool_selection.py:464-465`, verified).
  While any entry is cooling, `has_available()` re-reads `auth.json` on every call.
- On macOS, each `load_pool("anthropic")` spawns `security find-generic-password` with no cross-call cache (`anthropic_credentials.py:281-330`); there are 97 `load_pool(` call sites.
- Redaction: no input cap (2.2 MB of text takes 0.82 s). A 4,000-char streamed reply made 681 redact calls in
  1.35 s, each reading config for the phone setting.
- `coding_context.resolve_runtime_mode` does a full, non-readonly `load_config()` every turn via the skills delta (`coding_context.py:384`).
- Threads: 1–3 per API call (stream worker, heartbeat, `threading.Timer` watchdog; `chat_completion_helpers.py:876,899,3868`), and about 2 per sequential tool. A child agent adds its own pool.
- Checkpoints: about 9 `git` subprocesses per snapshot, all while holding the flock (`manager.py:1552-1700`).
- Sync network inside a turn: `get_model_context_length` blocking probes with 2–3 s timeouts on fallback activation (`model_metadata.py:762,1418`).

## 9. Proposed shape

Core data types first. All are frozen unless noted, and each is parsed at the boundary.

```python
Message            # canonical internal message (OpenAI chat shape kept: it is the persisted format)
Transcript         # SOLE owner of I1: append_assistant(tool_calls), add_result(id), close_open(reason),
                   # ids unique, alternation; persist cursor; one repair at DB load only
AgentConfig        # parsed once from config.yaml + ctor kwargs (replaces ~380 attrs / _set_defaults)
Callbacks          # one dataclass of the 24 hooks; tests drive the loop through this + FakeTransport
PromptSnapshot     # stable/context/volatile text + meta(model, provider, cwd, device, session_id,
                   # refresh_epoch, skills, plugin_sections, workspace); persisted as JSON -> no regex re-parse
ToolSurface        # defs tuple + selection key; merge_append(prev, fresh) keeps bytes and slots
ProviderSpec, Route, Credential, Health(OK|COOLING|DEAD)   # one provider table; one resolve() for main/aux/fallback/delegate
Transport (Protocol: build/parse/stream, pure), ModelClient (HTTP, cache, cancel, middleware seam for relay/MoA)
Reason + REASON_ACTIONS: Reason -> Retry|Rotate|Compress|Repair|Fallback|Abort   # shared by loop and aux
TurnState (mutable, ~15 fields), Phase enum, Outcome = Continue | Restart(kind) | End(reason, TurnResult)
CompressionConfig, GuardState (pure decide()), Candidate
ChildSpec, ChildResult, SubagentState enum (one vocabulary for all stores)
```

**Modules**

| Module | Job | Lines |
|---|---|---|
| `agent/agent.py` | `AIAgent` facade: ctor parsing into `AgentConfig`/`Callbacks`, public methods (§2), no mixins or forwarders | 500 |
| `agent/turn/{loop,attempt,request,finalize,control}.py` | explicit phase machine; one wire-copy pipeline shared with the max-iterations summary; interrupt/steer/redirect | 2,100 |
| `agent/turn/recovery/` | `REASON_ACTIONS` table plus one module per family (auth, rate/billing → fallback, overflow → compress, format, length, content filter, empty) | 1,500 |
| `agent/transcript.py` | I1 and I3; typed `TurnResult.to_dict()` keeping today's keys | 600 |
| `agent/tools_run.py` | segment planner, one per-agent pool, one heartbeat ticker, guardrails, checkpoint hook | 900 |
| `agent/prompt/` | section table, guidance text, context files, skills index, env probe, snapshot build/restore/persist | 1,700 |
| `agent/cache/` | marker layouts A and B, TTL rule and tier, status-bar clock | 670 |
| `agent/compression/` | config, guard, plan (anchors once), prune, summarize, pure engine plus `ContextEngine` ABC, one orchestrator for all callers (including the gateway), manual, provider-native | 2,400 |
| `agent/model/` | specs plus resolver (one ladder, typed errors), transports (chat 600, anthropic 900, responses 1,000, bedrock 500 sharing anthropic block helpers), ModelClient plus one stream accumulator per wire, classifier rule table, failover, `complete(task)` for aux, metadata/catalog | 9,000 |
| `agent/creds/` | `CredentialStore` (one home-bound store, auth.json v2 with each grant stored once, v1 importer, one flock with timeout), pure `health.transition`, pool (usage counts flushed lazily), single-flight refresher, seeders table | 1,800 |
| `agent/secrets/` | one CLI runner, one TTL cache, SecretSource, LoginBackend, vault store | 900 |
| `agent/redaction/` | rule table, idempotent masks, per-profile policy re-resolved, ExactSecretSet, one stream redactor, one walker, applied at 4 choke points (tool-result builder, session writer, platform send, log formatter) | 1,700 |
| `agent/delegate/` | config, routes, build, run, batch, background ledger, control, resume, tool | 2,300 |
| `agent/checkpoints/` | git store with a blocking lock and timeout, manager (dedup matching the docs), prune | 1,000 |
| `agent/memory/`, `agent/fork.py`, `review.py`, `side_question.py` | frozen snapshot store, tool, single-provider holder; one cache-parity fork shared by review, /btw and plugin forks | 2,000 |
| **Total agent-core** | | **~29k** |

**Target**
- About 29k lines, against ~187.5k today.
- The ~25k long tail in bloat item 1 moves to its owning subsystems (lsp → tools/file, pet/display/onboarding/verify/ learning → hermes_cli, monitoring/completion_notices/managed_worker → gateway, registries → plugin host,
  billing/credits → providers, hooks → hooks, title/trajectory/insights → sessions, curator → skills) and needs its own targets there.
- Relay, MoA, codex_app_server, the ACP clients, iron_proxy and the cache warmer (~9k) become plugins on the `ModelClient`/`Transport` seams. `/moa` and the cache keep-alives stay user-visible only if those plugins ship bundled.
- Startup: `import agent` must not import `tools.schemas` or the MCP SDK; tool registration happens at agent construction. Target: `import agent.agent` under 150 ms (*guess*, unmeasured).

**Contracts that constrain the shape**
- The about-90-keyword ctor and 24 callbacks (or a compat adapter for them), and the result-dict keys.
- The prompt-surface byte snapshot and section order, so the prompt modules must reproduce today's bytes exactly before any cleanup.
- Persisted marker strings, including the legacy summary prefix, for old sessions.
- The SQLite columns and tables in §2 (`sessions.system_prompt` text stays, the JSON snapshot is added beside it); `auth.json` v1 read compatibility.
- The `compression.*`/`delegation.*`/`auxiliary.*`/`model`/`providers` keys and their defaults, including the odd ones (`target_ratio` is accepted; `protect_last_n` 20 acts as 8). Change those only as explicit decisions.
- The `ContextEngine`, `MemoryProvider`, `register_transport`, `ProviderProfile`, redaction-pattern and subagent-lifecycle plugin APIs (`plugin_api.json`), and the `delegate_task`/`memory` tool schemas.
- The OpenRouter, Codex and Kimi headers; the env var names; `hermes-agent` CLI flags.
- The update-compat decision (conflict 11).

**Bug classes to encode as properties** (from git history: `fix(agent)` 1,223, `fix(compression)` 386,
`fix(redact)` 200, `fix(auth)` 117, `fix(credential-pool)` 84)
- I1 holds after any interleaving of interrupt, error, truncation, compression and tool failure.
- Prefix stability: tools[] and system bytes are equal across every turn between compression events.
- Compression never grows the transcript, never splits a tool group, and keeps the last user turn.
- Refresh single-flight: one POST per token generation across N processes.
- Pool merge is commutative and latest-event-wins; `remove` and `reset` stick.
- Rotation terminates within pool size and never returns the entry that just failed.
- Bench length is monotone in kind and capped for a sole credential.
- Redaction is idempotent, chunk-boundary safe, and leaves a false-positive corpus unchanged.
- Fallback restores the primary only after cooldown.
- A subagent result is delivered exactly once.
