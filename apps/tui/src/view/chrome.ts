/**
 * The frame around the transcript: the status rule, the composer and the scrollbar
 * (`INVENTORY.md` §1.2, §1.3, §4.1). Pure functions of the facts they show.
 */

import type { Unit } from '../model/composer'
import type { Line, Span, Style } from '../text/styled'
import { textWidth, truncate, truncateStart } from '../text/width'
import { wrap } from '../text/wrap'
import type { Theme } from './theme'

const s = (text: string, style: Style = {}): Span => ({ text, style })

/** Main's busy faces and verbs (content), rotated every 2.5 s from a random start. */
export const FACES = [
  '(｡•́︿•̀｡)',
  '(◔_◔)',
  '(¬‿¬)',
  '( •_•)>⌐■-■',
  '(⌐■_■)',
  '(´･_･`)',
  '◉_◉',
  '(°ロ°)',
  '( ˘⌣˘)♡',
  'ヽ(>∀<☆)☆',
  '٩(๑❛ᴗ❛๑)۶',
  '(⊙_⊙)',
  '(¬_¬)',
  '( ͡° ͜ʖ ͡°)',
  'ಠ_ಠ',
]
export const VERBS = [
  'pondering',
  'contemplating',
  'musing',
  'cogitating',
  'ruminating',
  'deliberating',
  'mulling',
  'reflecting',
  'processing',
  'reasoning',
  'analyzing',
  'computing',
  'synthesizing',
  'formulating',
  'brainstorming',
]
const VERB_WIDTH = Math.max(...VERBS.map(v => v.length)) + 1

export function clock(ms: number): string {
  const total = Math.max(0, Math.floor(ms / 1000))
  const h = Math.floor(total / 3600)
  const m = Math.floor((total % 3600) / 60)
  const sec = total % 60
  if (h > 0) return `${h}h ${m}m`
  if (m > 0) return `${m}m ${sec}s`
  return `${sec}s`
}

function compact(n: number): string {
  if (n < 1000) return String(n)
  if (n < 1_000_000) return `${(n / 1000).toFixed(n < 10_000 ? 1 : 0).replace(/\.0$/, '')}k`
  return `${(n / 1_000_000).toFixed(1).replace(/\.0$/, '')}M`
}

export interface StatusFacts {
  /** The word in the idle slot: ready, summoning hermes…, interrupted, error…. */
  readonly status: string
  readonly busy: { readonly tick: number; readonly elapsedMs: number } | null
  readonly model: string | null
  readonly context: { readonly used: number; readonly max: number } | null
  readonly sessionMs: number | null
  readonly idleMs: number | null
  readonly liveSessions: number
  /** Average seconds per model call and output tokens per second, over the recent calls. */
  readonly speed: { readonly latency: number; readonly tps: number | null } | null
  readonly title: string | null
  readonly cwd: string
}

/** `fake-model` -> `fake model`, as main labels a model in the status rule. */
export function modelLabel(model: string): string {
  const last = model.split('/').pop() ?? model
  return last
    .replace(/^(claude-|anthropic-)/, '')
    .replace(/[-_]/g, ' ')
    .replace(/(\d) (\d)/g, '$1.$2')
}

function statusColor(theme: Theme, status: string): string {
  if (status === 'ready') return theme.ok
  if (status.startsWith('error')) return theme.error
  if (status === 'interrupted') return theme.warn
  return theme.muted
}

function cwdLabel(cwd: string, home: string): string {
  const shown = home !== '' && cwd.startsWith(home) ? `~${cwd.slice(home.length)}` : cwd
  return truncateStart(shown, 28)
}

const SEP = ' │ '
/** The widest elapsed time the rule reserves room for (`59m 59s`). */
const MAX_CLOCK = 7
/** The widest busy face, measured when first drawn (the measure is set by the entry point, after imports). */
const faceWidth = (): number => Math.max(...FACES.map(f => textWidth(f)))

