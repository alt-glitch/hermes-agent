/**
 * A composer draft as the user sees it: a run of text and chips in screen order. A chip is a
 * pasted block shown collapsed, a slash command or `@` reference picked from a completion list, or
 * an attachment. It is found by its id, never by its label,
 * and its content may arrive after it was placed (a file still being read); either way it
 * keeps its place (T23).
 *
 * Positions count one unit per character and one per chip.
 */

/** `command` (a picked `/name`) and `ref` (a picked `@file:path`) stand in for their `text`. */
export type ChipKind = 'paste' | 'command' | 'ref' | 'file' | 'image' | 'url'

/** Chips that are words of the prompt: sent as their text, in their place. */
const INLINE: ReadonlySet<ChipKind> = new Set(['paste', 'command', 'ref'])

export const isInlineChip = (chip: Chip): boolean => INLINE.has(chip.kind)

export interface Chip {
  readonly id: string
  readonly kind: ChipKind
  readonly label: string
  /** The text an inline chip stands for; null for attachments and for a paste still landing. */
  readonly text: string | null
  readonly status: 'reading' | 'ready' | 'failed'
  /** Where a ready attachment can be read from (an upload handle or URL). */
  readonly href: string | null
}

export type Segment =
  | { readonly kind: 'text'; readonly text: string }
  | { readonly kind: 'chip'; readonly chip: Chip }

export interface Draft {
  readonly segments: readonly Segment[]
}

export const emptyDraft: Draft = { segments: [] }

const unitLength = (segment: Segment): number => (segment.kind === 'text' ? segment.text.length : 1)

export const draftLength = (draft: Draft): number => draft.segments.reduce((n, s) => n + unitLength(s), 0)

/** Adjacent text runs merge and empty ones drop, so equal drafts have equal segments. */
const normalize = (segments: readonly Segment[]): Segment[] => {
  const out: Segment[] = []
  for (const segment of segments) {
    if (segment.kind === 'text' && segment.text.length === 0) continue
    const last = out.at(-1)
    if (segment.kind === 'text' && last?.kind === 'text')
      out[out.length - 1] = { kind: 'text', text: last.text + segment.text }
    else out.push(segment)
  }
  return out
}

/** Split the draft at a unit position into what comes before and after. */
const splitAt = (draft: Draft, position: number): [Segment[], Segment[]] => {
  const at = Math.max(0, Math.min(position, draftLength(draft)))
  const before: Segment[] = []
  const after: Segment[] = []
  let walked = 0
  for (const segment of draft.segments) {
    const length = unitLength(segment)
    if (walked + length <= at) before.push(segment)
    else if (walked >= at) after.push(segment)
    else if (segment.kind === 'text') {
      before.push({ kind: 'text', text: segment.text.slice(0, at - walked) })
      after.push({ kind: 'text', text: segment.text.slice(at - walked) })
    }
    walked += length
  }
  return [before, after]
}

export const insertText = (draft: Draft, position: number, text: string): Draft => {
  const [before, after] = splitAt(draft, position)
  return { segments: normalize([...before, { kind: 'text', text }, ...after]) }
}

export const insertChip = (draft: Draft, position: number, chip: Chip): Draft => {
  if (findChip(draft, chip.id) !== null) return draft
  const [before, after] = splitAt(draft, position)
  return { segments: normalize([...before, { kind: 'chip', chip }, ...after]) }
}

/** Remove units in [from, to). */
export const deleteRange = (draft: Draft, from: number, to: number): Draft => {
  if (to <= from) return draft
  const [before] = splitAt(draft, from)
  const [, after] = splitAt(draft, to)
  return { segments: normalize([...before, ...after]) }
}

export const findChip = (draft: Draft, id: string): Chip | null => {
  for (const segment of draft.segments)
    if (segment.kind === 'chip' && segment.chip.id === id) return segment.chip
  return null
}

const mapChip = (draft: Draft, id: string, edit: (chip: Chip) => Segment): Draft => ({
  segments: normalize(
    draft.segments.map(segment =>
      segment.kind === 'chip' && segment.chip.id === id ? edit(segment.chip) : segment,
    ),
  ),
})

/** A chip's content landed (a paste's text, an upload's handle). It stays where it was put. */
export const resolveChip = (draft: Draft, id: string, content: { text?: string; href?: string }): Draft =>
  mapChip(draft, id, chip => ({
    kind: 'chip',
    chip: { ...chip, status: 'ready', text: content.text ?? chip.text, href: content.href ?? chip.href },
  }))

export const failChip = (draft: Draft, id: string): Draft =>
  mapChip(draft, id, chip => ({ kind: 'chip', chip: { ...chip, status: 'failed' } }))

/** Show a collapsed paste as plain text in its place. */
export const expandChip = (draft: Draft, id: string): Draft =>
  mapChip(draft, id, chip =>
    chip.kind === 'paste' && chip.text !== null ? { kind: 'text', text: chip.text } : { kind: 'chip', chip },
  )

/** True while some chip's content has not landed: sending now would lose it. */
export const isLanding = (draft: Draft): boolean =>
  draft.segments.some(s => s.kind === 'chip' && s.chip.status === 'reading')

export interface Outgoing {
  /** The prompt text: on-screen text with every inline chip expanded in place. */
  readonly text: string
  /** Attachments in on-screen order. */
  readonly attachments: readonly Chip[]
}

export const outgoing = (draft: Draft): Outgoing => {
  let text = ''
  const attachments: Chip[] = []
  for (const segment of draft.segments) {
    if (segment.kind === 'text') text += segment.text
    else if (isInlineChip(segment.chip)) text += segment.chip.text ?? ''
    else if (segment.chip.status === 'ready') attachments.push(segment.chip)
  }
  return { text, attachments }
}

export const isEmptyDraft = (draft: Draft): boolean => draft.segments.length === 0
