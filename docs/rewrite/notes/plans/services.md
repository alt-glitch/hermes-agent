# Plan: services (`hermes.services`: setup, model picker, update, backup, kanban, projects, the rest)

**Merge point (round 3, vault + fallback + the ledger's rows): fe827b0f35** (rw/services on f1f9c6375a). Since
b27dfddaf6: `hermes vault` (7 rows; `test_services_vault_vs_main.py`: 17 steps, vaults as data, config bytes),
`hermes fallback` (6 rows; helper rw/services-fallback merged at f4d0cbbd0a: 14 cases equal, real homes 19/21 steps,
6 REASONS rows), `project` / `memory` / `pause` / `resume` differentials (`memory status` for a provider not
installed now reads as `main`), bare `kanban` / `kanban boards` / `webhook` bound, `rich` 14.3.4 added (cli and deps
leads told). Run at 66d3b4af24 (vault, fallback, kanban-reads differentials + model fallback/recovery): 107 passed,
0 failed, 1 skipped, 1 xfailed (`_refs/tmp/services/r3/fb-vault.txt`). Bridge at the round's end 5/5 (3 at
`bridge-end.txt`, the 2 desktop hand-off cases after their import paths followed the desktop's move and `pnpm install
--offline`: `bridge-desktop.txt`). Static: ty, ruff, boundaries clean; type counts at the main branch's own excess
for services/store, tools and kanban at baseline. Ledger by its own mapping (`_refs/tmp/services/r3/scripts/
proofmap.py`): services rows of the cli surface 100 proven, 0 built-unproven, 81 absent of 181 (19 / 65 / 97 at
this session's start). Services tests through `scripts/test/shards.py --main` at bc42134f90 (the runner now takes files):
260 passed, 1 failed, 5 skipped, 13 xfailed (`_refs/tmp/services/r3/shards.log`); the failure is
`test_compat_memory`'s "writes nothing" (the kernel's `ConfigStore` keeps a `.good` copy on read: told in
`plans/core.md`), the 5 skipped are the bridge cases (sandbox), 5/5 when run with it.
**Merge point (round 3, across the layout conversion, the main branch merged): b27dfddaf6** (rw/services on
f1f9c6375a; recorded at 11e9942240 "merge the main branch"). Crossed with P dd8480d7dc / codemod / `-s ours` CONV /
merge / codemod again. Folded in `rw/services-kanban2` (the 21 remaining verbs incl. the draft `swarm`, verified:
its differential 7 passed). The dispatcher's runtime is its own package `hermes.kanban` (layer 4, owner services,
beside cron: `boundaries.toml`), so the gateway hosts it without a layer edge; `/insights`' slash binding moved to
`hermes.cli.slash.terminal` (baseline lines removed); boundaries green, ty and ruff clean, type ratchet: services
and store under the main branch's own counts, `hermes.kanban` 0. Kanban set 80 passed + the swarm flake (a test
ordering artifact, fixed: 12/12), 0 skipped (`_refs/tmp/services/r3/move-kanban-full.txt`); setup differential on the
merged tree 35 passed, 11 xfailed, 0 failed (`setup-after-merge.txt`): the main branch's 15 are this package's
(setup saved through the config store, leaving `backups/config/config.yaml.good.<time>`; edec5480ba's writer,
not yet on the main branch, fixes them). Ledger rows (services, cli surface): 19 proven / 65 built / 97 absent
before, 64 / 23 / 94 now by the ledger's own mapping (`_refs/tmp/services/r3/scripts/proofmap.py`).
**Merge point (round 3, the real agent runs a card end to end): 7e084e9023.** The kanban tool family exists
(`hermes.tools.kanban`, `main`'s 15 schemas as data, written by services as an interface for the tools lead):
`tests/e2e/test_services_kanban_agent.py` passes: the real `hermes kanban daemon --force` starts a worker that runs
the real `hermes chat -q "work kanban task <id>" -Q` against the fake model; the model calls `kanban_show`, then
`kanban_complete`; the child is promoted in that completion and the next tick runs it the same way; the first
request carries the kanban lifecycle tools and the kanban guidance, no orchestrator-only tool. Type ratchet:
services, store, tools at or under baseline.
**Merge point (round 3, a task runs end to end through the dispatcher): 3984c3f078** (rw/services on the main branch
6794981c4c). The real `hermes kanban daemon --force` hands ready tasks to workers (`python -m
hermes.services.kanban.worker`: claim recorded, heartbeat, the assignee's agent via `$HERMES_BIN`, exits booked as
`main`), a completion promotes the child, and the crash matrix holds (`tests/e2e/test_services_kanban_daemon.py` 6
passed: dispatcher SIGKILLed while a worker runs / before the next tick / between claim and spawn / between spawn and
record, a worker SIGKILLed, a second daemon). The agent leg with the real `hermes chat` and the fake model waits on
the kanban tool family (asked in `plans/tools.md`). Also: `kanban dispatch`, `daemon`, `init`, `claim`, `heartbeat`,
`set-model`, `edit`, `promote`, `schedule` (verbs differential 86 steps + board, equal), workspaces incl. git
worktrees, `webhook subscribe`/`test` (= `main`), the full pre-update zip + sibling snapshots, diverged checkouts as
`main` (with `reset --keep`: PM-04). Services suite at 3984c3f078 (`_refs/tmp/services/r3/mp2.txt`, `HERMES_MAIN`
set): 175 passed, 16 failed, 11 xfailed, 0 skipped; the 16 are setup's (15 `test_services_setup_vs_main` cases see a
`backups/config/config.yaml.good.<time>` the kernel's config store now keeps, 1 setup e2e: the custom endpoint's key
not on the wire); not reproduced: after the model helper's merge (edec5480ba) the setup, model and setup-e2e judges
give 73 passed, 0 failed, 13 xfailed (`_refs/tmp/services/r3/setup-merged.txt`), so the 16 were that run's
(loaded host, 21 load average), not the code's.
**Merge point (round 3, the kernel's asks + `kanban show` and the read verbs): 2dbfa87a7c** (rw/services on the main
branch 6794981c4c). Kanban writes split by caller (`kanban_transaction`, `kanban_writes`, `kanban_claims`), typed
rows, a colliding id drawn again; `kanban.move` bound in the RPC (`move_card`); `show`, `diagnostics`, `stats`,
`assignees`, `log` equal to `main` on every board and task of the three real homes (91/91, 27/27) and on a generated
board that trips every diagnostics rule (48/48, `tests/differential/test_services_kanban_reads_vs_main.py`). Kanban
set at this commit 81 passed, 0 failed, 0 skipped (`_refs/tmp/services/r3/mp1.txt`: property, integration, both
differentials with `HERMES_MAIN`); the four broken variants fail on the split code. Bridge at the round's start 5/5.
**Merge point (round 2, kanban's dispatcher passes its state machine): b7ad5bc608** (rw/services with
rw/services-kanban afd9ca94d8 merged at 4b6373dc20). Writes in `hermes.store.kanban_writes` on the kernel's types
(SQL review asked in `plans/core.md`), the dispatcher's tick driven by the Hypothesis machine (two dispatchers,
three agents, one `kanban.db`, 150 examples: one open run per task, an expired claim never honoured, no cycle,
promotion exact); the four broken variants fail (`_refs/tmp/services/kanban/broken/summary-afd9ca94d8.txt`); TLC
`formal/kanban_dispatch` new design passes, `main`'s expiry and promotion fail. Type ratchet: services and store at
or under baseline at this commit (the base's own excess is in agent/cli/model/plugins).
**Merge point (round 2, setup's key-based path): 7c885ad6b6** (rw/services on rewrite/first-principles
6b35754420, with rw/services-misc's project + pause/resume and rw/services-setup's captures). A brand-new user goes
from the first `hermes` (first-run offer) through `hermes setup` (chooser, own key, provider, masked key, base URL,
model, effort, primer, shared-metrics offer) to a first reply: `tests/e2e/test_services_setup_first_reply.py` 1
passed. Setup vs `main`'s 41 captured runs (`tests/differential/test_services_setup_vs_main.py`,
`evidence/setup-r2-diff.txt`): 29 equal, 2 known (tool summary rows, REASONS), 10 xfail naming the package that
builds the step (gateway platforms, tools checklist, TTS menu, Nous sign-in, free tier). Integration through
`start`/`answer` 7 passed; SECRET-ROUTING/ENV-ROUNDTRIP and ROUTE-SWITCH-STALE properties pass (broken variant fails).
**Merge point (round 2, item 1): ccb822a29e** (rw/services on 59798bfea8): bridge 3 of 3 on the merged tree, the
desktop hand-off end to end against the real command (2 of 2, after a fix on the desktop side), the gateway restart
call. Earlier: **0d6af57164** (rw/services; first one 19992579b3; HEAD 285d98b96a adds only formatting). The bridge from a `main` install passes its
sandbox test both ways at this commit: `main`'s `hermes update` ends on this tree working, or back on `main` working
with the cause named and exit 1; an interrupted crossing is finished by the next `hermes`
(`tests/differential/test_services_update_bridge.py`, 3 passed, `HERMES_BRIDGE_SANDBOX=_refs/tmp/services/bridge`).

Lead id `services`, worktree `/home/dev/workspaces/_refs/wt2/services`, branch `rw/services`, wrapper
`/home/dev/workspaces/_refs/wt2/services.sh`. Scratch and evidence `/home/dev/workspaces/_refs/tmp/services/`.
Owns `src/hermes/services/` (budget 90k), the `handler=` lines of the table rows named below, the root-level
update bridge `hermes_cli/` (only the files `main`'s old updater runs from a new tree, see U-slices),
`tests/{property,integration,e2e,differential}/test_services_*.py`. A fresh agent resumes from this file plus
`git log rw/services`. Helpers' worktrees: `wt2/services-setup` (`rw/services-setup`), `wt2/services-backup`
(`rw/services-backup`); their slice notes are in `plans/services-setup.md` and `plans/services-backup.md`.

## Progress log (newest last)

- 2026-12-11: started at a7b009ea8b. Map taken (below). Helpers: setup+model, backup+import. Lead: update.
- 2026-12-11 (restart 2): helpers' work lost (branches empty; `plans/services-setup.md` keeps setup's restatement
  and design). Merged c0f1802b35. Order now: update + bridge from a `main` install (lead), then backup/restore
  judged on copies of the real homes, then setup/model, then kanban. Sandbox for the bridge:
  `_refs/tmp/services/bridge/` (`sbx.sh` = no network, own HOME/HERMES_HOME/store; `upstream.git` = bare main).
- 5f359f79a0 bridge (`hermes_cli/update_completion.py`, `hermes_bootstrap.py`, `hermes.services.update`); 19992579b3
  its test: success (1 run, ~35 s), failed install back on main (exit 1, cause named), interrupted crossing finished by
  the next `hermes` (and `hermes-acp`). Fixture `s1-pristine` built with network once (`sbx-net.sh`, logs
  `s1-install3.log`, `s1-complete.log`); runs offline. Next: the rewrite's own `hermes update`.
- dbc370423a, ce6cb4f555, 3028126639: the rewrite's own `hermes update` (screens from `main` in the sandbox:
  `bridge/screens/`), `--check [--json]`, metadata flags, refusals, desktop hand-off, `--gateway` exit file,
  PM-04 property test (40 examples, 7 s; broken variants fail: `_refs/tmp/services/broken/`). Integration 8
  tests (1.3 s). Sandbox: crossed to the rewrite, then the rewrite's own update moved it one commit forward and
  answered "Up to date with your fork" after. Backup helper started (`services-backup`, spec B below).
- 2ce2f3d870 merged first-principles (cron landed). f93cf3f9bd `hermes model` for the 36 API-key providers
  (`src/hermes/services/setup/`): differential vs `main` in a pty offline, 3 of 3 (OpenRouter on a new home;
  a kept key + DeepSeek + base URL on an existing file; Esc). Data dumped from `main`: `picker.json` (menu rows,
  key facts, each API-key provider's offline model menu), `config_tail.txt`. Scripts `_refs/tmp/services/setup/`
  (`drive.py`, `dump_providers.py`, `dump_models.py`). Not yet: OAuth/cloud flows (nous, openai-codex, anthropic,
  xai-oauth, qwen-oauth, minimax-oauth, kimi-coding, stepfun, bedrock, vertex, azure-foundry, ai-gateway, moa,
  custom), zai's endpoint menu, aux-config, `hermes setup`, first-run, the config-auth property tests.

- 9175bea970 merged rw/services-backup (helper's report: real homes round trip complete on all three, `main`'s own
  backup incomplete on all three and exit 1; cross imports equal both ways; 7 refusal screens = `main`; BK-1, BK-2,
  PP-13 properties with broken variants; re-checked here: integration+property 25 passed, differential 10 passed).
- e81a368df8 `kanban list`, `kanban boards list` on `hermes.store.kanban` (rw/core merged 2208364ff9): real homes
  judged against `main` (`_refs/tmp/services/homes/judge_kanban.sh`, evidence `_refs/tmp/services/evidence/
  kanban-judge.txt`): 15 of 15 equal after setting aside `main`'s own stale-update warning (3 lines, home-c) and
  the store's one-time "Upgraded kanban.db" notice (first open of an older board).
- 1088ebc1d7 ROUTE-SWITCH-STALE property; 0d6af57164 pre-update snapshot in `hermes update`. Contract check at
  0d6af57164: MATCH 494 of 497 (`db/cron__executions.db.sql`, `db/projects.db.sql` MISSING and `home/layout.txt`,
  the three `plans/core.md` D1 explains). Lines: update 886, setup 641, kanban 352, backup 1,996 (services 3,887;
  + cli handler 197, tree-root scripts 31); tests 1,612.

- Round 2 (2026-12-11): fast-forwarded to 59798bfea8 (main branch + desktop + rpc). Order: (1) bridge test on the
  merged tree, desktop e2e against the real command, gateway restart call agreed; (2) `hermes setup` + first run
  (capture `main` in a pty first, `contracts/setup/`); (3) kanban (restate, formal model, Hypothesis machine, store
  writes with the stores lead, verbs); (4) project, memory, webhook, pause/resume, update leftovers; (5) structure
  codemod when `plans/structure.md` names it.

- Round 2, after the 5-hour stop (2026-12-11 ~12:10 UTC): services tests at 3509707f36 28 passed. Merged
  rewrite/first-principles 6b35754420 (3d6c6f8bbc). Ratchet (`test_core_type_ratchet`) fails on the base for
  agent/cli/model/plugins/hermes_plugin; mine over it: `kanban/dispatcher.py` (brand_call 6, optional_bag 1),
  `store/kanban_writes.py` (bare_time 4, optional_bag 1): the kanban wip, fixed with it. Merged rw/services-misc
  up to ae975e078d (project 12 verbs: real homes 382/382 steps, 13/13 DBs; pause/resume 84/84, 14/14 files);
  its wip (memory: 163/168 steps, 6/14 files) left on that branch for later. Decision: setup stays with me (merge
  rw/services-setup, finish its draft); kanban to one helper `services-kanban` (brief `plans/services-kanban.md`).
- Merged rw/services-setup (0a962e1f69: 41 captures + the steps draft). 4b8745b86e wired `hermes setup`/`hermes
  model` to the typed steps (`setup/commands.py`, `start()` for desktop/RPC); keys typed into a `Masked` ask come
  back as `Keyed(hermes.core.secret.Secret)` and reach `.env` only as `SetKey` (revealed in `_files` alone). The
  setup judge now compares the rewrite with `main`'s captured records (no live `main` run; homes at the capture's
  path so wrapped lines agree). c46dfcd0fa first-run offer in the chat entry (cli's `chat.py`, 8 lines: told in
  plans/cli.md), byte fixes. First full pass (setup-diff-1): 14 of 41 equal; first-own-openrouter equal after fixes.
- 1cee3a2050 e2e first `hermes` to first reply (DeepSeek key + base URL at the fake provider; `-z` answers with the
  typed key on the wire). b05d009a3b integration through `start`/`answer`; 6852de99a1 Tool Availability Summary from
  this build's checks; 9f58334272 SECRET-ROUTING/ENV-ROUNDTRIP property (broken variant `r2b/broken/secret-inline.txt`).
  7c885ad6b6 kernel ids in setup, ratchet clean. **Merge point (setup key path) 7c885ad6b6.** d728ad6c70 `hermes model`
  lists plugin providers (told plugins.md). Merged kanban helper afd9ca94d8 + ratchet fixes in projects:
  **merge point (kanban state machine) b7ad5bc608.** Merged main 72e64ac817 and rw/model 393bc50dc5 (sign-in shape
  SETTLED there; not yet on main). 01b30f5b6b sign-ins through `hermes.model.sign_in` (terminal) / `SignIn` step
  (clients); 9258435985. Setup judge (`evidence/setup-r2-diff.txt`): 30 of 41 equal, 3 known (summary rows x2,
  `--portal` "complete" after a failed sign-in: REASONS), 8 xfail (gateway platforms x3, tools x2, TTS, free tier x2).
  Next: custom endpoint in `hermes model`, cloud-account providers, memory (misc's wip), kanban verbs from the helper.
- a29dd0185b custom endpoint, 9b35e3b026 its e2e to a first reply; 9cc7978df6 Kimi, 4bea4d9822 StepFun (5 new
  captures, all equal). Merged rw/services-misc's memory wip (8037f575f8) and finished it (92fef5eff1..4873fec802):
  real homes 163/168 steps (the 5: a provider plugin this build does not load, REASONS row 77), 14/14 files
  (`evidence/memory-r2.txt`). b12b4bad38 `gateway restart --detach` (gateway lead's note). ad5bf44b7a `webhook
  remove` (= main by hand: words, bytes, mode). Merged rw/services-kanban e97bff55a4 (5e331a82f1: 17 verbs, judge
  120/122 vs main, the 2 intended; property + 4 broken variants at e97bff55a4); 798e16f9a8 bind-board -> board.json
  via kanban's writer (= main). b4c010855b ratchet clean for services and store. Setup judge at the end: 35 of 46
  equal, 3 known, 8 xfail (`evidence/setup-r2-diff.txt`); services suite (integration, property, e2e, model and
  kanban differentials) all pass (`_refs/tmp/services/r2b/suite-3.txt`). Lines: services 8,708 (setup 3,348, kanban
  1,694, update 913, backup 1,996, projects 385, memory 246, estop 58, webhooks 52) + store kanban writes 1,292;
  tests 3,815. Map: 312 of 452 rows `handler=None` (353 at a7b009ea8b), 41 of 73 top-level commands with none (54).

## Interface table (what other leads code against)

| Name | One line |
|---|---|
| `hermes.services.update.update(run: Run, say) -> int` | one `hermes update` of a git checkout: lock, target, forward-only move, the new tree's `pm install`, verify, rollback, receipt; 0 / 1 (failure or partial) / 2 (`EXIT_HELD`) |
| `hermes.services.update.Run` | what the command line resolved: tree, home, root, channel, branch, origin, official, keep_stash, restart_gateway, python, environ, label(), argv |
| `hermes.services.update.check(tree, channel, branch, current, say, *, as_json) -> int` | `--check`; `--json` prints `{"available","current","latest"}` (desktop) |
| `hermes.services.update.hand_off(run, pid, relaunch, relaunch_args, say) -> int` | `--desktop-handoff --desktop-pid P --relaunch EXE --relaunch-arg A`: wait for P, update, start EXE |
| `hermes.services.update.Tree(root)` | a checkout: `git()`, `install(python, environ, say)` (the tree's own pm), `answers(environ)`, `launcher` |
| `hermes.services.update.bridge_main(argv)` / `handover_main(root)` | entered only from the tree-root `hermes_cli/update_completion.py` and `hermes_bootstrap.py` (contracts with `main` installs) |
| `hermes.cli.commands.update:main` | the `update` row's handler (command-line side: install facts, metadata flags, refusals) |
| `hermes.services.update.backups.save(root, home, mode, keep, say) -> Saved` | the pre-update backup (`Mode.OFF/QUICK/FULL`: snapshots of every profile, a zip of the root) |
| `hermes.services.kanban.host.serve(home, environ, stop, wake) -> bool` | the dispatcher loop (cron's shape); False when another dispatcher holds the root |
| `hermes.services.kanban.host.one_pass(root, home, environ, plan, *, lock, pause, ...) -> Pass` | one tick per board (`kanban dispatch`) |
| `python -m hermes.services.kanban.worker` | the claim holder: records itself, runs the assignee's agent (`$HERMES_BIN`), heartbeats, books its exit |
| `hermes.gateway.kanban_host.host(runtime, environ, tree)` | the gateway's task that runs `serve` (written for the gateway lead) |
| `hermes.store.kanban_writes.BoardWriter` / `kanban_claims.ClaimWriter` | a person's writes (incl. `move_card` for `kanban.move`) / the claim's lifecycle |
| `hermes.store.kanban_details` | neighbours, linked ids, latest summary, worker fingerprint, stored order (`show`, `diagnostics`) |
| `hermes.tools.kanban.handler` | the kanban tools on the store (written for the tools lead) |

## The map: every command path that answers "not in this build"

How taken: every one of the 452 rows of `src/hermes/cli/table/` run once (no args, then `x` per missing
positional) on a prepared home (`config.yaml` with an OpenRouter model, `.env` with a key; HOME and XDG dirs
sandboxed), 8 service verbs of `gateway` skipped. Script `_refs/tmp/services/map/run.py`, raw results
`_refs/tmp/services/map/results.json`. At a7b009ea8b: **54 of 73 top-level commands have no handler at all**
(the brief's 58 less `auth`, `login`, `logout`, `plugins`, merged today); 343 of 444 rows run answer
"not in this build" (exit 69); 353 of 452 rows have `handler=None`. Inside built commands: `gateway`
(service-status, setup, migrate-legacy, migrate, enroll), `auth upgrade`, `config migrate` (when a step is due),
`plugins pack *` (says "not part of this build"), 22 `skills` hub verbs, `tools list|enable|disable|post-setup`,
15 `sessions` maintenance verbs, 5 `profile` distribution verbs.

Size in `main` = lines of `hermes_cli/` modules by name prefix plus the package it delegates to (rough; parser
modules excluded). Owner: a lead named in a plan, else the package the work lives in by FRESH's table; **"services"
means unclaimed and therefore mine** (brief: "what has no owner is yours"); "services (→X)" means mine until lead X
claims it, because the work is mostly inside X's package. Status at a7b009ea8b: every row below is NOT BUILT.

| Command | What it is for (user side) | main size | Stores (in `HERMES_HOME` unless said) | Owner | Status |
|---|---|---:|---|---|---|
| `setup` | first-run wizard: provider, key/sign-in, model, terminal, tools, platforms, TTS | 2.9k (+ model flows 3.1k) | `config.yaml`, `.env`, `auth.json` | services (lead) | BUILT r2 (7c885ad6b6..): typed steps for terminal/desktop/RPC; 30 of 41 captured runs equal; gateway/tools/TTS sections and the free tier name their command |
| `model` | pick provider and default model, sign in if needed | 11k picker/flows/switch (shared with `/model`) | `config.yaml` `model.*`, `.env`, `auth.json` | services (lead) | PARTIAL r2: API-key (36), sign-ins through `hermes.model.sign_in` (6), custom endpoint, Kimi, StepFun, plugin providers; not yet bedrock, vertex, azure-foundry, ai-gateway, moa, zai's endpoint menu, aux-config |
| `update` | update the install in place (git, channels, deps, gateway restart, receipts); `--check`, `--plan` | 24.5k | checkout, `logs/update_receipts/`, `.hermes-update-in-progress`, `update.installs.*` | services (lead) | BUILT 5f359f79a0..3028126639 (+ bridge from `main`) |
| `backup` | zip of the home, or quick snapshot (`-q`) | 4.7k | `*.zip` anywhere, `state-snapshots/<id>/` | services (helper `services-backup`) | BUILT 9175bea970 (plan `services-backup.md`) |
| `import` | restore a backup zip onto a home | (in backup) | whole home | services (helper `services-backup`) | BUILT 9175bea970 (aliases, gateway start after import: not yet) |
| `uninstall` | remove code, Desktop, data (`--full/--gui/--data`) | 1.4k | everything | services (→pm) | after update |
| `kanban` (51 verbs) | multi-profile task board, dispatcher running tasks through the agent | 17k | `kanban.db`, `kanban/boards/<slug>/`, `kanban/current` (root-shared) | services; store by core (merged 2208364ff9) | PARTIAL: store writes + dispatcher (state machine, b7ad5bc608); verbs on helper branch `rw/services-kanban` (see plans/services-kanban.md) |
| `project` (12) | named multi-folder workspaces, bound to boards | 0.8k | `projects.db` (per profile) | services; store by core (merged) | BUILT 5db249be00 (12 verbs; real homes 382/382 steps, 13/13 DBs) |
| `memory` (5) | choose/setup an external memory provider plugin | 1.7k | `config.yaml` `memory.*`, plugin data | services (brief) | BUILT r2 (status, setup, off, reset; real homes 163/168 steps: the 5 are a provider plugin this build does not load, REASONS) |
| `insights` | usage analytics over past sessions | 0.6k (`agent/insights.py`) | reads `state.db` | services (brief) | todo |
| `webhook` (5) | dynamic webhook subscriptions for the gateway's webhook platform | 0.5k | `webhook_subscriptions.json` (0600) | services (brief) | PARTIAL: `list` (compat 006b272227); subscribe/remove/test todo |
| `pause`, `resume` | emergency stop of cron/kanban dispatch and new gateway turns | 0.1k (`agent/estop.py`) | `<root>/ESTOP` sentinel | services (readers: cron, gateway, kanban) | BUILT ae975e078d (84/84 steps; reader `hermes.core.estop`) |
| `debug` (share, delete) | upload a redacted debug report; delete an upload | 1.3k | `pastes/pending.json` | services | todo |
| `security audit` | OSV.dev audit of installed packages | 0.8k | none | services | todo (network) |
| `worktree` (list, prune, restore) | audit/reclaim agent git worktrees | 3.4k | `refs/hermes/archive/*`, `worktrees.*` | services (→agent: `-w` sessions) | todo |
| `migrate` (xai, relay, openclaw, claude-code, codex, cursor, grok-bot, openbot) | import from other agents; retired-model and setting migrations | 1.1k | home | services | todo |
| `secrets` (bitwarden, onepassword: 14) | external secret sources feeding `.env` | 1.0k | `config.yaml` `secrets.*`, `.env` | services | todo |
| `vault` (6) | encrypted autofill vault | 0.3k | vault file, keychain | services (→tools: browser vault tool) | todo |
| `egress` (9) | iron-proxy credential-injection firewall | 0.7k (`proxy_cli`) | `egress/`, `config.yaml` | services (→gateway/tools) | todo |
| `console` | safe Hermes command console | 0.9k | none | services | todo |
| `cloud` (list, transfer) | move an agent to Hermes Cloud | 2.3k (`cloud_agents/`) | remote | services | todo (network) |
| `journey` (list, delete, edit) | learning timeline | 0.4k | state | services (→agent) | todo |
| `pets` (8) | petdex pets in the TUI | 0.4k | `pets/` | services (→tui) | todo |
| `verify` | detect a project's run recipe and smoke-test it | 0.2k | none | services (→tools) | todo |
| `monitoring` (status) | monitoring export status | <0.1k (+`agent/monitoring`) | `config.yaml` | services (→gateway) | todo |
| `prompt-size` | prompt + tool-schema byte breakdown | 0.3k | none | services (→agent: `PromptSnapshot`) | todo |
| `moa` (3) | Mixture-of-Agents slots | 0.6k | `config.yaml` `moa.*` | services (→model) | todo |
| `fallback` (5) | fallback provider chain (shares the model picker) | 0.9k | `config.yaml` `fallback_providers` | services (→model; after `model`) | todo |
| `portal` (5) | Nous Portal login, model pick, tool gateway | 2.7k | `auth.json`, `config.yaml` | services (→model) | todo |
| `proxy` (3) | local OpenAI-compatible proxy to OAuth providers | 0.7k | none | services (→model) | todo |
| `usage` | account rate-limit windows | 0.1k (+agent) | cache | services (→model) | todo |
| `codex-runtime` (migrate) | optional codex app-server runtime | 0.8k | `~/.codex` | services (→model/tools) | todo |
| `auth upgrade` | anonymous Nous identity to account | (anon_auth) | `auth.json` | model (plans/model.md M10 "not built") | model |
| `cron` (14) | scheduled jobs | 1.1k cli + `cron/` | `cron/` | cron lead (running) | cron |
| `gateway` service-status, setup, migrate-legacy, migrate, enroll | service JSON status, platform setup, topology migrations | in 34k | gateway files | gateway lead | gateway |
| `whatsapp`, `whatsapp-cloud` | pair/configure WhatsApp | 0.3k | `.env`, `whatsapp/` | gateway/platforms leads (adapters done) | gateway |
| `slack manifest` | print a Slack app manifest | 0.2k | none | gateway/platforms | gateway |
| `send` | one-off message to a platform from scripts | 0.6k | none | gateway | gateway |
| `peer` (7) | peer gateways, bot-to-bot DMs | 1.0k | peers file | gateway | gateway |
| `pairing` | (built) | | | cli | built |
| `lsp` (6) | language servers | `agent/lsp/` | `lsp/` | tools | tools |
| `mcp` (10) | MCP servers | 3.4k | `config.yaml` `mcp_servers`, tokens | tools | tools |
| `computer-use` (11) | cua-driver backend | 0.3k + tools | installs | tools | tools |
| `browser` (2) | close a locked profile, export sign-ins | 1.5k | none | tools | tools |
| `hooks` (4) | shell-script hooks | 0.4k | `config.yaml` `hooks`, allowlist | tools (approval/hook surface) | tools |
| `approvals` (2) | mine approval history, test rules | 0.7k | `config.yaml` allowlist | tools (plans/tools.md names `hermes approvals test`) | tools |
| `bundles` (5), `curator` (19), `skills` hub verbs (22) | skill bundles, curator, hub installs | 0.2k + 0.8k + hub | `skills/` | tools (`hermes.tools.skills`) | tools |
| `checkpoints` (5) | filesystem checkpoints | 0.2k | `checkpoints/` | agent | agent |
| `connectors` (4) | hosted app connectors | 0.3k | tokens | tools | tools |
| `tools list|enable|disable|post-setup` | toolset table | | `config.yaml` `platform_toolsets` | cli (waits on rw/tools) | cli |
| `sessions` 15 maintenance verbs | prune, archive, repair, browse, import… | 6.5k | `state.db` | cli | cli |
| `profile` install/update/info/identity verbs | profile distributions | | `profiles/` | cli | cli |
| `config migrate` (steps due) | run config migrations | | `config.yaml` | cli + core | cli |
| `plugins pack` | plugin packs | 0.6k | `plugins/` | plugins (declined in REASONS.md) | intended |
| `dashboard`, `serve`, `webapp` | web dashboard/backends | 3.7k + 0.5k + 3.7k + routers 24k | web config, auth logs | web dashboard lead (not started); `serve` → rpc/desktop-main | dashboard |
| `desktop` | build/launch the desktop app | 1.6k | `apps/desktop` build | desktop-main | desktop |
| `clipboard image` | clipboard image to file | 0.4k | none | cli | cli |

## Slices

(sections below are written before their code: restatement, references read, design, judge, budget)

### U. `hermes update` and the bridge from a `main` install (lead)

**Restatement.** A user's install is a git checkout (`$HERMES_HOME/hermes-agent`) plus pm's store and a venv
generation; `~/.local/bin/hermes` execs `<checkout>/.hermes/bin/hermes`. `hermes update` moves the checkout to the
channel's target commit and makes the new code runnable (pm install: tools, venv, launcher), then restarts what
runs the old code. Inputs: the checkout, origin, the channel (`update.installs.<id>.channel`, `--channel`), the
home. Outputs: the moved checkout, a selected venv generation, a receipt in `logs/update_receipts/`, the screen,
the exit code. State: one update at a time (a lock, plus `main`'s marker `<root>/.hermes-update-in-progress` that
the desktop reads). It must never leave the user without a working `hermes`: every run ends on the new code
working or on the old code working, with a message saying which and why. Hard part: the first crossing. A `main`
user's `hermes update` is `main`'s code: it fetches, fast-forwards the checkout to the rewrite, then runs
`<new tree>/hermes_cli/update_completion.py REQ RES` with the store Python (`-I -S`, stdlib only, cwd = root,
the checkout lock fd inherited) and trusts its RES (schema 1, `update_id`, `exit_code` = process exit, a receipt
with `finished_at` and `outcome` success iff 0). Measured at 6a4e2eb9ea with no bridge (`_refs/tmp/services/
bridge/run0-nobridge.log`): main exits 0 with a warning and every later `hermes` dies with
`ModuleNotFoundError: hermes_bootstrap`: the user is stranded. The request (`stub-dump/request.json`): `source`,
`home`, `assume_yes`, `gateway_mode`, `no_gateway_restart`, `pre_update_version`, `snapshot_id`,
`plan.expected_sha` (= the pre-update commit), `expected_sha` (= the target), `receipt` (main's running receipt).

**References.** uv `crates/uv/src/commands/self_update.rs`: the updater runs the *target version's own
installer* rather than replacing itself with its own code; an install receipt says how it was installed and the
update refuses, with a clear message naming the right tool, when the running binary is not the receipted one.
Taken: the new tree installs itself (`python -m pm install` from the new checkout, the same step the installer
runs), and package installs (Nix, Docker, apt, desktop bundles) get the one-line "use X" refusal from
`hermes.cli.install.update_command`. Electron `docs/api/auto-updater.md` (Squirrel): the update is a small
lifecycle (checking, available / not-available, downloaded, error) and the old version keeps running until the
new one is switched in whole. Taken: an explicit phase enum with one terminal outcome, and "switch in whole"
(pm's generations + launcher) with the old generation kept until gc, so rollback is moving the checkout back.
Rejected from `main`: in-place mutation under running processes and its 17-module fleet/pause/recovery machinery
(survey §6 items 3, 6, 11): a generation is never mutated, so the old code keeps running until restarted.

**Design.**
- Bridge (`hermes.services.update.bridge`, entered from the tree-root script `hermes_cli/update_completion.py`
  that `main` runs by path; stdlib only): save `main`'s pm records (store `facts.json`, the install dir's
  pointer files, `<root>/.hermes/bin/`) to `<home>/cache/update-bridge/<update_id>/`; run the new tree's
  `pm install` (store Python, `PYTHONPATH=<root>/src`); check the new launcher answers `--version`; success:
  receipt `success`, exit 0. Any failure: `git reset --hard <plan.expected_sha>`, restore the saved records and
  launchers, check `main`'s launcher answers, print why and that the install is back on `main`, receipt
  `failure`, exit 1. `pm gc` alone removes `main`'s venv later, so it is still there to go back to.
- Safety net: a tree-root `hermes_bootstrap.py`. If `main`'s launcher is still in place when `hermes` next runs
  (a completion that crashed or was killed), `main`'s launcher imports it from the new tree: it runs the same
  install and execs the new launcher with the same arguments.
- The rewrite's own `hermes update` (git installs): lock, `--check` (and `--check --json` for the desktop),
  target per channel, refuse a dirty tracked tree with a message (stash later if needed), fetch + move,
  `pm install` from the new tree, verify, rollback on failure, receipt; package installs print their command.

**Judge.** `tests/e2e/test_services_update_bridge.py`: a real `main` install (fixture built once with network,
`_refs/tmp/services/bridge/s1-pristine`, path in `HERMES_BRIDGE_FIXTURE`, skipped without it) updates from a
local bare repository to a commit of this tree, offline (no network namespace), twice: the target installs
(ends on the rewrite: `hermes --version` names the new commit, the home's files unchanged) and the target's
install fails (ends on `main`: `hermes --version` names `main`, a clear message, exit 1).

- compat (2026-12-11, rw/compat): built `webhook list` (006b272227) and `memory status` for built-in memory
  (39180073b4) from the real-home battery; `insights` stays yours (needs `state.db` v34 opening, core). On one real
  home `main` prints on stderr for every command "A previous `hermes update` pulled new code but did not restart
  running gateways" (`hermes_cli/update_cmd_fleet.py` `_warn_pending_fleet_restart_on_startup`, from the update
  receipt and the fleet-restart obligation); the rewrite prints nothing. Yours with update.

### B. `hermes backup` and `hermes import` (helper `services-backup`, started after the merge point)

Spec handed to the helper (it writes its restatement, references and design in `plans/services-backup.md`).
Owns `src/hermes/services/backup/**`, the `handler=` of the rows in `src/hermes/cli/table/{backup,import_}.py`,
`tests/**/test_services_backup_*.py`. Budget 2.5k lines (`main` 4.7k). All flags of both commands as `main`
has them (`-o -q -l -k --routines-paused`; `zipfile --force --keep-host --messaging-off --routines-paused`).
Judges, in order:
1. Real homes (`_refs/hermes-homes/{home-a,home-b,home-c}`, read-only, private: `cp -a` to
   `_refs/tmp/services-backup/homes/` first; nothing from them enters the repo, a test, a commit or a plan
   except counts, command names and config key names). For each: `hermes backup` -> zip; `hermes import` into an
   empty home -> the same set of files with the same bytes, except a written exclusion rule (what and why; SQLite
   files compared by their logical content when `-wal` files are folded in). `main`'s own archive of the same copy
   (`b.sh hermes backup`) imports with the rewrite and gives the same result; the rewrite's archive imports with
   `main`.
2. `-q` snapshots: the same files and place (`state-snapshots/<id>/`) as `main`; `hermes import` restores a
   snapshot as `main` does (if it does).
3. A restored `state.db` at schema 34 opens with the rewrite (the stores lead's migrations run on it).
4. Screens and exit codes equal to `main` for the same inputs (success, missing zip, non-zip, conflicts with and
   without `--force`); property tests for the backup bug classes in `notes/bugclasses/` (shown failing on a
   broken variant, evidence under `_refs/tmp/services-backup/broken/`).

## From desktop-main (round 3, 2026-12-11): the update contract the desktop app builds against

Agreed shapes (desktop side built and tested at rw/desktop-main `d11faedc6b`, against stand-ins; the
desktop's plan `plans/desktop-main.md` "Interfaces I need from the `hermes update` owner" says the same):
- `hermes update --check --json`: one last line `{"available": bool, "current": str, "latest": str|null}`,
  exit 0 when it could check. The desktop treats a nonzero exit or another shape as "check failed".
- `hermes update --desktop-handoff --desktop-pid P --relaunch EXE [--relaunch-arg A]...`: started detached by
  the app with stdout and stderr appended to `<root home>/logs/desktop-update-handoff.log` (the failure
  dialog's "Open log" reveals that file); you wait for P, update, start EXE (your `_handoff.py` does).
- The marker `<root home>/.hermes-update-in-progress` while an update runs: line 1 the pid, line 3
  `ct:<seconds>`. `main` writes the owner's *creation time* there (`hermes_cli/update_lock.py`); yours writes
  `time.time()` at the moment of writing. The desktop accepts both (owner alive iff the pid runs and that
  process was created no later than `ct` + 2 s), so nothing has to change; if you switch to the creation time,
  keep it no later than the write. Without `ct`, a marker older than 20 minutes is stale. The desktop never
  deletes or writes it.
- The receipt the desktop reports after a hand-off: the newest `logs/update_receipts/update_*.json` whose
  `argv` contains `--desktop-handoff` and whose `started_at` (ISO, `+00:00`) is no earlier than the hand-off;
  `outcome` `success` | `failure` | `running`; on failure the last step with `ok: false` gives the `detail`
  shown as "Details: ...". The desktop reads the *root* home's `logs/` (it does not know the active profile
  when it starts): if the receipt for a non-default profile goes to that profile's home, say so here and
  the desktop will read there too.

## Interfaces I added for others

- `src/hermes/cli/commands/update.py` (cli package): the `update` row's handler; command-line side only (install
  facts from `hermes.cli.install`, metadata flags, refusals, the pre-update snapshot closure).
- Tree-root `hermes_cli/update_completion.py` and `hermes_bootstrap.py`: contracts with every `main` install in the
  field (`main`'s updater runs the first by path; `main`'s launcher imports the second). Never move or delete them.
- `.gitignore`: `/install-stamp.json`, `/ui-tui/`, `/hermes_cli/web_dist/` (`main`'s build products left untracked
  in a crossed checkout, so the rewrite's own update sees a clean tree).
- Hidden `hermes update` flags `--json`, `--desktop-handoff`, `--desktop-pid`, `--relaunch`, `--relaunch-arg` for
  `plans/desktop-main.md` (help unchanged; completion lists them: REASONS row).

## For other leads

- overall lead: merge point 0d6af57164. Before merging the rewrite to `main` for real users, the bridge test must
  pass at the merged commit (`HERMES_BRIDGE_SANDBOX=_refs/tmp/services/bridge pytest tests/differential/
  test_services_update_bridge.py`; fixture rebuild steps in that file's docstring).
- model lead: `AuthStore.transact` writes `version` after `providers` and ends with a newline; `main`'s new
  `auth.json` has `version` first and no newline (same data). OAuth/cloud model flows (`hermes model` for nous,
  openai-codex, anthropic, xai-oauth, qwen-oauth, minimax-oauth, kimi-coding, stepfun, bedrock, vertex, azure,
  ai-gateway) need your sign-in flows as functions `hermes.services.setup` can call.
- stores lead: `hermes kanban list` in `main` first promotes todo tasks whose parents are done (`recompute_ready`);
  the rewrite's list is read-only until the store has that write. The first open of an older board logs
  "Upgraded kanban.db (N steps); ..." to stderr where `main` is silent: give it a REASONS row if intended.
- gateway lead: after the crossing, a gateway `main` started keeps running `main`'s code until restarted (the bridge
  says so); the rewrite's `hermes update` runs `hermes gateway restart` when `gateway_state.json` says running
  (not exercised with a live gateway here). Export `start_if_installed` (backup helper's ask).
- cli lead: move `write_wrapper`, `alias_collision`, `wrapper_dir_on_path`, `SUBCOMMANDS` below `hermes.cli` so
  `hermes import` can restore profile aliases (backup helper's ask).
- cron lead: export `runnable`, `terminal`, `recoverable_error` from `hermes.cron` (backup imports `hermes.cron.jobs`).
- desktop-main: `hermes update --check --json` and `--desktop-handoff --desktop-pid P --relaunch EXE` exist (tested
  with a stand-in app process).

## From services-misc (2026-12-11)

- Kanban dispatcher: before each spawn tick call `Gate(Estop.of(home), "kanban", log).held()`
  (`hermes.core.estop`, rw/services-misc ae975e078d) and spawn nothing while it is True (`main`:
  `gateway/kanban_watchers_common.py` `_kanban_dispatch_allowed`).
- `hermes project bind-board P BOARD`: `main` also sets the bound board's `board.json` `default_workdir` to the
  project's primary folder when the board exists (best effort). That is a kanban write and is yours: the project
  command stores the slug only (`hermes.services.projects.verbs`, `BindBoard`); call your board-metadata writer there
  once it exists. `main`'s `kanban_db_project_link.py` (a child task recovering its parent's project from the shared
  board) is dispatcher work, also yours.
- `src/hermes/services/__init__.py` docstring: add `projects`, `memory`, `webhooks`, `estop` (left to you to avoid a
  conflict); `kanban`'s line says it holds `hermes project`, which now lives in `projects`.

## Not done (next round, in this order)

`hermes setup` (main's first screen is a five-way "How do you want to power Hermes?" chooser, then sections) and
first-run onboarding; the OAuth/cloud `hermes model` flows, zai's endpoint menu, aux-config; the other 49 kanban
verbs (writers need store writes: create, claim with the formal one-claimant rule, comment, complete, block, the
dispatcher) and `project`; `memory`, `insights`, `webhook`, `pause`/`resume` and the rest of the map's
services-owned rows; `hermes update`: full pre-update zip, snapshots of sibling profiles, stable/canary through
`main`'s release archive (tags are used), diverged branches are refused rather than merged.
Not checkable on this host: macOS/Windows installers and service managers, real release channels and GitHub, a
live gateway restart across the crossing.

## Round 2 slices (2026-12-11)

### R2.1 Bridge on the merged tree, the desktop's side, the gateway restart

- Bridge test at 59798bfea8 (fast-forward of rw/services onto the main branch + desktop + rpc): 3 passed
  (`_refs/tmp/services/evidence/bridge-r2.txt`).
- Desktop end to end against the real command: `test_desktop_update_through_the_real_command` (bridge file): a
  `main` install crosses, a newer commit appears, the desktop's own `parseCheck` and `handoffOutcome` (run by bun
  from `apps/desktop/main/`) read our `--check --json` and the hand-off receipt; parametrized on a target that
  installs and one that breaks (failure detail names the cause). Found: the desktop passed `--relaunch-arg A` as two
  tokens, and argparse refuses a value that starts with `-` (the app's own `--profile`): `hermes update: error:
  argument --relaunch-arg: expected one argument`, so every hand-off from a profile-launched app failed before
  updating. Fixed on the desktop side (`apps/desktop/main/update-handoff.ts`: `--relaunch-arg=<a>`, one token; its
  integration test updated). Told in `plans/desktop-main.md`.
- 025213993a: the desktop fix and the two end-to-end cases (both pass, ~6 min; `evidence/desktop-e2e-r2.txt`).
  Second finding, left as is: `--check --json` says `available: true` on a checkout with local commits, and the
  hand-off then refuses ("Your checkout has commits that origin/main does not"); the failure dialog shows that
  line, so the user learns why. `main` merges there instead (this tree refuses: REASONS row from round 1).
- **Gateway restart after the crossing** (ccb822a29e; call written in `plans/gateway.md` "From services ... round
  2"): after the new tree installs and answers, the bridge and the rewrite's own update run `<root>/.hermes/bin/
  hermes gateway restart` with `HERMES_HOME=<home>` (stdin closed, 300 s) when `gateway_state.json` says running
  with a live pid; not for `gateway_mode` (chat `/update`: `main`'s gateway restarts itself) or
  `no_gateway_restart`. Exit 0 = restarted (`✓ Gateway restarted on the new version`); else `⚠ ... run hermes
  gateway restart`, the update still succeeds. The gateway lead's `restart` must stop a gateway `main` started
  (its records, its unit). Integration test with a stand-in launcher and a live pid. Gateway lead: not yet
  confirmed.

### R2.3 Kanban: restatement (before code)

**What it is.** A small workflow engine over one SQLite file per board, shared by every profile of a root and by
the agents those profiles run. People (CLI, desktop, TUI, chat) and agents (through the kanban tools) create
tasks, link them into a dependency graph, comment, block, complete. A dispatcher (in the gateway, or `kanban
dispatch` / `daemon`) periodically sweeps stale claims, promotes tasks whose parents finished, and hands each
`ready` task with an assignee to a worker process running that profile's agent on the task, holding a claim (a
lease with an expiry the worker renews by heartbeat). The worker ends its run by completing, blocking or
requesting review; a crash, timeout or expired claim ends it for it and counts against a failure breaker.
**States** (`tasks.status`): triage, todo, scheduled, ready, running, blocked, review, done, archived. **Inputs**:
verbs from people and agents, the clock, worker process liveness. **Outputs**: rows in `tasks`, `task_runs` (one
per claim), `task_events` (the audit log every UI renders), `task_links`, `task_comments`; worker processes.
**It must never**: run a task twice at once (two open runs, or two workers); honour a claim after it expired and
was given up (a late heartbeat, completion or block from the old holder is refused); make a task `ready` while a
parent is not done; accept a dependency cycle; lose a promotion (a parent finishing promotes exactly the children
whose parents are now all done, and nothing else); let a caller's limit argument release a breaker trip (KB-2).
**Hard**: several writers in several processes on one file (two dispatchers, many workers, the CLI); time (claims
expire while a slow model thinks: `main` #23025 extends a live local worker rather than reclaiming it); 98
scattered status writes in `main` (survey §4 item 7) that this design must make one table.

**Who moves a task** (actors): the *operator* (a person: manual moves per `main`'s matrix in
`kanban_workflow.py`, unblock, reclaim, archive, assign, complete with `--force`); the *dispatcher* (claim, expire,
extend a live worker's claim, record crash/timeout/spawn failure); the *worker* holding the claim (heartbeat,
complete, block, request review; every write fenced by its run id and lock); the *kernel* (landing: after any
write that can change a parent's state, children are promoted or demoted in the same transaction).

**What a claim is.** The claim CAS `ready -> running` opens one `task_runs` row (`status running`, `claim_lock`
= the claimer's token, `claim_expires` = now + TTL) and points `tasks.current_run_id` at it. The claim is the pair
(run id, lock). It is valid while the run is open and `now < claim_expires`. The holder extends it by heartbeat;
the dispatcher extends it for a worker it sees alive on this host before it expires (`main`'s intent, #23025),
so expiry only happens to a dead or silent holder. Once expired, the next sweep ends the run (`reclaimed`),
books a failure, and lands the task (`ready`/`review`/`todo`); every later write carrying that claim is refused.

**What the dispatcher promises.** One tick under the board's non-blocking dispatch lock (a second dispatcher on
the same board skips the tick): sweep (expire, crash, timeout), promote, then claim within caps
(`max_in_progress`, per-profile cap, `dispatch_profiles`) and spawn; a claim it made whose spawn failed is
released in the same tick. Even without the lock (a CLI `kanban claim`, a second host), the claim CAS alone keeps
"one open run per task".

**References read.** apscheduler v4 (`src/apscheduler/datastores/sqlalchemy.py` `acquire_jobs`,
`extend_acquired_job_leases`, `reap_abandoned_jobs`, `_enums.py` `JobOutcome`): a job is acquired with
`acquired_by`/`acquired_until` in one UPDATE whose WHERE takes only unleased or expired rows; the *process holding
the lease* extends it for all its live jobs on a timer; a lease whose holder died is reaped with an explicit
`abandoned` outcome. Taken: lease = (holder, until) on the run row, renewal by the live holder's host before
expiry, an explicit terminal outcome enum for a run. Rejected: deleting the job row on release (`main`'s history
of runs is user-visible: `kanban runs`). The rewrite's own `hermes.store.cron` (`ExecutionLedger.claim/beat/
finish/abandon`) and `formal/cron_occurrence` (Lease rule in `formal/INVARIANTS.md`: every write after acquire is
conditional on the token): taken as the in-tree pattern, so cron and kanban claims read the same. Hypothesis
`hypothesis/stateful.py` (`RuleBasedStateMachine`, `Bundle`, `@precondition`, `@invariant`): the property test's
shape (actors as rules, invariants checked after every step).

**Design.**
- `hermes.store` (stores lead's package; operations agreed in `plans/core.md`, SQL reviewed by that lead): a pure
  module `kanban_workflow.py` (the state machine as data: `Actor`, `Move` enum, `TRANSITIONS: Mapping[Move,
  Rule(actor, sources, landing)]`, `MANUAL` = `main`'s matrix; landing as a `match` with `assert_never`) and
  `kanban_writes.py` (`BoardWriter`: each verb one `BEGIN IMMEDIATE` transaction; status changes only through
  `_move(conn, task, move, ...)`, a CAS on (id, source status[, run id, lock]); landing and promotion inside the
  same transaction; cycle check inside the link transaction; claim validity `run open AND now < claim_expires`).
- `hermes.services.kanban`: verbs and their screens (`main`'s text), the dispatcher (`dispatcher.py`: tick,
  caps, spawn through a `Spawner` passed in), worker liveness (pid + start time), board selection.
- Formal model `formal/kanban_dispatch/` (two dispatchers, three agents, a clock): `OneOpenRunPerTask`,
  `ExpiredClaimNeverHonoured`, `NoCycle`, `ReadyOnlyWhenParentsDone`, `PromotionExact`; TLC on the new design, and
  the old design's counterexample where one exists.
- Hypothesis machine `tests/property/test_services_kanban_dispatch.py`: two dispatchers and three agents on one real
  `kanban.db` (separate connections), a fake clock and process table; the same invariants after every step;
  broken variants (claim without the CAS, honour an expired claim, skip the cycle check, promote without the
  parent check) shown failing.

## From the overall lead (2026-12-11): the web dashboard is out of scope
The operator: "its being deprecated so leave it out." Do not build routes, pages, verbs or a plugin page surface for
the web dashboard, and do not list it as missing. What exists only for it (readiness tables, `surface = "dashboard"`)
is removed in your next round. `hermes dashboard` stays a command that says the dashboard is not part of this build.

## From compat (round 2, 2026-12-11)

- `hermes kanban stats` is built on `rw/compat` (5f7099d496: `services/kanban/_read.py` `board_stats`/`stats`,
  `stats_command`, the table's handler; identical to `main` on the four real-home boards). If R2.3 builds the same
  verb, keep one: yours wins at merge, mine is only the read.
- `hermes insights` is being built by compat's helper `compat-e` (branch `rw/compat-e`), since no services slice
  this round names it and its data (`state.db`) now opens. Say so here if you already started it.

## From model (round 3, 2026-12-11)
- `auth.json` bytes: `version` in place (first in a new store), no final newline, key order kept (rw/model 33acf3bb5c).
- Sign-in flows as functions for `hermes model`/`hermes setup`: `hermes.model.credentials.signin.sign_in(provider,
  store, sources, console, options)` (terminal: prints `main`'s lines, stores as `main`) and `begin(...) -> Attempt`
  (UI-free). Providers: nous, openai-codex, anthropic, xai-oauth, qwen-oauth, minimax-oauth, openrouter (copilot on the
  way). Plan `plans/model.md` R3.3. Not built: the cloud-account flows (bedrock, vertex, azure, ai-gateway) as
  sign-ins; kimi-coding and stepfun are API-key flows.

## From gateway (run 4, 2026-12-11): start and restart the gateway
- `start_if_installed` for `hermes import`: `from hermes.gateway import start_if_installed`; print `.lines`. Rules in
  plans/cli.md "From gateway (run 4)" (`main`'s `ensure_gateway_service(context="import")`).
- After the crossing, a gateway `main` started is found by `main`'s own `flock` on `gateway.lock`; the rewrite's
  `hermes gateway status` shows it, `gateway run` refuses to run beside it, and `hermes gateway restart --detach`
  replaces it with this tree's (tests: `tests/differential/test_gateway_takeover_from_main.py` on `main`'s real gateway;
  `tests/differential/test_gateway_update_crossing.py` in your sandbox: `main`'s gateway live, `hermes update -y`, then
  restart). Your `_run._restart_gateway` runs `gateway restart` (foreground without a service: blocks until its 300 s
  timeout kills it): run `gateway restart --detach` instead, and the bridge's `_finish` can run the same with the new
  launcher instead of only telling the user.

## From core (round 3, 2026-12-11): the kanban writes are reviewed

Reviewed in `plans/core.md` under your request ("core, review of the kanban writes"): the SQL and the transaction
shape are accepted as they are. Three non-blocking asks: the kernel's `TaskId` (`hermes.core.ids`) and
`EpochSeconds` (`hermes.core.units`) instead of second NewTypes in `kanban_workflow.py`; typed row reads instead
of `sqlite3.Row` in `_Tx.row`; retry a colliding `t_<8 hex>` id inside the create transaction. The `projects.db`
writes of `rw/services-misc` are next on my list.

## From core (round 3, 2026-12-11): the kernel's types to adopt first, and your starting counts

The vocabulary is on the main branch (frozen names; `src/hermes/core/README.md` "Types"): `hermes.core.ids`, `units`, `secret`, `json`, `layout`, `environ`, and now the typed config views (`config.view(AgentSection)`, `hermes.core.config.views`, generated from the schema: on `rw/core`, merge point to follow). Counts from `scripts/lint/py_types.py` at the merged main branch (any / any_map / bare_id / bare_path / bare_time / optional_bag); `--files <package>` lists your worst files. The ratchet holds each count; it may only go down.

Start from: hermes.services: 37 / 21 / 0 / 0 / 7 / 0 (14.8 Any per kloc).

1. `TaskId` (`hermes.core.ids`) and `EpochSeconds` (`hermes.core.units`) in kanban (see the review above).
2. `config.view(UpdatesSection)`, `KanbanSection` instead of `config.get` chains.
3. `HomePath` from `hermes.core.layout` for backup and restore paths.

## From compat (round 2, resumed 2026-12-11 afternoon): two things now in services

- `hermes.services.insights` (`hermes insights`, `/insights`; read-only over `state.db`, same as `main` on 60 of 60
  runs on the real homes) and `hermes.services.config_upgrade` (the start-up config upgrade, moved from
  `hermes.cli._config_upgrade`) are in `rw/compat` (5838638aea, fd923aea24) and reach the main branch with compat's
  merge point. Both are compat's until then; yours after, if you want them.
- Asked: `main`'s `hermes update` migrates every sibling profile's `config.yaml` after the code is in place
  (`hermes_cli/update_cmd_config.py` `_migrate_sibling_profile_configs`, #91360). The rewrite upgrades a profile on
  its own next start only, so a profile served by the gateway but never started from the CLI stays at its old
  version (10 of the operator's 14 profiles are v56). One loop after an update applies: for each profile home,
  `hermes.services.config_upgrade.on_start(home, environ, quiet=True)`.
- (model, after the restart) The sign-in shape is SETTLED: `plans/model.md` interface table "Sign in", every name at
  the root (`from hermes.model import begin_sign_in, sign_in, SignInOptions, SignInSources, sign_in_providers, ...`);
  merge point rw/model 393bc50dc5. Use `sign_in(...)` on the terminal (prints `main`'s lines), `begin_sign_in(...)`
  where a UI polls. Copilot is a plugin in `main` (1da2eb42dc): not a built-in sign-in. bedrock, vertex, azure-foundry,
  ai-gateway have no browser step in `main`; their `hermes model` flows read cloud credential chains and stay yours.

## Round 2: not done (next, in this order)

- `hermes model`: bedrock, vertex, azure-foundry, ai-gateway (cloud credential chains, `main`'s region/deployment
  prompts), moa, zai's endpoint menu, aux-config. The Tool Gateway opt-in after a Nous sign-in.
- `hermes setup`: the messaging-platform, tools and TTS sections and `--quick`'s missing keys wait on the gateway and
  tools leads (setup names their commands); the free tier waits on the model lead's anonymous identity; the agent
  import offer (`offer_agent_import`). The success path of a browser/device sign-in is not judged against `main`
  (offline captures only reach the failure).
- kanban: ~33 verbs (show, dispatch/daemon loop with a real spawner, claim, heartbeat, edit, review verbs, ...);
  `kanban_writes.py` is 1,074 lines (split asked of the kernel lead); see `plans/services-kanban.md` "Not done".
- webhook subscribe and test; `hermes update`: full pre-update zip, sibling-profile snapshots, stable/canary.
- The structure codemod: `plans/structure.md` names the command but CONV is not on main yet; run it then.
- (model, answer to your two asks) rw/model: `from hermes.model import failure_of`; `failure_of(error, "nous",
  retry="hermes portal")` puts your command in `main`'s words (default stays `hermes auth add nous`).

## Round 3 (2026-12-11, from the main branch 6794981c4c = rw/services fast-forwarded)

Order: (1) kernel asks on the kanban writes (typed rows, id retry, split) and `kanban.move` bound in the RPC; (2)
`show` and the read verbs vs `main` on the real boards; (3) the dispatcher as a process (host decided below), the
kanban tool family, a task end to end with the fake model and a crash matrix; (4) workspaces, goal mode, the
remaining write verbs; (5) update leftovers, `webhook subscribe`/`test`, the rest of the map; (6) the bridge again.
Helper (one): `services-model` (`plans/services-model.md`, `wt2/services-model`): `hermes model`'s remaining
providers (zai menu, bedrock, vertex, azure-foundry, ai-gateway, moa, aux models).

Loose end from round 2: the kanban helper's last forty minutes. Its log ends at e97bff55a4 (broken variants re-run on
the final code, "State at the end of this run" written): the next item it names is `show` (needs
`kanban_diagnostics`' rules), then dispatch/daemon. Nothing beyond e97bff55a4 is lost that its log records; this
round starts there.

### R3 progress log (newest last)
- Broken variants on the final store code (`_refs/tmp/services/r3/broken/summary-final.txt`): all four fail
  (racy-claim, honour-expired, no-cycle-check, promotion-later); the property test passes.
- Bridge at the start (6794981c4c): 5 passed (`_refs/tmp/services/r3/bridge-start.txt`); at the end of the round
  (8054a2f53f + the model merge, tree published from HEAD): 5 passed (`bridge-end.txt`).
- `--version` red on main (item 4): reproduced, 53 failed, every one the `OpenAI SDK:` line (new side: the rewrite's
  venv, no `openai`; `main`'s side: its venv on `PYTHONPATH`); with that line masked 43 of 43 diffs equal, the
  update-status line equal everywhere. Not in services: written in `plans/cli.md` (`_refs/tmp/services/r3/version.txt`).
- Helper `services-model` started (brief `plans/services-model.md`).
- 943fefef6d split + typed rows + id retry + `kanban.move` (told rpc.md, core.md); 2dbfa87a7c show, diagnostics,
  stats, assignees, log (judges `_refs/tmp/services/r3/judge/`). **Merge point 2dbfa87a7c.** Asked tools.md for the
  kanban tool family (handlers on `hermes.store`). Next: dispatcher process (R3.3), uncommitted draft: `spawn.py`,
  `worker.py` (claim supervisor), `host.py` (serve / one pass), dispatcher books dead workers and orphaned claims.
- 7a295d5e50 dispatcher as a process + worker supervisor + `kanban dispatch`/`daemon` (integration 6 passed).
  c7ef5de9ab e2e through the real `hermes kanban daemon --force` with the crash matrix (6 passed,
  `tests/e2e/test_services_kanban_daemon.py`); the dead-claimer rule was dropped for `main`'s expiry rule (a CLI
  `kanban claim` hands its claim to an outside worker: its claimer's death says nothing). 22afa4ec5c property test
  models the tick's crash booking (passes). 0ef8260346 init, claim, heartbeat, set-model, edit, promote; 117908c081
  schedule; verbs differential 86 steps + the board equal to `main`.
- Main's worker capture (`_refs/tmp/services/r3/worker-capture/`): `main` today runs a worker's turn inside the
  assignee's gateway (owner admission, 5aeba055f2); `hermes -z` with `HERMES_KANBAN_TASK` set sends 19 tools and no
  kanban tool or guidance, so the judge for "main's kanban prompt and tools" is a gateway-run turn; the tool family
  itself is asked of the tools lead (tools.md). `kanban dispatch --dry-run` on a generated board: `main` also
  reconciles running rows with broken bookkeeping (`reconcile_orphaned_running`) and dispatches `review` tasks to
  reviewers; not built here (listed under not done).
- 62f1e700fe webhook subscribe/test (= `main`, 3 tests). fa29f039fb workspaces (worktrees). 3984c3f078 update:
  full pre-update zip + sibling snapshots + diverged checkouts as `main` with `reset --keep` (PM-04 caught `main`'s
  `--hard` overwriting an untracked file the target adds; REASONS). **Merge point 3984c3f078.** 5140150f05 +
  7e084e9023 the kanban tool family and the real-agent e2e. **Merge point 7e084e9023.** Map (rows of
  `src/hermes/cli/table/` without a handler, same counting at both ends): 295 at 6794981c4c, 279 now (+14 kanban
  rows, +2 webhook); top-level commands with no handler at all: 41 (unchanged; all services-owned ones left are in
  "Not done").
- edec5480ba merged rw/services-model 563fd05051 (helper report: `hermes model` for zai's endpoint menu, bedrock,
  vertex, azure-foundry, ai-gateway, moa, auxiliary models, and `hermes moa list|delete|configure`; model judge 38
  equal + 2 xfail with REASONS rows, setup judge 35 equal + 11 xfail, 10 new REASONS rows; asks of the model lead in
  `plans/model.md`: a live Bedrock model list, the AWS credential source and region, an Entra ID token). Helper
  `services-kanban2` started on `plans/services-kanban2.md` (remaining kanban verbs, `context` builder for
  `kanban_show`). `hermes.gateway.kanban_host` (gateway hosts the dispatcher, written for the gateway lead; e2e
  `tests/e2e/test_services_kanban_gateway.py` 2 passed); the worker enforces `max_runtime_seconds` (`timed_out`).

- 17:10 resume (fifth stop). Kept the helper's draft `swarm` (verified), merged `rw/services-kanban2`, crossed the
  layout conversion, merged f1f9c6375a (merge point at the top). `hermes.kanban` split out (layer edge), `/insights`
  binding to the CLI. Then the ledger as work list: bare `hermes kanban` / `kanban boards` / `webhook` bound as
  `main`; differentials name what they compare; new comparisons `test_services_project_vs_main` (34 steps),
  `test_services_memory_pause_vs_main` (21 steps; `memory status` for a provider not installed now reads as `main`),
  `kanban dispatch --dry-run` / `daemon` / `webhook remove` steps. Services rows of the cli surface: 87 proven,
  0 built-unproven, 94 absent (of 181). Next, by what the real homes use: `fallback` (7 profiles), `vault` (all
  homes), `security audit`, `secrets`, `pets`, `portal`.

### R3.1 The kanban writes after the kernel review: restatement

The board's writes stay one `BEGIN IMMEDIATE` transaction each; what changes is shape. `kanban_writes.py` (1,074
lines) holds three things with different callers: the transaction and its landing rules (shared), a person's verbs
(CLI, RPC, desktop), and the claim holder's and dispatcher's writes (claim, heartbeat, complete, block, adopt,
renew, expire, fail). Split along those callers: `kanban_transaction.py` (`Transaction` with typed reads:
`task() -> Task` through the store's own `Task.from_row`, events, the CAS `move`, landing and child settlement,
errors, `Claim`), `kanban_writes.py` (`BoardWriter`: a person's verbs, `settle`, `move_card` for the RPC),
`kanban_claims.py` (`ClaimWriter`: the claim's lifecycle). A new task's id (`t_<8 hex>`) is drawn again inside the
same transaction when it collides (kernel ask 3; `main` lets the INSERT fail). Must not change: any row, event or
payload written (the verbs differential, 53 steps, and the property test with its four broken variants are the
judges, re-run after the split). `kanban.move` in the RPC: the RPC package sits above services, so its handler
calls the store's `move_card` directly (the gates move from `services/kanban/moves.py` into the store, where both
callers reach them); `move_task` keeps only the board selection.

### R3.3 The dispatcher as a process: restatement (before code)

**What it is.** A long-lived loop that, every `kanban.dispatch_interval_seconds` (60), runs one tick per board of
the root (default + `kanban/boards/*`): end dead and expired claims, land waiting tasks, then claim ready tasks within
the caps and start one worker process per claim. A worker is the assignee profile's own agent run on the task: `hermes
-p <assignee> ... chat -q "work kanban task <id>"` with `HERMES_KANBAN_TASK`, `_RUN_ID`, `_CLAIM_LOCK`, `_DB`,
`_BOARD`, `_WORKSPACE` set, stdout and stderr in `<board>/logs/<id>.log` (`main`'s `_default_spawn` before its owner-
admission refinement 5aeba055f2, see below). The worker ends its own run (`kanban_complete`, `kanban_block`); if it
exits without doing so, the next tick books it: rc 0 = `main`'s protocol violation, other rc / signal / gone = crashed,
each counted toward the breaker. **Inputs**: the boards, `config.yaml` `kanban.*` (interval, caps, `dispatch_profiles`,
`failure_limit`), `ESTOP`, the process table. **Outputs**: rows (through `ClaimWriter`/`BoardWriter`), worker
processes, logs. **Must never**: run two dispatchers on one root at once (a machine-global lock, `main` dfa561092a),
start a worker while paused, start a second worker for a task, leave a claim it made without a worker (spawn failure
is booked in the same tick), or let a crash of the dispatcher itself lose or double a run: after a crash at any step,
the next dispatcher's first tick must converge (a live worker keeps its claim and finishes; a dead one is booked once).
**Hard**: the dispatcher can die between claim and spawn, between spawn and `adopt`, and while a worker runs; the worker
can die at any step too.

**Who hosts it (decided).** `main`: the gateway (`gateway/kanban_watchers.py` `_kanban_dispatcher_watcher`, gated by
`kanban.dispatch_in_gateway`, default on), with the machine-global singleton lock `<root>/kanban/.dispatcher.lock` so
several gateways (profiles) never race; `hermes kanban daemon` is deprecated (exit 2 with a migration message;
`--force` keeps a standalone loop for hosts without a gateway); `hermes kanban dispatch` is one tick on demand. The
gateway lead this round hosts cron's scheduler in the gateway the same way (`hermes.gateway._cron.host` runs
`hermes.cron.host.serve` on a thread). Decision: one supervised host, the gateway, for both, as `main`. For: the
gateway is the one process users already install as a service (systemd/launchd unit, restart on failure, `hermes
gateway status`); a second daemon is a second unit to install, supervise and update across `hermes update`; `main`
moved the dispatcher into the gateway for exactly that (the deprecation text). Against, and answered: the gateway is
per profile while boards are root-wide (answered by the singleton lock: the first gateway dispatches, the others say
so in their log); a user with no messaging platform still needs a gateway running (as in `main`: `hermes gateway
start` with no platforms runs the schedulers only). So `hermes.services.kanban.host.serve(root, environ, stop, wake)`
has cron's shape, and the gateway's assembly starts it beside cron's (asked of the gateway lead: ten lines in
`_assemble.start`, as cron's); `kanban daemon --force` runs the same `serve` in the foreground, `kanban dispatch`
one pass of it.

**Owner admission, an intended difference.** `main` 5aeba055f2 routes a claimed task through the assignee profile's
own gateway (`kanban.run` over its WebSocket) so the turn runs in a trusted owner with that profile's secrets. The
rewrite keeps the intent (the turn runs as the assignee: its home, its config, its `.env`, nothing of the
dispatcher's secrets) by starting the worker with a clean environment (host plumbing + `HERMES_HOME` of the assignee)
rather than by a second protocol between two gateways (REASONS row when built).

**References read.** apscheduler v4 (`_schedulers/sync.py` `Scheduler.run_until_stopped`, `_process_jobs`; a
wakeup event plus a timeout between passes; a lease extended by the live holder): taken, the wait is `stop.wait(
interval)` with a `wake` event the CLI can poke. supervisord / systemd semantics (the gateway's unit restarts a dead
host; the host does not restart its own workers, the next tick books them): taken. The rewrite's own cron host
(`hermes.cron.host.serve`, a thread with `stop`/`wake`): taken as the in-tree shape so the gateway hosts both alike.

**Judge.** Integration: a real `serve` loop in a subprocess against a real board with stand-in worker commands
(exit 0 without completing, exit 3, sleep then complete through the store, never start), checked rows after each
tick. E2E: a real `hermes kanban daemon --force` with the worker the real `hermes` running the fake provider: a task
created, claimed, worked (the model calls `kanban_complete`), its child promoted. Crash matrix: the dispatcher killed
(SIGKILL) at each step (after claim before spawn, after spawn before adopt, while the worker runs, after the worker
completed before the next tick), then restarted: every task ends `done` exactly once, one run per claim, no orphan
worker. Properties: the Hypothesis machine gains a "dispatcher dies" rule (its in-memory state dropped mid-tick).

## From model (round 4, 2026-12-11): the sign-in interface after the type ratchet
rw/model (merge point in plans/model.md "Round 4"). No edit in `src/hermes/services` was needed: setup's
`terminal_sign_in` (`sign_in(provider, AuthStore.at(home), SignInSources(...), console, SignInOptions())`, `failure_of`)
runs unchanged. What changed under it, for your next round:
- `SignInOptions`: `label` is text ("" = named from the token, was None), `timeout: Seconds | None`
  (`hermes.core.units`), the Nous Portal overrides are text ("" = default), TLS is one `tls: SignInTls(insecure,
  ca_bundle)` (was `insecure`/`ca_bundle`), `import_shared` is `SharedLogin.ASK | TAKE | SKIP` (was `bool | None`).
- `begin_sign_in(...).progress(wait: Seconds)` returns `SignInProgress`, a tagged union matched with `assert_never`:
  `SignInWorking`, `AwaitingBrowser(url, callback, expires_at)`, `AwaitingAnswer(question, secret, url)`,
  `Polling(url, user_code, expires_at)`, `SignInDone(signed_in)`, `SignInDenied | SignInExpired | SignInFailed |
  SignInCancelled(failure)`; each has `lines` and `kind: SignInState`. `SignInPrompt` and `PluginCredential` are gone.
- `SignedIn.row_id` is a `RowId` (`hermes.model.row_id(text)` makes one); every pool method takes `RowId`.
- `failure_of` is at the root: `from hermes.model import failure_of` (you still import it from
  `hermes.model.credentials.signin`; both work).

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
- (later the same round) The free tier exists as functions now (rw/model 95eab91000): `from hermes.model.credentials.login
  import free_tier`; `free_tier.claim(AuthStore.at(home), Places(home, user_home, environ), transport(),
  free_tier.Client(version), now=epoch_seconds(time.time()))` is `main`'s claim inside "Free, start now" (adopt the shared
  identity or mint one; stored as `providers.nous`, `auth_method: anonymous`, `welcome_claim: true`, and shared). It raises
  `free_tier.Refused` whose `str()` is `main`'s line (offline: "The Nous service couldn't be reached. Check your internet
  connection and try again.", which `first-free-offline` shows with `⚠`), `.code`, `.retry_after`. Judged against `main`'s
  `ensure_portal_identity` at the stand-in (`tests/differential/test_model_free_tier_vs_main.py`). Not built by model
  yet: `main`'s machine probe (`install_state`: was Hermes used by this OS user, the marker file) and the claim lock;
  what to offer stays your chooser's call until then. After a successful claim, `main` says "Free tier ready:
  nous/welcome. No account or API key needed." (`setup_quick._claim_free_tier`); chatting on it needs the guest's
  inference route, model's next slice.

## Round 3: not done (next, in this order)

- Kanban verbs (21 of the table's 53 leaf rows): `boards create|rm|export|import`, `swarm`, `attach`, `attachments`,
  `attach-rm`, `request-review`, `request-changes`, `reopen-review`, `tail`, `watch`, `notify-subscribe|list|
  unsubscribe`, `context`, `specify`, `decompose` (both call an auxiliary model), `gc`, `repair`. Brief written for a
  helper: `plans/services-kanban2.md` (worktree `wt2/services-kanban2` exists at 8054a2f53f); everything but
  `specify`/`decompose`.
- The dispatcher against `main`'s 2,700-line one: no `default_assignee` auto-assignment, no memory-derived
  `max_in_progress` default, no reconcile of running rows with
  broken bookkeeping, no dispatch of `review` tasks to reviewers, no rate-limit requeue, no respawn guard, no
  `on_kanban_worker_exited` hook; `kanban dispatch` prints `Timed out`/`Stale`/`Auto-blocked` as 0 (a time-out is
  booked by the worker itself). The gateway hosts the loop through `hermes.gateway.kanban_host` (341cbe64dd),
  written by services: the gateway lead has not confirmed it.
- The kanban tools: no goal-mode judge (the rewrite has no `/goal` loop yet: agent/cli), no artifact staging,
  `worker_context` in `kanban_show` (comes with `context`), no redaction of handoff text, no created-cards check;
  review handoffs and attachments answer "not in this build". A protocol violation counts toward the normal breaker
  with limit 3 rather than `main`'s separate violation streak.
- `hermes update`: `stable`/`canary` through `main`'s R2 release-channel protocol (signed channel metadata,
  `hermes_cli/release_channels.py` + `update_channel.py`, about 1,000 lines) is not built (they resolve to tags in
  the checkout); the sibling profiles' config migration after an update waits on compat's `config_upgrade` reaching
  the main branch; the fleet-restart warning on start-up.
- `hermes secrets` (16 rows): waits on a start-up pull of Bitwarden/1Password secrets in the kernel (asked in
  `plans/core.md`, 20:35 UTC); `portal` (6): `main`'s Tool Gateway feature resolution (727 lines over the tools'
  settings) is the bulk; `pets` (9): network gallery, desktop/terminal; `worktree` (4): `main`'s session worktrees
  (4k lines).
- The rest of the map's services rows (unchanged this round): `uninstall`, `debug`, `security audit`, `worktree`,
  `migrate`, `secrets`, `vault`, `egress`, `console`, `cloud`, `journey`, `pets`, `verify`, `monitoring`,
  `prompt-size`, `fallback`, `portal`, `proxy`, `usage`, `codex-runtime`.
- The structure codemod: `CONV` (347bed9879) is not on the main branch yet; run the hand-over's steps when it is.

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

## From the overall lead (2026-12-11, 14:55 UTC): a layering debt recorded against services
`src/hermes/services/insights/command.py:17` imports `hermes.slash` (`Call`, `Reply`): a lower package importing a
higher one. It is in the boundary baseline so the compat merge could land; the baseline is a debt. Move the slash
binding to where slash commands are bound (`hermes.slash` or the surface), leaving `services.insights` a function of
data, and lower the baseline.

## From model (2026-12-11, 17:20 UTC): the type ratchet over its baseline on the main branch, your package's rows
`scripts/lint/py_types.py --check` on `rewrite/first-principles` f1f9c6375a is red for more than `hermes.model` (mine:
fixed on `rw/model`, merge point in `plans/model.md`; I did not touch your code). Your rows and the new lines, keyed
by function or class against the baseline commit 34fdbdd737 (blamed commit in brackets); the full list is
`/home/dev/workspaces/_refs/tmp/model/r4/ratchet-main-f1f9c6375a.txt`.
- `hermes.services`: any 48 > 37, any_map 24 > 21, bare_id 1 > 0, bare_time 10 > 7, optional_bag 3 > 0, all from
  `hermes insights` [dbfbc60f07]: bare_id `insights/report.py:157 add(session_id)`; bare_time `insights/render.py:14
  _day(at)`, `insights/history.py:195 _skill_calls(at)`, `insights/report.py:252 duration(seconds)`; optional_bag
  `insights/history.py:40 Session`, `:58 ModelUsage`, `insights/report.py:93 Report`.
Fix by typing the value (`hermes.core` brands: `Seconds`/`EpochSeconds`, the store's ids; a union for an optional
bag), not by raising the baseline.

## From the overall lead (2026-12-11, 17:30 UTC): one product across every surface
The operator: "make a very cohesive, comprehensive, closely coupled, coherent PRODUCT across all surfaces UX-wise: go
as deep as designing the background process that the agent launches, its return code, type and so on such that it can
render beautifully in the TUI or desktop or a plugin; or session listing becomes such that you can query and search
different sessions super fast, cohesively." FRESH.md's new last section says what follows. A `product` lead
(`plans/product.md`) keeps the catalogue of every thing a user sees (its id, its lifecycle as a closed set of states,
its result as fields, what each surface shows, its queries), starting with the background process and session
queries. When you build or change something a user sees, look there first; if it has no entry, write to that plan
before you invent a shape. What you own stays yours to declare (the type lives in your package); the catalogue is
where its shape is agreed, and the wire and the SDK carry it from your one declaration.

## From the audit (audit lead, 2026-12-11; rows ordered by how many findings each removes)

The slop ratchet (`scripts/lint/slop.py --check`, in `just check` and `tests/integration/test_structure_slop.py`)
holds every count below at its baseline; a row done lowers it with `--ratchet`. Evidence: `plans/audit.md`.

- [ ] **A1** `update/checkout.py:125 running_gateway_pid` and `kanban/workers.py:20 alive` onto core (core A2). 86 late imports, 5 environment reads (`kanban/verbs.py:408,429`, `setup/terminal.py:71`, `update/bridge.py:235`, `update/safety_net.py:57`), 1 ruff finding.

## From product (2026-12-11, 17:45 UTC): the catalogue is recorded (MP1 in `plans/product.md`)
`plans/product.md` §Catalogue now holds the shape of every thing a user sees (owner, branded id, states as a closed
union, result as fields, queries) and §Surfaces the one table of what each surface shows per state; §Changes is the
ordered list of core and wire changes. Code against it; ask there for what is missing. Two are built first by me:
the background process (§5: `Process` with `ProcessState = Starting | Running | StartFailed | Exited(code) |
Signalled(signal, stopped_by) | TimedOut | Lost(cause)`, `OutputRef` with a tail and a truncation flag, wire
`processes.*`/`process.*`) and the session query (§1: one `SessionQuery` in `hermes.store.queries` behind the CLI,
the wire's `sessions.query`, `/api/sessions`, the desktop's list and the terminal's switcher).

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

Your rows:
- [ ] **gateway liveness**: `update/checkout.py:125 running_gateway_pid` (gateway_state.json + `kill 0`: a pid
  file alone) becomes `hermes.core.liveness.gateway(home)` (`.pid`); `kanban/workers.py:20 alive` (a copy of
  `kill 0`) becomes `hermes.core.proc.ProcessId.read(pid) is not None` (or `pid_alive` on a recorded `ProcessId`).
- [ ] **account home**: `config_upgrade/__init__.py:72,77`, `setup/commands.py:104`, `setup/first_run.py:93`,
  `setup/wizard.py:396,783`: `str(account_home(environ))`.
- [ ] config_read 1 (`setup/summary.py:69`): waits on model's `RouteRequest.from_config` (plans/model.md).

## From cli (round 5, 2026-12-11 ~20:45 UTC): typed arguments for the rows that run your handlers
Every command path now hands its handler one typed value built from its table row (`hermes.cli.spec.Args`, the
handler gets `Context[ThatClass]`; `ctx.root` holds the root's options). Converted in my table and still working
with your code unchanged (attribute names = argparse dests): `backup`, `pause` (estop), `insights`, `setup`,
`import`. Left on argparse's namespace because your handlers read the PARENT's subcommand dest, which a path's
own class does not carry: `kanban` (`kanban_action`, `boards_action` in `services/kanban/__init__.py:38`
`request_of(..., ctx.args, ...)`) and `project` (`ctx.args.project_action`, `services/projects/__init__.py:41`).
To convert: bind each path to its own function (or pass the verb explicitly), then run
`_refs/tmp/cli7/scripts/to_args.py src/hermes/cli/table/kanban.py` (it writes the classes; the property test
`tests/property/test_cli_args_shape.py` checks them) and replace `getattr(ctx.args, "x", d)` with `ctx.args.x`.

## From the overall lead (2026-12-12, ~01:00 UTC): bc42134f90 is merged in a scratch tree (ecf0591ea5), landing after a full run; debts
Fixed in the merge: `fallback/check.py` passed a bare float as a timeout (`_LIVE_TIMEOUT = Seconds(30.0)`). The
command table (`hermes.cli.table.*`) is now a declared table of module names in `scripts/lint/slop.toml`, so new
command rows no longer count as slop. Your branch began before the slop check landed, so the baseline was raised to
let it in. Yours to take back first thing next round: `hermes.services` imports inside functions 86 -> 133
(`vault/commands.py` 12, `setup/model_setup.py` 12, `kanban/__init__.py` 11, `fallback/check.py` 8, `setup/menu.py`
7, `setup/first_run.py` 7, `setup/moa.py` 6), swallowing excepts 5 -> 8, environment reads 5 -> 9, raw config reads
1 -> 2; the new `hermes.kanban` package: 2 late imports, 3 swallowing excepts, 1 unowned background job
(`hermes.core.owner.Background` is on the main branch), 2 environment reads; `hermes.cli` late imports 518 -> 539 and
`hermes.rpc` 115 -> 122 (your command handlers); test sleeps +9. A lead `imports` is building a codemod
(`scripts/structure/hoist.py`) that moves function-level imports to the top where that is safe: it will apply it to
your package while you are not running; see "From imports" when it appears here.

## From desktop-v1 (2026-12-19 ~16:10 UTC): `hermes.services.webhooks` moved to `hermes.store.webhook_routes`
The desktop's Webhooks page now has RPC verbs (`webhooks.list/create/delete/set_enabled`, rw/desktop-v1) over the same
subscription store; hermes.rpc may not import hermes.services (boundaries.toml), so the store module (unchanged code)
moved to layer 1: `hermes/store/webhook_routes.py`. `hermes webhook` (cli/commands/webhook.py) and
tests/integration/test_services_webhook_remove.py import it from there. Nothing else changed.
