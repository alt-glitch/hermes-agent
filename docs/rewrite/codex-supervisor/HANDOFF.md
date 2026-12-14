# Hermes rewrite handoff · 12 December 2026 IST

**The rewrite boots and has a real core. It is still a development build.** Claude stopped at its five-hour usage limit at 02:38 IST on 12 December. Its active agents stopped too. No Claude process was running at inspection. The next integration was tested in a separate checkout and never merged. Eight worktrees still contain edits outside Git history.

The branch to continue is `rewrite/first-principles` at `beefe6c19f`, clean and 1,740 commits ahead of local `main` at `770108ef16`. The notes sometimes call the integration branch “main”. In this document `main` means the frozen original. All paths below are local. No source, branches, worktrees or real user profiles were changed by this audit.

## What you asked Claude to build

The full revised brief is [input 06](prompts.md). Your subsequent corrections define the product more precisely.

| Inputs | What to carry forward |
|---|---|
| 03, 05–06, 18–20, 29–30 | Author a fresh system with the shipped user experience as the contract. Recover intent from Git history. Reconcile conflicting ownership and fix accidental behavior. Record exceptions with evidence. Claude initially tried refactoring in place, then restarted from a clean slate at `d68741675d`. |
| 06, 41–42, 46, 82 | Existing homes, profiles, databases, search, config and sessions must keep working. Compare against disposable copies of the three supplied homes. Keep command output, flags, exit codes, tool schemas and disk formats exact. There is some latitude for prompts to the model. Backward readability by the old app after new writes was Claude’s proposed default, with no separate explicit answer on downgrade support. |
| 06, 47, 77–80, 85 | Preserve profile isolation and prompt-cache stability. Model messages, images, notices, tools, sessions, approvals, delegations and processes as typed data with one owner. A process exit, interruption or failure should mean the same thing to the model, desktop, terminal, gateway and plugins. Make search fast on actual histories. |
| 54, 64–67, 71, 73–80 | Code quality is a product goal. Give future contributors good patterns to follow. Parse data at boundaries, make state transitions explicit, own background work, avoid ambient globals, reflection, silent catches and brittle text parsing. Counts locate trouble. Review the design behind each count. Prefer mature libraries and idiomatic Python 3.13/3.14 and strict TypeScript. |
| 34, 59, 73–77, 82 | Core and Electron desktop are the priority. Preserve desktop structure, appearance, interactions, opening any folder, the bots plugin and rich editing, math and highlighting. Clean markup and Tailwind classes may be reused. The new desktop and core may ship together on a redesigned protocol. |
| 55–60, 85 | Preserve scripted commands. Bare interactive `hermes` should open one excellent TUI replacing the two old interactive paths. Redesign is allowed. Stress long transcripts, process views, delegation and session switching. The later clarification keeps this in scope. |
| 35, 38, 42 | A clean plugin API break is deliberate. Port representative plugins including Hermes Tern. Preserve user workflows without carrying forward imports into private internals. |
| 06, 29, 34, 51, 72, 82, 87 | Keep runtime management, providers, gateway, platforms, automation, packaging and cross-platform support. Drop the deprecated web dashboard. Defer encrypted Matrix, docs and CI work. ACP is frozen. Claude took the optional-skills clarification to mean keeping installation functional while excluding the 141 individual files from the count. |
| 06, 13–14, 50, 68–69, 77–79, 83, 86 | Stretch goals are 100× speed, half the source, historical bug classes guarded by properties and critical invariants formally checked. Show real baselines, limits, regressions and comparable denominators. Use realistic integration and E2E checks. Prefer small local commits, no push or PR. Give progress by area. The original Claude workflow used Opus at high effort, with concurrency adjusted over time. |

My reading of the release bar is that a daily user can bring an existing profile, resume work, find old sessions, use tools, delegate and run background work across clients without losing features or data. The same underlying event must produce consistent behavior in every client. A small tree or a high test count alone cannot establish that.

## What landed and where to read it

