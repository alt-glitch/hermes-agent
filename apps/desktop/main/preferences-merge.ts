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

type Shape = readonly unknown[] | Readonly<Record<string, unknown>>

/** null for a missing value, undefined for one that is not a JSON list or record. */
function shapeOf(raw: string | null): Shape | null | undefined {
  if (raw === null) return null
  try {
    const value: unknown = JSON.parse(raw)
    return typeof value === 'object' && value !== null ? (value as Shape) : undefined
  } catch {
    return undefined
  }
}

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
  const merged: unknown[] = []
  const seen = new Set<string>()
  const take = (value: unknown, key: string): void => {
    if (seen.has(key)) return
    seen.add(key)
    merged.push(value)
  }
  lead.forEach((value, index) => {
    const key = leadIds[index] ?? ''
    if (!dropped.has(key)) take(value, key)
  })
  rest.forEach((value, index) => {
    const key = restIds[index] ?? ''
    if (!inBase.has(key)) take(value, key)
  })
  return merged
}

function mergeRecords(
  base: Readonly<Record<string, unknown>>,
  theirs: Readonly<Record<string, unknown>>,
  mine: Readonly<Record<string, unknown>>,
): Record<string, unknown> {
  const merged: Record<string, unknown> = { ...theirs }
  for (const field of new Set([...Object.keys(base), ...Object.keys(mine)])) {
    if (id(base[field]) === id(mine[field])) continue
    if (Object.hasOwn(mine, field)) merged[field] = mine[field]
    else delete merged[field]
  }
  return merged
}

export function rebase(base: string | null, theirs: string | null, mine: string | null): string | null {
  if (theirs === base) return mine
  const sides = [shapeOf(base), shapeOf(theirs), shapeOf(mine)]
  const shape = sides.find(side => side !== null)
  if (shape === undefined || shape === null) return mine
  const list = Array.isArray(shape)
  if (sides.some(side => side === undefined || (side !== null && Array.isArray(side) !== list))) return mine
  const [b, t, m] = sides.map(side => side ?? (list ? [] : {})) as Shape[]
  const merged = list
    ? mergeLists(b as unknown[], t as unknown[], m as unknown[])
    : mergeRecords(b as Record<string, unknown>, t as Record<string, unknown>, m as Record<string, unknown>)
  const empty = Array.isArray(merged) ? merged.length === 0 : Object.keys(merged).length === 0
  return mine === null && empty ? null : JSON.stringify(merged)
}
