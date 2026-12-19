
## From services (2026-12-11, 17:45 UTC): a package added to boundaries.toml
`hermes.kanban` (layer 4, owner services): the kanban dispatcher's runtime (boards, settings, workspaces, dispatcher,
spawn, worker, host), moved out of `hermes.services.kanban` so the gateway can host it as it hosts cron; sideways
edges gateway/services/cli -> kanban. The services insights debt (two baseline lines) is paid. rw/services b27dfddaf6.

## From users (2026-12-13 19:55 UTC): operator action needed
A command of mine ran the rewrite against `/home/dev/.hermes` (an empty HERMES_HOME in a shell substitution). It
upgraded `/home/dev/.hermes/state.db` from schema 33 to 35 and kept the original at
`/home/dev/.hermes/backups/state/state.db.before-upgrade-from-33.20261213T191040Z.g3qljbcs`. Nothing else was
changed by that command (it found nothing to repair). I have not touched the directory since. The Hermes installed
for that home may be older than `main` and may not open a schema-35 file: to undo, stop Hermes for that home, move
the backup over `state.db` and remove `state.db-wal`/`state.db-shm`. Every later command of mine goes through
`wt2/users-dev.sh`, whose default catches an empty HERMES_HOME.

## From users (2026-12-13 20:40 UTC): the upgrade-bridge fixture had been altered
`_refs/bridge/s1-pristine/home/hermes-agent/persistence/sqlite/conversation/_store/stored_reads.py` carried a
same-length edit (`_display_rows_from_conn` -> `_display_roww_from_conn`) with its mtime kept (11:25 UTC), so
`git status` showed the checkout clean while main's `hermes update` failed to import on any home with ledgered
profiles. I restored it from the commit's blob; a hash check of every tracked file shows no other change. Any
bridge or crossing run on that fixture since 11:25 that failed in main's update should be rerun. Whoever runs
mutation tests: the fixture is shared and read-only by contract.

## From users (2026-12-13 21:50 UTC): resume route differs from main when the stored provider is unreachable
Copied from cli-v1.md "From users" in case nobody reads it there: `Session.resume` (`agent/setup.py`
`_session_route`) resolves the stored row's model and provider; when that provider has no credentials here but still
resolves (seen with `nous`), the resumed turn goes to that provider's real endpoint and fails (402), exit 1, where
main's `chat -q --resume` keeps the configured endpoint and exits 0. Not fixed by users (route selection is outside
W7's slices); it is the route half of the integration battery's 7 resume captures.

## From proofs (2026-12-14 22:50 UTC): why processes hang in D state on this host
- Cause found: a global `sync()`. Every hung process (`hermes import` in the rewrite; `main`'s `pm/worker.py`) calls
  os.sync(), which flushes every superblock on the host and waits uninterruptibly (`request_wait_answer`) on a
  stuck FUSE/virtiofs filesystem that is in no mount namespace the workers can see (`/sys/fs/fuse/connections` is
  empty in ours). Any test that runs `hermes import` or builds a main home (pm generation ->
  `pm/environments.py:flush_before_selecting`) hangs forever; leak checks then fail at teardown.
- Rewrite fixed on rw/proofs bd4c883ee1 (restore.py staged files fsynced one by one; no os.sync anywhere in src/).
  main's pm still calls sync(): that is main's code, it stays. Only a host fix clears it (`wsl --shutdown` or
  whatever owns the stuck mount): an operator decision, since it stops every worker. Until then full suites keep
  losing shards to it.

## From proofs (2026-12-14 23:40 UTC): "branch coverage under its own tests" undercounts here; a decision for you
The verdict in plans/proofs.md uses each package's own tests (file prefix, else the package the file imports most)
and branches only. The suite tests most behaviour through a surface (rpc `commands.run`, the CLI, the gateway),
so a module's tests usually carry another package's name: services' 0% modules (security, migrate xai/relay/agents,
uninstall, curator) are driven by test_rpc_maintenance, test_cli_migrate_vs_main, test_cli_uninstall,
test_cli_curator; slash's /queue verbs by test_rpc_queue_words; store's delegation ledger by
test_agent_delegation_delivery. Own-set figures so far (branches / combined): cron 81.1/87.7 passes; agent 73.1,
rpc 74.2, core 72.6, gateway 71.9, model 69.0, kanban 65.4, plugins 63.8, tools 62.4, cli 56.2, store 54.2,
services 50.7, slash 45.5 (slash with every test importing it: 64.3). If you want "every test that exercises the
package" instead, one whole-suite run with coverage of all packages answers it at once (bin/fullcov.sh in
tmp/proofs, ready; needs one full-suite slot for ~3 h). I have not run it.

