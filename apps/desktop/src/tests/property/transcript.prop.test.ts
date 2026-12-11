/**
 * T1 reply-once, T2 stream assembly, T3 refresh merge, T4 pagination merge, T8 busy, T12 cards
 * (notes/bugclasses/desktop-tui-state.md).
 *
 * The server model emits a session's frames, and answers snapshots and older pages at any seq.
 * The client receives them with duplicates, replays from earlier cursors, adjacent swaps,
 * stale snapshots and stale pages interleaved, and its own prompts shown before the server
 * echoes them. Texts come from a tiny alphabet so prompts and replies collide.
 */

import { describe, expect, test } from 'bun:test'
import fc from 'fast-check'

import { submissionId } from '../../core/ids'
import {
  addNotice,
  applyFrame,
  applyPage,
  applySnapshot,
  emptyTranscript,
  oldestRow,
  submitLocal,
} from '../../transcript/reduce'
import type { MessageKey, Page, Part, Transcript } from '../../transcript/types'
import { isBusy, openRequests, orderedMessages, viewMessages } from '../../transcript/view'
import { holds } from './support/holds'
import { pageAt, simulate, snapshotAt, type Simulation, type TurnSpec } from './support/server-model'

const word = fc.constantFrom('yes', 'ok', 'Done.', 'Done. Done.')
const text = fc.array(word, { minLength: 1, maxLength: 3 }).map(ws => ws.join(' '))
const partSpec = fc.oneof(
  fc.record({
    kind: fc.constantFrom('text' as const, 'reasoning' as const),
    text,
    cuts: fc.array(fc.nat(24), { maxLength: 4 }),
  }),
  fc.record({
    kind: fc.constant('tool' as const),
    name: fc.constantFrom('terminal', 'read'),
    result: word,
    approval: fc.boolean(),
  }),
)
const turnSpec: fc.Arbitrary<TurnSpec> = fc.record({
  prompt: word,
  parts: fc.array(partSpec, { maxLength: 4 }),
  mine: fc.boolean(),
})

type Action =
  | { readonly kind: 'frame'; readonly seq: number }
  | { readonly kind: 'snapshot'; readonly k: number; readonly window: number }
  /** Ask for the page before the oldest held row now; it arrives `delay` actions later. */
  | { readonly kind: 'page'; readonly k: number; readonly limit: number; readonly delay: number }
  | { readonly kind: 'submit'; readonly turn: number }
  | { readonly kind: 'notice'; readonly id: number; readonly anchorPick: number }

const horizon = (a: Action): number =>
  a.kind === 'frame' ? a.seq : a.kind === 'snapshot' || a.kind === 'page' ? a.k : -1

interface Plan {
  readonly swaps: readonly number[]
  readonly dups: readonly (readonly [number, number])[]
  readonly replays: readonly (readonly [number, number])[]
  readonly snapshots: readonly (readonly [number, number, number])[]
  readonly pages: readonly (readonly [number, number, number, number])[]
  readonly notices: readonly (readonly [number, number])[]
  readonly open: readonly [number, number, number]
  readonly backoff: readonly number[]
}

const plan: fc.Arbitrary<Plan> = fc.record({
  swaps: fc.array(fc.nat(200), { maxLength: 12 }),
  dups: fc.array(fc.tuple(fc.nat(200), fc.nat(200)), { maxLength: 8 }),
  replays: fc.array(fc.tuple(fc.nat(200), fc.nat(200)), { maxLength: 4 }),
  snapshots: fc.array(fc.tuple(fc.nat(200), fc.nat(200), fc.integer({ min: 1, max: 6 })), { maxLength: 4 }),
  pages: fc.array(fc.tuple(fc.nat(200), fc.nat(200), fc.integer({ min: 1, max: 4 }), fc.nat(8)), {
    maxLength: 6,
  }),
  notices: fc.array(fc.tuple(fc.nat(200), fc.nat(200)), { maxLength: 3 }),
  open: fc.tuple(fc.nat(200), fc.nat(200), fc.integer({ min: 1, max: 6 })),
  backoff: fc.array(fc.nat(3), { maxLength: 6 }),
})

/** An insertion point in a list of `len` items. */
const insertAt = (pick: number, len: number): number => pick % (len + 1)

