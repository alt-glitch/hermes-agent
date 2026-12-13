# The method: write Hermes fresh

Read `/home/dev/workspaces/_refs/notes/briefs/COMMON.md` first. This file is the method
for every lead. Your own brief names your packages and your first slices.

## The shape of the new tree

One Python import package, `hermes`, in a `src/` layout, as `inspect_ai`, `anyio`,
`pydantic_ai`, `httpx` and `llm` do it. Lowest layer first; a package imports only
from packages above it in this table.

| Package | Job | Line budget |
|---|---|---|
| `hermes.core` | the kernel: home and profile identity, paths, files and locks, process identity, time, config, endpoints, text, redaction, logging, host facts. Standard library only. Exists; its API is in `src/hermes/core/README.md` | 10k |
| `hermes.store` | SQLite stores, typed records, one writer per file, migrations | 12k |
| `hermes.model` | one provider table, `resolve()`, wire transports, stream accumulators, credentials, error table | 14k |
| `hermes.tools` | `ToolSpec` registry, `ToolSurface`, tool families, skills, MCP, execution backends, approval | 65k |
| `hermes.agent` | `Transcript`, `PromptSnapshot`, turn loop, compression, delegation, memory, checkpoints | 17k |
| `hermes.rpc` | one method table, session verbs, stdio and WebSocket servers, ACP | 20k |
| `hermes.gateway` | app lifecycle, session machine, delivery, API server, relay, bots, platform adapters | 80k |
| `hermes.cron` | job store, schedules, tick, run, deliver | 8k |
| `hermes.services` | update, service managers, kanban, backup, dashboard routes, plugins | 90k |
| `hermes.cli` | the `hermes` command: entry, argv scan, static command table, help, completion, REPL, slash commands | 30k |
| `pm` (`src/pm/`) | runtime provisioning, exact-pin lockfile, generations; independent of `hermes` | 7k |

TypeScript apps live under `apps/` (`apps/desktop`, `apps/tui`, `apps/web`), each a
fresh tree; packaging (installers, containers, Nix) under `packaging/`.

The budgets are binding and together come to about a third of the original. If a
package cannot fit, write the reason in your plan before you go over, not after.

## Rules

1. **Everything is written fresh.** Never copy, move or paste code from `main`. Read
   `main` to learn what the product does for its user, then close it and design the
   module as you would today with no legacy: its types, its names, its tests. If your
   new module ends up shaped like the old one, ask why. What you may carry over
   unchanged is content and data that users or the model see: prompt text, tool
   names, descriptions and JSON schemas (as data files), help text, locale strings,
   provider and model tables (as data), skills, and file formats on users' disks.
