/**
 * One frame from the app's state (`INVENTORY.md` §1.1): the transcript viewport with its scrollbar
 * on top; under it the prompt card, or the hint row, a blank row, the status rule and the
 * composer; pickers and the slash palette float over the bottom of the transcript.
 */

import { busy } from '../model/turn'
import type { Frame } from '../term/screen'
import type { Line } from '../text/styled'
import { composer, scrollbar, statusRule, type StatusFacts } from '../view/chrome'
import { banner, sessionPanel } from '../view/intro'
import { approvalCard, clarifyPanel, palette, picker } from '../view/overlays'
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

export function draw(app: App, frame: Frame): void {
  const now = Date.now()
  const { cols, rows } = frame
  const theme = app.theme
  const width = Math.max(20, cols - 4)
  const prompt = app.currentPrompt()
  const ui = app.promptUi
  const bottom: Line[] = []
  let cursor: { row: number; col: number } | null = null
  /** Rows of `bottom` above the composer's first line. */
  let above = 3
  const rule = statusRule(theme, statusFacts(app, now), cols, app.launch.userHome)
  if (prompt?.kind === 'approval' && ui !== null) {
    bottom.push(...approvalCard(theme, { prompt, selected: ui.selected }, cols - 2), rule)
  } else if (prompt?.kind === 'clarify' && ui !== null) {
    const state = {
      prompt,
      question: ui.question,
      selected: ui.selected,
      answers: ui.answers,
      typing: ui.typing,
    }
    bottom.push([], ...clarifyPanel(theme, state, cols - 2), [], [], [], rule)
  } else if (app.picker !== null) {
    // A blocking overlay hides the input rows (main's `$isBlocked`); the rule keeps its place.
    bottom.push([], [], rule)
  } else {
    const placeholder =
      app.transcript.rows().length === 0 ? app.placeholder : busy(app.turn) ? 'Ctrl+C to interrupt…' : ''
    const view = composer(
      theme,
      app.draft.view(),
      app.draft.cursor,
      placeholder,
      cols - 2 - 2 - (cols - 4 >= 24 ? 2 : 0),
    )
    const hint: Line = app.draft.hasChip
      ? [{ text: '  Ctrl+P expand paste to read / edit', style: { fg: theme.muted } }]
      : []
    // `!cmd` swaps the prompt glyph for `$` (main's shell prompt).
    if (app.draft.text().startsWith('!') && view.lines[0] !== undefined)
      view.lines[0] = [shellGlyph(theme), ...view.lines[0].slice(1)]
    const strip = queueStrip(theme, app.inputs.queue.shown(), app.inputs.queue.editIndex(), cols)
    const backtrack = app.hint()
    above = strip.length + 3
    bottom.push(
      ...strip,
      backtrack === null ? [] : [{ text: backtrack, style: { fg: theme.muted } }],
      [],
      rule,
      ...view.lines,
    )
    if (hint.length > 0) bottom.push(hint)
    cursor = { row: rows - bottom.length + above + view.cursor.row, col: 1 + view.cursor.col }
  }
  const viewport = Math.max(1, rows - bottom.length)
  const content = [
    ...introLines(app, cols, width),
    ...rowsView.lines(app.transcript.rows(), {
      theme,
      width,
      now,
      showReasoning: app.facts.showReasoning,
      spinner: spinnerFrame(now),
    }),
  ]
  const maxScroll = Math.max(0, content.length - viewport)
  app.scroll = Math.min(app.scroll, maxScroll)
  const start = Math.max(0, content.length - viewport - app.scroll)
  const shown = content.slice(start, start + viewport)
  placeLines(frame, 0, 1, shown, cols - 3)
  const bar = scrollbar(theme, viewport, content.length, app.scroll)
  bar.forEach((span, y) => frame.put(y, cols - 1, [span]))
  placeLines(frame, viewport, 1, bottom)
  if (app.picker !== null) {
    const box = picker(
      theme,
      {
        title: app.picker.title,
        subtitle: app.picker.subtitle,
        rows: app.picker.rows,
        selected: app.picker.selected,
        hint: app.picker.hint,
      },
      Math.max(28, cols - 6),
    )
    placeLines(frame, Math.max(0, rows - box.length), 1, box, cols - 5)
    cursor = null
  } else if (prompt === null) {
    const rowsOfPalette = app.paletteRows()
    if (rowsOfPalette.length > 0) {
      const box = palette(theme, rowsOfPalette, app.paletteSelected, Math.max(28, cols - 2))
      const composerTop = rows - (bottom.length - above)
      placeLines(frame, Math.max(0, composerTop - box.length), 1, box, cols - 1)
    }
  }
  frame.cursor = cursor
}
