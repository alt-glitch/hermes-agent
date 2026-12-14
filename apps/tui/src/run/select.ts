/**
 * Selecting transcript text with the mouse (main Ink's transcript selection; the old bundle's): a drag highlights
 * from where the button went down to where it is, in reading order; Ctrl+C copies exactly the highlighted text
 * (OSC 52) and clears it; a double click selects a word, a triple click its line; a right click copies the
 * selection, or the word under it. The view holds still while a selection is made (the transcript stops following
 * new text), so what is highlighted is what is copied. Any key but Ctrl+C, or a scroll, clears it.
 */

import { lineAt, selectedText, wordAt, type Cells, type Selection } from '../model/selection'
import type { Line, Span } from '../text/styled'
import { textWidth } from '../text/width'
import type { Theme } from '../view/theme'
import type { Screen } from '../views/screen'

export interface SelectHost {
  /** The screen last drawn: its rows, top first, and the transcript's part of them. */
  screen(): Screen | null
  /** Stop following new text, so the rows under the selection hold still (*height*: the transcript's rows); true
   * when it was following. */
  hold(height: number): boolean
  /** Follow new text again (what `hold` stopped). */
  follow(): void
  copy(text: string): boolean
  render(): void
  theme(): Theme
}

/** Two presses this close (ms) on one cell are a double click; three a triple. */
const MULTI_MS = 400

const segmenter = new Intl.Segmenter(undefined, { granularity: 'grapheme' })

/** A row as its cells: one string per cell, `''` for the right half of a wide character. */
export function cellsOf(row: Line): Cells {
  const out: string[] = []
  for (const span of row)
    for (const { segment } of segmenter.segment(span.text)) {
      const w = textWidth(segment)
      if (w <= 0) continue
      out.push(segment)
      for (let i = 1; i < w; i++) out.push('')
    }
  return out
}

export class MouseSelection {
  private selection: Selection | null = null
  private dragging = false
  private last = { at: 0, line: -1, col: -1, count: 0 }
  /** This selection stopped the transcript following new text: it follows again when the selection goes. */
  private holding = false

  constructor(private readonly host: SelectHost) {}

  get active(): boolean {
    return this.selection !== null
  }

  on(kind: 'down' | 'drag' | 'up', x: number, y: number, button: number): void {
    if (kind === 'down') this.down(x, y, button)
    else if (kind === 'drag') this.drag(x, y)
    else this.up()
  }

  private rows(): readonly Line[] {
    return this.host.screen()?.rows ?? []
  }

  private body(): { readonly top: number; readonly height: number } {
    return this.host.screen()?.body ?? { top: 0, height: 0 }
  }

  /** A press at screen cell (`x`, `y`); `button` 0 left, 2 right. True when the transcript took it. */
  down(x: number, y: number, button: number, now = Date.now()): boolean {
    const body = this.body()
    if (y < body.top || y >= body.top + body.height) return false
    if (button === 2) {
      const text = this.selection === null ? this.word(x, y) : this.text()
      if (text !== '') this.host.copy(text)
      this.clear()
      return true
    }
    if (button !== 0) return false
    const again = now - this.last.at < MULTI_MS && this.last.line === y && this.last.col === x
    this.last = { at: now, line: y, col: x, count: again ? this.last.count + 1 : 1 }
    const cells = cellsOf(this.rows()[y] ?? [])
    if (this.last.count === 2) this.selection = wordAt(cells, y, x)
    else if (this.last.count >= 3) this.selection = lineAt(cells, y)
    else this.selection = null
    this.dragging = this.last.count === 1
    if (this.dragging) this.selection = { anchor: { line: y, col: x }, focus: { line: y, col: x } }
    else this.hold() // a word or a line is selected at once
    this.host.render()
    return true
  }

  drag(x: number, y: number): void {
    if (!this.dragging || this.selection === null) return
    this.hold() // only a real drag stops the transcript following: a click to focus the window does not
    const body = this.body()
    const line = Math.max(body.top, Math.min(body.top + body.height - 1, y))
    this.selection = { anchor: this.selection.anchor, focus: { line, col: Math.max(0, x) } }
    this.host.render()
  }

  up(): void {
    this.dragging = false
    // A click without a drag selects nothing.
    const s = this.selection
    if (s !== null && this.last.count === 1 && s.anchor.line === s.focus.line && s.anchor.col === s.focus.col)
      this.clear()
  }

  /** Ctrl+C: copy the highlighted text and clear it. False when nothing is selected. */
  copy(): boolean {
    if (this.selection === null) return false
    const text = this.text()
    if (text !== '') this.host.copy(text)
    this.clear()
    return true
  }

  clear(): void {
    if (this.holding) this.host.follow()
    this.holding = false
    if (this.selection === null) return
    this.selection = null
    this.dragging = false
    this.host.render()
  }

  /** A scroll: the reader has moved the view themselves, so it is theirs to bring back (End). */
  scrolled(): void {
    this.holding = false
    this.clear()
  }

  private hold(): void {
    if (!this.holding) this.holding = this.host.hold(this.body().height)
  }

  /** *rows* with the selected cells on the selection's background. */
  paint(rows: readonly Line[]): Line[] {
    const s = this.selection
    if (s === null) return [...rows]
    const bg = this.host.theme().selectionBg
    return rows.map((row, line) => {
      const cells = cellsOf(row)
      const [start, end] =
        s.anchor.line < s.focus.line || (s.anchor.line === s.focus.line && s.anchor.col <= s.focus.col)
          ? [s.anchor, s.focus]
          : [s.focus, s.anchor]
      if (line < start.line || line > end.line) return row
      const from = line === start.line ? start.col : 0
      const to = line === end.line ? end.col + 1 : cells.length
      return from < to ? highlight(row, from, Math.min(to, cells.length), bg) : row
    })
  }

  /**
   * The highlighted text. Rows after the first start at the screen's edge, so they would carry the transcript's
   * indent (the reply's two-cell margin): it is taken off them, as far as the first row is indented, so the copy
   * is the text as written and a code block keeps its own indentation.
   */
  private text(): string {
    const s = this.selection
    if (s === null) return ''
    const rows = this.rows()
    const [lines, first] = [
      selectedText(s, line => cellsOf(rows[line] ?? [])).split('\n'),
      Math.min(s.anchor.line, s.focus.line),
    ]
    const margin = /^ */.exec(cellsOf(rows[first] ?? []).join(''))?.[0].length ?? 0
    const cut = (line: string) => line.slice(Math.min(margin, /^ */.exec(line)?.[0].length ?? 0))
    return [lines[0] ?? '', ...lines.slice(1).map(cut)].join('\n')
  }

  private word(x: number, y: number): string {
    const rows = this.rows()
    const picked = wordAt(cellsOf(rows[y] ?? []), y, x)
    return selectedText(picked, line => cellsOf(rows[line] ?? [])).trim()
  }
}

/** *row* with cells [from, to) on background *bg*, its spans split where the highlight starts and ends. */
function highlight(row: Line, from: number, to: number, bg: string): Line {
  const out: Span[] = []
  let col = 0
  for (const span of row) {
    let text = ''
    let lit: boolean | null = null
    const flush = () => {
      if (text !== '') out.push({ text, style: lit ? { ...span.style, bg } : span.style })
      text = ''
    }
    for (const { segment } of segmenter.segment(span.text)) {
      const w = Math.max(0, textWidth(segment))
      const on = col >= from && col < to
      if (lit !== null && on !== lit) flush()
      lit = on
      text += segment
      col += w
    }
    flush()
  }
  return out
}
