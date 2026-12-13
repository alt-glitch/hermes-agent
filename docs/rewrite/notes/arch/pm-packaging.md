# pm-packaging: survey of the old code (baseline 770108ef16)

Scope: `pm/` (66 tracked files, 21,316 lines; ~19.9k Python), `scripts/` (391 files, 101,176 lines),
`.github/` (110 files, 18,111), `apps/bootstrap-installer/` (53 files, 10,037 text lines), `nix/`
(26 files, 6,347), `docker/` + `Dockerfile` (1,716 + 596), setup/activate scripts (1,111),
`setup.py` 99, `pyproject.toml` 823, `justfile` 260, `lefthook.yml` 58.
All paths below are relative to `/home/dev/workspaces/_refs/hermes-baseline`.

## 1. Purpose

- Provisions everything Hermes runs on, with no system packages assumed: a pinned CPython, uv, node/npm/pnpm,
  ripgrep, ffmpeg, git (Windows), optional chromium, cua-driver, gh, llama.cpp/whisper.cpp builds and security tools.
- Builds Hermes's Python venv (core `uv.lock` + chosen extras + Python deps of enabled plugins) as immutable
  generations, selects one atomically, and lets running processes keep the old one until they restart.
- Enforces the supply-chain model: every tool artifact pinned by URL+sha256 per target in `pm/lock.json`, Python
  pinned by `uv.lock` resolved with a 3-day release-age quarantine, JS by pnpm's 14-day `minimumReleaseAge`.
- Ships the product: curl|sh / irm|iex installers, Hermes-Setup (Tauri), desktop bundles (dmg, MSIX x64/arm64,
  msixbundle, AppImage), Docker images, Nix flake, Termux .deb, and the CI that gates and publishes them.

## 2. User-facing contracts (must stay 1-to-1)

### 2.1 `hermes pm` CLI (`pm/cli.py:1045-1128`; docs `apps/docs/content/en/reference/package-management.md:635-686`)

Routing: `hermes pm ...` is intercepted in `hermes_cli/main.py:522` after profile resolution and before app imports,
then re-executed in the isolated PM runtime (`pm/cli.py:1133-1137` -> `pm/runtime.py:296 run_cli`). Installers call
`python -m pm.cli install ...` with a bootstrap interpreter (`scripts/install.sh:1095`, `scripts/install.ps1:1411`,
`setup-hermes.sh:181`, `setup-hermes.ps1:100`). `hermes_bootstrap.py:707,743` special-cases `pm` / `pm repair`.

| Command | Flags | Output / exit |
|---|---|---|
| `pm install [NAME...]` | `--extra NAME` (rep.), `--without NAME` (rep.), `--tools-only`, `--trust-recorded`, `--test-environment[=EXTRAS]`, `--target TARGET` | per package `✓ NAME` / `✗ <InstallError>` (`cli.py:243-246`); `✓ venv[ +x]` (`:328`); `✓ test environment` (`:341`); optional default failure `⚠ optional NAME was not installed; ...` (`:307`) never fails; flag conflicts print `✗ <msg>` exit 1 (`:253-281`); exit 1 on any failure. Bare install = required tools -> PATH -> venv `[all]` -> defaults (chromium, cua-driver) -> activation input stamps (`:348-428`). `agent-browser` is accepted as `chromium` (`pm/defaults.py:27`). |
| `pm lock` | none, or `--bump NAME VERSION` | relock uv.lock: `→ Checking uv.lock…`, `✓ uv.lock is already current ...` / `✓ uv.lock updated ...` + `Next:` hints (`cli.py:42-70`). `--bump`: per-target url/sha lines, `pinned N V (K targets)`, then runs `scripts/gen-bootstrap-pins.py` (`:724-727`). Only one of NAME/VERSION -> argparse error exit 2 (`:1131`). |
| `pm env [NAME...]` | | JSON of PM-contributed env only, `indent=2, sort_keys` (`:437`). |
| `pm doctor` | `--repair` | `✓ name ver` / `✗ name: ...` / `? name: ...` (soft) / `- name: n/a on T` / `- name: provided by the Nix package`; uv cache line (`:457-556`); exit 1 if any hard problem. |
| `pm repair` | | rebuild recorded venv graph in a new generation; Nix refuses (`:943-955`). |
| `pm environment NAME` | `--extra E` (rep.) xor `--requirement R` (rep.) | stdout = interpreter path only; all progress to stderr via fd dup (`:989-1021`); both/neither -> exit 2. Root `HERMES_HOME/environments/NAME` (`pm/operations.py:119`). |
| `pm gc` | | `removing X` lines, then `gc: removed N, kept K; removed G dependency generations, R PM runtime generations, O install state dir(s) of deleted checkouts` and an optional `gc: kept N leased generation(s) ...` (`:628-654`). |
| `pm bundle` | `--out` (req), `--ref`, `--cache` | delegates to `scripts.bundles.native.stage_native` (`:1024`). |
| `pm status` | | latest receipt JSON (`indent=2`) or the plain line `no pm sync receipt yet (no venv operation has run)`, exit 0 (`:927-940`). |
| `pm update [NAME...]` | `--check`, `--target T`, `--skip-target T` (rep., choices = targets), `--uv`, `--pnpm`, `--termux` | table `name  locked → new`; `--check` exit 1 when updates exist; `::warning::` lines for ignored flags (`:819-896`). |

Errors: any uncaught `InstallError` -> `✗ <pkg>: <cause>` + remedy on stderr, exit 1; `PermissionError` inside install
state -> `✗ install state is not writable by this user (...)` (`cli.py:1139-1148`, `pm/environments.py:130`).
stdout/stderr are forced to UTF-8 line-buffered (`cli.py:1037-1044`).

### 2.2 Files and on-disk layout

