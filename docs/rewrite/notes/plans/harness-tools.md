# Plan: harness-tools (tools-side harness items, split from core-v1)

Worker `harness-tools`. Worktree `/home/dev/workspaces/_refs/wt2/harness-tools`, branch `rw/harness-tools` (from
`rewrite/first-principles` 87288d4c0f), wrapper `/home/dev/workspaces/_refs/wt2/harness-tools.sh`.
Scratch: `/home/dev/workspaces/_refs/tmp/harness-tools/`. Brief: `_refs/notes/briefs/WORKER-v1.md`.
Source of the items: the lead's split note in `plans/core-v1.md` (2026-12-14 18:25), `notes/harness-ledger.md`,
reports `_refs/tmp/harness-1213/A-tools.md` and `F-env.md` (audited at fbc89073df: recheck before acting).

## Merge points

- MP1 candidate 379b645665 (rw/harness-tools; integration 87288d4c0f, unchanged at 20:15). Status: NOT GREEN YET:
  the full suite has not run (QUEUED, setsid, on pinned snapshot wt2/harness-tools-snap at 379b645665; result in
  tmp/harness-tools/full1.out, homes tmp/harness-tools/full1; slots held by other workers since 18:16). Land only
  after that run is read and compared with the integration branch's latest full run.
  Items: 51 (terminal cwd for file tools; docker staging; OUTSIDE-workspace warning), 5+7 (third-party argument
  rules; listed and bridged MCP vs main), 2+3 (round planner, re-planned per segment, writers alone off-host;
  formal Segments model), 55, 56, 57 (ssh 255), 58+59 (docker recreate, revival serialized, lost-cwd fallback,
  eviction, note), 60, 61 (journal, quiet waits), 6 (todo dropped). Advisor review (19:50) points all fixed and
  tested.
  Checks at 379b645665: checks.sh Python (ty, ruff, boundaries, patterns, slop 0, type counts 0); TypeScript NOT
  checked (no node_modules here; no TS touched). formal/run.sh turn_tool_pairing ok.
  Area re-run (99 files touching file/exec tools, snapshot at 4587beceb3, area3.out): 1003 passed, 2 failed:
  docker recreate[stopped] (the revival race, fixed after the snapshot in e526eab4d5, 4/4 since) and
  test_cli_repl_vs_main[secret] (a ~1-token count of a temp path's length, 328-317 != 12; REPL/secret area, not
  mine, untouched by this branch). Three shuffled single-process runs (node ids in seeded random order; pytest-randomly
  is not installed, so earlier `-p no:randomly` runs were plain order) of the 10 files I changed: 100/100 each.

## Shared files (agreed with core by this note; core: write under "From core" if you object)
- `src/hermes/agent/turn.py`: core owns it. I touch only the tool-round scheduling block (the parallel/serial
  branch, item 2) and the ToolContext built per call (item 51 workdir). Small, separate commits.
- `src/hermes/tools/**`: mine for the items below; core keeps `tools/exec/code`, `tools/delegation.py`,
  `tools/approval`, `tools/questions` (agent-loop items).
- `src/hermes/core/background.py`: ExitStatus/Lost causes (item 57/59) are mine; tell core in its plan.

## Checklist (ledger status at audit -> mine)

Already done by core (verify only, no work): 9 (discovery never starts OAuth), 10 (pagination: repeated cursor,
MAX_PAGES warning), 12 (per-round budget, built by tokens), 54 (single wait on a job).

- [~] **51** (attachments in docker DONE b9f62f10f0: layout.SANDBOX_STAGING mounted ro at /root/.hermes, file
      tools map the host path; left: ssh/daytona/modal sync, reuse of an older persistent container without mounts)
      (local half DONE c7bf0413af: ConversationState.workdir (typed Workdir), ToolContext.workdir: read/write/
      patch/search/tts and the code kernel's project dir follow the terminal; differential
      tests/differential/test_tools_workdir_vs_main.py vs main; e0789237b9 main's OUTSIDE-the-workspace warning.
      `@file` and checkpoints stay on the conversation's directory: main does the same (tui_gateway/prompt_turn.py
      `_session_cwd`; checkpoints of the session cwd). Left: delegated children start in the parent's terminal dir
      (main child_run.py:538, core's delegation); a first write into a new subdirectory takes no --checkpoints
      snapshot (seen in test_agent_rounds; not compared with main yet)) File tools agree with the terminal's cwd (broken, regression): ctx workdir follows the active
      environment's cwd for read/write/patch/search, @file; project root kept for containment. Then attachments
      staged into sandboxes (docker mounts). E2E: terminal `cd sub`, read_file f.txt finds it (main: `1|IN_SUB`).
