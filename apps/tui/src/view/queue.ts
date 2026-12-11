/**
 * The queued-messages strip above the composer (`INVENTORY.md` §4.8, main's
 * `components/queuedMessages.tsx`): a blank row, `queued (N)` (with ` · editing K · Ctrl+X
 * delete · Esc cancel` while one is edited), at most three rows `  K. <one line>` (`▸` and the
 * accent colour on the edited one), ` …` above when scrolled, `  …and N more` below.
 */

import { queueWindow } from '../model/queue'
import type { Line, Span } from '../text/styled'
import type { Theme } from './theme'

/** One line, whitespace collapsed, cut to `max` with `…`. */
export function compactPreview(text: string, max: number): string {
  const one = text.replace(/\s+/g, ' ').trim()
  return one.length > max ? `${one.slice(0, max - 1)}…` : one
}

export function queueStrip(
  theme: Theme,
  rows: readonly string[],
  editing: number | null,
  cols: number,
): Line[] {
  if (rows.length === 0) return []
  const muted = { fg: theme.muted }
  const window = queueWindow(rows.length, editing)
  const header = `queued (${rows.length})${editing === null ? '' : ` · editing ${editing + 1} · Ctrl+X delete · Esc cancel`}`
  const lines: Line[] = [[], [{ text: header, style: muted }]]
  if (window.lead) lines.push([{ text: ' …', style: muted }])
  for (let i = window.start; i < window.end; i++) {
    const active = i === editing
    const text = `${active ? '▸' : ' '} ${i + 1}. ${compactPreview(rows[i] ?? '', Math.max(16, cols - 10))}`
    lines.push([{ text, style: active ? { fg: theme.accent } : muted }])
  }
  if (window.tail) lines.push([{ text: `  …and ${rows.length - window.end} more`, style: muted }])
  return lines
}

/** The `$ ` that replaces the prompt glyph while the draft is a `!cmd` (main's `shellDollar`). */
export function shellGlyph(theme: Theme): Span {
  return { text: '$ ', style: { fg: theme.name === 'light' ? '#1e6fc0' : '#4dabf7' } }
}
