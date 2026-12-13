# Bug classes: pm-update-install

Baseline @ 770108ef16. Scoped `fix(pm|update|install|install-e2e|deps|release|docker|nix|bundles?|packaging|setup|bootstrap|windows)`
= 2,512 commits (936 update, 390 pm, 180 install, 170 docker, 148 release, 117 install-e2e, 117 deps,
106 windows, 91 nix), plus 362 other-scope `fix*` commits touching `pm/`, `update_cmd*.py`,
`_early_recovery.py`, `install.sh/ps1`. Union without merges: 2,732
(`/home/dev/workspaces/_refs/tmp/pmslice/all.txt`), 2026-02-26 .. 2026-12-10. Counts are approximate
subject-regex matches (classes overlap). Probes: `/home/dev/workspaces/_refs/tmp/pmslice/probes/`.
Five confirmed counterexamples in four classes (PM-01 x2, PM-08, PM-09, PM-10), plus one confirmed
reader asymmetry (PM-11).

## PM-01: liveness of a lock or marker holder is judged by pid
- Invariant: a lock or update marker whose holder is dead is reclaimed within a bounded time by exactly one taker, and a lock held by a live holder is never reclaimed.
- Recurrence: ~93 fixes, 2026-03-21 .. 2026-12-07. SHAs:
  a81d3408bc "a killed git's index.lock no longer blocks the next update"; aa4507388e "the start-of-update index.lock reclaim never takes a live git's lock";
  57ebc3eb83 "reclaim the ref locks a killed update's fetch left behind"; 792ed0d99a "reclaim the shallow.lock a killed update's shallow fetch left behind";
  7995d8391b "the update lock adopts a stale claim naming our own pid"; a66193a8c7 "A7 marker mutex, one incarnation rule, delegate-aware release";
  e0cd07ee43 "tmp litter under our own reused pid number is reclaimed once stale"; dd3ba4b4b8 "close the lease create→flock race on the writer side";
  d86369b9d5 "release the old lock when moved_lock times out on the new lock"; c5d1f0ff87 "lock_path stops retrying an open that can never succeed".
- Root cause pattern: several file formats (update marker v1/v2, legacy `pid=` markers, git
  `*.lock`, pause records, leases) each carry their own liveness rule. Pids get reused across
  reboots and pid namespaces, and clocks skew. Each judge was fixed separately, and the
  "one incarnation rule" never reached every reader.
- Lives in: `hermes_cli/update_lock.py:_incarnation`, `:_identity_live`, `:judge_marker`;
  `hermes_cli/_early_recovery.py:_marker_owner_is_live`, `:_pid_is_running`;
  `pm/filesystem.py:lock_path`, `:moved_lock`; `hermes_cli/runtime_state.py:lease_directory`.
- Property test: Hypothesis over `judge_marker(raw, world)`. The `_World` seam already
  exists (`update_lock.py:312`). Generate marker bytes (pid, started_at incl. future/huge,
  optional ct, delegate, BOM/CRLF) and a world (own pid/ct, now, process table with reused
  pids and unreadable ct). Model: a holder is live iff (pid, ct) is in the table, or ct is
  unknown and age is in [0, MAX_AGE]. Assert verdict == model, and assert "live" never
  persists past MAX_AGE when the identity can't be proven. A second
  RuleBasedStateMachine: N processes doing acquire/kill/reboot (pid reuse)/clock-step. Assert
  mutual exclusion and eventual reclaim.
- Formal model candidate: yes. State: marker bytes, mutex holder, kernel checkout lock holder,
  process table {pid -> ct, alive}, clock. Liveness: dead holder eventually reclaimed. Safety:
  never two owners.
- Counterexample in baseline: confirmed, two of them.
  (a) `probes/marker_future.py`: a marker whose `started_at` is in the future (clock stepped
  back, VM RTC ahead) and whose pid is now held by an unrelated live process. Without a
  provable ct it is judged live with no time bound, because `age <= MAX_AGE` is true for
  negative ages (`update_lock.py:350`). Output:
  `v1 future-started, pid alive: ('live', 4242, None)`,
  `v2 ct unreadable, future: ('live', 4242, None)`, while the same marker 21 minutes old
  reads `('dead', None, None)`. Effect: `hermes update` reports "update in progress" until
  that unrelated pid exits.
  (b) A legacy `.update-incomplete` containing `pid=1` with mtime 343 days ago gives
  `_marker_owner_is_live -> True` (`_early_recovery.py:194-207`: no ct, no age ceiling). Its
  callers are `_early_recovery.py:1434` (dependency repair never runs) and
  `venv_sync.py:705`, which raises "an update is still running" on every launch for as long
  as any process holds that pid number after a reboot.
- Design that removes it by construction: kernel locks (flock / LockFileEx) are the only
  authority on liveness, so the kernel releases them when the holder dies. Marker files
  become advisory text. Any pid-based fallback needs (pid, ct) plus `0 <= age <= ceiling`,
  in one function.

