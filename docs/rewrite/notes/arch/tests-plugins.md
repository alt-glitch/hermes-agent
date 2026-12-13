# Old test tree and plugin tree: triage for the rewrite

Baseline: `/home/dev/workspaces/_refs/hermes-baseline` @ `770108ef16`. All paths below are relative to it
unless absolute. Generated data: `/home/dev/workspaces/_refs/notes/arch/test_triage.py` (the script),
`test_triage_tables.md` (its full output), `test_triage_files.tsv` (one row per .py file, 9,980 rows).

Reproduce: `python3 -I /home/dev/workspaces/_refs/notes/arch/test_triage.py /home/dev/workspaces/_refs/hermes-baseline --roots tests evals --tsv out.tsv`
(about 4 min, read-only, stdlib only).

## 0. Bottom line

- 9,292 `test_*.py` files and 1.93M lines across `tests/` and `evals/`. 68,332 `def test_` functions
  (`grep -rhoE "^\s*(async )?def test_\w+" tests --include='*.py' | wc -l`; `justfile:102` still says "about 34k").
- By the script's measure, 16% of test files (1,512) look like real E2E, integration or backend
  contract tests. They hold 15% of the lines. 51% of the lines sit in `mock_heavy` files. 57% of test files
  (5,276) touch a private product name. **Zero** files use `hypothesis`, and only 6 use seeded-random
  property generators.
- Carry forward as the seed suite: `tests/e2e/core/` (172 files, 34.7k lines, 74% real), the harness
  under `tests/fakes/` (a recording loopback LLM server plus provider and platform stand-ins),
  `tests/contracts/` with `tests/persistence_sqlite/` (a persistence contract suite run against two
  backends), `tests/conformance/persistence/` (SIGKILL crash cells), `tests/docker/`, the installer
  E2E drivers in `tests/install/`, and about 15 golden fixtures (§1.6).
- Plugins: 474 files and 111k lines, of which 64k lines are `plugins/platforms/`. Bundled backends,
  platforms and model providers load with no opt-in. General plugins (`disk-cleanup`,
  `security-guidance`) are opt-in. The published API is 216 names, a 71-method `ctx` and 51 hooks.
  Bundled plugins break it 676 times (boundary-lint baseline, re-measured below).
- `plugin-catalog/` is data, not code: 2,972 YAML pointers to external git repos pinned by SHA.
  It ships inside the product as the offline fallback for the live catalog.

---

## Part 1. Tests

### 1.1 How the old suite runs and how long it takes

- Entry point: `scripts/run_tests.sh`. It re-execs under `scripts/run-in-hermes-env` unless the
  activation is current (`scripts/run_tests.sh:235-244`). It then takes `PYTHON="${__HERMES_TEST_PYTHON}"`
  (`:245`), which activation exports from `pm.testenv.testenv_python()` (`pm/environments.py:810-812`).
  That interpreter is the isolated "test-environment": locked deps, `all` extras, and the `dev`+`test`
  groups (`pm/testenv.py:16-22`). Without activation it falls back to `HERMES_PYTHON` if that has pytest
  (`run_tests.sh:231-233`).
- It runs under `env -i` with an allowlist of variables, plus `TZ=UTC LANG=C.UTF-8 PYTHONHASHSEED=0`
  (`run_tests.sh:390-405`). It precompiles bytecode, then calls `scripts/run_tests_parallel.py`: one
  fresh `python -m pytest <file>` per test file, no xdist, and a failing file is retried once
  (`tests/AGENTS.md:7-40`).
- Default discovery skips `integration/`, `e2e/` and `docker/` (`scripts/run_tests_parallel.py:135`).
  pytest itself deselects `integration` and `live` (`pyproject.toml:816`). The E2E suite only runs with
  `--include-integration`.
- Root `tests/conftest.py` (1,821 lines) points `HERMES_HOME` at a temp dir for every test (autouse) and
  blocks every non-loopback DNS lookup (`tests/AGENTS.md:54-72`).
- **CI timing.** The main lane is 6 slices on 16-vCPU runners with 24 workers and a 600 s per-file
  timeout (`.github/workflows/tests.yml:40-53,117-124`). The comment there reads: "on one runner the suite
  is ~10 min of nearly fully packed work … slowest job 338-378 s". The budget is 390 s per slice
  (`scripts/ci/ci_budgets.json:9`), and the job timeout is 30 min (`tests.yml:49`). That works out to
  about 96 vCPU × 6 min ≈ 9.6 vCPU-hours of tests per full run. Separate lanes run macOS/Windows
  (`tests-os.yml`; budgets of 480/350/570 s) and the catalog (430 s).
- **E2E lanes run only on release or manual dispatch** (`ci.yaml:150-153`). `e2e`: 3 workers, 900 s
  per-file timeout, no retries, because "race detectors" (`tests.yml:236-260`). `e2e-upgrade`: one
  shard per subdirectory, "~5-15 min", 60 min timeout (`tests.yml:316-328`). Installer E2E has its own
  workflows (`install-e2e*.yml`). Windows live process tests (the "wine2e" lane) run only on pushes to
  `wine2e/**` (`.github/workflows/windows-venv-e2e.yml:12-17`).

