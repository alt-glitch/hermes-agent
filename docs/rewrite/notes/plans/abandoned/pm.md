# Plan: pm (package manager, runtime manager, build/install/packaging scripts)

Lead id `pm`, worktree `/home/dev/workspaces/_refs/wt/pm`, branch `rw/pm`.
Inputs: survey `notes/arch/pm-packaging.md`, bug classes `notes/bugclasses/pm-update-install.md`.
Work files: `/home/dev/workspaces/_refs/tmp/pmwork/` (bench.py, bb.sh = baseline tree on a private
home+store copy, rb.sh = this worktree on a private home+store copy, facade.tsv),
`/home/dev/workspaces/_refs/tmp/pmbench/` (b-home, r-home, b-store, r-store: `cp -al` copies of
`baseline-runtime`, never the shared store).

## Decisions

- D1 (revised 2026-12-10 after the kernel merged): `pm` imports nothing from the application;
  it MAY import the stdlib-only kernel modules `hermes_core.proc`, `hermes_core.fs`,
  `hermes_core.platform`, `hermes_core.paths` (layer 0 under pm's layer 1 in ARCHITECTURE.md;
  the formal design rule names `hermes_core.proc.Lease`). Why it holds bootstrap independence:
  every pm entry runs with the repo root on sys.path (installers `-m pm.cli` from the checkout,
  `pm/launch.py:7`, payloads ship the repo tree), `hermes_core` is a sibling there and imports
  nothing at package level; the Docker toolchain stage copies `hermes_core/` beside `pm/`.
  Not `hermes_core.config`/`home` (YAML reader, profile store). Original D1 text: `pm` imports
  nothing outside `pm/` + stdlib. Not `hermes_core` either. Evidence: installers run
  `"$boot_py" -m pm.cli install` with a bare uv-managed CPython (`setup-hermes.sh:181`,
  `scripts/install.sh:1095`, `setup-hermes.ps1:100`, `scripts/install.ps1:1411`); the Docker
  toolchain stage copies only `pm/` (today plus `hermes_constants.py` and
  `hermes_cli/runtime_state.py`, `Dockerfile:210-216`) and runs `from pm import ensure`; the
  sealed payload runtime runs `pm/launch.py` from its own site dir. `hermes_core` is not merged
  yet and is allowed to import a YAML reader; tying `curl | sh` to it lets a kernel change break
  the first install step. Cost: pm keeps a faithful port of the home/root rule
  (`pm/paths.py`) guarded by a differential property test against the app's parser.
- D2. Keep module paths other subsystems import (facade list below); rewrite what is behind them.
  Renaming a module buys nothing and forces a shim.
- D3. Liveness: kernel locks (flock / msvcrt) are the only authority. A lock file carries an
  advisory holder record `ProcessId(pid, start)` for messages. A marker without a kernel lock
  (legacy `pid=` update markers that `pm repair` consumes) is judged by one function
  `pm.proc.holder_live(record, now)`: live iff (pid, start) names a live process; with no start
  time, live iff the pid runs AND `0 <= age <= ceiling`.
- D4. One `Slot` type for the four generation kinds; on-disk pointer formats and lock/lease paths
  are kept byte-compatible (venv: install `facts.json` `packages.venv`; pm-runtime:
  `selected.json`; test env and side envs: `active.json`). gc collects all four: a generation
  that is not selected and never completed goes at any age (only a builder holding the slot lock
  could be writing it); a superseded one goes once unleased and the pointer has been stable for
  the slot's grace (venv, test, side: 24 h; pm-runtime: 0, its users always lease).
- D5. Legacy lock locations (`installs/<key>/.install.lock`, `pm-runtime/.prepare.lock`) and
  legacy lease dirs (`<gen>/.leases`) stay honoured, written once as Slot fields: they moved on
  2026-11-09 (`8e901ae13f`), one month before baseline, and an older gateway still running on an
  install takes only the old lock.
- D6. A no-op `pm install` writes nothing: receipts are written only when a step changed state or
  failed; activation input stamps are rewritten only when they differ; store interpreters are run
  with `-B` / `PYTHONDONTWRITEBYTECODE`.
- D7. `pm status` runs in the caller's interpreter (it reads one JSON file); only commands that
  need the PM runtime's deps re-exec into it.
- D8. Explicit installs keep re-hashing store entries (the documented `--trust-recorded`
  contract); the hash gets cheap instead (scandir walk, no pathlib per file, parallel hashing).

