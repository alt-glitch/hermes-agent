/**
 * Styled text: what every view produces and the screen consumes. A line is a list of spans; a
 * span is text in one style. Colours are `#rrggbb` strings or null for the terminal's default.
 */

export interface Style {
  readonly fg?: string | null
  readonly bg?: string | null
  readonly bold?: boolean
  readonly dim?: boolean
  readonly italic?: boolean
  readonly underline?: boolean
  readonly inverse?: boolean
  readonly strike?: boolean
  /** An OSC 8 hyperlink target. */
  readonly link?: string
  /** Text from a code span or block: drawn as is, never rewritten (bug class T21). */
  readonly code?: boolean
  /** A gutter (the `┊`/`❯` column and its indent): drawn, never copied by a mouse selection. */
  readonly noSelect?: boolean
}

export interface Span {
  readonly text: string
  readonly style: Style
}

export type Line = readonly Span[]

export const PLAIN: Style = {}

export function span(text: string, style: Style = PLAIN): Span {
  return { text, style }
}

export function lineText(line: Line): string {
  let out = ''
  for (const s of line) out += s.text
  return out
}

export function sameStyle(a: Style, b: Style): boolean {
  return (
    (a.fg ?? null) === (b.fg ?? null) &&
    (a.bg ?? null) === (b.bg ?? null) &&
    !!a.bold === !!b.bold &&
    !!a.dim === !!b.dim &&
    !!a.italic === !!b.italic &&
    !!a.underline === !!b.underline &&
    !!a.inverse === !!b.inverse &&
    !!a.strike === !!b.strike &&
    !!a.code === !!b.code &&
    (a.link ?? '') === (b.link ?? '')
  )
}

/** Adjacent spans in the same style joined, empty spans dropped. */
export function compact(line: Line): Span[] {
  const out: Span[] = []
  for (const s of line) {
    if (s.text === '') continue
    const last = out[out.length - 1]
    if (last !== undefined && sameStyle(last.style, s.style))
      out[out.length - 1] = { text: last.text + s.text, style: last.style }
    else out.push(s)
  }
  return out
}

/** Every span restyled by `over` (its fields win). */
export function restyle(line: Line, over: Style): Span[] {
  return line.map(s => ({ text: s.text, style: { ...s.style, ...over } }))
}
