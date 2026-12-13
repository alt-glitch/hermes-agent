# Writing the Python product from scratch

Read `/home/dev/workspaces/_refs/notes/briefs/COMMON.md` first (trees, tools, git rules,
reference codebases). This file replaces `REWRITE.md` and `RESUME.md` for Python work.

## Why the method changed

The first two rounds refactored the old code in place. Eighteen leads fixed many defects
and the main branch got 0.25% smaller, against a goal of half. The old structure pulls
every edit back toward itself: each lead kept the old call shapes alive for its
neighbours, so nothing could be deleted. The operator expected a from-scratch write. So:

**New code is written fresh in a new tree. Old code is never edited again and none of
it survives: the end state contains only freshly written code.** The operator does not
care what the tree looks like while it is being built, only about that end state. The
old packages will be deleted from the rewrite branch outright once the first new slice
has landed, without waiting for every command to be rebuilt; from then on a command
that is not rebuilt yet simply does not exist, and the count of golden contract files
that pass is the progress measure.

## Package naming (decided after reading the reference projects)

The final product is **one import package, `hermes`, in a `src/` layout**:
`src/hermes/core/` (the kernel), `src/hermes/store/`, `src/hermes/model/`,
`src/hermes/tools/`, `src/hermes/agent/`, `src/hermes/cli/`, `src/hermes/rpc/`,
`src/hermes/gateway/`, `src/hermes/cron/`, `src/hermes/services/`. This is how
`inspect_ai`, `pydantic_ai`, `httpx`, `anyio`, `textual` and `llm` are laid out: one
package named for the product, the kernel as a subpackage inside it, never a second
top-level package. Conventions taken from them:

- Each subpackage's `__init__.py` is its public surface (`__all__`, a docstring that
  names each module's job, no behavior). Other packages import from the package root
  (`from hermes.model import resolve`), never from a module inside it.
- A module that only its own package uses starts with an underscore (`_wire.py`), as
  in `httpx/_client.py` and `inspect_ai/model/_model.py`.
- The console script points at `hermes.cli`. `py.typed` ships. Tests live in `tests/`
  at the repository root, outside the package.

Two leads started before this was decided and write to `hermes_core/` and
`hermes_agent/`. The overall lead renames those to `src/hermes/core/` and
`src/hermes/<package>/` in one commit when their branches merge. If your brief or this
file says `hermes_core` or `hermes_agent`, read `hermes.core` and `hermes` once
`src/hermes/` exists in your worktree, and use the new names.

## The two trees

- **New tree:** `hermes_core/` (the kernel, already written: read its package docstring
  for the API) and `hermes_agent/` (the application, being written now). `pm/` stays a
  separate top-level package.
- **Old tree:** every other top-level Python module and package (`agent/`, `tools/`,
  `gateway/`, `hermes_cli/`, `cron/`, `persistence/`, `providers/`, `tui_gateway/`,
  `acp_adapter/`, `approval/`, `terminal_backends/`, `browser/`, `speech/`, `plugins/`,
  `run_agent.py`, `cli.py`, `hermes_constants.py` and the other root modules). Frozen.

Target layout of `hermes_agent/` (a package appears when its first slice lands):

| Package | Job | Line budget |
|---|---|---|
| `cli/` | entry, argv scan, static command table, help, completion, REPL, slash commands, command handlers | 30k |
| `store/` | SQLite stores on the existing on-disk schema, typed records, one writer per file | 12k |
| `model/` | one provider table, `resolve()`, wire transports, stream accumulators, credentials, error table | 14k |
| `tools/` | `ToolSpec` registry, `ToolSurface`, tool families, skills, MCP, `exec/` backends, `approval/` | 65k |
| `agent/` | `Transcript`, `PromptSnapshot`, turn loop, compression, delegation, memory, checkpoints | 17k |
| `rpc/` | method table, session verbs, stdio and WebSocket servers, ACP | 20k |
| `gateway/` | app lifecycle, session machine, delivery, API server, relay, bots, `platforms/` adapters | 80k |
| `cron/` | job store, schedules, tick, run, deliver | 8k |
| `services/` | update, service managers, kanban, backup, dashboard routes, plugins | 90k |

The budgets are binding. If a package cannot fit, say so in the plan with the reason
before going over, not after.

## Rules

1. **No old imports.** Code under `hermes_core/` and `hermes_agent/` imports only those
   two packages, `pm` where a command needs it, the standard library and third-party
   packages. It never imports an old module, not even lazily. `scripts/lint/layers.py`
   checks this once it exists; until then check with `rg`.
2. **Old code is frozen.** Do not edit, refactor, or fix it. The only changes allowed in
   the old tree are deleting whole files or packages nothing routes to, and the one
   routing seam (rule 5). Defects you know in old code are fixed by the new code not
   having them.
