# Plan: shipping (W8: install, update, repair, rollback, uninstall for real; the desktop app ships)

Worker `shipping`. Worktree `/home/dev/workspaces/_refs/wt2/shipping`, branch `rw/shipping` (from
`rewrite/first-principles` bf52a6ce76), wrapper `/home/dev/workspaces/_refs/wt2/shipping.sh`. Scratch
`/home/dev/workspaces/_refs/tmp/shipping/`. Brief `briefs/WORKER-v1.md`; spec `SPEC-v1.md` W8; audit
`tmp/audit-1213/ship_quality.md`. Deferred by the operator: release pipeline (channels, feeds, GitHub releases),
docker-compose (hand-off spec in SPEC-v1.md section 6). No helper agents.

## Merge points
(none yet)

## Checklist (from the kickoff, 2026-12-13)

1. [ ] Real artifacts built on this host, each launched and smoke-tested
   - [x] Linux desktop AppImage from the integration head: built, launched, smoke-tested (bf52a6ce76 stamp:
         packaged boot + DevTools refusal, real backend 2 turns, node-pty host, clean-install 1/1 in 313 s)
   - [ ] Linux desktop deb: built, installed (container), launched, smoke-tested
   - [ ] Docker image from HEAD (s6-overlay init, hermes user remapped to HERMES_UID/HERMES_GID): built, run
   - [ ] Python wheel / install bundle pm installs: built, installed, run
   - [x] Nix evaluation in the nixos/nix image (a user-space nix would write under $HOME, outside the run's
         paths): `nix flake check --all-systems --no-build` all checks passed; `nix build .#default` built,
         `result/bin/hermes --version` runs (Python 3.14.10, install method nix)
   - [ ] Nix module checks (main has nix/checks.nix evaluating the NixOS and Home Manager modules for real)
   - [x] packaged clean-install E2E runs instead of skipping (`just desktop artifacts-e2e`; on the AppImage)
2. [ ] `hermes update` complete
   - [ ] --switch-branch, --force-venv, --yes do what main does
   - [ ] full pre-update backup (main's zip), rollback
   - [ ] main's fleet paths as code (tested here)
   - [ ] main's Windows paths as code (unverified: needs Windows)
   - [ ] relay migration inside update (services/migrate/relay.py)
   - [ ] `hermes uninstall` in all of main's modes
   - [ ] main-to-rewrite bridge runs in the suite with an unmodified fixture (agree with `users`)
3. [ ] Desktop auto-update at parity with main (main 6,482 lines, rewrite 963)
   - [ ] non-AppImage Linux (deb/rpm) path
   - [ ] mac x64 target
   - [ ] staged update with retry
   - [ ] update and rollback matrix tested against a local update feed, with the real AppImage
4. [ ] Hermes-Setup GUI installer (main's Tauri bootstrap installer): built here (Linux), launched
5. [ ] macOS and Windows: build what can be built; keep main's platform code paths; list unverified checks

## Intent notes (from main's code and history)
- Installer bootstrap Python: main ran its pm on the system Python (57 of 60 pm modules keep the future import);
  the rewrite's pm needs 3.14 (tree bans the future import) -> installers accept only 3.14, else download the pin.
- Docker: main's 02-reconcile-profiles assumes /run is tmpfs and wiped on restart; under plain `docker run` it is
  not, so boot must empty /run/hermes-service itself.
- AppImage ownership (main relaunch-target.ts ownAppImage): APPIMAGE/APPDIR are inherited by children of another
  AppImage; ours only when execPath is inside APPDIR (or a `.mount_*` dir). The rewrite reads APPIMAGE raw.
- Non-AppImage Linux, bundled variant: main ExternalStrategy ('Updates are managed by the package owner outside
  this app.', supported false); default variant 'self' -> posix hand-off to `hermes update` on any packaging.
- Update flags (main update_cmd.py): --yes = assume_yes (config-migration prompt auto, stash-restore prompt skipped,
  fork-upstream prompt skipped without adding a remote); --switch-branch overrides parked_branch_strategy
  update_in_place for one run; --force-venv only matters to the Windows venv-holder guard.
- Parked branch (main _apply_parked_branch_guard): default target is `main`, not the current branch; fully merged
  -> switch back; unmerged -> switch (kept notice) or update_in_place (merge into branch, pre-update tag);
  dirty/unverifiable -> SKIPPED, exit 1. The rewrite updates against the current branch instead (gap).
- Uninstall (main uninstall.py 1,383 + gui_uninstall 174 + data_cleanup 396 + bundle_migration 4,533): modes keep
  data (default), --full, --gui, --data, --migrate-from-source PATH (+ --keep-checkout, --force-stop, --json,
  hidden bundle flags), --gui-summary JSON, --dry-run, --yes; migration-only flags refused without
  --migrate-from-source (exit 2); steward-owned installs refused; guarded home (never remove a home that holds
  the code or is not a Hermes home).

## Unverified here (needs a Mac, Windows or signing)

## Found, not mine (for the lead)
- The shared repository is missing one blob, 79a0da9015276a78f07fbe7cc9478eb667a27350 (referenced by
  f5900bf66e, main's history; `git rev-list --objects --missing=print --all` finds only this one). Any full-history
  push or clone fails ("unable to read 79a0da90"), e.g. clean-install.test.ts's push of HEAD to a bare upstream.
  The blob is public on github.com/NousResearch/hermes-agent; I fetched it into my scratch
  (`_refs/tmp/shipping/blobfix`) and run the push with GIT_ALTERNATE_OBJECT_DIRECTORIES pointing there. Repair
  (lead's call, additive): `git -C /home/dev/workspaces/hermes-agent fetch-pack`-style fetch of that one object, or
  `cat-file blob` from my scratch piped into `hash-object -w --stdin` in the main repository.
- A shallow upstream does not work for the installer: `git clone --filter=blob:none` from a shallow repository
  recurses into promisor fetches without end (git 2.43): seen as hundreds of upload-pack processes.
- `hermes --version` prints "OpenAI SDK: Not installed" (audit item 12) in the image and the Nix build;
  the Nix build says `vunknown`.

## Log
- 2026-12-13: worktree created at bf52a6ce76. Read brief, spec, audit, pm.md, compat.md, users.md.
- 05a886c16c deb needs a homepage. b3161e8019 installers/image ran pm on Python < 3.14 (NameError on a stock
  Ubuntu 24.04 curl|sh; image build failed): reproduced by test_packaging_install network case, fixed.
  28bedb33ce docker restart kept stale gateway slots (ENOTEMPTY, stale gateway started). 90b3c30845 packaged
  tests take the artifact path; just desktop artifacts / artifacts-e2e.

## From the overall lead (2026-12-13 14:10 UTC): rule for everything left out of v1.0
The operator: "for anything and everything that I am saying that I don't care about and you don't need to implement,
make sure that the proper structures around it are still there and that things fail and degrade gracefully." For each
out-of-scope item that touches your area (list: SPEC-v1.md section 6), keep its typed seam (plugin kind, provider row,
platform slot, runtime interface, command row, config key), give the user one plain message saying it is not available
in this version and what happens instead, never a crash, hang, silent loss or silent behaviour change, leave its stored
data untouched, and prove it with one test. Also added to briefs/WORKER-v1.md.
