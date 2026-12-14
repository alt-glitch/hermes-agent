# Harness invariants, theme F (items 50-68): execution environment, jobs, browser, cron, delivery, accounting

Auditor key F-env. Read-only audit of the rewrite at `rewrite/first-principles` HEAD `fbc89073df` against `main`
(`_refs/hermes-baseline`, `770108ef16`). Both trees were left unmodified (the baseline has an untracked `dyn/`
written by another worker's `_refs/tmp/tokens` run at 21:31, not by this audit).

Scratch: `_refs/tmp/harness-1213/F-env/`. Probes are in `probes/` (each prints its evidence and can be re-run).
`mut/` holds a copy of `src/` and `tests/` used for mutation runs; `mut/run.sh <tests>` runs them with that copy
first on `PYTHONPATH`. Paths are relative to `src/hermes/` for the rewrite and to the baseline root for main.

## Summary

| # | Invariant | Status | One line |
|---|---|---|---|
| 50 | Edits land on the user's machine, not the agent host | missing | main has `device="user"` execution (16 commits, Dec 2026); the rewrite has none. File tools do follow the terminal backend (tested). |
| 51 | bash, uploads and reads agree on the cwd | broken | after `cd sub`, `read_file("f.txt")` misses (E2E probe; main finds it). Attachments are not mounted into sandboxes; main mounts them. |
| 52 | Concurrent edits to one file are kept | partial | local: holds, and the mutation goes red. The remote peer's mid-write check survives its mutation (unproven). |
| 53 | A timed-out command becomes a background job | partial | over-cap timeouts are promoted (mutation goes red). main's yield-on-user-message is absent. Neither tree backgrounds a command at its deadline. |
| 54 | Wait on a job by id, not a poll loop | holds-and-proven | `process_manage wait`; two quiet checks switch notify on. |
| 55 | Cap concurrent background jobs | missing | no cap in either tree; the rewrite also never prunes finished processes. |
| 56 | Truncated output is told apart from complete output | partial | local: notice, total and spill path, tested. On docker, `read_file(full_output_path)` fails (main shares this). |
| 57 | A lost exit code is told apart from exit 1 | broken | a docker job killed by `docker stop` stays "running" forever. vercel and managed modal turn a missing code into 1. docker re-runs a command whose output says "is not running". |
| 58 | Detect a VM that says running but won't answer | broken | a paused container (running=true) returns the daemon's error as the command's output with exit 1. A removed container is "degraded" forever, yet the hint says recovery is automatic (main evicts and recreates). A hung SDK call reads as a command timeout. |
| 59 | Tell the model its VM slept and woke | missing | `docker stop`/`start` is silent. No `environment_recreated` (main has it, a49a9d79b3). Modal dies at 3600 s and is never replaced. |
| 60 | Open localhost in a browser that can reach it | partial | the hybrid local sidecar is tested. The desktop pane has no remote-loopback forward or explanation (main: `preview-reach.ts`, 3e9859beca). |
| 61 | No second submit after a browser timeout | missing | both trees say "retry with a larger timeout_s" while the daemon may still be clicking. |
| 62 | Skip missed runs on unpause | partial | the rewrite copies main's deliberate policy: one catch-up run plus `missed ×N`, never a burst. A literal skip needs an operator decision. |
| 63 | Yesterday's output stays out of today's answer | holds-unproven | fresh session per run; `context_from` is a labelled block; a failed run sends its notice, not partial text. No two-run test. |
| 64 | Retry delivery without re-running the task | holds-and-proven | the redelivery test goes red when the CAS is removed. Minor risk: documents are matched by mtime ±1 s. |
| 65 | The sent file is byte-for-byte the checked one | partial | desktop attachments and room files are verified by sha256. Gateway media is re-opened by path on every send attempt (main is the same). |
| 66 | Cached input tokens counted once | broken | state.db stores `input_tokens` inclusive of cache plus `cache_read_tokens`: 10+4 counted for a 10-token prompt (main: 6+4). Reports add the cache twice; cost is overstated. |
| 67 | Human wait is not agent runtime | missing | no human-wait accounting. `--run-budget` raises NotBuilt; `gateway_timeout` is not enforced. Duration metrics include approval waits. |
| 68 | A run's completion is logged once | holds-and-proven | ledger CAS, a formal model and `Completion.set_once`; two mutations go red. |

Worst for users, in order: #51 (relative paths after `cd` silently miss, or write the wrong file), #66 (every
token report and cost estimate is wrong, and main reading a rewrite-written home inherits it), #57+#58+#59 (cloud
and docker sessions wedge, or report dead jobs as running, with no notice), #50 (desktop on a remote backend edits
the server), #61 (double submit).

---

## 50. Making sure the model edits files on the user's machine, not the inference host

**main.** Users can run Hermes Desktop against a backend on another machine. `tools/user_device/` (descriptor, schema,
routes, binding, dispatch, paths) gives each device-capable tool (`terminal, read_file, write_file, patch,
search_files`, plus `computer_use` when cua-driver is present; `tools/user_device/descriptor.py:23`) an optional
`device` parameter. A `device="user"` call goes through `device.*` server requests to the connection that declared
the device (`gateway/user_device_bridge.py`), under its own cwd record (`binding.py:device_env_key`). Paths resolve
with the user's OS semantics (`tools/user_device/paths.py`). History: 7887037d80 (feat, 2026-12-07), 5d70920c37 ("a
device task keeps its own cwd record; the agent's terminal never runs in the user's directory"), 9fe03bea3a ("device
file paths resolve on the user's computer, not with this host's semantics"), 62bb9bc87a, a8d15754bc, 47a499fee6,
295d4d1aaa, and 16 commits in all. Intent: when the person's files are on their own computer, the agent's edits
land there, with consent per action, and never fall back to the server silently.

**Rewrite.** Absent. No `device` parameter, route, descriptor or desktop executor
(`grep user_device|DeviceRoute` → nothing in `src/` or `apps/desktop/src`). SPEC-v1 §4 W6 (line 150) lists "User-device
execution" as work to land. §6 does not leave it out, so it is missing, not not-applicable.

