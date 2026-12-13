# Plan: desktop-ui (the desktop app's React renderer)

Lead `desktop-ui`. Worktree `/home/dev/workspaces/_refs/wt2/desktop-ui`, branch `rw/desktop-ui`.
Owns `apps/desktop/src/` (the workspace package `@hermes/desktop-ui`, its tests in
`apps/desktop/src/tests/property/`), `apps/desktop/locales/`, `packages/ui/` (if extracted), the
judge `scripts/contracts/desktop/` + `contracts/desktop/`, and the locale proof
`scripts/contracts/desktop-locales/` + `contracts/desktop/locales/`. Shared files I edited: root
`justfile` (typecheck runs `tsrs -p apps/desktop/src/tsconfig.json`), `pnpm-lock.yaml`.
Inputs: survey `notes/arch/desktop-renderer.md`, bug classes `notes/bugclasses/desktop-tui-state.md`,
`main` at `/home/dev/workspaces/_refs/hermes-baseline` (770108ef16).
Scratch: `/home/dev/workspaces/_refs/tmp/desktop-ui/` (`main-copy/` = `git archive` of main's
apps/desktop + shared with deps installed; `main-dist/` = main's production renderer build;
`deps/` = scratch node_modules from before the workspace landed, no longer linked (the workspace
is installed with `PNPM_STORE_DIR=/home/dev/workspaces/_refs/tmp/pnpm-store just install` through
the wrapper `wt2/desktop-ui.sh`); `broken/` = broken-variant evidence).

## Merge point

**Round 3, third: `3627345610` can be merged** (the composer helper on top of the second point):
`just check` green (desktop 150 pass); `just desktop renderer-e2e` **68 pass, 0 fail**
(`r3c/e2e-full-3627345610.log`), both shells. Adds slash and `@` completion, chat-list search and
Filters, the shells' chrome controls wired or disabled.

