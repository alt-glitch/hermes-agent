# Bug classes: profiles-paths (profile and path resolution)

Slice: `git log -i -E --grep='^fix\((profiles?|paths?|home|scope|profile-scope|profile-routing)\)'` = 245
commits, `^fix\((windows|wsl|platform...)\)` = 106 + 37 more, plus subject greps over all `^fix` commits for
symlink / `..` / traversal / tilde / casefold / WSL / cwd / ACL. Date range 2026-02-26 .. 2026-12-10.
Recurrence = "subject-grep hits (noisy upper bound) / SHAs read and placed". Repro scripts:
`/home/dev/workspaces/_refs/tmp/pp/scripts/*.py`. `PY` = baseline test-env python
`/home/dev/workspaces/_refs/baseline-home/installs/d556304942465951/test-environment/gen-06b6e314ce5f4a1c8e2afbdf637a155b/venv/bin/python`
(plain `python3` works for the stdlib-only ones). No Hypothesis installed; generators were hand-written.

Cross-cutting: one concept (home identity, profile name, "is this dir a profile", "is P inside R",
"what is `~`", "is this cwd a placeholder") has 3 to 15 independent parsers, each fixed separately.
Every confirmed counterexample is two parsers disagreeing on an input only one was fixed for.

## PP-01: a home's spelling changes its root and profile name
- Invariant: two HERMES_HOME spellings that the OS opens as the same directory (via `..`, `.`, `//`,
  trailing `/`, a symlinked root, a symlinked `profiles/`, a symlinked profile) yield the same
  root, the same profile name, and the same `-p`/sticky behaviour.
- Recurrence: 119 / 12. 2026-08-28 .. 2026-12-10.
  770108ef16 a .. only climbs a symlink it follows; 2c35a29d22 -p and a sticky profile honour a ..
  profile home too; bf40bb771a a custom-root HERMES_HOME spelled with .. finds its real root;
  b64843937c the retired-home guard checks a path through `..` too; 4016636f01 skip only the '..'
  alias in the leaf-first mkdir walk; eddb0966cc keep OS path resolution for '..' at the mkdir
  boundary; 35328345d5 anchor named-profile detection to real Hermes homes; deda2c9dc3 accept
  trailing-separator HERMES_HOME spellings; 1cbfee826c another spelling of the default home is still
  the default profile; c402bcf1d8 a stored <root>/profiles/<name> home names its profile.
- Root cause pattern: layout is read lexically (`p.parent.name == "profiles"`, `normpath`) at many
  sites, while the OS resolves `..` after symlinks. Each fix moves one more site onto a shared helper
  (`profile_layout_root`, `_apply_pardir`); the rest stay lexical.
- Lives in: `hermes_constants.py:_apply_pardir` (L115), `profile_layout_root` (L145), `_hermes_root_of`
  (L134), `profile_name_for_home` (L404), `named_profile_home` (L388);
  `hermes_cli/profiles.py:profile_root_for_env_home`; `hermes_cli/_startup_fast.py:container_mode_may_be_active`
  (L161, still `os.path.normpath`, lexical).
- Property test: Hypothesis. Generate a temp tree: a root R with `profiles/{a,w}`, plus random
  symlinks (root alias, `profiles/` alias under another name, profile alias, a link inside R whose
  target is a profile). Generate spellings by random walks: insert `x/..` pairs, `.`, doubled and
  trailing separators, swap any prefix for a link that points at it. For each spelling S set
  HERMES_HOME=S and compute `(realpath(get_default_hermes_root()), profile_name_for_home(S))`.
  Assert it equals the answer for `realpath(S)`.
- Formal model candidate: no (pure function over a filesystem graph).
- Counterexample in baseline: confirmed. `python3 scripts/spell.py` (custom root), 3 of 14 spellings
  fail: `P/w` (P -> R/profiles) gives root=`P/w`, name=`default` (expected `w`); `P/a/../w` gives
  root=`P/a/../w`, still holding `..`, name=`default`; `R/profiles/lnk` (lnk -> w) gives name=`lnk`:
  one home, two live profile names, both listed. 770108ef16 accepts the first two as a trade-off; the
  third is not mentioned anywhere.
- Design that removes it by construction: parse HERMES_HOME once at entry into a frozen `HomeRef(root_real,
  name, spelling)` built from `realpath`. Every layout question reads fields. No other code calls
  `.parent.name`.

## PP-02: home identity keys are cached or normalized inconsistently
- Invariant: `key(a) == key(b)` iff a and b are the same directory *now*. Locks, registries,
  plugin managers and caches keyed by a home never alias two homes and never split one.
- Recurrence: 16 / 9. 2026-08-23 .. 2026-12-09.
  b022996485 key skin baselines by resolved home so symlinked spellings share one; 0c36f541e0 homes
  sharing one auth.json through symlinks take the same lock; f102b16c1f reuse the canonical _path_key
  for cross-profile folder merge; 798d5c3c68 chain normpath before normcase; 490db5fd6b key a relative
  home by the directory it names now; 7c3cb4345b the same-folder check resolves symlinks; 8267406bfb a
  retained tree's session cwd matches under Windows path identity; 1cbfee826c.
