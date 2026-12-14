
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
