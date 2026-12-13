# Plan: structure (the Python tree's shape, the codemod that applies it, the check that keeps it)

Lead id `structure`. Worktree `/home/dev/workspaces/_refs/wt2/structure`, branch `rw/structure`, wrapper
`/home/dev/workspaces/_refs/wt2/structure.sh`. Scratch `_refs/tmp/structure/`.

## Hand-over (for the overall lead and every lead)

**Merge point 1, the tool (tree not converted): `rw/structure` at `76464aca21`.** Adds only
`scripts/structure/{apply.py,layout.toml,measure.py}` and `scripts/lint/boundaries{.py,.toml}` (not yet wired
into `just check` or the tests). Nothing else changes. Merge it now.

**Merge point 2, the converted tree: `rw/structure` at `b74d492205`.** In order: `c018c4a1f4` (the boundary
check wired into `just check` and the suite, its 19-line baseline, the structure tests), `347bed9879` = **the
conversion** (the codemod's output on `c018c4a1f4`, nothing by hand; `c018c4a1f4` contains main at `72e64ac817`),
then `49397014b0`/`4500bff186` (the codemod also follows names in `contracts/intended/REASONS.md`, and its output)
and `b74d492205` (a test fixture). Green: see the progress log. For the overall lead:
- If main has not moved past `72e64ac817` (`git merge-base --is-ancestor rewrite/first-principles rw/structure`),
  merge `rw/structure`: `CONV` below is `347bed9879`.
- If it has, do the leads' steps 1 to 4 on main yourself with `CONV = 347bed9879` (merge `c018c4a1f4`, run the
  command, commit its output, `git merge -s ours 347bed9879`, `git merge rw/structure`), and write here the id of
  your commit of the command's output: that is `CONV` for the leads.
Until one of these lands, `CONV` is not on main and the leads only follow the rule in the next paragraph.

**Until the conversion lands on main, every lead:** write no new `_name.py` module in `hermes` or `pm`. Put a new
module where `layout.toml` puts its siblings (`rg '"src/hermes/<your package>/' scripts/structure/layout.toml`), named
for what it holds (rules below).

**The one command** (worktree root): `.venv/bin/python scripts/structure/apply.py` (`--check`: say what would move,
change nothing). It moves with `git mv`, rewrites imports and every string or doc that names an old path, writes the
new packages' `__init__.py` and adds public submodules to `__all__`. A second run prints `moved 0 files, rewrote 0`.

**The order, once the conversion commit `CONV` is on main** (`347bed9879` unless the paragraph above names another):
1. Commit or drop your own pending work. `git merge CONV^` (main as the conversion saw it; a normal merge).
2. Run the command. Then `ty check src`, `ruff check src --select F`, your tests. `git add -u` and commit as
   `structure: the layout codemod`: the command's output only, so it equals `CONV`.
3. `git merge -s ours CONV`. Main's conversion is the same moves you just made; this records it as merged
   without applying it twice. Skipping this step makes every line you changed next to an import the conversion
   also rewrote a conflict (measured on `rw/gateway`: 11 conflicted files; with this step, none).
4. `git merge rewrite/first-principles`: the rest of main, converted on both sides.
5. Run the command again. It prints `moved 0 files` unless step 4 brought old paths; commit what it does.

**The overall lead:** after the conversion lands, merge a lead's branch only once it contains `CONV` (an
unconverted branch merged into a converted main is the conflict of step 3 at the wrong end).

**When the command reports a file it has no row for** (`by rule (no row in layout.toml): src/.../_x.py -> .../x.py`):
that is a module your branch added under an underscore name. The rule moves it to `x.py` beside where it was. If
its siblings moved into a subpackage, or `x` is a poor name, give it its place for this run with
`--map src/hermes/gateway/_x.py=src/hermes/gateway/inbound/what_it_holds.py`, and add the row to `layout.toml` in the
same commit (the table is data; a row for a file main does not have yet is harmless). `needs a person:` lines are
a name its package's `__init__` also binds: choose another name with `--map`.

**When `scripts/lint/boundaries.py` reports your import** (after merge point 2): the module you import from
another top-level package is not in that package's `__all__` (a new package with no `__all__` exports nothing:
on `rw/model`, `hermes.services.memory` gives 7 such lines). If it is meant for other packages, add it to that
`__all__` (one line, and say so to its owner); else import what its package does export. Only the overall lead
adds lines to `scripts/lint/boundaries-baseline.txt`.

## The layout rules (one page, for the operator)

1. **Modules are named for what they hold, in plain words.** No leading underscore on a module or a
   directory in `hermes` or `pm`. A name says the thing (`inbound/routing.py`, `live/sessions.py`,
   `install/records.py`), not the role in the call graph (`_app`, `_agent`, `_live`, `_rows`, `_tool`, `_common`).
   A module that holds one tool's handler is `handler.py` (as `memory/handler.py` already was); one that holds a
   package's `hermes ...` commands is `commands.py` (as `gateway/commands.py` already was). Avoid names of the
   standard library a module might import itself (`json`, `platform`, `http`, `socket`, `select`, `html`, `secrets`)
   and of builtins: an importer's `from hermes.core import json` shadows its own `import json`. `types.py` is the
   accepted exception, and a module named for a platform or a command (`email`, `signal`, `profile`, `queue`)
   keeps that name.
2. **A directory with more than about fifteen modules of different kinds becomes subpackages by domain.**
   The test is "could a reader guess which subpackage a new file goes in". Exception: a directory of
   same-kind siblings (one per command in `cli/table`, one per platform in `gateway/platforms`, one per
   provider in `model/credentials/login`) stays flat at any size, as Home Assistant's `components/` and
   `helpers/` (82 modules) do. A leaf package (one platform, one tool family) keeps its entry in
   `__init__.py` (Home Assistant's integrations do the same); a layer package's `__init__.py` holds no behavior.
3. **A package declares its public surface with `__all__` in its `__init__.py`**: the names it hands out and
   the submodules other packages may import. The `__init__` docstring names each public module's job. Nothing is
   imported eagerly to build that surface (startup time); `__all__` naming a submodule costs nothing.
4. **Other top-level packages import only through `__all__`**: `hermes.tools.exec.backends.docker` is
   importable from `hermes.agent` only if `exec` is in `hermes.tools.__all__`, `backends` in
   `hermes.tools.exec.__all__` and `docker` in `hermes.tools.exec.backends.__all__`. Inside its own top-level
   package a module imports what it needs. `scripts/lint/boundaries.py` enforces this and the layering of
   `ARCHITECTURE.md`; known violations are named, with their owner, in `scripts/lint/boundaries-baseline.txt`,
   which can only shrink.
5. **The plugin SDK is a library, so it follows pydantic, not Home Assistant**: `hermes_plugin/__init__.py`
   exports the API, the public modules are `hooks`, `platform`, `provider`, `testing`, and everything else lives under one
   private package, `hermes_plugin/_internal/`, whose modules have plain names. Its users import it; Hermes's
   users never import `hermes`.
6. **Tests stay by kind** (`tests/property`, `tests/integration`, `tests/e2e`, `tests/differential`), named
   `test_<area>_*.py`. Typed records sit in the package that owns them (`types.py`, `records.py`), never in a
   shared `models` or `util` package.
7. **The tree root holds only what must be there**: the project files, the content users and the model see,
   and the two contract files `main`'s installs call by path (`hermes_bootstrap.py`,
   `hermes_cli/update_completion.py`). Each of those says so in its first docstring line, and
   `tests/integration/test_structure_root.py` fails if either moves.

## Judgements for the operator's eyes

1. **`hermes.core.json` and `hermes.core.platform` keep stdlib names.** Rule 1 says no; src does
   `from hermes.core import platform` (11 files), shadowing the stdlib's in that file. The core lead froze the kernel's names
   (others code against them), so the table leaves them; a rename is one row each and the codemod does the rest.
2. **`hermes.core` stays flat at 18 modules** (core lead: one kind, the kernel's vocabulary), as Home Assistant's
   `helpers/` (82) does. `cli/table` stays flat at 73 (one per command; the cli lead measured a data file as slower).
3. **Gateway's `http/` became `listener/`** (rule 1; the gateway lead's grouping otherwise taken as written).
4. **`plugins/install/` became `plugins/installation/`**: `install` is a function `hermes.plugins` exports, and a
   submodule of that name replaces the function on the package once imported. The codemod now refuses both forms.
