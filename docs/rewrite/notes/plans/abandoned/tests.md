# Tests lead: remove the old suite, keep three kinds

Worktree `/home/dev/workspaces/_refs/wt/tests`, branch `rw/tests` (cut from `rewrite/first-principles` @ 319b1e4dcc).
Run: `/home/dev/workspaces/_refs/wt/tests.sh .venv/bin/python scripts/test {property|integration|e2e|all} [pytest args]`.

## Target shape

- `tests/property/`: generative property tests (Hypothesis; seeded ports).
- `tests/integration/`: real files, real SQLite, real subprocesses, loopback HTTP stand-ins, golden fixtures.
- `tests/e2e/`: the real `hermes` process end to end (argv, stdio, HTTP, files on disk).
- Shared, not a kind: `tests/fakes/` (one fake model server + provider/platform stand-ins), `tests/fixtures/` (golden data),
  `tests/conftest.py` (minimal: temp `HERMES_HOME`, loopback-only DNS, `platforms` marker).
- One runner: `scripts/test` (replaces `scripts/run_tests.sh`, `run_tests_*.py`, `run_tests/`, slice weights).

## Keep rule (evidence: notes/arch/tests-plugins.md Part 1, test_triage_tables.md)

Scripts (rerunnable): `notes/plans/tests_score.py` (per-file score) and `notes/plans/tests_keep.py` (seeds + rule + import closure).
Per-file score = `patch(`/`patch.object|dict(`/`@patch`/`mocker.patch` + `monkeypatch.setattr|delattr|setitem(`
+ `MagicMock|AsyncMock|PropertyMock|create_autospec|Mock(` + private product imports / `"pkg.mod._x"` patch targets.
Mixed directories: keep a file iff its score is 0.

| kept | reason |
|---|---|
| `tests/property/`, `tests/integration/`, `tests/differential/`, `tests/e2e/fake_provider.py`, files added after 770108ef16 | rewrite leads' new suites (brief) |
| `tests/e2e/core/` (21 suites) | real hermes child + throwaway HOME; 74% real by survey §1.4 |
| `tests/fakes/` | the only fakes: loopback LLM server, provider wire fakes, platform API stand-ins |
| `tests/contracts/` | persistence interface contract run against in-memory reference and SQLite (85% contract) |
| `tests/persistence_sqlite/` files with score 0 | real store on temp HERMES_HOME; patching files dropped |
| `tests/conformance/persistence/` | SIGKILL crash cells on real SQLite |
| `tests/conformance/vectors/` | platform rendering vectors consumed by an external connector (§1.6) |
| `tests/docker/` | the shipped image, driven by docker (needs `HERMES_TEST_IMAGE`) |
| `tests/install/` (stays in place, run by workflows), `tests/scripts/install/` | installer/updater run as real scripts |
| `tests/gateway/status_report/` + `tests/fixtures/status_report/v1` | status-report wire v1 contract |
| `test_provider_wire_snapshot{,_variants}.py` + JSON | exact request bytes per provider |
| `tests/ci/test_prompt_surface.py` + `fixtures/prompt_surface/` | stock prompt + tools[] snapshot |
| `tests/compat/` + `tests/test_old_updater_compat_surface.py` | names shipped updaters import after the swap (AST over files) |
| `tests/plugins/conformance/` | frozen third-party plugin loads through real discovery in a temp home |
| §1.6 fixtures (update_marker_corpus, identifier_speech_corpus, plugin_component_detection, gateway_connections, session-resume-active-turn, room_link_protocol_v2, retired_updater_shims, cua_driver tools list, spark turn, audio, plugin_compat_legacy) | cross-component data contracts, some read by Desktop |
| 4 seeded property files (yaml comment roundtrip, config platform blocks, plugin identity, telegram batch routing) | the old tree's only property tests → `tests/property/` |
| 3 Windows-live files | wine2e lane, real Windows process topology (cannot run here) |
| score-0 files the survey classes `e2e` (spawn hermes) outside tests/e2e: ~130 in gateway, hermes_cli, acp_adapter, tui_gateway, pm, scripts | real `hermes` children talking to loopback stand-ins → `tests/e2e/<area>/` |
| their import closure (`tests.*` helpers) | needed to run; mock-heavy test modules imported only for a helper get the helper extracted |

Pulled in by the closure but dropped (in `tests_move.py` DROP): `tests/agent/test_subprocess_env_guard.py` (source grep
lint, a heuristic false positive), `tests/fixtures/test_child_env.py` (tests a test helper), the telegram batch-routing
property (its messages are MagicMocks from `test_telegram_documents.py`), the plugin-identity property (patches
`pstate._profiles_root` and `hermes_constants` internals), `test_source_launcher_publication.py`, `test_gateway_service.py`,
`test_pm_core.py` (mock-heavy; the one helper each keeper needed is copied into the keeper).

Move map (`notes/plans/tests_move.py`, record in `tmp/tests-lead/moves.txt`): `e2e/core/*` → `e2e/*`; contracts,
persistence_sqlite, conformance/persistence (→ `persistence_crash`), differential, status_report, plugin conformance,
wire snapshot, prompt surface, old-updater surface → `integration/`; docker, install, scripts/install + installer
scripts (→ `installer`), gateway/hermes_cli/acp/tui_gateway/pm spawners (→ `gateway`, `cli`, `acp`, `tui_gateway`, `pm`),
Windows-live → `e2e/`; seeded properties → `property/test_seeded_*`. Data stays where product code and other repos
point at it: `tests/fixtures/`, `tests/compat/`, `tests/conformance/vectors/`.

