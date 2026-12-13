# Audit: shipping, verification health and loose ends (key `ship_quality`)

Head audited: `1c755887ac` (2026-12-12 16:10 UTC) on `rewrite/first-principles`. Reference main: `_refs/hermes-baseline` at `770108ef16`. Shipping does not depend on the Portal redesign, so I used the baseline and did not need the newer main checkouts. Audit date 2026-12-13. Scratch: `_refs/tmp/audit-1213/ship_quality/`. Labels: **V** = verified (I ran it or read the code during this audit), **R** = reported (a document or log, path given), **I** = inferred.

Nothing in the main checkout, its worktrees or the baseline was modified. One side effect to disclose: my two main `--version` timing runs went through a symlink to `_refs/baseline-home/installs`, and main's launcher refreshed one lease file there (`installs/d556304942465951/leases/environments/8d25…`). Other audits use the same home at the same time, so I cannot be sure the write was mine. I made no other writes outside scratch, apart from one temporary log in `/tmp`, which I deleted.

## Summary

The shipping code exists and is tested at the script level on Linux: install.sh, pm, rollback after a failed install, the Docker boot hooks, Nix config preparation, Termux staging and the update path from a main install. Nothing that produces a real user-facing artifact has been checked on this head:
- No AppImage, dmg or MSIX was produced.
- No Docker image was built after the 12-Dec Docker changes.
- Nix was never evaluated: there is no nix binary on this host.
- macOS and Windows have never been run.
- No signing was done.
- The packaged clean-machine desktop test is skipped in every run.

`hermes uninstall` is a stub. `hermes update` is about 900 lines against main's 26,000, and three of its flags are accepted and silently ignored. Static checks at head fail: 25 slop counters and 24 Python type counters are over baseline, oxlint has 16 errors, and the TypeScript type-rule counter is over baseline in 2 places. The newest full Python run is 41 commits old: 11 failures at `35a360e64a`. The machine is carrying about 2,000 leaked processes, mostly leftovers from terminal-UI test runs.

## 1. Shipping: capability table

Capabilities come from main's surface: `scripts/install.*`, `setup-hermes.*`, `pm/`, `hermes_cli/update*` and `uninstall*`, `Dockerfile`, `docker/`, `docker-compose*.yml`, `nix/`, `flake.nix`, `scripts/termux`, `apps/desktop/electron-builder.config.cjs`, `electron/updater/`, `apps/bootstrap-installer/`, `scripts/build-bundle.*`, `scripts/release.py` and `.github/workflows` (57 files).

