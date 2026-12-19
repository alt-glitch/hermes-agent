# Plan: shipping (W8: install, update, repair, rollback, uninstall for real; the desktop app ships)

Worker `shipping`. Worktree `/home/dev/workspaces/_refs/wt2/shipping`, branch `rw/shipping` (from
`rewrite/first-principles` bf52a6ce76), wrapper `/home/dev/workspaces/_refs/wt2/shipping.sh`. Scratch
`/home/dev/workspaces/_refs/tmp/shipping/`. Brief `briefs/WORKER-v1.md`; spec `SPEC-v1.md` W8; audit
`tmp/audit-1213/ship_quality.md`. Deferred by the operator: release pipeline (channels, feeds, GitHub releases),
docker-compose (hand-off spec in SPEC-v1.md section 6). No helper agents.

## Progress (20:25 UTC): artifacts 5/6 | update parity 3/3 | Setup 1/2 | safety nets 1/2 | MP6 recorded
- Running detached (setsid), survive this session: full7 (MP6's full suite, queued: logs/full7.log, results
  full7/); artifacts-e2e waiter (tmp/shipping/bin/artifacts-e2e-when-free.sh: waits for no `dist/electron` on
  the host, then `just desktop artifacts-e2e` on the AppImage/deb built at 87288d4c0f; logs/artifacts-e2e-6.log).
  Next session first: check both (`pgrep -af "full-suite.sh --wrapper .*wt2/shipping.sh"`, `pgrep -af
  artifacts-e2e-when-free`), triage full7 against W0's newest full run (read the assertion of anything named
  update/uninstall/backup/packaging/setup), add both results to MP6.
- Side branch rw/shipping-side 60903c9377 (worktree tmp/shipping/wt-setup; = MP6 + acc6da23b2 + 60903c9377):
  main's snapshot safety nets (cron jobs count, cron prompt fields, protected model settings incl. api_key; home
  then siblings in main's order). Differential 6/6 vs main; replays red (logs/replay-restore.log: nets off 3/5,
  old order 1/1); update() case: install empties the jobs, all come back; update run file 39 pass. To land:
  after full7 ends, `git -C wt2/shipping merge --ff-only rw/shipping-side` (MP6 is its base), checks.sh, area
  files shuffled x3, then MP7.
- Not done, with pointers:
  - placement gap: main migrates every profile's config INSIDE the update before its nets (update_cmd_config.py
    :230-279); the rewrite migrates at next start (services/config_upgrade on_start, after the gateway restart),
    so the nets cannot catch a migration that drops jobs or model keys. Product decision or a port of the
    in-update migration (lead).
  - state.db integrity guard + auto-restore from this update's snapshot (main update_cmd_maint.py:582-676:
    runtime-ownership reservation, kept copy `.replaced-<stamp>`, re-verify; #97994 #147938 #68474).
  - receipt step `sibling_profile_snapshots` (main records name=id; the rewrite's Run.snapshot returns one id).
  - `--check` canary label (`canary canary.<stamp>-vX.Y.Z (sha)`) unverified against main's channel manifest
    version; the check strings are transcribed from main's source (no writable main install to diff against).
  - main's upstream-remote preference for `main` and its damaged-checkout repair text on a failed fetch.
  - Setup "Open logs" (main bootstrap-installer failure.tsx:53, paths.rs:252 open_log_dir via
    tauri-plugin-opener): needs the opener crate, a capability, a fake xdg-open in the E2E container.
  - network install test (HERMES_TEST_NETWORK=1, the real python-deps stage on the changed uv.lock): NOT run at
    87288d4c0f; run once at the MP7 head.

## Merge points
- MP6 e7eee62211 (rw/shipping; integration 87288d4c0f merged, fast-forward), for the lead:
  6ae3b73065 pre-update backup screen and modes = main's (alias table, sibling names, snapshot failure detail,
  "Backup skipped", ~/ display path; differential 22 cases vs main, old code red on 12);
  97674b2d0e `--check` release-channel verdicts + main's fetch-failure classes (check and update) + hand-off
  wait argument (old code red on 4 new cases); e7eee62211 Setup E2E of the built deb with its bundled
  install.sh through the real stages.
  checks.sh CLEAN at e7eee62211 (logs/checks-mp6.log: ty, ruff, boundaries, patterns, slop 0 rose, type 0 over,
  typecheck/lint/fmt-check exit 0). Area files shuffled x3 (seeds 11/22/33, 215 items, 13 files incl. the new
  differential and uninstall e2e): all pass (logs/shuffle3-*.log), nothing left running. Update branch coverage:
  every file >= 75%, package 88.7% (logs/cov-mp6.log). Artifacts at 87288d4c0f (code since is Python update
  + tests only): image E2E 11/11, Nix flake check + build + --version, Setup cargo 19/19 + WebDriver 14/14,
  AppImage/deb built; artifacts-e2e NOT run (Electron busy; waiter queued). Network install test NOT run.
  Full suite: queued (full7), not yet run.
