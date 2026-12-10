/**
 * Word wrapping of styled text into lines of at most `width` cells.
 *
 * Breaks at the last space before the edge (the spaces at a break are not drawn), splits a word
 * longer than a line at the edge, and breaks at every `\n`. As Ink's text wrap does (wrap-ansi with
 * `trim: false`), a word that ends exactly at the edge sends the space after it to the start of the
 * next line, where it is drawn; `edgeSpace: false` drops it instead (the composer's rule). A grapheme cluster is never split; one
 * wider than the whole line gets a line of its own. Each line records what was taken out at its
 * end (`dropped`, `hard`), so the input is exactly the lines' text with those put back.
 */

import { compact, type Line, type Span, type Style } from './styled'
import { clusterWidth, graphemes } from './width'

export interface Wrapped {
  readonly spans: readonly Span[]
  readonly width: number
  /** Spaces removed at this soft break. */
  readonly dropped: string
  /** The line ended at a `\n` in the input. */
  readonly hard: boolean
}

interface Cell {
  readonly g: string
  readonly w: number
  readonly style: Style
}

function cellsOf(line: Line): Cell[] {
  const out: Cell[] = []
  for (const s of line)
    for (const g of graphemes(s.text)) out.push({ g, w: g === '\n' ? 0 : clusterWidth(g), style: s.style })
  return out
}

function widthOf(row: readonly Cell[]): number {
  let w = 0
  for (const c of row) w += c.w
  return w
}

export function wrap(line: Line, width: number, options: { readonly edgeSpace?: boolean } = {}): Wrapped[] {
  const edgeSpace = options.edgeSpace ?? true
  const limit = Math.max(1, Math.floor(width))
  const out: { row: Cell[]; dropped: string; hard: boolean }[] = []
  let row: Cell[] = []
  let used = 0
  let spaceRun = -1 // where the latest run of spaces in `row` starts
  let carried = false // `row` starts with the space carried over an edge (Ink's rule)
  const emit = (cells: Cell[], dropped: string, hard: boolean): void => {
    out.push({ row: cells, dropped, hard })
    row = []
    used = 0
    spaceRun = -1
    carried = false
  }
  for (const cell of cellsOf(line)) {
    const previous = out[out.length - 1]
    if (cell.g === '\n') {
      emit(row, '', true)
    } else if (cell.g === ' ') {
      if (row.length === 0 && previous !== undefined && !previous.hard) {
        previous.dropped += ' ' // spaces that would begin a soft-wrapped line belong to its break
      } else if (used + 1 > limit) {
        if (edgeSpace) {
          emit(row, '', false)
          row.push(cell)
          used = 1
          carried = true
        } else emit(row, ' ', false)
      } else {
        if (row[row.length - 1]?.g !== ' ') spaceRun = row.length
        row.push(cell)
        used += 1
      }
    } else if (used + cell.w <= limit || row.length === 0) {
      row.push(cell)
      used += cell.w
    } else if (carried && spaceRun < 0) {
      // The word after a carried space does not fit beside it: the space keeps a line of its own.
      let end = 0
      while (row[end]?.g === ' ') end += 1
      const tail = row.slice(end)
      emit(row.slice(0, end), '', false)
      if (widthOf(tail) + cell.w > limit && tail.length > 0) emit(tail, '', false)
      else {
        row = tail
        used = widthOf(tail)
      }
      row.push(cell)
      used += cell.w
    } else if (spaceRun > 0) {
      let end = spaceRun
      while (row[end]?.g === ' ') end += 1
      const tail = row.slice(end)
      emit(
        row.slice(0, spaceRun),
        row
          .slice(spaceRun, end)
          .map(c => c.g)
          .join(''),
        false,
      )
      if (widthOf(tail) + cell.w > limit && tail.length > 0) emit(tail, '', false)
      else {
        row = tail
        used = widthOf(tail)
      }
      row.push(cell)
      used += cell.w
    } else {
      emit(row, '', false)
      row.push(cell)
      used += cell.w
    }
  }
  out.push({ row, dropped: '', hard: false })
  return out.map(o => ({
    spans: compact(o.row.map(c => ({ text: c.g, style: c.style }))),
    width: widthOf(o.row),
    dropped: o.dropped,
    hard: o.hard,
  }))
}

/** Wrapped lines as plain styled lines (what views draw). */
export function wrapLines(line: Line, width: number): Span[][] {
  return wrap(line, width).map(w => w.spans.slice())
}