### 1.2 Method (what the script measures)

Every `.py` file under `tests/` and `evals/` is scanned with regexes and `ast`. All signals are defined
at the top of the script.

- `mock_density`: hits per 100 lines of `MagicMock|AsyncMock|Mock|PropertyMock`, `patch(`/`patch.object(`
  /`patch.dict(`/`@patch`, `monkeypatch.setattr/delattr/setitem(`, `mocker.*`. Import lines are excluded.
  `monkeypatch.setenv` does not count.
- `priv_*`: private names coupled to the implementation. Counted as (a) `from <product> import _x`,
  (b) `mod._x` attribute access on an imported product module, (c) string patch targets such as
  `"agent.foo._bar"`.
- Real I/O: `spawns_hermes` is `subprocess`/`Popen`/`pexpect`/tmux within ±10 lines of a hermes target
  (`-m hermes_cli.main`, `"hermes"`, `tui_gateway.entry`, `install.sh` …). It also counts imports of
  helper functions or conftest fixtures that do the same (154 files reach it only that way).
  `spawns_python` is a child `sys.executable`. `server` is a loopback HTTP server, socket,
  `FakeLLMServer` or `127.0.0.1`. `sqlite_file` is a `.db` path, `SessionDB(`, or `open_store`.
  `docker` and `pty` are as named.
- `backend_contract`: a test function takes the `backend`/`scope_a`/… fixtures, which
  `tests/contracts/conftest.py` parametrizes over the in-memory reference backend and the SQLite backend
  (`tests/contracts/_sqlite_backend.py`).
- `source_read`: `inspect.getsource`, or a `.py`/`.ts` path literal anchored at the repo root next to a
  `read_text`/`open`/`ast.parse`.
- Category (first match wins): `e2e` (spawns hermes, mock density < 2) → `integration` (real I/O,
  density < 2, at most 2 private refs) → `contract` → `property` → `source_read` → `mock_heavy`
  (density ≥ 5 or ≥ 5 private refs) → `unit`.

Caveats:

- These are heuristics. Spot checks found false positives. `tests/hermes_cli/test_setup_hermes_script.py`
  runs only `bash -n setup-hermes.sh` but counts as e2e. `tests/gateway/test_responses_identity_bound_on_open.py`
  counts as integration with a real SQLite file even though it asserts through `store._conn`, and
  private attributes on objects are not counted.
- `source_read` misfires both ways. It flags 28 files, while
  `grep -rlE "ast\.parse\(.*read_text|inspect\.getsource" tests --include='test_*.py'` finds 10. The repo
  bans source-reading tests (`tests/AGENTS.md:152-167`), so the true count is small.
- Treat category counts as ±10%.

### 1.3 Results

Totals (`test_*.py` only): 9,292 files, 1,931,006 lines, median mock density 1.8/100 lines (mean 3.0).
Files: e2e 291, integration 1,024, contract 197, property 5, source_read 15, mock_heavy 3,302,
unit 4,458. Lines: mock_heavy 51.0%, unit 33.9%, integration 9.7%, e2e 3.1%, contract 1.9%.
6,318 files use at least one mock. 2,073 have density ≥ 5. 1,054 patch a private target by string.
Only 2,002 have neither a mock nor a private reference.
Non-test support code (conftests, helpers, fakes): 688 files, 106,871 lines.

Directories with ≥ 20 test files. The full table, including second-level directories, is in
`test_triage_tables.md`. "real%" is (e2e+integ+contract)/files.

