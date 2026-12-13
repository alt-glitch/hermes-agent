# Decisions

The decision trail for the first-principles rewrite on branch `rewrite/first-principles`.
The row-by-row log is `decisions.tsv` (one row per decision, append-only). This file is the
readable summary: what was decided, why, and where the evidence is.

The original code is commit `770108ef16`. Every "before" number below was measured on a
frozen checkout of that commit.

## 1. Definition of done

The current [goal](GOAL.md) and [work specification](WORK_SPEC.md) define acceptance.
The user clarified that idiomatic, maintainable code modeled on the reference projects
comes before speed targets. Keep measuring equivalent workflows and investigate
regressions. The earlier D2 and D3 targets are stretch goals.

### Original checklist for historical context

| # | Predicate | Check |
|---|---|---|
| D1 | Every user-facing contract captured from the original code is reproduced | `scripts/contracts/capture.py check --hermes <rewrite>` prints `PASS` |
| D2 | Source lines are at most half of the baseline | `scripts/metrics/loc.py` source row ≤ 1,149,946 |
| D3 | Each measured hot path is faster, with the limiter named | `scripts/metrics/bench.py`, alternating runs, both trees |
| D4 | Every mined bug class has a property test that fails on a broken variant | `tests/property`, the `*.prop.test.ts` suites |
| D5 | Every modeled invariant passes TLC, and each counterexample found in the old code is replayed against it | `formal/run.sh` |
| D6 | The product boots and its integration and end-to-end tests pass | `just test` |

Use the commands in [the current verification plan](WORK_SPEC.md#5-evidence-and-release-criteria)
for this checkout. Report outstanding gaps with their evidence.

## 2. Baseline

### Lines (tracked files, `scripts/metrics/loc.py 770108ef16`)

| Kind | Lines | Files |
|---|---:|---:|
| source | 2,299,893 | 8,115 |
| test | 2,817,900 | 13,698 |
| docs | 472,899 | 1,573 |
| data | 338,504 | 3,440 |
| total | 5,929,196 | 26,826 |

Largest source areas: `apps/desktop` 818,175; `hermes_cli` 371,329; `agent` 182,859;
`gateway` 155,042; `plugins` 90,220; `scripts` 89,465; `tools` 87,054; `ui-tui` 86,368;
`optional-skills` 66,965; `web` 59,113; `persistence` 57,468; `tui_gateway` 55,789.

Product Python is 1,233,331 lines, of which 842,888 are code, 151,723 docstrings and
80,028 comments (measured with `ast` and `tokenize`).

### CLI cold start (median of 7 alternating runs, warm page cache)

| Case | Baseline | Note |
|---|---:|---|
| `python -c pass` | 10 ms | the interpreter floor on this host |
| `hermes --version` | 175 ms | |
| `hermes --help` | 357 ms | |
| `hermes config path` | 378 ms | |
| `hermes sessions list` | 499 ms | |
| `hermes gateway status` | 933 ms | |
| `hermes status` | 1,249 ms | |
| `hermes prompt-size` | 2,637 ms | builds the system prompt and tool schemas |

The machine was loaded (load average 4.9 on 24 threads) when these were taken. The final
table is re-measured on a quiet machine with both trees alternating.

The ceiling for a Python entry point is the interpreter floor: `--help` cannot be more
than about 35 times faster than 357 ms while it starts CPython.

## 3. How parity is proven

The old test suite (2.06M lines) imports internal modules and patches them, so it cannot
judge a restructured codebase. Parity is proven three ways instead:

1. **Contract snapshots** in `contracts/`, captured from the original code by running
   only the `hermes` command (`scripts/contracts/capture.py`): the `--help` text of every
   command, the output of deterministic commands, the SQLite schema, the home layout.
2. **Model-facing snapshots**: the system prompts and `tools[]` arrays the original code
   renders, and the provider wire payloads.
3. **Differential runs**: generated inputs go to the same function in both trees while
   the baseline checkout is available.

## 4. Architecture decisions

`ARCHITECTURE.md` is the target shape. The decisions behind it, each with the evidence
that forced it.

| # | Decision | Evidence | Principle |
|---|---|---|---|
| A1 | Every concept is parsed once at the boundary into a frozen type. The rest of the code takes the type. | History mining found the same concept read by many parsers that disagree: home identity 15, profile name 5, path containment 6, endpoint URL 11, boolean coercion about 20, process liveness 4, tool-call pairing 9. About 190 recurring bug classes trace to this. | boundary-discipline, make-operations-idempotent |
| A2 | A stdlib-only kernel `hermes_core` sits under everything (home, paths, fs, proc, clock, scalars, config, endpoint, text, redact, log, platform). Imports point down only, checked by a lint. | The old tree has upward imports everywhere: storage reads CLI config at open (about 315 ms), `pm` imports about 22 app modules, three servers import the CLI entry module as a library. | laziness-protocol |
| A3 | `tools[]` and the system prompt are frozen when a conversation starts. A tool that appears later is reached through `tool_search` and joins `tools[]` next session. | The cache rule is the product's first principle, and an MCP `list_changed` notice rewrites `tools[]` mid-conversation today. | derive-dont-sync |
| A4 | One `Transcript` type owns the rule that each tool call has exactly one result. | Nine separate repair passes exist today, and the repair is not idempotent (counterexample AC2). | derive-dont-sync |
| A5 | A tool is a data row with a lazily imported handler. A CLI command is a data row with a lazily imported handler. | Building `tools[]` imports 38 modules in 1.4 s. `--help` builds 73 parsers and imports 810 modules in 357 ms. | laziness-protocol |
| A6 | One process identity (pid plus start time) and one lease type serve every lock, marker and claim. | Liveness is judged by pid alone in the update marker, cron lease, kanban claim and token lock, each with a reproduced or suspected counterexample. | make-operations-idempotent |
| A7 | Config is written only through one read-modify-write under a cross-process lock. The schema is one data table. | 6 of 60 parallel config writes were lost on the old code. The defaults are 3,000 lines of code today. | serialize-at-boundaries |
| A8 | The old tests are not ported. Verification is formal models, property tests mined from history, and integration tests that run the real product. | 9,292 old test files; 16% drive real behavior; 464 imports in the gateway exist only so test patches resolve. | prove-it-works |
| A9 | The old updater's import surface (605 names) is served by one mechanism, owned by one module. | Installed copies update by running old code that imports names from the new tree mid-update. | migrate-callers-then-delete |

## 5. Product decisions taken by the lead

| # | Question | Decision | Why |
|---|---|---|---|
| P1 | Both desktop shells or one | Keep both | The classic shell is user-selectable, so it is a shipped feature. |
| P2 | `web/` dashboard, deprecated in 0bcab1caa6 | `hermes dashboard` stays. A dashboard feature is removed only when the Webapp offers the same feature. | 48 server routes are called only by `web/`, so a blanket delete would remove features. |
| P3 | Termux packaging | Keep | It ships today, although it is outside the four named platforms. |
| P4 | `scripts/whatsapp-bridge` | Move beside the WhatsApp adapter | It is product code, not a script. |
| P5 | Late MCP tools | See A3 | Cache rule. |
| P6 | Translated copy stored as TypeScript code (98.6k lines) | Move to one JSON file per locale, key type derived from `en` | Three sources of truth today. No string changes. |
| P7 | Legacy RPC methods (268) | Keep a method when a client in this repository or the user docs uses it, cut the rest | The wire is a contract only where something speaks it. |

## 6. How the work is organised, and the change of method

The first attempt refactored the original code in place with eighteen subsystem leads.
After two rounds the main branch was 0.25% smaller (2,299,893 to 2,293,741 source
lines) against a goal of half: every lead kept the old call shapes alive for its
neighbours, so nothing could be deleted. The operator then set the bar plainly: a full
rewrite from first principles, where nothing but the end-user experience stays and
every module, test and type is authored fresh, with `main` as the only code reference.

So the branch was emptied (commits `cc13958c26` to `d68741675d`): all original code
and tests were deleted, and what remains is the new package under `src/hermes/`, its
tests, the golden contracts, the formal models, and content users or the model see
(skills, locale strings, documentation text, assets, the plugin catalog).

What was kept from the first attempt is what was written new during it: the kernel
(`hermes.core`), the formal models, the contract harness, the bug-class reports and
the surveys of `main`. Its in-place branches are set aside as `old/*` and are not used.

Leads now write packages fresh in worktrees under `/home/dev/workspaces/_refs/wt2/<id>`
on branches `rw/<id>`, at most six at a time. The progress measure is the contract
check's `MATCH: n of 497` line. It read 450 on the emptied tree (all 444 help pages
and 6 command outputs).

The golden files are exactly what `main` produces and are never edited. A deliberate
difference goes in `contracts/intended/` with its reason in
`contracts/intended/REASONS.md`.

## 7. Sections filled in as the work lands

- Conflicting systems and how each was reconciled
- Misaligned features fixed toward their intent
- Bug classes mined and their property tests
- Formal models, invariants proved, counterexamples found in the old code
- Deleted files and directories
- Broken plugin contracts
- Justified unit tests (none so far)
- Final before and after tables