5. **No module contents changed, so names like `processes_tool`, `launchd_and_tasks`, `in_conversation` carry a
   split the code does not have yet** (one module per kind is the next round's content change).
6. **Moving modules made 161 import blocks unsorted and 36 lines longer than 120** (`ruff --select I,E501`;
   main already has 445 E501 and neither rule is enforced). Sorting in the codemod would add a step that every
   branch must repeat in the same commit; left for `ruff check --select I --fix` per package.
7. **The baseline holds 19 crossings** (`scripts/lint/boundaries-baseline.txt`, owner on each line): 10 into
   `hermes.plugins`' bindings and runtime from agent, cli, gateway, rpc and slash (the plugin host's surface is
   undeclared: its owner should export a `bindings` facade or declare them), 2 of `hermes.cli.box_table` from
   plugins, `pm.environments.boot` from services, `hermes.model.provider_table` from plugins, cron's tool internals
   from cli, a skills manifest from cli, and 3 upward: rpc's automation handlers into `hermes.cron`, and tools'
   `specs.agent` into `hermes.cron.tool.manage`.
8. **`SOUL.md` at the root** is read by nothing here (table below).

## The tree root, entry by entry

| Entry | Why it is at the root | Verdict |
|---|---|---|
| `pyproject.toml`, `uv.lock`, `package.json`, `pnpm-lock.yaml`, `pnpm-workspace.yaml`, `tsconfig.base.json`, `justfile`, `flake.nix`, `flake.lock` | the tools read them there (uv, pnpm, tsc, just, nix) | stay |
| `README*.md` (4), `SECURITY*.md` (2), `LICENSE` | what a person or GitHub reads first | stay |
| `ARCHITECTURE.md`, `DECISIONS.md`, `decisions.tsv` | the rewrite's contract and decision log, named from every brief | stay (could join `docs/` after the rewrite) |
| `src/` | `hermes` (the application) and `pm` (stdlib-only provisioning): the src layout, as pydantic and Home Assistant's packaging do | stay |
| `sdk/` | `hermes_plugin`, the plugin SDK: its own distribution, so its own `sdk/python/pyproject.toml` | stay |
| `plugins/` | the bundled plugin ports (each a plugin package with `plugin.toml`); they import only `hermes_plugin` | stay |
| `apps/`, `packages/` | the TypeScript workspace: `apps/{desktop,tui}`, `packages/wire` (pnpm workspace convention) | stay |
| `tests/` | the Python suite by kind (`property`, `integration`, `e2e`, `differential`) | stay |
| `contracts/`, `formal/` | the judges: `main`'s golden files, the TLA+ models | stay |
| `scripts/` | the repository's own tools (`contracts`, `lint`, `structure`, `test`, `compat`, `metrics`, `store`) | stay |
| `skills/`, `optional-skills/`, `plugin-catalog/`, `locales/`, `assets/`, `docs/` | content users or the model see, carried from `main` unchanged; package data globs and `main`'s paths name them | stay |
| `packaging/` | installers (`install.sh`, `install.ps1`, `install.cmd`), activation scripts, Docker, Nix, Termux: the URLs `main`'s docs give point here | stay |
| `cli-config.yaml.example` | `install.sh` copies it into a new home (`packaging/install.sh:459`), and `main`'s installs do the same by this path | stay |
| `hermes` | `./hermes ...` from a checkout, 10 lines; `main` has the same script | stay |
| `hermes_bootstrap.py`, `hermes_cli/update_completion.py` | contracts with every `main` install: its launcher imports the first, its updater runs the second by path. Each says so in its first docstring line; `tests/integration/test_structure_root.py` fails if either moves or loses that line | stay (they cannot move) |
| `SOUL.md` | carried from `main`'s root; nothing in this tree reads it (a home's `SOUL.md` comes from `hermes.agent.prompt`'s default) | judgement: move to `docs/` or drop; left for the operator, since `main` ships it |

## Restatement (before any code)

What is being designed: the module layout of one application package (`hermes`), one stdlib-only
provisioning package (`pm`) and one small library (`hermes_plugin`), about 800 modules written by fifteen leads
in parallel. From the user's side nothing changes: commands, config, files in the home, entry points and the
plugin import name stay. The readers are the operator and the leads. Inputs: today's tree and the convention
each lead used (leading underscore = private). Outputs: a move table (data), a codemod that applies it to any
branch, a boundary check that replaces the underscore's job, and the converted tree. State: the table; the
baseline of known violations. It must never: rename anything a user sees, change a module's contents beyond
names, or make two branches that both ran it conflict on the moves. Hard parts: (a) idempotence and
convergence (five branches convert independently, then merge, so every edit must be a pure function of the
table and the file); (b) names used as strings (`"hermes.x:fn"` handlers, lazy `__getattr__` tables,
`-m` launches, monkeypatch targets, `Path(__file__).parents[N]` depths, sibling data files); (c) a public
surface that keeps exactly what the underscore said, no more and no less.

## What the references do (read, not run)

| Project | How it says what is public | How it stops reach-ins | Names, subpackages |
|---|---|---|---|
| Home Assistant (`homeassistant/`) | an integration's root; core modules are all public | pylint plugin rule `home-assistant-component-root-import` (2 disables in the clone, e.g. `homeassistant/helpers/trigger_template_entity.py:18`); ruff `banned-api` bans `tests` and retired libraries (`pyproject.toml:877`); hassfest checks manifest dependencies | 0 of 275 core modules underscored; `helpers/` is 82 flat noun modules (`entity_registry.py`, `ratelimit.py`); `const.py`, `exceptions.py`, `util/` |
| Sentry (`src/sentry/`) | everything importable; a few re-export modules | `tools/flake8_plugin.py`: targeted import rules (S005 "do not import models from sentry.models", S007 "no `sentry.testutils` in production") | 165 top-level entries, domain packages (`integrations/github/`, `issues/`), `constants.py`, `exceptions.py`, `utils/` |
| PostHog (`products/<x>/backend/`) | a `facade/` package per product (`products/architecture.md` §1: "facades as the only public interface"), contracts as frozen dataclasses | Hoglint zones and exports (`tools/hoglint/presets/posthog.toml` `[zones]`, `[exports.facade]`); existing violations are debt in a generated ledger (`hoglint.ledger`) that "a change must not add" to; replaced `tach.toml` | domain subpackages (`logic/`, `presentation/`, `facade/`), plain names |
| pydantic | `pydantic/__init__.py` `__all__` and a lazy `__getattr__` over `_dynamic_imports` (line 225, 382) | everything private lives in `_internal/` (one underscore directory) | public modules are nouns (`fields.py`, `types.py`, `networks.py`) |
| inspect_ai | each public subpackage's `__init__` re-exports from private `_x.py` siblings (`model/__init__.py`) | the underscore, everywhere (353 of 912), plus `_util/`, `_cli/`, `_display/` | library convention |
| pydantic-ai | `pydantic_ai/__init__.py` exports; public modules (`messages.py`, `tools.py`, `models/`) | underscore modules (`_agent_graph.py`, 265 of 534) | library convention |

Taken: the application convention (Home Assistant, Sentry, PostHog) for `hermes` and `pm`: plain names,
domain subpackages, the boundary in a tool. From PostHog, the ledger of known violations that only shrinks
and the idea that a package's surface is declared, not inferred. From Home Assistant, the "root import"
rule (import through the package's front) and the tolerance for a flat directory of same-kind siblings.
From pydantic, the one `_internal/` package for a library. Rejected: inspect_ai's and pydantic-ai's
per-module underscore for the application (it is what we have and it says nothing at 50%); a `facade/`
subpackage per package (PostHog's, which needs re-export modules: a content change, out of scope this round,
and an eager-import cost on start-up). For the check: considered import-linter (layers and forbidden
contracts fit, but a "public surface" contract would enumerate every private module, and it brings `grimp`),
tach (the closest fit, "interfaces" and "layers", but a Rust binary dependency, and PostHog moved off it),
ruff `flake8-tidy-imports.banned-api` (no per-directory rules, no "everything except" form). Chosen: a 250-line
stdlib script, `scripts/lint/boundaries.py`, reading `__all__` with `ast`.

## Progress log

- 2026-12-11: references read; rules written; `scripts/lint/boundaries.py` drafted; move table generated
  (`scripts/structure/layout.toml`, 407 moves). Next: `scripts/structure/apply.py`.
- 2026-12-11 (resumed after the usage window): the "wip" commit (845 files, the codemod applied to a tree main had
  since moved past, suite never read) discarded with `git reset --hard 76c2694735`; its script fixes kept
  (fe1d2aacbf). Main merged (156 commits). The codemod re-applied cleanly on the moved tree: 443 moves, ty clean,
  ruff F as main (2 lines, `tests/property/test_core_home.py`), second run changes nothing.
- Table (4e338df3eb): the gateway lead's grouping folded in (`inbound`, `delivery`, `process`, `service`, `api`;
  their `http/` is `listener/`, rule 1); `plugins/install/` is `plugins/installation/` (`install` is a function
  `hermes.plugins` exports lazily: the submodule would shadow it once imported; the check now catches this);
  rows for the leads' new underscore modules (`model/_named` ->
  `custom_endpoints`, `agent/_delivery` -> `notice_delivery`, `tools/mcp/_pictures` -> `result_images`,
  `tools/vision/_native` -> `media/vision/in_conversation`, `store/_skill_turns` -> `skill_turns`); `[public]`
  regenerated from main plus every file a lead branch added (a plain name was public).
