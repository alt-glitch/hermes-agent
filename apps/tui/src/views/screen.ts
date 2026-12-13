/**
 * The whole screen as rows: transcript, the open prompt card or the queue, the activity line, the
 * composer, the status line; an overlay (picker) over the transcript. A function of its arguments
 * only: the live UI, the headless frame writer and the tests all call it.
 */

import type { Prompt } from '@hermes/wire'
import type { Unit } from '../model/composer'
import type { Finished, SessionState } from '../state/session'
import type { Line, Span, Style } from '../text/styled'
import { padEnd, textWidth, truncate, widthMethod } from '../text/width'
import type { Density, LayoutOptions } from '../transcript/layout'
import type { Viewport } from '../transcript/viewport'
import { sanitize } from '../text/sanitize'
import { wrapLines } from '../text/wrap'
import { composer } from '../view/chrome'
import type { Theme } from '../view/theme'
import { took } from './process'
import { litText } from './switcher'

export type StatusStyle = 'line' | 'header'

export interface Look {
  readonly theme: Theme
  readonly density: Density
  readonly toolLines: number
  readonly status: StatusStyle
  /** `/verbose focus`: your prompts and the answers only. */
  readonly focus?: boolean
  /** The busy indicator (`/indicator`): its frames and how long each shows. */
  readonly indicator?: { readonly frames: readonly string[]; readonly tickMs: number }
}

export interface Picker {
  readonly title: string
  /** `lit`: code-point ranges of `label` to draw highlighted (a search's matches); the label then gets the row. */
  readonly items: readonly {
    readonly label: string
    readonly detail: string
    readonly lit?: readonly { readonly start: number; readonly end: number }[]
  }[]
  readonly index: number
  readonly filter: string
  /** A popup over the middle of the transcript, or a panel over all of it. */
  readonly style: 'popup' | 'panel'
  /** A line said instead of the filter (a confirm card's detail). */
  readonly prompt?: string
  /** The keys it takes, in its bottom border (`↑↓ choose · enter confirm · y/n · esc cancel`). */
  readonly keys?: string
}

export interface ScreenInput {
  readonly cols: number
  readonly rows: number
  readonly now: number
  readonly look: Look
  readonly session: SessionState
  readonly viewport: Viewport
  readonly expanded: ReadonlySet<string>
  readonly draft: { readonly units: readonly Unit[]; readonly cursor: number }
  readonly completions: readonly { readonly name: string; readonly description: string }[]
  readonly completion: number
  readonly picker: Picker | null
  /** A box drawn over the bottom of the transcript, just above the composer (the `?` quick help). */
  readonly help?: (width: number, height: number) => readonly Line[]
  /** A full panel over the transcript (the session switcher, the processes panel): rows, top first. */
  readonly editingPanel?: boolean
  readonly panel?: (height: number) => readonly Line[]
  readonly connection: string
  readonly model: string
  /** The model's context window (`session.info`), once known: the gauge counts against it. */
  readonly window?: number | null
  readonly cwd: string
  readonly placeholder: string
  /** Notices and command output since the last send, newest last. */
  readonly notices?: readonly { readonly level: 'info' | 'warning' | 'error'; readonly text: string }[]
  /** What Enter does while a turn runs (`display.busy_input_mode`): said at the composer's right edge. */
  readonly busyMode?: 'interrupt' | 'queue' | 'steer'
  /** Files attached to the next message, as `name · size`. */
  readonly attachments?: readonly string[]
}

export interface Screen {
  readonly rows: Line[]
  readonly cursor: { readonly row: number; readonly col: number } | null
  /** The rows the transcript (or a panel over it) takes. */
  readonly body: { readonly top: number; readonly height: number }
  /** The rows left for the open prompt's card, above the composer (height 0: none open). */
  readonly card?: { readonly top: number; readonly height: number }
}

const sp = (text: string, style: Style = {}): Span => ({ text, style })
const SPIN = ['◐', '◓', '◑', '◒']

function elapsed(seconds: number): string {
  if (seconds < 60) return `${Math.floor(seconds)}s`
  const m = Math.floor(seconds / 60)
  return m < 60 ? `${m}m ${Math.floor(seconds % 60)}s` : `${Math.floor(m / 60)}h ${m % 60}m`
}

/** The newest message is a reply streaming in (the activity line says `writing`, not `thinking`: #25). */
function writing(session: SessionState): boolean {
  const store = session.store
  const id = store.idAt(store.count - 1)
  return id !== undefined && (store.liveOf(id)?.text ?? '') !== ''
}

