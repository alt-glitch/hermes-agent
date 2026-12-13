# audit: what seeped in from `main` (independent review)

Worktree `/home/dev/workspaces/_refs/wt2/audit`, branch `rw/audit`, from `rewrite/first-principles` at 8cec459d75.
Brief: the operator's slop list (`notes/operator-slop-list.md`), their eleven kinds of fix, FRESH.md.

Status: DONE for this round (report below; merge point 1 at 8b17aa22a5).

## Report (for the operator: verdicts first)

**In one paragraph.** The rewrite's big shapes are right: no giant import cycle (the largest is 10 modules; `main`
had one of 1,997), no function over 120 lines, no mixins, lifecycles mostly typed (the MCP connection is a state
machine), tests barely mock (4 `monkeypatch.setattr` in the whole suite), the TypeScript side parses the wire once
against generated shapes. What seeped back is smaller-grained and everywhere: the start-up win was bought with
1,495 imports inside functions and 438 module paths in strings, most of them behind a lazy seam that already
exists; data enters untyped (tool arguments, platform payloads, argparse namespaces, raw config keys) and is
type-checked far inside; 190 catch-alls that swallow; 76 threads and tasks with no owner; and one job, "is this
home's gateway running", answered five different ways. Every one of these counts is now held by a ratchet.

Verdicts: G gone by design, R reduced (present, contained, not spreading by design), B came back.

| Slop item | core+store | model | tools | agent | rpc | cli+slash | gateway | plugins+pm | cron | services | TS |
|---|---|---|---|---|---|---|---|---|---|---|---|
| Reflective probing | G | G | R | G | R | B (1) | R | R | G | R | G |
| Unowned globals, env | R (2) | R | G | G | B (3) | R | R | B (pm) | G | R | G |
| Cross-surface duplication | B (4) | G | G | G | R | B (4) | B (4) | G | B (4) | B (4) | G |
| Layering, cycles | G | G | G | G | G | G | G | G | G | G | G |
| Late imports, string-named internals | R | B (5) | B | R | B | B (6) | B (7) | B (5) | G | B | G |
| God files, mixins, long functions | R (8) | G | G | G | G | G | G | G | G | G | G |
| Flag soup | G | G | G | G | G | R (9) | G | G | G | G | G |
| Checks away from the boundary, catch-alls | R | B | B (10) | R | R | B | B (11) | R | R | R | G |
| Unowned background work | R | R | B | B (12) | B | R | B | R | R | G | n/a |
| Profile and home leaks | G | G | G | G | R | R | R (13) | B (pm) | G | R | n/a |
| Tests: mocks, private reach | G | G | G | G | G | G | G | G | G | G | G |
| Tests: sleeps, leaks, change detectors | (see tests) |

1. `slash/dispatch.py:76` `all(hasattr(host, need) ...)`, needs written as strings; cli handlers read argparse by
   `getattr(ctx.args, "x", default)` 171 times (`commands/cron.py` 27): typed `Args` exists for 19 of ~165 paths.
2. `core/config/store.py:100,128,129`: three module caches under one lock; 22 of the tree's 25 module-state sites.
3. `rpc/handlers/automation.py:124` builds `dict(os.environ)` inside a handler; 11 environment reads in rpc.
4. "Is this home's gateway running": `gateway/commands.py:44` (takes the lock), `services/update/checkout.py:125`
   (gateway_state.json + kill 0), `cli/commands/profile/__init__.py:338` (lock + pid files + pid namespace),
   `cron/tool/summary.py:142` (opens gateway.lock itself), `services/kanban/workers.py:20` (a copy of
   `core.proc.pid_alive`); `environ.get("HOME") or Path.home()` written 20 times outside core.
5. `model/__init__.py:294`, `credentials/__init__.py:154`, `plugins/__init__.py:67`, `pm/__init__.py:62`,
   `hermes_plugin/__init__.py:78`: PEP 562 maps of names to module paths (131 strings in model alone). The boundary
   check already allows submodules in `__all__`, so a caller can import `hermes.model.cancel` and the root needs none.
6. `cli/table/*.py`: `handler='hermes.cli.commands.cron:main'` (182 strings), and the handler module behind that seam
   imports lazily again (`commands/cron.py` 21 late imports = 115-125 ms, paid only by `hermes cron ...`, which uses
   them). Start-up measured today: `hermes --version` 29-45 ms new vs 181-224 ms main (7 runs each, load 17): the
   seam keeps that; the imports behind it do not add to it.