| dir | files | lines | med mock | e2e | integ | contract | real% | mock_heavy | unit | priv-ref files |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| tests/hermes_cli | 2321 | 498,739 | 2.5 | 63 | 159 | 1 | 10% | 1067 | 1024 | 1594 |
| tests/gateway | 2243 | 439,951 | 1.9 | 90 | 261 | 0 | 16% | 626 | 1261 | 1066 |
| tests/agent | 1382 | 309,541 | 1.7 | 1 | 114 | 1 | 8% | 501 | 765 | 912 |
| tests/tools | 623 | 153,785 | 2.3 | 2 | 33 | 4 | 6% | 322 | 261 | 475 |
| tests/tui_gateway | 453 | 99,345 | 3.6 | 3 | 23 | 0 | 6% | 288 | 138 | 361 |
| tests/persistence_sqlite | 384 | 61,366 | 0.0 | 0 | 153 | 48 | 52% | 40 | 143 | 176 |
| tests/scripts | 237 | 52,100 | 0.0 | 28 | 66 | 0 | 40% | 20 | 120 | 37 |
| tests/cron | 218 | 44,216 | 3.7 | 1 | 7 | 0 | 4% | 121 | 89 | 182 |
| tests/plugins | 183 | 39,956 | 1.7 | 1 | 12 | 0 | 7% | 59 | 109 | 87 |
| tests/contracts | 181 | 36,116 | 0.0 | 0 | 11 | 143 | 85% | 4 | 23 | 2 |
| tests/pm | 180 | 31,852 | 2.1 | 4 | 20 | 0 | 13% | 53 | 103 | 88 |
| tests/e2e | 177 | 35,357 | 0.0 | 79 | 48 | 0 | 72% | 2 | 48 | 10 |
| tests/acp_adapter | 96 | 12,571 | 1.1 | 3 | 11 | 0 | 15% | 18 | 64 | 21 |
| tests/approval | 90 | 16,223 | 0.3 | 0 | 7 | 0 | 8% | 29 | 54 | 52 |
| tests/terminal_backends | 77 | 16,478 | 2.0 | 0 | 9 | 0 | 12% | 28 | 40 | 49 |
| tests/ci | 73 | 15,183 | 0.0 | 0 | 25 | 0 | 34% | 5 | 43 | 6 |
| tests/ (root files) | 68 | 13,362 | 1.2 | 5 | 8 | 0 | 19% | 16 | 39 | 28 |
| tests/browser | 39 | 9,101 | 4.4 | 0 | 7 | 0 | 18% | 22 | 10 | 31 |
| tests/skills | 38 | 5,721 | 0.0 | 1 | 5 | 0 | 16% | 9 | 23 | 0 |
| tests/speech | 36 | 11,489 | 5.9 | 0 | 1 | 0 | 3% | 26 | 9 | 28 |
| tests/docker | 34 | 3,563 | 0.0 | 8 | 17 | 0 | 74% | 0 | 9 | 1 |
| tests/bots | 30 | 4,745 | 2.2 | 0 | 2 | 0 | 7% | 15 | 13 | 20 |
| tests/providers | 27 | 4,190 | 1.4 | 0 | 6 | 0 | 22% | 11 | 10 | 15 |
| tests/utils | 22 | 3,671 | 0.0 | 0 | 4 | 0 | 18% | 3 | 14 | 5 |

The five biggest directories (`hermes_cli`, `gateway`, `agent`, `tools`, `tui_gateway`) hold 7,022 files,
1.50M lines and 6–16% real tests. They are almost entirely flat: 2,293 of the 2,321 `tests/hermes_cli`
files sit at the top level (second-level table). This is the mock-heavy mass the rewrite deletes.
`tests/e2e/` (top-level files) and `tests/integration/` are misnomers. The top-level
`tests/e2e/test_*.py` files mock the platform SDKs in-process ("adapter.send() (captured by mock)",
`tests/e2e/conftest.py:1-9`). `tests/integration/` holds one file with density 4.5.

### 1.4 Keepers: `tests/e2e/core/` (the seed of the rewrite's E2E suite)

Shared shape: a real hermes child process (`[sys.executable, "-m", "hermes_cli.main", …]`, e.g.
`tests/e2e/core/security/_helpers.py:131-146`) with a throwaway `HOME`/`HERMES_HOME`. The model is
`tests/fakes/fake_llm_provider.py` (514 lines): a real `ThreadingHTTPServer` on 127.0.0.1 that speaks
OpenAI Chat Completions with JSON and SSE, plays scripted turns, and records every request body so tests
assert on what hermes sent (`fake_llm_provider.py:1-22`). Provider-specific wire fakes live in
`tests/fakes/providers/*.py` (5,550 lines: Anthropic Messages, Bedrock Converse, Gemini native, OpenAI
Responses, Codex app-server, OAuth token server, ACP agent). Platform stand-ins live in
`tests/fakes/platforms/*` (1,932 lines: Discord/Slack/Telegram API stand-ins plus SDK shims).
Known gaps are wrapped in `known_failure` (21 uses; `tests/e2e/core/_pending_fixes.py:1-15`).

What CI provisions for it (`tests.yml:159-252`): locked Python with extras `all, anthropic, bedrock,
mistral, fal, modal, daytona, parallel-web, messaging`; PM-locked Node with the Ink TUI built
(`pnpm --dir ui-tui run build`); ripgrep; tmux; a WAL-capable SQLite; `--include-integration`; 3 workers;
900 s per-file timeout. Docstrings quoted from each subdirectory's first file or `__init__.py`.

