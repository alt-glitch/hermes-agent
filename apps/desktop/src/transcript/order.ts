/**
 * Where stored messages sit. Each run is a gapless stretch of the server's stored order, and the
 * runs are oldest first. The wire gives three kinds of stretch:
 * - the live stream: each message it stores comes right after the newest one before it;
 * - a `reset`: its `last_message` is the newest stored message, so every run held is older;
 * - a page: oldest first and gapless, ending right before its `before` cursor (or at the newest
 *   message when it had none).
 * Two stretches that share a message are one stretch, so merging is a union along the overlap,
 * and a stretch that shares nothing is not placed at all: no guess, no "assume it is older" (T4).
 */

import type { MessageId, RequestId } from '@hermes/wire'

import type { PageRequest, Run } from './types'

/** A user message's id is the request id its send carried (the wire's identity rule). */
export const messageOf = (request: RequestId): MessageId => request as string as MessageId
export const requestOf = (message: MessageId): RequestId => message as string as RequestId

export const isPlaced = (runs: readonly Run[], id: MessageId): boolean =>
  runs.some(run => run.ids.includes(id))

export const placedIds = (runs: readonly Run[]): ReadonlySet<MessageId> =>
  new Set(runs.flatMap(run => run.ids))

/** The union of two overlapping stretches; null when they disagree (then nothing is merged). */
const union = (a: Run, b: Run): Run | null => {
  const head = b.ids[0]
  if (head === undefined) return a
  const at = a.ids.indexOf(head)
  if (at < 0) {
    const first = a.ids[0]
    return first !== undefined && b.ids.includes(first) ? union(b, a) : null
  }
  const overlap = Math.min(a.ids.length - at, b.ids.length)
  for (let k = 0; k < overlap; k++) if (a.ids[at + k] !== b.ids[k]) return null
  const added = b.ids.slice(overlap)
  const held = new Set(a.ids)
  if (added.some(id => held.has(id))) return null
  return { ids: [...a.ids, ...added], start: a.start || (at === 0 && b.start) }
}

/** Merge a stretch into the runs it overlaps; null when it overlaps none. */
export const mergeStretch = (runs: readonly Run[], stretch: Run): readonly Run[] | null => {
  const ids = new Set(stretch.ids)
  const hits = runs.flatMap((run, index) => (run.ids.some(id => ids.has(id)) ? [index] : []))
  const first = hits[0]
  const last = hits.at(-1)
  if (first === undefined || last === undefined) return null
  if (last - first + 1 !== hits.length) return runs
  let merged: Run | null = stretch
  for (let index = first; index <= last && merged !== null; index++) {
    const run = runs[index]
    if (run !== undefined) merged = union(run, merged)
  }
  if (merged === null) return runs
  return [...runs.slice(0, first), merged, ...runs.slice(last + 1)]
}

/** The live stream stored `id`: it follows the newest message held. */
export const placeNewest = (runs: readonly Run[], id: MessageId): readonly Run[] => {
  if (isPlaced(runs, id)) return runs
  const last = runs.at(-1)
  if (last === undefined) return [{ ids: [id], start: false }]
  return [...runs.slice(0, -1), { ids: [...last.ids, id], start: last.start }]
}

/**
 * A `reset` named the newest stored message. Held runs are older; if it is not among them, the
 * messages between are unknown, which leaves a gap. Null: the session has stored nothing.
 */
export const placeReset = (runs: readonly Run[], last: MessageId | null): readonly Run[] => {
  if (last === null) return runs.length === 0 ? [{ ids: [], start: true }] : runs
  if (isPlaced(runs, last)) return runs
  return [...runs.filter(run => run.ids.length > 0), { ids: [last], start: false }]
}

const successor = (runs: readonly Run[], r: number, i: number): MessageId | null =>
  runs[r]?.ids[i + 1] ?? runs[r + 1]?.ids[0] ?? null

/**
 * The page to read next, newest need first: a placed message whose content is unknown (a reset's
 * `last_message`), then the gap before each run, then history before the first run.
 */
export const nextPage = (runs: readonly Run[], known: (id: MessageId) => boolean): PageRequest | null => {
  if (runs.length === 0) return { before: null }
  for (let r = runs.length - 1; r >= 0; r--) {
    const run = runs[r]
    if (run === undefined) continue
    for (let i = run.ids.length - 1; i >= 0; i--) {
      const id = run.ids[i]
      if (id !== undefined && !known(id)) return { before: successor(runs, r, i) }
    }
    const first = run.ids[0]
    if (first !== undefined && (r > 0 || !run.start)) return { before: first }
  }
  return null
}
