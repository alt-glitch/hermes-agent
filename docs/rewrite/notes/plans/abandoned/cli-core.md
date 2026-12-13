# Plan: cli-core (process entry, command table, REPL, slash, setup, profiles, doctor, status, logs, completion, skins)

Lead id `cli-core`, worktree `/home/dev/workspaces/_refs/wt/cli-core`, branch `rw/cli-core`.
Survey `_refs/notes/arch/cli-core.md`. Scratch `_refs/tmp/cli-core-work/`.
A fresh agent resumes from this file plus `git log rw/cli-core`.

## 0. Ground truth before any code (measured, this host)

- Contract check `cli,outputs` on the untouched tree: PASS in 41 s (`_refs/tmp/cli-core-work/check0.txt`).
- Old argparse tree (walked in-process, `_refs/tmp/cli-core-work/scripts/survey_tree.py`): 453 parser
  nodes (405 distinct, 48 alias edges), 56 subparser actions, 15 mutually exclusive groups.
  Only stock action classes (store, store_true/false/const, append, count, help, subparsers).
  2 parser classes (`HermesArgumentParser`, gateway's `_GatewayCommandParser` with `json_verb`),
  2 formatters (`HelpFormatter`, `RawDescriptionHelpFormatter`), 4 custom `type=` callables plus
  int/float/Path, 152 callables in `set_defaults` (handlers; ~15 are closures or lambdas), 2
  defaults that hold the parser itself (`kanban`, `project`). Help text that embeds the home:
  root and chat `--ignore-user-config`, `send` description, `slack manifest`.
- `python -c pass` in the worktree venv: 10 ms, of which the editable-install finder is 7 ms of
  imports in `site` (pathlib, glob, re). That is the floor.

## 1. Core types (data first)

```python
# hermes_cli/cmdtable/spec.py
class Ref:            # "module:attr", imported on first use; callable proxy keeps __name__
class Home:           # a help/description string with {home} filled from display_hermes_home()
@dataclass(frozen=True, slots=True)
class Arg:            # one argparse action
    flags: tuple[str, ...]; dest; action; nargs; const; default; type: Ref|str|None
    choices; required; help; metavar; group: int; inherit: bool   # inherit = carried on relaunch
@dataclass(frozen=True, slots=True)
class Group:          # argument group or mutually exclusive group (title, description, required, parent)
@dataclass(frozen=True, slots=True)
class Sub:            # the subparsers action of a node: dest, metavar, help, title, required, parser_class
@dataclass(frozen=True, slots=True)
class CommandSpec:    # one parser node: path, aliases, help (row in parent), parser kwargs
    path: tuple[str, ...]; aliases; help; description; epilog; usage; formatter; parser_class
    args: tuple[Arg, ...]; groups: tuple[Group, ...]; sub: Sub | None; children: tuple[str, ...]
    defaults: Mapping[str, object]      # set_defaults; handlers are Ref("module:attr")
    needs: frozenset[Need]              # startup work this command requires (below)
class Need(Enum): ENV, LOG, TLS, MAINT, AGENT, PLUGINS, TTY
@dataclass(frozen=True, slots=True)
class Invocation:     # the total argv scan, parsed once at entry
    argv: tuple[str, ...]               # argv with -p/--profile removed
    profile: str | None                 # canonical -p value (validated by the one grammar)
    profile_span: tuple[int, int] | None
    path: tuple[str, ...]               # command path as argparse will select it
    help: bool; version: bool; after_dashdash: tuple[str, ...]
```

The table is plain data: `hermes_cli/cmdtable/table/__init__.py` holds the root node and the
ordered list of top-level rows (name, aliases, help, module); each top-level command's subtree is
its own module (`table/<command>.py`), imported only when that command is selected, listed in a
help page, or completed.

## 2. Modules (job, line budget)

| Module | Job | Budget |
|---|---|---|
| `hermes_cli/main.py` | console entry `main()`; no import-time work; PEP 562 facade for names other subsystems and the frozen updater import | 150 |
| `hermes_cli/entry.py` | startup order: Windows stdio, HERMES_HOME normalize, gateway-run watchdog, install check, Invocation, `--version`, profile gate, `pm`, container probe, per-need init, dispatch | 250 |
| `hermes_cli/cmdtable/spec.py` | types above | 150 |
| `hermes_cli/cmdtable/argv.py` | `scan(argv) -> Invocation`, total; `command_argv`, profile flag scan | 200 |
| `hermes_cli/cmdtable/build.py` | argparse from specs, lazy subparser map (a node's parser is built only when argparse selects it) | 200 |
| `hermes_cli/cmdtable/parser.py` | `HermesArgumentParser` (short unknown-command error), `GatewayCommandParser` | 100 |
| `hermes_cli/cmdtable/table/*` | the command table (data, ~ one line per flag) | data-sized |
| `hermes_cli/cmdtable/handlers_*.py` | the `cmd_*` bodies that lived in `main.py` and closures in `subcommands/*` | moved, then cut |
| `hermes_cli/completion.py` | bash/zsh/fish from the table (no argparse) | 220 |
| `hermes_cli/install_identity.py` | which revision is running, from a stamp; no git at startup | 150 |
| `hermes_cli/status.py` | reads config, auth.json, pool once each | 300 |
| `scripts/cli/extract_command_table.py` | the lever: walks the OLD argparse tree once and writes `table/` | 300 |

Deleted by U2/U3: `hermes_cli/_parser.py` body (facade kept, §6), `hermes_cli/subcommands/` (66
files, 4,942 lines), `hermes_cli/_startup_fast.py`, `main.py`'s parser registration,
`_BUILTIN_SUBCOMMANDS`, the 4 fast launchers, `_parse_cli_args`' speculative double parse.

## 3. Units of work (ordered; each checked before the next)

- [x] U1 plan (this file).
- [x] U2 command table + lazy argparse + new entry. Replaces `_parser.py`, `subcommands/`,
      `main.py` startup and registration. Check: contract `cli,outputs` PASS (444 pages byte for
      byte); bench `--help`, `chat --help`, `config path`. Commit af8a17c8c5. Handlers that
      lived in main.py now sit in topic modules (`chat_cmd`, `model_cmd`, `update_command`,
      `main_dashboard`, `cmdtable/handlers`), not `handlers_*.py`.
- [x] U3 completion from the table. Check: `outputs/completion-*.txt` byte for byte (PASS in
      the same contract run).
- [ ] U2b old tests that import removed internals: port e2e/integration ones, delete unit tests
      of internals that no longer exist (list in the commit).
- [ ] U4 `--version` without git: `install_identity` stamp keyed by cheap file facts (HEAD,
      ref, packed-refs, origin ref, stamp); `-p X --version` takes the same path and creates no
      profile home; update-check cache keyed by the same facts. Check: bench `--version`; strace
      shows 0 `execve` of git on a warm stamp; `-p` test in `tests/integration`.
- [ ] U5 startup maintenance reduced to one stamp comparison (bytecode sweep, update debts,
      boot bootstrap, check_runtime, early recovery, bootstrap torn-update step, venv prepare).
      Coordinate: `cli-services` owns update and writes the stamp on update; `pm` owns
      activation. Check: strace on warm start: no git, no recovery imports.
- [ ] U6 `status` reads config, auth.json and the pool once each, imports no tools/approval,
      no network unless `--deep`, one systemd probe. Check: bench ≤ 150 ms; sha256 of auth
      files unchanged (property test READ-SURFACE).
- [ ] U7 defects: `webapp` built-in (falls out of U2: the built-in set IS the table), `-p
      --version` (U4), phantom `rl` deleted, update-check cache (U4), `--profile=X` validated
      like `-p X` (exit 2).
- [ ] U8 property tests `tests/property/test_cli_*.py` (§5).
- [ ] U9 `hermes_cli.main` stops being a library: `_has_any_provider_configured`,
      `select_provider_and_model`, `PROJECT_ROOT`, session helpers move to side-effect-free
      modules; `main.py` keeps a lazy facade (§6).
- [ ] U10 skins as data files: 9 built-ins become `hermes_cli/skins/*.yaml`, one loader.
- [ ] U11 slash: one registry, one dispatcher shared by REPL, TUI and messaging; CLI owns the
      registry and rendering. Location coordinated with `gateway` and `rpc` (§7).
- [ ] U12 pre-gateway local fallbacks in the REPL deleted after `git log` confirms the REPL
      always runs as a gateway client.
- [ ] U13 REPL as objects with a `TurnState` enum and a modal stack instead of 21 mixins.
- [ ] U14 bare `hermes` to first prompt ≤ 250 ms (after U11-U13).
- [ ] U15 measurements, loc rows, ruff/ty, report.

## 4. Contracts and how each is tested

| Contract | Test |
|---|---|
| 444 help pages, order, exit codes of `--help` | `capture.py check --only cli`; property: every table row's page equals its golden page |
| completion scripts, outputs | `capture.py check --only outputs` |
| `-p` anywhere before `--` and outside `mcp add --args`; `--profile=X`; sticky file rules (supervisor, s6, Desktop SSH exemptions; recovery commands) | property tests + `tests/integration/test_cli_profile_gate.py` (real subprocess, temp HERMES_HOME) |
| `--version` 5 lines + update line | integration test on a temp home, stamp present and absent |
| exit codes (handler int, 2 bad -p, 1 missing profile, 78, 130) | integration tests through the `hermes` command |
| unknown command: 3-line error, Did you mean, plugin install hint | golden + integration |
| slash names, aliases, retired names | property: registry snapshot equals the 91-command golden list captured from the old registry |
| skin YAML format | integration: every built-in loads through the user-skin loader |

## 5. Bug classes encoded (Hypothesis, `tests/property/`)

- `test_cli_argv.py` ARGV-TOTAL: `scan()` never raises on any argv; its command path equals the
  path argparse (full tree built from the table) selects, for generated argv mixing flags, flag
  values, abbreviations, `--`, `-p` and command words.
- `test_cli_profile_flag.py` PP-04 at the `-p` and sticky gates: every placement of `-p NAME`
  before `--` (and spelling `--profile NAME`, `--profile=NAME`) selects the same profile and
  leaves the same remaining argv; every gate (`-p`, `--profile=`, sticky file with BOM/CRLF/
  whitespace/case) accepts with the same canonical id or rejects. Counterexample from the old
  code as `@example`: `--profile=Bad!` exits 1 while `-p Bad!` exits 2.
- `test_cli_help.py` HELP-GOLDEN: for every table node, the rendered `--help` equals
  `contracts/cli/<page>` (after the harness normalisation).
- `test_cli_home_paths.py` PP-06: inside a bound profile, every path the CLI derives (history,
  pastes, skins, logs) is under that profile's home.
- `test_cli_read_surface.py` READ-SURFACE-DIVERGENCE: `status` (and doctor's credential row)
  leave `auth.json` and token files byte-identical, for generated auth stores.
- `test_cli_slash.py` SLASH-ONE-DISPATCH: for every registered name and alias, the REPL, TUI and
  gateway resolve to the same handler; retired names give the same notice everywhere.
- T23 (TUI chip order) belongs to `ui-tui` code (`tui-web` lead); the classic REPL's paste
  collapse is the CLI analogue: `test_cli_paste.py` asserts the submitted text equals the draft
  with every `[Pasted text #N]` placeholder expanded in on-screen order.

Each is run against a deliberately broken variant before it is kept (evidence in the report).

## 6. Facade kept for other subsystems

As built (U2): every in-tree caller was repointed at the real module, so the only facades left
serve the frozen old-updater surface (`tests/compat/old_updater_surface.json`), which a shipped
updater imports after a checkout swap and which this tree cannot change:

- `hermes_cli._parser`: `command_argv` only, served by an `_EXPORTS` table from
  `hermes_cli.cmdtable.argv`.
- `hermes_cli.main`: `main()` plus the frozen `hermes_cli.main::*` names, served lazily by
  `__getattr__` from an `_EXPORTS` table (`scripts/audit-old-updater-imports.py` resolves the
  table statically). Importing `main` imports nothing else.

## 7. Coordination

- `cli-services` (update, gateway service, kanban, web, plugins): their parsers move into the
  table with everyone else's; their handlers stay in their modules and the table names them by
  `module:attr`. Handlers that lived in `main.py` for their commands (`cmd_update`,
  `cmd_dashboard`, `cmd_gateway`, …) move to `hermes_cli/cmdtable/handlers_services.py`; they may
  move them into their own modules and repoint the table row. The install stamp (U4/U5) is
  written by `hermes update` and the installers: `install_identity.write_stamp()` is the one
  writer they call. Their per-module parser builders (`kanban_parser.build_parser`,
  `projects_cmd.build_parser`, `portal_cli.add_parser`, `send_cmd.register_send_subparser`) stop
  being called by the CLI; if nothing else calls them they delete them.
- `kernel` (`hermes_core.home`): until it lands, the profile gate calls today's
  `hermes_constants` and `profiles.resolve_profile_env`; after the merge it calls
  `hermes_core.home.resolve(environ, argv_profile)` and nothing else.
- `kernel-config`: config reads at startup go through one call (`effective config` once);
  `status` uses whatever `ConfigStore.load()` becomes.
- `gateway`, `rpc`: slash registry location. Proposal: the registry and `CommandDef` stay in
  `hermes_cli/commands.py` (layer 4, imported by all three surfaces); a pure dispatcher
  `resolve(name) -> CommandDef | Retired | Unknown` lives beside it; each surface renders.
- `model` lead: `_has_any_provider_configured` has 5 copies; I move the CLI's copy out of
  `main.py` unchanged and leave unifying the predicate to them.

## 8. Decisions

1. The command table is generated ONCE from the old argparse tree by a committed script and is
   hand-edited after that; argparse still renders help, so wrapping by `COLUMNS` and every
   argparse message stay byte-identical. argparse is built only for the selected path.
2. `--help` on any command does no startup work beyond resolving the home (help text names it):
   no dotenv, logging, truststore or maintenance. Container mode still forwards it.
3. `.dirty` in a git checkout's version string reflects the tree when the stamp was computed; a
   HEAD move recomputes it. Editing tracked files without a commit no longer flips `--version`
   to `.dirty` until the next HEAD change. (No git process at startup is the requirement.)
4. The frozen updater surface stays, served lazily by `main.py`'s `__getattr__` at zero
   startup cost; dropping it is the update lead's call.

## 9. Misaligned behaviour fixed

- `--profile=Bad!` exited 1 while `-p Bad!` exited 2: both exit 2 with the same message (U2).
- Profile names with non-ASCII letters were casefolded into ids; the one grammar is ASCII
  (kernel decision 1), so `-p Ünïcode` is rejected at the gate (U2).
- `hermes -p X --version` resolved and scaffolded the profile's home through the full startup;
  it now takes the fast path after the gate, creating nothing (U2).
- `--help` and usage errors ran dotenv, logging and the PM-environment check first (a broken
  install printed PM warnings above `--help`); they now exit before any startup work (U2).
- `-c`/`--resume` session-name coalescing stopped only at a hardcoded subset of commands; it now
  stops at every command word in the table plus the active memory provider's commands (U2).
- The mouse-residue config read ran for every command and read the launch home; it runs on the
  chat path only and reads the resolved profile's config (U2).
- Termux TUI launches skipped the "profile already running elsewhere" check (U2).
- `HERMES_DISABLE_FAST_SERVE` / `HERMES_DISABLE_FAST_CHAT_LAUNCH` env flags removed with the
  fast launchers they disabled; every command takes the one path (U2).
- `webapp` was missing from the built-in command set used by the plugin-command fallback: the
  set is the table now (U2).
- The phantom `rl` command branch in agent startup is gone (U2).

## 10. Outside my paths (smallest changes)

- `pyproject.toml` `[tool.hermes] update-startup-files`: added the new entry/cmdtable modules
  an update must swap atomically with the launcher.
- Import retargets (one line each) in `gateway/code_skew.py`, `gateway/session_readiness.py`,
  `tui_gateway/methods_config.py`, `hermes_bootstrap.py`, `hermes_cli/web_server.py`,
  `hermes_cli/console_engine.py`, `hermes_cli/container_boot.py`, `hermes_cli/relaunch.py`,
  `hermes_cli/update_cmd_windows.py`, `hermes_cli/update_pause_record.py`, `hermes_cli/venv_sync.py`,
  `hermes_cli/resource_limits.py`, `hermes_cli/_early_recovery.py`,
  `hermes_cli/gateway_migrate_backends_host.py`, `hermes_cli/model_setup_flows.py`,
  `hermes_cli/sessions_discard.py`.
- Comment and doc references to moved symbols (`_apply_profile_override`, `hermes_cli/main.py`,
  `subcommands/*`) in gateway/, cron/, terminal_backends/, approval/, apps/desktop, ui-tui, web,
  apps/docs, skills/autonomous-ai-agents, scripts/ci/classify_changes.py.
