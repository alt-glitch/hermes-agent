# Audit: agent loop, store, profiles and config, cron, kanban, existing homes, formal models

Key `agent_store`. Rewrite `rewrite/first-principles` at `1c755887ac` (2026-12-12 16:10 UTC). Original `main` = `_refs/hermes-baseline` at `770108ef16`. Nothing in this area depends on the newer Portal checkouts of main. Audited 2026-12-13, read-only. Scratch: `_refs/tmp/audit-1213/agent_store/`.

Labels: **verified** means I ran it or read the code during this audit. **reported** means it comes from a document, with the path. **inferred** is my judgement.

Two different code bases were tested. Be clear which one each result covers:
- **Test batches** ran through `_refs/n.sh`, which uses the *working tree*. That is HEAD plus the 26 uncommitted files. Nine of those files are in this area: `store/rooms.py`, `store/room_files.py`, six skills modules and one test.
- **Replays and copied-home checks** ran on a `git archive HEAD` export at `agent_store/head/`, through the wrapper `agent_store/nh.sh`. This is the committed HEAD only.

## Summary

The core of this area is real and well tested against `main`:
- turns
- the typed transcript
- notices
- compaction
- delegation
- memory
- context files
- approvals
- steering
- prompt-cache stability
- sessions, search and lineage
- profiles and config
- cron and kanban

I ran 1,427 focused tests, including 1,113 differential cases that compare the rewrite with `main`. All passed, with 0 skips. A `state.db` the rewrite migrated and wrote still opens, lists, shows stats and exports correctly in `main`.

These are what stand between this area and v1.0 parity:
1. **A regression in the last commit.** Copied history whose stored custom endpoint differs from the configured one is refused on resume, continue, compaction and the model's session search. This breaks 15 of 16 copied-home session cases that `main` passes. There is no REASONS row for it.
2. **Missing agent workflows.** `/goal`, `/loop`, `/plan`, `/moa`, `/review` and `/refine` are not there. That is about 6.2k lines and 203 commits in `main`.
3. **Agent actions missing from the terminal.** The shared slash dispatcher has no handler for `/compress`, `/branch`, `/rollback`, `/bg`, `/btw` and `/agents`. The terminal UI goes through that dispatcher, so these answer "not in this build" there. The engines exist and the desktop reaches some of them over RPC.
4. **Session maintenance verbs.** 12 of 25 `hermes sessions` subcommands are not built.
5. **Unmerged evidence and features.** Some work still sits on `rw/*` branches.

## Numbers