3. **Port behavior, not structure, and carry no old code over.** The operator's bar
   for the end state: everything in the final tree is freshly written, and no old code
   remains. So do not `git mv` or copy old modules into the new tree, not even leaves.
   Read the old code for what it does (the frozen copy at
   `/home/dev/workspaces/_refs/hermes-baseline` is the reference and will outlive the
   old packages in your worktree), read the surveys
   (`/home/dev/workspaces/_refs/notes/arch/*.md`), the bug-class reports
   (`/home/dev/workspaces/_refs/notes/bugclasses/*.md`), the earlier leads' plan files
   (`/home/dev/workspaces/_refs/notes/plans/*.md`: measured facts, file maps and
   decisions worth reusing) and the formal design rules (`formal/INVARIANTS.md`). Then
   write the new module in the new shape. What may be carried over unchanged is content
   and data, not code: text the model or the user sees (prompt text, tool descriptions
   and schemas as data, help text, locale strings), skills, fixtures, golden files.
   Code written earlier in this rewrite (`hermes_core/`, `formal/`, the property
   tests) is new code and stays.
4. **The old code is the oracle, and nothing else judges parity.** A slice is done when
   its user-visible behavior matches the old code on:
   - the golden contracts (`python3 scripts/contracts/capture.py check --hermes '<wrapper> <worktree>/.venv/bin/hermes'` prints `PASS`);
   - the fixture suites that apply (`tests/fixtures/provider_wire_snapshot*.json`,
     `tests/fixtures/prompt_surface/`, and the end-to-end suites kept by the `tests`
     lead, which drive the product only through argv, stdio, HTTP and files);
   - differential runs: the same input through the baseline tree
     (`/home/dev/workspaces/_refs/b.sh <baseline venv>/bin/hermes ...`, see COMMON.md)
     and the new path, outputs compared.
   An intended difference (a fixed defect, a daemon no longer started) is allowed when
   you list it with its reason and the evidence the old behavior was wrong or
   unintended (`git log`), and change the golden file in the same commit.
5. **Routing.** The `hermes` entry point belongs to the new tree. The command table
   marks each command path `new` or `legacy`; `legacy` hands the process to the old
   `hermes_cli.main`. A command runs entirely in one tree: a `new` command never loads
   an old module. `HERMES_ASSERT_NEW=1` makes the entry fail at exit if any old
   top-level module is in `sys.modules`; your integration tests set it. Both trees
   share the same files on disk (config, databases, locks), so their on-disk formats
   and locking must agree while both exist.
6. **Delete as you go.** When the last `legacy` command that needs an old package is
   switched, delete that package in the same series of commits (one `git rm -r -q
   <dir>` at a time, a commit after each large one, never in parallel).
7. **Types first, small modules.** Parse once at the boundary into a frozen type
   (`ARCHITECTURE.md`). No mixins, no module-level mutable state, no import-time I/O,
   nothing heavy imported until used. Functions at most about 60 lines, files at most
   about 800. Comments say why, never what. A workaround that needs a paragraph to
   justify means the design is wrong.
8. **Tests.** No unit tests that mock your own code. Hypothesis property tests in
   `tests/property/test_<area>_*.py` for each bug class in your area (the class id in
   the test's docstring, the confirmed counterexample as an `@example`, and a
   deliberately broken variant shown to fail it), and integration or end-to-end tests
   in `tests/integration/`, `tests/e2e/` that run the real thing against
   `tests/e2e/fake_provider.py`. Property tests from the earlier rounds that target old
   modules are re-pointed at the new module when you replace it.
9. **Measure.** Any speed claim: both trees, alternating, at least 5 runs, median and
   range, the machine load, and what limits the new number
   (`scripts/metrics/bench.py`). Record your package's line count after each slice.

## Working rules

- Your worktree is `/home/dev/workspaces/_refs/wt/<id>` on branch `rw/<id>`, with a
  wrapper `/home/dev/workspaces/_refs/wt/<id>.sh` that runs a command in its
  environment. Never stash, reset, rebase, `checkout --`, `clean`, `add -A` or push.
- Write your plan to `/home/dev/workspaces/_refs/notes/plans/<id>.md` before code:
  slices in order, each with its oracle and its line budget. Tick each slice with its
  commit id when it lands. Keep it current enough that a fresh reader could continue
  from it at any moment: the host has crashed once already.
- Commit every slice as soon as its checks pass. Never hold more than about an hour of
  work uncommitted.
- Agents you start: `model: "opus"`, `effort: "high"`, at most 2 at a time, first line
  of their prompt `Read /home/dev/.claude/skills/poteto-mode/worker.md before anything
  else.`, each with files it alone writes. You own and re-check what they return.
- At most 6 processes of your own at a time. Scratch goes under
  `/home/dev/workspaces/_refs/tmp/<id>/`, never in `/tmp` for anything you need later.
- If an interface you need from another package does not exist yet, write the smallest
  typed interface you need in that package's `types.py`, note it in your plan under
  "interfaces I added for others", and build against it.

## Final message

At most 60 lines: slices landed with commit ids, what each oracle printed, intended
differences from the old behavior, lines written and old lines deleted, measurements,
what is not done, and what another lead or the overall lead must act on.
