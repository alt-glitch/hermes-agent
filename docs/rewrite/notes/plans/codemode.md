# Plan: codemode (batched tool calling: "execute_code ++")

Worker `codemode`. Worktree `/home/dev/workspaces/_refs/wt2/codemode`, branch `rw/codemode` (from
`rewrite/first-principles` fbc89073df), wrapper `/home/dev/workspaces/_refs/wt2/codemode.sh`.
Scratch `/home/dev/workspaces/_refs/tmp/codemode/`. Brief: `_refs/notes/briefs/WORKER-v1.md`.
Owner of `src/hermes/agent` + `src/hermes/tools` is worker `core` (plans/core-v1.md): shared shapes agreed there
under "From codemode".

## Merge points

- 2026-12-14 09:45: integration landed MP1 3135a04f53 + core 44d5ad56d6 (batch 7, 01cb94757f; its full run 11 is
  W0's). My queued MP1 full run (never started) cancelled: the integration run covers that commit. wt2/codemode
  UNFROZEN. ruff tests.integration 5>4 was core's 122-col line, fixed at integration a3605ed2e3.
- MP2 candidate **86ba253962** (CANDIDATE, full suite pending) = c602940eb6 + integration 51fcf3f27c merged at
  0eff8a5540 (only conflict generated contract.ts, regenerated) + 86ba253962 (tern bundle rebuilt for ProgramPart:
  `bun apps/tern/build.ts --check` failed at 0eff8a5540, passed at base 01cb94757f, passes now; e2e also asserts the
  live message.committed tool row reads [tool_result, program]). No ToolOutcome(edits=...) caller left anywhere
  (git grep). checks.sh at 86ba253962: all clean (ty, ruff, boundaries, patterns, slop 0, types 0 over, just
  typecheck/lint/fmt-check 0); contract ok; tern --check ok. Area suites at 0eff8a5540: 46 passed; e2e file at
  86ba253962: 4 passed. At c602940eb6 (before the last merge): area + storage suites 210 passed, 0 failed/skipped
  (tools_code*, rpc_code_mode, core_program_stored, agent_rows, agent_conversation, agent_session, rpc_history,
  edit_history, cli_sessions_export*, rpc_artifacts); mutants after reshape, each red on the e2e reopen test: codec
  stores no program / records drops ProgramPart / handler answers without the program; property tests red with the
  argument bound removed and with the decoder's guard removed; three shuffled runs (seeds 11/22/33,
  tmp/codemode/shuffle4): 46 passed each, 0 threads, no process left.
  Full suite: ~15 runs queued ahead (several hours), so it runs DETACHED (setsid nohup, survives the session) from a
  snapshot worktree tmp/codemode/snap (detached at 86ba253962, own venv + just install, wrapper
  tmp/codemode/snap.sh), started ~11:40. Results: tmp/codemode/full-mp2 + full-mp2.log. wt2/codemode is free.
  NEXT SESSION: read full-mp2.log; rerun each failure alone at 86ba253962 and at integration 51fcf3f27c (a base
  failure is one line here); then mark MP2 green (or fix); delete full-mp2; `git worktree remove` the snap.
  Kill a run with `kill <pid>` from `ps`, NOT pkill -f (its pattern matches the calling shell: exit 144).
  What a user can do with MP2: open a code-mode session later (resume, another client, the desktop after a
  restart) and the history carries each program's calls under its execute_code row (`ProgramPart`), live
  (`message.committed`) and stored (`sessions.messages`), while the model is sent exactly the rows it was sent
  before; main still opens such a session unchanged (differential).
  Known, non-blocking: core/program.py `stored_form` writes `call`/`session`, which records.py `_program`
  overwrites with the row's own on read (copied rows); kept so the stored value is a whole Program.
  Next items (Left below): surfaces draw ProgramPart (requests filed); remote backends answer calls one at a
  time + no held clock remotely; Monty sandbox runtime; delegate_task/clarify inside programs.
- D10 on rw/codemode (wt2/codemode, from integration 01cb94757f): 8275dd39d3 storage path, 688bc6c646 e2e reopen,
  01e3d1f128 property, f4c674a297 differential vs main, c602940eb6 reshape (ToolOutcome.shown = edits | Program;
  codec.program_of; wire ProgramPart after the tool_result part; nested argument bound). checks.sh at c602940eb6:
  ALL CLEAN (ty, ruff, boundaries, patterns, slop 0, types 0 over, just typecheck/lint/fmt-check 0), contract ok.
  Requests filed: core-v1.md, desktop-v1.md, terminal-v1.md ("From codemode 10:30"). Pending for MP2: area +
  storage suites (running, area-d10b.log), mutants re-run after reshape, shuffled x3, full suite via queue.
