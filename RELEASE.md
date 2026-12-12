# Release worklist

**Incomplete.** Starting review on 12 December 2026 against frozen `770108ef16`. Initial checkpoint `8f059720cf`. Workflow review through `b6cc89b6e9`. Keep this view separate from [raw surface comparisons](PARITY.md). A route, flag, menu entry or test name alone earns no workflow credit.

## What to build next

1. Extend the daily Desktop controls in parallel. Implement gateway-owned group turns, capability management and skill invocation, workspace Git review and layout controls, board management and dispatch.
2. Finish the workspace (files, previews, terminal, Git, layouts), agent creation and group activity, remote connections, provider setup, credentials and capability management. Connect the six missing settings calls and replace the provisional transport. Exercise failures, reconnects and both shells.
3. Close gaps across all chat entry points. Cover full voice conversations, skill invocation, attachments, edit/branch/export, interruptions, menus, accessibility, customizations, imports, scheduled delivery and inbox. Match the original visually and by keyboard and pointer. Include HUD, popouts, tray, native menus, permissions, updates and multiple windows.
4. Alongside those slices, complete CLI handlers and slash commands, tools, provider and platform integrations, plugin ports including Tern, speech, gateway operations and service recovery. Every supported platform needs its own evidence.
5. Reconcile comparisons and historical failures, copied homes, install/repair/update/rollback, packaged launches, Docker and Nix. Revisit every open row and intentional difference against the tested candidate. Track unavailable signing and hardware separately.

## User actions

Read each cell as examples with distinct obligations. Empty cells have no claim. Verified means the named action was exercised. Awaiting means code was located but evidence on the current build is pending. Partial means a real path exists with missing behavior. Missing includes a control that cannot complete its action.

| Area | Verified | Awaiting verification | Partial | Missing | Intentional difference | Out of scope |
|---|---|---|---|---|---|---|
| Chat and history | Open copied history, resume, attach image, approve, relaunch in both shells | Edit and restore checkpoints | Search filters, rich composer and rendering | Full import controls | Structured notices protect user text | |
| Live work | Stop a process, steer delegation, reopen child | Long reconnects | Job controls across clients | | | |
| Bots | Create an agent with one introduction, reopen its chat, cron delivery into a named chat | | Roster, room log accepts posts | Sections, group turns, screens, relay | | |
| Profiles | Discover profiles on three copies. Create, rename, activate, delete, export, import, edit after restart | | Clone, onboarding | Full transfer settings | | |
| Workspace | Per-chat folder and tool cwd, live terminal, file tree, Markdown preview, edit and recover conflicts | Native Git handlers | Right panel, directory defaults, media preview | Git review, layout editor, side swap | | |
| Settings and models | | Appearance and chat settings | Credentials, custom endpoints, model visibility | Accounts, disconnect, probe, usage, logs and gateway restart via typed calls | | |
| Skills and extensions | Store declared skill keys on both shells | Plugin lifecycle | Capability configuration | Skill invocation from chat, full extension UI | Public SDK can change | Bundled file-by-file comparison |
| Automation | Copied-home board listing, move and refusal, create, edit, comment, archive and restore, board CLI and API | Scheduled job creation and restart | Dispatch, webhooks | Desktop board control, inbox page | | |
| Media | Image round trip | Dictation | Voice providers | Speech playback and conversation controls | | |
| Desktop host | Relaunch and restore history | Native menus, windows, tray, shortcut and permission paths | Palette, notification preferences, update flow | Status-bar updates panel | | |
| Gateway | Copied-home status | Transport and reconnect | Platform delivery, remote controls | Connect gateway from profile rail | | Encrypted Matrix, deprecated dashboard |
| CLI and terminal | Prompt-size reports, skill setup | Terminal navigation | Commands, slash actions | See handler count below | Unified terminal | ACP frozen |
| Packaging | | Linux install, repair and rollback | Packaged launch evidence | Native macOS and Windows checks outstanding | | CI redesign, documentation overhaul |

## Counts and evidence

- The renderer lists 16 named pages in `app/routes.ts`. Nine have a component in `app/pages.tsx`. Connections, capabilities, messaging, artifacts, inbox, design system and move-to-cloud have no registered page. The original move-to-cloud path is a redirect to backup settings. Kanban comes from a plugin on main. Check each original destination and redirect independently.
- Six names in `app/owed.ts` sit outside the method contract. Two concrete actions still return unsupported in `rpc/handlers/capabilities.py` (speak, invoke skill).
- Initial static scan of 386 CLI leaves found 244 without handlers, down to 241 after prompt-size and two Kanban board handlers. Candidate gaps from the surface extractors include 27 of 68 tools, 166 of 246 slash placements and 30 of 90 plugins. Confirm against implementations before crediting or scheduling individual rows.
- The Desktop ledger’s 1,605 rows mix test scenarios, settings, libraries and IPC. The new scan finds 1,045 unmatched, down from 1,067 even after removing six false matches for unregistered pages. The six historical capture matches have no claim on a later build. File and symbol changes also require checking wired actions, including those marked built. Continue the component and command audit while implementing.
- The last full Python run at `618e5eaf22` had 4,607 passes, 2 failures, 29 skips and 19 expected failures. Follow-ups `3329cb90fe` and `51f62e02b7` passed focused reruns. A fresh integrated run is due. Copied-home command checks passed 60/60 at `2adfc53bc0`. The Electron history scenario passed six runs on redacted copies (three sources, two shells). See [engineering decisions](DECISIONS.md) for scope.

## Desktop checks since the initial review

The two layouts run the same actions in Electron against disposable homes and a local scripted provider. Each result covers the named cases only.

| Revision | Cases | What worked |
|---|---:|---|
| `d3254437e1` | 14/14 | Reopen Bot Chat, introduce an agent, manage profiles, switch folders, keep a terminal, move a card under policy, edit and restore a task |
| `2111c4ea10` | 2/2 | Export a profile, import with a new name, verify selection and edit after restart. Test supplies the file picker choice. |
| `2fcfaffaa2` | 2/2 | Browse nested files, notice outside edits, save, recover from a competing write |
