/**
 * The whole screen as rows: transcript, the open prompt card or the queue, the activity line, the
 * composer, the status line; an overlay (picker) over the transcript. A function of its arguments
 * only: the live UI, the headless frame writer and the tests all call it.
 */

import type { Battery, Prompt } from '@hermes/wire'
import type { Unit } from '../model/composer'
import type { SessionState } from '../state/session'
import type { Line, Span, Style } from '../text/styled'
import { padEnd, textWidth, truncate, widthMethod } from '../text/width'
import type { Density, LayoutOptions, Reasoning } from '../transcript/layout'
import type { Viewport } from '../transcript/viewport'
import { sanitize } from '../text/sanitize'
import { wrapLines } from '../text/wrap'
import { composer } from '../view/chrome'
import type { Theme } from '../view/theme'
import { litText } from './switcher'
import { type Asked, cardHeight, UNASKED } from './card'
import { compact } from './turn'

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
  /** The model's reasoning: shown, folded or hidden; a settled one in full (`display.reasoning_full`). */
  readonly reasoning?: Reasoning
  readonly reasoningFull?: boolean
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
  /** How far the open prompt's card has been answered (its page, the question shown): its height follows. */
  readonly asked?: (prompt: Prompt) => Asked
  readonly viewport: Viewport
  readonly expanded: ReadonlySet<string>
  readonly draft: { readonly units: readonly Unit[]; readonly cursor: number }
  readonly completions: readonly { readonly name: string; readonly description: string }[]
  readonly completion: number
  readonly picker: Picker | null
  /** A full panel over the transcript (the session switcher, the processes panel): rows, top first. */
  readonly editingPanel?: boolean
  readonly panel?: (height: number) => readonly Line[]
  readonly connection: string
  readonly model: string
  /** The model's context window (`session.info`), once known: the gauge counts against it. */
  readonly window?: number | null
  readonly cwd: string
  readonly placeholder: string
  /** The voice segment of the status line (`voice off`, `voice on [tts]`, `● REC`, `◉ STT`). */
  readonly voice?: string
  /** Notices and command output since the last send, newest last. */
  readonly notices?: readonly { readonly level: 'info' | 'warning' | 'error'; readonly text: string }[]
  /** What Enter does while a turn runs (`display.busy_input_mode`): said at the composer's right edge. */
  readonly busyMode?: 'interrupt' | 'queue' | 'steer'
  /** Files attached to the next message, as `name · size`. */
  readonly attachments?: readonly string[]
  /** Inline mode (main's `HERMES_TUI_INLINE`): the screen is as tall as its rows, not the terminal. */
  readonly inline?: boolean
  /** `display.status_bar.fields`: the status-line segments to show; null or absent: every one. */
  readonly statusFields?: ReadonlySet<string> | null
  /** This machine's battery when the read-out is on (`display.battery`) and has a reading: first on the line. */
  readonly battery?: Battery | null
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

