# Release worklist

**Incomplete.** Starting review on 12 December 2026 against frozen `770108ef16`. Initial checkpoint `8f059720cf`. Measured checkpoint `4ce4e89c1d`, 268 commits after `beefe6c19f`. Keep this view separate from [raw surface comparisons](PARITY.md). A route, flag, menu entry or test name alone earns no workflow credit.

## What to build next

1. Ship the Portal redesign as the sole desktop layout. Verify that existing Classic users can reopen their work in Portal. Local group chats support replies, mentions, cancellation, membership changes and confirmed disbanding. Bot sections, cross-machine participation, legacy history and interrupted work need more coverage. Verify board operations, delegation, process controls and approval recovery in Portal.
2. Complete account setup, credential storage, remote connections, transfer and recovery. Check the remaining setup and preference controls against the original, including permissions, provider-specific errors and switching profiles mid-action.
3. Compare chat rendering, session imports, search, previews, layouts, keyboard navigation, accessibility and native windows with the original. Check the HUD, tray, menus, updates and user-installed packages on supported systems.
4. Alongside those slices, complete CLI handlers and slash commands, tools, provider and platform integrations, plugin ports including Tern, speech, gateway operations and service recovery. Every supported platform needs its own evidence.
5. Reconcile comparisons and historical failures, copied homes, install/repair/update/rollback, packaged launches, Docker and Nix. Revisit every open row and intentional difference against the tested candidate. Track unavailable signing and hardware separately.

## User actions

Read each cell as examples with distinct obligations. Empty cells have no claim. Verified means the named action was exercised. Awaiting means code was located but evidence on the current build is pending. Partial means a real path exists with missing behavior. Missing includes a control that cannot complete its action.

| Area | Verified | Awaiting verification | Partial | Missing | Intentional difference | Out of scope |
|---|---|---|---|---|---|---|
| Chat and history | Resume copied history, edit photo prompts after restart, branch from a reply, restore checkpoints, reorder chats, jump through a long transcript | Full import matrix | Search, attachments and rich rendering | Side-by-side visual review | Structured notices protect user text |  |
| Live work | Stop a process, steer delegation, reopen child | Long reconnects | Job controls across clients | | | |
| Bots | Reopen a persistent bot chat. Create and rename a group, change local members, address a member, reopen after restart, stop a discussion and confirm deletion in both shells | Legacy room compatibility | Roster, group history and delivery | Sections, remote seats, role changes and relay |  |  |
| Profiles | Discover profiles on three copies. Create, rename, activate, delete, export, import, edit after restart | | Clone, onboarding | Full transfer settings | | |
| Workspace | Persist a project, create and reopen worktrees, edit files, handle conflicts, operate a live terminal, preview a file from the owning chat | Platform-specific Git behavior | Git review, browser panel, layouts and media preview | Full layout and shortcut comparison |  |  |
| Settings and models | Create, edit and delete a custom endpoint, recover a rejected key, read filtered logs, restart a gateway, show billing after a 503 | Real sign-in and entitlement checks | Accounts, maintenance, transfer and usage | Provider-specific controls and native platform coverage |  |  |
| Skills and extensions | Launch skills, edit and lock, review optional installs, protect edits during updates, switch tools, check plugin settings | Full extension catalog | Plugin lifecycle, Hub search and project trust | All plugin-specific pages | Public SDK can change | Bundled file-by-file comparison |
| Automation | Move, archive and restore cards. Schedule a routine, stop a run, reopen its transcript, continue from Inbox, customize a blueprint | Live platform delivery | Dispatch, subscriptions, webhooks, board controls | Full routines management and board UI |  |  |
| Media | Image round trip, dictation, spoken replies, voice conversation, interruption, wake rearm, interim speech and recorded fallback | Physical microphones and native inference packages | Remote playback, artifact preview and export | Complete renderer comparison |  |  |
| Desktop host | Relaunch, switch profiles, summon Quick Entry with a global shortcut and stage an update retry | Tray, permissions and multi-window behavior | Palette, native integration, notification preferences and updates | Packaged update and rollback matrix |  |  |
| Gateway | Copied-home status, scoped access headers, saved gateway recovery, QR pairing and reconnect against local stand-ins | Production integrations | Delivery across platforms, remote controls and Cloud discovery | Full provider and platform matrix |  | Encrypted Matrix, deprecated dashboard |
| CLI and terminal | Prompt-size reports, skill setup, stream JSON, named chats, resume in a worktree, Tern reconnect and native draft undo | Terminal visual comparison under load | Commands, slash actions, Tern and plugin surfaces | See handler count below | Unified terminal | ACP frozen |
| Packaging | | Linux install, repair and rollback | Packaged launch evidence | Native macOS and Windows checks outstanding | | CI redesign, documentation overhaul |

## Counts and evidence

Source, CLI and RPC counts were measured in an isolated checkout of `4ce4e89c1d`. The inventory and registry figures are from `8d4a2fc2fb`. The frozen original is `770108ef16`. Coverage needs a working user action and evidence for its scope.