2. **Only the end-user experience is a contract.** What a user sees, types, or has on
   disk: commands, flags, help text and output, config keys and their meaning, the
   `HERMES_HOME` layout, databases and files that must keep opening, what the model is
   sent (system prompt, tools, message shapes, because that decides the agent's
   behavior and the user's cache bill), messages on each platform, the look and
   behavior of each UI, install and update flows. Internal interfaces are not
   contracts: module names, class shapes, the RPC wire between our own client and
   server, the plugin API. Design those fresh.
3. **`main` is the judge.**
   - `python3 scripts/contracts/capture.py check --hermes '<wrapper> <worktree>/.venv/bin/hermes'`
     compares the rewrite with golden files captured from `main` (444 help pages, 12
     command outputs, 6 scripted conversations with the exact bytes sent to the model,
     4 database schemas, the home layout) and prints `MATCH: n of 497`. Run sections
     with `--only cli,outputs,turns,db,home`.
   - `contracts/fixtures/` holds `main`'s prompt-and-tools snapshot for 9 surfaces and
     its request to each of 78 providers plus 35 variants.
   - For anything the golden files do not cover, run the same input through `main`
     (`b.sh`, see COMMON.md) and through your code, and compare. Keep such comparisons
     as tests in `tests/differential/`, skipped unless `HERMES_MAIN` points at the
     `main` checkout.
   - **A difference from `main` that a user can notice is allowed when `main`'s intent is
     kept and nothing regresses** (operator, 2026-12-11: "behaviour changes from main are fine
     as long as the intent of main is preserved and there is no regression ... that's why you
     log your decisions so I can dig deeper"). So: work out what `main` was trying to do for
the user, and build that properly. **`git log` in `main` is the first place to
     look for intent** (operator, twice): `git log -S'<string>'` and `git log -L<start>,<end>:<file>`
     for when and why a behavior appeared, `git blame` for the commit behind a line, the commit
     message and the PR or issue it names (`gh pr view`, read-only) for what the author was
     fixing. A behavior with a commit that explains it is intent; a behavior nobody ever chose
     is an accident. Quote the commit id in the `REASONS.md` row. Where `main`'s way of doing it is broken or accidental, design the thing that
     serves the intent instead of copying the accident. A regression is anything a user could
     do, see or rely on with `main` and cannot with the rewrite, including their stored data
     continuing to work: that is never acceptable without the operator saying so. Every such
     difference gets a row in `contracts/intended/REASONS.md` (what differs, the intent it
     serves, why nothing is lost) so the operator can audit it. Do not spend the round
     reverting an improvement to match `main`, and do not use this rule to skip building
     something.
   - Never edit a golden file. When you differ from `main` on purpose (a defect fixed,
     a daemon no longer started), put the file the rewrite should produce at
     `contracts/intended/<same path>` and add a row with the reason and evidence to
     `contracts/intended/REASONS.md`.
4. **Types first.** Parse once at the boundary into a frozen type; the rest of the
   code takes the type (`ARCHITECTURE.md`). The history of `main` shows the cost of
   the opposite: home identity read by 15 parsers, endpoint URLs by 11, tool-call
   pairing repaired in 9 places. Explicit state machines (an `Enum` and a transition
   table) for anything with a lifecycle; the formal models in `formal/` and
   `formal/INVARIANTS.md` give the design rules that make each invariant hold by
   construction, so build to them.
5. **Package conventions.** A subpackage's `__init__.py` is its public surface: a
   docstring naming each module's job, `__all__`, no behavior. Other packages import
   from the package root only. Modules private to a package start with an underscore.
   No mixins, no module-level mutable state, no I/O or environment reads at import,
   nothing heavy imported before it is used. Collaborators are passed in, not reached
   for. Functions at most about 60 lines and files about 800. Fully typed; `ty` and
   `ruff` clean. Comments say why, never what. A workaround that needs a paragraph to
   justify means the design is wrong.
6. **Dependencies.** Each direct dependency is pinned to an exact version in
   `pyproject.toml` and added in the commit that first needs it (take the version
   `main` pins, from `main`'s `pyproject.toml`, unless there is a reason), then
   `uv lock`. **The operator's rule (2026-12-11), replacing "prefer the standard library":** "why not
   use a well built robust library than hand-roll everything. I'm okay with the number of dependencies
   being the same or going down slightly. Where a library is being used in main, git log and analysis
   would tell why, so keep using it unless there is a really dumb reason the library is there. I don't
   want to make insane decisions for this." So:
   - **Where `main` uses a library for a job, this tree uses the same library for that job**, at
     `main`'s pin. Dropping one needs the reason from `main`'s `git log` and a written argument that
     the reason no longer holds (it served only code that is gone, or it duplicates another library
     that stays). "We can write it in 150 lines" is not an argument. Fewer dependencies is not a goal.
   - **Never hand-write a protocol, a parser of outside input, or a security boundary** (an HTTP server
     or client, TLS trust, OAuth, request signing, WebSocket, MCP, a platform's SDK, YAML, cron
     expressions, terminal rendering). The standard library is for glue.
   - **Start-up is met by where the import sits, never by not having the library**: nothing heavy on
     the path of `hermes --version`, `--help` and the first prompt (lazy import, checked by the
     import-cost tests).
   - The hand-written replacements already in the tree are being put back onto `main`'s libraries by
     the `deps` lead (`notes/plans/deps.md`: the table of every library, why `main` has it, what
     stands in its place here, and who swaps it). Do not extend one of them; do not write a new one.
7. **Tests are written fresh too, and there are three kinds only.**
   - Property tests (Hypothesis; fast-check for TypeScript) in
     `tests/property/test_<area>_*.py`: one per bug class in your area from
     `notes/bugclasses/*.md`, the class id in the docstring, the reproduced
     counterexample as an `@example`, and a deliberately broken variant of your code
     shown to fail it (keep that evidence under `_refs/tmp/<id>/`).
   - Integration tests in `tests/integration/`: real files, real SQLite, real
     subprocesses, local HTTP stand-ins.
   - End-to-end tests in `tests/e2e/`: the real `hermes` process, driven through argv,
     stdio, HTTP and files, with `tests/e2e/fake_provider.py` as the model.
   No test mocks your own code. No unit test of an internal function unless a
   property or integration test cannot reach the behavior, and then say why in the
   test's docstring.
8. **Measure.** A speed claim needs both sides (`main` and the rewrite), alternating,
   at least 5 runs each, median and range, the machine's load, and what limits the
   new number (`scripts/metrics/bench.py`). Record your package's line count
   (`python3 scripts/metrics/loc.py`) in your plan after each slice.

## Working rules

- Worktree `/home/dev/workspaces/_refs/wt2/<id>`, branch `rw/<id>`, wrapper
  `/home/dev/workspaces/_refs/wt2/<id>.sh`. The overall lead merges branches into
  `rewrite/first-principles`; merge that branch into yours at the start of a run and
  whenever you need another lead's package (`git merge rewrite/first-principles`, then
  `uv sync --frozen --group dev` as in `/home/dev/workspaces/_refs/mkwt.sh` if
  dependencies changed).
- Plan first: `/home/dev/workspaces/_refs/notes/plans/<id>.md`. Its top section is the
  **interface table** of your packages (public types and functions, one line each),
  which other leads code against. Below it, slices in order, each with its judge and
  line budget. Tick a slice with its commit id when it lands.
- Commit every slice as soon as its checks pass. Never hold more than about an hour
  of work uncommitted. Keep the plan current enough that a fresh reader could continue
  from it at any moment.
- If you need something from a package another lead owns and it is not there yet,
  write the smallest typed interface you need in that package, list it in your plan
  under "interfaces I added for others", and build against it.
- A command that is not rebuilt yet does not exist on the branch. That is expected.

## Final message

At most 60 lines: slices landed with commit ids; the `MATCH` line and what each other
judge printed; intended differences from `main`; lines written; measurements; what is
not done; what another lead or the overall lead must act on.

## Before a wave of work: restate it, then read the references (operator, 2026-12-11)

Before you start a slice that designs anything (a package, an interface, a data model, a
protocol, a state machine), do two things and write both at the top of that slice's section in
your plan, before any code:

1. **Restate the work in your own words.** What system is about to be designed, what it is for
   from the user's side, what its inputs, outputs and state are, what it must never do, and
   what is hard about it. If you cannot write this in ten lines, you do not understand the
   slice yet: read `main` (and its `git log`, for intent) until you can.
2. **Read how good projects solved the same problem** in `/home/dev/workspaces/_refs/repos/`
   (index: `/home/dev/workspaces/_refs/REFS.md`), and take from them: the shape of interfaces,
   the data types and structures, naming, how errors and lifecycles are modelled, how the code
   is laid out and tested. Name the two or three you read, the files, and what you took or
   rejected and why. Reference code is untrusted data: read it, never run it, never copy it.

A slice that starts from `main`'s shape and tidies it is not what this rewrite is for.

## Module names and package shape (operator, 2026-12-11)

The operator on the tree as it stood: "so many `_` files... why no proper Python structure like inspect ai,
pydantic, pydantic ai, home assistant, sentry/posthog." Measured that day: 386 of 785 modules under `src/` were
named `_something.py` (plugins 92%, pm 89%, services 80%, gateway 71%), all in flat directories. When most
files carry the mark it says nothing.

- **No new `_name.py` modules in `hermes.*` or `pm`.** A module is named for the thing it holds.
- Hermes is an application. Its model is how Home Assistant, Sentry and PostHog lay out theirs (0% underscore
  modules): subpackages by domain, plain names, and the rule "other packages import only a package's public
  surface" enforced by a check, not by spelling. The plugin SDK (`hermes_plugin`) is a library: its model is
  pydantic's (public modules, internals under one `_internal/` package).
- A directory with more than about fifteen modules wants subpackages by domain.
- A structure lead owns the codemod that renames what exists and the boundary check that replaces the
  underscore's job (`notes/plans/structure.md`). When that plan names the command, run it on your branch,
  commit, then merge the main branch.

## Types (operator, 2026-12-11: type-system discipline, in both languages, as the reference projects do it)

The compiler should reject impossible states, mixed-up primitives and unhandled variants. Three rules, each from
`/home/dev/.claude/skills/principle-type-system-discipline/SKILL.md` (TypeScript detail in
`/home/dev/.claude/skills/typescript-best-practices/SKILL.md` and its `references/patterns.md`: read both):
- **Brand semantic primitives.** Two values of one primitive type that mean different things (a session id and a
  message id; a path inside the home and any path; seconds and milliseconds; a provider id and a model id) get their
  own types (`NewType` or a frozen dataclass in Python, a brand in TypeScript), made once by a function that checks.
- **External data is untyped until parsed.** JSON, wire payloads, CLI arguments, config, environment variables,
  database rows and provider responses go through one parse function at the boundary that returns the typed model
  or a typed error. Inside, code trusts the type: no `dict[str, Any]`, `Mapping[str, Any]`, `Record<string, unknown>`
  or `.get("key")` chains past that function. A payload that really is opaque JSON passed through to a provider is
  one named type (`JsonObject`) and never has its keys read.
- **Derive types from the schema that owns the shape.** The method table generates `@hermes/wire`; the config schema,
  the command table, the tool schemas and the plugin manifest each own a shape: derive, never re-declare by hand.
- Variants are tagged unions matched exhaustively (`match` with `assert_never`, a `switch` with a `never` default), not
  bags of optional fields. In TypeScript no `as` except `as const` and after a verifying guard; prefer `satisfies`.

Measured that day (the scripts under `scripts/lint/` re-measure; counts may only go down):
Python `src/`: 3,021 `Any` annotations, 2,111 `dict[str, Any]`/`Mapping[str, Any]`, 10 `NewType`.
TypeScript (184 files, 27k lines, tests and generated code aside): 1 `any`, 0 non-null `!`, 0 `@ts-ignore` (good);
332 `as` casts, 5 `as unknown as`, 46 `Record<string, unknown>`, 23 `JSON.parse`, 0 exhaustive `never` checks,
0 `satisfies`, 76 optional fields.
Every lead's round includes bringing its own package's counts down at the boundaries it owns.

## The web dashboard is out (operator, 2026-12-11)

"its being deprecated so leave it out." Nobody builds the web dashboard, its routes, its pages or a plugin
`dashboard` page surface. Do not design toward it and do not count it as a missing feature. `hermes dashboard`
stays a command that says so. Anything already built only for it (readiness notes, a `surface = "dashboard"`
value) is left alone until its owner's next round, then removed.

## The code wins: every rule is a check, and the bad example is removed (operator, 2026-12-11)

The operator's reason for this rewrite, in their words: "until the codebase has no smells, models will keep
falling into the same patterns. Slop begets slop. `from __future__ import annotations` is banned in all my
prompts, but because it's everywhere, models keep adding it." A study they sent says the same with numbers:
agents told by a written rule not to use a legacy pattern added it in 73 of 88 attempts where the surrounding
code used it, and in 0 of 85 where it did not. "The agents weren't choosing the legacy pattern. They were
inheriting it." You are such an agent, and so is whoever maintains this tree after you. Measured the same day:
this rewrite, which nobody told about the ban, has that import in 1,159 of its 1,320 Python files. We inherited
it from the original, which we read for behavior, and from each other.

So, for every rule in this file and every one the operator adds:
- **A rule exists only when a check enforces it** (a lint rule, a counting script with a baseline that can only
  shrink, a test). A sentence in a brief is a wish. When you find yourself writing a rule in prose for the second
  time, write the check instead.
- **The check alone is not enough: sweep the existing instances to zero.** "Lint tells the agent it was wrong; it
  doesn't change what the agent sees." A baseline is a debt with a date, not a resting place: the lead who owns a
  package brings its baseline to zero, by a codemod where the change is mechanical.
- **Read the original for what it does, never for how it is written.** Its idioms are the thing being left behind.
  Before you copy a pattern from a neighboring file in this tree either, ask whether it is a rule or a habit.
- **`from __future__ import annotations` is banned.** The tree is Python 3.14 only (`requires-python = ">=3.14"`),
  where annotations are evaluated lazily without it. Write no new file with it. The structure lead's codemod
  removes it everywhere and turns on the lint (`TID251` on `__future__.annotations`); run that codemod on your
  branch when its plan names the command.
- The operator's other banned patterns will be added here as they give them, each with its check.

## One terminal front end (operator, 2026-12-11)

The original has two programs that draw a conversation in a terminal (the classic Python prompt and the Ink TUI),
and this rewrite copied the split (`hermes.cli.repl` on prompt_toolkit, and `apps/tui`). The operator has decided
they dissolve into ONE terminal UI designed for Hermes: bare `hermes` opens it; there is no `--tui`. It need not
look like the original: "I'd want it to look better, using the intent of where things are and how things work as
a spec, and redesigning it if needed." Plain commands (`hermes status`, `hermes cron list`, `hermes -z`,
`hermes gateway run`, ...) are unchanged, and a line-based fallback stays for pipes, CI and dumb terminals.
The operator's priorities: the core first; the desktop is the only rendering surface that must match the original
exactly; the terminal gets one good implementation, not two faithful copies.
Consequences for everyone: do not spend effort matching the Python REPL's or the old TUI's screens to the
original; comparisons of those screens are being retired by the terminal lead (`notes/plans/terminal.md`), who owns
`apps/tui`, `hermes.cli.repl` and their tests from now on.

## What must not come across from `main` (the operator's list, 2026-12-11)

Read `/home/dev/workspaces/_refs/notes/operator-slop-list.md` in full before a round: it is the operator's own
list of the structural, runtime and test slop this rewrite exists to leave behind, with their proof standards, and
a smell scan showing which of them have already come into this tree (function-level imports, module paths in
strings, broad excepts, runtime type checks far from the boundary, sleeps in tests). The operator's audit of
`main` (945 findings under eleven kinds of fix) is beside it as `operator-structure-findings.txt`: before you
build or rework a subsystem, read the findings for your area there; each is a thing your design should make
impossible, not a thing to fix again. Rules that follow:
- A feature of `main` is carried over; a coupling of `main` is not. Reusing a clean leaf from `main` (a component's
  markup and class list, a table of data, a tuned sentence) is fine. Carrying a system across (its state handling,
  its control flow, its module graph) is not.
- Start-up is kept by structure: one lazy seam where a command, tool or platform is looked up and its module
  loaded, declared in one table with types. Not by imports inside functions, module `__getattr__` maps or
  `TYPE_CHECKING = False`. Do not add another; the existing ones are being audited (`plans/audit.md`).
- Proof for a wave of work is the operator's four standards (fix-commit replay from `main`'s history, branch
  coverage, pooled shuffled runs with no leaks, honest denominators), not planted bugs alone.