| suite (tests/helpers) | observable contract | needs beyond the shared harness |
|---|---|---|
| `chaos` (5/5) | an agent turn stays live under provider and tool faults: bounded wall time, a retry/recovery budget from config, a real `SessionDB` on disk | — |
| `cli_tmux` (3/2) | a long classic-CLI session in tmux: tool turns, approval/clarify modals, background processes, delegation, the slash-command sweep, `/bg` `/btw` `/branch` | tmux |
| `compaction` (5/2) | auto-compaction on seeded random sessions: liveness, tool-pair integrity, no lost turns. The only seeded **property** suite in E2E | — |
| `dashboard` (7/4) | `POST /api/sessions/{id}/chat` on a real `python -m gateway.run` API server never truncates silently; other dashboard API cells | — |
| `delivery` (2/3) | a virtual-clock soak of the real cron ticker (~30 virtual days); two OS processes race the tick lock; exactly-once fire claims and delivery | — |
| `history` (2/1) | prompt-cache prefix bytes stay stable and usage is accounted correctly across 10+ turns that switch between `tui_gateway` stdio JSON-RPC and `hermes chat -q --resume` processes | — |
| `kanban` (5/1) | bounds on auto-decompose billing through a real `hermes gateway run` embedded dispatcher | — |
| `live` (1/1) | **secrets-gated** canary against real vendor APIs (`-m live`): wire drift, cache hits, `/models` parsing | API keys, spends money |
| `mcp_plugins` (3/3) | MCP stdio conformance against a real `mcp` 2.x server: trust tiers and what the server received | `mcp` package |
| `parity` (3/9) | boot handshake: `hermes serve` prints a READY sentinel on stdout and `tui_gateway.entry` sends a first `gateway.ready` frame; also entrypoint parity and the MCP lifecycle | Node ≥ 22.18 (`desktop_ready_parse.mjs`) |
| `platforms` (21/6) | one messaging-adapter contract run against each real adapter (`plugins/platforms/*`) inside `hermes gateway run`, talking to local API stand-ins | `messaging` extra |
| `providers` (34/6) | wire conformance per provider family: Anthropic signed thinking through compaction, OAuth refresh, discovery/aliases, error mapping, Responses, Bedrock, Vertex, Codex | — |
| `security` (7/4) | dangerous commands need approval through the real terminal tool on both CLI and gateway; secret redaction in `state.db` | — |
| `serve_ownership` (1/0) | `hermes serve` next to a running gateway on the same profile hands its turns to the gateway's session authority | — |
| `sqlite` (2/2) | `state.db` survives compaction while several processes contend, in WAL and DELETE journal modes | WAL SQLite |
| `tenancy` (4/2) | multi-profile isolation: a byte scan of the files and SQLite (WAL included) of one profile finds no canary or secret from another | — |
| `terminal` (3/3) | clarify and approval prompts round-trip over a real `hermes serve` and the real TUI | built Ink TUI, PTY |
| `tui_pty` (4/1) | Ink TUI modals and streamed output survive terminal resizes, with exact-once text | tmux, TUI build |
| `upgrade` (41/14) | a real N-1 → HEAD `hermes update` (pm, git, network, handoff, hosts); config/`.env` round-trip properties P1–P6 | git history with release tags, uv, Node; separate job |
| `windows` (6/3) | boot and lifecycle on native Windows: `hermes.exe`, `hermes serve`, no orphan processes after `taskkill /T /F` | Windows runner (`platforms` marker) |
| `windows_update` (13/2) | `hermes update` killed mid-flight on Windows, then the next launch recovers | Windows; `HERMES_E2E_WINDOWS_INSTALL` |

Recommendation: port `fake_llm_provider.py`, `tests/fakes/providers` and `tests/fakes/platforms` first.
They are the only fakes, and every scenario above depends on them. Then rerun each suite unchanged
against the rewrite: they drive hermes only through argv, stdio, HTTP and files on disk. Import-level
helper coupling (for example `from hermes_cli.observability... import OFFER_VERSION` in
`fake_llm_provider.py:35`) is small and should be cut when porting.

### 1.5 Keepers outside `tests/e2e/core`