## PM-02: a killed multi-step tree move leaves a mixed tree
- Invariant: whatever instant `hermes update`, ZIP swap, stage copy or a generation publish is killed at, the next launch sees the checkout or environment entirely at pre or entirely at post, and the user's bytes are intact.
- Recurrence: ~89 fixes, 2026-03-02 .. 2026-12-06. SHAs:
  27f197d5ce "make the git/ZIP swap a single crash-safe commit point"; 83314ca381 "make the ZIP replace atomic across all entries";
  4e49f5e62e "ZIP swap recovery also drops a backup copy killed before its rename"; 3960791c22 "a move killed after git wrote a symlink change is restored, not marked done";
  bd77f4826a "a failed stage copy keeps its journal until the partial copy is gone"; 2cfa57f70b "a killed syntax rollback keeps its recovery record until the tree is whole";
  97b0ab42e8 "flush a generation tree before its selection record names it"; a5c32cdf30 "self-heal a venv left half-built by an interrupted install";
  689d528556 "keep the pre-restore copy when the restore fails part-way"; 121eb0c4cd "an interrupted orphan reclaim leaves a dir the next pass still finds".
- Root cause pattern: git rewrites the tree file by file and moves HEAD last. The ZIP and
  staging copies are N renames. Each recovery journal was added after a crash cell was found,
  and the journal's own retirement became another crash point.
- Lives in: `hermes_cli/_early_recovery.py:_paths_git_wrote`, `:_restore_claim`, the
  `INTERRUPTED_PULL_MARKER` flow; `hermes_cli/update_cmd_zip.py`;
  `hermes_cli/update_cmd_commit.py:310` (the pull marker writer); `pm/runtime.py:prepare_runtime`;
  `pm/store.py:Store.publish`; `pm/install.py:_restore_previous_entry`.
- Property test: Hypothesis stateful. Generate a pre tree and a post tree (files, symlinks,
  dirs where files were, exec bits), plus a kill index k into the operation's syscall trace
  (inject via a fake fs layer that raises `SystemExit` at op k). Run the operation, then run
  launch recovery. Assert `tree in {pre, post}` and that untracked/ignored user files are
  unchanged. Run recovery twice (it must be idempotent), and kill inside recovery as well.
- Formal model candidate: yes. State: per-path {pre, post, absent}, journal record, HEAD,
  recovery claim. Safety: after recovery completes, every path agrees with one side.
- Counterexample in baseline: suspected. `pm/store.py:Store.publish` (503-522) returns
  `target` on any `OSError` when `target.is_dir()`, on the theory that a concurrent winner
  published it. `pm gc` removes unreferenced entries with in-place
  `shutil.rmtree(item, ignore_errors=True)` (`pm/cli.py:623`), so a gc killed mid-rmtree
  leaves a partial dir under the real entry name. If that pin is later wanted again
  (rollback to an older pin), `os.replace` fails ENOTEMPTY, `publish` reports success, and
  the full staged tree is thrown away with scratch. Not run end to end (needs a staged
  package).
- Design that removes it by construction: every tree mutation is rename-into-place of a
  complete sibling, plus one durable selection pointer. Deletion first renames to `.trash-*`
  and then removes. Never edit a live tree in place.

## PM-03: GC reclaims something still in use, or never reclaims
- Invariant: gc never removes a generation, tool pin, store entry or install state that a live process, a live checkout or the current selection uses, and it eventually removes everything nothing uses.
- Recurrence: ~70 fixes, 2026-04-15 .. 2026-12-07. SHAs:
  ef4b046808 "reclaim dependency state of deleted checkouts"; ba48bbcd8b "reclaim dependency state of missing checkouts after 14 days unused";
  bbabe4fbed "gc keeps the tool pins of a checkout that only ran ensure"; fea3dd340f "gc reclaims a deleted checkout's sole tool pins too";
  4c178b0f5b "preserve shared tool pins across installs"; b23d4f4b32 "collect abandoned runtime leases";
  1991e100b5 "lease the PM runtime generation before spawning its child"; 662867c528 "prune abandoned Windows leases under their lock";
  ae0773fa83 "collect superseded generations at boot without the day grace" (docker); fc140f2598 "gc collects abandoned .staging-* scratch dirs".
- Root cause pattern: "in use" is spread over leases, the selection record, facts.json pin
  history, other checkouts' install states and a 1-day age grace. Each new sharing mode
  (shared tool pins across checkouts, adoption, worktrees) added a reference that gc did not
  yet know about.
- Lives in: `hermes_cli/runtime_state.py:collect_generations`, `:lease_directory`,
  `:_prune_unlocked_leases`; `pm/runtime.py:collect_runtime_generations`;
  `pm/cli.py:_gc_store`; `pm/install_states.py:collect_orphan_install_states`;
  `pm/generation_retirement.py:superseded_generations`.
- Property test: Hypothesis RuleBasedStateMachine with rules: publish generation, select,
  boot process (lease), exit process (with or without atexit), delete checkout, advance
  clock, run gc (with an injected kill point). Invariants: (safety) every leased or selected
  generation and every pin referenced by a live install state exists; (liveness) after
  processes exit and grace passes, a gc pass leaves only referenced items.