- The new Python tree is in [src/hermes](../../src/hermes) with [runtime management](../../src/pm) separate. Start with [architecture](../../ARCHITECTURE.md), then [the integration log](../../decisions.tsv) and [intentional behavior changes](../../contracts/intended/REASONS.md). [DECISIONS.md](../../DECISIONS.md) is useful for the baseline. Some commands and early scope there are stale.
- The examples you raised have concrete implementations. Read [typed message parts](../../src/hermes/agent/conversation/parts.py), [notice policy](../../src/hermes/agent/notices.py), [process states](../../src/hermes/core/background.py), [delegations](../../src/hermes/core/delegation.py) and [session queries](../../src/hermes/store/queries.py). The RPC layer generates [TypeScript contracts](../../packages/wire). A collision that dropped same-named types was fixed at `b5f0710711`. Client adoption is incomplete.
- [OpenTUI](../../apps/tui) opens on bare interactive launch. The [launcher](../../src/hermes/cli/commands/tui/__init__.py) still has fallback paths for flags and classic usage. The [desktop](../../apps/desktop) foundation has landed. Rich UI libraries are present. Desktop parity and the bots experience still need verification.
- The [plugin SDK](../../sdk/python) and [four plugin directories](../../plugins) include Hermes Tern, Home Assistant, Spotify and the experimental subscription provider. The old hook inventory cannot by itself assess the deliberately redesigned SDK.
- [Compatibility notes](/home/dev/workspaces/_refs/notes/plans/compat.md) report 435/435 reads completed on copies, 329/435 matched the original, and 14/14 provider turns passed in an earlier round. These are historical measurements. There are still doctor, configuration and home-related failures. Use disposable copies until migration and write behavior are verified.

## What I verified on the current branch

The CLI returned version and help successfully with Python 3.14.9. The following checks used an isolated temporary home. The notice tests needed loopback sockets, which the initial sandbox blocked. The rerun used the project's import mode to distinguish two test files named `test_store_queries.py`.

| Check | Result |
|---|---|
| RPC contract, notice integration, session-query integration and property tests | 111 passed |
| [Formal results](formal.txt) from `WORKERS=4 bash formal/run.sh` | All 15 models matched expected verdicts in 45 s. Includes intentional counterexamples and the known OAuth crash window. Model checking is bounded. |
| `ty check src` with SDK path, Ruff F/I001/TID251, `just typecheck` | Passed |
| `scripts/lint/boundaries.py`, `scripts/lint/slop.py --check`, `scripts/parity/ledger.py --check` | Passed. These check structure and existing thresholds. |
| [Python type metrics](type-check.txt) from `scripts/lint/py_types.py --check` | Failed. 32 counts in nine packages exceed baseline. The regular type checker passed. |
| `scripts/metrics/loc.py` | 379,186 tracked source lines vs 2,299,893 recorded on the original. Many features remain missing, so the final reduction is unknown. |

[Fresh CLI benchmarks](bench.json) used `scripts/metrics/bench.py` and the existing `b.sh` and `n.sh` wrappers with each checkout's own Python and `hermes` launcher. Seven alternating fresh processes per side after warmup, separate temporary homes reused within each side, warm page cache, zero command errors. Medians measure launch to exit. They say nothing about model speed or large histories.

| Command | Original | Rewrite | Ratio |
|---|---:|---:|---:|
| `--version` | 165.4 ms | 25.9 ms | 6.4× |
| `--help` | 321.5 ms | 35.4 ms | 9.1× |
| `config path` | 320.8 ms | 96.6 ms | 3.3× |
| `sessions list` | 461.5 ms | 114.9 ms | 4.0× |

## Recovering the interrupted run

The [queue](/home/dev/workspaces/_refs/notes/QUEUE.md) ends while the services merge was being tested in [the trial checkout](/home/dev/workspaces/_refs/tmp/trial). The last Claude notification says the shell task did not report completion. Its aggregate log is empty, and shard 4's text log ends at 100%. All ten JUnit XML files parse and the RUN file identifies `ecf0591ea5`, which contains the current tip plus services `bc42134f90` and follow-up fixes. The totals below come from those files, not a new full run.

