# TUI screen inventory (`hermes --tui`, baseline `main`)

What a user sees and can do in main's terminal UI, screen by screen. Pointers are `path:line` relative to
the baseline root (`/home/dev/workspaces/_refs/hermes-baseline`); `src/` means `ui-tui/src/`, `ink/` means
`ui-tui/packages/hermes-ink/src/ink/`. English strings live in `src/i18n/en/*.ts`; other languages come
from the gateway over `i18n.catalog`, so every quoted string below is the English default.

## 1. Layout

### 1.1 Regions, top to bottom (alternate-screen mode, the default)

The whole app sits inside `<AlternateScreen>` (DECSET 1049) unless inline mode is on (`src/components/appLayout.tsx:657-661`).
A column fills the screen (`appLayout.tsx:662`). Its rows, top to bottom:

| # | Region | Height | Notes / pointer |
|---|---|---|---|
| 1 | Transcript row: optional left widget rail, transcript viewport, 1-col scrollbar, optional right rail | `flexGrow=1`, takes every row the rest leaves | `appLayout.tsx:663-685`, `:284-300` |
| 2 | Prompt zone: approval, clarify, sudo, secret, vault prompts | its own height, `flexShrink=0` | `appLayout.tsx:689-702` |
| 3 | Composer pane (everything below) | its own height | `appLayout.tsx:704-712`, `:442-568` |
| 3a | Queued messages strip | 0 or 2-6 rows | `queuedMessages.tsx:27-57` |
| 3b | `N background task(s) running` (muted) | 1 row when any | `appLayout.tsx:463-467` |
| 3c | Hint row: backtrack hint, else sticky prompt `↳ <text>`, else blank | always 1 row | `appLayout.tsx:324-354` |
| 3d | Goal bar `⊙ goal · 3/20 turns · <title>` | 0/1 | `goalBar.tsx:9-24` |
| 3e | Loop bar `↻ loop · every 45m · 2 runs · next in 44m · <prompt>` | 0/1 | `loopBar.tsx:9-20` |
| 3f | Live agents/process dock | 0..n | `appLayout.tsx:478`, `agentsPanel.tsx:63-147` |
| 3g | Status rule (when `statusBar` is `top`, the default) with 1 blank row above | 2 rows | `appLayout.tsx:479`, `:606` |
| 3h | Widget dock (`dock-top`) | 0..n | `appLayout.tsx:480` |
| 3i | Composer box: floating overlays anchored above it (slash palette, pickers), `?` quick help, the input lines, paste hint | grows with text | `appLayout.tsx:482-557` |
| 3j | `☤ <status>` line (only when the transcript has content but no session is bound) | 0/1 | `appLayout.tsx:563` |
| 3k | Widget dock (`dock-bottom`), then the status rule when `statusBar` is `bottom` | | `appLayout.tsx:565-566` |
| — | Pet sprite: absolute, bottom-right, 3 rows above the bottom, reserves no rows | | `appLayout.tsx:58-127` |

- The composer pane has `paddingX=1` (`appLayout.tsx:454`). The transcript content has `paddingX=1` (`appLayout.tsx:209`).
- When the agents overlay (Ctrl+T) or the journey overlay is open, they replace the transcript AND hide rows 2-4
  entirely (`appLayout.tsx:665-720`).
- Default stack above the prompt: blank row, status rule, prompt line. With the rule at the bottom or off, the composer
  box gets the blank row instead (`appLayout.tsx:484`, `:606`).
- Height division: only the transcript flexes. Every row below it takes its natural height; the transcript shrinks
  to whatever remains (`appLayout.tsx:284-288`, ScrollBox `flexGrow=1 flexShrink=1`).

### 1.2 Transcript viewport and scrollbar

- The transcript is a `ScrollBox` with `stickyScroll`: it follows the tail until the user scrolls up (`appLayout.tsx:284-291`).
- Rows are virtualised: at most 120 rows mounted, overscan 20, cold start 30, at most 12 new rows per commit
  (`src/hooks/useVirtualHistory.ts:19-50`). The transcript keeps at most 800 messages; the intro row is always kept
  as row 0 (`src/config/limits.ts:21`, `src/lib/messages.ts:13-19`).
- Every user row after the first gets a `───` separator line (border colour) above it, with one blank row
  (`appLayout.tsx:214-218`).
- Scrollbar: one column, `marginLeft=1`, never selectable (`appLayout.tsx:296-300`). Nothing is drawn when content fits.
  Otherwise the track is `│` and the thumb is `┃`; thumb height is `max(1, round(vp²/total))`
  (`src/components/appChrome.tsx:979-1046`). Colours come from `scrollbarColors(t, hover, grab)`
  (`appChrome.tsx:994`, `src/components/overlayPrimitives.tsx`). Click jumps; drag moves the thumb (`appChrome.tsx:1004-1024`).
- Sticky prompt: while scrolled up with no user row visible, the hint row above the composer shows `↳ ` (label colour)
  plus the most recent user prompt above the viewport, on one line, truncated (`appChrome.tsx:970-977`,
  `src/domain/viewport.ts:18-50`, `appLayout.tsx:345-350`).

### 1.3 Status line (the "status rule")

One row (`appChrome.tsx:787-951`). Position from `display.tui_statusbar`: `top` (default; also `on`), `bottom`, or
`off` (also YAML `false`); unknown values give `top` (`src/app/useConfigSync.ts:25-33`, `src/app/uiStore.ts:37`).
In native mode only the top position renders (`appLayout.tsx:601`).

Left part, in order (each later segment preceded by ` │ ` in muted colour):

| Segment | Text | Colour | Shown when | Pointer |
|---|---|---|---|---|
| Lead | `─ ` | border | always | `appChrome.tsx:795` |
| Battery | `⚡ 87%` charging / `🔋 87%`, `--%` unknown | by category good/warn/bad/critical | `display.battery` and field `battery` | `:279-283`, `:657` |
| Status slot (idle) | `ready`, `running…`, `summoning hermes…`, `interrupted`, `error…`, any slash reply | `ready`→ok, `error*`→error, `interrupted`→warn, else muted | not busy and no notice | `:239-255`, `:809-813`, `src/app/useMainApp.ts:142-157` |
| Busy ticker | `<frame> <verb>… · <elapsed>` | status colour | busy | `:139-211` |
| Notice | Python-made text with its own glyph (⚠ • ✕ ✓) | error/warn/statusGood/accent | idle and a notice is set; shrinks first | `:285-303`, `:818-824` |
| Model | short model label + effort + `fast` | muted | always | `:564-575`, `:832-835` |
| Context | `12.3k/256k` (prefix `~` when estimated); `<72` cols: `12.3k tok`; no max known: `<total> tok` | muted | fields `context_detail` or `context_pct` | `:642-651` |
| Focus | `◉ focus` | warn | `display.focus_view` | `:843-848` |
| Context bar | `[██░░░░░░░░] 23%` (10 cells, `~` when estimated) | <50 statusGood, ≥50 statusWarn, >80 statusBad, ≥95 statusCritical | ≥72 cols, field `context_pct`, max known | `:213-231`, `:305-310`, `:849-855` |
| Session duration | `7s` / `3m 4s` / `1h 2m` | muted | ≥76 cols, field `duration`, session bound | `:856-861`, `src/domain/messages.ts:130-137` |
| Idle since | `✓ 3s` | muted | ≥76 cols, not busy, after the first turn ended | `:454-475`, `:517-534` |
| Prompt cache | `● live <time left>` / `○ cold` | statusGood / statusWarn | ≥76 cols, field `cache_state`, window known | `:479-501` |
| Compressions | `cmp 3` | ≥10 error, ≥5 warn | ≥80 cols, field `compressions`, count > 0 | `:863-870` |
| Cache hit | `◎ 73%` | ≥70 statusGood, ≥40 statusWarn | ≥96 cols, field `cache_hit` | `:740`, `:871-886` |
| Latency | `◷ 1.2s` | muted | ≥104 cols, field `latency` | `:742`, `:887-892` |
| Tokens/s | `↑ 45 t/s` | muted | ≥110 cols, field `tps` | `:744`, `:893-898` |
| Voice | `voice off`, `voice on`, `+ [tts]`, `● REC`, `◉ STT` | `●` error, `◉` warn, else muted | ≥84 cols, field `voice` | `:899-909`, `src/i18n/en/session.ts:61-65` |
| Live sessions | `2 sessions` (click opens the session switcher) | accent | more than 0 other live sessions | `:714`, `:779-785` |
| Background | `2 bg` | muted | ≥88 cols, field `bg_tasks` | `:911-916` |
| Subagents | `⛓ 2` | muted | ≥92 cols, field `bg_subagents` | `:917-921` |
| Resume hint | `↩ resumes when subagent finishes` / `↩ resumes when N subagents finish` | muted dim | idle with subagents running | `:761-764` |
| Spawn HUD | ` │ d1/3 ⚡2/4+1`, `⏸ paused`, ` │ ⚠ ` at cap | muted → warn (≥66%) → error | delegation active | `:372-431` |

Right part: ` ─ ` (border colour; a single space under 24 cols) then the session title padded with one space each
side, bold accent, when a title is set and field `title` allowed; else the cwd label in label colour
(`appChrome.tsx:693`, `:940-949`).

- Model label: last path segment, `claude-`/`anthropic-` prefix dropped, `-`/`_` become spaces, `4 5` becomes `4.5`
  (`appChrome.tsx:564-572`). Effort is hidden for `medium`/`normal`/`default`; a clamped level shows `ultra→max`
  (`:548-562`).
- Cwd label: `<project> · ~/path (branch)`, `$HOME` shortened to `~`, path cut from the left with `…`, max 28 cells;
  branch over 16 chars becomes `…` + last 15; project name max 18 (`src/domain/paths.ts:1-44`, `useMainApp.ts:1598`).
- `display.status_bar.fields` is a list of names; missing, empty or malformed means "show everything"
  (`useConfigSync.ts:35-47`). Names tested: `battery`, `context_detail`, `context_pct`, `title`, `duration`,
  `cache_state`, `compressions`, `cache_hit`, `latency`, `tps`, `voice`, `bg_tasks`, `bg_subagents` (`appChrome.tsx:638-753`).
  Session count, focus badge, resume hint and spawn HUD ignore the list.
- Budget: status/model/context are pinned. Tail segments are added in the order above only while they fit; none
  is cut mid-segment (`appChrome.tsx:696-767`). The cwd/title side yields first on narrow terminals (`:312-335`).