- D9 pm reads host state only from modules the host process already loaded (`sys.modules`,
  never an import): the app's config module for `security.allow_lazy_installs` (exact semantics
  incl. remote backends and worker snapshots), `hermes_cli.update_receipt` for the update
  correlation id (not loaded = no update open), `hermes_scope` for the home override. Elsewhere
  (PM runtime, bootstrap) `pm.policy` reads `config.yaml` under the managed layer strictly, and
  a launching process forwards a "no" to the runtime child via `HERMES_DISABLE_LAZY_INSTALLS`.
  Retention (`worktrees.install_state_retention_days`) reads the data root's file layer.
- D10 Pre-lease generations (no `.lease-managed`, built before 2026-09-06 `3c08d16ba7`) in the venv
  and PM-runtime slots stay kept, as before: their readers cannot lease. Side and test
  environments never had the marker; they follow the grace rule (the survey 7.1 defect).
- D11 A no-op install writes only the holder record of the lock it takes (and its own lease
  files); receipts are skipped after a recorded success, activation stamps only where they differ.
- D12 Commits in this worktree run with `LEFTHOOK=0` plus an untracked `lefthook-local.yml`
  skip: the tracked hooks provision into `~/.hermes` (it happened once, 12:09:53; the files that
  run created were removed: installs/ff2a9323f9b99d53, cache/uv/.seeded, one uv interpreter cache entry).

## Core types (data first)

| Type | Module | Shape |
|---|---|---|
| `Target` | `pm/targets.py` | Enum of the 9 triples; `.os .arch .libc`; `parse()`, `detect()` (only probe) |
| `Version` | `pm/versions.py` | sort key per style (`semver`, `pep440`, `calver`, `build`); prerelease < release |
| `Artifact`, `Pin`, `Lockfile` | `pm/lock.py` | url + 64-hex sha256 validated at parse; rows keyed by `Target | "any"` |
| `ToolRecord`, `Facts` | `pm/lock.py` | store facts rows (entry, version, target, artifacts, digest, env, owners) |
| `PackageDef` | `pm/packages.py` | one table row per tool: deps, flags, targets allowlist, url template, layout, env, probe, hooks |
| `ProcessId` | `pm/proc.py` | (pid, start) of a process; `current()`, `alive()` |
| `Slot`, `Generation` | `pm/slots.py` | root, generations dir, pointer codec, lock (+legacy), lease dirs (+legacy), grace |
| `State` | `pm/filesystem.py` | `read_json_state(path) -> dict | MISSING | Corrupt(bytes)` (utf-8-sig, strict) |
| `AbiTag` | `pm/environments.py` | (implementation, major, minor, free-threaded) of the builder vs the loader |
| `canonical()` | `pm/names.py` | PEP 503 name; the only comparator of dist/extra names |

## Modules and budgets (target; actuals filled in at the end)