/** What the agent is doing, in one line: thinking, a tool, writing; or how the last turn ended. */
export function activity(input: ScreenInput): Line | null {
  const t = input.look.theme
  const turn = input.session.turn
  if (turn.kind === 'idle') {
    return null // how it ended is the turn's last row in the transcript (views/turn.ts)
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

const plural = (n: number, word: string): string =>
  `${n} ${word}${n === 1 ? '' : word === 'process' ? 'es' : 's'}`

function statusLine(input: ScreenInput): Line {
  const t = input.look.theme
  const s = input.session
  // main's `display.status_bar.fields` (the classic bar's key too): a listed name shows, an unlisted one does not.
  const fields = input.statusFields ?? null
  const ok = (name: string): boolean => fields === null || fields.has(name)
  // A reopened conversation reads its stored context until a turn of this run reports a fresh one.
  const ctx = s.usage?.context_tokens || s.info?.usage.context_tokens || 0
  // Live work only (designer SPEC §2.2): settled processes and agents are history, not news.
  const jobs = ok('bg_tasks') ? s.activity.processes.filter(p => p.state.kind === 'running').length : 0
  const children = ok('bg_subagents')
    ? s.activity.delegations.reduce(
        (n, d) => n + d.children.filter(c => c.state.kind === 'running' || c.state.kind === 'queued').length,
        0,
      )
    : 0
  const work = [
    ...(jobs > 0 ? [plural(jobs, 'process')] : []),
    ...(children > 0 ? [plural(children, 'agent')] : []),
  ].join(' · ')
  const spin = SPIN[Math.floor(input.now * 4) % SPIN.length] ?? '◐'
  // main's battery read-out is the first, pinned, element of the status bar (appChrome.tsx), coloured by its level
  const battery = input.battery && ok('battery') ? input.battery : null
  const left = [
    ...(battery === null
      ? []
      : [sp(`${batteryLabel(battery)} `, { fg: batteryColor(battery, t) }), sp('│ ', { fg: t.muted })]),
    sp(input.connection === 'ready' ? '● ' : '○ ', { fg: input.connection === 'ready' ? t.ok : t.warn }),
    sp(input.model, { fg: t.text }),
    ...(ok('context_pct') || ok('context_detail') ? gauge(ctx, input.window ?? null, t) : []),
    ...(work === '' ? [] : [sp(`  ${spin} ${work}`, { fg: t.accent }), sp(' · Ctrl+B', { fg: t.muted })]),
    ...(s.queue.length > 0 ? [sp(`  ${s.queue.length} queued`, { fg: t.accent })] : []),
    // Scrolled up from the live edge: more is below (End returns), whether or not anything new came (#26).
    ...(input.viewport.anchor.kind === 'at' ? [sp('  ↓ more below · End', { fg: t.accent })] : []),
  ]
  const title = ok('title') ? (s.info?.title ?? '') : ''
  const right = title !== '' ? title : input.cwd
  const label = truncate(right, Math.max(0, Math.min(40, input.cols - lineWidth(left) - 4)))
  // main's tail segments, each at the width main starts it at and only when it fits whole (appChrome.tsx
  // statusBarSegments): the prompt cache's hit rate over the conversation, then the model's average seconds per
  // call and output tokens per second over its last 10 calls.
  let budget = input.cols - lineWidth(left) - textWidth(label) - 3
  for (const segment of tail(input, ok)) {
    if (input.cols < segment.from || textWidth(segment.span.text) > budget) continue
    left.push(segment.span)
    budget -= textWidth(segment.span.text)
  }
  const room = input.cols - lineWidth(left) - 2
  return [
    ...left,
    sp(' '.repeat(Math.max(1, room - textWidth(label)))),
    sp(label, { fg: title !== '' ? t.accent : t.muted }),
    sp(' '),
  ]
}

const lineWidth = (line: Line): number => line.reduce((n, x) => n + textWidth(x.text), 0)

/** main's batteryLabel: a bolt while charging, else a battery. */
function batteryLabel(b: Battery): string {
  return `${b.plugged === true ? '⚡' : '🔋'} ${b.percent ?? '--'}%`
}

/** main's batteryColor: a full or charging battery is good, then warn, bad, critical by level; unknown is muted. */
function batteryColor(b: Battery, t: Theme): string {
  switch (b.category) {
    case 'good':
      return t.ok
    case 'warn':
    case 'bad':
      return t.warn
    case 'critical':
      return t.error
    case 'dim':
      return t.muted
    default: {
      const _exhaustive: never = b.category
      return _exhaustive
    }
  }
}

/** The status line's data segments after the essentials, in main's order of priority, with the width each needs. */
function tail(
  input: ScreenInput,
  ok: (name: string) => boolean,
): { readonly from: number; readonly span: Span }[] {
  const t = input.look.theme
  const usage = input.session.info?.usage
  const hit =
    usage !== undefined && usage.input_tokens > 0 && usage.cache_read_tokens > 0
      ? Math.max(0, Math.min(100, Math.round((usage.cache_read_tokens / usage.input_tokens) * 100)))
      : null
  const speed = input.session.speed.reading()
  const voice = input.voice ?? ''
  const recording = voice.startsWith('●') ? t.error : voice.startsWith('◉') ? t.warn : t.muted
  return [
    ...(voice !== '' && ok('voice') ? [{ from: 84, span: sp(`  ${voice}`, { fg: recording }) }] : []),
    ...(hit !== null && ok('cache_hit')
      ? [{ from: 96, span: sp(`  ◎ ${hit}%`, { fg: hit >= 70 ? t.ok : hit >= 40 ? t.warn : t.muted }) }]
      : []),
    ...(speed !== null && ok('latency')
      ? [{ from: 104, span: sp(`  ◷ ${speed.latency.toFixed(1)}s`, { fg: t.muted }) }]
      : []),
    ...(speed !== null && speed.tps !== null && ok('tps')
      ? [{ from: 110, span: sp(`  ↑ ${Math.round(speed.tps)} t/s`, { fg: t.muted }) }]
      : []),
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
    reasoning: input.look.reasoning ?? 'expanded',
    reasoningFull: input.look.reasoningFull === true,
  }
}

export function optionsKey(look: Look): string {
  return `${look.theme.name}:${look.theme.skin}|${look.density}|${look.toolLines}|${look.focus === true}|${look.reasoning ?? 'expanded'}:${look.reasoningFull === true}|${widthMethod()}`
}

export function screen(input: ScreenInput): Screen {
  const t = input.look.theme
  const width = input.cols - 1
  const prompt = input.session.prompts[0]
  const card: Line[] =
    prompt === undefined
      ? []
      : Array.from(
          { length: cardHeight(prompt, input.asked?.(prompt) ?? UNASKED, input.rows, Math.max(20, width)) },
          (): Line => [],
        )
  // After a person's Stop the queue waits for them (harness 33): it says so, and how to run it.
  const held = input.session.held && input.session.queue.length > 0
  const queue: Line[] = [
    ...input.session.queue
      .slice(0, 3)
      .map((q, i): Line => [
        sp(i === 0 ? (held ? ' on hold ' : '  queued ') : '         ', { fg: held ? t.warn : t.muted }),
        sp(truncate(q.text.replace(/\s+/g, ' '), width - 10), { fg: t.muted }),
      ]),
    ...(held && input.session.turn.kind !== 'running'
      ? [
          [
            sp(truncate('         stopped: enter on an empty line runs them · ↑ edits', width), {
              fg: t.muted,
            }),
          ],
        ]
      : []),
  ]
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
  const space = Math.max(1, input.rows - below.length - header.length)
  const win = input.viewport.window(space, layoutOptions(input), optionsKey(input.look))
  // Inline, the frame is only as tall as what it shows: the rest of the screen is the terminal's own scrollback.
  // A picker or a panel takes the whole screen, as it does in full screen.
  const fit = input.inline === true && input.panel === undefined && input.picker === null
  const height = fit ? Math.min(space, win.content) : space
  const body: readonly Line[] =
    input.panel === undefined
      ? win.rows.slice(space - height)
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