**Round 3, second: `7e2757c43e` can be merged** (carries the HUD helper; one CSS fix on top of
`d0b59dbfe1`). `just check` green (typecheck, type-aware lint, fmt, `just types` under the baseline;
desktop 150 pass; tui 47 pass). `just desktop renderer-e2e` at `d0b59dbfe1`: **62 pass, 0 fail**
(`r3c/e2e-full-d0b59dbfe1.log`), both shells, real backend, fake model; pages e2e re-run at
`7e2757c43e` 4 pass. New since the first point: queue/steer/redirect, approval expiry, the review
note, Backend stopped + Restart Hermes, update hold screen, dictation, the HUD window. Judge (full
run at `f5bbbc52b1` + the HUD and relay scenarios at the head, `r3c/judge-full-f5bbbc52b1.log`,
`judge-hud-head.log`, `judge-orb2.log`): 243 captures, **117 structure-equal** (r3 start 51, round 2
end 111 of 223), median pixel difference **1.00 %** (1.39 % at round 2's end), 121 under 1 %, **0
over 10 %** (8 at round 2's end), 28 exact. What costs structure equality now: the voice controls
drawn disabled (REASONS), the 20 settings-pages captures (2 equal; settings4 helper next).

**Round 3 (resumed after the usage window), first: `c1298dac98` can be merged** (carries
`rewrite/first-principles` 6b35754420, the settings3 and pages helpers): `just check` green
(typecheck, type-aware lint, fmt, `just types` at or under the baseline; desktop 149 pass, tui 47
pass); `just desktop renderer-e2e` **52 pass** in Electron, both shells, against the real backend
and the fake model (`r3c/e2e-full-c1298dac98.log`; its 2 failures are the review-note test written
after the run started, against a build without that code). New flows since round 2: reply actions
(Refresh, edit and resend, Restore on `sessions.rewind`), queue / steer / redirect while a turn
runs, an approval expiring at `expires_at`, cron jobs and profiles pages. `364d4923da` adds, each
passing in targeted runs both shells: the review note, the "Backend stopped" toast with Restart
Hermes (`r3c/e2e-bg.log`, `r3c/e2e-stop.log`). Judge at this head for touched scenarios:
settings-portal/classic 48/48 structure-equal, routes/dialogs as in the progress log.

**Round 2, resumed, final: `ac1ba1e1f7` can be merged** (docs on top of `57577ca779`): both helpers
merged; `just desktop renderer-e2e` 42 pass, 0 fail in Electron, both shells
(`r2b/e2e-final-57577ca779.log`): everything listed below plus the palette (Ctrl+K opens a chat,
a command runs, Ctrl+N), "New chat in" another agent, auto-archive surviving a restart.
`just desktop test` 129 pass; lint, format clean; typecheck only the base's two TUI test errors.

Earlier: **Round 2, resumed: `2eaa0fce33` can be merged** (2026-12-11, after the usage stop). Carries
`rewrite/first-principles` (merged `9af8ca96ce`), the settings and menus helpers' work, the Quick
Entry relay, dark theme in both shells, Branch/Copy on replies, classic's wing and type.
`just desktop renderer-e2e`: 33 tests, all pass in Electron against the real backend and the fake
model, both shells (31 in the full run `r2b/e2e-head-28700a4092.log`; the 2 settings tests failed
on a test-timing issue from the boot split and pass after `2eaa0fce33`, `r2b/e2e-settings.log`):
open a chat and its history, send and stream with reasoning and a tool call, title, stop, approval,
clarify, switch mid-stream and back, resume after restart, drop-attach, failed turn, branch from a
reply, row-menu rename, effort pick, settings change surviving a restart, boot/install/setup,
packaged Linux build. `just typecheck`: only the base's two errors in
`apps/tui/tests/property/palette.test.ts`; lint and format clean; `just desktop test` 121 pass.

Round 2 (first pass): **`516206335d` can be merged** (2026-12-11). The conversation flows of round 2's item 2
pass in Electron in both shells against the real backend and the fake model (`just desktop
renderer-e2e`: 25 pass, 0 fail: opens, packaged Linux build, send/stream/fold/title, history,
restart, stop, approval, clarify, switch mid-stream, drop-attach, failure, plus the onboarding
helper's install/failure/setup). `just typecheck`: only the base's two errors in
`apps/tui/tests/property/palette.test.ts`; `just lint`, `just fmt-check` clean; `just desktop
test` 121 pass. It also carries one rpc fix (`src/hermes/rpc/_streams.py`, `_app.py`: a session
stream's first reset names its newest stored message) and one desktop-main change
(`apps/desktop/main/backend.ts`: dial with `gateway attach --start --json`, single-use ticket),
both written into those leads' plans. rpc e2e and property tests pass at this head.

Round 1: **`eae9aa3289` can be merged** (run 1 resumed, 2026-12-11; the first mergeable point was
`28cad9abe4`, right after merging `rewrite/first-principles` at `72ec92f73e`). `just check`:
typecheck (`tsrs` over main, preload, ipc and the renderer package), lint and format pass; desktop
tests 117 pass, 0 fail; TUI tests 21 pass, 1 fail (`apps/tui/tests/integration/conversation.test.ts:95`
reads the title request as the last model request; `apps/tui` and `src` are the base's tree, so the
failure is the base's). Locale proof: `only in golden: 0; only in new: 0` over 485,456 rows;
`check.ts` ok; `keys.ts --check` ok. Judge self-check on `main`: `MATCH: 6 of 6`
(`flow-send-portal`). Judge against the rewrite: **8 of 177 match** (wake, pet, Quick Entry and
browser windows in both shells), 9 structure-equal (plus `routes-portal/chat`); full-run log
`_refs/tmp/desktop-ui/judge/new-all2.log` (taken one commit before the browser window: 6 of 177),
head check `_refs/tmp/desktop-ui/judge/final.log`.

What a user would see in the app at this point (`just desktop renderer` builds
`apps/desktop/dist/renderer/`; not yet run inside Electron on this branch):
- The app window in the shell they chose. Portal: the rail (Chats, Agents, Connections, Hermes
  Market, Library, Routines, Inbox, Notifications, Settings), the chat list with pinned chats and
  every agent's chats from the real backend, the tab strip and the landing composer with the
  current model and effort. Classic: the sidebar with destinations, search box, pinned and dated
  session groups, profile rail, the wing intro and composer, the status bar. Close to main's look
  (2.9 % and 6.2 % of pixels differ), not equal.
- What does not work yet: nothing navigates except the rail/sidebar destinations (which open
  empty routes), no chat opens, the composer does not send, no menus, dialogs, settings,
  onboarding or command palette; the classic shell always shows the new-chat landing.
- Wake cue, pet window, Quick Entry and the browser pop-out look exactly as main's (Quick Entry's
  send goes to main's `quickEntry.submit`; the browser shows only its empty state).

## Round 3 (2026-12-11): what a user cannot do yet, and types

Brief: the kickoff message of round 3 (items 1-5: wire flows, unbuilt surfaces, unexplained
differences, types, judge and numbers). Base: merged `59798bfea8` (main + my round 2 + desktop-main
round 3 + rpc round 4), fast-forward. Scratch: `_refs/tmp/desktop-ui/r3/`.

Who builds what (helpers: opus, high, own worktree `wt2/desktop-ui-<name>`, branch
`rw/desktop-ui-<name>`, progress file `_refs/tmp/desktop-ui-<name>/PROGRESS.md`; I review and merge):

| Owner | Surfaces |
|---|---|
| me | item 1 conversation flows (reply actions on `sessions.rewind`/`history.rewound`, approval `expires_at`/`expired`, queue and steer, notice ids and the background review, sent images, voice), main-process flows (translucency tokens, hold screen, Backend stopped toast + Restart, Repair), composer `/` and `@` completion, chat-list search and filter, palette rows that only close, item 3 (pixelarticons, wing fringes, blobatar avatars), types in the files I touch, judge table, measurements |
| helper `pages` | classic overlay pages and their portal routes: Profiles (+ classic profile switcher), Agents, Cron/Routines (on `cron.*`), Webhooks, Session import, Starmap; Kanban page (`kanban.board`) |
| helper `settings3` | settings gaps: Providers API keys + custom endpoints, search boxes, Restart gateway, Update Hermes, log viewer, sign-in accounts (waiting-on rows), classic sub-pages, language menu above its button, default project directory, start at login, the three data-only captures fixed in the judge's fake backend |
| helper `hud` | HUD window (10 captures), then the right sidebar's file, terminal and git panes and the in-app browser pane |
| later (when a helper finishes) | capabilities (skills, toolsets, MCP, plugins), connections, messaging |

### Slice R3.1: what the wire now gives (before code)

**Restated.** A user can take a conversation back and run it again, keep talking while the agent
works, and see what the agent and the server tell them. From the user's side: click a sent prompt
to edit it and send the edit (everything after it goes, the edit runs); hover a prompt for Restore
(confirm "Restore & rerun": everything after goes, the same prompt runs again); Refresh on a reply
(its prompt runs again); while a turn runs, Enter does what `display.busy_input_mode` says
(`interrupt` = redirect the live turn, the default; `steer` = after the next tool call; `queue` =
next turn), the Steer and Queue buttons do the other two, queued prompts show above the composer
("2 Queued") with Steer, Edit and Delete; an approval card counts down to `expires_at` and leaves
when the server says `expired`; server notices (the background review's among them) show once
each; images a user sent show as images; the mic dictates through `voice.transcribe`. Inputs:
the session stream (`history.rewound{removed, last_message}`, `queue.changed`, `prompt.closed
{expired}`, `notice{id}`, user rows with `display_kind` `steer`/`hidden`), receipts (`started`,
`queued`, `steered`, `redirected`, `done`), `sessions.rewind` -> `{removed, text, last_message}`.
State: the per-session transcript (adds the set of removed ids), the composer's draft, the server's
queue mirrored (no client queue: the server owns one FIFO). Must never: show a removed row again
(a page read before the rewind that lands after it, T3); send an edit or a rerun twice or lose it
(T10: one request id minted at the click); keep a card the server closed (T12); show busy from
anything but the server (T8); rewind while a turn runs (the server refuses `busy`: interrupt first,
then rewind once the stream says the turn finished). Hard: the interrupt-then-rewind ordering, and
anchoring client-only rows (notices, turn ends) that sat inside the removed stretch.

**References read.** opencode `packages/core/src/session/projector.ts` (RevertEvent.Committed: delete
every message from the boundary's seq on and the inbox entries queued after it, and the session
summary "follows the newest one left"): taken: a rewind is a boundary, rows after it and client rows
anchored after it leave together, and the newest remaining row becomes the anchor. pi-mono
`packages/durable/src/harness/inbox.ts` (one inbox per conversation, items keyed by submission id
with mode `steer | followUp`, placed at boundaries): taken: the queue is the server's, keyed by the
request id, and the client only mirrors it; rejected: client-side reordering ("send next"), which
main also refuses for server rows. The TUI's `apps/tui/src/model/transcript.ts` handles
`history.rewound` by dropping ids; ours also remembers them so a stale page cannot bring them back.

### Round 3 progress log (newest last; written before each long step)

- Start: merged `59798bfea8`; `just install`, `uv sync`; typecheck, lint clean; renderer property
  tests 111 pass. Type marker counts in `apps/desktop/src` (rg, tests excluded, judge fakes
  included; to be replaced by types-ts's counting script): `as` casts (not `as const`) 226, `as
  unknown as` 6, `Record<string, unknown>` 11, `JSON.parse` 12, exhaustive `never` 0, `satisfies`
  1, optional fields 134. Full judge at this head running (`r3/judge-start.log`).
- Helpers started from 59798bfea8: `pages`, `settings3`, `hud` (briefs: `r3/briefs/common.md` + the
  Agent prompts; scope in the table above).
- Judge at 59798bfea8: MATCH 26 of 223 but only **51** structure-equal (111 at round 2's end): the
  merged wire made `Profile.display_name/description` and `ConfigSnapshot.explicit` required and the
  judge's fake wire did not send them, so `WireClient` refused profiles and config. Fixed
  `2649f95701` (helpers branched before it; their judge baselines are low for the same reason).
- `c6db516715` transcript: `history.rewound` (forget ids and every client row after them; a
  `removed` set so stale pages and replays never revive one), a reset generation on runs so a page
  read after a reset supersedes runs learned before it (a reset can skip a rewind frame), notices
  keyed by `notice.id`, receipts admit drawn prompts (an admitted prompt the reset shows neither
  running nor queued leaves), exhaustive event switch. Generator gained rewinds between turns;
  fixed counterexamples for the two rules the generator found; broken variants fail
  (`broken/transcript-stale-page-revives-rewound.log`, `transcript-rewind-{trim,supersede}.log`).
- `a2bbb7c588` reply actions: Refresh, edit in place (main's edit field: Enter sends, Escape/blur
  keeps), Restore with main's question; `LiveSession.rerun` = interrupt, wait for the server's end,
  `sessions.rewind` (retried on `busy`), send; sent images from this window's bytes
  (`services.previews`); `hidden` rows skipped, stored `failed_turn` drawn as the failure card.
  e2e `rewind.e2e.test.ts` both shells pass (the model is sent the rewound history).
- Stopped by the 5-hour usage window (~09:45). Resumed ~12:00: wip `de5489443d` (queue/steer
  draft); merged `rewrite/first-principles` 6b35754420 (`95e480c11d`, clean); `just check` had two
  lint errors and 2 new lint disables of mine, fixed `d288c36f1d` (typecheck, lint, fmt, types
  green; desktop 149 pass, tui 47 pass). Queue/steer: `busy.ts` rewritten to main's rule (Steer:
  words only, no card, no slash; Enter mid-turn = the mode, else queue, else stop; classic's
  primary names the action), new e2e `queue.e2e.test.ts` running. Helpers (pages, settings3, hud)
  to review after.
- `bfcbac7e5b` queue/steer: e2e `queue.e2e.test.ts` both shells pass (queue -> "1 Queued" -> runs
  after; Steer after the tool call, drawn as the user's words without the out-of-band marker; Enter
  redirects). Seen once, for the agent lead: an interrupt while the model call waits for its first
  byte (fake provider `delay`) does not cut the call: the stopped turn kept its 4 s reply ("Response
  stopped" under the full text). The test now redirects mid-stream instead.
- Merged settings3 `83a0f03d63` (owed replies re-typed with `s.looseObject`/`parseJson`: the
  wire's `check` is internal now). Judge (`r3c/judge-s3.log`): settings-portal 24/24 and
  settings-classic 24/24 structure-equal (21 each before), all under 1.6 %; new scenarios
  settings-pages-portal 1/4, settings-pages-classic 1/16 (search boxes, custom endpoints, classic
  sub-pages: not done); flow-settings-{portal,classic}/session differ. Left from its slice: search
  boxes, classic sub-pages, custom endpoints form, Restart gateway, Update Hermes, log viewer,
  language menu above its button, start at login.
- Merged pages `df892c671d` with its wip (pixel CSS + `pages.e2e.test.ts`): e2e pages 4 pass (cron
  job create/pause/run/restart/delete and profile create/rename/default/delete, both shells).
  Judge on routes-*/dialogs-* running (`r3c/judge-pages.log`).
- HUD: one helper (`rw/desktop-ui-hud`, brief `r3/briefs/hud2.md`) continues the 1,650-line wip
  draft: merge my branch, `just check`, 10 captures, e2e. Only helper running. Next helper, brief
  written: `r3/briefs/composer.md` (slash and `@` completion, chat-list search and filter).
- Judge for pages (`r3c/judge-pages.log`): routes-portal cron/webhooks/agents/starmap equal
  (session-import, profiles differ: disabled Refresh/host name, two disabled buttons);
  routes-classic cron/webhooks/profiles/agents/starmap equal (session-import differs);
  dialogs-classic/profile-switcher now equal. Pages slice: finished for this round.
- `c1298dac98` approval expiry e2e; full e2e at it: 52 pass (merge point above).
- `364d4923da` toasts + Backend stopped/Restart Hermes (`Backends.restart`: `backend.recycle`, then
  `WireClient.attach` on the new transport, streams resume) + review note. Seen: a send in the
  seconds before the new server answers is refused "not connected" and its words stay; the e2e
  presses Enter again. Main's is the same toast; whether main queues such a send: not checked.
- `e2948febe1` dictation (`voice.transcribe`), e2e both shells (fake mic + command STT provider).
  Host load 37-42 at 12:33 (other leads); one desktop-main timing test failed once under it.
- `c36ba2893d` update hold screen (e2e both shells: live marker -> hold screen -> Start anyway asks
  -> marker removed -> Hermes starts) + the new chat's tab named by its draft (main).
- `4baf6019c0` dead voice controls drawn disabled (Read aloud, Talk to Hermes, Start voice, voice
  menus: waiting on `voice.speak`, tools lead). Cost: portal chat captures lose structure equality
  on "Voice options"/"Talk to Hermes" [disabled] (routes-portal/chat, dialogs-portal model-menu,
  notifications). Kept: the brief's rule outranks the judge for a dead control. 70 more `<button>`s
  without a handler listed in `r3c/dead-controls.txt` (heuristic), handed to the composer helper.
- `3eee56cf25` pixelarticons 2.4.2 (main's pin) under the portal: every mapped codicon draws its
  pixel twin; mapping carried as data `ui/pixel-icons.json`. Renderer bundle +490 KiB (the whole set
  imported by namespace; a per-icon registry would cut it). Portal pixels down everywhere.
- `386e153a0a` agent orbs (main's cyanotype sheet + duotone masks): routes-portal/chat 1.74 -> 1.68 %.
- `e3bbc1998e` classic wing fringes follow the pointer; `dea238aa61` REASONS rows; `b5dead9534`
  palette rows: Update Hermes, Restart gateway work, the rest drawn disabled; `f5bbbc52b1` T22 bug
  the HUD helper's run found (a session named `settings` printed as the Settings page); rpc.md
  "From desktop-ui (round 3)" asks (AttachmentPart.path again, notice kind, interrupt during the
  first-byte wait for the agent lead, voice.speak).
- `cfbd0ae84f` ids on the wire's/bridge's brands (Route.session: SessionId parsed at the location;
  core/ids on isProfileId/parseId). Type counts, renderer (`bun scripts/lint/ts_types.ts`): at
  59798bfea8 casts 76, as-unknown-as 4, Record<string, unknown> 11, JSON.parse 9, lint disables 12,
  satisfies 0, never checks 0; now casts 50, as-unknown-as 2, record 11, JSON.parse 8, disables 12,
  satisfies 1, never checks 7 (lines 17,950 -> 23,237 with the helpers' pages and settings).
- HUD helper finished; merged `d0b59dbfe1` (its ids parsed at entry: boot role, `hud.goto`,
  `hud.changed`). HUD captures (helper's `judge/run6.log`): window-hud-portal, windows-light/dark-
  portal structure-equal (0.06-0.56 %); the 7 others differ only by the disabled voice controls
  (classic bar, Read aloud) and hud-busy's kept difference (REASONS, main `e8b83f37c8`); pixels
  0.001-2.2 % (from 2.8-86 %). e2e `hud.e2e.test.ts` 2 pass at d0b59dbfe1. Composer helper
  started (`rw/desktop-ui-composer`, brief `r3/briefs/composer.md`).
- Composer helper merged `3627345610`: slash and `@` completion (the portal composer is now the
  same contenteditable segment editor as classic, as main's), chat-list search (`sessions.search`
  for older chats) and Filters, chrome controls wired or drawn disabled (waiting-on list in
  `_refs/tmp/desktop-ui-composer/PROGRESS.md`). New scenarios composer-slash/at-*, chat-search-*
  (structure differs only by disabled controls, and the slash list by 5 rows rpc's
  `commands.list` lacks). Interim: the renderer reads `src/hermes/slash/commands.json` at build
  time for the desktop marks (asked of rpc). Full e2e at this head running
  (`r3c/e2e-full-3627345610.log`). settings4 helper started (`r3/briefs/settings4.md`); next after
  it: `r3/briefs/panes.md`.
- Measured real app at load 41 (table above). Briefs ready for the next helpers, one at a time:
  `r3/briefs/composer.md` (completion, search/filter, dead chrome controls), `r3/briefs/settings4.md`
  (settings-pages scenarios, translucency, remaining settings gaps). After those: right sidebar
  (preview/browser pane, files, terminal, git) and capabilities/connections/messaging.

## Interface table

What other leads code against or must provide. Source of truth is the file named.

### What I provide

| Name | Where | One line |
|---|---|---|
| judge `capture`/`compare` | `bun scripts/contracts/desktop/judge.ts` | runs neutral scenarios against main's renderer (goldens) or ours (`<dist>/judge.html`), prints per capture structure equal/differs + pixel diff, `MATCH: n of N` |
| judge `inspect` | `judge.ts inspect [--diff]` | per-capture layout (boxes, pixel-deciding styles, roles, `:root` vars, fonts) and a diff of two layouts |
| renderer build | `just desktop renderer` (`apps/desktop/src/tools/build.ts`) | Bun bundles `src/entry/index.html` into `apps/desktop/dist/renderer/` (relative paths); `--judge` adds `judge.html` |
| renderer package | `apps/desktop/src` = `@hermes/desktop-ui` | tsconfig with DOM + JSX; deps react, react-dom, radix-ui, lucide-react, @tabler/icons-react, @vscode/codicons (main's versions) |
| scenarios | `contracts/desktop/scenarios/*.json`, types in `scripts/contracts/desktop/scenario.ts` | backend-neutral seed + steps; also the data our fake `Backend` serves |
| inventory | `contracts/desktop/INVENTORY.md` | every window, screen, settings view, dialog, menu, flow of main with ids W/S/C/D/M/F |
| locale catalog | `apps/desktop/locales/<locale>.json` | every user-visible desktop string, one file per locale; key type derived from `en.json` |
| `_keys.desktop.json` | `locales/_keys.desktop.json` | language-pack key list, regenerated from `en.json`, byte-identical to main |
| ids | `apps/desktop/src/core/ids.ts` | branded `ConnectionId ProfileId SessionId SubmissionId TurnId ToolCallId RequestId RowId Seq`, `Owner`, `SessionRef`, `refKey` (the only session stringifier) |
| transcript | `apps/desktop/src/transcript/{types,reduce,view}.ts` | pure store per session: `applyFrame applySnapshot applyPage submitLocal refuseLocal addNotice answerLocal`; views `viewMessages openRequests isBusy` |

### What I need from `rpc` (the new backend wire), by priority

My `Backend` port (`apps/desktop/src/ports/backend.ts`, next slice) is shaped by these. The
transcript store is built to them; the reasons are the bug classes.

1. **Per-session event stream with a contiguous `seq`** starting at 1, stamped inside the
   session's single writer so wire order equals seq order (T5). Subscribing takes a cursor;
   the server replays frames after it or answers `truncated` (then I fetch a snapshot).
2. **Every frame carries the ids end to end**: `submission_id` (minted by the client at Enter,
   deduped by the server, T10) on the prompt, its stored row and `turn.started`; `turn_id` on
   every delta, tool event, request and stored row of the turn; a part `index` within the turn
   and a character `offset` on every text/reasoning delta (T1, T2).
3. **Snapshot on open/resync**: `{cursor, epoch, tail rows (newest N), tail_from, has_older,
   live turn (parts so far), open requests, run status}` as of `cursor` (T8, T12).
4. **History pages by cursor**: rows strictly before a row id, newest first, with `has_older`
   and `epoch` (T4). Row ids monotonic per session; rows immutable within an epoch.
5. **`epoch`** bumped by anything that rewrites history (rewind, branch, edit), announced as a
   `history.reset` frame (T3).
6. **Stable conversation id** that survives compression; any rotating storage id stays behind
   the server (T14).
7. **Every request names its owner (connection, profile)**; the server binds that scope before
   the handler runs (T13, T15).
8. Requests (approval, clarify, secret) as `request.opened`/`request.closed{outcome}` frames
   with a `request_id`; answers idempotent per request id (T12).
9. Run status (`running`, `turn_id`) as a frame and in the snapshot: busy is that value only (T8).

Gaps found against the real wire (run 1 resumed):
- **rpc bug:** `_streams.project` does not set `LiveState.last_message` on `turn.started`
  (`src/hermes/rpc/_streams.py:142-145`); a reset between `turn.started` and the first stored
  reply names the previous message, so the turn's prompt goes missing. One line in rpc.
- Turn ends (failure text, interrupted marker, partial reply) are not stored, so a reload or a
  late joiner cannot show them (main stores a `failed_turn` row; agent lead).
- `notice` frames carry no id (keyed by epoch and seq); paged messages carry no turn id (a tool
  call without a result outside the live turn shows as cancelled).
- `Profile` has no display name or description; main shows "Hermes" for `default` and a
  profile's own display name and description in the sidebar and agent pages. Until the wire
  carries them the renderer shows `Hermes` for `default` and the capitalized name otherwise.
- No history rewrite yet (rpc: waits on the agent's rewind/edit).

### What I need from `desktop-main` (Electron, IPC contract)

My `Shell` port (`apps/desktop/src/ports/shell.ts`, next slice): backend endpoint and token for
the window's owner; window controls and window kind (`?win=`); platform and app version;
open external URL, reveal path, file pickers (order kept, T23), clipboard (text, image);
notifications; native menu commands and deep links as events; update state, check, install;
synced UI preferences (versioned per key, T11/T18); zoom. Also the workspace: `bun`, strict
`tsrs`, `oxlint`, `oxfmt`, a renderer build entry for `apps/desktop/src/entry/main.tsx` and
`judge.html` -> `src/entry/judge.tsx`.

## Decisions

| # | Decision | Why |
|---|---|---|
| D1 | React 19 (main pins 19.3.0). | The judge compares accessibility trees and behaviour with main's React+Radix output; React's model fits; nothing else buys enough to justify the risk on the largest surface. |
| D2 | Radix primitives (`radix-ui`, main's 1.7.0) for dialogs, menus, popovers, tooltips, tabs. | The judge's structure check is the aria tree; Radix gives the same roles and focus behaviour main users get. A library is not carried code. |
| D3 | State: one small `Store<T>` primitive (get, set, subscribe, `useStore(selector)` over `useSyncExternalStore`), feature-owned stores built by `createXStore(deps)` in one composition root and passed through context. No nanostores, no react-query, no module-level state. | Main ran three state systems (664 atoms, 210 ref maps, 171 query sites) and 8 transcript copies. One primitive, owned per feature, no globals. |
| D4 | The transcript is one pure reducer per session keyed by wire ids; every view is derived (thread, sidebar preview, cards, busy). | T1-T4, T8, T12 by construction. |
| D5 | Async state through one `latest(scope)` helper (abort on supersede, scope-bound). | T7. |
| D6 | Styling: plain CSS files per component with design tokens as CSS custom properties (token values carried from main as content), cascade layers, `[data-shell]` selecting the token set. No Tailwind. | One styling system; tokens are the single source; no generated class soup to keep equal. |
| D7 | Markdown: parse once to mdast (`mdast-util-from-markdown` + gfm + math), prose rewrites only on `text` nodes, render mdast to React directly; code highlighting lazy. | T21 by construction. |
| D8 | Composer draft is a segment list (`text` / `chip(id)` / `attachment(id)`), never searched by label. | T23. |
| D9 | Routing: a `Route` union parsed once from the hash (`#/settings?tab=...`), one formatter; deep links canonicalized then parsed into the same union. | Paths are contracts; T22 canonicalize-then-check. |
| D10 | Locale copy: one JSON per locale, ICU-subset messages, key type from `en.json`. | Brief; three sources of truth become one. |
| D11 | Both shells stay; shell is a token set + a few layout components chosen by `shell`; wording overlay is data. | Classic is user-selectable. |
| D12 | Tests: fast-check property tests in `apps/desktop/tests/property/*.prop.test.ts` (`bun test`), the judge as the end-to-end check. No mocks of my own code. | FRESH rule 7. |

## Line budget (TypeScript source + CSS, excluding locale data and tests)

Main: 657k TS + 35.5k CSS. Survey's tidy estimate: 280-320k. Target here: about 150k.

| Feature | Budget | Now |
|---|---|---|
| core (ids, store, latest, routes, ports, fakes) | 5k | 0.6k (core + app root) |
| transcript + session (turn, requests, outbox) | 3k | 0.9k |
| i18n code | 0.6k | 0.5k |
| tokens + base components (TS + CSS) | 14k | 0.2k (+1.4k generated tokens.css) |
| app shell + navigation, both shells | 8k | 1.9k |
| conversation view (thread, markdown, code, tools, approvals, clarify, attachments, embeds) | 14k | 0 |
| composer (segments, slash, completion, attachments, voice) | 7k | 0.4k |
| session list, search, projects | 6k | 0 |
| settings (25 views, 43 subpages) + agent settings | 18k | 0 |
| onboarding | 3k | 0 |
| capabilities + connections | 12k | 0 |
| messaging, webhooks, inbox, profiles/agents, command center, starmap, import, library/artifacts, routines/cron, design system | 16k | 0 |
| palette + keybinds | 3k | 0 |
| right sidebar, preview rail, terminal | 8k | 0 |
| secondary windows (hud, quick, pet, wake, pop-outs) | 3k | 0.3k |
| plugin host + SDK surface; Bot Mode; Kanban | 4k + 15k + 3k | 0 |
| updates, billing, notifications | 4k | 0 |
| judge entry + fakes (`src/judge`, `src/entry`), tools | - | 0.8k |
| **total** | **~150k** | **5.7k** (tests 1.2k) |

## Slices (in order; tick with commit id)

- [x] 0 Judge + inventory: `cb743319f9` (inventory), `12af76f572`, `c20e0b3f20`, `bcf597bb9c`,
      `3dfdddb265` (judge, 38 scenarios, 177 golden captures, 0 noisy).
- [x] 1 Locale catalog + proof: `ac93ced772`, `6f536d2a18`, `e4e9d25b8a`, `4b0d1e9544`.
- [ ] 2 Domain core + property tests. Done: ids, transcript (T1-T4, T8, T12 at store level)
      `cb743319f9`; latest (T7), composer draft (T23), drafts (T11), outbox (T10) `a13d09f731`.
      Left: non-interference (T13), rotation (T14), markdown (T21), routes (T22); ports
      `Backend`/`Shell` bound to `@hermes/wire` and `@hermes/desktop-ipc`.
- [~] 3 Tokens and base components: tokens generated from main's resolved `:root` variables
      (`327f7dc2f5`); fonts, wing/robot drawings, noise textures, intro copy as content; codicon
      and tabler icon packages as main uses them. No shared base components yet.
- [~] 4 App shell + navigation, both shells; `judge.html` entry; first judge compare: portal
      chat route `96ff2a3427`, classic chat route `2555374b7a`, wake/pet/Quick Entry windows
      `327e2f4c81` `9e55cac5f4`. Not started: settings/overlay page frame, HUD, browser and
      session pop-out windows, command palette, menus.
- [ ] 5 Conversation view (run 2, in progress).

      **Restated.** A conversation is one session's transcript as the server stores it, plus the
      turn the agent is running now, drawn as main draws it and driven from the composer. Inputs:
      the session's event stream (`session.follow`, replayed from a cursor by `WireClient`), its
      stored pages (`sessions.messages`, newest first, by message id), and the user's actions
      (Enter, Stop, an approval or clarify answer, switching away and back). Outputs: `turn.send`
      with a request id minted at Enter (the user row's id end to end), `turn.interrupt`,
      `turn.respond`. State: the per-session `Transcript` (exists, property-tested), a live
      registry that keeps a session followed while it is shown or running, and the view's derived
      blocks. It must never: draw a row twice or lose one across a replay, a page, a reconnect or a
      switch (T1-T4); show busy from anything but the server's run state (T8); bring back a settled
      prompt card (T12); send a prompt twice (T10); rewrite text inside code (T21). Hard: main's
      presentation rules (a finished turn's work folds into "Worked for 4s" above the answer unless
      it called no tools; "Thought briefly"; tool verbs per tool name; the response footer), the
      session id of a chat not created yet (client-minted with `newSessionId`, created by the first
      `turn.send` with `create`), and the route moving from `/` to `/:id` without a remount losing
      the stream.

      **References read.** opencode `packages/session-ui/src/timeline/projection.ts`,
      `timeline/group-labels.test.ts`, `message/current-tool-state.ts`: a pure projection from the
      stored/live messages to timeline rows, separate from the store, with the turn phase as a small
      machine and group labels computed from the tools used: taken (store -> `conversation/project.ts`
      blocks -> components; labels from a data table); rejected their Solid signals and Effect
      schemas (we have one `Store<T>` and parse at the wire). The TUI (`apps/tui/src/model/
      transcript.ts`) keys rows exactly as ours (request id, `message.started` id, offset deltas);
      not shared as code: it is a mutable class that loads a whole transcript and carries TUI-only
      note rows (slash output, panels), ours is a pure reducer with paged runs and gaps for a
      window that pages history. Both follow the same wire rules, so a later `packages/transcript`
      could hold the reducer if the TUI wants paging.
- [ ] 6 Composer.
- [ ] 7 Session list and search.
- [ ] 8 Settings, every view.
- [ ] 9 Onboarding.
- [ ] 10 Remaining routes and windows.
- [ ] 11 Measurements against main (5 alternating runs): production bundle size, build time,
      time to first render of `#/`.

## Surface status at round 3 (numbers as in the round-2 list below; "works" = e2e in Electron, both shells)

| # | Surface | Status now |
|---|---|---|
| 1 | Conversation | works: send/stream/fold/history/restart/stop, Branch, Copy, Refresh, edit and resend, Restore (`sessions.rewind`), review note, stored steer rows, failed-turn card; sent images only from this window's bytes (rpc: `AttachmentPart.path`); Read aloud disabled (`voice.speak`) |
| 2 | Composer | works: send, stop, attach, model/effort, queue/steer/redirect + "N Queued" stack, dictation (`voice.transcribe`); talk mode disabled (`voice.speak`); slash/`@` completion: helper composer |
| 3 | Chat list | works (open, live state, row menu, agent art); search/filter: helper composer |
| 4 | Approvals, clarify | works, incl. expiry at `expires_at` |
| 5 | Boot, install, failure, setup, update hold | works (hold screen new, e2e) |
| 6 | Settings | 48/48 settings-* structure-equal; Providers accounts/keys, Usage, project dir, Machines; left (helper settings4): settings-pages scenarios (search, custom endpoints, classic sub-pages), translucency, log viewer, start at login, language menu |
| 7 | Palette | works; rows without a command drawn disabled; Restart gateway / Update Hermes work |
| 8 | Menus | works (model/effort/profile/row/agent/tray) |
| 9 | Tabs, tiles, pop-out | one tab per window; pop-out window via row menu |
| 10 | Right sidebar (files, git, terminal, preview) | - (brief `r3/briefs/panes.md`) |
| 11 | Capabilities / Hermes Market | - (plugins catalog has no verbs; skills/toolsets do) |
| 12 | Connections | - |
| 13 | Routines/cron | works (pages helper: create/pause/run/delete, restart-survival e2e) |
| 14 | Library/artifacts | - (no verb) |
| 15 | Messaging, webhooks | webhooks page draws (Enable on `config.set`); messaging - (`secrets.*`/`config.*` would carry it) |
| 16 | Inbox, notifications | toasts work (new); tray works; inbox page - (no verb) |
| 17 | Agents, profiles | works (profiles create/rename/default/delete e2e) |
| 18 | HUD | works (e2e), 3 of 10 captures structure-equal, the rest differ only by disabled voice controls / a kept difference |
| 19 | Quick Entry, pet, wake, browser pop-out | match; browser pop-out still only its empty state |
| 20 | Kanban | draws (`kanban.board`); move/new disabled (`kanban.move` unsupported) |
| 21 | Command center, session import, starmap | draws; import lists nothing (no verb) |
| 22 | Updates | hold screen works; result dialog is main-process; Update Hermes opens the updates page |
| 23 | Themes, dark | works |
| 24 | In-app browser | empty state only (panes brief) |
| 25-29 | Drag/drop, context menus, Bot Mode, pets/billing, plugin host | as round 2 |

Portal icons: main's pixelarticons (new). Agent avatars: main's generated art (new). Classic wing
fringes follow the pointer (new). Translucency: not yet (settings4 brief).

## Surface list (round 2): everything a user can reach, by how many users touch it

Size = `main`'s source lines (TS + CSS, tests excluded) of the directory that holds it. Judge =
golden scenarios (portal/classic pairs unless noted). Needs = what must exist outside the
renderer. Status at round 2's end: **works** (usable against the real backend, e2e in Electron),
**draws** (looks like main, not wired), **helper** (being built on a helper branch), **-** (not
started). Helpers: `settings` (rw/desktop-ui-settings), `menus` (rw/desktop-ui-menus),
`judgecov` (rw/desktop-ui-judgecov), `onboard` (merged `516206335d`).

| # | Surface (inventory ids) | main size | Judge | Needs | Status |
|---|---|---|---|---|---|
| 1 | Conversation: thread, streaming, reasoning, tool rows, fold, footer actions (S2, C2-C5, C8, F1) | 33k `components/assistant-ui` + 32k `app/session` | flow-send-*, routes-*/chat | rpc: tool timings, failure classification | works (send/stream/fold/history/restart/stop; Branch and Copy on a reply; dark theme); read aloud, refresh, edit, restore are buttons only; images in sent messages not shown (rpc: `AttachmentPart.path`) |
| 2 | Composer: send, Stop, attach (+ menu, drop, paste), model/effort pills, voice (C9, C10, C18, C19, M3) | 27k `app/chat/composer` | flow-send-*, dialogs-* | agent/rpc: attachments into the turn; voice: `voice.*` | works (send, stop, attach; model and effort menus, e2e effort pick); queue/steer, slash and `@` completion, voice: - |
| 3 | Chat list / sidebar both shells: rows, groups, pinned, working/needs-input, open, search, filter (C16, M5, M6) | 36k `app/chat/sidebar` | routes-*, dialogs-*, flow-switch-session-* | rpc: per-session run state on the server stream (rows of chats this window did not open) | works (open, live state, row menu: rename/pin/archive/delete/branch/export/copy id/new window, e2e rename); search/filter: - |
| 4 | Approvals and clarify (C6, C7, F2, F7, D12) | 1.1k approval + 1k clarify | flow-approval-* | - | works (approve once/session/always, deny, clarify choices and typed); approval details dialog: - |
| 5 | Boot, first-run install, backend failure, provider setup (D4, F13, no-provider) | 3.4k onboarding + 1.8k overlays | first-run-*, no-provider-* | rpc: `setup.status`, provider OAuth, endpoint probe | works (merged from onboard); rename splash, usage-stats strip: - |
| 6 | Settings, 25 views, 43 subpages, language, shell toggle (S5, F3, F5, F6) | 47k `app/settings` | settings-* (24 each), flow-settings-*, flow-shell-*, flow-locale-* | config schema on the wire; several pages' backends | helper settings2 (first helper merged `50f14c264a`: frame, config rows, most pages, e2e restart-survival) |
| 7 | Command palette, keyboard shortcuts (M1, F18) | 2.7k + 1.5k `lib/keybinds` | dialogs-*/command-palette | - | helper palette |
| 8 | Model picker, effort menu, profile switcher, row and agent menus, notification tray (D2, D15, D17, M3-M6, M9) | ~6k across sidebar/composer/discovery | dialogs-* | `models.set_default`, `sessions.update`, `profiles.activate` exist | model/effort and row menus merged `c1d7f906f1`; profile switcher, tray, agent menu: helper palette |
| 9 | Tabs, tiles, session pop-out window (C13, W2) | 12.7k `components/pane-shell` | window-secondary-* | main: `window.openSession` exists | - (one tab per window today) |
| 10 | Right sidebar: files, git review, terminal; preview rail (C14, C15, D31) | 9k `app/right-sidebar` | - (to capture) | desktop-main: `fs.*`, `git.*`, `terminal.*` exist; operator: any folder, no grant | - |
| 11 | Capabilities: skills, toolsets, MCP, plugins, catalog (S9, D13, D19-D22) | 33k `app/capabilities` | routes-*/capabilities | `skills.*`, `tools.*` exist; MCP and catalog verbs missing | - |
| 12 | Connections/connectors, profile and connection switchers (S8, D17, D19) | in capabilities + 3.7k `app/gateway` | routes-*/connections | desktop-main `connections.*` exist | - |
| 13 | Routines/cron (S13, D25) | 6.3k + 2.8k | routes-*/cron | `cron.*` exist | - |
| 14 | Library/artifacts (S12) | 2.5k + 1.7k | routes-*/artifacts | artifact listing: missing on wire | - |
| 15 | Messaging platforms, webhooks (S10, S11, D24, D26) | 5.5k + 0.7k | routes-*/messaging, webhooks | gateway platform config verbs: missing | - |
| 16 | Inbox, notifications (S14, M9), native notifications | 0.3k + 6.9k `app/discovery` | routes-*/inbox, dialogs-*/notifications | `notify.*` IPC exists | tray: helper menus; inbox: - |
| 17 | Agents and profiles pages, agent settings (S15, S16, S5.26, D18, D35) | 1.4k + 10k | routes-*/profiles, agents | profile display names on the wire | - |
| 18 | HUD window (W3) | 1.5k `app/hud` | window-hud-* | main: `hud.*` exist | - (specified for the next helper: one window kind `hud` = the open chat's thread, compact, over the portal composer with main's HUD placeholder, Voice/Send, plus Reset size and position, Exit HUD mode on `hud.*`; judge `window-hud-*`, `windows-{light,dark}-*/hud`, `relay-*/hud-*`, 10 captures) |
| 19 | Quick Entry, pet, wake, browser pop-out windows (W4-W7) | 0.3k + 3.2k + 0.1k | window-*: matched (8) | relays: main `windows/relay` | draws (match); Quick Entry relay to the main window works `b140233ace`; judgecov real sizes merged |
| 20 | Kanban (S19, D37) | 6.4k `plugins/kanban` | routes-* (no golden yet) | `kanban.*` exist | - |
| 21 | Command center, session import, starmap, design system, move-to-cloud (S4, S6, S7, S17, S18) | 1.3k + 0.4k + 3.7k + (redesign) | routes-* | session import and cloud verbs missing | - |
| 22 | Updates: status, dialogs, hold screen (D33, F16) | 1.7k | - (to capture) | desktop-main next round: update dialogs | - (assumes main-process dialogs) |
| 23 | Themes and dark mode | (tokens) | judgecov adds dark scenarios | prefs key `hermes-desktop-mode-v1` | works: dark tokens and theme rule (judgecov), shells paint from tokens `9879d40c9c` `e5b0561667` (dark chat 3.2 % portal, 1.6 % classic); settings/menus CSS still has light literals |
| 24 | In-app browser (preview webviews) | (right-sidebar + contrib) | window-browser-* (empty state) | desktop-main next round | draws (empty state) |
| 25 | Drag and drop: files onto the chat, tabs, rows (C20) | (composer, pane-shell) | - | `bridge.pathForFile` exists | works for files onto the composer; drop overlay, tab/row drag: - |
| 26 | Context menus (M2), find bar, zoom | 1.6k + 0.4k | - | desktop-main `edit.*`, `window.find` exist | - |
| 27 | Bot Mode (D36) | 47k `plugins/hermes-bots` | - | bots backend verbs | - |
| 28 | Pet generate, usage stats, shared metrics, free tier, billing (D5, D7, D28, D30, S5.17) | ~3k | - | billing and metrics services | - |
| 29 | Plugin host and SDK surface (S20) | 9.8k `app/contrib` | - | plugin API (plugins lead) | - |

## Screen status against the judge

Ids from `contracts/desktop/INVENTORY.md`. `matched` = judge MATCH; `written` = implemented,
not matching yet (with the diff); `-` = not started.

| Ids | Status |
|---|---|
| W3-W7 wake cue, pet window, Quick Entry, browser pop-out (`window-{wake,overlay,quick,browser}-{portal,classic}`) | **matched** (8 captures) `327e2f4c81`, `9e55cac5f4`, `ef09159239` |
| W3 HUD (`window-hud-*`), W2 session pop-out (`window-secondary-*`: main draws the whole portal shell with the chat open, without Inbox in the rail) | - |
| S1 classic (`routes-classic/chat`) | written `2555374b7a`: structure differs only in two random picks (intro line, composer placeholder); pixels 6.2 % |
| S1 portal (`routes-portal/chat`) | written `96ff2a3427`: structure equal, pixels 2.869 % (rough CSS; composer not centred; avatars are plain discs, main draws blobatar art; Notifications count 3 from main's tray items not drawn) |
| everything else | - |

Tokens: `apps/desktop/src/ui/tokens.css` is generated by `bun apps/desktop/src/tools/tokens.ts
<main layout dir>` from main's resolved `:root` variables per shell (the judge's `inspect`
layouts). Pixel work per screen: `judge.ts inspect --target new ... --only s/c`, then
`judge.ts inspect --diff <main layout> <new layout>` (main's layouts for all 177 captures are in
`_refs/tmp/desktop-ui/layout-main/`, 5 min to regenerate).

How to run: `just desktop judge routes-portal/chat` (builds `dist/renderer-judge` with
`judge.html`, then compares). The renderer's judge entry (`src/entry/judge.tsx`) runs the real app
against `src/judge/fake-bridge.ts` and `src/judge/fake-wire.ts` (the scenario's seed served over
the real JSON-RPC wire, pushes mapped to wire events). Known gap in the fake wire: `turn.completed`
does not yet commit the turn's assistant messages (`message.committed`).

## Next steps (in this order)

1. Wire the transcript store (`receive`, `receivePage`, `draw`, `refuse`, `thread`, `prompts`,
   `status`, `paging`) to `WireClient.follow` and a page loop in a session layer; then the
   conversation view (thread, markdown T21, tool
   cards, approvals/clarify) on it, and complete the fake wire's `turn.completed` (commit the
   turn's assistant messages). That unlocks `flow-send-*`, `flow-approval-*`,
   `flow-switch-session-*`, `window-secondary-*`.
2. Pixels for the two chat routes with `inspect --diff` (rail, chat panel, tab strip, status
   bar, avatars: main draws `blobatar` art; Notifications count 3 comes from main's tray items).
   Every other portal capture shares the rail and panel, every classic one the sidebar.
3. Portal overlay page frame (`main` landmark, heading) and the settings home; classic settings
   overlay (`Close settings`, complementary nav).
4. Command palette, model/effort menus (Radix), profile switcher, row menus (`dialogs-*`).
5. The judge's random picks (see "Judge limitations").

## Bug classes

| Class | Test | Status |
|---|---|---|
| T1, T2, T3, T4, T8, T12 (transcript on `@hermes/wire` events) | `src/tests/property/transcript.prop.test.ts` (4 properties), `transcript-counterexamples.prop.test.ts` (8 fixed cases) | passing (`950a4c1350`, merged `eae9aa3289`); broken variants each fail: `broken/transcript-{user-by-text,append-ignoring-offset,notice-dropped-by-text,stale-page-replaces-run,busy-local-latch,cards-without-settled-set}.log` |
| T7 latest-wins | `src/tests/property/latest.prop.test.ts` | passing; broken variant (any reply commits) fails: `broken/latest-any-reply.log` |
| T23 paste order | `src/tests/property/composer-draft.prop.test.ts` | passing; broken variant (chip found by label) fails: `broken/draft-by-label.log` |
| T10 send once | `src/tests/property/send-and-drafts.prop.test.ts` | passing; broken variants (send before journaling; restore without its once check) fail: `broken/outbox-unjournaled.log`, `broken/outbox-restore-twice.log` (the second only through the fixed two-window case; the generator rarely reaches it) |
| T11 drafts | same file | passing; broken variant (close saves the shown copy, `main`'s revival) fails: `broken/drafts-close-writes.log` |
| T22 (renderer: route parse/format) | `src/tests/property/routes.prop.test.ts` | passing `0b8116fe5c`; broken variant (session id not encoded) fails: `broken/routes-unencoded.log` |
| T13 owners | `src/tests/property/owners.prop.test.ts` (refKey injective; drafts non-interference across colliding ids) | passing; broken variant (refKey without owner) fails: `broken/refkey-bare.log` |
| T21 markdown | `src/tests/property/markdown.prop.test.ts` | passing; broken variant (any valued node rewritten as prose) fails: `broken/markdown-any-value.log` |
| T14, T16 (client lane) | - | conversation view (T14 needs the wire's stable id, which rpc provides) |

## Measurements

| What | main | rewrite |
|---|---|---|
| production renderer build, 5 alternating runs (`_refs/tmp/desktop-ui/bin/bench-build.sh`, load 4.6-6.5) | median 3.13 s (3.00-3.79), 4.0 GB max RSS (`vite build`, warm cache; the 28 s of run 1 was a cold first build) | median 0.048 s (0.045-0.050), `bun tools/build.ts` |
| dist size | 52.7 MB, 1,215 files | 6.9 MB, 18 files (of which 5.6 MB locale chunks, 0.6 MB CSS with the codicon font inlined, 0.5 MB fonts) |
| time to first render of `#/` | not measured yet | not measured yet |

Round 2, start-up (load 2.1-2.5, 24 cores; raw: `_refs/tmp/desktop-ui/bench/`):

| What | main | rewrite |
|---|---|---|
| Renderer in the judge's Chromium, `routes-portal` seed, 5 alternating runs (`bun scripts/contracts/desktop/bench.ts <main-dist> <new-dist> 5`): navigation to first render | median 525 ms (514-638) | median 95 ms (93-104) |
| same, to an interactive chat list (a stored chat's row is an enabled button) | median 858 ms (841-956) | median 95 ms (93-104) |
| Real app (Electron, `dist/main.js`, built renderer) against the real backend, spawn to first render (`xvfb-run -a bun src/tests/e2e/bench-launch.ts 5`, 5 warm launches after one that starts the backend) | not measured (main's full app needs main's Electron build and backend) | median 208 ms (204-217); first launch 224 ms |
| same, spawn to an interactive chat list | - | median 305 ms (299-325); first launch (starts the backend) 648 ms |
| same, at `57577ca779` (settings, palette merged; load 6.3-7.1, so not comparable to the row above) | - | render median 246 ms (236-269), list median 341 ms (328-374); first launch 239 / 705 ms |
| same, round 3 at `e3bbc1998e` (main process round 3 dials `gateway attach --start --json`; **load 41 on 24 cores**, other leads' suites running, so not comparable to the rows above) | - | render median 481 ms (448-598), list median 666 ms (623-731); first launch 453 / 1632 ms. Re-measure at a quiet hour. |

Caveats and limiters: in the judge, main talks to the judge's stand-in over a real WebSocket and
loads its large bundle (52.7 MB dist); ours answers in-page, so the chat-list number favours ours
by the socket round trips (a few ms), not by the 760 ms gap, which is main's bundle parse and boot.
In the real app, first render is limited by Electron's own start (desktop-main measured 137 ms
for bare Electron); the list is limited by `hermes gateway attach --start --json`, a Python
process the main process runs on every connect (120 ms alone against a running backend), then
`hello`, `sessions.list`, `profiles.list`, `models.list`, `config.get`. The first launch adds the
backend's own start (~350 ms).

The rewrite's numbers cover a renderer with a few percent of main's screens; they are a baseline
to track, not a comparison of equals. What limits ours: locale chunks dominate the bytes.

## Not checkable on this Linux host

- Pixels on macOS and Windows: golden PNGs come from Chromium's headless shell on Linux
  (renderer-drawn window controls, Linux font fallback); the macOS traffic-light title bar, native
  menus, vibrancy/translucency and Windows title bar overlay cannot be rendered or compared here.
- Native surfaces the judge fakes: file pickers, notifications, tray, global shortcuts, deep links
  from the OS, the real Electron window sizes of HUD/Quick Entry/pet/wake (the judge renders each
  window kind as a 1280x800 page).
- Dark theme: no golden captures it; tokens.css holds only light values.

## Judge limitations found while matching

- Random picks: main draws the classic intro line and the composer placeholder with
  `Math.random` (seeded by the judge). The rewrite draws the same way, but the draw order inside
  main's renderer is not known, so these texts differ (`routes-classic/chat`). Next: log main's
  `Math.random` call sites per capture in the judge and align, or record the picks as intended
  differences.
- `inspect` layouts still clip theme-container values at 200 characters (only `:root` values
  are whole).

## Log

- Run 1 (2026-12-10): merged `rewrite/first-principles` (fast-forward). Neither `rw/desktop-main`
  nor `rpc` had started. Built main's renderer copy. Started judge and locale children.
  Wrote inventory, ids, transcript store + property tests.
- Run 1 resumed after the host restart (2026-12-11): the wip commit `cec221f645` held
  store/kv/latest, composer draft and drafts, outbox, and three property tests. Tests passed but
  one type error; drafts kept Lamport versions nobody read and the T11 test modelled each
  window's composer itself, so no code-level variant could fail it. Rewrote drafts as one
  `DraftSlot` per composer that writes only on a user action; the outbox parses its journal at
  the boundary (`a13d09f731`). Merged `rewrite/first-principles` (`72ec92f73e`); made the
  renderer the package `@hermes/desktop-ui` with its own tsconfig (DOM lib), moved its tests into
  it, fixed lint (`28cad9abe4`). Merge point recorded above.
- (in progress) Helpers started 2026-12-11: `rw/desktop-ui-transcript` (worktree
  `wt2/desktop-ui-transcript`) rebinds the transcript store to `@hermes/wire` events with
  T1-T4/T8/T12 properties; `rw/desktop-ui-inspect` (`wt2/desktop-ui-inspect`) adds `judge.ts
  inspect` (per-element layout and computed style dump + diff) and main's layouts under
  `_refs/tmp/desktop-ui/layout-main/`. Me: renderer build (`bun build` of `index.html` and
  `judge.html`), React deps, design tokens, portal shell for `routes-portal/chat`.
- Run 2 (2026-12-11, in progress): merged `rewrite/first-principles` (`16890380f8`). First run of
  the renderer inside Electron against the real backend (`.venv/bin/hermes`) and the fake model:
  `9308227ea1`, `e15dba5cce`. Found and fixed: (1) main dialed `gateway ensure` and wanted a token,
  but rpc's start contract hands the credential out only through `gateway attach --start --json`
  as a single-use ticket (rpc plan, "desktop start contract"): `main/backend.ts` now runs attach,
  reads `ticket` (falls back to `token` for the stand-in and older backends) and never reuses a
  ticket; (2) React looped forever ("getSnapshot should be cached") on `value?.sessions ?? []`
  before the chat list loaded: the judge never saw it because its fake wire answers before the
  first render; selectors now return the one `NONE`; (3) list rows fell back to the
  untitled placeholder instead of main's `sessionTitle` (title, else first message preview, else
  "Untitled session"). `just desktop renderer-e2e` (new) runs `src/tests/e2e/*.e2e.test.ts`:
  portal and classic open on the chat list, and the packaged Linux build
  (`bun scripts/package.ts --linux --dir` after `just desktop renderer`) does too.
  Next: the conversation (item 2), helpers on settings, onboarding, judge coverage.
  Then (`3cc20b26fe`, `0918618c48`): the conversation end to end. Session layer `session/live.ts`
  (follow + page fill; send draws at Enter under the request id; refusal restores), registry
  `session/conversations.ts` (one `LiveSession` per profile+session for the window's life, so a
  chat switched away from keeps streaming; the server stream reloads the list on
  `sessions.changed`); `conversation/project.ts` (rows -> prompt/response blocks, main's fold
  rule), `thread.tsx`, `markdown.tsx`, `prompt-card.tsx` (approval, clarify, secret),
  `tool-title.ts` (main's tool verbs as a table), composer `attachments.tsx` (+ menu, drop,
  paste, in order). Both shells route `/` and `/:id`. e2e (`src/tests/e2e/`, 23 tests, both
  shells): opens, packaged, send+stream+fold+title, history, restart, stop, approval (the tools
  lead's gate, merged `19d8ea6fa5`), clarify, switch mid-stream, drop-attach, failure. Fixed in rpc
  (`_streams.py`): first reset of a session stream named no `last_message`, so CLI-made chats
  opened empty. Needs written into rpc.md and agent.md (attachments never reach the model;
  failure classification; tool timings; stored failed turn).
- Run 2 resumed after the usage stop (2026-12-11, ~07:00 stop): measurements were already in
  this plan (start-up tables above, raw `bench/launch-real.txt`). Removed the merged helper
  worktrees (classic, judgecov, onboard, inspect, transcript). In progress: verify the wip
  Quick Entry relay (`68c18125c2`), merge `rewrite/first-principles`, fresh e2e + judge run,
  review and merge `rw/desktop-ui-settings` (14 commits) and `rw/desktop-ui-menus` (row menu +
  unfinished model menu wip).
  Done: merged `rewrite/first-principles` (`9af8ca96ce`; REASONS.md rows from both sides);
  `just desktop renderer-e2e` 25 pass 0 fail at that head (log `r2b/e2e-after-merge.log`), so
  every conversation flow still passes in both shells. Quick Entry relay verified against the
  judge (`relay-portal`: quick-ready equal; the main window takes the prompt into a new chat and
  sends it) and committed `b140233ace`. Settings merged `50f14c264a` (conflict: my boot split
  `WindowBasics`/`Services`; the translator, stored prefs and `writePrefs` moved into the basics,
  `settings` and `setLocale` stay in services). Menus merged `c1d7f906f1` with the model/effort
  menu wip, plus `tests/e2e/menus.e2e.test.ts` (rename from the row menu, pick an effort, both
  shells: pass, `r2b/e2e-menus.log`). Full judge before the helper merges running
  (`r2b/judge-before.log`). Removed the settings and menus worktrees (merged). Both slices were
  unfinished, so they went back on the surface list and out again to two new helpers from
  `c1d7f906f1`: `rw/desktop-ui-palette` (`wt2/desktop-ui-palette`: command palette, key table,
  New chat, profile switcher, tray, agent menu, model/effort menus to structure-equal; judge
  dialogs-* + palette captures in locale/theme; e2e Ctrl+K and new chat) and
  `rw/desktop-ui-settings2` (`wt2/desktop-ui-settings2`: settings-* 48 captures, flow-settings,
  flow-shell, flow-locale; one more restart-surviving e2e). Me: the shell's pixels (item 3).
  Judge at `b140233ace` (before the helper merges): **MATCH 26 of 223**, 29 structure-equal, 22
  not captured (runs stopped early); log `r2b/judge-before.log`. Dark captures differed by
  78-98 %: one rule, not many: the first-pass component CSS used main's resolved light colours
  (`#171719 72%`, `#fff`, `#f5f5f5` stand-ins in base.css) instead of the tokens they resolve from.
  Scratch tool `r2b/bin/token-match.ts` evaluates every token in both themes in Chromium and,
  for each element main draws, names the tokens whose light and dark values both equal main's
  (main layouts of `theme-dark-*` and light twins of them, `r2b/layout/`). Portal restyled from
  those tokens plus main's paint rules (window artwork under the frame, panel grain over the
  sidebar fill, stage veil, the frame's 1px edge and 15px radius) `9879d40c9c`: dark chat
  78.3 % -> 3.2 %, light chat 1.91 % -> 1.79 %, send/done 2.56 % -> 2.26 %. Classic `e5b0561667`:
  dark chat 97.6 % -> 6.1 %, session 98.1 % -> 2.7 %, light within 0.05 %. Still literal: the
  settings and menus CSS (helpers' files; same rule to apply after their merge), the
  `needs-input` orange (no token holds it). Reply footer: Branch works (`sessions.branch`
  through the reply's last stored message), Copy through the bridge `9437643401`, e2e both
  shells pass.
  Classic: named picks for intro/placeholder (`b1cabc189e`, routes-classic/chat structure equal);
  the wing art was never styled, plus main's 13px type and sidebar metrics (`dea7fa2bd1`:
  routes-classic/chat 6.2 % -> 1.3 %). Chat windows: no Inbox, no Quick Entry relay
  (`28700a4092`). Full e2e at `2eaa0fce33`: 33 pass (merge point above).
  Palette helper merged `aa2d5caef4` (10 commits): palette + keyboard table, New chat, "New chat
  in" picker, agent menu, tray, classic backend menu; dialogs-* structure-equal 14 of 17 (from 6),
  palette captures in locale/theme 6 of 6; e2e `palette.e2e.test.ts` 7 tests, property
  `palette.prop.test.ts` 8. Left: `dialogs-classic/profile-switcher` (main opens the whole Profiles
  overlay, surface 17); portal new-chat/row-hover differ only by main's transient "Switch model"
  pill (not copied); palette rows that only close (layout toggles, plugins reload, profile
  import/export, bots, pets, update/restart); portal icons use Tabler for main's
  `pixelarticons` (package not installed).
  Settings2 helper merged `57577ca779` (24 commits): settings-portal and settings-classic 21 of
  24 structure-equal each (providers, usage, sessions differ on data main's recording machine had:
  a Claude Code sign-in, a fake backend listing every chat twice and ignoring `archived`); most
  pages under 0.5 % of pixels; dark settings 78.4 % -> 0.56 % (portal); model fallback chain,
  auto-archive (e2e survives restart, both shells), config export/import/reset, classic Command
  Center for usage/system. Not done: classic sub-pages Model > Auxiliary/Subagents/MoA,
  Appearance > Theme/Typography/Window layout/Chat display/Pet, Shortcuts > HUD gesture/Screen
  capture, Machines > Devices/Managed updates; Providers > API keys and Custom endpoints in both
  shells; Appearance/Advanced search does not filter; the language menu opens below (main: above).
  Wire/IPC needs (details `_refs/tmp/desktop-ui-settings2/PROGRESS.md`): IPC
  `settings.defaultProjectDir`; `providers.accounts` (sign-in status); `logs.read`;
  `gateway.restart` and an update action; an active-session count; `connections.setPrimary`
  without re-dialing. One unit-test failure seen once right after the merge under load, not
  reproduced in three runs. Lines: renderer source 25299 (TS + CSS, without generated tokens.css
  and the judge fakes; 5.7k at round 1's end), tests 4070.
  Final at `57577ca779`: e2e 42 pass 0 fail (`r2b/e2e-final-57577ca779.log`). Judge (`r2b/judge-final-57577ca779.log`):
  **MATCH 26 of 223** (unchanged: MATCH needs 0 % pixels), but structure-equal 29 -> 111, none
  missing (22 before), median pixel difference 3.96 % -> 1.39 %, captures under 1 % 28 -> 103, over
  50 % 18 -> 8 (all 8 the HUD window, not built). Over 10 %: HUD (8), classic overlay pages not
  built (profiles, agents, cron, webhooks, session-import, starmap; profile-switcher opens Profiles).
  Next, in order: HUD window (specified, surface 18); classic overlay page frame + Profiles;
  avatars (main's blobatar art, every chat-list capture); images in sent messages (rpc need);
  chat-list search; composer queue/steer and slash completion (`commands.list` exists).
- Resumed run 1, later (2026-12-11): judge entry and fake wire/bridge (`96ff2a3427`), both chat
  routes, tokens from main's layouts, wake/pet/Quick Entry/browser windows (8 of 177 match),
  T22 routes and T13 owners properties, build measurements. Inspect helper merged
  (`645ab724a3`, `ee44dfea31`). Transcript helper's `950a4c1350` (store on `@hermes/wire`
  events) merged in `a3637484e0`; `just check` desktop 117 pass.

## From rpc (round 4, 2026-12-11): what an approval card carries, exactly

Proven end to end through the server with a real `terminal` call (`tests/e2e/test_rpc_approvals.py`, rw/rpc 98ae8354dc):
asked, allowed once, allowed for the session, denied, expired, interrupted while asking. Wire objects:

- `prompt.opened{prompt: ApprovalPrompt}` with `ApprovalPrompt{kind: "approval", id, turn, call, title, detail,
  choices, expires_at}`:
  - `title`: why it asks, `main`'s description from the command detector ("delete in root path", "recursive delete",
    ...). `detail`: what will run, for a command the command line, for `execute_code` the script as
    `execute_code <<'PY' ... PY`. Both are the tools lead's display copy (`hermes.tools.approval.visible`):
    invisible and control characters spelled out (`​`, `\x1b`), runs of padding collapsed. Draw them as given,
    in a monospace block for `detail`; never try to "un-escape" them. The command that runs is the real one, never
    this text. Secrets in `detail` are already redacted on non-local surfaces.
  - `call`: the `tool.started.call` it belongs to (the card sits under that tool row); `turn`: its turn.
  - `choices`: `["once","session","always","deny"]`, or `["once","deny"]` when the detector says the command must
    be asked every time (`main`'s one-shot hard-line commands, or after a smart-approval denial). Show only these.
    `main`'s labels: Allow once / Allow for this session / Always allow / Deny.
  - `expires_at`: Unix seconds (`approvals.timeout` after it opened, default 300), or null for no limit. A
    countdown is optional; the server closes it on time whatever the client does.
- Answer: `turn.respond{session, prompt, answer: {kind: "approval", decision}}` -> `{accepted}`. `accepted: false`
  means another client (or the timer, or a stop) settled it first: drop the card, do not retry.
- `prompt.closed{prompt, outcome}`: `answered` (by any client), `expired` (nobody answered by `expires_at`: the
  tool result says it timed out), `withdrawn` (the turn was stopped or ended). The card goes away on this event,
  not on your own `turn.respond` reply; it never comes back.
- Reconnect: open cards are in `reset.state.prompts` (same objects); a replayed `prompt.opened` whose
  `prompt.closed` also replays nets to nothing.
- After the answer: `tool.finished` for `call` carries the command's output (allowed) or, denied / expired /
  cancelled, `{"status": "blocked", "error": <main's refusal text>}` as the result.

Your round-2 asks, state at rw/rpc c2c6c8b14c (wire change log in `plans/rpc.md`):
- `last_message` on `turn.started` and after a restart: done (D20; your `_streams` seed is in, with a property over
  every reconnect point, `tests/property/test_rpc_reconnect_points.py`).
- Attachments reach the model: pictures go through `Session.run_turn(images=)` (sent natively or described, as `main`
  per route); other files are not inlined yet (no `@file:` context references in the agent).
- Tool timings: `tool.started.started_at` and `LiveTool.started_at` (server clock). For stored rows use the `tool`
  row's `created_at` minus its assistant row's `created_at` (no new field: both rows carry it).
- Profile display names, notice ids, history rewrite (`sessions.rewind` + `history.rewound`), the failed turn's
  stored row (`Message.display_kind = "failed_turn"`): done.
- Not done: `TurnFinished.failure{layer, code, provider, ...}` (needs the agent's `TurnResult` to carry the model
  layer's structured error; asked of the agent lead), `voice.speak` (tools lead).

## From desktop-main (round 3, 2026-12-11)
Everything your plan asks of desktop-main is answered, row by row, in `plans/desktop-main.md` "Round 3 answers to
desktop-ui's plan". In short: any folder opens (no grant channels any more); translucency: send
`appearance.translucency` with the resolved state and thin surfaces under glass (`boot.translucency` has support
and state); the hold screen shows `backend.changed` `held` with Start anyway (`backend.startAnyway`) and Quit; the
backend-stopped toast is the `backend.exited` push and its Restart is `backend.recycle`; `<webview>` with
`browserPartition(profile)` and the `browser.navigate` push; `runtime.repair`; start at login
`gatewayService.*`; `settings.projectDir`/`dataUrlReadMaxMb`; `connections.setPrimary {now: false}`. Two shape
changes you must take on merge: `PreferencesWritten.conflicts` is gone (send `base` for JSON list/record keys:
main rebases), and `fs.readDataUrl` has no `purpose`. `BootFacts.translucency` is optional so your fake bridge
still type-checks.

## From types-ts (round 3, 2026-12-11): the type rules, and your casts by cause

The rules are one page at the top of `plans/types-ts.md` ("The rules"); follow them for new code. In
short: ids are brands made only by a checking guard (never `as SessionId`); data from outside (wire,
IPC, `localStorage`/`sessionStorage`, files, JSON) is parsed once where it enters, and
`Record<string, unknown>` / `JSON.parse` live only in that one function; a `switch` over a wire or
channel union lists every kind (ignored kinds share one empty arm) and ends in
`default: { const _exhaustive: never = x; ... }`; no `as` but `as const` (use `satisfies`, an
annotation, a guard, `instanceof`, or a better type upstream); optional fields only for independent
absence; expected failures are values.

`just check` now runs `just types` (`scripts/lint/ts_types.ts`): your area (`renderer`) has a baseline
that may only shrink; run `bun scripts/lint/ts_types.ts list all renderer` to see every cast with its
cause, and `bun scripts/lint/ts_types.ts update` after you remove some. The lint's cast, record and
switch rules are off for `apps/desktop/src/**` this round so nothing of mine lands in your files; the
other type-aware rules (`no-floating-promises`, `no-misused-promises`, ...) apply to you only where your
tree is already clean.

Your counts at 59798bfea8 (tests, `src/judge/` and `src/tests/` not counted): 76 casts, 4 `as unknown as`,
11 `Record<string, unknown>`, 9 `JSON.parse`, 12 lint disables, 0 `satisfies`, 0 `never` checks.

| cause | n | where | what replaces it |
|---|---|---|---|
| brand | 27 | `core/ids.ts` (9), `menus/session-actions.ts` (5), `conversation/chat-view.tsx` (3), `transcript/order.ts` (2), `relays.tsx`, `sessions/open.ts`, `tab-title.ts`, `status-bar.tsx`, `agent-menu.tsx`, `model-choice.ts`, `project.ts`, `view.ts` | the `session: string` fields in routes, chats and rows should be `SessionId` (type upstream); `core/ids.ts` builds on `isId`/`parseId` from `@hermes/wire` and `isProfileId` from `@hermes/desktop-ipc` (both coming in my first merge point) |
| untyped-input | 20 | `composer/drafts.ts` (3), `session/outbox.ts` (2), `settings/keymap.ts` (2), `settings/store.ts` (2), `settings/transfer.tsx` (2), `i18n/load.ts` (2), `tool-title.ts`, `services.ts`, `thread.tsx`, `markdown.tsx`, `commands.tsx`, `order.ts` (2) | one decoder per stored key (drafts, outbox, keymap, settings export): an `s.object(...)` from `@hermes/desktop-ipc`'s schema combinators, read once where the value leaves storage |
| union-narrowing | 9 | `fields.tsx`, `keybinds.tsx`, `tool-title.ts` (`as MessageKey`), `drafts.ts` (2), `tabs.ts`, `model-menu.tsx`, `markdown.tsx`, `i18n/load.ts` | a guard that checks (`isMessageKey`, `isOneOf(EFFORTS, value)`), or a lookup table typed `satisfies Record<..., MessageKey>` |
| upstream-or-generic | 9 | `boot/remote.tsx` (4 `as never`), `entry/main.tsx`, `status-bar.tsx`, `commands.tsx`, `markdown/parse.ts`, `config-rows.tsx` | `as never` hides a brand (ConnectionId, ProfileId): type the value upstream; object literals: `satisfies` |
| parsed-json | 6 | `notification-tray.tsx`, `keymap.ts`, `notifications.tsx`, `classic-shell.tsx`, `i18n/load.ts`, `tools/tokens.ts` | the same per-key decoders as untyped-input |
| platform-edge | 4 | `entry/main.tsx`, `entry/judge.tsx`, `thread.tsx` (`window as unknown as`), `date-groups.ts` | `window.hermes` is already typed by `@hermes/desktop-ipc/window` (import the type, drop the cast); `Intl.Locale#getWeekInfo`: a guard on `'getWeekInfo' in locale` |
| other | 1 | `markdown/parse.ts` | `satisfies` |

Switches over a union that miss kinds today (`switch-exhaustiveness-check`; add an empty arm for the
kinds you ignore and the `never` default, then the rule can be turned on for you):
`transcript/reduce.ts:181`, `:328`, `app/app.tsx:27`, `conversation/markdown.tsx:18`.

types-ts merge point (2026-12-11): **`257d66e0c2`** carries `wire`, `ipc`, the type-aware lint and the TUI.
None of your files changed. New for you: `isId`/`parseId`/`parseJson`/`isJsonObject`/`field`/`EventOf` from
`@hermes/wire`; `s` (schema combinators incl. `brand`, `union`, `looseObject`, `isOneOf`), `isProfileId`,
`parseProfileId`, `isChannelName` from `@hermes/desktop-ipc`. `Bridge.pathForFile` now takes a `File`.

**Names that changed under your drafts (written against the wire before `257d66e0c2`)**, and what to write
instead; nothing else in `wire` or `ipc` was renamed or removed:
- `@hermes/wire`: `check(name, value)` is now `assertShape`, `parse(name, value)` is now `decode(name, value)`
  (typed by the generated `Types` map: no generic argument, no cast on its result). The generated id brands
  (`SessionId`, `TurnId`, `RequestId`, ...) are as they were; what is new is the one way to make one:
  `parseId('SessionId', text)` (null when it cannot be one) or `isId(...)`, never `as SessionId`;
  `newRequestId()` and `newSessionId()` mint fresh ones.
- `@hermes/desktop-ipc`: `Bridge.pathForFile(file: File)` (it was `(file: Blob)`); `ProfileId` is made
  only by `isProfileId`/`parseProfileId`, and `DEFAULT_PROFILE` is the `'default'` profile (replaces
  `'default' as ProfileId`).

**Second merge point (slice 6, main and preload), what it adds for you** (no file of yours changed): in `s`,
`s.parseJsonText(schema, text)` (the one `JSON.parse`: `Parsed<T>`, never throws), `s.jsonObject` (any
object, fields unread), `s.record(value)` (a map), `s.someOf(item)` (an array keeping the items that parse:
for stored lists another build wrote), `s.withDefault(inner, fallback)` (one bad field in stored data does not
lose the rest), `s.tagged('kind', ...variants)` (variants picked by their literal field: one parse, no
error strings, fit for hot paths), `s.unknown`; and `JsonRecord` (the type a decoder reads fields from).
The cast patterns as they were removed from main, each a model for the same pattern in your tree:
- `JSON.parse(text) as T` → `const read = s.parseJsonText(schemaOfT, text); if (!read.ok) return fallback`
  (`main/json-file.ts` `readJson`, `main/instance.ts` `parseLaunch`).
- `value as Record<string, unknown>` then field reads → `s.isRecord(value) ? value : {}` (a `JsonRecord`), or
  `s.parseJsonText(s.jsonObject, text)` (`main/backend.ts` `parseEnsure`).
- `x as Union` after `includes` → `s.isOneOf(VALUES, x)` with `const VALUES = [...] as const satisfies readonly
  Union[]` (`main/settings.ts` keep-awake, `main/gateway-service.ts`).
- `id as SomeId` → a guard `isSomeId(text): text is SomeId` and one throwing maker for constants
  (`main/connections/registry.ts` `isConnectionId`, `LOCAL_ID`).
- `(error as Error).message`, `(error as NodeJS.ErrnoException).code` → `error instanceof Error ? ... `, or a
  guard like `main/errors.ts` (`errorMessage`, `errnoCode`); the TUI has the same two in `apps/tui/src/errors.ts`.
- `handle as never` / `as ReturnType<typeof setTimeout>` for a timer kept by an injected clock → the clock
  returns a cancel function (`main/children.ts` `Timers`, `main/windows/submit-relay.ts`).
- `obj.on(event as 'focus', fn)` in a loop over event names → one call per name (Electron types `on` per name).
- `String(unknownField ?? '')` (now a lint error, `no-base-to-string`) → read it as text only when it is a
  scalar (`main/json-file.ts` `textOf`).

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
