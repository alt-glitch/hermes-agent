/**
 * A Star Map as a short code to paste: `HML` followed by base64url of one version byte, a 16-bit
 * checksum and the DEFLATE-compressed body. The body is what the map draws, packed as bits (low bit
 * first): each node's kind, label and category (interned), use count, state, memory source, author, pin
 * and its time as a 12-bit position between the oldest and newest stamp; then the edges as node
 * indices. Memory text is not in it. The format is main's, so codes travel between the two apps.
 */

import { deflateSync, inflateSync } from 'fflate'

import type { StarCard, StarGraph, StarNode } from './graph'

const PREFIX = 'HML'
const VERSION = 3
const HEAD_BYTES = 3
/** A runaway memory title cannot bloat the code. */
const MAX_LABEL = 64
const TIME_BITS = 12
const TIME_MAX = (1 << TIME_BITS) - 1

const KINDS = ['skill', 'memory'] as const
const STATES = ['active', 'archived', 'disabled', 'draft'] as const
const SOURCES = ['none', 'memory', 'profile'] as const
/** `learn` took the free slot (main d735097376): a /learn skill keeps its author through a code. */
const AUTHORS = ['none', 'agent', 'user', 'learn'] as const

export class ShareCodeError extends Error {}

/** A decoded map: no memory text, ids synthesized (`s<i>`, `memory:<source>:<i>`). */
export interface DecodedMap extends StarGraph {
  readonly memory: readonly StarCard[]
}

class Bits {
  readonly #bits: number[] = []

  bit(value: boolean | number): void {
    this.#bits.push(value ? 1 : 0)
  }

  uint(value: number, width: number): void {
    let v = value >>> 0
    for (let i = 0; i < width; i += 1) {
      this.#bits.push(v & 1)
      v >>>= 1
    }
  }

  /** Seven payload bits per group, after a bit saying whether another group follows. */
  varint(value: number): void {
    let v = Math.max(0, Math.floor(value))
    do {
      const group = v & 0x7f
      v = Math.floor(v / 128)
      this.bit(v > 0)
      this.uint(group, 7)
    } while (v > 0)
  }

  text(value: string): void {
    const bytes = new TextEncoder().encode(value)
    this.varint(bytes.length)
    for (const byte of bytes) this.uint(byte, 8)
  }

  bytes(): Uint8Array {
    const out = new Uint8Array(Math.ceil(this.#bits.length / 8))
    this.#bits.forEach((bit, i) => {
      if (bit) out[i >> 3] = (out[i >> 3] ?? 0) | (1 << (i & 7))
    })
    return out
  }
}

class Reader {
  #at = 0
  readonly #buffer: Uint8Array

  constructor(buffer: Uint8Array) {
    this.#buffer = buffer
  }

