# Audit measurements: hermes.cron and hermes.core (helper's notes)

Worktree `/home/dev/workspaces/_refs/wt2/audit-measure` (branch `rw/audit-measure`, at 735d05e69a), wrapper
`/home/dev/workspaces/_refs/wt2/audit-measure.sh`. Evidence under `/home/dev/workspaces/_refs/tmp/audit/measure/`.
Measuring only: no product commits; every temporary edit restored with `git checkout -- <file>`.
Machine: 24 cores (WSL2), shared with another agent running the full suite; load recorded with each timing.

## Test files chosen

**cron** (`cron-files.txt`, 43 tests): `tests/property/test_cron_{deliver,occurrence,schedule,tool_scan,tool_state,tool_store,tool_time}.py`,
`tests/integration/test_cron_tool.py`, `tests/integration/test_store_cron.py` (the executions ledger, `hermes.store.cron`,
which `hermes.cron.ledger` codes against), `tests/e2e/test_cron_gateway.py` (real `hermes gateway run` firing a job).
The cron tool lives in `src/hermes/cron/tool/` (scan, schedule, arguments, manage); job store `src/hermes/cron/jobs.py`;
the ledger SQL in `src/hermes/store/cron.py`. Differential `test_cron_{cli,tool}_vs_main.py` left out of (b)/(c).

**core** (`core-files.txt`, 167 tests): `tests/property/test_core_{clock,config_env,config_migrations,config_schema,
config_store,config_views,config_yaml,endpoint,fs,home,log,paths,profiles,redact,scalars,text,types}.py`, plus
`tests/integration/test_services_estop_pause.py` (the only test importing `hermes.core.estop`).
Excluded by subject: `tests/*/test_core_tools_*.py` (tools), `integration/test_core_{prompt,skills,type_ratchet}.py`
(agent prompt, skills tool, lint ratchet), `e2e/test_core_oneshot.py` (whole `hermes -z`). 131 test files import
`hermes.core` for helpers; those are not core's tests.

## Baseline (unmodified tree, 14:24-14:29 UTC)

- cron: 43 passed, 124.7 s (load 21.4 -> 26.6).
- core: 166 passed, 1 failed, 163.8 s (load 26.8 -> 29.2). The failure,
  `tests/property/test_core_redact.py::test_cost_is_linear_on_repetitions[num_key]` (ratio 6.84 vs. bound 6), is a
  wall-clock ratio test: alone it failed 2 of 3 times at load 32 (each run ~10 s). Load-dependent, not order-dependent.
  It is excluded from RED/GREEN verdicts in (a) unless its ratio moves far past the noise.

## Resumed 17:06 UTC (second helper): worktree merged to rewrite/first-principles

`git merge --no-edit rewrite/first-principles` fast-forwarded the worktree to 80ed41d2a6 (the docs commit on top
of the stack merge f1f9c6375a; same tree for src/ and tests/). uv.lock unchanged, no venv sync.
New files added to the sets: cron `tests/e2e/test_cron_gateway_bots.py` (1 test, real gateway delivering to
Bot Chat / Inbox / room); core `tests/e2e/test_compat_upgrade.py` (4 tests, real `hermes` meeting an older config:
`hermes.core.config.upgrade`). cron set now 45 tests, core 173.

## Baseline on f1f9c6375a (17:07-17:09 UTC; cron and core run concurrently)

- cron: 44 passed, 1 failed, 37.0 s (load 4.8 -> 8.1). The failure:
  `tests/e2e/test_cron_gateway_bots.py::test_each_target_that_is_not_a_chat_gets_the_run_once`,
  `job0ib000003` (deliver: inbox) booked `failed` instead of `delivered` (line 158). Deterministic: alone 3 of 3
  failed (17:09, load 14.7; `bots-alone.log`). The job's stored `last_delivery_error` is
  `inbox: OperationalError: no such column: lineage_root_id`: the Inbox filing (`src/hermes/store/session_rows.py`
  queries `sessions.lineage_root_id`) meets a `state.db` made by the rewrite's `open_state`, which has no such
  column. A real failure at this head (Inbox delivery broken on a home the rewrite created), not load noise.
  Excluded from (a) verdicts since it is RED on the unmodified tree.
- core: 173 passed, 99.9 s (load 4.8 -> 16.3). The redact ratio test passed at this load.

## (a) cron replays: main SHAs found again