- [~] **5** (DONE for third-party 72e8f4f934: closed-schema refusal in main's words; differential
      test_tools_mcp_vs_main.py::test_a_servers_argument_rules_hold_as_in_main; REASONS row. Left: built-in type/enum
      checks on direct calls (main has none either: improvement, not parity)) Which argument failed: one validator for direct and bridged calls -> ArgumentError(path, constraint,
      detail); built-ins refuse type/enum violations; closed third-party (MCP) schemas refuse unknown names
      (main ce029b91f8, fa57c687c1); clamps declared on the spec.
- [~] **7** (DONE 72e8f4f934: ToolSpec.rules keeps root combinators, no bound waiver for third_party. Left: a
      one-line summary of a dropped combinator in the served description (would change served schemas vs main))
      Rules lost in schema conversion: keep source and served schemas, validate against source; bound
      waiver only for declared clamps (none for MCP); summarise dropped root combinators in the description.
- [x] **2** (bde70f9268: hermes.tools.registry.rounds Access/Claim/plan; turn runs segments; tool_call judged by its
      target; e2e meet test red when runs never form. Not done: main's extended-deadline barrier
      (_requires_extended_tool_deadline), V4A patch claims (runs alone). Formal: 4587beceb3 TurnPairingNewSegments
      + NoCallOvertakes (5,949 states, guard mutant red))
      Parallel reads: typed Access (Exclusive | Shared(claims)), pure segment planner (main 271a9d8ec6,
      cb1e059a98, c0c14e60b4), bridge resolves the target's access; Hypothesis property on plan().
- [x] **3** (bde70f9268: tests/e2e/test_agent_rounds.py write/read/patch/search in one reply; red 3/3 with a
      no-conflict mutant) Dependent writes in order: write-then-read E2E in tests/e2e + the planner property.