- Codemod (5732039e3c): an old plain name also bound another way in a file (a field `platform: str`) keeps the
  import's old name with `as` instead of renaming every `platform` in the file; docs rename a plain old name only as
  the package's own "`name`", never `platform.machine()` or `json.dumps`.
- Proven on scratch clones of `rw/gateway` (82f6d60b86) and `rw/compat` (fd923aea24) with the hand-over's order:
  0 conflicts, second run `moved 0`, ruff F clean, ty: compat clean, gateway the same 2 errors its branch has
  unconverted (`ChatRef.parent_id`, in progress). Without step 3 (`-s ours`), gateway's merge had 11 conflicted
  files. Logs `_refs/tmp/structure/prove-{gateway,compat}.txt`, script `_refs/tmp/structure/tool/prove_branch.sh`.
  Merge point 1 recorded: e329182193.
- 76464aca21, folding in the core and model sections: `hermes.core` gets no rows (the core lead: its names are
  frozen and other leads import them; flat is right for one kind of module). I had renamed `core/json.py` and
  `core/platform.py` for rule 1; dropped, and left as a judgement for the operator below. `store/_lineage.py` ->
  `lineage_overlay.py` (rw/core adds a new public `lineage.py`; a row to it would collide). `[public]` has rw/model's
  `routing`, `views`. The codemod now refuses a plain-named module whose name its package also hands out as
  something else (`hermes.model.resolve`, module and function: `from hermes.model import resolve` is ambiguous).
  Merge point 1 moved to 76464aca21.
- c018c4a1f4: the boundary check wired (`just check` recipe `boundaries`, `tests/integration/test_structure_boundaries.py`),
  its baseline (19 lines, in the converted names, so the codemod leaves it as it is), plugins beside layers 2 to 4;
  `tests/integration/test_structure_layout.py` (the codemod on small trees; the tree holds no `_x.py`) and
  `test_structure_root.py`. Then 347bed9879: the codemod's output only (853 files; identical to a scratch run).
  Running: the sharded suite with `--main` on 347bed9879, log `_refs/tmp/structure/suite-C.txt`.
- 49397014b0 + 4500bff186: the codemod also follows code names in `contracts/intended/REASONS.md` (prose; it
  named `hermes.gateway._routing` and `_http`); no golden file under `contracts/` names a module path.
- The check failing on a deliberate reach-in (scratch copy of the converted tree, `_refs/tmp/structure/reachin-demo.txt`):
  `src/hermes/cli/reachin_demo.py` with `from hermes.gateway.inbound.routing import Router` ->
  `boundaries: 1 new, 0 stale ... reaches past the package's __all__: hermes.gateway.inbound.routing`, exit 1;
  removed, exit 0. From `hermes.tools`, the same import is also reported as a higher layer.
- Counts (`scripts/structure/measure.py`), main -> converted: underscore modules 386 of 745 -> 0 of 735 (the SDK's 5
  private modules are plain names under its one `_internal/` package); imports into another package's underscore
  module 17 -> 0; largest directories `cli/table` 73 (kept: one per command), then `cli/commands` 56, `gateway` 31,
  `pm` 27, `plugins` 26, `cli/repl` 20 -> `core` 18 (kept), `model` 17, `agent` 16, `store` 16, `cli/commands` 14;
  boundary violations 19 (16 past `__all__`, 3 upward), baseline 19 lines.
- Suite on 347bed9879 (`scripts/test/shards.py --main`, `_refs/tmp/structure/suite-C.txt`): 3547 passed, 151 failed,
  34 skipped (reasons in the log: 8 `status --full` not built, 6 live, 5 bridge sandbox, 3 TUI bundle, ...), 9 xfailed.
  Every failure re-run on the unconverted c018c4a1f4 (`base-part{1,2,3}.txt`): 148 fail there the same way (version
  line `OpenAI SDK`, skills `dir_hash`, repl status-bar cwd, profile and doctor differentials, completion bash, slash
  registry, the type ratchet: all main's); 1 was mine (the boundary test's fixture used the real path
  `src/hermes/tools/registry.py`, which the codemod rewrote; fixed b74d492205, the three structure tests pass); 2 are
  timing flakes that pass on re-run (`test_tools_mcp_lifecycle` 2 of 2, model recovery 500 1 of 2).
- `ty check src`: clean, as main. `ruff --select F`: the same 2 lines as main. Contracts: `MATCH: 494 of 497`,
  the same 3 as main (`db/cron__executions.db.sql`, `db/projects.db.sql` missing, `home/layout.txt` differs).
- `hermes --version`, 5 alternating runs twice (`tool/startup.py`): main 32 and 31 ms median, converted 32 and 30 ms
  (one cold first run of 1274 ms compiling the new paths). Both import the same 96 modules (`-X importtime`): the new
  `__init__` files are not on that path; every new `__init__.py` holds a docstring and `__all__` only.
- Recipe re-proved against these commits (`tool/prove_branch2.sh`): `rw/gateway` 5243274dcc and `rw/model` 4a8a9c1ebd,
  0 conflicts, second run `moved 0` (model: `rewrote 1`, its own new REASONS line, which is what step 5 is for);
  ty clean on model, gateway's same 2 in-progress errors. Merge point 2 recorded: b74d492205.

## From tools (2026-12-11): how `hermes.tools` groups, and what each module is called

The package's 211 modules (123 underscored) group by what a tool acts on. Root: no behaviour besides the
lazy surface in `__init__.py` (start-up: the root may import nothing heavy, `tests/integration/test_tools_import_cost.py`).
Moves only; every name below is plain. Where this differs from `scripts/structure/layout.toml`, this wins
(rows marked *). Subpackage `__init__.py` keeps a leaf family's public entry, as Home Assistant's integrations do.

