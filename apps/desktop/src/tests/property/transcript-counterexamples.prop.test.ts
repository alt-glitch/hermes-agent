/**
 * The reproduced counterexamples of notes/bugclasses/desktop-tui-state.md, as fixed cases on the
 * wire's own frames: T1 (c1.ts), T2 (c2.ts, both halves), T3 (c5.ts), T4 (c6.ts, c6b.ts), and the
 * suspected T8 and T12 paths. Each builds its session with the model server and delivers it in the
 * order the counterexample needs.
 */

import { describe, expect, test } from 'bun:test'
import type { EventFrame, LiveState, MessageId } from '@hermes/wire'

import { draw, emptyTranscript, notify, receive, receivePage, refuse } from '../../transcript/reduce'
import type { PageRead, Row, Transcript } from '../../transcript/types'
import { paging, prompts, status, thread } from '../../transcript/view'
import { pageAt, simulate, type Simulation, type TurnSpec } from './support/server-model'
import { clean, hostile, quiesce, type Plan } from './support/transcript-schedule'

const turn = (prompt: string, text: string, more: Partial<TurnSpec> = {}): TurnSpec => ({
  prompt,
  attach: false,
  mine: true,
  queued: false,
  steer: false,
  notice: false,
  rounds: [],
  final: { reasoning: '', text, cuts: [] },
  end: 'answered',
  breakAt: 0,
  ...more,
})

const resetAt = (sim: Simulation, k: number): EventFrame => ({
  session: sim.session,
  epoch: sim.epoch,
  seq: k,
  event: { kind: 'reset', state: sim.states[k] as LiveState },
})

/** Deliver frames `from..to` (inclusive), drawing this window's prompts just before admission. */
const deliver = (sim: Simulation, t0: Transcript, from: number, to: number): Transcript => {
  let t = t0
  for (let seq = from; seq <= to; seq++) {
    for (const send of sim.sends) if (send.mine && send.admittedAt === seq) t = draw(t, send)
    const frame = sim.frames[seq - 1]
    if (frame !== undefined) t = receive(t, frame)
  }
  return t
}

const page = (
  sim: Simulation,
  t: Transcript,
  k: number,
  before: MessageId | null,
  limit: number,
): Transcript => {
  const answer = pageAt(sim, k, before, limit)
  if (answer === null) throw new Error('no such page')
  const request: PageRead = { before, generation: t.generation }
  return receivePage(t, request, answer)
}

const brief = (rows: readonly Row[]): string[] =>
  rows.map(r =>
    r.kind === 'user'
      ? `u:${r.text}`
      : r.kind === 'assistant'
        ? `a:${r.text}${r.state === 'stored' ? '' : `(${r.state})`}`
        : r.kind === 'notice'
          ? `n:${r.text}`
          : r.kind,
  )

const seqOf = (sim: Simulation, which: (f: EventFrame) => boolean): number => sim.frames.findIndex(which) + 1

const pairs = (n: number): TurnSpec[] =>
  Array.from({ length: n }, (_, i) => turn(`m${2 * i + 1}`, `m${2 * i + 2}`))

/** Held m5-m8 from a reset after turn 4 and its newest page. */
const heldFiveToEight = (sim: Simulation): { t: Transcript; k: number } => {
  const k = seqOf(sim, f => f.event.kind === 'session.updated' && f.event.session.title === 'turn 3')
  return { t: page(sim, receive(emptyTranscript(sim.session), resetAt(sim, k)), k, null, 4), k }
}