| Path | Format / role | Source of truth |
|---|---|---|
| `pm/lock.json` | `{"schema":1,"packages":{name:{"version","artifacts":{target or "any": {url,sha256} or [..]}}}}`; 22 packages, 9 targets (`win32-x64/arm64`, `linux-x64/arm64`, `linux-*-musl`, `linux-arm64-bionic`, `darwin-x64/arm64`). Read by Nix as pure data (`nix/pm-packages.nix:18`). termux-docker's row is a `docker://` digest without sha (`pm/lock.py:102-111`). | `pm/lock.py:4-17,78-146`, `pm/store.py:26` |
| `pm/pyproject.toml` + `pm/uv.lock` | PM runtime's own 4 deps (packaging, tomli-w, ruamel.yaml 0.18.16, truststore), py 3.14 | `pm/pyproject.toml` |
| `pm/artifact-mirror.json` | `{"origin":"https://hermes-assets.nousresearch.com","prefix":"upstream/sha256/"}`; every artifact falls back to `<origin>/<prefix><sha256>` (also read by `setup-hermes.sh:57`) | `pm/artifact_mirror.py` |
| `<store>/` = `~/.hermes/tools` (`%LOCALAPPDATA%\hermes\tools`), or `HERMES_RUNTIME_DIR`, or payload `manifest.json` `store`, or `install-stamp.json` `runtimeDir` | entries `<name>-<ver>-<target>` (chromium `chromium-<rev>`), `fetch-<sha256>/` download cache, `.staging-*`, `.previous-<entry>`, `.displaced-*`, `.reclaim-*`, `.install.lock`, `facts.json` | `pm/environments.py:287-328`, `pm/store.py:405-540`, `pm/install.py:270-375` |
| `<store>/facts.json` | `{"schema":1,"packages":{name:{entry,version,env(with "{{store}}" token),target,artifacts[sha],digest,owners[install_key],previous[rows]}}}` | `pm/lock.py:163-433` |
| `~/.hermes/cache/partials/` | resumable downloads keyed sha256(url), `.locks/` | `pm/paths.py:44-58`, `pm/download_state.py` |
| `<root>/installs/<sha256(realpath checkout)[:16]>/` | per-checkout state: `facts.json` (`packages.venv = {stamp, extras, environment, resolved_lock}`), `environments/<uuid32>/{venv,workspace,.lease-managed}`, `pm-runtime/{selected.json, generations/<uuid32>/(pm-runtime.json)}`, `test-environment/{active.json, gen-<uuid32>/venv}`, `leases/{environments,pm-runtime}/<gen>/<uuid>`, `locks/{install.lock,prepare.lock}` (+ legacy `.install.lock`, `pm-runtime/.prepare.lock`), `inputs/` (mtime stamps of `uv.lock`, `pyproject.toml`, `setup.py`, `pm/lock.json`, `.project-root`, `.test-environment`), `publication.json` journal, `declined-packages.json`, `declined-extras.json`, `bootstrap/default.json` | `pm/environments.py:21-184`, `hermes_cli/runtime_state.py:61-171`, `pm/defaults.py:21`, `pm/extras.py:316` |
| `HERMES_HOME/environments/NAME/{active.json, gen-<uuid32>/venv, .install.lock}` | side environments (`pm environment`, skills) | `pm/operations.py:119-322` |
| `HERMES_HOME/logs/update_receipts/` | `pm_<UTC>-<kind>-<pid>-<uuid>.json` (keep 20), `latest.json` (any kind; read by `pm status` and desktop `hermes:sync-status`, `apps/desktop/electron/main.ts:16466`), `latest-update.json`, `.pm-write.lock`. Receipt keys: `schema, kind, update_id, started_at, steps, venv_rebuild{ok,reason}, feature_list, platform, outcome, warnings, refusal, exit_code, finished_at` (measured) | `pm/receipt.py:56-60,371-429` |
| `install-stamp.json` beside the code (Nix: `HERMES_INSTALL_ROOT`) | `distribution`, `payload`, `pmRuntime`, `runtimeDir` | `pm/paths.py:22-37`, `pm/runtime.py:63-110` |
| payload `manifest.json` | `repo, venv, store, runtime.commands.hermes` (relative, must not escape) | `pm/environments.py:186-260` |
| `enabled-features.json` | frozen extras of a bundle | `pm/features.py:21-39` |
| `pyproject.toml [tool.hermes]` | `opt-in-extras`, `update-startup-files`, `extras-platforms` markers | `pyproject.toml:614-666` |
| `pyproject.toml [tool.uv]` | `exclude-newer = "3 days"`, `exclude-newer-package` (certifi; also an expired `ty` cutoff), overrides; generated workspaces drop the cutoff | `pyproject.toml:667-722`, `pm/workspace.py:283` |
| `pnpm-workspace.yaml` | `minimumReleaseAge: 20160` + `minimumReleaseAgeExclude` lines pruned by `pm update --pnpm` | `pm/pnpm_release_age.py`, `pm/cli.py:787-816` |

### 2.3 Environment variables and config keys

- `HERMES_HOME` (profile root), `HERMES_RUNTIME_DIR` (store override, `pm/environments.py:297`), `HERMES_INSTALL_ROOT`
  (`pm/paths.py:17`), `HERMES_INSTALL_STATE_DIR` (launcher-named state; refuses venv changes, `pm/environments.py:38-74`),
  `HERMES_DISABLE_LAZY_INSTALLS` (Docker + tests, `pm/install.py:196`), `HERMES_NIX_BUILD` (`setup.py`),
  `UV_CACHE_DIR`, forwarded `UV_INDEX_*`/transport knobs and `PIP_INDEX_URL`/pip.conf bridging (`pm/index_config.py:24-64,250`),
  `$HERMES_HOME/npmrc` (`pm/index_config.py:116`), `GH_TOKEN`/`GITHUB_TOKEN` for `pm update` (`pm/update.py:197`),
  activation exports `__HERMES_ACTIVATED`, `__HERMES_TEST_PYTHON` (`pm/environments.py:805-812`).
- `config.yaml`: `security.allow_lazy_installs` (default true; unreadable config fails closed, `pm/install.py:185-214`);
  `worktrees.install_state_retention_days` (default 14, `pm/install_states.py:62-76`).

### 2.4 Installer and packaging surfaces

- `scripts/install.sh` flags incl. `--skip-browser`, `--skip-computer-use`; `scripts/install.ps1` `-SkipBrowser`,
  `-SkipComputerUse`, plus a stage protocol (`-Manifest`, `-Stage NAME -NonInteractive -Json`) consumed by Hermes-Setup
  (`apps/bootstrap-installer/src-tauri/src/bootstrap.rs:1-13`) and by desktop `apps/desktop/electron/bootstrap-runner.ts`.
- `install.sh`/`install.ps1` embed generated uv / Windows git pins (`scripts/gen-bootstrap-pins.py`, kept in sync by `pm lock --bump`).
- `setup-hermes.sh [--runtime-only] [--test-environment[=X]]`, `setup-hermes.ps1 -RuntimeOnly -TestExtras`.
- `source ./activate [--test-extras a,b]` / `activate.fish` / `activate.ps1`: composes PM env into the shell with
  `deactivate`, defines a worktree-bound `hermes` function (`activate:1-120`), shared code `scripts/_activation.sh`.
- `setup.py` refuses wheel/sdist builds unless `HERMES_NIX_BUILD=1` (`setup.py:1-60`): pip/PyPI is not a channel.
- Docker image `nousresearch/hermes-agent` (slim, desktop; amd64, arm64), s6 services `main-hermes`, `dashboard`,
  `profile-gateways` (`docker/s6-rc.d/`), `HERMES_UID` remap (`docker/stage2-hook.sh`), sandbox image
  `nousresearch/hermes-sandbox:desktop`.
- Nix flake: package, devShell, NixOS + home-manager modules (`nix/nixosModules.nix`, `nix/homeManagerModules.nix`),
  `nix run .#update-pnpm-lockfile`, `nix/pnpm-deps-hash`.
- Hermes-Setup.exe / .dmg (`apps/bootstrap-installer`), `--update` mode spawned by desktop (`apps/desktop/electron/main.ts:4224`).

## 3. Module map

Dependency direction (top calls down). `*` = entry point, `!` = hot startup path (imported in every `hermes` launch).

