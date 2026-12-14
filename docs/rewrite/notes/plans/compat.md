# Plan: compat (the rewrite on real homes)

Lead id `compat`. Worktree `/home/dev/workspaces/_refs/wt2/compat`, branch `rw/compat`, wrapper
`/home/dev/workspaces/_refs/wt2/compat.sh`. Scratch `/home/dev/workspaces/_refs/tmp/compat/` (every home copy,
output, diff and report lives there and nowhere else). A fresh agent resumes from this file plus `git log rw/compat`.

Rules from the operator (absolute): the fixtures under `_refs/hermes-homes/` are read-only and private. Nothing
from them enters the repository or this plan: no file, excerpt, profile name, session text or config value. Only
counts, command names, config key names, schema shapes and first error lines with paths and names removed. A
failure that needs a test gets a synthetic home of the same shape.

Merge points (commit ids on `rw/compat` the overall lead may merge): **round 2, item 2 (config upgrade) and item 6
(gateway on real homes), and item 3/4 measured: 3f5a880b7f** (main merged at 65359fdc64; home-b+home-a re-run there (r2c): read 128/128, same 98, config 32/32, profiles 11/11, as r2b or better; read 435/435, same-as-main 329; config show/dump/
upgraded file identical to `main` on all 33 generations; turns 14/14 on each profile's own provider; insights
merged; sharded suite at 3f5a880b7f: 52 failed, 49 of them fail the same on a pristine main 65359fdc64 (46 are "writes nothing" tests meeting the kernel's new `backups/config/config.yaml.good.<ts>`, told to core), the other 3 are flakes/random draws: gateway_session property, tools ts05, and test_compat_mcp json hitting the same last-good copy).
Round 1: 1dcb2cd709 (read battery 323 of 435, from 149),
then **10100d91c3** (same count; adds the prompt-side fixes cb0ac17a6a, 10100d91c3; turn contracts 36 of 36). Suites
touched green at both, but two `test_cli_slash_registry.py` properties that fail at the base (host.home None in
`slash/dispatch.py` `_plugin_command`; no file of mine).

## Status table

### Round 2 table (pass / same-as-`main` after named normalizations; harness `--recompare` re-applies them)

Baseline r2base = a0db6b849f (merged main at round start) on a pristine worktree, offline, `main` side by side.
Batteries: read (29 display commands x 15 profile homes), profiles (show/use/sticky), config (each of the 33
`config.yaml*` generations: `config check`, `config show`, `dump`, plus the upgraded file as data), turn (one `-z`
with `state.db` in place), sessions (export, resume as stored, resume/continue/search/compaction on the fake model).

| Battery | Home | r2base pass | r2base same | r2b pass | r2b same |
|---|---|---|---|---|---|
| read (29 cmds) | mac | 81/87 | 56 | 87/87 | 63 |
| read (29 cmds) | home-b | 27/29 | 19 | 29/29 | 22 |
| read (29 cmds) | home-c | 297/319 | 133 | 319/319 | 244 |
| read (29 cmds) | all | 405/435 | 208 | **435/435** | **329** |
| read (+3 insights forms) | all | - | - | 45/45 | 45 |
| profiles | all | 50/50 | 31 | 50/50 | 50 |
| config | all | 132/132 | 34 | 132/132 | 99 (`config show`, `dump` and the upgraded file: 33+15 of 33+15 each; the 33 left are `config check`'s old-plugin rows) |
| turn | all | 14/14 (db in place, provider overridden) | 1 | 14/14 (db in place, own provider: `--keep-plugin-provider`) | 6 |
| sessions | all | not run | | 23/24 (r2s2: 4 profiles, the largest histories, a person's own chats) | 1 export identical; session_search hit counts equal on 3 of 3 profiles that serve it |

r2b = a27eef6c27 on the snapshot `basewt`, offline, `main` side by side, all batteries (`_refs/tmp/compat/r2b/`,
`r2b.txt`). r2b's sessions numbers are void (harness ran them after the turn battery, whose one-shot sessions
became "the most recent": fixed 152644ce42, re-run as r2s).

r2base failures: `insights` 14, `kanban stats` 14 (unbuilt), `sessions list` + `--limit 5` on one profile ("over
previews of /skill invocations", unbuilt form). Named so far: `main-stale-update-banner` (main's own updater marker,
every home-c command), `upgrade-notice` (the rewrite's one line on upgrading config.yaml / state.db), `install-path`.

Harness: `python3 scripts/compat/homes.py` (read battery: 29 display commands for the root and every named
profile). Runner with `main` comparison, offline: `_refs/tmp/compat/run.sh OUTDIR [--home H] [--only CMD]`.

| Home | Profiles | Before (c0f1802b35) | Now |
|---|---:|---|---|
| mac | 3 | ok 30, unbuilt 51, exit 6 (30 of 87) | ok 63, unbuilt 24 (63 of 87) |
| home-b | 1 | ok 11, unbuilt 17, exit 1 (11 of 29) | ok 21, unbuilt 8 (21 of 29) |
| home-c | 11 | ok 108, unbuilt 175, exit 36 (108 of 319) | ok 239, unbuilt 80 (239 of 319) |
| total | 15 | 149 of 435 | 323 of 435 (cmp2, at 1dcb2cd709); the 112 left are cron 28, kanban 28, sessions 42, insights 14 |

Other batteries (cmp2, same run): profiles (show/use/sticky) 50 of 50; config generations (`config check`/`show`
on every `config.yaml*`, v26..v57) 66 of 66; one-shot turn with `state.db` set aside 14 of 14 (without setting it
aside 0 of 14: F1). Same-as-`main` after normalizing: read 81 of 435 (the rest: `main`'s stale-update banner on every
home-c command, install facts, old-plugin rows, recorded intended differences).

Failures, by cause:

| # | Failure (count) | Cause | Owner | Status |
|---|---|---|---|---|
| F1 | `sessions list`/`stats` refuse (42) | every real `state.db` is schema 34, the store opens 36 only | core | waiting for core's merge point |
| F2 | read commands change the home | see "Read commands that write" | various | investigating |
| F3a | `profile list` refused (9) | another root's host-gateway record counted as owner; shared bot + old plugins | cli | fixed 226b52455b |
| F3b | `status` refused (14) | stand-in provider reader (pool, `providers:`, borrowed Claude Code login, several keys), Web row, non-Telegram platforms | cli + model (`borrowed`) | fixed 9e46f39db6 |
| F3c | `dump` refused (14) | auth-pool rows, `fallback_providers` support projection | cli | fixed 9e46f39db6 |
| F3d | `tools list` refused (14) | never wired to `hermes.tools.toolsets.list_text` | cli | fixed d438284c90 |
| F3e | `config check` refused (10) | saved `platform_toolsets` (9), `plugins.disabled: platforms/*` (1) | cli + tools (`saved_warnings`) | fixed d438284c90 |
| F3f | `doctor` refused (15) | stored sign-ins, browser path, mcp_servers, named providers, docker backend, ... | cli (compat-b) | fixed, merged 1a5e1327dc |
| F4a | `mcp list`, `memory status`, `webhook list`, `skills check` unbuilt (56) | whole commands | cli (compat-a) | built, merged 3504332e24; `memory status` refuses an external memory provider (1 profile) |
| F4b | `cron list`/`status` (28) | cron package | cron lead | waiting |
| F4c | `kanban list`/`stats` (28) | kanban store | core + services | waiting |
| F4d | `insights` (14) | reads `state.db` v34 | services (after F1) | waiting |
| F5 | `auth status` (14), `logs` (6), empty profile dir (29) | harness expectations wrong: `main` exits 2 without a provider, 1 without `agent.log`, and refuses an identity-less profile dir too | harness | fixed d334c02cb2 |
| F6 | `gateway status` silent about a stale `gateway_state.json`; took the gateway lease to look (wrote `gateway.lock`) | gateway | gateway | fixed 0cb6ab34fe |
| F7 | turn: `config set model.provider` refused over a block with its own `base_url` (5 profiles) | cli route guard missing | cli | fixed 1dcb2cd709 |
| F8 | turn: provider from an unloaded old-contract plugin (9 profiles) said only "not served" | plugins API 1 | plugins (port), compat (message 60bebdd092) | message fixed; port open |
| F9 | prompt: `fallback_for_toolsets: [web]` skill listed while web is served | agent passed tool names as toolsets | agent | fixed cb0ac17a6a |
| F10 | prompt/skills list: a hand-written skill with an unquoted `: ` dropped, error on one-shot stderr | strict YAML frontmatter | tools | fixed 10100d91c3 |
| F11 | prompt: kanban tools and skills absent (5 profiles enable kanban); old plugins' skills, prompt sections, memory provider block absent | kanban not built; old plugins not loaded | services+core; plugins | open (intended for plugins) |

## Progress log (newest last)

- 2026-12-11: started at c0f1802b35. Baseline run reproduced 149 of 435. Harness gained `--main` (compare with
  `main` on a second copy, normalized), `--offline` (`unshare -rn`), batteries `config` (every `config.yaml*`
  generation) and `turn` (one-shot against the fake provider). First finding: `main` itself writes on display
  commands (`--version` creates `source-checks/<id>.json` and `installs/<id>/version-stamp.json`; its startup
  migrates `config.yaml` with backups and prunes `runtime/provider-plugins`).
- First compare run (cmp0, all homes, offline, `main` on its own copies): 150 of 435; same-as-main 59 of 435. `main`
  itself writes on display commands: it migrates `config.yaml` (with `.bak` + `backups/config/`), prunes
  `runtime/provider-plugins` (1152-4007 files), rewrites `provider_models_cache.json`, writes `agent.log`.
- `auth.json` rewrite (F2) is `auth list`, and `main` does the same: the pool row's `secret_fingerprint` no longer
  matches the redacted `.env` key, so both re-sync the row (fingerprint + `updated_at`). A second run changes
  nothing; on an unredacted home neither writes. Redaction artifact, not a defect. (Only byte difference: the
  rewrite ends the file with a newline, `main` does not.)
- F5 settled against `main`: `auth status` with no provider is a usage error in `main` too (exit 2); `logs` exits 1
  in `main` on a profile with no `agent.log` (it never shows because `main` writes `agent.log` on every command);
  an identity-less profile directory is refused by `-p` in `main` too. Harness expectations corrected (d334c02cb2).
- 226b52455b: `profile list` refused on 9 profiles: (a) the machine-wide host-gateway record of another root's
  gateway (a test home's) counted as a possible owner; `main` ignores another root's record (304cf75bbd);
  (b) shared bot token + `plugins/` refused because `main` loads plugins for `credential_exclusive`; old-contract
  plugins do not load here and API 1 declares no platforms.
- Read-only writes settled (F2): `auth.json` by `auth list` = redaction artifact, `main` the same; `skills/.hub` by
  `skills list` = `main` intends it (333e4abe30, #703: doctor tells users to run `skills list` to initialize the
  hub); `source-checks/`, `installs/<id>/version-stamp.json` = `main` writes them on `--version` too. Found one
  more: `gateway status` created/rewrote `gateway.lock` (fixed 0cb6ab34fe). Harness now prints what only the
  rewrite touched.
- Config generations: the kernel ladder runs on all 40 `config.yaml*` files of the three homes (v26..v57) in memory,
  no error (script `_refs/tmp/compat/scripts/cfg_ladder.py`). 10 of 14 live configs are v56; `main` migrates them at
  start, this build reads them unmigrated (note in core.md).
- Helpers started (worktrees from rw/compat): compat-a builds `mcp list`, `memory status`, `webhook list`,
  `skills check`; compat-b builds the doctor branches real homes reach. I take status, dump, tools list, config check.
- cmp1 (mid-merge, rough): 313 of 435. Remaining: cron 28, kanban 28, sessions 42, insights 14 (all waiting on
  other leads), doctor 9 (fixed by compat-b, merged after cmp1 started), memory status 1 (fixed 007899de14).
- Helpers done and merged: compat-a (mcp list 597c1e113d, webhook list 006b272227, memory status 39180073b4,
  skills check 94a7f0be70), compat-b (doctor: dffdc879ca e6aa4f9828 d474b5cb67 83cc2130be 6ae7907e33 687f7852c2
  a4224d11f1 cb4acd0160 d56cb6baee 032c89bfc4 976dd947a3; doctor memory on the largest home 630 MB -> 50 MB).
- Turn battery (2236c51783): runs each side in a loopback-only network namespace with the fake provider inside;
  a synthetic home's first request is byte for byte `main`'s. On real homes the rewrite's `-z` dies with a
  SchemaMismatch traceback on every profile (state.db v34, F1); `--set-aside-state-db` meets the prompt assembly
  without the store meanwhile.
- AppleDouble: `main`'s `pairing list` crashes (UnicodeDecodeError) on a `._<platform>-pending.json` beside the
  real file in the home-a home; the rewrite skips dot files there. Plugin discovery skips `._*` too.
- Suites touched (cli, compat, model inventory, tools toolsets, gateway, plugins e2e): green except two
  `test_cli_slash_registry.py` properties that fail at the base too (`slash/dispatch.py` `_plugin_command` with a
  host whose `home` is None; no file of mine).
- turn1 (real homes, rewrite side): 0 of 14 turns; 9 die on `state.db` v34 with a traceback (F1), 5 on
  `config set model.provider` refusing over a block with its own base_url (the harness points the model at the fake
  provider with the hermes under test's own `config set`). `main` answered all 14. Fixed the second (1dcb2cd709,
  main's route guard; stdout equal to main's on five shapes). F1 checked against core's head 30f9a91de2 on a copy:
  `sessions list` upgrades 34->35 and lists, so F1 closes with core's merge.
- 60bebdd092: a turn whose `model.provider` is an unloaded old-contract plugin says so (one line, not "not served").
- 007899de14: `memory status` states an external provider instead of refusing.
- cron's head (c8b9ca5737/5f16722939, after its merge point) runs `cron list` and `cron status` on a home-b copy: exit 0, no refusal. Lands with cron's next merge point.
- Final run at 10100d91c3 (rewrite only, offline, `_refs/tmp/compat/final/`): read 323 of 435, profiles 50 of 50,
  config generations 66 of 66, turns 14 of 14 with `state.db` set aside. Scratch copies deleted (54 MB of outputs
  and diffs kept under `_refs/tmp/compat/`).
- Next for whoever continues: merge rewrite/first-principles once core's state.db upgrade (rw/core 30f9a91de2 opens
  v34 on these homes: checked on a copy) and cron's list/status land, rerun `run.sh` with
  `--battery read,profiles,config,turn` (no `--set-aside-state-db`), then compare the turn request bodies again.

## Round 2 (2026-12-11, from a0db6b849f)

Items: (1) re-measure every battery on merged main; (2) config upgrade on start; (3) turns, resume, --continue,
search, export, compaction on every profile; (4) classify every difference from `main`; (5) insights, gateway
plugins.disabled/webhook default, flow-style delete, SchemaMismatch, retired-WAL; (6) gateway run on a real home.

- r2 start: merged rewrite/first-principles (a0db6b849f, fast-forward). Baseline run `run.sh r2base --battery
  read,profiles,config,turn` (with `main`, offline) started.
- f5fc62475c: config upgrade on start (kernel `core/config/upgrade.py`, CLI `cli/_config_upgrade.py`, hook in
  `entry.run`); harness config battery now removes main's boot record per generation, adds `dump` and compares the
  upgraded files as data. The first baseline run was contaminated by this edit (editable venv): baseline re-run on a
  pristine worktree of a0db6b849f (`_refs/tmp/compat/basewt`, wrapper `_refs/tmp/compat/base.sh`, runner `run2.sh`
  with `HERMES_UNDER_TEST`). Helpers: compat-c (lever `scripts/compat/main_config_fixtures.py` + differential
  `tests/differential/test_config_upgrade_vs_main.py`), compat-d (gateway run on real home copies + plugins.disabled
  platforms/<name> + webhook enabled default). Worktrees `_refs/wt2/compat-{c,d}` from rw/compat f5fc62475c.
- r2base measured (table above). Fixes since: 2aa6e9ce21 flow-mapping delete keeps flow style (property);
  16e73c30cb SchemaMismatch is one line + exit 1 (e2e); 91241dc8b0 retired-WAL capture untouched (e2e; main creates
  `state.db.retired-wal-<utc>-<pid>/` in d616424571, backups leave it out whole 64fe13a647; home-c has 2);
  5f7099d496 `kanban stats` (4/4 same as main); c19676040d resumed line carries the title; compat-c merged
  (1fd6952a1d: lever `scripts/compat/main_config_fixtures.py`, `tests/differential/test_config_upgrade_vs_main.py`
  184 homes v12..v57 identical, two fixes: empty default sections dropped as main's save does, unstamped file with
  AGENT_BROWSER_* upgraded); 7ff84f4947 dropped 3 stale REASONS rows; store: `/skill` first rows listed as typed
  (was a refusal on one real profile). Sessions battery built (ef3c9a4290, ff6d3aafdd): findings S1-S4 written to
  `plans/agent.md` ("From compat (round 2)"). Helpers: compat-d (gateway) running; compat-e (insights) running.
- Full run r2a (all batteries incl. sessions) running on a snapshot worktree at ff6d3aafdd (`run3.sh`); the snapshot
  keeps measurements clean while this worktree changes.
- Resumed after the 5-hour usage stop (12:00 UTC). The wip commit was the status platform label fix: committed
  ae7f94724b with a differential case (webhook by id, Telegram by label; fails before, passes after), plus
  2c29e232bc (REASONS AppleDouble row), 6daa259a6f (harness: doctor install sections named). compat-e was the
  insights helper (all its work in a wip commit): reviewed, lint fixed, 12 tests green with `main`, committed
  dbfbc60f07 and merged 5838638aea (on the homes: 60 of 60 same as `main` on four forms, its run2). compat-d: its
  three commits (main's `enabled` rule, `plugins.disabled: platforms/<name>`, webhook routes read before the start
  line) merged at efd7e513da; its wip (each platform's error in `gateway_state.json`, `retrying` state) touches the
  supervisor and host the gateway lead reworked: kept as a draft patch for that lead
  (`_refs/tmp/compat/d/platform-health-draft.patch`, unverified), not merged. Merged rewrite/first-principles
  60e8fa128e (homes.py: plugins' `--keep-plugin-provider` folded into `run_turn`). Next: sharded suite, then r2b.
- a12e89d0c1: r2a had crashed in the config battery on home-c (a generation listed after the upgrade wrote a
  `.bak-<utc>` on one side only); generations are now listed before any command. fd923aea24: the upgrade moved to
  `hermes.services.config_upgrade` (`on_start(home, environ, quiet=)`) so the gateway can upgrade each profile it
  serves (handed to the gateway lead in `plans/gateway.md`; seam confirmed by core).
- Sharded suite at fd923aea24 (`_refs/tmp/compat/shards.txt`, machine shared with three other sharded runs): 29
  failed; rerun alone 18; of those 12 fail the same on a pristine main worktree (`_refs/tmp/compat/mainwt`,
  `failed2-main.txt`: slash differentials x3, acp cancel, cli_entry x2, type ratchet, line picture, slash registry
  x2, cli_table completion, approval linearity). Mine, fixed a27eef6c27: three compat tests expecting the pre-upgrade
  behaviour. Left: `test_tools_skill_manage.py` ts05 (hypothesis found an overlapping-match example; tools' package,
  random draw, passes on main by luck of the draw); compaction `sampled-input` passes alone (load flake).
- Item 6 (c7db2b6722, `scripts/compat/gateway_home.py`, outputs `_refs/tmp/compat/g6/`): `hermes gateway run` on a
  copy of each home, offline, loopback added, model on the fake provider. All three: started in 2.1-3.1 s with the
  home's own platforms failing for no network (Telegram getMe gaierror, Discord unreachable; backoff 1, 2, 4 s, CPU
  0.2-0.6%: no hot loop), the loopback message answered in 1.2-3.3 s, `gateway status` exit 0 while running, SIGTERM
  exit 1 (`main` 1 too: an unasked-for signal), stopped in 0.21-0.57 s (`main` 2.5-3.1 s), no process left. Due cron
  jobs of the real homes fire at start, as on `main` (home-a: the same 102 old outputs pruned on both). Every served
  profile's `state.db` upgraded 34 -> 35 with its copy. Files only the rewrite leaves: `gateway/ledger.db`,
  `rpc/endpoint.json`, `rpc/busy/<id>` + `.lease`/`.lock`, `state/turns/<id>.lease`, lock sidecars
  (`gateway.lock.lease`, `config.yaml.lock`, `state.db.upgrade.lock`); `main`-only writes are its own install's
  (`runtime/provider-plugins` prune, telemetry, `auth.json` re-sync, `channel_directory.json`). Not exercised:
  pairing (loopback allows all) and a real chat's stored route (loopback ids are new chats). The platform-health
  lines in `gateway status` are the gateway lead's (draft patch handed over).
- r2b done (table at the top). Every read/config/turn difference classified (rows below): read 106 differing runs
  = old-plugin-contributions, webapp-not-served, status-providers, auth-list-cooldowns, tools-availability,
  kanban-toolset-absent, log-lines, orphan-alias-order (REASONS 79704c0743), pairing-appledouble,
  db-size-after-upgrade; config: all 33 `config check` differences are old plugins' env rows and one plugin
  toolset warning; turn 8 differing = kanban tools/skills absent, old-plugin sections/tools, S5 `skills.auto_load`
  (new, agent), and `main`'s own one-shot losing to its host gateway on 2 profiles.
- r2s (sessions battery alone, 152644ce42): 28 of 30; `--continue` exit 1 on 2 profiles on both sides (no CLI
  session: same as main). Most "recent" sessions were scheduled jobs' (S6 for agent: `main` refuses a message into a
  cron job's session); `main`'s `sessions export` crashed (`KeyError: 'project_id'`) on 3 of 5 recent sessions, the
  rewrite exported them. Harness now resumes a person's own chats (28df19ecb6); r2s2 running.
- r2s2 (28df19ecb6 harness, `_refs/tmp/compat/r2s2/`): 23 of 24 (the one: `--continue` on a profile with no CLI
  session, `main` exits 1 the same). As stored: `main` refuses every resume (recorded folder gone: S2), this build
  warns and runs. Relocated to the fake model: this build sends the stored session whole (884 rows on home-b) where
  `main` compacts first (141-row summary request, then 28 rows: S4) and `main` rebuilds the system prompt for the
  new model where this build reuses the stored one (S1 family); `session_search` returned the same hit counts on 3 of
  3 profiles serving it (one profile serves no session_search on either side); `sessions export` identical where
  `main` does not crash. Recomputed with model-metadata probes left out (172d67026e,
  `_refs/tmp/compat/scripts/rebodies.py`): still different everywhere for S1/S4. Item 3 rests with agent (S1, S4,
  S5, S6 written; S2, S3 to decide).
- Merged rewrite/first-principles again (3f5a880b7f: services r2, model, kernel r3; conflicts in services and kanban
  docstrings/`__all__` (kept `kanban stats`), store imports; my `store/_skill_turns.py` renamed `skill_turns.py` per
  the module-name rule). Sharded suite on it: `_refs/tmp/compat/shards2.txt`, compared with main in `failed3-main.txt` (merge point line).
- r2b started on the snapshot `_refs/tmp/compat/basewt` at a27eef6c27: `run3.sh r2b --battery
  read,profiles,config,turn,sessions --keep-plugin-provider` (output `_refs/tmp/compat/r2b.txt`).

### Item 2: what an upgrading user's config.yaml gets (the argument)

Restated: 10 of 14 live profiles are at v56 and 40 `config.yaml*` files span v26..v57. `main` migrates the active
profile's file on its first start after an update (boot maintenance, once per installed revision) and every
sibling profile's in `hermes update`; it copies `config.yaml` and `.env` to `<name>.bak-<UTC>` first and writes the
whole file. Must never: lose a user's key or comment, leave a file `main` cannot read, run a step twice with a
different result, stop a command because the upgrade failed.

Options weighed: (a) migrate in memory on every read, never write; (b) write on start, as `main`. Chosen (b): `main`
reading the file afterwards is satisfied by stamping `main`'s own number for the same document (`main` runs
nothing on it), so the in-memory design buys nothing for the way back, and costs a ladder run on every read by
every package (gateway, rpc, desktop through the CLI) plus two sources of truth (file vs effective tree) for
`config set`, `config edit` and the desktop's settings. The stores lead's model is followed: a backup first, steps
idempotent and the write last (interrupted = nothing changed, the next start redoes it), a way back (the backups,
and `main` reads the result), one line telling the user. Difference from `main` kept: the write edits only what
differs (comments and layout stay), REASONS row "config.yaml from an older main".

Who runs it: every CLI start for the active profile (`entry.run` -> `hermes.services.config_upgrade.on_start`),
and (handed to the gateway lead) the gateway for each profile it serves. Judge: the lever
`scripts/compat/main_config_fixtures.py` (a home at each of `main`'s versions 12..57, written by that version's own
code) and `tests/differential/test_config_upgrade_vs_main.py` (184 homes: main's first start and ours leave the same
tree); on the real homes the config battery (`config check`/`config show`/`dump` per generation plus the upgraded
files compared as data).

### Differences from `main` on the real homes, by name (item 4; counts per run in the table above)

Class: M = `main` talking about its own install (normalized out by a NAMED row in `homes.py`), I = intended and
recorded in `contracts/intended/REASONS.md`, R = real (fixed, or written in the owning lead's plan).

| Name | Commands | Class | Owner / where written | State |
|---|---|---|---|---|
| main-stale-update-banner | every home-c command | M | NAMED | normalized |
| install-path, doctor-install-sections | config show, doctor | M | NAMED | normalized |
| upgrade-notice | first command per profile | I | REASONS (config.yaml / state.db rows) | normalized |
| age-seconds | kanban stats | M (clock) | NAMED | normalized |
| webapp-not-served | status, doctor (10 home-c profiles) | I | REASONS rows 60, 68 (operator dropped the dashboard) | |
| pairing-appledouble | pairing list (mac) | I | REASONS (main crashes, rewrite lists) | |
| db-size-after-upgrade | sessions stats (4) | I | REASONS `db/state.db.sql` overlay (bigger file) | |
| log-lines-are-the-implementations | logs (14) | I-candidate | main logs its own plugin discovery on every command; this build writes no agent.log for display commands, so `logs` on a profile without one says "not found" | cli (rw/cli-v1b ca28fdbd1d..7876b9e5c3): every command logs records to agent.log/errors.log, but a file is made by its first record (REASONS row), so `logs` on a display-only profile still says not found where main shows its own boot INFO line: decide (lead) |
| old-plugin-contributions | -z prompt (plugin context, plugin skills, plugin tools in tool_search, delegate_task `option`, honcho tools), tools list, plugins list, status Provider label (port's name vs plugin's), doctor (mobile_device, aux), memory status (honcho), config check (old plugins' env rows, `mobile_device` toolset warning: all 48 `config check` differences) | R | plugins (r2 merged: ports cover the providers; the rest is their list of not-done) | rechecked r2b |
| tools-availability | doctor Tool Availability (video, video_gen, x_search, image_gen, discord/discord_admin, a2a, kanban), tool_search deferred set | R | tools (r2 running) | written in `plans/tools.md` |
| kanban-toolset-absent | skills list (kanban-orchestrator, kanban-worker, sdlc-review hidden: `requires_toolsets: [kanban]`) | R | services/tools (F11) | written in `plans/tools.md` |
| status-providers | status `Providers:` order and membership | R | model (r3 running) + cli | written in `plans/model.md` |
| auth-list-cooldowns | auth list: `exhausted (Nm Ns left)` not shown; copilot/morph rows listed that main hides | R | model (r3 running) | written in `plans/model.md` |
| gateway-status-platform-health | gateway status: main lists each platform's recorded error from gateway_state.json | R | gateway (r4 running) | draft patch from compat-d handed over in `plans/gateway.md` |
| status-platform-label | status `Platforms:` `Webhook` vs main's `webhook` | R | compat | fixed ae7f94724b |
| orphan-alias-order | doctor Profiles (13 home-c) | I | REASONS row (name order vs `main`'s directory order) | recorded |
| skills-auto-load (S5) | -z prompt (1 profile) | R | agent (`plans/agent.md` S5) | written |
| main-host-gateway-race | -z on 2 profiles (`main` exit 1: its one-shot's gateway meets the previous profile's) | M (harness) | harness | named here |
| main-export-keyerror | sessions export (3 of 4 profiles) | I | REASONS 0db83f3104 (`main` raises `KeyError: 'project_id'`; this build exports) | recorded |
| cron-session-read-only (S6) | chat --resume of a scheduled job's session | R/decide | agent (`plans/agent.md` S6) | written |
| main-model-probes | every sessions case (`main` asks `/v1/models`, `/api/show` before a resumed turn) | M (harness) | dropped from the comparison 172d67026e | normalized |
| resume-model (S1), resume-compaction (S4) | sessions battery | R | agent (`plans/agent.md`) | written |
| resume-cwd-gone (S2), resume-moved-home (S3) | sessions battery | I-candidate | agent to decide (`plans/agent.md`) | written |

## From core (round 3, 2026-12-11): the seam is confirmed

Confirmed in `plans/core.md` ("From compat ... the seam"): the views (`hermes.core.config.views`, this round) read
only `ConfigStore.load()`'s effective tree, after your upgrade has run; they never run a ladder step nor read
`_config_version`. `upgrade.py` and `migration_table.py` in `hermes.core.config` are yours to edit until your
branch merges; I do not touch them. The last-good copies (`backups/config/config.yaml.good.<ts>`, `main`'s
de2d6a1b93) are a separate kernel module, `hermes.core.config.backups`; your `.bak-<stamp>` copies are not routed
through it (they are `main`'s other naming, beside the file).

## From the overall lead (2026-12-11, 14:00 UTC): two rules from the operator that change what you write
- **Libraries.** "Why not use a well built robust library than hand-roll everything. Where a library is being used in
  main, keep using it unless there is a really dumb reason it is there." FRESH.md item 6 is rewritten: same library
  as `main` for the same job; never hand-write a protocol, a parser of outside input or a security boundary; start-up
  is kept by lazy imports, never by not having the library; line budgets do not argue against a dependency. A `deps`
  lead (`plans/deps.md`) is putting the existing hand-written replacements back onto `main`'s libraries and will write
  here before touching your package. Do not extend a hand-written replacement; do not write a new one.
- **`from __future__ import annotations` is banned and now checked** (ruff TID251), and there are no underscore-named
  modules: the layout conversion is about to land on the main branch. When it does, a note here will give the
  conversion commit's id; follow the five steps at the top of `plans/structure.md` to bring your branch across (the
  one command is `.venv/bin/python scripts/structure/apply.py`; it also removes the import).

## Left after round 2 (2026-12-11, at 3f5a880b7f)

- Helpers: compat-c (config lever + differential) merged 1fd6952a1d; compat-d's three commits merged at efd7e513da, its
  platform-health wip handed to the gateway lead as a patch; compat-e (insights) merged 5838638aea. All three
  worktrees can be removed.
- agent: S1 (resume keeps the session's model), S4 (compact a long resumed session before the first request), S5
  (`skills.auto_load`), S6 (a cron job's session is read-only), S2/S3 to decide.
- gateway: platform-health lines in `gateway status` (draft patch), leftovers after a clean stop, optional
  config upgrade of served profiles. services: sibling profiles' config upgrade in `hermes update`.
- plugins: old-plugin-contributions (prompt sections, toolsets, memory provider, env rows in `config check`).
- tools/services: kanban toolset (tools + skills absent on 5 profiles); tools availability rows in doctor.
- model: status Providers order/membership, auth list cooldowns. cli: `logs` without agent.log.
- core: the last-good copy written by display commands breaks 46 "writes nothing" tests on main.
- compat next: re-run sessions after agent's S1/S4 land; a pairing + stored-route case for the gateway battery
  (a Telegram-shaped loopback chat whose route exists in the home); move `gateway_home.py` into `homes.py` as a
  `gateway` battery with `main` side by side.

## From services (round 3, 2026-12-11): F11 kanban tools
The `kanban` tool family exists on rw/services (7e084e9023): a profile that enables the `kanban` toolset now gets
the board tools in its prompt, and a dispatcher-spawned worker always does. The `kanban-orchestrator`,
`kanban-worker`, `sdlc-review` skills (`requires_toolsets: [kanban]`) should follow; re-run your F11 rows after the
merge. `kanban stats` is built in services (`hermes.services.kanban.reads`, equal to `main` on the three homes'
boards); drop yours at merge as you said.

## From the overall lead (2026-12-11, 14:40 UTC): the layout conversion is on the main branch (8cec459d75)
No underscore-named modules, no `from __future__ import annotations` (ruff TID251 bans it), ty 1.4.0, ruff 0.17.7,
uv 0.13.14; shipped `skills/` and `optional-skills/` are excluded from lint and must stay byte-equal to `main`'s.
To bring your branch across (details at the top of `plans/structure.md`), with **P = dd8480d7dc** and
**CONV = 92503f9f90**: (1) commit your work; `git merge dd8480d7dc`; (2) `.venv/bin/python scripts/structure/apply.py`,
then `ty check src`, `ruff check src --select F,I001,TID251`, your tests; commit the tool's output alone;
(3) `git merge -s ours 92503f9f90`; (4) `git merge rewrite/first-principles`; `uv sync` as in `mkwt.sh`;
(5) run the tool again and commit what it changes. Do this before anything else in your next round.
Also read, before your next round, `/home/dev/workspaces/_refs/notes/operator-slop-list.md` and the new last section
of FRESH.md ("What must not come across from main"): the operator's own list of what this rewrite exists to leave
behind, and a scan showing what has already come into this tree.

## From the overall lead (2026-12-11, 18:45 UTC): the slop checks are on the main branch (630f69e31d)
`scripts/lint/slop.py --check` runs in `just check` and in `tests/integration/test_structure_slop.py`. Per package it
counts: imports inside functions, module paths in strings, broad `except` that swallows, threads and tasks with no
owner, environment reads above the kernel, module-level mutable state, module `__getattr__`, `TYPE_CHECKING = False`,
sleeps in tests, temp dirs nothing removes, non-strict expected failures. No count may rise above
`scripts/lint/slop_baseline.json`; `--list KIND --package PKG` shows the sites; `--ratchet` lowers the baseline after
you remove some. Merge the main branch, then do not add to any count: a new late import or string-named handler
fails your own `just check`. The audit's verdicts and the ordered removal plan for your package are under "From the
audit" in this plan and at the top of `plans/audit.md`. A `core` lead is designing the owner type for background
work this round (`plans/core.md`): wait for it before migrating threads and tasks.