The second facet does hold: file tools act where the terminal runs, never on the agent host when a sandbox is
configured. `tools/files/routing.py:19-37` routes every file action to the active backend, and a broken backend
never falls through to host I/O. Tests: `tests/integration/test_tools_remote_files.py::test_all_file_tools_follow_backend_through_dispatch`,
`::test_missing_or_misconfigured_backend_never_falls_back_to_host`.

**Status: missing** (user-device). The backend-routing facet is holds-and-proven.

**Design.** Add a `Device` execution backend in `hermes.tools.exec.backends` that implements the existing `Backend`
protocol (`run`, `start`, `close`). Its transport is a typed RPC request to the declaring desktop connection
(`hermes.rpc`: `device.exec`, `device.read`, `device.write`; `UserDevice` is a frozen record parsed at
`client.capabilities`). `Environment` is keyed by `(BackendKind.DEVICE, device_id)`, so its cwd and snapshot are its
own. Paths become a `DevicePath(os: OsKind, raw: str)`, never a host `Path`. `ToolSurface` adds the `device` enum
argument only when the session has a declared device, so the pinned surface stays stable. Consent goes through the
existing approval broker with the device named in the request (#40). Owners: `hermes.tools.exec` (backend),
`hermes.rpc` (bridge), `apps/desktop` (executor). Proof: E2E with the desktop harness. A `device="user"` write
lands in the client's directory and not in the server's; a withdrawn device gives a plain error and no host
write.

## 51. Making bash, file uploads and file reads agree on the working directory

**main.** `terminal_backends/workspace_paths.py:191-208` (`_authoritative_workspace_root`) anchors file-tool relative
paths on the session's own terminal cwd record (`tool_session_cwd`). `:407-438` warns when a relative path resolves
outside it. Uploads: `terminal_backends/credential_files.py:300-342` mounts or syncs `attachments`, `images`,
`composer-pastes`, `cache/documents` and others into every sandbox, so a path the agent is given opens there (#69575,
#76577, #110174). History: 75e05d827a ("a tool looks up the calling session's directory"), 29453b69db, e2d383cfa3,
be29d5f260 (hosted sandboxes anchor where the terminal starts), 641c49f841, 2d0fd962b1 (ssh).

**Rewrite.**
- Reads on the local backend: `tools/files/paths.py:66-68` resolves against `ctx.cwd`, the conversation's start
  directory. `agent/turn.py:592-595` builds every call's context with `replace(turn.tools, ...)`, so `ctx.cwd` never
  follows the terminal's `env.cwd` (`tools/exec/terminal.py:232-234`). Remote backends do use
  `env.cwd or env.default_cwd` (`tools/files/remote.py:87`). The two backends disagree with each other as well.
- Uploads: `rpc/handlers/attachments.py:1-8` says attachments sit in "the directory container backends mount". No
  backend mounts it: `tools/exec/backends/docker.py:150-172` mounts only workspace, configured volumes and skills.
  There is no sync for ssh, modal or daytona, and no host-to-sandbox path translation.

**Evidence.**
- `probes/p51_e2e.py`, real `hermes -z` with the fake provider: `terminal("mkdir -p sub && cd sub && echo IN_SUB >
  f.txt")`, then `read_file("f.txt")`. The rewrite answers `File not found: .../work/f.txt`; main answers `1|IN_SUB`.
- `probes/p51_cwd.py`: `write_file("g.txt")` after the `cd` lands in `work/`, not `work/sub/`.
- `probes/p_docker.py`: `read_file(<home>/attachments/a1/note.txt)` on the docker backend gives File not found.

**Test.** None. The suite's helper builds one `ToolContext` per test and never `cd`s before a file call. No decision in
`REASONS.md` or `DECISIONS.md` records a deliberate divergence.

**Status: broken** (a regression from main on both facets).

**Design.** One owner for "where relative paths start": `Environment.cwd` in `hermes.tools.exec.environment`. Give
`ToolContext` a `Workdir` accessor rather than a fixed `cwd: Path`: `ctx.workdir()` returns the active
environment's `cwd or default_cwd` (as `PosixPath` for remote, host `Path` for local). The file tools, `@file`
references and checkpoints all call it. Keep the conversation's start directory as a separate `ctx.project_root` for
the containment warning that main gives (`workspace_paths.py:407`). For uploads, add a `Staging` value in
`hermes.core.paths` that lists the host directories that must exist inside a sandbox (attachments, images,
composer-pastes, cache/documents and cache/terminal-output; see #56). Docker adds them as `-v` mounts at create.
FileJob backends sync them before a command whose arguments name one. A `to_sandbox(Path) -> PurePosixPath`
function is the only translator. Owners: `hermes.tools.exec` and `hermes.tools.files`. Proof: the E2E probe above
as a test, both for local and for docker with an attachment read.

## 52. Preserving concurrent edits to the same file

**main.** `tools/file_state.py` (9c9d9b7ddf "cross-agent file state coordination for concurrent subagents", #13718)
keeps per-agent read stamps, the last writer and a per-path lock. a8af57fcd2 "block stale write_file overwrites".
dddefaefae made paged reads count as a baseline.

**Rewrite.**
- `tools/files/ledger.py:98-137` (`stale_reason`, `overwrite_source`): a whole-file overwrite needs the exact
  version that was read, and an external writer makes the write stale.
- `tools/files/write.py:111` calls `fs.atomic_write(..., before_replace=lambda: source.check(path))`, a
  compare-before-replace.
- `tools/files/write_lock.py` adds striped in-process locks. `tools/files/batch.py:221-236` re-validates before
  publishing.
- Remote peer: `tools/files/worker.py:198-201` re-checks `_matches(path, expected)` after fsync.

**Tests.**
- `tests/integration/test_tools_file_publication.py::test_other_writers_keep_their_bytes_during_staging[*]` (another
  editor saves between validation and commit; its bytes win and the edit is refused).
- `tests/integration/test_core_tools_handlers.py::test_overwrite_needs_the_current_whole_file`.
- `tests/integration/test_tools_patch_batch.py::test_reverse_lock_order_still_has_only_one_winner`.

**Mutations.**
- `before_replace=lambda: None` in `write.py`: the `[overwrite]` case goes red (`b'mine\n' == b'new\n'`).
- Dropping `or not _matches(path, expected)` in `worker.py:199`: `test_tools_file_publication.py` and
  `test_tools_remote_files.py` both stay green. The remote mid-write check is unproven.

**Status: partial.** Local holds and is proven; the remote peer holds by reading but is unproven.

**Design.** Add the remote twin of the publication test to `test_tools_remote_files.py`: a peer run whose stage hook
rewrites the target. The local test already monkeypatches `os.fsync`; the remote one can use a planted file
the peer sees. Owner: `hermes.tools.files`.

## 53. Turning timed-out commands into background jobs

**main.**
- `tools/terminal_tool.py:1395-1430`: a foreground timeout above `FOREGROUND_MAX_TIMEOUT` starts a tracked background
  process with notify_on_complete instead of a refusal (55d61f16ba: 454 refusals in one run, every one re-sent;
  8581b57f46 keeps the `&`/nohup refusal).
- `terminal_backends/environment.py:552-563` (463292351f): when the user sends a message, the running local Popen is
  adopted as a background job (`yielded_to_background`), so a steer never waits behind a command.
- A command that reaches its deadline is killed (`:564-572`, exit 124 with `hermes_timed_out`).

**Rewrite.**
- `tools/exec/terminal.py:153-163` promotes over-cap requests (`PROMOTED_NOTE`, `:57-66`).
- No yield or adopt path (`grep yield|adopt tools/exec` → nothing).
- At the deadline the command is killed: `terminal.py:226-237` notes `[Command timed out after Ns]` with exit 124.

**Test.** `tests/integration/test_tools_exec_local.py::test_trailing_ampersand_and_over_cap_timeout_run_in_the_background`.
The mutation `elif False:` on the promotion line turns it red (`KeyError: 'notify_on_complete'`).

**Status: partial.** Promotion is proven. Yield-on-steer (main's behaviour) is missing. Neither tree backgrounds at
the deadline.

**Design.**
- `spawn.Child` already runs each command in its own session. Add `Processes.adopt(child, output_so_far)` in
  `hermes.tools.exec.processes`.
- `_foreground` waits on the child with two stop conditions: the turn's `Steer` signal (from `hermes.agent`'s steering
  queue) and, when `terminal.background_on_timeout` is on, the deadline. Either one hands the live child to `adopt`
  and returns `Backgrounded(proc_id, reason=Steered|DeadlineReached)`, a typed result rendered as main's yielded
  note.
- For FileJob backends, run the foreground under the same file protocol, so "stop waiting" never kills the command.
- Proof: an integration test. A 3 s command with a 1 s deadline returns `proc_*`, and a poll shows the exit; a steer
  mid-command returns at once.

## 54. Waiting on a job by id instead of polling in a loop

**main.** `process_manage(action='wait', session_id=...)`. `tools/process_registry_wait_policy.py` (33a25058b2 "stop
re-waiting on a quiet background process; notify on exit instead"; ef0af7131f; 05b51c846c).

**Rewrite.**
- `tools/exec/processes_tool.py:182-210` (`_wait`, clamped to `terminal.process_wait_max`) blocks on the process's
  `Completion` (`processes.py:261-267`) and is interrupted by the turn's cancel.
- `processes_tool.py:251-280` (`_quiet_policy`): after two quiet wait/poll results, notify is switched on and the
  model is told not to wait or poll again (`:30-35`).

**Tests.** `tests/integration/test_tools_exec_local.py::test_background_poll_log_wait_and_one_completion`,
`::test_auto_notify_after_two_quiet_checks`, and
`tests/integration/test_tools_exec_process_value.py::test_a_wait_that_saw_the_end_consumes_the_completion_notice`.

**Mutation.** Replacing the `_quiet_policy` call with `pass` turns `test_auto_notify_after_two_quiet_checks` red.

**Status: holds-and-proven.** One caveat comes from #57: on FileJob backends a job that died without an exit file
never completes, so `wait` and the promised notification never end (probe below).

## 55. Limiting how many background jobs can run at once

**main.** `terminal_backends/process_registry.py:62` sets `MAX_PROCESSES = 64`, but `_prune_if_needed` (`:2119-2142`)
only evicts finished records; running jobs are uncapped. The caps main does have are for other things: delegate
fan-out (`delegation.max_concurrent_children`, `run_agent.py:1242`) and gateway sessions
(`gateway.max_concurrent_sessions`).

**Rewrite.** `tools/exec/processes.py:164-177` (`start`) has no cap. `self._procs` is never pruned: it is only assigned at `:170`, and `close()` (`:288-293`) kills but keeps the entries,
so a long gateway conversation keeps every finished `Proc` with a 200 000-character tail (`KEEP_CHARS`).

**Status: missing** (main has the same gap for running jobs; the unbounded finished-process map is worse than
main).

**Design.** Add a typed `JobLimits(max_running_per_conversation, max_running_per_profile)` in
`hermes.tools.exec.policy`, read once from `terminal.max_background_processes` (a new schema key; the default must
be generous, for example 32, so main's users see no new refusals). `Processes.start` checks it under its lock and
returns a typed `LimitReached(running=[ProcId...])`. The handler renders it with the list and "kill one or wait".
The per-profile count goes through a `FileLock`-guarded counter, which `processes.json` already is. Also prune
consumed, finished `Proc`s past main's 64 retained records (results stay retrievable from `logs/process-results`).
Owner: `hermes.tools.exec`. Proof: a property test. Any interleaving of start, kill and exit never exceeds the
limit, and a refused start runs nothing.

## 56. Telling truncated output from complete output

**main.** `terminal_backends/environment_output.py:355-396` keeps a bounded head and tail window and spills the full
output to `cache/terminal-output/`. `tools/terminal_tool_result.py:200-211` adds `output_total_chars`,
`full_output_path` and `truncation_note`. Background polls carry `output_cut` (`process_registry.py:121-123`).

**Rewrite.**
- `tools/exec/output.py:107-146` puts an inline `[OUTPUT TRUNCATED - N chars omitted out of M total]` notice inside
  the limit and spills the full redacted text.
- `terminal.py:252-258` adds `output_total_chars`, `full_output_path` and `truncation_note`.
- `processes_tool.py:112` adds `output_cut`. `core/background.py:107` carries `Output.truncated`.

**Tests.** `tests/integration/test_core_tools_handlers.py::test_terminal_timeout_and_output_window` (asserts the exact
omitted count and the spill content); `tests/property/test_tools_exec_redaction.py` (spill redaction).

**Gap.** The spill path is a host path. On docker, `read_file(full_output_path)` is routed into the sandbox and
fails: `probes/p_docker.py` prints `READ spill: ... File not found`. The note tells the model to "page it with
read_file instead of re-running the command", so the model has no way to see the rest. From reading main (not probed), it has the same bug: it
spills to `cache/terminal-output` (`environment_output.py:376`), which is not in its mounted `_CACHE_DIRS`
(`credential_files.py:313-342`).

**Status: partial.** Holds and is proven on local; broken on sandboxes (shared with main).

**Design.** Make the spill a typed `Spill(host: Path, sandbox: PurePosixPath | None)`. The `Staging` mount from #51
gives `cache/terminal-output` a sandbox path. Alternatively, for backends without mounts, write the spill inside the
environment (`backend.scratch`) and name that path. The result names the path the file tools can actually open.
Owner: `hermes.tools.exec.output`. Proof: the docker probe as an integration test.

## 57. Telling a lost exit code from exit code 1

**main.**
- `process_registry.py:147` records `completion_reason: exited|killed|lost` (a string); `:1052` and
  `process_registry_output_log.py:133` mark a vanished backend as `lost` with -1.
- The env poller `process_registry_env_log.py:20-82` reads `kill -0 <pid>`. A dead pid with no exit file gives
  `exit:` with no code, which becomes -1, so the job ends. It is still booked as reason `exited`, not `lost`, which
  is main's bug.
- Bugs in main: `terminal_backends/vercel_sandbox.py:121-122` and `managed_modal.py:133` default a missing code to 1.

**Rewrite.** Background state is typed: `core/background.py` has `Finished = Exited | Signalled | Lost`, and
`exit_code(Lost) == -1`. The gaps:
1. `tools/exec/backends/contract.py:121-140` (`FileJob.read`) only reads the exit file and never checks that the pid
   is alive. `probes/p_docker2.py` starts `sleep 600` in the background and runs `docker stop`. Polls at +5 s and +20 s
   say `"status": "running"`. `wait 20` says `process_running: true` and "Hermes has turned on notify_on_complete":
   a notice that can never arrive. It is a regression from main's `kill -0` check.
2. `backends/vercel.py:39` uses `int(getattr(done, "exit_code", 1))` and `backends/modal.py:92` uses
   `int(state.get("returncode", 1))`, so a lost code becomes exit 1. main has the same bug.
3. `backends/docker.py:61-64`: exit 1 with "is not running" (or "No such container") anywhere in the output makes
   docker treat the container as gone, restart it and run the command again. `probes/p_docker2.py`:
   `echo x >> /root/n; echo 'is not running'; exit 1` left 2 lines in `/root/n`. The command ran twice. main shares
   the pattern for persistent containers (`terminal_backends/docker.py:1221-1231`).
4. A paused container (`docker inspect`: `paused running=true`) answers every command with the daemon's "is paused,
   unpause the container before exec" as the command's output, with `exit_code: 1` (`probes/p58_pause.py`). The model
   cannot tell an infrastructure refusal from its own command failing.
5. `backends/ssh.py:64`: any exit 255 becomes `BackendDegraded("SSH connection failed")`, including a command that
   exits 255 itself (read only, not probed). main has no such branch.

The foreground script already prints a unique end marker (`tools/exec/shell.py:36-49`), but the exit code is not
inside it. Nothing uses the marker's absence to mean "the exit status is unknown".

**Test.** `tests/integration/test_tools_exec_local.py::test_foreground_exit_codes_and_the_directory_carries` (local
only). Nothing covers FileJob loss, missing SDK codes or the docker phrase.

**Status: broken.**

**Design.**
- Add `ExitStatus = Exited(code) | Signalled(sig) | Unknown(cause: LostCause)` in `hermes.core.background`, and make
  `spawn.Finished.status: ExitStatus` replace the bare `returncode`.
- The foreground marker carries the code: `printf '\n%s %d %s%s\n' marker "$__hermes_ec" "$(pwd -P)" marker`.
  `shell.split_marker` returns `(ExitStatus, cwd)`. With no marker, the result is `Unknown(NO_END_MARKER)` whatever
  the transport code was.
- SDK backends return `Unknown(NO_CODE)` when the reply lacks one.
- `FileJob.read` does what main does in one exec: `kill -0` plus the exit file. Dead with no file becomes
  `Lost(cause="no_exit_status")`.
- Docker decides "container gone" from `docker inspect -f {{.State.Running}}` (a typed probe) and never from the
  command's own output. A command whose start was confirmed by the marker is never re-run.
- SSH tells transport failure from command exit by the marker's presence.
- Owners: `hermes.tools.exec` (spawn, shell, backends) and `hermes.core.background`.
- Proof: integration tests on docker (`docker stop` gives `Lost` within one poll interval; the phrase command runs
  once) and a property test over `split_marker` (no marker means Unknown).

## 58. Detecting a VM that says "running" but won't answer

**main.**
- `terminal_backends/environment.py:94-108` raises `EnvironmentConnectionError`, which becomes `status: degraded`;
  "the failed backend is never cached, so a later call retries from scratch".
- `terminal_backends/lifecycle.py:395-409` evicts a degraded environment.
- Docker recreates a container removed out of band (`docker.py:1168-1222`, `_recreate_container`). Daytona restarts
  a STOPPED or ARCHIVED sandbox before each command (`daytona.py:139-149`).

**Rewrite.**
- `tools/exec/environment.py:130-150` (`environment`) returns the cached `Environment` whenever `(backend, image)`
  matches and never checks its health. `terminal.py:180-185` turns `BackendDegraded` into a result and leaves the env
  cached.
- `probes/p_docker.py`: after `docker rm -f` of the container, two calls in a row both answer `status: degraded, the
  Docker container ... is gone`. The `retry_hint` says "recovery is automatic once the backend is back". It never
  recovers within the conversation.
- `backends/modal.py:163` creates the sandbox with `timeout=3600`. Read only, not probed (no Modal account): after
  an hour every command would fail with `BackendError` until the conversation closes.
- `backends/daytona.py:47-70` starts a stopped sandbox only at create.
- `backends/contract.py:228-232` (`blocking`): a hung SDK call returns `Finished(124, timed_out=True)`, shown as
  "[Command timed out after Ns]", the same words as a command that timed out. (main also maps it to a timeout,
  `terminal_tool.py:1546-1548`.)
- Since the SPEC audit, sessions get `tool_packages.for_home` (`agent/session.py:245`). It falls back to
  `NoProvisioner` only for a copy with no project file to read extras from (`tools/packages.py:12-15`), so a
  normal install can install the cloud SDKs and reach these backends.

- Partial detection exists for background jobs: `FileJob.read` raises `BackendError` after 3 polls with no reply
  (`contract.py:127-131`), and `Processes.settle` publishes `Lost(backend_gone)` (`processes.py:233-235`). It
  catches an environment that stops answering, but not one that answers with an empty or missing exit file (#57).
- A paused container (`State.Running=true`) is the literal "says running but won't answer" case. `probes/p58_pause.py`:
  each command returns the daemon's error as output with `exit_code: 1`, in 0.0 s. Nothing reports the environment
  as degraded or paused.
- No decision in `contracts/intended/REASONS.md` or `DECISIONS.md` records this divergence from main.

**Test.** None for the stale or dead-environment path.

**Status: broken** (a regression from main's evict-and-retry).

**Design.**
- Add a `Liveness` probe to the `Backend` protocol: `probe(timeout) -> Alive | Asleep | Gone | Unreachable`, using
  `docker inspect`, the SDK's sandbox state, or `ssh -O check`.
- `environment()` probes when the last command failed with a backend error or the env is older than the backend's
  known lifetime (modal 3600 s). `Gone` closes and replaces the env and stamps `Recreated` (#59). `Unreachable`
  returns `BackendDegraded` and drops the env from the cache, as main does.
- SDK timeouts return `Unknown(TRANSPORT_TIMEOUT)` (#57), not a command timeout.
- Owner: `hermes.tools.exec.environment`. Proof: a docker integration test. After `docker rm -f`, the next command
  succeeds in a new container and the result says so.

## 59. Telling the model when its VM went to sleep and woke up

**main.** a49a9d79b3 (ported from lobehub#19329) adds `BaseEnvironment._mark_recreated`
(`terminal_backends/environment.py:667-674`) and `environment_recreated` in the result, with `_ENV_RECREATED_NOTE`
(`tools/terminal_tool_result.py:83-89`): "background processes and any files outside persisted paths ... may be
lost". It is set by docker recreation (`docker.py:1219`) and the Vercel terminal state (`vercel_sandbox.py:396`). Gaps
in main:
- Daytona's restart (`daytona.py:139-144`) is silent.
- The idle reaper suspends sandboxes silently (`lifecycle.py:159-200`, `stop_idle`).

The operator marks this item important for cloud backends.

**Rewrite.**
- No equivalent: `grep recreat|woke|resum tools/exec` finds only snapshot code.
- `probes/p_docker.py`/`p_docker2.py`: after `docker stop`, the next command silently runs `docker start`
  (`docker.py:61-64`) and answers `alive`, with no notice. The background job is still reported running (#57).
- Modal at 3600 s and a Daytona sandbox stopped outside Hermes are not replaced (#58).

**Status: missing** (main is partial).

**Design.** `Environment` keeps a `generation: int` and a `wake: Wake | None`, with
`Wake(kind=Restarted|Recreated|RestoredFromSnapshot, at, lost=[ProcId...], persisted=[paths])`. Wake is set by the
#58 probe or by any backend method that restarts or recreates. Only the next tool result carries it, as a typed
field rendered once ("your environment was restarted at T; processes P1, P2 ended; files outside /workspace may be
gone"). Its `Processes` are settled `Lost(cause="environment_restarted")` in the same step, so polls agree. Owner:
`hermes.tools.exec`. Proof: a docker integration test (`docker stop`, then a command: the result has `wake`; the
background job is `Lost`; the second command has no `wake`).

## 60. Opening localhost in the browser that can actually reach it

**main.**
- `tools/browser_url_policy.py:95-106` (42c076d349, #16136): with a cloud provider configured, a private or loopback
  URL goes to a local Chromium sidecar (`browser.auto_local_for_private_urls`, on by default). "The cloud provider
  never sees private URLs."
- Desktop: 3e9859beca explains in the pane why a remote agent's localhost will not load.
  `apps/desktop/electron/preview-reach.ts` forwards the port over the authenticated SSH connection for SSH remotes.
- Neither tree handles a dev server inside a docker or ssh terminal backend that the host's browser cannot reach.

**Rewrite.**
- `tools/browser/handlers/exec.py:175-187` (`_verdict`) and `session.py:28,176-178` implement the sidecar.
  `tools/browser/urls.py:62-91` sets the floor.
- `apps/desktop/src/browser/page.tsx:89-95` shows only the raw `errorDescription`. There is no remote-loopback
  explanation and no forward (`grep loopback|forward apps/desktop/main/connections/remote.ts` → nothing relevant).

**Tests.** `tests/integration/test_tools_browser_exec.py::test_a_cloud_session_is_created_driven_and_released` (its
line 190 asserts that a private URL goes to the local sidecar, not the vendor) and
`::test_a_cloud_backend_refuses_private_urls_without_the_sidecar`.

**Status: partial.**

**Design.**
- Desktop: port `preview-reach.ts` behind a typed `LoopbackReach` capability on the connection (`ssh` can forward;
  `url` and `cloud` cannot, so explain). The pane calls it for loopback URLs when the backend is remote.
- Agent side: a `ReachableFrom` tag on URLs the terminal reports (a server started in a sandbox is reachable only
  from that sandbox). `browser_navigate` to loopback while the terminal backend is isolated says so plainly, or
  uses the sandbox browser (main's `browser/session_sandbox.py`).
- Owners: `apps/desktop` and `hermes.tools.browser`.

## 61. Not clicking submit twice after a browser timeout

**main.** `tools/browser_use_cli.py:929-935`: on timeout the CLI's process group is killed, but the persistent daemon
may still run the code. The result says "The daemon may still be working; retry with a larger timeout_s ... or split
the work". Raw CDP: a timed-out call gets no warning that it may have landed. No history of a guard.

**Rewrite.** The same words appear at `tools/browser/handlers/exec.py:257-260`. `tools/browser/harness.py:138-148`
kills only the run's tree. `handlers/cdp.py:218` says "CDP call timed out" and nothing more.

**Test.** None.

**Status: missing** (in both trees). The message invites a re-run of a code block whose earlier actions (a click on
submit) may already have happened.

**Design.**
- Give the harness an action journal. Each helper that changes the page (`click`, `fill`, `press`, `submit`,
  `goto`) appends `Begun(n, action, target)` and then `Done(n)` to a per-run journal file before it returns.
- On timeout, `browser_exec` first stops the daemon's in-flight run (or waits a short grace for it to settle). It
  then returns a typed `TimedOut(completed=[...], in_flight=Action | None, page_url)`, rendered as: "these steps
  completed; this one may have happened; check the page (URL, form state) before re-running anything that submits".
- A raw CDP `Input.*` or `Runtime.evaluate` timeout returns `OutcomeUnknown`, never "retry".
- Owner: `hermes.tools.browser`. Proof: an integration test with a local page whose submit handler sleeps past the
  timeout. The result lists the submit as in flight, and a model-driven retry, scripted through the fake provider,
  does not re-submit.

## 62. Skipping missed runs when someone unpauses an agent

**main.** `cron/jobs.py:2175-2218` (`resume_job`, cb8d652b49, #113603): "A recurring job paused across one of its
slots must not lose that slot silently". The stored `next_run_at` stays due, and the due scan's policy
(`cron/missed_runs.py`; `catch_up` on the job, else `cron.catch_up_missed`, default true) gives one catch-up run or a
logged skip, booked as one `missed ×N` row. There is never a burst. `skip_missed_on_resume` (bd356764d2) applies only
to copies made by a transfer.

**Rewrite.** The same policy:
- `tools/scheduling/tool/manage.py:274-292` keeps the stored slot due.
- `cron/policy.py:59-71` (`decide`) runs at most one occurrence and books the rest as `missed ×N`.
- The transfer flag is honoured in `services/backup/routines.py:16`.

`probes/p62_tool.py`: a job paused across 5 hours of `every 30m` slots, resumed through `cronjob_manage resume`, then
one tick. Result: 1 fire, plus `missed ×9 (collapsed into one catch-up run)`. With `catch_up: false` the slots are
skipped (`test_ten_slots_asleep[catch_up False]`).

**Tests.** `tests/integration/test_cron_sleep.py::test_ten_slots_asleep` (collapse, no burst);
`tests/property/test_cron_tool_time.py::test_cron2_a_hand_written_next_run_is_read_in_the_profile_zone` (resume keeps
the slot due). The mutation that re-anchors resume from now turns it red. With the same mutation,
`test_cron_tool_state.py`, `test_cron_tool.py` and `test_cron_sleep.py` stay green.

**Status: partial.** "No burst, none silent" holds and is proven. The literal "skip on unpause" does not hold: by
default a resumed job runs one catch-up at once, which is main's deliberate behaviour that the rewrite copies.

**Design (needs the operator's decision).** Option A, keep main. Option B, make unpause skip by default: give resume
a typed `ResumeMode = KeepMissed | SkipMissed`, default `SkipMissed` for a manual unpause. The tool, CLI and desktop
pass it explicitly, and `SkipMissed` books the elapsed slots `missed ×N (skipped on resume)`. This goes against the
no-silent-loss intent of #113603, so the miss must stay visible in run history. Owners:
`hermes.tools.scheduling` and `hermes.cron.policy`. Add a resume-then-tick integration test either way (the probe
above).

## 63. Keeping yesterday's output out of today's final answer

**main.** Each run gets a fresh session. `context_from: self` (47d7661aa8) injects the previous answer as a fenced,
labelled block (`cron/scheduler_prompt.py:58-62,170-200`); 387e8e1e16 ("inject the previous run's answer, not its
prompt") and c684a9730e (tells the next run when the previous output was refused or unconfirmed). 8a573bb6e7 ("stop
interrupted jobs from delivering their pre-kill output"). Intent: continuity is data the model reads, never text
the harness delivers as today's answer.

**Rewrite.**
- `cron/run.py:76-107` runs `Session.open` per run (`oneshot=True`, `source="cron"`). The delivered text is
  `result.text` only when the turn ended with `EndReason.ANSWER`. Any other ending is a `Failure`, and `deliver()`
  (`run.py:195-217`) sends the failure notice, not the partial text.
- `cron/prompt.py:58-60` renders `context_from` with main's labelled block. The differential test
  `tests/differential/test_cron_prompt_vs_main.py::test_the_message_is_mains` covers the shape.
- Risk, from reading only (not probed): `cron/host.py:209-224` (`recover`, used by redelivery) picks a run's document by mtime within ±1 s of the
  run's start and finish. `run.py:174-182` names documents by the start second. Two runs of one job (a manual run and
  a scheduled one) in the same second share a filename, so one answer can overwrite or stand in for the other.

**Test.** No test runs two consecutive runs and asserts that run 2's delivery and request carry none of run 1's
answer outside the labelled block.

**Status: holds-unproven.**

**Design.** Record the document path on the execution row: `ExecutionLedger.finish(..., document=Path)`, plus a new
nullable column that main ignores. Name documents `<stamp>_<execution-id>.md` (main's reader globs `*.md`, so the
name stays compatible). `recover` reads the row's path, never an mtime window. Test: two runs against the fake
provider, the second failing. The second delivery is the failure notice, and run 2's request has no run 1 text
outside the context block. Owner: `hermes.cron`.

## 64. Retrying delivery without rerunning the task

**main.** `cron/delivery_queue.py:1-8`: "A gateway claims each row at most once. If that gateway dies after
claiming, the outcome is marked unknown and never retried: losing a delivery is safer than duplicating a
possibly-completed send." 15b4c3467a, 3996bf7b3c ("never silently re-run a monitor job"), 0c05be59f7.

**Rewrite.**
- `cron/scheduler.py:358-371` (`_deliver`): `delivery_outcome` moves NULL to `queued` by compare-and-set before the
  send, then to the result. `queued` is never sent again.
- `scheduler.py:452-468` (`redeliver_rows`) sends a finished-but-unsent run from its document (`host.py:209-226`)
  without calling the turn.
- `store/cron` deliveries implement take-once and fence-unknown.
- `gateway/delivery/writes.py:42-43` retries a platform write 3 times, resuming from the failed part.

**Tests.**
- `tests/property/test_cron_failures.py::test_a_finished_run_never_sent_is_sent_once`: two schedulers redeliver the
  same orphans. The turn stub returns empty, so "answer 0" proves the answer came from the document and not from a
  re-run. Mutation: making the `set_delivery` CAS unconditional gives `assert 4 == 2`.
- `tests/integration/test_store_cron.py::test_a_delivery_is_taken_once_and_a_dead_takers_send_is_never_retried`.

**Status: holds-and-proven** (with the mtime-matching risk noted in #63).

## 65. Verifying the file you sent is byte-for-byte the one you checked

**main.** No integrity check on outbound media: `cron/scheduler_delivery_media.py` and the gateway send by path, and
the adapter opens the file when it sends. Hashes exist only for content addressing
(`gateway/session_hosted_attachments.py:183`).

**Rewrite.**
- Verified:
  - desktop attachments record per-block sha256 at upload (`rpc/handlers/attachments.py:100-110`) and re-verify
    every block on resolve (`:73-82`, `rpc/staging.py:42-55`);
  - group-room files are checked whole before any range is released (`rpc/artifact_files.py:251-262`);
  - workspace downloads refuse a file that changed (`:222-241`).
- Not verified: `gateway/delivery/feed.py:311-345` builds `OutFile(str(directive.path))`, and the adapter opens it
  at send time. `lane.write` retries up to 3 times (`writes.py:42`) and re-reads the path on every attempt. Cron
  redelivery sends the path as it is at redelivery time.

**Test.** Room files: `tests/differential/test_gateway_bots_vs_main.py::test_viewer_recovers_file_only_group_post_written_by_main`
(it overwrites the blob, and the download fails with "changed"). For desktop attachments,
`tests/integration/test_rpc_settings.py::test_an_uploaded_attachment_can_be_named_by_a_send` covers upload and
resolve, but no test tampers with a staged attachment. None for gateway media.

**Status: partial.** Desktop holds; gateway outbound media is missing (as in main).

**Design.** Add `Artifact(path, size, sha256)` in `hermes.core.fs`, captured once when a media directive is parsed
(`gateway/inbound/media.directives`) or when `send_message` names a file. The bytes are copied into a
content-addressed `cache/outbound/<sha256>` (owner-only, pruned with deliveries). Every send attempt reads the
snapshot and checks the digest; a mismatch is a typed `ArtifactChanged`, reported in plain words. The delivery
record stores the digest, so a redelivery sends the same bytes or refuses. Owner: `hermes.gateway.delivery`, with
the type in `hermes.core`. Proof: an integration test that overwrites the file between the directive and a forced
retry. The platform stand-in receives the original bytes, or the send is refused.

## 66. Counting cached input tokens only once

**main.** `agent/usage_pricing.py:728-735` (`normalize_usage`): "Anthropic reports uncached input directly; Codex/Chat
totals INCLUDE cached tokens, so the cache buckets are subtracted back out." state.db `input_tokens` is uncached
input only, with cache read and cache write in their own columns.

**Rewrite.** `model/types.py:177-182` `Usage(prompt_tokens, completion_tokens, total_tokens, cache_read_tokens,
reasoning_tokens)`. `prompt_tokens` is inclusive of cache read and write (`model/wire/anthropic.py:831-836`,
`bedrock.py:485-489`, `chat.py:587-594`), and there is no cache-write field, so Anthropic cache writes are folded
into input. Four converters disagree:
- `agent/setup.py:657-661` (`_delta`, the state.db writer) stores `input_tokens = prompt_tokens`, inclusive, which is
  wrong;
- `agent/plugin_hooks.py:98` passes `input = prompt_tokens`, inclusive (from reading: main's hook payload carries
  normalized uncached input);
- `agent/oneshot.py:93` subtracts, matching main;
- `agent/metering.py:319-322` subtracts, matching main.

Consumers then add the cache again: `store/usage.py:17-27` (`Tokens.prompt = input + cache_read + cache_write`),
`services/insights/report.py:45,189` (totals), and `services/insights/pricing.py:169` (input priced at the full rate
plus cache_read at the cache rate).

**Evidence.** `probes/p66_usage.py`, real `hermes -z` against the fake provider with `prompt_tokens=10,
cached_tokens=4`: the rewrite's sessions row is `(input 10, output 5, cache_read 4)`, so reports count 14 for a
10-token prompt. Main's row is `(6, 5, 4)`. Main reading a home the rewrite wrote shows the same inflation (rule 5).

No decision in `REASONS.md` or `DECISIONS.md` records this divergence.

**Test.** None. The wire tests check only `Usage` fields
(`tests/integration/test_model_wires_local.py:155,265,356`).

**Status: broken** (a regression).

**Design.** Parse once at the wire into disjoint buckets:
`Usage(uncached_input, cache_read, cache_write, output, reasoning)`, with `prompt` and `total` as derived properties
only. Each wire shape (Anthropic, Chat/Responses, Gemini, Bedrock) has one constructor that knows whether its
prompt includes the cache. Delete the four ad-hoc converters, so that store, plugin hooks, one-shot report and
metering all read the buckets. Add `cache_write_tokens` to the state.db update. Owner: `hermes.model.types` (the
parse); `hermes.store.sessions` (the write). Proof: a differential test that runs main and the rewrite against the
fake provider with cached and cache-write tokens on both wires and asserts equal state.db counters, plus a property
test that `total == uncached + cache_read + cache_write + output` for every wire.

## 67. Excluding time spent waiting on a human from agent runtime

**main.** `approval/human_wait.py` (#79719): `human_wait_window()` wraps only code that is truly parked on a person
(the CLI approval prompt, the gateway approval poll, the vault code card at `gateway/session_vault_code_card.py:115`).
The concurrent tool-batch deadline (`agent/tool_executor.py:152-170`) subtracts that time, clamped at
`approvals.timeout + 60 s` so a wedged client cannot extend it. `activity_heartbeat` keeps the gateway inactivity
watchdog from killing an agent whose user is still answering. Gaps in main:
- the run budget is wall clock (`agent/chat_completion_helpers.py:670-680`);
- `task_run.duration` and tool latency include waits.

**Rewrite.**
- No human-wait accounting anywhere (`grep human_wait` → nothing).
- The limits that would need it are not built: `cli/commands/tui/__init__.py:80-81` raises
  `NotBuilt("hermes --run-budget")`; `agent.gateway_timeout` is parsed (`core/config/views.py:367`) but nothing
  enforces it; there is no tool-batch deadline.
- `agent/metering.py:484` (tool latency), `:560` (`TaskDuration`) and `:610` (session duration) are all wall clock,
  so an approval wait counts as agent runtime.
- The delegation watchdog does not kill a child parked on approval: an in-tool heartbeat every 30 s
  (`agent/delegation/watch.py:93-99`) keeps its fingerprint moving.

**Status: missing.**

**Design.**
- The approval and questions broker (`hermes.tools.approval`, `hermes.tools.questions`) is the one owner of "parked
  on a person". It records `HumanWait(start, end, kind)` intervals on the turn, through a context manager with main's
  ceiling clamp.
- `hermes.agent.turn` exposes `agent_elapsed() = wall - sum(human waits)`.
- Every limit and metric reads it: the run budget when built, the gateway inactivity timeout when built (a human
  wait is activity), `TaskDuration` and tool latency (report both `wall` and `agent` if telemetry parity with main
  requires the wall number).
- Proof: an integration test with a scripted approval answered after N seconds and a run budget below N. The run
  is not cut, and `agent_elapsed` excludes N.

## 68. Logging a run's completion exactly once

**main.** `cron/executions.py:355` (`finish_execution`) and `cron/jobs.py:2485` (`mark_job_run`). Fix history: 6b0e0a33a9
("stale-run reclaim acts only on the snapshot it judged"), f656543e03 ("a manual run is an extra fire, never the
scheduled one"), 6370134bfe, 15b4c3467a. The process registry publishes an exit once (`process_registry.py:238`).

**Rewrite.**
- Cron: `cron/ledger.py:1-20` defines the row state machine; every arrow is a compare-and-set naming the row id and
  expected status. A reclaimed holder never starts, a `running` row is settled `unknown` and never re-run, and
  `unknown` becomes `completed|failed` only with the same id. Formal model: `formal/cron_occurrence`
  (`OneRunPerOccurrence`, `ReclaimedOwnerNeverRuns`), with OLD configs expected to fail and NEW configs expected to
  pass (`formal/cron_occurrence/expect.tsv`; `formal/INVARIANTS.md:47-48`).
- Background processes: `tools/exec/completion.py:30-40` (`Completion.set_once`) is the single publication; receipt,
  checkpoint and notice hang off it.
- Sessions: `agent/session.py:683-688` ("the first reason wins"); `metering.end` resets itself ("once only").

**Tests.**
- `tests/property/test_cron_occurrence.py::test_two_processes_planning_one_occurrence_run_it_once`, `::test_a_reclaimed_holder_never_starts`.
- `tests/property/test_cron_failures.py::test_manual_crash_has_one_failure_in_the_ledger_job_and_notice`.
- `tests/property/test_tools_exec_completion.py::test_one_completion_with_the_first_outcome`,
  `::test_the_cell_publishes_once_under_racing_writers`.

**Mutation.** Removing the `already published` guard from `set_once` turns `test_one_completion_with_the_first_outcome`
red.

**Status: holds-and-proven.**

---

## Method notes
- Mutation runs: a copy of `src/` and `tests/` in `F-env/mut/` runs with `PYTHONPATH` on the copy, so the tree is
  untouched. Each mutation was reverted after its run.

  | Mutation | Result |
  |---|---|
  | `write.py` `before_replace` | red |
  | `worker.py` `_matches` | green: remote check unproven |
  | `completion.set_once` guard | red |
  | `scheduler._deliver` CAS | red |
  | `terminal.py` promotion | red |
  | `manage._resume_updates` re-anchor | red only in `test_cron_tool_time.py` |
  | `processes_tool` quiet policy | red |

- Docker probes used `hermes-conformance-sshd:1`, which was already local. Each container they created was removed;
  one persistent container (labels profile=default, task=default) was removed by hand after `p_docker2.py`. The
  pause probe used a unique profile. The pre-existing `hermes-03f5cacb` (debian:trixie-slim) was still running at
  the end. Note: `backends/docker.py:129-131` removes any label-matched container with a different image, so
  default-profile probes on a shared host can collide; later probes avoided this.
- Main was run as `python -m hermes_cli.main` under `b.sh`. The `hermes` on `PATH` there is the user's install, not
  the baseline.
- Not done: no TLC run (the result cited is `expect.tsv`); no ssh probe (#57 item 4 is from reading code); the full
  suite was not run.
