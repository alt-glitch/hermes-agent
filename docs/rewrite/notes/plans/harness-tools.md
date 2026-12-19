# Plan: harness-tools (tools-side harness items, split from core-v1)

Worker `harness-tools`. Worktree `/home/dev/workspaces/_refs/wt2/harness-tools`, branch `rw/harness-tools` (from
`rewrite/first-principles` 87288d4c0f), wrapper `/home/dev/workspaces/_refs/wt2/harness-tools.sh`.
Scratch: `/home/dev/workspaces/_refs/tmp/harness-tools/`. Brief: `_refs/notes/briefs/WORKER-v1.md`.
Source of the items: the lead's split note in `plans/core-v1.md` (2026-12-14 18:25), `notes/harness-ledger.md`,
reports `_refs/tmp/harness-1213/A-tools.md` and `F-env.md` (audited at fbc89073df: recheck before acting).

## Merge points

## Session 2026-12-19 (restart after the weekly limit; LEAD-1219)
- Worktree was clean at c8682817c5; integration still d2b7a2f0f0 (nothing to merge). The 15-12 MP4 runs died with
  the host: re-running checks.sh (checks8.out, now includes `just types`) and targeted 56 files (mp7.out) in wt2.
- LEAD-1219 item 5 (cron DST property) DONE in dev c79bfd80f6: main stores an offset-less one-shot as typed with
  fold=0 (`02:30-05:00`), we normalised (`03:30-04:00`); now equal. Differential test_cron_tool_vs_main (gap+fold
  steps and texts) red before, green after; property compares text + epoch (PEP 495: ZoneInfo gap/fold datetimes
  never == another tzinfo) with gap/fold @examples; red with the old parse. Cron files run: cron1.out.
  Dev runner: tmp/harness-tools/dt.sh (pytest in dev with main wired as shards.py --main does).
- Item 51 caches DONE in dev 3bdcdba74e: Staging.pull_back brings back staged-cache files changed/new under a directory a
  file was sent into (main's mapped_dirs), never over a credential file, never through a link. Test
  test_tools_exec_ssh.py::test_staged_caches_written_inside_the_remote_come_back_when_it_closes (red before; red with
  the credential guard removed; red with any cache dir accepted). ssh file 10/10.
- Item 57 paused container DONE in dev aa49ef9c82 + REASONS d52041bd4c: exec refusal words -> docker inspect
  State.Status; paused -> BackendPaused ("... is paused, so the command did not run. Unpause it (docker unpause
  <id>)"), env kept; FileJob poll on BackendPaused keeps the job running. Test test_tools_exec_docker.py::
  test_a_paused_container_is_said_to_be_paused_not_a_failed_command (red before; red without the poll catch).
- 36 residual DONE in dev 703c7c5c7c (+ sdk doc fd1c0d46f3): a late call's after hooks (tool.after, shell
  post_tool_call) fire once at the deadline with the timeout text, status timed_out; the worker's own late end is
  not reported (ToolContext.answered: Answered). e2e test_agent_round_deadline.py 2/2 (red before; worker-side
  suppression removed: red 3/3). plugin-api told in its plan.
- Item 51 docker reuse DONE in dev 31341ca4ba: `hermes-environment` fingerprint label (image, mounts, home; main's
  _reuse_environment_fingerprint) joins the reuse filter. Test ..._reused_only_with_the_same_image_and_mounts (red
  before). Also 512a01af2b (item 6) and 83a2e92a6b (type ratchet for after_hooks).
- MP5 candidate = rw/harness-tools ff to 31341ca4ba (2026-12-19 ~09:50Z): checks9.out + targeted 97 files
  (mp8.files = mp5.files + files the dev commits touch + cron files) -> mp8.out RUNNING.
- Item 53 DONE in dev bb607c21b2: terminal.background_on_timeout (opt-in, local backend, async delivery):
  hand-off at the timeout -> status backgrounded_on_timeout; config set knows UNSEEDED keys. Tests in
  test_tools_exec_local.py and test_cli_config_write.py (both red before). REASONS row.
