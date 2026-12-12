# Desktop renderer inventory (`main` 770108ef16)

Every surface a user of the desktop app can reach, taken from `main`'s routes and
`notes/arch/desktop-renderer.md`. Paths are relative to `apps/desktop/src` in `main`.
Each row has an id. The `judge` column names the golden captures in `index.json`
that cover the row (`-` = not captured yet, with the reason in "Not covered" below).
The rewrite's plan (`notes/plans/desktop-ui.md`) tracks each id as matched,
written-not-matching, or not started.

The original has two shells. **Only `portal` (the redesign) is in scope for v1.0.**
Keep the Classic entries and captures as historical references. Check that users with
`hermes.desktop.agentShell.v1=false` can continue their work in Portal. Retiring the
Classic presentation does not remove the underlying workflows from scope.
A second axis, interface mode `advanced | simple` (`store/interface-mode.ts:39`), hides
rows tagged advanced.

## W: windows (`?win=`, `main.tsx:103-128`)

| id | window | entry | notes |
|---|---|---|---|
| W1 | main | `main.tsx` → `App` | all routes below |
| W2 | secondary (session pop-out) | `?win=secondary` | one chat, no sidebar |
| W3 | hud | `?win=hud` | transparent overlay, `app/hud` |
| W4 | browser (preview pop-out) | `?win=browser` | always classic |
| W5 | overlay (pet) | `?win=overlay` | `app/pet-overlay`, transparent |
| W6 | quick entry | `?win=quick` | `app/quick-entry` |
| W7 | wake indicator | `?win=wake` | `app/wake-indicator` |

## S: screens (routes, `app/routes.ts:73-87`, `app/contrib/surfaces.tsx:299-366`)

Overlay routes render as a full-window card over the shell (`OVERLAY_VIEWS`, `routes.ts:161`).

| id | path | view | overlay | portal vs classic |
|---|---|---|---|---|
| S1 | `/` | new chat (landing, composer) | no | portal intro vs classic landing |
| S2 | `/:sessionId` (+ `?owner`) | chat: transcript, composer, sidebar, right rail | no | sidebar differs (`chat/sidebar/portal/`) |
| S3 | `/new`, `/sessions/:id`, `*` | redirects to `/` or `/:id` | - | same |
| S4 | `/move-to-cloud` | move a session to cloud | no | same |
| S5 | `/settings?tab=` | settings (S5.x below) | yes | portal adds agent settings `?agentProfile=` |
| S6 | `/command-center` | command center | yes | same |
| S7 | `/session-import` | import sessions | yes | same |
| S8 | `/connections` | connections (connectors) | no | classic directory vs `connectors/redesign` |
| S9 | `/capabilities` | skills, toolsets, MCP, plugins, catalog tabs | no | wording overlay |
| S10 | `/messaging` | messaging platforms | no | portal list |
| S11 | `/webhooks` | webhooks | yes | same |
| S12 | `/artifacts` | Artifacts (classic) / Library (portal) | no | different page |
| S13 | `/cron` | Cron (classic) / Routines (portal) | yes | different page |
| S14 | `/inbox` | inbox | no | same |
| S15 | `/profiles` | profiles (classic) / agents wording (portal) | yes | wording |
| S16 | `/agents` | agents directory | yes | portal agent settings |
| S17 | `/starmap` | starmap (d3-force graph) | yes | same |
| S18 | `/design-system` | design system reference | no | portal registry |
| S19 | `/kanban` | Kanban plugin route | no | plugin |
| S20 | plugin routes | runtime plugin pages (`$HERMES_HOME/desktop-plugins`) | no | plugin |

### S5: settings views (`app/settings/index.tsx:95-113`, `constants.ts:710-848`)