- Root cause pattern: some sites compare `Path ==`, some `resolve()`, some `normcase(abspath)`, some
  the cached `hermes_home_key`. 490db5fd6b fixed relative-path aliasing at one caller (plugins). The
  cache that causes it is still keyed by raw text.
- Lives in: `hermes_constants.py:hermes_home_key` (L255, `_HOME_KEY_CACHE` keyed on `str(path)`);
  `_norm_home_path` (L865); `hermes_cli/profiles.py:profile_matches_home` (L470).
- Property test: Hypothesis RuleBasedStateMachine. Rules: `chdir(d)`, `set HOME`, `retarget symlink`,
  `mkdir`, `key(spelling)`. Model: the key is `normcase(realpath(expanduser(spelling)))` evaluated at
  call time. Assert that every `key()` call equals the model.
- Formal model candidate: no.
- Counterexample in baseline: confirmed. `python3 scripts/homekey.py`: `hermes_home_key('rel')` from
  cwd a then cwd b returns `.../a/rel` both times; after `link` is retargeted x -> y it still returns
  `.../x`; `'~/.hermes'` under HOME=h1 then h2 returns `h1/.hermes` both times. Reachable through a
  relative HERMES_HOME or bound override; `current_scope_key()` calls it on every ToolRegistry lookup.
- Design that removes it by construction: keys are computed once, from an absolute `HomeRef` (PP-01),
  at the point where the home is bound. No path-text cache.

## PP-03: a deleted or renamed profile home is brought back by a stale writer
- Invariant: after `delete(p)` or `rename(p→q)`, no operation other than `create/import/install(p)`
  or a backup restore makes `profiles/p` exist again.
- Recurrence: 74 / 14. 2026-08-20 .. 2026-12-09.
  7e34522454 tombstone deleted named profiles so logging cannot resurrect them; 76d21f93d2 a served turn
  never recreates an archived profile home; 9085ef967c sweep the remaining pre-write mkdirs under the
  deleted-profile guard; 998d5f01f6 the home-directory boundary never re-creates a named profile home;
  054f33c1df home initialization never recreates a moved named home; bbf1221567 refuse a stale writer's
  mkdir of a deleted or renamed profile home; 31a161a6d2 plugin cache and state writers never
  recreate...; 4fc866bae7 platform adapters never recreate...; be5f7c0cfd recording a finished delete
  never re-creates a cleared tombstone; b64843937c.
- Root cause pattern: any `mkdir(parents=True)` under a stale home re-creates it. The guards were
  added one writer family at a time. They ended in a process-wide `os.mkdir` audit hook that is itself
  lexical and best effort.
- Lives in: `hermes_constants.py:_refuse_retired_profile_home` (L534), `mkdir_under_hermes_home`
  (L602), `mark_named_profile_deleted` (L509), `hermes_cli/profiles.py` create/delete/rename.
- Property test: Hypothesis RuleBasedStateMachine over one root. Rules: create(n), delete(n),
  rename(n,m), import(n), and a stale writer that holds a home bound before delete and does
  `mkdir_under_hermes_home(home/sub)`, `os.makedirs(home/x)`, `Path(home).mkdir(parents=True)`, in a
  random path spelling (`..`, case, trailing `/`). Invariant after every step: `exists(profiles/n)`
  implies that n was created more recently than it was deleted or renamed away.
- Formal model candidate: yes. Variables: `dirs: Name -> {absent, live, shell}`, `tomb: Name ->
  {none, incomplete, deleted}`, `writers: set of (Name, epoch)`, `epoch: Name -> Nat`. Actions:
  Create, DeleteStart, DeleteFinish, Rename, StaleMkdir, Restore. Also check that the tombstone is
  never cleared by DeleteFinish after a concurrent Create (be5f7c0cfd).
- Counterexample in baseline: suspected. The hook's fast path is `if "profiles" not in path: return`
  (L559) and the parent check is `basename(parent) != "profiles"` (L567). Both are case-sensitive.
  On Windows (NTFS) and macOS (APFS), which are case-insensitive by default,
  `os.mkdir("<root>/Profiles/<deleted>")` skips the guard and creates the deleted home. This was not
  run: the brief forbids writing outside `_refs`, and this host has no case-insensitive filesystem
  there. The docstring already lists dir_fd, a symlinked `profiles/` and TOCTOU as uncovered.
- Design that removes it by construction: writers never hold a path. They hold a `ProfileHandle`
  with a generation number, and every write is `handle.open(rel)`, which checks the generation under
  the profile lock. Delete bumps the generation. No global mkdir hook.

## PP-04: profile-name grammar applied differently at each gate
- Invariant: for every string s, every gate (`-p`, `--profile=`, `get_profile_dir`, listing filters,
  alias, sticky `active_profile`, WS/RPC params) makes the same decision: reject s, or map it to the
  same canonical id and the same directory.
