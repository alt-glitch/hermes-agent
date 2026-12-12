/**
 * Which completion list the caret is in, read from the draft alone.
 *
 * - `/` opens the command list only as the draft's first character, while the command word is
 *   being typed. Desktop can also complete the installed themes after /skin.
 * - `@` opens the reference list at the start of a word: at the start of a text run (after a chip
 *   or at the start) or after whitespace, with no whitespace between it and the caret. `@file:` and
 *   `@folder:` scope the list to that kind; what follows is the path typed so far.
 *
 * Positions are draft units (one per character, one per chip, `draft.ts`). `from` is where the
 * token starts, `to` the caret: picking a row replaces exactly that range.
 */

import type { Draft } from './draft'

export type RefScope = 'file' | 'folder'

export type Trigger =
  | { readonly kind: 'slash'; readonly query: string; readonly from: number; readonly to: number }
  | {
      readonly kind: 'at'
      readonly scope: RefScope | null
      /** After `@` (and after `@file:`/`@folder:` when scoped). */
      readonly query: string
      readonly from: number
      readonly to: number
    }

/** The text of the run the caret is in, up to the caret, and the unit where that run starts. */
const runBefore = (draft: Draft, caret: number): { readonly text: string; readonly start: number } => {
  let at = 0
  for (const segment of draft.segments) {
    const length = segment.kind === 'text' ? segment.text.length : 1
    if (segment.kind === 'text' && caret > at && caret <= at + length)
      return { text: segment.text.slice(0, caret - at), start: at }
    at += length
  }
  return { text: '', start: caret }
}

const SCOPED = /^(file|folder)(?::(.*))?$/s

export const findTrigger = (draft: Draft, caret: number): Trigger | null => {
  const { text, start } = runBefore(draft, caret)
  if (start === 0 && (/^\/[^\s/]*$/.test(text) || /^\/skin [^\s/]*$/i.test(text)))
    return { kind: 'slash', query: text.slice(1), from: 0, to: caret }
  const open = /(?<!\S)@(?:(file|folder):)?(`[^`\n]*|"(?:(?:\\.)|[^"\\\n])*|'[^'\n]*)$/.exec(text)
  if (open?.[2]) {
    const scope = open[1] === 'folder' || open[1] === 'file' ? open[1] : null
    const query = open[2].slice(1)
    return { kind: 'at', scope, query, from: start + open.index, to: caret }
  }
  const at = text.lastIndexOf('@')
  if (at < 0) return null
  const before = at === 0 ? '' : text.charAt(at - 1)
  const token = text.slice(at + 1)
  if ((before !== '' && !/\s/.test(before)) || /\s/.test(token)) return null
  const scoped = SCOPED.exec(token)
  const scope = scoped?.[1] === 'file' || scoped?.[1] === 'folder' ? scoped[1] : null
  const query = scoped ? (scoped[2] ?? '') : token
  if (/^[`"']/.test(query)) return null
  return { kind: 'at', scope, query, from: start + at, to: caret }
}

export const sameTrigger = (a: Trigger | null, b: Trigger | null): boolean => {
  if (a === null || b === null) return a === b
  if (a.kind !== b.kind || a.query !== b.query || a.from !== b.from || a.to !== b.to) return false
  return a.kind !== 'at' || b.kind !== 'at' || a.scope === b.scope
}
