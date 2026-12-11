/**
 * Boxes over or under the transcript: the approval card, the clarify panel, the slash palette and
 * list pickers (`INVENTORY.md` §6.1, §7). Each is a pure function of its state and width.
 */

import type { ApprovalPrompt, ClarifyPrompt } from '@hermes/wire'
import type { Line, Span, Style } from '../text/styled'
import { padEnd, textWidth, truncate } from '../text/width'
import { wrap } from '../text/wrap'
import type { Theme } from './theme'

const s = (text: string, style: Style = {}): Span => ({ text, style })

/** A double-bordered box `width` cells wide around `body` (one cell of padding each side). */
export function box(body: readonly Line[], width: number, border: string, fill: Style = {}): Line[] {
  const inner = width - 4
  const edge = { fg: border }
  return [
    [s(`╔${'═'.repeat(width - 2)}╗`, edge)],
    ...body.map(line => {
      const used = textWidth(line.map(x => x.text).join(''))
      return [s('║ ', edge), ...line, s(' '.repeat(Math.max(0, inner - used)), fill), s(' ║', edge)]
    }),
    [s(`╚${'═'.repeat(width - 2)}╝`, edge)],
  ]
}

const APPROVAL_LABELS: Readonly<Record<string, string>> = {
  once: 'Allow once',
  session: 'Allow this session',
  always: 'Always allow',
  deny: 'Deny',
}

export interface ApprovalState {
  readonly prompt: ApprovalPrompt
  readonly selected: number
}

/** The choices an approval card offers, in order: the prompt's, then "tell Hermes instead". */
export function approvalChoices(prompt: ApprovalPrompt): string[] {
  const base: string[] =
    prompt.choices.length > 0 ? [...prompt.choices] : ['once', 'session', 'always', 'deny']
  return base.includes('deny') ? [...base, 'tell'] : base
}

export function approvalCard(theme: Theme, state: ApprovalState, width: number): Line[] {
  const inner = width - 4
  const choices = approvalChoices(state.prompt)
  const body: Line[] = [
    [
      s(truncate(`⚠ approval required · ${state.prompt.title || 'dangerous command'}`, inner), {
        fg: theme.warn,
        bold: true,
      }),
    ],
    ...state.prompt.detail
      .split('\n')
      .flatMap(line => wrap([s(line, { fg: theme.text })], inner - 1).map(w => [s(' ')].concat(w.spans))),
    ...choices.map((choice, i) => {
      const label =
        choice === 'tell' ? 'No, and tell Hermes what to do instead' : (APPROVAL_LABELS[choice] ?? choice)
      const selected = i === state.selected
      return selected
        ? [s('▸ ', { fg: theme.accent }), s(`${i + 1}. ${label}`, { fg: theme.text, bold: true })]
        : [s(`  ${i + 1}. ${label}`, { fg: theme.muted })]
    }),
    [
      s(truncate(`↑/↓ select · Enter confirm · 1-${choices.length} quick pick · Esc/Ctrl+C deny`, inner), {
        fg: theme.muted,
      }),
    ],
  ]
  return box(body, width, theme.warn)
}

export interface ClarifyState {
  readonly prompt: ClarifyPrompt
  readonly question: number
  readonly selected: number
  /** Answers so far, by question id. */
  readonly answers: ReadonlyMap<string, string>
  /** The free-text answer being typed for the current question, when typing. */
  readonly typing: string | null
}

export function clarifyPanel(theme: Theme, state: ClarifyState, width: number): Line[] {
  const { prompt } = state
  const count = prompt.questions.length
  const out: Line[] = [
    [
      s('ask ', { fg: theme.accent, bold: true }),
      s(`${count} question${count === 1 ? '' : 's'}`, { fg: theme.text, bold: true }),
    ],
  ]
  prompt.questions.forEach((question, q) => {
    const answer = state.answers.get(question.id)
    const active = q === state.question
    const mark = answer !== undefined ? '✓' : active ? '▸' : '·'
    out.push([
      s(`${mark} ${question.question}`, active ? { fg: theme.text, bold: true } : { fg: theme.muted }),
    ])
    if (answer !== undefined && !active) out.push([s(`  ${answer}`, { fg: theme.ok })])
    if (!active) return
    const options = [...question.choices, 'Other (type your answer)']
    if (state.typing !== null || question.choices.length === 0) {
      out.push([s('  > ', { fg: theme.accent }), s(state.typing ?? '', { fg: theme.text })])
      return
    }
    options.forEach((option, i) => {
      out.push(
        i === state.selected
          ? [s('  ▸ ', { fg: theme.accent }), s(`${i + 1}. ${option}`, { fg: theme.text, bold: true })]
          : [s(`    ${i + 1}. ${option}`, { fg: theme.muted })],
      )
    })
  })
  const last = state.question === count - 1
  const hint =
    state.typing !== null
      ? `${state.answers.size}/${count} answered · Enter ${last ? 'confirm and continue' : 'lock answer'} · Esc back`
      : `${state.answers.size}/${count} answered · ↑/↓ select · Enter ${last ? 'confirm and continue' : 'lock answer'} · Tab/Shift+Tab switch question · Esc/Ctrl+C cancel`
  out.push(...wrap([s(hint, { fg: theme.muted })], width).map(w => w.spans.slice()))
  return out
}

export interface PaletteRow {
  readonly name: string
  readonly description: string
}