| path | contract | needs |
|---|---|---|
| `tests/contracts/` (181 files, 85% contract) | the persistence interface (`persistence.PersistenceBackend`): authority, conversation, gateway, housekeeping and workers suites. Each test runs against `in_memory` (`tests/contracts/_reference/`) **and** `sqlite`, with skip accounting that refuses unapproved skips (`tests/contracts/conftest.py:1-12`) | only the `persistence` package API; a good target for a TLA+-checked reference model |
| `tests/persistence_sqlite/` (384 files, 52% real) | the SQLite backend against real files under a temp `HERMES_HOME` (`tests/persistence_sqlite/conftest.py:1-12`). Subfolders `conversation_store` (66% real) and `conversation` (71%) are the strongest | keep the files with no private refs (208 of 384) |
| `tests/conformance/persistence/` (4 cells + harness) | crash/resume clauses with a real `SIGKILL` of a separate process mid-write: prefix durability, consume-once handoff, atomic rotation, exactly-once delivery outbox (`README.md:1-15`) | real SQLite, `persistence_assembly.open_persistence` |
| `tests/docker/` (34 files, 74%) | the shipped image: s6 supervision, PUID/PGID remap, zombie reaping, immutable install, dashboard/TUI inside the container | `HERMES_TEST_IMAGE` prebuilt (`run_tests.sh:317-322`); `docker.yml` |
| `tests/install/*.sh, *.ps1` + `e2e-assets/` (75 files) | "can a user on a released version get to this commit?": install the old release, then update through the real user surface (`tests/install/README.md:1-20`) | install-e2e workflows, a local bare clone `serve.git` |
| `tests/scripts/install/` (35 files, 10 e2e) | `install.sh`/`install.ps1` behaviour run as real scripts | bash/pwsh |
| `tests/agent/transports/test_provider_wire_snapshot{,_variants}.py` | the exact request every provider receives, built through the production assembly path, compared to the golden JSON (`test_provider_wire_snapshot.py:1-18`) | refactor the build entry point (currently `agent.turn_api_request.build_api_request`) |
| `tests/ci/test_prompt_surface.py` | the stock system prompt plus `tools[]` per surface equals the committed snapshot | `scripts/ci/prompt_surface.py render` |
| `tests/gateway/status_report/` (12 files) | gateway status-report wire contract v1 against `tests/fixtures/status_report/v1` | loopback receiver |
| `tests/plugins/conformance/test_plugin_surface_conformance.py` | a frozen plugin written per the author guide, placed in a temp `HERMES_HOME`, loads through real discovery and keeps working (docstring 1-8) | `fixtures/conformance_surface/` |
| `tests/hermes_cli/test_venv_holder_windows_live.py` + `tests/pm/test_store_acl_windows_live.py`, `tests/gateway/test_telegram_closewait_windows_live.py` | the wine2e lane: real Windows process topology, no mocked psutil | windows-latest; `windows-venv-e2e.yml:63-94` |
| seeded properties: `tests/utils/test_roundtrip_yaml_comment_properties.py`, `tests/e2e/core/upgrade/test_config_roundtrip_properties.py`, `tests/gateway/test_config_platform_blocks_property.py`, `tests/hermes_cli/test_plugin_identity_property.py`, `tests/plugins/platforms/telegram/test_batch_routing_property.py` | the only property tests in the tree. They use `random.Random(seed)` because "hypothesis is not a dependency" (`test_roundtrip_yaml_comment_properties.py:9`) | port to Hypothesis; their generators are a ready start |
| other e2e-category files outside tests/e2e (212; list: `awk -F'\t' '$2=="test"&&$3=="e2e"&&$1!~/^tests\/e2e/' test_triage_files.tsv`) | mostly `tests/gateway/test_session_*`, `test_managed_*`, `test_journey_*`, `tests/hermes_cli/test_gateway_*`, `test_dashboard_*`, `test_update_*`, all of which spawn real gateway/CLI children | review each one; most are good scenario sources |

Out of scope for a product rewrite unless the release tooling is rewritten too: `tests/scripts/`
except `install/` (release, termux, bundle and code-health tooling); `tests/ci/` (repo guards); `tests/pm/`
(package-manager internals: 180 files, 13% real); and `tests-js/` (70 files, 13.3k lines, all
build/release/installer tooling tests: `ls tests-js`).

`evals/` (343 files, 36.8k lines) is not test infrastructure. No CI workflow runs it (only
`codeql.yml` mentions `evals/`, per `grep -rln "evals/" .github/workflows`). 53 of its .py files read
provider API keys (`grep -lE "OPENROUTER_API_KEY|ANTHROPIC_API_KEY|api_key" -r evals --include=*.py`),
and it has 2 `test_*.py`. These are one-off A/B and probe harnesses. Carry none of it. Mine
`evals/provider_wire/` and `evals/reasoning_replay/` for wire scenarios if needed (a guess: not read
in depth).

### 1.6 Fixture data that encodes hard contracts (keep even if the tests go)

Hard external or cross-component contracts:

| fixture | what it pins | other consumers |
|---|---|---|
| `tests/fixtures/prompt_surface/` (9 prompts `*.txt`, 101 KB; 25 tool schemas; `surfaces.json`) | the stock system prompt and `tools[]` per surface × model family. Changing it needs core approval (root `AGENTS.md`) | `scripts/ci/prompt_surface.py` |
| `tests/fixtures/provider_wire_snapshot.json` (78 providers × unset/high/off reasoning) + `_variants.json` (35 cells: aux, stream, per-model) | the request bytes each provider is sent | — |
| `tests/fixtures/status_report/v1/` (5 JSON + README) | gateway → receiver status-report wire v1; the README says "a receiver can copy this folder as its test vectors" | `gateway/status_report/__init__.py` |
| `tests/conformance/vectors/{telegram,slack,discord,whatsapp}.json` | platform message-rendering vectors generated from the native renderers ("the native renderers are the oracle"), used by an external connector | `scripts/generate_conformance_vectors.py` |
| `tests/fixtures/update_marker_corpus.json` (42 KB) | the update-marker file format: judge and release cases shared by every marker reader and releaser | desktop-update POSIX/Windows scripts, `tests/ci/test_update_ci_routing.py` |
| `tests/fixtures/identifier_speech_corpus.json` | TTS identifier speech; shared with Desktop | `apps/desktop/src/lib/speech-text.identifier-corpus.test.ts` |
| `tests/fixtures/plugin_component_detection.json` | which halves a plugin folder ships; the Python and Desktop inspectors must agree | `apps/desktop/electron/desktop-plugin-install.ts` |
| `tests/fixtures/gateway_connections/normalize_cases.json` | gateway-connections store normalization | `apps/desktop/electron/gateway-connections-store.test.ts` |
| `tests/fixtures/session-resume-active-turn.json` | the TUI/desktop session-resume payload with an in-flight turn | `tests/tui_gateway/test_protocol.py`; Desktop session tests |
| `tests/fixtures/room_link_protocol_v2.json` | hosted-room peer catalog, protocol v2 | `tests/gateway/test_hosted_room_peer.py` |
| `plugins/config_backends/remote/vendor/conformance/` | config-resolution conformance vendored from `NousResearch/gateway-gateway@36dff92` (`vendor/SOURCE.json`) | remote config backend |
| `tests/compat/old_updater_surface.json` (+ `tests/fixtures/retired_updater_shims.json`) | module/name pairs that already-shipped updaters import from the new tree after the swap (`tests/compat/README.md:1-20`) | binding **only if** the rewrite ships as an in-place `hermes update` |
| `tests/plugins/conformance/fixtures/conformance_surface/`, `tests/hermes_cli/fixtures/plugin_compat_legacy/plugin.yaml` | frozen third-party plugin shapes | plugin compat tests |