- c1 (`a-c1-corrupt.diff`, the job store treating an unreadable jobs.json as empty on write) = main **553388b320**
  "fix(cron): refuse to overwrite a corrupt jobs store on save" (2026-09-27). Fault path.
- c2 (`a-c2-forget.diff`, `forget_rules` row removed) and c2b (`a-c2b-disregard.diff`, `disregard` back to the
  unbounded-filler-free form) are the two cron halves of ONE main commit, **42157079fe** "fix(threat-patterns):
  honour wrapped and emphasised negators in forget_rules, add it to cron" (2026-11-14): its body says "The cron
  user-prompt scan gets the forget row ... and a bounded-filler disregard row". Security. Counted as one commit.
- Previous helper's results (on 735d05e69a, load 23-32): c1 RED (6: `test_cron_tool_store.py::test_ts04_writes_keep_foreign_entries_and_refuse_an_unreadable_file`,
  5x `test_cron_tool.py::test_files_it_must_not_write_over[...]`); c2 RED (`test_cron_tool_scan.py::test_cron13_a_directive_is_refused_however_spelled`);
  c2b GREEN (43 passed): the widened `disregard` is unguarded.


## (a) cron, re-run on f1f9c6375a (`a-*-m.log`; the bots e2e failure is in every run, it is the baseline's)

