# imports: the hoist codemod (late imports paid mechanically)

Worktree `/home/dev/workspaces/_refs/wt2/imports`, branch `rw/imports`, from `rewrite/first-principles` at beefe6c19f.
Brief: the overall lead's kickoff (2026-12-12 ~01:00), RESUME-1710.md, FRESH.md, audit.md.

Status: building the tool (slice 1).

## Restated

About 1,517 imports sit inside function bodies (`slop.py --list late_import`). The fast start comes from one
lazy seam (the command table); the rest buy nothing and teach the next agent to write more. The tool
`scripts/structure/hoist.py --package P [--write]` moves each such import to the module's top, unless the move
would change what the program does: a declared seam (a), an optional or platform library (b), an import cycle at
import time (c, decided on the import-time module graph, confirmed by importing every module of the package in a
fresh interpreter), a module on the start-up path that would load more (d, decided on the measured set of modules
`hermes --version`, `hermes --help` and the rpc backend's `hello` load), or a name clash at module scope (e).
Hard parts: the import-time graph (function bodies and `if TYPE_CHECKING:` excluded; parents run before
children; `from p import name` needs p complete, `from p import sub` does not), optional libraries reached
transitively through our own modules, and names that change meaning when moved to module scope.

## Slices

1. [ ] The tool, proven on a copy of the main branch (all packages): ty, ruff, boundaries, fresh imports, start-up
   medians, the suite. MERGE POINT when green (the tool alone).
2. [ ] "From imports" rows in each running lead's plan.
3. [ ] Applied: hermes.model, hermes.cron, hermes.plugins, hermes.slash, hermes.services, hermes.services.kanban,
   pm, hermes_plugin; a merge point each.
4. [ ] hermes.model's lazy root removed (callers import the owning submodule).
5. [ ] Cycles: three worst packages, rows in the owners' plans; fixed in packages applied here.

## Progress log

- 01:10 worktree made at beefe6c19f. Late imports on it: 1,517 (cli 518, gateway 217, tools 156, rpc 115,
  plugins 103, services 86, model 83, agent 57, core 52, pm 66, slash 43, store 10, cron 8, sdk 3).
- Found: `slop.py`'s table mode raises KeyError 'config_read' (its short-name map lacks the kind); fixed here.
