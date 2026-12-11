/**
 * The session switcher, drawn from the session query's rows (product.md §1: `ConversationRow`, with a
 * `Match` whose highlighted spans are offsets, never markers): a full panel over the transcript,
 * grouped by day, each row its title, where it ran, size, cost and age; a text query shows the
 * matching line under each row with the words lit. Two layouts: `list` (one column, any width) and
 * `split` (the list beside a preview of the selected conversation's last exchange, from 110 columns).
 */

import type { Line, Span, Style } from '../text/styled'
import { padEnd, textWidth, truncate } from '../text/width'
import { sanitize } from '../text/sanitize'
import { wrap } from '../text/wrap'
import type { Theme } from '../view/theme'
import type { ConversationRow, Match } from './values'

const sp = (text: string, style: Style = {}): Span => ({ text, style })

export interface SwitcherInput {
  readonly rows: readonly ConversationRow[]
  readonly total: number
  readonly query: string
  readonly filters: readonly string[]
  readonly selected: number
  readonly now: number
  readonly theme: Theme
  readonly width: number
  readonly height: number
  readonly layout: 'list' | 'split'
  /** The selected conversation's last exchange, when fetched: [role, text] pairs, oldest first. */
  readonly preview: readonly (readonly ['user' | 'assistant', string])[] | null
  /** Milliseconds the last query took, shown so slowness is visible. */
  readonly tookMs: number | null
  /** The keys that work here, as a hint in the header. */
  readonly keys: string
}

