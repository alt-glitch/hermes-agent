# Plan: model stack (`model` lead)

Worktree `/home/dev/workspaces/_refs/wt/model`, branch `rw/model`. Base `048d63d80b`.
Inputs: `notes/arch/agent-core.md` §2-9 (model calling, aux, credentials), `notes/arch/cli-core.md` §2.4,
`notes/bugclasses/config-auth-providers.md`, `notes/bugclasses/agent-loop-cache.md`.

## 0. Size and starting state

Scope today, measured with `wc -l` at base: 91k lines.

| Area | Files | Lines |
|---|---|---|
| `agent/` model files (list in §3) | 125 + `transports/` 11 + `secret_sources/` 7 + `vault_backends/` | ~52,300 |
| `providers/` | 3 | 2,197 |
| `hermes_cli/` runtime_provider*, auth*, models*, model_*, providers, provider_catalog, fallback_*, codex_*, credential_*, nous_*, anon_* | ~95 | 36,887 |
| `plugins/model-providers/` (37 bundled) | 38 | 2,293 |

Base contract check: FAIL with 1 pre-existing difference (`home/layout.txt` gains `kanban.db`; `db/kanban.db.sql` extra).
Not in my paths; recorded so it is not mistaken for mine. Wire snapshot: 115 cells pass at base (38 s).
Base `hermes -z` against `tests/e2e/fake_provider.py`: 18 metadata requests before the first chat request
(`/api/v1/models` x5, `/v1/models/fake-model` x4, `/v1/models` x4, `/api/show` x4), first chat at 7.8 s
(`_refs/tmp/model-bench/probe_once.py base -v`).

## 1. Decisions

| # | Decision | Why |
|---|---|---|
| D1 | The model stack lives in **`providers/`** (layer 2), not `agent/model/`. Subpackages `providers/wire/`, `providers/creds/`, `providers/secrets/`. Module budgets follow the survey's §9 shape. | `ARCHITECTURE.md` is binding: tools (layer 2: vision, web extract, MCP sampling) call auxiliary completions, so `complete()` cannot sit in `agent/` (layer 3) without an upward import. `providers` is already layer 2 and already holds `ProviderProfile`. |
| D2 | One frozen `ProviderSpec` table built from the built-in rows plus plugin `ProviderProfile`s; one alias map derived from it. `hermes_cli.auth.PROVIDER_REGISTRY`, `hermes_cli.providers.HERMES_OVERLAYS`, the aux branch table and the 5 alias tables become views of it. | PROVIDER-ALIAS: 12 of 32 names disagree today. |
| D3 | One `resolve(RouteRequest) -> Route` for main, aux, fallback, delegate. A `Route` is a frozen value; clients are cached by `Route`. A switch replaces the whole value. | AC12, ROUTE-SWITCH-STALE, conflict 1 (two resolvers). |
| D4 | `Endpoint` identity: scheme + lowercased host + explicit-or-default port + path without trailing slash. Parsed once in `providers/endpoint.py` until `hermes_core.endpoint` lands, then that file becomes an import of the kernel type (one-line swap). | URL-IDENTITY / CRED-ENDPOINT-BINDING: `LAB.example.com` pool miss. |
| D5 | A credential carries the origin it was entered for; `ModelClient` refuses to attach a credential whose origin differs from the request's (one egress check). | CRED-ENDPOINT-BINDING. |
| D6 | Wire transports are pure: `build(route, ChatRequest) -> WireRequest`, `parse(body) -> AssistantTurn`, `Accumulator.feed(event)` / `.finish() -> Complete | Truncated`. One accumulator per wire. Only `Complete` tool calls are dispatchable; no text repair of arguments. | AC15 (repair rewrites content, `1e400`), 4 accumulators today. |
| D7 | Tool-call ids: one id projection per wire, checked injective at encode time; Codex tool results resolve to the call's real `call_id` through the projection, never by rewriting the `fc_` prefix. | AC1. |
| D8 | Cache markers: one `markable(block, wire)` predicate owned by the wire encoder; the planner asks it; whitespace-only text never carries a marker. | AC4. |
| D9 | Reasoning replay: the wire encoder projects stored reasoning; demoted (unsigned) thinking goes after the signed thinking prefix. | AC6. |
| D10 | Error classification: one ordered rule table (structured code, then status, then wording) produces `Reason`; one `REASON_ACTIONS` table maps it to `Retry/Rotate/Compress/Repair/Fallback/Abort`, shared by the main loop and aux. A status-less "rate limit exceeded" is a rate limit. | AC16, conflict 2. |
| D11 | Context length: model ids are tokenized (vendor/family/version/date/variant); table keys are lowercased at load; lookup matches on token boundaries, longest family first. | CTX-LENGTH (`glm-5-20250101`, `grok-4-20260101`, 2 dead mixed-case keys). |
| D12 | Metadata probes: one probe per (endpoint, kind) per process, memoized with its failure; persisted cache read first; a configured `model.context_length` or a table hit means no probe at all before the first request. | 18 probes before the first chat request. |
| D13 | `auth.json` stays v1 on disk (old files load, old processes may write it). `CredentialStore` owns it: one flock with timeout, read-modify-write under the lock, entries merged per field by event time (commutative), usage counters kept in memory and flushed on status change or exit, not on every `select()`. | POOL-STATE-MERGE, 14 ms per call. |
| D14 | OAuth refresh is single-flight: lock, re-read, compare generation, POST only if still current, commit, unlock. A grant is stored once (the pool row); the `providers.<id>` singleton is written from it for old readers, never read back as a second source. | OAUTH-SINGLE-USE-REFRESH. |
| D15 | Read surfaces (status, doctor, auth list, pickers) call `resolve(..., refresh=False)` and never write. | READ-SURFACE-DIVERGENCE. |
| D16 | Secrets are read through a passed `SecretScope` (per profile), never ambient `os.environ` after entry. | PROFILE-SCOPE-ENV. |