- Recurrence: 142 / 10. 2026-04-15 .. 2026-09-20.
  dcbc15252c reject non-string profile names instead of coercing; 2770f93064 reject traversal-shaped
  profile names in get_profile_dir; 11183e8332 validate custom alias names to prevent path traversal;
  a31477dabb normalize profile IDs for Kanban assignees; ae40fca955 keep validate_profile_name strict;
  callers normalize first; 348568ddaf hoist the profile-id grammar into hermes_constants.PROFILE_ID_RE;
  98bfbb2b25 profiles named dashboard, serve or webapp get their wrapper alias; 21cd3a3fc0 use
  get_active_profile_name() for /profile; a33c63b9f8 honour active_profile when HERMES_HOME points to
  hermes root.
- Root cause pattern: one regex, but callers mix `.match` and `.fullmatch` (`$` accepts a trailing
  `\n`). Some strip and casefold first, some do not. The sticky file has five readers with different
  decoding.
- Lives in: `hermes_constants.py:PROFILE_ID_RE` (L451); `hermes_cli/profiles.py:normalize_profile_name`
  (L372), `validate_profile_name` (L400), `get_profile_dir` (L443), `_iter_named_profile_dirs` (L486),
  `get_active_profile` (L1943); `hermes_cli/_parser.py` (L466, `--profile=` is unvalidated at L471);
  `hermes_constants.py:_warn_profile_fallback_once` (L218, `utf-8`, no `-sig`), `profile_cli_selector`
  (L838, `utf-8-sig`); `hermes_cli/_startup_fast.py:active_profile_may_override_home` (L136).
- Property test: Hypothesis. Generate s from `text()` plus adversarial pieces (`\n`, BOM, `..`, `/`,
  upper case, surrounding whitespace, `Default`, 64/65 chars, a non-str). Run every gate. Assert all
  of them accept with the same canonical id, or all reject. Then write s to `active_profile` (with or
  without a BOM or CRLF) and assert that every reader returns the same name.
- Formal model candidate: no.
- Counterexample in baseline: confirmed, twice. (1) `PY scripts/roster.py`: dir `profiles/'bad\n'`
  with config.yaml. `list_profile_names()` returns `['default', 'bad\n', 'work']` (`.match` accepts
  it), but `get_profile_dir('bad\n')` is `profiles/bad` and `profile_exists('bad\n')` is False: a
  listed profile can't be opened. (2) `active_profile` saved by Windows Notepad (BOM + `default`),
  HERMES_HOME unset: `get_hermes_home()` prints `[HERMES_HOME fallback] ... active profile is
  '\ufeffdefault' ... will land in the wrong profile`, while `profile_cli_selector()` in the same
  process returns `''` (reads it as default).
- Design that removes it by construction: a `ProfileId` newtype with one `parse(str) -> ProfileId |
  Error` (fullmatch, NFC, strip, casefold) used at every ingress. Directory enumeration yields
  `ProfileId.parse(entry.name)` and drops the failures. One `read_sticky()` function.

## PP-05: "which directories under profiles/ are profiles" re-implemented per enumerator
- Invariant: every enumerator (`profile list`, plugin dependency homes, bots roster, plugin sibling
  scan, backup, gateway status, `/api/profiles` fallback, cron targets) returns the same set of
  profiles for the same `profiles/` tree.
- Recurrence: 32 / 9. 2026-06-05 .. 2026-12-09.
  19e984ae2a a profiles/ dir without an identity file is not a profile; 30bde46510 dangling symlink
  markers count as identity; 4346cdcdc2 keep tombstoned profiles out of the name-only listing;
  4764513d70 keep tombstoned dirs out of the /api/profiles fallback roster; f1d3afb151 skip 'default'
  in named profiles scan; af2dc685fc honor tombstones in exists/backfill; e879c309be /api/profiles
  names profiles whose delete did not finish; 4590ef8b58 vanished skill dirs no longer abort
  enumeration.
- Root cause pattern: about 10 copies of `iterdir()` + `name != "default"` + `PROFILE_ID_RE.match` +
  `named_profile_is_live`. Each copy drifts: some lowercase the name, some skip the identity check,
  some skip the tombstone check.
- Lives in: `hermes_cli/profiles.py:_iter_named_profile_dirs` (L486); `pm/plugins_state.py:dependency_homes`
  (L173); `bots/roster_probe.py:_roster` (L85); `hermes_cli/plugins.py:_profile_names_beside` (L418);
  `hermes_cli/backup_keep_host.py:345`; `hermes_cli/backup.py:1637`; `hermes_cli/gateway.py:2746`;
  `gateway/platforms/base.py:_profile_dirs` (L801, accepts any dir).
- Property test: Hypothesis. Generate `profiles/` trees: names from {valid, Upper, `.hidden`,
  `default`, `bad\n`, staging-like}, an identity marker from {none, empty .env, config.yaml, dangling
  symlink}, a tombstone from {none, incomplete, deleted}, and dir vs symlink-to-dir. Assert that all
  enumerators return equal sets, each equal to a single reference predicate.