const SOURCE: Record<string, string> = {
  cli: '⌘',
  local: '⌘',
  tui: '⌘',
  desktop: '▣',
  telegram: '✈',
  discord: '◎',
  slack: '#',
  cron: '⏲',
  api: '⇄',
  acp: '⇄',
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
  if (days < 31) return 'This month'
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

/**
 * A match from today's `sessions.search`, whose snippet marks hits with `>>>`/`<<<` in the text, as
 * the catalogue's `Match` (offsets). Goes when the wire's `sessions.query` sends ranges itself.
 */
export function markedMatch(marked: string, message: string, role: Match['role'], at: number): Match {
  let snippet = ''
  const ranges: [number, number][] = []
  let rest = marked
  for (;;) {
    const a = rest.indexOf('>>>')
    if (a < 0) break
    const b = rest.indexOf('<<<', a + 3)
    if (b < 0) break
    snippet += rest.slice(0, a)
    const start = snippet.length
    snippet += rest.slice(a + 3, b)
    ranges.push([start, snippet.length])
    rest = rest.slice(b + 3)
  }
  return { message, role, at, snippet: snippet + rest, ranges }
}

/** The snippet with the match's ranges lit, cut to `width` around the first range. */
export function matchLine(m: Match, t: Theme, width: number): Line {
  const text = sanitize(m.snippet).replace(/\s/g, ' ')
  const first = m.ranges[0]?.[0] ?? 0
  const from = Math.max(0, first - Math.floor(width / 3))
  const spans: Span[] = from > 0 ? [sp('…', { fg: t.muted })] : []
  let at = from
  for (const [a, b] of m.ranges) {
    if (b <= at) continue
    if (a > at) spans.push(sp(text.slice(at, a), { fg: t.muted }))
    spans.push(sp(text.slice(Math.max(a, at), b), { fg: t.accent, bold: true }))
    at = b
  }
  if (at < text.length) spans.push(sp(text.slice(at), { fg: t.muted }))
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

function rowLines(r: ConversationRow, on: boolean, input: SwitcherInput, width: number): Line[] {
  const t = input.theme
  const title = sanitize(r.title ?? r.preview).replace(/\s+/g, ' ')
  const icon = SOURCE[r.source] ?? '·'
  const cost = r.cost_usd === null || r.cost_usd < 0.005 ? '' : `$${r.cost_usd.toFixed(2)}`
  const meta = `${padEnd(truncate(r.cwd === null ? r.source : (r.cwd.split('/').at(-1) ?? ''), 14), 14)} ${count(r.counts.messages).padStart(6)} msgs ${cost.padStart(6)} ${ago(r.last_active_at, input.now).padStart(6)}`
  const room = Math.max(10, width - 6 - textWidth(meta))
  const mark: Span = on ? sp('▌', { fg: t.accent }) : sp(' ')
  const lit: Style = on ? { fg: t.label, bold: true } : { fg: r.title === null ? t.muted : t.text }
  const out: Line[] = [
    [
      mark,
      sp(r.live ? '● ' : `${icon} `, { fg: r.live ? t.ok : t.muted }),
      sp(r.pinned ? '★ ' : '', { fg: t.accent }),
      sp(padEnd(truncate(title, room - (r.pinned ? 2 : 0)), room - (r.pinned ? 2 : 0)), lit),
      sp('  '),
      sp(meta, { fg: t.muted }),
    ],
  ]
  if (r.match !== null)
    out.push([on ? sp('▌', { fg: t.accent }) : sp(' '), sp('    '), ...matchLine(r.match, t, width - 6)])
  else if (r.parent !== null)
    out.push([on ? sp('▌', { fg: t.accent }) : sp(' '), sp('    ↳ branched', { fg: t.muted, dim: true })])
  return out
}

function header(input: SwitcherInput, width: number): Line[] {
  const t = input.theme
  const shown =
    input.query === ''
      ? `${count(input.total)} conversations`
      : `${count(input.rows.length)} of ${count(input.total)}`
  const took =
    input.tookMs === null
      ? ''
      : ` · ${input.tookMs < 10 ? input.tookMs.toFixed(1) : Math.round(input.tookMs)} ms`
  const title: Line = [sp(' Sessions', { fg: t.label, bold: true }), sp(`  ${shown}${took}`, { fg: t.muted })]
  const keys = `${input.keys} `
  const used = title.reduce((n, s) => n + textWidth(s.text), 0)
  const chips: Span[] = input.filters.flatMap(f => [
    sp(' '),
    sp(` ${f} `, { fg: t.text, bg: t.completionCurrentBg }),
  ])
  const chipsWidth = chips.reduce((n, s) => n + textWidth(s.text), 0)
  return [
    [
      ...title,
      sp(' '.repeat(Math.max(1, width - used - textWidth(keys)))),
      sp(keys, { fg: t.muted, dim: true }),
    ],
    [
      sp(' › ', { fg: t.accent, bold: true }),
      sp(input.query === '' ? '' : input.query, { fg: t.label }),
      sp(input.query === '' ? 'type to search titles and every message' : '▏', {
        fg: input.query === '' ? t.muted : t.accent,
        italic: input.query === '',
      }),
      sp(
        ' '.repeat(
          Math.max(
            1,
            width -
              4 -
              textWidth(input.query === '' ? 'type to search titles and every message' : input.query + '▏') -
              chipsWidth,
          ),
        ),
      ),
      ...chips,
    ],
    [sp('─'.repeat(width), { fg: t.border })],
  ]
}

function list(input: SwitcherInput, width: number, height: number): Line[] {
  const t = input.theme
  const out: Line[] = []
  const firstShown = Math.max(0, input.selected - Math.floor(height / 3))
  let group = ''
  for (let i = firstShown; i < input.rows.length && out.length < height; i++) {
    const r = input.rows[i]
    if (r === undefined) continue
    const g = day(r.last_active_at, input.now)
    if (g !== group) {
      if (out.length > 0) out.push([])
      out.push([sp(` ${g.toUpperCase()}`, { fg: t.muted, bold: true })])
      group = g
    }
    out.push(...rowLines(r, i === input.selected, input, width))
  }
  return out.slice(0, height)
}

function previewPane(input: SwitcherInput, width: number, height: number): Line[] {
  const t = input.theme
  const r = input.rows[input.selected]
  if (r === undefined) return []
  const out: Line[] = [
    [sp(truncate(sanitize(r.title ?? r.preview), width), { fg: t.label, bold: true })],
    [
      sp(
        truncate(
          [
            r.model,
            r.profile,
            `${count(r.counts.messages)} messages`,
            r.counts.segments > 1 ? `${r.counts.segments} segments` : '',
          ]
            .filter(x => x !== '')
            .join(' · '),
          width,
        ),
        { fg: t.muted },
      ),
    ],
    [],
  ]
  for (const [role, text] of input.preview ?? []) {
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
  if (input.preview === null) out.push([sp('  …', { fg: t.muted })])
  return out.slice(0, height)
}

/** The switcher as rows filling `width` × `height`. */
export function switcher(input: SwitcherInput): Line[] {
  const t = input.theme
  const head = header(input, input.width)
  const body = input.height - head.length
  if (input.layout === 'list' || input.width < 110) return [...head, ...list(input, input.width, body)]
  const left = Math.floor(input.width * 0.58)
  const right = input.width - left - 3
  const a = list(input, left, body)
  const b = previewPane(input, right, body)
  const rows: Line[] = [...head]
  for (let y = 0; y < body; y++) {
    const l = a[y] ?? []
    const used = l.reduce((n, s) => n + textWidth(s.text), 0)
    rows.push([...l, sp(' '.repeat(Math.max(0, left - used))), sp(' │ ', { fg: t.border }), ...(b[y] ?? [])])
  }
  return rows
}
