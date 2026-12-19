/**
 * What the open prompt's card holds, row by row, before it is drawn (`ui/prompt-card.tsx`) and measured
 * (`cardHeight`). Pure, so the card and the rows the screen leaves for it never disagree.
 *
 * - An approval shows every line of what will run, wrapped to the card (main Ink wraps it rather than clip the
 *   tail, so the whole command can be read before a choice): a page at a time when it is longer, `v` turning
 *   the page and coming back to the top after the last (main's `commandPage`).
 * - A clarify with several questions lists them all, the shown one expanded with its choices, each answered one
 *   with its answer under it (main Ink's batch: Tab walks the list in any order, answers stay readable).
 */

import type { ApprovalDecision, ApprovalPrompt, ClarifyPrompt, Prompt } from '@hermes/wire'
import { sanitize } from '../text/sanitize'
import { wrap } from '../text/wrap'

/** Command lines an approval card shows at once (main's CMD_PREVIEW_LINES; 3 on a short screen, so the choices stay). */
export function detailRows(rows: number): number {
  return rows <= 30 ? 3 : 10
}

/** Invisible characters spelled out, so what will run is what the card shows (`\t`, a zero-width space). */
export function visible(text: string): string {
  return sanitize(text.replace(/\t/g, '→   ')).replace(
    /[​-‏⁠﻿]/g,
    c => `<U+${c.codePointAt(0)?.toString(16).toUpperCase()}>`,
  )
}

export interface Asked {
  /** The selected choice's index. */
  readonly selected: number
  /** For a clarify: which question is shown (0-based). */
  readonly question: number
  /** For a clarify: the answers given so far, by question id ('' = skipped). */
  readonly answers: Readonly<Record<string, string>>
  /** For a question that takes several choices: the ticked ones' indexes, in the order they were ticked. */
  readonly checked: readonly number[]
  /** For an approval: the person chose "tell" and is typing what Hermes should do instead. */
  readonly telling: boolean
  /** For an approval: which page of a long command is shown. */
  readonly page: number
}

/** A prompt nobody has answered any of yet. */
export const UNASKED: Asked = { selected: 0, question: 0, answers: {}, checked: [], telling: false, page: 0 }

export interface CommandPage {
  /** The wrapped lines on this page. */
  readonly lines: readonly string[]
  /** `lines 1–10 of 24 · press v …`, or null when it all fits. */
  readonly pager: string | null
}

/** The page of the approval's detail on screen, wrapped to `width` cells. */
export function commandPage(p: ApprovalPrompt, page: number, rows: number, width: number): CommandPage {
  const all = p.detail.split('\n').flatMap(l => {
    const text = visible(l)
    if (text === '') return ['']
    return wrap([{ text, style: {} }], width, { edgeSpace: false }).map(w =>
      w.spans.map(x => x.text).join(''),
    )
  })
  const size = detailRows(rows)
  const pages = Math.max(1, Math.ceil(all.length / size))
  const start = (page % pages) * size
  const end = Math.min(all.length, start + size)
  const pager =
    pages === 1
      ? null
      : end < all.length
        ? `lines ${start + 1}–${end} of ${all.length} · press v to see the rest before choosing`
        : `lines ${start + 1}–${end} of ${all.length} (end) · press v to go back to the top`
  return { lines: all.slice(start, end), pager }
}

/** The approval's rows: the server's choices, and main Ink's "No, and tell Hermes…" wherever deny is one. */
export function approvalRows(p: ApprovalPrompt): readonly (ApprovalDecision | 'tell')[] {
  return p.choices.includes('deny') ? [...p.choices, 'tell'] : p.choices
}

/** A clarify answer as it reads under its question: a multi-select's JSON array as a list. */
export function answerText(answer: string, multi: boolean): string {
  if (answer === '') return '(skipped)'
  if (!multi) return answer
  try {
    const values: unknown = JSON.parse(answer)
    if (Array.isArray(values) && values.every(v => typeof v === 'string')) return values.join(', ')
  } catch {
    // a typed answer that is not the picker's array reads as typed
  }
  return answer
}

/** Rows a clarify card takes inside its border. */
function clarifyRows(p: ClarifyPrompt, asked: Asked): number {
  const shown = p.questions[asked.question]
  const choices = shown?.choices.length ?? 0
  if (p.questions.length === 1) return 1 + choices
  // every question's row, an answer under each answered one, the shown one's choices
  return p.questions.length + p.questions.filter(q => q.id in asked.answers).length + choices
}

/** Rows the prompt card takes above the composer (drawn by `ui/prompt-card.tsx`); borders included. */
export function cardHeight(p: Prompt, asked: Asked, rows: number, width: number): number {
  switch (p.kind) {
    case 'approval': {
      const page = commandPage(p, asked.page, rows, cardInner(width))
      return 2 + page.lines.length + (page.pager === null ? 0 : 1) + 1 + approvalRows(p).length
    }
    case 'clarify':
      return 2 + clarifyRows(p, asked)
    case 'secret':
      return 3
    default: {
      const _exhaustive: never = p
      return _exhaustive
    }
  }
}

/** The cells inside the card's border and padding, for a card `width` wide. */
export function cardInner(width: number): number {
  return Math.max(10, width - 4)
}