| Group (subpackage) | What it acts on / holds | Modules (old -> new) |
|---|---|---|
| `registry/` * | the calling machinery, no tool: one row per tool, the pinned surface, one call to its result | `types.py` -> `registry/spec.py` (ToolSpec, ToolCall) + `registry/context.py` (ToolContext, ConversationState) + `registry/outcome.py` (ToolOutcome, Status, parts); `surface.py` -> `registry/surface.py`; `dispatch.py` -> `registry/dispatch.py`; `coerce.py` -> `registry/arguments.py` (schema-derived parse, round 3); `sanitize.py` -> `registry/strict_schema.py`; `spill.py` -> `registry/spillover.py`; `bridge.py` -> `registry/tool_search.py`; `registry.py` -> `registry/builtin.py` |
| `specs/` | the schemas as data, one module per family | `_common` -> `families`, `_host` -> `availability`, `_image` -> `image_capabilities` (as layout.toml) |
| `toolsets/` | the toolset table and `hermes tools` | `_table` -> `table`, `_platform` -> `platforms`, `_session` -> `selection` (as layout.toml) |
| `questions/` * | asking the person mid-turn | `ask.py` -> `questions/types.py`; `clarify.py` -> `questions/clarify.py` |
| `approval/` | the gate in front of dangerous calls | `_text` -> `texts`; `detect/` as layout.toml (`lexer`, `view`, `scan`, `table`, `matchers`, `expansion`, `paths`, `patterns`, `rules/{exec,floor,launch,hermes_ops,words,programs,windows}`) |
| `exec/` | a shell and its processes | `terminal`, `process_manage` -> `processes_tool`*, `_processes` -> `processes`, `_spawn` -> `spawn`, `_shell` -> `shell`, `_environment` -> `environment`, `_env` -> `child_env`, `_output` -> `output`, `_guards` -> `guards`, `_hints` -> `hints`, `_completion` -> `completion`, `local` -> `foreground`*, `policy`; `backends/` (`_base` -> `contract`*, one module per backend: `local`, `docker`, `ssh`, `singularity`, `modal`, `daytona`, `vercel`); `code/` -> `exec/code/`* (execute_code runs code in the same backends: `execute` -> `handler`, `_calls` -> `calls`, `_kernel` -> `kernel`, `_output` -> `output`, `_remote` -> `remote`, `_runner` -> `runner`) |
| `files/` | files on the backend | `_ledger` -> `ledger`, `_lint` -> `lint`, `_page` -> `page` (as layout.toml) |
| `web/` | search and extract | as layout.toml, but `_tool` -> `handlers`, `_select` -> `selection`* (`select` is a stdlib module) |
| `net/` | URL safety shared by web, browser, vision, media | `_address` -> `address`, `_http` -> `http_client`, `_policy` -> `ssrf`, `_secrets` -> `url_secrets`, `_website` -> `blocklist` (as layout.toml) |
| `browser/` | a web page in a real browser | `_cdp` -> `cdp`, `_local` -> `local`, `_cloud` -> `cloud`, `_supervisor` -> `supervisor`, `_state` -> `session`*, `_settings` -> `settings`, `_shot` -> `screenshot`, `_urls` -> `urls`, `_harness` -> `harness`, `_vault_*` -> `vault/{page,store}`*, `*_tool` -> `handlers/{cdp,exec,vault}`* |
| `desktop/` * | the user's desktop and the desktop app | `desktop.py` -> `desktop/app_tools.py`; `computer_use/` -> `desktop/computer_use/` (`_cua` -> `cua`, `_mcp` -> `driver_client`, `tool` -> `handler`) |
| `media/` | pictures and sound | `image/`, `stt/`, `tts/` as layout.toml (`_tool` -> `handler`, `_command` -> `command_providers`); `vision/` -> `media/vision/`* (`_tool` -> `handler`, `_image` -> `pixels`, `_source` -> `source`) |
| `knowledge/` * | what the agent remembers and knows how to do | `memory/` -> `knowledge/memory/`, `todo/` -> `knowledge/todo/`, `sessions/` -> `knowledge/session_search/`, `skills/` -> `knowledge/skills/` (names as layout.toml), `threats.py` -> `knowledge/threats.py` (screens memory and skill text) |
| `mcp/` | MCP servers | as layout.toml (`client/` subpackage) |
| `preview/` | the few words a UI shows beside a tool | as layout.toml |
| `delegation.py` * | `delegate_task`'s tool side | `delegate.py` -> `delegation.py` |

Empty `tools/cron/` (moved to `hermes.cron`) is deleted. Root after the moves: `__init__.py`, `delegation.py` and 15
subpackages. Public surface (`__all__` of `hermes.tools`): the names in `plans/tools.md`'s interface table, plus the
subpackages other packages use today (`approval`, `exec`, `mcp`, `media`, `knowledge`, `toolsets`, `preview`,
`questions`, `registry`, `desktop`, `browser`).

- (tools, resumed) New modules on `rw/tools` since the table: `src/hermes/tools/untrusted.py` (the
  `<untrusted_tool_result>` wrapper of results) -> `src/hermes/tools/registry/untrusted.py`;
  `src/hermes/tools/skills/plugin_skills.py` -> `src/hermes/tools/knowledge/skills/plugin_skills.py`. Please add both
  rows to `layout.toml` (the backends helper may add files under `tools/exec/backends/`, plain-named).

## From types-ts (2026-12-11): `hermes.rpc._tsgen` changed a little; the TypeScript half follows your rules

rw/types-ts eab6626d4a edits `src/hermes/rpc/_tsgen.py` (about 20 lines in `render()` and `_methods_block()`:
it now also emits `Brands`, `Types`, `EventKind` into `packages/wire/src/contract.ts`). If your codemod
renames the module, the edit moves with it; its `OUTPUT` path and `--check` stay as they are. The
TypeScript rules (`plans/types-ts.md`, rule 7) take yours where they meet: plain kebab-case names for what a
file holds, subdirectories by domain past about fifteen files, one public entry per package
(`index.ts` = your `__all__`), tests by kind, and the counting script sits beside yours in
`scripts/lint/` (`ts_types.ts`, baseline that may only shrink).
- 2026-12-11: apply.py idempotent on a scratch clone (443 moves; second run changes nothing; ty and ruff F clean).
  Adopted the tools lead's grouping (section below) except where an old module name would come back as a
  package name (`registry.py` -> `registry/__init__.py`, `desktop.py` -> `desktop/__init__.py`), and without the
  `types.py` split (a content change). Next: apply on rw/structure, tests, contracts, start-up time.

## From cli (run 4, 2026-12-11): should `cli/table`'s files be data and not modules? No: keep one module per command

The question: `src/hermes/cli/table/` holds 74 modules (one per top-level command, 452 rows, 3.9k lines, 0 behaviour:
each is `NODES = (C(...), ...)` of named-tuple literals). Could they be data files instead?

Why one file per command at all: start-up. `hermes --help` imports only `table/__init__.py` (the root row + the 74
one-line `TopRow`s); `hermes logs --help` or `hermes logs` imports that plus `table/logs.py`, never the other 73.
Measured (`_refs/tmp/cli6/tablebench/bench.py`, 15 runs each, in-process time of the load only, json and spec
already imported, load 21/24 so absolute numbers are high):

| Storage | median | range |
|---|---:|---:|
| one Python module per command, from `.pyc` (`table/gateway.py`, the second largest) | 0.42 ms | 0.28..0.70 |
| the same, `table/logs.py` (typical) | 0.26 ms | 0.21..0.47 |
| one JSON file per command, `gateway.json` (33 kB) | 0.16 ms | 0.13..0.31 |
| the same, `logs.json` | 0.05 ms | 0.05..0.10 |
| the whole table as one JSON file (321 kB) | 2.19 ms | 1.93..4.42 |
| all 74 modules imported | 8.40 ms | 4.26..10.80 |