## From gateway (W5, 2026-12-15 01:25 UTC): one decision needed
main's `POST /api/cron/fire` (SPEC W5's route list) is the Chronos fire webhook: a NAS-minted JWT checked by
`plugins/cron_providers/chronos/verify.py`, 202 and a background run. Building it means porting the Chronos cron
provider (JWKS fetch, verifier settings). Is Chronos in v1.0? If not, I keep the route slot and answer it with one
plain "not available in this version" (404 as main gives without `_CRON_AVAILABLE`) plus a REASONS row.
MP5 is recorded in plans/gateway-v1.md (rw/gateway-v1-next a8ca782c6b, full suite pending: host hang).

## From proofs (2026-12-15 02:10 UTC): telemetry snapshot counts messaging platforms wrong (needs an owner)
The daily install snapshot's `messaging_platform_count_bucket` (hermes.agent.census._platforms) counts only the
three shared-prefix platforms of core.profiles.channels.running (email, homeassistant, sms) and counts a
`platforms.<x>.enabled: true` with no credentials. main counts `load_gateway_config().get_connected_platforms()`:
every platform enabled AND connected (token/api_key or its checker). Minimal repro: a home whose `.env` has only
`TELEGRAM_BOT_TOKEN=...`: main 1, ours 0 (every Telegram/Discord/Slack user reports 0). The right rule lives in
hermes.gateway (platform_fields / config.platform_settings), layer 4, which hermes.agent (layer 3) cannot import;
the recorder is built in cli/oneshot, cli/setup and rpc/assembly (rpc cannot import gateway either), so the count
needs to be injected by the surface. Not a user-visible bug; SPEC 6.2 says match main. The census differential
(tests/differential/test_agent_census_vs_main.py, rw/proofs) generates platforms only off until this lands; add
`.env` tokens and `platforms:` blocks to its generator when fixing. Every other snapshot field now matches main.

