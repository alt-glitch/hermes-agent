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

import { isId, type MessageId, type RequestId } from '@hermes/wire'

import type { PageRequest, Run } from './types'

/** A user message's id is the request id its send carried (the wire's identity rule). */
export const messageOf = (request: RequestId): MessageId => {
  if (isId('MessageId', request)) return request
  throw new TypeError(`not a message id: ${JSON.stringify(request)}`)
}
export const requestOf = (message: MessageId): RequestId => {
  if (isId('RequestId', message)) return message
  throw new TypeError(`not a request id: ${JSON.stringify(message)}`)
}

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
  return {
    ids: [...a.ids, ...added],
    start: a.start || (at === 0 && b.start),
    // A page that only re-reads the head says nothing about a possible rewind
    // of the tail. Only a stretch reaching the end can confirm that end.
    seen: at + b.ids.length < a.ids.length ? a.seen : Math.max(a.seen, b.seen),
  }
}

/**
 * `run` joined with a stretch read from a page. A run's end came from the live stream or a reset
 * (the newest stored message then); what a page read before that learned past it may have been
 * taken back since (a reset can skip the rewind), so it is not added. Older history is safe.
 */
const join = (run: Run, stretch: Run): Run | null => {
  const merged = union(run, stretch)
  const end = run.ids.at(-1)
  if (merged === null || run.seen <= stretch.seen || end === undefined) return merged
  return { ...merged, ids: merged.ids.slice(0, merged.ids.indexOf(end) + 1) }
}

/**
 * `fresh` was read after `stale` was last learned and disagrees with it: a rewind this client did
 * not see (a reset skipped its frame) took `stale`'s end back. A rewind only ever removes the end
 * of the stored order, so what both hold before the first disagreement stands and `fresh` decides
 * the rest.
 */
const supersede = (stale: Run, fresh: Run): Run => {
  const shared = fresh.ids.find(id => stale.ids.includes(id))
  const anchor = shared === undefined ? -1 : fresh.ids.indexOf(shared)
  const at = shared === undefined ? -1 : stale.ids.indexOf(shared)
  const kept = new Set(fresh.ids)
  const head = anchor === 0 && at > 0 ? stale.ids.slice(0, at).filter(id => !kept.has(id)) : []
  return {
    ids: [...head, ...fresh.ids],
    start: head.length > 0 ? stale.start : fresh.start || (anchor === 0 && at === 0 && stale.start),
    seen: fresh.seen,
  }
}

/**
 * Merge a stretch into the runs it overlaps; null when it overlaps none. A stretch that disagrees
 * with a run is dropped, unless it was read after the run was learned: then it replaces the run's
 * end, and runs after it learned no later than the stale one go with it (they followed the end that
 * was taken back).
 */
export const mergeStretch = (runs: readonly Run[], stretch: Run): readonly Run[] | null => {
  const ids = new Set(stretch.ids)
  const hits = runs.flatMap((run, index) => (run.ids.some(id => ids.has(id)) ? [index] : []))
  const first = hits[0]
  const last = hits.at(-1)
  if (first === undefined || last === undefined) return null
  // A gapless stretch spans the runs it touches; one between them that it does not hold was learned
  // before a rewind the stretch has seen, or the stretch is the stale one.
  const between = runs.slice(first, last + 1).filter((_, k) => !hits.includes(first + k))
  if (between.some(run => run.seen >= stretch.seen)) return runs
  let merged: Run = stretch
  let stale: number | null = null
  for (const index of hits) {
    const run = runs[index]
    if (run === undefined) continue
    const joined = join(run, merged)
    if (joined !== null) merged = joined
    else if (stretch.seen > run.seen) {
      merged = supersede(run, merged)
      stale = Math.max(stale ?? 0, run.seen)
    } else return runs
  }
  // A run that begins the session has nothing before it: runs held there were learned before a
  // rewind this stretch has seen (or the stretch is the stale one).
  const before = runs.slice(0, first)
  if (merged.start && before.length > 0) {
    if (before.some(run => run.seen >= stretch.seen)) return runs
    before.length = 0
  }
  const after = runs.slice(last + 1)
  // A page that contradicts older history but misses the current tip may have
  // raced ahead of the rewind event. Do not splice its replacement into the
  // middle of the turn the stream still holds.
  if (stale !== null && after.some(run => run.seen >= stretch.seen)) return runs
  return [...before, merged, ...(stale === null ? after : after.filter(run => run.seen > stale))]
}

/** The live stream stored `id`: it follows the newest message held. */
export const placeNewest = (runs: readonly Run[], id: MessageId, seen: number): readonly Run[] => {
  if (isPlaced(runs, id)) return runs
  const last = runs.at(-1)
  if (last === undefined) return [{ ids: [id], start: false, seen }]
  return [...runs.slice(0, -1), { ids: [...last.ids, id], start: last.start, seen }]
}

/**
 * A `reset` named the newest stored message. Held runs are older; if it is not among them, the
 * messages between are unknown, which leaves a gap. If it is among them, anything held after it is
 * newer than the newest stored message: a rewind took it back (`removed`). Null: the session has
 * stored nothing, so nothing held is stored any more.
 */
export const placeReset = (
  runs: readonly Run[],
  last: MessageId | null,
  seen: number,
): { readonly runs: readonly Run[]; readonly removed: readonly MessageId[] } => {
  if (last === null) return { runs: [{ ids: [], start: true, seen }], removed: runs.flatMap(run => run.ids) }
  const r = runs.findIndex(run => run.ids.includes(last))
  if (r < 0)
    return {
      runs: [...runs.filter(run => run.ids.length > 0), { ids: [last], start: false, seen }],
      removed: [],
    }
  const run = runs[r]
  if (run === undefined) return { runs, removed: [] }
  const cut = run.ids.indexOf(last) + 1
  const removed = [...run.ids.slice(cut), ...runs.slice(r + 1).flatMap(later => later.ids)]
  if (removed.length === 0 && run.seen === seen) return { runs, removed }
  return { runs: [...runs.slice(0, r), { ids: run.ids.slice(0, cut), start: run.start, seen }], removed }
}

/** `runs` without `gone`; a run left empty goes, unless it is the start of the session. */
export const withoutIds = (runs: readonly Run[], gone: ReadonlySet<MessageId>): readonly Run[] => {
  if (!runs.some(run => run.ids.some(id => gone.has(id)))) return runs
  const kept = runs.map(run => ({ ...run, ids: run.ids.filter(id => !gone.has(id)) }))
  return kept.filter((run, index) => run.ids.length > 0 || (index === 0 && run.start))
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
