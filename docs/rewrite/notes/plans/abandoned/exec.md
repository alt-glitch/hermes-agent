# Plan: `exec` (command execution: terminal backends, terminal/process tools, approvals, browser, computer use, speech)

Worktree `/home/dev/workspaces/_refs/wt/exec`, branch `rw/exec`. Lead: `exec`.
Inputs: survey `notes/arch/tools-backends.md` + `tmp/tools-backends/part-{terminal,approval,media}.md`; bug classes
`bugclasses/tools-skills-terminal.md` (TS01 TS02 TS03 TS11 TS12 TS13 TS14), `cron-time-misc.md` (CRON-12, SPK-2,
PID-1, PROC-1, PROC-2), `profiles-paths.md` (PP-09, PP-12, PP-14).

Base state: contract check on the untouched tree already reports 2 differences (`db/kanban.db.sql` EXTRA,
`home/layout.txt` +`kanban.db`), output in `_refs/tmp/exec/contract-base.txt`. Those two are not mine.

## 0. File boundary (agreed by file list; the `tools` lead owns everything in `tools/` not listed here)

Mine: `terminal_backends/**`, `approval/**`, `browser/**`, `speech/**`, `tools/computer_use/**`, and in `tools/`:
`terminal_tool*.py`, `terminal_hints.py`, `terminal_scope.py`, `tool_backend_helpers.py`, `process_*.py`,
`process_registry*.py`, `environments/**`, `code_execution*.py`, `code_kernel*.py`, `credential_files.py`,
`env_passthrough.py`, `daemon_pool.py`, `interpreter_shutdown.py`, `pty_query_responder.py`, `close_terminal_tool.py`,
`read_terminal_tool.py`, `focus_pane_tool.py`, `read_window_tool.py`, `browser_*.py`, `vision_tools*.py`, `tts_*.py`,
`computer_use_tool.py`, and the approval shims `approval*.py`, `write_approval.py`, `slash_confirm.py`,
`clarify_gateway.py`, `self_repo_guard.py`, `human_input_hooks.py`. Tests: `tests/property/test_exec_*.py`,
`tests/integration/test_exec_*.py`, and the old suites `tests/{approval,terminal_backends,browser,speech,computer_use}`.
Not mine though touched by my bugs: `cron/lifecycle_guard.py` (cron lead; CRON-12 fix lands in my detector and the
cron guard calls it, see U9), `tui_gateway/methods_config_set.py` (`/yolo` one-liner), `gateway/status.py` (PID-1).

## 1. Core types (data first)

Detection (`approval/detection/`):
- `shell.Word(parts)`, `Part(kind ∈ LIT|SQ|DQ|ANSI|PARAM|SUBST|BACKTICK|PROC_IN|PROC_OUT|ARITH, text, script?)`,
  `Redirect(fd, op, target: Word|None, heredoc: Heredoc|None)`, `Heredoc(delim, quoted, body)`,
  `Simple(assigns, words, redirects)`, `Compound(kind, bodies, words, redirects)`, `Pipeline(stages, negated)`,
  `Script(items)`: one linear lexer+recursive-descent parser, depth and size limits as frozen constants.
- `invocations.Invocation(argv: tuple[str,...], redirects, stage_text, peeled_text, depth, stdin: Source|None)`:
  every command bash may run, after static expansion (quote removal, `$'..'`, brace expansion, `$IFS`, tracked
  `X=val` assignments, `${x:-d}`, literal `$(echo|printf ..)`), wrapper peeling from ONE table, and carrier
  re-parse (`sh -c`, `eval`, `env -S`, `su -c`, `watch`, `trap`, `alias`, `script -c`, `parallel :::`, `find -exec`,
  `xargs`, `echo/printf literal | sh`, here-string/heredoc into a shell, `sh <(echo ..)`, `source <(..)`,
  static `base64 -d | sh`).
- `rules.Rule(description, scope ∈ CMD|STAGE|TEXT|MASKED, regex|predicate, triggers)`; tables
  `HARDLINE` (19 + windows) and `DANGEROUS` (138), descriptions byte-identical (they are allowlist keys);
  legacy alias table frozen as a literal dict.
- `analysis.Analysis(hardline: Finding|None, dangerous: tuple[str,...], content_keys, scan_incomplete,
  sudo_stdin, parser_limit)`: `analyze(command)` is pure, LRU-cached, linear in `len(command)`.

Approval (`approval/`):
- `Policy(mode: Mode, yolo: bool, deny_globs, allowlist, unattended: tuple[Unattended,...], presence: Presence,
  session_grants, permanent_grants, guards_skipped: bool)`, `Mode = MANUAL|SMART|OFF`.
