/**
 * One frame from the app's state (`INVENTORY.md` §1.1): the transcript viewport with its scrollbar
 * on top; under it the prompt card, or the hint row, a blank row, the status rule and the
 * composer; pickers and the slash palette float over the bottom of the transcript.
 */

import { columnsOn } from '../model/selection'
import { busy } from '../model/turn'
import type { InlineFrame } from '../term/inline'
import type { Frame } from '../term/screen'
import type { Line } from '../text/styled'
import { sanitize } from '../text/sanitize'
import { composer, scrollbar, statusRule, type StatusFacts } from '../view/chrome'
import { banner, sessionPanel } from '../view/intro'
import { approvalCard, clarifyPanel, confirmBox, palette, picker, switcher } from '../view/overlays'
import { queueStrip, shellGlyph } from '../view/queue'
import { RowsView, spinnerFrame } from '../view/rows'
import type { App } from './app'

const rowsView = new RowsView()

function statusFacts(app: App, now: number): StatusFacts {
  const ready = app.session !== null && app.status !== 'summoning hermes…'
  const usage = app.facts.usage
  const turn = app.turn
  return {
    status: app.status,
    busy: busy(turn) && 'since' in turn ? { tick: app.busyTick, elapsedMs: now - turn.since } : null,
    model: ready ? app.facts.model : '',
    context:
      usage === null || usage.api_calls === 0
        ? null
        : {
            used:
              usage.context_tokens > 0
                ? usage.context_tokens
                : Math.round(usage.input_tokens / Math.max(1, usage.api_calls)),
            max: app.facts.contextMax,
          },
    sessionMs: ready ? now - app.startedAt : null,
    idleMs: app.lastTurnEnded === null ? null : now - app.lastTurnEnded,
    liveSessions: ready ? app.liveSessions : 0,
    speed: app.speed.reading(),
    title: app.facts.title ?? app.provisionalTitle,
    cwd: app.launch.cwd,
  }
}

function introLines(app: App, cols: number, width: number): Line[] {
  // The intro row has one row of padding above the banner (main's `paddingTop={1}`).
  const lines = [[], ...banner(cols, app.theme)]
  if (app.session === null || app.status === 'summoning hermes…') return lines
  return [
    ...lines,
    ...sessionPanel(
      app.theme,
      {
        version: app.facts.version,
        model: app.facts.model,
        cwd: app.launch.cwd,
        session: app.sessionLabel,
        toolsets: app.facts.toolsets,
        skills: app.facts.skills,
        systemPromptChars: app.facts.systemPromptChars,
      },
      width,
    ),
  ]
}

function placeLines(frame: Frame, top: number, col: number, lines: readonly Line[], maxCol?: number): void {
  lines.forEach((line, i) => {
    frame.fill(top + i, col, (maxCol ?? frame.cols) - col, {})
    frame.put(top + i, col, line, maxCol)
  })
}

/** The rows under the transcript: the prompt card, or the hint row, a blank, the rule, the composer. */
interface Zone {
  readonly lines: Line[]
  /** The composer's cursor within `lines`, or null when no input row shows. */
  readonly cursor: { row: number; col: number } | null
  /** Where the composer's first row is within `lines` (an overlay floats above it). */
  readonly composerAt: number
}

function bottomZone(app: App, cols: number, now: number): Zone {
  const theme = app.theme
  const prompt = app.currentPrompt()
  const ui = app.promptUi
  const lines: Line[] = []
  const rule = statusRule(theme, statusFacts(app, now), cols, app.launch.userHome)
  if (prompt?.kind === 'secret') {
    lines.push(
      [],
      [{ text: sanitize(prompt.name + ' · ' + prompt.description), style: { fg: theme.muted } }],
      [{ text: app.secret.mask, style: {} }],
      [],
      rule,
    )
    return { lines, cursor: null, composerAt: lines.length }
  }
  if (prompt?.kind === 'approval' && ui !== null) {
    // main keeps a blank row above the card and the composer's three rows under it.
    lines.push([], ...approvalCard(theme, { prompt, selected: ui.selected }, cols - 2), [], [], [], rule)
    return { lines, cursor: null, composerAt: lines.length }
  }
  if (prompt?.kind === 'clarify' && ui !== null) {
    const state = {
      prompt,
      question: ui.question,
      selected: ui.selected,
      answers: ui.answers,
      typing: ui.typing,
    }
    lines.push([], ...clarifyPanel(theme, state, cols - 2), [], [], [], rule)
    return { lines, cursor: null, composerAt: lines.length }
  }
  if (app.confirm !== null) {
    lines.push([], ...confirmBox(theme, app.confirm, cols - 2), [], [], [], rule)
    return { lines, cursor: null, composerAt: lines.length }
  }
  if (app.picker !== null) {
    // A blocking overlay hides the input rows (main's `$isBlocked`); the rule keeps its place.
    lines.push([], [], rule)
    return { lines, cursor: null, composerAt: lines.length }
  }
  const placeholder =
    app.transcript.rows().length === 0 ? app.placeholder : busy(app.turn) ? 'Ctrl+C to interrupt…' : ''
  const view = composer(
    theme,
    app.draft.view(),
    app.draft.cursor,
    placeholder,
    cols - 2 - 2 - (cols - 4 >= 24 ? 2 : 0),
  )
  // `!cmd` swaps the prompt glyph for `$` (main's shell prompt).
  if (app.draft.text().startsWith('!') && view.lines[0] !== undefined)
    view.lines[0] = [shellGlyph(theme), ...view.lines[0].slice(1)]
  const strip = queueStrip(theme, app.inputs.queue.shown(), app.inputs.queue.editIndex(), cols)
  const backtrack = app.hint()
  lines.push(...strip, backtrack === null ? [] : [{ text: backtrack, style: { fg: theme.muted } }], [], rule)
  const composerAt = lines.length
  lines.push(...view.lines)
  if (app.draft.hasChip)
    lines.push([{ text: '  Ctrl+P expand paste to read / edit', style: { fg: theme.muted } }])
  return { lines, cursor: { row: composerAt + view.cursor.row, col: 1 + view.cursor.col }, composerAt }
}