/** The slash palette: up to 16 rows around the selection, names padded to the widest shown. */
export function palette(theme: Theme, rows: readonly PaletteRow[], selected: number, width: number): Line[] {
  const visible = 16
  const start = Math.max(0, Math.min(selected - Math.floor(visible / 2), rows.length - visible))
  const shown = rows.slice(start, start + visible)
  const nameWidth = Math.max(0, ...shown.map(r => textWidth(r.name))) + 1
  const inner = width - 4
  const body: Line[] = []
  shown.forEach((row, i) => {
    const current = start + i === selected
    const bg: Style = current ? { bg: theme.completionCurrentBg } : {}
    const desc = wrap([s(row.description, { fg: theme.statusFg, ...bg })], Math.max(8, inner - nameWidth - 1))
    desc.forEach((line, n) => {
      const head =
        n === 0
          ? s(` ${padEnd(row.name, nameWidth)}`, { fg: theme.label, bold: true, ...bg })
          : s(' '.repeat(nameWidth + 1), bg)
      body.push([head, ...line.spans])
    })
  })
  return box(body, width, theme.primary)
}

export interface PickerState {
  readonly title: string
  readonly subtitle: readonly string[]
  readonly rows: readonly string[]
  readonly selected: number
  readonly hint: string
  /** main's fixed-height list (the model picker's steps): an ↑ slot, 12 row slots, a ↓ slot. */
  readonly slots?: boolean
  /** The model picker's save scope, shown above the hint. */
  readonly scope?: string
}

/** A numbered list picker in a box: `▸ 1. row`, 12 rows at a time, `↑ N more` above when scrolled. */
export function picker(theme: Theme, state: PickerState, width: number): Line[] {
  const inner = width - 4
  const visible = 12
  const start = Math.max(0, Math.min(state.selected - visible + 1, state.rows.length - visible))
  const body: Line[] = [
    [s(truncate(state.title, inner), { fg: theme.accent, bold: true })],
    ...state.subtitle.map(line => [s(truncate(line, inner), { fg: theme.muted })]),
  ]
  if (start > 0) body.push([s(` ↑ ${start} more`, { fg: theme.muted })])
  else if (state.slots === true) body.push([])
  state.rows.slice(Math.max(0, start), Math.max(0, start) + visible).forEach((row, i) => {
    const n = Math.max(0, start) + i
    body.push(
      n === state.selected
        ? [
            s('▸ ', { fg: theme.accent }),
            s(truncate(`${n + 1}. ${row}`, inner - 2), {
              fg: theme.text,
              bold: true,
              bg: theme.completionCurrentBg,
            }),
          ]
        : [s(truncate(`  ${n + 1}. ${row}`, inner), { fg: theme.muted })],
    )
  })
  if (state.slots === true)
    for (let i = state.rows.length - Math.max(0, start); i < visible; i++) body.push([])
  const below = state.rows.length - Math.max(0, start) - visible
  if (below > 0) body.push([s(` ↓ ${below} more`, { fg: theme.muted })])
  else if (state.slots === true) body.push([])
  if (state.scope !== undefined)
    body.push([s(truncate(`persist: ${state.scope} · ^g toggle`, inner), { fg: theme.muted })])
  body.push([s(truncate(state.hint, inner), { fg: theme.muted })])
  return box(body, width, theme.border)
}

/** One row of the session switcher, its columns as main lays them out. */
export interface SwitcherRow {
  readonly kind: 'new' | 'live' | 'stored'
  readonly number: string
  readonly id: string
  readonly status: string
  readonly model: string
  readonly title: string
}

const fit = (text: string, width: number): string =>
  textWidth(text) > width ? truncate(text, width) : padEnd(text, width)

/**
 * The session switcher (`/resume`, Ctrl+X): `Sessions`, the live and resumable counts, the `+ new`
 * row, live rows, stored rows (columns: cursor 2, number 5, id 11, status 11, model 18, title),
 * then the footer for the selected row's kind (main's ActiveSessionSwitcher).
 */
export function switcher(
  theme: Theme,
  state: { readonly counts: string; readonly rows: readonly SwitcherRow[]; readonly selected: number },
  width: number,
): Line[] {
  const inner = width - 4
  const body: Line[] = [
    [s('Sessions', { fg: theme.accent, bold: true })],
    [s(state.counts, { fg: theme.muted })],
  ]
  state.rows.forEach((row, i) => {
    const text = `${fit(row.number, 5)}${fit(row.id, 11)}${fit(row.status, 11)}${fit(row.model, 18)}${row.title}`
    body.push(
      i === state.selected
        ? [
            s('▸ ', { fg: theme.accent }),
            s(truncate(text, inner - 2), { fg: theme.text, bold: true, bg: theme.completionCurrentBg }),
          ]
        : [s(truncate(`  ${text}`, inner), { fg: theme.muted })],
    )
  })
  const kind = state.rows[state.selected]?.kind ?? 'new'
  const footer =
    kind === 'new'
      ? ['New row: type prompt · Enter start · Tab model']
      : [
          kind === 'live' ? 'Session row: Enter switch · Ctrl+D close' : 'Resumable: Enter resume · d delete',
          'Select +new to type a prompt',
        ]
  body.push(
    [],
    ...[...footer, '↑↓ move · Ctrl+N new · Ctrl+R refresh · Esc close'].map(line => [
      s(truncate(line, inner), { fg: theme.muted }),
    ]),
  )
  return box(body, width, theme.border)
}