### Search across page boundaries

A user paging through search must see the same conversations, once each and in
the same order, as a single large page. The examples from `804b690eb3` expose
ties and deep pages. As in Datasette's `datasette/views/table.py` and
`tests/test_row_keys.py::test_pagination_visits_every_row_once`, apply the
cursor with the complete ordering key before limiting the query. Hermes can
reuse its message-search ordering for title hits because a missing message
already sorts by (0, activity, id). Keep the original query fingerprint.
The search property now compares the entire sequence as well as membership.

### Takeover and compatibility checks, 12 December 2026

The eight drafts are backed up locally as binary patches and untracked
archives with their parent IDs. The terminal drafts touch different methods
of the same file. Their originals remain in place.

The comparison used fresh exports of `beefe6c19f` and `ecf0591ea5`, the same
Python 3.14 environment and separate test homes. The six cases were selected
from the saved JUnit differences against `d29e819d56`.

| Case | Parent | Trial | Finding |
|---|---|---|---|
| Multiline paste | Fail | Fail | The last screen differs by the generated title. Timing still needs investigation. |
| Stored gateway chat, cron delivery, redaction cost | Pass | Pass | No reproduction in this paired run. |
| Browser vault interchange | Pass | Fail | Both the trial and original require an expiry. Commit `85ac1bdbfe` checks complete items and rejection without writes. |
| TUI with a model | Fail | Fail | The unimplemented-command assertion predates the launcher at `efe81fc634`. |

Keep the trial separate while reviewing its other services. Its lint allowance
increases are excluded. For profile recovery, `43f389f347` uses the bytes
already parsed to avoid a second read racing an edit. Like Home Assistant's
`homeassistant/helpers/storage.py`, inspection and persistence are separate
decisions. See original `de2d6a1b93` for the reason to retain recovery copies.
At the RPC boundary, `074d11cdaa` extends `312ffb8e7c` to the late server as
well as the reconnecting client. Both use `Home.mkdir`.

The offline `scripts/compat/homes.py` read and profiles run used three
independent scratch copies per side, omitting six links pointing outside
the copied homes. All 50 profile steps matched. Configuration path, show,
profile list and five-session listing each matched on all 15 profiles.
After `e0dc320fe5`, all 15 status invocations completed within the expected
exit codes. Fourteen outputs still differed, including provider and Web
rows. One memory status output differed. These runs include startup
migrations. They do not prove downgrade or cross-profile isolation.

On synthetic homes, the two Electron shells passed eight checks covering
profile lifecycle, opening a search result outside the initial list, a tool
turn and restart. Run `just desktop renderer-e2e 'a profile is created|resume after the app restarts|search finds a chat|send, stream reasoning'`.
The 15 bounded models matched their expected verdicts with
`WORKERS=4 bash formal/run.sh`, including the known OAuth crash counterexample.

### Resume, compaction and tool outcomes, 12 December 2026

- An original CLI can reopen a locally created session (`bffa857b19`).
  The saved route wins over a changed default, while an explicit model
  selection still wins over the saved one (`1d4c745b47`). Switching providers
  drops private endpoint overrides. Original usage counts require a matching
  fingerprint of the whole priced prefix (`6b66152492`).
- `239e07c5ad` carries the typed message and its ID through compaction.
  Looking up the ID by text reassigned a repeated request to an older turn.
  The regression uses seven identical requests. An edited user row with
  stale parts remains literal even when it begins with `[CONTEXT SUMMARY]:`.
  See Pydantic AI's compaction checks in `_agent_graph.py` and oh-my-pi's
  `append-only-context.ts` for the protected history and explicit replacement.
- All 14 comparisons in `tests/differential/test_agent_compaction_vs_main.py`
  passed in synthetic code workspaces. A prior run crossed UTC midnight
  and the original CLI changed its start date. Another changed coding posture
  mid-session. Both tripped the unchanged prompt assertion on the original.
  Use an isolated directory with a project marker for each run. Three
  shuffled runs of 75 agent checks (seeds 1241, 2101, 3121) passed with
  coverage.py branch measurement enabled. Combined statement and branch
  coverage was 88% across conversation, compaction, compacting and transcript.
- Like Pydantic AI's `BaseToolReturnPart.outcome`, a tool result records
  how it ended. The approval gate owns denial. The RPC event and history
  share a single mapping. Older rows without an outcome report `end: null`.
  Test with `tests/e2e/test_rpc_{conversation,approvals}.py` and the desktop
  renderer test “a refused command stays refused after restart” in both shells.
  The cross-server crash test waits for streamed text so the server being
  killed has consumed its own scripted response.
- A provider can reuse a call ID in a later reply. The terminal pairs results
  within the assistant reply that made each call, as OpenCode's session
  group view associates tools with their message. The regression showed
  a past refusal on a later successful command. Both now render correctly.
- After building the desktop and renderer, run
  `.venv/bin/python scripts/compat/desktop_history.py <redacted-home> ...`
  on Linux with unprivileged user namespaces and Xvfb. Use offline copies.
  The helper stages the history database and display preferences, pins and
  renames one conversation, redirects its provider and working directory,
  and gives each shell a fresh copy with only loopback networking. All six
  runs across the three copied homes reopened history, requested permission
  before removing a scratch directory, sent text and byte-identical PNG
  data to a scripted provider, and reopened the same chat after killing
  Electron and its backend. The mac sample has only scheduled sessions.
  This check excludes live credentials, plugins, delivery and original
  provider connectivity. For synthetic data, use the renderer test filter
  `-t 'pick up history'` without setting DESKTOP_UI_STAGED_HISTORY.
- Desktop search used the first 50 message hits and lost older title-only
  matches. The portal agent group and classic results now each own a single
  profile's cursor, following original fix 4a79620898 and the load guard in
  t3code's BranchPicker.tsx. Changes of profile or query get a fresh store.
  Both Electron tests first failed to offer a second page. Both now show
  49 message matches and two title matches exactly once, then open an older
  result of another query. The search property tests cover overlap and retry.
  The three chat-search captures still differ from the original by 1.124%
  to 1.824% of pixels. The result rows agree in the accessibility snapshots.
  Disabled controls elsewhere include Bots, profile import, layout and voice.
- The terminal now consumes the same conversation hits as the desktop.
  A search belongs to its filter, like OpenCode's dialog-session-list.tsx
  resource. Down at the end loads the next list or search page. The view
  takes ConversationHit directly. It uses the server's code point offsets,
  so literal >>> text, tabs and emoji no longer shift highlights.
  The pseudo-terminal test first displayed zero matches for a title outside
  the newest 200 conversations. It now pages in both modes, crosses a
  title-only boundary after hit 50 and opens the intended older chat.
  `just check` passed 155 desktop and 73 terminal checks.
- The process registry now masks checkpoints, retained results and foreground
  spill files even with live masking off. Synthetic keys reproduced both
  leaks. See original 6d12650ab6 and terminal_backends/process_registry_results.py.
  The tool and RPC read the same retained result, keyed by its parent
  conversation. The reader never adopts a PID or replays a notice. Live
  values win on overlap. The original fields stay in place, with additional
  launch details, output counts, consumption and completion time. For old
  results the file modification time approximates completion. The existing
  seven-day, 64-result retention limit applies. A fresh RPC server initially
  returned no jobs. Both exit 3 and a user stop now round-trip exactly.
  The combined tool, property, differential and RPC run passed 42 checks.
- Compaction's three duplicate text readers now share markers.py at the
  boundary with historical rows and incoming text. Replaced eight declared
  pattern uses with six, leaving typed summaries and stubs on the normal
  path. The declaration check, 80 shuffled checks (seed 7013, 88% combined
  coverage in the measured modules) and all 14 original comparisons passed.
- Delegations now keep the link to the child's session and each finished
  result on the existing resume record. OpenCode's core/tool/plugin/subagent.ts
  also gives a child a session identity across follow-ups. Hermes keeps the
  original call and subagent ids. Reading the indexed children of a chat
  neither claims a completion nor renews the right to continue. Records
  predating this change lack the exact outcome and stay out of this view.
  A new server went from listing zero children to matching the live tree,
  including timing and transcript. The agent, RPC and original comparison
  run passed 43 checks excluding the known budget-warning comparison.
  Thirteen focused checks cover follow-ups, joined children, stopping and
  credential masking. Crash recovery before a child records its end still
  needs separate coverage in this view.
- Desktop draws the conversation's jobs above the composer, following the
  original chat/composer/status-stack. SessionActivity in the wire client
  keeps live changes ahead of late list replies and discards responses
  from an older connection. The new Electron scenario timed out waiting
  for the finished process before this change. Both layouts now show the
  output, exit code, stop source, elapsed time and child transcript after
  restarting both app and server. Eight Electron workflows passed with
  scripted providers. The local check passed 156 desktop and 73 terminal
  tests after exporting process history through tools.exec.
