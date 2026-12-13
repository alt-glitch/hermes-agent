/**
 * The session switcher draws the server's conversation hits in a panel over the transcript,
 * grouped by day, each row its title, where it ran, size, cost and age; a text query shows the
 * matching line under each row with the words lit. Two layouts: `list` (one column, any width) and
 * `split` (the list beside a preview of the selected conversation's last exchange, from 110 columns).
 */

import type { Line, Span, Style } from '../text/styled'
import { padEnd, textWidth, truncate } from '../text/width'
import { sanitize } from '../text/sanitize'
import { wrap } from '../text/wrap'
import type { Theme } from '../view/theme'
import type { ConversationHit, SearchMatch } from '@hermes/wire'

const sp = (text: string, style: Style = {}): Span => ({ text, style })

/** A source as a word (`cli`, `telegram`, `desktop`), never a glyph that needs a legend. */
export function sourceWord(source: string): string {
  return source === 'local' || source === 'tui' ? 'cli' : sanitize(source)
}

function midnight(x: Date): number {
  return new Date(x.getFullYear(), x.getMonth(), x.getDate()).getTime() / 1000
}

export function day(at: number, now: number): string {
  const d = new Date(at * 1000)
  const n = new Date(now * 1000)
  const days = Math.round((midnight(n) - midnight(d)) / 86400)
  if (days <= 0) return 'Today'
  if (days === 1) return 'Yesterday'
  if (days < 7) return 'This week'
  if (d.getFullYear() === n.getFullYear() && d.getMonth() === n.getMonth()) return 'This month'
  return d.toLocaleString('en', { month: 'long', year: 'numeric' })
}

export function ago(at: number, now: number): string {
  const s = now - at
  if (s < 60) return 'now'
  if (s < 3600) return `${Math.floor(s / 60)}m`
  if (s < 86400) return `${Math.floor(s / 3600)}h`
  if (s < 86400 * 31) return `${Math.floor(s / 86400)}d`
  return new Date(at * 1000).toLocaleString('en', { month: 'short', day: 'numeric' })
}

function count(n: number): string {
  return n.toLocaleString('en')
}

// SQLite offsets count Unicode code points, while JS string indices count UTF-16 code units.
// Split before scrubbing terminal controls so a tab before the match cannot move its highlight.
export function matchLine(m: SearchMatch, t: Theme, width: number): Line {
  return litText(m.snippet, m.ranges, width, { fg: t.muted }, { fg: t.accent, bold: true })
}

/** *snippet* in *width* cells with *ranges* (code points) drawn in *lit*, scrolled so the first one shows. */
export function litText(
  snippet: string,
  ranges: readonly { readonly start: number; readonly end: number }[],
  width: number,
  base: Style,
  lit: Style,
): Line {
  const text = Array.from(snippet)
  const piece = (start: number, end?: number) => sanitize(text.slice(start, end).join('')).replace(/\s/g, ' ')
  const first = ranges[0]?.start ?? 0
  const from = Math.max(0, first - Math.floor(width / 3))
  const spans: Span[] = from > 0 ? [sp('…', base)] : []
  let at = from
  for (const { start, end } of ranges) {
    if (end <= at) continue
    if (start > at) spans.push(sp(piece(at, start), base))
    spans.push(sp(piece(Math.max(start, at), end), lit))
    at = end
  }
  if (at < text.length) spans.push(sp(piece(at), base))
  return clip(spans, width)
}

function clip(line: readonly Span[], width: number): Line {
  const out: Span[] = []
  let used = 0
  for (const s of line) {
    const w = textWidth(s.text)
    if (used + w <= width) {
      out.push(s)
      used += w
    } else {
      out.push(sp(truncate(s.text, width - used), s.style))
      break
    }
  }
  return out
}

export interface RowOptions {
  readonly on: boolean
  readonly now: number
  readonly theme: Theme
  readonly width: number
  /** Ctrl+D was pressed once on this row: it asks before it deletes. */
  readonly deleting: boolean
  /** A text query is open: the match line goes under the row. */
  readonly query: boolean
}

/**
 * One conversation (designer SPEC §3.1): the mark column (`★` pinned, `●` live, `•` unread), the
 * title (or its first words, muted, when untitled) with at least 40% of the width, then where it ran,
 * its source as a word, its size, its cost and its age, the columns dropped right to left as the
 * width shrinks. A text query adds the matching line with its words lit and how many messages matched.
 */
