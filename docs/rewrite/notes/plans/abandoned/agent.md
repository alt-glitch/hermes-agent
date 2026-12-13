# Plan: agent core (`agent` lead)

Worktree `/home/dev/workspaces/_refs/wt/agent`, branch `rw/agent`, base `048d63d80b`.
Inputs: `notes/arch/agent-core.md` (survey), `notes/bugclasses/agent-loop-cache.md` (AC1-AC16),
`tools-skills-terminal.md` TS08/TS14, `cron-time-misc.md` MEM-1..3, `desktop-tui-state.md` T14.
Old code: `/home/dev/workspaces/_refs/hermes-baseline` (770108ef16).

A fresh agent can resume from this file plus the branch: units are ordered, each names what it
replaces and how it is checked; ticked units have their commit in the progress log (section 10).

## 0. Size and starting state

- `agent/` 532 py files, 182,859 lines; `run_agent.py` 1,627; `hermes_agent/` 700.
- Split of `agent/` (heuristic, file list in `plans/agent-files.tsv`): core (mine) ~84k lines / 211 files;
  model stack ~68k / 199 (model lead, their plan section 3); long tail for other owners ~25k / ~120.
- Baseline measurements (`_refs/tmp/agent-bench/bench_agent.py`, 5 alternating runs, both trees equal at base):
  `import run_agent` 1,063 ms in-process (1,044-1,577), 1,369 ms process wall;
  `hermes -z` one tool call via fake provider 7,129 ms (6,054-7,645), 18 metadata probes before the first chat request.
  In process: `AIAgent(...)` ctor 0.65 s, one tool-call turn 0.48 s (`_refs/tmp/agent-probe/inproc.py`).
- Base contract check: model lead reports 1 pre-existing difference (`home/layout.txt` gains `kanban.db`); re-verify.

## 1. Decisions