/** Output tokens in a turn's end line: `850`, `1.2k`, `12k`, `1.5M`. */
function outTokens(n: number): string {
  return n >= 1000 && n < 10_000 ? `${(n / 1000).toFixed(1)}k` : compact(n)
}

/** How the last turn ended, for a few seconds after it did (SPEC §7.2): an answer muted with its clock, calls
 * and output; a stop, a cut or the budget in amber with what did it; a failure says so (its error is drawn in
 * the transcript). */
export function ended(f: Finished, t: Theme): Line {
  // The clock a call's row uses: `0.4s` under 10 s (never `0s` or `0.0s`), then `12s`, `1m 15s`.
  const time = took(f.took)
  if (f.error === null && f.outcome === 'answered') {
    const parts = [
      time,
      ...(f.tools > 0 ? [plural(f.tools, 'tool')] : []),
      ...(f.output > 0 ? [`${outTokens(f.output)} out`] : []),
    ]
    return [sp('✓ ', { fg: t.ok }), sp(parts.join(' · '), { fg: t.muted })]
  }
  const amber = (words: string): Line => [sp('■ ', { fg: t.warn }), sp(`${words} · ${time}`, { fg: t.warn })]
  switch (f.outcome) {
    case 'interrupted':
      return amber('stopped by you')
    case 'lost':
      return amber('lost with the backend')
    case 'truncated':
      return amber('cut at the output limit')
    case 'budget':
      return amber(`stopped at the turn budget (${plural(f.tools, 'tool')})`)
    case 'answered':
    case 'failed':
      return [sp('✗ ', { fg: t.error }), sp(`failed · ${time}`, { fg: t.muted })]
    default: {
      const _exhaustive: never = f.outcome
      return _exhaustive
    }
  }
}

/** What the agent is doing, in one line: thinking, a tool, writing; or how the last turn ended. */
export function activity(input: ScreenInput): Line | null {
  const t = input.look.theme
  const turn = input.session.turn
  if (turn.kind === 'idle') {
    const f = turn.finished
    return f === null || input.now - f.at > 8 ? null : ended(f, t)
  }
  const ind = input.look.indicator ?? { frames: SPIN, tickMs: 250 }
  const spin = ind.frames[Math.floor((input.now * 1000) / ind.tickMs) % ind.frames.length] ?? '◐'
  const running = input.session.running()
  if (input.session.prompts.length > 0 && !turn.stopping)
    return [
      sp('? ', { fg: t.warn, bold: true }),
      sp('waiting for your answer', { fg: t.warn }),
      sp(` · ${elapsed(input.now - turn.startedAt)}`, { fg: t.muted }),
    ]
  const doing = turn.stopping
    ? 'stopping'
    : running.length > 0
      ? `running ${running
          .map(r => r.name)
          .slice(-2)
          .join(', ')}${running.length > 2 ? ` +${running.length - 2}` : ''}`
      : turn.phase === 'compressing'
        ? 'compressing context'
        : writing(input.session)
          ? 'writing'
          : 'thinking'
  return [
    sp(`${spin} `, { fg: t.accent }),
    sp(doing, { fg: t.text }),
    sp(` · ${elapsed(input.now - turn.startedAt)}`, { fg: t.muted }),
    sp('  ctrl+c to interrupt', { fg: t.muted }),
  ]
}

/** Detail rows an approval card shows before `… N more lines` (3 on a short screen, so the choices stay). */
export function detailRows(rows: number): number {
  return rows <= 30 ? 3 : 6
}

/** Rows the prompt card takes above the composer (drawn by `ui/prompt-card.tsx`); borders included. */
export function cardHeight(p: Prompt, rows: number): number {
  switch (p.kind) {
    case 'approval': {
      const lines = p.detail.split('\n').length
      const shown = Math.min(lines, detailRows(rows)) + (lines > detailRows(rows) ? 1 : 0)
      return 2 + shown + 1 + p.choices.length
    }
    case 'clarify': {
      const most = Math.max(0, ...p.questions.map(q => q.choices.length))
      return 2 + 1 + most
    }
    case 'secret':
      return 3
    default: {
      const _exhaustive: never = p
      return _exhaustive
    }
  }
}