| id | `?tab=` | subpages (`*-subpages.ts`) |
|---|---|---|
| S5.1 | `config:model` | main, auxiliary, delegation, moa |
| S5.2 | `config:chat` | conversation, output, attachments, context |
| S5.3 | `config:appearance` | general, theme, typography, chat-display, window-layout, pet |
| S5.4 | `config:workspace` | files, projects, checkpoints, desktop |
| S5.5 | `config:safety` | approvals, privacy, shell, network |
| S5.6 | `config:browser` | (single page) |
| S5.7 | `config:memory` | persistent, behavior, profile |
| S5.8 | `config:voice` | speech, transcription |
| S5.9 | `config:advanced` | runtime, terminal, tools |
| S5.10 | `providers` | provider accounts and keys |
| S5.11 | `gateway` (alias `connections`) | connection, devices, sources |
| S5.12 | `web-access` | |
| S5.13 | `keybinds` | shortcuts, hud-gesture |
| S5.14 | `keys` | credentials |
| S5.15 | `vault` | |
| S5.16 | `notifications` | alerts, sounds |
| S5.17 | `billing` | |
| S5.18 | `usage` | |
| S5.19 | `system` | default-directory, screen-capture, managed-updates, updates, uninstall |
| S5.20 | `sessions` | archived |
| S5.21 | `backup` | |
| S5.22 | `plugins` | |
| S5.23 | `about` | |
| S5.24 | Interface (shell toggle) | `app/settings/interface-mode-settings.tsx` |
| S5.25 | language picker | `components/language-switcher.tsx` |
| S5.26 | agent settings (portal, `?agentProfile=`) | overview, collection pages, instructions (`app/agent-settings`) |

### S2: chat surface states

| id | state |
|---|---|
| C1 | empty new chat (landing / intro, starter prompts) |
| C2 | stored transcript: user, assistant text, markdown (lists, tables, links, math, mermaid), code blocks |
| C3 | streaming reply (cursor, partial markdown) |
| C4 | reasoning block (streaming, collapsed, expanded) |
| C5 | tool call: running, completed, failed; tool group fold; embeds (GitHub PR, Linear issue, images) |
| C6 | approval card (command approval: approve once / session / always / deny) |
| C7 | clarify card (questions, typed answer) |
| C8 | error card, interrupted turn, resume exhausted overlay |
| C9 | queued prompts, steer while busy, Stop |
| C10 | attachments in composer and in transcript (image, file, URL) |
| C11 | message actions: copy, edit, branch, rewind, reactions |
| C12 | status stack: goal, heartbeat, loop controls, branches |
| C13 | tiles (several sessions side by side), tab strip, drag to dock |
| C14 | right sidebar: files, git review, terminal (xterm) |
| C15 | preview rail: artifact, file, URL/browser tabs, console |
| C16 | sidebar: session list by profile/gateway, projects, search, filter, unread dot, running arc |
| C17 | titlebar and status bar: model/reasoning menus, connection state, usage |
| C18 | slash command completion, `@` file completion, `/` palette in composer |
| C19 | voice: record, transcribe, speak |
| C20 | drop overlay (drag files onto chat) |

## D: dialogs and sheets (96 files render `Dialog|AlertDialog|ConfirmDialog|Sheet`)

| id | dialog | file |
|---|---|---|
| D1 | confirm (generic host) | `components/confirm-host.tsx`, `ui/confirm-dialog.tsx` |
| D2 | model picker / model visibility | `components/model-picker.tsx`, `model-visibility-dialog.tsx` |
| D3 | language switcher | `components/language-switcher.tsx` |
| D4 | onboarding surface, guide, end | `components/onboarding/{surface,guide,onboarding-end}.tsx` |
| D5 | free-tier sign-in | `components/free-tier/sign-in-dialog.tsx` |
| D6 | send diagnostics | `components/send-diagnostics-dialog.tsx` |
| D7 | shared-metrics consent | `components/shared-metrics/consent-dialog.tsx` |
| D8 | external open failed | `components/external-open-failed-dialog.tsx` |
| D9 | zoomable image | `components/chat/zoomable-image.tsx`, `ui/zoomable.tsx` |
| D10 | prompt overlays | `components/prompt-overlays.tsx` |
| D11 | setup form | `components/ui/setup-form-dialog.tsx` |
| D12 | approval details | `components/assistant-ui/tool/approval.tsx` |
| D13 | catalog advanced | `components/assistant-ui/catalog-advanced-dialog.tsx` |
| D14 | composer URL, compact controls, goal/heartbeat/loop | `app/chat/composer/*` |
| D15 | session actions (rename, delete, archive) | `app/chat/sidebar/session-actions-menu.tsx` |
| D16 | project create / edit / worktree | `app/chat/sidebar/{project-dialog,projects/worktree-dialog,portal/portal-create-project-dialog}.tsx` |
| D17 | profile switcher, remote override | `app/chat/sidebar/{profile-switcher,profile-remote-override-dialog}.tsx` |
| D18 | profiles create / rename / delete | `app/profiles/*-dialog.tsx` |
| D19 | connectors add / connect / disconnect / sheets | `app/capabilities/connectors/**` |
| D20 | catalog detail | `app/capabilities/catalog/catalog-detail-dialog.tsx` |
| D21 | toolset config | `app/capabilities/toolsets/toolsets-tab.tsx` |
| D22 | MCP install deep link, plugin preview consent | `app/contrib/*-dialog.tsx` |
| D23 | settings: provider config, plugin install, vault, personality, pet, model route, cloud mode, connection registry | `app/settings/**` |
| D24 | messaging sheets | `app/messaging/sheets.tsx` |
| D25 | routine sheet (portal) / cron dialogs (classic) | `app/routines/routine-sheet.tsx`, `app/cron/index.tsx` |
| D26 | webhooks | `app/webhooks/index.tsx` |
| D27 | command center dialogs | `app/command-center/index.tsx` |
| D28 | usage stats | `app/discovery/usage-stats-dialog.tsx` |
| D29 | archive skill confirm | `app/learning/archive-skill-confirm-dialog.tsx` |
| D30 | pet generate | `app/pet-generate/*` |
| D31 | right sidebar: file actions, remote picker, review | `app/right-sidebar/**` |
| D32 | preview vault picker, real profile consent | `app/chat/right-rail/*` |
| D33 | updates overlay | `app/updates-overlay.tsx` |
| D34 | starmap share, node context | `app/starmap/*` |
| D35 | agent settings dialogs (new agent, instructions, overview sheets) | `app/agent-settings/*` |
| D36 | Bot Mode dialogs (create, edit profile, group room, members, peers) | `plugins/hermes-bots/*` |
| D37 | Kanban board, drawer, board switcher | `plugins/kanban/*` |

