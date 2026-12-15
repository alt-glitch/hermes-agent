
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