export function conversationRows({ session: r, live, match }: ConversationHit, o: RowOptions): Line[] {
  const t = o.theme
  const width = o.width
  const cost = r.usage.cost_usd === null || r.usage.cost_usd < 0.005 ? '' : `$${r.usage.cost_usd.toFixed(2)}`
  const where = r.cwd === null ? '' : sanitize(r.cwd.split('/').findLast(Boolean) ?? '')
  const wide = width >= 100
  const cols = [
    ...(wide ? [padEnd(truncate(where, 14), 14), padEnd(truncate(sourceWord(r.source), 9), 9)] : []),
    `${count(r.message_count)} msg${r.message_count === 1 ? '' : 's'}`.padStart(wide ? 10 : 9),
    ...(wide ? [cost.padStart(7)] : []),
    ago(r.last_active_at, o.now).padStart(6),
  ]
  const meta = cols.join(' ')
  const room = Math.max(Math.floor(width * 0.4), width - 4 - textWidth(meta) - 1)
  const metaShown = truncate(meta, Math.max(0, width - 4 - room - 1))
  const mark = r.pinned ? '★' : live ? '●' : r.unread ? '•' : ' '
  const bar: Span = o.on ? sp('▌', { fg: t.accent }) : sp(' ')
  const lit = (title: string): Line =>
    match?.kind === 'title' && o.query
      ? litText(title, match.ranges, room, o.on ? { fg: t.label, bold: true } : { fg: t.text }, {
          fg: t.accent,
          bold: true,
          underline: true,
        })
      : [
          sp(
            truncate(title, room),
            o.on ? { fg: t.label, bold: true } : { fg: r.title === null ? t.muted : t.text },
          ),
        ]
  const title = lit(sanitize(r.title ?? r.preview).replace(/\s+/g, ' ') || '(empty)')
  const used = title.reduce((n, x) => n + textWidth(x.text), 0)
  const out: Line[] = [
    o.deleting
      ? [
          bar,
          sp('! ', { fg: t.warn, bold: true }),
          sp(
            padEnd(
              truncate(`delete "${sanitize(r.title ?? r.preview)}"? ctrl+d again`, width - 4),
              width - 4,
            ),
            { fg: t.warn },
          ),
        ]
      : [
          bar,
          sp(`${mark} `, { fg: r.pinned ? t.accent : live ? t.accent : t.muted }),
          ...title,
          sp(' '.repeat(Math.max(1, room - used + 1))),
          sp(metaShown, { fg: t.muted }),
        ],
  ]
  if (o.query && match?.kind === 'message') {
    const tail = `${match.hits} match${match.hits === 1 ? '' : 'es'} · ${match.role}`
    const roomLine = Math.max(8, width - 6 - textWidth(tail) - 2)
    const line = litText(match.snippet, match.ranges, roomLine, { fg: t.muted }, { fg: t.accent, bold: true })
    const w = line.reduce((n, x) => n + textWidth(x.text), 0)
    out.push([
      o.on ? sp('▌', { fg: t.accent }) : sp(' '),
      sp('    '),
      ...line,
      sp(' '.repeat(Math.max(2, roomLine - w + 2))),
      sp(tail, { fg: t.muted }),
    ])
  }
  return out
}

/** The selected conversation's preview (from 160 columns): title, model · messages · cost, its last exchange. */
export function previewRows(
  r: ConversationHit['session'],
  said: readonly (readonly ['user' | 'assistant', string])[] | null,
  t: Theme,
  width: number,
  height: number,
): Line[] {
  const cost =
    r.usage.cost_usd === null || r.usage.cost_usd < 0.005 ? null : `$${r.usage.cost_usd.toFixed(2)}`
  const out: Line[] = [
    [sp(truncate(sanitize(r.title ?? r.preview), width), { fg: t.label, bold: true })],
    [
      sp(truncate([r.model, `${count(r.message_count)} messages`, cost].filter(Boolean).join(' · '), width), {
        fg: t.muted,
      }),
    ],
    [],
  ]
  for (const [role, text] of said ?? []) {
    const lines = sanitize(text)
      .split('\n')
      .filter(l => l.trim() !== '')
    const rows = lines.flatMap(l => wrap([sp(l, { fg: role === 'user' ? t.label : t.text })], width - 2))
    rows
      .slice(0, role === 'user' ? 3 : 10)
      .forEach((w, i) =>
        out.push([sp(i === 0 && role === 'user' ? '❯ ' : '  ', { fg: t.prompt, bold: true }), ...w.spans]),
      )
    out.push([])
  }
  if (said === null) out.push([sp('  …', { fg: t.muted })])
  return out.slice(0, height)
}
