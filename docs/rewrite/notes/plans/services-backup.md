# Plan: services-backup (`hermes backup`, `hermes import`)

Helper of lead `services`. Worktree `/home/dev/workspaces/_refs/wt2/services-backup`, branch `rw/services-backup`,
wrapper `/home/dev/workspaces/_refs/wt2/services-backup.sh`. Scratch `_refs/tmp/services-backup/` (real-home copies
in `homes/<h>/src`, `main` runner `bin/main.sh HOME args...` with `HOME` sandboxed). Spec and judges: `plans/services.md`
section B. Owns `src/hermes/services/backup/**`, the `handler=` of `cli/table/{backup,import_}.py`,
`tests/**/test_services_backup_*.py`, my rows in `contracts/intended/REASONS.md`. Budget 2.5k lines.
A fresh agent resumes from this file plus `git log rw/services-backup`.

## Interface table (`hermes.services.backup`)

| Name | One line |
|---|---|
| `backup_command(ctx) -> int` | `hermes backup` handler (`-o -q -l -k --routines-paused`). |
| `import_command(ctx) -> int` | `hermes import` handler (`zipfile --force --keep-host --messaging-off --routines-paused`). |
| `Invocation` (Protocol: `home`, `environ`, `args`) | What a handler needs from the CLI's context; `hermes.cli` is never imported. |
| `write_archive(root, out, *, routines_paused=False) -> Report` | A full zip of a Hermes root published whole at `out` (`Report`: `files`, `original`, `errors`, `excluded_dirs`, `paused`, `complete`); for `update`'s pre-update backup. |
| `take_snapshot(home, label=None, *, keep=20) -> Snapshot \| None` | A quick snapshot in `<home>/state-snapshots/<id>/` with `main`'s `manifest.json` (`Snapshot`: `id`, `folder`, `files`, `failed`); for `/backup snapshot` and `update`. |

## The exclusion rule (`src/hermes/services/backup/_rules.py`; judged on three real homes)

A backup holds every regular file under the Hermes root except:
- folders anywhere named `__pycache__ node_modules .venv venv site-packages .cache .tox .nox .pytest_cache
  .mypy_cache .ruff_cache .git checkpoints` (rebuilt), `backups state-snapshots` and any `*.retired-wal-*`
  folder (backups themselves; a WAL capture moves whole or not at all), `browser-profiles browser-profile`
  (locked Chromium profiles, a copy of browser cookies);