```
 installers/activate --python -m pm.cli--> pm/cli.py* --(not runtime)--> pm/runtime.py run_cli --spawn--> pm/launch.py* -> pm/cli.py
 app code -> pm/__init__ (PEP 562 facade) -> pm/client.py --JSON lines--> pm/worker.py* -> pm/worker_operations.py -> install/operations/build_operations
 hermes_bootstrap!/_early_recovery!/_launchers! -> pm/environments.py! (stdlib only) -> hermes_cli/runtime_state.py! (locks, leases, journal) -> pm/filesystem.py!
 pm/install.py (ensure, sync_venv, activate) -> store.py, lock.py, registry.py -> packages.py/security_packages.py/package.py
                                         \-> packages.Venv.apply -> environment.py (uv engine) -> workspace.py -> plugin_declarations.py/plugins_state.py
```

| Module | Lines | Owns |
|---|---:|---|
| `packages.py` | 1,999 | one class per tool (Uv, Python, Nodejs, Npm, Pnpm, Git, Gh, Ffmpeg, Ripgrep, Just, CuaDriver, Chromium, LlamaCpp x5, WhisperCppCpu, TermuxDocker, Dmgbuild) + `Venv` state package (stamp, `apply`) + uv-cache seeding from payloads (~460 lines, `:339-900`) |
| `install.py` | 1,316 | `ensure`, `_install` publish/rollback, `sync_venv` (receipt, locks, extras policy, Nix branch), `drift/check`, `activate` (PATH), `env_for` |
| `workspace.py` | 1,164 | per-generation build snapshot: copies the core source tree (`:173-229`), generates a uv workspace with plugin members, release-age stripping, lock seeding, `lock_and_sync` |
| `cli.py` | 1,152 | argparse + every command body; progress rendering duplicated with `progress.py` |
| `plugin_declarations.py` / `plugins_state.py` / `plugin_eviction.py` / `publication.py` / `plugin_inputs.py` | 998 / 383 / 495 / 317 / 71 | plugin Python deps: manifest parsing, all-profile enabled set, evict-on-update, plugin code+selection publication |
| `environments.py` ! | 858 | install key, state dir, store root resolution, payload manifest, selected/committed venv, boot `activate_dependencies`, shell export (`python -m pm.environments`) |
| `environment.py` | 805 | private uv engine: isolation env, streaming runner, cache recovery, `PythonEnvironment.create/lock/sync/check` |
| `downloader.py` | 777 | resumable multi-connection sha-verified downloads with mirror fallback |
| `extras.py` / `features.py` / `carried_extras.py` | 597 / 143 / 115 | extras support table, declined extras, pre-PM venv carry-over, frozen bundle features |
| `client.py` / `worker.py` / `worker_operations.py` | 567 / 160 / 39 | app -> isolated worker RPC (JSON lines, callbacks, cancel, shared worker) |
| `store.py` | 539 | target detection, archive extract with containment, tree digest, `Store.fetch_many/publish/install_lock` |
| `filesystem.py` ! | 520 | flock/msvcrt locks, `moved_lock`, durable write, Windows long paths and ACL inheritance |
| `update.py` | 488 | `pm update` upstream resolution per package |
| `package.py` / `registry.py` | 484 / 176 | `Package` base, `InstallError`, `Runner`, env composition; registry, dep walk, definitions shipped to worker |
| `lock.py` | 433 | `Lockfile`, `Facts` (owners/history rows) |
| `receipt.py` | 429 | receipt engine shared with `hermes update` |
| `operations.py` / `build_operations.py` / `build_env.py` / `runtime_stage.py` | 333 / 257 / 145 / 52 | side envs, project envs, build-only environments for bundles/CI |
| `runtime.py` | 297 | PM runtime generations, resident runtime for payloads, `run_cli` |
| others (<300 each) | ~3,200 | termux libs (220 + 430 json), nix admission 254, uv cache health/prune 468, index config 261, security packages 147, libatomic 183, elf 90, network 135, shell 148, user_facing 156, progress 186, recovery 228, install_states 191, generation_retirement 79, testenv 54, defaults 100, pip_check 97, pnpm_release_age 149, native_build/build_compilers 164, misc |

Coupling: 189 non-test files outside `pm/` import pm (86 in `hermes_cli/`); 373 test files. `pm/` imports ~22 app
modules despite its "independent of the application graph" claim (`pm/runtime.py:1-5`): `hermes_constants` (9 sites),
`hermes_cli.runtime_state` (8), `hermes_cli.config`, `hermes_cli.venv_sync`, `hermes_cli._early_recovery`,
`hermes_cli.plugins_manifest`, `tools.computer_use.cua_backend`, `agent.proxy_sources.iron_proxy`, ... (rg of
`^from (hermes_cli|tools|agent|...)` in `pm/`). The PM runtime can import them only because `pm/launch.py:7` puts the
checkout on `sys.path`.

Adjacent owners outside scope that implement PM lifecycle: `hermes_bootstrap.py` 749, `hermes_cli/_early_recovery.py`
1,480, `hermes_cli/_launchers.py` 1,344, `hermes_cli/venv_sync.py` 875, `hermes_cli/runtime_state.py` 336.

## 4. State and lifecycles

### 4.1 State inventory

| State | Owner (writer) | Other writers | Lifecycle |
|---|---|---|---|
| `pm/lock.json` | `pm lock --bump`, `pm update` (`Lockfile.save` under `.lock.json.lock`, row-level conflict check `pm/lock.py:125-146`) | `termux_libs.repair` | committed to git |
| store entries + `fetch-*` | `_install` under `<store>/.install.lock` | `pm gc`, bundle staging | live while any facts row (any checkout, `owners`) references it; gc removes others |
| store `facts.json` | `Facts.record` read-merge-write under store lock (`pm/lock.py:256-266`) | gc `drop_dead_pins`, `forget(RETIRED_DEFAULTS)`; `_refresh_found_env` | shared across all checkouts on a machine; top row = last writer's selection, `previous` = other checkouts' pins |
| per-install `facts.json` (`packages.venv`) | `Facts.record_state` after `os.sync()` (`pm/install.py:911-914`) | none | THE commit point of a venv generation |
| venv generations | `Venv.apply` (`pm/packages.py:947-1011`) | `collect_generations` (gc, 24 h min age, `hermes_cli/runtime_state.py:219-255`), orphan sweep | immutable after build; removed when unselected, unleased, older than 24 h |
| pm-runtime generations + `selected.json` | `prepare_runtime` under prepare lock (`pm/runtime.py:142-188`) | `collect_runtime_generations` | rebuilt when `pm/pyproject.toml`, `pm/uv.lock` or base interpreter path change |
| test-environment / side env generations + `active.json` | `_ensure_generation` under `<root>/.install.lock` (`pm/operations.py:250-322`) | none | never collected (see 7) except whole-dir orphan sweep |
| leases | `lease_directory` flock on `<uuid>` file, released at exit (`hermes_cli/runtime_state.py:174-211`) | any reader prunes unlocked files | per process |
| `publication.json` | plugin/config publication journal (`hermes_cli/runtime_state.py:66-145`) | `recover_publication` at every sync and boot | exists only mid-publication |
| `inputs/` stamps | `record_activation_inputs` after a full bare install (`pm/environments.py:162-183`) | `_record_install_state` touches `.project-root` | read by `scripts/run-in-hermes-env` and `scripts/_activation.sh` for re-sync decisions |
| declined packages/extras | `pm install --without`, explicit install clears | `sync_venv` clears opted-in extras under lock | permanent per checkout |
| receipts | `receipt.finalize` under `.pm-write.lock` | `hermes update` (`hermes_cli/update_receipt.py`) | keep 20 `pm_*.json` |
| partials | downloader | `collect_partials` in gc | until complete or expired |