## 2. Core types (data first)

```python
class ApiMode(StrEnum): CHAT="chat_completions"; ANTHROPIC="anthropic_messages"; RESPONSES="codex_responses"; BEDROCK="bedrock_converse"
class AuthKind(StrEnum): API_KEY, OAUTH_DEVICE, OAUTH_EXTERNAL, OAUTH_MINIMAX, AWS_SDK, VERTEX, EXTERNAL_PROCESS
@dataclass(frozen=True) class Endpoint:  scheme, host, port, path; origin; url; parse(str) -> Endpoint
@dataclass(frozen=True) class ProviderSpec: id, name, aliases, auth, base_url, base_url_env, key_envs, api_mode|None, profile|None
@dataclass(frozen=True) class RouteRequest: provider|None, model|None, base_url|None, api_key|None, api_mode|None, purpose: Purpose
@dataclass(frozen=True) class Route: provider, model, endpoint, api_mode, credential: CredentialRef, headers, source
@dataclass(frozen=True) class CredentialRef: pool_key, entry_id|None, origin, secret (repr-redacted)
@dataclass(frozen=True) class ChatRequest: messages, tools, reasoning, max_tokens, temperature, cache_policy, extra
@dataclass(frozen=True) class WireRequest: kwargs (the SDK kwargs recorded by the wire snapshot), headers
@dataclass(frozen=True) class ToolCall: id, name, arguments: str ; Complete(args) | Truncated(prefix)
@dataclass(frozen=True) class AssistantTurn: text, reasoning: tuple[Reasoning,...], tool_calls, finish, usage
class Reason(Enum)  # the 33 FailoverReason values, unchanged
class Action(Enum): RETRY, ROTATE, COMPRESS, REPAIR, FALLBACK, ABORT
@dataclass(frozen=True) class Classified: reason, status, retry_after, message, flags
@dataclass(frozen=True) class PoolEntry: id, source, auth_type, secret fields, status, status_at, cleared_at, origin, priority
```

API for the `agent` lead (and tools, hermes_cli):

