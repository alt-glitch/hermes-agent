# Plan: users (W7: an existing user's first upgrade; store and sessions behaviours that protect their data)

Worker `users`. Worktree `/home/dev/workspaces/_refs/wt2/users`, branch `rw/users` (from `rewrite/first-principles`
000d923813), wrapper `/home/dev/workspaces/_refs/wt2/users.sh`. Scratch `/home/dev/workspaces/_refs/tmp/users/`.
Standing brief `briefs/WORKER-v1.md`; spec `SPEC-v1.md` W7. Audits: `tmp/audit-1213/{agent_store,ship_quality,critic}.md`.

## Merge points
(none yet)

## Checklist (from the kickoff, 2026-12-13)

1. [ ] Upgrade from `main`, proven on the integrated revision.
   - [x] bridge tests run in the suite (`shards.py --main` finds `_refs/bridge`); fixture by
         `scripts/compat/bridge_fixture.py` (main's own install.sh). 91ef92089c. 6/6 via shards.py.
   - [ ] a real `main` install updated to the rewrite and back, on scratch copies of the three homes (counts only)
         (probe `_refs/tmp/users/scripts/back.py`; offline "back" fails: main's pm re-downloads its tools; back
         step now run with network)
   - [x] `main` opens, lists, searches, resumes and continues a home the rewrite wrote (delegation, compaction,
         cron run): `test_store_home_in_main.py` a098973c05
2. [~] Start-up self-repair as `main` has it. Done: state.db repair when a writer meets damage (`heal_on_open`,
       0c7528f341); session rescue (rows diverted to `sessions/<id>.jsonl` when state.db is replaced under a live
       session, d3ee2f9775). Interrupted crossing: `hermes_bootstrap.py` (bridge test). Open: gateway startup
       watchdog (main `hermes_startup_watchdog.py`); main's `_early_recovery` is its git-pull/zip-swap update
       recovery, which the rewrite's pm generations replace (the old generation stays runnable). (`hermes_startup_watchdog`, `session_rescue`, `_early_recovery` and
       their fix history): a crash or half-written state on first launch of the rewrite is repaired, not fatal.
3. [~] The 12 `hermes sessions` maintenance verbs (done: repair 0c7528f341, set-journal-mode 83c7e5c06f), each against `main` on generated damaged homes: repair, recover,
       discard, adopt, browse (tty), repair-routing, repair-profiles, repair-prompts, refresh-prompts,
       optimize-storage, set-journal-mode, retitle-skills. Also `profile install|update|info`.
4. [x] Read commands never write into the home: kanban 84279b1a30, config good copy and --version stamps
       2fcdb0bb08; a cron job's session refuses a typed message 73053ea1a9. Read battery with main on the 3 homes:
       480/480 pass, 380 same as main; the only writes left that main does not make are the config-upgrade `.bak`
       copies (REASONS; main makes the same with its own stamps).
5. [x] Redaction: differential corpus 012ca5ce4c (`test_core_redact_vs_main.py`, 8 modes, ~2,000 texts; found and
       fixed the word-slug vendor-token excuse). Original item: differential corpus, `main`'s 20 redaction modules vs the rewrite; the rewrite never reveals what
       `main` hides.
6. [x] Replay guards (2138d4ccc0; harness `_refs/tmp/users/scripts/replay.py`, cases and runs in
       `_refs/tmp/users/replay/`, every case green before, RED mutated, restored). Refreshed: 9a4c2892b6,
       033c9f1baa, 42157079fe. Kanban: 8bca5c1a4d, 64cedef5fa, ade5981429, fc3582b1fd, 017661650c. Profiles:
       bbf1221567, bf40bb771a, 332d83b143, 427b87092c, a11f857e3f. Plus the redaction slug class (this session's
       fix) caught by the redaction differential.
- [x] Notes left in `slash.md` and `terminal-v1.md` ("From users").

## Intent notes (from `main`'s code and history)
- Bridge: `main`'s `hermes update` runs the new tree's `hermes_cli/update_completion.py`; the rewrite's bridge
  installs itself with pm and falls back to `main` on failure (services plan, slice U). The fixture is now
  built by `main`'s own `scripts/install.sh` (`scripts/compat/bridge_fixture.py`), at `_refs/bridge`.