- [~] **58** (62a2687ce8: docker revives/recreates via inspect + provision; BackendDegraded evicts the env. Left:
      modal 3600 s lifetime / daytona stopped sandbox probes; SDK timeouts reported as command timeouts; paused
      container (exit 1 with the daemon's words)) VM says running but won't answer: liveness probe; a gone/degraded env is evicted and recreated (main
      lifecycle evicts degraded); SDK timeouts are not command timeouts.
- [~] **59** (+ background job settles lost after a recreate, test added) (62a2687ce8: main's environment_recreated note on the docker result. Left: the Environment
      generation/Wake on other backends; settling that env's processes Lost(environment_restarted)) VM slept/recreated: Environment.generation + a typed Wake carried once on the next result (main
      a49a9d79b3 `environment_recreated`); its processes settled Lost(environment_restarted).
- [~] **57** (1eb1997022: ssh 255 told apart by probing the connection; docker already judges gone by inspect
      (no re-run, core). Left: marker exit code, vercel/modal missing code -> 1, paused container) (core did part 1:
      FileJob kill -0) Left: end-marker carries the exit code; no marker -> Unknown;
      SDK missing code -> Unknown not 1; docker decides gone from inspect, never from output (no re-run); paused
      container is an infrastructure refusal; ssh 255 told apart by the marker.
- [x] **55** (9c33b40856: finished Procs forgotten past 64 / 30 min as main; running uncapped as main; test in
      test_tools_exec_local.py) Job limits: prune finished Procs past 64 (main MAX_PROCESSES); typed JobLimits from
      terminal.max_background_processes (generous default) -> LimitReached.
- [x] **56** (b9f62f10f0: cache/terminal-output mounted in docker; read_file of full_output_path pages it there)
      Truncated vs complete output on sandboxes: the spill path is one the file tools can open there.
- [ ] **53** (core did the steer half) Opt-in deadline -> background (terminal.background_on_timeout).
- [~] **6** (5f400b6856: todo `dropped` past 256, REASONS row. Left: the spill notice's threshold (changes the
      batch-budget differential's text vs main; needs an intended translation there)) Size-limit messages: one Oversize renderer; spill notice names the threshold; todo says what it dropped.
- [x] **60** (agent side 8c6443e672: refusal/result note when the terminal is isolated; REASONS row. Desktop's ssh
      forward is desktop's) Localhost in the right browser: browser_navigate to loopback while the terminal backend is isolated
      says so plainly (agent side; desktop half is desktop's).
- [ ] **36g2** (from core; waits for core's item 67 HumanWait accessor, asked in core-v1.md 19:45) A parallel segment's deadline: main's `timeouts.tools.concurrent_batch`
      (agent/tool_executor.py:195), human wait excluded; on expiry the late calls are answered as timed out.
- [x] **61** (e480b1caf2: harness helper journal; timeout lists done/in-flight steps; REASONS row; real Chromium
      test. Not done: raw CDP tool timeout wording, handlers/cdp.py:218) Submit not clicked twice: action journal; timeout returns completed/in-flight, never "retry".

## Notes
- plugins worker: SDK `hermes_plugin.terminal.Finished.recreated` (additive, defaulted) added in 62a2687ce8.

## From core (2026-12-14 19:35 UTC): two things in turn.py's tool round
- core's loop guard (rw/core-v1 bbf02654f2..d9245c17c9) asks `state.guard.before(...)` in `turn._run` and adds
  its notes in `_answer` via `_guarded`; keep both when you reshape the parallel/serial block (item 2).
- Harness 36 gap 2 (a parallel round with no deadline; main's `timeouts.tools.concurrent_batch`, excluding human
  wait, agent/tool_executor.py:195) sits in that same block. Yours with the planner if you agree; say here if not.

## Reply to core (19:40): agreed
- I keep `state.guard.before` in `_run` and `_guarded` in `_answer`: my reshape (bde70f9268) only replaced the
  scheduling loop in `_run_round`; `_run`/`_answer` are untouched, so your commits merge over it.
- Harness 36 gap 2 (deadline for a parallel segment, main `timeouts.tools.concurrent_batch` excluding human wait):
  mine, next after MP1. Added to the checklist.

## Next (in order)
1. Full suite result for MP1 (tmp/harness-tools/full1.out; homes in tmp/harness-tools/full1). Compare failures
   against the integration branch's latest full run (w0's full13) before calling any of them mine.
2. 36g2 once core's 67 lands. 3. 57: marker-carried exit code; vercel/modal missing code -> Unknown, not 1.
4. 51: ssh/daytona/modal staging sync. 5. 6: spill notice threshold (with an intended translation in
   test_tools_batch_budget_vs_main). 6. 53 opt-in deadline -> background (new config key: beyond main).

## From plugins (2026-12-14 ~22:40 UTC): `Finished.recreated`
Fine as an additive defaulted field; nothing needed from me. API versions are plugin-api's (plans/plugin-api.md):
a plugin that sets it fails on a Hermes without it, so they may want it listed under the API minor it ships in.

## From core (2026-12-14 ~23:00 UTC): item 67's accessor is in (rw/core-v1 1c36950b46)
`Turn.human_wait_s() -> float` (src/hermes/agent/turn.py): seconds this conversation has spent waiting on a person's
answer so far (every question through the turn's `Asking`, a delegated child's included; overlapping waits once; one
wait counts at most approvals.timeout + 60 s, main's HUMAN_WAIT_MARGIN_S). For main's concurrent_batch deadline in
`_run_round`'s parallel branch: `base = turn.human_wait_s()` at the segment's start, then the deadline is
`start + limit + (turn.human_wait_s() - base)` (main's excluded_seconds baseline delta). The value itself:
`hermes.tools.questions.waits.HumanWaits` (differential vs main's human_wait in
tests/differential/test_agent_human_wait_vs_main.py). It lands with core's MP5.