### 4.2 State machine: tool install (`pm/install.py:482-579`), all steps under the store lock

`S0 idle -> S1 locked -> S2 settled -> (current? -> S9 done) -> S3 fetched -> S4 staged+verified -> S5 old entry moved to .previous -> S6 new entry published+verified -> S7 facts row written (durable) -> S8 .previous discarded -> S9 downloads released`.

| Crash after | On disk | Recovery (next `_install` of same entry, `_settle_previous_entry` `:377-387`) |
|---|---|---|
| S3 (mid-download) | partial in `cache/partials`, `.staging-*` | download resumes from validated ranges; gc deletes `.staging-*` (`pm/cli.py:614-619`) |
| S4 | `fetch-<sha>` cached, `.staging-*` | refetch skipped (cache hit), staging deleted by gc |
| S5 | entry missing, `.previous-<entry>` present | facts row names entry but verify fails -> restore `.previous` |
| S6 | new bytes live, facts still old | facts digest != tree -> restore `.previous` (rollback) |
| S7 | facts new, `.previous` present | entry verifies against new facts -> discard `.previous` |

Atomic: `os.replace` of the entry dir, `durable_write_bytes` of facts (tmp+fsync+rename+dir fsync, `pm/filesystem.py:227-244`).
Not atomic: two-step rename S5/S6 (hence the restore point). Entry names include version+target, so a version bump publishes
beside the old entry and only same-version repins use the restore path. Windows held DLLs: replaced trees move to `.reclaim-*`
(`pm/install.py:273-308`).

### 4.3 State machine: venv sync and generation switch (`pm/install.py:1054-1151`, `pm/packages.py:947-1011`)

`begin receipt -> acquire installs/<key>/locks/install.lock (+legacy .install.lock; explicit waits forever, lazy 10 s then refuses "install-busy") -> carry pre-PM/declined extras -> recover_publication -> compute stamp = sha256(uv.lock digest, source layout digest, sorted extras, python pin, plugin members stamp) -> [stamp == recorded and selected venv has pyvenv.cfg] ? no-op : build -> re-check stamp unchanged -> publish plugin change (journal) -> os.sync() -> write facts.json packages.venv {stamp, extras, environment, resolved_lock} (COMMIT) -> finish_publication -> receipt.finalize`.

Build = new `environments/<uuid>/` with `.lease-managed`, `uv venv`, copy core source into `workspace/`, generate
workspace pyproject (core + plugin members), `uv lock` (when members) or `uv sync --frozen`, `uv pip check`, on repair a
validation import; any failure rmtree's the generation (`pm/packages.py:1007-1009`).

| Crash after | Effect | Recovery |
|---|---|---|
| mid-build | orphan generation dir | gc removes after 24 h if unleased (`hermes_cli/runtime_state.py:240-253`) |
| plugin publish, before commit | plugin code/config changed, facts unchanged | `recover_publication` sees facts digest == `facts_before` and not committed -> rolls back config/plugin dir (`hermes_cli/runtime_state.py:66-136`) |
| commit, before `finish_publication` | facts new | facts digest changed -> treated as committed, backup removed |

Reader side: `activate_dependencies` (`pm/environments.py:689-771`) at every boot takes the same lock with a 10 s
timeout, runs `recover_publication`, reads the selection, leases the generation and re-reads the selection until stable
if it did not get the lock. Running processes never switch generations; `generation_retirement.py` tells long-lived
services when to restart.

### 4.4 Lock inventory (cross-process)

1. `<store>/.install.lock` - store writers, machine-wide (`pm/store.py:524-539`); prints "waiting for ..." after 2 s.
2. `installs/<key>/locks/install.lock` + legacy `installs/<key>/.install.lock` (`moved_lock`, old first) - venv sync, gc, boot.
3. `installs/<key>/locks/prepare.lock` + legacy `pm-runtime/.prepare.lock` - PM runtime staging/collection.
4. `<env root>/.install.lock` - side/test environments.
5. `pm/.lock.json.lock` - lockfile writers.
6. `logs/update_receipts/.pm-write.lock` - receipts.
7. downloader per-partial locks in `cache/partials/.locks/`.
8. per-process lease files (flock) under `leases/`.
All are `flock(LOCK_EX|LOCK_NB)` polled every 50 ms or `msvcrt.locking` (`pm/filesystem.py:69-95`). Order used:
install lock -> store lock is taken by `sync_venv` callers that also `ensure` tools; `ensure()` for a `StatePackage`
explicitly drops the store lock before entering `sync_venv` (`pm/install.py:645-651`). Nothing enforces the order globally.

### 4.5 Implicit invariants (not enforced in one place)

- Entry names are single path components (`entry_component`, `fetch_entry_name`, `pm/store.py:405-421`; three call sites must remember).
- The facts write must follow `os.sync()` to be a completion marker; Windows has no equivalent (`pm/environments.py:331-350`).
- Every reader of the selection must lease before the collector's lock is released (documented in 3 docstrings).
- `owners` in store facts must be the install key of a still-existing state dir or gc may delete a live entry (`pm/cli.py:559-583`).
- Activation stamps advance only on a full bare install (`pm/cli.py:386-391`).
- PM runtime may import only stdlib-safe app modules; enforced by convention and `# noqa: TID251`.

## 5. Bloat map (ranked by estimated lines saved)

