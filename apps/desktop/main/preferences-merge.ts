/**
 * A preference write rebased onto what another writer stored meanwhile, so two windows (or the
 * desktop and the web app) editing different parts of one JSON value both keep their edit, as
 * `main` does (1ebd4e0f39: a stale write clobbered `renameSplash: 'seen'` in the guidance record).
 *
 * `base` is what the writer last saw, `theirs` what is stored now, `mine` what the writer wants.
 * - A list (items compared as JSON) keeps every item either side added and drops every base item
 *   either side removed; order follows the side that reordered, else `mine`.
 * - A record keeps `theirs` and applies the fields `mine` changed from `base` (adding, replacing
 *   or deleting each).
 * - Anything else (a scalar, unparsable JSON, a list against a record) is the user's choice:
 *   `mine` wins. A missing value counts as an empty list or record.
 */

import { s } from '@hermes/desktop-ipc'
import type { JsonRecord } from '@hermes/desktop-ipc'

type Shape =
  | { readonly kind: 'list'; readonly items: readonly unknown[] }
  | { readonly kind: 'record'; readonly fields: JsonRecord }

/** null for a missing value, undefined for one that is not a JSON list or record. */
function shapeOf(raw: string | null): Shape | null | undefined {
  if (raw === null) return null
  const parsed = s.parseJsonText(s.unknown, raw)
  if (!parsed.ok) return undefined
  const value = parsed.value
  if (Array.isArray(value)) return { kind: 'list', items: value }
  if (s.isRecord(value)) return { kind: 'record', fields: value }
  return undefined
}

const itemsOf = (shape: Shape | null): readonly unknown[] => (shape?.kind === 'list' ? shape.items : [])
const fieldsOf = (shape: Shape | null): JsonRecord => (shape?.kind === 'record' ? shape.fields : {})

const id = (value: unknown): string => JSON.stringify(value)

/** True when the items `side` kept from `base` are no longer in `base`'s order. */
function reordered(base: readonly string[], side: readonly string[]): boolean {
  const sideSet = new Set(side)
  const baseSet = new Set(base)
  const keptInSide = side.filter(item => baseSet.has(item))
  const keptInBase = base.filter(item => sideSet.has(item))
  return keptInSide.some((item, index) => item !== keptInBase[index])
}

function mergeLists(
  base: readonly unknown[],
  theirs: readonly unknown[],
  mine: readonly unknown[],
): unknown[] {
  const [b, t, m] = [base.map(id), theirs.map(id), mine.map(id)]
  const [inTheirs, inMine, inBase] = [new Set(t), new Set(m), new Set(b)]
  const dropped = new Set(b.filter(item => !inTheirs.has(item) || !inMine.has(item)))
  const theirsLead = reordered(b, t) && !reordered(b, m)
  const [lead, leadIds, rest, restIds] = theirsLead ? [theirs, t, mine, m] : [mine, m, theirs, t]
  // As main's rebaseList: a list that repeats an item keeps the repeats; the other side's
  // additions join once, after the leading side's items.
  const merged: unknown[] = []
  const led = new Set<string>()
  lead.forEach((value, index) => {
    const key = leadIds[index] ?? ''
    if (dropped.has(key)) return
    merged.push(value)
    led.add(key)
  })
  rest.forEach((value, index) => {
    const key = restIds[index] ?? ''
    if (!led.has(key) && !inBase.has(key)) merged.push(value)
  })
  return merged
}

function mergeRecords(base: JsonRecord, theirs: JsonRecord, mine: JsonRecord): JsonRecord {
  const merged = new Map(Object.entries(theirs))
  for (const field of new Set([...Object.keys(base), ...Object.keys(mine)])) {
    if (id(base[field]) === id(mine[field])) continue
    if (Object.hasOwn(mine, field)) merged.set(field, mine[field])
    else merged.delete(field)
  }
  return Object.fromEntries(merged)
}

export function rebase(base: string | null, theirs: string | null, mine: string | null): string | null {
  if (theirs === base) return mine
  const [b, t, m] = [shapeOf(base), shapeOf(theirs), shapeOf(mine)]
  if (b === undefined || t === undefined || m === undefined) return mine
  const present = [b, t, m].filter(side => side !== null)
  const kind = present[0]?.kind
  if (kind === undefined || present.some(side => side.kind !== kind)) return mine
  const merged =
    kind === 'list'
      ? mergeLists(itemsOf(b), itemsOf(t), itemsOf(m))
      : mergeRecords(fieldsOf(b), fieldsOf(t), fieldsOf(m))
  const empty = Array.isArray(merged) ? merged.length === 0 : Object.keys(merged).length === 0
  return mine === null && empty ? null : JSON.stringify(merged)
}
