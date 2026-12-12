/**
 * T1 reply-once, T2 stream assembly, T3 refresh merge, T4 pagination merge, T8 busy, T12 card
 * lifecycle (notes/bugclasses/desktop-tui-state.md), against the wire's own types.
 *
 * A model server (support/server-model.ts) generates a conversation: turns with reasoning, text
 * deltas cut at random code-point offsets, tool calls with progress and results, questions opened
 * and closed, failures, interrupts, queued sends and steers. A hostile schedule
 * (support/transcript-schedule.ts) delivers it as the wire allows: replays after a reconnect,
 * resets at any point, pages answered at any time and in any order, prompts drawn at Enter
 * before admission, refusals. Texts come from a tiny alphabet so contents collide.
 */

import { describe, expect, test } from 'bun:test'
import fc from 'fast-check'

import type { MessageId } from '@hermes/wire'

import type { Row, Transcript } from '../../transcript/types'
import { paging, prompts, queue, status, thread } from '../../transcript/view'
import { holds } from './support/holds'
import { conversation, simulate, type Simulation, type TurnSpec } from './support/server-model'
import { canonical, clean, hostile, planOf, type Check } from './support/transcript-schedule'

const isDurable = (row: Row): boolean =>
  (row.kind === 'user' && !row.pending) || (row.kind === 'assistant' && row.state === 'stored')

const isExtra = (row: Row): boolean =>
  row.kind === 'turn-end' || row.kind === 'notice' || (row.kind === 'assistant' && row.state !== 'stored')

/** Busy, cards and queue as the server holds them after every frame (and nothing pending). */
const settled = (t: Transcript): void => {
  expect(status(t).running).toBe(false)
  expect(prompts(t)).toEqual([])
  expect(queue(t)).toEqual([])
  expect(paging(t)).toEqual({ older: false, next: null })
}

/** The stored messages a rewind took back within the first `pos` frames. */
const removedBy = (sim: Simulation, pos: number): ReadonlySet<string> =>
  new Set(sim.frames.slice(0, pos).flatMap(f => (f.event.kind === 'history.rewound' ? f.event.removed : [])))

/** Checks that hold after every single step of any delivery. */
const everyStep = (sim: Simulation): Check => {
  const seen = new Map<string, Row['kind']>()
  return (t, pos) => {
    const rows = thread(t)
    const keys = rows.map(r => r.key)
    // T1: one row per identity.
    expect(new Set(keys).size).toBe(keys.length)
    // T3: a row known to be taken back never shows again (a reset that skipped the rewind leaves
    // it until a page read after the reset shows it gone); rows placed after it may go with it.
    for (const key of keys) expect(t.removed.has(key as MessageId)).toBe(false)
    if (removedBy(sim, pos).size > 0) for (const key of seen.keys()) if (!keys.includes(key)) seen.delete(key)
    for (const row of rows) {
      if (row.kind !== 'assistant') continue
      // T2: a reply being written is a prefix of its whole text; a stored one is all of it.
      const whole = sim.finals.get(row.key)
      expect(whole).toBeDefined()
      if (whole === undefined) continue
      if (row.state === 'stored') expect([row.text, row.reasoning]).toEqual([whole.text, whole.reasoning])
      else expect(whole.text.startsWith(row.text) && whole.reasoning.startsWith(row.reasoning)).toBe(true)
    }
    // T8: busy is the server's running turn; T12: cards are the server's open questions.
    const server = sim.states[pos]
    expect(status(t).running).toBe((server?.turn ?? null) !== null)
    expect(status(t).turn).toBe(server?.turn?.id ?? null)
    expect(prompts(t).map(p => p.id)).toEqual(server?.prompts.map(p => p.id) ?? [])
    // Identity: a row once shown stays shown under its key and kind (a drawn prompt may move
    // to the queue or be refused; a gap is not a row of the conversation).
    const now = new Map(rows.map(r => [r.key, r.kind] as const))
    for (const [key, kind] of seen) expect(now.get(key) ?? kind).toBe(kind)
    for (const row of rows) {
      if (row.kind === 'gap' || (row.kind === 'user' && row.pending)) continue
      seen.set(row.key, row.kind)
    }
    for (const key of seen.keys()) expect(now.has(key)).toBe(true)
  }
}