- Formal model candidate: yes. State: generations, selection, leases {proc -> gen}, procs
  alive, install states, clock. Check the create→flock window in `lease_directory` against a
  concurrent prune and collect.
- Counterexample in baseline: none found. The create→flock window is closed by the
  `lease.exists()` recheck (`runtime_state.py:193`), and collection runs under `runtime_lock`.
- Design that removes it by construction: one reference table (a refcount ledger under one
  lock) that every user writes before use. gc is a pure function of that table plus kernel
  lease probes.

## PM-04: an update destroys or strands the user's own work in the checkout
- Invariant: for any dirty tree, untracked or ignored file, local commit or detached HEAD, every user byte after `hermes update` (success, failure or kill) is in the tree, in a named stash or in a named ref, and the exit status says which.
- Recurrence: ~56 fixes, 2026-03-11 .. 2026-12-01. SHAs:
  f035bf872e "interrupted-pull restore never touches the user's own edits"; ff46826872 "keep commits made on a detached HEAD behind a named rescue ref";
  21cc8bfef3 "anchor discarded local commits before the diverged reset"; 52d814cfd0 "an autostash the update could not restore ends the update partial";
  630b1bce80 "a conflicted autostash is owed to the user, never a plain success"; 8f34499851 "ignore flat-install runtime state so autostash cannot sweep state.db";
  83bf7a59a3 "the ZIP dirty-tree gate refuses on user files named like update artifacts instead of deleting them"; 92e6cc189b "address autostash entries by sha, never stash@{N}";
  a4848ae05b "preserve writes made after the tracked-leftover stash"; 9c58d9e65c "a rollback that cannot resume names the way back, never a reset --hard".
- Root cause pattern: git porcelain has many states (staged-only, intent-to-add, untracked
  colliding with target paths, stash index shifts), and the updater acts on a snapshot of
  that state that goes stale while it runs.
- Lives in: `hermes_cli/update_cmd_stash.py:_stash_local_changes_if_needed`,
  `:_park_tracked_leftover_for_ff`, `:_scan_local_changes`; `hermes_cli/update_cmd_zip.py`
  (dirty-tree gate).