/** `48k/200k 24%` (main's `10/256k`): amber from 80%, red from 95% with the action that frees room. */
function gauge(used: number, window: number | null, t: Theme): Span[] {
  // Before the first reading of a conversation not yet created there is nothing to say (not `0 ctx`).
  if ((window === null || window <= 0) && used <= 0) return []
  if (window === null || window <= 0) return [sp(`  ${compact(used)} ctx`, { fg: t.muted })]
  const pct = Math.min(100, Math.round((used / window) * 100))
  const style: Style = { fg: pct >= 95 ? t.error : pct >= 80 ? t.warn : t.muted }
  return [
    sp(`  ${compact(used)}/${compact(window)} ${pct}%`, style),
    ...(pct >= 95 ? [sp(' /compress', { fg: t.error })] : []),
  ]
}

/** Tokens as main's status line writes them: `15`, `10k`, `256k`, `1M`. */
export function compact(n: number): string {
  if (n >= 1_000_000) return `${Number((n / 1_000_000).toFixed(n >= 10_000_000 ? 0 : 1))}M`
  if (n >= 1000) return `${Math.round(n / 1000)}k`
  return String(n)
}

const plural = (n: number, word: string): string =>
  `${n} ${word}${n === 1 ? '' : word === 'process' ? 'es' : 's'}`

function statusLine(input: ScreenInput): Line {
  const t = input.look.theme
  const s = input.session
  // A reopened conversation reads its stored context until a turn of this run reports a fresh one.
  const ctx = s.usage?.context_tokens || s.info?.usage.context_tokens || 0
  // Live work only (designer SPEC §2.2): settled processes and agents are history, not news.
  const jobs = s.activity.processes.filter(p => p.state.kind === 'running').length
  const children = s.activity.delegations.reduce(
    (n, d) => n + d.children.filter(c => c.state.kind === 'running' || c.state.kind === 'queued').length,
    0,
  )
  const work = [
    ...(jobs > 0 ? [plural(jobs, 'process')] : []),
    ...(children > 0 ? [plural(children, 'agent')] : []),
  ].join(' · ')
  const spin = SPIN[Math.floor(input.now * 4) % SPIN.length] ?? '◐'
  const left = [
    sp(input.connection === 'ready' ? '● ' : '○ ', { fg: input.connection === 'ready' ? t.ok : t.warn }),
    sp(input.model, { fg: t.text }),
    ...gauge(ctx, input.window ?? null, t),
    ...(work === '' ? [] : [sp(`  ${spin} ${work}`, { fg: t.accent }), sp(' · Ctrl+B', { fg: t.muted })]),
    ...(s.queue.length > 0 ? [sp(`  ${s.queue.length} queued`, { fg: t.accent })] : []),
    // Scrolled up from the live edge: more is below (End returns), whether or not anything new came (#26).
    ...(input.viewport.anchor.kind === 'at' ? [sp('  ↓ more below · End', { fg: t.accent })] : []),
  ]
  const title = s.info?.title ?? ''
  const right = title !== '' ? title : input.cwd
  const used = left.reduce((n, x) => n + textWidth(x.text), 0)
  const room = input.cols - used - 2
  const label = truncate(right, Math.max(0, Math.min(40, room - 2)))
  return [
    ...left,
    sp(' '.repeat(Math.max(1, room - textWidth(label)))),
    sp(label, { fg: title !== '' ? t.accent : t.muted }),
    sp(' '),
  ]
}