| Metric | Value | Source |
|---|---|---|
| Agent differentials (`tests/differential/test_agent_*.py`, 23 files) | 128 passed, 0 failed, 0 skipped, 19m41s under load ~28 | verified: `run.sh diffA`, log `agent_store/diffA.log` |
| Store, session and search differentials (`test_store_*`, `test_core_session_in_main`, `test_cli_session*_vs_main`, `test_cli_sessions*_vs_main`, `test_tools_session_search_vs_main`) | 382 passed, 0 failed, 0 skipped | verified: `diffB.log` |
| Cron, kanban, profile, config, approvals and checkpoints differentials (14 files) | 603 passed, 0 failed, 0 skipped | verified: `diffC.log` |
| Property tests (`test_agent_*`, `test_store_*`, `test_cron_*`, kanban dispatch, profiles, home) | 110 passed | verified: `propA.log` |
| Integration tests (kanban, cron, store queries, agent session, delegation and notices, rpc compact, profile ownership, steer lease, compat homes) | 171 passed | verified: `intA.log` |
| E2E tests (`test_rpc_conversation`, `test_rpc_approvals`, `test_compat_upgrade`, `test_cron_gateway`) | 33 passed | verified: `e2eA.log` |
| Formal models (`WORKERS=2 bash formal/run.sh`) | 15 of 15 models as expected. 94 configurations: 40 pass, 54 hit their expected counterexample. 58 s. | verified: `agent_store/formal.out`, exit 0 |
| Copied-home harness (`scripts/compat/homes.py --battery read,profiles,sessions --offline --main ...`, 3 homes, 15 profiles) | 534 of 554 commands pass. Same output as `main` in 420 of 554. The 20 failures are 15 "endpoint changed" refusals where `main` exits 0, plus 5 cases where `main` also exits 1. | verified: `agent_store/compat-read.out`, `report.json` |
| Real homes (copies) | 14 `state.db` files at schema 34 (main's stamp is 35). Sliced to about 80 recent sessions per root: 1 to 1,955 sessions per file, up to 11,969 messages. | verified: sqlite read-only on copies |
| Both directions on a copy of one real home | Rewrite `sessions rename` upgraded 34 to 35 (5 steps, backup saved). `main` then ran `sessions list`, `sessions stats` and `sessions export` with exit 0, the export carried the new title, and `main`'s listing equalled the rewrite's (diff 0 lines). | verified, commands below |
| Fix-commit replays re-run at HEAD | 15 attempted: 12 RED, 2 stale (the line or file is gone), 1 no longer reaches the guarded code | verified: `agent_store/replay.out`, `replay1.sh` |
| `hermes sessions` verbs with a handler | 13 of 25 | verified: `src/hermes/cli/table/sessions.py` NODES, and the probe |
| `hermes kanban`, `cron`, `config`, `memory`, `checkpoints`, `approvals` verbs with a handler | 53/53, 14/14, 9/9, 4/4, 5/5, 2/2 (bare `kanban boards` answers not built) | verified: table parse and probe `agent_store/probe.tsv` |
| `hermes profile` verbs with a handler | 12 of 15 (`install`, `update` and `info` have none) | verified |
| Registered slash commands without a shared handler | 60 of 91 | verified: `HANDLERS` against `registry()` |
| Tests in this area | 248 files, 1,034 `def test_` (differential 130, e2e 38, integration 676, property 190) | verified: grep |
| Source size | agent 16,906 lines in 86 files; store 13,509 in 46; core 21,035 in 59 (`config/views.py` 4,689 is generated); cron 3,044; kanban 2,879 | verified: wc |

Commands I ran (paths under `/home/dev/workspaces/_refs/tmp/audit-1213/agent_store/`):
- Tests: `run.sh NAME files...`. This sets `BENCH_HOME`, `HERMES_MAIN=/home/dev/workspaces/_refs/hermes-baseline` and `HERMES_BASELINE="_refs/b.sh <main venv python>"`, then runs `_refs/n.sh .venv/bin/python -m pytest -rfEs -p no:randomly`.
- Formal: `TMPDIR=<scratch> WORKERS=2 bash formal/run.sh`.
- Copied homes: `python3 scripts/compat/homes.py --fixtures agent_store/homes --scratch agent_store/compat-read --hermes "agent_store/nh.sh .venv/bin/hermes" --main "_refs/b.sh <main venv>/bin/hermes" --offline --battery read,profiles,sessions --jobs 3`. Run from the HEAD export. 15m15s.
- Both directions: `BENCH_HOME=rt/z nh.sh hermes sessions rename <id> "audit renamed"`, then `BENCH_HOME=rt/z b.sh <main hermes> sessions list|stats|export`.
- Replays: `python3 replay.py cases.json`. For each case it checks the test passes, applies one mutation, reruns the test, then restores the file.

## Capability table

The capabilities come from `main`: its `hermes_cli/commands.py` slash registry (91 commands), the `hermes_cli` verb trees, `agent/*` (432 modules), `hermes_state.py` and `persistence/`, `cron/` and the kanban modules, plus the fix history in `contracts/parity/fixes.tsv`.

### Agent loop

| # | Capability (from main) | State | Evidence |
|---|---|---|---|
| A1 | Turn loop: tool calls, parallel batches, iteration budget and its warning, failed turns, unanswered user rows, repetition guard, continuation after a length cut | verified | diffA: `test_agent_budget_vs_main`, `_model_calls_`, `_failed_turn_`, `_unanswered_`, `_repetition_`, `_continuation_` all pass. Property `test_agent_turn_pairing` passes. |
| A2 | Typed transcript: user, assistant and tool rows as typed parts, stored and decoded at the store boundary | verified, with a design caveat | `agent/conversation/parts.py:227-421` defines `UserMessage`, `AssistantMessage` (`Said`, `Thought`, `Call`, `Summary`), `ToolResult`, `Stub` and `Message`. `test_agent_rows` and `test_agent_conversation` pass. Caveat: the loop still runs on wire dicts with the typed list carried alongside (see quality item Q3). |
| A3 | Notices kept apart from user text (user text cannot become a system notice; the forgery list) | verified | Property `test_agent_notices`, `_notices_cache`, `_notices_delivery` and integration `test_agent_notices` pass. Replay of 837acdc91d is reported in `_refs/notes/plans/agent.md:396`. |
| A4 | Compaction: automatic threshold, manual with focus, tool-result stubs, kept skills and pictures, lineage split, usage anchor | verified (engine) | `test_agent_compaction_vs_main`, `_trigger_estimate_vs_main` and `_usage_anchor_vs_main` pass. So do properties `test_agent_compaction*` and integration `test_rpc_compact`. `RELEASE.md` reports `skills-lost` red at 00153e5ae5; it passes now. |
| A5 | Delegation and subagents: batches, routing, background children, child sessions, timeout, steering, tree | verified | `test_agent_delegation_vs_main`, `_routing_vs_main` and `_background_vs_main` pass, as does integration `test_agent_delegation`. |
| A6 | Memory: built-in memory, memory-provider hooks across writes, compaction and session end | verified | `test_agent_memory_provider_vs_main` passes. It was failing in `.hermes/rewrite-audit/failures.tsv`. Differential `test_core_tools_memory` passes. |
| A7 | Context files (AGENTS.md, SOUL and the others; read timeout) | verified | `test_agent_context_files_vs_main` and `test_agent_context_vs_main` pass. |
| A8 | Approvals: dangerous-command detection, once/session/always/deny, approval modes, suggestions | verified | `test_tools_approval_vs_main`, `test_cli_approvals_vs_main` and e2e `test_rpc_approvals` pass. |
| A9 | Interrupt, steer and queue during a turn | verified | Property `test_agent_steer`, integration `test_agent_steer_lease` and e2e `test_rpc_conversation` pass. I replayed main's a7800e13f5 at HEAD: green before, RED after (`test_each_steer_is_delivered_once_or_handed_back`). |
| A10 | Prompt-cache stability (past bytes unchanged except at compaction) | verified | Property `test_agent_cache_prefix` passes. Formal `cache_prefix`: 3 configurations pass; 5 old configurations fail as expected. |
| A11 | Filesystem checkpoints, rollback and undo | verified | `test_agent_checkpoints_vs_main` and `test_cli_checkpoints_vs_main` pass. |
| A12 | Background memory/skill review (nudges) | verified | `test_agent_review_vs_main` passes. |
| A13 | Resume: keeps the model and context; `main` resumes sessions the rewrite wrote | **partial (regression)** | `test_agent_main_resumes_ours` passes. The copied-home battery refuses resume, continue, compaction and session search with "This chat's endpoint changed. Select a model to continue." in 15 cases where `main` exits 0. Source: `agent/setup.py:296-303`, added by `cbb551a86e`, the last commit. It is not in `contracts/intended/REASONS.md`. |
| A14 | Clarify questions | verified | Property `test_agent_questions` passes. |
| A15 | Titles; side question (`/btw` engine) | built-unverified | `agent/titles.py`; `test_agent_titles` and `test_agent_side_question` exist but I did not run them. `/btw` has no shared slash handler (A17). |
| A16 | Image round trip and replay of pictures on resume | verified | `test_agent_images_vs_main` and `test_agent_tool_images_vs_main` pass. Replay c1b4b62a49 is reported (`plans/agent.md:393`). |
| A17 | Agent actions as slash commands in the terminal: `/compress`, `/branch`, `/rollback`, `/bg`, `/btw`, `/agents`, `/approve`, `/deny`, `/yolo` | **partial** | `slash/dispatch.py:22-55` lists 35 handlers and none of these. `dispatch.py:84-86` returns `not_built` for a command with no handler. `rpc/handlers/slash.py:108` (`commands.run`, which the TUI uses) calls that same dispatch with the shared table. `cli/slash/__init__.py` adds only version, skin, insights, voice and wake. `apps/tui/src` has no client-side match for these names. The desktop reaches compress, branch and rewind over RPC (`rpc/handlers/sessions.py:258,380,407`). Approvals work through prompt events (A8). Inferred from code; I did not run a TUI session. |
| A18 | `/goal`: standing goals with criteria, worked on across turns | **missing** | No implementation in `src/hermes` (grep). `main`: `hermes_cli/goals.py` (1,933 lines) and `goal_command.py`. No scope decision in REASONS.md or DECISIONS.md. |
| A19 | `/loop`: re-run a prompt on an interval within a session | **missing** | `main`: `hermes_cli/loops.py` and `cli_loops_mixin.py` (1,710 lines). Nothing in the rewrite. |
| A20 | `/plan` (plan mode writing `.hermes/plans/`) | **missing** | `main`: `agent/plan_prompt.py` plus the command. Nothing in the rewrite. |
| A21 | `/moa` and `hermes moa list/configure/delete` (Mixture of Agents) | **stubbed** | `cli/table/moa.py` declares the verbs with 0 `handler=` entries. No MoA loop exists (`main`: `agent/moa_loop.py`, 1,628 lines). |
| A22 | `/review` (an independent review subagent) and `/refine` (review now into memory and skills) | **missing** | Registered in `slash/commands.json`, no handler anywhere. The background review engine (A12) exists, so `/refine` is likely small. |
| A23 | A cron job's session refuses an ordinary message (main: "This chat belongs to a scheduled job...") | **missing** | No such wording or check in `src/hermes` (grep). Listed as "S6, decided (not built)" in `_refs/notes/plans/agent.md:20`. |

### Store

| # | Capability | State | Evidence |
|---|---|---|---|
| S1 | Sessions list, export (jsonl/md/qmd/html/trace), delete, prune, archive, stats, rename, pin, unpin, pinned, import | verified | diffB 382 pass (`test_cli_sessions_vs_main`, `_sessions_export_`, `_session_rows_`, `_session_reads_`, `_session_retention_`, `_session_maintenance_`, `_session_receipts_`). The copied-home battery: `sessions list` and `sessions stats` match `main` in 15 of 15 profiles. |
| S2 | Full-text search (FTS5, trigram) and the model's `session_search` | verified | `test_tools_session_search_vs_main` and `test_store_search_visibility_vs_main` pass. Five of main's search fixes replayed RED at HEAD (65cca66545, d1771114ed, 9825cd7b1e, 653a95f9fa, 76b55a4679). |
| S3 | Lineage (compression chains, parents, branches) | verified | Property `test_store_lineage` passes. Replays 41eaac0771 and 5e0384bcda are RED at HEAD. |
| S4 | `state.db` compatibility in both directions (rewrite reads 0..34 and stamps main's 35; main reopens) | verified | `store/state_upgrade.py:1-21`. `test_store_upgrade_vs_main`, `test_store_additions_in_main` and `test_core_session_in_main` pass. My run on a real-home copy is in Numbers. |
| S5 | Session maintenance: `repair`, `recover`, `discard`, `adopt`, `browse`, `repair-routing`, `repair-profiles`, `repair-prompts`, `refresh-prompts`, `optimize-storage`, `set-journal-mode`, `retitle-skills` | **missing** (12 of 25 verbs) | No `handler=` in `cli/table/sessions.py`. The probe prints "not in this build" for the 9 that take no arguments (`probe.tsv`). |
| S6 | Retention and automatic pruning | verified | `test_cli_session_retention_vs_main` passes. |
| S7 | Concurrent writers, WAL, crash recovery, FTS kept in sync | built-unverified | Formal `persistence_authority`: 4 new configurations pass; the old ones fail as expected. I did not run the implementation tests for this. |

### Profiles and config (core)

| # | Capability | State | Evidence |
|---|---|---|---|
| P1 | Profiles: list, use (sticky), create, delete, describe, show, alias, rename, export, import, purge and migrate identity | verified | `test_cli_profile_vs_main` passes. Copied homes: `profile list`, `show`, `use` and `config path` after `use` all match `main` in every case (about 50). |
| P2 | Profile distributions: `profile install/update/info` (from a git URL) | **stubbed** | No handler in `cli/table/profile.py` for these three. |
| P3 | Config show, get, set, unset, path, env-path, check, edit, migrate; upgrading older config versions | verified, with a difference | `test_cli_config_vs_main`, `_config_write_` (failing in `failures.tsv` earlier, passes now), `_config_migrate_`, `test_config_upgrade_vs_main` and `test_core_config_good_copy_vs_main` pass. Copied homes: `config show` matches 15 of 15, but `config check` differs from `main` in 14 of 15. I did not inspect the reason; it may be the recorded upgrade notice. |
| P4 | Profile isolation (no cross-profile reads or writes) | verified (tests) | `test_profile_ownership` passes. `test_compat_doctor_home` is reported in `RELEASE.md`. |

### Cron

| # | Capability | State | Evidence |
|---|---|---|---|
| C1 | CLI: list, create, edit, pause, resume, run, cancel, remove, status, runs, history, incidents, notepad, doctor, tick | verified | `test_cron_cli_vs_main` (a transcript replay) passes. 14 of 14 verbs have handlers. Copied homes: `cron list` and `cron status` match 15 of 15. |
| C2 | Scheduler: one run per occurrence, failure verdicts, retries that do not spend `repeat`, missed runs | verified | `test_cron_failures_vs_main` and properties `test_cron_failures`, `_occurrence`, `_schedule` pass. Formal `cron_occurrence` and `cron_failure` behave as expected. Replay c84ef16384 is RED at HEAD. |
| C3 | `cronjob` tool and prompt: the agent creates and edits jobs; time zones | verified | `test_cron_tool_vs_main` and `test_cron_prompt_vs_main` pass. |
| C4 | Pre-run scripts, monitors, blueprints, suggestions, inbox | verified | `test_cron_script_vs_main` passes. Integration `test_cron_blueprints` and `test_cron_inbox` (in intA) pass. |
| C5 | Delivery through the gateway | verified (local) | e2e `test_cron_gateway` passes. Live platforms not checked. |

### Kanban

| # | Capability | State | Evidence |
|---|---|---|---|
| K1 | Board CLI (53 verbs) | verified for a subset; the rest built-unverified | `test_services_kanban_verbs_vs_main` (9 verbs by `proofs.toml`) and `test_store_boards_vs_main` pass. Copied homes: `kanban list` and `kanban stats` match 15 of 15. Bare `kanban boards` answers not built. |
| K2 | Dispatcher, claims, dependencies, workflow rules, workers | verified | Property `test_services_kanban_dispatch` and integration `test_kanban_*` (acceptance, cards, events, ownership, profiles, workers) pass. Formal `kanban_dispatch` (1,085,886 states) and `kanban_claim` behave as expected. |
| K3 | Notifications and subscriptions, triage, specify, decompose | built-unverified | Code in `store/kanban_notifications.py`, `kanban_triage.py` and `kanban/triage.py`. I found no comparison test with `main`. |

### Existing homes (copies only)

| # | Capability | State | Evidence |
|---|---|---|---|
| H1 | Display commands on all 15 profiles across the 3 homes | verified | 534 of 554 pass. Every command in the read battery exits correctly. |
| H2 | Resume, continue, compaction and session search on stored history | **partial** | 1 of 16 cases pass where `main` passes; 15 are refused by the endpoint check (A13). |
| H3 | Read commands leave the home unchanged | intentionally different, in part | The rewrite's read commands created 53, 5 and 5 files and modified 15, 2 and 3: config upgrade `.bak` copies, `backups/config/*.good.*`, a `kanban.db` backup before upgrade, and an `installs/` stamp. `main`'s read commands created 81, 9 and 6 files and deleted 632, 4,007 and 1,152 (its own cleanup). The config upgrade is in REASONS. The good-copy-on-read is an open item (`_refs/notes/plans/core.md`, "R4 not done"). |

### Counts by state

45 capabilities, counted from the tables above:
- verified: 30, three of which carry a caveat (A2, P3, and K1, verified for 9 of 53 verbs only)
- partial: 3 (A13, A17, H2)
- built-unverified: 3 (A15, S7, K3)
- stubbed: 2 (A21, P2)
- missing: 6 (A18, A19, A20, A22, A23, S5)
- intentionally different: 1 (H3)
- out of scope: 0

At verb level:
- `sessions`: 13 of 25 built
- `profile`: 12 of 15 built
- `kanban`: 53/53, `cron`: 14/14, `config`: 9/9 built
- slash commands: 60 of 91 have no shared handler. Some are answered per surface (gateway, desktop RPC); judging those belongs to the CLI audit.

## Historical-fix replay evidence

Method: you cannot literally revert one of `main`'s commits in a fresh code base. Each replay mutates the rewrite's equivalent guard and shows that a named test goes red. All the records predate the Codex phase (2026-12-11).

| Package | Fix SHAs recorded | Source (reported) | Re-run at HEAD (verified) |
|---|---|---|---|
| agent | 5 (c1b4b62a49 twice, 50e93f23f2, 837acdc91d, a7800e13f5, 7dc796463d) | `_refs/tmp/agent2/r4/replay/*.txt`; `plans/agent.md:391-404` | a7800e13f5 RED |
| store (search, lineage, catalog) | 10 (product 2b: 65cca66545, d1771114ed, 9825cd7b1e, 653a95f9fa, 76b55a4679; core5: 41eaac0771, 033c9f1baa, 5e0384bcda, 10403e9e52, 15b0786ecf) | `_refs/tmp/product/replay/`, `_refs/tmp/core5/replay/` | 7 RED; 033c9f1baa stale (the guarded line is gone) |
| store and kanban (core6: 956c8106a3, 9734ab0970, 6b0e0a33a9, f378a8fb3b, 10403e9e52) | 5 | `_refs/tmp/core6/replay/` | **Not on HEAD.** Their test `tests/integration/test_store_main_fixes.py` exists only on unmerged `rw/core-store` (verified: `git log --all`). |
| core (redaction, fs, config) | 11 historical (5a75ee30e4 twice, 9a4c2892b6, 714013c493, b1e452e566, 770108ef16, 4157494d2f, a62cb1a61e, 0368a44b60, e7e0de4011, dc1881825d, 757006b903) plus 3 planted | `_refs/tmp/core5/replay-cases.json` | 5a75ee30e4, e7e0de4011 and 757006b903 RED. **9a4c2892b6 stays green:** the mutated `directory` variable in `core/fs.py:301` now feeds only the `create_only`/`before_replace` path, so the replay no longer reaches the guard. |
| cron | 6 (a7702ffd76, 480722fe98, c84ef16384, 0c05be59f7, 3996bf7b3c, 42157079fe) | `_refs/tmp/cron/r3/replay/out/summary.tsv` | c84ef16384 RED; 42157079fe stale (`cron/tool/scan.py` moved) |
| profiles, kanban (on HEAD) | 0 | none found | n/a |

Do they exercise the old bug? Inferred from the diffs I read: the agent, search, lineage and cron mutations reinstate the specific faulty condition. For example, a7800e13f5 lets a steer land after any tool row instead of only the last one. In those cases a real test fails, often a property test. Two records are weak:
- `core5` k5 cites `770108ef16`, which is the baseline head commit, not a fix.
- The three `background-*` cases are planted bugs, not history.

Overall: 15 re-run at HEAD, 12 still RED. The operator's standard is five per region. Agent, store and cron meet it on paper. Kanban and profiles have none on HEAD, and config has 4.

## Formal models

`formal/run.sh` ran with the TLC jar under `_refs/_tools`. All 15 models matched `expect.tsv`: 94 configurations, of which 40 are expected to pass and do, and 54 are expected counterexamples that each fail on the named invariant (verified, 58 s).

How the models connect to code:
- The `replay_old.py` files replay the old counterexamples against `main`'s real code. That is reported in each README; I did not run them.
- The new designs connect to rewrite code only through companion property tests. The READMEs name these by old file names: `tests/property/test_turn_pairing.py` and `test_cache_prefix.py` are now `test_agent_turn_pairing.py` and `test_agent_cache_prefix.py`. Those property tests pass.
- Nothing mechanically checks that the TLA+ "New" specs match the implementation (inferred).
- `OAuthRefreshNew_Limit` is an expected counterexample against the rewrite's own design: the known OAuth crash window, reported in HANDOFF.md.

## Gaps, ordered by user impact

1. **Resume refused after an endpoint change** (A13 and H2). Size S. In `agent/setup.py:296-303`, a session stored with a custom provider whose recorded base URL differs from the configured endpoint raises "This chat's endpoint changed. Select a model to continue." `main` resumes on the configured route. This breaks 15 of 16 copied-home session cases. It came in with `cbb551a86e`, the final commit, with no REASONS row. Decide whether this is the intended privacy guard. If it is, record it and give the user a one-step path (for example, offer the configured route). Either way, rerun the copied-home sessions battery.
2. **Missing agent workflows: `/goal`, `/loop`, `/plan`, `/moa` (run and configure), `/review`, `/refine`** (A18 to A22). Size L. About 6.2k lines and 203 commits in `main` (`git log -- hermes_cli/goals.py hermes_cli/loops.py agent/moa_loop.py`). There is no scope decision.
3. **Agent actions unreachable as terminal slash commands: `/compress`, `/branch`, `/rollback`, `/bg`, `/btw`, `/agents`** (A17). Size M. The engines and RPC methods exist. Only the shared handler table (`slash/dispatch.py:22`) and the terminal's command path need wiring and an E2E test.
4. **Session maintenance verbs (12 of 25)** (S5). Size M. These are the repair and recovery tools existing users reach for when a `state.db` is damaged or a gateway crashed.
5. **Unmerged work on `rw/*` branches.** Size S to M:
   - `rw/core-store`: five store and kanban fix guards (one of the eight dirty worktrees).
   - `rw/agent`: 26 commits not applied by patch-id. HEAD contains independent equivalents for typed assistant and tool rows and compaction on typed rows; `Session.switch` and the context-file breakdown were not checked.
   - `rw/agent-replay2`: 21 commits, including five compaction fixes as real-I/O tests.
   - `rw/agent-compat`: 3 commits.
6. **Profile distributions (`profile install/update/info`)** (P2). Size M.
7. **A cron job's session accepts ordinary messages** (A23). Size S. `main` refuses them.
8. **Replay evidence is stale and thin for kanban, profiles and config.** Size S. 3 of the 15 replays I re-ran no longer bite. Kanban and profiles have none on HEAD.
9. **Read commands write into the home** (H3: config good copies, a kanban backup on read). Size S.
10. **Bare `kanban boards`** answers "not in this build". Size S.

## Code-quality problems (operator's list)

- **Q1. Threads with no owner** (rewrite's own; `core/owner.py:195` provides `Background`). These spawn bare daemon threads instead, with no owner and no ContextVar copy:
  - `agent/delegation/child.py:240`
  - `agent/delegation/calls.py:363`
  - `agent/review/runner.py:50`
  - `agent/prompt/context_files.py:47`
- **Q2. Untyped config checked deep inside** (rewrite has the problem; main's habit leaked in). Generated typed views exist (`core/config/views.py`), but `hermes.agent` still makes 46 `config.get(...)` reads with `isinstance` or `parse_*`. Examples:
  - `agent/prompt/context_files.py:36-37`
  - `agent/compaction/policy.py:52-55`
  - `agent/compacting.py:138`
  - `agent/setup.py:315-316`
  - `agent/prompt/personality.py:23,64`
  
  So there are two ways to read config.
- **Q3. The typed transcript is a sidecar** (rewrite design choice). `agent/transcript.py:122-125` keeps three parallel lists: `_messages: list[dict[str, Any]]`, `_uids` and `_typed`. The loop branches on `messages[-1].get("role")` (`agent/turn.py:380`, `:416`), and `hermes.agent` has 29 `.get("role")` sites. The byte-stable wire rows are justified for the prompt cache, but the parallel lists can drift apart.
- **Q4. Reflective probing and module paths in strings.** `slash/dispatch.py:22-55` maps names to `"module:function"` strings. `dispatch.py:85` decides "not in this build" with `hasattr(host, need)`. Both are on the operator's list.
- **Q5. A string standing in for a type.** `agent/setup.py:286` decides "custom provider" with `.partition(":")[0] == "custom"`. That is the same code path as gap 1.
- **Q6. Late imports.** I count 128 indented import lines in `hermes.agent`, 59 in core and 26 in store; the count includes `TYPE_CHECKING` blocks, so it is approximate. Example: `agent/setup.py:313` imports `titles` inside `title()`.
- **Q7. Broad catches.** agent 14, core 15, cron 7, store 4, kanban 3. Most are commented boundaries. `agent/memory.py:212` logs and swallows memory-provider hook failures, which matches `main`.
- **Q8. Hot JSON keys in a JSON column.** `_usage_anchor` lives inside `sessions.model_config` (`store/sessions.py:188,233`, `store/inbox.py:134`). This is inherited from `main`'s on-disk format and is kept for compatibility, so it is acceptable here.

## Open questions

- Is the endpoint-change refusal (gap 1) the intended privacy rule? If so, why is there no REASONS row, and what single action restores the session for the user?
- Were `/goal`, `/loop`, `/plan`, `/moa`, `/review` and `/refine` deliberately left out? No decision is recorded.
- Should `rw/core-store` and `rw/agent-replay2` be merged, or are they superseded?

## Not checked

- Live providers and real sign-ins. All turns used scripted or loopback providers.
- Performance on long histories. The real homes are sliced to about 80 sessions per root, and the host load was 20 to 28, so timings are not comparable (rewrite medians: `sessions list` 0.28 s, `config show` 0.37 s). `bench.json` is reported only.
- Tests not run: `test_agent_titles`, `test_agent_side_question`, the persistence crash and concurrency tests (S7), kanban notification and triage, the `test_cli_repl_vs_main` terminal comparisons, the full suite.
- The TUI's handling of `/compress` and similar commands: concluded from reading code, not from a TUI session.
- The `config check` differences on copied homes: 14 of 15 differ from `main`, cause not inspected.
- Whether every item of `rw/agent` round 5 has a HEAD equivalent.
- The copied-home `turn` battery (network namespace and fake provider). Not run, for time.
- macOS and Windows behaviour of profile paths and locks.
