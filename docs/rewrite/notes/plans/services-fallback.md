# Helper brief: `hermes fallback` (services, round 3)

Lead: services (`plans/services.md`). Worktree `/home/dev/workspaces/_refs/wt2/services-fallback`, branch
`rw/services-fallback` (made from rw/services 49bfe9782d), wrapper `/home/dev/workspaces/_refs/wt2/services-fallback.sh`.
Scratch: `/home/dev/workspaces/_refs/tmp/services/fallback/`.

## Goal

`hermes fallback` with its five verbs as `main` has them: `list` (also `ls` and the bare group), `add` (the
`hermes model` picker, then the pick appended to the chain and the primary route restored), `remove` (`rm`, a menu),
`clear` (a `[y/N]` confirmation), `check [--live] [--json]` (each entry's readiness without starting a session; exit 1
if one is not usable). Seven of the operator's real profiles have `fallback_providers`, so `list` and `check` on
copies of the real homes are the judge for reading; `add`/`remove`/`clear` on generated homes.

## What `main` does (read for what, never for how it is written)

`hermes_cli/fallback_cmd.py` (263 lines), `fallback_config.py` (249: the normalized chain, dropped-entry
descriptions), `fallback_check.py` (356: readiness, `--live`, `--json`), `subcommands/fallback.py` (parser). `git log
main -- hermes_cli/fallback_*.py` for intent (recent fixes: never print an entry's values, only its position and
reason; redact every credential shape; `{}` counts as unset; choice-level errors fail the live check).

## What the rewrite already has (use it, do not duplicate it)

- `hermes.model.fallback`: `fallback_chain(config, environ)` (the chain the agent uses, deduped by identity) and
  `dropped_entries(config)` (why a declared entry is left out, by place and field, never values) — written by the
  model lead for this command. If `main`'s chain normalization for display differs from what the agent uses, keep
  one source of truth: extend `hermes.model.fallback` only by asking (write in `plans/model.md`) or by a clearly
  scoped addition there with the model lead told; otherwise compute the display from it.
- `hermes model`'s picker and flows: `src/hermes/services/setup/` (the model helper's work; the differential
  `tests/differential/test_services_model_vs_main.py` drives `main` and the rewrite in a pseudo-terminal offline,
  with records in `contracts/setup/`). `fallback add` should reuse that flow so the menus are `hermes model`'s; the
  primary route must be exactly as before afterwards (config `model` and `auth.json`'s `active_provider`), also when
  the picker is cancelled or fails.
- Config writes: setup writes only the keys an answer changes (`src/hermes/services/setup/files.py`); use the same
  so a person's comments and layout survive (REASONS row exists for that).
- CLI table: `src/hermes/cli/table/` (a `fallback` module may need creating; rows carry `handler=`), help text and
  flags must match `main`'s parser (`tests/` has help golden checks).
- A credential check for `check`: whatever `hermes.model` exposes for "is this route usable" (look at `hermes auth
  status`/`hermes doctor`'s provider rows in `src/hermes/cli/commands/` for the existing check before writing one).
  `--live` sends one minimal request per entry: through `hermes.model`'s caller, against the fake provider in tests
  (`tests/e2e/fake_provider.py`).

## Judge and bar

- `tests/differential/test_services_fallback_vs_main.py` (needs `HERMES_MAIN`; copy the pattern of
  `test_services_project_vs_main.py` for steps and `test_services_model_vs_main.py` for the pty): stdout, stderr,
  exit code equal per step; `config.yaml` (as data, plus byte-equal where the writer is the setup splice and main's
  layout is seeded) and `auth.json`'s `active_provider` equal after. Its module docstring's first paragraph names
  each command in backticks (`hermes fallback`, `hermes fallback list`, ... `check`): the parity ledger links rows to
  tests that way.
- `list` and `check` (offline, no `--live`) equal to `main` on copies of every real profile with a chain:
  `/home/dev/workspaces/_refs/hermes-homes/{home-a,home-b,home-c}` are the operator's, redacted, READ-ONLY: `cp -a` a home
  to your scratch first; private: nothing from them in the repository, a test, a commit message or a plan beyond
  counts, command names and key names. Write the judging script under your scratch, report counts.
- Differences from `main` only where `main`'s intent is kept and nothing regresses, each with a row in
  `contracts/intended/REASONS.md`.
- `ruff check`, `ty check src`, `scripts/lint/boundaries.py` clean; `scripts/lint/py_types.py --check` adds no row for
  `hermes.services` beyond what the main branch already shows (services is already over its baseline there: do not
  add to it; aim to type everything).
- Read `/home/dev/workspaces/_refs/notes/operator-slop-list.md` first: no reflective `getattr` dispatch on args, no
  string-named handlers you add beyond the table's `handler=` convention, no broad `except Exception`, parse input
  once at the boundary.

## Rules

Commit each verb (or small group) the moment its steps pass, at least every 20 minutes; write the progress log below
first. No helpers of your own; at most 4 processes; never `git stash/reset/rebase/clean/add -A`; stage your paths by
name. Do not merge anything into your branch; the lead merges you.

## Report (final message, at most 30 lines)

Commits; verbs built with step counts; real-home counts; REASONS rows; what is not done and why.

## Progress log (newest last)

- 18:10 stage 1: `hermes.services.fallback` (chain/verbs/check), table handlers, `hermes.model.chain_entries` (the
  chain as entries; `fallback_chain` built from it) and `routing.is_local` made public (scoped additions, model lead
  to be told in plans/model.md). list equal to main on 5 generated + 2 real homes; clear (y/EOF) and rm (no tty)
  equal incl. config bytes; check static equal on 5 generated homes. Differential test next.
- 18:35 differential `tests/differential/test_services_fallback_vs_main.py`: 6 seeded homes x 13 steps (bare, list,
  ls, check, check --json, rm/remove/add without a terminal, clear EOF/n/y, bare, check) equal; config as data
  (bytes on the main-layout seed) and active_provider equal. Fixed on the way: bedrock is keyless, main's JSON
  auth_source words, an empty chain is dropped where the file held no list (main's default stripping).
  Next: the pty cases (add, remove's menu), --live, REASONS rows, real-home judge script.
- 19:00 check --live against the fake provider equal to main (answering entry, refused port, keyless entry, `auto`
  with nothing configured; latency masked; 4 requests = one per answering entry per program). `auto` without a
  provider gets main's words. REASONS rows (6): previous-API plugin providers, moa, gemini, custom without URL,
  kimi-coding-cn, --live's reported model / no auth.json write. Real homes: 7 homes, 21 steps, 19 equal, 2 differ
  (the plugin row). pty cases running.
- 19:40 pty cases equal (7: add deepseek then the same again, add on a new home, 'Leave unchanged' with and
  without a primary, remove the second then rm again, remove's Cancel row, Esc). add now saves/stamps the config
  on every exit as main's restore does.
- 20:05 done. Full differential 14/14 (6 step homes x 13 steps, live, 7 pty); cli_entry differential, model
  recovery and fallback property tests pass; ruff, ty src, boundaries clean; py_types: fallback adds nothing to
  hermes.services (base already over). Real homes: 7, 21 list/check steps, 19 equal, 2 differ (REASONS plugin row).