function pickerBox(app: App, cols: number): Line[] {
  const open = app.picker
  if (open === null || app.secret.active) return []
  if (open.switcher !== undefined)
    return switcher(app.theme, { ...open.switcher, selected: open.selected }, Math.max(28, cols - 2))
  return picker(
    app.theme,
    {
      title: open.title,
      subtitle: open.subtitle,
      rows: open.rows,
      selected: open.selected,
      hint: open.hint,
      ...(open.slots === undefined ? {} : { slots: open.slots }),
      ...(open.scope === undefined ? {} : { scope: open.scope }),
    },
    Math.max(28, cols - 6),
  )
}

function paletteBox(app: App, cols: number): Line[] {
  if (app.currentPrompt() !== null || app.picker !== null) return []
  const rowsOfPalette = app.paletteRows()
  if (rowsOfPalette.length === 0) return []
  return palette(app.theme, rowsOfPalette, app.paletteSelected, Math.max(28, cols - 2))
}

function rowContext(app: App, width: number, now: number) {
  return {
    theme: app.theme,
    width,
    now,
    showReasoning: app.facts.showReasoning,
    spinner: spinnerFrame(now),
  }
}

export function draw(app: App, frame: Frame): void {
  const now = Date.now()
  const { cols, rows } = frame
  const width = Math.max(20, cols - 4)
  const zone = bottomZone(app, cols, now)
  const viewport = Math.max(1, rows - zone.lines.length)
  const intro = introLines(app, cols, width)
  const content = [...intro, ...rowsView.lines(app.transcript.rows(), rowContext(app, width, now))]
  const maxScroll = Math.max(0, content.length - viewport)
  app.scroll = Math.min(app.scroll, maxScroll)
  const start = Math.max(0, content.length - viewport - app.scroll)
  const shown = content.slice(start, start + viewport)
  placeLines(frame, 0, 1, shown, cols - 3)
  // The session panel can gain rows mid-drag when the system prompt count arrives.
  // Keep hit testing, highlights and clipboard coordinates relative to the first transcript row.
  const first = start - intro.length
  app.view = { start: first, rows: shown.length, lineAt: line => content[intro.length + line] ?? [], cols }
  if (app.selection !== null) {
    for (let y = 0; y < shown.length; y++) {
      const span = columnsOn(app.selection, first + y, cols - 3)
      if (span !== null) frame.tint(y, Math.max(1, span[0]), span[1], app.theme.selectionBg)
    }
  }
  const bar = scrollbar(app.theme, viewport, content.length, app.scroll)
  bar.forEach((span, y) => frame.put(y, cols - 1, [span]))
  placeLines(frame, viewport, 1, zone.lines)
  let cursor = zone.cursor === null ? null : { row: viewport + zone.cursor.row, col: zone.cursor.col }
  const pick = pickerBox(app, cols)
  if (pick.length > 0) {
    // The switcher is as wide as the screen allows; the other pickers leave the rule's tail showing.
    placeLines(
      frame,
      Math.max(0, rows - pick.length),
      1,
      pick,
      app.picker?.switcher === undefined ? cols - 5 : cols - 1,
    )
    cursor = null
  }
  const box = paletteBox(app, cols)
  if (box.length > 0) {
    const composerTop = viewport + zone.composerAt
    // The box floats above the composer; one taller than that space keeps its top (and its
    // selected row) one row under the screen's top, as main's (its margin row), and is cut
    // above the input row, which main lets it run into.
    const top = Math.max(1, composerTop - box.length)
    placeLines(frame, top, 1, box.slice(0, Math.max(0, composerTop - top)), cols - 1)
  }
  frame.cursor = cursor
}

const indent = (lines: readonly Line[]): Line[] => lines.map(line => [{ text: ' ', style: {} }, ...line])

/**
 * Inline mode (INVENTORY.md §1.5): finished rows go to the terminal's scrollback once; the row
 * still changing, the zone under it and any overlay (in flow under the composer, as main's native
 * mode draws them) are the live region. Native mode has no intro; plain inline prints it once the
 * backend has answered.
 */
export function drawInline(app: App, cols: number): InlineFrame {
  const now = Date.now()
  const width = Math.max(20, cols - 4)
  const ready = app.session !== null && app.status !== 'summoning hermes…'
  const intro = app.launch.native || !ready ? [] : introLines(app, cols, width)
  const blocks = rowsView.blocks(app.transcript.rows(), rowContext(app, width, now))
  const firstLive = blocks.findIndex(block => !block.final)
  const settledBlocks = firstLive < 0 ? blocks : blocks.slice(0, firstLive)
  const liveBlocks = firstLive < 0 ? [] : blocks.slice(firstLive)
  const committed = [...(intro.length > 0 ? [intro] : []), ...settledBlocks.map(block => block.lines)].map(
    indent,
  )
  const zone = bottomZone(app, cols, now)
  const above = indent(liveBlocks.flatMap(block => block.lines))
  const live = [
    ...above,
    ...indent(zone.lines),
    ...indent(pickerBox(app, cols)),
    ...indent(paletteBox(app, cols)),
  ]
  const cursor =
    zone.cursor === null || pickerBox(app, cols).length > 0
      ? null
      : { row: above.length + zone.cursor.row, col: zone.cursor.col }
  return { committed: app.session === null && !ready ? [] : committed, live, cursor }
}