  bit(): number {
    if (this.#at >= this.#buffer.length * 8) throw new RangeError('loadout truncated')
    const i = this.#at++
    return ((this.#buffer[i >> 3] ?? 0) >> (i & 7)) & 1
  }

  uint(width: number): number {
    let v = 0
    for (let i = 0; i < width; i += 1) v |= this.bit() << i
    return v >>> 0
  }

  varint(): number {
    let value = 0
    for (let shift = 0; ; shift += 7) {
      const more = this.bit()
      value += this.uint(7) * 2 ** shift
      if (!more) return value
    }
  }

  text(): string {
    const bytes = new Uint8Array(this.varint())
    for (let i = 0; i < bytes.length; i += 1) bytes[i] = this.uint(8)
    return new TextDecoder().decode(bytes)
  }
}

/** An unknown value takes the table's first slot rather than failing. */
const slot = (table: readonly string[], value: string): number => Math.max(0, table.indexOf(value))
/** Bits to name one of `n` items by position. */
const indexBits = (n: number): number => (n <= 1 ? 1 : Math.ceil(Math.log2(n)))
const trim = (label: string): string => (label.length > MAX_LABEL ? label.slice(0, MAX_LABEL) : label)
const seconds = (value: number | null): number | null =>
  typeof value === 'number' && Number.isFinite(value) ? Math.max(0, Math.round(value)) : null

/** FNV-1a over the body, low 16 bits: catches a mangled paste, not an attacker. */
const checksum = (bytes: Uint8Array): number => {
  let h = 0x811c9dc5
  for (const byte of bytes) {
    h ^= byte
    h = Math.imul(h, 0x01000193)
  }
  return (h >>> 0) & 0xffff
}

const base64url = (bytes: Uint8Array): string => {
  let binary = ''
  for (const byte of bytes) binary += String.fromCharCode(byte)
  return btoa(binary).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '')
}

const fromBase64url = (text: string): Uint8Array => {
  const b64 = text.replace(/-/g, '+').replace(/_/g, '/')
  const binary = atob(b64 + '='.repeat((4 - (b64.length % 4)) % 4))
  return Uint8Array.from(binary, c => c.charCodeAt(0))
}

const writeGraph = (out: Bits, graph: StarGraph): void => {
  const words: string[] = []
  const wordIds = new Map<string, number>()
  const word = (text: string): number => {
    const known = wordIds.get(text)
    if (known !== undefined) return known
    wordIds.set(text, words.length)
    words.push(text)
    return words.length - 1
  }
  for (const node of graph.nodes) {
    word(trim(node.label || ''))
    word(node.category || '')
  }
  const stamps = graph.nodes.map(n => seconds(n.timestamp)).filter((v): v is number => v !== null)
  const minTs = stamps.length ? Math.min(...stamps) : 0
  const maxTs = stamps.length ? Math.max(...stamps) : 0
  const span = maxTs - minTs
  out.varint(minTs)
  out.varint(maxTs)
  out.varint(words.length)
  for (const text of words) out.text(text)
  out.varint(graph.nodes.length)
  for (const node of graph.nodes) {
    out.uint(slot(KINDS, node.kind), 1)
    out.varint(word(trim(node.label || '')))
    out.varint(word(node.category || ''))
    out.varint(Math.max(0, node.use_count | 0))
    out.uint(slot(STATES, node.state), 2)
    out.uint(slot(SOURCES, node.memory_source ?? 'none'), 2)
    out.uint(slot(AUTHORS, node.created_by ?? 'none'), 2)
    out.bit(node.pinned)
    const ts = seconds(node.timestamp)
    out.bit(ts !== null)
    if (ts !== null) out.uint(span > 0 ? Math.round(((ts - minTs) / span) * TIME_MAX) : 0, TIME_BITS)
  }
  const position = new Map(graph.nodes.map((node, i) => [node.id, i]))
  const edges = graph.edges.filter(edge => position.has(edge.source) && position.has(edge.target))
  const width = indexBits(graph.nodes.length)
  out.varint(edges.length)
  for (const edge of edges) {
    out.uint(position.get(edge.source) ?? 0, width)
    out.uint(position.get(edge.target) ?? 0, width)
  }
}

const readGraph = (input: Reader): DecodedMap => {
  const minTs = input.varint()
  const span = input.varint() - minTs
  const words = Array.from({ length: input.varint() }, () => input.text())
  const nodes: StarNode[] = Array.from({ length: input.varint() }, (_, i) => {
    const kind = KINDS[input.uint(1)] ?? 'skill'
    const label = words[input.varint()] ?? ''
    const category = words[input.varint()] ?? ''
    const useCount = input.varint()
    const state = STATES[input.uint(2)] ?? 'active'
    const source = SOURCES[input.uint(2)] ?? 'none'
    const author = AUTHORS[input.uint(2)] ?? 'none'
    const pinned = input.bit() === 1
    // The 12 time bits are written whenever a stamp is, even with no span. Main's reader skips them then,
    // so a map whose stamps are all equal misreads every field after its first node; reading them always
    // decodes main's codes right and changes no code.
    const position = input.bit() === 1 ? input.uint(TIME_BITS) : null
    const timestamp =
      position === null ? null : minTs + (span > 0 ? Math.round((position / TIME_MAX) * span) : 0)
    const memorySource = source === 'profile' ? 'profile' : 'memory'
    return {
      id: kind === 'memory' ? `memory:${memorySource}:${i}` : `s${i}`,
      label,
      kind,
      memory_source: kind === 'memory' ? memorySource : null,
      timestamp,
      category,
      use_count: useCount,
      state,
      created_by: author === 'none' ? null : author,
      pinned,
    }
  })
  const width = indexBits(nodes.length)
  const edges = Array.from(
    { length: input.varint() },
    () => [nodes[input.uint(width)], nodes[input.uint(width)]] as const,
  )
    .filter((pair): pair is readonly [StarNode, StarNode] => pair[0] !== undefined && pair[1] !== undefined)
    .map(([s, t]) => ({ source: s.id, target: t.id }))
  return { nodes, edges, memory: [] }
}

export const encodeShareCode = (graph: StarGraph): string => {
  const body = new Bits()
  writeGraph(body, graph)
  const payload = deflateSync(body.bytes(), { level: 9 })
  const head = new Bits()
  head.uint(VERSION, 8)
  head.uint(checksum(payload), 16)
  const framed = new Uint8Array(HEAD_BYTES + payload.length)
  framed.set(head.bytes(), 0)
  framed.set(payload, HEAD_BYTES)
  return PREFIX + base64url(framed)
}

/** A pasted code back to a map; whitespace (soft wraps) anywhere is ignored. */
export const decodeShareCode = (code: string): DecodedMap => {
  const cleaned = code.replace(/\s+/g, '')
  const raw = cleaned.startsWith(PREFIX) ? cleaned.slice(PREFIX.length) : cleaned
  if (!raw) throw new ShareCodeError("That doesn't look like a map code.")
  let framed: Uint8Array
  try {
    framed = fromBase64url(raw)
  } catch {
    throw new ShareCodeError("That doesn't look like a map code.")
  }
  if (framed.length <= HEAD_BYTES) throw new ShareCodeError('Map code is too short to be valid.')
  const head = new Reader(framed.subarray(0, HEAD_BYTES))
  const version = head.uint(8)
  const sum = head.uint(16)
  if (version !== VERSION)
    throw new ShareCodeError(`Map code is version ${version}; this build reads version ${VERSION}.`)
  const payload = framed.subarray(HEAD_BYTES)
  if (checksum(payload) !== sum) throw new ShareCodeError('Map code looks corrupted (checksum mismatch).')
  try {
    return readGraph(new Reader(inflateSync(payload)))
  } catch (error) {
    throw new ShareCodeError(
      error instanceof Error ? `Map code is malformed: ${error.message}` : 'Map code is malformed.',
    )
  }
}