- Good copy (de2d6a1b93): a fresh process recovers the last good config.yaml instead of running on defaults
  (approvals.deny lost: #102945). `main` keeps one from every load, a read included.
- Kanban `list` (main `recompute_ready` before listing): main PERSISTS the settle (checked: child todo -> ready
  in the db after `main`'s `kanban list`; `show` then says ready). Other reads (stats, show, runs, context,
  assignees, boards list, diagnostics) write nothing in `main` beyond the additive migration on connect.
- Worker context (`kanban_db_context.py`): header, attachments, prior attempts (10, `### Attempt N`), parent
  handoffs with ages, role history (`## Recent work by @x`, 5), comment thread framed "comment from worker
  `x` at ..." (#22452, a security framing). The rewrite's brief had a different shape: fixed to main's.

## Log
- 2026-12-13: worktree created at 000d923813. Read brief, spec, audits, core.md, compat.md.
- 91ef92089c bridge in the suite: `main_install.py` (per-test install + upstream copies mounted in a private
  namespace; host uv/pnpm caches as the network), `scripts/compat/bridge_fixture.py` (fixture by main's own
  installer, built at `_refs/bridge`). Via `shards.py --main ... --jobs 1`: 6 passed in 355 s (5 bridge + gateway
  crossing). Found and fixed on the way: the failed-install case blamed the bridge for `main`'s own
  `spawn-ledger.json` write. The services lead's sandbox `_refs/tmp/services/bridge` (6.6 GB) is no longer used
  by these tests (not deleted: not mine).
- Read battery on a home-b copy (rewrite only, before fixes): created `.env.bak`/`config.yaml.bak` (config
  upgrade, REASONS), `backups/config/config.yaml.good.*` (config show), `backups/kanban/kanban.db.before-upgrade.*`
  + kanban.db modified (kanban list/stats), `installs/<id>/version-stamp.json` + `source-checks/<id>.json`
  (--version); `auth.json` modified (redaction artifact, main the same). state.db untouched (store already
  reads older schemas through a private upgraded copy).
- Kanban reads: `snapshot_board` (private in-memory copy, upgraded when older; integrity checked on the copy,
  quarantine only when damaged), `look=True` verbs in the command table take no boards lock; `kanban list`
  settles the copy and repeats the settle on the real board only when something moved (main persists it).
  New differential `test_services_kanban_reads_vs_main.py` (boards k02, k12, head built by those commits'
  code). It found two parity bugs, fixed: `stats --json` key order (main's GROUP BY order) and the worker
  context (`kanban context`, and the prompt a dispatched worker gets) in main's shape.
- 2026-12-13 later: `sessions repair` (store/repair.py + CLI + auto-repair on writable open). Differential
  `test_cli_sessions_repair_vs_main.py` 10/10 (healthy, missing, dup schema, FTS rejects writes, index lost entries,
  damaged table page -> recover hint, v34 drift; writer meets damage). Found in test: a test's own
  `with sqlite3.connect()` leaves the connection open (holder scan refuses): every new test uses `closing`.
- Found, not mine (to report): `hermes cron run <id>` without a gateway refuses here; `main` runs the job from the
  command line to completion (`hermes_cli/cron.py _job_action`). `hermes doctor` exits 69 (a NotBuilt branch) on
  a main install crossed to the rewrite. Kanban worker: main raises the worker's TERMINAL_TIMEOUT to
  max_runtime-30 (`kanban_db_dispatch._worker_terminal_timeout_env`); here not, and the brief omits that line.

## From cli (2026-12-13 13:30 UTC)
Worker `cli` (`plans/cli-v1.md`, W2) takes the NotBuilt branches outside your verbs: `profile/__init__.py`,
`profile/manage.py`, `profile/create.py`, `profile/names.py`, `profile/identity.py` (gateway running, service,
live backends, unusual profile.yaml), `sessions export` md/qmd/html/trace/--only/--redact, `sessions/retention.py`,
and `hermes doctor` exiting 69 on a crossed main install (your finding). Yours stay: the 12 maintenance verbs,
`sessions browse`/`delete` branches, `profile install|update|info`. Write here if you already hold any of mine.

## From the overall lead (2026-12-13 14:10 UTC): rule for everything left out of v1.0
The operator: "for anything and everything that I am saying that I don't care about and you don't need to implement,
make sure that the proper structures around it are still there and that things fail and degrade gracefully." For each
out-of-scope item that touches your area (list: SPEC-v1.md section 6), keep its typed seam (plugin kind, provider row,
platform slot, runtime interface, command row, config key), give the user one plain message saying it is not available
in this version and what happens instead, never a crash, hang, silent loss or silent behaviour change, leave its stored
data untouched, and prove it with one test. Also added to briefs/WORKER-v1.md.