| # | Item | Evidence | Est. lines |
|---|---|---|---:|
| 1 | `scripts/` class (c) entries | see 5.1 | ~15,000 (+2,100 bookkeeping in `releases/`) |
| 2 | `.github/` class (c) workflows and CodeQL | see 5.2 | ~4,050 |
| 3 | Compat layers for pre-PM / older releases: legacy lock paths (`moved_lock`, `pm/filesystem.py:160-212`), legacy `.leases` (`runtime_state.py:158-171`), legacy facts without identity (`pm/cli.py:483-492`, `pm/lock.py:244-247`), `digest_matches` metadata fallback (`pm/store.py:356-359`), `as_spelled` runtime identity (`pm/runtime.py:157-160`), pre-PM venv carry (`carried_extras.py` 115, `extras.py:465-597`), `RETIRED_DEFAULTS`, old-updater import surface (`tests/compat/old_updater_surface.json` 1,726, `scripts/audit-old-updater-imports.py` 1,343, private aliases `runtime_state.py:18-28`) | lines cited | ~600 in pm + ~3,070 tests/scripts |
| 4 | Plugin-dependency subsystem living in pm (declarations, all-profile state, eviction, publication journal, workspace member folding) | `plugin_declarations.py` 998, `plugins_state.py` 383, `plugin_eviction.py` 495, `publication.py` 317, `workspace.py` member code ~600, `runtime_state.py` journal ~80 | ~1,500 of ~2,900 |
| 5 | Two Hermes-Setup drivers of the install.ps1 stage protocol: Rust port and TS original | `apps/bootstrap-installer/src-tauri/src/bootstrap.rs` 1,810 ("Direct port of runBootstrap", `:3`), `apps/desktop/electron/bootstrap-runner.ts` 1,050 | ~1,000 (owner: desktop) |
| 6 | Per-package classes in `packages.py` where a data row would do (Gh, Ripgrep, Just, CuaDriver, LlamaCpp x5, WhisperCpp: fetch template + layout + probe) | `pm/packages.py:1273-1999` | ~700 |
| 7 | Four parallel generation-slot implementations (venv, pm-runtime, test env, side env) with four pointer formats (`facts.json` row, `selected.json`, `active.json` x2), three lock spellings and two GC policies | `pm/packages.py:947-1011` + `hermes_cli/runtime_state.py:148-336`; `pm/runtime.py:142-235`; `pm/operations.py:250-322`; `pm/testenv.py` | ~700 -> one 250-line slot |
| 8 | uv-cache seeding from payload archives/dirs + uv cache health + prune | `pm/packages.py:339-900`, `uv_cache_health.py` 190, `uv_cache_prune.py` 278 | ~500 (guess: keep a 150-line prune) |
| 9 | Two receipt writers sharing one dir and lock | `pm/receipt.py`, `hermes_cli/update_receipt.py:248` | ~150 |
| 10 | `cli.py` progress rendering vs `progress.py`; `_enable_vt` Windows console code | `pm/cli.py:134-221`, `pm/progress.py` | ~150 |
| 11 | Terminal concerns misfiled in pm: `shell.py` (shell resolution), `user_facing.py` (terminal PATH) | `pm/shell.py:1`, `pm/user_facing.py:1` | move, ~0 net |
| 12 | Dead code: `receipt.record_platform` (no callers), `install_states.orphan_install_states` (tests only) | rg over repo excluding tests | ~10 |

### 5.1 `scripts/` classification

Totals (subagent survey, every one of the 391 files, 101,176 lines; callers by `rg` over `.github/`, justfile,
lefthook, Dockerfile, `docker/`, `nix/`, package.json files, installers, `pm/`, `hermes_cli/`, tests, docs):
(a) shipped/pipeline 186 files 52,672 lines (161 / 49,197 without `termux/`); (b) dev tooling 155 / 33,552;
(c) deletable 50 / 14,952. `termux/` (3,475) ships the aarch64 .deb through `desktop-bundled-release.yml` but is not on the
brief's platform list: the lead decides.

**(a) keep - shipped product or its pipeline (lines):** `install.sh` 1,386, `install.ps1` 1,826, `install.cmd` 28,
`gen-bootstrap-pins.py` 210 (run by `pm/cli.py:724`), `verify-bootstrap-version-stamp.py` 202, `write_install_stamp.py` 357
(`docker.yml:212`), `bundles/` 5,799 (21 files; `pm bundle`, `Dockerfile:218,233`), `build/` 3,356 (26; `Dockerfile:333,347`,
`nix/tui.nix:7`, run by `hermes_cli/source_build.py:21,116,162,173`), `build-bundle.sh` 58 / `.ps1` 170 (docs only),
`releases/` 14,668 (38; 97 CI hits, `hermes_cli/release_channels.py:165`; contains `authors_legacy.py` 2,043 + `authors.py` 79
used only by contributor bookkeeping -> (c)), `release.py` 865, `render-builds-table.py` 669, `release-content-types.json` 13,
`msix-shared.mjs` 424, `stage-msixbundle.mjs` 277, `bundle-store-msixbundle.mjs` 92, `smoke-payload.sh` 65,
`desktop-update/` 6,426 (spawned by `apps/desktop/electron/updater-process.ts:337-438`; dev-only children `repro.sh`,
`serve-ui.py`, `swap-selftest.sh` 474), `desktop-update.ps1` 16 (forwarder for old desktop versions),
`docker_config_migrate.py` 121 + `docker_rebootstrap_nous_session.py` 334 (run at container boot, `docker/stage2-hook.sh:715,802`),
`generate_icons.py` 1,048 + `generate-icons.mjs` 47, `build_skills_index.py` 486 (`deploy-site.yml:134`),
`windows-build-deps.ps1` 266 (via `pm/native_build.py:21`), `whatsapp-bridge/` 7,700 (31; run by
`gateway/platforms/whatsapp_common.py:308`; product code misfiled under scripts/), `ci/` build part 2,288 (11:
`desktop_commands`, `desktop_build_cache`, `linux_bundle_shell`, `linux_x64_userland.*`, `check_macos_notary_auth`,
`setup_toolchain`, `python_packages`, `pnpm_lock`, `archive_inputs`), `termux/` 3,475 (decide).

