# Plan: entry (the `hermes` front door on the new tree)

Lead id `entry`, worktree `/home/dev/workspaces/_refs/wt/entry`, branch `rw/entry`, wrapper
`/home/dev/workspaces/_refs/wt/entry.sh`. Scratch `/home/dev/workspaces/_refs/tmp/entry/`.
A fresh agent resumes from this file plus `git log rw/entry`.
I own `hermes_agent/cli/`, `scripts/cli/`, `tests/property/test_cli_*.py`,
`tests/integration/test_cli_*.py`, and the one routing seam (console script + root `hermes`).

## Shape

```
hermes_agent/cli/
  entry.py        main(): Windows stdio, scan, route (new handler | legacy handoff), ASSERT_NEW
  argv.py         Invocation(profile, command_path, rest, help) and scan(argv): total, stdlib only
  spec.py         CommandSpec(path, aliases, help, arguments, handler, needs, parser, groups, defaults)
  table/          the command table, generated once by scripts/cli/extract_command_table.py, then
                  hand-edited: __init__ (root node + top-level rows), one module per top command
  parser.py       one argparse parser for the selected path only, built from rows (lazy subparsers)
  completion.py   bash/zsh/fish scripts rendered from the table alone
  context.py      Context(invocation, home, environ, args) handed to a new handler
  legacy.py       hand the process to the old hermes_cli.main with the original argv
  commands/       new handlers: version, config (path, env-path, show, get), profile (list), completion
  install.py      install stamp: where it lives, how it is read, how a git checkout refreshes it
```

Routing: argv.scan proposes a path from static data (root flags with nargs, top-level names,
known new paths). A path whose row is LEGACY (or unknown: plugin commands, chat prompts) goes to
`hermes_cli.main` untouched, before any table or argparse import. A help request or a new path
builds argparse for that path from its rows and parses; argparse is the authority, so a parse
error or a disagreement with the scan also goes legacy (the old code prints its own errors).

Handler contract: `def main(ctx: Context) -> int`, `ctx.home` is the resolved `hermes_core.home.Home`.

## Slices (oracle, budget)

- [x] S1 plan (this file).
- [x] S2 (29ae38b1e9) table generator + spec + table data. Oracle: generator run twice under two homes agrees;
      every row renders its golden page (`contracts/cli/*`, 444) through parser.py. Budget: spec
      150, parser 250, generator 450, table data ~4.5k (generated).
- [x] S3 (29ae38b1e9, tests 0dfaf6f4a1) entry + argv scan + legacy handoff + HERMES_ASSERT_NEW + console script/root launcher.
      Oracle: `capture.py check --only cli,outputs` PASS through the new entry; property tests
      scan == old `scan_profile_flag` + argparse path. Budget: entry 200, argv 250, legacy 40.
- [x] S4 (29ae38b1e9) `config path`, `config env-path`, `completion` on new code. Oracle: outputs goldens,
      differential runs across generated homes/profiles, integration under HERMES_ASSERT_NEW=1.
      Budget: 400.
- [x] S5 (a65bc507fe, agent A) `--version` from an install stamp (agent A). Oracle: differential vs baseline over git
      states (clean, ahead, behind, channel, packaged stamp). Budget: 400.
- [ ] S6 `config show`, `config get`, `profile list` (agent B). Oracle: goldens + differential
      over generated homes. Budget: 900.
- [x] S7 (5a2e983ee7) `-z` row -> `hermes_agent.agent.oneshot.run(prompt, home, options)` when that module
      exists, else legacy. Interface `OneshotOptions` in `hermes_agent/agent/types.py`.
- [ ] S8 bench both trees (`scripts/metrics/bench.py`, alternating, >=7 runs), limiter named from
      `-X importtime` and `strace -c -f`; legacy overhead measured.

## Old boot work and what a new command still needs