## M: menus, popovers, palettes (90 files render `DropdownMenu|ContextMenu|Popover|Menu`)

| id | menu | file |
|---|---|---|
| M1 | command palette (⌘K; 42 `run:` rows, settings destinations, sessions) | `app/command-palette/index.tsx` |
| M2 | app context menu | `app/context-menu/app-context-menu.tsx` |
| M3 | composer: model pill, reasoning pill, attach, more, voice options, context menu, workspace controls | `app/chat/composer/**` |
| M4 | status bar and portal status menu | `app/shell/statusbar-controls.tsx`, `app/redesign/portal-status-*.tsx` |
| M5 | sidebar: filter, profile dropdown, profile launch, connection switcher, gateway groups, agent menu (portal) | `app/chat/sidebar/**` |
| M6 | session row actions, project menu, base-branch picker | `app/chat/sidebar/{session-actions-menu,projects/*}.tsx` |
| M7 | conversation header, tab overflow (portal) | `app/redesign/portal-{conversation-header,tab-overflow}.tsx` |
| M8 | message reactions | `components/assistant-ui/thread/message-reactions.tsx` |
| M9 | notification tray | `app/discovery/notification-tray.tsx` |
| M10 | capabilities filters, catalog filters, connector category picker | `app/capabilities/**` |
| M11 | settings comboboxes, searchable select, profile scope | `app/settings/**` |
| M12 | right sidebar file tree, terminal rail | `app/right-sidebar/**` |
| M13 | tab dropdown, split button, actions menu, tip bubble | `components/ui/*`, `components/tips/tip-bubble.tsx` |
| M14 | compact tab picker (panes) | `components/pane-shell/tree/renderer/compact-tab-picker.tsx` |
| M15 | Bot Mode and Kanban menus | `plugins/**` |

## F: flows

| id | flow |
|---|---|
| F1 | send a message; stream a reply with reasoning, a tool call and its result, final text |
| F2 | a command needs approval: card, approve, result |
| F3 | open settings, change a value, see it persisted |
| F4 | switch session from the sidebar |
| F5 | switch shell (Settings › Interface) |
| F6 | switch locale (language picker), including RTL (`ar`) |
| F7 | answer a clarify request |
| F8 | interrupt a running turn (Stop), queue and steer while busy |
| F9 | edit / branch / rewind a message |
| F10 | attach files by picker, paste and drop; order kept |
| F11 | slash command completion and dispatch |
| F12 | search sessions; load older transcript pages |
| F13 | first run onboarding; provider setup |
| F14 | profile switch; new profile |
| F15 | reconnect after backend restart (busy state, replay) |
| F16 | update available → install |
| F17 | deep links (`hermes://mcp/install`, `skill`, `open/<route>`, `plugin/install`) |
| F18 | keybinds: 63 rebindable actions (`lib/keybinds/actions.ts`), persisted rebinds |

## Not covered by the judge (and why)

Filled in from `contracts/desktop/README.md` once the judge lands.