Dropped: everything else under `tests/` (mock-heavy and implementation-coupled unit tests); `tests-js/*.test.*`
(release/installer tooling; `tests-js/scripts` stays because `tests/install` assets import it); TS co-located tests in
`web/` and `apps/shared/` that `vi.mock` a module or stub `fetch` (rule: any `vi.mock(`/`mock.module(`/`vi.stubGlobal`/
fetch replacement; callback spies alone do not count; 34 files). Left alone by choice: `apps/desktop/**` (both desktop
leads plan their own test replacement; electron has 441 test files, 95k lines), `ui-tui/**`, skills' and plugins' own
script tests, `nix/tests`, `scripts/tests/*.ps1` and `scripts/whatsapp-bridge/*.test.mjs` (real scripts, no mocks).
Never touched: `scripts/contracts/`, `scripts/metrics/`, `contracts/`, `formal/`.

## Checklist

- [x] P1 keep list computed and recorded (this file; full list `notes/plans/tests_keep_list.txt`)
- [x] P2 move keepers into property/integration/e2e (one commit, `git mv`, import rewrites)
- [x] P3 delete dropped top-level dirs, one `git rm -r -q` and one commit per dir, serialized
- [x] P4 minimal root conftest; drop old conftest layers and `tests/_fixtures` plugins nobody kept uses
- [x] P5 one fake model server (`tests/fakes/fake_llm_provider.py` + `tests/e2e/fake_provider.py`)
- [x] P6 `scripts/test`; delete `scripts/run_tests*`; minimal pytest config in `pyproject.toml`; justfile recipes
- [x] P7 co-located tests outside desktop/ui-tui
- [ ] P8 run every kept suite; record results below
- [ ] P9 hand-offs to other leads

## Progress log

(one line per commit: sha, what)

- dd516738b9 moves (934 files). tests/install was moved and moved back: its assets reach `../../../tests-js` and
  workflows name the path, so it stays. `test_store_acl_windows_live.py` dropped: its `pm_env` patches the pm registry.
- af11b8e3f0..06c1ccbab4 one `git rm -r -q` + commit per dropped dir (36 dirs), then 2bcd191c3e root files,
  7be335b8a3 leftover fixtures/helpers, 3f20d9255e old in-process tests/e2e top-level files + SDK-mock conftest.
- 01019676d4 minimal root conftest (1,821 -> ~130 lines), pytest config, inert guard markers removed; helpers the first
  closure missed restored (the closure regex swallowed the next line of a multi-line import; re-checked with `ast`).
- a13fbd2776 one fake model server: `tests/fakes/fake_llm_provider.py`; `tests/e2e/fake_provider.py` is its CLI/serve() front end.
- 5540853dbd `scripts/test`; run_tests.sh + helpers deleted; justfile, docs, classify_changes, workflow runner calls.
- b8d53564e8, b4148f0da2 web/apps-shared module-mocking TS tests; e90880e55d tests-js tooling tests.

## Results

(per suite: command, pass/fail/skip counts, failures and their owners)

## Hand-offs

Full lists: `notes/plans/tests_product_test_hooks.txt` (29 `*_for_tests` functions, 19 pytest-sniffing sites).

- gateway: the 464 function-local `from gateway.run import ...` statements in 115 files that exist only so tests
  could `patch("gateway.run.X")` (`notes/arch/gateway-cron.md:256`) have no patcher left on this branch; inline them.
- every owner: 29 `reset_for_tests`/`_reset_*_for_tests` functions (agent 12, hermes_cli 9, tools 2, tui_gateway,
  speech, plugins, bots, hermes_startup_watchdog) were for in-process tests that are deleted here.
- persistence: `persistence/sqlite/_state/guard.py:67-70` recognises a test run by the `run_tests_parallel.py` script name
  (deleted); with the other `PYTEST_CURRENT_TEST`/`HERMES_TEST_ISOLATION` sniffs (hermes_cli auth_*, banner, managed_scope,
  _early_recovery, cli_shutdown, main_install_repair; gateway/run_shutdown; agent/credential_pool; tui_gateway/contracts;
  router plugin) it is product behaviour that changes under test. The case for `delete_session_if_empty` (removed in
  a7f665d36c) was cut from `tests/integration/persistence_sqlite/housekeeping/test_delete_session_write_guards.py`.
- CI (no owner among the leads): workflows still name deleted files: tests.yml (10 refs), tests-os.yml (9),
  windows-venv-e2e.yml (9), termux-verify.yml (9), repo-guards.yml (3), remote-backends.yml (2), lint.yml,
  check-clean-worktree action, ci.yaml, js-tests.yml, bootstrap-installer.yml, windows-install-update-e2e.yml;
  `catalog-tests.yml` + `scripts/ci/catalog_test_files.py` select tests that no longer exist; nothing runs
  `scripts/boundary_lint.py` now (its test was in tests/scripts); add it to `scripts/check` if it should gate.
  Runner calls and `tests/e2e/core` paths were rewritten mechanically; slicing flags (`--slice`, `--files-from`) are gone.
- desktop-electron: `apps/desktop/electron` 441 test files (95k lines) and `apps/desktop/scripts` 63 tooling tests untouched.
- contract harness (`scripts/contracts/capture.py`): `tests/e2e/fake_provider.py` is now a front end over
  FakeLLMServer. Same ids (`call_<turn>_<i>`), usage numbers, aux text, error status/type and /models body; differences:
  the response `model` is always `fake-model` (was echoed) and streamed usage rides the finish chunk. Recapture
  `contracts/turns/` once to confirm no byte changed.