/** Turn a plan into one hostile delivery order for a simulation. */
export const schedule = (sim: Simulation, p: Plan): Action[] => {
  const n = sim.frames.length
  const order = Array.from({ length: n }, (_, i) => i + 1)
  for (const s of p.swaps) {
    if (n < 2) break
    const i = s % (n - 1)
    const a = order[i] ?? 1
    order[i] = order[i + 1] ?? a
    order[i + 1] = a
  }
  const actions: Action[] = order.map(seq => ({ kind: 'frame', seq }))
  for (const [pos, which] of p.dups)
    actions.splice(insertAt(pos, actions.length), 0, { kind: 'frame', seq: (which % Math.max(n, 1)) + 1 })
  for (const [pos, from] of p.replays) {
    const start = (from % Math.max(n, 1)) + 1
    const range: Action[] = Array.from({ length: Math.min(5, n - start + 1) }, (_, i) => ({
      kind: 'frame',
      seq: start + i,
    }))
    actions.splice(insertAt(pos, actions.length), 0, ...range)
  }
  for (const [pos, k, window] of p.snapshots)
    actions.splice(insertAt(pos, actions.length), 0, { kind: 'snapshot', k: k % (n + 1), window })
  for (const [pos, k, limit, delay] of p.pages)
    actions.splice(insertAt(pos, actions.length), 0, { kind: 'page', k: k % (n + 1), limit, delay })
  for (const [pos, id] of p.notices)
    actions.splice(insertAt(pos, actions.length), 0, { kind: 'notice', id, anchorPick: pos })
  const [openPos, openK, openWindow] = p.open
  actions.splice(insertAt(openPos, actions.length), 0, {
    kind: 'snapshot',
    k: openK % (n + 1),
    window: openWindow,
  })
  // A prompt typed here is on screen before anything from the server can mention it.
  sim.turns.forEach((turn, i) => {
    if (!turn.mine) return
    const accepted = sim.acceptedAt[i] ?? 0
    const first = actions.findIndex(a => horizon(a) >= accepted)
    const limit = first === -1 ? actions.length : first
    const back = p.backoff[i % Math.max(p.backoff.length, 1)] ?? 0
    actions.splice(Math.max(0, limit - back), 0, { kind: 'submit', turn: i })
  })
  return actions
}

const run = (sim: Simulation, actions: readonly Action[], check: (t: Transcript) => void): Transcript => {
  let t = emptyTranscript()
  let inflight: { due: number; page: Page }[] = []
  // The server answers a page from its state when the request arrives, which is never older
  // than anything the client has already heard from it.
  let heard = 0
  const deliverDue = (step: number): void => {
    for (const flight of inflight) if (flight.due <= step) t = applyPage(t, flight.page)
    inflight = inflight.filter(flight => flight.due > step)
  }
  actions.forEach((action, step) => {
    switch (action.kind) {
      case 'frame': {
        const frame = sim.frames[action.seq - 1]
        if (frame !== undefined) t = applyFrame(t, frame)
        break
      }
      case 'snapshot':
        t = applySnapshot(t, snapshotAt(sim, action.k, action.window))
        break
      case 'page': {
        const before = oldestRow(t)
        if (before !== null)
          inflight.push({
            due: step + action.delay,
            page: pageAt(sim, Math.max(action.k, heard), before, action.limit),
          })
        break
      }
      case 'submit': {
        const turn = sim.turns[action.turn]
        if (turn !== undefined)
          t = submitLocal(t, {
            submissionId: submissionId(`s${action.turn}`),
            text: turn.prompt,
            attachments: [],
            at: 1,
          })
        break
      }
      case 'notice': {
        const keys = [...t.messages.keys()].filter(k => !k.startsWith('local:'))
        const anchor = keys.length === 0 ? null : (keys[action.anchorPick % keys.length] ?? null)
        t = addNotice(t, { id: `n${action.id}`, tone: 'info', text: 'Done.', anchor })
        break
      }
    }
    heard = Math.max(heard, horizon(action))
    deliverDue(step)
    check(t)
  })
  deliverDue(Number.MAX_SAFE_INTEGER)
  check(t)
  return t
}

/** Deliver everything once more in order, then read history to the start: quiescence. */
const settle = (sim: Simulation, t0: Transcript): Transcript => {
  let t = t0
  if (t.loading) t = applySnapshot(t, snapshotAt(sim, 0, 1))
  for (const frame of sim.frames) t = applyFrame(t, frame)
  for (let guard = 0; t.hasOlder && guard < 100; guard++) {
    t = applyPage(t, pageAt(sim, sim.frames.length, oldestRow(t) ?? Number.MAX_SAFE_INTEGER, 3))
  }
  return t
}

const projectPart = (part: Part): string => {
  switch (part.kind) {
    case 'text':
    case 'reasoning':
      return `${part.kind}:${part.text}`
    case 'tool':
      return `tool:${part.callId}:${part.name}:${part.status}:${String(part.result)}`
    case 'attachment':
      return `attachment:${part.attachment.id}`
  }
}

/** What the server holds, written from the model alone (not from the reducer). */
const expected = (sim: Simulation): string[] =>
  sim.turns.flatMap((turn, i) => {
    const parts = turn.parts.map((spec, j) =>
      spec.kind === 'tool'
        ? `tool:call_${j % 2}:${spec.name}:done:${spec.result}`
        : `${spec.kind}:${spec.text}`,
    )
    const prompt = `prompt sub:s${i} ${turn.prompt}`
    return parts.length === 0 ? [prompt] : [prompt, `turn turn:t${i} ${parts.join(' | ')}`]
  })

const projection = (t: Transcript): string[] =>
  viewMessages(t).flatMap(m =>
    m.kind === 'prompt'
      ? [`prompt ${m.key} ${m.text}`]
      : m.kind === 'turn'
        ? [`turn ${m.key} ${m.parts.map(projectPart).join(' | ')}`]
        : [],
  )