```python
providers.resolve(req: RouteRequest, *, config, store, refresh=True) -> Route      # raises RouteError(kind, message)
providers.client(route) -> ModelClient; ModelClient.create(req) -> AssistantTurn; .stream(req) -> Iterator[StreamEvent]
providers.complete(task: str, messages, **opts) -> AssistantTurn                   # auxiliary calls
providers.classify(error, *, route=None, approx_tokens=0) -> Classified; providers.REASON_ACTIONS[reason] -> Action
providers.context_length(route) -> int                                            # no network unless needed
```

## 3. File split with the `agent` lead (agreed: `plans/agent.md` D1 takes this section verbatim)

Answer to agent D1's proposed extras (12:30): mine — `acp_client.py`, `acp_openai_bridge.py`, `plugin_llm.py`,
`usage_pricing.py`, `process_transport.py`, `image_token_cost.py`, `local_prompt_progress.py` (wire, metadata,
transport facts). Theirs — `output_budget_timeout.py`, `thinking_timeout_guidance.py`, `turn_loop_errors.py` (turn
policy that consumes `classify()` / `REASON_ACTIONS`), `agent_init_ollama.py` (compressor clamp; it calls the
metadata facade `query_ollama_num_ctx`, which U3 keeps).

Mine (`agent/`): `auxiliary_*.py`, `aux_accounting.py`, `anthropic_{adapter,credentials,endpoints,message_convert,thinking_policy,thinking_replay}.py`,
`bedrock_{adapter,service_tiers}.py`, `codex_{headers,responses_adapter,service_tiers}.py`, `vertex_adapter.py`, `azure_identity_adapter.py`,
`chat_completion_*.py`, `client_lifecycle.py`, `header_merge.py`, `request_compat.py`, `sdk_transform_bypass.py`, `transports/` (all but
`hermes_tools_mcp_server.py`), `credential_*.py`, `custom_entry_pool.py`, `command_token_source.py`, `agent_runtime_credentials.py`,
`secret_scope.py`, `secret_sources/`, `vault_*.py`, `vault_backends/`, `error_classifier.py`, `errors.py`, `api_error_summary.py`,
`timeout_error_summary.py`, `fallback_{cooldown,notice}.py`, `primary_{auth_fallback,runtime_snapshot}.py`, `provider_*.py`,
`route_{binding,verdicts}.py`, `model_metadata*.py`, `models_dev.py`, `prompt_caching.py`, `reasoning_{effort,params,carriers,promotion,summaries,timeouts}.py`,
`replayed_reasoning.py`, `replay_cleanup.py`, `nous_{wire,rate_guard}.py`, `moonshot_schema.py`, `lmstudio_reasoning.py`, `gemini_*.py`,
`rate_limit_{tracker,credits}.py`, `retry_utils.py`, `stream_{diag,max_lifetime,single_writer}.py`, `bounded_response.py`, `jiter_preload.py`,
`ssl_verify.py`, `proxy_bypass.py`, `served_model.py`, `fast_mode.py`, `opencode_affinity.py`, `backend_identity.py`, `image_routing.py`.

Theirs: the turn loop (`conversation_loop`, `turn_*`, `agent_init*` incl. `agent_init_fallback.py` which calls my `resolve`), `message_sanitization.py`
(Transcript/I1 is theirs; wire projection of ids is mine), compression, prompt, `prompt_cache_{lifecycle,clock,boundary,routes,scope}` (TTL
tier and warmer), delegation, memory, relay/MoA (plugins on my `ModelClient` seam).

`hermes_cli/` mine (data and logic): `runtime_provider*.py`, `auth.py` store/registry/refresh, `auth_{codex,nous,xai,minimax,qwen,openrouter,zai_kimi,
device_flow,oauth_grants,oauth_pkce_plugin,plugin_providers,declared_providers,store_paths,store_read,constants,error_copy,external_process}.py`,
`providers.py`, `provider_catalog.py`, `models.py` + `models_*.py` data, `model_normalize.py`, `model_metadata`, `fallback_config.py`,
`credential_{lifecycle,presence}.py`, `codex_models.py`. cli-core keeps `auth_commands.py`, `auth_model_picker.py`, `model_setup*.py`,
`model_switch*.py`, `fallback_cmd.py`, `setup*`, `nous_*`/`anon_*` sign-in UI; they call my API.

