/**
 * What the Star Map draws: the profile's learning graph as the wire sends it, or one decoded from a
 * share code (which carries no memory text and synthesizes its ids).
 */

import type { LearningEdge, LearningGraph, LearningNode, MemoryCard, MemorySource } from '@hermes/wire'

/** One glyph: a learned skill or a memory entry, in the one shape the map draws and share codes carry. */
export interface StarNode {
  readonly id: string
  readonly label: string
  readonly kind: 'memory' | 'skill'
  readonly memory_source: MemorySource | null
  readonly timestamp: number | null
  readonly category: string
  readonly use_count: number
  readonly state: string
  readonly created_by: string | null
  readonly pinned: boolean
}

/** A decoded map has no cards; a card from an older graph has no fingerprint. */
export type StarCard = Omit<MemoryCard, 'fingerprint'> & { readonly fingerprint?: string }

export interface StarGraph {
  readonly nodes: readonly StarNode[]
  readonly edges: readonly LearningEdge[]
  readonly memory: readonly StarCard[]
}

/** A memory draws as main's memory nodes do: category `memory`, never used, by `memory`. */
const starNode = (node: LearningNode): StarNode =>
  node.kind === 'memory'
    ? {
        id: node.id,
        label: node.label,
        kind: 'memory',
        memory_source: node.source,
        timestamp: node.timestamp,
        category: 'memory',
        use_count: 0,
        state: 'active',
        created_by: 'memory',
        pinned: false,
      }
    : {
        id: node.id,
        label: node.id,
        kind: 'skill',
        memory_source: null,
        timestamp: node.timestamp,
        category: node.category,
        use_count: node.use_count,
        state: node.state,
        created_by: node.created_by,
        pinned: node.pinned,
      }

export const fromWire = (graph: LearningGraph): StarGraph => ({
  nodes: graph.nodes.map(starNode),
  edges: graph.edges,
  memory: graph.memory,
})

/**
 * Each memory card under every id shape a node may carry for it: `memory:<source>:<index>` (a decoded
 * or older graph) and `memory:<source>:<index>:<fingerprint>` (the live graph). Keying only one shape
 * left every tooltip of the other without its text (main c633cd87c5).
 */
export const cardsById = (memory: readonly StarCard[]): ReadonlyMap<string, StarCard> => {
  const byId = new Map<string, StarCard>()
  memory.forEach((card, index) => {
    byId.set(`memory:${card.source}:${index}`, card)
    if (card.fingerprint) byId.set(`memory:${card.source}:${index}:${card.fingerprint}`, card)
  })
  return byId
}

/** Each node's neighbours along the graph's edges. */
export const neighbours = (graph: StarGraph): ReadonlyMap<string, ReadonlySet<string>> => {
  const byId = new Map<string, Set<string>>(graph.nodes.map(node => [node.id, new Set<string>()]))
  for (const edge of graph.edges) {
    byId.get(edge.source)?.add(edge.target)
    byId.get(edge.target)?.add(edge.source)
  }
  return byId
}

/** The graph without one node and its edges (shown at once while its delete is in flight). */
export const withoutNode = <G extends StarGraph>(graph: G, id: string): G => ({
  ...graph,
  nodes: graph.nodes.filter(node => node.id !== id),
  edges: graph.edges.filter(edge => edge.source !== id && edge.target !== id),
})
