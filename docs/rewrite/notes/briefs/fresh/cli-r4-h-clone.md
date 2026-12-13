Read /home/dev/.claude/skills/poteto-mode/worker.md before anything else.

Goal: Hermes (a personal AI agent: CLI, terminal UI, desktop app, messaging gateway) is being written again from an
empty tree, from first principles, with only the end-user experience kept. You are a helper of the command-line lead
(`cli`), for one slice: move the profile clone below `hermes.cli`, so the RPC server (`hermes.rpc`) can offer
`profiles.create{clone_from}` with the same rules as `hermes profile create --clone`.

Worktree and branch: run `/home/dev/workspaces/_refs/mkwt.sh cli-clone` (creates `/home/dev/workspaces/_refs/wt2/cli-clone`,
branch `rw/cli-clone`, wrapper `/home/dev/workspaces/_refs/wt2/cli-clone.sh`), then in it `git merge rw/cli` (the cli
lead's branch; take it as it is at that moment) and `uv sync --frozen --all-extras --all-packages --group dev` with the
environment `mkwt.sh` uses. Commit each working unit as soon as it passes (at least every 20 minutes): your process
can stop at any moment (account usage window) and uncommitted work is lost. Write progress, decisions and the final
report in `/home/dev/workspaces/_refs/notes/plans/cli-clone.md` (create it; a "Progress" list you update before
each long step).

Rules you follow (read them): `/home/dev/workspaces/_refs/notes/briefs/FRESH.md` (and COMMON.md it points to),
especially "Module names and package shape" and "Types". The layer table in FRESH.md: a package imports only from
packages above it; `hermes.rpc` may import `hermes.core`, `hermes.store`, `hermes.model`, `hermes.tools`,
`hermes.agent`, never `hermes.cli` or `hermes.services`. No `from __future__ import annotations` in new or moved
files (decision 2026-12-11 12:41; Python 3.14 defers annotations). Types: no `Any` where a type is known, no
`argparse.Namespace` below `hermes.cli`, branded ids from `hermes.core.ids` where an id is meant.

What exists: `src/hermes/cli/commands/_profile_clone.py` (396 lines) builds `--clone`, `--clone-from`,
`--clone-all` (+ `--clone-channels`, `--isolated-auth`) inside `_profile_create.py`'s staging-then-rename create; it
reads `ctx.args`, `ctx.home`, raises `hermes.cli.context.NotBuilt` for forms not ported, and uses
`_profile_channels` (which messaging credentials and platform sections are left behind) and `_profile_names`.
The RPC lead's need (`/home/dev/workspaces/_refs/notes/plans/rpc.md` line ~407, `profiles.create{clone_from}`):
"clone without messaging credentials", the same rules. `hermes.rpc`'s `profiles.create` today refuses `clone_from`
as unsupported; find its handler (`grep -rn clone_from src/hermes/rpc`).

The slice:
1. A module below the CLI that holds the clone as data in, files out: e.g. `src/hermes/core/profiles/clone.py`
   or beside `hermes.core.home` (the kernel owns "home and profile identity"; it is the core lead's package, so add
   a short section "From cli-clone: a module added in hermes.core" to `/home/dev/workspaces/_refs/notes/plans/core.md`
   naming the files and their API). Its inputs are a typed request (source home, target profile, mode
   CLONE/CLONE_ALL, keep_channels, isolated_auth, the launch home), never an argparse namespace; refusals are a
   typed exception (a reason the caller words), not `NotBuilt` (the CLI turns them into its NotBuilt with the same
   words it prints today). Whatever `_profile_channels`/`_profile_names` logic the clone needs moves with it (the
   CLI keeps importing it from the new place).
2. `hermes profile create --clone*` keeps byte-identical behaviour: the judge is
   `tests/differential/test_cli_profile_vs_main.py` (needs `HERMES_MAIN=/home/dev/workspaces/_refs/hermes-baseline`;
   run its clone cases with `-k clone`, then the whole file once at the end) and `tests/property/test_cli_profile_clone.py`,
   both green before and after (run them first to record the before state in your plan).
3. Bind `hermes.rpc`'s `profiles.create{clone_from}` to it (rpc is another lead's package: the change is the call
   and its error mapping only; write what you changed in `/home/dev/workspaces/_refs/notes/plans/rpc.md` under
   "From cli-clone"). Add one rpc-level test that a clone through RPC leaves the source's bot tokens behind and copies
   config/SOUL/skills, as `--clone` does.
4. `python3 scripts/lint/py_types.py --check` must not rise for any package you touch; `ruff check` and `ty check`
   clean on touched files.

Do not: change any output of `hermes profile create`, touch other files of `hermes.cli` than the clone's callers,
run the full test suite (run the files named above), or start helpers. Stop when the slice is green and committed;
report in your plan file: commits, the before/after test results, the new module's API, and anything left.