Recorded real payloads: `tests/fixtures/cua_driver_0_9_tools_list.json` (a third-party MCP tools/list),
`tests/fixtures/spark_failing_turn_shape.json` (a Codex reasoning-item turn that failed in the field),
`tests/fixtures/audio/voice_note.ogg`.

Implementation-coupled data to drop: `tests/fixtures/resolution_allowlist.json` (a code-path allowlist),
`tests/hermes_cli/serve_handler_ledger.json` (114 KB migration ledger),
`tests/hermes_cli/plugin_docs_import_seams.json`, `tests/fixtures/pnpm_lock/*`,
`tests/fixtures/legacy_desktop/*`.

---

## Part 2. Plugins

### 2.1 What each top-level entry under `plugins/` is

Counts come from `find plugins/<d> -name '*.py' | xargs cat | wc -l` and `find … -name plugin.yaml`.
Activation follows from `gate_manifest` (§2.2).

| entry | py lines | manifests (kind) | what it is | activation |
|---|---:|---|---|---|
| `platforms/` | 61,349 | 21 (`platform`) | messaging adapters: a2a, bluebubbles, buzz, discord (9.7k), email, google_chat, irc, line, matrix, mattermost, ntfy, photon, raft, signal, simplex, slack (8.6k), sms, teams, telegram (15.4k, ~60 modules), whatsapp, whatsapp_cloud | bundled, **deferred auto-load** on first use; a platform still needs its own config to run |
| `model-providers/` | 2,293 | 37 (`model-provider`) | `ProviderProfile` registrations (anthropic, bedrock, openrouter, nous, vertex, xai, ollama-cloud, …) | always available; loaded lazily by `providers/__init__.py` discovery |
| `web/` | 3,015 | 11 (`backend`) | web search/extract backends (brave_free, ddgs, exa, firecrawl, keenable, openai_native, parallel, perplexity, searxng, tavily, xai) + `_common.py`, `keyless_mcp.py` | bundled backend, auto-load; picked by config |
| `image_gen/` | 3,205 | 8 (`backend`) | deepinfra, fal, krea, meta-ai, openai, openai-codex, openrouter, xai | auto-load backend |
| `video_gen/` | 1,296 | 4 (`backend`) | deepinfra, fal, openrouter, xai | auto-load backend |
| `browser/` | 515 | 3 (`backend`) | cloud browsers: browser_use, browserbase, firecrawl | auto-load backend |
| `dashboard_auth/` | 1,715 | 5 (`backend`) | dashboard login: basic, drain, nous, self_hosted, session_token | auto-load backend |
| `delegation/default` | 38 | 1 (`backend`) | today's delegation routing (`plugins/AGENTS.md`) | auto-load |
| `config_backends/remote` | 1,732 (+5.5k lines vendored JSON) | 1 (none) | remote managed-config backend | own discovery (`BUNDLED_OWN_DISCOVERY`, `hermes_cli/plugin_identity.py:168-170`) |
| `cron_providers/chronos` | 553 | 1 (none) | external cron provider | own discovery, selected by config |
| `computer_use/cua` | 141 | 1 (none) | computer-use driver | own discovery |
| `memory/` | 966 | 0 | **discovery and config only**; no provider is bundled any more (honcho, mem0, hindsight … moved to the catalog; `plugins/AGENTS.md` § policy) | `memory.provider` config |
| `context_engine/` | 139 | 0 | discovery shim only | `context_engine` config |
| `kanban/` | 1,850 (+~6.5k non-Python, mostly dist JS/CSS) | 0 (dashboard `manifest.json`) | Kanban dashboard tab + `plugin_api.py` + a systemd unit | dashboard plugin; shown as enabled or "inactive" by the `plugins.enabled` lists (`hermes_cli/web_server_dashboard.py:937-940`) |
| `hermes-achievements/` | 1,123 | 0 (dashboard) | "Steam-style achievements" dashboard tab, with its own tests and LICENSE | dashboard plugin, same rule |
| `disk-cleanup/` | 675 | 1 (none) | hooks `pre/post_tool_call`, `on_session_end` to track and clean temp files | **opt-in** (`plugins.enabled`) |
| `security-guidance/` | 337 | 1 (none) | `transform_tool_result` warnings on dangerous patterns (forked from Anthropic, Apache-2.0) | **opt-in** |
| root `plugin_loader.py`, `plugin_storage.py`, `plugin_utils.py`, `__init__.py` | — | — | core plugin plumbing (the boundary lint treats it as core) | — |

