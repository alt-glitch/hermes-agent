/**
 * The Star Map's pure parts: share codes travel between main and this app (the fixture holds graphs and
 * the codes main's own codec made for them, `support/starmap-main-codes.json`, from main's
 * `app/starmap/share-code.ts` at 770108ef16 run under bun), any graph survives its code, a mangled code
 * is refused with the reason; memory cards answer under both id shapes; the Space hotkey leaves fields,
 * buttons and menus alone; the playback pacing inverts; the time axis buckets every node once.
 */
import { expect, test } from 'bun:test'
import fc from 'fast-check'

import { cardsById, fromWire, type StarGraph, type StarNode, withoutNode } from '../../starmap/graph'
import { ease, ignoresSpace, unease } from '../../starmap/playback'
import { decodeShareCode, encodeShareCode, ShareCodeError } from '../../starmap/share-code'
import { buildTimeAxis, computeRecency } from '../../starmap/time-axis'
import fixture from './support/starmap-main-codes.json'

interface MainNode {
  readonly id: string
  readonly kind: 'memory' | 'skill'
  readonly label: string
  readonly category: string
  readonly useCount: number
  readonly state: string
  readonly createdBy: string | null
  readonly pinned: boolean
  readonly timestamp: number | null
  readonly memorySource?: 'memory' | 'profile'
}

const ours = (node: MainNode): StarNode => ({
  id: node.id,
  label: node.label,
  kind: node.kind,
  memory_source: node.memorySource ?? null,
  timestamp: node.timestamp,
  category: node.category,
  use_count: node.useCount,
  state: node.state,
  created_by: node.createdBy,
  pinned: node.pinned,
})

const asGraph = (graph: {
  readonly nodes: readonly MainNode[]
  readonly edges: StarGraph['edges']
}): StarGraph => ({
  nodes: graph.nodes.map(ours),
  edges: graph.edges,
  memory: [],
})

test("a graph encodes to main's code, and main's code decodes to main's map", () => {
  for (const { graph, code, decoded } of fixture as unknown as readonly {
    graph: { nodes: MainNode[]; edges: StarGraph['edges'] }
    code: string
    decoded: { nodes: MainNode[]; edges: StarGraph['edges'] }
  }[]) {
    expect(encodeShareCode(asGraph(graph))).toBe(code)
    const back = decodeShareCode(code)
    expect(back.nodes).toEqual(decoded.nodes.map(ours))
    expect(back.edges).toEqual(decoded.edges)
    expect(back.memory).toEqual([])
  }
})

const STATES = ['active', 'archived', 'disabled', 'draft'] as const
const AUTHORS = ['agent', 'user', 'learn'] as const

const node = fc.record({
  kind: fc.constantFrom('skill' as const, 'memory' as const),
  label: fc.string({ maxLength: 90 }),
  category: fc.string({ maxLength: 12 }),
  use_count: fc.nat({ max: 100_000 }),
  state: fc.constantFrom(...STATES),
  source: fc.constantFrom('memory' as const, 'profile' as const),
  created_by: fc.option(fc.constantFrom(...AUTHORS), { nil: null }),
  pinned: fc.boolean(),
  timestamp: fc.option(fc.integer({ min: 1_600_000_000, max: 1_900_000_000 }), { nil: null }),
})

const graphs = fc.array(node, { maxLength: 40 }).chain(raw =>
  fc
    .array(
      fc.tuple(fc.nat({ max: Math.max(0, raw.length - 1) }), fc.nat({ max: Math.max(0, raw.length - 1) })),
      {
        maxLength: raw.length ? 60 : 0,
      },
    )
    .map(pairs => {
      const nodes: StarNode[] = raw.map((n, i) => ({
        id: n.kind === 'memory' ? `memory:${n.source}:${i}:f${i}` : `skill-${i}`,
        label: n.label,
        kind: n.kind,
        memory_source: n.kind === 'memory' ? n.source : null,
        timestamp: n.timestamp,
        category: n.category,
        use_count: n.use_count,
        state: n.state,
        created_by: n.created_by,
        pinned: n.pinned,
      }))
      return {
        nodes,
        edges: pairs.map(([a, b]) => ({ source: nodes[a]?.id ?? '', target: nodes[b]?.id ?? '' })),
        memory: [],
      }
    }),
)