**(b) keep - developer tooling:** `check` 337 (`justfile:40`, `lint.yml:13`), `code_health/` 4,421, `ci/` lint/gate part 11,975
(74 files incl. 31 `catalog_core_imports/*.json`), `boundary_lint.py` 196 + baseline 657, `install_root_lint.py` 254 + baseline 67,
`lint_diff.py` 681, `pre_push.py` 979, 14 `check_*`/`check-*` guards 4,350 (largest `check-windows-footguns.py` 1,050,
`check_desktop_design_tokens.py` 1,015), test runner stack `run_tests.sh` 405 -> `run_tests_parallel.py` 1,829 ->
`run_tests_launch.py` 193 -> `run_tests_fork_child.py` 75, plus `run_tests_pooled.py` 508 (CI mode, `tests.yml:121`),
`run_tests/` 79, `run_tests_slice_weights.json` 495, `tool_store_pins.py` 63, `_activation.sh` 126, `run-in-hermes-env` 32,
`hermes-python` 15, `run-lefthook` 49, `hook-just` 9, `relock.sh` 19, `dev-sandbox.sh` 209, `sandbox/` 746 (`install-e2e.yml`),
`tests/` 769, generators `gen_gateway_contracts.py` 400, `gen_gateway_command_parity.py` 280, `gen_serve_handler_ledger.py` 228,
`gen_plugin_api_docs.py` 72, `gen_former_config_defaults.py` 145, `dump_*` 100, `build_model_catalog.py` 128,
`validate_plugin_catalog.py` 465, `scan_plugin_payloads.py` 217, `vitest-worker-slots.mjs` 110 + `.d.mts` 8 + `worker_slots.py` 253,
`audit-old-updater-imports.py` 1,343 (keeps old updaters working mid-update; drop with the compat surface, 5 #3),
`move/generate_shims.py` 262 (only while module-move shims exist).

**(c) delete (rg: no product or CI caller; tests/docs-only noted):** `ci/` reporting part 4,226 (14: `timings_report`,
`live_comment`, `assemble_review_comment`, `review_status`, `cache_report`, `codeql_alert_drift`, `codeql_maintenance_issue`,
`skills_index_watchdog_issue`, `pr_diff_report`, `pm_cache_log`, `check_ci_budgets` + json, `check_contributor_emails`,
`check_infographic_images`), `move/` codemods 4,236 (9 files; justfile recipes + tests only), `update-test/` 1,653 (manual kit),
`smoke_nemo_relay_shared_metrics.py` 977 (docs/tests), `iso-certify.py` 626, `profile-tui.py` 625, `contributor_audit.py` 499,
`discord-voice-doctor.py` 396, `generate_conformance_vectors.py` 266 (tests only), `e2e_shared_metrics_staging.py` 197,
`probe_active_session_exclusivity.py` 193, `micro_compaction_report.py` 172, `observability/` 151 (docs only),
`audit_pr_attribution.py` 151, `add_contributor.py` 138, `aa_quality_sync.py` 97, `launch_capture_probe.sh` 82,
`keystroke_diagnostic.py` 81 (docs only), `_activation.py` 71 (tests only), `windows_e2e_harness.ps1` 48, `kill_modal.sh` 34,
`capture-cage-terminal.sh` 18, `hermes-gateway` 12 ("historical" entry; only `tests/hermes_cli/test_source_launcher_publication.py:26`
names it), `dev-minimal-sandbox.sh` 3. Plus `releases/authors_legacy.py` + `authors.py` 2,122 if contributor bookkeeping goes.

Duplications inside scripts/: two git-hook systems (lefthook -> `run-lefthook` -> `hook-just`, and `scripts/check --install-hook`
-> `pre_push.py`; both run ruff and the shims check); four contributor-attribution tools; per-file vs pooled test execution modes
(keep one); lint guards loaded both as subprocesses (`scripts/check:109`) and in-process (`code_health/guard_runner.py:236`).
Product runtime paths that must survive a move: see 6 #7 plus `hermes_cli/update_stage.py:119` (`desktop-update/update-panel.js`),
`hermes_cli/update_cmd_windows.py:1247` (copies installers), `hermes_agent/compat/required_names.py:237` (pins
`scripts/docker_config_migrate.py` by path).

### 5.2 `.github/` classification (110 files)

Totals: (a) shipped build/release 27 files ~8,451 lines; (b) developer CI 31 files ~5,614; (c) deletable 52 files ~4,047
(CodeQL alone 32 files ~1,450). Required checks on `main`/`release/*` (live ruleset): `All required checks pass (v2)`
(`ci.yaml` `all-checks-pass`) and `Plugin catalog trusted-tier approval`; code-owner review required, so `CODEOWNERS` stays.

| Class | Files |
|---|---|
| (a) keep | `stable-release.yml` 1,180, `stable-release-publication.yml` 114, `canary-release.yml` 100, `desktop-bundled-release.yml` 2,347, `desktop-release-linux.yml` 384, `desktop-release-win32-bundle.yml` 268, `desktop-release-publish.yml` 175, `desktop-bundle-smoke.yml` 353, `docker.yml` 808, `sandbox-image.yml` 225, `nix.yml` 210 (check only, publishes nothing), `pm-bundle.yml` 147, `termux-verify.yml` 160, `deploy-site.yml` 353, `skills-index.yml` 108 (feeds `tools/skills_hub_search.py` live), `bootstrap-installer-build.yml` 291 (manual dispatch, 1 run ever, failed); actions `setup-pm` (296+61+107), `setup-windows-build-deps`, `desktop-build-cache`, `build-termux-deb`, `retry`, `get-app-token`, `detect-changes`, `e2e-screen-record` |
| (b) keep | `ci.yaml` 533, `tests.yml` 449, `tests-os.yml` 531, `lint.yml` 201, `js-tests.yml` 182, `rust-tests.yml` 83, `catalog-tests.yml` 59, `remote-backends.yml` 83, `bootstrap-installer.yml` 164, `docs-site-checks.yml` 76, `e2e-desktop-core.yml` 119, `e2e-desktop-update.yml` 133, `repo-guards.yml` 470, `plugin-catalog-ci.yml` 83, `plugin-catalog-review-relay.yml` 25, `plugin-catalog-trusted-tier.yml` 71, `windows-bundle-sdk.yml` 47, release gates `install-e2e*.yml` (6 files, 1,465), `windows-venv-e2e.yml` 119, `windows-install-update-e2e.yml` 204; `check-clean-worktree`, `plugin-validate` (public action for external repos), `scripts/run-workspace-checks.mjs`, `CODEOWNERS`, `dependabot.yml`, `blob-size-allowlist.txt` |
| (c) delete | `archive-inputs.yml` 49 (3rd copy of a job inlined in stable-release and desktop-bundled-release), `canary-e2e.yml` 73 (copy of stable's calls), `install-e2e-red.yml` 51, `ci-review-comment.yml` 80, `label-rerun.yml` 69, `js-autofix.yml` 275, `catalog-core-imports.yml` 88, `catalog-dead-repos.yml` 79, `codeql.yml` 228 + `codeql-canaries.yml` 44 + `.github/codeql/**` (~1,180; also drop the repo-guards trusted-functions step), `osv-scanner.yml` 51, `docs-search-monitor.yml` 65, `skills-index-freshness.yml` 121, `live-providers.yml` 135 (last run 2026-10-12), `windows-desktop-attach-e2e.yml` 110, `actions/nix-setup` 18 (0 callers), `actionlint.yaml` 26 (nothing runs actionlint), `workflows/README.md` 657 (stale: misses 7 workflows), issue/PR templates 449 (metadata; keep if wanted) |

Broken references: `scripts/termux/runtime_libs.json` does not exist but is named in `archive-inputs.yml:9` and four
`hashFiles` cache keys in `actions/build-termux-deb/action.yml:44,92,150,197` (keys silently weaker). Duplicated jobs:
`assemble-win32-bundle` in `desktop-bundled-release.yml:1678` and `desktop-release-win32-bundle.yml` (~66% similar).

Release chain: `canary-release` (cron) or `scripts/release.py` dispatches `stable-release` -> gates (ci, nix, pm-bundle,
termux-verify, windows-venv-e2e, install-e2e, signed upgrade acceptance) -> `acceptance` -> publish Docker, bundles (MS
Store via `desktop-release-publish`), canary and Linux feeds -> CDN77 purge. macOS arm64 dmg+zip, MSIX x64 and arm64,
msixbundle: `desktop-bundled-release`. No Intel macOS build. Linux CLI = git-based `install.sh`; AppImages are diagnostic
canary-only. Docker: `docker.yml` (`:main` on push, versioned/stable/latest on release). Nix: flake check only, no cache
push. No PyPI or npm publishing anywhere.

### 5.3 Other packaging files

| Item | Class | Notes |
|---|---|---|
| `apps/bootstrap-installer/` 10,037 | (a) | Hermes-Setup shipped (docs `getting-started/installation.md`, desktop update hand-off); `marker_tests.rs` 1,661 and `update.rs` 1,334 are the bulk; duplicate of the TS runner (5 #5) |
| `nix/` 6,347 | (a) | `checks.nix` 1,764 + `moduleCommon.nix` 1,203 + `nixosModules.nix` 716; `node-gyp-11-4-0-package-lock.json` 5,246 is vendored data |
| `Dockerfile` 596, `docker/` 1,716 | (a) | `docker/stage2-hook.sh` 877 is the UID/volume remap; `sandbox-desktop.Dockerfile` + smoke feed `sandbox-image.yml` |
| `setup-hermes.sh` 307 / `.ps1` 156, `activate*` 448 | (b) dev entry | both stage uv from `pm/lock.json` in shell before Python exists (duplicates `scripts/install.sh` bootstrap logic) |
| `setup.py` 99 | (a) guard | exists only to refuse wheels outside Nix |
| `justfile` 260, `lefthook.yml` 58 | (b) | recipes wrap `scripts/` |

## 6. Conflicts

1. PM claims independence from the app (`pm/runtime.py:1-5`, `pm/__init__.py:13-16`) but imports ~22 app modules, including
   `tools.computer_use.cua_backend` during a tool probe (`pm/packages.py:1591-1599`), which pulls `bots.desktop`,
   `terminal_backends` and `tools.results` (0.72 s of a no-op install profile). The app in turn reaches back into PM
   internals with `# noqa: TID251` (`pm/cli.py:533,659`).
2. The store lock lives in `pm/store.py`, the per-install lock, leases and the publication journal live in
   `hermes_cli/runtime_state.py`, the side-env lock in `pm/operations.py`, and the lock primitive in `pm/filesystem.py`.
   Three generation collectors (`collect_generations`, `collect_runtime_generations`, orphan sweep) each re-implement
   the "unselected and unleased" test.
3. Two sources of truth for "is the venv current": the PM stamp in `installs/<key>/facts.json` (`pm/install.py:775-797`)
   and the mtime stamps in `installs/<key>/inputs/` read by `scripts/run-in-hermes-env` and `scripts/_activation.sh`
   (`pm/environments.py:145-183`). They can disagree: a sync from `hermes update` or a lazy extra changes the stamp
   without touching `inputs/`.
4. Shared store vs per-checkout facts: the store is machine-wide (`~/.hermes/tools`), so its `facts.json` top row is
   "whatever checkout wrote last" and every reader must use `Facts.selected` views (`pm/lock.py:176-185,383-411`). Selection is
   per checkout in `installs/<key>/`, yet tool selection is not.
5. Store root resolution has 5 inputs in priority order (`HERMES_RUNTIME_DIR`, payload manifest, install stamp
   `runtimeDir`, borrowing-root owner via the checkout launcher, default root; `pm/environments.py:77-128,287-328`).
   `HERMES_RUNTIME_DIR` is set by `pm/runtime.py:32` for every PM child, so a child's store always equals the parent's
   resolved one, while writes go to `writable_store_root()` (`pm/paths.py:65-70`), a second root when sealed.
6. Receipts: `pm/receipt.py` and `hermes_cli/update_receipt.py` both write `logs/update_receipts/` under one lock with two
   pointer files; `pm status` and the desktop read `latest.json`, the dashboard reads `latest-update.json`.
7. Product code depends on `scripts/`: `pm bundle` imports `scripts.bundles.native` (`pm/cli.py:1025`), `pm lock --bump`
   execs `scripts/gen-bootstrap-pins.py` (`pm/cli.py:724`), the Dockerfile copies `scripts/bundles/payload.py`,
   `scripts/build/*.mjs`, `scripts/generate_icons.py` (`Dockerfile:218,333-348`).
8. Release-age policy text vs config: `pm/AGENTS.md` says certifi is the only `exclude-newer-package` entry;
   `pyproject.toml` also pins `ty` to a cutoff whose own comment says remove after 2026-12-06 (`pyproject.toml:721`). `pyproject.toml:712` cites
   `pm/workspace.py::_trust_core_lock`, which does not exist (`_without_release_age`, `pm/workspace.py:283`).

## 7. Misaligned execution

1. Superseded test-environment and side-environment generations are never reclaimed. `_ensure_generation` writes a new
   `gen-<uuid>` and only repoints `active.json` (`pm/operations.py:305-322`); `pm gc` collects store entries, venv
   generations and PM runtime generations only (`pm/cli.py:628-654`); `rg 'gen-'` over non-test code finds no remover.
   Each test environment generation here is 181 MB (`du`). Docs promise gc removes "unused lease-managed Python
   generations" (`package-management.md:656`).
2. A no-op `hermes pm install` mutates state: it writes a new receipt every run (3 runs -> 3 `pm_*sync*.json`, observed),
   rewrites `installs/<key>/inputs/` (rmtree + recreate, `pm/environments.py:172`), and the store interpreter writes
   `__pycache__` into the shared store (`baseline-runtime/python-*/lib/python3.14/unittest/__pycache__` appeared).
3. "Explicit install re-verifies bytes" costs a full tree hash of every tool plus a `--version` probe subprocess per tool
   on every bare install (`pm/install.py:667` `verify=explicit and verify`; `pm/packages.py:97-123`): 2.1 s of a 4.1 s
   profiled no-op, 13 child processes. Activation passes `--trust-recorded` to avoid it; the installers do not.
4. The venv stamp parses every bundled plugin manifest (92 YAML loads, 0.85 s profiled) twice per sync even when no plugin
   contributes members (this baseline's workspace has no `[tool.uv.workspace]`): `pm/packages.py:944`,
   `pm/workspace.py:496-538`.
5. Every venv generation carries a 108 MB copy of the core source tree (`workspace/`, `pm/workspace.py:173-229`) that the
   editable install points at, while boot puts the real checkout first on `sys.path` and strips the venv's console
   scripts from use (`pm/environments.py:745-758`, #124627). The copy is a build input only; the runtime never reads it.
6. `hermes pm status` is documented "machine-readable" (`pm/cli.py:1113`) but prints a non-JSON sentence with exit 0 when no
   receipt exists (`pm/cli.py:936-938`).
7. Unselected aborted venv generations wait 24 h before gc even though a failed build already rmtree's itself; the min age
   only delays reclaiming superseded ones (`hermes_cli/runtime_state.py:220,251`).

## 8. Performance (measured with `/home/dev/workspaces/_refs/b.sh`, baseline home untouched except no-op installs)

Host load was 28-50 on 24 cores during the run; numbers are min/median of N, the quiet-period sample is shown.

| Command | N | wall | user CPU | processes |
|---|---:|---|---|---|
| `python -c pass` (app venv) | 10 | 0.02 s | 0.01 s | 1 |
| `hermes pm status` | 10 | 0.20 s (0.20-0.23) | 0.15 s | 3: app python -> `-c import packaging, ...` validation child (`pm/runtime.py:113-125`, run on every call via `prepare_runtime` `:164-168`) -> runtime python `pm/launch.py` |
| `hermes pm install` (no-op) | 5 | 2.7-2.9 s | 2.0 s | 3 + 13 children inside the runtime (one `--version` probe per tool, `pm/packages.py:107-114`) |
| `hermes pm install --trust-recorded` (no-op) | 5 | 0.84-0.98 s | 0.7 s | same minus re-hash |

`pm status` breakdown (quiet, 5 runs, in-process timers): `import pm.cli` 0.04 s (of which `pm.termux_libs` 28 ms and
`pm.update` 16 ms, unused by `status`), `runtime_command` incl. validation child 0.045 s, runtime child 0.077 s. The
command reads one JSON file; an in-process read would cost ~0.03 s total.

No-op install profile (cProfile in the runtime, 4.15 s under profiler): tree digest of 8 store entries 2.14 s
(`pm/store.py:362`, `hashlib.update` 0.67 s self, 37,555 calls), workspace member discovery 0.92 s (92 ruamel YAML loads
0.85 s, `pm/workspace.py:496-538`, called twice through `expected_stamp`), cua-driver probe env importing app modules
0.73 s (`pm/packages.py:1591`), `pathlib.relative_to` 12,099 calls 0.75 s cumulative, `tomllib` parse of `uv.lock`
(7,395 lines) on each stamp. Fresh full setup (from the brief): 188 s wall, 28 s user, mostly downloads.

Startup path (every `hermes` launch, not only `pm`): `hermes_bootstrap.py` + `pm/environments.py`
`activate_dependencies` take the per-install lock (two `flock` files via `moved_lock`), run `recover_publication`,
read `facts.json`, create a lease file and `flock` it, prune unlocked lease files (one `open` + `flock` per stale file),
and `site.addsitedir` the generation (`pm/environments.py:689-771`). `store_first_path` resolves all store roots once per
call (`pm/install.py:1221-1271`, noted as ~11 ms -> <1 ms in its comment).

Disk: per checkout one venv generation 366 MB + `workspace/` 108 MB source copy, test environment 181 MB per generation
(never reclaimed), PM runtime 3.4 MB per generation; shared tool store 1.5 GB here (chromium dominates).

## 9. Proposed shape

Constraints that fix the shape: the CLI table in 2.1 (flags, glyph lines, stdout-only-path for `pm environment`, exit
codes), `pm/lock.json` schema (Nix reads it), the on-disk layout in 2.2 (existing installs must keep booting and gc must
honour leases of processes started before the switch), receipts schema (desktop reads `latest.json`), installer flags and
the install.ps1 stage protocol (Hermes-Setup), env vars and two config keys in 2.3, the 9 targets, and "a running process
never switches generations".

Core data types (frozen dataclasses, parsed once at the boundary):

```
Target            Enum of the 9 triples; detect() is the only probe (today pm/store.py:40-192).
Artifact          url, sha256 (64-hex validated at parse)
Pin               name, version, artifacts: Mapping[Target | "any", tuple[Artifact, ...]]
Lock              schema, pins; load(path) / with_pin(...) / save(path) with row conflict check
PackageDef        name, deps, flags {optional, default, internal, on_path}, url template, binary_rel per target,
                  env exports, probe argv | None, hooks: unpack/stage/verify (only for python, node/npm, git, chromium,
                  llamacpp multi-archive, bionic .deb)
ToolRecord        entry, version, target, artifacts, digest, env, owners        (store facts row)
Slot              root, pointer file, lock path, lease dir, kind: venv | pm-runtime | test | side:<name>
Generation        slot, id, inputs_digest, path
Selection         generation id + inputs digest + payload (extras, resolved_lock)  -> one JSON shape for all slots
Receipt           the current schema
```

Modules (target ~7,000 lines of Python for pm, from ~19,900):

| Module | Job | Lines |
|---|---|---:|
| `pm/targets.py` | Target detection (arch translation, musl, bionic) | 150 |
| `pm/lockfile.py` | Lock/Pin/Artifact parse+save; Facts (ToolRecord rows, owners) | 300 |
| `pm/fs.py` | locks (one primitive, one ordering rule), durable write, Windows long paths/ACL | 350 |
| `pm/download.py` | resumable sha-verified downloads + mirror fallback | 450 |
| `pm/store.py` | fetch -> unpack (containment) -> verify -> publish with `.previous` restore; gc | 400 |
| `pm/packages.py` | PackageDef table + the 6 hook functions | 800 |
| `pm/slots.py` | generic generation slot: build in fresh dir, `os.sync`, atomic pointer write, lease, collect (unselected and unleased, any age once aborted) - replaces 4 implementations | 250 |
| `pm/venv.py` | stamp, uv engine calls (`venv`, `lock`, `sync --frozen`, `pip check`), extras policy, declines, frozen features | 700 |
| `pm/plugin_deps.py` | plugin Python deps: read declarations from one cached index, union as uv workspace members, evict on update | 700 |
| `pm/runtime.py` + `worker.py` + `client.py` | isolated PM interpreter, JSON-lines worker, app-side client (no app imports inside the runtime) | 500 |
| `pm/cli.py` | argparse + command bodies, one progress renderer | 600 |
| `pm/update.py` | `pm update`, `--termux`, `--pnpm` release-age hints | 450 |
| `pm/receipt.py` | receipts (shared with `hermes update` through one writer) | 200 |
| `pm/index_config.py`, `pm/nix.py`, `pm/termux.py` | uv/pip/npm index bridging; Nix admission; Termux pool pins | 600 |
| `pm/environments.py` | boot-time selection (stdlib only), shell export | 350 |

Design choices that remove mass (each a proposal, verify before adopting):
- One `Slot` abstraction for venv, PM runtime, test env and side envs, with gc covering all of them (fixes 7.1).
- Install core into the venv as a non-project dependency set (`uv sync --no-install-project`) and run from the checkout,
  dropping the 108 MB `workspace/` source copy per generation (7.5); keep a generated workspace only for plugin members.
  Guess: the copy exists for read-only signed payloads (`pm/workspace.py:174`); payloads already ship their own venv.
- Bare `pm install` trusts recorded digests by default and re-hashes only on `pm doctor` / `--verify` (7.3);
  write receipts and activation stamps only when something changed (7.2).
- Cache the plugin-declaration scan by manifest mtimes (7.4).
- Drop every legacy path in 5 #3 after one release that writes only the new layout; gate with a one-shot migration in
  `environments.py`.
- PM runtime imports no app module: move `cua_driver_child_env`, iron-proxy and config readers' needed facts into PM or
  pass them in the request (6.1).
- `scripts/`: keep the class (a)/(b) set in 5.1; delete class (c). `.github/`: delete class (c) in 5.2 and the duplicate
  jobs; Hermes-Setup and desktop should share one stage-protocol driver (owner: desktop).

Target totals for this scope: pm ~7,000 (from ~19,900); scripts ~84,000 (from 101,176; a + b), less if the test-runner modes and hook systems are collapsed; `.github/` ~13,500 (from 18,111);
bootstrap-installer, nix, docker unchanged except the runner duplication.
