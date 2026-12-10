# Decisions

The decision trail for the first-principles rewrite on branch `rewrite/first-principles`.
The row-by-row log is `decisions.tsv` (one row per decision, append-only). This file is the
readable summary: what was decided, why, and where the evidence is.

The original code is commit `770108ef16`. Every "before" number below was measured on a
frozen checkout of that commit.

## 1. Definition of done

The rewrite is done when all of these hold on this host, checked by the commands named:

| # | Predicate | Check |
|---|---|---|
| D1 | Every user-facing contract captured from the original code is reproduced | `scripts/contracts/capture.py check --hermes <rewrite>` prints `PASS` |
| D2 | Source lines are at most half of the baseline | `scripts/metrics/loc.py` source row ≤ 1,149,946 |
| D3 | Each measured hot path is faster, with the limiter named | `scripts/metrics/bench.py`, alternating runs, both trees |
| D4 | Every mined bug class has a property test that fails on a broken variant | `tests/property`, the `*.prop.test.ts` suites |
| D5 | Every modeled invariant passes TLC, and each counterexample found in the old code is replayed against it | `formal/run.sh` |
| D6 | The product boots and its integration and end-to-end tests pass | `just test` |

A predicate that is not met at hand-off is reported as not met, with the gap measured.

## 2. Baseline

### Lines (tracked files, `scripts/metrics/loc.py 770108ef16`)

| Kind | Lines | Files |
|---|---:|---:|
| source | 2,299,893 | 8,115 |
| test | 2,817,900 | 13,698 |
| docs | 472,899 | 1,573 |
| data | 338,504 | 3,440 |
| total | 5,929,196 | 26,826 |

Largest source areas: `apps/desktop` 818,175; `hermes_cli` 371,329; `agent` 182,859;
`gateway` 155,042; `plugins` 90,220; `scripts` 89,465; `tools` 87,054; `ui-tui` 86,368;
`optional-skills` 66,965; `web` 59,113; `persistence` 57,468; `tui_gateway` 55,789.

Product Python is 1,233,331 lines, of which 842,888 are code, 151,723 docstrings and
80,028 comments (measured with `ast` and `tokenize`).

### CLI cold start (median of 7 alternating runs, warm page cache)

| Case | Baseline | Note |
|---|---:|---|
| `python -c pass` | 10 ms | the interpreter floor on this host |
| `hermes --version` | 175 ms | |
| `hermes --help` | 357 ms | |
| `hermes config path` | 378 ms | |
| `hermes sessions list` | 499 ms | |
| `hermes gateway status` | 933 ms | |
| `hermes status` | 1,249 ms | |
| `hermes prompt-size` | 2,637 ms | builds the system prompt and tool schemas |

The machine was loaded (load average 4.9 on 24 threads) when these were taken. The final
table is re-measured on a quiet machine with both trees alternating.

The ceiling for a Python entry point is the interpreter floor: `--help` cannot be more
than about 35 times faster than 357 ms while it starts CPython.

## 3. How parity is proven

The old test suite (2.06M lines) imports internal modules and patches them, so it cannot
judge a restructured codebase. Parity is proven three ways instead:

1. **Contract snapshots** in `contracts/`, captured from the original code by running
   only the `hermes` command (`scripts/contracts/capture.py`): the `--help` text of every
   command, the output of deterministic commands, the SQLite schema, the home layout.
2. **Model-facing snapshots**: the system prompts and `tools[]` arrays the original code
   renders, and the provider wire payloads.
3. **Differential runs**: generated inputs go to the same function in both trees while
   the baseline checkout is available.

## 4. Sections filled in as the work lands

- Architecture decisions
- Conflicting systems and how each was reconciled
- Misaligned features fixed toward their intent
- Bug classes mined and their property tests
- Formal models, invariants proved, counterexamples found in the old code
- Deleted files and directories
- Broken plugin contracts
- Justified unit tests (none so far)
- Final before and after tables