test('any map survives its code: what it draws, ids renamed, labels cut at 64, time within one step', () => {
  fc.assert(
    fc.property(graphs, graph => {
      const back = decodeShareCode(encodeShareCode(graph))
      expect(back.nodes.length).toBe(graph.nodes.length)
      const stamps = graph.nodes.flatMap(n => (n.timestamp === null ? [] : [n.timestamp]))
      const span = stamps.length ? Math.max(...stamps) - Math.min(...stamps) : 0
      graph.nodes.forEach((n, i) => {
        const b = back.nodes[i]
        expect(b?.kind).toBe(n.kind)
        expect(b?.id).toBe(n.kind === 'memory' ? `memory:${n.memory_source}:${i}` : `s${i}`)
        expect(b?.label).toBe(n.label.slice(0, 64))
        expect([b?.category, b?.use_count, b?.state, b?.pinned]).toEqual([
          n.category,
          n.use_count,
          n.state,
          n.pinned,
        ])
        expect(b?.memory_source).toBe(n.memory_source)
        // `learn` keeps its author (main d735097376).
        expect(b?.created_by).toBe(n.created_by)
        if (n.timestamp === null) expect(b?.timestamp).toBeNull()
        else expect(Math.abs((b?.timestamp ?? 0) - n.timestamp)).toBeLessThanOrEqual(span / 4095 / 2 + 1)
      })
      const index = new Map(graph.nodes.map((n, i) => [n.id, i]))
      expect(back.edges.map(e => [e.source, e.target])).toEqual(
        graph.edges.map(e => [
          back.nodes[index.get(e.source) ?? -1]?.id ?? 'missing',
          back.nodes[index.get(e.target) ?? -1]?.id ?? 'missing',
        ]),
      )
    }),
  )
})

test("a map whose stamps are all equal keeps every node and edge (main's reader lost them)", () => {
  const at = {
    memory_source: null,
    timestamp: 1_800_000_000,
    category: 'c',
    use_count: 1,
    state: 'active',
    created_by: null,
    pinned: false,
  }
  const graph: StarGraph = {
    nodes: [
      { ...at, id: 'a', label: 'a', kind: 'skill' },
      { ...at, id: 'b', label: 'b', kind: 'skill', pinned: true },
    ],
    edges: [{ source: 'a', target: 'b' }],
    memory: [],
  }
  const back = decodeShareCode(encodeShareCode(graph))
  expect(back.nodes.map(n => [n.label, n.timestamp, n.pinned])).toEqual([
    ['a', 1_800_000_000, false],
    ['b', 1_800_000_000, true],
  ])
  expect(back.edges).toEqual([{ source: 's0', target: 's1' }])
})

test('a mangled code is refused with the reason, and soft wraps are not mangling', () => {
  const sample = (
    fixture as unknown as readonly { graph: { nodes: MainNode[]; edges: StarGraph['edges'] } }[]
  )[1]
  if (sample === undefined) throw new Error('the fixture holds two graphs')
  const graph = asGraph(sample.graph)
  const code = encodeShareCode(graph)
  expect(decodeShareCode(code.replace(/(.{20})/g, '$1\n  ')).nodes.length).toBe(graph.nodes.length)
  const flipped = code.slice(0, -4) + (code.at(-4) === 'A' ? 'B' : 'A') + code.slice(-3)
  expect(() => decodeShareCode(flipped)).toThrow(ShareCodeError)
  expect(() => decodeShareCode('HML')).toThrow("That doesn't look like a map code.")
  expect(() => decodeShareCode('HMLAA')).toThrow('Map code is too short to be valid.')
  expect(() => decodeShareCode('HMLAQAAAAAA')).toThrow('Map code is version 1; this build reads version 3.')
  expect(() => decodeShareCode(code.slice(0, 12))).toThrow(ShareCodeError)
})

test('a memory card answers under the live id and the decoded id (main c633cd87c5)', () => {
  const memory = [
    { source: 'memory' as const, timestamp: 1, title: 'a', body: 'alpha', fingerprint: 'abc' },
    { source: 'profile' as const, timestamp: 2, title: 'b', body: 'beta', fingerprint: 'def' },
  ]
  const byId = cardsById(memory)
  expect(byId.get('memory:memory:0:abc')?.body).toBe('alpha')
  expect(byId.get('memory:memory:0')?.body).toBe('alpha')
  expect(byId.get('memory:profile:1:def')?.body).toBe('beta')
  expect(byId.get('memory:profile:1')?.body).toBe('beta')
})