describe('transcript counterexamples', () => {
  /** T1 (c1.ts): turns 2 and 3 both reply "Done."; a stale page holds turn 3's prompt but not its reply. */
  test('T1 c1: a stale page never drops the only copy of a reply that repeats an earlier one', () => {
    const sim = simulate({
      turns: [turn('is it done?', 'Yes.'), turn('check again', 'Done.'), turn('and once more', 'Done.')],
      refused: [],
    })
    let t = deliver(sim, receive(emptyTranscript(sim.session), resetAt(sim, 0)), 1, sim.frames.length)
    expect(brief(thread(t)).slice(-2)).toEqual(['u:and once more', 'a:Done.'])
    const third = sim.sends[2]?.admittedAt ?? 0
    t = page(sim, t, third, null, 4)
    expect(brief(thread(t)).slice(-2)).toEqual(['u:and once more', 'a:Done.'])
    expect(thread(t)).toEqual(sim.expected)
  })

  /** T2 (c2.ts, unstamped gap): live "Hello", " wor" lost, then "ld"; once "Hello world" is stored it shows once. */
  test('T2 c2: a delta past a gap is not appended; the stored text replaces the prefix', () => {
    const answered = simulate({
      turns: [turn('hi', 'Hello world', { final: { reasoning: '', text: 'Hello world', cuts: [5, 9] } })],
      refused: [],
    })
    const lost = seqOf(answered, f => f.event.kind === 'text.delta' && f.event.offset === 5)
    const commit = seqOf(answered, f => f.event.kind === 'message.committed')
    let t = deliver(answered, receive(emptyTranscript(answered.session), resetAt(answered, 0)), 1, lost - 1)
    t = deliver(answered, t, lost + 1, commit - 1)
    expect(brief(thread(t))).toEqual(['u:hi', 'a:Hello(streaming)'])
    t = deliver(answered, t, commit, answered.frames.length)
    expect(brief(thread(t))).toEqual(['u:hi', 'a:Hello world'])
    // Without the stored row (the turn failed after "ld"), the drawn text stays a prefix, for good.
    const failed = simulate({
      turns: [
        turn('hi', 'Hello world', {
          final: { reasoning: '', text: 'Hello world', cuts: [5, 9] },
          end: 'failed',
          breakAt: 3,
        }),
      ],
      refused: [],
    })
    const gap = seqOf(failed, f => f.event.kind === 'text.delta' && f.event.offset === 5)
    let u = deliver(failed, receive(emptyTranscript(failed.session), resetAt(failed, 0)), 1, gap - 1)
    u = deliver(failed, u, gap + 1, failed.frames.length)
    expect(brief(thread(u))).toEqual(['u:hi', 'a:Hello(unsaved)', 'turn-end'])
  })

  /** T2 (c2.ts, stamped): "Checking." + tool, then "Done." stored; late and replayed deltas never draw "Done.Done.". */
  test('T2 c2: late deltas of a stored reply change nothing', () => {
    const sim = simulate({
      turns: [
        turn('check', 'Done.', {
          rounds: [
            {
              reasoning: '',
              text: 'Checking.',
              cuts: [3],
              tools: [{ name: 'terminal', result: 'ok', isError: false, ask: 'none', progress: 1 }],
            },
          ],
          final: { reasoning: '', text: 'Done.', cuts: [2] },
        }),
      ],
      refused: [],
    })
    const second = seqOf(sim, f => f.event.kind === 'message.started' && f.event.message === 'a0.1')
    let t = deliver(sim, receive(emptyTranscript(sim.session), resetAt(sim, 0)), 1, second)
    t = page(sim, t, sim.frames.length, null, 10)
    t = deliver(sim, t, second + 1, sim.frames.length)
    t = deliver(sim, t, 1, sim.frames.length)
    expect(brief(thread(t))).toEqual(['u:check', 'a:Checking.', 'a:Done.'])
    expect(thread(t)).toEqual(sim.expected)
  })

  /** T3 (c5.ts): a /btw notice "Yes." after a reply "Yes." survives a refresh that adds rows. */
  test('T3 c5: a client notice whose text equals a stored reply keeps its place through a refresh', () => {
    const sim = simulate({
      turns: [turn('is the build green?', 'Yes.'), turn('ship it', 'Shipped.')],
      refused: [],
    })
    const second = sim.sends[1]?.admittedAt ?? 0
    let t = deliver(sim, receive(emptyTranscript(sim.session), resetAt(sim, 0)), 1, second - 1)
    t = notify(t, { id: 'btw', level: 'info', text: 'Yes.' })
    t = deliver(sim, t, second, second)
    expect(brief(thread(t))).toEqual(['u:is the build green?', 'a:Yes.', 'n:Yes.', 'u:ship it'])
    t = page(sim, t, sim.frames.length, null, 10)
    const once = page(sim, t, sim.frames.length, null, 10)
    expect(thread(once)).toEqual(thread(t))
    t = deliver(sim, once, second + 1, sim.frames.length)
    expect(brief(thread(t))).toEqual(['u:is the build green?', 'a:Yes.', 'n:Yes.', 'u:ship it', 'a:Shipped.'])
  })

  /** T4 (c6.ts): held m5-m8, live m9/m10, an older page m7-m10 arrives before m10 is committed. */
  test('T4 c6: a page holding a live reply retires the live copy; each message shows once', () => {
    const sim = simulate({ turns: pairs(5), refused: [] })
    const held = heldFiveToEight(sim)
    expect(brief(thread(held.t))).toEqual(['u:m5', 'a:m6', 'u:m7', 'a:m8'])
    const commit = seqOf(sim, f => f.event.kind === 'message.committed' && f.event.message.id === 'a4.0')
    let t = deliver(sim, held.t, held.k + 1, commit - 1)
    expect(brief(thread(t))).toEqual(['u:m5', 'a:m6', 'u:m7', 'a:m8', 'u:m9', 'a:m10(streaming)'])
    t = page(sim, t, sim.frames.length, null, 4)
    expect(brief(thread(t))).toEqual(['u:m5', 'a:m6', 'u:m7', 'a:m8', 'u:m9', 'a:m10'])
    t = deliver(sim, t, commit, sim.frames.length)
    expect(brief(thread(t))).toEqual(['u:m5', 'a:m6', 'u:m7', 'a:m8', 'u:m9', 'a:m10'])
    expect(thread(quiesce(sim, t))).toEqual(sim.expected)
  })

  /** T4 (c6b.ts): held m5-m8, a disjoint newer page m11-m14 is not placed before m5. */
  test('T4 c6b: a page that touches no held message is never placed by guess', () => {
    const sim = simulate({ turns: pairs(7), refused: [] })
    const held = heldFiveToEight(sim)
    let t = page(sim, held.t, sim.frames.length, null, 4)
    expect(brief(thread(t))).toEqual(['u:m5', 'a:m6', 'u:m7', 'a:m8'])
    t = deliver(sim, t, held.k + 1, sim.frames.length)
    expect(brief(thread(t)).join(' ')).toBe('u:m5 a:m6 u:m7 a:m8 u:m9 a:m10 u:m11 a:m12 u:m13 a:m14')
    expect(paging(t)).toEqual({ older: true, next: { before: 'r2' as MessageId } })
    expect(thread(quiesce(sim, t))).toEqual(sim.expected)
  })

  /** T8 (suspected): busy after a reconnect equals the backend's running turn, whatever was missed. */
  test('T8: a reset that skipped turn.finished clears busy; Enter and refusals never set it', () => {
    const sim = simulate({
      turns: [turn('go', 'Done.', { final: { reasoning: '', text: 'Done.', cuts: [2] } })],
      refused: ['x'],
    })
    const started = sim.sends[0]?.admittedAt ?? 0
    const finished = seqOf(sim, f => f.event.kind === 'turn.finished')
    const refused = sim.sends.find(s => s.admittedAt === null)
    if (refused === undefined) throw new Error('no refused send')
    let t = receive(emptyTranscript(sim.session), resetAt(sim, 0))
    t = draw(t, refused)
    expect(brief(thread(t))).toEqual(['u:x'])
    t = refuse(t, refused.request)
    expect(thread(t)).toEqual([])
    expect(status(t).running).toBe(false)
    t = deliver(sim, t, 1, started + 1)
    expect(status(t)).toMatchObject({ running: true, turn: 't0' })
    t = receive(t, resetAt(sim, finished))
    expect(status(t).running).toBe(false)
    // A late copy of the turn's start does not restart it.
    t = deliver(sim, t, started, started)
    expect(status(t).running).toBe(false)
    // A reset taken mid-turn is busy at once, before any live frame.
    const fresh = receive(emptyTranscript(sim.session), resetAt(sim, started + 1))
    expect(status(fresh)).toMatchObject({ running: true, turn: 't0' })
  })

  /** T12 (suspected): a replayed older question never overwrites or revives; a reset withdraws missing ones. */
  test('T12: cards are the open questions; a replayed prompt.opened never brings a settled card back', () => {
    const tool = { name: 'terminal', result: 'ok', isError: false, progress: 0 } as const
    const sim = simulate({
      turns: [
        turn('go', 'Done.', {
          rounds: [
            {
              reasoning: '',
              text: '',
              cuts: [],
              tools: [
                { ...tool, ask: 'approval' },
                { ...tool, ask: 'clarify' },
              ],
            },
          ],
        }),
      ],
      refused: [],
    })
    const opened = sim.frames.filter(f => f.event.kind === 'prompt.opened').map(f => f.seq)
    const [first = 0, second = 0] = opened
    let t = deliver(sim, receive(emptyTranscript(sim.session), resetAt(sim, 0)), 1, second)
    expect(prompts(t).map(p => p.id as string)).toEqual(['p0.0.1'])
    t = deliver(sim, t, first, first)
    expect(prompts(t).map(p => p.id as string)).toEqual(['p0.0.1'])
    // A reset after the second card was answered (the close never delivered) withdraws it for good.
    t = receive(t, resetAt(sim, second + 1))
    expect(prompts(t)).toEqual([])
    t = deliver(sim, t, second, second)
    expect(prompts(t)).toEqual([])
  })

  test('T3 rewind: a page read before a reset that skipped a rewind neither revives nor extends', () => {
    // Turn 1 is taken back (edit, restore). The window resets past the rewind frame, and two pages
    // it asked for before that reset land after it: the second holds turn 1's prompt.
    const sim = simulate({
      turns: [turn('yes', 'ok', { mine: false }), turn('yes', 'ok', { mine: false })],
      refused: [],
      rewind: { after: 1, to: 1 },
    })
    const plans: Plan[] = [
      {
        moves: [
          { m: 'page', pick: 0, advance: 4, limit: 1, delay: 0 },
          { m: 'page', pick: 0, advance: 4, limit: 2, delay: 1 },
          { m: 'reset', ahead: 5 },
        ],
        leads: [0],
        refusals: [],
      },
      {
        moves: [
          { m: 'reset', ahead: 4 },
          { m: 'page', pick: 0, advance: 3, limit: 2, delay: 1 },
          { m: 'reset', ahead: 6 },
        ],
        leads: [0],
        refusals: [],
      },
      {
        moves: [
          { m: 'next', n: 1 },
          { m: 'reset', ahead: 6 },
        ],
        leads: [0],
        refusals: [],
      },
    ]
    for (const plan of plans) expect(brief(thread(hostile(sim, plan).t))).toEqual(brief(thread(clean(sim))))
    expect(brief(thread(clean(sim)))).toEqual(['u:yes', 'a:ok'])
    // Found by the generator (empty replies, so no deltas): turns 1 (of 3) or 3 (of 4) taken back
    // and a reset past the rewind; without `supersede` the first keeps turn 1's rows, without the
    // page trim in `join` the second lets a page read before the reset add a removed prompt.
    const quiet = (mine = false): TurnSpec => turn('yes', '', { mine })
    const third = simulate({ turns: [quiet(), quiet(), quiet()], refused: [], rewind: { after: 1, to: 1 } })
    const late: Plan = {
      moves: [
        { m: 'next', n: 1 },
        { m: 'next', n: 6 },
        { m: 'reset', ahead: 7 },
      ],
      leads: [0],
      refusals: [],
    }
    expect(brief(thread(hostile(third, late).t))).toEqual(brief(thread(clean(third))))
    const fourth = simulate({
      turns: [quiet(), quiet(), quiet(), quiet()],
      refused: [],
      rewind: { after: 3, to: 3 },
    })
    const early: Plan = {
      moves: [
        { m: 'next', n: 5 },
        { m: 'next', n: 4 },
        { m: 'page', pick: 0, advance: 8, limit: 1, delay: 0 },
        { m: 'page', pick: 0, advance: 2, limit: 2, delay: 1 },
        { m: 'reset', ahead: 6 },
      ],
      leads: [0],
      refusals: [],
    }
    expect(brief(thread(hostile(fourth, early).t))).toEqual(brief(thread(clean(fourth))))
  })
})