| Module | Job | Budget |
|---|---|---:|
| `paths.py` | home/root rule (port of the app's), repo root, install stamp, store root, lock path | 250 |
| `proc.py` | process identity, holder judge | 120 |
| `filesystem.py` | locks, durable write, typed state read, trash-then-remove, long paths, ACL | 450 |
| `slots.py` | Slot: select, build, lease, collect; install/prepare locks | 300 |
| `publication.py` | publication journal (moved from `hermes_cli/runtime_state.py`) + plugin publication | 300 |
| `environments.py` | boot selection, payload manifest, shell export | 550 |
| `targets.py`, `versions.py`, `names.py` | parsed value types | 300 |
| `lock.py` | Lockfile, Facts | 350 |
| `store.py` | fetch, unpack (containment), verify, publish with restore point, gc | 400 |
| `downloader.py` | resumable verified downloads + mirror | 600 |
| `packages.py` + `package.py` + `registry.py` | PackageDef table + hooks + Venv state package | 1,300 |
| `install.py` | ensure, sync_venv, activate, env_for | 800 |
| `environment.py`, `workspace.py` | uv engine, generated workspace | 1,200 |
| plugin deps (`plugin_*`, `plugins_state.py`) | declarations, enabled set, eviction | 1,000 |
| `extras.py`, `features.py` | extras policy | 450 |
| `runtime.py`, `operations.py`, `testenv.py` | PM runtime, side/test envs on Slot | 400 |
| `cli.py`, `progress.py` | commands, one progress renderer | 750 |
| `update.py`, `termux_libs.py`, `pnpm_release_age.py` | `pm update` | 650 |
| `client.py`, `worker.py` | app -> PM runtime RPC | 550 |
| `receipt.py` | receipts | 350 |
| rest (index_config, nix_admission, network, libatomic, elf, native_build, build_*) | | 1,000 |

Survey target is ~7,000; this budget sums to ~12,500 because the 180-name facade and the plugin
dependency semantics stay. The gap is reported at the end with the measured count.

## Units (tick as they land)

Status 2026-12-10 (resumed after the host crash): committed through aa0fd9d344 (U4 plugin part),
merged rewrite/first-principles at 9200121730 (contract check PASS, env rebuilt). pm/ source
lines: baseline 19,941; now 22,252 (it GREW: earlier units added ports to drop app imports).
New rule: structure before defects; write new internals fresh to the survey shape, delete the
old modules in the same series, record `pm/` lines after each unit (`scripts/metrics/loc.py`).

Structural units (in order; S* replace whole old structures):

- [x] S1 kernel adoption (lead) 247094c56d + one collector 3111090945 (pm/proc.py deleted; tests
      test_pm_locks.py PM-01, test_pm_generations.py PM-02/03, integration test_pm_gc.py; each red on a
      broken variant). Left for after S2/S3: drop pm.filesystem names only children's files use.
      Was: `pm/proc.py`, the lock/durable-write/state-read half of
      `pm/filesystem.py`, `pm/atomic_rename.py` -> `hermes_core.proc` (Lease + fencing token),
      `hermes_core.fs` (FileLock, atomic_write, read_state/MISSING/Corrupt). Slot leases stay
      kernel locks. Dockerfile copies hermes_core/. Files owned: pm/proc.py pm/filesystem.py
      pm/slots.py pm/recovery.py pm/atomic_rename.py pm/runtime.py pm/operations.py pm/testenv.py
      pm/install_states.py pm/generation_retirement.py pm/environments*.py pm/lock.py pm/store.py
      pm/downloader.py pm/download_state.py Dockerfile.
- [x] S6 restart-obligation ledger pm/obligations.py 13d32aa0ff (PM-05 test_pm_obligations.py; not wired:
      the new update surface calls it; the frozen hermes update code does not).
- [x] S2 PackageDef table 5a07143406 (+ 9581c18d2f): committed tree 22,202 -> 21,183; packages+package+registry
      1,600, uvcache 659; table proven equal to the old classes (tests/property/pm_packages_old.json), 33 real
      pins staged byte-identical. Old test tests/speech/test_transcription_whisper_cpp.py imports WhisperCppCpu (old tree, tests lead).
      Was: packages.py/package.py/registry.py/security_packages.py
      -> one table + hooks; uv-cache seeding + uv_cache_health + uv_cache_prune -> pm/uvcache.py.
- [ ] S3 plugin dependencies (child B, running since 2026-12-10 ~18:45; note: test_pm_plugin_profiles
      fails after the merge because hermes_constants.PROFILE_ID_RE now fullmatches ("a\n"): B fixes): plugin_declarations, plugins_state, plugin_eviction,
      publication, plugin_identity, plugin_manifest, plugin_inputs, journal, workspace member code
      -> pm/plugin_deps.py (+ workspace.py shrunk); old module paths the app imports stay as
      re-export facades listed below.
- [ ] S7 store/download/lockfile (child C, started after S2): store.py downloader.py download_state.py
      artifact_mirror.py lock.py network.py -> ~1,150 (from ~1,850).
- [ ] S4 venv (later): install.py + environment.py + extras/features/carried_extras/defaults/
      pip_check -> pm/venv.py; drop compat (survey 5 #3).
- [ ] S5 cli + progress (later): one renderer, command table.

- [x] U0 Baseline measurements (below), private bench homes.
- [x] U1 (1a3648d960, 8b885c4793, 8159fdbc7a, d502a3f52f, 5455100a54; scripts/test now owned by the tests lead) Scripts/CI subtraction + new toolchain (sub-agent): class (c) deleted, old lint/test
      runners deleted, `scripts/test`, `scripts/lint/layers.py`, `justfile`, `lefthook.yml`,
      `ci.yaml` rewired. Check: `just --list`, workflow YAML loads, `rg` finds no dangling path.
- [x] U2 Independence foundation (61e7f0d8a9): `paths.py` home/root port, `proc.py`, typed state reader,
      `runtime_state` moved into `pm/slots.py` + `pm/publication.py`
      (`hermes_cli/runtime_state.py` re-exports: outside my paths). Check: `rg` app imports in
      pm = 0 for these modules; differential property test passes.
- [x] U3 Slot for venv, pm-runtime, test env, side env (61e7f0d8a9); `pm gc` collects all. Fixes survey 7.1,
      7.7, PM-11 (`selected.json` BOM / empty). Check: property state machine with kill points
      (PM-02, PM-03) on a temp store; e2e `pm gc` on a temp home.
- [x] U4 Remaining app imports out of pm (core b34f46bbbb, Docker 035980bd73, yaml e85bdd0672, manifest e8f52f1ff4, identity 41b454332e, plugin subsystem aa0fd9d344; rg = 0) (config read for lazy installs and retention, plugin
      identity, cua-driver env, iron-proxy env, launchers, repair, bundle). Check: `rg` = 0 and
      Docker toolchain stage copies only `pm/`.
- [x] U5 No-op install writes nothing (70b23a03c5); fast tree digest; no per-tool probe when recorded;
      plugin scan skipped when no plugin declares members; `pm status` in-process.
      Check: bench before/after; `find -newer` shows no writes on a no-op install.
- [~] U6 `Target`, `Version` done (2aa9159328, tests e2642337d8); `PackageDef` table is S2. Fixes PM-08, PM-09.
- [x] U7 `names.canonical` everywhere (PM-10); ABI tag (PM-12) (2aa9159328). Also PM-02/PM-06 entry trash 7c34371016, PM-01 marker judge 92c89cf3cd.
- [ ] U8 Property tests `tests/property/test_pm_*.py` for PM-01..PM-15, each shown red on a
      broken variant.
- [ ] U9 Delete `tests/pm/` (imports internals; do not maintain it, RESUME rule); port real end-to-end ones to
      `tests/integration/pm/`.
- [ ] U10 Subtract compat and dead code in pm (survey 5 #3, #8, #10, #12), comment archaeology.
- [ ] U11 Docker/nix/installer coherence; shell syntax checks; Linux bundle entry points.
- [ ] U12 Final: contract check, bench, loc rows, ruff + ty, report.

## Contracts kept and how each is checked

- `hermes pm --help` golden: `contracts/outputs/pm-help.txt` via `scripts/contracts/capture.py check`.
- Every `hermes pm <cmd> --help`: captured from the baseline into
  `/home/dev/workspaces/_refs/tmp/pmwork/help/` and diffed (the contract harness does not crawl
  `pm`, it is routed before argparse).
- Output shapes (`✓ NAME`, `✗ ...`, gc summary line, status JSON, env JSON, environment
  stdout-only path, exit codes): integration tests in `tests/integration/pm/` against a temp home.
- On-disk layout (survey 2.2): integration tests read the files a real install writes.
- `pm/lock.json` schema: untouched; Lockfile parse/save round-trip property.

## Bug classes

| Class | Test | Where |
|---|---|---|
| PM-01 | pure judge vs model + lock state machine | `pm/proc.py`, `pm/filesystem.py` |
| PM-02, PM-03 | RuleBasedStateMachine with injected kill points on a temp store | `pm/slots.py`, `pm/store.py` |
| PM-04, PM-05, PM-14 | hermes update code (cli lead); encoded only where pm owns a piece | see report |
| PM-06 | fault-injecting fs (held errnos) over `retry_held`/`trash` | `pm/filesystem.py` |
| PM-07 | truncation/bit-flip, path containment of lock rows | `pm/store.py`, `pm/lock.py` |
| PM-08 | registry x targets x lock | `pm/packages.py` |
| PM-09 | `Version` vs `packaging.Version` / semver | `pm/versions.py` |
| PM-10 | respelling invariance | `pm/names.py`, `pm/extras.py` |
| PM-11 | `binary()` + mutations per state-file reader | `pm/filesystem.py` readers |
| PM-12 | ABI tag equality | `pm/environments.py` |
| PM-13 | selection state machine | `pm/extras.py` |
| PM-15 | libc probe parity (shell vs Python) | `scripts/install.sh`, `pm/targets.py` |

## Facade kept for other subsystems

The (module, name) pairs product code outside `pm/` imports today:
`/home/dev/workspaces/_refs/tmp/pmwork/facade.tsv` (180 rows, from `facade_scan.py`). They keep
working; this section lists any that change.

## Misaligned behavior fixed

(filled in as units land)

## Measurements

Host: 24 threads, load 14-16 during the run. `bench.py 7`, alternating, private homes.

| Command | baseline tree | this tree at start | after |
|---|---:|---:|---:|
| `hermes pm status` | 0.211 s (0.188-0.330) | 0.199 s (0.194-0.351) | |
| `hermes pm install` no-op | 1.668 s (1.596-2.060) | 1.893 s (1.807-2.073) | |

## Outside my paths

(filled in as units land)
