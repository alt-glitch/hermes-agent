# Plan: harness-tools (tools-side harness items, split from core-v1)

Worker `harness-tools`. Worktree `/home/dev/workspaces/_refs/wt2/harness-tools`, branch `rw/harness-tools` (from
`rewrite/first-principles` 87288d4c0f), wrapper `/home/dev/workspaces/_refs/wt2/harness-tools.sh`.
Scratch: `/home/dev/workspaces/_refs/tmp/harness-tools/`. Brief: `_refs/notes/briefs/WORKER-v1.md`.
Source of the items: the lead's split note in `plans/core-v1.md` (2026-12-14 18:25), `notes/harness-ledger.md`,
reports `_refs/tmp/harness-1213/A-tools.md` and `F-env.md` (audited at fbc89073df: recheck before acting).

## Merge points

- MP1 at 713965fcb0 (rw/harness-tools; merged rewrite/first-principles e9b9db51cf in 2b52f2ec3e; 713965fcb0 adds
  one test only: device file calls ignore the agent's cd, red with own_dir=False), recorded 2026-12-15 ~03:20Z
  under LEAD-1215 item 1. LANDABLE. Full suite PENDING: the integration worker's batch is the evidence (queue held
  14 waiters at load 70-85 for 5 h; the old queued run on 379b645665 lacked 4e7a7c249d and was killed by its PID).
  The e9b9db51cf merge resolved environment.py/terminal.py/remote.py/turn.py against core MP6 and the device slot
  (device envs keep their own cwd: own_dir=True); details in the merge commit body.
  Final batch at 2b52f2ec3e (shards.py --main, 37 files: user-device, device routes, checkpoints, slash terminal,
  agent rounds, todo, REPL vs main, TUI prompts (bundle built), exec, workdir, MCP, browser exec, human wait):
  283 passed, 5 xfailed, 0 failed (tmp/harness-tools/mp1b.out). checks.sh and formal turn_tool_pairing re-run green.
  Items: 51 (terminal cwd for file tools; docker staging; OUTSIDE-workspace warning), 5+7 (third-party argument
  rules; listed and bridged MCP vs main), 2+3 (round planner, re-planned per segment, writers alone off-host;
  formal Segments model), 55, 56, 57 (ssh 255), 58+59 (docker recreate, revival serialized, lost-cwd fallback,
  eviction, note), 60, 61 (journal, quiet waits), 6 (todo dropped).
  Checks at 6ad36773fb (and again at 2b52f2ec3e): checks.sh: ty, ruff, boundaries, patterns clean; slop 0 rose; type counts 0 over; just
  typecheck/lint/fmt-check exit 0 (TypeScript checked, after just install). formal/run.sh turn_tool_pairing ok
  (TurnPairingNewSegments 5,949 states).
  Area run BEFORE the e9b9db51cf merge, at 0ac0b85ac8 (327 files touching file/exec tools, 4 shards, area5.out): 4154 passed, 17 failed, 6 errors.
  Two were this branch's, both fixed: 8f5c64b495 (parallel writes vs checkpoints: safe /rollback kept both files;
  test_slash_terminal_vs_main::test_rollback_restore_answers_as_mains_server red here and green on integration
  before, 3/3 green after) and 6ad36773fb (todo differential now applies item 6's REASONS row to main's answer).
  The rest are not this branch's: 9 test_cli_repl_vs_main (main-store/runtime/facts.json briefly missing; pass on
  rerun); test_cli_tui_prompts (TUI bundle not built in that run; pass after `just tui build`; the ctrl-c case
  passes alone on both trees, flaky at load 85); test_rpc_code_mode stop, test_cli_stream_json and test_agent_memory_provider_vs_main (pass on rerun);
  test_cli_profile_vs_main clone/import errors (same errors on the integration tree, side-by-side rerun tmp/harness-tools/re-int.out).
  Area re-run at 713965fcb0 (same 327 files, TUI rebuilt) RUNNING detached: tmp/harness-tools/area6.out. Read it
  first next session; a red there that the integration tree does not share revokes LANDABLE.
  Earlier evidence at 379b645665: three shuffled single-process runs of the 10 changed test files 100/100 each.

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
- [ ] **36g2** (UNBLOCKED: Turn.human_wait_s is on the branch since e9b9db51cf; core's formula under "From core 23:00".
      Before coding: main's handling of late workers (interrupt/abandon/join), an owned executor that does not join
      on expiry, each late call answered once (extend Segments' EveryCallAnsweredOnce + guard mutant), no sleeps) A parallel segment's deadline: main's `timeouts.tools.concurrent_batch`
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
0. Lesson (2026-12-15): run differentials through `scripts/test/shards.py --main ...` (or full-suite.sh); bare
   pytest skips `requires_baseline` tests, which is how the todo differential stayed red from 5f400b6856 unseen.
1. 36g2 is UNBLOCKED: `Turn.human_wait_s` arrived with e9b9db51cf (turn.py:246).
2. 36g2: build it (core's formula under "From core 23:00"). 3. 57: marker-carried exit code; vercel/modal missing code -> Unknown, not 1.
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

## From integration (W0, 2026-12-14 23:30 UTC): merge the integration branch before (re)queueing a full run
rewrite/first-principles = b7ff34b396 carries 4e7a7c249d: `hermes import` no longer calls sync(2), which hangs forever
(D state, unkillable) on this host since 19:12. A full run of a tree without it hangs in test_services_backup_vs_main
/ test_services_backup_roundtrip until its shards.py timeout. Batches 15-16 landed: gateway-platforms MP1, desktop-v1 MP7.
