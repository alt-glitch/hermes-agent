/**
 * Where each node sits. Time is radial: one equal-width ring per populated calendar bucket (days,
 * weeks, months... chosen so about five to twelve rings show), oldest at the core. A node sits inside
 * the band its ring caps, at an angle seeded by its id; d3-force only spreads nodes around their ring
 * (the radial force dominates) and pulls related ones a little closer.
 */

import {
  forceCollide,
  forceLink,
  forceManyBody,
  forceRadial,
  forceSimulation,
  type Simulation,
  type SimulationLinkDatum,
  type SimulationNodeDatum,
} from 'd3-force'

import type { StarGraph, StarNode } from './graph'
import { clamp, hash, nodeRadius, RING_STEPS, radiusForRecency } from './geometry'
import { formatDate } from './labels'
import { byTime, computeRecency, recForRatio } from './time-axis'

/** A node placed on the disk. */
export interface PlacedNode extends StarNode, SimulationNodeDatum {
  /** The ring that caps this node's band. */
  readonly ring: number
  /** When the playback reveals it (0–1). */
  readonly rec: number
  /** Its radius from the core. */
  readonly tr: number
  x: number
  y: number
}

export interface PlacedLink extends SimulationLinkDatum<PlacedNode> {
  source: PlacedNode | string
  target: PlacedNode | string
}

export interface Ring {
  readonly label: string | null
  readonly r: number
  /** The reveal position of this ring's date. */
  readonly ratio: number
}

export interface Layout {
  readonly nodes: readonly PlacedNode[]
  readonly links: readonly PlacedLink[]
  readonly byId: ReadonlyMap<string, PlacedNode>
  readonly rings: readonly Ring[]
  readonly simulation: Simulation<PlacedNode, PlacedLink>
}

const DAY = 86_400
/** About this many nodes ignite together within a band: clustered pops, not a trickle or a flood. */
const CLUSTER_SIZE = 5

// The core and every band keep the five-ring sizes: more data grows the disk outward.
const CORE = radiusForRecency(recForRatio(0))
const BAND = (radiusForRecency(recForRatio(1)) - CORE) / RING_STEPS
const ringRadius = (i: number): number => CORE + i * BAND

/** Inside ring `i`'s band, biased toward its middle, never on the outline. */
const bandRadius = (i: number, id: string): number => {
  const outer = ringRadius(i)
  const inner = i > 0 ? ringRadius(i - 1) : CORE - BAND * 0.5
  return outer - (0.15 + 0.7 * ((hash(id) % 1000) / 1000)) * (outer - inner)
}

interface Unit {
  readonly kind: 'day' | 'month'
  readonly step: number
}

/** Calendar steps, fine to coarse, with in-between rungs so the count can land near its target. */
const UNITS: readonly Unit[] = [
  { kind: 'day', step: 1 },
  { kind: 'day', step: 2 },
  { kind: 'day', step: 7 },
  { kind: 'day', step: 14 },
  { kind: 'month', step: 1 },
  { kind: 'month', step: 2 },
  { kind: 'month', step: 3 },
  { kind: 'month', step: 6 },
  { kind: 'month', step: 12 },
]

/** The start of the bucket `ts` falls in; months align across years (3 months: Jan, Apr, Jul, Oct). */
const bucketStart = (ts: number, { kind, step }: Unit): number => {
  if (kind === 'day') return Math.floor(ts / (step * DAY)) * step * DAY
  const date = new Date(ts * 1000)
  const months = Math.floor((date.getUTCFullYear() * 12 + date.getUTCMonth()) / step) * step
  return Math.floor(Date.UTC(Math.floor(months / 12), months % 12, 1) / 1000)
}

const populated = (stamps: readonly number[], unit: Unit): number[] =>
  [...new Set(stamps.map(ts => bucketStart(ts, unit)))].toSorted((a, b) => a - b)

/** The step whose populated bucket count is nearest a target that grows with the span (5 to 12). */
const chooseUnit = (stamps: readonly number[], spanDays: number): Unit => {
  const target = clamp(Math.round(4 + Math.log2(Math.max(1, spanDays / 60))), 5, 12)
  let best = UNITS[0] as Unit
  let bestScore = Infinity
  for (const unit of UNITS) {
    const count = populated(stamps, unit).length
    if (!count) continue
    const score = Math.abs(count - target) + (count > target ? 0.5 : 0)
    if (score < bestScore) {
      bestScore = score
      best = unit
    }
  }
  return best
}

const bucketLabel = (ts: number, { kind, step }: Unit): string => {
  if (kind === 'day') return formatDate(ts)
  try {
    const date = new Date(ts * 1000)
    return step >= 12
      ? String(date.getUTCFullYear())
      : date.toLocaleDateString(undefined, { month: 'short', timeZone: 'UTC', year: 'numeric' })
  } catch {
    return formatDate(ts)
  }
}

interface Placement {
  readonly rings: readonly Ring[]
  ring(node: StarNode): number
  rec(node: StarNode): number
  radius(node: StarNode): number
}