| # | Capability (main) | Rewrite state | Evidence |
|---|---|---|---|
| 1 | `curl … install.sh` on Linux: clone, pm install, link `~/.local/bin/hermes`, PATH lines, a second run converges | **verified (R)** on local stand-ins; network path skipped in suite | Suite at `35a360e64a`: `test_packaging_install` 6 pass, 1 skip ("downloads the pinned tools; set HERMES_TEST_NETWORK=1"). Supervisor workflow log `/tmp/hermes-recovery.AANzK7/pm-workflow.92g3XG/35a360e64a/shell-installer.out`: fresh install exit 0, re-run "checkout is current" exit 0. Head rerun: see §1a. |
| 2 | Rollback when an install or update fails | **verified (R)** | Same log, third run: broken `uv.lock` commit, then "✗ venv: uv sync exited 2 … ⚠ the checkout is back at 2ac5c66". `test_packaging_rollback` 21/21 at `35a360e64a`. |
| 3 | install.sh on macOS | **built-unverified** (cannot test on this host) | `packaging/install.sh` has darwin branches (V, read). No macOS run anywhere (I). |
| 4 | `install.ps1` / `install.cmd` on Windows x64 and ARM64 | **built-unverified** | `test_packaging_windows_bootstrap`: 7 skipped, "runs only on windows" (R, suite). `test_packaging_pins` holds the embedded Git pin equal to the lock (4 pass). |
| 5 | `setup-hermes.sh` / `.ps1` (developer setup) | **intentionally different (partial)** | Replaced by `packaging/activate*` (V, read). PARITY.md lists `setup-hermes.*` as absent. I found no REASONS.md entry for it. |
| 6 | Hermes-Setup GUI bootstrap installer (`apps/bootstrap-installer`, Tauri; AppImage and dmg) | **missing** | Absent from the tree (V). PARITY.md:289 lists `bootstrap-installer:app/appimage/dmg` as absent. `packaging/README.md:24` still says "Hermes-Setup drives both scripts", and the stage protocol (`--manifest`, `--stage`) is kept for it. No scope decision found. |
| 7 | pm: lock, install, env, doctor, repair, environment, gc, bundle, status, update | **verified** (surface V, behaviour R) | `hermes pm --help` lists the same 10 subcommands as main (V, both run). `pm status` and `pm doctor` ran on a scratch home (V). Suite at `35a360e64a`: 16 `test_pm_*` files, 94 pass, 0 fail. Formal pm models at head pass (R, `/tmp/hermes-recovery.AANzK7/1c755887ac-formal`: "all 15 models as expected"). pm is 5,552 lines against main's 19,941 (V). |
| 8 | pm generation activation and GC, crash recovery, leases | **verified (R)** | `test_pm_crash` 3, `test_pm_lease` 1, `test_pm_ledger` 2, plus the TLA+ models `pm_generation` and `pm_obligation` passing at head (R). |
| 9 | Relocatable payload (`pm bundle`) and running from a moved install | **verified (R)** | `test_pm_bundle` 15, `test_pm_bundle_publish` 9 at `35a360e64a`. Workflow `bundle-log`: "Install method: runtime … relocated payload" at `35a360e64a`. |
| 10 | `hermes update` for a git checkout: fetch, move, reinstall, channel, `--check`, `--plan`, gateway restart | **partial** | Code: `src/hermes/services/update/` plus `cli/commands/update.py`, 899 lines against main's 26,195 lines over about 60 `update_*` files (V, wc). `--plan` works (V). `--check` without an origin prints the garbled message "Could not fetch from origin: and the repository exists." (V). `test_services_update_run` 10 pass (R). Missing: `--switch-branch`, `--force-venv` and `--yes` appear nowhere in the update code, so they are parsed and silently ignored (V, grep count 0). The full pre-update zip prints "is not in this build yet" (`cli/commands/update.py:126`, V). Main's fleet-wide restart, Windows venv-holder guard, Windows zip, Store and AppInstaller update paths, downgrade guard and pause gate have no counterpart I could find (I). |
| 11 | Upgrade from an existing main install to the rewrite (the "bridge") | **verified (R), skipped in the suite** | The suite skips 6 cases: "HERMES_BRIDGE_SANDBOX not prepared". The supervisor's sandbox run at `35a360e64a` first went 2 fail / 4 pass (`…/35a360e64a/bridge-log`), then 6/6 (`bridge-complete-log`). The pass used a modified copy of `apps/desktop/tests/e2e/clean-install.test.ts` (`fixture.diff`: offline caches and a shared clone). Not run at head. |
| 12 | `hermes uninstall` (full, `--gui`, `--data`, `--migrate-from-source`, `--dry-run`) | **stubbed** | `hermes uninstall --dry-run` prints "`hermes uninstall` is not in this build of Hermes yet." and exits 69 (V). The table row has no handler (V). Main has 1,557 lines (V). |
| 13 | First-run setup wizard (`hermes setup`, sections, `--non-interactive`, `--portal`) | **verified (R)** for the scripted flows | Suite at `35a360e64a`: `test_services_setup_*` and `test_setup_*` 104 pass, 1 skip; `test_services_setup_vs_main` 45 pass. The first-run message without keys matches main's text (V: bare `hermes` on an empty home prints "It looks like Hermes isn't configured yet … Run: hermes setup"). |
| 14 | First run of the packaged desktop on a clean machine (desktop installs Hermes through pm) | **built-unverified** | `apps/desktop/tests/e2e/clean-install.test.ts` is gated on `DESKTOP_CLEAN_INSTALL=1` plus a packaged `release/linux-unpacked` app, and was **skipped** in the 35a360e64a Electron run (R, `/tmp/hermes-recovery.AANzK7/35a360e64a-real`: "(skip) a clean machine: the packaged app installs Hermes with pm and talks to it"). |
| 15 | Docker image: payload in `/opt/hermes`, s6 per-profile gateways, PUID/PGID remap, seeded env | **partial** | Shell hooks are tested without a daemon: `test_packaging_docker` 18/18 (R). The only rewrite image on the host, `hermes-rw-pkg:test`, was built 2026-12-10 20:29Z (V, `docker inspect`). That is before the five 12-Dec commits to `packaging/docker` (V, git log). No image build or `docker run` at head (I). |
| 16 | docker-compose (Linux and Windows) | **missing** | Absent (V). PARITY.md:289 lists it as absent. No decision found. |
| 17 | Nix: package, devshell, NixOS and Home Manager modules, checks | **built-unverified** | `flake.nix` and `packaging/nix/*.nix` exist (V). `test_packaging_nix` 18/18 tests only `prepare.py` and the launchd shims (V, read test names). No nix binary on this host, so nothing has been evaluated (V: `which nix` finds none). `packaging/README.md` drops the OCI container, MCP-server and plugin options of main's modules, citing a reason. |
| 18 | Termux `.deb` (`pkg install hermes-agent`) | **partial (uncommitted)** | `packaging/termux/build-deb.sh` is committed. The uncommitted rewrite (`stage.py`, `build-deb.sh`, `publish.py`) passes `test_packaging_termux` 14/14 on HEAD plus the patch in scratch (V, §3). No on-device or `--docker` build (I). |
| 19 | Self-contained bundles (`scripts/build-bundle.*`: dmg, AppImage, tar) | **built-unverified** | `packaging/bundle/build.sh` and `build.ps1` exist (V). `test_packaging_archives` 8 and `test_packaging_msix` exist (R/V). No dmg or AppImage was produced anywhere on the host (V, find). |
| 20 | Desktop packaging for Linux (AppImage; deb and rpm on request) | **partial** | Supervisor built `release/linux-unpacked` at `35a360e64a` (R, `/tmp/hermes-recovery.AANzK7/35a360e64a-package` and `verify.rc4eLk/apps/desktop/release/linux-unpacked`). No AppImage has been produced (V). Config in `apps/desktop/packaging/config.ts` (194 lines) against main's 409 (V). |
| 21 | Desktop packaging for macOS: dmg and zip, hardened runtime, signing, notarization, stapling | **built-unverified** (cannot test here) | `config.ts:104-116`: **arm64 only**, while main also built x64 (`desktop-release-*` workflows). Unsigned unless a certificate is configured (V, read). Main's `scripts/notarize-dmg.mjs` stapling step has no counterpart I could find (I). |
| 22 | Desktop packaging for Windows: MSIX x64 and arm64, Store variant, signing | **built-unverified** | `config.ts:139` MSIX x64 and arm64 (V). `4c2319d168` verifies the MSIX payload (V, git log). Never built on Windows (I). |
| 23 | Desktop auto-update (AppImage, mac zip, MSIX AppInstaller, channels, canary) | **partial** | `apps/desktop/main/updates/` is 963 lines against main's 6,482 over 32 non-test files (V, wc). A non-AppImage Linux install reports `unsupported` (`updater.ts:4,31`, V). The MSIX difference is recorded in REASONS.md:142 (intentional). RELEASE.md reports "stage an update retry" exercised. The "packaged update and rollback matrix" is listed as missing in RELEASE.md. |
| 24 | Release publishing pipeline: channels, feeds, GitHub releases, canary, install e2e on macOS and Windows | **out of scope (CI redesign deferred), but note** | The rewrite has no `.github` at all: 0 workflows against main's 57 (V). `packaging/bundle/publish.py` covers only the local publish step. Open question for the operator: does "CI redesign deferred" also defer *having* a release pipeline? Without one there is no way to ship v1.0 artifacts. |
| 25 | Signing keys and identities (mac Developer ID, Windows publisher) | **cannot test** | No certificates on this host (I). Flag-driven (V, read). |