/**
 * The status rule, laid out as main does: the status (or busy face), model and context are
 * pinned; the right side (title or cwd) gets what is left after them; then the tail segments
 * (bar, session clock, idle clock, voice, session count) are added in that order while each fits
 * the room it reserves (a clock reserves its widest form). Nothing is cut mid-segment.
 */
export function statusRule(theme: Theme, facts: StatusFacts, cols: number, home: string): Line {
  const muted: Style = { fg: theme.muted }
  const width = cols - 2
  const left: Span[] = [s('─ ', { fg: theme.border })]
  let slot: number
  if (facts.busy !== null) {
    const face = FACES[Math.floor(facts.busy.tick) % FACES.length] ?? ''
    const verb = VERBS[Math.floor(facts.busy.tick) % VERBS.length] ?? ''
    left.push(s(`${face} ${`${verb}…`.padEnd(VERB_WIDTH)} · ${clock(facts.busy.elapsedMs)}`, muted))
    slot = faceWidth() + 1 + VERB_WIDTH + SEP.length + MAX_CLOCK
  } else {
    left.push(s(facts.status, { fg: statusColor(theme, facts.status) }))
    slot = textWidth(facts.status)
  }
  const model = facts.model === null ? '' : modelLabel(facts.model)
  left.push(s(SEP, muted), s(model, muted))
  let essential = 2 + slot + SEP.length + textWidth(model)
  let pct = 0
  if (facts.context !== null) {
    const { used, max } = facts.context
    const label = cols < 72 ? `${compact(used)} tok` : `${compact(used)}/${compact(max)}`
    left.push(s(SEP, muted), s(label, muted))
    essential += SEP.length + textWidth(label)
    pct = max > 0 ? Math.min(100, Math.round((used / max) * 100)) : 0
  }
  const rightLabel =
    facts.title !== null && facts.title !== '' ? ` ${facts.title} ` : cwdLabel(facts.cwd, home)
  // main measures the rule against the composer's width, the whole screen (`composer.cols`), while
  // drawing it two cells narrower: the right label and the tail segments get those two cells too.
  const measured = cols
  const minLeft = Math.min(measured, Math.max(measured >= 24 ? 8 : 1, essential))
  const rightWidth = Math.max(0, Math.min(textWidth(rightLabel), measured - 3 - minLeft))
  let budget = Math.max(0, measured - (rightWidth > 0 ? 3 : 0) - rightWidth - essential)
  const add = (reserve: number, spans: Span[]): void => {
    if (budget < reserve) return
    budget -= reserve
    left.push(...spans)
  }
  if (facts.context !== null && cols >= 72) {
    const filled = Math.round((pct / 100) * 10)
    const color =
      pct >= 95
        ? theme.statusCritical
        : pct > 80
          ? theme.statusBad
          : pct >= 50
            ? theme.statusWarn
            : theme.statusGood
    const bar = `[${'█'.repeat(filled)}${'░'.repeat(10 - filled)}] ${pct}%`
    add(SEP.length + textWidth(bar), [s(SEP, muted), s(bar, { fg: color })])
  }
  if (cols >= 76 && facts.sessionMs !== null)
    add(SEP.length + MAX_CLOCK, [s(SEP, muted), s(clock(facts.sessionMs), muted)])
  if (cols >= 76 && facts.busy === null && facts.idleMs !== null) {
    add(SEP.length + 2 + MAX_CLOCK, [s(SEP, muted), s(`✓ ${clock(facts.idleMs)}`, muted)])
  }
  if (cols >= 104 && facts.speed !== null) {
    const latency = `◷ ${facts.speed.latency.toFixed(1)}s`
    add(SEP.length + textWidth(latency), [s(SEP, muted), s(latency, muted)])
  }
  if (cols >= 110 && facts.speed !== null && facts.speed.tps !== null) {
    const tps = `↑ ${Math.round(facts.speed.tps)} t/s`
    add(SEP.length + textWidth(tps), [s(SEP, muted), s(tps, muted)])
  }
  if (cols >= 84) add(SEP.length + 9, [s(SEP, muted), s('voice off', muted)])
  if (facts.liveSessions > 0) {
    const label = `${facts.liveSessions} session${facts.liveSessions === 1 ? '' : 's'}`
    add(SEP.length + textWidth(label), [s(SEP, { fg: theme.accent }), s(label, { fg: theme.accent })])
  }
  if (rightWidth === 0) return left
  const used = textWidth(left.map(x => x.text).join(''))
  const right = truncate(rightLabel, rightWidth)
  // The right label sits in a box `rightWidth` wide after ` ─ ` (main's statusRuleWidths): its
  // column is fixed by the label's width, whatever the left side holds.
  const fill = Math.max(1, width - rightWidth - 3 - used + 1)
  const rightStyle: Style =
    facts.title !== null && facts.title !== '' ? { fg: theme.accent, bold: true } : { fg: theme.label }
  return [...left, s(' '.repeat(fill)), s('─ ', { fg: theme.border }), s(right, rightStyle)]
}