/** No usable span (undated, or one instant): five even rings over continuous recency. */
const evenPlacement = (
  rec: ReadonlyMap<string, number>,
  minTs: number | null,
  maxTs: number | null,
  timed: boolean,
): Placement => {
  const rings: Ring[] = Array.from({ length: RING_STEPS + 1 }, (_, i) => ({
    label:
      timed && minTs !== null && maxTs !== null
        ? formatDate(Math.round(minTs + (maxTs - minTs) * (i / RING_STEPS)))
        : null,
    r: ringRadius(i),
    ratio: recForRatio(i / RING_STEPS),
  }))
  const cap = (value: number): number => {
    const found = rings.findIndex(r => r.ratio >= value - 1e-3)
    return found === -1 ? rings.length - 1 : found
  }
  const of = (node: StarNode): number => rec.get(node.id) ?? 0
  return { rings, ring: node => cap(of(node)), rec: of, radius: node => radiusForRecency(of(node)) }
}

const timestampOf = (node: StarNode): number => Number(node.timestamp)

const place = (graph: StarGraph): Placement => {
  const { minTs, maxTs, rec, timed } = computeRecency(graph.nodes)
  const stamps = graph.nodes.map(timestampOf).filter(Number.isFinite)
  if (!(timed && minTs !== null && maxTs !== null && maxTs > minTs && stamps.length))
    return evenPlacement(rec, minTs, maxTs, timed)
  const unit = chooseUnit(stamps, (maxTs - minTs) / DAY)
  const starts = populated(stamps, unit)
  if (starts.length < 2) return evenPlacement(rec, minTs, maxTs, timed)
  const index = new Map(starts.map((s, i) => [s, i]))
  // Each ring is one even step of the playback (its radius is by index too); labels keep real dates.
  const last = Math.max(1, starts.length - 1)
  const rings: Ring[] = starts.map((s, i) => ({
    label: bucketLabel(s, unit),
    r: ringRadius(i),
    ratio: recForRatio(i / last),
  }))
  // An undated node in a dated graph falls to the newest ring, so it still shows.
  const ringOf = (node: StarNode): number => {
    const ts = timestampOf(node)
    return Number.isFinite(ts) ? (index.get(bucketStart(ts, unit)) ?? starts.length - 1) : starts.length - 1
  }
  // A busy band ignites across its slice in time order, a few clusters at a time with a little jitter,
  // not all at once at the end.
  const buckets: StarNode[][] = starts.map(() => [])
  for (const node of graph.nodes) buckets[ringOf(node)]?.push(node)
  const igniteAt = new Map<string, number>()
  buckets.forEach((unsorted, i) => {
    const bucket = unsorted.toSorted(byTime)
    const hi = rings[i]?.ratio ?? 1
    const lo = i > 0 ? (rings[i - 1]?.ratio ?? 0) : 0
    const clusters = Math.max(1, Math.round(bucket.length / CLUSTER_SIZE))
    bucket.forEach((node, k) => {
      const c = Math.min(clusters - 1, Math.floor((k / bucket.length) * clusters))
      const jitter = ((hash(node.id) % 100) / 100 - 0.5) * (0.5 / clusters)
      igniteAt.set(node.id, lo + clamp((c + 1) / clusters + jitter, 0.02, 1) * (hi - lo))
    })
  })
  return {
    rings,
    ring: ringOf,
    rec: node => igniteAt.get(node.id) ?? 0,
    radius: node => bandRadius(ringOf(node), node.id),
  }
}

/** Place `graph` on the disk and start the force simulation that settles it; `onTick` repaints. */
export const layOut = (graph: StarGraph, onTick: () => void): Layout => {
  const placement = place(graph)
  const nodes: PlacedNode[] = graph.nodes.map(node => {
    const tr = placement.radius(node)
    const angle = ((hash(node.id) % 3600) / 3600) * Math.PI * 2
    return {
      ...node,
      ring: placement.ring(node),
      rec: placement.rec(node),
      tr,
      vx: 0,
      vy: 0,
      x: Math.cos(angle) * tr,
      y: Math.sin(angle) * tr,
    }
  })
  const byId = new Map(nodes.map(node => [node.id, node]))
  const links: PlacedLink[] = graph.edges
    .filter(edge => byId.has(edge.source) && byId.has(edge.target))
    .map(edge => ({ source: edge.source, target: edge.target }))
  const simulation = forceSimulation(nodes)
    .alphaDecay(0.05)
    .velocityDecay(0.62)
    .force('charge', forceManyBody<PlacedNode>().strength(-12))
    .force(
      'link',
      forceLink<PlacedNode, PlacedLink>(links)
        .id(node => node.id)
        .distance(26)
        .strength(0.06),
    )
    .force(
      'collide',
      forceCollide<PlacedNode>()
        .radius(node => nodeRadius(node) + 2)
        .iterations(2),
    )
    .force('radial', forceRadial<PlacedNode>(node => node.tr, 0, 0).strength(0.92))
    .on('tick', onTick)
  return { nodes, links, byId, rings: placement.rings, simulation }
}