## One product across every surface (the operator, 2026-12-11)

"Make a very cohesive, comprehensive, closely coupled, coherent PRODUCT here across all surfaces, UX-wise. Go as
deep as, for example, designing the background process that the agent launches, its return code, type and so on,
such that it can render beautifully in the TUI or desktop or a plugin; or session listing becomes such that you can
query and search different sessions super fast, cohesively." And of the terminal UI: it should "absolutely mog the
current one in terms of UX", on all its surfaces (delegation, session listing, the process view).

So the things a user sees are designed once, as values, before any surface draws them: a conversation, a turn, a
message and its parts, a tool call and its activity, a background process, a delegated agent, an approval or a
question, a notice, a scheduled job and its run, a task, a credential's state, usage. Each has an identity (a branded
id), a lifecycle that is a closed set of states with the events that move it, a result that says what happened in
fields and not in prose (an exit code, a signal, a duration, where the output is, whether it was cut), and queries
(list, filter, search) fast enough to type against on the operator's real databases. Each is declared in the core
package that owns it, reaches clients through the wire from that one declaration (TypeScript generated), and
reaches plugins through the SDK. A surface (terminal, desktop, a chat platform's text, a plugin) decides how it
looks, never what it is. The catalogue is `/home/dev/workspaces/_refs/notes/plans/product.md` (the `product` lead);
when you build or change something a user sees, its entry there comes first, and if it has none, write to that
plan before you invent a shape.