## 4. Modules and budgets (target ~12.5k for `providers/` total)

| Module | Job | Budget |
|---|---|---|
| `providers/__init__.py` | facade: `register_provider`, `get_provider_profile`, `resolve`, `complete`, `classify`, `context_length` | 120 |
| `providers/base.py` | `ProviderProfile` (plugin seam, kept), `LazyHeaders` | 600 |
| `providers/endpoint.py` | `Endpoint` (until kernel) | 80 |
| `providers/table.py` | `ProviderSpec` rows, alias map, plugin merge, api_mode detection by host | 700 |
| `providers/resolve.py` | `RouteRequest -> Route`, one ladder, typed `RouteError` | 700 |
| `providers/errors.py` | rule table, `Reason`, `Action`, `REASON_ACTIONS`, `classify` | 900 |
| `providers/metadata.py` | context-length table + tokenized lookup, probe-once cache, models.dev reader | 1,100 |
| `providers/client.py` | `ModelClient`: SDK client per `Route`, egress check, cancel, timeouts, stream loop | 900 |
| `providers/aux.py` | `complete(task)`: task config, aux route, fallback chain via `resolve`, `REASON_ACTIONS` | 700 |
| `providers/wire/{chat,anthropic,responses,bedrock}.py` | pure build/parse/accumulate per wire | 600/900/1,000/500 |
| `providers/wire/{ids,cache,reasoning,args}.py` | id projection, markers, reasoning projection, streaming JSON completeness | 600 |
| `providers/creds/{store,pool,refresh,sources}.py` | `auth.json` store, pool + health, single-flight refresh, seeders table | 1,800 |
| `providers/secrets/` | one CLI runner, one TTL cache, sources, vault store | 900 |

## 5. Units (ordered; each replaces old code in the same commit; check = how it is verified)

- [x] U1 (f40ca8c80c, e9a48128cf) Subtraction in my paths: test-patch shims (`_ra()`, `PYTEST_CURRENT_TEST`, `isinstance(x, Mock)`), import-time `_AUTH_JSON_PATH`, dead helpers with no production caller (`rg -w`). Check: wire snapshot + contract check unchanged.
- [x] U2 (65db81ac99, c60d32ee49, e0b9f72cc1) `providers/errors.py` replaces `agent/error_classifier.py` + `auxiliary_error_policy.py`. Check: differential corpus against baseline (labels equal except the listed AC16 fixes), `tests/property/test_model_errors.py`.
- [x] U3 (303c048737; package `providers/metadata/`, not one file) `providers/metadata.py` replaces `model_metadata*.py`, `models_dev.py` lookup logic. Probe-once cache. Check: `tests/property/test_model_context_length.py`, probe count via `probe_once.py`.
- [~] U4 partial (9c19bd8ea0 store+merge, d86822c3c2 lazy counts, bc5203b238 endpoint identity + oauth single-flight test; grant-stored-once and pool move into `providers/creds/` not done) `providers/creds/` replaces `credential_pool*.py`, `credential_persistence/sources/source`, `custom_entry_pool.py`, auth.json merge in `hermes_cli/auth.py`. Check: `tests/property/test_model_pool_merge.py` (RuleBasedStateMachine over N pool processes), `test_model_oauth_refresh.py` (multi-process fake OAuth server), `hermes auth list/reset` e2e.
- [~] U5 partial (8ca34f672c Endpoint, 35f898b3d5 alias map, 9504164ab9 api_mode table, 9aa1e5ae02 headers; `resolve()` not done) `providers/endpoint.py` + `providers/table.py` + `providers/resolve.py` replace `runtime_provider*.py`, aux resolver branches, `hermes_cli/providers.py` overlays, alias tables. Check: `test_model_provider_alias.py`, `test_model_endpoint_identity.py`, `test_model_cred_binding.py`, `test_model_route_switch.py`, wire snapshot.
- [~] U6 partial (542cfb5aee, b74d37f019 AC4; c15871a2b4 AC1/AC6/AC15 via `providers/wire/{ids,args}.py`; transports not yet moved) `providers/wire/` replaces `transports/{chat_completions,anthropic,codex,bedrock}.py`, `anthropic_message_convert.py`, `codex_responses_adapter.py`, `bedrock_adapter.py` conversion, `prompt_caching.py` markers, streaming accumulators in `chat_completion_helpers*.py`. Check: wire snapshot (115 cells) as the contract, `test_model_wire_valid.py` (AC1/AC4/AC6), `test_model_stream_assembly.py` (AC15).
- [ ] U7 `providers/client.py` + `providers/aux.py` replace `auxiliary_client.py` and its 23 siblings, `client_lifecycle.py`. Check: aux wire cells, `hermes -z` e2e, aux fallback e2e with fake provider.
- [ ] U8 `hermes_cli` provider data: `auth.py` registry/store, `models.py` normalize, `model_normalize.py`, `fallback_config.py` move onto the table and `resolve`. Check: contract check (auth/model/fallback help and outputs), alias property test across surfaces.
- [ ] U9 37 bundled model-provider plugins on the new API (imports `providers.base`, `providers.reasoning`). Check: each plugin registers; wire snapshot.
- [ ] U10 Measurements both trees (5 alternating runs), loc rows, ruff/ty, report.