- Formal model candidate: no.
- Counterexample in baseline: confirmed. `PY scripts/roster.py`: `list_profile_names` and bots
  `_roster` return `{bad\n, work}`; `PluginManager._profile_names_beside(work)` returns `{Upper, bad\n,
  ghost}`, counting an uppercase dir and a marker-less ghost that every other enumerator rejects
  (`get_profile_dir('Upper')` is `profiles/upper`, unreachable on a case-sensitive filesystem).
- Design that removes it by construction: one `ProfileStore.list(include=Live|Incomplete)` returning
  `ProfileHandle`s. Every other module gets profiles only from it.

## PP-06: paths frozen at import or read from the process env leak the launch profile
- Invariant: inside a bound profile scope, every Hermes path a function returns is under that
  scope's home, whatever profile the process launched with.
- Recurrence: 25 / 11 (the broader "profile scope" subject grep has 185 hits, shared with the gateway
  slice). 2026-02-26 .. 2026-09-28.
  437ec17125 respect HERMES_HOME in all remaining hardcoded ~/.hermes paths; 59f2b228f7 respect
  HERMES_HOME for protected .env write-deny path; dfe512c58d route achievements plugin + profile-tui
  through HERMES_HOME; 10e60060d9 resolve import-time path globals per-call to honor profile override;
  1f1d346ced resolve WhatsApp media-path cache roots per-call; 09af0a8c1d propagate profile context
  across thread/executor boundaries; 93d0dba281 HERMES_HOME-blind path sites resolve through
  hermes_constants; 3baf4c2cb3 side-thread asyncio.run workers keep the caller's profile scope;
  3fdb3cb84c log to the active profile home, not the import-time freeze; 12ca697015.
- Root cause pattern: module constants like `X = get_hermes_home() / ...` are still present, kept
  as a test seam (`X if X != X_AT_IMPORT else get_hermes_home()/...`). Threads and executors drop the
  contextvar.
- Lives in: `gateway/mirror.py:18`, `gateway/hooks.py:24`, `gateway/sticker_cache.py:17`,
  `gateway/platforms/base.py:740-756` (`MEDIA_DELIVERY_SAFE_ROOTS` from the launch home),
  `cron/jobs.py:95`, `cli.py:338`, `run_agent.py:96` (no reader found).
- Property test: Hypothesis. Generate launch home L and bound home B≠L. For every exported
  path-producing function (taken from a registry, not a hand list), call it under
  `bind_profile_scope(B)`, also inside a `ThreadPoolExecutor` and an `asyncio.to_thread` hop. Assert
  that the result is under B and not under L.
- Formal model candidate: no.
- Counterexample in baseline: none found (remaining constants sit behind the `_AT_IMPORT` seam or are allow roots only).
- Design that removes it by construction: no module-level path values. Paths come only from the
  `HomeRef` passed in (or bound), and the thread and executor helpers copy the context.