- `Decision = Allow(provenance) | Block(floor: Floor, text) | Ask(findings, one_shot) | Deny(reason)`.
- `decide(analysis, policy) -> Decision`: pure; the fixed order is floors (hardline, runtime self-delete, sudo -S,
  `approvals.deny`, unreadable policy, parser limit) → container skip → yolo/off (refused when the scan is
  incomplete) → allowlist (non-compound) → unattended policy → session/permanent grants → `Ask` (smart guardian,
  then a person, done by the gate's I/O shell).
- `Prompt` with `Outcome = APPROVED(scope) | DENIED_BY_USER | WITHDRAWN(cause) | TIMED_OUT` and one condition
  variable; every waiter (followers included) awaits `prompt.outcome()` (TS03).

Terminal:
- `BackendSpec(name, module, cls, is_container, default_cwd, image_key, check)`; ONE table `BACKENDS` replaces
  `_ENV_BUILDERS`, `_BACKEND_SPECS`, `_CONTAINER_BACKENDS`, `_IMAGE_KEY_BY_BACKEND`, `_DEFAULT_CWD_BY_BACKEND`.
- `Backend` Protocol (`run(cmd, login, timeout, stdin) -> ProcessHandle`, `cleanup()`, capability fields).
- `TerminalPolicy` frozen, parsed once per call from scope/env (replaces `_get_env_config` + `_tenv` sprinkles).
- `ChildEnv`: allowlist builder (PATH, locale, HOME, TERM, explicit grants) for every spawn (TS12).
- `ProcessId(pid, start_time)` (from `hermes_core.proc` once merged; a local stand-in with the same fields until
  then); `ProcessSession.state ∈ RUNNING|FINISHING|PUBLISHED|CONSUMED` with one compare-and-set (TS14/PROC-1).

## 2. Modules and line budgets (approval + detection are the first rewrite)

| module | job | budget | replaces |
|---|---|---|---|
| `approval/detection/shell.py` | lexer + parser → AST | 600 | parser_budget, shell_tokens, quoted_newlines, ansi_c, shell_heredoc, grep_spans parts |
| `approval/detection/invocations.py` | expansion, wrapper table, carriers | 600 | wrappers, env_split, pipe_launchers, fetch_exec parts, quoted_args, home_fold parts |
| `approval/detection/rules.py` | rule tables, triggers, alias literal table | 900 | patterns.py tables, windows_hardline, wmic, git_options, config_set, hermes_store |
| `approval/detection/analysis.py` | `analyze()`, facade entry points | 300 | patterns.py entry points, sudo_stdin, deny_projection |
| kept as is (re-pointed at the new parser) | applescript, remote_vcs, self_repo_guard (Windows), variation_selectors | ~900 | |
| `approval/decide.py` | `Policy`, `Decision`, `decide()` | 250 | `_command_guards`, `_floor_verdict`, `_run_approval_gate` ordering |
| `approval/gate.py` | I/O shell: gather policy, ask, persist; public names kept | ≤900 | gate.py 1634 |
Detection target ≈ 3,300 (from 5,791); approval core target ≈ 3,500 (from 5,009).

## 3. Units of work (ordered; each checked before the next)

### Status after the crash (resumed run; commits on `rw/exec`)

Done before the crash (committed by the earlier run, not ticked then):
- 932561775e SPK-2 one reasoning cleaner (U7 part); d788c09889 SPK-2 pairwise test.
- ed36a693eb terminal tool end to end on local and docker (integration).
- 671883d807 browser/vision settings per sweep/call, not at import (U7 part).
- d5839b9290 media helper children credential-free (U5/U7 part).
- dc61435223 one backend table `terminal_backends/backends.py`, env cache below the tool (U4 part).
- aafa711b2d managed Modal + SDK backends keep cwd/env/passthrough (U4 part).
Resumed run:
- c13f164084 merged `rewrite/first-principles` (contract check fix). No golden conflicts.
- 7a536c3b27 SPK-1 one OpenAI audio endpoint (`speech/openai_audio.py`); property test, mutation
  (streaming to the managed proxy) caught.
- 799b76696b TS12 terminal child env: SDK-implicit names blocked, `call_secrets()` fails closed;
  property test, two mutations caught; 942 old backend tests same as base.
- [x] U6 ad7a19bb15 process registry package (identity/session/spawn/stdin/store/notify/registry) on
  ProcessId; lineage read fails closed; TS13/TS14/PROC-2 properties, 3 mutations caught (completion,
  teardown, pty_eof via `_refs/tmp/exec/bin/break_u6.sh`); conformance harness moved to tests/ (its 11
  suites collect again: 26 fail vs 27 on the clean tree, all pre-existing from dc61435223's hosted changes).
  Outside paths: `agent/subagents/child_run.py` (import of the deleted `process_registry_results`, was
  silently swallowed by `_quiet`), `tools/AGENTS.md` (teardown path), docstring in `terminal_backends/device.py`.
  LOC after: myloc 63,938 (terminal_backends 18,649). Source shrink ~600; tests ~-6k.
- [x] U2 part bcea6d25fc: process `--yolo` read once on first use (`approval.gate.process_yolo()`), set by
  the sessionless TUI `/yolo` (`set_process_yolo`); no allowlist load at gate import; approvals.mode fallback
  documented (readable config always has the schema default; "manual" only for an unreadable one — kept,
  it is the fail-closed choice). Integration test drives `config.set key=yolo` over real RPC; mutation
  (handler not calling set_process_yolo) caught. Outside paths: tui_gateway/{methods_config_set,server}.py,
  gateway/hosted_room_execution_policy.py, hermes_cli/{approvals_test,cli_session_mixin,main}.py,
  agent/agent_init.py; 41 old test files renamed `_YOLO_MODE_FROZEN` -> `_process_yolo` (sed).
- 172c9952ec old suites re-pointed at the registry's new seams (5 files).
- Known: old unit suites in gateway/, tui_gateway/, tools/ that poke removed process-registry internals
  (`_completion_consumed`, `mark_exited`, `FINISHED_TTL_SECONDS`, `_prune_uncollected_detached`, ...) fail
  (cmp run: 287 failures only in the new tree, many order-dependent; see `_refs/tmp/exec/pr-{clean,new}.txt`).
  Prompt surface: rendered tools/prompts identical clean vs new; the committed snapshot differs only by
  this host's WSL lines (pre-existing, environmental).
- [ ] U1 + U9 detection: WIP moved (copied, then removed from wt/exec) to worktree `_refs/tmp/exec/wt-detect`
  branch `rw/exec-detect`; a child finishes it there (facade names, re-point floors/deny/self_repo/remote_vcs/
  sudo, delete old modules, differential 0 lost, TS01/TS02/CRON-12 properties). Merge `rw/exec-detect` when done.
- [ ] media structure (browser + computer_use + browser/vision tools): child in `_refs/tmp/exec/wt-media`
  branch `rw/exec-media`. Merge when done.
- [ ] tests that import the deleted `terminal_backends/conformance.py` (11 files, broken since dc61435223):
  move the harness to `tests/terminal_backends/conformance.py` and re-point.

Scratch: `_refs/tmp/exec/base` (detached, HEAD + overlays), `_refs/tmp/exec/clean` (detached clean HEAD for
before/after runs), `_refs/tmp/exec/bin/{bt,tree-run,cmp_runs.sh,myloc}`.
LOC (myloc, my paths incl. generated shims the tools lead deletes): baseline 65,256; before resume 65,507.

- [x] U0 plan, boundary, base contract run (this file).
- [ ] U1 detection rewrite: parser, invocations, rules, analysis; old `approval/detection/*` deleted where
      replaced; facade names kept (`detect_hardline_command`, `detect_dangerous_command`, `detect_content_rule_keys`,
      `hardline_scan_incomplete`, `_check_sudo_stdin_guard`, `DANGEROUS_PATTERNS`, `_approval_key_aliases`,
      `_command_detection_variants`, `SMART_MANUAL_ONLY_DESCRIPTIONS`). Check: differential harness
      (`tests/property/_exec_corpus/` + `scripts`-less runner under `_refs/tmp/exec/diff/`) shows no command the old
      flags that the new misses (hardline→hardline, dangerous→flagged); TS01/TS02 properties pass; the det2 grammar
      misses for the floor are all caught.
- [ ] U2 `decide()` + `Decision`; gate rewired; imports lazy (no config read, no hermes_cli import at import);
      `HERMES_YOLO_MODE` read through `approval.yolo.process_yolo()` (set at entry, settable by the sessionless TUI
      `/yolo`); `approvals.mode` fallback = schema default `smart`. Check: import time and first-call latency
      measured; `hermes approvals test` uses `decide()` so it includes the runtime self-delete floor.
- [ ] U3 approval prompt state machine (`Prompt`, `Outcome`), TS03 RuleBasedStateMachine.
- [ ] U4 backends (subagent): one table + Protocol; managed Modal through the shared wrapper (env + `cd` persist);
      `env_passthrough` reaches modal/daytona/vercel; `TerminalPolicy`; shims and test-only `conformance.py`
      removed; integration tests on local and docker.
- [ ] U5 child env allowlist (TS12) for terminal, execute_code, browser, voice, computer_use children.
- [ ] U6 process registry (subagent): package with session/spawn/store/notify modules; `ProcessId` spawn/kill
      (TS13, real-process RuleBasedStateMachine); completion set-once (TS14/PROC-1); PTY EOF from the kernel's
      termios, VREPRINT row (PROC-2); `process_manage wait` cap through the scope-aware reader.
- [ ] U7 media (subagent): SPK-2 one spoken-text cleaner built from `THINK_TAG_NAMES`; browser inactivity and
      vision timeouts read per call/sweep (no import-time config); shims in `tools/` for browser/tts deleted;
      computer_use `_child_env` fails closed.
- [ ] U8 PP-14 `terminal.cwd` parsed once into `Placeholder | Absolute` and used by the terminal and file-tool
      resolvers in my paths; PP-09/PP-12 translators in `terminal_backends/local.py` (`_windows_to_msys_path`)
      refuse drive-relative and long-path forms.
- [ ] U9 CRON-12: gateway-lifecycle detection over the new invocation stream (variable indirection, `$(..)`,
      static base64 pipe resolved); exposed as `approval.detection.invokes_gateway_lifecycle()`; `cron/lifecycle_guard`
      calls it (one-line outside change, or handed to the cron lead).
- [ ] U10 subtraction pass: comment archaeology, dead flags, shims, `hosted_scope` decision, `tools/approval*.py`
      shim files (names stay reachable through `hermes_agent/compat/moves.py`).
- [ ] U11 measurements (5 alternating runs both trees): `import approval.gate`, first `check_all_command_guards`,
      one local `terminal` call; LOC rows; contract check; report.

## 4. Contracts and how each is tested

- `terminal`/`process_manage` schemas and result shapes: contract `contracts/turns/terminal/*` + integration test
  that drives the tool handler against a temp `HERMES_HOME` on local (and docker when the daemon answers).
- `terminal.*` keys and `TERMINAL_*` mapping: integration test sets config → observes cwd/timeout/env behaviour.
- Approval: pattern descriptions byte-identical (property: every old description is still a rule description, and
  the frozen alias table equals the old derived one); floors before yolo (property over generated policies);
  session vs permanent grants (TS03 machine); `hermes approvals test` exit codes 0/1/2/3 (integration, real CLI).
- Background tracking/kill/timeout/truncation: integration tests with real subprocesses.
- Voice/TTS/STT/wake config and browser/computer-use tool schemas: contract snapshots unchanged.

## 5. Bug classes encoded (tests/property/test_exec_*.py)

TS01 floor grammar (wrappers, case/if/for/function, quoting, substitution, pipes, brace expansion, `env -S`) + FP
mirror for the floor; TS02 linear-time bound; TS03 prompt outcome machine; TS11 cap-after-redact for terminal output;
TS12 child env ∩ consumed credentials = ∅; TS13 tree teardown with ProcessId; TS14/PROC-1 completion once;
PROC-2 PTY EOF (Linux, real pty); SPK-2 think tags; CRON-12 lifecycle bypass grammar; PP-14 cwd placeholder;
PID-1 comparator agreement for the comparator in my paths.

## 6. Decisions

- D1 Superset first. The new detector applies the same rule tables to (a) the normalized whole text (the old
  primary variant; keeps comment/prose matches the old made) and (b) every parser-derived invocation, instead of
  the old variant fan-out. Anything the old flags and the new misses is a bug in the new one.
- D2 "Unknown command word is dangerous" (TS01 design note) is NOT adopted: `$CC`, `"$@"`, `$EDITOR` are common
  and the old never prompted on them; tracked assignments resolve the bypass cases instead.
- D3 Rules carry literal trigger substrings; a rule's regex is compiled and run only when a trigger is present.
  That keeps the first guard call cheap and the scan O(n · rules).
- D4 `hermes_core.proc` is not merged yet; spawn/kill code uses a local `ProcessId` with the kernel's field names
  and moves to the kernel import when it lands.

## Facade kept for other subsystems

(names imported today by gateway/, tui_gateway/, hermes_cli/, acp_adapter/, cron/, agent/, plugins; listed as they
are confirmed while rewriting) `approval.gate.*` gateway queue API, `approval.context` session-key helpers,
`approval.yolo.*`, `approval.clarify_gateway.*`, `approval.slash_confirm.*`, `approval.write_approval`,
`approval.threat_patterns.*`, `approval.detection.shell_heredoc.strip_inert_heredoc_bodies`, `tools.approval:*`
plugin API names.

## Outside my paths

(filled in as changes land)

## Misaligned behavior fixed

(filled in as fixes land)
