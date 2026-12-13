/**
 * Time on the Star Map. A node's recency (0 oldest, 1 newest) is where it sits on the disk and when the
 * playback reveals it; the timeline above the map is a histogram of the same recency.
 */

import type { StarGraph, StarNode } from './graph'
import { clamp } from './geometry'

/** The playback opens on a beat of emptiness: the oldest node sits this far out, not at 0. */
export const LEAD_IN = 0.06
export const recForRatio = (ratio: number): number => LEAD_IN + (1 - LEAD_IN) * clamp(ratio, 0, 1)

export interface Recency {
  readonly minTs: number | null
  readonly maxTs: number | null
  /** Node id → recency, linear in time when the graph spans real time, else by order. */
  readonly rec: ReadonlyMap<string, number>
  readonly timed: boolean
}

const stamp = (node: StarNode): number | null =>
  typeof node.timestamp === 'number' && Number.isFinite(node.timestamp) ? node.timestamp : null

/** Undated nodes go last; ties break by id, so an undated graph still builds up in a stable order. */
export const byTime = (a: StarNode, b: StarNode): number => {
  const at = stamp(a) ?? Infinity
  const bt = stamp(b) ?? Infinity
  return at === bt ? a.id.localeCompare(b.id) : at - bt
}

export const computeRecency = (nodes: readonly StarNode[]): Recency => {
  const known = nodes.map(stamp).filter((v): v is number => v !== null)
  const minTs = known.length ? Math.min(...known) : null
  const maxTs = known.length ? Math.max(...known) : null
  const timed = minTs !== null && maxTs !== null && maxTs > minTs
  const ordered = nodes.toSorted(byTime)
  const ordinal = new Map(ordered.map((n, i) => [n.id, ordered.length > 1 ? i / (ordered.length - 1) : 0]))
  const rec = new Map<string, number>()
  for (const node of nodes) {
    const ts = stamp(node)
    const ratio =
      timed && ts !== null && minTs !== null && maxTs !== null
        ? (ts - minTs) / (maxTs - minTs)
        : (ordinal.get(node.id) ?? 0)
    rec.set(node.id, recForRatio(ratio))
  }
  return { minTs, maxTs, rec, timed }
}

export interface TimeBucket {
  readonly memory: number
  readonly skill: number
  readonly total: number
}

export interface TimeAxis {
  readonly buckets: readonly TimeBucket[]
  readonly maxTotal: number
  readonly minTs: number | null
  readonly maxTs: number | null
  /** The node count, the denominator of the "n / total" label of an undated graph. */
  readonly size: number
  readonly timed: boolean
}

/** Nodes counted into `count` equal recency buckets, skills and memories apart. */
export const buildTimeAxis = (graph: StarGraph, count = 48): TimeAxis => {
  const { minTs, maxTs, rec, timed } = computeRecency(graph.nodes)
  const n = Math.max(1, count)
  const tallies = Array.from({ length: n }, () => ({ memory: 0, skill: 0, total: 0 }))
  for (const node of graph.nodes) {
    const bucket = tallies[clamp(Math.floor((rec.get(node.id) ?? 0) * n), 0, n - 1)]
    if (bucket === undefined) continue
    bucket.total += 1
    if (node.kind === 'memory') bucket.memory += 1
    else bucket.skill += 1
  }
  return {
    buckets: tallies,
    maxTotal: tallies.reduce((most, b) => Math.max(most, b.total), 0),
    minTs,
    maxTs,
    size: graph.nodes.length,
    timed,
  }
}

/** The wall-clock date at a reveal position, or null for an undated graph. */
export const dateAtReveal = (axis: TimeAxis, reveal: number): number | null =>
  axis.timed && axis.minTs !== null && axis.maxTs !== null
    ? Math.round(axis.minTs + clamp(reveal, 0, 1) * (axis.maxTs - axis.minTs))
    : null