- LESSON: never `git stash` in the dev worktree: the stash list is shared by every worktree of the repo (other
  workers' stashes sit there). A failed `stash push` + `stash pop` applied rw/plugins-v1's stash; restored with
  git checkout HEAD -- <file>; their stash entries were kept intact.
- 36 residual struck: main's plugin register_tool has no deadline_floor (hermes_cli/plugins_context.py:302), so
  plugins declaring one is not a parity gap.

- MP3 at 38f8f151cb (rw/harness-tools; on top of MP2, integration still d2b7a2f0f0, nothing to merge), recorded
  2026-12-15 ~04:10Z. LANDABLE; full suite PENDING (LEAD-1215 item 1). Harness 36 gap 2 done in three slices + docker
  test isolation: 76e78eba71 slice A (parallel segment deadline), b39532a4d4 formal Deadline, e35fdcd6bc docker
  profiles unique, 3cd0ade2cf slice B (MCP server timeout -> runs alone), 4a73870eef slice C (sequential_call
  deadline + floors), 38f8f151cb (boundaries/brand fixes).
  Checks at 38f8f151cb: checks.sh: ty, ruff, boundaries, patterns clean; slop 0 rose; type counts 0 over; just
  typecheck/lint/fmt-check exit 0 (after just install). formal turn_tool_pairing: all as expected
  (TurnPairingNewSegments pass 35,917 states; TurnPairingNewSegments_LateResult fail:EveryCallAnsweredOnce).
  Targeted (51 files, tmp/harness-tools/mp4.files, shards.py --main, TUI built): 421 passed, 5 xfailed, 0 failed
  (mp4.out). Replays (each red with its code removed): old turn.py: hermes -z with a wedged plugin tool hits its
  120 s limit, the MCP-hang differential runs past 300 s; rounds.py barrier removed: 'timed out after 1.0s' instead
  of main's slept; floors removed: a 3 s command answered timed out. Differential
  tests/differential/test_tools_round_deadline_vs_main.py 4/4 vs main.
  test_cli_repl_vs_main [slash-confirm] (red in mp2/mp2r, green in mp4) is red on the integration tree too
  (int-repl): the base's, not this branch's.
- MP2 at 86877937db (superseded by MP3, which contains it) (rw/harness-tools; merged rewrite/first-principles d2b7a2f0f0 in a49b39eb32; plus
  86877937db: RUF007 in tests/property/test_tools_round_plan.py, slop tests.property back to 17). Full suite
  PENDING (LEAD-1215 item 1). checks.sh at 86877937db: ty, ruff, boundaries, patterns clean; slop 0 rose; type counts
  0 over; just typecheck/lint/fmt-check exit 0. formal turn_tool_pairing ok. Targeted (32 files, tmp/harness-tools/
  mp2.files, shards.py --main, mp2.out): 303 passed, 5 xfailed, 4 failed: test_cli_repl_vs_main [paste-3-lines]
  [slash-confirm] (known flaky at load, see MP1) and test_tools_exec_docker x2 (two workers' runs shared one profile
  label on the shared docker daemon: fixed in e35fdcd6bc); rerun (mp2r): docker 12/12, REPL slash-confirm red (the base's, see MP3).
  The area6 run on 713965fcb0 was stopped by me at ~46 tests, 0 failures: mp2 supersedes it.
- MP4 at c8682817c5 (rw/harness-tools; integration still d2b7a2f0f0, nothing to merge), recorded 2026-12-19
  ~09:45Z. LANDABLE; full suite PENDING (LEAD-1215 item 1). checks.sh (checks8.out): ty, ruff, boundaries,
  patterns clean; slop 0 rose; type counts 0 over; just typecheck/lint/fmt-check exit 0; just types 3 rows over =
  exactly the base's (LEAD-1219 item 3: renderer casts/record/jsonParse, desktop's and panels'). Targeted
  (56 files, mp5.files, shards.py --main, mp7.out): 440 passed, 5 xfailed, 3 failed + 1 teardown error; rerun of
  the two files (mp7r.out): the three REPL scenarios and batch_budget pass, two other REPL scenarios fail
  (secret, slash-help-skills). test_cli_repl_vs_main is screen-timing flaky at load 45-60 (a different set each
  run; it does not touch remote staging); the batch_budget teardown error was main's own `uv sync`/pm processes.
  Was candidate:
  item 51 slice D, what a remote sandbox gets of the profile home. 0ea3afa98b D1 (skills + SANDBOX_STAGING copied
  to ~/.hermes on ssh/modal/daytona/vercel before commands, rate-limited 5 s, removals; file tools map staged host
  paths to the copy), 65974be0e8 D2 (credential files: terminal.credential_files + skill required_credential_files,
  main's guards; skill_view reports refused ones missing; docker mounts them ro), ebef0e9434 D3 (skills written
  remotely come back on close, sha256 vs what was sent, link/excluded-tree guards, 256 MiB cap), c8682817c5 (hook
  moved into FileJobs.prepared/Environment.close: the wrapper raised bare_time by one). The test sshd now gives its
  sessions their own HOME (SetEnv), so nothing reaches the real ~/.hermes. Tests: test_tools_exec_ssh 9/9 (three
  new, each red with its piece removed), test_tools_exec_docker credential mount. checks.sh + targeted (56 files,
  mp5.files) RUNNING: checks7.out, mp6.out. Not built: caches written remotely do not come back (main maps them).
  Dev worktree: tmp/harness-tools/dev (no venv: PYTHONPATH=$PWD/src:$PWD/sdk/python/src with
  wt2/harness-tools/.venv/bin/python).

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
  Checks at 6ad36773fb (and again at 2b52f2ec3e): checks.sh: ty, ruff, boundaries, patterns clean; slop 0 rose; type
  counts 0 over; just typecheck/lint/fmt-check exit 0 (TypeScript checked, after just install). formal/run.sh
  turn_tool_pairing ok (TurnPairingNewSegments 5,949 states).
  Area run BEFORE the e9b9db51cf merge, at 0ac0b85ac8 (327 files touching file/exec tools, 4 shards, area5.out):
  4154 passed, 17 failed, 6 errors. Two were this branch's, both fixed: 8f5c64b495 (parallel writes vs checkpoints)
  and 6ad36773fb (todo differential applies item 6's REASONS row to main's answer); the rest are not this branch's
  (REPL vs main flaky at load, TUI bundle not built, rpc code-mode stop / stream-json / memory provider pass on
  rerun, profile clone/import errors equal on the integration tree).
  The area re-run at 713965fcb0 (area6) was stopped by me at ~46 tests, 0 failures, when MP2 merged d2b7a2f0f0:
  MP2's and MP3's targeted runs supersede it. Earlier evidence at 379b645665: three shuffled single-process runs of
  the 10 changed test files 100/100 each.


## Shared files (agreed with core by this note; core: write under "From core" if you object)
- `src/hermes/agent/turn.py`: core owns it. I touch only the tool-round scheduling block (the parallel/serial
  branch, item 2) and the ToolContext built per call (item 51 workdir). Small, separate commits.
- `src/hermes/tools/**`: mine for the items below; core keeps `tools/exec/code`, `tools/delegation.py`,
  `tools/approval`, `tools/questions` (agent-loop items).
- `src/hermes/core/background.py`: ExitStatus/Lost causes (item 57/59) are mine; tell core in its plan.

## Checklist (ledger status at audit -> mine)

Already done by core (verify only, no work): 9 (discovery never starts OAuth), 10 (pagination: repeated cursor,
MAX_PAGES warning), 12 (per-round budget, built by tokens), 54 (single wait on a job).

- [~] **51** (remote sandboxes DONE 0ea3afa98b..c8682817c5 (MP4): skills, staged files and credential files
      copied to ssh/modal/daytona/vercel and kept in step, skills pulled back on close, docker mounts credential
      files; staged caches pulled back as main's mapped_dirs (3bdcdba74e). Left: modal/
      daytona/vercel paths are untested here (no SDK credentials; same Backend.run path as ssh)) (attachments in
      docker DONE b9f62f10f0: layout.SANDBOX_STAGING mounted ro at /root/.hermes, file tools map the host path;
      reuse of an older persistent container without mounts DONE 31341ca4ba)
      (local half DONE c7bf0413af: ConversationState.workdir (typed Workdir), ToolContext.workdir: read/write/
      patch/search/tts and the code kernel's project dir follow the terminal; differential
      tests/differential/test_tools_workdir_vs_main.py vs main; e0789237b9 main's OUTSIDE-the-workspace warning.
      `@file` and checkpoints stay on the conversation's directory: main does the same (tui_gateway/prompt_turn.py
      `_session_cwd`; checkpoints of the session cwd). Left: delegated children start in the parent's terminal dir
      (main child_run.py:538, core's delegation); a first write into a new subdirectory takes no --checkpoints
      snapshot: same as main (checkpoints/store.py owner == main's get_working_dir_for_path, read 12-19)) File tools agree with the terminal's cwd (broken, regression): ctx workdir follows the active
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
      (no re-run, core). Left: marker exit code, vercel/modal missing code -> 1; paused container DONE aa49ef9c82) (core did part 1:
      FileJob kill -0) Left: end-marker carries the exit code; no marker -> Unknown;
      SDK missing code -> Unknown not 1; docker decides gone from inspect, never from output (no re-run); paused
      container is an infrastructure refusal; ssh 255 told apart by the marker.
- [x] **55** (9c33b40856: finished Procs forgotten past 64 / 30 min as main; running uncapped as main; test in
      test_tools_exec_local.py) Job limits: prune finished Procs past 64 (main MAX_PROCESSES); typed JobLimits from
      terminal.max_background_processes (generous default) -> LimitReached.
- [x] **56** (b9f62f10f0: cache/terminal-output mounted in docker; read_file of full_output_path pages it there)
      Truncated vs complete output on sandboxes: the spill path is one the file tools can open there.
- [x] **53** (core did the steer half; deadline half bb607c21b2) Opt-in deadline -> background (terminal.background_on_timeout).
- [x] **6** (5f400b6856: todo `dropped` past 256, REASONS row; 512a01af2b: the spill notice names the limit,
      differential translated, REASONS row) Size-limit messages: one Oversize renderer; spill notice names the threshold; todo says what it dropped.
- [x] **60** (agent side 8c6443e672: refusal/result note when the terminal is isolated; REASONS row. Desktop's ssh
      forward is desktop's) Localhost in the right browser: browser_navigate to loopback while the terminal backend is isolated
      says so plainly (agent side; desktop half is desktop's).
- [x] **36g2** (DONE 76e78eba71..38f8f151cb, slices A/B/C; see 36g2 intent below and MP3. Not done: plugin tools
      cannot declare a deadline floor: NOT a gap, main's plugin register_tool has none either;
      main's start-order gate for parallel prompts (042a2cf3d7 part 1) is not modelled: our parallel calls ask
      through `Asking`, which serialises questions itself; late calls' hooks now at the deadline, 703c7c5c7c) (was: UNBLOCKED: Turn.human_wait_s is on the branch since e9b9db51cf; core's formula under "From core 23:00".
      Before coding: main's handling of late workers (interrupt/abandon/join), an owned executor that does not join
      on expiry, each late call answered once (extend Segments' EveryCallAnsweredOnce + guard mutant), no sleeps) A parallel segment's deadline: main's `timeouts.tools.concurrent_batch`
      (agent/tool_executor.py:195), human wait excluded; on expiry the late calls are answered as timed out.
- [x] **61** (e480b1caf2: harness helper journal; timeout lists done/in-flight steps; REASONS row; real Chromium
      test. Not done: raw CDP tool timeout wording, handlers/cdp.py:218) Submit not clicked twice: action journal; timeout returns completed/in-flight, never "retry".

## 36g2 intent (main's code, tests and fix history, read 2026-12-15 02:30Z)
main: agent/tool_executor.py `_ConcurrentBatch.await_completion` (1466), `_unfinished_tool_result` (1546),
`_append_batch_results` (1569), `_resolve_concurrent_tool_timeout` (195: `timeouts.tools.concurrent_batch` >
HERMES_CONCURRENT_TOOL_TIMEOUT_S > 420 s; 0/negative disables; bool/NaN/garbage fall through with a warning;
clamped to MAX_SAFE_TIMEOUT_S), agent/tool_executor_deadline.py (`batch_deadline`: the deadline clears the longest
declared floor of any member + 5 s grace), tool_dispatch_helpers.py:110-124 (`_extend_tool_timeout`: an MCP server's
explicit `timeout` raises the deadline; `_requires_extended_tool_deadline` makes such a call run alone).
Fix history -> behaviours the tests must hold:
- c1784e9093: a hung call never holds the round; finished siblings' results are answered; the late call is answered
  "Error executing tool '<name>': timed out after <N.N>s"; the pool is not joined (process exits with a hung call).
- 22a137ed40: a real result that lands between the deadline and the answering wins over the timeout text.
- 042a2cf3d7: a worker abandoned before its tool started never starts it later (no ghost dispatch, no duplicate
  post hook for a closed call id).
- 3305cfd2bb (#79719): only time parked on a person is excluded (baseline delta of the conversation's human wait);
  a wedged plugin hook or approval transport does not stretch the deadline.
- ededa8c4f1: sequential calls get `timeouts.tools.sequential_call` (default: the batch value); clarify runs inline;
  delegate_task and manage_connections are exempt. (Slice C below.)
- f30020ed5e: an MCP server's own `timeout` is not cut by the outer deadline (extended; runs alone). (Slice B.)
- e1ac37eba1: a tool's own declared timeout (terminal/process floors) is not clipped by the generic deadline.
Telemetry: a timed-out call is outcome `timed_out`, error class `timeout`; it is not observed by the loop guard.
Slices: A = parallel segment deadline (typed Status.TIMED_OUT, core config view, owned threads, late workers silent,
formal Expire + mutant, differential with the MCP `hang` tool); B = extended-deadline barrier + floors;
C = sequential_call deadline (a lone hung web/vision call still holds the turn until C lands: turn.py `_run_round`
serial branch).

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

## Next (in order) (rewritten 2026-12-19)
0. Lessons: run differentials through shards.py --main (bare pytest skips requires_baseline); never `git stash`
   (shared stash list across worktrees).
1. MP4 recorded (see top).
2. MP5 = dev (rw/harness-tools-dev) c79bfd80f6..bb607c21b2: ff rw/harness-tools to it after MP4, then checks.sh +
   targeted (mp5.files + dev1.files) at the new head; dev1 (19 files touched by the dev commits) ran in dev.
3. Item 6 DONE in dev 512a01af2b: spill notice names the limit (Limit: one result's or the batch's);
   test_tools_batch_budget_vs_main translates main's line (`_naming`) 5/5; property measures the real notice.
4. 57 leftovers: the marker-carried exit code is NOT worth it (a command that calls `exit` never prints the end
   marker, so "no marker" cannot mean "status unknown"); vercel/modal missing code -> 1 is main's too and untestable
   here without their SDKs.
5. 58/59 on modal/daytona/vercel: untestable here (no SDK credentials).
6. 5/7 improvements beyond main (built-in type checks on direct calls; a summary of dropped combinators in served
   descriptions): change served schemas vs main; only with a REASONS row and the differentials translated.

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

## From integration (W0, 2026-12-15 02:20 UTC): your candidate can land in the next batch
Per briefs/LEAD-1215.md item 1, a candidate whose only missing piece is its own full suite is recorded as "full suite
pending" and the integration batch run is its evidence. Merge rewrite/first-principles (d2b7a2f0f0: batches 15-18,
incl. core MP6, plugins MP4, gateway MP5, panels MP6, proofs MP2), rerun your targeted tests + checks.sh, record the
merge point with "full suite pending", and I take it in batch 19.

## Disk note for the overall lead (harness-tools, 2026-12-15 ~03:45Z)
`df -h /` showed 32-34 GB free (under the brief's 40 GB line). My scratch is now under 1 MB plus the worktree: I
removed my merged dev worktree (_refs/tmp/harness-tools/dev, 6.7 GB; branch rw/harness-tools-dev kept, fully
contained in rw/harness-tools) and old run directories. The rest of the disk is not mine.
