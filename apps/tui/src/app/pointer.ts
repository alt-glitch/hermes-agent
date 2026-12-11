/** The mouse over the transcript: the wheel scrolls; press, drag and multi-click select text; copy. */

import { lineAt, selectedText, wordAt, type Point } from '../model/selection'
import type { Mouse } from '../term/input'
import { Frame } from '../term/screen'
import type { App } from './app'

export class Pointer {
  private pressed: Point | null = null
  private clicks = { at: 0, line: -1, col: -1, count: 0 }

  constructor(private readonly app: App) {}

  /** Where a mouse event lands in the transcript's content, or null outside the transcript. */
  private pointAt(x: number, y: number, clamp: boolean): Point | null {
    const view = this.app.view
    if (view === null || view.rows === 0) return null
    const maxCol = view.cols - 4
    if (!clamp && (y < 0 || y >= view.rows || x < 1 || x > maxCol)) return null
    const row = Math.max(0, Math.min(view.rows - 1, y))
    return { line: view.start + row, col: Math.max(1, Math.min(maxCol, x)) }
  }

  /** A transcript line's cells as drawn (selection reads text from the cells, like a terminal). */
  private cellsOf(line: number): string[] {
    const view = this.app.view
    if (view === null) return []
    const frame = new Frame(view.cols, 1)
    frame.put(0, 1, view.content[line] ?? [], view.cols - 3)
    const cells = frame.rowCells(0)
    cells[0] = '' // the transcript's left padding column holds no text
    return cells
  }

  mouse(event: Mouse): void {
    if (event.action === 'wheel-up') this.app.keys.scrollBy(3)
    else if (event.action === 'wheel-down') this.app.keys.scrollBy(-3)
    else if (event.action === 'press' && event.button === 2) {
      if (this.app.selection !== null) this.copySelection()
    } else if (event.action === 'press' && event.button === 0) {
      const point = this.pointAt(event.x, event.y, false)
      this.app.selection = null
      this.pressed = point
      if (point === null) return
      // Clicks on one cell within 500 ms count up: a word, then the line (main's multi-click).
      const now = Date.now()
      const again =
        now - this.clicks.at <= 500 && this.clicks.line === point.line && this.clicks.col === point.col
      this.clicks = { at: now, line: point.line, col: point.col, count: again ? this.clicks.count + 1 : 1 }
      if (this.clicks.count === 2)
        this.app.selection = wordAt(this.cellsOf(point.line), point.line, point.col)
      if (this.clicks.count >= 3) this.app.selection = lineAt(this.cellsOf(point.line), point.line)
    } else if (event.action === 'drag' && event.button === 0 && this.pressed !== null) {
      const focus = this.pointAt(event.x, event.y, true)
      if (focus !== null) this.app.selection = { anchor: this.pressed, focus }
    } else if (event.action === 'release') {
      this.pressed = null
    }
  }

  /** Put the selection on the clipboard (OSC 52; tmux needs it passed through) and drop it. */
  copySelection(): void {
    const selection = this.app.selection
    if (selection === null) return
    const text = selectedText(selection, line => this.cellsOf(line))
    const osc = `\x1b]52;c;${Buffer.from(text, 'utf8').toString('base64')}\x07`
    this.app.term.write(this.app.launch.tmux ? `\x1bPtmux;${osc.replaceAll('\x1b', '\x1b\x1b')}\x1b\\` : osc)
    this.app.selection = null
  }
}
