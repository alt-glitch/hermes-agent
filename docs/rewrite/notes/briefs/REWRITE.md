# Brief: lead the rewrite of one subsystem

Read `/home/dev/workspaces/_refs/notes/briefs/COMMON.md` first. Then read, in the rewrite
tree, `ARCHITECTURE.md` (the target shape: it is binding) and `DECISIONS.md`.

You are the lead for one subsystem, named in your kickoff. You own it end to end: plan,
implement, verify, and hand back a branch that merges cleanly. You may start your own
subagents for independent units (at most 3 at a time; the machine is shared with about
ten other leads). You own everything they produce: read their diffs before you keep them.

## Your inputs

- The survey of the old subsystem: `/home/dev/workspaces/_refs/notes/arch/<id>.md`. Its
  section 2 (user-facing contracts) is your acceptance checklist. Its sections 5 to 7
  (bloat, conflicts, misaligned execution) are your worklist. Its section 9 is a proposed
  shape: improve on it where you can.
- The bug classes mined from history: `/home/dev/workspaces/_refs/notes/bugclasses/*.md`.
  Your kickoff names the files that concern you. Each class names an invariant, a
  property test, and often a counterexample that reproduces on the old code today.
- The old code, frozen: `/home/dev/workspaces/_refs/hermes-baseline` (run it with
  `/home/dev/workspaces/_refs/b.sh`). Use `git log -S`, `git blame` and commit bodies to
  learn why a thing exists before you delete it or change what it does.

## Your worktree

Your kickoff names a git worktree and branch. Work only there. Commit small, each commit
leaving the tree in a state its checks pass, with a message that says why. Never
`git stash`, `git reset`, `git checkout -- <path>`, `git clean`, `git add -A`, `git push`
or rebase. Stage paths by name. Do not edit files outside the paths your kickoff gives
you; if you need a change elsewhere (a shared root file, another subsystem), make the
smallest one, and list it in your report under "Outside my paths".

Your worktree is `/home/dev/workspaces/_refs/wt/<id>` on branch `rw/<id>`, with a Python
3.14 venv already built at `.venv` (editable install of your worktree). A wrapper sets
the same PATH the baseline uses and a private `HERMES_HOME`:

    /home/dev/workspaces/_refs/wt/<id>.sh .venv/bin/hermes --version
    /home/dev/workspaces/_refs/wt/<id>.sh .venv/bin/python -m pytest tests/property -q -x
    BENCH_HOME=/home/dev/workspaces/_refs/tmp/<fresh> /home/dev/workspaces/_refs/wt/<id>.sh .venv/bin/hermes ...

Contract check for your worktree (about one minute, needs the tree to boot):

    cd /home/dev/workspaces/_refs/wt/<id> && python3 scripts/contracts/capture.py check \
      --hermes '/home/dev/workspaces/_refs/wt/<id>.sh /home/dev/workspaces/_refs/wt/<id>/.venv/bin/hermes'

After a dependency change: `uv sync --frozen ...` as in `/home/dev/workspaces/_refs/mkwt.sh`.
JS: `pnpm install --frozen-lockfile` in the worktree through the wrapper (node 26 and
pnpm 12 are on its PATH); `bun` runs tests and scripts.

The shared kernel `hermes_core` is being written by another lead on branch `rw/kernel`
and will be merged into `rewrite/first-principles`. `ARCHITECTURE.md` gives its API.
Until `git log rewrite/first-principles --oneline -- hermes_core` shows it, do the work
that does not need it (plan, subtraction, internal restructuring). When it shows, run
`git merge rewrite/first-principles` in your worktree and move your code onto it. Merging
that branch into yours is the one history operation you may do besides committing.

If starting a subagent is refused (there is a limit on concurrent agents), do that unit
yourself and carry on.

## How to work

1. **Plan first, in a file.** Write `/home/dev/workspaces/_refs/notes/plans/<id>.md`
   before any code: the core types (data shapes first), the module list with a job and a
   line budget each, the ordered units of work with what each replaces and how each is
   checked, the contracts you must preserve and how each is tested, the bug classes you
   will encode, and the decisions you made. Keep a checklist in it and tick units as they
   land, so a fresh agent could pick up from the file and your branch alone.