- (older) D10 first cut (not a merge point). Built first on rw/codemode-d10 in tmp/codemode/dev (trial merge of core
  07e52449b5, then 985cdb675b storage path, e2e reopen test, property tests, differential vs main). Open: checks
  showed optional_bag +1 in hermes.agent (codec.ToolRow), hermes.rpc (ToolResultPart), hermes.tools (ToolOutcome),
  all from the new `program: Program | None` fields -> reshaping (no baseline change). Moving the D10 commits onto
  rw/codemode after a fast-forward to integration 01cb94757f. Baseline env for differentials:
  `. _refs/tmp/codemode/mainenv.sh` (HERMES_BASELINE = b.sh + main's venv python, as shards.py sets it).
  Flake seen once under load: tests/integration/test_tools_code_remote.py::test_idle_kernel_self_reaps_and_recovers
  (off mode, main's port; passed on rerun).

- RESUMED 2026-12-14 08:55 UTC after the power loss. Worktree clean, no wip commit; head **3135a04f53** =
  29eb98476b + 39c359f213 (a stopped program's next call is refused, never started) + 3135a04f53 (e2e: nested
  approval reaches the client; stop test asserts the invariant). rw/codemode-next == rw/codemode. Integration still
  ce4cc541d0 (already merged). checks-mp1.log (08:21) was for 3135a04f53: all clean. full-mp1.log empty: the full
  run died with the host -> rerunning area suites + full suite at 3135a04f53 (MP1 candidate now 3135a04f53).
  At 3135a04f53 (09:00-09:20): checks.sh rc 0 all clean (checks-mp1b.log); contract --check rc 0; area suites
  41 passed, 0 skipped/failed (HERMES_MAIN set); three shuffled single-process runs (seeds 11/22/33,
  _refs/tmp/codemode/shuffle3): 41 passed each, 0 threads alive, no kernel process left, git clean.
  Full suite: queued 09:00 via full-suite.sh (results _refs/tmp/codemode/full-mp1, log full-mp1.log); the queue
  had bots-mp + shipping ahead. wt2/codemode stays FROZEN until it returns; new work in tmp/codemode/dev.

- RESUMED 2026-12-14 ~07:45 UTC after the host reboot (the queued full run for MP1 never ran). Integration
  ce4cc541d0 merged in at 420cc7b73c (only conflict: generated contract.ts, regenerated). The merge left TWO
  `ToolContext.surface` fields (integration's plugin API 1.6 `surface: str` + mine `ToolSurface | None`): fixed in
  3d378edeaf, mine renamed `ToolContext.tools`. MP1 candidate is now **3d378edeaf** (supersedes a7701ebd5c).
  checks.sh at 3d378edeaf: ty clean, ruff clean, boundaries/patterns clean, slop 0 rose, type counts 0 over
  (signatures.stub's schema typed Mapping[str, object]; the integration baseline had been ratcheted), just
  typecheck/lint/fmt-check exit 0; contract --check ok. Area suites 37 passed 1 skipped (+ plugin/surface tests).
- MP1 candidate, final: **29eb98476b** (= 3d378edeaf + the prompt-time fix, fast-forwarded from rw/codemode-next;
  the 3d378edeaf full run had not started, so one run covers both). checks.sh at 29eb98476b: all clean (ty, ruff,
  boundaries, patterns, slop 0 rose, types 0 over, just typecheck/lint/fmt-check 0), contract ok. Area suites 39
  passed 1 skipped; three shuffled single-process runs (seeds 11/22/33, _refs/tmp/codemode/shuffle2): clean, 0
  threads alive, 0 processes left; branch coverage tools/exec/code + core/program 87% (program 88, kernel 81,
  handler 80, schedule 97). New tests red before the fix; the timed-out one red 3/3 with `expired()` removed.
  Full suite: queued 2026-12-14 ~08:20 via full-suite.sh, results _refs/tmp/codemode/full-mp1(.log).

- MP1 candidate (2026-12-14): rw/codemode a7701ebd5c (integration 36ca218aa8 merged in at ae5fdd5f0d).
  checks.sh: ty, ruff, boundaries, patterns clean; type counts 0 over; just typecheck/lint/fmt-check exit 0;
  slop: `module_state` hermes.plugins 2 / hermes.tools 5 over baseline 0 — the same at the base 36ca218aa8 (browser
  persistent/desktop screen `_profiles`), none from this branch. Contract `python -m hermes.rpc.typescript --check` ok.
  Area suites (tests/*/test_tools_code*.py, tests/e2e/test_rpc_code_mode.py): 36 passed, 1 skipped (the differential vs main without HERMES_MAIN); with HERMES_MAIN set it passes (off mode equal to main).
  Five replays red (below); branch coverage 86%; three shuffled runs clean (below). Full suite: (pending, queued)
  LANDING ORDER: rw/core-v1 (37ca774193) changes `registry.dispatch.run` to return `Ran`; program.py merges without
  a conflict but then needs `.outcome` in `ProgramRun._run` (ty catches it). Textual conflicts are additive both
  ways (events.py, assembly.py, live/engine.py, contract.ts regenerate, exhaustive switches in desktop reduce.ts,
  tui app.ts/run.ts/prompts.ts, terminal-model transcript.ts; dispatch.py keep both). Written in core-v1.md.

## Task items (operator, via the lead, 2026-12-13)

- [x] 1. Read: Cloudflare Code Mode docs + blog, lucumr's Pi codemode post, Claude Code code mode docs, Anthropic
      engineering posts (advanced tool use / PTC, code execution with MCP), reference repos (pi-mono, oh-my-pi,
      opencode, pydantic-ai, executor), main's execute_code + history, the rewrite's. Notes below.
- [x] 2. Grill: written answers with evidence (runtime; signatures from the registry, small; approvals per call;
      streaming + interruption; errors as catchable exceptions naming the argument; budgets; prompt cache;
      parallelism; history + resume; rendering on every surface as typed values; when to use; relation to
      execute_code).
- [x] 3. Prove value: benchmark, scripted provider (fake_provider measured=True) + opt-in cheap live runs
      (OpenRouter key at _refs/secrets/openrouter.env: read into one process env at use, never printed).
- [x] 4. Build in the owning package behind a setting; integration tests through the real server; property tests
      for ordering and interruption; out-of-scope rule; merge points recorded.

## Research notes (what each design does and why)

### Cloudflare Code Mode (blog.cloudflare.com/code-mode, developers.cloudflare.com/agents/tools/codemode)
- Why: models have seen far more real code than synthetic tool-call tokens; chaining via tool calls copies every
  intermediate result through the context. Code reads back only the final result.
- How: MCP schemas -> generated TypeScript declarations (doc comments from schema descriptions); one tool takes
  code; runs in a fresh V8 isolate per snippet (Worker Loader, ms startup, MBs); no network (`fetch`/`connect`
  throw; `globalOutbound: null`), tools are RPC bindings, credentials stay host-side. Output is `console.log`.
- Durable runtime (how-it-works page): result is completed | paused(pending actions) | error. Each connector call
  gets a sequence number; approval-required call => pass aborts, recorded as pending; approval re-runs the same
  source, earlier calls return recorded results (replay), divergence = error. `Promise.all` discouraged for
  replay ordering. Rollback via per-method `revert`. Discovery: `codemode.search()` / `describe()` keep the
  catalog out of context. No numbers published.

### Anthropic: Programmatic Tool Calling (anthropic.com/engineering/advanced-tool-use) + code execution with MCP
- PTC: code execution tool + `allowed_callers` per tool; the API turns tools into Python functions; each call from
  code surfaces to the client as a `tool_use` with a `caller` field; only the code's final stdout enters context.
- Numbers: complex research tasks 43,588 -> 27,297 tokens (-37%); knowledge retrieval 25.6% -> 28.5%; GIA 46.5% ->
  51.2%; 20-call example removes 19 inference passes. Use for 3+ dependent calls, big data reduced to aggregates,
  filter/sort before the model sees it, parallel fan-out (`asyncio.gather`). Not for single calls, results the
  model must reason over in full, quick small lookups. Document return formats precisely (field names, types).
- Code exec with MCP: tools as files (progressive disclosure), Drive->Salesforce 150k -> 2k tokens; intermediate
  data stays in the sandbox (privacy, PII tokenisation); cost = sandboxing, resource limits, monitoring.
- main's own design note (TODO.md before 783acd712d) cites Anthropic's dynamic-filtering web tools: +11% accuracy,
  -24% input tokens.

### Claude Code code mode (code.claude.com/docs/en/code-mode)
- JavaScript, tool `REPL`; UI shows the calls (an edit's diff), not the code; code is a collapsed "Code" row in the
  transcript viewer. Each call is checked under the tool's usual name: deny/ask rules and PreToolUse hooks apply per
  call; auto mode's classifier reviews the code, not each call (it cannot see runtime values: keep rules/hooks).
- Prompt for a call inside code: "No"/Esc stops the code (finished calls stay); "No with comment" refuses that
  call and the code continues. Time at a prompt does not count toward the 10-minute limit.
- Esc stops code; background code up to 2 h; after stop, subagents/shells/MCP calls it started may still run
  (listed in /tasks) -- a gap Hermes must not copy (operator: stop kills the program and every call at once).
- Resume needs code mode on (history holds REPL rows). OTel: nested calls get ids `repl_*`/`toolu_cc_*`, spans
  under the REPL call. PostToolUse on REPL can redact `result`/`stdout`/`stderr`; `refusedCalls` repeats input.

### Pi (lucumr.pocoo.org/2026/10/6/codemode; repos/pi-mono/packages/codemode, coding-agent/src/extensions/codemode)
- Brain/hands split: codemode runs on the harness (trusted) side, tools in the execution environment.
- Runtime: QuickJS in WASM in a worker thread per execution (~20 ms), no network/fs/timers, memory cap, interrupt
  flag polled + worker.terminate on abort/timeout; a promise nothing can settle fails at once (no hang).
- `tools.<name>(args)` returns a promise; nested calls go through the agent loop's pipeline (`ctx.executeTool`):
  validation, hooks, permission checks exactly as direct calls. Failed/blocked call rejects with the tool's error.
  Tools with `outputSchema` resolve to structured content, others to text.
- Declarations: `renderDeclarations()` from JSON Schema to TS; constraints as `// @integer @minimum 1` tags dropped
  first past a size limit. A `codemode` system-prompt section lists namespaces + declarations within a token budget;
  `api(...)` discovery inside scripts; the section is built by exposure, not by the active set, so `tool_search`
  loading a tool leaves it unchanged (prompt cache).
- Result: `{ok, value, output[], calls[] (status ok|error|cancelled), error.kind script|timeout|aborted|sandbox}`;
  a call still running when the script returns is aborted and reported `cancelled`. Concurrency cap 4 (queue).
  Output truncated head+tail with full text spilled to a temp file. `store()/load()` persisted as session entries.
- Renderer: the call shows the script; the result lists nested calls with status icon, args, duration, live.
  "Nested calls are not separate tool rows because they never reach the model as tool calls."
- What fails (post): smaller models struggle; codemode inside MCP servers double-escapes; durability unsolved.

### pydantic-ai CodeMode (repos/pydantic-ai/src/pydantic_ai_harness/pydantic_ai_harness/code_mode/README.md)
- `run_code` over Monty (pydantic-monty: Rust Python subset, no fs/network/env/clock unless granted), or IPython
  Code Mode (full CPython, "do not run it in a webserver"). Tools render as `async def` stubs; `asyncio.gather` runs
  them concurrently per the run's parallel mode; a `sequential=True` tool renders as plain `def` and runs alone,
  after the calls started before it finish.
- Excluded from code mode by default: model-facing tools (search_tools, computer), approval-required and external
  tools, other code-execution tools (shell: "the model never quotes shell inside Python").
- Last expression is the return value; print output returned alongside. Limits: 30 s execution (awaiting tools not
  counted), 256 MiB heap, max_tool_calls 100 (past it the call fails at its site; the retry lists calls started and
  whether each finished), 10 MiB print cap. Errors: syntax/type/runtime as model retries; after a reset "the retry
  lists nested calls already started so the model can avoid repeating side effects; nothing replays".
- Catalog in instructions with append-only discovery (prompt cache survives); history metadata keeps
  `tool_calls`/`tool_returns` of every nested call (spans per nested call). Eager/speculative execution while
  streaming (advanced; out of scope here).

### opencode (repos/opencode/packages/codemode)
- Own interpreter ("psychoscript"): only implemented JS features run; no timers/process/fs. Tool calls start when
  called; when the program finishes anything still running is interrupted; unhandled rejections become warnings.
  Hooks `tool.before`/`after` around every call with `<runId>:<callId>` idempotency key; a failing `before` denies
  (the program catches it). Suspend/resume step by step. (A hand-written interpreter: not for Hermes.)

### oh-my-pi (repos/oh-my-pi/packages/coding-agent/src/tools/eval.ts, src/eval/)
- `eval` tool: persistent Python subprocess kernel and Bun backends, `await tool.<name>(args)` for every session tool
  except checkpoint/rewind/yield (tool-bridge-policy.ts), plus `sh()`, `read()`, `agent()`/`workpool()`, `judge()`.
  "On error, retry only the failed step; earlier steps may have taken effect." Kernel state survives compaction.

### main's execute_code (_refs/hermes-baseline tools/code_execution_*.py, code_kernel*.py; 574 commits touch it)
- 783acd712d (2026-02-19) "programmatic tool calling": child process + UDS RPC to 7 tools via
  `handle_function_call` (the same dispatcher as the loop). Design note: the sandbox is NOT the terminal backend;
  it runs on the agent host so API-key tools work with every backend. Later: persistent session kernel (#96787),
  remote kernels per terminal backend, project/strict modes, head+tail 50 KB stdout cap with spill file.
- Fix history that defines behaviour (candidates to replay): 3e1bfb2935 report in-script tool errors the script
  ignored; eb834d16f2 a kernel's cell subprocesses die with the Hermes process (orphans 3 -> 0); 812b6f0f40 empty
  capability set denies all sandbox tools; b07a2ad8d9 sandbox grants enforced at the RPC boundary; 128820b70e /
  0199d5261f session/conversation identity forwarded to nested calls; 30b22b54ae lifecycle probe bounded, terminal
  guard answerable to /stop; f75b1d21b4 respects disabled toolsets; 694a3ebdd5 empty enabled tools in schema;
  8121aef83c progress spam on gateways (one-line previews, dedup); a9241f3e3e head+tail truncation; ed828d4c5e /
  e768d80f84 env-dump masking, redact before the cap; 9a49b3c984 subagent kernels survive the LRU cap.
- Approval: whole script = one request (`Kind.CODE`), allowed on local viewers (cli/tui/desktop/acp), asked once
  on chat surfaces, BLOCKED in unattended contexts (cron, gateway approve-off): "execute_code runs arbitrary local
  Python (including subprocess calls that bypass shell-string approval checks)". Nested terminal calls still pass
  the command gate (calls go through `handle_function_call`).

### The rewrite's execute_code (src/hermes/tools/exec/code/, 1,387 lines)
- Port of main: local session kernel (kernel.py: child + framed protocol on private fds, host answers `call` frames
  inline in its select loop), remote kernel over atomic files, `calls.py` (allow-list SANDBOX_TOOLS of 7, budget,
  then `registry.dispatch.run` with `programmatic=True` -> repair, hooks, shell hooks, approval gate, handler).
  `runner.STUBS` hand-written signatures for the 7 tools. Results: JSON text decoded to dicts; errors are dicts with
  `error` (script must check); `tool_errors` (first 5) reported in the result.
- Gaps against code mode (to confirm by failing tests): stubs hand-kept, 7 tools only; ToolSpec has no return
  shape; calls serialized (dispatch inline in the select loop); cancel/deadline not polled while a call runs;
  status (`ToolOutcome.status`) dropped, errors sniffed from JSON; nested calls emit no ToolStarted/ToolFinished and
  store nothing (surfaces and resume see one opaque execute_code row).

## Log
- 2026-12-13: worktree at fbc89073df. Read the brief, spec, sources above.

## Grill: the design, decided (2026-12-13), with evidence

- **D1 Runtime: CPython in execute_code's existing kernels (local session kernel; remote kernels on docker/ssh/
  modal).** Why: parity (main's scripts rely on the project venv, a persistent kernel and remote backends; that
  infra carries most of the 574 commits of execute_code history, already ported in `tools/exec/code`); the registry,
  hooks and every tool are Python; PTC and pydantic-ai pick Python too. JS isolate rejected: a second language for
  signatures, Node/QuickJS in the agent path (Cloudflare and pi choose JS because their hosts are JS). Monty
  (pydantic-monty 1.7.0) spiked in `_refs/tmp/codemode/spike`: MIT, wheels cp311-315 for Linux/macOS/Windows, none
  for Android (Termux); sync host callbacks run inline; a host `ValueError` arrives in the program as `ValueError`
  (catchable); `max_feed_duration_secs=1` stopped `while True: pass` at 1.0 s; worker checkout ~0 ms; snapshots +
  futures give `asyncio.gather`. Monty is the right runtime for a capability sandbox (only tool calls as effects ->
  the per-call gate is the whole story, programs could run unattended); left for a later slice because it is a
  second runtime plus a dependency with no Termux wheel. The program layer below is runtime-neutral (the host
  answers call requests), so a Monty runtime plugs in without redesign.
- **"Never around it", stated plainly.** Every tool call a program makes goes through `registry.dispatch.run`: name
  repair, argument checks, plugin `tool.before/after` hooks, shell hooks, the approval gate (hardline floor,
  `approvals.deny`, allowlist, session grants, smart guardian, a person), the handler, spill cap. Direct I/O in
  CPython (`open`, `subprocess`) is not a tool call; it stays governed as in main by the whole-program approval
  (`Kind.CODE`: allowed on local viewers, asked once on chat surfaces, blocked in unattended contexts:
  tools/approval/decide.py `_decide_code`). Only a sandboxed runtime removes that caveat (D1).
- **D2 Signatures from the registry, small.** Generated from each tool's JSON Schema on the conversation's surface:
  `read_file(path: str, offset: int = 1, limit: int = 500) -> dict` + the description's first sentence, one line
  each; JSON types map to Python annotations, enums to `Literal[...]`, required params have no default. The full
  description is the stub's docstring (`help(read_file)` in a program), not in the prompt. Deferred tools stay out
  of the description; a program calls any tool on the surface by name with `call_tool(name, **args)`.
- **D3 Which tools.** Every tool on the surface except: `execute_code` (no nested programs), `clarify` (the model
  asks the person itself), `delegate_task` (a child agent inside a program: left for later, see Left), the
  `tool_search` meta tools (discovery is the model's; `call_tool` reaches deferred tools). Terminal stays
  foreground-only inside programs (main's rule).
- **D4 Approvals.** Unchanged per call. A gate `Ask` inside a program prompts exactly as for a direct call (ctx.ask);
  a denial raises `ToolError(status="denied")` the program may catch. Stop is the turn's cancel (D6), separate from
  a denial.
- **D5 Progress as typed values.** A `Program` value (core/program.py, declared like `Delegation`): the
  execute_code call id, started_at, and one `ProgramCall` per nested call (index, tool, arguments, state
  running|succeeded|failed(status: denied|error|invalid|...)|refused(budget|stopped)|interrupted, duration;
  a denial is `failed` with status `denied`, core's `denied_by` to be carried once rw/core-v1 lands). Published through
  `ConversationState.observe_program` on every change; the rpc server sends `program.changed {program}` (the whole
  value each time, like `delegation.changed`). The execute_code row also gets a one-line `ToolProgress`
  ("3 calls · read_file src/a.py"), so gateways show one updating line (main 8121aef83c: no progress spam).
- **D6 Interruption.** The host answers calls on worker threads and keeps polling cancel and the deadline every
  50 ms while calls run (today `Kernel._await` calls `dispatch` inline, so a stop waits for the running call). On
  stop: the kernel tree is killed, every in-flight call sees the shared `Cancel`, no call starts after the stop
  (refused, never run), every started call ends exactly once, the program ends `interrupted`.
- **D7 Errors.** A call whose `ToolOutcome.status` is not OK, or whose result is the registry's error envelope (a
  JSON object with a non-empty top-level `error`, main 3e1bfb2935's rule; becomes status-only when core's R9
  lands) raises `ToolError` in the program with `.tool`, `.arguments`, `.status`, `.message`;
  `str(e)` = `read_file(path='x'): <message>`. A missing or unknown argument never reaches the host: stubs have
  real signatures, so Python raises `TypeError` naming the argument. An uncaught error ends the program with its
  traceback plus the calls already made and their ends ("earlier steps may have taken effect").
- **D8 Budgets.** Time: `code_execution.timeout` (300 s) for the whole program, calls included, EXCEPT time a
  nested call waits at an approval prompt (held clock, Claude Code's rule; 29eb98476b on rw/codemode-next). When
  the deadline passes the run stops at once: a call reaching its gate later is refused unasked and never runs. Calls:
  `code_execution.max_tool_calls` (50): the call past it raises `ToolError(status="budget")` at its call site and
  is recorded as refused. Output: main's 50 KB head/tail with the full text spilled to a file whose path is in the
  result; the result says it was truncated.
- **D9 Parallelism.** In the program: stdlib threads (`ThreadPoolExecutor().map(read_file, paths)`); the kernel's
  channel is thread-safe. On the host: a call runs concurrently with others only if its spec is `parallel_safe`
  (the same flag the loop uses for a round); any other call is a barrier: it starts after every earlier call has
  ended, and later calls wait for it (pydantic-ai's `sequential=True` rule). At most 8 at once (the loop's cap).
  Property-tested.
- **D10 History and resume.** The model sees only execute_code's result (its shape unchanged: output,
  `tool_calls_made`, `tool_errors`). The nested calls are stored with the execute_code tool row in
  `messages.display_metadata` as `{"program": ...}` (a JSON display column main already has and reads by key), so
  a resumed session shows the program's calls while the model's history is untouched.
- **D11 Surfaces.** The value and the wire event are this worker's; drawing them is each surface owner's (requests
  filed in their checklists): a program row under the execute_code call listing its calls live, like a delegation
  tree; the code itself one expand away (Claude Code shows calls, code collapsed).
- **D12 When to use (the description).** main's wording kept: 3+ calls with logic between them, filtering or
  reducing large outputs, loops; plus independent reads in parallel. Plain calls for single calls, results to reason
  over in full, anything needing the user (PTC's guidance).
- **D13 Relation to execute_code: extend, behind `code_execution.code_mode` (default false).** Off: main's 7
  hand-written stubs and description, byte-equal. On: generated stubs for every eligible tool, `ToolError`,
  `call_tool`, concurrent host dispatch, `Program` values. Same tool name, so approvals (`execute_code` grants,
  allowlist), history and resume stay uniform.
- **Prompt cache.** The description is rendered once from the conversation's pinned surface; a `tool_search`
  discovery mid-session changes nothing in `tools[]` (deferred tools are reached by `call_tool`). Tested with the
  fake provider's request log (tools[] byte-identical across requests).

## Harness A: the ten code-mode questions (A-tools.md item 1), answered (2026-12-14)
1. Surface: every tool on the conversation's pinned surface, listed or deferred (MCP/connectors included), minus
   execute_code, clarify, delegate_task and the tool_search trio (D2, D3); Python stubs generated from the served
   schemas, rendered once from the pinned surface so tools[] bytes never move (D2, prompt cache; e2e test).
2. Language/runtime: CPython in execute_code's existing kernels, local and remote (D1). Monty kept as a later
   sandbox runtime. Windows: code mode adds only threads/futures over the local kernel, so it goes wherever that
   kernel goes (the kernel's Windows port is execute_code's, not code mode's; area tests are linux-marked).
3. Approvals: the program once as `Kind.CODE` (unchanged), then every nested call through its own gate (D4).
   Concurrent prompts: only parallel-safe calls overlap and hosts key prompts by question id (rpc
   engine `prompts`, REPL modals queue), the same path as the loop's parallel round; item 39's batch card is
   core's and would serve both. NEW: prompt time does not count toward the program timeout (D8, 29eb98476b).
4. Parallelism: parallel_safe calls concurrent (width 8), any other call a barrier (D9, property-tested). When
   core lands item 2's typed Access/claims, `schedule.py` takes them instead of the boolean.
5. Budgets: 50 calls (refused at the call site), program timeout, 50 KB head/tail output (D8). Inner results stay
   `programmatic=True` (no read dedup or char budget: code reads them, main's rule) and never reach the model, so
   metering counts only the execute_code result. Iteration refund for an execute_code-only round: keep main's
   rule; turn.py is core's (told in core-v1.md, item 1).
6. Transcript/display: inner calls are not model rows; they are a typed `Program` value under the execute_code
   row (`program.changed`), stored for resume via D10 (waits on core). Checkpoints: nested writes pass through
   `ctx.mutations` (the same ctx), so snapshots happen. The mutation-verifier footer and edit diffs see only the
   outer call, as in main (main records at agent/tool_executor.py:1130 only).
7. Cancellation: stop kills the kernel tree and every running call shares the run's Cancel; queued calls refused,
   each call ends once (D6, e2e). Partial-result contract: the result lists calls made and `tool_errors`; the
   Program value has every call's end. Timeout now stops calls at the deadline itself (29eb98476b).
8. State lifetime: one kernel per conversation in `state.extra`, closed by `ConversationState.on_close`, untouched
   by compaction (main's); delegated children keep theirs (`Owner(..., ctx.delegated)`); spec change restarts.
9. Prompting: main's when-to-use wording plus parallel reads (D12); one line per tool, full doc via `help()`;
   no first-use doc injection needed (the signatures are in the description from the start, ~720 tokens).
10. Security: env scrubbed by `child_environ` + passthrough (main's builder, ported); a cell can reach the
   network and files like main's (the whole-program `Kind.CODE` approval governs that); no-network sandbox only
   with Monty (D1, later).
Base behaviour, one line: in OFF mode (main's) a nested approval answered after the timeout still runs its
command, then the cell reports a timeout (same in main: inline dispatch).

## Benchmark (scripted, `scripts/bench/codemode/scripted.py`, real `hermes -z`, fake_provider --measured)

Round trips are authored (fixed by construction); prompt tokens, wall time and success are measured. Delay 0.5 s
simulated model latency per request. Baseline at 737de950ca, code mode OFF (main's execute_code, 7 stubs):

| task | variant | round trips | prompt tokens (sum) | last request | wall s | success |
|---|---|---|---|---|---|---|
| audit (search + 4 reads) | plain-seq | 6 | 88,849 | 23,830 | 7.08 | yes |
| audit | plain-batch | 3 | 45,302 | 23,791 | 2.72 | yes |
| audit | code | 2 | 21,519 (-52% vs batch) | 10,884 | 2.39 | yes |
| chain (5 dependent reads) | plain-seq = batch | 6 | 77,854 | 15,313 | 4.19 | yes |
| chain | code | 2 | 21,482 (-72%) | 10,847 | 2.77 | yes |
| probe (6 commands) | plain-seq | 7 | 78,454 | 11,776 | 5.05 | (fact check fixed after) |
| probe | plain-batch | 2 | 22,351 | 11,710 | 4.62 | (fact check fixed after) |
| probe | code | 2 | 21,595 (-3%) | 10,960 | 3.64 | yes |

Reading: ~10.6k tokens of the request are the fixed prompt (system + tools[]). Code mode pays most on dependent
chains (round trips 6 -> 2) and on fan-outs whose raw results are big; nothing on small outputs a batch already
returns in one round. The "++" does not change these numbers for the 7 stub tools; it widens them to every tool,
adds concurrency (wall time on slow independent calls) and makes failures catchable.

## From the overall lead (2026-12-13 23:20 UTC): pi has a code-mode package
/home/dev/workspaces/_refs/repos/pi-mono/packages/codemode: model-written JavaScript in a QuickJS VM (WebAssembly) whose
only capability is calling injected tools; nested tool calls never enter the model's context; one API across a worker
thread, an inline sandbox and a Cloudflare Durable Object. pi's durable harness uses it (packages/durable, "Code Mode").
Include it in your design comparison.

### Benchmark after the build (8d449845fb), scripted, delay 0.5 s; code mode OFF vs ON for the `code` rows

| task | plain-batch (off) | code, off (main's execute_code) | code, ON (code mode) |
|---|---|---|---|
| audit: round trips / prompt tokens / wall | 3 / 45,309 / 2.81 s | 2 / 21,524 / 2.29 s | 2 / 22,963 / 2.11 s |
| chain | 6 / 77,874 / 4.38 s | 2 / 21,495 / 2.37 s | 2 / 22,934 / 2.13 s |
| probe | 2 / 22,355 / 2.35 s | 2 / 21,600 / 2.12 s | 2 / 23,039 / 2.19 s |

Code mode's description costs ~720 tokens per request on the CLI surface (19 tools; 1,670 before long signatures
were cut at 110 characters). All 18 runs succeeded. Authored steps: round trips are by construction.

### Live (opt-in), google/gemini-3-flash-preview via OpenRouter, 3 runs per cell, model chooses (`live.py`)

| task | plain: round trips / prompt tok / wall / ok | code mode: round trips / prompt tok / wall / ok | nested tool calls per run |
|---|---|---|---|
| audit (search + sizes) | 3,3,3 / 9,933 / 5.5 s / 3/3 | 3,3,2 / 11,469 (+15%) / 6.4 s / 3/3 | 4, 0, 1 |
| chain (5 dependent reads) | 5,6,6 / 27,672 / 10.0 s / 3/3 | 3,3,3 / 14,523 (-48%) / 6.2 s (-38%) / 3/3 | 0, 0, 0 (plain `open()`) |
| probe (6 commands) | 3,3,3 / 11,531 / 6.8 s / 3/3 | 2,2,3 / 10,680 (-7%) / 6.1 s / 3/3 | 6, 6, 0 |

Findings: the win is where calls depend on each other (chain); on a small fan-out the model first looks, then
programs, and the description costs more than it saves. The model used `hermes_tools` for terminal fan-out but
plain Python for file reads. An earlier gpt-4.1-mini attempt was refused by OpenAI's upstream policy for the
account (no tokens spent). An ambiguous task file (`NEXT: END ...`) sent a live model into 4 failed programs:
programs fail on data quirks a reading model shrugs off.

## Built (rw/codemode)
- 2b6b2e303e scheduler (schedule.py) + core/program.py; property tests (order, width, first wave, stop).
- c1620e6fbf code mode: signatures.py, program.py (ProgramRun), runner.program_module, kernel Dispatch + thread-safe
  replies, handler `_run_program`, spec render, ToolContext.surface, observe_program.
- cd3887a56e rpc program.changed + contract.ts; e2e through hermes.rpc --stdio (stream values, history, tools[]
  stable, stop kills program + running call; mutation: blocking dispatch -> red).
- 3189085cc7 integration: deny rule + hardline inside a program -> ToolError denied; budget; call_tool; off unchanged.
- ee55e57639 compact signatures; 737de950ca / 8d449845fb benchmarks.

## Proof (2026-12-14, on 0e1bc93945 + the replay tests, scratch worktree _refs/tmp/codemode/replay)
- Replays (mutant in the scratch copy, restored with git checkout, status clean after):
  1. f75b1d21b4/812b6f0f40 disabled toolsets: handler `surface = default_surface()` -> 
     test_a_disabled_toolset_is_out_of_reach_of_a_program red (`['True True']`).
  2. 128820b70e/0199d5261f identity: ProgramRun ctx `session_id=''` -> test_a_nested_call_reaches_plugin_hooks red.
  3. 3e1bfb2935 swallowed errors: no `self.errors.append` -> test_a_failed_call_the_program_swallowed red.
  4. a9241f3e3e head+tail: tail dropped in output.capped -> test_long_output_keeps_its_head_and_its_tail red.
  5. 30b22b54ae stop answerable: ProgramRun ctx `cancel=Cancel()` (not the run's) -> e2e stop test red
     (`nothing from the server for 15s`).
  Plus: EXCLUDED removed from program_tools -> test_a_program_cannot_reach_a_nested_program... never returns (hang,
  killed at 300 s): the hang the exclusion prevents.
- Branch coverage (coverage 7.18 in _refs/tmp/codemode/covlib; in-process host side; runner.py's kernel-side
  source runs in the child): tools/exec/code 86% total; handler 79, kernel 80, output 79, program 83, schedule 97,
  signatures 88, core/program 98.
- Shuffled single-process runs (seeds 11, 22, 33; plugin _refs/tmp/codemode/plug/shuffle_plugin.py, private
  TMPDIR): 36 passed 1 skipped each; 0 threads alive at session end; no process left; git clean (a tracked
  `.coverage` file in the repo is rewritten by any coverage run: restored with git).

## Left (with where)
- [x] D10 storage for resume: done in MP2 candidate 86ba253962 (ToolOutcome.shown, codec.program_of, ProgramPart).
- Surfaces drawing `program.changed` (asked terminal-v1, desktop-v1, gateway-v1).
- Remote backends in code mode answer calls one at a time (remote.answer_request is sync); concurrency is local-only.
- Remote backends: the held clock (D8) is local-kernel only. remote_kernel.run answers a call inline, so its
  deadline is read after the answer (same as off mode / main: a late-approved command runs, then `timeout`);
  the per-call fallback's timeout is the backend's own (remote.py:115), and the remote child gives up on any reply
  after 300 s (runner.py:110, main's). Fix needs the remote protocol to know a reply waits on a person; not done.
- Sandboxed runtime (Monty) for unattended contexts: D1; not built.
- delegate_task / clarify inside programs: excluded (signatures.EXCLUDED).
- [x] Off-mode parity gap: execute_code ignored disabled toolsets (SURFACE_KEY never set): fixed a7701ebd5c
  (reads ctx.surface; test_off_mode_also_leaves_a_disabled_toolset_out red before: the terminal call ran).

## From core (2026-12-14)
- `registry.dispatch.run` returns `Ran(outcome, produced, capped, took)` (81961b5278); add `.outcome` in
  `program.py` if yours lands second; `Ran.took` is the call's time, approval included. Keep both our `dispatch.py`
  edits (now `replace(ctx, call_id=call.id, tools=surface)`: field renamed `ToolContext.tools`, 3d378edeaf).
- R9 (94a512fec9): the registry ends a handler's text result `Status.ERROR` when it reads as failed by main's
  `_detect_tool_failure` (`hermes.tools.registry.verdict.reads_failed`): wider than your `_error_of` (also
  `success: false` with a message, a failed status, an all-failed batch, a terminal exit code != 0; never a landed
  write or a guardrail refusal). Your program view can read the status alone.
- D10 (`ToolOutcome.display` stored as the row's `display_metadata["program"]`): yes, please do it on top of mine once
  core's merge point lands; `transcript.add_result` and `codec.tool_parts` are the two places.

## From integration (W0, 2026-12-14 09:40 UTC): landed in batch 7
rewrite/first-principles = 01cb94757f (pushed) holds panels MP3 9c30dc1938, core-v1 44d5ad56d6, codemode 3135a04f53,
gateway-v1-routes a282f6a112. Merge it into your branch before your next merge point. Fixes made at the merge
that touch your files: codemode's test helper reads `run(...).outcome.content` (core's Ran) (ed78792c6c); three
tests read YAML with ruamel (7025741dac); tern bundle rebuilt + tern fixture answers the full CommandResult.
Full run 11 at 01cb94757f is queued (tmp/w0/full11); a failure it finds goes to its owner here.

## From core (2026-12-14 ~10:40 UTC): API changes on rw/core-v1 (land with core MP1)
- `hermes.model.cancel.Stop(reason, issuer: StopIssuer | None)`: `Cancel.set(stop: Stop = Stop())` takes a Stop, not
  words (`Cancel.reason` still reads the words; `Cancel.stop` the cause). `Session.interrupt(stop: Stop = Stop())`
  likewise. A person's stop is `Stop()` / `Stop("why")`; a system one `Stop.by(StopIssuer.X, "why")` (add a member
  if yours is new). A string passed to `set` fails when `.reason` is read. Exit reasons follow main
  (`interrupted_by_system(<issuer>)`, `interrupted_during_api_call[(<issuer>)]`). codemode's `ProgramRun._halt`
  already moved over in the merge (timeout = `StopIssuer.TIMED_OUT`).
- `hermes.model.pictures.PictureLimit` / `Fitter`; `Caller(pictures=fit)`; `wire.repair(..., fit=)`; the resizer
  stays in `hermes.tools.media.vision.pixels` (+ `fit`, `fitted_url`, `Shrunk`; `pixels` now in vision's `__all__`).
- `ConversationState.epoch`, `served(key, fresh)`, `results_left()`: keep read-dedup-like records via `served`.
- (W0, 11:5x) tests/e2e/test_rpc_code_mode.py::test_a_stop_ends_the_program_and_its_running_call_and_nothing_queued_runs
  failed once in the batch-10 area run under load (`assert 'failed' == 'interrupted'`), passes alone 2/2 at
  4eb84e184d (with core-v1 ab6735cace). A timing dependence worth a look: what ends the call as `failed` first.

## From integration (W0, 2026-12-14 13:10 UTC): landed in batch 12
rewrite/first-principles = fea2c64632 (pushed) holds your merge point. Merge it before your next merge point.
Also in it: uv.lock now records main's [options] exclude-newer-span (run `uv lock` WITHOUT UV_NO_CONFIG, which
the wt2/*.sh wrappers export: under it uv ignores [tool.uv] and drops the block); three packages moved back to
releases older than 3 days (python-engineio 4.15.2, python-socketio 5.19.0, vercel-cache 0.8.1).

## From core (2026-12-14 ~23:00 UTC): ProgramRun's question-time counter is now the shared HumanWaits
rw/core-v1 1c36950b46 (harness 67) adds `hermes.tools.questions.waits.HumanWaits` (main's human_wait: overlapping
waits once, one wait at most approvals.timeout + 60 s). `ProgramRun._asker`/`waited()` in tools/exec/code/program.py
use it instead of their own `_open/_held/_held_since` copy (same rule; it gains main's ceiling). Your test
`test_time_at_a_prompt_does_not_count_against_the_programs_timeout` passes unchanged. Expect a small conflict there
if you touch those lines.
