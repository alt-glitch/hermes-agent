# Plan: pm (runtime provisioning, exact-pin lock, generations) and packaging

Lead id `pm`, worktree `/home/dev/workspaces/_refs/wt2/pm`, branch `rw/pm`, wrapper
`/home/dev/workspaces/_refs/wt2/pm.sh` (it sets `HERMES_RUNTIME_DIR` to the SHARED baseline store:
every pm run here overrides `HERMES_RUNTIME_DIR` and `HERMES_HOME`). Scratch and evidence:
`/home/dev/workspaces/_refs/tmp/pm/` (`bb.sh` = main on a private hardlink copy of its home and
store `main/`; `rr.sh` = this pm on `r1/`; `rh.sh` = this tree's `hermes` launcher on `r1/`;
`bench.json`, `floor.py`; `broken/run.py` + `broken/results.txt` = the broken-variant evidence).
I own `src/pm/`, `packaging/`, `tests/{property,integration,differential}/test_pm_*.py`,
`tests/integration/test_packaging_*.py`.

## Interface table (what other leads code against)

`pm` is standard library only and imports nothing from `hermes`. Names below are importable from
the package root `pm` (resolved lazily) unless a module is named.

| Name | One line |
|---|---|
| `pm.cli.main(argv: list[str] \| None = None) -> int` | the whole `hermes pm ...` subtree (help byte-identical to main); `python -m pm ...` is the same |
| `pm.cli.build_parser() -> (parser, lock_subparser)` | the `hermes pm` argparse tree, for help and completion |
| `pm.cli.COMMANDS: Mapping[str, Callable[[argparse.Namespace], int]]` | per-command handlers: install, lock, repair, update, status, env, doctor, gc, bundle, environment |
| `Layout.resolve(environ=None, checkout=None, target=None) -> Layout` | where everything is: `home` (HERMES_HOME), `root` (data root), `store`, `state` (`<root>/installs/<key>`), `receipts`, `target` |
| `Extras.load(layout) -> Extras` | the checkout's extras (`pyproject.toml`), parsed once; hold one per process |
| `Extras.declared -> tuple[str, ...]` | extras this checkout declares (PEP 503 names) |
| `Extras.available(name) -> bool` | installed and importable here (`find_spec` of its anchors; `[tool.hermes.extras-anchors]`, default `name` with `-`→`_`) |
| `Extras.supported(name) -> bool` | its `[tool.hermes.extras-platforms]` PEP 508 gate admits this machine |
| `Extras.ensure(name) -> None` | build a generation with the extra and import from it in this process; `InstallError` when unsupported, declined (`--without`), or lazy installs are off (`security.allow_lazy_installs`, `HERMES_DISABLE_LAZY_INSTALLS`) |
| `find_tool(layout, name) -> Tool \| None` / `ensure_tool(layout, name) -> Tool` | a provisioned tool: `Tool.entry`, `Tool.binary`, `Tool.executable` (raises if none), `Tool.env` |
| `tool_env(layout, names=(), base=None) -> dict[str, str]` | env pm contributes (PATH prepends, `PLAYWRIGHT_BROWSERS_PATH`) |
| `environment_python(layout, name, requirements) -> Path` | a side environment's interpreter (`hermes pm environment`) |
| `lazy_installs_allowed(layout) -> bool` | the lazy-install policy |
| `InstallError(subject, cause, remedy="")` | the one error a caller catches |
| `ObligationLedger(path, update_lock)` | restart debts for `hermes update`: `intend`, `accept` (by the service, while the update lease is held), `void` (only once it is free), `discharge(service, incarnation, successor, generation)` (successor must have started later and run), `owed()` |
| `ProcessId.current()` / `.read(pid)` / `.running()` / `.succeeds(other)` | pid plus start time (pm's own; `hermes.core.proc` is not imported) |
| `Target`, `Version` | the 9 targets; one total version order |
| launcher `<checkout>/.hermes/bin/hermes` (`hermes.cmd`) | written by `pm install`; runs `pm._boot` in the store Python |

## Design (decisions)

- D1 No pm runtime venv: pm is stdlib only and runs in whatever Python starts it. main's
  `pm-runtime` family and its worker/client RPC are gone (survey §3, ~1.5k lines).
- D2 One `Family` (`_generation.py`: `<root>/<id>/` + `selected.json` + `.lock` lease + shared
  `leases/<id>.lock`) for the app venv (`installs/<key>/venv`), the test environment
  (`installs/<key>/test-environment`) and side environments (`HERMES_HOME/environments/NAME`).
  One collector: unselected, unleased, past the 1 h grace (never-selected: at once). Readers read,
  lease (shared kernel lock, uv's cache pattern), re-read (formal `GenerationGcNew`).
- D3 Liveness: kernel locks only. `Lease` = exclusive lock + advisory record `{token, holder}`;
  the token grows per acquisition; every selection/record write is fenced on it. No pid judged.
- D4 Store: immutable entries renamed into place whole; deletion renames to `.trash-*` first;
  `store.json` records identity, digest and users; the record drops an entry before its tree goes;
  unrecorded directories are never trusted. Downloads are content-addressed and verified before
  their final rename.
- D5 No-op = read state: a bare install compares lock, store.json, state.json, the selection and
  the launcher bytes, then prints and returns. No hashing (doctor re-hashes), no subprocess, no
  write, no receipt.
- D6 Taking over main: in one step per file under the store/install lock (`_migrate.py`): main's
  `<store>/facts.json` rows become `store.json` entries (digest recomputed once), the checkout's
  declined records become intent, main's pointer files go; main's `active.json` roots are retired
  into the family with the grace; main's venv/pm-runtime generations go once no main lease is held.
- D7 Versions: one `Version` (PEP 440 order; semver prereleases by semver; build parts as PEP
  440 local). Targets positive: a package supports exactly its lock rows (PM-08).
- D8 Release age: `pm update` and `pm lock --bump` refuse a release younger than 3 days
  (`HERMES_PM_RELEASE_AGE_DAYS`); `pm lock` relocks uv.lock under pyproject's `exclude-newer`.
- D9 The launcher boots through `pm._boot`: `hermes pm ...` runs pm without the environment (so
  repair always works); otherwise select → lease → re-read → ABI check (cache tag, ABI flags,
  platform, libc: PM-12) → inputs check (install if stale) → exec the generation's `hermes`
  with the lease descriptor inherited.
- D10 Restart obligations: `ObligationLedger` (append-only JSONL under a kernel lock), the
  formal `pm_obligation` design; pm provides it, `hermes update` (services) writes it.

## Slices

- [x] S1 store, lock and generation types + property tests — b89f8eaac6, crash machine 204db211e5,
      sequences 02c451153b. PM-01 lease, PM-02/03/07 crash, PM-05 ledger, PM-07/08 lock, PM-09
      version, PM-10/13 extras, PM-11 state files, PM-12 ABI. Broken variants: all 11 fail.
- [x] S2 status, env, doctor — 6e4bb59272. Help pages == main (11 pages,
      tests/differential/test_pm_cli.py), flag errors == main (5), target and all 198 lock rows == main.
- [x] S3 install, repair end to end — 6e4bb59272, integration 5fd88eddd2/02c451153b (9 tests,
      local HTTP upstream, real CPython + uv, offline). Real run on `r1` (main's store copy):
      takeover + venv in 1.7 s.
- [x] S4 lock (relock + `--bump`) with release age — 6e4bb59272 (`--bump` live-tested only via
      `update --check`).
- [x] S5 update, gc, bundle, environment — 6e4bb59272; bundle built for linux-x64 on this host,
      its `bin/hermes --version` runs.
- [x] S6 measurements — 7ad2df7f8c (below).
- [x] S7 packaging (agent, re-checked): install.sh/.ps1/.cmd bedbb239e3 + 4a0883190b, activate*
      2ce02427e5, Docker be335b5601, Nix flake 3e8bc6447e, Termux + dmg/AppImage/MSIX 4908f15dcc,
      53a6d3df9b; `packaging/README.md`. PM-15 libc probe parity a1047f7a14. Bundle fixes
      781779d214. 2,278 lines under packaging/ + 50 flake.nix.
- [x] S8 real-world checks: a real install from the network (72 s wall, 9.4 s user; all tools run;
      found the __pycache__ digest defect, 34a0787d0d); `pm gc` on a copy of main's home and store
      (found gc removing every tool before taking over main's records, fixed 781779d214, test
      4b5a6107d4).

Lines: `src/pm` 5,119 (budget 7k). Tests: 1,528+ lines (property 9 files, integration 1,
differential 1).

## Measurements (S6)

`scripts/metrics/bench.py`, 9 runs per side alternating, load 6.8 on 24 cores; main =
`_refs/tmp/pm/bb.sh hermes` (private copy of main's home and store), new = this tree's launcher.

| Case | main | new | ratio |
|---|---|---|---|
| `hermes pm status` | 186.7 ms [179.6..196.1] | 39.3 ms [38.3..42.7] | 4.7x |
| `hermes pm install` (no-op) | 1646.7 ms [1620.0..1716.9] | 58.2 ms [54.4..65.0] | 28.3x |

Launcher (`launch.py`, 15 runs): `hermes --version` through `<checkout>/.hermes/bin/hermes` costs
about 23 ms over the generation's own `hermes` (store Python start 7.4 ms, pm's boot imports
~12 ms: `typing`, `pathlib`; the stamp check is four stats).

Limiter (`floor.py`, 15 runs): the store Python's start is 7.6 ms; `import argparse` (with
3.14's `_colorize`) brings it to 12.7 ms; pm's modules (about 20 frozen dataclasses, `typing`,
`pathlib`) take the no-op install to ~50 ms. Reading the state itself (4 JSON files, one
`uv.lock` hash) is under 2 ms. main's no-op spent its time re-verifying (tree hashes, probes) and
in three processes.

## Interfaces I added for others

- `src/hermes/cli/entry.py` (cli lead's): `main()` hands `hermes [-p NAME] pm ...` to
  `pm.cli.main(argv after pm)` before the table parser (`_run_pm`). `outputs/pm-help.txt` now
  matches (contract check: outputs 7 of 12, all 451 of 497).

## Intended differences from main (no golden file covers them)

1. A no-op `pm install` writes nothing: no receipt, no `inputs/` stamps, no `__pycache__` in the
   store (main wrote three files per run, survey §7.2).
2. A bare `pm install` trusts recorded digests; `pm doctor` re-hashes. `--trust-recorded` is
   accepted and changes nothing (main re-hashed every entry on every explicit install, 2.1 s).
3. `pm update`/`pm lock --bump` refuse releases younger than 3 days (main had no age floor for
   tool pins). Packages without a URL template (python/PBS, ffmpeg, chromium, git, llama.cpp,
   whisper.cpp, bws, iron-proxy, dmgbuild) report "no upstream source (pinned by hand)".
4. Store layout: `store.json` replaces `<store>/facts.json`; per-checkout `state.json` replaces
   `installs/<key>/facts.json`, `declined-*.json`, `inputs/`, `bootstrap/`; venv generations
   live in `installs/<key>/venv/<id>/`. Taken over automatically (D6).
5. `pm doctor` "n/a" lines name the pinned targets instead of main's per-package prose.
6. `pm lock` prints "Next: run `hermes pm install` to sync the environments" (main pointed at
   `source ./activate`); no opt-in-extras hint.
7. Side and test environments are now collected by `pm gc` (main never reclaimed them: formal
   `GenerationGcOld` counterexample).
8. iron-proxy's GPG signature check is not run (its sha256 pins already fix the bytes).

## Not done

- No live `pm lock --bump`/`pm update` apply against upstream (only `--check`); termux repin
  not exercised.
- Windows and macOS paths (LockFileEx, `retry_held`, `.cmd` launcher quoting, SFX git, VC
  runtime, ProcessId on darwin/win32) are written, not executed (Linux host).
- Plugin Python dependencies (main's plugin_* modules) and uv-cache seeding from payloads: the
  rewrite has no plugins yet.
- A sealed/bundle mode for pm inside a payload (main's `sealed()`), Nix admission
  (`provided by the Nix package`), `HERMES_INSTALL_STATE_DIR`.
- `--target` cross staging is written, untested.
- Packaging not executed here: macOS (dmg, Rosetta), Windows (install.ps1/.cmd real run,
  activate.ps1, MSIX/makeappx; a payload `bin\hermes.exe` for the MSIX alias does not exist),
  Termux (install.sh on bionic, build-deb.sh), AppImage (no appimagetool), arm64 Docker/Nix.
  Executed: shellcheck/sh -n on all shell; pwsh parse + manifest/stage modes in a container;
  docker build + UID remap; `nix flake check --all-systems` and package builds in nixos/nix;
  install.sh fresh install into a temp home (57 s) and converging re-runs (0.4 s).

## For others

- cli lead: keep (or reshape) `_run_pm` in `entry.py`; `hermes pm ...` through the launcher
  never reaches `hermes.cli`.
- core/tools lead: `pm.Extras` is the extras API (table above); anchors move to pyproject
  `[tool.hermes.extras-anchors]` when extras are added.
- services lead (`hermes update`): `pm.ObligationLedger` is the restart-debt record; run
  `python -m pm install` after moving the checkout; `HERMES_UPDATE_ID` is copied into receipts.
- core lead: `src/hermes/core/config/yaml.py` imports `ruamel.yaml.cyaml` unconditionally; with
  no ruamel.yaml.clib on 3.14 `hermes --version` fails once a config.yaml exists, so a fresh
  `install.sh` fails at its python-deps check (found by the packaging agent).
- cli lead: bundles now write `manifest.json` `commit`; `--version` from a payload prints
  `vunknown` until the version reader uses it.
- overall lead: main's updater runs `python -m pm.cli` from the checkout root; the new tree's pm
  is under `src/`, so an update from main to this tree must run `PYTHONPATH=src python -m pm install`.

## From deps (2026-12-11 ~14:30 UTC): TLS trust moves to truststore (slice 1 of `plans/deps.md`)
`main` trusts the OS certificate store through `truststore` (2f20ceb6f7); this tree trusts certifi's bundle in
several clients, so a corporate root installed on the machine does not verify. On `rw/deps` I add
`hermes.core.tls` (`install()`, `context(environ, *, verify, ca_bundle, client_cert)`: `main`'s rules: a
provider's `ssl_ca_cert` replaces the store, `ssl_verify: false` turns checks off, `SSL_CERT_FILE` adds on top)
and change only the lines that build an `ssl` context: `model/client.py` `_tls`, `model/credentials/login/_flow.py`
`transport`, `tools/net/_http.py` `_tls`, `tools/mcp/_transports.py` `_tls`, `gateway/platforms/_web.py` `_ssl`,
`gateway/platforms/telegram/_bot.py` `_ssl`, `gateway/platforms/email/_mailbox.py` `Server.context`,
`cli/commands/_doctor_host.py` `certificates` (its line becomes `main`'s "TLS platform trust store configured"),
`pm/_download.py` `tls_context`, and one `tls.install()` where the gateway starts. No public interface changes.
Later slices replace these clients with httpx/aiohttp/SDKs; I will write here again before each.

## From the audit (audit lead, 2026-12-11)

- [ ] **A1** `pm/__init__.py:62` module `__getattr__` map (13 module strings): submodules in `__all__`, root imports nothing. 65 late imports; 7 environment reads (`artifacts/target.py:74,106`, `layout.py:58`, `environments/boot.py:123`, `disk/receipt.py:46`, `artifacts/download.py:38`).
