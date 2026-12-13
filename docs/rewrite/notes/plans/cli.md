# Plan: cli (the `hermes` command)

Lead id `cli`, worktree `/home/dev/workspaces/_refs/wt2/cli`, branch `rw/cli`, wrapper
`/home/dev/workspaces/_refs/wt2/cli.sh`. Scratch `/home/dev/workspaces/_refs/tmp/cli/`.
Owns `src/hermes/cli/`, `tests/{property,integration,e2e}/test_cli_*.py`, `tests/differential/test_cli_*.py`,
`tests/differential/main_tree.py`. Prior run: `plans/entry.md` (its legacy routing is gone).
A fresh agent resumes from this file plus `git log rw/cli`.

## Interface table (what other leads code against)

| Name | One line |
|---|---|
| `hermes.cli.spec.C(path, *, help, arguments, handler, config_free, aliases, groups, defaults, **parser_kw)` | one command path's row; `handler="module:function"` or None (not in this build yet) |
| `hermes.cli.spec.A(*flags, mutex=0, **options)` / `S(**options)` / `H(template)` / `T("module:function")` | an argument (argparse keywords), the subcommand slot, help text naming the home (`{home}`, `{home_path}`), a value parser |
| `hermes.cli.table.<command>.NODES` | the rows of one top-level command; a lead fills `handler=` on its rows (pm, cron, gateway, update) |
| handler `def main(ctx: Context) -> int` | the exit code; imported only when its path is chosen |
| `hermes.cli.context.Context(invocation, home, environ, args)` | `home: hermes.core.home.Home` already resolved (`-p`, sticky, `HERMES_HOME`); `environ` the launch environment, never mutated; `args` argparse's namespace; `ignores_user_config` |
| `hermes.cli.spec.Args` (`declarations`, `parse`, `defaults`), `C(path, arguments=ArgsClass)` | a path's arguments as one typed value: fields `name: Annotated[T, A(...)]` (field = argparse dest); the handler gets `Context[ArgsClass]` |
| `hermes.cli.context.Context[T]` (+ `config_ignored`) | `args: T` the path's `Args` value (argparse's namespace for paths not converted); `Context[object]` for helpers that read no arguments |
| `hermes.cli.gateway_demand.ensure(home, environ)`, `ensure_behind` | start the installed gateway when a runnable cron job needs it (silent; REPL start, `chat -q`, `-z`) |
| `hermes.cli.context.NotBuilt(what)`, `NOT_BUILT = 69` | raise before output for a form not built yet: one line on stderr, exit 69 |
| `config_free=True` / `("dest", ...)` on a row | the command runs under `--ignore-user-config`/`--safe-mode`; else it is refused with `main`'s message, exit 1 |
| `hermes.slash.registry()` -> `Registry` (`commands`, `retired`, `resolve(name)`, `replacement(name)`, `shared(cmd)`, `terminal_ui_hidden`) | the slash commands as data (`commands.json`: main's 91 rows), for every surface; layer 3, moved 8720459b2a, served by rpc `commands.list`/`commands.run` and the gateway's dispatch |
| `hermes.slash.dispatch(line, host, handlers=HANDLERS) -> Reply`, `answer(confirm, raw, host, handlers)` | a typed `/line` to its reply; a surface passes its own handler table (`hermes.cli.slash.HANDLERS` adds `/version`, `/skin`) |
| `hermes.slash.Host` (+ optional `Queued.queued/expand`, `Rewinds.rewind`, `reports.Reports.facts`) | what a surface offers its commands; a handler whose host lacks a member it needs says it is not in this build |
| `hermes.slash.Reply(lines, effect, payload, confirm)`, `Effect`, `Confirm`, `Span`, `Tone` | what a handler answers; the surface renders tones and applies the effect |
| `hermes.core.i18n.Strings` (`for_profile`, `__call__(key, **fields)`, `get`), `language_id` | the user-facing strings in the user's language (`locales/<lang>.yaml`) |

## Round 5 (2026-12-11, ~20:05 UTC, from rewrite/first-principles 3cf8272b95 + main's next head d29e819d56)

Brief `briefs/fresh/cli-r5.md`. **Merge points (round 5):**
- **MP1 candidate: `rw/cli` at 197e80bf60** (main d29e819d56 + rw/cli-sess d2009cacc0): typed arguments for every
  hermes.cli handler and the root, imports at top, slop baselines lowered, profile info/purge-identity/
  migrate-identity, sessions browse/archive (helper). Checks: ty, ruff, boundaries clean; slop 0 rose; type rows
  only the base's (store bare_id 81, optional_bag 18; other packages); TypeScript `just typecheck`/`lint` red on
  `apps/desktop/tests/types/contract.check.ts` (`@hermes/desktop-ipc` not found) and `apps/tui` switches missing
  `process.changed`: not this branch's files. Shuffled runs: pending (`_refs/tmp/cli7/shuffle/`).

**Restated.** Data enters the `hermes` command untyped and is checked deep inside: handlers read argparse's
namespace with `getattr(args, "x", default)` and config by raw key. This round (1) makes every command path hand its
handler one typed value built from its table row (`spec.Args`, `Context[T]`), deletes the `getattr` reads in the same
commits, reads config through the kernel's views (`Section.of(tree)`), and moves the habit late imports in handler
modules to module top (the table is the one lazy seam); (2) builds absent commands by the ledger, real homes'
commands first; (3) records the session rows' `system_prompt_hash` as intended and sorts the 15 REPL reds; (4) proves
it by the operator's four standards. Must never: add start-up cost to `--version`/`--help`, change a byte of output,
declare an argument twice. Hard: several argparse arguments share one dest (`--wrap-response`/`--no-wrap-response`):
the typed field must carry every declaration in order so help stays byte-equal.
Not mine this round: `src/hermes/cli/repl/**` (terminal lead; its late imports and 11 config reads stay in my
package's counts until that package is deleted at the terminal lead's MP7).

**Helper `cli-sess`** (brief `briefs/fresh/cli-r5-h-sess.md`, branch `rw/cli-sess`, notes `plans/cli-sess.md`): item 3
(session rows, REPL verdicts) and the `hermes sessions` verbs on `hermes.store.queries`; owns `table/sessions.py`,
`commands/sessions/**`. The product lead moved `sessions list/pinned/stats` onto the query service (MP6 c941b2df89);
the helper starts by merging it.

**Counts before (d29e819d56):** `getattr(` in `hermes.cli` 152 (argument reads: `getattr(args|a|ctx.args|namespace`
140); paths with a handler 167, typed or argument-free 40, argparse namespace 127 (hermes.cli handlers 58, other
packages' 69); slop `hermes.cli` late_import 518, config_read 37, module_string 185; `hermes.slash` late_import 43,
config_read 8.

**Progress log (round 5).**
- 20:05 merged 3cf8272b95 and d29e819d56 (fast-forward), uv sync; checks: ty, ruff clean, slop 0 rose, type counts
  29 rows over baseline, none in hermes.cli (the base's). Before-tree for start-up timing saved at
  `_refs/tmp/cli7/before/src` (bench launcher `_refs/tmp/cli7/side.sh`).
- 20:15 (929ed0962f) `spec.Args`: arguments sharing a dest are one field carrying each declaration in order
  (`--wrap-response`/`--no-wrap-response`); `of(**given)` for menus. Converter `_refs/tmp/cli7/scripts/to_args.py`
  (store_const, T(...) return types, SUPPRESS, nargs='?' const, shared dests). cron: 13 paths typed, imports at top.
- 20:30 (ff048cf053) auth (one handler per path; pool verbs moved to `auth.manage`, `api_key_status` to
  `auth.logins`, which breaks the status/logins cycle), profile, skin (use/set are their own handlers), memory,
  doctor, status, dump, mcp, update, acp, webhook, tools; **the root is typed** (`table.Root`; `Context.root`
  replaces `config_ignored`; entry reads argparse's answer once with `vars()`); other packages' rows typed where
  their handlers read only their own fields: plugins 21, gateway 10, backup, pause, insights, setup, model, import.
  Left on argparse's namespace: kanban, project, pairing (their handlers read the parent's subcommand dest:
  `kanban_action`, `project_action`, `pairing_action`; the services/gateway leads' code).
- 20:35 (68029623e4) chat and bare `hermes` take `Root | Chat`; tui launcher and `repl/launch.parse` (the argv
  boundary inside the terminal lead's package) typed. Found by the types: the REPL read `format` and `oneshot`,
  argparse stores `output_format` and `oneshot_exit`: `chat --format stream-json` was silently ignored (now says
  not built) and `chat -q X --oneshot` on a terminal seeded a REPL (now answers and exits, `main`'s help text).
- 20:50 (186b03fa85, 0f967d1cc4) imports at module top behind the table seam: late imports hermes.cli 518 -> 159,
  hermes.slash 43 -> 9 (hoister `_refs/tmp/cli7/scripts/hoist.py`, then `lost_names.py` found three names that
  had only a TYPE_CHECKING import: fixed). Cycles broken: `status.facts.provider_label`, `tui.sessions.profile_config`.
  Config reads through views: skin, status.facts, slash quick_commands x2, timestamp_format (hermes.cli 37 -> 33,
  slash 8 -> 5; the rest are doctor's deliberate shape checks, `model` (waits on model's RouteRequest) and repl).
- 21:00 parity: `profile info` (95109292a4), `profile purge-identity` / `migrate-identity` (f22589bac8), each
  compared with main (profile differential cases).

## Run 4 (2026-12-11, from bfaa6d754e): green on the merged tree, bindings, unbuilt commands, live REPL, shape and types

**Merge points (run 4):**
- **Items 1 and 2: `rw/cli` at 40a9527ace** (on main 48fc31c250). Green: the five reds the brief named
  (`slash-report`, `slash-usage`, `slash-rewind`; both registry properties), the completion golden and property
  (intended copy read), the not-built example (from the table), `skills`/`version`/`profile`/`doctor --ack`
  differentials (stale names, an `openai` package the rewrite does not ship, a lock file of the tools lead's,
  built forms), and the session-row differential 6/6 (`test_cli_session_rows_vs_main.py`). `hermes dashboard`
  says it is deprecated (exit 1). The agent/store edits it carries: `hermes.agent.local_chat`,
  `SessionOptions.filed_as`/`record_cwd`, `SessionRecord.filed_as`, `cwd: str | None`. Known red, not mine:
  `test_core_type_ratchet` (main is above its baseline in model/plugins/agent; cli/agent at main's counts).
- **Items 3, 4 (part) and 6 (mechanism): `rw/cli` at bf76efe7f9** (on main cf89690f50 + gateway's merge point
  bee44d098a + `rw/cli-clone`). Every cli test file but the REPL differential green on this head
  (`_refs/tmp/cli6/r4-mp2` + rerun `r4-mp2b`): gateway on demand bound (`hermes.cli.gateway_demand`), `tools
  enable|disable`, `hermes dashboard` deprecated, `hermes.core.profiles` (clone) with rpc's `profiles.create
  {clone_from}`, typed arguments (`spec.Args`, `Context[T]`) for logs, tools, config get/set/unset, sessions.
  Carries gateway's bee44d098a: merge it after (or with) `rw/gateway`. The REPL differential is the `cli-live`
  helper's (`plans/cli-live.md`).
- **Head for merging: `rw/cli` at c40c255e3f** = the merge point above + typed skills/completion arguments (args-shape
  property, skills differential, table and entry tests green) + `/context` (slash registry and handler properties
  green; its differential xfail strict on the agent's numbers).

**Restated.** The `hermes` command is the front door of every other package: the entry, the static table (444 help
pages = `main`), the REPL, the slash registry shared with rpc and the gateway, and the commands nobody else owns.
This round: (1) make the cli/slash tests green on the merged tree, fixing each red where the fault is (a type that
lies, or code that ignores a true case); (2) store REPL sessions with `main`'s identity columns (`local-` id,
`chat_id`, `session_key`, `chat_type`, `user_id`, `origin_json`, `source`), judged by a `state.db` row differential
after the same scripted chat, with resume and `--continue` across REPL and one-shot sessions; (3) start the gateway
where `main`'s command line does (cron create, REPL start with jobs, import, ...), through the gateway lead's one
function; (4) build the commands that still answer "not in this build" in the order real homes use them; (5) drive
the REPL against a real model in a pty for what the fake cannot show; (6) give the table and handlers the shape and
type standard: argv parsed once into a typed value derived from the table row, config through typed views.
Inputs: argv, environment, the home's files, the agent/model/tools/plugins/gateway APIs. Outputs: screens, exit
codes, files in the home. Must never: write from a read-only command, start a gateway where `main` would not, add
start-up cost to `--version`/`--help`, or declare an argument's shape twice (help text and type from one row).
Hard: the typed argv must not cost start-up time (the table is imported per command), and the REPL's session rows
must equal `main`'s while our sessions are minted locally rather than by a gateway.

**References for item 6 (typed argv), read not run:** uv `crates/uv-cli/src/lib.rs` (clap derive: one struct per
command, doc comments are the help, field types are the parse; `PipInstallArgs` at 2010) and
`crates/uv-cli/src/settings.rs` ("Resolve command settings from CLI arguments, environment variables, and
configuration files": args and file config merged into a typed settings value after parsing). Taken: the declaration is the type, help and parse come from it; args and config are
merged in one resolve step, not read in handlers. `llm/cli.py` (click decorators: the function signature is the
shape; rejected, decorators import click and run at import, the table must stay data for start-up). inspect_ai
`src/inspect_ai/_cli/eval.py` (click options repeated as kwargs: two shapes; rejected for that reason).

**Progress log (run 4).**
- 09:30 merged bfaa6d754e (fast-forward), `uv sync --all-packages`. Baseline cli tests running
  (`_refs/tmp/cli6/pre-tests.txt`). Helper R4-H1 (read-only): every place `main`'s command line starts a gateway.
- Item 1, registry property: `Host.home: Home` (every surface runs in a profile: REPL, `RpcHost`, `GatewayHost`
  all set it), so the test's `home=None` host broke the protocol under a `cast`; the test host now has an empty
  real home and `environ` (both properties pass). No guard in `dispatch`.
- Item 2 design: `main` (770108ef16, run in a pty): a REPL chat is `source='local'`, `created_source='cli'`, with
  `user_id uid:<uid>`, `session_key agent:main:local:dm:<id>`, `chat_id <id>`, `chat_type dm`, `origin_json`; a
  `chat -q` the same columns under `oneshot`/`oneshot`; both end `cli_close` (`cli_tui_runtime_mixin.py:597`,
  `cli_shutdown.py:303`); `/new` ends `new_session` (`cli_session_mixin.py:592`), `/resume` `resumed_other`
  (`cli_commands_mixin.py:688`), `/branch` `branched`. `main` reads `local`+`created_source` back as the surface
  (`SurfaceLabelReader`, `gateway_session_store.py:460`: `/resume` picker, `sessions list --source cli`, bare `-c`);
  our `store.sessions._source_clause` already does. Edits: `hermes.agent.local_chat(options, id, filed_as=)` public
  (was `oneshot._local`), `SessionOptions.filed_as` -> `SessionRecord.filed_as` -> `sessions.source` (agent/store,
  listed below); REPL and `chat -q` open through it; `Session.end` with `main`'s reasons. Judge:
  `tests/differential/test_cli_session_rows_vs_main.py` (6 cases).
- Item 3 research (R4-H1, `main` file:line in `plans/gateway.md` "From cli (run 4)"): every chat surface of `main`
  ensures a gateway (`ensure_gateway_runtime(idle_exit=True)`: installed unit first, else detached idle-exit; it runs
  cron and stays up while any enabled job exists, 2107ea5f90): REPL start, `chat -q`, `-z`, `--tui`, `cron run`,
  `sessions discard/adopt`, `acp`; `import`/`setup` start an installed service only; `cron create`, `profile create`,
  `cron tick` never start one (`cron create` warns "Scheduler is not ready", `cron.py:86`, 78e122ae1a). Proposed to
  the gateway lead: `hermes.gateway.ensure_for_home(home, environ) -> GatewayDemand` (needed = enabled jobs or a
  configured platform), called from REPL start (behind the prompt), `chat -q`, `-z`.
- Item 6 judgement for the structure lead (written in `plans/structure.md` "From cli"): keep one module per
  command (per-command load 0.26-0.42 ms; one data file for the whole table 2.2 ms; all 74 modules 8.4 ms).
- Item 6 design (typed argv, before code): each command path's arguments are one class in its table module whose
  fields are the declarations (`lines: int = A('-n', '--lines', type=int, default=50, help=...)`), as uv's clap
  structs; `C(path, arguments=Logs, ...)` reads the class in order (Sub slots are fields too: the subcommand's dest is
  a value); `entry` builds the typed value once from argparse's answer (`Logs.parse(namespace)`), `Context[T]`
  carries it as `args: T` and the root's options as `root: Root`; handlers read attributes, never `getattr`. A
  property test builds every row's parser and checks field names = argparse dests and annotation = what the options
  produce (store_true -> bool, type=int -> int, nargs */+/append -> list, optional without default -> `| None`), with
  a broken variant. Cost to measure: class creation for every row of a module at import (`--help` of kanban).
- 12:20 resumed after the usage-window stop (wip 5e0c402c3d: item 1 registry-host fix + item 2 edits, unverified).
  Structure answer confirmed in `plans/structure.md`. Merged main 48fc31c250 (e19a17c841), uv sync. Running the
  cli+slash tests with `HERMES_MAIN` (`_refs/tmp/cli6/r4-resume-tests.txt`). Extra reds named by the overall lead:
  completion of hidden update flags (golden + property), the not-built example in `test_cli_entry`.
- Item 1 (b25d8090e8 dd5a2f3f80 baf8542403 46de3a6d47): goldens prefer `contracts/intended/` (main completes
  hidden flags too, so the services lead's intended copy stands); the not-built example is the first table path
  with no handler (skips when none); `--version` differential: the rewrite has no `openai` package, both sides now
  read main's (REASONS row); `/retry` prints "Retrying" before its message (main's `retry_last` order; on main's
  screen the row floats, the harness compares it as present-once); a stored title repaints at once; a toolless
  turn's `─ 2.3s · 7:02 AM` footer and `/usage`'s duration width depend on load (normalized); `dir_hash` renamed
  `tree_hash`; profile-create trees leave out the tools lead's `.bundled_manifest.lock`; `profile list` forms
  built since compare with main; `doctor --ack ""` is a full doctor run now (compared on exit and writes).
  Store crash found and handed to core (`plans/core.md` "From cli (run 4)": KeyError 'sqlite_sequence').
- Item 2 (f6b5cbc6c0): beyond the wip (local_chat, filed_as, end reasons): a `/new` row has no cwd (main
  e504e030e3) and a `chat -q` conversation stays untitled when the REPL continues it (main freezes one-shot on
  the session). Differential 6/6: REPL turn+exit, `chat -q`, `/new`, `--continue` of a `chat -q` in the REPL,
  `chat -q -c` of a REPL chat, `--resume latest` of a REPL chat. Columns still owed by agent/store (reported in
  the test's `OWED`): runtime_revision/generation, cost_status/source, estimated_cost_usd, model_config's
  `_usage_anchor`, last_activity_provenance/description.
- 13:50 REPL differential re-running after the footer normalization (`_refs/tmp/cli6/repl.txt`).
- Item 4: `hermes dashboard` (+ `register`, `password`) says the web dashboard is deprecated, exit 1 (dd5a2f3f80);
  `tools enable|disable` built on `hermes.tools.toolsets.change` (7fc1927f2b), differential vs main 40 seeds
  (`test_cli_tools_vs_main.py`; found `tools list --platform <unknown>` exiting 1 where main exits 0: fixed).
- Item 3 (c5eebcaba7, on gateway's merge point bee44d098a merged here): `hermes.cli.gateway_demand.ensure` at
  REPL start, `chat -q`, `-z`: when `cron/jobs.json` holds a runnable job, `start_if_installed` on a daemon thread,
  silent (log only). Test `tests/integration/test_cli_gateway_demand.py`, broken variant (asks without jobs) fails
  (`_refs/tmp/cli6/broken-gateway-demand.txt`). Asked of gateway (`plans/gateway.md` "From cli (run 4, 12:55)"):
  `ensure_runtime` with main's detached idle-exit fallback; without it, a home with jobs and no installed service
  runs no jobs while chatting (main's would).
- Item 4 helper `cli-clone` (brief `briefs/fresh/cli-r4-h-clone.md`, branch `rw/cli-clone`, notes
  `plans/cli-clone.md`): the profile clone below `hermes.cli` for rpc's `profiles.create{clone_from}`. Reviewed
  the plugins lead's edits in `_auth_add`/`_auth_pool`/`status`/`repl/app` (a85a230ebf: types named; status.py
  left to core's conversion). `MemoryUnavailable` is on rw/agent only (not on main): printed once it merges.
  `config migrate` refusing <v57: compat's start-up upgrade (rw/compat `entry.run -> services.config_upgrade`)
  upgrades before any command, so the refusal goes with it; nothing to duplicate.
- Item 6 (d84ea86316, 48534799a8): `hermes.cli.spec.Args`: a path's arguments as one class whose fields are
  `name: Annotated[T, A(...)]` (S for the subcommand slot), given to `C(..., arguments=Cls)`; annotations are
  evaluated only for the chosen path (PEP 649); `entry` builds `Cls.parse(namespace)` once and the handler gets
  `Context[Cls]`; `Context[object]` for helpers that read no arguments. Converted: `logs`, `tools list|enable|
  disable`. Property `tests/property/test_cli_args_shape.py` (fields = dests; types admit what argparse stores;
  values parsed from drawn argv hold their types); broken variant (`lines: str`) fails both
  (`_refs/tmp/cli6/broken-args-shape.txt`). Cost: loading `table/logs.py` + its arguments 0.39 -> 0.55 ms median
  in-process (load ~30; `_refs/tmp/cli6/shape-cost.txt`). Namespace reads in handlers before: 291 attribute reads,
  128 `getattr`; the rest convert family by family after the structure codemod lands (same files).
- 14:05 measurements at 48534799a8 (load 30-32 on 24 cpus, so every number is inflated): contract check MATCH 494 of
  497 (`_refs/tmp/cli6/contract-after.txt`; the same three as main: cron executions db, projects db, home layout);
  start-up, 5 alternating runs (`bench-cli.txt`): `--version` main 361.7 / new 45.2 ms, `--help` 694.3 / 70.7,
  `status` 2302.1 / 247.5; bare `hermes` to first prompt (pty, 7 runs, `bench-prompt.txt`) 2719.2 / 514.3.
  Paths with a handler: 126; typed or argument-free 21 (before: 17), argparse namespace 105 (before: 109).
- 14:20 merged main cf89690f50 (core round 3: config views, lineage overlay out) and `rw/cli-clone` (b4eaca542b):
  `hermes.core.profiles` (`clone.CloneRequest`, `prepare`, `build`, `CloneRefused`; `channels`), `hermes profile
  create --clone*` unchanged (profile differential 237 passed, 2 xfailed, in the helper's run), rpc's
  `profiles.create{clone_from}` bound (unblocks rpc and services). `hermes.cli` Any 323 -> 312 from that move.
  The kernel now keeps `backups/config/config.yaml.good.<time>` on each read of a new config content (main
  de2d6a1b93): the read-only properties (status, doctor, sessions export) leave it out. More typed paths: config
  get/set/unset, sessions list/export/delete/rename/pin/unpin/pinned (Args.defaults for bare `sessions`).
  Helper `cli-live` started (brief `briefs/fresh/cli-r4-h-live.md`: the REPL differential's load-vs-code reds
  first, then the live REPL scenarios against main). Sweep of the cli test files running (`_refs/tmp/cli6/r4-mp2`).
- 14:50 (699d3ebf08) skills list/check/list-modified/diff and completion typed. Paths with a handler 126: typed or
  argument-free 36 (start of round 17), argparse namespace 90 (start 109); of the 90, handlers in `hermes.cli` 51
  (auth 11 behind one dispatcher, cron 11, profile 9, chat, status/doctor/dump: core's worked example), the rest
  other packages' handlers bound in my table (plugins 21, gateway 11, services 5, rpc 2: theirs to type, the
  mechanism is `spec.Args` + `Context[T]`). Converter for table rows: `_refs/tmp/cli6/scripts/to_args.py`.
  hermes.cli counts now (any / any_map / bare_id / bare_path / bare_time / optional_bag): 310 / 194 / 23 / 27 / 11
  / 6 (start 323 / 202 / 23 / 29 / 11 / 6).
- 15:05 (c40c255e3f) `/context` built in the shared registry (`hermes.slash.reports.context`, host member
  `context_breakdown`; the REPL offers it): main's grid, categories, window and source lines. Differential still
  xfail on the agent's numbers (+22 prompt, +20 conversation tokens) and the missing `Context files` block: handed to
  agent (`plans/agent.md` "From cli (run 4)"). `/context all` says not built.
- 15:40 the overall lead's 14:50 decision (one terminal UI; `cli/repl` is the terminal lead's): item 5 dropped.
  Helper `cli-live` stopped mid-run; its branch `rw/cli-live` (REPL redirect, context gauge window, cache-share
  segment, harness normalizations: REPL differential 32 of 34 at load 30, live scenarios 1-5 run, ~45 calls, $0.051)
  is NOT merged here: offered to the terminal lead (`plans/terminal.md` "From cli (run 4, 15:40)"), with what the
  new UI must keep (session identity columns, gateway on demand at launch). Its agent findings are in
  `plans/agent.md` "From cli-live". The structure conversion (`CONV` 347bed9879) is not on main yet: steps of
  `plans/structure.md` to run when it lands.
- Not done this round: `sessions` maintenance verbs (17: prune, archive, browse, repair...), `profile`
  install/update/info/purge-identity/migrate-identity (5), `clipboard` (2), `tools post-setup`; typed arguments for
  51 more handlers in `hermes.cli` (auth, cron, profile, chat, status/doctor/dump); `MemoryUnavailable` (waits on
  rw/agent's merge); gateway's `ensure_runtime` (detached idle-exit gateway when no service is installed) not
  published yet; `/context all` and the context-files block (agent).

## Shape

```
src/hermes/cli/
  entry.py      main(): scan -> home -> container routing -> argparse (selected path only) -> handler or NotBuilt
  argv.py       Invocation, scan(): total; -p anywhere before `--`, names through ProfileId.parse
  spec.py       CommandSpec/Arg/Sub/Home/Type/TopRow (NamedTuple) and C/A/S/H/T
  table/        the table, the source of truth: __init__ (root row + TopRow list), one module per command
  parser.py     argparse built lazily for the chosen path; the three-line unknown-command error
  types.py      value parsers rows name (on_off, retention_days, keep_count, validate_name)
  completion.py bash/zsh/fish from the table alone
  context.py    Context, NotBuilt, NOT_BUILT
  container.py  NixOS `.container-mode`: execve the same argv in the container
  install.py    install stamp for --version (no git at startup)
  commands/     handlers
```

## Slices (judge, budget)

- [x] S0 plan (this file).
- [x] S1 (27facfbbd1) clean slate: legacy seam, LEGACY rows, HERMES_ASSERT_NEW, Decline/Handoff deleted; unbuilt
      handler -> one line + exit 69, help still from the table; entry prints its own errors (unknown command with
      Did-you-mean and memory-plugin hint, `-p` refusal exit 2, missing profile exit 1, settings command under
      ignored config exit 1); container routing written; `--profile=` refused like `-p` (PP-04);
      tests repaired: property argv (PP-04, total), table (golden help, completion pure, handlers exist),
      integration entry; differential tests moved to `tests/differential/` behind `HERMES_MAIN`.
      Judge: cli,outputs MATCH 450/456 (the same 6 as before). Budget 600.
- [x] S2 (18ab9f9620) config: `set`, `unset`, `check`, `edit`; `get` reads every env setting; the declined corners
      built (run-elsewhere marker, non-ASCII credential strip). `migrate` only when nothing is due (else NotBuilt: the
      kernel's `migrations.Context` needs toolset keys, plugin facts, pm roots). Judge: `config-check` golden MATCH;
      `tests/differential/test_cli_config_write.py` 24 seeds PASS; properties CONFIG-ROUNDTRIP, CONFIG-PRESERVE
      (broken variant: whole-file rewrite, `_refs/tmp/cli/broken/config-preserve.txt`). NotBuilt left: managed
      (`/etc/hermes`) writes, `display.language`, `<block>.provider` over a block with its own endpoint,
      `custom_providers.<n>.api_key`, root `api_base`, check with `platform_toolsets`/disabled platform plugins.
- [x] S3 profiles (agent; 55174571e8 077c31fa33 59426b77af 5c55045f16 e7a77a8ca7 dc914c6bbd 1822e80758 59dfe0960a
      ddfbf1f45a; stale-sticky recovery 20e57db33f): `list` (dead host-gateway record, broken own config.yaml),
      `use`, `create` (fresh), `delete`, `rename`, `show`, `alias`, `describe`, `export`, `import`. Judge: `profile-list`
      golden MATCH; `tests/differential/test_cli_profile_vs_main.py` passes (one xfail: kernel redaction masks
      `sk-pro...1234` where main printed `***` in an exported config); property PP-03/PP-05 (broken variant:
      `_refs/tmp/cli-prof/pp03-broken-variant.txt`). NotBuilt: create --clone*, delete/rename with state.db or
      checkpoints (session identity settling), describe --auto, install/update/info/purge-identity/migrate-identity.
- [x] S4 sessions + skills (agent; c42faf1b23 053204007f e4006bb13a d5d64ce151 045e14906b): sessions list, stats,
      rename, pin, unpin, pinned, delete; skills list (main's rich table, no rich dependency), list-modified, diff, tap
      list, bare usage. Judge: `sessions-list`, `skills-list` goldens MATCH; differential 385/400 sessions seeds identical
      (15 deletes with children say not built), 300/300 skills; properties C08, TS10 with broken variants
      (`_refs/tmp/cli-sess/`). Store methods added to `hermes.store.sessions` (reader + writer, listed in the agent's
      report). NotBuilt: sessions export, browse, prune, archive, repair; hub skills commands. (`sessions show`/`search`
      do not exist in main.)
- [ ] S5 `status`, `doctor`, `logs`, `tools`, `tips`. Judge: differential (status/doctor resolve as a turn does,
      never write). Budget 2,500.
      - [x] (5c9f0dbbad) `logs` (+ `list`, every filter, follow): same output as main on a fixture log
        (main also appends its own boot line to agent.log; this build writes no log when reading one).
      - [ ] `status`: blocked on the model lead's provider table and credential discovery (`Provider:`/`Providers:`
        lines; main finds `~/.claude` credentials) and gateway state; `hermes.model` today is `resolve()` only.
      - [ ] `tools list`: blocked on the toolset table (labels, per-platform defaults) in `hermes.tools`.
      - [ ] `doctor`: a table of checks across every domain; after status.
      - `tips` is not a command in main (startup tips belong to the REPL slice).
- [ ] S6 speed: `--version` <= 30 ms, `--help` <= 50, `config path` <= 40, `status` <= 150; bench vs main
      alternating; limiter named from `-X importtime`. Budget 200. (15ff3201e0: `--version` builds no parser.)
      `--help` and `config path` meet their targets; `--version` 36 ms does not (see Measurements); `status` not built.
- [ ] S7 REPL (this run; see "Run 2" below for the slices R0-R6 and their state).
- [ ] S8 seams: cron/gateway/update rows get their leads' handlers.
      - [x] (3cb836fea3) `hermes pm ...` hands argv to `pm.cli.main` before container routing (main's order), with
        `HERMES_HOME` set to the resolved home; with the pm worktree's `pm` on the path `pm --help` equals the golden
        file (checked by hand and by `test_pm_runs_its_own_command_line`). Until pm merges: not in this build.

## Run 2 (REPL, slash commands, read-only commands, speed)

Shape added under `src/hermes/cli/`:

```
i18n.py          Strings: locales/<lang>.yaml (+ <home>/locales overlay) -> t(key, **fields); HERMES_LANGUAGE >
                 display.language > en; aliases. (Gateway may want it lower later: hermes.core.)
commands/chat.py the handler of `hermes`, `hermes chat`, root --resume/-c: Launch -> single query or REPL
commands/acp.py, gateway_ensure.py   hermes acp / gateway ensure --json on hermes.rpc (serve, ensure_server)
repl/launch.py   Launch(mode REPL|SINGLE|QUIET, query, resume, continue, options); resolve() of --resume /
                 --continue, read-only (id, prefix, title; latest cli+oneshot chat, this workspace first)
repl/host.py     Host: the turn-state machine TurnState {IDLE, RUNNING, ASKING, STOPPING} x Move {SUBMIT, ASK,
                 ANSWER, INTERRUPT, END} -> TRANSITIONS; the turn on a worker thread; events queued to the surface
                 thread; busy input (interrupt | queue | steer) -> Disposition; pending prompts; Stats
repl/conversation.py  Conversation: config, strings, view, the resolved target; open() seeds the home
                 (core.home.initialize) and opens or resumes the Session
repl/single.py   -q (query line, tool lines, answer box, exit summary) and -Q (reply only; session_id on stderr)
repl/view.py     every printed line as text (skin colors or none); write() the only output
repl/toolrows.py tool progress line / finished row
repl/tips.py     startup tips (tips.tNNN), composer placeholders
slash/registry.py  SlashCommand(name, description, category, aliases, args, subcommands, surfaces, busy, extra)
                 from slash/commands.json (main's 91 rows) + retired names (27); Registry.resolve / replacement
slash/reply.py   Reply(lines of (text, Tone) spans, Effect, payload); Host protocol a surface implements; Call
slash/dispatch.py  dispatch(line, host) -> Reply: registry, retired, unique-prefix expansion, unknown lines;
                 HANDLERS {name: "module:function"}; a command with no handler says it is not in this build
slash/info.py, session.py, settings.py   the handlers built so far
```

Slices of run 2:
- [x] R0 seams (4b7f060184): package-root imports (skills, prompt), HERMES_ASSERT_NEW test gone, home skeleton
  + SOUL.md via `hermes.core.home.initialize` at conversation start and profile create/import/rename, libyaml
  optional (test without the C extension), `hermes acp`, `gateway ensure --json`, -z passes turn flags to the agent.
- [x] R1 `chat -q`, `-Q`, `--resume`, `--continue` (3c3c8d30fc). Judge: `tests/e2e/test_cli_chat_query.py`;
  requests of a scripted -q conversation equal main's (system prompt, tools, messages; `_refs/tmp/cli3/q4`).
- [x] R2 REPL input and turn loop (ee0f6d656f; agent 277aeff00c bc2ee8d77f e6afab947a; c9c5a1d4a3): prompt_toolkit
  app, key table, history file, paste collapse (T23 property 250e8d2b97), streaming, spinner, status bar, interrupt,
  busy input modes, queue dock, confirm/resume/queue effects. Judge: `tests/differential/test_cli_repl_vs_main.py`.
- [x] R3 (agent 76ef3e5fc5 9965658ea5 277aeff00c): tool rows, markdown answers (no rich), banner, tips, both layouts.
- [~] R4 (agent 3b0e2373d0): approval/clarify/secret modals in `repl/modals.py` to rw/agent's shape, tested in
  `tests/integration/test_cli_repl_modals.py`; wiring into app.py waits for rw/agent to merge (~11 small edits).
- [x] R5 slash handlers (agent cb07ed5d93 5e22bbd041 cb30c3a101 918c4b5de9): help, quit, new/reset, clear, redraw,
  history, title, queue (+verbs), steer, stop, busy, verbose, statusbar, timestamps, profile, version, skin, resume,
  reasoning show/hide/full/clamp match main; retry/undo say nothing-to-do as main, rewind not built; toolsets,
  tools, config, status, usage, context, yolo not built (missing facts listed in the commit and below).
- [x] R6 speed: bare `hermes` to first prompt 224.8 ms [224.3..227.2] vs main 1488 [1425..1715] (pty spawn to the
  glyph, 7 alternating, load 3.0/24; prompt drawn first, Session.open behind it; limiter: en.yaml parse 39 ms,
  prompt_toolkit import 29 ms, banner tool surface + skills 45 ms); [x] --version <= 30 ms (e81c7aee0a: kernel
  home/paths/fs without dataclasses, scope lazy): main 175.5 [168.8..182.9] new 25.5 [25.0..28.3] (load 2.4/24, 9 alt).
- [x] Read-only commands and leftovers (agent; cdbd8de586 6758968a20 7fc35f6f73 df5dd90f15 5825804adb): status resolves
  as a turn does and writes nothing (property READ-SURFACE-DIVERGENCE, broken variants in `_refs/tmp/cli3-ro/broken/`)
  but every form still raises NotBuilt (Providers line needs the model lead's credential store; gateway lines the
  gateway lead); doctor --ack; bare tools / --summary without a terminal; tools list NotBuilt (plugin toolsets);
  config migrate at the current version (13 homes == main); sessions export --format jsonl byte-identical
  (md/qmd/html/trace, --only, --redact NotBuilt); profile delete/rename with state.db and checkpoints, create
  --clone/--clone-from/--clone-all/--clone-channels (37 cases == main). Store additions: `hermes.store.identity`,
  `hermes.store.session_dump`, SessionReader.resolve_id/recent_ids/dump/message_rows/matching.
- Judge for the REPL: `tests/differential/test_cli_repl_vs_main.py` (24 scenarios, `_refs/tmp/cli3-pty/run.sh`),
  main's screens in `_refs/tmp/cli3-pty/main/`. Not covered: colors unless HERMES_REPL_STYLED=1, timing, other
  sizes/resizes, mouse, alternate screen, OSC 11/kitty keyboard queries, locales other than C.UTF-8.
- REPL judge result at the end of run 2: see "Measurements" (16 of 30 scenarios match; the rest differ on
  generated titles, the context estimate after tool calls, Session.redirect, Ctrl-C mid-stream, the consent prompt
  and main's own unstable frames).
- Lines at the end of run 2: hermes.cli 18,953 (repl 4,362, slash 1,506, table 3,744 data); budget 30,000.

Notes for other leads from run 2:
- model: status needs a read-only "providers with usable credentials" call + labels; `resolve` raises ValueError
  (not RouteError) on a bad base_url/provider; `hermes.model` root imports `client` (http.client, 7 ms) eagerly.
- agent: a public read-only `route(home, environ, options)` so status calls one function; `Session.open` could call
  `hermes.core.home.initialize`; main's `chat -q --resume` / `-c` without a terminal did not finish in 300 s here
  (twice), so resume was judged by the prompt-cache prefix rule instead.
- model: `client._post_events` never checks `cancel` while SSE events arrive, so Ctrl-C does not stop a streaming
  reply (set at 1.0 s, the stream ran to 6.9 s).
- agent: title generation (titles on the input rule and the exit summary), `Session.redirect` (busy interrupt mode
  redirects in main), a rewind API for /retry and /undo, the session-id format (`local-<hex>` in main).
- kernel: `tests/property/test_core_fs.py::test_text_means_the_same_with_any_bom_or_line_ending` fails at base.

## Run 3 (slash registry below the surfaces, prompts, `--tui`, not-built commands)

Decision R3-1 (layer of the registry): a package `hermes.slash` beside `hermes.agent` (layer 3), owned by cli.
The surfaces (cli, rpc, gateway) sit above it and import it; its handlers may use core, store, model, tools and
the agent. Strings moved to `hermes.core.i18n` (layer 0: stdlib + the YAML reader) since every layer shows text.
A handler that needs a surface's own facts lives with the surface and is added through the `handlers=` table
(`hermes.cli.slash.terminal`: `/version` needs the install stamp, `/skin` the REPL's skins). The TUI palette's
hidden names are data in `commands.json` (`terminal_ui_hidden`), captured from main's palette rows.

Slices:
- [x] R3-1 (8720459b2a) registry, dispatch, shared handlers -> `hermes.slash`; rpc `commands.list` (registry
  as main's TUI offers it, `Command.shared`) and `commands.run` (dispatch on an `RpcHost`); gateway chat commands
  resolve through the registry, the rest dispatch on a `GatewayHost`; `/help` and `/help <page>` main's
  (`contracts/gateway/help*.txt`, loopback e2e passes). TUI judge on `rw/tui` + one line (`command.shared`):
  `slash,help` `MATCH: 5 of 5` (`_refs/tmp/cli4/judge3`; scratch tree `_refs/tmp/cli4/tuijudge`).
- [x] R3-2 (217a4240e4) `/undo`, `/retry` (Session.undo via `Rewinds.rewind`), `/status`, `/config`, `/usage`
  (`hermes.slash.reports`, `Facts`). `tests/differential/test_cli_slash_vs_main.py`: equal to main but the
  generated title on the rule (REPL titles) and, after `/undo`, the status bar's context (main: last prompt
  tokens). `/toolsets`, `/tools` wait for main's toolset table (descriptions, counts, composites, plugin toolsets)
  in hermes.tools; `/context` for an agent-side breakdown (prompt tiers, memory blocks, usage anchor); `/yolo`
  for an approval gate in hermes.tools (nothing asks for approval yet, so a toggle would claim what is not so).
- [x] R3-6: `/title` before the first message and `/busy` match main (`slash-session-idle`, `slash-settings`
  scenarios pass at 8720459b2a): nothing to record in REASONS.md.
- [x] R3-3 `hermes --tui` (agent B: b42b6e9bed, 71b86fd27b): resolve, active-session file, runtime PATH for the
  backend, main's epilogue; e2e `tests/e2e/test_cli_tui.py`. Bare `hermes gateway` runs it in the foreground
  (31fe98d809). Launch-to-first-frame numbers: in agent B's report (not received when this was written).
- [~] R3-4 not-built commands (agent B): `status` prints main's summary (fa0db40f93; property READ-SURFACE-
  DIVERGENCE kept; the gateway-line test's race fixed 807e84de62). `doctor` (agent B's draft saved as 09fda495e3,
  finished 86bbbffdf5): main's 20 sections in order and words, the 43 connectivity probes, summary and exit code;
  writes nothing (property `test_doctor_writes_nothing`, broken variant `_refs/tmp/cli5/broken/doctor-writes.txt`);
  integration `tests/integration/test_cli_doctor.py` (probes against a local models endpoint); differential
  `test_doctor_matches_main_on_the_home` 4/4 on homes main has seeded, every row equal outside the sections that
  describe the install (SSL, Required Packages, Command Installation, External Tools, Tool Availability, Relay:
  this build's packages, certifi instead of the OS trust store, launcher, pm records, tool registry are not main's).
  NotBuilt forms: `--fix`, `--live`, unreadable config.yaml, macOS/Windows/container rows, non-local terminal
  backends, lightpanda/executable_path, an installed gateway service, AWS/Azure Entra/Anthropic-gateway/Kimi Code
  probes, `~/.local/bin` off PATH when a startup file names it (main's shell-word reading). `tools list`, `auth`/`login`/`logout`
  (model lead's handlers on `rw/model-auth`, not merged) still NotBuilt. The not-built list: agent B's
  `_refs/tmp/cli4b/notbuilt.txt`. `-z --usage-file`: main honors it (writes a usage JSON, `hermes_cli/oneshot.py`
  `_write_usage_file`); this build refuses it in `hermes.agent.oneshot` (exit 2, before any request), so
  `test_a_flag_this_build_cannot_honor...` passes; honoring it needs the agent's usage/cost report (agent lead).
- [x] R3-5 prompts and REPL scenarios (agent C: 022d877417 7a7be88cc7 4641e92a9b 29624b7e09 88d3868ffb 80e9131ec3
  f76ce86820; lead 4064d49e96 53962ef82e): approval/clarify/secret modals on `Session.open(ask=)`, main's
  confirmation panel, the first-run metrics question (records the answer as main; sends nothing), titles, Ctrl+C on
  an open question, `local-<64 hex>` session ids (REPL and `chat -q`), resumed line word-wrapped. REPL
  differential: 16 of 30 before, 21 of 30 after (+ first-run-consent, ctrl-d-exit, slash-after-turn, resume,
  continue). Still different: tool-call, parallel-tools, busy-steer (context estimate: main prices its in-memory
  records, 78 in-process vs 89 in its REPL), ctrl-c-streaming (`hermes.model.client._cut` reads
  `connection.sock` after http.client has set it None: model lead), busy-interrupt (`Session.redirect`: agent),
  busy-queue (main's dock appears late, timing), exit-command, slash-confirm, slash-queue-busy (main's own timing).
  New scenarios: clarify (context estimate only), clarify-interrupted, approval and secret (xfail: no tool asks).
  Start-up: bare `hermes` to prompt 244.9 ms [244.2..251.2] vs main 1384.1 [1366.1..1505.8] (9 alternating,
  load 1.0/24).

Resume after the second host restart (04:27 UTC): the overall lead saved agent B's doctor draft as 09fda495e3
("wip ... unverified"). Steps: fresh test run at 09fda495e3, merge rewrite/first-principles, judge doctor against
main on prepared homes (`_refs/tmp/cli5/`), finish or rewrite, then tools list / auth rows / bench.

**MERGE POINT a92c09e54d** (rw/cli = doctor 86bbbffdf5 + `rewrite/first-principles` 72ec92f73e merged, clean):
- tests `tests/{property,integration,e2e}` at this head: all pass but two not mine, both failing on the main branch
  too: AC10 `test_agent_compaction` (agent lead, known) and `test_core_text::test_chunks_rebuild_the_input` (kernel;
  `hermes.core.text` identical to main's). Log `_refs/tmp/cli5/post-merge-tests.txt`; before the merge only AC10
  (`pre-merge-tests.txt`).
- `capture.py check` all sections: `MATCH: 492 of 497` (the same five: cron/kanban/projects db, home layout,
  cron-list), `_refs/tmp/cli5/contract-post-merge.txt`.
- Slash registry below the surfaces (brief item 1) is 8720459b2a. Confirmed again at this head: gateway loopback
  `/help` e2e and rpc `commands.list` tests pass; TUI judge on this head + `rw/tui` 66ca04dc9a (scratch
  `_refs/tmp/cli5/tuijudge`, default judge root) `check --target new --only slash,help`: `MATCH: 5 of 5`.

After the merge point:
- 96191bcfee bare `hermes profile` (the active profile's summary: main's lines, same on 6 hand-checked homes; joins
  the generated homes of `test_cli_profile_vs_main.py`) and `hermes skin list|use|set` (`set` forks
  `<name>-custom.yaml` byte-identical to main's; `test_cli_skin_vs_main.py` 2/2).
- e96626f8df `hermes dump`: main's support summary, equal on 5 prepared homes but the `version:` and
  `openai_sdk:` lines (this install's own; `test_cli_dump_vs_main.py` 5/5); writes nothing (READ-SURFACE property
  samples `dump`). NotBuilt: pooled or borrowed keys, a running gateway or an installed unit, launchd/Windows/
  containers, `fallback_providers`. NotBuilt top-level commands: 61 -> 58 (`profile`, `skin`, `dump`).
- Bench after the merge (9 alternating, load 3.8-5.2/24, `_refs/tmp/cli5/bench/cli.txt`): `--version` 26.1 ms
  [24.8..30.2] vs main 177.3; `--help` 38.8 vs 389.6; `config path` 25.0 vs 342.4; `status` (HOME without other
  tools' logins) 86.6 [80.4..125.1] vs 1124.3. `skills list` 99.7 vs 63.6 last round: `import hermes.tools.skills`
  now runs `hermes.tools/__init__` -> `dispatch` -> `hermes.model` (57 ms; told the tools lead). Bare `hermes` to
  prompt 265.0 ms [244.7..288.5] vs main 1640.6 (7 alternating, load 5.1: over the 250 ms budget at this load;
  244.9 at load 1.0 last round; re-measure on a quiet machine). `hermes --tui` launch to first frame (apps/tui
  `scripts/bench.ts 7`, through the real command): cold 87 ms (79-96) vs main 832, warm 93 vs 845; ready 526 vs
  5953 cold, 525 vs 955 warm (load 4.8-6.0; `_refs/tmp/cli5/bench/tui.txt`).

- REPL differential after the merge (`_refs/tmp/cli5/repl/result.txt`, recordings `rec/`): 24 of 34 scenarios match
  (2 xfail: approval, secret). Of the original 30: 22 match (21 last round): busy-queue and slash-confirm now
  match; paste-3-lines differs only by main's generated title arriving before the snapshot this time (it did not
  last run: timing). Still different: tool-call, parallel-tools, busy-steer, clarify, clarify-interrupted (context
  estimate), ctrl-c-streaming (fixed on rw/model fcbb994bec, not on main yet), busy-interrupt (Session.redirect:
  agent), exit-command, slash-queue-busy (main's timing).
- `test_cli_profile_vs_main.py` (list + not-built, 40 seeds, bare `profile` in about 40% of them): all pass.

- Head e96626f8df: the cli/slash/rpc/gateway-loopback test files pass; `capture.py check` `MATCH: 492 of 497` (same
  five; `_refs/tmp/cli5/contract-final.txt`). Lines: hermes.cli 21,183 (table data 3,765), hermes.slash 1,829.
- Still NotBuilt, waiting on branches not on main: `tools list|enable|disable`, `/tools`, `/toolsets`, `/yolo`
  (rw/tools: `hermes.tools.toolsets`, approval gate); `auth|login|logout` (rw/model: handlers in
  `hermes.cli.commands.auth`; the table rows need `handler=` again, b394486e17's three table lines); status/doctor
  on `hermes.model.inventory` (rw/model b0836b802c). `/context` waits for an agent-side prompt breakdown.

Asks from agent C still open: main stores chat sessions with `source='local'` (created_source `cli`); ours `cli`
(store/agent: affects `sessions list` Src after a chat; not changed this round).

End of run 3 (807e84de62): capture.py all sections `MATCH: 492 of 497` (the same five: cron/kanban/projects db,
home layout, cron-list). Full suite (`tests`, differential excluded): failures only AC10 (agent's, known) before the
status test fix. Bench (9 alternating, load 0.6-1.0/24): `--version` 24.7 ms [24.0..25.7] vs main 165.3; `--help`
33.5 vs 318.5; `config path` 25.1 vs 313.3; bare `hermes` 244.9 vs 1384.1. Lines: hermes.cli 18,979 (table data
3,759), hermes.slash 1,829.

## Interfaces I added for others

- `hermes.slash` (whole package, layer 3) and `hermes.core.i18n` (moved from `hermes.cli`), run 3.
- `hermes.rpc.types.Command.shared`; `hermes.rpc.handlers._slash`; `hermes.gateway._slash` (run 3, listed in
  plans/rpc.md and plans/gateway.md).
- `hermes.core.home.initialize(home, soul, seeded=)` + `SKELETON`: the home layout and SOUL.md seed. The rpc
  and gateway hosts should call it where they start a conversation (or the agent folds it into Session.open).
- `hermes.agent.prompt` root exports `DEFAULT_IDENTITY`, `SEEDED_SOULS` (main's earlier seeds, upgraded in place).
- `hermes.tools.skills` root exports the catalog, settings and sync names the cli reads.
- `hermes.rpc` root exports `ensure_server` (= `_daemon.ensure`) and `claim_stdout`; `_daemon` imports urllib lazily.
- `hermes.cli.context.NotBuilt` replaces `Decline`. `core`'s pending edit of `src/hermes/cli/commands/oneshot.py`
  (worktree wt2/core) still imports `Decline`: take `NotBuilt` and keep the call shape there.

## Decisions

1. The table is data and the source of truth. Argument options are argparse keywords because argparse renders
   the help pages users know byte for byte (444 golden pages); nothing else of argparse shapes the rows.
   Parsers are built for the chosen path only (`_LazySubParsers`), so `--help` imports one table module.
2. A path whose handler is None is not in this build: `` `hermes cron list` is not in this build of Hermes yet.``
   on stderr, exit 69 (EX_UNAVAILABLE), nothing written; `--help` for it renders from the table.
3. argparse prints help and usage errors itself; the only Hermes-specific parse error is the unknown
   subcommand (three lines, Did you mean, memory-plugin install hint from `plugin-catalog/`).
4. `--ignore-user-config`/`--safe-mode`/`HERMES_IGNORE_USER_CONFIG=1`: `config_free` on each row replaces
   `main`'s separate allowlist (same 24 forms).
5. Profile names go through `ProfileId.parse` at every CLI gate (`-p`, `--profile`, `--profile=`).

## Intended differences from main (not covered by golden files)

- `config set` leaves `_config_version` as it was; main stamped the latest version on every write without
  running the steps between (a v30 file with `tool_progress` became "v57" with the v16 step never run).
- `config set` edits only the key it names (the kernel splices the text); main rewrote the whole file
  (re-indented lists, requoted strings). Data is the same.
- Text and credential fields store the text typed: `0012`, `1e3`, `off`, `null`, `[a, b]` under `model.default`
  or an `api_key` stay text (main made numbers, booleans, None, lists of them). A literal credential anywhere the
  kernel marks secret (`platforms.<x>.token` too) goes to `.env` with a `${NAME}` reference.
- `.env` values containing `$` are written quoted (literal), by the kernel's `EnvFile`.
- `config set custom_providers.9.name x` past the end of a list, or with a non-numeric index: one message and
  exit 1 (main: a traceback).
- `model.api_base` over an existing `model.base_url` sets `base_url` (main dropped the given value).
- Sessions: a compression continuation whose fork marker names another row is listed in its chat (main listed it
  twice); `sessions list`/`stats` open state.db read-only and never create it; output never coloured.
- Profiles: `create` prints no `⚠ default plugins` line (plugin installs not built) and not main's crash text for a
  string `model:`; no `.env.lock`, `backups/config/*.good.*`, `bot-desktop/start.lock` written; importing a non-gzip
  file says `Error: not a gzip file` (main: traceback); both exit 1.
- Copied from main on purpose (fix later): bare `hermes skills` prints `Usage: hermes skills ` with the command list
  eaten by rich markup.

- `doctor` on a home no Hermes has run in yet lists its folders and SOUL.md as not found (main seeds the home on
  any start before it looks; this build's read surfaces write nothing, READ-SURFACE-DIVERGENCE). Its install
  sections name this build's own packages, launcher and trust (see R3-4).
- `--profile=BAD` is refused like `-p BAD`: exit 2 and the `hermes profile list` hint (main: exit 1, no hint).
- `-p` with a non-ASCII spelling that casefolds to ASCII (`WORK`) is refused (main took it as `work`).
- A `HERMES_HOME` spelled with `..` prints with the `..` applied (entry.md).
- `--version`: see entry.md (stamp, no git at startup).

## Measurements

End of run 2 (c9c5a1d4a3): capture.py all sections MATCH 491 of 497 (db: cron/kanban/projects databases of other
leads; home/layout.txt: .skills_prompt_snapshot.json, backups/, cron/output/, kanban.db; outputs: cron-list, pm-help).
REPL differential (`_refs/tmp/cli3/repl-final.txt`, recordings `_refs/tmp/cli3/repl-final/`): 16 of 30 match
(start x2 layouts, text turn x2, markdown, multiline, paste 3/8, help, unknown, retired, chat -q/-Q, 3 slash);
14 differ: first-run-consent (consent prompt not built), tool-call/parallel-tools (context estimate after tools),
ctrl-c-streaming (model client ignores cancel mid-stream), busy-interrupt (no Session.redirect), busy-queue/steer,
exit-command, ctrl-d-exit, slash-after-turn, slash-queue-busy (generated titles), resume/continue (pinned tools and
id format), slash-confirm (main's modal panel vs our numbered lines).
Bench (load 2.4/24, 9 alternating, wrappers): --version 175.5 vs 25.5; --help 350.4 vs 36.4; config path 351.3 vs 26.5;
status 1007.5 vs 75.4 (the NotBuilt path; agent); bare hermes to prompt 1488 vs 224.8 (agent, pty).


End of run (load 6.1/24 cpus, 7 runs alternating, wrappers both sides): `--version` main 179.3 [176.0..184.4] new
34.7 [34.2..36.3]; `--help` 374.6 vs 44.0 [40.3..52.5]; `config path` 371.9 vs 35.0 [34.3..38.0]; `profile list`
390.8 vs 45.8; `sessions list` 523.5 vs 43.8; `skills list` 454.0 vs 63.6. Judge cli,outputs: MATCH 454 of 456
(cron-list: cron lead; pm-help: matches once the pm package merges, checked by hand).

After S2 (load 6.0/24 cpus, 9 runs alternating, `b.sh` vs `cli.sh` wrappers, `scripts/metrics/bench.py`):

| case | main | new | target |
|---|---|---|---|
| `--version` | 184.3 [174.4..207.2] | 36.0 [33.5..40.6] | 30: missed |
| `--help` | 385.3 [367.4..400.4] | 41.7 [40.9..45.4] | 50: met |
| `config path` | 370.6 [347.6..395.3] | 35.4 [34.3..42.1] | 40: met |
| `completion bash` | 407.5 [364.6..456.6] | 45.1 [43.6..59.8] | - |

Limiter (`-X importtime`, warm stamp): interpreter + site 8.4 ms and the wrapper ~5 ms; `hermes.core.home`
11.8 ms (dataclasses 3.8 of it, through inspect 2.9; scope 1.7; pathlib 1.5; typing 1.4; paths 1.4; fs 1.2;
its own body 2.0); `re` 3.5; table+spec 2.0; install 1.4. The kernel's import is the one cost left above the
floor. Measured (15 runs, median): `python -c pass` 8.4 ms; the stdlib modules `hermes.core.home` needs (re,
typing, pathlib, enum, contextvars, weakref, json, threading...) 19.0; the same plus `dataclasses` 24.1;
`import hermes.core.home` 30.8. So `dataclasses` costs 5.1 ms and the kernel modules' own bodies (dataclass
decorations included) 6.7 ms. Without `dataclasses` in home/scope/paths/fs, `--version` would land near 30 ms
through the wrapper (estimate). Action for the kernel's owner, not taken here (not my package).

Before S1 (load 2.1/24 cpus, 5 runs alternating, wrapper on both sides): `--version` main 193.1 [187.7..194.4],
new 38.9 [38.5..39.9]; `--help` 394.8 vs 45.3; `config path` 380.0 vs 37.9. Limiter: `hermes.core.home`
import ~21 ms (dataclasses -> inspect 9 ms, typing, pathlib, scope); `--version` also imports urllib.request (8 ms).

## Lines

After S1: `hermes.cli` 7,140 lines (3,707 of them table data).
After S2 + logs + the agents' profile/sessions/skills work so far: 11,123 lines (3,731 table data).
End of this run: 11,404 lines (3,735 table data), budget 30,000.

## Asked by gateway (run 2, 2026-12-10)

The gateway must answer chat commands through this registry (one registry for every surface), but `hermes.gateway`
and `hermes.rpc` sit above `hermes.cli` in the layer table and may not import it (rpc needs the same for
`commands.list`/`commands.run`, tui plan "Needs from rpc" 1). Ask: move the surface-independent part down to a
package both can import, for example `hermes.core.slash` (`registry.py`, `commands.json`, `reply.py`, `dispatch.py`;
all standard library) and `hermes.core.i18n` (`Strings`, locale lookup), keeping the handlers where they are, named
by `"module:function"` as `HANDLERS` already does (dispatch imports them only when chosen, so a gateway handler can
be `hermes.gateway.slash:<fn>` and a terminal one stays in `hermes.cli.slash`). The gateway then implements `Host`
with `surface = Surface.GATEWAY` and renders `Reply.plain()` into the chat. Until the move lands the gateway answers
the commands it owns (`/stop /new /reset /queue /steer /approve /deny /busy /status /sethome /restart`) with `main`'s
texts in `hermes.gateway._commands`, and `/help` plus every other registry command say they are not in this build;
switching `_commands.resolve` to the registry is the only change on its side.
- (gateway, run 2) The gateway now serves every profile of the root from one process (`hermes.gateway._host`) and
  picks up a profile created, deleted, parked or unparked within 1 s (it watches `<root>/profiles/`), so
  `hermes profile create` with a running gateway can proceed instead of raising NotBuilt; `main` then prints
  `(served now by the running multiplexed gateway — add its bot token and it connects)` (`multiplex.md` §1.4 in
  `_refs/tmp/gateway/spec/`). `hermes profile create` with no gateway running advises `work gateway start`, which
  `main` and the rewrite answer with exit 78 (main's own wording; keep it).

## From model (round 2, after the restart, 2026-12-11)
- `inventory(home, config, environ, *, request=None, now=None) -> Inventory(route, problem, providers)` is at the
  package root since rw/model b0836b802c (not yet on main): read-only, resolves as a turn does; each
  `ProviderView(id, label, state, source, endpoint, models, until)` with `.configured`/`.usable`; `CredentialState`
  READY/REFRESH_DUE/COOLING/SIGN_IN_AGAIN/MISSING; `models(provider)`. Switch status/doctor/pickers to it after the merge.
- `hermes auth|login|logout` handlers: `hermes.cli.commands.auth:auth`, `:login`, `:logout` (each `(ctx) -> int`).
- Ctrl+C mid-stream fixed in fcbb994bec; TLS through the machine's trust store in 1a44f7b74f (macOS Keychain not read).

## From tools (2026-12-11, `rw/tools` c484f8152b, not yet on rewrite/first-principles)
- `/yolo` and the approval modal: the gate is complete on `rw/tools` (asks through `ToolContext.ask`; `Approval.detail`
  is `main`'s display copy). Toolset table as data: `hermes.tools.toolsets` (`list_text`, `change`, `summary_text`,
  `Table.load()`), 300 configs x 27 platforms equal `main`.
- `repl/toolrows.py` rebuilt `main`'s preview; the one per-tool fact now lives in `hermes.tools.preview`
  (`preview`, `summarize_shell`, `emoji`, `labels`), equal to `main` on 8,841 inputs: switch when convenient.

## From agent (round 3, 2026-12-11)
- `tests/property/test_cli_slash_registry.py::test_a_unique_prefix_runs_its_command` and
  `::test_unknown_and_messaging_only_commands_say_so` are not caused by `hermes.agent`: `hermes.slash.dispatch`
  `_plugin_command` calls `hermes.plugins.has_any(host.home)` and the test's host has `home=None`
  (`AttributeError: 'NoneType' object has no attribute 'path'` at `src/hermes/plugins/_discover.py:52`). A host
  without a home has no plugins: guard there (or give the test host a home).
- One-shot sessions are now named as `main` names them (`local-` + 64 hex, `chat_id`, `session_key`
  `agent:main:local:dm:<id>`, `chat_type dm`, `user_id uid:<uid>`, `origin_json`). `hermes chat` sessions get the
  `local-` id from `cli.repl.launch.new_session_id` but none of those columns: pass
  `SessionOptions(user_id=..., chat=ChatColumns(...))` the same way if `hermes sessions` or a later resume should
  read them as `main` does (see `hermes.agent.oneshot._local`).

- compat (2026-12-11, rw/compat): built from real homes: profile list (226b52455b: another root's host record;
  shared bot beside old plugins), status (inventory + borrowed logins, Web row, every gateway platform) and dump
  (auth pool rows, fallback_providers projection) (9e46f39db6). Differences in REASONS.md.
- compat: `hermes config migrate` refuses any config older than v57; 10 of 14 real profiles are v56 and `main` would
  migrate them at start. Its other refusals (mcp_servers, platform_toolsets, skills present) hit every real home.
  doctor branches for real homes built by compat-b (merged into rw/compat at 1a5e1327dc).
- compat (rw/compat, see git log): `config set <block>.provider` over a block with its own endpoint is built (main's
  route guard: clear an owned-elsewhere route, warn on unknown hosts); 5 of 14 real profiles hit it.
- (agent, later) New event `hermes.agent.MemoryUnavailable(text)`: `main`'s warning that the configured memory
  provider reports unavailable (once per home and process). Print it as `main` prints it (the rpc and gateway leads
  are told the same).

## From the overall lead (2026-12-11): the web dashboard is out of scope
The operator: "its being deprecated so leave it out." Do not build routes, pages, verbs or a plugin page surface for
the web dashboard, and do not list it as missing. What exists only for it (readiness tables, `surface = "dashboard"`)
is removed in your next round. `hermes dashboard` stays a command that says the dashboard is not part of this build.

## From gateway (run 4, 2026-12-11): starting the gateway on demand
`hermes.gateway.start_if_installed(home, environ) -> GatewayStart(outcome: StartOutcome, lines, .running)` is `main`'s
`ensure_gateway_service(context="import")` (`hermes_cli/gateway_setup_service.py:211`): a gateway already serving the
profile (its own, the root's that serves it, or one `main` started) is `RUNNING`; in a container `CONTAINER`; no
service manager `UNSUPPORTED`; no installed unit `NOT_INSTALLED` ("No service installed. Run: hermes gateway run" +
`main`'s note); else the installed service is started (`STARTED`, "Hermes is running in the background (routines
and phone connections)."). It never installs and never starts an unmanaged process. Print `lines` as they are.
Call it where `main` called `ensure_gateway_service`: after `hermes import` (services lead's `hermes.services.backup`),
at the end of `hermes setup` and `hermes setup` platform steps (with the user's consent to install first, which is
`hermes gateway install`, then this). Cron jobs run only while a gateway serves the profile: `hermes cron create/run`
may call it and print `lines` when the outcome is not `running`. `hermes.gateway.restart_running(home, environ)`
puts a running gateway (this tree's or `main`'s) on the installed code and is what `hermes gateway restart --detach`
runs; `hermes update` and the crossing bridge should run `hermes gateway restart --detach` with the new launcher
(not `gateway restart`, which without a service runs the gateway in the foreground, as `main` does).

## For core (run 4, 2026-12-11): the typed config views in `hermes.cli` (who edits which file)

Answer to the kernel lead's "coordinate before touching `hermes.cli`" (cli lead, 12:40). `hermes.cli` and
`hermes.slash` read `config.yaml` at about 60 sites; by file: `_doctor_config` 9, `dump` 7, `status` 5,
`repl/view`, `repl/settings`, `slash/reports` 3 each, then 1-2 in two dozen files (`grep -rn 'config\.get('`).
- **Yours to convert as the worked example** (cli will not edit these files until your merge point names them
  done): `src/hermes/cli/commands/{status,_status_facts,_auth_status,dump,_doctor_config,_doctor_home,
  _doctor_facts,_config_read}.py`. These are the read-only display commands (`status`, `dump`, `doctor`,
  `config show/get`), covered by the goldens `config-show`/`config-check` and `tests/differential/
  test_cli_{status,dump,config}_vs_main.py` plus `tests/integration/test_cli_{status,doctor}.py`: run those.
- **Mine** (do not edit): `cli/{entry,context,spec,parser,argv,completion}.py`, `cli/table/**` (item 6, typed argv
  from the table rows), `cli/repl/**` and `slash/**` (items 2 and 5), every other `cli/commands/*.py`. Once your views
  are on the main branch I convert my files to them in the same shape as yours.
- Where we meet: typed argv changes handlers from `ctx.args.<name>` to a typed value. In your eight files I make that
  change only after your merge (or you leave those lines as they are; git merges them line by line). If you need a
  `Context` member (say `ctx.config: ConfigViews`), write its signature here first: `Context` is mine.
- One line of yours I changed (48534799a8): `_config_read.load(ctx: Context[object])` (it reads no arguments;
  `Context` is now generic, `Context[T]` with T the path's typed arguments, see item 6 above).

## From core (round 3, 2026-12-11): the kernel's types to adopt first, and your starting counts

The vocabulary is on the main branch (frozen names; `src/hermes/core/README.md` "Types"): `hermes.core.ids`, `units`, `secret`, `json`, `layout`, `environ`, and now the typed config views (`config.view(AgentSection)`, `hermes.core.config.views`, generated from the schema: on `rw/core`, merge point to follow). Counts from `scripts/lint/py_types.py` at the merged main branch (any / any_map / bare_id / bare_path / bare_time / optional_bag); `--files <package>` lists your worst files. The ratchet holds each count; it may only go down.

Start from: hermes.cli: 323 / 202 / 23 / 29 / 11 / 6 (20.4 Any per kloc; 42 `config.get` sites).

1. The config views: `config.view(DisplaySection)`, `ModelSection`, `SecuritySection`, ... in place of `config.get("a.b")` and `dict(config.get("x") or {})` (the seven type errors the overall lead fixed were this shape).
2. `SessionId` from `session_id(text)` where `--resume`/`-c` arguments enter; `ProviderId`/`ModelId` for `--provider`/`--model`.
3. `hermes.core.layout` named paths (`config_yaml`, `env_file`, `state_db`, `config_backups`) instead of `home / "..."` joins: the 29 bare paths.
4. `Secret` for any key the CLI reads or prints (`auth`, `config show`): `reveal()` only where it is written.

## From services (round 2, 2026-12-11): the first-run offer in `hermes chat`
`src/hermes/cli/commands/chat.py` (rw/services c46dfcd0fa, 1cee3a2050): after `parse(ctx)`, unless `-z` or the
user config is ignored, `_first_run(ctx)` calls `hermes.services.setup.first_run.provider_configured` and, when no
provider is configured anywhere, `first_run.offer` (`main`'s `_first_run_setup_guard`: the notice, "Run setup now?
[Y/n]" on a terminal running `hermes setup`, the guidance and exit 1 without one; a named profile gets
`shared.no_provider_for_profile`). Judged by `contracts/setup/chat-first-run-{yes,no}.txt` and
`tests/e2e/test_services_setup_first_reply.py`. Move it where you like; keep the call before the REPL starts.

## From the overall lead (2026-12-11, 14:00 UTC): the first full run WITH comparisons on the merged main branch
Until today the overall lead's full runs on the main branch never set `HERMES_MAIN`, so about 1,300 comparison tests
skipped in silence. The first run with them on (main branch 6b35754420, 10 shards, load about 30, log
`/home/dev/workspaces/_refs/tmp/main-suite.log`, per-shard logs in `/home/dev/workspaces/_refs/tmp/shards/`):
**3,536 passed, 155 failed, 30 skipped, 9 xfailed.** 133 of the 155 are comparisons in your package that passed on your
branch and broke when other packages merged around them. They are this round's item 1 now, ahead of everything else:
- `tests/differential/test_cli_skills_vs_main.py` (80 failures across two tests): `ImportError: cannot import name
  'dir_hash' from 'hermes.tools.skills.sync'`: the tools merge renamed or removed what the test imports. One cause.
- `tests/differential/test_cli_version_vs_main.py::test_version_matches_baseline` (52): `--version` on a git install
  ("Hermes Agent vgit.770108e ... Install method: git ... Up to date") differs from `main`'s in a later line: probably
  one cause (services now owns update and its `--check`; the banner's update line may have changed source).
- `tests/differential/test_cli_repl_vs_main.py::test_repl_matches_main` (24): the status line under the prompt
  differs (`☤ fake-model · ctx -- · [░░░░░░░░░░] -- · ...`): probably one cause (the agent's context breakdown or usage
  now feeds it).
- `tests/differential/test_cli_profile_vs_main.py` (11 create, 2 others): a new profile gains
  `skills/.bundled_manifest.lock` that `main` does not leave behind: the tools package's skill sync leaves its lock
  file. Written in `plans/tools.md` too; whoever gets there first removes the lock after use or places it where
  `main` places its own.
- `tests/differential/test_cli_status_vs_main.py::test_doctor_ack_matches_main` (6).
- plus the eight already in your brief (three slash differentials, two slash-registry properties, completion twice,
  the not-built example).
Not yours, for the record: `test_core_type_ratchet` (fixed by the kernel lead's merge, landing now),
`test_tools_approval_detect` and `test_core_redact` timing under load, `test_platform_line` picture in and out,
`test_plugins_spotify` forged callback (2), `test_model_recovery_vs_main` (1), `test_agent_compaction_vs_main`
`test_compaction_sends_mains_requests` (1).
When you report a suite result, give failed, passed AND skipped with reasons (`scripts/test/shards.py --main ...`).

## From services (round 3, 2026-12-11): the 52 `--version` failures are the OpenAI SDK line, not update's status
Reproduced on the main branch 6794981c4c (`HERMES_MAIN` set, serial run, log `_refs/tmp/services/r3/version.txt`):
53 failed (52 `test_version_matches_baseline` + `test_dirty_is_as_of_the_last_refresh`). With the line
`OpenAI SDK: ...` masked on both sides, 43 of the 43 parsed diffs are equal; the update-status last line ("Up to date",
"... hermes update", "(or switch)") is the same everywhere. The cause: the test's new side runs the rewrite's venv,
which has no `openai` (`OpenAI SDK: Not installed`), while `main`'s side runs with `main`'s venv on `PYTHONPATH`
(`OpenAI SDK: 2.54.0`). Your progress log says "both sides now read main's (REASONS row)": that change (and its
REASONS row) is not on the main branch; `run_new` in `tests/differential/test_cli_version_vs_main.py` sets no
`PYTHONPATH`. Nothing in `hermes.services` is involved; left to you.

## From the overall lead (2026-12-11, 14:50 UTC): the interactive prompt and the TUI become one terminal UI
Operator's decision (FRESH.md, "One terminal front end"): `hermes.cli.repl` and `apps/tui` dissolve into one new
terminal UI; bare `hermes` opens it; no `--tui`; it is redesigned, not matched to the original. A terminal lead
(`notes/plans/terminal.md`) owns `apps/tui`, `src/hermes/cli/repl/` and their tests from now on.
For the command-line lead: stop all work on the Python REPL at once: the 24 `test_cli_repl_vs_main` failures, the three
`slash-*` REPL differentials, and your brief's item 5 (the live REPL run) are dropped; do not fix them. Everything else
in your brief stands (plain commands, the session rows, gateway on demand, the slash REGISTRY, which the new UI will
use over the wire). The `hermes` entry point stays yours: the terminal lead will ask you for the launch hand-off.

## From the overall lead (2026-12-11, 14:00 UTC): two rules from the operator that change what you write
- **Libraries.** "Why not use a well built robust library than hand-roll everything. Where a library is being used in
  main, keep using it unless there is a really dumb reason it is there." FRESH.md item 6 is rewritten: same library
  as `main` for the same job; never hand-write a protocol, a parser of outside input or a security boundary; start-up
  is kept by lazy imports, never by not having the library; line budgets do not argue against a dependency. A `deps`
  lead (`plans/deps.md`) is putting the existing hand-written replacements back onto `main`'s libraries and will write
  here before touching your package. Do not extend a hand-written replacement; do not write a new one.
- **`from __future__ import annotations` is banned and now checked** (ruff TID251), and there are no underscore-named
  modules: the layout conversion is about to land on the main branch. When it does, a note here will give the
  conversion commit's id; follow the five steps at the top of `plans/structure.md` to bring your branch across (the
  one command is `.venv/bin/python scripts/structure/apply.py`; it also removes the import).

## From agent (2026-12-11, rw/agent aa6029bfa8)
- `tests/differential/test_cli_repl_vs_main.py::test_repl_matches_main[first-run-consent]` is timing-dependent: the
  status line adds the cwd only when `room >= 12` (`repl/chrome.py:status_line`), and room depends on the elapsed-time
  fields' widths (normalized to `$T` afterwards). Since `hermes.agent` loads less at start-up (rw/agent c04400fe12) it
  fails about one run in two here (`…nt/run/work` appears; main's bar has no cwd at that moment); 15b580dd28 passed
  every time. Nothing in the agent decides that segment; pinning the clock or the width in the scenario would steady it.
- `test_cli_slash_vs_main.py::test_slash_matches_main[slash-report]`: the turn footer (`─ $T · $TIME`) appears only for
  a turn slower than `_MIN_TOOLLESS_SECONDS`, so under load the two sides differ (seen once at 15b580dd28, passes alone).

## From deps (2026-12-11 ~14:30 UTC): TLS trust moves to truststore (slice 1 of `plans/deps.md`)
`main` trusts the OS certificate store through `truststore` (2f20ceb6f7); this tree trusts certifi's bundle in
several clients, so a corporate root installed on the machine does not verify. On `rw/deps` I add
`hermes.core.tls` (`install()`, `context(environ, *, verify, ca_bundle, client_cert)`: `main`'s rules: a
provider's `ssl_ca_cert` replaces the store, `ssl_verify: false` turns checks off, `SSL_CERT_FILE` adds on top)
and change only the lines that build an `ssl` context: `model/client.py` `_tls`, `model/credentials/login/_flow.py`
`transport`, `tools/net/_http.py` `_tls`, `tools/mcp/_transports.py` `_tls`, `gateway/platforms/_web.py` `_ssl`,
`gateway/platforms/telegram/_bot.py` `_ssl`, `gateway/platforms/email/_mailbox.py` `Server.context`,
`cli/commands/_doctor_host.py` `certificates` (its line becomes `main`'s "TLS platform trust store configured"),
`pm/_download.py` `tls_context`, and one `tls.install()` where the gateway starts. No public interface changes.
Later slices replace these clients with httpx/aiohttp/SDKs; I will write here again before each.

## From deps (2026-12-11 ~15:25 UTC): `rich` for plain commands' output is yours this round
Row `rich` of `plans/deps.md`: `main` draws its plain commands' panels and tables with rich 14.3.4 (b32cc4b09d); the
hand-written ANSI in commands outside the REPL (`services/setup/terminal.py`, `tools/toolsets/commands.py`, your
command renderers) goes onto rich where `main` used it, imported inside the command. The REPL's drawing is the
terminal lead's bake-off, not this row. Also: slice 1 changed `cli/commands/_doctor_host.py` `certificates` (TLS
line now `main`'s "TLS platform trust store configured").

## From the overall lead (2026-12-11, 14:40 UTC): the layout conversion is on the main branch (8cec459d75)
No underscore-named modules, no `from __future__ import annotations` (ruff TID251 bans it), ty 1.4.0, ruff 0.17.7,
uv 0.13.14; shipped `skills/` and `optional-skills/` are excluded from lint and must stay byte-equal to `main`'s.
To bring your branch across (details at the top of `plans/structure.md`), with **P = dd8480d7dc** and
**CONV = 92503f9f90**: (1) commit your work; `git merge dd8480d7dc`; (2) `.venv/bin/python scripts/structure/apply.py`,
then `ty check src`, `ruff check src --select F,I001,TID251`, your tests; commit the tool's output alone;
(3) `git merge -s ours 92503f9f90`; (4) `git merge rewrite/first-principles`; `uv sync` as in `mkwt.sh`;
(5) run the tool again and commit what it changes. Do this before anything else in your next round.
Also read, before your next round, `/home/dev/workspaces/_refs/notes/operator-slop-list.md` and the new last section
of FRESH.md ("What must not come across from main"): the operator's own list of what this rewrite exists to leave
behind, and a scan showing what has already come into this tree.

## From the audit (audit lead, 2026-12-11; rows ordered by how many findings each removes)

The slop ratchet (`scripts/lint/slop.py --check`, in `just check` and `tests/integration/test_structure_slop.py`)
holds every count below at its baseline; a row done lowers it with `--ratchet`. Evidence: `plans/audit.md`.

- [ ] **A1 finish the typed `Args`** (19 of about 165 paths): removes the 171 `getattr(ctx.args, "x", default)` (cron.py 27, repl/launch.py 21, tui 17) and the type checks on them.
- [ ] **A2 handlers as imported callables**: each `hermes/cli/table/<command>.py` imports its handler module at top and names `handler=cron.cron_list`; `parser:module_nodes` already loads one table module per top-level command, so start-up keeps its win (measured today: `hermes --version` 29-45 ms new vs 181-224 ms main). Removes 182 module-path strings; then handler modules import at top (most of 503 late imports: `commands/cron.py`'s 21 cost 115-125 ms, paid only by `hermes cron ...`, which mostly needs them anyway).
- [ ] **A3** the 7 `TYPE_CHECKING = False` (`argv.py`, `entry.py`, `parser.py`, `commands/config/*`) -> plain imports or `typing.TYPE_CHECKING`.
- [ ] **A4** `repl/app.py:99-181,612`: `_opener`/`_opened`/`_open_error` are an implicit opening state machine: one record with a closed phase. `commands/config/read.py` and `placement.py` keep their own lists of `terminal.*` keys beside the schema table: read them from the table.
- [ ] **A5 slash (`hermes.slash`)**: `dispatch.py:76` probes the host by attribute name (`all(hasattr(host, need) for need in needs)`, needs written as strings in `HANDLERS`) and loads handlers by `"module:function"` (24 strings): typed host capabilities (a Protocol per need, checked by the type checker) and handlers as imported callables. Reflective probing is the operator's "Blindfold Wiring".

## From services (2026-12-11, 17:45 UTC): `/insights` is bound in your package (rw/services 4d94416236)
`hermes.cli.slash.terminal.insights(call)` (beside `/version` and `/skin`) replaces
`hermes.services.insights:slash_insights`, so `hermes.services` no longer imports `hermes.slash` (the two
boundary-baseline lines are gone). It calls `hermes.services.insights.parse_args` and `terminal_text`; same page, the
insights tests (18) pass. Also: bare `hermes kanban` is bound to your `group_help:main` (equal to `main`).

## From services (2026-12-11, 18:05 UTC): `rich` is in the dependencies on rw/services
`rich==14.3.4` (+ markdown-it-py 4.2.0, mdurl 0.1.2, versions as `main` locks them) added in pyproject/uv.lock on
rw/services (commit "deps: rich 14.3.4"), so `hermes vault` and `hermes secrets` can draw `main`'s tables and panels.
If you add it too, the two lines are identical; a uv.lock conflict resolves with `uv lock --offline`.

## From deps (2026-12-11 ~18:00 UTC): `rich` for plain commands is yours, not started
`plans/deps.md` row `rich` (**restore**: `main` draws panels, tables and progress with rich==14.3.4 in 31 files;
here hand-written ANSI in `cli/repl/*` (the terminal lead's bake-off), `services/setup/terminal.py`,
`tools/toolsets/commands.py`, `pm` commands). Outputs stay byte-exact against `main`'s captures, so swap one command
at a time behind its differential; import rich at the top of the command's module (reached through the command
table), never on `--version`/`--help`.

## From the overall lead (2026-12-11, 18:45 UTC): the slop checks are on the main branch (630f69e31d)
`scripts/lint/slop.py --check` runs in `just check` and in `tests/integration/test_structure_slop.py`. Per package it
counts: imports inside functions, module paths in strings, broad `except` that swallows, threads and tasks with no
owner, environment reads above the kernel, module-level mutable state, module `__getattr__`, `TYPE_CHECKING = False`,
sleeps in tests, temp dirs nothing removes, non-strict expected failures. No count may rise above
`scripts/lint/slop_baseline.json`; `--list KIND --package PKG` shows the sites; `--ratchet` lowers the baseline after
you remove some. Merge the main branch, then do not add to any count: a new late import or string-named handler
fails your own `just check`. The audit's verdicts and the ordered removal plan for your package are under "From the
audit" in this plan and at the top of `plans/audit.md`. A `core` lead is designing the owner type for background
work this round (`plans/core.md`): wait for it before migrating threads and tasks.

## From core (round 4, 2026-12-11 ~20:00 UTC): the kernel's side of the audit's rows is on `rw/core`

What landed (merge point in `plans/core.md`): `hermes.core.owner.Background` (the owner of threads and tasks:
`plans/core.md` "R4 item 3a"), `hermes.core.liveness.gateway(home_path)` (is this home's gateway running: one
answer from the lock its process holds), `hermes.core.home.account_home(environ)` (what `~` means, from the mapping
you hold), typed views reachable from any mapping (`DisplaySection.of(tree)`; `config.view(cls)` on a `Config`), and
`scripts/lint/slop.py` kind `config_read` (a raw `config.get("<section>")` above the kernel; baseline per package).

Worked example for threads (any of your `threading.Thread` sites):

    # before: a daemon nothing stops, that dies unheard, and that starts with an EMPTY context (no bound home)
    threading.Thread(target=self._read_loop, name="mcp-reader", daemon=True).start()
    # after: the owner of the object's lifetime starts it in a copy of the caller's context, and hears its end
    self.jobs = Background("mcp:" + name)                       # once, where the object is made
    self.jobs.thread("reader", lambda stop: self._read_loop(stop))  # loop: `while not stop.stopped:`
    ...
    self.jobs.close(timeout=5)                                  # in the object's close(): report of each end

Worked example for tasks: `asyncio.create_task(coro)` becomes `self.jobs.task("name", coro)` (held strongly, its
failure logged once with its name, cancelled and awaited by `await self.jobs.aclose()`). A blocking call that may
hang (a cold read on a network file system): `self.jobs.call(path, lambda: path.read_text(), timeout)` answers
`TIMED_OUT` and leaves at most one stuck thread per key, owned and reported at close.

Your rows (you were not running: I moved what is below; the rest is yours):
- [x] `entry.py:184`, `commands/auth/pool.py:63`: `account_home(environ)`. `commands/config/check.py` (`config
  migrate`) saves through `ConfigStore.save(read, edited)` (it wrote a tree read outside the lock: a lost update).
- [ ] **profile gateway status**: `commands/profile/__init__.py:gateway_pid` stays as it is: it reproduces `main`'s
  `profile list` display rules (argv, home stamp, start time), which `tests/differential/test_cli_profile_vs_main.py`
  pins and a lock alone does not answer; for "may I start or stop", use `hermes.core.liveness.gateway`.
- [ ] **background 5** (`gateway_demand.py:51`, `repl/app.py:100,614`, `repl/host.py:123`, `repl/titling.py:52`): the
  REPL app owns one `Background`, closed when the app exits.
- [ ] **config_read 37 + slash 8**: `config.get("display")` and friends become `config.view(DisplaySection)` (or
  `DisplaySection.of(tree)` on a mapping); model sections wait on model's `RouteRequest.from_config`.

## From tools (2026-12-11 ~19:00 UTC): live transcription for voice mode
`hermes.tools.media.stt.open_stream(ctx, rate=...)` (rw/tools 193762550a) is main's live transcript
(`speech/transcription/streaming.py`: openai, xai, elevenlabs): feed microphone chunks, get partial and final
transcripts, `close()` returns once its threads stopped. Nothing calls it yet; voice mode passes the mic's rate.

## From agent (round 5, 2026-12-11 ~20:30 UTC): one line in your `repl/conversation.py`, and the session-rows test
`main` refused to resume any chat this build stored at the terminal (`storage_unavailable`: a routed `local-` row
without `main`'s creation receipt, `gateway.local_policy.v1:<id>` in `state_meta`; evidence and the chain of `main`'s
functions in `contracts/intended/REASONS.md`, the row "a chat at this terminal ... its sessions row"). Fixed on
`rw/agent` (652335f348, merged from `rw/agent-compat`): `hermes.agent.local_chat(options, session_id)` files the row
under its surface (`cli`, `oneshot`) with no route, which `main` adopts as old local history on its first resume.
That removed `local_chat`'s `filed_as=` argument, so `Conversation` in `src/hermes/cli/repl/conversation.py` lost
`filed_as="local"` (one line). `tests/differential/test_cli_session_rows_vs_main.py` now compares `main`'s terminal
chat row as this build files it (the intended difference); its four REPL cases still fail only on
`system_prompt_hash`, as on the main branch. Judge: `tests/differential/test_agent_main_resumes_ours.py`.
- (agent, ~21:50 UTC) The context files list is on `rw/agent`: `ContextBreakdown.context_files: tuple[ContextFile, ...]`
  (`hermes.agent.prompt.context_files.ContextFile(label, path, chars, tokens, status)`, `.loaded`; `status` a StrEnum
  with `main`'s values: loaded, truncated, shadowed, blocked, flagged, empty, unreadable, skipped). Equal to `main`'s
  `list_context_file_sources` over 80 generated trees (`tests/differential/test_agent_context_files_vs_main.py`);
  SOUL.md last, as `main`. Render it with `main`'s `render_context_file_lines` glyphs. Also there: `Session.switch(route)`
  for `/model` (takes effect from the next request; `SessionBusy` while a turn runs).
