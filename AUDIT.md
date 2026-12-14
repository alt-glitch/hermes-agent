# Auditing the rewrite

This page is for anyone checking this branch from a fresh clone: a person or an agent, on any machine. It says what
the rewrite is, where the evidence is, which documents are out of date, and how to run every check.

## What the rewrite is

Hermes Agent rewritten from first principles on branch `rewrite/first-principles`. The original, called `main`
here, is commit `770108ef16`, which is in this branch's history. The goal, from [GOAL.md](GOAL.md): build the Hermes
an experienced team would write today, knowing what years of real use and fixes have taught. An existing user should
be able to bring their home directory, open the new desktop app and carry on working. A contributor should find an
obvious, idiomatic example to follow for the next feature. Every in-scope workflow must work 1-to-1 for an existing
user. Scope is narrowed only where the operator decided so (Portal is the only desktop layout, the web dashboard is
omitted, ACP is frozen, and the other cuts listed in GOAL.md and `docs/rewrite/notes/SPEC-v1.md` section 6).

## Where the truth lives

Documents can lag. The code, the tests, the contracts and the formal models are what the checks below run.

| What | Where |
|---|---|
| Code | `src/hermes/` (Python: core, store, pm, model, tools, agent, cli, rpc, gateway, cron, services), `apps/` (desktop, terminal UI, Tern, setup), `packages/`, `sdk/python/` (plugin SDK), `plugins/` |
| Tests | `tests/property/` (generative tests, many mined from `main`'s fix history), `tests/differential/` (the same input through `main` and the rewrite, outputs compared), `tests/integration/`, `tests/e2e/`, `tests/live/` (opt-in, real model); TypeScript tests under `apps/*/tests` |
| Contracts | `contracts/`: what `main` does, captured by running it at `770108ef16` and never edited. `contracts/intended/` holds the files where the rewrite differs on purpose; `contracts/intended/REASONS.md` says why for each |
| Formal models | `formal/<model>/` (TLA+): each model's old design must fail and its new design pass, as `expect.tsv` says. `formal/INVARIANTS.md` lists the invariants |
| Parity ledger | `scripts/parity/ledger.py` writes `PARITY.md` and `PARITY.json`: every user-facing feature of `main` and whether a comparison proves it |

## Reading order

1. [GOAL.md](GOAL.md): the goal and how to make tradeoffs.
2. [contracts/intended/REASONS.md](contracts/intended/REASONS.md): every intended difference from `main`, with its
   reason.
3. `docs/rewrite/notes/SPEC-v1.md`: the work list. Section 6 records the operator's decisions.
4. `docs/rewrite/notes/harness-ledger.md`: the harness invariants (68 rows) and whether each holds and is proven.
5. Dated audits: `docs/rewrite/audit-1213/` (read-only audit of 2026-12-13; start with `intent.md` and `critic.md`)
   and `docs/rewrite/harness-1213/` (the harness audit by theme). Each describes the revision named in its header,
   so recheck before relying on a finding.
6. `docs/rewrite/notes/plans/<workstream>.md`: each workstream's checklist. Its merge points, with the checks each
   passed, are at the top. `docs/rewrite/notes/QUEUE.md` is the running log.
7. `docs/rewrite/decisions.tsv` (copy of the root [decisions.tsv](decisions.tsv)) and [DECISIONS.md](DECISIONS.md):
   the decision log up to 2026-12-11.
8. The operator's own words: `docs/rewrite/codex-supervisor/prompts.md` (every prompt, in order),
   `docs/rewrite/notes/operator-*.md`; and the earlier supervisor's handoff and progress reports beside `prompts.md`.

The notes under `docs/rewrite/` were written on the machine where the work runs, and their paths name it. Read
`_refs/notes/X` as `docs/rewrite/notes/X`, `_refs/tmp/audit-1213/` as `docs/rewrite/audit-1213/`,
`_refs/tmp/harness-1213/` as `docs/rewrite/harness-1213/`, and `_refs/hermes-baseline` (or "the baseline") as
`main` at `770108ef16`. Their `n.sh` and `b.sh` wrappers correspond to `scripts/audit/env.sh` here and to the
`b.sh` that `scripts/audit/main-setup.sh` writes. Private names (machines, homes, profiles) are replaced by
placeholders.

## Root documents that are partly stale

Rechecked against the 2026-12-13 audit of intent (`docs/rewrite/audit-1213/intent.md`, section 2) at `ce4cc541d0`.
Where these disagree with GOAL.md or SPEC-v1.md, those two win.

| Document | Stale part | Why |
|---|---|---|
| [GOAL.md](GOAL.md) | Its pointers to WORK_SPEC.md and RELEASE.md as the work list | The current work list is `docs/rewrite/notes/SPEC-v1.md`. The goal itself is current |
| [WORK_SPEC.md](WORK_SPEC.md) | Section 1 (a recovery guide dated at `beefe6c19f`; it says so) and the gap list "visible at `8cd85e4cc7`" | Written before the 2026-12-13 audit. It also omits the operator's rule that no test mocks the project's own code. Its rules on references, libraries and regressions still hold |
| [RELEASE.md](RELEASE.md) | Every measured number | Its "measured checkpoint" `4ce4e89c1d` is from 2026-12-12; later results are in the workstream plans |
| [ARCHITECTURE.md](ARCHITECTURE.md) | "`hermes.core` ... Standard library only" (line 29); "Nothing is carried over from the original code" (line 22); the layer table's package names (lines 53-57) | Written 2026-12-10, before the operator's directions to keep `main`'s libraries and reuse presentation markup. `hermes.core` imports ruamel, truststore, psutil and dotenv. The enforced layers are in `scripts/lint/boundaries.toml` |
| [DECISIONS.md](DECISIONS.md) | P1 "keep both desktop shells" (line 103), P2 "`hermes dashboard` stays" (line 104), section 6's progress measure (line 131), section 7's placeholders (line 138) | The operator later chose Portal only and omitted the dashboard (GOAL.md). The later dated sections are current |
| [decisions.tsv](decisions.tsv) | Ends at 2026-12-11 | Later decisions are in SPEC-v1.md section 6 and the workstream plans |
| [PARITY.md](PARITY.md) | Its figures | Generated 2026-12-11 from an older test run. Regenerate it as below |

## Running the checks from a fresh clone

### What the machine needs

Linux (macOS is untested) with: git, [uv](https://docs.astral.sh/uv/) (it fetches Python 3.14), Node.js 26 or later,
pnpm 12 (`>=12.15.0 <13`), [just](https://just.systems), bun 1.4 (TypeScript tests and type counts), a C and C++
toolchain with make (pnpm builds `node-pty`), Java 11 or later (formal models; checked with Temurin 21), and network
access for the first run: PyPI and the Python download (uv), the npm registry and the Electron binary (`just
install`), `tla2tools.jar` from GitHub, and, only for the comparisons with `main`, `main`'s own pinned tools
(several GB).

### The static checks and formal models

```sh
git clone --branch rewrite/first-principles https://github.com/alt-glitch/hermes-agent.git
cd hermes-agent
uv sync --frozen --all-extras --group dev --python 3.14.9
just install
mkdir -p .tools && curl -fsSL -o .tools/tla2tools.jar \
  https://github.com/tlaplus/tlaplus/releases/download/v1.8.0/tla2tools.jar
just audit
```

`uv sync` needs `--group dev`: the project installs no dependency group by default, and the dev group holds pytest,
ruff and ty. `--python 3.14.9` is the interpreter `main` pins; any 3.14 works for the checks, but `hermes version`
prints the patch release, so one comparison with `main` differs on another one. `just audit` (`scripts/audit/run.sh`)
prints one line per check and exits non-zero when a gated check fails or could not run (`SKIP ... NOT RUN` says
what is missing). Logs stay in the directory it names (set `AUDIT_LOGS` to choose it).

| Line | Check | Gate |
|---|---|---|
| `ty` | `ty check src` | no error |
| `ruff` | `ruff check src --select F,I001,TID251` | no finding |
| `ruff-all` | `ruff check` under `pyproject.toml`'s full selection, counted | reported; `slop` ratchets it |
| `boundaries` | `scripts/lint/boundaries.py`: no import past another package's `__all__` or up a layer | no finding |
| `patterns` | `scripts/lint/patterns.py`: the agent-loop patterns that must not exist | no finding |
| `slop` | `scripts/lint/slop.py --check`: the operator's slop kinds per package against `slop_baseline.json` | no count above baseline |
| `py-types` | `scripts/lint/py_types.py --check`: casts, `Any` and the other type counts per package | no count above baseline |
| `wire-contract` | `python -m hermes.rpc.typescript --check`: `packages/wire/src/contract.ts` matches the method table | fresh |
| `config-views` | `scripts/core/config_views.py --check` | fresh |
| `contracts` | `scripts/contracts/capture.py check`: the rewrite's help text, outputs, model requests, database schemas and home layout against `main`'s captures | reported (files still differ) |
| `typecheck`, `lint`, `fmt-check` | `just typecheck` (tsrs), `just lint` (oxlint), `just fmt-check` (oxfmt) | exit 0 |
| `ts-types` | `scripts/lint/ts_types.ts`: casts, lint suppressions and the other TypeScript counts against `ts_types.baseline.json` | reported (above baseline); every row over is listed |
| `formal` | `formal/run.sh`: every model's runs give the verdicts in its `expect.tsv` | exit 0 |

Set `JAVA` and `TLA2TOOLS` to use other copies. `v1.8.0` is TLA+'s rolling release; the models were checked with
its build of 2026-12-06 and with the 2026-12-14 download. `v1.7.4` is too old (no `-noGenerateSpecTE`).
`just audit --no-formal` skips the models.

### The full Python suite

```sh
python3 scripts/test/shards.py --jobs 6 --wrapper scripts/audit/env.sh --homes /tmp/hermes-suite-1
```

Each shard is one pytest process with its own `HERMES_HOME` under `--homes`; nothing touches `~/.hermes`. The
summary lists every failure, the totals and why tests were skipped. Without `--main`, every comparison with `main`
is skipped and the summary says so. To run one file: `BENCH_HOME=$(mktemp -d) scripts/audit/env.sh .venv/bin/python
-m pytest tests/property/test_agent_cache_prefix.py`.

### Comparisons with `main`

```sh
scripts/audit/main-setup.sh ../hermes-main      # once: main at 770108ef16, provisioned by main's own setup
python3 scripts/test/shards.py --jobs 6 --wrapper scripts/audit/env.sh \
  --main ../hermes-main/hermes-baseline --homes /tmp/hermes-suite-2
```

`main-setup.sh` clones `main` from this checkout, runs `main`'s `setup-hermes.sh --runtime-only --test-environment`
with `HERMES_HOME=../hermes-main/baseline-home` (network, several GB, a few minutes), and writes
`../hermes-main/baseline.env` and `../hermes-main/b.sh`. It prints the variables below; `shards.py --main` sets the
first four itself. To run one comparison file by hand, export those four and use the wrapper as above. With
`HERMES_MAIN` set, `scripts/audit/env.sh` also puts `main`'s tool store (its python3, node, ripgrep, FFmpeg) first
on `PATH` and in `HERMES_RUNTIME_DIR`, so both sides see the same tools: the system prompt names the Python
toolchain it finds, and a different `python3` alone makes the two prompts differ.

| Variable | Read by | Value | Unset |
|---|---|---|---|
| `HERMES_MAIN` | tests that build fixtures from `main`'s tree | `../hermes-main/hermes-baseline` | skipped |
| `HERMES_BASELINE` | `tests/differential/baseline.py` and the tests that run code in `main`'s interpreter | `'../hermes-main/b.sh <main venv>/bin/python'` (a command prefix) | skipped |
| `HERMES_MAIN_BSH`, `HERMES_MAIN_BIN` | `tests/differential/oneshot.py` (`hermes -z` through both) | `../hermes-main/b.sh`; `<main venv>/bin/hermes` | skipped |
| `HERMES_MAIN_ANTHROPIC_SITE` | `test_model_recovery_vs_main.py` | a site directory holding `main`'s optional `anthropic==0.125.0` | those cases skipped |
| `HERMES_WEB_SDKS` | `test_tools_web_vs_main.py`, `test_tools_image_vs_main.py` | a `uv pip install --target` directory with the vendor SDKs `main` installs on demand (exa-py, parallel-web, firecrawl-py, fal-client) | the exa, parallel, firecrawl and fal cases skipped |
| `HERMES_TEAMS_SITE` | `test_platform_teams_vs_main.py` | the Teams SDK `main` installs on demand | skipped |
| `HERMES_OFFICIAL_PLUGINS`, `HERMES_LABS_PLUGINS` | the plugin ports' comparisons | checkouts of NousResearch/hermes-official-plugins and hermes-labs-plugins | skipped |
| `HERMES_BRIDGE_SANDBOX` | `test_services_update_bridge.py`, `test_gateway_update_crossing.py` | a prepared update sandbox (see the file) | skipped |
| `HERMES_MAIN_HOME`, `HERMES_CONFIG_FIXTURES`, `HERMES_STATE_FIXTURES`, `HERMES_BOARD_FIXTURES` | fixture builders | a directory built by an earlier run | built in the run |
| `HERMES_API_CAPTURES` | `test_gateway_api_sessions_vs_main.py` | where `main`'s answers are written for reading | beside `HERMES_MAIN` (`<dir>/tmp/gateway-api/captures`) |
| `HERMES_LIVE=1` | `tests/live/`, `tests/integration/test_agent_live.py`, `tests/e2e/test_cli_repl_live.py` | real model calls with an OpenRouter key | skipped |
| `HERMES_TEST_NETWORK=1`, `HERMES_TEST_SETUP`, `HERMES_TEST_IMAGE` | packaging tests | downloads; a built setup app; a Docker image tag | skipped |

Some comparisons need more than `main` and skip on another machine, each naming what it needs: the Discord, Slack,
Telegram, Matrix and Google Chat rows of `test_platform_capabilities_vs_main.py` and `test_platform_discord_vs_main.py`
(SDK sites `main` installs on demand, built on the work machine), `test_services_model_vs_main.py` and
`test_services_setup_vs_main.py` (records captured there, whose paths are on screen), `test_cron_cli_vs_main.py`
(captured homes and transcripts), `test_model_vision_vs_main.py` (`main`'s models.dev cache) and
`test_stock_cli_surface_equals_the_old_code` (cua-driver in the runtime store; `main-setup.sh` provides it).
The gateway comparisons that build `main` homes (`tests/differential/main_home.py`) install `main`'s Telegram and
Matrix SDKs beside `HERMES_MAIN` on first use (network).

### The parity ledger

```sh
.venv/bin/python scripts/parity/ledger.py --check                     # the ratchet, without test results
.venv/bin/python scripts/parity/ledger.py --results /tmp/hermes-suite-2 --plans docs/rewrite/notes/plans
git diff --stat PARITY.md PARITY.json
```

The second command rewrites `PARITY.md` and `PARITY.json` from that suite run. Use a full run with `--main`: a row
the ratchet holds whose test was skipped or not run counts as no longer proven, and the command then lists those rows
and exits 1 (the ratchet itself is kept unless `--accept-loss` is given).

### The TypeScript tests

```sh
mkdir -p /tmp/hermes-ts/desktop /tmp/hermes-ts/tui
export DESKTOP_TEST_TMP=/tmp/hermes-ts/desktop HERMES_TUI_JUDGE_ROOT=/tmp/hermes-ts/tui
just desktop test
just tui test
bun --no-install test apps/tern/tests
```

The two variables choose where the desktop and terminal UI tests write; their defaults name a directory on the
machine where the work runs. `just check` runs these after the static checks, but at this revision it stops at
`just types` (the `ts-types` line of `just audit`), which is above its baseline.

## How these instructions were checked

On 2026-12-14, on Linux, in a sandbox that hid the machine the work runs on (its reference trees, the original
checkout and `~/.hermes`), from a fresh clone of this branch:

- `uv sync`, `just install`, the jar download and `just audit`: every gated line passed.
- `main-setup.sh` provisioned `main` in about three minutes from cold caches.
- `tests/differential` and the test files that name the work machine's paths, without `main`: every comparison
  skipped with a reason; nothing failed.
- The 36 comparison files that read optional extras plus the CLI slash and session-row files, with `--main` and no
  extras (`TMPDIR=/tmp`): 536 passed, 189 skipped (each naming what it needs); three tests that build a `main`
  home errored and now skip, naming the SDK sites they need. Eight cases differed: seven
  scenarios of `test_cli_slash_vs_main.py` and one of `test_slash_gateway_vs_main.py`, all because the rewrite's
  banner lists the `computer_use` toolset where this `main` did not. That is not resolved; on the work machine
  those cases are judged against its own `main`.
- The TypeScript tests with the two variables set: desktop 608 passed, terminal UI 196 passed.

The full Python suite was not run in the sandbox, with or without `main`. Known at this revision, not caused by the
setup: `contracts` reports 484 of 497 files matching, `ts-types` has rows above its baseline, and one Tern test
fails ("a low disk reminder stays in the dock until the profile accepts a choice").