test('the wire graph flattens to what the map draws, and a removed node takes its edges', () => {
  const graph = fromWire({
    nodes: [
      {
        kind: 'skill',
        id: 'alpha',
        timestamp: 10,
        category: 'coding',
        use_count: 2,
        state: 'active',
        created_by: 'agent',
        pinned: false,
      },
      { kind: 'memory', id: 'memory:memory:0:abc', label: 'note', source: 'memory', timestamp: 20 },
    ],
    edges: [{ source: 'memory:memory:0:abc', target: 'alpha' }],
    clusters: [],
    memory: [],
    stats: {
      nodes: 1,
      related_edges: 0,
      edges_per_node: 0,
      linked_nodes: 0,
      isolated_pct: 100,
      categories: 1,
      agent_created: 1,
      used: 1,
      top_categories: [],
      memory_nodes: 1,
      memory_skill_edges: 1,
      learned_skills: 1,
    },
  })
  expect(graph.nodes[0]).toMatchObject({ label: 'alpha', memory_source: null, use_count: 2 })
  expect(graph.nodes[1]).toMatchObject({
    label: 'note',
    memory_source: 'memory',
    category: 'memory',
    created_by: 'memory',
    use_count: 0,
  })
  const left = withoutNode(graph, 'alpha')
  expect(left.nodes.map(n => n.id)).toEqual(['memory:memory:0:abc'])
  expect(left.edges).toEqual([])
})

const element = (tagName: string, inMenu = false, editable = false) => ({
  tagName,
  isContentEditable: editable,
  closest: (selector: string) => (inMenu && selector === '[role=menu]' ? {} : null),
})

test('Space toggles playback except in fields, on buttons, in menus, or when already handled (main fedaad0cc4)', () => {
  const space = { code: 'Space', key: ' ', defaultPrevented: false, target: null }
  expect(ignoresSpace(space, null)).toBe(false)
  expect(ignoresSpace(space, element('DIV'))).toBe(false)
  expect(ignoresSpace({ ...space, code: 'KeyA', key: 'a' }, null)).toBe(true)
  expect(ignoresSpace({ ...space, defaultPrevented: true }, null)).toBe(true)
  for (const tag of ['INPUT', 'TEXTAREA', 'BUTTON']) expect(ignoresSpace(space, element(tag))).toBe(true)
  expect(ignoresSpace(space, element('DIV', false, true))).toBe(true)
  expect(ignoresSpace(space, element('DIV', true))).toBe(true)
  expect(ignoresSpace({ ...space, target: element('DIV', true) }, element('BODY'))).toBe(true)
})

test('the playback pacing is monotonic and its inverse finds the clock for any reveal', () => {
  fc.assert(
    fc.property(
      fc.double({ min: 0, max: 1, noNaN: true }),
      fc.double({ min: 0, max: 1, noNaN: true }),
      (a, b) => {
        if (a <= b) expect(ease(a)).toBeLessThanOrEqual(ease(b) + 1e-12)
        expect(Math.abs(ease(unease(ease(a))) - ease(a))).toBeLessThan(1e-6)
      },
    ),
  )
  expect([ease(0), ease(1)]).toEqual([0, 1])
})

test('every node lands in one time bucket, and recency is time when the graph spans time', () => {
  fc.assert(
    fc.property(graphs, graph => {
      const axis = buildTimeAxis(graph, 72)
      expect(axis.buckets.reduce((sum, b) => sum + b.total, 0)).toBe(graph.nodes.length)
      expect(axis.buckets.reduce((sum, b) => sum + b.memory, 0)).toBe(
        graph.nodes.filter(n => n.kind === 'memory').length,
      )
      const { rec, timed, minTs, maxTs } = computeRecency(graph.nodes)
      for (const n of graph.nodes) {
        const r = rec.get(n.id) ?? -1
        expect(r).toBeGreaterThanOrEqual(0.06)
        expect(r).toBeLessThanOrEqual(1)
        if (timed && n.timestamp !== null && minTs !== null && maxTs !== null)
          expect(r).toBeCloseTo(0.06 + 0.94 * ((n.timestamp - minTs) / (maxTs - minTs)), 9)
      }
    }),
  )
})