| Saved run | Passed | Failed | Errors | Skipped | Expected failures |
|---|---:|---:|---:|---:|---:|
| [Earlier stack](/home/dev/workspaces/_refs/tmp/shards-stack2) at `d29e819d56` | 4,366 | 86 | 0 | 38 | 23 |
| [Unmerged trial](/home/dev/workspaces/_refs/tmp/shards-s3) at `ecf0591ea5` | 4,532 | 71 | 0 | 38 | 25 |

[Failure comparison](failures.tsv) shows 65 failing in both, 21 turning green including 15 setup comparisons, and six newly red. These concern multiline paste, cron delivery, stored-chat lookup, browser vault compatibility, redaction timing and TUI flag handling. Other changes landed between runs. Reproduce against the exact parent before attributing failures to services. The biggest remaining groups are 28 doctor checks and 21 old interactive CLI comparisons.

### How much is done

The [committed report](../../PARITY.md) was last updated at `28964173c6` using earlier results. Its 307/6,003 figure predates the terminal inventory and scope cuts. I ran the ledger's inventory and judgment code in memory without changing the tracked ledger or thresholds.

- The current branch lists 5,912 in-scope rows and marks 3,069 absent, including 1,067 of 1,605 desktop items, 284 commands, 653 flags and 485 config entries. Some detectors miss behavior or count the same missing command through its flags.
- [The trial inventory](services-parity.txt) with its matching saved results has 417 proven, 2,668 built without proof, 10 failing comparisons, 2,800 absent and 17 intentional differences. Another 187 are out of scope. The 7.1% proven figure measures comparison coverage. Each row has equal weight regardless of effort. No real-home report was passed into this calculation.
- The historical bug ledger attributes 1,307 of 32,567 fix commits to clusters named by properties. That measures traceability. It does not establish that all of those regressions have been replayed.

## Where to resume

1. Preserve the draft changes first. [Worktree inventory](worktrees.txt) lists the outstanding trial and current-generation worktrees. The eight dirty ones are `cli-sess`, `core-store`, `gateway-parity`, `imports`, `terminal`, `terminal-old`, `tools` and `tools-media`. Both terminal drafts touch `apps/tui/src/run/app.ts`. The repository has 155 worktrees overall and 32 local `rw/*` branches with commits outside HEAD. Many overlap or contain superseded experiments.
2. Recheck the six newly red cases on the current tip and trial under the same conditions. Review services before integrating. Run a full comparison suite on the actual integration commit, then refresh the parity report with matching results.
3. Review `rw/product` at `804b690eb3` for the title-only search pagination fix, `rw/agent` at `ca4568dd80` for typed compaction and resume, and `rw/desktop` at `66f0e3dfea` for further UI and E2E work. These are outside the current branch. The [product catalogue](/home/dev/workspaces/_refs/notes/plans/product.md), [desktop plan](/home/dev/workspaces/_refs/notes/plans/desktop.md) and [audit](/home/dev/workspaces/_refs/notes/plans/audit.md) explain the outstanding work.
4. Prove a usable path through a copied profile, session search, resume, tool execution, delegation, cancellation, restart and desktop restore. Prioritize the desktop gaps and ensure both clients consume the same process and delegation states. Keep the [design checklist](/home/dev/workspaces/_refs/notes/operator-slop-list.md) beside these changes.

**Not checked in this audit.** Full suite on HEAD, live providers, real-home migrations, desktop visual equivalence, interactive terminal behavior, native installers, signing, macOS and Windows. I did not resume development or merge any work.

## Prompt provenance

[Readable prompts](prompts.md) and [JSONL](prompts.jsonl) include 73 prompt submissions and 15 interface controls, in order with repeats intact. I selected 85 history entries for this exact project path and recovered three additional user messages from the [Claude transcript](/home/dev/.claude/projects/-home-dev-workspaces-hermes-agent/2e577760-9248-4602-aff3-b233c5b21442.jsonl) at lines 6795, 7010 and 15866. I matched queued messages against the export, expanded seven paste references from five cache files and one inline paste, and excluded automatic task notifications, tool results, compacted summaries, generated skill text and agent instructions. One transcript line (38754) contained 1,127 NUL bytes. No readable user message was left unmatched. Deleted or never-recorded content cannot be recovered. These files contain private context and are stored locally under the Git-ignored `.hermes/rewrite-audit/` directory.