## 6. Contracts and how each is tested

| Contract | Test |
|---|---|
| Request bytes per provider (78 + 35 cells) | `tests/integration/test_model_wire_snapshot.py`: drives `resolve` + wire `build` and compares to the unchanged fixtures |
| Provider-specific headers (OpenRouter, Codex, Kimi, NVIDIA, anthropic-beta) | wire snapshot `headers` capture + `test_model_wire_snapshot.py` header cells |
| Providers, aliases, base URLs, key env names, api_mode detection | `test_model_provider_alias.py` with the baseline table dumped as data (`tests/fixtures/model_provider_table.json`, captured from base) |
| `auth.json` v1 load and concurrent writers | `test_model_pool_merge.py` (old files from fixtures), e2e `hermes auth list/reset/remove` |
| `hermes auth ...`, OAuth flows | contract snapshots (`contracts/cli/auth*`), fake OAuth server e2e for refresh |
| fallback chains, `auxiliary.*`, `fallback.*`, `model.*`, `providers.*` keys | contract snapshots + `test_model_route_switch.py` |
| context-length resolution | `test_model_context_length.py` + differential corpus vs base |
| plugin seams `register_transport`, `ProviderProfile` | bundled plugins load and register; wire snapshot |

## 7. Bug classes encoded (`tests/property/test_model_*.py`)

CRED-ENDPOINT-BINDING, URL-IDENTITY (shared with kernel), PROVIDER-ALIAS (above kernel), CTX-LENGTH, POOL-STATE-MERGE,
OAUTH-SINGLE-USE-REFRESH, READ-SURFACE-DIVERGENCE, ROUTE-SWITCH-STALE, PROFILE-SCOPE-ENV, AC1, AC4, AC6, AC12, AC15, AC16.

## 8. Facade kept for other subsystems

Old module paths that other subsystems import stay as thin re-exports of the new code until the lead merges everyone
(names measured with `rg` at base): `agent.auxiliary_client:{call_llm, async_call_llm, resolve_provider_client, ...}`,
`agent.credential_pool:{load_pool, CredentialPool, PooledCredential, STATUS_*, AUTH_TYPE_*, CUSTOM_POOL_PREFIX}`,
`agent.error_classifier:{classify_api_error, FailoverReason, ClassifiedError}`, `agent.model_metadata:{get_model_context_length,
estimate_*_rough, CHARS_PER_TOKEN, MINIMUM_CONTEXT_LENGTH, is_local_endpoint}`, `hermes_cli.runtime_provider:resolve_runtime_provider`,
`hermes_cli.auth:{PROVIDER_REGISTRY, ProviderConfig, ...}`. Exact lists are filled in per unit below.

## 9. Misaligned behavior fixed

- PROVIDER-ALIAS: `qwen`, `google`, `opencode`, `kimi`, `Claude` named different providers on /model, fallback, image
  routing and the runtime; all surfaces now answer `providers.table.canonical_id` (the runtime's answer: built-in rows, then
  plugin aliases). Kept on purpose: llama.cpp picker ids on /model, local-server names on image probes. (35f898b3d5)