- The terminal shares the desktop's SessionActivity. Ctrl+B or /ps opens
  jobs, k stops the selected running job, Tab switches to children and
  Enter opens a child's transcript. The first pseudo-terminal run typed
  k into the composer. A real terminal and backend restart now retain
  both outcomes and navigate to the child. Thirty selection positions
  stayed on the intended job through other completions and new arrivals.
  Replaced the two preview-only value declarations with the generated
  contract. Updated the demo fixture for tool ends and rendered the gallery.
  History and model menus share one filtered selection. Local checks passed
  156 desktop and 75 terminal tests.
- A toolset enabled and disabled again preserves the user's earlier opt-outs
  in both settings formats (210dc0546f). The setup offer precedes launch
  checks in an unconfigured home (efe81fc634). Both paths are covered.
  Doctor now checks the route the agent will use when a custom endpoint
  owns a built-in name (30f6ef354c). The local checks passed 28 routing
  and diagnostics cases and 26 launch and setup cases.
- Replaying the eighth file read at a 64k window shows how a longer recall
  fence moves the cut (035f00351e). Both compressors retain the same rows
  for each format. The 65k run compares every request and memory hook.
- After a tool turn, clients were showing different context counts. Following
  pi-mono's agent-loop.ts end event, the agent publishes the transcript's
  occupancy with TurnEnded, before another turn can change the measurement.
  It shares the first valid reading and subsequent row prices with /context.
  The CLI no longer accumulates a second list of rows. RPC reports the same
  reading without adding a billed call. The original terminal also charged
  storage flags (contracts/intended/REASONS.md). The RPC test first saw
  10 instead of 85, then passed along with 20 other checks including the
  original agent comparison, prompt lifecycle and conversation tests.