- at the Hermes root only: `hermes-agent` (the code), `portal-recovery`, `lost+found` (the host's);
- at the top of each profile home (the root or `profiles/<name>/`): `models runtimes node installs tools`
  (this machine's runtimes), `browser_profiles`, the secret caches `bws_cache.json bws_cache.enc.json
  op_cache.json photon-sidecar.json`, `runtime/provider-plugins/`, WhatsApp's `bridge.log(.1)`, and everything
  under `cache/` except `images audio videos documents screenshots citations generated` (media nothing rebuilds);
- files `.backup.lock gateway.pid cron.pid`, `*.lease` (a lock's holder), `*.pyc *.pyo`, SQLite sidecars
  `*.db-wal *.db-shm *.db-journal` (each database is archived as one consistent image instead),
  `state.db.pre-update-emergency-*`, `state.db.replaced-*`, and a backup's own staging (`.hermes-backup-stage-*`,
  `profiles/.<name>.staging-*`);
- symlinks, sockets and devices (never followed: a backup holds only what is inside the home).
An import restores every member except `gateway_state.json gateway.pid cron.pid gateway.lock processes.json`
and `*.lease` (this machine's processes), `installs/ tools/` at a profile home's top, `cache/` other than the
kept media, `portal-recovery/ lost+found/`, sidecars, staging trees, and the deletion record of a profile live
here; `_external/<path>` members go to `<user home>/<path>`. Databases are compared by their rows.

## Restatement (before any code)

A user's Hermes root (`~/.hermes`: config, secrets, sign-ins, every profile, conversations in `state.db`, skills,
memories, cron jobs, kanban boards, media the bots exchanged) is the only copy of their agent. `hermes backup`
turns it into one zip the user can keep or carry to another machine; `hermes import` turns such a zip back into
a home. Inputs: the root directory tree (live: a gateway may be writing databases while we read), flags, and for
import an archive that may be damaged, foreign (made by `main`, hand-zipped with a `.hermes/` prefix) or hostile
(`../` names). Outputs: the zip (0600, published whole by rename, never over the previous good one when
incomplete), the restored files with sane modes (secrets 0600), and screens and exit codes as `main`'s. State:
one backup at a time (`<root>/.backup.lock`). It must never: archive a torn SQLite database (a main file without
its WAL), write outside the home (traversal, links), leave the user's file truncated by a failed import, restore
part of an archive that turns out damaged, silently drop rows (an older backup over a newer `state.db` is said),
follow a symlink out of the home, or carry machine-local runtime (pids, locks, venvs, caches) to another machine.
Hard: the live databases (consistent copy while written), what is "the user's" vs regenerable (the exclusion
rule is the contract), real homes' oddities (AppleDouble `._x.db` that are not databases, zero-byte `.db`, files
dated before 1980, symlinks, `-wal` left behind), size (186k files, 1.7 GB), and staying importable both ways
with `main` (main's archives into the rewrite and the rewrite's into `main`).

## References read

- Home Assistant `homeassistant/backup_restore.py`: restore extracts the whole archive into a temporary directory
  first, then clears and copies; keeps a list of paths (`backups`, the database) the restore never touches; writes
  a result file. Taken: **stage the whole archive first, publish after** (one read of the archive serves as the
  integrity pre-flight: nothing in the home changes unless every member decompressed and every database passed
  `integrity_check`), and a disk-space check before staging. Rejected: clearing the directory (plain import is a
  merge-overwrite in `main`; only `--keep-host` replaces) and the boot-time instruction file (we run in the
  foreground).
- inspect_ai `_util/atomic_write.py`: temp beside the target, fsync, `os.replace`, temp removed on any error,
  accepted 2x transient disk. Taken for every published file and for the zip itself.
- CPython `Doc/library/sqlite3.rst` `Connection.backup`: one-step copy (`pages=-1`) so a writer cannot restart it;
  `progress` callback. Taken: snapshot each database with one-step `backup()` from a read-only source connection.
- `main` (`hermes_cli/backup*.py`, 4.8k lines) and its `git log` (224 commits on backup/restore): intent noted per
  decision below with commit ids.

## Design

- `_rules.py`: the exclusion rule as data + one pure `classify(parts) -> Rule` (backup) and `import_skip(parts)`.
- `_sqlite.py`: `snapshot(src, dst) -> bool` (backup API, read-only source, busy deadline), `is_sqlite(path)`,
  `restore_into(staged, live)` (page copy into the live file, inode kept), `counts(path)`.
- `_archive.py`: walk (no links followed, regular files only, excluded dirs pruned), write the zip (staged
  `.partial` 0600 beside the output, fsync, rename; clamped pre-1980 timestamps), prune `-k`.
- `_restore.py`: `Plan` of members (one classification shared by staging and publishing), stage into
  `<home>/.hermes-import-<token>/`, verify, publish (rename; databases by page copy onto an existing live file),
  modes, shrink report.
- `_snapshot.py`: quick snapshots (`main`'s file list, id, manifest, prune 20).
- `_keephost.py`: `--keep-host`, `--messaging-off`, `--routines-paused` policy.
- `_command.py`: the two handlers and every line they print.

Needed from the stores lead: nothing to build on; judge 3 (restored v34 `state.db` opens) is checked with `rw/core`'s
`open_state` from its worktree until `rw/core` is merged.

## Judges

1. Real homes (copies): rewrite backup -> rewrite import into an empty home = source files minus the exclusion
   rule (bytes equal; SQLite by logical dump); `main`'s archive -> rewrite import = its members; rewrite archive ->
   `main` import = its members. Script `_refs/tmp/services-backup/bin/judge1.py`.
2. `-q` snapshots: same files and manifest keys as `main`.
3. Restored `state.db` (v34) opens with `rw/core`.
4. Screens and exit codes = `main` (success, missing, non-zip, not-a-backup, conflicts with/without `--force`,
   damaged): `tests/differential/test_services_backup_vs_main.py`. Property tests (traversal, modes, damaged
   archive changes nothing, round trip).

## Progress log (newest last)

- 2026-12-11: merged rewrite/first-principles (3353a96340), uv sync. Real homes copied. `main` backup on the three
  copies: **incomplete on all three, exit 1** (mac 86,306 files, 36 errors: 8 AppleDouble `._*.db` "SQLite safe copy
  failed" + pre-1980 timestamps; home-b 20,359 files, 876 errors, all "ZIP does not support timestamps before
  1980"; home-c 25,651 files, 12 errors, same). 14-19 s each.
- 3a2445e3d5 backup, `-q`, import (handlers on the two table rows). e58a284e9a tests: integration 9 passed
  (`tests/integration/test_services_backup_roundtrip.py`), differential 8 passed (`HERMES_MAIN=...`, 7 refusal screens
  byte-equal to `main`'s; each program's archive imports with the other), property 3 passed (BK-1 round trip, BK-2
  damaged archive changes nothing, PP-13 containment and credential modes). Broken variants fail them
  (`_refs/tmp/services-backup/broken/`: bk1 import skips all of cache, bk2 a damaged member published, pp13 no
  containment, pp13 secret mode kept). `main`'s import never restores `cache/images` etc. (differential test).
- Judge 1, home-b copy: rewrite backup complete (20,359 files, 14 s; `main` 9 s but incomplete); import into an empty
  home: 20,417 source files, 20,356 restored, all equal, 61 left out by the rule (sidecars 12, regenerable 39,
  machine 5+3, nested backup 2), 0 unexplained, 0 extra. Import took 135 s, nearly all per-file fsync while staging;
  now one `os.sync()` after staging.
- Judge 1, home-c: rewrite backup complete (25,647 files; `main` 25,651 incl. the 4 retired-WAL capture members),
  import: 25,914 source, 25,630 restored all equal, 284 left out by rule, 0 unexplained, 0 extra, 4 symlinks not
  archived. mac: rewrite backup complete (86,306 files, 16 s; `main` 86,306 with 36 errors, 19 s); import 22 s
  (one sync): 186,160 source, 86,301 restored all equal, 99,859 left out by rule (99,814 regenerable), 0
  unexplained, 0 extra, 58 symlinks not archived.
- Judge 3 (rw/core 23f934231a `open_state` on copies of every restored `state.db`, `bin/judge3.py`): 14 of 14 open,
  34 -> 35, session and message counts unchanged (one more `state.db` on mac is not a Hermes database).
- 19c4976b25 `--keep-host`, `--messaging-off`, `--routines-paused` (`_keephost.py`); 4a42de90ff differential:
  the home `main` leaves after the same keep-host import equals ours (files, config data, `.env` bytes, auth rows,
  job pause fields), screens share every host/undo/paused line; the undo point puts the host's files back byte for
  byte and removes the profile the transfer brought. 3271668566 an import refuses a home a running gateway holds
  (this build's lease or `main`'s flock), `main`'s message. a87a07006c `write_archive`, `take_snapshot` exported.
  8c6fc00778 `-q` differential (same files, manifest keys, screen).
- Cross imports on the real-home copies (`bin/real2.sh`, `real2-run1.txt`): `main`'s archive into the rewrite:
  home-b 19,480 / home-c 25,622 / home-a 86,265 restorable members restored, all equal, 0 missing (`main`'s archives
  are short of what it failed to add). The rewrite's archive into `main`: home-b 20,356 / home-c 25,630 / home-a 86,301 all
  equal, 0 missing. `main`'s import takes 71 s / 208 s / 544 s on these; the rewrite's 2-4 s after staging.

Package: 1,802 lines (`main` 4.8k), tests 708. ruff and ty clean.

## Not done (and who must act)

- Profile aliases after an import (`main`: "Profile aliases restored: ..." and the PATH note, writing
  `~/.local/bin/<profile>`). The wrapper code (`write_wrapper`, `alias_collision`, `wrapper_dir_on_path`, the
  `SUBCOMMANDS` set) lives in `hermes/cli/commands/_profile_names.py`, which `hermes.services` may not import.
  **cli lead:** move it below the CLI (e.g. `hermes.core.home` or a `hermes.services.profiles` module); then the
  import calls it.
- Starting an installed gateway service after an import (`main`: `ensure_gateway_service(context="import")`,
  never installs). `installed`/`active`/`control` are in the private `hermes/gateway/_service.py`. The import
  prints `main`'s fallback ("Start the gateway to activate cron jobs and messaging: hermes gateway run").
  **gateway lead:** export them (or one `start_if_installed(home, environ) -> str`).
- `_external/` members are restored under the user's home, but a backup does not collect a memory provider's
  files outside the home (`main`: `MemoryProvider.backup_paths()`); no provider in this build declares any.
- `--keep-host` inside an s6 container: `main` pauses the s6-supervised gateway around the restore; here a held
  gateway lock refuses the import (outside s6 `main` refuses too).
- An undo that removes a profile the transfer brought uses `ProfileStore.delete` without stopping that profile's
  services first (`main` runs `hermes profile delete`'s whole flow).
- `take_snapshot` has no `max_file_size` yet (`main`'s pre-update snapshot uses it); add when `update` needs it.

## From proofs (2026-12-14 22:50 UTC)
- restore.stage's os.sync() hung `hermes import` unkillably on a host with one stuck FUSE mount (it flushes every
  filesystem). Replaced by an fsync per staged file on rw/proofs bd4c883ee1; same durability. FYI if you touch it.
