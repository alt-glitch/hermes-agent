# Plan: kernel (`hermes_core`, layer 0)

Lead: `kernel`. Worktree `/home/dev/workspaces/_refs/wt/kernel`, branch `rw/kernel`.
Scope: `hermes_core/{home,paths,fs,proc,clock,scalars,log,platform}.py` and the old modules they
replace (facades). `hermes_core/{config,endpoint,text,redact}` belong to `kernel-config`.
Helper scripts: `/home/dev/workspaces/_refs/tmp/kernel/scripts/` (`imports.py` = facade surface).

## Core types (data first)

| Module | Type | Shape |
|---|---|---|
| home | `ProfileId` | frozen `name: str`; `parse(raw)` is the only constructor: str only, `strip()`, ASCII only, `lower()`, fullmatch `[a-z0-9][a-z0-9_-]{0,63}`; `default` is a value (`ProfileId.DEFAULT`) |
| home | `Home` | frozen `root: Path, profile: ProfileId, path: Path, key: str`. `path` is the spelled home (`~`/vars expanded, absolute, `..` applied as the OS applies it); `root` is spelled the same way where the spelling has the layout, else real; `key = normcase(realpath(path))` computed once at construction |
| home | `TombState` | `Enum`: `NONE`, `INCOMPLETE`, `DELETED` (the `profiles/.deleted/<name>` record) |
| home | `ProfileState` | `Enum`: `LIVE`, `ABSENT`, `SHELL` (dir, no identity), `DELETE_INCOMPLETE`, `RETIRED` (tombstoned, no dir) |
| home | `ProfileStore` | `root: Path`; `list(include=...)`, `state(id)`, `home(id)`, `mark_deleted`, `clear_tombstone`, `read_sticky()`, `write_sticky()` |
| home | errors | `InvalidProfileName(ValueError)`, `ProfileMissing(FileNotFoundError)` with `.profile`, `.path`, `.from_sticky`; `RetiredHome(FileNotFoundError)` |
| fs | `Decoded[T]` | `Missing` / `Corrupt(raw: bytes, error: str)` / value; `read_json(path) -> Missing|Corrupt|object` (utf-8-sig, strict) |
| fs | `FileLock` | kernel lock (`fcntl.flock` / `msvcrt.locking`) on `<path>.lock`, held on an open fd, reentrant per thread, timeout; liveness is never judged from content |
| fs | functions | `atomic_write(path, data, mode=)`, `write_secret(path, data)` (O_EXCL+O_NOFOLLOW temp, fchmod 0600, fsync, rename, fsync dir), `read_text_tolerant(path)` (BOM, UTF-16 BOM, CRLF→LF, invalid bytes → replacement), `update_json(path, fn, default=)` (lock, strict read, refuse Corrupt, atomic replace) |
| paths | `is_within(path, root, *, resolve)` | one containment rule on `commonpath` of normalized absolute paths, flavor-aware (posix/nt) |
| paths | `WinPath` | parsed Windows path `kind = drive|drive_rel|unc|device|wsl|rooted|relative`; total `to_wsl()`, `to_msys()` (None where undefined) |
| paths | `apply_pardir(spelled)` | `..` applied as POSIX does (climbs a symlink's target, else lexical) |
| paths | `TaskHome` / `Cwd` | one `~` expansion (`~`, `~/`, `~\`); `terminal.cwd` parsed into `Placeholder | Absolute` |
| proc | `ProcessId` | frozen `(pid, start_ticks, boot_id, pidns)`; `ProcessId.current()`, `ProcessId.read(pid)`; `same(other) -> Same|Other|Unknown` (one tolerance) |
| proc | `Lease` | `flock`-held lease file with a monotonically increasing fencing token; `acquire(path, owner) -> Lease|Held(record)`; kernel releases on death |
| clock | `Instant` | frozen UTC epoch (`float` seconds); `zone(name|None) -> ZoneInfo` always a real IANA zone (host zone from `TZ`, `/etc/localtime`, `timedatectl`-free); `parse_instant(s, zone)` one naive rule (naive = wall time in the given zone) |
| scalars | functions | `parse_bool(v, default)`, `parse_int(v, default, lo, hi)`, `parse_duration(s)`; strict, total, one truth table |
| log | `setup(home, ...)` | per-home rotating handlers bound at `bind()`, session tag filter, no per-record home lookup |
| platform | facts | `os_family`, `is_wsl`, `is_container`, `is_termux`, `which(cmd, path=, cwd=)` (never the cwd unless PATH lists it) |

## Modules and line budgets

| Module | Job | Budget |
|---|---|---|
| `hermes_core/__init__.py` | facade docstring only (no imports: no startup cost) | 20 |
| `home.py` | ProfileId, Home, resolve(), bind()/current(), ProfileStore, tombstones, sticky file | 600 |
| `paths.py` | apply_pardir, expand_user/vars over a mapping, is_within, WinPath, TaskHome, Cwd | 350 |
| `fs.py` | atomic_write, write_secret, FileLock, read_text_tolerant, read_json, update_json, make_dir | 350 |
| `proc.py` | ProcessId, Lease, pid_alive | 300 |
| `clock.py` | Instant, zone(), now(), parse_instant(), safe_strftime, monotonic deadline | 200 |
| `scalars.py` | parse_bool, parse_int, parse_float, parse_duration | 120 |
| `log.py` | setup, handlers per home, session context, redaction hook point | 400 |
| `platform.py` | host facts, executable lookup | 500 |

Old code replaced (baseline lines): `hermes_constants.py` 1,778 (≈650 home/profile/path; the rest is
misplaced and stays in the facade for its owners), `hermes_constants_scratch*.py` 860,
`hermes_scope.py` 330, `hermes_time.py` 170, `hermes_dir_acl.py` 485, `hermes_logging.py` 1,077,
`hermes_startup_watchdog.py` 513, `process_identity.py` 172, `hermes_platform/` 2,676, identity/store
part of `hermes_cli/profiles.py` (≈350 of 2,338).

## Units of work (ordered by who waits)

- [x] U0 plan (this file); `hermes_core` added to `pyproject.toml` package include (outside my paths: one line pair)
- [x] U1 (b8a579738d) `home`: ProfileId, Home, resolve(environ, argv_profile, sticky=), bind/current, ProfileStore read side (list/state/sticky), tombstone records. Checked by `tests/property/test_core_home.py` (PP-01, PP-02, PP-04, PP-05, real tmp trees and real symlinks; the planned `tests/integration/test_core_home_resolve.py` was never written, the property tests build real trees instead)
- [x] U2 (b8a579738d) `fs`: atomic_write, write_secret, FileLock, read_text_tolerant, read_json, update_json. Checked by `tests/property/test_core_fs.py` (PM-11 decode, C07/C18 crash offsets via `RLIMIT_FSIZE` in a child, TS04/T18 lost updates across real processes, PP-13 secret mode and no chmod through links)
- [x] U3 (96922fbe5c) `paths`: is_within/contains, WinPath, apply_pardir, TaskHome, parse_cwd. `tests/property/test_core_paths.py` (PP-07, PP-09, PP-11, PP-14), pure functions against `ntpath`/`posixpath`; 6 variants fail (`variants_u3.json`)
- [x] U4 (bc219c1678) `clock` + `scalars`: `tests/property/test_core_clock.py` (CRON-1 real zone, CRON-2 one naive rule, CRON-15 elapsed), `tests/property/test_core_scalars.py` (UNS-4 / KB-6 / CRON-3); 9 variants fail (`variants_u4.json`)
- [x] U5 (5a726e5247, sub-agent, reviewed) `proc`: ProcessId, same(), Lease, fence. `tests/property/test_core_proc.py` (PID-1, PM-01, GD-13, CRON-8/KB-4); 20 variants fail (`variants_proc.json`); `process_identity` facade
- [x] U6 (0e819c901e) ProfileStore create/delete/rename, tombstone state machine, `Home.mkdir` (never creates a named home), `refuses_mkdir` (audit-hook decision). `tests/property/test_core_profiles.py` (PP-03 RuleBasedStateMachine, raw writers under an audit hook); 9 variants fail (`variants_u6.json`)
- [x] U7 (3c72d5fb20) facades: `hermes_constants` (home/profile/path/WSL names delegate), `hermes_scope` values → `hermes_core.scope`, slot → `hermes_core.home.Binding`, `hermes_time`, `process_identity` (U5), `hermes_cli/profiles.py` identity functions. 180 old test files touching these pass (`tmp/kernel/runs3/facade_rerun.txt`). Left for cli-core: `hermes_cli/profiles_remove.py` `_rmtree_with_retry` and `delete_incomplete_message` duplicate `home.remove_tree` / `home.delete_incomplete_message` (old tests patch the 2-arg signature); move `delete_profile`/`rename_profile`/`create_profile` onto `ProfileStore.delete/rename/create` and delete them.
- [x] U8 (33a8386e09, sub-agent, reviewed) `platform` (+ `hermes_platform/` facade), PP-12 lookup model; 16 variants fail (`variants_platform.json`)
- [x] U9 (2cdbab3cc8) `log` (+ `hermes_logging` facade), LOG-1 sink state machine plus two focused tests (open sink + tombstone, external rotation) the machine found too rarely; 15 variants fail (`variants_log_final.out`, `variants_log_l2l5b.json`). Resumed after the crash: the crash had left variant L2 (`if False:`) applied in `log.py`; restored before anything else.
- [ ] U10 `hermes_dir_acl`, `hermes_startup_watchdog`, scratch modules: move primitives, facade the names other subsystems import (open)
- [~] U11 (4551a9bacc) `tests/differential/test_core_home_diff.py`: home/root/profile-name/key per HERMES_HOME spelling, profile names, sticky bytes vs the baseline (100 examples + all 312 fixed spellings explained). Not done: differential runs for `clock`, `scalars`, `paths`, `proc` (their property tests compare against `ntpath`/`posixpath`/models instead).
- [x] U12 gate after merging `rewrite/first-principles` (91ebcb5b40, clean): contract check PASS; 142 `tests/property/test_core_*.py` pass; ruff clean; ty clean on `hermes_core` and the tests, 6 residue in untouched `hermes_constants` code (base had 7). LOG-1 machine test bug fixed (6fcac85280); docstring points at `hermes_core/README.md` (19ab7f15cf). Old tests touching the facades after the merge: 174/180 files pass; the 6 failing files (19 tests) fail identically on a `rewrite/first-principles` export (other leads' merges: etag test indentation, frozen registry entries, removed `_collect_skill_candidates`, YAML date parsing, endpoint locality).

## Contracts preserved (survey cli-core §2.2) and their tests

| Contract | Test |
|---|---|
| HERMES_HOME → env (`~`/`$VAR` expanded) → platform default (`~/.hermes`+suffix; Windows `%LOCALAPPDATA%\hermes`+suffix) | property: platform default as a pure function of (environ, flavor); integration: resolve on real trees |
| `<root>/profiles/<name>` maps to `<root>`; `-p default` from a profile home goes to the root | PP-01 property |
| a `..`-free HERMES_HOME keeps its symlink spelling in `Home.path` (children and display see the spelling) | integration |
| sticky `<root>/active_profile`: `name\n`, `default` unlinks; read with BOM/CRLF tolerance; ignored when `sticky=False` (supervisor, s6, desktop SSH: the CLI decides) and when HERMES_HOME is already a profile home | PP-04 property, integration |
| missing/stale profile → `ProfileMissing` carrying the old messages ("Saved profile 'X' no longer exists. Switch back with: hermes profile use default", "Profile 'X' does not exist. Create it with: hermes profile create X", the delete-incomplete message) | integration |
| sudo: `-p name` falls back to `SUDO_USER`'s `~/.hermes/profiles/name` when live | integration (pure seam: passwd lookup injected) |
| name grammar `^[a-z0-9][a-z0-9_-]{0,63}$`; reserved `hermes default test tmp root sudo` refused only at create | PP-04 property |
| identity markers `config.yaml .env SOUL.md profile.yaml auth.json state.db`; dangling symlinked marker counts | PP-05 property |
| tombstones `profiles/.deleted/<name>` holding `incomplete\n` / `deleted\n` | PP-03 machine |

## Bug classes encoded (all `tests/property/test_core_*.py`)

PP-01..PP-14 (PP-06 as a registry-driven bind test, PP-08 extractor lives with whoever owns archives:
see below), PM-01, CRON-8, KB-4, PID-1, GD-13, CRON-1, CRON-2, CRON-15, UNS-4 (+KB-6 int caps),
PM-11, TS04, T18 (Python side: `update_json`), C07/C18, LOG-1.

Handed off: UNS-3 `strip_ansi` (counterexample `strip_ansi('\x1b\x1b[31mred')` → `'\x1bred'`,
`utils/text.py:7-15`) belongs to `hermes_core/text` → `kernel-config`.
PP-08 archive extraction: I provide `paths.is_within` and `fs` primitives; the extractor itself is
profile import/export code (`cli-core`) unless they hand it back.

## Decisions

1. **Profile name parser.** `scan_profile_flag` used `strip().casefold()`, `normalize_profile_name`
   used `strip().lower()`; `ß` → `ss` through one and invalid through the other. Intended: names
   are ASCII; non-ASCII input is rejected, never folded into a different ASCII name.
2. **Classification by real path first.** A home is named when `realpath(path)` is
   `<R>/profiles/<id>`; else when the spelled path (`..` applied) is `<L>/profiles/<id>` (keeps a
   symlinked profile dir pointing at another disk working); else it is its own root. Fixes PP-01's
   `P/w` (P → R/profiles) and `R/profiles/lnk` (lnk → w) counterexamples.
3. **A leaf that is not a canonical id is not a profile.** `<R>/profiles/Work` or `.../My Stuff`
   is its own root (old: root `<R>` with name `Work`, unreachable by `-p`).
4. **One root rule.** Old `get_default_hermes_root` mapped any HERMES_HOME under `~/.hermes`
   (e.g. `~/.hermes/foo`) to `~/.hermes`, while `resolve_profile_env` treated it as its own root.
   Intended: shape decides (decision 2); `~/.hermes/foo` is its own root.
5. **Home key** is `normcase(realpath)` fixed at construction, not `(st_dev, st_ino)`: a frozen key
   must not change when a missing home is created (dev/ino would split one home into two keys).
6. **Relative HERMES_HOME** is made absolute once, against the cwd at `resolve()` (old: kept
   relative and re-resolved per call against whatever cwd, PP-02).
7. **`$VAR`/`~` expansion reads the `environ` passed to `resolve()`**, not `os.environ`.
8. **Alias links inside `profiles/` stay listed under their own name** (reverses U1's variant H3).
   run-elsewhere and the gateway serve them as "the same profile under a second name"
   (`tests/hermes_cli/test_profiles_run_elsewhere.py`); a spelling through one still names the
   profile it opens (decision 2).
9. **`hermes_constants.hermes_home_key` keeps a remembered key per absolute spelling.** Plugin
   isolation's moved-home refusal compares it with where the name leads now, and registries rely on
   a syscall-free lookup (#145022). PP-02's relative/`~` aliasing is fixed by keying on the absolute
   expanded spelling. `hermes_core.home.home_key` is the directory now; `Home.key` is fixed when the
   value is made.
10. **`hermes_time.get_timezone()` stays None when unconfigured** (the system prompt names only a
    configured zone: prompt text unchanged); `now()` is always in a real IANA zone (CRON-1).
11. **The process home logs while its directory exists and no delete of it began**; identity files
    are not required (a custom home under an unrelated `profiles/` dir kept logging before).

## How to run my tests

    cd /home/dev/workspaces/_refs/wt/kernel && TMPDIR=/home/dev/workspaces/_refs/tmp/kernel/t \
      ../kernel.sh .venv/bin/python -m pytest --confcutdir=tests/property -p no:cacheprovider tests/property/test_core_*.py -q

`--confcutdir` keeps the old 1,800-line `tests/conftest.py` (which imports half the product) out.
Broken variants: `python3 /home/dev/workspaces/_refs/tmp/kernel/scripts/variants.py <json>`;
`tmp/kernel/variants_u1u2.json` = 13 variants for home/fs, all `FAILS (good)`.

## Facade kept for other subsystems

Computed with `tmp/kernel/scripts/imports.py` (non-test importers; full list in
`tmp/kernel/imports.txt`). Every name another subsystem imports today still works and delegates:

- `hermes_constants`: all home/root/profile/tombstone/mkdir names in `imports.txt` (get_hermes_home,
  hermes_home_key, get_default_hermes_root, set/reset/get_hermes_home_override, display_hermes_home,
  get_process_hermes_home, mkdir_under_hermes_home, profile_name_for_home, named_profile_*,
  PROFILE_ID_RE, ...) and the WSL translators. Its non-kernel code (reasoning config, node lookup,
  scratch dir, subprocess HOME, secure-dir policy, ipv4) stays for its owners.
- `hermes_scope`: push_state, pop_state, current_scope, current_state, StateToken, ScopeState and the
  scope values. `hermes_time`: now, safe_strftime, deadline_clock, get_timezone, get_timezone_name,
  reset_cache. `hermes_logging`: the 15 names in `imports.txt`. `process_identity`: its 7 names.
  `hermes_platform`: as U8 left it.

## Misaligned behavior fixed

- CRON-1: `hermes_time.now()` used a fixed UTC offset when no zone was configured; now the host's real zone.
- PP-01: `P/w` (P -> R/profiles) was root `P/w`, profile default; `..` kept in the root; now one answer per directory.
- PP-02: `hermes_home_key('rel')` / `'~/.hermes'` aliased across cwd/HOME changes; keyed by absolute spelling now.
- PP-09: `\\wsl$\Ubuntu` (distro root, no separator) passed through untranslated; `\\?\C:\x` was not a drive path.
- LOG-1: a deleted profile's logs dir could be recreated by logging; records of a home that cannot hold logs go to the process home.
- `hermes_root_for_environment` raised on a NUL in HERMES_HOME; returns None.

## Intended differences (differential suite, `tests/differential/test_core_home_diff.py::_intended`)

1. Returned home paths have `.`, `..` and `//` applied (`..` after a link climbs the target).
2. A profile reached through a link is named by the directory it opens (`R/profiles/lnk` -> `w`, PP-01).
3. A leaf that is not a canonical id (`profiles/Work`) is its own root.
4. A dir under the default root that is not `profiles/<id>` (`~/.hermes/foo`, `~/.hermes/profiles`) is its own root.
5. The root keeps the spelling HERMES_HOME gives it, native root or custom (old: `~/.hermes` swapped in for a link to it).
6. Non-ASCII profile names are refused, never folded (`ß`, `İ`).
7. A UTF-16 sticky file is read as text.
Keys (`hermes_home_key`) never differ.