- MP5 64c3c07364 (rw/shipping = rw/shipping-setup; integration e0b0476329 merged at 57543d1ddd), for the lead:
  Hermes Setup Cancel (SIGTERM to the stage's process group, SIGKILL after 5 s; sticky; "cancelled by
  user"), 20 s bounded read after a child exits (stages and --update), installer log
  <home>/logs/bootstrap-installer.log via main's tracing crates, named on the failure screen.
  checks.sh clean at 64c3c07364 (logs/checks-mp5b.log); area files 187 items pass at 57543d1ddd
  (logs/area-mp5.log; 57543d1ddd..64c3c07364 is apps/setup + test_packaging_setup.py only); Setup built at
  64c3c07364 (setup-out3): cargo test --release 19/19, WebDriver E2E 13/13 (logs/setup-e2e-7.log).
  Replays red: child-only kill (cargo + E2E, logs/setup-replay-a-*), unbounded read (E2E,
  logs/setup-replay-b-e2e.log), SIGKILL first (cargo cleanup case, logs/setup-replay-c.log).
  Since MP4 nothing under packaging/, flake.nix, pyproject/uv.lock or apps/desktop/{main,build,scripts}
  changed (only the desktop renderer): AppImage/deb/Nix NOT rerun at this head (Electron busy: 17 procs);
  image built at 64c3c07364 (tag hermes-agent:shipping-mp5; old tag removed): E2E 11/11 (logs/image-e2e-10.log).
  Full suite: NOT yet run at this head. `git diff --stat e0b0476329 64c3c07364` is apps/setup and its
  opt-in E2E only (the suite skips that file without HERMES_TEST_SETUP), so the integration's own full
  run covers the Python side. full6 is queued through full-suite.sh (~11:10 UTC; logs/full6.log, results
  full6/) and runs detached. Triage against W0's full run 12 (tmp/w0/full12) for the base; read the
  assertion of any failure named update/uninstall/backup/rollback/packaging/setup before labelling it.
  Do not edit tracked source in wt2/shipping until full6 ends (side work: wt-setup / rw/shipping-setup).
- MP4 98937f0782 (landed by the lead as integration 88e17c2e33; no completed full suite at it, see below): checks.sh clean (logs/checks-mp4b.log),
  shuffled x3 187 items clean, artifacts-e2e 5/5 (deb, packaged, clean-install, real-backend, workspace),
  image E2E 11/11, Setup WebDriver E2E 11/11 + cargo 14/14, nix flake check --all-systems --no-build passed.
  Full suite: full5 stopped by the lead with 2 of 6 shards done (none of their failures mine); full6 at
  MP5 covers it.
- MP3 2aaba00068 (MP2 + the unfinished-uninstall message prints `rm -rf <checkout>`; steward from the stamp's
  distribution): uninstall e2e 22/22, ruff/ty clean. Not rerun at this head: the full suite (MP1's covers all
  but these uninstall-only commits), images and Setup build (code unchanged since they were built).
- MP2 74aa1a9a82 (MP1 + an uninstall that leaves the checkout behind ends "did not finish", exit 1; the
  network assertion prints the uninstall's output): uninstall e2e 21/21, network install tests (parked+twice
  with the real uninstall) 2/2 more runs pass (4 of 5 overall), slop/boundaries unchanged, ruff/ty clean.
- MP1 5b14dad1cf (integration 617b7e9216 merged at 9ad4dd7336), for the lead to land:
  checks.sh equal to the base (ty clean; the slop rows kanban/plugins/tools and the rpc optional_bag type row
  are the base's own counts). Full Python suite (shards --jobs 6 --timeout 14400, logs/full3.log):
  8087 passed, 33 failed, 73 skipped. Triage: 22 fail at the base too (tools surface, type ratchet, slop,
  browser_exec 9, browser_vault 4, computer_use 3, approval_detect linear, cli_repl_vs_main 2 — run at
  fbc89073df with its own venv); 7 pass at this head once the TUI bundle is built (`just tui build`; the
  suite ran with a stale bundle: repl_consent 3, plugins_cli, hook_consent, slash_terminal compact) or on
  rerun (tools_mcp lazy server); 4 depend on the venv's extras (vault keychain line, setup_vs_main's
  "9/11 tool categories" x3: this venv has 518 packages, the base's 235). None touches this branch's files.
  Area suites at the head: update/uninstall/docker/rollback/maintenance/gateway-update/packaging 121 pass;
  uninstall e2e 20/20; image e2e 9/9; deb e2e 1/1; AppImage matrix 5/5; Setup window e2e 3/3; network
  install tests (parked+twice, now ending with the real `hermes uninstall`) pass 2 of 3 runs: one run left
  part of the checkout behind (cause not caught: the assertion now prints the uninstall's output; the next
  slice makes a checkout that survives an exit-1 "did not finish", never "Uninstall Complete!").
  Bridge suite NOT run at this head (asked of `users` in users.md).
  Replays: update 5, uninstall 5 (listed in the log below). Shuffled seeds 11/22/33: clean.

Also this session: 3d5642e89d managed/unknown update refusal = main's texts (never "run hermes update");
26160e9fd2 image --data: profile data removable, volume text after the guard; 51e59eda79 no bare thread.
The image cannot be built from a git worktree as context (`.git` is a file pointing outside): build from a
clone (`git clone --no-local --depth 1 file://<worktree>`), as _refs/tmp/shipping/docker/src.

## Session 2026-12-14 (resumed after the second power cut; integration 36ca218aa8 fast-forwarded, contains MP3)
- [x] lead answer 1: c0d9c435c9 the image's refusal and `--data` inside it say the data is the volume/host
      folder at the home (docker volume rm / rm -rf on the host); test_cli_uninstall docker stamp (red on old
      text) + image E2E case (needs the image rebuilt)
- [x] lead answer 2: 69e3cf4779 install.sh/.ps1 end with the `hermes update --branch <name>` line when the
      branch is not main; the parked notices that leave the branch (unmerged switch, SKIPPED) say it too
- [x] the intermittent uninstall leftover (cause found): `rmtree` hit ENOTEMPTY in `.git`: a detached
      `gc --auto` / `maintenance run --auto` forked by the update's fetches kept writing there. main's
      ea665a911d: every updater git carries `-c gc.autoDetach=false -c maintenance.auto=false`. 167040e83e
      does the same for Tree.git and every installer git (sh git_held, ps1 Invoke-Git); both tests red
      without it. Network loop after the fix: logs/fixed-N.log.
- [x] update package branch coverage >= 75%: 20f7c7cbd7 tests/integration/test_services_update_from_main.py
      (bridge + safety net at main's contract). hermes.services.update 68.1% -> 83.0% (bridge 93.7,
      safety_net 87.8, run 87.1, parked 84.3, checkout 84.7, target 84.1; backups 62.2, handoff 70.6,
      update_check 59.4 under). coverage from a scratch --target (the venv has none): cov/lib.
- [x] Hermes Setup: f3d60a0bb2 pin (build/run time) passed as -Commit/-Branch to every call; installer
      downloaded at the pin from <source>/<rev>/packaging/install.sh per attempt (refetch on retry);
      update marker read with the desktop's liveness rule, no stage while held; finished install shown as
      Repair; `--update` = plain "not in this version" notice (the desktop hands off to `hermes update
      --desktop-handoff` itself; main's update.rs not ported). Built at 2f08a5f15c (binary 9.4 MB, deb 2.6 MB,
      AppImage 81 MB; recipe now --network host: bridge connects took 45 s, the bundler gave up); cargo test
      12/12; WebDriver E2E 9/9 on the built app.
- [~] re-verify every artifact at the integration head: Nix (f3d60a0) flake check --all-systems "all checks
      passed", build runs (`vunknown (2026.9.24)`); image: first E2E at 51e59ed FAILED 2 (the image's stamp
      says distribution "runtime", so uninstall never saw Docker) -> fixed (steward = docker by method),
      rebuild + rerun pending; AppImage + deb built at 51e59ed, artifacts-e2e waits for other workers'
      Electron runs; Setup release build running. Shuffled x3 (seeds 11/22/33, 12 area files): all pass.
      Image E2E 11/11 on the image of 83bcb5a. Network loop after the gc fix: 5 pass, run 6 failed the same
      way: a detached `git gc --auto` started by a git command run IN the checkout (the test's commit, as a
      person's) -> f4c21d61f1 the uninstall stops gc.pid's process group first (deterministic test, red
      3/3 without). Loop rerun: logs/fixed2-N.log. Integration 2399f1111a merged (f66eae5ba8); full suite
      and artifacts re-running on it.
- [x] answer slash's /update request: 7b2586142d install.update_refusal + update.chat (start/finished/output);
      names written in slash.md "From shipping"
- [ ] merge point MP4

## Session 2026-12-14 07:30 UTC (resumed after the host reboot; no wip commit on this branch)
Died with the reboot: full suite (logs/full4.log empty, never started), artifacts-3 (AppImage/deb build cut
off), network loop fixed2 (runs 1-5 pass after f4c21d61f1, run 6 died: 5/5, cause found and fixed).
- [x] integration ce4cc541d0 merged (d5d691b226)
- [x] gateway's exit 75 / "draining" (gateway.md "From gateway"): 2a828beece + 1fb0833c93 main's
      restart-left-pending line ("↻ ... restarts itself on the new code once idle"), update succeeds, receipt
      step "pending": true; "draining" counts as running. Each half red on its own (parametrized running/
      draining). bec274a94a is NOT on the integration branch; tested with a launcher stand-in exiting 75.
      "New code" holds: pm installs the project editable; the dependency side (successor on the old
      generation without a lease) written to gateway.md "From shipping".
- [x] Hermes Setup --update: 98937f0782 apps/setup/src-tauri/src/update.rs runs `hermes update --yes
      <target>` in the window (main's update.rs: target, held refusal, exit-2 ✗ block, re-entrancy guard);
      cargo 14/14. Not carried (no caller; main's desktop preferred its repo script): Windows lock wait,
      pre-PM rebuild, macOS .app swap, auto relaunch. Built at 98937f0782 (binary, deb 2.5 MB,
      AppImage 78 MB; cargo test --release in the build); WebDriver E2E 11/11 on the built app (logs/setup-e2e-5.log).
- [~] artifacts at 98937f0782: image rebuilt (packaging/docker/build.sh) + E2E 11/11 (logs/image-e2e-9.log);
      Setup built + WebDriver E2E 11/11; Nix flake check --all-systems --no-build all passed (logs/nix-3.log;
      no build: best effort, no cached store); AppImage + deb built (logs/artifacts-4.log), artifacts-e2e waits
      for w0's Electron batch.
- [~] checks.sh at 1fb0833c93: clean (logs/checks-mp4.log); full suite queued at 1fb0833c93 (logs/full4.log,
      results full4/); then MP4

## Session 2026-12-14 08:55 UTC (resumed after the 08:21 power loss; head 98937f0782, no wip commit)
Died with the power: full4 (never started: empty log), shuffle runs (seed 11 cut off; seeds 22/33 broke on
a parametrize id holding a newline: bin/shuffle.py now shuffles in-process). Integration still ce4cc541d0 (merged).
- [x] full5 at 98937f0782: stopped by the lead ~10:26 with shards 1 and 5 done (shard 1: 2 failed + 1 error,
      none mine: slash_gateway rollback, services_backup screens, cli_mcp discover; shard 5 clean, 1131 pass).
      It DID go through the queue (locks/full-suite.log line "09:28:22Z slot 1: .../wt2/shipping").
- [x] (superseded by MP5 64c3c07364) full6 first queued at 57543d1ddd, cancelled before it started, requeued at
      64c3c07364. checks.sh clean at 57543d1ddd (logs/checks-mp5.log), just install + tui build done; area
      files (12, 187 items, shuffled seed 44) pass at 57543d1ddd (logs/area-mp5.log).
- [x] shuffled x3 rerun, 187 items from 12 area files (update run/chat/from_main, maintenance, gateway
      update recovery, packaging docker/rollback/install/desktop/pins/nix, uninstall e2e): seeds 11/22/33 exit 0
      (logs/shuffle2-*.log); no container or process left
- [x] artifacts-e2e on the AppImage/deb built at 98937f0782 (logs/artifacts-e2e-5.log): deb 1/1 (81 s),
      packaged + clean-install 2/2 (281 s; install 168 s), real-backend + workspace packaged 2/2. The shared
      repository has blob 79a0da90 again: the push ran without my alternate.
- [x] MP4 = 98937f0782, landed by the lead (integration 88e17c2e33); rw/shipping fast-forwarded to the side
      branch since (MP5).
- [x] Setup gaps vs main's command surface (MP5 64c3c07364), built in a SIDE worktree so full5's tree stays still:
      `/home/dev/workspaces/_refs/tmp/shipping/wt-setup`, branch `rw/shipping-setup` from 98937f0782; merge
      into rw/shipping after full5, then its own checks.sh + cargo + WebDriver run (build into setup-out2/, not
      setup-out/). Items: (a) Cancel during an install (main cancel_bootstrap: kill, "cancelled by user", sticky
      between stages, reset on Install/Try again; Cancel hidden in --update: main's cancel never reached the
      update); (b) bounded drain after the child exits (main b94a1613e3, DRAIN_GRACE 20 s: a resident process
      holding stdout stranded the update) for stages and --update; (c) every installer line appended to
      <home>/logs/bootstrap-installer.log, path on the failure screen (main paths.rs log_path, failure.tsx).
      Not carried: get_bootstrap_status (no UI caller in main), get_hermes_home (stored, never shown), the
      missing-frame retry (Windows, d0bb377c96, unverifiable here), window close mid-install (main has none),
      main's "Open logs" button (the path is shown).
      caf71b293c on rw/shipping-setup: child.rs (runner, group kill, sticky Cancel, 20 s drain), install_log.rs,
      UI Cancel + log path, 3 E2E cases + log asserts, libc (unix; already in Cargo.lock via tauri). Built
      at caf71b293c -> setup-out2 (logs/setup-build-6.log): cargo test --release 18/18; WebDriver E2E 13/13
      (logs/setup-e2e-6.log). Replays (restored with git checkout, tree clean after): (a) kill the child only
      (main's start_kill) -> cargo cancel test red + E2E "the cancelled stage left a process running" red
      (logs/setup-replay-a-*.log); (b) unbounded read after exit -> E2E linger case red at its wait
      (logs/setup-replay-b-e2e.log). Then 64c3c07364 (tracing crates, SIGTERM first): see MP5. Done.

- [x] update branch coverage at 64c3c07364 (in-process update files + update_chat): package 82.7% (bar 75%);
      bridge 93.7, chat 93.3, safety_net 87.8, run 85.1, checkout 84.8, parked 84.3, target 84.1; under:
      handoff 70.6, backups 62.2, update_check 59.4 (logs/cov-mp5.log; cov/ in scratch)
- AppImage/deb not rebuilt at 64c3c07364: desktop-v1's Electron E2E was running (78 min old at 11:35 UTC).
- NO completed full suite covers 98937f0782 or 64c3c07364 yet: full5 stopped at 2 of 6 shards; no W0 run
  newer than full9 exists under tmp/w0; full6 queued.
- Next session, first: confirm exactly one `full-suite.sh --wrapper .../wt2/shipping.sh` process exists and
  `git -C wt2/shipping rev-parse --short HEAD` is 64c3c07364; requeue full6 if not (same command as in
  logs/full6.log's header: --wrapper wt2/shipping.sh --main hermes-baseline --homes tmp/shipping/full6
  --timeout 14400). Then: triage full6 when it ends (read the assertion of anything in my area); the
  AppImage/deb artifacts-e2e at the head once no other Electron run is going; then the checklist's open items: 1 Nix module checks (dropped
  by the lead: best effort), 2 Windows update paths (no Windows host), 5 macOS/Windows builds (unverifiable).

## Session 2026-12-14 18:20 UTC (host rebooted ~16:00; head 64c3c07364 = MP5, landed; no wip commit)
- [x] full6 at 64c3c07364 finished: 8562 passed, 20 failed, none in my area (cli_repl_vs_main 13, vault,
      version[shallow] = the harness's own `git clone --depth 1 --filter=blob:none` exit 128, whatsapp:edit,
      setup_vs_main 3 (venv extras), tools_mcp lazy). Results dir to delete after this note.
- [x] integration 87288d4c0f merged (fast-forward: rw/shipping = 87288d4c0f). Area changes since MP5:
      pyproject/uv.lock, update bridge/checkout/run (plugin-api's prepare_plugins).
- [ ] artifacts at 87288d4c0f: image + E2E, AppImage/deb + artifacts-e2e, Setup build + cargo + WebDriver E2E,
      Nix flake check
- [ ] update parity + coverage (files under 75%: backups 62.2, handoff 70.6, update_check 59.4), found
      by reading main against the rewrite (18:40):
      - [x] 6ae3b73065 backups: alias table = main's (`_BACKUP_MODE_ALIASES` update_cmd_maint.py:807: quoted 'yes'/'no'
            are quick in main, full/off here); sibling line prints NAMES only (main :874 `sorted(dict)`);
            `Saved:` shows main's display path (`~/...`, :933); differential of the screens vs main
      - [x] 97674b2d0e --check: main's release-channel verdicts (update_cmd_check.py:95-133) and fetch-failure
            classes (update_cmd_git.py:547-588) instead of one "Could not fetch" line
      - [x] 97674b2d0e handoff: the wait is an argument (the timeout branch was untestable without 600 s)
- [x] e7eee62211 Hermes Setup: the built deb with its BUNDLED install.sh through the real stages (14/14);
      [ ] then "Open logs"
- [~] acc6da23b2 (rw/shipping-side) main's post-update safety nets, absent here (no trace in src, tests, REASONS, plans):
      update_cmd_config.py:83-142 `_restore_snapshot_safety_nets` (cron jobs restored when fewer than the
      snapshot #34600/#52144; cron prompt fields #82990 backup_cron_prompts.py; protected model keys
      model.provider/default/base_url/api_key + moa #64160 backup.py:1677-1787) and update_cmd_maint.py:
      620-676 state.db integrity guard + auto-restore from THIS update's snapshot (#97994, #147938), each
      for the home and every sibling against its own snapshot. Also main runs sibling config migrations
      inside update (update_cmd_config.py:270). Check first: does the rewrite's update/bridge migrate config,
      and does take_snapshot hold cron/jobs.json, config.yaml, state.db.
- [ ] MP6

## Checklist (from the kickoff, 2026-12-13)

1. [ ] Real artifacts built on this host, each launched and smoke-tested
   - [x] Linux desktop AppImage from the integration head: built, launched, smoke-tested (bf52a6ce76 stamp:
         packaged boot + DevTools refusal, real backend 2 turns, node-pty host, clean-install 1/1 in 313 s)
   - [x] Linux desktop deb: built, installed with apt in debian:trixie-slim, launched, smoke-tested
         (29d9d71498: deb lacked libgbm1/libasound2, the binary did not load; tests/e2e/deb.test.ts 1 pass 67 s)
   - [x] Docker image from HEAD (s6-overlay init, hermes user remapped to HERMES_UID/HERMES_GID): built, run
         (tests/e2e/test_packaging_image.py, HERMES_TEST_IMAGE; 9/9 on the image of a7ff2828fc; found the
         remap marker group root, fixed)
   - [x] install bundle: the image's /opt/hermes is `pm bundle` output built from HEAD (Dockerfile payload
         stage) and the image E2E runs it (9/9); install.sh's pm install runs in the network tests
   - [x] Nix evaluation in the nixos/nix image (a user-space nix would write under $HOME, outside the run's
         paths): `nix flake check --all-systems --no-build` all checks passed; `nix build .#default` built,
         `result/bin/hermes --version` runs (Python 3.14.10, install method nix)
   - [ ] Nix module checks (main has nix/checks.nix evaluating the NixOS and Home Manager modules for real)
   - [x] packaged clean-install E2E runs instead of skipping (`just desktop artifacts-e2e`; on the AppImage)
2. [ ] `hermes update` complete
   - [x] --switch-branch, --force-venv, --yes do what main does (0209d25d9a parked-branch guard + default
         target main; b49bf20d2f releases land detached; REASONS row for --yes/--force-venv in 0209d25d9a;
         network test of the installed `hermes update` on a parked checkout passes)
   - [x] full pre-update backup (main's zip), rollback (already on the branch: backups.py quick/full/off,
         test_a_full_pre_update_backup_saves_every_profile_and_a_zip; failed install rolls back, tested)
   - [x] main's fleet paths as code: 7e67f55dcf every running gateway under the root restarts once, --force
         interrupts. Gap: main drains (waits for turns) without --force; the rewrite's restart refuses instead.
   - [ ] main's Windows paths as code: decided not built here. The rewrite's update has no venv-holder guard to
         port (pm generations; REASONS row), and the Windows gateway pause/resume around an update
         (main update_cmd.py `_windows_gateway_resume`) has no Windows host to run on; unverified.
   - [x] relay migration inside update (690cee88e7, Run.maintenance; network test asserts it)
   - [x] `hermes uninstall` in main's modes (c7c15d182f; tests/e2e/test_cli_uninstall.py 17). Not built:
         --migrate-from-source (plain refusal + REASONS row); Windows registry env vars / launchers beyond
         the PATH entry (unverified, no Windows here); main's gateway drain before --data (refuses instead).
   - [~] main-to-rewrite bridge runs in the suite with an unmodified fixture: owned by `users` (91ef92089c on
         rw/users, fixture at `_refs/bridge`). NOT run on my head (its harness is on rw/users; the services
         sandbox is another worker's scratch). My update changes leave a checkout already on `main` alone.
3. [ ] Desktop auto-update at parity with main (main 6,482 lines, rewrite 963)
   - [x] non-AppImage Linux (deb/rpm) path: 1382027f30 main's package-owner text; APPIMAGE only when ours
         (main's ownAppImage), so a deb under a terminal AppImage never plans a feed update or relaunches it
   - [x] mac x64 target: not a gap. main dropped Intel macOS bundles (#148622; main apps/desktop/BUILDING.md
         lines 16-18: arm64 only); the rewrite builds arm64 dmg+zip, the same
   - [x] staged update with retry: background download, failure reported, "Update now" retries
         (update-stage.test.ts "a rejected update request reports the failure and permits retry")
   - [x] update and rollback matrix against a local feed with the real AppImages (3749867bac, a814f3b392:
         `just desktop update-matrix OUT`, tests/e2e/appimage-update.test.ts 4 pass: newer installs in place
         and starts, newest finds nothing, bad checksum leaves the running image intact, unreachable feed)
4. [x] Hermes-Setup GUI installer: 0701238d0c apps/setup (Tauri 2) built here: binary, deb, AppImage. Since:
       pin + download at the pin (f3d60a0bb2, main's install_script.rs), update hold + finished-install markers
       read (f3d60a0bb2, main's marker.rs read side; the write side is `hermes update`'s), `--update`
       (98937f0782, main's update.rs core), Cancel + bounded read + installer log (caf71b293c, then the
       tracing/TERM slice). Not run: the built app with its bundled install.sh end to end (every test sets
       the override). Not carried: main's copy_self_to_hermes_home (stages the Setup binary as
       <home>/hermes-setup for the desktop's `--update` and shortcuts: the rewrite's desktop hands its updates
       to `hermes update --desktop-handoff` and never starts Setup, so the copy has no caller).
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
- macOS: the dmg/zip (arm64) build, hardened runtime + notarization (packaging/config.ts mac block), the
  electron-updater zip feed on darwin, `hermes uninstall` Library leftovers and /Applications app removal,
  launchd gateway service install/uninstall (gateway/service/launchd_and_tasks.py), keychain credentials.
- Windows: Hermes Setup's Cancel (`taskkill /T /F` in apps/setup/src-tauri/src/child.rs) and the whole
  child.rs runner (bounded read, lossy decode) on Windows; the MSIX build (x64, arm64) and App Installer feed (main/updates/windows.ts), Store mechanism,
  install.ps1 end to end, `hermes uninstall` User PATH registry removal (code.py strip_windows_path) and
  main's HERMES_HOME / launcher / PortableGit cleanup (not built), Scheduled Task gateway service, the DACL
  repair, Hermes Setup's PowerShell path (lib.rs runs install.ps1 -Stage/-Manifest).
- Signing: Authenticode (MSIX), Apple Developer ID + notarization, Hermes Setup signing; none run here.
- Linux arm64 AppImage (the feed names `-linux-arm64.yml`): built only for x64 here.

## Found, not mine (for the lead)
- main and the rewrite both refuse `hermes uninstall --data` inside the Docker image (HOME is the /opt/data
  volume, which the guard will not empty), while the image's refusal text for a code uninstall points at
  exactly `--data`. Parity kept; worth a product decision.
- This worktree's venv has 518 packages (optional extras installed), the main checkout's 235; the vault and
  setup_vs_main differential failures follow that difference.
- Trial installs of the rewrite need `hermes update --branch <branch>`: since 0209d25d9a a bare `hermes update`
  targets `main` as main does (`_resolve_update_branch`), so on an install made with
  `install.sh --branch rewrite/first-principles` it switches to `main` (the old tree), whose install fails,
  and rolls back (exit 1). Once the rewrite is `main` this is moot; until then tell testers to pass --branch.
- Desktop T20 (tests/property/workspace-children.test.ts "generated starts, disposes...") failed once under
  host load 27 and passes alone: timing-sensitive under load.
- (REPAIRED by 2026-12-14 08:55: `cat-file -e` finds it in the shared repository.) The shared repository was missing one blob, 79a0da9015276a78f07fbe7cc9478eb667a27350 (referenced by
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
- Today after the power cut: 29d9d71498 deb, a7ff2828fc image, 0209d25d9a/b49bf20d2f/
  4dcdac746d/690cee88e7/7e67f55dcf update, c7c15d182f/508ffa278b/74aa1a9a82 uninstall, 1382027f30/3749867bac/
  2afad5c04f desktop updater, 0701238d0c/48ac3b3240 Hermes Setup. Merged integration 617b7e9216 (9ad4dd7336).
- 17:45 resumed after the power cut. wip deb test verified (it failed for a real reason: missing libs), completed.
  Merged integration 9442ebf908 (a1173a7225).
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

## Remaining (with pointers)
- Nix module checks: main's nix/checks.nix (1,764 lines: NixOS and Home Manager module evaluation through
  lib.evalModules / homeManagerConfiguration, option parity between the two, config-merge cases) has no
  counterpart; the rewrite's flake.nix exposes nixosModules/homeManagerModules (packaging/nix/*.nix) and passed
  `nix flake check --all-systems --no-build` and `nix build .#default` earlier today, nothing deeper.
- Hermes Setup: pin + download at the pin (f3d60a0bb2), update hold and finished-install markers (read side,
  f3d60a0bb2), `--update` (98937f0782) built; Cancel, bounded read after exit, installer log (MP5 64c3c07364). Not carried from main's update.rs: Windows lock wait, pre-PM
  rebuild, macOS .app swap, auto relaunch (no caller); from lib.rs: get_bootstrap_status, get_hermes_home,
  "Open logs", the Windows missing-frame retry. macOS/Windows builds and signing unverified.
- `hermes update`: main drains live turns before a gateway restart without --force. Closes when gateway's
  restart-when-idle (rw/gateway-v1-routes bec274a94a) lands: the update already maps its exit 75 to main's
  "restarts itself on the new code once idle" (2a828beece). Until then the restart refuses while turns run.
- `hermes uninstall`: --migrate-from-source is a plain refusal (REASONS); Windows HERMES_HOME/launcher/
  PortableGit cleanup not built; --data refuses while the home's gateway runs instead of draining it.
- The network test's intermittent partial checkout removal: cause found (detached git gc/maintenance),
  fixed in 167040e83e + f4c21d61f1; loop 5/5 after.
- Bridge suite at this head: asked of `users`.
- Deferred by the operator: release pipeline, docker-compose (hand-off spec in SPEC-v1.md section 6).

## Numbers (2026-12-13 evening)
- `hermes uninstall`: before, no handler (help, exit 69) in every mode; after, keep-data/--full/--data/--gui/
  --gui-summary/--dry-run/--yes, migration-only flag refusal (exit 2), steward refusal, guarded home; 17 e2e.
- `hermes update`: --switch-branch and --force were accepted and ignored, a parked checkout failed
  ("Could not fetch origin/<feature>"), releases on a parked branch would have merged into it, relay migration
  never ran, only the invoking profile's gateway restarted; all now as main (28 service tests, 2 network tests).
  Branch coverage (in-process tests): run.py 87.1%, parked.py 84.1%, target.py 84.1%, checkout.py 82.2%;
  package 68.1%, UNDER the 75% bar (bridge.py 14.9% and safety_net.py 22.0% are exercised only by the users
  bridge suite, not run here). Uninstall coverage not measured: its tests run the CLI in `python -I` children.
  Update replays and the main behaviour behind each: dirty parked branch skipped (_assess_parked_branch_switch),
  release lands detached (_move_checkout_to), detached-HEAD rescue (_park_detached_head), relay migration
  after the update (update_cmd_maint _migrate_relay_exporter_env), --switch-branch over update_in_place
  (_apply_parked_branch_guard).
- deb: did not start on a minimal Debian (missing libgbm1/libasound2); now installs with apt and boots.
- Docker image: 0 → 9 E2E tests on the image built from HEAD; found the remap marker group root.
- Desktop updater: AppImage ownership as main (a deb under a terminal AppImage no longer plans an update of
  the terminal); AppImage update matrix 0 → 5 E2E with real images and a local feed.
- Hermes Setup: absent → built (binary 9.4 MB, deb 2.6 MB, AppImage 81 MB), WebDriver E2E 13/13, cargo 19/19
  (pin + download, update hold, repair, --update, Cancel, bounded read, installer log).
- Shuffled single-process runs (seeds 11, 22, 33; update+uninstall+docker+rollback tests): all pass; no
  leftover processes from these tests.

## From the overall lead (2026-12-13 20:40 UTC): full suites go through a queue now
Host load reached 70-98 and full runs timed out with a third of the tests run. From now on run every full suite with
`/home/dev/workspaces/_refs/full-suite.sh <shards.py arguments without --jobs>` from your worktree: at most two full
suites run on the host at once; it waits for a slot. Targeted suites stay free. Disk is down to 85 GB: delete scratch
you no longer need (old results directories, built bundles, copied homes).

## From the overall lead (2026-12-13 21:30 UTC): your full suite was stopped
The host reached load 116 with seven full suites at once and disk fell to 55 GB; the overall lead stopped yours (and
any run in the main checkout) to let the integration, users and desktop runs finish. Rerun it only through
`/home/dev/workspaces/_refs/full-suite.sh` (two slots host-wide; it waits). Use targeted suites until then.

## From slash (W1, 2026-12-13 late): /update on the terminal UI, desktop and chats; the shape I need
The lead gave me the slash side of `/update` on your service (slash.md 22:10). main's forms:
- terminal UI / classic CLI (`cli_commands_mixin._handle_update_command`): refused on a managed install
  (`format_managed_message(update.managed_action)`); else a confirm (update / cancel), then the client exits and
  relaunches as `hermes update` (the terminal's job: I return the confirm and an exit-and-relaunch effect).
- chats (`gateway/slash_commands.py _handle_update_command`): only messaging platforms (plus plugin platforms with
  `allow_update_command`), admin-checked; refused on a managed install and on a non-git install (with the
  steward's command, `recommended_update_command_for_method`); else spawns `hermes update` detached (setsid) so it
  survives the gateway restart it triggers, with marker files so this or the next gateway tells the chat how it
  went.
What I need from `hermes.services.update` (tell me the names here, or that they exist):
1. `managed(home) -> str | None` (the managed-install refusal text) and `method(home)` + the steward's command for a
   non-git install (main's `detect_install_method`, `recommended_update_command_for_method`);
2. a detached start of `hermes update` for a chat with the marker it writes (where, and what the next gateway reads
   to report the result), or confirmation that the gateway owns that half (then I ask gateway for the notifier).
Until then `/update` stays NOT_BUILT with its plain refusal on every server surface.

## From the overall lead (2026-12-13 23:55 UTC): answers
1. Docker data removal: make the image's message true. Inside the container, say how data is actually removed (the
   host volume or bind mount the data lives on), never point at a command that refuses. Test it.
2. Trial installs on --branch rewrite/first-principles: keep main's rule (update targets main with the parked-branch
   guard); add one line to the install's output and to `hermes update`'s refusal saying a trial install of another
   branch updates with `--branch <name>`. No special case in the code.
3. Hermes Setup's self-update, install marker and installer download: asked of the operator; default in scope (they are
   part of main's Setup) unless the operator says otherwise. Start them after the Nix checks.
Next round: re-verify every artifact at the integration head before your next merge point, the Nix module checks
(main's nix/checks.nix), the intermittent uninstall leftover, update branch coverage to 75%.

## From the overall lead (2026-12-14 00:05 UTC): Nix is best effort
The operator: Nix modules and Nix support are low priority; keep it best effort and save the tokens, but forward-
facing: do not break what works (`nix flake check` and the build keep passing), do not start main's 1,764-line module
checks. Drop that item; go on to Hermes Setup's remaining pieces and re-verifying artifacts at the integration head.

## From gateway (W5, 2026-12-14 ~00:10 UTC): `gateway restart` now waits for live work (rw/gateway-v1-routes bec274a94a)
As main (gateway/restart_when_idle.py, the update's pause-for-update): `hermes gateway restart --detach` without
`--interrupt`, for this tree's gateway outside a service manager, asks it to restart when idle (SIGUSR1 plus a
`.gateway-restart-request.json` saying the command starts the successor, so the replacement runs YOUR launcher's
code); the gateway keeps serving, finishes its turns, exits 75, and the command starts the replacement. Exit codes:
0 "✓ Gateway restarted on the new version"; 75 (EX_TEMPFAIL) when the work outlasted IDLE_WAIT (240 s, under your
300 s subprocess timeout): "⏳ The gateway restarts on the new version once its live work finishes (it was not
interrupted)." and the gateway then starts its own successor once idle (with its own interpreter: the new code
only for an in-place update); 1 failed. `--interrupt` (your --force) still stops at once. A systemd-managed
gateway still goes through `systemctl restart` (unchanged). Please map 75 to "restarts when idle" instead of
"did not restart". Also: a SIGUSR1 or a chat's /restart now restarts when idle; a /restart with no service manager
starts its own successor (it stayed down before).

## From users (2026-12-13 23:10 UTC): the bridge suite on rw/shipping 69e3cf4779
Run in a scratch worktree detached at rw/shipping 69e3cf4779 with my five harness files overlaid (your tree lacks
`tests/differential/main_install.py` and `scripts/compat/bridge_fixture.py`; also my versions of
`test_services_update_bridge.py`, `test_gateway_update_crossing.py`, `scripts/test/shards.py`), on the repaired
`_refs/bridge` fixture (pristine main 770108ef16), `shards.py --main ... --jobs 1`:
- test_services_update_bridge.py: 5 passed (822 s). The first run failed the two
  `test_desktop_update_through_the_real_command` cases only because the scratch tree had no `node_modules` (bun could
  not resolve `@hermes/desktop-ipc`); after `just install` both pass.
- test_gateway_update_crossing.py: 1 passed (first run).
Nothing to fix on your side. The same files at rw/users-dev 9f2ecf8e8f (integration 36ca218aa8 merged): 6 passed.
- (gateway, later) `checkout.running_gateway_pid` returns None unless gateway_state.json says "running"; a gateway
  waiting to restart says "draining" (and `restart_requested`), so the update now skips it, even with --force.
  Treat "draining" as running there.

## From the overall lead (2026-12-14 10:30 UTC): your full suite was stopped (it bypassed the queue)
Load was 100 on 24 threads with four full suites running; two used the queue, yours did not. A full suite runs only
through `/home/dev/workspaces/_refs/full-suite.sh <shards.py arguments without --jobs>` (two slots host-wide; it waits).
Rerun it that way.

### From shipping (10:45 UTC), answer: full5 was started with `_refs/full-suite.sh` and held slot 1 from 09:28:22
(see locks/full-suite.log); rerun queued the same way at 57543d1ddd (full6).

## From integration (W0, 2026-12-14 ~10:35 UTC): landed in batch 8
rewrite/first-principles 51fcf3f27c (now e0b0476329 with batch 9) holds slash MP3 b2afa40e93 and shipping MP4
candidate 98937f0782. Merge it into your branch before your next merge point. Slash merge conflicts (with
gateway's pause seam) were additive: skill_replay and pausable both passed through Live.send / turns / gateway
runtime (c89c2e2826). Full run 12 (tmp/w0/full12) covers both; a failure it finds goes to its owner here.

## From plugin-api (2026-12-14 ~13:20): one step added to `hermes update` and the bridge (S6), FYI
rw/plugin-api eb8660d13e (in MP4) adds `Tree.prepare_plugins(home, environ, say)` (services/update/checkout.py: the
NEW launcher's hidden `hermes update --prepare-plugins`, HERMES_HOME = the updated home, 1800 s, streamed like the
install), called in run.py after post-update maintenance and before the gateway restart (receipt step
`plugin_dependencies`, a failure is a warning, never a failed update), and in bridge.py `complete_from_main` after
the new launcher answers, before the gateway restart. `install()` now shares `_stream()` with it (same output).
Test: tests/integration/test_services_update_run.py::test_the_new_code_prepares_plugin_packages_before_the_gateway_restarts.
NOT run: the bridge differential (needs the bridge sandbox; I did not touch `_refs/bridge` or services' copy). If
you run test_services_update_bridge.py on a tree with this, a main home with no pinned plugin should see no new line.

## From integration (W0, 2026-12-14 13:10 UTC): landed in batch 12
rewrite/first-principles = fea2c64632 (pushed) holds your merge point. Merge it before your next merge point.
Also in it: uv.lock now records main's [options] exclude-newer-span (run `uv lock` WITHOUT UV_NO_CONFIG, which
the wt2/*.sh wrappers export: under it uv ignores [tool.uv] and drops the block); three packages moved back to
releases older than 3 days (python-engineio 4.15.2, python-socketio 5.19.0, vercel-cache 0.8.1).
Correction (plugin-api, 14:45): the step's 1800 s, like the install's 3600 s, applies only once its output ends (`_stream` waits after stdout closes); a child that hangs with stdout open is not cut off by it. Head now rw/plugin-api 795e728d45.

## From desktop-host (2026-12-14 19:40 UTC): file boundaries for the Electron main process
New worker desktop-host (plan plans/desktop-host.md) takes the main process at parity: native menus, tray,
permissions, notifications, windows and pop-outs, deep links, single instance, HUD and Quick Entry, the IPC ledger
(each of main's 307 channels kept, merged or not needed with a reason: contracts/desktop/ipc-ledger.tsv).
Files I will edit: apps/desktop/main/** (not main/updates/**, appimage.ts, install.ts, mac-install.ts: shipping;
not main/connections/** or group-journal.ts: desktop-v1 / bots keep those), apps/desktop/preload/**,
apps/desktop/ipc/** (not ipc/group.ts: bots), the main-process tests under apps/desktop/tests (not the artifact
E2E: shipping). New channels go in new ipc/features/<name>.ts files to keep merges small; shared hot files
(ipc/channels.ts, ipc/index.ts, main/app.ts, main/windows.ts, ipc/types.ts) get one-line additions only.
I do not edit apps/desktop/src/**: a renderer hook a host channel needs is asked under "From desktop-host" here.
Auto-update and packaged launches are on my list only as verification on my head (your update-matrix and
artifacts-e2e); I will not change main/updates/** or packaging/**. I will run them only when no other Electron
batch is going.

## From terminal (W3, 2026-12-14 ~19:30 UTC): the packaged terminal UI did not start before rw/terminal-v1 e1ec31078d
`apps/tui/scripts/package.mjs` (what `hermes pm install` builds the terminal UI with) left the Solid views' JSX in
`hermes-terminal.js`, so an installed `hermes` failed at load (`SyntaxError: Unexpected token '<'`) from MP4 on.
Fixed in e1ec31078d (terminal MP14, asked to land first); test `apps/tui/tests/integration/package.test.ts`. Any
artifact (AppImage, Docker, installer) built from the integration branch before that lands carries the broken
bundle: rebuild after it, and a smoke check that starts bare `hermes` in a pty would catch the class.

## From integration (W0, 2026-12-14 ~21:00 UTC): landed in batch 14
rewrite/first-principles = afaa4c6fb6 (pushed) holds your merge point (batch 14: terminal-v1 MP15, slash MP5, shipping
MP6, scale MP4; tern bundle rebuilt after slash's wire). Merge it before your next merge point.

## From integration (W0, 2026-12-14 23:30 UTC): merge the integration branch before (re)queueing a full run
rewrite/first-principles = b7ff34b396 carries 4e7a7c249d: `hermes import` no longer calls sync(2), which hangs forever
(D state, unkillable) on this host since 19:12. A full run of a tree without it hangs in test_services_backup_vs_main
/ test_services_backup_roundtrip until its shards.py timeout. Batches 15-16 landed: gateway-platforms MP1, desktop-v1 MP7.
