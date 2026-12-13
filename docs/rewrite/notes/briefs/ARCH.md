# Brief: survey one subsystem of the old code for the rewrite

Read `/home/dev/workspaces/_refs/notes/briefs/COMMON.md` first.

You own one subsystem (named in your kickoff) of the ORIGINAL tree at
`/home/dev/workspaces/_refs/hermes-baseline` (read-only). The lead will design the
rewritten architecture from your report, and other agents will rewrite the subsystem from
it, so the report must be precise about what users can observe and candid about what is
accidental.

Use `git log` (subjects, bodies, `-S` pickaxe, `git blame`) to learn WHY a thing exists
before you call it bloat. Use `wc -l`, `rg`, and import graphs for sizes and coupling.

## Report

Write `/home/dev/workspaces/_refs/notes/arch/<subsystem>.md`, at most 500 lines, with
exactly these sections:

1. **Purpose** — what this subsystem does for an end user, in five lines.
2. **User-facing contracts (must stay 1-to-1)** — the complete list of what a user,
   a config file, an on-disk file, a wire protocol or another product surface can
   observe: commands and flags, config keys, env vars, file layouts and formats, DB
   tables, RPC methods and event names, tool names and JSON schemas, exit codes,
   prompts and visible strings that tests or users depend on. Point at the source of
   truth for each (`path:line`). This list is the acceptance checklist for the rewrite.
3. **Module map** — the main modules with line counts, what each owns, and the
   dependency direction. Mark the entry points and the hot startup path.
4. **State and lifecycles** — every piece of state (in memory, on disk, in SQLite),
   who owns it, who else writes it, and its lifecycle. List each state machine you can
   identify (states, events, the transitions that code guards) and each implicit
   invariant the code relies on but does not enforce in one place.
5. **Bloat map** — concrete deletable or collapsible mass with evidence and an estimated
   line count for each item: duplication (name both copies), forwarding wrappers,
   re-export shims, compat layers for old versions, dead code (no callers: show the
   `rg` proof), god-file splits that are only a file split of one function family,
   repeated shape assumptions, comment archaeology, flags nobody sets, parallel
   implementations of one concept. Rank by lines saved.
6. **Conflicts** — where this subsystem disagrees with another about ownership,
   lifecycle, identity, paths, or concurrency (two sources of truth, two lock schemes,
   two caches of one fact, sync vs async assumptions). Name both sides with pointers.
7. **Misaligned execution** — places where the code clearly fails to do what the
   feature intends (dead branches that were meant to run, a guard that never fires, a
   setting that is read but ignored). Evidence required.
8. **Performance** — what runs at import time and at startup, the heaviest imports
   (measure with `python3 -X importtime` if the env allows, otherwise count), obvious
   O(n) scans on hot paths, subprocess spawns.
9. **Proposed shape** — the smallest clean design you would build for this subsystem
   if starting today: core data types first, then modules (name, job, rough lines).
   Give a target line count and say which user-facing contracts constrain it.