7. `gateway/process/assembly.py` imports its own package inside functions 30 times (238 in gateway): the long-running
   composition root gains nothing from it.
8. `core/config/views.py` 4,689 lines, generated (fine), but its fields are `JsonValue`, so 152 raw
   `config.get("key")` + `isinstance` outside core read around it (`agent/prompt/context_files.py:57-60`).
9. `cli/repl/app.py:99-181,612`: `_opener`/`_opened`/`_open_error` are an opening state machine in three fields.
10. 67 tool handlers take `args: Mapping[str, Any]` (191 `args.get`); `tools/files/read.py:183` catches everything
    though `registry/dispatch.py:240` already turns every exception into the error envelope: 95 catch-alls in tools.
11. `platforms/telegram/__init__.py:107-125` walks `update.get("message") or {}` through the adapter; 604 `Any`.
12. `agent/prompt/context_files.py:44` leaves a daemon thread behind on every timed-out read.
13. `gateway/process/supervisor.py:127`, `service/systemd.py:38`: the account home re-derived from the environment.

**Better than `main`, keep it:** one-direction layers with a boundary check; small modules and functions; typed
lifecycles (MCP `Lifecycle`, gateway `LinkState`); one slash handler table shared by every surface with thin hosts
(`cli/repl/slash_host.py`, `gateway/inbound/slash_host.py`, `rpc/handlers/slash.py`, about 100 lines each); the
environment handed down as an argument (only 46 reads above the kernel); config views generated from one table;
the TypeScript wire decoded once (`packages/wire/src/decode.ts`), casts near zero, no module mocking, the largest
component 582 lines; tests through real entry points (real `hermes` processes, real ports) with almost no mocks.

