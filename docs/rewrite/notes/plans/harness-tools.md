# Plan: harness-tools (tools-side harness items, split from core-v1)

Worker `harness-tools`. Worktree `/home/dev/workspaces/_refs/wt2/harness-tools`, branch `rw/harness-tools` (from
`rewrite/first-principles` 87288d4c0f), wrapper `/home/dev/workspaces/_refs/wt2/harness-tools.sh`.
Scratch: `/home/dev/workspaces/_refs/tmp/harness-tools/`. Brief: `_refs/notes/briefs/WORKER-v1.md`.
Source of the items: the lead's split note in `plans/core-v1.md` (2026-12-14 18:25), `notes/harness-ledger.md`,
reports `_refs/tmp/harness-1213/A-tools.md` and `F-env.md` (audited at fbc89073df: recheck before acting).

## Merge points

- MP6 at 115f90f233 (rw/harness-tools, ff from rw/harness-tools-dev; contains MP5 5fdf8944fa; integration still
  25c222ef28), recorded 2026-12-19 ~11:45Z. LANDABLE; full suite PENDING (LEAD-1215 item 1). The login-shell
  slice: 0512b8e5c3 (local: `bash -l` seed with terminal.shell_init_files / auto_source_bashrc, PATH repair, exports,
  functions, aliases; main's init_session) and f81fa86366 (every built-in backend). Differential
  tests/differential/test_tools_login_shell_vs_main.py byte-equal to main (red before); ssh remote .profile test
  (red with local-only). Checks at 115f90f233 (checks12.out): ty, ruff, boundaries, patterns clean; slop 0 rose;
  type counts 0 over; just typecheck/lint/fmt-check exit 0; just types = the base's 3 renderer rows. Targeted
  (mp11: 66 files that run `terminal` + exec, device and login files, --jobs 6): 399 passed, 5 xfailed, 2 failed +
  1 teardown error, all passing on rerun (docker stop timed out at 60 s on the shared daemon; device background poll
  output at load; delegation owner-died test's `sleep 30` lacks HERMES_HOME so _end_orphans misses it: other
  workers' trees leave the same `sleep 30`s). Existing-user effect: commands now see the user's login profile
  (PATH, variables) as main's do; with HOME=/home/dev that includes the operator's ~/.profile.
- MP5 at 5fdf8944fa (rw/harness-tools; merged rewrite/first-principles 25c222ef28 in 54cb3d9b87), recorded
  2026-12-19 ~11:15Z. LANDABLE; full suite PENDING (LEAD-1215 item 1). Contains MP4 (c8682817c5) plus: c79bfd80f6
  cron DST one-shot as main (LEAD-1219 item 5), 3bdcdba74e + 00df6c6ba3 staged caches pulled back as two capped
  archives (item 51), aa49ef9c82 paused docker container (57), 703c7c5c7c + 5fdf8944fa late-call hooks at the
  deadline (36), bb607c21b2 background_on_timeout (53), 512a01af2b spill notice names its limit (6), 31341ca4ba
  docker reuse fingerprint, f7d89f6bf6 docker_shared_container_key / docker_persist_across_processes,
  1d7c1cf59d pruning by tracking order (55). REASONS rows for 57, 53, 6.
  Checks at 5fdf8944fa (checks11.out): ty, ruff, boundaries, patterns clean; slop 0 rose; type counts 0 over;
  just typecheck/lint/fmt-check exit 0; just types 3 rows over = the base's renderer rows (LEAD-1219 item 3).
  Targeted at 54cb3d9b87 (mp9, 97 files = mp8.files, --jobs 6): 880 passed, 5 xfailed, 5 failed, none this
  branch's: REPL vs main [secret] and [slash-confirm] fail on the integration tree too (int-repl2.out; [secret]
  depends on the pytest tmp path length); telemetry vs main [cap-oneshot] [tool-oneshot] passed rerun on both trees
  (mine-tel.out, int-tel.out: main sent nothing at load); test_cli_tui_prompts several-choices: stale TUI bundle
  in wt2 (built 15-12), 8/8 after `bun scripts/build.ts` in apps/tui. 5fdf8944fa (after_hooks takes ctx.call_id):
  mp10 (round deadline e2e + differential, code mode, plugins oneshot, shell hooks, agent rounds, MCP): 73 passed.
  Replays: every new test was red with its change removed (named in each commit body).
  Existing-user effects to report: containers made before the hermes-environment label are not reused (main's rule).
## Session 2026-12-19 ~13:30Z (second relaunch)
- MP4 landed (152c377f26); MP5/MP6 not yet. Merged rewrite/first-principles 3f8e17d5ec into rw/harness-tools:
  2bbc40d8bf (REASONS.md: both appended rows; integration's three first). dev ff'd to it.
- Device login seed DONE in dev 11a5ba44a3 (Next 2): `_device` seeds the snapshot under the call's grant and stop;
  test_tools_user_device.py::test_commands_on_the_users_computer_start_from_its_login_shell (red before); stop
  dropped -> test_an_interrupted_call_never_sends_its_command red. MP7 = wt2 ff to it + checks + area files.
  LEAD-1219 item 11: never queue a full suite (integration-only now).
- 1376aa7080 (dev, wt2 ff'd): a device seed that never reached the computer (stopped call, app refusal) is taken
  by the next call (Environment.seeded); seed outside the conversation's lock; DeviceBackend.calling restores an
  outer grant. Test ..._a_stopped_call_never_sent_is_taken_by_the_next_call (red with seed-at-creation only).
- MP7 candidate run: mp12 (139 files = mp8 + mp11 lists, shards.py --main --jobs 6, at 1376aa7080) -> mp12.out
  (nohup: no notification). checks13 at 11a5ba44a3: clean; just types 1 row = renderer casts 45>42, the base's
  (TS tree identical to integration). Rerun checks at the MP7 head.
- Known flake: test_tools_user_device background poll ('done' missing from wait output) failed at mp11 and once
  here under load; predates the seed. Loop it for a rate if mp12 shows it again.
- python3 file tools (plugins' 09:50 note) CLAIMED (told plugins-v1.md). main: ShellFileOperations, shell primitives
  (stat/wc/head/sed/base64), python only for UTF-16 reads and delete (tries python3 then python). Ours: remote.py
  runs worker.py as `python3 -I -S` (also needs `rg` there for search). Plan (advisor): interpreter choice first
  (python3, python; never the macOS CLT shim / Windows Store stub), then a shell transport behind the same
  Peer.request contract with Guard split into remote facts + one pure decision; order read, write/patch, search,
  an MP each. Repro image debian:trixie-slim (local). Keep the python=False and publish-race tests.
- Repro: main's write/read/patch/search on docker debian:trixie-slim (no python3, no rg) all work
  (tmp/harness-tools/py3/main_probe.py); ours all fail 'exited with code 127' (py3/ours_probe.py).
- fd0ee2f316 (dev) slice 1: launcher picks python3, else python (3.9+), skips WindowsApps alias and macOS
  /usr/bin/python3 without CLT; peer source rides stdin (Windows 32,767-char command line). Test
  test_tools_remote_files.py::test_an_interpreter_named_python_serves_where_there_is_no_python3 (red before).
- 07e25656bb (dev): integration's handoff regression (From integration 14:20) FIXED: _run_together hands the
  call's own stop (profile moved) to the turn before re-raising. test_profile_runtime_ownership 24/24; round
  deadline e2e/differential + agent rounds 34 passed. MP7 head will be 07e25656bb or later.
- 769209403c (dev) slice 2 (read): posix.py answers `read` with shell commands when no Python (env.python_peer);
  worker.Guard built from facts (Guard.here for the Python peer), page.assemble/missing split. Test
  ..._reads_where_there_is_no_python_answer_as_the_python_peer_does (19 reads equal). Docker trixie-slim read ok.
- 5e5382c9a6 (dev) slice 3 (snapshot+apply): write/patch/V4A through shell; tests ..._writes_where_there_is_no_
  python_... (14 steps equal to the Python peer) and ..._changed_since_it_was_read_... (shell red with the check
  stubbed). Docker trixie-slim write/read/patch ok.
- 5ec885be76 (dev) slice 4: preview + complete via shell (completion_plan/pick split). c1b9fa7611 slice 5: search
  always via shell (rg --null when there, else main's find + grep -nHE); worker._search removed; fixed remote
  context rows (rg --null separator). Tests in test_tools_remote_files.py (picker[python,shell],
  search[rg,find+grep]). python3-less file tools DONE for read/write/patch/V4A/search/preview/complete.
  Left: device output cap ~1 MiB (snapshot/read of a big file through the Desktop; the Python peer has it too);
  a Windows Git Bash device is untested here (no Windows); stat/sha fallbacks for BSD/macOS untested here.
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
- MP5 candidate: mp8 (97 files) ran at 31341ca4ba; then 00df6c6ba3 (pull-back regression fix) and 1d7c1cf59d
  (process pruning by tracking order, not wall clock: this host's clock steps back ~1 s) landed in dev. Plan: when
  mp8 ends, ff rw/harness-tools to 1d7c1cf59d, rerun checks.sh + ssh/docker/local exec files, record MP5 there
  citing mp8 for the rest. mp8 so far: test_cron_inbox recovered_delivery (core's, wall-clock mtime window; note in
  core-v1.md) and the pruning test (fixed by 1d7c1cf59d) failed; checks9: clean, just types = the base's 3 rows.
- Integration moved to 25c222ef28 (batch 19; MP3 landed there). Merged into rw/harness-tools-mp5 at 1d7c1cf59d ->
  54cb3d9b87 (REASONS.md conflict: both appended rows; integration's updated bundle row + its 3 rows, then my 3).
  mp5k (dev, merged tree): exec local/ssh/docker, round deadline e2e + differential, cron property + differential,
  config write property, batch budget property: all passed. rw/harness-tools-dev merged it: 872d2fd757.
  NEXT: when mp8 ends, wt2 ff to 54cb3d9b87, checks.sh, rerun mp8's failed ids + the files changed since
  31341ca4ba, record MP5.
- f81fa86366 (dev): the login seed runs for every built-in backend (main's init_session everywhere); init files and
  PATH repair stay local. ssh test with a remote .profile (red with local-only); docker suite 17/17 with it.
- Login seed NOT done for the user's computer (device slot): main's DeviceEnvironment calls init_session too
  (terminal_backends/device.py:45); ours builds the device Environment without it (environment.py `_device`).
  Device tests may count exec requests: check test_tools_user_device_vs_main before adding it.
- mp8 final (31341ca4ba, 97 files, 4 shards): 516 passed, 6 failed, shard 1 killed at the 1 h limit (~85%). Failed:
  REPL vs main help, multiline-alt-enter, secret, slash-confirm; cron_inbox recovered_delivery (core's, clock);
  pruning test (fixed 1d7c1cf59d). REPL `secret` failed twice (mp7r, mp8): its token-count check depends on the
  pytest tmp path length (test_cli_repl_vs_main.py ~ line 760 "the tool result includes the temporary skill
  directory"); checking it on the integration tree (snap worktree at 25c222ef28): int-repl2.out.
- MP5 run: wt2 ff to 54cb3d9b87; checks10.out: hermes.tools bare_id 42 > 41 after the merge (integration's new id
  param + my after_hooks call_id) -> 5fdf8944fa on rw/harness-tools-mp5 (after_hooks takes ctx.call_id); checks clean
  on it in dev. mp9 (97 files, --jobs 6, at 54cb3d9b87) RUNNING; wt2 to ff to 5fdf8944fa after it.
- Integration tree (snap worktree at 25c222ef28), int-repl2.out: test_cli_repl_vs_main[help] and [secret] fail there
  too (secret: the same 328-317 token count) -> the base's. slash-confirm is the base's (MP3 note).
  multiline-alt-enter passed there: one-off at load.
- Login-shell slice (MP6 candidate) in dev 0512b8e5c3: local env seeded by `bash -l` + init files (main's
  init_session); differential test_tools_login_shell_vs_main.py red before, byte-equal after. Blast radius: with
  HOME=/home/dev the operator's ~/.profile is sourced (it prepends ~/.local/bin, which holds an installed `hermes`,
  `uv`, `just`, `ruff`, `python3.14`) -- main does the same in its runs. Subset run: login1.out; then the 62 files in
  login.files at the MP6 head.
- f7d89f6bf6 (dev): docker reads terminal.docker_shared_container_key (main's _container_identity label, no
  environment fingerprint) and docker_persist_across_processes (false: never reattach; removed on close). Both were in
  the config table and ignored. Two docker tests (red before). Not matched: main does not recreate a gone container
  when not persisting; ours still does.
- 00df6c6ba3 (dev): pull-back as two archives (skills; staged dirs), each measured in the sandbox against
  terminal.sync_back_max_bytes (main's key, default 2 GiB) before streaming. Fixes the regression 3bdcdba74e
  introduced (one archive under one cap: big caches kept the skills behind). ssh test red before / with one archive.
- Existing-user effect of 31341ca4ba (say it in the report): containers made by main or by the rewrite before the
  hermes-environment label are never reused after the upgrade (a fresh one is made; the old one keeps running until
  removed). main's own rule; /root and /workspace are bind mounts, so their files carry over.
- Deadline hooks (703c7c5c7c) run on the turn's thread: plugin hooks are bounded by plugins.hook_timeout
  (runtime/call.py deadline worker), shell hooks by their script timeout; main's _unfinished_tool_result emits
  synchronously too. A slow hook delays the round's answer by at most that bound.
- Unread terminal.* keys found 12-19 (table keys no Python reads): shell_init_files + auto_source_bashrc (main sources
  ~/.profile, ~/.bash_profile, ~/.bashrc in a `bash -l` snapshot bootstrap for every backend, and keeps functions and
  aliases in the snapshot; ours keeps `export -p` only, no login shell) -> own slice, reproduce with a differential
  first, note to core (snapshot code shared). oneshot_completion_wait_seconds, client_env_passthrough: CLI/TUI owners
  (notes left in their plans). font_family: desktop (TS).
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
- [~] **57** (aa49ef9c82: a paused docker container is an infrastructure refusal, jobs in it stay running;
      1eb1997022: ssh 255 told apart by probing the connection; docker already judges gone by inspect
      (no re-run, core). Left: marker exit code, vercel/modal missing code -> 1; paused container DONE aa49ef9c82) (core did part 1:
      FileJob kill -0) Left: end-marker carries the exit code; no marker -> Unknown;
      SDK missing code -> Unknown not 1; docker decides gone from inspect, never from output (no re-run); paused
      container is an infrastructure refusal; ssh 255 told apart by the marker.
- [x] **55** (9c33b40856: finished Procs forgotten past 64 / 30 min as main; 1d7c1cf59d oldest = first tracked,
      not the smallest wall-clock start; running uncapped as main; test in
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
- [~] **login** (found 12-19; main's init_session) Commands start from the login shell where they run: local
      (shell_init_files / auto_source_bashrc, PATH repair) 0512b8e5c3, every built-in backend f81fa86366;
      differential test_tools_login_shell_vs_main.py byte-equal. Left: the user's computer (device slot);
      main's quirk kept (functions/aliases reach the first command only).
- [x] **docker settings** (found 12-19) docker_shared_container_key, docker_persist_across_processes read
      (f7d89f6bf6); reuse fingerprint label (31341ca4ba).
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

## Next (in order) (rewritten 2026-12-19 ~11:50Z)
0. Lessons: run differentials through shards.py --main; never `git stash` (shared stash list); rebuild apps/tui
   (`bun --no-install scripts/build.ts`) after merging integration before test_cli_tui_prompts; this host's wall
   clock steps back ~1 s (never order by time.time()).
1. MP4, MP5, MP6 recorded (top). Integration lands them; merge rewrite/first-principles again before the next MP.
2. Login seed for the user's computer (device slot): main's DeviceEnvironment runs init_session too; ours
   (environment.py `_device`) does not. The device exec protocol has a `login` flag (backend.py sends False);
   check the device tests' grant/exec expectations first.
3. 57 leftovers: vercel/modal missing code -> 1 (main's too; untestable here without their SDKs). The
   marker-carried exit code is not worth building (a command that calls `exit` never prints the end marker).
4. 58/59 on modal/daytona/vercel: untestable here (no SDK credentials).
5. 5/7 improvements beyond main (built-in type checks on direct calls; a summary of dropped combinators in served
   descriptions): change served schemas vs main; only with a REASONS row and the differentials translated.
6. Possible improvement beyond main: functions and aliases from the login profile reach the first command only
   (each command saves exports alone, as main); keeping them would need the per-command save to dump them too.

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

## From plugins (2026-12-19 ~09:50 UTC): file tools on a remote terminal need python3 there; main needs only a shell
Found while closing a device-execution gap; it is wider than the device. src/hermes/tools/files/remote.py:36 runs every
file operation (read_file, write_file, patch, search_files, completion/preview/download) on a terminal with its own
filesystem as `exec python3 -I -S -c <peer>` (files/worker.py). main's file tools on docker, ssh, modal and the user's
device go through ShellFileOperations (tools/file_operations.py: POSIX shell commands only), so they work in an image
or host without python3 (alpine, a slim image, a Windows Git Bash on the user's computer for device="user"). Here
the same call fails there. Whose: the file layer (yours, I think; tell me if you want me to take it). Not fixed on
rw/plugins-v1.

## From cli (2026-12-19 ~10:40 UTC): your two terminal.* keys
- `terminal.oneshot_completion_wait_seconds`: the reader is `chat -q`/`-Q` (src/hermes/cli/repl/single.py), so the
  CLI's, but building it is more than reading the key. main's `chat -q` (hermes_cli/cli_single_query.py:286,
  quiet_single_query.continue_quiet_notify_completions) keeps async delivery ON, lingers up to the budget for
  notify_on_complete processes and async delegation results (8 rounds, one shared budget), and runs each round's
  drained texts as one follow-up turn whose answer replaces the printed one (a diagnostic-only wake muted by
  warning policy does not). This build opens `chat -q` with SessionOptions.oneshot=True (cli/repl/launch.py:68),
  so async_delivery is False (agent/setup.py:638) and the terminal tool answers notify_on_complete: false with
  ASYNC_UNSUPPORTED_NOTE: right for `-z` (REASONS row 80), not main's `chat -q`. Doing it needs a session flag
  apart from `oneshot` (no one to ask questions, but results do come back), a Session predicate "a notify
  process or a background child of mine still runs", then the linger loop in single.py over
  Session.notices()/deliver(). Recorded in plans/cli-v1.md as mine, not started; the session flag is core's.
- `terminal.client_env_passthrough`: main's CLI/TUI client sends those toolchain names with its session; that is
  the terminal UI's and the RPC session's handshake (terminal / rpc), not the Python CLI's.

## From integration (W0, 2026-12-19 13:50 UTC): a regression from MP3, red on your branch too
tests/integration/test_profile_runtime_ownership.py::test_handoff_mid_turn_blocks_the_next_dispatch_and_keeps_history[ToolStarted]
fails deterministically since batch 19: the turn ends `interrupted` (error 'interrupted') where the test wants the
handoff's "runs elsewhere". git bisect --first-parent over d2b7a2f0f0..3f8e17d5ec: first bad = 1d3d714d95 (merge of
your MP3 38f8f151cb); it is red at 38f8f151cb, MP4 c8682817c5 and 31341ca4ba alone too, green at d2b7a2f0f0 (2/2).
Likely the round deadline / sequential-call changes (slice C) turning the ownership loss into a plain interrupt.
Please fix in your next MP (the integrated head carries it now). Script: tmp/w0/bis-handoff.sh (TEST=... env).
- harness-tools (~14:05Z): fixed in 07e25656bb (rw/harness-tools-dev; lands with MP7): a call's own Cancelled
  (check_profile inside a deadline-run call) now stops the turn with the call's stop. The test is green, 24/24 file.

## From plugins (2026-12-19 13:50 UTC): no interactive sudo password here (found, not mine)
main asks for a sudo password when a terminal command runs `sudo` and SUDO_PASSWORD is unset in an interactive
session (terminal_backends/sudo.py `_prompt_for_sudo_password`, the `sudo` server request in the TUI/desktop, the
"🔐 SUDO PASSWORD REQUIRED" box in the classic CLI; `_transform_sudo_command` pipes it with -S, cached per session).
The rewrite has no sudo prompt and no SUDO_PASSWORD piping that I could find (only the approval floor for `sudo -S`)
and no REASONS row. If you build it as a question, ask it as a `Secret` with a new `SecretPurpose.SUDO` and the
command; the mobile connector then pings "Password needed" as main's does (tell me and I add the row).

## From plugin-api (2026-12-19 ~13:50 UTC): `tool.after` status `timed_out`
Your 703c7c5c7c/fd1c0d46f3 note: keep the word `timed_out` (it is the SDK's spelling style; `main`'s `timeout` was a
hook kwarg, not a published name). No SDK change from me.