The old boot runs, before any command: torn-update repair (`_early_recovery`), PM activation
(`hermes_bootstrap`, may execv), scratch TMPDIR export, dotenv load, config redact bridge,
logging setup, truststore, quarantined-exe sweep, bytecode sweep, update debts, boot bootstrap,
`check_runtime` warning, container routing. Legacy commands keep all of it (the old entry runs).
New commands keep only:
- container routing: a home with `.container-mode` routes the command legacy (the old code
  forwards every command into the container); checked from the resolved home, one stat.
- PID-1 warning (one getpid).
Dropped for new commands, with reason: torn-update repair, update debts, boot bootstrap and
bytecode sweep repair the OLD tree and its updater (the next legacy command still runs them; a
new command imports nothing from the old tree); PM activation (new commands use stdlib +
`hermes_core` only); dotenv/logging/truststore (no new command makes a network call or logs);
`check_runtime` (warns about the PM env a new command does not use).

## Interfaces I added for others

- `hermes_agent/agent/types.py`: `OneshotOptions` (S7), for the `core` lead's `oneshot.run`.

## Decisions

1. The table is data (`spec.C/A/S`) written once by `scripts/cli/extract_command_table.py` from the
   old argparse tree, hand-edited since; argparse renders help from it, built for the selected path
   only (lazy subparser map), so wrap, abbreviation and error behaviour stay the old ones. Spec types
   are named tuples: seven dataclass decorations cost more than the scan on every legacy run.
2. argparse is the authority on what argv means: the scan proposes, argparse (from the table)
   confirms for new and help routes; any parse error, any root option before a new command, `-c`/`-r`,
   a refused or missing profile, `.container-mode`, `HERMES_IGNORE_USER_CONFIG=1` for config readers
   -> legacy. A handler may `raise Decline` before output for corners it does not cover.
3. Help for every path (legacy rows too) is rendered by new code; `Home` texts have `{home}` (display,
   `~/`) and `{home_path}` (full; `send` description).
4. Legacy handoff is in-process: `importlib.import_module("hermes_cli.main").main()` with sys.argv
   untouched (legacy.py, the one seam). The old import-time startup runs exactly as before.
5. `--version` only as the whole argv (after `-p`), like the old fast path; install stamp at
   `<root>/installs/<sha256(realpath)[:16]>/version-stamp.json` keyed by checkout file facts (agent A).
6. -z: `hermes_agent/cli/commands/oneshot.py` imports `hermes_agent.agent.oneshot.run`; when that module
   does not exist the entry hands -z to the old code (ModuleNotFoundError of a missing hermes_agent module).

## Fallback conditions (each is debt to pay before hermes_cli/main.py can go)

`-c/-r` present; `-p` refused/missing/stale sticky; `.container-mode` in the home; parse errors (old
error wording, plugin hints); root flags before a new command; `HERMES_IGNORE_USER_CONFIG=1` for
config readers; handler `Decline`s (see agent B's list); -z with launch-mode flags.

## Intended differences

- A `HERMES_HOME` spelled with `..` prints with the `..` applied (`config path`, help texts): the same
  file; the kernel's `Home.path` is the one spelling (old printed the env text verbatim while resolving
  identity with `..` applied: 770108ef16, 2c35a29d22, bf40bb771a fixed readers disagreeing).
- New commands skip the old boot work (see above), so a broken PM env no longer prints its `⚠` line
  on stderr before `config path` or help.
- `--version` (agent A): `.dirty` as of the last index write; release channel with a stale cache prints
  no update line (old resolved the release over the network inside --version); downgrade-guard hold
  not applied; git probes keep global git config.

## Broken variants shown to fail (evidence)

- scan ignores `mcp add --args` -> test_profile_choice_matches_the_old_prescan fails on
  `['mcp','add','x','--args','-p','work']`.
- scan without long-option abbreviation -> test_scan_is_total... fails on `--mod x config path`.
- `-p` honoured only at argv[0] -> PP-04 placement test fails (`{None,'work','REFUSED'}`).
- `_clean` reading COLUMNS -> completion purity test fails.

## Measurements

(filled in S8)