## PP-07: ad-hoc "is P inside R" checks
- Invariant: `inside(p, r)` iff `realpath(p)` equals `realpath(r)` or lies below it, for every r,
  including `/`, `C:\`, UNC roots, trailing separators, mixed separators, case variants on
  case-insensitive hosts, and symlinks.
- Recurrence: 61 / 10. 2026-09-28 .. 2026-12-10.
  e09d728b80 keep one separator in the containment prefix for a root directory; 66faa8cfc4 treat
  backslash as a path separator in the Web API path check; 7b64eb2db5 keep sync-back writes inside
  the mapped host directory; b26a949222 refuse path traversal in the static file servers;
  2402fd8707 keep dashboard git diff routes inside the repository; 00a0434010 skip project context
  files that resolve outside the project; 2ee27671cd never contain context files by a root at or
  above $HOME; 8c80fc6b40 /init reads AGENTS.md only when it resolves inside the project;
  d8fdbe8a54 keep config-selected plugin names inside their plugin root; 7c3cb4345b.
- Root cause pattern: more than 30 hand-written `x == root or x.startswith(root + os.sep)` sites (grep
  in the baseline). Each picks its own resolve/normcase policy. `root + sep` doubles the separator
  when root is a filesystem root.
- Lives in: `agent/file_safety.py:_is_under` (L117), `persistence/sqlite/_state/common.py:path_is_under`
  (L401), `hermes_cli/archive_safe.py:_inside` (L115), `agent/redact_hermes_home.py:27`,
  `tools/file_tools_write_guards.py:257`, `hermes_cli/worktree_gc.py:195`, `agent/lsp/manager.py:768`, ...
- Property test: Hypothesis. Generate root r (including `/` and a deep path) and a relative tail
  (including `..`, `.`, empty, sibling-prefix `r2`, symlinks in a temp tree). Run every helper on
  str and on Path inputs. Assert each equals the `os.path.commonpath`-on-realpath oracle.
- Formal model candidate: no.
- Counterexample in baseline: confirmed. `_is_under("/tmp/x", "/")` is False but
  `_is_under(Path("/tmp/x"), Path("/"))` is True (one helper, opposite answers by input type);
  `path_is_under(Path("/tmp/x"), Path("/"))` is False. End to end: `HERMES_WRITE_SAFE_ROOT=/ PY -c
  '...is_write_denied("/home/dev/workspaces/_refs/tmp/pp/x.txt")'` gives `True` (every write refused
  as `safe_root`); with `=/home` it gives `False`. `C:\` on Windows behaves the same.
- Design that removes it by construction: one `is_within(path, root, *, resolve: bool) -> bool` on
  `commonpath` over normalized absolute paths. Lint-ban `startswith(... + os.sep)`.

## PP-08: archive import/export lets a member or link escape or follow a link
- Invariant: extracting any archive writes nothing outside the destination, never writes through a
  link, and every created symlink resolves inside the destination. Export never pulls in a file
  through a link.
- Recurrence: 32 / 10. 2026-03-31 .. 2026-12-06.
  0f2ea2062b validate tar archive member paths on import; 51c1d2de16 stage profile imports to prevent
  directory clobbering; 46d8b5dadf reject symlinks in distributions; 5e5d137e7f import a profile
  archive that contains symlinks; 9c0a33ee20 resolve archive links after extraction; 276469fc5d export
  installer links as relative links; 2b68fbc04c rewrite absolute links in the tar header; links need
  real parent dirs; 84e4a52ad7 prevent extra_files staging writes from following symlinks or drive
  prefixes; 1b51f8260b reject link members in rollback's no-tar-filter fallback; 4d4cffd118.
- Root cause pattern: each archive consumer (profile import, distributions, kanban transfer, curator
  rollback, skills, update zip) has its own extractor and its own link policy.
- Lives in: `hermes_cli/archive_safe.py:safe_extract_targz` (L163), `_create_archive_symlinks` (L104),
  `archive_root_dirs` (L198); `hermes_cli/update_cmd_zip.py:361`; `hermes_cli/profile_distribution.py`.
- Property test: Hypothesis. Generate tar member lists (dir/file/symlink/hardlink/device; names
  with `..`, absolute, drive, backslash, NUL, top-level vs nested; link targets relative or absolute,
  pointing through other links, in any order). Extract into a fresh dir inside a sentinel parent.
  Assert: either it raises, or (the set of inodes outside dest is unchanged, and every symlink's
  realpath is under dest).
- Formal model candidate: no.
- Counterexample in baseline: confirmed at the helper level. `python3 scripts/tarlink.py`: archive
  `prof/`, `prof/config.yaml`, top-level symlink `evil -> ../../../../../../../etc` extracts with
  `allow_symlinks=True`; `stage/evil` resolves to `/home/etc`, outside dest. A top-level link is its
  own root, so the moved-root check compares the link with itself (L141-147), and `archive_root_dirs`
  ignores top-level non-dirs. No user impact found: import publishes only `staging/<root>`.
- Design that removes it by construction: one extractor that refuses every top-level non-directory,
  creates entries with `O_NOFOLLOW`/`dir_fd` relative to an open dest fd, and has a single link policy.

## PP-09: Windows, WSL and MSYS path translation disagree with each other and with the OS
- Invariant: every translator maps the same Windows path to the same POSIX path, or refuses it.
  Drive-relative (`C:foo`), long-path (`\\?\`), UNC and distro-root forms are either translated
  exactly or refused, never silently turned into a different absolute path. `to_win(to_posix(p))`
  returns p after normalization.
- Recurrence: 56 / 11. 2026-05-03 .. 2026-11-20.
  c2d6b385f1 terminal drain and cwd path conversion for native Windows; d1ad9a0f5d rewrite native drive
  paths to /c/ form for bash file ops; f2fcf89c1f bash-safe snapshot paths; bb504a2e14 every Windows drive
  letter is a host cwd, not just C:; 5e8d25d7e7 --in accepts Git Bash / MSYS-style paths; 7bc9956660
  normalize Windows manifest paths in WSL; 8211bb96ed keep single-letter WSL dirs on the bridge;
  6238418fb7 accept the /E:/ drive spelling; 7790bb77ab reject colon-relative shell paths, collapse
  repeated separators; 488aaefb1b keep a colon after /mnt/ or /cygdrive/ on the POSIX side.
- Root cause pattern: there are three or more regex translators (Python `windows_path_to_wsl`,
  `wsl_unc_path_to_posix`, `_windows_to_msys_path`, plus the desktop TS `wsl-path-bridge.ts`), each
  with its own edge cases. The TS side was fixed for colon-relative paths (7790bb77ab) and the Python
  side was not.
- Lives in: `hermes_constants.py:windows_path_to_wsl` (L1529), `wsl_unc_path_to_posix` (L1535),
  `translate_cwd_for_wsl_backend` (L1542); `terminal_backends/local.py:_windows_to_msys_path` (L192);
  `apps/desktop/electron/wsl-path-bridge.ts:wslPosixToWindowsAccessible`, `shellDriveToNativePath`.
- Property test: Hypothesis (Python) plus fast-check (TS) over a shared generator: drive letter in
  any case, separators in any mix, a `\\?\` / `\\?\UNC\` / `\\wsl$\` / `\\wsl.localhost\` prefix, a
  distro name, a tail with or without a trailing sep, and the bare `C:` and `C:foo` forms. Assert
  that all translators agree, that `ntpath.isabs(p)` matches whether a translation exists, and that
  the round trip holds.
- Formal model candidate: no.
- Counterexample in baseline: confirmed (pure functions, `PY` with `_IS_WINDOWS=True`).
  `_windows_to_msys_path("C:foo")` returns `/c/foo` (drive-relative made absolute at the drive root);
  `windows_path_to_wsl("C:foo")` returns None. `wsl_unc_path_to_posix` maps `\\wsl$\Ubuntu\` to `/`
  but `\\wsl.localhost\Ubuntu` (no trailing `\`) to None, so `translate_cwd_for_wsl_backend` passes
  the raw UNC through as the cwd. None of the three translates `\\?\C:\...` or `\\?\UNC\...`.
- Design that removes it by construction: one parsed `WinPath(kind=drive|drive_rel|unc|device|wsl,
  ...)` type with total `to_wsl`/`to_msys` functions. The TS bridge is generated from the same
  table, or tested against the same corpus.

## PP-10: path comparisons ignore filesystem case-insensitivity
- Invariant: on a case-insensitive volume (Windows, default macOS, WSL drvfs), every allow, deny,
  identity and layout decision is unchanged by changing the case of the input path.
- Recurrence: 24 / 9. 2026-08-17 .. 2026-12-09.
  4166d618e0 casefold credential deny checks on macOS and Windows; 7b958386d9 casefold home credential
  deny for @file refs; 5a67d908d4 casefold the resolved-path credential-store check; 7d7a9705bf
  casefold project .env basenames in the read deny; 283c16e32b match pruned skill trees
  case-insensitively in sync-back; 5503cd0286 handle case-only rename spelling on case-insensitive
  filesystems; 30746a94f4 stop email mappings colliding on case-insensitive filesystems; 8267406bfb;
  798d5c3c68.
- Root cause pattern: `PosixPath.__eq__`, `str.startswith` and `name == "profiles"` are
  case-sensitive even on macOS, and `os.path.normcase` is a no-op there. Each check added casefolding
  separately.
- Lives in: `hermes_constants.py:named_profile_home` (L388), `_refuse_retired_profile_home` (L559/567),
  `profile_name_for_home`; `hermes_cli/profiles.py:profile_matches_home` (L481); `agent/file_safety.py:deny_key`.
- Property test: Hypothesis, run under `@pytest.mark.platforms("darwin","win32")` on a real
  case-insensitive volume. Generate a path and a random case mask. Assert that every
  classifier (layout, deny, containment, identity) gives the same answer for both spellings.
- Formal model candidate: no.
- Counterexample in baseline: suspected. `profile_name_for_home("~/.hermes/Profiles/Work")` matches
  `profiles` lexically and macOS `resolve()` keeps case, so it returns None where the OS opens `work`;
  plus the PP-03 guard bypass. Not runnable: no case-insensitive filesystem inside `_refs`.
- Design that removes it by construction: identity comes from `(st_dev, st_ino)` or `samefile`
  rather than from text. Layout is parsed once from the realpath (PP-01). Text comparisons go
  through one `fold()` keyed to a per-volume case-sensitivity probe.

## PP-11: `~` and HOME mean different homes at different sites
- Invariant: for a given task, `~` in a file-tool path, in terminal.cwd, in a subprocess's HOME and
  in agent-visible text all name the same directory (the sandbox home when hosted, the profile home
  in profile mode, otherwise the real account home), whatever the separator (`~/` vs `~\`).
- Recurrence: 69 / 10. 2026-03-09 .. 2026-11-12.
  5212644861 prevent shell injection in tilde-username path expansion; b072737193 expand tilde in
  vision_analyze local file paths; 80e474f11f expand shell tilde in terminal.cwd before subprocess;
  15880da8bb resolve tilde using profile home for file operations; 83fb8ec277 preserve remote tilde
  cwd; 64dae92c5f a hosted TERMINAL_CWD of ~ is the sandbox's home; eaccbaef94 a bound profile's
  home_mode decides its subprocess HOME; 08d73dae37 resolve the user systemd unit dir from the
  account home, not profile HOME; caa88a0efb; 722331a57d.
- Root cause pattern: there are four notions of home (process `HOME`, real/account home, profile
  `HERMES_HOME/home`, sandbox home). 118 `expanduser(` calls in `tools/` + `agent/` pick one
  implicitly.
- Lives in: `terminal_backends/workspace_paths.py:_expand_tilde` (L33); `hermes_constants.py:get_subprocess_home`
  (L950), `get_real_home` (L911), `_account_home` (L88), `display_hermes_home` (L813).
- Property test: Hypothesis. Generate the home mode (auto/real/profile/aliases), container yes/no,
  hosted yes/no, `HOME` equal to the profile home or not, and a path from {`~`, `~/x`, `~\x`,
  `~user/x`}. Assert that `_expand_tilde(p)` equals `join(get_subprocess_home() or HOME, rest)` and
  that `display_hermes_home()` expands back to the same directory.
- Formal model candidate: no.
- Counterexample in baseline: suspected (Windows only). `_expand_tilde` uses the profile home only for
  `"~"` or `"~/"` prefixes (L50); on Windows `~\notes.txt` falls to `os.path.expanduser` (USERPROFILE),
  so with `TERMINAL_HOME_MODE=profile`, `~/notes.txt` and `~\notes.txt` name different files.
- Design that removes it by construction: one `TaskHome` value resolved when the task binds. Every
  `~` expansion is `task_home.expand(p)`, which parses both separators. Lint-ban bare
  `os.path.expanduser` outside it.

## PP-12: bare program names resolve through the cwd or relative PATH entries
- Invariant: resolving a bare program name never returns a file from the cwd unless PATH explicitly
  lists `.`. A relative or empty PATH entry resolves against the *child's* cwd, the same way at every
  call site and on every Python version.
- Recurrence: 20 / 11. 2026-09-20 .. 2026-12-09.
  a6f5350894 stop bare program names resolving through the working directory; e9b2a6f0eb the
  cwd-search switch reaches MCP children; eb8c9d570b / c8605c8f67 / 07d987d7ff the Python 3.11 which
  wrapper (three successive fixes); 40f827fa83 empty PATH entries do not resolve from the cwd;
  d8e6cfa2b3 resolve relative PATH entries against child cwd in the CLT git guard; 3f1e2414f0 keep a
  colon in the child cwd inside one PATH entry; bcee30e5ab; 6db85489b2; 85564321be route every
  bare-bash spawn through _find_bash.
- Root cause pattern: lookup semantics differ between `CreateProcess`, `shutil.which` on 3.11 and
  on 3.12, and the git/MCP launchers. Hermes re-implements a 3.11 → 3.12 shim.
- Lives in: `hermes_bootstrap.py:_which_skipping_cwd` (L304), `disable_cwd_executable_search` (L345);
  `tools/mcp/transport.py:997`; `hermes_platform/resolver/git.py`.
- Property test: Hypothesis with a model. Generate a fake tree (cwd, PATH entries that are absolute,
  relative, `.`, empty, duplicated, with case variants), PATHEXT, and a cmd with or without an
  extension. Compare `_which_skipping_cwd` against a reference model of 3.12's
  `NoDefaultCurrentDirectoryInExePath` semantics. Run on win32 only.
- Formal model candidate: no.
- Counterexample in baseline: none found (reasoned through L313-331; not executed on Windows).
- Design that removes it by construction: every spawn goes through one resolver that returns an
  absolute path from an explicit search list. Children are spawned with that absolute path, so the
  OS lookup is never consulted.

## PP-13: home and secret-file permissions are lost on some write path, or applied through a link
- Invariant: after any Hermes operation (write, atomic replace, clone, import, export, restore,
  elevated Windows mkdir), credential files are owner-only (0600 / user-only ACL), and no chmod/ACL
  change lands on an inode outside the Hermes home.
- Recurrence: 73 / 12. 2026-09-13 .. 2026-12-07.
  9b6dcad91d writers that published through mkstemp keep NEW files at 0600; 924004b1d7 fail closed on
  symlinked state.db paths and pin the chmod inode; 2f23ce707c --clone-all copies .env owner-only;
  52eaaa857c imported .env owner-only; 0d9e2c3cfa profile import and snapshot restore narrow archive
  file modes; b26de73581 convert a linked .env through a fresh temp file; b6cfdb1059 elevated ACL grants
  never follow a junction or link out of the home; 5f4defcad0 the icacls fallback refuses every link in
  the subtree; e336eaaca4 a recreated dir gets the elevated grant again; 9282fc1013 atomic saves chmod
  by handle; 6e1a8e057a.
- Root cause pattern: there are many write primitives (copy2, copytree, tar extract, mkstemp+replace,
  write_text), each with its own mode handling, and chmod-by-path follows links.
- Lives in: `hermes_constants.py:apply_secure_dir_policy` (L1144, `os.chmod(path, mode)` follows a
  symlink), `ensure_private_store` (L1188), `secure_parent_dir` (L844); `hermes_dir_acl.py:grant_user_access`
  (L290), `make_user_dir` (L422); `hermes_cli/archive_safe.py:194`.
- Property test: Hypothesis RuleBasedStateMachine on a temp home containing symlinks to an outside
  sentinel dir. Rules: each public write, clone, import and restore op on generated credential
  names. Invariant: every credential path has mode & 0o077 == 0, and the sentinel's modes and ACLs
  are unchanged.
- Formal model candidate: no.
- Counterexample in baseline: suspected. `apply_secure_dir_policy` chmods by path, so a home subdir
  replaced by a symlink to a shared dir gets its *target* forced to 0700. Not run: the history does
  not say whether following it is intended (a symlinked HERMES_HOME itself should be followed).
- Design that removes it by construction: one `write_secret(handle, rel, bytes)` that creates with
  `O_CREAT|O_EXCL|O_NOFOLLOW, 0o600` relative to the home dir fd, and `fchmod` only. Copy and import
  go through it.

## PP-14: cwd/workdir placeholders and fallbacks decided differently per surface
- Invariant: for a given `terminal.cwd` value, the gateway, the CLI, the TUI, the file tools and
  execute_code all agree on whether it is a placeholder, and resolve it to the same absolute
  directory. A deleted cwd falls back the same way everywhere.
- Recurrence: 133 / 11. 2026-09-21 .. 2026-12-08.
  0a2b653b47 recover a deleted working directory before PM activation; ab8c56c09b recover a deleted
  terminal cwd before the command script is built; dc1cc47dc6 a deleted process cwd no longer crashes
  execute_code or the file tools; ccd0c7775f tolerate deleted working directory; 367ee3dfb4 fall back
  from a cwd deleted inside a sandbox; 8f95f721bf keep the cwd fallback per command; 20ea355f58 treat a
  placeholder terminal.cwd as unset; eb15784002 local sessions start in the launch dir; a9972dc3f9
  profile terminal.cwd beats the desktop's inherited workspace cwd; c222e474cf.
- Root cause pattern: four placeholder sets. `gateway/cwd_placeholder.py:12`,
  `hermes_cli/cli_config_load.py:119` and `tui_gateway/server.py:510` use `{".", "auto", "cwd"}`,
  exact match; `terminal_backends/workspace_paths.py:24` uses `{"", ".", "./", "auto", "cwd"}` after
  `.strip().lower()`.
- Lives in: the four constants above; `gateway/cwd_placeholder.py:resolve_placeholder_terminal_cwd`
  (L15); `terminal_backends/workspace_paths.py:_sentinel_free_abs_cwd` (L144); `agent/runtime_cwd.py`.
- Property test: Hypothesis. Generate terminal.cwd from {placeholders in any case and with
  whitespace, `./`, a relative path, `~`, an absolute path, a deleted dir}. Assert that the gateway,
  CLI, TUI and file-tool resolvers return the same absolute dir or the same "unset".
- Formal model candidate: no.
- Counterexample in baseline: confirmed. `resolve_placeholder_terminal_cwd(configured_cwd=X,
  terminal_backend="local", ...)`: `"."` returns `/home/u` (placeholder); `"./"`, `"AUTO"` and
  `" auto"` come back unchanged, as relative TERMINAL_CWDs resolved against the gateway process cwd.
  The file tools' `_TERMINAL_CWD_SENTINELS` count all four as placeholders, so for those three values
  the terminal and the file tools anchor to different directories.
- Design that removes it by construction: parse `terminal.cwd` at config load into
  `Cwd = Placeholder | Absolute(path)` (and reject relative values). Every surface reads the parsed value.

## Summary

| class | recurrence (grep / placed) | test tool | counterexample |
|---|---|---|---|
| PP-01 home spelling → root/name | 119 / 12 | Hypothesis (generated fs + spellings) | confirmed (`P/w`, `lnk` alias) |
| PP-02 home identity keys | 16 / 9 | Hypothesis RuleBasedStateMachine | confirmed (`hermes_home_key` cache) |
| PP-03 deleted home resurrected | 74 / 14 | Hypothesis RuleBasedStateMachine (+TLA+) | suspected (case-variant `Profiles`) |
| PP-04 profile-name grammar | 142 / 10 | Hypothesis | confirmed (`bad\n`, BOM sticky) |
| PP-05 profile roster predicate | 32 / 9 | Hypothesis | confirmed (plugins sibling scan) |
| PP-06 import-time/env home leak | 25 / 11 | Hypothesis | none found |
| PP-07 containment checks | 61 / 10 | Hypothesis | confirmed (`HERMES_WRITE_SAFE_ROOT=/`) |
| PP-08 archive member/link escape | 32 / 10 | Hypothesis | confirmed, helper-level, no user impact |
| PP-09 Windows/WSL/MSYS translation | 56 / 11 | Hypothesis + fast-check | confirmed (`C:foo`, distro-root UNC) |
| PP-10 case-insensitive FS | 24 / 9 | Hypothesis (darwin/win32) | suspected |
| PP-11 meaning of `~` / HOME | 69 / 10 | Hypothesis | suspected (`~\` on Windows) |
| PP-12 exe lookup via cwd | 20 / 11 | Hypothesis (model vs 3.12) | none found |
| PP-13 secret perms / ACL via links | 73 / 12 | Hypothesis RuleBasedStateMachine | suspected |
| PP-14 cwd placeholders per surface | 133 / 11 | Hypothesis | confirmed (`./`, `AUTO`) |
