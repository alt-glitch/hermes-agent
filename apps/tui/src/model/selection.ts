/**
 * A text selection in the transcript, made with the mouse: from where the button went down to where
 * it is now, in reading order across rows (main's transcript selection). Points are content lines
 * (the whole transcript, not the screen), so text that streams in or a scroll does not move what is
 * selected. A double click selects a word, a triple click the line.
 */

export interface Point {
  /** Index of the line in the transcript's content. */
  readonly line: number
  /** Cell column on that line. */
  readonly col: number
}

export interface Selection {
  readonly anchor: Point
  readonly focus: Point
}

function before(a: Point, b: Point): boolean {
  return a.line < b.line || (a.line === b.line && a.col <= b.col)
}

/** Start and end in reading order (both inclusive). */
export function ordered(selection: Selection): readonly [Point, Point] {
  const { anchor, focus } = selection
  return before(anchor, focus) ? [anchor, focus] : [focus, anchor]
}

/** The selected cells of `line` as [from, to) columns, or null when the line is outside it. */
export function columnsOn(
  selection: Selection,
  line: number,
  width: number,
): readonly [number, number] | null {
  const [start, end] = ordered(selection)
  if (line < start.line || line > end.line) return null
  const from = line === start.line ? start.col : 0
  const to = line === end.line ? end.col + 1 : width
  return from < to ? [from, Math.min(to, width)] : null
}

/** A line as its cells: one string per cell, `''` for the right half of a wide character. */
export type Cells = readonly string[]

/**
 * The selected text, given each line's cells: each row's selected cells with the trailing blanks
 * dropped, rows joined by newlines, blank rows at either end left out (main's `getSelectedText`).
 */
export function selectedText(selection: Selection, cellsOf: (line: number) => Cells): string {
  const [start, end] = ordered(selection)
  const out: string[] = []
  for (let line = start.line; line <= end.line; line++) {
    const cells = cellsOf(line)
    const span = columnsOn(selection, line, cells.length)
    out.push(span === null ? '' : cells.slice(span[0], span[1]).join('').trimEnd())
  }
  let from = 0
  let to = out.length
  while (from < to && (out[from] ?? '').trim() === '') from++
  while (to > from && (out[to - 1] ?? '').trim() === '') to--
  return out.slice(from, to).join('\n')
}

const WORD = /[\p{L}\p{N}_\-./~:@]/u

/** The word under `col` on a line of cells (a double click), or that cell alone. */
export function wordAt(cells: Cells, line: number, col: number): Selection {
  if (!WORD.test(cells[col] ?? '')) return { anchor: { line, col }, focus: { line, col } }
  let from = col
  let to = col
  while (from > 0 && WORD.test(cells[from - 1] ?? '')) from--
  while (to < cells.length - 1 && WORD.test(cells[to + 1] ?? '')) to++
  return { anchor: { line, col: from }, focus: { line, col: to } }
}

/** The whole line (a triple click). */
export function lineAt(cells: Cells, line: number): Selection {
  let last = cells.length - 1
  while (last > 0 && (cells[last] === ' ' || cells[last] === '')) last--
  return { anchor: { line, col: 0 }, focus: { line, col: Math.max(0, last) } }
}