- MCP servers can finish discovery just as their connection closes.
  Following HTTP Core's connection pool, discard a closed connection
  before assigning work. Following the original tools/mcp/handlers.py
  retry rule, retry only a write that had not started on a dead child.
  A response lost in flight still has an uncertain outcome. Discovery
  alone cannot reset the rapid-drop budget (#62212, f1df0aa01b).
  Before the fix an EOF could repeatedly announce a ready server, a
  pre-dispatch failure retried the dead child, and the sixth short drop
  immediately restarted it. All three now pass in the 44 local MCP tests.
  TLC checked 2,624 states in the updated connection model and reproduced
  the three expected counterexamples in the old model.
- The classic CLI now uses Session.redirect for busy corrections
  (original 34d0de80e6). The model received one correction and stayed in
  the same turn. Seven scripted terminal comparisons passed including
  approval, clarification and steering. Three exit and redirect replays
  also passed. Ctrl+C during streaming or a question and the missing
  skill secret prompt still need work.
- A deep TMPDIR broke OpenSSH's control socket, and two homes connecting
  to one target received the same connection. Use CPython's TemporaryDirectory
  to give each backend one short, private directory with explicit cleanup.
  This keeps reuse within that backend. Reconnecting a different backend
  pays for a new handshake. The original also guards socket length and
  distinguishes forwarded names (terminal_backends/ssh.py, a30c61b3fd).
  Three failures became four passes with a local sshd, including two homes
  with different environment grants. The wider execution run passed 43.
- MCP reload now drains the old transport before starting a replacement.
  Even an unanswered initialize has a session the owner can close. This
  follows the separation of registry updates and transport close in
  httpcore/_sync/connection_pool.py. The stalled-server test saw two
  children alive before c1c0e870f3 and one afterwards.
- A second test observed a write after reloading a read-only tool list.
  Apply the consuming profile's current filter at dispatch, like the
  trust check in the original tools/mcp/handlers.py. Keep prior tool
  schemas pinned in the conversation. Cache new ones only for the
  discovery and settings used to build them. The blocked write never
  reached the test server, reads continued and reload needed no restart.
  MCP property, integration and comparison checks passed 66/66.
- Approval cost (TS02, informed by 8781002e9f). Compute an executable's
  argument values once. Limit retained launcher suffixes to 32 using
  the existing parser refusal. Tests guard both sides of the limit.
  Before the change 8x as many repeated variable references took 33x
  the Python calls and jumps. Keep the original timing bounds alongside
  the operation count, including 50 ms at 4 KiB. Three seeds passed both.
  For 800 repeated env launchers, best of five thread CPU measurements
  fell from 23.5 to 3.2 ms and peak traced Python allocations from
  11,470,619 to 664,754 bytes. This measures the detector alone. The
  wider approval comparison and gate run passed 28/28.
- Desktop spawn tree. Reproduced the missing control in both layouts.
  Follow the visibility rule from ac30353148 (#75505) inside one profile.
  Group the window's open conversations by profile and follow typed
  parent links. Keep completed results for the viewed chat and show
  running work from other chats in the same profile. The overlay returns
  to the original chat when closed. A shortcut in chat avoids enabling
  the original status bar's hidden-by-default shortcut. Four real
  Electron runs covered opening a live delegation, its answer, and a
  restored child after backend restart. Inspected both layouts. Desktop
  tests passed 158/158. Live child steering, stopping and per-file and
  token details in this view still need work.
- Approval and MCP tests passed 74/74 in each of three shuffled runs.
  The slash report comparison also passed with a long temporary path
  after matching the original cli_session_mixin.py word wrapping.
  Full Python run 035f00351e had 4,483 passes, 24 failures, 34 skips
  and 23 expected failures. This predates the session meter, reloading
  and terminal fixes above. An interrupted rerun has no verdict.
- Worker interruption. A stop between the first running event and entering
  the child turn still sent a model request. Give each child a Cancel
  before announcing it, including its schema retry (cf4c6c324a). The
  regression saw zero child requests after the fix. Keep only started
  workers in the parent's registry, as in CPython threading.Thread.start.
  The tree owns the call id and timestamp. The ledger owns delivery.
  33 delegation tests passed with one existing budget warning comparison
  marked expected failure. A second seed passed all 20 integration and
  property tests after 5ba0fe4980.
- Child controls (7c297c3c8d, e5fb31bb10) use the same cancellation and
  steer operations as delegate_task, scoped by chat, run and child. The
  parent remembers a successful request id even after the child exits.
  This receipt lasts for the live parent. A fresh backend cannot restart
  a child from an old request. 126 server checks passed after adding
  late-retry coverage. Eight real Electron workflows passed in the two
  shells. In the terminal agents panel, k stops and s steers. Reuse the
  composer with a separate draft bound to the worker selected at edit
  time, including when history arrives late. All three PTY workflows
  passed. Local just check passed with 158 desktop and 78 terminal tests.

- A scheduled turn now has one result from execution through delivery.
  The failure carries its own explanation, so the status in executions.db
  and the error in jobs.json follow the same decision. A courier failure
  stays separate, as in main cron/scheduler.py finish_completed_run.
  A runner crash retains the manual request and execution ID. Verified
  124 cron checks and a crash through the scheduler, SQLite, job file and
  local test courier in tests/property/test_cron_failures.py.

- Approval scans only need the literal pass when the input changes or
  the parsed commands contain quoted data, including nested scripts.
  The full run caught a slow 4 KiB redirection case. The repeat run went
  from 7.3 to 3.8 ms on this host and function calls halved. Kept the
  work and time bounds. All 28 approval checks passed, and 6,974 local
  comparisons with the previous scanner agreed on every finding.

- A thread-follow probe must leave an unused route available. Cache labels
  only once a chat is admitted. Check both literal IDs and suffixed labels
  against the stored origin. For the one-time Slack move from main
  gateway/session_recovery.py _adopt_legacy_slack_entry, preserve the DM
  fallback while checking the old address and excluding live routes.
  Four regressions failed before the change in test_gateway_keys.py.
  All 33 gateway checks passed, including the original gateway's stored
  chats and two boots, with four SDK warnings.

- Resolve Bedrock's shared files against the supplied home before looking
  up a cached botocore session. Its ConfigValueStore override preserves
  the implicit default when the host selected a different AWS profile.
  Both cases read the host region before the change. Verified the region
  and fake credentials across profile switches locally. 163 provider
  checks passed, with one expected failure for a message rewriting hook.

- Insights uses the original partial index when present, with the unpinned
  read for older snapshots covered by main tests/agent/test_insights.py.
  Decode each assistant call once for both tool and skill totals. The
  overview and longest session now share one positive elapsed time rule.
  The original guard in agent/insights.py:225 missed the separate longest
  session calculation at line 377. Three failing cases now pass with
  all 15 integration and original comparison checks.

- Config loading resolves each environment variable once per source so a
  cache hit reproduces the configuration the first caller saw. Resolve
  numeric YAML aliases at each scalar use to preserve model names such as
  3.10. Reject a reference to an unfinished collection before saving a
  recovery copy, while allowing completed anchors. This protects the
  fallback in main hermes_cli/config.py:1966. The migration preview and
  writer also share the browser environment and path rules for v52.
  Four regressions reproduced. 293 checks passed and five explicit
  config migrate cases still returned exit 69.

- Stopping a stream keeps its visible words and message ID. Stopping after
  tools closes each call before adding the hidden assistant placeholder.
  Follow main agent/turn_api_call.py:176 and conversation_loop.py:345 for
  replay. Repetition detection preserves distinct batch rows and excludes
  unfinished reasoning from the checkpoint. Before the fix both terminal
  comparisons failed and resumed requests lost partial work. Verified the
  stored SQLite rows and the next provider request, including the hidden
  marker after cancellation. Both terminal scenarios passed twice.

- The full run at 0ff1a85f found two delegated stops where the parent
  received the provider's hidden marker. A turn now returns its own last
  visible work on interruption. A child no longer guesses it by reading
  backwards through replay rows, which could also include an older turn.
  Verified both stop paths and session resume. 44 passed, with the known
  difference in child budget warnings still open.

- RPC keeps validation locations as keys and indexes until an error
  occurs, as in pydantic/docs/errors/errors.md:223. Render quoted map
  keys when dot notation would be ambiguous. Keep a nested error when
  the only other allowed value is null. Reject nonfinite JSON numbers
  before dispatch, including overflow, and do not echo malformed request
  IDs. Ten failing cases now pass, including a second request over the
  same stdio connection. All 142 selected checks passed.

- Explicit config migration now uses the same locked pass and MCP review
  as startup. It handles unstamped profiles, reports version refusals,
  and asks about keys and enabled skill settings after releasing the lock.
  The optional key descriptions and prompts come from main
  hermes_cli/config_defaults.py, selected by ENV_VARS_BY_VERSION.
  Config show and migrate share the skill catalog's roots, file walk and
  manifest parser. Unlike main's line-by-line trimming, normalization
  preserves multiline values and checks the parsed bindings. Regression
  tests caught a backup made after trimming. It now retains the original
  bytes. Five skipped comparisons reinstated, 241 checks passed.

- An HTTP stream can close while sending headers, before TurnStarted is
  read or the event iterator even runs. Apply the ownership rule from
  main gateway/platforms/api_server.py:554 to queued requests too. The
  live registry matches the exact request under the lock that promotes it.
  The API releases its subscription and capacity once even if no frame
  was read. Reproduced a leak of two active subscriptions after one client
  left. Both queue orderings now pass. 80 checks passed and per-turn
  session instructions remain an expected difference.

- Setup must disable terminal echo before offering the key prompt.
  Main hermes_cli/secret_prompt.py:130 enters raw mode first. The rewrite
  displayed the prompt before changing modes, so an immediate paste could
  be visible or discarded. A real PTY exposed this at the prompt write
  and also reproduced corruption of a multibyte character. Decode complete
  characters before masking. Windows uses Python 3.14 getpass. Thirteen
  Linux checks passed including the first request to a local provider.

- In the classic prompt, Ctrl+C leaves the title derived locally from the
  opening line. Main's agent/turn_finalizer.py can still send that line to
  the title model after cancellation, and its next repaint can show either
  title. Avoid a fresh provider request on stop. A later answered turn can
  still name the chat. The PTY comparison checks both the local title and
  the number of requests, and verifies any upgraded title against the
  original provider log. It also checks the timer that main sometimes
  duplicates over the welcome banner during a cancelled question.

- A looping reply must not drive a retry, a tool or the next turn.
  Follow main agent/repetition_guard.py and agent/turn_final_response.py
  for the two different thresholds. Check capped fragments individually
  and judge the completed answer after joining continuations. A normal
  batch with distinct rows can share a long prefix. Each streaming field
  gets a separate bounded window, including the two reasoning fields that
  chat providers sometimes mirror. Deliver one copy to the display and
  retain the original signed fields for replay. The client closes the
  stream and reports a terminal finish before dispatch. Tests exercise
  interleaved tool calls, late loops, ordinary batches and the original
  command's notice, exit status, request count and usage report.

- A dropped tool call carries its ID and name for recovery, with no
  arguments to dispatch. Compare pydantic-ai _agent_graph.py:1443 for
  checking the call identity against the finish reason. Main
  agent/chat_completion_helpers.py:3193 also rejects a missing argument
  stream or a loop that happens to end with valid JSON when no finish
  arrived. Confirmed empty calls and intentional repetitive writes still
  work. The formerly failing continuation now tells the model which
  tool was interrupted. All 41 selected checks passed.

- MCP discovery and tool execution now share a session-owned hub.
  The missing connection was also identified in rw/tools 4eaa72ee31.
  Its process-wide cache keyed only by home could couple two chats with
  different working directories or environments. Following the resource
  lifetime of Session.resume, register cleanup on open and transfer
  ownership to the session on success. The cost is a separate connection
  per chat. Plugin manifest servers pass through the same config screening,
  and an explicit profile entry wins. Initial discovery starts only the
  selected servers. Six end-to-end checks include two simultaneous chats
  in separate directories and verification that each child exits with its
  owner. All 80 selected MCP, plugin and session tests passed.

- Text fetched by web, browser and MCP tools needs the external-data
  warning from main agent/tool_dispatch_helpers.py:445. The earlier
  rw/tools draft 18395a8e3d checked the transcript call name, which
  can be the generic tool_call bridge. Carry the resolved name out of
  dispatch. Prepare model text and multipart results before adding a
  trusted budget notice. Keep programmatic reads and events unchanged.
  The resumed MCP photo test now compares all requests and stored rows,
  and 2,136 text and picture cases match main's wrapper including its
  warning about incomplete results.

- A saved Kanban opt-in makes board skills discoverable across a profile.
  Resolve saved platform lists through the existing toolset table, as in
  main tools/kanban_tools.py:36. Leave actual tool permissions scoped to
  the selected platform. Two skill listings on the offline profile copies
  omitted entries before this change. All 60 checks across 15 profiles
  now match, covering skills, gateways, boards and limited session lists.
  All 44 generated and targeted CLI comparisons passed.

- A skill that needs a key asks through the existing local secret prompt
  in the CLI, terminal UI or desktop. Recheck the profile file under its
  lock after input so a concurrent save wins. Skip optional entries and
  leave messaging platforms on the local setup hint. Keep the key icon
  visible while typing. Main masks even the prompt glyph. Replays compare
  the raw terminal bytes and model traffic for both versions. In Electron
  both shells save a synthetic key, show a blank second field and skip it.
  Use the same runtime setting restrictions in the CLI, desktop settings
  and skill prompts, including mixed case on hosts that fold names.

- Treat terminal.env_passthrough and docker_forward_env as requests for
  third-party names. Main's terminal_backends/env_passthrough.py rejects
  Hermes credentials even when named explicitly. A real bash child here
  received profile and provider keys before the fix. Filter both lists at
  terminal policy construction, including config key pointers, references,
  case variants and numbered pool entries. Config commands and the filter
  share the same environment settings catalog in core.config.

- Keep skill grants with the conversation. A manifest can request
  third-party keys from the active profile's .env. Forwarding arbitrary
  inherited shell variables requires an explicit terminal grant. The
  loaded values stay stable until the conversation closes, including
  the masks for an earlier job's output. Local shells, live Python
  kernels, Docker and SSH pick up new grants without losing working
  state. SSH fixes SendEnv on connect, so the next grant uses another
  private socket. The first loopback test reproduced a missing key
  when it reused the original connection. Other remote backends still
  require provisioning their own settings.

- The sampled compaction comparison failed when the original wrote
  24 archives in one second and 15 in the next. The rewrite used one
  timestamp for all 39. Both sorted their lists by full path. Check
  that order before removing the clock, then compare every path and
  its multiplicity. All 61 captured requests matched on replay and a
  fresh sampled conversation passed.

## Measurement checkpoint at 8cd85e4cc7

Compared with 770108ef16 on the same host, offline, using each build's
own launcher and separate empty profiles. One warmup, then seven fresh
processes per side per command, alternating. Medians include startup.
The median of the nine successful ratios was 4.24×. These measurements
cover CLI latency only. They do not establish desktop or model speed.

| Command | Original ms | Rewrite ms | Speedup |
|---|---:|---:|---:|
| `--version` | 177.4 | 26.5 | 6.70× |
| `--help` | 354.5 | 37.3 | 9.50× |
| `config path` | 356.1 | 101.5 | 3.51× |
| `profile list` | 373.6 | 107.4 | 3.48× |
| `sessions list` | 508.5 | 120.0 | 4.24× |
| `cron list` | 386.7 | 121.8 | 3.18× |
| `skills list` | 429.8 | 131.3 | 3.27× |
| `status` | 1017.7 | 167.8 | 6.07× |
| `gateway status` | 892.8 | 125.3 | 7.12× |

At this checkpoint `prompt-size` exited 69 on all seven attempts. An
early exit took 26.8 ms against 2,429.5 ms to build the original prompt.
The benchmark now suppresses ratios on any failed sample and exits
nonzero after writing the results.

The same scripts/metrics/loc.py rules count 2,299,893 source lines on
the original, 379,186 at handoff and 382,296 here. Test lines rose
from 500,957 at handoff to 504,409. The rewrite still has gaps in
capabilities, so the raw line difference overstates the savings for
equivalent work.

### Offline prompt report

`hermes prompt-size` now measures the prompt and tool list that the builders actually emit. The skill index returns each entry alongside its text so diagnostics need no second frontmatter parser. The original's `hermes_cli/prompt_size.py` simulates a platform without marking the process interactive. Keep session-only tools gated during inspection. Both processes must see the same runtime directory (otherwise one includes the computer-use driver). The documented notice wording changes the stable block by 184 characters and 182 UTF-8 bytes on both comparison fixtures. With that difference accounted for, the reports match for CLI and Telegram, including toolset and skill costs. The 68 focused tests passed. Seven alternating offline launches per side in a common empty working directory took 2,270 ms and 302 ms median respectively (7.5×). The earlier error-exit timing is discarded.

### Bot Chat ownership

Selecting an agent should find the same conversation after compression, a side chat, or a restart. The original Desktop's `plugins/hermes-bots/canonical-chat.ts` and fixes #91791, #92042, #130980 and `b9f6e12ced` explain why recency, cached session ids and a page of history can each lose a conversation. Follow the storage behavior of `persistence/sqlite/conversation/_store/titles.py` on main. An explicit archive releases the title and keeps the conversation available in Archived, even though older user-guide copy says it stays hidden. Automatic cleanup preserves the title.

Use the existing profile writer as in Datasette's `database.py::_execute_write_fn`. One immediate transaction resolves the unique title, folds legacy segments to the root, and recovers or creates the conversation. Cron and Desktop share that operation. Keep client routes scoped to the owning backend as in t3code's `threadRoutes.ts` and its tests. Only creating an agent should submit an introduction. A click on an existing profile must never spend a model turn.

First checks covered two independent writers, a newer side chat, restart and five archive cases. Nine tests passed including the cron gateway comparison against main and actual delivery. The six storage tests passed again after giving read-only lookups a consistent snapshot.

## Shared host and Desktop workflows, 12 December

- Agent creation reached the new profile before the shared host’s next scan. Both shells failed. Follow main’s `gateway/host_attach.py`, `11ff2c978c` and `db3f202099`. As with uv’s `uv-fs/src/locked_file.rs`, the second starter must check ownership. A verified running host can take over. Still wait for a healthy endpoint for that profile and reject parked profiles. The regression opens two distinct endpoints on one PID. Transport, workspace, profile and contract checks passed 151/151. Following `03ae72c0c8` and #91827, only a new bot receives a welcome turn.
- Main fixes `2680cbbb50`, `72e3f32e1d` and `57cfd5c764`, OpenCode’s desktop `main/files/index.ts` and t3code’s `ThreadWorkspaceDialog.tsx` informed the folder picker. Choose the deepest enclosing project. A chat’s working folder is independent of Home and survives restart. Reject invalid paths and busy changes. Exercise the next tool’s actual working directory. Keep PTYs mounted across tab changes. xterm v6’s Unicode 11 addon needed its proposed API enabled in both shells. File saves compare the expected contents at the canonical path before writing. This catches stale previews, with no claim to exclude unrelated external writers during the final write.
- Main’s `plugins/kanban/dashboard/plugin_api.py`, t3code’s `Sidebar.tsx` and Datasette’s `execute_write_fn` informed card moves. Validate policy against the stored card, run and worker. Stop a displaced worker only after commit. A board change checks the user’s last view under the board lock. Dispatch still needs a production caller.
- Main’s profile router, `6e7eafc7e8` and `5d9ce70cd6` informed identity edits and portable archives. Follow OpenCode’s `renderer/platform/files.test.ts` for picker cancellation. Desktop shares CLI staging and credential rules. An exported unquoted credential placeholder can be invalid YAML. Only in staging, replace bare masked values with empty strings if this makes the document valid. Preserve the input archive. The two-shell transfer test uses real main handlers and supplies only native dialog choices.

### Offline Tern installation and session ownership

Upstream `hermes-tern` at `36190fd` launches one Node module and negotiates the Tern Surface Protocol before connecting to Hermes. Keep that boundary. The new pane uses the pinned Tern SDK 0.2.0 and the same `@hermes/wire` client, history and transcript model as the terminal UI. The profile's gateway owns the conversation and its live work. A pane attaches with a fresh ticket and registers only its five Tern variables against the displayed session. A second pane checks for a live viewer before claiming crash recovery.

`src/pm/environments/bundle.py` starts with `git archive`. A Python installation and a fresh archive both need the frontend without a JavaScript toolchain. Ship the generated module and license notices with the port. `bun --no-install apps/tern/build.ts --check` verifies the checked-in bytes against the sources, including the generated wire contract. The wheel carries each port and catalog under its own environment's `share/hermes-agent`. An offline wheel installation into a disposable target resolved `hermes-tern` by name and reached the real terminal check.

The PTY test uses the native SDK's framed handshake and streamed Markdown operations, a real profile gateway and a scripted local provider. It checks a first prompt, quit, resume, and a second prompt from a fresh Git worktree as well as an ordinary folder. Keep session worktrees on exit while detached work and future turns can still need them. A native Tern window and platform-specific rendering remain unverified by the PTY test.

### Profile identity and automatic descriptions

The original profile deletion protection (`1501a338c3`, `hermes_cli/profiles.py`) looks for active backends. A name alone does not establish which installation owns a process. Two independent homes with a profile called work reproduced a false refusal to rename. Use the backend's home, working directory and selector with the same path expansion as startup. Retain the conservative name check when the process environment is unavailable. Running backends are left alone. The integration test uses a real waiting subprocess and verifies that only its own profile is protected. Independent review caught relative and expanded paths in addition to absolute paths.

The old unsupported-form test predated automatic descriptions (`1c65b8e27a`, `cf26f17408`). Main's `profile_cmd.py` and `profile_describer.py` report generation failure with exit 1. The same unconfigured fixture now requires the exact missing-route error, empty stdout and identical directory contents. Successful generation and concurrent edits remain separate cases. The other unsupported commands still require exit 69.

Independent review traced 16 profile creation mismatches to the two deliberately updated plugin SDK files and their manifest. A restored comparison passed all 28 creation cases. Five isolated corruptions each failed the comparison, covering documentation bytes, an obsolete template, permissions, the manifest digest and an unrelated skill file.

## Portal and recovery, 12 December 2026

The Portal decision in `ec0b816106` removes Classic as a second destination. The migration reads old preferences under the same lock as a normal save, preserves unrelated keys and leaves damaged input available for recovery. Main's `apps/desktop/src/store/global-nav.ts` and changes `d77ded8c95`, `9e222cbfa8` informed the shared rail width and fold thresholds. Classic's gateway restart action moved to the machine controls. A setup test that selected “Connect” by prefix could click “Connections” on that rail. It now selects the enabled button inside the setup card and still requires a real conversation through the configured endpoint.

* Main's `d60507a6d5` made retry a user decision. Desktop persists the request, attachments and creation options before clearing the composer. A receipt, active turn, queue entry or saved message resolves an uncertain send. Recovery is scoped to the machine, profile and chat. The crash traces now run against the same journal as Portal (`10cb25ec49`). Isolated mutations for loss and duplication each failed on a trace containing a single press of Enter. Electron also checked restart, explicit retry and preservation of a newer draft.
* Main's `agent/context_references.py` expands a selected file on send. An earlier test incorrectly required its text to be absent after sending. The revised case (`c63a7dbea0`) requires no model stream while composing, intact reference tokens, one copy of the selected content and no content from an unselected sibling. The old no-upload assertion remains.
* A pending room post can be read by two drivers. Both issued the same paid routing request before `5a61297483`. Main's `tui_gateway/hosted_room_router_call.py` and the storage contract in `7247bd02f9` require one expiring claim per post. Following Datasette's `database.py` write callback pattern, the claim, network call and publication have separate lifetimes. The model runs outside SQLite. Publication consumes the current owner's lease with the decision in one transaction. Stop invalidates a pending decision. Two independent connections, restart after expiry and a late answer all exercised the fence. The 120-second expiry matches main. Crashes after a request leaves the machine can still incur another call after expiry.
* Main's `5707483e83` gives the owner the toolset report. The live report uses the same named selection as tool dispatch, including an explicitly empty selection. Late MCP tools can appear in the report without rewriting the model's pinned definitions. The original full-screen `/toolsets` comparison passed with expected-failure handling disabled before its exception was removed in `85a7d360fd`. The `/context` difference remains open.

### Integration evidence

At `f793fafba0`, the 8 local Python workers took 29m 27s. There were 5,841 passes, 12 failures, 29 skips and 9 expected failures. The Linux Electron run took 19m 23s with 374 passes, 10 failures and one skipped clean-install case. The previous two-layout run at `f5de1de49d` took 24m 49s for 450 cases. The suites changed. These figures measure local verification time only.

That run exposed a cold-import deadlock. A reader could enter `ruamel.yaml.error` before the package finished initializing its C extension, then compete for the constructor module. A fresh Python process pauses the first import and starts another reader. It raised `_DeadlockError` before `a60d81fb77` and returned both YAML 1.1 booleans after the fix. The cancellation fixture had also fallen behind the session acquisition signature. After `8e7d5560f4`, deliberately dropping an acknowledged interrupt was detected at claim, open and turn entry.

The test runner now verifies that selected files run and produce matching reports (`f5de1de49d`, `ee2deb0a76`, `018ffc4f1c`). The Kanban exception was removed in `8968d7cc26`. The numerical type and structure limits still report regressions. Moving imports or hiding types to lower those counts would obscure the cost and ownership decisions they are meant to highlight.

## Ownership across reconnects and restarts, 12 December 2026

At `a72beeb54e` the eight local Python workers took 32m 01s with 5,883 passes, 14 failures, 29 skips and 8 expected failures. Ten failures were terminal comparisons. Two were numerical checks. The remaining failures exposed a Matrix email label containing an internal maths marker and an embedded NUL splitting a search term. Both inputs have since been replayed against the fixes in `42c0d303f2` and `95c1584f28`. The Linux Electron run took 20m 24s with 398 passes, three failures and one clean installation skipped. The same revision passed all 15 formal comparisons, 764 local JavaScript checks, the compilers and the package boundaries. Three quantitative checks still exceeded their baselines.

On disposable offline copies of 15 profiles from three homes, all 140 commands exited successfully. Output matched on 125, with differences on 14 status reports and one memory report. Recovery and migration wrote seven additional backups. Some status differences concern provider labels that depend on a warm cache. Others include the Webapp service and plugin paths. The copies do not establish compatibility for the original homes under live services.

### Desktop

Opening tab search before the old popover finished closing could send focus back to its trigger. Resizing a filtered model list under a stationary pointer could close the keyboard menu. The original actions passed on `39ab12b59a` with 11 other Electron workflows. The third failure reproduced after a backend restart. A submission attempted without a transport left an empty composer even though the request had never gone out. Only the client can know that submission stopped before dispatch. It now reports a distinct local error. Loss of an acknowledgement or an offline retry of an earlier uncertain submission retains the original request for explicit recovery. The replay checked the two actual provider submissions. A second review caught an intervening write by another window before a delayed clear. We compare the latest saved draft when clearing it. Browser storage still cannot guarantee a transaction across two simultaneous writers.

Profile renames move the directory and rekey more than one database. The shared gateway records the directory identity and the commit phase before publishing the new name. Recovery refuses a replacement directory. An interruption can be tested on either side of the commit point. A failed SQLite commit must release its transaction too. A reader inspecting an idle WAL database can race a new writer and observe a mixture of two generations if it assumes the file is immutable. A two-table reproduction failed before the diagnostic reader used a checked private copy. Ordinary live readers continue to use SQLite's locks.

### Evidence and test changes

At `35a9136414` the 21 selected Electron workflows and 785 JavaScript checks passed. The selected Python run had 151 passes, eight failures and two expected failures. All eight failures concerned the service manager shown on WSL without an installed unit. `d8b251144b` distinguishes those two facts. The offline status tests still compare each installation's project path before accounting for its checkout.

The 100-column terminal can show the working directory at nine seconds of startup and hide it at ten. Both clients now have to show exactly the right path and spacing for their actual clocks. When a tool-free turn takes two seconds, its accounting row pays for the blank following the closing separator. Paired fast and delayed pseudo-terminal captures showed that the old comparison removed the row and the wrong adjacent blank. A forced slow turn now requires the row on both sides. A malformed timer, an extra blank, a missing gap or a tool count cannot be absorbed into this timing difference.

For model recovery the previous comparison could accept a delay associated with the wrong request. The replacement measures decisions at the first sleep of each deadline and checks elapsed time from that decision. Moving a wait, skipping it or sleeping before the decision fails. The standalone Codex refresh refusal now uses the ordinary full comparison. It failed the previous expected-error wrapper because final auth state also matched. Tests cover a later login winning against a stale rejection and preserving unrelated accounts.

The gateway treats an outage as recoverable until the operator pauses it, following the original change `45465b0d5d`. Resume resets the retry budget on the existing supervisor. The lifecycle follows Home Assistant's cancellation of a pending setup retry. A borrowed bot cannot pause the lending profile's connection. The two-adapter test failed against `35a9136414` and now verifies both the expired deadline and shutdown while paused. Independent review found that cancellation during a thread's lease acquisition could leave a bot locked for the life of the process. Both token and identity variants refused a successor before `7508d02b39`. They now admit a replacement even after a second cancellation.

## Member transcripts and restart boundaries, 12 December 2026

The original hosted-room driver resolves a member by the exact title `Group: <room_id>` and source `bot_room`. The SQLite writer reserves that row hidden before the first turn. See original commits `189e5da32b`, `31184bdc0f` and `9ea83e7f96`. A Portal screenshot exposed a duplicate after restart. The new Electron assertion saw one ordinary sidebar chat on `6516758295`. On `f2c565bca8` it saw zero and verified the hidden row in each profile. Keep the rewrite's member ID and receipts when upgrading its earlier `group_chat` rows. Refuse a title held by a visible chat or a different source. This happens when the member next participates.

The host owns the discussion limits. A peer mention can invite another round. Passing or reading a reply advances what that member has seen, including across restart. In the original `gateway/hosted_room_discussion.py` the next prompt only includes new messages from that thread. The first rewrite included an unrelated prior post and repeated the original request. The regression reproduced the extra text. It now also exhausts the five grants and verifies that Stop is still available. Two writers continuing the same observed pause share one result. A settings edit affects later posts. Continuing a paused post preserves its original route and notes.

### Integration evidence

- `a7683521c0` ran locally in eight Python processes in 31m 04s. 5,985 passed, seven failed, 21 skipped and seven had expected failures. Four terminal comparisons differed, two checks exceeded the existing quality baselines and one property found a WhatsApp link rewritten inside literal code. The full Electron run took 19m 35s. 413 passed, the pet close test failed and the offline clean-machine install was skipped. All 814 JavaScript checks passed. On disposable copies of three homes all 140 offline commands succeeded, with 125 matching outputs and differences on 14 status reports and one memory report.
- `6516758295` passed 830 JavaScript checks and 119 selected Python regressions. Two group workflows and the previously failing pet close passed. Of 20 further Electron workflows, 19 passed. Browser Pop in destroyed the window that was still answering the test driver. Both window tests now observe completion from a surviving window. The browser test also checks the exact debugger target is gone. Its earlier failure reproduced before 15 successful repeats.
- `f2c565bca8` passed 860 JavaScript checks, 122 focused Python checks and 27 selected Electron workflows including browser pop-in. The four terminal cases passed in isolation. That leaves their timing under concurrent load unresolved. On all three revisions the 15 formal comparisons gave the expected results. The TypeScript metrics, Python type metrics and structural checks still exceeded their original baselines. No thresholds were raised.
- `3bd6d79ffc` protects inline code beside a WhatsApp fence while retaining the original treatment of spans crossing a fence. Simply excluding fence markers from the inline matcher changed 13 generated cases. Protecting the local contents first preserved all 3,000 randomized comparisons and fixed the minimized counterexample.

## Context, ownership and regression evidence, 12 December 2026

### Local integration checkpoints

| Revision | Python | JavaScript | Linux Electron | Other checks |
|---|---|---|---|---|
| `00153e5ae5` | 6,079 passed, 5 failed, 21 skipped and 5 expected failures in 31m 21s | 873 passed, 3 failed | 439 passed and one skipped in 20m 43s | 8 of 11 checks green, including 15 formal models |
| `41954e43c3` | Selected cases only. 167 passed, one report comparison failed and one expected failure | 898 passed | 9 selected passed | 8 of 11 green |
| `8b81811b2d` | 6,189 passed, 9 failed, 21 skipped and 5 expected failures in 32m 16s | 915 passed | 463 passed and one skipped in 22m 48s | 7 of 11 green, including all 15 models |
| `f3ff0701c6` | 40 selected passed, including doctor, skills-lost, slash-report and slash-usage | 937 passed | 7 selected passed | 7 of 11 green, including all 15 models |

The offline read tests on disposable copies of 15 profiles in three homes ran all 140 commands successfully at both `00153e5ae5` and `8b81811b2d`. Each had 125 identical outputs, 14 status differences and one memory status difference. The latter involves an installed external memory provider. A warm provider cache explains some of the status differences. The newer run created five additional recovery backups and six timestamped copies. Preserve the distinction between a successful command and an identical result.

The Linux clean-machine test needs downloads. The original runs skipped it. On `8b81811b2d` an independent installation in a fresh Linux home with verified, cached tool archives, an offline dependency cache and a local copy of the stamped revision passed the six original assertions, including a real reply from the scripted provider. This leaves online bootstrap, other operating systems and signed distribution unverified.

### Failures and follow-up

- Three quality checks still exceed the existing limits on TypeScript lint directives, Python structure and Python types. The two Python checks also fail inside pytest. Some directives describe necessary sequencing, including one write at a time on a file handle and waiting for each transfer acknowledgement. The counts do not establish whether a sequence can be made concurrent safely. All limits are unchanged.
- At `00153e5ae5` the shell login test used a wall clock that jumped 1.54 seconds while its three-second timeout elapsed. Three monotonic measurements were 3,008, 3,006 and 3,010 ms. `686d614f87` preserves the four-second bound and process checks. Delaying the TUI header reproduced lost selection or a missing final reply four times. `78832c7e4d` passed 20 repeats and all 83 TUI checks.
- The original compressor dates each archived file separately. Crossing a UTC second changed the ordering of archive names with 121,185 identical bytes. `b3130c3262` fixes the clock in the exact comparison, compares names, sizes, hashes and references, and separately crosses a second with duplicate tool identifiers. All nine summary references and four original screenshots remain reachable. The complete 18-case comparison passed independently.
- A tool-free terminal reply can earn a timing footer on just one side of the two-second threshold. `88eb50a8e2` handles the exact duration row adjacent to the next slash command. It rejects extra spacing, missing required footers and unexpected tool counts. A separate reproduction outside the launch wrapper showed an extra unavailable computer-use toolset. The original launcher always selected an installed driver. `6270200e18` gives both sides the same runtime, with another comparison using an empty store. `ea50c544b7` follows original `5e4a2a3d24` by refusing an arbitrary driver found on PATH absent an explicit override. Private displays require the managed driver.
- Four doctor cases and the type checker at `8b81811b2d` exposed a missing ownership argument. The duplicate-credential regression failed against archived `316243248a`. The shared reader in `371865eff3` passed the isolated case and the focused home and configuration checks. At `f3ff0701c6` type checking passed and the boundary check found 14 consumers of the new ownership policy. `844b78ac7b` documents and exports that shared module beside the other profile APIs. No checker exemptions changed.
- The other three failures at `8b81811b2d` were independent. The interrupted clarification comparison now verifies which exact model requests could have supplied the visible title, preserving the interruption decision above. A delayed bot receipt reproduced observing an assistant row before its request had finished. `029bb2ea4e` waits for both terminal receipts before comparing their contents. The original resumed terminal stopped at its disk space question with 18.1 GiB free and sent only one turn. `97c31151af` explicitly declines pruning on both sides and requires successful terminal exits. All six session row comparisons passed. The low-disk question is a separate product requirement.
- Of the 21 skips, three session deletions with children now pass with the original store comparison and a mandatory implemented status at `e2416ee42b`. Six update tests need an isolated bridge fixture. The first run found stale Desktop imports, missing locked wheels and an unrelated daily Git graph refresh. After preparing the private fixture and updating the imports in `5ebea5d151`, the six checks passed with the original assertions. Nine live provider cases, a network install and one unsupported original recovery case remain separate from those runs. The remaining skip assumed that auth list and status were missing. The restored property exercises both commands against synthetic grants with an unreachable proxy and compares each original field.

### Which context is measured

The CLI uses the prompt builder’s actual file selection and block decisions on explicit inspection. See original `8ad4837eb0`, `9f5440e23d` and `62f64ae5b0`. The expanded view prices the selected toolset and skills. The ordinary slash comparison retains its strict expected failure. The clients include different system notices and the original terminal counts database metadata as conversation input. Adding an offset would obscure the request actually sent.

The provider count is valid only for the prefix the model saw and the corresponding answer. `8b81811b2d` uses the original incremental usage anchor format and verifies both fingerprints. The Portal reader prices stored material without opening an agent. A compaction between two SQL reads produced the old prompt with a new transcript. `0e52848ddf` reads the lineage tip and contents in one snapshot. The meter distinguishes actual usage from category estimates and leaves an unknown maximum unset. Frozen rules and memory can still be included in the system prompt estimate.

The manual action follows the original shared pipeline (`9ad2c02acc`, `b236dca1b6`, `0dbfa8ae9c`) and the separation of manual cancellation from automatic compaction in pi-mono's AgentSession. The server reserves the conversation but releases the registry mutex during model work. Another client can stop the operation. The agent holds its own turn lease as well. A second writer appended a message before and during summarization in two failing reproductions. A third retained the UID and edited the text. `2841094d21` checks the writer's fingerprint, then compares the saved input again inside the write transaction. A late cancellation preserves the active rows. The RPC returns counts and a disposition without exposing private summary errors. The original gateway refuses manual compression with a mandatory checkpoint. The agent accepts a completed version-two memory checkpoint, including a successful callback returning empty text. A declaration with no implementation is insufficient.

### History belongs to the profile

The original advisor moved work out of startup (`1e565a92f8`), limited the age of cached advice (`34cb4f8873`), accounted for message weights (`e7e839a5f4`) and distinguished managed configuration (`4b25b27c8f`). Original `5fe3aa64d1`, `189d761d8e` and `d5a62eda48` also distinguish stale jobs, periodic housekeeping and Desktop prompts. A large database alone is never permission to delete conversations.

- The rewrite measures text and binary content in bytes including archived rows. A reminder is bound to the profile and proposed duration. The terminal, Portal and gateway reuse that policy. The gateway marks the weekly notice delivered after a successful send to the authorized home channel. A reconnect can reuse the same client object. The missed reminder reproduced before `9c2e190ac5` and all five focused checks then passed. The 30-row editor fixture explicitly declines automatic cleanup to keep its first row observable. A separate low-space PTY run exercises the reminder alongside the editor and snoozes it.
- The opt-in sweep at `ac01d88476` excludes pinned history, active writers and live branches. The idle rule initially changed manual archiving too. Four regressions prompted `dc696d328b`. New user input can reverse an automatic archive without undoing a deliberate manual decision (`fc1b7d51e9`). Space reclamation is a separate operation after the write, as in sqlite-utils' database methods. A manual dry run or declined operation needs no exclusive access. Before a write, unidentifiable ownership still prevents deletion. The shared launch parser now handles Python option operands and script entry points (`35ef71da7a`).
- An independent review changed the profile's environment file while opening the store. Three sessions were deleted after consent was withdrawn. Four reproductions changed the environment, the managed policy, the retention period and the database identity. In `e705de060a` the worker holds the configuration and environment locks in order and checks the effective policy and file identities again before commit. All 21 tests passed, including rollback after tentative deletion, retry at the same time and one winner among six contenders. An external editor ignoring these locks can still race the final check. Two separate probes of linked configuration files originally overwrote the destination. `addb8af544` refuses these writes.

### Local integration results and unresolved differences

The rows are separate immutable builds. Python counts exclude skips and expected failures. The desktop figures cover the Linux Electron suite, with the offline seeded installer checked separately.

| Commit | Python over eight shards | JS checks | Desktop passes / failures / skips |
|---|---|---|---|
| `c68d902b49` | 6,444 passed, 3 failed, 17 skipped, 5 expected failures in 32m57s | 955 passed | 484 / 0 / 1 |
| `a8aef90494` | 6,642 passed, 13 failed, 2 errors, 16 skipped, 5 expected failures in 36m15s | 973 passed | 491 / 1 / 1 |
| `2ebeb9ec2c` | 6,804 passed, 9 failed, 16 skipped, 4 expected failures in 37m22s | 997 passed | 500 / 2 / 1 |
| `d0796bf666` | 6,996 passed, 7 failed, 16 skipped, 4 expected failures in 32m39s | 1,040 passed | 508 / 1 / 1 |

Each build passed eight of eleven quality checks including the 15 model runs. At `2ebeb9ec2c`, 23 Python type counters and 20 structure counters were high. The TS check reported 32 host suppressions against 20 and 16 renderer suppressions against 12. The thresholds remain unchanged. The reporting repair in `846b5b50a1` preserved all 286 measured values. The process boundary detector still misses dynamically constructed launch arguments.

- At `c68d902b49` the undo comparison crossed the elapsed-time footer threshold on only one side. `ebb59e952b` forced that delay on both sides and checked each footer and the short-duration boundary. At `a8aef90494` two more terminal comparisons passed on unchanged retry. `cf784e1dad` controlled the first tool read on both sides and ordered the auxiliary title response after the interrupted frame. The visible rows, timing boundaries and negative case for an overwritten prompt remain tested.
- Also at `a8aef90494`, the takeover assertion predated explicit profile pinning. `de980f580e` requires the exact launch arguments, PID, home and running state. The manual archive issue is described above. The disk filled during the run. Two setup errors and a Discord failure showed space errors. Other intermittent causes are unconfirmed. The focused Python retry had 27 passes and one failure in takeover. Nine live checks, six isolated upgrade checks and a download account for the 16 skips. The Desktop failure exposed three missing channels in the round trip. The expanded table passed at `e07abd96f5`.
- At `2ebeb9ec2c` SQLite reported a full volume while launching Kanban. The same test passed with ten assertions after freeing space on the same revision. Desktop had recommended repair after exit 120. Following original `66878996dd`, `20dbf8a91b` identifies an explicit space error or a full home volume on exit. This avoids mining stale, potentially private logs. Three failing checks became seven passes. Native recovery tests distinguish permissions from disk space. The second failure was an unrelated space warning surviving a successful activity notification. `6da1f54266` verifies that the right chat opens and only the targeted notice disappears, then dismisses the warning explicitly. Seven checks passed with 41 assertions.
- Offline at `2ebeb9ec2c`, all 140 commands completed on 15 profiles from three disposable copies. 125 results matched. Fourteen differed in status information and one in a legacy memory plugin. There were three extra backups. The initial interrupted copy produced no report and was discarded. The isolated Linux install and chat, repeat install, rejected update with unchanged prior payload and all six upgrade bridge checks passed separately. Native Windows, macOS and Nix remain unverified.

### Distinguish an installation from a checkout

The provider list can report explicit SDK configuration without contacting a metadata service, initiating sign-in or choosing a provider for a paid request. See original `d409a4409c` and `b9f17ba3f1`, and pi-mono's `packages/ai/src/env-api-keys.ts`. All 15 isolated cloud cases initially failed. They passed at `3d5c96cddb`. A second reviewer checked the inventory consumers. Passive diagnostics still cannot verify a full ambient SDK credentials chain.

The relocated bundle correctly reported its own Git revision after `9cdcde309f`. The source path used the wrong parent and identified the src directory as the project. Fourteen status comparisons and a direct test of the CLI and package manager from another working directory caught the error. After `83104aca5f` the combined bundle, publishing, version, status and dump tests passed 180 cases, with the existing automatic DeepSeek resolver difference still expected to fail.

At `d0796bf666` the host, terminal, Tern, Desktop differential and renderer suites passed 563, 99, 24, 16 and 338 checks respectively. Eight of eleven quality checks passed, including the 15 models in 83 seconds. The terminal also triggered the large-file warning. All 140 offline comparisons completed with the same 14 status differences and one memory difference as above. The scratch copies had six additional backups and six recovery files. No real profile was modified.

### Launches, interrupted writes and message boundaries

Two failures at `d0796bf666` were the Python type and structure limits. The other five also occurred at `2ebeb9ec2c`. The two more on the earlier checkout were the profile argument in takeover and a message split whose escape and numbering exceeded the limit.

- Session maintenance refused two prunes because overlapping launches briefly made another process unreadable. In a local launch stress run, 5,540 of 51,634 reads failed. With short retries of that same process, zero of 31,178 failed. Persistent uncertainty still blocks maintenance. See `8fce8f3c17`. The approval write test had stopped at an obsolete helper signature. It now interrupts the actual replacement and verifies the prior bytes and retry in `86353a525d`.
- Two Nous comparisons aged their login into the refresh interval before reaching the plan check. `1395b1a7bd` gives plan cases a fresh login. Separate expiry tests in `af8dc765b9` and `7b754ac7ac` require refresh before inference and bind a borrowed login to its owner's issuer. A replaced login cannot continue a request to the prior endpoint.
- The message splitter used to remove a genuine final line such as `(3/4)` that resembled a generated counter. `a4009793ce` lets transports request plain chunks directly. See original `60b4d2ffd1` and pi-mono's `apps/p2/plugins/discord/relay.ts`. A 4,089-unit reply now fits one 4,096-unit part. In a seven-run synthetic comparison, a mixed input with 9,000 emoji and 54,000 UTF-16 units still took 14 parts and median splitting time fell from 2.79 to 2.49 ms. WhatsApp's original link conversion joined backticks across a removed bracket. `4d2a7cb2ee` preserved code in all 28,000 generated samples, up from 27,919. Deleting, swapping or substituting a code span each failed the new assertion.
- The one native failure at `d0796bf666` passed on immediate retry. The shell had shown a marker in echoed input while losing the first character of the command. `3fdf3d1fee` uses isolated Bash history, observes reverse search and waits for the prompt after cancellation. Three focused repeats passed.

### A passing Desktop test must release its own gateway

Three tests passed with 21 assertions and left three gateways running. Two switches retired the prior window or download before local attach finished. Scout restored the draft before its new socket greeted the agent. A repeat exposed the latter race after the first cleanup change. `35a360e64a` awaits those positive signals. The fixture uses `core.liveness.gateway` and `core.proc.send_signal` to close only a test home's live owners. A deliberately crossed endpoint and linked profile initially left the intended gateway alive. The four cases then passed with 30 assertions. Three additional Scout runs left zero gateways. Closing the product normally still leaves the service running.

### Show the routing decision without publishing the model reply

Original `4d85429c3a`, `66cbb58a6f`, `a48cf6537c` and `b4b00fb833` distinguish a member id, a mention handle and a routing mode. Portal can identify a lead whose profile is named `everyone`. A lead's first assignment wins even inside prose with braces. If it names no current member only the lead answers. The automated router accepts a strict answer and falls back to everyone. These results survive reopening the room. Of twelve routing cases three initially picked the wrong members. All passed after `4866381702`.

In `e01469ebd3` the reader projects the recorded recipients and fallback flag from the existing event. The renderer chooses the localized notice, as OpenCode's `packages/session-ui/src/tools/tool-renderer.tsx` presents structured tool parts. The gateway keeps the private answer out of the shared transcript. Review against `canonical-group-routed.test.tsx` caught a departed agent's id appearing in the list. The regression first showed “Assigned to gone, Ada” and now shows only Ada. Three native workflows passed with 30 assertions, including assignment and fallback in the same room. This covers local seats. Remote seats and attachment transfer still need separate evidence.

### Integrated build 35a360e64a and follow-up

The same Linux build ran locally against original `770108ef16`. Subsequent focused repairs below are separate evidence.

| Check | Result |
|---|---|
| Python, eight workers | 7,219 passed, 11 failed, 23 skipped, 4 expected failures in 36m50s |
| JavaScript, including Tern and terminal PTYs | 1,089 passed, 1 failed |
| Electron | 524 passed, 1 failed, 1 skipped in 31m12s. No test gateway left running |
| Quality | 8 of 11 passed, including 15 model checks. 24 Python type and 24 structure counts over baseline. Host lint suppressions 32 against 20 and one long TUI file against zero. No exemptions added |
| Offline copies, 15 profiles across three homes | All 140 commands completed. 125 matched, 14 status differences and one legacy memory difference still require review |
| Distribution | Seeded Linux Electron install passed. All six local bridge checks passed. The installed and relocated terminal exited 69 on bare launch and with `--tui` |

- **Terminal and distribution.** The source terminal already accepted `--tui --model m` after `9d63675eec`. One obsolete CLI test required exit 69. In `03d74f4527` the exact invocation must deliver that model to the test provider and leave configuration unchanged. A refusal with the unsupported verbose option still checks for no writes. The packaging owner reviewed the replacement. The actual missing runtime in the distribution was a separate bug. After `a85a53f93b` and `64da2e833a` three relocated and three source PTY cases worked. The offline fixture used preinstalled dependencies at the package install step because registry dates were unavailable. An unseeded installation remains unverified.
- **Resume and maintenance.** Four CLI failures and one workspace RPC failure used a replacement loopback address after a conversation started. Resuming must keep the same route or ask the user to select a new one before sharing history. The provider owner is checking both cases. A manual prune still refused once during simultaneous launches. The maintenance owner reproduced 105 transient refusals in 68,176 scans. Two other Python failures are the unchanged type and structure checks.
- **Spotify.** A forged callback ended the CLI before the browser read its reply. Delaying the reply after the headers reproduced four truncated responses out of four. After `bb6e88ed95` all four delivered 278 bytes. A second redirect cannot complete the first redirect's pending response. The original refusal test and 14 other checks passed.
- **History.** Renderer seed `-606748000` exposed a late page moving a reply before its user message after rewind. Two targeted cases failed before `8b50615c94`. The focused suite passed 45 checks and 20 repeated seeds. The cross-version Python resume check also left the original gateway serving the test home for ten minutes. Original `2107ea5f90` provides an idle shutdown setting. The test now uses it and waits for the server to stop in `a0d9f43731`.
- **Telegram.** The sole Electron failure was QR setup during a gateway restart. Original `d6137453ac`, `b1e2b5ea74` and `11e2e04667` cover outstanding polls. Cancelling a thread-backed call left the old socket active for up to 35 seconds. Both direct listener cancellation and normal close failed the peer EOF check. In `445c871d63` the listener owns an async request and drains it on either exit. The transport lifetime follows the scoped async client in HTTPX. All 14 Python checks passed including proxy delivery and refusal to follow redirects. The real QR setup rerun passed 11 assertions against a loopback API.

### Published group files

Original `5213ea79c3` and `9b30e0631b` distinguish an expired staging lease from a committed file named by its owner event. In a database populated through the original storage API a file-only post arrived as an empty message. In `7c619c7551` the log carries a bounded manifest. Each download checks the live authority, room owner, event and viewer grant, verifies the file digest and rechecks the grant after I/O. A revoked second block of a 1 MiB plus 19 byte download left the existing destination intact. The same download succeeded after access returned. A changed file of the same size was refused. This establishes recovery for local viewers only.