**Tests.** Comparisons with `main`: the profile, config and sessions comparisons pin stdout, stderr, exit code
and the files written, which the operator made a contract today. The REPL comparison
(`tests/differential/test_cli_repl_vs_main.py`) compares whole terminal screens, mid-turn frames included ("only as
stable as the moment", its docstring), with a dozen regexes that blank banners, tips, spinners and a timing line
that "depends on the machine's load, not the code": a change detector that turns red together on any banner
change (on 8cec459d75 most of its scenarios were red at once), and two scenarios ("approval", "secret") are
`xfail(strict=False)`, so they pass whether the feature works or not. Keep its message-to-model and exit-status frames; drop the frame-by-frame screen. Leaks: 9 docker containers
(`hermes-conformance-sshd`, `hermes-task-id=conf-*`) up since 12:55 from the tools lead's backend rigs; /tmp holds
212,344 entries (42 `mkdtemp`/`mkstemp` in tests, one per Hypothesis example in places); 262 sleeps in tests;
a wall-clock ratio test (`test_core_redact.py::test_cost_is_linear_on_repetitions`) fails 2 of 3 alone at load 32.
"Broken variant" evidence in the property tests (36 files) is planted-bug proof only; the fix-commit replay below
is the first measurement against real past fixes.

**The operator's three standards on cron and core** (on f1f9c6375a; detail and evidence `plans/audit-measure.md`):
- (a) Fix-commit replay. Cron: 5 `main` commits, 6 behaviours, **3 RED, 3 GREEN**. RED: 553388b320 (refuse to write
  over an unreadable jobs.json, fault), 42157079fe `forget_rules` (security), 480722fe98 (one-shot read in the job's
  zone). GREEN, so no test guards them: 42157079fe's bounded-filler `disregard` (security), 7ca5cca50a
  (`repeat.completed: Infinity` stops every job loading, fault), 3035c0c0ec (`grace_minutes: 0` floor;
  `policy.py:41` never runs in any test). Core: 5 commits, 6 behaviours, **0 RED**: numeric credentials masked
  (5a75ee30e4, both halves, security), atomic write through a symlink (9a4c2892b6, fault), new-file mode
  (714013c493), a non-mapping config section (b1e452e566, crash), `..` in HERMES_HOME (770108ef16, path security).
  Each revert was probed to change behaviour. Gaps found, not replayable: errors written raw to jobs.json
  (main ab72642d8b scrubs them), `core.fs.write_json` raises on a lone surrogate (main 4157494d2f), no CDP-URL token
  masking (main a62cb1a61e).
- (b) Branch coverage, subprocesses included: cron 84.8% statements / **68.7% branches**; core 76.4% / **66.1%**
  (slight undercount). Both below the operator's 75% branch bar. Zero: core `profiles/clone.py`, `profiles/
  channels.py`, `scope.py`, `environ.py`, `i18n.py`; cron `notepad.py` 38%, `tool/arguments.py` 47%.
- (c) Three shuffled single-process runs each (seeds 11, 22, 33): no order dependence, no leaked containers,
  processes, repo files or threads. Two failures at this head on the clean tree, in every run and alone:
  `tests/e2e/test_cron_gateway_bots.py::test_each_target_that_is_not_a_chat_gets_the_run_once` (Inbox delivery:
  `no such column: lineage_root_id`, the known `session_rows.py` red) and a new Hypothesis counterexample,
  `test_core_config_yaml.py::test_a_save_applies_only_its_own_changes` (a config save drops another writer's
  sibling section). Unclosed resources (warnings as errors): 64 in cron's tests and 1 in core's, all in test code.

Verdict on the tests: they go through real entry points and rarely mock, but on real past fixes they caught
3 of 12 behaviours, and coverage of branches is about two thirds. The planted "broken variants" overstate them.

**Checks added** (merge point 1, below): 12 kinds, baselines counted on f1f9c6375a, each shown firing.

**Removal plan** (rows "From the audit" at the end of each lead's plan; in order of findings removed):
1. core A1 `Background` owner type (76 sites in 11 packages wait on it).
2. tools A1 + A2 typed tool arguments and one error boundary at dispatch (67 handlers, 191 `args.get`, 95 catch-alls).
3. cli A2 + plugins/model/pm A1: handlers as imported callables behind the one seam per table; package roots
   without PEP 562 maps (about 330 module strings, 5 `__getattr__`, most of 1,495 late imports).
4. core A3 typed config views used everywhere (152 raw reads + their `isinstance`).
5. gateway A1 typed platform payloads (604 `Any`).
6. cli A1 typed `Args` for the remaining ~146 paths (171 `getattr`).
7. core A2 one gateway-liveness owner and one account-home function (5 + 20 copies).

**Not looked at:** the desktop app's renderer beyond sizes and the type ratchet; the terminal UI; sequential
awaits, SQLite whole-row reads and regex compilation in hot paths; workaround comments; 90-day fix churn; shotgun
surgery (co-change clusters); the hand-written protocol code (`plans/deps.md` replaces it).

**MERGE POINT 1 (current): `rw/audit` at 8b17aa22a5, on main f1f9c6375a.** The checks with their baselines counted
on the merged stack: `scripts/lint/slop.py` + `slop.toml` + `slop_baseline.json`; `just slop` inside `just check`;
`tests/integration/test_structure_slop.py` (5 pass: the real tree at baseline, each kind planted and counted, a
count above baseline fails, the declared exceptions honoured, ruff counted per package); ruff `ASYNC` selected
(ASYNC109 ignored). Proof on the real tree: `_refs/tmp/audit/planted-check-f1f9.txt` (all 12 kinds fire, rc=1).
Totals at baseline: late imports 1,495; module-path strings 438; swallowing broad excepts 190; unowned threads and
tasks 76; environment reads above the kernel 46; module state 25; module `__getattr__` 5; `TYPE_CHECKING = False`
8; ruff findings 111; test sleeps 262; leaked temp dirs in tests 42; lax xfail 2.
After merging other branches: `python3 scripts/lint/slop.py --ratchet` only lowers; a rise is fixed, not
baselined (overall lead's `--reset` at a merge is the one exception). Known red not ours: the type-count check.

## Progress log

- started: worktree made at 8cec459d75.
- MERGE POINT 1 (checks): `rw/audit` at 5177833e6c. `scripts/lint/slop.py` + `slop.toml` + `slop_baseline.json`,
  `tests/integration/test_structure_slop.py` (5 pass), `just slop` in `just check`, ruff `ASYNC` selected (ASYNC109
  ignored). Planted-example proof: `_refs/tmp/audit/planted-check.txt` (all 12 kinds fire).
- running: full suite (shards) on 8cec459d75 for leak evidence; helper measuring cron+core (brief `plans/audit-measure-brief.md`).
- fifth stop (15:10). Resumed 17:00: merged main f1f9c6375a (clean), baseline reset on it, files ruff-formatted,
  planted proof re-run: MERGE POINT 1 at 8b17aa22a5 (top of this file).
- 17:20 helper relaunched (cron+core measurements, resumes from its logs; worktree merged to f1f9c6375a).
- 17:25 reading notes (findings so far, examples to go in the report):
  - one owner per job CAME BACK: "is this home's gateway running" answered 5+ ways: `gateway/commands.py:44 running`
    (lock acquire), `services/update/checkout.py:125 running_gateway_pid` (gateway_state.json + kill 0),
    `cli/commands/profile/__init__.py:338 gateway_pid` (lock_held + pid files + pidns), `cron/tool/summary.py:142
    scheduler_alive` (opens gateway.lock itself), `services/kanban/workers.py:20 alive` (copy of core.proc.pid_alive).
    `environ.get("HOME") or Path.home()` written 20 times outside core.
  - check where data enters CAME BACK in tools and gateway: 67 handlers take `args: Mapping[str, Any]`, 191
    `args.get(...)`; `tools/files/read.py:179 read_file` catches Exception though `registry/dispatch.py:240` already
    turns every exception into the error envelope (the boundary written twice). Telegram `platforms/telegram/
    __init__.py:107-125` reads `update.get("message") or {}` dicts through the adapter instead of one parse.
  - CLI handlers read argparse Namespace by `getattr(ctx.args, "x", default)` (171 in cli; cron.py 27): untyped args,
    the table knows each command's arguments but hands an untyped bag.
  - late imports: lazy seam exists (cli table -> 'hermes.cli.commands.cron:main') yet the handler module behind it
    imports lazily again (cron.py 21); gateway composition root `process/assembly.py` imports its own package in
    functions (30). model/__init__.py: PEP 562 map with 91 module strings (confirmed suspicion).
  - lifecycle: mostly GONE (MCP Connection is a Lifecycle state machine; no class sets >=9 fields after init except
    cli Repl: `_opener/_opened/_open_error` = an implicit opening state machine, app.py:99-181,612).
  - background: telegram/signal ensure_future races are locally owned (false positives); real: `agent/prompt/
    context_files.py:44` abandons a daemon thread per timed-out read; 47 bare Thread( with no owner type.
  - better than main: largest import SCC 10 modules (main: one of 1,997), no function >120 lines, 4 monkeypatch.setattr
    in all tests, TS wire parsed once against generated shapes (packages/wire/src/decode.ts), casts ~0, no vi.mock.
  - tests: differential repl (`test_cli_repl_vs_main.py`) compares whole pty screens incl. mid-turn frames (its own
    docstring: "only as stable as the moment"), xfail strict=False, mkdtemp per module; profile differential compares
    stdout/stderr/exit + on-disk tree (contract). 9 docker containers `hermes-conformance-sshd` up since 12:55 from
    the tools lead's backend conformance rigs (rw/tools, not merged); /tmp holds 212,344 entries.

## From tools (2026-12-11, rw/tools a37cdd608c): two declarations for slop.toml, if you agree
- `[lazy_seams]`: `"hermes.tools.mcp.client.attempt:sdk"` (the MCP client's SDK side: `client.session`, `client.oauth`,
  `client.signin` import the `mcp` SDK at their top and load only through this function, ~0.5 s off every start-up).
- `[module_tables]`: `"hermes.tools.specs.*"` (the spec rows name handler, availability, render and guard functions as
  "module:function", loaded by `hermes.tools.registry.types:resolve_ref`; `tests/integration/test_tools_spec_refs.py`
  resolves every one, so a stale path fails CI). That is 40 of hermes.tools' 49 module strings.
hermes.tools on your slop.py at a37cdd608c vs 1778c940dc: late imports 172 -> 137, broad excepts 101 -> 95, unowned
threads 17 -> 12 (MCP connection chores on its supervisor), ruff 7 -> 6.
- 18:50 helper done: measurements in the report; test rows added to cron.md (A2) and core.md (A5); removal rows
  "From the audit" appended to core, cli (incl. slash), tools, gateway, model, agent, rpc, plugins, pm, cron,
  services plans. Report at the top is final for this round.
