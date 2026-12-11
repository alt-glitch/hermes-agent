/**
 * Boxes over or under the transcript: the approval card, the clarify panel, the slash palette and
 * list pickers (`INVENTORY.md` §6.1, §7). Each is a pure function of its state and width.
 */

import type { ApprovalDecision, ApprovalPrompt, ClarifyPrompt, SessionId } from '@hermes/wire'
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
/** A choice on the approval card: a decision, or `tell` (deny and say why in the composer). */
export type ApprovalChoice = ApprovalDecision | 'tell'

export function approvalChoices(prompt: ApprovalPrompt): readonly ApprovalChoice[] {
  const base: readonly ApprovalDecision[] =
    prompt.choices.length > 0 ? prompt.choices : ['once', 'session', 'always', 'deny']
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
  const card = box(body, width, theme.warn)
  // main draws the title row one cell short, a track `│` before its right edge (its transcript
  // scrollbar showing through the card).
  const title = body[0] ?? []
  const used = textWidth(title.map(x => x.text).join(''))
  card[1] = [
    s('║ ', { fg: theme.warn }),
    ...title,
    s(' '.repeat(Math.max(0, inner - 1 - used))),
    s('│', { fg: theme.border }),
    s('║', { fg: theme.warn }),
  ]
  return card
}

export interface ConfirmState {
  readonly title: string
  readonly detail: string
  readonly cancelLabel: string
  readonly confirmLabel: string
  /** 0: the cancel row, 1: the confirm row. */
  readonly selected: 0 | 1
}

/** main's danger confirmation (`/new`, `/clear`): title, detail, cancel first, then confirm. */
export function confirmBox(theme: Theme, state: ConfirmState, width: number): Line[] {
  const inner = width - 4
  const accent = theme.error
  const choices: readonly (readonly [string, string])[] = [
    [state.cancelLabel, theme.text],
    [state.confirmLabel, theme.error],
  ]
  const body: Line[] = [
    [s(truncate(`⚠ ${state.title}`, inner), { fg: accent, bold: true })],
    [s(' '), s(truncate(state.detail, inner - 1), { fg: theme.text })],
    ...choices.map(([label, color], i) =>
      i === state.selected
        ? [s('▸ ', { fg: accent }), s(label, { fg: color })]
        : [s('  '), s(label, { fg: theme.muted })],
    ),
    [s(truncate('↑/↓ select · Enter confirm · Y/N quick · Esc cancel', inner), { fg: theme.muted })],
  ]
  return box(body, width, accent)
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
/** A row of the session switcher: a stored row names its session; the others are labels. */
export type SwitcherRow = {
  readonly number: string
  readonly status: string
  readonly model: string
  readonly title: string
} & (
  | { readonly kind: 'new' | 'live'; readonly id: string }
  | { readonly kind: 'stored'; readonly id: SessionId }
)

/** A styled line cut to `cells`, the last span ending in `…` when it did not fit. */
function cut(line: readonly Span[], cells: number): Span[] {
  const out: Span[] = []
  let left = cells
  for (const part of line) {
    const width = textWidth(part.text)
    if (width <= left) {
      out.push(part)
      left -= width
      continue
    }
    if (left > 0) out.push(s(truncate(part.text, left), part.style))
    break
  }
  return out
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
  state: {
    readonly counts: string
    readonly rows: readonly SwitcherRow[]
    readonly selected: number
    /** The stored row whose delete is armed: its title asks for the second `d`. */
    readonly armed: SessionId | null
  },
  width: number,
): Line[] {
  const inner = width - 4
  const body: Line[] = [
    [s('Sessions', { fg: theme.accent, bold: true })],
    [s(state.counts, { fg: theme.muted })],
  ]
  state.rows.forEach((row, i) => {
    const head = `${fit(row.number, 5)}${fit(row.id, 11)}`
    const middle = `${fit(row.status, 11)}${fit(row.model, 18)}`
    const armed = row.kind === 'stored' && row.id === state.armed
    const title = armed ? 'press d again to delete' : row.title
    const room = Math.max(0, inner - 2 - textWidth(head + middle))
    const bg = theme.completionCurrentBg
    if (i === state.selected) {
      // The selected row is drawn whole on the selection background: cursor, number and id bold,
      // then the status and model columns, then the title bold (an armed delete in the label colour).
      body.push([
        s(truncate(`▸ ${head}`, inner), { fg: theme.text, bold: true, bg }),
        s(truncate(middle, Math.max(0, inner - 2 - textWidth(head))), { fg: theme.text, bg }),
        s(truncate(title, room), { fg: armed ? theme.label : theme.text, bold: true, bg }),
      ])
      return
    }
    // `+ new` and `current` name themselves in the label colour; the rest of a row is muted.
    const named =
      row.kind === 'stored'
        ? [s(`  ${head}`, { fg: theme.muted })]
        : row.kind === 'new'
          ? [s('  '), s(head, { fg: theme.label })]
          : [s(`  ${fit(row.number, 5)}`, { fg: theme.muted }), s(fit(row.id, 11), { fg: theme.label })]
    body.push([
      ...named,
      s(truncate(middle, Math.max(0, inner - 2 - textWidth(head))), { fg: theme.muted }),
      s(truncate(title, room), armed ? { fg: theme.label, bold: true } : { fg: theme.muted }),
    ])
  })
  const kind = state.rows[state.selected]?.kind ?? 'new'
  // Footer lines as main marks them: a row kind's name in the label colour, keys in the accent.
  const footer: (readonly [string, 'label' | 'key' | 'text'][])[] =
    kind === 'new'
      ? [
          [
            ['New row: ', 'label'],
            ['type prompt · ', 'text'],
            ['Enter ', 'key'],
            ['start · ', 'text'],
            ['Tab ', 'key'],
            ['model', 'text'],
          ],
        ]
      : [
          kind === 'live'
            ? [
                ['Session row: ', 'label'],
                ['Enter ', 'key'],
                ['switch · ', 'text'],
                ['Ctrl+D ', 'key'],
                ['close', 'text'],
              ]
            : [
                ['Resumable: ', 'label'],
                ['Enter ', 'key'],
                ['resume · ', 'text'],
                ['d ', 'key'],
                ['delete', 'text'],
              ],
          [
            ['Select ', 'text'],
            ['+new ', 'label'],
            ['to type a prompt', 'text'],
          ],
        ]
  footer.push([
    ['↑↓ ', 'key'],
    ['move · ', 'text'],
    ['Ctrl+N ', 'key'],
    ['new · ', 'text'],
    ['Ctrl+R ', 'key'],
    ['refresh · ', 'text'],
    ['Esc ', 'key'],
    ['close', 'text'],
  ])
  const colour = { label: theme.label, key: theme.accent, text: theme.muted }
  body.push(
    [],
    ...footer.map(parts =>
      cut(
        parts.map(([text, role]) => s(text, { fg: colour[role] })),
        inner,
      ),
    ),
  )
  return box(body, width, theme.border)
}