Counts, one row per capability: verified 7 (1, 2, 7, 8, 9, 11, 13; all from reports or logs except the pm surface), built-unverified 7 (3, 4, 14, 17, 19, 21, 22), partial 6 (10, 15, 18, 20, 23, plus 5 as partial/different), stubbed 1 (12), missing 2 (6, 16), out of scope 1 (24), cannot test 1 (25). Leaf CLI commands at head: **297 of 397 have a handler** (V, by walking `hermes.cli.table`; RELEASE.md's 279 is stale). In the shipping area `uninstall` has 0/1 and `debug` (share/upload) 0/2.

### 1a. Shipping tests rerun at head

Command:

```
BENCH_HOME=$S/home3 BENCH_CWD=$S/tree _refs/n.sh env TMPDIR=$S/tmp3 $S/tree/.venv/bin/python -m pytest -p no:cacheprovider \
  tests/integration/test_packaging_*.py tests/integration/test_pm_*.py tests/*/test_services_update_*.py \
  tests/integration/test_cli_fresh_install.py tests/*/test_gateway_update_*.py
```

Result at head (V): **190 passed, 15 skipped, 0 failed** in 97 s (JUnit `$S/head-shipping.xml`). Skips: 8 "runs only on windows", 6 "HERMES_BRIDGE_SANDBOX not prepared", 1 "downloads the pinned tools; set HERMES_TEST_NETWORK=1". So the script-level packaging, pm and update tests are green at head. Every cross-platform, network and upgrade-bridge case is still skipped.

## 2. Verification health at `1c755887ac`

### Newest runs (none of them on head unless stated)

| Suite | Revision | When (UTC) | Result | Source |
|---|---|---|---|---|
| Full Python suite (8 shards) | `35a360e64a`, 41 commits before head | 2026-12-12 15:59 | 7,257 cases: **7,219 pass, 11 fail, 23 skip, 4 xfail**, 2,210 s | `_refs/tmp/rewrite-suite.hDV9Kx/summary` and JUnit (R; I re-summed the JUnit) |
| Previous full runs | `d0796bf666` / `2ebeb9ec2c` / `a8aef90494` / `c68d902b49` / `8b81811b2d` | 15:19 / 14:44 / 14:04 / 13:21 / 12:23 | 7 / 9 / 13+2 errors / 3 / 9 failures | same pattern of directories (R) |
| Desktop unit and property (`just desktop test`) | `35a360e64a` | 15:20 | 574 pass, **1 fail** ("transcript store > T1 T2 T3 T4 T8 T12 …") | `/tmp/hermes-recovery.AANzK7/35a360e64a-desktop-test-log` (R) |
| Desktop differential | `35a360e64a` | 15:23 | 16/16 | `…/35a360e64a-desktop-differential-log` (R) |
| Electron E2E (`-real`) | `35a360e64a` | 15:51 | 524 pass, 1 skip (clean-install), **1 fail** (Telegram QR setup), 1,872 s | `…/35a360e64a-real` (R) |
| Terminal UI (`just tui test`) | `35a360e64a` | | 125/125 | `…/35a360e64a-tui-test-log` (R) |
| Tern tests | `35a360e64a` | 15:23 | 24/24 | `…/35a360e64a---no-install-test-apps-tern-tests-log` (R) |
| Formal models | `1c755887ac` | 16:11 | all 15 as expected | `…/1c755887ac-formal` (R) |
| Static checks | `1c755887ac` | 16:10 | ty and ruff clean; slop, py_types, lint and ts types fail | `…/1c755887ac-*` (R), reproduced below (V) |

The 11 failures at `35a360e64a`:
- 2 are the checks themselves: `test_core_type_ratchet` and `test_structure_slop`.
- 6 are CLI and RPC e2e: resume announced with its title, resume continues, hook consent, named query, worktree query, RPC move-chat.
- 3 others: `prune --older-than 90 --yes` receipts against main, `hermes --tui --model` "not built" assertion, Spotify forged callback.

RELEASE.md (commit `da5378bd95`) records these results. 41 commits landed after that run without a full rerun. **No suite has passed cleanly on any single revision.** Skips at `35a360e64a`: 6 Windows-only, 6 bridge sandbox, 6 + 3 live provider, 1 network download, 1 main-behaviour skip.

### Static checks I ran on a scratch export of head

Tree: `git archive HEAD` into `$S/tree`. Venv: `uv sync --frozen --group dev`, then the platform extras teams, discord, slack, bedrock, google-chat, matrix and keychain. `--all-extras` fails building `pilk` because clang is missing. For TypeScript I symlinked `node_modules` from the main checkout, read-only.

| Check | Command | Result |
|---|---|---|
| ty | `checks.sh $S/tree $S/tree/.venv/bin` | 60 diagnostics with the dev group only. **All 60 are `import-not-found` for optional platform SDKs.** After installing the extras: `ty check src … ` prints **All checks passed!** (V) |
| ruff F,I001,TID251 | same | All checks passed (V) |
| boundaries / patterns | `python scripts/lint/boundaries.py`, `patterns.py` | exit 0 (V) |
| slop | `python scripts/lint/slop.py --check` | **25 counters over baseline** (V), listed below |
| py_types | `PYTHONPATH=src:sdk/python/src python scripts/lint/py_types.py --check` | **24 rows over baseline** (V), listed below |
| tsrs typecheck | `node_modules/.bin/tsrs -p <5 projects>` in the main checkout (noEmit; includes the 9 uncommitted TUI files) | all exit 0 (V). Same at head per `…/1c755887ac-typecheck` (R). In my symlinked scratch, `apps/desktop/src` failed to find `vite/client`: an artifact of the symlinks. |
| oxlint | `just lint` (scratch) and `oxlint … apps packages` (main checkout) | **16 errors, exit 1**, all in `apps/tui/scripts/package.mjs` (unsafe `any` member access), added in `64da2e833a` "packaging: ship the terminal UI…" (V) |
| oxfmt | `just fmt-check` | clean, 1,143 files (V) |
| TS type rules | `bun --no-install scripts/lint/ts_types.ts` (scratch with `git init`) | **2 over baseline**: desktop-main `jsonParse` 1 vs 0, `lintDisable` **32 vs 20** (V) |

Every counter over baseline at head (V):

- slop:
  - `late_import`: agent 61/57, cli 535/518, gateway 221/217, plugins 105/103, rpc 122/115, services 92/86, slash 49/43, store **18/10**, tools 158/156
  - `config_read`: agent 36/33, cli 38/37, rpc 3/2
  - `module_string`: kanban 1/0, services 5/4, slash **32/24**, pm 27/26
  - `module_state`: plugins 2/0, tools 5/0
  - `background`: cli 6/5
  - `ruff`: store 1/0, tests.differential 18/13
  - `test_sleep`: differential 32/31, e2e 35/32, integration **187/169**, property 31/29
- py_types:
  - `bare_path`: agent 17/16, core 22/21, rpc 22/17, tools 142/139
  - `bare_time`: core 11/8, gateway 52/49, rpc 10/7, store 17/11
  - `bare_size`: core 2/1
  - `optional_bag`: core 3/2, gateway 14/13, kanban 1/0, model 7/5, **rpc 29/6**, services 1/0, store 18/15, tools 16/14
  - `any`: plugins 95/92, store **62/51**
  - `any_map`: store 48/34, tools 780/767
  - `bare_id`: services 1/0, store **89/78**, tools 43/41

None of the baseline files changed during the Codex period. Last baseline edits (V, git log): `slop_baseline.json` 2026-12-11 20:46, `py_types_baseline.json` 12-11 18:29, `ts_types.baseline.json` 12-11 17:23. So the about 860 Codex commits pushed counters up without raising baselines. The suite then carried the two ratchet tests as known failures in every full run since at least `28GaY2`.

### Can the checks be satisfied while the code gets worse? Yes, in at least these ways

1. **`config_read` matches by receiver name.** It counts `<x>.get("<section>")` only when `x` is `config`, `cfg` or `*_config` (`scripts/lint/slop.py:29,400`). I scanned `src/hermes` outside `core`: the rule counts 148 such reads, and **215 more** reads of a top-level config key go through other receiver names. Examples: `tree.get('gateway')` at `src/hermes/gateway/config.py:108`, `user.get('gateway')` at `:122`, `section.get('model')` at `src/hermes/model/fallback.py:135`, `document.get('approvals')` at `src/hermes/tools/shell_hooks/consent.py:35`. Some are false positives (job records), but renaming the variable defeats the rule, as the supervisor found.
2. **Allow-lists are not ratcheted.** `[environ]` and `[config_reads]` allow `hermes.core.*` wholesale (`scripts/lint/slop.toml`). Moving an environment read into any `hermes.core` module hides it. Adding a `[lazy_seams]` or `[broad_except]` entry is a one-line edit no counter watches. `slop.toml` changed 6 times, including during the Codex period (`8968d7cc26`, `93124d639a`, `e90f13d364`, `c612791514`, `98fcde87d1`, `263dbaa11d`, `51f62e02b7`).
3. **Per-package trade.** "A change that adds one removes one in the same package": you can delete a cheap late import to pay for a new swallowed error.
4. **`--reset`** lets "the overall lead … at a merge" set baselines to today's counts. History shows repeated raises with "baseline for a branch begun before the check" messages: `51de13ec5f`, `26d1d91100`, `933e90aa5f`, `f19eccb2cf`. The slop baseline total went from 2,569 to 3,046 (V; part of that is new kinds).
5. **`broad_except` counts only `Exception` / `BaseException` / bare except without a re-raise.** Narrow swallows are invisible: I count **167** `except OSError|ValueError|Exception…:` sites in `src/hermes` whose next line is `pass`, `return None` or `continue` (V, grep; a heuristic).
6. **`test_sleep`** counts `time.sleep` and non-zero `asyncio.sleep`. `threading.Event().wait(x)` and aliases (`tests/differential/test_model_recovery_vs_main.py:201` binds `_sleep = _time.sleep`) bypass it.
7. **"Not built" is a declared state, so a missing feature is invisible to every check.** A table row without a handler renders help and parses flags (`src/hermes/cli/spec.py:5-6`). Flags of built commands that nothing reads (`hermes update --switch-branch/--force-venv/--yes`) are not flagged at all. A check that every parsed `dest` is read by its handler would catch them.
8. **The ty run is clean only with the right extras.** With the default `uv sync`, 60 import errors are easily dismissed as noise, which teaches people to ignore ty output.

## 3. Loose ends

### The 26 uncommitted files in the main checkout

All were modified between 16:06 and 16:10 UTC on 12-Dec, in the last four minutes before the Codex session stopped (V, stat). I applied the diff plus the 5 untracked files to a scratch export of head (`$S/tree2`) and tested there.

| Workstream | Files | Complete? | Evidence (V) |
|---|---|---|---|
| Terminal UI: route model, menu, inputs, queue, run app | `apps/tui/src/{app/app.ts,app/commands.ts,app/queue.ts,run/app.ts,run/inputs.ts,run/menu.ts}`, new `apps/tui/src/model/route.ts` (76), 2 test files | **looks complete** | `tsrs -p apps/tui/tsconfig.json` ok. `bun test tests/property`: 100 pass / 0 fail. `bun test tests/integration/terminal.test.ts`: **29 pass / 0 fail** (63.8 s) |
| Termux packaging | `packaging/termux/build-deb.sh`, new `stage.py` (67), `packaging/bundle/publish.py`, new `tests/integration/test_packaging_termux.py` (152) | **looks complete** | pytest: 14/14 pass. (A first run with a non-existent TMPDIR failed 4; the rerun passed.) |
| Inline skills | `src/hermes/tools/knowledge/skills/{hub,preload,settings,tools,usage,view}.py`, new `tests/integration/test_skill_inline.py` (161) | **looks complete** | 24/24 pass |
| Group room files | `src/hermes/store/{rooms,room_files}.py`, `src/hermes/rpc/artifact_files.py`, new `tests/integration/test_store_room_files.py` (87) | **incomplete** | 2/2 **fail**: `AttributeError: module 'hermes.store.room_files' has no attribute 'RoomFile'`. The test expects a type the patch never added. |
| Profile runtime ownership | `tests/integration/test_profile_runtime_ownership.py` | complete | 24/24 pass |
| Desktop gateways E2E | `apps/desktop/src/tests/e2e/gateways.e2e.test.ts` (+28) | not run | Needs an Electron build. Pairs with `0f96141b3c` and `869632ad53`. |

Total: 381 insertions, 132 deletions over 21 tracked files, plus 543 lines in 5 new files.

### Worktrees and branches

These are read-only git queries in the main checkout.

- **155 worktrees** (V, `git worktree list`): 112 under `_refs/wt2`, 22 under `_refs/wt`, the rest under `_refs/tmp`. 26 are detached. None is prunable.
- **24 worktrees are dirty** (V, `git status --porcelain` in each):
  - The main checkout (26 files).
  - `_refs/wt/tui-web` (239), `wt/gateway` (176), `wt/cron` (73), `wt/cli-services` (56), `tmp/exec/base` (53), `wt/platforms` (20), `tmp/exec/wt-detect` (18), `wt/pm` (17), `wt2/tools` (13), `tmp/exec/clean` (12), `wt2/terminal` (10).
  - The other 12 have 1 to 4 files each.
  - The 8 `wt2` drafts the supervisor listed are still dirty and still unintegrated.
- **157 local branches** (V): 131 `rw/*`, 24 `old/*`, `main` and the head branch. **48 branches hold commits not in HEAD: 1,147 commits, 1,008 of them patch-unique** (V, `git cherry HEAD <b>`; full list at `$S/branches-cherry.txt`).
- All 48 last moved on or before 2026-12-11 21:08 (V). The Codex period worked directly on the head branch.
- Largest unmerged branches (patch-unique/ahead), all never merged into HEAD:
  - `rw/tools-media` and `rw/tools` 74/96 (stacked)
  - `rw/tools-handlers` 66/84, `rw/tools-mcpsdk` 62/81, `rw/tools-speech` 47/54
  - `rw/services-fallback` 42/47
  - `rw/gateway-parity` 33/35, `rw/desktop-main-e2e` 33/35
  - `rw/agent-replay2` 21/23, `rw/services-kanban2` 21/21
- Partially merged branches (merged earlier, with later commits left over): `rw/services` 47/54 and `rw/desktop` 35/39.
- The 24 `old/*` branches (12-10) predate the current layout.
- **Inferred:** much of the `rw/tools*` work (MCP SDK, handlers, speech) was probably redone on the head branch, because the head registers all 68 of main's tool names. Nobody has diffed each branch's intent against head. Before deleting anything, someone should spend a short pass per branch on `rw/tools-mcpsdk`, `rw/tools-handlers`, `rw/services-fallback`, `rw/gateway-parity` and `rw/desktop-main-e2e`. Size M.

### Leaked processes

From `ps -eo pid,ppid,etimes,rss,comm,args`, saved at `$S/ps.txt` (V). At 05:20 UTC there were 2,784 processes; host memory used 24 GB of 94; load 8.6 to 13.

| What | Count | Age | Origin |
|---|---|---|---|
| `node …/tmp/hermes-req-probe-*/probe.mjs` under `script`, `sh -c` | 568 node + 568 script + 568 sh | 34–37 h | terminal-requirements probes |
| `node --experimental-ffi …/_refs/wt2/terminal-term/apps/tui/dist/hermes-terminal.js` + `bun …/terminal-term/apps/tui/tests/requirements/backend.ts` | 224 node + 224 bun + 224 script + 224 sh | 33–34 h | wt2 `terminal-term` requirements test |
| headless chromium (`baseline-runtime/chromium-1254`) + `browser_harness.daemon` from `wt2/tools/.venv` | 33 chrome, 6 crashpad, 3 daemons | 39 h | browser tool tests |
| `python -m hermes.gateway --ensure` | 16 | 13–45 h | Homes under `_refs/tmp` (4) and `/tmp` (11). None under the private fixtures or `~/.hermes` (V, by home prefix only) |
| main's `hermes_cli.main` (baseline-home install) older than 1 h | 4 | 31 h+ | differential tests |

About 2,000 of the processes are leftover terminal-UI test runs. The pattern of the leak (a pty wrapper under `script -qfec` that is never reaped) points at the TUI requirements harness, not the product. The 16 gateways do look like the product's `--ensure` daemon outliving its test (I).

## 4. Numbers

### Source and test lines

I used the rewrite's own `scripts/metrics/loc.py` classification, on the baseline checkout and on my head export (V, `$S/loc_by_component.py`, `$S/loc-comp.tsv`).

| Component | main source | rewrite source | main test | rewrite test |
|---|---:|---:|---:|---:|
| Python core (`src/hermes`+sdk vs `hermes_cli`, `agent`, `gateway`, `tools`, `persistence`, …) | 956,512 | 240,787 | — | — |
| pm runtime | 19,941 | 5,552 | | |
| Desktop (`apps/desktop`, shared and wire) | 827,739 | 122,431 | 645,313 | 45,600 |
| Terminal UI (`ui-tui`+`tui_gateway` vs `apps/tui`+terminal-model) | 142,157 | 15,761 | 41,614 | 6,948 |
| Tern | — | 3,401 | — | 981 |
| Plugins | 90,220 | 8,962 | 220 | — |
| Packaging (nix, docker, installers, bootstrap app) | 21,898 | 3,010 | 186 | — |
| Scripts and tooling | 85,999 | 24,355 | 3,078 | — |
| Skills (bundled + optional) | 78,197 | 78,159 | 3,529 | 3,529 |
| Web dashboard (retired) | 59,113 | 0 | 12,508 | 0 |
| Top-level `tests/` | | | 2,108,455 | 128,351 |
| contracts (golden files) / formal | | | | 368,472 / 25,188 |
| **Totals (loc.py)** | **2,299,893** | **502,479** | **2,817,900** | **579,069** |

Caveats:
- RELEASE.md's "456,246" is from an older revision.
- About 80% of the rewrite's "test" lines are golden-file contracts, not tests.
- Main's top-level tests alone are 16 times the rewrite's.
- Update, uninstall and desktop updater sizes are in §1. A large share of the difference is missing functionality, so it is not all simplification.

### Start-up timing

Scratch home with a dummy key. Run while other audits were running, load 6 to 11, 10 runs each, median (V, `$S/timeit.sh`, `$S/ptytime.py`).

| Command | rewrite | main | Note |
|---|---:|---:|---|
| `hermes --version` | **32 ms** (30–35) | **190 ms** (177–222) | Rewrite runs its venv console script. Main runs its pm launcher, and its output includes an "Up to date" update check. The rewrite prints the stale line "OpenAI SDK: Not installed". |
| `hermes --help` | **38 ms** (36–43) | **365 ms** (361–418) | |
| bare `hermes` in a 120×40 pty | first byte **~300 ms**, screen settled **~0.9 s** (prompt and status line) | first byte **~370 ms** | Main stops at its first-run telemetry consent screen, so the main TUI frame was not compared. |

## 5. Gaps, ordered by user impact

| # | Gap | Impact | Size |
|---|---|---|---|
| 1 | No real artifact path checked: AppImage, dmg, MSIX, Docker image at head, Nix eval, macOS, Windows, signing and notarization, packaged clean install (skipped) | v1.0 cannot be shipped or installed by anyone outside a source checkout without this | XL (needs hardware and certificates for parts) |
| 2 | No release pipeline (0 of main's 57 workflows): channels, feeds and publishing missing | Users cannot receive v1.0 or its updates; the auto-updater has no feed to read | L (needs an operator decision on what "CI deferred" covers) |
| 3 | `hermes update` partial: silently ignored flags, no full backup, no fleet or Windows paths; the main-to-rewrite bridge is skipped in the suite and only proven once in a modified sandbox | An existing user's first upgrade is the riskiest moment of v1.0 | L |
| 4 | `hermes uninstall` stubbed (all modes) | Users cannot remove or clean up | M |
| 5 | Desktop auto-update covers less than main (non-AppImage Linux unsupported, mac stapling unclear); packaged update and rollback matrix missing | Desktop users get stuck on old builds | L |
| 6 | Head is not green: 25 slop counters, 24 type counters, oxlint 16 errors, ts type rules 2 over; 11 failing Python tests, 1 desktop, 1 E2E at `35a360e64a`; no full run on head | Release rule "one integrated revision passes" not met | M |
| 7 | Hermes-Setup GUI installer and docker-compose missing with no scope decision | Windows and macOS non-technical install path; compose users | M each |
| 8 | Uncommitted group-room-files work is broken (test fails); 3 other drafts look done but are unlanded | Lost work or a broken landing | S |
| 9 | 48 branches / 1,008 patch-unique commits and 24 dirty worktrees never reconciled | Possible lost fixes; disk and confusion | M |
| 10 | About 2,000 leaked processes, 16 orphan gateways | Host load skews timings and flaky tests, which already happens in this audit | S |
| 11 | Checks can be gamed (config_read by name, allow-lists, narrow swallows, unread flags) | Quality claims are weaker than they look | M |
| 12 | `--version` says "OpenAI SDK: Not installed" (copied text); `update --check` garbled error | Confusing support output | S |

## 6. Quality problems (operator's list)

1. `apps/desktop/main/gateway-service.ts:68` uses a regex over another process's stderr (`/`hermes gateway service-status` is not in this build of Hermes yet/`) to decide `unsupported`. A string stands in for a type across the CLI boundary. **Rewrite's own.**
2. `src/hermes/cli/commands/update.py:57-` reads parsed arguments with `getattr(args, "install_id", False)` and similar: 9 sites in this file, 92 in `src/hermes/cli` (V). Reflective probing of an untyped namespace even though `spec.py` offers typed argument classes. **Rewrite's own, carried over from main's habit.**
3. `src/hermes/cli/commands/update.py:124`: `str(raw).strip().lower() in _FULL` is config truthiness by string. **Main's habit leaked in.**
4. `hermes update --switch-branch/--force-venv/--yes` are declared in `src/hermes/cli/table/update.py` and read nowhere: silent acceptance. **Rewrite's.**
5. `src/pm/__init__.py:52-68`: a module `__getattr__` with a name-to-module-string table (`module_getattr` and `module_string`; pm's counter is 27 against 26). **Rewrite's own lazy-export pattern**, the kind the slop list names.
6. `apps/tui/scripts/package.mjs:46-49`: untyped JSON `any` member access (16 lint errors), added in the last hour of work (`64da2e833a`). **Rewrite's.**
7. `apps/desktop/main/*`: `lintDisable` went from 20 to 32 and `jsonParse` from 0 to 1 against the TS ratchet: suppressions grew in the Electron main process. **Rewrite's.**
8. Unowned background processes: `hermes gateway --ensure` daemons outliving test homes for up to 45 h, and the TUI requirements harness leaking about 800 process trees. **Rewrite's test harness.**

## Not checked

- macOS and Windows installers, MSIX, dmg, signing, notarization: no hardware or certificates on this Linux host.
- Docker image build and run at head: it needs a multi-GB build into the shared Docker daemon, which writes outside scratch. I only inspected the old image's date.
- Nix evaluation: no nix binary.
- Termux on-device or `--docker` deb build.
- Electron packaging (electron-builder) myself. I relied on the supervisor's `linux-unpacked` log at `35a360e64a`. I did not run the desktop E2E for the uncommitted `gateways.e2e.test.ts`.
- `install.sh` end to end at head (network and time). I relied on the supervisor's 35a360e64a workflow logs.
- Full Python, desktop, E2E and TUI suites at head: forbidden or too long. The newest are at `35a360e64a`.
- The bridge (main to rewrite upgrade) at head: needs a sandbox of main installs.
- Startup against a real copied home: I used synthetic homes only, so no private fixture was touched.
- The content of the 1,008 patch-unique branch commits against head's behaviour: only counted.
- Whether `old/*` dirty worktrees hold anything unique beyond the 8 known `wt2` drafts.

Open questions for the operator:
- Does "CI redesign deferred" cover having no release or publishing pipeline at all?
- Are the Hermes-Setup GUI installer, docker-compose and `hermes uninstall` in v1.0 scope?
- Which of the 48 stale branches can be deleted?