- AC4: whitespace-only text parts and blank string messages got `cache_control` on envelope routes; one `_marker_slot`
  now serves planner and applier. Native wire unchanged. (542cfb5aee)
- Fallback chain identity compared base URLs with `.lower()`; now `Endpoint` equality. (35f898b3d5)
- AC16: a status-less "Unsupported parameter: 'max_tokens'" compressed (overflow word); now unknown/backoff as for the
  other status-less validation errors. A jinja template render failure under 500/502 retried the same failing request;
  now format_error as it already was with no status. (e0b9f72cc1)
- AC1/AC6/AC15 (c15871a2b4): see the commit; truncated tool-call prefixes are no longer closed and run.
- CRED-ENDPOINT-BINDING: a custom pool under `https://LAB.example.com/v1` now serves `https://lab.example.com/v1`. (bc5203b238)
- CTX-LENGTH (303c048737): dates read as versions, dead mixed-case keys, soft-separator spellings (triage above).
- llama.cpp with `/props`: the runtime `n_ctx` (what the server allocates) now wins over the listing's `n_ctx_train`, as
  the original llama.cpp probe and its tests intended; the original's /models step answered first. (303c048737, test 3fa5cc3be1)

## 10. Progress log

| Commit | Unit | Check |
|---|---|---|
| 8ca34f672c | D4 `providers/endpoint.py` + `test_model_endpoint_identity.py` | 4 props pass; broken variants (no default-port elision, no trailing-slash strip) fail |
| f40ca8c80c | U1 `import providers` 95 ms -> 20 ms (plugin host imported at discovery) | wire snapshot 115 pass; tests/providers 19 order-dependent failures identical at base |
| 35f898b3d5 | U5a one alias map (`providers/table.py`) | `test_model_provider_alias.py`; broken variant fails `'alibaba' == 'qwen-oauth'`; 779 old normalizer tests pass (1 pre-existing: trajectory_compressor deleted at base) |
| e9a48128cf | U1 test-double branches removed (`_ra()`, Mock checks, PYTEST_CURRENT_TEST) | wire snapshot 115 pass; `hermes -z` ok |
| 542cfb5aee | AC4 `_marker_slot` | `test_model_cache_markers.py` passes; fails on old code with the confirmed counterexample |
| 9504164ab9 | U5 one host -> api_mode table | wire snapshot |
| 9aa1e5ae02 | U5 one attribution-header constant | wire snapshot |
| 9c19bd8ea0 | U4a `providers/creds/store.py` owns auth.json, commutative `merge_health` | `test_model_pool_merge.py` (RuleBasedStateMachine, 3 pools) |
| d86822c3c2 | U4b a pick no longer writes auth.json (counts flush on next write / atexit) | 14.9 ms -> 0 per select |
| 65db81ac99, c60d32ee49 | U2 `providers/errors.py` one ordered rule table; `agent/error_classifier.py`, `auxiliary_error_policy.py` facades | `test_model_errors.py`, `tests/integration/test_model_error_corpus.py` (791 cases) |
| b74d37f019 | AC4 follow-up: marked part before a blank one | `test_model_cache_markers.py` |

## 11. Resume after host crash (run 2, 2026-12-10)

Uncommitted state at crash = three units: U4c creds (custom-pool URL identity, secret policy dedup, oauth/auth-store tests),
U6a wire ids/args/thinking (AC1, AC6, AC15), U3 metadata (`providers/metadata/`). `refs/salvage/model` keeps it.
`_refs/tmp/model-bench/wt-mine` was a benchmark copy of the U3 files (byte-identical except two debug-trace lines in
`providers/metadata/resolve.py` and `agent/turn_recovery.py`): nothing to bring over. `wt-base` = scratch tree for
old-test comparisons (detached, moved to 9aa1e5ae02 to compare creds tests).