function pickerRows(
  p: Picker,
  t: Theme,
  cols: number,
  height: number,
): { rows: Line[]; x: number; y: number } {
  const panel = p.style === 'panel'
  const w = panel ? cols - 1 : Math.min(cols - 4, 72)
  const visible = Math.max(3, Math.min(p.items.length, panel ? height - 6 : Math.min(12, height - 6)))
  const start = Math.max(0, Math.min(p.index - Math.floor(visible / 2), p.items.length - visible))
  const b: Style = { fg: t.border }
  const rows: Line[] = [
    [
      sp('╭─ ', b),
      sp(p.title, { fg: t.accent, bold: true }),
      sp(' ' + '─'.repeat(Math.max(0, w - textWidth(p.title) - 5)) + '╮', b),
    ],
    p.prompt === undefined
      ? [
          sp('│ ', b),
          sp('› ', { fg: t.accent }),
          sp(padEnd(truncate(p.filter, w - 6), w - 5), { fg: t.text }),
          sp('│', b),
        ]
      : [sp('│ ', b), sp(padEnd(truncate(p.prompt, w - 4), w - 3), { fg: t.text }), sp('│', b)],
  ]
  for (let i = start; i < start + visible && i < p.items.length; i++) {
    const it = p.items[i]
    if (it === undefined) continue
    const on = i === p.index
    const base: Style = on ? { fg: t.text, bold: true } : { fg: t.text }
    if (it.lit !== undefined) {
      const detail = truncate(it.detail, 12)
      const room = w - 6 - textWidth(detail) - 2
      const label = litText(it.label, it.lit, room, base, { fg: t.accent, bold: true, underline: true })
      const used = label.reduce((n, s) => n + textWidth(s.text), 0)
      rows.push([
        sp('│ ', b),
        sp(on ? '▸ ' : '  ', { fg: t.accent }),
        ...label,
        sp(padEnd(' '.repeat(Math.max(0, room - used)) + '  ' + detail, w - 5 - used), { fg: t.muted }),
        sp('│', b),
      ])
      continue
    }
    const label = truncate(it.label, Math.floor((w - 6) * 0.6))
    const detail = truncate(it.detail, w - 6 - textWidth(label) - 2)
    rows.push([
      sp('│ ', b),
      sp(on ? '▸ ' : '  ', { fg: t.accent }),
      sp(label, base),
      sp(padEnd('  ' + detail, w - 5 - textWidth(label)), { fg: t.muted }),
      sp('│', b),
    ])
  }
  const keys = p.keys === undefined ? '' : truncate(p.keys, w - 6)
  rows.push(
    keys === ''
      ? [sp('╰' + '─'.repeat(w - 2) + '╯', b)]
      : [
          sp('╰─ ', b),
          sp(keys, { fg: t.muted }),
          sp(' ' + '─'.repeat(Math.max(0, w - textWidth(keys) - 5)) + '╯', b),
        ],
  )
  return panel
    ? { rows, x: 0, y: 0 }
    : { rows, x: Math.floor((cols - w) / 2), y: Math.max(1, Math.floor((height - rows.length) / 3)) }
}

/** Put `over` on top of `base` starting at column `x` (cells). */
export function overlay(base: Line, x: number, over: Line): Line {
  const out: Span[] = []
  let col = 0
  for (const s of base) {
    if (col >= x) break
    const w = textWidth(s.text)
    if (col + w <= x) {
      out.push(s)
      col += w
    } else {
      out.push(sp(truncate(s.text, x - col), s.style))
      col = x
    }
  }
  if (col < x) out.push(sp(' '.repeat(x - col)))
  return [...out, ...over]
}

export function layoutOptions(input: Pick<ScreenInput, 'cols' | 'look' | 'expanded'>): LayoutOptions {
  return {
    width: input.cols - 1,
    theme: input.look.theme,
    density: input.look.density,
    toolLines: input.look.toolLines,
    expanded: input.expanded,
    focus: input.look.focus === true,
  }
}

export function optionsKey(look: Look): string {
  return `${look.theme.name}:${look.theme.skin}|${look.density}|${look.toolLines}|${look.focus === true}|${widthMethod()}`
}