Judgement (cli lead): keep `cli/table/` as one plain-named Python module per command, flat (your rule 2 exception
already names it). Reasons: (1) a single data file costs 2.2 ms on every command (8% of `--version`'s 26 ms budget),
so per-command files stay; between a module and a JSON file per command the difference is about 0.2 ms; (2) this
round the table also becomes the source of each command's typed arguments (operator's "Types" rule: argv parsed once
into a typed value derived from the command table's declaration): a Python class per command path that `ty` can
check is the declaration; JSON would need a code generator and a second, generated shape, which is exactly what the
rule forbids; (3) the rows are data already (literal named tuples, no behaviour, no imports beyond `hermes.cli.spec`),
and `table/__init__.py`'s docstring says so. Module names are the command names (`import_.py` for the keyword); none
starts with an underscore. Nothing in `cli/table/` needs a move in `layout.toml`.

`cli/commands/` (57 modules, 28 underscored, mixed kinds: handlers and their helpers) does want subpackages by domain:
cli proposes `commands/{auth,config,doctor,profile,sessions,status,...}/` packages (one per command family, the
handler in the package's `commands.py`-style module and its helpers beside it, plain names), and will apply your
codemod's moves for them when the command is named; list the rows you generate for `hermes/cli/**` here or in
`layout.toml` and cli will review them before running.

## From gateway (run 4, 2026-12-11): how `hermes.gateway` groups, and what each module is called

Counted on `rw/gateway` at c76d9a023b: 119 modules, 81 underscored (24 at the top level, 57 inside platforms).
The package has two halves: a fixed runtime (about 7k lines) and `platforms/` (same-kind siblings, flat at any size,
your rule 2 exception). The runtime groups by the path a message takes. Where this differs from `layout.toml`,
this wins (rows marked *). Moves only.

| Group | What it holds | Modules (old -> new) |
|---|---|---|
| root (public contract) | what adapters, plugins and other packages import | `types.py`, `adapter.py`, `config.py`, `keys.py`, `pairing.py`, `commands.py` (the `hermes gateway ...` handlers), `ondemand.py` (start/restart for other commands), `texts.py` (`_texts`: `main`'s words, used by every group) |
| `inbound/` | a platform message to an admitted turn | `_access` -> `access`, `_burst` -> `burst`, `_routing` -> `routing`, `_media` -> `media`, `_ledger` -> `ledger`* (the inbound dedupe ledger; it is admission's, not delivery's), `profile_routes` -> `inbound/profile_routes`*, `_commands` -> `chat_commands`, `_slash` -> `slash_host` |
| `delivery/` | a turn's events to what the chat sees | `_feed` -> `feed`, `_egress` -> `writes`* (`egress` says nothing to a reader: it holds the write lanes and the reply write log), `_progress` -> `progress`, `_display` -> `display` |
| `process/`* (layout's `lifecycle/`) | the long-running process | `_serve` -> `serve`, `_host` -> `host`, `_assemble` -> `assembly`, `_runtime` -> `runtime`, `_supervise` -> `supervisor`, `_fleet` -> `fleet` |
| `service/`* | the gateway as a login service | `_service` -> `service/systemd`*, `_service_other` -> `service/launchd_and_tasks`* (macOS launchd + Windows Scheduled Task) |
| `http/`* | the one HTTP listener and what is mounted on it | `_http` -> `http/server`, `_ingress` -> `http/platform_routes`* (adapters' webhook routes; not the API) |
| `api/` | the OpenAI-compatible API server and its routes | `_api` -> `api/openai`, `_runs` -> `api/runs`, `api/sessions` stays |
| `cron_host.py`* | the cron scheduler hosted per served profile | `scheduler` -> `cron_host` (it is not a scheduler: it hosts `hermes.cron`'s) |
| `bots/` (new this round) | Bot Chat, Inbox, rooms: the cron targets that are not chats | plain names from the start |
| `platforms/` | one adapter per platform, flat | as `layout.toml` (its 57 rows read right); `_plain` -> `plain_text`, `_web` -> `http_client` |

Public surface (`hermes.gateway.__all__`): the names in `plans/gateway.md`'s interface table, plus `ondemand`,
`commands`, `pairing`, `platforms`, `config`, `types`, `adapter`, `keys`, `api`. `__main__.py` stays (`python -m hermes.gateway`
is launched by name: by units `main` installed, `hermes.rpc`'s spawn and `ondemand`). The old name `hermes.gateway.run`
(`-m hermes.gateway.run` in units `main` wrote?) must keep resolving if any test or unit names it: grep before moving.

## From core (round 3, 2026-12-11): where the type vocabulary lives, and three store rows

The kernel's shared types are public, plain-named modules of `hermes.core` (merged to the main branch at e5f8e9b899;
the names are frozen, other leads import them now; a rename needs the overall lead): `hermes.core.ids` (branded ids),
`hermes.core.units` (seconds, milliseconds, epochs, byte counts), `hermes.core.secret` (`Secret`), `hermes.core.json`
(`JsonValue`, `JsonObject`, parse and narrow), `hermes.core.layout` (`HomePath` and every named path of a home),
`hermes.core.environ` (typed environment variables). Coming this round, same rule: `hermes.core.config.backups`
(copies of `config.yaml` in `backups/config/`) and `hermes.core.config.views` (typed section views). Please add
none of these to `layout.toml`; `hermes.core` has no underscore modules and keeps a flat layout (19 modules plus
`config/` and `redact/`, all one kind: the kernel's vocabulary and primitives).

`hermes.store`: `_lineage.py` is deleted by item 1 of my round (lineage is computed by query in a new public
`hermes/store/lineage.py`, and the schema-text helpers moved to a new `hermes/store/ddl.py`), so the row
`"src/hermes/store/_lineage.py" = "src/hermes/store/lineage.py"` must go: applied after my merge it finds no source,
and applied before it collides with the new file. The two other rows (`_state_main` -> `state_upgrade_steps`,
`_state_upgrade` -> `state_upgrade`) are fine; I will run your command on `rw/core` when your plan names it.

## From model (round 3, 2026-12-11): two module names changed on rw/model
`hermes/model/resolve.py` -> `routing.py`, `hermes/model/inventory.py` -> `views.py` (rw/model 393bc50dc5). The root
exports functions `resolve` and `inventory` lazily (PEP 562); a submodule of the same name shadows a lazily exported
name once anything imports it (the import system sets the package attribute), which broke 182 tests. Your
`layout.toml` line `"hermes.model" = [..., "inventory", ..., "resolve", ...]` should list `routing` and `views`, and the
rule "a submodule named in `__all__`" needs a check that no submodule name equals an exported name
(`tests/integration/test_model_root.py` checks it for this package).
## Appendix: the target tree, every row of `scripts/structure/layout.toml` (at 76464aca21)

Generated from the table's `[moves]`; paths relative to the package. A file not listed keeps its path. New
subpackages and their docstrings: `[packages]`; the submodules each package declares public: `[public]`.
Groupings that are a judgement are argued in the leads' sections above (tools, gateway, cli) and in the
table's `[packages]` docstrings (plugins: bindings, installation, runtime; rpc: live, transport; pm: artifacts,
disk, environments; cli/repl: display).

**hermes/agent** (30): `_compacting.py` -> `compacting.py`; `_delivery.py` -> `notice_delivery.py`; `_hooks.py` -> `plugin_hooks.py`; `_images.py` -> `images.py`; `_live.py` -> `redirect.py`; `_mutations.py` -> `mutation_check.py`; `_open.py` -> `setup.py`; `_turn.py` -> `turn.py`; `checkpoints/_git.py` -> `checkpoints/shadow_git.py`; `checkpoints/_prune.py` -> `checkpoints/retention.py`; `compaction/_assemble.py` -> `compaction/assembly.py`; `compaction/_compact.py` -> `compaction/attempt.py`; `compaction/_guard.py` -> `compaction/guard.py`; `compaction/_media.py` -> `compaction/media.py`; `compaction/_plan.py` -> `compaction/cut_plan.py`; `compaction/_policy.py` -> `compaction/policy.py`; `compaction/_rows.py` -> `compaction/row_kinds.py`; `compaction/_sample.py` -> `compaction/summary_input.py`; `compaction/_skills.py` -> `compaction/skills.py`; `compaction/_stubs.py` -> `compaction/stubs.py`; `compaction/_summary.py` -> `compaction/summary.py`; `delegation/_texts.py` -> `delegation/texts.py`; `prompt/_coding.py` -> `prompt/coding.py`; `prompt/_context_files.py` -> `prompt/context_files.py`; `prompt/_guidance.py` -> `prompt/guidance.py`; `prompt/_identity.py` -> `prompt/identity.py`; `prompt/_memory.py` -> `prompt/memory.py`; `prompt/_tail.py` -> `prompt/tail.py`; `prompt/_texts.py` -> `prompt/texts.py`; `review/_texts.py` -> `review/texts.py`

**hermes/cli** (51): `commands/_auth_add.py` -> `commands/auth/add.py`; `commands/_auth_logins.py` -> `commands/auth/logins.py`; `commands/_auth_menu.py` -> `commands/auth/menu.py`; `commands/_auth_pool.py` -> `commands/auth/pool.py`; `commands/_auth_status.py` -> `commands/auth/status.py`; `commands/_config_keys.py` -> `commands/config/keys.py`; `commands/_config_paths.py` -> `commands/config/placement.py`; `commands/_config_read.py` -> `commands/config/read.py`; `commands/_doctor_config.py` -> `commands/doctor/config.py`; `commands/_doctor_facts.py` -> `commands/doctor/facts.py`; `commands/_doctor_home.py` -> `commands/doctor/home.py`; `commands/_doctor_host.py` -> `commands/doctor/host.py`; `commands/_doctor_net.py` -> `commands/doctor/network.py`; `commands/_doctor_profiles.py` -> `commands/doctor/profiles.py`; `commands/_doctor_report.py` -> `commands/doctor/report.py`; `commands/_doctor_statedb.py` -> `commands/doctor/state_db.py`; `commands/_doctor_tools.py` -> `commands/doctor/tools.py`; `commands/_effective.py` -> `commands/config/effective.py`; `commands/_profile_archive.py` -> `commands/profile/archive.py`; `commands/_profile_channels.py` -> `commands/profile/channels.py`; `commands/_profile_clone.py` -> `commands/profile/clone.py`; `commands/_profile_create.py` -> `commands/profile/create.py`; `commands/_profile_identity.py` -> `commands/profile/identity.py`; `commands/_profile_manage.py` -> `commands/profile/manage.py`; `commands/_profile_names.py` -> `commands/profile/names.py`; `commands/_sessions_export.py` -> `commands/sessions/jsonl_export.py`; `commands/_sessions_filters.py` -> `commands/sessions/filters.py`; `commands/_skills_table.py` -> `box_table.py`; `commands/_status_facts.py` -> `commands/status/facts.py`; `commands/_tui_sessions.py` -> `commands/tui/sessions.py`; `commands/auth.py` -> `commands/auth/__init__.py`; `commands/config.py` -> `commands/config/__init__.py`; `commands/config_check.py` -> `commands/config/check.py`; `commands/config_paths.py` -> `commands/config/locations.py`; `commands/config_write.py` -> `commands/config/write.py`; `commands/doctor.py` -> `commands/doctor/__init__.py`; `commands/profile.py` -> `commands/profile/__init__.py`; `commands/sessions.py` -> `commands/sessions/__init__.py`; `commands/skills.py` -> `commands/skills/__init__.py`; `commands/skills_check.py` -> `commands/skills/check.py`; `commands/status.py` -> `commands/status/__init__.py`; `commands/tui.py` -> `commands/tui/__init__.py`; `repl/art/hero.txt` -> `repl/display/art/hero.txt`; `repl/art/logo.txt` -> `repl/display/art/logo.txt`; `repl/banner.py` -> `repl/display/banner.py`; `repl/chrome.py` -> `repl/display/chrome.py`; `repl/markdown.py` -> `repl/display/markdown.py`; `repl/skins.py` -> `repl/display/skins.py`; `repl/tips.py` -> `repl/display/tips.py`; `repl/toolrows.py` -> `repl/display/toolrows.py`; `repl/view.py` -> `repl/display/view.py`

**hermes/cron** (8): `_cronexpr.py` -> `expression.py`; `tool/_call.py` -> `tool/context.py`; `tool/_checks.py` -> `tool/arguments.py`; `tool/_ledger.py` -> `tool/executions.py`; `tool/_scan.py` -> `tool/scan.py`; `tool/_schedule.py` -> `tool/schedule.py`; `tool/_update.py` -> `tool/changes.py`; `tool/_view.py` -> `tool/summary.py`

**hermes/gateway** (84): `_access.py` -> `inbound/access.py`; `_api.py` -> `api/openai.py`; `_assemble.py` -> `process/assembly.py`; `_burst.py` -> `inbound/burst.py`; `_commands.py` -> `inbound/chat_commands.py`; `_cron.py` -> `cron_host.py`; `_display.py` -> `delivery/display.py`; `_egress.py` -> `delivery/writes.py`; `_feed.py` -> `delivery/feed.py`; `_fleet.py` -> `process/fleet.py`; `_host.py` -> `process/host.py`; `_http.py` -> `listener/server.py`; `_ingress.py` -> `listener/platform_routes.py`; `_ledger.py` -> `inbound/ledger.py`; `_media.py` -> `inbound/media.py`; `_progress.py` -> `delivery/progress.py`; `_routing.py` -> `inbound/routing.py`; `_runs.py` -> `api/runs.py`; `_runtime.py` -> `process/runtime.py`; `_serve.py` -> `process/serve.py`; `_service.py` -> `service/systemd.py`; `_service_other.py` -> `service/launchd_and_tasks.py`; `_slash.py` -> `inbound/slash_host.py`; `_supervise.py` -> `process/supervisor.py`; `_texts.py` -> `texts.py`; `platforms/_plain.py` -> `platforms/plain_text.py`; `platforms/_web.py` -> `platforms/http_client.py`; `platforms/a2a/_guard.py` -> `platforms/a2a/guard.py`; `platforms/a2a/_http.py` -> `platforms/a2a/http_server.py`; `platforms/a2a/_store.py` -> `platforms/a2a/task_store.py`; `platforms/a2a/_wire.py` -> `platforms/a2a/wire.py`; `platforms/bluebubbles/_inbound.py` -> `platforms/bluebubbles/inbound.py`; `platforms/buzz/_cli.py` -> `platforms/buzz/client.py`; `platforms/buzz/_cursors.py` -> `platforms/buzz/cursors.py`; `platforms/buzz/_inbound.py` -> `platforms/buzz/inbound.py`; `platforms/buzz/_nostr.py` -> `platforms/buzz/nostr.py`; `platforms/buzz/_settings.py` -> `platforms/buzz/settings.py`; `platforms/discord/_chats.py` -> `platforms/discord/chats.py`; `platforms/discord/_commands.py` -> `platforms/discord/commands.py`; `platforms/discord/_files.py` -> `platforms/discord/uploads.py`; `platforms/discord/_format.py` -> `platforms/discord/format.py`; `platforms/discord/_policy.py` -> `platforms/discord/policy.py`; `platforms/discord/_rest.py` -> `platforms/discord/rest.py`; `platforms/discord/_socket.py` -> `platforms/discord/gateway_socket.py`; `platforms/email/_mailbox.py` -> `platforms/email/mailbox.py`; `platforms/email/_sender.py` -> `platforms/email/sender.py`; `platforms/google_chat/_auth.py` -> `platforms/google_chat/auth.py`; `platforms/google_chat/_format.py` -> `platforms/google_chat/markup.py`; `platforms/google_chat/_idtoken.py` -> `platforms/google_chat/id_token.py`; `platforms/google_chat/_inbound.py` -> `platforms/google_chat/inbound.py`; `platforms/line/_answers.py` -> `platforms/line/answers.py`; `platforms/line/_inbound.py` -> `platforms/line/inbound.py`; `platforms/matrix/_api.py` -> `platforms/matrix/api.py`; `platforms/matrix/_emphasis.py` -> `platforms/matrix/emphasis.py`; `platforms/matrix/_html.py` -> `platforms/matrix/message_html.py`; `platforms/matrix/_inbound.py` -> `platforms/matrix/inbound.py`; `platforms/matrix/_markdown.py` -> `platforms/matrix/markdown.py`; `platforms/matrix/_options.py` -> `platforms/matrix/options.py`; `platforms/matrix/_out.py` -> `platforms/matrix/outbound.py`; `platforms/matrix/_rooms.py` -> `platforms/matrix/rooms.py`; `platforms/photon/_inbound.py` -> `platforms/photon/inbound.py`; `platforms/photon/_sidecar.py` -> `platforms/photon/sidecar_process.py`; `platforms/signal/_format.py` -> `platforms/signal/markup.py`; `platforms/signal/_inbound.py` -> `platforms/signal/inbound.py`; `platforms/slack/_api.py` -> `platforms/slack/api.py`; `platforms/slack/_format.py` -> `platforms/slack/markup.py`; `platforms/slack/_inbound.py` -> `platforms/slack/inbound.py`; `platforms/slack/_options.py` -> `platforms/slack/options.py`; `platforms/slack/_socket.py` -> `platforms/slack/socket_mode.py`; `platforms/teams/_auth.py` -> `platforms/teams/auth.py`; `platforms/teams/_inbound.py` -> `platforms/teams/inbound.py`; `platforms/telegram/_bot.py` -> `platforms/telegram/bot_api.py`; `platforms/telegram/_format.py` -> `platforms/telegram/markup.py`; `platforms/webhook/_payload.py` -> `platforms/webhook/payload.py`; `platforms/webhook/_routes.py` -> `platforms/webhook/routes.py`; `platforms/webhook/_sign.py` -> `platforms/webhook/signatures.py`; `platforms/whatsapp/_bridge.py` -> `platforms/whatsapp/bridge.py`; `platforms/whatsapp/_format.py` -> `platforms/whatsapp/markup.py`; `platforms/whatsapp/_ids.py` -> `platforms/whatsapp/identities.py`; `platforms/whatsapp/_inbound.py` -> `platforms/whatsapp/inbound.py`; `platforms/whatsapp/_setup.py` -> `platforms/whatsapp/settings.py`; `platforms/whatsapp_cloud/_inbound.py` -> `platforms/whatsapp_cloud/inbound.py`; `profile_routes.py` -> `inbound/profile_routes.py`; `scheduler.py` -> `cron_host.py`

**hermes/model** (11): `_aws.py` -> `aws_auth.py`; `_cache.py` -> `cache_markers.py`; `_catalog.py` -> `provider_table.py`; `_moonshot.py` -> `moonshot_schema.py`; `_named.py` -> `custom_endpoints.py`; `_reasoning.py` -> `reasoning.py`; `credentials/login/_flow.py` -> `credentials/login/flow.py`; `credentials/login/_page.py` -> `credentials/login/callback_page.py`; `wire/_eventstream.py` -> `wire/eventstream.py`; `wire/_repair.py` -> `wire/retry_repair.py`; `wire/_sse.py` -> `wire/sse.py`

**hermes/plugins** (23): `_bind_cli.py` -> `bindings/cli.py`; `_bind_env.py` -> `bindings/env.py`; `_bind_gateway.py` -> `bindings/gateway.py`; `_bind_hooks.py` -> `bindings/hooks.py`; `_bind_prompt.py` -> `bindings/prompt.py`; `_bind_rpc.py` -> `bindings/rpc.py`; `_bind_slash.py` -> `bindings/slash.py`; `_bind_tools.py` -> `bindings/tools.py`; `_call.py` -> `runtime/call.py`; `_catalog.py` -> `installation/catalog.py`; `_cmd_install.py` -> `installation/commands.py`; `_complete.py` -> `runtime/complete.py`; `_discover.py` -> `runtime/discover.py`; `_doctor.py` -> `installation/doctor.py`; `_fetch.py` -> `installation/fetch.py`; `_handle.py` -> `runtime/handle.py`; `_host.py` -> `runtime/host.py`; `_load.py` -> `runtime/load.py`; `_ops.py` -> `installation/ops.py`; `_records.py` -> `installation/records.py`; `_sessions.py` -> `runtime/sessions.py`; `_shared.py` -> `runtime/shared.py`; `_validate.py` -> `installation/validate.py`

**hermes/rpc** (25): `_agent.py` -> `live/engine.py`; `_app.py` -> `assembly.py`; `_busy.py` -> `live/busy.py`; `_codec.py` -> `transport/codec.py`; `_daemon.py` -> `transport/daemon.py`; `_live.py` -> `live/sessions.py`; `_media.py` -> `transport/media.py`; `_stdio.py` -> `transport/stdio.py`; `_streams.py` -> `live/streams.py`; `_tsgen.py` -> `typescript.py`; `_ws.py` -> `transport/websocket.py`; `acp/_agent.py` -> `acp/verbs.py`; `acp/_ask.py` -> `acp/questions.py`; `acp/_content.py` -> `acp/prompts.py`; `acp/_peer.py` -> `acp/jsonrpc.py`; `acp/_results.py` -> `acp/tool_results.py`; `acp/_serve.py` -> `acp/connection.py`; `acp/_session.py` -> `acp/sessions.py`; `acp/_tools.py` -> `acp/tool_calls.py`; `acp/_turn.py` -> `acp/turn.py`; `handlers/_attachments.py` -> `handlers/attachments.py`; `handlers/_config.py` -> `handlers/config_files.py`; `handlers/_gateway.py` -> `handlers/gateway_state.py`; `handlers/_rows.py` -> `handlers/records.py`; `handlers/_slash.py` -> `handlers/slash.py`

**hermes/services** (20): `backup/_archive.py` -> `backup/archive.py`; `backup/_command.py` -> `backup/commands.py`; `backup/_keephost.py` -> `backup/keep_host.py`; `backup/_restore.py` -> `backup/restore.py`; `backup/_routines.py` -> `backup/routines.py`; `backup/_rules.py` -> `backup/exclusions.py`; `backup/_snapshot.py` -> `backup/snapshot.py`; `backup/_sqlite.py` -> `backup/sqlite.py`; `kanban/_boards.py` -> `kanban/boards.py`; `kanban/_read.py` -> `kanban/listing.py`; `setup/_files.py` -> `setup/files.py`; `setup/_menu.py` -> `setup/menu.py`; `setup/_model.py` -> `setup/model_setup.py`; `update/_bridge.py` -> `update/bridge.py`; `update/_check.py` -> `update/update_check.py`; `update/_handoff.py` -> `update/handoff.py`; `update/_net.py` -> `update/safety_net.py`; `update/_run.py` -> `update/run.py`; `update/_source.py` -> `update/target.py`; `update/_tree.py` -> `update/checkout.py`

**hermes/slash** (2): `_config.py` -> `config.py`; `_skills.py` -> `skills.py`

**hermes/store** (4): `_lineage.py` -> `lineage_overlay.py`; `_skill_turns.py` -> `skill_turns.py`; `_state_main.py` -> `state_upgrade_steps.py`; `_state_upgrade.py` -> `state_upgrade.py`

**hermes/tools** (161): `approval/_text.py` -> `approval/texts.py`; `approval/detect/_exec.py` -> `approval/detect/rules/exec.py`; `approval/detect/_floor.py` -> `approval/detect/rules/floor.py`; `approval/detect/_launch.py` -> `approval/detect/rules/launch.py`; `approval/detect/_lex.py` -> `approval/detect/lexer.py`; `approval/detect/_match.py` -> `approval/detect/matchers.py`; `approval/detect/_ops.py` -> `approval/detect/rules/hermes_ops.py`; `approval/detect/_paths.py` -> `approval/detect/paths.py`; `approval/detect/_rx.py` -> `approval/detect/patterns.py`; `approval/detect/_scan.py` -> `approval/detect/scanner.py`; `approval/detect/_table.py` -> `approval/detect/table.py`; `approval/detect/_text.py` -> `approval/detect/rules/words.py`; `approval/detect/_tools.py` -> `approval/detect/rules/programs.py`; `approval/detect/_view.py` -> `approval/detect/view.py`; `approval/detect/_windows.py` -> `approval/detect/rules/windows.py`; `approval/detect/_words.py` -> `approval/detect/expansion.py`; `ask.py` -> `questions/types.py`; `bridge.py` -> `registry/tool_search.py`; `browser/_cdp.py` -> `browser/cdp.py`; `browser/_cloud.py` -> `browser/cloud.py`; `browser/_harness.py` -> `browser/harness.py`; `browser/_local.py` -> `browser/local.py`; `browser/_settings.py` -> `browser/settings.py`; `browser/_shot.py` -> `browser/screenshot.py`; `browser/_state.py` -> `browser/session.py`; `browser/_supervisor.py` -> `browser/supervisor.py`; `browser/_urls.py` -> `browser/urls.py`; `browser/_vault_page.py` -> `browser/vault/page.py`; `browser/_vault_store.py` -> `browser/vault/store.py`; `browser/cdp_tool.py` -> `browser/handlers/cdp.py`; `browser/exec_tool.py` -> `browser/handlers/exec.py`; `browser/vault_tool.py` -> `browser/handlers/vault.py`; `clarify.py` -> `questions/clarify.py`; `code/__init__.py` -> `exec/code/__init__.py`; `code/_calls.py` -> `exec/code/calls.py`; `code/_kernel.py` -> `exec/code/kernel.py`; `code/_output.py` -> `exec/code/output.py`; `code/_remote.py` -> `exec/code/remote.py`; `code/_runner.py` -> `exec/code/runner.py`; `code/execute.py` -> `exec/code/handler.py`; `coerce.py` -> `registry/arguments.py`; `computer_use/__init__.py` -> `desktop/computer_use/__init__.py`; `computer_use/_cua.py` -> `desktop/computer_use/cua.py`; `computer_use/_mcp.py` -> `desktop/computer_use/driver_client.py`; `computer_use/tool.py` -> `desktop/computer_use/handler.py`; `delegate.py` -> `delegation.py`; `desktop.py` -> `desktop/__init__.py`; `dispatch.py` -> `registry/dispatch.py`; `exec/_completion.py` -> `exec/completion.py`; `exec/_env.py` -> `exec/child_env.py`; `exec/_environment.py` -> `exec/environment.py`; `exec/_guards.py` -> `exec/guards.py`; `exec/_hints.py` -> `exec/hints.py`; `exec/_output.py` -> `exec/output.py`; `exec/_processes.py` -> `exec/processes.py`; `exec/_shell.py` -> `exec/shell.py`; `exec/_spawn.py` -> `exec/spawn.py`; `exec/backends/_base.py` -> `exec/backends/contract.py`; `exec/local.py` -> `exec/foreground.py`; `exec/process_manage.py` -> `exec/processes_tool.py`; `files/_ledger.py` -> `files/ledger.py`; `files/_lint.py` -> `files/lint.py`; `files/_page.py` -> `files/page.py`; `mcp/_calls.py` -> `mcp/calls.py`; `mcp/_connection.py` -> `mcp/client/connection.py`; `mcp/_elicit.py` -> `mcp/client/elicitation.py`; `mcp/_env.py` -> `mcp/client/environment.py`; `mcp/_lifecycle.py` -> `mcp/client/lifecycle.py`; `mcp/_oauth.py` -> `mcp/client/oauth.py`; `mcp/_pictures.py` -> `mcp/result_images.py`; `mcp/_render.py` -> `mcp/render.py`; `mcp/_rpc.py` -> `mcp/client/jsonrpc.py`; `mcp/_schema.py` -> `mcp/schema.py`; `mcp/_screen.py` -> `mcp/screening.py`; `mcp/_transports.py` -> `mcp/client/transports.py`; `media/image/_codex.py` -> `media/image/codex.py`; `media/image/_fal.py` -> `media/image/fal.py`; `media/image/_krea.py` -> `media/image/krea.py`; `media/image/_openrouter.py` -> `media/image/openrouter.py`; `media/image/_providers.py` -> `media/image/providers.py`; `media/image/_tool.py` -> `media/image/handler.py`; `media/stt/_audio.py` -> `media/stt/audio.py`; `media/stt/_cloud.py` -> `media/stt/cloud.py`; `media/stt/_local.py` -> `media/stt/local.py`; `media/stt/_settings.py` -> `media/stt/settings.py`; `media/stt/_transcribe.py` -> `media/stt/transcription.py`; `media/tts/_audio.py` -> `media/tts/audio.py`; `media/tts/_command.py` -> `media/tts/command_providers.py`; `media/tts/_local.py` -> `media/tts/local.py`; `media/tts/_neutts_child.py` -> `media/tts/neutts_child.py`; `media/tts/_settings.py` -> `media/tts/settings.py`; `media/tts/_spoken.py` -> `media/tts/spoken.py`; `media/tts/_tool.py` -> `media/tts/handler.py`; `media/tts/_vendors.py` -> `media/tts/vendors.py`; `media/tts/_voices.py` -> `media/tts/voices.py`; `memory/__init__.py` -> `knowledge/memory/__init__.py`; `memory/_edits.py` -> `knowledge/memory/edits.py`; `memory/_files.py` -> `knowledge/memory/store_file.py`; `memory/handler.py` -> `knowledge/memory/handler.py`; `net/_address.py` -> `net/address.py`; `net/_http.py` -> `net/http_client.py`; `net/_policy.py` -> `net/ssrf.py`; `net/_secrets.py` -> `net/url_secrets.py`; `net/_website.py` -> `net/blocklist.py`; `preview/_calls.py` -> `preview/calls.py`; `preview/_shell.py` -> `preview/shell.py`; `preview/_typed.py` -> `preview/typed_text.py`; `registry.py` -> `registry/__init__.py`; `sanitize.py` -> `registry/strict_schema.py`; `sessions/__init__.py` -> `knowledge/session_search/__init__.py`; `sessions/_db.py` -> `knowledge/session_search/state_db.py`; `sessions/_discover.py` -> `knowledge/session_search/discovery.py`; `sessions/_query.py` -> `knowledge/session_search/query.py`; `sessions/_recall.py` -> `knowledge/session_search/recall.py`; `sessions/_shape.py` -> `knowledge/session_search/shaping.py`; `sessions/search.py` -> `knowledge/session_search/search.py`; `skills/__init__.py` -> `knowledge/skills/__init__.py`; `skills/_batch.py` -> `knowledge/skills/batch.py`; `skills/_catalog.py` -> `knowledge/skills/catalog.py`; `skills/_edit.py` -> `knowledge/skills/edits.py`; `skills/_guard.py` -> `knowledge/skills/guard.py`; `skills/_lint.py` -> `knowledge/skills/lint.py`; `skills/_manifest.py` -> `knowledge/skills/manifest.py`; `skills/_records.py` -> `knowledge/skills/records.py`; `skills/_settings.py` -> `knowledge/skills/settings.py`; `skills/_snapshot.py` -> `knowledge/skills/snapshot.py`; `skills/_usage.py` -> `knowledge/skills/usage.py`; `skills/guard_rules.json` -> `knowledge/skills/guard_rules.json`; `skills/index.py` -> `knowledge/skills/index.py`; `skills/manage.py` -> `knowledge/skills/manage.py`; `skills/sync.py` -> `knowledge/skills/sync.py`; `skills/tools.py` -> `knowledge/skills/tools.py`; `skills/view.py` -> `knowledge/skills/view.py`; `specs/_common.py` -> `specs/families.py`; `specs/_host.py` -> `specs/availability.py`; `specs/_image.py` -> `specs/image_capabilities.py`; `spill.py` -> `registry/spillover.py`; `surface.py` -> `registry/surface.py`; `threats.py` -> `knowledge/threats.py`; `todo/__init__.py` -> `knowledge/todo/__init__.py`; `todo/handler.py` -> `knowledge/todo/handler.py`; `toolsets/_platform.py` -> `toolsets/platforms.py`; `toolsets/_session.py` -> `toolsets/session_selection.py`; `toolsets/_table.py` -> `toolsets/table.py`; `types.py` -> `registry/types.py`; `vision/__init__.py` -> `media/vision/__init__.py`; `vision/_image.py` -> `media/vision/pixels.py`; `vision/_native.py` -> `media/vision/in_conversation.py`; `vision/_source.py` -> `media/vision/source.py`; `vision/_tool.py` -> `media/vision/handler.py`; `web/_cache.py` -> `web/cache.py`; `web/_ddgs.py` -> `web/ddgs.py`; `web/_firecrawl.py` -> `web/firecrawl.py`; `web/_keyless.py` -> `web/keyless.py`; `web/_pages.py` -> `web/pages.py`; `web/_select.py` -> `web/selection.py`; `web/_settings.py` -> `web/settings.py`; `web/_shapes.py` -> `web/shapes.py`; `web/_tool.py` -> `web/handlers.py`; `web/_vendors.py` -> `web/vendors.py`; `web/_xai.py` -> `web/xai.py`

**hermes_plugin** (5): `_api.py` -> `_internal/api_version.py`; `_backends.py` -> `_internal/backends.py`; `_context.py` -> `_internal/context.py`; `_hooks.py` -> `_internal/hooks.py`; `_manifest.py` -> `_internal/manifest.py`

**pm** (26): `_api.py` -> `api.py`; `_archive.py` -> `artifacts/archive.py`; `_boot.py` -> `environments/boot.py`; `_bundle.py` -> `environments/bundle.py`; `_collect.py` -> `disk/collect.py`; `_commands.py` -> `commands.py`; `_download.py` -> `artifacts/download.py`; `_errors.py` -> `errors.py`; `_fs.py` -> `disk/fs.py`; `_generation.py` -> `environments/generation.py`; `_install.py` -> `environments/install.py`; `_layout.py` -> `layout.py`; `_lease.py` -> `disk/lease.py`; `_ledger.py` -> `disk/ledger.py`; `_lockfile.py` -> `artifacts/lockfile.py`; `_migrate.py` -> `environments/migrate.py`; `_packages.py` -> `artifacts/packages.py`; `_proc.py` -> `disk/proc.py`; `_project.py` -> `environments/project.py`; `_receipt.py` -> `disk/receipt.py`; `_state.py` -> `environments/state.py`; `_store.py` -> `disk/store.py`; `_target.py` -> `artifacts/target.py`; `_upstream.py` -> `artifacts/upstream.py`; `_venv.py` -> `environments/venv.py`; `_version.py` -> `artifacts/version.py`


## From the overall lead (2026-12-11, 13:00 UTC): one more transform for the codemod, from the operator

The operator bans `from __future__ import annotations` in every prompt they write, and it is in 1,159 of this
tree's 1,320 Python files (src 685 of 814, tests 429 of 443, plugins 25 of 38, scripts 11 of 15, sdk 9 of 10),
inherited from the original (6,168 files there). See FRESH.md, "The code wins". Since your codemod is the one
tool every lead runs on its own branch before merging, it is the only way to remove a line from the top of a
thousand files without a conflict in every branch (adjacent import edits would collide otherwise). Add to it:
- a transform that deletes the line (and the blank line it leaves when it was the only thing between the
  docstring and the imports), idempotent like the rest;
- the lint that keeps it out, turned on in the same commit as the converted tree:
  `[tool.ruff.lint.flake8-tidy-imports.banned-api]` with `"__future__.annotations".msg = "..."` and `TID251`
  selected (checked: ruff reports it on that import);
- what breaks without it, found by running, not by reasoning: the tree is `requires-python >=3.14`, where
  annotations are lazy (PEP 649), so forward references and `TYPE_CHECKING`-only names in annotations keep
  working unless something evaluates annotations at import (a decorator calling `typing.get_type_hints`,
  dataclass-like machinery, `inspect.signature(eval_str=True)`). The suite will say. Three places are not plainly
  3.14: `sdk/python/pyproject.toml` says `requires-python >=3.12` (the SDK is imported inside Hermes' own
  process, so decide whether that line is simply wrong); `src/pm` and the two root contract files may be started
  by whatever Python a machine has before the installer has provided 3.14; and `scripts/` are run with the
  host's `python3` in some briefs. For each, either it truly runs only on 3.14 and loses the import, or it is
  listed by path as an exception in the lint's per-file ignores with the reason.
Report the count before and after with the rest of your numbers.