| Measure | Observed | Remaining |
|---|---|---|
| Source lines, using `scripts/metrics/loc.py` classification | 456,246 vs 2,299,893 in the original, 80.2% fewer. Desktop accounts for 93,493. | Incomplete functionality contributes to the difference. Recount at release. |
| CLI leaf commands | 279 of 397 have a handler in `cli.table`, up from 245. Count each leaf path once across the unique top-level modules. | 118 without a table handler. Check special dispatch and exclusions individually. Largest sets include sessions (16), secrets (13), egress (9) and migrate (8). |
| Tool registry | All 68 original names registered, up from 41. | Verify schemas, availability and behavior through each client. Some optional integrations require real credentials or platform dependencies. |
| Renderer | 15 of 17 named pages have registered views, including the new groups page. The six provisional calls formerly in `app/owed.ts` were removed. There are 181 typed RPC methods. | Check the design system and move-to-cloud redirect, as well as the controls on registered pages. |
| [Desktop inventory](contracts/desktop/INVENTORY-GENERATED.md) | 6 historical capture matches and 571 implementation matches across 1,605 rows. 21 of 48 operation groups have at least one mapped counterpart. | 1,028 unmatched, down from 1,067. Rows mix scripts, libraries, settings, screens and IPC. Counts cannot predict the fraction of engineering effort left. |

### Local Python suite

Both measurements ran on the same disposable checkout of `d3254437e1`, with 8 workers and 4,719 collected cases. The second used the timing-aware runner from `3d52d5d3e2`. These timings describe local test execution. No hosted CI job ran.

| File assignment | Elapsed | Fastest and slowest worker | Passed | Failed | Skipped | Expected failures |
|---|---:|---|---:|---:|---:|---:|
| Approximate cost by file size | 39m 16s | 7m 31s to 39m 13s | 4,672 | 0 | 29 | 18 |
| Prior JUnit timings | 23m 20s | 21m 29s to 23m 18s | 4,667 | 5 | 29 | 18 |

The measured saving was 15m 56s (40.6%, 1.68× throughput). The original slowest worker had the REPL, compaction and configuration upgrade comparisons. A repeat can use `scripts/test/shards.py --timings PREVIOUS_RESULTS` with the same wrapper and a fresh output directory. Total duration varies with host load, file order and caches.

The five failures involved two spacing comparisons, an interrupted prompt title, profile rename with missing checkpoint directories and gateway retry status. The first four passed on a later branch in a focused run. Three REPL comparisons also failed in isolation at the old revision. The gateway failure reproduced deterministically when a log reader observed the old connection state. Commit `72e74ffae8` publishes retry status before the warning. Ten focused checks passed. A complete clean run on a single integrated revision is still required.

A larger run at `8d4a2fc2fb` collected 5,337 cases on eight local workers. It took 25m 39s, with 5,280 passes, 29 skips, 17 expected failures and 11 failures. The 618 additional cases make this a different workload from the timing comparison above.

A fresh checkout of `4ce4e89c1d` reran exactly those 11 failures. Nine passed in the focused run. Two package checks still failed, for typing and structural rules. The nine passes included both Tern launches after supplying the package's own workspace dependencies, two terminal comparisons, vault output at equal path widths, checkpoint history, plugin session visibility, import boundaries and agent pattern checks. A terminal spacing difference passed without a code change and may recur under load. Keep the full suite open until a single checkout passes.

Copied-home command checks passed 60/60 at `2adfc53bc0`. The Electron history scenario passed six runs on redacted copies (three sources, two shells). See [engineering decisions](DECISIONS.md) for scope.

## Desktop checks since the initial review

At `02bddcf34b`, the [Portal route comparison](contracts/desktop/README.md) found structure and pixel differences on all 15 routes. Check non-chat pages such as Messaging, where the rewrite retained the Chats panel and conversation tabs while the original used the full area beside the navigation rail. Restore the comparison backend's missing replies for `messaging.list`, `connectors.list` and `mcp.list` before judging the loaded content. Verify the same workflows in Electron with the real backend.

Earlier runs exercised both layouts in Electron against disposable homes and a local scripted provider. Each result covers the named cases only. For v1.0, report Portal results separately. Classic-only checks no longer count toward release readiness.

| Revision | Cases | What worked |
|---|---:|---|
| `d3254437e1` | 14/14 | Reopen Bot Chat, introduce an agent, manage profiles, switch folders, keep a terminal, move a card under policy, edit and restore a task |
| `2111c4ea10` | 2/2 | Export a profile, import with a new name, verify selection and edit after restart. Test supplies the file picker choice. |
| `2fcfaffaa2` | 2/2 | Browse nested files, notice outside edits, save, recover from a competing write |

Three additional local batches passed 16/16, 21/21 and 9/9 in the working tree before `8d4a2fc2fb`. They exercise session controls, billing recovery, plugin and skill workflows, voice, workspace tools, routine setup and Quick Entry. The cases overlap. Each batch used its own build with controlled model, audio or network fixtures where needed. OS packaging, live-account behavior and overall visual parity remain separate checks.