| # | Decision | Why / evidence |
|---|---|---|
| D1 | Split of `agent/` with the model lead = their plan section 3 verbatim. Everything in `agent/` they do not claim is mine, except: `redact*.py`, `redaction/` (kernel `hermes_core.redact`), `skill_utils/skill_commands/skill_bundles/skill_preprocessing/skills_index_delta` (tools lead claims them), and the long tail in section 8 (other owners). Proposed to the model lead as theirs: `acp_client.py`, `acp_openai_bridge.py`, `plugin_llm.py`, `usage_pricing.py`, `process_transport.py`, `output_budget_timeout.py`, `thinking_timeout_guidance.py`, `image_token_cost.py`, `local_prompt_progress.py`, `agent_init_ollama.py`, `turn_loop_errors.py` error copy (until agreed, I leave them in place). Relay/MoA are mine per their plan, to become plugins on their `ModelClient` seam. | one owner per file; mixed files are mine and call their API |
| D2 | The pure transcript rule (pairing + alternation + repair to a fixed point) stays in `session_rules/turns.py` because persistence (layer 1) repairs at DB load and cannot import `agent` (layer 3). `agent/transcript.py` owns every live mutation (`append_assistant`, `add_result`, `close_open`) and is the only agent caller of the shared rule. All other repair sites in `agent/` are deleted. | ARCHITECTURE layers; survey I1 lists 9 repair sites |
| D3 | `protect_last_n: 20` acting as an 8-message floor for the tail cut is intended: aec38855b5 ("using all 20 as a hard floor here would bring back the old large-tool-output case"). Kept. | git log |
| D4 | `compression.target_ratio` applies only to `tail_mode: legacy`: 6e5413844e made lean the default and states the legacy formula is the one that uses `target_ratio`. Kept. The config comment's "chunked digests ... a few extra summarizer calls" is stale (one aux call); reported to the config owner (`hermes_cli/config_defaults.py`). | git log |
| D5 | Iteration budget is per agent and per turn: e64d646bad replaced the shared budget with a fresh per-turn one; `spawn.py` passes `None`. The `iteration_budget` ctor parameter (overwritten every turn, no non-test caller) is removed; the "shared with subagents" docstring goes. Refunds are tokens: `consume() -> Charge`, `Charge.refund()` once; refunds per turn are capped at the cap itself, so a turn ends within `2 * max_iterations` calls. The duplicate `api_call_count < max_iterations` loop guard goes, so an `execute_code` refund really extends the turn (survey section 7 #2). | git log; AC13 |
| D6 | `PromptSnapshot` meta is persisted in `sessions.model_config["prompt_snapshot"]` (existing JSON column, no schema change); the text stays in `sessions.system_prompt`. Restore compares structured meta to the runtime; nothing parses prompt text. A row without snapshot meta (sessions from the old code) is rebuilt once, then persisted with meta. | db schema is a contract; no regex re-parse |
| D7 | `tools[]` is frozen at conversation start (lead's decision, also the tools lead's `ToolSurface`). The agent pins the surface in `sessions.tool_names` and restores it byte for byte; nothing appends mid-session; late tools are reachable through `tool_search`/`tool_call` and join next session. | AC3, TS08 |
| D8 | `/undo` invalidation and `/skills ... --now` both clear the persisted snapshot meta, so the next turn really rebuilds (one deliberate cache break). | survey section 7 #6, #7 |
| D9 | `hermes_agent/compat` stays: shims in `tools/`, `approval/`, `browser/`, `terminal_backends/`, `cron/` import it and belong to other leads. Listed for the lead to delete when every shim is gone. | conflict 11 |
| D10 | Keep every old module path that another subsystem imports today working until the merge (listed in section 9); inside my paths callers move to the new modules. | REWRITE.md rule 4 |
| D11 | Compression returns a `Compaction` that can only be built when `cost(after) < cost(before)`, from a pure planner over whole turns; every caller (auto, preflight, overflow, manual `/compress`, gateway hygiene) goes through it. | AC10, AC11, conflict 3 |
| D12 | Checkpoint store lock: blocking acquire with a timeout; on timeout the snapshot is reported (warning, not debug) and the dedup mark is not set, so the next call retries. | survey section 7 #11 |
| D13 | `agent/transcript.py` is functions over the message list, not a wrapper class: the list is the persisted format and the object gateway hooks, plugins and callbacks already hold by reference; a wrapper would need a list proxy at every one of those seams. Ownership is of the rule: pairing (`_Round.match`: exact spelling first, then shared alias), closing (`close_open`, `close_tool_tail`, `close_turn`), the send view (`paired`), `violations`. Producers that answer calls they know they did not run (`tool_executor._append_skipped_tool_results`, invalid-name results in `turn_tool_round`) stay producers; `close_turn` at turn exit and `paired` on send are the two guarantees. | survey I1; `messages` is shared by reference with hooks |
| D14 | `session_rules.turns.repair_message_sequence` (outside my paths, layer 1) changed minimally: passes repeat to a fixed point (AC2) and unanswered-call pruning counts results per call (a call repeated in a round is kept once per answering result, not every copy). | AC2 counterexamples in `test_agent_transcript.py` |

## 2. Core types (data first)

```python
# agent/transcript.py
class Transcript:                      # owns the live list (OpenAI chat dicts: the persisted format)
    messages: list[dict]               # read-only view for callers
    def append_user(msg) / append_assistant(msg) -> None   # refuses an illegal successor
    def add_result(call_id, msg) -> None                   # exactly one result per open call
    def pending() -> tuple[str, ...]                       # open call ids, in order
    def close_open(reason: CloseReason) -> int             # synthesize results for every open call; idempotent
    @staticmethod canonical(messages) -> list[dict]        # session_rules repair, fixed point
def violations(messages) -> list[str]  # pairing / alternation / leading-tool / dup ids; used by tests and asserts

# agent/iteration_budget.py (path kept)
class Charge: refund() -> bool                    # once; refunds per turn capped at the cap
class IterationBudget: consume() -> Charge | None; remaining; used; refunds
def refund_iteration(agent) -> bool               # refunds agent._iteration_charge

# agent/prompt/snapshot.py
@dataclass(frozen=True) class PromptMeta: model, provider, session_id|None, cwd, device, platform, refresh_epoch,
                                          stable_len, plugin_sections: tuple[(name, text)], version
@dataclass(frozen=True) class PromptSnapshot: text, meta;  def static_prefix(); to_json(); from_json()

# agent/turn/state.py
class Phase(Enum): ADMIT, PROLOGUE, ITERATE, PREPARE, ASSEMBLE, PREFLIGHT, CALL, INTAKE, TOOLS, TEXT, FINALIZE
@dataclass(frozen=True) class Continue; Restart(kind: RestartKind); End(reason: str, result: dict)
Outcome = Continue | Restart | End

# agent/compression/plan.py
@dataclass(frozen=True) class Turn: start, end (indices of a user turn and its complete tool rounds)
@dataclass(frozen=True) class CompactionPlan: head_end, tail_start, protected (tuples)   # pure, from messages + config
@dataclass(frozen=True) class Compaction: messages, cost_before, cost_after   # __post_init__ asserts after < before

# agent/config.py
@dataclass(frozen=True) class AgentConfig: compression, delegation, memory, checkpoints, prompt, ... (parsed once)
```

## 3. Modules (target shape, budgets)

| Module | Job | Budget |
|---|---|---|
| `run_agent.py` | `AIAgent` facade: ctor -> `AgentConfig`/callbacks, public methods, no mixins/forwarders | 500 |
| `agent/transcript.py` | Transcript, violations, close_open (I1, I3) | 400 |
| `agent/iteration_budget.py` | iteration budget with charge tokens | 100 |
| `agent/turn/` | `state.py` (Phase/Outcome), `loop.py` (driver), `attempt.py`, `request.py`, `finalize.py`, `control.py` (interrupt/steer inbox) | 2,100 |
| `agent/turn/recovery/` | one module per error family dispatched by the model lead's `REASON_ACTIONS` | 1,500 |
| `agent/tools_run.py` | segment planner, one pool, heartbeat, guardrails, checkpoint hook | 900 |
| `agent/prompt/` | section table, guidance, context files, skills index, env probe, snapshot build/restore/persist | 1,700 |
| `agent/cache/` | TTL rule and tier, status-bar clock (markers are the model lead's) | 500 |
| `agent/compression/` | config, guard, pure plan, prune, summarize, engine + `ContextEngine` ABC, one orchestrator, manual | 2,400 |
| `agent/delegate/` | config, routes, spawn, run, batch, background ledger, resume; one `SubagentState` | 2,300 |
| `agent/checkpoints/` | git store, blocking lock with timeout, manager, prune | 1,000 |
| `agent/memory/`, `agent/fork.py` | memory snapshot/provider holder; one fork primitive for review, /btw, plugin forks | 2,000 |
| **Total (my part)** | | **~15.5k** |

## 4. Units (ordered; each replaces old code in the same commit)

- [x] U0 Plan, baseline measurements, base contract check, facade inventory (section 9).
- [ ] U1 Subtraction: test-patch surfaces (`_ra()`, `lazy_forward`, `isinstance(x, Mock)` in my files), dead
      modules and functions with no production caller (`rg -w`), `interrupt_compat`, `stream_single_writer` if
      unclaimed, comment archaeology in files I touch. Check: contract check.
- [x] U2 Import time (partial: 239 ms; rest needs U9 mixins gone): `import run_agent` imports no `tools.schemas`, MCP SDK, fastapi, uvicorn, lsp, display; no
      `.env` load or `_early_recovery` at import (moves to ctor / entry). Check: `-X importtime`, bench.
- [x] U3 `agent/transcript.py` + AC2 fix (`repair_message_sequence` fixed point, idempotent) + replace the agent
      repair sites (`close_interrupted_tool_sequence` x5, `_append_skipped_tool_results`, `turn_tool_round`,
      `sanitize_api_messages` pairing, `cc._sanitize_tool_pairs`); turn exit closes open calls in one `finally`
      (AC8). Check: `tests/property/test_agent_transcript.py` (AC1 agent side, AC2, AC8), contract check.
- [ ] U4 Compression planner: pure `plan.py` over whole turns, `Compaction` never grows, summary placed as a
      user-turn field, pending call keeps its real result, no leading tool call, every caller (incl. gateway
      `session_mutation_compress`) through one orchestrator; restart bound effective. Check:
      `tests/property/test_agent_compression.py` (AC10 with the four confirmed shapes as `@example`, AC11).
- [x] U5 Budget ledger (AC13, D5). Check: `tests/property/test_agent_budget.py` (RuleBasedStateMachine).
- [x] U6 Checkpoint lock (D12) + dedup per turn as documented: b53b8c9e17 store module + blocking lock (5 s,
      `StoreBusy`, warning, dedup mark not set), 404cd58188 held-lock integration test
      (`tests/integration/test_checkpoint_store_lock.py`, broken variants `_refs/tmp/agent-broken/checkpoints.txt`),
      f594f21ae4 docs. checkpoints 2,964 -> 1,815. Pending (turn file): move `_checkpoint_mgr.new_turn()` from
      `turn_iteration_prep` (every iteration) to turn start (once per user turn, c1775de56f and the docs) -> U7b. Check: integration test with a held lock.
- [x] U7 `PromptSnapshot` + session tool pin (D6, D7, D8): build once, persist meta, restore byte for byte, no
      regex; delete `_stored_prompt_matches_runtime` text parsing, `reconstruct_static_prefix`,
      `restore_plugin_prompt_sections`; `/undo` and `/skills --now` do what they say. Check:
      `tests/property/test_agent_prefix.py` (AC3/TS08 agent side: RuleBasedStateMachine over turns, resume,
      eviction, check_fn flips, memory writes, clock), e2e resume through fake provider, contract check.
- [ ] U7b tools[] frozen for the session (D7, A3, formal `cache_prefix` design rule; the tools lead's U11
      51af4ab543 on `rw/tools` asks for it): delete the between-turns refresh
      (`turn_context._refresh_mcp_tools_between_turns`, the merge/append half of `agent/tool_snapshot.py`, the
      in-process `_PINNED_SNAPSHOTS` generation freeze), keep `/reload mcp` and compression as the resets,
      pass `pinned=agent.valid_tool_names` in `tool_executor._tool_search_scoped_names`. Check: add "tool
      registered between turns" and "check_fn flips" rules to `test_agent_prefix.py` (fail before, pass after).
      Waits for U8 (turn_context is the turn worker's file meanwhile).
- [ ] U8 Turn state machine: `Phase`/`Outcome` replace `_LoopState` + `_run_phase` reflection + 27 verdict
      classes + `TurnRetryState`; steer inbox consumed at one point (AC9). Check: contract check; property tests
      through the real loop with the fake provider (`tests/property/test_agent_loop.py`: generated interleavings
      of interrupt, error, truncation, compression, tool failure; pairing, alternation, prefix stability, steer
      exactly once).
- [ ] U9 `AgentConfig` parsed once; mixins become collaborators; `agent_runtime_helpers` grab-bag dissolved.
- [ ] U10 Delegation: one `SubagentState`, one store, one completion CAS (AC14); one fork primitive (review,
      `/btw`, plugin forks). Check: `tests/property/test_agent_subagent.py`, e2e `delegate_task` via fake provider.
- [x] U11 (partial) Memory: 038c3ce689 MEM-3 fixed (tags found in `text.lower()` positions applied to the original
      text: `İ` before a recall span leaked it) + `tests/property/test_agent_memory.py` (split invariance, no leak,
      real agent through the fake provider; broken variants `_refs/tmp/agent-broken/memory.txt`); 2a67a9809b one
      external provider, the "builtin" branches gone, `on_turn_start` gets the typed instruction. MEM-2 not fixed:
      needs `skill_commands` (tools lead) to stamp `typed_ask`, then the manager drops `_strip_skill_scaffolding`.
      T14 agent side moves to U4.
- [ ] U11 (original text) Memory classes MEM-1..3 where they fall in my paths (`memory_context` scrubber, typed ask), T14 agent
      side (stable conversation id across compression rotation). Check: property tests.
- [ ] U12 Measurements both trees, loc rows, ruff/ty, report.
- [ ] U13 Prompt and cache modules to `agent/prompt/` and `agent/cache/` (prompt_builder 1.8k, system_prompt 0.9k,
      prompt_cache_lifecycle/ 2.0k, prompt_cache_clock 0.9k, tool_snapshot 0.5k, skills index): section table,
      one snapshot path, cache TTL/tier/clock; warmer, route learning, edge compaction, divergence telemetry
      (~2.5k, survey bloat #9) cut to what a user can observe. Check: prompt surface test, contract check.
- [ ] U14 Subtraction pass over the grab-bags left after U8/U9 (`agent_runtime_helpers` 3.2k, `client_lifecycle`
      1.3k, `message_sanitization` 1.1k keeping c15871a2b4's fixes, `session_persistence`, `runtime_session_*`).

## 5. Contracts and how each is tested

| Contract | Test |
|---|---|
| System prompt text/order, `tools[]`, params per surface | `contracts/turns/*` via `scripts/contracts/capture.py check`; `tests/ci/test_prompt_surface.py` (9 surfaces) |
| Prompt-cache prefix within a conversation | `contracts/turns/*/prefix.txt` (no VIOLATION); `tests/property/test_agent_prefix.py` |
| Wire message shapes per provider | `tests/fixtures/provider_wire_snapshot*.json` (model lead's test; I keep the fixtures and run it) |
| Final transcripts | `contracts/turns/*/final-messages.json` |
| Persisted session format and markers (`SUMMARY_PREFIX`, legacy prefix, `_TOOL_CALL_ARGUMENTS_CORRUPTION_MARKER`, ...) | strings kept verbatim; e2e resume test reads an old-format session |
| Result-dict keys | e2e `tests/e2e/test_agent_oneshot.py` asserts the key set of `run_conversation` |
| `AIAgent(...)` ctor args and callbacks | facade kept (section 9); e2e constructs with the gateway/CLI/TUI argument sets |
| `compression.*`, `delegation.*`, `memory.*`, `checkpoints.*` keys and defaults | read through one parser; contract `config show` |
| `ContextEngine`, `MemoryProvider` plugin seams | bundled plugins load; integration test drives a custom engine |

## 6. Bug classes to encode (`tests/property/test_agent_*.py`)

Mine: AC2, AC3 (agent side), AC5, AC7, AC8, AC9, AC10, AC11, AC13, AC14, TS08 (agent pin side), MEM-1..3 (where in
my paths), T14 (agent side). Model lead: AC1 (wire projection), AC4, AC6, AC12, AC15, AC16; AC1's agent half
(pairing in the stored transcript) is in `test_agent_transcript.py`. TS14 lives in `terminal_backends/` (exec
lead); my side is delivering a completion into the transcript once.

## 7. Misaligned behavior fixed (filled as units land)

| # | Was | Now | Unit |
|---|---|---|---|
| M1 | `import run_agent` loaded `.env` and ran `_early_recovery` at import (side effects at import, 1.06 s) | `.env` loads once when the first `AIAgent` is built; recovery belongs to entry points (`hermes_cli.main`, gateway) which already run it | U2 |
| M2 | `repair_message_sequence` not idempotent: dropping an orphan result left two assistants adjacent until a second call (AC2) | passes run to a fixed point; second call repairs nothing | U3 |
| M3 | `repair_message_sequence` kept every copy of a call id repeated in one round once any result answered it (two calls, one result) | each result keeps one call | U3 |
| M4 | send-path pairing keyed calls by `min(id variants)`: `a` and `a|x` collided, the second call's result was shown as the first's; `call_1` + `call_1|fc_2` lost a pair (AC1 agent side) | exact spelling first, then shared alias, one result per call | U3 |
| M5 | tool-name repair on the send path wrote `msg["tool_calls"]` into the caller's dicts (AC5) | copy on write; 20k fuzzed histories leave input unchanged | U3 |
| M6 | closing an open tool tail was a call 5 exit paths had to remember (AC8) | the same 5 paths keep their wording; `run_conversation` closes any open round and bare tool tail on every exit | U3 |
| M7 | `IterationBudget.refund()` needed no matching consume; refunds unbounded (AC13) | `consume() -> Charge`, `Charge.refund()` once, refunds capped at the cap | U5 |
| M8 | `execute_code` refund never extended a turn (loop also checked `api_call_count < max_iterations`) | the budget alone bounds the loop; turn ends within `2 * max_iterations` | U5 |
| M9 | `iteration_budget` ctor parameter overwritten every turn; docstring said "shared with subagents" | parameter removed (only caller passed `None`); per-turn budget documented | U5 |
| M10 | compression restart did `retry_count += 1` "so it can't loop forever", reset before any read | dead increment removed; the bound that holds (`compression.max_attempts` per stretch without a response) named at the site | U5 |

## 8. Long tail in `agent/` for other owners (left in place and working)

lsp/ (tools), pet/ + display + terminal_image + markdown_tables + status_output + context_breakdown + usage_gauges
(hermes_cli display), onboarding*, verify/, learning_* (hermes_cli), monitoring/, completion_notices/, managed_worker,
notification_presentation, battery/sleep_clock/idle_schedule/periodic_scheduler (gateway), credits_tracker, billing_*,
account_usage*, subscription_view, portal_tags (providers/billing), insights, trace_upload, trajectory, title_generator
(sessions), shell_hooks, outbound_webhooks, verify_hooks (hooks), curator* (skills), *_provider/*_registry for
image_gen/video_gen/web_search/tts/transcription/browser/terminal_env (plugin host), i18n* (hermes_cli),
kanban_* (cron), bot_chain (bots), estop (tools), voice_turn_route (speech), user_device_prompt (desktop),
terminal_approval_batch (approval), file_safety (tools file).
`runtime_session_*` was first classified dead; it is the worker-process session store that `subagents/` (mine),
`gateway/session_context.py` and `terminal_backends/process_registry_*` use, so it is mine (U10).
Exact rows: `plans/agent-files.tsv` column `owner`.

## 8a. Resume after the host crash (2026-12-10, second run of this lead)

- In-flight state found: U7 nearly done (lead), a compression worker's unwired pure modules
  (`agent/compression/{plan,cost,compaction}.py`, 462 lines), a checkpoint worker's half-switched
  `store.py`/`pruning.py`, `tests/property/test_agent_loop.py`. U7 finished and committed (f2d9aaaa42): the
  first-turn row now carries the snapshot meta (`_session_row_model_config`), forks keep their inherited
  stable tier, `violations()` accepts the documented mid-turn steer row.
- The unwired compression modules are parked at `_refs/tmp/agent/compression-wip/` (also in
  `refs/salvage/agent`): U4 restarts from them once U8 has landed (the turn worker owns the compression call
  sites in `turn_preflight*`, `turn_overflow`, `turn_context_compaction`, `turn_proactive_prune` meanwhile).
- Wave 1 (2 children max, briefs in `_refs/tmp/agent-briefs/`): `turn.md` (U8, turn state machine, owns
  `conversation_loop.py`, `turn_*.py`, `interrupt_*.py`, new `agent/turn/`) and `checkpoints-memory.md` (U6
  finish + U11). Lead meanwhile: U13/U14 subtraction in files outside both sets. Wave 2: U4 compression,
  U10 delegation; then U9 (AgentConfig, mixins) once U8 is in.
- Merged `rw/kernel-config` (with `rw/kernel`) into `rw/agent` (7847a3281f, clean): `hermes_core.config` is
  available for `AgentConfig` (U9). Contract check after the merge: only the known flaky kanban.db pair.
- Prompt surface check on this host: `tests/ci/test_prompt_surface.py` fails here on base too (WSL host: its
  scrubber leaves `Host: WSL ...` and the WSL paragraph). The check used instead is
  `_refs/tmp/agent/ps_check.sh`: this tree's render diffed against the baseline's render on this host
  (`_refs/tmp/agent/ps-base/`); identical after U7.
- Outside my paths, noted for the overall lead: of the 9.2 s one-shot `hermes -z`, about 7.2 s is the command
  starting and polling a gateway runtime (`ensure_gateway_runtime`, measured by the model lead), not model
  probing and not the agent core; the agent's share is the ctor (0.65 s) and the turn (0.48 s in process).

## 8b. Workers and pending integration (first run; superseded by 8a)

Running in the same worktree, disjoint file sets (briefs `_refs/tmp/agent-briefs/{common,compression,delegation,checkpoints-memory}.md`):
compression (U4 + T14 agent side), delegation (U10), checkpoints + memory (U6 + U11). After each report:
read the diff, re-run the property tests and the contract check, tick the unit, log it here.
Pending on the compression worker's result (do after it lands):
- compression rebuild/in-place/rotation paths persist the prompt through `prompt_snapshot.persist` (today
  `update_system_prompt` alone: the next fresh agent finds meta whose `text_sha` does not match and rebuilds once more);
- `conversation_compression` child-prompt reuse calls `_stored_prompt_matches_runtime` (regex over prompt text):
  switch it to `prompt_snapshot.load` + `stale_fields`, then delete `_stored_prompt_matches_runtime`,
  `surface_switch.runtime_host_value`/`split_runtime_boundary` (keep `identity_line_value`: hermes_cli observability imports it).
Deferred to U8: `turn_api_call._should_stream` returns False for a `unittest.mock.Mock` client (survey section 7 #13);
deleting it breaks every old test that drives a turn through a MagicMock client, which U8 replaces anyway.

## 9. Facade kept for other subsystems

`plans/agent-facade.tsv` (generated by `_refs/tmp/agent-facade/facade.py`, ast walk, tests excluded): 136 of my
modules are imported from outside my paths; columns: module, name count, names, importing areas. Largest:
`agent.subagents.background` (27 names), `agent.conversation_compression` (23), `agent.turn_failure_copy` (22),
`agent.agent_runtime_helpers` (21), `agent.message_metadata` (17), `agent.message_sanitization` (15),
`agent.context_compressor` (12), `agent.delegation_context` (11), `agent.prompt_builder` (11).
`run_agent`: `AIAgent`, `_StreamErrorEvent`, `_quietly`, `cleanup_browser`, `cleanup_vm` (the last two served by
module `__getattr__` so the import stays cheap). Rule: a module on this list keeps its path and those names until
its importers move; everything else in it may change.

## 10. Progress log

(commit, unit, check result)

- U0: plan, `agent-files.tsv`, `agent-facade.tsv`, bench `_refs/tmp/agent-bench/before.txt`, base contract check: 2 pre-existing kanban.db diffs (EXTRA `db/kanban.db.sql`, DIFFERS `home/layout.txt`).
- U2+U3+U5 (abd5965edf, first commit): `import run_agent` 239 ms cumulative (`-X importtime`), was 1,543; contract check 2 pre-existing diffs only;
  property tests `test_agent_transcript.py` (4), `test_agent_budget.py` (1); each fails on a broken variant
  (`_refs/tmp/agent-broken/{transcript,budget}.txt`); tests/agent + session_rules + hermes_agent: all pass except 8 files
  that fail identically on base (missing `acp`, `keyring`, deleted `evals/`, `batch_runner`; pool revert; acp compress preview).
- U7 (f2d9aaaa42): contract check PASS (a later run showed only the known flaky kanban.db pair);
  `test_agent_prefix.py`, `test_agent_loop.py`, `test_agent_transcript.py`, `test_agent_budget.py`, e2e
  `test_agent_prompt_snapshot.py` pass; broken variants `_refs/tmp/agent-broken/prefix.txt` (restore ignores
  the snapshot; rebuild request only invalidates: both fail) and `loop.txt` (steer delivered twice fails; the
  AC8 no-close variant passes the loop test because no generated exit leaves a call open, as the formal model
  predicts: AC8 stays covered by `test_agent_transcript.py`). Old mock tests of the deleted regex restore
  deleted (`test_system_prompt_restore.py`, 7 functions in 3 files).
  LOC after U7: `agent/` 183,114 (base 182,859), my files 87,477 + `run_agent.py` 1,548 (base 87,216 + 1,627).
- U7 follow-ups: 83df435008 (compression rotation and in-place paths store the snapshot meta: without it the
  next fresh agent rebuilt once more after every compaction; `test_session_prompt_refresh` rotation case red ->
  green), 9c31d1c640 (Bot Chat capability epoch probed before the no-snapshot rebuild; rebuild flag and snapshot
  slot initialised in the defaults table).
- Old suite `tests/agent/` + `tests/session_rules` + `tests/property` at f2d9aaaa42 (11,330 tests, -j 4,
  `_refs/tmp/agent/tests-u7.txt`): every failure triaged. Pre-existing on base (`_refs/tmp/agent-base`):
  `test_deadline_fork_race`, `test_turn_usage_log_line`, plus the known acp/keyring/evals/batch_runner/pool-revert
  set. Mine, fixed above: prompt restore/refresh/bot-chat/workspace-replay cases. Left to the U8 worker (its
  files; mock tests of turn internals): `test_codex_reasoning_only_streak` (patches the removed
  `run_agent.IterationBudget`), `test_empty_response_fallback_refund` (asserts the old `budget.refund()` call).
  U6 worker's in-flight files: `checkpoints/test_checkpoint_size_cap`, `test_rollback_all_directories`.
  Outside my paths, arrived with the `rw/kernel-config` merge: `tests/agent/test_skill_utils.py` (3 config-parse
  counting tests; `skill_utils` is the tools lead's) — for the kernel-config/tools leads.
- U6+U11 (worker, b53b8c9e17..2a67a9809b): see the unit lines. LOC after: `scripts/metrics/loc.py` `agent` source
  176,276 (base 182,859); my paths (agent-owned `agent/*.py` + new agent files + `run_agent.py` + `hermes_agent/`,
  `_refs/tmp/agent/myloc.py`) 85,917 (base 89,543). U8 in progress (2 commits so far).
  Outside my paths noted by the worker: `hermes_core/config/table.py` comment (checkpoint trigger wording);
  `tests/hermes_cli/test_mac_clt_git_guard.py` 2 failures from the kernel dropping `platform=` from
  `resolve_usable_git` (kernel lead).
- Wave 2a: delegation worker (U10, `delegation.md`) started after U6/U11 finished.
- COMMON.md now requires every started agent to run `model: "opus"`, `effort: "high"` (not xhigh/max): set on
  every spawn from here on (the U8 and U10 workers were started before the rule appeared).