2. **Subtract before you add.** Delete dead code, shims, compat layers, forwarding
   wrappers, flags nobody sets and comment archaeology first. Then build on what is left.
3. **Types first.** Parse at the boundary into frozen types (`hermes_core` has the shared
   ones). Inside, trust the types. One parser per concept. A state machine instead of
   booleans that must agree. A table instead of an if-ladder.
4. **Rewrite, do not wrap.** New code replaces old code in the same commit. No re-export
   shims, no compatibility aliases, no "legacy" paths, no feature flags for the old
   behavior. Callers inside your paths move to the new API. For callers in other
   subsystems, keep the names they import today working until the lead merges everyone,
   and list those names in your plan under "Facade kept for other subsystems".
5. **Fix what is misaligned.** Where the old code plainly fails to do what the feature
   intends (survey section 7, confirmed counterexamples in the bug-class files), make it
   do the intended thing and record it under "Misaligned behavior fixed". Where behavior
   is intended, even if odd, keep it.
6. **Comments say why.** No history, no issue numbers as explanation, no restating the
   code. If a workaround needs a paragraph to justify it, the code is wrong: fix the code.
7. **Verify each unit before the next.** Never stub a function to get a check to pass.

## What "the same behavior" means

Every item in survey section 2 stays as a user can observe it: commands, flags, help
text, output, exit codes, config keys and defaults, file layouts and formats, the SQLite
schema, wire methods and events, tool names and schemas, prompt text. The golden
snapshots in `contracts/` were captured from the old code. Run the
contract check above. It must print `PASS`, or every difference
must be one you chose, listed in your report with the reason. Never edit a golden file to
make the check pass without listing it.

Internal module paths, function names and plugin-facing internals are not contracts and
may change freely, with one exception your kickoff may name.

## Tests

The suite has three kinds of test and nothing else:

- **Property tests** (`tests/property/test_<area>_*.py`, Hypothesis; `*.prop.test.ts`,
  fast-check): one per bug class assigned to you, asserting the invariant over generated
  inputs or generated operation sequences (`RuleBasedStateMachine` where order matters).
  Each must be shown to fail on a deliberately broken variant of the code it guards:
  break the code, see the test fail, restore, and say so in your report. Where a
  counterexample was confirmed on the old code, add it as an explicit `@example`.
- **Integration and end-to-end tests** (`tests/integration/`, `tests/e2e/`): real files,
  real SQLite, real subprocesses, real sockets, a temporary `HERMES_HOME`. Use
  `tests/e2e/fake_provider.py` for model calls. No mocks of your own code.
- **Formal models** are owned by another lead; if you find a state machine worth
  modeling, describe it in your report.

Delete the old tests for your paths (under `tests/<your area>/` and co-located
`*.test.ts*`) when the code they import is gone, except real end-to-end suites that
drive a public surface: port those. No unit tests of internals. If you believe one unit
test is truly needed, write the argument for it in your report instead of the test.

Run Python tests through the wrapper, restricted to your files.

## Performance

Where your subsystem is on a measured path (survey section 8), measure before and after
with the same command on both trees, at least 5 alternating runs, and report median and
range. Name what limits the new number. No import-time work: importing your packages
must not read config, touch the filesystem, start threads, or import heavy third-party
libraries that a given command does not use.

## Done

- Every unit in your plan is ticked or listed as not done with the reason.
- `ruff check` and `ty check` are clean on your paths (or the residue is listed).
- Your tests pass. The contract check passes or its differences are listed.
- Source lines for your paths, before and after: `scripts/metrics/loc.py` rows.

## Report (your final message, at most 60 lines)

Branch and last commit. Lines before and after per path. What was rewritten and its new
shape, in a few lines. Contract check result. Tests added (count by kind) and the
broken-variant evidence. Bug classes encoded and the ones skipped with reasons.
Misaligned behavior fixed. Measurements. Facade kept for other subsystems. Outside my
paths. Not done or not verified, stated plainly.