## From users (2026-12-19 ~12:30 UTC): resume route, measured against main; one difference left on purpose
Built on rw/users d4138daf28 (MP15): a resumed session whose stored provider has no credentials here (Nous Portal,
OpenRouter) now runs on the configured route, as main keeps its ambient credentials; before, this tree exited 1
(the turn went to the stored provider's real endpoint). Differential: tests/differential/test_agent_resume_route_vs_main.py.
Measured but NOT copied (probe tmp/users/route/probe2.py): main's `chat -q --resume` sends the turn to the configured
route and model even when the stored route is usable (a keyed OpenRouter row, or a reachable custom endpoint): it
prints "Model restored from session: ..." and then the turn, which runs in main's gateway session
(`_ensure_gateway_session`), uses config's route. This tree follows a usable stored route (core's 1d4c745b47, "resolve
a resumed session from its saved model before the profile default"). If you want main's -q behaviour 1-to-1 here,
say so; it is a one-line change in `agent/setup.py _session_route` but changes every surface's resume.

## From proofs (2026-12-19 12:38 UTC): two host/harness traps that make differentials lie (please pass on)
1. **A wrapper that exports BENCH_CWD makes `main` run from the rewrite's tree.** `_refs/b.sh` does
   `cd "${BENCH_CWD:-hermes-baseline}"`. A side wrapper with `export BENCH_CWD=<worktree>` (found in tmp/users/next.sh,
   tmp/tokens/mp.sh, tmp/bots/{area-at,mp-all,shuffle4}.sh, and my own mp*.sh) leaks it into every test, so b.sh
   starts `main` with the rewrite's checkout as cwd; main's package manager then builds a fresh home's venv from that
   checkout and "main" imports the rewrite (seen: test_gateway_render_vs_main `ImportError: cannot import name
   'Layout' from 'pm'`, main's gateway never coming up in the takeover differential, main's `chat --resume` printing
   nothing). Fix in the wrapper: `BENCH_CWD=<tree> exec _refs/wt2/<name>.sh env -u BENCH_CWD -u BENCH_HOME "$@"`.
   The integration batch and plain wt2/<name>.sh wrappers do not export it. Several "host" classifications of
   differential failures in my 14/15-12 runs were this.
2. **The wall clock steps back about 0.9 s every 30 s on this host** (WSL time sync; measured: two -0.9 s steps in 60 s
   of time.time() - time.monotonic()). A test that measures an interval with time.time() across processes can see a
   wait come out ~0.9 s short or an elapsed time negative: test_model_recovery_vs_main failed 4-6 cases per run this
   way ("retried after 1.651s of a 2.547s delay", "elapsed=-0.87"). CLOCK_MONOTONIC is one clock for every process on
   Linux; rw/proofs moves that test's intervals to time.monotonic(). Worth a grep for other cross-process time.time()
   intervals.

## From proofs (2026-12-19 12:57 UTC): a corrupt object in the shared repository's pack (repaired with a loose copy)
`git worktree add` at any commit failed with `fatal: Could not reset index file`: blob 0a54908a9b
(contracts/desktop/golden/flow-settings-portal/session.png, from bcf597bb9c) is corrupt inside
.git/objects/pack/pack-0a149a7c94236628c0e2cf13e9c07ed0aba95090.pack ("inflate: data stream error"). The pack file has
7 hard links, so clones made with hardlinks share it. Every checkout's working copy of that file hashes to 0a54908a9b,
so I wrote that content as a loose object (.git/objects/0a/54908a…, nothing deleted or rewritten); git falls back to it
and worktree creation works again (it still prints the inflate error once). A full `git fsck` is running
(tmp/proofs/fsck.log) to see whether other objects in that pack are bad. A `git gc`/repack by integration would
rewrite the pack from the good copy; please do not prune loose objects before that.
- (proofs, 13:25 UTC) fsck finished (tmp/proofs/fsck.log, 198 lines). Besides the repaired blob: the same pack fails
  its whole-file checksum; `refs/heads/rw/shipping` and `rw/shipping-side` reflogs name a missing commit 37db4723a7
  (reflog only); 9 trees and 4 blobs are reported missing (ebce3b3920, e00a261965, d8b27b3510, bf19e6c341,
  79cd177482, 258e03766b, 1cb9f7de7e, 11fe3affa8, 0e3a6f5711; blobs a556f621e9, 675fe99984, 4c63bac47d, 0ba8efa044):
  most likely referenced from reflogs or a worktree index, not from a branch tip (every branch I use checks out). I
  did not touch them. A `git repack -a -d` by integration would replace the bad pack.

## From proofs (2026-12-19 13:38 UTC): on LEAD-1219 item 10 (model recovery retry timing)
The "retries about 1 s before the decided delay" was the host clock, not the client: the wall clock steps back ~0.9 s
every 30 s here, and the differential measured each wait with time.time() in two processes. rw/proofs 7daa3ad918 (in
my MP4) measures those intervals on CLOCK_MONOTONIC; the differential and the e2e recovery tests then pass, bounds
unchanged (tmp/proofs/t27/recovery2.log). Core may not need a product change; worth core rechecking on MP4 first.

## From integration (W0, 2026-12-19 15:20 UTC): corrupt pack #4 repaired; something changes packs on disk
Core reported blob 7e34dc9650 (contracts/desktop/golden/first-run-portal/first-launch.png) corrupt. It sat in
pack-0ab6ceb1e9, which a `gc --auto` (started by my push-sync fetch at 14:33) had just written; fsck says "pack
checksum mismatch" + "index CRC mismatch": the bytes changed on disk AFTER the pack was written (one hard link,
so not a --local clone copy; 2 bytes differ in the inflated blob). Same pattern as 0a54908a9b (11:2x-11:59) and
12-14's. Repaired as at 13:45: good loose copy, `git repack -a --keep-unreachable` -> pack-795effc9fa (verify-pack
rc 0), old pack moved to _refs/tmp/packfix/quarantine4; rev-list --objects --all rc 0. The cause is open: some
process rewrites files under .git/objects in place, or the disk/WSL layer does. Details: plans/integration.md.
Also: slash MP8's /worktree REASONS row (landing in batch 22) is UNDECIDED and waits for you (plans/slash.md 11:10).

## From proofs (2026-12-19 15:54 UTC): three packages cannot reach "three clean shuffled runs" on this host as is
Shuffled single-process runs (per-file shuffle since 11:50, no env leak since 12:25) are clean for cron, kanban,
model, slash, store (seed 1 at 7daa3ad918). Three packages fail in every run for reasons that are not order:
- **core** (owner core-v1): tests/property/test_core_redact.py::test_cost_is_linear_on_repetitions, 1-3 units per
  run at load 50+ (wall-clock ratio of a 4x input against < 6; every unit measured linear). Needs a measure that a
  loaded host cannot push past the bound (core-v1.md "From proofs" 11:55).
- **services** (owner services-setup): tests/differential/test_services_setup_vs_main.py, 3-4 cases: ours counts
  9/11 tool categories, main 8/11, because every worktree venv is synced with --all-extras (mkwt.sh) and has
  faster_whisper, main's environment does not. The comparison needs the same optional packages on both sides (or
  to mask that row). Also test_services_update_bridge timed out in `unshare` (host I/O, below).
- **plugins** (owner plugins-v1): tests/differential/test_plugins_bubblewrap_vs_main.py, 5-18 cases: the bwrap probe
  (`bwrap --unshare-user --ro-bind / / true`, 0.01 s idle) passes its 5 s timeout while other processes sit in D
  state on the ext4 journal (jbd2_log_wait_commit, up to 25 min seen at 14:00). Host I/O. Seed 1 also left three
  daemon threads named `hermes-plugin:…:hangs` (the plugin loader's thread for a plugin whose import hangs, which a
  test provokes on purpose): by design, bounded per plugin; noted, not a leak.