/** The row each extra follows, walking back over other extras: where it was placed. */
const placeOf = (rows: readonly Row[]): Map<string, string | null> => {
  const out = new Map<string, string | null>()
  let last: string | null = null
  for (const row of rows) {
    if (isExtra(row)) out.set(row.key, last)
    else if (isDurable(row)) last = row.key
  }
  return out
}

/** T3: each client notice shows at most once, right after the row it followed (or its followers). */
const noticesInPlace: Check = t => {
  const rows = thread(t)
  for (const [key, entry] of t.extras) {
    if (entry.row.kind !== 'notice' || entry.row.origin !== 'client') continue
    const at = rows.findIndex(r => r.key === key)
    expect(rows.filter(r => r.key === key).length).toBeLessThanOrEqual(1)
    if (at < 0) continue
    const anchor = entry.after === null ? -1 : rows.findIndex(r => r.key === entry.after)
    // An anchor placed by a reset and not read yet draws no row: nothing to compare with.
    if (entry.after !== null && anchor < 0) continue
    // Only rows placed after the same anchor (or after those) sit between.
    for (const row of rows.slice(anchor + 1, at)) expect(t.extras.has(row.key)).toBe(true)
  }
}

describe('transcript store', () => {
  test('T1 T2 T4 T8 T12: a client that saw every frame draws what the server holds', () => {
    holds(
      fc.property(conversation, spec => {
        const sim = simulate(spec)
        const t = clean(sim)
        expect(thread(t)).toEqual(sim.expected)
        settled(t)
      }),
      300,
    )
  })

  for (const late of [false, true])
    test(`a full rewind after reconnect keeps the next prompt ahead of an early answer page (late old page=${late})`, () => {
      // Seed -606748000. The reset sees only the tip of the first turn. Its
      // rewind removes everything, then a page sees the next reply before
      // the stream announces even its prompt.
      const turn: TurnSpec = {
        prompt: 'yes',
        attach: false,
        mine: false,
        queued: false,
        steer: false,
        notice: false,
        rounds: [],
        final: { reasoning: '', text: '', cuts: [] },
        end: 'answered',
        breakAt: 0,
      }
      const sim = simulate({
        turns: [{ ...turn, notice: true }, turn],
        refused: [],
        rewind: { after: 0, to: 0 },
      })
      const result = hostile(
        sim,
        {
          moves: [
            { m: 'reset', ahead: 3 },
            ...(late ? [{ m: 'page' as const, pick: 2, advance: 2, limit: 2, delay: 3 }] : []),
            { m: 'next', n: 5 },
            { m: 'page', pick: 0, advance: 4, limit: 1, delay: 0 },
          ],
          leads: [0],
          refusals: [],
        },
        everyStep(sim),
      )
      const expected = canonical(sim, result.facts)
      expect(thread(result.t)).toEqual(thread(expected))
      expect(thread(result.t).filter(isDurable)).toEqual(sim.expected.filter(isDurable))
      settled(result.t)
    })

  test('a short page after reconnect cannot confirm a later message that was rewound', () => {
    const turn: TurnSpec = {
      prompt: 'yes',
      attach: false,
      mine: false,
      queued: false,
      steer: false,
      notice: false,
      rounds: [],
      final: { reasoning: '', text: '', cuts: [] },
      end: 'answered',
      breakAt: 0,
    }
    const sim = simulate({ turns: [turn, turn, turn], refused: [], rewind: { after: 1, to: 1 } })
    // The first page sees turn two. We reconnect before and after its rewind, then
    // read just the prompt of turn one. Paging back from turn three must close the gap.
    const { t } = hostile(sim, {
      moves: [
        { m: 'next', n: 3 },
        { m: 'page', pick: 0, advance: 6, limit: 3, delay: 0 },
        { m: 'reset', ahead: 2 },
        { m: 'reset', ahead: 3 },
        { m: 'page', pick: 11, advance: 0, limit: 1, delay: 0 },
      ],
      leads: [0],
      refusals: [],
    })
    expect(thread(t)).toEqual(sim.expected)
    settled(t)

    // A page can also see the replacement before the stream announces the rewind.
    // Keep the original turn together until the stream catches up.
    const ahead = hostile(
      sim,
      {
        moves: [
          { m: 'next', n: 5 },
          { m: 'next', n: 2 },
          { m: 'reset', ahead: 3 },
          { m: 'page', pick: 0, advance: 4, limit: 2, delay: 0 },
        ],
        leads: [0],
        refusals: [],
      },
      everyStep(sim),
    )
    expect(thread(ahead.t)).toEqual(sim.expected)
    settled(ahead.t)
  })

  test('T1 T2 T3 T4 T8 T12: replays, early and stale pages, Enter before admission and refusals draw the same thread', () => {
    holds(
      fc.property(conversation, planOf({ resets: true, notices: false }), (spec, plan) => {
        const sim = simulate(spec)
        const noisy = hostile(sim, plan, everyStep(sim))
        const same = canonical(sim, noisy.facts)
        expect(thread(noisy.t)).toEqual(thread(same))
        const removed = removedBy(sim, sim.frames.length)
        expect(thread(noisy.t).filter(row => removed.has(row.key))).toEqual([])
        expect(status(noisy.t)).toEqual(status(same))
        settled(noisy.t)
        if (!noisy.facts.some(f => f.f === 'reset' && f.k > 0)) expect(thread(noisy.t)).toEqual(sim.expected)
      }),
      400,
    )
  })

  test('T3 T4 T8 T12: a reset at any point keeps every stored row; it loses only the client rows it skipped', () => {
    holds(
      fc.property(conversation, planOf({ resets: true, notices: false }), (spec, plan) => {
        const sim = simulate(spec)
        const reset = canonical(sim, hostile(sim, plan).facts)
        const full = clean(sim)
        const got = thread(reset)
        const want = thread(full)
        expect(got.filter(isDurable)).toEqual(want.filter(isDurable))
        settled(reset)
        // Client rows it kept are the full run's rows, in the same places, in the same order.
        const wantRows = new Map(want.map(r => [r.key, r] as const))
        const wantPlace = placeOf(want)
        const gotPlace = placeOf(got)
        const order = want.filter(isExtra).map(r => r.key)
        const kept = got.filter(isExtra)
        expect(kept.map(r => r.key)).toEqual(order.filter(key => kept.some(r => r.key === key)))
        for (const row of kept) {
          const whole = wantRows.get(row.key)
          expect(gotPlace.get(row.key)).toBe(wantPlace.get(row.key) ?? null)
          if (row.kind === 'assistant' && whole?.kind === 'assistant') {
            expect(whole.text.startsWith(row.text) && whole.reasoning.startsWith(row.reasoning)).toBe(true)
          } else expect(whole).toEqual(row)
        }
      }),
      400,
    )
  })

  test('T3: a client notice shows once, right after the row it followed, through pages and resets', () => {
    holds(
      fc.property(conversation, planOf({ resets: true, notices: true }), (spec, plan) => {
        const sim = simulate(spec)
        const run = hostile(sim, plan, noticesInPlace)
        const notices = run.facts
          .filter(f => f.f === 'notice')
          .map(f => (f.f === 'notice' ? `local:${f.id}` : ''))
        const shown = thread(run.t).map(r => r.key)
        // A notice placed in the stretch a rewind took back goes with it.
        const rewound = sim.frames.some(f => f.event.kind === 'history.rewound')
        for (const key of notices)
          if (rewound) expect(shown.filter(k => k === key).length).toBeLessThanOrEqual(1)
          else expect(shown.filter(k => k === key)).toEqual([key])
      }),
      300,
    )
  })
})