Totals: 474 files and 110,832 lines (`find plugins -type f ! -path '*__pycache__*' | xargs cat | wc -l`),
of which 64,456 lines are `platforms/`. Manifests by kind: 37 model-provider, 32 backend, 21 platform,
5 none.

### 2.2 Enabled by default vs opt-in (the rule)

- `plugins.enabled` is an allow-list, and "plugins are opt-in". If the key is missing, nothing is enabled
  (`hermes_cli/plugins_discovery.py:116-125`). `plugins.disabled` wins over it (`:106-113`, `:287-297`).
  `DEFAULT_CONFIG["plugins"]` sets no `enabled` list (`hermes_cli/config_defaults.py:1655-1685`: only timeouts, `auto_update_check_hours`, `auto_apply`, `isolation`, `host`, `mcp_tools`).
- `gate_manifest` (`plugins_discovery.py:266-331`) decides in order: refuse legacy relay → explicit
  disable → `kind: exclusive` (memory; category config) → `kind: model-provider` (enabled, loaded by
  `providers/`) → **bundled `backend` loads now** → **bundled `platform` defers (lazy)** → anything else
  needs `plugins.enabled` → a non-bundled plugin is also checked against the catalog kill list.
- Discovery order: bundled, then `$HERMES_HOME/plugins/`, then `./.hermes/plugins/` (only with
  `HERMES_ENABLE_PROJECT_PLUGINS`), then pip entry points. Later wins, so a user copy overrides a
  bundled one (`plugins_discovery.py:187-241`). Memory providers are the exception: bundled wins.
- `plugins.isolation: host` runs every **non-bundled** plugin in a per-profile host process
  (`hermes_cli/plugins_loader.py:790-792`; `plugin_host*.py`).

### 2.3 The plugin API

- `hermes_cli/data/plugin_api.json` lists 24 groups and **216 entries**. Each entry is either `module`
  (all public names) or `module:Name`, harvested from the docs. It feeds `hermes plugins validate`
  warnings and `public-api.md` (`_comment` in the file). Count:
  `python3 -c "import json;print(sum(len(g['entries']) for g in json.load(open('hermes_cli/data/plugin_api.json'))['groups']))"`.
- `ctx` is `PluginContext` (`hermes_cli/plugins_context.py:38`) plus two mixins: **71 public methods**
  (65 + `PluginCapabilityCtxMixin` 5 + `PluginIdleTaskCtxMixin` 1, by AST count). They cover
  registration: `register_tool`, `register_hook`, `register_cli_command`, `register_command`,
  `register_platform`, `register_memory_provider`, `register_context_engine`, image/video/web/browser/
  TTS/transcription/terminal-env/secret-source/delegation/login/dashboard-auth providers, middleware,
  system-prompt sections, locales and redaction patterns. They also cover runtime: `llm`, `dispatch_tool`,
  `call_mcp`, `inject_message`, `post_message`, `ask_choice`, `session_*`, `emit`/`subscribe`,
  `spawn_task`, `side_question`, `fork_session`.
- Hooks: `VALID_HOOKS` (`hermes_cli/plugins.py:114`) has **51 names**: tool pre/post/transform, LLM
  pre/post/transform, streaming observers, API request/error, auxiliary calls, the session lifecycle
  (start/end/finalize/reset/delete/open), subagent, gateway dispatch/admission, approval and human input,
  session prompts, room activity, transcription, kanban task events. Hooks fire from `tools/calls.py` and
  `run_agent.py`; auxiliary calls fire from `agent/auxiliary_hooks.py` (`plugins/AGENTS.md`).
- Compat contract: additive only. Callbacks are signature-inspected and receive only the kwargs they
  declare. `PluginContext` methods are never removed. Deprecations live for ≥ 2 minor releases
  (`plugins/AGENTS.md` § Native plugin compatibility contract). The rewrite must keep the names in
  `plugin_api.json`, the 71 ctx methods and the 51 hooks if catalog plugins are to keep working.

### 2.4 How far bundled plugins reach into core

- Boundary lint, run read-only:
  `PYTHONDONTWRITEBYTECODE=1 python3 -B scripts/boundary_lint.py --check` → `module_to_core: 676`,
  `core_to_module: 18`, exit 0. These equal the committed baseline (`scripts/boundary_lint_baseline.json`:
  676 and 18).
- Of the 676 off-API crossings, 477 import core names not on the API, from 106 files into 113 distinct
  core modules. The other 199 import shared plugin-category plumbing that is not on the API
  (`plugins.web._common` 91, `plugins.image_gen._common` 59, `plugins.dashboard_auth._shared` 44, …).
  Top core targets: `gateway.platform_env` 35, `tools.tool_backend_helpers` 24, `agent.reasoning_effort` 24,
  `hermes_cli.setup` 20, `agent.i18n` 18, `gateway.platforms.send_targets` 15,
  `hermes_cli.setup_platforms` 15 (from `--list`, aggregated with awk).
  By plugin: discord 50, telegram 43, kanban/dashboard 30, whatsapp 28, slack 27, web/firecrawl 24.