export function screen(input: ScreenInput): Screen {
  const t = input.look.theme
  const width = input.cols - 1
  const prompt = input.session.prompts[0]
  const card: Line[] =
    prompt === undefined ? [] : Array.from({ length: cardHeight(prompt, input.rows) }, (): Line => [])
  const queue: Line[] = input.session.queue
    .slice(0, 3)
    .map((q, i) => [
      sp(i === 0 ? '  queued ' : '         ', { fg: t.muted }),
      sp(truncate(q.text.replace(/\s+/g, ' '), width - 10), { fg: t.muted }),
    ])
  const act = activity(input)
  const notes: Line[] = []
  // A failed turn's words are said once: a line the newest stored message already says is not repeated.
  const store = input.session.store
  const last = store.idAt(store.count - 1)
  const newest = last === undefined ? undefined : store.body(last)
  const already = new Set(
    (newest?.parts ?? []).flatMap(p => (p.kind === 'text' ? p.text.split('\n').map(l => l.trim()) : [])),
  )
  for (const n of input.notices ?? []) {
    const style: Style = { fg: n.level === 'error' ? t.error : n.level === 'warning' ? t.warn : t.muted }
    const lines = sanitize(n.text)
      .split('\n')
      .filter(l => n.level !== 'error' || l.trim() === '' || !already.has(l.trim()))
    lines.slice(0, 12).forEach((line, index) => {
      const first = index === 0 ? (n.level === 'info' ? '· ' : '! ') : '  '
      if (n.level !== 'info') {
        // Errors and warnings wrap in full: the sentence that says what to do is never cut at the edge.
        const wrapped = wrapLines([sp(line, index === 0 ? style : { fg: t.muted })], Math.max(1, width - 3))
        wrapped.forEach((part, i) => notes.push([sp(i ? '  ' : first, style), ...part]))
      } else notes.push([sp(first, style), sp(truncate(line, width - 3), style)])
    })
    if (lines.length > 12)
      notes.push([sp(`  … ${lines.length - 12} more lines`, { fg: t.muted, italic: true })])
  }

  const files: Line[] =
    (input.attachments ?? []).length === 0
      ? []
      : [
          [
            sp('  ⧉ ', { fg: t.accent }),
            sp(truncate((input.attachments ?? []).join('   '), width - 30), { fg: t.text }),
            sp('  backspace removes', { fg: t.muted }),
          ],
        ]
  const comp = composer(t, input.draft.units, input.draft.cursor, input.placeholder, width - 2)
  // While a turn runs, say what Enter will do, so nobody loses a turn by surprise (designer SPEC §5).
  const said = { interrupt: 'enter interrupts', queue: 'enter queues', steer: 'enter steers' } as const
  const first = comp.lines[0]
  if (input.session.turn.kind === 'running' && input.busyMode !== undefined && first !== undefined) {
    const hint = said[input.busyMode]
    const used = first.reduce((n, x) => n + textWidth(x.text), 0)
    if (comp.lines.length === 1 && used + textWidth(hint) + 4 <= width)
      comp.lines[0] = [...first, sp(' '.repeat(width - used - textWidth(hint))), sp(hint, { fg: t.muted })]
  }
  const pop: Line[] = input.completions
    .slice(0, 8)
    .map((c, i) => [
      sp(i === input.completion ? '▸ ' : '  ', { fg: t.accent }),
      sp(
        padEnd(truncate(c.name, 26), 28),
        i === input.completion ? { fg: t.accent, bold: true } : { fg: t.text },
      ),
      sp(truncate(c.description, width - 32), { fg: t.muted }),
    ])
  const header: Line[] =
    input.look.status === 'header' ? [statusLine(input), [sp('─'.repeat(width), { fg: t.border })]] : []
  const footer: Line[] = input.look.status === 'line' ? [statusLine(input)] : []
  const below = [
    ...card,
    ...queue,
    ...(act === null ? [] : [[], act]),
    ...pop,
    ...files,
    ...comp.lines,
    ...footer,
  ]
  // Keep the newest notices that fit without pushing the prompt or cursor off screen.
  const room = Math.max(0, input.rows - below.length - header.length - 1)
  if (notes.length > room) notes.splice(0, notes.length - room)
  below.unshift(...notes)
  const height = Math.max(1, input.rows - below.length - header.length)
  const win = input.viewport.window(height, layoutOptions(input), optionsKey(input.look))
  const body: readonly Line[] =
    input.panel === undefined
      ? win.rows
      : [...input.panel(height).slice(0, height), ...Array.from({ length: height }, (): Line => [])].slice(
          0,
          height,
        )
  const rows: Line[] = [...header, ...body, ...below]
  if (input.picker !== null) {
    const p = pickerRows(input.picker, t, input.cols, input.rows)
    p.rows.forEach((r, j) => {
      const y = p.y + j
      if (y < rows.length) rows[y] = overlay(rows[y] ?? [], p.x, r)
    })
  }
  const composerTop =
    notes.length +
    header.length +
    height +
    card.length +
    queue.length +
    (act === null ? 0 : 2) +
    pop.length +
    files.length
  if (input.help !== undefined) {
    const box = input.help(width, height)
    const top = Math.max(header.length, header.length + height - box.length)
    box.forEach((r, j) => {
      if (top + j < header.length + height) rows[top + j] = overlay(rows[top + j] ?? [], 0, r)
    })
  }
  const cursor =
    input.editingPanel || (input.picker === null && input.panel === undefined && prompt === undefined)
      ? { row: composerTop + comp.cursor.row, col: comp.cursor.col }
      : null
  return {
    rows: rows.slice(0, input.rows),
    cursor,
    body: { top: header.length, height },
    card: { top: notes.length + header.length + height, height: card.length },
  }
}
