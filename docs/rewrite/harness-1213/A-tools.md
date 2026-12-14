# Harness invariants, theme A (tool calls, items 1-13): the rewrite audited against main

- **Auditor key:** A-tools. Read-only audit, 2026-12-13.
- **Rewrite:** `/home/dev/workspaces/hermes-agent` at `fbc89073df` (rewrite/first-principles).
- **Main:** `_refs/hermes-baseline` at `770108ef16`.
- **Scratch:** probes, scratch tests, the mutant runner and captured output are in `/home/dev/workspaces/_refs/tmp/harness-1213/A-tools/`.
- **Paths:** `src/hermes/...` is the rewrite. Any other path is main, relative to the baseline root.

## Summary

| # | Invariant | Status | One line |
|---|---|---|---|
| 1 | Batching / code mode | partial | `execute_code` (a session kernel, 7 sandbox tools, 50 calls per cell) and `tool_call` connector batches exist. Main's iteration refund for rounds that are only execute_code was dropped. There is no general code mode yet. |
| 2 | Parallelizing independent reads | partial | Each round is all-or-nothing (`turn.py:568`). Main's segment planner (271a9d8ec6) and path roles (cb1e059a98) are gone. Every deferred or MCP call goes through `tool_call`, which is never parallel-safe, so MCP's `parallel` opt-in is dead by default. |
| 3 | Keeping dependent writes in order | holds-unproven | One non-parallel-safe call makes the whole round run one at a time, in emission order. No repo test fails when ordering breaks. A scratch E2E test goes red 3 times out of 3 under a forced-parallel mutant, which also produces a torn read. |
| 4 | Resuming after multiple tool calls in one reply | broken | Resuming a two-call round works, both completed and crashed mid-round (property test plus scratch E2E). But a reply whose calls share one id (llama.cpp) or have blank ids kills the turn with a raw `IllegalAppend` traceback. Main renames the duplicate (`call_0_d2`) and finishes. |
| 5 | Telling the model which argument failed | partial | Missing required arguments are named, and deferred calls get a JSON Schema path and constraint. Direct calls get no type, enum or range check, so a bad value is ignored or crashes the handler with a TypeError that names no argument. Closed-schema MCP and plugin tools run with undeclared arguments; main refuses them (ce029b91f8). |
| 6 | Telling it how far over the size limit | partial | Most limits state both the size and the limit. The spill notice gives the size but not the threshold, skill name and description give only the limit, and todo drops items past 256 silently. All of this matches main. No test pins the spill notice's numbers. |
| 7 | Validating rules that don't survive JSON Schema conversion | partial | Validation runs on the served, strict-rewritten schema. A root `oneOf`/`anyOf`/`allOf` from an MCP server is therefore never checked, and an MCP `maximum` is waived as if a built-in handler enforced it (main limits that waiver to built-ins). Built-in cross-field rules live in each handler plus string-set tables (`ArgRules`). |
| 8 | A missing tool is a tool error, not a dead session | holds-unproven | Unknown, unported and unreachable tools become `UNKNOWN_TOOL`/`ERROR` results and the turn continues. The dispatch half is proven (its test goes red under a mutant). The turn half is proven only by `capture.py check --only turns`, which the suite does not run. (Malformed call ids are item 4.) |
| 9 | Tool discovery never starts an OAuth flow | holds-unproven | Discovery only reads and refreshes tokens. `authorize()` has only explicit callers (`manage_connections`, `hermes mcp login`, the RPC login). No test points discovery at a server that answers 401. |
| 10 | Paginating the tool catalog | holds-unproven | MCP `tools/list` follows `nextCursor` for up to 50 pages; a scratch paging server showed 11 tools across 4 pages. The repo's test server never paginates, and hitting the page cap is silent (main logs it). |
| 11 | Loading rarely used tools on demand | holds-and-proven | `tool_search`, `tool_describe` and `tool_call` sit over a pinned surface. The bridge test goes red when the catalog is emptied. A lazy-MCP test failed in one full-file run (one line below). |
| 12 | Per-tool and total token budgets (where enforced) | partial | Per result: the spill in `dispatch.run`, the read_file char budget, the terminal window, execute_code's 50 KB, MCP `result_chars`. Main's per-round total (`enforce_turn_budget`, 200k chars or 30% of the window) and its context-scaled per-result cap (#23767) have no counterpart. |
| 13 | Full instructions only when a tool is first used | broken | First use works: a deferred tool gets a one-line catalog entry and its full schema from `tool_describe`; a skill gets an index entry, then `skill_view`, then an "unchanged" stub on repeat. After compaction removes the content, a repeat read_file or skill_view still answers "unchanged, see the earlier result" (proven by a scratch E2E test). Main's progressive subdirectory hints are absent, and MCP server `instructions` never reach the model. |

### Worst for users

1. **Reused or blank tool call ids crash the turn.** A provider that reuses one id within a reply (llama.cpp sends a constant id; some proxies send none) gets a raw Python traceback from `hermes -z`, and the turn is lost every time. Main renames the duplicate and completes. Seen live on both trees (`cli1/`, `cli2/`).
2. **Re-reads after compaction return nothing.** read_file and skill_view keep their "unchanged" stubs, so the model is told to "refer to the earlier result" that compaction removed. Main resets both caches on compression (2a3a7e6f53, e3f8347be3).
3. **No total budget per tool round, and no cap scaled to the model's window.** A burst of large parallel reads can push one request past a small model's context. Main's `enforce_turn_budget` plus `budget_for_context_window` (#23767, 614fddb694) exist for exactly this.
4. **Argument validation is weaker than main and inconsistent between paths.** Direct calls get no type, enum or range check (the model sees Python TypeErrors). Closed-schema MCP tools accept misspelt argument names when tool search is off. MCP maximums are never enforced locally.
5. **Lost concurrency.** One unsafe call serialises the whole round, and every deferred or MCP call runs serially through `tool_call`. These are the regressions main fixed in #64460 and its deferral fixes; the MCP `parallel: true` opt-in does nothing by default.

### Housekeeping seen while auditing (one line each)

- **`test_stock_cli_surface_equals_the_old_code` is red at HEAD on this host.** The `computer_use` row is missing from `tools[]`. Cause established: `runtime.cua_driver(home, env)` returns None under `n.sh` (probe `probe_cua.py`), because the test home has no pm-installed driver and `HERMES_RUNTIME_DIR=_refs/baseline-runtime` has no `facts.json` for the fallback at `tools/runtime.py:31-46`. `computer_use_available` therefore drops the tool, while the golden was captured on a host where the driver resolved. It is availability that depends on the host, not a theme-A regression. Still, the test hard-codes one host's tool set. `capture.py check --only turns` shows the same 6 tools.json diffs, and every `final-messages.json` matches.
- **`test_lazy_server_is_offered_from_the_schema_cache_and_starts_on_its_first_call` looks flaky.** It failed in one full-file run (`FileNotFoundError: cache/mcp_schema_cache.json`), passed in the next full-file run and twice alone. That suggests the schema-cache write races `hub.close()`.
- **The `capture.py check --only turns` E2E contract is not run by the suite.** `tests/integration/test_cli_entry.py:66-90` reuses `contracts/` only for `outputs` and `cli` help text, never `turns`. It is the only turn-level proof for items 3 and 8.
- **The rewrite hand-writes its MCP client** (`src/hermes/tools/mcp/client/*`; the whole `tools/mcp` package is about 5k lines, and no `import mcp` appears anywhere in it). SPEC W6 says "MCP on the `mcp` SDK". This is outside theme A; noted for the W6 owner.

---

## 1. Batching tool calls / code mode (audit what exists; questions for the code-mode designer)

**Main**
- **`execute_code` is programmatic tool calling** (`tools/code_execution_tool.py:1-60`). The model writes Python that calls Hermes tools over RPC (a Unix socket locally; request files polled through `env.execute()` on remote backends). Only stdout comes back.
- **Limits and toolset:** `SANDBOX_ALLOWED_TOOLS` is web_search, web_extract, read_file, write_file, search_files, patch and terminal (`:41`). `DEFAULT_MAX_TOOL_CALLS = 50`, `DEFAULT_TIMEOUT = 300`, stdout capped at 50 KB with a 40/60 head/tail split and a spill to `cache/exec` (`:46-50`, ae8c976032).
- **Session kernels:** one persistent kernel per (task, mode, interpreter, cwd, tool set), state kept across cells, `reset=true` (b39d76d902). Made the only mode in #96787.
- **History:** born as 783acd712d ("reducing the number of round trips"). 214 commits touch the file and 52 touch `code_kernel.py`.
- **Iteration refund:** a round whose only tool was execute_code refunds the iteration budget (`agent/turn_tool_round.py:214-217`: "cheap RPC-style calls shouldn't eat the budget"). b39d76d902 names this as the reason persistence mattered.
- **Batch bridge:** `tool_call` takes `calls[]`. Only connector entries may be batched (one remote batch, idempotency key per dispatch); local entries must go one at a time.

**Rewrite**
- **`src/hermes/tools/exec/code/`** has the same shape: `handler.py` (settings and guard), `kernel.py` (one child per conversation, NDJSON frames behind a sentinel, the cell's tool calls answered in the calling thread), `calls.py:20` (the same 7 `SANDBOX_TOOLS`, a budget of 50, then the same `run()` a direct call takes, with `programmatic=True`), `output.py` (50 KB stdout, 5 MB spill), and `remote*.py` (remote kernel plus a per-call fallback).
- **The approval guard is `Kind.CODE`** (`dispatch.py:323-330`).
- **Tool calls from a script are served one at a time.** One selector loop in the calling thread answers the frames.
- **Batch bridge:** `tool_call` `calls[]` is parsed in `tool_search.py:592-636`. An all-`connectors__` batch goes to `_hosted` (`dispatch.py:360-386`), at most `bridge.LIMIT`. More than one local entry is refused with `_one_at_a_time` (`tool_search.py:638`), which restates the valid call.
- **No iteration refund.** `turn.py:328` does `state.api_calls += 1` on every request. Nothing refunds a round that was only execute_code; `grep -i refund src/hermes/agent` finds nothing, and no REASONS or DECISIONS row records the drop.

**Tests:** `tests/integration/test_tools_code.py` and `test_tools_code_remote.py` cover execute_code. The theme-A point (round trips saved, budget) has no test.

**Status: partial.** The REPL exists at parity, but the refund was dropped and there is no general batching beyond connectors.

**What the code-mode design must decide** (for the separate design agent):
1. **Surface.** Which tools are callable from code: today's 7, every tool on the pinned surface, deferred and MCP tools, connectors? How is the typed API generated: from `ToolSpec` schemas into Python stubs or TypeScript declarations, and pinned with the surface so cache bytes don't move?
2. **Language and runtime.** Python kernel (today) or a JS isolate (Cloudflare, Claude Code)? Local child, remote backend, or both? What about Windows?
3. **Approvals.** One approval for the script or one per inner call (today: `Kind.CODE` for the script, then each inner terminal or write goes through its own guard)? How are inner approval requests batched and shown (item 39)?
4. **Parallelism inside a script.** Today frames are answered serially. Should `asyncio.gather` from code run reads concurrently under the same read/write claims as item 2's planner?
5. **Budgets.** Inner calls per cell (50); output caps for an inner result read by code, not the model (today `programmatic=True` skips read dedup and char budgets); what reaches the model (stdout only?). Does a code-only round refund the iteration (main: yes)? How do inner tool tokens count in metering?
6. **Transcript and display.** Do inner calls appear as tool rows the user can see and resume (one `ToolFinished` per inner call?) or only as the cell? Checkpoints and mutation records for inner writes (`state.mutations.record` only sees the outer call today)?
7. **Cancellation and timeouts.** Stop kills the kernel tree today, and state is lost. Is there a partial-result contract? What about an inner call that was started when stop arrived (item 26)?
8. **State lifetime.** Kernel per conversation, reset on compaction? Delegated children keep their interpreter (`ToolContext.delegated`). Who owns teardown (`ConversationState.on_close`)?
9. **Prompting.** When does the model choose code over direct calls? Does the full API doc go to the model only on first use (item 13)?
10. **Security.** Environment scrubbing (main extracted one builder) and the sandbox for untrusted code. Does a cell reach the network or secrets?

---

## 2. Parallelizing independent reads

**Main**
- **The planner** is `agent/tool_dispatch_helpers.py:215-261` (`_plan_tool_batch_segments`). It splits a batch into ordered parallel and sequential segments. `_batch_admission` (`:186-212`) admits calls by name (`_PARALLEL_SAFE_TOOLS` `:36-47`, `_NEVER_PARALLEL_TOOLS` `:33`), by MCP server opt-in (`_is_mcp_tool_parallel_safe`) and by path claims: `_PATH_SCOPED_READERS`/`_WRITERS` (`:51-53`), canonical paths with realpath and normcase (`:271`), and overlap by path prefix (`:310`).
- **The bridge is peeled** (`_peel_bridge_call` `:146-183`), so a `tool_call` is admitted as its underlying tool, and only a pure connector batch counts as parallel.
- **History:**
  - c0c14e60b4 (#1914): path-aware batching.
  - 395e9dd9e2 (#26825): MCP `supports_parallel_tool_calls`.
  - 271a9d8ec6 (#64460): "a single barrier call ... forced the entire batch onto the sequential path", so segments were introduced. Invariants: results in emission order; no call starts before an earlier barrier ends; overlapping file targets split; an interrupt drains later segments with cancelled results.
  - cb1e059a98: search_files became a path-scoped reader, after "patch(path=X) + search_files(path=dir(X)) ... could observe pre-mutation file content". Prior art cited: the Codex RwLock, Claude Code's isConcurrencySafe, gemini-cli contiguous batching.
- **Tests:** `tests/agent/test_tool_batch_segmentation.py`; bug 1 in `tests/tools/test_deferral_fixes.py` (the bridge lost concurrency).

**Rewrite**
- **The round** is `src/hermes/agent/turn.py:565-584`. If more than one call and every spec has `parallel_safe`, it uses a `ThreadPoolExecutor` (8 workers) and answers in order. Otherwise every call runs in emission order.
- **`parallel_safe=True` rows:** read_file and search_files (`specs/file.py:47,53`), vision (`specs/vision.py:44,46`), web_search, web_extract and x_search (`specs/web.py:60-66`), skills_list and skill_view (`specs/skills.py:38,40`), session_search (`specs/agent.py:147`), one media row (`specs/media.py:152`), plugins (`plugins/bindings/tools.py:38`) and MCP when `cfg.parallel` (`tools/mcp/hub.py:305`).
- **Probe** (`probe_bridge_parallel.py`): `tool_call`, `tool_search` and `tool_describe` all report `parallel_safe=False` (built at `surface.py:165` with defaults). session_search is deferred, so it is only ever reached through `tool_call` and never runs in parallel. MCP tools are deferred by default, so their parallel opt-in never applies.
- **Lost against main:**
  - Segmenting: three reads and a terminal now all run serially.
  - Peeling the bridge.
  - Reader/reader concurrency for file tools whose path claims don't conflict with a writer: write_file to `a/` while reading `b/` now serialises the whole round.
  - The concurrent-tool deadline (`_resolve_concurrent_tool_timeout`).

**Tests:** none in the suite exercises a multi-call round with a fake model. `tests/integration/test_agent_live.py::test_parallel_calls_in_one_reply` is live-model only and asserts neither concurrency nor order. `grep parallel_safe tests` finds nothing.

**Status: partial.** Reads run in parallel only when the round holds nothing else.

**Fix (owner: `hermes.tools.registry` for the declaration; `hermes.agent.turn` for scheduling)**
- **Declaration.** Replace `ToolSpec.parallel_safe: bool` with `access: Ref`, a function `(args, ctx) -> Access`, where `Access = Exclusive | Shared(claims: frozenset[Claim])` and `Claim = PathClaim(path: ResolvedPath, mode: Read | Write) | ResourceClaim(key: str, mode)`. Paths resolve once through `hermes.core.paths` against `ctx.cwd`; no per-site canonicalisation.
- **Planner.** A pure function `plan(calls, surface, ctx) -> tuple[Segment, ...]` builds contiguous runs. A call joins the open run unless one of its claims conflicts with a claim already there (any Write overlapping anything). `Exclusive` is a barrier. A run of one is sequential.
- **The bridge resolves first.** `tool_call` gets its access from the resolved target (`tool_search.resolve_call`). A pure connector batch is `Shared(ResourceClaim("connectors", Read))`. An MCP tool is `Shared()` when `cfg.parallel`, else `Exclusive`.
- **Proof:**
  - A Hypothesis property on `plan`: results in emission order, no call crosses a barrier, no Write claim overlaps another claim in the same segment.
  - E2E with `tests/e2e/fake_provider.py`: write-then-read of one path sees the new bytes (the scratch `test_probe_turns.py::test_write_then_read_in_one_reply`); two `slow` calls to an MCP server with `parallel: true`, wrapped in `tool_call`, finish in under 1.5x one call; read, read, terminal keeps the two reads concurrent.
  - Extend `formal/turn_tool_pairing` with segments, so "stop during segment k" still gives one result per call.

## 3. Keeping dependent writes in order

**Main:** the segment planner above. Writers are exclusive on overlapping paths, and a call never crosses an earlier barrier (271a9d8ec6, cb1e059a98).

**Rewrite:** `turn.py:578-583`. write_file, patch and terminal are not `parallel_safe`, so a round containing any of them runs every call in emission order, and each result is stored before the next call starts. This holds by construction but is coarse (see 2).

**Proof attempt**
- **At HEAD:** no repo test exercises a mixed round. The `parallel` contract (`contracts/turns/parallel`: two terminals, results in order) is checked only by `scripts/contracts/capture.py check --only turns`. I ran it: every `final-messages.json` matches, but `scripts/test` does not run it.
- **Scratch test:** `A-tools/test_probe_turns.py::test_write_then_read_in_one_reply` drives a real `Session` against the scripted provider with `[write_file n.txt, read_file n.txt]` in one reply. It passes at HEAD.
- **Mutant:** `test_probe_mutant_parallel.py` forces `parallel_safe=True` on every spec. The scratch test went red 3 times out of 3, and the read returned `{"content": "", "total_lines": 0, "file_size": 0}`, a torn read of the file mid-write. No repo test would have caught this.

**Status: holds-unproven.**

**Fix:** move the scratch test into `tests/e2e/` (it uses only the fake provider and a real home), plus the planner property from 2. Owner: `hermes.agent`.

## 4. Resuming a session after multiple tool calls in one reply

**Main**
- **Sequence repair** in `agent/agent_runtime_helpers.py` (`repair_message_sequence`).
- **Id policy** in `agent/message_sanitization.py:555-660`: `deterministic_call_id` (a blank id becomes `call_<sha12(name:args:index)>`, never uuid4, for cache stability) and `uniquify_tool_call_ids` (a duplicate becomes `<id>_d<n>`).
- **History:**
  - 0b8fd04bea: "llama.cpp emits a single constant id for every tool call ... From the second tool call onward the model never sees any result". 1 of 6 runs completed; 8 of 8 after keying on outstanding calls.
  - b9a62f6590: consume every id variant when pairing.
  - 74cc852c0f: the resume note names each unanswered call.

**Rewrite: restore**
- `Transcript.restore` (`src/hermes/agent/transcript.py:130-158`) is the one repair. An open round gets "outcome unknown" (STARTED) or "not run" results where it stood. A tool row answering no open call is dropped. The repair is not stored.
- Pairing is scoped to the round (`_Round`, `:47-56`), so an id reused across replies is fine. The scratch `test_constant_id_across_replies` passes.

**Rewrite: append**
- `append_assistant` raises `IllegalAppend("tool call ids must be unique within a reply")` (`:258-259`). Nothing upstream mints or de-duplicates ids: `model/wire/chat.py:532-536` keeps `part.get("id") or call.id`, defaulting to `""` (`:463-466`). Only `responses.py:442` synthesises a blank id. `run_turn` catches only `Cancelled`/`KeyboardInterrupt` (`turn.py:261`).
- **Live on both trees,** with a scratch fake provider that lets a step set ids (`fake_provider_ids.py`):
  - **Rewrite** (`cli1/`): `hermes -z go` against a reply with two `terminal` calls both `id: call_0` prints a full traceback ending in `hermes.agent.transcript.IllegalAppend: tool call ids must be unique within a reply`, exit 1. Two blank ids give the same result (`test_probe_turns.py::test_two_calls_with_blank_ids`).
  - **Main** (`cli2/`, the same steps): prints `ok`, exit 0. The second request carries `assistant [call_0, call_0_d2]` and tool rows for `call_0` and `call_0_d2`.

**Proof**
- `tests/property/test_agent_turn_pairing.py`: a Hypothesis state machine over the real `Transcript`, with the invariants `stored_rows_restore_valid` and `one_result_per_call`, and the formal replays.
  - Mutant `M4_no_restore_repair` (restore skips its close of open rounds): `TestPairing::runTest` goes red.
  - Mutant `M4_restore_keeps_stray_results` (restore keeps a tool row that answers no open call): survives. The state machine never stores a stray row, so restore's drop branch is an **unproven branch**. That branch is what a home written by main exercises (duplicate and replayed results: b9a62f6590, 0b8fd04bea). Add a rule that stores a duplicate or orphan tool row.
- **Integration** (single-call rounds only): `tests/integration/test_agent_session.py::test_resumed_session_extends_its_last_request` and `::test_resume_answers_a_round_a_crash_left_open`.
- **Scratch, the literal invariant:** `A-tools/test_probe_resume_multi.py` passes at HEAD. A two-call round completed, then resumed, gives a next request that extends the prefix with both tool rows. A crash after the first of two results, then resume, gives a real row for call 1 and "outcome unknown" for call 2.

**Status: broken.** Resume after a multi-call reply holds; a multi-call reply with reused or blank ids is a dead turn and a traceback.

**Fix (owner: `hermes.model`)**
- **One owner of call identity at the model boundary.** Every stream assembler (chat, responses_stream, anthropic, bedrock, gemini) ends with one shared `CallIds.settle(calls) -> tuple[ToolCall, ...]`: a blank id becomes main's deterministic `call_<sha12(name:args:index)>`, and a duplicate within the reply becomes `<id>_d<n>`.
- **`AssistantTurn` checks it.** Its constructor asserts the ids are unique, so `Transcript`'s `IllegalAppend` stays a bug check that provider input cannot reach.
- **No traceback from a turn.** `run_turn` turns any other exception into `EndReason.ERROR` with a notice, after `close_open`. A host never shows a traceback for one turn.
- **Proof:**
  - The scratch tests move into `tests/e2e/`.
  - A Hypothesis property over generated id lists (blank, duplicated, reused across replies): the turn ends with `ANSWER`, every call has exactly one result, and `Transcript.restore` of the stored rows equals the live rows.
  - Replay 0b8fd04bea (the constant id): the second call's result must reach the model.

## 5. Telling the model which argument failed validation

**Main**
- **`tools/arg_validation.py`:** missing required arguments are refused, with each name and its enum choices (`:107-129`). Unknown names on built-ins are warned via `_warning` (`:132-152`). Closed third-party schemas (`additionalProperties: false`) are refused before the call, naming the names and adding an unwrap hint (`_closed_schema_refusal` `:71-104`; ce029b91f8: "zod/pydantic-backed MCP servers ... strip unknown keys at parse time, so a misspelled or wrapped call came back as a default success and the model kept the shape all session"; fa57c687c1).
- **Deferred calls** get JSON Schema with path and constraint (`tools/deferral.py:137-207`, #5149).
- **Direct built-in calls get no type check in main either.** Probe `probe_main_types.py` on main: `terminal timeout:"soon"` gives "Failed to execute command: '<=' not supported between instances of 'str' and 'int'" plus a traceback field. `read_file path:[..]` gives a path TypeError. `offset:"abc"` and `target:"bogus"` are silently ignored.

**Rewrite**
- **The same split:**
  - `dispatch.check_arguments` (`src/hermes/tools/registry/dispatch.py:177-195`) names missing required arguments. `_flag_unknown` (`:202-218`) warns about unknown names. `coerce_value` (`arguments.py:191-196`) repairs types first.
  - The bridge runs `tool_search.validate` (`tool_search.py:654-687`, jsonschema with path and constraint).
- **The closed-schema refusal for third-party tools is absent.** `_closed` (`dispatch.py:161-166`) treats the schema as closed but only warns.
- **Probe `probe_mcp_flat.py`** (a scratch MCP server, tool search off so MCP tools are listed directly): `mcp__t__closed {"levle":"error"}` returns `OK {"result": "ran closed with {\"levle\": \"error\"}", "_warning": "levle: not a parameter ..."}`. The server ran with the misspelt key, exactly the ce029b91f8 bug. `mcp__t__add {"a":"notanint"}` reached the server ("invalid literal for int()"). Through the bridge (`probe_mcp.py`) both are refused with `path` and `constraint`.
- **Probe `probe_types.py`** (direct built-ins): `terminal timeout:"soon"` gives `[TOOL_ERROR] Tool execution failed: TypeError: '<=' not supported between instances of 'str' and 'int'`. `read_file path:["x.txt"]` gives `AttributeError: 'list' object has no attribute 'startswith'`. `offset:"abc"`, `limit:-3` and `search_files target:"bogus"` are silently accepted.
- The direct-path refusal in main is from code reading plus main's test `tests/tools/test_unknown_tool_arguments.py`; I did not run main against the scratch server.

**Proof:** `tests/integration/test_core_tools_surface.py`.

| Mutant | Repo test result |
|---|---|
| `M5_no_missing_required` | `test_refusals_equal_the_old_code` and `test_arguments_are_repaired_before_the_handler` go red |
| `M5_no_unknown_flag` | `test_arguments_are_repaired_before_the_handler` goes red |
| `M5_no_bridge_validation` (bridge jsonschema off) | survives in both `test_core_tools_surface.py` and `tests/integration/test_tools_mcp.py`, because `check_arguments` also catches missing-required. No repo test proves the path and constraint error. |

**Status: partial.**

**Fix (owner: `hermes.tools.registry.arguments`)**
- **One validator for every call,** direct, bridged or from a script: `validate(spec, served, args) -> Valid(args) | ArgumentError(path: tuple[str | int, ...], constraint: str, detail: str, expected: JsonObject)`. It runs jsonschema on the coerced copy against the tool's source schema (item 7).
- **Policy is a typed field on the spec, not a string table:**
  - Built-ins refuse required, type and enum violations, and warn on unknown names (main's contract).
  - Third-party closed schemas refuse unknown names.
  - Upper bounds a built-in handler clamps are listed in `ToolSpec.clamps: frozenset[str]` instead of being inferred.
- **The model reads one rendering:** `"<tool>: arguments.<path> (<constraint>): <detail>. The tool was NOT invoked."`.
- **Proof:**
  - A differential against main's texts for missing and unknown names.
  - A Hypothesis property: for generated schemas and arguments, a call is refused exactly when jsonschema rejects the coerced arguments, except clamped bounds.
  - E2E with tool search off: the closed MCP tool refuses `levle`.
  - A mutant of the bridge validator must go red.

## 6. Telling it how far over the size limit it went

| Site | Actual size | Limit | Where |
|---|---|---|---|
| Memory add | yes | yes, plus the amount to free | `knowledge/memory/edits.py:149-151` |
| Skill content, skill file | yes | yes | `knowledge/skills/edits.py:143`, `:474-476` |
| Skill name, description | no | yes | `knowledge/skills/edits.py:89`, `:134` (main: `tools/skill_manager_tool.py:142,187`, the same) |
| Patch target file | yes | yes | `files/batch.py:165` |
| read_file budget | lines shown and the char budget | yes | `files/read.py:145` |
| Vision image or video, STT file | yes | yes | `media/vision/in_conversation.py:172`, `video.py:163`, `media/stt/audio.py:78,252` |
| clarify choice | yes | yes | `questions/clarify.py:66` |
| Spilled result | yes | **no threshold** | `registry/spillover.py:163-172` (main `tools/results.py:958`, the same) |
| Todo | **silent** | **silent** | `knowledge/todo/handler.py:183` truncates content past 4000 chars; `:254` drops items past 256 (main `tools/todo_tool.py:13-14,146`, the same) |

**Proof:**
- `test_config_limits_and_disabled_stores` asserts `usage == "0/10"` for memory.
- `test_handler_failure_and_oversized_results` asserts the spill path and marker only. Mutant `M6_spill_without_size` (the size removed from the notice) survives.

**Status: partial** (matches main).

**Fix (owner: `hermes.tools.registry`, one renderer; each family calls it):** a typed `Oversize(actual: int, limit: int, unit: Unit)` rendered once as `"<what> is <actual> <unit>, the limit is <limit> (<actual-limit> over)"`. Use it at every site above. The spill notice adds the threshold. Todo reports what it dropped or truncated (`"kept 256 of 300 items"`). One test per site asserting both numbers. The size and limit numbers are new wording, so they need a REASONS row for the intended difference from main.

## 7. Validating rules that don't survive conversion to JSON Schema

**Main:** deferred calls are validated against the served schema (`tools/deferral.py:137-207`, #5149: "restores the concrete-schema checks that the provider cannot perform through the generic `arguments: object` bridge"). The upper-bound waiver applies only to built-ins (`_handler_applies_the_limit`, guarded by `_registry.is_builtin(entry)` at `:188-191`).

**Rewrite**
- **MCP's ToolSpec holds only the converted schema.** `tools/mcp/schema.py:323-336` builds it with `strict_schema.parameters`, which drops root `allOf`/`anyOf`/`oneOf`/`enum`/`not` (`strict_schema.py:39,57`), and `hub.py:303-306` stores the result as `ToolSpec.schema`. The server's original `inputSchema` is not kept for validation.
- **The bridge validates against that served schema** and passes the same schema as `own` (`dispatch.py:355`; `_hosted` `:374`). So `_handler_enforces` (`tool_search.py:721-726`) waives every MCP `maximum`/`maxItems`, as if a built-in handler clamped it. Main does not do this.
- **Probe `probe_mcp2.py`** (scratch MCP tools `either` with a root `oneOf: [{required:[a]},{required:[b]}]`, and `ranged` with `n: 1..5`, `code: ^[A-Z]{3}$`):
  - The served `either` schema is `{"properties": {a, b}, "required": []}`. `{}` and `{a, b}` both run, through the bridge and directly.
  - `ranged n:9` runs (the waived maximum). `n:0` and `code:"abc"` are refused through the bridge, but run directly with tool search off.
- **Provider wires strip more** (`model/wire/responses.py:335-344` for xAI, `retry_repair.py:273-287` for llama.cpp: `pattern`/`format`). Those rules are then checked only on the bridge path.
- **Built-in cross-field rules** live in handlers and in `registry/__init__.py:41-68` `ARG_RULES` (string sets `compat`/`self_checked`), which stand in for typed call shapes.

**Tests:** none for a lost root combinator or for the MCP bound waiver.

**Status: partial.**

**Fix (owner: `hermes.tools.mcp.schema` and `hermes.tools.registry`)**
- **Keep two schemas per spec:** `served` (what the model sees, provider-safe) and `source` (the server's `inputSchema` with local refs resolved, or the built-in's full schema). Validate against `source`.
- **Waive bounds only where a handler clamps.** Only `ToolSpec.clamps` waives a bound; MCP specs have none.
- **Tell the model what the served schema lost.** When conversion drops a root combinator, append a one-line constraint summary to the served description (`"Exactly one of: a, b."`) so the model learns the rule before it calls.
- **Type the built-in call shapes.** Replace `ArgRules` with per-tool `shape: Ref` (a function returning `ArgumentError | None`).
- **Proof:** the scratch `either`/`ranged` tools go into `tests/integration/mcp_servers/server.py`, asserting refusals on both paths; a property that `validate(source)` refuses whenever the server's own jsonschema check would.

## 8. Treating a missing tool as a tool error, not a dead session

**Main:** an unknown tool gets a "does not exist ... Available tools" result, and the turn continues (golden `contracts/turns/bad-calls`, captured from main).

**Rewrite**
- **Refusals in dispatch** (`dispatch.py:389-397`):
  - A name not on the surface gets `unknown_tool_text` (`:84-97`, suggestions only for respellings), `Status.UNKNOWN_TOOL`.
  - A spec pinned by a resumed session but unreachable in this build gets "not available in this build", `ERROR` (`:398-400`). A spec with no handler gets the same (`:239-241`).
  - A deferred name is rewritten to `tool_call` (`normalize` `:127-146`).
- **The turn continues:** `turn.py:578-583` answers the call and goes back to `Phase.REQUEST`.

**Proof**
- `test_core_tools_surface.py::test_refusals_equal_the_old_code` (byte-equal to main's text). Mutant `M8_unknown_tool_raises` turns it red.
- Turn level: `capture.py check --only turns` reproduces `bad-calls/final-messages.json` byte for byte, ending "Recovered.". That run is not part of `scripts/test`.

**Status: holds-unproven,** judged on missing tools alone. Dispatch is proven; the turn half rests on a contract check the suite does not run. A malformed reply (duplicate or blank ids) is counted under item 4.

**Fix (owner: `hermes.agent`):** port the `bad-calls` and `parallel` turn cases into `tests/e2e/` (fake provider, assert the final messages equal the goldens), and add the item 4 fix. `run_turn` gets a typed catch-all `EndReason.ERROR`.

## 9. Making sure tool discovery doesn't start an OAuth flow (MCP)

**Main**
- 4beb7e29a2 ("A gateway with an OAuth MCP server whose refresh token expired opened a new authorize tab every 300s, all night (92 tabs)"): parked self-probes ran interactive OAuth, gateway discovery ran interactive, and a Windows `isatty` gave the wrong answer.
- The fix is a contextvar, `suppress_interactive_oauth()`, and `_oauth_suppressed_for_revival` (`tools/mcp/connection.py:125,585,691`); see also 026738bd8f and ff032cf91d.
- The intent: interactive sign-in only from an explicit user action. Unattended discovery parks with the `hermes mcp login` hint.

**Rewrite**
- **Built so discovery can't sign in.** Connect uses `Hooks.bearer` and `Hooks.refresh`, which only read or refresh `mcp-tokens/<name>.json` (`tools/mcp/hub.py:159-169`; `client/connection.py:348-360`). A 401 or 403 with no refresh parks the server as an auth failure (`connection.py:330-344`). `oauth.authorize()` (`client/oauth.py:297`) is called only from `manage.py:597-602` (the model's explicit `manage_connections` connect, which asks the user) and `commands.py:290,297,309` (`hermes mcp login` and the RPC login).
- **Connectors are the same.** They answer "Sign in to Nous Portal ..." instead of starting a flow (`tools/connectors/gateway.py:127,188`).

**Tests:** `tests/integration/test_cli_mcp_oauth.py` and `test_rpc_mcp.py::test_oauth_browser_callback_then_revoke` cover explicit login. No test builds a surface against a server that answers 401.

**Status: holds-unproven.**

**Fix (test only; owner `hermes.tools.mcp`):** start the existing `oauth_world` HTTP fixture so it answers 401 with `WWW-Authenticate` and serves metadata. Configure `auth: oauth` with an expired token. Build the surface and reload. Assert:
- the server received no request to `/.well-known/oauth-*`, `/register` or `/authorize`;
- a `BROWSER` sentinel script was never run;
- the server parked with the login hint;
- an explicit `manage_connections` connect does start the flow.

## 10. Paginating the tool catalog

**Main:** `_paginate_full_list` (`tools/mcp/connection.py:1538-1580`) follows `nextCursor` up to `_MCP_LIST_MAX_PAGES = 50` (`tools/mcp/models.py:86`) and logs when it truncates.

**Rewrite:** `Connection._list` and `list_all` (`src/hermes/tools/mcp/client/connection.py:430-455`) follow `nextCursor` up to `MAX_PAGES = 50` (`:33`). There is no log when the cap is hit and no guard against a repeated cursor (the 50-page cap still bounds it).

**Proof:** `server_paged.py` (the repo test server, changed to serve 3 tools per page) with `probe_mcp.py` lists all 11 tools across 4 pages. The repo server (`tests/integration/mcp_servers/server.py:133-134`) returns one page, so no repo test proves pagination.

**Status: holds-unproven.**

**Fix (owner `hermes.tools.mcp.client`):**
- Add a `paged` mode to the repo test server and assert the full catalog through the surface and through `tool_search`.
- Log at warning level when `MAX_PAGES` is reached; stop on a cursor already seen.

The model-facing deferred catalog is bounded instead of paginated: `listing_budget` (`tool_search.py:92-96`), `max_search_limit` 25. That is the right shape.

## 11. Loading rarely used tools on demand

**Main:** `tools/deferral.py` and `tools/tool_search_catalog.py`; fixes in `tests/tools/test_deferral_fixes.py` (short descriptions, BM25 over the source).

**Rewrite**
- **The surface is pinned at session start.** `ToolSurface`, pinned once (ARCHITECTURE "Layer 2"; `registry/surface.py`), with `is_deferrable` (`tool_search.py:121-130`).
- **The deferred catalog** sits in `tool_search`'s description (`listing` `:179`), within `listing_budget`.
- **`tool_describe`** serves full schemas (`:458`). **`tool_call`** dispatches and validates (`dispatch.py:339-357`).
- **MCP servers added later** are reachable through the bridge without changing `tools[]` (`test_tools_mcp.py::test_a_server_added_after_the_session_started_is_reached_through_the_bridge`).

**Proof:**
- `test_core_tools_surface.py::test_bridge_reaches_deferred_tools` and `test_building_imports_no_handler`. Mutant `M11_empty_catalog` turns `test_bridge_reaches_deferred_tools` red.
- `test_tools_mcp.py`: 22 passed in a clean full-file run (`A-tools/mcp_run.txt`). The lazy-server test failed in one earlier full-file run and passed alone twice.

**Status: holds-and-proven.**

## 12. Budgeting tokens per tool and across all tools (enforcement points only; the token audit is separate)

**Per result in the rewrite**

| Point | Where |
|---|---|
| Spill to `cache/spillover`, threshold `min(spec.max_result_chars or 100k, 100k)`; read_file uncapped | `dispatch.run` `:405-413`; `_capped_parts` `:416-433`; `spillover.DEFAULT_RESULT_CHARS = 100_000` |
| read_file char budget | `files/read.py:145` (config `file_read_max_chars`) |
| Terminal capture window | `exec/terminal.py:258` |
| execute_code stdout | `exec/code/output.py:17-18`: 50 KB, 5 MB spill |
| MCP per server | `tools/mcp/config.py:30,402`, applied as `max_result_chars` at `hub.py:306` |
| Error text | `dispatch._MAX_ERROR_CHARS = 2048` |
| todo content | 4000 chars |
| Deferred listing | `listing_budget` |

**Across tools**
- **No per-round aggregate in the rewrite.** Main's `enforce_turn_budget` (`tools/results.py:1083-1100`, called at `agent/tool_executor.py:1236-1243`) spills the largest results of a batch until the batch is at most `turn_budget` (200k chars). 614fddb694 also persists those stubs onto stored rows: "6 parallel read_file of ~28.6k chars ... 'Reply OK' went out at in=78,255, past context_length".
- **No context-scaled thresholds.** Main's `budget_for_context_window` (`tools/results.py:142-162`, #23767) sets 15% of the window per result and 30% per round, with floors.
- **What the rewrite has instead:** compaction (`agent/compaction/cut_plan.py`, stubbing old tool results), which acts between requests at a threshold, not on one oversized round. The iteration budget warning is at `turn.py:603-609`.

**Status: partial.** Per-tool caps are in place; the total-across-tools cap and the window scaling are missing.

**Fix:** see the token agent. Owners would be `hermes.tools.registry.spillover` (a `Budget` value made from the route's context length, passed in `ToolContext`) and `hermes.agent.turn` (the per-round pass before `_answer` stores rows, so the stored rows equal the sent rows).

## 13. Sending the full instructions only when a tool is first used

What this means in Hermes (from main's intent): full detail reaches the model on first use, never in every request, and is sent again once it has left the context.
- (a) Deferred tools: a one-line catalog entry, the full schema from `tool_describe`.
- (b) Skills: an index in the prompt, the full SKILL.md from `skill_view`, then an "unchanged" stub on a repeat view (2a3a7e6f53: "~286k tokens of verbatim repeat views"). The stub must reset on compression: "context compression clears the cache ... so post-compression re-views return full content".
- (c) read_file: an "unchanged" stub (e3f8347be3), reset on compression (`agent/conversation_compression.py:3262-3270`).
- (d) Progressive subdirectory hints (`agent/subdirectory_hints.py`, 12724e6295 #5291): AGENTS.md, CLAUDE.md and .cursorrules of a directory are appended to the tool result on first touch, "without modifying the system prompt (preserving prompt caching)". 37 commits.

**Rewrite**
- **(a) holds:** `tool_search.listing` and `tool_describe`.
- **(b) holds on first use:** `tools/knowledge/skills/usage.py:85-103` `repeat_view_stub`, called at `tools.py:193`. But `forget_views` (`usage.py:106-108`) has **no caller**.
- **(c) the same gap:** `tools/files/ledger.py:32-35,94-95` keeps `Dedup` in `ConversationState.extra`, and nothing clears it. `ConversationState` is made once (`agent/setup.py:168`), and `Compactor._commit` (`agent/compacting.py:223-240`) resets neither cache.
- **(d) is absent.** An unbounded grep for `AGENTS.md|CLAUDE.md|cursorrules` in `src/hermes` finds only the start-up prompt loader (`agent/prompt/context_files.py`, `coding.py`, `build.py`), edit review (`tools/files/instruction_match.py`), the threat scan and CLI tables. Nothing appends a context file to a tool result, and no PARITY or REASONS row covers it.
- **MCP server `instructions`** are captured (`Discovered.instructions`) but shown only by `hermes mcp test` (`tools/mcp/commands.py:253`). Main does not send them either.

**Proof**
- `tests/integration/test_core_skills.py:54` asserts the repeat-view stub. Mutant `M13_no_skill_stub` turns `test_tool_results_equal_the_old_code` red. `test_core_tools_handlers.py::test_repeated_identical_read_is_stubbed_then_refused` covers read_file.
- **Scratch `A-tools/test_probe_compaction_dedup.py`:** a real `Session` against the scripted provider. Three turns, then a `read_file notes.txt` turn, then 8 turns of filler, then `/compress` (outcome `compacted`, 26 rows down to 18; "4242" is in no remaining row), then another read of the same unchanged file. The result is `{"status": "unchanged", "message": "File unchanged since last read. The content from the earlier read_file result in this conversation is still current — refer to that instead of re-reading.", "dedup": true, "content_returned": false}`. The test goes red at HEAD. skill_view shares the defect by code reading (same pattern, no reset).

**Status: broken.**

**Fix**
- **Owner `hermes.agent` (compaction) and `hermes.tools.registry.types`:** give `ConversationState` a typed `epoch: int`, which `Compactor._commit` and `transcript.replace` increment. Every "already served" record (`Dedup.served`, `skill_view_seen`) stores the epoch it was served in, and a stub is given only for the current epoch. Then no caller has to remember a reset. Proof: the scratch test moves into `tests/integration/`, plus a skill_view twin.
- **Subdirectory hints (owner `hermes.agent.prompt`, which owns context files):** a `ContextHints` record on `ConversationState`, consulted in `turn._answer` for path-bearing calls. It appends a typed `Note(Kind.CONTEXT_FILE)` part on a directory's first touch, using `prompt/context_files.py`'s reader and caps (32 KB, head and tail). Reset per epoch. Proof: a differential against main on a tree with a nested AGENTS.md.
- **MCP `instructions`:** return them with the first `tool_describe` of that server's tools (first use), never in `tools[]`.

---

## Probes and commands (reproducible)

- **Rewrite python:** `/home/dev/workspaces/_refs/n.sh .venv/bin/python <script>`. **Main:** `/home/dev/workspaces/_refs/b.sh python <script>`, with `BENCH_HOME` and `BENCH_CWD` set to scratch homes.
- **`probe_mcp.py`, `probe_mcp_flat.py`, `probe_mcp2.py`** use `server_paged.py`: pagination, closed schema, lost root `oneOf`, the MCP bound waiver, bridge against direct.
- **`probe_types.py`** (rewrite) and **`probe_main_types.py`** (main): wrong-typed direct arguments.
- **`probe_bridge_parallel.py`:** `parallel_safe` of the bridge and core specs.
- **`test_probe_turns.py`** uses `fake_provider_ids.py`: write-then-read ordering, duplicate, blank and cross-reply ids. **`test_probe_mutant_parallel.py`:** the forced-parallel mutant.
- **`test_probe_resume_multi.py`:** resume after two calls, completed and crashed. **`test_probe_compaction_dedup.py`:** re-read after compaction.
- **`cli1/` and `cli2/`:** `hermes -z` on both trees against reused ids.
- **`mutant_run.py <mutant> <pytest args>`:** applies an in-process mutant (scratch only), then runs the repo tests. The results are recorded in the items above.
- **`scripts/contracts/capture.py check --hermes .venv/bin/hermes --only turns --out A-tools/cap`:** 30 of 36 files match. The 6 that differ are the `computer_use` row in tools.json, from the environment.
- **Repo tests at HEAD:** `test_core_tools_surface.py` (one environmental failure, noted above), `test_agent_turn_pairing.py`, `test_core_skills.py`, `test_tools_mcp.py` (the lazy-server test failed in one full-file run, passed in the next and twice alone). Output is in `head_run.txt`.