- Every core import, allowed or not, counted by AST over `plugins/**/*.py` (excluding tests):
  194 of 298 .py files import core, with 1,008 import statements into 161 distinct modules
  (`gateway` 331, `hermes_cli` 246, `agent` 135, `providers` 74, `hermes_constants` 57, `tools` 57).
- The 18 core → plugin imports run the wrong way, for example `tools/web_tools.py:19` →
  `plugins.web.firecrawl.provider`, `tools/image_generation_tool.py:744,776,871` → `plugins.image_gen.krea`,
  `gateway/outbound/senders.py:235` → `plugins.platforms.matrix.adapter`,
  `hermes_cli/web_server.py:914` → `plugins.dashboard_auth.nous`.

The upshot: bundled plugins are core code in a different folder. Only the 3 opt-in general plugins and the
catalog's external repos actually live behind the API.

### 2.5 `plugin-catalog/`

- It is data, not vendored code. 2,973 YAML files plus a README: 2,972 entries and `removed.yaml` (the
  kill list) (`find plugin-catalog -type f | sed 's/.*\.//' | sort | uniq -c`). Each entry holds `repo`,
  a mandatory 40-hex `sha`, an optional `subdir`, `tier`, `category`, `requires_hermes`, and declared
  `capabilities` (tools/hooks/middleware/env), for example `plugin-catalog/homeassistant.yaml`. Tiers:
  28 official, 20 verified, ~2,912 community. Categories: tools 1,458, desktop 498, automation 206,
  models 199, memory 160, platform 117, web 107, voice 70. The admission policy says it is human-merged
  only and SHA bumps are new PRs (`plugin-catalog/README.md:9-60`).
- It **is shipped product.** `pm/workspace.py:170` puts `plugin-catalog` among the root data directories
  copied into builds. `hermes_cli/plugin_catalog.py:1-13,179-180` reads it as the offline fallback for the
  live `https://hermes-agent.nousresearch.com/docs/api/plugin-catalog.json` (`:41`), which is built from
  the same directory. Code: `hermes_cli/plugin_catalog.py` and `plugins_cmd_catalog.py`; CI:
  `plugin-catalog-ci.yml`, `catalog-tests.yml`, `catalog-core-imports.yml`.
- The 28 official entries include features that left core and are auto-installed for homes that used
  them, through `hermes_cli/left_core_migration/rows.py::LEFT_CORE`: homeassistant, spotify, singularity,
  langfuse, mcp-serve, feishu, weixin, qqbot, teams-pipeline, google-meet, and others
  (`grep -l "tier: official" plugin-catalog/*.yaml`). That migration is user-facing behaviour the rewrite
  must keep.
- Catalog plugins also import core internals. `scripts/ci/catalog_core_imports.py` warns when core drops
  a name a pinned plugin imports, and `evals/plugin_isolation/audit_catalog.py` re-measures them. Neither
  was run here because both need the clones.

### 2.6 Where platform adapters live

- Adapters: `plugins/platforms/<name>/adapter.py`, 21 of them, all `kind: platform`, lazily registered.
- The framework stays in core: `gateway/platforms/` has 54 files and 21,823 lines (base adapter and its
  mixins, streaming, chunking, delivery ledger, exec approval) plus three adapters that remain core:
  `api_server*` (20 files), `webhook*`, and `msgraph_webhook.py`.
- `gateway/config.py:247-265` `Platform` enum still hardcodes 16 members (local, api_server, webhook, relay and 12 messaging
  platforms such as telegram, discord, slack, matrix), even though their adapters moved to plugins. Other names resolve through
  `_missing_` to bundled or registered plugin platforms (`:267-292`). The step-by-step guide is
  `gateway/platforms/ADDING_A_PLATFORM.md`.

### 2.7 Implications (my reading; recommendations, not measurements)

1. Test seed for the rewrite: `tests/e2e/core` + `tests/fakes` + `tests/contracts` (as a contract
   suite over the rewrite's storage) + `tests/conformance/persistence` + the §1.6 fixtures. That is about
   400 test files that drive hermes through argv, stdio, HTTP and the filesystem. Everything else, about 8,900
   files and 1.86M lines, can go once the seed passes. Hypothesis is not a dependency today
   (`grep -rn hypothesis pyproject.toml` is empty), so it has to be added.
2. Plugin boundary: the bundled tree's 676 crossings show that "plugin" is a folder convention, not
   isolation. The rewrite can treat bundled backends and platforms as core modules behind a small
   registry. The real compatibility surface is `plugin_api.json` (216), `ctx` (71) and hooks (51), for
   catalog plugins.
3. `plugin-catalog/` is a dataset with policy and CI around it, not code to rewrite. Keep the format
   and the loader contract (SHA pin, kill list, capability declarations).