| Commit | Unit | Check |
|---|---|---|
| e0b9f72cc1 | U2 fix: status-less validation text -> unknown, jinja render 5xx -> format_error (Hypothesis-found) | `test_model_errors.py` 8 random seeds pass; statusless sweep 0 disagreements; corpus 791 pass |
| bc5203b238 | U4c custom pools by Endpoint; secret policy once in `providers.creds.store` | broken variants: old `_norm_url` -> `None == 'lab'`; no in-lock re-sync -> 12 POSTs of rt-0. 665 creds/auth tests pass; auth tests equal to 9aa1e5ae02 |
| c15871a2b4 | U6a `providers/wire/{ids,args}.py`: AC1 one id projection (Anthropic + Responses), AC15 Complete/Truncated + number-preserving canonical, AC6 demoted thinking after the signed prefix | wire snapshot 115; old wire tests (59 files) same failures as bc5203b238; broken variants: no dedupe, repair-dropped-streams, float canonical, in-place demotion each fail. Touches agent lead's `message_sanitization.py`, `conversation_loop.py` (listed outside-my-paths) |
| 27c6bb9fdb | test helper `tests/lock_contention.py` follows the store lock to `providers.creds.store` | 81 tests using it pass |
| 303c048737 | U3 `providers/metadata/` (model_id, table, probe, resolve, store, codex, overflow, tokens, transport); `agent/model_metadata{,_http,_token_memo}.py` facades | probe count 18 -> 2 before first chat (`_refs/tmp/model-bench/probe_once.py`); property `test_model_context_length.py` (broken: no date strip, case-sensitive keys, no memo -> 24 req each fail); ctx differential 17,033 ids x 3 routes: 180 differ, all triaged (below); contract check PASS; wire 115 |

U3 differential triage (`python3 _refs/tmp/model-bench/ctx_diff.py all`, output `_refs/tmp/model/ctxdiff4.txt`):
dead mixed-case keys now live (deepseek-ai/DeepSeek-V3.2* -> 65,536; zai-org/GLM-5* -> 202,752); date read as version
(glm-5-2025..., grok-4-2026...); soft-separator spellings find their row (claude-opus4-6, glm5.x, qwen-3.x, minimax-m-3-0,
Nemotron-3_5; models.dev confirms); Venice `openai-gpt-5x` no longer substring-matches `gpt-5` -> 256k default (models.dev:
gpt-54 1M, gpt-52 256k). `glm-4.7-flashx` given its own row so it keeps 202,752.

Old tests still failing after U3 (patch targets moved; not mine to delete or mixed files; A8 says old tests are not
ported): gateway `test_session_hygiene` (7), `test_tui_context_breakdown_scope` (4), tools `test_multiplex_tool_cache_scope`
(1), hermes_cli `test_local_router_autoload` (4), `test_codex_credential_host_binding` (4E), `test_local_context_resolution`
(3), `test_custom_provider_context_length` (2), `test_codex_models` (2), `test_model_switch_context_display`,
`test_gmi_provider`, `test_context_switch_guard` (1 each), providers `test_profile_host_seams` (1), agent
`test_codex_daybreak` (12), `test_codex_service_tiers` (3), `test_astra_baseline_runtime` (3), `test_gpt62_support` (3),
`test_long_lived_cache_bounds` (3), `test_context_fallback_label` (7), `test_config_load_warning` (9E), `test_usage_pricing`,
`test_minimax_provider`, `test_codex_cloudflare_headers`, `test_budget_reasoning_details_exclusion` (1 each).
Pre-existing at base: `ty check providers/` 2 errors in `providers/base.py`/`plugin_reload.py` (same at 048d63d80b).

| 69ebcf2172 | U3b 21 model-stack files import `providers.metadata`; facade = 25 names other subsystems import | wire+property+integration 159 pass; 89 old files same as 303c048737 + 3 cases importing test-only names |

Line count, my paths (`_refs/tmp/model/scripts/myloc.py REV`): base 048d63d80b 84,872 (agent 58,548; providers 2,197;
hermes_cli 21,834; plugins 2,293) -> 69ebcf2172 84,541 (agent 53,288; providers 7,614; hermes_cli 21,349; plugins 2,290).
The units so far moved and fixed code; the size cut needs U5/U7 (runtime_provider* 2,872, auxiliary_* 10,346 lines).