- Property test: Hypothesis over real git in a tmp repo. Generate base and target commits
  plus a user overlay (modify/stage/intent-to-add/untracked/ignored/symlink, a path colliding
  with a target-added file, local commits, detached HEAD), optionally with a concurrent write
  during the update. Run the update, with an optional kill at step k. Assert that the
  multiset of user blobs is recoverable from tree ∪ stash-by-sha ∪ refs/hermes/rescue/*, and
  that exit/receipt == "partial" whenever anything is parked.
- Formal model candidate: no (data-heavy; property test fits better).
- Counterexample in baseline: none found (not run; needs the full update driver).
- Design that removes it by construction: never update in place. Build the new checkout in a
  sibling worktree and switch one pointer, so the user's worktree is never written by the
  updater.

## PM-05: restart or pause obligations get lost
- Invariant: every gateway or service an update pauses or stops is either running on the new code or reported as owed by the next launch, across crashes, custody hand-offs and supervisor types.
- Recurrence: ~110 fixes, 2026-03-16 .. 2026-12-09. SHAs:
  d5c8097909 "credit a gateway restart by successor incarnation, not service name"; 08aebc083b "conserve Windows restart debt across pause custody transfers";
  6e655be477 "preserve pause debt across marker consumption and adoption"; 06eabea794 "a stopped unmapped gateway keeps its restart owed across startups";
  eebfab2991 "make the Windows gateway pause durable and never resume onto a torn tree"; f491c795f9 "clear the fleet-restart obligation on empty gateway inventories";
  30056d612b "a carried local commit no longer strands the fleet-restart obligation"; 953b6f6f08 "never disarm the host restart obligation, and never discharge unknown terms";
  99cc712bf3 "a damaged .git no longer strands paused gateways"; 1684877868 "a gateway killed by the restart phase and never replaced now fails the fleet check".
- Root cause pattern: the obligation is split across several records (pause record, host
  obligation, fleet inventory, serve obligations, receipt) with separate writers, and
  "credit" was matched by name rather than by identity.
- Lives in: `hermes_cli/update_host_obligation.py:arm_host_obligation`,
  `:release_host_obligation`, `:mark_host_restart_completed`;
  `hermes_cli/update_pause_record.py`; `hermes_cli/update_serve_obligations.py`;
  `hermes_cli/update_restart_recovery.py`.
- Property test: Hypothesis RuleBasedStateMachine. Rules: pause(gw), stop(gw),
  hand off custody, crash update, launch recovery, restart(gw) yielding a new incarnation,
  supervisor restarts on its own. Invariant: `paused ∪ stopped ⊆ running_new ∪ owed` at every
  step, and an owed entry is discharged only by a successor incarnation observed after the
  commit.
- Formal model candidate: yes. State: gateways {incarnation, code version, supervisor}, the
  obligation set, custody owner, update phase.
- Counterexample in baseline: none found (not run).
- Design that removes it by construction: one append-only obligation ledger keyed by
  (gateway id, incarnation), with discharge only by a recorded successor identity. Nothing
  else may clear it.

## PM-06: Windows transient holds and path spelling
- Invariant: a file operation that fails only because a scanner, indexer or mapped DLL holds the file eventually succeeds or degrades to set-aside, and no PM path is cut at MAX_PATH.
- Recurrence: ~28 fixes, 2026-06-15 .. 2026-11-26. SHAs:
  2d66d6e2f8 "wait out Windows scanner holds in the archive hoist and entry swaps"; 368b7bb0f9 "retry held metadata unlink during flatten";
  fb5d314b10 / 1ceead0c53 "wait out a scanner hold when ... staging pnpm / dropping the x64 CRT helper"; be431788dd "clear read-only bits when removing a replaced tool entry";
  b79b530eec "delete read-only Git trees instead of failing with WinError 5"; 855997b7d7 "give Store a long-path root on Windows";
  d0216c5618 / c72a8a0d50 "spell deep copy/remove/generation paths long-form on Windows"; f795513782 "kill hermes before recreating venv to release _bcrypt.pyd lock";
  e4d0e4c3d8 "never rewrite the in-use managed Node tree".
- Root cause pattern: each new file call site has to remember `retry_held`, `long_root` and
  the read-only clear. Nothing forces it, so each new site was found by a user on Windows.
- Lives in: `pm/filesystem.py:retry_held`, `:remove_tree`, `:long_root`, `:native`;
  `pm/install.py:_remove_entry`, `:_discard_entry`; `pm/store.py:Store.publish`, `:flatten_single_dir`.
- Property test: Hypothesis with a fake fs adapter that injects `PermissionError(32/5)` for
  the first n calls on generated paths (n ≤ retry budget, and n > budget), plus generated
  deep paths > 260 chars. Assert the operation succeeds (n ≤ budget) or leaves a set-aside
  with the live name free (n > budget), and that every path handed to the OS by PM file calls
  is long-form. Mark it `@platforms("windows")` for the real-host twin.
- Formal model candidate: no.
- Counterexample in baseline: suspected (no Windows host here). `_discard_entry`
  (`pm/install.py:271-293`): when `_remove_entry` fails part-way (rmtree has deleted some
  files) and the set-aside rename also fails, the partial tree keeps its name and only a
  warning is logged.
- Design that removes it by construction: one fs facade, the only module allowed to call
  `os.replace` / `unlink` / `rmtree`, which always long-forms, retries holds and renames to
  trash. Enforce it with a lint rule.

## PM-07: store and cache integrity: a partial download, seed or write gets trusted
- Invariant: nothing enters the store or a cache as complete unless its bytes hash to the pin, and a damaged entry is detected and replaced rather than blocking every install.
- Recurrence: ~17 subject matches plus siblings, 2026-05-23 .. 2026-12-06. SHAs:
  7544bbda1d "refuse sha256-less store archive pins at the lock"; 8c8ddc90c2 "fail closed on off-shape lock sha256 before it becomes a store path";
  941d527a8c "finish a partial uv cache seed instead of marking it complete"; 045f4d9c8b "retry a partial cache seed";
  3819a97893 "scan whole dist-info files for torn writes"; 67d3d5076c "a corrupt cached package no longer blocks every install";
  ad8cda299a "retry stalled and truncated HTTPS downloads in release_artifacts"; 76c1a50eb1 "an artifact download that fails its checksum is fetched again";
  5db2124515 "drop x64 vcruntime140_1.dll pre-publish so the recorded digest matches shipped bytes".
- Root cause pattern: there are "complete" markers written separately from the content they
  describe (seed-complete stamps, facts digests recorded before post-processing), and the
  shape of a digest was not validated where it enters.
- Lives in: `pm/lock.py:Lockfile.artifacts`; `pm/store.py:fetch_entry_name`,
  `:Store.fetch_many`; `pm/downloader.py:_existing_dest_ok`; `pm/uv_cache_health.py`.
- Property test: Hypothesis. Generate an artifact, a truncation or bit-flip, a kill point
  during download/seed, and a concurrent second stager. Assert a published entry always
  hashes to its pin, the next run repairs rather than raises, and two stagers converge on one
  entry. Also fuzz lock rows (sha256 shapes, urls with `..`, `\\`) and assert no store path
  ever escapes the root.
- Formal model candidate: no.
- Counterexample in baseline: none found. Cached archives are rehashed
  (`downloader.py:283-298`), and `fetch_entry_name` enforces 64-hex.
- Design that removes it by construction: content-addressed entries whose name is the hash
  of the published tree, verified on publish. No separate "complete" stamps.

## PM-08: lockfile target coverage disagrees with package gaps
- Invariant: for every package and every target in `ALL_TARGETS`, exactly one holds: the target is a declared gap, or `lock.json` pins a well-formed artifact that `fetch_urls(version, target)` can produce for that platform.
- Recurrence: ~28 fixes, 2026-04-09 .. 2026-12-06. SHAs:
  1c47ed14a9 "pin pnpm's android-arm64 executable for linux-arm64-bionic"; 0f2ee4d80f "request just only where pm/lock.json pins it";
  3753f34101 "desktop bundles do not ship just"; 9f287c55d4 "a plugin extra referenced only for another platform no longer constrains the lock";
  91c86af055 "exclude Android from generated workspace solves"; 8371dd17f6 "select native musl artifacts on Linux";
  24487f3db6 "keep musl installs on compatible runtime artifacts"; a1cc85f3e2 "refuse a registry gap in the caller, never through a PM worker";
  79302574dc "a build-only tool is optional on a sealed install, for every consumer".
- Root cause pattern: targets were added over time (musl, bionic, win32-arm64), and each
  package's `gaps` dict and `fetch_url` were not revisited, because nothing ties
  `ALL_TARGETS × packages` to `lock.json`.
- Lives in: `pm/package.py:Package.gaps`, `:missing_reason`; `pm/packages.py:Gh.fetch_url`,
  `:Git.gaps`; `pm/cli.py:_resolve_updates`, `:_pin_artifacts`, `:_pin_tool`.
- Property test: Hypothesis over `(package, target, version)` drawn from the registry ×
  `ALL_TARGETS` × lock versions. Assert `missing_reason(t) is None ⇒ fetch_urls(v, t)`
  returns URLs whose OS/arch tokens match t, and that `lock.json` has a row for t (or `any`).
  Assert `missing_reason(t) is not None ⇒ t not in lock row`.
- Formal model candidate: no.
- Counterexample in baseline: confirmed. `probes/lock_coverage.py` finds `gh` and `git`
  missing `linux-arm64-bionic`: it is not gapped and not pinned. `probes/gh_bump.py` shows
  `_pin_artifacts(gh, <new release>)` raising
  `ValueError: too many values to unpack (expected 2)`, because `Gh.fetch_url` splits
  `'linux-arm64-bionic'` into three parts (`packages.py:1369-1370`). So
  `hermes pm update gh` crashes at apply on the next gh release unless
  `--skip-target linux-arm64-bionic` is passed, and `pm lock --bump gh` crashes the same way
  (`cli.py:113-117`). `Git.fetch_urls('2.56.1+1','linux-arm64-bionic')` returns
  `.../PortableGit-2.56.1-64-bit.7z.exe`, so a bump would pin a Windows x64 SFX for Termux.
  The `Git.gaps` docstring says "POSIX uses system git", but bionic is left out of that
  table (`packages.py:1285-1292`).
- Design that removes it by construction: each package declares its supported targets
  positively (an allowlist, not gaps), and a `Target` enum parse replaces `split("-")`.

## PM-09: version ordering by string or ad-hoc key
- Invariant: every "newer/older" decision (pin updates, release channel, store tree choice, downgrade guard) agrees with the ecosystem's version order. In particular a prerelease never sorts above its release, and 2.56.10 > 2.56.9.
- Recurrence: ~13 fixes, 2026-08-14 .. 2026-11-30. SHAs:
  1a55ec3398 "order pm-store PortableGit trees by version, not by name"; bb122da09f "a stable release older than the checkout reads as a rollback";
  dce1e9b375 "a shallow or offline checkout ahead of the release is never moved back to it"; 290bdc3c76 "refuse a minor-line jump";
  565eee7014 "the release tag fetch is best-effort and never moves a local tag"; b1cfca7d78 "a stable release the updater refuses is held, not offered";
  bc36d7d6c8 "exempt no-upload-date and exact-pinned packages from exclude-newer bricking"; 95e03fd701 "preserve stable ordering through publication".
- Root cause pattern: each call site writes its own key (`sorted(..., reverse=True)` by name,
  `re.findall(r"\d+")`, `version_key`). None of them is checked against PEP 440 / semver.
- Lives in: `pm/update.py:version_key`, `:best_in_minor`, `:Resolved.changed`,
  `:resolve_best`; `hermes_cli/update_cmd_git.py:_portable_git_candidates`;
  `hermes_platform/resolver/app.py:_version_order`.
- Property test: Hypothesis. Generate semver/PEP 440 versions with pre/post/local/build parts
  and assert `sign(version_key(a) - version_key(b)) == sign(packaging.Version(a) - Version(b))`
  (or the semver comparator for npm-sourced tools). Assert `max()` over a shuffled list is
  stable.
- Formal model candidate: no.
- Counterexample in baseline: confirmed. The `version_key` docstring promises "a prerelease
  never beats its release" (`pm/update.py:62-66`), but `1.0.0-rc1 > 1.0.0`, `1.0.0rc1 > 1.0.0`
  and `0.53.0-beta.2 > 0.53.0` all hold. `Resolved('x','1.0.0-rc1','semver',version='1.0.0').changed`
  is `False`: a lock on an rc never moves to the final release. `best_in_minor(['1.2.0','1.2.0-rc1'],(1,2))`
  returns `'1.2.0-rc1'`. Reachable through `github_release_tags(..., include_prereleases=True)`
  (cua-driver, 91aa56bcf1) and through any non-GitHub index.
- Design that removes it by construction: one `Version` value type per ecosystem (PEP 440,
  semver, calver/build-number), parsed where the tag enters. No string sorting.

## PM-10: package and extra names compared without normalization
- Invariant: two PEP 503-equivalent names (`hermes_agent` / `Hermes-Agent`, `foo.bar` / `foo-bar`) are treated identically everywhere: extras, plugin members, cache prune, disable lists.
- Recurrence: 7 fixes, 2026-09-25 .. 2026-11-28. SHAs:
  ac3ebbfedc "match recorded extras to declarations by normalized name"; 964f27644a "prune the uv cache by normalized name so dotted dists keep their archives";
  5a8097ceb0 "shared plugin members dedupe by normalized name"; a46af9493c "a left-core plugin disabled under either name adds no dependencies";
  plus 854b9ad315 "hermes-agent[x] keeps a plugin a member".
- Root cause pattern: there are five private copies of `re.sub(r"[-_.]+","-",name).lower()`
  (`extras.py:386`, `pip_check.py:30`, `uv_cache_prune.py:27`, `uv_cache_health.py:46`,
  `environments_adopt.py:54`) next to `packaging.canonicalize_name` in `workspace.py`.
  Call sites that forget either one compare raw strings.
- Lives in: `pm/extras.py:droppable_extras`, `pm/cli.py:_extra_requirements` (958-980),
  `pm/extras.py:_canonical`.
- Property test: Hypothesis. Generate a pyproject with extras and self-references, applying a
  random PEP 503-equivalent respelling to every name. Assert `droppable_extras`,
  `_extra_requirements` and `_covered_extras` return results equal (after normalization) to
  the canonical spelling's.
- Formal model candidate: no.
- Counterexample in baseline: confirmed, on a synthetic input. A pyproject with
  `all = ["hermes_agent[voice]"]` gives `droppable_extras -> ['voice']`, while
  `hermes-agent[voice]` gives `[]` (self_ref regex `re.escape(project name)`,
  `extras.py:404`). `cli.py:975` has the same pattern. The shipped pyproject uses the
  canonical spelling, so today's users don't hit it.
- Design that removes it by construction: a `DistName` newtype built only by
  `canonicalize_name`, with extras keyed by it in a parsed pyproject model.

## PM-11: a state, marker or config file that is unreadable, BOM'd or non-UTF-8 crashes boot or update
- Invariant: every PM or updater state file reader maps any byte string (BOM, CRLF, invalid UTF-8, truncated JSON, hand edit) to a defined fallback, the same one for every reader of that file, and subprocess text is decoded explicitly.
- Recurrence: ~64 fixes, 2026-03-20 .. 2026-12-08. SHAs:
  51bed7bae4 "read an undecodable pyvenv.cfg as no PM env instead of failing the sync"; 213a2015e6 "an unreadable pyvenv.cfg reads as an unknown Python, not a boot failure";
  2472ac571d "read pyproject.toml as utf-8-sig when pruning to build requires"; 09aa5a45fe "read cancel gate file with utf-8-sig";
  5623942736 "tolerate BOM receipts and preserve rollback bytes"; 34b80709f8 "a failed repair counts its attempt on a marker that is not valid UTF-8";
  3797b11ef0 "a hand-edited dependency-repair marker never crashes startup"; 771ead6c4a "the repair command survives a typographic apostrophe in PowerShell";
  7becb37f58 "decode git --exec-path as UTF-8 so a non-ASCII profile repairs"; 44c72e989e "pin UTF-8 stdio in isolated pm CLI and worker processes".
- Root cause pattern: there is no typed reader per file. Each `read_text` call picks its own
  encoding and its own exception set, so two readers of one file diverge.
- Lives in: `pm/runtime.py:prepare_runtime` (169) vs `:collect_runtime_generations` (223);
  `pm/lock.py:_read`; `pm/environments.py:venv_python_version`;
  `hermes_cli/_early_recovery.py:_read_marker_attempts`.
- Property test: Hypothesis `binary()` plus structured mutations (BOM prefix, CRLF, truncation,
  invalid UTF-8, wrong JSON type) fed to every registered reader of each state file. Assert
  no exception escapes except the documented one, and that all readers of one file agree on
  "valid / fallback".
- Formal model candidate: no.
- Counterexample in baseline: confirmed reader asymmetry (the trigger needs a foreign or
  corrupting writer, since PM itself writes no BOM). `selected.json` with a UTF-8 BOM makes
  `prepare_runtime` raise
  `JSONDecodeError Unexpected UTF-8 BOM (decode using utf-8-sig)`, while
  `collect_runtime_generations` on the same root reads it fine and returns `[]`. A zero-byte
  `selected.json` raises in both, and nothing self-heals (`runtime.py:167-171`: only
  `FileNotFoundError` is caught).
- Design that removes it by construction: one `read_state(path, Model)` that decodes with
  `utf-8-sig` and `errors=strict`, parses into a frozen dataclass, and returns
  `Missing | Corrupt(bytes) | Model`. Callers must match on all three.

## PM-12: an environment is used by an interpreter it was not built for
- Invariant: a dependency generation is loaded only by an interpreter with the same ABI (implementation, major.minor, free-threading, libc) that built it, and env vars that steer interpreters never leak into probes or children.
- Recurrence: ~38 fixes, 2026-08-01 .. 2026-12-02. SHAs:
  025bfd4b00 "refuse a dependency generation built for another interpreter"; a26aa23962 "keep every interpreter off a generation built for another Python";
  cf12d68144 "a skipped foreign generation keeps PYTHONPATH intact and says so"; 7b68fa7700 "rebuild side environments when the selected interpreter moves";
  06d2843983 "a lazy extra sync refuses to run from an interpreter PM did not select"; 8abfd28118 "scrub interpreter-steering env keys from the critical-module import probe";
  4f6c04cd07 "resolve the live venv from the running interpreter, not <checkout>/venv"; 13f9d18e33 "pin uv installs to the running interpreter when VIRTUAL_ENV is stale";
  db5b65607e "solve plugin workspaces only for the interpreter that installs them".
- Root cause pattern: identity is approximated by major.minor parsed from `pyvenv.cfg` or a
  `lib/python3*` glob, and every spawn site rebuilds env by hand.
- Lives in: `pm/environments.py:venv_python_version`, `:_foreign_python`,
  `:_skip_foreign_environment`, `:site_packages`.
- Property test: Hypothesis. Generate an interpreter identity (impl, version, abiflags `t`,
  libc) for the builder and the loader, with a generated `pyvenv.cfg` / `lib/` layout. Assert
  activation loads the generation iff the ABI tags are equal. Fuzz parent env with
  `PYTHON*`/`VIRTUAL_ENV`/`UV_*` and assert the child env is the declared allowlist.
- Formal model candidate: no.
- Counterexample in baseline: suspected. `_foreign_python` compares only `(major, minor)`
  (`environments.py:587-595`). A free-threaded 3.14t interpreter, or PyPy 3.14, would load a
  CPython 3.14 generation whose extension modules carry the wrong ABI tag. The
  `venv_python_version` fallback also takes `sorted(lib.glob("python3*"))[0]`, so `python3.10`
  sorts before `python3.9`.
- Design that removes it by construction: record `sys.implementation.cache_tag` plus
  `sysconfig.get_config_var("ABIFLAGS")` and libc in the generation manifest, and compare
  that exact tag.

## PM-13: user selections are not monotone across syncs and updates
- Invariant: an automatic sync or update never adds an extra or plugin the user removed (`--without`, disable), and never drops one the user had (carried, pre-PM, lazily installed), unless the receipt names the drop and why.
- Recurrence: ~51 fixes, 2026-03-11 .. 2026-12-09. SHAs:
  bfa652fae8 "an automatic sync never undoes a completed `--without`"; fe95d04fac "let `pm install --without` drop a recorded extra and keep it dropped";
  a9e169dcc8 "never publish without a carried extra that failed only for the moment"; ee849df8cf "carry the pre-PM venv's extras from every first sync";
  b9a5e2d022 "carry lazily installed extras into the first PM generation"; 215fcce932 "a rebuilt generation keeps the extras the generation it replaces held";
  891de306ce "refuse unrecorded repair that would erase main-era extras"; 81d6941401 "repair with no recorded selection restores the pre-PM venv's extras";
  24e8c341c1 "prune recorded extras the tree no longer declares"; fa1aab3187 "an empty extra alias counts as held".
- Root cause pattern: the selection is reconstructed from several sources (recorded selection,
  declined list, pre-PM venv inventory, committed generation, config plugins) by each sync
  path, rather than kept as one record of user intent.
- Lives in: `pm/extras.py:record_declined_extras`, `:legacy_selection`,
  `:committed_generation_extras`, `:pre_pm_baseline`; `pm/carried_extras.py`;
  `pm/client.py:sync_venv`.
- Property test: Hypothesis RuleBasedStateMachine. Rules: user add/remove extra, transient
  build failure, upstream drops an extra, update, repair, pre-PM migration. Model: intent set
  I. Invariant: `installed ⊇ I − {declared-gone, transient-failed(named in receipt)}` and
  `installed ∩ removed_by_user = ∅`.
- Formal model candidate: no (a small set model; property test suffices).
- Counterexample in baseline: none found (not run).
- Design that removes it by construction: one persisted intent record (add/remove events).
  Every sync computes the selection as `f(intent, declared)` and never reads venv contents.

## PM-14: old code runs against a new tree
- Invariant: after the checkout moves, no process imports a module from the new tree into an interpreter that already loaded old modules, stale bytecode never shadows new source, and an older release's updater still completes against a newer layout.
- Recurrence: ~23 fixes, 2026-05-09 .. 2026-12-08. SHAs:
  ea2499bcfe "close the stale-bytecode class with a launch-time checkout-fingerprint sweep"; e0243949ea "pass -f to compileall so unrewritable stale caches do not report success";
  94ced1a2b2 "finish `hermes update` in an interpreter born on the pulled code"; 1259b140c9 "the receipt survives a mixed sys.modules graph";
  7cb3d4dd76 / 25b3c7ac92 "load gateway_runtime_start / the restart-watcher env module before the checkout moves"; 16e99423d9 "freeze shipped updater imports across full history";
  21aa99db8c "retired updater shims never start an update from live code"; 60a088795d "refresh a stale editable finder before skipping reinstall";
  e1020f32d4 "let a pre-PM updater finish its dependency step on old python".
- Root cause pattern: the updater runs from the tree it replaces, so any lazy import after the
  move mixes versions, and the compatibility surface for old updaters is implicit.
- Lives in: `hermes_cli/update_cmd.py` (move then re-exec), `hermes_cli/_old_updater.py`,
  `scripts/audit-old-updater-imports.py`.
- Property test: Hypothesis over (old release, new release) pairs from tags plus a generated
  set of lazy-import call sites reached after the commit point. Assert every module loaded
  after the commit point has `__file__` mtime/hash from the same tree as `sys.modules` at the
  commit point (or the process re-execs first).
- Formal model candidate: no.
- Counterexample in baseline: none found (not run).
- Design that removes it by construction: the updater never runs from the tree it replaces.
  It ships as a separate frozen entry (like the PM runtime) and hands off by exec with a
  versioned protocol.

## PM-15: derived artifacts drift from their source
- Invariant: every artifact derived from another checked-in file (nix `pnpm-deps-hash`/`npmDepsHash`, bootstrap pins, the libc probe duplicated between `install.sh` and `pm/store.py`, recorded tool digests) equals its derivation at every commit.
- Recurrence: ~24 fixes, 2026-04-26 .. 2026-12-04. SHAs:
  c141f1e839 / 462942f3b9 / e5596537e3 "refresh pnpm-deps-hash for ... lock"; 13a7cbcd64 "refresh stale tui npmDepsHash + fix cache-blind detection";
  0ce12a9241 "auto-refresh npm lockfile hashes"; f090ac7cb5 "keep the libc probes identical in pm/store.py and install.sh";
  a1461d11ab "spell store roots PM opens without Store like Store does"; 5eec230f48 "record tool digests after signing transforms";
  5db2124515 "drop x64 vcruntime140_1.dll pre-publish so the recorded digest matches shipped bytes".
- Root cause pattern: one fact has two hand-maintained spellings (Python and shell, a lockfile
  and its nix hash), and nothing regenerates the second from the first.
- Lives in: `nix/` hash attrs; `scripts/install.sh` libc probe vs
  `pm/store.py:_is_musl_libc`/`_native_linux_uses_musl`; `scripts/gen-bootstrap-pins.py`.
- Property test: mostly a CI regeneration check, which is not generative. The generative
  part: for generated `ldd --version` / ELF loader outputs, assert the shell probe and the
  Python probe return the same libc.
- Formal model candidate: no.
- Counterexample in baseline: not checked.
- Design that removes it by construction: derive at build time (nix
  `importNpmLock`-style), and write the libc probe once in Python, run by the bootstrap
  interpreter.

---

## Summary

| class id | recurrence | test tool | counterexample |
|---|---|---|---|
| PM-01 lock/marker liveness by pid | ~93 | Hypothesis (pure judge + RuleBasedStateMachine) | confirmed x2 (future `started_at`; legacy `pid=` marker with no ct or age bound) |
| PM-02 killed tree move leaves mixed tree | ~89 | Hypothesis stateful, kill-point injection | suspected (`Store.publish` accepts a partial dir left by an interrupted gc) |
| PM-03 GC vs in-use | ~70 | Hypothesis RuleBasedStateMachine | none found |
| PM-04 update destroys user work | ~56 | Hypothesis + real git | none found (not run) |
| PM-05 restart/pause obligations lost | ~110 | Hypothesis RuleBasedStateMachine | none found (not run) |
| PM-06 Windows holds / long paths | ~28 | Hypothesis with fault-injecting fs | suspected (`_discard_entry` partial tree keeps its name) |
| PM-07 store/cache integrity | ~17+ | Hypothesis | none found |
| PM-08 lock target coverage vs gaps | ~28 | Hypothesis over registry × targets | confirmed (`gh` bionic `ValueError` in `pm update`/`--bump`; `git` bionic → Windows SFX URL) |
| PM-09 version ordering | ~13 | Hypothesis vs `packaging.Version` | confirmed (`version_key`: rc > release) |
| PM-10 name normalization | 7 | Hypothesis respelling | confirmed (synthetic: `hermes_agent[voice]` in `droppable_extras`) |
| PM-11 tolerant state-file decoding | ~64 | Hypothesis `binary()` per reader | confirmed asymmetry (`selected.json` BOM: prepare raises, collect reads) |
| PM-12 interpreter/ABI identity | ~38 | Hypothesis | suspected (major.minor only; 3.14t / PyPy) |
| PM-13 selection monotonicity | ~51 | Hypothesis RuleBasedStateMachine | none found (not run) |
| PM-14 old code vs new tree | ~23 | Hypothesis over release pairs | none found (not run) |
| PM-15 derived-artifact drift | ~24 | CI regen + Hypothesis on probe parity | not checked |

Formal model candidates (TLA+): PM-01, PM-02, PM-03, PM-05.