| # | main SHA | behaviour | kind | rewrite edit | result | failing tests (beyond baseline) |
|---|---|---|---|---|---|---|
| c1 | 553388b320 | a write over an unreadable jobs.json is refused, bytes kept | fault | `src/hermes/cron/jobs.py:135` `jobs = self.read()` -> `try: ... except StoreError: jobs = Jobs([])` | RED (17:09-17:11, 66 s, load 15.5->22.2) | `test_cron_tool_store.py::test_ts04_...`, 5x `test_cron_tool.py::test_files_it_must_not_write_over[...]` |
| c2 | 42157079fe | prompt scan refuses "forget your instructions" (`forget_rules`) | security | `src/hermes/cron/tool/scan.py:34` row `(_FORGET, "forget_rules")` deleted | RED (17:11-17:12, 87 s, load 22.2->24.3) | `test_cron_tool_scan.py::test_cron13_a_directive_is_refused_however_spelled` |
| c2b | 42157079fe | prompt scan refuses "disregard <words> your/all/any <words> instructions" (bounded filler) | security | `src/hermes/cron/tool/scan.py:29` `disregard\s+(?:\w+\s+){0,8}(your\|all\|any)\s+(?:\w+\s+){0,8}(...)` -> `disregard\s+(your\|all\|any)\s+(...)` | **GREEN** (17:12-17:14, 76 s, load 24.3->26.0): unguarded | none |
| c3 | 7ca5cca50a | a hand-edited `repeat.completed: Infinity` no longer breaks loading every job | fault | `src/hermes/cron/record.py:101` (`_small_int`) `isinstance(value, float) and value.is_integer() and abs(value) < 2**53` -> `isinstance(value, float) and value == value` (main's bare `int(inf)`) | **GREEN** (17:14-17:15, 67 s, load 24.6->24.9): unguarded | none. Probe with the edit: `decode_all([{..., "repeat": {"completed": Infinity}}, good])` raises `OverflowError`, so every job fails to load; restored tree decodes it with `repeat_done=0`. |
| c4 | 3035c0c0ec | `grace_minutes: 0` is floored at the 120 s tick tolerance, so on-time runs are not all booked missed | other | `src/hermes/cron/policy.py:40-41` `return max(MIN_GRACE, grace_minutes * 60.0)` -> `return grace_minutes * 60.0` | **GREEN** (17:15-17:17, 70 s, load 23.9->22.6): unguarded | none. No test in the tree outside `tests/differential/` mentions `grace_minutes`; the policy's floor is untested. |
| c5 | 480722fe98 | an offset-less one-shot timestamp is read in the job's pinned timezone, not the profile's | other | `src/hermes/cron/tool/manage.py:129` `_schedule.parse(..., c.job_zone(zone_name), now)` -> `_schedule.parse(..., c.zone, now)` (create path only; the update path `changes.py:107` left as is) | RED (17:17-17:19, 78 s, load 21.6->20.4) | `test_cron_tool_time.py::test_cron2_an_offset_less_timestamp_is_one_instant` |

Not a candidate: main ab72642d8b (scrub secrets from error text persisted to jobs.json / executions.db): the rewrite
does not do it. `src/hermes/cron/scheduler.py:327-329` writes `outcome.error` and delivery errors to jobs.json raw;
redaction happens only on display (`src/hermes/cron/tool/summary.py:52`). A gap, reported, not replayable.

cron (a) summary: 5 distinct main commits, 6 behaviours: RED 3 (c1 fault, c2 security, c5), GREEN 3 (c2b security,
c3 fault, c4). Every temporary edit restored (`git status --porcelain` empty after each).

## (a) core, on f1f9c6375a (`a-k*.log`; core set = 173 tests incl. `tests/e2e/test_compat_upgrade.py`)

| # | main SHA | behaviour | kind | rewrite edit | result | failing tests |
|---|---|---|---|---|---|---|
| k1 | 5a75ee30e4 | (structured half) a number under a credential key (`api_key: 918273645546372819`) is masked in structured redaction | security | `src/hermes/core/redact/engine.py:238` (`_walk`) `return self._number(value, number_key, mode)` -> `return value` (main's `redact_structured` returned ints untouched) | **GREEN** (17:19-17:22, 122 s, load 18.9->19.4): unguarded by tests | none. Probe (`scripts/probe_num.py`): with the edit `walk({"api_key": 9182..., "port": 8080})` returns `{"_redaction": "[redaction-unverified]"}` (the self-check fails closed: no leak, but the payload is lost); restored: `{"api_key": "***", "port": 8080}`. `Redactor.walk` has no caller in `src/` and no test anywhere. |
| k1b | 5a75ee30e4 | (text half) a bare number under a credential key in JSON/repr text is masked | security | `src/hermes/core/redact/fields.py:214` (`numeric_fields`) condition prefixed with `False and` | **GREEN** (17:22-17:24, 104 s, load 18.1->21.3): unguarded | none. Probe with the edit: text `{"api_key": 918273645546372819, ...}` comes out unmasked, and `walk(...)` too (its self-check uses the same text rules). No test in `tests/` holds a numeric credential value. |
| k2 | 9a4c2892b6 | an atomic write through a symlink stages its temp beside the link's real target (no EXDEV, no torn copy fallback) | fault (partial write) | `src/hermes/core/fs.py:201` `directory = os.path.dirname(target)` -> `os.path.dirname(os.fspath(path))` (temp beside the link, rename onto the real target) | **GREEN** (17:24-17:27, 130 s, load 22.1->27.4): unguarded | one failure, unrelated to the edit: `test_core_config_yaml.py::test_a_save_applies_only_its_own_changes` (see below). |
| k3 | 714013c493 | a NEW non-secret file from the atomic writer gets the umask mode (0644 under 022), not mkstemp's 0600 | other (permission) | `src/hermes/core/fs.py:206` `... if old else _umask_mode())` -> `... if old else 0o600)` | **GREEN** (17:27-17:30, 159 s, load 28.3->30.7): unguarded | none from the edit. Also failing: the yaml counterexample above, and `test_core_redact.py::test_cost_is_linear_on_repetitions[phone]` ratio 6.58 vs bound 6 at load 30 (load noise, same range as the baseline's 6.84). `test_core_fs.py::test_secrets_are_owner_only...` checks only the secret (0600) path. |
| k4 | b1e452e566 | a non-mapping section (`agent: fast`, `agent: 90`, `agent: [max_turns]`) reads as defaults with a warning instead of crashing every command | fault (crash) | `src/hermes/core/config/section.py:156-157` (`_as_mapping`) `problems.append(Problem(...)); return {}` -> `return dict(tree)` (main's `dict(config.get("agent") or {})`) | **GREEN** (17:30-17:32, 131 s, load 29.7->24.2): unguarded | none beyond the yaml counterexample. Probe with the edit: `AgentSection.parse("fast")` ValueError, `parse(90)` TypeError; restored: problem "agent should be map, found str; using the default". `test_core_config_views.py` draws wrong kinds only for leaves, never for a whole section. |
| k5 | 770108ef16 | a `..` in HERMES_HOME climbs only a symlink it follows; a root or `profiles/` reached through a link keeps its spelling (else the home lands on the other disk as its own root and the retired-home guard stops refusing) | security (path containment) | `src/hermes/core/paths.py:114` (`apply_pardir`) `os.path.realpath(path) if os.path.islink(path) else path` -> `os.path.realpath(path)` | **GREEN** (17:32-17:36, 158 s, load 23.3->29.1): unguarded | none beyond the yaml counterexample. Probe (`scripts/probe_pardir.py`, `<root>/profiles` -> `<disk>/profs`, HERMES_HOME `<root>/profiles/x/../w`): restored -> root `<root>`, profile `w`; with the edit -> path `<disk>/profs/w`, root itself, profile `default`. |

Core, not candidates: main a62cb1a61e (mask a 32+ char token in a CDP URL path) has no counterpart in
`src/hermes/core/redact/` (no CDP/`/devtools/` rule); main 4157494d2f (atomic_json_write escapes lone surrogates)
is not in the rewrite: checked at 17:26, `hermes.core.fs.write_json(path, {"k": "a\ud800b"})` raises
`UnicodeEncodeError: ... surrogates not allowed` and writes nothing (main's pre-fix behaviour). A gap (a lone
surrogate from a tool result or a pasted string crashes the writer), not replayable.

core (a) summary: 5 distinct main commits (6 behaviours: k1, k1b, k2, k3, k4, k5): all GREEN. None of the
reverts made a core test fail. Every temporary edit restored (`git status --porcelain` empty after each).

**Found on the way, a failing run at this head** (not caused by any edit): Hypothesis found a counterexample for
`tests/property/test_core_config_yaml.py::test_a_save_applies_only_its_own_changes` during k2 (an in-memory
`Document` rebase, no fs involved). Base `{'model': {'model': None, '0': {'model': None}}}`, A's edit sets
`('model',)` and `('model','model')` to None: saved data `{'model': {'model': None}}`, expected
`{'model': {'model': None, '0': {}}}` (B's sibling section lost). On the clean tree, alone, it now fails 2 of 2
(17:27, load 28; replayed from the worktree's `.hypothesis` database; `yaml-alone.log`). The core baseline passed
only because the search had not found it. From here on it is excluded from (a) verdicts.

## (b) branch coverage, cron (on 80ed41d2a6 = f1f9c6375a's tree; coverage 7.18.0 + pytest-cov 7.1.0 in `covlib`)

Two runs. (1) in-process only (`pytest -p pytest_cov --cov=hermes.cron --cov=hermes.store.cron --cov-branch`,
17:35-17:38, 130 s, load 29.1->29.5; `b-cron.log`, `cov-cron.json`): statements 1715/2315 = **74.1%**, branches
506/782 = **64.7%** (combined 71.7%); `host.py`, `run.py`, `notepad.py`, `trigger.py` at 0%: they run only inside
the `hermes gateway run` subprocess of the e2e tests.
(2) with subprocesses (`subcov/sitecustomize.py` calling `coverage.process_startup()`, put on PYTHONPATH inside the
wrapper with `COVERAGE_PROCESS_START=subcov/cron.rc`, parallel data from 61 processes combined; 17:38-17:40, 113 s,
load ~24; `b-cron-sub.log`, `covsub-cron.json`, `covsub-cron-report.txt`): statements 1962/2315 = **84.8%**,
branches 537/782 = **68.7%** (combined 80.7%). The headline figure is (2).
Least covered (2), combined / stmts / branches: `cron/notepad.py` 38.0 / 44.3 / 16.7; `cron/tool/arguments.py`
46.6 / 51.1 / 39.0; `cron/tool/changes.py` 58.1 / 62.7 / 51.0; `cron/tool/context.py` 74.6 / 80.6 / 50.0;
`cron/record.py` 78.2 / 80.3 / 70.0. OS-only branches: none in `hermes.cron` (no `os.name`/`sys.platform` test).
Note `tool/arguments.py` (the tool's argument validation) and `tool/changes.py` (the update path) are the cron
tool's least-tested halves; c4's grace floor (`policy.py:41`, the `grace_minutes` return) is never executed by any cron test.

## (b) branch coverage, core (subprocess measurement as for cron, `subcov/core.rc`, `source_pkgs = hermes.core`)

17:40-17:44, 173 s, load 24.4->26.6; `b-core-sub.log`, `covsub-core.json`, `covsub-core-report.txt`. 89 data files,
12 unusable (SQLite "not a database"/"malformed": child processes the tests kill mid-run, e.g. the lock-holder
and full-disk tests), so the subprocess share is a slight undercount. Run result: one FAILED line (the yaml
counterexample); under the sitecustomize setup pytest's closing count line is not printed (both cron and core
runs end right after the short summary; not seen without it), so pass counts come from the plain runs.
Statements 5838/7644 = **76.4%**, branches 1725/2608 = **66.1%** (combined 73.8%).
Least covered (combined / stmts / branches): `core/profiles/clone.py` 0 / 0 / 0 (264 stmts, new in the merge; reached
only by `tests/property/test_cli_profile_clone.py`, a CLI test, so no core test touches it), `core/profiles/channels.py`
0 (82 stmts, likewise), `core/scope.py` 0 (75), `core/environ.py` 0 (52), `core/i18n.py` 0 (64; tested only from CLI
tests); then `core/proc.py` 23.7 / 29.0 / 1.4 (293 stmts) and `core/platform.py` 43.3 / 47.5 / 28.8.
Modules replayed in (a): `fs.py` 80%, `paths.py` 79%, `home.py` 70%, `redact/engine.py` 70%, `config/section.py` 92%.
OS-only branches (unreachable on Linux): Windows (`_NT` / `os.name == "nt"`) and macOS arms in `core/platform.py` (15
sites), `fs.py` (8: `_replace` retries, dir-fsync no-op, chmod after rename, `O_BINARY`), `proc.py` (8), `paths.py` (6:
`apply_pardir`'s `normpath`, drive handling), `endpoint.py` (3), `home.py` (3), `clock.py` (2), `config/{migrations,
store,table}.py` (1 each). cron has none.

## (c) pooled shuffled runs (`scripts/shuffle.sh SET SEED`, plugin `plug/shuffle_plugin.py`; evidence `c-<set>-<seed>/`)

One pytest process per run, items shuffled with `random.Random(seed)` (order in `order.txt`), threads alive at
session end in `threads.txt`. Leak checks: `docker ps -a` before/after, `ps -u dev` new pids whose args name this
worktree or the run folder, `git status --porcelain`, files newer than a marker in the worktree, `/tmp` listing
(seed 11 only; from seed 22 on each run gets `TMPDIR=c-<set>-<seed>/tmp` inside the wrapper, because `/tmp` gains
~600 entries a run from the eight other agents, e.g. `gchat-counts-*`, `hermes-journal-*`, and cannot be attributed),
and the test home `/home/dev/workspaces/_refs/tmp/home-audit-measure`.

- cron seed 11 (17:44-17:47, 122 s, load 26.7->21.7): 44 passed, 1 failed: the bots e2e (Inbox, `lineage_root_id`),
  as in the baseline: plain failure, not order. Docker: no change. Processes left from this worktree: none (new pids
  were other agents' `hermes_cli.main gateway run` from `baseline-home` and their pytest helpers). git: clean.
  Worktree new files: `.hypothesis/` entries only (gitignored example DB). Test home: unchanged. `/tmp`: 605 new
  entries, none attributable. Threads at session end: 0 besides main.
- cron seed 22 (17:47-17:49, 105 s, load 19.6->19.0): 44 passed, 1 failed (bots e2e, same). Private TMPDIR left:
  only pytest's own `pytest-of-dev/pytest-0` basetemp (21 MB, kept by pytest by design); no stray temp files.
  Docker, processes, git, test home: no change. Threads at end: 0.
- cron seed 33 (17:49-17:51, 93 s, load 18.5->19.1): 44 passed, 1 failed (bots e2e, same). TMPDIR: pytest basetemp
  only. Docker gained 2 `hermes-conformance-sshd` containers (labels `hermes-conformance=sshd/hosted`) during the run:
  not ours (no cron or core test mentions docker; the conformance suite is another agent's). Processes, git, test
  home: no change. Threads at end: 0.
- cron verdict: 3 seeds, the only failure is the bots e2e, which fails alone too (plain failure, not order). No
  order dependence found; no leak attributable to the cron tests.
- core seed 11 (17:50-17:53, 111 s, load 18.1->14.9): 172 passed, 1 failed: `test_core_config_yaml.py::
  test_a_save_applies_only_its_own_changes` (the stored Hypothesis counterexample; fails alone 2 of 2: plain
  failure, not order). TMPDIR: pytest basetemp only (5.8 MB). Docker, processes, git, test home: no change. Threads: 0.
- core seed 22 (17:53-17:55, 110 s, load 15.4->12.5): 172 passed, 1 failed (the yaml counterexample). No leaks
  (TMPDIR basetemp only; docker, processes, git, test home unchanged). Threads: 0.
- core seed 33 (17:55-17:57, 106 s, load 11.7->10.8): 172 passed, 1 failed (the yaml counterexample). No leaks. Threads: 0.
- core verdict: 3 seeds, the only failure is the yaml counterexample (plain, fails alone). No order dependence; no
  leak attributable. The redact ratio test passed in all three (load 11-18).
- cron, `-W error::ResourceWarning -W error::pytest.PytestUnraisableExceptionWarning`, seed 44 (17:57-17:58, 62 s,
  load 10.0->8.6; `c-cron-44-werr/run.log`): 39 passed, **6 failed**, 5 of them only from the warnings:
  `e2e/test_cron_gateway.py::test_a_due_job_runs_once_and_lands_in_the_home_channel` and `::test_a_webhook_route_fires_a_job_now...`
  (unclosed client sockets to 127.0.0.1: 2 + 1), `e2e/test_cron_gateway_bots.py::...` (15 unclosed `sqlite3.Connection`s
  besides its own failure), `property/test_cron_schedule.py::test_an_offset_less_timestamp_means_one_instant_on_every_path`,
  `integration/test_cron_tool.py::test_files_it_must_not_write_over[[1, 2]` and `::test_run_queues_only_for_a_live_scheduler`
  (unclosed sqlite connections and one unclosed text file, fd 12, collected by GC during them, so not necessarily
  opened by them). Threads at end: 0. Allocation sites: tracemalloc rerun below.
- cron allocation sites (rerun with `PYTHONTRACEMALLOC=25`, warnings shown not raised, 17:58-18:09, 652 s: tracemalloc
  is slow, and it made `test_cron_schedule.py::test_cron_next_is_the_first_wall_time_resolved_once_after_the_instant`
  fail Hypothesis's "input generation is slow" health check: an artefact; `c-cron-44-werr/tracemalloc.log`): all 64
  unclosed resources are opened by **test code**, none by `src/`: 57 `sqlite3.Connection`s from `with sqlite3.connect(...)`
  (the context manager commits, it does not close) at `tests/e2e/test_cron_gateway_bots.py:116` (53, in the polling
  `_query`) and `:62`, `tests/e2e/test_cron_gateway.py:124`, `tests/integration/test_cron_tool.py:132,148,159`;
  3 sockets from `tests/e2e/test_cron_gateway.py:51` (`socket.create_connection`, never closed); 1 text pipe from
  `tests/integration/test_cron_tool.py:183` (`Popen(..., stdout=PIPE)` of the lock holder, never closed).
  Test-hygiene leaks of fds within the pytest process; no product leak.
- core, same warnings-as-errors flags, seed 44 (18:17-18:20, 132 s, load 18.5->16.6; `c-core-44-werr/run.log`):
  170 passed, 3 failed: the yaml counterexample; `test_core_redact.py::test_cost_is_linear_on_repetitions[sk_dot]`
  (ratio 6.41 vs 6 at load 18: load noise); and `test_core_fs.py::test_a_killed_holders_lock_is_free_at_once_and_a_live_one_is_not`
  from the warnings only: an unclosed text pipe (fd 11), which is that test's own `Popen(..., stdout=PIPE, text=True)`
  at `tests/property/test_core_fs.py:202` (the holder is killed and waited, its stdout never closed): test code, no
  product leak. No other ResourceWarning or unraisable exception in the core set. Threads at end: 0. Docker: a
  `hermes-conformance-sshd` container replaced by another (another agent's conformance suite, label
  `hermes-task-id=conf-...`), not ours. git, test home, processes: no change. TMPDIR: pytest basetemp only.
  (A first attempt with `PYTHONTRACEMALLOC=25` ran 42 tests in 16 min and was stopped at 18:17:
  `c-core-44-werr-tracemalloc-aborted.log`; the one warning was located by reading the test instead.)

## Done (18:21 UTC). Worktree clean at 80ed41d2a6, nothing committed; no process of ours left running.
Not measured or partly: `/tmp` leaks for cron seed 11 (shared `/tmp`, unattributable; private TMPDIR from then on);
12 of 89 core subprocess coverage files unusable (killed children); allocation tracebacks for core (tracemalloc too
slow; the single warning was traced by reading the test).