| 77eff89b23 | READ-SURFACE-DIVERGENCE property (mutation half): `auth list` + `status` as processes over generated stores | passes 5 seeds x 6 examples; broken (load clears+refreshes) fails |

Measurement (U10 part), `hermes -z` vs `tests/e2e/fake_provider.py`, 5 alternating runs each, load avg ~4 on 24 threads
(`_refs/tmp/model/bench_z.txt`, `bench_z_lat.txt`; script `_refs/tmp/model-bench/probe_once.py`, `PROBE_LATENCY` env):
- metadata requests before first chat: base 18 every run, new 2 every run.
- localhost (0 ms per metadata request): first chat base median 7.94 s (6.11-9.12), new 8.76 s (6.80-10.02): noise.
  Limiter for both: `hermes -z` spawns the gateway runtime and polls it ready (`ensure_gateway_runtime` 7.2 s of 9.2 s in
  a cProfile, `_refs/tmp/model/scripts/prof_z.py`); localhost probes are not on the critical path.
- 300 ms per metadata request (a remote endpoint's round trip): base median 13.46 s (11.49-14.62), new 8.60 s (6.87-9.17).
- `select()` no longer writes auth.json: ~14.9 ms per model call -> 0 (d86822c3c2 message).

| 3fa5cc3be1 | integration `test_model_local_context.py`: 12 local server shapes over real HTTP | differential vs baseline (`_refs/tmp/model/localdiff/`): equal on all but llama.cpp with `/props` (intended fix, §9) |
| 7c81a95157 | rotation terminates: property over generated pools and 429/402/401 runs | broken (rotation ignores tried set) cycles k0,k1,... and fails |

State at end of run 2: tree clean, last commit 7c81a95157, side worktrees `model-bench/wt-mine` and `wt-base` removed.
Final checks at 7c81a95157: contract check PASS; property + integration + wire snapshot 185 pass (1 Windows-only skip);
ruff clean on every changed file; `ty check providers/` only the 2 pre-existing errors.
`hermes_core.endpoint` not yet on `rw/kernel-config` (no commits touch it): `providers/endpoint.py` stays the stand-in.
`rw/kernel`/`rw/kernel-config` NOT merged into `rw/model` (nothing here needs them yet; merging adds their history
before theirs lands).

Next (in order; each a commit):
1. U5 `providers/resolve.py`: frozen `RouteRequest -> Route` (provider, model, Endpoint, api_mode, CredentialRef,
   headers, source). Start from `hermes_cli/runtime_provider.py:resolve_runtime_provider` (1,441 lines) +
   `runtime_provider_custom.py` (1,013): port the ladder as a table of steps (pool row, explicit, config, env, profile);
   `resolve_runtime_provider` becomes `resolve(...).as_runtime_dict()` for old callers. Then move
   `agent/image_routing.py:_resolve_inference_api_key/_base_url` onto it (fixes the 2nd /v1/models probe: image routing
   probes keyless while the runtime sends OPENAI_API_KEY). Property tests: `test_model_route_switch.py`
   (ROUTE-SWITCH-STALE: resolve(state) == resolve(fresh(P)) over switch sequences), AC12 (client cache keyed by Route).
2. U7 aux on `resolve()`: `agent/auxiliary_client.py` (8,125) + 23 siblings (10,346 total). Its provider branches go;
   `complete(task, messages)` walks the aux chain through `resolve` and `REASON_ACTIONS`. Check: wire snapshot aux cells,
   `hermes -z` e2e, an aux fallback e2e with the fake provider returning 429 then 200.
3. U4 finish: one grant stored once (pool row authoritative; `providers.<id>` written from it, never read back);
   move `agent/credential_pool*.py` into `providers/creds/pool.py`; adopt `hermes_core.fs.FileLock` once kernel lands.
4. U6 finish: move `agent/transports/{chat_completions,anthropic,codex,bedrock}.py` into `providers/wire/`.
5. U8/U9, then U10 on a quiet machine (5 alternating runs each tree; `PROBE_LATENCY=0` and `0.3`).