export const PLACEHOLDERS = [
  'Ask me anything…',
  'Try "explain this codebase"',
  'Try "write a test for…"',
  'Try "refactor the auth module"',
  'Try "/help" for commands',
  'Try "fix the lint errors"',
  'Try "how does the config loader work?"',
]

export interface ComposerView {
  readonly lines: Line[]
  readonly cursor: { readonly row: number; readonly col: number }
}

/**
 * The composer: the prompt glyph, then the draft wrapped at `width` (chips in the accent colour),
 * or the placeholder when empty; where the cursor goes.
 */
export function composer(
  theme: Theme,
  units: readonly Unit[],
  cursor: number,
  placeholder: string,
  width: number,
): ComposerView {
  const glyph = s(`${theme.promptGlyph} `, { fg: theme.prompt, bold: true })
  const indent = s(' '.repeat(textWidth(glyph.text)))
  if (units.length === 0) {
    if (placeholder === '') return { lines: [[glyph]], cursor: { row: 0, col: 2 } }
    const [first = '', ...rest] = [...placeholder]
    return {
      lines: [[glyph, s(first, { fg: '#ffffff', bg: theme.muted }), s(rest.join(''), { fg: theme.muted })]],
      cursor: { row: 0, col: 2 },
    }
  }
  const spans: Span[] = []
  let offset = 0
  let cursorOffset = 0
  units.forEach((unit, i) => {
    if (i === cursor) cursorOffset = offset
    const text = typeof unit === 'string' ? unit : unit.label
    spans.push(s(text, { fg: typeof unit === 'string' ? theme.text : theme.accent }))
    offset += text.length
  })
  if (cursor >= units.length) cursorOffset = offset
  const wrapped = wrap(spans, Math.max(4, width), { edgeSpace: false })
  const lines: Line[] = []
  let consumed = 0
  let at = { row: 0, col: 0 }
  wrapped.forEach((line, row) => {
    const text = line.spans.map(x => x.text).join('')
    const end = consumed + text.length
    if (cursorOffset >= consumed && cursorOffset <= end)
      at = { row, col: textWidth(text.slice(0, cursorOffset - consumed)) }
    consumed = end + line.dropped.length + (line.hard ? 1 : 0)
    lines.push([row === 0 ? glyph : indent, ...line.spans])
  })
  return { lines, cursor: { row: at.row, col: at.col + textWidth(glyph.text) } }
}

/** One column: `│` track and `┃` thumb, or nothing when everything fits. */
export function scrollbar(theme: Theme, viewport: number, total: number, offsetFromBottom: number): Span[] {
  if (total <= viewport || viewport <= 0) return []
  const thumb = Math.max(1, Math.round((viewport * viewport) / total))
  const top = total - viewport - offsetFromBottom
  const start = Math.round((top / Math.max(1, total - viewport)) * (viewport - thumb))
  return Array.from({ length: viewport }, (_, y) =>
    y >= start && y < start + thumb ? s('┃', { fg: theme.scrollThumb }) : s('│', { fg: theme.scrollTrack }),
  )
}