const invariants = (sim: Simulation) => (t: Transcript) => {
  const view = viewMessages(t)
  const keys = view.map(m => m.key)
  // T1: one row per identity; nothing falls back to a content or row-id key.
  expect(new Set(keys).size).toBe(keys.length)
  expect(keys.filter(k => k.startsWith('row:'))).toEqual([])
  // T2: a streaming part is always a prefix of the text it will end as.
  for (const message of t.messages.values()) {
    if (message.kind !== 'turn' || message.phase !== 'live' || message.turnId === null) continue
    const spec = sim.turns[Number(message.turnId.slice(1))]
    for (const [index, part] of message.live) {
      const target = spec?.parts[index]
      if (part.kind === 'tool' || target === undefined || target.kind === 'tool') continue
      expect(target.text.startsWith(part.body.text)).toBe(true)
    }
  }
  if (t.loading) return
  // T8, T12: busy and cards equal the server's state at the applied cursor.
  const state = sim.states[t.applied]
  expect(isBusy(t)).toBe(state?.status.running ?? false)
  expect(openRequests(t).map(r => r.request.requestId)).toEqual((state?.requests ?? []).map(r => r.requestId))
}

const noticesInPlace = (t: Transcript): void => {
  const view = orderedMessages(t)
  for (const message of t.messages.values()) {
    if (message.kind !== 'notice') continue
    const at = view.findIndex(m => m.key === message.key)
    // T3: a notice whose anchor survives shows once, after its anchor (or its anchor's notices).
    expect(view.filter(m => m.key === message.key).length).toBe(
      message.anchor === null || t.messages.has(message.anchor) ? 1 : 0,
    )
    if (message.anchor === null || at === -1) continue
    const anchorAt = view.findIndex(m => m.key === message.anchor)
    expect(anchorAt).toBeLessThan(at)
    expect(view.slice(anchorAt + 1, at).every(m => m.kind === 'notice')).toBe(true)
  }
}

describe('transcript store', () => {
  test('any hostile delivery settles to what the server holds', () => {
    holds(
      fc.property(fc.array(turnSpec, { minLength: 1, maxLength: 4 }), plan, (turns, p) => {
        const sim = simulate(turns)
        const actions = schedule(sim, p)
        const t = settle(sim, run(sim, actions, invariants(sim)))
        expect(projection(t)).toEqual(expected(sim))
        expect(isBusy(t)).toBe(false)
        expect(openRequests(t)).toEqual([])
        noticesInPlace(t)
      }),
      400,
    )
  })

  test('hostile delivery and the clean sequence give the same thread', () => {
    holds(
      fc.property(fc.array(turnSpec, { minLength: 1, maxLength: 4 }), plan, (turns, p) => {
        const sim = simulate(turns)
        const noisy = settle(
          sim,
          run(sim, schedule(sim, { ...p, notices: [] }), () => undefined),
        )
        const clean = settle(
          sim,
          run(
            sim,
            [
              { kind: 'snapshot', k: 0, window: 1 },
              ...sim.frames.map(f => ({ kind: 'frame' as const, seq: f.seq })),
            ],
            () => undefined,
          ),
        )
        expect(projection(noisy)).toEqual(projection(clean))
      }),
      300,
    )
  })

  test('message identity never changes once shown', () => {
    holds(
      fc.property(fc.array(turnSpec, { minLength: 1, maxLength: 3 }), plan, (turns, p) => {
        const sim = simulate(turns)
        const seen = new Set<MessageKey>()
        const wide = {
          ...p,
          notices: [],
          open: [p.open[0], p.open[1], 1000] as const,
          snapshots: p.snapshots.map(([a, b]) => [a, b, 1000] as const),
        }
        run(sim, schedule(sim, wide), t => {
          const now = new Set(viewMessages(t).map(m => m.key))
          // A key once on screen stays on screen: nothing is removed and re-added under another key.
          // (A finished turn that produced nothing is not drawn, so turns are checked by key only.)
          for (const key of seen) if (!key.startsWith('turn:')) expect(now.has(key)).toBe(true)
          for (const key of now) seen.add(key)
        })
      }),
      300,
    )
  })

  test('counterexample c1: two turns reply the same text, a stale page holds turn 3 prompt only', () => {
    const sim = simulate([
      { prompt: 'yes', parts: [{ kind: 'text', text: 'Done.', cuts: [2] }], mine: true },
      { prompt: 'ok', parts: [{ kind: 'text', text: 'Done.', cuts: [] }], mine: true },
      { prompt: 'ok', parts: [{ kind: 'text', text: 'Done.', cuts: [3] }], mine: true },
    ])
    const third = sim.acceptedAt[2] ?? 0
    const actions: Action[] = [
      { kind: 'snapshot', k: 0, window: 4 },
      { kind: 'submit', turn: 0 },
      { kind: 'submit', turn: 1 },
      { kind: 'submit', turn: 2 },
      ...sim.frames.map(f => ({ kind: 'frame' as const, seq: f.seq })),
      { kind: 'snapshot', k: third + 2, window: 4 },
    ]
    const t = settle(sim, run(sim, actions, invariants(sim)))
    expect(projection(t)).toEqual(expected(sim))
  })
})
