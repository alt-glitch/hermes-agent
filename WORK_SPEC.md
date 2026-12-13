# Hermes rewrite work specification

Read [GOAL.md](GOAL.md) first. Own the rewrite through a shippable v1.0. Deliver working, reviewable changes along the way. The first milestone below is a useful daily workflow, and the remaining work covers the rest of the product. Before declaring completion, reconcile the [v1.0 release review](#6-v10-release-review) against the actual build.

## 1. Take over the existing work

The integration checkout is `/home/dev/workspaces/hermes-agent` on `rewrite/first-principles`. The original product is local `main` frozen at `770108ef16` in `../_refs/hermes-baseline`. Read it and its Git history for behavior and intent. Keep it unchanged. Older notes sometimes call the integration checkout “main”.

The last audited implementation was `beefe6c19f`. Treat this section as a dated recovery guide, not live status.

1. Check `git status --short --branch`, `git worktree list`, `git branch --no-merged HEAD --list 'rw/*'` and the latest commits. Read the private local `.hermes/rewrite-audit/HANDOFF.md`, `worktrees.txt` and `failures.tsv` if available. Consult `../_refs/notes/QUEUE.md` from the end and the relevant subsystem plan under `../_refs/notes/plans/`. Verify claims against the tree.
2. Preserve uncommitted and untracked work before integration. Eight drafts were found under `../_refs/wt2/` in `cli-sess`, `core-store`, `gateway-parity`, `imports`, `terminal`, `terminal-old`, `tools` and `tools-media`. Both terminal drafts edit the same file. Inspect overlapping commits and diffs before taking changes. Leave unrelated worktrees intact.
3. Resolve the interrupted services integration. The detached trial at `../_refs/tmp/trial`, commit `ecf0591ea5`, includes services `bc42134f90` and follow-up fixes. Ten JUnit files under `../_refs/tmp/shards-s3` record 4,532 passes and 71 failures. The earlier `d29e819d56` run had 86 failures. Six cases changed from passing to failing across different revisions. Reproduce them on the actual parent `beefe6c19f` and trial under comparable conditions. Distinguish regressions from timing, stale assertions and intervening changes. Review the implementation against section 2 before integrating any part of it. Preserve later commits on the integration branch.
4. Follow the first workflow below. Inspect `rw/product` at `804b690eb3` for a lost title match during pagination, `rw/agent` at `ca4568dd80` for typed compaction and resume, and `rw/desktop` at `66f0e3dfea` for UI and E2E work. Verify each candidate in context. Branch names and old “ready” notes alone are insufficient evidence.

Work locally in the checkout and its companion `../_refs` workspace. Commit small verified changes. Do not open a PR or trigger hosted CI. Only the overall lead pushes, and only integrated commits, to the `rewrite/first-principles` branch of the operator's fork. Keep personal prompts, credentials, profile material, raw logs and screenshots containing user data out of Git. Treat the copied homes under `../_refs/hermes-homes/` as read-only. Make independent scratch copies before testing, isolate `HERMES_HOME` and prevent delivery to real accounts. Use synthetic data in committed tests.

## 2. Design from the references

Before a substantial change, describe the user action and the failure being prevented in a few sentences. Inspect how the relevant reference handles it, including callers, types, exceptional paths and tests. Check the original with `git log -S`, `git log -L` or blame when intent is unclear. Identify the comparable pattern to adopt and where Hermes needs a different decision. Record significant choices in [DECISIONS.md](DECISIONS.md) with concrete file or commit references. Keep routine decisions lightweight.

These are local starting points under `../_refs/repos/`. See `../_refs/REFS.md` for the wider collection. Read them as design examples. Write Hermes' own implementation.

| Design question | Read first |
|---|---|
| How should a Python agent represent a turn, dependencies, streaming and compaction? | `pydantic-ai/pydantic_ai_slim/pydantic_ai/_agent_graph.py`, `inspect_ai/src/inspect_ai/agent/_react.py` |
| Where do conversation history, cancellation and cache stability live? | `pi-mono/packages/agent/src/agent-loop.ts`, `oh-my-pi/packages/agent/src/append-only-context.ts`, `deepseek-harness/packages/compaction/` |
| What is the smallest clear public interface for a client or a boundary? | `httpx/httpx/_client.py`, `pydantic/pydantic/type_adapter.py`, `anyio/src/anyio/_core/` |
| Who owns a database write, indexes and migrations? | `datasette/datasette/database.py` around `execute_write_fn`, `sqlite-utils/sqlite_utils/db.py`, `llm/llm/migrations.py` |
| How should a plugin load, access capabilities and shut down? | `home-assistant-core/homeassistant/config_entries.py`, `llm/llm/plugins.py`, `hermes-official-plugins/`, `hermes-tern/` |
| How do we render rich, streaming transcripts and keep scroll position? | `t3code/apps/web/src/components/chat/ThreadTimeline.tsx`, `t3code/apps/web/src/components/ChatMarkdown.tsx`, `t3code/apps/web/src/hooks/useIncrementalTimelineEntries.ts` |
| Where do Electron lifecycle and IPC responsibilities belong? | `electron/lib/browser/ipc-main-impl.ts`, `deepseek-harness/apps/desktop-host/`, `opencode/packages/desktop/` |
| How does a terminal organize messages, navigation and rendering? | `opencode/packages/tui/src/routes/session/`, `opentui/packages/core/`, `hermes-opentui/`, `terminal-control/` |
| How do we lock, update and recover a runtime? | `uv/crates/uv-fs/src/locked_file.rs`, `uv/crates/uv-lock/`, `cpython/Lib/tempfile.py` |

### Review the code as a maintainer

- Follow a change from input to persistence to presentation. Locate the owner, valid states, transitions and error paths. Validate untrusted inputs once at boundaries. Model meaningful alternatives with explicit types. Keep simple functions simple.
- A new process outcome should require a change to the owning model and deliberate handling by interested views. A second registry of outcomes, a regex over a status string or unrelated state flags are signals to reconsider the design. Keep legacy decoding at the storage boundary.
- Prefer ordinary imports, direct calls, cohesive packages and explicit dependencies. Localize necessary lazy loading to documented entry points. Measure its benefit before adding indirection. Revisit existing dynamic imports, broad catches, globals, deep runtime checks, duplicated queries and unowned tasks as the work reaches them.
- Reuse dependable SDKs and UI libraries. Investigate the fixes that motivated a dependency before replacing it. A custom parser, editor, transport, renderer or scheduler needs a specific unmet requirement and equivalent behavioral evidence. Dependency counts carry little weight.
- Use the current Python 3.14 environment with `uv`, Ruff and `ty`. Keep strict TypeScript across main, preload and renderer. Use the existing Bun, tsrs, oxlint, oxfmt and just tooling and the pnpm packaging workflow. Respect runtime pins and release-age checks.
- Treat smell counts, file sizes, coverage and timing as clues. Review actual code. Avoid hiding debt by moving it to another package, loosening a baseline, deleting a difficult comparison or special-casing a benchmark.

## 3. First usable milestone

Demonstrate an existing user's workflow end to end. Start with the smallest failing case and work through the real core, storage, protocol and UI. Use scripted providers and local services for repeatable runs.

| Exercise | Observable acceptance |
|---|---|
| Open each copied home, discover and switch profiles, inspect status and configuration | Existing sessions and settings remain accessible. No cross-profile reads or writes. Explain any migration or backup. A second open is safe. |
| Search a long history, page past a title-only match, open a result and resume it | No dropped or duplicate sessions. Desktop, terminal and gateway agree on identity and lineage. Resume retains model, attachments and context. |
| Send an image and text, stream a response, approve one tool and refuse another, then compact and resume | Attachments and notices remain distinct. User text cannot become a system notice. Each call gets exactly one outcome. Past cached context stays stable except at intentional compression. |
| Delegate work and start a background command. Complete one, stop another, disconnect and restart | Child sessions remain navigable. Exit status, interruption, timing and output agree across clients. No duplicate completion, lost cancellation or orphaned work. |
| Relaunch desktop and return to the conversation | Transcript, code highlighting, math, editor state where persisted, folder access and navigation behave as intended. Compare with the original desktop at matching sizes and inspect interactions as well as screenshots. |

Provide a reproducible local way to try this milestone with disposable data. Report any missing step explicitly. Continue to the remaining release work.

## 4. Complete the product

Use the original feature inventory, actual behavior and historical fixes together. Close each gap with an implementation and evidence, or a documented scope decision. Keep core and desktop work moving together.

| Area | Required result |
|---|---|
| Agent, models and tools | Preserve provider routing, sign-in and refresh, prompt and tool snapshots, streaming, memory, checkpoints, delegation, approvals, session rules, MCP, skills and supported execution backends. Defer prompt-affecting changes until the next conversation unless explicitly applied with `--now`. Exercise interruption, compaction and recovery. |
| Profiles and persistence | Keep config behavior in `config.yaml`, secrets in `.env` and established credential stores. Preserve SQLite formats, FTS, locks, migrations and crash recovery. Verify the old product can reopen upgraded data where supported. Document any downgrade limitation. |
| Electron desktop | Match the Portal redesign on `main`, including onboarding, sessions, settings, capabilities, bots, rich input, transcripts, native menus, tray, permissions, update and folder opening. Test fresh starts, restarts, multiple windows and failure states against the real core. |
| CLI and terminal | Preserve deterministic output, help, flags, exit codes, noninteractive commands, piping and scripting. Replace duplicate interactive paths after proving the unified UI handles their workflows. Exercise long histories, resize, paste, keyboard navigation, search, process and delegation views. |
| Gateway and services | Cover platform adapters, bots, delivery and deduplication, cron, kanban, webhooks, backup, browser, speech and voice. Test reconnects, retries and restart with real protocols and controlled peers. |
| Plugins | Provide a public API with typed capabilities and a clear lifecycle. Exercise representative ports including Hermes Tern. Show how incompatible installed plugins are diagnosed and how authors migrate. |
| Runtime and distribution | Keep `pm` first class. Verify install, lock, repair, update, isolated extras, atomic generation activation and rollback. Preserve Linux, macOS, Windows x64 and ARM64 packaging, Docker and Nix. Identify native checks awaiting hardware or signing access. |

Keep [intentional differences](contracts/intended/REASONS.md) separate from baseline snapshots. Changing internal APIs is expected. A lost end-user capability requires an explicit scope decision. The exceptions in [GOAL.md](GOAL.md) apply throughout.

## 5. Evidence and release criteria

### Prevent regressions as changes land

- For a material fix, reproduce the failure on the affected revision and run the same check on the fix. Keep a regression test that exercises the user action. If reproduction is unavailable, record the missing evidence and keep the issue open.
- When a shared contract changes, find its callers and test the affected clients together. Check upgrade, interruption, retry and recovery paths where relevant. For example, a change to profile credential resolution must preserve how listing, cloning and diagnostics handle profile isolation and redaction.
- Assign new failures and lost coverage to an owner in the [release worklist](RELEASE.md). Investigate flaky tests, unexpected skips and new quality violations. A focused retry establishes only that case's result. Record the original failure until the affected suite passes on an integrated revision.
- Have another reviewer check sensitive changes and changes to assertions, fixtures, exclusions, suppressions or baselines. Require a reason and evidence that the checks still detect the defect. Never relax a check to make a failing build pass.
- At stable integration points, run the affected suites together. For release, verify all applicable suites against the same candidate, report each area separately and keep unrelated work moving while failures are repaired.

### Gather evidence

- Compare the same user action on the frozen original and rewrite. Check outputs, resulting files, database state, provider requests and UI interactions as applicable. A matching help page proves the help page alone.
- Mine real fix history for generative tests using Hypothesis and fast-check. Replay historical failure mechanisms in isolated copies and show the tests catch them. Aim for every recurring bug class. For a substantial subsystem pass, use the operator's proof checklist in `../_refs/notes/operator-slop-list.md` including five historical fixes where available, branch coverage and three shuffled runs for leaks. Explain gaps. Avoid implementation-coupled unit tests. Record any justified exception.
- Model critical state transitions and check bounded invariants. Distinguish expected counterexamples, recovered defects and unresolved limitations. Exercise the implementation through integration and E2E tests as well.
- Profile real bottlenecks and compare equivalent work on the same machine and data. Report user-visible latency and the reasons for tradeoffs. Count source using the same scope on both revisions. Never claim a size win for missing functionality.
- Run checks on the commit being reported. Inspect skipped comparisons and failures. The commands below are starting points for this host. Use a fresh results directory for every full run.

```bash
.venv/bin/ty check src --python .venv/bin/python --extra-search-path sdk/python/src
.venv/bin/ruff check src --select F,I001,TID251
PYTHONPATH=src:sdk/python/src .venv/bin/python scripts/lint/py_types.py --check
just check
bash formal/run.sh
results=$(mktemp -d ../_refs/tmp/rewrite-suite.XXXXXX)
.venv/bin/python scripts/test/shards.py --wrapper "$PWD/../_refs/n.sh" \
  --main "$PWD/../_refs/hermes-baseline" --homes "$results" --jobs 8
.venv/bin/python scripts/parity/ledger.py --check --results "$results"
```

Run the relevant desktop, terminal, contract and copied-home checks separately. Inspect [the parity ledger](PARITY.md) against the tested commit before regenerating it. Report each area as proven, built without comparison, failing, missing, intentionally different or out of scope. Keep a separate view of user workflows. Equal-weight row counts cannot estimate overall completion.

**Release requires** evidence for in-scope user workflows, no unresolved regressions, clean maintainable implementations, verified data compatibility, passing applicable checks and a tested installation and recovery path. List unverified platforms and remaining limitations plainly. Keep a short running record of what changed, why, reference patterns used, checks run, results and next work. Report progress by area periodically. The final handoff should include reproducible commands, measured results, intentional differences, plugin migration, known limits and an explicit “Not checked” section.

## 6. v1.0 release review

The user reaffirmed the full v1.0 scope on 12 December 2026. Passing the current suite and demonstrating section 3 establish a working milestone. Continue implementing the remaining workflows in section 4. When reporting progress, show which previously unavailable user actions now work alongside test counts.

The following gaps were visible at `8cd85e4cc7`. Use them as concrete regression cases and check the rest of the inventory too. Recheck current behavior before changing anything. A disabled placeholder, an unconditional unsupported response, a help page or a matching screenshot alone leaves the action open.

| Check in the release candidate | Where to look first |
|---|---|
| Launch a fresh home and a copy with `hermes.desktop.agentShell.v1=false`. Both should open in Portal and stay there after restart. Check existing profiles, history, projects and unrelated preferences. | Desktop `app/services.ts`, `app/app.tsx` and appearance settings |
| Open Bots in Portal, create and use a bot and a group chat, then reopen after restart. | Desktop `shell/portal/chats-panel.tsx` and bot controls |
| Import a profile, connect a gateway, choose a working folder, use the files and terminal panes, rearrange panes and open updates. Confirm each action reaches the backend and has the intended effect. | Desktop `shell/portal/stage.tsx`, `shell/portal/status-bar.tsx` and the profile controls |
| Use voice, invoke a skill from a conversation and move a Kanban card under the board's workflow rules. Exercise refusal and recovery too. | `src/hermes/rpc/handlers/capabilities.py` and `automation.py` |
| Repeat initial setup, upgrade, repair and recovery with disposable homes. Check representative plugin ports, platform delivery and actual packaged launches. | Sections 3–4, the services trial, `src/pm`, `packaging` and the platform and plugin comparisons |

For desktop visual review, use `main`'s `apps/desktop/src/app/redesign`, its Portal components and `apps/desktop/docs/images/redesign-*`. Compare rendered Portal screens with [the original captures](contracts/desktop/golden/routes-portal) at matching sizes, themes and states. Inspect interaction and accessibility differences alongside pixels. Classic captures are historical. Move unique workflow tests to Portal before retiring Classic coverage.

For each area, identify the tested revision, original behavior, comparison or E2E result and outstanding differences. Reconcile stale inventory rows with evidence in both directions. Review skipped and expected failures for hidden product gaps. Keep unsupported hardware checks explicitly unverified. If an in-scope workflow is still missing, report the build as incomplete and keep working. Only a user decision changes product scope.