- Example idle line at 100 cols: `─ ready │ fake model │ 10/256k │ [░░░░░░░░░░] 0% │ 7s │ ✓ 3s │ voice off ─ ~/proj (main)`.
- Busy ticker style from `display.tui_status_indicator`: `kaomoji` (default; catalog faces, 2.5 s per frame),
  `emoji` (`☤ 🌀 🤔 ✨ 🍵 🔮`, 600 ms), `ascii` (`| / - \`, 100 ms), `unicode` (braille spinner, no verb)
  (`appChrome.tsx:36-84`, `src/app/interfaces.ts:66-68`). The verb rotates every 2.5 s through `pondering,
  contemplating, musing, cogitating, ruminating, deliberating, mulling, reflecting, processing, reasoning,
  analyzing, computing, synthesizing, formulating, brainstorming`, padded to a fixed width, starting at a random
  index (`src/content/verbs.ts:8-24`, `appChrome.tsx:150-151`). During compaction the verb freezes on `compacting`
  (`appChrome.tsx:807`). Clocks pause while an overlay covers the rule (`appChrome.tsx:172-174`).

### 1.4 Startup states

- Before anything: the screen is cleared (`ESC[2J ESC[H ESC[3J`), or a single newline in native/Termux mode
  (`src/entry.tsx:67-71`). No TTY on stdin prints `hermes-tui: no TTY` and exits 0 (`entry.tsx:26-29`).
- Frame one: the transcript holds only the intro row with no session info, so the logo banner shows without the
  session panel (`useMainApp.ts:330`, `appLayout.tsx:220-233`). The theme is the cached boot theme if present
  (`uiStore.ts:42-44`).
- Status slot sequence: `summoning hermes…` (initial, `uiStore.ts:36`) → on gateway ready one of `forging session…`
  (new), `resuming…` (`HERMES_TUI_RESUME`), `resuming most recent…` (`display.tui_auto_resume_recent`), or
  `recovering session…` (after a reconnect) (`src/app/createGatewayEventHandler.ts:1100-1165`) → `starting agent…`
  on a legacy gateway that sent no version yet (`src/app/useSessionLifecycle.ts:492`) → `ready`. `setup required`
  when no provider is configured (`useSessionLifecycle.ts:444`). Other values: `switching session…`,
  `reconnecting…`, `closing session…`, `stopped`, `interrupting…`, `interpolating…` (`src/i18n/en/session.ts:13-31`,
  `src/app/useSubmission.ts:214`).
- The composer accepts input before a session exists. A submit then joins the local queue and is sent once the
  session binds (`useSubmission.ts:446-457`).

### 1.5 Native / inline mode

`display.tui_native` (launcher sets `HERMES_TUI_NATIVE`) or `--native`. `HERMES_TUI_INLINE=1` gives inline rendering
without the other native changes; Termux defaults to inline (`src/config/env.ts:50-77`). Native mode changes:
- No alternate screen; rows that scroll off go to the terminal's own scrollback (`appLayout.tsx:654-658`).
- The transcript is not virtualised or scrollable inside the app; every row is mounted in document flow
  (`useVirtualHistory.ts:343-348`). No scrollbar, no sticky prompt, no rewind focus scroller (`appLayout.tsx:296-317`).
- The intro row renders nothing: no logo, no session panel (`appLayout.tsx:220-221`).
- Floating overlays and the `?` help render below the composer in flow, not floating above it (`appLayout.tsx:487-489`,
  `:559-561`, `src/components/helpHint.tsx:27`).
- Status rule only on top (`appLayout.tsx:601`). Mouse tracking off (`env.ts:52-56`). No pet (`appLayout.tsx:722`).
- At exit the screen is cleared with `ESC[2J ESC[H` (`entry.tsx:59-61`, `src/lib/terminalModes.ts:29-41`).

## 2. Intro banner and session panel

The intro is transcript row 0 (`kind: 'intro'`) and scrolls away like any row (`src/domain/messages.ts:9`).

### 2.1 Banner (`src/components/branding.tsx:106-195`)

Width tiers by available columns (`cols - 2`):
- ≥ logo width + 2 (logo is 98 cells): the 6-line `HERMES-AGENT` block-letter logo, then `☤ Nous Research · Messenger
  of the Digital Gods` in muted (`branding.tsx:122-146`, `src/banner.ts:46-53`). Logo line colours top to bottom:
  primary, primary, accent, accent, border, border (`banner.ts:73-80`).
- 58..logo+1: a compact 3-row banner: `──── Hermes Agent ────` (primary), centred tagline (muted), a full rule
  (primary), then a blank line (`branding.tsx:83-104`, `:148-160`).
- 34..57: two lines, `☤ <name>` bold primary (`Hermes` only under 52 cols) and `☤ <tag>`: full tagline ≥64,
  `Messenger of the Digital Gods` ≥46, else `Nous Research` (`branding.tsx:162-194`).
- < 34: nothing (`branding.tsx:62`, `:111-113`).
- A skin can replace the logo and the hero art with Rich-style markup `[#hex]text[/]` (`banner.ts:3-44`, `:85-89`).

### 2.2 Session panel (`branding.tsx:216-534`)

Shown under the banner once `session.info` arrives (`appLayout.tsx:225-232`). Round border (border colour),
padding 2×1, margin-bottom 1 (`branding.tsx:515`).
- Wide layout (≥90 cols and room for 40+ cols of info): left column = the 15-line braille caduceus, a blank line,
  `<model short name>` (accent) + ` · Nous Research` (muted), the cwd (muted), `Session: ` (sessionLabel colour) +
  the short id (sessionBorder colour) (`branding.tsx:368-389`). Caduceus row colours use the palette
  border,border,accent,accent,primary,primary,accent,accent,border,border,muted×5 (`banner.ts:55-74`).
  Right column header: `Hermes Agent v<version> (<release_date>)` bold primary, centred (`branding.tsx:393-400`).
- Narrow layout: no caduceus; model, cwd and session lines head the info column (`branding.tsx:401-419`).
- Session id label: `local-<8 hex>…` shows the 8 hex; a stored `YYYYMMDD_HHMMSS_x` id shows the first 8 hex of its
  sha256 (`src/lib/sessionLabel.ts:1-21`).
- Sections, each an accordion header `▾ `/`▸ ` + bold accent title + muted ` (count)` + muted suffix; click toggles
  (`src/components/accordion.tsx:44-57`):
  - `Available Tools` (open by default): up to 8 toolset rows `name: tool, tool, …+N` (label colour, then a muted/text
    blend); `_tools` suffix stripped; overflow `(and N more toolsets…)` (`branding.tsx:284-314`, `:421-426`).
    While lazy-loading, shimmer skeleton rows (`branding.tsx:296-298`).
  - `Available Skills (N) in K categories` (closed): same row format, `(and N more categories…)`; lazy: braille
    spinner + `scanning skills` (`branding.tsx:257-282`, `:428-446`).
  - `System Prompt — 12,345 chars` (closed; only if non-empty) (`branding.tsx:448-461`).
  - `MCP Servers (N) connected` (closed; only if any): rows `  name [transport]: 12 tools` / `disabled` / `connecting`
    (warn) / `12 tools (lazy)` / `configured` / `failed` (error) (`branding.tsx:316-350`, `:463-477`).
- Footer: `N tools · M skills · K MCP · /help for commands` (`…` instead of counts while lazy)
  (`branding.tsx:479-489`). Then, if behind: bold warn `! 3 commits behind - run hermes update to update`
  (`branding.tsx:491-504`). Then `! <install_warning>` (`branding.tsx:506-510`).
- Slash replies can print other boxed panels in the same style: centred bold title, bold accent section titles,
  `key` padded to 20 + value (`branding.tsx:536-571`).

## 3. Transcript rows

### 3.1 Row model and spacing

- A row is a message with `role` user/assistant/system/tool and an optional `kind` diff/event/image/intro/panel/slash/trail
  (`src/types.ts:143-183`). Each row is `gutter + body`; user gutter = prompt width + 1 (2 cells for `❯`), every other
  gutter = 3 cells; body width = cols − gutter − 4, min 20 (Termux: −2, no min) (`src/lib/inputMetrics.ts:192-211`).
- Glyphs and colours per role (`src/domain/roles.ts:4-9`):

| Role | Glyph | Glyph colour | Body colour |
|---|---|---|---|
| user | `brand.prompt` (`❯`), bold | label | label |
| assistant | `brand.tool` (`┊`) | border | text |
| system | `·` | muted | terminal default |
| tool | `⚡` | muted | muted |

- Spacing (`src/domain/blockLayout.ts:20-92`, `src/components/messageLine.tsx:278-281`): user rows and diff rows have
  one blank line above and below; slash echoes one above; event rows one below; assistant/trail/system rows get one
  blank line above only when the group changes from the row above. Hidden trail rows are skipped for this rule
  (`blockLayout.ts:117-153`). Consecutive tool-only trail rows merge into one panel (`src/lib/liveProgress.ts:20-81`).

### 3.2 User rows

- `❯ text`, with a hanging indent: the glyph sits in a fixed non-selectable box (`messageLine.tsx:322-330`).
  `/skill`, `@ref` and `[[ … ]]` chips are accent; the rest label colour (`messageLine.tsx:249-264`).
- Each sent paste gets a foldable section under the row, indented to the gutter: `▸ Pasted text #N` (bold accent) +
  muted `N lines · click or Ctrl+P to show` / `… to hide`; open body has a single-line left border (`messageLine.tsx:333-338`,
  `src/components/pasteSections.tsx:60-81`, `src/i18n/en/chatBits.ts:76-80`).
- A message over 300 chars that contains a paste chip shows its first 4 words (≤80 chars) + dim `[long message]`
  (`src/domain/messages.ts:11-21`, `src/config/limits.ts:19`).
- Attached images render below the row (`messageLine.tsx:332`). The prompt chosen in rewind browsing shows in reverse
  video (`messageLine.tsx:236`, `:253`).

### 3.3 Assistant rows and streaming

- `┊ ` gutter, markdown body (§3.8); text that contains ANSI codes is shown raw (`messageLine.tsx:215-229`).
- No cursor or spinner on streaming prose; nothing is drawn until the first visible token (`src/components/streamingAssistant.tsx:38-60`).
  The busy feedback is the status-bar ticker (§1.3). Live text keeps the last 16,000 chars / 240 lines, headed by
  `[showing live tail; omitted N lines / M chars]` (`limits.ts:3-4`, `src/lib/text.ts:107-154`, `src/i18n/en/libText.ts:98-103`).
- Finished blocks freeze at blank lines outside fences; only the tail re-parses (`src/components/streamingMarkdown.tsx:91-159`).
  `display.streaming: false` shows text only at completion (`src/app/turnController.ts:831-833`).
- When an assistant row carries a visible tool/thinking panel and text, a separator `└─ ` (border) + dim muted
  `Response` + blank line sits between them (`messageLine.tsx:300-309`, `chatBits.ts:81`).

### 3.4 Reasoning / thinking

- Off unless `display.show_reasoning: true` (`src/app/useConfigSync.ts:373`, `turnController.ts:861-873`).
- Shown as a trail row without a role gutter: header `▸ `/`▾ ` (accent) + `Thinking` (bold text while live, dim muted
  after) + two spaces + dim `~N tokens` (`src/components/thinking.tsx:1063-1081`, `chatBits.ts:47`, `:65`). Tokens =
  reported, else (chars+3)/4 (`thinking.tsx:940-945`).
- Body in the `thinking` colour (default muted), tabs → two spaces, a blinking `▍` cursor (420 ms) while live
  (`thinking.tsx:195-230`, `:644-662`). Lines that are only a status verb (`pondering...`) are dropped
  (`src/lib/text.ts:79-90`).
- Open state: live rows open; settled rows collapsed unless `display.sections.thinking: expanded` or `/verbose details`
  was used (`thinking.tsx:741-807`). Click toggles; Shift/Ctrl-click opens all (`thinking.tsx:1001-1021`).
- Tree rails `├─ `, `└─ `, `│ ` in dim muted (`thinking.tsx:56-84`). A `Σ ~N total` row closes the trail when both
  thinking and tool tokens exist (`thinking.tsx:1254-1267`).

### 3.5 Tool rows

- Panel header `▾ Tool calls (N)  ~N tokens` (open by default) (`thinking.tsx:1100-1117`, `src/domain/details.ts:23-27`).
- Running: a spinner glyph (random braille-art frame set per mount) in the `tool` colour, the label, `(3.4s)` updated
  every 500 ms; under 10 s one decimal, else whole seconds (`thinking.tsx:42-49`, `:899-924`).
- Done: `● ` in the `tool` colour (default accent) + label in text + dim ` (1.2s)` (`thinking.tsx:1133-1150`, `:954-967`).
  Error: label in the error colour; live rows never mark errors because `tool.complete` has no error flag
  (`turnController.ts:954-955`). Stored rows read `call (1.2s) :: detail ✓|✗` (`text.ts:199-204`).
- Label: tool name split on `_` and title-cased, then `("preview")` cut to 64 chars: `Read File("app.ts L1-40")`,
  `Terminal("ls -la")` (`text.ts:170-182`). The preview text comes from the gateway (`agent/display.py`). Connector/MCP
  labels: `<emoji> text  preview` (🔗 🔌 🔎 📖 ⚡), max 72 (`text.ts:185-196`).
- Detail child row (dim muted, error colour on failure), e.g. `Did 3 searches in 1.2s` (`thinking.tsx:852-858`).
  Verbose mode: `Args:` / `Result:` (or `Error:`) blocks, cut to 800 chars / 12 lines (`text.ts:209-242`, `limits.ts:16-17`).
- `Delegate Task…` rows add dim `  (/agents to monitor)` (`thinking.tsx:1140-1145`).
- Inline diffs (`display.inline_diffs`, default on): the gateway diff becomes its own `┊` row holding a ```` ```diff ````
  block, placed where the edit happened (`turnController.ts:596-629`, `useConfigSync.ts:367`). `+` lines
  `diffAddedWord` on `diffAdded`, `-` lines `diffRemovedWord` on `diffRemoved`, `@@` muted, context dim; no line cap in
  the TUI (`src/components/markdown.tsx:826-838`).
- Todo panel under the latest user row: `▾ Todo (2/5)`; items `[x]` done, `[-]` cancelled, `[>]` in progress, `[ ]`
  pending, indented 2 per level (max 4); archived at turn end, collapsed when all done, with `· incomplete · N still
  pending` otherwise (`src/components/todoPanel.tsx:10-95`, `src/lib/todo.ts:5-9`, `chatBits.ts:84-86`, `appLayout.tsx:256`).

### 3.6 System, notice, error, event rows

- System: `· text`. Errors are system rows starting `error: ` (`createGatewayEventHandler.ts:572`, `:595`). Text over
  400 chars folds to `▸ <first line, 120 chars> — 12,345 chars` (`messageLine.tsx:27`, `:197-212`).
- Slash echo: `· /cmd args` in muted (`messageLine.tsx:183-185`, `useSubmission.ts:392`).
- Events: blank gutter + dim muted `◈ model changed` / `personality changed` / `resumed interrupted turn` /
  `background process finished` / `N background agent(s) finished` (`messageLine.tsx:159-172`, `libText.ts:131-139`).
- Failed turn: three lines `<title>. Your message was not answered.`, `Details: …`, and a next step such as
  `Fix the key with /model, then /retry.` (`src/app/userMessages.ts:303-321`, `src/i18n/en/userMessages.ts:12`, `:72-112`).
- With every detail section hidden, the last 2 warnings/errors still show as `✗ text` (error) or `! text` (warn)
  (`thinking.tsx:978-997`).

### 3.7 Timestamps, sections, compact

- `display.timestamps: true` (exactly true): `[HH:MM]` 24-hour local, dim muted, on its own line above user and
  assistant rows only (`messageLine.tsx:32-47`, `:311-320`, `:366-367`, `useConfigSync.ts:379`).
- `display.sections.<thinking|tools|subagents|activity>`: `hidden|collapsed|expanded`. Defaults: thinking expanded,
  tools expanded, activity hidden, subagents follow `display.details_mode` (default `collapsed`). Order: explicit
  section, `/verbose details` override, built-in default, global mode (`src/domain/details.ts:5-74`). Subagent and
  activity panels are never drawn in the transcript (`messageLine.tsx:105-118`).
- `display.tui_compact: true` only removes markdown blank-line gaps; gaps between different block kinds stay
  (`markdown.tsx:723-738`).
- `display.inline_images` (on unless `false`/`off`): images up to 64×16 cells, kitty placeholders or half-blocks
  (`useConfigSync.ts:86-91`, `limits.ts:30-31`, `src/components/inlineImage.tsx:162-169`).

### 3.8 Markdown (`src/components/markdown.tsx`)

| Element | Rendering | Pointer |
|---|---|---|
| Heading `#`..`######`, setext | `#` removed, bold accent, same for every level | `:925-949` |
| Rule | 36 × `─` muted | `:951-961` |
| Bold / italic / strike | nested `**`/`__`, `*`/`_`, `~~` | `:567-598` |
| `==mark==` | diffAddedWord on diffAdded | `:599-604` |
| Inline code | dim accent, backticks dropped | `:573-581` |
| Fence | indented 2, no border; `─ lang` muted label line (not for diff); md fences render as markdown | `:793-807` |
| Syntax colours | strings `syntaxString` (accent), numbers (text), keywords (border), whole-line comments (muted); ts/js/py/sh/go/rust/sql/json/yaml | `src/lib/syntax.ts:44-107` |
| Bullets | `•` muted at every depth, +2 cols per 2 source spaces; tasks `☑`/`☐` | `:1016-1035` |
| Numbered | `N. ` muted (`1)` becomes `1.`) | `:1037-1051` |
| Quote | `│ ` and the line muted, +2 per level | `:1054-1079` |
| Table | indent 2, bold accent header, `─` runs under it, columns 2 spaces apart, left-aligned, no vertical borders; too-tall rows become `Header: value` records | `:383-517` |
| Link | OSC 8 hyperlink, accent underlined; bare URLs shown as is | `:155-184`, `:623-632` |
| Math | `$…$`/`\(…\)` to Unicode italic accent; `$$…$$`/`\[…\]` indented 2; `\boxed` reverse video | `:633-645`, `:847-923`, `src/lib/mathUnicode.ts:685-783` |
| Image | `[image: alt] url` muted | `:557-562` |
| `MEDIA:path` | `▸ ` + underlined accent path (file:// link) | `:751-769` |
| `<summary>x</summary>` | `▶ x` muted; `<details>` dropped | `:1095-1125` |

Spacing: a blank-line run becomes one blank row; a change of block kind adds one blank row (`markdown.tsx:716-738`).

## 4. Composer

### 4.1 Prompt line

- Prompt glyph: the theme's `brand.prompt`, default `❯` (`src/theme.ts:257`); a skin's `branding.prompt_symbol` overrides it
  (`theme.ts:958`). A non-default profile prefixes its name: `work ❯` (`src/lib/prompt.ts:31-35`). Input starting with
  `!` switches the glyph to `$` in the `shellDollar` colour (`prompt.ts:10-12`, `appLayout.tsx:370`, `:515-516`).
  Termux uses `>` (`prompt.ts:1`, `:14-28`).
- The glyph is bold in the `prompt` colour, followed by one blank cell (`appLayout.tsx:129-152`, `src/lib/inputMetrics.ts:5`).
  Typed text is in the `text` colour; `/skill`, `@file:…` refs and `[[ … ]]` chips are in the accent colour
  (`appLayout.tsx:527-545`, `src/domain/composerHighlights.ts:1-30`).
- Wrap width: terminal cols − prompt width − 2, minus 2 more for the scrollbar gutter when at least 24 columns are
  left (`inputMetrics.ts:213-223`). The composer grows with its text; no upper bound except while editing an expanded
  paste (half a page, min 3 rows, scrolled to follow the cursor) (`inputMetrics.ts:178-190`).
- A hidden `♥` can flash at the right edge of the prompt row for 650 ms on "good vibes" events (`appChrome.tsx:577-600`).
- Prior lines of a `\`+Enter continuation show above the live line with a blank prompt column, muted
  (`appLayout.tsx:493-505`).

### 4.2 Placeholders

- Fresh transcript (nothing but the intro): one placeholder picked at random once per launch from
  `Ask me anything…`, `Try "explain this codebase"`, `Try "write a test for…"`, `Try "refactor the auth module"`,
  `Try "/help" for commands`, `Try "fix the lint errors"`, `Try "how does the config loader work?"`
  (`src/content/placeholders.ts:1-9`, `src/i18n/en/chrome.ts:27-35`, `appLayout.tsx:55-56`).
- Later: empty when idle; `Ctrl+C to interrupt…` while busy (`appLayout.tsx:536`, `chrome.ts:24`).
- While dictating, the live speech-to-text partial replaces the placeholder (`appLayout.tsx:55-56`).
- Placeholder colour: `muted` (`appLayout.tsx:542`).

### 4.3 Multiline

- Enter submits. Shift+Enter, Ctrl+Enter, Alt+Enter (Cmd+Enter on macOS) insert a newline
  (`src/components/textInput.tsx:299-305`). A bare LF (Ctrl+J) also inserts a newline on macOS and when
  `WT_SESSION`, SSH, Ghostty or WSL is detected (`textInput.tsx:253-276`).
- A line ending in `\` + Enter moves that line (without the `\`) into a continuation buffer and clears the input; the
  final Enter joins all lines with `\n` (`src/app/useSubmission.ts:590-596`).
- Enter on an empty composer does nothing, except: twice within 450 ms while busy interrupts the turn (keeping busy
  if something is queued); twice within 450 ms while idle with a queue sends the next queued item
  (`useSubmission.ts:29`, `:558-583`).
- Ctrl+G / Alt+G (Cmd+G on macOS) opens `$VISUAL`/`$EDITOR` (else `editor`, `nano`, `pico`, `vi`, `emacs`; `notepad.exe`
  on Windows) on a temp `prompt.md` holding the draft; a zero exit with non-empty text submits it
  (`src/app/useComposerState.ts:905-942`, `src/lib/editor.ts:13`, `:33-51`).

### 4.4 Paste

- Bracketed paste (`ESC[200~ … ESC[201~`) is turned on by Ink and again by the app (`ink/components/App.tsx:336-337`,
  `src/app/useMainApp.ts:91`, `:316-318`). Inside it every byte is literal text (`ink/parse-keypress.ts:362-377`).
- Non-bracketed paste detection: a read that is one line ending in CR is held 250 ms; more input inside that window
  makes the CR part of the paste, otherwise it is Enter. After a read carried a line break, later reads stay paste
  until input is quiet for 250 ms (`ink/parse-keypress.ts:274-322`). Typed text containing `\n` is routed as a paste
  (`textInput.tsx:207`, `:1693-1701`).
- Collapse into a chip when lines ≥ `paste_collapse_threshold` (default 5) or chars ≥ `paste_collapse_char_threshold`
  (default 2000); 0 disables a threshold (`useComposerState.ts:77-85`, `src/app/useConfigSync.ts:238-280`).
  Inside an expanded paste, text is inserted raw (`useComposerState.ts:610-614`).
- Chip label: `[[ <first 16 chars>.. [N lines] .. <last 28 chars> ]]`; short text: `[[ <text> [N lines] ]]`; whitespace
  collapsed, `]]` escaped to `] ]`; N uses compact numbers (`src/lib/text.ts:55-77`, `src/i18n/en/libText.ts:108`).
  The chip is padded with a space when it touches other text (`useComposerState.ts:66-75`). The full text is also
  saved server-side by `paste.collapse` (`useComposerState.ts:621-632`).
- While a chip is in the draft, a muted hint under the input reads `Ctrl+P expand paste to read / edit`; while one is
  expanded, `editing pasted text · Ctrl+P collapse` (`src/components/pasteSections.tsx:86-99`, `chrome.ts:25-26`).
  Ctrl+P expands the chip at the cursor (or the last one) into editable text and folds it back; submit folds it back
  automatically (`useComposerState.ts:285-310`, `useSubmission.ts:586-588`). With no chip, Ctrl+P toggles the paste
  sections of already-sent messages (`src/app/useInputHandlers.ts:363-367`).
- Hotkey paste: Alt+V (`ESC v`), Ctrl+V (`\x16`), Cmd+V on macOS, or right-click with no selection reads the clipboard
  (OSC 52 first over SSH); no text means try a clipboard image (`textInput.tsx:1454-1475`, `:1803-1816`,
  `useComposerState.ts:639-681`).
- A single-line paste that looks like a path (`file://`, `~/`, `./`, `../`, quoted, `C:\`, or `/a/b`, `/a.b`) is first
  tried as an image attach, then `input.detect_drop` (`useComposerState.ts:93-126`, `:561-602`).

### 4.5 Attachments

- Images land as `[[ Image N ]]` tokens (`src/i18n/en/libText.ts:145`, `src/domain/attachments.ts:18`). Deleting the
  token text detaches the image (`useComposerState.ts:313-330`). `/paste` attaches a clipboard image; `/image <path>`
  attaches a file (`src/app/slash/commands/core.ts:458`, `session.ts:267`). Staged copies go to
  `<profile>/cache/images/<uuid>.<ext>` (`src/lib/imageAttachments.ts:124`).
- `@` path completion and `/` command completion: see §6.1.

### 4.6 History

- File `$HERMES_HOME/.hermes_history` (default `~/.hermes`), the classic CLI format: each entry is a blank line,
  `# YYYY-MM-DD HH:MM:SS.mmm`, then each line of the entry prefixed with `+` (`apps/shared/src/node/prompt-history.ts:50-88`).
  Loaded once (last 1000 entries); an entry equal to the previous one is not appended (`prompt-history.ts:7`, `:13-48`, `:58-60`).
- History stores the resolved text (paste chips expanded, image tokens dropped) (`useSubmission.ts:350-357`).
  Slash commands are recorded too (`useSubmission.ts:393`).
- Up on the first visual line (or an empty composer) first walks the queue (if any), else goes back in history;
  the current draft is saved and restored when Down passes the newest entry (`useInputHandlers.ts:591-626`,
  `:859-883`). Up/Down inside multi-line text move between lines (`textInput.tsx:1491-1503`).
- Esc Esc on a draft pushes it to history before clearing, so Up recalls it (`useInputHandlers.ts:161-166`).

### 4.7 Shell: `!cmd` and `{!cmd}`

- `!cmd`: the row `!cmd` is appended as a user row, status `running…`, `shell.exec {command, session_id}`; stdout and
  stderr joined print as a system row; `exit N` prints when the code is non-zero or there was no output; failures print
  `error: …` (`useSubmission.ts:164-207`, `:435-439`).
- `{!cmd}` anywhere in a message: status `interpolating…`, every match runs through `shell.exec`, outputs are spliced in,
  then the message is sent. One failure refuses the whole send: `not sent: {!…} could not run (<reason>) — input retained`
  (`useSubmission.ts:209-244`, `apps/shared/src/interpolation.ts:1-3`, `src/i18n/en/session.ts:36`).

### 4.8 Busy input and the queue

- `display.busy_input_mode`: `queue` (the TUI default, although the Python default is `interrupt`), `steer`, `interrupt`
  (`useConfigSync.ts:49-68`). `/busy` changes it.
- While busy, a plain message: `queue` → held and sent when the turn ends (on the canonical gateway it is admitted at
  once and ordered behind the turn); `steer` → `session.steer`, injected after the next tool call; `interrupt` →
  `session.redirect`, the backend redirects the turn (`useSubmission.ts:276-334`).
- Slash commands are never queued; they run at once even mid-turn (`useSubmission.ts:389-432`).
- Queued-messages strip above the composer: header `queued (N)` (muted dim), up to 3 rows `  1. <one-line preview>`, `…`
  above when scrolled, `  …and N more` below (`src/components/queuedMessages.tsx:7-57`, `src/i18n/en/chatBits.ts:88-92`).
- Editing a queued item: Up with an empty composer selects the first item (Down the last); the header gains
  ` · editing 2 · Ctrl+X delete · Esc cancel`; the row shows `▸` in accent; Enter resends the edited text; Ctrl+X
  deletes it; Esc cancels (`useInputHandlers.ts:572-589`, `:851-853`, `:907-911`).
- `/queue <text>` (or `/q`) enqueues explicitly and prints `queued: "<first 50 chars>…"` (`useSubmission.ts:397-423`).
- Ctrl+K (Cmd+K on macOS) with a queue sends the next queued item now (`useInputHandlers.ts:1042-1049`).

## 5. Key bindings

### 5.1 Global (composer focused, no overlay) — `src/app/useInputHandlers.ts`

"Action" = Ctrl on Linux/Windows, Cmd on macOS (`src/lib/platform.ts:15-16`, `:36-37`).

| Key | Context | Action | Pointer |
|---|---|---|---|
| Ctrl+C | text selected in transcript | copy selection | `:885-889` |
| Ctrl+C | composer has a draft | clear the draft (mid-stream too) | `:86-100`, `:937-948` |
| Ctrl+C | busy, no draft | interrupt the turn | `:950-957` |
| Ctrl+C | idle, empty | exit (dashboard mode: start a new chat instead) | `:964-970`, `:65-77` |
| Ctrl+C | an overlay is open | dismiss it: clarify cancel, approval deny, sudo/secret decline, close pickers | `:471-570`, `:751-775` |
| Esc Esc (≤500 ms) | draft present | discard draft (pushed to history) | `:139-174`, `src/config/timing.ts:20` |
| Esc Esc | busy, no draft, no overlay | interrupt the turn | `:155-158` |
| Esc, then Esc | idle, empty, session, canonical gateway | first shows `esc again to edit previous message`; second opens rewind browsing | `:176-229`, `src/i18n/en/overlays.ts:21` |
| Esc | editing a queued item | cancel the edit | `:851-853` |
| Esc | transcript selection | clear selection | `:855-857` |
| Ctrl+D | empty composer (no text, no chips) | exit; with a draft nothing happens | `:973-983` |
| Ctrl+L | any | clear selection and force a full repaint | `:985-990` |
| Ctrl+O | any | open the model picker (draft kept) | `:362` |
| Ctrl+P | any | expand/collapse paste chip, else toggle sent paste sections | `:366-367` |
| Ctrl+T | any | open the live-agents overlay | `:368` |
| Ctrl+R or F7 | any | collapse/restore the live-agent dock preview | `:917-929` |
| Ctrl+X | composer text selected | cut | `:903-905` |
| Ctrl+X | editing a queued item | delete it | `:907-911` |
| Ctrl+X | otherwise | open the live session switcher | `:913-915` |
| Ctrl+B | default voice key (`voice.record_key`) | start/stop a push-to-talk capture; mode off prints `voice: mode is off — enable with /voice on` | `:628-665`, `platform.ts:84-88` |
| Ctrl+G / Alt+G | any | open `$EDITOR` | `:996-1007` |
| Shift+Tab | no completions | toggle yolo: `yolo on` / `yolo off` / `yolo needs an active session` | `:1009-1030` |
| Tab | completions shown | apply the selected completion | `:1032-1040` |
| ↑ / ↓ | completions shown, input non-empty | move the selection (wraps) | `:786-792` |
| ↑ / ↓ | first/last line | queue edit, then history | `:859-883` |
| Shift+↑ / Shift+↓ | any | scroll transcript 1 row | `:823-829` |
| PageUp / PageDown | any (also under prompts) | scroll half the viewport (min 4 rows) | `:831-838` |
| Wheel | any (also under prompts) | scroll with acceleration; Ctrl/Alt-held = precision 1 row | `:794-821`, `src/lib/wheelAccel.ts:1-80` |
| Ctrl+K | queue non-empty | send next queued item | `:1042-1049` |
| `?` alone | composer | quick-help popup (see below) | `appLayout.tsx:489` |

- Wheel base rows per event: `HERMES_TUI_SCROLL_SPEED` (else `CLAUDE_CODE_SCROLL_SPEED`), default 1, max 20; native
  terminals ramp +0.3 per event under 40 ms up to 6×; xterm.js hosts decay with a 150 ms half-life
  (`wheelAccel.ts:19-40`, `:66-75`).
- While busy, scrolling and typing slow the stream redraw (96 ms / 80 ms batches) until 250 ms idle
  (`timing.ts:1-6`, `useInputHandlers.ts:448-459`).
- `?` quick help: rounded box in primary over the composer: `? quick help  ·  type /help for the full panel  ·
  backspace to dismiss`, `Common commands` (`/help`, `/clear`, `/resume`, `/verbose details`, `/copy`, `/quit`), and
  the first 8 hotkeys (`src/components/helpHint.tsx:7-79`, `chrome.ts:65-79`).

### 5.2 Composer editing — `src/components/textInput.tsx:1440-1783`

| Key | Action |
|---|---|
| ← / → | move by grapheme; with a selection, collapse to its edge |
| Alt/Action+← / → | move by word |
| Shift+arrows, Shift+Home/End | extend selection |
| Home / Ctrl+A (Linux) / Ctrl+A fallback (mac) | start of input; Cmd+A on macOS selects all |
| End / Ctrl+E | end of input |
| Alt+B / Alt+F | word left / right |
| Backspace / Delete | delete grapheme; Alt/Action+Backspace deletes a word; Cmd(super)+Backspace kills to line start; Cmd+Delete kills to line end |
| Ctrl+W | delete word back |
| Ctrl+U | kill to line start |
| Ctrl+K | kill to line end |
| Alt+D | delete word forward |
| Ctrl+Z | undo; Ctrl+Y or Ctrl+Shift+Z redo |
| Alt+V, Ctrl+V | paste from clipboard (text or image) |
| Enter / Shift+Enter … | see §4.3 |
| Mouse | click places cursor; drag selects; double/triple click (≤500 ms) selects all; right-click copies selection else pastes (`textInput.tsx:1785-1846`, `:50`) |

Keys passed through to the global handler even while typing: Ctrl+C, Ctrl+X, Ctrl+O, Ctrl+P, Ctrl+R, Ctrl+T, Tab,
Shift+Tab, PageUp, PageDown, Esc, F7 and the voice key (`textInput.tsx:1932-1946`, `:1448`).

The hotkey table shown in `/help` and `?` is `src/content/hotkeys.ts:8-48` (24 rows on Linux; Cmd/Alt variants on macOS).

### 5.3 Byte sequences and timeouts (`ui-tui/packages/hermes-ink/src/ink/`)

- Enabled on raw-mode start: bracketed paste `CSI ?2004h`, focus events `CSI ?1004h`; when the terminal supports
  extended keys, kitty keyboard push `CSI >1u` (skipped on Ghostty) and xterm modifyOtherKeys `CSI >4;2m`
  (`components/App.tsx:336-354`, `termio/csi.ts:292-334`, `termio/dec.ts:13-46`).
- Mouse presets from `display.mouse_tracking`: `all` = `?1000h ?1002h ?1003h ?1006h`, `buttons` = 1000+1002+1006,
  `wheel` = 1000+1006, `off` = none; booleans and `on/off/1/0/yes/no/full/any/scroll/click` aliases accepted; legacy
  `display.tui_mouse` used only when `mouse_tracking` is absent (`termio/dec.ts:60-100`, `src/app/useConfigSync.ts:93-141`).
  Boot default: `all`, off in native/Termux or with `HERMES_TUI_DISABLE_MOUSE=1`; `HERMES_TUI_MOUSE_TRACKING` wins
  (`src/config/env.ts:35-56`).
- Parsed input: CSI-u `ESC[<code>;<mod>u` (`parse-keypress.ts:23`), modifyOtherKeys `ESC[27;<mod>;<code>~`
  (`:26-31`), SGR mouse `ESC[<b;x;yM/m` (`:68`), X10 mouse, focus `ESC[I`/`ESC[O`, meta `ESC <char>`, and terminal
  replies (DECRPM, DA1, DA2, kitty flags `ESC[?Nu`, cursor position, OSC replies, XTVERSION) (`:13-68`, `:125-190`).
- Incomplete escape sequence flush: 50 ms; inside a paste: 500 ms; a held CR: 250 ms (`components/App.tsx:187-188`,
  `:593-599`, `parse-keypress.ts:282`).
- Double-Esc window 500 ms (`src/config/timing.ts:20`); double-Enter window 450 ms (`useSubmission.ts:29`);
  multi-click 500 ms (`components/App.tsx:157`).

## 6. Slash palette and commands

### 6.1 What typing `/` shows

- The palette appears while typing; no Tab needed. 60 ms after the last keystroke the TUI calls
  `complete.slash {text, session_id?}`; a stale reply is dropped (`src/hooks/useCompletion.ts:103-104`, `:156-170`, `:215`).
  A bare `/` qualifies (`apps/shared/src/slash.ts:11-13`). `/model …` gets no completion (`useCompletion.ts:79-83`).
- A `/word` mid-message completes skills only (`useCompletion.ts:85-101`, `:186-189`). Input ending in `@…`, `./`,
  `../`, `~/`, `/abs`, `C:\` or `word/` calls `complete.path {word, cwd?, session_id?}` (`useCompletion.ts:68`, `:107-119`).
- The backend filters and ranks (prefix, then substring and description words; built-ins keep their order, skills by
  score then usage; max 30 per kind) (`tui_gateway/command_discovery.py:54-63`, `:561-612`). The TUI drops commands it
  cannot run and retired names, and appends widget apps (`useCompletion.ts:22-66`, `src/app/slashOffer.ts:37-51`).
- Frame: double border in `primary`, margin-top 1, padding-x 1, width `max(28, cols-6)`, floating above the composer
  and growing upward over the transcript (`src/components/appOverlays.tsx:443-454`, `:506`, `appChrome.tsx:954-968`).
- At most 16 rows, the window centred on the selection (`appOverlays.tsx:28`, `:304-309`). Row: a space + name
  (`display`) bold in `label`, padded to the widest visible name + 2, then the description (`meta`) in `statusFg`
  (`appOverlays.tsx:461-487`). Selected row: `completionCurrentBg` background, contrast-adjusted bold text
  (`src/components/overlayPrimitives.tsx:81-109`). First row selected on each refresh (`useCompletion.ts:192`).
- Keys: ↑/↓ move and wrap; Tab applies the row from `replace_from`; Enter applies the row, except a fully typed
  command name runs as typed (`/platform` is not swapped for `/platforms`); there is no Esc that only closes it
  (`useInputHandlers.ts:786-792`, `:1032-1040`, `useSubmission.ts:541-555`, `apps/shared/src/slash-input.ts:93-110`).
- RPC failure: one row `completion unavailable` with the error as description (`useCompletion.ts:200-211`).

### 6.2 Catalog and dispatch

- `commands.catalog {session_id?}` gives categories, pairs, `retired` notices and `skillCount`; loaded at gateway ready,
  on each session change and on `skills.changed`; failure adds `command catalog unavailable: <msg>`
  (`src/app/slashCatalog.ts:16-74`, `src/i18n/en/gatewayMsg.ts:22`). It feeds `/help` and name expansion, not the palette.
- On submit a slash line is echoed as a muted `·` row and saved to history, the composer clears, and it runs at once
  even mid-turn (`useSubmission.ts:389-432`). `/queue` and `/q` are parsed before dispatch (§4.8).
- Dispatch order (`src/app/createSlashHandler.ts`): retired name → its notice (`:80-86`); local table by name or alias,
  case-insensitive, `_` = `-` (`:115-123`, `src/app/slash/registry.ts:22-31`); widget app (`:128-137`); catalog spelling
  or unique prefix/substring expansion, else `ambiguous command: a, b, …` (max 6) (`:143-176`); `slash.exec
  {command, session_id}` (`:249-250`); `command.dispatch {name, arg, session_id}` only after a 4018 "use
  command.dispatch" refusal (`:284`, `src/app/userMessages.ts:237-249`).
- `slash.exec` output over 180 chars or 2+ lines opens the pager titled with the capitalised command; shorter output is
  a system row; empty is `/<name>: no output` (`createSlashHandler.ts:182-186`, `:260`).
- Unknown command text comes from Python: `Unknown command /x — nothing was sent. Did you mean /y?` +
  `Type /help for the full list.` (`hermes_cli/cli_unknown_command.py:11-21`). Unsupported on the shared gateway:
  `/<cmd> is not available on the shared gateway yet` (`src/i18n/en/canonical.ts:17`).
- Retired local names: `/density`, `/detail`, `/details` answer e.g. `` `/details` is now `/verbose details`. ``
  (`src/app/slashOffer.ts:10-24`, `src/i18n/en/slash.ts:9`).

### 6.3 Commands handled in the TUI (`src/app/slash/commands/*.ts`)

65 names plus 13 aliases (registry order `src/app/slash/registry.ts:12-20`). Their `help:` strings are never shown:
the palette and `/help` show the backend's descriptions. Paths below are under `src/app/slash/commands/` unless noted.

| Command (aliases) | What it does | Opens | Pointer |
|---|---|---|---|
| `/help` | commands + hotkeys panel | panel | `core.ts:95` |
| `/quit` (`exit`) | exit hermes (refused in dashboard mode) | | `core.ts:129` |
| `/update` | update Hermes; exits TUI with code 42 | | `core.ts:151` |
| `/mouse` (`scroll`) | mouse preset on/off/toggle/wheel/buttons/all | | `core.ts:168` |
| `/clear` (`new`) | new session | confirm | `core.ts:186` |
| `/redraw` | full repaint | | `core.ts:232` |
| `/status` | live session info | pager | `core.ts:241` |
| `/title` | set or show session title | | `core.ts:274` |
| `/timestamps` (`ts`) | `[HH:MM]` on/off/status | | `core.ts:321` |
| `/config` | presentation settings | pager | `core.ts:350` |
| `/fortune` | random or daily fortune | | `core.ts:379` |
| `/copy` | copy selection or last assistant message | | `core.ts:397` |
| `/paste` | attach clipboard image | | `core.ts:458` |
| `/prompt` (`compose`) | compose in `$EDITOR` | editor | `core.ts:464` |
| `/terminal-setup` | write IDE terminal keybindings | | `core.ts:482` |
| `/logs` | gateway log lines (default 20, max 80) | pager | `core.ts:517` |
| `/history` | current transcript | pager | `core.ts:529` |
| `/save` | `[json\|md\|html] [filename] [redact]` | | `core.ts:573` |
| `/statusbar` (`sb`) | on/off/top/bottom; `battery`, `indicator` | | `core.ts:647` |
| `/queue` (`q`) | list/edit/rm/move/clear/add | | `core.ts:684` |
| `/steer` (`s`) | inject after next tool call | | `core.ts:702` |
| `/undo` | undo last exchange | | `core.ts:745` |
| `/rewind` | edit-and-resend or fork from an earlier prompt | rewind | `core.ts:776` |
| `/retry` | retry last user message | | `core.ts:782` |
| `/billing` | balance; `topup`, `upgrade` | billing / subscription | `billing.ts:21` |
| `/bg` (`background`) | background prompt | | `session.ts:121` |
| `/btw` | side question | | `session.ts:143` |
| `/model` | change or show model; bare or `--refresh` | model picker | `session.ts:163-184` |
| `/resume` | browse/switch/resume; `new`; `<id\|title>` | session switcher | `session.ts:239-262` |
| `/image` | attach an image | | `session.ts:267` |
| `/personality` | switch personality | | `session.ts:273` |
| `/compress` | compress transcript | | `session.ts:307` |
| `/branch` (`fork`) | branch the session | | `session.ts:379` |
| `/voice` | on/off/tts/status | | `session.ts:403` |
| `/pet` | toggle, `list`, `scale <n>`, `<slug>` | pet picker | `session.ts:540-550` |
| `/theme` | auto/light/dark | | `session.ts:567` |
| `/skin` | switch skin | | `session.ts:608` |
| `/yolo` | toggle approvals bypass | | `session.ts:632` |
| `/reasoning` | inspect or set effort | | `session.ts:646` |
| `/fast` | normal/fast/ultrafast/status/on/off/toggle | | `session.ts:698` |
| `/busy` | queue/steer/interrupt/status | | `session.ts:742` |
| `/verbose` | tool-output mode off/new/all/verbose; `focus`, `details`, `density` | | `session.ts:789` |
| `/usage` | usage + credits | panel | `session.ts:813` |
| `/stop` | stop background processes | | `ops.ts:175` |
| `/reload` | `.env`, `mcp`, `skills` | | `ops.ts:205` |
| `/browser` | connect/disconnect/status | | `ops.ts:240` |
| `/rollback` | list/diff/restore checkpoints | panel/pager | `ops.ts:295` |
| `/agents` (`tasks`) | spawn-tree dashboard | agents | `ops.ts:412` |
| `/journey` (`learning`, `memory-graph`) | skills + memories timeline | journey | `ops.ts:453` |
| `/replay` | replay a spawn tree `[N\|last\|list\|load <path>]` | agents | `ops.ts:463` |
| `/replay-diff` | diff two spawn trees | agents | `ops.ts:549` |
| `/skills` | browse/inspect/install | skills hub (bare) | `ops.ts:584-590` |
| `/connectors` | connector accounts | connectors | `ops.ts:777` |
| `/plugins` | hub; `enable/disable <name>`, `update` | plugins hub (bare) | `ops.ts:783-790` |
| `/tools` | enable/disable tools | | `ops.ts:815` |
| `/wake` | wake word on/off/status | | `wake.ts:129` |
| `/setup` | run `hermes setup` (suspends the TUI) | | `setup.ts:10` |
| `/widgets-reload`, `/heapdump`, `/theme-info`, `/mem` | rescan `$HERMES_HOME/tui-widgets`; V8 heap snapshot; theme diagnostics panel; heap + rss panel | | `debug.ts:34`, `:51`, `:76`, `:109` |
| `/dialog-test`, `/grid-test`, `/ticker`, `/weather` | demo widget apps | widget | `src/sdk/apps/*.tsx` |

### 6.4 `/help`

Prints a panel into the transcript (not an overlay) (`core.ts:94-125`, `useMainApp.ts:627-631`): title `(^_^)? Commands`
(skin `branding.help_header`) (`theme.ts:261`, `:962`); one section per catalog category with `[command, description]`
rows; `N skill commands available — /skills to browse`; a `TUI` section (`/connectors`, `/verbose details …`,
`/fortune`, `/grid-test`, `/dialog-test`); and `Hotkeys` (the 24-row table of §5.2) (`src/i18n/en/slashCmd/core.ts:8-15`).
Panel style: §2.2 last bullet. Before the catalog loads only the TUI and Hotkeys sections show (`core.ts:99`).

## 7. Pickers and overlays

### 7.1 Placement and priority

- Full-pane: agents (Ctrl+T, `/agents`) and journey replace the transcript, prompt zone and composer (`appLayout.tsx:665-687`).
- Prompt zone (in flow, between transcript and composer), first match wins: approval, billing, subscription,
  connection, rewind, confirm, clarify, sudo, secret, vaultUnlock, vaultSaveLogin, vaultCode
  (`src/components/appOverlays.tsx:89-265`). While any blocking overlay is up the input rows are hidden; status rule
  and queue stay (`appLayout.tsx:491`, `src/app/overlayStore.ts:50-75`).
- Floating (above the composer, absolute `bottom=100%`; in flow below it in native mode), stacked top to bottom:
  sessions, model picker, pet picker, skills hub, plugins hub, connectors, pager, completions (`appOverlays.tsx:318-506`).
- Shared look: `FloatBox` double border in `border`, padding-x 1, margin-top 1, hugs its content (`appChrome.tsx:954-968`).
  Selected row: `▸ ` + chip background `completionCurrentBg`, bold; others two spaces, muted (`overlayPrimitives.tsx:88-142`).
  Titles bold accent; hints muted, truncated; ` ↑ N more` / ` ↓ N more`; `error: <msg>` in label colour; `q` closes,
  Esc goes back (`src/components/overlayControls.tsx:5-30`, `src/i18n/en/pickers.ts:13-17`).
- With a prompt card up, wheel, PageUp/PageDown and Shift+↑/↓ still scroll the transcript; Ctrl+C cancels the card
  (`useInputHandlers.ts:719-784`). A finished turn drops approval, clarify, confirm, sudo, secret and pager
  (`overlayStore.ts:177-192`).

### 7.2 Model picker (`/model`, Ctrl+O) — `src/components/modelPicker.tsx`

- Loads `model.options {session_id?, refresh?, include_unconfigured: true}`; width `clamp(40, 90, cols-6)`; `loading
  models…`, `no providers available` (`:27-29`, `:154-181`, `:592-612`).
- Step 1: `Select provider (step 1/3)`, `Full model IDs on the next step · Enter to continue`, `Current: <model>`, filter
  line `type to filter · ↑/↓ select` or `filter: <q>▎`, 12 row slots, `persist: session · ^g toggle` (or `global`), hint
  `↑/↓ select · Enter choose · ^d disconnect · Esc clear/back · q close` (`:701-783`, `pickers.ts:51-92`).
  Row: `▸ 3. ● Anthropic · 12 models`; `*` current, `○` not authenticated (label colour), suffix `(no key)` /
  `(needs setup)` (`:703-763`). Typing filters (fuzzy); digits go to the filter; Ctrl+U clears; Ctrl+G toggles scope.
- Step 2: `Select model (step 2/3)`, `<Provider> · Esc back`, rows `* N. <model id>` (+ `3×`/`Free` chips and
  `Recommended`/`Other models` groups on usage-window plans), hint `↑/↓ select · Enter next · Esc clear/back · q close`
  (`:817-908`, `pickers.ts:69-108`).
- Step 3 (skipped when the model has no reasoning): `Reasoning effort (step 3/3)`, effort ladder, `none (disable
  reasoning)`, `Keep current effort`, hint `↑/↓ select · Enter switch · Esc back · q close` (`:786-815`).
- Result: runs `/model <id> --provider <slug>[ --reasoning <lvl>] --session|--global` → `config.set {key:'model', …}`
  (canonical: `session.mutate`); `confirm_required` opens a danger confirm `Expensive model selection` / `Switch anyway` /
  `Cancel` (`:57-67`, `useMainApp.ts:1391-1394`, `session.ts:186-212`).
- Key entry for an unauthenticated api-key provider: `Configure <Provider>`, `Paste your API key below (saved to
  ~/.hermes/.env)`, `<KEY_ENV>:`, masked `•` (max 40) or `(empty)`, `Enter save · Ctrl+U clear · Esc back` →
  `model.save_key {slug, api_key}` (`:299-333`, `:615-663`). Ctrl+D: `Disconnect <P>?`, `y/Enter confirm · n/Esc cancel`
  → `model.disconnect {slug}` (`:366-369`, `:666-698`).

### 7.3 Session switcher (`/resume`, Ctrl+X, click on `N sessions`) — `src/components/activeSessionSwitcher.tsx`

- Header `Sessions` + `N live · M resumable`; width `clamp(64, 128, cols-6)`; rows `[+new][live…][history…]`, 12 visible
  (`:19-21`, `:701-719`). Columns: cursor 2, number 5 (` +`, ` 1.`), id 11 (`new`, `current`, id), status/age 11
  (`✎ draft`, `✓ idle`, `… starting`, `? waiting`, `▶ working`, `today`, `yesterday`, `Nd ago`), model/count 18,
  title (`(untitled)`, `closing…`, `deleting…`, `press d again to delete`) (`:24-29`, `:67-85`, `:723-885`).
- Footer: on +new `prompt › <input>`, `New row: type prompt · Enter start · Tab model`; on a live row `Session row: Enter
  switch · Ctrl+D close`; on a stored row `Resumable: Enter resume · d delete`; always `↑↓ move · Ctrl+N new · Ctrl+R
  refresh · Esc close` (`:889-922`, `pickers.ts:146-169`).
- RPCs: `session.list {limit:200}` (+ `scope:'stored'`), polled every 1.5 s; Enter on live `session.activate`, on stored
  `session.resume {cols, session_id}`; Ctrl+D `session.close`; `d d` deletes via `session.delete` or `session.mutate`
  (`:358-485`, `src/app/useSessionLifecycle.ts:287`, `:590-593`, `:708-711`, `src/hooks/useSessionDelete.ts:42-81`).

### 7.4 Skills hub (`/skills`) and plugins hub (`/plugins`)

- Skills: `Skills Hub` / `select a category`; rows `▸ 1. <cat> · N skills`; then `▸ 1. <skill>`; then an inspect view
  (name, category, description, `path: …`) with `i reinspect · x reinstall · Enter/Esc back · q close`. Keys 1-9,0 pick
  within the window. RPC `skills.manage {action: list|inspect|install}` (`src/components/skillsHub.tsx:14-240`,
  `src/i18n/en/hubs.ts:156-171`).
- Plugins: `Plugins Hub`, rows `▸ 1. ✓ name v1.2 [bundled] (disabled)`; Enter/Space toggles via `plugins.manage {action:
  'toggle'}`; Tab switches user/all (`src/components/pluginsHub.tsx:39-200`, `hubs.ts:173-190`).

### 7.5 Approval — `src/components/prompts.tsx:119-213`

- Double border in `warn`. Title bold warn `⚠ approval required · <description>` (default `dangerous command`). Command
  wrapped to cols−8, 10 lines per page; longer: `lines 1–10 of 34 · press v to see the rest before choosing`
  (`src/i18n/en/overlays.ts:8-17`). Rows `▸ 1. Allow once`, `Allow this session`, `Always allow`, `Deny`, `No, and tell
  Hermes what to do instead`. Hint `↑/↓ select · Enter confirm · 1-N quick pick · Esc/Ctrl+C deny`.
- Choices: the gateway's list, else once/session/always/deny; `smart_denied` → once+deny; `allow_permanent: false`
  drops always; `tell` follows deny (`prompts.tsx:42-60`). Tell opens `> ` input: `type what Hermes should do instead ·
  Enter deny and send · Esc back`; the text is steered into the turn, then deny is sent (`src/app/useApprovalAnswers.ts:66-86`).
- Sent: canonical `approval.respond {choice, session_id, execution_generation, prompt_id}`; legacy reply `{choice}`.
  Status `approval needed`; the prompt bell rings (`useApprovalAnswers.ts:53-60`, `src/i18n/en/session.ts:25`).

### 7.6 Clarify — `prompts.tsx:215-447`

- No border. Header `ask` (bold accent) + ` N questions`. Each question `✓|▸|· question`; answers indented in ok colour or
  `(skipped)`. Active question lists `▸ 1. choice` … `N+1. Other (type your answer)`; multi-select adds `[x] `/`[ ] `.
  No choices or Other: `> ` text input. Footer `1/3 answered · ↑/↓ select · Enter lock answer · Tab/Shift+Tab switch
  question · Esc/Ctrl+C cancel` (`confirm and continue` on the last; `Space toggle · ` prefix for multi-select)
  (`:379-444`, `overlays.ts:25-34`).
- Sent: `clarify.lock {request_id, question_id, answer}` per question (multi-select as a JSON array string), or canonical
  single question `clarify.respond {answer, …}`; cancel sends `answer: ''` (`useMainApp.ts:864-960`).
- Recorded in the transcript as a collapsed `Clarify("N questions")` tool row + a user bubble of `question → answer`
  lines; cancel/timeout prints `ask (N questions)` + `  ✓ q → a` / `  · q (no answer)` + `  (cancelled)` / `  (timed out)`
  (`src/app/clarifyTranscript.ts:16-88`, `libText.ts:110-116`).

### 7.7 Sudo, secret, vault — `src/components/maskedPrompt.tsx`

`<icon> <label>` bold warn, muted sub-line, `> ` + input masked with `*`: sudo `🔐 sudo password required`; secret `🔑
<prompt>` / `for <ENV_VAR>`; vault `🔐 Unlock <name> for this session`, `🔑 Save your <site> login`, `🔑 Password for <id>`,
`🔢 Verification code for <site>` (`:9-152`, `src/i18n/en/secure.ts`). Reply `{value}`; Esc/Ctrl+C replies `{value: ''}` and
prints `sudo cancelled` / `secret entry cancelled` / `<name> stays locked` (`useInputHandlers.ts:319-348`).

### 7.8 Confirm, pager, rewind, agents, others

- Confirm: double border (error if danger, else warn), `⚠ <title>` or `? <title>`, detail, rows Cancel (default) then
  Confirm, `↑/↓ select · Enter confirm · Y/N quick · Esc cancel` (`prompts.tsx:449-510`, `overlays.ts:35-39`). Used by
  `/clear`/`/new` (`Clear the current session?` / `Start a new session?`, `This ends the current conversation and clears
  the transcript.`, `No, keep going` / `Yes, clear the session`), skipped with `approvals.destructive_slash_confirm:
  false` or `HERMES_TUI_NO_CONFIRM=1`; `/new` while busy skips it and prints `new session started · the previous one
  keeps running in the background (Ctrl+X to switch)` (`core.ts:195-227`, `src/i18n/en/slashCmd/core.ts:28-39`).
- Pager: FloatBox, optional centred bold primary title, `max(5, rows-6)` lines, hint `↑↓/jk line · Enter/Space/PgDn page ·
  b/PgUp back · g/G top/bottom · Esc/q close (shown/total)`; Enter on the last page closes (`appOverlays.tsx:410-441`,
  `useInputHandlers.ts:372-436`).
- Rewind browse (canonical gateway only): hint line `Browsing transcript · ↑↓/jk scroll · ←→/hl prompts · ↵ edit · f fork ·
  esc back`; Enter prefills and arms `↺ Editing prompt N — Enter rewinds here and sends · Esc Esc cancels`
  (`src/components/rewindBrowse.tsx:64-163`, `src/app/slash/canonicalRewindPicker.ts:96-153`).
- Agents: `Spawn tree` title, Gantt strip, rows, `Enter/t tail · d detail · e steer · x stop · Esc back`
  (`src/components/agentsOverlay.tsx:959-1070`, `ui-tui/README.md:74-92`).
- Pet picker `Pets` (`pet.gallery`, `pet.select`); billing `Top up · balance $X`; subscription; connectors `Connector
  accounts`; journey (`src/components/petPicker.tsx:52-185`, `billingOverlay.tsx:157`, `connectorsOverlay.tsx:250-324`,
  `journey.tsx:166-234`).

## 8. Interrupt, errors and recovery

- Ctrl+C order: clear draft → interrupt a running turn → exit. There is no "press again to exit" step
  (`useInputHandlers.ts:86-100`, `:937-971`). Esc Esc with no draft also interrupts (`:110-124`).
- Interrupt result: the partial reply is kept and ends with a blank line + italic `[interrupted]` (or only
  `[interrupted]`); with nothing in flight a system row `interrupted` (`src/app/turnController.ts:136`, `:420-447`).
  Status `interrupted` (warn) for 1.5 s, then `ready`; `interrupting…` when a queued item waits (`turnController.ts:58`,
  `:450-465`).
- Failed turn (e.g. 429, code `rate_limit`): `The model provider is rate-limiting requests (<provider>). Your message was
  not answered.` / `Details: <raw, ≤300 chars>` / `Wait a moment, then /retry.`; fallback title `The request failed`,
  hint `Send /retry, or switch with /model.` (`createGatewayEventHandler.ts:1860-1886`, `src/i18n/en/userMessages.ts:72-174`).
- `error` event: system row `error: <described>`, status back to `ready`; "no provider" opens Setup Required instead,
  status `setup required` (`createGatewayEventHandler.ts:565-593`). Example rewrite: `This chat is no longer attached to the
  backend (it was idle or the backend restarted). Your history is saved: type /resume to reopen it.` (`userMessages.ts:50-51`).
- Connection (`src/i18n/en/userMessages.ts:14-37`, `useMainApp.ts:1115-1176`):

| Situation | System row | Status |
|---|---|---|
| Socket dropped | `Connection to Hermes lost — reconnecting and reopening your chat…` | `reconnecting…`, then `retrying in Ns (attempt K)` (1 s doubling to 30 s) |
| Gateway exited, within budget (3 per 60 s) | `Hermes stopped unexpectedly — restarting and reopening your chat (the reply in progress was lost).` | `gateway exited`, then `recovering session…` |
| Budget spent | `error: Hermes stopped (exit code N) and could not be restarted. Your chat is saved.` + `Details:` + `/resume` and `hermes doctor` advice | `stopped` |
| Start timeout (`HERMES_TUI_STARTUP_TIMEOUT_MS`, default 15000, min 5000) | warn activity `Hermes is taking longer than usual to start. Still waiting… If it never connects: /logs shows the last backend output; /quit and run \`hermes doctor\`.` | `still starting…` |
| Bootstrap verdict `gateway unavailable: run \`hermes pm repair\`, then restart the TUI` | error activity | `Hermes stopped · /logs for details` |

  (`src/app/gatewayRecovery.ts:7-8`, `src/app/gatewayStartTimeout.ts:21-39`, `apps/shared/src/node/gateway-client.ts:41-42`,
  `src/gatewayClient.ts:11`, `src/localGatewayBootstrap.ts:34`). Protocol noise: status `protocol warning` for 4 s
  (`createGatewayEventHandler.ts:1493-1506`).
- Exit: `/quit`/`/exit`, Ctrl+C or Ctrl+D on an empty idle composer. On the canonical gateway sessions are closed first
  (at most 1.5 s), then exit 0 (`useMainApp.ts:105-141`). Signals: SIGINT 130, SIGTERM 143, SIGHUP 129 (`src/lib/gracefulExit.ts:13-17`).
  The TUI prints nothing itself (`brand.goodbye` `Goodbye! ☤` is never rendered) (`theme.ts:259`). `/update` exits 42 and
  the launcher prints `☤ Launching update...` (`hermes_cli/main_tui_launch.py:548-551`).
- Launcher epilogue, only for exit 0 or 130 and a session with messages (`main_tui_launch.py:536-537`,
  `hermes_cli/chat_launch.py:62-101`):

```
Resume this session with:
  hermes --tui --resume <id>[ -p <profile>]
  hermes --tui -c "<title>"            (only if titled)

Session:        <id>
Title:          <title>                (only if titled)
Messages:       <n>
Tokens:         <sum> (in X, out Y, cache Z, reasoning R)
```

## 9. Session resume

- `hermes --tui --resume <id|latest>`, `-c [name]`: the launcher resolves the id, changes into the session's recorded
  cwd (or prints `⚠ session's recorded dir is gone (<dir>); staying in <cwd>`), and sets `HERMES_TUI_RESUME=<id>`
  (`hermes_cli/main.py:1274-1366`, `main_tui_launch.py:510-515`). Errors are printed by Python before the TUI starts,
  e.g. `No previous TUI session found to resume.` (`main.py:1330-1339`).
- In the TUI: status `resuming…`, then `session.resume`; the transcript becomes `[intro panel, replayed rows…]` with no
  "resumed" notice (`createGatewayEventHandler.ts:1119-1124`, `useSessionLifecycle.ts:673-801`). Replay: user, assistant,
  system rows as bubbles; tool rows fold into the next assistant reply's tool panel (all marked ✓); hidden rows skipped;
  timeline rows become `◈` events; saved timestamps kept (`src/domain/messages.ts:61-128`). Scrolled to the bottom at 0,
  80 and 240 ms (`src/app/sessionResumeView.ts:10-41`). A still-running session restores busy and its streaming text
  (`useSessionLifecycle.ts:732`, `:759`).
- Unknown id: `error: <message>` (gateway 4007 `session not found`) and status `ready` (`useSessionLifecycle.ts:777-797`).
- `display.tui_auto_resume_recent: true` resumes the newest session at start (`createGatewayEventHandler.ts:1126-1160`).
- `HERMES_TUI_RESUME_ARGV`, `HERMES_TUI_RESUME_SESSION_ONLY`, `HERMES_TUI_OWNER_PID`, `OSC7577_TOKEN` only feed OSC 7577
  (§12); they are read and removed from env at start (`src/lib/programResume.ts:58-90`).

## 10. Resize

- Column changes are coalesced: the first resize applies at once, the rest at most every 32 ms, the last always lands
  (`useMainApp.ts:297-314`, `src/config/timing.ts:8-14`).
- Rows are keyed on width, so every visible row reflows; cached row heights are scaled by old/new cols and the mount
  range is frozen for 2 renders while heights are re-measured (`useVirtualHistory.ts:38-42`, `:195-215`).
- If the view was pinned to the bottom it is re-snapped 100 ms after the last resize; a manual scroll in that window
  wins; otherwise the scroll offset is kept (`useMainApp.ts:796-827`). Legacy gateways also get `terminal.resize {cols}`.
- Width-driven tiers re-evaluate: banner tiers (§2.1), wide/narrow session panel, status-bar segments and context
  form (§1.3), composer wrap width, overlay widths `clamp(min, max, cols-6)`. The transcript keeps its content; nothing is
  re-requested from the backend.

## 11. Themes and skins

- Only two built-in palettes: dark and light (`src/theme.ts:319-432`). `HERMES_TUI_THEME` accepts only `light`/`dark`
  (`theme.ts:720-728`). Named looks are Python skins: `default`, `ares`, `mono`, `slate`, `daylight`, `warm-lightmode`,
  `poseidon`, `sisyphus`, `charizard` (`hermes_cli/skin_engine.py:63-299`), plus `$HERMES_HOME/skins/*.yaml`.
- The gateway sends the skin in `gateway.ready.skin` and `skin.changed`: `name, colors, light_colors, dark_colors,
  branding, banner_logo, banner_hero, tool_prefix, help_header` (`tui_gateway/change_watcher.py:39-56`). The TUI overlays
  the polarity block on `colors` and maps keys to tokens (`ui_accent`/`banner_accent` → accent, `ui_border` → border,
  `ui_primary`/`banner_title` → primary, `banner_dim` → muted, `ui_label` → label, `status_bar_*`, `completion_menu_*`,
  `diff_*`, `syntax_*`), then enforces contrast floors (`createGatewayEventHandler.ts:131-231`, `theme.ts:840-971`,
  `:474-543`). A skin with `background` also sets the terminal default colours with OSC 10/11, restored by OSC 110/111 at
  exit (`terminalModes.ts:43-98`).
- Polarity: `HERMES_TUI_LIGHT` > `HERMES_TUI_THEME` (shell or `display.tui_theme` auto/light/dark, `/theme`) > OSC 11 reply
  or cached background (`HERMES_TUI_BACKGROUND`, luma ≥ 0.6 = light; `#000000` distrusted) > `COLORFGBG` (7 or 15 = light)
  > `TERM_PROGRAM=Apple_Terminal` (light) > dark; macOS falls back to `defaults read -g AppleInterfaceStyle` after 1.5 s
  (`theme.ts:704-764`, `createGatewayEventHandler.ts:260-431`).
- `HERMES_TUI_DIM` forces SGR dim on/off; off by default on Apple Terminal and VTE, where dim text uses the muted colour
  (`ui-tui/packages/hermes-ink/src/ink/components/Text.tsx:9`, `:69-111`). `HERMES_TUI_TRUECOLOR=1` forces truecolor
  (`src/lib/forceTruecolor.ts:31-58`).

Default token values (`theme.ts:305-418`, `skin_engine.py:67-93`; `*` derived by formula, approximate):

| Token | Skinless dark | Dark + `default` skin | Light + `default` skin |
|---|---|---|---|
| primary | #FFD700 | #FFD700 | #C8961E |
| accent (= tool, syntaxString) | #FFBF00 | #FFBF00 | #D89B04 |
| border (= syntaxKeyword) | #CD7F32 | #CD7F32 | #CD7F32 |
| text (= prompt, syntaxNumber) | #FFF8DC | #FFF8DC | #5C4718 |
| muted (= thinking, syntaxComment) | #ca9e1d* | #B8860B | #B8860B |
| label | #d7a81d* | #DAA520 | #A97E10 |
| sessionLabel / sessionBorder | muted* | #DAA520 / #8B8682 | #A97E10 / #8B8682 |
| completionBg / completionCurrentBg | #1a1a2e / #333355 | same | #F5F5F5 / #E0D1BF |
| ok / error / warn | #4caf50 / #ef5350 / #ffa726 | same | #2E7D32 / #C62828 / #D97706 |
| statusBg / statusFg | #1a1a2e / #c0c0c0* | #1a1a2e / #C0C0C0 | #F5F5F5 / #6F6F6F |
| statusGood / Warn / Bad / Critical | #8FBC8F / #FFD700 / #FF8C00 / #FF6B6B | same | #2E7D32 / #C8961E / #C2410C / #B91C1C |
| selectionBg | #3a3a55 | #3a3a55 | #D4E4F7 |
| diffAdded / diffAddedWord | rgb(220,255,220) / rgb(36,138,61) | same | rgb(200,240,200) / rgb(27,94,32) |
| diffRemoved / diffRemovedWord | rgb(255,220,220) / rgb(207,34,46) | same | rgb(240,200,200) / rgb(183,28,28) |
| shellDollar | #4dabf7 | #4dabf7 | #1E6FC0 |

## 12. Files, env and terminal protocols a user notices

| Item | Behaviour | Pointer |
|---|---|---|
| `$HERMES_HOME/.hermes_history` | prompt history, §4.6 | `apps/shared/src/node/prompt-history.ts` |
| `$HERMES_HOME/tui-theme-boot.json` | `{version:1, theme, mode?, background?}`; written 400 ms after a theme change via `.tmp` + rename; seeds the first frame and `HERMES_TUI_THEME`/`HERMES_TUI_BACKGROUND` unless already set | `src/lib/themeBoot.ts:23-179` |
| `$HERMES_HOME/tui-pending-inputs/<id>.json` | journal written (0600, dir 0700, fsync + rename) before the composer clears; reloaded into the queue; failed rows show `[unconfirmed · Alt+K retry] <text>` | `src/lib/pendingInputs.ts:88-185`, `src/hooks/useQueue.ts:157-216` |
| `hermes-tui-active-session-*.json` (system temp) | launcher creates it, passes `HERMES_TUI_ACTIVE_SESSION_FILE`; TUI writes `{"session_id": "<id>"}` (0600) on create, switch, resume; read for the epilogue, then deleted | `main_tui_launch.py:441-444`, `:538-541`, `useSessionLifecycle.ts:73-83` |
| `$HERMES_HOME/logs/tui_gateway_crash.log` | `[tui-parent] <iso> <msg>` lines | `src/lib/parentLog.ts:21-55` |
| Terminal title | OSC 1 tab `<marker> <title>`, OSC 2 window `<marker> <title> · <model> · <cwd ≤24>`; marker `⚠` prompt waiting, `⏳` busy, `✓` idle; `Hermes` before the model is known | `useMainApp.ts:779-794`, `src/domain/paths.ts:55-68` |
| OSC 7501 | `ESC]7501;state=<idle\|working\|blocked\|done\|error>:app=hermes[:kind=…][:msg=<b64>]ESC\`, 150 ms after a change; `state=clear` at exit; `display.program_status` | `src/lib/programStatus.ts:73-149`, `src/app/useProgramStatus.ts:12-41` |
| OSC 7577 | `ESC]7577;pid=…:time=…:argv=<b64,…>[:cwd=<b64>]:mac=<sha256>ESC\` once the session is persisted; `clear=1` only on a user quit; `display.program_resume` | `src/lib/programResume.ts:125-243` |
| Bell | `display.bell_on_complete` (turn done, not interrupted), `display.bell_on_prompt` (prompt opens); both off by default | `createGatewayEventHandler.ts:828-832`, `:1891-1893` |
| Exit reset | `ESC[?1049l`, all mouse modes off, `ESC[?1004l`, `ESC[?2004l`, `ESC[<u`, `ESC[>4m`, `ESC[0m`, `ESC[?25h` | `src/lib/terminalModes.ts:3-22` |

## Data each screen needs from the backend

| Screen | Facts from the backend |
|---|---|
| Banner | skin `banner_logo`, `branding.agent_name` (else built-in art and name) |
| Session panel (`session.info`) | `model`, `cwd`, session id, `version`, `release_date`, `tools` {toolset: [names]}, `skills` {category: [names]}, `mcp_servers` [{name, transport, connected, status, disabled, tools}], `system_prompt`, `update_behind`, `update_command`, `install_warning`, `lazy`; skin `banner_hero` |
| Status rule | `info.model`, `fast`, `reasoning_effort`, `reasoning_effort_wire`, `profile_name`, `project.name`, `cwd`; `session.usage`: `context_used`, `context_max`, `context_percent`, `context_estimated`, `total`, `compressions`, `cache_hit_pct`, `avg_latency_s`, `avg_tps`, `active_subagents`, `cache_warm_until`; battery (`system.battery`); live session count (`session.list`); notices (`notification.*`); voice mode (`config.get voice`); delegation caps; title (from `/title`) |
| Composer | `profile_name`, skin `prompt_symbol`, busy mode (`config.get busy`), paste thresholds and voice key (`config.get full`), completions (`complete.slash`, `complete.path`), `paste.collapse`, `image.attach`/`input.detect_drop`, `shell.exec` |
| Transcript | `message.start/delta/complete`, `reasoning.*`/`thinking.delta`, `tool.start/generating/complete` (name, preview, duration, summary, inline diff), todos, `session.resume` rows, turn errors (code, layer, provider, message) |
| Slash palette and /help | `commands.catalog` (categories, pairs, retired, skillCount), `slash.exec`, `command.dispatch` |
| Model picker | `model.options` (providers: slug, name, authenticated, auth type, key env, models, is_current, warning, plan multipliers) |
| Session switcher | `session.list` (id, title, preview, status, model, message count, last active), `session.activate/resume/close/delete` |
| Skills / plugins hubs | `skills.manage list/inspect/install`, `plugins.manage list/toggle` |
| Approval / clarify / sudo / secret | request payloads (command, description, choices, allow_permanent, smart_denied; questions with choices and multi_select; prompt, env var) |
| Theme | `gateway.ready.skin`, `skin.changed`, `display.tui_theme`, `display.*` keys via `config.get full` (polled every 5 s) |
| Exit epilogue (launcher) | stored session id, title, message count, token totals |

## Uncertain

- The session title in the status bar seems to come only from `/title` (or a title given at create) in this process; an
  auto-generated or resumed title never reaches `ui.sessionTitle` (`rg sessionTitle src/`). Worth confirming on a live run.
- Exact spinner frames (`unicode-animations` braille and the thinking.tsx random sets) are not in the baseline tree.
- The `*` derived colours in §11 are recomputed from formulas, not observed.
- Palette rows (`display`/`meta` text, argument hints, category names) are built by Python (`hermes_cli/commands_completion.py`,
  `tui_gateway/command_discovery.py`); their exact wording was not read.
- Unknown `--resume` id text: may be the raw `session not found` or a rewrite by the shared gateway client.
- Whether the first key on an open-ended clarify question is typed or only switches to typing mode (`prompts.tsx:325-330`).
- Typing `q` in the model picker's key-entry stage may close the picker (`modelPicker.tsx:288-289`); not run.
- The connection-setup card, billing and subscription internals, and the widget slot were not inventoried.
